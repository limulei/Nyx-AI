"""隔離的外部迷因熱點（`trend_topics`）與外部新知（`knowledge_notes`）存取層。

核心設計原則（「只記不入腦」，嚴格與角色私人記憶隔離）：
1. **物理分表、無 `character_id`**：絕不寫入 `core_memory`、`diaries` 或 `self_notes`，
   也不會進入頂部靜態 `system_instruction`，對角色人格與 Prompt Caching 影響為零。
2. **語意熱度計分與跨來源加權**：重複出現的相同梗／事件會自動累加 `mention_count`
   與 `heat_score`，並依跨來源共現與互動數（如未來 Threads 原生流讚數）給予加權，
   搭配純 SQL 時間衰減自動淘汰過氣熱點。
3. **雙軌 FTS5 (`trigram`) + 2 字中文檢索**：僅在使用者主動提到相關關鍵詞時提供
   極簡「外部參考詞典」提示，明確區隔外部網路資訊與角色私人記憶。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import aiosqlite

from nyx.memory.database import Database
from nyx.memory.fts_retriever import (
    ExtractedQueryTerms,
    build_fts5_or_query,
    extract_search_terms,
)

TrendCategory = Literal["tw_meme", "acg", "ai_tech", "general"]
TrendStatus = Literal["active", "expired"]
ExternalHitSource = Literal["trend_topic", "knowledge_note"]

VALID_TREND_CATEGORIES: frozenset[str] = frozenset({"tw_meme", "acg", "ai_tech", "general"})
TREND_CATEGORY_LABELS: dict[str, str] = {
    "tw_meme": "台灣迷因／時事",
    "acg": "ACG 動漫遊戲",
    "ai_tech": "AI／科技圈",
    "general": "綜合熱點",
}

DEFAULT_TREND_DECAY_STALE_HOURS: float = 24.0
DEFAULT_TREND_DECAY_FACTOR: float = 0.7
DEFAULT_TREND_EXPIRE_THRESHOLD: float = 0.5
DEFAULT_MAX_SOURCES_PER_TOPIC: int = 12


def _utc_now_iso(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now(UTC)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def normalize_trend_category(raw: str | None) -> TrendCategory:
    """正規化熱點分類，無法辨識時回落至 `tw_meme` 或 `general`。"""
    cleaned = (raw or "").strip().lower()
    if cleaned in VALID_TREND_CATEGORIES:
        return cleaned  # type: ignore[return-value]
    if any(k in cleaned for k in ("acg", "anime", "game", "動漫", "遊戲", "二次元")):
        return "acg"
    if any(k in cleaned for k in ("ai", "tech", "科技", "程式", "llm", "軟體")):
        return "ai_tech"
    if any(k in cleaned for k in ("meme", "tw", "迷因", "梗", "台灣", "時事", "threads", "脆")):
        return "tw_meme"
    return "general"


def normalize_keywords_text(keywords: Sequence[str] | str) -> str:
    """正規化關鍵詞為去重後的空白分隔字串（最多保留 8 組）。"""
    if isinstance(keywords, str):
        tokens = [t.strip() for t in re.split(r"[\s,，、;；]+", keywords) if t.strip()]
    else:
        tokens = []
        for item in keywords:
            for part in re.split(r"[\s,，、;；]+", str(item).strip()):
                if part.strip():
                    tokens.append(part.strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        key = tok.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(tok)
        if len(deduped) >= 8:
            break
    return " ".join(deduped)


@dataclass(frozen=True, slots=True)
class TrendSourceRef:
    """單一熱點底下的原始來源紀錄（保留來源別、標題、網址、讚數與原文章撰寫時間）。"""

    source: str
    title: str = ""
    url: str = ""
    likes: int = 0
    seen_at: str = ""
    published_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "title": self.title,
            "url": self.url,
            "likes": int(max(0, self.likes)),
            "seen_at": self.seen_at,
            "published_at": self.published_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrendSourceRef:
        return cls(
            source=str(data.get("source", "unknown") or "unknown").strip(),
            title=str(data.get("title", "") or "").strip(),
            url=str(data.get("url", "") or "").strip(),
            likes=max(0, int(data.get("likes", 0) or 0)),
            seen_at=str(data.get("seen_at", "") or "").strip(),
            published_at=str(data.get("published_at", "") or "").strip(),
        )


@dataclass(frozen=True, slots=True)
class TrendTopicItem:
    """單筆熱點／迷因事件紀錄（含熱度分、提及次數、跨來源清單與已讀狀態）。"""

    id: int
    category: TrendCategory
    title: str
    summary: str
    meme_usage: str
    keywords: str
    heat_score: float
    mention_count: int
    sources: tuple[TrendSourceRef, ...]
    status: TrendStatus
    first_seen_at: str
    last_seen_at: str
    surfaced_at: str | None
    user_engaged: bool

    @property
    def distinct_source_names(self) -> tuple[str, ...]:
        names: list[str] = []
        seen: set[str] = set()
        for src in self.sources:
            key = src.source.lower()
            if key and key not in seen:
                seen.add(key)
                names.append(src.source)
        return tuple(names)


@dataclass(frozen=True, slots=True)
class KnowledgeNoteItem:
    """單筆外部新知筆記（上網查證／網頁摘要留存）。"""

    id: int
    topic: str
    summary: str
    keywords: str
    source_url: str
    source_type: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ExternalSearchHit:
    """外部書架 FTS5 命中的單筆詞典／新知片段。"""

    source: ExternalHitSource
    row_id: int
    category: str
    title: str
    summary: str
    meme_usage: str
    score: float
    heat_score: float
    matched_terms: tuple[str, ...] = ()


def _parse_published_datetime(raw: str | None) -> datetime | None:
    """寬鬆解析原文章撰寫時間（支援 ISO 8601 與 YYYY-MM-DD），失敗回傳 None。"""
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    normalized = cleaned.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", cleaned)
        if not m:
            return None
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=UTC)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def compute_freshness_multiplier(
    sources: Sequence[TrendSourceRef],
    *,
    now: datetime | None = None,
) -> float:
    """依原文章撰寫時間（`published_at`，非抓到新聞的時間）計算時效新鮮度乘數。

    - <= 2 天（48 小時內新梗）：1.35x 強加權
    - <= 7 天（本週熱點）：1.0x 標準權重
    - <= 30 天（一個月內）：0.6x 降權
    - > 30 天（2~3 個月以上考古盤點）：0.25x 重度降權
    - 皆無原發文時間：0.85x（略低於帶精準發文時間的新貼文）
    """
    ref_dt = now if now is not None else datetime.now(UTC)
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=UTC)
    ref_utc = ref_dt.astimezone(UTC)

    parsed_dates = [
        dt
        for s in sources
        if (dt := _parse_published_datetime(s.published_at)) is not None
    ]
    if not parsed_dates:
        return 0.85

    # 取該事件中最新一篇原文章的撰寫時間計算距今天數（避免跨時區輕微超前變成負數）
    newest_pub = max(parsed_dates)
    age_days = max(0.0, (ref_utc - newest_pub).total_seconds() / 86400.0)
    if age_days <= 2.0:
        return 1.35
    if age_days <= 7.0:
        return 1.0
    if age_days <= 30.0:
        return 0.6
    return 0.25


def compute_heat_increment(
    sources: Sequence[TrendSourceRef],
    *,
    existing_source_names: Iterable[str] = (),
    now: datetime | None = None,
) -> float:
    """計算本批次命中對 `heat_score` 的加權增量（純數值、零向量庫）。

    加權原則：
    1. 單篇基礎熱度 `1.0`；
    2. 本批次重複文章（多篇談論同一梗）每多 1 篇 `+0.8`（上限 `+4.0`）；
    3. 跨來源共現（例如同時在 `threads` 與 `gemini_search` 出現）每個新來源 `+1.0`；
    4. 互動讚數加權（供 Threads 等社群來源）：最高 `+2.0`（對數縮放防單一貼文洗版）；
    5. 原文章撰寫時間新鮮度乘數（`published_at`）：48 小時內 `×1.35`，超過 30 天舊梗 `×0.25`。
    """
    count = max(1, len(sources))
    base = 1.0
    duplicate_bonus = min(4.0, 0.8 * (count - 1))

    existing_lower = {s.strip().lower() for s in existing_source_names if s.strip()}
    new_distinct = {s.source.strip().lower() for s in sources if s.source.strip()}
    all_distinct = existing_lower | new_distinct

    if existing_lower:
        cross_source_bonus = 1.0 * len(new_distinct - existing_lower)
    else:
        cross_source_bonus = 1.0 * max(0, len(all_distinct) - 1)

    max_likes = max((max(0, int(s.likes)) for s in sources), default=0)
    likes_bonus = min(2.0, math.log10(1 + max_likes) * 0.5) if max_likes > 0 else 0.0

    raw_score = base + duplicate_bonus + cross_source_bonus + likes_bonus
    freshness = compute_freshness_multiplier(sources, now=now)
    return round(raw_score * freshness, 3)


def _merge_source_refs(
    existing: Sequence[TrendSourceRef],
    incoming: Sequence[TrendSourceRef],
    *,
    max_items: int = DEFAULT_MAX_SOURCES_PER_TOPIC,
) -> list[TrendSourceRef]:
    """合併來源紀錄並依 `(source, url or title)` 去重，保留最高讚數、原發文時間與最新抓取時間。"""
    merged: list[TrendSourceRef] = list(existing)
    index_by_key: dict[tuple[str, str], int] = {}
    for idx, item in enumerate(merged):
        key = (item.source.lower(), (item.url or item.title).lower())
        index_by_key[key] = idx

    for item in incoming:
        key = (item.source.lower(), (item.url or item.title).lower())
        if key in index_by_key:
            prev = merged[index_by_key[key]]
            merged[index_by_key[key]] = TrendSourceRef(
                source=prev.source or item.source,
                title=item.title or prev.title,
                url=item.url or prev.url,
                likes=max(prev.likes, item.likes),
                seen_at=item.seen_at or prev.seen_at,
                published_at=item.published_at or prev.published_at,
            )
        else:
            index_by_key[key] = len(merged)
            merged.append(item)

    if len(merged) > max_items:
        merged = merged[-max_items:]
    return merged


def _row_to_trend_item(row: aiosqlite.Row) -> TrendTopicItem:
    raw_sources = str(row["sources_json"] or "[]")
    parsed_sources: list[TrendSourceRef] = []
    try:
        loaded = json.loads(raw_sources)
        if isinstance(loaded, list):
            for entry in loaded:
                if isinstance(entry, dict):
                    parsed_sources.append(TrendSourceRef.from_dict(entry))
    except json.JSONDecodeError:
        parsed_sources = []

    return TrendTopicItem(
        id=int(row["id"]),
        category=normalize_trend_category(str(row["category"])),
        title=str(row["title"]),
        summary=str(row["summary"]),
        meme_usage=str(row["meme_usage"] or ""),
        keywords=str(row["keywords"] or ""),
        heat_score=round(float(row["heat_score"]), 3),
        mention_count=int(row["mention_count"]),
        sources=tuple(parsed_sources),
        status=str(row["status"]),  # type: ignore[arg-type]
        first_seen_at=str(row["first_seen_at"]),
        last_seen_at=str(row["last_seen_at"]),
        surfaced_at=str(row["surfaced_at"]) if row["surfaced_at"] is not None else None,
        user_engaged=bool(row["user_engaged"]),
    )


def _row_to_knowledge_note(row: aiosqlite.Row) -> KnowledgeNoteItem:
    return KnowledgeNoteItem(
        id=int(row["id"]),
        topic=str(row["topic"]),
        summary=str(row["summary"]),
        keywords=str(row["keywords"] or ""),
        source_url=str(row["source_url"] or ""),
        source_type=str(row["source_type"] or "web_search"),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def format_external_reference_block(
    hits: Sequence[ExternalSearchHit],
    *,
    max_total_chars: int = 340,
) -> str:
    """格式化「只記不入腦」的外部詞典參考區塊，明確告知模型不得污染角色人設或當成私人回憶。"""
    if not hits:
        return ""

    lines: list[str] = []
    used_chars = 0
    for hit in hits:
        if hit.source == "trend_topic":
            cat_label = TREND_CATEGORY_LABELS.get(hit.category, hit.category)
            usage_part = f"（用法：{hit.meme_usage}）" if hit.meme_usage else ""
            line = f"- [外部網路熱點/{cat_label}] {hit.title}：{hit.summary}{usage_part}"
        else:
            line = f"- [外部新知筆記] {hit.title}：{hit.summary}"

        if lines and (used_chars + len(line) > max_total_chars):
            break
        lines.append(line)
        used_chars += len(line)

    if not lines:
        return ""
    header = (
        "【外部參考詞典（僅供理解使用者剛提及的網路梗或新知，非你與使用者的私人回憶；"
        "請完全維持原本角色性格自然回應，無須刻意迎合或硬玩梗）】"
    )
    return header + "\n" + "\n".join(lines)


class ExternalKnowledgeStore:
    """管理隔離的 `trend_topics` 熱度書架與 `knowledge_notes` 外部新知庫。"""

    def __init__(self, database: Database) -> None:
        self._db: Database = database

    @property
    def database(self) -> Database:
        return self._db

    async def get_trend_topic(self, topic_id: int) -> TrendTopicItem | None:
        """依 ID 查詢單筆熱點事件。"""
        async with self._db.connection.execute(
            "SELECT * FROM trend_topics WHERE id = ?",
            (int(topic_id),),
        ) as cur:
            row = await cur.fetchone()
            return _row_to_trend_item(row) if row is not None else None

    async def create_trend_topic(
        self,
        *,
        category: str,
        title: str,
        summary: str,
        meme_usage: str = "",
        keywords: Sequence[str] | str = "",
        sources: Sequence[TrendSourceRef] = (),
        now: datetime | None = None,
    ) -> TrendTopicItem:
        """新增一筆熱點事件，並依來源數、重複篇數與讚數計算初始 `heat_score`。"""
        cleaned_title = " ".join(title.strip().split())
        cleaned_summary = " ".join(summary.strip().split())
        if not cleaned_title or not cleaned_summary:
            raise ValueError("熱點事件的 title 與 summary 不可為空白")

        cat = normalize_trend_category(category)
        cleaned_usage = " ".join(meme_usage.strip().split())
        kw_text = normalize_keywords_text(keywords)
        ts = _utc_now_iso(now)

        stamped_sources = [
            TrendSourceRef(
                source=s.source,
                title=s.title,
                url=s.url,
                likes=s.likes,
                seen_at=s.seen_at or ts,
                published_at=s.published_at,
            )
            for s in sources
        ]
        mention_count = max(1, len(stamped_sources))
        heat_score = compute_heat_increment(stamped_sources, now=now)
        sources_json = json.dumps(
            [s.to_dict() for s in stamped_sources[:DEFAULT_MAX_SOURCES_PER_TOPIC]],
            ensure_ascii=False,
        )

        cur = await self._db.connection.execute(
            """
            INSERT INTO trend_topics (
                category, title, summary, meme_usage, keywords,
                heat_score, mention_count, sources_json, status,
                first_seen_at, last_seen_at, surfaced_at, user_engaged
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, NULL, 0)
            """,
            (
                cat,
                cleaned_title,
                cleaned_summary,
                cleaned_usage,
                kw_text,
                heat_score,
                mention_count,
                sources_json,
                ts,
                ts,
            ),
        )
        await self._db.connection.commit()
        assert cur.lastrowid is not None
        created = await self.get_trend_topic(int(cur.lastrowid))
        assert created is not None
        return created

    async def merge_trend_topic(
        self,
        topic_id: int,
        *,
        sources: Sequence[TrendSourceRef] = (),
        summary: str | None = None,
        meme_usage: str | None = None,
        keywords: Sequence[str] | str | None = None,
        now: datetime | None = None,
    ) -> TrendTopicItem | None:
        """將重複提及的語意相同文章歸併進既有熱點，累加 `mention_count` 與加權 `heat_score`。"""
        existing = await self.get_trend_topic(topic_id)
        if existing is None:
            return None

        ts = _utc_now_iso(now)
        stamped_incoming = [
            TrendSourceRef(
                source=s.source,
                title=s.title,
                url=s.url,
                likes=s.likes,
                seen_at=s.seen_at or ts,
                published_at=s.published_at,
            )
            for s in sources
        ]
        delta_mentions = max(1, len(stamped_incoming))
        heat_boost = compute_heat_increment(
            stamped_incoming,
            existing_source_names=existing.distinct_source_names,
            now=now,
        )
        new_heat = round(existing.heat_score + heat_boost, 3)
        new_mentions = existing.mention_count + delta_mentions
        merged_sources = _merge_source_refs(existing.sources, stamped_incoming)

        next_summary = (
            " ".join(summary.strip().split())
            if summary and summary.strip()
            else existing.summary
        )
        next_usage = (
            " ".join(meme_usage.strip().split())
            if meme_usage and meme_usage.strip()
            else existing.meme_usage
        )
        if keywords is not None:
            combined_kw = f"{existing.keywords} {normalize_keywords_text(keywords)}".strip()
            next_keywords = normalize_keywords_text(combined_kw)
        else:
            next_keywords = existing.keywords

        await self._db.connection.execute(
            """
            UPDATE trend_topics
            SET summary = ?,
                meme_usage = ?,
                keywords = ?,
                heat_score = ?,
                mention_count = ?,
                sources_json = ?,
                status = 'active',
                last_seen_at = ?
            WHERE id = ?
            """,
            (
                next_summary,
                next_usage,
                next_keywords,
                new_heat,
                new_mentions,
                json.dumps([s.to_dict() for s in merged_sources], ensure_ascii=False),
                ts,
                int(topic_id),
            ),
        )
        await self._db.connection.commit()
        return await self.get_trend_topic(topic_id)

    async def list_active_trends(
        self,
        *,
        category: str | None = None,
        limit: int = 10,
        unsurfaced_first: bool = True,
    ) -> list[TrendTopicItem]:
        """列出活躍熱點榜（預設優先未分享過的高熱度話題，其次依 `heat_score` 排序）。"""
        safe_limit = max(1, min(50, int(limit)))
        params: list[Any] = []
        where_clauses = ["status = 'active'"]
        if category and category.strip().lower() not in ("all", "*"):
            where_clauses.append("category = ?")
            params.append(normalize_trend_category(category))

        order_sql = (
            "CASE WHEN surfaced_at IS NULL THEN 0 ELSE 1 END ASC, "
            "heat_score DESC, mention_count DESC, last_seen_at DESC, id DESC"
            if unsurfaced_first
            else "heat_score DESC, mention_count DESC, last_seen_at DESC, id DESC"
        )
        params.append(safe_limit)

        async with self._db.connection.execute(
            f"""
            SELECT *
            FROM trend_topics
            WHERE {' AND '.join(where_clauses)}
            ORDER BY {order_sql}
            LIMIT ?
            """,
            params,
        ) as cur:
            return [_row_to_trend_item(row) for row in await cur.fetchall()]

    async def mark_trends_surfaced(
        self,
        topic_ids: Sequence[int],
        *,
        user_engaged: bool = False,
        now: datetime | None = None,
    ) -> int:
        """將已分享給使用者的熱點標記 `surfaced_at`，避免重複推薦同一條舊梗。"""
        ids = [int(tid) for tid in topic_ids]
        if not ids:
            return 0
        ts = _utc_now_iso(now)
        placeholders = ", ".join("?" for _ in ids)
        engage_sql = ", user_engaged = 1" if user_engaged else ""
        cur = await self._db.connection.execute(
            f"""
            UPDATE trend_topics
            SET surfaced_at = ? {engage_sql}
            WHERE id IN ({placeholders})
            """,
            [ts, *ids],
        )
        await self._db.connection.commit()
        return cur.rowcount

    async def decay_trends(
        self,
        *,
        now: datetime | None = None,
        stale_hours: float = DEFAULT_TREND_DECAY_STALE_HOURS,
        decay_factor: float = DEFAULT_TREND_DECAY_FACTOR,
        expire_threshold: float = DEFAULT_TREND_EXPIRE_THRESHOLD,
    ) -> dict[str, int]:
        """對逾 `stale_hours` 未再被提及的活躍熱點執行純 SQL 衰減，過冷自動標記 `expired`。"""
        ref_dt = now if now is not None else datetime.now(UTC)
        if ref_dt.tzinfo is None:
            ref_dt = ref_dt.replace(tzinfo=UTC)
        cutoff_iso = (ref_dt.astimezone(UTC) - timedelta(hours=stale_hours)).isoformat()

        conn = self._db.connection
        decayed_cur = await conn.execute(
            """
            UPDATE trend_topics
            SET heat_score = ROUND(heat_score * ?, 3)
            WHERE status = 'active' AND last_seen_at < ?
            """,
            (decay_factor, cutoff_iso),
        )
        expired_cur = await conn.execute(
            """
            UPDATE trend_topics
            SET status = 'expired'
            WHERE status = 'active' AND heat_score < ?
            """,
            (expire_threshold,),
        )
        await conn.commit()
        return {
            "decayed": int(decayed_cur.rowcount),
            "expired": int(expired_cur.rowcount),
        }

    async def save_knowledge_note(
        self,
        *,
        topic: str,
        summary: str,
        keywords: Sequence[str] | str = "",
        source_url: str = "",
        source_type: str = "web_search",
        now: datetime | None = None,
    ) -> KnowledgeNoteItem:
        """寫入一筆隔離的外部新知筆記（自動同步至 `knowledge_notes_fts`）。"""
        cleaned_topic = " ".join(topic.strip().split())
        cleaned_summary = " ".join(summary.strip().split())
        if not cleaned_topic or not cleaned_summary:
            raise ValueError("外部新知的 topic 與 summary 不可為空白")
        kw_text = normalize_keywords_text(keywords)
        ts = _utc_now_iso(now)

        cur = await self._db.connection.execute(
            """
            INSERT INTO knowledge_notes (
                topic, summary, keywords, source_url, source_type, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cleaned_topic,
                cleaned_summary,
                kw_text,
                source_url.strip(),
                source_type.strip() or "web_search",
                ts,
                ts,
            ),
        )
        await self._db.connection.commit()
        assert cur.lastrowid is not None
        async with self._db.connection.execute(
            "SELECT * FROM knowledge_notes WHERE id = ?",
            (int(cur.lastrowid),),
        ) as sel:
            row = await sel.fetchone()
            assert row is not None
            return _row_to_knowledge_note(row)

    async def get_knowledge_note(self, note_id: int) -> KnowledgeNoteItem | None:
        """依 ID 查詢單筆外部新知筆記。"""
        async with self._db.connection.execute(
            "SELECT * FROM knowledge_notes WHERE id = ?",
            (int(note_id),),
        ) as cur:
            row = await cur.fetchone()
            return _row_to_knowledge_note(row) if row is not None else None

    async def list_knowledge_notes(self, *, limit: int = 20) -> list[KnowledgeNoteItem]:
        """列出近期外部新知筆記。"""
        safe_limit = max(1, min(100, int(limit)))
        async with self._db.connection.execute(
            """
            SELECT * FROM knowledge_notes
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ) as cur:
            return [_row_to_knowledge_note(row) for row in await cur.fetchall()]

    async def list_knowledge_notes_by_source(
        self,
        source_type: str,
        *,
        limit: int = 10,
    ) -> list[KnowledgeNoteItem]:
        """依來源類型（如 `youtube`）列出近期外部新知筆記。"""
        safe_limit = max(1, min(100, int(limit)))
        async with self._db.connection.execute(
            """
            SELECT * FROM knowledge_notes
            WHERE source_type = ?
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            """,
            (source_type.strip(), safe_limit),
        ) as cur:
            return [_row_to_knowledge_note(row) for row in await cur.fetchall()]

    @staticmethod
    def _score_text_match(
        *,
        title: str,
        body: str,
        keywords: str,
        extracted: ExtractedQueryTerms,
        bm25_bonus: float,
    ) -> tuple[float, list[str]]:
        title_lower = title.lower()
        body_lower = body.lower()
        kw_lower = keywords.lower()
        score = bm25_bonus
        matched: list[str] = []
        seen: set[str] = set()

        for term in extracted.primary_terms:
            tl = term.lower()
            in_title_or_kw = (tl in title_lower) or (bool(kw_lower) and tl in kw_lower)
            in_body = tl in body_lower
            if in_title_or_kw or in_body:
                if tl not in seen:
                    seen.add(tl)
                    matched.append(term)
                base = 2.2 if len(term) >= 3 else 1.5
                score += base * (1.8 if in_title_or_kw else 1.0)

        for term in extracted.fts_terms:
            tl = term.lower()
            if tl in seen:
                continue
            if (tl in title_lower) or (kw_lower and tl in kw_lower) or (tl in body_lower):
                seen.add(tl)
                matched.append(term)
                score += 1.6 if ((tl in title_lower) or (kw_lower and tl in kw_lower)) else 1.0

        for term in extracted.short_terms:
            tl = term.lower()
            if tl in seen:
                continue
            if (tl in title_lower) or (kw_lower and tl in kw_lower) or (tl in body_lower):
                seen.add(tl)
                matched.append(term)
                score += 1.8 if ((tl in title_lower) or (kw_lower and tl in kw_lower)) else 0.9

        return round(score, 3), matched

    async def search_external(
        self,
        query: str,
        *,
        include_trends: bool = True,
        include_knowledge: bool = True,
        limit: int = 3,
        min_score: float = 2.2,
    ) -> list[ExternalSearchHit]:
        """雙軌（FTS5 trigram + 2 字中文）檢索隔離的外部熱點與新知詞典（高門檻防雜訊）。"""
        extracted = extract_search_terms(query)
        if not extracted.fts_terms and not extracted.short_terms:
            return []

        hits: list[ExternalSearchHit] = []
        fts_query = build_fts5_or_query(extracted.fts_terms)
        conn = self._db.connection

        if include_trends:
            trend_candidates: dict[int, tuple[aiosqlite.Row, float]] = {}
            if fts_query:
                async with conn.execute(
                    """
                    SELECT t.*, bm25(trend_topics_fts, 2.5, 1.0, 1.2, 2.5) AS rank
                    FROM trend_topics_fts
                    JOIN trend_topics t ON t.id = trend_topics_fts.rowid
                    WHERE trend_topics_fts MATCH ? AND t.status = 'active'
                    ORDER BY rank ASC
                    LIMIT ?
                    """,
                    (fts_query, max(10, limit * 4)),
                ) as cur:
                    for row in await cur.fetchall():
                        rid = int(row["id"])
                        bonus = min(1.5, max(0.3, 1.0 / (1.0 + abs(float(row["rank"])))))
                        trend_candidates[rid] = (row, bonus)

            if extracted.short_terms:
                like_clauses = " OR ".join(
                    "(LOWER(title) LIKE ? OR LOWER(keywords) LIKE ? OR LOWER(summary) LIKE ?)"
                    for _ in extracted.short_terms
                )
                params: list[Any] = []
                for term in extracted.short_terms:
                    pat = f"%{term.lower()}%"
                    params.extend([pat, pat, pat])
                params.append(max(10, limit * 4))
                async with conn.execute(
                    f"""
                    SELECT *
                    FROM trend_topics
                    WHERE status = 'active' AND ({like_clauses})
                    ORDER BY heat_score DESC, id DESC
                    LIMIT ?
                    """,
                    params,
                ) as cur:
                    for row in await cur.fetchall():
                        rid = int(row["id"])
                        if rid not in trend_candidates:
                            trend_candidates[rid] = (row, 0.0)

            for rid, (row, bonus) in trend_candidates.items():
                title = str(row["title"])
                summary = str(row["summary"])
                usage = str(row["meme_usage"] or "")
                keywords = str(row["keywords"] or "")
                score, matched = self._score_text_match(
                    title=title,
                    body=f"{summary} {usage}",
                    keywords=keywords,
                    extracted=extracted,
                    bm25_bonus=bonus,
                )
                if score >= min_score and matched:
                    hits.append(
                        ExternalSearchHit(
                            source="trend_topic",
                            row_id=rid,
                            category=str(row["category"]),
                            title=title,
                            summary=summary,
                            meme_usage=usage,
                            score=score,
                            heat_score=round(float(row["heat_score"]), 3),
                            matched_terms=tuple(matched),
                        )
                    )

        if include_knowledge:
            kn_candidates: dict[int, tuple[aiosqlite.Row, float]] = {}
            if fts_query:
                async with conn.execute(
                    """
                    SELECT k.*, bm25(knowledge_notes_fts, 2.5, 1.0, 2.0) AS rank
                    FROM knowledge_notes_fts
                    JOIN knowledge_notes k ON k.id = knowledge_notes_fts.rowid
                    WHERE knowledge_notes_fts MATCH ?
                    ORDER BY rank ASC
                    LIMIT ?
                    """,
                    (fts_query, max(10, limit * 4)),
                ) as cur:
                    for row in await cur.fetchall():
                        rid = int(row["id"])
                        bonus = min(1.5, max(0.3, 1.0 / (1.0 + abs(float(row["rank"])))))
                        kn_candidates[rid] = (row, bonus)

            if extracted.short_terms:
                like_clauses = " OR ".join(
                    "(LOWER(topic) LIKE ? OR LOWER(keywords) LIKE ? OR LOWER(summary) LIKE ?)"
                    for _ in extracted.short_terms
                )
                params = []
                for term in extracted.short_terms:
                    pat = f"%{term.lower()}%"
                    params.extend([pat, pat, pat])
                params.append(max(10, limit * 4))
                async with conn.execute(
                    f"""
                    SELECT *
                    FROM knowledge_notes
                    WHERE ({like_clauses})
                    ORDER BY updated_at DESC, id DESC
                    LIMIT ?
                    """,
                    params,
                ) as cur:
                    for row in await cur.fetchall():
                        rid = int(row["id"])
                        if rid not in kn_candidates:
                            kn_candidates[rid] = (row, 0.0)

            for rid, (row, bonus) in kn_candidates.items():
                topic = str(row["topic"])
                summary = str(row["summary"])
                keywords = str(row["keywords"] or "")
                score, matched = self._score_text_match(
                    title=topic,
                    body=summary,
                    keywords=keywords,
                    extracted=extracted,
                    bm25_bonus=bonus,
                )
                if score >= min_score and matched:
                    hits.append(
                        ExternalSearchHit(
                            source="knowledge_note",
                            row_id=rid,
                            category=str(row["source_type"] or "web_search"),
                            title=topic,
                            summary=summary,
                            meme_usage="",
                            score=score,
                            heat_score=1.0,
                            matched_terms=tuple(matched),
                        )
                    )

        hits.sort(key=lambda item: (item.score, item.heat_score, item.row_id), reverse=True)
        return hits[: max(1, limit)]
