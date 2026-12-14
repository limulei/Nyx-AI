"""主 Agent 日常上網、讀網頁、迷因熱度書架與天氣唯讀工具。

架構設計（Exa 主力 ＋ LLM 整理 ＋ Gemini Grounding 自動備援）：
1. **極簡零新增依賴**：複用既有 `httpx`（強制 IPv4 單例連線池）、`google-genai` 與 Python 標準庫。
2. **職責純粹拆分**：
   - `ExaSearchClient`：封裝 Exa `/search`（僅開 `highlights`）與 `/contents`（僅開 `text` + `livecrawl="fallback"`），
     單例 `httpx.AsyncClient` 不綁定金鑰標頭，每次請求動態帶入 `x-api-key` 支援 `.env.secrets` 免重啟熱載入；
     優先讀取 Exa 原生 `costDollars.total` 真實扣款金額，並內建記憶體級 HTTP 402 熔斷旗標。
   - `WebSearchService.retrieve_raw()`：純檢索層（128 筆 LRU+TTL 快取、402 熔斷、雙層 UTC 月預算、
     獨立每日次數護欄、URL 去重、品質門檻檢核），絕不在內部吞掉 Gemini Grounding 備援。
   - `WebSearchService.synthesize_summary()`：透過 `LLMRouter` 的 `web_search` 槽位以跨供應商無思考參數
     `LLMGenerateOptions(thinking_level="off")` 整理精煉摘要。
   - `GeminiWebSearchClient`：獨立向 `LLMRouter.resolve_gemini_grounding_profiles()` 解析可用 Gemini 設定檔與金鑰，
     即使 `web_search` 整理槽位熱切換為非 Gemini 模型，Grounding／URL Context 備援仍可獨立運作。
3. **Prompt Cache 不變性**：`web_search` 工具 Schema 固定不變，絕不因金鑰有無或額度狀態動態增刪改寫。
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlparse

import httpx
from google import genai
from google.genai import types

from nyx.core.long_term_memory import DailyLLMBudgetGuard
from nyx.llm.base import BaseLLMProvider
from nyx.llm.http_ipv4 import (
    build_gemini_http_options,
    build_ipv4_httpx_async_client,
    is_gemini_not_found_error,
    is_transient_network_error,
    normalize_gemini_model_name,
    supports_gemini_thinking_config,
)
from nyx.llm.types import ChatMessage, LLMGenerateOptions
from nyx.llm.usage import (
    UsageInfo,
    calculate_cost_usd,
    extract_gemini_usage,
    use_usage_context,
)
from nyx.memory.external_store import (
    TREND_CATEGORY_LABELS,
    ExternalKnowledgeStore,
    normalize_trend_category,
)
from nyx.tools.models import ToolContext, ToolDefinition

if TYPE_CHECKING:
    from nyx.llm.router import LLMProfile, LLMRouter

logger = logging.getLogger(__name__)

MAX_WEBPAGE_BYTES: int = 512 * 1024  # 單頁下載硬上限 512KB，保護低配 NAS 記憶體
DEFAULT_HTTP_USER_AGENT: str = "NyxBot/0.1 (+https://github.com/nyx-local; read-only)"

EXA_API_BASE_URL: str = "https://api.exa.ai"

# Exa /search 保底單次費用（美元；僅當回應缺失 costDollars.total 時使用；基礎價已含前 10 筆 highlights）
EXA_SEARCH_FALLBACK_COST_USD: dict[str, float] = {
    "auto": 0.007,
    "fast": 0.007,
    "neural": 0.007,
    "keyword": 0.007,
    "instant": 0.004,
    "lite": 0.004,
    "deep": 0.012,
}
EXA_CONTENTS_FALLBACK_COST_PER_PAGE_USD: float = 0.001

# Exa /search 品質門檻：低於此門檻判定為低品質，日常搜尋自動補查 Gemini Grounding
MIN_EXA_VALID_HITS: int = 2
MIN_EXA_HIGHLIGHTS_CHARS: int = 200

# read_webpage 備援觸發門檻：剔除雜訊標籤後低於此字數或命中反爬特徵即走三層備援
MIN_WEBPAGE_READABLE_CHARS: int = 150
_BLOCKED_PAGE_INDICATORS: tuple[str, ...] = (
    "enable javascript",
    "javascript is required",
    "turn on javascript",
    "please turn javascript on",
    "just a moment",
    "attention required",
    "verify you are human",
    "checking your browser",
    "cloudflare",
    "access denied",
    "ddos protection",
    "captcha",
    "robot or human",
    "請開啟 javascript",
    "請啟用 javascript",
    "需要啟用 javascript",
)

RawSearchStatus = Literal[
    "ok",
    "no_key",
    "circuit_open_402",
    "budget_exceeded",
    "daily_limit",
    "low_quality",
    "error",
]
SearchTimeRange = Literal["any", "day", "week", "month"]
SearchTopic = Literal["general", "news"]

# Open-Meteo WMO 天氣代碼繁體中文對照表
_WMO_WEATHER_ZH: dict[int, str] = {
    0: "晴朗",
    1: "大致晴朗",
    2: "局部多雲",
    3: "陰天",
    45: "起霧",
    48: "濃霧",
    51: "毛毛雨",
    53: "小毛毛雨",
    55: "較強毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    80: "短暫陣雨",
    81: "陣雨",
    82: "強陣雨",
    95: "雷雨",
    96: "雷雨夾冰雹",
    99: "強雷雨夾冰雹",
}


class ExaQuotaExhaustedError(RuntimeError):
    """Exa API 回傳 HTTP 402（額度用盡）時拋出，觸發當月記憶體級熔斷。"""


@dataclass(frozen=True, slots=True)
class RawSearchHit:
    """Exa `/search` 回傳並經去重過濾之單筆原始檢索結果。"""

    title: str
    url: str
    highlights: str
    published_at: str = ""
    score: float | None = None


@dataclass(frozen=True, slots=True)
class RawSearchResult:
    """`WebSearchService.retrieve_raw()` 的純檢索回傳結構（絕不內含備援摘要）。"""

    hits: tuple[RawSearchHit, ...]
    status: RawSearchStatus
    queries: tuple[str, ...]
    from_cache: bool = False
    cost_usd: float = 0.0
    detail: str = ""


@dataclass(frozen=True, slots=True)
class GroundedSearchResult:
    """單次搜尋回傳的精煉事實摘要與來源清單（Exa 整理與 Gemini Grounding 通用契約）。"""

    summary: str
    sources: tuple[dict[str, str], ...] = ()
    search_queries: tuple[str, ...] = ()
    engine: str = "gemini"
    fallback_reason: str | None = None


class _BoundedTTLCache:
    """有容量上限的純標準庫 LRU + TTL 記憶體快取（避免 NAS 24/7 運作記憶體膨脹）。

    僅快取通過品質門檻的 `RawSearchResult`（`status == "ok"` 且 `hits` 非空），
    絕不快取空結果、低品質降級結果或錯誤狀態。
    """

    def __init__(self, *, max_size: int = 128, ttl_seconds: float = 1200.0) -> None:
        self._max_size: int = max(1, int(max_size))
        self._ttl_seconds: float = max(1.0, float(ttl_seconds))
        self._items: OrderedDict[str, tuple[float, RawSearchResult]] = OrderedDict()

    def get(self, key: str, *, now_monotonic: float | None = None) -> RawSearchResult | None:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        entry = self._items.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if now >= expires_at:
            self._items.pop(key, None)
            return None
        self._items.move_to_end(key)
        return RawSearchResult(
            hits=value.hits,
            status=value.status,
            queries=value.queries,
            from_cache=True,
            cost_usd=0.0,
            detail=value.detail,
        )

    def set(self, key: str, value: RawSearchResult, *, now_monotonic: float | None = None) -> None:
        if value.status != "ok" or not value.hits:
            return
        now = time.monotonic() if now_monotonic is None else now_monotonic
        expires_at = now + self._ttl_seconds
        if key in self._items:
            self._items.move_to_end(key)
        self._items[key] = (expires_at, value)
        while len(self._items) > self._max_size:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


class _ReadableHTMLParser(HTMLParser):
    """零依賴輕量 HTML 正文抽取器（剔除 script/style/noscript/svg/nav/footer/header/iframe/template）。"""

    _SKIP_TAGS: frozenset[str] = frozenset(
        {"script", "style", "noscript", "svg", "nav", "footer", "header", "iframe", "template"}
    )
    _BLOCK_TAGS: frozenset[str] = frozenset(
        {"p", "div", "article", "section", "h1", "h2", "h3", "h4", "li", "br", "blockquote", "tr"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth: int = 0
        self._in_title: bool = False
        self.title_parts: list[str] = []
        self.meta_description: str = ""
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if lower == "title":
            self._in_title = True
            return
        if lower == "meta" and not self.meta_description:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            meta_name = (attr_map.get("name") or attr_map.get("property") or "").lower()
            if meta_name in ("description", "og:description"):
                self.meta_description = attr_map.get("content", "").strip()
        if self._skip_depth == 0 and lower in self._BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if lower == "title":
            self._in_title = False
            return
        if self._skip_depth == 0 and lower in self._BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth > 0:
            return
        stripped = data.strip()
        if stripped:
            self.text_parts.append(stripped + " ")


def extract_readable_html(raw_html: str, *, max_chars: int = 3000) -> tuple[str, str]:
    """從原始 HTML 抽取 `(title, body_text)`（純標準庫、零外部依賴）。"""
    parser = _ReadableHTMLParser()
    parser.feed(raw_html)
    parser.close()

    title = " ".join("".join(parser.title_parts).split()).strip()
    raw_body = "".join(parser.text_parts)
    lines = [" ".join(line.split()) for line in raw_body.splitlines()]
    compact_lines = [line for line in lines if len(line) >= 2]
    body = "\n".join(compact_lines)
    if not body and parser.meta_description:
        body = parser.meta_description
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    if len(body) > max_chars:
        body = body[:max_chars].rstrip() + "…"
    return title, body


def is_low_quality_or_blocked_webpage(body: str, *, min_chars: int = MIN_WEBPAGE_READABLE_CHARS) -> bool:
    """判定直接抓取的網頁正文是否過短或為 JS 動態空殼／反爬蟲阻擋頁。"""
    cleaned = body.strip()
    if len(cleaned) < min_chars:
        return True
    # 僅在篇幅偏短（< 1200 字）時套用反爬關鍵字檢查，避免誤殺討論 Cloudflare/CAPTCHA 的正常長文
    if len(cleaned) < 1200:
        lower = cleaned.lower()
        for indicator in _BLOCKED_PAGE_INDICATORS:
            if indicator in lower:
                return True
    return False


def validate_public_http_url(url: str) -> str:
    """驗證網址僅為公開 `http/https`，阻擋 `file://`、`localhost` 與區網私密 IP 以防 SSRF。"""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("僅支援 http:// 或 https:// 公開網址")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("網址缺少有效主機名稱")
    if hostname in ("localhost", "localhost.localdomain") or hostname.endswith(
        (".local", ".internal", ".lan", ".home.arpa")
    ):
        raise ValueError("基於安全原則，不允許讀取本機或內部網路網址")

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None and (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
    ):
        raise ValueError("基於安全原則，不允許讀取本機或私密 IP 位址")

    return cleaned


def _key_fingerprint(api_key: str) -> str:
    """計算金鑰之單向 SHA-256 前 12 碼指紋，僅供記憶體熔斷比對，絕不留存明文。"""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def _utc_month_key(now_utc: datetime | None = None) -> str:
    dt = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
    return dt.strftime("%Y-%m")


def _extract_exa_cost_usd(payload: dict[str, Any], *, fallback_cost_usd: float) -> float:
    """優先提取 Exa 回應原生 `costDollars.total`；僅於欄位缺失或無效時回退本地保底估算。"""
    cost_obj = payload.get("costDollars")
    if isinstance(cost_obj, dict):
        raw_total = cost_obj.get("total")
        if isinstance(raw_total, (int, float)) and raw_total >= 0:
            return float(raw_total)
        if isinstance(raw_total, str):
            try:
                parsed = float(raw_total)
                if parsed >= 0:
                    return parsed
            except ValueError:
                pass
    return max(0.0, float(fallback_cost_usd))


def _compute_start_published_date(
    time_range: str,
    *,
    now_utc: datetime | None = None,
) -> str | None:
    """將 `time_range` 換算為 Exa ISO-8601 UTC `startPublishedDate`。"""
    cleaned = (time_range or "any").strip().lower()
    if cleaned in ("", "any"):
        return None
    dt = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
    delta_map = {
        "day": timedelta(days=1),
        "week": timedelta(days=7),
        "month": timedelta(days=30),
    }
    delta = delta_map.get(cleaned)
    if delta is None:
        return None
    return (dt - delta).strftime("%Y-%m-%dT%H:%M:%SZ")


class ExaSearchClient:
    """輕量 Exa REST API 客戶端（單例 IPv4 `httpx.AsyncClient`、動態金鑰熱載入、402 熔斷）。"""

    def __init__(
        self,
        *,
        api_key: str = "",
        router: LLMRouter | None = None,
        base_url: str = EXA_API_BASE_URL,
        timeout_seconds: float = 12.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key: str = api_key.strip()
        self._router: LLMRouter | None = router
        self._base_url: str = base_url.rstrip("/")
        self._timeout_seconds: float = max(2.0, float(timeout_seconds))
        self._external_http_client: httpx.AsyncClient | None = http_client
        self._http_client: httpx.AsyncClient | None = http_client

        # 記憶體級 402 熔斷旗標（記錄觸發時之 UTC 月份與金鑰指紋，跨月或換 Key 自動復原）
        self._circuit_tripped_utc_month: str | None = None
        self._circuit_tripped_key_hash: str | None = None

    def resolve_api_key(self) -> str:
        """即時解析最新 `EXA_API_KEY`（優先自 `LLMRouter` 即時掃描 `.env.secrets`，免重啟生效）。"""
        if self._router is not None:
            resolved = self._router.resolve_api_key("EXA_API_KEY")
            if resolved:
                return resolved.strip()
        return self._api_key

    def is_circuit_open(self, api_key: str | None = None, *, now_utc: datetime | None = None) -> bool:
        """檢查 402 熔斷是否仍生效（換月或更換新金鑰時自動解除）。"""
        if not self._circuit_tripped_utc_month or not self._circuit_tripped_key_hash:
            return False
        active_key = (api_key if api_key is not None else self.resolve_api_key()).strip()
        if not active_key:
            return False
        if self._circuit_tripped_utc_month != _utc_month_key(now_utc):
            self._circuit_tripped_utc_month = None
            self._circuit_tripped_key_hash = None
            return False
        if self._circuit_tripped_key_hash != _key_fingerprint(active_key):
            self._circuit_tripped_utc_month = None
            self._circuit_tripped_key_hash = None
            return False
        return True

    def trip_circuit_402(self, api_key: str, *, now_utc: datetime | None = None) -> None:
        """收到 Exa HTTP 402 時立即觸發當月熔斷。"""
        if not api_key.strip():
            return
        self._circuit_tripped_utc_month = _utc_month_key(now_utc)
        self._circuit_tripped_key_hash = _key_fingerprint(api_key.strip())
        logger.warning(
            "Exa API 回傳 HTTP 402 額度用盡，已啟動當月（UTC %s）記憶體熔斷，後續請求將直接走備援。",
            self._circuit_tripped_utc_month,
        )

    def _get_http_client(self) -> httpx.AsyncClient:
        """取得單例 IPv4 `httpx.AsyncClient`（不綁定 `x-api-key`，確保金鑰熱載入即時生效）。"""
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = build_ipv4_httpx_async_client(
                timeout=self._timeout_seconds,
                headers={
                    "User-Agent": DEFAULT_HTTP_USER_AGENT,
                    "Content-Type": "application/json",
                },
            )
        return self._http_client

    async def aclose(self) -> None:
        """安全關閉內部建立的單例 `httpx.AsyncClient`。"""
        if self._http_client is not None and self._http_client is not self._external_http_client:
            if not self._http_client.is_closed:
                await self._http_client.aclose()
            self._http_client = None

    async def search(
        self,
        query: str,
        *,
        api_key: str,
        search_type: str = "auto",
        num_results: int = 5,
        start_published_date: str | None = None,
        topic: str = "general",
        max_highlight_chars: int = 1200,
    ) -> tuple[list[RawSearchHit], float]:
        """呼叫 Exa `POST /search`（僅開 `highlights`，絕不同時開 `text`），回傳 `(hits, actual_cost_usd)`。"""
        cleaned_type = (search_type or "auto").strip().lower()
        if cleaned_type not in EXA_SEARCH_FALLBACK_COST_USD:
            cleaned_type = "auto"

        body: dict[str, Any] = {
            "query": query.strip(),
            "type": cleaned_type,
            "numResults": max(1, min(10, int(num_results))),
            "contents": {
                "highlights": {
                    "maxCharacters": max(200, min(4000, int(max_highlight_chars))),
                }
            },
        }
        if start_published_date:
            body["startPublishedDate"] = start_published_date
        # 嚴格白名單映射：Exa /search 僅將 topic="news" 對應 category="news"，其餘不傳 category 防 HTTP 400
        if (topic or "").strip().lower() == "news":
            body["category"] = "news"

        client = self._get_http_client()
        resp = await client.post(
            f"{self._base_url}/search",
            json=body,
            headers={"x-api-key": api_key},
        )
        if resp.status_code == 402:
            self.trip_circuit_402(api_key)
            raise ExaQuotaExhaustedError("Exa API 回傳 HTTP 402（額度已用盡）")
        resp.raise_for_status()

        data = resp.json()
        if not isinstance(data, dict):
            data = {}
        fallback_cost = EXA_SEARCH_FALLBACK_COST_USD.get(cleaned_type, 0.007)
        actual_cost = _extract_exa_cost_usd(data, fallback_cost_usd=fallback_cost)

        hits: list[RawSearchHit] = []
        raw_results = data.get("results") or []
        if isinstance(raw_results, list):
            for item in raw_results:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                if not url:
                    continue
                title = str(item.get("title") or "").strip() or url
                published = str(item.get("publishedDate") or "").strip()
                raw_hl = item.get("highlights")
                if isinstance(raw_hl, list):
                    hl_text = "\n".join(str(x).strip() for x in raw_hl if str(x).strip()).strip()
                elif isinstance(raw_hl, str):
                    hl_text = raw_hl.strip()
                else:
                    hl_text = ""
                if not hl_text:
                    # 若 highlights 偶爾缺漏，安全回退 summary/text 欄位（不額外請 text）
                    hl_text = str(item.get("summary") or item.get("text") or "").strip()
                score_val = item.get("score")
                score = float(score_val) if isinstance(score_val, (int, float)) else None
                hits.append(
                    RawSearchHit(
                        title=title,
                        url=url,
                        highlights=hl_text,
                        published_at=published[:10] if len(published) >= 10 else published,
                        score=score,
                    )
                )
        return hits, actual_cost

    async def get_contents(
        self,
        urls: Sequence[str],
        *,
        api_key: str,
        max_characters: int = 6000,
    ) -> tuple[list[dict[str, str]], float]:
        """呼叫 Exa `POST /contents`（專供 `read_webpage` 備援：抓 `text` + `livecrawl="fallback"`）。"""
        cleaned_urls = [u.strip() for u in urls if u and u.strip()]
        if not cleaned_urls:
            return [], 0.0

        body: dict[str, Any] = {
            "urls": cleaned_urls,
            "text": {"maxCharacters": max(500, min(12000, int(max_characters)))},
            "livecrawl": "fallback",
        }
        client = self._get_http_client()
        resp = await client.post(
            f"{self._base_url}/contents",
            json=body,
            headers={"x-api-key": api_key},
        )
        if resp.status_code == 402:
            self.trip_circuit_402(api_key)
            raise ExaQuotaExhaustedError("Exa /contents 回傳 HTTP 402（額度已用盡）")
        resp.raise_for_status()

        data = resp.json()
        if not isinstance(data, dict):
            data = {}
        fallback_cost = EXA_CONTENTS_FALLBACK_COST_PER_PAGE_USD * len(cleaned_urls)
        actual_cost = _extract_exa_cost_usd(data, fallback_cost_usd=fallback_cost)

        pages: list[dict[str, str]] = []
        raw_results = data.get("results") or []
        if isinstance(raw_results, list):
            for item in raw_results:
                if not isinstance(item, dict):
                    continue
                text = str(item.get("text") or "").strip()
                title = str(item.get("title") or "").strip()
                url = str(item.get("url") or "").strip()
                if text:
                    pages.append({"url": url, "title": title, "text": text})
        return pages, actual_cost


class GeminiWebSearchClient:
    """獨立封裝 Gemini Google Search Grounding 與 URL Context（可作為備援或單獨使用）。

    與 `web_search` 整理槽位完全解耦：透過 `LLMRouter.resolve_gemini_grounding_profiles()`
    獨立尋找可用的 Gemini 設定檔與金鑰，即使 `web_search` 整理槽位切換至非 Gemini 模型仍不受影響。
    """

    def __init__(
        self,
        *,
        api_key: str = "",
        model: str = "gemini-3.5-flash-lite",
        fallback_model: str | None = None,
        budget_guard: DailyLLMBudgetGuard | None = None,
        client: Any | None = None,
        router: LLMRouter | None = None,
        preferred_profile_id: str = "",
    ) -> None:
        self._api_key: str = api_key.strip()
        self._model: str = normalize_gemini_model_name(model, "gemini-3.5-flash-lite")
        normalized_fallback = (
            normalize_gemini_model_name(fallback_model, "")
            if fallback_model and fallback_model.strip()
            else ""
        )
        self._fallback_model: str | None = (
            normalized_fallback if normalized_fallback and normalized_fallback != self._model else None
        )
        self._budget_guard: DailyLLMBudgetGuard | None = budget_guard
        self._router: LLMRouter | None = router
        self._preferred_profile_id: str = preferred_profile_id.strip()
        self._cached_router_key: str = ""
        self._cached_router_client: Any | None = None
        self._client: Any | None = (
            client
            if client is not None
            else (
                genai.Client(api_key=self._api_key, http_options=build_gemini_http_options())
                if self._api_key
                else None
            )
        )

    def _resolve_runtime_target(self) -> tuple[Any | None, str, str | None, LLMProfile | None]:
        """獨立解析可供 Gemini Grounding 使用的 `(client, model, fallback_model, active_profile)`。"""
        if self._router is None:
            return self._client, self._model, self._fallback_model, None

        primary, fallback, api_key = self._router.resolve_gemini_grounding_profiles(
            preferred_profile_id=self._preferred_profile_id or None,
        )
        if primary is None or not api_key:
            # 若 LLMRouter 中無任何可用 Gemini 設定檔，仍允許回退至注入之 client 或初始化 api_key
            return self._client, self._model, self._fallback_model, None

        if self._client is not None and not self._api_key:
            active_client = self._client
        else:
            if api_key != self._cached_router_key or self._cached_router_client is None:
                self._cached_router_client = genai.Client(
                    api_key=api_key,
                    http_options=build_gemini_http_options(),
                )
                self._cached_router_key = api_key
            active_client = self._cached_router_client

        fb_model: str | None = None
        if fallback is not None and fallback.is_enabled and fallback.provider_type == "gemini":
            fb_model = normalize_gemini_model_name(fallback.model_id, "") or None
        return (
            active_client,
            normalize_gemini_model_name(primary.model_id, self._model),
            fb_model,
            primary,
        )

    @property
    def is_available(self) -> bool:
        """是否已備妥可用的 Gemini Grounding Client。"""
        if self._router is not None:
            primary, _, api_key = self._router.resolve_gemini_grounding_profiles(
                preferred_profile_id=self._preferred_profile_id or None,
            )
            if primary is not None and (api_key or self._client is not None):
                return True
        return self._client is not None

    @property
    def model_name(self) -> str:
        if self._router is not None:
            primary, _, _ = self._router.resolve_gemini_grounding_profiles(
                preferred_profile_id=self._preferred_profile_id or None,
            )
            if primary is not None:
                return primary.model_id
        return self._model

    def _build_thinking_config(self, target_model: str | None = None) -> types.ThinkingConfig | None:
        model_name = (target_model or self._model).lower()
        if not supports_gemini_thinking_config(model_name):
            return None
        if model_name.startswith("gemini-3") or model_name.startswith("gemini-4"):
            level = (
                types.ThinkingLevel.MINIMAL
                if "flash-lite" in model_name
                else types.ThinkingLevel.LOW
            )
            return types.ThinkingConfig(thinking_level=level, include_thoughts=False)
        return types.ThinkingConfig(thinking_budget=0, include_thoughts=False)

    async def _generate_with_fallback(
        self,
        *,
        contents: str,
        system_instruction: str,
        tools: list[types.Tool],
        feature: str = "web_search",
    ) -> Any:
        """執行 Gemini 搜尋／網頁摘要呼叫，自動處理 404 模型回退、短暫網路抖動與 Token 記帳。"""
        active_client, active_model, fb_model, active_profile = self._resolve_runtime_target()
        if active_client is None:
            raise RuntimeError("未設定 GEMINI_API_KEY，無法啟用 Google Search Grounding")

        def _make_config(target_model: str) -> types.GenerateContentConfig:
            cfg_kwargs: dict[str, Any] = {
                "system_instruction": system_instruction,
                "temperature": 0.2,
                "tools": tools,
            }
            thinking_cfg = self._build_thinking_config(target_model)
            if thinking_cfg is not None:
                cfg_kwargs["thinking_config"] = thinking_cfg
            return types.GenerateContentConfig(**cfg_kwargs)

        started = time.perf_counter()
        used_model = active_model
        try:
            try:
                response = await active_client.aio.models.generate_content(
                    model=active_model,
                    contents=contents,
                    config=_make_config(active_model),
                )
            except Exception as exc:
                if is_gemini_not_found_error(exc) and fb_model and active_model != fb_model:
                    logger.warning(
                        "GeminiWebSearchClient 模型 '%s' 回傳 404 NotFound，自動回退至 '%s'",
                        active_model,
                        fb_model,
                    )
                    used_model = fb_model
                    if self._router is None:
                        self._model = fb_model
                        self._fallback_model = None
                    response = await active_client.aio.models.generate_content(
                        model=fb_model,
                        contents=contents,
                        config=_make_config(fb_model),
                    )
                elif is_transient_network_error(exc):
                    await asyncio.sleep(0.5)
                    response = await active_client.aio.models.generate_content(
                        model=active_model,
                        contents=contents,
                        config=_make_config(active_model),
                    )
                else:
                    raise
        except Exception as final_exc:
            if self._router is not None:
                from nyx.llm.router import UsageLogCreate, _extract_error_code

                elapsed_ms = int(round((time.perf_counter() - started) * 1000))
                await self._router.tracker.record(
                    UsageLogCreate(
                        slot="web_search",
                        feature=feature,
                        profile_id=active_profile.id if active_profile else "web-search-grounding",
                        provider_type="gemini",
                        model_id=used_model,
                        latency_ms=elapsed_ms,
                        status="error",
                        error_code=_extract_error_code(final_exc),
                    )
                )
            raise

        if self._router is not None:
            from nyx.llm.router import UsageLogCreate

            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            usage = extract_gemini_usage(response) or UsageInfo()
            cost = (
                calculate_cost_usd(
                    usage,
                    active_profile.input_price_per_1m,
                    active_profile.cached_price_per_1m,
                    active_profile.output_price_per_1m,
                    active_profile.thinking_price_per_1m,
                )
                if active_profile is not None
                else 0.0
            )
            await self._router.tracker.record(
                UsageLogCreate(
                    slot="web_search",
                    feature=feature,
                    profile_id=active_profile.id if active_profile else "web-search-grounding",
                    provider_type="gemini",
                    model_id=used_model,
                    prompt_tokens=usage.prompt_tokens,
                    cached_tokens=usage.cached_tokens,
                    completion_tokens=usage.completion_tokens,
                    thinking_tokens=usage.thinking_tokens,
                    estimated_cost_usd=cost,
                    latency_ms=elapsed_ms,
                    status="ok",
                )
            )
        return response

    @staticmethod
    def _extract_grounding(response: Any) -> tuple[tuple[dict[str, str], ...], tuple[str, ...]]:
        """從 Gemini 回應安全擷取 `grounding_metadata` 的來源標題／網址與搜尋詞。"""
        sources: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        queries: list[str] = []

        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            return (), ()
        meta = getattr(candidates[0], "grounding_metadata", None)
        if meta is None:
            return (), ()

        raw_queries = getattr(meta, "web_search_queries", None) or []
        for q in raw_queries:
            if q and str(q).strip():
                queries.append(str(q).strip())

        chunks = getattr(meta, "grounding_chunks", None) or []
        for ch in chunks:
            web = getattr(ch, "web", None)
            if web is None:
                continue
            uri = str(getattr(web, "uri", "") or "").strip()
            title = str(getattr(web, "title", "") or "").strip()
            if uri and uri not in seen_urls:
                seen_urls.add(uri)
                sources.append({"title": title or uri, "url": uri})

        return tuple(sources[:6]), tuple(queries[:4])

    async def search(
        self,
        query: str,
        *,
        system_prompt: str | None = None,
        reason_tag: str = "web_search",
        fallback_reason: str | None = None,
    ) -> GroundedSearchResult:
        """執行單次 Google Search Grounding 查詢並回傳精煉事實摘要與引用來源。"""
        if not self.is_available:
            raise RuntimeError("未設定 GEMINI_API_KEY，無法啟用 Google Search Grounding")
        if self._budget_guard is not None and not self._budget_guard.try_consume(reason_tag):
            raise RuntimeError("已達今日背景 LLM 與搜尋額度上限，請明天再試")

        sys_text = system_prompt or (
            "你是客觀精準的繁體中文即時資訊整理助手。"
            "請使用 Google 搜尋查詢最新事實，用 250 字內條列重點回答，附上關鍵日期或數據，不要角色扮演。"
        )
        response = await self._generate_with_fallback(
            contents=query.strip(),
            system_instruction=sys_text,
            tools=[types.Tool(google_search=types.GoogleSearch())],
            feature="web_search_grounding",
        )
        text = str(getattr(response, "text", None) or "").strip()
        sources, queries = self._extract_grounding(response)
        return GroundedSearchResult(
            summary=text,
            sources=sources,
            search_queries=queries,
            engine="gemini_grounding",
            fallback_reason=fallback_reason,
        )

    async def read_url_via_context(self, url: str) -> str:
        """當直接 HTTP 抓取與 Exa `/contents` 均無法取得有效正文時，使用 Gemini URL Context 代為摘要。"""
        if not self.is_available:
            return ""
        if self._budget_guard is not None and not self._budget_guard.try_consume("url_context"):
            return ""
        response = await self._generate_with_fallback(
            contents=f"請閱讀並摘要此網頁：{url}",
            system_instruction="請用繁體中文精簡摘要此網頁的核心內容（300 字以內，保留關鍵事實與結論）。",
            tools=[types.Tool(url_context=types.UrlContext())],
            feature="web_search_url_context",
        )
        return str(getattr(response, "text", None) or "").strip()


class WebSearchService:
    """雙引擎搜尋協調服務：Exa 主力 ＋ LLM 整理（`web_search` 槽位）＋ 獨立 Gemini Grounding 備援。

    職責明確分離：
    - `retrieve_raw()`：純檢索（快取、402 熔斷、雙層 UTC 月預算、獨立每日次數護欄、Exa `/search`、品質門檻），
      絕不於內部吞掉 Gemini Grounding 備援。
    - `synthesize_summary()`：使用 `LLMRouter` 的 `web_search` 槽位（統一 `thinking_level="off"`）將
      `RawSearchHit` 整理為精煉摘要。
    - `search()`：日常對話上層入口；`retrieve_raw()` 通過時走 `synthesize_summary()`，未通過時直接切
      獨立 `GeminiWebSearchClient` 並原樣回傳（不重送整理層）。
    - `read_url_fallback()`：`read_webpage` 備援鏈（Exa `/contents` `text` → Gemini `UrlContext`）。
    """

    def __init__(
        self,
        *,
        exa_client: ExaSearchClient | None = None,
        gemini_fallback: GeminiWebSearchClient | None = None,
        router: LLMRouter | None = None,
        synthesizer_provider: BaseLLMProvider | None = None,
        chat_daily_guard: DailyLLMBudgetGuard | None = None,
        trend_daily_guard: DailyLLMBudgetGuard | None = None,
        monthly_budget_usd: float = 9.0,
        trend_monthly_budget_usd: float = 2.5,
        search_type: str = "auto",
        cache_max_size: int = 128,
        cache_ttl_seconds: float = 1200.0,
    ) -> None:
        self._exa_client: ExaSearchClient = exa_client or ExaSearchClient(router=router)
        self._gemini_fallback: GeminiWebSearchClient | None = gemini_fallback
        self._router: LLMRouter | None = router
        self._synthesizer_provider: BaseLLMProvider | None = synthesizer_provider
        self._chat_daily_guard: DailyLLMBudgetGuard = chat_daily_guard or DailyLLMBudgetGuard(daily_limit=40)
        self._trend_daily_guard: DailyLLMBudgetGuard = trend_daily_guard or DailyLLMBudgetGuard(daily_limit=12)
        self._monthly_budget_usd: float = max(0.0, float(monthly_budget_usd))
        self._trend_monthly_budget_usd: float = max(0.0, float(trend_monthly_budget_usd))
        self._search_type: str = (
            search_type.strip().lower()
            if search_type and search_type.strip().lower() in EXA_SEARCH_FALLBACK_COST_USD
            else "auto"
        )
        self._cache: _BoundedTTLCache = _BoundedTTLCache(
            max_size=cache_max_size,
            ttl_seconds=cache_ttl_seconds,
        )

    @property
    def exa_client(self) -> ExaSearchClient:
        return self._exa_client

    @property
    def gemini_fallback(self) -> GeminiWebSearchClient | None:
        return self._gemini_fallback

    @property
    def is_available(self) -> bool:
        """只要 Exa 金鑰已設或 Gemini Grounding 備援可用，即視為可服務。"""
        if self._exa_client.resolve_api_key():
            return True
        return self._gemini_fallback is not None and self._gemini_fallback.is_available

    async def aclose(self) -> None:
        await self._exa_client.aclose()

    def _get_synthesizer_provider(self) -> BaseLLMProvider | None:
        if self._synthesizer_provider is not None:
            return self._synthesizer_provider
        if self._router is not None:
            try:
                return self._router.get_provider("web_search")
            except Exception:
                return None
        return None

    async def _get_monthly_spend(self, *, now_utc: datetime | None = None) -> dict[str, Any]:
        if self._router is not None:
            return await self._router.tracker.get_exa_monthly_spend(now_utc=now_utc)
        utc_now = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
        month_start = utc_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        next_month = (
            month_start.replace(year=month_start.year + 1, month=1)
            if month_start.month == 12
            else month_start.replace(month=month_start.month + 1)
        )
        return {
            "utc_month": month_start.strftime("%Y-%m"),
            "month_start_utc": month_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "resets_at_utc": next_month.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total_calls": 0,
            "total_spend_usd": 0.0,
            "trend_spend_usd": 0.0,
            "chat_spend_usd": 0.0,
            "contents_spend_usd": 0.0,
        }

    async def _record_exa_usage(
        self,
        *,
        feature: str,
        model_id: str,
        cost_usd: float,
        latency_ms: int,
        status: str = "ok",
        error_code: str | None = None,
    ) -> None:
        if self._router is None:
            return
        from nyx.llm.router import UsageLogCreate

        await self._router.tracker.record(
            UsageLogCreate(
                slot="web_search",
                feature=feature,
                profile_id="exa-api",
                provider_type="exa",
                model_id=model_id,
                prompt_tokens=0,
                cached_tokens=0,
                completion_tokens=0,
                thinking_tokens=0,
                estimated_cost_usd=max(0.0, float(cost_usd)),
                latency_ms=max(0, int(latency_ms)),
                status=status,
                error_code=error_code,
            )
        )

    async def get_exa_budget_status(self, *, now_utc: datetime | None = None) -> dict[str, Any]:
        """回傳供 `GET /api/llm/usage` 與設定頁 UI 顯示的 Exa UTC 月預算狀態。"""
        spend = await self._get_monthly_spend(now_utc=now_utc)
        api_key = self._exa_client.resolve_api_key()
        key_configured = bool(api_key)
        circuit_open = self._exa_client.is_circuit_open(api_key, now_utc=now_utc) if key_configured else False
        monthly_spend = float(spend["total_spend_usd"])
        trend_spend = float(spend["trend_spend_usd"])
        remaining = max(0.0, round(self._monthly_budget_usd - monthly_spend, 6))
        exa_active = (
            key_configured
            and not circuit_open
            and monthly_spend < self._monthly_budget_usd
        )
        trend_exa_active = (
            exa_active
            and trend_spend < self._trend_monthly_budget_usd
        )
        return {
            "utc_month": spend["utc_month"],
            "resets_at_utc": spend["resets_at_utc"],
            "key_configured": key_configured,
            "circuit_open_402": circuit_open,
            "monthly_spend_usd": round(monthly_spend, 6),
            "monthly_limit_usd": round(self._monthly_budget_usd, 6),
            "remaining_usd": remaining,
            "trend_spend_usd": round(trend_spend, 6),
            "trend_limit_usd": round(self._trend_monthly_budget_usd, 6),
            "chat_spend_usd": round(float(spend["chat_spend_usd"]), 6),
            "contents_spend_usd": round(float(spend["contents_spend_usd"]), 6),
            "total_calls": int(spend["total_calls"]),
            "exa_active": exa_active,
            "trend_exa_active": trend_exa_active,
            "search_type": self._search_type,
        }

    @staticmethod
    def _normalize_queries(queries: str | Sequence[str]) -> tuple[str, ...]:
        if isinstance(queries, str):
            raw_list = [queries]
        else:
            raw_list = list(queries)
        cleaned: list[str] = []
        seen: set[str] = set()
        for q in raw_list:
            text = str(q or "").strip()
            if not text:
                continue
            low = text.lower()
            if low in seen:
                continue
            seen.add(low)
            cleaned.append(text)
            if len(cleaned) >= 2:
                break
        return tuple(cleaned)

    async def retrieve_raw(
        self,
        queries: str | Sequence[str],
        *,
        time_range: str = "any",
        topic: str = "general",
        num_results: int = 5,
        feature: str = "exa_search",
        start_published_date: str | None = None,
        max_highlight_chars: int = 1200,
        now_utc: datetime | None = None,
    ) -> RawSearchResult:
        """純檢索層：快取 → 402 熔斷 → UTC 月預算 → 每日次數護欄 → Exa `/search` → 去重與品質判定。

        絕不於內部執行 Gemini Grounding 備援，讓上層 `search()`（日常對話）與
        `ExaTrendCollector`（背景熱點雷達）各自決定降級或暫停策略。
        """
        norm_queries = self._normalize_queries(queries)
        if not norm_queries:
            return RawSearchResult(hits=(), status="error", queries=(), detail="empty query")

        norm_time_range = (time_range or "any").strip().lower()
        norm_topic = "news" if (topic or "").strip().lower() == "news" else "general"
        effective_start_date = start_published_date or _compute_start_published_date(
            norm_time_range,
            now_utc=now_utc,
        )
        cache_date_bucket = (effective_start_date or "")[:10]
        cache_key = (
            f"{'|'.join(q.lower() for q in norm_queries)}::"
            f"{norm_time_range}::{norm_topic}::{num_results}::{cache_date_bucket}"
        )

        # 1. 有界 LRU+TTL 快取（僅命中曾通過品質門檻的結果）
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 2. 即時解析 EXA_API_KEY
        api_key = self._exa_client.resolve_api_key()
        if not api_key:
            return RawSearchResult(
                hits=(),
                status="no_key",
                queries=norm_queries,
                detail="EXA_API_KEY 未設定",
            )

        # 3. 記憶體級 HTTP 402 熔斷檢查
        if self._exa_client.is_circuit_open(api_key, now_utc=now_utc):
            return RawSearchResult(
                hits=(),
                status="circuit_open_402",
                queries=norm_queries,
                detail="Exa 當月已觸發 402 額度熔斷",
            )

        # 4. 雙層 UTC 月預算守衛
        spend = await self._get_monthly_spend(now_utc=now_utc)
        if float(spend["total_spend_usd"]) >= self._monthly_budget_usd:
            return RawSearchResult(
                hits=(),
                status="budget_exceeded",
                queries=norm_queries,
                detail=f"Exa UTC 月總額度已達軟上限 (${self._monthly_budget_usd:.2f})",
            )
        if feature == "exa_trend" and float(spend["trend_spend_usd"]) >= self._trend_monthly_budget_usd:
            return RawSearchResult(
                hits=(),
                status="budget_exceeded",
                queries=norm_queries,
                detail=f"TrendRadar Exa 月子額度已達上限 (${self._trend_monthly_budget_usd:.2f})",
            )

        # 5. 分離式每日次數護欄（日常對話與 TrendRadar 獨立計算）
        guard = self._trend_daily_guard if feature == "exa_trend" else self._chat_daily_guard
        if guard.remaining_today < len(norm_queries):
            return RawSearchResult(
                hits=(),
                status="daily_limit",
                queries=norm_queries,
                detail=f"已達今日 {feature} Exa 呼叫次數上限",
            )
        for q in norm_queries:
            if not guard.try_consume(f"{feature}:{q[:24]}"):
                return RawSearchResult(
                    hits=(),
                    status="daily_limit",
                    queries=norm_queries,
                    detail=f"已達今日 {feature} Exa 呼叫次數上限",
                )

        # 6. 單例連線池並發查詢 Exa `/search` 並以真實 `costDollars.total` 記帳
        async def _run_one(single_q: str) -> tuple[list[RawSearchHit], float]:
            started = time.perf_counter()
            try:
                hits_list, cost_usd = await self._exa_client.search(
                    single_q,
                    api_key=api_key,
                    search_type=self._search_type,
                    num_results=num_results,
                    start_published_date=effective_start_date,
                    topic=norm_topic,
                    max_highlight_chars=max_highlight_chars,
                )
            except ExaQuotaExhaustedError:
                elapsed_ms = int(round((time.perf_counter() - started) * 1000))
                await self._record_exa_usage(
                    feature=feature,
                    model_id=f"exa-{self._search_type}",
                    cost_usd=0.0,
                    latency_ms=elapsed_ms,
                    status="error",
                    error_code="HTTP_402",
                )
                raise
            except Exception as exc:
                from nyx.llm.router import _extract_error_code

                elapsed_ms = int(round((time.perf_counter() - started) * 1000))
                await self._record_exa_usage(
                    feature=feature,
                    model_id=f"exa-{self._search_type}",
                    cost_usd=0.0,
                    latency_ms=elapsed_ms,
                    status="error",
                    error_code=_extract_error_code(exc),
                )
                raise

            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            await self._record_exa_usage(
                feature=feature,
                model_id=f"exa-{self._search_type}",
                cost_usd=cost_usd,
                latency_ms=elapsed_ms,
                status="ok",
            )
            return hits_list, cost_usd

        try:
            batch_results = await asyncio.gather(*(_run_one(q) for q in norm_queries))
        except ExaQuotaExhaustedError as exc:
            return RawSearchResult(
                hits=(),
                status="circuit_open_402",
                queries=norm_queries,
                detail=str(exc),
            )
        except Exception as exc:
            logger.warning("Exa /search 請求失敗，將交由上層決定備援或略過：%s", exc)
            return RawSearchResult(
                hits=(),
                status="error",
                queries=norm_queries,
                detail=str(exc),
            )

        # 7. 依 URL 去重合併並過濾無效內容
        merged_hits: list[RawSearchHit] = []
        seen_urls: set[str] = set()
        total_cost = 0.0
        for hits_list, cost_usd in batch_results:
            total_cost += cost_usd
            for hit in hits_list:
                norm_url = hit.url.strip().rstrip("/")
                if not norm_url or norm_url in seen_urls:
                    continue
                if not hit.highlights.strip():
                    continue
                seen_urls.add(norm_url)
                merged_hits.append(hit)

        # 8. 品質門檻檢核：有效結果 < 2 筆 或 highlights 總有效字數 < 200 字 → 不快取並回報 low_quality
        total_hl_chars = sum(len(h.highlights.strip()) for h in merged_hits)
        if len(merged_hits) < MIN_EXA_VALID_HITS or total_hl_chars < MIN_EXA_HIGHLIGHTS_CHARS:
            return RawSearchResult(
                hits=tuple(merged_hits),
                status="low_quality",
                queries=norm_queries,
                cost_usd=round(total_cost, 6),
                detail=f"有效結果不足（hits={len(merged_hits)}, chars={total_hl_chars}）",
            )

        final_res = RawSearchResult(
            hits=tuple(merged_hits),
            status="ok",
            queries=norm_queries,
            from_cache=False,
            cost_usd=round(total_cost, 6),
        )
        self._cache.set(cache_key, final_res)
        return final_res

    async def synthesize_summary(
        self,
        query_label: str,
        hits: Sequence[RawSearchHit],
        *,
        system_prompt: str | None = None,
        queries: Sequence[str] = (),
    ) -> GroundedSearchResult:
        """透過 `LLMRouter` 的 `web_search` 整理槽位（統一 `thinking_level="off"`）整理精煉事實摘要。"""
        sources = tuple(
            {
                "title": h.title,
                "url": h.url,
                **({"published_at": h.published_at} if h.published_at else {}),
            }
            for h in hits[:6]
        )
        search_queries = tuple(queries) if queries else (query_label,)

        provider = self._get_synthesizer_provider()
        if provider is None:
            fallback_lines = [
                f"- {h.title}：{h.highlights[:120].strip()}" for h in hits[:4]
            ]
            return GroundedSearchResult(
                summary="\n".join(fallback_lines),
                sources=sources,
                search_queries=search_queries,
                engine="exa",
            )

        context_blocks: list[str] = []
        for idx, hit in enumerate(hits[:6], start=1):
            date_part = f"（日期：{hit.published_at}）" if hit.published_at else ""
            context_blocks.append(
                f"[{idx}] {hit.title}{date_part}\n網址：{hit.url}\n摘錄：{hit.highlights[:1000]}"
            )
        user_content = (
            f"查詢主題：{query_label}\n\n"
            "以下是即時搜尋取得的網頁摘錄，請僅根據這些資料客觀整理事實：\n\n"
            + "\n\n".join(context_blocks)
        )
        sys_text = system_prompt or (
            "你是客觀精準的繁體中文即時資訊整理助手。"
            "請嚴格根據提供的搜尋摘錄，用 250 字內條列重點回答，保留關鍵日期、版本號與數據，"
            "不要腦補摘錄中未提及的資訊，也不要角色扮演。"
        )
        with use_usage_context(slot="web_search", feature="web_search_synthesize"):
            summary = await provider.generate(
                [ChatMessage.text("user", user_content)],
                system_instruction=sys_text,
                options=LLMGenerateOptions(temperature=0.2, thinking_level="off"),
            )
        return GroundedSearchResult(
            summary=summary.strip(),
            sources=sources,
            search_queries=search_queries,
            engine="exa",
        )

    async def search(
        self,
        query: str | Sequence[str],
        *,
        time_range: str = "any",
        topic: str = "general",
        system_prompt: str | None = None,
        reason_tag: str = "web_search",
    ) -> GroundedSearchResult:
        """日常對話上層入口：Exa 檢索 → 整理層；若降級則直接走 Gemini Grounding 原樣回傳。"""
        norm_queries = self._normalize_queries(query)
        query_label = " / ".join(norm_queries) if norm_queries else str(query).strip()

        raw = await self.retrieve_raw(
            norm_queries,
            time_range=time_range,
            topic=topic,
            num_results=5,
            feature="exa_search",
        )
        if raw.status == "ok":
            return await self.synthesize_summary(
                query_label,
                raw.hits,
                system_prompt=system_prompt,
                queries=raw.queries,
            )

        # 上層收到非 ok 降級訊號 → 直接切獨立 Gemini Grounding 並原樣回傳（絕不重送整理層）
        if self._gemini_fallback is not None and self._gemini_fallback.is_available:
            logger.info(
                "日常搜尋切換 Gemini Grounding 備援（原因：%s，細節：%s）",
                raw.status,
                raw.detail,
            )
            return await self._gemini_fallback.search(
                query_label,
                system_prompt=system_prompt,
                reason_tag=reason_tag,
                fallback_reason=raw.status,
            )

        # 若無 Gemini 備援但 Exa 仍有部分低品質命中，勉為整理回傳而非直接報錯
        if raw.hits:
            return await self.synthesize_summary(
                query_label,
                raw.hits,
                system_prompt=system_prompt,
                queries=raw.queries,
            )

        raise RuntimeError(
            f"無法完成網路搜尋（Exa 狀態：{raw.status}；且未設定可用的 Gemini Grounding 備援）"
        )

    async def read_url_fallback(
        self,
        url: str,
        *,
        now_utc: datetime | None = None,
    ) -> tuple[str, str, str]:
        """`read_webpage` 備援鏈：先試 Exa `/contents`（`text` + `livecrawl="fallback"`），失敗再退回 Gemini `UrlContext`。

        回傳 `(title, content, via_source)`，其中 `via_source` 為 `"exa_contents"` | `"gemini_url_context"` | `""`。
        """
        api_key = self._exa_client.resolve_api_key()
        if api_key and not self._exa_client.is_circuit_open(api_key, now_utc=now_utc):
            spend = await self._get_monthly_spend(now_utc=now_utc)
            if float(spend["total_spend_usd"]) < self._monthly_budget_usd:
                started = time.perf_counter()
                try:
                    pages, cost_usd = await self._exa_client.get_contents(
                        [url],
                        api_key=api_key,
                        max_characters=6000,
                    )
                    elapsed_ms = int(round((time.perf_counter() - started) * 1000))
                    await self._record_exa_usage(
                        feature="exa_contents",
                        model_id="exa-contents",
                        cost_usd=cost_usd,
                        latency_ms=elapsed_ms,
                        status="ok",
                    )
                    if pages and pages[0].get("text"):
                        return (
                            pages[0].get("title", ""),
                            pages[0]["text"][:6000],
                            "exa_contents",
                        )
                except ExaQuotaExhaustedError:
                    elapsed_ms = int(round((time.perf_counter() - started) * 1000))
                    await self._record_exa_usage(
                        feature="exa_contents",
                        model_id="exa-contents",
                        cost_usd=0.0,
                        latency_ms=elapsed_ms,
                        status="error",
                        error_code="HTTP_402",
                    )
                except Exception as exc:
                    from nyx.llm.router import _extract_error_code

                    elapsed_ms = int(round((time.perf_counter() - started) * 1000))
                    await self._record_exa_usage(
                        feature="exa_contents",
                        model_id="exa-contents",
                        cost_usd=0.0,
                        latency_ms=elapsed_ms,
                        status="error",
                        error_code=_extract_error_code(exc),
                    )
                    logger.info("Exa /contents 備援讀取失敗 (%s)：%s", url, exc)

        # 第三層：退回 Gemini URL Context
        if self._gemini_fallback is not None and self._gemini_fallback.is_available:
            ctx_summary = await self._gemini_fallback.read_url_via_context(url)
            if ctx_summary:
                return "", ctx_summary, "gemini_url_context"

        return "", "", ""


async def _default_http_get_text(url: str, *, timeout: float = 8.0) -> tuple[str, str]:
    """以 `httpx`（強制 IPv4）安全抓取公開網頁文字（限制最大 512KB，回傳 `(content_type, text)`）。"""
    async with build_ipv4_httpx_async_client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": DEFAULT_HTTP_USER_AGENT},
    ) as client:
        async with client.stream("GET", url) as resp:
            resp.raise_for_status()
            content_type = (resp.headers.get("content-type") or "").lower()
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > MAX_WEBPAGE_BYTES:
                    chunks.append(chunk[: max(0, MAX_WEBPAGE_BYTES - (total - len(chunk)))])
                    break
                chunks.append(chunk)
            raw_bytes = b"".join(chunks)
            encoding = resp.encoding or "utf-8"
            return content_type, raw_bytes.decode(encoding, errors="replace")


async def _default_http_get_json(
    url: str,
    params: dict[str, Any],
    *,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """以 `httpx`（強制 IPv4）呼叫公開 JSON API（供 Open-Meteo 天氣查詢用）。"""
    async with build_ipv4_httpx_async_client(
        timeout=timeout,
        headers={"User-Agent": DEFAULT_HTTP_USER_AGENT},
    ) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}


def create_web_and_daily_tools(
    *,
    external_store: ExternalKnowledgeStore,
    search_client: WebSearchService | GeminiWebSearchClient | None = None,
    default_location_name: str = "台北",
    default_latitude: float = 25.0330,
    default_longitude: float = 121.5654,
    http_get_text: Callable[[str], Awaitable[tuple[str, str]]] | None = None,
    http_get_json: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
) -> list[ToolDefinition]:
    """建立 4 支唯讀日常與上網工具清單（Schema 固定不變，嚴格保護 Prompt Cache）。"""
    fetch_text = http_get_text or (lambda u: _default_http_get_text(u))
    fetch_json = http_get_json or (lambda u, p: _default_http_get_json(u, p))

    # 1. web_search：即時上網查證（Exa 主力 ＋ LLM 整理 ＋ Gemini Grounding 自動備援）
    async def _handle_web_search(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        # Python Handler 層向下相容舊版單一 query 參數，不污染送給 LLM 的 Tool Schema
        raw_queries = args.get("queries")
        queries_list: list[str] = []
        if isinstance(raw_queries, list):
            queries_list = [str(item).strip() for item in raw_queries if str(item or "").strip()]
        elif isinstance(raw_queries, str) and raw_queries.strip():
            queries_list = [raw_queries.strip()]
        if not queries_list:
            legacy_q = str(args.get("query", "") or "").strip()
            if legacy_q:
                queries_list = [legacy_q]

        if not queries_list:
            return {"error": "請提供搜尋關鍵詞 queries"}
        if search_client is None or not search_client.is_available:
            return {"error": "尚未設定可用的搜尋引擎金鑰（EXA_API_KEY 或 GEMINI_API_KEY）"}

        queries_list = queries_list[:2]
        query_label = " / ".join(queries_list)
        time_range = str(args.get("time_range", "any") or "any").strip().lower()
        if time_range not in ("any", "day", "week", "month"):
            time_range = "any"
        topic = "news" if str(args.get("topic", "general") or "general").strip().lower() == "news" else "general"

        if isinstance(search_client, WebSearchService):
            res = await search_client.search(
                queries_list,
                time_range=time_range,
                topic=topic,
                reason_tag=f"tool_web_search:{query_label[:30]}",
            )
        else:
            res = await search_client.search(
                query_label,
                reason_tag=f"tool_web_search:{query_label[:30]}",
            )

        saved_note_id: int | None = None
        if bool(args.get("save_note", False)) and res.summary:
            first_url = res.sources[0]["url"] if res.sources else ""
            note = await external_store.save_knowledge_note(
                topic=query_label[:80],
                summary=res.summary[:400],
                keywords=query_label,
                source_url=first_url,
                source_type="web_search",
            )
            saved_note_id = note.id

        return {
            "query": query_label,
            "queries": queries_list,
            "summary": res.summary,
            "sources": list(res.sources[:4]),
            "engine": res.engine,
            "saved_note_id": saved_note_id,
        }

    # 2. read_webpage：安全讀取公開網址正文（httpx → Exa /contents text → Gemini UrlContext）
    async def _handle_read_webpage(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        raw_url = str(args.get("url", "") or "").strip()
        safe_url = validate_public_http_url(raw_url)

        title = ""
        body = ""
        via_source = "http_direct"
        try:
            content_type, raw_text = await fetch_text(safe_url)
            if "html" in content_type or "<html" in raw_text[:500].lower():
                title, body = extract_readable_html(raw_text, max_chars=3000)
            else:
                body = raw_text.strip()[:3000]
        except Exception as exc:
            logger.info("read_webpage 直接抓取失敗 (%s)：%s", safe_url, exc)
            body = ""

        # 正文過短（< 150 字）、HTTP 403/429 失敗或命中 SPA/Cloudflare 阻擋特徵時，依序觸發備援鏈
        if is_low_quality_or_blocked_webpage(body) and search_client is not None:
            if isinstance(search_client, WebSearchService):
                fb_title, fb_body, fb_via = await search_client.read_url_fallback(safe_url)
                if fb_body:
                    if fb_title and not title:
                        title = fb_title
                    body = fb_body
                    via_source = fb_via
            elif search_client.is_available:
                ctx_summary = await search_client.read_url_via_context(safe_url)
                if ctx_summary:
                    body = ctx_summary
                    via_source = "gemini_url_context"

        if not body:
            return {"url": safe_url, "error": "無法讀取此網頁正文（可能需登入或受反爬限制）"}

        return {
            "url": safe_url,
            "title": title,
            "content": body,
            "via_source": via_source,
            "via_url_context": via_source == "gemini_url_context",
        }

    # 3. get_trending_topics：從隔離書架依熱度優先取得最新台灣迷因／ACG／AI 熱點
    async def _handle_get_trending_topics(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        raw_cat = str(args.get("category", "all") or "all").strip().lower()
        category = None if raw_cat in ("", "all", "*") else normalize_trend_category(raw_cat)
        limit = max(1, min(10, int(args.get("limit", 5) or 5)))
        mark_as_shown = bool(args.get("mark_as_shown", True))

        items = await external_store.list_active_trends(
            category=category,
            limit=limit,
            unsurfaced_first=True,
        )
        if not items:
            return {
                "topics": [],
                "hint": "目前外部熱點書架尚無資料，可先執行熱點雷達更新或直接使用 web_search 查詢最新話題。",
            }

        if mark_as_shown:
            unsurfaced_ids = [item.id for item in items if item.surfaced_at is None]
            if unsurfaced_ids:
                await external_store.mark_trends_surfaced(unsurfaced_ids)

        return {
            "note": "以下為外部網路熱點書架資料（非私人記憶），請維持角色原本性格自然分享或吐槽。",
            "topics": [
                {
                    "id": item.id,
                    "category": TREND_CATEGORY_LABELS.get(item.category, item.category),
                    "title": item.title,
                    "summary": item.summary,
                    "meme_usage": item.meme_usage,
                    "heat_score": item.heat_score,
                    "mention_count": item.mention_count,
                    "sources": list(item.distinct_source_names),
                    "is_new": item.surfaced_at is None,
                }
                for item in items
            ],
        }

    # 4. get_weather：Open-Meteo 免費免 Key 天氣查詢
    async def _handle_get_weather(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        location = str(args.get("location", "") or "").strip()
        days = max(1, min(5, int(args.get("days", 1) or 1)))

        resolved_name = default_location_name
        lat = default_latitude
        lon = default_longitude

        if location and location != default_location_name:
            geo = await fetch_json(
                "https://geocoding-api.open-meteo.com/v1/search",
                {"name": location, "count": 1, "language": "zh", "format": "json"},
            )
            results = geo.get("results") or []
            if results:
                first = results[0]
                resolved_name = str(first.get("name") or location)
                lat = float(first["latitude"])
                lon = float(first["longitude"])
            else:
                return {"error": f"找不到地點 '{location}' 的氣象座標"}

        forecast = await fetch_json(
            "https://api.open-meteo.com/v1/forecast",
            {
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": days,
            },
        )
        current = forecast.get("current") or {}
        daily = forecast.get("daily") or {}

        cur_code = int(current.get("weather_code", 0) or 0)
        dates = daily.get("time") or []
        d_codes = daily.get("weather_code") or []
        d_max = daily.get("temperature_2m_max") or []
        d_min = daily.get("temperature_2m_min") or []
        d_pop = daily.get("precipitation_probability_max") or []

        daily_list: list[dict[str, Any]] = []
        for idx in range(min(len(dates), days)):
            code = int(d_codes[idx]) if idx < len(d_codes) else 0
            daily_list.append(
                {
                    "date": dates[idx],
                    "weather": _WMO_WEATHER_ZH.get(code, f"代碼 {code}"),
                    "temp_min_c": d_min[idx] if idx < len(d_min) else None,
                    "temp_max_c": d_max[idx] if idx < len(d_max) else None,
                    "rain_prob_pct": d_pop[idx] if idx < len(d_pop) else None,
                }
            )

        return {
            "location": resolved_name,
            "current": {
                "weather": _WMO_WEATHER_ZH.get(cur_code, f"代碼 {cur_code}"),
                "temp_c": current.get("temperature_2m"),
                "feels_like_c": current.get("apparent_temperature"),
                "humidity_pct": current.get("relative_humidity_2m"),
            },
            "daily": daily_list,
        }

    return [
        ToolDefinition(
            name="web_search",
            description="即時上網搜尋最新新聞、迷因出處、軟體版本或未知事實。需要最新網路資訊時呼叫。",
            parameters={
                "type": "object",
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 2,
                        "description": "搜尋關鍵詞清單。預設只傳 1 組精準查詢詞；僅在明確需要跨語系查證（如中＋英）或雙主題對比時，才拆為 2 組。",
                    },
                    "time_range": {
                        "type": "string",
                        "enum": ["any", "day", "week", "month"],
                        "description": "時間範圍過濾（預設 any；查最新新聞、剛發布版本或近期動態時選 day 或 week）",
                    },
                    "topic": {
                        "type": "string",
                        "enum": ["general", "news"],
                        "description": "主題分類（預設 general；時事新聞或最新動態選 news）",
                    },
                    "save_note": {
                        "type": "boolean",
                        "description": "是否將查詢重點另存至外部新知筆記（預設 false）",
                    },
                },
                "required": ["queries"],
            },
            handler=_handle_web_search,
            risk_level="read_only",
            timeout_seconds=18.0,
        ),
        ToolDefinition(
            name="read_webpage",
            description="讀取並摘要使用者提供的公開網頁網址（http/https）正文內容。",
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "公開 http/https 網址"},
                },
                "required": ["url"],
            },
            handler=_handle_read_webpage,
            risk_level="read_only",
            timeout_seconds=15.0,
        ),
        ToolDefinition(
            name="get_trending_topics",
            description="查看近期外部熱門迷因與話題書架（依熱度加權排序，含台灣迷因/ACG/AI科技）。當使用者問最近有什麼新梗或熱門話題時呼叫。",
            parameters={
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["all", "tw_meme", "acg", "ai_tech"],
                        "description": "分類篩選（預設 all）",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "回傳筆數（1~10，預設 5）",
                    },
                },
            },
            handler=_handle_get_trending_topics,
            risk_level="read_only",
            timeout_seconds=5.0,
        ),
        ToolDefinition(
            name="get_weather",
            description="查詢即時天氣與未來幾天氣象預報（未指定地點時自動查預設城市）。",
            parameters={
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "城市或地區名稱（選填，留空查預設城市）"},
                    "days": {"type": "integer", "description": "預報天數（1~5，預設 1）"},
                },
            },
            handler=_handle_get_weather,
            risk_level="read_only",
            timeout_seconds=10.0,
        ),
    ]
