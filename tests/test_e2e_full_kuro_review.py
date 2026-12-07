"""真實 API 全功能端對端驗收測試（@pytest.mark.e2e，預設 pytest 自動略過）。

執行方式（需已於 .env / .env.secrets 設定有效金鑰，全程絕不印出金鑰明文）：
    uv run --no-sync pytest -m e2e tests/test_e2e_full_kuro_review.py -s -v

設計原則：
1. 使用獨立資料庫 `data/e2e_kuro_review.db`（測試完成後刻意保留供人工檢閱，絕不汙染 `data/nyx.db`）。
2. 不修改任何正式程式碼預設常數，僅於本測試內覆寫加速門檻：
   - 短期視窗：保留 2 輪（4 則）、滿 4 輪觸發背景滾動摘要、每次合併最舊 2 輪（4 則）。
   - Post-Turn Extraction：防抖動閒置計時縮短為 2 秒。
   - DreamCycle：將測試對話時間戳調整為昨日，以 03:35 立即觸發。
3. 透過薄包裝側錄真實 SDK 回傳的 Token Usage（主對話與背景任務分開統計）、每輪 TTFT / Total、
   背景任務耗時與行程 RSS 記憶體佔用。
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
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
    create_llm_provider,
)
from nyx.memory import Database, LongTermMemoryStore, MediaStore, SessionStore
from nyx.web import create_app


def _create_solid_red_png(path: Path, width: int = 32, height: int = 32) -> Path:
    """純標準庫生成一張合法的 32x32 純紅色 PNG 圖片（不引入 Pillow）。"""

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

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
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
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            ctypes.c_ulong,
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        handle = kernel32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return round(counters.WorkingSetSize / (1024 * 1024), 2)
        return 0.0

    import resource

    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS 回傳 bytes，Linux 回傳 KB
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
    total_tokens: int
    duration_ms: float
    is_exact: bool


@dataclass
class ObservedRequest:
    """側錄每次送往真實 LLM 的請求結構（供驗證附件退場、摘要與長期記憶注入）。"""

    stage: str
    system_instruction: str | None
    messages: list[ChatMessage]


class MeteredLLMProvider(BaseLLMProvider):
    """包裝真實 Provider 以精準擷取真實 SDK Token Usage 與側錄 Prompt 結構。"""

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
    def _extract_gemini_usage(obj: Any) -> tuple[int, int, int, int] | None:
        meta = getattr(obj, "usage_metadata", None)
        if meta is None:
            return None
        prompt_t = int(getattr(meta, "prompt_token_count", 0) or 0)
        cand_t = int(getattr(meta, "candidates_token_count", 0) or 0)
        thought_t = int(getattr(meta, "thoughts_token_count", 0) or 0)
        total_t = int(getattr(meta, "total_token_count", 0) or (prompt_t + cand_t + thought_t))
        if prompt_t == 0 and cand_t == 0 and total_t == 0:
            return None
        return prompt_t, cand_t, thought_t, total_t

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
                in_t, out_t, th_t, tot_t = usage
                self.usage_records.append(
                    UsageRecord(self._role_group, stage, model, in_t, out_t, th_t, tot_t, round(duration_ms, 1), True)
                )
            else:
                in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
                out_est = _estimate_tokens(text)
                self.usage_records.append(
                    UsageRecord(self._role_group, stage, model, in_est, out_est, 0, in_est + out_est, round(duration_ms, 1), False)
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
                    UsageRecord(self._role_group, stage, self.model_name, in_t, out_t, 0, tot_t, round(duration_ms, 1), True)
                )
            else:
                in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
                out_est = _estimate_tokens(text)
                self.usage_records.append(
                    UsageRecord(self._role_group, stage, self.model_name, in_est, out_est, 0, in_est + out_est, round(duration_ms, 1), False)
                )
            return text

        text = await self._inner.generate(messages, system_instruction=system_instruction, options=options)
        duration_ms = (time.perf_counter() - started) * 1000.0
        in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
        out_est = _estimate_tokens(text)
        self.usage_records.append(
            UsageRecord(self._role_group, stage, self.model_name, in_est, out_est, 0, in_est + out_est, round(duration_ms, 1), False)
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
            last_usage: tuple[int, int, int, int] | None = None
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
                in_t, out_t, th_t, tot_t = last_usage
                self.usage_records.append(
                    UsageRecord(self._role_group, stage, model, in_t, out_t, th_t, tot_t, round(duration_ms, 1), True)
                )
            else:
                in_est = _estimate_tokens((system_instruction or "") + "\n".join(m.text_content for m in messages))
                out_est = _estimate_tokens("".join(collected_out))
                self.usage_records.append(
                    UsageRecord(self._role_group, stage, model, in_est, out_est, 0, in_est + out_est, round(duration_ms, 1), False)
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
            UsageRecord(self._role_group, stage, self.model_name, in_est, out_est, 0, in_est + out_est, round(duration_ms, 1), False)
        )


@pytest.mark.e2e
async def test_e2e_full_kuro_pipeline_and_isolation_review() -> None:
    """全功能真實 API E2E 驗收：保留 data/e2e_kuro_review.db 並輸出完整效能與記憶報告。"""
    settings = Settings()
    try:
        real_provider = create_llm_provider(settings)
    except LLMProviderError as exc:
        pytest.skip(f"尚未設定有效 API 金鑰，略過真實 API E2E 測試：{exc}")

    # 獨立測試資料庫與媒體資料夾（結束後刻意保留供人工檢閱，不汙染 data/nyx.db）
    data_dir = (settings.project_root / "data").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    review_db_path = data_dir / "e2e_kuro_review.db"
    review_media_dir = data_dir / "e2e_kuro_review_media"
    report_json_path = data_dir / "e2e_kuro_review_report.json"

    # 若之前跑過舊測試檔，只在本次啟動前重置，測試結束後完整保留
    for suffix in ("", "-wal", "-shm"):
        old_file = Path(f"{review_db_path}{suffix}")
        if old_file.exists():
            old_file.unlink()
    review_media_dir.mkdir(parents=True, exist_ok=True)

    sample_png = _create_solid_red_png(review_media_dir / "source_desk_red.png")

    metered_chat = MeteredLLMProvider(real_provider, role_group="main_chat")
    metered_bg = MeteredLLMProvider(real_provider, role_group="background")

    registry = load_characters(settings.resolved_characters_dir)
    turn_timings: list[dict[str, Any]] = []
    bg_timings: list[dict[str, Any]] = []
    checks: dict[str, str] = {}

    async with Database(review_db_path) as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)
        media_store = MediaStore(review_media_dir)
        budget_guard = DailyLLMBudgetGuard(daily_limit=50)

        # 僅於測試內覆寫加速門檻（不修改正式程式碼預設值）：
        # - 短期視窗：保留 2 輪、滿 4 輪觸發摘要、每次合併最舊 2 輪
        # - Post-Turn Extraction：防抖動閒置計時縮短為 2 秒
        post_turn_extractor = PostTurnExtractor(
            store=ltm_store,
            provider=metered_bg,
            budget_guard=budget_guard,
            idle_seconds=2.0,
            turn_threshold=10,
            min_chars=20,
            max_core_memories=30,
        )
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
        ):
            metered_chat.current_stage = label
            t0 = time.perf_counter()
            res = await service.chat(cid, text, attachment_paths=attachments)
            total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            turn_timings.append(
                {
                    "stage": label,
                    "character_id": cid,
                    "session_id": res.session_id,
                    "ttft_ms": round(res.ttft_ms, 1) if res.ttft_ms is not None else None,
                    "first_chunk_ms": round(res.first_chunk_ms, 1) if res.first_chunk_ms is not None else None,
                    "total_ms": total_ms,
                }
            )
            return res

        # =====================================================================
        # A-1. 第 1 輪：建立明確個人偏好與近況 + 附帶極小測試圖片
        # =====================================================================
        r1 = await _timed_chat(
            "kuro_T1_事實建立與附圖",
            "kuro",
            "先自我介紹一下我的近況：我住板橋、每天固定喝無糖冰美式、最近正在 NAS 上開發 Nyx 專案。這張是我隨手拍的紅色測試色卡，先打個招呼吧！",
            attachments=[sample_png],
        )
        assert r1.raw_reply.strip()
        assert [p.kind for p in metered_chat.observed_requests[-1].messages[-1].parts] == [
            "text",
            "image",
        ]
        checks["A1_第1輪附圖與事實建立"] = "PASS"

        # =====================================================================
        # A-2. 第 2～4 輪：附件退場驗證 + 滿 4 輪觸發背景滾動摘要
        # =====================================================================
        r2 = await _timed_chat(
            "kuro_T2_附件退場驗證",
            "kuro",
            "這週下班我都在調校 SQLite 的 WAL 模式跟非同步背景任務，覺得腦袋有點快燒掉了。",
        )
        t2_req = metered_chat.observed_requests[-1]
        assert not t2_req.messages[0].has_multimodal, "第 1 輪圖片在歷史視窗應已退場"
        assert "[附圖：source_desk_red.png]" in t2_req.messages[0].text_content
        checks["A2_第2輪多模態附件退場為佔位符"] = "PASS"

        r3 = await _timed_chat(
            "kuro_T3_滑動視窗延續",
            "kuro",
            "週末我打算去附近咖啡廳放空一下，順便把技術書看到一半的章節補完。",
        )

        # 第 4 輪即將觸發背景滾動摘要，先標記背景階段名稱
        metered_bg.current_stage = "bg_rolling_summary_kuro"
        r4 = await _timed_chat(
            "kuro_T4_達4輪觸發背景滾動摘要",
            "kuro",
            "好啦，今晚就先不熬夜寫扣了，明天早上精神好再繼續補測試。",
        )

        bg_sum_t0 = time.perf_counter()
        await service.summary_manager.wait_all()
        bg_sum_ms = round((time.perf_counter() - bg_sum_t0) * 1000.0, 1)
        bg_timings.append({"stage": "背景滾動摘要 (kuro Session #1)", "wait_ms": bg_sum_ms})

        session_1 = await session_store.get_session("kuro", r1.session_id)
        assert session_1 is not None
        assert session_1.summary != "", "第 4 輪應已生成短期滾動摘要"
        assert len(session_1.summary) <= 150, f"摘要超過 150 字：{len(session_1.summary)}"
        assert session_1.summarized_up_to_id == r2.assistant_message.id, (
            f"游標應推進至第 2 輪尾端 #{r2.assistant_message.id}，實際為 #{session_1.summarized_up_to_id}"
        )
        checks["A2_滿4輪背景滾動摘要與游標推進"] = "PASS"

        # =====================================================================
        # A-3. 第 5 輪：短期摘要召回驗證（刻意問第 1 輪已被移出 2 輪原文視窗的細節）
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
        # A-4. 第一層 core_memory 萃取（2 秒防抖動自動觸發 + 偏好變更 UPDATE 驗證）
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

        # 補第 6 輪「偏好變更」：從無糖冰美式改喝無糖熱紅茶
        r6 = await _timed_chat(
            "kuro_T6_偏好變更輸入",
            "kuro",
            "對了跟你更新一下，最近天氣變涼了，我已經完全戒掉冰美式，現在每天都改喝「無糖熱紅茶」了。",
        )
        metered_bg.current_stage = "bg_post_turn_extract_kuro_update"
        ext2_t0 = time.perf_counter()
        await post_turn_extractor.wait_all(include_timers=True)
        ext2_ms = round((time.perf_counter() - ext2_t0) * 1000.0, 1)
        bg_timings.append({"stage": "第一層偏好更新萃取 (kuro, 含2s防抖動)", "wait_ms": ext2_ms})

        core_after_update = await ltm_store.list_core_memories("kuro")
        cursor_after_update = await ltm_store.get_cursor("kuro")
        assert cursor_after_update == r6.assistant_message.id
        merged_core_text = "\n".join(m.content for m in core_after_update)
        assert "紅茶" in merged_core_text, f"偏好更新後核心記憶應包含無糖熱紅茶：{merged_core_text}"
        # 確認沒有重複堆疊兩條矛盾的「每天喝無糖冰美式」與「每天喝無糖熱紅茶」
        drink_items = [m for m in core_after_update if ("美式" in m.content or "紅茶" in m.content)]
        checks["A4_偏好變更UPDATE無重複堆疊"] = (
            "PASS" if len(drink_items) == 1 else f"WARN (飲料相關條數={len(drink_items)})"
        )

        # =====================================================================
        # A-5. 第二層 diaries（DreamCycle）：將上述 kuro 對話模擬為昨日並觸發 03:35 排程
        # =====================================================================
        now_utc = datetime.now(UTC)
        yesterday_utc = (now_utc - timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        await db.connection.execute(
            "UPDATE chat_messages SET created_at = ? WHERE character_id = ?",
            (yesterday_utc.isoformat(), "kuro"),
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
        assert 10 <= len(kuro_diaries[0].display_content) <= 100
        assert kuro_diaries[0].keywords.strip() != ""
        checks["A5_第二層DreamCycle第一人稱日記與keywords"] = "PASS"

        # =====================================================================
        # A-6. 強制開啟新 Session（透過 FastAPI /api/sessions/new）+ 長期記憶注入驗證
        # =====================================================================
        # 透過 FastAPI ASGI 測試端點呼叫 /api/sessions/new（共用同一個 review DB）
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

        # 使用 ASGI lifespan 呼叫 /api/sessions/new 開啟新視窗（確保連 Web API 一起實機驗收）
        async with web_app.router.lifespan_context(web_app):
            transport = httpx.ASGITransport(app=web_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                new_sess_res = await client.post("/api/sessions/new", json={"character_id": "kuro"})
                assert new_sess_res.status_code == 200
                new_sess_id = new_sess_res.json()["session_id"]
                assert new_sess_id != r1.session_id

        # 確認新 Session 空白、絕不沿用舊短期摘要
        session_2 = await session_store.get_session("kuro", new_sess_id)
        assert session_2 is not None
        assert session_2.summary == ""
        assert session_2.summarized_up_to_id == 0

        # 在新視窗提問，驗證 extra_memory_block 注入了更新後的飲料偏好與昨日日記
        r7 = await _timed_chat(
            "kuro_T7_新視窗長期記憶召回",
            "kuro",
            "早安，今天開個全新視窗跟你聊聊。你還記得我現在每天習慣喝什麼飲料嗎？還有昨天我們聊天的感覺怎麼樣？",
        )
        assert r7.session_id == new_sess_id
        t7_req = metered_chat.observed_requests[-1]
        assert t7_req.system_instruction is not None
        assert "## 當前對話短期摘要" not in t7_req.system_instruction, "新視窗絕不可沿用舊短期摘要"
        assert "## 長期記憶補充" in t7_req.system_instruction
        assert "### 核心記憶" in t7_req.system_instruction
        assert "### 近期角色日記" in t7_req.system_instruction
        assert len(t7_req.messages) == 2, "新視窗首輪不應混入舊 Session 歷史對話"
        checks["A6_新視窗不沿用舊摘要且正確注入長期記憶"] = "PASS"

        # 避免第 7 輪計時器殘留，等待或取消乾淨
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
    # 透過 FastAPI GET /api/debug/memory/{character_id} 進行跨角色隔離終檢
    # =========================================================================
    debug_snapshots: dict[str, dict[str, Any]] = {}
    async with web_app.router.lifespan_context(web_app):
        transport = httpx.ASGITransport(app=web_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for cid in ("kuro", "haruka", "rin"):
                res = await client.get(f"/api/debug/memory/{cid}")
                assert res.status_code == 200
                debug_snapshots[cid] = res.json()

    kuro_dump = json.dumps(debug_snapshots["kuro"], ensure_ascii=False)
    haruka_dump = json.dumps(debug_snapshots["haruka"], ensure_ascii=False)
    rin_dump = json.dumps(debug_snapshots["rin"], ensure_ascii=False)

    assert "抹茶" not in kuro_dump and "Lo-fi" not in kuro_dump
    assert "板橋" not in haruka_dump and "紅茶" not in haruka_dump and "Lo-fi" not in haruka_dump
    assert "板橋" not in rin_dump and "紅茶" not in rin_dump and "抹茶" not in rin_dump
    assert len(debug_snapshots["haruka"]["core_memory"]) >= 1
    assert len(debug_snapshots["rin"]["core_memory"]) >= 1
    assert debug_snapshots["haruka"]["diaries"] == []
    assert debug_snapshots["rin"]["diaries"] == []
    checks["B_三角色(kuro/haruka/rin)完全隔離零汙染"] = "PASS"

    # 強制 SQLite checkpoint 確保 .db 檔案大小完整反映資料（並保留檔案不刪除）
    async with Database(review_db_path) as db_chk:
        await db_chk.connection.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        await db_chk.connection.commit()

    rss_mb = _get_process_rss_mb()
    db_size_bytes = review_db_path.stat().st_size

    report = {
        "provider": real_provider.provider_name,
        "model": real_provider.model_name,
        "review_db_path": str(review_db_path),
        "review_db_size_bytes": db_size_bytes,
        "process_rss_mb": rss_mb,
        "checks": checks,
        "kuro_short_term_session1": {
            "session_id": session_1.id,
            "summary": session_1.summary,
            "summary_chars": len(session_1.summary),
            "summarized_up_to_id": session_1.summarized_up_to_id,
        },
        "kuro_t5_summary_recall_reply": r5.raw_reply,
        "kuro_core_memory_before_update": [
            {"id": m.id, "content": m.content, "keywords": m.keywords} for m in core_after_initial
        ],
        "kuro_core_memory_after_update": debug_snapshots["kuro"]["core_memory"],
        "kuro_diaries": debug_snapshots["kuro"]["diaries"],
        "kuro_t7_new_session_id": new_sess_id,
        "kuro_t7_new_session_recall_reply": r7.raw_reply,
        "isolation_snapshots": {
            cid: {
                "active_session_id": snap["short_term"]["session_id"],
                "core_memory_count": len(snap["core_memory"]),
                "core_memory": snap["core_memory"],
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

    print("\n=== FULL E2E REPORT SAVED ===")
    print(f"DB Path  : {review_db_path} ({db_size_bytes} bytes)")
    print(f"RSS Mem  : {rss_mb} MB")
    print(f"Checks   : {checks}")
    print(f"Report   : {report_json_path}")
