"""AgentHost 獨立資料模型與 WebSocket／REST 事件契約。

對齊 `docs/AGENT_HOST_SPEC.md` 第二、三、四、五、六節規範：
- 實體模型：`AgentProject`、`AgentMessage`、`AgentJob`、`AgentNote`
- 防 OOC 唯讀摘要：`ProjectBriefForChat`（嚴格白名單 5 欄位，絕不透出 log／程式碼／路徑）
- Bridge 回應與護欄檢查模型：`BridgeHealthResponse`、`GuardrailCheckResult` 等
- WebSocket 事件：`AgentEvent`（`chunk`、`job_update`、`approval_request`、`done`、`error`）與 `AgentHandoffPayload`
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ProjectStatus = Literal["open", "archived"]
ProjectLifecycle = Literal["open", "archived"]
ProjectDynamicState = Literal["needs_attention", "running", "failed", "idle"]
AgentDispatchMode = Literal["direct", "orchestrated"]
AgentLane = Literal["docker_ops", "skill_dev", "personal_agent"]
AgentMessageRole = Literal["user", "orchestrator", "worker", "system"]
AgentEngine = Literal["pi", "agy", "ops_bridge"]
JobStatus = Literal[
    "queued",
    "running",
    "blocked",
    "awaiting_approval",
    "done",
    "failed",
    "cancelled",
]
ApprovalDecision = Literal["approved", "rejected", "manual_input"]
ApprovalKind = Literal["high_risk", "blocked", "needs_human"]
AgentEventType = Literal[
    "chunk",
    "job_update",
    "approval_request",
    "done",
    "error",
]
BridgePaneStatus = Literal["working", "blocked", "done", "idle", "exited", "unknown"]

PROJECT_STATUS_LABELS_ZH: dict[str, str] = {
    "open": "進行中",
    "archived": "已封存",
}

PROJECT_DYNAMIC_STATE_LABELS_ZH: dict[ProjectDynamicState, str] = {
    "needs_attention": "待處理",
    "running": "執行中",
    "failed": "失敗",
    "idle": "閒置",
}


def compute_project_lifecycle(status: str) -> ProjectLifecycle:
    """將歷史項目狀態收斂為 open / archived 二元生命週期（completed / archived 皆收斂為 archived）。"""
    return "archived" if status in ("archived", "completed") else "open"


def compute_project_dynamic_state(latest_job_status: str | None) -> ProjectDynamicState:
    """由項目最新一筆 job 狀態即時計算動態狀態（needs_attention / running / failed / idle）。"""
    if latest_job_status in ("awaiting_approval", "blocked"):
        return "needs_attention"
    if latest_job_status in ("queued", "running"):
        return "running"
    if latest_job_status == "failed":
        return "failed"
    return "idle"

ACTIVE_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {"queued", "running", "blocked", "awaiting_approval"}
)
WAITING_APPROVAL_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {"blocked", "awaiting_approval"}
)
TERMINAL_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {"done", "failed", "cancelled"}
)


def get_project_status_label_zh(status: str) -> str:
    """將項目狀態碼轉為繁體中文狀態標籤。"""
    return PROJECT_STATUS_LABELS_ZH.get(status, status)  # type: ignore[arg-type]


class AgentProject(BaseModel):
    """單一 Agent 項目聊天室紀錄（對應 `agent_projects` 資料表）。"""

    id: int = Field(..., description="項目主鍵 ID")
    title: str = Field(..., description="項目標題")
    status: ProjectStatus = Field(default="open", description="項目二元生命週期狀態（open / archived）")
    cwd: str = Field(..., description="正規化後的白名單工作目錄")

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_legacy_status(cls, value: Any) -> ProjectStatus:
        return compute_project_lifecycle(str(value or "open"))
    source_character_id: str | None = Field(
        default=None,
        description="純紀錄由哪個日常角色轉交，絕不反寫 nyx.db",
    )
    tech_summary: str = Field(
        default="",
        description="滾動技術摘要（目標、已改檔案、待辦，供續聊與換手注入）",
    )
    brief_for_chat: str = Field(
        default="",
        description="1~2 句無技術細節的白話摘要（專供日常角色防 OOC 唯讀查詢）",
    )
    summarized_up_to_id: int = Field(
        default=0,
        ge=0,
        description="已納入摘要的最新 agent_messages.id 游標",
    )
    last_active_at: str = Field(..., description="最後活躍時間（ISO-8601 UTC）")
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")
    updated_at: str = Field(..., description="最後更新時間（ISO-8601 UTC）")
    dynamic_state: ProjectDynamicState = Field(
        default="idle",
        description="由最新 job 即時計算之動態狀態（needs_attention / running / failed / idle）",
    )

    @property
    def lifecycle(self) -> ProjectLifecycle:
        """取得收斂後的二元生命週期（open / archived）。"""
        return compute_project_lifecycle(self.status)

    @property
    def status_label_zh(self) -> str:
        """取得繁體中文項目狀態標籤。"""
        return get_project_status_label_zh(self.status)

    @property
    def dynamic_state_label_zh(self) -> str:
        """取得繁體中文動態狀態標籤。"""
        return PROJECT_DYNAMIC_STATE_LABELS_ZH.get(self.dynamic_state, self.dynamic_state)

    def to_api_dict(self) -> dict[str, Any]:
        """序列化為 REST API 回傳字典（含 lifecycle 與即時計算之 dynamic_state）。"""
        data = self.model_dump()
        data["lifecycle"] = self.lifecycle
        data["status_label_zh"] = self.status_label_zh
        data["dynamic_state"] = self.dynamic_state
        data["dynamic_state_label_zh"] = self.dynamic_state_label_zh
        return data


class ProjectBriefForChat(BaseModel):
    """日常角色唯讀進度摘要模型（防 OOC 硬護欄，嚴格僅含 5 個白名單欄位）。"""

    project_id: int = Field(..., description="項目主鍵 ID")
    title: str = Field(..., description="項目標題")
    status_label_zh: str = Field(..., description="繁體中文狀態標籤")
    brief_for_chat: str = Field(..., description="1~2 句無技術細節的白話進度摘要")
    updated_at: str = Field(..., description="最後更新時間（ISO-8601 UTC）")


class AgentMessage(BaseModel):
    """項目聊天室單則對話或系統事件紀錄（對應 `agent_messages` 資料表）。"""

    id: int = Field(..., description="訊息主鍵 ID")
    project_id: int = Field(..., description="所屬項目 ID")
    role: AgentMessageRole = Field(..., description="訊息角色（user / orchestrator / worker / system）")
    engine: AgentEngine | None = Field(default=None, description="關聯執行引擎（若有）")
    content: str = Field(..., description="訊息內容")
    meta: dict[str, Any] = Field(
        default_factory=dict,
        description="附加中繼資料（例如 job_id、exit_code 等）",
    )
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")


class AgentJob(BaseModel):
    """單次派工與審批稽核紀錄（對應 `agent_jobs` 資料表）。"""

    id: int = Field(..., description="任務主鍵 ID")
    project_id: int = Field(..., description="所屬項目 ID")
    engine: AgentEngine = Field(..., description="執行引擎（pi / agy / ops_bridge）")
    pane_id: str | None = Field(default=None, description="選填執行識別碼（向下相容保留欄位）")
    prompt_text: str = Field(..., description="派送給執行引擎的指令或任務描述")
    status: JobStatus = Field(default="queued", description="任務狀態")
    risk_reason: str = Field(default="", description="觸發高風險預攔截時的白話原因")
    approval_payload: dict[str, Any] = Field(
        default_factory=dict,
        description="審批卡片補充資訊（kind / snippet / suggested_actions 等）",
    )
    approval_decision: ApprovalDecision | None = Field(
        default=None,
        description="使用者審批決策（approved / rejected / manual_input）",
    )
    approval_note: str = Field(default="", description="使用者審批時附帶的補句說明")
    approved_at: str | None = Field(default=None, description="審批時間（ISO-8601 UTC）")
    result_summary: str = Field(default="", description="任務完成後的精簡結果摘要")
    error_message: str = Field(default="", description="任務失敗時的錯誤說明")
    started_at: str | None = Field(default=None, description="開始執行時間（ISO-8601 UTC）")
    finished_at: str | None = Field(default=None, description="結束時間（ISO-8601 UTC）")
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")


class AgentNote(BaseModel):
    """跨項目輕量技術備忘（對應 `agent_notes` 資料表）。"""

    id: int = Field(..., description="備忘主鍵 ID")
    scope: str = Field(
        default="global",
        description="作用範圍：'global' 或正規化後的白名單 cwd 路徑",
    )
    title: str = Field(..., description="備忘標題")
    content: str = Field(..., description="備忘內容")
    enabled: bool = Field(default=True, description="是否啟用注入")
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")
    updated_at: str = Field(..., description="最後更新時間（ISO-8601 UTC）")


class ProjectDetail(BaseModel):
    """單一項目詳情（供 `GET /api/agent/projects/{project_id}` 使用）。"""

    project: AgentProject
    recent_jobs: list[AgentJob] = Field(default_factory=list)
    ops_bridge_alive: bool = False
    dual_engine_ready: bool = False

    def to_api_dict(self) -> dict[str, Any]:
        """序列化為 REST API 回應字典。"""
        return {
            "project": self.project.to_api_dict(),
            "recent_jobs": [job.model_dump() for job in self.recent_jobs],
            "ops_bridge_alive": self.ops_bridge_alive,
            "dual_engine_ready": self.dual_engine_ready,
        }


class AgentSystemStatus(BaseModel):
    """AgentHost 雙引擎與 Host Ops Bridge 整體健康狀態（供 `GET /api/agent/status` 使用）。"""

    bridge_configured: bool = False
    bridge_online: bool = False
    ops_bridge_alive: bool = False
    dual_engine_enabled: bool = False
    bridge_mode: str = "disabled"
    supported_engines: list[str] = Field(default_factory=list)
    allowed_cwds: list[str] = Field(default_factory=list)
    error: str | None = None


class AgentHandoffPayload(BaseModel):
    """日常聊天室 `WS /ws/chat/{character_id}` 的 `agent_handoff` 卡片事件。"""

    type: Literal["agent_handoff"] = "agent_handoff"
    project_id: int
    title: str
    cwd: str
    summary: str


class AgentEvent(BaseModel):
    """項目聊天室 `WS /ws/agent/{project_id}` 統一下行事件模型。"""

    type: AgentEventType
    project_id: int
    # chunk 欄位
    text: str | None = None
    # job_update / approval_request 共用欄位
    job_id: int | None = None
    engine: AgentEngine | None = None
    status: JobStatus | None = None
    summary: str | None = None
    tail_text: str | None = None
    # approval_request 專用欄位
    kind: ApprovalKind | None = None
    reason: str | None = None
    snippet: str | None = None
    workspace_id: str | None = None
    pane_id: str | None = None
    handoff_url: str | None = None
    suggested_actions: list[ApprovalDecision] | None = None
    # done 專用欄位
    project_status: ProjectStatus | None = None
    status_label_zh: str | None = None
    dynamic_state: ProjectDynamicState | None = None
    dynamic_state_label_zh: str | None = None
    message_id: int | None = None
    content: str | None = None
    meta: dict[str, Any] | None = None
    created_at: str | None = None
    # error 專用欄位
    message: str | None = None
    code: str | None = None

    @classmethod
    def chunk(cls, project_id: int, text: str) -> AgentEvent:
        """建立協調層文字串流片段事件。"""
        return cls(type="chunk", project_id=project_id, text=text)

    @classmethod
    def job_update(
        cls,
        project_id: int,
        *,
        job_id: int,
        engine: AgentEngine,
        status: JobStatus,
        summary: str = "",
        pane_id: str | None = None,
        workspace_id: str | None = None,
        tail_text: str | None = None,
    ) -> AgentEvent:
        """建立派工狀態更新事件（可選附帶即時終端輸出 `tail_text`）。"""
        return cls(
            type="job_update",
            project_id=project_id,
            job_id=job_id,
            engine=engine,
            status=status,
            summary=summary,
            pane_id=pane_id,
            workspace_id=workspace_id,
            tail_text=tail_text,
        )

    @classmethod
    def approval_request(
        cls,
        project_id: int,
        *,
        job_id: int,
        kind: ApprovalKind,
        engine: AgentEngine,
        reason: str,
        snippet: str = "",
        workspace_id: str | None = None,
        pane_id: str | None = None,
        handoff_url: str | None = None,
        suggested_actions: list[ApprovalDecision] | None = None,
    ) -> AgentEvent:
        """建立雙層審批請求卡片事件（支援 Phase 4 預留之 `needs_human` + `handoff_url`）。"""
        actions: list[ApprovalDecision] = (
            list(suggested_actions)
            if suggested_actions is not None
            else (
                ["approved", "rejected"]
                if kind == "high_risk"
                else ["approved", "rejected", "manual_input"]
            )
        )
        return cls(
            type="approval_request",
            project_id=project_id,
            job_id=job_id,
            kind=kind,
            engine=engine,
            reason=reason,
            snippet=snippet,
            workspace_id=workspace_id,
            pane_id=pane_id,
            handoff_url=handoff_url,
            suggested_actions=actions,
        )

    @classmethod
    def done(
        cls,
        project_id: int,
        *,
        project_status: ProjectStatus,
        dynamic_state: ProjectDynamicState | None = None,
        message_id: int | None = None,
        content: str = "",
        engine: AgentEngine | None = None,
        meta: dict[str, Any] | None = None,
        created_at: str | None = None,
    ) -> AgentEvent:
        """建立本輪回覆／派工完成事件（同步推送 dynamic_state 與訊息 meta 以確保即時與刷新後 UI 完全一致）。"""
        dyn_label = (
            PROJECT_DYNAMIC_STATE_LABELS_ZH.get(dynamic_state, dynamic_state)
            if dynamic_state
            else None
        )
        return cls(
            type="done",
            project_id=project_id,
            project_status=project_status,
            status_label_zh=get_project_status_label_zh(project_status),
            dynamic_state=dynamic_state,
            dynamic_state_label_zh=dyn_label,
            message_id=message_id,
            content=content,
            engine=engine,
            meta=dict(meta) if isinstance(meta, dict) else None,
            created_at=created_at,
        )

    @classmethod
    def error(
        cls,
        project_id: int,
        message: str,
        *,
        code: str = "agent_error",
    ) -> AgentEvent:
        """建立優雅錯誤通知事件。"""
        return cls(
            type="error",
            project_id=project_id,
            message=message,
            code=code,
        )

    def to_ws_dict(self) -> dict[str, Any]:
        """轉為精簡的 WebSocket JSON 字典（依事件類型僅輸出對應欄位）。"""
        if self.type == "chunk":
            return {
                "type": "chunk",
                "project_id": self.project_id,
                "text": self.text or "",
            }
        if self.type == "job_update":
            return {
                "type": "job_update",
                "project_id": self.project_id,
                "job_id": self.job_id,
                "engine": self.engine,
                "status": self.status,
                "summary": self.summary or "",
                "pane_id": self.pane_id,
                "workspace_id": self.workspace_id,
            }
        if self.type == "approval_request":
            return {
                "type": "approval_request",
                "project_id": self.project_id,
                "job_id": self.job_id,
                "kind": self.kind,
                "engine": self.engine,
                "reason": self.reason or "",
                "snippet": self.snippet or "",
                "workspace_id": self.workspace_id,
                "pane_id": self.pane_id,
                "suggested_actions": list(self.suggested_actions or []),
                "handoff_url": self.handoff_url,
            }
        if self.type == "done":
            out: dict[str, Any] = {
                "type": "done",
                "project_id": self.project_id,
                "project_status": self.project_status,
                "status_label_zh": self.status_label_zh
                or (
                    get_project_status_label_zh(self.project_status)
                    if self.project_status
                    else ""
                ),
                "dynamic_state": self.dynamic_state,
                "dynamic_state_label_zh": self.dynamic_state_label_zh
                or (
                    PROJECT_DYNAMIC_STATE_LABELS_ZH.get(self.dynamic_state, self.dynamic_state)
                    if self.dynamic_state
                    else ""
                ),
                "message_id": self.message_id,
                "content": self.content or "",
            }
            if self.engine is not None:
                out["engine"] = self.engine
            if self.meta is not None:
                out["meta"] = self.meta
            if self.created_at is not None:
                out["created_at"] = self.created_at
            return out
        return {
            "type": "error",
            "project_id": self.project_id,
            "message": self.message or "",
            "code": self.code or "agent_error",
        }


class GuardrailCheckResult(BaseModel):
    """白名單目錄與高風險指令預審檢查結果。"""

    allowed: bool = Field(..., description="是否通過白名單與安全規則（False 表示應直接拒絕，例如 cwd 不在白名單）")
    requires_approval: bool = Field(
        default=False,
        description="是否命中第一層高風險規則，須鎖定為 awaiting_approval 待使用者核准",
    )
    risk_category: str = Field(default="", description="命中的高風險分類名稱")
    risk_reason: str = Field(default="", description="提供給使用者的白話攔截原因")
    matched_pattern: str = Field(default="", description="命中的規則名稱或關鍵片段")
    normalized_cwd: str = Field(default="", description="正規化後的工作目錄路徑")
