"""雙層長期記憶 SQLite 存取層（`core_memory`、`memory_cursors`、`diaries`）。

設計原則：
- 絕不修改 `chat_sessions` 或 `chat_messages` 表結構，只對 `chat_messages` 進行唯讀查詢。
- 透過 `memory_cursors` 獨立維護每個角色的萃取游標（`last_extracted_msg_id`）。
- 所有查詢、Patch 更新與日記寫入皆嚴格綁定 `character_id`，保證角色之間完全隔離。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import aiosqlite

from nyx.characters.models import CHARACTER_ID_PATTERN
from nyx.memory.database import Database
from nyx.memory.models import (
    AttachmentRef,
    ChatSessionMessage,
    CoreMemoryItem,
    CoreMemoryStatus,
    DiaryItem,
    SelfNoteItem,
)

PatchAction = Literal["ADD", "UPDATE", "DELETE"]

# 記憶生命週期與 L4 自我認知層預設參數
DEFAULT_CORE_MEMORY_ACTIVE_LIMIT: int = 30
DEFAULT_DECAY_STALE_DAYS: int = 7
DEFAULT_DECAY_FACTOR: float = 0.95
DEFAULT_ARCHIVE_WEIGHT_THRESHOLD: float = 0.3
DEFAULT_RECALL_WEIGHT_BOOST: float = 0.5
DEFAULT_REACTIVATE_WEIGHT_THRESHOLD: float = 0.5
DEFAULT_UPDATE_REINFORCE_BOOST: float = 0.3
DEFAULT_SUPERSEDE_NEW_WEIGHT: float = 1.2
MIN_CORE_MEMORY_WEIGHT: float = 0.0
MAX_CORE_MEMORY_WEIGHT: float = 5.0
DEFAULT_SELF_NOTES_MAX_ITEMS: int = 20
DEFAULT_SELF_NOTES_OPENING_LIMIT: int = 5
DEFAULT_SELF_NOTE_MAX_CHARS: int = 50

_NORMALIZE_TEXT_PATTERN = re.compile(r"[\s，。！？!?,.;:：；、~～…—\-「」『』()（）\[\]【】\"']+")


def _normalize_for_compare(text: str) -> str:
    """去除空白與常見標點，供比對兩句記憶或自我體悟是否實質相同。"""
    return _NORMALIZE_TEXT_PATTERN.sub("", text.strip()).lower()


def _is_highly_similar(a: str, b: str, *, threshold: float = 0.65) -> bool:
    """以純 Python 字元雙連詞（bigram）Jaccard 判斷兩句中文體悟是否高度重複（耗時 < 0.1ms）。"""
    na = _normalize_for_compare(a)
    nb = _normalize_for_compare(b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    if len(na) < 2 or len(nb) < 2:
        return na == nb
    grams_a = {na[i : i + 2] for i in range(len(na) - 1)}
    grams_b = {nb[i : i + 2] for i in range(len(nb) - 1)}
    union = grams_a | grams_b
    if not union:
        return False
    return (len(grams_a & grams_b) / len(union)) >= threshold


@dataclass(frozen=True, slots=True)
class CoreMemoryPatchOp:
    """單筆核心記憶 JSON Patch 操作指令（ADD / UPDATE / DELETE）。"""

    action: PatchAction
    id: int | None = None
    content: str = ""
    keywords: tuple[str, ...] = ()


def _ensure_utc_iso(now: datetime | None = None) -> str:
    """轉換為 UTC ISO-8601 字串。"""
    if now is None:
        return datetime.now(UTC).isoformat()
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC).isoformat()
    return now.astimezone(UTC).isoformat()


def _require_character_id(character_id: str) -> str:
    """驗證合法的 character_id，防止異常值或空字串繞過隔離。"""
    cleaned = character_id.strip()
    if not CHARACTER_ID_PATTERN.match(cleaned):
        raise ValueError(f"不合法的 character_id：'{character_id}'")
    return cleaned


def format_keywords_text(keywords: Sequence[str] | str, *, max_items: int = 5) -> str:
    """將關鍵詞序列正規化為以單一空白分隔的字串，方便未來 SQLite LIKE / FTS5 檢索。"""
    if isinstance(keywords, str):
        raw_tokens = re.split(r"[\s,，、]+", keywords.strip())
    else:
        raw_tokens = []
        for item in keywords:
            raw_tokens.extend(re.split(r"[\s,，、]+", str(item).strip()))

    deduped: list[str] = []
    seen: set[str] = set()
    for token in raw_tokens:
        cleaned = token.strip()
        if not cleaned or cleaned.lower() in seen:
            continue
        seen.add(cleaned.lower())
        deduped.append(cleaned)
        if len(deduped) >= max_items:
            break
    return " ".join(deduped)


class LongTermMemoryStore:
    """管理 `core_memory`、`memory_cursors` 與 `diaries` 的角色隔離讀寫操作。"""

    def __init__(self, database: Database) -> None:
        self._db: Database = database

    @property
    def database(self) -> Database:
        """取得底層 Database 實例。"""
        return self._db

    # =========================================================================
    # 1. memory_cursors：各角色獨立的訊息萃取游標
    # =========================================================================

    async def get_cursor(self, character_id: str) -> int:
        """取得指定角色目前記錄的 `last_extracted_msg_id`（若尚無紀錄則回傳 0）。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            "SELECT last_extracted_msg_id FROM memory_cursors WHERE character_id = ?",
            (cid,),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["last_extracted_msg_id"]) if row is not None else 0

    async def advance_cursor(
        self,
        character_id: str,
        new_msg_id: int,
        *,
        now: datetime | None = None,
    ) -> int:
        """單調遞增更新指定角色的 `last_extracted_msg_id`（永不倒退）。"""
        cid = _require_character_id(character_id)
        target_id = int(new_msg_id)
        if target_id < 0:
            raise ValueError("new_msg_id 不可為負數")

        now_iso = _ensure_utc_iso(now)
        await self._db.connection.execute(
            """
            INSERT INTO memory_cursors (character_id, last_extracted_msg_id, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(character_id) DO UPDATE SET
                last_extracted_msg_id = MAX(memory_cursors.last_extracted_msg_id, excluded.last_extracted_msg_id),
                updated_at = excluded.updated_at
            """,
            (cid, target_id, now_iso),
        )
        await self._db.connection.commit()
        return await self.get_cursor(cid)

    # =========================================================================
    # 2. 唯讀查詢 chat_messages（不更動 chat_messages 表結構與欄位）
    # =========================================================================

    async def get_latest_message_id(self, character_id: str) -> int:
        """取得指定角色目前在 `chat_messages` 中的最大訊息 ID（含瞬時輪，供安全推進游標防卡死）。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            """
            SELECT COALESCE(MAX(id), 0)
            FROM chat_messages
            WHERE character_id = ?
            """,
            (cid,),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row is not None else 0

    async def get_unextracted_messages(
        self,
        character_id: str,
    ) -> tuple[int, list[ChatSessionMessage]]:
        """取得指定角色尚未萃取的正常新訊息（`id > last_extracted_msg_id AND is_ephemeral = 0`）。"""
        cid = _require_character_id(character_id)
        cursor_id = await self.get_cursor(cid)

        async with self._db.connection.execute(
            """
            SELECT id, session_id, character_id, role, content, attachments_json, is_ephemeral, created_at
            FROM chat_messages
            WHERE character_id = ? AND id > ? AND is_ephemeral = 0
            ORDER BY id ASC
            """,
            (cid, cursor_id),
        ) as cursor:
            rows = await cursor.fetchall()

        return cursor_id, [self._row_to_chat_message(row) for row in rows]

    async def count_unextracted_messages(self, character_id: str) -> int:
        """統計指定角色目前尚未萃取的正常 `chat_messages` 則數（永久排除 `is_ephemeral = 1`）。"""
        cid = _require_character_id(character_id)
        cursor_id = await self.get_cursor(cid)
        async with self._db.connection.execute(
            """
            SELECT COUNT(*)
            FROM chat_messages
            WHERE character_id = ? AND id > ? AND is_ephemeral = 0
            """,
            (cid, cursor_id),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row is not None else 0

    async def get_messages_in_time_range(
        self,
        character_id: str,
        *,
        start_utc: datetime,
        end_utc: datetime,
    ) -> list[ChatSessionMessage]:
        """取得指定角色在 `[start_utc, end_utc)` 時間區間內的正常對話（永久排除 `is_ephemeral = 1`，供 DreamCycle 使用）。"""
        cid = _require_character_id(character_id)
        start_iso = _ensure_utc_iso(start_utc)
        end_iso = _ensure_utc_iso(end_utc)

        async with self._db.connection.execute(
            """
            SELECT id, session_id, character_id, role, content, attachments_json, is_ephemeral, created_at
            FROM chat_messages
            WHERE character_id = ? AND is_ephemeral = 0 AND created_at >= ? AND created_at < ?
            ORDER BY id ASC
            """,
            (cid, start_iso, end_iso),
        ) as cursor:
            rows = await cursor.fetchall()

        return [self._row_to_chat_message(row) for row in rows]

    # =========================================================================
    # 3. core_memory：核心記憶列表、軟失效演變（Supersede / Retire）、衰減與強化
    # =========================================================================

    async def list_core_memories(
        self,
        character_id: str,
        *,
        statuses: Sequence[CoreMemoryStatus] = ("active",),
        limit: int | None = DEFAULT_CORE_MEMORY_ACTIVE_LIMIT,
    ) -> list[CoreMemoryItem]:
        """列出指定角色的核心記憶（預設僅讀取 `status='active'`，按權重與最後提及時間排序）。"""
        cid = _require_character_id(character_id)
        if not statuses:
            return []

        placeholders = ", ".join("?" for _ in statuses)
        params: list[object] = [cid, *statuses]
        limit_sql = ""
        if limit is not None:
            if limit <= 0:
                return []
            limit_sql = "LIMIT ?"
            params.append(int(limit))

        async with self._db.connection.execute(
            f"""
            SELECT id, character_id, category, content, keywords,
                   status, weight, last_mentioned_at, superseded_by, valid_until,
                   salience, hits, last_recalled_at, created_at, updated_at
            FROM core_memory
            WHERE character_id = ? AND status IN ({placeholders})
            ORDER BY weight DESC, COALESCE(last_mentioned_at, updated_at) DESC, id ASC
            {limit_sql}
            """,
            params,
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_core_memory(row) for row in rows]

    async def list_all_core_memories(self, character_id: str) -> list[CoreMemoryItem]:
        """列出指定角色的所有狀態核心記憶（含 archived / superseded / retired，依 id 升冪供除錯檢視）。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            """
            SELECT id, character_id, category, content, keywords,
                   status, weight, last_mentioned_at, superseded_by, valid_until,
                   salience, hits, last_recalled_at, created_at, updated_at
            FROM core_memory
            WHERE character_id = ?
            ORDER BY id ASC
            """,
            (cid,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_core_memory(row) for row in rows]

    async def get_core_memory_status_counts(self, character_id: str) -> dict[str, int]:
        """統計指定角色各生命週期狀態（active / archived / superseded / retired）的核心記憶筆數。"""
        cid = _require_character_id(character_id)
        counts: dict[str, int] = {
            "active": 0,
            "archived": 0,
            "superseded": 0,
            "retired": 0,
        }
        async with self._db.connection.execute(
            """
            SELECT status, COUNT(*) AS cnt
            FROM core_memory
            WHERE character_id = ?
            GROUP BY status
            """,
            (cid,),
        ) as cursor:
            for row in await cursor.fetchall():
                key = str(row["status"])
                if key in counts:
                    counts[key] = int(row["cnt"])
        return counts

    async def get_core_memory(
        self,
        character_id: str,
        memory_id: int,
    ) -> CoreMemoryItem | None:
        """依 `character_id` 與 `memory_id` 讀取單筆核心記憶（嚴格隔離，跨角色回傳 None）。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            """
            SELECT id, character_id, category, content, keywords,
                   status, weight, last_mentioned_at, superseded_by, valid_until,
                   salience, hits, last_recalled_at, created_at, updated_at
            FROM core_memory
            WHERE character_id = ? AND id = ?
            """,
            (cid, int(memory_id)),
        ) as cursor:
            row = await cursor.fetchone()
        return self._row_to_core_memory(row) if row is not None else None

    async def create_core_memory(
        self,
        character_id: str,
        content: str,
        *,
        keywords: Sequence[str] | str = (),
        category: str = "general",
        now: datetime | None = None,
    ) -> CoreMemoryItem:
        """手動新增單筆 `status='active'` 的核心記憶（嚴格綁定 `character_id`）。"""
        cid = _require_character_id(character_id)
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("核心記憶內容不可為空白")

        kw_text = format_keywords_text(keywords, max_items=5)
        now_iso = _ensure_utc_iso(now)
        conn = self._db.connection
        cursor = await conn.execute(
            """
            INSERT INTO core_memory (
                character_id, category, content, keywords,
                status, weight, last_mentioned_at, superseded_by, valid_until,
                salience, hits, last_recalled_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'active', 1.0, ?, NULL, NULL, 1.0, 0, NULL, ?, ?)
            """,
            (cid, category.strip() or "general", cleaned, kw_text, now_iso, now_iso, now_iso),
        )
        await conn.commit()
        row_id = cursor.lastrowid
        assert row_id is not None
        created = await self.get_core_memory(cid, int(row_id))
        assert created is not None
        return created

    async def update_core_memory_manual(
        self,
        character_id: str,
        memory_id: int,
        *,
        content: str | None = None,
        keywords: Sequence[str] | str | None = None,
        now: datetime | None = None,
    ) -> CoreMemoryItem | None:
        """手動原地編輯指定核心記憶的 `content` 或 `keywords`（嚴格鎖定 `character_id`）。"""
        cid = _require_character_id(character_id)
        existing = await self.get_core_memory(cid, memory_id)
        if existing is None:
            return None

        new_content = existing.content
        if content is not None:
            cleaned = content.strip()
            if not cleaned:
                raise ValueError("核心記憶內容不可為空白")
            new_content = cleaned

        new_keywords = existing.keywords
        if keywords is not None:
            new_keywords = format_keywords_text(keywords, max_items=5)

        now_iso = _ensure_utc_iso(now)
        conn = self._db.connection
        await conn.execute(
            """
            UPDATE core_memory
            SET content = ?,
                keywords = ?,
                updated_at = ?
            WHERE id = ? AND character_id = ?
            """,
            (new_content, new_keywords, now_iso, int(memory_id), cid),
        )
        await conn.commit()
        return await self.get_core_memory(cid, memory_id)

    async def retire_core_memory(
        self,
        character_id: str,
        memory_id: int,
        *,
        now: datetime | None = None,
    ) -> CoreMemoryItem | None:
        """手動軟刪除單筆核心記憶（標記 `status='retired'` 並保留紀錄，絕不硬刪除）。"""
        cid = _require_character_id(character_id)
        existing = await self.get_core_memory(cid, memory_id)
        if existing is None:
            return None

        now_iso = _ensure_utc_iso(now)
        conn = self._db.connection
        await conn.execute(
            """
            UPDATE core_memory
            SET status = 'retired',
                valid_until = ?,
                updated_at = ?
            WHERE id = ? AND character_id = ?
            """,
            (now_iso, now_iso, int(memory_id), cid),
        )
        await conn.commit()
        return await self.get_core_memory(cid, memory_id)

    async def restore_core_memory(
        self,
        character_id: str,
        memory_id: int,
        *,
        now: datetime | None = None,
    ) -> CoreMemoryItem | None:
        """將 `retired` / `superseded` / `archived` 狀態的核心記憶一鍵復原為 `active`。"""
        cid = _require_character_id(character_id)
        existing = await self.get_core_memory(cid, memory_id)
        if existing is None:
            return None

        now_iso = _ensure_utc_iso(now)
        restored_weight = round(max(1.0, float(existing.weight)), 4)
        conn = self._db.connection
        await conn.execute(
            """
            UPDATE core_memory
            SET status = 'active',
                weight = ?,
                superseded_by = NULL,
                valid_until = NULL,
                last_mentioned_at = ?,
                updated_at = ?
            WHERE id = ? AND character_id = ?
            """,
            (restored_weight, now_iso, now_iso, int(memory_id), cid),
        )
        await conn.commit()
        return await self.get_core_memory(cid, memory_id)

    async def apply_core_memory_ops(
        self,
        character_id: str,
        ops: Sequence[CoreMemoryPatchOp],
        *,
        advance_cursor_to: int | None = None,
        now: datetime | None = None,
    ) -> int:
        """在單一交易中為指定角色套用 ADD / UPDATE（Supersede/強化）/ DELETE（Retire 軟失效）。

        規則：
        - `ADD`：新增 `status='active'`、`weight=1.0`、`last_mentioned_at=now`。
        - `UPDATE`：
          - 若新舊內容實質相同（重複確認），僅刷新 `last_mentioned_at=now` 並強化 `weight = min(5.0, weight + 0.3)`。
          - 若內容實質變更，新增新紀錄（`status='active'`、`weight=min(5.0, max(1.2, old_weight))`），
            並將舊紀錄標記為 `status='superseded'`、`superseded_by=new_id`、`valid_until=now`。
        - `DELETE`：禁止硬刪除，改為標記 `status='retired'`、`valid_until=now`。
        - 所有更新皆嚴格鎖定 `WHERE id = ? AND character_id = ?`，防止跨角色竄改。
        """
        cid = _require_character_id(character_id)
        now_iso = _ensure_utc_iso(now)
        applied_count = 0
        conn = self._db.connection

        for op in ops:
            if op.action == "ADD":
                cleaned = op.content.strip()
                if not cleaned:
                    continue
                kw_text = format_keywords_text(op.keywords, max_items=4)
                await conn.execute(
                    """
                    INSERT INTO core_memory (
                        character_id, category, content, keywords,
                        status, weight, last_mentioned_at, superseded_by, valid_until,
                        salience, hits, last_recalled_at, created_at, updated_at
                    )
                    VALUES (?, 'general', ?, ?, 'active', 1.0, ?, NULL, NULL, 1.0, 0, NULL, ?, ?)
                    """,
                    (cid, cleaned, kw_text, now_iso, now_iso, now_iso),
                )
                applied_count += 1

            elif op.action == "UPDATE":
                cleaned = op.content.strip()
                if op.id is None or not cleaned:
                    continue
                async with conn.execute(
                    """
                    SELECT id, category, content, keywords, weight, status
                    FROM core_memory
                    WHERE id = ? AND character_id = ? AND status = 'active'
                    """,
                    (int(op.id), cid),
                ) as cursor:
                    existing = await cursor.fetchone()
                if existing is None:
                    continue

                old_content = str(existing["content"])
                old_keywords = str(existing["keywords"] or "")
                old_category = str(existing["category"] or "general")
                old_weight = float(existing["weight"])
                kw_text = format_keywords_text(op.keywords, max_items=4)

                # 若僅為重複確認相同事實（忽略標點空白後內容一致），僅刷新時間並強化權重
                if _normalize_for_compare(cleaned) == _normalize_for_compare(old_content):
                    boosted_weight = round(
                        min(MAX_CORE_MEMORY_WEIGHT, old_weight + DEFAULT_UPDATE_REINFORCE_BOOST),
                        4,
                    )
                    await conn.execute(
                        """
                        UPDATE core_memory
                        SET keywords = CASE WHEN ? != '' THEN ? ELSE keywords END,
                            weight = ?,
                            last_mentioned_at = ?,
                            updated_at = ?
                        WHERE id = ? AND character_id = ?
                        """,
                        (kw_text, kw_text, boosted_weight, now_iso, now_iso, int(op.id), cid),
                    )
                    applied_count += 1
                else:
                    # 內容實質變更 -> 採 Supersede 演變：保留舊紀錄並新增新紀錄建立時間軸鏈結
                    new_weight = round(
                        min(MAX_CORE_MEMORY_WEIGHT, max(DEFAULT_SUPERSEDE_NEW_WEIGHT, old_weight)),
                        4,
                    )
                    effective_kw = kw_text or old_keywords
                    insert_cur = await conn.execute(
                        """
                        INSERT INTO core_memory (
                            character_id, category, content, keywords,
                            status, weight, last_mentioned_at, superseded_by, valid_until,
                            salience, hits, last_recalled_at, created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, 'active', ?, ?, NULL, NULL, 1.0, 0, NULL, ?, ?)
                        """,
                        (
                            cid,
                            old_category,
                            cleaned,
                            effective_kw,
                            new_weight,
                            now_iso,
                            now_iso,
                            now_iso,
                        ),
                    )
                    new_id = insert_cur.lastrowid
                    assert new_id is not None
                    await conn.execute(
                        """
                        UPDATE core_memory
                        SET status = 'superseded',
                            superseded_by = ?,
                            valid_until = ?,
                            updated_at = ?
                        WHERE id = ? AND character_id = ?
                        """,
                        (int(new_id), now_iso, now_iso, int(op.id), cid),
                    )
                    applied_count += 1

            elif op.action == "DELETE":
                if op.id is None:
                    continue
                # 軟失效（Retire）：禁止硬刪除 SQL DELETE，保留歷史稽核與狀態欄位
                cursor = await conn.execute(
                    """
                    UPDATE core_memory
                    SET status = 'retired',
                        valid_until = ?,
                        updated_at = ?
                    WHERE id = ? AND character_id = ? AND status != 'retired'
                    """,
                    (now_iso, now_iso, int(op.id), cid),
                )
                if cursor.rowcount > 0:
                    applied_count += 1

        if advance_cursor_to is not None:
            await conn.execute(
                """
                INSERT INTO memory_cursors (character_id, last_extracted_msg_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(character_id) DO UPDATE SET
                    last_extracted_msg_id = MAX(memory_cursors.last_extracted_msg_id, excluded.last_extracted_msg_id),
                    updated_at = excluded.updated_at
                """,
                (cid, int(advance_cursor_to), now_iso),
            )

        await conn.commit()
        return applied_count

    async def decay_core_memories(
        self,
        character_id: str,
        *,
        now: datetime | None = None,
        stale_days: int = DEFAULT_DECAY_STALE_DAYS,
        decay_factor: float = DEFAULT_DECAY_FACTOR,
        archive_threshold: float = DEFAULT_ARCHIVE_WEIGHT_THRESHOLD,
    ) -> dict[str, int]:
        """純 SQL 零成本時間衰減：針對超過 `stale_days` 天未提及的 active 記憶衰減權重，低於門檻自動歸檔。"""
        cid = _require_character_id(character_id)
        current_dt = now if now is not None else datetime.now(UTC)
        if current_dt.tzinfo is None:
            current_dt = current_dt.replace(tzinfo=UTC)
        else:
            current_dt = current_dt.astimezone(UTC)

        now_iso = current_dt.isoformat()
        cutoff_iso = (current_dt - timedelta(days=stale_days)).isoformat()
        conn = self._db.connection

        # 先計算將跨過歸檔門檻的筆數，供回報可觀測指標
        async with conn.execute(
            """
            SELECT COUNT(*) FROM core_memory
            WHERE character_id = ?
              AND status = 'active'
              AND COALESCE(last_mentioned_at, updated_at) < ?
              AND (weight * ?) < ?
            """,
            (cid, cutoff_iso, float(decay_factor), float(archive_threshold)),
        ) as cur:
            will_archive = int((await cur.fetchone())[0])  # type: ignore[index]

        cursor = await conn.execute(
            """
            UPDATE core_memory
            SET weight = ROUND(MAX(?, weight * ?), 4),
                status = CASE WHEN (weight * ?) < ? THEN 'archived' ELSE status END,
                updated_at = ?
            WHERE character_id = ?
              AND status = 'active'
              AND COALESCE(last_mentioned_at, updated_at) < ?
            """,
            (
                MIN_CORE_MEMORY_WEIGHT,
                float(decay_factor),
                float(decay_factor),
                float(archive_threshold),
                now_iso,
                cid,
                cutoff_iso,
            ),
        )
        await conn.commit()
        return {
            "decayed": int(cursor.rowcount or 0),
            "archived": will_archive,
        }

    async def shift_active_core_memories_last_mentioned(
        self,
        delta: timedelta,
        *,
        now: datetime | None = None,
    ) -> int:
        """解除長期掛機補償：將全站所有 `status='active'` 核心記憶的 `last_mentioned_at` 往後平移 `delta`。

        寫回格式與 `decay_core_memories()` 嚴格對齊（UTC ISO-8601 `+00:00`），
        並以 `now`（UTC）為上限避免產生未來時間戳。
        """
        if delta.total_seconds() <= 0:
            return 0

        now_utc = now if now is not None else datetime.now(UTC)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=UTC)
        else:
            now_utc = now_utc.astimezone(UTC)

        conn = self._db.connection
        async with conn.execute(
            """
            SELECT id, last_mentioned_at, updated_at
            FROM core_memory
            WHERE status = 'active'
            """
        ) as cursor:
            rows = await cursor.fetchall()

        updates: list[tuple[str, int]] = []
        for row in rows:
            raw_ts = row["last_mentioned_at"] or row["updated_at"]
            if not raw_ts:
                continue
            try:
                parsed = datetime.fromisoformat(str(raw_ts))
            except ValueError:
                continue
            base_utc = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
            shifted = min(base_utc + delta, now_utc)
            updates.append((shifted.isoformat(), int(row["id"])))

        if not updates:
            return 0

        await conn.executemany(
            "UPDATE core_memory SET last_mentioned_at = ? WHERE id = ?",
            updates,
        )
        await conn.commit()
        return len(updates)

    async def reinforce_recalled_core_memories(
        self,
        character_id: str,
        memory_ids: Sequence[int],
        *,
        now: datetime | None = None,
        weight_boost: float = DEFAULT_RECALL_WEIGHT_BOOST,
        reactivate_threshold: float = DEFAULT_REACTIVATE_WEIGHT_THRESHOLD,
    ) -> dict[str, int]:
        """FTS5 召回強化：針對被喚醒的 archived 核心記憶提升權重並於達標時自動重新轉回 active。

        - `archived`：刷新 `last_mentioned_at=now`、`weight=min(5.0, weight + weight_boost)`、
          `hits += 1`；若回升至 `>= reactivate_threshold` 自動恢復為 `'active'`。
        - `superseded`：僅記錄 `hits += 1` 與 `last_recalled_at=now`，絕不恢復為 `'active'`。
        - `retired`：完全忽略。
        """
        cid = _require_character_id(character_id)
        unique_ids = list(dict.fromkeys(int(mid) for mid in memory_ids))
        if not unique_ids:
            return {"reinforced": 0, "reactivated": 0}

        now_iso = _ensure_utc_iso(now)
        conn = self._db.connection
        reinforced = 0
        reactivated = 0

        for mid in unique_ids:
            async with conn.execute(
                """
                SELECT status, weight
                FROM core_memory
                WHERE character_id = ? AND id = ?
                """,
                (cid, mid),
            ) as cur:
                row = await cur.fetchone()
            if row is None:
                continue

            status = str(row["status"])
            if status == "archived":
                new_weight = round(
                    min(MAX_CORE_MEMORY_WEIGHT, float(row["weight"]) + float(weight_boost)),
                    4,
                )
                new_status = "active" if new_weight >= float(reactivate_threshold) else "archived"
                await conn.execute(
                    """
                    UPDATE core_memory
                    SET weight = ?,
                        status = ?,
                        last_mentioned_at = ?,
                        last_recalled_at = ?,
                        hits = hits + 1,
                        updated_at = ?
                    WHERE character_id = ? AND id = ?
                    """,
                    (new_weight, new_status, now_iso, now_iso, now_iso, cid, mid),
                )
                reinforced += 1
                if new_status == "active":
                    reactivated += 1
            elif status == "superseded":
                await conn.execute(
                    """
                    UPDATE core_memory
                    SET last_recalled_at = ?,
                        hits = hits + 1
                    WHERE character_id = ? AND id = ?
                    """,
                    (now_iso, cid, mid),
                )

        await conn.commit()
        return {"reinforced": reinforced, "reactivated": reactivated}

    # =========================================================================
    # 3.5 self_notes：L4 自我認知層（單角色上限 20 條，重複僅刷新強化時間）
    # =========================================================================

    async def list_self_notes(
        self,
        character_id: str,
        *,
        limit: int | None = None,
    ) -> list[SelfNoteItem]:
        """列出指定角色的 L4 自我認知體悟（依最後強化時間由新到舊排序）。"""
        cid = _require_character_id(character_id)
        params: list[object] = [cid]
        limit_sql = ""
        if limit is not None:
            if limit <= 0:
                return []
            limit_sql = "LIMIT ?"
            params.append(int(limit))

        async with self._db.connection.execute(
            f"""
            SELECT id, character_id, content, created_at, last_reinforced_at
            FROM self_notes
            WHERE character_id = ?
            ORDER BY last_reinforced_at DESC, id DESC
            {limit_sql}
            """,
            params,
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_self_note(row) for row in rows]

    async def add_or_reinforce_self_note(
        self,
        character_id: str,
        content: str,
        *,
        now: datetime | None = None,
        max_items: int = DEFAULT_SELF_NOTES_MAX_ITEMS,
        max_chars: int = DEFAULT_SELF_NOTE_MAX_CHARS,
    ) -> SelfNoteItem | None:
        """寫入或強化單一角色的 L4 自我體悟；若高度重複僅刷新時間，超過上限自動淘汰最舊未強化條目。"""
        cid = _require_character_id(character_id)
        cleaned = " ".join(content.strip().split())
        if not cleaned:
            return None
        if len(cleaned) > max_chars:
            cleaned = cleaned[:max_chars].rstrip("，、；： ")

        now_iso = _ensure_utc_iso(now)
        conn = self._db.connection

        # 檢查既有條目是否高度重複；若重複僅刷新 last_reinforced_at（防洗版）
        existing_notes = await self.list_self_notes(cid)
        for note in existing_notes:
            if _is_highly_similar(note.content, cleaned):
                await conn.execute(
                    """
                    UPDATE self_notes
                    SET last_reinforced_at = ?
                    WHERE id = ? AND character_id = ?
                    """,
                    (now_iso, note.id, cid),
                )
                await conn.commit()
                return SelfNoteItem(
                    id=note.id,
                    character_id=cid,
                    content=note.content,
                    created_at=note.created_at,
                    last_reinforced_at=now_iso,
                )

        cursor = await conn.execute(
            """
            INSERT INTO self_notes (character_id, content, created_at, last_reinforced_at)
            VALUES (?, ?, ?, ?)
            """,
            (cid, cleaned, now_iso, now_iso),
        )
        new_id = cursor.lastrowid
        assert new_id is not None

        # 超過單角色上限（預設 20 條）時，自動淘汰最舊未強化的條目
        if max_items > 0:
            await conn.execute(
                """
                DELETE FROM self_notes
                WHERE character_id = ?
                  AND id NOT IN (
                      SELECT id FROM self_notes
                      WHERE character_id = ?
                      ORDER BY last_reinforced_at DESC, id DESC
                      LIMIT ?
                  )
                """,
                (cid, cid, int(max_items)),
            )

        await conn.commit()
        return SelfNoteItem(
            id=int(new_id),
            character_id=cid,
            content=cleaned,
            created_at=now_iso,
            last_reinforced_at=now_iso,
        )

    # =========================================================================
    # 4. diaries：DreamCycle 每日角色日記（受 UNIQUE(character_id, diary_date) 保護）
    # =========================================================================

    async def has_diary(self, character_id: str, diary_date: str) -> bool:
        """檢查指定角色在特定日期（YYYY-MM-DD）是否已存在日記。"""
        cid = _require_character_id(character_id)
        async with self._db.connection.execute(
            "SELECT 1 FROM diaries WHERE character_id = ? AND diary_date = ? LIMIT 1",
            (cid, diary_date.strip()),
        ) as cursor:
            row = await cursor.fetchone()
        return row is not None

    async def save_diary(
        self,
        character_id: str,
        *,
        diary_date: str,
        content: str,
        keywords: Sequence[str] | str = (),
        now: datetime | None = None,
    ) -> DiaryItem:
        """寫入單一角色的每日日記（同角色同日期重複寫入將觸發 SQLite UNIQUE 約束）。"""
        cid = _require_character_id(character_id)
        cleaned_date = diary_date.strip()
        cleaned_content = content.strip()
        if not cleaned_date or not cleaned_content:
            raise ValueError("日記日期與內文皆不可為空白")

        kw_text = format_keywords_text(keywords, max_items=5)
        now_iso = _ensure_utc_iso(now)

        cursor = await self._db.connection.execute(
            """
            INSERT INTO diaries (
                character_id, diary_date, summary, content, keywords, mood,
                salience, hits, last_recalled_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, '', 1.0, 0, NULL, ?)
            """,
            (cid, cleaned_date, cleaned_content, cleaned_content, kw_text, now_iso),
        )
        await self._db.connection.commit()

        row_id = cursor.lastrowid
        assert row_id is not None
        return DiaryItem(
            id=int(row_id),
            character_id=cid,
            diary_date=cleaned_date,
            summary=cleaned_content,
            content=cleaned_content,
            keywords=kw_text,
            mood="",
            salience=1.0,
            hits=0,
            last_recalled_at=None,
            created_at=now_iso,
        )

    async def get_recent_diaries_chronological(
        self,
        character_id: str,
        *,
        days: int = 3,
    ) -> list[DiaryItem]:
        """撈出指定角色最近 `days` 天的日記，並按日期由舊到新（ASC）排序回傳。"""
        cid = _require_character_id(character_id)
        if days <= 0:
            return []

        async with self._db.connection.execute(
            """
            SELECT id, character_id, diary_date, summary, content, keywords, mood,
                   salience, hits, last_recalled_at, created_at
            FROM diaries
            WHERE character_id = ?
            ORDER BY diary_date DESC, id DESC
            LIMIT ?
            """,
            (cid, int(days)),
        ) as cursor:
            rows = list(await cursor.fetchall())

        rows.reverse()
        return [self._row_to_diary(row) for row in rows]

    @staticmethod
    def _row_to_chat_message(row: aiosqlite.Row) -> ChatSessionMessage:
        raw_json = row["attachments_json"]
        attachments = (
            [AttachmentRef.model_validate(item) for item in json.loads(raw_json)]
            if raw_json
            else []
        )
        return ChatSessionMessage(
            id=int(row["id"]),
            session_id=int(row["session_id"]),
            character_id=str(row["character_id"]),
            role=row["role"],
            content=str(row["content"]),
            attachments=attachments,
            is_ephemeral=bool(row["is_ephemeral"]) if "is_ephemeral" in set(row.keys()) else False,
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _row_to_core_memory(row: aiosqlite.Row) -> CoreMemoryItem:
        keys = set(row.keys())
        return CoreMemoryItem(
            id=int(row["id"]),
            character_id=str(row["character_id"]),
            category=str(row["category"]),
            content=str(row["content"]),
            keywords=str(row["keywords"] or ""),
            status=row["status"] if "status" in keys else "active",
            weight=float(row["weight"]) if "weight" in keys else 1.0,
            last_mentioned_at=row["last_mentioned_at"] if "last_mentioned_at" in keys else row["updated_at"],
            superseded_by=int(row["superseded_by"]) if ("superseded_by" in keys and row["superseded_by"] is not None) else None,
            valid_until=row["valid_until"] if "valid_until" in keys else None,
            salience=float(row["salience"]),
            hits=int(row["hits"]),
            last_recalled_at=row["last_recalled_at"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_self_note(row: aiosqlite.Row) -> SelfNoteItem:
        return SelfNoteItem(
            id=int(row["id"]),
            character_id=str(row["character_id"]),
            content=str(row["content"]),
            created_at=str(row["created_at"]),
            last_reinforced_at=str(row["last_reinforced_at"]),
        )

    @staticmethod
    def _row_to_diary(row: aiosqlite.Row) -> DiaryItem:
        return DiaryItem(
            id=int(row["id"]),
            character_id=str(row["character_id"]),
            diary_date=str(row["diary_date"]),
            summary=str(row["summary"] or ""),
            content=str(row["content"] or ""),
            keywords=str(row["keywords"] or ""),
            mood=str(row["mood"] or ""),
            salience=float(row["salience"]),
            hits=int(row["hits"]),
            last_recalled_at=row["last_recalled_at"],
            created_at=str(row["created_at"]),
        )
