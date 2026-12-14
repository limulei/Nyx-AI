---
name: nas-diagnostics
description: NAS 系統維運與異常診斷標準作業手冊。當發生容器 unhealthy、CrashLoop、OOM、L1 熔斷鎖死、ZFS 空間/快照盤點、或容器網路與 IPv4 出口異常時載入。
---

# NAS 維運診斷 SOP（`nas-diagnostics`）

## 適用角色與權限邊界
- **`ops-pi`（輕量唯讀）**：僅使用唯讀觀測指令與脫敏日誌完成初判；若確認需要跨設定排錯或深度網路除錯，打包證據並回傳 `escalate: true` 交給 `AGY CLI`。
- **`AGY CLI`（重型深度）**：承接 `ops-pi` 證據或直接處理 P1 熔斷、網路路由異常與跨容器問題，產出根因報告與 `git diff` 修復提案。

## 標準排查順序（嚴格由輕到重）

### 步驟 1：確認容器狀態與護欄標記（L0 唯讀）
1. 確認目標容器是否位於保護名單（`immich_postgres`、`immich_redis`、`nyx`、`portainer`、`sidestore-vpn`）。
2. 若目標為 `genie-tts-nas`，優先檢查 `manual_stopped` 標記；若為 `true` 且無異常報錯，直接回報「處於手動停機狀態，無需介入」。
3. 檢視容器即時狀態：`Status`、`RestartCount`、`OOMKilled`、目前 RAM 用量與 `mem_limit` 上限（對照 NAS Docker 總預算 ≤ 6GB 評估）。

### 步驟 2：依故障類型蒐集唯讀證據
- **容器崩潰 / CrashLoop / OOM**：
  - 取得最近 100 行**已脫敏日誌**（確認無 Token/密碼外洩）。
  - 檢查最近一次退出的 Exit Code（如 `137` 對應 OOM、`1` 對應程式錯誤）。
  - 唯讀檢視對應 `/srv/docker/compose/<stack>/docker-compose.yml` 的 `mem_limit`、掛載路徑與依賴服務。
- **ZFS 空間與快照盤點**：
  - 執行唯讀指令 `zfs list -t snapshot -o name,used,refer,written` 與 `zpool status`。
  - 彙整總快照數、佔用最高的前 5 個 dataset/快照與總容量，嚴禁直接執行 `zfs destroy`。
- **容器網路 / IPv4 出口異常**：
  - 檢查目標容器的網路模式與綁定設定（例如是否掛在特定網路或經過 `sidestore-vpn`）。
  - 檢視宿主機路由表（`ip route`）、DNS 解析與容器脫敏日誌中的連線超時紀錄。
  - 若需修改 compose 網路設定，產出 `git diff` 提案，**不得直接寫檔**。

### 步驟 3：決策建議分級
- **`no_action`**：純盤點查詢或處於正常/手動停機狀態。
- **`l1_restart`**：非保護名單、非 `manual_stopped`、且 30 分鐘內未達 2 次熔斷上限的單純卡死問題（建議透過 `Host Ops Bridge` 執行 L1 重啟）。
- **`l2_diff_proposal`**：需要修改 `docker-compose.yml`（例如調高 `mem_limit`、修補網路/環境結構）或涉及保護名單容器。
- **`escalate`**：`ops-pi` 權限不足、線索不足或連續 5 輪工具未收斂時使用。

## 必須遵守的輸出格式

結案時一律輸出以下 JSON 結構（`git_diff` 若無則填 `null`）：

```json
{
  "summary_3lines": "最多 3 行的純事實白話摘要，供事件翻譯層轉交主 Agent。",
  "root_cause": "具體根因分析（若無法確定請明講缺少哪項證據）",
  "evidence": [
    "引用的真實指令輸出或關鍵錯誤行（已脫敏）"
  ],
  "recommended_action": "no_action | l1_restart | l2_diff_proposal | escalate",
  "escalate": false,
  "escalation_reason": null,
  "git_diff": null
}
```
