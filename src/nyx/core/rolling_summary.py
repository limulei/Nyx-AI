"""單一聊天視窗（Session）背景滾動摘要管理器。

當單一 Session 未摘要訊息累積達門檻（預設 16 輪 = 32 則）時，在背景非同步呼叫輕量模型，
將最舊的 8 輪（16 則）原始對話與既有 `summary` 合併濃縮為 150 字以內的客觀脈絡摘要：
- 全程非阻塞，絕不影響前台回覆速度或 WebSocket / CLI 互動。
- 以 `WHERE id = ? AND summarized_up_to_id = ? AND character_id = ?` 樂觀鎖更新，防止併發覆寫或跳號。
- 強引用追蹤背景 `asyncio.Task` 並於完成後透過 done callback 自動清理，避免任務提前被 GC 回收或洩漏。
- 呼叫失敗時僅記錄 log，**絕不推進** `summarized_up_to_id`。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, use_usage_context
from nyx.memory import (
    DEFAULT_SUMMARY_BATCH_TURNS,
    DEFAULT_SUMMARY_MAX_CHARS,
    DEFAULT_SUMMARY_TRIGGER_TURNS,
    AttachmentRef,
    ChatSessionMessage,
    SessionStore,
)

logger = logging.getLogger(__name__)

SUMMARY_SYSTEM_PROMPT = (
    "你是一個客觀、精簡的對話脈絡整理器。"
    "請以第三人稱繁體中文（台灣習慣用語），將「舊摘要」與「新增對話片段」合併濃縮成一段客觀事實摘要。"
    "嚴格限制在 150 字以內，只保留雙方提到的關鍵事實、結論、約定與話題走向，"
    "不要模仿角色口吻，不要加上標題、前言、項目符號或表情標籤。"
)


def _format_attachment_placeholders(attachments: Sequence[AttachmentRef]) -> str:
    """在摘要輸入中以極簡佔位符表示附件，絕不帶入 Base64 或原始媒體內容。"""
    if not attachments:
        return ""
    tokens: list[str] = []
    for item in attachments:
        if item.kind == "image":
            tokens.append(f"[附圖：{item.original_filename}]" if item.original_filename else "[附圖]")
        else:
            name = item.original_filename or item.relative_path
            tokens.append(f"[附件：{name}]")
    return " ".join(tokens)


def _format_transcript(messages: Sequence[ChatSessionMessage]) -> str:
    """將一組待摘要訊息格式化為精簡純文字逐字稿。"""
    lines: list[str] = []
    for msg in messages:
        speaker = "使用者" if msg.role == "user" else ("角色" if msg.role == "assistant" else "系統")
        att_note = _format_attachment_placeholders(msg.attachments)
        body = f"{msg.content} {att_note}".strip() if att_note else msg.content.strip()
        lines.append(f"{speaker}：{body}")
    return "\n".join(lines)


class RollingSummaryManager:
    """管理單一視窗滾動摘要的觸發判斷、背景 Task 生命週期與樂觀鎖寫回。"""

    def __init__(
        self,
        *,
        session_store: SessionStore,
        summarizer_provider: BaseLLMProvider,
        trigger_turns: int = DEFAULT_SUMMARY_TRIGGER_TURNS,
        batch_turns: int = DEFAULT_SUMMARY_BATCH_TURNS,
        max_summary_chars: int = DEFAULT_SUMMARY_MAX_CHARS,
    ) -> None:
        if trigger_turns < 1 or batch_turns < 1 or batch_turns > trigger_turns:
            raise ValueError("trigger_turns 與 batch_turns 須為正整數，且 batch_turns 不可大於 trigger_turns")
        if max_summary_chars < 20:
            raise ValueError("max_summary_chars 不可小於 20")

        self._session_store: SessionStore = session_store
        self._provider: BaseLLMProvider = summarizer_provider
        self._trigger_messages: int = trigger_turns * 2
        self._batch_messages: int = batch_turns * 2
        self._max_summary_chars: int = max_summary_chars

        # 妥善保存背景 Task 強引用與正在執行中的 (character_id, session_id)，完成後立即清理
        self._tasks: set[asyncio.Task[None]] = set()
        self._in_flight: set[tuple[str, int]] = set()

    @property
    def pending_task_count(self) -> int:
        """回傳目前仍在執行中的背景摘要任務數（供監控與測試驗證資源清理）。"""
        return len(self._tasks)

    async def maybe_schedule(
        self,
        character_id: str,
        session_id: int,
    ) -> asyncio.Task[None] | None:
        """檢查未摘要訊息數是否達門檻；達標時立即於背景排程摘要任務並馬上返回。"""
        key = (character_id, int(session_id))
        if key in self._in_flight:
            return None

        session = await self._session_store.get_session(character_id, session_id)
        if session is None:
            return None

        unsummarized_count = await self._session_store.count_unsummarized_messages(
            character_id,
            session_id,
            summarized_up_to_id=session.summarized_up_to_id,
        )
        if unsummarized_count < self._trigger_messages:
            return None

        self._in_flight.add(key)
        task = asyncio.create_task(
            self._run_background_summary(character_id, session.id),
            name=f"nyx-rolling-summary-{character_id}-{session.id}",
        )
        self._tasks.add(task)
        task.add_done_callback(lambda finished: self._cleanup_task(finished, key))
        return task

    def _cleanup_task(
        self,
        task: asyncio.Task[None],
        key: tuple[str, int],
    ) -> None:
        """背景任務結束後回收引用並記錄未預期例外，避免 asyncio 漏報錯誤。"""
        self._tasks.discard(task)
        self._in_flight.discard(key)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(
                "背景滾動摘要任務發生未預期錯誤 (character_id=%s, session_id=%s): %s",
                key[0],
                key[1],
                exc,
                exc_info=exc,
            )

    async def _run_background_summary(self, character_id: str, session_id: int) -> None:
        """背景任務進入點：所有例外均安全攔截並記錄，絕不影響前台。"""
        try:
            await self.summarize_once(character_id, session_id)
        except Exception:
            logger.exception(
                "背景滾動摘要執行失敗，已維持原 summarized_up_to_id 游標不變 "
                "(character_id=%s, session_id=%s)",
                character_id,
                session_id,
            )

    async def summarize_once(self, character_id: str, session_id: int) -> bool:
        """對指定 Session 執行一次滾動摘要合併與樂觀鎖寫回。

        Returns:
            True 表示成功更新摘要並推進 `summarized_up_to_id`；
            False 表示未達門檻、模型失敗或遭樂觀鎖略過（游標皆不推進）。
        """
        session = await self._session_store.get_session(character_id, session_id)
        if session is None:
            return False

        expected_cursor = session.summarized_up_to_id
        unsummarized_count = await self._session_store.count_unsummarized_messages(
            character_id,
            session.id,
            summarized_up_to_id=expected_cursor,
        )
        if unsummarized_count < self._trigger_messages:
            return False

        batch = await self._session_store.get_oldest_unsummarized_batch(
            character_id,
            session.id,
            summarized_up_to_id=expected_cursor,
            batch_size=self._batch_messages,
        )
        if len(batch) < self._batch_messages:
            return False

        old_summary_text = session.summary.strip() or "（無先前摘要）"
        transcript = _format_transcript(batch)
        user_prompt = (
            f"【舊摘要】\n{old_summary_text}\n\n"
            f"【欲併入摘要的最舊對話片段（共 {len(batch)} 則）】\n{transcript}\n\n"
            f"請將上述內容合併為 {self._max_summary_chars} 字以內的客觀繁體中文對話脈絡摘要："
        )

        try:
            with use_usage_context(
                slot="background",
                feature="rolling_summary",
                character_id=character_id,
            ):
                raw_summary = await self._provider.generate(
                    [ChatMessage.text("user", user_prompt)],
                    system_instruction=SUMMARY_SYSTEM_PROMPT,
                    options=LLMGenerateOptions(temperature=0.2, thinking_budget=0),
                )
        except Exception:
            logger.exception(
                "呼叫摘要模型失敗，未推進 summarized_up_to_id "
                "(character_id=%s, session_id=%s, cursor=%s)",
                character_id,
                session.id,
                expected_cursor,
            )
            return False

        cleaned_summary = " ".join(raw_summary.strip().split())
        if not cleaned_summary:
            logger.warning(
                "摘要模型回傳空白結果，未推進 summarized_up_to_id "
                "(character_id=%s, session_id=%s, cursor=%s)",
                character_id,
                session.id,
                expected_cursor,
            )
            return False

        if len(cleaned_summary) > self._max_summary_chars:
            cleaned_summary = cleaned_summary[: self._max_summary_chars].rstrip()

        new_cursor = batch[-1].id
        updated = await self._session_store.update_session_summary_optimistic(
            character_id,
            session.id,
            expected_summarized_up_to_id=expected_cursor,
            new_summary=cleaned_summary,
            new_summarized_up_to_id=new_cursor,
        )
        if not updated:
            logger.info(
                "滾動摘要樂觀鎖未命中（已有其他任務更新游標），安全略過寫入 "
                "(character_id=%s, session_id=%s, expected_cursor=%s)",
                character_id,
                session.id,
                expected_cursor,
            )
            return False

        return True

    async def wait_all(self) -> None:
        """等待所有已排程的背景摘要任務完成（用於優雅關機或測試同步）。"""
        while self._tasks:
            snapshot = list(self._tasks)
            await asyncio.gather(*snapshot, return_exceptions=True)
