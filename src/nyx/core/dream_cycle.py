"""第二層長期記憶：DreamCycle 每日角色日記排程器（`diaries`）。

核心規則：
1. **輕量排程**：於 FastAPI `lifespan` 啟動背景 `asyncio.Task`（預設每 10 分鐘檢查一次系統時間，支援優雅 cancel）。
2. **觸發條件**：當時間跨過每日 `03:30` 時掃描各角色：
   - 僅針對「昨日有新對話紀錄」且 `diaries` 表中「尚未存在昨日日記」的角色呼叫便宜模型生成。
   - **昨日無對話者直接跳過**（零成本）。
3. **內容與防呆**：
   - 以角色第一人稱視角（帶入精簡人設性格）將昨日對話濃縮為 `80~100` 字內的心情日記，並輸出 3~5 個關鍵詞（JSON 格式）。
   - 受共用 `DailyLLMBudgetGuard` 每日上限與 SQLite `UNIQUE(character_id, diary_date)` 保護。
"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, time, timedelta
from typing import Any

from nyx.characters import CharacterCard, CharacterRegistry
from nyx.core.long_term_memory import DailyLLMBudgetGuard, parse_json_object
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, use_usage_context
from nyx.memory import ChatSessionMessage, LongTermMemoryStore

logger = logging.getLogger(__name__)

# 可調整常數
DEFAULT_DREAM_CHECK_INTERVAL_SECONDS: float = 600.0  # 每 10 分鐘檢查一次系統時間
DEFAULT_DREAM_HOUR: int = 3
DEFAULT_DREAM_MINUTE: int = 30  # 每日本地時間 03:30 後執行昨日日記彙整
DEFAULT_DIARY_MAX_CHARS: int = 110  # 預留 10 字標點緩衝，避免 98~100 字時截斷結尾句號
DEFAULT_DIARY_PERSONA_MAX_CHARS: int = 80

_EMO_TAG_PATTERN = re.compile(r"\[EMO(?::|\s+)\s*[A-Za-z0-9_-]+\s*\]", re.IGNORECASE)

DIARY_SYSTEM_PROMPT = (
    "依指定角色精簡人設，以第一人稱台灣繁體中文口吻將昨日對話濃縮為 80~100 字內心情日記。"
    '只輸出合法 JSON：{"content":"日記內文","keywords":["詞1","詞2","詞3"],'
    '"self_note":"選填，若今日互動讓你對自己的心態或與對方的相處默契有新體悟，用 40 字內第一人稱記一句；沒有就回傳 null 或空字串"}'
    "（3~5個關鍵詞，勿加[EMO]或額外文字）。"
)

_EMPTY_SELF_NOTE_VALUES: frozenset[str] = frozenset({"", "null", "none", "無", "沒有", "略"})


def build_concise_character_brief(
    card: CharacterCard,
    *,
    max_chars: int = DEFAULT_DIARY_PERSONA_MAX_CHARS,
) -> str:
    """僅擷取角色卡核心「名稱、性格關鍵詞與口癖」（約 30~80 字），不帶入 Few-Shot 或防 OOC 長文。"""
    name = card.name.strip()
    tagline = " ".join(card.tagline.strip().split())

    # 若 tagline 已精煉（>= 12 字），直接搭配 persona 首句補齊口癖並嚴格截斷於 max_chars 內
    persona_compact = " ".join(card.persona.strip().split())
    first_sentence = re.split(r"[。！？!?]", persona_compact, maxsplit=1)[0].strip()

    if tagline:
        brief = f"{name}：{tagline}"
        if len(brief) < 35 and first_sentence and first_sentence not in brief:
            brief = f"{brief}；{first_sentence}"
    else:
        brief = f"{name}：{first_sentence or persona_compact}"

    if len(brief) > max_chars:
        brief = brief[:max_chars].rstrip("，、；： ")
    return brief


def _format_day_transcript(messages: Sequence[ChatSessionMessage]) -> str:
    """將昨日對話整理為精簡純文字，移除 [EMO] 標籤以壓低 Input Token 消耗。"""
    lines: list[str] = []
    for msg in messages:
        speaker = "使用者" if msg.role == "user" else ("我" if msg.role == "assistant" else "系統")
        text = _EMO_TAG_PATTERN.sub("", msg.content).strip()
        if msg.attachments:
            att_note = " ".join(
                "[附圖]" if a.kind == "image" else f"[附件：{a.original_filename or a.relative_path}]"
                for a in msg.attachments
            )
            text = f"{text} {att_note}".strip()
        lines.append(f"{speaker}：{text}")
    return "\n".join(lines)


def _parse_diary_payload(payload: dict[str, Any], *, max_chars: int) -> tuple[str, list[str], str]:
    """驗證並清理模型回傳的日記 JSON 內容、關鍵詞與選填 `self_note`（L4 自我體悟）。"""
    content = " ".join(str(payload.get("content", "") or "").strip().split())
    if not content:
        raise ValueError("日記 JSON 的 content 不可為空白")
    if len(content) > max_chars:
        content = content[:max_chars].rstrip()

    raw_keywords = payload.get("keywords", [])
    if isinstance(raw_keywords, str):
        keywords = [kw.strip() for kw in raw_keywords.split() if kw.strip()]
    elif isinstance(raw_keywords, list):
        keywords = [str(kw).strip() for kw in raw_keywords if str(kw).strip()]
    else:
        raise ValueError("日記 JSON 的 keywords 必須為陣列或字串")

    raw_note = payload.get("self_note")
    self_note = ""
    if isinstance(raw_note, str):
        cleaned_note = " ".join(raw_note.strip().split())
        if cleaned_note.lower() not in _EMPTY_SELF_NOTE_VALUES:
            self_note = cleaned_note

    return content, keywords[:5], self_note


def _date_utc_window(target_date_str: str, tz_info: Any) -> tuple[datetime, datetime]:
    """依指定日期字串（YYYY-MM-DD）與時區計算該日對應的 UTC `[start, end)` 時間區間。"""
    tz = tz_info or UTC
    day = datetime.fromisoformat(target_date_str).date()
    start_utc = datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)
    end_utc = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
    return start_utc, end_utc


def _yesterday_utc_window(current_dt: datetime) -> tuple[str, datetime, datetime]:
    """依 `current_dt` 所在時區計算昨日日期字串（YYYY-MM-DD）及對應的 UTC 起訖時間範圍。"""
    tz = current_dt.tzinfo or UTC
    localized = current_dt if current_dt.tzinfo is not None else current_dt.replace(tzinfo=UTC)
    today_date = localized.date()
    yesterday_date = today_date - timedelta(days=1)

    yesterday_start = datetime.combine(yesterday_date, time.min, tzinfo=tz).astimezone(UTC)
    today_start = datetime.combine(today_date, time.min, tzinfo=tz).astimezone(UTC)
    return yesterday_date.isoformat(), yesterday_start, today_start


class DreamCycleScheduler:
    """每日 03:30 輕量背景排程器，為昨日有互動的角色自動生成第一人稱心情日記。"""

    def __init__(
        self,
        *,
        store: LongTermMemoryStore,
        registry: CharacterRegistry,
        provider: BaseLLMProvider,
        budget_guard: DailyLLMBudgetGuard,
        check_interval_seconds: float = DEFAULT_DREAM_CHECK_INTERVAL_SECONDS,
        trigger_hour: int = DEFAULT_DREAM_HOUR,
        trigger_minute: int = DEFAULT_DREAM_MINUTE,
        max_diary_chars: int = DEFAULT_DIARY_MAX_CHARS,
        clock: Callable[[], datetime] | None = None,
        is_standby_fn: Callable[[], bool] | None = None,
    ) -> None:
        if check_interval_seconds <= 0:
            raise ValueError("check_interval_seconds 必須大於 0")
        if not (0 <= trigger_hour <= 23 and 0 <= trigger_minute <= 59):
            raise ValueError("trigger_hour / trigger_minute 時間設定不合法")

        self._store: LongTermMemoryStore = store
        self._registry: CharacterRegistry = registry
        self._provider: BaseLLMProvider = provider
        self._budget_guard: DailyLLMBudgetGuard = budget_guard
        self._check_interval_seconds: float = check_interval_seconds
        self._trigger_hour: int = trigger_hour
        self._trigger_minute: int = trigger_minute
        self._max_diary_chars: int = max_diary_chars
        # 預設採用系統本地時區（搭配容器 TZ=Asia/Taipei 可準時於台灣時間凌晨 03:30 觸發）
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now().astimezone())
        self._is_standby_fn: Callable[[], bool] | None = is_standby_fn

        self._loop_task: asyncio.Task[None] | None = None
        # 記錄各角色最後執行純 SQL 權重衰減的日期（YYYY-MM-DD），避免同日每 10 分鐘輪詢重複衰減
        self._last_decay_date: dict[str, str] = {}

    @property
    def is_running(self) -> bool:
        """背景排程迴圈是否正在運行中。"""
        return self._loop_task is not None and not self._loop_task.done()

    def _build_diary_prompt(
        self,
        card: CharacterCard,
        yesterday_date: str,
        messages: Sequence[ChatSessionMessage],
    ) -> str:
        """僅帶入精簡人設（30~80 字）與昨日精簡對話，大幅壓低日記生成的 Input Token。"""
        brief = build_concise_character_brief(card)
        transcript = _format_day_transcript(messages)
        return (
            f"人設：{brief}\n"
            f"日記日期：{yesterday_date}\n"
            f"昨日對話：\n{transcript}"
        )

    async def run_if_due(self, *, now: datetime | None = None) -> list[str]:
        """檢查是否已跨過每日觸發時間（預設 03:30）；若達時間則掃描各角色執行純 SQL 衰減並補齊昨日日記。

        若長期掛機模式（`standby_mode_enabled`）開啟，則完全凍結：跳過日記生成與所有 `core_memory` 權重衰減。

        Returns:
            本次成功新寫入昨日日記的 `character_id` 清單。
        """
        if self._is_standby_fn is not None and self._is_standby_fn():
            return []
        current_dt = now if now is not None else self._clock()
        if (current_dt.hour, current_dt.minute) < (self._trigger_hour, self._trigger_minute):
            return []

        today_date_str = current_dt.date().isoformat()
        yesterday_date, start_utc, end_utc = _yesterday_utc_window(current_dt)
        generated: list[str] = []

        for card in self._registry.list_all():
            cid = card.character_id

            # 0. 純 SQL 零成本時間衰減（每日每角色最多執行 1 次；就算昨日無對話也應自然衰減）
            if self._last_decay_date.get(cid) != today_date_str:
                try:
                    decay_res = await self._store.decay_core_memories(cid, now=current_dt)
                    self._last_decay_date[cid] = today_date_str
                    if decay_res["decayed"] > 0:
                        logger.info(
                            "DreamCycle 純 SQL 記憶衰減完成 (character_id=%s, decayed=%d, archived=%d)",
                            cid,
                            decay_res["decayed"],
                            decay_res["archived"],
                        )
                except Exception:
                    logger.exception("DreamCycle 純 SQL 記憶衰減失敗 (character_id=%s)", cid)

            # 1. 已有昨日日記 -> 直接跳過（避免重複呼叫 LLM 並符合 UNIQUE 約束）
            if await self._store.has_diary(cid, yesterday_date):
                continue

            # 2. 昨日無新對話 -> 直接跳過（零成本）
            day_messages = await self._store.get_messages_in_time_range(
                cid,
                start_utc=start_utc,
                end_utc=end_utc,
            )
            if not day_messages:
                continue

            # 3. 檢查共用單日背景 LLM 上限
            if not self._budget_guard.try_consume(f"dream_cycle:{cid}:{yesterday_date}"):
                break

            # 4. 呼叫便宜模型生成第一人稱日記、關鍵詞與選填 L4 自我體悟（0 額外 API 呼叫）
            prompt = self._build_diary_prompt(card, yesterday_date, day_messages)
            try:
                with use_usage_context(
                    slot="background",
                    feature="diary",
                    character_id=cid,
                ):
                    raw_reply = await self._provider.generate(
                        [ChatMessage.text("user", prompt)],
                        system_instruction=DIARY_SYSTEM_PROMPT,
                        options=LLMGenerateOptions(temperature=0.5, thinking_budget=0),
                    )
                parsed = parse_json_object(raw_reply)
                diary_content, keywords, self_note = _parse_diary_payload(
                    parsed, max_chars=self._max_diary_chars
                )
            except Exception:
                logger.exception(
                    "DreamCycle 生成日記失敗 (character_id=%s, diary_date=%s)",
                    cid,
                    yesterday_date,
                )
                continue

            # 5. 寫入 diaries（若遇併發重複由 UNIQUE 索引擋下）並順手寫入選填 self_note
            try:
                await self._store.save_diary(
                    cid,
                    diary_date=yesterday_date,
                    content=diary_content,
                    keywords=keywords,
                    now=current_dt,
                )
                if self_note:
                    await self._store.add_or_reinforce_self_note(
                        cid,
                        self_note,
                        now=current_dt,
                    )
                generated.append(cid)
            except sqlite3.IntegrityError:
                logger.info(
                    "DreamCycle 日記已存在（UNIQUE 保護略過）(character_id=%s, diary_date=%s)",
                    cid,
                    yesterday_date,
                )

        return generated

    async def trigger_for_character(
        self,
        character_id: str,
        *,
        now: datetime | None = None,
        fallback_to_today: bool = True,
    ) -> dict[str, Any]:
        """手動為單一角色觸發一次日記生成（供除錯端點使用，不需等到凌晨 03:30）。

        預設先檢查昨日對話；若昨日無對話或已有昨日日記且 `fallback_to_today=True`，
        則嘗試為今日對話生成日記，方便即時實測。同樣受每日額度與 UNIQUE 約束保護。
        """
        card = self._registry.get(character_id)
        current_dt = now if now is not None else self._clock()
        tz = current_dt.tzinfo or UTC
        localized = current_dt if current_dt.tzinfo is not None else current_dt.replace(tzinfo=UTC)

        yesterday_str = (localized.date() - timedelta(days=1)).isoformat()
        today_str = localized.date().isoformat()
        candidate_dates = [yesterday_str, today_str] if fallback_to_today else [yesterday_str]

        chosen_date: str | None = None
        chosen_messages: list[ChatSessionMessage] = []
        skipped_existing: list[str] = []

        for date_str in candidate_dates:
            if await self._store.has_diary(card.character_id, date_str):
                skipped_existing.append(date_str)
                continue
            start_utc, end_utc = _date_utc_window(date_str, tz)
            msgs = await self._store.get_messages_in_time_range(
                card.character_id,
                start_utc=start_utc,
                end_utc=end_utc,
            )
            if msgs:
                chosen_date = date_str
                chosen_messages = msgs
                break

        if chosen_date is None:
            reason = (
                f"該日期已存在日記（{', '.join(skipped_existing)}），略過重複生成"
                if skipped_existing
                else "昨日與今日皆無新對話紀錄，無需生成日記"
            )
            return {
                "character_id": card.character_id,
                "generated": False,
                "diary_date": None,
                "reason": reason,
            }

        if not self._budget_guard.try_consume(f"dream_cycle_manual:{card.character_id}:{chosen_date}"):
            return {
                "character_id": card.character_id,
                "generated": False,
                "diary_date": chosen_date,
                "reason": "已達今日背景 LLM 呼叫上限，已跳過生成",
            }

        prompt = self._build_diary_prompt(card, chosen_date, chosen_messages)
        try:
            with use_usage_context(
                slot="background",
                feature="diary",
                character_id=card.character_id,
            ):
                raw_reply = await self._provider.generate(
                    [ChatMessage.text("user", prompt)],
                    system_instruction=DIARY_SYSTEM_PROMPT,
                    options=LLMGenerateOptions(temperature=0.5, thinking_budget=0),
                )
            parsed = parse_json_object(raw_reply)
            diary_content, keywords, self_note = _parse_diary_payload(
                parsed, max_chars=self._max_diary_chars
            )
        except Exception as exc:
            logger.exception(
                "手動觸發 DreamCycle 日記生成失敗 (character_id=%s, diary_date=%s)",
                card.character_id,
                chosen_date,
            )
            return {
                "character_id": card.character_id,
                "generated": False,
                "diary_date": chosen_date,
                "reason": f"日記模型呼叫或解析失敗：{exc}",
            }

        try:
            saved = await self._store.save_diary(
                card.character_id,
                diary_date=chosen_date,
                content=diary_content,
                keywords=keywords,
                now=current_dt,
            )
        except sqlite3.IntegrityError:
            return {
                "character_id": card.character_id,
                "generated": False,
                "diary_date": chosen_date,
                "reason": f"{chosen_date} 日記已存在（UNIQUE 保護）",
            }

        saved_note = (
            await self._store.add_or_reinforce_self_note(
                card.character_id,
                self_note,
                now=current_dt,
            )
            if self_note
            else None
        )

        return {
            "character_id": card.character_id,
            "generated": True,
            "diary_date": saved.diary_date,
            "content": saved.content,
            "keywords": saved.keywords,
            "self_note": saved_note.content if saved_note is not None else None,
            "reason": f"已成功生成 {saved.diary_date} 角色日記",
        }

    async def _poll_loop(self) -> None:
        """背景輕量定時檢查迴圈（每 check_interval_seconds 檢查一次，支援優雅 cancel）。"""
        try:
            while True:
                try:
                    await self.run_if_due()
                except Exception:
                    logger.exception("DreamCycle 排程檢查發生未預期錯誤")
                await asyncio.sleep(self._check_interval_seconds)
        except asyncio.CancelledError:
            logger.debug("DreamCycle 背景排程已優雅取消停止")
            raise

    def start(self) -> asyncio.Task[None]:
        """啟動背景排程任務（若已在執行中則回傳現有任務）。"""
        if self._loop_task is not None and not self._loop_task.done():
            return self._loop_task
        self._loop_task = asyncio.create_task(
            self._poll_loop(),
            name="nyx-dream-cycle-scheduler",
        )
        return self._loop_task

    async def stop(self) -> None:
        """優雅取消並等待背景排程任務結束，確保資源完全清理。"""
        task = self._loop_task
        self._loop_task = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    @asynccontextmanager
    async def lifespan(self, _app: Any = None) -> AsyncIterator[None]:
        """標準 FastAPI `lifespan` 非同步上下文管理器（啟動排程、關機優雅 cancel）。"""
        self.start()
        try:
            yield
        finally:
            await self.stop()
