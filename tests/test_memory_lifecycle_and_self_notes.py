"""P2 里程碑單元測試：記憶生命週期（權重衰減 + Retire/Supersede 軟失效）與 L4 自我認知層（`self_notes`）。

涵蓋驗收項目：
1. 舊版 SQLite 資料庫安全、冪等 `ALTER TABLE` 遷移，不遺失既有資料且不動 `chat_sessions` / `chat_messages`。
2. `UPDATE`（變更）產生 `superseded` 時間軸鏈結（`superseded_by` 指向新 ID）、`UPDATE`（同內容）強化權重、
   `DELETE` 轉為 `retired` 軟失效（絕不硬刪除），且兩者皆不出現在常駐 `extra_memory_block`。
3. DreamCycle 凌晨純 SQL 衰減（0 Token）將長期未提及條目轉為 `archived`，且 FTS5 召回時正確標註
   `[歷史記憶]`／`[已變更舊偏好]`（絕不撈 `retired`），並強化 `archived` 權重自動重新喚醒為 `active`。
4. DreamCycle 搭便車生成選填 `self_note`（空值／null 不寫入、高度重複僅刷新強化時間、超過 20 條自動淘汰最舊未強化）。
5. `self_notes` 嚴格僅在新 Session 第 1 輪注入尾段動態 `reminder`（上限最近 5 條），第 2 輪起不再注入，
   且頂部靜態 `system_instruction` 保持 100% 字節不變。
6. `kuro` / `haruka` / `rin` 全程嚴格隔離，並驗證 `GET /api/debug/memory/{character_id}` 新增欄位。
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import (
    ChatService,
    DailyLLMBudgetGuard,
    DreamCycleScheduler,
    MemoryRetrievalGate,
    build_long_term_memory_block,
)
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions
from nyx.memory import (
    CoreMemoryPatchOp,
    Database,
    FTSMemoryRetriever,
    LongTermMemoryStore,
    MediaStore,
    SessionStore,
)
from nyx.web import create_app


class ScriptedMockProvider(BaseLLMProvider):
    """離線測試用可控 LLM Provider，記錄呼叫內容並依序回傳預設字串。"""

    def __init__(self, responses: list[str] | None = None, *, default_reply: str = "[EMO:neutral] 了解。") -> None:
        self._responses: list[str] = list(responses or [])
        self._default_reply = default_reply
        self.calls: list[tuple[str | None, list[ChatMessage]]] = []

    @property
    def provider_name(self) -> str:
        return "mock-p2"

    @property
    def model_name(self) -> str:
        return "mock-p2-model"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append((system_instruction, list(messages)))
        if self._responses:
            return self._responses.pop(0)
        return self._default_reply

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        reply = await self.generate(messages, system_instruction=system_instruction, options=options)
        yield reply


# =============================================================================
# 1. 舊資料庫安全冪等遷移（不遺失資料且不動短期主表）
# =============================================================================


def test_legacy_database_idempotent_migration_preserves_data(tmp_path: Path) -> None:
    """驗證從不含 P2 欄位的舊版 SQLite 升級時，冪等補齊欄位、保留舊資料且自動回填 FTS5。"""
    db_path = tmp_path / "legacy_v1.db"

    # 手動建立舊版 Schema（無 status / weight / last_mentioned_at / superseded_by / valid_until / self_notes）
    raw_conn = sqlite3.connect(db_path)
    try:
        raw_conn.executescript(
            """
            CREATE TABLE core_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                character_id TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'general',
                content TEXT NOT NULL,
                salience REAL NOT NULL DEFAULT 1.0,
                hits INTEGER NOT NULL DEFAULT 0,
                last_recalled_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE diaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                character_id TEXT NOT NULL,
                diary_date TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                mood TEXT NOT NULL DEFAULT '',
                salience REAL NOT NULL DEFAULT 1.0,
                hits INTEGER NOT NULL DEFAULT 0,
                last_recalled_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE chat_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                character_id TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
                last_active_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                character_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                attachments_json TEXT,
                created_at TEXT NOT NULL
            );
            INSERT INTO core_memory (character_id, category, content, created_at, updated_at)
            VALUES ('kuro', 'general', '使用者舊資料庫時期就愛喝手沖淺焙豆', '2026-01-01T00:00:00+00:00', '2026-01-02T00:00:00+00:00');
            """
        )
        raw_conn.commit()
    finally:
        raw_conn.close()

    async def _run() -> None:
        # 連續開啟連線兩次，驗證 ALTER TABLE 與 FTS5 回填皆 100% 冪等
        for _ in range(2):
            async with Database(db_path) as db:
                store = LongTermMemoryStore(db)
                mems = await store.list_core_memories("kuro")
                assert len(mems) == 1
                item = mems[0]
                assert item.content == "使用者舊資料庫時期就愛喝手沖淺焙豆"
                assert item.status == "active"
                assert item.weight == 1.0
                assert item.last_mentioned_at == "2026-01-02T00:00:00+00:00"
                assert item.superseded_by is None
                assert item.valid_until is None

                # 確認 chat_sessions 與 chat_messages 欄位完全未更動
                async with db.connection.execute("PRAGMA table_info(chat_sessions)") as cur:
                    sess_cols = [str(r["name"]) for r in await cur.fetchall()]
                assert sess_cols == [
                    "id",
                    "character_id",
                    "summary",
                    "summarized_up_to_id",
                    "last_active_at",
                    "created_at",
                ]
                async with db.connection.execute("PRAGMA table_info(chat_messages)") as cur:
                    msg_cols = [str(r["name"]) for r in await cur.fetchall()]
                assert msg_cols == [
                    "id",
                    "session_id",
                    "character_id",
                    "role",
                    "content",
                    "attachments_json",
                    "created_at",
                    "is_ephemeral",
                ]

                # 確認 self_notes 表與 core_memory_fts 皆已就緒且有回填舊資料
                async with db.connection.execute(
                    "SELECT COUNT(*) FROM core_memory_fts_docsize"
                ) as cur:
                    assert int((await cur.fetchone())[0]) == 1  # type: ignore[index]
                assert await store.list_self_notes("kuro") == []

    asyncio.run(_run())


# =============================================================================
# 2. 軟失效演變（Supersede / Retire）與常駐 Prompt 過濾
# =============================================================================


def test_soft_invalidation_supersede_chain_retire_and_active_only_prompt(tmp_path: Path) -> None:
    """驗證 UPDATE 產生 superseded 演變鏈、同內容確認強化權重、DELETE 轉 retired 且不進常駐 Prompt。"""

    async def _run() -> None:
        t0 = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
        t1 = datetime(2026, 2, 5, 10, 0, tzinfo=UTC)
        t2 = datetime(2026, 2, 10, 10, 0, tzinfo=UTC)

        async with Database(tmp_path / "soft_lifecycle.db") as db:
            store = LongTermMemoryStore(db)

            # 1) ADD 兩筆核心記憶
            await store.apply_core_memory_ops(
                "kuro",
                [
                    CoreMemoryPatchOp(action="ADD", content="每天早上習慣喝冰美式", keywords=("冰美式", "咖啡")),
                    CoreMemoryPatchOp(action="ADD", content="最近計畫報名游泳課", keywords=("游泳課", "運動")),
                ],
                now=t0,
            )
            active_0 = await store.list_core_memories("kuro")
            assert len(active_0) == 2
            coffee_id = active_0[0].id
            swim_id = active_0[1].id
            assert active_0[0].weight == 1.0
            assert active_0[0].status == "active"

            # 2) UPDATE 重複確認相同事實 -> 不建立新筆、僅刷新 last_mentioned_at 並 weight + 0.3
            await store.apply_core_memory_ops(
                "kuro",
                [CoreMemoryPatchOp(action="UPDATE", id=coffee_id, content="每天早上習慣喝冰美式！")],
                now=t1,
            )
            all_after_confirm = await store.list_all_core_memories("kuro")
            assert len(all_after_confirm) == 2
            confirmed = next(m for m in all_after_confirm if m.id == coffee_id)
            assert confirmed.status == "active"
            assert confirmed.weight == 1.3
            assert confirmed.last_mentioned_at == t1.isoformat()

            # 3) UPDATE 實質變更偏好 -> 舊筆變 superseded（superseded_by 指向新 ID），新筆為 active
            #    DELETE 游泳課 -> 轉為 retired 軟失效（絕不硬刪除）
            await store.apply_core_memory_ops(
                "kuro",
                [
                    CoreMemoryPatchOp(
                        action="UPDATE",
                        id=coffee_id,
                        content="最近改喝無糖熱紅茶",
                        keywords=("熱紅茶", "無糖"),
                    ),
                    CoreMemoryPatchOp(action="DELETE", id=swim_id),
                ],
                now=t2,
            )

            all_after = await store.list_all_core_memories("kuro")
            assert len(all_after) == 3  # 舊冰美式(superseded) + 游泳課(retired) + 新熱紅茶(active)

            old_coffee = next(m for m in all_after if m.id == coffee_id)
            old_swim = next(m for m in all_after if m.id == swim_id)
            new_tea = next(m for m in all_after if m.id not in (coffee_id, swim_id))

            assert old_coffee.status == "superseded"
            assert old_coffee.superseded_by == new_tea.id
            assert old_coffee.valid_until == t2.isoformat()

            assert new_tea.status == "active"
            assert new_tea.content == "最近改喝無糖熱紅茶"
            assert new_tea.weight >= 1.2
            assert new_tea.last_mentioned_at == t2.isoformat()

            assert old_swim.status == "retired"
            assert old_swim.valid_until == t2.isoformat()

            # 4) 常駐 Prompt 與 active 列表只出現 active 紀錄，絕不含 superseded / retired
            active_final = await store.list_core_memories("kuro")
            assert [m.id for m in active_final] == [new_tea.id]

            block = await build_long_term_memory_block(db, "kuro")
            assert "無糖熱紅茶" in block
            assert "冰美式" not in block
            assert "游泳課" not in block

            counts = await store.get_core_memory_status_counts("kuro")
            assert counts == {"active": 1, "archived": 0, "superseded": 1, "retired": 1}

    asyncio.run(_run())


# =============================================================================
# 3. 純 SQL 權重衰減轉 archived + FTS5 召回強化與自動復活
# =============================================================================


def test_sql_decay_archiving_and_fts5_recall_reactivation(tmp_path: Path) -> None:
    """驗證 DreamCycle 純 SQL 衰減、同日防重複、archived 歸檔退出常駐，以及 FTS5 召回強化復活。"""

    async def _run() -> None:
        t_recent = datetime(2026, 2, 25, 10, 0, tzinfo=UTC)
        t_stale = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
        t_dream = datetime(2026, 2, 28, 3, 35, tzinfo=UTC)
        t_recall = datetime(2026, 2, 28, 20, 0, tzinfo=UTC)

        registry = load_characters(Path("characters"))
        provider = ScriptedMockProvider([])
        budget = DailyLLMBudgetGuard(daily_limit=50)

        async with Database(tmp_path / "decay_recall.db") as db:
            store = LongTermMemoryStore(db)
            retriever = FTSMemoryRetriever(db)
            gate = MemoryRetrievalGate(retriever)
            scheduler = DreamCycleScheduler(
                store=store,
                registry=registry,
                provider=provider,
                budget_guard=budget,
            )

            # 寫入 4 筆記憶：
            # 1. 近期常提記憶（3 天前，不應衰減）
            # 2. 過期但權重仍高（27 天前，weight=1.0 -> 0.95 仍維持 active）
            # 3. 過期且瀕臨歸檔門檻（27 天前，手動設 weight=0.31 -> 0.2945 < 0.3 自動變 archived）
            # 4. 已軟刪除 retired 記憶（絕不可被 FTS5 召回）
            await store.apply_core_memory_ops(
                "kuro",
                [CoreMemoryPatchOp(action="ADD", content="最近正在準備馬拉松訓練", keywords=("馬拉松", "跑步"))],
                now=t_recent,
            )
            await store.apply_core_memory_ops(
                "kuro",
                [
                    CoreMemoryPatchOp(action="ADD", content="家裡養了一隻怕生的黑貓", keywords=("黑貓", "寵物")),
                    CoreMemoryPatchOp(action="ADD", content="曾住在板橋黃昏市場附近", keywords=("板橋", "黃昏市場")),
                    CoreMemoryPatchOp(action="ADD", content="這條已作廢的祕密代號鳳凰", keywords=("鳳凰", "祕密")),
                ],
                now=t_stale,
            )
            all_mems = await store.list_all_core_memories("kuro")
            marathon = next(m for m in all_mems if "馬拉松" in m.content)
            black_cat = next(m for m in all_mems if "黑貓" in m.content)
            banqiao = next(m for m in all_mems if "板橋" in m.content)
            retired_mem = next(m for m in all_mems if "鳳凰" in m.content)

            # 把板橋記憶權重調到 0.31（乘以 0.95 後為 0.2945 < 0.3 進入 archived）；將鳳凰設為 retired
            await db.connection.execute(
                "UPDATE core_memory SET weight = 0.31 WHERE id = ?",
                (banqiao.id,),
            )
            await db.connection.commit()
            await store.apply_core_memory_ops(
                "kuro",
                [CoreMemoryPatchOp(action="DELETE", id=retired_mem.id)],
                now=t_stale,
            )

            # 建立一筆 superseded 舊偏好驗證 FTS5 標註 [已變更舊偏好] 且絕不復活為 active
            await store.apply_core_memory_ops(
                "kuro",
                [CoreMemoryPatchOp(action="ADD", content="以前都用舊款機械鍵盤青軸", keywords=("機械鍵盤", "青軸"))],
                now=t_stale,
            )
            kb_old = next(m for m in await store.list_all_core_memories("kuro") if "青軸" in m.content)
            await store.apply_core_memory_ops(
                "kuro",
                [CoreMemoryPatchOp(action="UPDATE", id=kb_old.id, content="現在改用靜音茶軸鍵盤", keywords=("鍵盤", "靜音茶軸"))],
                now=t_recent,
            )

            # 執行 DreamCycle 凌晨週期（昨日無對話 -> 0 次 LLM 呼叫，但仍會執行純 SQL 權重衰減！）
            await scheduler.run_if_due(now=t_dream)
            assert len(provider.calls) == 0
            assert budget.used_today == 0

            # 同一天再執行一次 run_if_due 不應重複衰減
            await scheduler.run_if_due(now=t_dream + timedelta(minutes=10))

            after_decay = {m.id: m for m in await store.list_all_core_memories("kuro")}
            assert after_decay[marathon.id].weight == 1.0  # 3 天內未超 7 天 -> 不衰減
            assert after_decay[black_cat.id].weight == 0.95  # 衰減一次 -> 仍為 active
            assert after_decay[black_cat.id].status == "active"
            assert after_decay[banqiao.id].weight == 0.2945  # < 0.3 -> 自動轉 archived！
            assert after_decay[banqiao.id].status == "archived"

            # archived 記憶已退出常駐 extra_memory_block
            ltm_block_before = await build_long_term_memory_block(db, "kuro")
            assert "板橋" not in ltm_block_before
            assert "馬拉松" in ltm_block_before

            # 驗證 retired 記憶絕不會被 FTS5 召回
            res_retired = await gate.retrieve("kuro", "還記得祕密代號鳳凰嗎？", now=t_recall)
            assert not any("鳳凰" in s.content for s in res_retired.snippets)

            # 驗證 superseded 舊偏好被 FTS5 召回時標註 [已變更舊偏好]，且狀態維持 superseded 不會復活
            res_sup = await gate.retrieve("kuro", "還記得我以前用的青軸機械鍵盤嗎？", now=t_recall)
            assert res_sup.triggered is True
            assert "[已變更舊偏好]" in res_sup.formatted_block
            assert "青軸" in res_sup.formatted_block
            kb_after = next(m for m in await store.list_all_core_memories("kuro") if m.id == kb_old.id)
            assert kb_after.status == "superseded"

            # 驗證 archived 記憶（2 字中文「板橋」）被 FTS5 召回並標註 [歷史記憶]，
            # 且權重強化 +0.5（0.2945 + 0.5 = 0.7945 >= 0.5）自動重新轉回 active！
            res_arch = await gate.retrieve("kuro", "還記得我之前住板橋嗎？", now=t_recall)
            assert res_arch.triggered is True
            assert "[歷史記憶]" in res_arch.formatted_block
            assert "板橋" in res_arch.formatted_block

            banqiao_revived = next(m for m in await store.list_all_core_memories("kuro") if m.id == banqiao.id)
            assert banqiao_revived.status == "active"
            assert banqiao_revived.weight == 0.7945
            assert banqiao_revived.last_mentioned_at == t_recall.isoformat()
            assert banqiao_revived.hits == 1

            # 重新復活後即刻回到常駐 extra_memory_block
            ltm_block_after = await build_long_term_memory_block(db, "kuro")
            assert "板橋" in ltm_block_after

    asyncio.run(_run())


# =============================================================================
# 4. DreamCycle 搭便車寫入選填 self_note（空值跳過、重複強化、20 條上限淘汰）
# =============================================================================


def test_dream_cycle_self_note_piggyback_dedup_and_cap_eviction(tmp_path: Path) -> None:
    """驗證 DreamCycle 零額外呼叫寫入 self_note，空值不寫入、高度重複僅刷新時間、超 20 條自動淘汰最舊。"""

    async def _run() -> None:
        from conftest import build_test_characters_dir

        registry = load_characters(build_test_characters_dir(tmp_path))
        budget = DailyLLMBudgetGuard(daily_limit=50)

        day1_msg_time = datetime(2026, 2, 10, 15, 0, tzinfo=UTC)
        day1_dream_time = datetime(2026, 2, 11, 3, 40, tzinfo=UTC)
        day2_msg_time = datetime(2026, 2, 11, 15, 0, tzinfo=UTC)
        day2_dream_time = datetime(2026, 2, 12, 3, 40, tzinfo=UTC)

        # 第 1 天（registry 依字母序掃描：haruka 先於 kuro）：
        # haruka 回傳 null、kuro 有 self_note -> 皆 0 額外 LLM 呼叫
        # 第 2 天：kuro 回傳空字串 self_note -> 不應新增
        provider = ScriptedMockProvider(
            [
                json.dumps(
                    {
                        "content": "今天跟他聊了甜點店的新品，氣氛很輕鬆。",
                        "keywords": ["甜點", "輕鬆"],
                        "self_note": None,
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "content": "今天聊了很久，發現他遇到工作瓶頸時其實只需要有人靜靜聽他說完。",
                        "keywords": ["工作", "傾聽", "瓶頸"],
                        "self_note": "他煩惱時我少急著給建議，先陪著聽他講完會更有默契。",
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "content": "今天只是簡單互道晚安，平靜的一天。",
                        "keywords": ["晚安", "日常"],
                        "self_note": "",
                    },
                    ensure_ascii=False,
                ),
            ]
        )

        async with Database(tmp_path / "self_notes.db") as db:
            store = LongTermMemoryStore(db)
            sess_store = SessionStore(db)
            scheduler = DreamCycleScheduler(
                store=store,
                registry=registry,
                provider=provider,
                budget_guard=budget,
            )

            k_sess = await sess_store.create_session("kuro", now=day1_msg_time)
            await sess_store.append_message("kuro", k_sess.id, "user", "最近專案壓力好大，想找人吐個苦水。", now=day1_msg_time)
            h_sess = await sess_store.create_session("haruka", now=day1_msg_time)
            await sess_store.append_message("haruka", h_sess.id, "user", "這家甜點店新出的布丁好好吃！", now=day1_msg_time)

            generated_d1 = await scheduler.run_if_due(now=day1_dream_time)
            assert set(generated_d1) == {"kuro", "haruka"}
            # 共 2 角色寫日記 -> 僅消耗 2 次 LLM 呼叫（self_note 完全搭便車，0 額外呼叫）
            assert len(provider.calls) == 2

            kuro_notes = await store.list_self_notes("kuro")
            assert len(kuro_notes) == 1
            assert "先陪著聽他講完" in kuro_notes[0].content
            # haruka 回傳 null -> 不寫入 self_notes
            assert await store.list_self_notes("haruka") == []

            # 第 2 天 kuro 回傳空字串 self_note -> 不增加筆數
            await sess_store.append_message("kuro", k_sess.id, "user", "今天累了先睡，晚安。", now=day2_msg_time)
            await scheduler.run_if_due(now=day2_dream_time)
            assert len(await store.list_self_notes("kuro")) == 1

            # 高度重複內容 -> 不新增條目，僅刷新 last_reinforced_at
            t_reinforce = datetime(2026, 2, 13, 4, 0, tzinfo=UTC)
            reinforced = await store.add_or_reinforce_self_note(
                "kuro",
                "他煩惱時我少急著給建議，先陪著聽他講完會更有默契",
                now=t_reinforce,
            )
            assert reinforced is not None
            assert reinforced.id == kuro_notes[0].id
            assert reinforced.last_reinforced_at == t_reinforce.isoformat()
            assert len(await store.list_self_notes("kuro")) == 1

            # 超過 20 條自動淘汰最舊未強化條目（使用 22 句語意與字面皆不同的真實體悟）
            base_t = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
            distinct_notes = [
                "聊貓咪趣事時我可以多裝可愛附和。",
                "早上他剛起床別拋太燒腦的技術題。",
                "陽明山夜景是我跟他最有共鳴的話題。",
                "除錯卡關太久就提醒他起身喝水。",
                "下雨天適合安靜放點柔和雨聲音樂。",
                "聊鍵盤軸體時聽他講細節別急著插話。",
                "深夜寫程式我只要輕聲陪伴就夠了。",
                "週末聊抹茶烘焙可以順手問食譜進度。",
                "看海吹風時他語氣會變得特別溫柔。",
                "書桌整理乾淨後誇一句他會很有成就感。",
                "慢跑完五公里記得替他加油打氣。",
                "誠品買新書時問他最喜歡哪個章節。",
                "露營焚火故事講到一半別打斷節奏。",
                "底片相機拍完洗照片他最期待開箱。",
                "半夜聊拉麵會害他肚子餓要克制點。",
                "搭捷運太擠時先同理辛苦再逗他笑。",
                "規劃長途旅行我幫他記重點別囉嗦。",
                "十一點半一到就溫柔催他去睡覺。",
                "偶爾接個冷笑話能瞬間緩解緊繃情緒。",
                "沉默的時候不需要急著找話題填滿。",
                "補眠到中午別吐槽他懶要說睡飽真好。",
                "跨年倒數時一起許願特別有儀式感。",
            ]
            for idx, note_text in enumerate(distinct_notes):
                await store.add_or_reinforce_self_note(
                    "rin",
                    note_text,
                    now=base_t + timedelta(hours=idx),
                )

            # 剛新增完 22 條時，最舊的 2 條（「貓咪趣事」「剛起床」）已被淘汰，總數嚴格為 20
            rin_notes = await store.list_self_notes("rin")
            assert len(rin_notes) == 20
            all_rin_text = "\n".join(n.content for n in rin_notes)
            assert "貓咪趣事" not in all_rin_text
            assert "剛起床" not in all_rin_text
            assert "跨年倒數" in all_rin_text

            # 把現在最舊的第 3 條（「陽明山夜景」）強化刷新後再新增 1 條新體悟 -> 陽明山應被保留，改淘汰第 4 條（「除錯卡關」）
            await store.add_or_reinforce_self_note(
                "rin",
                "陽明山夜景是我跟他最有共鳴的話題。",
                now=base_t + timedelta(hours=30),
            )
            await store.add_or_reinforce_self_note(
                "rin",
                "一起觀察冬季星座時他眼睛會發亮。",
                now=base_t + timedelta(hours=31),
            )
            rin_notes_after = await store.list_self_notes("rin")
            assert len(rin_notes_after) == 20
            texts_after = "\n".join(n.content for n in rin_notes_after)
            assert "陽明山夜景" in texts_after
            assert "冬季星座" in texts_after
            assert "除錯卡關" not in texts_after

    asyncio.run(_run())


# =============================================================================
# 5. self_notes 僅新 Session 第 1 輪動態注入 + Prompt Cache 100% 穩定
# =============================================================================


def test_self_notes_injected_only_on_first_turn_and_preserves_prompt_cache(tmp_path: Path) -> None:
    """驗證 self_notes 僅於新 Session 首輪進入尾段動態 reminder，第 2 輪起不注入，且頂部 system_instruction 字節不變。"""

    async def _run() -> None:
        from conftest import build_test_characters_dir

        registry = load_characters(build_test_characters_dir(tmp_path))
        media_store = MediaStore(tmp_path / "media")
        provider = ScriptedMockProvider(default_reply="[EMO:soft] 嗯，我在聽。")

        async with Database(tmp_path / "opening_notes.db") as db:
            store = LongTermMemoryStore(db)
            session_store = SessionStore(db)
            base_t = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

            # 為 kuro 寫入 7 條體悟（首輪應只注入最新 5 條，不含最舊 2 條）
            # 同時為 haruka 寫入專屬體悟驗證隔離
            for idx in range(1, 8):
                await store.add_or_reinforce_self_note(
                    "kuro",
                    f"黑曜體悟編號{idx}：記住第{idx}個相處細節。",
                    now=base_t + timedelta(minutes=idx),
                )
            await store.add_or_reinforce_self_note(
                "haruka",
                "晴香專屬體悟：聊天要多稱讚他的穿搭。",
                now=base_t + timedelta(minutes=10),
            )

            service = ChatService(
                registry=registry,
                media_store=media_store,
                provider=provider,
                session_store=session_store,
                enable_long_term_memory=True,
                enable_fts_retrieval=True,
            )

            # Session 1 - 第 1 輪：必須在尾段 reminder 注入最新 5 條，且絕不可進頂部 system_instruction
            await service.chat("kuro", "早安！", now=base_t + timedelta(hours=1))
            sys_s1_t1, msgs_s1_t1 = provider.calls[0]
            assert sys_s1_t1 is not None
            assert "關於我自己的相處體悟" not in sys_s1_t1
            assert "黑曜體悟" not in sys_s1_t1
            assert "晴香專屬體悟" not in sys_s1_t1

            reminder_s1_t1 = msgs_s1_t1[-2].text_content
            assert "【關於我自己的相處體悟（僅開場回憶）】" in reminder_s1_t1
            assert "黑曜體悟編號7" in reminder_s1_t1
            assert "黑曜體悟編號3" in reminder_s1_t1
            assert "黑曜體悟編號2" not in reminder_s1_t1  # 超過 5 條上限
            assert "黑曜體悟編號1" not in reminder_s1_t1
            assert "晴香專屬體悟" not in reminder_s1_t1  # 嚴格隔離

            # Session 1 - 第 2 輪（同一視窗）：絕不可再注入 self_notes，且頂部 system_instruction 100% 字節相等
            await service.chat("kuro", "好喔", now=base_t + timedelta(hours=1, minutes=5))
            sys_s1_t2, msgs_s1_t2 = provider.calls[1]
            assert sys_s1_t2 == sys_s1_t1
            reminder_s1_t2 = msgs_s1_t2[-2].text_content
            assert "關於我自己的相處體悟" not in reminder_s1_t2
            assert "黑曜體悟" not in reminder_s1_t2

            # Session 2 - 第 1 輪（超過 60 分鐘自動切分新視窗）：重新喚醒一次，頂部靜態前綴依然 100% 不變
            await service.chat("kuro", "晚安！", now=base_t + timedelta(hours=3))
            sys_s2_t1, msgs_s2_t1 = provider.calls[2]
            assert sys_s2_t1 == sys_s1_t1
            reminder_s2_t1 = msgs_s2_t1[-2].text_content
            assert "【關於我自己的相處體悟（僅開場回憶）】" in reminder_s2_t1
            assert "黑曜體悟編號7" in reminder_s2_t1

    asyncio.run(_run())


# =============================================================================
# 6. 三角色嚴格隔離 + GET /api/debug/memory/{character_id} 端點驗證
# =============================================================================


def test_debug_memory_endpoint_and_three_character_strict_isolation(tmp_path: Path) -> None:
    """驗證 `/api/debug/memory/{character_id}` 完整回傳生命週期欄位、狀態計數與 self_notes，且三角色嚴格隔離。"""
    from conftest import build_test_characters_dir

    settings = Settings(
        characters_dir=build_test_characters_dir(tmp_path),
        db_path=tmp_path / "web_p2.db",
        media_dir=tmp_path / "media",
    )
    app = create_app(
        settings=settings,
        provider=ScriptedMockProvider(),
        summarizer_provider=ScriptedMockProvider(),
        enable_dream_loop=False,
    )

    with TestClient(app) as client:
        container = app.state.nyx
        t0 = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
        t1 = datetime(2026, 2, 20, 10, 0, tzinfo=UTC)

        async def _seed() -> None:
            ltm = container.long_term_store
            # kuro：1 active + 1 superseded + 1 retired + 1 archived + 1 self_note
            await ltm.apply_core_memory_ops(
                "kuro",
                [
                    CoreMemoryPatchOp(action="ADD", content="舊偏好：愛喝全糖珍奶", keywords=("珍奶",)),
                    CoreMemoryPatchOp(action="ADD", content="過時目標：今年學小提琴", keywords=("小提琴",)),
                    CoreMemoryPatchOp(action="ADD", content="遠古回憶：曾去過澎湖看煙火", keywords=("澎湖", "煙火")),
                ],
                now=t0,
            )
            k_all = await ltm.list_all_core_memories("kuro")
            boba_id = next(m.id for m in k_all if "珍奶" in m.content)
            violin_id = next(m.id for m in k_all if "小提琴" in m.content)
            penghu_id = next(m.id for m in k_all if "澎湖" in m.content)

            await ltm.apply_core_memory_ops(
                "kuro",
                [
                    CoreMemoryPatchOp(action="UPDATE", id=boba_id, content="新偏好：改喝無糖烏龍茶", keywords=("烏龍茶",)),
                    CoreMemoryPatchOp(action="DELETE", id=violin_id),
                ],
                now=t1,
            )
            await container.database.connection.execute(
                "UPDATE core_memory SET weight = 0.25 WHERE id = ?",
                (penghu_id,),
            )
            await container.database.connection.commit()
            await ltm.decay_core_memories("kuro", now=t1)
            await ltm.add_or_reinforce_self_note("kuro", "黑曜體悟：他喜歡直球簡短的回覆。", now=t1)

            # haruka & rin 專屬資料
            await ltm.apply_core_memory_ops(
                "haruka",
                [CoreMemoryPatchOp(action="ADD", content="晴香限定記憶：愛吃芒果冰", keywords=("芒果冰",))],
                now=t1,
            )
            await ltm.add_or_reinforce_self_note("haruka", "晴香體悟：多分享可愛的日常。", now=t1)
            await ltm.apply_core_memory_ops(
                "rin",
                [CoreMemoryPatchOp(action="ADD", content="凜限定記憶：喜歡深夜打電動", keywords=("打電動",))],
                now=t1,
            )
            await ltm.add_or_reinforce_self_note("rin", "凜體悟：一起吐槽最好玩。", now=t1)

        asyncio.run(_seed())

        # 檢查 kuro 的 Debug 回傳結構
        res_kuro = client.get("/api/debug/memory/kuro")
        assert res_kuro.status_code == 200
        body = res_kuro.json()

        assert body["core_memory_counts"] == {
            "active": 1,
            "archived": 1,
            "superseded": 1,
            "retired": 1,
        }
        assert len(body["core_memory"]) == 1
        active_item = body["core_memory"][0]
        assert active_item["content"] == "新偏好：改喝無糖烏龍茶"
        assert active_item["status"] == "active"
        assert active_item["weight"] == 1.2
        assert active_item["superseded_by"] is None
        assert active_item["last_mentioned_at"] == t1.isoformat()

        history_by_status = {item["status"]: item for item in body["core_memory_history"]}
        assert set(history_by_status.keys()) == {"archived", "superseded", "retired"}
        assert history_by_status["superseded"]["superseded_by"] == active_item["id"]
        assert "澎湖" in history_by_status["archived"]["content"]
        assert "小提琴" in history_by_status["retired"]["content"]

        assert len(body["self_notes"]) == 1
        assert "黑曜體悟" in body["self_notes"][0]["content"]

        # 嚴格檢查 haruka 與 rin 完全不互混
        res_haruka = client.get("/api/debug/memory/haruka").json()
        res_rin = client.get("/api/debug/memory/rin").json()
        assert res_haruka["core_memory_counts"] == {"active": 1, "archived": 0, "superseded": 0, "retired": 0}
        assert "芒果冰" in res_haruka["core_memory"][0]["content"]
        assert "晴香體悟" in res_haruka["self_notes"][0]["content"]
        assert "黑曜" not in json.dumps(res_haruka, ensure_ascii=False)
        assert "凜" not in json.dumps(res_haruka, ensure_ascii=False)

        assert res_rin["core_memory_counts"] == {"active": 1, "archived": 0, "superseded": 0, "retired": 0}
        assert "打電動" in res_rin["core_memory"][0]["content"]
        assert "凜體悟" in res_rin["self_notes"][0]["content"]
        assert "黑曜" not in json.dumps(res_rin, ensure_ascii=False)
        assert "晴香" not in json.dumps(res_rin, ensure_ascii=False)
