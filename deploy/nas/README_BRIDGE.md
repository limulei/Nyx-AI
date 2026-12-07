# Debian 13 NAS 宿主機 Herdr Bridge 部署與驗證指南

本文件說明如何於 Debian 13 NAS 宿主機（`nyxuser`）安裝、設定與驗證極輕量 **Herdr Bridge**（`deploy/nas/herdr_bridge.py`），供 Nyx Docker 容器內的 `AgentHost` 安全調度宿主機的 Herdr（實機已對齊 **0.9.5 / Protocol 22**）、Codex CLI 與 Pi Agent。

> **輕量與安全設計**：純 Python 3.13 標準庫、零第三方依賴、常駐記憶體 < 30MB；程式預設僅監聽 `127.0.0.1:18765`（強制拒絕 `0.0.0.0`），NAS 容器互通改綁 `docker0`（`172.17.0.1:18765`），並要求 `Bearer Token` + `BRIDGE_ALLOWED_CWDS` 白名單目錄防逃逸。

---

## 一、前置檢查：驗證 Herdr 0.9.5 與引擎路徑

部署 Bridge 前，請先於 NAS 宿主機以 `nyxuser` 身分驗證以下實機路徑與版本：

- `herdr`：`/home/nyxuser/.local/bin/herdr`（Socket：`/home/nyxuser/.config/herdr/herdr.sock`）
- `codex`：`/home/nyxuser/.npm-global/bin/codex`
- `pi`：`/home/nyxuser/.npm-global/bin/pi`

```bash
# 1. 檢查 Herdr 版本與常駐 server 狀態
herdr --version
herdr status

# 2. 檢查實機版本支援之 Socket API Schema（Protocol 22）
herdr api schema --json | head -n 20

# 3. 確認 A3a 引擎與無頭 server 可正常運作
which herdr codex pi
# 若尚未啟動 Herdr 無頭常駐伺服器，可透過 systemd 或背景執行 `herdr server`
```

---

## 二、建立受保護的環境設定檔（`chmod 600`）

1. 產生高強度隨機 Token（**切勿入 Git，並同步填入 Nyx 的 `.env.secrets`**）：

```bash
openssl rand -hex 32
```

2. 確認 `docker0` 閘道 IP（Debian NAS 實機為 `172.17.0.1`，搭配 `docker-compose.yml` 的 `extra_hosts: host.docker.internal:host-gateway` 即可讓容器穩定連線，不受 Compose 隨機 `br-*` 網段重建影響）：

```bash
ip -4 -o addr show docker0
```

3. 建立僅限 `nyxuser` 可讀的環境檔 `/etc/nyx/herdr-bridge.env`：

```bash
sudo install -d -m 750 -o nyxuser -g nyxuser /etc/nyx
sudo tee /etc/nyx/herdr-bridge.env >/dev/null <<'EOF'
# 綁定 docker0 內部介面（嚴禁設為 0.0.0.0）
BRIDGE_BIND_HOST=172.17.0.1
BRIDGE_PORT=18765

# 與 Nyx 容器 .env.secrets 內的 AGENT_BRIDGE_TOKEN 保持一致（請替換為隨機 hex）
AGENT_BRIDGE_TOKEN=<請貼上 openssl rand -hex 32 產生的隨機值>

# 允許 Agent 存取與派工的白名單專案根目錄（逗號分隔）
BRIDGE_ALLOWED_CWDS=/srv/docker/compose/nyx

# herdr 執行檔路徑（已於 service PATH 納入 ~/.local/bin）
HERDR_BIN=/home/nyxuser/.local/bin/herdr
# 選填：若欲略過 CLI 子程序改直連 Protocol 22 Unix Socket，可取消下一行註解
# HERDR_SOCKET_PATH=/home/nyxuser/.config/herdr/herdr.sock
EOF
sudo chown nyxuser:nyxuser /etc/nyx/herdr-bridge.env
sudo chmod 600 /etc/nyx/herdr-bridge.env
```

4. 同步設定 Nyx 容器端設定檔（嚴守雙設定檔分離）：
   - 非機密 `.env`：
     ```ini
     AGENT_BRIDGE_URL=http://host.docker.internal:18765
     AGENT_ALLOWED_CWDS=/srv/docker/compose/nyx
     ```
   - 機密 `.env.secrets`（絕不入 Git）：
     ```ini
     AGENT_BRIDGE_TOKEN=<與 /etc/nyx/herdr-bridge.env 相同的隨機值>
     ```

---

## 三、防火牆（UFW）放行規則（如有啟用 UFW）

若宿主機有啟用 `ufw` 預設拒絕入站，請**僅針對 Docker 內部私網**放行 `172.17.0.1:18765/tcp`（絕不對 `eno1` 區網或外網開放）：

```bash
# 允許 Docker 容器網段（docker0 與 compose br-* 私網）存取宿主機 docker0 上的 Bridge 埠
sudo ufw allow from 172.16.0.0/12 to 172.17.0.1 port 18765 proto tcp comment 'Nyx container to Herdr Bridge'
sudo ufw status numbered
```

---

## 四、安裝並啟動 systemd 服務

### 方式 A：系統服務（需要 `sudo`）

```bash
sudo cp /srv/docker/compose/nyx/deploy/nas/nyx-herdr-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nyx-herdr-bridge.service
sudo systemctl status nyx-herdr-bridge.service
```

查看執行日誌（所有授權標頭與金鑰樣式皆不會出現在日誌中）：

```bash
journalctl -u nyx-herdr-bridge.service -n 50 --no-pager
```

### 方式 B：使用者服務 `systemd --user`（無免密 `sudo` 時之正式選項）

因 Herdr Server 本身即執行於 `nyxuser` 使用者環境下，若無免密 `sudo`，可直接安裝為 `systemd --user` 服務：

```bash
mkdir -p ~/.config/nyx ~/.config/systemd/user
chmod 700 ~/.config/nyx

# 1. 建立受保護環境檔（chmod 600，Token 直接生成寫入檔案不印出）
(
  umask 077
  {
    printf '%s\n' 'BRIDGE_BIND_HOST=172.17.0.1'
    printf '%s\n' 'BRIDGE_PORT=18765'
    printf '%s\n' 'BRIDGE_ALLOWED_CWDS=/srv/docker/compose/nyx'
    printf '%s\n' 'HERDR_BIN=/home/nyxuser/.local/bin/herdr'
    printf 'AGENT_BRIDGE_TOKEN='
    python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
  } > ~/.config/nyx/herdr-bridge.env
  chmod 600 ~/.config/nyx/herdr-bridge.env
)

# 2. 建立 user unit（不需 User=/Group=，WantedBy=default.target）
cat > ~/.config/systemd/user/nyx-herdr-bridge.service <<'UNIT'
[Unit]
Description=Nyx Herdr Bridge (Lightweight Host Bridge for AgentHost - User Service)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/srv/docker/compose/nyx
Environment="PATH=/home/nyxuser/.local/bin:/home/nyxuser/.npm-global/bin:/usr/local/bin:/usr/bin:/bin"
Environment=PYTHONUNBUFFERED=1
Environment=BRIDGE_BIND_HOST=127.0.0.1
Environment=BRIDGE_PORT=18765
Environment=HERDR_BIN=herdr
EnvironmentFile=%h/.config/nyx/herdr-bridge.env
ExecStart=/usr/bin/python3 /srv/docker/compose/nyx/deploy/nas/herdr_bridge.py
Restart=on-failure
RestartSec=3
MemoryMax=64M
NoNewPrivileges=true

[Install]
WantedBy=default.target
UNIT

# 3. 啟用並啟動
systemctl --user daemon-reload
systemctl --user enable --now nyx-herdr-bridge.service
systemctl --user status nyx-herdr-bridge.service
```

> **重要提醒（跨登出／重開機常駐）**：`systemd --user` 服務預設於所有登入階段結束後停止；請使用者以具備 sudo 權限之帳號執行一次 `sudo loginctl enable-linger nyxuser`，確保登出與重開機後 Bridge（及 Herdr Server）維持常駐。查看使用者服務日誌：`journalctl --user -u nyx-herdr-bridge.service -n 50 --no-pager`。

---

## 五、部署後煙霧驗證

請依序測試健康檢查、Token 驗證、白名單路徑讀取、防逃逸保護與容器內連通性：

```bash
# 1. 宿主機健康檢查（免 Token；若 herdr 未啟動也會優雅回傳 herdr_alive: false）
curl -sS http://172.17.0.1:18765/health

# 2. 無 Token 存取受保護端點 -> 必須回傳 401
curl -i -sS "http://172.17.0.1:18765/files/project-docs?cwd=/srv/docker/compose/nyx" | head -n 1

# 3. 讀取受保護環境檔中的 Token 至當前 shell 變數
TOKEN=$(grep '^AGENT_BRIDGE_TOKEN=' /etc/nyx/herdr-bridge.env | cut -d= -f2-)

# 4. 合法白名單讀取 AGENTS.md / PROGRESS.md -> 必須回傳 200
curl -sS -H "Authorization: Bearer ${TOKEN}" \
  "http://172.17.0.1:18765/files/project-docs?cwd=/srv/docker/compose/nyx&max_chars=500"

# 5. 嘗試 .. 路徑穿越 -> 必須回傳 403
curl -i -sS -H "Authorization: Bearer ${TOKEN}" \
  "http://172.17.0.1:18765/files/project-docs?cwd=/srv/docker/compose/nyx/../../../etc" | head -n 1

# 6. 從 Nyx Docker 容器內驗證透過 host.docker.internal 連通 Bridge
docker exec nyx python3 -c "import urllib.request; print(urllib.request.urlopen('http://host.docker.internal:18765/health', timeout=3).read().decode())"
```

確認記憶體用量（目標 < 30MB）：

```bash
systemctl show nyx-herdr-bridge.service -p MemoryCurrent
```
