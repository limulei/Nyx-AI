"""單一聊天視窗（Session）短期上下文組裝與背景滾動摘要單元測試。

涵蓋驗收項目：
1. SQLite WAL / 外鍵 / 純淨 chat_sessions 與 chat_messages 結構驗證。
2. 超過 60 分鐘自動切分新 Session，不沿用舊視窗短期摘要。
3. 未滿 16 輪門檻時只取最近 8 輪（16 則）視窗、不觸發摘要、驗證 Prompt 順序與附件退場佔位符。
4. 累積達 16 輪（32 則）時非同步觸發背景摘要，合併最舊 8 輪（16 則）並推進 summarized_up_to_id，且角色嚴格隔離。
5. 樂觀鎖（WHERE id = ? AND summarized_up_to_id = ?）防併發覆寫與跳號。
6. 背景摘要呼叫失敗時僅記錄 log、不推進游標、不影響前台回覆並妥善清理 asyncio.Task。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import ChatService, PromptBuilder
from nyx.llm import BaseLLMProvider, ChatMessage, ContentPart, LLMGenerateOptions
from nyx.memory import (
    AttachmentRef,
    Database,
    MediaStore,
    SessionStore,
)


@dataclass
class CapturedRequest:
    """記錄 Mock Provider 收到的每次請求內容。"""

    system_instruction: str | None
    messages: list[ChatMessage]


class MockChatProvider(BaseLLMProvider):
    """主對話用 Mock Provider，記錄每次串流請求並回傳可辨識的回覆。"""

    def __init__(self) -> None:
        self.calls: list[CapturedRequest] = []
        self._turn_counter: int = 0

    @property
    def provider_name(self) -> str:
        return "mock-chat"

    @property
    def model_name(self) -> str:
        return "mock-chat-model"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        chunks = [
            d
            async for d in self.stream(
                messages, system_instruction=system_instruction, options=options
            )
        ]
        return "".join(chunks)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        self._turn_counter += 1
        self.calls.append(
            CapturedRequest(system_instruction=system_instruction, messages=list(messages))
        )
        yield f"[EMO:NEUTRAL] 收到第 {self._turn_counter} 次回覆。"


class MockSummarizerProvider(BaseLLMProvider):
    """背景滾動摘要專用 Mock 低成本模型（支援模擬成功、超長字數或失敗）。"""

    def __init__(
        self,
        *,
        summary_text: str = "雙方討論了 NAS 架構與前八輪日常規劃，決定先完成短期上下文與滾動摘要測試。",
        should_fail: bool = False,
    ) -> None:
        self.summary_text = summary_text
        self.should_fail = should_fail
        self.calls: list[CapturedRequest] = []

    @property
    def provider_name(self) -> str:
        return "mock-summarizer"

    @property
    def model_name(self) -> str:
        return "mock-lightweight-model"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append(
            CapturedRequest(system_instruction=system_instruction, messages=list(messages))
        )
        if self.should_fail:
            raise RuntimeError("模擬背景摘要模型連線逾時")
        return self.summary_text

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


async def test_clean_session_schema_pragmas_and_isolation(tmp_path: Path) -> None:
    """驗證 WAL/外鍵 PRAGMA、chat_sessions/chat_messages 純淨欄位，以及拒絕跨角色寫入。"""
    async with Database(tmp_path / "nyx.db") as db:
        assert await db.get_journal_mode() == "wal"

        async with db.connection.execute("PRAGMA foreign_keys;") as cur:
            fk_row = await cur.fetchone()
            assert fk_row is not None and int(fk_row[0]) == 1

        # 檢查 chat_sessions 與 chat_messages 欄位完全符合乾淨職責設計（無任何未來萃取狀態旗標）
        async with db.connection.execute("PRAGMA table_info(chat_sessions);") as cur:
            session_cols = [str(row["name"]) for row in await cur.fetchall()]
        assert session_cols == [
            "id",
            "character_id",
            "summary",
            "summarized_up_to_id",
            "last_active_at",
            "created_at",
        ]

        async with db.connection.execute("PRAGMA table_info(chat_messages);") as cur:
            msg_info = await cur.fetchall()
            msg_cols = [str(row["name"]) for row in msg_info]
            att_col = next(row for row in msg_info if row["name"] == "attachments_json")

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
        # attachments_json 必須為 nullable（notnull == 0）
        assert int(att_col["notnull"]) == 0

        # 跨角色寫入同一 session_id 必須被嚴格拒絕
        store = SessionStore(db)
        kuro_session = await store.create_session("kuro")
        with pytest.raises(ValueError, match="拒絕跨角色寫入"):
            await store.append_message("haruka", kuro_session.id, "user", "不該寫入 kuro 的視窗")


async def test_session_auto_split_after_60_minutes_without_inheriting_summary(
    tmp_path: Path,
) -> None:
    """驗收情境 1：同角色距 last_active_at 超過 60 分鐘時自動切分新 Session，不沿用舊摘要。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    chat_provider = MockChatProvider()
    summarizer = MockSummarizerProvider()

    base_time = datetime(2026, 11, 27, 10, 0, 0, tzinfo=UTC)

    async with Database(tmp_path / "nyx.db") as db:
        store = SessionStore(db)
        service = ChatService(
            registry=registry,
            session_store=store,
            media_store=MediaStore(tmp_path / "media"),
            provider=chat_provider,
            summarizer_provider=summarizer,
            session_timeout_minutes=60,
        )

        # 第 1 輪（10:00）-> 建立 Session #1
        r1 = await service.chat("kuro", "早上好，先聊聊今天安排", now=base_time)
        s1_id = r1.session_id

        # 模擬 Session #1 已有短期摘要
        await store.update_session_summary_optimistic(
            "kuro",
            s1_id,
            expected_summarized_up_to_id=0,
            new_summary="這是舊視窗的專屬短期摘要。",
            new_summarized_up_to_id=r1.assistant_message.id,
        )

        # 第 2 輪（10:59，未超過 60 分鐘）-> 沿用 Session #1 並帶入舊摘要
        r2 = await service.chat("kuro", "繼續剛才的話題", now=base_time + timedelta(minutes=59))
        assert r2.session_id == s1_id
        assert chat_provider.calls[-1].system_instruction is not None
        assert "這是舊視窗的專屬短期摘要。" in chat_provider.calls[-1].system_instruction

        # 第 3 輪（12:00，距 10:59 已達 61 分鐘 > 60 分鐘）-> 自動開啟新 Session，不沿用舊摘要或舊對話
        r3 = await service.chat(
            "kuro", "午休剛醒來，開一個新話題", now=base_time + timedelta(minutes=120)
        )
        assert r3.session_id != s1_id
        assert r3.session_summary == ""

        new_session = await store.get_session("kuro", r3.session_id)
        assert new_session is not None
        assert new_session.summary == ""
        assert new_session.summarized_up_to_id == 0

        third_call = chat_provider.calls[-1]
        assert third_call.system_instruction is not None
        assert "這是舊視窗的專屬短期摘要。" not in third_call.system_instruction
        # 新 Session 的訊息只會有 [防 OOC system 提醒, 最新 user 輸入]，不混入舊視窗對話
        assert len(third_call.messages) == 2
        assert "繼續剛才的話題" not in "\n".join(m.text_content for m in third_call.messages)


async def test_below_threshold_sliding_window_prompt_order_and_attachment_eviction(
    tmp_path: Path,
) -> None:
    """驗收情境 2：未滿 16 輪時只取最近 8 輪（16 則）視窗、不觸發摘要，並驗證 Prompt 順序與附件退場。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    chat_provider = MockChatProvider()
    summarizer = MockSummarizerProvider()

    img1 = tmp_path / "screen1.png"
    img1.write_bytes(b"\x89PNG_TURN_1_IMAGE")
    img2 = tmp_path / "screen_latest.png"
    img2.write_bytes(b"\x89PNG_LATEST_IMAGE")

    base_time = datetime(2026, 11, 27, 14, 0, 0, tzinfo=UTC)

    async with Database(tmp_path / "nyx.db") as db:
        store = SessionStore(db)
        service = ChatService(
            registry=registry,
            session_store=store,
            media_store=MediaStore(tmp_path / "media"),
            provider=chat_provider,
            summarizer_provider=summarizer,
            context_window_turns=8,
            summary_trigger_turns=16,
            summary_batch_turns=8,
        )

        # 第 1 輪附帶圖片
        r1 = await service.chat(
            "kuro",
            "第 1 輪提問",
            attachment_paths=[img1],
            now=base_time,
        )
        # 驗證第 1 輪最新輸入確實攜帶實際圖片 ContentPart
        assert [p.kind for p in chat_provider.calls[0].messages[-1].parts] == ["text", "image"]

        # 第 2 輪（純文字）-> 驗證第 1 輪圖片進入歷史後立刻退場為極簡文字佔位符，不重送二進位
        await service.chat("kuro", "第 2 輪提問", now=base_time + timedelta(minutes=1))
        turn2_history_user = chat_provider.calls[1].messages[0]
        assert not turn2_history_user.has_multimodal
        assert "[附圖：screen1.png]" in turn2_history_user.text_content

        # 再跑第 3～10 輪（總計 10 輪 = 20 則，未達 16 輪 = 32 則摘要門檻）
        for turn in range(3, 11):
            is_last = turn == 10
            await service.chat(
                "kuro",
                f"第 {turn} 輪提問",
                attachment_paths=[img2] if is_last else None,
                extra_memory_block="使用者養了一隻橘貓叫做阿橘。" if is_last else "",
                now=base_time + timedelta(minutes=turn),
            )

        await service.wait_background_tasks()

        # 未達 16 輪門檻：不得觸發背景摘要
        assert len(summarizer.calls) == 0
        session = await store.get_session("kuro", r1.session_id)
        assert session is not None
        assert session.summarized_up_to_id == 0
        assert session.summary == ""

        # 驗證第 10 輪的 Prompt：歷史只含最近 8 輪（第 2～9 輪 = 16 則），不含第 1 輪
        call10 = chat_provider.calls[-1]
        # messages = 16 則歷史 + 1 則防 OOC 系統提醒 + 1 則第 10 輪最新多模態輸入 = 18
        assert len(call10.messages) == 18
        history_msgs = call10.messages[:16]
        assert history_msgs[0].text_content == "第 2 輪提問"
        assert "第 1 輪提問" not in "\n".join(m.text_content for m in history_msgs)
        assert all(not m.has_multimodal for m in history_msgs)
        # 只有第 10 輪最新訊息攜帶實際圖片
        assert [p.kind for p in call10.messages[-1].parts] == ["text", "image"]

        # 驗證 PromptBuilder 組裝順序：角色 System Prompt -> extra_memory_block -> session.summary
        builder = PromptBuilder()
        kuro_card = registry.get("kuro")
        ordered_sys = builder.build_system_instruction(
            kuro_card,
            extra_memory_block="【長期記憶測試】使用者養了橘貓。",
            session_summary="【短期摘要測試】剛聊完圖片附件退場規則。",
        )
        assert (
            ordered_sys.index("## 底層人設")
            < ordered_sys.index("【長期記憶測試】使用者養了橘貓。")
            < ordered_sys.index("【短期摘要測試】剛聊完圖片附件退場規則。")
        )

        # 驗證資料庫 chat_messages.attachments_json：純文字為 NULL，有附件時僅存路徑與類型，嚴禁 Base64
        async with db.connection.execute(
            "SELECT role, content, attachments_json FROM chat_messages WHERE session_id = ? ORDER BY id ASC",
            (r1.session_id,),
        ) as cur:
            raw_rows = await cur.fetchall()

        assert raw_rows[0]["attachments_json"] is not None
        assert "base64" not in str(raw_rows[0]["attachments_json"]).lower()
        assert "PNG_TURN_1" not in str(raw_rows[0]["attachments_json"])
        assert "screen1.png" in str(raw_rows[0]["attachments_json"])
        # 第 2 輪純文字訊息的 attachments_json 應為 NULL
        assert raw_rows[2]["attachments_json"] is None


async def test_rolling_summary_at_16_turns_and_character_isolation(tmp_path: Path) -> None:
    """驗收情境 3：累積達 16 輪（32 則）觸發背景滾動摘要並推進游標，且不同 character_id 完全隔離。"""
    from conftest import build_test_characters_dir

    registry = load_characters(build_test_characters_dir(tmp_path))
    chat_provider = MockChatProvider()
    # 刻意回傳超過 150 字，驗證自動截斷在 150 字以內
    long_summary = "客觀摘要內容：" + ("甲乙丙丁戊己庚辛壬癸" * 20)
    summarizer = MockSummarizerProvider(summary_text=long_summary)

    base_time = datetime(2026, 11, 27, 16, 0, 0, tzinfo=UTC)

    async with Database(tmp_path / "nyx.db") as db:
        store = SessionStore(db)
        service = ChatService(
            registry=registry,
            session_store=store,
            media_store=MediaStore(tmp_path / "media"),
            provider=chat_provider,
            summarizer_provider=summarizer,
            context_window_turns=8,
            summary_trigger_turns=16,
            summary_batch_turns=8,
            summary_max_chars=150,
        )

        # 先讓 haruka 與 rin 也各自聊 2 輪，確認完全隔離不混入 kuro 的摘要或計數
        await service.chat("haruka", "晴香專屬話題一", now=base_time)
        await service.chat("rin", "凜專屬夜市計畫", now=base_time)

        kuro_session_id: int = 0
        turn8_assistant_msg_id: int = 0

        # kuro 進行 15 輪（30 則）-> 尚未達 16 輪（32 則），不應觸發摘要
        for turn in range(1, 16):
            res = await service.chat(
                "kuro",
                f"Kuro 第 {turn} 輪對話內容",
                now=base_time + timedelta(minutes=turn),
            )
            kuro_session_id = res.session_id
            if turn == 8:
                turn8_assistant_msg_id = res.assistant_message.id

        await service.wait_background_tasks()
        assert len(summarizer.calls) == 0

        # 第 16 輪（累積達 32 則未摘要）-> 背景排程滾動摘要，不阻塞前台返回
        await service.chat(
            "kuro",
            "Kuro 第 16 輪對話內容",
            now=base_time + timedelta(minutes=16),
        )
        await service.wait_background_tasks()

        # 背景 Task 完成後必須已自動清理
        assert service.summary_manager.pending_task_count == 0
        assert len(summarizer.calls) == 1

        # 驗證送進摘要模型的是 kuro 最舊的 8 輪（第 1～8 輪），且絕不含 haruka / rin 或第 9 輪以後內容
        summary_prompt = summarizer.calls[0].messages[0].text_content
        assert "Kuro 第 1 輪對話內容" in summary_prompt
        assert "Kuro 第 8 輪對話內容" in summary_prompt
        assert "Kuro 第 9 輪對話內容" not in summary_prompt
        assert "晴香專屬話題一" not in summary_prompt
        assert "凜專屬夜市計畫" not in summary_prompt

        # 驗證 kuro 的 Session 摘要已更新（<= 150 字）且游標精準推進至第 8 輪最後一則訊息 ID
        kuro_session = await store.get_session("kuro", kuro_session_id)
        assert kuro_session is not None
        assert kuro_session.summarized_up_to_id == turn8_assistant_msg_id
        assert kuro_session.summary.startswith("客觀摘要內容：")
        assert len(kuro_session.summary) <= 150

        # 剩餘未摘要訊息剛好為最新的 8 輪（16 則：第 9～16 輪）
        remaining = await store.count_unsummarized_messages(
            "kuro",
            kuro_session_id,
            summarized_up_to_id=kuro_session.summarized_up_to_id,
        )
        assert remaining == 16

        # 第 17 輪與 kuro 對話：Prompt 必須帶入剛產生的短期摘要 + 第 9～16 輪原始訊息
        await service.chat(
            "kuro",
            "Kuro 第 17 輪對話內容",
            now=base_time + timedelta(minutes=17),
        )
        call17 = chat_provider.calls[-1]
        assert call17.system_instruction is not None
        assert kuro_session.summary in call17.system_instruction
        assert call17.messages[0].text_content == "Kuro 第 9 輪對話內容"
        assert "Kuro 第 8 輪對話內容" not in "\n".join(m.text_content for m in call17.messages)

        # 驗證 haruka 與 rin 完全不受影響且隔離
        haruka_session = await store.get_latest_session("haruka")
        rin_session = await store.get_latest_session("rin")
        assert haruka_session is not None and haruka_session.summary == ""
        assert haruka_session.summarized_up_to_id == 0
        assert rin_session is not None and rin_session.summary == ""
        assert rin_session.summarized_up_to_id == 0


async def test_optimistic_lock_prevents_concurrent_overwrite(tmp_path: Path) -> None:
    """驗證更新 chat_sessions 摘要時的樂觀鎖（WHERE id = ? AND summarized_up_to_id = ?）。"""
    async with Database(tmp_path / "nyx.db") as db:
        store = SessionStore(db)
        session = await store.create_session("kuro")
        msg = await store.append_message("kuro", session.id, "user", "測試訊息")

        # 第一次合法更新成功
        ok1 = await store.update_session_summary_optimistic(
            "kuro",
            session.id,
            expected_summarized_up_to_id=0,
            new_summary="第一份合法摘要",
            new_summarized_up_to_id=msg.id,
        )
        assert ok1 is True

        # 模擬併發過期寫入（仍帶著舊游標 0）-> 樂觀鎖攔截，回傳 False 且不覆寫資料
        ok2 = await store.update_session_summary_optimistic(
            "kuro",
            session.id,
            expected_summarized_up_to_id=0,
            new_summary="過期併發覆寫（不應成功）",
            new_summarized_up_to_id=msg.id + 5,
        )
        assert ok2 is False

        # 跨角色呼叫即使帶正確游標也必須失敗
        ok_cross = await store.update_session_summary_optimistic(
            "haruka",
            session.id,
            expected_summarized_up_to_id=msg.id,
            new_summary="跨角色寫入（不應成功）",
            new_summarized_up_to_id=msg.id + 1,
        )
        assert ok_cross is False

        reloaded = await store.get_session("kuro", session.id)
        assert reloaded is not None
        assert reloaded.summary == "第一份合法摘要"
        assert reloaded.summarized_up_to_id == msg.id


async def test_summary_failure_logs_keeps_cursor_and_does_not_impact_foreground(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """驗證背景摘要呼叫失敗時：記錄錯誤 log、不推進游標、妥善清理 Task、前台對話照常成功。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    chat_provider = MockChatProvider()
    failing_summarizer = MockSummarizerProvider(should_fail=True)

    base_time = datetime(2026, 11, 27, 18, 0, 0, tzinfo=UTC)

    async with Database(tmp_path / "nyx.db") as db:
        store = SessionStore(db)
        service = ChatService(
            registry=registry,
            session_store=store,
            media_store=MediaStore(tmp_path / "media"),
            provider=chat_provider,
            summarizer_provider=failing_summarizer,
            summary_trigger_turns=16,
            summary_batch_turns=8,
        )

        last_result = None
        with caplog.at_level(logging.ERROR):
            for turn in range(1, 17):
                last_result = await service.chat(
                    "kuro",
                    f"第 {turn} 輪對話",
                    now=base_time + timedelta(minutes=turn),
                )
            await service.wait_background_tasks()

        assert last_result is not None
        # 前台第 16 輪回覆正常成功，不受背景摘要例外影響
        assert "收到第 16 次回覆" in last_result.raw_reply
        # 背景任務已妥善清理且有記錄錯誤日誌
        assert service.summary_manager.pending_task_count == 0
        assert any("呼叫摘要模型失敗" in rec.message for rec in caplog.records)

        # 游標與摘要絕不可推進
        session = await store.get_session("kuro", last_result.session_id)
        assert session is not None
        assert session.summarized_up_to_id == 0
        assert session.summary == ""


def test_document_attachment_placeholder_formatting() -> None:
    """驗證圖片與文件附件進入歷史視窗時的極簡佔位符格式。"""
    from nyx.core import format_history_attachments_note

    img_without_name = AttachmentRef(
        kind="image", relative_path="kuro/a.png", mime_type="image/png"
    )
    img_with_name = AttachmentRef(
        kind="image",
        relative_path="kuro/b.png",
        mime_type="image/png",
        original_filename="photo.png",
    )
    doc_ref = AttachmentRef(
        kind="document",
        relative_path="kuro/spec.pdf",
        mime_type="application/pdf",
        original_filename="spec.pdf",
    )

    assert format_history_attachments_note([img_without_name]) == "[附圖]"
    assert format_history_attachments_note([img_with_name]) == "[附圖：photo.png]"
    assert format_history_attachments_note([doc_ref]) == "[附件：spec.pdf]"
