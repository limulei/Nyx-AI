"""雙層長期記憶（Post-Turn Extraction + DreamCycle）與 extra_memory_block 單元測試。

涵蓋驗收項目：
1. Schema 驗證：`core_memory`、`memory_cursors`、`diaries`（含 UNIQUE 索引）完整建立，且完全不更動 `chat_sessions` / `chat_messages`。
2. 短寒暄（<20 字）直接推進 `last_extracted_msg_id` 游標但不呼叫 LLM。
3. 防抖動閒置計時器重置與滿 10 輪即時觸發，正確執行 ADD / UPDATE / DELETE 與 keywords 寫入，且不同 character_id 嚴格隔離（含 30 條上限提示與失敗不推進游標）。
4. 每日背景 LLM 呼叫上限防呆護欄生效（超限記錄 warning 並跳過，換日自動歸零）。
5. DreamCycle 對昨日有對話角色生成第一人稱日記並防重複寫入（UNIQUE），昨日無對話者跳過，並驗證 FastAPI lifespan 啟動與優雅關閉。
6. `build_long_term_memory_block(db, character_id)` 正確格式化 `core_memory` + 最近 3 天 `diaries`（日期由舊到新）並自動注入 `ChatService` 的 `extra_memory_block`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import (
    ChatService,
    DailyLLMBudgetGuard,
    DreamCycleScheduler,
    PostTurnExtractor,
    build_long_term_memory_block,
)
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions
from nyx.memory import (
    CoreMemoryPatchOp,
    Database,
    LongTermMemoryStore,
    MediaStore,
    SessionStore,
)


@dataclass
class RecordedLLMCall:
    """記錄 Mock Provider 收到的單次呼叫內容。"""

    system_instruction: str | None
    messages: list[ChatMessage]


class ScriptedLLMProvider(BaseLLMProvider):
    """離線單元測試用可控 LLM Provider（依序回傳預設字串或拋出模擬例外）。"""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses: list[str | Exception] = list(responses)
        self.calls: list[RecordedLLMCall] = []

    @property
    def provider_name(self) -> str:
        return "mock-ltm"

    @property
    def model_name(self) -> str:
        return "mock-cheap-model"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append(RecordedLLMCall(system_instruction, list(messages)))
        if not self._responses:
            return '{"ops": []}'
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        yield await self.generate(
            messages, system_instruction=system_instruction, options=options
        )


async def test_schema_long_term_tables_and_untouched_short_term_tables(tmp_path: Path) -> None:
    """確認新增 memory_cursors、補齊 keywords/content 與 UNIQUE 索引，且不動 chat_sessions/chat_messages。"""
    async with Database(tmp_path / "nyx.db") as db:
        async with db.connection.execute("PRAGMA table_info(chat_messages);") as cur:
            chat_msg_cols = [str(row["name"]) for row in await cur.fetchall()]
        assert chat_msg_cols == [
            "id",
            "session_id",
            "character_id",
            "role",
            "content",
            "attachments_json",
            "created_at",
            "is_ephemeral",
        ]

        async with db.connection.execute("PRAGMA table_info(memory_cursors);") as cur:
            cursor_cols = [str(row["name"]) for row in await cur.fetchall()]
        assert cursor_cols == ["character_id", "last_extracted_msg_id", "updated_at"]

        async with db.connection.execute("PRAGMA table_info(core_memory);") as cur:
            core_cols = {str(row["name"]) for row in await cur.fetchall()}
        assert {"id", "character_id", "content", "keywords", "created_at", "updated_at"}.issubset(
            core_cols
        )

        async with db.connection.execute("PRAGMA table_info(diaries);") as cur:
            diary_cols = {str(row["name"]) for row in await cur.fetchall()}
        assert {"id", "character_id", "diary_date", "content", "keywords", "created_at"}.issubset(
            diary_cols
        )

        async with db.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'uq_diaries_char_date'"
        ) as cur:
            assert await cur.fetchone() is not None


async def test_short_greeting_under_20_chars_advances_cursor_without_llm(tmp_path: Path) -> None:
    """驗收情境 1：總字數 < 20 字的純寒暄直接推進游標且零成本跳過 LLM 呼叫。"""
    provider = ScriptedLLMProvider(['{"ops": []}'])
    budget = DailyLLMBudgetGuard(daily_limit=50)

    async with Database(tmp_path / "nyx.db") as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)
        extractor = PostTurnExtractor(
            store=ltm_store,
            provider=provider,
            budget_guard=budget,
            min_chars=20,
        )

        sess = await session_store.create_session("kuro")
        await session_store.append_message("kuro", sess.id, "user", "早安")
        m2 = await session_store.append_message("kuro", sess.id, "assistant", "[EMO:NEUTRAL] 早安啊。")

        called_llm = await extractor.extract_once("kuro")
        assert called_llm is False
        assert len(provider.calls) == 0
        assert budget.used_today == 0
        # 游標已推進至最新訊息，避免重複掃描
        assert await ltm_store.get_cursor("kuro") == m2.id


async def test_debounce_timer_and_10_turn_trigger_patch_ops_and_isolation(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """驗收情境 2：防抖動計時器重置 + 滿 10 輪即時觸發 + ADD/UPDATE/DELETE 與角色嚴格隔離。"""
    # Part A：防抖動閒置計時器重置與 ADD 寫入
    add_response = json.dumps(
        {
            "ops": [
                {
                    "action": "ADD",
                    "content": "使用者買了一支名為北極星的紅色手沖咖啡壺",
                    "keywords": ["咖啡壺", "北極星", "紅色"],
                },
                {
                    "action": "ADD",
                    "content": "使用者週末計畫去陽明山露營",
                    "keywords": ["陽明山", "露營"],
                },
            ]
        },
        ensure_ascii=False,
    )
    provider = ScriptedLLMProvider([add_response])
    budget = DailyLLMBudgetGuard(daily_limit=50)

    async with Database(tmp_path / "nyx.db") as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)

        # 使用短計時器（0.08s）驗證防抖動重置行為
        debounce_extractor = PostTurnExtractor(
            store=ltm_store,
            provider=provider,
            budget_guard=budget,
            idle_seconds=0.08,
            turn_threshold=10,
        )

        kuro_sess = await session_store.create_session("kuro")
        await session_store.append_message(
            "kuro", kuro_sess.id, "user", "我剛買了一支紅色的手沖咖啡壺，外號叫北極星！"
        )
        await session_store.append_message(
            "kuro", kuro_sess.id, "assistant", "[EMO:DEADPAN] 名字還挺中二的。"
        )
        await debounce_extractor.notify_turn_saved("kuro")

        # 過了 0.04s（未到 0.08s）送出第二輪 -> 應重置防抖動計時器，不得提前觸發
        await asyncio.sleep(0.04)
        assert len(provider.calls) == 0

        await session_store.append_message(
            "kuro", kuro_sess.id, "user", "對了，我這週末還打算帶著它去陽明山露營。"
        )
        m4 = await session_store.append_message(
            "kuro", kuro_sess.id, "assistant", "[EMO:SMIRK] 記得帶防風板跟瓦斯罐。"
        )
        await debounce_extractor.notify_turn_saved("kuro")

        # 重置後再等 0.04s 仍不應觸發；等計時器到期後應只觸發 1 次合併萃取
        await asyncio.sleep(0.04)
        assert len(provider.calls) == 0
        await debounce_extractor.wait_all(include_timers=True)

        assert len(provider.calls) == 1
        assert debounce_extractor.active_task_count == 0
        assert debounce_extractor.pending_timer_count == 0
        assert await ltm_store.get_cursor("kuro") == m4.id

        kuro_mems = await ltm_store.list_core_memories("kuro")
        assert len(kuro_mems) == 2
        assert kuro_mems[0].keywords == "咖啡壺 北極星 紅色"
        assert kuro_mems[1].keywords == "陽明山 露營"
        assert await ltm_store.list_core_memories("haruka") == []

        # 為 haruka 新增一條專屬記憶，後續驗證 kuro 的 UPDATE/DELETE 絕無法影響 haruka
        await ltm_store.apply_core_memory_ops(
            "haruka",
            [
                CoreMemoryPatchOp(
                    action="ADD",
                    content="晴香專屬：使用者喜歡草莓蛋糕",
                    keywords=("草莓蛋糕", "甜點"),
                )
            ],
        )
        haruka_mem_id = (await ltm_store.list_core_memories("haruka"))[0].id

        # Part B：滿 10 輪（20 則）不等 180 秒閒置，直接觸發 UPDATE + DELETE（含嘗試越權刪除 haruka ID）
        patch_response = json.dumps(
            {
                "ops": [
                    {
                        "action": "UPDATE",
                        "id": kuro_mems[0].id,
                        "content": "使用者常使用名為北極星的紅色手沖壺在家與露營沖煮淺焙豆",
                        "keywords": ["手沖壺", "北極星", "淺焙豆"],
                    },
                    {
                        "action": "DELETE",
                        "id": kuro_mems[1].id,
                    },
                    {
                        # 刻意模擬模型輸出別人的 ID，底層 SQL WHERE character_id = ? 必須擋下
                        "action": "DELETE",
                        "id": haruka_mem_id,
                    },
                ]
            },
            ensure_ascii=False,
        )
        burst_provider = ScriptedLLMProvider([patch_response])
        burst_extractor = PostTurnExtractor(
            store=ltm_store,
            provider=burst_provider,
            budget_guard=budget,
            idle_seconds=180.0,  # 3 分鐘，確認不是靠計時器而是滿 10 輪立即觸發
            turn_threshold=10,
        )

        last_burst_id = 0
        for idx in range(1, 11):
            await session_store.append_message(
                "kuro", kuro_sess.id, "user", f"第 {idx} 輪深度討論淺焙手沖參數與裝備調整"
            )
            assistant_msg = await session_store.append_message(
                "kuro", kuro_sess.id, "assistant", f"[EMO:NEUTRAL] 收到第 {idx} 輪手沖紀錄。"
            )
            last_burst_id = assistant_msg.id
            await burst_extractor.notify_turn_saved("kuro")

        # 不等待 180 秒計時器，只需 wait_all(include_timers=False) 即應完成背景萃取
        await burst_extractor.wait_all(include_timers=False)
        assert burst_extractor.pending_timer_count == 0
        assert burst_extractor.active_task_count == 0
        assert len(burst_provider.calls) == 1
        assert await ltm_store.get_cursor("kuro") == last_burst_id

        kuro_after = await ltm_store.list_core_memories("kuro")
        assert len(kuro_after) == 1
        assert "淺焙豆" in kuro_after[0].content
        assert kuro_after[0].keywords == "手沖壺 北極星 淺焙豆"

        # 確認 haruka 的核心記憶完全不受影響
        haruka_after = await ltm_store.list_core_memories("haruka")
        assert len(haruka_after) == 1
        assert haruka_after[0].id == haruka_mem_id

        # Part C：達 30 條上限提示 + 模型回傳壞 JSON 時不推進游標
        rin_sess = await session_store.create_session("rin")
        await ltm_store.apply_core_memory_ops(
            "rin",
            [
                CoreMemoryPatchOp(action="ADD", content=f"既有記憶 #{i}", keywords=(f"詞{i}",))
                for i in range(1, 31)
            ],
        )
        await session_store.append_message(
            "rin", rin_sess.id, "user", "我們下週還要去環島騎腳踏車順便吃遍各大夜市小吃！"
        )
        await session_store.append_message(
            "rin", rin_sess.id, "assistant", "[EMO:EXCITED] 衝啦！環島吃夜市超讚！"
        )

        bad_json_provider = ScriptedLLMProvider(["這不是合法 JSON 喔"])
        cap_extractor = PostTurnExtractor(
            store=ltm_store,
            provider=bad_json_provider,
            budget_guard=budget,
            max_core_memories=30,
        )
        with caplog.at_level(logging.ERROR):
            ok = await cap_extractor.extract_once("rin")

        assert ok is False
        assert len(bad_json_provider.calls) == 1
        assert "容量上限警告" in bad_json_provider.calls[0].messages[0].text_content
        assert "30/30" in bad_json_provider.calls[0].messages[0].text_content
        # JSON 解析失敗絕不可推進游標
        assert await ltm_store.get_cursor("rin") == 0
        assert any("JSON 解析失敗" in rec.message for rec in caplog.records)


async def test_daily_background_llm_budget_guard_and_rollover(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """驗收情境 3：每日背景 LLM 呼叫上限防呆生效，超限記 warning 並跳過，換日後重置。"""
    current_dt = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    budget = DailyLLMBudgetGuard(daily_limit=2, clock=lambda: current_dt)
    provider = ScriptedLLMProvider(['{"ops": []}', '{"ops": []}', '{"ops": []}'])

    async with Database(tmp_path / "nyx.db") as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)
        extractor = PostTurnExtractor(
            store=ltm_store,
            provider=provider,
            budget_guard=budget,
            clock=lambda: current_dt,
        )

        # 建立三個角色的長對話，但每日總上限只給 2 次
        for cid in ("kuro", "haruka", "rin"):
            sess = await session_store.create_session(cid, now=current_dt)
            await session_store.append_message(
                cid,
                sess.id,
                "user",
                f"{cid} 的一則超過二十字的完整長對話測試內容用來消耗背景額度。",
                now=current_dt,
            )

        with caplog.at_level(logging.WARNING):
            assert await extractor.extract_once("kuro") is True
            assert await extractor.extract_once("haruka") is True
            # 第 3 次應被單日上限擋下，不呼叫 LLM 且游標維持 0
            assert await extractor.extract_once("rin") is False

        assert len(provider.calls) == 2
        assert budget.used_today == 2
        assert budget.remaining_today == 0
        assert await ltm_store.get_cursor("rin") == 0
        assert any("已達每日背景 LLM 呼叫上限" in rec.message for rec in caplog.records)

        # 換到隔天 -> 額度自動歸零，rin 可順利萃取
        current_dt = current_dt + timedelta(days=1)
        assert await extractor.extract_once("rin") is True
        assert len(provider.calls) == 3
        assert budget.used_today == 1


async def test_dream_cycle_diary_generation_skip_inactive_unique_and_lifespan(
    tmp_path: Path,
) -> None:
    """驗收情境 4：DreamCycle 為昨日有對話角色寫日記、跳過無對話者、防重複 UNIQUE 與 lifespan 優雅關閉。"""
    from conftest import build_test_characters_dir

    registry = load_characters(build_test_characters_dir(tmp_path))

    haruka_diary_json = json.dumps(
        {
            "content": "今天聽你分享加班後終於吃到最後一塊草莓蛋糕，替你覺得好幸運。希望你晚上好好休息，明天也能順利。",
            "keywords": ["加班", "草莓蛋糕", "小幸運", "溫暖"],
        },
        ensure_ascii=False,
    )
    kuro_diary_json = json.dumps(
        {
            "content": "這傢伙今天又把新買的紅色手沖壺拿出來炫耀，還說要去陽明山吹冷風。雖然嘴上吐槽，但還是幫他把裝備盲點都列了一遍。",
            "keywords": ["手沖壺", "陽明山", "露營", "吐槽"],
        },
        ensure_ascii=False,
    )
    provider = ScriptedLLMProvider([haruka_diary_json, kuro_diary_json])
    budget = DailyLLMBudgetGuard(daily_limit=50)

    yesterday = datetime(2026, 11, 27, 20, 0, tzinfo=UTC)
    before_trigger = datetime(2026, 11, 28, 3, 20, tzinfo=UTC)
    after_trigger = datetime(2026, 11, 28, 3, 35, tzinfo=UTC)

    async with Database(tmp_path / "nyx.db") as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)

        # 只有 haruka 與 kuro 在昨日（2026-11-27）有對話；rin 昨日無對話！
        for cid, msg_text in (
            ("haruka", "今天加班好累，不過買到最後一塊草莓蛋糕超開心！"),
            ("kuro", "我買了紅色手沖壺，這週末要帶去陽明山露營。"),
        ):
            sess = await session_store.create_session(cid, now=yesterday)
            await session_store.append_message(cid, sess.id, "user", msg_text, now=yesterday)
            await session_store.append_message(
                cid, sess.id, "assistant", "[EMO:NEUTRAL] 收到。", now=yesterday
            )

        scheduler = DreamCycleScheduler(
            store=ltm_store,
            registry=registry,
            provider=provider,
            budget_guard=budget,
            check_interval_seconds=600.0,
            trigger_hour=3,
            trigger_minute=30,
            clock=lambda: before_trigger,
        )

        # 03:20 尚未跨過 03:30 -> 不觸發
        assert await scheduler.run_if_due(now=before_trigger) == []
        assert len(provider.calls) == 0

        # 03:35 跨過 03:30 -> 僅為 haruka 與 kuro 生成 2026-11-27 日記，跳過昨日無對話的 rin
        generated = await scheduler.run_if_due(now=after_trigger)
        assert generated == ["haruka", "kuro"]
        assert len(provider.calls) == 2

        haruka_diaries = await ltm_store.get_recent_diaries_chronological("haruka", days=3)
        kuro_diaries = await ltm_store.get_recent_diaries_chronological("kuro", days=3)
        rin_diaries = await ltm_store.get_recent_diaries_chronological("rin", days=3)

        assert len(haruka_diaries) == 1
        assert haruka_diaries[0].diary_date == "2026-11-27"
        assert "草莓蛋糕" in haruka_diaries[0].content
        assert haruka_diaries[0].keywords == "加班 草莓蛋糕 小幸運 溫暖"

        assert len(kuro_diaries) == 1
        assert kuro_diaries[0].diary_date == "2026-11-27"
        assert "手沖壺" in kuro_diaries[0].content
        assert kuro_diaries[0].keywords == "手沖壺 陽明山 露營 吐槽"

        assert rin_diaries == []

        # 同一天重複掃描 -> 已有昨日日記，零 LLM 呼叫且不重複寫入
        assert await scheduler.run_if_due(now=after_trigger + timedelta(minutes=10)) == []
        assert len(provider.calls) == 2

        # 驗證資料庫層級 UNIQUE(character_id, diary_date) 約束
        with pytest.raises(sqlite3.IntegrityError):
            await ltm_store.save_diary(
                "kuro",
                diary_date="2026-11-27",
                content="嘗試違反唯一索引重複寫入",
                keywords=["重複"],
            )

        # 驗證 FastAPI lifespan 啟動與優雅關閉（cancel）
        async with scheduler.lifespan(None):
            assert scheduler.is_running is True
            await asyncio.sleep(0.01)
        assert scheduler.is_running is False


async def test_build_long_term_memory_block_and_prompt_injection(tmp_path: Path) -> None:
    """驗收情境 5：build_long_term_memory_block 格式化 core_memory + 最近 3 天日記（舊->新）並注入 Prompt。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    chat_provider = ScriptedLLMProvider(["[EMO:SLIGHT_SMILE] 沒問題，我記得你的橘貓跟最近的事。"])
    budget = DailyLLMBudgetGuard(daily_limit=50)

    async with Database(tmp_path / "nyx.db") as db:
        ltm_store = LongTermMemoryStore(db)
        session_store = SessionStore(db)

        # 1. 空資料庫時回傳空字串 ""
        assert await build_long_term_memory_block(db, "kuro") == ""

        # 2. 寫入 kuro 的核心記憶與 4 天日記（驗證只取最近 3 天且由舊到新排序），並寫入 haruka 驗證隔離
        await ltm_store.apply_core_memory_ops(
            "kuro",
            [
                CoreMemoryPatchOp(action="ADD", content="使用者養了一隻橘貓叫做阿橘", keywords=("橘貓", "阿橘")),
                CoreMemoryPatchOp(action="ADD", content="目標部署在 i3-8100 輕量 NAS", keywords=("NAS", "i3-8100")),
            ],
        )
        await ltm_store.apply_core_memory_ops(
            "haruka",
            [CoreMemoryPatchOp(action="ADD", content="晴香專屬秘密記憶", keywords=("秘密",))],
        )

        await ltm_store.save_diary("kuro", diary_date="2026-11-24", content="四天前的舊日記（不應出現）", keywords=["舊"])
        await ltm_store.save_diary("kuro", diary_date="2026-11-25", content="第一天日記：剛建立記憶庫。", keywords=["記憶庫"])
        await ltm_store.save_diary("kuro", diary_date="2026-11-26", content="第二天日記：完成串流切句器。", keywords=["切句"])
        await ltm_store.save_diary("kuro", diary_date="2026-11-27", content="第三天日記：測完滾動摘要。", keywords=["摘要"])
        await ltm_store.save_diary("haruka", diary_date="2026-11-27", content="晴香的日記（不可洩漏給 Kuro）", keywords=["晴香"])

        block = await build_long_term_memory_block(db, "kuro")
        assert "### 核心記憶" in block
        assert "- 使用者養了一隻橘貓叫做阿橘" in block
        assert "- 目標部署在 i3-8100 輕量 NAS" in block
        assert "### 近期角色日記" in block
        assert "2026-11-24" not in block
        assert "晴香" not in block

        # 確認最近 3 天日記嚴格按日期由舊到新排列
        idx_25 = block.index("[2026-11-25]")
        idx_26 = block.index("[2026-11-26]")
        idx_27 = block.index("[2026-11-27]")
        assert idx_25 < idx_26 < idx_27

        # 3. 實際串接 ChatService（開啟雙層長期記憶 + 短期 Session 摘要），驗證 Prompt 注入順序
        sess = await session_store.create_session("kuro")
        msg = await session_store.append_message("kuro", sess.id, "user", "剛才聊了晚餐")
        await session_store.update_session_summary_optimistic(
            "kuro",
            sess.id,
            expected_summarized_up_to_id=0,
            new_summary="【短期摘要】剛聊完晚餐計畫。",
            new_summarized_up_to_id=msg.id,
        )

        extractor = PostTurnExtractor(
            store=ltm_store,
            provider=ScriptedLLMProvider(['{"ops": []}']),
            budget_guard=budget,
            idle_seconds=180.0,
        )
        service = ChatService(
            registry=registry,
            session_store=session_store,
            media_store=MediaStore(tmp_path / "media"),
            provider=chat_provider,
            post_turn_extractor=extractor,
            enable_long_term_memory=True,
        )

        await service.chat("kuro", "晚安，今天順嗎？")
        await service.shutdown_background_tasks()

        sys_prompt = chat_provider.calls[0].system_instruction
        assert sys_prompt is not None
        assert (
            sys_prompt.index("## 底層人設")
            < sys_prompt.index("## 長期記憶補充")
            < sys_prompt.index("使用者養了一隻橘貓叫做阿橘")
            < sys_prompt.index("[2026-11-25]")
            < sys_prompt.index("## 當前對話短期摘要")
            < sys_prompt.index("【短期摘要】剛聊完晚餐計畫。")
        )


async def test_phase1_bg_thinking_zero_concise_diary_and_debounce_cancel_on_new_message(
    tmp_path: Path,
) -> None:
    """階段一驗收：背景關閉思考參數、DreamCycle 精簡人設瘦身、嚴格事實 Prompt、新訊息立即取消防抖計時器。"""
    from nyx.core import RollingSummaryManager, build_concise_character_brief
    from nyx.core.post_turn_extractor import EXTRACTION_SYSTEM_PROMPT

    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    kuro = registry.get("kuro")

    # 1. 驗證 Post-Turn 萃取 Prompt 明確禁止過度推論與未經證實絕對詞
    assert "嚴禁過度推論" in EXTRACTION_SYSTEM_PROMPT
    assert "無糖熱紅茶" in EXTRACTION_SYSTEM_PROMPT

    # 2. 驗證 DreamCycle 精簡人設控制在 80 字內，且完全不含 Few-Shot 範例或防 OOC 規則
    brief = build_concise_character_brief(kuro)
    assert 20 <= len(brief) <= 80
    assert kuro.name in brief
    for ex in kuro.few_shot_examples:
        assert ex.user not in brief
        assert ex.assistant not in brief

    captured_bg_options: list[LLMGenerateOptions | None] = []
    captured_bg_prompts: list[str] = []

    class InspectingBgProvider(BaseLLMProvider):
        def __init__(self, replies: list[str]) -> None:
            self._replies = list(replies)

        @property
        def provider_name(self) -> str:
            return "mock-bg-inspect"

        @property
        def model_name(self) -> str:
            return "mock-flash-lite"

        async def generate(
            self,
            messages: Sequence[ChatMessage],
            *,
            system_instruction: str | None = None,
            options: LLMGenerateOptions | None = None,
        ) -> str:
            captured_bg_options.append(options)
            captured_bg_prompts.append(messages[0].text_content if messages else "")
            return self._replies.pop(0) if self._replies else '{"ops": []}'

        async def stream(
            self,
            messages: Sequence[ChatMessage],
            *,
            system_instruction: str | None = None,
            options: LLMGenerateOptions | None = None,
        ) -> AsyncIterator[str]:
            yield await self.generate(
                messages, system_instruction=system_instruction, options=options
            )

    class SlowStreamChatProvider(BaseLLMProvider):
        """第 2 輪刻意慢速串流（0.12s > 防抖 0.06s），驗證新訊息抵達當下已取消第 1 輪計時器。"""

        def __init__(self) -> None:
            self.turn_count = 0
            self.bg_calls_during_turn2: int | None = None

        @property
        def provider_name(self) -> str:
            return "mock-slow-chat"

        @property
        def model_name(self) -> str:
            return "mock-chat"

        async def generate(
            self,
            messages: Sequence[ChatMessage],
            *,
            system_instruction: str | None = None,
            options: LLMGenerateOptions | None = None,
        ) -> str:
            return "[EMO:NEUTRAL] 收到。"

        async def stream(
            self,
            messages: Sequence[ChatMessage],
            *,
            system_instruction: str | None = None,
            options: LLMGenerateOptions | None = None,
        ) -> AsyncIterator[str]:
            self.turn_count += 1
            if self.turn_count == 2:
                # 模擬 LLM 生成耗時大於防抖計時器：若計時器未在進場時被取消，此處背景就會誤觸發
                await asyncio.sleep(0.12)
                self.bg_calls_during_turn2 = len(captured_bg_options)
            yield f"[EMO:DEADPAN] 這是第 {self.turn_count} 輪的完整回覆測試內容。"

    bg_provider = InspectingBgProvider(
        [
            '{"ops": [{"action": "ADD", "content": "最近改喝無糖熱紅茶", "keywords": ["無糖熱紅茶", "飲料"]}]}',
            "客觀短期摘要內容。",
            '{"content": "今天跟他聊了改喝熱紅茶的事，總算懂得看天氣調整了。", "keywords": ["熱紅茶", "日常", "天氣"]}',
        ]
    )
    chat_provider = SlowStreamChatProvider()
    budget = DailyLLMBudgetGuard(daily_limit=50)

    async with Database(tmp_path / "nyx.db") as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)
        extractor = PostTurnExtractor(
            store=ltm_store,
            provider=bg_provider,
            budget_guard=budget,
            idle_seconds=0.06,
            turn_threshold=10,
        )
        service = ChatService(
            registry=registry,
            session_store=session_store,
            media_store=MediaStore(tmp_path / "media"),
            provider=chat_provider,
            summarizer_provider=bg_provider,
            post_turn_extractor=extractor,
            enable_long_term_memory=True,
        )

        # 3. 驗證防抖動生命週期：第 1 輪結束啟動 0.06s 計時 -> 0.02s 後進第 2 輪立刻取消 -> 第 2 輪慢速串流 0.12s 期間 0 次誤觸發
        await service.chat("kuro", "先聊一下，我最近開始習慣在下午泡杯熱茶來喝。")
        assert extractor.pending_timer_count == 1
        await asyncio.sleep(0.02)

        await service.chat("kuro", "對了，我最近改喝無糖熱紅茶了，喝起來很順口。")
        # 關鍵斷言：第 2 輪串流進行中（即使已超過 0.06s），背景萃取絕未被誤觸發
        assert chat_provider.bg_calls_during_turn2 == 0

        # 待第 2 輪結束後新啟動的 0.06s 計時器到期 -> 僅觸發 1 次萃取
        await extractor.wait_all(include_timers=True)
        assert len(captured_bg_options) == 1
        assert captured_bg_options[0] is not None
        assert captured_bg_options[0].thinking_budget == 0

        # 4. 驗證 RollingSummaryManager 呼叫背景模型時亦強制傳入 thinking_budget=0
        sess = await session_store.get_latest_session("kuro")
        assert sess is not None
        summary_mgr = RollingSummaryManager(
            session_store=session_store,
            summarizer_provider=bg_provider,
            trigger_turns=2,
            batch_turns=1,
        )
        assert await summary_mgr.summarize_once("kuro", sess.id) is True
        assert captured_bg_options[1] is not None
        assert captured_bg_options[1].thinking_budget == 0

        # 5. 驗證 DreamCycle 呼叫時帶入 thinking_budget=0，且 Prompt 精簡不含 Few-Shot / 防 OOC / [EMO]
        yesterday = (datetime.now(UTC) - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        await db.connection.execute(
            "UPDATE chat_messages SET created_at = ? WHERE character_id = 'kuro'",
            (yesterday.isoformat(),),
        )
        await db.connection.commit()

        scheduler = DreamCycleScheduler(
            store=ltm_store,
            registry=registry,
            provider=bg_provider,
            budget_guard=budget,
        )
        trigger_dt = datetime.now(UTC).replace(hour=3, minute=35, second=0, microsecond=0)
        assert await scheduler.run_if_due(now=trigger_dt) == ["kuro"]
        assert captured_bg_options[2] is not None
        assert captured_bg_options[2].thinking_budget == 0

        diary_prompt = captured_bg_prompts[2]
        assert kuro.name in diary_prompt
        assert "[EMO:" not in diary_prompt
        assert "防 OOC" not in diary_prompt
        for ex in kuro.few_shot_examples:
            assert ex.user not in diary_prompt
            assert ex.assistant not in diary_prompt


async def test_v2_fixes_atomic_prompt_diary_110_buffer_and_local_timezone_dream_cycle(
    tmp_path: Path,
) -> None:
    """驗證 V2 四項修正中的：萃取原子化規則、110 字日記緩衝不截句號，以及 DreamCycle 本地時區 (+08:00) 感知。"""
    from datetime import timezone
    from nyx.core.dream_cycle import DEFAULT_DIARY_MAX_CHARS
    from nyx.core.post_turn_extractor import EXTRACTION_SYSTEM_PROMPT

    # 1. 萃取系統提示詞明確要求原子化拆分
    assert "原子化拆分原則" in EXTRACTION_SYSTEM_PROMPT
    assert DEFAULT_DIARY_MAX_CHARS == 110

    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)

    # 2. 105 字日記附帶結尾句號「。」應完整保留不被 100 字硬截斷
    diary_105_chars = (
        "剛認識就拿刺眼紅圖跟隨堂考探我底細，真是個閒不下來的傢伙。"
        "下班跟 NAS 與 SQLite 死磕到腦袋發熱，飲料倒是懂得從冰美式換成熱紅茶。"
        "嘴上唸他自找罪受，但看他難得聽勸去睡，明天應該能清醒點寫扣吧。"
    )
    assert 101 <= len(diary_105_chars) <= 110
    provider = ScriptedLLMProvider(
        [
            json.dumps(
                {"content": diary_105_chars, "keywords": ["Nyx", "SQLite", "熱紅茶"]},
                ensure_ascii=False,
            )
        ]
    )
    budget = DailyLLMBudgetGuard(daily_limit=50)

    # 3. 驗證本地時區 (+08:00 Asia/Taipei) 03:35 觸發：
    #    台北時間 2026-11-27 23:30 (+08:00) 等同 UTC 2026-11-27 15:30，
    #    當台北時間來到 2026-11-28 03:35 (+08:00)（等同 UTC 2026-11-27 19:35）時，應準時歸入台北昨日 2026-11-27！
    tz_taipei = timezone(timedelta(hours=8))
    taipei_msg_time = datetime(2026, 11, 27, 23, 30, tzinfo=tz_taipei)
    taipei_dream_time = datetime(2026, 11, 28, 3, 35, tzinfo=tz_taipei)

    async with Database(tmp_path / "tz_diary.db") as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)

        sess = await session_store.create_session("kuro", now=taipei_msg_time)
        await session_store.append_message(
            "kuro", sess.id, "user", "今晚台北十一點半準備睡覺了。", now=taipei_msg_time
        )

        # 驗證預設 clock 具本地時區資訊（aware datetime）
        default_scheduler = DreamCycleScheduler(
            store=ltm_store,
            registry=registry,
            provider=provider,
            budget_guard=budget,
        )
        assert default_scheduler._clock().tzinfo is not None

        generated = await default_scheduler.run_if_due(now=taipei_dream_time)
        assert generated == ["kuro"]

        diaries = await ltm_store.get_recent_diaries_chronological("kuro", days=3)
        assert len(diaries) == 1
        assert diaries[0].diary_date == "2026-11-27"
        assert diaries[0].content == diary_105_chars
        assert diaries[0].content.endswith("。")
