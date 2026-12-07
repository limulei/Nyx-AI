"""零延遲規則式 Retrieval Gate（按需跨歷史召回門控器）。

借鏡 `waku-agent` 的 Retrieval Gate 概念，針對 Nyx 低延遲與零向量庫前提進行本地化調校：
- **零額外 LLM 呼叫、零額外 TTFT 延遲**：純規則與本機 SQLite FTS5，平均耗時 < 2 ms。
- **防過度解讀（Anti-Over-Interpretation）**：
  1. 純寒暄、短回應或無實質檢索詞時直接放行（0 次 DB 查詢、0 額外 Token）。
  2. 若使用者明確使用「回顧提示詞」（如「還記得」「上次」「之前」「上個月」），採寬鬆門檻最大化召回率。
  3. 若無明顯回顧語氣（隱性提及舊話題），要求較高相關度門檻（命中 >=3 字 FTS5、日記關鍵詞或多個詞彙），
     避免日常閒聊被不相關舊記憶汙染。
- **零重複 Token**：自動排除已在 Prompt 中的最近 3 天日記與當前活躍 8 輪訊息，並嚴格限制總注入字數。
"""

from __future__ import annotations

import re
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from nyx.memory.fts_retriever import (
    ExtractedQueryTerms,
    FTSMemoryRetriever,
    RecalledSnippet,
    extract_search_terms,
)
from nyx.memory.long_term_store import LongTermMemoryStore

# 純寒暄／簡短回應快速排除表（完全跳過 DB 檢索）
_SMALLTALK_EXACT: frozenset[str] = frozenset(
    {
        "早", "早安", "午安", "晚安", "安安", "嗨", "哈囉", "你好", "您好", "哈嘍",
        "謝謝", "感謝", "好喔", "好的", "好啊", "好", "嗯", "嗯嗯", "收到", "了解",
        "明白", "知道", "知道了", "沒事", "沒問題", "哈哈", "哈哈哈", "笑死",
        "掰掰", "再見", "晚點聊", "辛苦了", "加油", "ok", "okay", "hi", "hello",
        "thanks", "thx", "bye", "goodmorning", "goodnight",
    }
)

# 明確時間回顧／歷史查詢提示語（命中時放寬相關度門檻以拉高召回率）
_RECALL_CUE_PHRASES: tuple[str, ...] = (
    "還記得", "記不記得", "記得嗎", "上次", "之前", "以前", "上個月", "上週",
    "上禮拜", "那時候", "那次", "說過", "提過", "聊過", "買過", "去過", "吃過",
    "喝過", "外號", "叫什麼", "在哪裡", "住哪", "幫我找", "查一下", "回憶",
    "日記", "曾經", "考考你", "以前說", "之前說", "上回",
)

_PUNCT_STRIP_PATTERN = re.compile(r"[\s，。！？!?,.;:：；、~～…—\-「」『』()（）\[\]【】\"']+")


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    """單次 Retrieval Gate 的決策、命中片段與效能指標。"""

    triggered: bool
    reason: str
    has_recall_cue: bool
    extracted_terms: ExtractedQueryTerms
    snippets: tuple[RecalledSnippet, ...]
    formatted_block: str
    latency_ms: float


def format_recalled_snippets(
    snippets: Sequence[RecalledSnippet] | tuple[RecalledSnippet, ...],
    *,
    max_total_chars: int = 420,
) -> str:
    """將按需喚醒的跨歷史片段格式化為精簡區塊，並嚴格控管總字數上限以省 Token。"""
    if not snippets:
        return ""

    lines: list[str] = []
    used_chars = 0
    for item in snippets:
        if item.source == "core_memory":
            tag = "[已變更舊偏好]" if item.memory_status == "superseded" else "[歷史記憶]"
            line = f"- {tag} {item.content}"
        elif item.source == "diary":
            line = f"- [歷史日記 {item.date_label}] {item.content}"
        else:
            speaker = "使用者" if item.role == "user" else ("角色" if item.role == "assistant" else "系統")
            line = f"- [歷史對話 {item.date_label}] {speaker}：{item.content}"

        if lines and (used_chars + len(line) > max_total_chars):
            break
        lines.append(line)
        used_chars += len(line)

    if not lines:
        return ""
    return "【按需喚醒的跨歷史回憶（FTS5）】\n" + "\n".join(lines)


class MemoryRetrievalGate:
    """零延遲規則式按需記憶門控器（串接 `FTSMemoryRetriever`）。"""

    def __init__(
        self,
        retriever: FTSMemoryRetriever,
        *,
        max_diaries: int = 2,
        max_messages: int = 3,
        max_core_memories: int = 2,
        min_score_with_cue: float = 1.0,
        min_score_without_cue: float = 2.0,
        max_total_chars: int = 420,
    ) -> None:
        self._retriever: FTSMemoryRetriever = retriever
        self._max_diaries: int = max_diaries
        self._max_messages: int = max_messages
        self._max_core_memories: int = max_core_memories
        self._min_score_with_cue: float = min_score_with_cue
        self._min_score_without_cue: float = min_score_without_cue
        self._max_total_chars: int = max_total_chars

    @staticmethod
    def _has_recall_cue(text: str) -> bool:
        return any(cue in text for cue in _RECALL_CUE_PHRASES)

    @staticmethod
    def _is_pure_smalltalk(text: str) -> bool:
        compact = _PUNCT_STRIP_PATTERN.sub("", text).lower()
        if not compact:
            return True
        if compact in _SMALLTALK_EXACT:
            return True
        return len(compact) < 4

    async def retrieve(
        self,
        character_id: str,
        user_text: str,
        *,
        exclude_diary_dates: Collection[str] = (),
        exclude_message_ids: Collection[int] = (),
        exclude_session_id: int | None = None,
        reinforce_recalled: bool = True,
        now: datetime | None = None,
    ) -> RetrievalResult:
        """評估是否需要跨歷史檢索；通過門控才查詢 FTS5 並回傳精簡回憶區塊。

        當命中 `archived` 狀態的核心記憶且 `reinforce_recalled=True` 時，自動刷新
        `last_mentioned_at` 並強化權重（`+0.5`，回升至 `>= 0.5` 時自動重新轉回 `active`）。
        """
        started = time.perf_counter()
        cleaned = user_text.strip()
        has_cue = self._has_recall_cue(cleaned)

        # 1. 快速放行純寒暄與過短句（0 DB 查詢、0 額外 Token）
        if not has_cue and self._is_pure_smalltalk(cleaned):
            elapsed = round((time.perf_counter() - started) * 1000.0, 3)
            return RetrievalResult(
                triggered=False,
                reason="skip_smalltalk",
                has_recall_cue=False,
                extracted_terms=ExtractedQueryTerms((), (), ()),
                snippets=(),
                formatted_block="",
                latency_ms=elapsed,
            )

        # 2. 切出中文＋英文檢索詞
        extracted = extract_search_terms(cleaned)
        if not extracted.fts_terms and not extracted.short_terms:
            elapsed = round((time.perf_counter() - started) * 1000.0, 3)
            return RetrievalResult(
                triggered=False,
                reason="skip_no_terms",
                has_recall_cue=has_cue,
                extracted_terms=extracted,
                snippets=(),
                formatted_block="",
                latency_ms=elapsed,
            )

        # 3. 依是否含明確回顧語氣動態套用門檻，防過度解讀
        min_score = self._min_score_with_cue if has_cue else self._min_score_without_cue
        hits = await self._retriever.search(
            character_id,
            cleaned,
            terms=extracted,
            exclude_diary_dates=exclude_diary_dates,
            exclude_message_ids=exclude_message_ids,
            exclude_session_id=exclude_session_id,
            max_diaries=self._max_diaries,
            max_messages=self._max_messages,
            max_core_memories=self._max_core_memories,
            min_score=min_score,
        )

        # 4. 針對成功召回的 archived / superseded 核心記憶執行提取強化與喚醒
        if hits and reinforce_recalled:
            recalled_core_ids = [
                item.row_id for item in hits if item.source == "core_memory"
            ]
            if recalled_core_ids:
                await LongTermMemoryStore(self._retriever.database).reinforce_recalled_core_memories(
                    character_id,
                    recalled_core_ids,
                    now=now,
                )

        formatted = format_recalled_snippets(hits, max_total_chars=self._max_total_chars)
        elapsed = round((time.perf_counter() - started) * 1000.0, 3)

        if not hits or not formatted:
            return RetrievalResult(
                triggered=False,
                reason="no_relevant_hits",
                has_recall_cue=has_cue,
                extracted_terms=extracted,
                snippets=(),
                formatted_block="",
                latency_ms=elapsed,
            )

        return RetrievalResult(
            triggered=True,
            reason="recall_cue_hit" if has_cue else "topic_match_hit",
            has_recall_cue=has_cue,
            extracted_terms=extracted,
            snippets=tuple(hits),
            formatted_block=formatted,
            latency_ms=elapsed,
        )
