"""角色嚴格隔離的記憶庫資料存取層（Repository）。

所有公開讀寫方法皆強制要求傳入 `character_id`，且所有 SQL 查詢、更新與刪除
均綁定 `WHERE character_id = ?`，確保不同角色之間的記憶完全獨立不互通。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime

import aiosqlite

from nyx.characters.models import CHARACTER_ID_PATTERN
from nyx.memory.database import Database
from nyx.memory.models import (
    AttachmentRef,
    CoreMemoryItem,
    DiaryItem,
    LorebookItem,
    MessageRecord,
    MessageRole,
)
from nyx.memory.session_store import SessionStore


def _utc_now_iso() -> str:
    """回傳目前 UTC 時間的 ISO-8601 字串。"""
    return datetime.now(UTC).isoformat()


def _require_character_id(character_id: str) -> str:
    """驗證並回傳合法的 character_id，避免空值或異常識別碼繞過隔離。"""
    cleaned = character_id.strip()
    if not CHARACTER_ID_PATTERN.match(cleaned):
        raise ValueError(f"不合法的 character_id：'{character_id}'")
    return cleaned


class MemoryRepository:
    """封裝四張記憶資料表（messages、core_memory、diaries、lorebook）的隔離讀寫介面。"""

    def __init__(self, database: Database) -> None:
        self._db: Database = database

    @property
    def database(self) -> Database:
        """取得底層 SQLite Database 實例。"""
        return self._db

    # =========================================================================
    # 1. chat_messages：統一對話歷史與多模態附件參照（共用單一訊息主表）
    # =========================================================================

    async def add_message(
        self,
        character_id: str,
        role: MessageRole,
        content: str,
        attachments: Sequence[AttachmentRef] | None = None,
        created_at: str | None = None,
    ) -> MessageRecord:
        """寫入一則隸屬於指定角色的對話訊息至統一的 `chat_messages` 表。"""
        cid = _require_character_id(character_id)
        now_dt = datetime.fromisoformat(created_at) if created_at else datetime.now(UTC)
        session_store = SessionStore(self._db)
        session = await session_store.get_or_create_active_session(cid, now=now_dt)
        saved = await session_store.append_message(
            cid,
            session.id,
            role,
            content,
            attachments=attachments,
            now=now_dt,
        )
        return MessageRecord(
            id=saved.id,
            character_id=saved.character_id,
            role=saved.role,
            content=saved.content,
            attachments=saved.attachments,
            created_at=saved.created_at,
        )

    async def get_recent_messages(
        self,
        character_id: str,
        limit: int = 20,
    ) -> list[MessageRecord]:
        """取得指定角色最近 `limit` 則訊息（由統一 `chat_messages` 讀取並由舊到新排序）。"""
        cid = _require_character_id(character_id)
        if limit <= 0:
            return []

        async with self._db.connection.execute(
            """
            SELECT id, character_id, role, content, attachments_json, created_at
            FROM chat_messages
            WHERE character_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (cid, limit),
        ) as cursor:
            rows = list(await cursor.fetchall())

        rows.reverse()
        return [self._row_to_message(row) for row in rows]

    async def count_messages(self, character_id: str) -> int:
        """統計指定角色累積的對話訊息總數（讀取統一 `chat_messages` 表）。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            "SELECT COUNT(*) FROM chat_messages WHERE character_id = ?",
            (cid,),
        ) as cursor:
            row = await cursor.fetchone()
            return int(row[0]) if row is not None else 0

    @staticmethod
    def _row_to_message(row: aiosqlite.Row) -> MessageRecord:
        raw_attachments = json.loads(row["attachments_json"] or "[]")
        attachments = [AttachmentRef.model_validate(item) for item in raw_attachments]
        return MessageRecord(
            id=int(row["id"]),
            character_id=str(row["character_id"]),
            role=row["role"],
            content=str(row["content"]),
            attachments=attachments,
            created_at=str(row["created_at"]),
        )

    # =========================================================================
    # 2. core_memory：角色核心記憶（含遺忘曲線預留欄位）
    # =========================================================================

    async def add_core_memory(
        self,
        character_id: str,
        content: str,
        category: str = "general",
        salience: float = 1.0,
    ) -> CoreMemoryItem:
        """新增一筆指定角色的核心記憶。"""
        cid = _require_character_id(character_id)
        cleaned_content = content.strip()
        if not cleaned_content:
            raise ValueError("核心記憶內容不可為空白")

        now = _utc_now_iso()
        cursor = await self._db.connection.execute(
            """
            INSERT INTO core_memory (
                character_id, category, content, salience, hits, last_recalled_at,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 0, NULL, ?, ?)
            """,
            (cid, category.strip() or "general", cleaned_content, float(salience), now, now),
        )
        await self._db.connection.commit()

        row_id = cursor.lastrowid
        assert row_id is not None
        return CoreMemoryItem(
            id=int(row_id),
            character_id=cid,
            category=category.strip() or "general",
            content=cleaned_content,
            salience=float(salience),
            hits=0,
            last_recalled_at=None,
            created_at=now,
            updated_at=now,
        )

    async def list_core_memories(
        self,
        character_id: str,
        limit: int | None = None,
    ) -> list[CoreMemoryItem]:
        """列出指定角色的核心記憶（依 salience 由高至低排序）。"""
        cid = _require_character_id(character_id)
        sql = """
            SELECT id, character_id, category, content, salience, hits,
                   last_recalled_at, created_at, updated_at
            FROM core_memory
            WHERE character_id = ?
            ORDER BY salience DESC, id DESC
        """
        params: list[object] = [cid]
        if limit is not None:
            if limit <= 0:
                return []
            sql += " LIMIT ?"
            params.append(limit)

        async with self._db.connection.execute(sql, params) as cursor:
            rows = await cursor.fetchall()

        return [self._row_to_core_memory(row) for row in rows]

    async def record_core_memory_recall(
        self,
        character_id: str,
        memory_ids: Sequence[int],
    ) -> int:
        """記錄核心記憶被召回命中（hits + 1 並更新 last_recalled_at），嚴格限定於該角色。"""
        cid = _require_character_id(character_id)
        ids = [int(mid) for mid in memory_ids]
        if not ids:
            return 0

        now = _utc_now_iso()
        placeholders = ",".join("?" for _ in ids)
        cursor = await self._db.connection.execute(
            f"""
            UPDATE core_memory
            SET hits = hits + 1,
                last_recalled_at = ?,
                updated_at = ?
            WHERE character_id = ? AND id IN ({placeholders})
            """,
            [now, now, cid, *ids],
        )
        await self._db.connection.commit()
        return int(cursor.rowcount)

    async def delete_core_memory(self, character_id: str, memory_id: int) -> bool:
        """刪除指定角色擁有的特定核心記憶；若不屬於該角色則不會影響任何資料。"""
        cid = _require_character_id(character_id)
        cursor = await self._db.connection.execute(
            "DELETE FROM core_memory WHERE character_id = ? AND id = ?",
            (cid, int(memory_id)),
        )
        await self._db.connection.commit()
        return cursor.rowcount > 0

    @staticmethod
    def _row_to_core_memory(row: aiosqlite.Row) -> CoreMemoryItem:
        return CoreMemoryItem(
            id=int(row["id"]),
            character_id=str(row["character_id"]),
            category=str(row["category"]),
            content=str(row["content"]),
            salience=float(row["salience"]),
            hits=int(row["hits"]),
            last_recalled_at=row["last_recalled_at"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    # =========================================================================
    # 3. diaries：角色日記摘要（含遺忘曲線預留欄位）
    # =========================================================================

    async def add_diary(
        self,
        character_id: str,
        diary_date: str,
        summary: str,
        mood: str = "",
        salience: float = 1.0,
    ) -> DiaryItem:
        """新增一筆指定角色的日記摘要。"""
        cid = _require_character_id(character_id)
        cleaned_summary = summary.strip()
        if not cleaned_summary:
            raise ValueError("日記摘要不可為空白")

        now = _utc_now_iso()
        cursor = await self._db.connection.execute(
            """
            INSERT INTO diaries (
                character_id, diary_date, summary, mood, salience, hits,
                last_recalled_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, 0, NULL, ?)
            """,
            (cid, diary_date.strip(), cleaned_summary, mood.strip(), float(salience), now),
        )
        await self._db.connection.commit()

        row_id = cursor.lastrowid
        assert row_id is not None
        return DiaryItem(
            id=int(row_id),
            character_id=cid,
            diary_date=diary_date.strip(),
            summary=cleaned_summary,
            mood=mood.strip(),
            salience=float(salience),
            hits=0,
            last_recalled_at=None,
            created_at=now,
        )

    async def list_diaries(
        self,
        character_id: str,
        limit: int = 10,
    ) -> list[DiaryItem]:
        """列出指定角色最近的日記摘要（依日期由新到舊）。"""
        cid = _require_character_id(character_id)
        if limit <= 0:
            return []

        async with self._db.connection.execute(
            """
            SELECT id, character_id, diary_date, summary, mood, salience,
                   hits, last_recalled_at, created_at
            FROM diaries
            WHERE character_id = ?
            ORDER BY diary_date DESC, id DESC
            LIMIT ?
            """,
            (cid, limit),
        ) as cursor:
            rows = await cursor.fetchall()

        return [self._row_to_diary(row) for row in rows]

    async def record_diary_recall(
        self,
        character_id: str,
        diary_ids: Sequence[int],
    ) -> int:
        """記錄日記被回顧命中（hits + 1 並更新 last_recalled_at），嚴格限定於該角色。"""
        cid = _require_character_id(character_id)
        ids = [int(did) for did in diary_ids]
        if not ids:
            return 0

        now = _utc_now_iso()
        placeholders = ",".join("?" for _ in ids)
        cursor = await self._db.connection.execute(
            f"""
            UPDATE diaries
            SET hits = hits + 1,
                last_recalled_at = ?
            WHERE character_id = ? AND id IN ({placeholders})
            """,
            [now, cid, *ids],
        )
        await self._db.connection.commit()
        return int(cursor.rowcount)

    @staticmethod
    def _row_to_diary(row: aiosqlite.Row) -> DiaryItem:
        return DiaryItem(
            id=int(row["id"]),
            character_id=str(row["character_id"]),
            diary_date=str(row["diary_date"]),
            summary=str(row["summary"]),
            mood=str(row["mood"]),
            salience=float(row["salience"]),
            hits=int(row["hits"]),
            last_recalled_at=row["last_recalled_at"],
            created_at=str(row["created_at"]),
        )

    # =========================================================================
    # 4. lorebook：角色專屬設定書（關鍵字觸發）
    # =========================================================================

    async def add_lorebook_entry(
        self,
        character_id: str,
        title: str,
        content: str,
        keywords: Sequence[str],
        priority: int = 0,
        enabled: bool = True,
    ) -> LorebookItem:
        """新增一筆指定角色的設定書條目。"""
        cid = _require_character_id(character_id)
        cleaned_title = title.strip()
        cleaned_content = content.strip()
        cleaned_keywords = [kw.strip() for kw in keywords if kw.strip()]
        if not cleaned_title or not cleaned_content:
            raise ValueError("Lorebook 的標題與內容皆不可為空白")

        now = _utc_now_iso()
        keywords_json = json.dumps(cleaned_keywords, ensure_ascii=False)
        cursor = await self._db.connection.execute(
            """
            INSERT INTO lorebook (
                character_id, keywords_json, title, content, priority, enabled,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid,
                keywords_json,
                cleaned_title,
                cleaned_content,
                int(priority),
                1 if enabled else 0,
                now,
                now,
            ),
        )
        await self._db.connection.commit()

        row_id = cursor.lastrowid
        assert row_id is not None
        return LorebookItem(
            id=int(row_id),
            character_id=cid,
            keywords=cleaned_keywords,
            title=cleaned_title,
            content=cleaned_content,
            priority=int(priority),
            enabled=enabled,
            created_at=now,
            updated_at=now,
        )

    async def list_lorebook_entries(
        self,
        character_id: str,
        enabled_only: bool = True,
    ) -> list[LorebookItem]:
        """列出指定角色的設定書條目（依 priority 由高至低）。"""
        cid = _require_character_id(character_id)
        if enabled_only:
            sql = """
                SELECT id, character_id, keywords_json, title, content, priority,
                       enabled, created_at, updated_at
                FROM lorebook
                WHERE character_id = ? AND enabled = 1
                ORDER BY priority DESC, id ASC
            """
        else:
            sql = """
                SELECT id, character_id, keywords_json, title, content, priority,
                       enabled, created_at, updated_at
                FROM lorebook
                WHERE character_id = ?
                ORDER BY priority DESC, id ASC
            """

        async with self._db.connection.execute(sql, (cid,)) as cursor:
            rows = await cursor.fetchall()

        return [self._row_to_lorebook(row) for row in rows]

    async def find_matching_lorebook(
        self,
        character_id: str,
        query_text: str,
        limit: int = 5,
    ) -> list[LorebookItem]:
        """依輸入文字比對關鍵字，回傳該角色已啟用且命中的設定書條目。"""
        cid = _require_character_id(character_id)
        normalized_query = query_text.strip().lower()
        if not normalized_query or limit <= 0:
            return []

        entries = await self.list_lorebook_entries(cid, enabled_only=True)
        matched: list[LorebookItem] = []
        for entry in entries:
            if any(kw.lower() in normalized_query for kw in entry.keywords):
                matched.append(entry)
                if len(matched) >= limit:
                    break
        return matched

    @staticmethod
    def _row_to_lorebook(row: aiosqlite.Row) -> LorebookItem:
        keywords = [str(item) for item in json.loads(row["keywords_json"] or "[]")]
        return LorebookItem(
            id=int(row["id"]),
            character_id=str(row["character_id"]),
            keywords=keywords,
            title=str(row["title"]),
            content=str(row["content"]),
            priority=int(row["priority"]),
            enabled=bool(row["enabled"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
