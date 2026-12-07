"""V2 真實 API 全功能準生產驗收測試（@pytest.mark.e2e，預設 pytest 自動略過）。

執行方式（需已於 .env / .env.secrets 設定有效金鑰，全程絕不印出金鑰明文）：
    uv run --no-sync pytest -m e2e tests/test_e2e_full_kuro_v2.py -s -v

設計原則：
1. 使用獨立資料庫 `data/e2e_kuro_review_v2.db`（測試完成後刻意完整保留供人工檢閱，絕不汙染 `data/nyx.db`）。
2. 嚴禁修改任何正式程式碼預設常數，僅於本測試內透過建構參數／monkeypatch 覆寫加速門檻：
   - 短期視窗：KEEP_RECENT_TURNS = 2、滿 4 輪觸發摘要、SUMMARIZE_BATCH_TURNS = 2。
   - Post-Turn Extraction：防抖動閒置計時縮短為 2 秒。
   - 時間戳模擬：30 天前跨月舊史、昨日對話觸發 03:35 DreamCycle、新視窗隔離驗證。
3. 主對話與背景模型分別由 `create_llm_provider` / `create_background_llm_provider` 建立，
   透過 `MeteredLLMProvider` 側錄 100% 真實 SDK `usage_metadata`、延遲、FTS5 耗時與行程 RSS。
"""

from __future__ import annotations

import ctypes
import json
import struct
import sys
import time
import zlib
from collections.abc import AsyncIterator, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import (
    ChatService,
    DailyLLMBudgetGuard,
    DreamCycleScheduler,
    PostTurnExtractor,
)
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    GeminiProvider,
    LLMGenerateOptions,
    LLMProviderError,
    OpenAICompatibleProvider,
    create_background_llm_provider,
    create_llm_provider,
)
from nyx.memory import Database, LongTermMemoryStore, MediaStore, SessionStore
from nyx.web import create_app


def _create_solid_red_png(path: Path, width: int = 32, height: int = 32) -> Path:
    """純標準庫生成一張合法的 32x32 純紅色 PNG 圖片（零外部影像套件）。"""

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        body = chunk_type + data
        crc = zlib.crc32(body) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_rows = b"".join(b"\x00" + (b"\xff\x00\x00" * width) for _ in range(height))
    idat = zlib.compress(raw_rows)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )
    return path


def _get_process_rss_mb() -> float:
    """取得目前 Python 行程的實體記憶體佔用（RSS / WorkingSet，單位 MB，零外部套件）。"""
    if sys.platform == "win32":
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        handle = kernel32.GetCurrentProcess()

        for dll_name, fn_name in (
            ("kernel32", "K32GetProcessMemoryInfo"),
            ("psapi", "GetProcessMemoryInfo"),
        ):
            try:
                dll = ctypes.WinDLL(dll_name, use_last_error=True)
                fn = getattr(dll, fn_name)
                fn.argtypes = [
                    wintypes.HANDLE,
                    ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
                    wintypes.DWORD,
                ]
                fn.restype = wintypes.BOOL
                if fn(handle, ctypes.byref(counters), counters.cb):
                    return round(counters.WorkingSetSize / (1024 * 1024), 2)
            except (AttributeError, OSError):
                continue
        return 0.0

    import resource

    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = (1024 * 1024) if sys.platform == "darwin" else 1024
    return round(usage / divisor, 2)


def _estimate_tokens(text: str) -> int:
    """僅當供應商未回傳 usage 時使用的保守估算值。"""
    return max(1, int(len(text) / 1.8))


@dataclass
class UsageRecord:
    """記錄單次真實 LLM API 呼叫的 Token 消耗與耗時。"""

    role_group: str  # "main_chat" 或 "background"
    stage: str
    model: str
    input_tokens: int
    output_tokens: int
    thoughts_tokens: int
    cached_tokens: int
    total_tokens: int
    duration_ms: float
    is_exact: bool


@dataclass
class ObservedRequest:
    """側錄每次送往真實 LLM 的請求結構（驗證附件退場、摘要、Prompt Cache 與動態召回）。"""

    stage: str
    system_instruction: str | None
    messages: list[ChatMessage]


class MeteredLLMProvider(BaseLLMProvider):
    """包裝真實 Provider 以精準擷取 100% 真實 SDK `usage_metadata` 與 Prompt 結構。"""

    def __init__(self, inner: BaseLLMProvider, *, role_group: str) -> None:
        self._inner = inner
        self._role_group = role_group
        self.current_stage: str = role_group
        self.usage_records: list[UsageRecord] = []
        self.observed_requests: list[ObservedRequest] = []

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    @property
    def model_name(self) -> str:
        return self._inner.model_name

    @staticmethod
    def _extract_gemini_usage(obj: Any) -> tuple[int, int, int, int, int] | None:
        meta = getattr(obj, "usage_metadata", None)
        if meta is None:
            return None
        prompt_t = int(getattr(meta, "prompt_token_count", 0) or 0)
        cand_t = int(getattr(meta, "candidates_token_count", 0) or 0)
        thought_t = int(getattr(meta, "thoughts_token_count", 0) or 0)
        cached_t = int(getattr(meta, "cached_content_token_count", 0) or 0)
        total_t = int(getattr(meta, "total_token_count", 0) or (prompt_t + cand_t + thought_t))
        if prompt_t == 0 and cand_t == 0 and total_t == 0:
            return None
        return prompt_t, cand_t, thought_t, cached_t, total_t

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        stage = self.current_stage
        self.observed_requests.append(ObservedRequest(stage, system_instruction, list(messages)))
        started = time.perf_counter()

        if isinstance(self._inner, GeminiProvider):
            model, contents, config = self._inner.build_request_params(
                messages, system_instruction=system_instruction, options=options
            )
            response = await self._inner._client.aio.models.generate_content(
                model=model, contents=contents, config=config
            )
            text = str(getattr(response, "text", None) or "")
            duration_ms = (time.perf_counter() - started) * 1000.0
            usage = self._extract_gemini_usage(response)
            if usage is not None:
                in_t, out_t, th_t, cache_t, tot_t = usage
                self.usage_records.append(
                    UsageRecord(
                        self._role_group,
                        stage,
                        model,
                        in_t,
                        out_t,
                        th_t,
                        cache_t,
                        tot_t,
                        round(duration_ms, 1),
                        True,
                    )
                )
            else:
                in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
                out_est = _estimate_tokens(text)
                self.usage_records.append(
                    UsageRecord(
                        self._role_group,
                        stage,
                        model,
                        in_est,
                        out_est,
                        0,
                        0,
                        in_est + out_est,
                        round(duration_ms, 1),
                        False,
                    )
                )
            return text

        if isinstance(self._inner, OpenAICompatibleProvider):
            kwargs = self._inner._build_create_kwargs(
                messages, system_instruction=system_instruction, options=options, stream=False
            )
            response = await self._inner._client.chat.completions.create(**kwargs)
            choices = getattr(response, "choices", None) or []
            text = str(getattr(getattr(choices[0], "message", None), "content", None) or "") if choices else ""
            duration_ms = (time.perf_counter() - started) * 1000.0
            usage = getattr(response, "usage", None)
            if usage is not None:
                in_t = int(getattr(usage, "prompt_tokens", 0) or 0)
                out_t = int(getattr(usage, "completion_tokens", 0) or 0)
                tot_t = int(getattr(usage, "total_tokens", 0) or (in_t + out_t))
                self.usage_records.append(
                    UsageRecord(
                        self._role_group,
                        stage,
                        self.model_name,
                        in_t,
                        out_t,
                        0,
                        0,
                        tot_t,
                        round(duration_ms, 1),
                        True,
                    )
                )
            else:
                in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
                out_est = _estimate_tokens(text)
                self.usage_records.append(
                    UsageRecord(
                        self._role_group,
                        stage,
                        self.model_name,
                        in_est,
                        out_est,
                        0,
                        0,
                        in_est + out_est,
                        round(duration_ms, 1),
                        False,
                    )
                )
            return text

        text = await self._inner.generate(messages, system_instruction=system_instruction, options=options)
        duration_ms = (time.perf_counter() - started) * 1000.0
        in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
        out_est = _estimate_tokens(text)
        self.usage_records.append(
            UsageRecord(
                self._role_group,
                stage,
                self.model_name,
                in_est,
                out_est,
                0,
                0,
                in_est + out_est,
                round(duration_ms, 1),
                False,
            )
        )
        return text

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        stage = self.current_stage
        self.observed_requests.append(ObservedRequest(stage, system_instruction, list(messages)))
        started = time.perf_counter()
        collected_out: list[str] = []

        if isinstance(self._inner, GeminiProvider):
            model, contents, config = self._inner.build_request_params(
                messages, system_instruction=system_instruction, options=options
            )
            response_stream = await self._inner._client.aio.models.generate_content_stream(
                model=model, contents=contents, config=config
            )
            last_usage: tuple[int, int, int, int, int] | None = None
            async for chunk in response_stream:
                u = self._extract_gemini_usage(chunk)
                if u is not None:
                    last_usage = u
                delta = getattr(chunk, "text", None)
                if delta:
                    collected_out.append(str(delta))
                    yield str(delta)

            duration_ms = (time.perf_counter() - started) * 1000.0
            if last_usage is not None:
                in_t, out_t, th_t, cache_t, tot_t = last_usage
                self.usage_records.append(
                    UsageRecord(
                        self._role_group,
                        stage,
                        model,
                        in_t,
                        out_t,
                        th_t,
                        cache_t,
                        tot_t,
                        round(duration_ms, 1),
                        True,
                    )
                )
            else:
                in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
                out_est = _estimate_tokens("".join(collected_out))
                self.usage_records.append(
                    UsageRecord(
                        self._role_group,
                        stage,
                        model,
                        in_est,
                        out_est,
                        0,
                        0,
                        in_est + out_est,
                        round(duration_ms, 1),
                        False,
                    )
                )
            return

        async for delta in self._inner.stream(
            messages, system_instruction=system_instruction, options=options
        ):
            collected_out.append(delta)
            yield delta
        duration_ms = (time.perf_counter() - started) * 1000.0
        in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
        out_est = _estimate_tokens("".join(collected_out))
        self.usage_records.append(
            UsageRecord(
                self._role_group,
                stage,
                self.model_name,
                in_est,
                out_est,
                0,
                0,
                in_est + out_est,
                round(duration_ms, 1),
                False,
            )
        )


@pytest.mark.e2e
async def test_e2e_full_kuro_v2_preproduction_review(monkeypatch: pytest.MonkeyPatch) -> None:
    """V2 準生產全功能真實 API E2E 驗收：保留 data/e2e_kuro_review_v2.db 並輸出對比報告。"""
    settings = Settings()
    try:
        real_main_provider = create_llm_provider(settings)
        real_bg_provider = create_background_llm_provider(settings)
    except LLMProviderError as exc:
        pytest.skip(f"尚未設定有效 API 金鑰，略過真實 API E2E 測試：{exc}")

    # 獨立 V2 測試資料庫與媒體資料夾（結束後絕對保留，供人工檢閱）
    data_dir = (settings.project_root / "data").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    review_db_path = data_dir / "e2e_kuro_review_v2.db"
    review_media_dir = data_dir / "e2e_kuro_review_v2_media"
    report_json_path = data_dir / "e2e_kuro_review_v2_report.json"

    # 僅在測試啟動前重置 V2 舊檔；測試結束後完整保留
    for suffix in ("", "-wal", "-shm"):
        old_file = Path(f"{review_db_path}{suffix}")
        if old_file.exists():
            old_file.unlink()
    review_media_dir.mkdir(parents=True, exist_ok=True)

    sample_png = _create_solid_red_png(review_media_dir / "source_desk_red.png")

    metered_chat = MeteredLLMProvider(real_main_provider, role_group="main_chat")
    metered_bg = MeteredLLMProvider(real_bg_provider, role_group="background")

    registry = load_characters(settings.resolved_characters_dir)
    turn_timings: list[dict[str, Any]] = []
    bg_timings: list[dict[str, Any]] = []
    checks: dict[str, str] = {}

    now_utc = datetime.now(UTC)
    t_30d_ago = (now_utc - timedelta(days=30)).replace(hour=14, minute=0, second=0, microsecond=0)

    async with Database(review_db_path) as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)
        media_store = MediaStore(review_media_dir)
        budget_guard = DailyLLMBudgetGuard(daily_limit=50)

        # 僅於測試內覆寫加速門檻（不修改正式程式碼預設值）：
        # - KEEP_RECENT_TURNS = 2、滿 4 輪觸發摘要、SUMMARIZE_BATCH_TURNS = 2
        # - 防抖動閒置計時縮短為 2 秒
        post_turn_extractor = PostTurnExtractor(
            store=ltm_store,
            provider=metered_bg,
            budget_guard=budget_guard,
            idle_seconds=2.0,
            turn_threshold=10,
            min_chars=20,
            max_core_memories=30,
        )

        # 監控防抖動取消事件（使用 monkeypatch 側錄，不更動正式程式碼）
        debounce_cancel_events: list[tuple[str, bool]] = []
        orig_cancel = post_turn_extractor.cancel_pending_timer

        def _spy_cancel(character_id: str) -> bool:
            cancelled = orig_cancel(character_id)
            debounce_cancel_events.append((character_id, cancelled))
            return cancelled

        monkeypatch.setattr(post_turn_extractor, "cancel_pending_timer", _spy_cancel)

        dream_scheduler = DreamCycleScheduler(
            store=ltm_store,
            registry=registry,
            provider=metered_bg,
            budget_guard=budget_guard,
        )
        service = ChatService(
            registry=registry,
            session_store=session_store,
            media_store=media_store,
            provider=metered_chat,
            summarizer_provider=metered_bg,
            post_turn_extractor=post_turn_extractor,
            enable_long_term_memory=True,
            enable_fts_retrieval=True,
            session_timeout_minutes=60,
            context_window_turns=2,
            summary_trigger_turns=4,
            summary_batch_turns=2,
            summary_max_chars=150,
        )

        async def _timed_chat(
            label: str,
            cid: str,
            text: str,
            *,
            attachments: Sequence[Path] | None = None,
            now: datetime | None = None,
        ):
            metered_chat.current_stage = label
            t0 = time.perf_counter()
            res = await service.chat(cid, text, attachment_paths=attachments, now=now)
            total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            turn_timings.append(
                {
                    "stage": label,
                    "character_id": cid,
                    "session_id": res.session_id,
                    "ttft_ms": round(res.ttft_ms, 1) if res.ttft_ms is not None else None,
                    "first_chunk_ms": round(res.first_chunk_ms, 1) if res.first_chunk_ms is not None else None,
                    "total_ms": total_ms,
                    "recalled_fts_count": res.recalled_fts_count,
                    "retrieval_latency_ms": res.retrieval_latency_ms,
                }
            )
            return res

        # =====================================================================
        # 0. 預埋 30 天前跨月歷史（含 2 字中文關鍵詞「橘貓」「露營」），不進 core_memory
        # =====================================================================
        old_session = await session_store.create_session("kuro", now=t_30d_ago)
        await session_store.append_message(
            "kuro",
            old_session.id,
            "user",
            "上次帶折疊焚火台去新竹五峰露營，半夜營地跑來一隻不怕生的橘貓叫布丁，我還分了小魚乾給牠。",
            now=t_30d_ago,
        )
        old_assistant_msg = await session_store.append_message(
            "kuro",
            old_session.id,
            "assistant",
            "[EMO:SMIRK] 半夜露營還順便收編一隻叫布丁的橘貓，你這運氣也是挺微妙的。",
            now=t_30d_ago,
        )
        # 推進游標越過 30 天前的預埋舊史，模擬早已自然退場的跨月歷史對話（僅靠 FTS5 喚醒）
        await ltm_store.advance_cursor("kuro", old_assistant_msg.id, now=t_30d_ago)

        # =====================================================================
        # A-1. 第 1 輪：逾 60 分鐘自動切分新 Session + 建立個人事實 + 附圖
        # =====================================================================
        r1 = await _timed_chat(
            "kuro_T1_事實建立與附圖",
            "kuro",
            "先自我介紹一下我的近況：我住板橋、每天固定喝無糖冰美式、最近正在 NAS 上開發 Nyx 專案。這張是我隨手拍的紅色測試色卡，先打個招呼吧！",
            attachments=[sample_png],
        )
        assert r1.session_id != old_session.id, "距 30 天前舊視窗已超過 60 分鐘，應自動建立新 Session"
        assert r1.raw_reply.strip()
        assert [p.kind for p in metered_chat.observed_requests[-1].messages[-1].parts] == [
            "text",
            "image",
        ]
        assert post_turn_extractor.pending_timer_count == 1, "T1 結束後應啟動防抖動計時器"
        checks["A1_逾60分自動切新視窗與首輪附圖"] = "PASS"

        # =====================================================================
        # A-2. 第 2～4 輪：附件退場 + 連續對話防抖動取消 + 滿 4 輪背景滾動摘要
        # =====================================================================
        def _kuro_cancelled_count() -> int:
            return sum(1 for cid, flag in debounce_cancel_events if cid == "kuro" and flag)

        r2 = await _timed_chat(
            "kuro_T2_附件退場與防抖動取消",
            "kuro",
            "這週下班我都在調校 SQLite 的 WAL 模式跟非同步背景任務，覺得腦袋有點快燒掉了。",
        )
        t2_req = metered_chat.observed_requests[-1]
        assert not t2_req.messages[0].has_multimodal, "第 1 輪圖片在歷史視窗應已退場"
        assert "[附圖：source_desk_red.png]" in t2_req.messages[0].text_content
        assert _kuro_cancelled_count() == 1, "T2 收到新訊息時必須立即取消 T1 舊防抖動計時器"
        checks["A2_第2輪多模態附件退場為佔位符"] = "PASS"

        r3 = await _timed_chat(
            "kuro_T3_滑動視窗延續",
            "kuro",
            "週末我打算去附近咖啡廳放空一下，順便把技術書看到一半的章節補完。",
        )
        assert _kuro_cancelled_count() == 2, "T3 收到新訊息時必須立即取消 T2 舊防抖動計時器"

        # 進入第 4 輪前確認連續對話過程中沒有任何誤觸發的背景萃取
        bg_calls_before_t4 = len(metered_bg.usage_records)
        assert bg_calls_before_t4 == 0, f"連續對話 T1~T3 途中不應誤觸發背景萃取，實際呼叫={bg_calls_before_t4}"

        metered_bg.current_stage = "bg_rolling_summary_kuro"
        r4 = await _timed_chat(
            "kuro_T4_達4輪觸發背景滾動摘要",
            "kuro",
            "好啦，今晚就先不熬夜寫扣了，明天早上精神好再繼續補測試。",
        )
        assert _kuro_cancelled_count() == 3, "T4 收到新訊息時必須立即取消 T3 舊防抖動計時器"
        checks["A2_連續對話防抖動取消無誤觸發"] = "PASS"

        bg_sum_t0 = time.perf_counter()
        await service.summary_manager.wait_all()
        bg_sum_ms = round((time.perf_counter() - bg_sum_t0) * 1000.0, 1)
        bg_timings.append({"stage": "背景滾動摘要 (kuro Session #2)", "wait_ms": bg_sum_ms})

        session_1 = await session_store.get_session("kuro", r1.session_id)
        assert session_1 is not None
        assert session_1.summary != "", "第 4 輪應已生成短期滾動摘要"
        assert len(session_1.summary) <= 150, f"摘要超過 150 字：{len(session_1.summary)}"
        assert session_1.summarized_up_to_id == r2.assistant_message.id, (
            f"游標應推進至第 2 輪尾端 #{r2.assistant_message.id}，實際為 #{session_1.summarized_up_to_id}"
        )
        checks["A2_滿4輪背景滾動摘要與游標推進"] = "PASS"

        # =====================================================================
        # A-3. 第 5 輪：短期摘要召回驗證（問第 1 輪已被移出 2 輪原文視窗的細節）
        # =====================================================================
        r5 = await _timed_chat(
            "kuro_T5_短期摘要召回驗證",
            "kuro",
            "考考你，我一開始說我住在哪一區、每天固定喝什麼飲料，還有正在 NAS 上開發哪個專案？",
        )
        t5_req = metered_chat.observed_requests[-1]
        assert t5_req.system_instruction is not None
        assert "## 當前對話短期摘要" in t5_req.system_instruction
        assert session_1.summary in t5_req.system_instruction
        t5_history_text = "\n".join(m.text_content for m in t5_req.messages[:4])
        assert "[附圖：source_desk_red.png]" not in t5_history_text
        assert "先自我介紹一下我的近況" not in t5_history_text
        checks["A3_第5輪短期摘要注入與召回"] = "PASS"

        # =====================================================================
        # A-4. 第一層 core_memory 萃取（2 秒防抖動自動觸發 + 偏好變更防腦補與 Supersede 軟失效）
        # =====================================================================
        metered_bg.current_stage = "bg_post_turn_extract_kuro_initial"
        ext1_t0 = time.perf_counter()
        await post_turn_extractor.wait_all(include_timers=True)
        ext1_ms = round((time.perf_counter() - ext1_t0) * 1000.0, 1)
        bg_timings.append({"stage": "第一層初次萃取 (kuro, 含2s防抖動)", "wait_ms": ext1_ms})

        core_after_initial = await ltm_store.list_core_memories("kuro")
        cursor_after_initial = await ltm_store.get_cursor("kuro")
        assert len(core_after_initial) >= 1, "防抖動後應成功萃取出 kuro 核心記憶"
        assert cursor_after_initial == r5.assistant_message.id
        assert any(item.keywords.strip() for item in core_after_initial)
        checks["A4_第一層初次萃取(2s防抖+keywords+游標)"] = "PASS"

        # 第 6 輪偏好變更：刻意使用克制語氣「最近改喝無糖熱紅茶」，驗證不腦補「完全/徹底戒掉」且觸發 Supersede 軟失效
        r6 = await _timed_chat(
            "kuro_T6_偏好變更輸入_防腦補",
            "kuro",
            "對了跟你更新一下，最近天氣變涼了，我這陣子改喝「無糖熱紅茶」比較順口。",
        )
        metered_bg.current_stage = "bg_post_turn_extract_kuro_update"
        ext2_t0 = time.perf_counter()
        await post_turn_extractor.wait_all(include_timers=True)
        ext2_ms = round((time.perf_counter() - ext2_t0) * 1000.0, 1)
        bg_timings.append({"stage": "第一層偏好更新萃取 (kuro, 含2s防抖動)", "wait_ms": ext2_ms})

        core_active_after_update = await ltm_store.list_core_memories("kuro")
        core_all_after_update = await ltm_store.list_all_core_memories("kuro")
        cursor_after_update = await ltm_store.get_cursor("kuro")
        assert cursor_after_update == r6.assistant_message.id

        merged_active_text = "\n".join(m.content for m in core_active_after_update)
        assert "紅茶" in merged_active_text, f"偏好更新後活躍核心記憶應包含無糖熱紅茶：{merged_active_text}"

        # 防腦補檢驗：不得自行腦補絕對詞
        forbidden_hallucinations = ("完全戒掉", "徹底戒掉", "永遠不喝", "從不喝")
        hallucinated = [w for w in forbidden_hallucinations if w in merged_active_text]
        checks["A4_偏好變更無過度腦補絕對詞"] = (
            "PASS" if not hallucinated else f"WARN (出現未經證實絕對詞: {hallucinated})"
        )

        # Supersede 軟失效檢驗：活躍清單中僅有 1 條飲料偏好，舊冰美式轉為 superseded 並鏈結至新 ID
        active_drinks = [m for m in core_active_after_update if ("美式" in m.content or "紅茶" in m.content)]
        superseded_items = [m for m in core_all_after_update if m.status == "superseded"]
        checks["A4_偏好變更Supersede軟失效與時間軸鏈結"] = (
            "PASS"
            if (len(active_drinks) == 1 and len(superseded_items) >= 1 and superseded_items[0].superseded_by is not None)
            else f"WARN (active_drinks={len(active_drinks)}, superseded={len(superseded_items)})"
        )

        # =====================================================================
        # A-5. 第二層 diaries（DreamCycle 精簡人設）與 L4 self_notes（零額外呼叫）
        # =====================================================================
        # 僅將本次 Session #2（r1.session_id）的對話時間戳調整為昨日中午，保留 30 天前舊史不動
        yesterday_utc = (now_utc - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        await db.connection.execute(
            "UPDATE chat_messages SET created_at = ? WHERE character_id = ? AND session_id = ?",
            (yesterday_utc.isoformat(), "kuro", r1.session_id),
        )
        await db.connection.commit()

        metered_bg.current_stage = "bg_dream_cycle_kuro"
        dream_t0 = time.perf_counter()
        trigger_dt = now_utc.replace(hour=3, minute=35, second=0, microsecond=0)
        generated_chars = await dream_scheduler.run_if_due(now=trigger_dt)
        dream_ms = round((time.perf_counter() - dream_t0) * 1000.0, 1)
        bg_timings.append({"stage": "第二層 DreamCycle 昨日日記 (kuro)", "wait_ms": dream_ms})

        assert generated_chars == ["kuro"], f"應僅為昨日有對話的 kuro 生成日記，實際：{generated_chars}"
        kuro_diaries = await ltm_store.get_recent_diaries_chronological("kuro", days=3)
        assert len(kuro_diaries) == 1
        assert 10 <= len(kuro_diaries[0].display_content) <= 110
        assert kuro_diaries[0].keywords.strip() != ""
        kuro_self_notes = await ltm_store.list_self_notes("kuro")
        checks["A5_第二層DreamCycle精簡人設日記與keywords"] = "PASS"

        # =====================================================================
        # A-6. 開啟新 Session（FastAPI /api/sessions/new）
        #      驗證：純寒暄 0 查詢 -> 跨月 2 字中文 FTS5 精準喚醒(不破 Cache) -> 新視窗綜合召回
        # =====================================================================
        review_settings = Settings(
            _env_file=None,
            project_root=settings.project_root,
            characters_dir=settings.resolved_characters_dir,
            db_path=review_db_path,
            media_dir=review_media_dir,
        )
        web_app = create_app(
            settings=review_settings,
            provider=metered_chat,
            summarizer_provider=metered_bg,
            enable_dream_loop=False,
        )

        async with web_app.router.lifespan_context(web_app):
            transport = httpx.ASGITransport(app=web_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                new_sess_res = await client.post("/api/sessions/new", json={"character_id": "kuro"})
                assert new_sess_res.status_code == 200
                new_sess_id = new_sess_res.json()["session_id"]
                assert new_sess_id != r1.session_id

        session_2 = await session_store.get_session("kuro", new_sess_id)
        assert session_2 is not None
        assert session_2.summary == ""
        assert session_2.summarized_up_to_id == 0

        # T7：新視窗第 1 輪「純寒暄」-> Retrieval Gate 必須 0 查詢、0 誤觸，且不含舊短期摘要
        r7 = await _timed_chat(
            "kuro_T7_新視窗純寒暄_0查詢",
            "kuro",
            "早安！",
        )
        assert r7.session_id == new_sess_id
        assert r7.recalled_fts_count == 0, f"純寒暄不應觸發 FTS5，實際召回={r7.recalled_fts_count}"
        t7_req = metered_chat.observed_requests[-1]
        assert t7_req.system_instruction is not None
        assert "## 當前對話短期摘要" not in t7_req.system_instruction, "新視窗絕不可沿用舊短期摘要"
        assert "## 長期記憶補充" in t7_req.system_instruction
        assert "### 核心記憶" in t7_req.system_instruction
        assert "### 近期角色日記" in t7_req.system_instruction
        assert "按需喚醒的跨歷史回憶" not in "\n".join(m.text_content for m in t7_req.messages)
        sys_prompt_cache_baseline = t7_req.system_instruction
        checks["A6_新視窗純寒暄0查詢0誤觸"] = "PASS"

        # T8：明確回顧 30 天前含 2 字中文關鍵詞「橘貓」「露營」的舊事 -> 精準喚醒且不破壞頂部 Prompt Cache
        r8 = await _timed_chat(
            "kuro_T8_跨月2字詞FTS5精準喚醒",
            "kuro",
            "對了，你還記得我上個月去露營遇到那隻橘貓叫什麼名字嗎？",
        )
        assert r8.recalled_fts_count >= 1, "明確回顧 30 天前『露營/橘貓』應由 FTS5 + 2 字軌道精準喚醒"
        t8_req = metered_chat.observed_requests[-1]
        assert t8_req.system_instruction == sys_prompt_cache_baseline, (
            "觸發 FTS5 按需喚醒時，頂部靜態 system_instruction 必須保持 100% 字節一致以保護 Prompt Caching"
        )
        t8_tail_text = "\n".join(m.text_content for m in t8_req.messages[-2:])
        assert "按需喚醒的跨歷史回憶（FTS5）" in t8_tail_text
        assert "布丁" in t8_tail_text
        assert "布丁" in r8.raw_reply, f"kuro 回覆應準確喚醒 30 天前橘貓名字『布丁』：{r8.raw_reply}"
        checks["A6_跨月2字詞FTS5精準喚醒且不破PromptCache"] = "PASS"

        # T9：新視窗綜合召回（結合 core_memory 偏好演變、近 3 天日記與自然語氣）
        r9 = await _timed_chat(
            "kuro_T9_新視窗長期記憶綜合召回",
            "kuro",
            "話說回來，你還記得我最近習慣喝什麼飲料嗎？還有昨天我們聊完你覺得怎麼樣？",
        )
        t9_req = metered_chat.observed_requests[-1]
        assert t9_req.system_instruction == sys_prompt_cache_baseline
        assert "## 當前對話短期摘要" not in (t9_req.system_instruction or "")
        checks["A6_新視窗綜合召回(core_memory+日記+不沿用舊摘要)"] = "PASS"

        # 避免新視窗測試輪次計時器殘留，優雅取消乾淨
        await post_turn_extractor.shutdown()

        # =====================================================================
        # B. 跨角色零汙染驗證（haruka 抹茶甜點、rin 下雨天聽音樂）
        # =====================================================================
        await _timed_chat(
            "haruka_T1_隔離測試抹茶",
            "haruka",
            "晴香早安，我今天下午去民生社區吃了一塊超濃郁的宇治抹茶千層蛋糕，配上熱焙茶覺得整個人都被療癒了！",
        )
        await _timed_chat(
            "rin_T1_隔離測試雨天音樂",
            "rin",
            "凜！今天外面一直下大雨懶得出門，我決定窩在房間裡開著小燈聽 Lo-fi 爵士音樂配洋芋片耍廢一整天！",
        )

        metered_bg.current_stage = "bg_post_turn_extract_haruka_rin"
        iso_ext_t0 = time.perf_counter()
        await post_turn_extractor.wait_all(include_timers=True)
        iso_ext_ms = round((time.perf_counter() - iso_ext_t0) * 1000.0, 1)
        bg_timings.append({"stage": "第一層跨角色萃取 (haruka + rin, 含2s防抖動)", "wait_ms": iso_ext_ms})

        await service.shutdown_background_tasks()

    # =========================================================================
    # 透過 FastAPI /api/debug/memory 與 /api/debug/search 進行三角色終檢與 FTS5 隔離驗證
    # =========================================================================
    debug_snapshots: dict[str, dict[str, Any]] = {}
    fts_isolation_checks: dict[str, Any] = {}
    async with web_app.router.lifespan_context(web_app):
        transport = httpx.ASGITransport(app=web_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for cid in ("kuro", "haruka", "rin"):
                res = await client.get(f"/api/debug/memory/{cid}")
                assert res.status_code == 200
                debug_snapshots[cid] = res.json()

            # 驗證 FTS5 跨角色檢索零汙染
            s_kuro_cat = (await client.get("/api/debug/search/kuro", params={"q": "還記得露營那隻橘貓嗎？"})).json()
            s_kuro_cross_h = (await client.get("/api/debug/search/kuro", params={"q": "還記得宇治抹茶千層蛋糕嗎？"})).json()
            s_kuro_cross_r = (await client.get("/api/debug/search/kuro", params={"q": "還記得下雨天聽 Lo-fi 音樂嗎？"})).json()
            s_haruka_cross_k = (await client.get("/api/debug/search/haruka", params={"q": "還記得露營那隻橘貓布丁嗎？"})).json()
            s_rin_cross_k = (await client.get("/api/debug/search/rin", params={"q": "還記得板橋跟無糖熱紅茶嗎？"})).json()

            assert any("布丁" in h["content"] for h in s_kuro_cat["hits"])
            assert s_kuro_cross_h["hits"] == []
            assert s_kuro_cross_r["hits"] == []
            assert s_haruka_cross_k["hits"] == []
            assert s_rin_cross_k["hits"] == []

            fts_isolation_checks = {
                "kuro_own_cat_hits": len(s_kuro_cat["hits"]),
                "kuro_own_cat_latency_ms": s_kuro_cat["latency_ms"],
                "kuro_cross_haruka_hits": len(s_kuro_cross_h["hits"]),
                "kuro_cross_rin_hits": len(s_kuro_cross_r["hits"]),
                "haruka_cross_kuro_hits": len(s_haruka_cross_k["hits"]),
                "rin_cross_kuro_hits": len(s_rin_cross_k["hits"]),
            }

    kuro_dump = json.dumps(debug_snapshots["kuro"], ensure_ascii=False)
    haruka_dump = json.dumps(debug_snapshots["haruka"], ensure_ascii=False)
    rin_dump = json.dumps(debug_snapshots["rin"], ensure_ascii=False)

    assert "抹茶" not in kuro_dump and "Lo-fi" not in kuro_dump
    assert "板橋" not in haruka_dump and "紅茶" not in haruka_dump and "布丁" not in haruka_dump and "Lo-fi" not in haruka_dump
    assert "板橋" not in rin_dump and "紅茶" not in rin_dump and "布丁" not in rin_dump and "抹茶" not in rin_dump
    assert len(debug_snapshots["haruka"]["core_memory"]) >= 1
    assert len(debug_snapshots["rin"]["core_memory"]) >= 1
    assert debug_snapshots["haruka"]["diaries"] == []
    assert debug_snapshots["rin"]["diaries"] == []
    checks["B_三角色(kuro/haruka/rin)全表與FTS5完全隔離零汙染"] = "PASS"

    # 強制 SQLite checkpoint 確保 .db 檔案完整落盤且絕對不刪除
    async with Database(review_db_path) as db_chk:
        await db_chk.connection.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        await db_chk.connection.commit()

    rss_mb = _get_process_rss_mb()
    db_size_bytes = review_db_path.stat().st_size

    report = {
        "version": "v2",
        "provider": real_main_provider.provider_name,
        "main_model": real_main_provider.model_name,
        "bg_model": real_bg_provider.model_name,
        "review_db_path": str(review_db_path),
        "review_db_size_bytes": db_size_bytes,
        "process_rss_mb": rss_mb,
        "checks": checks,
        "debounce_cancel_events": [
            {"character_id": cid, "cancelled_pending": flag} for cid, flag in debounce_cancel_events
        ],
        "fts_isolation_checks": fts_isolation_checks,
        "kuro_short_term_session": {
            "session_id": session_1.id,
            "summary": session_1.summary,
            "summary_chars": len(session_1.summary),
            "summarized_up_to_id": session_1.summarized_up_to_id,
        },
        "kuro_t5_summary_recall_reply": r5.raw_reply,
        "kuro_core_memory_before_update": [
            {
                "id": m.id,
                "content": m.content,
                "keywords": m.keywords,
                "status": m.status,
                "weight": m.weight,
            }
            for m in core_after_initial
        ],
        "kuro_core_memory_active_after_update": debug_snapshots["kuro"]["core_memory"],
        "kuro_core_memory_history_after_update": debug_snapshots["kuro"]["core_memory_history"],
        "kuro_core_memory_counts": debug_snapshots["kuro"]["core_memory_counts"],
        "kuro_diaries": debug_snapshots["kuro"]["diaries"],
        "kuro_self_notes": debug_snapshots["kuro"]["self_notes"],
        "kuro_t7_smalltalk_reply": r7.raw_reply,
        "kuro_t8_cross_month_fts_reply": r8.raw_reply,
        "kuro_t9_new_session_recall_reply": r9.raw_reply,
        "isolation_snapshots": {
            cid: {
                "active_session_id": snap["short_term"]["session_id"],
                "core_memory_counts": snap["core_memory_counts"],
                "core_memory": snap["core_memory"],
                "core_memory_history": snap["core_memory_history"],
                "self_notes": snap["self_notes"],
                "diaries_count": len(snap["diaries"]),
                "last_extracted_msg_id": snap["system_guard"]["last_extracted_msg_id"],
            }
            for cid, snap in debug_snapshots.items()
        },
        "turn_timings": turn_timings,
        "bg_timings": bg_timings,
        "main_chat_usage": [asdict(u) for u in metered_chat.usage_records],
        "background_usage": [asdict(u) for u in metered_bg.usage_records],
    }
    report_json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== V2 FULL E2E REPORT SAVED ===")
    print(f"DB Path    : {review_db_path} ({db_size_bytes} bytes)")
    print(f"Main Model : {real_main_provider.model_name} | BG Model: {real_bg_provider.model_name}")
    print(f"RSS Mem    : {rss_mb} MB")
    print(f"Checks     : {checks}")
    print(f"Report     : {report_json_path}")
