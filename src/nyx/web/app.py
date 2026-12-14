"""Nyx 輕量 FastAPI + WebSocket Web 測試與記憶狀態檢視服務。

提供端點：
- `GET /`：單一靜態 HTML 雙欄測試介面（`static/index.html`，零前端打包工具）。
- `GET /api/characters`：回傳可用角色清單（kuro / haruka / rin）。
- `POST /api/sessions/new`：強制為指定角色開啟全新短期聊天視窗（session_id）。
- `GET /api/debug/memory/{character_id}`：檢視該角色的短期視窗、core_memory、diaries 與系統護欄狀態。
- `POST /api/debug/extract/{character_id}`：手動立即觸發一次 Post-Turn Extraction。
- `POST /api/debug/dream/{character_id}`：手動立即觸發一次 DreamCycle 角色日記生成。
- `WS /ws/chat/{character_id}`：串流對話並即時回傳 TTFT（首字延遲）與 Total（總耗時）。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hmac
import json
import re
import tempfile
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from nyx.agent import (
    AgentHost,
    AgyCliRunner,
    DualEngineDispatcher,
    OpsPiRunner,
    SkillPromoter,
    ThreeTierRouter,
    list_worker_engine_specs,
    load_routing_policy,
)
from nyx.characters import CharacterRegistry, load_characters
from nyx.config import Settings, get_settings
from nyx.core import (
    DEFAULT_DAILY_BG_LLM_LIMIT,
    ChatService,
    DailyLLMBudgetGuard,
    DreamCycleScheduler,
    ExaTrendCollector,
    GeminiSearchTrendCollector,
    MemoryRetrievalGate,
    PostTurnExtractor,
    RawTrendItem,
    TrendRadarScheduler,
    TrendRadarService,
    YouTubeDailyQuotaGuard,
    YouTubePipelineService,
    parse_optional_trend_categories,
    parse_schedule_slots,
    parse_trend_categories,
)
from nyx.core.chat_service import ChatTurnResult
from nyx.core.scheduler_ports import (
    BaseNotifier,
    BasePersonalScheduler,
    DisabledPersonalScheduler,
    NoopNotifier,
    build_phase4_reserved_capabilities,
)
from nyx.live2d import (
    DEFAULT_FRAMING,
    Live2DBindingStore,
    Live2DModelInspector,
    merge_binding_into_emotion_profile,
    normalize_framing,
    validate_model_id,
)
from nyx.llm import (
    VALID_LLM_SLOTS,
    BaseLLMProvider,
    LLMOpsDatabase,
    LLMOpsError,
    LLMProviderError,
    LLMRouter,
    ProfileCreateOrUpdate,
    RuntimeSettingsStore,
    create_background_llm_provider,
    create_llm_provider,
    export_pricing_catalog,
)
from nyx.memory import (
    TREND_CATEGORY_LABELS,
    AttachmentRef,
    Database,
    ExternalKnowledgeStore,
    FTSMemoryRetriever,
    IncognitoSessionStore,
    LongTermMemoryStore,
    MediaStore,
    SessionStore,
)
from nyx.memory.media_store import MIME_TO_EXTENSION, MediaStoreError
from nyx.tools import (
    ExaSearchClient,
    GeminiWebSearchClient,
    NASMonitorService,
    SandboxMCPClient,
    ToolRegistry,
    ToolStatusEvent,
    WebSearchService,
    create_main_agent_tools,
    create_nas_monitoring_tools,
    create_sandbox_skill_tools,
    create_web_and_daily_tools,
    create_youtube_tools,
    refresh_main_agent_delegate_tool,
    refresh_sandbox_skill_tools,
)
from nyx.tools.agent_tools import create_agent_boundary_tools
from nyx.ops.diun import DiunUpdateStore
from nyx.ops import (
    OpsBridgeAuthError,
    OpsBridgeClient,
    OpsBridgeCooldownError,
    OpsBridgeError,
    OpsBridgeModuleDisabledError,
    OpsBridgeNotFoundError,
    OpsBridgeOfflineError,
)
from nyx.tts import (
    BaseTTSLifecycleController,
    BaseTTSProvider,
    BibiboboVoiceStore,
    DisabledTTSLifecycleController,
    FallbackTTSProvider,
    InMemoryAudioCache,
    TTSLifecycleError,
    TTSSynthesisRequest,
    create_tts_lifecycle_controller,
    create_tts_provider,
    synth_bibibobo_wav,
)


class NewSessionRequest(BaseModel):
    """強制建立新聊天視窗的請求格式。"""

    character_id: str = Field(..., description="目標角色 ID（如 kuro、haruka、rin）")


class CreateCoreMemoryRequest(BaseModel):
    """手動新增單筆核心記憶的請求格式。"""

    content: str = Field(..., description="核心記憶內文（不可為空白）")
    keywords: list[str] | str = Field(
        default="",
        description="選填關鍵詞（字串陣列或以空白／逗號分隔的字串）",
    )


class UpdateCoreMemoryRequest(BaseModel):
    """手動編輯核心記憶的請求格式（可只傳 content 或 keywords 其中之一）。"""

    content: str | None = Field(default=None, description="更新後的核心記憶內文")
    keywords: list[str] | str | None = Field(
        default=None,
        description="更新後的關鍵詞（字串陣列或以空白／逗號分隔的字串）",
    )


class IngestTrendItemPayload(BaseModel):
    """單筆外部熱點／貼文投餵格式（預留給未來錯峰 Threads 原生流或 RSS 腳本使用）。"""

    title: str = Field(..., description="貼文標題或迷因主題")
    snippet: str = Field(..., description="重點摘要或貼文節錄")
    category: str = Field(default="tw_meme", description="分類（tw_meme / acg / ai_tech / general）")
    source: str = Field(default="threads", description="來源識別（如 threads / ptt / rss / manual）")
    url: str = Field(default="", description="選填來源網址")
    likes: int = Field(default=0, ge=0, description="選填按讚／互動數（用於熱度加權）")
    published_at: str = Field(
        default="",
        description="選填原文章／原貼文撰寫時間（YYYY-MM-DD 或 ISO 8601，用於時效新鮮度加權）",
    )


class IngestTrendsRequest(BaseModel):
    """批次投餵外部熱點並執行語意歸併與重複加權的請求格式。"""

    items: list[IngestTrendItemPayload] = Field(..., min_length=1, description="原始熱點素材清單")
    use_llm: bool = Field(default=True, description="是否使用背景便宜模型做語意歸併（False 改走純規則去重）")


AGENT_PROJECT_STATUSES: frozenset[str] = frozenset({"open", "archived"})
LEGACY_AGENT_PROJECT_STATUSES: frozenset[str] = frozenset(
    {"open", "active", "waiting_approval", "completed", "failed", "archived"}
)


class CreateAgentProjectRequest(BaseModel):
    """手動建立新 Agent 項目聊天室的請求格式。"""

    title: str = Field(..., description="項目標題（不可為空白）")
    cwd: str | None = Field(default=None, description="選填：目標白名單專案目錄（留空則套用預設）")
    initial_message: str | None = Field(default=None, description="選填：首則初始需求訊息")
    source_character_id: str | None = Field(default=None, description="選填：來源日常角色 ID")


class UpdateAgentProjectRequest(BaseModel):
    """更新 Agent 項目名稱或狀態（如手動封存並回收 Workspace）的請求格式。"""

    title: str | None = Field(default=None, description="更新後的項目標題")
    status: Literal["open", "archived"] | None = Field(
        default=None,
        description="更新後的二元生命週期狀態（open 為進行中；archived 為封存）",
    )


class AgentJobDecisionRequest(BaseModel):
    """提交網頁端審批決策的請求格式。"""

    decision: Literal["approved", "rejected", "manual_input"] = Field(
        ...,
        description="審批決策：approved / rejected / manual_input",
    )
    note: str = Field(default="", description="選填：補充說明或 manual_input 透傳給子 Agent 的指示")


class CreateAgentNoteRequest(BaseModel):
    """新增跨項目技術備忘的請求格式。"""

    scope: str = Field(default="global", description="作用範圍：'global' 或正規化後的白名單 cwd 路徑")
    title: str = Field(..., description="備忘標題（不可為空白）")
    content: str = Field(..., description="備忘內容（不可為空白）")
    enabled: bool = Field(default=True, description="是否啟用注入")


class UpdateAgentNoteRequest(BaseModel):
    """更新跨項目技術備忘的請求格式。"""

    scope: str | None = Field(default=None, description="更新後的作用範圍")
    title: str | None = Field(default=None, description="更新後的備忘標題")
    content: str | None = Field(default=None, description="更新後的備忘內容")
    enabled: bool | None = Field(default=None, description="更新後的啟用狀態")


class CreateLLMProfileRequest(BaseModel):
    """新增模型設定檔的請求格式（僅接受金鑰環境變數名，嚴禁明文金鑰）。"""

    id: str = Field(..., description="唯一設定檔 ID（例如 groq-translate）")
    display_name: str = Field(..., description="UI 顯示名稱")
    provider_type: str = Field(..., description="供應商類型：gemini 或 openai_compat")
    model_id: str = Field(..., description="實際呼叫的模型 ID")
    base_url: str | None = Field(default=None, description="openai_compat 專用 Base URL")
    api_key_ref: str = Field(..., description=".env.secrets 環境變數名稱（例如 GEMINI_API_KEY）")
    thinking_budget: int | None = Field(default=None, description="舊版思考預算（選填，向下相容）")
    thinking_level: str = Field(default="low", description="預設思考程度：low / off / medium / high / default（Gemini 3.8/4 自動防呆改為 low）")
    service_tier: str = Field(default="standard", description="處理層級：standard（標準）或 flex（彈性半價）")
    input_price_per_1m: float = Field(default=0.0, ge=0.0)
    cached_price_per_1m: float = Field(default=0.0, ge=0.0)
    output_price_per_1m: float = Field(default=0.0, ge=0.0)
    thinking_price_per_1m: float = Field(default=0.0, ge=0.0)
    is_enabled: bool = Field(default=True)


class PatchLLMProfileRequest(BaseModel):
    """部分更新模型設定檔的請求格式。"""

    display_name: str | None = None
    provider_type: str | None = None
    model_id: str | None = None
    base_url: str | None = None
    api_key_ref: str | None = None
    thinking_budget: int | None = None
    clear_thinking_budget: bool = False
    thinking_level: str | None = None
    service_tier: str | None = None
    input_price_per_1m: float | None = Field(default=None, ge=0.0)
    cached_price_per_1m: float | None = Field(default=None, ge=0.0)
    output_price_per_1m: float | None = Field(default=None, ge=0.0)
    thinking_price_per_1m: float | None = Field(default=None, ge=0.0)
    is_enabled: bool | None = None


class DiscoverModelsRequest(BaseModel):
    """探測遠端可用模型清單的請求格式（僅接收金鑰環境變數名，嚴禁明文金鑰）。"""

    provider: str = Field(..., description="供應商類型：gemini 或 openai_compat")
    api_key_env: str = Field(default="", description=".env.secrets 環境變數名稱（例如 GEMINI_API_KEY）")
    base_url: str | None = Field(default=None, description="openai_compat 專用 Base URL")


class RoutingSlotPayload(BaseModel):
    """單一槽位路由設定（含槽位專屬思考程度）。"""

    profile_id: str
    fallback_profile_id: str | None = None
    thinking_level: str | None = None


class UpdateLLMRoutingRequest(BaseModel):
    """熱更新功能槽位路由的請求格式（支援單槽或批次更新）。"""

    slot: str | None = None
    profile_id: str | None = None
    fallback_profile_id: str | None = None
    thinking_level: str | None = None
    routes: dict[str, RoutingSlotPayload] | None = None


class PatchRuntimeSettingsRequest(BaseModel):
    """免重啟熱切換執行期開關（外部迷因熱度榜、長期掛機模式與 AGY CLI 模型／思考強度）的請求格式。"""

    trend_radar_enabled: bool | None = Field(
        default=None,
        description="是否啟用外部迷因熱度榜排程、手動更新、迷因庫衰減與詞典查詢",
    )
    standby_mode_enabled: bool | None = Field(
        default=None,
        description="是否啟用長期掛機模式（凍結 DreamCycle 日記與核心記憶衰減；解除時自動平移時間補償）",
    )
    agy_model: str | None = Field(
        default=None,
        description="選填：AGY CLI 執行模型 ID（空字串表跟隨預設，例如 gemini-4-hydrogen-medium）",
    )
    agy_effort: str | None = Field(
        default=None,
        description="選填：AGY CLI 思考強度（空字串|none|low|medium|high|xhigh|max）",
    )


class PutLive2DBindingRequest(BaseModel):
    """熱更新單一角色 Live2D 模型、表情／動作映射與構圖微調的請求格式。"""

    model_id: str = Field(..., description="目標模型資料夾名稱（位於 static/live2d/models/<model_id>/）")
    expression_map: dict[str, str] = Field(
        default_factory=dict,
        description="情緒標籤 -> 模型表情名稱映射（空字串表不套用預設表情）",
    )
    motion_map: dict[str, str] = Field(
        default_factory=dict,
        description="情緒標籤（含 idle）-> 動作群組規格（例如 Tap:0、Idle:0）",
    )
    framing: dict[str, float] = Field(
        default_factory=lambda: dict(DEFAULT_FRAMING),
        description="構圖微調（scale: 0.5~2.5，offset_x/offset_y: -0.5~0.5 相對容器比例）",
    )


def _error_envelope(
    status_code: int,
    code: str,
    message: str,
    *,
    extra: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """回傳第 3.1 節統一錯誤信封（絕不暴露 traceback、金鑰或區網拓撲）。"""
    err: dict[str, Any] = {"code": code, "message": message}
    if extra:
        err.update(extra)
    return JSONResponse(
        status_code=status_code,
        content={"error": err},
        headers=headers,
    )


# WebSocket 多模態圖片上傳保護上限（兼顧低配 NAS 記憶體與 Gemini API 穩定性）
MAX_WS_IMAGES_PER_TURN: int = 4
MAX_WS_IMAGE_BYTES: int = 8 * 1024 * 1024  # 單張上限 8MB
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_MD_CODE_RE = re.compile(r"`([^`]+)`")


def _strip_markdown_for_tts(text: str) -> str:
    """移除送往 TTS 的 Markdown 強調符號（如 **《鏈鋸人》**），保留乾淨口語文字。"""
    cleaned = _MD_BOLD_RE.sub(r"\1", text)
    cleaned = _MD_CODE_RE.sub(r"\1", cleaned)
    return cleaned.strip()


def _serialize_attachments(attachments: tuple[AttachmentRef, ...] | list[AttachmentRef]) -> list[dict[str, Any]]:
    """將訊息附件參照序列化為前端可渲染的精簡清單。"""
    result: list[dict[str, Any]] = []
    for att in attachments:
        rel = str(att.relative_path or "").lstrip("/")
        result.append(
            {
                "kind": att.kind,
                "mime_type": att.mime_type,
                "filename": att.original_filename,
                "url": f"/api/media/{rel}" if rel else "",
            }
        )
    return result


def _decode_ws_images_to_temp_files(
    raw_images: Any,
    temp_dir: Path,
) -> list[Path]:
    """將 WebSocket 傳入的 Base64 圖片陣列驗證並暫存為本機檔案，供 ChatService 多模態管線使用。"""
    if not raw_images:
        return []
    if not isinstance(raw_images, list):
        raise ValueError("images 欄位格式必須為陣列")
    if len(raw_images) > MAX_WS_IMAGES_PER_TURN:
        raise ValueError(f"單次最多僅支援附帶 {MAX_WS_IMAGES_PER_TURN} 張圖片")

    saved_paths: list[Path] = []
    for idx, entry in enumerate(raw_images):
        if not isinstance(entry, dict):
            raise ValueError(f"第 {idx + 1} 張圖片格式不正確")

        mime_type = str(entry.get("mime_type", "") or "").strip().lower()
        b64_data = str(entry.get("data_base64", "") or "").strip()
        data_url = str(entry.get("data_url", "") or "").strip()

        if data_url and not b64_data:
            if not data_url.startswith("data:") or ";base64," not in data_url:
                raise ValueError(f"第 {idx + 1} 張圖片的 data_url 格式不正確")
            header, b64_data = data_url.split(";base64,", maxsplit=1)
            if not mime_type:
                mime_type = header[5:].strip().lower()

        if not mime_type.startswith("image/"):
            raise ValueError(f"僅支援圖片檔案（image/*），收到：{mime_type or '未知格式'}")
        if not b64_data:
            raise ValueError(f"第 {idx + 1} 張圖片缺少編碼內容")

        try:
            raw_bytes = base64.b64decode(b64_data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"第 {idx + 1} 張圖片 Base64 解碼失敗") from exc

        if not raw_bytes:
            raise ValueError(f"第 {idx + 1} 張圖片內容為空")
        if len(raw_bytes) > MAX_WS_IMAGE_BYTES:
            raise ValueError(f"第 {idx + 1} 張圖片超過單張 8MB 上限，請壓縮後再傳")

        orig_name = Path(str(entry.get("filename", "") or "")).name
        ext = Path(orig_name).suffix.lower() if orig_name else ""
        if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}:
            ext = MIME_TO_EXTENSION.get(mime_type, ".jpg")
        target = temp_dir / f"upload_{idx + 1}_{uuid.uuid4().hex[:6]}{ext}"
        target.write_bytes(raw_bytes)
        saved_paths.append(target)

    return saved_paths


def _serialize_trend_item(item: Any) -> dict[str, Any]:
    """統一序列化外部熱點條目供熱度榜 API 回傳。"""
    return {
        "id": item.id,
        "category": item.category,
        "category_label": TREND_CATEGORY_LABELS.get(item.category, item.category),
        "title": item.title,
        "summary": item.summary,
        "meme_usage": item.meme_usage,
        "keywords": item.keywords,
        "heat_score": item.heat_score,
        "mention_count": item.mention_count,
        "sources": [s.to_dict() for s in item.sources],
        "distinct_sources": list(item.distinct_source_names),
        "status": item.status,
        "first_seen_at": item.first_seen_at,
        "last_seen_at": item.last_seen_at,
        "surfaced_at": item.surfaced_at,
    }


def _serialize_core_item(item: Any) -> dict[str, Any]:
    """統一序列化核心記憶條目供除錯與手動管理端點回傳。"""
    return {
        "id": item.id,
        "content": item.content,
        "keywords": item.keywords,
        "status": item.status,
        "weight": item.weight,
        "superseded_by": item.superseded_by,
        "last_mentioned_at": item.last_mentioned_at,
        "valid_until": item.valid_until,
        "updated_at": item.updated_at,
    }


@dataclass
class AppContainer:
    """集中管理 FastAPI 生命週期內的共用核心服務實例。"""

    settings: Settings
    database: Database
    registry: CharacterRegistry
    session_store: SessionStore
    long_term_store: LongTermMemoryStore
    media_store: MediaStore
    budget_guard: DailyLLMBudgetGuard
    provider: BaseLLMProvider | None
    provider_error: str | None
    post_turn_extractor: PostTurnExtractor | None
    dream_scheduler: DreamCycleScheduler | None
    chat_service: ChatService | None
    tool_registry: ToolRegistry | None = None
    external_store: ExternalKnowledgeStore | None = None
    trend_radar_service: TrendRadarService | None = None
    trend_radar_scheduler: TrendRadarScheduler | None = None
    nas_monitor: NASMonitorService | None = None
    incognito_store: IncognitoSessionStore = field(default_factory=IncognitoSessionStore)
    tts_client: BaseTTSProvider | None = None
    bibibobo_store: BibiboboVoiceStore = field(default_factory=BibiboboVoiceStore)
    ops_bridge: OpsBridgeClient | None = None
    tts_lifecycle: BaseTTSLifecycleController = field(default_factory=DisabledTTSLifecycleController)
    audio_cache: InMemoryAudioCache = field(default_factory=InMemoryAudioCache)
    agent_host: AgentHost | None = None
    llm_router: LLMRouter | None = None
    runtime_settings: RuntimeSettingsStore | None = None
    youtube_pipeline: YouTubePipelineService | None = None
    live2d_inspector: Live2DModelInspector | None = None
    live2d_binding_store: Live2DBindingStore | None = None
    search_service: WebSearchService | None = None
    sandbox_mcp_client: SandboxMCPClient | None = None
    personal_scheduler: BasePersonalScheduler = field(default_factory=DisabledPersonalScheduler)
    notifier: BaseNotifier = field(default_factory=NoopNotifier)


def _get_container(app: FastAPI) -> AppContainer:
    container: AppContainer | None = getattr(app.state, "nyx", None)
    if container is None:
        raise HTTPException(status_code=503, detail="Nyx 核心服務尚未完成初始化")
    return container


def _require_agent_host(container: AppContainer) -> AgentHost:
    if container.agent_host is None:
        raise HTTPException(status_code=503, detail="AgentHost 服務尚未完成初始化")
    return container.agent_host


def _require_valid_character(container: AppContainer, character_id: str) -> None:
    if character_id not in container.registry:
        available = ", ".join(container.registry.ids())
        raise HTTPException(
            status_code=404,
            detail=f"找不到角色 '{character_id}'，目前可用角色：{available}",
        )


def create_app(
    *,
    settings: Settings | None = None,
    provider: BaseLLMProvider | None = None,
    summarizer_provider: BaseLLMProvider | None = None,
    tool_registry: ToolRegistry | None = None,
    search_client: WebSearchService | GeminiWebSearchClient | None = None,
    nas_monitor: NASMonitorService | None = None,
    incognito_store: IncognitoSessionStore | None = None,
    tts_client: BaseTTSProvider | None = None,
    ops_bridge_client: OpsBridgeClient | None = None,
    tts_lifecycle: BaseTTSLifecycleController | None = None,
    audio_cache: InMemoryAudioCache | None = None,
    agent_host: AgentHost | None = None,
    llm_router: LLMRouter | None = None,
    youtube_pipeline: YouTubePipelineService | None = None,
    sandbox_mcp_client: SandboxMCPClient | None = None,
    trend_collectors: list[Any] | None = None,
    daily_bg_llm_limit: int = DEFAULT_DAILY_BG_LLM_LIMIT,
    enable_dream_loop: bool = True,
    enable_trend_loop: bool | None = None,
    static_dir: Path | None = None,
) -> FastAPI:
    """建立 Nyx FastAPI 應用程式實例（支援注入暫存設定與 Mock Provider 進行測試）。"""
    resolved_settings = settings or get_settings()
    resolved_static_dir = (
        static_dir.resolve()
        if static_dir is not None
        else (resolved_settings.project_root / "static").resolve()
    )

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        registry = load_characters(resolved_settings.resolved_characters_dir)
        db = Database(resolved_settings.resolved_db_path)
        await db.connect()

        session_store = SessionStore(db)
        effective_incognito_store = incognito_store if incognito_store is not None else IncognitoSessionStore()
        long_term_store = LongTermMemoryStore(db)
        external_store = ExternalKnowledgeStore(db)
        media_store = MediaStore(resolved_settings.resolved_media_dir)
        budget_guard = DailyLLMBudgetGuard(daily_limit=daily_bg_llm_limit)

        # 初始化獨立 LLMRouter 與 data/llm_ops.db（與 nyx.db / agent.db 徹底分檔隔離）
        owns_llm_router = llm_router is None
        if (
            "llm_ops_db_path" not in resolved_settings.model_fields_set
            and resolved_settings.db_path.is_absolute()
        ):
            effective_llm_ops_db_path = resolved_settings.resolved_db_path.parent / "llm_ops.db"
        else:
            effective_llm_ops_db_path = resolved_settings.resolved_llm_ops_db_path

        effective_llm_router = llm_router
        if effective_llm_router is None:
            effective_llm_router = LLMRouter(
                db=LLMOpsDatabase(effective_llm_ops_db_path),
                settings=resolved_settings,
            )
            await effective_llm_router.initialize()

        # 初始化執行期動態開關存儲（存於 llm_ops.db 的 runtime_settings 表）
        async def _shift_memories_on_resume(delta: Any, now_utc: datetime) -> int:
            return await long_term_store.shift_active_core_memories_last_mentioned(
                delta,
                now=now_utc,
            )

        runtime_settings_store = RuntimeSettingsStore(
            effective_llm_router.database,
            default_trend_radar_enabled=resolved_settings.enable_trend_radar,
            default_standby_mode_enabled=False,
            default_agy_model=resolved_settings.agy_cli_model,
            default_agy_effort=resolved_settings.agy_cli_effort,
            on_standby_resume=_shift_memories_on_resume,
        )
        await runtime_settings_store.initialize()

        active_provider: BaseLLMProvider | None = provider
        provider_error: str | None = None
        if active_provider is None:
            # 驗證預設金鑰可用性並取得可熱切換的 main_chat 動態代理
            try:
                create_llm_provider(resolved_settings)
                active_provider = effective_llm_router.get_provider("main_chat")
            except LLMProviderError as exc:
                # 若預設 .env 未填但 llm_ops.db 已有可用路由，仍允許啟動
                main_prof = effective_llm_router.get_slot_profile("main_chat")
                if main_prof is not None and effective_llm_router.resolve_api_key(main_prof.api_key_ref):
                    active_provider = effective_llm_router.get_provider("main_chat")
                else:
                    provider_error = str(exc)

        bg_provider = summarizer_provider
        if bg_provider is None and active_provider is not None:
            if provider is not None:
                bg_provider = active_provider
            else:
                bg_provider = effective_llm_router.get_provider("background")

        agent_llm_provider: BaseLLMProvider | None = (
            provider
            if provider is not None
            else (
                effective_llm_router.get_provider("agent")
                if active_provider is not None
                else None
            )
        )

        owns_search_service = False
        effective_search_client: WebSearchService | GeminiWebSearchClient | None = search_client
        effective_search_service: WebSearchService | None = (
            search_client if isinstance(search_client, WebSearchService) else None
        )
        if effective_search_client is None:
            gemini_fallback = GeminiWebSearchClient(
                api_key=resolved_settings.gemini_api_key,
                model=resolved_settings.gemini_bg_model.strip() or resolved_settings.gemini_model,
                fallback_model=resolved_settings.gemini_model,
                budget_guard=budget_guard,
                router=effective_llm_router,
                preferred_profile_id=resolved_settings.web_search_grounding_profile_id,
            )
            effective_search_service = WebSearchService(
                exa_client=ExaSearchClient(
                    api_key=resolved_settings.exa_api_key,
                    router=effective_llm_router,
                ),
                gemini_fallback=gemini_fallback,
                router=effective_llm_router,
                synthesizer_provider=summarizer_provider,
                chat_daily_guard=DailyLLMBudgetGuard(daily_limit=resolved_settings.exa_daily_chat_limit),
                trend_daily_guard=DailyLLMBudgetGuard(daily_limit=resolved_settings.exa_daily_trend_limit),
                monthly_budget_usd=resolved_settings.exa_monthly_budget_usd,
                trend_monthly_budget_usd=resolved_settings.exa_trend_monthly_budget_usd,
                search_type=resolved_settings.exa_search_type,
            )
            effective_search_client = effective_search_service
            owns_search_service = True

        owns_ops_bridge = ops_bridge_client is None
        effective_ops_bridge = (
            ops_bridge_client
            if ops_bridge_client is not None
            else OpsBridgeClient(
                base_url=resolved_settings.ops_bridge_url,
                token=resolved_settings.ops_bridge_token,
                timeout_seconds=resolved_settings.ops_bridge_timeout_sec,
            )
        )

        effective_nas_monitor = nas_monitor
        if effective_nas_monitor is None:
            effective_nas_monitor = NASMonitorService(
                procfs_path=resolved_settings.nas_procfs_path,
                hwmon_path=resolved_settings.nas_hwmon_path,
                thermal_path=resolved_settings.nas_thermal_path,
                disk_mounts=resolved_settings.nas_disk_mounts,
                docker_proxy_url=resolved_settings.nas_docker_proxy_url,
                host_health_path=resolved_settings.resolved_nas_host_health_path,
                ops_bridge=effective_ops_bridge,
            )

        # 初始化獨立 AgentHost（使用獨立 agent.db，與 nyx.db 徹底分檔隔離）
        owns_agent_host = agent_host is None
        if (
            "agent_db_path" not in resolved_settings.model_fields_set
            and resolved_settings.db_path.is_absolute()
        ):
            # 測試或自訂 DB_PATH 未另外指定 AGENT_DB_PATH 時，與 nyx.db 置於同目錄分檔，避免污染工作區 data/
            effective_agent_db_path = resolved_settings.resolved_db_path.parent / "agent.db"
        else:
            effective_agent_db_path = resolved_settings.resolved_agent_db_path

        effective_agent_host = agent_host
        if effective_agent_host is None:
            resolved_routing_policy_path = resolved_settings._resolve_path(
                resolved_settings.routing_policy_path
            )
            dual_dispatcher: DualEngineDispatcher | None = None
            if resolved_settings.enable_dual_engine_runners:
                policy_cfg = load_routing_policy(resolved_routing_policy_path)
                router_inst = ThreeTierRouter(policy_cfg, classifier_llm=bg_provider)
                pi_ext_path = resolved_settings._resolve_path(resolved_settings.ops_pi_extension_path)
                bridge_for_runners = effective_ops_bridge if effective_ops_bridge.is_configured else None
                dual_dispatcher = DualEngineDispatcher(
                    router=router_inst,
                    pi_runner=OpsPiRunner(
                        pi_bin=resolved_settings.ops_pi_bin,
                        extension_path=pi_ext_path if pi_ext_path.is_file() else None,
                        project_root=resolved_settings.project_root,
                        ssot_root=resolved_settings.nyx_ssot_root,
                        ops_bridge=bridge_for_runners,
                    ),
                    agy_runner=AgyCliRunner(
                        agy_bin=resolved_settings.agy_cli_bin,
                        project_root=resolved_settings.project_root,
                        ssot_root=resolved_settings.nyx_ssot_root,
                        model_getter=lambda: runtime_settings_store.snapshot.agy_model,
                        effort_getter=lambda: runtime_settings_store.snapshot.agy_effort,
                        ops_bridge=bridge_for_runners,
                    ),
                )
            effective_agent_host = AgentHost(
                db_path=effective_agent_db_path,
                llm_provider=agent_llm_provider,
                bg_llm_provider=bg_provider,
                allowed_cwds=resolved_settings.agent_allowed_cwds,
                custom_high_risk_patterns=resolved_settings.parsed_agent_extra_risk_patterns,
                dual_dispatcher=dual_dispatcher,
                routing_policy_path=resolved_routing_policy_path,
            )
        agent_host_was_started = bool(getattr(effective_agent_host, "_started", False))
        await effective_agent_host.start()

        translation_provider: BaseLLMProvider | None = (
            summarizer_provider
            if summarizer_provider is not None
            else (
                effective_llm_router.get_provider("translation")
                if active_provider is not None
                else bg_provider
            )
        )
        effective_youtube_pipeline = youtube_pipeline
        if effective_youtube_pipeline is None:
            effective_youtube_pipeline = YouTubePipelineService(
                external_store=external_store,
                bg_provider=translation_provider,
                groq_api_key=(
                    effective_llm_router.resolve_api_key("GROQ_API_KEY")
                    or resolved_settings.groq_api_key
                ),
                groq_whisper_model=resolved_settings.groq_whisper_model,
                output_dir=resolved_settings.resolved_youtube_output_dir,
                quota_guard=YouTubeDailyQuotaGuard(
                    daily_limit=resolved_settings.youtube_daily_video_limit,
                ),
            )

        owns_sandbox_mcp = sandbox_mcp_client is None
        effective_sandbox_mcp: SandboxMCPClient | None = sandbox_mcp_client
        if effective_sandbox_mcp is None and resolved_settings.sandbox_mcp_url.strip():
            effective_sandbox_mcp = SandboxMCPClient(resolved_settings.sandbox_mcp_url.strip())

        effective_tool_registry = tool_registry
        if effective_tool_registry is None:
            # 主 Agent 防 OOC 固定 5 支高階入口（nas_tools 與已發布 Skill 一律收斂至 delegate_to_agent_host）
            from nyx.sandbox.skill_gateway import SkillExportGateway as _SkillExportGateway

            _startup_skill_root = resolved_settings._resolve_path(resolved_settings.sandbox_skills_root)
            _startup_skill_gw = _SkillExportGateway(_startup_skill_root, readonly=False)
            fastapi_app.state.sandbox_skill_gateway = _startup_skill_gw
            default_tools = create_main_agent_tools(
                external_store=external_store,
                search_client=effective_search_client if resolved_settings.enable_web_tools else None,
                nas_monitor=effective_nas_monitor if resolved_settings.enable_nas_tools else None,
                agent_host=effective_agent_host if resolved_settings.enable_agent_tools else None,
                youtube_pipeline=effective_youtube_pipeline if resolved_settings.enable_youtube_tools else None,
                skill_gateway=_startup_skill_gw,
                mcp_client=effective_sandbox_mcp,
                default_location_name=resolved_settings.default_location_name,
                default_latitude=resolved_settings.default_latitude,
                default_longitude=resolved_settings.default_longitude,
            )
            effective_tool_registry = ToolRegistry(default_tools)

        effective_collectors: list[Any]
        if trend_collectors is not None:
            effective_collectors = list(trend_collectors)
        elif isinstance(effective_search_client, WebSearchService):
            effective_collectors = [
                ExaTrendCollector(
                    effective_search_client,
                    provider=summarizer_provider,
                    gemini_categories=parse_optional_trend_categories(
                        resolved_settings.trend_radar_gemini_categories
                    ),
                )
            ]
        elif effective_search_client is not None and effective_search_client.is_available:
            effective_collectors = [GeminiSearchTrendCollector(effective_search_client)]
        else:
            effective_collectors = []

        trend_radar_service = TrendRadarService(
            store=external_store,
            provider=bg_provider,
            budget_guard=budget_guard,
            collectors=effective_collectors,
            categories=parse_trend_categories(resolved_settings.trend_radar_categories),
        )
        trend_radar_scheduler = TrendRadarScheduler(
            service=trend_radar_service,
            schedule_slots=parse_schedule_slots(resolved_settings.trend_radar_schedule),
            is_enabled_fn=runtime_settings_store.is_trend_radar_enabled,
        )

        post_turn_extractor: PostTurnExtractor | None = None
        dream_scheduler: DreamCycleScheduler | None = None
        chat_service: ChatService | None = None

        if active_provider is not None and bg_provider is not None:
            post_turn_extractor = PostTurnExtractor(
                store=long_term_store,
                provider=bg_provider,
                budget_guard=budget_guard,
            )
            dream_scheduler = DreamCycleScheduler(
                store=long_term_store,
                registry=registry,
                provider=bg_provider,
                budget_guard=budget_guard,
                is_standby_fn=runtime_settings_store.is_standby_mode_enabled,
            )
            chat_service = ChatService(
                registry=registry,
                session_store=session_store,
                incognito_store=effective_incognito_store,
                media_store=media_store,
                provider=active_provider,
                summarizer_provider=bg_provider,
                post_turn_extractor=post_turn_extractor,
                tool_registry=effective_tool_registry,
                external_store=external_store,
                enable_long_term_memory=True,
                history_window_size=resolved_settings.history_window_size,
                is_trend_radar_enabled=runtime_settings_store.is_trend_radar_enabled,
            )
            if enable_dream_loop:
                dream_scheduler.start()

        should_run_trend_loop = (
            enable_trend_loop
            if enable_trend_loop is not None
            else enable_dream_loop
        )
        if should_run_trend_loop:
            trend_radar_scheduler.start()

        diun_store_inst = DiunUpdateStore(
            protected_containers=resolved_settings.parsed_ops_protected_containers,
            persist_path=resolved_settings.resolved_db_path.parent / "diun_updates.json",
        )
        fastapi_app.state.diun_update_store = diun_store_inst
        if effective_agent_host is not None:
            effective_agent_host.attach_ops_services(
                ops_bridge=effective_ops_bridge,
                diun_store=diun_store_inst,
                protected_containers=resolved_settings.parsed_ops_protected_containers,
            )

        bibibobo_store = BibiboboVoiceStore(resolved_settings.resolved_db_path.parent / "bibibobo_voices.json")

        # 若曾透過設定介面儲存過 TTS 供應商與端點覆寫，啟動時自動還原避免重啟重置
        persisted_tts = runtime_settings_store.get_tts_overrides()
        if persisted_tts:
            valid_tts_providers = {"bibibobo", "gpt_sovits", "genie", "openai_compat", "disabled"}
            valid_tts_fallbacks = {"bibibobo", "openai_compat", "disabled"}
            if persisted_tts.get("tts_provider") in valid_tts_providers:
                resolved_settings.tts_provider = persisted_tts["tts_provider"]
            if persisted_tts.get("tts_fallback_provider") in valid_tts_fallbacks:
                resolved_settings.tts_fallback_provider = persisted_tts["tts_fallback_provider"]
            if "tts_enabled" in persisted_tts:
                resolved_settings.tts_enabled = bool(persisted_tts["tts_enabled"])
            if isinstance(persisted_tts.get("tts_base_url"), str):
                resolved_settings.tts_base_url = persisted_tts["tts_base_url"].strip()
            if isinstance(persisted_tts.get("tts_openai_base_url"), str):
                resolved_settings.tts_openai_base_url = persisted_tts["tts_openai_base_url"].strip()
            if isinstance(persisted_tts.get("tts_openai_model"), str) and persisted_tts["tts_openai_model"].strip():
                resolved_settings.tts_openai_model = persisted_tts["tts_openai_model"].strip()
            if isinstance(persisted_tts.get("tts_openai_voice"), str) and persisted_tts["tts_openai_voice"].strip():
                resolved_settings.tts_openai_voice = persisted_tts["tts_openai_voice"].strip()

        effective_tts_client: BaseTTSProvider
        if tts_client is not None:
            effective_tts_client = tts_client
        else:
            effective_tts_client = create_tts_provider(
                resolved_settings,
                registry=registry,
                api_key_resolver=effective_llm_router.resolve_api_key,
                bibibobo_store=bibibobo_store,
            )
        effective_audio_cache = (
            audio_cache
            if audio_cache is not None
            else InMemoryAudioCache(ttl_seconds=resolved_settings.tts_audio_cache_ttl_seconds)
        )

        live2d_inspector = Live2DModelInspector(resolved_static_dir)
        live2d_binding_store = Live2DBindingStore(effective_llm_router.database)

        container = AppContainer(
            settings=resolved_settings,
            database=db,
            registry=registry,
            session_store=session_store,
            long_term_store=long_term_store,
            media_store=media_store,
            budget_guard=budget_guard,
            provider=active_provider,
            provider_error=provider_error,
            post_turn_extractor=post_turn_extractor,
            dream_scheduler=dream_scheduler,
            chat_service=chat_service,
            tool_registry=effective_tool_registry,
            external_store=external_store,
            trend_radar_service=trend_radar_service,
            trend_radar_scheduler=trend_radar_scheduler,
            nas_monitor=effective_nas_monitor,
            incognito_store=effective_incognito_store,
            tts_client=effective_tts_client,
            bibibobo_store=bibibobo_store,
            ops_bridge=effective_ops_bridge,
            audio_cache=effective_audio_cache,
            agent_host=effective_agent_host,
            llm_router=effective_llm_router,
            runtime_settings=runtime_settings_store,
            youtube_pipeline=effective_youtube_pipeline,
            live2d_inspector=live2d_inspector,
            live2d_binding_store=live2d_binding_store,
            search_service=effective_search_service,
            sandbox_mcp_client=effective_sandbox_mcp,
        )
        effective_tts_lifecycle = (
            tts_lifecycle
            if tts_lifecycle is not None
            else create_tts_lifecycle_controller(
                resolved_settings,
                ops_client=effective_ops_bridge,
                tts_provider_getter=lambda: container.tts_client,
            )
        )
        container.tts_lifecycle = effective_tts_lifecycle
        await effective_tts_lifecycle.start_background_tasks()
        fastapi_app.state.nyx = container

        try:
            yield
        finally:
            await effective_tts_lifecycle.close()
            if owns_ops_bridge:
                await effective_ops_bridge.close()
            if effective_youtube_pipeline is not None:
                await effective_youtube_pipeline.shutdown()
            await trend_radar_scheduler.stop()
            if dream_scheduler is not None:
                await dream_scheduler.stop()
            if chat_service is not None:
                await chat_service.shutdown_background_tasks()
            if (owns_agent_host or not agent_host_was_started) and effective_agent_host is not None:
                await effective_agent_host.close()
            if container.tts_client is not None:
                await container.tts_client.close()
            if owns_search_service and effective_search_service is not None:
                await effective_search_service.aclose()
            if owns_sandbox_mcp and effective_sandbox_mcp is not None:
                await effective_sandbox_mcp.aclose()
            if owns_llm_router and effective_llm_router is not None:
                await effective_llm_router.close()
            await db.close()
            fastapi_app.state.nyx = None

    fastapi_app = FastAPI(
        title="Nyx — 多角色多模態 AI 伴侶測試介面",
        version="0.1.0",
        lifespan=lifespan,
    )

    if resolved_static_dir.is_dir():
        fastapi_app.mount(
            "/static",
            StaticFiles(directory=str(resolved_static_dir)),
            name="static",
        )

    @fastapi_app.get("/", include_in_schema=False)
    async def serve_index() -> FileResponse:
        """提供單檔靜態雙欄 Web 測試與記憶檢視介面。"""
        index_path = resolved_static_dir / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail=f"找不到靜態頁面：{index_path}")
        return FileResponse(index_path, media_type="text/html; charset=utf-8")

    @fastapi_app.get("/api/characters")
    async def list_characters(request: Request) -> dict[str, Any]:
        """回傳目前所有已載入的可用角色清單（含 Live2D／語音啟用能力與合法情緒標籤）。"""
        container = _get_container(request.app)
        return {
            "characters": [
                {
                    "character_id": card.character_id,
                    "name": card.name,
                    "tagline": card.tagline,
                    "has_live2d": card.live2d.enabled,
                    "has_voice": card.voice.enabled,
                    "allowed_emotions": [tag.lower() for tag in card.emotion.allowed_tags],
                }
                for card in container.registry.list_all()
            ]
        }

    @fastapi_app.get("/api/characters/{character_id}/emotion-profile")
    async def get_character_emotion_profile(
        character_id: str,
        request: Request,
    ) -> dict[str, Any]:
        """下發單一角色完整統一情緒配方與 Live2D 綁定設定（SSOT，供前端動態載入與熱切換）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        base_profile = container.registry.build_live2d_profile(character_id)
        inspector = container.live2d_inspector or Live2DModelInspector(resolved_static_dir)
        binding = (
            await container.live2d_binding_store.get(character_id)
            if container.live2d_binding_store is not None
            else None
        )
        return merge_binding_into_emotion_profile(
            base_profile,
            inspector=inspector,
            binding=binding,
        )

    @fastapi_app.get("/api/live2d/models")
    async def list_live2d_models(request: Request) -> dict[str, Any]:
        """即時掃描 `static/live2d/models/` 並回傳所有可用 Cubism 3/4 模型與 SDK 就緒狀態。"""
        container = _get_container(request.app)
        inspector = container.live2d_inspector or Live2DModelInspector(resolved_static_dir)
        models = inspector.list_models()
        return {
            "sdk_present": inspector.is_sdk_present(),
            "discovered_models_count": len(models),
            "models": [m.to_dict() for m in models],
        }

    @fastapi_app.get("/api/live2d/bindings/{character_id}")
    async def get_live2d_binding(character_id: str, request: Request) -> Any:
        """取得指定角色目前的 Live2D 模型、表情／動作綁定與構圖設定。"""
        container = _get_container(request.app)
        if character_id not in container.registry:
            return _error_envelope(404, "CHARACTER_NOT_FOUND", f"找不到角色 '{character_id}'。")
        inspector = container.live2d_inspector or Live2DModelInspector(resolved_static_dir)
        binding = (
            await container.live2d_binding_store.get(character_id)
            if container.live2d_binding_store is not None
            else None
        )
        base_profile = container.registry.build_live2d_profile(character_id)
        merged = merge_binding_into_emotion_profile(
            base_profile,
            inspector=inspector,
            binding=binding,
        )
        return {
            "character_id": character_id,
            "binding_source": "custom" if binding is not None else "character_default",
            "binding": binding.to_dict() if binding is not None else None,
            "effective_model_id": merged.get("model_id"),
            "model_url": merged.get("model_url"),
            "live2d_enabled": merged.get("live2d_enabled", False),
            "sdk_present": merged.get("sdk_present", False),
            "expression_map": (
                dict(binding.expression_map)
                if binding is not None
                else dict(merged.get("expression_map") or {})
            ),
            "motion_map": (
                dict(binding.motion_map)
                if binding is not None
                else dict(merged.get("motion_group_map") or {})
            ),
            "framing": normalize_framing(binding.framing if binding is not None else None),
            "allowed_emotions": list(merged.get("allowed_emotions") or []),
            "updated_at": binding.updated_at if binding is not None else None,
        }

    @fastapi_app.put("/api/live2d/bindings/{character_id}")
    async def put_live2d_binding(
        character_id: str,
        payload: PutLive2DBindingRequest,
        request: Request,
    ) -> Any:
        """熱更新並持久化指定角色的 Live2D 模型、表情／動作映射與構圖微調。"""
        container = _get_container(request.app)
        if character_id not in container.registry:
            return _error_envelope(404, "CHARACTER_NOT_FOUND", f"找不到角色 '{character_id}'。")
        if container.live2d_binding_store is None:
            return _error_envelope(503, "LIVE2D_STORE_UNAVAILABLE", "Live2D 綁定存儲尚未初始化。")

        try:
            safe_model_id = validate_model_id(payload.model_id)
        except ValueError as exc:
            return _error_envelope(400, "INVALID_MODEL_ID", str(exc))

        inspector = container.live2d_inspector or Live2DModelInspector(resolved_static_dir)
        model_info = inspector.get_model(safe_model_id)
        if model_info is None:
            return _error_envelope(
                404,
                "MODEL_NOT_FOUND",
                f"找不到有效的 Live2D 模型 '{safe_model_id}'，請確認 static/live2d/models/{safe_model_id}/ 內含有 .model3.json。",
            )

        saved = await container.live2d_binding_store.upsert(
            character_id=character_id,
            model_id=safe_model_id,
            expression_map=payload.expression_map,
            motion_map=payload.motion_map,
            framing=payload.framing,
        )
        base_profile = container.registry.build_live2d_profile(character_id)
        merged = merge_binding_into_emotion_profile(
            base_profile,
            inspector=inspector,
            binding=saved,
        )
        return {
            "binding": saved.to_dict(),
            "emotion_profile": merged,
        }

    @fastapi_app.delete("/api/live2d/bindings/{character_id}")
    async def delete_live2d_binding(character_id: str, request: Request) -> Any:
        """移除自訂 Live2D 綁定，重設回角色卡預設設定。"""
        container = _get_container(request.app)
        if character_id not in container.registry:
            return _error_envelope(404, "CHARACTER_NOT_FOUND", f"找不到角色 '{character_id}'。")
        if container.live2d_binding_store is None:
            return _error_envelope(503, "LIVE2D_STORE_UNAVAILABLE", "Live2D 綁定存儲尚未初始化。")

        deleted = await container.live2d_binding_store.delete(character_id)
        inspector = container.live2d_inspector or Live2DModelInspector(resolved_static_dir)
        base_profile = container.registry.build_live2d_profile(character_id)
        merged = merge_binding_into_emotion_profile(
            base_profile,
            inspector=inspector,
            binding=None,
        )
        return {
            "deleted": deleted,
            "character_id": character_id,
            "emotion_profile": merged,
        }

    async def _build_tts_status_payload(
        container: AppContainer,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        lifecycle_snap = (
            await container.tts_lifecycle.refresh_state()
            if (force and container.tts_lifecycle.lifecycle_managed)
            else container.tts_lifecycle.snapshot()
        )
        if container.tts_client is None:
            payload: dict[str, Any] = {
                "provider": "disabled",
                "fallback_provider": "disabled",
                "fallback_active": False,
                "enabled": False,
                "online": False,
                "night_mode_unloaded": bool(lifecycle_snap.auto_slept and lifecycle_snap.container_state == "stopped"),
                "loaded_character_id": None,
                "loaded_characters": [],
                "active_voice": None,
                "active_language": None,
                "available_slots": [],
                "queue_depth": 0,
                "memory_mb": None,
                "error": "TTS 客戶端尚未初始化",
                "cache_items": container.audio_cache.item_count,
                "cache_bytes": container.audio_cache.total_bytes,
            }
            payload.update(lifecycle_snap.to_status_fields())
            return payload

        health = await container.tts_client.check_health(force=force)
        payload = health.to_dict()
        payload.setdefault("provider", container.tts_client.provider_name)
        payload.setdefault(
            "fallback_provider",
            getattr(container.tts_client, "fallback_provider_name", "disabled"),
        )
        payload.setdefault(
            "fallback_active",
            bool(getattr(container.tts_client, "fallback_active", False)),
        )
        if lifecycle_snap.auto_slept and lifecycle_snap.container_state == "stopped":
            payload["night_mode_unloaded"] = True
        payload["cache_items"] = container.audio_cache.item_count
        payload["cache_bytes"] = container.audio_cache.total_bytes
        payload.update(lifecycle_snap.to_status_fields())
        return payload

    @fastapi_app.get("/api/tts/status")
    async def get_tts_status(request: Request, force: bool = False) -> dict[str, Any]:
        """查詢 TTS 即時在線狀態、主備援切換狀態、容器生命週期與短效快取用量。"""
        container = _get_container(request.app)
        return await _build_tts_status_payload(container, force=force)

    @fastapi_app.post("/api/tts/power")
    async def control_tts_power(
        request: Request,
        body: dict[str, Any],
        wait: bool = False,
        timeout: float = 30.0,
    ) -> Any:
        """透過 Host Ops Bridge 控制 TTS 容器開機／休眠／重啟。"""
        container = _get_container(request.app)
        action = str(body.get("action") or "").strip().lower()
        if action not in ("start", "stop", "restart"):
            return _error_envelope(
                400,
                "INVALID_PAYLOAD",
                "action 必須為 start、stop 或 restart。",
            )
        clamped_timeout = max(1.0, min(120.0, float(timeout)))
        try:
            snap = await container.tts_lifecycle.power(
                action,  # type: ignore[arg-type]
                wait=wait,
                timeout_sec=clamped_timeout,
            )
        except TTSLifecycleError as exc:
            return _error_envelope(exc.status_code, exc.error_code, str(exc))

        tts_payload = await _build_tts_status_payload(container, force=False)
        response_body = {
            "ok": True,
            "action": action,
            "container_state": snap.container_state,
            "lifecycle": snap.to_status_fields(),
            "tts": tts_payload,
        }
        status_code = 200 if wait else 202
        return JSONResponse(status_code=status_code, content=response_body)

    @fastapi_app.get("/api/tts/config")
    async def get_tts_config(request: Request, force: bool = False) -> dict[str, Any]:
        """取得目前 TTS 主／備援供應商設定與即時健康狀態。"""
        container = _get_container(request.app)
        s = container.settings
        health = (
            await container.tts_client.check_health(force=force)
            if container.tts_client is not None
            else None
        )
        return {
            "tts_enabled": s.tts_enabled,
            "tts_provider": s.tts_provider,
            "tts_fallback_provider": s.tts_fallback_provider,
            "tts_base_url": s.tts_base_url,
            "tts_openai_base_url": s.tts_openai_base_url,
            "tts_openai_model": s.tts_openai_model,
            "tts_openai_voice": s.tts_openai_voice,
            "health": health.to_dict() if health is not None else None,
        }

    @fastapi_app.post("/api/tts/config")
    async def update_tts_config(
        request: Request,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """即時熱切換 TTS 主／備援供應商與端點設定，不須重啟伺服器。"""
        container = _get_container(request.app)
        s = container.settings

        valid_providers = {"bibibobo", "gpt_sovits", "genie", "openai_compat", "disabled"}
        valid_fallbacks = {"bibibobo", "openai_compat", "disabled"}

        if "tts_provider" in body:
            prov = str(body["tts_provider"]).strip()
            if prov not in valid_providers:
                raise HTTPException(status_code=400, detail=f"不支援的 tts_provider：{prov}")
            s.tts_provider = prov  # type: ignore[assignment]
            if prov == "disabled":
                s.tts_enabled = False
            elif "tts_enabled" not in body:
                s.tts_enabled = True

        if "tts_fallback_provider" in body:
            fb = str(body["tts_fallback_provider"]).strip()
            if fb not in valid_fallbacks:
                raise HTTPException(status_code=400, detail=f"不支援的 tts_fallback_provider：{fb}")
            s.tts_fallback_provider = fb  # type: ignore[assignment]

        if "tts_enabled" in body:
            s.tts_enabled = bool(body["tts_enabled"])
        if "tts_base_url" in body:
            s.tts_base_url = str(body["tts_base_url"]).strip()
        if "tts_openai_base_url" in body:
            s.tts_openai_base_url = str(body["tts_openai_base_url"]).strip()
        if "tts_openai_model" in body and str(body["tts_openai_model"]).strip():
            s.tts_openai_model = str(body["tts_openai_model"]).strip()
        if "tts_openai_voice" in body and str(body["tts_openai_voice"]).strip():
            s.tts_openai_voice = str(body["tts_openai_voice"]).strip()

        old_client = container.tts_client
        new_client = create_tts_provider(
            s,
            registry=container.registry,
            api_key_resolver=(
                container.llm_router.resolve_api_key if container.llm_router is not None else None
            ),
            bibibobo_store=container.bibibobo_store,
        )
        container.tts_client = new_client
        if old_client is not None:
            await old_client.close()

        if container.runtime_settings is not None:
            await container.runtime_settings.save_tts_overrides(
                {
                    "tts_enabled": s.tts_enabled,
                    "tts_provider": s.tts_provider,
                    "tts_fallback_provider": s.tts_fallback_provider,
                    "tts_base_url": s.tts_base_url,
                    "tts_openai_base_url": s.tts_openai_base_url,
                    "tts_openai_model": s.tts_openai_model,
                    "tts_openai_voice": s.tts_openai_voice,
                }
            )

        health = await new_client.check_health(force=True)
        return {
            "ok": True,
            "tts_enabled": s.tts_enabled,
            "tts_provider": s.tts_provider,
            "tts_fallback_provider": s.tts_fallback_provider,
            "tts_base_url": s.tts_base_url,
            "tts_openai_base_url": s.tts_openai_base_url,
            "tts_openai_model": s.tts_openai_model,
            "tts_openai_voice": s.tts_openai_voice,
            "health": health.to_dict(),
        }

    @fastapi_app.get("/api/tts/bibibobo/voices")
    async def list_bibibobo_voices(request: Request) -> dict[str, Any]:
        """列出 bibibobo 預設音色與各角色綁定狀態。"""
        container = _get_container(request.app)
        char_ids = [c.character_id for c in container.registry.list_all()]
        return container.bibibobo_store.list_summary(character_ids=char_ids)

    @fastapi_app.post("/api/tts/bibibobo/voices/{target}")
    async def upload_bibibobo_voice(
        request: Request,
        target: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """上傳並綁定指定角色（或 `_default`）的 bibibobo 聲線 JSON。"""
        container = _get_container(request.app)
        raw_profile = body.get("voice_config", body)
        try:
            saved = container.bibibobo_store.set_voice(target, raw_profile)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        char_ids = [c.character_id for c in container.registry.list_all()]
        return {
            "ok": True,
            "target": target,
            "saved": saved,
            "summary": container.bibibobo_store.list_summary(character_ids=char_ids),
        }

    @fastapi_app.delete("/api/tts/bibibobo/voices/{character_id}")
    async def delete_bibibobo_voice(
        request: Request,
        character_id: str,
    ) -> dict[str, Any]:
        """解除指定角色的 bibibobo 綁定（退回 `_default` 預設聲線）。"""
        container = _get_container(request.app)
        if character_id == "_default":
            raise HTTPException(status_code=400, detail="無法刪除預設音色 _default")
        removed = container.bibibobo_store.unbind_character(character_id)
        char_ids = [c.character_id for c in container.registry.list_all()]
        return {
            "ok": True,
            "removed": removed,
            "summary": container.bibibobo_store.list_summary(character_ids=char_ids),
        }

    @fastapi_app.post("/api/tts/bibibobo/preview")
    async def preview_bibibobo_voice(
        request: Request,
        body: dict[str, Any],
    ) -> Response:
        """即時試聽指定角色與情緒的 bibibobo 合成音訊。"""
        container = _get_container(request.app)
        character_id = str(body.get("character_id") or "_default").strip()
        emotion = str(body.get("emotion") or "NEUTRAL").strip()
        text = str(body.get("text") or "你好，這是 bibibobo 低消耗語音測試。").strip()
        params, _, _ = container.bibibobo_store.resolve_emotion_params(character_id, emotion)
        wav_bytes = await asyncio.to_thread(synth_bibibobo_wav, text, params)
        return Response(content=wav_bytes, media_type="audio/wav")

    # ==================================================================
    # 純控制面 Ops 維運端點：內網 WOL 裝置喚醒（嚴禁入腦、嚴禁寫入任何 DB）
    # ==================================================================

    @fastapi_app.get("/api/ops/wol/devices")
    async def list_ops_wol_devices(request: Request) -> dict[str, Any]:
        """取得白名單 WOL 裝置清單（未啟用或 Bridge 離線時優雅降級，絕不報 500）。"""
        container = _get_container(request.app)
        client = container.ops_bridge
        if client is None or not client.is_configured:
            return {"enabled": False, "available": False, "devices": []}
        try:
            devices = await client.wol_list_devices()
        except OpsBridgeModuleDisabledError:
            return {"enabled": False, "available": True, "devices": []}
        except OpsBridgeError:
            return {"enabled": False, "available": False, "devices": []}
        return {
            "enabled": True,
            "available": True,
            "devices": [d.to_dict() for d in devices],
        }

    @fastapi_app.get("/api/ops/wol/{device_id}/status")
    async def get_ops_wol_device_status(
        device_id: str,
        request: Request,
        force: bool = False,
    ) -> Any:
        """查詢指定白名單裝置的在線狀態與冷卻秒數（不入腦、不入庫）。"""
        container = _get_container(request.app)
        client = container.ops_bridge
        if client is None or not client.is_configured:
            return _error_envelope(503, "OPS_BRIDGE_DISABLED", "尚未設定 OPS_BRIDGE_URL，Ops Bridge 未啟用。")
        try:
            status = await client.wol_status(device_id, force=force)
        except OpsBridgeOfflineError:
            return _error_envelope(503, "OPS_BRIDGE_UNAVAILABLE", "無法連線至宿主機 Ops Bridge。")
        except OpsBridgeAuthError:
            return _error_envelope(503, "OPS_BRIDGE_UNAVAILABLE", "宿主機 Ops Bridge 驗證失敗，請檢查設定。")
        except OpsBridgeModuleDisabledError:
            return _error_envelope(503, "WOL_DISABLED", "宿主機 Ops Bridge 尚未啟用 WOL 模組。")
        except OpsBridgeNotFoundError:
            return _error_envelope(404, "DEVICE_NOT_FOUND", f"找不到白名單裝置 '{device_id}'。")
        except OpsBridgeError:
            return _error_envelope(502, "WOL_SEND_FAILED", f"查詢裝置 '{device_id}' 狀態失敗。")
        return status.to_dict()

    @fastapi_app.post("/api/ops/wol/{device_id}/wake")
    async def wake_ops_wol_device(device_id: str, request: Request) -> Any:
        """觸發指定白名單裝置 WOL 開機（純控制面 202 Accepted，不入腦、不入庫）。"""
        container = _get_container(request.app)
        client = container.ops_bridge
        if client is None or not client.is_configured:
            return _error_envelope(503, "OPS_BRIDGE_DISABLED", "尚未設定 OPS_BRIDGE_URL，Ops Bridge 未啟用。")
        try:
            result = await client.wol_wake(device_id)
        except OpsBridgeOfflineError:
            return _error_envelope(503, "OPS_BRIDGE_UNAVAILABLE", "無法連線至宿主機 Ops Bridge。")
        except OpsBridgeAuthError:
            return _error_envelope(503, "OPS_BRIDGE_UNAVAILABLE", "宿主機 Ops Bridge 驗證失敗，請檢查設定。")
        except OpsBridgeModuleDisabledError:
            return _error_envelope(503, "WOL_DISABLED", "宿主機 Ops Bridge 尚未啟用 WOL 模組。")
        except OpsBridgeNotFoundError:
            return _error_envelope(404, "DEVICE_NOT_FOUND", f"找不到白名單裝置 '{device_id}'。")
        except OpsBridgeCooldownError as exc:
            return _error_envelope(
                429,
                "WOL_COOLDOWN_ACTIVE",
                f"裝置 '{device_id}' 處於喚醒冷卻中，請於 {exc.cooldown_remaining_sec} 秒後再試。",
                extra={"cooldown_remaining_sec": exc.cooldown_remaining_sec},
                headers={"Retry-After": str(exc.cooldown_remaining_sec)},
            )
        except OpsBridgeError:
            return _error_envelope(502, "WOL_SEND_FAILED", f"發送裝置 '{device_id}' 喚醒封包失敗。")
        return JSONResponse(status_code=202, content=result.to_dict())

    # ==================================================================
    # Phase 2：DIUN Webhook 集中更新偵測與 Docker L1/L2 維運代理端點
    # ==================================================================

    def _get_diun_store(app_obj: FastAPI) -> DiunUpdateStore:
        store = getattr(app_obj.state, "diun_update_store", None)
        if store is None:
            container = _get_container(app_obj)
            persist_path = container.settings.resolved_db_path.parent / "diun_updates.json"
            store = DiunUpdateStore(
                protected_containers=container.settings.parsed_ops_protected_containers,
                persist_path=persist_path,
            )
            app_obj.state.diun_update_store = store
        return store

    @fastapi_app.post("/api/ops/diun/webhook")
    async def receive_diun_webhook(request: Request, body: dict[str, Any]) -> Any:
        """接收 crazymax/diun Webhook 更新通知並集中納入待人工核准佇列（預設 fail-closed）。"""
        container = _get_container(request.app)
        expected_tok = (container.settings.diun_webhook_token or "").strip()
        if not expected_tok:
            return _error_envelope(
                503,
                "DIUN_WEBHOOK_DISABLED",
                "尚未設定 DIUN_WEBHOOK_TOKEN，為確保安全已拒絕未驗證之 DIUN Webhook 請求。",
            )
        auth = (request.headers.get("Authorization") or "").strip()
        parts = auth.split(None, 1)
        provided = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
        if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected_tok.encode("utf-8")):
            return _error_envelope(401, "UNAUTHORIZED", "DIUN Webhook 驗證失敗。")
        store = _get_diun_store(request.app)
        try:
            notice = store.ingest_webhook(body)
        except ValueError as exc:
            return _error_envelope(400, "INVALID_PAYLOAD", str(exc))
        return JSONResponse(status_code=202, content={"accepted": True, "notice": notice.to_dict()})

    @fastapi_app.get("/api/ops/diun/updates")
    async def list_diun_updates(request: Request, pending_only: bool = False) -> dict[str, Any]:
        """列出 DIUN 推送的待核准映像更新通知清單。"""
        store = _get_diun_store(request.app)
        return {
            "protected_containers": list(_get_container(request.app).settings.parsed_ops_protected_containers),
            "updates": store.list_notices(only_pending=pending_only),
        }

    @fastapi_app.post("/api/ops/diun/updates/{notice_id}/dismiss")
    async def dismiss_diun_update(notice_id: str, request: Request) -> Any:
        """將指定的 DIUN 更新通知標記為已忽略（dismissed）。"""
        updated = _get_diun_store(request.app).mark_state(notice_id, "dismissed")
        if updated is None:
            return _error_envelope(404, "NOT_FOUND", f"找不到更新通知 '{notice_id}'。")
        return {"notice": updated.to_dict()}

    @fastapi_app.get("/api/ops/docker/{service_id}/logs")
    async def ops_docker_logs(service_id: str, request: Request, tail: int = 100) -> Any:
        """L0 唯讀：取得白名單容器已脫敏日誌。"""
        container = _get_container(request.app)
        client = container.ops_bridge
        if client is None or not client.is_configured:
            return _error_envelope(503, "OPS_BRIDGE_DISABLED", "尚未設定 OPS_BRIDGE_URL，Ops Bridge 未啟用。")
        try:
            return await client.docker_logs(service_id, tail=tail)
        except OpsBridgeOfflineError:
            return _error_envelope(503, "OPS_BRIDGE_UNAVAILABLE", "無法連線至宿主機 Ops Bridge。")
        except OpsBridgeError as exc:
            return _error_envelope(int(exc.status_code or 502), exc.error_code, str(exc))

    @fastapi_app.get("/api/ops/docker/{service_id}/stats")
    async def ops_docker_stats(service_id: str, request: Request) -> Any:
        """L0 唯讀：取得白名單容器即時 CPU／RAM 資源佔用快照。"""
        container = _get_container(request.app)
        client = container.ops_bridge
        if client is None or not client.is_configured:
            return _error_envelope(503, "OPS_BRIDGE_DISABLED", "尚未設定 OPS_BRIDGE_URL，Ops Bridge 未啟用。")
        try:
            return await client.docker_stats(service_id)
        except OpsBridgeOfflineError:
            return _error_envelope(503, "OPS_BRIDGE_UNAVAILABLE", "無法連線至宿主機 Ops Bridge。")
        except OpsBridgeError as exc:
            return _error_envelope(int(exc.status_code or 502), exc.error_code, str(exc))

    @fastapi_app.post("/api/ops/docker/{service_id}/auto-heal")
    async def ops_docker_auto_heal(service_id: str, request: Request, body: dict[str, Any] | None = None) -> Any:
        """觸發 L1 自動巡檢重啟（受 manual_stopped 防呆與 30 分鐘 2 次熔斷保護）。"""
        container = _get_container(request.app)
        client = container.ops_bridge
        if client is None or not client.is_configured:
            return _error_envelope(503, "OPS_BRIDGE_DISABLED", "尚未設定 OPS_BRIDGE_URL，Ops Bridge 未啟用。")
        timeout_sec = int((body or {}).get("timeout_sec", 10))
        try:
            data = await client.docker_auto_heal(service_id, timeout_sec=timeout_sec)
        except OpsBridgeOfflineError:
            return _error_envelope(503, "OPS_BRIDGE_UNAVAILABLE", "無法連線至宿主機 Ops Bridge。")
        except OpsBridgeError as exc:
            return _error_envelope(int(exc.status_code or 502), exc.error_code, str(exc))
        return data

    @fastapi_app.post("/api/ops/docker/{service_id}/update")
    async def ops_docker_update(service_id: str, request: Request, body: dict[str, Any]) -> Any:
        """觸發 L2 容器更新（強制人工核准＋60 秒 Healthcheck 失敗自動以舊 Digest Rollback）。"""
        container = _get_container(request.app)
        client = container.ops_bridge
        if client is None or not client.is_configured:
            return _error_envelope(503, "OPS_BRIDGE_DISABLED", "尚未設定 OPS_BRIDGE_URL，Ops Bridge 未啟用。")
        if service_id in set(container.settings.parsed_ops_protected_containers):
            return _error_envelope(403, "PROTECTED_CONTAINER", f"容器 '{service_id}' 位於受保護名單，禁止自動更新。")
        approved = bool(body.get("approved", False))
        if not approved:
            return _error_envelope(403, "UPDATE_APPROVAL_REQUIRED", "L2 更新必須經人工核准（approved=true）。")
        image = str(body.get("image") or "").strip()
        health_timeout_sec = int(body.get("health_timeout_sec", 60))
        try:
            data = await client.docker_update(
                service_id,
                image=image,
                approved=True,
                health_timeout_sec=health_timeout_sec,
            )
        except OpsBridgeOfflineError:
            return _error_envelope(503, "OPS_BRIDGE_UNAVAILABLE", "無法連線至宿主機 Ops Bridge。")
        except OpsBridgeError as exc:
            return _error_envelope(int(exc.status_code or 502), exc.error_code, str(exc))
        notice_id = str(body.get("notice_id") or "").strip()
        if notice_id and data.get("updated"):
            _get_diun_store(request.app).mark_state(notice_id, "applied")
        return data

    # ==================================================================
    # Phase 3：Nyx 零憑證 LLM Proxy（Tool Calling / SSE / 真實計量 / Fail-Closed）與 Skill 審核 API
    # ==================================================================

    def _get_skill_gateway(app_obj: FastAPI) -> Any:
        gw = getattr(app_obj.state, "sandbox_skill_gateway", None)
        if gw is None:
            from nyx.sandbox.skill_gateway import SkillExportGateway

            container = _get_container(app_obj)
            root = container.settings._resolve_path(container.settings.sandbox_skills_root)
            gw = SkillExportGateway(root, readonly=False)
            app_obj.state.sandbox_skill_gateway = gw
        return gw

    def _sync_published_skills_to_registry(app_obj: FastAPI) -> None:
        """核准發布或下架 Skill 後，熱刷新 `delegate_to_agent_host` 說明中的可用 Skill 目錄（鎖定主 Agent 僅 5 支工具）。"""
        container = getattr(app_obj.state, "nyx", None)
        if container is None or container.tool_registry is None:
            return
        try:
            gw = _get_skill_gateway(app_obj)
            if "delegate_to_agent_host" in container.tool_registry:
                refresh_main_agent_delegate_tool(
                    container.tool_registry,
                    external_store=container.external_store,
                    search_client=container.search_service,
                    nas_monitor=container.nas_monitor if container.settings.enable_nas_tools else None,
                    agent_host=container.agent_host if container.settings.enable_agent_tools else None,
                    youtube_pipeline=container.youtube_pipeline if container.settings.enable_youtube_tools else None,
                    skill_gateway=gw,
                    mcp_client=container.sandbox_mcp_client,
                    default_location_name=container.settings.default_location_name,
                    default_latitude=container.settings.default_latitude,
                    default_longitude=container.settings.default_longitude,
                )
            else:
                refresh_sandbox_skill_tools(container.tool_registry, gw)
        except Exception:
            logger.warning("刷新主 Agent published Skill 工具目錄失敗", exc_info=True)

    @fastapi_app.get("/api/sandbox/skills")
    async def list_sandbox_skills(request: Request) -> dict[str, Any]:
        """列出沙盒 staging（待審核）與 published（已發布）之 Skill 清單。"""
        gw = _get_skill_gateway(request.app)
        return {
            "staging": [s.to_dict() for s in gw.list_skills(stage="staging")],
            "published": [s.to_dict() for s in gw.list_skills(stage="published")],
        }

    @fastapi_app.get("/api/sandbox/skills/{stage}/{skill_id}")
    async def inspect_sandbox_skill(stage: str, skill_id: str, request: Request) -> Any:
        """唯讀預覽指定 staging / published Skill 的 SKILL.md、manifest.json 與 tool.py 內容。"""
        clean_stage = stage.strip().lower()
        if clean_stage not in ("staging", "published"):
            return _error_envelope(400, "INVALID_STAGE", "stage 僅支援 staging 或 published。")
        gw = _get_skill_gateway(request.app)
        base_dir = gw.staging_dir if clean_stage == "staging" else gw.published_dir
        try:
            skill_dir = gw._safe_child(base_dir, skill_id)
        except ValueError as exc:
            return _error_envelope(400, "INVALID_SKILL_ID", str(exc))
        if not skill_dir.is_dir():
            return _error_envelope(404, "SKILL_NOT_FOUND", f"{clean_stage} 區找不到 Skill：{skill_id}")
        files: dict[str, str] = {}
        for fname in ("SKILL.md", "manifest.json", "tool.py"):
            fpath = skill_dir / fname
            if fpath.is_file():
                try:
                    files[fname] = fpath.read_text(encoding="utf-8")[:16000]
                except OSError:
                    files[fname] = ""
        return {"stage": clean_stage, "skill_id": skill_id, "files": files}

    @fastapi_app.post("/api/sandbox/skills/{skill_id}/approve")
    async def approve_sandbox_skill(skill_id: str, request: Request) -> Any:
        """人工核准並靜態掃描待審 Tool／Skill，原子發布至 published 唯讀區並即時熱掛載給主 Agent。"""
        gw = _get_skill_gateway(request.app)
        promoter = SkillPromoter(gw)
        try:
            report, art = promoter.promote(skill_id)
        except FileNotFoundError as exc:
            return _error_envelope(404, "SKILL_NOT_FOUND", str(exc))
        except ValueError as exc:
            return _error_envelope(400, "SKILL_AUDIT_FAILED", str(exc))
        _sync_published_skills_to_registry(request.app)
        return {"approved": True, "skill": art.to_dict(), "report": report.to_dict()}

    @fastapi_app.post("/api/sandbox/skills/{skill_id}/reject")
    async def reject_sandbox_skill(skill_id: str, request: Request) -> Any:
        """人工拒絕並移除 staging 區之待審 Skill。"""
        gw = _get_skill_gateway(request.app)
        try:
            removed = gw.reject_skill(skill_id)
        except ValueError as exc:
            return _error_envelope(400, "INVALID_SKILL_ID", str(exc))
        if not removed:
            return _error_envelope(404, "SKILL_NOT_FOUND", f"staging 區找不到 Skill：{skill_id}")
        return {"rejected": True, "skill_id": skill_id}

    @fastapi_app.delete("/api/sandbox/skills/published/{skill_id}")
    async def delete_published_sandbox_skill(skill_id: str, request: Request) -> Any:
        """下架已發布的 Skill 並即時自組態刷新主 Agent 工具清單。"""
        import shutil as _shutil

        gw = _get_skill_gateway(request.app)
        try:
            target = gw._safe_child(gw.published_dir, skill_id)
        except ValueError as exc:
            return _error_envelope(400, "INVALID_SKILL_ID", str(exc))
        if not target.exists():
            return _error_envelope(404, "SKILL_NOT_FOUND", f"published 區找不到 Skill：{skill_id}")
        _shutil.rmtree(target)
        _sync_published_skills_to_registry(request.app)
        return {"deleted": True, "skill_id": skill_id}

    # ==================================================================
    # 開源 API 規範收斂：統一能力探測與 LLM 維運／熱切換／Token 監控端點
    # ==================================================================

    @fastapi_app.get("/api/capabilities")
    async def get_system_capabilities(request: Request) -> dict[str, Any]:
        """集中回報 API 版本、LLM 槽位、Live2D、TTS、Tools 與 AgentHost/Bridge 狀態。"""
        container = _get_container(request.app)

        # 1. LLM 槽位摘要
        llm_slots: dict[str, Any] = {}
        if container.llm_router is not None:
            routing = container.llm_router.get_routing()
            for slot in VALID_LLM_SLOTS:
                entry = routing.get(slot, {})
                prof = container.llm_router.get_slot_profile(slot)
                llm_slots[slot] = {
                    "profile_id": entry.get("profile_id"),
                    "fallback_profile_id": entry.get("fallback_profile_id"),
                    "provider_type": prof.provider_type if prof else None,
                    "model_id": prof.model_id if prof else None,
                    "enabled": bool(prof.is_enabled) if prof else False,
                }

        # 2. Live2D 角色能力
        cards = container.registry.list_all()
        inspector = container.live2d_inspector or Live2DModelInspector(resolved_static_dir)
        discovered_models = inspector.list_models()
        bindings_by_char: dict[str, Any] = {}
        if container.live2d_binding_store is not None:
            for item in await container.live2d_binding_store.list_all():
                bindings_by_char[item.character_id] = item
        live2d_characters = []
        for c in cards:
            b = bindings_by_char.get(c.character_id)
            eff_model_id = b.model_id if b is not None else c.live2d.model_id
            eff_enabled = bool((b is not None or c.live2d.enabled) and inspector.get_model(eff_model_id) is not None)
            live2d_characters.append(
                {
                    "character_id": c.character_id,
                    "enabled": eff_enabled,
                    "model_id": eff_model_id,
                }
            )
        live2d_info = {
            "schema_version": "1.0",
            "renderer": "live2d",
            "enabled": any(item["enabled"] for item in live2d_characters),
            "sdk_present": inspector.is_sdk_present(),
            "discovered_models_count": len(discovered_models),
            "characters": live2d_characters,
        }

        # 3. TTS 能力（含容器生命週期狀態）
        lifecycle_snap = container.tts_lifecycle.snapshot()
        if container.tts_client is not None:
            tts_health = await container.tts_client.check_health(force=False)
            tts_info = {
                "provider": container.tts_client.provider_name,
                "fallback_provider": tts_health.fallback_provider,
                "fallback_active": tts_health.fallback_active,
                "enabled": tts_health.enabled,
                "available": tts_health.online,
                "night_mode_unloaded": bool(
                    tts_health.night_mode_unloaded
                    or (lifecycle_snap.auto_slept and lifecycle_snap.container_state == "stopped")
                ),
                "lifecycle_managed": lifecycle_snap.lifecycle_managed,
                "container_state": lifecycle_snap.container_state,
                "auto_sleep_sec": lifecycle_snap.auto_sleep_sec,
                "detail": tts_health.error,
            }
        else:
            tts_info = {
                "provider": "disabled",
                "fallback_provider": "disabled",
                "fallback_active": False,
                "enabled": False,
                "available": False,
                "night_mode_unloaded": False,
                "lifecycle_managed": lifecycle_snap.lifecycle_managed,
                "container_state": lifecycle_snap.container_state,
                "auto_sleep_sec": lifecycle_snap.auto_sleep_sec,
                "detail": "TTS 尚未初始化",
            }

        # 3.5 Host Ops Bridge 能力
        ops_health = None
        if container.ops_bridge is not None:
            ops_health = await container.ops_bridge.health()
            ops_bridge_info = ops_health.to_capability_dict()
        else:
            ops_bridge_info = {
                "enabled": False,
                "available": False,
                "protocol_version": "1.0",
                "capabilities": {"docker": [], "wol": [], "agent_exec": []},
                "detail": "尚未設定 OPS_BRIDGE_URL",
            }

        # 4. Tools 能力（含二進位依賴檢查）
        tools_info = (
            container.tool_registry.list_capabilities()
            if container.tool_registry is not None
            else []
        )

        # 5. AgentHost / 雙引擎能力（已徹底拔除舊版 Herdr Bridge）
        engine_specs = [spec.to_dict() for spec in list_worker_engine_specs()]
        if container.agent_host is not None:
            if container.agent_host.dual_engine_enabled:
                uses_ops = bool(container.ops_bridge is not None and container.ops_bridge.is_configured)
                if uses_ops and ops_health is not None:
                    ops_engines = ops_health.agent_exec_engines()
                    agent_host_info = {
                        "enabled": True,
                        "bridge": "ops_bridge",
                        "protocol_version": ops_health.protocol_version,
                        "available": bool(ops_health.ok and bool(ops_engines)),
                        "active_engines": ops_engines or ["pi", "agy"],
                        "engine_specs": engine_specs,
                        "dual_engine_enabled": True,
                        "routing_policy_version": container.agent_host.router.policy.version,
                        "skills_catalog": dict(container.agent_host.router.policy.skill_paths),
                        "detail": ops_health.error if not ops_health.ok else (
                            None if ops_engines else "Ops Bridge 尚未啟用 agent_exec 模組"
                        ),
                    }
                else:
                    agent_host_info = {
                        "enabled": True,
                        "bridge": "local_subprocess",
                        "protocol_version": "1.0",
                        "available": True,
                        "active_engines": ["pi", "agy"],
                        "engine_specs": engine_specs,
                        "dual_engine_enabled": True,
                        "routing_policy_version": container.agent_host.router.policy.version,
                        "skills_catalog": dict(container.agent_host.router.policy.skill_paths),
                        "detail": None,
                    }
            else:
                agent_host_info = {
                    "enabled": False,
                    "bridge": "disabled",
                    "protocol_version": "1.0",
                    "available": False,
                    "active_engines": [],
                    "engine_specs": engine_specs,
                    "dual_engine_enabled": False,
                    "routing_policy_version": container.agent_host.router.policy.version,
                    "skills_catalog": dict(container.agent_host.router.policy.skill_paths),
                    "detail": "雙引擎執行器未啟用（請設定 ENABLE_DUAL_ENGINE_RUNNERS=true）",
                }
        else:
            agent_host_info = {
                "enabled": False,
                "bridge": "disabled",
                "protocol_version": "1.0",
                "available": False,
                "active_engines": [],
                "engine_specs": engine_specs,
                "dual_engine_enabled": False,
                "routing_policy_version": "2.0",
                "skills_catalog": {},
                "detail": "AgentHost 尚未初始化",
            }

        return {
            "api_version": "1.0",
            "llm_slots": llm_slots,
            "live2d": live2d_info,
            "tts": tts_info,
            "ops_bridge": ops_bridge_info,
            "tools": tools_info,
            "agent_host": agent_host_info,
            "phase4_reserved": build_phase4_reserved_capabilities(
                personal_scheduler=container.personal_scheduler,
                notifier=container.notifier,
            ),
            "runtime": (
                container.runtime_settings.snapshot.to_dict()
                if container.runtime_settings is not None
                else {}
            ),
        }

    @fastapi_app.get("/api/runtime/settings")
    async def get_runtime_settings(request: Request) -> Any:
        """取得目前的執行期動態開關狀態（外部迷因熱度榜與長期掛機模式）。"""
        container = _get_container(request.app)
        if container.runtime_settings is None:
            return _error_envelope(503, "RUNTIME_SETTINGS_UNAVAILABLE", "執行期開關存儲尚未初始化。")
        return {"settings": container.runtime_settings.snapshot.to_dict()}

    @fastapi_app.patch("/api/runtime/settings")
    async def patch_runtime_settings(
        payload: PatchRuntimeSettingsRequest,
        request: Request,
    ) -> Any:
        """免重啟即時更新執行期開關；解除長期掛機時自動平移活躍核心記憶時間補償。"""
        container = _get_container(request.app)
        if container.runtime_settings is None:
            return _error_envelope(503, "RUNTIME_SETTINGS_UNAVAILABLE", "執行期開關存儲尚未初始化。")
        if (
            payload.trend_radar_enabled is None
            and payload.standby_mode_enabled is None
            and payload.agy_model is None
            and payload.agy_effort is None
        ):
            return _error_envelope(
                400,
                "INVALID_PAYLOAD",
                "請至少提供 trend_radar_enabled、standby_mode_enabled、agy_model 或 agy_effort 其中一項欄位。",
            )
        if payload.agy_model is not None:
            cleaned_model = payload.agy_model.strip()
            if cleaned_model and not re.match(r"^[A-Za-z0-9._:/-]{1,80}$", cleaned_model):
                return _error_envelope(
                    400,
                    "INVALID_PAYLOAD",
                    "agy_model 格式無效（僅允許英數與 . _ : / -，上限 80 字元）。",
                )
        try:
            updated = await container.runtime_settings.update(
                trend_radar_enabled=payload.trend_radar_enabled,
                standby_mode_enabled=payload.standby_mode_enabled,
                agy_model=payload.agy_model,
                agy_effort=payload.agy_effort,
            )
        except ValueError as exc:
            return _error_envelope(400, "INVALID_PAYLOAD", str(exc))
        # 開啟待機模式時背景停止 TTS 容器以釋放記憶體；解除待機維持按需喚醒
        if payload.standby_mode_enabled is True and container.tts_lifecycle.lifecycle_managed:
            asyncio.create_task(container.tts_lifecycle.stop_for_standby())
        return {"settings": updated}

    def _require_llm_router(container: AppContainer) -> LLMRouter | JSONResponse:
        if container.llm_router is None:
            return _error_envelope(503, "LLM_ROUTER_UNAVAILABLE", "LLM 路由器尚未初始化。")
        return container.llm_router

    @fastapi_app.get("/api/llm/keys")
    async def list_llm_keys(request: Request) -> Any:
        """即時掃描 `.env.secrets`（含環境變數回退）並回傳金鑰變數名與末 4 碼遮罩。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        return {"keys": router_or_err.list_available_key_refs()}

    @fastapi_app.get("/api/llm/pricing-catalog")
    async def get_llm_pricing_catalog() -> dict[str, Any]:
        """回傳後端內建官方模型參考定價表（含 Flex 5 折支援標記，供前端自動帶入單價）。"""
        return {"catalog": export_pricing_catalog()}

    @fastapi_app.post("/api/llm/discover-models")
    async def discover_llm_models(
        payload: DiscoverModelsRequest,
        request: Request,
    ) -> Any:
        """探測指定供應商與金鑰引用可用的遠端模型清單，並附帶常用預設清單（絕不外洩明文金鑰）。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        try:
            return await router_or_err.discover_models(
                provider=payload.provider,
                api_key_env=payload.api_key_env,
                base_url=payload.base_url,
            )
        except LLMOpsError as exc:
            return _error_envelope(exc.status_code, exc.code, exc.message)

    @fastapi_app.get("/api/llm/profiles")
    async def list_llm_profiles(request: Request) -> Any:
        """列出所有模型設定檔（僅含 api_key_ref 與遮罩，絕無明文金鑰）。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        return {"profiles": router_or_err.list_profiles()}

    @fastapi_app.post("/api/llm/profiles", status_code=201)
    async def create_llm_profile(
        payload: CreateLLMProfileRequest,
        request: Request,
    ) -> Any:
        """新增模型設定檔並即時觸發原子熱重載。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        if router_or_err.get_profile(payload.id.strip()) is not None:
            return _error_envelope(
                409,
                "PROFILE_ALREADY_EXISTS",
                f"模型設定檔 '{payload.id.strip()}' 已存在，請改用 PATCH 更新或使用其他 ID。",
            )
        try:
            created = await router_or_err.upsert_profile(
                ProfileCreateOrUpdate(
                    id=payload.id,
                    display_name=payload.display_name,
                    provider_type=payload.provider_type,
                    model_id=payload.model_id,
                    base_url=payload.base_url,
                    api_key_ref=payload.api_key_ref,
                    thinking_budget=payload.thinking_budget,
                    thinking_level=payload.thinking_level,
                    service_tier=payload.service_tier,
                    input_price_per_1m=payload.input_price_per_1m,
                    cached_price_per_1m=payload.cached_price_per_1m,
                    output_price_per_1m=payload.output_price_per_1m,
                    thinking_price_per_1m=payload.thinking_price_per_1m,
                    is_enabled=payload.is_enabled,
                )
            )
        except LLMOpsError as exc:
            return _error_envelope(exc.status_code, exc.code, exc.message)
        return {"profile": created.to_dict()}

    @fastapi_app.patch("/api/llm/profiles/{profile_id}")
    async def patch_llm_profile(
        profile_id: str,
        payload: PatchLLMProfileRequest,
        request: Request,
    ) -> Any:
        """更新既有模型設定檔（含單價、thinking_budget、啟用狀態）並立即原子熱重載。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        existing = router_or_err.get_profile(profile_id.strip())
        if existing is None:
            return _error_envelope(
                404,
                "PROFILE_NOT_FOUND",
                f"找不到模型設定檔 '{profile_id}'。",
            )
        next_thinking = (
            None
            if payload.clear_thinking_budget
            else (
                payload.thinking_budget
                if payload.thinking_budget is not None
                else existing.thinking_budget
            )
        )
        try:
            updated = await router_or_err.upsert_profile(
                ProfileCreateOrUpdate(
                    id=existing.id,
                    display_name=payload.display_name if payload.display_name is not None else existing.display_name,
                    provider_type=payload.provider_type if payload.provider_type is not None else existing.provider_type,
                    model_id=payload.model_id if payload.model_id is not None else existing.model_id,
                    base_url=payload.base_url if payload.base_url is not None else existing.base_url,
                    api_key_ref=payload.api_key_ref if payload.api_key_ref is not None else existing.api_key_ref,
                    thinking_budget=next_thinking,
                    thinking_level=(
                        payload.thinking_level
                        if payload.thinking_level is not None
                        else existing.thinking_level
                    ),
                    service_tier=(
                        payload.service_tier
                        if payload.service_tier is not None
                        else existing.service_tier
                    ),
                    input_price_per_1m=(
                        payload.input_price_per_1m
                        if payload.input_price_per_1m is not None
                        else existing.input_price_per_1m
                    ),
                    cached_price_per_1m=(
                        payload.cached_price_per_1m
                        if payload.cached_price_per_1m is not None
                        else existing.cached_price_per_1m
                    ),
                    output_price_per_1m=(
                        payload.output_price_per_1m
                        if payload.output_price_per_1m is not None
                        else existing.output_price_per_1m
                    ),
                    thinking_price_per_1m=(
                        payload.thinking_price_per_1m
                        if payload.thinking_price_per_1m is not None
                        else existing.thinking_price_per_1m
                    ),
                    is_enabled=payload.is_enabled if payload.is_enabled is not None else existing.is_enabled,
                )
            )
        except LLMOpsError as exc:
            return _error_envelope(exc.status_code, exc.code, exc.message)
        return {"profile": updated.to_dict()}

    @fastapi_app.delete("/api/llm/profiles/{profile_id}")
    async def delete_llm_profile(profile_id: str, request: Request) -> Any:
        """刪除未綁定路由的模型設定檔（綁定中回傳 409 與 PROFILE_IN_USE 標準信封）。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        try:
            await router_or_err.delete_profile(profile_id)
        except LLMOpsError as exc:
            return _error_envelope(exc.status_code, exc.code, exc.message)
        return {"deleted": True, "profile_id": profile_id}

    @fastapi_app.post("/api/llm/profiles/{profile_id}/test")
    async def test_llm_profile(profile_id: str, request: Request) -> Any:
        """發送極簡測試請求（max_output_tokens=5）驗證指定模型設定檔連通性與延遲。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        try:
            result = await router_or_err.test_profile(profile_id)
        except LLMOpsError as exc:
            return _error_envelope(exc.status_code, exc.code, exc.message)
        return result

    @fastapi_app.get("/api/llm/routing")
    async def get_llm_routing(request: Request) -> Any:
        """取得 5 個功能槽位目前的模型與回退模型綁定。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        return {"routing": router_or_err.get_routing()}

    @fastapi_app.put("/api/llm/routing")
    async def put_llm_routing(
        payload: UpdateLLMRoutingRequest,
        request: Request,
    ) -> Any:
        """熱更新一個或多個功能槽位路由並立即原子重載（免重啟生效）。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err

        updates: list[tuple[str, str, str | None, str | None]] = []
        if payload.routes:
            for slot_name, slot_cfg in payload.routes.items():
                updates.append(
                    (slot_name, slot_cfg.profile_id, slot_cfg.fallback_profile_id, slot_cfg.thinking_level)
                )
        elif payload.slot and payload.profile_id:
            updates.append(
                (payload.slot, payload.profile_id, payload.fallback_profile_id, payload.thinking_level)
            )
        else:
            return _error_envelope(
                400,
                "INVALID_ROUTING_PAYLOAD",
                "請提供 slot + profile_id，或提供 routes 槽位字典。",
            )

        try:
            for slot_name, pid, fb_id, tl in updates:
                await router_or_err.update_routing(slot_name, pid, fb_id, thinking_level=tl)
        except LLMOpsError as exc:
            return _error_envelope(exc.status_code, exc.code, exc.message)

        return {"routing": router_or_err.get_routing()}

    @fastapi_app.get("/api/llm/usage/summary")
    async def get_llm_usage_summary(
        request: Request,
        range: str = "today",
    ) -> Any:
        """依區間（today / 7d / 30d）回傳全站 Token 統計、快取命中率、預估費用與分組彙總。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        try:
            summary = await router_or_err.tracker.get_summary(range_key=range)
            if container.search_service is not None:
                summary["exa_budget"] = await container.search_service.get_exa_budget_status()
            return summary
        except LLMOpsError as exc:
            return _error_envelope(exc.status_code, exc.code, exc.message)

    @fastapi_app.get("/api/llm/usage/logs")
    async def get_llm_usage_logs(
        request: Request,
        limit: int = 50,
        offset: int = 0,
        feature: str | None = None,
        status: str | None = None,
    ) -> Any:
        """分頁查詢全站 LLM 呼叫明細。"""
        container = _get_container(request.app)
        router_or_err = _require_llm_router(container)
        if isinstance(router_or_err, JSONResponse):
            return router_or_err
        try:
            logs = await router_or_err.tracker.get_logs(
                limit=limit,
                offset=offset,
                feature=feature,
                status=status,
            )
            return {"logs": logs, "limit": limit, "offset": offset}
        except LLMOpsError as exc:
            return _error_envelope(exc.status_code, exc.code, exc.message)

    @fastapi_app.post("/api/tts/preload/{character_id}")
    async def preload_tts_character(
        character_id: str,
        request: Request,
    ) -> dict[str, Any]:
        """前端切換角色時靜默預熱 TTS 單槽權重（未啟用或離線時安全回傳狀態，不報 500）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        card = container.registry.get(character_id)
        if not card.voice.enabled or container.tts_client is None or not container.tts_client.is_enabled:
            return {
                "status": "disabled",
                "character_id": character_id,
                "loaded_character_id": None,
            }
        if container.tts_lifecycle.lifecycle_managed:
            c_state = container.tts_lifecycle.container_state
            if c_state == "stopped":
                asyncio.create_task(container.tts_lifecycle.ensure_started(character_id=character_id))
                return {
                    "status": "starting",
                    "character_id": character_id,
                    "loaded_character_id": None,
                    "container_state": "starting",
                }
            if c_state == "starting":
                container.tts_lifecycle.mark_active(character_id=character_id)
                return {
                    "status": "starting",
                    "character_id": character_id,
                    "loaded_character_id": None,
                    "container_state": "starting",
                }
        return await container.tts_client.preload_character(character_id)

    @fastapi_app.get("/api/tts/audio/{audio_id}")
    async def get_tts_cached_audio(audio_id: str, request: Request) -> Response:
        """讀取單句合成音訊短效快取（TTL 預設 60 秒，供前端 Web Audio 排程播放器抓取）。"""
        container = _get_container(request.app)
        cached = container.audio_cache.get(audio_id)
        if cached is None:
            raise HTTPException(status_code=404, detail=f"找不到或已過期的音訊快取：{audio_id}")
        headers: dict[str, str] = {"Cache-Control": "no-store"}
        if cached.duration_ms is not None:
            headers["X-Audio-Duration-Ms"] = str(cached.duration_ms)
        return Response(content=cached.data, media_type=cached.media_type, headers=headers)

    @fastapi_app.get("/api/media/{character_id}/{filename}")
    async def get_character_media_file(
        character_id: str,
        filename: str,
        request: Request,
    ) -> FileResponse:
        """唯讀取得指定角色已歸檔的多模態圖片／媒體檔案（嚴格防路徑穿越）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        safe_name = Path(filename).name
        if not safe_name or safe_name != filename or ".." in filename or "/" in filename or "\\" in filename:
            raise HTTPException(status_code=400, detail="不合法的媒體檔名")
        try:
            resolved = container.media_store.resolve_path(
                AttachmentRef(
                    kind="image",
                    relative_path=f"{character_id}/{safe_name}",
                    mime_type="application/octet-stream",
                    original_filename=safe_name,
                )
            )
        except MediaStoreError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail="找不到指定的媒體檔案")
        return FileResponse(
            resolved,
            headers={"Cache-Control": "private, max-age=86400"},
        )

    @fastapi_app.post("/api/sessions/new")
    async def create_new_session(payload: NewSessionRequest, request: Request) -> dict[str, Any]:
        """為指定角色強制建立全新短期聊天視窗（相容既有端點；新版前端優先改採 WS force_new_session 延遲建庫）。"""
        container = _get_container(request.app)
        _require_valid_character(container, payload.character_id)

        session = await container.session_store.create_session(payload.character_id)
        return {
            "character_id": session.character_id,
            "session_id": session.id,
            "summary": session.summary,
            "summarized_up_to_id": session.summarized_up_to_id,
            "created_at": session.created_at,
        }

    @fastapi_app.get("/api/sessions/{character_id}")
    async def list_character_sessions(
        character_id: str,
        request: Request,
        limit: int = 30,
    ) -> dict[str, Any]:
        """列出指定角色含有實際對話的非空歷史視窗清單（供左側過往回憶收納使用，嚴格依角色隔離）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)

        clamped_limit = max(1, min(100, int(limit)))
        latest_session = await container.session_store.get_latest_session(character_id)
        latest_id = latest_session.id if latest_session is not None else None
        overviews = await container.session_store.list_non_empty_sessions(
            character_id,
            limit=clamped_limit,
        )
        return {
            "character_id": character_id,
            "latest_session_id": latest_id,
            "sessions": [
                {
                    "session_id": item.id,
                    "title": item.title,
                    "summary": item.summary,
                    "message_count": item.message_count,
                    "created_at": item.created_at,
                    "last_active_at": item.last_active_at,
                    "is_latest": latest_id is not None and item.id == latest_id,
                }
                for item in overviews
            ],
        }

    @fastapi_app.get("/api/sessions/{character_id}/{session_id}/messages")
    async def get_character_session_messages(
        character_id: str,
        session_id: int,
        request: Request,
    ) -> dict[str, Any]:
        """唯讀讀取指定角色特定歷史視窗的完整對話紀錄（排除 is_ephemeral=1，嚴格驗證角色歸屬）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)

        session = await container.session_store.get_session(character_id, session_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail=f"找不到屬於角色 '{character_id}' 的聊天視窗 #{session_id}",
            )
        messages = await container.session_store.get_session_messages(
            character_id,
            session.id,
            include_ephemeral=False,
        )
        return {
            "character_id": character_id,
            "session_id": session.id,
            "summary": session.summary,
            "created_at": session.created_at,
            "last_active_at": session.last_active_at,
            "readonly": True,
            "messages": [
                {
                    "id": m.id,
                    "role": m.role,
                    "content": m.content,
                    "attachments": _serialize_attachments(m.attachments),
                    "created_at": m.created_at,
                }
                for m in messages
            ],
        }

    @fastapi_app.get("/api/debug/memory/{character_id}")
    async def get_debug_memory(character_id: str, request: Request) -> dict[str, Any]:
        """檢視單一角色完整的短期視窗、雙層長期記憶與系統護欄狀態（嚴格隔離）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        card = container.registry.get(character_id)

        latest_session = await container.session_store.get_latest_session(character_id)
        short_term: dict[str, Any]
        if latest_session is None:
            short_term = {
                "session_id": None,
                "summary": "",
                "summarized_up_to_id": 0,
                "unsummarized_count": 0,
                "last_active_at": None,
                "recent_messages": [],
            }
        else:
            unsummarized_count = await container.session_store.count_unsummarized_messages(
                character_id,
                latest_session.id,
                summarized_up_to_id=latest_session.summarized_up_to_id,
            )
            recent_msgs = await container.session_store.get_recent_unsummarized_messages(
                character_id,
                latest_session.id,
                summarized_up_to_id=latest_session.summarized_up_to_id,
                max_messages=16,
            )
            short_term = {
                "session_id": latest_session.id,
                "summary": latest_session.summary,
                "summarized_up_to_id": latest_session.summarized_up_to_id,
                "unsummarized_count": unsummarized_count,
                "last_active_at": latest_session.last_active_at,
                "recent_messages": [
                    {
                        "id": m.id,
                        "role": m.role,
                        "content": m.content,
                        "attachments": _serialize_attachments(m.attachments),
                        "is_ephemeral": m.is_ephemeral,
                        "created_at": m.created_at,
                    }
                    for m in recent_msgs
                ],
            }

        active_core_memories = await container.long_term_store.list_core_memories(character_id)
        all_core_memories = await container.long_term_store.list_all_core_memories(character_id)
        core_memory_counts = await container.long_term_store.get_core_memory_status_counts(character_id)
        history_core_memories = [m for m in all_core_memories if m.status != "active"]
        self_notes = await container.long_term_store.list_self_notes(character_id)
        diaries = await container.long_term_store.get_recent_diaries_chronological(
            character_id,
            days=3,
        )
        last_extracted_msg_id = await container.long_term_store.get_cursor(character_id)

        return {
            "character_id": card.character_id,
            "character_name": card.name,
            "short_term": short_term,
            "core_memory": [_serialize_core_item(item) for item in active_core_memories],
            "core_memory_counts": core_memory_counts,
            "core_memory_history": [_serialize_core_item(item) for item in history_core_memories],
            "self_notes": [
                {
                    "id": note.id,
                    "content": note.content,
                    "created_at": note.created_at,
                    "last_reinforced_at": note.last_reinforced_at,
                }
                for note in self_notes
            ],
            "diaries": [
                {
                    "diary_date": entry.diary_date,
                    "content": entry.display_content,
                    "keywords": entry.keywords,
                }
                for entry in diaries
            ],
            "system_guard": {
                "last_extracted_msg_id": last_extracted_msg_id,
                "daily_bg_llm_used": container.budget_guard.used_today,
                "daily_bg_llm_limit": container.budget_guard.daily_limit,
            },
        }

    @fastapi_app.post("/api/debug/memory/{character_id}")
    async def create_debug_core_memory(
        character_id: str,
        payload: CreateCoreMemoryRequest,
        request: Request,
    ) -> dict[str, Any]:
        """手動為指定角色新增一條活躍核心記憶（嚴格按 character_id 隔離）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        try:
            created = await container.long_term_store.create_core_memory(
                character_id,
                payload.content,
                keywords=payload.keywords,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "character_id": character_id,
            "item": _serialize_core_item(created),
        }

    @fastapi_app.patch("/api/debug/memory/{character_id}/{memory_id}")
    async def update_debug_core_memory(
        character_id: str,
        memory_id: int,
        payload: UpdateCoreMemoryRequest,
        request: Request,
    ) -> dict[str, Any]:
        """手動修改指定角色特定核心記憶的 content 或 keywords（跨角色回傳 404）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        if payload.content is None and payload.keywords is None:
            raise HTTPException(status_code=400, detail="請至少提供 content 或 keywords 其中一項更新欄位")
        try:
            updated = await container.long_term_store.update_core_memory_manual(
                character_id,
                memory_id,
                content=payload.content,
                keywords=payload.keywords,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(
                status_code=404,
                detail=f"找不到屬於角色 '{character_id}' 的核心記憶 #{memory_id}",
            )
        return {
            "character_id": character_id,
            "item": _serialize_core_item(updated),
        }

    @fastapi_app.delete("/api/debug/memory/{character_id}/{memory_id}")
    async def retire_debug_core_memory(
        character_id: str,
        memory_id: int,
        request: Request,
    ) -> dict[str, Any]:
        """軟刪除指定角色的特定核心記憶（標記 status='retired'，不硬刪除）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        retired = await container.long_term_store.retire_core_memory(character_id, memory_id)
        if retired is None:
            raise HTTPException(
                status_code=404,
                detail=f"找不到屬於角色 '{character_id}' 的核心記憶 #{memory_id}",
            )
        return {
            "character_id": character_id,
            "item": _serialize_core_item(retired),
        }

    @fastapi_app.post("/api/debug/memory/{character_id}/{memory_id}/restore")
    async def restore_debug_core_memory(
        character_id: str,
        memory_id: int,
        request: Request,
    ) -> dict[str, Any]:
        """將已退場（retired / superseded / archived）的核心記憶一鍵復原為 active。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        restored = await container.long_term_store.restore_core_memory(character_id, memory_id)
        if restored is None:
            raise HTTPException(
                status_code=404,
                detail=f"找不到屬於角色 '{character_id}' 的核心記憶 #{memory_id}",
            )
        return {
            "character_id": character_id,
            "item": _serialize_core_item(restored),
        }

    @fastapi_app.get("/api/debug/memory/{character_id}/export")
    async def export_debug_memory_markdown(
        character_id: str,
        request: Request,
    ) -> PlainTextResponse:
        """將指定角色的活躍／歷史 core_memory、近期 diaries 與 self_notes 匯出為純文字 Markdown。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        card = container.registry.get(character_id)

        active_mems = await container.long_term_store.list_core_memories(character_id, limit=None)
        all_mems = await container.long_term_store.list_all_core_memories(character_id)
        history_mems = [m for m in all_mems if m.status != "active"]
        diaries = await container.long_term_store.get_recent_diaries_chronological(
            character_id,
            days=30,
        )
        self_notes = await container.long_term_store.list_self_notes(character_id)

        exported_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z").strip()
        lines: list[str] = [
            f"# {card.name}（`{card.character_id}`）記憶匯出",
            "",
            f"> 匯出時間：{exported_at}",
            "",
            f"## 活躍核心記憶（active，共 {len(active_mems)} 條）",
            "",
        ]
        if active_mems:
            for item in active_mems:
                kw_part = f" | 關鍵詞：`{item.keywords}`" if item.keywords else ""
                lines.append(
                    f"- **#{item.id}** {item.content}（權重 `{item.weight}`{kw_part}）"
                )
        else:
            lines.append("- （尚無活躍核心記憶）")

        lines.extend(
            [
                "",
                f"## 歷史演變與已退場記憶（共 {len(history_mems)} 條）",
                "",
            ]
        )
        if history_mems:
            for item in history_mems:
                extra_bits: list[str] = [f"狀態：`{item.status}`"]
                if item.superseded_by is not None:
                    extra_bits.append(f"已被 `#{item.superseded_by}` 取代")
                if item.valid_until:
                    extra_bits.append(f"截止：`{item.valid_until[:19]}`")
                if item.keywords:
                    extra_bits.append(f"關鍵詞：`{item.keywords}`")
                lines.append(f"- **#{item.id}** {item.content}（{' / '.join(extra_bits)}）")
        else:
            lines.append("- （尚無歷史演變或已退場記憶）")

        lines.extend(
            [
                "",
                f"## 近期角色日記（共 {len(diaries)} 篇）",
                "",
            ]
        )
        if diaries:
            for entry in diaries:
                kw_suffix = f"（關鍵詞：`{entry.keywords}`）" if entry.keywords else ""
                lines.append(f"- **[{entry.diary_date}]** {entry.display_content}{kw_suffix}")
        else:
            lines.append("- （尚無角色日記）")

        if self_notes:
            lines.extend(["", f"## 自我體悟（self_notes，共 {len(self_notes)} 條）", ""])
            for note in self_notes:
                lines.append(f"- **#{note.id}** {note.content}")

        markdown_body = "\n".join(lines) + "\n"
        return PlainTextResponse(
            content=markdown_body,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{card.character_id}_memory.md"'
            },
        )

    @fastapi_app.post("/api/debug/extract/{character_id}")
    async def trigger_debug_extract(character_id: str, request: Request) -> dict[str, Any]:
        """手動立即觸發一次指定角色的 Post-Turn Extraction 核心記憶萃取。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)

        if container.post_turn_extractor is None:
            raise HTTPException(
                status_code=503,
                detail=container.provider_error or "尚未設定有效 LLM Provider，無法執行萃取",
            )

        executed = await container.post_turn_extractor.extract_once(character_id)
        cursor_id = await container.long_term_store.get_cursor(character_id)
        core_count = len(await container.long_term_store.list_core_memories(character_id))
        return {
            "character_id": character_id,
            "executed": executed,
            "last_extracted_msg_id": cursor_id,
            "core_memory_count": core_count,
            "daily_bg_llm_used": container.budget_guard.used_today,
            "daily_bg_llm_limit": container.budget_guard.daily_limit,
        }

    @fastapi_app.post("/api/debug/dream/{character_id}")
    async def trigger_debug_dream(character_id: str, request: Request) -> dict[str, Any]:
        """手動立即觸發一次指定角色的 DreamCycle 日記生成（方便實測免等 03:30）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)

        if container.dream_scheduler is None:
            raise HTTPException(
                status_code=503,
                detail=container.provider_error or "尚未設定有效 LLM Provider，無法執行日記生成",
            )

        result = await container.dream_scheduler.trigger_for_character(
            character_id,
            fallback_to_today=True,
        )
        result["daily_bg_llm_used"] = container.budget_guard.used_today
        result["daily_bg_llm_limit"] = container.budget_guard.daily_limit
        return result

    @fastapi_app.get("/api/debug/search/{character_id}")
    async def debug_fts_search(
        character_id: str,
        request: Request,
        q: str = "",
    ) -> dict[str, Any]:
        """測試單一角色的零延遲規則式 Retrieval Gate 與 SQLite FTS5 跨歷史檢索結果。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)

        gate = (
            container.chat_service.retrieval_gate
            if (container.chat_service is not None and container.chat_service.retrieval_gate is not None)
            else MemoryRetrievalGate(FTSMemoryRetriever(container.database))
        )
        result = await gate.retrieve(character_id, q, reinforce_recalled=False)
        return {
            "character_id": character_id,
            "query": q,
            "triggered": result.triggered,
            "reason": result.reason,
            "has_recall_cue": result.has_recall_cue,
            "latency_ms": result.latency_ms,
            "extracted_terms": {
                "primary": list(result.extracted_terms.primary_terms),
                "fts_terms": list(result.extracted_terms.fts_terms),
                "short_terms": list(result.extracted_terms.short_terms),
            },
            "hits": [
                {
                    "source": item.source,
                    "row_id": item.row_id,
                    "date": item.date_label,
                    "score": item.score,
                    "matched_terms": list(item.matched_terms),
                    "memory_status": item.memory_status,
                    "content": item.content,
                }
                for item in result.snippets
            ],
            "formatted_block": result.formatted_block,
        }

    @fastapi_app.get("/api/trends")
    async def list_external_trends(
        request: Request,
        category: str = "all",
        limit: int = 15,
    ) -> dict[str, Any]:
        """檢視隔離的外部迷因與熱點熱度榜（系統全域共享，絕不混入角色私人記憶）。"""
        container = _get_container(request.app)
        if container.external_store is None:
            return {"trends": [], "knowledge_count": 0}

        items = await container.external_store.list_active_trends(
            category=None if category in ("", "all") else category,
            limit=max(1, min(50, limit)),
            unsurfaced_first=False,
        )
        notes = await container.external_store.list_knowledge_notes(limit=20)
        return {
            "category": category,
            "trends": [_serialize_trend_item(it) for it in items],
            "knowledge_count": len(notes),
            "daily_bg_llm_used": container.budget_guard.used_today,
            "daily_bg_llm_limit": container.budget_guard.daily_limit,
        }

    @fastapi_app.post("/api/trends/refresh")
    async def refresh_external_trends(request: Request) -> dict[str, Any]:
        """手動立即執行一輪 TrendRadar（純 SQL 衰減＋外部採集＋語意歸併加權）。"""
        container = _get_container(request.app)
        if container.trend_radar_service is None:
            raise HTTPException(status_code=503, detail="TrendRadar 服務尚未初始化")
        if (
            container.runtime_settings is not None
            and not container.runtime_settings.is_trend_radar_enabled()
        ):
            return {
                "disabled": True,
                "collected_count": 0,
                "created_count": 0,
                "merged_count": 0,
                "decayed_count": 0,
                "expired_count": 0,
                "reason": "外部迷因熱度榜目前已手動關閉，已略過更新（0 API 消耗、停止迷因庫衰減）",
                "daily_bg_llm_used": container.budget_guard.used_today,
                "daily_bg_llm_limit": container.budget_guard.daily_limit,
            }
        res = await container.trend_radar_service.run_collection_cycle()
        return {
            "collected_count": res.collected_count,
            "created_count": res.created_count,
            "merged_count": res.merged_count,
            "decayed_count": res.decayed_count,
            "expired_count": res.expired_count,
            "reason": res.reason,
            "daily_bg_llm_used": container.budget_guard.used_today,
            "daily_bg_llm_limit": container.budget_guard.daily_limit,
        }

    @fastapi_app.post("/api/trends/ingest")
    async def ingest_external_trends(
        payload: IngestTrendsRequest,
        request: Request,
    ) -> dict[str, Any]:
        """標準批次入庫端點：供未來錯峰 Threads 原生流或外部腳本投餵並自動執行語意熱度加權。"""
        container = _get_container(request.app)
        if container.trend_radar_service is None:
            raise HTTPException(status_code=503, detail="TrendRadar 服務尚未初始化")
        raw_items = [
            RawTrendItem(
                title=entry.title,
                snippet=entry.snippet,
                category=entry.category,
                source=entry.source,
                url=entry.url,
                likes=entry.likes,
                published_at=entry.published_at or None,
            )
            for entry in payload.items
        ]
        res = await container.trend_radar_service.ingest_raw_items(
            raw_items,
            use_llm=payload.use_llm,
        )
        return {
            "received_count": res.received_count,
            "created_count": res.created_count,
            "merged_count": res.merged_count,
            "used_llm_merge": res.used_llm_merge,
            "topics": [_serialize_trend_item(t) for t in res.topics],
        }

    @fastapi_app.get("/api/incognito/{character_id}")
    async def get_incognito_session(character_id: str, request: Request) -> dict[str, Any]:
        """取得指定角色目前純記憶體無痕視窗之尚未過期訊息與剩餘存活秒數。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        return container.incognito_store.get_status(character_id)

    @fastapi_app.post("/api/incognito/{character_id}/clear")
    async def clear_incognito_session(character_id: str, request: Request) -> dict[str, Any]:
        """立即手動清空指定角色的純記憶體無痕視窗（不影響正式資料庫）。"""
        container = _get_container(request.app)
        _require_valid_character(container, character_id)
        cleared_count = container.incognito_store.clear(character_id)
        return {
            "character_id": character_id,
            "cleared_count": cleared_count,
        }

    @fastapi_app.get("/api/debug/nas")
    async def debug_nas_status(request: Request) -> dict[str, Any]:
        """唯讀檢視目前 NAS 硬體資源、Docker 容器與 ZFS/Sanoid/SMART 狀態（免 LLM 呼叫）。"""
        container = _get_container(request.app)
        if container.nas_monitor is None:
            raise HTTPException(status_code=503, detail="NAS 監控服務尚未初始化")
        health, docker_status, storage_jobs = await asyncio.gather(
            container.nas_monitor.get_nas_health(),
            container.nas_monitor.get_docker_status(),
            container.nas_monitor.get_nas_storage_and_jobs(),
        )
        return {
            "health": health,
            "docker": docker_status,
            "storage_and_jobs": storage_jobs,
        }

    # =========================================================================
    # AgentHost 項目控制面、雙層審批與跨項目備忘 REST API（規格書 6.1）
    # =========================================================================

    @fastapi_app.get("/api/agent/status")
    async def get_agent_status(request: Request) -> dict[str, Any]:
        """回傳雙引擎執行環境與 Host Ops Bridge 連線狀態、可用引擎與白名單工作目錄清單。"""
        host = _require_agent_host(_get_container(request.app))
        status_obj = await host.get_status()
        return status_obj.model_dump()

    @fastapi_app.get("/api/agent/projects")
    async def list_agent_projects(
        request: Request,
        status: str = "all",
        limit: int = 50,
    ) -> dict[str, Any]:
        """列出 Agent 項目清單（支援 `?status=open`、`archived` 或 `all`，向下相容舊狀態篩選值）。"""
        host = _require_agent_host(_get_container(request.app))
        raw_status = status.strip().lower()
        statuses: list[str] | None
        if raw_status in ("", "all"):
            statuses = None
        else:
            parsed = [s.strip() for s in raw_status.split(",") if s.strip()]
            invalid = [s for s in parsed if s not in LEGACY_AGENT_PROJECT_STATUSES]
            if invalid:
                raise HTTPException(
                    status_code=400,
                    detail=f"不支援的項目狀態篩選值：{', '.join(invalid)}",
                )
            statuses = parsed

        clamped_limit = max(1, min(200, int(limit)))
        projects = await host.list_projects(statuses=statuses, limit=clamped_limit)  # type: ignore[arg-type]
        return {"projects": [p.to_api_dict() for p in projects]}

    @fastapi_app.post("/api/agent/projects")
    async def create_agent_project(
        payload: CreateAgentProjectRequest,
        request: Request,
    ) -> dict[str, Any]:
        """手動建立新的獨立 Agent 項目聊天室（驗證白名單 cwd）。"""
        host = _require_agent_host(_get_container(request.app))
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="項目標題不可為空白")
        try:
            project = await host.create_project(
                title=title,
                cwd=payload.cwd,
                source_character_id=payload.source_character_id,
                initial_message=payload.initial_message,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"project": project.to_api_dict()}

    @fastapi_app.get("/api/agent/projects/{project_id}")
    async def get_agent_project_detail(
        project_id: int,
        request: Request,
        jobs_limit: int = 20,
    ) -> dict[str, Any]:
        """取得單一項目詳情、關聯最新派工紀錄與雙引擎執行環境就緒狀態。"""
        host = _require_agent_host(_get_container(request.app))
        clamped_jobs_limit = max(1, min(100, int(jobs_limit)))
        detail = await host.get_project_detail(project_id, jobs_limit=clamped_jobs_limit)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"找不到 Agent 項目 #{project_id}")
        return detail.to_api_dict()

    @fastapi_app.patch("/api/agent/projects/{project_id}")
    async def update_agent_project(
        project_id: int,
        payload: UpdateAgentProjectRequest,
        request: Request,
    ) -> dict[str, Any]:
        """更新 Agent 項目標題或狀態（`open` / `archived`）。"""
        host = _require_agent_host(_get_container(request.app))
        if payload.title is None and payload.status is None:
            raise HTTPException(status_code=400, detail="請至少提供 title 或 status 其中一項更新欄位")
        try:
            updated = await host.update_project(
                project_id,
                title=payload.title,
                status=payload.status,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail=f"找不到 Agent 項目 #{project_id}")
        return {"project": updated.to_api_dict()}

    @fastapi_app.delete("/api/agent/projects/{project_id}")
    async def delete_agent_project(
        project_id: int,
        request: Request,
    ) -> dict[str, Any]:
        """永久刪除指定 Agent 項目聊天室及其對話與派工紀錄。"""
        host = _require_agent_host(_get_container(request.app))
        deleted = await host.delete_project(project_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"找不到 Agent 項目 #{project_id}")
        return {"deleted": True, "project_id": project_id}

    @fastapi_app.get("/api/agent/projects/{project_id}/messages")
    async def list_agent_project_messages(
        project_id: int,
        request: Request,
        limit: int = 100,
        before_id: int | None = None,
        after_id: int | None = None,
    ) -> dict[str, Any]:
        """讀取單一 Agent 項目的歷史對話與系統事件（支援分頁與續聊載入）。"""
        host = _require_agent_host(_get_container(request.app))
        project = await host.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail=f"找不到 Agent 項目 #{project_id}")
        clamped_limit = max(1, min(500, int(limit)))
        messages = await host.list_messages(
            project_id,
            limit=clamped_limit,
            before_id=before_id,
            after_id=after_id,
        )
        return {
            "project_id": project.id,
            "project": project.to_api_dict(),
            "messages": [m.model_dump() for m in messages],
        }

    @fastapi_app.post("/api/agent/jobs/{job_id}/decision")
    async def submit_agent_job_decision(
        job_id: int,
        payload: AgentJobDecisionRequest,
        request: Request,
    ) -> dict[str, Any]:
        """提交網頁審批決策（核准／拒絕／補充一句話透傳給子 Agent）。"""
        host = _require_agent_host(_get_container(request.app))
        try:
            job = await host.submit_job_decision(
                job_id,
                decision=payload.decision,
                note=payload.note,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job": job.model_dump()}

    @fastapi_app.post("/api/agent/jobs/{job_id}/cancel")
    async def cancel_agent_job(
        job_id: int,
        request: Request,
    ) -> dict[str, Any]:
        """中止正在執行或等待中的 Agent 派工任務。"""
        host = _require_agent_host(_get_container(request.app))
        try:
            job = await host.cancel_job(job_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job": job.model_dump()}

    @fastapi_app.get("/api/agent/notes")
    async def list_agent_notes(
        request: Request,
        scope: str | None = None,
        enabled_only: bool = False,
    ) -> dict[str, Any]:
        """列出跨項目技術備忘（`agent_notes`）。"""
        host = _require_agent_host(_get_container(request.app))
        notes = await host.list_notes(scope=scope, enabled_only=enabled_only)
        return {"notes": [n.model_dump() for n in notes]}

    @fastapi_app.post("/api/agent/notes")
    async def create_agent_note(
        payload: CreateAgentNoteRequest,
        request: Request,
    ) -> dict[str, Any]:
        """手動新增跨項目技術備忘（僅手動或經確認寫入，不自動亂萃取）。"""
        host = _require_agent_host(_get_container(request.app))
        try:
            note = await host.create_note(
                title=payload.title,
                content=payload.content,
                scope=payload.scope,
                enabled=payload.enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"note": note.model_dump()}

    @fastapi_app.patch("/api/agent/notes/{note_id}")
    async def update_agent_note(
        note_id: int,
        payload: UpdateAgentNoteRequest,
        request: Request,
    ) -> dict[str, Any]:
        """修改指定跨項目技術備忘的標題、內文、作用範圍或啟用開關。"""
        host = _require_agent_host(_get_container(request.app))
        if (
            payload.scope is None
            and payload.title is None
            and payload.content is None
            and payload.enabled is None
        ):
            raise HTTPException(status_code=400, detail="請至少提供一項欲更新的備忘欄位")
        try:
            updated = await host.update_note(
                note_id,
                scope=payload.scope,
                title=payload.title,
                content=payload.content,
                enabled=payload.enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail=f"找不到技術備忘 #{note_id}")
        return {"note": updated.model_dump()}

    @fastapi_app.delete("/api/agent/notes/{note_id}")
    async def delete_agent_note(
        note_id: int,
        request: Request,
    ) -> dict[str, Any]:
        """刪除指定的跨項目技術備忘。"""
        host = _require_agent_host(_get_container(request.app))
        deleted = await host.delete_note(note_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"找不到技術備忘 #{note_id}")
        return {"deleted": True, "note_id": note_id}

    @fastapi_app.websocket("/ws/agent/{project_id}")
    async def websocket_agent_project(websocket: WebSocket, project_id: int) -> None:
        """Agent 項目聊天室 WebSocket 端點（上行 message/cancel，下行 chunk/job_update/approval_request/done/error）。"""
        container = _get_container(websocket.app)
        host = container.agent_host
        if host is None:
            await websocket.close(code=1011, reason="AgentHost not initialized")
            return

        project = await host.get_project(project_id)
        if project is None:
            await websocket.close(code=1008, reason=f"Unknown agent project_id: {project_id}")
            return

        await websocket.accept()
        ws_send_lock = asyncio.Lock()
        active_turn_task: asyncio.Task[None] | None = None

        async def _safe_send(message: dict[str, Any]) -> bool:
            async with ws_send_lock:
                try:
                    await websocket.send_json(message)
                    return True
                except (WebSocketDisconnect, RuntimeError):
                    return False

        async def _run_agent_turn(
            content: str,
            preferred_engine: Any,
            dispatch_mode: Any = "orchestrated",
        ) -> None:
            try:
                await host.send_message(
                    project_id,
                    content,
                    preferred_engine=preferred_engine,
                    dispatch_mode=dispatch_mode,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await _safe_send(
                    {
                        "type": "error",
                        "project_id": project_id,
                        "message": str(exc),
                        "code": "agent_turn_error",
                    }
                )

        async with host.subscribe(project_id) as event_queue:
            async def _forward_events() -> None:
                try:
                    while True:
                        ev = await event_queue.get()
                        sent = await _safe_send(ev.to_ws_dict())
                        if not sent:
                            return
                except asyncio.CancelledError:
                    return

            forward_task = asyncio.create_task(_forward_events())
            # 連線訂閱就緒後，若最新訊息為尚未執行的初始 user 需求，依 WS 參數（前端預設 direct）自動啟動首輪
            raw_ws_mode = str(websocket.query_params.get("dispatch_mode") or "").strip().lower()
            initial_dispatch_mode = (
                raw_ws_mode if raw_ws_mode in ("direct", "orchestrated") else "orchestrated"
            )
            await host.trigger_pending_initial_turn(
                project_id,
                dispatch_mode=initial_dispatch_mode,  # type: ignore[arg-type]
            )
            try:
                while True:
                    payload = await websocket.receive_json()
                    if not isinstance(payload, dict):
                        await _safe_send(
                            {
                                "type": "error",
                                "project_id": project_id,
                                "message": "請求格式必須為 JSON 物件",
                                "code": "invalid_payload",
                            }
                        )
                        continue

                    msg_type = str(payload.get("type") or "").strip().lower()
                    if msg_type == "ping":
                        await _safe_send({"type": "pong", "project_id": project_id})
                        continue

                    if msg_type == "cancel":
                        cancelled = await host.cancel_project_turn(project_id)
                        await _safe_send(
                            {
                                "type": "cancelled",
                                "project_id": project_id,
                                "cancelled": bool(cancelled),
                            }
                        )
                        continue

                    if msg_type in ("message", ""):
                        content = str(payload.get("content") or payload.get("text") or "").strip()
                        if not content:
                            await _safe_send(
                                {
                                    "type": "error",
                                    "project_id": project_id,
                                    "message": "請輸入項目對話內容",
                                    "code": "empty_message",
                                }
                            )
                            continue

                        if active_turn_task is not None and not active_turn_task.done():
                            # 容許上一輪已推播 done、正退出 finally 的極短收尾視窗，避免誤判 turn_in_progress
                            with suppress(asyncio.TimeoutError, asyncio.CancelledError, Exception):
                                await asyncio.wait_for(asyncio.shield(active_turn_task), timeout=0.08)
                        if active_turn_task is not None and not active_turn_task.done():
                            await _safe_send(
                                {
                                    "type": "error",
                                    "project_id": project_id,
                                    "message": "上一輪技術協調仍在進行中，請稍候或先送出 cancel。",
                                    "code": "turn_in_progress",
                                }
                            )
                            continue

                        raw_engine = payload.get("preferred_engine")
                        preferred_engine = (
                            str(raw_engine).strip().lower()
                            if isinstance(raw_engine, str) and raw_engine.strip()
                            else None
                        )
                        raw_dispatch_mode = str(payload.get("dispatch_mode") or "").strip().lower()
                        dispatch_mode = (
                            raw_dispatch_mode
                            if raw_dispatch_mode in ("direct", "orchestrated")
                            else "orchestrated"
                        )
                        active_turn_task = asyncio.create_task(
                            _run_agent_turn(content, preferred_engine, dispatch_mode)
                        )
                        continue

                    await _safe_send(
                        {
                            "type": "error",
                            "project_id": project_id,
                            "message": f"不支援的事件類型：{msg_type}",
                            "code": "unsupported_event",
                        }
                    )
            except WebSocketDisconnect:
                return
            finally:
                forward_task.cancel()
                with suppress(asyncio.CancelledError):
                    await forward_task

    @fastapi_app.websocket("/ws/chat/{character_id}")
    async def websocket_chat(websocket: WebSocket, character_id: str) -> None:
        """單角色串流對話 WebSocket 端點，推送 TTFT、統一情緒分句、非同步 TTS 音訊與 Total 耗時。"""
        container = _get_container(websocket.app)
        if character_id not in container.registry:
            await websocket.close(code=1008, reason=f"Unknown character_id: {character_id}")
            return

        card = container.registry.get(character_id)
        emotion_resolver = container.registry.emotion_resolver

        await websocket.accept()
        ws_send_lock = asyncio.Lock()
        active_tts_task: asyncio.Task[None] | None = None
        active_turn_id: str | None = None
        yt_forward_task: asyncio.Task[None] | None = None

        async def _safe_send(message: dict[str, Any]) -> bool:
            async with ws_send_lock:
                try:
                    await websocket.send_json(message)
                    return True
                except (WebSocketDisconnect, RuntimeError):
                    return False

        async def _forward_youtube_jobs() -> None:
            if container.youtube_pipeline is None:
                return
            try:
                async with container.youtube_pipeline.subscribe(character_id) as yt_queue:
                    # 連線或斷線重連時立即補推進行中與近期剛完成的任務，避免重整或短暫斷線漏接完成卡片
                    for snapshot in container.youtube_pipeline.list_character_jobs(character_id):
                        sent = await _safe_send(snapshot.to_ws_dict())
                        if not sent:
                            return
                    while True:
                        update = await yt_queue.get()
                        sent = await _safe_send(update.to_ws_dict())
                        if not sent:
                            return
            except asyncio.CancelledError:
                return

        if container.youtube_pipeline is not None:
            yt_forward_task = asyncio.create_task(_forward_youtube_jobs())

        async def _cancel_active_tts() -> str | None:
            nonlocal active_tts_task, active_turn_id
            cancelled_turn = active_turn_id
            if active_tts_task is not None and not active_tts_task.done():
                active_tts_task.cancel()
                with suppress(asyncio.CancelledError):
                    await active_tts_task
            active_tts_task = None
            if cancelled_turn:
                container.audio_cache.delete_turn(cancelled_turn)
            active_turn_id = None
            return cancelled_turn

        async def _run_tts_worker(
            turn_id: str,
            queue: asyncio.Queue[tuple[Any, int, str, str] | None],
        ) -> None:
            """背景單佇列依序向 Genie-TTS 合成分句並透過 WS 補推 `audio_ready` 或 `tts_fallback`。"""
            assert container.tts_client is not None
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        return
                    chunk_obj, pause_ms, transition_kind, resolved_slot = item
                    tts_clean_text = _strip_markdown_for_tts(chunk_obj.text)
                    req = TTSSynthesisRequest(
                        character_id=character_id,
                        text=tts_clean_text,
                        emotion=chunk_obj.effective_emotion,
                        tts_slot=resolved_slot,
                        format="wav",
                        stream=False,
                        temperature=card.voice.temperature,
                        top_k=card.voice.top_k,
                        top_p=card.voice.top_p,
                        speed=card.voice.speed,
                        target_lufs=card.voice.target_lufs,
                    )

                    lifecycle = container.tts_lifecycle
                    container_is_starting = (
                        lifecycle.lifecycle_managed
                        and lifecycle.container_state in ("stopped", "starting")
                    )

                    lifecycle.begin_synthesis()
                    synth_ok = False
                    try:
                        if container_is_starting:
                            # 容器啟動中：若有備援直接走備援，否則立即以 container_starting 降級
                            if (
                                isinstance(container.tts_client, FallbackTTSProvider)
                                and container.tts_client._fallback.is_enabled
                            ):
                                synth_res = await container.tts_client._fallback.synthesize(req)
                                if not synth_res.ok:
                                    synth_res = type(synth_res)(
                                        ok=False,
                                        failure_reason="container_starting",  # type: ignore[arg-type]
                                        error_detail="TTS 容器喚醒中，備援合成亦暫時不可用",
                                    )
                            else:
                                from nyx.tts.client import TTSSynthesisResult

                                synth_res = TTSSynthesisResult(
                                    ok=False,
                                    failure_reason="container_starting",  # type: ignore[arg-type]
                                    error_detail="TTS 容器正在喚醒中，稍候就緒後將自動恢復語音",
                                )
                        else:
                            synth_res = await container.tts_client.synthesize(req)
                        synth_ok = synth_res.ok
                    finally:
                        lifecycle.end_synthesis(succeeded=synth_ok, character_id=character_id)
                    if synth_res.ok:
                        cached = container.audio_cache.put(
                            synth_res.audio_bytes,
                            media_type=synth_res.media_type,
                            duration_ms=synth_res.duration_ms,
                            character_id=character_id,
                            turn_id=turn_id,
                            chunk_id=chunk_obj.chunk_id,
                        )
                        sent = await _safe_send(
                            {
                                "type": "audio_ready",
                                "turn_id": turn_id,
                                "chunk_id": chunk_obj.chunk_id,
                                "audio_url": f"/api/tts/audio/{cached.audio_id}",
                                "duration_ms": synth_res.duration_ms,
                                "emotion": chunk_obj.emotion,
                                "effective_emotion": chunk_obj.effective_emotion,
                                "resolved_slot": synth_res.resolved_slot or resolved_slot,
                                "pause_after_ms": pause_ms,
                                "transition": transition_kind,
                                "synthesis_ms": synth_res.synthesis_ms,
                                "rtf": synth_res.rtf,
                            }
                        )
                        if not sent:
                            return
                    else:
                        sent = await _safe_send(
                            {
                                "type": "tts_fallback",
                                "turn_id": turn_id,
                                "chunk_id": chunk_obj.chunk_id,
                                "text": chunk_obj.text,
                                "emotion": chunk_obj.emotion,
                                "reason": synth_res.failure_reason or "synthesis_error",
                                "detail": synth_res.error_detail,
                            }
                        )
                        if not sent:
                            return
            except asyncio.CancelledError:
                raise

        try:
            while True:
                payload = await websocket.receive_json()
                if not isinstance(payload, dict):
                    await _safe_send({"type": "error", "message": "請求格式必須為 JSON 物件"})
                    continue

                msg_type = payload.get("type")
                if msg_type == "ping":
                    await _safe_send({"type": "pong"})
                    continue

                if msg_type == "cancel":
                    cancelled_turn = await _cancel_active_tts()
                    await _safe_send({"type": "cancelled", "turn_id": cancelled_turn})
                    continue

                user_text = str(payload.get("text", "") or "").strip()
                raw_images = payload.get("images")
                if not user_text and not raw_images:
                    await _safe_send({"type": "error", "message": "請輸入對話內容或附帶至少一張圖片"})
                    continue

                raw_mode = str(payload.get("mode", "") or "").strip().lower()
                is_incognito = bool(payload.get("incognito", False)) or raw_mode == "incognito"
                force_new_session = bool(payload.get("force_new_session", False)) and not is_incognito

                if container.chat_service is None:
                    await _safe_send(
                        {
                            "type": "error",
                            "message": container.provider_error
                            or "尚未設定有效的 LLM API 金鑰，請先於 .env.secrets 填入後重啟伺服器",
                        }
                    )
                    continue

                # 解析並暫存前端附帶的多模態圖片（結束後於 finally 自動清理暫存目錄）
                temp_upload_dir_ctx: tempfile.TemporaryDirectory[str] | None = None
                temp_attachment_paths: list[Path] = []
                if raw_images:
                    temp_upload_dir_ctx = tempfile.TemporaryDirectory(prefix="nyx_ws_img_")
                    try:
                        temp_attachment_paths = _decode_ws_images_to_temp_files(
                            raw_images,
                            Path(temp_upload_dir_ctx.name),
                        )
                    except ValueError as exc:
                        temp_upload_dir_ctx.cleanup()
                        await _safe_send({"type": "error", "message": str(exc)})
                        continue

                # 新回合送出前立即中斷上一輪未播完／未合成完的 TTS 排隊（Barge-in）
                await _cancel_active_tts()

                turn_id = f"t_{uuid.uuid4().hex[:8]}"
                active_turn_id = turn_id

                # 判斷本輪是否預期走 TTS（遵循：請求未關閉 + 角色啟用語音 + TTS 在線或正觸發喚醒）
                tts_requested = bool(payload.get("tts", True))
                tts_expected = False
                if (
                    tts_requested
                    and card.voice.enabled
                    and container.tts_client is not None
                    and container.tts_client.is_enabled
                ):
                    if container.tts_lifecycle.lifecycle_managed:
                        c_state = container.tts_lifecycle.container_state
                        if c_state == "stopped":
                            # 嚴禁阻塞 LLM：立即在背景非同步喚醒容器
                            asyncio.create_task(
                                container.tts_lifecycle.ensure_started(character_id=character_id)
                            )
                            tts_expected = True
                        elif c_state == "starting":
                            tts_expected = True
                        else:
                            health = await container.tts_client.check_health()
                            tts_expected = health.online
                    else:
                        health = await container.tts_client.check_health()
                        tts_expected = health.online

                tts_queue: asyncio.Queue[tuple[Any, int, str, str] | None] | None = None
                if tts_expected:
                    tts_queue = asyncio.Queue()
                    active_tts_task = asyncio.create_task(_run_tts_worker(turn_id, tts_queue))

                turn_started = time.perf_counter()
                ttft_holder: dict[str, float | None] = {
                    "ttft_ms": None,
                    "first_chunk_ms": None,
                }
                turn_result_holder: dict[str, ChatTurnResult] = {}
                tool_calls_counter = 0
                emitted_chunks_count = 0
                ttft_send_task: asyncio.Task[bool] | None = None

                def _on_first_token(ttft_ms: float) -> None:
                    nonlocal ttft_send_task
                    ttft_holder["ttft_ms"] = ttft_ms
                    # 收到首字時立即推送 TTFT 事件至前端，不需等待整句緩衝結束
                    ttft_send_task = asyncio.create_task(
                        _safe_send(
                            {
                                "type": "ttft",
                                "turn_id": turn_id,
                                "ttft_ms": round(ttft_ms, 1),
                            }
                        )
                    )

                def _on_metrics(ttft_ms: float | None, first_chunk_ms: float | None) -> None:
                    ttft_holder["ttft_ms"] = ttft_ms
                    ttft_holder["first_chunk_ms"] = first_chunk_ms

                async def _on_tool_status(event: ToolStatusEvent) -> None:
                    nonlocal tool_calls_counter
                    if event.status == "start":
                        tool_calls_counter += 1
                    # 預留統一 Agent 事件協定：tool_status（現已啟用）、approval_request（A3）、job_update（A4）
                    await _safe_send(
                        {
                            "type": "tool_status",
                            "turn_id": turn_id,
                            "status": event.status,
                            "tool_name": event.tool_name,
                            "call_id": event.call_id,
                            "risk_level": event.risk_level,
                            "duration_ms": (
                                round(event.duration_ms, 1)
                                if event.duration_ms is not None
                                else None
                            ),
                            "summary": event.summary,
                        }
                    )

                async def _on_agent_handoff(handoff_payload: dict[str, Any]) -> None:
                    await _safe_send(
                        {
                            "type": "agent_handoff",
                            "turn_id": turn_id,
                            "project_id": handoff_payload["project_id"],
                            "title": handoff_payload["title"],
                            "cwd": handoff_payload.get("cwd", ""),
                            "summary": handoff_payload.get("summary", ""),
                        }
                    )

                try:
                    async for chunk in container.chat_service.stream_turn(
                        character_id,
                        user_text,
                        incognito=is_incognito,
                        force_new_session=force_new_session,
                        attachment_paths=temp_attachment_paths or None,
                        on_first_token=_on_first_token,
                        on_metrics=_on_metrics,
                        on_tool_status=_on_tool_status,
                        on_agent_handoff=_on_agent_handoff,
                        _result_holder=turn_result_holder,
                    ):
                        if ttft_send_task is not None:
                            await ttft_send_task
                            ttft_send_task = None

                        emitted_chunks_count += 1
                        resolved_emo = emotion_resolver.resolve(card, chunk.effective_emotion)
                        pause_after_ms, transition_kind = emotion_resolver.compute_transition(
                            card,
                            current_emotion=chunk.effective_emotion,
                            next_emotion=chunk.next_emotion,
                            boundary_kind=chunk.boundary_kind,
                        )
                        await _safe_send(
                            {
                                "type": "chunk",
                                "turn_id": turn_id,
                                "chunk_id": chunk.chunk_id,
                                "text": chunk.text,
                                "raw_text": chunk.raw_text,
                                "emotion": chunk.emotion,
                                "effective_emotion": chunk.effective_emotion,
                                "tts_slot": resolved_emo.tts_slot,
                                "tts_expected": tts_expected,
                                "pause_after_ms": pause_after_ms,
                                "transition": transition_kind,
                                "intensity": None,
                                "motion": None,
                            }
                        )
                        if tts_queue is not None:
                            tts_queue.put_nowait(
                                (chunk, pause_after_ms, transition_kind, resolved_emo.tts_slot)
                            )

                    if ttft_send_task is not None:
                        await ttft_send_task
                        ttft_send_task = None

                    if tts_queue is not None:
                        tts_queue.put_nowait(None)

                    total_ms = (time.perf_counter() - turn_started) * 1000.0
                    turn_res = turn_result_holder.get("result")
                    incognito_routed = bool(turn_res.incognito_routed) if turn_res is not None else False
                    if is_incognito:
                        resolved_session_id = None
                    elif turn_res is not None and turn_res.session_id is not None:
                        resolved_session_id = turn_res.session_id
                    else:
                        latest_session = await container.session_store.get_latest_session(character_id)
                        resolved_session_id = latest_session.id if latest_session is not None else None
                    await _safe_send(
                        {
                            "type": "done",
                            "turn_id": turn_id,
                            "chunks_count": emitted_chunks_count,
                            "tts_expected": tts_expected,
                            "session_id": resolved_session_id,
                            "incognito": is_incognito,
                            "incognito_routed": incognito_routed,
                            "ttft_ms": (
                                round(ttft_holder["ttft_ms"], 1)
                                if ttft_holder["ttft_ms"] is not None
                                else None
                            ),
                            "first_chunk_ms": (
                                round(ttft_holder["first_chunk_ms"], 1)
                                if ttft_holder["first_chunk_ms"] is not None
                                else None
                            ),
                            "total_ms": round(total_ms, 1),
                            "tool_calls_count": tool_calls_counter,
                        }
                    )
                except Exception as exc:
                    if ttft_send_task is not None and not ttft_send_task.done():
                        ttft_send_task.cancel()
                    await _cancel_active_tts()
                    await _safe_send({"type": "error", "turn_id": turn_id, "message": str(exc)})
                finally:
                    if temp_upload_dir_ctx is not None:
                        with suppress(Exception):
                            temp_upload_dir_ctx.cleanup()
        except WebSocketDisconnect:
            return
        finally:
            if yt_forward_task is not None and not yt_forward_task.done():
                yt_forward_task.cancel()
                with suppress(asyncio.CancelledError):
                    await yt_forward_task
            await _cancel_active_tts()

    return fastapi_app


# 預設 ASGI 實例，供 `uv run uvicorn nyx.web.app:app` 直接啟動
app = create_app()
