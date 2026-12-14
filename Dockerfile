# syntax=docker/dockerfile:1

# ==============================================================================
# Nyx 輕量準生產 Dockerfile（面向 Debian NAS：i3-8100 / 8GB RAM）
# - 基底：python:3.13-slim + 官方 uv（僅安裝正式運行依賴，不含 dev/pytest）
# - 內建 tzdata 支援 TZ=Asia/Taipei（確保 DreamCycle 於本地凌晨 03:30 準時執行）
# - 以 UID/GID 1000 非 root 使用者運行，與 Debian 主機常見管理帳號權限對齊
# ==============================================================================

FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PROJECT_ROOT=/app \
    PATH="/app/.venv/bin:$PATH"

# 補齊 tzdata（支援 TZ=Asia/Taipei）與 ffmpeg（YouTube 零轉碼流複製、抽音軌與軟字幕內封）
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# 複製輕量單檔官方 uv 執行檔（確保相容專案 uv.lock 與 uv_build）
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

# 建立 UID/GID 1000 非 root 執行帳號（對應 Debian 主機 nasadmin，避免掛載 data/ SQLite 權限衝突）
RUN groupadd -g 1000 nyx \
    && useradd -m -u 1000 -g 1000 -s /usr/sbin/nologin nyx

WORKDIR /app

# 第一層快取：僅複製套件定義與鎖檔，安裝正式依賴（排除 dev / pytest）
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# 第二層快取：複製原始碼、角色卡與單檔靜態介面並完成套件安裝
COPY src ./src
COPY characters ./characters
COPY static ./static
RUN uv sync --frozen --no-dev \
    && mkdir -p /app/data/media \
    && chown -R nyx:nyx /app

USER nyx

EXPOSE 8000

CMD ["uvicorn", "nyx.web.app:app", "--host", "0.0.0.0", "--port", "8000"]
