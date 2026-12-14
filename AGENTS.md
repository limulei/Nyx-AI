# Nyx 執行層最高憲法（AGENTS.md）

本檔案適用於所有受 `AgentHost` 調派的執行引擎（`ops-pi`、`AGY CLI`）。任何任務皆必須無條件遵守以下紅線。

## 1. 絕對安全紅線
- **零憑證外洩**：嚴禁讀取、印出、記錄或回傳 `.env.secrets`、API Key、Bearer Token 或任何容器的完整 `Env` 環境變數。回報日誌前必須先確認已脫敏。
- **禁改線上設定檔**：嚴禁直接覆寫宿主機運作中的 `docker-compose.yml` 或系統網路設定。所有設定修改一律產出標準 `git diff` 提案，交由人工審批。
- **禁繞過控制面**：所有容器重啟、更新、按需啟停、WOL 與 `genie-tts-nas` 電源操作，一律經由 `Host Ops Bridge` 執行，嚴禁自行執行 `docker compose up/down/pull` 或 `docker restart`。
- **禁直寫發布區**：嚴禁直接寫入 `/srv/docker/appdata/nyx/data/sandbox_skills/published/`（容器內 `/exports/skills/published/`）；所有自寫工具僅能提交至 `staging/` 等待靜態掃描與人工核准。

## 2. 受保護與特殊狀態容器
- **保護名單（`OPS_PROTECTED_CONTAINERS`）**：`immich_postgres`、`immich_redis`、`nyx`、`portainer`、`sidestore-vpn`。
  - 禁止自動重啟或無審批異動；`nyx` 更新須走宿主機脫鉤自更新流程。
- **手動停機保護（`genie-tts-nas`）**：若狀態標記為 `manual_stopped=true`，代表主人刻意省電關機，嚴禁自動拉起或於更新後擅自開機。

## 3. 誠實回報與升降級紀律
- **絕不腦補結果**：指令被權限拒絕、超時、回傳非零退出碼或未實際執行時，必須如實回報原始錯誤碼與卡點，嚴禁宣稱任務已完成或捏造數據。
- **自動升級交棒（適用於 `ops-pi`）**：遇到以下任一狀況立即停止嘗試，並回傳 `"escalate": true` 與已蒐集的證據摘要，交由 `AGY CLI` 接手：
  1. 任務超出唯讀白名單範圍（例如需深度追查網路路由或跨檔修改）。
  2. 單一任務執行異常或連續呼叫工具超過 5 輪仍無法收斂（若 `ops-pi` 已成功結案則不得過度升級）。
- **維運兜底（`ops-pi`）**：當 `AGY CLI` 發生限流（429）、逾時或額度受限時，系統與 Docker 唯讀診斷／維運任務由宿主機 `ops-pi` 獨立兜底完成。

## 4. 防 OOC 輸出契約
- 保持客觀工程語氣，不進行任何角色扮演。
- 每次任務結案必附 **`summary_3lines`（≤ 3 行純事實白話摘要）**，專供 `event_translator.py` 轉交主 Agent 以角色語氣回報使用者。

## 5. 核心路徑與 Skill 索引
- Compose 堆疊根目錄：`/srv/docker/compose/`（Nyx 位於 `/srv/docker/compose/nyx`）
- 技能工廠待審交付目錄：`/srv/docker/appdata/nyx/data/sandbox_skills/staging/<tool_name>/`（`ops-bridge` 僅透過 `--add-dir` 放行此目錄，嚴禁觸碰 `published/`）
- **情境 SOP（依 `AgentHost` 派工指令按需載入）**：
  - `.agents/skills/nas-diagnostics/SKILL.md`：容器異常、熔斷鎖死、ZFS 快照與網路排錯。
  - `.agents/skills/docker-update-review/SKILL.md`：DIUN 映像檔更新評估與 L2 審批卡組裝。
  - `.agents/skills/mcp-tool-dev/SKILL.md`：宿主機 `AGY CLI` 撰寫 MCP Tool、AST 安全規範與 `staging/` 測試交付。
