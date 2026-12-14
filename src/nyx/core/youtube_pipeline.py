"""YouTube 影片零轉碼下載、三層字幕分流、批次翻譯＋滾動摘要與軟字幕封裝管線。

核心設計原則：
1. **全程盡量零轉碼（Zero-Transcoding First）**：
   - 下載合併一律使用 `yt-dlp --merge-output-format mkv`（直接流複製，禁止重編碼）。
   - 抽音軌給 Groq Whisper 時使用 `ffmpeg -vn -c:a copy` 零轉碼直出；
     僅當音檔超過 24MB（對齊 Groq 免費方案 25MB 上限）時，才退回重壓為 16kHz 單聲道 32kbps MP3；
     若極端長片壓縮後仍超過 24MB，則以 `ffmpeg -f segment` 切段送出並依偏移量拼接回單一 SRT。
   - 內封軟字幕一律使用 `ffmpeg -c copy` 寫入 `.mkv`（禁止轉 `.mp4` 或燒錄硬字幕）。
2. **暫存隔離與跨裝置安全搬移**：
   - 所有中繼檔統一置於 `/tmp/nyx_yt/<job_id>/`（跨平台預設 `tempfile.gettempdir()/nyx_yt`），
     成品封裝完成後再一次性安全移入 `YOUTUBE_OUTPUT_DIR` 並清除暫存目錄。
3. **翻譯與滾動摘要合併（0 額外 API 呼叫）**：
   - 剝離時間軸批次送出「編號 + 台詞」JSON，每批 30～50 句由背景便宜模型（`thinking_budget=0`）
     同步回傳 `translations`、`running_summary` 與 `keywords`，跨批次傳遞確保專有名詞一致，
     最後一批結果直接寫入隔離的 `ExternalKnowledgeStore`（`knowledge_notes`，走既有 FTS5 索引）。
4. **獨立每日影片配額**：
   - 以 `YouTubeDailyQuotaGuard` 獨立控管每日處理影片上限，不與 DreamCycle / TrendRadar 的
     `DailyLLMBudgetGuard` 互相擠壓。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from nyx.llm.base import BaseLLMProvider
from nyx.llm.http_ipv4 import build_ipv4_httpx_async_client
from nyx.llm.types import ChatMessage, LLMGenerateOptions
from nyx.llm.usage import use_usage_context
from nyx.memory.external_store import ExternalKnowledgeStore, KnowledgeNoteItem

logger = logging.getLogger(__name__)

# --- 常數定義 ---
GROQ_TRANSCRIPTION_URL: str = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_WHISPER_MODEL: str = "whisper-large-v3"
# 對齊 Groq 免費方案 25MB 單檔上限，留 1MB 安全緩衝
GROQ_MAX_AUDIO_BYTES: int = 24 * 1024 * 1024
# 壓縮後 32kbps MP3 單段切分秒數（3600 秒 ≈ 14.4MB，遠低於 24MB）
DEFAULT_SEGMENT_DURATION_SECONDS: int = 3600
# 新版帶標點與大小寫之英文自動字幕基準日（YYYYMMDD）
NEW_AUTO_EN_CUTOFF_DATE: str = "20260204"
# Whisper 極短鬼打牆重複句時長門檻（秒）
WHISPER_SHORT_DUPLICATE_MAX_SECONDS: float = 0.3
# 字級校準與超長 segment 安全切分門檻（語意優先，嚴禁從詞中間硬切）
SEGMENT_SPLIT_MAX_CHARS: int = 32
SEGMENT_SPLIT_MAX_DURATION_SECONDS: float = 5.5
SEGMENT_SAFE_PAUSE_SECONDS: float = 0.50
SEGMENT_COMMA_MIN_SIDE_CHARS: int = 6
# 保留既有常數別名維持相容
WORD_REGROUP_MAX_CHARS: int = SEGMENT_SPLIT_MAX_CHARS
WORD_REGROUP_MAX_WORDS: int = 18
WORD_REGROUP_MAX_DURATION_SECONDS: float = SEGMENT_SPLIT_MAX_DURATION_SECONDS
# 翻譯後單條繁體中文譯文防爆行上限（僅於標點或空白處拆分，無則保留原句不硬切）
TRANSLATED_CUE_MAX_CHARS: int = 28
# 相鄰字幕重疊修剪緩衝（秒）
CUE_OVERLAP_TRIM_GAP_SECONDS: float = 0.05
# 批次翻譯每批句數（放大批次至 80～100 句以大幅減少往返次數與前綴重複）
DEFAULT_TRANSLATION_BATCH_SIZE: int = 90
# 並發翻譯上限（Semaphore）
DEFAULT_TRANSLATION_CONCURRENCY: int = 4
# 軌道 B（隱式 Prompt Cache 兩波並發）靜態前綴 Token 區間：
# 下限 4,500 確保穩跨 Gemini 3.x 4,096 門檻；上限 15,000 避免超長片 Miss 反虧與定位失準
IMPLICIT_CACHE_MIN_PREFIX_TOKENS: int = 4500
IMPLICIT_CACHE_MAX_PREFIX_TOKENS: int = 15000
# Wave 2 首尾句定位錨點字數
ANCHOR_PREVIEW_CHARS: int = 15
# 影片簡介注入翻譯 Prompt 之截斷上限
DEFAULT_DESCRIPTION_MAX_CHARS: int = 500

ALLOWED_YOUTUBE_HOSTS: frozenset[str] = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "www.youtu.be",
    }
)

YouTubeJobStatus = Literal[
    "queued",
    "fetching",
    "downloading",
    "subtitles",
    "transcribing",
    "translating",
    "muxing",
    "saving",
    "done",
    "failed",
]

SubtitleSourceKind = Literal["manual_subtitles", "auto_en_v2", "groq_whisper"]

_SRT_TIME_RE = re.compile(
    r"(?P<h1>\d{1,2}):(?P<m1>\d{2}):(?P<s1>\d{2})[,.](?P<ms1>\d{1,3})\s*-->\s*"
    r"(?P<h2>\d{1,2}):(?P<m2>\d{2}):(?P<s2>\d{2})[,.](?P<ms2>\d{1,3})"
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PUNCT_RE = re.compile(r"[.,?!;:]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_LATIN_OR_KANA_RE = re.compile(r"[A-Za-z\u3040-\u30ff]")
_SENTENCE_END_PUNCT = frozenset("。？！.?!…")
_COMMA_PUNCT = frozenset("，、,")
_ZH_SPLIT_PUNCT = frozenset("、，。？！；")
_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class YouTubePipelineError(RuntimeError):
    """YouTube 影片下載、字幕處理或翻譯封裝過程中的可預期錯誤。"""


@dataclass(frozen=True, slots=True)
class CommandResult:
    """外部子程序（yt-dlp / ffmpeg / ffprobe）執行結果。"""

    returncode: int
    stdout: str = ""
    stderr: str = ""


CommandRunner = Callable[[Sequence[str], Path | None], Awaitable[CommandResult]]
GroqTranscriber = Callable[[Path, str | None], Awaitable[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class YouTubeVideoInfo:
    """透過 yt-dlp 擷取的影片中繼資料。"""

    url: str
    title: str
    description: str = ""
    upload_date: str = ""
    language: str = ""
    video_id: str = ""
    duration_seconds: float | None = None
    subtitles: dict[str, Any] = field(default_factory=dict)
    automatic_captions: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SubtitleCue:
    """單條標準 SRT 字幕條目。"""

    index: int
    start_seconds: float
    end_seconds: float
    text: str

    @property
    def duration_seconds(self) -> float:
        return max(0.0, self.end_seconds - self.start_seconds)


@dataclass(frozen=True, slots=True)
class WordToken:
    """Groq Whisper 回傳的單一字級時間軸詞元。"""

    word: str
    start_seconds: float
    end_seconds: float


@dataclass(frozen=True, slots=True)
class YouTubeJobUpdate:
    """推播至 `WS /ws/chat/{character_id}` 的背景任務進度與完成事件。"""

    job_id: str
    character_id: str
    url: str
    status: YouTubeJobStatus
    message: str
    title: str = ""
    progress: int = 0
    download_video: bool = True
    subtitle_source: SubtitleSourceKind | None = None
    output_filename: str = ""
    output_path: str = ""
    summary: str = ""
    keywords: tuple[str, ...] = ()
    error: str = ""
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_ws_dict(self) -> dict[str, Any]:
        """序列化為前端統一 `job_update` WebSocket 事件格式。"""
        return {
            "type": "job_update",
            "source": "youtube",
            "job_id": self.job_id,
            "character_id": self.character_id,
            "url": self.url,
            "title": self.title,
            "status": self.status,
            "progress": self.progress,
            "message": self.message,
            "download_video": self.download_video,
            "subtitle_source": self.subtitle_source,
            "output_filename": self.output_filename,
            "output_path": self.output_path,
            "summary": self.summary,
            "keywords": list(self.keywords),
            "error": self.error,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class YouTubePipelineResult:
    """單支 YouTube 影片完整處理結果。"""

    job_id: str
    url: str
    title: str
    subtitle_source: SubtitleSourceKind
    output_path: Path | None
    output_filename: str
    summary: str
    keywords: tuple[str, ...]
    note_id: int | None
    cue_count: int


class YouTubeDailyQuotaGuard:
    """YouTube 專屬每日影片處理配額守衛（獨立於既有 `DailyLLMBudgetGuard`）。"""

    def __init__(
        self,
        *,
        daily_limit: int = 10,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._daily_limit: int = max(1, int(daily_limit))
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now().astimezone())
        self._current_date: str = self._today_str()
        self._used_today: int = 0

    def _today_str(self) -> str:
        return self._clock().strftime("%Y-%m-%d")

    def _rollover_if_needed(self) -> None:
        today = self._today_str()
        if today != self._current_date:
            self._current_date = today
            self._used_today = 0

    @property
    def daily_limit(self) -> int:
        return self._daily_limit

    @property
    def used_today(self) -> int:
        self._rollover_if_needed()
        return self._used_today

    @property
    def remaining_today(self) -> int:
        self._rollover_if_needed()
        return max(0, self._daily_limit - self._used_today)

    def try_consume(self, count: int = 1) -> bool:
        """嘗試扣減今日影片處理額度，不足時回傳 False。"""
        self._rollover_if_needed()
        if self._used_today + count > self._daily_limit:
            return False
        self._used_today += count
        return True


def validate_youtube_url(raw_url: str) -> str:
    """驗證並正規化公開 YouTube 影片網址，拒絕非 YouTube 網域或惡意字元。"""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise ValueError("請提供有效的 YouTube 影片網址。")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError("網址包含非法控制字元。")

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("僅支援 http:// 或 https:// 的 YouTube 網址。")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_YOUTUBE_HOSTS:
        raise ValueError(f"不支援的網址網域 '{host or '未知'}'，請提供 YouTube 影片連結。")

    path = parsed.path or ""
    if host.endswith("youtu.be"):
        if not path.strip("/"):
            raise ValueError("youtu.be 短網址缺少影片代碼。")
    else:
        has_watch_v = path.rstrip("/") == "/watch" and "v=" in (parsed.query or "")
        has_alt_path = any(
            path.startswith(prefix) and len(path[len(prefix) :].strip("/")) > 0
            for prefix in ("/shorts/", "/live/", "/embed/", "/v/")
        )
        if not (has_watch_v or has_alt_path):
            raise ValueError("請提供單支 YouTube 影片的完整連結（例如 watch?v=...、youtu.be/... 或 shorts/...）。")

    return cleaned


def sanitize_filename(title: str, *, fallback: str = "youtube_video", max_length: int = 120) -> str:
    """將影片標題清理為跨平台安全的檔案名稱（不含副檔名）。"""
    cleaned = _INVALID_FILENAME_RE.sub(" ", (title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned or fallback


def _timestamp_to_seconds(h: str, m: str, s: str, ms: str) -> float:
    ms_padded = ms.ljust(3, "0")[:3]
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms_padded) / 1000.0


def format_srt_timestamp(seconds: float) -> str:
    """將秒數轉為標準 SRT 時間格式 `HH:MM:SS,mmm`。"""
    safe = max(0.0, float(seconds))
    total_ms = int(round(safe * 1000))
    ms = total_ms % 1000
    total_sec = total_ms // 1000
    sec = total_sec % 60
    total_min = total_sec // 60
    minute = total_min % 60
    hour = total_min // 60
    return f"{hour:02d}:{minute:02d}:{sec:02d},{ms:03d}"


def parse_srt(content: str) -> list[SubtitleCue]:
    """解析標準 SRT 字幕文字為 `SubtitleCue` 清單（自動清理 BOM 與簡易 HTML 標籤）。"""
    cleaned = (content or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", cleaned.strip())
    cues: list[SubtitleCue] = []
    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        time_line_idx = -1
        match = None
        for idx, line in enumerate(lines):
            m = _SRT_TIME_RE.search(line)
            if m:
                time_line_idx = idx
                match = m
                break
        if match is None or time_line_idx < 0:
            continue
        start_sec = _timestamp_to_seconds(
            match.group("h1"), match.group("m1"), match.group("s1"), match.group("ms1")
        )
        end_sec = _timestamp_to_seconds(
            match.group("h2"), match.group("m2"), match.group("s2"), match.group("ms2")
        )
        text_lines = lines[time_line_idx + 1 :]
        raw_text = " ".join(text_lines)
        text = " ".join(_HTML_TAG_RE.sub("", raw_text).split()).strip()
        if not text:
            continue
        cues.append(
            SubtitleCue(
                index=len(cues) + 1,
                start_seconds=start_sec,
                end_seconds=max(start_sec, end_sec),
                text=text,
            )
        )
    return cues


def format_srt(cues: Sequence[SubtitleCue]) -> str:
    """將 `SubtitleCue` 序列序列化為標準 UTF-8 SRT 字串。"""
    parts: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        start_str = format_srt_timestamp(cue.start_seconds)
        end_str = format_srt_timestamp(max(cue.start_seconds, cue.end_seconds))
        parts.append(f"{idx}\n{start_str} --> {end_str}\n{cue.text.strip()}")
    return "\n\n".join(parts) + ("\n" if parts else "")


def check_auto_english_quality(
    cues: Sequence[SubtitleCue],
    *,
    sample_size: int = 20,
    min_punct_ratio: float = 0.35,
    min_cap_ratio: float = 0.45,
) -> bool:
    """檢查英文自動字幕前 20 行是否具備新版品質（標點符號與句首大寫比例達標）。

    排除舊版純小寫無標點流水帳。
    """
    sample = [c.text.strip() for c in cues[:sample_size] if c.text.strip()]
    if not sample:
        return False

    punct_hits = 0
    cap_hits = 0
    alpha_lines = 0
    for line in sample:
        if _PUNCT_RE.search(line):
            punct_hits += 1
        first_alpha = next((ch for ch in line if ch.isalpha()), None)
        if first_alpha is not None:
            alpha_lines += 1
            if first_alpha.isupper():
                cap_hits += 1

    if alpha_lines == 0:
        return False

    punct_ratio = punct_hits / len(sample)
    cap_ratio = cap_hits / alpha_lines
    return punct_ratio >= min_punct_ratio and cap_ratio >= min_cap_ratio


def _normalize_for_duplicate_check(text: str) -> str:
    stripped = re.sub(r"[\s.,?!;:'\"、。，？！：；\-—~～]+", "", (text or "").strip().lower())
    return stripped


def filter_whisper_hallucinations(
    cues: Sequence[SubtitleCue],
    *,
    max_short_seconds: float = WHISPER_SHORT_DUPLICATE_MAX_SECONDS,
) -> list[SubtitleCue]:
    """過濾 Whisper 極短鬼打牆重複句（相鄰兩句文字完全相同且單句 < 0.3s 則合併或剔除）。"""
    filtered: list[SubtitleCue] = []
    for cue in cues:
        text = " ".join(cue.text.split()).strip()
        if not text:
            continue
        cur = SubtitleCue(
            index=len(filtered) + 1,
            start_seconds=cue.start_seconds,
            end_seconds=max(cue.start_seconds, cue.end_seconds),
            text=text,
        )
        if filtered:
            prev = filtered[-1]
            same_text = _normalize_for_duplicate_check(prev.text) == _normalize_for_duplicate_check(
                cur.text
            )
            if same_text and (
                cur.duration_seconds < max_short_seconds or prev.duration_seconds < max_short_seconds
            ):
                # 合併時間區間並保留單一句，避免重複鬼打牆
                filtered[-1] = SubtitleCue(
                    index=prev.index,
                    start_seconds=prev.start_seconds,
                    end_seconds=max(prev.end_seconds, cur.end_seconds),
                    text=prev.text,
                )
                continue
        filtered.append(cur)

    return [
        SubtitleCue(
            index=i,
            start_seconds=c.start_seconds,
            end_seconds=c.end_seconds,
            text=c.text,
        )
        for i, c in enumerate(filtered, start=1)
    ]


def pick_manual_subtitle_lang(
    subtitles: dict[str, Any],
    *,
    original_language: str = "",
) -> str | None:
    """從人工上傳字幕清單挑選最適合的語系（優先原語言，其次繁中／英／日，最後任一可用語系）。"""
    if not subtitles:
        return None
    available = [str(k).strip() for k in subtitles.keys() if str(k).strip() and str(k).lower() != "live_chat"]
    if not available:
        return None

    lower_map = {lang.lower(): lang for lang in available}
    orig = (original_language or "").strip().lower()
    if orig:
        if orig in lower_map:
            return lower_map[orig]
        orig_prefix = orig.split("-", maxsplit=1)[0]
        for lang_lower, original_key in lower_map.items():
            if lang_lower == orig_prefix or lang_lower.startswith(orig_prefix + "-"):
                return original_key

    preferred_order = (
        "zh-tw",
        "zh-hant",
        "zh-hk",
        "zh",
        "en",
        "en-us",
        "en-gb",
        "ja",
        "ja-jp",
    )
    for pref in preferred_order:
        if pref in lower_map:
            return lower_map[pref]
    for prefix in ("zh-hant", "zh-tw", "en-", "ja-"):
        for lang_lower, original_key in lower_map.items():
            if lang_lower.startswith(prefix):
                return original_key

    return available[0]


def pick_auto_english_lang(automatic_captions: dict[str, Any]) -> str | None:
    """從自動字幕清單尋找英文（`en` 開頭）語系鍵。"""
    if not automatic_captions:
        return None
    available = [str(k).strip() for k in automatic_captions.keys() if str(k).strip()]
    lower_map = {lang.lower(): lang for lang in available}
    for pref in ("en", "en-us", "en-gb", "en-orig"):
        if pref in lower_map:
            return lower_map[pref]
    for lang_lower, original_key in lower_map.items():
        if lang_lower.startswith("en-"):
            return original_key
    return None


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """從 LLM 回覆中安全解析 JSON 物件（自動剝除 Markdown 圍欄與前後文字）。"""
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM 回覆未包含有效 JSON 物件")
    parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("LLM 回覆的 JSON 根節點必須為物件")
    return parsed


def _parse_translations_field(raw_translations: Any) -> dict[int, str]:
    """解析 `translations` 欄位（支援 dict `{"1": "..."}` 或 list `[{"id": 1, "text": "..."}]`）。"""
    result: dict[int, str] = {}
    if isinstance(raw_translations, dict):
        for k, v in raw_translations.items():
            try:
                cid = int(str(k).strip())
            except ValueError:
                continue
            text = " ".join(str(v or "").split()).strip()
            if text:
                result[cid] = text
    elif isinstance(raw_translations, list):
        for item in raw_translations:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            if raw_id is None:
                continue
            try:
                cid = int(str(raw_id).strip())
            except ValueError:
                continue
            text = " ".join(str(item.get("text") or item.get("translation") or "").split()).strip()
            if text:
                result[cid] = text
    return result


def _is_latin_dominant(text: str) -> bool:
    """判斷文字是否以拉丁字母（英文等）為主。"""
    latin = len(_LATIN_RE.findall(text))
    non_space = len(re.sub(r"\s+", "", text))
    return non_space > 0 and (latin / non_space) > 0.5


def _text_meets_limit(text: str, *, max_chars: int, max_words: int) -> bool:
    """依語系判斷文字是否達到字數（CJK）或詞數（英文）門檻。"""
    cleaned = text.strip()
    if not cleaned:
        return False
    if _is_latin_dominant(cleaned):
        return len(cleaned.split()) >= max_words
    return len(re.sub(r"\s+", "", cleaned)) >= max_chars


def _join_word_tokens(tokens: Sequence[WordToken]) -> str:
    """智慧拼接字級詞元：CJK／標點之間不插空白，英文詞之間保留單一空白。"""
    out = ""
    for tok in tokens:
        piece = tok.word.strip()
        if not piece:
            continue
        if not out:
            out = piece
            continue
        prev_ch = out[-1]
        next_ch = piece[0]
        needs_space = (
            prev_ch.isascii()
            and prev_ch.isalnum()
            and next_ch.isascii()
            and next_ch.isalnum()
        )
        out = f"{out} {piece}" if needs_space else f"{out}{piece}"
    return " ".join(out.split()).strip()


def _compact_char_count(text: str) -> int:
    """計算去除空白後的字元數（供中日文語意切分門檻判斷）。"""
    return len(re.sub(r"\s+", "", text or ""))


def _find_text_split_index(
    text: str,
    *,
    preferred_punct: frozenset[str] = _ZH_SPLIT_PUNCT,
) -> int | None:
    """在最接近字串中點的標點或空白處尋找安全切分索引；若皆無則回傳 None（嚴禁無標點硬切）。"""
    n = len(text)
    if n < 4:
        return None
    mid = n // 2
    # 1. 優先尋找最接近中點的中文／通用標點（切在標點之後）
    best_pos = -1
    best_dist = n
    min_bound = max(2, int(n * 0.2))
    max_bound = min(n - 2, int(n * 0.8))
    for idx in range(min_bound, max_bound + 1):
        ch = text[idx]
        if ch in preferred_punct or ch in _SENTENCE_END_PUNCT or ch in _COMMA_PUNCT:
            split_at = idx + 1
            if split_at >= n - 1:
                continue
            dist = abs(split_at - mid)
            if dist < best_dist:
                best_dist = dist
                best_pos = split_at
    if best_pos > 0:
        return best_pos

    # 2. 其次找最接近中點的空白處
    for idx in range(min_bound, max_bound + 1):
        if text[idx].isspace():
            dist = abs(idx - mid)
            if dist < best_dist:
                best_dist = dist
                best_pos = idx
    if best_pos > 0:
        return best_pos

    # 3. 嚴禁使用 len(text) // 2 硬切字元（避免把「硬碟」等完整詞彙劈成兩半）
    return None


def _find_safe_segment_text_split_index(
    text: str,
    *,
    min_comma_side_chars: int = SEGMENT_COMMA_MIN_SIDE_CHARS,
) -> int | None:
    """在純文字 segment 內尋找安全切點：僅允許句末標點，或左右兩段皆 >= 6 字的逗號／頓號。"""
    n = len(text)
    if n < 4:
        return None
    mid = n / 2.0

    # 優先級 1：句末標點（`。？！.?!`）
    best_end_pos = -1
    best_end_dist = float("inf")
    for idx, ch in enumerate(text):
        if ch in _SENTENCE_END_PUNCT:
            split_at = idx + 1
            left = text[:split_at].strip()
            right = text[split_at:].strip()
            if left and right:
                dist = abs(split_at - mid)
                if dist < best_end_dist:
                    best_end_dist = dist
                    best_end_pos = split_at
    if best_end_pos > 0:
        return best_end_pos

    # 優先級 2：逗號／頓號（`，、,`）且左右兩段皆 >= 6 字
    best_comma_pos = -1
    best_comma_dist = float("inf")
    for idx, ch in enumerate(text):
        if ch in _COMMA_PUNCT:
            split_at = idx + 1
            left = text[:split_at].strip()
            right = text[split_at:].strip()
            if (
                _compact_char_count(left) >= min_comma_side_chars
                and _compact_char_count(right) >= min_comma_side_chars
            ):
                dist = abs(split_at - mid)
                if dist < best_comma_dist:
                    best_comma_dist = dist
                    best_comma_pos = split_at
    if best_comma_pos > 0:
        return best_comma_pos

    return None


def _find_safe_word_split_index(
    tokens: Sequence[WordToken],
    *,
    safe_pause_seconds: float = SEGMENT_SAFE_PAUSE_SECONDS,
    min_comma_side_chars: int = SEGMENT_COMMA_MIN_SIDE_CHARS,
) -> int | None:
    """在過長 segment 的字級詞元中尋找安全切點（句末標點 > 逗號且左右 >= 6 字 / 真實停頓 >= 0.50s）。"""
    n = len(tokens)
    if n < 2:
        return None
    mid = n / 2.0

    # 優先級 1：句末標點（`。？！.?!`）
    best_end_idx = -1
    best_end_dist = float("inf")
    for idx in range(1, n):
        prev_word = tokens[idx - 1].word.strip()
        if prev_word and prev_word[-1] in _SENTENCE_END_PUNCT:
            dist = abs(idx - mid)
            if dist < best_end_dist:
                best_end_dist = dist
                best_end_idx = idx
    if best_end_idx > 0:
        return best_end_idx

    # 優先級 2：逗號／頓號（`，、,`）且左右兩段皆 >= 6 字
    best_comma_idx = -1
    best_comma_dist = float("inf")
    for idx in range(1, n):
        prev_word = tokens[idx - 1].word.strip()
        if prev_word and prev_word[-1] in _COMMA_PUNCT:
            left_text = _join_word_tokens(tokens[:idx])
            right_text = _join_word_tokens(tokens[idx:])
            if (
                _compact_char_count(left_text) >= min_comma_side_chars
                and _compact_char_count(right_text) >= min_comma_side_chars
            ):
                dist = abs(idx - mid)
                if dist < best_comma_dist:
                    best_comma_dist = dist
                    best_comma_idx = idx
    if best_comma_idx > 0:
        return best_comma_idx

    # 優先級 3：字間真實停頓 >= 0.50 秒（對齊 500ms VAD 停頓標準）
    best_pause_idx = -1
    best_pause_gap = -1.0
    best_pause_dist = float("inf")
    for idx in range(1, n):
        gap = tokens[idx].start_seconds - tokens[idx - 1].end_seconds
        if gap >= safe_pause_seconds - 1e-6:
            dist = abs(idx - mid)
            if gap > best_pause_gap + 1e-6 or (
                abs(gap - best_pause_gap) <= 1e-6 and dist < best_pause_dist
            ):
                best_pause_gap = gap
                best_pause_idx = idx
                best_pause_dist = dist
    if best_pause_idx > 0:
        return best_pause_idx

    # 找不到任何安全切點 -> 不硬切，保留完整語意
    return None


def split_cue_proportionally(
    cue: SubtitleCue,
    *,
    max_chars: int = TRANSLATED_CUE_MAX_CHARS,
    max_words: int = 0,
    max_duration_seconds: float = 0.0,
    preferred_punct: frozenset[str] = _ZH_SPLIT_PUNCT,
    segment_safe_only: bool = False,
    min_comma_side_chars: int = SEGMENT_COMMA_MIN_SIDE_CHARS,
    _depth: int = 0,
) -> list[SubtitleCue]:
    """依前後字數比例將超長字幕在安全標點或空白處拆分；若無安全切點則保留原句不硬切。"""
    text = " ".join(cue.text.split()).strip()
    if not text:
        return []

    too_long_text = (
        _text_meets_limit(text, max_chars=max_chars + 1, max_words=max_words + 1)
        if max_words > 0
        else len(text) > max_chars
    )
    too_long_dur = max_duration_seconds > 0 and cue.duration_seconds > max_duration_seconds
    if (not too_long_text and not too_long_dur) or len(text) < 4 or _depth >= 6:
        return [
            SubtitleCue(
                index=cue.index,
                start_seconds=cue.start_seconds,
                end_seconds=max(cue.start_seconds + 0.05, cue.end_seconds),
                text=text,
            )
        ]

    split_at = (
        _find_safe_segment_text_split_index(text, min_comma_side_chars=min_comma_side_chars)
        if segment_safe_only
        else _find_text_split_index(text, preferred_punct=preferred_punct)
    )
    if split_at is None:
        # 找不到安全標點或空白：保留原句完整語意交由播放器自動換行，絕不從字元中點硬切
        return [
            SubtitleCue(
                index=cue.index,
                start_seconds=cue.start_seconds,
                end_seconds=max(cue.start_seconds + 0.05, cue.end_seconds),
                text=text,
            )
        ]

    left_text = text[:split_at].strip()
    right_text = text[split_at:].strip()
    if not left_text or not right_text:
        return [cue]

    total_len = len(left_text) + len(right_text)
    ratio = len(left_text) / max(1, total_len)
    start = cue.start_seconds
    end = max(start + 0.1, cue.end_seconds)
    mid_time = start + (end - start) * ratio
    # 保留微幅間距避免前後重疊，並確保每段 start < end
    gap = min(0.02, (end - start) * 0.05)
    left_end = max(start + 0.05, mid_time - gap)
    right_start = max(left_end + 0.001, mid_time)
    if right_start >= end - 0.02:
        mid_time = (start + end) / 2.0
        left_end = max(start + 0.02, mid_time)
        right_start = left_end

    left_cue = SubtitleCue(index=cue.index, start_seconds=start, end_seconds=left_end, text=left_text)
    right_cue = SubtitleCue(index=cue.index, start_seconds=right_start, end_seconds=end, text=right_text)

    return [
        *split_cue_proportionally(
            left_cue,
            max_chars=max_chars,
            max_words=max_words,
            max_duration_seconds=max_duration_seconds,
            preferred_punct=preferred_punct,
            segment_safe_only=segment_safe_only,
            min_comma_side_chars=min_comma_side_chars,
            _depth=_depth + 1,
        ),
        *split_cue_proportionally(
            right_cue,
            max_chars=max_chars,
            max_words=max_words,
            max_duration_seconds=max_duration_seconds,
            preferred_punct=preferred_punct,
            segment_safe_only=segment_safe_only,
            min_comma_side_chars=min_comma_side_chars,
            _depth=_depth + 1,
        ),
    ]


def split_long_translated_cues(
    cues: Sequence[SubtitleCue],
    *,
    max_chars: int = TRANSLATED_CUE_MAX_CHARS,
) -> list[SubtitleCue]:
    """翻譯後防爆行二次切分：單條繁中譯文超過 28 字時，僅於標點或空白處按比例拆分（無則保留原句不硬切）。"""
    out: list[SubtitleCue] = []
    for cue in cues:
        out.extend(
            split_cue_proportionally(
                cue,
                max_chars=max_chars,
                max_words=0,
                max_duration_seconds=0.0,
                preferred_punct=_ZH_SPLIT_PUNCT,
                segment_safe_only=False,
            )
        )
    return sanitize_and_validate_cues(out)


def sanitize_and_validate_cues(
    cues: Sequence[SubtitleCue],
    *,
    overlap_trim_gap: float = CUE_OVERLAP_TRIM_GAP_SECONDS,
    min_duration: float = 0.05,
) -> list[SubtitleCue]:
    """輸出 SRT 前最終健檢：過濾空白行、依起始時間排序、修剪重疊並保證所有 `start < end` 單調遞增。"""
    non_empty = [
        SubtitleCue(
            index=i,
            start_seconds=max(0.0, float(c.start_seconds)),
            end_seconds=max(0.0, float(c.end_seconds)),
            text=" ".join(c.text.split()).strip(),
        )
        for i, c in enumerate(cues, start=1)
        if c.text and " ".join(c.text.split()).strip()
    ]
    if not non_empty:
        return []

    non_empty.sort(key=lambda c: (c.start_seconds, c.end_seconds, c.index))
    fixed: list[SubtitleCue] = []
    for cur in non_empty:
        start = cur.start_seconds
        end = max(start + min_duration, cur.end_seconds)
        if fixed:
            prev = fixed[-1]
            if prev.end_seconds > start:
                trimmed_prev_end = start - overlap_trim_gap
                if trimmed_prev_end > prev.start_seconds + 0.01:
                    fixed[-1] = SubtitleCue(
                        index=prev.index,
                        start_seconds=prev.start_seconds,
                        end_seconds=trimmed_prev_end,
                        text=prev.text,
                    )
                else:
                    # 若前句極短無法再縮，改讓前句緊貼或微推後句起點以維持單調遞增
                    safe_prev_end = max(prev.start_seconds + min_duration, start)
                    fixed[-1] = SubtitleCue(
                        index=prev.index,
                        start_seconds=prev.start_seconds,
                        end_seconds=safe_prev_end,
                        text=prev.text,
                    )
                    if start < safe_prev_end:
                        start = safe_prev_end
                        end = max(start + min_duration, end)
            elif start < prev.start_seconds:
                start = prev.end_seconds
                end = max(start + min_duration, end)

        fixed.append(
            SubtitleCue(
                index=len(fixed) + 1,
                start_seconds=round(start, 3),
                end_seconds=round(max(start + min_duration, end), 3),
                text=cur.text,
            )
        )
    return fixed


def _split_word_group_safely(
    tokens: Sequence[WordToken],
    *,
    max_chars: int = SEGMENT_SPLIT_MAX_CHARS,
    max_duration_seconds: float = SEGMENT_SPLIT_MAX_DURATION_SECONDS,
    safe_pause_seconds: float = SEGMENT_SAFE_PAUSE_SECONDS,
    min_comma_side_chars: int = SEGMENT_COMMA_MIN_SIDE_CHARS,
    _depth: int = 0,
) -> list[SubtitleCue]:
    """僅當字級詞元組超過 32 字或 5.5 秒時，依安全切點遞迴拆分；找不到安全切點則完整保留。"""
    if not tokens:
        return []
    text = _join_word_tokens(tokens)
    if not text:
        return []
    start = tokens[0].start_seconds
    end = max(start + 0.05, tokens[-1].end_seconds)
    dur = end - start
    char_len = _compact_char_count(text)

    if (char_len <= max_chars and dur <= max_duration_seconds) or len(tokens) < 2 or _depth >= 6:
        return [SubtitleCue(index=1, start_seconds=start, end_seconds=end, text=text)]

    split_idx = _find_safe_word_split_index(
        tokens,
        safe_pause_seconds=safe_pause_seconds,
        min_comma_side_chars=min_comma_side_chars,
    )
    if split_idx is None:
        return [SubtitleCue(index=1, start_seconds=start, end_seconds=end, text=text)]

    return [
        *_split_word_group_safely(
            tokens[:split_idx],
            max_chars=max_chars,
            max_duration_seconds=max_duration_seconds,
            safe_pause_seconds=safe_pause_seconds,
            min_comma_side_chars=min_comma_side_chars,
            _depth=_depth + 1,
        ),
        *_split_word_group_safely(
            tokens[split_idx:],
            max_chars=max_chars,
            max_duration_seconds=max_duration_seconds,
            safe_pause_seconds=safe_pause_seconds,
            min_comma_side_chars=min_comma_side_chars,
            _depth=_depth + 1,
        ),
    ]


def _assign_words_to_segments(
    tokens: Sequence[WordToken],
    segments: Sequence[SubtitleCue],
    *,
    tolerance: float = 0.08,
) -> list[list[WordToken]]:
    """將字級詞元依時間中心點精準歸屬至對應的單一 segment，避免相鄰 segment 重複吃字。"""
    buckets: list[list[WordToken]] = [[] for _ in segments]
    if not tokens or not segments:
        return buckets

    for tok in tokens:
        center = (tok.start_seconds + tok.end_seconds) / 2.0
        best_seg_idx = -1
        best_dist = float("inf")
        for seg_idx, seg in enumerate(segments):
            if (seg.start_seconds - tolerance) <= center <= (seg.end_seconds + tolerance):
                # 若落在單一 segment 內優先歸屬；若在交界處選距離 segment 區間中心較近者
                seg_mid = (seg.start_seconds + seg.end_seconds) / 2.0
                dist = abs(center - seg_mid)
                if dist < best_dist:
                    best_dist = dist
                    best_seg_idx = seg_idx
        if best_seg_idx >= 0:
            buckets[best_seg_idx].append(tok)
    return buckets


def regroup_words_to_cues(
    raw_words: Sequence[dict[str, Any] | WordToken] | None,
    raw_segments: Sequence[dict[str, Any]] | None = None,
    *,
    time_offset: float = 0.0,
    max_chars: int = SEGMENT_SPLIT_MAX_CHARS,
    max_duration_seconds: float = SEGMENT_SPLIT_MAX_DURATION_SECONDS,
    safe_pause_seconds: float = SEGMENT_SAFE_PAUSE_SECONDS,
    min_comma_side_chars: int = SEGMENT_COMMA_MIN_SIDE_CHARS,
) -> list[SubtitleCue]:
    """`segments` 語意優先 ＋ `words` 頭尾時間邊界校準重組器。

    1. 保留 Groq `segments` 語意邊界，並用對應區間內的 `words` 將頭尾時間鉗制在首字 `start` 與尾字 `end`。
    2. 僅當單一 segment 超過 5.5 秒或 32 字時，才允許於安全切點（句末標點、左右 >= 6 字逗號／頓號、
       或字間停頓 >= 0.50s）拆分；找不到安全切點絕不硬切，保留完整詞彙與語意。
    """
    tokens: list[WordToken] = []
    if raw_words:
        for item in raw_words:
            if isinstance(item, WordToken):
                text = item.word.strip()
                if not text:
                    continue
                s = max(0.0, float(item.start_seconds)) + time_offset
                e = max(s, float(item.end_seconds) + time_offset)
                tokens.append(WordToken(word=text, start_seconds=s, end_seconds=e))
            elif isinstance(item, dict):
                text = str(item.get("word") or item.get("text") or "").strip()
                if not text:
                    continue
                s = max(0.0, float(item.get("start", 0.0))) + time_offset
                e = max(s, float(item.get("end", s)) + time_offset)
                tokens.append(WordToken(word=text, start_seconds=s, end_seconds=e))
    tokens.sort(key=lambda t: (t.start_seconds, t.end_seconds))

    segment_cues: list[SubtitleCue] = []
    if raw_segments:
        for seg in raw_segments:
            if not isinstance(seg, dict):
                continue
            seg_text = " ".join(str(seg.get("text") or "").split()).strip()
            if not seg_text:
                continue
            s = max(0.0, float(seg.get("start", 0.0))) + time_offset
            e = max(s + 0.05, float(seg.get("end", s)) + time_offset)
            segment_cues.append(
                SubtitleCue(
                    index=len(segment_cues) + 1,
                    start_seconds=s,
                    end_seconds=e,
                    text=seg_text,
                )
            )

    # 主路徑：segments 語意優先 + words 頭尾時間校準
    if segment_cues:
        segment_cues.sort(key=lambda c: (c.start_seconds, c.end_seconds, c.index))
        word_buckets = _assign_words_to_segments(tokens, segment_cues)
        out_cues: list[SubtitleCue] = []

        for seg_cue, seg_words in zip(segment_cues, word_buckets):
            if seg_words:
                clamped_start = seg_words[0].start_seconds
                clamped_end = max(clamped_start + 0.05, seg_words[-1].end_seconds)
                clamped_dur = clamped_end - clamped_start
                seg_char_len = _compact_char_count(seg_cue.text)

                if seg_char_len <= max_chars and clamped_dur <= max_duration_seconds:
                    # 未超長：直接保留原 segment 完整語意文字，僅以首尾 word 校準時間邊界
                    out_cues.append(
                        SubtitleCue(
                            index=len(out_cues) + 1,
                            start_seconds=clamped_start,
                            end_seconds=clamped_end,
                            text=seg_cue.text,
                        )
                    )
                    continue

                # 過長（> 32 字或 > 5.5 秒）：僅在安全切點拆分
                split_res = _split_word_group_safely(
                    seg_words,
                    max_chars=max_chars,
                    max_duration_seconds=max_duration_seconds,
                    safe_pause_seconds=safe_pause_seconds,
                    min_comma_side_chars=min_comma_side_chars,
                )
                if len(split_res) > 1:
                    out_cues.extend(split_res)
                else:
                    # 若無安全切點（未拆分），保留原 segment 文字（避免字級拼接損失標點）並套用校準後頭尾時間
                    out_cues.append(
                        SubtitleCue(
                            index=len(out_cues) + 1,
                            start_seconds=clamped_start,
                            end_seconds=clamped_end,
                            text=seg_cue.text,
                        )
                    )
            else:
                # 該 segment 無對應 words（例如 API 局部未吐字級時間戳）：保留語意，僅於安全標點切分
                out_cues.extend(
                    split_cue_proportionally(
                        seg_cue,
                        max_chars=max_chars,
                        max_words=0,
                        max_duration_seconds=max_duration_seconds,
                        segment_safe_only=True,
                        min_comma_side_chars=min_comma_side_chars,
                    )
                )

        return sanitize_and_validate_cues(out_cues)

    # 降級路徑：完全沒有 segments、僅有 words 時，僅在句末標點或 >= 0.50s 停頓處斷句，絕不硬切詞彙
    if not tokens:
        return []

    grouped: list[list[WordToken]] = []
    buf: list[WordToken] = []
    for tok in tokens:
        if buf and (tok.start_seconds - buf[-1].end_seconds) >= safe_pause_seconds - 1e-6:
            grouped.append(buf)
            buf = []
        buf.append(tok)
        if tok.word and tok.word[-1] in _SENTENCE_END_PUNCT:
            grouped.append(buf)
            buf = []
    if buf:
        grouped.append(buf)

    word_only_cues: list[SubtitleCue] = []
    for grp in grouped:
        word_only_cues.extend(
            _split_word_group_safely(
                grp,
                max_chars=max_chars,
                max_duration_seconds=max_duration_seconds,
                safe_pause_seconds=safe_pause_seconds,
                min_comma_side_chars=min_comma_side_chars,
            )
        )
    return sanitize_and_validate_cues(word_only_cues)


def _check_target_chinese_ratio(
    source_cues: Sequence[SubtitleCue],
    translations: dict[int, str],
    *,
    min_ratio: float = 0.5,
) -> bool:
    """檢查翻譯結果的目標語言（繁體中文）覆蓋比例，防止漏翻吐回外語或日文假名。"""
    foreign_source_ids = [
        cue.index
        for cue in source_cues
        if _LATIN_OR_KANA_RE.search(cue.text) and len(cue.text.strip()) >= 4
    ]
    if not foreign_source_ids:
        return True
    good_hits = 0
    for cid in foreign_source_ids:
        translated = translations.get(cid, "")
        if not translated:
            continue
        has_cjk = _CJK_RE.search(translated) is not None
        # 若譯文中日文假名占比過高（漏翻吐回原日文），視為翻譯異常
        kana_count = len(_KANA_RE.findall(translated))
        non_space = max(1, len(re.sub(r"\s+", "", translated)))
        leaked_kana = kana_count >= 3 and (kana_count / non_space) >= 0.25
        if has_cjk and not leaked_kana:
            good_hits += 1
    return (good_hits / len(foreign_source_ids)) >= min_ratio


def _merge_keywords(existing: Sequence[str], incoming: Sequence[str], *, limit: int = 12) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in (*existing, *incoming):
        tok = " ".join(str(item or "").split()).strip()
        if not tok:
            continue
        key = tok.lower()
        if key not in seen:
            seen.add(key)
            merged.append(tok)
        if len(merged) >= limit:
            break
    return merged


async def default_command_runner(cmd: Sequence[str], cwd: Path | None = None) -> CommandResult:
    """預設非同步子程序執行器（使用 `asyncio.create_subprocess_exec`，絕不阻塞 Event Loop）。"""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd) if cwd is not None else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_bytes, stderr_bytes = await proc.communicate()
    return CommandResult(
        returncode=int(proc.returncode or 0),
        stdout=stdout_bytes.decode("utf-8", errors="replace"),
        stderr=stderr_bytes.decode("utf-8", errors="replace"),
    )


def _safe_move_file(src: Path, dst_dir: Path, filename: str) -> Path:
    """跨檔案系統安全搬移檔案（複製至目標目錄暫存檔後原子 `os.replace`，同名自動加序號）。"""
    dst_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(filename).stem
    suffix = Path(filename).suffix or ".mkv"
    candidate = dst_dir / f"{stem}{suffix}"
    counter = 2
    while candidate.exists():
        candidate = dst_dir / f"{stem} ({counter}){suffix}"
        counter += 1

    tmp_dst = dst_dir / f".{candidate.name}.{uuid.uuid4().hex[:8]}.part"
    try:
        shutil.copy2(src, tmp_dst)
        os.replace(tmp_dst, candidate)
    except Exception:
        with suppress(OSError):
            if tmp_dst.exists():
                tmp_dst.unlink()
        raise
    return candidate


def estimate_token_count(text: str) -> int:
    """輕量跨語系 Token 估算（零外部依賴，對 CJK／假名與拉丁文字採保守估計以確保跨過快取門檻）。"""
    if not text:
        return 0
    cjk_kana = len(_CJK_RE.findall(text)) + len(_KANA_RE.findall(text))
    other = max(0, len(text) - cjk_kana)
    return int(cjk_kana * 0.9 + other / 3.5)


def format_transcript_lines(cues: Sequence[SubtitleCue]) -> str:
    """剝離時間軸，組裝極簡行號逐字稿（每行 `id|原文`，省去 JSON key 冗餘）。"""
    return "\n".join(f"{cue.index}|{cue.text}" for cue in cues)


def _format_anchor_preview(text: str, *, max_chars: int = ANCHOR_PREVIEW_CHARS) -> str:
    cleaned = " ".join((text or "").split()).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[:max_chars]


def _parse_keywords_line(raw: str) -> list[str]:
    cleaned = (raw or "").strip().strip("[]")
    if not cleaned:
        return []
    return [
        tok.strip().strip("\"'「」『』")
        for tok in re.split(r"[,，、;；]+", cleaned)
        if tok.strip().strip("\"'「」『』")
    ]


def parse_pipe_translation_reply(
    raw_text: str,
    *,
    expected_ids: Sequence[int] | None = None,
) -> tuple[dict[int, str], str, list[str], str]:
    """解析極簡 `id|繁中譯文`（與選填 SUMMARY/KEYWORDS/GLOSSARY）回覆，強制使用 `split('|', 1)` 並嚴格驗證 ID 集合。"""
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    expected_set: set[int] | None = set(expected_ids) if expected_ids is not None else None
    translations: dict[int, str] = {}
    summary = ""
    keywords: list[str] = []
    glossary_lines: list[str] = []
    in_glossary = False

    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        upper_line = line.upper()
        if upper_line.startswith("SUMMARY:") or line.startswith("SUMMARY："):
            in_glossary = False
            summary = re.split(r"[:：]", line, maxsplit=1)[1].strip()
            continue
        if upper_line.startswith("KEYWORDS:") or line.startswith("KEYWORDS："):
            in_glossary = False
            keywords = _parse_keywords_line(re.split(r"[:：]", line, maxsplit=1)[1])
            continue
        if upper_line.startswith("GLOSSARY:") or line.startswith("GLOSSARY："):
            in_glossary = True
            rest = re.split(r"[:：]", line, maxsplit=1)[1].strip()
            if rest:
                glossary_lines.append(rest)
            continue

        if "|" in line:
            left, right = line.split("|", 1)
            left_num = left.strip().lstrip("#")
            if left_num.isdigit():
                in_glossary = False
                cid = int(left_num)
                if expected_set is None or cid in expected_set:
                    text = " ".join(right.split()).strip()
                    if text:
                        translations[cid] = text
                continue

        if in_glossary:
            glossary_lines.append(line)

    glossary = "\n".join(glossary_lines).strip()

    # 向下相容 JSON fallback（若模型偶發仍回傳 JSON 物件，仍嚴格套用 expected_set 過濾 ID）
    if not translations and not summary and "{" in cleaned and "}" in cleaned:
        try:
            parsed = _extract_json_object(cleaned)
            raw_map = _parse_translations_field(parsed.get("translations"))
            translations = (
                {cid: txt for cid, txt in raw_map.items() if cid in expected_set}
                if expected_set is not None
                else raw_map
            )
            summary = " ".join(str(parsed.get("running_summary") or parsed.get("summary") or "").split()).strip()
            raw_kw = parsed.get("keywords")
            if isinstance(raw_kw, list):
                keywords = [str(x).strip() for x in raw_kw if str(x).strip()]
            elif isinstance(raw_kw, str) and raw_kw.strip():
                keywords = _parse_keywords_line(raw_kw)
            raw_gloss = parsed.get("glossary")
            if isinstance(raw_gloss, str) and raw_gloss.strip():
                glossary = raw_gloss.strip()
        except Exception:
            pass

    return translations, summary, keywords, glossary


def _build_translation_system_prompt(
    info: YouTubeVideoInfo,
    *,
    glossary: str = "",
    brief_summary: str = "",
) -> str:
    """組裝軌道 A／軌道 C 的輕量翻譯 System Prompt（極簡 `id|繁中譯文` 格式，省 Output Token）。"""
    truncated_desc = (info.description or "").strip()
    if len(truncated_desc) > DEFAULT_DESCRIPTION_MAX_CHARS:
        truncated_desc = truncated_desc[:DEFAULT_DESCRIPTION_MAX_CHARS].rstrip() + "…"

    extra_ctx_parts: list[str] = []
    if brief_summary.strip():
        extra_ctx_parts.append(f"全片大意參考：{brief_summary.strip()}")
    if glossary.strip():
        extra_ctx_parts.append(f"專有名詞譯名表與語氣設定：\n{glossary.strip()}")
    extra_ctx = ("\n" + "\n".join(extra_ctx_parts) + "\n") if extra_ctx_parts else ""

    return (
        "你是專業的影音字幕翻譯與結構化摘要整理員。\n"
        f"影片標題：{info.title}\n"
        f"影片簡介：{truncated_desc or '（無簡介）'}\n"
        f"{extra_ctx}\n"
        "【重要任務規則】\n"
        "1. 原文可能含語音辨識同音錯字、專有名詞拼錯或口語斷句，請依影片主題修正後翻譯為自然流暢的「繁體中文（台灣習慣用語）」。\n"
        "2. 嚴格保持行數與編號（id）100% 一致，不可合併、不可刪減、不可漏翻任何編號。\n"
        "3. 每條譯文一律以極簡單行格式輸出：`id|繁中譯文`（例如 `12|這台水冷NAS裝了十四顆硬碟`），不要輸出 JSON 或多餘解說。\n"
        "4. 若使用者指示同時產出全片大意，請於最前方加上兩行：\n"
        "   SUMMARY: 300～500 字繁體中文結構化大意（主題、核心觀點、關鍵結論）\n"
        "   KEYWORDS: 關鍵詞1, 關鍵詞2, 關鍵詞3（最多 10 個專有名詞，逗號分隔）"
    )


def _build_cached_full_transcript_system_prompt(
    info: YouTubeVideoInfo,
    full_transcript: str,
) -> str:
    """組裝軌道 B（隱式 Prompt Cache）專用之完全靜態 System Prompt。

    Wave 1（預熱＋大意）與 Wave 2（並發各批翻譯）及重試呼叫必須 100% byte-for-byte 共用此字串。
    """
    truncated_desc = (info.description or "").strip()
    if len(truncated_desc) > DEFAULT_DESCRIPTION_MAX_CHARS:
        truncated_desc = truncated_desc[:DEFAULT_DESCRIPTION_MAX_CHARS].rstrip() + "…"
    return (
        "你是專業的影音字幕翻譯與結構化摘要整理員。\n"
        f"影片標題：{info.title}\n"
        f"影片簡介：{truncated_desc or '（無簡介）'}\n\n"
        "【重要任務規則】\n"
        "1. 下方提供本支影片的完整去時間軸逐字稿（每行 `id|原文`），請善用全片前後文確保人名、專有名詞、代名詞與語氣完全一致。\n"
        "2. 原文可能含語音辨識同音錯字，請依影片主題修正後翻譯為自然流暢的「繁體中文（台灣習慣用語）」。\n"
        "3. 嚴格只翻譯使用者指定的編號區間，不可合併、不可刪減、不可漏翻，也不可輸出區間外的編號。\n"
        "4. 每條譯文一律使用極簡單行格式：`id|繁中譯文`（例如 `101|接下來看看機殼內部的走線`），不要輸出 JSON 或額外說明。\n"
        "5. 僅在使用者明確要求時，於最前方加上 `SUMMARY: ...`（300～500 字結構化大意）與 `KEYWORDS: ...`（逗號分隔）。\n\n"
        "【完整影片逐字稿】\n"
        f"{full_transcript}"
    )


def _build_pass1_global_extract_system_prompt(info: YouTubeVideoInfo) -> str:
    """組裝軌道 C Pass 1（全局大意＋專有名詞譯名表抽取）的 System Prompt。"""
    truncated_desc = (info.description or "").strip()
    if len(truncated_desc) > DEFAULT_DESCRIPTION_MAX_CHARS:
        truncated_desc = truncated_desc[:DEFAULT_DESCRIPTION_MAX_CHARS].rstrip() + "…"
    return (
        "你是專業的影音內容分析與術語整理員。\n"
        f"影片標題：{info.title}\n"
        f"影片簡介：{truncated_desc or '（無簡介）'}\n\n"
        "請閱讀影片逐字稿並嚴格依下列三段標頭輸出（純繁體中文台灣習慣用語，不需 JSON）：\n"
        "SUMMARY: 300～500 字結構化大意（涵蓋影片主題、核心觀點與重要結論）\n"
        "KEYWORDS: 關鍵詞1, 關鍵詞2, ...（最多 10 個關鍵專有名詞，逗號分隔）\n"
        "GLOSSARY: 200～300 字專有名詞／人名對照譯名表與整體語氣設定（供後續並發翻譯保持一致）"
    )


class YouTubePipelineService:
    """YouTube 影片背景處理管線服務（支援非同步排程、事件推播與優雅關閉）。"""

    def __init__(
        self,
        *,
        external_store: ExternalKnowledgeStore,
        bg_provider: BaseLLMProvider | None,
        groq_api_key: str = "",
        groq_whisper_model: str | None = None,
        output_dir: Path = Path("data/youtube"),
        temp_root: Path | None = None,
        quota_guard: YouTubeDailyQuotaGuard | None = None,
        command_runner: CommandRunner | None = None,
        groq_transcriber: GroqTranscriber | None = None,
        batch_size: int = DEFAULT_TRANSLATION_BATCH_SIZE,
        translation_concurrency: int = DEFAULT_TRANSLATION_CONCURRENCY,
        cache_min_tokens: int = IMPLICIT_CACHE_MIN_PREFIX_TOKENS,
        cache_max_tokens: int = IMPLICIT_CACHE_MAX_PREFIX_TOKENS,
        max_audio_bytes: int = GROQ_MAX_AUDIO_BYTES,
        segment_duration_seconds: int = DEFAULT_SEGMENT_DURATION_SECONDS,
    ) -> None:
        self._external_store: ExternalKnowledgeStore = external_store
        self._bg_provider: BaseLLMProvider | None = bg_provider
        self._groq_api_key: str = (groq_api_key or "").strip()
        env_model = os.environ.get("GROQ_WHISPER_MODEL", "").strip()
        self._groq_whisper_model: str = (
            (groq_whisper_model or "").strip() or env_model or GROQ_WHISPER_MODEL
        )
        self._output_dir: Path = Path(output_dir)
        self._temp_root: Path = (
            Path(temp_root) if temp_root is not None else Path(tempfile.gettempdir()) / "nyx_yt"
        )
        self._quota_guard: YouTubeDailyQuotaGuard = quota_guard or YouTubeDailyQuotaGuard()
        self._command_runner: CommandRunner = command_runner or default_command_runner
        self._groq_transcriber: GroqTranscriber = groq_transcriber or self._default_groq_transcribe
        self._batch_size: int = max(1, int(batch_size))
        self._translation_concurrency: int = max(1, int(translation_concurrency))
        self._cache_min_tokens: int = max(1, int(cache_min_tokens))
        self._cache_max_tokens: int = max(self._cache_min_tokens, int(cache_max_tokens))
        self._max_audio_bytes: int = max(1024, int(max_audio_bytes))
        self._segment_duration_seconds: int = max(60, int(segment_duration_seconds))

        # 強引用追蹤執行中的背景任務（避免 GC 提前回收）
        self._tasks: set[asyncio.Task[None]] = set()
        self._jobs: dict[str, YouTubeJobUpdate] = {}
        # 依 character_id 維護 WebSocket 訂閱佇列（亦支援 "*" 監聽全部）
        self._subscribers: dict[str, set[asyncio.Queue[YouTubeJobUpdate]]] = {}

    @property
    def quota_guard(self) -> YouTubeDailyQuotaGuard:
        return self._quota_guard

    @property
    def output_dir(self) -> Path:
        return self._output_dir

    def get_job(self, job_id: str) -> YouTubeJobUpdate | None:
        return self._jobs.get(job_id)

    def list_jobs(self, *, limit: int = 20) -> list[YouTubeJobUpdate]:
        items = list(self._jobs.values())
        return items[-max(1, limit) :]

    def list_character_jobs(
        self,
        character_id: str,
        *,
        recent_minutes: int = 120,
        limit: int = 5,
    ) -> list[YouTubeJobUpdate]:
        """列出指定角色目前進行中，或近 `recent_minutes` 分鐘內剛完成／失敗的任務快照（供 WS 連線補推）。"""
        now_utc = datetime.now(UTC)
        cutoff_seconds = max(60, int(recent_minutes) * 60)
        matched: list[YouTubeJobUpdate] = []
        for job in self._jobs.values():
            if job.character_id != character_id:
                continue
            if job.status not in ("done", "failed"):
                matched.append(job)
                continue
            try:
                updated_dt = datetime.fromisoformat(job.updated_at.replace("Z", "+00:00"))
                if updated_dt.tzinfo is None:
                    updated_dt = updated_dt.replace(tzinfo=UTC)
                age = (now_utc - updated_dt.astimezone(UTC)).total_seconds()
            except ValueError:
                age = 0.0
            if age <= cutoff_seconds:
                matched.append(job)
        return matched[-max(1, limit) :]

    @asynccontextmanager
    async def subscribe(self, character_id: str) -> AsyncIterator[asyncio.Queue[YouTubeJobUpdate]]:
        """訂閱指定角色的 YouTube 背景任務 `job_update` 事件流。"""
        queue: asyncio.Queue[YouTubeJobUpdate] = asyncio.Queue(maxsize=64)
        bucket = self._subscribers.setdefault(character_id, set())
        bucket.add(queue)
        try:
            yield queue
        finally:
            bucket.discard(queue)
            if not bucket:
                self._subscribers.pop(character_id, None)

    def _publish(self, update: YouTubeJobUpdate) -> None:
        """紀錄最新任務狀態並以非阻塞方式推送給該角色的活躍 WebSocket 連線。"""
        self._jobs[update.job_id] = update
        targets: list[asyncio.Queue[YouTubeJobUpdate]] = []
        targets.extend(self._subscribers.get(update.character_id, ()))
        if update.character_id != "*":
            targets.extend(self._subscribers.get("*", ()))
        for q in targets:
            if q.full():
                with suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with suppress(asyncio.QueueFull):
                q.put_nowait(update)

    async def enqueue_video(
        self,
        url: str,
        *,
        character_id: str,
        download_video: bool = True,
    ) -> YouTubeJobUpdate:
        """驗證 YouTube 網址、檢查每日配額並秒回排程，背景執行完整處理管線。"""
        normalized_url = validate_youtube_url(url)
        if not self._quota_guard.try_consume(1):
            raise YouTubePipelineError(
                f"今日 YouTube 影片處理額度已達上限（{self._quota_guard.daily_limit} 支／日），請明天再試。"
            )

        job_id = f"yt_{uuid.uuid4().hex[:10]}"
        queued_update = YouTubeJobUpdate(
            job_id=job_id,
            character_id=character_id,
            url=normalized_url,
            status="queued",
            progress=5,
            download_video=download_video,
            message="已排入背景處理佇列，下載與字幕翻譯期間可以照常聊天。",
        )
        self._publish(queued_update)

        task = asyncio.create_task(
            self._run_job_wrapper(
                job_id=job_id,
                url=normalized_url,
                character_id=character_id,
                download_video=download_video,
            ),
            name=f"nyx-youtube-{job_id}",
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return queued_update

    async def wait_all(self) -> None:
        """等待所有進行中的背景 YouTube 任務結束（供測試同步使用）。"""
        if not self._tasks:
            return
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def shutdown(self) -> None:
        """應用關閉時取消所有未完成的背景任務並安全清理。"""
        tasks = list(self._tasks)
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def _run_job_wrapper(
        self,
        *,
        job_id: str,
        url: str,
        character_id: str,
        download_video: bool,
    ) -> None:
        try:
            await self.process_video(
                url,
                character_id=character_id,
                download_video=download_video,
                job_id=job_id,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("YouTube 背景任務 %s 失敗：%s", job_id, exc)
            prev = self._jobs.get(job_id)
            self._publish(
                YouTubeJobUpdate(
                    job_id=job_id,
                    character_id=character_id,
                    url=url,
                    title=prev.title if prev is not None else "",
                    status="failed",
                    progress=100,
                    download_video=download_video,
                    message=f"影片處理失敗：{exc}",
                    error=str(exc),
                )
            )

    async def process_video(
        self,
        url: str,
        *,
        character_id: str = "system",
        download_video: bool = True,
        job_id: str | None = None,
    ) -> YouTubePipelineResult:
        """執行單支 YouTube 影片的完整 4 步驟零轉碼管線＋滾動摘要入庫。"""
        normalized_url = validate_youtube_url(url)
        effective_job_id = job_id or f"yt_{uuid.uuid4().hex[:10]}"
        work_dir = self._temp_root / effective_job_id
        work_dir.mkdir(parents=True, exist_ok=True)

        title = ""
        try:
            # --- 步驟 1｜取得影片資訊與（可選）零轉碼下載 ---
            self._publish(
                YouTubeJobUpdate(
                    job_id=effective_job_id,
                    character_id=character_id,
                    url=normalized_url,
                    status="fetching",
                    progress=10,
                    download_video=download_video,
                    message="正在取得 YouTube 影片資訊與字幕清單…",
                )
            )
            info = await self._fetch_video_info(normalized_url, work_dir)
            title = info.title

            raw_mkv_path: Path | None = None
            if download_video:
                self._publish(
                    YouTubeJobUpdate(
                        job_id=effective_job_id,
                        character_id=character_id,
                        url=normalized_url,
                        title=title,
                        status="downloading",
                        progress=25,
                        download_video=download_video,
                        message=f"正在零轉碼下載影片《{title}》…",
                    )
                )
                raw_mkv_path = await self._download_raw_mkv(normalized_url, work_dir)

            # --- 步驟 2｜字幕來源三層分流 ---
            self._publish(
                YouTubeJobUpdate(
                    job_id=effective_job_id,
                    character_id=character_id,
                    url=normalized_url,
                    title=title,
                    status="subtitles",
                    progress=42,
                    download_video=download_video,
                    message=f"正在檢查並取得《{title}》字幕來源…",
                )
            )
            source_cues, subtitle_source = await self._acquire_subtitles(
                info=info,
                work_dir=work_dir,
                raw_mkv_path=raw_mkv_path,
                job_id=effective_job_id,
                character_id=character_id,
                download_video=download_video,
            )

            # --- 步驟 3｜ASR 預處理與「批次翻譯＋滾動摘要合併」 ---
            self._publish(
                YouTubeJobUpdate(
                    job_id=effective_job_id,
                    character_id=character_id,
                    url=normalized_url,
                    title=title,
                    status="translating",
                    progress=65,
                    download_video=download_video,
                    subtitle_source=subtitle_source,
                    message=f"正在翻譯繁體中文字幕並整理影片大意《{title}》…",
                )
            )
            cleaned_cues = filter_whisper_hallucinations(source_cues)
            if not cleaned_cues:
                raise YouTubePipelineError("無法取得任何有效字幕內容，請確認影片是否包含語音或字幕。")

            translated_cues, running_summary, keywords = await self._translate_and_summarize(
                cleaned_cues,
                info=info,
            )
            # 翻譯後防爆行二次切分（>28 字按比例拆分）＋ 輸出 SRT 前最終健檢
            translated_cues = split_long_translated_cues(translated_cues)

            srt_path = work_dir / "sub.zh-TW.srt"
            srt_path.write_text(format_srt(translated_cues), encoding="utf-8")

            # --- 步驟 4｜零轉碼內封軟字幕與安全移動 ---
            final_output_path: Path | None = None
            output_filename = ""
            if download_video and raw_mkv_path is not None:
                self._publish(
                    YouTubeJobUpdate(
                        job_id=effective_job_id,
                        character_id=character_id,
                        url=normalized_url,
                        title=title,
                        status="muxing",
                        progress=85,
                        download_video=download_video,
                        subtitle_source=subtitle_source,
                        message=f"正在零轉碼封裝繁體中文軟字幕至 MKV《{title}》…",
                    )
                )
                safe_name = f"{sanitize_filename(title)}.mkv"
                temp_final_mkv = work_dir / safe_name
                await self._mux_soft_subtitle(raw_mkv_path, srt_path, temp_final_mkv, work_dir)
                final_output_path = _safe_move_file(temp_final_mkv, self._output_dir, safe_name)
                output_filename = final_output_path.name

            # --- 滾動摘要直接寫入 ExternalKnowledgeStore（0 額外摘要 API 呼叫） ---
            self._publish(
                YouTubeJobUpdate(
                    job_id=effective_job_id,
                    character_id=character_id,
                    url=normalized_url,
                    title=title,
                    status="saving",
                    progress=95,
                    download_video=download_video,
                    subtitle_source=subtitle_source,
                    output_filename=output_filename,
                    output_path=str(final_output_path) if final_output_path else "",
                    message=f"正在將《{title}》的影片大意存入外部新知庫…",
                )
            )
            note = await self._save_youtube_note(
                info=info,
                summary=running_summary,
                keywords=keywords,
                output_filename=output_filename,
            )

            done_msg = (
                f"影片《{title}》已下載並完成繁中軟字幕封裝（{output_filename}），大意已存入筆記庫，隨時可以跟我討論！"
                if output_filename
                else f"影片《{title}》字幕翻譯與大意整理完成，已存入筆記庫，隨時可以跟我討論！"
            )
            self._publish(
                YouTubeJobUpdate(
                    job_id=effective_job_id,
                    character_id=character_id,
                    url=normalized_url,
                    title=title,
                    status="done",
                    progress=100,
                    download_video=download_video,
                    subtitle_source=subtitle_source,
                    output_filename=output_filename,
                    output_path=str(final_output_path) if final_output_path else "",
                    summary=running_summary,
                    keywords=tuple(keywords),
                    message=done_msg,
                )
            )

            return YouTubePipelineResult(
                job_id=effective_job_id,
                url=normalized_url,
                title=title,
                subtitle_source=subtitle_source,
                output_path=final_output_path,
                output_filename=output_filename,
                summary=running_summary,
                keywords=tuple(keywords),
                note_id=note.id,
                cue_count=len(translated_cues),
            )
        finally:
            # 確保處理完成或異常時徹底清除 /tmp/nyx_yt/<job_id>/
            shutil.rmtree(work_dir, ignore_errors=True)

    async def _fetch_video_info(self, url: str, work_dir: Path) -> YouTubeVideoInfo:
        cmd = [
            "yt-dlp",
            "--dump-single-json",
            "--no-warnings",
            "--skip-download",
            url,
        ]
        res = await self._command_runner(cmd, work_dir)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout).strip()[:300]
            raise YouTubePipelineError(f"yt-dlp 取得影片資訊失敗：{detail}")
        try:
            data = json.loads(res.stdout)
        except json.JSONDecodeError as exc:
            raise YouTubePipelineError("yt-dlp 回傳的影片資訊 JSON 無法解析") from exc
        if not isinstance(data, dict):
            raise YouTubePipelineError("yt-dlp 回傳的影片資訊格式不正確")

        return YouTubeVideoInfo(
            url=url,
            title=str(data.get("title") or "未命名 YouTube 影片").strip(),
            description=str(data.get("description") or "").strip(),
            upload_date=str(data.get("upload_date") or "").strip(),
            language=str(data.get("language") or "").strip(),
            video_id=str(data.get("id") or "").strip(),
            duration_seconds=(
                float(data["duration"]) if data.get("duration") is not None else None
            ),
            subtitles=dict(data.get("subtitles") or {}),
            automatic_captions=dict(data.get("automatic_captions") or {}),
        )

    async def _download_raw_mkv(self, url: str, work_dir: Path) -> Path:
        """零轉碼下載並封裝為 `raw.mkv`（強制 `--merge-output-format mkv` 流複製）。"""
        output_tpl = str(work_dir / "raw.%(ext)s")
        cmd = [
            "yt-dlp",
            "--no-warnings",
            "--merge-output-format",
            "mkv",
            "-o",
            output_tpl,
            url,
        ]
        res = await self._command_runner(cmd, work_dir)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout).strip()[:300]
            raise YouTubePipelineError(f"yt-dlp 下載影片失敗：{detail}")

        raw_mkv = work_dir / "raw.mkv"
        if raw_mkv.is_file():
            return raw_mkv

        # 若為單流格式未觸發合併（如 raw.webm / raw.mp4），以 ffmpeg -c copy 零轉碼封裝為 raw.mkv
        candidates = sorted(
            p for p in work_dir.glob("raw.*") if p.is_file() and p.suffix.lower() not in {".srt", ".vtt", ".part"}
        )
        if not candidates:
            raise YouTubePipelineError("yt-dlp 完成後找不到下載的影片檔案。")

        remux_cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(candidates[0]),
            "-c",
            "copy",
            str(raw_mkv),
        ]
        remux_res = await self._command_runner(remux_cmd, work_dir)
        if remux_res.returncode != 0 or not raw_mkv.is_file():
            detail = (remux_res.stderr or remux_res.stdout).strip()[:300]
            raise YouTubePipelineError(f"零轉碼封裝 raw.mkv 失敗：{detail}")
        return raw_mkv

    async def _download_yt_subtitle(
        self,
        *,
        url: str,
        lang: str,
        is_auto: bool,
        work_dir: Path,
        prefix: str,
    ) -> list[SubtitleCue]:
        sub_dir = work_dir / prefix
        sub_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            "yt-dlp",
            "--no-warnings",
            "--skip-download",
            "--write-auto-subs" if is_auto else "--write-subs",
            "--sub-langs",
            lang,
            "--convert-subs",
            "srt",
            "-o",
            str(sub_dir / "sub.%(ext)s"),
            url,
        ]
        res = await self._command_runner(cmd, sub_dir)
        if res.returncode != 0:
            return []
        srt_files = sorted(sub_dir.glob("*.srt"))
        if not srt_files:
            return []
        return parse_srt(srt_files[0].read_text(encoding="utf-8", errors="replace"))

    async def _acquire_subtitles(
        self,
        *,
        info: YouTubeVideoInfo,
        work_dir: Path,
        raw_mkv_path: Path | None,
        job_id: str,
        character_id: str,
        download_video: bool,
    ) -> tuple[list[SubtitleCue], SubtitleSourceKind]:
        """步驟 2：字幕來源三層分流（人工字幕 → 新版高品質英文自動字幕 → Groq Whisper ASR）。"""
        # 第 1 層：人工上傳字幕
        manual_lang = pick_manual_subtitle_lang(
            info.subtitles,
            original_language=info.language,
        )
        if manual_lang is not None:
            manual_cues = await self._download_yt_subtitle(
                url=info.url,
                lang=manual_lang,
                is_auto=False,
                work_dir=work_dir,
                prefix="subs_manual",
            )
            if manual_cues:
                return manual_cues, "manual_subtitles"

        # 第 2 層：新版英文自動字幕（language=en* + upload_date >= 20260204 + 前 20 行品質檢查通過）
        lang_lower = (info.language or "").strip().lower()
        is_english_video = lang_lower == "en" or lang_lower.startswith("en-")
        is_new_enough = bool(info.upload_date) and info.upload_date >= NEW_AUTO_EN_CUTOFF_DATE
        auto_en_lang = pick_auto_english_lang(info.automatic_captions)
        if is_english_video and is_new_enough and auto_en_lang is not None:
            auto_cues = await self._download_yt_subtitle(
                url=info.url,
                lang=auto_en_lang,
                is_auto=True,
                work_dir=work_dir,
                prefix="subs_auto_en",
            )
            if auto_cues and check_auto_english_quality(auto_cues, sample_size=20):
                return auto_cues, "auto_en_v2"

        # 第 3 層：Groq Whisper ASR 退路（舊英文片、未通過檢查、所有日文與其他語言）
        self._publish(
            YouTubeJobUpdate(
                job_id=job_id,
                character_id=character_id,
                url=info.url,
                title=info.title,
                status="transcribing",
                progress=52,
                download_video=download_video,
                subtitle_source="groq_whisper",
                message=f"正在抽取音軌並透過 Groq Whisper 辨識語音《{info.title}》…",
            )
        )
        asr_cues = await self._transcribe_with_groq_fallback(
            info=info,
            work_dir=work_dir,
            raw_mkv_path=raw_mkv_path,
        )
        return asr_cues, "groq_whisper"

    async def _detect_audio_extension(self, raw_mkv_path: Path, work_dir: Path) -> str:
        """以輕量 ffprobe 判斷音軌封裝副檔名（opus/vorbis → webm，其餘 → m4a）。"""
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(raw_mkv_path),
        ]
        try:
            res = await self._command_runner(cmd, work_dir)
            codec = res.stdout.strip().lower()
            if codec in ("opus", "vorbis"):
                return "webm"
        except Exception:
            pass
        return "m4a"

    async def _extract_audio_zero_transcode(
        self,
        *,
        info: YouTubeVideoInfo,
        work_dir: Path,
        raw_mkv_path: Path | None,
    ) -> Path:
        """零轉碼抽取原始音軌（`ffmpeg -i raw.mkv -vn -c:a copy audio.<ext>`）。"""
        if raw_mkv_path is not None and raw_mkv_path.is_file():
            ext = await self._detect_audio_extension(raw_mkv_path, work_dir)
            audio_path = work_dir / f"audio.{ext}"
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(raw_mkv_path),
                "-vn",
                "-c:a",
                "copy",
                str(audio_path),
            ]
            res = await self._command_runner(cmd, work_dir)
            if res.returncode == 0 and audio_path.is_file():
                return audio_path

            # 若原音軌編碼與第一次副檔名容器不相容（如 opus 進 m4a），自動改試另一容器仍維持零轉碼
            alt_ext = "webm" if ext == "m4a" else "m4a"
            alt_path = work_dir / f"audio.{alt_ext}"
            alt_cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(raw_mkv_path),
                "-vn",
                "-c:a",
                "copy",
                str(alt_path),
            ]
            alt_res = await self._command_runner(alt_cmd, work_dir)
            if alt_res.returncode == 0 and alt_path.is_file():
                return alt_path
            detail = (alt_res.stderr or res.stderr).strip()[:300]
            raise YouTubePipelineError(f"零轉碼抽取音軌失敗：{detail}")

        # 未下載影片（download_video=False）時，直接以 yt-dlp 抓最佳純音軌（零轉碼）
        audio_tpl = str(work_dir / "audio.%(ext)s")
        cmd = [
            "yt-dlp",
            "--no-warnings",
            "-f",
            "bestaudio",
            "-o",
            audio_tpl,
            info.url,
        ]
        res = await self._command_runner(cmd, work_dir)
        if res.returncode != 0:
            detail = (res.stderr or res.stdout).strip()[:300]
            raise YouTubePipelineError(f"下載純音軌失敗：{detail}")
        candidates = sorted(p for p in work_dir.glob("audio.*") if p.is_file())
        if not candidates:
            raise YouTubePipelineError("下載純音軌完成後找不到音訊檔案。")
        return candidates[0]

    async def _transcribe_with_groq_fallback(
        self,
        *,
        info: YouTubeVideoInfo,
        work_dir: Path,
        raw_mkv_path: Path | None,
    ) -> list[SubtitleCue]:
        """24MB 分級音軌準備＋Groq `whisper-large-v3-turbo` 語音辨識（含長片切段拼接）。"""
        audio_path = await self._extract_audio_zero_transcode(
            info=info,
            work_dir=work_dir,
            raw_mkv_path=raw_mkv_path,
        )

        # 第 1 級：原始零轉碼音軌 <= 24MB -> 直送 Groq
        if audio_path.stat().st_size <= self._max_audio_bytes:
            payload = await self._groq_transcriber(audio_path, info.language or None)
            return self._verbose_json_to_cues(payload, time_offset=0.0)

        # 第 2 級：> 24MB -> 退回重壓為 16kHz 單聲道 32kbps MP3
        compressed_path = work_dir / "audio_compressed.mp3"
        compress_cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(audio_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "32k",
            "-c:a",
            "libmp3lame",
            str(compressed_path),
        ]
        comp_res = await self._command_runner(compress_cmd, work_dir)
        if comp_res.returncode != 0 or not compressed_path.is_file():
            detail = (comp_res.stderr or comp_res.stdout).strip()[:300]
            raise YouTubePipelineError(f"音軌超過 24MB 後降壓 MP3 失敗：{detail}")

        if compressed_path.stat().st_size <= self._max_audio_bytes:
            payload = await self._groq_transcriber(compressed_path, info.language or None)
            return self._verbose_json_to_cues(payload, time_offset=0.0)

        # 第 3 級：極端長片壓縮後仍 > 24MB -> 以 ffmpeg -f segment 切段並依時間偏移量拼接
        seg_dir = work_dir / "segments"
        seg_dir.mkdir(parents=True, exist_ok=True)
        seg_pattern = str(seg_dir / "seg_%03d.mp3")
        seg_cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(compressed_path),
            "-f",
            "segment",
            "-segment_time",
            str(self._segment_duration_seconds),
            "-c",
            "copy",
            seg_pattern,
        ]
        seg_res = await self._command_runner(seg_cmd, work_dir)
        if seg_res.returncode != 0:
            detail = (seg_res.stderr or seg_res.stdout).strip()[:300]
            raise YouTubePipelineError(f"超長音軌切段失敗：{detail}")

        seg_files = sorted(seg_dir.glob("seg_*.mp3"))
        if not seg_files:
            raise YouTubePipelineError("音軌切段完成後找不到任何分段檔案。")

        all_cues: list[SubtitleCue] = []
        offset_seconds = 0.0
        for seg_file in seg_files:
            payload = await self._groq_transcriber(seg_file, info.language or None)
            seg_cues = self._verbose_json_to_cues(
                payload,
                time_offset=offset_seconds,
                start_index=len(all_cues) + 1,
            )
            all_cues.extend(seg_cues)
            seg_duration = payload.get("duration")
            if isinstance(seg_duration, (int, float)) and seg_duration > 0:
                offset_seconds += float(seg_duration)
            else:
                offset_seconds += float(self._segment_duration_seconds)
        return all_cues

    @staticmethod
    def _verbose_json_to_cues(
        payload: dict[str, Any],
        *,
        time_offset: float = 0.0,
        start_index: int = 1,
    ) -> list[SubtitleCue]:
        """將 Groq Whisper `verbose_json`（優先字級 `words` 重組，並由 `segments` 防漏字補回）轉為連續 `SubtitleCue`。"""
        raw_words = payload.get("words")
        raw_segments = payload.get("segments")
        words_list = raw_words if isinstance(raw_words, list) else None
        segments_list = raw_segments if isinstance(raw_segments, list) else None

        if words_list or segments_list:
            regrouped = regroup_words_to_cues(
                words_list,
                segments_list,
                time_offset=time_offset,
            )
            return [
                SubtitleCue(
                    index=start_index + i,
                    start_seconds=cue.start_seconds,
                    end_seconds=cue.end_seconds,
                    text=cue.text,
                )
                for i, cue in enumerate(regrouped)
            ]

        fallback_text = " ".join(str(payload.get("text") or "").split()).strip()
        if fallback_text:
            dur = float(payload.get("duration") or 5.0)
            base_cue = SubtitleCue(
                index=start_index,
                start_seconds=time_offset,
                end_seconds=time_offset + max(0.5, dur),
                text=fallback_text,
            )
            return [
                SubtitleCue(
                    index=start_index + i,
                    start_seconds=c.start_seconds,
                    end_seconds=c.end_seconds,
                    text=c.text,
                )
                for i, c in enumerate(
                    split_cue_proportionally(
                        base_cue,
                        max_chars=WORD_REGROUP_MAX_CHARS,
                        max_words=WORD_REGROUP_MAX_WORDS,
                        max_duration_seconds=WORD_REGROUP_MAX_DURATION_SECONDS,
                    )
                )
            ]
        return []

    async def _default_groq_transcribe(
        self,
        audio_path: Path,
        language: str | None = None,
    ) -> dict[str, Any]:
        """預設 Groq `whisper-large-v3` 非同步語音辨識（啟用 word+segment 字級時間戳、temperature=0、強制 IPv4）。"""
        if not self._groq_api_key:
            raise YouTubePipelineError(
                "尚未設定 GROQ_API_KEY（請於 .env.secrets 填入後重啟服務），無法執行語音辨識。"
            )
        headers = {"Authorization": f"Bearer {self._groq_api_key}"}
        # httpx.AsyncClient 的 data 必須為 dict（清單值會自動展開為多個同名 multipart 欄位）
        form_data: dict[str, str | list[str]] = {
            "model": self._groq_whisper_model,
            "response_format": "verbose_json",
            "temperature": "0",
            "timestamp_granularities[]": ["word", "segment"],
        }
        if language:
            lang_code = language.strip().lower().split("-", maxsplit=1)[0]
            if len(lang_code) == 2:
                form_data["language"] = lang_code

        audio_bytes = audio_path.read_bytes()
        mime = "audio/mpeg" if audio_path.suffix.lower() == ".mp3" else "application/octet-stream"
        async with build_ipv4_httpx_async_client(timeout=180.0) as client:
            resp = await client.post(
                GROQ_TRANSCRIPTION_URL,
                headers=headers,
                data=form_data,
                files={"file": (audio_path.name, audio_bytes, mime)},
            )
        if resp.status_code >= 400:
            raise YouTubePipelineError(
                f"Groq Whisper API 呼叫失敗（HTTP {resp.status_code}）：{resp.text[:240]}"
            )
        parsed = resp.json()
        if not isinstance(parsed, dict):
            raise YouTubePipelineError("Groq Whisper API 回傳格式非 JSON 物件")
        return parsed

    async def _translate_and_summarize(
        self,
        cues: Sequence[SubtitleCue],
        *,
        info: YouTubeVideoInfo,
    ) -> tuple[list[SubtitleCue], str, list[str]]:
        """步驟 3：三軌分流極簡 `id|譯文` 翻譯與摘要（軌道 A 短片直出／軌道 B 隱式快取兩波並發／軌道 C 兩階段輕量並發）。"""
        if self._bg_provider is None:
            raise YouTubePipelineError("背景 LLM Provider 未初始化，無法執行字幕翻譯與摘要。")

        batches: list[list[SubtitleCue]] = [
            list(cues[i : i + self._batch_size]) for i in range(0, len(cues), self._batch_size)
        ]
        # 鎖定翻譯請求選項，確保 Wave 1、Wave 2 與重試間 100% byte-for-byte 一致
        fixed_options = LLMGenerateOptions(temperature=0.2)
        translated_map: dict[int, str] = {}
        final_summary = ""
        keywords: list[str] = []

        if len(batches) <= 1:
            # --- 軌道 A：短片單批直出（1 次呼叫完成翻譯＋大意） ---
            system_prompt = _build_translation_system_prompt(info)
            batch_map, batch_sum, batch_kw = await self._translate_batch_with_retry(
                batches[0],
                system_prompt=system_prompt,
                options=fixed_options,
                batch_label="1/1",
                include_summary=True,
                include_lines_in_user=True,
            )
            translated_map.update(batch_map)
            final_summary = batch_sum
            keywords = _merge_keywords(keywords, batch_kw)
        else:
            full_transcript = format_transcript_lines(cues)
            cached_system_prompt = _build_cached_full_transcript_system_prompt(info, full_transcript)
            est_prefix_tokens = estimate_token_count(cached_system_prompt)
            bg_service_tier = str(
                getattr(self._bg_provider, "service_tier", "standard") or "standard"
            ).strip().lower()
            use_implicit_cache_track = (
                bg_service_tier != "flex"
                and self._cache_min_tokens <= est_prefix_tokens <= self._cache_max_tokens
            )

            if use_implicit_cache_track:
                # --- 軌道 B：標準 10～20 分鐘片（standard 層級）——隱式 Prompt Cache 兩波並發 ---
                # Wave 1：單發第 1 批預熱快取並一次產出全片大意與關鍵詞
                w1_map, w1_sum, w1_kw = await self._translate_batch_with_retry(
                    batches[0],
                    system_prompt=cached_system_prompt,
                    options=fixed_options,
                    batch_label=f"1/{len(batches)}",
                    include_summary=True,
                    include_lines_in_user=False,
                )
                translated_map.update(w1_map)
                final_summary = w1_sum
                keywords = _merge_keywords(keywords, w1_kw)

                # Wave 2：第 2～N 批並發收割快取（共用 100% 一致 system_instruction 與 options）
                sem = asyncio.Semaphore(self._translation_concurrency)

                async def _run_wave2_batch(idx: int, batch: list[SubtitleCue]) -> dict[int, str]:
                    async with sem:
                        b_map, _, _ = await self._translate_batch_with_retry(
                            batch,
                            system_prompt=cached_system_prompt,
                            options=fixed_options,
                            batch_label=f"{idx + 1}/{len(batches)}",
                            include_summary=False,
                            include_lines_in_user=False,
                        )
                        return b_map

                wave2_results = await asyncio.gather(
                    *(_run_wave2_batch(i, batches[i]) for i in range(1, len(batches)))
                )
                for b_map in wave2_results:
                    translated_map.update(b_map)
            else:
                # --- 軌道 C：低於 4,500 或超過 15,000 tokens——Pass 1 全局抽取＋Pass 2 並發翻譯 ---
                final_summary, keywords, glossary = await self._extract_global_summary_and_glossary(
                    cues,
                    info=info,
                    options=fixed_options,
                )
                batch_system_prompt = _build_translation_system_prompt(
                    info,
                    glossary=glossary,
                    brief_summary=final_summary,
                )
                sem = asyncio.Semaphore(self._translation_concurrency)

                async def _run_pass2_batch(idx: int, batch: list[SubtitleCue]) -> dict[int, str]:
                    async with sem:
                        b_map, _, _ = await self._translate_batch_with_retry(
                            batch,
                            system_prompt=batch_system_prompt,
                            options=fixed_options,
                            batch_label=f"{idx + 1}/{len(batches)}",
                            include_summary=False,
                            include_lines_in_user=True,
                        )
                        return b_map

                pass2_results = await asyncio.gather(
                    *(_run_pass2_batch(i, batches[i]) for i in range(len(batches)))
                )
                for b_map in pass2_results:
                    translated_map.update(b_map)

        final_cues = [
            SubtitleCue(
                index=idx,
                start_seconds=cue.start_seconds,
                end_seconds=cue.end_seconds,
                text=translated_map.get(cue.index, cue.text),
            )
            for idx, cue in enumerate(cues, start=1)
        ]
        if not final_summary:
            sample_preview = " ".join(c.text for c in final_cues[:8])[:320]
            final_summary = f"影片《{info.title}》重點節錄：{sample_preview}"
        return final_cues, final_summary, keywords

    async def _extract_global_summary_and_glossary(
        self,
        cues: Sequence[SubtitleCue],
        *,
        info: YouTubeVideoInfo,
        options: LLMGenerateOptions,
    ) -> tuple[str, list[str], str]:
        """軌道 C Pass 1：1 次呼叫全局抽取影片大意、關鍵詞與 200～300 字譯名表。"""
        assert self._bg_provider is not None
        plain_lines = [cue.text for cue in cues if cue.text.strip()]
        joined = "\n".join(plain_lines)
        # 若為極端超長片，取前／中／後代表段抽樣避免單次摘要輸入過膨脹
        if len(joined) > 18000:
            head = joined[:7000]
            mid_start = max(7000, len(joined) // 2 - 2500)
            mid = joined[mid_start : mid_start + 5000]
            tail = joined[-6000:]
            joined = f"{head}\n...\n{mid}\n...\n{tail}"

        system_prompt = _build_pass1_global_extract_system_prompt(info)
        user_prompt = f"以下是影片純文字逐字稿，請產出 SUMMARY、KEYWORDS 與 GLOSSARY：\n{joined}"
        try:
            with use_usage_context(slot="translation", feature="translation"):
                raw_reply = await self._bg_provider.generate(
                    [ChatMessage.text("user", user_prompt)],
                    system_instruction=system_prompt,
                    options=options,
                )
            _, summary, keywords, glossary = parse_pipe_translation_reply(raw_reply)
            return summary, keywords, glossary
        except Exception as exc:
            logger.warning("軌道 C Pass 1 全局摘要與譯名表抽取異常（%s），降級繼續並發翻譯", exc)
            return "", [], ""

    async def _invoke_translation_batch(
        self,
        batch: Sequence[SubtitleCue],
        *,
        system_prompt: str,
        options: LLMGenerateOptions | None = None,
        batch_label: str = "1/1",
        include_summary: bool = True,
        include_lines_in_user: bool = True,
        previous_summary: str = "",
        previous_keywords: Sequence[str] = (),
    ) -> tuple[dict[int, str], str, list[str]]:
        """呼叫背景模型處理單一批次（極簡 `id|譯文` 格式，軌道 B 帶首尾句前 15 字錨點；保留舊參數向下相容）。"""
        del previous_summary, previous_keywords
        assert self._bg_provider is not None
        effective_options = options if options is not None else LLMGenerateOptions(temperature=0.2)
        first_cue = batch[0]
        last_cue = batch[-1]
        expected_ids = [cue.index for cue in batch]
        id_range_desc = (
            f"第 {first_cue.index} 句"
            if len(batch) == 1
            else f"第 {first_cue.index}～{last_cue.index} 句（共 {len(batch)} 句）"
        )
        first_anchor = _format_anchor_preview(first_cue.text)
        last_anchor = _format_anchor_preview(last_cue.text)

        if include_lines_in_user:
            lines_block = format_transcript_lines(batch)
            if include_summary:
                user_prompt = (
                    f"批次 {batch_label}：請先輸出全片 SUMMARY（300～500 字）與 KEYWORDS，"
                    f"再逐行翻譯以下 {id_range_desc}（格式 `id|繁中譯文`）：\n"
                    f"{lines_block}"
                )
            else:
                user_prompt = (
                    f"批次 {batch_label}：請逐行翻譯以下 {id_range_desc}（格式 `id|繁中譯文`，不要輸出摘要）：\n"
                    f"{lines_block}"
                )
        else:
            # 軌道 B（隱式快取）：全文已鎖死在 system_instruction，user 僅送範圍＋首尾 15 字錨點
            anchor_block = (
                f"起點錨點 id={first_cue.index}：「{first_anchor}」\n"
                f"終點錨點 id={last_cue.index}：「{last_anchor}」"
            )
            if include_summary:
                user_prompt = (
                    f"批次 {batch_label}：請先根據完整逐字稿輸出全片 SUMMARY（300～500 字）與 KEYWORDS，"
                    f"再翻譯 {id_range_desc}，嚴格只輸出此區間的 `id|繁中譯文`。\n"
                    f"{anchor_block}"
                )
            else:
                user_prompt = (
                    f"批次 {batch_label}：請對照完整逐字稿上下文翻譯 {id_range_desc}，"
                    f"僅輸出此區間的 `id|繁中譯文`，不要輸出摘要或其他說明。\n"
                    f"{anchor_block}"
                )

        with use_usage_context(slot="translation", feature="translation"):
            raw_reply = await self._bg_provider.generate(
                [ChatMessage.text("user", user_prompt)],
                system_instruction=system_prompt,
                options=effective_options,
            )
        translations, summary, keywords, _ = parse_pipe_translation_reply(
            raw_reply,
            expected_ids=expected_ids,
        )
        return translations, summary, keywords

    async def _translate_batch_with_retry(
        self,
        batch: Sequence[SubtitleCue],
        *,
        system_prompt: str,
        options: LLMGenerateOptions,
        batch_label: str,
        include_summary: bool,
        include_lines_in_user: bool,
    ) -> tuple[dict[int, str], str, list[str]]:
        """執行批次翻譯防呆：嚴格驗證 ID 集合對齊與目標語言比例，異常時拆半或單句降級重試。"""
        expected_ids = [cue.index for cue in batch]
        try:
            translations, summary, keywords = await self._invoke_translation_batch(
                batch,
                system_prompt=system_prompt,
                options=options,
                batch_label=batch_label,
                include_summary=include_summary,
                include_lines_in_user=include_lines_in_user,
            )
        except Exception as exc:
            logger.warning("YouTube 批次翻譯 %s 呼叫或解析異常（%s），準備降級重試", batch_label, exc)
            translations, summary, keywords = {}, "", []

        missing_ids = [cid for cid in expected_ids if cid not in translations]
        lang_ok = _check_target_chinese_ratio(batch, translations)
        if not missing_ids and lang_ok:
            return translations, summary, keywords

        # 情況 A：若批次大於 2 句且整體語言異常或漏超過一半，先拆成兩個小批次重試
        if len(batch) > 2 and (not lang_ok or len(missing_ids) > max(1, len(batch) // 2)):
            mid = len(batch) // 2
            left_map, left_sum, left_kw = await self._translate_batch_with_retry(
                batch[:mid],
                system_prompt=system_prompt,
                options=options,
                batch_label=f"{batch_label}.a",
                include_summary=include_summary and not summary,
                include_lines_in_user=include_lines_in_user,
            )
            right_map, right_sum, right_kw = await self._translate_batch_with_retry(
                batch[mid:],
                system_prompt=system_prompt,
                options=options,
                batch_label=f"{batch_label}.b",
                include_summary=False,
                include_lines_in_user=include_lines_in_user,
            )
            combined = {**left_map, **right_map}
            return (
                combined,
                summary or left_sum or right_sum,
                _merge_keywords(keywords, _merge_keywords(left_kw, right_kw)),
            )

        # 情況 B：針對漏掉或未翻譯（含漏翻日文假名）的單句逐句降級重試
        target_ids = list(missing_ids)
        for cue in batch:
            if cue.index in target_ids:
                continue
            translated = translations.get(cue.index, "")
            if _LATIN_OR_KANA_RE.search(cue.text):
                kana_cnt = len(_KANA_RE.findall(translated))
                non_sp = max(1, len(re.sub(r"\s+", "", translated)))
                leaked_kana = kana_cnt >= 3 and (kana_cnt / non_sp) >= 0.25
                if _CJK_RE.search(translated) is None or leaked_kana:
                    target_ids.append(cue.index)
        cue_by_id = {cue.index: cue for cue in batch}
        for cid in target_ids:
            single_cue = cue_by_id[cid]
            try:
                single_map, single_sum, single_kw = await self._invoke_translation_batch(
                    [single_cue],
                    system_prompt=system_prompt,
                    options=options,
                    batch_label=f"{batch_label}#id{cid}",
                    include_summary=False,
                    include_lines_in_user=include_lines_in_user,
                )
                if cid in single_map:
                    translations[cid] = single_map[cid]
                if not summary and single_sum:
                    summary = single_sum
                if single_kw:
                    keywords = _merge_keywords(keywords, single_kw)
            except Exception as exc:
                logger.warning("單句重試 id=%s 失敗，暫保留原文：%s", cid, exc)

            if cid not in translations:
                translations[cid] = single_cue.text

        return translations, summary, keywords

    async def _mux_soft_subtitle(
        self,
        raw_mkv_path: Path,
        srt_path: Path,
        output_mkv_path: Path,
        work_dir: Path,
    ) -> None:
        """步驟 4：嚴格零轉碼內封繁體中文軟字幕至 MKV（`-c copy`）。"""
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(raw_mkv_path),
            "-i",
            str(srt_path),
            "-map",
            "0",
            "-map",
            "1",
            "-c",
            "copy",
            "-metadata:s:s:0",
            "language=zho",
            "-metadata:s:s:0",
            "title=繁體中文 (AI)",
            "-disposition:s:0",
            "default",
            str(output_mkv_path),
        ]
        res = await self._command_runner(cmd, work_dir)
        if res.returncode != 0 or not output_mkv_path.is_file():
            detail = (res.stderr or res.stdout).strip()[:300]
            raise YouTubePipelineError(f"ffmpeg 零轉碼封裝軟字幕失敗：{detail}")

    async def _save_youtube_note(
        self,
        *,
        info: YouTubeVideoInfo,
        summary: str,
        keywords: Sequence[str],
        output_filename: str,
    ) -> KnowledgeNoteItem:
        """將滾動摘要、成品檔名與影片網址寫入隔離的 `ExternalKnowledgeStore`（`knowledge_notes`）。"""
        meta_parts: list[str] = []
        if output_filename:
            meta_parts.append(f"成品檔名：{output_filename}")
        if info.url:
            meta_parts.append(f"連結：{info.url}")
        enriched_summary = (
            f"{summary.strip()}（{'｜'.join(meta_parts)}）" if meta_parts else summary.strip()
        )
        return await self._external_store.save_knowledge_note(
            topic=f"[YouTube] {info.title}",
            summary=enriched_summary,
            keywords=keywords,
            source_url=info.url,
            source_type="youtube",
        )


__all__ = [
    "ANCHOR_PREVIEW_CHARS",
    "DEFAULT_DESCRIPTION_MAX_CHARS",
    "DEFAULT_SEGMENT_DURATION_SECONDS",
    "DEFAULT_TRANSLATION_BATCH_SIZE",
    "DEFAULT_TRANSLATION_CONCURRENCY",
    "GROQ_MAX_AUDIO_BYTES",
    "GROQ_TRANSCRIPTION_URL",
    "GROQ_WHISPER_MODEL",
    "IMPLICIT_CACHE_MAX_PREFIX_TOKENS",
    "IMPLICIT_CACHE_MIN_PREFIX_TOKENS",
    "NEW_AUTO_EN_CUTOFF_DATE",
    "WHISPER_SHORT_DUPLICATE_MAX_SECONDS",
    "CommandResult",
    "CommandRunner",
    "GroqTranscriber",
    "SubtitleCue",
    "SubtitleSourceKind",
    "TRANSLATED_CUE_MAX_CHARS",
    "WordToken",
    "YouTubeDailyQuotaGuard",
    "YouTubeJobStatus",
    "YouTubeJobUpdate",
    "YouTubePipelineError",
    "YouTubePipelineResult",
    "YouTubePipelineService",
    "YouTubeVideoInfo",
    "check_auto_english_quality",
    "default_command_runner",
    "estimate_token_count",
    "filter_whisper_hallucinations",
    "format_srt",
    "format_srt_timestamp",
    "format_transcript_lines",
    "parse_pipe_translation_reply",
    "parse_srt",
    "pick_auto_english_lang",
    "pick_manual_subtitle_lang",
    "regroup_words_to_cues",
    "sanitize_and_validate_cues",
    "sanitize_filename",
    "split_cue_proportionally",
    "split_long_translated_cues",
    "validate_youtube_url",
]
