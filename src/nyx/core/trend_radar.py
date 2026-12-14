"""迷因與網路熱點背景雷達（TrendRadar）：可插拔採集、語意歸併加權與錯峰雙時段排程。

核心設計：
1. **可插拔來源 + 標準批次入庫**：
   - 內建 `GeminiSearchTrendCollector`（利用 Tier 1 每月 5,000 次免費 Google Search Grounding，
     針對 `tw_meme`、`acg`、`ai_tech` 定向抓取最新話題）。
   - 預留 `TrendRadarService.ingest_raw_items()`（並透過 `POST /api/trends/ingest` 開放），
     讓未來的錯峰 Threads 原生流讀取器或 RSS 腳本直接投餵文章清單，自動套用同一套語意熱度歸併與加權。
2. **零向量庫語意熱力歸併**：
   - 使用 1 次便宜背景 LLM（`thinking_budget=0`）比對「新素材」與「現有活躍熱點標題」，
     將同義梗／重複文章歸併至同一筆 `trend_topics` 並累加 `mention_count` 與 `heat_score`。
   - 內建純文字重疊 fallback，確保無 LLM 或模型輸出異常時仍可穩定入庫。
3. **錯峰排程（避開 03:30 DreamCycle）**：
   - 預設每日本地時間 `11:30` 與 `21:30` 各觸發一次，搭配純 SQL 時間衰減淘汰過氣話題。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from nyx.core.long_term_memory import DailyLLMBudgetGuard, parse_json_object
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, use_usage_context
from nyx.memory.external_store import (
    TREND_CATEGORY_LABELS,
    ExternalKnowledgeStore,
    TrendCategory,
    TrendSourceRef,
    TrendTopicItem,
    normalize_trend_category,
)
from nyx.tools.web_tools import GeminiWebSearchClient, RawSearchHit, WebSearchService

logger = logging.getLogger(__name__)

DEFAULT_TREND_CHECK_INTERVAL_SECONDS: float = 600.0
DEFAULT_TREND_SCHEDULE_SLOTS: tuple[tuple[int, int], ...] = ((11, 30), (21, 30))
DEFAULT_TREND_CATEGORIES: tuple[TrendCategory, ...] = ("tw_meme", "acg", "ai_tech")

_CATEGORY_SEARCH_PROMPTS: dict[TrendCategory, str] = {
    "tw_meme": (
        "今天是 {today}。請搜尋近 48 小時內（嚴格排除數週或數月前的流行語總整理／懶人包）"
        "台灣 Threads（脆）、PTT、Dcard 最新爆紅的 4~5 個迷因、流行梗或熱門事件。"
        '只輸出合法 JSON：{{"items":[{{"title":"精簡梗名或話題標題","snippet":"50~80字背景、笑點與用法","url":"來源網址或空字串","published_at":"原文章發佈日期 YYYY-MM-DD，未知填空字串"}}]}}。'
    ),
    "acg": (
        "今天是 {today}。請搜尋近 48 小時內（嚴格排除舊盤點文）台灣與日本 ACG 動漫、VTuber、手遊與電玩圈討論度最高的 4~5 個最新事件或社群梗。"
        '只輸出合法 JSON：{{"items":[{{"title":"精簡話題標題","snippet":"50~80字重點與討論焦點","url":"來源網址或空字串","published_at":"原文章發佈日期 YYYY-MM-DD，未知填空字串"}}]}}。'
    ),
    "ai_tech": (
        "今天是 {today}。請搜尋近 48 小時內 AI 模型、開發工具、開源專案與科技圈最新發布或熱議的 4~5 個事件。"
        '只輸出合法 JSON：{{"items":[{{"title":"精簡話題標題","snippet":"50~80字重點與影響","url":"來源網址或空字串","published_at":"原文章發佈日期 YYYY-MM-DD，未知填空字串"}}]}}。'
    ),
    "general": (
        "今天是 {today}。請搜尋近 48 小時內台灣網路最熱門的 4~5 個生活與時事話題。"
        '只輸出合法 JSON：{{"items":[{{"title":"精簡話題標題","snippet":"50~80字重點","url":"來源網址或空字串","published_at":"原文章發佈日期 YYYY-MM-DD，未知填空字串"}}]}}。'
    ),
}

MERGE_SYSTEM_PROMPT = (
    "你是零廢話的網路熱點與迷因語意歸併編輯。請將【新進素材】做語意去重與事件聚類，並比對【既有活躍熱點】。\n"
    "規則：\n"
    "1. 多篇素材若在講同一個迷因、同一個新聞或同一件爭議，請合併成同一組（在 item_indices 列出全部編號）。\n"
    "2. 若與【既有活躍熱點】語意相同，請填寫對應的 merge_into_id（整數），否則填 null。\n"
    "3. 每組輸出精簡台灣繁體中文 title（18字內）、summary（60字內）、meme_usage（若是迷因/流行語，用30字內說明用法或笑點，非迷因留空）與 2~5 個高辨識度 keywords。\n"
    '4. 只輸出合法 JSON：{"topics":[{"merge_into_id":null,"category":"tw_meme","title":"...","summary":"...","meme_usage":"...","keywords":["詞1","詞2"],"item_indices":[0,2]}]}'
)


@dataclass(frozen=True, slots=True)
class RawTrendItem:
    """外部採集器或 `/api/trends/ingest` 投餵的單筆原始熱點素材。"""

    title: str
    snippet: str
    category: str = "tw_meme"
    source: str = "manual"
    url: str = ""
    likes: int = 0
    published_at: str | None = None


@dataclass(frozen=True, slots=True)
class TrendIngestResult:
    """單次批次入庫與語意歸併結果摘要。"""

    received_count: int
    created_count: int
    merged_count: int
    used_llm_merge: bool
    topics: tuple[TrendTopicItem, ...]


@dataclass(frozen=True, slots=True)
class TrendCycleResult:
    """完整一次 TrendRadar 巡檢（衰減 + 採集 + 歸併）結果摘要。"""

    collected_count: int
    created_count: int
    merged_count: int
    decayed_count: int
    expired_count: int
    reason: str = ""


class TrendCollector(Protocol):
    """可插拔熱點採集器介面（支援 Gemini Search、RSS 或未來 Threads 錯峰爬蟲）。"""

    async def collect(self, categories: Sequence[TrendCategory]) -> list[RawTrendItem]:
        """針對指定分類採集原始熱點素材清單。"""


def parse_schedule_slots(spec: str) -> tuple[tuple[int, int], ...]:
    """解析 `HH:MM,HH:MM` 格式排程字串，無效時回落預設錯峰時段 `(11:30, 21:30)`。"""
    slots: list[tuple[int, int]] = []
    for raw in re.split(r"[,;\s]+", spec.strip()):
        if not raw or ":" not in raw:
            continue
        parts = raw.split(":", maxsplit=1)
        try:
            h, m = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        if 0 <= h <= 23 and 0 <= m <= 59 and (h, m) not in slots:
            slots.append((h, m))
    slots.sort()
    return tuple(slots) if slots else DEFAULT_TREND_SCHEDULE_SLOTS


def parse_trend_categories(spec: str) -> tuple[TrendCategory, ...]:
    """解析逗號分隔的分類字串（留空時回落預設三類）。"""
    cats: list[TrendCategory] = []
    for raw in re.split(r"[,;\s]+", spec.strip()):
        if not raw:
            continue
        cat = normalize_trend_category(raw)
        if cat not in cats:
            cats.append(cat)
    return tuple(cats) if cats else DEFAULT_TREND_CATEGORIES


def parse_optional_trend_categories(spec: str) -> tuple[TrendCategory, ...]:
    """解析選填的分類覆寫清單（留空回傳空 tuple，供 `TREND_RADAR_GEMINI_CATEGORIES` 使用）。"""
    cats: list[TrendCategory] = []
    for raw in re.split(r"[,;\s]+", (spec or "").strip()):
        if not raw:
            continue
        cat = normalize_trend_category(raw)
        if cat not in cats:
            cats.append(cat)
    return tuple(cats)


_EXA_TREND_QUERIES: dict[TrendCategory, tuple[str, str]] = {
    # (query, topic) — topic 僅允許 "general" 或 "news"
    "tw_meme": ("台灣 Threads PTT Dcard 熱門迷因 流行梗 討論焦點", "general"),
    "acg": ("anime VTuber gacha game trending news ACG 動漫 手遊 熱議", "news"),
    "ai_tech": ("AI LLM model release open source developer tool announcement", "news"),
    "general": ("台灣 熱門時事 網路話題 最新討論", "news"),
}

_EXA_TREND_EXTRACT_SYSTEM_PROMPT: str = (
    "你是台灣繁體中文網路熱點整理編輯。請嚴格根據提供的即時搜尋素材，"
    "提煉出 3~5 個最具討論度的最新話題，保留原始 url 與 published_at（YYYY-MM-DD）。\n"
    '只輸出合法 JSON：{"items":[{"title":"精簡話題標題(20字內)","snippet":"50~80字背景、重點或笑點","url":"對應來源網址","published_at":"YYYY-MM-DD或空字串"}]}。'
    "嚴禁腦補素材未提及的事件，不要加任何前言或註解。"
)


class ExaTrendCollector:
    """以 Exa `/search`（硬鎖近 48~72 小時 `startPublishedDate`）＋ 整理模型採集熱點。

    規則：
    - 僅針對 `gemini_categories`（由 `TREND_RADAR_GEMINI_CATEGORIES` 設定）直接走 Gemini Grounding。
    - 其餘分類呼叫 `WebSearchService.retrieve_raw(feature="exa_trend")`；一旦觸及全域月軟上限、
      TrendRadar 獨立月子上限、每日上限或 HTTP 402 熔斷，立即略過該次採集，絕不吃掉日常對話的 Gemini 備援。
    """

    def __init__(
        self,
        search_service: WebSearchService,
        *,
        provider: BaseLLMProvider | None = None,
        gemini_categories: Sequence[TrendCategory] = (),
        lookback_hours: int = 72,
        num_results_per_category: int = 6,
    ) -> None:
        self._search_service: WebSearchService = search_service
        self._provider: BaseLLMProvider | None = provider
        self._gemini_categories: frozenset[TrendCategory] = frozenset(gemini_categories)
        self._lookback_hours: int = max(24, min(168, int(lookback_hours)))
        self._num_results: int = max(2, min(10, int(num_results_per_category)))

    async def _extract_trends_from_hits(
        self,
        category: TrendCategory,
        hits: Sequence[RawSearchHit],
    ) -> list[RawTrendItem]:
        """將原始 Exa `RawSearchHit` 轉為結構化 `RawTrendItem`（保留真實 `published_at` 與 `url`）。"""
        if not hits:
            return []

        provider = self._provider
        if provider is None and hasattr(self._search_service, "_get_synthesizer_provider"):
            provider = self._search_service._get_synthesizer_provider()

        if provider is not None:
            blocks: list[str] = []
            for idx, h in enumerate(hits[: self._num_results], start=1):
                blocks.append(
                    f"[{idx}] 標題：{h.title}\n日期：{h.published_at or '未知'}\n網址：{h.url}\n摘錄：{h.highlights[:700]}"
                )
            user_prompt = (
                f"目標分類：{TREND_CATEGORY_LABELS.get(category, category)}（{category}）\n\n"
                "原始搜尋素材：\n" + "\n\n".join(blocks)
            )
            try:
                with use_usage_context(slot="web_search", feature="trend_extract"):
                    raw_text = await provider.generate(
                        [ChatMessage.text("user", user_prompt)],
                        system_instruction=_EXA_TREND_EXTRACT_SYSTEM_PROMPT,
                        options=LLMGenerateOptions(temperature=0.2, thinking_level="off"),
                    )
                parsed = parse_json_object(raw_text)
                raw_items = parsed.get("items", [])
                if isinstance(raw_items, list) and raw_items:
                    hit_date_by_url = {h.url: h.published_at for h in hits if h.published_at}
                    extracted: list[RawTrendItem] = []
                    for entry in raw_items[:6]:
                        if not isinstance(entry, dict):
                            continue
                        title = " ".join(str(entry.get("title", "") or "").split())
                        snippet = " ".join(str(entry.get("snippet", "") or "").split())
                        if not title or not snippet:
                            continue
                        item_url = str(entry.get("url", "") or "").strip() or hits[0].url
                        pub_at = (
                            str(entry.get("published_at", "") or "").strip()
                            or hit_date_by_url.get(item_url)
                            or hits[0].published_at
                            or None
                        )
                        extracted.append(
                            RawTrendItem(
                                title=title[:80],
                                snippet=snippet[:240],
                                category=category,
                                source="exa_search",
                                url=item_url,
                                published_at=pub_at,
                            )
                        )
                    if extracted:
                        return extracted
            except Exception as exc:
                logger.warning("ExaTrendCollector 整理模型解析失敗，退回原生素材直轉 (category=%s)：%s", category, exc)

        # 保底直轉：絕不浪費已付費抓回來的 Exa 素材
        return [
            RawTrendItem(
                title=" ".join(h.title.split())[:80],
                snippet=" ".join(h.highlights.split())[:220],
                category=category,
                source="exa_search",
                url=h.url,
                published_at=h.published_at or None,
            )
            for h in hits[:5]
            if h.title.strip() and h.highlights.strip()
        ]

    async def collect(self, categories: Sequence[TrendCategory]) -> list[RawTrendItem]:
        collected: list[RawTrendItem] = []
        start_iso = (
            datetime.now(timezone.utc) - timedelta(hours=self._lookback_hours)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")

        gemini_fallback = self._search_service.gemini_fallback
        gemini_collector = (
            GeminiSearchTrendCollector(gemini_fallback)
            if gemini_fallback is not None and gemini_fallback.is_available
            else None
        )

        for cat in categories:
            # 1. 指定走 Gemini Grounding 的分類（如 TREND_RADAR_GEMINI_CATEGORIES=tw_meme）
            if cat in self._gemini_categories:
                if gemini_collector is not None:
                    collected.extend(await gemini_collector.collect([cat]))
                else:
                    logger.info("TrendRadar 分類 '%s' 指定走 Gemini Grounding，但無可用 Gemini 金鑰，已略過。", cat)
                continue

            # 2. 其餘分類一律走純檢索層 retrieve_raw(feature="exa_trend")
            query, topic = _EXA_TREND_QUERIES.get(cat, _EXA_TREND_QUERIES["general"])
            raw = await self._search_service.retrieve_raw(
                [query],
                topic=topic,
                num_results=self._num_results,
                feature="exa_trend",
                start_published_date=start_iso,
                max_highlight_chars=900,
            )
            if raw.status != "ok":
                logger.info(
                    "TrendRadar Exa 採集略過 (category=%s, status=%s, detail=%s)，保留備援額度給日常對話。",
                    cat,
                    raw.status,
                    raw.detail,
                )
                continue

            collected.extend(await self._extract_trends_from_hits(cat, raw.hits))
        return collected


class GeminiSearchTrendCollector:
    """利用 Tier 1 Gemini Google Search Grounding 定向採集三大圈子最新梗與熱點。"""

    def __init__(self, search_client: GeminiWebSearchClient) -> None:
        self._search_client: GeminiWebSearchClient = search_client

    async def collect(self, categories: Sequence[TrendCategory]) -> list[RawTrendItem]:
        if not self._search_client.is_available:
            return []

        collected: list[RawTrendItem] = []
        today_str = datetime.now().astimezone().strftime("%Y-%m-%d")
        for cat in categories:
            template = _CATEGORY_SEARCH_PROMPTS.get(cat, _CATEGORY_SEARCH_PROMPTS["general"])
            prompt = template.format(today=today_str)
            try:
                res = await self._search_client.search(
                    prompt,
                    system_prompt=(
                        "你是台灣繁體中文網路熱點採集器，請透過 Google 搜尋整理最新高討論度話題，"
                        "嚴格只輸出合法 JSON，不要加任何前言或註解。"
                    ),
                    reason_tag=f"trend_radar_collect:{cat}",
                )
            except Exception:
                logger.exception("TrendRadar 採集失敗 (category=%s)", cat)
                continue

            fallback_url = res.sources[0]["url"] if res.sources else ""
            try:
                parsed = parse_json_object(res.summary)
                raw_items = parsed.get("items", [])
            except Exception:
                # 若模型回傳非 JSON 純文字，安全降級為 1 筆綜合熱點避免浪費這次搜尋
                if res.summary.strip():
                    collected.append(
                        RawTrendItem(
                            title=f"{TREND_CATEGORY_LABELS.get(cat, cat)}近期焦點",
                            snippet=res.summary.strip()[:160],
                            category=cat,
                            source="gemini_search",
                            url=fallback_url,
                        )
                    )
                continue

            if not isinstance(raw_items, list):
                continue
            for entry in raw_items[:6]:
                if not isinstance(entry, dict):
                    continue
                title = " ".join(str(entry.get("title", "") or "").split())
                snippet = " ".join(str(entry.get("snippet", "") or "").split())
                if not title or not snippet:
                    continue
                item_url = str(entry.get("url", "") or "").strip() or fallback_url
                pub_at = str(entry.get("published_at", "") or "").strip() or None
                collected.append(
                    RawTrendItem(
                        title=title[:80],
                        snippet=snippet[:240],
                        category=cat,
                        source="gemini_search",
                        url=item_url,
                        published_at=pub_at,
                    )
                )
        return collected


def _char_bigrams(text: str) -> set[str]:
    compact = re.sub(r"[\s，。！？!?,.;:：；、~～\-「」『』()（）\[\]【】\"']+", "", text.lower())
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i : i + 2] for i in range(len(compact) - 1)}


def _bigram_jaccard(a: str, b: str) -> float:
    sa, sb = _char_bigrams(a), _char_bigrams(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


class TrendRadarService:
    """統一處理熱點採集、便宜模型語意歸併、重複文章加權與衰減過期。"""

    def __init__(
        self,
        *,
        store: ExternalKnowledgeStore,
        provider: BaseLLMProvider | None = None,
        budget_guard: DailyLLMBudgetGuard | None = None,
        collectors: Sequence[TrendCollector] = (),
        categories: Sequence[TrendCategory] = DEFAULT_TREND_CATEGORIES,
    ) -> None:
        self._store: ExternalKnowledgeStore = store
        self._provider: BaseLLMProvider | None = provider
        self._budget_guard: DailyLLMBudgetGuard | None = budget_guard
        self._collectors: list[TrendCollector] = list(collectors)
        self._categories: tuple[TrendCategory, ...] = tuple(categories) or DEFAULT_TREND_CATEGORIES

    @property
    def store(self) -> ExternalKnowledgeStore:
        return self._store

    async def _llm_cluster_items(
        self,
        items: Sequence[RawTrendItem],
        existing_topics: Sequence[TrendTopicItem],
    ) -> list[dict[str, Any]] | None:
        """以 1 次背景便宜 LLM（thinking_budget=0）執行語意事件歸併。"""
        if self._provider is None:
            return None
        if self._budget_guard is not None and not self._budget_guard.try_consume("trend_radar_merge"):
            return None

        existing_lines = [
            f"- id={t.id} [{t.category}] {t.title}（關鍵詞：{t.keywords}）"
            for t in existing_topics[:25]
        ]
        incoming_lines = [
            f"[{idx}] ({it.category}/{it.source}, likes={it.likes}) {it.title}：{it.snippet[:160]}"
            for idx, it in enumerate(items)
        ]

        user_prompt = (
            "【既有活躍熱點】\n"
            + ("\n".join(existing_lines) if existing_lines else "（目前無既有熱點）")
            + "\n\n【新進素材】\n"
            + "\n".join(incoming_lines)
        )
        try:
            with use_usage_context(slot="background", feature="trend_radar"):
                raw_reply = await self._provider.generate(
                    [ChatMessage.text("user", user_prompt)],
                    system_instruction=MERGE_SYSTEM_PROMPT,
                    options=LLMGenerateOptions(temperature=0.1, thinking_budget=0),
                )
            parsed = parse_json_object(raw_reply)
            topics = parsed.get("topics")
            if isinstance(topics, list):
                return [t for t in topics if isinstance(t, dict)]
        except Exception:
            logger.exception("TrendRadar LLM 語意歸併失敗，將自動切換至規則去重 fallback")
        return None

    async def ingest_raw_items(
        self,
        items: Sequence[RawTrendItem],
        *,
        now: datetime | None = None,
        use_llm: bool = True,
    ) -> TrendIngestResult:
        """將外部素材批次進行語意歸併、重複／跨來源／讚數加權後寫入隔離的 `trend_topics`。"""
        cleaned_items = [
            it
            for it in items
            if it.title.strip() and it.snippet.strip()
        ]
        if not cleaned_items:
            return TrendIngestResult(
                received_count=0,
                created_count=0,
                merged_count=0,
                used_llm_merge=False,
                topics=(),
            )

        existing = await self._store.list_active_trends(limit=30, unsurfaced_first=False)
        existing_by_id = {t.id: t for t in existing}

        clusters = (
            await self._llm_cluster_items(cleaned_items, existing)
            if use_llm
            else None
        )
        used_llm = clusters is not None

        created_count = 0
        merged_count = 0
        touched_topics: list[TrendTopicItem] = []

        if clusters is not None:
            for cluster in clusters:
                raw_indices = cluster.get("item_indices", [])
                indices: list[int] = []
                if isinstance(raw_indices, list):
                    for idx in raw_indices:
                        try:
                            i = int(idx)
                        except (TypeError, ValueError):
                            continue
                        if 0 <= i < len(cleaned_items) and i not in indices:
                            indices.append(i)
                if not indices:
                    continue

                matched_items = [cleaned_items[i] for i in indices]
                source_refs = [
                    TrendSourceRef(
                        source=it.source,
                        title=it.title,
                        url=it.url,
                        likes=it.likes,
                        published_at=it.published_at or "",
                    )
                    for it in matched_items
                ]

                merge_id = cluster.get("merge_into_id")
                target_id: int | None = None
                if merge_id is not None:
                    try:
                        cand_id = int(merge_id)
                        if cand_id in existing_by_id:
                            target_id = cand_id
                    except (TypeError, ValueError):
                        target_id = None

                title = str(cluster.get("title", "") or matched_items[0].title).strip()
                summary = str(cluster.get("summary", "") or matched_items[0].snippet).strip()
                meme_usage = str(cluster.get("meme_usage", "") or "").strip()
                keywords = cluster.get("keywords", [])
                category = normalize_trend_category(
                    str(cluster.get("category", "") or matched_items[0].category)
                )

                if target_id is not None:
                    updated = await self._store.merge_trend_topic(
                        target_id,
                        sources=source_refs,
                        summary=summary,
                        meme_usage=meme_usage or None,
                        keywords=keywords if keywords else None,
                        now=now,
                    )
                    if updated is not None:
                        merged_count += 1
                        touched_topics.append(updated)
                        existing_by_id[updated.id] = updated
                else:
                    created = await self._store.create_trend_topic(
                        category=category,
                        title=title,
                        summary=summary,
                        meme_usage=meme_usage,
                        keywords=keywords if keywords else title,
                        sources=source_refs,
                        now=now,
                    )
                    created_count += 1
                    touched_topics.append(created)
                    existing_by_id[created.id] = created
        else:
            # 零 LLM 規則式 fallback：依標題／摘要 bigram 相似度歸併重複文章
            for it in cleaned_items:
                src_ref = TrendSourceRef(
                    source=it.source,
                    title=it.title,
                    url=it.url,
                    likes=it.likes,
                    published_at=it.published_at or "",
                )
                best_id: int | None = None
                best_sim = 0.0
                for cand in existing_by_id.values():
                    sim = max(
                        _bigram_jaccard(it.title, cand.title),
                        _bigram_jaccard(f"{it.title} {it.snippet[:60]}", f"{cand.title} {cand.summary[:60]}"),
                    )
                    if sim > best_sim:
                        best_sim = sim
                        best_id = cand.id

                if best_id is not None and best_sim >= 0.45:
                    updated = await self._store.merge_trend_topic(
                        best_id,
                        sources=[src_ref],
                        now=now,
                    )
                    if updated is not None:
                        merged_count += 1
                        touched_topics.append(updated)
                        existing_by_id[updated.id] = updated
                else:
                    created = await self._store.create_trend_topic(
                        category=it.category,
                        title=it.title,
                        summary=it.snippet,
                        keywords=it.title,
                        sources=[src_ref],
                        now=now,
                    )
                    created_count += 1
                    touched_topics.append(created)
                    existing_by_id[created.id] = created

        return TrendIngestResult(
            received_count=len(cleaned_items),
            created_count=created_count,
            merged_count=merged_count,
            used_llm_merge=used_llm,
            topics=tuple(touched_topics),
        )

    async def run_collection_cycle(
        self,
        *,
        categories: Sequence[TrendCategory] | None = None,
        now: datetime | None = None,
    ) -> TrendCycleResult:
        """執行完整一輪熱點巡檢：純 SQL 衰減 → 呼叫可插拔採集器 → 語意歸併入庫。"""
        decay_res = await self._store.decay_trends(now=now)
        target_cats = tuple(categories) if categories else self._categories

        if not self._collectors:
            return TrendCycleResult(
                collected_count=0,
                created_count=0,
                merged_count=0,
                decayed_count=decay_res["decayed"],
                expired_count=decay_res["expired"],
                reason="尚未掛載任何外部熱點採集器（仍可透過 /api/trends/ingest 手動或排程投餵）",
            )

        raw_items: list[RawTrendItem] = []
        for collector in self._collectors:
            try:
                batch = await collector.collect(target_cats)
                raw_items.extend(batch)
            except Exception:
                logger.exception("TrendRadar 採集器執行異常")

        if not raw_items:
            return TrendCycleResult(
                collected_count=0,
                created_count=0,
                merged_count=0,
                decayed_count=decay_res["decayed"],
                expired_count=decay_res["expired"],
                reason="本次採集未取得新素材（可能已達每日額度或網路暫時不可用）",
            )

        ingest_res = await self.ingest_raw_items(raw_items, now=now)
        return TrendCycleResult(
            collected_count=ingest_res.received_count,
            created_count=ingest_res.created_count,
            merged_count=ingest_res.merged_count,
            decayed_count=decay_res["decayed"],
            expired_count=decay_res["expired"],
            reason=(
                f"已蒐集 {ingest_res.received_count} 則素材，新增 {ingest_res.created_count} 條熱點、"
                f"語意歸併加權 {ingest_res.merged_count} 條"
            ),
        )


class TrendRadarScheduler:
    """每日雙時段錯峰背景排程器（預設本地時間 11:30 與 21:30，避開 03:30 DreamCycle）。"""

    def __init__(
        self,
        *,
        service: TrendRadarService,
        schedule_slots: Sequence[tuple[int, int]] = DEFAULT_TREND_SCHEDULE_SLOTS,
        check_interval_seconds: float = DEFAULT_TREND_CHECK_INTERVAL_SECONDS,
        clock: Callable[[], datetime] | None = None,
        is_enabled_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._service: TrendRadarService = service
        self._slots: tuple[tuple[int, int], ...] = tuple(sorted(set(schedule_slots))) or DEFAULT_TREND_SCHEDULE_SLOTS
        self._check_interval_seconds: float = check_interval_seconds
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now().astimezone())
        self._is_enabled_fn: Callable[[], bool] | None = is_enabled_fn
        self._loop_task: asyncio.Task[None] | None = None
        self._executed_slot_keys: set[str] = set()

    @property
    def is_running(self) -> bool:
        return self._loop_task is not None and not self._loop_task.done()

    async def run_if_due(self, *, now: datetime | None = None) -> TrendCycleResult | None:
        """檢查是否已跨過當日尚未執行的錯峰時段；若到期則執行一次巡檢並記錄槽位防重複。

        當外部迷因熱度榜被手動關閉時，立即跳過（0 LLM 呼叫、0 外部抓取、停止 `trend_topics` 衰減）。
        """
        if self._is_enabled_fn is not None and not self._is_enabled_fn():
            return None
        current_dt = now if now is not None else self._clock()
        day_str = current_dt.date().isoformat()
        due_slot: tuple[int, int] | None = None

        for h, m in self._slots:
            if (current_dt.hour, current_dt.minute) >= (h, m):
                slot_key = f"{day_str}@{h:02d}:{m:02d}"
                if slot_key not in self._executed_slot_keys:
                    due_slot = (h, m)

        if due_slot is None:
            return None

        # 標記截至目前所有已跨過之當日時段，避免系統下午重啟時一次連跑兩次
        for h, m in self._slots:
            if (current_dt.hour, current_dt.minute) >= (h, m):
                self._executed_slot_keys.add(f"{day_str}@{h:02d}:{m:02d}")
        # 清理非今日舊紀錄防止 set 無限成長
        self._executed_slot_keys = {k for k in self._executed_slot_keys if k.startswith(day_str)}

        return await self._service.run_collection_cycle(now=current_dt)

    async def _poll_loop(self) -> None:
        try:
            while True:
                try:
                    await self.run_if_due()
                except Exception:
                    logger.exception("TrendRadar 排程檢查發生未預期錯誤")
                await asyncio.sleep(self._check_interval_seconds)
        except asyncio.CancelledError:
            logger.debug("TrendRadar 背景排程已優雅停止")
            raise

    def start(self) -> asyncio.Task[None]:
        if self._loop_task is not None and not self._loop_task.done():
            return self._loop_task
        self._loop_task = asyncio.create_task(
            self._poll_loop(),
            name="nyx-trend-radar-scheduler",
        )
        return self._loop_task

    async def stop(self) -> None:
        task = self._loop_task
        self._loop_task = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
