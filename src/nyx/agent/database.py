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
    # 1. 項目聊天室主表（1 項目 ↔ 1 技術協調聊天室）
    """
    CREATE TABLE IF NOT EXISTS agent_projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open'
            CHECK(status IN ('open', 'archived')),
        cwd TEXT NOT NULL,
        source_character_id TEXT,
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
        engine TEXT CHECK(engine IS NULL OR engine IN ('pi', 'agy', 'ops_bridge')),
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
        engine TEXT NOT NULL CHECK(engine IN ('pi', 'agy', 'ops_bridge')),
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
        await self._migrate_agent_projects_status_check(conn)
        await self._migrate_agent_engine_checks(conn)
        await self._migrate_drop_legacy_herdr_columns(conn)

        self._conn = conn

    @staticmethod
    async def _migrate_agent_projects_status_check(conn: aiosqlite.Connection) -> None:
        """冪等遷移舊版 agent_projects 狀態為二元 open / archived：
        - active / waiting_approval / failed -> open
        - completed / archived -> archived（絕不把已完成項目復活為 open）
        """
        async with conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'agent_projects'"
        ) as cur:
            row = await cur.fetchone()
        if row is None or not row["sql"]:
            return
        ddl = str(row["sql"])
        if "'active'" not in ddl and "'completed'" not in ddl and "'waiting_approval'" not in ddl and "'open'" in ddl:
            return

        await conn.execute("PRAGMA foreign_keys = OFF;")
        try:
            await conn.execute("BEGIN;")
            await conn.execute(
                """
                CREATE TABLE agent_projects__new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open'
                        CHECK(status IN ('open', 'archived')),
                    cwd TEXT NOT NULL,
                    source_character_id TEXT,
                    tech_summary TEXT NOT NULL DEFAULT '',
                    brief_for_chat TEXT NOT NULL DEFAULT '',
                    summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
                    last_active_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                INSERT INTO agent_projects__new (
                    id, title, status, cwd, source_character_id,
                    tech_summary, brief_for_chat, summarized_up_to_id,
                    last_active_at, created_at, updated_at
                )
                SELECT
                    id,
                    title,
                    CASE
                        WHEN status IN ('completed', 'archived') THEN 'archived'
                        ELSE 'open'
                    END,
                    cwd, source_character_id,
                    tech_summary, brief_for_chat, summarized_up_to_id,
                    last_active_at, created_at, updated_at
                FROM agent_projects
                """
            )
            await conn.execute("DROP TABLE agent_projects;")
            await conn.execute("ALTER TABLE agent_projects__new RENAME TO agent_projects;")
            await conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_agent_projects_status_active
                    ON agent_projects (status, last_active_at DESC, id DESC)
                """
            )
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.execute("PRAGMA foreign_keys = ON;")

    @staticmethod
    async def _migrate_agent_engine_checks(conn: aiosqlite.Connection) -> None:
        """冪等遷移舊版 agent_messages 與 agent_jobs 之 engine CHECK 約束（收斂為 pi / agy / ops_bridge）。"""
        async with conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name IN ('agent_messages', 'agent_jobs')"
        ) as cur:
            rows = {str(r["name"]): str(r["sql"] or "") for r in await cur.fetchall()}

        need_msgs = "agent_messages" in rows and (
            "'ops_bridge'" not in rows["agent_messages"] or "'codex'" in rows["agent_messages"]
        )
        need_jobs = "agent_jobs" in rows and (
            "'ops_bridge'" not in rows["agent_jobs"] or "'codex'" in rows["agent_jobs"]
        )
        if not need_msgs and not need_jobs:
            return

        await conn.execute("PRAGMA foreign_keys = OFF;")
        try:
            await conn.execute("BEGIN;")
            if need_msgs:
                await conn.execute(
                    """
                    CREATE TABLE agent_messages__new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        project_id INTEGER NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('user', 'orchestrator', 'worker', 'system')),
                        engine TEXT CHECK(engine IS NULL OR engine IN ('pi', 'agy', 'ops_bridge')),
                        content TEXT NOT NULL,
                        meta_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (project_id) REFERENCES agent_projects(id) ON DELETE CASCADE
                    )
                    """
                )
                await conn.execute(
                    """
                    INSERT INTO agent_messages__new (id, project_id, role, engine, content, meta_json, created_at)
                    SELECT
                        id,
                        project_id,
                        role,
                        CASE
                            WHEN engine IS NULL THEN NULL
                            WHEN engine IN ('pi', 'agy', 'ops_bridge') THEN engine
                            ELSE 'pi'
                        END,
                        content, meta_json, created_at
                    FROM agent_messages
                    """
                )
                await conn.execute("DROP TABLE agent_messages;")
                await conn.execute("ALTER TABLE agent_messages__new RENAME TO agent_messages;")
                await conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_agent_messages_project_id ON agent_messages (project_id, id ASC)"
                )

            if need_jobs:
                await conn.execute(
                    """
                    CREATE TABLE agent_jobs__new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        project_id INTEGER NOT NULL,
                        engine TEXT NOT NULL CHECK(engine IN ('pi', 'agy', 'ops_bridge')),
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
                    """
                )
                await conn.execute(
                    """
                    INSERT INTO agent_jobs__new (
                        id, project_id, engine, pane_id, prompt_text, status,
                        risk_reason, approval_payload_json, approval_decision, approval_note,
                        approved_at, result_summary, error_message, started_at, finished_at, created_at
                    )
                    SELECT
                        id,
                        project_id,
                        CASE
                            WHEN engine IN ('pi', 'agy', 'ops_bridge') THEN engine
                            ELSE 'pi'
                        END,
                        pane_id, prompt_text, status,
                        risk_reason, approval_payload_json, approval_decision, approval_note,
                        approved_at, result_summary, error_message, started_at, finished_at, created_at
                    FROM agent_jobs
                    """
                )
                await conn.execute("DROP TABLE agent_jobs;")
                await conn.execute("ALTER TABLE agent_jobs__new RENAME TO agent_jobs;")
                await conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_agent_jobs_project_status ON agent_jobs (project_id, status, id DESC)"
                )
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.execute("PRAGMA foreign_keys = ON;")

    @staticmethod
    async def _migrate_drop_legacy_herdr_columns(conn: aiosqlite.Connection) -> None:
        """冪等遷移：安全移除 agent_projects 舊版 Herdr 欄位（herdr_workspace_id / active_panes_json），完整保留既有資料。"""
        async with conn.execute("PRAGMA table_info(agent_projects)") as cur:
            col_names = {str(r["name"]) for r in await cur.fetchall()}
        legacy_cols = {"herdr_workspace_id", "active_panes_json"}
        if not (col_names & legacy_cols) and not any(c.startswith("herdr_") for c in col_names):
            return

        await conn.execute("PRAGMA foreign_keys = OFF;")
        try:
            await conn.execute("BEGIN;")
            await conn.execute(
                """
                CREATE TABLE agent_projects__clean (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open'
                        CHECK(status IN ('open', 'archived')),
                    cwd TEXT NOT NULL,
                    source_character_id TEXT,
                    tech_summary TEXT NOT NULL DEFAULT '',
                    brief_for_chat TEXT NOT NULL DEFAULT '',
                    summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
                    last_active_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                INSERT INTO agent_projects__clean (
                    id, title, status, cwd, source_character_id,
                    tech_summary, brief_for_chat, summarized_up_to_id,
                    last_active_at, created_at, updated_at
                )
                SELECT
                    id,
                    title,
                    CASE
                        WHEN status IN ('completed', 'archived') THEN 'archived'
                        ELSE 'open'
                    END,
                    cwd, source_character_id,
                    tech_summary, brief_for_chat, summarized_up_to_id,
                    last_active_at, created_at, updated_at
                FROM agent_projects
                """
            )
            await conn.execute("DROP TABLE agent_projects;")
            await conn.execute("ALTER TABLE agent_projects__clean RENAME TO agent_projects;")
            await conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_agent_projects_status_active
                    ON agent_projects (status, last_active_at DESC, id DESC)
                """
            )
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.execute("PRAGMA foreign_keys = ON;")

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
