"""為 TTS（如 Genie-TTS / GPT-SoVITS）與前端 Live2D 情緒同步設計的串流切句器。

核心能力：
1. 結構化輸出 `SpeechChunk`：提供乾淨 TTS 純文字、原始文字、顯式切換之 `emotion`（供 Live2D，無切換為 `None`）、
   繼承延續之 `effective_emotion`（供 TTS 參考音選擇）、遞增 `chunk_id`、切分邊界（`boundary_kind`）、
   預設停頓（`pause_after_ms`）、轉折強度（`transition`）與下一句預告情緒（`next_emotion`）。
2. 跨 chunk 安全的 `[EMO <tag>]`（亦兼容 `[EMO:<tag>]`）標籤緩衝解析與純文字剝離。
3. 針對語音合成優化的切分策略：
   - 強切點：`。！？!?\n` 與省略號（自動合併連續標點如 `！？`、`...`，並防止切斷小數點如 `3.13`）。
   - 最短長度保護（預設 `min_chars=6`）：避免切出過短破碎片段造成 TTS 語音異常。
   - 長句軟切點（預設 `soft_max_chars=25`，首句加速 `first_chunk_soft_max=15`）：於弱標點（`，、；,;：`）提前切出以降低首句延遲。
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal

# 支援 `[EMO angry]` 與角色卡 `[EMO:SIGH]` 兩種格式，標籤統一轉為小寫
EMO_TAG_PATTERN = re.compile(r"^\[EMO(?::|\s+)\s*([A-Za-z0-9_-]+)\s*\]$", re.IGNORECASE)

# 內部標籤緩衝最大長度保護（避免未閉合的 `[` 卡住串流輸出）
MAX_TAG_BUFFER_LENGTH = 32

# 強切點標點（句末與換行）
STRONG_PUNCT: frozenset[str] = frozenset("。！？!?\n…")

# 長句軟切點標點（弱停頓）
WEAK_PUNCT: frozenset[str] = frozenset("，、；,;：")

# 緊接在標點後應隨同歸屬前一句的右括號／右引號
CLOSING_QUOTES: frozenset[str] = frozenset("」』”’\"')）】》")

BoundaryState = Literal["none", "strong", "dot", "weak"]
ChunkBoundaryKind = Literal["weak", "strong", "emotion_shift", "final"]
ChunkTransitionKind = Literal["none", "soft", "sharp_shift"]

# 預設動態停頓毫秒數（實際輸出時可再由 EmotionResolver 依角色 VAD 距離細調）
DEFAULT_WEAK_PAUSE_MS: int = 175
DEFAULT_STRONG_PAUSE_MS: int = 320
DEFAULT_EMOTION_SHIFT_PAUSE_MS: int = 380


@dataclass(frozen=True, slots=True)
class SpeechChunk:
    """串流切句器輸出的單段語音／表情結構化單元。

    注意：額外排程中繼欄位採 `compare=False`，以完全相容既有的 `SpeechChunk(text, raw_text, emotion)` 相等比對。
    """

    text: str
    raw_text: str
    emotion: str | None = None
    chunk_id: int = field(default=0, compare=False)
    effective_emotion: str = field(default="neutral", compare=False)
    boundary_kind: ChunkBoundaryKind = field(default="strong", compare=False)
    pause_after_ms: int = field(default=DEFAULT_STRONG_PAUSE_MS, compare=False)
    transition: ChunkTransitionKind = field(default="none", compare=False)
    next_emotion: str | None = field(default=None, compare=False)


def _normalize_tts_text(raw: str) -> str:
    """清理交給 TTS 的純文字：將內部換行折疊為空白並去除頭尾空白。"""
    collapsed = re.sub(r"[ \t]*\r?\n+[ \t]*", " ", raw)
    return collapsed.strip()


class SpeechStreamChunker:
    """狀態機式的串流切句與 `[EMO]` 表情標籤解析器。

    可逐段呼叫 `feed(delta)` 接收 LLM 串流片段，串流結束時務必呼叫 `flush()` 取出殘餘文字。
    支援首句加速策略：第一個分句採用較低的 `first_chunk_soft_max`（預設 15 字），
    讓 TTS 能盡快開口，後續分句則採用 `soft_max_chars`（預設 25 字）兼顧語調連貫。
    """

    def __init__(
        self,
        *,
        min_chars: int = 6,
        soft_max_chars: int = 25,
        first_chunk_soft_max: int = 15,
    ) -> None:
        if min_chars < 1:
            raise ValueError("min_chars 必須大於等於 1")
        if soft_max_chars < min_chars:
            raise ValueError("soft_max_chars 不可小於 min_chars")
        if first_chunk_soft_max < min_chars:
            raise ValueError("first_chunk_soft_max 不可小於 min_chars")

        self._min_chars: int = min_chars
        self._soft_max_chars: int = soft_max_chars
        self._first_chunk_soft_max: int = min(first_chunk_soft_max, soft_max_chars)
        self._emitted_count: int = 0

        # [EMO ...] 標籤暫存狀態
        self._in_tag: bool = False
        self._tag_buf: str = ""

        # 目前累積中的句子緩衝
        self._clean_buf: str = ""
        self._raw_buf: str = ""
        # 本句是否顯式出現新標籤（供 Live2D：無切換維持 None 不重置表情）
        self._current_emotion: str | None = None
        # 本輪目前持續生效的情緒（供 TTS：跨句繼承，未出現過則為 None -> "neutral"）
        self._active_emotion: str | None = None
        self._boundary_state: BoundaryState = "none"

    def _active_soft_max(self) -> int:
        """首句使用較低的軟切門檻以降低 TTS 首句等待時間，後續分句則恢復一般門檻。"""
        if self._emitted_count == 0:
            return self._first_chunk_soft_max
        return self._soft_max_chars

    def _clean_len(self) -> int:
        """回傳目前緩衝區去除頭尾空白後的有效字元數。"""
        return len(_normalize_tts_text(self._clean_buf))

    def _emit_current(
        self,
        emitted: list[SpeechChunk],
        *,
        boundary_kind: ChunkBoundaryKind = "strong",
        next_emotion: str | None = None,
    ) -> None:
        """將目前緩衝區整理為 SpeechChunk 並重置緩衝狀態。"""
        clean_text = _normalize_tts_text(self._clean_buf)
        if clean_text:
            self._emitted_count += 1
            effective_emo = self._current_emotion or self._active_emotion or "neutral"
            if boundary_kind == "final":
                pause_ms = 0
                transition: ChunkTransitionKind = "none"
            elif boundary_kind == "emotion_shift":
                pause_ms = DEFAULT_EMOTION_SHIFT_PAUSE_MS
                transition = "soft"
            elif boundary_kind == "weak":
                pause_ms = DEFAULT_WEAK_PAUSE_MS
                transition = "none"
            else:
                pause_ms = DEFAULT_STRONG_PAUSE_MS
                transition = "none"

            emitted.append(
                SpeechChunk(
                    text=clean_text,
                    raw_text=self._raw_buf,
                    emotion=self._current_emotion,
                    chunk_id=self._emitted_count,
                    effective_emotion=effective_emo,
                    boundary_kind=boundary_kind,
                    pause_after_ms=pause_ms,
                    transition=transition,
                    next_emotion=next_emotion,
                )
            )
        self._clean_buf = ""
        self._raw_buf = ""
        self._current_emotion = None
        self._boundary_state = "none"

    def _handle_emo_tag(self, raw_tag: str, tag_value: str, emitted: list[SpeechChunk]) -> None:
        """處理已完整解析的 `[EMO ...]` 標籤。

        - 若目前緩衝區已處於句尾邊界（或已有文字且有效情緒切換），先吐出前一句並標記 `emotion_shift` 與 `next_emotion`。
        - 標籤本身僅保留在 `raw_text`，絕不寫入給 TTS 用的 `text`。
        """
        normalized_tag = tag_value.strip().lower()
        has_text = self._clean_len() > 0
        prev_effective = self._current_emotion or self._active_emotion
        is_emotion_changed = prev_effective is not None and prev_effective != normalized_tag

        if has_text and (
            self._boundary_state in ("strong", "weak")
            or is_emotion_changed
        ):
            if is_emotion_changed or (prev_effective is None and normalized_tag != "neutral"):
                b_kind: ChunkBoundaryKind = "emotion_shift"
                next_emo: str | None = normalized_tag
            elif self._boundary_state == "weak":
                b_kind = "weak"
                next_emo = None
            else:
                b_kind = "strong"
                next_emo = None
            self._emit_current(emitted, boundary_kind=b_kind, next_emotion=next_emo)

        self._current_emotion = normalized_tag
        self._active_emotion = normalized_tag
        self._raw_buf += raw_tag

    def _feed_normal_text(self, text: str, emitted: list[SpeechChunk]) -> None:
        """將一般非標籤文字逐字送入標點邊界狀態機。"""
        for ch in text:
            self._feed_text_char(ch, emitted)

    def _feed_text_char(self, ch: str, emitted: list[SpeechChunk]) -> None:
        """處理單一文字字元的邊界判斷與切分邏輯。"""
        # 1. 上一個字元為強切點（。！？!?\n… 或確認的省略號 ..）
        if self._boundary_state == "strong":
            if ch in STRONG_PUNCT or ch == "." or ch in CLOSING_QUOTES:
                self._clean_buf += ch
                self._raw_buf += ch
                return
            if self._clean_len() >= self._min_chars:
                self._emit_current(emitted, boundary_kind="strong")
            else:
                self._boundary_state = "none"

        # 2. 上一個字元為單一 ASCII 句點 '.'（需區分小數點 3.13、檔名 config.py、省略號 ... 與英文句末）
        elif self._boundary_state == "dot":
            if ch == "." or ch in STRONG_PUNCT:
                # 連續點號（.. / ...）升級為強切點並繼續吸收後續點號
                self._clean_buf += ch
                self._raw_buf += ch
                self._boundary_state = "strong"
                return
            if ch.isalnum():
                # 後接數字或字母（如 3.13、v3.13.5、config.py），絕不切斷
                self._clean_buf += ch
                self._raw_buf += ch
                self._boundary_state = "none"
                return
            if ch in CLOSING_QUOTES:
                self._clean_buf += ch
                self._raw_buf += ch
                self._boundary_state = "strong"
                return
            # 單一點號後接空白或非英數字元（如英文句尾 "Hello world. Next"）
            if self._clean_len() >= self._min_chars:
                self._emit_current(emitted, boundary_kind="strong")
            else:
                self._boundary_state = "none"

        # 3. 上一個字元為長句狀態下的弱標點（，、；,;：）
        elif self._boundary_state == "weak":
            # 防止切斷數字千分位逗號（如 1,000）
            if (
                len(self._clean_buf) >= 2
                and self._clean_buf[-1] == ","
                and self._clean_buf[-2].isdigit()
                and ch.isdigit()
            ):
                self._clean_buf += ch
                self._raw_buf += ch
                self._boundary_state = "none"
                return
            if ch in STRONG_PUNCT or ch == ".":
                self._clean_buf += ch
                self._raw_buf += ch
                self._boundary_state = "strong"
                return
            if ch in WEAK_PUNCT or ch in CLOSING_QUOTES:
                self._clean_buf += ch
                self._raw_buf += ch
                return
            self._emit_current(emitted, boundary_kind="weak")

        # 4. 寫入目前字元並更新邊界狀態
        self._clean_buf += ch
        self._raw_buf += ch

        if ch in STRONG_PUNCT:
            self._boundary_state = "strong"
        elif ch == ".":
            self._boundary_state = "dot"
        elif ch in WEAK_PUNCT and self._clean_len() >= self._active_soft_max():
            self._boundary_state = "weak"

    def feed(self, delta: str) -> list[SpeechChunk]:
        """輸入一段新的 LLM 串流文字，回傳此步驟已可送往 TTS 的所有完整 SpeechChunk。"""
        emitted: list[SpeechChunk] = []

        for ch in delta:
            if self._in_tag:
                if ch == "[":
                    # 遇見巢狀 `[`，表示前一段不是合法標籤，先當作一般文字送出
                    pending = self._tag_buf
                    self._tag_buf = "["
                    self._feed_normal_text(pending, emitted)
                    continue

                self._tag_buf += ch
                if ch == "]":
                    raw_tag = self._tag_buf
                    self._in_tag = False
                    self._tag_buf = ""
                    match = EMO_TAG_PATTERN.match(raw_tag)
                    if match:
                        self._handle_emo_tag(raw_tag, match.group(1), emitted)
                    else:
                        self._feed_normal_text(raw_tag, emitted)
                elif ch == "\n" or len(self._tag_buf) > MAX_TAG_BUFFER_LENGTH:
                    # 超過標籤合理長度或跨行，判定為一般文字並立即釋放緩衝
                    raw_text = self._tag_buf
                    self._in_tag = False
                    self._tag_buf = ""
                    self._feed_normal_text(raw_text, emitted)
            else:
                if ch == "[":
                    self._in_tag = True
                    self._tag_buf = "["
                else:
                    self._feed_text_char(ch, emitted)

        return emitted

    def flush(self) -> list[SpeechChunk]:
        """串流結束時強制輸出緩衝區內所有剩餘文字（即使不足 `min_chars`）。"""
        emitted: list[SpeechChunk] = []

        if self._in_tag:
            dangling = self._tag_buf
            self._in_tag = False
            self._tag_buf = ""
            self._feed_normal_text(dangling, emitted)

        self._emit_current(emitted, boundary_kind="final")
        return emitted


async def iter_speech_chunks(
    text_stream: AsyncIterator[str],
    *,
    min_chars: int = 6,
    soft_max_chars: int = 25,
    first_chunk_soft_max: int = 15,
) -> AsyncIterator[SpeechChunk]:
    """將非同步文字串流轉換為適合 TTS 與立繪表情驅動的 `SpeechChunk` 串流。"""
    chunker = SpeechStreamChunker(
        min_chars=min_chars,
        soft_max_chars=soft_max_chars,
        first_chunk_soft_max=first_chunk_soft_max,
    )
    async for delta in text_stream:
        if not delta:
            continue
        for chunk in chunker.feed(delta):
            yield chunk
    for chunk in chunker.flush():
        yield chunk
