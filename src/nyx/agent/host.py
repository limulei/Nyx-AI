"""AgentHost 權威控制面。

整合 `AgentDatabase`、`AgentStore`、`HerdrBridgeClient`、`AgentGuardrails` 與 `AgentOrchestrator`，
提供規格書第 2～6 節定義的完整功能：
- 1 項目 ↔ 1 可回收 Herdr Workspace（活著復用、閒置回收、歷史項目續聊自動重建並注入脈絡）
- 雙層精準審批：
  - 第一層：白名單 `cwd` 驗證與高風險指令預攔截（`awaiting_approval` 鎖定，核准後才派送 Bridge）
  - 第二層：背景輪詢偵測底層窗格 `blocked`，推送 `approval_request` 並支援網頁核准／拒絕／補句透傳
- 非同步事件匯流排與即時串流推送（`chunk` / `job_update` / `approval_request` / `done` / `error`）
- 日常角色邊界交接（`handoff_from_chat`）與防 OOC 唯讀進度摘要（`list_projects_brief_for_chat`）
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import TracebackType
from typing import Any

from nyx.agent.bridge_base import BaseWorkerBridge, DisabledWorkerBridge
from nyx.agent.bridge_client import (
    BridgeRespondAction,
    HerdrBridgeClient,
    HerdrBridgeError,
    HerdrBridgeOfflineError,
)
from nyx.agent.database import AgentDatabase
from nyx.agent.guardrails import AgentGuardrails
from nyx.agent.models import (
    AgentEngine,
    AgentEvent,
    AgentHandoffPayload,
    AgentJob,
    AgentMessage,
    AgentNote,
    AgentProject,
    AgentSystemStatus,
    ApprovalDecision,
    ProjectBriefForChat,
    ProjectDetail,
    ProjectStatus,
    TERMINAL_JOB_STATUSES,
)
from nyx.agent.orchestrator import (
    AgentOrchestrator,
    DEFAULT_SUMMARY_TRIGGER_MESSAGES,
    sanitize_brief_for_chat,
)
from nyx.agent.store import AgentStore
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ToolCall, ToolResult

logger = logging.getLogger(__name__)


def _derive_title_from_message(raw_message: str) -> str:
    """從使用者交接原話自動擷取精簡項目標題。"""
    cleaned = " ".join((raw_message or "").split()).strip()
    if not cleaned:
        return "新開發項目"
    if len(cleaned) <= 36:
        return cleaned
    return cleaned[:35].rstrip() + "…"


class AgentHost:
    """Nyx AgentHost 權威調度控制面。"""

    def __init__(
        self,
        *,
        db_path: Path | str = Path("data/agent.db"),
        llm_provider: BaseLLMProvider | None = None,
        bg_llm_provider: BaseLLMProvider | None = None,
        bridge_client: BaseWorkerBridge | None = None,
        bridge_url: str = "",
        bridge_token: str = "",
        allowed_cwds: str | Sequence[str | Path] = (),
        workspace_idle_minutes: int = 60,
        poll_interval_seconds: float = 2.5,
        reaper_interval_seconds: float = 60.0,
        summary_trigger_messages: int = DEFAULT_SUMMARY_TRIGGER_MESSAGES,
        custom_high_risk_patterns: Sequence[str] = (),
    ) -> None:
        self._db = AgentDatabase(db_path)
        self._store = AgentStore(self._db)
        self._owns_bridge = bridge_client is None
        if bridge_client is not None:
            self._bridge: BaseWorkerBridge = bridge_client
        elif bridge_url.strip():
            self._bridge = HerdrBridgeClient(
                base_url=bridge_url,
                token=bridge_token,
            )
        else:
            self._bridge = DisabledWorkerBridge()
        self._guardrails = AgentGuardrails(
            allowed_cwds=allowed_cwds,
            custom_patterns=custom_high_risk_patterns,
        )
        self._orchestrator = AgentOrchestrator(
            llm_provider=llm_provider,
            bg_llm_provider=bg_llm_provider,
        )
        self._workspace_idle_minutes = max(1, int(workspace_idle_minutes))
        self._poll_interval_seconds = max(0.0, float(poll_interval_seconds))
        self._reaper_interval_seconds = max(0.0, float(reaper_interval_seconds))
        self._summary_trigger_messages = max(2, int(summary_trigger_messages))

        self._started = False
        self._subscribers: dict[int, set[asyncio.Queue[AgentEvent]]] = {}
        self._project_locks: dict[int, asyncio.Lock] = {}
        self._active_turn_tasks: dict[int, asyncio.Task[Any]] = {}
        self._auto_triggered_message_ids: set[int] = set()
        self._last_job_tails: dict[int, str] = {}
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._poller_task: asyncio.Task[None] | None = None
        self._reaper_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # 公開屬性
    # ------------------------------------------------------------------

    @property
    def database(self) -> AgentDatabase:
        """取得底層獨立 `AgentDatabase` 實例。"""
        return self._db

    @property
    def store(self) -> AgentStore:
        """取得 `AgentStore` 資料存取實例。"""
        return self._store

    @property
    def bridge(self) -> HerdrBridgeClient:
        """取得 `HerdrBridgeClient` 實例。"""
        return self._bridge

    @property
    def guardrails(self) -> AgentGuardrails:
        """取得 `AgentGuardrails` 護欄檢查器實例。"""
        return self._guardrails

    @property
    def allowed_cwds(self) -> list[str]:
        """取得目前生效的白名單工作目錄清單。"""
        return self._guardrails.allowed_cwds

    # ------------------------------------------------------------------
    # 生命週期管理
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """連線獨立 `agent.db` 並啟動背景狀態輪詢與閒置 Workspace 回收迴圈。"""
        if self._started:
            return
        await self._db.connect()
        self._started = True

        if self._poll_interval_seconds > 0:
            self._poller_task = asyncio.create_task(
                self._poll_loop(),
                name="agent_host_job_poller",
            )
        if self._reaper_interval_seconds > 0:
            self._reaper_task = asyncio.create_task(
                self._reaper_loop(),
                name="agent_host_workspace_reaper",
            )

    async def close(self) -> None:
        """優雅停止所有背景任務、關閉 Bridge Client 與 `agent.db`。"""
        self._started = False

        tasks_to_cancel: list[asyncio.Task[Any]] = []
        if self._poller_task is not None:
            tasks_to_cancel.append(self._poller_task)
            self._poller_task = None
        if self._reaper_task is not None:
            tasks_to_cancel.append(self._reaper_task)
            self._reaper_task = None
        tasks_to_cancel.extend(list(self._active_turn_tasks.values()))
        self._active_turn_tasks.clear()
        tasks_to_cancel.extend(list(self._background_tasks))
        self._background_tasks.clear()

        for task in tasks_to_cancel:
            if not task.done():
                task.cancel()
        for task in tasks_to_cancel:
            with suppress(asyncio.CancelledError, Exception):
                await task

        if self._owns_bridge:
            await self._bridge.close()
        await self._db.close()

    async def __aenter__(self) -> AgentHost:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.close()

    def _track_background_task(self, coro: Any, *, name: str) -> asyncio.Task[Any]:
        """以強引用追蹤背景任務，完成後自動自集合移除。"""
        task = asyncio.create_task(coro, name=name)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    def _get_project_lock(self, project_id: int) -> asyncio.Lock:
        lock = self._project_locks.get(project_id)
        if lock is None:
            lock = asyncio.Lock()
            self._project_locks[project_id] = lock
        return lock

    # ------------------------------------------------------------------
    # 事件匯流排（供 WS /ws/agent/{project_id} 訂閱）
    # ------------------------------------------------------------------

    @asynccontextmanager
    async def subscribe(
        self,
        project_id: int,
    ) -> AsyncIterator[asyncio.Queue[AgentEvent]]:
        """訂閱單一項目的所有即時事件（含對話串流、派工狀態更新與雙層審批請求）。"""
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue(maxsize=256)
        bucket = self._subscribers.setdefault(project_id, set())
        bucket.add(queue)
        try:
            yield queue
        finally:
            bucket.discard(queue)
            if not bucket:
                self._subscribers.pop(project_id, None)

    def _publish(self, event: AgentEvent) -> None:
        """非同步安全地將事件廣播給該項目的所有即時訂閱者。"""
        subscribers = self._subscribers.get(event.project_id)
        if not subscribers:
            return
        for queue in list(subscribers):
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with suppress(asyncio.QueueFull):
                queue.put_nowait(event)

    # ------------------------------------------------------------------
    # 項目管理 API（對齊第 6.1 節 REST）
    # ------------------------------------------------------------------

    async def list_projects(
        self,
        *,
        statuses: Sequence[ProjectStatus] | None = None,
        limit: int = 50,
    ) -> list[AgentProject]:
        """列出項目清單（支援依狀態篩選）。"""
        return await self._store.list_projects(statuses=statuses, limit=limit)

    async def create_project(
        self,
        *,
        title: str,
        cwd: str | None = None,
        source_character_id: str | None = None,
        initial_message: str | None = None,
    ) -> AgentProject:
        """驗證白名單 `cwd` 後建立新項目（若附帶 `initial_message` 則一併寫入首則訊息）。"""
        resolved_cwd_input = (cwd or "").strip() or (self._guardrails.default_cwd() or "")
        cwd_check = self._guardrails.check_cwd(resolved_cwd_input)
        if not cwd_check.allowed:
            raise ValueError(cwd_check.risk_reason)

        project = await self._store.create_project(
            title=title,
            cwd=cwd_check.normalized_cwd,
            source_character_id=source_character_id,
        )
        if initial_message and initial_message.strip():
            await self._store.add_message(
                project.id,
                role="user",
                content=initial_message.strip(),
            )
            refreshed = await self._store.get_project(project.id)
            if refreshed is not None:
                project = refreshed
        return project

    async def get_project(self, project_id: int) -> AgentProject | None:
        """取得單一項目基本紀錄。"""
        return await self._store.get_project(project_id)

    async def get_project_detail(
        self,
        project_id: int,
        *,
        jobs_limit: int = 20,
    ) -> ProjectDetail | None:
        """取得項目詳情、近期任務與 Herdr／Workspace 存活狀態。"""
        project = await self._store.get_project(project_id)
        if project is None:
            return None
        recent_jobs = await self._store.list_jobs(project_id, limit=jobs_limit)
        health = await self._bridge.check_health()
        workspace_alive = bool(health.herdr_alive and project.herdr_workspace_id)
        return ProjectDetail(
            project=project,
            recent_jobs=recent_jobs,
            herdr_alive=health.herdr_alive,
            workspace_alive=workspace_alive,
        )

    async def update_project(
        self,
        project_id: int,
        *,
        title: str | None = None,
        status: ProjectStatus | None = None,
    ) -> AgentProject | None:
        """更新項目標題或狀態；封存（`archived`）時自動回收綁定之 Herdr Workspace。"""
        existing = await self._store.get_project(project_id)
        if existing is None:
            return None

        if status == "archived" and existing.herdr_workspace_id:
            await self._recycle_project_workspace(existing, reason="項目封存")

        return await self._store.update_project(
            project_id,
            title=title,
            status=status,
        )

    async def list_messages(
        self,
        project_id: int,
        *,
        limit: int = 100,
        before_id: int | None = None,
        after_id: int | None = None,
    ) -> list[AgentMessage]:
        """讀取指定項目的對話與系統事件紀錄（時間順序 `id ASC`）。"""
        return await self._store.list_messages(
            project_id,
            limit=limit,
            before_id=before_id,
            after_id=after_id,
        )

    # ------------------------------------------------------------------
    # 日常角色邊界整合（對齊第 3.3 節防 OOC 規範）
    # ------------------------------------------------------------------

    async def handoff_from_chat(
        self,
        *,
        raw_user_message: str,
        title: str = "",
        cwd: str | None = None,
        source_character_id: str | None = None,
    ) -> AgentHandoffPayload:
        """接收日常角色轉交的使用者原話並建立獨立項目，回傳一鍵跳轉卡片資料。"""
        cleaned_raw = raw_user_message.strip()
        if not cleaned_raw:
            raise ValueError("轉交需求內容不可為空白")

        resolved_title = title.strip() or _derive_title_from_message(cleaned_raw)
        project = await self.create_project(
            title=resolved_title,
            cwd=cwd,
            source_character_id=source_character_id,
            initial_message=cleaned_raw,
        )
        return AgentHandoffPayload(
            project_id=project.id,
            title=project.title,
            cwd=project.cwd,
            summary="已將你的需求建立為獨立開發項目",
        )

    async def list_projects_brief_for_chat(
        self,
        *,
        limit: int = 5,
    ) -> list[ProjectBriefForChat]:
        """日常角色唯讀進度查詢（嚴格僅回傳 5 個白名單欄位，絕不外洩終端 log 或程式碼）。"""
        return await self._store.list_projects_brief_for_chat(limit=limit)

    # ------------------------------------------------------------------
    # 項目對話串流與協調層派工
    # ------------------------------------------------------------------

    async def trigger_pending_initial_turn(
        self,
        project_id: int,
        *,
        preferred_engine: AgentEngine | None = None,
    ) -> bool:
        """若項目最新訊息為尚未獲得回覆的 `user` 初始需求，自動觸發一輪技術協調（防重複觸發）。"""
        project = await self._store.get_project(project_id)
        if project is None or project.status == "archived":
            return False

        # 若已有進行中的協調回合，直接略過
        existing_task = self._active_turn_tasks.get(project_id)
        if existing_task is not None and not existing_task.done():
            return False

        messages = await self._store.list_messages(project_id, limit=5)
        if not messages:
            return False
        latest_msg = messages[-1]
        if latest_msg.role != "user":
            return False
        if latest_msg.id in self._auto_triggered_message_ids:
            return False

        # 若已有進行中或待審批的任務，代表已經派工過，絕不重複啟動
        active_jobs = await self._store.list_jobs(
            project_id,
            statuses=("queued", "running", "blocked", "awaiting_approval"),
            limit=1,
        )
        if active_jobs:
            return False

        self._auto_triggered_message_ids.add(latest_msg.id)
        task = self._track_background_task(
            self._execute_turn_locked(
                project_id,
                preferred_engine=preferred_engine,
                user_content_to_append=None,
            ),
            name=f"agent_auto_turn_p{project_id}_m{latest_msg.id}",
        )
        self._active_turn_tasks[project_id] = task
        return True

    async def send_message(
        self,
        project_id: int,
        content: str,
        *,
        preferred_engine: AgentEngine | None = None,
    ) -> AgentMessage | None:
        """於指定項目發送使用者訊息，執行技術協調回覆並透過事件匯流排推送串流事件。"""
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("訊息內容不可為空白")

        project = await self._store.get_project(project_id)
        if project is None:
            raise LookupError(f"找不到項目 #{project_id}")
        if project.status == "archived":
            raise ValueError("此項目已封存，請先取消封存後再繼續對話")

        # 歷史項目續聊：若原狀態為 completed / failed，自動重開為 active
        if project.status in ("completed", "failed"):
            reopened = await self._store.touch_project_active(
                project_id,
                reopen_if_finished=True,
            )
            if reopened is not None:
                project = reopened
                await self._store.add_message(
                    project_id,
                    role="system",
                    content="已自動重新開啟此歷史項目，將依先前紀錄接續處理。",
                )

        return await self._execute_turn_locked(
            project_id,
            preferred_engine=preferred_engine,
            user_content_to_append=cleaned,
        )

    async def _execute_turn_locked(
        self,
        project_id: int,
        *,
        preferred_engine: AgentEngine | None = None,
        user_content_to_append: str | None = None,
    ) -> AgentMessage | None:
        """在項目鎖保護下執行一輪技術協調（支援直接沿用已寫入的初始 user 訊息）。"""
        lock = self._get_project_lock(project_id)
        async with lock:
            current_task = asyncio.current_task()
            if current_task is not None:
                self._active_turn_tasks[project_id] = current_task

            try:
                # 寫入本輪使用者原話（自動觸發既定初始訊息時為 None，避免重複寫入）
                if user_content_to_append is not None:
                    await self._store.add_message(
                        project_id,
                        role="user",
                        content=user_content_to_append,
                    )

                if not self._orchestrator.has_llm:
                    msg = "尚未設定有效的 LLM Provider，無法執行技術協調對話"
                    self._publish(
                        AgentEvent.error(project_id, msg, code="llm_unconfigured")
                    )
                    return None

                # 載入第 3.2 節組裝順序所需之脈絡（Bridge 離線時 project_docs 自動降級為空）
                latest_project = await self._store.get_project(project_id)
                assert latest_project is not None
                project_docs = await self._bridge.get_project_docs(cwd=latest_project.cwd)
                notes = await self._store.list_applicable_notes(latest_project.cwd)
                recent_messages = await self._store.get_unsummarized_messages(
                    project_id,
                    summarized_up_to_id=latest_project.summarized_up_to_id,
                    limit=20,
                )
                recent_jobs = await self._store.list_jobs(project_id, limit=10)

                async def _on_chunk(delta: str) -> None:
                    self._publish(AgentEvent.chunk(project_id, delta))

                async def _tool_executor(call: ToolCall) -> ToolResult:
                    return await self._execute_orchestrator_tool(
                        project_id=project_id,
                        call=call,
                        preferred_engine=preferred_engine,
                    )

                turn_result = await self._orchestrator.run_turn(
                    project=latest_project,
                    recent_messages=recent_messages,
                    project_docs=project_docs,
                    notes=notes,
                    recent_jobs=recent_jobs,
                    tool_executor=_tool_executor,
                    on_chunk=_on_chunk,
                    preferred_engine=preferred_engine,
                )

                reply_msg = await self._store.add_message(
                    project_id,
                    role="orchestrator",
                    content=turn_result.reply_text,
                    meta={"tool_calls_count": turn_result.tool_calls_count},
                )

                refreshed = await self._store.get_project(project_id)
                assert refreshed is not None
                self._publish(
                    AgentEvent.done(
                        project_id,
                        project_status=refreshed.status,
                        message_id=reply_msg.id,
                        content=turn_result.reply_text,
                    )
                )

                # 檢查是否達背景摘要更新門檻
                unsummarized_cnt = await self._store.count_unsummarized_messages(
                    project_id,
                    summarized_up_to_id=refreshed.summarized_up_to_id,
                )
                if unsummarized_cnt >= self._summary_trigger_messages:
                    self._track_background_task(
                        self.refresh_project_summaries(project_id),
                        name=f"agent_summary_p{project_id}",
                    )

                return reply_msg
            except asyncio.CancelledError:
                self._publish(
                    AgentEvent.error(
                        project_id,
                        "已中斷本輪協調回覆",
                        code="cancelled",
                    )
                )
                raise
            except Exception as exc:
                logger.exception("AgentHost 執行項目 #%s 協調回合失敗", project_id)
                self._publish(
                    AgentEvent.error(
                        project_id,
                        f"技術協調層發生錯誤：{exc}",
                        code="orchestrator_error",
                    )
                )
                return None
            finally:
                if self._active_turn_tasks.get(project_id) is asyncio.current_task():
                    self._active_turn_tasks.pop(project_id, None)

    async def stream_message(
        self,
        project_id: int,
        content: str,
        *,
        preferred_engine: AgentEngine | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """便利非同步產生器：發送訊息並依序產出本輪所有 `AgentEvent`（同時廣播給訂閱者）。"""
        # 先做前置參數與項目存在檢查，讓錯誤同步拋給呼叫端
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("訊息內容不可為空白")
        project = await self._store.get_project(project_id)
        if project is None:
            raise LookupError(f"找不到項目 #{project_id}")
        if project.status == "archived":
            raise ValueError("此項目已封存，請先取消封存後再繼續對話")

        sentinel: Any = object()
        local_queue: asyncio.Queue[Any] = asyncio.Queue()

        async with self.subscribe(project_id) as sub_queue:
            async def _pump() -> None:
                while True:
                    ev = await sub_queue.get()
                    await local_queue.put(ev)

            pump_task = asyncio.create_task(_pump())

            async def _runner() -> None:
                try:
                    await self.send_message(
                        project_id,
                        cleaned,
                        preferred_engine=preferred_engine,
                    )
                finally:
                    # 確保訂閱佇列中的事件皆已轉入 local_queue 再送出結束哨兵
                    while not sub_queue.empty():
                        with suppress(asyncio.QueueEmpty):
                            await local_queue.put(sub_queue.get_nowait())
                    await local_queue.put(sentinel)

            run_task = asyncio.create_task(_runner())
            try:
                while True:
                    item = await local_queue.get()
                    if item is sentinel:
                        break
                    yield item
            finally:
                pump_task.cancel()
                with suppress(asyncio.CancelledError):
                    await pump_task
                if not run_task.done():
                    run_task.cancel()
                with suppress(asyncio.CancelledError):
                    await run_task

    async def cancel_project_turn(self, project_id: int) -> bool:
        """中斷指定項目正在串流的協調回覆，並中止該項目執行中的任務。"""
        cancelled_any = False
        active_task = self._active_turn_tasks.get(project_id)
        if active_task is not None and not active_task.done():
            active_task.cancel()
            cancelled_any = True

        active_jobs = await self._store.list_jobs(
            project_id,
            statuses=("running", "blocked", "queued"),
            limit=20,
        )
        for job in active_jobs:
            await self.cancel_job(job.id)
            cancelled_any = True
        return cancelled_any

    # ------------------------------------------------------------------
    # 協調層內部工具執行與雙層審批核心
    # ------------------------------------------------------------------

    async def _execute_orchestrator_tool(
        self,
        *,
        project_id: int,
        call: ToolCall,
        preferred_engine: AgentEngine | None = None,
    ) -> ToolResult:
        """執行協調 LLM 呼叫的內部 Herdr 工具並回傳 JSON 字串結果。"""
        args = call.arguments or {}
        try:
            if call.name == "dispatch_agent_job":
                raw_engine = str(
                    args.get("engine") or preferred_engine or "codex"
                ).strip().lower()
                engine: AgentEngine = (
                    raw_engine  # type: ignore[assignment]
                    if raw_engine in ("codex", "pi", "agy", "herdr_cmd")
                    else "codex"
                )
                prompt_text = str(args.get("prompt") or "").strip()
                command_preview = str(args.get("command_preview") or "").strip()
                summary_zh = str(args.get("summary_zh") or "").strip()
                if not prompt_text:
                    return ToolResult(
                        call_id=call.id,
                        name=call.name,
                        output=json.dumps(
                            {"ok": False, "error": "缺少必要的 prompt 參數"},
                            ensure_ascii=False,
                        ),
                        is_error=True,
                    )

                job = await self.dispatch_job(
                    project_id,
                    engine=engine,
                    prompt_text=prompt_text,
                    command_preview=command_preview,
                    summary_zh=summary_zh,
                )
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps(
                        {
                            "ok": job.status != "failed",
                            "job_id": job.id,
                            "engine": job.engine,
                            "status": job.status,
                            "pane_id": job.pane_id,
                            "risk_reason": job.risk_reason,
                            "error_message": job.error_message,
                        },
                        ensure_ascii=False,
                    ),
                    is_error=job.status == "failed",
                )

            if call.name == "check_job_status":
                job_id_raw = args.get("job_id")
                target_job: AgentJob | None = None
                if job_id_raw is not None:
                    target_job = await self._store.get_job(int(job_id_raw))
                    if target_job is not None and target_job.project_id != project_id:
                        target_job = None
                else:
                    jobs = await self._store.list_jobs(project_id, limit=1)
                    target_job = jobs[0] if jobs else None

                if target_job is None:
                    return ToolResult(
                        call_id=call.id,
                        name=call.name,
                        output=json.dumps(
                            {"ok": False, "error": "本項目目前尚無符合條件的任務"},
                            ensure_ascii=False,
                        ),
                    )

                tail_text = ""
                if target_job.pane_id and target_job.status in ("running", "blocked"):
                    try:
                        pane_st = await self._bridge.get_pane_status(target_job.pane_id)
                        tail_text = pane_st.tail_text[:1000]
                        await self._reconcile_pane_status(target_job, pane_st)
                        refreshed_job = await self._store.get_job(target_job.id)
                        if refreshed_job is not None:
                            target_job = refreshed_job
                    except HerdrBridgeError as exc:
                        tail_text = f"（無法向 Bridge 查詢即時窗格：{exc}）"

                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps(
                        {
                            "ok": True,
                            "job_id": target_job.id,
                            "engine": target_job.engine,
                            "status": target_job.status,
                            "pane_id": target_job.pane_id,
                            "risk_reason": target_job.risk_reason,
                            "result_summary": target_job.result_summary or tail_text,
                            "error_message": target_job.error_message,
                        },
                        ensure_ascii=False,
                    ),
                )

            if call.name == "cancel_agent_job":
                job_id_val = int(args.get("job_id"))
                existing = await self._store.get_job(job_id_val)
                if existing is None or existing.project_id != project_id:
                    return ToolResult(
                        call_id=call.id,
                        name=call.name,
                        output=json.dumps(
                            {"ok": False, "error": f"找不到本項目的任務 #{job_id_val}"},
                            ensure_ascii=False,
                        ),
                        is_error=True,
                    )
                cancelled = await self.cancel_job(job_id_val)
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps(
                        {"ok": True, "job_id": cancelled.id, "status": cancelled.status},
                        ensure_ascii=False,
                    ),
                )

            if call.name == "get_project_context":
                detail = await self.get_project_detail(project_id, jobs_limit=5)
                if detail is None:
                    return ToolResult(
                        call_id=call.id,
                        name=call.name,
                        output=json.dumps({"ok": False, "error": "找不到項目"}, ensure_ascii=False),
                        is_error=True,
                    )
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps(
                        {
                            "ok": True,
                            "project_id": detail.project.id,
                            "title": detail.project.title,
                            "status": detail.project.status,
                            "cwd": detail.project.cwd,
                            "workspace_id": detail.project.herdr_workspace_id,
                            "active_panes": detail.project.active_panes,
                            "herdr_alive": detail.herdr_alive,
                            "recent_jobs": [
                                {
                                    "job_id": j.id,
                                    "engine": j.engine,
                                    "status": j.status,
                                    "risk_reason": j.risk_reason,
                                }
                                for j in detail.recent_jobs
                            ],
                        },
                        ensure_ascii=False,
                    ),
                )

            return ToolResult(
                call_id=call.id,
                name=call.name,
                output=json.dumps(
                    {"ok": False, "error": f"不支援的內部工具：{call.name}"},
                    ensure_ascii=False,
                ),
                is_error=True,
            )
        except Exception as exc:
            return ToolResult(
                call_id=call.id,
                name=call.name,
                output=json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
                is_error=True,
            )

    async def dispatch_job(
        self,
        project_id: int,
        *,
        engine: AgentEngine,
        prompt_text: str,
        command_preview: str = "",
        summary_zh: str = "",
    ) -> AgentJob:
        """派送單次任務給底層引擎（內建第一層白名單與高風險預審閘道）。"""
        project = await self._store.get_project(project_id)
        if project is None:
            raise LookupError(f"找不到項目 #{project_id}")

        check = self._guardrails.check_dispatch(
            cwd=project.cwd,
            prompt_text=prompt_text,
            command_preview=command_preview,
        )
        if not check.allowed:
            raise ValueError(check.risk_reason)

        # 第一層高風險預攔截：未獲核准前絕不呼叫 Bridge
        if check.requires_approval:
            snippet = (command_preview or prompt_text).strip()[:600]
            job = await self._store.create_job(
                project_id,
                engine=engine,
                prompt_text=prompt_text,
                status="awaiting_approval",
                risk_reason=check.risk_reason,
                approval_payload={
                    "kind": "high_risk",
                    "risk_category": check.risk_category,
                    "matched_pattern": check.matched_pattern,
                    "snippet": snippet,
                    "suggested_actions": ["approved", "rejected"],
                },
            )
            await self._store.add_message(
                project_id,
                role="system",
                engine=engine,
                content=f"任務 #{job.id} 命中高風險保護規則，已暫停派送等待核准：{check.risk_reason}",
                meta={"job_id": job.id, "kind": "high_risk"},
            )
            self._publish(
                AgentEvent.job_update(
                    project_id,
                    job_id=job.id,
                    engine=engine,
                    status="awaiting_approval",
                    summary=summary_zh or check.risk_reason,
                    workspace_id=project.herdr_workspace_id,
                )
            )
            self._publish(
                AgentEvent.approval_request(
                    project_id,
                    job_id=job.id,
                    kind="high_risk",
                    engine=engine,
                    reason=check.risk_reason,
                    snippet=snippet,
                    workspace_id=project.herdr_workspace_id,
                    pane_id=None,
                    suggested_actions=["approved", "rejected"],
                )
            )
            return job

        # 白名單目錄內常規改扣／測試：免預審直接建立並派送
        job = await self._store.create_job(
            project_id,
            engine=engine,
            prompt_text=prompt_text,
            status="queued",
        )
        return await self._execute_bridge_dispatch_for_job(
            project=project,
            job=job,
            summary_zh=summary_zh,
        )

    async def _ensure_workspace_for_project(
        self,
        project: AgentProject,
    ) -> tuple[AgentProject, str, bool]:
        """確保項目擁有存活的 Herdr Workspace（活著復用，已回收或重啟後自動重建）。"""
        resp = await self._bridge.ensure_workspace(
            project_id=project.id,
            label=f"proj-{project.id}",
            cwd=project.cwd,
            existing_workspace_id=project.herdr_workspace_id,
        )
        if not resp.reused:
            # Workspace 屬新建或重建：清除舊 pane 綁定
            updated = await self._store.set_workspace_binding(
                project.id,
                workspace_id=resp.workspace_id,
                active_panes={},
            )
            assert updated is not None
            return updated, resp.workspace_id, False

        if project.herdr_workspace_id != resp.workspace_id:
            updated = await self._store.set_workspace_binding(
                project.id,
                workspace_id=resp.workspace_id,
            )
            assert updated is not None
            return updated, resp.workspace_id, True
        return project, resp.workspace_id, True

    async def _execute_bridge_dispatch_for_job(
        self,
        *,
        project: AgentProject,
        job: AgentJob,
        extra_note: str = "",
        summary_zh: str = "",
    ) -> AgentJob:
        """實際呼叫 Herdr Bridge 建立／復用 Workspace 並派送任務（Bridge 離線時優雅降級）。"""
        try:
            project, workspace_id, ws_reused = await self._ensure_workspace_for_project(
                project
            )
            existing_pane_id = project.active_panes.get(job.engine) if ws_reused else None

            raw_prompt = job.prompt_text
            if extra_note.strip():
                raw_prompt = f"{raw_prompt}\n\n[使用者核准補充指示]\n{extra_note.strip()}"

            # 若為新開窗格或剛重建的 Workspace，自動由 agent.db 注入脈絡防失憶
            if existing_pane_id is None:
                notes = await self._store.list_applicable_notes(project.cwd)
                recent_msgs = await self._store.get_unsummarized_messages(
                    project.id,
                    summarized_up_to_id=project.summarized_up_to_id,
                    limit=10,
                )
                dispatch_prompt = self._orchestrator.build_worker_handoff_prompt(
                    project=project,
                    raw_prompt=raw_prompt,
                    notes=notes,
                    recent_messages=recent_msgs,
                    is_rebuilt_workspace=not ws_reused and bool(project.tech_summary or recent_msgs),
                )
            else:
                dispatch_prompt = raw_prompt

            dispatch_resp = await self._bridge.dispatch_pane(
                workspace_id=workspace_id,
                engine=job.engine,
                prompt=dispatch_prompt,
                cwd=project.cwd,
                pane_id=existing_pane_id,
            )
        except HerdrBridgeError as exc:
            error_text = f"Herdr Bridge 無法派送任務：{exc}"
            failed_job = await self._store.transition_job(
                job.id,
                status="failed",
                error_message=error_text,
            )
            assert failed_job is not None
            await self._store.add_message(
                project.id,
                role="system",
                engine=job.engine,
                content=error_text,
                meta={"job_id": job.id, "bridge_offline": exc.is_offline},
            )
            self._publish(
                AgentEvent.job_update(
                    project.id,
                    job_id=failed_job.id,
                    engine=failed_job.engine,
                    status="failed",
                    summary=error_text,
                    workspace_id=project.herdr_workspace_id,
                )
            )
            self._publish(
                AgentEvent.error(
                    project.id,
                    error_text,
                    code="bridge_offline" if exc.is_offline else "bridge_error",
                )
            )
            return failed_job

        # 記錄活 pane 映射與任務執行狀態
        updated_panes = dict(project.active_panes)
        updated_panes[job.engine] = dispatch_resp.pane_id
        await self._store.set_workspace_binding(
            project.id,
            workspace_id=workspace_id,
            active_panes=updated_panes,
        )
        running_job = await self._store.transition_job(
            job.id,
            status="running",
            pane_id=dispatch_resp.pane_id,
        )
        assert running_job is not None
        self._publish(
            AgentEvent.job_update(
                project.id,
                job_id=running_job.id,
                engine=running_job.engine,
                status="running",
                summary=summary_zh or f"已派送給 {running_job.engine} 執行中",
                pane_id=running_job.pane_id,
                workspace_id=workspace_id,
            )
        )
        return running_job

    # ------------------------------------------------------------------
    # 任務審批決策與中止（對齊第 5.3、6.1 節）
    # ------------------------------------------------------------------

    async def get_job(self, job_id: int) -> AgentJob | None:
        """查詢單筆任務紀錄。"""
        return await self._store.get_job(job_id)

    async def submit_job_decision(
        self,
        job_id: int,
        *,
        decision: ApprovalDecision,
        note: str = "",
    ) -> AgentJob:
        """處理網頁審批決策（同時支援第一層 `awaiting_approval` 與第二層 `blocked`）。"""
        job = await self._store.get_job(job_id)
        if job is None:
            raise LookupError(f"找不到任務 #{job_id}")
        project = await self._store.get_project(job.project_id)
        if project is None:
            raise LookupError(f"找不到任務所屬項目 #{job.project_id}")

        cleaned_note = note.strip()

        # 第一層：高風險預審（尚未派送 Bridge）
        if job.status == "awaiting_approval":
            if decision == "rejected":
                cancelled = await self._store.transition_job(
                    job.id,
                    status="cancelled",
                    approval_decision="rejected",
                    approval_note=cleaned_note,
                )
                assert cancelled is not None
                await self._store.add_message(
                    project.id,
                    role="system",
                    engine=job.engine,
                    content=(
                        f"使用者已拒絕高風險任務 #{job.id}。"
                        + (f"（附註：{cleaned_note}）" if cleaned_note else "")
                    ),
                    meta={"job_id": job.id, "decision": "rejected"},
                )
                self._publish(
                    AgentEvent.job_update(
                        project.id,
                        job_id=cancelled.id,
                        engine=cancelled.engine,
                        status="cancelled",
                        summary="使用者已拒絕執行此高風險任務",
                        workspace_id=project.herdr_workspace_id,
                    )
                )
                return cancelled

            if decision == "manual_input" and not cleaned_note:
                raise ValueError("選擇補充指示（manual_input）時必須提供 note 內容")

            # 核准後先寫入決策稽核，再實際派送 Bridge
            approved_job = await self._store.transition_job(
                job.id,
                status="queued",
                approval_decision=decision,
                approval_note=cleaned_note,
            )
            assert approved_job is not None
            if cleaned_note:
                await self._store.add_message(
                    project.id,
                    role="user",
                    engine=job.engine,
                    content=f"[審批補充] {cleaned_note}",
                    meta={"job_id": job.id, "decision": decision},
                )
            return await self._execute_bridge_dispatch_for_job(
                project=project,
                job=approved_job,
                extra_note=cleaned_note,
                summary_zh="已獲人工核准，開始派送執行",
            )

        # 第二層：底層窗格執行中 `blocked` 求助
        if job.status == "blocked":
            if not job.pane_id:
                raise ValueError(f"任務 #{job.id} 缺少綁定的 pane_id，無法透傳回應")
            if decision == "manual_input" and not cleaned_note:
                raise ValueError("選擇補充一句話（manual_input）時必須提供 note 內容")

            action_map: dict[ApprovalDecision, BridgeRespondAction] = {
                "approved": "approve",
                "rejected": "reject",
                "manual_input": "input",
            }
            bridge_action = action_map[decision]

            try:
                await self._bridge.respond_pane(
                    job.pane_id,
                    action=bridge_action,
                    text=cleaned_note,
                )
            except HerdrBridgeError as exc:
                self._publish(
                    AgentEvent.error(
                        project.id,
                        f"無法將審批決策傳送至 Herdr Bridge：{exc}",
                        code="bridge_offline" if exc.is_offline else "bridge_error",
                    )
                )
                raise

            if cleaned_note:
                await self._store.add_message(
                    project.id,
                    role="user",
                    engine=job.engine,
                    content=cleaned_note,
                    meta={"job_id": job.id, "decision": decision},
                )
            else:
                label = "核准" if decision == "approved" else "拒絕"
                await self._store.add_message(
                    project.id,
                    role="system",
                    engine=job.engine,
                    content=f"已將使用者「{label}」決策透傳至窗格 {job.pane_id}。",
                    meta={"job_id": job.id, "decision": decision},
                )

            resumed = await self._store.transition_job(
                job.id,
                status="running",
                approval_decision=decision,
                approval_note=cleaned_note,
            )
            assert resumed is not None
            self._publish(
                AgentEvent.job_update(
                    project.id,
                    job_id=resumed.id,
                    engine=resumed.engine,
                    status="running",
                    summary="已送出審批回應，引擎繼續執行中",
                    pane_id=resumed.pane_id,
                    workspace_id=project.herdr_workspace_id,
                )
            )
            return resumed

        raise ValueError(f"任務 #{job.id} 目前狀態為 {job.status}，無須進行審批")

    async def cancel_job(self, job_id: int) -> AgentJob:
        """中止指定任務（若正在執行或阻塞則同步向 Bridge 送出 `cancel`）。"""
        job = await self._store.get_job(job_id)
        if job is None:
            raise LookupError(f"找不到任務 #{job_id}")
        if job.status in TERMINAL_JOB_STATUSES:
            return job

        if job.pane_id and job.status in ("running", "blocked"):
            with suppress(HerdrBridgeError):
                await self._bridge.cancel_pane(job.pane_id)

        cancelled = await self._store.transition_job(
            job.id,
            status="cancelled",
        )
        assert cancelled is not None
        project = await self._store.get_project(job.project_id)
        self._publish(
            AgentEvent.job_update(
                job.project_id,
                job_id=cancelled.id,
                engine=cancelled.engine,
                status="cancelled",
                summary="任務已中止",
                pane_id=cancelled.pane_id,
                workspace_id=project.herdr_workspace_id if project else None,
            )
        )
        return cancelled

    # ------------------------------------------------------------------
    # 背景輪詢（偵測 blocked / done）與閒置 Workspace 回收
    # ------------------------------------------------------------------

    async def poll_active_jobs_once(self) -> list[AgentEvent]:
        """執行單次執行中／阻塞任務輪詢（亦可於測試中直接呼叫）。"""
        emitted: list[AgentEvent] = []
        jobs = await self._store.list_pollable_jobs()
        for job in jobs:
            if not job.pane_id:
                continue
            try:
                pane_status = await self._bridge.get_pane_status(
                    job.pane_id,
                    tail_lines=40,
                )
            except HerdrBridgeOfflineError:
                # Bridge 離線時靜默略過本輪，等待恢復連線
                break
            except HerdrBridgeError as exc:
                logger.warning("查詢任務 #%s 窗格狀態失敗：%s", job.id, exc)
                continue

            events = await self._reconcile_pane_status(job, pane_status)
            emitted.extend(events)
        return emitted

    async def _reconcile_pane_status(
        self,
        job: AgentJob,
        pane_status: Any,
    ) -> list[AgentEvent]:
        """依 Bridge 回報的窗格狀態同步 SQLite 與推播前端事件。"""
        emitted: list[AgentEvent] = []
        project = await self._store.get_project(job.project_id)
        if project is None:
            return emitted

        st = pane_status.status
        tail_text = (pane_status.tail_text or "").strip()

        # 第二層審批：偵測底層窗格進入 blocked
        if st == "blocked" and job.status != "blocked":
            blocked_job = await self._store.transition_job(
                job.id,
                status="blocked",
                approval_payload={
                    "kind": "blocked",
                    "snippet": tail_text[:2000],
                    "suggested_actions": ["approved", "rejected", "manual_input"],
                },
            )
            assert blocked_job is not None
            await self._store.add_message(
                project.id,
                role="system",
                engine=job.engine,
                content=f"執行引擎 {job.engine}（任務 #{job.id}）目前等待確認或補充指示。",
                meta={"job_id": job.id, "kind": "blocked", "pane_id": job.pane_id},
            )
            ev_job = AgentEvent.job_update(
                project.id,
                job_id=blocked_job.id,
                engine=blocked_job.engine,
                status="blocked",
                summary="執行引擎正在等待您的確認或補充一句話",
                pane_id=blocked_job.pane_id,
                workspace_id=project.herdr_workspace_id,
            )
            ev_req = AgentEvent.approval_request(
                project.id,
                job_id=blocked_job.id,
                kind="blocked",
                engine=blocked_job.engine,
                reason=f"執行引擎 {blocked_job.engine} 卡在等待輸入階段，請核准、拒絕或補充一句話",
                snippet=tail_text[:2000],
                workspace_id=project.herdr_workspace_id,
                pane_id=blocked_job.pane_id,
                suggested_actions=["approved", "rejected", "manual_input"],
            )
            self._publish(ev_job)
            self._publish(ev_req)
            emitted.extend([ev_job, ev_req])
            return emitted

        # 若使用者透過 SSH 直接在 herdr 接管解開 blocked，自動轉回 running
        if st == "working" and job.status == "blocked":
            resumed = await self._store.transition_job(job.id, status="running")
            assert resumed is not None
            if tail_text:
                self._last_job_tails[job.id] = tail_text
            ev_job = AgentEvent.job_update(
                project.id,
                job_id=resumed.id,
                engine=resumed.engine,
                status="running",
                summary="窗格已恢復執行",
                pane_id=resumed.pane_id,
                workspace_id=project.herdr_workspace_id,
                tail_text=tail_text or None,
            )
            self._publish(ev_job)
            emitted.append(ev_job)
            return emitted

        # 執行中即時串流：當 tail_text 有新進度時推送至前端即時終端框
        if st in ("working", "unknown") and job.status == "running":
            if tail_text and self._last_job_tails.get(job.id) != tail_text:
                self._last_job_tails[job.id] = tail_text
                ev_job = AgentEvent.job_update(
                    project.id,
                    job_id=job.id,
                    engine=job.engine,
                    status="running",
                    summary=f"{job.engine} 執行中...",
                    pane_id=job.pane_id,
                    workspace_id=project.herdr_workspace_id,
                    tail_text=tail_text,
                )
                self._publish(ev_job)
                emitted.append(ev_job)
            return emitted

        # 任務完成
        if st in ("done", "idle") and job.status in ("running", "blocked"):
            self._last_job_tails.pop(job.id, None)
            summary_snippet = tail_text[-2000:] if tail_text else "任務已完成。"
            done_job = await self._store.transition_job(
                job.id,
                status="done",
                result_summary=summary_snippet,
            )
            assert done_job is not None
            await self._store.add_message(
                project.id,
                role="worker",
                engine=job.engine,
                content=summary_snippet,
                meta={
                    "job_id": job.id,
                    "pane_id": job.pane_id,
                    "job_status": "done",
                    "collapsible": True,
                },
            )
            ev_job = AgentEvent.job_update(
                project.id,
                job_id=done_job.id,
                engine=done_job.engine,
                status="done",
                summary=f"子代理 {done_job.engine}（#{done_job.id}）已完成執行",
                pane_id=done_job.pane_id,
                workspace_id=project.herdr_workspace_id,
                tail_text=summary_snippet,
            )
            self._publish(ev_job)
            emitted.append(ev_job)

            # 整理無終端雜訊的乾淨結構化成果回覆，正式推送為一則 orchestrator 訊息
            clean_summary = await self._orchestrator.summarize_worker_output(
                project=project,
                job=done_job,
                raw_tail_text=tail_text,
                failed=False,
            )
            summary_msg = await self._store.add_message(
                project.id,
                role="orchestrator",
                engine=done_job.engine,
                content=clean_summary,
                meta={
                    "job_id": done_job.id,
                    "pane_id": done_job.pane_id,
                    "kind": "worker_summary",
                },
            )
            refreshed_project = await self._store.get_project(project.id)
            ev_done = AgentEvent.done(
                project.id,
                project_status=refreshed_project.status if refreshed_project else project.status,
                message_id=summary_msg.id,
                content=clean_summary,
            )
            self._publish(ev_done)
            emitted.append(ev_done)

            # 任務完成後自動以背景便宜模型同步更新 tech_summary 與 brief_for_chat
            self._track_background_task(
                self.refresh_project_summaries(project.id),
                name=f"agent_summary_job_{job.id}",
            )
            return emitted

        # 窗格非預期結束
        if st == "exited" and job.status in ("running", "blocked"):
            self._last_job_tails.pop(job.id, None)
            raw_tail_excerpt = tail_text[-2000:] if tail_text else ""
            failed_job = await self._store.transition_job(
                job.id,
                status="failed",
                error_message="底層執行窗格已結束（exited）",
                result_summary=raw_tail_excerpt,
            )
            assert failed_job is not None
            # 清除失效 pane 參照
            panes = dict(project.active_panes)
            if panes.get(job.engine) == job.pane_id:
                panes.pop(job.engine, None)
                await self._store.set_workspace_binding(
                    project.id,
                    workspace_id=project.herdr_workspace_id,
                    active_panes=panes,
                )
            if raw_tail_excerpt:
                await self._store.add_message(
                    project.id,
                    role="worker",
                    engine=job.engine,
                    content=raw_tail_excerpt,
                    meta={
                        "job_id": job.id,
                        "pane_id": job.pane_id,
                        "job_status": "failed",
                        "collapsible": True,
                    },
                )
            ev_job = AgentEvent.job_update(
                project.id,
                job_id=failed_job.id,
                engine=failed_job.engine,
                status="failed",
                summary="底層執行窗格已結束（exited）",
                pane_id=failed_job.pane_id,
                workspace_id=project.herdr_workspace_id,
                tail_text=raw_tail_excerpt or None,
            )
            self._publish(ev_job)
            emitted.append(ev_job)

            clean_fail_summary = await self._orchestrator.summarize_worker_output(
                project=project,
                job=failed_job,
                raw_tail_text=tail_text,
                failed=True,
            )
            fail_msg = await self._store.add_message(
                project.id,
                role="orchestrator",
                engine=failed_job.engine,
                content=clean_fail_summary,
                meta={
                    "job_id": failed_job.id,
                    "pane_id": failed_job.pane_id,
                    "kind": "worker_summary",
                    "failed": True,
                },
            )
            refreshed_project = await self._store.get_project(project.id)
            ev_done = AgentEvent.done(
                project.id,
                project_status=refreshed_project.status if refreshed_project else project.status,
                message_id=fail_msg.id,
                content=clean_fail_summary,
            )
            self._publish(ev_done)
            emitted.append(ev_done)
        return emitted

    async def _recycle_project_workspace(
        self,
        project: AgentProject,
        *,
        reason: str,
    ) -> bool:
        """回收單一項目綁定的 Herdr Workspace 並清除資料庫綁定。"""
        ws_id = project.herdr_workspace_id
        if not ws_id:
            return False
        try:
            await self._bridge.close_workspace(ws_id)
        except HerdrBridgeOfflineError:
            # Bridge 離線時仍保留重試機會（封存情境除外）
            if reason != "項目封存":
                return False
        except HerdrBridgeError:
            # 若遠端 Workspace 本身已不存在（如 404），安全清除本機殘留綁定
            pass

        await self._store.clear_workspace_binding(project.id)
        await self._store.add_message(
            project.id,
            role="system",
            content=f"已回收 Herdr Workspace（{ws_id}，原因：{reason}）；後續續聊將依項目紀錄自動重建。",
            meta={"recycled_workspace_id": ws_id, "reason": reason},
        )
        return True

    async def reap_idle_workspaces(
        self,
        *,
        now: datetime | None = None,
    ) -> list[int]:
        """回收超過閒置門檻且無進行中任務的項目 Workspace，回傳已回收的 `project_id` 清單。"""
        current = now or datetime.now(timezone.utc)
        cutoff_iso = (
            current - timedelta(minutes=self._workspace_idle_minutes)
        ).isoformat(timespec="seconds")
        idle_projects = await self._store.list_idle_workspace_projects(
            idle_before_iso=cutoff_iso
        )
        reclaimed_ids: list[int] = []
        for project in idle_projects:
            if await self._recycle_project_workspace(project, reason="閒置逾時自動回收"):
                reclaimed_ids.append(project.id)
        return reclaimed_ids

    async def refresh_project_summaries(self, project_id: int) -> AgentProject | None:
        """立即呼叫背景便宜模型（`thinking_budget=0`）更新 `tech_summary` 與防 OOC `brief_for_chat`。"""
        project = await self._store.get_project(project_id)
        if project is None:
            return None
        new_messages = await self._store.get_unsummarized_messages(
            project_id,
            summarized_up_to_id=project.summarized_up_to_id,
        )
        if not new_messages:
            return project

        summary = await self._orchestrator.generate_summaries(
            project=project,
            new_messages=new_messages,
        )
        last_id = new_messages[-1].id
        return await self._store.update_project_summaries(
            project_id,
            tech_summary=summary.tech_summary,
            brief_for_chat=sanitize_brief_for_chat(
                summary.brief_for_chat,
                fallback_title=project.title,
            ),
            summarized_up_to_id=last_id,
        )

    async def _poll_loop(self) -> None:
        while self._started:
            try:
                await asyncio.sleep(self._poll_interval_seconds)
                if not self._started:
                    break
                await self.poll_active_jobs_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("AgentHost 背景任務輪詢迴圈發生未預期錯誤")

    async def _reaper_loop(self) -> None:
        while self._started:
            try:
                await asyncio.sleep(self._reaper_interval_seconds)
                if not self._started:
                    break
                await self.reap_idle_workspaces()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("AgentHost 閒置 Workspace 回收迴圈發生未預期錯誤")

    # ------------------------------------------------------------------
    # 跨項目技術備忘（agent_notes）CRUD
    # ------------------------------------------------------------------

    async def list_notes(
        self,
        *,
        scope: str | None = None,
        enabled_only: bool = False,
    ) -> list[AgentNote]:
        """列出跨項目技術備忘。"""
        return await self._store.list_notes(scope=scope, enabled_only=enabled_only)

    async def create_note(
        self,
        *,
        title: str,
        content: str,
        scope: str = "global",
        enabled: bool = True,
    ) -> AgentNote:
        """新增技術備忘（若非 `global` 則檢核 scope 位於白名單目錄內）。"""
        normalized_scope = scope.strip() or "global"
        if normalized_scope != "global":
            cwd_check = self._guardrails.check_cwd(normalized_scope)
            if not cwd_check.allowed:
                raise ValueError(cwd_check.risk_reason)
            normalized_scope = cwd_check.normalized_cwd
        return await self._store.create_note(
            title=title,
            content=content,
            scope=normalized_scope,
            enabled=enabled,
        )

    async def update_note(
        self,
        note_id: int,
        *,
        scope: str | None = None,
        title: str | None = None,
        content: str | None = None,
        enabled: bool | None = None,
    ) -> AgentNote | None:
        """更新技術備忘。"""
        normalized_scope: str | None = None
        if scope is not None:
            raw_scope = scope.strip() or "global"
            if raw_scope != "global":
                cwd_check = self._guardrails.check_cwd(raw_scope)
                if not cwd_check.allowed:
                    raise ValueError(cwd_check.risk_reason)
                normalized_scope = cwd_check.normalized_cwd
            else:
                normalized_scope = "global"
        return await self._store.update_note(
            note_id,
            scope=normalized_scope,
            title=title,
            content=content,
            enabled=enabled,
        )

    async def delete_note(self, note_id: int) -> bool:
        """刪除技術備忘。"""
        return await self._store.delete_note(note_id)

    # ------------------------------------------------------------------
    # 系統健康狀態（對齊 GET /api/agent/status）
    # ------------------------------------------------------------------

    async def get_status(self) -> AgentSystemStatus:
        """查詢 Herdr Bridge 連線狀態、可用引擎與白名單 `cwd` 清單。"""
        health = await self._bridge.check_health()
        return AgentSystemStatus(
            bridge_configured=self._bridge.is_configured,
            bridge_online=health.ok,
            herdr_alive=health.herdr_alive,
            herdr_version=health.herdr_version,
            supported_engines=list(health.supported_engines),
            allowed_cwds=self.allowed_cwds,
            error=health.error,
        )
