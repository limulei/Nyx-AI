"""SQLite FTS5 (`trigram`) + 中文混合切字 + 零延遲規則式 Retrieval Gate 單元測試與量化基準。

涵蓋驗收項目：
1. FTS5 虛擬表（`diaries_fts`、`chat_messages_fts`）、INSERT/UPDATE/DELETE 觸發器同步，以及舊庫自動回填。
2. 繁體中文切字與檢索：2 字中文詞（「板橋」「橘貓」「抹茶」「露營」）、3+ 字中文與子字串改寫
   （「無糖熱紅茶」->「熱紅茶」）、中英技術詞（`i3-8100`、`SQLite WAL`、`Lo-fi`）與 FTS5 運算子消毒。
3. 嚴格 `character_id` 隔離與 `GET /api/debug/search/{character_id}` Web 除錯端點驗證。
4. Retrieval Gate 防過度解讀（寒暄 0 查詢 0 Token）、去重（排除最近 3 天日記與活躍視窗）與
   `ChatService` 頂部靜態 `system_instruction` 快取穩定性驗證。
5. 量化基準測試（Benchmark）：在 30 天跨月歷史資料集上比較 4 種策略的「總召回率」「2 字中文召回率」
   「寒暄誤觸發率」「平均額外 Input Tokens」「Token 節省率」與「平均檢索耗時 (ms)」。
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import ChatService, MemoryRetrievalGate, format_recalled_snippets
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions
from nyx.memory import (
    Database,
    FTSMemoryRetriever,
    LongTermMemoryStore,
    MediaStore,
    SessionStore,
    build_fts5_or_query,
    extract_search_terms,
)
from nyx.web import create_app

_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")


def estimate_tokens(text: str) -> int:
    """貼近 Gemini / GPT 繁體中文與英文混排的輕量 Token 估算器。

    - 每個繁體中文字約 0.72 tokens（Gemini SentencePiece / BPE 實測常見區間 0.6~0.85）
    - 其餘 ASCII／數字／標點平均約 3.5 字元 = 1 token
    """
    if not text:
        return 0
    cjk_count = len(_CJK_CHAR_RE.findall(text))
    other_count = len(text) - cjk_count
    return max(1, round(cjk_count * 0.72 + other_count / 3.5))


class RecordingProvider(BaseLLMProvider):
    """離線測試用可控 Provider，記錄每次請求的 system_instruction 與 messages。"""

    def __init__(self, reply: str = "[EMO:neutral] 好，我記住了。") -> None:
        self._reply = reply
        self.calls: list[tuple[str | None, list[ChatMessage]]] = []

    @property
    def provider_name(self) -> str:
        return "mock-fts-provider"

    @property
    def model_name(self) -> str:
        return "mock-fts-model"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append((system_instruction, list(messages)))
        return self._reply

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        self.calls.append((system_instruction, list(messages)))
        yield self._reply


# =============================================================================
# 1. FTS5 虛擬表、觸發器同步與舊庫自動回填
# =============================================================================


def test_fts5_tables_triggers_and_backfill_on_existing_db(tmp_path: Path) -> None:
    """驗證 FTS5 trigram 虛擬表、INSERT/UPDATE/DELETE 同步觸發器與舊資料庫升級自動回填。"""

    async def _run() -> None:
        db_path = tmp_path / "fts_lifecycle.db"
        db = Database(db_path)
        await db.connect()

        try:
            # 確認虛擬表存在
            async with db.connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name IN ('diaries_fts', 'chat_messages_fts')"
            ) as cur:
                rows = {str(r["name"]): str(r["sql"]) for r in await cur.fetchall()}
            assert set(rows.keys()) == {"diaries_fts", "chat_messages_fts"}
            assert "trigram" in rows["diaries_fts"].lower()
            assert "trigram" in rows["chat_messages_fts"].lower()

            ltm = LongTermMemoryStore(db)
            session_store = SessionStore(db)
            retriever = FTSMemoryRetriever(db)

            # INSERT 自動同步
            d1 = await ltm.save_diary(
                "kuro",
                diary_date="2026-02-10",
                content="今天聊到他把新買的手沖咖啡壺放在廚房流理台旁邊。",
                keywords=["手沖咖啡壺", "廚房"],
            )
            sess = await session_store.create_session("kuro")
            m1 = await session_store.append_message(
                "kuro", sess.id, "user", "我昨晚把舊硬碟換成固態硬碟了。"
            )

            hits_insert = await retriever.search("kuro", "我的手沖咖啡壺放哪裡")
            assert any(h.source == "diary" and h.row_id == d1.id for h in hits_insert)
            hits_msg = await retriever.search("kuro", "我換成固態硬碟那件事")
            assert any(h.source == "message" and h.row_id == m1.id for h in hits_msg)

            # UPDATE 觸發器同步：更新日記後舊詞不可再命中，新詞可命中
            await db.connection.execute(
                "UPDATE diaries SET content = ?, summary = ?, keywords = ? WHERE id = ?",
                (
                    "今天聊到他改成使用義式摩卡壺煮濃縮咖啡。",
                    "今天聊到他改成使用義式摩卡壺煮濃縮咖啡。",
                    "義式摩卡壺 濃縮咖啡",
                    d1.id,
                ),
            )
            await db.connection.commit()

            hits_old = await retriever.search("kuro", "手沖咖啡壺")
            assert not any(h.source == "diary" and h.row_id == d1.id for h in hits_old)
            hits_new = await retriever.search("kuro", "義式摩卡壺")
            assert any(h.source == "diary" and h.row_id == d1.id for h in hits_new)

            # DELETE 觸發器同步：刪除後不再命中
            await db.connection.execute("DELETE FROM chat_messages WHERE id = ?", (m1.id,))
            await db.connection.commit()
            hits_deleted = await retriever.search("kuro", "固態硬碟")
            assert not any(h.source == "message" and h.row_id == m1.id for h in hits_deleted)
        finally:
            await db.close()

        # 模擬既有舊資料庫（清空 FTS5 docsize 模擬剛升級）重連後應自動 rebuild 回填
        conn_sync = sqlite3.connect(db_path)
        try:
            conn_sync.execute("DROP TABLE diaries_fts")
            conn_sync.execute("DROP TRIGGER IF EXISTS trg_diaries_fts_insert")
            conn_sync.execute("DROP TRIGGER IF EXISTS trg_diaries_fts_delete")
            conn_sync.execute("DROP TRIGGER IF EXISTS trg_diaries_fts_update")
            conn_sync.commit()
        finally:
            conn_sync.close()

        db_reopen = Database(db_path)
        await db_reopen.connect()
        try:
            retriever2 = FTSMemoryRetriever(db_reopen)
            hits_backfilled = await retriever2.search("kuro", "義式摩卡壺")
            assert len(hits_backfilled) == 1
            assert "義式摩卡壺" in hits_backfilled[0].content
        finally:
            await db_reopen.close()

    asyncio.run(_run())


# =============================================================================
# 2. 中文切字（2 字／3+ 字／長詞滑動）、中英混排與查詢消毒
# =============================================================================


def test_cjk_tokenization_2char_3char_mixed_and_sanitization(tmp_path: Path) -> None:
    """驗證中文 2 字詞盲區補強、長詞子字串匹配、中英技術名詞與 FTS5 語法消毒。"""
    # 單元驗證切詞結果
    t_2char = extract_search_terms("我之前是不是說過我住板橋而且養了一隻橘貓？")
    assert "板橋" in t_2char.short_terms
    assert "橘貓" in t_2char.short_terms

    t_long = extract_search_terms("還記得我上次喝的無糖熱紅茶嗎？")
    assert "無糖熱紅茶" in t_long.fts_terms
    assert "熱紅茶" in t_long.fts_terms  # 滑動 3-gram 覆蓋部分改寫

    t_mixed = extract_search_terms("我們討論過 i3-8100 的 NAS 搭配 SQLite WAL 模式")
    assert "i3-8100" in t_mixed.fts_terms
    assert "NAS" in t_mixed.fts_terms
    assert "SQLite" in t_mixed.fts_terms
    assert "WAL" in t_mixed.fts_terms

    # 消毒測試：含引號與 FTS5 運算子不可報錯
    sanitized = build_fts5_or_query(['AND', 'OR "NOT"', '板橋*', 'i3-8100'])
    assert '""NOT""' in sanitized

    async def _run() -> None:
        db = Database(tmp_path / "cjk_search.db")
        await db.connect()
        try:
            ltm = LongTermMemoryStore(db)
            session_store = SessionStore(db)
            retriever = FTSMemoryRetriever(db)

            await ltm.save_diary(
                "kuro",
                diary_date="2026-01-15",
                content="他提到自己住在新北板橋，巷口有一隻親人的橘貓常來討罐頭。",
                keywords=["板橋", "橘貓"],
            )
            await ltm.save_diary(
                "kuro",
                diary_date="2026-01-20",
                content="他寒流來時泡了熱紅茶配奶油餅乾，說喝完手腳都暖起來了。",
                keywords=["熱紅茶", "奶油餅乾"],
            )
            sess = await session_store.create_session("kuro")
            await session_store.append_message(
                "kuro",
                sess.id,
                "user",
                "我的 NAS 規格是 i3-8100 配 8GB RAM，用 SQLite WAL 跑很穩，邊聽 Lo-fi 邊寫程式。",
            )

            # 2 字中文詞精準命中
            h_banqiao = await retriever.search("kuro", "我住板橋對吧")
            assert any("板橋" in h.content for h in h_banqiao)

            h_cat = await retriever.search("kuro", "那隻橘貓呢")
            assert any("橘貓" in h.content for h in h_cat)

            # 長詞子字串改寫（「無糖熱紅茶」命中「熱紅茶」）
            h_tea = await retriever.search("kuro", "上次提到的無糖熱紅茶")
            assert any("熱紅茶" in h.content for h in h_tea)

            # 中英技術名詞命中
            h_nas = await retriever.search("kuro", "我那台 i3-8100 NAS 用什麼模式？")
            assert any("i3-8100" in h.content and "WAL" in h.content for h in h_nas)

            # 惡意／特殊符號輸入不拋出 SQLite OperationalError
            h_weird = await retriever.search("kuro", '"""AND OR NOT NEAR/3 (板橋):1 * ^')
            assert any("板橋" in h.content for h in h_weird)
        finally:
            await db.close()

    asyncio.run(_run())


# =============================================================================
# 3. 嚴格角色隔離與 Web `/api/debug/search/{character_id}` 端點
# =============================================================================


def test_fts_strict_character_isolation_and_web_debug_search_endpoint(tmp_path: Path) -> None:
    """驗證 FTS5 跨角色完全隔離，並測試 FastAPI `/api/debug/search/{character_id}` 除錯介面。"""
    from conftest import build_test_characters_dir

    settings = Settings(
        characters_dir=build_test_characters_dir(tmp_path),
        db_path=tmp_path / "web_fts.db",
        media_dir=tmp_path / "media",
    )
    app = create_app(
        settings=settings,
        provider=RecordingProvider(),
        summarizer_provider=RecordingProvider(),
        enable_dream_loop=False,
    )

    with TestClient(app) as client:
        container = app.state.nyx

        async def _seed() -> None:
            await container.long_term_store.save_diary(
                "kuro",
                diary_date="2026-01-10",
                content="黑曜記得使用者上個月買了一台富士底片相機去淡水拍夕陽。",
                keywords=["富士底片相機", "淡水"],
            )
            await container.long_term_store.save_diary(
                "haruka",
                diary_date="2026-01-10",
                content="遙記得使用者最喜歡吃草莓千層蛋糕與抹茶拿鐵。",
                keywords=["草莓千層蛋糕", "抹茶"],
            )
            rin_sess = await container.session_store.create_session("rin")
            await container.session_store.append_message(
                "rin", rin_sess.id, "user", "凜，我秘密收藏了一把絕版電吉他。"
            )

        asyncio.run(_seed())

        # kuro 可查到自己的底片相機，但絕對查不到 haruka 的草莓蛋糕或 rin 的電吉他
        res_kuro_hit = client.get("/api/debug/search/kuro", params={"q": "我之前帶富士底片相機去淡水嗎？"})
        assert res_kuro_hit.status_code == 200
        data_hit = res_kuro_hit.json()
        assert data_hit["triggered"] is True
        assert data_hit["has_recall_cue"] is True
        assert data_hit["latency_ms"] >= 0.0
        assert any("富士底片相機" in item["content"] for item in data_hit["hits"])

        res_kuro_cross_haruka = client.get("/api/debug/search/kuro", params={"q": "我上次說喜歡草莓千層蛋糕嗎？"})
        assert res_kuro_cross_haruka.status_code == 200
        assert res_kuro_cross_haruka.json()["hits"] == []

        res_kuro_cross_rin = client.get("/api/debug/search/kuro", params={"q": "還記得我的絕版電吉他嗎？"})
        assert res_kuro_cross_rin.status_code == 200
        assert res_kuro_cross_rin.json()["hits"] == []

        # haruka 可查到自己的抹茶，且不混入 kuro 的淡水
        res_haruka_hit = client.get("/api/debug/search/haruka", params={"q": "之前我說愛喝抹茶對吧？"})
        assert res_haruka_hit.status_code == 200
        assert any("抹茶" in item["content"] for item in res_haruka_hit.json()["hits"])

        # 不存在角色回 404
        res_404 = client.get("/api/debug/search/unknown_char", params={"q": "測試"})
        assert res_404.status_code == 404


# =============================================================================
# 4. Retrieval Gate 寒暄跳過、去重與 ChatService Prompt Cache 穩定性
# =============================================================================


def test_retrieval_gate_smalltalk_skip_dedup_and_prompt_cache_stability(tmp_path: Path) -> None:
    """驗證寒暄零觸發、活躍記憶去重，以及觸發 FTS5 時頂部靜態 system_instruction 100% 不變。"""

    async def _run() -> None:
        db = Database(tmp_path / "cache_stability.db")
        await db.connect()
        try:
            ltm = LongTermMemoryStore(db)
            session_store = SessionStore(db)
            media_store = MediaStore(tmp_path / "media")
            registry = load_characters(Path("characters"))
            provider = RecordingProvider("[EMO:soft] 我當然還記得。")

            # 寫入一篇跨月舊日記（應被 FTS5 按需喚醒）與 3 篇最近日記（已在常駐區塊，應被去重排除）
            await ltm.save_diary(
                "kuro",
                diary_date="2026-01-05",
                content="他跟我說他的筆電貼了一張北極星雷射貼紙，寫程式卡關時會盯著看。",
                keywords=["北極星", "貼紙"],
            )
            for idx, d_str in enumerate(("2026-02-26", "2026-02-27", "2026-02-28"), start=1):
                await ltm.save_diary(
                    "kuro",
                    diary_date=d_str,
                    content=f"最近第 {idx} 天聊到日常工作進度與睡眠狀況，喝了美式咖啡。",
                    keywords=["日常", "美式咖啡"],
                )

            service = ChatService(
                registry=registry,
                media_store=media_store,
                provider=provider,
                session_store=session_store,
                enable_long_term_memory=True,
                enable_fts_retrieval=True,
            )

            # 第 1 輪：純寒暄 -> 不應觸發 FTS5（0 筆召回）
            r1 = await service.chat("kuro", "早安！")
            assert r1.recalled_fts_count == 0
            sys_turn1, msgs_turn1 = provider.calls[0]
            assert "按需喚醒的跨歷史回憶" not in msgs_turn1[-1].text_content

            # 第 2 輪：詢問最近 3 天日記裡已常駐的「美式咖啡」-> 應被 exclude_diary_dates 去重排除
            r2 = await service.chat("kuro", "還記得我最近常喝美式咖啡嗎？")
            assert r2.recalled_fts_count == 0

            # 第 3 輪：詢問 1 個月前的「北極星」-> 應精準喚醒 2026-01-05 舊日記，且不更動頂部 system_instruction
            r3 = await service.chat("kuro", "還記得我筆電貼了什麼北極星貼紙嗎？")
            assert r3.recalled_fts_count >= 1
            sys_turn3, msgs_turn3 = provider.calls[2]

            # 核心斷言：頂部靜態 system_instruction 保持 100% 字節一致（Prompt Caching 零失效）
            assert sys_turn1 == sys_turn3
            # 動態喚醒片段被安全放在最後一則 reminder/user 區塊中
            combined_turn3_tail = "\n".join(m.text_content for m in msgs_turn3[-2:])
            assert "按需喚醒的跨歷史回憶（FTS5）" in combined_turn3_tail
            assert "北極星" in combined_turn3_tail
        finally:
            await db.close()

    asyncio.run(_run())


def test_fts_exclude_session_id_prevents_resurfacing_current_session_messages(tmp_path: Path) -> None:
    """驗證 exclude_session_id 可排除當前活躍 Session 內已併入摘要的訊息，不把剛講過的話當跨歷史舊史重撈。"""

    async def _run() -> None:
        db = Database(tmp_path / "exclude_session.db")
        await db.connect()
        try:
            session_store = SessionStore(db)
            media_store = MediaStore(tmp_path / "media")
            registry = load_characters(Path("characters"))
            retriever = FTSMemoryRetriever(db)
            gate = MemoryRetrievalGate(retriever)

            # Session #1（上個月舊視窗）：應可被跨歷史檢索喚醒
            old_t = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
            sess_old = await session_store.create_session("kuro", now=old_t)
            await session_store.append_message(
                "kuro",
                sess_old.id,
                "user",
                "我上個月去五峰露營時帶了折疊焚火台，遇到一隻親人的橘貓叫布丁。",
                now=old_t,
            )

            # Session #2（當前活躍視窗）：第 1 輪訊息已被濃縮進 session.summary（不在最近 2 輪未摘要清單中）
            now_t = datetime(2026, 2, 20, 12, 0, tzinfo=UTC)
            sess_active = await session_store.create_session("kuro", now=now_t)
            m_old_in_active = await session_store.append_message(
                "kuro",
                sess_active.id,
                "user",
                "剛才跟你提到我住在板橋，每天都會喝一杯冰拿鐵配司康。",
                now=now_t,
            )
            m_reply_in_active = await session_store.append_message(
                "kuro",
                sess_active.id,
                "assistant",
                "[EMO:NEUTRAL] 知道了，板橋配冰拿鐵與司康。",
                now=now_t,
            )
            await session_store.update_session_summary_optimistic(
                "kuro",
                sess_active.id,
                expected_summarized_up_to_id=0,
                new_summary="使用者提到自己住板橋，習慣喝冰拿鐵配司康。",
                new_summarized_up_to_id=m_reply_in_active.id,
            )

            # 1) 不帶 exclude_session_id 時會命中 sess_active 的已摘要訊息
            raw_hits = await retriever.search("kuro", "還記得我住板橋喝冰拿鐵配司康嗎？")
            assert any(h.session_id == sess_active.id for h in raw_hits)

            # 2) 帶入 exclude_session_id=sess_active.id 後，絕不重撈當前活躍視窗（涵蓋 3+字 FTS5 與 2 字詞軌道）
            filtered_res = await gate.retrieve(
                "kuro",
                "還記得我住板橋喝冰拿鐵配司康嗎？",
                exclude_session_id=sess_active.id,
            )
            assert filtered_res.triggered is False
            assert all(s.session_id != sess_active.id for s in filtered_res.snippets)

            # 3) 跨 Session 舊視窗（sess_old）的 2 字詞「露營」「橘貓」依然精準喚醒
            old_res = await gate.retrieve(
                "kuro",
                "還記得上個月去露營遇到的橘貓嗎？",
                exclude_session_id=sess_active.id,
            )
            assert old_res.triggered is True
            assert any(s.session_id == sess_old.id and "布丁" in s.content for s in old_res.snippets)

            # 4) 端對端驗證 ChatService 自動傳入 exclude_session_id=session.id
            provider = RecordingProvider("[EMO:SMIRK] 剛剛才講完而已。")
            service = ChatService(
                registry=registry,
                media_store=media_store,
                provider=provider,
                session_store=session_store,
                enable_long_term_memory=True,
                enable_fts_retrieval=True,
                context_window_turns=1,
            )
            turn = await service.chat(
                "kuro",
                "考考你，我剛剛說我住板橋喝冰拿鐵配司康對吧？",
                now=now_t + timedelta(minutes=5),
            )
            assert turn.session_id == sess_active.id
            assert turn.recalled_fts_count == 0
            assert m_old_in_active.id > 0
        finally:
            await db.close()

    asyncio.run(_run())


# =============================================================================
# 5. 量化基準測試：計算 4 種策略的「召回率」與「Token 優化程度」
# =============================================================================


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    """單一量化評測題目。"""

    category: str  # "cjk_2char" | "cjk_3plus" | "mixed_tech" | "smalltalk"
    query: str
    expected_keywords: tuple[str, ...]  # 空 tuple 代表無需跨歷史召回的日常寒暄


async def _run_pure_trigram_baseline(
    db: Database,
    character_id: str,
    query: str,
    *,
    exclude_diary_dates: set[str],
    exclude_message_ids: set[int],
    max_diaries: int = 2,
    max_messages: int = 3,
    max_total_chars: int = 420,
) -> tuple[str, float]:
    """模擬「純 SQLite FTS5 trigram（無 2 字中文混合、無寒暄閘門）」基線策略。

    用於量化對照：若直接拿 SQLite trigram 處理繁體中文，2 字詞會有明顯召回盲區，
    且無 Retrieval Gate 時容易在無關句或低分句上浪費 Token。
    """
    started = time.perf_counter()
    extracted = extract_search_terms(query)
    # 純 trigram 僅能查詢 >= 3 字元的 fts_terms，完全無法查 short_terms（2 字中文）
    fts_query = build_fts5_or_query(extracted.fts_terms)
    if not fts_query:
        return "", (time.perf_counter() - started) * 1000.0

    lines: list[str] = []
    used = 0
    conn = db.connection

    async with conn.execute(
        """
        SELECT d.diary_date, COALESCE(NULLIF(d.content, ''), d.summary) AS body
        FROM diaries_fts
        JOIN diaries d ON d.id = diaries_fts.rowid
        WHERE diaries_fts MATCH ? AND d.character_id = ?
        ORDER BY bm25(diaries_fts, 1.0, 2.0) ASC
        LIMIT ?
        """,
        (fts_query, character_id, max_diaries + len(exclude_diary_dates)),
    ) as cur:
        diary_count = 0
        for row in await cur.fetchall():
            d_date = str(row["diary_date"])
            if d_date in exclude_diary_dates:
                continue
            line = f"- [歷史日記 {d_date}] {str(row['body'])[:120]}"
            if lines and used + len(line) > max_total_chars:
                break
            lines.append(line)
            used += len(line)
            diary_count += 1
            if diary_count >= max_diaries:
                break

    async with conn.execute(
        """
        SELECT m.id, m.role, m.content, m.created_at
        FROM chat_messages_fts
        JOIN chat_messages m ON m.id = chat_messages_fts.rowid
        WHERE chat_messages_fts MATCH ? AND m.character_id = ?
        ORDER BY bm25(chat_messages_fts) ASC
        LIMIT ?
        """,
        (fts_query, character_id, max_messages + len(exclude_message_ids)),
    ) as cur:
        msg_count = 0
        for row in await cur.fetchall():
            mid = int(row["id"])
            if mid in exclude_message_ids:
                continue
            line = f"- [歷史對話 {str(row['created_at'])[:10]}] {str(row['content'])[:120]}"
            if lines and used + len(line) > max_total_chars:
                break
            lines.append(line)
            used += len(line)
            msg_count += 1
            if msg_count >= max_messages:
                break

    elapsed = (time.perf_counter() - started) * 1000.0
    block = ("【純 FTS5 trigram 召回】\n" + "\n".join(lines)) if lines else ""
    return block, elapsed


def test_fts_retrieval_recall_and_token_optimization_benchmark(tmp_path: Path) -> None:
    """30 天跨月歷史資料集量化基準：比較 4 種策略的召回率、2 字中文表現、誤觸發率與 Token 節省率。"""

    async def _run() -> None:
        db = Database(tmp_path / "benchmark_30d.db")
        await db.connect()
        try:
            ltm = LongTermMemoryStore(db)
            session_store = SessionStore(db)
            retriever = FTSMemoryRetriever(db)
            gate = MemoryRetrievalGate(retriever)

            base_day = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)

            # 1) 寫入 kuro 15 篇跨月歷史日記（前 12 篇 > 3 天前，後 3 篇為常駐最近 3 天日記）
            kuro_diaries: list[tuple[str, str, list[str]]] = [
                (
                    "2026-01-03",
                    "今天使用者跟我聊到他住在新北板橋，每天搭捷運通勤上班，下班喜歡逛黃昏市場買水果。",
                    ["板橋", "通勤", "黃昏市場"],
                ),
                (
                    "2026-01-06",
                    "他說巷口超商旁有一隻胖胖的橘貓叫布丁，每次下班經過都會跑來蹭他的褲管討摸。",
                    ["橘貓", "布丁", "超商"],
                ),
                (
                    "2026-01-09",
                    "週末他跑去報名烘焙體驗課，說自己最想學會做微苦濃郁的宇治抹茶千層蛋糕給朋友吃。",
                    ["抹茶", "烘焙", "千層蛋糕"],
                ),
                (
                    "2026-01-12",
                    "他回顧去年秋天去新竹五峰露營的經驗，特地帶了折疊焚火台跟手沖壺在山上看滿天星星。",
                    ["露營", "焚火台", "五峰"],
                ),
                (
                    "2026-01-15",
                    "寒流來襲的晚上他泡了熱紅茶暖手，說自己不愛加糖，就喜歡茶葉原本清香微澀的味道。",
                    ["熱紅茶", "寒流", "無糖"],
                ),
                (
                    "2026-01-18",
                    "他偷偷告訴我大家小時候都叫他北極星，因為他出門旅行永遠負責看地圖帶路不會迷路。",
                    ["北極星", "外號", "帶路"],
                ),
                (
                    "2026-01-21",
                    "這天他傍晚騎車上陽明山看夜景，在文化大學後山吹風喝熱可可，說台北盆地的燈海很療癒。",
                    ["陽明山", "夜景", "熱可可"],
                ),
                (
                    "2026-01-24",
                    "他在松菸誠品書局逛了一整個下午，最後買了一本《系統設計實戰指南》準備週末細讀。",
                    ["誠品書局", "系統設計實戰指南", "閱讀"],
                ),
                (
                    "2026-01-27",
                    "聊到他為了省電把 Nyx 專案部署在家裡一台 i3-8100 搭 8GB RAM 的輕量 NAS 上跑 24 小時。",
                    ["i3-8100", "NAS", "Nyx"],
                ),
                (
                    "2026-01-30",
                    "我們深入討論了 SQLite WAL 模式的併發讀寫優勢，他決定加上 busy_timeout=5000 避免鎖庫。",
                    ["SQLite", "WAL", "資料庫"],
                ),
                (
                    "2026-02-02",
                    "他分享自己深夜寫程式時固定會開雨聲 Lo-fi 輕音樂當背景音，特別容易進入心流狀態。",
                    ["Lo-fi", "雨聲", "寫程式"],
                ),
                (
                    "2026-02-05",
                    "他興沖沖地開箱了一把新的 75% 配列機械鍵盤，選的是靜音茶軸，說半夜打字不怕吵到家人。",
                    ["機械鍵盤", "靜音茶軸", "開箱"],
                ),
                # 以下 3 篇為最近 3 天日記（常駐於 extra_memory_block）
                (
                    "2026-02-26",
                    "今天只是隨口聊了公司的例行週報與專案排程，他準時下班去慢跑了五公里。",
                    ["週報", "慢跑"],
                ),
                (
                    "2026-02-27",
                    "晚上他自己煮了蕃茄牛肉麵當晚餐，還順手整理了書桌上的充電線。",
                    ["牛肉麵", "書桌"],
                ),
                (
                    "2026-02-28",
                    "週末早晨他睡到自然醒，喝了一杯冰拿鐵配吐司，準備把房間打掃乾淨。",
                    ["冰拿鐵", "打掃"],
                ),
            ]
            for d_date, content, kws in kuro_diaries:
                await ltm.save_diary("kuro", diary_date=d_date, content=content, keywords=kws)

            # 2) 寫入 kuro 60 則（30 輪）跨 5 個舊 Session 的歷史對話（含背景閒聊與細節補強）
            filler_turns = [
                ("今天捷運有點擠，差點沒趕上打卡。", "[EMO:neutral] 辛苦了，先喘口氣喝口水吧。"),
                ("中午吃了雞腿便當，配菜有我最愛的番茄炒蛋。", "[EMO:happy] 聽起來很滿足，下午有力氣繼續了。"),
                ("剛開完兩個小時的需求會議，腦袋有點昏。", "[EMO:soft] 閉上眼睛休息五分鐘，別硬撐。"),
                ("下午外面突然下起毛毛雨，幸好有帶折疊傘。", "[EMO:neutral] 有備無患總是好的，回家路滑小心點。"),
                ("剛剛把待辦清單上的三個 bug 全部修完了！", "[EMO:proud] 效率真高，今晚可以安心放鬆一下。"),
                ("最近睡眠時間有比較固定，十一點半前就躺平。", "[EMO:soft] 作息穩定身體最有感，繼續保持。"),
            ]
            historical_messages_all: list[str] = []
            for s_idx in range(5):
                t_sess = base_day - timedelta(days=28 - s_idx * 5)
                old_sess = await session_store.create_session("kuro", now=t_sess)
                for turn_idx in range(6):
                    u_txt, a_txt = filler_turns[(s_idx + turn_idx) % len(filler_turns)]
                    u_full = f"[第{s_idx + 1}次閒聊-{turn_idx + 1}] {u_txt}"
                    await session_store.append_message("kuro", old_sess.id, "user", u_full, now=t_sess)
                    await session_store.append_message("kuro", old_sess.id, "assistant", a_txt, now=t_sess)
                    historical_messages_all.append(f"使用者：{u_full}")
                    historical_messages_all.append(f"角色：{a_txt}")

            # 3) 建立當前活躍 Session（最近 4 輪）
            active_now = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
            active_sess = await session_store.create_session("kuro", now=active_now)
            active_msg_ids: set[int] = set()
            for idx in range(4):
                um = await session_store.append_message(
                    "kuro", active_sess.id, "user", f"今天早上的代辦事項第 {idx + 1} 項整理好了。", now=active_now
                )
                am = await session_store.append_message(
                    "kuro", active_sess.id, "assistant", "[EMO:neutral] 收到，一步一步來就好。", now=active_now
                )
                active_msg_ids.update({um.id, am.id})

            # 4) 寫入干擾角色（haruka / rin）記憶，確保零跨角色污染
            await ltm.save_diary(
                "haruka",
                diary_date="2026-01-05",
                content="他跟我說他住高雄左營，養了一隻柴犬，喜歡喝焦糖瑪奇朵。",
                keywords=["高雄", "柴犬", "板橋"],
            )
            rin_sess = await session_store.create_session("rin")
            await session_store.append_message(
                "rin", rin_sess.id, "user", "我用的是高階工作站 Threadripper 不是 NAS。"
            )

            # 常駐記憶區塊（最近 3 天日記）
            recent_3_diaries = await ltm.get_recent_diaries_chronological("kuro", days=3)
            recent_3_dates = {d.diary_date for d in recent_3_diaries}
            always_on_diary_text = "\n".join(f"[{d.diary_date}] {d.content}" for d in recent_3_diaries)

            # 全量歷史文本（Baseline A：全部 15 篇日記 + 全部 60 則舊對話）
            full_history_text = (
                "\n".join(f"[{d_date}] {c}" for d_date, c, _ in kuro_diaries)
                + "\n"
                + "\n".join(historical_messages_all)
            )
            full_history_tokens = estimate_tokens(full_history_text)
            always_on_tokens = estimate_tokens(always_on_diary_text)

            # 5) 20 題評測集（12 題跨月記憶考題 + 8 題日常寒暄）
            cases: list[BenchmarkCase] = [
                # --- A. 2 字中文關鍵詞（4 題，專測 trigram 3 字盲區）---
                BenchmarkCase("cjk_2char", "我之前是不是說過我住板橋？", ("板橋",)),
                BenchmarkCase("cjk_2char", "上次提到的那隻橘貓叫什麼名字？", ("橘貓", "布丁")),
                BenchmarkCase("cjk_2char", "還記得我週末去學做抹茶甜點的事嗎？", ("抹茶",)),
                BenchmarkCase("cjk_2char", "之前去露營那次我帶了什麼裝備？", ("露營", "焚火台")),
                # --- B. 3+ 字中文與子字串改寫（4 題）---
                BenchmarkCase("cjk_3plus", "還記得我寒流來時喝的無糖熱紅茶嗎？", ("熱紅茶",)),
                BenchmarkCase("cjk_3plus", "考考你，我小時候的外號叫北極星是因為什麼？", ("北極星",)),
                BenchmarkCase("cjk_3plus", "之前去陽明山看夜景那次我喝了什麼？", ("陽明山", "熱可可")),
                BenchmarkCase("cjk_3plus", "上個月我在誠品書局買了哪一本書？", ("誠品書局", "系統設計實戰指南")),
                # --- C. 中英混排與技術主題（4 題）---
                BenchmarkCase("mixed_tech", "還記得我把 Nyx 部署在哪顆 i3-8100 NAS 上嗎？", ("i3-8100", "NAS")),
                BenchmarkCase("mixed_tech", "之前我們討論 SQLite WAL 模式的時候決定加什麼參數？", ("SQLite", "WAL")),
                BenchmarkCase("mixed_tech", "我深夜寫程式時最常聽哪種 Lo-fi 音樂？", ("Lo-fi", "雨聲")),
                BenchmarkCase("mixed_tech", "上次我開箱的那把機械鍵盤是什麼軸體？", ("機械鍵盤", "靜音茶軸")),
                # --- D. 日常寒暄與無回顧意圖閒聊（8 題，專測防過度解讀與 0 額外 Token）---
                BenchmarkCase("smalltalk", "早安！", ()),
                BenchmarkCase("smalltalk", "謝謝你", ()),
                BenchmarkCase("smalltalk", "好喔", ()),
                BenchmarkCase("smalltalk", "晚安先睡了", ()),
                BenchmarkCase("smalltalk", "哈哈哈笑死", ()),
                BenchmarkCase("smalltalk", "辛苦了", ()),
                BenchmarkCase("smalltalk", "今天下班搭捷運人好多有點累", ()),
                BenchmarkCase("smalltalk", "週末只想在家追劇發呆放鬆一下", ()),
            ]

            def _is_recalled(context_text: str, expected: tuple[str, ...]) -> bool:
                return all(kw.lower() in context_text.lower() for kw in expected)

            # 統計四種策略
            stats = {
                "full_history": {"hits": 0, "cjk2_hits": 0, "cjk3_hits": 0, "tech_hits": 0, "st_fp": 0, "extra_tokens": [], "lat_ms": []},
                "no_fts": {"hits": 0, "cjk2_hits": 0, "cjk3_hits": 0, "tech_hits": 0, "st_fp": 0, "extra_tokens": [], "lat_ms": []},
                "pure_trigram": {"hits": 0, "cjk2_hits": 0, "cjk3_hits": 0, "tech_hits": 0, "st_fp": 0, "extra_tokens": [], "lat_ms": []},
                "nyx_hybrid_gate": {"hits": 0, "cjk2_hits": 0, "cjk3_hits": 0, "tech_hits": 0, "st_fp": 0, "extra_tokens": [], "lat_ms": []},
            }

            memory_cases_count = sum(1 for c in cases if c.expected_keywords)
            smalltalk_cases_count = sum(1 for c in cases if not c.expected_keywords)

            for case in cases:
                # 1) Baseline A: 全量歷史注入（每輪都塞滿全部歷史）
                stats["full_history"]["extra_tokens"].append(full_history_tokens - always_on_tokens)
                stats["full_history"]["lat_ms"].append(0.0)
                if case.expected_keywords:
                    if _is_recalled(full_history_text, case.expected_keywords):
                        stats["full_history"]["hits"] += 1
                        if case.category == "cjk_2char":
                            stats["full_history"]["cjk2_hits"] += 1
                        elif case.category == "cjk_3plus":
                            stats["full_history"]["cjk3_hits"] += 1
                        elif case.category == "mixed_tech":
                            stats["full_history"]["tech_hits"] += 1
                else:
                    # 全量注入在寒暄時同樣把所有舊歷史塞進去
                    stats["full_history"]["st_fp"] += 1

                # 2) Baseline B: 僅常駐記憶（無 FTS5）
                stats["no_fts"]["extra_tokens"].append(0)
                stats["no_fts"]["lat_ms"].append(0.0)
                if case.expected_keywords and _is_recalled(always_on_diary_text, case.expected_keywords):
                    stats["no_fts"]["hits"] += 1

                # 3) Baseline C: 純 SQLite FTS5 trigram（無 2 字中文混合與閘門）
                tri_block, tri_ms = await _run_pure_trigram_baseline(
                    db,
                    "kuro",
                    case.query,
                    exclude_diary_dates=recent_3_dates,
                    exclude_message_ids=active_msg_ids,
                )
                stats["pure_trigram"]["extra_tokens"].append(estimate_tokens(tri_block))
                stats["pure_trigram"]["lat_ms"].append(tri_ms)
                if case.expected_keywords:
                    combined_tri = always_on_diary_text + "\n" + tri_block
                    if _is_recalled(combined_tri, case.expected_keywords):
                        stats["pure_trigram"]["hits"] += 1
                        if case.category == "cjk_2char":
                            stats["pure_trigram"]["cjk2_hits"] += 1
                        elif case.category == "cjk_3plus":
                            stats["pure_trigram"]["cjk3_hits"] += 1
                        elif case.category == "mixed_tech":
                            stats["pure_trigram"]["tech_hits"] += 1
                elif tri_block:
                    stats["pure_trigram"]["st_fp"] += 1

                # 4) Nyx 方案：FTS5 trigram + 2 字中文混合 + 零延遲規則式 Retrieval Gate
                res = await gate.retrieve(
                    "kuro",
                    case.query,
                    exclude_diary_dates=recent_3_dates,
                    exclude_message_ids=active_msg_ids,
                )
                # 嚴格確認零跨角色污染
                assert "高雄左營" not in res.formatted_block
                assert "Threadripper" not in res.formatted_block

                stats["nyx_hybrid_gate"]["extra_tokens"].append(estimate_tokens(res.formatted_block))
                stats["nyx_hybrid_gate"]["lat_ms"].append(res.latency_ms)
                if case.expected_keywords:
                    combined_nyx = always_on_diary_text + "\n" + res.formatted_block
                    if _is_recalled(combined_nyx, case.expected_keywords):
                        stats["nyx_hybrid_gate"]["hits"] += 1
                        if case.category == "cjk_2char":
                            stats["nyx_hybrid_gate"]["cjk2_hits"] += 1
                        elif case.category == "cjk_3plus":
                            stats["nyx_hybrid_gate"]["cjk3_hits"] += 1
                        elif case.category == "mixed_tech":
                            stats["nyx_hybrid_gate"]["tech_hits"] += 1
                elif res.triggered:
                    stats["nyx_hybrid_gate"]["st_fp"] += 1

            # 計算各項指標並印出直觀報表
            def _avg(vals: list[float] | list[int]) -> float:
                return sum(vals) / len(vals) if vals else 0.0

            full_avg_total = full_history_tokens
            summary_rows: list[tuple[str, float, float, float, float, float, float, float, float]] = []
            labels = {
                "full_history": "Baseline A: 全量歷史注入 (Naive)",
                "no_fts": "Baseline B: 僅最近3天日記 (無FTS5)",
                "pure_trigram": "Baseline C: 純 FTS5 trigram",
                "nyx_hybrid_gate": "Nyx 方案: 混合FTS5 + Retrieval Gate",
            }
            for key in ("full_history", "no_fts", "pure_trigram", "nyx_hybrid_gate"):
                s = stats[key]
                recall = s["hits"] / memory_cases_count * 100.0
                cjk2_recall = s["cjk2_hits"] / 4 * 100.0
                cjk3_recall = s["cjk3_hits"] / 4 * 100.0
                tech_recall = s["tech_hits"] / 4 * 100.0
                st_fp_rate = s["st_fp"] / smalltalk_cases_count * 100.0
                avg_extra = _avg(s["extra_tokens"])
                avg_total = always_on_tokens + avg_extra
                token_saving = (1.0 - (avg_total / full_avg_total)) * 100.0
                avg_lat = _avg(s["lat_ms"])
                summary_rows.append(
                    (
                        labels[key],
                        recall,
                        cjk2_recall,
                        cjk3_recall,
                        tech_recall,
                        st_fp_rate,
                        avg_extra,
                        token_saving,
                        avg_lat,
                    )
                )

            print("\n" + "=" * 112)
            print("【Nyx P1 記憶檢索量化基準測試報告（30 天跨月 15 篇日記 + 60 則舊對話，共 20 題評測）】")
            print(f"常駐基準（最近 3 天日記）: {always_on_tokens} tokens | 全量歷史上限: {full_history_tokens} tokens")
            print("-" * 112)
            print(
                f"{'策略名稱':<36} | {'總召回率':>7} | {'2字中文':>7} | {'3+字中文':>8} | "
                f"{'中英技術':>7} | {'寒暄誤觸':>7} | {'平均加注Tok':>10} | {'省Token率':>8} | {'均耗時ms':>7}"
            )
            print("-" * 112)
            for row in summary_rows:
                print(
                    f"{row[0]:<36} | {row[1]:6.1f}% | {row[2]:6.1f}% | {row[3]:7.1f}% | "
                    f"{row[4]:6.1f}% | {row[5]:6.1f}% | {row[6]:10.1f} | {row[7]:7.1f}% | {row[8]:7.2f}"
                )
            print("=" * 112)

            # 嚴格量化驗收斷言
            nyx_s = stats["nyx_hybrid_gate"]
            tri_s = stats["pure_trigram"]
            no_fts_s = stats["no_fts"]

            nyx_recall = nyx_s["hits"] / memory_cases_count * 100.0
            tri_cjk2_recall = tri_s["cjk2_hits"] / 4 * 100.0
            nyx_cjk2_recall = nyx_s["cjk2_hits"] / 4 * 100.0
            nyx_avg_total = always_on_tokens + _avg(nyx_s["extra_tokens"])
            nyx_token_saving = (1.0 - (nyx_avg_total / full_avg_total)) * 100.0
            nyx_avg_lat = _avg(nyx_s["lat_ms"])

            # 1. 無 FTS5 無法召回跨月記憶（0%）
            assert no_fts_s["hits"] == 0
            # 2. Nyx 混合方案總召回率 >= 90%，且顯著優於純 trigram（特別在 2 字中文詞上完全勝出）
            assert nyx_recall >= 90.0, f"Nyx 總召回率不足：{nyx_recall:.1f}%"
            assert nyx_cjk2_recall == 100.0, f"2 字中文詞召回率應達 100%，實際 {nyx_cjk2_recall:.1f}%"
            assert nyx_cjk2_recall > tri_cjk2_recall, "混合方案的 2 字中文召回率應顯著高於純 trigram"
            # 3. 寒暄誤觸發率 == 0%（零過度解讀、寒暄 0 額外 Token）
            assert nyx_s["st_fp"] == 0, "日常寒暄不應觸發 FTS5 檢索"
            # 4. 相較全量歷史注入，Token 節省率 >= 85%
            assert nyx_token_saving >= 85.0, f"Token 節省率不足：{nyx_token_saving:.1f}%"
            # 5. 平均檢索延遲 < 10 ms（零延遲 NAS 友好）
            assert nyx_avg_lat < 10.0, f"平均檢索耗時過高：{nyx_avg_lat:.2f} ms"
            # 6. 確認 format_recalled_snippets 上限有效
            assert format_recalled_snippets(()) == ""
        finally:
            await db.close()

    asyncio.run(_run())
