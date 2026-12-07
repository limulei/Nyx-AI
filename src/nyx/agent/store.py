"""AgentHost 獨立資料存取層（操作 `data/agent.db`）。

提供：
- `agent_projects` 完整 CRUD、狀態機同步、Workspace 綁定／閒置查詢與摘要游標更新
- `agent_messages` 對話與事件紀錄（支援分頁與未摘要視窗查詢）
- `agent_jobs` 派工／審批狀態轉移與背景輪詢清單查詢
- `agent_notes` 跨項目技術備忘 CRUD 與依 `cwd` 篩選
- `list_projects_brief_for_chat()`：日常角色防 OOC 唯讀白名單摘要查詢（嚴格 5 欄位）
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

import aiosqlite

from nyx.agent.database import AgentDatabase
from nyx.agent.models import (
    AgentEngine,
    AgentJob,
    AgentMessage,
    AgentMessageRole,
    AgentNote,
    AgentProject,
    ApprovalDecision,
    JobStatus,
    ProjectBriefForChat,
    ProjectStatus,
    TERMINAL_JOB_STATUSES,
    get_project_status_label_zh,
)

_UNSET: Any = object()


def utc_now_iso() -> str:
    """回傳標準 ISO-8601 UTC 時間字串（精確至秒）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_json_loads(raw: str | None) -> dict[str, Any]:
    """安全解析 SQLite JSON 物件欄位，異常時退回空字典。"""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _safe_json_dumps(data: dict[str, Any] | None) -> str:
    """將字典序列化為精簡 UTF-8 JSON 字串。"""
    return json.dumps(data or {}, ensure_ascii=False, separators=(",", ":"))


class AgentStore:
    """封裝 `data/agent.db` 所有資料讀寫與狀態機一致性操作。"""

    def __init__(self, database: AgentDatabase) -> None:
        self._db = database

    @property
    def database(self) -> AgentDatabase:
        """取得底層 `AgentDatabase` 實例。"""
        return self._db

    @property
    def _conn(self) -> aiosqlite.Connection:
        return self._db.connection

    # ------------------------------------------------------------------
    # Row 轉換輔助
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_project(row: aiosqlite.Row) -> AgentProject:
        raw_panes = _safe_json_loads(row["active_panes_json"])
        active_panes = {str(k): str(v) for k, v in raw_panes.items() if v}
        return AgentProject(
            id=int(row["id"]),
            title=str(row["title"]),
            status=row["status"],
            cwd=str(row["cwd"]),
            source_character_id=(
                str(row["source_character_id"])
                if row["source_character_id"] is not None
                else None
            ),
            herdr_workspace_id=(
                str(row["herdr_workspace_id"])
                if row["herdr_workspace_id"] is not None
                else None
            ),
            active_panes=active_panes,
            tech_summary=str(row["tech_summary"] or ""),
            brief_for_chat=str(row["brief_for_chat"] or ""),
            summarized_up_to_id=int(row["summarized_up_to_id"] or 0),
            last_active_at=str(row["last_active_at"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_message(row: aiosqlite.Row) -> AgentMessage:
        return AgentMessage(
            id=int(row["id"]),
            project_id=int(row["project_id"]),
            role=row["role"],
            engine=row["engine"],
            content=str(row["content"]),
            meta=_safe_json_loads(row["meta_json"]),
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _row_to_job(row: aiosqlite.Row) -> AgentJob:
        return AgentJob(
            id=int(row["id"]),
            project_id=int(row["project_id"]),
            engine=row["engine"],
            pane_id=str(row["pane_id"]) if row["pane_id"] is not None else None,
            prompt_text=str(row["prompt_text"]),
            status=row["status"],
            risk_reason=str(row["risk_reason"] or ""),
            approval_payload=_safe_json_loads(row["approval_payload_json"]),
            approval_decision=row["approval_decision"],
            approval_note=str(row["approval_note"] or ""),
            approved_at=(
                str(row["approved_at"]) if row["approved_at"] is not None else None
            ),
            result_summary=str(row["result_summary"] or ""),
            error_message=str(row["error_message"] or ""),
            started_at=(
                str(row["started_at"]) if row["started_at"] is not None else None
            ),
            finished_at=(
                str(row["finished_at"]) if row["finished_at"] is not None else None
            ),
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _row_to_note(row: aiosqlite.Row) -> AgentNote:
        return AgentNote(
            id=int(row["id"]),
            scope=str(row["scope"]),
            title=str(row["title"]),
            content=str(row["content"]),
            enabled=bool(row["enabled"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    # ------------------------------------------------------------------
    # 1. agent_projects CRUD 與狀態機
    # ------------------------------------------------------------------

    async def create_project(
        self,
        *,
        title: str,
        cwd: str,
        source_character_id: str | None = None,
        brief_for_chat: str = "",
    ) -> AgentProject:
        """建立新的 Agent 項目聊天室（預設狀態為 `active`）。"""
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValueError("項目標題不可為空白")
        cleaned_cwd = cwd.strip()
        if not cleaned_cwd:
            raise ValueError("工作目錄 cwd 不可為空白")

        now = utc_now_iso()
        initial_brief = (
            brief_for_chat.strip() or f"已建立「{cleaned_title}」，等待進一步處理。"
        )
        cur = await self._conn.execute(
            """
            INSERT INTO agent_projects (
                title, status, cwd, source_character_id,
                herdr_workspace_id, active_panes_json,
                tech_summary, brief_for_chat, summarized_up_to_id,
                last_active_at, created_at, updated_at
            )
            VALUES (?, 'active', ?, ?, NULL, '{}', '', ?, 0, ?, ?, ?)
            """,
            (
                cleaned_title,
                cleaned_cwd,
                source_character_id.strip() if source_character_id else None,
                initial_brief,
                now,
                now,
                now,
            ),
        )
        await self._conn.commit()
        project_id = int(cur.lastrowid)  # type: ignore[arg-type]
        project = await self.get_project(project_id)
        assert project is not None
        return project

    async def get_project(self, project_id: int) -> AgentProject | None:
        """依主鍵查詢單一項目。"""
        async with self._conn.execute(
            "SELECT * FROM agent_projects WHERE id = ?",
            (project_id,),
        ) as cur:
            row = await cur.fetchone()
            return self._row_to_project(row) if row is not None else None

    async def list_projects(
        self,
        *,
        statuses: Sequence[ProjectStatus] | None = None,
        limit: int = 50,
    ) -> list[AgentProject]:
        """列出項目清單（可依狀態篩選，依最後活躍時間由新到舊排序）。"""
        safe_limit = max(1, min(int(limit), 200))
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            sql = f"""
                SELECT * FROM agent_projects
                WHERE status IN ({placeholders})
                ORDER BY last_active_at DESC, id DESC
                LIMIT ?
            """
            params: tuple[Any, ...] = (*statuses, safe_limit)
        else:
            sql = """
                SELECT * FROM agent_projects
                ORDER BY last_active_at DESC, id DESC
                LIMIT ?
            """
            params = (safe_limit,)

        async with self._conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [self._row_to_project(row) for row in rows]

    async def update_project(
        self,
        project_id: int,
        *,
        title: str | None = None,
        status: ProjectStatus | None = None,
        herdr_workspace_id: str | None = _UNSET,
        active_panes: dict[str, str] | None = _UNSET,
        touch_active: bool = False,
    ) -> AgentProject | None:
        """更新項目基本資訊、狀態或 Herdr Workspace 綁定。"""
        existing = await self.get_project(project_id)
        if existing is None:
            return None

        now = utc_now_iso()
        new_title = existing.title
        if title is not None:
            cleaned = title.strip()
            if not cleaned:
                raise ValueError("項目標題不可為空白")
            new_title = cleaned

        new_status = status if status is not None else existing.status
        new_ws = (
            existing.herdr_workspace_id
            if herdr_workspace_id is _UNSET
            else herdr_workspace_id
        )
        new_panes = (
            existing.active_panes
            if active_panes is _UNSET
            else dict(active_panes or {})
        )
        new_last_active = now if touch_active else existing.last_active_at

        await self._conn.execute(
            """
            UPDATE agent_projects
            SET title = ?,
                status = ?,
                herdr_workspace_id = ?,
                active_panes_json = ?,
                last_active_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                new_title,
                new_status,
                new_ws,
                _safe_json_dumps(new_panes),
                new_last_active,
                now,
                project_id,
            ),
        )
        await self._conn.commit()
        return await self.get_project(project_id)

    async def touch_project_active(
        self,
        project_id: int,
        *,
        reopen_if_finished: bool = False,
    ) -> AgentProject | None:
        """刷新項目最後活躍時間；若為 `completed`/`failed` 且開啟自動重開則轉回 `active`。"""
        existing = await self.get_project(project_id)
        if existing is None:
            return None

        new_status = existing.status
        if reopen_if_finished and existing.status in ("completed", "failed"):
            new_status = "active"
        return await self.update_project(
            project_id,
            status=new_status,
            touch_active=True,
        )

    async def set_workspace_binding(
        self,
        project_id: int,
        *,
        workspace_id: str | None,
        active_panes: dict[str, str] | None = None,
    ) -> AgentProject | None:
        """綁定或更新項目對應之 Herdr Workspace 與活 pane 清單。"""
        return await self.update_project(
            project_id,
            herdr_workspace_id=workspace_id,
            active_panes=active_panes if active_panes is not None else _UNSET,
            touch_active=True,
        )

    async def clear_workspace_binding(self, project_id: int) -> AgentProject | None:
        """清除項目的 Herdr Workspace 與 pane 綁定（用於閒置回收或封存）。"""
        return await self.update_project(
            project_id,
            herdr_workspace_id=None,
            active_panes={},
            touch_active=False,
        )

    async def list_idle_workspace_projects(
        self,
        *,
        idle_before_iso: str,
    ) -> list[AgentProject]:
        """查詢已綁定 Workspace、超過閒置門檻且無進行中／待審任務的項目（供自動回收）。"""
        async with self._conn.execute(
            """
            SELECT p.* FROM agent_projects p
            WHERE p.herdr_workspace_id IS NOT NULL
              AND p.herdr_workspace_id != ''
              AND p.last_active_at < ?
              AND NOT EXISTS (
                  SELECT 1 FROM agent_jobs j
                  WHERE j.project_id = p.id
                    AND j.status IN ('queued', 'running', 'blocked', 'awaiting_approval')
              )
            ORDER BY p.last_active_at ASC, p.id ASC
            """,
            (idle_before_iso,),
        ) as cur:
            rows = await cur.fetchall()
            return [self._row_to_project(row) for row in rows]

    async def update_project_summaries(
        self,
        project_id: int,
        *,
        tech_summary: str,
        brief_for_chat: str,
        summarized_up_to_id: int,
    ) -> AgentProject | None:
        """更新項目的滾動技術摘要、日常角色防 OOC 白話摘要與摘要游標。"""
        existing = await self.get_project(project_id)
        if existing is None:
            return None

        now = utc_now_iso()
        new_cursor = max(existing.summarized_up_to_id, int(summarized_up_to_id))
        cleaned_tech = tech_summary.strip()
        cleaned_brief = brief_for_chat.strip() or existing.brief_for_chat

        await self._conn.execute(
            """
            UPDATE agent_projects
            SET tech_summary = ?,
                brief_for_chat = ?,
                summarized_up_to_id = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (cleaned_tech, cleaned_brief, new_cursor, now, project_id),
        )
        await self._conn.commit()
        return await self.get_project(project_id)

    async def sync_project_approval_status(
        self,
        project_id: int,
    ) -> AgentProject | None:
        """依關聯任務狀態自動同步項目狀態（`waiting_approval` ↔ `active`）。"""
        project = await self.get_project(project_id)
        if project is None or project.status == "archived":
            return project

        async with self._conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM agent_jobs
            WHERE project_id = ?
              AND status IN ('awaiting_approval', 'blocked')
            """,
            (project_id,),
        ) as cur:
            row = await cur.fetchone()
            pending_count = int(row["cnt"]) if row is not None else 0

        if pending_count > 0 and project.status != "waiting_approval":
            return await self.update_project(
                project_id,
                status="waiting_approval",
                touch_active=True,
            )
        if pending_count == 0 and project.status == "waiting_approval":
            return await self.update_project(
                project_id,
                status="active",
                touch_active=True,
            )
        return project

    async def list_projects_brief_for_chat(
        self,
        *,
        limit: int = 5,
    ) -> list[ProjectBriefForChat]:
        """日常角色專用防 OOC 唯讀摘要查詢（嚴格僅讀取白名單 5 欄位，不碰 log 或路徑）。"""
        safe_limit = max(1, min(int(limit), 20))
        async with self._conn.execute(
            """
            SELECT id, title, status, brief_for_chat, updated_at
            FROM agent_projects
            WHERE status != 'archived'
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ) as cur:
            rows = await cur.fetchall()

        results: list[ProjectBriefForChat] = []
        for row in rows:
            status_val = str(row["status"])
            status_label = get_project_status_label_zh(status_val)
            title_val = str(row["title"])
            raw_brief = str(row["brief_for_chat"] or "").strip()
            safe_brief = raw_brief or f"「{title_val}」目前狀態為{status_label}。"
            results.append(
                ProjectBriefForChat(
                    project_id=int(row["id"]),
                    title=title_val,
                    status_label_zh=status_label,
                    brief_for_chat=safe_brief,
                    updated_at=str(row["updated_at"]),
                )
            )
        return results

    # ------------------------------------------------------------------
    # 2. agent_messages 對話與事件紀錄
    # ------------------------------------------------------------------

    async def add_message(
        self,
        project_id: int,
        *,
        role: AgentMessageRole,
        content: str,
        engine: AgentEngine | None = None,
        meta: dict[str, Any] | None = None,
    ) -> AgentMessage:
        """寫入一則項目聊天室訊息並更新項目的 `last_active_at`。"""
        now = utc_now_iso()
        cur = await self._conn.execute(
            """
            INSERT INTO agent_messages (
                project_id, role, engine, content, meta_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                project_id,
                role,
                engine,
                content,
                _safe_json_dumps(meta),
                now,
            ),
        )
        await self._conn.execute(
            """
            UPDATE agent_projects
            SET last_active_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, now, project_id),
        )
        await self._conn.commit()
        msg_id = int(cur.lastrowid)  # type: ignore[arg-type]
        async with self._conn.execute(
            "SELECT * FROM agent_messages WHERE id = ?",
            (msg_id,),
        ) as q:
            row = await q.fetchone()
            assert row is not None
            return self._row_to_message(row)

    async def list_messages(
        self,
        project_id: int,
        *,
        limit: int = 100,
        before_id: int | None = None,
        after_id: int | None = None,
    ) -> list[AgentMessage]:
        """讀取項目對話歷史（固定依 `id ASC` 時間順序回傳）。"""
        safe_limit = max(1, min(int(limit), 500))
        if after_id is not None:
            sql = """
                SELECT * FROM agent_messages
                WHERE project_id = ? AND id > ?
                ORDER BY id ASC
                LIMIT ?
            """
            params: tuple[Any, ...] = (project_id, after_id, safe_limit)
            async with self._conn.execute(sql, params) as cur:
                rows = await cur.fetchall()
                return [self._row_to_message(r) for r in rows]

        if before_id is not None:
            sql = """
                SELECT * FROM agent_messages
                WHERE project_id = ? AND id < ?
                ORDER BY id DESC
                LIMIT ?
            """
            params = (project_id, before_id, safe_limit)
        else:
            sql = """
                SELECT * FROM agent_messages
                WHERE project_id = ?
                ORDER BY id DESC
                LIMIT ?
            """
            params = (project_id, safe_limit)

        async with self._conn.execute(sql, params) as cur:
            rows = list(await cur.fetchall())
        rows.reverse()
        return [self._row_to_message(r) for r in rows]

    async def get_unsummarized_messages(
        self,
        project_id: int,
        *,
        summarized_up_to_id: int,
        limit: int | None = None,
    ) -> list[AgentMessage]:
        """取得尚未納入 `tech_summary` 的近期項目訊息（依 `id ASC` 排序）。"""
        if limit is None:
            async with self._conn.execute(
                """
                SELECT * FROM agent_messages
                WHERE project_id = ? AND id > ?
                ORDER BY id ASC
                """,
                (project_id, summarized_up_to_id),
            ) as cur:
                rows = await cur.fetchall()
                return [self._row_to_message(r) for r in rows]

        safe_limit = max(1, min(int(limit), 200))
        async with self._conn.execute(
            """
            SELECT * FROM agent_messages
            WHERE project_id = ? AND id > ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (project_id, summarized_up_to_id, safe_limit),
        ) as cur:
            rows = list(await cur.fetchall())
        rows.reverse()
        return [self._row_to_message(r) for r in rows]

    async def count_unsummarized_messages(
        self,
        project_id: int,
        *,
        summarized_up_to_id: int,
    ) -> int:
        """計算尚未納入摘要的項目訊息總數。"""
        async with self._conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM agent_messages
            WHERE project_id = ? AND id > ?
            """,
            (project_id, summarized_up_to_id),
        ) as cur:
            row = await cur.fetchone()
            return int(row["cnt"]) if row is not None else 0

    # ------------------------------------------------------------------
    # 3. agent_jobs 派工與審批狀態機
    # ------------------------------------------------------------------

    async def create_job(
        self,
        project_id: int,
        *,
        engine: AgentEngine,
        prompt_text: str,
        status: JobStatus = "queued",
        pane_id: str | None = None,
        risk_reason: str = "",
        approval_payload: dict[str, Any] | None = None,
    ) -> AgentJob:
        """建立單次派工任務紀錄，並視需要同步項目為 `waiting_approval`。"""
        now = utc_now_iso()
        started_at = now if status == "running" else None
        finished_at = now if status in TERMINAL_JOB_STATUSES else None
        cur = await self._conn.execute(
            """
            INSERT INTO agent_jobs (
                project_id, engine, pane_id, prompt_text, status,
                risk_reason, approval_payload_json,
                approval_decision, approval_note, approved_at,
                result_summary, error_message,
                started_at, finished_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, '', NULL, '', '', ?, ?, ?)
            """,
            (
                project_id,
                engine,
                pane_id,
                prompt_text,
                status,
                risk_reason,
                _safe_json_dumps(approval_payload),
                started_at,
                finished_at,
                now,
            ),
        )
        await self._conn.commit()
        job_id = int(cur.lastrowid)  # type: ignore[arg-type]
        await self.sync_project_approval_status(project_id)
        job = await self.get_job(job_id)
        assert job is not None
        return job

    async def get_job(self, job_id: int) -> AgentJob | None:
        """依主鍵查詢單筆任務。"""
        async with self._conn.execute(
            "SELECT * FROM agent_jobs WHERE id = ?",
            (job_id,),
        ) as cur:
            row = await cur.fetchone()
            return self._row_to_job(row) if row is not None else None

    async def list_jobs(
        self,
        project_id: int,
        *,
        statuses: Sequence[JobStatus] | None = None,
        limit: int = 20,
    ) -> list[AgentJob]:
        """列出指定項目的任務清單（由新到舊）。"""
        safe_limit = max(1, min(int(limit), 200))
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            sql = f"""
                SELECT * FROM agent_jobs
                WHERE project_id = ? AND status IN ({placeholders})
                ORDER BY id DESC
                LIMIT ?
            """
            params: tuple[Any, ...] = (project_id, *statuses, safe_limit)
        else:
            sql = """
                SELECT * FROM agent_jobs
                WHERE project_id = ?
                ORDER BY id DESC
                LIMIT ?
            """
            params = (project_id, safe_limit)

        async with self._conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [self._row_to_job(r) for r in rows]

    async def list_pollable_jobs(self) -> list[AgentJob]:
        """列出所有正在執行或阻塞且綁定有 `pane_id` 的任務（供背景輪詢器偵測狀態）。"""
        async with self._conn.execute(
            """
            SELECT * FROM agent_jobs
            WHERE status IN ('running', 'blocked')
              AND pane_id IS NOT NULL
              AND pane_id != ''
            ORDER BY id ASC
            """
        ) as cur:
            rows = await cur.fetchall()
            return [self._row_to_job(r) for r in rows]

    async def transition_job(
        self,
        job_id: int,
        *,
        status: JobStatus,
        pane_id: str | None = _UNSET,
        risk_reason: str | None = _UNSET,
        approval_payload: dict[str, Any] | None = _UNSET,
        approval_decision: ApprovalDecision | None = _UNSET,
        approval_note: str | None = _UNSET,
        approved_at: str | None = _UNSET,
        result_summary: str | None = _UNSET,
        error_message: str | None = _UNSET,
        started_at: str | None = _UNSET,
        finished_at: str | None = _UNSET,
    ) -> AgentJob | None:
        """轉移任務狀態並自動維護開始／結束時間與所屬項目審批狀態。"""
        existing = await self.get_job(job_id)
        if existing is None:
            return None

        now = utc_now_iso()
        new_pane_id = existing.pane_id if pane_id is _UNSET else pane_id
        new_risk_reason = existing.risk_reason if risk_reason is _UNSET else (risk_reason or "")
        new_payload = (
            existing.approval_payload
            if approval_payload is _UNSET
            else dict(approval_payload or {})
        )
        new_decision = (
            existing.approval_decision
            if approval_decision is _UNSET
            else approval_decision
        )
        new_note = (
            existing.approval_note
            if approval_note is _UNSET
            else (approval_note or "")
        )
        new_approved_at = (
            existing.approved_at if approved_at is _UNSET else approved_at
        )
        if approval_decision is not _UNSET and approval_decision is not None and approved_at is _UNSET:
            new_approved_at = now

        new_result = (
            existing.result_summary
            if result_summary is _UNSET
            else (result_summary or "")
        )
        new_error = (
            existing.error_message
            if error_message is _UNSET
            else (error_message or "")
        )

        new_started_at = existing.started_at if started_at is _UNSET else started_at
        if status == "running" and not new_started_at:
            new_started_at = now

        new_finished_at = existing.finished_at if finished_at is _UNSET else finished_at
        if status in TERMINAL_JOB_STATUSES and not new_finished_at:
            new_finished_at = now

        await self._conn.execute(
            """
            UPDATE agent_jobs
            SET pane_id = ?,
                status = ?,
                risk_reason = ?,
                approval_payload_json = ?,
                approval_decision = ?,
                approval_note = ?,
                approved_at = ?,
                result_summary = ?,
                error_message = ?,
                started_at = ?,
                finished_at = ?
            WHERE id = ?
            """,
            (
                new_pane_id,
                status,
                new_risk_reason,
                _safe_json_dumps(new_payload),
                new_decision,
                new_note,
                new_approved_at,
                new_result,
                new_error,
                new_started_at,
                new_finished_at,
                job_id,
            ),
        )
        await self._conn.execute(
            """
            UPDATE agent_projects
            SET last_active_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, now, existing.project_id),
        )
        await self._conn.commit()
        await self.sync_project_approval_status(existing.project_id)
        return await self.get_job(job_id)

    # ------------------------------------------------------------------
    # 4. agent_notes 跨項目技術備忘
    # ------------------------------------------------------------------

    async def list_notes(
        self,
        *,
        scope: str | None = None,
        enabled_only: bool = False,
    ) -> list[AgentNote]:
        """列出跨項目技術備忘。"""
        clauses: list[str] = []
        params: list[Any] = []
        if scope is not None and scope.strip():
            clauses.append("scope = ?")
            params.append(scope.strip())
        if enabled_only:
            clauses.append("enabled = 1")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM agent_notes
            {where_sql}
            ORDER BY enabled DESC, id DESC
        """
        async with self._conn.execute(sql, tuple(params)) as cur:
            rows = await cur.fetchall()
            return [self._row_to_note(r) for r in rows]

    async def list_applicable_notes(self, project_cwd: str) -> list[AgentNote]:
        """查詢適用於指定項目的啟用備忘（`scope IN ('global', project_cwd)`）。"""
        async with self._conn.execute(
            """
            SELECT * FROM agent_notes
            WHERE enabled = 1 AND scope IN ('global', ?)
            ORDER BY CASE WHEN scope = 'global' THEN 0 ELSE 1 END, id ASC
            """,
            (project_cwd,),
        ) as cur:
            rows = await cur.fetchall()
            return [self._row_to_note(r) for r in rows]

    async def get_note(self, note_id: int) -> AgentNote | None:
        """查詢單筆技術備忘。"""
        async with self._conn.execute(
            "SELECT * FROM agent_notes WHERE id = ?",
            (note_id,),
        ) as cur:
            row = await cur.fetchone()
            return self._row_to_note(row) if row is not None else None

    async def create_note(
        self,
        *,
        title: str,
        content: str,
        scope: str = "global",
        enabled: bool = True,
    ) -> AgentNote:
        """新增一筆跨項目技術備忘。"""
        cleaned_title = title.strip()
        cleaned_content = content.strip()
        cleaned_scope = scope.strip() or "global"
        if not cleaned_title:
            raise ValueError("技術備忘標題不可為空白")
        if not cleaned_content:
            raise ValueError("技術備忘內容不可為空白")

        now = utc_now_iso()
        cur = await self._conn.execute(
            """
            INSERT INTO agent_notes (scope, title, content, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                cleaned_scope,
                cleaned_title,
                cleaned_content,
                1 if enabled else 0,
                now,
                now,
            ),
        )
        await self._conn.commit()
        note_id = int(cur.lastrowid)  # type: ignore[arg-type]
        note = await self.get_note(note_id)
        assert note is not None
        return note

    async def update_note(
        self,
        note_id: int,
        *,
        scope: str | None = None,
        title: str | None = None,
        content: str | None = None,
        enabled: bool | None = None,
    ) -> AgentNote | None:
        """更新指定技術備忘。"""
        existing = await self.get_note(note_id)
        if existing is None:
            return None

        new_scope = existing.scope if scope is None else (scope.strip() or "global")
        new_title = existing.title
        if title is not None:
            cleaned = title.strip()
            if not cleaned:
                raise ValueError("技術備忘標題不可為空白")
            new_title = cleaned
        new_content = existing.content
        if content is not None:
            cleaned = content.strip()
            if not cleaned:
                raise ValueError("技術備忘內容不可為空白")
            new_content = cleaned
        new_enabled = existing.enabled if enabled is None else bool(enabled)

        now = utc_now_iso()
        await self._conn.execute(
            """
            UPDATE agent_notes
            SET scope = ?, title = ?, content = ?, enabled = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_scope, new_title, new_content, 1 if new_enabled else 0, now, note_id),
        )
        await self._conn.commit()
        return await self.get_note(note_id)

    async def delete_note(self, note_id: int) -> bool:
        """刪除指定技術備忘，回傳是否確實刪除。"""
        cur = await self._conn.execute(
            "DELETE FROM agent_notes WHERE id = ?",
            (note_id,),
        )
        await self._conn.commit()
        return bool(cur.rowcount and cur.rowcount > 0)
