# Nyx AgentHost 與 Herdr 混合調度架構規格書（Milestone A3）

> [!NOTE]
> **架構演進備註（2026-12-14）**：本文件記錄 Milestone A3 初期的 Herdr 混合調度設計脈絡，現已作為歷史設計參考保留。Nyx v2 已徹底移除 Herdr、Herdr Bridge、`AGENT_BRIDGE_*` 與 `agent_projects.herdr_workspace_id` / `active_panes_json` 遺留欄位，現行架構已全面收斂為 **Host Ops Bridge（`deploy/nas/ops_bridge.py`）＋ 雙引擎（`ops-pi` + `AGY CLI`）**。最新現行 API 契約請參閱 `docs/API_REFERENCE.md`。

> **文件狀態**：歷史規格存檔（v1.0，已被 v2 雙引擎與 Host Ops Bridge 取代）  
> **最後更新**：2026-12-04  
> **適用專案**：`Nyx`（主後端、Web UI、獨立 `agent.db`）、Debian 13 NAS 宿主機（`Herdr Bridge`、`Herdr`、`Codex CLI`、`Pi Agent`、`agy CLI`）  
> **部署目標**：Debian 13 NAS（i3-8100 / 16GB RAM，本專案 Docker 總預算 6GB：`nyx` 2GB、TTS 與資料蒐集側車錯峰共用 2GB、未來擴充 2GB；宿主機 `Herdr` 與 `Herdr Bridge` 為極輕量原生常駐程序，不佔 Docker 預算）

---

## 一、架構總覽與十大定案決策

本規格書定義 Nyx **Milestone A3（`AgentHost`＋持久項目控制面＋雙層精準審批）** 的完整設計邊界，供 Windows 本機開發端與 Debian NAS 執行端 Agent 作為單一交接真相來源（SSOT）。

### 1.1 已鎖定的十大架構決策

| # | 決策維度 | 定案方案 | 設計理由 |
| :--- | :--- | :--- | :--- |
| 1 | **核心分層架構** | **分層混合**：`AgentHost` 管項目聊天室、SQLite 狀態機與審批；**Herdr** 當底層「執行座艙」 | 兼顧 Nyx 手機／電腦網頁集中掌控，與隨時 SSH 連進 `herdr` 接管活生生終端現場的能力。 |
| 2 | **項目協調大腦** | `AgentHost` 內建無角色人設的**技術協調 LLM（Orchestrator）**，配賦專屬 Herdr 調度工具 | 把「寫個 Skill 指揮多 Agent」落在無角色協調層，日常角色不直接操縱 Herdr，確保零 OOC 與零記憶污染。 |
| 3 | **日常 ➔ Agent 交接** | 日常角色偵測開發／維運需求時原話建項，回傳「**前往該項目聊天室 →**」一鍵跳轉卡片；亦支援直接於 Agent 聊天室開新項目 | 延續無痕兜底手感，不突兀強行切頁打斷日常聊天，同時支援直開工單。 |
| 4 | **項目與 Workspace 生命週期** | **1 項目 ↔ 1 可回收 Herdr Workspace**（活著復用，閒置／重開機釋放；續聊時憑 SQLite 脈絡重建） | 支援跨天／重開機後的「歷史項目持續對話」，且避免常駐過多閒置終端吃光記憶體。 |
| 5 | **跨容器安全邊界** | Debian 宿主機部署極輕量 **Herdr Bridge**（`systemd` 常駐、Token 驗證、白名單 `cwd` 與指令） | 絕不將無保護的宿主機 Socket 或 SSH 私鑰直接暴露進 Nyx Docker 容器。 |
| 6 | **雙層精準審批** | 白名單專案目錄內一般改扣／測試**免逐次審批**；攔截**高風險系統指令**與底層 **`blocked` 求助**，支援網頁一鍵核准或補句透傳 | 避免頻繁跳窗打斷開發節奏，同時在手機瀏覽器完成高風險與卡關審批閉環，保留 SSH 逃生口。 |
| 7 | **分階段實施節奏** | **A3a**：完整控制面＋Bridge＋審批，先接 **Codex + Pi Agent**；**A3b**：補齊 **`agy`** 專用轉接層 | Codex 與 Pi 具 Herdr 原生狀態偵測（`working`/`blocked`/`done`），先跑通穩定閉環再解 `agy` 一般 pane 判讀。 |
| 8 | **實體資料庫隔離** | 獨立建置 **`data/agent.db`**（`aiosqlite` + WAL），與角色記憶 `data/nyx.db` 徹底物理分檔 | 備份、重置測試、Schema 遷移與寫入鎖定完全互不干擾，絕不污染日常角色記憶表。 |
| 9 | **記憶 SSOT 與防 OOC** | `agent.db` 為單項目唯一真相來源；Pi／Codex 本機 session 僅作短期快取；開放日常角色唯讀查 `brief_for_chat`（防 OOC） | 跨重啟或跨引擎換手（如 Pi ↔ Codex）不失憶；日常角色可自然回應進度但絕不看到 log／程式碼。 |
| 10 | **跨項目技術慣例** | **專案檔案優先**（`AGENTS.md` / `PROGRESS.md`）＋ 輕量 `agent_notes` 表（僅手動或經確認才寫入，不自動亂萃取） | 專案規範隨 Git 走，NAS 跨專案環境慣例集中控管且避免自動萃取累積過時技術債。 |

### 1.2 端到端系統架構圖

```mermaid
flowchart TD
    User["使用者（手機／平板／電腦瀏覽器）"] -->|"日常對話"| MainChat["日常角色主 Agent（黑曜／遙）"]
    User -->|"開新項目／續聊歷史項目／網頁審批"| AgentUI["Nyx Agent 項目聊天室（Web UI + WS）"]
    MainChat -->|"handoff_to_agent_project：原話建項 + 一鍵跳轉卡片"| AgentUI
    MainChat -.->|"get_agent_projects_summary（唯讀防 OOC）"| AgentDB

    subgraph Docker["Nyx Docker 容器（mem_limit: 2g）"]
        AgentUI <-->|"REST + WS /ws/agent/{project_id}"| Host["AgentHost（權威控制面 + 雙層審批閘道）"]
        Host <-->|"讀寫項目／對話／任務／筆記"| AgentDB[("data/agent.db (SQLite WAL)")]
        Host <-->|"專屬 Herdr 工具組（無角色人設）"| Orch["技術協調 LLM（Orchestrator）"]
    end

    Host <-->|"Docker 內部橋接 + Bearer Token + 白名單 cwd"| Bridge["Debian 宿主機 Herdr Bridge（systemd 輕量常駐）"]

    subgraph HostOS["Debian 13 NAS 宿主機（nasadmin）"]
        Bridge <-->|"Local Unix Socket JSON-RPC"| Herdr["Herdr（終端執行座艙）"]
        Herdr --> Codex["Codex CLI（A3a 原生狀態偵測）"]
        Herdr --> Pi["Pi Agent（A3a 原生狀態偵測）"]
        Herdr -.->|"A3b 專用轉接層"| Agy["agy CLI（一般 pane 轉接）"]
    end

    User -.->|"隨時 SSH 接管逃生口"| Herdr
```

---

## 二、獨立資料庫 Schema（`data/agent.db`）

### 2.1 連線與隔離規約

- 檔案路徑：`data/agent.db`（對應容器掛載 `/app/data/agent.db`，與 `data/nyx.db` 同目錄但**徹底分檔**，已由 `data/` 列入 `.gitignore`）。
- 連線初始化必設：
  ```sql
  PRAGMA journal_mode = WAL;
  PRAGMA foreign_keys = ON;
  PRAGMA busy_timeout = 5000;
  ```
- 所有資料表**嚴禁**接入 `DreamCycle`、`PostTurnExtractor`、`RollingSummaryManager` 或角色 FTS5 檢索管線。

### 2.2 完整 SQLite DDL

```sql
-- 1. 項目聊天室主表（1 項目 ↔ 1 聊天室 ↔ 1 可回收 Herdr Workspace）
CREATE TABLE IF NOT EXISTS agent_projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK(status IN ('active', 'waiting_approval', 'completed', 'failed', 'archived')),
    cwd TEXT NOT NULL,
    source_character_id TEXT,                  -- 純記錄由哪個日常角色轉交，絕不反寫 nyx.db
    herdr_workspace_id TEXT,                   -- 目前綁定之 Herdr workspace ID，回收或重啟後為 NULL
    active_panes_json TEXT NOT NULL DEFAULT '{}', -- JSON 物件，如 {"codex": "pane_1", "pi": "pane_2"}
    tech_summary TEXT NOT NULL DEFAULT '',     -- 滾動技術摘要（目標、已改檔案、待辦，重啟／換手注入）
    brief_for_chat TEXT NOT NULL DEFAULT '',   -- 1~2 句無技術細節的白話摘要（專供日常角色防 OOC 唯讀查詢）
    summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
    last_active_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_projects_status_active
    ON agent_projects (status, last_active_at DESC, id DESC);

-- 2. 項目聊天室對話與系統事件紀錄（歷史項目持續對話之真相來源）
CREATE TABLE IF NOT EXISTS agent_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user', 'orchestrator', 'worker', 'system')),
    engine TEXT CHECK(engine IS NULL OR engine IN ('codex', 'pi', 'agy', 'herdr_cmd')),
    content TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}',      -- 選填：{"job_id": 12, "files": [...], "exit_code": 0}
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES agent_projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_agent_messages_project_id
    ON agent_messages (project_id, id ASC);

-- 3. 單次派工與審批稽核表（對接 WS job_update / approval_request）
CREATE TABLE IF NOT EXISTS agent_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    engine TEXT NOT NULL CHECK(engine IN ('codex', 'pi', 'agy', 'herdr_cmd')),
    pane_id TEXT,
    prompt_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued', 'running', 'blocked', 'awaiting_approval', 'done', 'failed', 'cancelled')),
    risk_reason TEXT NOT NULL DEFAULT '',      -- 觸發高風險攔截時之白話說明
    approval_payload_json TEXT NOT NULL DEFAULT '{}', -- {"kind": "high_risk"|"blocked", "snippet": "...", "suggested_actions": [...]}
    approval_decision TEXT CHECK(approval_decision IS NULL OR approval_decision IN ('approved', 'rejected', 'manual_input')),
    approval_note TEXT NOT NULL DEFAULT '',    -- 使用者補句內容（若有）
    approved_at TEXT,
    result_summary TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES agent_projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_agent_jobs_project_status
    ON agent_jobs (project_id, status, id DESC);

-- 4. 跨項目輕量技術備忘（僅手動或經使用者確認才寫入，不自動亂萃取）
CREATE TABLE IF NOT EXISTS agent_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL DEFAULT 'global',      -- 'global' 或正規化後的白名單 cwd 路徑
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_notes_scope_enabled
    ON agent_notes (scope, enabled, id DESC);
```

### 2.3 狀態機轉換規約

- **項目狀態（`agent_projects.status`）**：
  - 建立後為 `active`。
  - 任一關聯 `agent_jobs` 進入 `awaiting_approval` 或 `blocked` 時，同步轉為 `waiting_approval`。
  - 審批回應或任務恢復執行後轉回 `active`。
  - 使用者於歷史項目再度發話時，即使原狀態為 `completed` / `failed`，自動重開為 `active`（`archived` 項目須明確取消封存或提示後才重開）。
- **任務狀態（`agent_jobs.status`）**：
  - `queued` → `awaiting_approval`（高風險預攔截）→ `running`（核准後）或 `cancelled`（拒絕）。
  - `queued` → `running`（白名單目錄一般開發免預審）→ `blocked`（子 Agent 等待輸入）→ `running`（使用者網頁核准／補句）→ `done` / `failed`。

---

## 三、記憶歸屬、隔離與防 OOC 規範

### 3.1 三層記憶邊界對照

| 記憶層 | 儲存位置 | 權責與生命週期 | 互動規則 |
| :--- | :--- | :--- | :--- |
| **日常角色記憶** | `data/nyx.db` | 角色性格、私人回憶、日記、`self_notes` | 物理隔離，嚴禁寫入任何開發／維運指令或終端輸出。 |
| **`AgentHost` 項目記憶（SSOT）** | `data/agent.db` | 項目對話、`tech_summary`、`brief_for_chat`、任務與審批稽核、`agent_notes` | 項目跨天續聊、NAS 重啟重建、跨引擎換手的唯一真相來源。 |
| **底層 CLI 引擎記憶（快取）** | 宿主機各 CLI 目錄與 Herdr 活 pane | Pi Agent／Codex／`agy` 執行期間的即時工作上下文 | 僅當**短期工作快取**；pane 存活時直接續跑，失效或換引擎時由 `AgentHost` 重新注入摘要。 |

### 3.2 歷史項目續聊與跨引擎換手（Context 組裝順序）

當技術協調 LLM 收到項目新訊息（或需要將項目交給新開的 Codex / Pi pane 接續）時，按以下精簡順序組裝 Context：
1. **專案規範檔**（由 Bridge 唯讀讀取目標 `cwd` 根目錄之 `AGENTS.md` / `PROGRESS.md` 精簡前段，若存在）。
2. **跨項目技術備忘**：`agent_notes` 中 `enabled = 1` 且 `scope IN ('global', project.cwd)` 之條目。
3. **本項目滾動技術摘要**：`agent_projects.tech_summary`。
4. **近期項目對話**：`agent_messages` 中大於 `summarized_up_to_id` 之最近 N 輪（預設 10 輪）＋本輪使用者原話。

> 當 `agent_messages` 未摘要輪數超過門檻（如 16 則）或單次大任務完成時，由背景便宜模型（`thinking_budget=0`）同步更新 `tech_summary` 與 `brief_for_chat`。

### 3.3 日常角色的兩支邊界工具（防 OOC 護欄）

1. **`handoff_to_agent_project`（轉交建項，交接用）**：
   - **觸發時機**：日常聊天中偵測到明確開發、改扣、除錯、部署、維運操作需求。
   - **行為**：將使用者**原話**（`raw_user_message`）與推斷之項目標題／目錄送交 `AgentHost` 建立新項目（或建議接續既有活躍項目），透過 WebSocket 推送 `agent_handoff` 卡片（含 `project_id`、`title`、一鍵「前往該項目聊天室 →」按鈕）。
   - **防污染**：該輪標記 `ephemeral=True`（比照 NAS 唯讀工具兜底規則），不寫入角色長期記憶萃取流。
2. **`get_agent_projects_summary`（進度查詢，唯讀防 OOC）**：
   - **觸發時機**：使用者在日常聊天隨口詢問「剛剛那個修好了沒？」、「現在有哪些項目在跑？」。
   - **回傳白名單欄位（嚴格過濾）**：僅回傳最近 5 筆項目的 `{project_id, title, status_label_zh, brief_for_chat, updated_at}`。
   - **防 OOC 硬護欄**：
     - 強制 `risk_level="read_only"`、`ephemeral=True`。
     - **嚴禁**回傳終端機 log、程式碼片段、指令內容、檔案路徑細節或錯誤堆疊。
     - 系統提示尾段附加提醒：請以角色原本語氣自然轉述進度即可，不可切換成工程師口吻。

---

## 四、宿主機 Herdr Bridge 協定（`deploy/nas/`）

### 4.1 部署與安全規範

- **執行位置**：Debian 13 NAS 宿主機（`nasadmin` 使用者、`systemd --user` 或指定 `User=nasadmin` 之系統服務，Python 3.13 標準庫／極輕量 FastAPI，記憶體 < 30MB）。
- **網路隔離**：
  - 僅綁定 Docker 內部橋接介面（例如專屬 `agent_bridge` 網段之宿主機閘道 IP，預設埠 `18765`）或掛載專用 Unix Socket（`/run/nyx-agent-bridge/bridge.sock`），**絕不綁定 `0.0.0.0` 或對外暴露**。
- **驗證與白名單**：
  - 所有非 `/health` 請求必帶 `Authorization: Bearer <AGENT_BRIDGE_TOKEN>`（金鑰僅存 `.env.secrets` 與宿主機受保護環境檔 `chmod 600`，嚴禁入 Git）。
  - **白名單 `cwd` 清單**（由宿主機設定檔 `BRIDGE_ALLOWED_CWDS` 明確列出，例如 `/srv/docker/compose/nyx,/home/nasadmin/projects`）：所有 `cwd` 必經 `Path.resolve()` 正規化並驗證位於白名單根目錄內，阻擋 `..` 與 symlink 逃逸。
- **實作前必檢**：於 NAS 安裝 Herdr 後，先執行 `herdr --version` 與 `herdr api schema --json`，以實際版本之 Socket JSON-RPC 方法名稱與回傳欄位為準進行實作對齊。

### 4.2 Bridge HTTP API 契約

| Method & Path | 用途 | 請求核心欄位 | 回應核心欄位 |
| :--- | :--- | :--- | :--- |
| `GET /health` | 檢查 Bridge 與 Herdr Daemon 狀態 | — | `{"ok": true, "herdr_version": "...", "herdr_alive": true, "supported_engines": ["codex", "pi"]}` |
| `POST /workspaces/ensure` | 依項目建立或復用 Herdr Workspace | `{"project_id": 1, "label": "proj-1", "cwd": "/srv/...", "existing_workspace_id": null}` | `{"workspace_id": "ws_...", "reused": false, "cwd": "/srv/..."}` |
| `DELETE /workspaces/{workspace_id}` | 回收閒置或封存之 Workspace | — | `{"closed": true}` |
| `POST /panes/dispatch` | 在 Workspace 內啟動／復用指定引擎窗格並派送 prompt | `{"workspace_id": "ws_...", "engine": "codex"\|"pi"\|"agy", "pane_id": null, "prompt": "...", "cwd": "/srv/..."}` | `{"pane_id": "pane_...", "engine": "codex", "status": "working"}` |
| `GET /panes/{pane_id}/status` | 查詢窗格狀態與去 ANSI 色碼之末段摘要 | `?tail_lines=40` | `{"pane_id": "...", "status": "working"\|"blocked"\|"done"\|"idle"\|"exited", "tail_text": "...", "updated_at": "..."}` |
| `POST /panes/{pane_id}/respond` | 針對 `blocked` 狀態透傳使用者決策或補句 | `{"action": "approve"\|"reject"\|"input"\|"keys", "text": "", "keys": []}` | `{"accepted": true, "status": "working"}` |
| `POST /panes/{pane_id}/cancel` | 中斷該窗格目前執行中的任務（送 `ctrl+c`） | — | `{"cancelled": true}` |
| `GET /files/project-docs` | 唯讀取得目標白名單 `cwd` 的 `AGENTS.md` / `PROGRESS.md` 精簡內容 | `?cwd=/srv/...&max_chars=4000` | `{"agents_md": "...", "progress_md": "..."}` |

> **輸出消毒**：Bridge 回傳 `tail_text` 前一律剝離 ANSI 控制碼、截斷至上限字元（預設 4000 字），並以正規表示式遮蔽常見密鑰樣式（如 `Bearer ...`、`AIza...`、`sk-...`）防止機密誤洩至聊天室或 LLM。

---

## 五、雙層精準審批與高風險指令攔截清單

### 5.1 免逐次審批範圍（順暢開發通道）

在**已核准的白名單 `cwd` 專案目錄內**，以下常規動作免除派工前預審：
- 程式碼讀取、修改、新增與重構。
- 執行專案內測試與檢查（如 `pytest`、`ruff`、`mypy`、`uv run --no-sync pytest`）。
- 唯讀 Git 與目錄檢查（`git status`、`git diff`、`git log`）。

### 5.2 必攔截高風險規則（第一層：`AgentHost` 預審閘道）

凡技術協調 LLM 規劃之動作或待派送指令命中以下任一類別，`AgentHost` 必須將該筆 `agent_jobs` 鎖定為 `awaiting_approval`，並推送 `approval_request` 卡片至 Agent 聊天室，未經使用者點選「核准」絕不呼叫 Bridge：

| 風險類別 | 攔截樣式／條件範例 |
| :--- | :--- |
| **容器與系統服務異動** | `docker compose up/down/restart/rm`、`docker stop/rm/rmi`、`systemctl start/stop/restart/enable`、`reboot`、`shutdown` |
| **破壞性檔案／資料操作** | `rm -rf`、`mkfs`、`dd`、刪除 `.db` 資料庫檔、任何**超出白名單 `cwd`** 之寫入路徑 |
| **高風險 Git 寫入** | `git push`（特別是 `--force` / 推向 `main`）、`git reset --hard`、`git clean -fd`、刪除遠端分支 |
| **機密與權限敏感區** | 讀取或修改 `.env.secrets`、`~/.ssh`、`/etc/`、`sudo`、`apt install/remove`、`chmod`/`chown` 系統路徑 |
| **自訂額外危險關鍵字** | 透過設定檔可擴充之黑名單 regex（預設涵蓋 `curl ... \| sh`、`eval` 等） |

### 5.3 底層 `blocked` 求助流程（第二層：執行中即時審批）

1. `AgentHost` 背景輪詢（或訂閱 Bridge 事件）偵測到 `pane.status == "blocked"`。
2. Bridge 擷取該窗格去色碼、已脫敏的最後 20～40 行摘要（`tail_text`）。
3. `AgentHost` 更新 `agent_jobs.status = 'blocked'`、`agent_projects.status = 'waiting_approval'`，透過 `WS /ws/agent/{project_id}` 推送 `approval_request`（`kind: "blocked"`）。
4. 使用者在手機／電腦網頁端點選：
   - **核准（Approve）**：Bridge 透傳確認鍵／`y\n` 給對應 pane。
   - **拒絕（Reject）**：Bridge 透傳 `n\n` 或 `esc`。
   - **補充一句話（Manual Input）**：使用者輸入自然語言指示，透過 `POST /panes/{pane_id}/respond` 透傳並寫入 `agent_messages` 與 `agent_jobs.approval_note`。
   - **SSH 接管**：卡片同步顯示 `workspace_id` 與 `pane_id`，隨時可改用 SSH `herdr` 直接進入該窗格操作。

---

## 六、Nyx 後端 REST API 與 WebSocket 事件擴充

### 6.1 REST API 端點

- **項目管理**
  - `GET /api/agent/projects`：列出項目（支援 `?status=active,waiting_approval` 或 `all`，對齊前端「進行中／完成事項」分區）。
  - `POST /api/agent/projects`：手動建立新項目（`title`、`cwd`、選填首則 `initial_message`）。
  - `GET /api/agent/projects/{project_id}`：取得單一項目詳情、關聯最新 jobs 與 Herdr 存活狀態。
  - `PATCH /api/agent/projects/{project_id}`：更新項目名稱或狀態（如手動封存並回收 Herdr workspace）。
  - `GET /api/agent/projects/{project_id}/messages`：讀取項目歷史對話與系統事件（支援分頁／續聊載入）。
- **任務與審批**
  - `POST /api/agent/jobs/{job_id}/decision`：提交網頁審批決策（`{"decision": "approved"|"rejected"|"manual_input", "note": ""}`）。
  - `POST /api/agent/jobs/{job_id}/cancel`：中止執行中的任務。
- **跨項目技術備忘**
  - `GET /api/agent/notes`、`POST /api/agent/notes`、`PATCH /api/agent/notes/{note_id}`、`DELETE /api/agent/notes/{note_id}`。
- **白名單目錄與引擎健康狀態**
  - `GET /api/agent/status`：回傳 Bridge 連線狀態、可用引擎（`codex` / `pi` / `agy`）與白名單 `cwd` 選單供前端下拉選擇。

### 6.2 WebSocket 事件協定

1. **既有日常聊天 `WS /ws/chat/{character_id}` 新增事件**：
   ```json
   {
     "type": "agent_handoff",
     "project_id": 12,
     "title": "排查 Nyx 500 錯誤並補測試",
     "cwd": "/srv/docker/compose/nyx",
     "summary": "已將你的需求建立為獨立開發項目"
   }
   ```
2. **新增項目聊天室 `WS /ws/agent/{project_id}`**：
   - 上行訊息：`{"type": "message", "content": "...", "preferred_engine": null}` 或 `{"type": "cancel"}`。
   - 下行事件（對齊既有前綴與預留欄位）：
     - `chunk`：技術協調 LLM 串流回覆文字。
     - `job_update`：`{"type": "job_update", "job_id": 5, "engine": "codex", "status": "running", "summary": "..."}`。
     - `approval_request`：`{"type": "approval_request", "job_id": 5, "kind": "high_risk"|"blocked", "engine": "codex", "reason": "...", "snippet": "...", "workspace_id": "...", "pane_id": "..."}`。
     - `done`：本輪協調回覆結束（附最新 `project_status`）。
     - `error`：錯誤回報（如 Bridge 離線時優雅提示，絕不崩潰）。

---

## 七、分階段實施與驗收清單（Milestone A3a / A3b）

### Milestone A3a：核心閉環（Codex + Pi Agent）

1. **NAS 端前置驗證**：
   - 於 Debian NAS 安裝 Herdr，驗證 `herdr --version`、`herdr status` 與 `herdr api schema --json`。
   - 撰寫並部署 `deploy/nas/herdr_bridge.py` 與 `deploy/nas/nyx-herdr-bridge.service`（Token + 白名單 `cwd` + ANSI 脫敏）。
2. **Nyx 後端核心（`src/nyx/agent/`）**：
   - `database.py` / `store.py`：實作獨立 `data/agent.db` 初始化、CRUD 與滾動摘要更新。
   - `bridge_client.py`：輕量 `httpx` 非同步客戶端（支援逾時、離線優雅降級與單測 Mock）。
   - `guardrails.py`：實作白名單 `cwd` 檢查與第 5.2 節高風險指令規則攔截器。
   - `orchestrator.py` / `host.py`：技術協調 LLM + Herdr 調度工具組 + 雙層審批狀態機 + 背景狀態輪詢與閒置 workspace 回收。
3. **日常角色橋接與 Web API / 前端**：
   - 於 `ToolRegistry` 註冊 `handoff_to_agent_project` 與 `get_agent_projects_summary`（防 OOC）。
   - 於 `src/nyx/web/app.py` 接入 `/api/agent/*` 與 `/ws/agent/{project_id}`。
   - 升級 `static/index.html`：把既有「Pi Agent」選單外殼正式升級為「Agent 項目聊天室」（進行中／已完成清單、手動開項、續聊歷史項目、審批卡片與日常聊天一鍵跳轉卡片）。
4. **測試與驗收**：
   - 完整離線單元／整合測試（Mock Bridge，涵蓋 `agent.db` 隔離、高風險攔截、`blocked` 網頁核准、歷史續聊重建、防 OOC 唯讀查詢）。
   - NAS 實機端到端驗收：手機瀏覽器從日常聊天轉交 ➔ Codex / Pi Agent 執行 ➔ 網頁審批 ➔ SSH `herdr` 同步驗證 ➔ 關掉 workspace 後隔輪歷史續聊。

### Milestone A3b：擴充 `agy` 專用轉接層

- 針對 Herdr 尚未內建狀態 hook 的 **`agy CLI`**，於 `Herdr Bridge` 擴充專用 Adapter（結合 pane 輸出靜默門檻、提示符／完成標記辨識，或支援 `agy` 非互動單次呼叫模式），納入與 Codex／Pi 相同的 `agent_jobs` 與審批流。

---

## 八、Windows 與 NAS 端交接約定

- **單一規格真相**：所有實作均以本文件（`docs/AGENT_HOST_SPEC.md`）與 `PROGRESS.md` 為準，跨機不靠 `.gemini` 對話檔同步。
- **機密規範**：`AGENT_BRIDGE_TOKEN` 僅存於 `.env.secrets` 與 NAS 宿主機受保護環境檔，`.env` 與 `.env.example` 僅放非機密設定（如 `AGENT_BRIDGE_URL`、`AGENT_WORKSPACE_IDLE_MINUTES`）。
