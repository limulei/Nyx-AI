"""獨立 LLM 維運與 Token 計量 SQLite 資料庫（`data/llm_ops.db`）。

比照 `data/agent.db` 與角色記憶庫 `data/nyx.db` 徹底物理分檔，
啟用 WAL 模式、`foreign_keys=ON` 與 `busy_timeout=5000`。
資料庫內嚴禁保存任何明文 API Key，僅保存環境變數引用名稱（`api_key_ref`）。
"""

from __future__ import annotations

from pathlib import Path

import aiosqlite

LLM_OPS_SCHEMA_SQL: str = """
-- 1. 模型設定檔（Profiles）
CREATE TABLE IF NOT EXISTS llm_profiles (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    provider_type TEXT NOT NULL
        CHECK (provider_type IN ('gemini', 'openai_compat')),
    model_id TEXT NOT NULL,
    base_url TEXT DEFAULT NULL,
    api_key_ref TEXT NOT NULL,
    thinking_budget INTEGER DEFAULT NULL,
    thinking_level TEXT NOT NULL DEFAULT 'default'
        CHECK (thinking_level IN ('default', 'off', 'low', 'medium', 'high')),
    service_tier TEXT NOT NULL DEFAULT 'standard'
        CHECK (service_tier IN ('standard', 'flex')),
    input_price_per_1m REAL NOT NULL DEFAULT 0.0,
    cached_price_per_1m REAL NOT NULL DEFAULT 0.0,
    output_price_per_1m REAL NOT NULL DEFAULT 0.0,
    thinking_price_per_1m REAL NOT NULL DEFAULT 0.0,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 2. 功能槽位路由（Task-based Routing，含槽位層級思考程度控制，預設關閉 off）
CREATE TABLE IF NOT EXISTS llm_routing (
    slot TEXT PRIMARY KEY
        CHECK (slot IN ('main_chat', 'background', 'web_search', 'agent', 'translation')),
    profile_id TEXT NOT NULL REFERENCES llm_profiles(id),
    fallback_profile_id TEXT DEFAULT NULL REFERENCES llm_profiles(id),
    thinking_level TEXT NOT NULL DEFAULT 'off'
        CHECK (thinking_level IN ('off', 'low', 'medium', 'high', 'default')),
    updated_at TEXT NOT NULL
);

-- 3. 全站 API Token 消耗流水帳
CREATE TABLE IF NOT EXISTS llm_usage_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    slot TEXT NOT NULL,
    feature TEXT NOT NULL,
    character_id TEXT DEFAULT NULL,
    profile_id TEXT NOT NULL,
    provider_type TEXT NOT NULL,
    model_id TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    thinking_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ok'
        CHECK (status IN ('ok', 'error')),
    error_code TEXT DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_usage_created_at ON llm_usage_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_usage_feature_created ON llm_usage_logs(feature, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_usage_model_created ON llm_usage_logs(model_id, created_at DESC);

-- 4. 執行期動態開關設定（外部迷因熱度榜、長期掛機模式等，免重啟即時生效）
CREATE TABLE IF NOT EXISTS runtime_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 5. 通用 Live2D 模型與動作熱切換綁定設定（依角色持久化）
CREATE TABLE IF NOT EXISTS live2d_bindings (
    character_id TEXT PRIMARY KEY,
    model_id TEXT NOT NULL,
    expression_map_json TEXT NOT NULL DEFAULT '{}',
    motion_map_json TEXT NOT NULL DEFAULT '{}',
    framing_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
"""


class LLMOpsDatabase:
    """管理 `data/llm_ops.db` 連線生命週期與 Schema 初始化。"""

    def __init__(self, db_path: Path) -> None:
        self._db_path: Path = Path(db_path).resolve()
        self._conn: aiosqlite.Connection | None = None

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("LLMOpsDatabase 尚未連線，請先呼叫 await connect()")
        return self._conn

    async def connect(self) -> aiosqlite.Connection:
        """開啟 SQLite 連線並初始化 WAL、外鍵與所有資料表。"""
        if self._conn is not None:
            return self._conn

        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self._db_path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL;")
        await conn.execute("PRAGMA foreign_keys=ON;")
        await conn.execute("PRAGMA busy_timeout=5000;")
        await conn.executescript(LLM_OPS_SCHEMA_SQL)
        await self._migrate_profiles_columns(conn)
        await conn.commit()
        self._conn = conn
        return conn

    @staticmethod
    async def _migrate_profiles_columns(conn: aiosqlite.Connection) -> None:
        """對既有 `llm_ops.db` 執行冪等欄位遷移（補齊 `llm_profiles` 與 `llm_routing` 新欄位）。"""
        cursor = await conn.execute("PRAGMA table_info(llm_profiles)")
        rows = await cursor.fetchall()
        existing_cols = {str(row["name"]) for row in rows}
        if "thinking_level" not in existing_cols:
            await conn.execute(
                "ALTER TABLE llm_profiles ADD COLUMN thinking_level TEXT NOT NULL DEFAULT 'default'"
            )
        if "thinking_price_per_1m" not in existing_cols:
            await conn.execute(
                "ALTER TABLE llm_profiles ADD COLUMN thinking_price_per_1m REAL NOT NULL DEFAULT 0.0"
            )
        if "service_tier" not in existing_cols:
            await conn.execute(
                "ALTER TABLE llm_profiles ADD COLUMN service_tier TEXT NOT NULL DEFAULT 'standard'"
            )

        route_cursor = await conn.execute("PRAGMA table_info(llm_routing)")
        route_rows = await route_cursor.fetchall()
        route_cols = {str(row["name"]) for row in route_rows}
        if "thinking_level" not in route_cols:
            await conn.execute(
                "ALTER TABLE llm_routing ADD COLUMN thinking_level TEXT NOT NULL DEFAULT 'off'"
            )

    async def close(self) -> None:
        """安全關閉 SQLite 連線。"""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
