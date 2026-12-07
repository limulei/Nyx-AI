"""輕量強制 IPv4 網路傳輸與 Gemini API 錯誤判定輔助模組。

設計目的：
1. 解決家庭網路或容器環境無 IPv6 出口時，因 DNS 解析出 AAAA 紀錄而導致
   `httpx` / `google-genai` 連線逾時、重置或偶發 API 錯誤的問題。
2. 提供統一的 404 NotFound 與短暫網路抖動判斷，供主／背景 Gemini 客戶端安全回退與重試。
"""

from __future__ import annotations

import re
from typing import Any

import httpx
from google.genai import types

_GEMINI_THINKING_MODEL_RE = re.compile(r"^gemini-(?:2\.5|[3-9]\d*)(?:[.-]|$)")


def normalize_gemini_model_name(model: str | None, default: str) -> str:
    """正規化 Gemini 模型名稱（去除頭尾空白與多餘的 `models/` 前綴）。"""
    cleaned = (model or "").strip()
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/") :].strip()
    return cleaned or default


def supports_gemini_thinking_config(model: str) -> bool:
    """判斷指定 Gemini 模型名稱是否支援 `ThinkingConfig` 參數（支援 2.5、3.x、4.x 及以上系列）。"""
    lower = normalize_gemini_model_name(model, "").lower()
    return bool(_GEMINI_THINKING_MODEL_RE.match(lower))


def build_ipv4_httpx_async_client(
    *,
    timeout: float | httpx.Timeout = 30.0,
    retries: int = 2,
    **kwargs: Any,
) -> httpx.AsyncClient:
    """建立強制綁定 IPv4（`0.0.0.0`）的 `httpx.AsyncClient`，避免無 IPv6 網路環境下連線異常。"""
    transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=max(0, int(retries)))
    return httpx.AsyncClient(transport=transport, timeout=timeout, **kwargs)


def build_gemini_http_options(*, timeout_ms: int = 60_000, retries: int = 2) -> types.HttpOptions:
    """建立強制走 IPv4 並含連線重試的 `google.genai.types.HttpOptions`。"""
    timeout_sec = max(5.0, timeout_ms / 1000.0)
    sync_transport = httpx.HTTPTransport(local_address="0.0.0.0", retries=max(0, int(retries)))
    async_transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=max(0, int(retries)))
    return types.HttpOptions(
        timeout=timeout_ms,
        httpx_client=httpx.Client(transport=sync_transport, timeout=timeout_sec),
        httpx_async_client=httpx.AsyncClient(transport=async_transport, timeout=timeout_sec),
    )


def is_gemini_not_found_error(exc: Exception) -> bool:
    """判斷例外是否為 Gemini API 404 NotFound（通常為模型名稱不存在或未開放）。"""
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if status_code == 404:
        return True
    msg = str(exc).upper()
    return "404" in msg and ("NOT_FOUND" in msg or "NOT FOUND" in msg)


def is_transient_network_error(exc: Exception) -> bool:
    """判斷例外是否為適合短暫重試一次的網路抖動或連線中斷。"""
    if isinstance(
        exc,
        (
            httpx.ConnectError,
            httpx.ReadTimeout,
            httpx.WriteTimeout,
            httpx.PoolTimeout,
            httpx.RemoteProtocolError,
            ConnectionError,
            TimeoutError,
        ),
    ):
        return True
    status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if status_code in (502, 503, 504):
        return True
    msg = str(exc).upper()
    return any(
        token in msg
        for token in (
            "UNAVAILABLE",
            "CONNECTION RESET",
            "REMOTEPROTOCOLERROR",
            "CONNECTERROR",
            "TIMED OUT",
        )
    )
