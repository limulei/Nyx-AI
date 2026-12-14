"""主 Agent 固定 5 支高階入口工具工廠（防 OOC 與上下文鎖定）。

對齊 v2 定案規格（固定 5 支入口，絕不隨上架 Skill 數量膨脹）：
1. `delegate_to_agent_host`：統一代理入口（專案交接、進度摘要、下沉的 NAS 唯讀監控、已上架 MCP Skill 查詢與執行），
   所有回傳皆經 `event_translator` 壓縮為 ≤ 3 行純事實備忘並附防 OOC 提醒，標記 `ephemeral=True` 零記憶污染。
2. `web_lookup`：整合上網搜尋（Exa 主力＋Gemini Grounding 備援）與讀取公開網頁正文（三層備援）。
3. `get_trending_topics`：查詢隔離迷因與熱門話題書架。
4. `youtube_task`：整合 YouTube 影片背景下載翻譯排程與影片大意檢索。
5. `get_weather`：保留於主 Agent 工具列的即時天氣與預報查詢。
"""

from __future__ import annotations

import json
import re
from typing import Any

from nyx.agent.event_translator import format_anti_ooc_memo, translate_to_three_lines
from nyx.tools.agent_tools import ANTI_OOC_REMINDER, create_agent_boundary_tools
from nyx.tools.models import ToolContext, ToolDefinition, ToolHandlerResult
from nyx.tools.nas_tools import NASMonitorService
from nyx.tools.sandbox_skill_tools import _summarize_published_skills
from nyx.tools.web_tools import create_web_and_daily_tools
from nyx.tools.youtube_tools import create_youtube_tools

MAIN_AGENT_TOOL_NAMES: tuple[str, ...] = (
    "delegate_to_agent_host",
    "web_lookup",
    "get_trending_topics",
    "youtube_task",
    "get_weather",
)


def _format_nas_summary_lines(
    *,
    health: dict[str, Any] | None = None,
    docker: dict[str, Any] | None = None,
    storage: dict[str, Any] | None = None,
) -> str:
    """將 NAS 唯讀監控資料整理為 1～3 行極簡白話事實（不含敏感路徑、容器 Env 或原始 JSON）。"""
    lines: list[str] = []
    if health:
        cpu = health.get("cpu") or {}
        mem = health.get("memory") or {}
        alerts = health.get("alerts") or []
        status_zh = "有警示" if alerts else "正常"
        alert_part = f"（警示：{'; '.join(str(a) for a in alerts[:2])}）" if alerts else ""
        lines.append(
            f"NAS 硬體狀態{status_zh}：CPU {cpu.get('percent', '?')}%、"
            f"記憶體 {mem.get('percent', '?')}%（已用 {mem.get('used_gb', '?')}/{mem.get('total_gb', '?')}GB）{alert_part}。"
        )
    if docker:
        if not docker.get("available"):
            lines.append("Docker 狀態目前尚未連線至唯讀監控代理。")
        elif "matched" in docker:
            matched = docker.get("matched") or []
            if not matched:
                lines.append(f"找不到名稱符合「{docker.get('query', '')}」的容器。")
            else:
                desc = "、".join(
                    f"{c.get('name', '?')}({c.get('state', '?')}/{c.get('health', 'none')})"
                    for c in matched[:3]
                )
                lines.append(f"容器查詢結果：{desc}。")
        else:
            summary = docker.get("summary") or {}
            alerts = docker.get("alerts") or []
            alert_part = f"，異常：{'、'.join(str(a) for a in alerts[:2])}" if alerts else ""
            lines.append(
                f"Docker 容器共 {summary.get('total', 0)} 個（運行 {summary.get('running', 0)}、"
                f"異常 {summary.get('unhealthy', 0)}）{alert_part}。"
            )
    if storage:
        if not storage.get("available"):
            lines.append("ZFS 與排程快照檔尚未就緒，暫無儲存健康報告。")
        else:
            zfs = storage.get("zfs") or {}
            alerts = storage.get("alerts") or []
            alert_part = f"（注意：{'、'.join(str(a) for a in alerts[:2])}）" if alerts else "（各項排程與快照正常）"
            lines.append(f"儲存陣列 {zfs.get('pool', 'tank')} 狀態為 {zfs.get('state', 'UNKNOWN')}{alert_part}。")
    return "\n".join(lines[:3]) or "目前暫無可用的 NAS 監控數據。"


_SKILL_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{6,}"), "Bearer [REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{8,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{8,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{12,})\b"), "[REDACTED_TOKEN]"),
)


def _sanitize_skill_value(value: Any, *, max_str_chars: int = 360, depth: int = 0) -> Any:
    """遞迴脫敏自建工具結構化輸出，保留公開連結與完整清單項目，僅裁切過長內文避免超出上下文。"""
    if depth > 6:
        return "..."
    if isinstance(value, str):
        text = value.strip()
        for pat, repl in _SKILL_SECRET_PATTERNS:
            text = pat.sub(repl, text)
        if len(text) > max_str_chars:
            text = text[: max_str_chars - 1].rstrip() + "…"
        return text
    if isinstance(value, list):
        return [_sanitize_skill_value(item, max_str_chars=max_str_chars, depth=depth + 1) for item in value[:20]]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            limit = 500 if any(tok in key_str.lower() for tok in ("url", "link", "href", "title")) else max_str_chars
            out[key_str] = _sanitize_skill_value(v, max_str_chars=limit, depth=depth + 1)
        return out
    return value


def _has_structured_collection(payload: Any) -> bool:
    """判斷自建工具回傳是否為多筆資料清單（如論壇貼文、GitHub Issues 等），避免被 3 行摘要截斷。"""
    if isinstance(payload, list):
        return len(payload) > 0
    if isinstance(payload, dict):
        for v in payload.values():
            if isinstance(v, list) and len(v) > 0:
                return True
            if isinstance(v, dict) and _has_structured_collection(v):
                return True
    return False


def _format_skill_result_for_main_agent(skill_id: str, payload: Any, *, max_chars: int = 5500) -> str:
    """格式化已核准自建工具回傳給主 Agent：
    - 純系統摘要（含 summary_3lines 且無清單資料）：維持防 OOC 3 行備忘格式。
    - 結構化查詢清單（如論壇前 5 篇貼文、Issues 清單）：完整保留標題、公開連結與精簡內文並附上防 OOC 提醒。
    """
    header = f"【自建工具 {skill_id} 結果】"
    if isinstance(payload, dict) and str(payload.get("summary_3lines") or "").strip() and not _has_structured_collection(payload):
        return format_anti_ooc_memo(payload, header=header)
    if not _has_structured_collection(payload) and not (isinstance(payload, dict) and len(payload) > 2):
        return format_anti_ooc_memo(payload, header=header)

    cleaned = _sanitize_skill_value(payload)
    body = json.dumps(cleaned, ensure_ascii=False, indent=2)
    if len(body) > max_chars:
        cleaned_compact = _sanitize_skill_value(payload, max_str_chars=180)
        body = json.dumps(cleaned_compact, ensure_ascii=False)
        if len(body) > max_chars:
            body = body[: max_chars - 15].rstrip() + "...（已精簡）"
    return f"{header}\n{body}\n{ANTI_OOC_REMINDER}"


def _build_delegate_description(skill_gateway: Any | None) -> str:
    """組合 `delegate_to_agent_host` 說明（內嵌極簡已上架 Skill 名稱提示，不新增額外工具）。"""
    base = (
        "將開發／除錯／部署／維運任務交辦給獨立的 AgentHost、查詢近期項目進度、"
        "檢查 NAS 硬體／Docker／ZFS 狀態，或調用已核准上架的自建工具（Skill）。"
        "本入口僅回傳 3 行內白話事實備忘，不污染日常記憶。"
    )
    if skill_gateway is None:
        return base
    try:
        items = [it for it in _summarize_published_skills(skill_gateway) if it.get("has_tool_py")]
    except Exception:
        items = []
    if not items:
        return base
    brief_catalog = "、".join(f"{it['skill_id']}({it['description'][:24]})" for it in items[:12])
    return f"{base} 目前可用自建工具：{brief_catalog}。"


def create_main_agent_tools(
    *,
    external_store: Any,
    search_client: Any = None,
    nas_monitor: NASMonitorService | None = None,
    agent_host: Any = None,
    youtube_pipeline: Any = None,
    skill_gateway: Any = None,
    mcp_client: Any = None,
    default_location_name: str = "台北",
    default_latitude: float = 25.0330,
    default_longitude: float = 121.5654,
) -> list[ToolDefinition]:
    """建立主 Agent 固定 5 支高階入口工具清單（永遠不超過 5 支）。"""

    # 復用既有上網／天氣／熱點處理函式，確保 Exa 扣款守衛與三層備援 100% 一致
    web_tools_map = {
        t.name: t
        for t in create_web_and_daily_tools(
            external_store=external_store,
            search_client=search_client,
            default_location_name=default_location_name,
            default_latitude=default_latitude,
            default_longitude=default_longitude,
        )
    }
    raw_web_search = web_tools_map["web_search"]
    raw_read_webpage = web_tools_map["read_webpage"]
    trending_tool = web_tools_map["get_trending_topics"]
    weather_tool = web_tools_map["get_weather"]

    boundary_map = (
        {t.name: t for t in create_agent_boundary_tools(agent_host)}
        if agent_host is not None
        else {}
    )
    youtube_map = (
        {
            t.name: t
            for t in create_youtube_tools(
                pipeline=youtube_pipeline,
                external_store=external_store,
            )
        }
        if youtube_pipeline is not None
        else {}
    )

    # ------------------------------------------------------------------
    # 1. delegate_to_agent_host（ephemeral=True，收斂 Agent 交接 + NAS 監控 + 已上架 Skill）
    # ------------------------------------------------------------------
    async def _handle_delegate_to_agent_host(args: dict[str, Any], ctx: ToolContext) -> ToolHandlerResult:
        action = str(args.get("action") or "handoff").strip().lower()

        if action == "handoff":
            if "handoff_to_agent_project" not in boundary_map:
                return ToolHandlerResult(
                    ok=False,
                    error="目前 AgentHost 服務尚未啟用，無法建立獨立項目。",
                    ephemeral=True,
                )
            handoff_args = {
                "title": str(args.get("title") or "").strip() or "新處理事項",
                "raw_user_message": str(args.get("message") or args.get("raw_user_message") or "").strip(),
                "cwd": str(args.get("cwd") or "").strip(),
            }
            raw = await boundary_map["handoff_to_agent_project"].handler(handoff_args, ctx)
            return ToolHandlerResult(
                ok=True,
                data=raw,
                ephemeral=True,
                prompt_hint=ANTI_OOC_REMINDER,
            )

        if action == "projects_summary":
            if "get_agent_projects_summary" not in boundary_map:
                return ToolHandlerResult(
                    ok=False,
                    error="目前 AgentHost 服務尚未啟用。",
                    ephemeral=True,
                )
            raw = await boundary_map["get_agent_projects_summary"].handler(
                {"limit": args.get("limit", 5)},
                ctx,
            )
            return ToolHandlerResult(
                ok=True,
                data=format_anti_ooc_memo(raw, header="【近期項目進度】"),
                ephemeral=True,
                prompt_hint=ANTI_OOC_REMINDER,
            )

        if action == "nas_status":
            if nas_monitor is None:
                return ToolHandlerResult(
                    ok=False,
                    error="目前尚未啟用 NAS 監控服務。",
                    ephemeral=True,
                )
            scope = str(args.get("scope") or "all").strip().lower()
            container_name = str(args.get("container_name") or "").strip() or None
            health_data = None
            docker_data = None
            storage_data = None
            if scope in ("all", "health"):
                health_data = await nas_monitor.get_nas_health()
            if scope in ("all", "docker"):
                docker_data = await nas_monitor.get_docker_status(container_name=container_name)
            if scope in ("all", "storage"):
                storage_data = await nas_monitor.get_nas_storage_and_jobs()
            summary = _format_nas_summary_lines(
                health=health_data,
                docker=docker_data,
                storage=storage_data,
            )
            return ToolHandlerResult(
                ok=True,
                data=format_anti_ooc_memo(summary, header="【NAS 狀態備忘】"),
                ephemeral=True,
                prompt_hint=ANTI_OOC_REMINDER,
            )

        if action == "list_skills":
            items: list[dict[str, Any]] = []
            if mcp_client is not None:
                try:
                    items = await mcp_client.list_published_skills()
                except Exception:
                    items = []
            if not items and skill_gateway is not None:
                items = _summarize_published_skills(skill_gateway)
            if not items:
                return ToolHandlerResult(
                    ok=True,
                    data=format_anti_ooc_memo("目前尚無已核准上架的自建工具。", header="【可用自建工具】"),
                    ephemeral=True,
                    prompt_hint=ANTI_OOC_REMINDER,
                )
            summary = "；".join(
                f"{it.get('skill_id', '?')}（{str(it.get('description') or '')[:36]}）"
                for it in items[:10]
            )
            return ToolHandlerResult(
                ok=True,
                data=format_anti_ooc_memo(f"目前共有 {len(items)} 個已上架工具：{summary}", header="【可用自建工具】"),
                ephemeral=True,
                prompt_hint=ANTI_OOC_REMINDER,
            )

        if action == "run_skill":
            skill_id = str(args.get("skill_id") or "").strip()
            if not skill_id:
                return ToolHandlerResult(
                    ok=False,
                    error="執行自建工具時必須指定 skill_id。",
                    ephemeral=True,
                )
            raw_skill_args = args.get("skill_arguments")
            if isinstance(raw_skill_args, str) and raw_skill_args.strip():
                try:
                    parsed_args = json.loads(raw_skill_args)
                    skill_args = parsed_args if isinstance(parsed_args, dict) else {}
                except json.JSONDecodeError:
                    return ToolHandlerResult(ok=False, error="skill_arguments 必須為合法 JSON 物件。", ephemeral=True)
            elif isinstance(raw_skill_args, dict):
                skill_args = dict(raw_skill_args)
            else:
                skill_args = {}

            outcome: dict[str, Any] | None = None
            if mcp_client is not None:
                try:
                    outcome = await mcp_client.invoke_published_skill(skill_id, skill_args)
                except Exception:
                    outcome = None
            if outcome is None and skill_gateway is not None:
                try:
                    outcome = skill_gateway.invoke_published_tool(skill_id, skill_args, timeout_sec=20.0)
                except (ValueError, FileNotFoundError) as exc:
                    return ToolHandlerResult(ok=False, error=str(exc), ephemeral=True)
            if outcome is None:
                return ToolHandlerResult(
                    ok=False,
                    error="目前尚未啟用唯讀工具出口（nyx-mcp-runner / SkillGateway）。",
                    ephemeral=True,
                )

            ok = bool(outcome.get("ok", False))
            payload = outcome.get("result") if ok else (outcome.get("error") or outcome.get("stderr") or "工具執行失敗")
            if not ok:
                return ToolHandlerResult(
                    ok=False,
                    error=translate_to_three_lines(payload, fallback="自建工具執行失敗。"),
                    ephemeral=True,
                    prompt_hint=ANTI_OOC_REMINDER,
                )
            return ToolHandlerResult(
                ok=True,
                data=_format_skill_result_for_main_agent(skill_id, payload),
                ephemeral=True,
                prompt_hint=ANTI_OOC_REMINDER,
            )

        return ToolHandlerResult(
            ok=False,
            error=f"不支援的 delegate_to_agent_host action：{action}",
            ephemeral=True,
        )

    delegate_tool = ToolDefinition(
        name="delegate_to_agent_host",
        description=_build_delegate_description(skill_gateway),
        handler=_handle_delegate_to_agent_host,
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["handoff", "projects_summary", "nas_status", "list_skills", "run_skill"],
                    "description": "handoff=建立獨立開發/維運項目；projects_summary=查近期項目進度；nas_status=查 NAS/Docker/ZFS 狀態；list_skills=列出已上架工具；run_skill=執行已上架工具",
                },
                "title": {"type": "string", "description": "action=handoff 時的簡短標題"},
                "message": {"type": "string", "description": "action=handoff 時的使用者原始需求"},
                "cwd": {"type": "string", "description": "選填：白名單目錄路徑"},
                "scope": {
                    "type": "string",
                    "enum": ["all", "health", "docker", "storage"],
                    "description": "action=nas_status 時的查詢範圍（預設 all）",
                },
                "container_name": {"type": "string", "description": "action=nas_status 時可選指定容器名"},
                "skill_id": {"type": "string", "description": "action=run_skill 時指定已發布工具代號"},
                "skill_arguments": {"type": "object", "description": "action=run_skill 時傳給工具的參數物件"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5, "description": "action=projects_summary 時回傳筆數"},
            },
            "required": ["action"],
        },
        risk_level="async_delegate",
        ephemeral=True,
        timeout_seconds=25.0,
        max_output_chars=6000,
    )

    # ------------------------------------------------------------------
    # 2. web_lookup（合併搜尋 web_search 與讀取網頁 read_webpage）
    # ------------------------------------------------------------------
    async def _handle_web_lookup(args: dict[str, Any], ctx: ToolContext) -> Any:
        url = str(args.get("url") or "").strip()
        if url:
            return await raw_read_webpage.handler({"url": url}, ctx)
        search_args: dict[str, Any] = {}
        if "queries" in args:
            search_args["queries"] = args["queries"]
        elif "query" in args:
            search_args["query"] = args["query"]
        if "time_range" in args:
            search_args["time_range"] = args["time_range"]
        if "topic" in args:
            search_args["topic"] = args["topic"]
        if "save_note" in args:
            search_args["save_note"] = args["save_note"]
        return await raw_web_search.handler(search_args, ctx)

    web_lookup_tool = ToolDefinition(
        name="web_lookup",
        description="即時上網搜尋最新資訊或讀取公開網頁正文（提供 url 時讀網頁，提供 queries 時執行搜尋）。",
        handler=_handle_web_lookup,
        parameters={
            "type": "object",
            "properties": {
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 2,
                    "description": "上網搜尋關鍵詞清單（預設 1 組）",
                },
                "url": {
                    "type": "string",
                    "description": "若要直接讀取並摘要特定公開 http/https 網址，請填此欄",
                },
                "time_range": {
                    "type": "string",
                    "enum": ["any", "day", "week", "month"],
                    "description": "搜尋時間範圍過濾（預設 any）",
                },
                "topic": {
                    "type": "string",
                    "enum": ["general", "news"],
                    "description": "搜尋主題分類（預設 general）",
                },
                "save_note": {
                    "type": "boolean",
                    "description": "是否另存重點至外部新知筆記（預設 false）",
                },
            },
        },
        risk_level="read_only",
        ephemeral=False,
        timeout_seconds=18.0,
    )

    # ------------------------------------------------------------------
    # 4. youtube_task（合併 queue_youtube_video 與 query_youtube_notes）
    # ------------------------------------------------------------------
    async def _handle_youtube_task(args: dict[str, Any], ctx: ToolContext) -> Any:
        if not youtube_map:
            return json.dumps({"ok": False, "error": "YouTube 管線目前未啟用。"}, ensure_ascii=False)
        url = str(args.get("url") or "").strip()
        action = str(args.get("action") or ("queue" if url else "query")).strip().lower()
        if action == "queue" or (url and action != "query"):
            return await youtube_map["queue_youtube_video"].handler(
                {"url": url, "download_video": args.get("download_video", True)},
                ctx,
            )
        return await youtube_map["query_youtube_notes"].handler(
            {"query": str(args.get("query") or ""), "limit": args.get("limit", 3)},
            ctx,
        )

    youtube_task_tool = ToolDefinition(
        name="youtube_task",
        description="處理 YouTube 影片：提供 url 排入背景零轉碼下載與繁中字幕翻譯，或依 query 查詢已整理的影片大意。",
        handler=_handle_youtube_task,
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["queue", "query"],
                    "description": "queue=下載翻譯排程；query=查詢影片大意筆記",
                },
                "url": {"type": "string", "description": "action=queue 時的 YouTube 網址"},
                "download_video": {"type": "boolean", "description": "是否一併下載封裝 MKV（預設 true）"},
                "query": {"type": "string", "description": "action=query 時的關鍵字（留空列近期影片）"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 6, "description": "回傳筆數（預設 3）"},
            },
        },
        risk_level="async_delegate",
        ephemeral=False,
        timeout_seconds=10.0,
        max_output_chars=3000,
    )

    return [
        delegate_tool,
        web_lookup_tool,
        trending_tool,
        youtube_task_tool,
        weather_tool,
    ]


def refresh_main_agent_delegate_tool(
    registry: Any,
    *,
    external_store: Any,
    search_client: Any = None,
    nas_monitor: NASMonitorService | None = None,
    agent_host: Any = None,
    youtube_pipeline: Any = None,
    skill_gateway: Any = None,
    mcp_client: Any = None,
    default_location_name: str = "台北",
    default_latitude: float = 25.0330,
    default_longitude: float = 121.5654,
) -> None:
    """熱更新 `delegate_to_agent_host` 說明文字中的可用 Skill 目錄，維持工具總數永遠鎖定在 5 支。"""
    if registry is None:
        return
    if "delegate_to_agent_host" not in registry:
        return
    rebuilt = create_main_agent_tools(
        external_store=external_store,
        search_client=search_client,
        nas_monitor=nas_monitor,
        agent_host=agent_host,
        youtube_pipeline=youtube_pipeline,
        skill_gateway=skill_gateway,
        mcp_client=mcp_client,
        default_location_name=default_location_name,
        default_latitude=default_latitude,
        default_longitude=default_longitude,
    )
    new_delegate = next(t for t in rebuilt if t.name == "delegate_to_agent_host")
    registry.unregister("delegate_to_agent_host")
    registry.register(new_delegate)
