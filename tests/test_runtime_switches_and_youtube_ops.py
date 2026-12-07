"""階段 2 & 3 離線驗收測試：外部迷因熱度榜／長期掛機模式 4 種開關矩陣、時間平移補償與 YouTube 翻譯槽位計量。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import (
    ChatService,
    DailyLLMBudgetGuard,
    DreamCycleScheduler,
    RawTrendItem,
    TrendRadarScheduler,
    TrendRadarService,
)
from nyx.core.youtube_pipeline import SubtitleCue, YouTubePipelineService
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    LLMGenerateOptions,
    LLMOpsDatabase,
    LLMProfile,
    LLMRouter,
    RuntimeSettingsStore,
    StreamEvent,
    UsageInfo,
)
from nyx.memory import (
    Database,
    ExternalKnowledgeStore,
    LongTermMemoryStore,
    MediaStore,
    SessionStore,
)
from nyx.tools.youtube_tools import create_youtube_tools
from nyx.web.app import create_app


class _CountingMockProvider(BaseLLMProvider):
    """記錄呼叫次數與回覆內容的離線 Mock Provider。"""

    def __init__(self, reply_text: str = '{"diary":"今天很好","keywords":["日常"]}') -> None:
        self.reply_text = reply_text
        self.calls = 0
        self.seen_prompts: list[str] = []

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return "mock-model"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        text, _ = await self.generate_with_usage(
            messages,
            system_instruction=system_instruction,
            options=options,
        )
        return text

    async def generate_with_usage(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> tuple[str, UsageInfo | None]:
        self.calls += 1
        self.seen_prompts.append("\n".join(m.text_content for m in messages))
        return self.reply_text, UsageInfo(150, 30, 50, 0)

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.calls += 1
        self.seen_prompts.append("\n".join(m.text_content for m in messages))
        yield StreamEvent.text_delta("[EMO:NEUTRAL] 收到！")
        yield StreamEvent.from_usage(UsageInfo(100, 0, 20, 0))

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        async for ev in self.stream_events(
            messages,
            system_instruction=system_instruction,
            options=options,
        ):
            if ev.kind == "text_delta" and ev.text:
                yield ev.text


class _StubTrendCollector:
    """離線模擬迷因熱點採集器。"""

    def __init__(self) -> None:
        self.collect_calls = 0

    async def collect(self, categories: Sequence[str]) -> list[RawTrendItem]:
        self.collect_calls += 1
        return [
            RawTrendItem(
                title="測試迷因新梗",
                snippet="這是一個測試用的迷因熱點素材",
                category="tw_meme",
                source="stub",
            )
        ]


@pytest.mark.asyncio
async def test_four_switch_combinations_and_standby_compensation(tmp_path: Path) -> None:
    """驗證 4 種開關組合（含掛機開＋迷因開、雙關、雙開）與解除掛機 last_mentioned_at 平移補償。"""
    db = Database(tmp_path / "nyx.db")
    ops_db = LLMOpsDatabase(tmp_path / "llm_ops.db")
    await db.connect()
    await ops_db.connect()

    try:
        registry = load_characters(Path(__file__).resolve().parents[1] / "characters")
        ltm = LongTermMemoryStore(db)
        ext = ExternalKnowledgeStore(db)
        session_store = SessionStore(db)

        t0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=UTC)
        # 建立一條於 T0 提及的活躍核心記憶
        mem = await ltm.create_core_memory("kuro", "使用者喜歡喝無糖烏龍茶", keywords=["烏龍茶"])
        await db.connection.execute(
            "UPDATE core_memory SET last_mentioned_at = ?, updated_at = ?, weight = 1.0 WHERE id = ?",
            (t0.isoformat(), t0.isoformat(), mem.id),
        )
        await db.connection.commit()

        # 建立一條舊的迷因熱點（2 天前更新，用以觀察 trend_topics 時間權重衰減）
        t_trend_old = t0 + timedelta(days=3)
        trend_item = await ext.create_trend_topic(
            category="tw_meme",
            title="山道猴子梗圖",
            summary="台灣社群熱門梗圖討論",
            keywords=["山道猴子", "梗圖"],
            now=t_trend_old,
        )
        orig_heat = trend_item.heat_score

        runtime = RuntimeSettingsStore(
            ops_db,
            default_trend_radar_enabled=False,
            default_standby_mode_enabled=False,
            on_standby_resume=lambda delta, now_utc: ltm.shift_active_core_memories_last_mentioned(
                delta,
                now=now_utc,
            ),
        )
        await runtime.initialize(now=t0)

        dream_provider = _CountingMockProvider()
        dream_scheduler = DreamCycleScheduler(
            store=ltm,
            registry=registry,
            provider=dream_provider,
            budget_guard=DailyLLMBudgetGuard(daily_limit=50),
            is_standby_fn=runtime.is_standby_mode_enabled,
        )

        collector = _StubTrendCollector()
        trend_service = TrendRadarService(
            store=ext,
            provider=_CountingMockProvider('{"topics":[]}'),
            budget_guard=DailyLLMBudgetGuard(daily_limit=50),
            collectors=[collector],
        )
        trend_scheduler = TrendRadarScheduler(
            service=trend_service,
            schedule_slots=[(11, 30)],
            is_enabled_fn=runtime.is_trend_radar_enabled,
        )

        # --- 組合 1：(trend=False, standby=False) ---
        # TrendRadar 關閉時：排程 0 抓取、0 衰減，且 ChatService Retrieval Gate 跳過外部迷因詞典
        res_off = await trend_scheduler.run_if_due(now=t0 + timedelta(days=5, hours=2))
        assert res_off is None
        assert collector.collect_calls == 0

        chat_provider = _CountingMockProvider()
        chat_service = ChatService(
            registry=registry,
            session_store=session_store,
            media_store=MediaStore(tmp_path / "media"),
            provider=chat_provider,
            external_store=ext,
            is_trend_radar_enabled=runtime.is_trend_radar_enabled,
        )
        _ = [c async for c in chat_service.stream_turn("kuro", "最近大家都在聊山道猴子梗圖")]
        assert "山道猴子" not in (chat_provider.seen_prompts[-1].split("最近大家都在聊")[0])
        assert "外部參考詞典" not in chat_provider.seen_prompts[-1]

        # --- 組合 2：(trend=False, standby=True) ---
        # 掛機於 T1 = T0 + 5 天開啟；T1 + 10 天（距 T0 已 15 天 > 7 天門檻）時 DreamCycle 與 TrendRadar 皆完全凍結
        t1 = t0 + timedelta(days=5)
        await runtime.update(trend_radar_enabled=False, standby_mode_enabled=True, now=t1)
        assert runtime.snapshot.standby_started_at == t1.isoformat()

        t_mid = t1 + timedelta(days=10)  # 2026-12-16 10:00 UTC (> 03:30)
        generated = await dream_scheduler.run_if_due(now=t_mid)
        assert generated == []
        assert dream_provider.calls == 0
        # 驗證 core_memory 權重完全未衰減（維持 1.0）
        mems_frozen = await ltm.list_core_memories("kuro")
        assert mems_frozen[0].weight == pytest.approx(1.0)

        # --- 組合 3：(trend=True, standby=True) 掛機開＋迷因開 ---
        # 核心記憶仍凍結，但迷因庫抓取與時間權重衰減必須照常執行！
        await runtime.update(trend_radar_enabled=True, now=t_mid)
        assert runtime.is_standby_mode_enabled() is True
        assert runtime.is_trend_radar_enabled() is True

        # DreamCycle 依然凍結
        assert await dream_scheduler.run_if_due(now=t_mid + timedelta(hours=2)) == []
        assert (await ltm.list_core_memories("kuro"))[0].weight == pytest.approx(1.0)

        # TrendRadar 照常抓取並衰減舊迷因熱度
        cycle_res = await trend_scheduler.run_if_due(now=t_mid + timedelta(hours=2))
        assert cycle_res is not None
        assert collector.collect_calls == 1
        assert cycle_res.decayed_count >= 1
        cur = await db.connection.execute(
            "SELECT heat_score FROM trend_topics WHERE id = ?",
            (trend_item.id,),
        )
        new_heat = float((await cur.fetchone())["heat_score"])
        assert new_heat < orig_heat

        # --- 組合 4：解除掛機 (trend=True, standby=False) 並驗證時間平移補償 ---
        t2 = t1 + timedelta(days=10)  # 掛機剛好 10 天
        resume_res = await runtime.update(standby_mode_enabled=False, now=t2)
        assert resume_res["standby_mode_enabled"] is False
        assert resume_res["standby_started_at"] is None  # 立即清空防止重複平移
        assert resume_res["compensated_memories"] == 1

        # 驗證 last_mentioned_at 已從 T0 平移 +10 天至 T0 + 10 天（= T2 - 5 天），且格式與 UTC 一致
        mems_resumed = await ltm.list_core_memories("kuro")
        expected_shifted = (t0 + timedelta(days=10)).isoformat()
        assert mems_resumed[0].last_mentioned_at == expected_shifted

        # 復原當天執行 decay_core_memories(now=t2, stale_days=7)：因僅距 5 天 < 7 天，絕不會觸發衰減！
        decay_after = await ltm.decay_core_memories("kuro", now=t2, stale_days=7)
        assert decay_after["decayed"] == 0
        assert (await ltm.list_core_memories("kuro"))[0].weight == pytest.approx(1.0)

        # 再次呼叫 standby_mode_enabled=False 絕不可重複平移
        second_res = await runtime.update(standby_mode_enabled=False, now=t2 + timedelta(days=2))
        assert second_res["compensated_memories"] == 0
        assert (await ltm.list_core_memories("kuro"))[0].last_mentioned_at == expected_shifted
    finally:
        await ops_db.close()
        await db.close()


@pytest.mark.asyncio
async def test_youtube_translation_slot_usage_and_required_binaries(tmp_path: Path) -> None:
    """驗證 YouTube 翻譯透過 translation 槽位計入全站 Token，且 queue_youtube_video 宣告 required_binaries。"""
    db = Database(tmp_path / "nyx.db")
    ops_db = LLMOpsDatabase(tmp_path / "llm_ops.db")
    await db.connect()

    secrets_path = tmp_path / ".env.secrets"
    secrets_path.write_text(
        "GEMINI_API_KEY=AIzaDummyKey1111\nGROQ_API_KEY=gsk_DummyGroqKey2222\n",
        encoding="utf-8",
    )
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
    )

    mock_json = (
        '{"translations":{"1":"你好世界"},'
        '"running_summary":"這是一支測試翻譯槽位計量的短片大意。",'
        '"keywords":["測試","翻譯"]}'
    )
    router = LLMRouter(
        db=ops_db,
        settings=settings,
        secrets_path=secrets_path,
        provider_builder=lambda p, k: _CountingMockProvider(mock_json),
    )
    await router.initialize()

    try:
        # 1. GROQ_API_KEY 必須可經由 .env.secrets 即時掃描出現在 list_available_key_refs()
        keys = {k["name"]: k for k in router.list_available_key_refs()}
        assert "GROQ_API_KEY" in keys
        assert keys["GROQ_API_KEY"]["configured"] is True
        assert keys["GROQ_API_KEY"]["masked"] == "****2222"

        # 2. YouTubePipelineService 使用 router.get_provider("translation") 執行批次翻譯並記入 llm_usage_logs
        ext = ExternalKnowledgeStore(db)
        pipeline = YouTubePipelineService(
            external_store=ext,
            bg_provider=router.get_provider("translation"),
            output_dir=tmp_path / "youtube",
        )
        cues = [SubtitleCue(index=1, start_seconds=0.0, end_seconds=2.0, text="Hello world")]
        trans, summary, kws = await pipeline._invoke_translation_batch(
            cues,
            system_prompt="translate",
            previous_summary="",
            previous_keywords=[],
            batch_label="1/1",
        )
        assert trans == {1: "你好世界"}
        assert "測試翻譯槽位" in summary
        assert "翻譯" in kws

        logs = await router.tracker.get_logs(limit=10, feature="translation")
        assert len(logs) == 1
        assert logs[0]["slot"] == "translation"
        assert logs[0]["feature"] == "translation"
        assert logs[0]["prompt_tokens"] == 150
        assert logs[0]["completion_tokens"] == 50

        # 3. queue_youtube_video 必須宣告 required_binaries=("yt-dlp", "ffmpeg")
        yt_tools = {t.name: t for t in create_youtube_tools(pipeline=pipeline, external_store=ext)}
        assert yt_tools["queue_youtube_video"].required_binaries == ("yt-dlp", "ffmpeg")
    finally:
        await router.close()
        await db.close()


def test_runtime_settings_rest_api_trends_guard_and_capabilities(tmp_path: Path) -> None:
    """驗證 /api/runtime/settings、/api/trends/refresh 關閉防護、/api/capabilities 與前端開關 DOM。"""
    secrets_path = tmp_path / ".env.secrets"
    secrets_path.write_text("GEMINI_API_KEY=AIzaDummyKey9999\nGROQ_API_KEY=gsk_GroqTest8888\n", encoding="utf-8")
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        characters_dir=Path(__file__).resolve().parents[1] / "characters",
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        tts_enabled=False,
        agent_bridge_url="",
        enable_trend_radar=True,
    )
    collector = _StubTrendCollector()
    app = create_app(
        settings=settings,
        provider=_CountingMockProvider(),
        trend_collectors=[collector],
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    with TestClient(app) as client:
        # 1. 初始狀態
        get_res = client.get("/api/runtime/settings")
        assert get_res.status_code == 200
        assert get_res.json()["settings"]["trend_radar_enabled"] is True
        assert get_res.json()["settings"]["standby_mode_enabled"] is False

        # 2. 關閉外部迷因熱度榜 -> POST /api/trends/refresh 不燒 API 且回傳 disabled=True
        patch_res = client.patch(
            "/api/runtime/settings",
            json={"trend_radar_enabled": False, "standby_mode_enabled": True},
        )
        assert patch_res.status_code == 200
        patched = patch_res.json()["settings"]
        assert patched["trend_radar_enabled"] is False
        assert patched["standby_mode_enabled"] is True
        assert patched["standby_started_at"] is not None

        refresh_res = client.post("/api/trends/refresh")
        assert refresh_res.status_code == 200
        assert refresh_res.json()["disabled"] is True
        assert collector.collect_calls == 0

        # 3. /api/capabilities 納入 runtime 開關與 GROQ_API_KEY 檢查
        caps = client.get("/api/capabilities").json()
        assert caps["runtime"]["trend_radar_enabled"] is False
        assert caps["runtime"]["standby_mode_enabled"] is True

        keys = client.get("/api/llm/keys").json()["keys"]
        assert any(k["name"] == "GROQ_API_KEY" and k["masked"] == "****8888" for k in keys)

        # 4. 驗證前端 HTML 包含兩個新開關與凍結狀態提示
        html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        assert 'id="toggleTrendRadarBtn"' in html
        assert 'id="toggleStandbyModeBtn"' in html
        assert 'id="standbyFrozenBanner"' in html
        assert "/api/runtime/settings" in html
