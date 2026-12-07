"""純記憶體無痕工具視窗管理器（IncognitoSessionStore）。

設計原則：
1. **零資料庫寫入、零磁碟殘留**：完全存活於行程記憶體中，不寫入 `nyx.db`，
   絕不建立 `chat_sessions` / `chat_messages`，亦不觸發 `RollingSummary`、
   `PostTurnExtractor`、`DreamCycle` 或 `FTS5`。
2. **嚴格依 `character_id` 隔離**：每個角色獨立維護最多 8 輪（16 則）無痕對話供連續追問。
3. **30 分鐘閒置自動刪除（`ttl_seconds = 1800`）**：每次讀寫前自動檢查逾時並清空過期角色
   之無痕紀錄，支援注入 `clock` 方便單元測試驗證逾時行為。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from nyx.characters.models import CHARACTER_ID_PATTERN
from nyx.memory.models import AttachmentRef, ChatSessionMessage, MessageRole

DEFAULT_INCOGNITO_TTL_SECONDS: float = 1800.0  # 30 分鐘閒置自動清除
DEFAULT_INCOGNITO_MAX_TURNS: int = 8  # 最多保留最近 8 輪（16 則）


def _ensure_utc(dt: datetime | None = None) -> datetime:
    if dt is None:
        return datetime.now(UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _require_character_id(character_id: str) -> str:
    cleaned = character_id.strip()
    if not CHARACTER_ID_PATTERN.match(cleaned):
        raise ValueError(f"不合法的 character_id：'{character_id}'")
    return cleaned


@dataclass
class _IncognitoBucket:
    """單一角色在記憶體中的無痕對話狀態桶。"""

    messages: list[ChatSessionMessage] = field(default_factory=list)
    last_active_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    next_id: int = 1


class IncognitoSessionStore:
    """純記憶體、依角色隔離、30 分鐘閒置自動清除的無痕對話管理器。"""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_INCOGNITO_TTL_SECONDS,
        max_turns: int = DEFAULT_INCOGNITO_MAX_TURNS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds 必須大於 0")
        if max_turns < 1:
            raise ValueError("max_turns 必須大於等於 1")

        self._ttl_seconds: float = float(ttl_seconds)
        self._max_messages: int = int(max_turns) * 2
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
        self._buckets: dict[str, _IncognitoBucket] = {}

    @property
    def ttl_seconds(self) -> float:
        """無痕視窗閒置自動清除秒數（預設 1800 秒 = 30 分鐘）。"""
        return self._ttl_seconds

    def _resolve_now(self, now: datetime | None) -> datetime:
        return _ensure_utc(now if now is not None else self._clock())

    def _purge_if_expired(self, character_id: str, current_dt: datetime) -> _IncognitoBucket | None:
        """若該角色無痕對話已閒置達 `ttl_seconds`，立即自記憶體刪除並回傳 None。"""
        bucket = self._buckets.get(character_id)
        if bucket is None:
            return None
        elapsed = (current_dt - bucket.last_active_at).total_seconds()
        if elapsed >= self._ttl_seconds:
            self._buckets.pop(character_id, None)
            return None
        return bucket

    def get_messages(
        self,
        character_id: str,
        *,
        now: datetime | None = None,
    ) -> list[ChatSessionMessage]:
        """讀取指定角色尚未過期的無痕對話清單（由舊到新排序）。"""
        cid = _require_character_id(character_id)
        current_dt = self._resolve_now(now)
        bucket = self._purge_if_expired(cid, current_dt)
        if bucket is None:
            return []
        return list(bucket.messages)

    def append_message(
        self,
        character_id: str,
        role: MessageRole,
        content: str,
        *,
        attachments: Sequence[AttachmentRef] | None = None,
        now: datetime | None = None,
    ) -> ChatSessionMessage:
        """於純記憶體中為指定角色寫入一則無痕訊息，並刷新 30 分鐘存活計時。"""
        cid = _require_character_id(character_id)
        current_dt = self._resolve_now(now)
        bucket = self._purge_if_expired(cid, current_dt)
        if bucket is None:
            bucket = _IncognitoBucket(last_active_at=current_dt)
            self._buckets[cid] = bucket

        msg = ChatSessionMessage(
            id=bucket.next_id,
            session_id=0,
            character_id=cid,
            role=role,
            content=content,
            attachments=list(attachments) if attachments else [],
            is_ephemeral=True,
            created_at=current_dt.isoformat(),
        )
        bucket.next_id += 1
        bucket.last_active_at = current_dt
        bucket.messages.append(msg)
        if len(bucket.messages) > self._max_messages:
            bucket.messages = bucket.messages[-self._max_messages :]
        return msg

    def clear(self, character_id: str) -> int:
        """手動立即清空指定角色的無痕視窗，回傳清除的訊息則數。"""
        cid = _require_character_id(character_id)
        bucket = self._buckets.pop(cid, None)
        return len(bucket.messages) if bucket is not None else 0

    def get_status(
        self,
        character_id: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """取得指定角色的無痕對話內容與剩餘存活秒數（供前端 `/api/incognito/{character_id}` 使用）。"""
        cid = _require_character_id(character_id)
        current_dt = self._resolve_now(now)
        bucket = self._purge_if_expired(cid, current_dt)
        if bucket is None or not bucket.messages:
            return {
                "character_id": cid,
                "active": False,
                "message_count": 0,
                "ttl_seconds": int(self._ttl_seconds),
                "remaining_seconds": 0,
                "messages": [],
            }

        elapsed = max(0.0, (current_dt - bucket.last_active_at).total_seconds())
        remaining = max(0, int(round(self._ttl_seconds - elapsed)))
        return {
            "character_id": cid,
            "active": True,
            "message_count": len(bucket.messages),
            "ttl_seconds": int(self._ttl_seconds),
            "remaining_seconds": remaining,
            "messages": [
                {
                    "id": m.id,
                    "role": m.role,
                    "content": m.content,
                    "created_at": m.created_at,
                }
                for m in bucket.messages
            ],
        }
