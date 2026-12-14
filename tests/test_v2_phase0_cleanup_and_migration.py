"""v2 Phase 0 大掃除、4 份 SSOT 規範檔與 agent.db 狀態／引擎遷移驗證測試。"""

from __future__ import annotations

from pathlib import Path

import aiosqlite
import pytest

from nyx.agent.database import AgentDatabase
from nyx.agent.engines import list_worker_engine_specs
from nyx.agent.store import AgentStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_phase0_ssot_agents_and_skills_files_exist() -> None:
    """驗證 1 份常駐 AGENTS.md 與 3 份按需 SKILL.md 單一來源完整落地。"""
    expected_files = (
        PROJECT_ROOT / "AGENTS.md",
        PROJECT_ROOT / ".agents" / "skills" / "nas-diagnostics" / "SKILL.md",
        PROJECT_ROOT / ".agents" / "skills" / "docker-update-review" / "SKILL.md",
        PROJECT_ROOT / ".agents" / "skills" / "mcp-tool-dev" / "SKILL.md",
    )
    for path in expected_files:
        assert path.is_file(), f"缺少必要規範檔：{path}"
        text = path.read_text(encoding="utf-8")
        assert len(text.strip()) > 200

    agents_text = (PROJECT_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "OPS_PROTECTED_CONTAINERS" in agents_text
    assert "summary_3lines" in agents_text
    assert ".agents/skills/nas-diagnostics/SKILL.md" in agents_text
    assert ".agents/skills/docker-update-review/SKILL.md" in agents_text
    assert ".agents/skills/mcp-tool-dev/SKILL.md" in agents_text


def test_phase0_legacy_components_removed() -> None:
    """驗證舊版 tinyproxy、Herdr 抓屏橋接、Codex、dev-sandbox 與獨立 host-health timer 已移除。"""
    removed_paths = (
        PROJECT_ROOT / "deploy" / "sandbox" / "tinyproxy.conf",
        PROJECT_ROOT / "deploy" / "sandbox" / "filter.whitelist",
        PROJECT_ROOT / "deploy" / "sandbox" / "Dockerfile.sandbox",
        PROJECT_ROOT / "src" / "nyx" / "sandbox" / "orchestrator.py",
        PROJECT_ROOT / "src" / "nyx" / "agent" / "bridge_base.py",
        PROJECT_ROOT / "src" / "nyx" / "agent" / "bridge_client.py",
        PROJECT_ROOT / "deploy" / "nas" / "herdr_bridge.py",
        PROJECT_ROOT / "deploy" / "nas" / "nyx-herdr-bridge.service",
        PROJECT_ROOT / "deploy" / "nas" / "nyx-host-health.service",
        PROJECT_ROOT / "deploy" / "nas" / "nyx-host-health.timer",
        PROJECT_ROOT / "deploy" / "nas" / "README_BRIDGE.md",
    )
    for path in removed_paths:
        assert not path.exists(), f"舊版冗餘檔案尚未刪除：{path}"

    engine_ids = [spec.id for spec in list_worker_engine_specs()]
    assert engine_ids == ["pi", "agy"]

    compose = (PROJECT_ROOT / "deploy" / "sandbox" / "docker-compose.sandbox.yml").read_text(encoding="utf-8")
    assert "tinyproxy" not in compose
    assert "nyx-dev-sandbox" not in compose


@pytest.mark.asyncio
async def test_phase0_agent_db_idempotent_status_and_engine_migration(tmp_path: Path) -> None:
    """驗證舊版 agent.db 遷移規則：
    - active / waiting_approval / failed -> open
    - completed / archived -> archived（絕不把 completed 復活成 open）
    - codex / herdr_cmd -> pi
    """
    db_path = tmp_path / "legacy_agent.db"
    async with aiosqlite.connect(db_path) as conn:
        await conn.executescript(
            """
            CREATE TABLE agent_projects (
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
            );
            CREATE TABLE agent_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'orchestrator', 'worker', 'system')),
                engine TEXT CHECK(engine IS NULL OR engine IN ('codex', 'pi', 'agy', 'herdr_cmd')),
                content TEXT NOT NULL,
                meta_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES agent_projects(id) ON DELETE CASCADE
            );
            CREATE TABLE agent_jobs (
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
            );
            CREATE TABLE agent_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL DEFAULT 'global',
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO agent_projects (id, title, status, cwd, last_active_at, created_at, updated_at) VALUES
                (1, 'P_active', 'active', '/srv/nyx', '2026-12-01', '2026-12-01', '2026-12-01'),
                (2, 'P_wait', 'waiting_approval', '/srv/nyx', '2026-12-01', '2026-12-01', '2026-12-01'),
                (3, 'P_fail', 'failed', '/srv/nyx', '2026-12-01', '2026-12-01', '2026-12-01'),
                (4, 'P_done', 'completed', '/srv/nyx', '2026-12-01', '2026-12-01', '2026-12-01'),
                (5, 'P_arch', 'archived', '/srv/nyx', '2026-12-01', '2026-12-01', '2026-12-01');
            INSERT INTO agent_messages (project_id, role, engine, content, created_at) VALUES
                (1, 'worker', 'codex', 'legacy codex msg', '2026-12-01');
            INSERT INTO agent_jobs (project_id, engine, prompt_text, status, created_at) VALUES
                (1, 'codex', 'legacy job', 'done', '2026-12-01');
            """
        )
        await conn.commit()

    # 第一次連線：觸發冪等遷移（含狀態收斂、引擎收斂、以及移除舊版 herdr_workspace_id / active_panes_json 欄位）
    async with AgentDatabase(db_path) as db:
        async with db.connection.execute("PRAGMA table_info(agent_projects)") as cur:
            col_names = {str(r["name"]) for r in await cur.fetchall()}
        assert "herdr_workspace_id" not in col_names
        assert "active_panes_json" not in col_names

        store = AgentStore(db)
        p1 = await store.get_project(1)
        p2 = await store.get_project(2)
        p3 = await store.get_project(3)
        p4 = await store.get_project(4)
        p5 = await store.get_project(5)
        assert p1 is not None and p1.status == "open"
        assert p2 is not None and p2.status == "open"
        assert p3 is not None and p3.status == "open"
        assert p4 is not None and p4.status == "archived"
        assert p5 is not None and p5.status == "archived"

        msgs = await store.list_messages(1)
        assert msgs[0].engine == "pi"
        jobs = await store.list_jobs(1)
        assert jobs[0].engine == "pi"

        # 確認新 CHECK 約束不再允許寫入舊狀態與 codex
        with pytest.raises(aiosqlite.IntegrityError):
            await db.connection.execute(
                "INSERT INTO agent_projects (title, status, cwd, last_active_at, created_at, updated_at) "
                "VALUES ('bad', 'completed', '/srv/nyx', '2026-12-01', '2026-12-01', '2026-12-01')"
            )
        await db.connection.rollback()

    # 第二次連線：驗證遷移完全冪等（且表結構乾淨、既有資料完整保留）
    async with AgentDatabase(db_path) as db2:
        async with db2.connection.execute("PRAGMA table_info(agent_projects)") as cur:
            col_names2 = {str(r["name"]) for r in await cur.fetchall()}
        assert "herdr_workspace_id" not in col_names2
        assert "active_panes_json" not in col_names2
        store2 = AgentStore(db2)
        assert (await store2.get_project(4)).status == "archived"  # type: ignore[union-attr]
