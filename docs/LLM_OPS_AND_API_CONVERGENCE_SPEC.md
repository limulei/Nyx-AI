# Nyx 開發規格書：全站 Token 計量、LLM API 熱切換 UI 與開源 API 規範收斂

> [!NOTE]
> **架構演進備註（2026-12-14）**：本規格書第 3.5 節原針對 `HerdrBridgeClient` / `DisabledWorkerBridge` / `AGENT_BRIDGE_TOKEN` 進行收斂；Nyx v2 已徹底移除 Herdr 舊架構並全面改用 **Host Ops Bridge（`OPS_BRIDGE_TOKEN`）＋ 雙引擎（`ops-pi` + `AGY CLI`）**。

> **版本**：1.1（對齊現有架構與 124 支離線測試契約）  
> **狀態**：已核准執行

## 0. 專案目的與背景

本專案準備整理後開源上傳至 GitHub。本次迭代有兩大核心目標：

1. **全站 Token 消耗計算與大語言模型 API 管理／熱切換 UI**：覆蓋系統內**所有用到 LLM API 的功能**（主對話、日記、記憶萃取、滾動摘要、迷因雷達、上網搜尋、Agent 協調、預留翻譯槽位等），提供集中式 API Key 引用管理（即時讀取 `.env.secrets` 免重啟）、模型設定檔管理、功能槽位原子熱切換，以及 Token 與預估費用監控面板。
2. **開源 API 規範收斂**：在不破壞既有架構與 124 支離線測試的前提下，統一收斂 **Live2D**、**TTS**、**Tool（主 Agent 專用，嚴守防 OOC）**，以及 **AgentHost / Herdr Bridge / 工具人 Agent（Codex / Pi / 預留 agy）** 的介面契約與降級行為。
   - **明確排除項**：`Skill`（SOP 層）目前暫不實作，僅保留概念邊界，本次只收斂 `Tool` 規範。

### 硬性約束（Constraints）

- **零新增依賴**：維持 Python 3.13 + FastAPI + `aiosqlite` + `httpx` + `pydantic-settings`，不引入任何新第三方套件。
- **金鑰零外洩**：API Key 僅存於 `.env.secrets`（`repr=False`），資料庫與所有 HTTP/WS 回應**嚴禁出現明文金鑰**，僅能保存與顯示環境變數名稱（`api_key_ref`）與末 4 碼遮罩（短金鑰全遮蔽）。
- **即時金鑰讀取**：`.env.secrets` 掃描與 `LLMRouter` 解析金鑰皆即時讀取檔案（搭配 `os.environ` 回退），新增 API Key 後免重啟容器即可在 UI 選用。
- **原子熱切換與連線釋放**：`router.reload()` 採原子替換（snapshot swap），不中斷進行中的串流，並透過引用追蹤／安全延遲釋放不再使用的舊連線。
- **資料庫物理隔離**：LLM 設定、路由與 Token 流水帳獨立存放於 `data/llm_ops.db`（WAL 模式），比照 `data/agent.db` 與角色記憶庫 `data/nyx.db` 徹底分檔。
- **開源衛生與優雅降級**：清除程式碼與設定範本中的個人內網 IP／硬編碼路徑，補齊 `.env.secrets.example`；所有選配模組（Live2D / TTS / Herdr Bridge）未設定時必須優雅降級為 `disabled`，不得影響系統啟動。
- **向下相容**：啟動時若 `llm_ops.db` 為空，自動將 `.env` 既有主／背景模型匯入為預設 Profile（`openai_compatible` 自動正規化為 `openai_compat`）；既有的 **124/124 離線測試**必須全數維持通過。

---

## 1. 資料庫 Schema（`data/llm_ops.db`）

新增 `src/nyx/llm/ops_db.py`，初始化時啟用 `PRAGMA journal_mode=WAL;`、`PRAGMA foreign_keys=ON;`、`PRAGMA busy_timeout=5000;`。

```sql
-- 1. 模型設定檔（Profiles）
CREATE TABLE IF NOT EXISTS llm_profiles (
    id TEXT PRIMARY KEY,                     -- 例: "gemini-main", "groq-translate"
    display_name TEXT NOT NULL,              -- UI 顯示名稱
    provider_type TEXT NOT NULL
        CHECK (provider_type IN ('gemini', 'openai_compat')),
    model_id TEXT NOT NULL,                  -- 實際呼叫的模型 ID
    base_url TEXT DEFAULT NULL,              -- openai_compat 專用，Gemini 為 NULL
    api_key_ref TEXT NOT NULL,               -- 僅存 .env.secrets 變數名，如 "GEMINI_API_KEY"
    thinking_budget INTEGER DEFAULT NULL,    -- NULL=預設, 0=強制關閉思考
    input_price_per_1m REAL NOT NULL DEFAULT 0.0,
    cached_price_per_1m REAL NOT NULL DEFAULT 0.0,
    output_price_per_1m REAL NOT NULL DEFAULT 0.0,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 2. 功能槽位路由（Task-based Routing）
CREATE TABLE IF NOT EXISTS llm_routing (
    slot TEXT PRIMARY KEY
        CHECK (slot IN ('main_chat', 'background', 'web_search', 'agent', 'translation')),
    profile_id TEXT NOT NULL REFERENCES llm_profiles(id),
    fallback_profile_id TEXT DEFAULT NULL REFERENCES llm_profiles(id),
    updated_at TEXT NOT NULL
);

-- 3. 全站 API Token 消耗流水帳
CREATE TABLE IF NOT EXISTS llm_usage_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,                -- ISO-8601 本地時區時間
    slot TEXT NOT NULL,                      -- 對應 llm_routing.slot
    feature TEXT NOT NULL,                   -- chat | diary | post_turn | rolling_summary | trend_radar | web_search | agent_orchestrator | translation | tool:<name>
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
```

---

## 2. 統一 LLM 路由與 Token 遙測（`src/nyx/llm/`）

### 2.1 遙測模型與 ContextVar（`src/nyx/llm/usage.py`）

- `UsageInfo(prompt_tokens, cached_tokens, completion_tokens, thinking_tokens)`
- `UsageContext(slot, feature, character_id=None)` 與 `current_usage_context: ContextVar[UsageContext | None]`，提供 `use_usage_context(...)` 上下文管理器方便呼叫端安全設定與還原。
- `calculate_cost_usd(usage, input_price_per_1m, cached_price_per_1m, output_price_per_1m) -> float`：
  - `uncached_prompt = max(0, prompt_tokens - cached_tokens)`
  - `billable_output = completion_tokens + thinking_tokens`

### 2.2 Provider 改造與外層計量包裝

- **`StreamEvent`（`src/nyx/llm/types.py`）**：沿用既有 `kind` 判別欄位，擴充 `StreamEventKind = Literal["text_delta", "tool_call", "usage"]`，新增 `usage: UsageInfo | None = None` 與 `StreamEvent.from_usage(usage)`（僅供後端計量消費，絕不推送至前端對話氣泡）。
- **`BaseLLMProvider`（`src/nyx/llm/base.py`）**：保留既有 `generate() -> str` 簽名，新增 `generate_with_usage() -> tuple[str, UsageInfo | None]`（預設呼叫 `generate()` 回傳 `(text, None)`）與選用 `aclose()` 方法以便安全釋放舊連線。
- **`GeminiProvider`**：從非串流回應與串流末包 `usage_metadata` 讀取 `prompt_token_count`、`cached_content_token_count`、`candidates_token_count`、`thoughts_token_count`。
- **`OpenAICompatibleProvider`**：串流請求帶上 `stream_options={"include_usage": True}`，從 `usage` 讀取 `prompt_tokens`、`prompt_tokens_details.cached_tokens`、`completion_tokens`、`completion_tokens_details.reasoning_tokens`；實作 `aclose()` 釋放 `AsyncOpenAI` 連線。
- **`TrackedLLMProvider`**：包裝實際 Provider，自動計時 `latency_ms`、讀取 `current_usage_context`、寫入 `UsageTracker.record()`；遇到 `404` / `429` 且該槽位設有 `fallback_profile_id` 時自動回退並記錄；串流期間消費 `kind="usage"` 事件不向外暴露（或可選擇性透傳）。
- **`RoutedLLMProvider`**：繼承 `BaseLLMProvider`，持有 `(router, slot)` 參照；每次呼叫即時取得當前快照之 `TrackedLLMProvider` 並追蹤進行中請求引用計數，確保 `router.reload()` 原子替換時進行中串流不中斷，結束後安全關閉已淘汰的舊 Provider 連線。

### 2.3 `LLMRouter` 與 `UsageTracker`（`src/nyx/llm/router.py`）

- `LLMRouter`：
  - `initialize()`：建表、空庫時自 `.env` 匯入預設 `main_chat` / `background`（其餘槽位預設綁定 `background` 或 `main_chat`），並載入初始快照。
  - `get_provider(slot: str) -> BaseLLMProvider`：回傳 `RoutedLLMProvider(self, slot)`（動態代理，支援免重啟熱切換）。
  - `resolve_slot_profile(slot: str) -> tuple[LLMProfile, LLMProfile | None]`：供 `GeminiWebSearchClient` 等特殊工具即時取得目前槽位模型與金鑰設定。
  - `reload()`：原子重建快照（`self._snapshot = new_snapshot`），標記已不再被引用的舊 Provider 實例待進行中請求結束後安全關閉。
  - `upsert_profile(...)`、`delete_profile(profile_id)`（若被 routing 綁定則拋 `ProfileInUseError` / `ValueError`）、`update_routing(slot, profile_id, fallback_profile_id)`、`test_profile(profile_id)`。
  - `list_available_key_refs()`：即時解析 `.env.secrets` 檔案並搭配 `os.environ` 回退（排除 `AGENT_BRIDGE_TOKEN` 等非 LLM 金鑰），僅回傳 `[{"name": str, "configured": bool, "masked": str | None}]`。
- `UsageTracker`：
  - `record(entry: UsageLogCreate)`
  - `get_summary(range_key="today")`（支援 `"today"` | `"7d"` | `"30d"`）
  - `get_logs(limit=50, offset=0, feature=None, status=None)`

### 2.4 全站呼叫端接線

所有用到 LLM API 的模組改由 `LLMRouter.get_provider(slot)`（或 `resolve_slot_profile`）取得實例並透過 `use_usage_context` 標註功能：

1. `ChatService`（`slot="main_chat"`, `feature="chat"`）
2. `RollingSummaryManager`（`slot="background"`, `feature="rolling_summary"`）
3. `PostTurnExtractor`（`slot="background"`, `feature="post_turn"`）
4. `DreamCycle`（`slot="background"`, `feature="diary"`）
5. `TrendRadarService`（`slot="background"`, `feature="trend_radar"`）
6. `GeminiWebSearchClient`（`slot="web_search"`, `feature="web_search"`，即時讀取槽位 Profile 並記錄 `usage_metadata`）
7. `AgentOrchestrator`（`slot="agent"`, `feature="agent_orchestrator"`；背景摘要 `slot="background"`, `feature="agent_orchestrator"`）
8. 預留 `translation` 槽位（`slot="translation"`, `feature="translation"`，DB／Router／API／UI／測試完整就緒）

---

## 3. 開源 API 規範收斂

### 3.1 統一錯誤回應與能力探測

- 所有新增與收斂端點（`/api/llm/*`、`/api/capabilities`）發生錯誤時一律回傳標準信封（絕不暴露 traceback 或金鑰）：
  ```json
  { "error": { "code": "PROFILE_IN_USE", "message": "此模型設定檔正被 main_chat 使用中，無法刪除。" } }
  ```
- 既有端點維持原本 `detail` 格式以相容既有 124 支測試。
- 新增 `GET /api/capabilities`，集中回報：`api_version`、`llm_slots`、`live2d`、`tts`、`tools`（含可用狀態與依賴缺失原因）、`agent_host`（Bridge 狀態與可用工具人引擎清單）。

### 3.2 Live2D Adapter 契約收斂

- `GET /api/characters/{character_id}/emotion-profile` 頂層補上 `"schema_version": "1.0"` 與 `"renderer": "live2d"`。
- 角色卡若無 `[live2d]` 區段，仍回傳合法降級結構（`live2d.enabled: false`），前端自動切換純文字／剪影模式。
- `WS /ws/chat/{character_id}` 的 `chunk` 事件維持標準 Avatar 驅動結構（`chunk_id`、`text`、`emotion`、`effective_emotion`、`pause_after_ms`、`transition`）。

### 3.3 TTS Adapter 契約收斂（`src/nyx/tts/base.py`）

- 新增 `BaseTTSProvider(ABC)`，保留既有強型別簽名（`check_health() -> TTSHealthStatus`、`preload(character_id) -> bool`、`synthesize(request: TTSSynthesisRequest) -> TTSSynthesisResult`、`close()`），並補齊 `provider_name` 屬性（`"genie"` | `"openai_compat"` | `"disabled"`）。
- `TTSClient`（`GenieTTSProvider`）繼承 `BaseTTSProvider`；新增 `DisabledTTSProvider` 與 `OpenAICompatTTSProvider`。
- `TTSHealthStatus.to_dict()` 與 `/api/tts/status` 補齊 `provider` 欄位。

### 3.4 Tool 規範收斂（主 Agent 專用，嚴守防 OOC）

- 新增 `ToolHandlerResult(ok: bool, data: Any = None, error: str | None = None, ephemeral: bool = False, prompt_hint: str | None = None)` 於 `src/nyx/tools/models.py`（避免與 `nyx.llm.types.ToolResult` 撞名）。
- `ToolDefinition` 補齊 `required_binaries: tuple[str, ...] = ()` 與 `check_requirements() -> tuple[bool, str | None]`（以 `shutil.which()` 檢查，缺漏時自動標記停用而不影響啟動，且不出現在 `list_specs()` 中）。
- `ToolRegistry.execute()` 同時相容回傳 `ToolHandlerResult` 與傳統 `dict`/`str`；`prompt_hint` 透過 `raw_metadata["prompt_hint"]` 傳遞給 `ChatService` 作為當輪防 OOC 短提示，絕不寫入 `chat_messages`。

### 3.5 AgentHost / Herdr Bridge / 工具人 Agent 規範收斂（`src/nyx/agent/`）

1. **工具人引擎宣告契約（`WorkerEngineSpec`，`src/nyx/agent/engines.py`）**：
   統一宣告 `codex`、`pi`（與預留 `agy`）之 `id`、`display_name`、`supports_interactive`、`default_timeout_sec`、`enabled`。
2. **Bridge 抽象介面（`BaseWorkerBridge`，`src/nyx/agent/bridge_base.py`）**：
   沿用既有 `HerdrBridgeClient` 8 支方法簽名（`check_health`、`ensure_workspace`、`close_workspace`、`dispatch_pane`、`get_pane_status`、`respond_pane`、`cancel_pane`、`get_project_docs`、`close`），附加 `bridge_name` 與 `protocol_version = "1.0"`；提供 `DisabledWorkerBridge` 於未設定 `AGENT_BRIDGE_URL` 時自動降級。
3. **Herdr Bridge HTTP 協定對齊（`deploy/nas/herdr_bridge.py`）**：
   - 所有回應標頭統一附帶 `X-Bridge-Protocol-Version: 1.0`。
   - `GET /health` 同時提供 `supported_engines` 與 `engines`（偵測宿主機可用引擎）與 `protocol_version: "1.0"`。
   - 錯誤回應同時提供標準信封 `{"error": {"code": ..., "message": ...}}` 與既有相容欄位 `detail`。
4. **日常角色 ↔ AgentHost 邊界**：
   維持既有防 OOC 邊界工具（`handoff_to_agent_project` / `get_agent_projects_summary`，皆 `ephemeral=True`），`AgentOrchestrator` 所有 LLM 呼叫計入 Token 統計。

---

## 4. REST API 端點清單（`src/nyx/web/app.py`）

| 方法與路徑 | 功能說明 |
| --- | --- |
| `GET /api/capabilities` | 統一回報 API 版本、LLM Slots、Live2D、TTS、Tools 與 AgentHost/Bridge/工具人引擎狀態 |
| `GET /api/llm/keys` | 即時掃描 `.env.secrets`（含環境變數回退），回傳 API Key 變數名與末 4 碼遮罩（絕無明文） |
| `GET /api/llm/profiles` | 列出所有模型設定檔 |
| `POST /api/llm/profiles` | 新增模型設定檔 |
| `PATCH /api/llm/profiles/{id}` | 更新模型設定檔（含單價、`thinking_budget`、啟用狀態） |
| `DELETE /api/llm/profiles/{id}` | 刪除未綁定路由的模型設定檔（綁定中回傳 `409` + 標準錯誤信封） |
| `POST /api/llm/profiles/{id}/test` | 發送極簡測試請求（`max_output_tokens=5`）驗證連通性與延遲 |
| `GET /api/llm/routing` | 取得 5 個槽位的當前模型與回退模型 |
| `PUT /api/llm/routing` | 熱更新槽位綁定並立即原子 `router.reload()`（免重啟生效） |
| `GET /api/llm/usage/summary` | Query `range=today\|7d\|30d`，回傳總 Token、快取命中率、預估費用 USD、依 `feature` 與 `model_id` 分組彙總 |
| `GET /api/llm/usage/logs` | Query `limit`、`offset`、`feature`、`status`，分頁查詢呼叫明細 |

---

## 5. 前端 UI 規範（`static/index.html`）

維持零打包、純原生 DOM（防 XSS）、純黑 `#000000`／米白 `#FAF8F4` 毛玻璃雙主題。於「**調試選項與系統設定**」頁新增三個子分頁：

1. **Token 與費用監控**：區間切換（`今日` / `7 天` / `30 天`）、4 張 KPI 卡片（總 Token、Prompt Cache 命中率、預估費用 USD / TWD 參考、錯誤次數）、純 CSS `feature` 佔比橫條圖、近期呼叫明細表。
2. **模型與 API 管理**：5 槽位主／回退模型熱切換面板、模型設定檔卡片（含 `api_key_ref` 狀態燈與單價、測試連線、編輯、刪除、`+ 新增模型` 表單）。
3. **系統模組與能力狀態（唯讀）**：消費 `GET /api/capabilities`，集中顯示 Live2D、TTS Provider、已載入 Tools（含缺漏依賴）與 AgentHost / Herdr Bridge / 工具人引擎狀態。

---

## 6. 驗收測試清單（Acceptance Tests）

新增 `tests/test_llm_ops_and_routing.py` 與 `tests/test_api_convergence.py`（全離線 Mock）：

- **A. 資料庫與金鑰安全**：`data/llm_ops.db` 獨立建立（WAL + `foreign_keys=ON`）、空庫自動匯入預設 Profile、API 與錯誤回應絕無明文金鑰、即時讀取 `.env.secrets`、刪除綁定中 Profile 回傳 `409` + `PROFILE_IN_USE`。
- **B. Token 計量與原子熱切換**：非串流與串流（Mock Gemini / Mock OpenAI-compat）正確記錄 4 類 Token 與 `latency_ms`、`calculate_cost_usd` 計算正確、`UsageContext` 分類與 `usage/summary` 彙總正確、`PUT /api/llm/routing` 原子熱切換（進行中串流不中斷、舊連線安全釋放）與 404/429 回退。
- **C. API 規範收斂**：Live2D `schema_version: "1.0"` 與無 `[live2d]` 降級、TTS `BaseTTSProvider` / `disabled` / `/api/tts/status.provider`、Tool `required_binaries` 自動停用與 `prompt_hint` 不寫入 `chat_messages`、AgentHost `DisabledWorkerBridge` / `BaseWorkerBridge` / `HerdrBridge` `X-Bridge-Protocol-Version` 與 `engines`、`GET /api/capabilities`。
- **D. 完整回歸**：`uv run --no-sync pytest -v`，既有 124 支＋本次新增測試 **100% PASS**。
