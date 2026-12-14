---
name: mcp-tool-dev
description: 精簡技能工廠（方案 C：宿主機 AGY CLI 開發 ＋ 單一唯讀 FastMCP Runner 執行）開發 MCP Tool 的標準規範。當需要撰寫爬蟲、資料查詢、格式化等新工具給主 Agent 或排程器調用時載入。
---

# MCP Tool 開發與交付 SOP（`mcp-tool-dev`，方案 C 極簡版）

## 核心概念邊界
- **Tool（可執行程式）**：本手冊產出的確定性 Python 函式（`tool.py` ＋ `manifest.json`），上架後於常駐唯讀容器 `nyx-skill-mcp-runner`（FastMCP）中熱插拔執行，**0 LLM 推理**。
- **Skill（選填 SOP）**：若該工具需要搭配特定篩選規則或整理流程給 LLM 參考，才額外附上一份簡短 `SKILL.md`；單純工具不強迫撰寫。
- **系統維運分流**：系統與 Docker 唯讀診斷／維運兜底由宿主機 `ops-pi` 與 `nyx-ops-bridge` 負責；本手冊專注於由宿主機 `AGY CLI` 開發唯讀 MCP Tool 並交付至 `staging/`。

## 1. 目錄與交付契約
- **待審交付區（唯一可寫入目標）**：`/srv/docker/appdata/nyx/data/sandbox_skills/staging/<tool_name>/`
  - 宿主機 `nyx-ops-bridge` 會透過 `agy --add-dir` 僅放行 `staging/` 目錄。
  - `<tool_name>` 必須符合 `^[a-z0-9][a-z0-9_-]{0,63}$`（限小寫英數、底線、連字號）。
  - 交付時目錄內必須包含：
    1. `manifest.json`（工具中繼資料與 JSON Schema）
    2. `tool.py`（核心實作）
    3. `test_tool.py`（離線單元測試，外部 HTTP 一律 Mock）
    4. `SKILL.md`（選填，僅複雜多步驟工具需要）
- **嚴禁直寫發布區**：不得觸碰 `/srv/docker/appdata/nyx/data/sandbox_skills/published/`，由 Nyx 前端「沙盒 Skill 審核」經 AST 靜態掃描與人工核准後原子搬移。

## 2. `manifest.json` 必填格式

```json
{
  "name": "bahamut_board_posts",
  "version": "1.0.0",
  "description": "抓取指定巴哈姆特哈啦板最新文章清單（標題、作者、連結）",
  "timeout_sec": 15,
  "allowed_domains": ["forum.gamer.com.tw"],
  "dependencies": ["httpx", "beautifulsoup4"],
  "input_schema": {
    "type": "object",
    "properties": {
      "bsn": { "type": "string", "description": "哈啦板編號，例如 60036" },
      "limit": { "type": "integer", "default": 5, "minimum": 1, "maximum": 30 }
    },
    "required": ["bsn"],
    "additionalProperties": false
  }
}
```

## 3. `tool.py` 實作與 AST 安全掃描紅線
`skill_promoter.py` 會對 `tool.py` 進行靜態 AST 掃描，違反以下任一條會直接退件：

- **標準進入點**：實作無狀態函式 `async def run(args: dict) -> dict`（或同步 `def run(args: dict) -> dict`），輸入鍵名必須與 `manifest.json` 的 `input_schema` 一致，回傳可 JSON 序列化的 `dict`（含 `ok: bool`、`data` 或 `error`）。
- **僅允許輕量依賴**：僅使用 Python 3.13 標準庫（如 `urllib`、`html.parser`、`json`、`re`）或 `nyx-skill-mcp-runner` 預裝之 `httpx` / `beautifulsoup4`，絕不可引入額外第三方套件。
- **禁用模組與危險呼叫**：嚴禁引入或呼叫 `subprocess`、`os.system`、`os.popen`、`eval`、`exec`、`compile`、`__import__`、`ctypes`、`socket`（原始套接字）、`pickle`、`pty`、`fcntl`、`resource`、`signal`。
- **檔案系統限制**：禁止讀寫 `/etc`、`/proc`、`/var/run/docker.sock`、任何 `.env*` 檔案，禁止對非 `/tmp` 路徑執行刪除或遞迴寫入。
- **網路與超時規範**：
  - 僅使用 `httpx` 或標準庫 `urllib`，所有請求**必須設定明確 `timeout`**（不可超過 `manifest.json` 的 `timeout_sec`）與常見瀏覽器 `User-Agent`，並妥善處理 `403`、`429`、逾時與空結果（回傳 `{"ok": false, "error": "..."}`，不可未捕獲崩潰）。
  - 禁止硬編碼或連線私有網段（`127.0.0.0/8`、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`100.64.0.0/10`）。
  - 嚴禁硬編碼任何 API Key 或個人帳號密碼。

## 4. 方案 C 極簡開發、審核與通用外網執行流程
1. **撰寫與離線驗證（宿主機 `AGY CLI`）**：
   - 於 `/srv/docker/appdata/nyx/data/sandbox_skills/staging/<tool_name>/` 建立 `manifest.json`、`tool.py` 與 `test_tool.py`。
   - `test_tool.py` 必須完全離線可跑（外部 HTTP 回應一律使用 Fixture / Mock，至少覆蓋：正常解析、略過置頂／非目標項目、403/429/逾時與空結果錯誤處理）。
   - 於本機跑完單元測試（如 `python3 -m unittest` 或 `pytest`），並清理殘留的 `__pycache__` / `.pytest_cache`（系統掃描與轉正時亦會自動略過快取目錄）。
2. **AST 靜態安全掃描與人工轉正（Nyx Web UI）**：
   - 使用者於「系統設定 → 系統模組與能力 → 沙盒 Skill 審核」檢視掃描報告並點擊核准，`SkillPromoter` 將乾淨檔案原子搬移至 `published/<tool_name>/`。
3. **通用外網熱插拔實跑（`nyx-skill-mcp-runner`）**：
   - 常駐唯讀 FastMCP Runner（僅掛載 `published:ro`，具 `sandbox_internal` ＋ 通用外網出口 `mcp_egress`）自動偵測並執行新工具，不需改動任何單站網路白名單。

## 5. 結案回報格式
測試全部通過並交付至 `staging/<tool_name>/` 後，請輸出清楚摘要與結案 JSON：

```json
{
  "summary_3lines": "已完成 <tool_name> 開發與離線測試，檔案已提交至 staging 等待安全掃描與核准上架。",
  "tool_name": "bahamut_board_posts",
  "staging_path": "/srv/docker/appdata/nyx/data/sandbox_skills/staging/bahamut_board_posts",
  "test_result": "3 passed in 0.42s",
  "allowed_domains": ["forum.gamer.com.tw"],
  "escalate": false
}
```
