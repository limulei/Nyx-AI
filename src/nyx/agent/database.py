"""AgentHost 獨立 SQLite 資料庫連線管理（`data/agent.db`）。

嚴格遵守 `docs/AGENT_HOST_SPEC.md` 第二節隔離規約：
- 與日常角色記憶 `data/nyx.db` 徹底物理分檔，絕不接入 DreamCycle、PostTurnExtractor、
  RollingSummaryManager 或角色 FTS5 檢索管線。
- 強制啟用 `WAL`、`foreign_keys = ON` 與 `busy_timeout = 5000`。
- 完整建立 4 張核心表：`agent_projects`、`agent_messages`、`agent_jobs`、`agent_notes` 與索引。
"""

from __future__ import annotations

from pathlib import Path
from types import TracebackType

import aiosqlite

# 規格書第 2.2 節完整 DDL（4 張表 + 4 組索引）
AGENT_SCHEMA_STATEMENTS: tuple[str, ...] = (
    # 1. 項目聊天室主表（1 項目 ↔ 1 聊天室 ↔ 1 可回收 Herdr Workspace）
    """
    CREATE TABLE IF NOT EXISTS agent_projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active'
            CHECK(status IN ('active', 'waiting_approval', 'completed', 'failed', 'archived')),
        cwd TEXT NOT NULL,
        source_character_id TEXT,
        herdr_workspace_id TEXT,
        active_panes_json TEXT NOT NULL DEFAULT '{}',
        tech_summary TEXT NOT NULL DEFAULT '',
        brief_for_chat TEXT NOT NULL DEFAULT '',
        summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
        last_active_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_projects_status_active
        ON agent_projects (status, last_active_at DESC, id DESC)
    """,
    # 2. 項目聊天室對話與系統事件紀錄（歷史項目持續對話之真相來源）
    """
    CREATE TABLE IF NOT EXISTS agent_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('user', 'orchestrator', 'worker', 'system')),
        engine TEXT CHECK(engine IS NULL OR engine IN ('codex', 'pi', 'agy', 'herdr_cmd')),
        content TEXT NOT NULL,
        meta_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        FOREIGN KEY (project_id) REFERENCES agent_projects(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_messages_project_id
        ON agent_messages (project_id, id ASC)
    """,
    # 3. 單次派工與審批稽核表（對接 WS job_update / approval_request）
    """
    CREATE TABLE IF NOT EXISTS agent_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL,
        engine TEXT NOT NULL CHECK(engine IN ('codex', 'pi', 'agy', 'herdr_cmd')),
        pane_id TEXT,
        prompt_text TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued'
            CHECK(status IN ('queued', 'running', 'blocked', 'awaiting_approval', 'done', 'failed', 'cancelled')),
        risk_reason TEXT NOT NULL DEFAULT '',
        approval_payload_json TEXT NOT NULL DEFAULT '{}',
        approval_decision TEXT CHECK(approval_decision IS NULL OR approval_decision IN ('approved', 'rejected', 'manual_input')),
        approval_note TEXT NOT NULL DEFAULT '',
        approved_at TEXT,
        result_summary TEXT NOT NULL DEFAULT '',
        error_message TEXT NOT NULL DEFAULT '',
        started_at TEXT,
        finished_at TEXT,
        created_at TEXT NOT NULL,
        FOREIGN KEY (project_id) REFERENCES agent_projects(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_jobs_project_status
        ON agent_jobs (project_id, status, id DESC)
    """,
    # 4. 跨項目輕量技術備忘（僅手動或經使用者確認才寫入，不自動亂萃取）
    """
    CREATE TABLE IF NOT EXISTS agent_notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scope TEXT NOT NULL DEFAULT 'global',
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_agent_notes_scope_enabled
        ON agent_notes (scope, enabled, id DESC)
    """,
)


class AgentDatabase:
    """管理獨立 `data/agent.db` 的非同步 SQLite 連線與 Schema 初始化。"""

    def __init__(self, db_path: Path | str = Path("data/agent.db")) -> None:
        self._db_path: Path = Path(db_path)
        self._conn: aiosqlite.Connection | None = None

    @property
    def db_path(self) -> Path:
        """取得 `agent.db` 檔案路徑。"""
        return self._db_path

    @property
    def is_connected(self) -> bool:
        """回傳目前是否已建立資料庫連線。"""
        return self._conn is not None

    @property
    def connection(self) -> aiosqlite.Connection:
        """取得目前作用中的 `aiosqlite.Connection`，未連線時拋出錯誤。"""
        if self._conn is None:
            raise RuntimeError(
                "AgentDatabase 尚未連線，請先呼叫 await agent_db.connect() 或使用 async with"
            )
        return self._conn

    async def connect(self) -> None:
        """建立 SQLite 連線、設定 WAL／外鍵／逾時保護並初始化 4 張資料表。"""
        if self._conn is not None:
            return

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self._db_path)
        conn.row_factory = aiosqlite.Row

        await conn.execute("PRAGMA journal_mode = WAL;")
        await conn.execute("PRAGMA foreign_keys = ON;")
        await conn.execute("PRAGMA busy_timeout = 5000;")
        await conn.execute("PRAGMA synchronous = NORMAL;")

        for statement in AGENT_SCHEMA_STATEMENTS:
            await conn.execute(statement)
        await conn.commit()

        self._conn = conn

    async def close(self) -> None:
        """安全關閉 `agent.db` 連線。"""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def get_journal_mode(self) -> str:
        """查詢目前資料庫的 journal_mode（正常應為 `wal`）。"""
        async with self.connection.execute("PRAGMA journal_mode;") as cursor:
            row = await cursor.fetchone()
            return str(row[0]).lower() if row is not None else ""

    async def get_foreign_keys_enabled(self) -> bool:
        """查詢目前資料庫是否已啟用 `foreign_keys` 約束。"""
        async with self.connection.execute("PRAGMA foreign_keys;") as cursor:
            row = await cursor.fetchone()
            return bool(row[0]) if row is not None else False

    async def list_tables(self) -> list[str]:
        """列出 `agent.db` 內所有使用者資料表名稱（供隔離驗證測試用）。"""
        async with self.connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
            ORDER BY name ASC
            """
        ) as cursor:
            rows = await cursor.fetchall()
            return [str(row["name"]) for row in rows]

    async def __aenter__(self) -> AgentDatabase:
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.close()
