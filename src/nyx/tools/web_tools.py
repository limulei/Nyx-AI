"""主 Agent 日常上網、讀網頁、迷因熱度書架與天氣唯讀工具（Milestone A1）。

設計原則：
1. **極簡零重型依賴**：複用現有 `google-genai`（Tier 1 Google Search Grounding / URL Context）
   與 `httpx` + Python 標準庫 `html.parser`，不引入瀏覽器或重型爬蟲套件。
2. **嚴格唯讀與資安護欄**：
   - 全部工具標記 `risk_level="read_only"`。
   - `read_webpage` 實作公開 URL 檢查（防範 SSRF 存取本機或區網私密 IP）與 512KB 下載上限。
   - `web_search` 採背景便宜模型無狀態呼叫並接入 `DailyLLMBudgetGuard`，不污染角色人設與頂部快取。
3. **只記不入腦**：`get_trending_topics` 僅讀取與角色記憶物理隔離的 `trend_topics` 書架。
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import httpx
from google import genai
from google.genai import types

from nyx.core.long_term_memory import DailyLLMBudgetGuard
from nyx.llm.http_ipv4 import (
    build_gemini_http_options,
    build_ipv4_httpx_async_client,
    is_gemini_not_found_error,
    is_transient_network_error,
    normalize_gemini_model_name,
    supports_gemini_thinking_config,
)
from nyx.llm.usage import UsageInfo, calculate_cost_usd, extract_gemini_usage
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


@dataclass(frozen=True, slots=True)
class GroundedSearchResult:
    """Gemini Search Grounding 單次搜尋回傳的精煉結果與來源清單。"""

    summary: str
    sources: tuple[dict[str, str], ...] = ()
    search_queries: tuple[str, ...] = ()


class _ReadableHTMLParser(HTMLParser):
    """零依賴輕量 HTML 正文抽取器（剔除 script/style/nav/header/footer/svg）。"""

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

    # 若主機名稱直接為 IP，嚴格阻擋私密／迴路／保留網段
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


class GeminiWebSearchClient:
    """以背景便宜 Gemini 模型無狀態封裝 Google Search Grounding 與 URL Context。

    不帶角色卡與對話歷史，維持極低 Token 耗用並完全避免主對話 OOC。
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
        """解析本次搜尋應使用的 `(client, model, fallback_model, active_profile)`（支援 LLMRouter 熱切換）。"""
        if self._router is None:
            return self._client, self._model, self._fallback_model, None

        primary, fallback = self._router.resolve_slot_profiles("web_search")
        if primary is None or not primary.is_enabled:
            return self._client, self._model, self._fallback_model, None
        if primary.provider_type != "gemini":
            raise RuntimeError(
                f"Google Search Grounding 僅支援 Gemini 模型，目前 web_search 槽位綁定為 '{primary.provider_type}'（{primary.id}）。"
            )
        api_key = self._router.resolve_api_key(primary.api_key_ref)
        if not api_key:
            return None, primary.model_id, None, primary
        if self._client is not None and not self._api_key:
            # 測試直接注入 Mock client 時保留之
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
        """是否已備妥可用的 Gemini Client。"""
        if self._router is not None:
            primary, _ = self._router.resolve_slot_profiles("web_search")
            if primary is not None and primary.is_enabled and primary.provider_type == "gemini":
                if self._client is not None:
                    return True
                return bool(self._router.resolve_api_key(primary.api_key_ref))
        return self._client is not None

    @property
    def model_name(self) -> str:
        if self._router is not None:
            primary, _ = self._router.resolve_slot_profiles("web_search")
            if primary is not None:
                return primary.model_id
        return self._model

    def _build_thinking_config(self, target_model: str | None = None) -> types.ThinkingConfig | None:
        model_name = (target_model or self._model).lower()
        if not supports_gemini_thinking_config(model_name):
            return None
        if model_name.startswith("gemini-3"):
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
                        profile_id=active_profile.id if active_profile else "web-search",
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
                )
                if active_profile is not None
                else 0.0
            )
            await self._router.tracker.record(
                UsageLogCreate(
                    slot="web_search",
                    feature=feature,
                    profile_id=active_profile.id if active_profile else "web-search",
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
            feature="web_search",
        )
        text = str(getattr(response, "text", None) or "").strip()
        sources, queries = self._extract_grounding(response)
        return GroundedSearchResult(summary=text, sources=sources, search_queries=queries)

    async def read_url_via_context(self, url: str) -> str:
        """當直接 HTTP 抽取空白（如 JS 動態渲染頁）時，選用 Gemini URL Context 代為摘要。"""
        if not self.is_available:
            return ""
        if self._budget_guard is not None and not self._budget_guard.try_consume("url_context"):
            return ""
        response = await self._generate_with_fallback(
            contents=f"請閱讀並摘要此網頁：{url}",
            system_instruction="請用繁體中文精簡摘要此網頁的核心內容（300 字以內，保留關鍵事實與結論）。",
            tools=[types.Tool(url_context=types.UrlContext())],
            feature="web_search",
        )
        return str(getattr(response, "text", None) or "").strip()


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
    search_client: GeminiWebSearchClient | None = None,
    default_location_name: str = "台北",
    default_latitude: float = 25.0330,
    default_longitude: float = 121.5654,
    http_get_text: Callable[[str], Awaitable[tuple[str, str]]] | None = None,
    http_get_json: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
) -> list[ToolDefinition]:
    """建立 Milestone A1 的 4 支唯讀日常與上網工具清單（精簡 Schema、利於 Prompt Caching）。"""
    fetch_text = http_get_text or (lambda u: _default_http_get_text(u))
    fetch_json = http_get_json or (lambda u, p: _default_http_get_json(u, p))

    # 1. web_search：即時上網查證（Gemini Search Grounding 背景便宜模型封裝）
    async def _handle_web_search(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        query = str(args.get("query", "") or "").strip()
        if not query:
            return {"error": "請提供搜尋關鍵字 query"}
        if search_client is None or not search_client.is_available:
            return {"error": "尚未啟用 Gemini Search Grounding（缺少 GEMINI_API_KEY）"}

        res = await search_client.search(query, reason_tag=f"tool_web_search:{query[:30]}")
        saved_note_id: int | None = None
        if bool(args.get("save_note", False)) and res.summary:
            first_url = res.sources[0]["url"] if res.sources else ""
            note = await external_store.save_knowledge_note(
                topic=query[:80],
                summary=res.summary[:400],
                keywords=query,
                source_url=first_url,
                source_type="web_search",
            )
            saved_note_id = note.id

        return {
            "query": query,
            "summary": res.summary,
            "sources": list(res.sources[:4]),
            "saved_note_id": saved_note_id,
        }

    # 2. read_webpage：安全讀取公開網址正文
    async def _handle_read_webpage(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        raw_url = str(args.get("url", "") or "").strip()
        safe_url = validate_public_http_url(raw_url)

        title = ""
        body = ""
        fallback_used = False
        try:
            content_type, raw_text = await fetch_text(safe_url)
            if "html" in content_type or "<html" in raw_text[:500].lower():
                title, body = extract_readable_html(raw_text, max_chars=2800)
            else:
                body = raw_text.strip()[:2800]
        except Exception as exc:
            logger.info("read_webpage 直接抓取失敗 (%s)：%s", safe_url, exc)
            body = ""

        # 僅於正文近乎空白（< 20 字，如純 JS 動態渲染空殼頁）時才退回 Gemini URL Context 節省額度
        if len(body) < 20 and search_client is not None and search_client.is_available:
            ctx_summary = await search_client.read_url_via_context(safe_url)
            if ctx_summary:
                body = ctx_summary
                fallback_used = True

        if not body:
            return {"url": safe_url, "error": "無法讀取此網頁正文（可能需登入或受反爬限制）"}

        return {
            "url": safe_url,
            "title": title,
            "content": body,
            "via_url_context": fallback_used,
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
                    "query": {"type": "string", "description": "搜尋關鍵詞或問題"},
                    "save_note": {
                        "type": "boolean",
                        "description": "是否將查詢重點另存至外部新知筆記（預設 false）",
                    },
                },
                "required": ["query"],
            },
            handler=_handle_web_search,
            risk_level="read_only",
            timeout_seconds=15.0,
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
            timeout_seconds=12.0,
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
