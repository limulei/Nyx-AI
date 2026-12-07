"""SQLite 非同步資料庫連線管理與 Schema 初始化。

採用 `aiosqlite` 並強制啟用 WAL 模式，兼顧輕量 NAS 環境下的低資源占用與讀寫併發穩定性。
所有資料表皆設計 `character_id` 欄位與索引，從底層落實多角色記憶隔離。
"""

from __future__ import annotations

from pathlib import Path
from types import TracebackType

import aiosqlite

# 初始化資料表與索引的 DDL 陳述句清單（統一使用 chat_sessions / chat_messages，不再建立舊版重複 messages 表）
SCHEMA_STATEMENTS: tuple[str, ...] = (
    # 1. 核心記憶表（支援軟失效生命週期、權重衰減、演變鏈結與空白分隔 keywords）
    """
    CREATE TABLE IF NOT EXISTS core_memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'general',
        content TEXT NOT NULL,
        keywords TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'archived', 'superseded', 'retired')),
        weight REAL NOT NULL DEFAULT 1.0,
        last_mentioned_at TEXT,
        superseded_by INTEGER,
        valid_until TEXT,
        salience REAL NOT NULL DEFAULT 1.0,
        hits INTEGER NOT NULL DEFAULT 0,
        last_recalled_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_core_memory_char_salience
        ON core_memory (character_id, salience DESC, id DESC)
    """,
    # 3. 角色日記表（每日單角色唯一，含 content 與空白分隔 keywords）
    """
    CREATE TABLE IF NOT EXISTS diaries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id TEXT NOT NULL,
        diary_date TEXT NOT NULL,
        summary TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL DEFAULT '',
        keywords TEXT NOT NULL DEFAULT '',
        mood TEXT NOT NULL DEFAULT '',
        salience REAL NOT NULL DEFAULT 1.0,
        hits INTEGER NOT NULL DEFAULT 0,
        last_recalled_at TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_diaries_char_date
        ON diaries (character_id, diary_date)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_diaries_char_date
        ON diaries (character_id, diary_date DESC, id DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_diaries_char_salience
        ON diaries (character_id, salience DESC)
    """,
    # 3.5 長期記憶萃取游標表（獨立追蹤各角色已萃取至哪一則 chat_messages.id）
    """
    CREATE TABLE IF NOT EXISTS memory_cursors (
        character_id TEXT PRIMARY KEY,
        last_extracted_msg_id INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
    )
    """,
    # 4. 角色專屬設定書表（Lorebook）
    """
    CREATE TABLE IF NOT EXISTS lorebook (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id TEXT NOT NULL,
        keywords_json TEXT NOT NULL DEFAULT '[]',
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        priority INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_lorebook_char_enabled
        ON lorebook (character_id, enabled, priority DESC, id ASC)
    """,
    # 5. 單一聊天視窗短期 Session 表（追蹤滾動摘要與游標）
    """
    CREATE TABLE IF NOT EXISTS chat_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id TEXT NOT NULL,
        summary TEXT NOT NULL DEFAULT '',
        summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
        last_active_at TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_chat_sessions_char_active
        ON chat_sessions (character_id, last_active_at DESC, id DESC)
    """,
    # 6. 單一視窗逐字對話表（保持純淨；attachments_json 僅存路徑與類型；is_ephemeral 標記瞬時工具查詢輪）
    """
    CREATE TABLE IF NOT EXISTS chat_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id INTEGER NOT NULL,
        character_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
        content TEXT NOT NULL,
        attachments_json TEXT,
        created_at TEXT NOT NULL,
        is_ephemeral INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_chat_messages_char_session_id
        ON chat_messages (character_id, session_id, id ASC)
    """,
    # 6.5 L4 自我認知層表（角色對自身心態與互動默契的精簡體悟，單角色上限 20 條）
    """
    CREATE TABLE IF NOT EXISTS self_notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_reinforced_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_self_notes_char_reinforced
        ON self_notes (character_id, last_reinforced_at DESC, id DESC)
    """,
    # 7. 外部迷因與熱點雷達書架表（系統全域共享、無 character_id，與角色記憶 100% 物理隔離）
    """
    CREATE TABLE IF NOT EXISTS trend_topics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL DEFAULT 'tw_meme' CHECK(category IN ('tw_meme', 'acg', 'ai_tech', 'general')),
        title TEXT NOT NULL,
        summary TEXT NOT NULL,
        meme_usage TEXT NOT NULL DEFAULT '',
        keywords TEXT NOT NULL DEFAULT '',
        heat_score REAL NOT NULL DEFAULT 1.0,
        mention_count INTEGER NOT NULL DEFAULT 1,
        sources_json TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'expired')),
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        surfaced_at TEXT,
        user_engaged INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_trend_topics_status_heat
        ON trend_topics (status, heat_score DESC, last_seen_at DESC, id DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_trend_topics_category_status_heat
        ON trend_topics (category, status, heat_score DESC, id DESC)
    """,
    # 8. 外部新知筆記表（上網查證與網頁重點留存，與角色記憶物理隔離、透過 FTS5 按需查詢）
    """
    CREATE TABLE IF NOT EXISTS knowledge_notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT NOT NULL,
        summary TEXT NOT NULL,
        keywords TEXT NOT NULL DEFAULT '',
        source_url TEXT NOT NULL DEFAULT '',
        source_type TEXT NOT NULL DEFAULT 'web_search',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_knowledge_notes_updated
        ON knowledge_notes (updated_at DESC, id DESC)
    """,
)

# 須於欄位遷移完成後才建立的索引與 FTS5 虛擬表／觸發器（確保對舊版 .db 升級 100% 冪等）
POST_MIGRATION_STATEMENTS: tuple[str, ...] = (
    """
    CREATE INDEX IF NOT EXISTS idx_core_memory_char_status_weight
        ON core_memory (character_id, status, weight DESC, last_mentioned_at DESC, id ASC)
    """,
    # SQLite FTS5 (trigram) 跨歷史全文檢索索引（外部內容表不重複存全文，不索引 attachments_json 防膨脹）
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS diaries_fts USING fts5(
        content,
        keywords,
        content='diaries',
        content_rowid='id',
        tokenize='trigram'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_diaries_fts_ai AFTER INSERT ON diaries BEGIN
        INSERT INTO diaries_fts(rowid, content, keywords)
        VALUES (new.id, COALESCE(NULLIF(new.content, ''), new.summary), new.keywords);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_diaries_fts_ad AFTER DELETE ON diaries BEGIN
        INSERT INTO diaries_fts(diaries_fts, rowid, content, keywords)
        VALUES ('delete', old.id, COALESCE(NULLIF(old.content, ''), old.summary), old.keywords);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_diaries_fts_au AFTER UPDATE ON diaries BEGIN
        INSERT INTO diaries_fts(diaries_fts, rowid, content, keywords)
        VALUES ('delete', old.id, COALESCE(NULLIF(old.content, ''), old.summary), old.keywords);
        INSERT INTO diaries_fts(rowid, content, keywords)
        VALUES (new.id, COALESCE(NULLIF(new.content, ''), new.summary), new.keywords);
    END
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS chat_messages_fts USING fts5(
        content,
        content='chat_messages',
        content_rowid='id',
        tokenize='trigram'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_chat_messages_fts_ai AFTER INSERT ON chat_messages BEGIN
        INSERT INTO chat_messages_fts(rowid, content) VALUES (new.id, new.content);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_chat_messages_fts_ad AFTER DELETE ON chat_messages BEGIN
        INSERT INTO chat_messages_fts(chat_messages_fts, rowid, content)
        VALUES ('delete', old.id, old.content);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_chat_messages_fts_au AFTER UPDATE ON chat_messages BEGIN
        INSERT INTO chat_messages_fts(chat_messages_fts, rowid, content)
        VALUES ('delete', old.id, old.content);
        INSERT INTO chat_messages_fts(rowid, content) VALUES (new.id, new.content);
    END
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS core_memory_fts USING fts5(
        content,
        keywords,
        content='core_memory',
        content_rowid='id',
        tokenize='trigram'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_core_memory_fts_ai AFTER INSERT ON core_memory BEGIN
        INSERT INTO core_memory_fts(rowid, content, keywords)
        VALUES (new.id, new.content, new.keywords);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_core_memory_fts_ad AFTER DELETE ON core_memory BEGIN
        INSERT INTO core_memory_fts(core_memory_fts, rowid, content, keywords)
        VALUES ('delete', old.id, old.content, old.keywords);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_core_memory_fts_au AFTER UPDATE ON core_memory BEGIN
        INSERT INTO core_memory_fts(core_memory_fts, rowid, content, keywords)
        VALUES ('delete', old.id, old.content, old.keywords);
        INSERT INTO core_memory_fts(rowid, content, keywords)
        VALUES (new.id, new.content, new.keywords);
    END
    """,
    # 外部熱點書架 FTS5 索引（與角色記憶 FTS5 完全分離）
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS trend_topics_fts USING fts5(
        title,
        summary,
        meme_usage,
        keywords,
        content='trend_topics',
        content_rowid='id',
        tokenize='trigram'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_trend_topics_fts_ai AFTER INSERT ON trend_topics BEGIN
        INSERT INTO trend_topics_fts(rowid, title, summary, meme_usage, keywords)
        VALUES (new.id, new.title, new.summary, new.meme_usage, new.keywords);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_trend_topics_fts_ad AFTER DELETE ON trend_topics BEGIN
        INSERT INTO trend_topics_fts(trend_topics_fts, rowid, title, summary, meme_usage, keywords)
        VALUES ('delete', old.id, old.title, old.summary, old.meme_usage, old.keywords);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_trend_topics_fts_au AFTER UPDATE ON trend_topics BEGIN
        INSERT INTO trend_topics_fts(trend_topics_fts, rowid, title, summary, meme_usage, keywords)
        VALUES ('delete', old.id, old.title, old.summary, old.meme_usage, old.keywords);
        INSERT INTO trend_topics_fts(rowid, title, summary, meme_usage, keywords)
        VALUES (new.id, new.title, new.summary, new.meme_usage, new.keywords);
    END
    """,
    # 外部新知筆記 FTS5 索引
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_notes_fts USING fts5(
        topic,
        summary,
        keywords,
        content='knowledge_notes',
        content_rowid='id',
        tokenize='trigram'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_knowledge_notes_fts_ai AFTER INSERT ON knowledge_notes BEGIN
        INSERT INTO knowledge_notes_fts(rowid, topic, summary, keywords)
        VALUES (new.id, new.topic, new.summary, new.keywords);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_knowledge_notes_fts_ad AFTER DELETE ON knowledge_notes BEGIN
        INSERT INTO knowledge_notes_fts(knowledge_notes_fts, rowid, topic, summary, keywords)
        VALUES ('delete', old.id, old.topic, old.summary, old.keywords);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_knowledge_notes_fts_au AFTER UPDATE ON knowledge_notes BEGIN
        INSERT INTO knowledge_notes_fts(knowledge_notes_fts, rowid, topic, summary, keywords)
        VALUES ('delete', old.id, old.topic, old.summary, old.keywords);
        INSERT INTO knowledge_notes_fts(rowid, topic, summary, keywords)
        VALUES (new.id, new.topic, new.summary, new.keywords);
    END
    """,
)


class Database:
    """管理單一 SQLite 資料庫檔案的非同步連線與結構初始化。"""

    def __init__(self, db_path: Path) -> None:
        self._db_path: Path = db_path
        self._conn: aiosqlite.Connection | None = None

    @property
    def db_path(self) -> Path:
        """取得資料庫檔案路徑。"""
        return self._db_path

    @property
    def connection(self) -> aiosqlite.Connection:
        """取得目前作用中的 `aiosqlite.Connection`，未連線時拋出錯誤。"""
        if self._conn is None:
            raise RuntimeError("資料庫尚未連線，請先呼叫 await db.connect() 或使用 async with")
        return self._conn

    async def connect(self) -> None:
        """建立 SQLite 連線、啟用 WAL 與外鍵保護，並初始化資料表結構。"""
        if self._conn is not None:
            return

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self._db_path)
        conn.row_factory = aiosqlite.Row

        # 啟用 WAL 模式與實用防鎖死參數，適合低配 NAS 長期運行
        await conn.execute("PRAGMA journal_mode = WAL;")
        await conn.execute("PRAGMA foreign_keys = ON;")
        await conn.execute("PRAGMA busy_timeout = 5000;")
        await conn.execute("PRAGMA synchronous = NORMAL;")

        for statement in SCHEMA_STATEMENTS:
            await conn.execute(statement)
        await self._ensure_column_migrations(conn)
        await self._migrate_legacy_messages_table(conn)
        for statement in POST_MIGRATION_STATEMENTS:
            await conn.execute(statement)
        await self._ensure_fts_backfill(conn)
        await conn.commit()

        self._conn = conn

    @staticmethod
    async def _migrate_legacy_messages_table(conn: aiosqlite.Connection) -> None:
        """將早期遺留的平鋪 `messages` 表去重搬遷至 `chat_sessions`/`chat_messages` 後移除舊表。"""
        async with conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'messages';"
        ) as cur:
            if await cur.fetchone() is None:
                return

        async with conn.execute(
            """
            SELECT character_id, role, content, attachments_json, created_at
            FROM messages
            ORDER BY id ASC
            """
        ) as cur:
            legacy_rows = await cur.fetchall()

        if legacy_rows:
            # 依 character_id 分組，僅搬遷尚未存在於 chat_messages 的唯一訊息（避免先前雙寫造成重複）
            by_char: dict[str, list[aiosqlite.Row]] = {}
            for row in legacy_rows:
                by_char.setdefault(str(row["character_id"]), []).append(row)

            for cid, rows in by_char.items():
                async with conn.execute(
                    "SELECT role, content FROM chat_messages WHERE character_id = ?",
                    (cid,),
                ) as cur:
                    existing_pairs = {(str(r["role"]), str(r["content"])) for r in await cur.fetchall()}

                to_insert = [
                    r for r in rows if (str(r["role"]), str(r["content"])) not in existing_pairs
                ]
                if not to_insert:
                    continue

                first_ts = str(to_insert[0]["created_at"])
                last_ts = str(to_insert[-1]["created_at"])
                sess_cur = await conn.execute(
                    """
                    INSERT INTO chat_sessions (
                        character_id, summary, summarized_up_to_id, last_active_at, created_at
                    )
                    VALUES (?, '', 0, ?, ?)
                    """,
                    (cid, last_ts, first_ts),
                )
                sess_id = sess_cur.lastrowid
                assert sess_id is not None

                for r in to_insert:
                    raw_att = str(r["attachments_json"] or "").strip()
                    normalized_att = None if (not raw_att or raw_att == "[]") else raw_att
                    await conn.execute(
                        """
                        INSERT INTO chat_messages (
                            session_id, character_id, role, content, attachments_json, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            int(sess_id),
                            cid,
                            str(r["role"]),
                            str(r["content"]),
                            normalized_att,
                            str(r["created_at"]),
                        ),
                    )

        await conn.execute("DROP INDEX IF EXISTS idx_messages_char_created;")
        await conn.execute("DROP TABLE IF EXISTS messages;")

    @staticmethod
    async def _ensure_fts_backfill(conn: aiosqlite.Connection) -> None:
        """若既有舊版資料庫升級後已有歷史資料但 FTS5 索引筆數不一致，自動執行一次重建同步。"""
        # 確保舊版 diaries 若只有 summary 欄位也同步補齊至 content，讓外部內容 FTS5 一致
        await conn.execute(
            "UPDATE diaries SET content = summary WHERE content = '' AND summary != '';"
        )
        for base_table, fts_table in (
            ("diaries", "diaries_fts"),
            ("chat_messages", "chat_messages_fts"),
            ("core_memory", "core_memory_fts"),
            ("trend_topics", "trend_topics_fts"),
            ("knowledge_notes", "knowledge_notes_fts"),
        ):
            async with conn.execute(f"SELECT COUNT(*) FROM {base_table};") as cur:
                base_count = int((await cur.fetchone())[0])  # type: ignore[index]
            if base_count == 0:
                continue
            # 檢查 FTS5 索引 docsize 表筆數與主表是否一致，若為 0 或有遷移新列則重建
            async with conn.execute(f"SELECT COUNT(*) FROM {fts_table}_docsize;") as cur:
                indexed_count = int((await cur.fetchone())[0])  # type: ignore[index]
            if indexed_count != base_count:
                await conn.execute(
                    f"INSERT INTO {fts_table}({fts_table}) VALUES ('rebuild');"
                )

    @staticmethod
    async def _ensure_column_migrations(conn: aiosqlite.Connection) -> None:
        """對既有舊版 SQLite 資料庫執行安全且冪等的新欄位補齊（不動 chat_sessions / chat_messages）。"""
        migrations: tuple[tuple[str, str, str], ...] = (
            ("core_memory", "keywords", "TEXT NOT NULL DEFAULT ''"),
            ("core_memory", "status", "TEXT NOT NULL DEFAULT 'active'"),
            ("core_memory", "weight", "REAL NOT NULL DEFAULT 1.0"),
            ("core_memory", "last_mentioned_at", "TEXT"),
            ("core_memory", "superseded_by", "INTEGER"),
            ("core_memory", "valid_until", "TEXT"),
            ("diaries", "content", "TEXT NOT NULL DEFAULT ''"),
            ("diaries", "keywords", "TEXT NOT NULL DEFAULT ''"),
            ("chat_messages", "is_ephemeral", "INTEGER NOT NULL DEFAULT 0"),
        )
        for table, column, column_def in migrations:
            async with conn.execute(f"PRAGMA table_info({table});") as cursor:
                existing_cols = {str(row["name"]) for row in await cursor.fetchall()}
            if column not in existing_cols:
                await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_def};")

        # 舊資料補齊 last_mentioned_at 預設值為 updated_at，確保衰減與排序邏輯一致
        await conn.execute(
            """
            UPDATE core_memory
            SET last_mentioned_at = updated_at
            WHERE last_mentioned_at IS NULL OR last_mentioned_at = '';
            """
        )

    async def close(self) -> None:
        """安全關閉資料庫連線。"""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def get_journal_mode(self) -> str:
        """查詢目前 SQLite 資料庫運作的 journal_mode（正常應為 wal）。"""
        async with self.connection.execute("PRAGMA journal_mode;") as cursor:
            row = await cursor.fetchone()
            return str(row[0]).lower() if row is not None else ""

    async def __aenter__(self) -> Database:
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.close()
