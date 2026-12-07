"""單一聊天視窗（Session）短期上下文與滾動摘要資料存取層。

職責純粹聚焦於 `chat_sessions` 與 `chat_messages` 兩張資料表：
- 依 `character_id` 嚴格隔離所有查詢與寫入。
- 超過 `session_timeout_minutes`（預設 60 分鐘）無互動時自動切分新 Session，不沿用舊摘要。
- 提供滑動視窗讀取（未摘要之近期 N 則）與最舊批次讀取（供背景滾動摘要使用）。
- 更新摘要時使用 `WHERE id = ? AND summarized_up_to_id = ?` 樂觀鎖防止併發覆寫或跳號。
- `chat_messages.attachments_json` 為 nullable，僅儲存輕量檔案路徑與類型，嚴禁存入 Base64 或文件內文。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import aiosqlite

from nyx.characters.models import CHARACTER_ID_PATTERN
from nyx.memory.database import Database
from nyx.memory.models import (
    AttachmentRef,
    ChatSessionMessage,
    ChatSessionOverview,
    ChatSessionRecord,
    MessageRole,
)

# 清理回覆中可能出現的 [EMO:XXX] 標記（供過往回憶標題顯示）
_EMO_TAG_RE = re.compile(r"\[EMO:[^\]]+\]\s*", re.IGNORECASE)
DEFAULT_SESSION_TITLE_MAX_CHARS: int = 28


def _build_session_title(
    summary: str,
    first_user_text: str | None,
    first_any_text: str | None,
    *,
    max_chars: int = DEFAULT_SESSION_TITLE_MAX_CHARS,
) -> str:
    """組合簡潔的過往回憶標題：優先使用摘要，否則取首句使用者訊息，最後回退至首則訊息。"""
    raw = (summary or "").strip() or (first_user_text or "").strip() or (first_any_text or "").strip()
    cleaned = _EMO_TAG_RE.sub("", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return "過往對話"
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[:max_chars].rstrip() + "…"

# 預設可調常數（單一視窗短期記憶與滾動摘要參數）
DEFAULT_SESSION_TIMEOUT_MINUTES: int = 60
DEFAULT_CONTEXT_WINDOW_TURNS: int = 8  # 8 輪 = 16 則原始訊息
DEFAULT_SUMMARY_TRIGGER_TURNS: int = 16  # 16 輪 = 32 則未摘要訊息觸發背景摘要
DEFAULT_SUMMARY_BATCH_TURNS: int = 8  # 每次將最舊 8 輪 = 16 則濃縮進摘要
DEFAULT_SUMMARY_MAX_CHARS: int = 150


def _ensure_utc(dt: datetime | None = None) -> datetime:
    """回傳帶 UTC 時區資訊的 datetime。"""
    if dt is None:
        return datetime.now(UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_iso_utc(raw: str) -> datetime:
    """將資料庫中的 ISO-8601 時間字串解析為 UTC datetime。"""
    parsed = datetime.fromisoformat(raw)
    return _ensure_utc(parsed)


def _require_character_id(character_id: str) -> str:
    """驗證合法的 character_id，防止空值或異常識別碼破壞隔離。"""
    cleaned = character_id.strip()
    if not CHARACTER_ID_PATTERN.match(cleaned):
        raise ValueError(f"不合法的 character_id：'{character_id}'")
    return cleaned


def _serialize_attachments(attachments: Sequence[AttachmentRef] | None) -> str | None:
    """將附件清單序列化為精簡 JSON（僅含路徑與類型）；無附件時回傳 None 存入 SQLite NULL。"""
    if not attachments:
        return None
    payload = [
        {
            "kind": item.kind,
            "relative_path": item.relative_path,
            "mime_type": item.mime_type,
            "original_filename": item.original_filename,
            "size_bytes": item.size_bytes,
        }
        for item in attachments
    ]
    return json.dumps(payload, ensure_ascii=False)


class SessionStore:
    """管理 `chat_sessions` 與 `chat_messages` 的角色隔離讀寫操作。"""

    def __init__(self, database: Database) -> None:
        self._db: Database = database

    @property
    def database(self) -> Database:
        """取得底層 SQLite Database 實例。"""
        return self._db

    async def create_session(
        self,
        character_id: str,
        *,
        now: datetime | None = None,
    ) -> ChatSessionRecord:
        """明確為指定角色建立一個全新的空白 Session（summary=''、summarized_up_to_id=0）。"""
        cid = _require_character_id(character_id)
        now_iso = _ensure_utc(now).isoformat()

        cursor = await self._db.connection.execute(
            """
            INSERT INTO chat_sessions (
                character_id, summary, summarized_up_to_id, last_active_at, created_at
            )
            VALUES (?, '', 0, ?, ?)
            """,
            (cid, now_iso, now_iso),
        )
        await self._db.connection.commit()

        row_id = cursor.lastrowid
        assert row_id is not None
        return ChatSessionRecord(
            id=int(row_id),
            character_id=cid,
            summary="",
            summarized_up_to_id=0,
            last_active_at=now_iso,
            created_at=now_iso,
        )

    async def get_latest_session(self, character_id: str) -> ChatSessionRecord | None:
        """取得指定角色最近一次活動的 Session；若尚無紀錄則回傳 None。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            """
            SELECT id, character_id, summary, summarized_up_to_id, last_active_at, created_at
            FROM chat_sessions
            WHERE character_id = ?
            ORDER BY last_active_at DESC, id DESC
            LIMIT 1
            """,
            (cid,),
        ) as cursor:
            row = await cursor.fetchone()
        return self._row_to_session(row) if row is not None else None

    async def get_session(
        self,
        character_id: str,
        session_id: int,
    ) -> ChatSessionRecord | None:
        """依 `character_id` 與 `session_id` 取得單一 Session（嚴格驗證角色歸屬）。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            """
            SELECT id, character_id, summary, summarized_up_to_id, last_active_at, created_at
            FROM chat_sessions
            WHERE id = ? AND character_id = ?
            """,
            (int(session_id), cid),
        ) as cursor:
            row = await cursor.fetchone()
        return self._row_to_session(row) if row is not None else None

    async def list_sessions(
        self,
        character_id: str,
        *,
        limit: int = 10,
    ) -> list[ChatSessionRecord]:
        """列出指定角色最近的 Session 清單（由新到舊）。"""
        cid = _require_character_id(character_id)
        if limit <= 0:
            return []
        async with self._db.connection.execute(
            """
            SELECT id, character_id, summary, summarized_up_to_id, last_active_at, created_at
            FROM chat_sessions
            WHERE character_id = ?
            ORDER BY last_active_at DESC, id DESC
            LIMIT ?
            """,
            (cid, int(limit)),
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_session(row) for row in rows]

    async def get_active_session_if_valid(
        self,
        character_id: str,
        *,
        now: datetime | None = None,
        timeout_minutes: int = DEFAULT_SESSION_TIMEOUT_MINUTES,
    ) -> ChatSessionRecord | None:
        """取得尚未逾時的目前活躍 Session；若不存在或已超過 `timeout_minutes` 則回傳 None（不預先建庫）。"""
        cid = _require_character_id(character_id)
        current_dt = _ensure_utc(now)
        latest = await self.get_latest_session(cid)
        if latest is None:
            return None

        last_active_dt = _parse_iso_utc(latest.last_active_at)
        if (current_dt - last_active_dt) > timedelta(minutes=timeout_minutes):
            return None
        return latest

    async def list_non_empty_sessions(
        self,
        character_id: str,
        *,
        limit: int = 30,
    ) -> list[ChatSessionOverview]:
        """列出指定角色含有實際非 ephemeral 對話的 Session 清單（由新到舊，自動過濾空 Session）。"""
        cid = _require_character_id(character_id)
        if limit <= 0:
            return []

        async with self._db.connection.execute(
            """
            SELECT
                s.id,
                s.character_id,
                s.summary,
                s.last_active_at,
                s.created_at,
                COUNT(m.id) AS message_count,
                (
                    SELECT m1.content
                    FROM chat_messages m1
                    WHERE m1.session_id = s.id
                      AND m1.character_id = s.character_id
                      AND m1.is_ephemeral = 0
                      AND m1.role = 'user'
                    ORDER BY m1.id ASC
                    LIMIT 1
                ) AS first_user_text,
                (
                    SELECT m2.content
                    FROM chat_messages m2
                    WHERE m2.session_id = s.id
                      AND m2.character_id = s.character_id
                      AND m2.is_ephemeral = 0
                    ORDER BY m2.id ASC
                    LIMIT 1
                ) AS first_any_text
            FROM chat_sessions s
            INNER JOIN chat_messages m
                ON m.session_id = s.id
               AND m.character_id = s.character_id
               AND m.is_ephemeral = 0
            WHERE s.character_id = ?
            GROUP BY s.id, s.character_id, s.summary, s.last_active_at, s.created_at
            ORDER BY s.last_active_at DESC, s.id DESC
            LIMIT ?
            """,
            (cid, int(limit)),
        ) as cursor:
            rows = await cursor.fetchall()

        return [
            ChatSessionOverview(
                id=int(row["id"]),
                character_id=str(row["character_id"]),
                title=_build_session_title(
                    str(row["summary"] or ""),
                    row["first_user_text"],
                    row["first_any_text"],
                ),
                summary=str(row["summary"] or ""),
                message_count=int(row["message_count"]),
                last_active_at=str(row["last_active_at"]),
                created_at=str(row["created_at"]),
            )
            for row in rows
        ]

    async def get_session_messages(
        self,
        character_id: str,
        session_id: int,
        *,
        include_ephemeral: bool = False,
        limit: int | None = None,
    ) -> list[ChatSessionMessage]:
        """唯讀讀取指定 Session 的完整歷史訊息（依角色隔離、由舊到新排序，預設排除 `is_ephemeral = 1`）。"""
        cid = _require_character_id(character_id)
        ephemeral_clause = "" if include_ephemeral else "AND is_ephemeral = 0"
        limit_clause = "LIMIT ?" if (limit is not None and limit > 0) else ""
        params: list[object] = [cid, int(session_id)]
        if limit_clause:
            params.append(int(limit))  # type: ignore[arg-type]

        async with self._db.connection.execute(
            f"""
            SELECT id, session_id, character_id, role, content, attachments_json, is_ephemeral, created_at
            FROM chat_messages
            WHERE character_id = ? AND session_id = ? {ephemeral_clause}
            ORDER BY id ASC
            {limit_clause}
            """,
            tuple(params),
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_message(row) for row in rows]

    async def get_or_create_active_session(
        self,
        character_id: str,
        *,
        now: datetime | None = None,
        timeout_minutes: int = DEFAULT_SESSION_TIMEOUT_MINUTES,
    ) -> ChatSessionRecord:
        """取得目前作用中的 Session；若不存在或距 `last_active_at` 超過 `timeout_minutes` 則自動開新視窗。"""
        cid = _require_character_id(character_id)
        current_dt = _ensure_utc(now)
        latest = await self.get_latest_session(cid)

        if latest is None:
            return await self.create_session(cid, now=current_dt)

        last_active_dt = _parse_iso_utc(latest.last_active_at)
        if (current_dt - last_active_dt) > timedelta(minutes=timeout_minutes):
            # 逾時切分新視窗：不沿用舊 Session 的短期摘要
            return await self.create_session(cid, now=current_dt)

        return latest

    async def append_message(
        self,
        character_id: str,
        session_id: int,
        role: MessageRole,
        content: str,
        *,
        attachments: Sequence[AttachmentRef] | None = None,
        is_ephemeral: bool = False,
        now: datetime | None = None,
    ) -> ChatSessionMessage:
        """將逐字訊息寫入 `chat_messages` 並同步更新所屬 `chat_sessions.last_active_at`。"""
        cid = _require_character_id(character_id)
        session = await self.get_session(cid, session_id)
        if session is None:
            raise ValueError(
                f"找不到隸屬於角色 '{cid}' 的 Session #{session_id}，拒絕跨角色寫入"
            )

        now_iso = _ensure_utc(now).isoformat()
        attachment_list = list(attachments) if attachments else []
        attachments_json = _serialize_attachments(attachment_list)
        ephemeral_flag = 1 if is_ephemeral else 0

        cursor = await self._db.connection.execute(
            """
            INSERT INTO chat_messages (
                session_id, character_id, role, content, attachments_json, is_ephemeral, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (session.id, cid, role, content, attachments_json, ephemeral_flag, now_iso),
        )
        await self._db.connection.execute(
            """
            UPDATE chat_sessions
            SET last_active_at = ?
            WHERE id = ? AND character_id = ?
            """,
            (now_iso, session.id, cid),
        )
        await self._db.connection.commit()

        row_id = cursor.lastrowid
        assert row_id is not None
        return ChatSessionMessage(
            id=int(row_id),
            session_id=session.id,
            character_id=cid,
            role=role,
            content=content,
            attachments=attachment_list,
            is_ephemeral=bool(is_ephemeral),
            created_at=now_iso,
        )

    async def get_recent_unsummarized_messages(
        self,
        character_id: str,
        session_id: int,
        *,
        summarized_up_to_id: int,
        max_messages: int = DEFAULT_CONTEXT_WINDOW_TURNS * 2,
    ) -> list[ChatSessionMessage]:
        """讀取指定 Session 中尚未被摘要（`id > summarized_up_to_id`）的最近 N 則原始訊息（由舊到新排序）。"""
        cid = _require_character_id(character_id)
        if max_messages <= 0:
            return []

        async with self._db.connection.execute(
            """
            SELECT id, session_id, character_id, role, content, attachments_json, is_ephemeral, created_at
            FROM chat_messages
            WHERE character_id = ? AND session_id = ? AND id > ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (cid, int(session_id), int(summarized_up_to_id), int(max_messages)),
        ) as cursor:
            rows = list(await cursor.fetchall())

        rows.reverse()
        return [self._row_to_message(row) for row in rows]

    async def count_unsummarized_messages(
        self,
        character_id: str,
        session_id: int,
        *,
        summarized_up_to_id: int,
    ) -> int:
        """統計指定 Session 目前尚未被納入摘要的正常訊息總則數（永久排除 `is_ephemeral = 1`）。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            """
            SELECT COUNT(*)
            FROM chat_messages
            WHERE character_id = ? AND session_id = ? AND id > ? AND is_ephemeral = 0
            """,
            (cid, int(session_id), int(summarized_up_to_id)),
        ) as cursor:
            row = await cursor.fetchone()
            return int(row[0]) if row is not None else 0

    async def get_oldest_unsummarized_batch(
        self,
        character_id: str,
        session_id: int,
        *,
        summarized_up_to_id: int,
        batch_size: int = DEFAULT_SUMMARY_BATCH_TURNS * 2,
    ) -> list[ChatSessionMessage]:
        """取出指定 Session 中最舊的 `batch_size` 則正常未摘要訊息（永久排除 `is_ephemeral = 1`）。"""
        cid = _require_character_id(character_id)
        if batch_size <= 0:
            return []

        async with self._db.connection.execute(
            """
            SELECT id, session_id, character_id, role, content, attachments_json, is_ephemeral, created_at
            FROM chat_messages
            WHERE character_id = ? AND session_id = ? AND id > ? AND is_ephemeral = 0
            ORDER BY id ASC
            LIMIT ?
            """,
            (cid, int(session_id), int(summarized_up_to_id), int(batch_size)),
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_message(row) for row in rows]

    async def update_session_summary_optimistic(
        self,
        character_id: str,
        session_id: int,
        *,
        expected_summarized_up_to_id: int,
        new_summary: str,
        new_summarized_up_to_id: int,
    ) -> bool:
        """以樂觀鎖更新 Session 摘要與游標，避免併發背景摘要覆寫或跳號。

        SQL 條件明確鎖定 `WHERE id = ? AND summarized_up_to_id = ? AND character_id = ?`。
        """
        cid = _require_character_id(character_id)
        if new_summarized_up_to_id <= expected_summarized_up_to_id:
            raise ValueError("new_summarized_up_to_id 必須大於 expected_summarized_up_to_id")

        cursor = await self._db.connection.execute(
            """
            UPDATE chat_sessions
            SET summary = ?, summarized_up_to_id = ?
            WHERE id = ? AND summarized_up_to_id = ? AND character_id = ?
            """,
            (
                new_summary.strip(),
                int(new_summarized_up_to_id),
                int(session_id),
                int(expected_summarized_up_to_id),
                cid,
            ),
        )
        await self._db.connection.commit()
        return cursor.rowcount == 1

    @staticmethod
    def _row_to_session(row: aiosqlite.Row) -> ChatSessionRecord:
        return ChatSessionRecord(
            id=int(row["id"]),
            character_id=str(row["character_id"]),
            summary=str(row["summary"] or ""),
            summarized_up_to_id=int(row["summarized_up_to_id"]),
            last_active_at=str(row["last_active_at"]),
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _row_to_message(row: aiosqlite.Row) -> ChatSessionMessage:
        raw_json = row["attachments_json"]
        attachments = (
            [AttachmentRef.model_validate(item) for item in json.loads(raw_json)]
            if raw_json
            else []
        )
        keys = set(row.keys())
        return ChatSessionMessage(
            id=int(row["id"]),
            session_id=int(row["session_id"]),
            character_id=str(row["character_id"]),
            role=row["role"],
            content=str(row["content"]),
            attachments=attachments,
            is_ephemeral=bool(row["is_ephemeral"]) if "is_ephemeral" in keys else False,
            created_at=str(row["created_at"]),
        )
