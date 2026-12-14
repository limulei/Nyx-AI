"""全站 LLM 路由器、Token 記帳器與原子熱切換代理（LLMRouter / UsageTracker）。

核心設計：
1. 金鑰安全與即時讀取：僅於 `data/llm_ops.db` 保存環境變數名稱（`api_key_ref`），
   實際呼叫與 `list_available_key_refs()` 皆即時解析 `.env.secrets`（並以 `os.environ` 回退），
   新增 API Key 後免重啟容器即可在 UI 選用，且絕不暴露明文金鑰。
2. 原子熱切換與安全釋放：`reload()` 以不可變快照原子替換底層 Provider，
   進行中的串流透過引用計數保護不被中斷，舊連線於所有請求結束後自動 `aclose()`。
3. 全站遙測與自動回退：`TrackedLLMProvider` 自動記錄 4 類 Token、耗時與估算美元費用；
   遇到 HTTP 404 / 429 且槽位設有 `fallback_profile_id` 時自動回退並雙筆留痕。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from nyx.config import Settings
from nyx.llm.base import BaseLLMProvider, LLMProviderError
from nyx.llm.gemini import GeminiProvider
from nyx.llm.http_ipv4 import (
    build_gemini_http_options,
    build_ipv4_httpx_async_client,
    normalize_gemini_model_name,
)
from nyx.llm.openai_compat import OpenAICompatibleProvider
from nyx.llm.ops_db import LLMOpsDatabase
from nyx.llm.pricing_catalog import export_pricing_catalog, lookup_model_pricing
from nyx.llm.types import ChatMessage, LLMGenerateOptions, StreamEvent
from nyx.llm.usage import (
    VALID_LLM_SLOTS,
    UsageInfo,
    calculate_cost_usd,
    current_usage_context,
)

logger = logging.getLogger(__name__)

VALID_THINKING_LEVELS: tuple[str, ...] = ("default", "off", "low", "medium", "high")
VALID_SERVICE_TIERS: tuple[str, ...] = ("standard", "flex")

GEMINI_MODEL_PRESETS: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-argon",
    "gemini-4-carbon",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-pro",
)
OPENAI_MODEL_PRESETS: tuple[str, ...] = (
    "gpt-6-luna",
    "gpt-5.4-mini",
    "gpt-5.4-nano",
    "gpt-5.4",
    "gpt-4.1-mini",
    "gpt-4.1",
    "gpt-4o-mini",
    "o4-mini",
)
GROQ_MODEL_PRESETS: tuple[str, ...] = (
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
    "openai/gpt-oss-120b",
)
OPENROUTER_MODEL_PRESETS: tuple[str, ...] = (
    "google/gemini-2.5-flash",
    "openai/gpt-4o-mini",
    "anthropic/claude-3.7-sonnet",
    "deepseek/deepseek-chat-v3-0324",
)
DEEPSEEK_MODEL_PRESETS: tuple[str, ...] = (
    "deepseek-chat",
    "deepseek-reasoner",
)

_LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_NON_LLM_SECRET_NAMES: frozenset[str] = frozenset({"OPS_BRIDGE_TOKEN", "DIUN_WEBHOOK_TOKEN"})
_ENV_LINE_RE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_KEY_REF_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{1,63}$")


class LLMOpsError(ValueError):
    """LLM 維運與路由操作之標準結構化錯誤。"""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ProfileInUseError(LLMOpsError):
    """欲刪除的模型設定檔正被路由槽位使用中（HTTP 409）。"""

    def __init__(self, profile_id: str, slots: Sequence[str]) -> None:
        joined = ", ".join(slots)
        super().__init__(
            code="PROFILE_IN_USE",
            message=f"此模型設定檔 '{profile_id}' 正被 {joined} 使用中，無法刪除。",
            status_code=409,
        )
        self.profile_id = profile_id
        self.slots = tuple(slots)


class ProfileNotFoundError(LLMOpsError):
    """找不到指定的模型設定檔（HTTP 404）。"""

    def __init__(self, profile_id: str) -> None:
        super().__init__(
            code="PROFILE_NOT_FOUND",
            message=f"找不到模型設定檔 '{profile_id}'。",
            status_code=404,
        )
        self.profile_id = profile_id


def normalize_thinking_level(raw: str | None, *, default: str = "low") -> str:
    """驗證並正規化思考程度欄位（合法值：off / low / medium / high / default）。"""
    cleaned = (raw or default).strip().lower() or default
    if cleaned not in VALID_THINKING_LEVELS:
        raise LLMOpsError(
            code="INVALID_THINKING_LEVEL",
            message=f"不支援的 thinking_level：'{raw}'（僅支援 {', '.join(VALID_THINKING_LEVELS)}）。",
            status_code=400,
        )
    return cleaned


def normalize_service_tier(raw: str | None) -> str:
    """驗證並正規化處理層級欄位（合法值：standard / flex）。"""
    cleaned = (raw or "standard").strip().lower() or "standard"
    if cleaned not in VALID_SERVICE_TIERS:
        raise LLMOpsError(
            code="INVALID_SERVICE_TIER",
            message=f"不支援的 service_tier：'{raw}'（僅支援 {', '.join(VALID_SERVICE_TIERS)}）。",
            status_code=400,
        )
    return cleaned


def get_model_presets(provider_type: str, base_url: str | None = None) -> list[str]:
    """依供應商與 Base URL 回傳內建常用預設模型清單（供拉取失敗或離線時快速選用）。"""
    if provider_type == "gemini":
        return list(GEMINI_MODEL_PRESETS)
    lower_url = (base_url or "").strip().lower()
    if "groq.com" in lower_url:
        return list(GROQ_MODEL_PRESETS)
    if "openrouter.ai" in lower_url:
        return list(OPENROUTER_MODEL_PRESETS)
    if "deepseek.com" in lower_url:
        return list(DEEPSEEK_MODEL_PRESETS)
    return list(OPENAI_MODEL_PRESETS)


def normalize_provider_type(raw: str) -> str:
    """正規化供應商類型名稱（將舊值 `openai_compatible` 自動轉為 `openai_compat`）。"""
    cleaned = raw.strip().lower()
    if cleaned == "openai_compatible":
        return "openai_compat"
    if cleaned in ("gemini", "openai_compat"):
        return cleaned
    raise LLMOpsError(
        code="INVALID_PROVIDER_TYPE",
        message=f"不支援的 provider_type：'{raw}'（僅支援 gemini 或 openai_compat）。",
        status_code=400,
    )


def mask_secret_value(raw_value: str) -> str | None:
    """回傳金鑰遮罩字串（僅顯示末 4 碼；短金鑰全遮蔽；空值回傳 None）。"""
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    if len(cleaned) <= 6:
        return "****"
    return f"****{cleaned[-4:]}"


def _redact_secret_from_text(text: str, secret: str) -> str:
    """確保錯誤訊息中絕不出現真實金鑰字樣。"""
    if secret and len(secret) >= 4 and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _is_local_base_url(base_url: str | None) -> bool:
    if not base_url:
        return False
    parsed = urlparse(base_url.strip())
    return (parsed.hostname or "").lower() in _LOCAL_HOSTS


def _local_now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_dotenv_file(path: Path) -> dict[str, str]:
    """即時解析 `.env.secrets`（純標準庫、零依賴，檔案不存在時回傳空字典）。"""
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError:
        return {}

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_LINE_RE.match(line)
        if not match:
            continue
        key, raw_val = match.group(1), match.group(2).strip()
        if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in ("'", '"'):
            val = raw_val[1:-1]
        else:
            # 去除未加引號時的尾段行內註解
            if " #" in raw_val:
                raw_val = raw_val.split(" #", 1)[0].rstrip()
            val = raw_val
        result[key] = val
    return result


@dataclass(frozen=True, slots=True)
class LLMProfile:
    """模型設定檔資料模型（絕不含明文金鑰）。"""

    id: str
    display_name: str
    provider_type: str  # "gemini" | "openai_compat"
    model_id: str
    base_url: str | None
    api_key_ref: str
    thinking_budget: int | None
    thinking_level: str
    service_tier: str
    input_price_per_1m: float
    cached_price_per_1m: float
    output_price_per_1m: float
    thinking_price_per_1m: float
    is_enabled: bool
    created_at: str
    updated_at: str

    def to_dict(self, *, key_configured: bool | None = None, key_masked: str | None = None) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "display_name": self.display_name,
            "provider_type": self.provider_type,
            "model_id": self.model_id,
            "base_url": self.base_url,
            "api_key_ref": self.api_key_ref,
            "thinking_budget": self.thinking_budget,
            "thinking_level": self.thinking_level,
            "service_tier": self.service_tier,
            "input_price_per_1m": self.input_price_per_1m,
            "cached_price_per_1m": self.cached_price_per_1m,
            "output_price_per_1m": self.output_price_per_1m,
            "thinking_price_per_1m": self.thinking_price_per_1m,
            "is_enabled": self.is_enabled,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        if key_configured is not None:
            data["api_key_configured"] = key_configured
            data["api_key_masked"] = key_masked
        return data


@dataclass(frozen=True, slots=True)
class ProfileCreateOrUpdate:
    """新增或更新模型設定檔的輸入荷載。"""

    id: str
    display_name: str
    provider_type: str
    model_id: str
    api_key_ref: str
    base_url: str | None = None
    thinking_budget: int | None = None
    thinking_level: str = "low"
    service_tier: str = "standard"
    input_price_per_1m: float = 0.0
    cached_price_per_1m: float = 0.0
    output_price_per_1m: float = 0.0
    thinking_price_per_1m: float = 0.0
    is_enabled: bool = True


@dataclass(frozen=True, slots=True)
class RoutingEntry:
    """單一功能槽位的路由綁定（含槽位專屬思考程度）。"""

    slot: str
    profile_id: str
    fallback_profile_id: str | None
    thinking_level: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "profile_id": self.profile_id,
            "fallback_profile_id": self.fallback_profile_id,
            "thinking_level": self.thinking_level,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class UsageLogCreate:
    """寫入 `llm_usage_logs` 的單筆紀錄。"""

    slot: str
    feature: str
    profile_id: str
    provider_type: str
    model_id: str
    character_id: str | None = None
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    thinking_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: int = 0
    status: str = "ok"
    error_code: str | None = None
    created_at: str | None = None


def _extract_error_code(exc: BaseException) -> str:
    """從例外物件萃取標準化的短錯誤碼（如 HTTP_404 / HTTP_429 / TIMEOUT），絕不含金鑰。"""
    status = getattr(exc, "status_code", None)
    if status is None and exc.__cause__ is not None:
        status = getattr(exc.__cause__, "status_code", None)
    if status is None and exc.__cause__ is not None:
        status = getattr(exc.__cause__, "code", None)
    if isinstance(status, int) and 100 <= status <= 599:
        return f"HTTP_{status}"

    msg = str(exc).lower()
    if "429" in msg or "resource_exhausted" in msg or "rate limit" in msg or "quota" in msg:
        return "HTTP_429"
    if "404" in msg or "not_found" in msg or "not found" in msg:
        return "HTTP_404"
    if "401" in msg or "unauthorized" in msg or "invalid api key" in msg:
        return "HTTP_401"
    if "403" in msg or "forbidden" in msg:
        return "HTTP_403"
    if "503" in msg or "unavailable" in msg or "high demand" in msg:
        return "HTTP_503"
    if "timeout" in msg or "timed out" in msg:
        return "TIMEOUT"
    return type(exc).__name__.upper()


def _should_trigger_fallback(exc: BaseException, *, service_tier: str = "standard") -> bool:
    """遇到 404（模型不存在）、429（額度／限流）或 503（上游尖峰過載）時觸發槽位回退；
    Flex 彈性層級若遇 TIMEOUT 亦自動觸發回退至標準層。
    """
    code = _extract_error_code(exc)
    if code in ("HTTP_404", "HTTP_429", "HTTP_503"):
        return True
    if service_tier == "flex" and code == "TIMEOUT":
        return True
    return False


class UsageTracker:
    """全站 LLM Token 流水帳寫入與彙總查詢器。"""

    def __init__(self, db: LLMOpsDatabase) -> None:
        self._db: LLMOpsDatabase = db

    async def record(self, entry: UsageLogCreate) -> None:
        """非同步寫入一筆 Token 消耗或錯誤紀錄（異常時記錄警告不中斷主流程）。"""
        created_at = entry.created_at or _local_now_iso()
        status = "error" if entry.status == "error" else "ok"
        try:
            conn = self._db.connection
            await conn.execute(
                """
                INSERT INTO llm_usage_logs (
                    created_at, slot, feature, character_id,
                    profile_id, provider_type, model_id,
                    prompt_tokens, cached_tokens, completion_tokens, thinking_tokens,
                    estimated_cost_usd, latency_ms, status, error_code
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    entry.slot,
                    entry.feature,
                    entry.character_id,
                    entry.profile_id,
                    entry.provider_type,
                    entry.model_id,
                    max(0, int(entry.prompt_tokens)),
                    max(0, int(entry.cached_tokens)),
                    max(0, int(entry.completion_tokens)),
                    max(0, int(entry.thinking_tokens)),
                    float(entry.estimated_cost_usd),
                    max(0, int(entry.latency_ms)),
                    status,
                    entry.error_code,
                ),
            )
            await conn.commit()
        except Exception as exc:
            logger.warning("寫入 llm_usage_logs 失敗（已忽略以保護主流程）：%s", exc)

    @staticmethod
    def _range_start_iso(range_key: str) -> str:
        now = datetime.now().astimezone()
        if range_key == "today":
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        elif range_key == "7d":
            start = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        elif range_key == "30d":
            start = (now - timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            raise LLMOpsError(
                code="INVALID_RANGE",
                message=f"不支援的查詢區間 '{range_key}'（僅支援 today / 7d / 30d）。",
                status_code=400,
            )
        return start.isoformat(timespec="seconds")

    async def get_summary(self, range_key: str = "today") -> dict[str, Any]:
        """彙總指定區間的總 Token、快取命中率、預估費用與依 feature／model_id 分組統計。"""
        since_iso = self._range_start_iso(range_key)
        conn = self._db.connection

        cursor = await conn.execute(
            """
            SELECT
                COUNT(*) AS total_calls,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_calls,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
            FROM llm_usage_logs
            WHERE created_at >= ?
            """,
            (since_iso,),
        )
        totals = await cursor.fetchone()
        total_calls = int(totals["total_calls"] or 0) if totals else 0
        error_calls = int(totals["error_calls"] or 0) if totals else 0
        prompt_tokens = int(totals["prompt_tokens"] or 0) if totals else 0
        cached_tokens = int(totals["cached_tokens"] or 0) if totals else 0
        completion_tokens = int(totals["completion_tokens"] or 0) if totals else 0
        thinking_tokens = int(totals["thinking_tokens"] or 0) if totals else 0
        estimated_cost_usd = float(totals["estimated_cost_usd"] or 0.0) if totals else 0.0
        total_tokens = prompt_tokens + completion_tokens + thinking_tokens
        cache_hit_rate = (cached_tokens / prompt_tokens) if prompt_tokens > 0 else 0.0

        feat_cursor = await conn.execute(
            """
            SELECT
                feature,
                COUNT(*) AS calls,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS errors,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
            FROM llm_usage_logs
            WHERE created_at >= ?
            GROUP BY feature
            ORDER BY (SUM(prompt_tokens) + SUM(completion_tokens) + SUM(thinking_tokens)) DESC, SUM(estimated_cost_usd) DESC
            """,
            (since_iso,),
        )
        by_feature: list[dict[str, Any]] = []
        for row in await feat_cursor.fetchall():
            p = int(row["prompt_tokens"] or 0)
            c = int(row["cached_tokens"] or 0)
            o = int(row["completion_tokens"] or 0)
            t = int(row["thinking_tokens"] or 0)
            by_feature.append(
                {
                    "feature": str(row["feature"]),
                    "calls": int(row["calls"] or 0),
                    "errors": int(row["errors"] or 0),
                    "prompt_tokens": p,
                    "cached_tokens": c,
                    "completion_tokens": o,
                    "thinking_tokens": t,
                    "total_tokens": p + o + t,
                    "estimated_cost_usd": round(float(row["estimated_cost_usd"] or 0.0), 6),
                }
            )

        model_cursor = await conn.execute(
            """
            SELECT
                model_id,
                provider_type,
                COUNT(*) AS calls,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS errors,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
            FROM llm_usage_logs
            WHERE created_at >= ?
            GROUP BY model_id, provider_type
            ORDER BY (SUM(prompt_tokens) + SUM(completion_tokens) + SUM(thinking_tokens)) DESC, SUM(estimated_cost_usd) DESC
            """,
            (since_iso,),
        )
        by_model: list[dict[str, Any]] = []
        for row in await model_cursor.fetchall():
            p = int(row["prompt_tokens"] or 0)
            c = int(row["cached_tokens"] or 0)
            o = int(row["completion_tokens"] or 0)
            t = int(row["thinking_tokens"] or 0)
            by_model.append(
                {
                    "model_id": str(row["model_id"]),
                    "provider_type": str(row["provider_type"]),
                    "calls": int(row["calls"] or 0),
                    "errors": int(row["errors"] or 0),
                    "prompt_tokens": p,
                    "cached_tokens": c,
                    "completion_tokens": o,
                    "thinking_tokens": t,
                    "total_tokens": p + o + t,
                    "estimated_cost_usd": round(float(row["estimated_cost_usd"] or 0.0), 6),
                }
            )

        return {
            "range": range_key,
            "since": since_iso,
            "total_calls": total_calls,
            "error_calls": error_calls,
            "prompt_tokens": prompt_tokens,
            "cached_tokens": cached_tokens,
            "completion_tokens": completion_tokens,
            "thinking_tokens": thinking_tokens,
            "total_tokens": total_tokens,
            "cache_hit_rate": round(cache_hit_rate, 4),
            "estimated_cost_usd": round(estimated_cost_usd, 6),
            "by_feature": by_feature,
            "by_model": by_model,
        }

    async def get_exa_monthly_spend(self, *, now_utc: datetime | None = None) -> dict[str, Any]:
        """以 UTC 月份精準彙總 Exa API 當月真實扣款（`costDollars.total`）。

        Exa 免費額度於每月 1 號 00:00:00 UTC 重置；`llm_usage_logs.created_at`
        可能帶有本地時區偏移（如 `+08:00`），因此 SQL 一律以 SQLite 原生
        `datetime(created_at)` 正規化至 UTC 後再比對，杜絕跨時區月初提前誤判重置。
        """
        utc_now = (
            now_utc.astimezone(timezone.utc)
            if now_utc is not None
            else datetime.now(timezone.utc)
        )
        month_start = utc_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if month_start.month == 12:
            next_month = month_start.replace(year=month_start.year + 1, month=1)
        else:
            next_month = month_start.replace(month=month_start.month + 1)

        month_start_iso = month_start.isoformat()
        next_month_iso = next_month.isoformat()
        conn = self._db.connection
        cursor = await conn.execute(
            """
            SELECT
                COUNT(*) AS total_calls,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS total_spend_usd,
                COALESCE(SUM(CASE WHEN feature = 'exa_trend' THEN estimated_cost_usd ELSE 0.0 END), 0.0) AS trend_spend_usd,
                COALESCE(SUM(CASE WHEN feature = 'exa_search' THEN estimated_cost_usd ELSE 0.0 END), 0.0) AS chat_spend_usd,
                COALESCE(SUM(CASE WHEN feature = 'exa_contents' THEN estimated_cost_usd ELSE 0.0 END), 0.0) AS contents_spend_usd
            FROM llm_usage_logs
            WHERE provider_type = 'exa'
              AND status = 'ok'
              AND datetime(created_at) >= datetime(?)
              AND datetime(created_at) < datetime(?)
            """,
            (month_start_iso, next_month_iso),
        )
        row = await cursor.fetchone()
        return {
            "utc_month": month_start.strftime("%Y-%m"),
            "month_start_utc": month_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "resets_at_utc": next_month.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total_calls": int(row["total_calls"] or 0) if row else 0,
            "total_spend_usd": round(float(row["total_spend_usd"] or 0.0), 6) if row else 0.0,
            "trend_spend_usd": round(float(row["trend_spend_usd"] or 0.0), 6) if row else 0.0,
            "chat_spend_usd": round(float(row["chat_spend_usd"] or 0.0), 6) if row else 0.0,
            "contents_spend_usd": round(float(row["contents_spend_usd"] or 0.0), 6) if row else 0.0,
        }

    async def get_logs(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        feature: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """分頁查詢近期 LLM 呼叫流水帳。"""
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        clauses: list[str] = []
        params: list[Any] = []
        if feature and feature.strip():
            clauses.append("feature = ?")
            params.append(feature.strip())
        if status and status.strip():
            cleaned_status = status.strip().lower()
            if cleaned_status not in ("ok", "error"):
                raise LLMOpsError(
                    code="INVALID_STATUS",
                    message="status 篩選僅支援 ok 或 error。",
                    status_code=400,
                )
            clauses.append("status = ?")
            params.append(cleaned_status)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([safe_limit, safe_offset])
        cursor = await self._db.connection.execute(
            f"""
            SELECT
                id, created_at, slot, feature, character_id,
                profile_id, provider_type, model_id,
                prompt_tokens, cached_tokens, completion_tokens, thinking_tokens,
                estimated_cost_usd, latency_ms, status, error_code
            FROM llm_usage_logs
            {where_sql}
            ORDER BY id DESC
            LIMIT ? OFFSET ?
            """,
            params,
        )
        rows = await cursor.fetchall()
        return [
            {
                "id": int(r["id"]),
                "created_at": str(r["created_at"]),
                "slot": str(r["slot"]),
                "feature": str(r["feature"]),
                "character_id": r["character_id"],
                "profile_id": str(r["profile_id"]),
                "provider_type": str(r["provider_type"]),
                "model_id": str(r["model_id"]),
                "prompt_tokens": int(r["prompt_tokens"] or 0),
                "cached_tokens": int(r["cached_tokens"] or 0),
                "completion_tokens": int(r["completion_tokens"] or 0),
                "thinking_tokens": int(r["thinking_tokens"] or 0),
                "estimated_cost_usd": round(float(r["estimated_cost_usd"] or 0.0), 6),
                "latency_ms": int(r["latency_ms"] or 0),
                "status": str(r["status"]),
                "error_code": r["error_code"],
            }
            for r in rows
        ]


@dataclass(slots=True)
class _ManagedProvider:
    """受引用計數保護的底層 Provider 實例，支援原子熱切換與安全延遲釋放。"""

    profile: LLMProfile
    provider: BaseLLMProvider
    fingerprint: str
    active_calls: int = 0
    retired: bool = False
    closed: bool = False

    def acquire(self) -> None:
        self.active_calls += 1

    async def release(self) -> None:
        self.active_calls = max(0, self.active_calls - 1)
        if self.retired and self.active_calls == 0 and not self.closed:
            self.closed = True
            await self.provider.aclose()

    async def retire(self) -> None:
        self.retired = True
        if self.active_calls == 0 and not self.closed:
            self.closed = True
            await self.provider.aclose()


@dataclass(frozen=True, slots=True)
class _RouterSnapshot:
    """不可變路由快照（供 `router.reload()` 單步原子替換）。"""

    profiles: dict[str, LLMProfile] = field(default_factory=dict)
    routing: dict[str, RoutingEntry] = field(default_factory=dict)
    managed: dict[str, _ManagedProvider] = field(default_factory=dict)


class TrackedLLMProvider(BaseLLMProvider):
    """包裝底層 Provider 以自動計時、記錄 Token 用量並於 404/429 自動回退。"""

    def __init__(
        self,
        *,
        slot: str,
        primary: LLMProfile,
        primary_provider: BaseLLMProvider,
        tracker: UsageTracker,
        fallback: LLMProfile | None = None,
        fallback_provider: BaseLLMProvider | None = None,
        slot_thinking_level: str = "low",
    ) -> None:
        self._slot = slot
        self._primary = primary
        self._primary_provider = primary_provider
        self._tracker = tracker
        self._fallback = fallback
        self._fallback_provider = fallback_provider
        self._slot_thinking_level = slot_thinking_level

    def _apply_slot_thinking_level(
        self,
        options: LLMGenerateOptions | None,
    ) -> LLMGenerateOptions | None:
        """將功能槽位的 `thinking_level` 套用至呼叫參數。

        若呼叫端已顯式指定 `thinking_budget` 或 `thinking_level`（例如背景管線強制
        `thinking_budget=0`），則保留程式碼層級覆寫；否則統一由槽位設定驅動。
        """
        if options is not None and (
            options.thinking_budget is not None or options.thinking_level is not None
        ):
            return options
        if options is None:
            return LLMGenerateOptions(thinking_level=self._slot_thinking_level)
        return replace(options, thinking_level=self._slot_thinking_level)

    @property
    def provider_name(self) -> str:
        return self._primary_provider.provider_name

    @property
    def model_name(self) -> str:
        return self._primary_provider.model_name

    @property
    def service_tier(self) -> str:
        return str(getattr(self._primary_provider, "service_tier", "standard") or "standard")

    def _resolve_context(self) -> tuple[str, str, str | None]:
        ctx = current_usage_context.get()
        if ctx is not None:
            return ctx.slot or self._slot, ctx.feature or self._slot, ctx.character_id
        return self._slot, self._slot, None

    async def _record_ok(
        self,
        profile: LLMProfile,
        usage: UsageInfo | None,
        latency_ms: int,
    ) -> None:
        slot, feature, character_id = self._resolve_context()
        effective_usage = usage or UsageInfo()
        cost = calculate_cost_usd(
            effective_usage,
            profile.input_price_per_1m,
            profile.cached_price_per_1m,
            profile.output_price_per_1m,
            profile.thinking_price_per_1m,
        )
        await self._tracker.record(
            UsageLogCreate(
                slot=slot,
                feature=feature,
                character_id=character_id,
                profile_id=profile.id,
                provider_type=profile.provider_type,
                model_id=profile.model_id,
                prompt_tokens=effective_usage.prompt_tokens,
                cached_tokens=effective_usage.cached_tokens,
                completion_tokens=effective_usage.completion_tokens,
                thinking_tokens=effective_usage.thinking_tokens,
                estimated_cost_usd=cost,
                latency_ms=latency_ms,
                status="ok",
                error_code=None,
            )
        )

    async def _record_error(
        self,
        profile: LLMProfile,
        latency_ms: int,
        exc: BaseException,
    ) -> None:
        slot, feature, character_id = self._resolve_context()
        await self._tracker.record(
            UsageLogCreate(
                slot=slot,
                feature=feature,
                character_id=character_id,
                profile_id=profile.id,
                provider_type=profile.provider_type,
                model_id=profile.model_id,
                latency_ms=latency_ms,
                status="error",
                error_code=_extract_error_code(exc),
            )
        )

    async def generate_with_usage(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> tuple[str, UsageInfo | None]:
        effective_options = self._apply_slot_thinking_level(options)
        started = time.perf_counter()
        try:
            text, usage = await self._primary_provider.generate_with_usage(
                messages,
                system_instruction=system_instruction,
                options=effective_options,
            )
            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            await self._record_ok(self._primary, usage, elapsed_ms)
            return text, usage
        except Exception as exc:
            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            await self._record_error(self._primary, elapsed_ms, exc)
            if (
                self._fallback is not None
                and self._fallback_provider is not None
                and _should_trigger_fallback(exc, service_tier=self._primary.service_tier)
            ):
                logger.warning(
                    "槽位 '%s' 主模型 '%s' 發生 %s，自動回退至 '%s'",
                    self._slot,
                    self._primary.id,
                    _extract_error_code(exc),
                    self._fallback.id,
                )
                fb_started = time.perf_counter()
                try:
                    text, usage = await self._fallback_provider.generate_with_usage(
                        messages,
                        system_instruction=system_instruction,
                        options=effective_options,
                    )
                    fb_elapsed_ms = int(round((time.perf_counter() - fb_started) * 1000))
                    await self._record_ok(self._fallback, usage, fb_elapsed_ms)
                    return text, usage
                except Exception as fb_exc:
                    fb_elapsed_ms = int(round((time.perf_counter() - fb_started) * 1000))
                    await self._record_error(self._fallback, fb_elapsed_ms, fb_exc)
                    raise
            raise

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        text, _ = await self.generate_with_usage(
            messages,
            system_instruction=system_instruction,
            options=options,
        )
        return text

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        effective_options = self._apply_slot_thinking_level(options)
        started = time.perf_counter()
        last_usage: UsageInfo | None = None
        emitted_any = False
        try:
            async for event in self._primary_provider.stream_events(
                messages,
                system_instruction=system_instruction,
                options=effective_options,
            ):
                if event.kind == "usage":
                    if event.usage is not None:
                        last_usage = event.usage
                    continue
                emitted_any = True
                yield event
            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            await self._record_ok(self._primary, last_usage, elapsed_ms)
            return
        except Exception as exc:
            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            await self._record_error(self._primary, elapsed_ms, exc)
            if (
                not emitted_any
                and self._fallback is not None
                and self._fallback_provider is not None
                and _should_trigger_fallback(exc, service_tier=self._primary.service_tier)
            ):
                logger.warning(
                    "槽位 '%s' 串流主模型 '%s' 發生 %s，自動回退至 '%s'",
                    self._slot,
                    self._primary.id,
                    _extract_error_code(exc),
                    self._fallback.id,
                )
                fb_started = time.perf_counter()
                fb_usage: UsageInfo | None = None
                try:
                    async for event in self._fallback_provider.stream_events(
                        messages,
                        system_instruction=system_instruction,
                        options=effective_options,
                    ):
                        if event.kind == "usage":
                            if event.usage is not None:
                                fb_usage = event.usage
                            continue
                        yield event
                    fb_elapsed_ms = int(round((time.perf_counter() - fb_started) * 1000))
                    await self._record_ok(self._fallback, fb_usage, fb_elapsed_ms)
                    return
                except Exception as fb_exc:
                    fb_elapsed_ms = int(round((time.perf_counter() - fb_started) * 1000))
                    await self._record_error(self._fallback, fb_elapsed_ms, fb_exc)
                    raise
            raise

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        async for event in self.stream_events(
            messages,
            system_instruction=system_instruction,
            options=options,
        ):
            if event.kind == "text_delta" and event.text:
                yield event.text


class RoutedLLMProvider(BaseLLMProvider):
    """面向功能槽位的動態熱切換代理（每次呼叫即時取用最新快照並保護進行中串流）。"""

    def __init__(self, router: LLMRouter, slot: str) -> None:
        if slot not in VALID_LLM_SLOTS:
            raise ValueError(f"不支援的 LLM 槽位：{slot}")
        self._router = router
        self._slot = slot

    @property
    def slot(self) -> str:
        return self._slot

    @property
    def provider_name(self) -> str:
        profile = self._router.get_slot_profile(self._slot)
        if profile is None:
            return "unconfigured"
        return "openai_compatible" if profile.provider_type == "openai_compat" else profile.provider_type

    @property
    def model_name(self) -> str:
        profile = self._router.get_slot_profile(self._slot)
        return profile.model_id if profile is not None else "unconfigured"

    @property
    def service_tier(self) -> str:
        profile = self._router.get_slot_profile(self._slot)
        return profile.service_tier if profile is not None else "standard"

    async def generate_with_usage(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> tuple[str, UsageInfo | None]:
        primary_entry, fallback_entry, slot_tl = self._router._acquire_slot_entries(self._slot)
        try:
            tracked = TrackedLLMProvider(
                slot=self._slot,
                primary=primary_entry.profile,
                primary_provider=primary_entry.provider,
                tracker=self._router.tracker,
                fallback=fallback_entry.profile if fallback_entry else None,
                fallback_provider=fallback_entry.provider if fallback_entry else None,
                slot_thinking_level=slot_tl,
            )
            return await tracked.generate_with_usage(
                messages,
                system_instruction=system_instruction,
                options=options,
            )
        finally:
            await primary_entry.release()
            if fallback_entry is not None:
                await fallback_entry.release()

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        text, _ = await self.generate_with_usage(
            messages,
            system_instruction=system_instruction,
            options=options,
        )
        return text

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        primary_entry, fallback_entry, slot_tl = self._router._acquire_slot_entries(self._slot)
        try:
            tracked = TrackedLLMProvider(
                slot=self._slot,
                primary=primary_entry.profile,
                primary_provider=primary_entry.provider,
                tracker=self._router.tracker,
                fallback=fallback_entry.profile if fallback_entry else None,
                fallback_provider=fallback_entry.provider if fallback_entry else None,
                slot_thinking_level=slot_tl,
            )
            async for event in tracked.stream_events(
                messages,
                system_instruction=system_instruction,
                options=options,
            ):
                yield event
        finally:
            await primary_entry.release()
            if fallback_entry is not None:
                await fallback_entry.release()

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        async for event in self.stream_events(
            messages,
            system_instruction=system_instruction,
            options=options,
        ):
            if event.kind == "text_delta" and event.text:
                yield event.text


ProviderBuilder = Callable[[LLMProfile, str], BaseLLMProvider]


class LLMRouter:
    """全站模型設定檔管理、即時金鑰解析、原子熱切換與槽位路由中心。"""

    def __init__(
        self,
        *,
        db: LLMOpsDatabase,
        settings: Settings,
        secrets_path: Path | None = None,
        provider_builder: ProviderBuilder | None = None,
    ) -> None:
        self._db: LLMOpsDatabase = db
        self._settings: Settings = settings
        self._secrets_path: Path = (
            Path(secrets_path).resolve()
            if secrets_path is not None
            else (settings.project_root / ".env.secrets").resolve()
        )
        self._provider_builder: ProviderBuilder | None = provider_builder
        self._tracker: UsageTracker = UsageTracker(db)
        self._snapshot: _RouterSnapshot = _RouterSnapshot()
        self._reload_lock: asyncio.Lock = asyncio.Lock()
        self._proxies: dict[str, RoutedLLMProvider] = {
            slot: RoutedLLMProvider(self, slot) for slot in VALID_LLM_SLOTS
        }

    @property
    def database(self) -> LLMOpsDatabase:
        return self._db

    @property
    def tracker(self) -> UsageTracker:
        return self._tracker

    @property
    def secrets_path(self) -> Path:
        return self._secrets_path

    # ------------------------------------------------------------------
    # 即時金鑰解析（免重啟生效，絕不暴露明文）
    # ------------------------------------------------------------------

    def _read_secrets_map(self) -> dict[str, str]:
        """即時讀取 `.env.secrets` 檔案（搭配 `os.environ` 與 `Settings` 回退）。"""
        file_map = parse_dotenv_file(self._secrets_path)
        return file_map

    def resolve_api_key(self, api_key_ref: str) -> str:
        """依環境變數名稱即時取得金鑰值（優先 `.env.secrets` → `os.environ` → `Settings`）。"""
        ref = api_key_ref.strip()
        if not ref:
            return ""
        file_map = self._read_secrets_map()
        if ref in file_map and file_map[ref].strip():
            return file_map[ref].strip()
        env_val = os.environ.get(ref, "").strip()
        if env_val:
            return env_val
        # 向下相容測試中直接傳入 Settings(gemini_api_key=...) 而未寫檔的情境
        if ref == "GEMINI_API_KEY" and self._settings.gemini_api_key.strip():
            return self._settings.gemini_api_key.strip()
        if ref == "OPENAI_API_KEY" and self._settings.openai_api_key.strip():
            return self._settings.openai_api_key.strip()
        return ""

    def list_available_key_refs(self) -> list[dict[str, Any]]:
        """即時掃描 `.env.secrets` 與環境變數，僅回傳變數名、設定狀態與末 4 碼遮罩。"""
        file_map = self._read_secrets_map()
        candidate_names: set[str] = {"GEMINI_API_KEY", "OPENAI_API_KEY"}
        for key in file_map:
            if key not in _NON_LLM_SECRET_NAMES:
                candidate_names.add(key)
        for key in os.environ:
            if key not in _NON_LLM_SECRET_NAMES and key.endswith("_API_KEY"):
                candidate_names.add(key)

        items: list[dict[str, Any]] = []
        for name in sorted(candidate_names):
            val = self.resolve_api_key(name)
            items.append(
                {
                    "name": name,
                    "configured": bool(val),
                    "masked": mask_secret_value(val),
                }
            )
        return items

    # ------------------------------------------------------------------
    # 初始化與預設 .env 匯入
    # ------------------------------------------------------------------

    async def initialize(self) -> None:
        """連線資料庫、空庫時自動自 `.env` 匯入預設 Profile、回填官方定價、修正不支援 off 之槽位與歷史零元費用，並載入初始快照。"""
        await self._db.connect()
        await self._seed_defaults_if_empty()
        await self._backfill_zero_priced_profiles()
        await self._sanitize_unsupported_off_thinking()
        await self.reload()
        await self.recalculate_zero_cost_logs()

    @staticmethod
    def _model_disallows_off_thinking(provider_type: str, model_id: str) -> bool:
        """判斷模型是否不支援 `off`（`ThinkingLevel.MINIMAL`），例如 Gemini 3.8 / 4 系列（非 flash-lite）。"""
        if provider_type != "gemini":
            return False
        m = model_id.strip().lower()
        if m.startswith("models/"):
            m = m[7:]
        if not (m.startswith("gemini-3") or m.startswith("gemini-4")):
            return False
        return "flash-lite" not in m

    async def _sanitize_unsupported_off_thinking(self) -> None:
        """將既有資料庫中不支援 `off` 的 Gemini 3.x/4.x 設定檔與路由槽位自動修正為 `low`，避免 400 INVALID_ARGUMENT。"""
        conn = self._db.connection
        cur = await conn.execute("SELECT id, provider_type, model_id, thinking_level FROM llm_profiles")
        prof_rows = await cur.fetchall()
        disallowed_pids: set[str] = set()
        now = _local_now_iso()
        changed = False
        for r in prof_rows:
            pid = str(r["id"])
            if self._model_disallows_off_thinking(str(r["provider_type"]), str(r["model_id"])):
                disallowed_pids.add(pid)
                if str(r["thinking_level"] or "").strip().lower() == "off":
                    await conn.execute(
                        "UPDATE llm_profiles SET thinking_level = 'low', updated_at = ? WHERE id = ?",
                        (now, pid),
                    )
                    changed = True

        if disallowed_pids:
            rcur = await conn.execute("SELECT slot, profile_id, thinking_level FROM llm_routing")
            for rr in await rcur.fetchall():
                if (
                    str(rr["profile_id"]) in disallowed_pids
                    and str(rr["thinking_level"] or "").strip().lower() == "off"
                ):
                    await conn.execute(
                        "UPDATE llm_routing SET thinking_level = 'low', updated_at = ? WHERE slot = ?",
                        (now, str(rr["slot"])),
                    )
                    changed = True
        if changed:
            await conn.commit()

    async def recalculate_zero_cost_logs(self, *, profile_id: str | None = None) -> int:
        """重算既有 `estimated_cost_usd = 0` 且有實際 Token 消耗的歷史呼叫紀錄。

        優先採用目前 `llm_profiles` 對應 `profile_id` 的單價；若該 Profile 不存在或單價為 0，
        則回退比對內建官方定價表（`lookup_model_pricing`）。絕不覆寫原本已是非零的歷史費用。
        """
        conn = self._db.connection
        if profile_id:
            cursor = await conn.execute(
                """
                SELECT id, profile_id, model_id, prompt_tokens, cached_tokens, completion_tokens, thinking_tokens
                FROM llm_usage_logs
                WHERE status = 'ok'
                  AND estimated_cost_usd = 0
                  AND profile_id = ?
                  AND (prompt_tokens > 0 OR completion_tokens > 0 OR thinking_tokens > 0)
                """,
                (profile_id,),
            )
        else:
            cursor = await conn.execute(
                """
                SELECT id, profile_id, model_id, prompt_tokens, cached_tokens, completion_tokens, thinking_tokens
                FROM llm_usage_logs
                WHERE status = 'ok'
                  AND estimated_cost_usd = 0
                  AND (prompt_tokens > 0 OR completion_tokens > 0 OR thinking_tokens > 0)
                """
            )
        rows = await cursor.fetchall()
        if not rows:
            return 0

        profiles = self._snapshot.profiles
        updates: list[tuple[float, int]] = []
        for row in rows:
            pid = str(row["profile_id"])
            mid = str(row["model_id"])
            prof = profiles.get(pid)
            in_p = ca_p = out_p = th_p = 0.0
            if prof is not None and (
                prof.input_price_per_1m > 0
                or prof.cached_price_per_1m > 0
                or prof.output_price_per_1m > 0
                or prof.thinking_price_per_1m > 0
            ):
                in_p = prof.input_price_per_1m
                ca_p = prof.cached_price_per_1m
                out_p = prof.output_price_per_1m
                th_p = prof.thinking_price_per_1m
            else:
                matched = lookup_model_pricing(mid, service_tier=prof.service_tier if prof else "standard")
                if matched is not None:
                    in_p = float(matched["input_price_per_1m"])
                    ca_p = float(matched["cached_price_per_1m"])
                    out_p = float(matched["output_price_per_1m"])
                    th_p = float(matched["thinking_price_per_1m"])
            if in_p == 0 and ca_p == 0 and out_p == 0 and th_p == 0:
                continue

            usage = UsageInfo(
                prompt_tokens=int(row["prompt_tokens"] or 0),
                cached_tokens=int(row["cached_tokens"] or 0),
                completion_tokens=int(row["completion_tokens"] or 0),
                thinking_tokens=int(row["thinking_tokens"] or 0),
            )
            cost = calculate_cost_usd(usage, in_p, ca_p, out_p, th_p)
            if cost > 0:
                updates.append((cost, int(row["id"])))

        if updates:
            await conn.executemany(
                "UPDATE llm_usage_logs SET estimated_cost_usd = ? WHERE id = ?",
                updates,
            )
            await conn.commit()
            logger.info("已重算並回補 %d 筆歷史零元 LLM 呼叫之預估費用", len(updates))
        return len(updates)

    async def _backfill_zero_priced_profiles(self) -> int:
        """啟動遷移補齊：若既有 Profile 四項單價皆為 0 且命中內建官方價格表，自動回填單價。

        已有任何自訂非零單價者絕不覆寫。
        """
        conn = self._db.connection
        cursor = await conn.execute(
            """
            SELECT id, model_id, service_tier
            FROM llm_profiles
            WHERE input_price_per_1m = 0
              AND cached_price_per_1m = 0
              AND output_price_per_1m = 0
              AND thinking_price_per_1m = 0
            """
        )
        rows = await cursor.fetchall()
        updated_count = 0
        now = _local_now_iso()
        for row in rows:
            pid = str(row["id"])
            model_id = str(row["model_id"])
            tier = str(row["service_tier"] or "standard").strip().lower()
            if tier not in VALID_SERVICE_TIERS:
                tier = "standard"
            matched = lookup_model_pricing(model_id, service_tier=tier)
            if matched is None:
                continue
            await conn.execute(
                """
                UPDATE llm_profiles
                SET input_price_per_1m = ?,
                    cached_price_per_1m = ?,
                    output_price_per_1m = ?,
                    thinking_price_per_1m = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    matched["input_price_per_1m"],
                    matched["cached_price_per_1m"],
                    matched["output_price_per_1m"],
                    matched["thinking_price_per_1m"],
                    now,
                    pid,
                ),
            )
            updated_count += 1
        if updated_count > 0:
            await conn.commit()
            logger.info("已自動回填 %d 筆 $0 模型設定檔之官方參考單價", updated_count)
        return updated_count

    async def _seed_defaults_if_empty(self) -> None:
        conn = self._db.connection
        cursor = await conn.execute("SELECT COUNT(*) AS cnt FROM llm_profiles")
        row = await cursor.fetchone()
        if row is not None and int(row["cnt"] or 0) > 0:
            return

        now = _local_now_iso()
        provider_type = normalize_provider_type(self._settings.llm_provider)

        if provider_type == "gemini":
            main_id = "gemini-main"
            bg_id = "gemini-bg"
            main_model = self._settings.gemini_model.strip() or "gemini-3.8-flash"
            bg_model = self._settings.gemini_bg_model.strip() or main_model
            main_profile = (
                main_id,
                "Gemini 主模型（預設）",
                "gemini",
                main_model,
                None,
                "GEMINI_API_KEY",
                self._settings.gemini_thinking_budget,
                0.0,
                0.0,
                0.0,
                1,
                now,
                now,
            )
            bg_profile = (
                bg_id,
                "Gemini 背景模型（預設）",
                "gemini",
                bg_model,
                None,
                "GEMINI_API_KEY",
                0,
                0.0,
                0.0,
                0.0,
                1,
                now,
                now,
            )
        else:
            main_id = "openai-main"
            bg_id = "openai-bg"
            main_model = self._settings.openai_model.strip() or "gpt-4o-mini"
            bg_model = self._settings.openai_bg_model.strip() or main_model
            base_url = self._settings.openai_base_url.strip() or "https://api.openai.com/v1"
            main_profile = (
                main_id,
                "OpenAI 相容主模型（預設）",
                "openai_compat",
                main_model,
                base_url,
                "OPENAI_API_KEY",
                None,
                0.0,
                0.0,
                0.0,
                1,
                now,
                now,
            )
            bg_profile = (
                bg_id,
                "OpenAI 相容背景模型（預設）",
                "openai_compat",
                bg_model,
                base_url,
                "OPENAI_API_KEY",
                None,
                0.0,
                0.0,
                0.0,
                1,
                now,
                now,
            )

        await conn.executemany(
            """
            INSERT INTO llm_profiles (
                id, display_name, provider_type, model_id, base_url, api_key_ref,
                thinking_budget, input_price_per_1m, cached_price_per_1m, output_price_per_1m,
                is_enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [main_profile, bg_profile],
        )

        default_routes = [
            ("main_chat", main_id, None, now),
            ("background", bg_id, main_id, now),
            ("web_search", bg_id, main_id, now),
            ("agent", main_id, bg_id, now),
            ("translation", bg_id, main_id, now),
        ]
        await conn.executemany(
            """
            INSERT INTO llm_routing (slot, profile_id, fallback_profile_id, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            default_routes,
        )
        await conn.commit()

    # ------------------------------------------------------------------
    # Provider 實例建構與原子熱切換
    # ------------------------------------------------------------------

    def _compute_fingerprint(self, profile: LLMProfile, api_key: str) -> str:
        key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16] if api_key else ""
        raw = "|".join(
            [
                profile.provider_type,
                profile.model_id,
                profile.base_url or "",
                profile.api_key_ref,
                profile.service_tier,
                key_hash,
            ]
        )
        return raw

    def _build_provider_instance(self, profile: LLMProfile, api_key: str) -> BaseLLMProvider:
        if self._provider_builder is not None:
            return self._provider_builder(profile, api_key)

        if profile.provider_type == "gemini":
            if not api_key:
                raise LLMProviderError(
                    f"模型 '{profile.id}' 參考的金鑰變數 '{profile.api_key_ref}' 尚未設定（請檢查 .env.secrets）"
                )
            # Profile 可設基礎 thinking_level（當槽位選 default 時生效）；槽位有具體設定時優先覆寫
            return GeminiProvider(
                api_key=api_key,
                model=profile.model_id,
                default_temperature=self._settings.llm_temperature,
                thinking_budget=None,
                thinking_level=profile.thinking_level,
                service_tier=profile.service_tier,
            )

        if profile.provider_type == "openai_compat":
            base_url = (profile.base_url or "https://api.openai.com/v1").strip()
            if not api_key and not _is_local_base_url(base_url):
                raise LLMProviderError(
                    f"模型 '{profile.id}' 參考的金鑰變數 '{profile.api_key_ref}' 尚未設定（請檢查 .env.secrets）"
                )
            return OpenAICompatibleProvider(
                api_key=api_key or "local-no-key",
                base_url=base_url,
                model=profile.model_id,
                default_temperature=self._settings.llm_temperature,
                supports_image=self._settings.openai_supports_image,
                supports_audio=self._settings.openai_supports_audio,
                thinking_level=profile.thinking_level,
                service_tier=profile.service_tier,
            )

        raise LLMProviderError(f"不支援的供應商類型：{profile.provider_type}")

    async def reload(self) -> None:
        """從 `llm_ops.db` 重新載入設定並原子替換快照，不中斷進行中串流並安全釋放舊連線。"""
        async with self._reload_lock:
            profiles = await self._load_profiles_from_db()
            routing = await self._load_routing_from_db()

            old_snapshot = self._snapshot
            new_managed: dict[str, _ManagedProvider] = {}
            reused_ids: set[str] = set()

            for pid, profile in profiles.items():
                if not profile.is_enabled:
                    continue
                api_key = self.resolve_api_key(profile.api_key_ref)
                fp = self._compute_fingerprint(profile, api_key)

                # 若既有實例設定與金鑰指紋完全相同，直接沿用避免無謂重建連線池
                old_entry = old_snapshot.managed.get(pid)
                if old_entry is not None and old_entry.fingerprint == fp and not old_entry.retired:
                    old_entry.profile = profile
                    new_managed[pid] = old_entry
                    reused_ids.add(pid)
                    continue

                try:
                    provider = self._build_provider_instance(profile, api_key)
                except LLMProviderError:
                    # 尚未設定金鑰的 Profile 允許存在於 DB，實際被呼叫時才報錯
                    continue

                new_managed[pid] = _ManagedProvider(
                    profile=profile,
                    provider=provider,
                    fingerprint=fp,
                )

            # 單一步驟原子替換快照
            self._snapshot = _RouterSnapshot(
                profiles=profiles,
                routing=routing,
                managed=new_managed,
            )

            # 標記淘汰不再使用的舊 Provider，無進行中請求者立即釋放，有串流者待結束時釋放
            for pid, old_entry in old_snapshot.managed.items():
                if pid not in reused_ids:
                    await old_entry.retire()

    async def close(self) -> None:
        """關閉所有受管 Provider 連線與資料庫連線。"""
        old_snapshot = self._snapshot
        self._snapshot = _RouterSnapshot()
        for entry in old_snapshot.managed.values():
            await entry.retire()
        await self._db.close()

    # ------------------------------------------------------------------
    # 槽位查詢與代理取得
    # ------------------------------------------------------------------

    def get_provider(self, slot: str) -> BaseLLMProvider:
        """取得指定功能槽位的動態熱切換代理（`RoutedLLMProvider`）。"""
        if slot not in self._proxies:
            raise ValueError(f"不支援的 LLM 槽位：{slot}")
        return self._proxies[slot]

    def get_slot_profile(self, slot: str) -> LLMProfile | None:
        """查詢指定槽位目前綁定的主模型設定檔。"""
        snap = self._snapshot
        route = snap.routing.get(slot)
        if route is None:
            return None
        return snap.profiles.get(route.profile_id)

    def resolve_slot_profiles(self, slot: str) -> tuple[LLMProfile | None, LLMProfile | None]:
        """查詢指定槽位目前綁定的 `(主模型, 回退模型)`（供整理層與工具使用）。"""
        snap = self._snapshot
        route = snap.routing.get(slot)
        if route is None:
            return None, None
        primary = snap.profiles.get(route.profile_id)
        fallback = snap.profiles.get(route.fallback_profile_id) if route.fallback_profile_id else None
        return primary, fallback

    def resolve_gemini_grounding_profiles(
        self,
        *,
        preferred_profile_id: str | None = None,
    ) -> tuple[LLMProfile | None, LLMProfile | None, str]:
        """獨立解析可供 Gemini Google Search Grounding / URL Context 備援使用的
        `(主 Gemini Profile, 備援 Gemini Profile, api_key)`。

        與 `web_search` 整理槽位完全解耦：即使使用者把 `web_search` 槽位熱切換為
        DeepSeek / OpenAI-compat 模型，本方法仍能正確找出可用的 Gemini 設定檔與金鑰。
        """
        snap = self._snapshot
        candidates: list[tuple[LLMProfile, str]] = []
        seen_ids: set[str] = set()

        def _try_add(prof: LLMProfile | None) -> None:
            if prof is None or prof.id in seen_ids:
                return
            if not prof.is_enabled or prof.provider_type != "gemini":
                return
            key = self.resolve_api_key(prof.api_key_ref)
            if not key:
                return
            seen_ids.add(prof.id)
            candidates.append((prof, key))

        # 1. 最高優先：明確指定的備援設定檔 ID（例如 WEB_SEARCH_GROUNDING_PROFILE_ID）
        pref_id = (preferred_profile_id or "").strip()
        if pref_id:
            _try_add(snap.profiles.get(pref_id))

        # 2. 次優先：若 web_search 槽位主／備模型剛好是 Gemini，優先沿用
        ws_primary, ws_fallback = self.resolve_slot_profiles("web_search")
        _try_add(ws_primary)
        _try_add(ws_fallback)

        # 3. 獨立掃描所有已啟用且有有效金鑰的 Gemini 設定檔（偏好 flash-lite > flash > 其他）
        def _gemini_priority(prof: LLMProfile) -> tuple[int, str]:
            mid = prof.model_id.lower()
            if "flash-lite" in mid:
                return (0, prof.id)
            if "flash" in mid:
                return (1, prof.id)
            return (2, prof.id)

        other_geminis = sorted(
            (p for p in snap.profiles.values() if p.is_enabled and p.provider_type == "gemini"),
            key=_gemini_priority,
        )
        for prof in other_geminis:
            _try_add(prof)

        if not candidates:
            return None, None, ""

        primary_prof, primary_key = candidates[0]
        fallback_prof: LLMProfile | None = None
        for prof, _key in candidates[1:]:
            if prof.model_id != primary_prof.model_id:
                fallback_prof = prof
                break
        return primary_prof, fallback_prof, primary_key

    def _acquire_slot_entries(self, slot: str) -> tuple[_ManagedProvider, _ManagedProvider | None, str]:
        """原子讀取快照並遞增引用計數，同時回傳該槽位專屬思考程度 `thinking_level`。"""
        snap = self._snapshot
        route = snap.routing.get(slot)
        if route is None:
            raise LLMProviderError(f"槽位 '{slot}' 尚未綁定任何模型設定檔。")

        primary = snap.managed.get(route.profile_id)
        if primary is None:
            prof = snap.profiles.get(route.profile_id)
            if prof is None:
                raise LLMProviderError(f"槽位 '{slot}' 綁定的模型 '{route.profile_id}' 不存在。")
            if not prof.is_enabled:
                raise LLMProviderError(f"槽位 '{slot}' 綁定的模型 '{prof.id}' 目前已停用。")
            raise LLMProviderError(
                f"模型 '{prof.id}' 參考的金鑰變數 '{prof.api_key_ref}' 尚未設定（請檢查 .env.secrets）。"
            )

        fallback = (
            snap.managed.get(route.fallback_profile_id)
            if route.fallback_profile_id
            else None
        )
        primary.acquire()
        if fallback is not None:
            fallback.acquire()
        return primary, fallback, route.thinking_level

    # ------------------------------------------------------------------
    # Profiles / Routing CRUD 與連線測試
    # ------------------------------------------------------------------

    async def _load_profiles_from_db(self) -> dict[str, LLMProfile]:
        cursor = await self._db.connection.execute(
            """
            SELECT
                id, display_name, provider_type, model_id, base_url, api_key_ref,
                thinking_budget, thinking_level, service_tier,
                input_price_per_1m, cached_price_per_1m, output_price_per_1m, thinking_price_per_1m,
                is_enabled, created_at, updated_at
            FROM llm_profiles
            ORDER BY created_at ASC, id ASC
            """
        )
        rows = await cursor.fetchall()
        profiles: dict[str, LLMProfile] = {}
        for row in rows:
            pid = str(row["id"])
            raw_tl = str(row["thinking_level"] or "default").strip().lower()
            tl = raw_tl if raw_tl in VALID_THINKING_LEVELS else "default"
            raw_tier = str(row["service_tier"] or "standard").strip().lower()
            tier = raw_tier if raw_tier in VALID_SERVICE_TIERS else "standard"
            profiles[pid] = LLMProfile(
                id=pid,
                display_name=str(row["display_name"]),
                provider_type=str(row["provider_type"]),
                model_id=str(row["model_id"]),
                base_url=str(row["base_url"]) if row["base_url"] is not None else None,
                api_key_ref=str(row["api_key_ref"]),
                thinking_budget=int(row["thinking_budget"]) if row["thinking_budget"] is not None else None,
                thinking_level=tl,
                service_tier=tier,
                input_price_per_1m=float(row["input_price_per_1m"] or 0.0),
                cached_price_per_1m=float(row["cached_price_per_1m"] or 0.0),
                output_price_per_1m=float(row["output_price_per_1m"] or 0.0),
                thinking_price_per_1m=float(row["thinking_price_per_1m"] or 0.0),
                is_enabled=bool(row["is_enabled"]),
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
            )
        return profiles

    async def _load_routing_from_db(self) -> dict[str, RoutingEntry]:
        cursor = await self._db.connection.execute(
            "SELECT slot, profile_id, fallback_profile_id, thinking_level, updated_at FROM llm_routing"
        )
        rows = await cursor.fetchall()
        out: dict[str, RoutingEntry] = {}
        for r in rows:
            raw_tl = str(r["thinking_level"] or "low").strip().lower()
            tl = raw_tl if raw_tl in VALID_THINKING_LEVELS else "low"
            out[str(r["slot"])] = RoutingEntry(
                slot=str(r["slot"]),
                profile_id=str(r["profile_id"]),
                fallback_profile_id=str(r["fallback_profile_id"]) if r["fallback_profile_id"] else None,
                thinking_level=tl,
                updated_at=str(r["updated_at"]),
            )
        return out

    def list_profiles(self) -> list[dict[str, Any]]:
        """回傳所有模型設定檔（附帶即時金鑰設定狀態與末 4 碼遮罩，絕無明文）。"""
        result: list[dict[str, Any]] = []
        for profile in self._snapshot.profiles.values():
            val = self.resolve_api_key(profile.api_key_ref)
            result.append(
                profile.to_dict(
                    key_configured=bool(val) or (
                        profile.provider_type == "openai_compat" and _is_local_base_url(profile.base_url)
                    ),
                    key_masked=mask_secret_value(val),
                )
            )
        return result

    def get_profile(self, profile_id: str) -> LLMProfile | None:
        return self._snapshot.profiles.get(profile_id)

    def get_routing(self) -> dict[str, dict[str, Any]]:
        """取得所有 5 個槽位的當前路由設定。"""
        out: dict[str, dict[str, Any]] = {}
        for slot in VALID_LLM_SLOTS:
            entry = self._snapshot.routing.get(slot)
            if entry is not None:
                out[slot] = entry.to_dict()
            else:
                out[slot] = {
                    "slot": slot,
                    "profile_id": None,
                    "fallback_profile_id": None,
                    "thinking_level": "low",
                    "updated_at": None,
                }
        return out

    async def upsert_profile(self, payload: ProfileCreateOrUpdate) -> LLMProfile:
        """新增或覆寫單一模型設定檔，並觸發原子熱重載。"""
        pid = payload.id.strip()
        if not _PROFILE_ID_RE.match(pid):
            raise LLMOpsError(
                code="INVALID_PROFILE_ID",
                message="模型設定檔 ID 僅允許英數字與 ._-，長度 1～64 字元。",
                status_code=400,
            )
        display_name = payload.display_name.strip()
        if not display_name:
            raise LLMOpsError(code="INVALID_PAYLOAD", message="display_name 不可為空白。", status_code=400)
        provider_type = normalize_provider_type(payload.provider_type)
        model_id = payload.model_id.strip()
        if not model_id:
            raise LLMOpsError(code="INVALID_PAYLOAD", message="model_id 不可為空白。", status_code=400)
        api_key_ref = payload.api_key_ref.strip()
        if not _KEY_REF_RE.match(api_key_ref):
            raise LLMOpsError(
                code="INVALID_API_KEY_REF",
                message="api_key_ref 必須為合法環境變數名稱（例如 GEMINI_API_KEY），禁止直接填入明文金鑰。",
                status_code=400,
            )
        base_url = payload.base_url.strip() if payload.base_url and payload.base_url.strip() else None
        if provider_type == "gemini":
            base_url = None
        if payload.thinking_budget is not None and payload.thinking_budget < 0:
            raise LLMOpsError(code="INVALID_PAYLOAD", message="thinking_budget 不可小於 0。", status_code=400)
        thinking_level = normalize_thinking_level(payload.thinking_level, default="low")
        if thinking_level == "off" and self._model_disallows_off_thinking(provider_type, model_id):
            thinking_level = "low"
        service_tier = normalize_service_tier(payload.service_tier)
        if (
            payload.input_price_per_1m < 0
            or payload.cached_price_per_1m < 0
            or payload.output_price_per_1m < 0
            or payload.thinking_price_per_1m < 0
        ):
            raise LLMOpsError(code="INVALID_PAYLOAD", message="單價不可為負數。", status_code=400)

        now = _local_now_iso()
        existing = self._snapshot.profiles.get(pid)
        created_at = existing.created_at if existing is not None else now

        conn = self._db.connection
        await conn.execute(
            """
            INSERT INTO llm_profiles (
                id, display_name, provider_type, model_id, base_url, api_key_ref,
                thinking_budget, thinking_level, service_tier,
                input_price_per_1m, cached_price_per_1m, output_price_per_1m, thinking_price_per_1m,
                is_enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                display_name = excluded.display_name,
                provider_type = excluded.provider_type,
                model_id = excluded.model_id,
                base_url = excluded.base_url,
                api_key_ref = excluded.api_key_ref,
                thinking_budget = excluded.thinking_budget,
                thinking_level = excluded.thinking_level,
                service_tier = excluded.service_tier,
                input_price_per_1m = excluded.input_price_per_1m,
                cached_price_per_1m = excluded.cached_price_per_1m,
                output_price_per_1m = excluded.output_price_per_1m,
                thinking_price_per_1m = excluded.thinking_price_per_1m,
                is_enabled = excluded.is_enabled,
                updated_at = excluded.updated_at
            """,
            (
                pid,
                display_name,
                provider_type,
                model_id,
                base_url,
                api_key_ref,
                payload.thinking_budget,
                thinking_level,
                service_tier,
                float(payload.input_price_per_1m),
                float(payload.cached_price_per_1m),
                float(payload.output_price_per_1m),
                float(payload.thinking_price_per_1m),
                1 if payload.is_enabled else 0,
                created_at,
                now,
            ),
        )
        await conn.commit()
        await self.reload()
        updated = self._snapshot.profiles[pid]
        if (
            updated.input_price_per_1m > 0
            or updated.cached_price_per_1m > 0
            or updated.output_price_per_1m > 0
            or updated.thinking_price_per_1m > 0
        ):
            await self.recalculate_zero_cost_logs(profile_id=pid)
        return updated

    async def delete_profile(self, profile_id: str) -> None:
        """刪除未綁定路由的模型設定檔；若仍被路由參照則拋出 `ProfileInUseError`。"""
        pid = profile_id.strip()
        if pid not in self._snapshot.profiles:
            raise ProfileNotFoundError(pid)

        bound_slots = [
            entry.slot
            for entry in self._snapshot.routing.values()
            if entry.profile_id == pid or entry.fallback_profile_id == pid
        ]
        if bound_slots:
            raise ProfileInUseError(pid, sorted(bound_slots))

        conn = self._db.connection
        await conn.execute("DELETE FROM llm_profiles WHERE id = ?", (pid,))
        await conn.commit()
        await self.reload()

    async def update_routing(
        self,
        slot: str,
        profile_id: str,
        fallback_profile_id: str | None = None,
        thinking_level: str | None = None,
    ) -> RoutingEntry:
        """更新單一槽位路由（含槽位思考程度）並立即執行原子熱重載。"""
        cleaned_slot = slot.strip()
        if cleaned_slot not in VALID_LLM_SLOTS:
            raise LLMOpsError(
                code="INVALID_SLOT",
                message=f"不支援的槽位 '{slot}'（僅支援 {', '.join(VALID_LLM_SLOTS)}）。",
                status_code=400,
            )
        pid = profile_id.strip()
        profile = self._snapshot.profiles.get(pid)
        if profile is None:
            raise ProfileNotFoundError(pid)
        if not profile.is_enabled:
            raise LLMOpsError(
                code="PROFILE_DISABLED",
                message=f"模型設定檔 '{pid}' 目前已停用，無法綁定至槽位 '{cleaned_slot}'。",
                status_code=400,
            )

        fb_id = fallback_profile_id.strip() if fallback_profile_id and fallback_profile_id.strip() else None
        if fb_id is not None:
            if fb_id == pid:
                fb_id = None
            else:
                fb_profile = self._snapshot.profiles.get(fb_id)
                if fb_profile is None:
                    raise ProfileNotFoundError(fb_id)
                if not fb_profile.is_enabled:
                    raise LLMOpsError(
                        code="PROFILE_DISABLED",
                        message=f"回退模型設定檔 '{fb_id}' 目前已停用。",
                        status_code=400,
                    )

        existing_route = self._snapshot.routing.get(cleaned_slot)
        if thinking_level is not None:
            resolved_tl = normalize_thinking_level(thinking_level, default="low")
        elif existing_route is not None:
            resolved_tl = existing_route.thinking_level
        else:
            resolved_tl = "low"
        if resolved_tl == "off" and self._model_disallows_off_thinking(profile.provider_type, profile.model_id):
            resolved_tl = "low"

        now = _local_now_iso()
        conn = self._db.connection
        await conn.execute(
            """
            INSERT INTO llm_routing (slot, profile_id, fallback_profile_id, thinking_level, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(slot) DO UPDATE SET
                profile_id = excluded.profile_id,
                fallback_profile_id = excluded.fallback_profile_id,
                thinking_level = excluded.thinking_level,
                updated_at = excluded.updated_at
            """,
            (cleaned_slot, pid, fb_id, resolved_tl, now),
        )
        await conn.commit()
        await self.reload()
        return self._snapshot.routing[cleaned_slot]

    async def test_profile(self, profile_id: str) -> dict[str, Any]:
        """發送極簡測試請求（`max_output_tokens=5`）驗證指定 Profile 連通性與延遲。"""
        pid = profile_id.strip()
        profile = self._snapshot.profiles.get(pid)
        if profile is None:
            raise ProfileNotFoundError(pid)

        api_key = self.resolve_api_key(profile.api_key_ref)
        started = time.perf_counter()
        provider: BaseLLMProvider | None = None
        try:
            provider = self._build_provider_instance(profile, api_key)
            await provider.generate_with_usage(
                [ChatMessage.text("user", "ping")],
                options=LLMGenerateOptions(max_output_tokens=5, temperature=0.0),
            )
            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            return {"ok": True, "latency_ms": elapsed_ms, "error": None}
        except Exception as exc:
            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            safe_error = _redact_secret_from_text(str(exc), api_key)
            return {"ok": False, "latency_ms": elapsed_ms, "error": safe_error}
        finally:
            if provider is not None:
                await provider.aclose()

    async def discover_models(
        self,
        *,
        provider: str,
        api_key_env: str = "",
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """探測遠端可用模型清單並附帶內建常用預設清單（絕不外洩明文金鑰）。"""
        provider_type = normalize_provider_type(provider)
        presets = get_model_presets(provider_type, base_url)
        pricing_catalog = export_pricing_catalog()
        key_ref = api_key_env.strip() or ("GEMINI_API_KEY" if provider_type == "gemini" else "OPENAI_API_KEY")
        api_key = self.resolve_api_key(key_ref)

        if provider_type == "gemini":
            if not api_key:
                return {
                    "ok": False,
                    "provider": provider_type,
                    "models": [],
                    "presets": presets,
                    "pricing_catalog": pricing_catalog,
                    "error": f"金鑰變數 '{key_ref}' 尚未設定（請檢查 .env.secrets），已提供常用預設清單。",
                }
            try:
                models = await self._discover_gemini_models(api_key)
                return {
                    "ok": True,
                    "provider": provider_type,
                    "models": models,
                    "presets": presets,
                    "pricing_catalog": pricing_catalog,
                    "error": None,
                }
            except Exception as exc:
                safe_err = _redact_secret_from_text(str(exc), api_key)
                return {
                    "ok": False,
                    "provider": provider_type,
                    "models": [],
                    "presets": presets,
                    "pricing_catalog": pricing_catalog,
                    "error": f"拉取 Gemini 可用模型失敗：{safe_err}",
                }

        # openai_compat
        effective_base = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
        if not api_key and not _is_local_base_url(effective_base):
            return {
                "ok": False,
                "provider": provider_type,
                "models": [],
                "presets": presets,
                "pricing_catalog": pricing_catalog,
                "error": f"金鑰變數 '{key_ref}' 尚未設定（請檢查 .env.secrets），已提供常用預設清單。",
            }
        try:
            models = await self._discover_openai_models(effective_base, api_key)
            return {
                "ok": True,
                "provider": provider_type,
                "models": models,
                "presets": presets,
                "pricing_catalog": pricing_catalog,
                "error": None,
            }
        except Exception as exc:
            safe_err = _redact_secret_from_text(str(exc), api_key)
            return {
                "ok": False,
                "provider": provider_type,
                "models": [],
                "presets": presets,
                "pricing_catalog": pricing_catalog,
                "error": f"拉取 OpenAI 相容端點模型失敗：{safe_err}",
            }

    async def _discover_gemini_models(self, api_key: str) -> list[str]:
        """透過 google-genai（強制 IPv4）列出支援文字生成的 Gemini 模型清單。"""
        from google import genai

        client = genai.Client(
            api_key=api_key,
            http_options=build_gemini_http_options(timeout_ms=15_000, retries=1),
        )
        try:
            pager = await client.aio.models.list()
            collected: set[str] = set()
            async for item in pager:
                raw_name = str(getattr(item, "name", "") or "").strip()
                if not raw_name:
                    continue
                model_id = normalize_gemini_model_name(raw_name, "")
                if not model_id:
                    continue
                actions = (
                    getattr(item, "supported_actions", None)
                    or getattr(item, "supported_generation_methods", None)
                )
                if actions is not None:
                    action_set = {str(a).strip() for a in actions}
                    if "generateContent" not in action_set:
                        continue
                collected.add(model_id)
            return sorted(collected)
        finally:
            aio_client = getattr(client, "aio", None)
            close_aio = getattr(aio_client, "aclose", None)
            if callable(close_aio):
                try:
                    await close_aio()
                except Exception:
                    pass
            close_sync = getattr(client, "close", None)
            if callable(close_sync):
                try:
                    close_sync()
                except Exception:
                    pass

    async def _discover_openai_models(self, base_url: str, api_key: str) -> list[str]:
        """向 `{base_url}/models` 發送帶 Bearer Token 的 GET 請求取得排序後模型 ID 清單。"""
        headers: dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        url = f"{base_url.rstrip('/')}/models"
        async with build_ipv4_httpx_async_client(timeout=12.0, retries=1) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
        raw_items = payload.get("data", []) if isinstance(payload, dict) else []
        collected: set[str] = set()
        for entry in raw_items:
            if isinstance(entry, dict):
                mid = str(entry.get("id") or "").strip()
                if mid:
                    collected.add(mid)
        return sorted(collected)
