"""雙層長期記憶共用護欄、JSON 解析與 Prompt 掛載區塊組裝函式。

包含：
- `DailyLLMBudgetGuard`：跨層共用的單日背景 LLM 呼叫上限護欄（預設每日總上限 50 次）。
- `parse_json_object`：安全剝離 Markdown code fence 並解析嚴格 JSON 物件。
- `build_long_term_memory_block(db, character_id)`：組裝 `core_memory`（條列）與最近 3 天
  `diaries`（按日期由舊到新排序），供短期視窗的 `extra_memory_block` 無痛注入。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from typing import Any

from nyx.memory import (
    DEFAULT_CORE_MEMORY_ACTIVE_LIMIT,
    Database,
    LongTermMemoryStore,
    SelfNoteItem,
)

logger = logging.getLogger(__name__)

# 單日背景 LLM 呼叫總上限（可依實際預算調整，防止異常迴圈燒額度）
DEFAULT_DAILY_BG_LLM_LIMIT: int = 50
DEFAULT_RECENT_DIARY_DAYS: int = 3

_CODE_FENCE_PATTERN = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class DailyLLMBudgetGuard:
    """輕量級單日背景 LLM 呼叫上限護欄（純記憶體計數，換日自動歸零）。"""

    def __init__(
        self,
        *,
        daily_limit: int = DEFAULT_DAILY_BG_LLM_LIMIT,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if daily_limit < 0:
            raise ValueError("daily_limit 不可為負數")
        self._daily_limit: int = daily_limit
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
        self._current_date: date = self._today()
        self._count: int = 0

    def _today(self) -> date:
        return self._clock().date()

    def _rollover_if_needed(self) -> None:
        today = self._today()
        if today != self._current_date:
            self._current_date = today
            self._count = 0

    @property
    def daily_limit(self) -> int:
        """取得每日上限值。"""
        return self._daily_limit

    @property
    def used_today(self) -> int:
        """取得今日已消耗的背景 LLM 呼叫次數。"""
        self._rollover_if_needed()
        return self._count

    @property
    def remaining_today(self) -> int:
        """取得今日剩餘可用的背景 LLM 呼叫次數。"""
        return max(0, self._daily_limit - self.used_today)

    def try_consume(self, reason: str = "") -> bool:
        """嘗試扣減 1 次今日額度；超限時記錄 warning 並回傳 False。"""
        self._rollover_if_needed()
        if self._count >= self._daily_limit:
            logger.warning(
                "已達每日背景 LLM 呼叫上限 (%d/%d)，已自動跳過此次背景請求 (%s)",
                self._count,
                self._daily_limit,
                reason or "background_task",
            )
            return False
        self._count += 1
        return True


def parse_json_object(raw_text: str) -> dict[str, Any]:
    """從 LLM 輸出中安全解析單一 JSON 物件（支援自動去除 ```json 圍欄）。"""
    cleaned = raw_text.strip()
    if not cleaned:
        raise ValueError("LLM 回傳空字串，無法解析 JSON")

    cleaned = _CODE_FENCE_PATTERN.sub("", cleaned).strip()

    # 若前後混有零星說明文字，嘗試擷取最外層 {...}
    if not cleaned.startswith("{"):
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]

    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError(f"預期 JSON 物件 (dict)，實際得到 {type(parsed).__name__}")
    return parsed


async def build_long_term_memory_block(
    db: Database | LongTermMemoryStore,
    character_id: str,
    *,
    recent_diary_days: int = DEFAULT_RECENT_DIARY_DAYS,
    max_core_memories: int = DEFAULT_CORE_MEMORY_ACTIVE_LIMIT,
) -> str:
    """組裝指定角色的長期記憶文字區塊，供短期視窗的 `extra_memory_block` 注入。

    規則：
    - 僅撈出該角色 `status='active'` 的 `core_memory`（依權重與最後提及時間排序，上限 30 條）。
    - 撈出該角色最近 `3` 天 `diaries`（按日期由舊到新排序）。
    - 若兩者皆為空，回傳空字串 `""`。
    """
    store = db if isinstance(db, LongTermMemoryStore) else LongTermMemoryStore(db)
    memories = await store.list_core_memories(
        character_id,
        statuses=("active",),
        limit=max_core_memories,
    )
    diaries = await store.get_recent_diaries_chronological(
        character_id,
        days=recent_diary_days,
    )

    sections: list[str] = []

    if memories:
        mem_lines = ["### 核心記憶"]
        for item in memories:
            mem_lines.append(f"- {item.content}")
        sections.append("\n".join(mem_lines))

    if diaries:
        diary_lines = ["### 近期角色日記"]
        for entry in diaries:
            body = entry.display_content
            if body:
                diary_lines.append(f"- [{entry.diary_date}] {body}")
        if len(diary_lines) > 1:
            sections.append("\n".join(diary_lines))

    return "\n\n".join(sections)


def format_self_notes_opening_block(notes: Sequence[SelfNoteItem]) -> str:
    """將 L4 自我認知體悟格式化為極簡開場回憶區塊（嚴格僅於新 Session 第 1 輪動態注入）。"""
    lines = [f"- {note.content.strip()}" for note in notes if note.content.strip()]
    if not lines:
        return ""
    return "【關於我自己的相處體悟（僅開場回憶）】\n" + "\n".join(lines)
