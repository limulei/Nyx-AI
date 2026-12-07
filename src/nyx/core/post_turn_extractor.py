"""第一層長期記憶：Post-Turn Extraction（`core_memory` 背景萃取器）。

核心規則：
1. **雙條件防抖動觸發**：
   - 每次對話存檔後，為該 `character_id` 重置閒置計時器（預設 180 秒 / 3 分鐘），到期即觸發背景萃取。
   - 若該角色未萃取訊息累積滿 10 輪（20 則），不等閒置計時直接觸發背景萃取。
2. **零成本過濾**：未萃取批次的實質總字數（扣除 `[EMO...]` 標籤與空白）若少於 20 字，
   直接推進 `memory_cursors.last_extracted_msg_id` 並跳過 LLM 呼叫。
3. **JSON Patch 更新**：
   - 輸出格式：`{"ops": [{"action": "ADD|UPDATE|DELETE", "id": 1, "content": "...", "keywords": ["詞1", "詞2"]}]}`。
   - 單角色上限 30 條；達上限時於 Prompt 中明確指示優先合併（UPDATE）或淘汰過時條目（DELETE）。
   - 成功寫入後才推進游標；若 LLM 呼叫、每日上限或 JSON 解析失敗，記錄 log 且絕不推進游標。
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from nyx.core.long_term_memory import DailyLLMBudgetGuard, parse_json_object
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, use_usage_context
from nyx.memory import (
    ChatSessionMessage,
    CoreMemoryItem,
    CoreMemoryPatchOp,
    LongTermMemoryStore,
)

logger = logging.getLogger(__name__)

# 可調整常數
DEFAULT_EXTRACTION_IDLE_SECONDS: float = 180.0  # 3 分鐘閒置防抖動
DEFAULT_EXTRACTION_TURN_THRESHOLD: int = 10  # 10 輪 = 20 則未萃取訊息立即觸發
DEFAULT_MIN_EXTRACTION_CHARS: int = 20  # 低於 20 字純寒暄零成本略過
DEFAULT_CORE_MEMORY_MAX_ITEMS: int = 30  # 單一角色核心記憶條數上限

_EMO_TAG_STRIP_PATTERN = re.compile(r"\[EMO(?::|\s+)\s*[A-Za-z0-9_-]+\s*\]", re.IGNORECASE)

EXTRACTION_SYSTEM_PROMPT = (
    "你是嚴謹的核心記憶萃取器，僅從對話中提煉使用者明確陳述的長期客觀事實、偏好與近況。\n"
    "嚴格規則：\n"
    "1. 只輸出合法 JSON：{\"ops\": [{\"action\": \"ADD|UPDATE|DELETE\", \"id\": 1, \"content\": \"...\", \"keywords\": [\"詞1\", \"詞2\"]}]}\n"
    "   無新事實或無須變動時一律回傳 {\"ops\": []}，嚴禁輸出任何 JSON 以外的解釋文字。\n"
    "2. 嚴禁過度推論、腦補、延伸猜測或加入未經證實的絕對詞（如「完全戒掉」「永遠」「從不」「最討厭」）；"
    "例如使用者只說「最近改喝無糖熱紅茶」，只能記錄為「最近改喝無糖熱紅茶」，不可自行腦補成「已完全戒掉冰美式」。\n"
    "3. 偏好或近況變更時，優先用 UPDATE 覆蓋舊條目（並帶入正確整數 id），避免重複堆疊並維持單角色 30 條上限；"
    "ADD 不填 id；DELETE 僅填整數 id。\n"
    "4. content 須為精簡台灣繁體中文單句；每筆 ADD/UPDATE 附帶 2~4 個精簡關鍵詞（keywords 陣列）。\n"
    "5. 原子化拆分原則：不同維度的獨立事實（例如居住地、飲食偏好、專案進度、寵物或興趣）必須拆分為各自獨立的單一事實條目，"
    "嚴禁將無關維度合併在同一條內（例如不可把「居住在板橋」與「喝無糖冰美式」寫在同一條），"
    "避免單一偏好變更時連帶將無關事實一併 superseded 或覆蓋。"
)


def _count_meaningful_chars(messages: Sequence[ChatSessionMessage]) -> int:
    """計算未萃取訊息扣除 `[EMO...]` 標籤與空白後的總字數，用於零成本過濾純寒暄。"""
    total = 0
    for msg in messages:
        without_emo = _EMO_TAG_STRIP_PATTERN.sub("", msg.content)
        compact = "".join(without_emo.split())
        total += len(compact)
    return total


def _format_existing_memories(memories: Sequence[CoreMemoryItem]) -> str:
    """格式化現有帶編號核心記憶列表，供模型進行 ADD / UPDATE / DELETE 判斷。"""
    if not memories:
        return "（目前尚無任何核心記憶）"
    lines: list[str] = []
    for item in memories:
        kw_suffix = f" [關鍵詞: {item.keywords}]" if item.keywords else ""
        lines.append(f"[{item.id}] {item.content}{kw_suffix}")
    return "\n".join(lines)


def _format_messages_for_extraction(messages: Sequence[ChatSessionMessage]) -> str:
    """格式化待萃取對話逐字稿（僅含文字與極簡附件標記）。"""
    lines: list[str] = []
    for msg in messages:
        speaker = "使用者" if msg.role == "user" else ("角色" if msg.role == "assistant" else "系統")
        clean_body = _EMO_TAG_STRIP_PATTERN.sub("", msg.content).strip()
        if msg.attachments:
            att_tags = " ".join(
                f"[附圖：{a.original_filename}]"
                if (a.kind == "image" and a.original_filename)
                else ("[附圖]" if a.kind == "image" else f"[附件：{a.original_filename or a.relative_path}]")
                for a in msg.attachments
            )
            clean_body = f"{clean_body} {att_tags}".strip()
        lines.append(f"{speaker}：{clean_body}")
    return "\n".join(lines)


def _parse_patch_ops(payload: dict[str, Any]) -> list[CoreMemoryPatchOp]:
    """嚴格驗證 LLM 回傳的 `{"ops": [...]}` JSON Patch 結構。"""
    raw_ops = payload.get("ops")
    if not isinstance(raw_ops, list):
        raise ValueError("JSON 缺少合法的 'ops' 陣列欄位")

    parsed: list[CoreMemoryPatchOp] = []
    for entry in raw_ops:
        if not isinstance(entry, dict):
            raise ValueError("ops 陣列內的元素必須為 JSON 物件")

        action = str(entry.get("action", "")).strip().upper()
        if action not in ("ADD", "UPDATE", "DELETE"):
            raise ValueError(f"不支援的 Patch action：'{action}'")

        raw_id = entry.get("id")
        op_id: int | None = None
        if raw_id is not None:
            if isinstance(raw_id, bool) or not isinstance(raw_id, int):
                raise ValueError(f"Patch id 必須為整數，實際收到：{raw_id!r}")
            op_id = raw_id

        content = str(entry.get("content", "") or "").strip()
        raw_keywords = entry.get("keywords", [])
        if isinstance(raw_keywords, str):
            keywords = tuple(raw_keywords.split())
        elif isinstance(raw_keywords, list):
            keywords = tuple(str(k).strip() for k in raw_keywords if str(k).strip())
        else:
            raise ValueError("keywords 必須為字串陣列或空白分隔字串")

        if action == "ADD":
            if not content:
                raise ValueError("ADD 操作必須提供非空的 content")
            parsed.append(CoreMemoryPatchOp(action="ADD", content=content, keywords=keywords))
        elif action == "UPDATE":
            if op_id is None or not content:
                raise ValueError("UPDATE 操作必須同時提供整數 id 與非空 content")
            parsed.append(
                CoreMemoryPatchOp(action="UPDATE", id=op_id, content=content, keywords=keywords)
            )
        else:  # DELETE
            if op_id is None:
                raise ValueError("DELETE 操作必須提供整數 id")
            parsed.append(CoreMemoryPatchOp(action="DELETE", id=op_id))

    return parsed


class PostTurnExtractor:
    """管理各角色獨立的防抖動計時、10 輪即時觸發與背景 `core_memory` JSON Patch 萃取。"""

    def __init__(
        self,
        *,
        store: LongTermMemoryStore,
        provider: BaseLLMProvider,
        budget_guard: DailyLLMBudgetGuard,
        idle_seconds: float = DEFAULT_EXTRACTION_IDLE_SECONDS,
        turn_threshold: int = DEFAULT_EXTRACTION_TURN_THRESHOLD,
        min_chars: int = DEFAULT_MIN_EXTRACTION_CHARS,
        max_core_memories: int = DEFAULT_CORE_MEMORY_MAX_ITEMS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if idle_seconds < 0:
            raise ValueError("idle_seconds 不可為負數")
        if turn_threshold < 1:
            raise ValueError("turn_threshold 必須大於等於 1")
        if min_chars < 0:
            raise ValueError("min_chars 不可為負數")
        if max_core_memories < 1:
            raise ValueError("max_core_memories 必須大於等於 1")

        self._store: LongTermMemoryStore = store
        self._provider: BaseLLMProvider = provider
        self._budget_guard: DailyLLMBudgetGuard = budget_guard
        self._idle_seconds: float = idle_seconds
        self._trigger_messages: int = turn_threshold * 2
        self._min_chars: int = min_chars
        self._max_core_memories: int = max_core_memories
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))

        # 各角色獨立的防抖動計時器、執行鎖與背景 Task 強引用集合
        self._timer_tasks: dict[str, asyncio.Task[None]] = {}
        self._active_tasks: set[asyncio.Task[None]] = set()
        self._locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, character_id: str) -> asyncio.Lock:
        lock = self._locks.get(character_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[character_id] = lock
        return lock

    @property
    def pending_timer_count(self) -> int:
        """目前等待倒數中的防抖動計時器數量。"""
        return len(self._timer_tasks)

    @property
    def active_task_count(self) -> int:
        """目前正在背景執行中的萃取任務數量。"""
        return len(self._active_tasks)

    def cancel_pending_timer(self, character_id: str) -> bool:
        """立即取消指定角色尚未到期的防抖動閒置計時器（於收到新訊息當下呼叫）。

        Returns:
            True 表示成功取消了一個待執行的計時器；False 表示原本無計時器。
        """
        existing = self._timer_tasks.pop(character_id, None)
        if existing is not None and not existing.done():
            existing.cancel()
            return True
        return False

    def _cancel_timer(self, character_id: str) -> None:
        self.cancel_pending_timer(character_id)

    def _track_extraction_task(self, character_id: str) -> asyncio.Task[None]:
        task = asyncio.create_task(
            self._run_background_extract(character_id),
            name=f"nyx-post-turn-extract-{character_id}",
        )
        self._active_tasks.add(task)
        task.add_done_callback(lambda finished: self._on_extract_done(finished, character_id))
        return task

    def _on_extract_done(self, task: asyncio.Task[None], character_id: str) -> None:
        self._active_tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(
                "背景核心記憶萃取任務發生未預期錯誤 (character_id=%s): %s",
                character_id,
                exc,
                exc_info=exc,
            )

    async def _run_background_extract(self, character_id: str) -> None:
        try:
            await self.extract_once(character_id)
        except Exception:
            logger.exception(
                "背景核心記憶萃取失敗，游標維持不變 (character_id=%s)",
                character_id,
            )

    async def _idle_timer_worker(self, character_id: str) -> None:
        try:
            await asyncio.sleep(self._idle_seconds)
        except asyncio.CancelledError:
            return
        finally:
            # 僅當自己仍是該角色最新的計時器時才移除登記
            current = asyncio.current_task()
            if self._timer_tasks.get(character_id) is current:
                self._timer_tasks.pop(character_id, None)

        self._track_extraction_task(character_id)

    async def notify_turn_saved(self, character_id: str) -> asyncio.Task[None] | None:
        """對話寫入 `chat_messages` 後呼叫，依雙條件決定立即觸發或重置閒置計時器。

        - 若未萃取訊息累積達 `turn_threshold` 輪（預設 10 輪 = 20 則）：取消閒置計時並立即背景萃取。
        - 否則：為該角色重置 `idle_seconds`（預設 180 秒）防抖動計時器。
        """
        unextracted_count = await self._store.count_unextracted_messages(character_id)
        if unextracted_count <= 0:
            return None

        if unextracted_count >= self._trigger_messages:
            self._cancel_timer(character_id)
            return self._track_extraction_task(character_id)

        # 未滿 10 輪：重置該角色的閒置防抖動計時器
        self._cancel_timer(character_id)
        timer_task = asyncio.create_task(
            self._idle_timer_worker(character_id),
            name=f"nyx-extract-debounce-{character_id}",
        )
        self._timer_tasks[character_id] = timer_task
        return timer_task

    async def extract_once(self, character_id: str) -> bool:
        """為指定角色執行一次核心記憶萃取。

        Returns:
            True 表示成功呼叫模型並套用更新（含空 ops 並推進游標）；
            False 表示無新訊息、純寒暄已零成本略過、達每日上限或解析／呼叫失敗。
        """
        async with self._get_lock(character_id):
            cursor_id, messages = await self._store.get_unextracted_messages(character_id)
            latest_any_msg_id = await self._store.get_latest_message_id(character_id)
            if not messages:
                # 若只有瞬時工具查詢輪（is_ephemeral = 1），仍須零成本推進游標避免游標卡死
                if latest_any_msg_id > cursor_id:
                    await self._store.advance_cursor(
                        character_id,
                        latest_any_msg_id,
                        now=self._clock(),
                    )
                return False

            newest_msg_id = max(messages[-1].id, latest_any_msg_id)

            # 1. 零成本過濾：實質總字數少於 min_chars（預設 20 字）直接推進游標並跳過 LLM
            meaningful_chars = _count_meaningful_chars(messages)
            if meaningful_chars < self._min_chars:
                await self._store.advance_cursor(
                    character_id,
                    newest_msg_id,
                    now=self._clock(),
                )
                logger.debug(
                    "未萃取對話總字數僅 %d 字 (<%d)，視為純寒暄直接推進游標至 #%d (character_id=%s)",
                    meaningful_chars,
                    self._min_chars,
                    newest_msg_id,
                    character_id,
                )
                return False

            # 2. 每日背景 LLM 呼叫上限護欄
            if not self._budget_guard.try_consume(f"post_turn_extract:{character_id}"):
                return False

            # 3. 組裝 JSON Patch Prompt（達 30 條上限時指示模型優先合併或淘汰過時條目）
            existing_memories = await self._store.list_core_memories(character_id)
            cap_notice = ""
            if len(existing_memories) >= self._max_core_memories:
                cap_notice = (
                    f"\n【容量上限警告】此角色的核心記憶已達上限（{len(existing_memories)}/{self._max_core_memories} 條），"
                    "請務必優先使用 UPDATE 合併相近記憶，或使用 DELETE 淘汰過時／低價值條目，避免記憶數量持續膨脹。\n"
                )

            user_prompt = (
                f"【現有核心記憶列表（共 {len(existing_memories)} 條，上限 {self._max_core_memories} 條）】\n"
                f"{_format_existing_memories(existing_memories)}\n"
                f"{cap_notice}\n"
                f"【新增未萃取對話（共 {len(messages)} 則）】\n"
                f"{_format_messages_for_extraction(messages)}\n\n"
                "請輸出符合規格的 JSON Patch："
            )

            # 4. 呼叫便宜模型並嚴格解析 JSON（任何錯誤皆不推進游標）
            try:
                with use_usage_context(
                    slot="background",
                    feature="post_turn",
                    character_id=character_id,
                ):
                    raw_reply = await self._provider.generate(
                        [ChatMessage.text("user", user_prompt)],
                        system_instruction=EXTRACTION_SYSTEM_PROMPT,
                        options=LLMGenerateOptions(temperature=0.1, thinking_budget=0),
                    )
                parsed_json = parse_json_object(raw_reply)
                ops = _parse_patch_ops(parsed_json)
            except Exception:
                logger.exception(
                    "核心記憶萃取模型呼叫或 JSON 解析失敗，未推進游標 (character_id=%s, newest_msg_id=%d)",
                    character_id,
                    newest_msg_id,
                )
                return False

            # 5. 原子套用 ADD / UPDATE / DELETE 並推進游標
            await self._store.apply_core_memory_ops(
                character_id,
                ops,
                advance_cursor_to=newest_msg_id,
                now=self._clock(),
            )
            return True

    async def wait_all(self, *, include_timers: bool = False) -> None:
        """等待所有背景萃取任務完成（可選是否同時等待防抖動計時器自然觸發）。"""
        if include_timers:
            while self._timer_tasks or self._active_tasks:
                pending = list(self._timer_tasks.values()) + list(self._active_tasks)
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
        else:
            while self._active_tasks:
                snapshot = list(self._active_tasks)
                await asyncio.gather(*snapshot, return_exceptions=True)

    async def shutdown(self) -> None:
        """優雅關閉：取消所有尚未觸發的閒置計時器，並等待執行中的萃取任務安全落盤。"""
        timers = list(self._timer_tasks.values())
        self._timer_tasks.clear()
        for task in timers:
            if not task.done():
                task.cancel()
        if timers:
            await asyncio.gather(*timers, return_exceptions=True)
        await self.wait_all(include_timers=False)
