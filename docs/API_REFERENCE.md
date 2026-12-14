# Nyx API 規範文件（API Reference）

> **API 版本**：`1.0`  
> **實作來源**：`src/nyx/web/app.py`、`src/nyx/live2d/`、`src/nyx/tts/`、`src/nyx/llm/`、`src/nyx/agent/`  
> **安全前提**：本系統無內建登入認證，**嚴禁暴露於公網**，僅限本機（`127.0.0.1`）或私人 VPN（如 Tailscale / WireGuard）內網存取；所有 REST / WS 回應嚴禁輸出任何明文 API Key。

---

## 統一錯誤信封（Error Envelope）

所有新收斂之維運、LLM、Live2D 與執行期開關端點於錯誤時統一回傳標準 JSON 信封（絕不洩漏 traceback 或金鑰）：

```json
{
  "error": {
    "code": "PROFILE_IN_USE",
    "message": "人類可讀的錯誤說明"
  }
}
```

常見錯誤代碼：`INVALID_PAYLOAD`（400）、`INVALID_MODEL_ID`（400）、`CHARACTER_NOT_FOUND`（404）、`MODEL_NOT_FOUND`（404）、`PROFILE_NOT_FOUND`（404）、`PROFILE_ALREADY_EXISTS`（409）、`PROFILE_IN_USE`（409）、`TTS_CONTAINER_TRANSITIONING`（409）、`LLM_ROUTER_UNAVAILABLE`（503）、`LIVE2D_STORE_UNAVAILABLE`（503）、`TTS_LIFECYCLE_DISABLED`（503）、`OPS_BRIDGE_UNAVAILABLE`（503）、`TTS_CONTAINER_TIMEOUT`（504）。

---

## 一、系統能力探測與執行期開關

### `GET /api/capabilities`
集中回報 API 版本、LLM 5 大槽位綁定、Live2D、TTS、Tools、AgentHost / Bridge 與執行期開關狀態。

**Response `200 OK`**：
```json
{
  "api_version": "1.0",
  "llm_slots": {
    "main_chat": { "profile_id": "default-main", "fallback_profile_id": null, "provider_type": "gemini", "model_id": "gemini-3.8-flash", "enabled": true }
  },
  "live2d": {
    "schema_version": "1.0",
    "renderer": "live2d",
    "enabled": true,
    "sdk_present": true,
    "discovered_models_count": 1,
    "characters": [{ "character_id": "kuro", "enabled": true, "model_id": "v0_4" }]
  },
  "tts": {
    "provider": "gpt_sovits",
    "fallback_provider": "bibibobo",
    "fallback_active": false,
    "enabled": true,
    "available": true,
    "night_mode_unloaded": false,
    "lifecycle_managed": true,
    "container_state": "running",
    "auto_sleep_sec": 1800,
    "detail": null
  },
  "ops_bridge": {
    "enabled": true,
    "available": true,
    "protocol_version": "1.0",
    "capabilities": {
      "docker": ["genie_tts"],
      "wol": []
    },
    "detail": null
  },
  "tools": [
    { "name": "queue_youtube_video", "available": true, "missing_reason": null }
  ],
  "agent_host": {
    "enabled": true,
    "bridge": "ops_bridge",
    "protocol_version": "1.0",
    "available": true,
    "dual_engine_enabled": true,
    "active_engines": ["pi", "agy"],
    "engine_specs": [],
    "detail": null
  },
  "runtime": {
    "trend_radar_enabled": true,
    "standby_mode_enabled": false,
    "standby_started_at": null
  }
}
```

### `GET /api/runtime/settings`
取得目前執行期動態開關快照（`data/llm_ops.db` `runtime_settings` 表）。

### `PATCH /api/runtime/settings`
免重啟即時切換執行期開關；解除 `standby_mode_enabled` 時自動將所有 `active` 核心記憶的 `last_mentioned_at` 往後平移相同時間差。

**Request JSON**（至少擇一）：
```json
{
  "trend_radar_enabled": false,
  "standby_mode_enabled": true
}
```

---

## 二、對話、角色與記憶介面

### `WS /ws/chat/{character_id}`
單角色串流對話 WebSocket 端點。

**Client → Server**：
- 保活：`{ "type": "ping" }` → 回應 `{ "type": "pong" }`
- 打斷（Barge-in）：`{ "type": "cancel" }` → 取消未完成 TTS 佇列並回應 `{ "type": "cancelled", "turn_id": "..." }`
- 發送訊息：
  ```json
  {
    "text": "你好，幫我查一下台北天氣",
    "incognito": false,
    "force_new_session": false,
    "tts": true,
    "images": [
      { "mime_type": "image/jpeg", "filename": "photo.jpg", "data_base64": "..." }
    ]
  }
  ```

**Server → Client 事件流**：
| `type` | 關鍵欄位 | 說明 |
| :--- | :--- | :--- |
| `ttft` | `turn_id`, `ttft_ms` | LLM 首字到達延遲 |
| `tool_status` | `turn_id`, `status` (`start`/`end`), `tool_name`, `call_id`, `risk_level`, `duration_ms`, `summary` | 工具執行進度 |
| `agent_handoff` | `turn_id`, `project_id`, `title`, `cwd`, `summary` | 日常角色建項交接至 AgentHost 的跳轉卡片事件 |
| `job_update` | `job_id`, `character_id`, `status`, `progress`, `title`, `message` | YouTube 影片背景下載／字幕翻譯任務進度推播 |
| `chunk` | `turn_id`, `chunk_id`, `text`, `raw_text`, `emotion`, `effective_emotion`, `tts_slot`, `tts_expected`, `pause_after_ms`, `transition` | 面向 TTS 與 Live2D 的串流分句（`emotion: null` 表示延續前句情緒） |
| `audio_ready` | `turn_id`, `chunk_id`, `audio_url`, `duration_ms`, `emotion`, `effective_emotion`, `resolved_slot`, `pause_after_ms`, `transition`, `synthesis_ms`, `rtf` | 單句語音合成完成，可透過 `audio_url` 抓取快取音檔 |
| `tts_fallback` | `turn_id`, `chunk_id`, `text`, `emotion`, `reason`, `detail` | 單句語音降級純文字通知 |
| `done` | `turn_id`, `chunks_count`, `tts_expected`, `session_id`, `incognito`, `incognito_routed`, `ttft_ms`, `first_chunk_ms`, `total_ms`, `tool_calls_count` | 本輪回覆完成 |
| `error` | `message` | 請求或串流錯誤 |

### 角色與聊天視窗端點
- `GET /api/characters`：回傳所有已載入角色清單（`character_id`, `name`, `tagline`, `has_live2d`, `has_voice`, `allowed_emotions`）。
- `GET /api/sessions/{character_id}`：列出該角色非空白的過往聊天視窗清單（自動過濾空 Session）。
- `GET /api/sessions/{character_id}/{session_id}/messages`：唯讀讀取指定過往視窗之完整非 ephemeral 對話紀錄與附件清單。
- `POST /api/sessions/new`：相容端點，強制開啟新短期視窗（請求 `{ "character_id": "kuro" }`）。
- `GET /api/incognito/{character_id}`：檢視該角色純記憶體 30 分鐘 TTL 無痕視窗訊息與剩餘秒數。
- `POST /api/incognito/{character_id}/clear`：立即清空該角色無痕視窗。
- `GET /api/media/{character_id}/{filename}`：防穿越唯讀取得已歸檔的多模態圖片檔案。

### 記憶調試與管理端點
- `GET /api/debug/memory/{character_id}`：檢視短期視窗、`core_memory`（含生命週期狀態）、`self_notes`、`diaries` 與每日護欄。
- `POST /api/debug/memory/{character_id}`：手動新增核心記憶（`{ "content": "...", "keywords": "a,b" }`）。
- `PATCH /api/debug/memory/{character_id}/{memory_id}`：編輯單筆核心記憶。
- `DELETE /api/debug/memory/{character_id}/{memory_id}`：軟刪除（標記 `status='retired'`）。
- `POST /api/debug/memory/{character_id}/{memory_id}/restore`：將 `retired` / `superseded` / `archived` 記憶復原為 `active`。
- `GET /api/debug/memory/{character_id}/export`：匯出單角色完整記憶與近期日記為 Markdown。
- `POST /api/debug/extract/{character_id}` / `POST /api/debug/dream/{character_id}`：手動觸發核心記憶萃取／日記生成。
- `GET /api/debug/search/{character_id}?q=...`：測試 Retrieval Gate 與 FTS5 雙軌檢索。

---

## 三、全站 LLM 管理與 Token 計量（`data/llm_ops.db`）

所有端點嚴禁接受或回傳明文 API Key，僅使用 `.env.secrets` 環境變數名稱（`api_key_ref`）。

- `GET /api/llm/keys`：即時掃描 `.env.secrets`（含環境變數回退），回傳可用金鑰變數名與末 4 碼遮罩。
- `GET /api/llm/pricing-catalog`：回傳內建模型參考定價表（含 Flex 半價支援標記）。
- `POST /api/llm/discover-models`：探測遠端可用模型（請求 `{ "provider": "gemini"|"openai_compat", "api_key_env": "...", "base_url": "..." }`）。
- `GET /api/llm/profiles`：列出所有模型設定檔。
- `POST /api/llm/profiles`（`201 Created`）：新增設定檔並原子熱重載；重複 ID 回傳 `409 PROFILE_ALREADY_EXISTS`。
- `PATCH /api/llm/profiles/{profile_id}`：部分更新設定檔（含單價、思考設定、`service_tier`）並原子熱重載。
- `DELETE /api/llm/profiles/{profile_id}`：刪除未綁定槽位的設定檔（綁定中回傳 `409 PROFILE_IN_USE`）。
- `POST /api/llm/profiles/{profile_id}/test`：發送極簡測試驗證連通性與延遲。
- `GET /api/llm/routing`：取得 5 大槽位（`main_chat` / `background` / `web_search` / `agent` / `translation`）路由綁定。
- `PUT /api/llm/routing`：熱更新單一或批次槽位路由（`{ "slot": "main_chat", "profile_id": "...", "fallback_profile_id": null, "thinking_level": "off" }` 或 `{ "routes": { ... } }`）。
- `GET /api/llm/usage/summary?range=today|7d|30d`：回傳 4 類 Token（prompt / cached / completion / thinking）、快取命中率與預估費用彙總。
- `GET /api/llm/usage/logs?limit=50&offset=0&feature=...&status=...`：分頁查詢呼叫明細。

---

## 四、Live2D 通用模型與綁定介面

- `GET /api/characters/{character_id}/emotion-profile`：下發合併 `live2d_bindings` 與實際模型資產的完整 SSOT 配方（含 `schema_version`、`renderer`、`model_id`、`model_url`、`live2d_enabled`、`sdk_present`、`framing`、`lip_sync_params`、`eye_blink_params`、`recipes`、`motion_group_map`）。目標模型不存在時回傳 `model_url: null` 與 `live2d_enabled: false`。
- `GET /api/live2d/models`：即時掃描 `static/live2d/models/`，回傳 `sdk_present`、`discovered_models_count` 與各模型的 `model_id`、`model_url`、`expressions`、`motions`（群組名 → 數量）、`lip_sync_params`、`eye_blink_params`。
- `GET /api/live2d/bindings/{character_id}`：取得指定角色目前的綁定與構圖設定。
- `PUT /api/live2d/bindings/{character_id}`：熱更新並持久化模型、表情／動作群組映射（`group:index`）與相對比例構圖（`scale: 0.5~2.5`, `offset_x/offset_y: -0.5~0.5`），回傳 `{ "binding": {...}, "emotion_profile": {...} }`。
- `DELETE /api/live2d/bindings/{character_id}`：刪除自訂綁定，重設回角色卡預設設定。

---

## 五、TTS 語音合成與容器生命週期介面

支援主供應商 `bibibobo`（內建零依賴低消耗）／`gpt_sovits`（對齊官方 RVC-Boss/GPT-SoVITS `api_v2.py`）／`genie`／`openai_compat`／`disabled`，以及 `TTS_FALLBACK_PROVIDER=bibibobo|openai_compat|disabled` 自動無縫備援。搭配 Host Ops Bridge（`OPS_BRIDGE_URL` + `TTS_LIFECYCLE_MODE=ops_bridge`）可對白名單 TTS 容器進行按需喚醒與閒置自動休眠。

- `GET /api/tts/status?force=false`：回傳即時在線狀態、主備援狀態、容器生命週期狀態與短效音訊快取用量：
  ```json
  {
    "provider": "genie",
    "fallback_provider": "bibibobo",
    "fallback_active": false,
    "enabled": true,
    "online": true,
    "night_mode_unloaded": false,
    "loaded_character_id": "kuro",
    "lifecycle_managed": true,
    "container_state": "running",
    "last_active_at": "2026-12-08T15:30:00+00:00",
    "auto_sleep_sec": 1800,
    "startup_error": null,
    "cache_items": 2,
    "cache_bytes": 96400
  }
  ```
- `POST /api/tts/power?wait=false&timeout=30`：透過 Host Ops Bridge 控制 TTS 容器開機／休眠／重啟。
  - **Request JSON**：`{ "action": "start" | "stop" | "restart" }`
  - **Response**：`wait=false`（預設）非同步回傳 `202 Accepted`（含 `action`、`container_state`、`lifecycle` 與 `tts` 快照）；`wait=true` 等待就緒後回傳 `200 OK`。
  - **錯誤代碼**：`400 INVALID_PAYLOAD`、`409 TTS_CONTAINER_TRANSITIONING`、`503 TTS_LIFECYCLE_DISABLED`、`503 OPS_BRIDGE_UNAVAILABLE`、`504 TTS_CONTAINER_TIMEOUT`。
- `POST /api/tts/preload/{character_id}`：切換角色時靜默預熱 TTS 權重；若啟用生命週期管理且容器為 `stopped`，將於背景非同步觸發喚醒並回傳 `status: "starting"`（失敗或離線絕不報 500）。
- `GET /api/tts/audio/{audio_id}`：抓取短效記憶體快取音訊（預設 TTL 60 秒，附 `X-Audio-Duration-Ms` 標頭）。
- **冷啟動降級**：`WS /ws/chat/{character_id}` 收到 `tts: true` 且容器處於 `stopped`/`starting` 時不阻塞 LLM 串流，背景非同步喚醒容器；啟動期間優先走 `TTS_FALLBACK_PROVIDER`，若無備援則發出 `tts_fallback` 且 `reason: "container_starting"`。

---

## 六、AgentHost 與雙引擎調度介面（`data/agent.db`）

- `GET /api/agent/status`：查詢 AgentHost、Host Ops Bridge 健康狀態、雙引擎啟用狀態、支援引擎（`pi` / `agy`）與白名單 `cwd` 清單。
- `GET /api/agent/projects`：列出所有項目（可依狀態分組：待審批／進行中／已完成）。
- `POST /api/agent/projects`：建立新項目（`{ "title": "...", "cwd": "/path/to/repo", "initial_message": "..." }`）。
- `GET /api/agent/projects/{project_id}`：取得項目詳情、歷史訊息與派工任務清單。
- `PATCH /api/agent/projects/{project_id}`：更新標題或封存／解封項目（`open` / `archived`）。
- `DELETE /api/agent/projects/{project_id}`：永久刪除指定項目，中止進行中任務並透過外鍵級聯清除其對話訊息與派工紀錄。
- `POST /api/agent/jobs/{job_id}/decision`：提交網頁端高風險審批決策（`{ "decision": "approved"|"rejected"|"manual_input", "note": "..." }`）。
- `POST /api/agent/jobs/{job_id}/cancel`：中止執行中或等待中的派工任務。
- `GET /api/agent/notes` / `POST /api/agent/notes` / `PATCH /api/agent/notes/{note_id}` / `DELETE /api/agent/notes/{note_id}`：管理跨項目技術備忘（`agent_notes`）。
- `WS /ws/agent/{project_id}`：Agent 項目聊天室即時串流端點：
  - **Client → Server**：`{ "type": "message", "content": "...", "preferred_engine": "pi"|"agy", "dispatch_mode": "direct"|"orchestrated" }`、`{ "type": "cancel" }`、`{ "type": "ping" }`。
  - **Server → Client**：`chunk`、`job_update`、`approval_request`（含高風險原因與指令預覽）、`done`、`cancelled`、`error`。

---

## 七、Ops 維運控制端點（純控制面 WOL，不入腦、不入庫）

> **設計邊界**：以下端點為純硬體電源控制面操作，**嚴禁註冊為任何 LLM Tool**（絕不出現在 `/api/capabilities` 的 `tools` 清單或 System Prompt），亦**絕不寫入**任何角色對話視窗、長期記憶（`nyx.db`）、`data/agent.db` 或 `data/llm_ops.db`。所有回應與日誌嚴禁輸出真實 MAC 位址、區網 IP、廣播網段或探測 Port，對外僅暴露邏輯別名 `device_id` 與顯示名稱 `display_name`。

- `GET /api/ops/wol/devices`：取得宿主機 Ops Bridge 白名單內網喚醒裝置清單。
  - 若尚未設定 `OPS_BRIDGE_URL`、Bridge 離線或未啟用 `wol` 模組，優雅回傳 `200 OK` 與 `{ "enabled": false, "available": false, "devices": [] }`（不報 500）。
  - 啟用時回傳：
    ```json
    {
      "enabled": true,
      "available": true,
      "devices": [
        {
          "device_id": "desktop",
          "display_name": "Main PC",
          "probe_configured": true,
          "cooldown_sec": 10
        }
      ]
    }
    ```
- `GET /api/ops/wol/{device_id}/status?force=false`：查詢指定裝置的 TCP 在線狀態與喚醒冷卻剩餘秒數（預設 3 秒記憶體快取，`force=true` 強制即時探測）。
  - **Response `200 OK`**：`{ "device_id": "desktop", "display_name": "Main PC", "state": "online"|"offline"|"unknown", "checked_at": "...", "last_wake_at": null, "cooldown_remaining_sec": 0 }`
- `POST /api/ops/wol/{device_id}/wake`：透過宿主機 Ops Bridge 發送標準 102-byte UDP Magic Packet 喚醒目標裝置。
  - **Response `202 Accepted`**：`{ "device_id": "desktop", "accepted": true, "sent_at": "...", "cooldown_sec": 10 }`
- **統一錯誤代碼**：`503 OPS_BRIDGE_DISABLED`、`503 OPS_BRIDGE_UNAVAILABLE`、`503 WOL_DISABLED`、`404 DEVICE_NOT_FOUND`、`429 WOL_COOLDOWN_ACTIVE`（附 `error.cooldown_remaining_sec` 與 `Retry-After` 標頭）、`502 WOL_SEND_FAILED`。
- **宿主機安全設定方式**：於 Debian NAS 本機／SSH 執行 `python3 deploy/nas/ops_bridge.py --add-wol` 即可透過互動精靈偵測實體網卡並自動算出 `broadcast_ip`、驗證 MAC、測試探測 Port 並以 `chmod 600` 寫入受 `.gitignore` 保護的本機 `deploy/nas/ops_bridge.config.json`。

### Host Ops Bridge 宿主機雙引擎代跑端點（`POST /v1/agent/exec`）

> 供 Docker 容器內的 `OpsPiRunner` / `AgyCliRunner` 於設定 `OPS_BRIDGE_URL` 時，透過受白名單限制的結構化介面於 Debian NAS 宿主機代跑 `ops-pi`（`/home/nasadmin/.npm-global/bin/pi`）與 `agy`（`/home/nasadmin/.local/bin/agy`）。

- **Request Body**：`{ "engine": "pi"|"agy", "prompt": "...", "cwd": "/srv/docker/compose/nyx", "timeout_sec": 300, "pi_mode": "rpc"|"json", "agy_profile": "readonly_diag"|"proposal_diff" }`
- **白名單與參數護欄**：
  - `cwd` 強制經 `Path.resolve()` 驗證須位於宿主機白名單（`agent_exec.allowed_cwds`，未設時沿用 `allowed_compose_roots`）內且為現存目錄。
  - `ops-pi` 強制掛載宿主機唯讀攔截擴充（`ops_pi_readonly_extension.mjs`），不允許呼叫端指定任意命令列或覆寫執行檔路徑。
  - `agy` 對齊 NAS 實機支援參數（無 `--profile`）：`readonly_diag` 對應 `--mode plan --sandbox`、`proposal_diff` 對應 `--mode plan`（`browser_agent` 預留 Phase 4，禁止透過 `/v1/agent/exec` 執行）。
- **Response `200 OK`**：`{ "ok": true, "engine": "pi"|"agy", "cwd": "...", "exit_code": 0, "stdout": "...", "stderr": "...", "mode": "..." }`（`stdout`/`stderr` 皆經宿主機機密脫敏）。
