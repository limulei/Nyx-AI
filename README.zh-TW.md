# Nyx

[English](README.md) | **繁體中文**

[![CI](https://github.com/limulei/Nyx-AI/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.13+](https://img.shields.io/badge/Python-3.13%2B-3776AB.svg)](https://www.python.org/)

**Nyx** 是一套專為低功耗輕量硬體（例如 Intel i3-8100 NAS、樹莓派或迷你主機）設計的個人多角色、多模態 AI 伴侶與本機開發 Agent 調度系統。

核心嚴格採用 **Python 3.13 + FastAPI + SQLite（WAL + FTS5）** 極簡架構，**零向量資料庫、零 Redis / Celery、零重型常駐依賴**，可在極低記憶體預算下 24/7 穩定運行（核心 Docker 容器僅需約 512 MB～2 GB，含選配 TTS 與資料蒐集側車的錯峰總預算控制在 6 GB 內）。

> [!CAUTION]
> **安全警告 — 僅限本機或私人內網使用**
> - 本專案**無內建登入認證機制**，且包含可選的本機 **AgentHost / Host Ops Bridge** 宿主機控制能力。
> - **嚴禁直接暴露於公網！**請僅綁定本機（`127.0.0.1`）或透過私人 VPN（如 Tailscale / WireGuard）內網存取。
> - **雙設定檔金鑰隔離**：一般非機密設定放 `.env`，所有 API Key 與 `OPS_BRIDGE_TOKEN` **僅可存放於 `.env.secrets`**（已由 `.gitignore` 嚴格排除，絕不可提交至 Git）。

---

## 核心特色與架構亮點

- **極致輕量與零重型依賴**：純 Python 3.13 + FastAPI + SQLite（`WAL` + `FTS5 trigram` + 2 字中文雙軌檢索），不需向量庫、不需前端打包工具。
- **防 OOC 雙腦＋三層隔離架構**：
  - **日常伴侶記憶（`data/nyx.db`）**：嚴格依 `character_id` 隔離。內建 60 分鐘自動切分短期視窗、8 輪滑動視窗、16 輪背景滾動摘要、Post-Turn 核心記憶生命週期（`Supersede` 演變鏈、`Retire` 軟失效、純 SQL 零成本衰減與 FTS5 召回強化復活），以及 `DreamCycle` 每日日記與 L4 `self_notes`。
  - **純記憶體無痕視窗（`IncognitoSessionStore`）**：30 分鐘 TTL 純記憶體隔離，日常聊天誤問 NAS／系統工具時自動兜底轉存無痕，絕不污染伴侶記憶。
  - **獨立外部詞典庫（`TrendRadar` 與 `knowledge_notes`）**：只記不入腦，絕不注入頂部 System Prompt 前綴（完整保留 Prompt Caching）。
- **獨立 AgentHost 雙引擎調度與極簡技能工廠（`data/agent.db`）**：
  - 完全剝離角色人設的技術協調層，透過純標準庫宿主機 `Host Ops Bridge`（`deploy/nas/ops_bridge.py`）串接 **雙引擎（`ops-pi` 系統／Docker 維運兜底 ＋ `AGY CLI` 重型開發與技能工廠）**、三層宣告式路由（`routing_policy.yaml`），以及完整項目生命週期管理（建立、封存／重啟與級聯永久刪除對話）。
  - 採「方案 C」極簡技能工廠：宿主機 `AGY CLI` 透過 `--add-dir` 僅能寫入 `staging/` → 前端 AST 靜態掃描與人工核准轉正至 `published/` → 單一常駐唯讀 FastMCP 容器（`nyx-skill-mcp-runner`）熱插拔執行，零 `sandbox_llm_proxy` 與零開發沙盒額外開銷。
  - 宿主機 Docker 容器總覽（`GET /v1/docker/containers`，嚴禁輸出 `Config.Env`）、DIUN 映像 L2 更新審核、純控制面內網 WOL 喚醒與 ZFS／Sanoid／`smartd` 健康快取（`GET /v1/host/health`，絕不呼叫 `smartctl`）已統一收斂進 `nyx-ops-bridge.service`，不需額外 `nyx-docker-proxy` 容器或 `nyx-host-health.timer`。
- **全站 Token 計量、Exa 搜尋與 LLM API 原子熱切換（`data/llm_ops.db`）**：
  - 精準追蹤 5 大功能槽位（`main_chat` / `background` / `web_search` / `agent` / `translation`）的 4 類 Token（prompt / cached / completion / thinking）、預估費用與 Exa UTC 月度搜尋額度，結果不足或超額時自動回退 Gemini Grounding。
  - 支援 Web UI 免重啟熱切換模型、`thinking_level`、`service_tier`（`standard` / `flex`）、AGY CLI `--model` / `--effort`、`.env.secrets` 金鑰引用，以及 404/429 自動回退。
- **長期掛機防空燒模式（Standby Mode）**：
  - 透過 `runtime_settings` 一鍵凍結 `DreamCycle` 日記與 `core_memory` 衰減（背景 0 LLM 呼叫）；解除掛機時自動將活躍核心記憶時間軸往後平移相同時間差，防止誤判遺忘。
- **零打包現代毛玻璃雙主題 UI 與持久化 TTS 預設**：
  - 單檔 `static/index.html` 支援純黑（OLED）／米白雙主題與低飽和度克制配色、4 大分類 10 子分類結構化設定介面、多模態圖片上傳與自動壓縮、通用 Live2D Cubism 3/4 模型與動作熱切換舞台，以及 Web Audio 無縫排程＋Barge-in 語音打斷。
  - 預設主 TTS 為 `genie`、備援為零依賴低消耗的 `bibibobo`，介面切換設定會持久化至 `runtime_settings`，容器重啟不重置。

---

## 系統架構總覽（極簡收斂版）

```mermaid
flowchart LR
  User["Web UI / 私人內網 (Tailscale / LAN)"] --> Nyx["nyx 主容器 (FastAPI + SQLite WAL/FTS5, ≤2GB)"]
  subgraph Docker["Docker 隔離容器層"]
    Nyx -->|"sandbox_internal (JSON-RPC Streamable HTTP)"| MCP["nyx-skill-mcp-runner (唯讀 published:ro, ≤256MB)"]
    MCP -->|"mcp_egress (通用外網)"| Web["外部公開網站 / API"]
  end
  subgraph Host["Debian 宿主機控制面"]
    Nyx -->|"Bearer Token (172.17.0.1:18766)"| Ops["nyx-ops-bridge.service (純 Python stdlib)"]
    Ops -->|"GET /v1/docker/containers & 啟停/日誌/L2 更新"| DockerCLI["Docker CLI / Compose"]
    Ops -->|"GET /v1/host/health (10m 快取, 零 smartctl)"| HostHealth["ZFS / Sanoid / systemd / smartd journal"]
    Ops -->|"POST /v1/agent/exec (唯讀 Extension)"| OpsPi["ops-pi (系統/Docker 維運兜底)"]
    Ops -->|"POST /v1/agent/exec (--add-dir staging/)"| Agy["AGY CLI (重型開發 / 技能工廠)"]
    Agy -->|"僅寫入 staging/"| Staging["sandbox_skills/staging/"]
    Staging -->|"AST 掃描 + 人工核准轉正"| Published["sandbox_skills/published/ (:ro)"]
    Published -.-> MCP
  end
```

---

## 介面截圖預覽

| 雙主題對話與 Live2D 舞台 | AgentHost 項目聊天室 | 全站 Token 監控與模型熱切換面板 |
| :---: | :---: | :---: |
| ![雙主題對話與 Live2D 舞台](docs/screenshots/chat-live2d.png) | ![AgentHost 項目聊天室](docs/screenshots/agent-host.png) | ![全站 Token 監控與模型熱切換面板](docs/screenshots/llm-ops.png) |

---

## 選配模組矩陣表

| 模組 | 層級 | 需求條件 | 未設定時的優雅降級行為 |
| :--- | :--- | :--- | :--- |
| 多角色文字對話與圖片理解 | **開箱即用** | 任一 Gemini 或 OpenAI 相容 API Key | 核心必填 |
| TOML 角色卡與多層 SQLite 記憶＋FTS5 檢索 | **開箱即用** | 內建（`SQLite WAL + FTS5`） | 開箱即用 |
| 純記憶體無痕視窗與長期掛機防空燒模式 | **開箱即用** | 內建 | 開箱即用 |
| 全站 Token 監控與 LLM API 原子熱切換 | **開箱即用** | 內建（`data/llm_ops.db`） | 開箱即用 |
| **AgentHost + Host Ops Bridge（雙引擎、WOL、DIUN 與極簡技能工廠）** | 選配 | `OPS_BRIDGE_URL`、`OPS_BRIDGE_TOKEN`、`nyx-ops-bridge.service` 與可選 `nyx-skill-mcp-runner` | 自動優雅降級，不影響主對話與日常工具 |
| **Live2D 互動舞台** | 選配 | `static/live2d/models/<id>/` Cubism 3/4 模型與 `live2dcubismcore.min.js` | 靜默退回剪影佔位或可關閉舞台 |
| **TTS 語音合成** | 選配 | 預設 `genie`＋`bibibobo` 低消耗備援（亦支援 `gpt_sovits` 官方 `api_v2.py`／`openai_compat`，UI 熱切換持久化） | 離線或夜間 503 卸載時自動切換內建 `bibibobo` 或降級純文字 |
| **YouTube 零轉碼下載與 AI 字幕翻譯** | 選配 | `yt-dlp`、`ffmpeg` 與 `GROQ_API_KEY` | 缺少二進位依賴時於 `/api/capabilities` 自動標記停用 |
| **NAS 唯讀監控 & TrendRadar 迷因雷達** | 選配 | `nyx-ops-bridge.service`（`/v1/docker/containers`＋`/v1/host/health`，絕不喚醒休眠硬碟） | 唯讀降級；迷因雷達可隨時透過執行期開關關閉 |

---

## 快速開始

### 1. 安裝依賴

```bash
# 需求：Python >= 3.13 與 uv（https://docs.astral.sh/uv/）
uv sync
```

### 2. 建立雙設定檔（一般設定與機密金鑰分離）

```bash
cp .env.example .env
cp .env.secrets.example .env.secrets
chmod 600 .env.secrets
```

請於 `.env.secrets` 填入至少一把 LLM API Key（`GEMINI_API_KEY` 或 `OPENAI_API_KEY`）。

### 3. 本機啟動或 Docker Compose 部署

```bash
# 本機開發啟動（僅監聽本機）
uv run uvicorn nyx.web.app:app --host 127.0.0.1 --port 8000

# 或透過 Docker Compose 啟動
docker compose up -d --build
```

執行離線自動化測試：

```bash
uv run pytest -v
```

---

## 使用本地 AI Agent 一鍵部署（Deploy with AI Agent）

直接複製以下提示詞貼給你的本地開發 Agent（如 Claude Code、Codex、Cursor、Antigravity），即可自動引導完成部署與驗收：

```text
請協助我在目前工作區部署並驗證 Nyx 專案，請嚴格依照以下步驟執行：

1. 環境檢查：
   - 檢查目前作業系統、Docker / Docker Compose、Python（需 >= 3.13）、`uv`，以及選配工具 `yt-dlp` 與 `ffmpeg` 的可用性。
   - 回報檢查結果與缺少項目。

2. 雙設定檔初始化（嚴守機密安全）：
   - 若尚未建立，請複製 `.env.example` → `.env` 與 `.env.secrets.example` → `.env.secrets`。
   - 引導我在 `.env.secrets` 填入至少一把 LLM API Key（`GEMINI_API_KEY` 或 `OPENAI_API_KEY`）。
   - 嚴禁將任何 API Key 或 Token 寫入 `.env`，嚴禁印出真實金鑰至終端機或日誌，亦不可提交至 Git。

3. 逐項詢問選配模組（確認我需要才啟用）：
   - AgentHost + Host Ops Bridge（`OPS_BRIDGE_URL`、`AGENT_ALLOWED_CWDS`、`OPS_BRIDGE_TOKEN`，參考 `deploy/nas/ops_bridge.config.example.json` 與 `docs/AGENT_HOST_SPEC.md`）。
   - Live2D 互動舞台（`static/live2d/models/<model_id>/` 與官方 `live2dcubismcore.min.js`，參考 `docs/LIVE2D_INTEGRATION.md`）。
   - TTS 語音合成（預設 `TTS_PROVIDER=genie` 與 `TTS_FALLBACK_PROVIDER=bibibobo`，亦支援 `gpt_sovits`／`openai_compat`，參考 `docs/TTS_INTEGRATION.md`）。
   - YouTube 影片下載與 AI 字幕翻譯（需於 `.env.secrets` 設定 `GROQ_API_KEY`）。
   - 未選用的模組請維持預設關閉與安全降級。

4. 測試驗證與啟動：
   - 執行 `uv run pytest -v` 確認全套離線測試 100% 通過。
   - 使用 Docker Compose（`docker compose up -d --build`）或 `uv run uvicorn nyx.web.app:app --host 127.0.0.1 --port 8000` 啟動服務（嚴禁暴露公網，僅限本機或私人 VPN 內網）。
   - 呼叫 `GET http://127.0.0.1:8000/api/capabilities` 並彙整回報各模組的啟用／降級狀態。
```

---

## 技術文件索引

- [API 規範文件（API Reference）](docs/API_REFERENCE.md) — 完整 REST / WebSocket 端點契約與錯誤信封
- [Live2D 串接與熱切換指南](docs/LIVE2D_INTEGRATION.md) — Cubism Core SDK 取得、通用模型熱切換與動作配對
- [TTS 語音合成串接指南](docs/TTS_INTEGRATION.md) — Genie-TTS、內建 `bibibobo` 低消耗備援、官方 `RVC-Boss/GPT-SoVITS`（`api_v2.py`）與 `openai_compat`
- [AgentHost 架構規格書](docs/AGENT_HOST_SPEC.md) — 權威控制面、雙引擎路由（`ops-pi`＋`AGY CLI`）、審批機制與 Host Ops Bridge
- [LLM 維運與 API 收斂規格書](docs/LLM_OPS_AND_API_CONVERGENCE_SPEC.md) — 全站 Token 計量、原子熱切換與能力探測
- [統一情緒與語音架構規格書](docs/UNIFIED_EMOTION_API.md) — 雙層情緒 SSOT 與 VAD 轉折規範

---

## 特別感謝

- **架構學習自**：[Code-Amadeus/Amadeus](https://github.com/Code-Amadeus/Amadeus)
- **低開銷 TTS 串流範本**：[High-Logic/Genie-TTS](https://github.com/High-Logic/Genie-TTS)
- **零依賴低消耗備援語音引擎（`bibibobo`）**：[hakihakii/bibibobo](https://github.com/hakihakii/bibibobo)（MIT License）
- **Live2D 編輯**：[getzipzi/zipzi-2d](https://github.com/getzipzi/zipzi-2d)

> 本專案皆由 **Gemini** 生成，哈極米極其極其好用！

---

## 授權條款

本專案採 [MIT License](LICENSE) 釋出。內建之 `bibibobo` 語音合成引擎（`src/nyx/tts/bibibobo.py` 與 `static/kuro_voice_designer.html`）改寫自 [hakihakii/bibibobo](https://github.com/hakihakii/bibibobo)（MIT License），並已依 MIT 協議於原始碼檔頭完整保留其版權與授權聲明。請注意：第三方 Live2D Cubism SDK Core（`live2dcubismcore.min.js`）不包含於開源再散佈範圍內，使用時請遵守 Live2D Inc. 之專有授權條款。
