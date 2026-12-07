# Nyx 專案開發規則

> 本檔案與 `AGENTS.md` 保持同步，確保 AI 開發助手能自動讀取專案規則。

請在開發本專案時嚴格遵守以下規範：

1. **語言規範**：永遠使用「繁體中文（台灣習慣用語）」進行溝通與撰寫程式碼註解。
2. **操作前說明**：執行任何終端機指令或修改重要設定前，必須先用白話文簡短說明其用途。
3. **架構與輕量化原則**：目標部署於輕量 NAS（i3-8100 / 16GB RAM，本專案 Docker 總預算控制在 6GB 內：`nyx` 2GB、TTS 2GB 與資料蒐集側車 1.5GB 錯峰混算共用 2GB、未來擴充 2GB）的 Python FastAPI + SQLite 後端，核心維持極簡與輕量依賴（不引入重型向量庫）。前期開發採 **Docker + Git 混合部署**，Debian NAS 端已部署無頭 `agy` CLI（`/usr/local/bin/agy`）。
4. **進度交接與文件同步**：每次開啟新任務前，請先閱讀 `PROGRESS.md` 了解目前進度；每完成一個 Milestone 並通過測試後，必須同步更新 `PROGRESS.md`（與必要時的 `README.md`）再進行 `git commit`。
5. **API Key 與機密安全（最高優先級）**：採雙設定檔架構——一般非機密設定放 `.env`，所有 API Key 必須**僅存放於 `.env.secrets`**（`.env` 與 `.env.example` 不可包含任何 API Key 欄位）；嚴禁將 `.env.secrets`、`.env` 或任何真實 API Key 加入 Git、commit、上傳、寫死於程式碼或測試中，亦不可印出至終端機與日誌。
