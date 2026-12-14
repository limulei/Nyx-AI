"""AgentHost 權威控制面（雙引擎 `ops-pi` + `AGY CLI` 與 `Host Ops Bridge`）。

整合 `AgentDatabase`、`AgentStore`、`AgentGuardrails`、`AgentOrchestrator`、`DualEngineDispatcher` 與 `OpsBridgeClient`，
提供完整功能：
- 獨立 `data/agent.db`（與日常伴侶記憶 `data/nyx.db` 徹底物理分檔隔離）
- 白名單 `cwd` 驗證與高風險指令預審（`awaiting_approval` 鎖定，經網頁互動審批卡片核准後執行）
- 雙引擎直通模式（三層宣告式路由 `L1/L2/L3`、防 OOC 3 行摘要回寫）與受控 Docker 維運控制面
- 非同步事件匯流排與即時串流推送（`chunk` / `job_update` / `approval_request` / `done` / `error`）
- 日常角色邊界交接（`handoff_from_chat`）與防 OOC 唯讀進度摘要（`list_projects_brief_for_chat`）
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import Any

from nyx.agent.database import AgentDatabase
from nyx.agent.event_translator import translate_to_three_lines
from nyx.agent.guardrails import AgentGuardrails
from nyx.agent.models import (
    AgentDispatchMode,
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
    build_ops_docker_tools,
    sanitize_brief_for_chat,
)
from nyx.agent.routing_policy import ThreeTierRouter, load_routing_policy
from nyx.agent.runners import DualEngineDispatcher
from nyx.agent.store import AgentStore
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ToolCall, ToolResult
from nyx.ops.client import OpsBridgeClient, OpsBridgeError
from nyx.ops.diun import DiunUpdateStore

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
        allowed_cwds: str | Sequence[str | Path] = (),
        summary_trigger_messages: int = DEFAULT_SUMMARY_TRIGGER_MESSAGES,
        custom_high_risk_patterns: Sequence[str] = (),
        ops_bridge: OpsBridgeClient | None = None,
        diun_store: DiunUpdateStore | None = None,
        protected_containers: Sequence[str] = (),
        dual_dispatcher: DualEngineDispatcher | None = None,
        routing_policy_path: Path | str | None = None,
    ) -> None:
        self._db = AgentDatabase(db_path)
        self._store = AgentStore(self._db)
        self._guardrails = AgentGuardrails(
            allowed_cwds=allowed_cwds,
            custom_patterns=custom_high_risk_patterns,
        )
        self._orchestrator = AgentOrchestrator(
            llm_provider=llm_provider,
            bg_llm_provider=bg_llm_provider,
        )
        self._dual_dispatcher: DualEngineDispatcher | None = dual_dispatcher
        if dual_dispatcher is not None:
            self._router: ThreeTierRouter = dual_dispatcher.router
        else:
            self._router = ThreeTierRouter(
                load_routing_policy(routing_policy_path),
                classifier_llm=bg_llm_provider,
            )
        self._ops_bridge: OpsBridgeClient | None = ops_bridge
        self._diun_store: DiunUpdateStore | None = diun_store
        self._protected_containers: tuple[str, ...] = tuple(
            str(c).strip() for c in protected_containers if str(c).strip()
        )
        self._ops_docker_tools = build_ops_docker_tools()
        self._ops_services_cache: list[str] = []
        self._summary_trigger_messages = max(2, int(summary_trigger_messages))

        self._started = False
        self._subscribers: dict[int, set[asyncio.Queue[AgentEvent]]] = {}
        self._project_locks: dict[int, asyncio.Lock] = {}
        self._active_turn_tasks: dict[int, asyncio.Task[Any]] = {}
        self._auto_triggered_message_ids: set[int] = set()
        self._background_tasks: set[asyncio.Task[Any]] = set()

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
    def guardrails(self) -> AgentGuardrails:
        """取得 `AgentGuardrails` 護欄檢查器實例。"""
        return self._guardrails

    @property
    def allowed_cwds(self) -> list[str]:
        """取得目前生效的白名單工作目錄清單。"""
        return self._guardrails.allowed_cwds

    @property
    def router(self) -> ThreeTierRouter:
        """取得 AgentHost 三層路由引擎實例。"""
        return self._router

    @property
    def dual_dispatcher(self) -> DualEngineDispatcher | None:
        """取得雙引擎結構化調度器實例（未啟用時為 None）。"""
        return self._dual_dispatcher

    @property
    def dual_engine_enabled(self) -> bool:
        """是否已掛載結構化雙引擎執行器（ops-pi + AGY CLI）。"""
        return self._dual_dispatcher is not None

    def attach_ops_services(
        self,
        *,
        ops_bridge: OpsBridgeClient | None = None,
        diun_store: DiunUpdateStore | None = None,
        protected_containers: Sequence[str] | None = None,
    ) -> None:
        """掛載 Host Ops Bridge 與 DIUN 存儲，讓 AgentHost 具備受控自然語言 Docker 維運能力（絕不含 WOL）。"""
        if ops_bridge is not None:
            self._ops_bridge = ops_bridge
        if diun_store is not None:
            self._diun_store = diun_store
        if protected_containers is not None:
            self._protected_containers = tuple(
                str(c).strip() for c in protected_containers if str(c).strip()
            )

    @property
    def has_ops_docker_tools(self) -> bool:
        """是否已啟用 Host Ops Bridge Docker 維運工具。"""
        return bool(self._ops_bridge is not None and self._ops_bridge.is_configured)

    async def _get_ops_docker_services(self) -> list[str]:
        """從 Host Ops Bridge 探測目前白名單納管的 Docker 服務代號清單。"""
        if not self.has_ops_docker_tools or self._ops_bridge is None:
            return []
        try:
            health = await self._ops_bridge.health()
            if health.ok:
                self._ops_services_cache = health.docker_services()
        except Exception:
            pass
        return list(self._ops_services_cache)

    async def _try_handle_direct_job_status_query(
        self,
        project_id: int,
        prompt_text: str,
    ) -> AgentMessage | None:
        """直通模式攔截「查詢 Job #N 或近期任務進度」，直接讀 agent.db 毫秒回報（0 Token）。"""
        text = (prompt_text or "").strip()
        if not text or len(text) > 120:
            return None
        low = text.lower()
        explicit_match = re.search(r"(?:job|任務)\s*#?\s*(\d+)", low)
        status_hints = (
            "如何",
            "怎樣",
            "怎麼樣",
            "進度",
            "狀態",
            "跑完",
            "好了沒",
            "好了嗎",
            "完成了嗎",
            "還在跑",
            "結果",
            "status",
            "progress",
        )
        has_status_hint = any(h in low for h in status_hints)
        is_update_done_q = any(p in low for p in ("更新完了", "更新好了", "更新進度"))
        if not explicit_match and not is_update_done_q and not (
            has_status_hint and any(k in low for k in ("job", "任務", "進度"))
        ):
            return None

        target_jobs: list[AgentJob] = []
        if explicit_match:
            job_id = int(explicit_match.group(1))
            found = await self._store.get_job(job_id)
            if found is not None:
                target_jobs = [found]
            else:
                reply_text = f"查無任務 `Job #{job_id}` 的紀錄，請確認任務編號。"
                return await self._emit_direct_system_reply(project_id, reply_text, meta={"kind": "job_status_query"})
        else:
            target_jobs = await self._store.list_jobs(project_id, limit=3)
            if not target_jobs:
                reply_text = "目前此項目尚無任何已建立的任務紀錄。"
                return await self._emit_direct_system_reply(project_id, reply_text, meta={"kind": "job_status_query"})

        status_labels = {
            "queued": "排隊中（queued）",
            "running": "執行中（running）",
            "blocked": "等待補充／確認（blocked）",
            "awaiting_approval": "待人工核准（awaiting_approval）",
            "done": "已完成（done）",
            "failed": "失敗（failed）",
            "cancelled": "已取消（cancelled）",
        }
        now_utc = datetime.now(timezone.utc)
        lines: list[str] = []
        for jb in target_jobs:
            st_zh = status_labels.get(jb.status, jb.status)
            elapsed_str = ""
            if jb.started_at:
                with suppress(ValueError):
                    st_dt = datetime.fromisoformat(jb.started_at)
                    end_dt = datetime.fromisoformat(jb.finished_at) if jb.finished_at else now_utc
                    secs = max(0, int((end_dt - st_dt).total_seconds()))
                    mins, rem = divmod(secs, 60)
                    elapsed_str = f"{mins} 分 {rem} 秒" if mins else f"{rem} 秒"
            header = f"- **Job #{jb.id}**（引擎：`{jb.engine}`）— 狀態：**{st_zh}**"
            if elapsed_str:
                header += f"（{'耗時' if jb.finished_at else '已運行'} {elapsed_str}）"
            lines.append(header)
            if jb.status == "running" and jb.engine == "ops_bridge":
                lines.append("  - 目前仍在背景透過 Host Ops Bridge 執行（大型映像拉取與 Healthcheck 完成後會自動推播最終結果）。")
            elif jb.error_message:
                lines.append(f"  - 錯誤：{jb.error_message[:300]}")
            elif jb.result_summary:
                first_line = jb.result_summary.strip().splitlines()[0][:240]
                lines.append(f"  - 摘要：{first_line}")

        reply_text = "📋 **任務即時狀態查詢**\n" + "\n".join(lines)
        return await self._emit_direct_system_reply(
            project_id,
            reply_text,
            meta={"kind": "job_status_query", "job_ids": [j.id for j in target_jobs]},
        )

    async def _emit_direct_system_reply(
        self,
        project_id: int,
        content: str,
        *,
        meta: dict[str, Any] | None = None,
    ) -> AgentMessage:
        """直通模式內建唯讀查詢回覆（0 LLM Token、不派送子引擎）。"""
        reply_msg = await self._store.add_message(
            project_id,
            role="orchestrator",
            content=content,
            meta={"dispatch_mode": "direct", **(meta or {})},
        )
        refreshed = await self._store.get_project(project_id)
        assert refreshed is not None
        self._publish(
            AgentEvent.done(
                project_id,
                project_status=refreshed.status,
                dynamic_state=refreshed.dynamic_state,
                message_id=reply_msg.id,
                content=content,
            )
        )
        return reply_msg

    @staticmethod
    def _format_direct_engine_body(run_res: Any) -> str:
        """為技術協調聊天室格式化完整的引擎輸出正文（絕不把詳細結論截成單句空殼摘要）。

        注意：防 OOC 的 3 行精簡摘要（`summary_3lines`）僅用於主角色聊天室 `brief_for_chat`，
        技術協調室應呈現引擎完整回覆正文（含多點結論與細節）。
        """
        raw = str(getattr(run_res, "raw_output", "") or "").strip()
        structured = getattr(run_res, "structured_payload", None)
        summary_3 = str(getattr(run_res, "summary_3lines", "") or "").strip()

        if isinstance(structured, dict):
            # 若模型輸出為結構化 JSON（或正文包含 JSON 物件），同時保留 JSON 外的敘述正文與關鍵欄位細節
            prefix_text = ""
            brace_idx = raw.find("{")
            if brace_idx > 0:
                prefix_text = raw[:brace_idx].strip()
                # 剝除尾端 ```json 標記
                prefix_text = re.sub(r"```(?:json)?\s*$", "", prefix_text, flags=re.IGNORECASE).strip()

            parts: list[str] = []
            if prefix_text:
                parts.append(prefix_text)
            for key, label in (
                ("summary_3lines", ""),
                ("summary", ""),
                ("answer", ""),
                ("response", ""),
                ("details", "詳細說明"),
                ("root_cause", "根因分析"),
                ("findings", "檢查結果"),
                ("points", "重點整理"),
                ("recommendations", "建議事項"),
                ("next_steps", "後續步驟"),
                ("proposed_diff", "建議修改（diff）"),
            ):
                val = structured.get(key)
                if not val:
                    continue
                if isinstance(val, str) and val.strip():
                    chunk = f"**{label}**：\n{val.strip()}" if label else val.strip()
                    if chunk not in parts:
                        parts.append(chunk)
                elif isinstance(val, list):
                    bullets = [f"- {str(item).strip()}" for item in val if str(item).strip()]
                    if bullets:
                        block = f"**{label}**：\n" + "\n".join(bullets) if label else "\n".join(bullets)
                        parts.append(block)
            if parts:
                return "\n\n".join(parts)[:6000]

        if raw and not raw.startswith("{"):
            return raw[:6000]
        return summary_3 or raw[:6000] or "（無摘要輸出）"

    async def _run_direct_dual_engine(
        self,
        project_id: int,
        *,
        direct_prompt: str,
        preferred_engine: AgentEngine | None = None,
    ) -> AgentMessage:
        """透過三層路由與雙引擎結構化調度器（`ops-pi` + `AGY CLI`）執行直通任務。"""
        assert self._dual_dispatcher is not None
        project = await self._store.get_project(project_id)
        if project is None:
            raise LookupError(f"找不到項目 #{project_id}")

        # 護欄檢查（不因啟用雙引擎而繞過白名單 cwd 與高風險預攔截）
        effective_cwd = project.cwd or str(Path.cwd())
        guard = self._guardrails.check_dispatch(cwd=effective_cwd, prompt_text=direct_prompt)
        if not guard.allowed or guard.requires_approval:
            job = await self._store.create_job(
                project_id,
                engine="agy" if preferred_engine == "agy" else "pi",
                prompt_text=direct_prompt,
                status="awaiting_approval" if guard.requires_approval else "failed",
                risk_reason=guard.risk_reason,
                approval_payload={
                    "kind": "high_risk",
                    "matched_pattern": guard.matched_pattern,
                    "prompt_preview": direct_prompt[:300],
                },
            )
            self._publish(
                AgentEvent.job_update(
                    project_id,
                    job_id=job.id,
                    engine=job.engine,
                    status=job.status,
                    summary=guard.risk_reason,
                )
            )
            if guard.requires_approval:
                self._publish(
                    AgentEvent.approval_request(
                        project_id,
                        job_id=job.id,
                        kind="high_risk",
                        engine=job.engine,
                        reason=guard.risk_reason,
                        snippet=direct_prompt[:300],
                    )
                )
            notice_text = (
                f"⏸️ 雙引擎直通：任務 #{job.id} 命中高風險保護規則（{guard.risk_reason}），已暫停等待審批。"
                if guard.requires_approval
                else f"❌ 雙引擎直通：任務 #{job.id} 被目錄護欄拒絕（{guard.risk_reason}）。"
            )
            return await self._emit_direct_system_reply(
                project_id,
                notice_text,
                meta={"job_id": job.id, "job_status": job.status},
            )

        # 先建立 running 任務並立即推送即時進度事件，避免長耗時執行期間前端無任何回饋
        initial_engine: AgentEngine = "agy" if preferred_engine == "agy" else "pi"
        job = await self._store.create_job(
            project_id,
            engine=initial_engine,
            prompt_text=direct_prompt,
            status="running",
        )
        self._publish(
            AgentEvent.job_update(
                project_id,
                job_id=job.id,
                engine=initial_engine,
                status="running",
                summary="正在透過雙引擎分析與執行任務，請稍候…",
            )
        )

        decision, run_res = await self._dual_dispatcher.execute(
            direct_prompt,
            cwd=project.cwd or str(Path.cwd()),
            preferred_engine=preferred_engine,
        )

        # 依執行結果轉換最終狀態（Phase 4 預留不建立可點擊核准的假審批卡，避免誤點觸發錯誤）
        if run_res.paused_reason == "phase4_browser_not_enabled":
            final_status = "cancelled"
            updated_job = await self._store.transition_job(
                job.id,
                status="cancelled",
                risk_reason="網頁瀏覽器代理功能預留於 Phase 4（nyx-playwright-novnc 尚未啟用）",
                approval_payload={
                    "kind": "needs_human",
                    "paused_reason": run_res.paused_reason,
                    "route_layer": decision.layer,
                },
                result_summary=run_res.summary_3lines,
                error_message="網頁瀏覽器代理功能預留於 Phase 4（尚未啟用）",
            )
            if updated_job is not None:
                job = updated_job
            self._publish(
                AgentEvent.job_update(
                    project_id,
                    job_id=job.id,
                    engine=run_res.engine,
                    status=job.status,
                    summary="網頁瀏覽器代理預留於 Phase 4（尚未啟用），任務已暫停。",
                )
            )
        else:
            final_status = "done" if run_res.ok else "failed"
            full_body = self._format_direct_engine_body(run_res)
            updated_job = await self._store.transition_job(
                job.id,
                status=final_status,
                result_summary=full_body[:4000],
                error_message="" if run_res.ok else (run_res.stderr or f"exit_code={run_res.exit_code}"),
            )
            if updated_job is not None:
                job = updated_job
            self._publish(
                AgentEvent.job_update(
                    project_id,
                    job_id=job.id,
                    engine=run_res.engine,
                    status=job.status,
                    summary=run_res.summary_3lines,
                )
            )

        # 防 OOC 轉譯：將三行白話結果寫入 brief_for_chat，不讓終端原稿外洩至主角色聊天室
        fallback_brief = f"「{project.title}」已完成一輪背景處理。"
        safe_brief = (
            sanitize_brief_for_chat(
                translate_to_three_lines(
                    run_res.summary_3lines or run_res.raw_output,
                    fallback=fallback_brief,
                ),
                fallback_title=project.title,
            )
            or fallback_brief
        )
        await self._store.update_project_summaries(
            project_id,
            tech_summary=(project.tech_summary + "\n" + (run_res.summary_3lines or "")).strip()[-2000:],
            brief_for_chat=safe_brief,
            summarized_up_to_id=project.summarized_up_to_id,
        )

        # 組裝工坊可見之結構化回報訊息（依真實結果顯示完成／暫停／失敗標頭，並呈現完整正文）
        badges: list[str] = [f"引擎：`{run_res.engine}`", f"路由：`{decision.layer}/{decision.tier}`"]
        if run_res.loaded_skill_path:
            badges.append(f"SOP：`{run_res.loaded_skill_path}`")
        if run_res.escalated_from:
            badges.append(f"L3 升級：`{run_res.escalated_from} → {run_res.engine}`")
        if run_res.degraded_from:
            badges.append(f"L3 降級：`{run_res.degraded_from} → {run_res.engine}`")

        if run_res.paused_reason:
            header = f"⏸️ **雙引擎任務暫停（Job #{job.id}）**｜" + " · ".join(badges)
            display_body = run_res.summary_3lines or "此功能預留於後續階段，本次任務已暫停。"
        elif not run_res.ok:
            header = f"❌ **雙引擎執行失敗（Job #{job.id}）**｜" + " · ".join(badges)
            display_body = self._format_direct_engine_body(run_res)
        else:
            header = f"⚡ **雙引擎直通完成（Job #{job.id}）**｜" + " · ".join(badges)
            display_body = self._format_direct_engine_body(run_res)

        body_lines = [header, display_body]
        if not run_res.ok and run_res.stderr and not run_res.paused_reason:
            body_lines.append(f"錯誤細節：{run_res.stderr[:400]}")
        reply_text = "\n".join(body_lines)

        raw_tail = (run_res.raw_output or "").strip()
        reply_msg = await self._store.add_message(
            project_id,
            role="orchestrator",
            engine=run_res.engine,
            content=reply_text,
            meta={
                "dispatch_mode": "direct",
                "dual_engine": True,
                "job_id": job.id,
                "job_status": final_status,
                "route_layer": decision.layer,
                "route_tier": decision.tier,
                "route_lane": decision.lane,
                "loaded_skill_path": run_res.loaded_skill_path,
                "escalated_from": run_res.escalated_from,
                "degraded_from": run_res.degraded_from,
                "raw_output": raw_tail[:8000] if raw_tail and raw_tail != display_body else "",
            },
        )
        refreshed = await self._store.get_project(project_id)
        assert refreshed is not None
        self._publish(
            AgentEvent.done(
                project_id,
                project_status=refreshed.status,
                dynamic_state=refreshed.dynamic_state,
                message_id=reply_msg.id,
                content=reply_text,
                engine=run_res.engine,
                meta=reply_msg.meta,
                created_at=reply_msg.created_at,
            )
        )
        return reply_msg

    async def _should_route_direct_to_ops(self, user_text: str) -> bool:
        """直通模式下判斷是否為針對納管 Docker 服務／DIUN 的請求，自動改走結構化 Ops 工具。

        方案 C：技能工廠（`mcp-tool-dev` / `staging`）直接走雙引擎直通交由宿主機 `AGY` 開發，不再截胡進舊沙盒工具。
        """
        if not self.has_ops_docker_tools or not self._orchestrator.has_llm:
            return False
        low = (user_text or "").strip().lower()
        if not low:
            return False
        # 尊重手動前綴 /pi 與 /agy，直接走雙引擎直通
        if low.startswith("/pi ") or low == "/pi" or low.startswith("/agy ") or low == "/agy":
            return False
        # 技能工廠工具開發走雙引擎直通（由 L1 路由至宿主機 AGY 直寫 staging/）
        if any(kw in low for kw in ("技能工廠", "mcp-tool-dev", "sandbox_skills/staging", "/exports/skills")):
            return False

        ops_keywords = (
            "docker",
            "diun",
            "容器",
            "映像",
            "重啟",
            "更新",
            "日誌",
            "log",
            "logs",
            "stats",
            "卡住",
            "掛了",
            "異常",
            "auto-heal",
            "效能",
            "資源佔用",
            "啟動",
            "停止",
        )
        if not any(kw in low for kw in ops_keywords):
            return False
        services = await self._get_ops_docker_services()
        if any(sid.lower() in low for sid in services):
            return True
        if any(p.lower() in low for p in self._protected_containers):
            return True
        return any(explicit in low for explicit in ("docker", "diun", "容器"))

    # ------------------------------------------------------------------
    # 生命週期管理
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """連線獨立 `agent.db` 並完成冪等 Schema 遷移。"""
        if self._started:
            return
        await self._db.connect()
        self._started = True

    async def close(self) -> None:
        """優雅停止所有背景任務並關閉 `agent.db`。"""
        self._started = False

        tasks_to_cancel: list[asyncio.Task[Any]] = []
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
        """取得項目詳情、近期任務與執行環境存活狀態。"""
        project = await self._store.get_project(project_id)
        if project is None:
            return None
        recent_jobs = await self._store.list_jobs(project_id, limit=jobs_limit)
        if self.dual_engine_enabled:
            if self._ops_bridge is not None and self._ops_bridge.is_configured:
                ops_health = await self._ops_bridge.health()
                alive = bool(ops_health.ok and ops_health.agent_exec_engines())
            else:
                alive = True
            return ProjectDetail(
                project=project,
                recent_jobs=recent_jobs,
                ops_bridge_alive=alive,
                dual_engine_ready=alive,
            )
        ops_alive = False
        if self._ops_bridge is not None and self._ops_bridge.is_configured:
            ops_health = await self._ops_bridge.health()
            ops_alive = bool(ops_health.ok)
        return ProjectDetail(
            project=project,
            recent_jobs=recent_jobs,
            ops_bridge_alive=ops_alive,
            dual_engine_ready=False,
        )

    async def update_project(
        self,
        project_id: int,
        *,
        title: str | None = None,
        status: ProjectStatus | None = None,
    ) -> AgentProject | None:
        """更新項目標題或生命週期狀態（`open` / `archived`）。"""
        existing = await self._store.get_project(project_id)
        if existing is None:
            return None

        return await self._store.update_project(
            project_id,
            title=title,
            status=status,
        )

    async def delete_project(self, project_id: int) -> bool:
        """刪除指定 Agent 項目聊天室及其關聯訊息／派工紀錄。"""
        existing = await self._store.get_project(project_id)
        if existing is None:
            return False

        # 先將該項目任何尚未結束的任務標記取消，避免刪除後仍有殘留狀態
        try:
            jobs = await self._store.list_jobs(project_id, limit=50)
            for job in jobs:
                if job.status in ("queued", "running", "blocked", "awaiting_approval"):
                    try:
                        await self.cancel_job(job.id)
                    except Exception:
                        pass
        except Exception:
            pass

        deleted = await self._store.delete_project(project_id)
        if deleted:
            self._subscribers.pop(project_id, None)
            self._project_locks.pop(project_id, None)
        return deleted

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
        dispatch_mode: AgentDispatchMode = "orchestrated",
    ) -> bool:
        """若項目最新訊息為尚未獲得回覆的 `user` 初始需求，自動觸發首輪執行（防重複觸發）。"""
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
                dispatch_mode=dispatch_mode,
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
        dispatch_mode: AgentDispatchMode = "orchestrated",
    ) -> AgentMessage | None:
        """於指定項目發送使用者訊息，支援直通模式（direct）與技術協調模式（orchestrated）。"""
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
            dispatch_mode=dispatch_mode,
        )

    async def _execute_turn_locked(
        self,
        project_id: int,
        *,
        preferred_engine: AgentEngine | None = None,
        user_content_to_append: str | None = None,
        dispatch_mode: AgentDispatchMode = "orchestrated",
    ) -> AgentMessage | None:
        """在項目鎖保護下執行一輪直通派工或技術協調（支援直接沿用已寫入的初始 user 訊息）。"""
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

                # 直通模式：跳過 Orchestrator LLM 中轉，直接派送給目標執行引擎（省 Token 與延遲）；
                # 但若明確命中 Docker 維運請求且已啟用 Ops Bridge，自動改走結構化 Ops 維運工具與審批卡片。
                if dispatch_mode == "direct":
                    direct_prompt = (user_content_to_append or "").strip()
                    if not direct_prompt:
                        latest_msgs = await self._store.list_messages(project_id, limit=5)
                        for m in reversed(latest_msgs):
                            if m.role == "user" and m.content.strip():
                                direct_prompt = m.content.strip()
                                break
                    if direct_prompt:
                        job_status_reply = await self._try_handle_direct_job_status_query(
                            project_id,
                            direct_prompt,
                        )
                        if job_status_reply is not None:
                            return job_status_reply
                    if not await self._should_route_direct_to_ops(direct_prompt) or (
                        self._dual_dispatcher is not None
                        and (
                            (l1_pref := self._router.route_l1(direct_prompt, preferred_engine=preferred_engine))
                            is not None
                            and (l1_pref.manual_override or l1_pref.needs_browser)
                        )
                    ):
                        if self._dual_dispatcher is not None:
                            return await self._run_direct_dual_engine(
                                project_id,
                                direct_prompt=direct_prompt,
                                preferred_engine=preferred_engine,
                            )

                        l1_decision = self._router.route_l1(
                            direct_prompt,
                            preferred_engine=preferred_engine,
                        )
                        if l1_decision is not None and l1_decision.manual_override:
                            target_engine: AgentEngine = (
                                "agy" if l1_decision.target_engine == "agy" else "pi"
                            )
                            effective_prompt = l1_decision.cleaned_prompt
                        else:
                            target_engine = (
                                preferred_engine
                                if preferred_engine in ("pi", "agy")
                                else "pi"
                            )
                            effective_prompt = direct_prompt
                        job = await self.dispatch_job(
                            project_id,
                            engine=target_engine,
                            prompt_text=effective_prompt,
                            summary_zh=f"直通派送給 {target_engine}",
                        )
                        if job.status == "awaiting_approval":
                            notice_text = (
                                f"⚡ 直通模式：任務 #{job.id}（{job.engine}）命中高風險保護規則，已暫停等待審批。"
                            )
                        elif job.status == "failed":
                            notice_text = (
                                f"⚡ 直通模式：任務 #{job.id}（{job.engine}）派送失敗：{job.error_message or '請檢查 Bridge 狀態'}"
                            )
                        else:
                            notice_text = (
                                f"⚡ 直通模式：已直接將指令派送給 {job.engine}（任務 #{job.id}），執行結果完成後將即時回報。"
                            )
                        reply_msg = await self._store.add_message(
                            project_id,
                            role="system",
                            engine=job.engine,
                            content=notice_text,
                            meta={"dispatch_mode": "direct", "job_id": job.id, "job_status": job.status},
                        )
                        refreshed = await self._store.get_project(project_id)
                        assert refreshed is not None
                        self._publish(
                            AgentEvent.done(
                                project_id,
                                project_status=refreshed.status,
                                dynamic_state=refreshed.dynamic_state,
                                message_id=reply_msg.id,
                                content=notice_text,
                            )
                        )
                        return reply_msg

                if not self._orchestrator.has_llm:
                    msg = "尚未設定有效的 LLM Provider，無法執行技術協調對話"
                    self._publish(
                        AgentEvent.error(project_id, msg, code="llm_unconfigured")
                    )
                    return None

                # 載入組裝順序所需之脈絡（雙引擎已直接由 SSOT 注入 AGENTS.md 與 SKILL.md）
                latest_project = await self._store.get_project(project_id)
                assert latest_project is not None
                project_docs = None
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

                ops_extra_tools = self._ops_docker_tools if self.has_ops_docker_tools else ()
                ops_context = ""
                if self.has_ops_docker_tools:
                    ops_services = await self._get_ops_docker_services()
                    ops_context = (
                        f"- 白名單納管 Docker 服務：{', '.join(ops_services) if ops_services else '（請呼叫 ops_list_docker_services 查詢）'}\n"
                        f"- 受保護容器名單（禁止自動重啟與更新）：{', '.join(self._protected_containers) if self._protected_containers else '（無）'}"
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
                    extra_tools=ops_extra_tools,
                    ops_context_summary=ops_context,
                )

                reply_msg = await self._store.add_message(
                    project_id,
                    role="orchestrator",
                    content=turn_result.reply_text,
                    meta={"tool_calls_count": turn_result.tool_calls_count},
                )

                refreshed = await self._store.get_project(project_id)
                assert refreshed is not None

                # 先檢查背景摘要更新門檻，最後再推送 done 事件，避免客戶端收到 done 秒發下一輪時撞上收尾競態
                unsummarized_cnt = await self._store.count_unsummarized_messages(
                    project_id,
                    summarized_up_to_id=refreshed.summarized_up_to_id,
                )
                if unsummarized_cnt >= self._summary_trigger_messages:
                    self._track_background_task(
                        self.refresh_project_summaries(project_id),
                        name=f"agent_summary_p{project_id}",
                    )

                self._publish(
                    AgentEvent.done(
                        project_id,
                        project_status=refreshed.status,
                        dynamic_state=refreshed.dynamic_state,
                        message_id=reply_msg.id,
                        content=turn_result.reply_text,
                    )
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
        """執行協調 LLM 呼叫的內部調度工具並回傳 JSON 字串結果。"""
        args = call.arguments or {}
        try:
            if call.name == "dispatch_agent_job":
                raw_engine = str(
                    args.get("engine") or preferred_engine or "pi"
                ).strip().lower()
                engine: AgentEngine = (
                    raw_engine  # type: ignore[assignment]
                    if raw_engine in ("pi", "agy")
                    else "pi"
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
                            "result_summary": target_job.result_summary,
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
                            "ops_bridge_alive": detail.ops_bridge_alive,
                            "dual_engine_ready": detail.dual_engine_ready,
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

            if call.name in (
                "ops_list_docker_services",
                "ops_docker_status",
                "ops_docker_stats",
                "ops_docker_logs",
                "ops_list_diun_updates",
                "ops_request_docker_action",
            ):
                return await self._execute_ops_docker_tool(project_id=project_id, call=call)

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

    async def _execute_ops_docker_tool(
        self,
        *,
        project_id: int,
        call: ToolCall,
    ) -> ToolResult:
        """執行受控的 Host Ops Bridge Docker 維運工具（L0 唯讀直接回傳；L1/L2 寫入強制建審批卡片）。"""
        args = call.arguments or {}
        if call.name == "ops_list_diun_updates":
            if self._diun_store is None:
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps({"ok": True, "updates": [], "note": "DIUN 存儲尚未初始化"}, ensure_ascii=False),
                )
            pending_only = bool(args.get("pending_only", True))
            updates = self._diun_store.list_notices(only_pending=pending_only)
            return ToolResult(
                call_id=call.id,
                name=call.name,
                output=json.dumps(
                    {
                        "ok": True,
                        "pending_only": pending_only,
                        "protected_containers": list(self._protected_containers),
                        "updates": updates[:20],
                    },
                    ensure_ascii=False,
                ),
            )

        if not self.has_ops_docker_tools or self._ops_bridge is None:
            return ToolResult(
                call_id=call.id,
                name=call.name,
                output=json.dumps(
                    {"ok": False, "error": "尚未設定 OPS_BRIDGE_URL，Host Ops Bridge Docker 維運未啟用"},
                    ensure_ascii=False,
                ),
                is_error=True,
            )

        try:
            if call.name == "ops_list_docker_services":
                health = await self._ops_bridge.health()
                services = health.docker_services() if health.ok else []
                if health.ok:
                    self._ops_services_cache = services
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps(
                        {
                            "ok": health.ok,
                            "services": services,
                            "protected_containers": list(self._protected_containers),
                            "error": health.error,
                        },
                        ensure_ascii=False,
                    ),
                    is_error=not health.ok,
                )

            service_id = str(args.get("service_id") or "").strip()
            if not service_id:
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps({"ok": False, "error": "缺少必要的 service_id 參數"}, ensure_ascii=False),
                    is_error=True,
                )

            if call.name == "ops_docker_status":
                st = await self._ops_bridge.docker_status(service_id)
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps(
                        {
                            "ok": True,
                            "service_id": st.service_id,
                            "state": st.state,
                            "running": st.running,
                            "health": st.health,
                            "started_at": st.started_at,
                            "desired_state": st.desired_state,
                            "manual_stopped": st.manual_stopped,
                            "protected": st.protected or (service_id in set(self._protected_containers)),
                        },
                        ensure_ascii=False,
                    ),
                )

            if call.name == "ops_docker_stats":
                stats_res = await self._ops_bridge.docker_stats(service_id)
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps({"ok": True, **stats_res}, ensure_ascii=False),
                )

            if call.name == "ops_docker_logs":
                raw_tail = args.get("tail", 80)
                tail = max(1, min(300, int(raw_tail) if isinstance(raw_tail, (int, float)) else 80))
                logs_res = await self._ops_bridge.docker_logs(service_id, tail=tail)
                log_text = str(logs_res.get("logs") or "")
                if len(log_text) > 3500:
                    log_text = log_text[-3500:]
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps(
                        {"ok": True, "service_id": service_id, "tail": tail, "logs": log_text},
                        ensure_ascii=False,
                    ),
                )

            if call.name == "ops_request_docker_action":
                action = str(args.get("action") or "").strip().lower()
                if action not in ("update", "restart", "auto_heal", "start", "stop"):
                    return ToolResult(
                        call_id=call.id,
                        name=call.name,
                        output=json.dumps({"ok": False, "error": f"不支援的 Docker 維運動作：{action}"}, ensure_ascii=False),
                        is_error=True,
                    )
                if service_id in set(self._protected_containers) and action in ("update", "auto_heal"):
                    return ToolResult(
                        call_id=call.id,
                        name=call.name,
                        output=json.dumps(
                            {
                                "ok": False,
                                "error_code": "PROTECTED_CONTAINER",
                                "error": f"容器 '{service_id}' 位於受保護名單，禁止透過維運工具執行 {action}。",
                            },
                            ensure_ascii=False,
                        ),
                        is_error=True,
                    )

                image = str(args.get("image") or "").strip()
                notice_id = str(args.get("notice_id") or "").strip()
                action_labels = {
                    "update": "L2 換映像更新（含 60 秒 Healthcheck 失敗自動舊 Digest Rollback）",
                    "restart": "L1 重啟容器",
                    "auto_heal": "L1 自動修復重啟（受 manual_stopped 與 30 分鐘 2 次熔斷保護）",
                    "start": "啟動容器（恢復 desired_state=running）",
                    "stop": "手動停止容器（標記 manual_stopped=true）",
                }
                reason = str(args.get("reason") or "").strip() or (
                    f"透過 Host Ops Bridge 對容器 `{service_id}` 執行「{action_labels[action]}」"
                )
                snippet_lines = [
                    f"動作：{action} ({action_labels[action]})",
                    f"目標服務：{service_id}",
                ]
                if image:
                    snippet_lines.append(f"指定映像：{image}")
                if notice_id:
                    snippet_lines.append(f"對應 DIUN 通知：{notice_id}")
                snippet = "\n".join(snippet_lines)

                job = await self._store.create_job(
                    project_id,
                    engine="ops_bridge",
                    prompt_text=f"ops_bridge:{action}:{service_id}",
                    status="awaiting_approval",
                    risk_reason=reason,
                    approval_payload={
                        "kind": "high_risk",
                        "ops_action": action,
                        "service_id": service_id,
                        "image": image,
                        "notice_id": notice_id,
                        "health_timeout_sec": 60,
                        "snippet": snippet,
                        "suggested_actions": ["approved", "rejected"],
                    },
                )
                await self._store.add_message(
                    project_id,
                    role="system",
                    engine="ops_bridge",
                    content=f"已建立 Docker 維運審批卡片（任務 #{job.id}）：{reason}",
                    meta={"job_id": job.id, "kind": "ops_approval", "ops_action": action, "service_id": service_id},
                )
                self._publish(
                    AgentEvent.job_update(
                        project_id,
                        job_id=job.id,
                        engine="ops_bridge",
                        status="awaiting_approval",
                        summary=f"等待核准：{action} {service_id}",
                    )
                )
                self._publish(
                    AgentEvent.approval_request(
                        project_id,
                        job_id=job.id,
                        kind="high_risk",
                        engine="ops_bridge",
                        reason=reason,
                        snippet=snippet,
                        workspace_id="host-ops-bridge",
                        pane_id=f"docker:{service_id}",
                        suggested_actions=["approved", "rejected"],
                    )
                )
                return ToolResult(
                    call_id=call.id,
                    name=call.name,
                    output=json.dumps(
                        {
                            "ok": True,
                            "job_id": job.id,
                            "status": "awaiting_approval",
                            "action": action,
                            "service_id": service_id,
                            "message": "已於網頁彈出互動審批卡片，請使用者點選「核准執行」後才會實際變更容器。",
                        },
                        ensure_ascii=False,
                    ),
                )
        except OpsBridgeError as exc:
            return ToolResult(
                call_id=call.id,
                name=call.name,
                output=json.dumps(
                    {
                        "ok": False,
                        "status_code": exc.status_code,
                        "error_code": exc.error_code,
                        "error": str(exc),
                    },
                    ensure_ascii=False,
                ),
                is_error=True,
            )

        return ToolResult(
            call_id=call.id,
            name=call.name,
            output=json.dumps({"ok": False, "error": f"未處理的 Ops 工具：{call.name}"}, ensure_ascii=False),
            is_error=True,
        )

    async def _execute_approved_ops_job(
        self,
        *,
        project: AgentProject,
        job: AgentJob,
    ) -> AgentJob:
        """使用者點擊審批卡片「核准執行」後，立即轉為 running 並派至背景呼叫 Host Ops Bridge。

        避免拉取大型 Docker 映像（耗時 1~5 分鐘）阻塞審批 HTTP 請求或觸發瀏覽器逾時；
        完成或失敗後透過 WebSocket 主動推播 `job_update` 與 `done` 成果訊息。
        """
        payload = job.approval_payload or {}
        action = str(payload.get("ops_action") or "").strip().lower()
        service_id = str(payload.get("service_id") or "").strip()

        running_job = await self._store.transition_job(
            job.id,
            status="running",
            pane_id=f"docker:{service_id}",
        )
        assert running_job is not None
        self._publish(
            AgentEvent.job_update(
                project.id,
                job_id=running_job.id,
                engine="ops_bridge",
                status="running",
                summary=f"已獲核准，正在背景透過 Host Ops Bridge 執行 {action} {service_id}...",
                pane_id=f"docker:{service_id}",
                workspace_id="host-ops-bridge",
            )
        )
        self._track_background_task(
            self._run_approved_ops_job_background(project=project, running_job=running_job),
            name=f"ops_bridge_job_{running_job.id}",
        )
        return running_job

    async def _run_approved_ops_job_background(
        self,
        *,
        project: AgentProject,
        running_job: AgentJob,
    ) -> AgentJob:
        """背景執行已核准的 Host Ops Bridge Docker 維運任務並閉環回報結果。"""
        payload = running_job.approval_payload or {}
        action = str(payload.get("ops_action") or "").strip().lower()
        service_id = str(payload.get("service_id") or "").strip()
        image = str(payload.get("image") or "").strip()
        notice_id = str(payload.get("notice_id") or "").strip()
        health_timeout_sec = int(payload.get("health_timeout_sec") or 60)

        if not self.has_ops_docker_tools or self._ops_bridge is None:
            err = "Host Ops Bridge 未設定或停用，無法執行維運任務。"
            return await self._finish_ops_job(project=project, job=running_job, ok=False, summary_text=err, error_text=err)

        try:
            if action == "update":
                res = await self._ops_bridge.docker_update(
                    service_id,
                    image=image,
                    approved=True,
                    health_timeout_sec=health_timeout_sec,
                )
                if res.get("rolled_back"):
                    msg = (
                        f"⚠️ 容器 `{service_id}` 更新後 Healthcheck 逾時失敗，**已自動以舊 Digest Rollback**。\n"
                        f"- **重建模式**：`{res.get('recreate_mode', 'unknown')}`\n"
                        f"- **舊 Digest**：`{res.get('old_digest', '')}`\n"
                        f"- **目前狀態**：`{res.get('state', 'unknown')}`"
                    )
                    return await self._finish_ops_job(
                        project=project,
                        job=running_job,
                        ok=False,
                        summary_text=msg,
                        error_text=str(res.get("reason") or "Healthcheck 失敗已自動回滾"),
                    )
                if notice_id and res.get("updated") and self._diun_store is not None:
                    self._diun_store.mark_state(notice_id, "applied")
                old_d = str(res.get("old_digest") or "")
                new_d = str(res.get("new_digest") or "")
                digest_changed = res.get("digest_changed")
                if res.get("manual_stopped"):
                    headline = f"✅ 容器 `{service_id}` 已完成映像拉取（維持手動停機狀態，未擅自開機）。"
                elif digest_changed is True:
                    headline = f"✅ 容器 `{service_id}` 已切換至新映像並通過健康檢查。"
                elif digest_changed is False and old_d and new_d:
                    headline = (
                        f"ℹ️ 容器 `{service_id}` 已完成更新檢查與重新套用，但映像 Digest 未變動"
                        "（目前可能已是最新版本，或該堆疊設定鎖定了固定版本標籤）。"
                    )
                else:
                    headline = f"✅ 容器 `{service_id}` L2 更新完成。"
                msg_lines = [
                    headline,
                    f"- **重建模式**：`{res.get('recreate_mode', 'compose_up')}`",
                    f"- **目前狀態**：`{res.get('state', 'running')}`（health=`{res.get('health', 'none')}`）",
                    f"- **更新前 Digest**：`{old_d}`",
                ]
                if new_d:
                    msg_lines.append(f"- **更新後 Digest**：`{new_d}`")
                if res.get("manual_stopped"):
                    msg_lines.append(
                        "- **備註**：因原先處於手動停機狀態（`manual_stopped=true`），已拉取映像但維持關閉未擅自開機。"
                    )
                msg = "\n".join(msg_lines)
                return await self._finish_ops_job(project=project, job=running_job, ok=True, summary_text=msg)

            if action == "restart":
                st = await self._ops_bridge.docker_restart(service_id)
                msg = f"✅ 已重啟容器 `{service_id}`，目前狀態：`{st.state}`（health=`{st.health}`）。"
                return await self._finish_ops_job(project=project, job=running_job, ok=True, summary_text=msg)

            if action == "auto_heal":
                res = await self._ops_bridge.docker_auto_heal(service_id)
                msg = (
                    f"✅ 已對容器 `{service_id}` 執行 L1 自動修復重啟，目前狀態：`{res.get('state', 'running')}`"
                    f"（30 分鐘視窗累計 {res.get('l1_restarts_in_window', 1)}/{res.get('l1_max_restarts', 2)} 次）。"
                )
                return await self._finish_ops_job(project=project, job=running_job, ok=True, summary_text=msg)

            if action == "start":
                st = await self._ops_bridge.docker_start(service_id)
                msg = f"✅ 已啟動容器 `{service_id}`，目前狀態：`{st.state}`（`manual_stopped=false`）。"
                return await self._finish_ops_job(project=project, job=running_job, ok=True, summary_text=msg)

            if action == "stop":
                st = await self._ops_bridge.docker_stop(service_id, manual=True)
                msg = f"✅ 已手動停止容器 `{service_id}`，目前狀態：`{st.state}`（`manual_stopped=true`，自動巡檢不會擅自重啟）。"
                return await self._finish_ops_job(project=project, job=running_job, ok=True, summary_text=msg)

            err = f"不支援的 Ops 任務動作：{action}"
            return await self._finish_ops_job(project=project, job=running_job, ok=False, summary_text=err, error_text=err)
        except OpsBridgeError as exc:
            err = f"Host Ops Bridge 拒絕或執行失敗（{exc.status_code or 'ERR'} / {exc.error_code}）：{exc}"
            return await self._finish_ops_job(project=project, job=running_job, ok=False, summary_text=err, error_text=err)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("背景執行 Ops Bridge 維運任務 #%s 時發生未預期例外", running_job.id)
            err = f"執行 Docker 維運任務時發生未預期錯誤：{exc.__class__.__name__}"
            return await self._finish_ops_job(project=project, job=running_job, ok=False, summary_text=err, error_text=err)

    async def _finish_ops_job(
        self,
        *,
        project: AgentProject,
        job: AgentJob,
        ok: bool,
        summary_text: str,
        error_text: str = "",
    ) -> AgentJob:
        final_job = await self._store.transition_job(
            job.id,
            status="done" if ok else "failed",
            result_summary=summary_text[:2000],
            error_message=error_text[:1000],
        )
        assert final_job is not None
        msg = await self._store.add_message(
            project.id,
            role="orchestrator",
            engine="ops_bridge",
            content=summary_text,
            meta={"job_id": final_job.id, "kind": "ops_result", "ok": ok},
        )
        self._publish(
            AgentEvent.job_update(
                project.id,
                job_id=final_job.id,
                engine="ops_bridge",
                status=final_job.status,
                summary=summary_text.splitlines()[0][:120],
                pane_id=final_job.pane_id,
                workspace_id="host-ops-bridge",
            )
        )
        refreshed = await self._store.get_project(project.id)
        self._publish(
            AgentEvent.done(
                project.id,
                project_status=refreshed.status if refreshed else project.status,
                dynamic_state=refreshed.dynamic_state if refreshed else ("idle" if ok else "failed"),
                message_id=msg.id,
                content=summary_text,
            )
        )
        return final_job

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
                    pane_id=None,
                    suggested_actions=["approved", "rejected"],
                )
            )
            return job

        # 白名單目錄內常規改檔／測試：免預審直接建立並交由雙引擎執行
        job = await self._store.create_job(
            project_id,
            engine=engine,
            prompt_text=prompt_text,
            status="queued",
        )
        if self.dual_engine_enabled and self._dual_dispatcher is not None:
            return await self._execute_approved_dual_engine_job(
                project=project,
                job=job,
                extra_note="",
            )
        err_msg = "雙引擎執行器尚未啟用（請於 .env 設定 ENABLE_DUAL_ENGINE_RUNNERS=true）"
        failed_job = await self._store.transition_job(job.id, status="failed", error_message=err_msg)
        assert failed_job is not None
        self._publish(
            AgentEvent.job_update(
                project_id,
                job_id=failed_job.id,
                engine=failed_job.engine,
                status="failed",
                summary=err_msg,
            )
        )
        self._publish(
            AgentEvent.error(
                project_id,
                code="dual_engine_disabled",
                message=err_msg,
            )
        )
        return failed_job

    async def _execute_approved_dual_engine_job(
        self,
        *,
        project: AgentProject,
        job: AgentJob,
        extra_note: str = "",
    ) -> AgentJob:
        """在雙引擎模式下背景執行常規或已核准之任務（絕不呼叫舊版 Herdr Bridge）。"""
        assert self._dual_dispatcher is not None
        running_job = await self._store.transition_job(job.id, status="running")
        assert running_job is not None
        self._publish(
            AgentEvent.job_update(
                project.id,
                job_id=running_job.id,
                engine=running_job.engine,
                status="running",
                summary="雙引擎已開始於背景執行任務…",
            )
        )
        self._track_background_task(
            self._run_dual_engine_job_background(
                project=project,
                job=running_job,
                extra_note=extra_note,
            ),
            name=f"dual_engine_job_{running_job.id}",
        )
        return running_job

    async def _run_dual_engine_job_background(
        self,
        *,
        project: AgentProject,
        job: AgentJob,
        extra_note: str = "",
    ) -> None:
        assert self._dual_dispatcher is not None
        prompt_text = job.prompt_text
        if extra_note.strip():
            prompt_text = f"{prompt_text}\n\n[使用者補充指示]\n{extra_note.strip()}"
        pref_eng = job.engine if job.engine in ("pi", "agy") else None
        try:
            decision, run_res = await self._dual_dispatcher.execute(
                prompt_text,
                cwd=project.cwd or str(Path.cwd()),
                preferred_engine=pref_eng,
            )
            final_status = "cancelled" if run_res.paused_reason else ("done" if run_res.ok else "failed")
            body = self._format_direct_engine_body(run_res)
            updated = await self._store.transition_job(
                job.id,
                status=final_status,
                result_summary=body[:4000],
                error_message="" if run_res.ok else (run_res.stderr or f"exit_code={run_res.exit_code}"),
            )
            final_job = updated or job
            header = (
                f"⏸️ **雙引擎任務暫停（Job #{final_job.id}）**"
                if run_res.paused_reason
                else (
                    f"⚡ **雙引擎直通完成（Job #{final_job.id}）**"
                    if run_res.ok
                    else f"❌ **雙引擎執行失敗（Job #{final_job.id}）**"
                )
            )
            reply_text = f"{header}｜引擎：`{run_res.engine}` · 路由：`{decision.layer}/{decision.tier}`\n{body}"
            msg = await self._store.add_message(
                project.id,
                role="orchestrator",
                engine=run_res.engine,
                content=reply_text,
                meta={"job_id": final_job.id, "dual_engine": True, "job_status": final_status},
            )
            self._publish(
                AgentEvent.job_update(
                    project.id,
                    job_id=final_job.id,
                    engine=run_res.engine,
                    status=final_status,
                    summary=run_res.summary_3lines,
                )
            )
            refreshed = await self._store.get_project(project.id)
            if refreshed is not None:
                self._publish(
                    AgentEvent.done(
                        project.id,
                        project_status=refreshed.status,
                        dynamic_state=refreshed.dynamic_state,
                        message_id=msg.id,
                        content=reply_text,
                    )
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("背景執行雙引擎任務 #%s 時發生未預期例外", job.id)
            err_text = f"雙引擎背景執行失敗：{exc}"
            await self._store.transition_job(job.id, status="failed", error_message=err_text[:500])
            await self._store.add_message(
                project.id,
                role="system",
                engine=job.engine,
                content=err_text,
                meta={"job_id": job.id, "dual_engine": True},
            )
            self._publish(
                AgentEvent.job_update(
                    project.id,
                    job_id=job.id,
                    engine=job.engine,
                    status="failed",
                    summary=err_text[:120],
                )
            )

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
                    )
                )
                return cancelled

            if decision == "manual_input" and not cleaned_note:
                raise ValueError("選擇補充指示（manual_input）時必須提供 note 內容")

            # 核准後先寫入決策稽核，再派送至 Ops Bridge 或雙引擎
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
            # Host Ops Bridge 結構化 Docker 維運任務
            if approved_job.engine == "ops_bridge" or (approved_job.approval_payload or {}).get("ops_action"):
                return await self._execute_approved_ops_job(project=project, job=approved_job)
            # Nyx v2 雙引擎模式：高風險任務核准後由雙引擎執行
            if self.dual_engine_enabled and self._dual_dispatcher is not None:
                return await self._execute_approved_dual_engine_job(
                    project=project,
                    job=approved_job,
                    extra_note=cleaned_note,
                )
            err_msg = "雙引擎執行器尚未啟用（請於 .env 設定 ENABLE_DUAL_ENGINE_RUNNERS=true）"
            failed_job = await self._store.transition_job(
                approved_job.id,
                status="failed",
                error_message=err_msg,
            )
            assert failed_job is not None
            self._publish(
                AgentEvent.job_update(
                    project.id,
                    job_id=failed_job.id,
                    engine=failed_job.engine,
                    status="failed",
                    summary=err_msg,
                )
            )
            return failed_job

        raise ValueError(f"任務 #{job.id} 目前狀態為 {job.status}，無須進行審批")

    async def cancel_job(self, job_id: int) -> AgentJob:
        """中止指定任務並推播 `cancelled` 狀態。"""
        job = await self._store.get_job(job_id)
        if job is None:
            raise LookupError(f"找不到任務 #{job_id}")
        if job.status in TERMINAL_JOB_STATUSES:
            return job

        cancelled = await self._store.transition_job(
            job.id,
            status="cancelled",
        )
        assert cancelled is not None
        self._publish(
            AgentEvent.job_update(
                job.project_id,
                job_id=cancelled.id,
                engine=cancelled.engine,
                status="cancelled",
                summary="任務已中止",
                pane_id=cancelled.pane_id,
            )
        )
        return cancelled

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
        """查詢雙引擎執行環境與 Host Ops Bridge 連線狀態、可用引擎與白名單 `cwd` 清單。"""
        if self.dual_engine_enabled:
            if self._ops_bridge is not None and self._ops_bridge.is_configured:
                ops_health = await self._ops_bridge.health()
                ops_engines = ops_health.agent_exec_engines()
                return AgentSystemStatus(
                    bridge_configured=True,
                    bridge_online=ops_health.ok,
                    ops_bridge_alive=bool(ops_health.ok and ops_engines),
                    dual_engine_enabled=True,
                    bridge_mode="ops_bridge",
                    supported_engines=ops_engines or ["pi", "agy"],
                    allowed_cwds=self.allowed_cwds,
                    error=ops_health.error if not ops_health.ok else (
                        None if ops_engines else "Ops Bridge 尚未啟用 agent_exec 模組"
                    ),
                )
            return AgentSystemStatus(
                bridge_configured=True,
                bridge_online=True,
                ops_bridge_alive=True,
                dual_engine_enabled=True,
                bridge_mode="local_subprocess",
                supported_engines=["pi", "agy"],
                allowed_cwds=self.allowed_cwds,
                error=None,
            )

        ops_configured = bool(self._ops_bridge is not None and self._ops_bridge.is_configured)
        if ops_configured and self._ops_bridge is not None:
            ops_health = await self._ops_bridge.health()
            return AgentSystemStatus(
                bridge_configured=True,
                bridge_online=ops_health.ok,
                ops_bridge_alive=ops_health.ok,
                dual_engine_enabled=False,
                bridge_mode="ops_bridge",
                supported_engines=[],
                allowed_cwds=self.allowed_cwds,
                error=ops_health.error if not ops_health.ok else "雙引擎執行器尚未啟用（ENABLE_DUAL_ENGINE_RUNNERS=false）",
            )
        return AgentSystemStatus(
            bridge_configured=False,
            bridge_online=False,
            ops_bridge_alive=False,
            dual_engine_enabled=False,
            bridge_mode="disabled",
            supported_engines=[],
            allowed_cwds=self.allowed_cwds,
            error="雙引擎執行器與 Ops Bridge 尚未啟用",
        )
