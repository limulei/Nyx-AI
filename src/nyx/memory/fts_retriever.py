"""SQLite FTS5 (`trigram`) + 中文 2 字詞混合跨歷史檢索器。

設計重點（借鏡 hermes-agent 與 waku-agent 並避開其已知 CJK 踩坑）：
1. **零額外依賴中文切字**：不引入 `jieba` 或向量模型，以停用詞／語氣助詞切分中文連續片段，
   並對 >= 4 字長片段同時產出滑動 3-gram（餵給 FTS5 `trigram`）與頭尾 2-gram（補強 2 字地名／名詞）。
2. **雙軌合併而非「0 筆才降級」**：SQLite `trigram` 最小門檻為 3 字元，無法直接 `MATCH` 2 字中文詞
   （如「板橋」「橘貓」「抹茶」「露營」）；本模組固定同時執行 FTS5（>=3 字）與 `character_id` 限定的
   2 字子字串檢索，再依命中項數、BM25 分數與 `keywords` 加權合併排序。
3. **安全查詢消毒與嚴格角色隔離**：所有 FTS5 詞彙皆轉義雙引號並以雙引號包覆，杜絕 `AND/OR/NOT/*`
   語法報錯或注入；所有查詢強制 `JOIN` 主表並鎖定 `WHERE character_id = ?`。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Literal

from nyx.characters.models import CHARACTER_ID_PATTERN
from nyx.memory.database import Database

SnippetSource = Literal["diary", "message", "core_memory"]

# 擷取英文／數字／技術代號（允許內部連字號、底線、點號，如 i3-8100、Lo-fi、SQLite、v3.13）
_ASCII_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,31}")
# 擷取連續中文漢字片段
_CJK_SPAN_PATTERN = re.compile(r"[\u4e00-\u9fff]+")
# 清理回覆中的 [EMO ...] 標籤，避免佔用無意義召回字數
_EMO_TAG_PATTERN = re.compile(r"\[EMO(?::|\s+)\s*[A-Za-z0-9_-]+\s*\]", re.IGNORECASE)

# 常見英文停用詞（避免無意義英文字詞觸發誤召回）
_ASCII_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "are", "but", "not", "you", "all", "can", "was",
        "one", "our", "out", "has", "had", "how", "who", "why", "what", "when",
        "where", "with", "that", "this", "from", "have", "they", "will", "your",
        "ok", "hi", "hey", "no", "yes", "me", "my", "to", "in", "on", "of", "it",
        "is", "at", "by", "or", "as", "be", "do", "so", "if",
    }
)

# 繁體中文高頻口語停用詞／問句詞／助詞（依長度由長到短排列，用於切出乾淨實體關鍵詞）
_CJK_STOP_PHRASES: tuple[str, ...] = tuple(
    sorted(
        {
            "記不記得", "什麼時候", "還記得", "上禮拜", "上個月", "那時候", "有沒有",
            "是不是", "為什麼", "怎麼樣", "幫我找", "查一下", "考考你", "聊過什麼",
            "說過什麼", "提過什麼", "叫什麼", "什麼", "怎麼", "哪裡", "哪一區", "哪個",
            "上次", "之前", "以前", "上週", "那次", "最近", "今天", "昨天", "明天",
            "剛剛", "現在", "一下", "請問", "幫忙", "幫我", "可以", "不要", "不會",
            "不是", "沒有", "真的", "好像", "覺得", "喜歡", "討厭", "記得", "忘記",
            "說過", "提過", "聊過", "買過", "去過", "吃過", "喝過", "我們", "你們",
            "他們", "自己", "東西", "事情", "名字", "外號", "那個", "這個", "這裡",
            "那裡", "還有", "因為", "所以", "但是", "不過", "如果", "而且", "然後",
            "就是", "還是", "已經", "正在", "每天", "常常", "偶爾", "一直", "稍微",
            "比較", "非常", "超級", "大概", "應該", "可能", "到底", "究竟", "對了",
            "順便", "問你", "跟你", "和你", "給我", "幫你", "聊聊", "一下吧", "好不好",
            "的", "了", "嗎", "呢", "啊", "吧", "呀", "喔", "嘛", "啦", "耶", "唉",
            "哦", "嗯", "跟", "和", "與", "在", "是", "有", "我", "你", "他", "她",
            "它", "這", "那", "也", "都", "就", "很", "太", "還", "把", "被", "讓",
            "對", "去", "來", "要", "會", "想", "說", "問", "看", "買", "吃", "喝",
            "用", "做", "寫", "給", "過", "到", "從", "於", "上", "下", "裡", "中",
            "前", "後", "個", "支", "台", "塊", "杯", "隻", "張", "篇", "次", "天",
            "週", "月", "年", "養", "住", "開", "帶", "找", "聽", "玩", "走", "回",
        },
        key=len,
        reverse=True,
    )
)
_CJK_SPLIT_REGEX = re.compile("|".join(re.escape(p) for p in _CJK_STOP_PHRASES))

# 純 2 字高頻泛用詞（切分後若殘留，不適合單獨當作檢索詞）
_GENERIC_TWO_CHAR_STOP: frozenset[str] = frozenset(
    {
        "今天", "昨天", "明天", "上次", "之前", "以前", "最近", "現在", "剛剛",
        "一下", "一直", "已經", "可以", "沒有", "不是", "真的", "覺得", "好像",
        "東西", "事情", "地方", "時候", "問題", "感覺", "樣子", "意思", "打算",
        "準備", "決定", "開始", "結束", "繼續", "出來", "進去", "起來", "下來",
    }
)


@dataclass(frozen=True, slots=True)
class ExtractedQueryTerms:
    """從使用者輸入切分出的多軌檢索詞集合。"""

    fts_terms: tuple[str, ...]  # 長度 >= 3，交由 SQLite FTS5 trigram 索引查詢
    short_terms: tuple[str, ...]  # 長度 == 2（含 2 字中文詞與 2 字英文縮寫），交由精準子字串查詢
    primary_terms: tuple[str, ...]  # 原始高辨識度詞彙（未拆 3-gram 前的實體片段，供加分與檢視）


@dataclass(frozen=True, slots=True)
class RecalledSnippet:
    """單筆被喚醒的跨歷史日記、舊對話或歷史核心記憶片段。"""

    source: SnippetSource
    row_id: int
    character_id: str
    score: float
    date_label: str
    content: str
    matched_terms: tuple[str, ...] = ()
    role: str = ""
    session_id: int | None = None
    memory_status: str = ""


def _require_character_id(character_id: str) -> str:
    cleaned = character_id.strip()
    if not CHARACTER_ID_PATTERN.match(cleaned):
        raise ValueError(f"不合法的 character_id：'{character_id}'")
    return cleaned


def extract_search_terms(
    query: str,
    *,
    max_fts_terms: int = 12,
    max_short_terms: int = 8,
) -> ExtractedQueryTerms:
    """純 Python 繁體中文＋英文混排切詞器（無外部依賴，耗時 < 0.2ms）。

    策略：
    - 英數技術詞（>= 2 字元）保留完整大小寫無關檢索（>= 3 字進 FTS5，2 字進 short_terms）。
    - 中文依停用詞與語氣助詞切出有意義實體片段：
      - 2 字詞（如「板橋」「橘貓」「抹茶」「露營」）直接進入 `short_terms`。
      - 3 字詞（如「北極星」「熱紅茶」「陽明山」）直接進入 `fts_terms`，同時保留 2 字頭尾做容錯。
      - >= 4 字詞（如「無糖熱紅茶」「手沖咖啡壺」）保留完整詞並產生滑動 3-gram 進入 `fts_terms`，
        確保即使歷史寫法略有差異（「無糖熱紅茶」vs「熱紅茶」）仍能高機率命中 FTS5。
    """
    cleaned = query.strip()
    if not cleaned:
        return ExtractedQueryTerms(fts_terms=(), short_terms=(), primary_terms=())

    fts_list: list[str] = []
    short_list: list[str] = []
    primary_list: list[str] = []
    seen_fts: set[str] = set()
    seen_short: set[str] = set()
    seen_primary: set[str] = set()

    def _add_fts(term: str) -> None:
        key = term.lower()
        if len(term) >= 3 and key not in seen_fts and len(fts_list) < max_fts_terms:
            seen_fts.add(key)
            fts_list.append(term)

    def _add_short(term: str) -> None:
        key = term.lower()
        if (
            len(term) == 2
            and term not in _GENERIC_TWO_CHAR_STOP
            and key not in seen_short
            and len(short_list) < max_short_terms
        ):
            seen_short.add(key)
            short_list.append(term)

    def _add_primary(term: str) -> None:
        key = term.lower()
        if len(term) >= 2 and key not in seen_primary:
            seen_primary.add(key)
            primary_list.append(term)

    # 1. 擷取英數詞彙（如 NAS、Nyx、SQLite、WAL、i3-8100、Lo-fi）
    for match in _ASCII_TOKEN_PATTERN.finditer(cleaned):
        token = match.group(0).strip("._-")
        if len(token) < 2 or token.lower() in _ASCII_STOPWORDS:
            continue
        _add_primary(token)
        if len(token) >= 3:
            _add_fts(token)
        else:
            _add_short(token)

    # 2. 擷取中文片段並以停用詞／助詞切分出實體詞
    for cjk_match in _CJK_SPAN_PATTERN.finditer(cleaned):
        raw_span = cjk_match.group(0)
        pieces = [p for p in _CJK_SPLIT_REGEX.split(raw_span) if len(p) >= 2]
        for piece in pieces:
            if piece in _GENERIC_TWO_CHAR_STOP:
                continue
            _add_primary(piece)
            if len(piece) == 2:
                _add_short(piece)
            elif len(piece) == 3:
                _add_fts(piece)
            else:
                # >= 4 字長片段：保留完整詞 + 滑動 3-gram（供 FTS5）+ 頭尾 2-gram（補強複合名詞）
                _add_fts(piece)
                for idx in range(len(piece) - 2):
                    _add_fts(piece[idx : idx + 3])
                _add_short(piece[:2])
                _add_short(piece[-2:])

    return ExtractedQueryTerms(
        fts_terms=tuple(fts_list),
        short_terms=tuple(short_list),
        primary_terms=tuple(primary_list),
    )


def build_fts5_or_query(terms: Sequence[str]) -> str:
    """安全組裝 SQLite FTS5 `MATCH` OR 查詢字串（雙引號轉義，徹底防範運算子語法錯誤）。"""
    quoted: list[str] = []
    for raw in terms:
        cleaned = raw.strip()
        if len(cleaned) < 3:
            continue
        escaped = cleaned.replace('"', '""')
        quoted.append(f'"{escaped}"')
    return " OR ".join(quoted)


def _clean_snippet_text(text: str, *, max_chars: int = 120) -> str:
    """移除 [EMO] 標籤、折疊多餘空白並截斷至精簡長度以節省 Prompt Token。"""
    no_emo = _EMO_TAG_PATTERN.sub("", text)
    compact = " ".join(no_emo.strip().split())
    if len(compact) > max_chars:
        return compact[: max_chars - 1].rstrip() + "…"
    return compact


class FTSMemoryRetriever:
    """跨歷史日記、舊對話與 archived/superseded 核心記憶的 SQLite FTS5 (`trigram`) + 2 字中文混合檢索器。"""

    def __init__(self, database: Database) -> None:
        self._db: Database = database

    @property
    def database(self) -> Database:
        """取得底層資料庫連線管理實例。"""
        return self._db

    async def search(
        self,
        character_id: str,
        query: str,
        *,
        terms: ExtractedQueryTerms | None = None,
        exclude_diary_dates: Collection[str] = (),
        exclude_message_ids: Collection[int] = (),
        exclude_session_id: int | None = None,
        max_diaries: int = 2,
        max_messages: int = 3,
        max_core_memories: int = 2,
        min_score: float = 1.0,
        snippet_max_chars: int = 120,
    ) -> list[RecalledSnippet]:
        """嚴格針對單一 `character_id` 執行雙軌跨歷史檢索並回傳高相關片段。"""
        cid = _require_character_id(character_id)
        extracted = terms if terms is not None else extract_search_terms(query)
        if not extracted.fts_terms and not extracted.short_terms:
            return []

        excluded_dates = set(exclude_diary_dates)
        excluded_msg_ids = {int(mid) for mid in exclude_message_ids}

        core_memory_hits = await self._search_core_memories(
            cid,
            extracted,
            min_score=min_score,
            limit=max_core_memories,
            snippet_max_chars=snippet_max_chars,
        )
        diary_hits = await self._search_diaries(
            cid,
            extracted,
            excluded_dates=excluded_dates,
            min_score=min_score,
            limit=max_diaries,
            snippet_max_chars=snippet_max_chars,
        )
        message_hits = await self._search_messages(
            cid,
            extracted,
            excluded_msg_ids=excluded_msg_ids,
            exclude_session_id=exclude_session_id,
            min_score=min_score,
            limit=max_messages,
            snippet_max_chars=snippet_max_chars,
        )

        # 高密度回憶（核心記憶／日記）與舊對話合併依分數排序呈現
        combined = core_memory_hits + diary_hits + message_hits
        combined.sort(key=lambda item: (item.score, item.date_label, item.row_id), reverse=True)
        return combined

    @staticmethod
    def _score_candidate(
        *,
        body: str,
        keywords: str,
        extracted: ExtractedQueryTerms,
        fts_bm25_bonus: float,
    ) -> tuple[float, list[str]]:
        """統一評分函數：結合 FTS5 BM25、完整實體詞命中、2 字短詞命中與 keywords 欄位加權。"""
        body_lower = body.lower()
        kw_lower = keywords.lower()
        score = fts_bm25_bonus
        matched: list[str] = []
        seen: set[str] = set()

        # 1. 原始高辨識度實體詞命中（如完整「北極星」「無糖熱紅茶」「板橋」「i3-8100」）
        for term in extracted.primary_terms:
            tl = term.lower()
            in_kw = bool(kw_lower and tl in kw_lower)
            in_body = tl in body_lower
            if in_kw or in_body:
                if tl not in seen:
                    seen.add(tl)
                    matched.append(term)
                # 關鍵詞欄位命中給予 2 倍權重；>=3 字實體詞權重高於 2 字詞
                base_weight = 2.0 if len(term) >= 3 else 1.5
                score += base_weight * (1.8 if in_kw else 1.0)

        # 2. 滑動 3-gram 命中（補償部分改寫，如查詢「無糖熱紅茶」命中「熱紅茶」）
        for term in extracted.fts_terms:
            tl = term.lower()
            if tl in seen:
                continue
            if (kw_lower and tl in kw_lower) or (tl in body_lower):
                seen.add(tl)
                matched.append(term)
                score += 1.6 if (kw_lower and tl in kw_lower) else 1.1

        # 3. 2 字中文／短英文詞命中（補強 trigram 盲區）
        for term in extracted.short_terms:
            tl = term.lower()
            if tl in seen:
                continue
            if (kw_lower and tl in kw_lower) or (tl in body_lower):
                seen.add(tl)
                matched.append(term)
                score += 1.8 if (kw_lower and tl in kw_lower) else 1.0

        return round(score, 3), matched

    async def _search_diaries(
        self,
        character_id: str,
        extracted: ExtractedQueryTerms,
        *,
        excluded_dates: set[str],
        min_score: float,
        limit: int,
        snippet_max_chars: int,
    ) -> list[RecalledSnippet]:
        if limit <= 0:
            return []

        candidates: dict[int, tuple[str, str, str, float]] = {}  # id -> (date, body, keywords, bm25_bonus)
        conn = self._db.connection

        # 軌道 A：SQLite FTS5 trigram（針對 >= 3 字詞彙，keywords 欄給 2.0 權重）
        fts_query = build_fts5_or_query(extracted.fts_terms)
        if fts_query:
            async with conn.execute(
                """
                SELECT d.id, d.diary_date,
                       COALESCE(NULLIF(d.content, ''), d.summary) AS body,
                       d.keywords,
                       bm25(diaries_fts, 1.0, 2.0) AS rank
                FROM diaries_fts
                JOIN diaries d ON d.id = diaries_fts.rowid
                WHERE diaries_fts MATCH ? AND d.character_id = ?
                ORDER BY rank ASC
                LIMIT ?
                """,
                (fts_query, character_id, max(10, limit * 4)),
            ) as cursor:
                for row in await cursor.fetchall():
                    row_id = int(row["id"])
                    # SQLite BM25 越負代表越相關，轉成正加分項
                    bm25_bonus = min(1.5, max(0.3, 1.0 / (1.0 + abs(float(row["rank"])))))
                    candidates[row_id] = (
                        str(row["diary_date"]),
                        str(row["body"] or ""),
                        str(row["keywords"] or ""),
                        bm25_bonus,
                    )

        # 軌道 B：2 字詞精準子字串檢索（固定執行，不因 FTS5 有部分結果而跳過！）
        if extracted.short_terms:
            like_clauses = " OR ".join(
                "(LOWER(COALESCE(NULLIF(content, ''), summary)) LIKE ? OR LOWER(keywords) LIKE ?)"
                for _ in extracted.short_terms
            )
            params: list[object] = [character_id]
            for term in extracted.short_terms:
                pattern = f"%{term.lower()}%"
                params.extend([pattern, pattern])
            params.append(max(10, limit * 4))

            async with conn.execute(
                f"""
                SELECT id, diary_date,
                       COALESCE(NULLIF(content, ''), summary) AS body,
                       keywords
                FROM diaries
                WHERE character_id = ? AND ({like_clauses})
                ORDER BY diary_date DESC, id DESC
                LIMIT ?
                """,
                params,
            ) as cursor:
                for row in await cursor.fetchall():
                    row_id = int(row["id"])
                    if row_id not in candidates:
                        candidates[row_id] = (
                            str(row["diary_date"]),
                            str(row["body"] or ""),
                            str(row["keywords"] or ""),
                            0.0,
                        )

        results: list[RecalledSnippet] = []
        for row_id, (diary_date, body, keywords, bm25_bonus) in candidates.items():
            if diary_date in excluded_dates or not body.strip():
                continue
            score, matched = self._score_candidate(
                body=body,
                keywords=keywords,
                extracted=extracted,
                fts_bm25_bonus=bm25_bonus,
            )
            if score < min_score or not matched:
                continue
            results.append(
                RecalledSnippet(
                    source="diary",
                    row_id=row_id,
                    character_id=character_id,
                    score=score,
                    date_label=diary_date,
                    content=_clean_snippet_text(body, max_chars=snippet_max_chars),
                    matched_terms=tuple(matched),
                )
            )

        results.sort(key=lambda item: (item.score, item.date_label, item.row_id), reverse=True)
        return results[:limit]

    async def _search_messages(
        self,
        character_id: str,
        extracted: ExtractedQueryTerms,
        *,
        excluded_msg_ids: set[int],
        exclude_session_id: int | None = None,
        min_score: float,
        limit: int,
        snippet_max_chars: int,
    ) -> list[RecalledSnippet]:
        if limit <= 0:
            return []

        candidates: dict[int, tuple[int, str, str, str, float]] = {}
        conn = self._db.connection
        excluded_sid = int(exclude_session_id) if exclude_session_id is not None else None

        # 軌道 A：SQLite FTS5 trigram（針對 >= 3 字詞彙，直接排除當前活躍 Session 避免重撈剛講完的話）
        fts_query = build_fts5_or_query(extracted.fts_terms)
        if fts_query:
            fts_params: list[object] = [fts_query, character_id]
            session_filter_sql = ""
            if excluded_sid is not None:
                session_filter_sql = "AND m.session_id != ?"
                fts_params.append(excluded_sid)
            fts_params.append(max(16, limit * 5))

            async with conn.execute(
                f"""
                SELECT m.id, m.session_id, m.role, m.content, m.created_at,
                       bm25(chat_messages_fts) AS rank
                FROM chat_messages_fts
                JOIN chat_messages m ON m.id = chat_messages_fts.rowid
                WHERE chat_messages_fts MATCH ? AND m.character_id = ? AND m.is_ephemeral = 0 {session_filter_sql}
                ORDER BY rank ASC
                LIMIT ?
                """,
                fts_params,
            ) as cursor:
                for row in await cursor.fetchall():
                    row_id = int(row["id"])
                    bm25_bonus = min(1.5, max(0.3, 1.0 / (1.0 + abs(float(row["rank"])))))
                    candidates[row_id] = (
                        int(row["session_id"]),
                        str(row["role"]),
                        str(row["content"] or ""),
                        str(row["created_at"])[:10],
                        bm25_bonus,
                    )

        # 軌道 B：2 字詞精準子字串檢索（固定執行，修補 trigram 2 字中文盲區）
        if extracted.short_terms:
            like_clauses = " OR ".join("LOWER(content) LIKE ?" for _ in extracted.short_terms)
            params: list[object] = [character_id]
            session_filter_sql = ""
            if excluded_sid is not None:
                session_filter_sql = "AND session_id != ?"
                params.append(excluded_sid)
            for term in extracted.short_terms:
                params.append(f"%{term.lower()}%")
            params.append(max(16, limit * 5))

            async with conn.execute(
                f"""
                SELECT id, session_id, role, content, created_at
                FROM chat_messages
                WHERE character_id = ? AND is_ephemeral = 0 {session_filter_sql} AND ({like_clauses})
                ORDER BY id DESC
                LIMIT ?
                """,
                params,
            ) as cursor:
                for row in await cursor.fetchall():
                    row_id = int(row["id"])
                    if row_id not in candidates:
                        candidates[row_id] = (
                            int(row["session_id"]),
                            str(row["role"]),
                            str(row["content"] or ""),
                            str(row["created_at"])[:10],
                            0.0,
                        )

        results: list[RecalledSnippet] = []
        for row_id, (session_id, role, content, date_label, bm25_bonus) in candidates.items():
            if row_id in excluded_msg_ids or (excluded_sid is not None and session_id == excluded_sid):
                continue
            cleaned = _clean_snippet_text(content, max_chars=snippet_max_chars)
            if not cleaned:
                continue
            score, matched = self._score_candidate(
                body=cleaned,
                keywords="",
                extracted=extracted,
                fts_bm25_bonus=bm25_bonus,
            )
            if score < min_score or not matched:
                continue
            results.append(
                RecalledSnippet(
                    source="message",
                    row_id=row_id,
                    character_id=character_id,
                    score=score,
                    date_label=date_label,
                    content=cleaned,
                    matched_terms=tuple(matched),
                    role=role,
                    session_id=session_id,
                )
            )

        results.sort(key=lambda item: (item.score, item.row_id), reverse=True)
        return results[:limit]

    async def _search_core_memories(
        self,
        character_id: str,
        extracted: ExtractedQueryTerms,
        *,
        min_score: float,
        limit: int,
        snippet_max_chars: int,
    ) -> list[RecalledSnippet]:
        """雙軌檢索指定角色處於 archived / superseded 的歷史核心記憶（絕不撈 retired 或重複撈 active）。"""
        if limit <= 0:
            return []

        # id -> (status, body, keywords, date_label, bm25_bonus)
        candidates: dict[int, tuple[str, str, str, str, float]] = {}
        conn = self._db.connection

        # 軌道 A：SQLite FTS5 trigram（針對 >= 3 字詞彙，keywords 欄給 2.0 權重）
        fts_query = build_fts5_or_query(extracted.fts_terms)
        if fts_query:
            async with conn.execute(
                """
                SELECT cm.id, cm.status, cm.content, cm.keywords,
                       COALESCE(cm.last_mentioned_at, cm.updated_at) AS ref_ts,
                       bm25(core_memory_fts, 1.0, 2.0) AS rank
                FROM core_memory_fts
                JOIN core_memory cm ON cm.id = core_memory_fts.rowid
                WHERE core_memory_fts MATCH ?
                  AND cm.character_id = ?
                  AND cm.status IN ('archived', 'superseded')
                ORDER BY rank ASC
                LIMIT ?
                """,
                (fts_query, character_id, max(10, limit * 4)),
            ) as cursor:
                for row in await cursor.fetchall():
                    row_id = int(row["id"])
                    bm25_bonus = min(1.5, max(0.3, 1.0 / (1.0 + abs(float(row["rank"])))))
                    candidates[row_id] = (
                        str(row["status"]),
                        str(row["content"] or ""),
                        str(row["keywords"] or ""),
                        str(row["ref_ts"] or "")[:10],
                        bm25_bonus,
                    )

        # 軌道 B：2 字詞精準子字串檢索（固定執行，修補 trigram 2 字中文盲區）
        if extracted.short_terms:
            like_clauses = " OR ".join(
                "(LOWER(content) LIKE ? OR LOWER(keywords) LIKE ?)"
                for _ in extracted.short_terms
            )
            params: list[object] = [character_id]
            for term in extracted.short_terms:
                pattern = f"%{term.lower()}%"
                params.extend([pattern, pattern])
            params.append(max(10, limit * 4))

            async with conn.execute(
                f"""
                SELECT id, status, content, keywords,
                       COALESCE(last_mentioned_at, updated_at) AS ref_ts
                FROM core_memory
                WHERE character_id = ?
                  AND status IN ('archived', 'superseded')
                  AND ({like_clauses})
                ORDER BY weight DESC, id DESC
                LIMIT ?
                """,
                params,
            ) as cursor:
                for row in await cursor.fetchall():
                    row_id = int(row["id"])
                    if row_id not in candidates:
                        candidates[row_id] = (
                            str(row["status"]),
                            str(row["content"] or ""),
                            str(row["keywords"] or ""),
                            str(row["ref_ts"] or "")[:10],
                            0.0,
                        )

        results: list[RecalledSnippet] = []
        for row_id, (mem_status, body, keywords, date_label, bm25_bonus) in candidates.items():
            cleaned = _clean_snippet_text(body, max_chars=snippet_max_chars)
            if not cleaned:
                continue
            score, matched = self._score_candidate(
                body=body,
                keywords=keywords,
                extracted=extracted,
                fts_bm25_bonus=bm25_bonus,
            )
            if score < min_score or not matched:
                continue
            results.append(
                RecalledSnippet(
                    source="core_memory",
                    row_id=row_id,
                    character_id=character_id,
                    score=score,
                    date_label=date_label,
                    content=cleaned,
                    matched_terms=tuple(matched),
                    memory_status=mem_status,
                )
            )

        results.sort(key=lambda item: (item.score, item.date_label, item.row_id), reverse=True)
        return results[:limit]
