---
name: docker-update-review
description: Docker 映像檔更新風險評估與 L2 審批卡組裝手冊。當收到 crazymax/diun 新版通知 Webhook，或使用者主動要求評估/升級指定容器時載入。
---

# Docker 更新評估 SOP（`docker-update-review`）

## 核心原則
- 所有映像檔更新皆屬於 **L2 高風險狀態變更**，必須由人工於互動審批卡點選核准後，再交由 `Host Ops Bridge` 執行。
- `Host Ops Bridge` 執行 L2 更新時會自動記錄舊 Image Digest 並於 60 秒內輪詢健康檢查，失敗自動 Rollback；Agent **嚴禁**自行執行 `docker compose pull` 或 `up -d`。

## 更新前必檢清單（Checklist）

1. **對齊 Stack 與容器名稱**：
   - 透過 `/ops/docker/stacks` 確認目標映像檔對應的 `stack_name` 與 `service_name`（注意沒有綁定 Compose Stack 的獨立容器如 `portainer` 不可直接走 compose update）。
2. **護欄與特殊狀態檢核**：
   - **保護名單檢查**：若為 `immich_postgres`、`immich_redis`、`nyx`、`portainer`、`sidestore-vpn`，必須將風險等級標為 `high` 並明確警示。
     - 若目標為 `nyx`：提醒將觸發宿主機脫鉤自更新，更新期間網頁會短暫斷線並於重啟後回補結果。
     - 若目標為 `immich_server` / `immich_machine_learning` / `immich_postgres`：提醒檢查 Immich 套件間的版本耦合與資料庫遷移說明，避免只升單一元件造成版本不相容。
   - **手動停機檢查**：若目標為 `genie-tts-nas` 且 `manual_stopped=true`，必須在警告欄註明「核准後僅拉取映像檔或暫緩啟動，**不得自動開機**」。
3. **版本與破壞性變更判讀**：
   - 比對目前運行版本/標籤與新通知版本（例如 `latest`/`stable` 滾動更新 vs. 跨主版號如 `v2` → `v3`）。
   - 若可取得 Release Notes 摘要，重點標註：環境變數更名、資料庫 schema 變更、移除舊設定項、或記憶體需求上升（對照該容器現有 `mem_limit`）。

## 風險等級定義
- **`low`**：無狀態一般服務（如 `jellyfin`、`suwayomi`、`kazumi-web`、`autobangumi`、`qbittorrent`）的小版號或日常滾動修補。
- **`medium`**：涉及設定格式微調、功能中版號躍升，或近期曾有重啟紀錄的服務。
- **`high`**：位於保護名單內、跨主版號、涉及資料庫/索引變更，或存在已知 Breaking Change。

## 必須遵守的輸出格式

結案時輸出以下 JSON，供 `AgentHost` 直接渲染 L2 互動審批卡與主 Agent 摘要：

```json
{
  "summary_3lines": "最多 3 行白話摘要，說明哪個服務有新版、風險高低與主要注意事項。",
  "risk_level": "low | medium | high",
  "is_protected": false,
  "manual_stopped_warning": false,
  "breaking_change_notes": [
    "列出需要注意的相容性風險或『無明顯破壞性變更』"
  ],
  "approval_card_payload": {
    "notice_id": "diun_xxx 或 null",
    "stack_name": "目標 stack 名稱",
    "target_services": ["service_name"],
    "image": "完整 image:tag",
    "health_timeout_sec": 60,
    "auto_rollback_enabled": true,
    "warnings": []
  }
}
```
