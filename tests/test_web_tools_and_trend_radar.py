"""Milestone A1 離線測試：上網工具、防 SSRF、隔離外部書架 FTS5、「只記不入腦」護欄與 TrendRadar 語意歸併加權。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import (
    ChatService,
    DailyLLMBudgetGuard,
    RawTrendItem,
    TrendRadarScheduler,
    TrendRadarService,
    parse_schedule_slots,
)
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, ToolCall
from nyx.memory import (
    Database,
    ExternalKnowledgeStore,
    LongTermMemoryStore,
    MediaStore,
    SessionStore,
    TrendSourceRef,
)
from nyx.tools import (
    GeminiWebSearchClient,
    ToolContext,
    ToolRegistry,
    create_web_and_daily_tools,
    extract_readable_html,
    validate_public_http_url,
)
from nyx.web import create_app


class _RecordingProvider(BaseLLMProvider):
    """記錄每次收到的 system_instruction 與 messages 的離線測試 Provider。"""

    def __init__(self, reply: str = "[EMO:NEUTRAL] 收到。") -> None:
        self._reply = reply
        self.calls: list[tuple[str | None, list[ChatMessage]]] = []

    @property
    def provider_name(self) -> str:
        return "mock-rec"

    @property
    def model_name(self) -> str:
        return "mock-rec-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append((system_instruction, list(messages)))
        return self._reply

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        self.calls.append((system_instruction, list(messages)))
        yield self._reply


class _ScriptedMergeProvider(BaseLLMProvider):
    """回放預定義 JSON 的背景歸併模型（驗證語意歸併與 thinking_budget=0）。"""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self._replies = list(replies)
        self.calls: list[tuple[str | None, str, LLMGenerateOptions | None]] = []

    @property
    def provider_name(self) -> str:
        return "mock-merge"

    @property
    def model_name(self) -> str:
        return "mock-flash-lite"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        prompt_text = messages[0].text_content if messages else ""
        self.calls.append((system_instruction, prompt_text, options))
        payload = self._replies.pop(0)
        return json.dumps(payload, ensure_ascii=False)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        yield await self.generate(messages, system_instruction=system_instruction, options=options)


# =============================================================================
# 1. 隔離外部書架（trend_topics / knowledge_notes）、熱度加權、衰減與 FTS5 雙軌測試
# =============================================================================


async def test_external_store_heat_scoring_fts5_and_sql_decay(tmp_path: Path) -> None:
    """驗證重複文章＋跨來源＋高讚熱度加權、FTS5/2字中文檢索與純 SQL 時間衰減過期。"""
    t0 = datetime(2026, 11, 29, 11, 30, tzinfo=UTC)
    async with Database(tmp_path / "ext.db") as db:
        store = ExternalKnowledgeStore(db)

        # 建立一筆一般單篇熱點
        cold_topic = await store.create_trend_topic(
            category="ai_tech",
            title="某開源小工具釋出小版本",
            summary="修復了一些次要設定錯誤。",
            keywords=["開源", "小版本"],
            sources=[TrendSourceRef(source="gemini_search", title="release", likes=0)],
            now=t0 - timedelta(hours=36),
        )

        # 建立一筆熱門台灣迷因，接著從 Threads 歸併高讚貼文 -> 熱度大幅飆升
        hot_topic = await store.create_trend_topic(
            category="tw_meme",
            title="貓咪準時下班梗",
            summary="大家用貓咪準時關電腦的圖片吐槽加班文化。",
            meme_usage="下班時間一到就貼這張圖自嘲要變回貓咪。",
            keywords=["貓咪下班", "脆梗", "加班"],
            sources=[TrendSourceRef(source="gemini_search", title="新聞整理", likes=0)],
            now=t0,
        )
        merged_hot = await store.merge_trend_topic(
            hot_topic.id,
            sources=[
                TrendSourceRef(
                    source="threads",
                    title="脆友破萬讚貼文：六點一到直接變貓",
                    url="https://www.threads.net/@demo/post/123",
                    likes=15000,
                ),
                TrendSourceRef(
                    source="threads",
                    title="另一篇脆友接力玩貓咪下班梗",
                    likes=3200,
                ),
            ],
            now=t0 + timedelta(minutes=5),
        )
        assert merged_hot is not None
        assert merged_hot.mention_count == 3
        assert merged_hot.heat_score > cold_topic.heat_score + 3.0
        assert set(merged_hot.distinct_source_names) == {"gemini_search", "threads"}

        # 驗證 2 字中文（「脆梗」）與 >=3 字 FTS5（「貓咪下班」）雙軌檢索皆命中
        hits_2char = await store.search_external("最近脆梗好笑嗎", min_score=1.5)
        assert hits_2char and hits_2char[0].row_id == hot_topic.id
        hits_3char = await store.search_external("你聽過貓咪下班嗎", min_score=2.0)
        assert hits_3char and hits_3char[0].row_id == hot_topic.id

        # 標記 hot_topic 已分享後，未分享的 cold_topic 在 unsurfaced_first=True 會排在前面
        await store.mark_trends_surfaced([hot_topic.id], now=t0)
        ordered = await store.list_active_trends(unsurfaced_first=True)
        assert ordered[0].id == cold_topic.id

        # 純 SQL 時間衰減：cold_topic 超過 24 小時未更新會衰減，連衰兩次後低於 0.5 自動 expired
        res1 = await store.decay_trends(now=t0)
        assert res1["decayed"] == 1
        assert res1["expired"] == 0
        res2 = await store.decay_trends(now=t0 + timedelta(hours=1))
        assert res2["expired"] == 1
        active_after = await store.list_active_trends(unsurfaced_first=False)
        assert [t.id for t in active_after] == [hot_topic.id]


# =============================================================================
# 2. 「只記不入腦」嚴格隔離保證：不污頂部前綴、不入角色記憶、僅主動提及時供詞典參考
# =============================================================================


async def test_memes_strictly_isolated_from_persona_prefix_and_character_memory(
    tmp_path: Path,
) -> None:
    """驗證外部迷因不改動頂部 system_instruction、寒暄 0 注入、絕不自動寫入角色核心記憶。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    provider = _RecordingProvider(reply="[EMO:SMIRK] 喔，你說那個貓咪準時下班梗啊。")

    async with Database(tmp_path / "iso.db") as db:
        ext_store = ExternalKnowledgeStore(db)
        ltm_store = LongTermMemoryStore(db)
        await ext_store.create_trend_topic(
            category="tw_meme",
            title="貓咪準時下班梗",
            summary="台灣社群爆紅的準時關機下班貓咪圖。",
            meme_usage="用來吐槽準點下班絕不加班。",
            keywords=["貓咪下班", "準時下班"],
        )

        service = ChatService(
            registry=registry,
            session_store=SessionStore(db),
            media_store=MediaStore(tmp_path / "media"),
            provider=provider,
            external_store=ext_store,
            enable_fts_retrieval=False,
        )

        # 第 1 輪：純寒暄 -> 頂部前綴與尾段提醒皆 0 迷因污染
        await service.chat("kuro", "早安")
        sys_1, msgs_1 = provider.calls[0]
        assert sys_1 is not None
        assert "貓咪準時下班" not in sys_1
        assert all("外部參考詞典" not in m.text_content for m in msgs_1)

        # 第 2 輪：使用者主動提及該梗 -> 頂部前綴依然 100% 一致（保 Prompt Cache），僅尾段附外部詞典
        await service.chat("kuro", "哈哈今天同事一直在傳那個貓咪下班的梗")
        sys_2, msgs_2 = provider.calls[1]
        assert sys_2 == sys_1  # 頂部靜態前綴完全不變！
        assert "貓咪準時下班" not in (sys_2 or "")
        reminder_text = msgs_2[-2].text_content
        assert "外部參考詞典" in reminder_text
        assert "非你與使用者的私人回憶" in reminder_text
        assert "貓咪準時下班梗" in reminder_text

        # 角色核心記憶與日記皆維持 0（絕不因書架有迷因而自動入腦）
        assert await ltm_store.list_core_memories("kuro") == []
        assert await ltm_store.get_recent_diaries_chronological("kuro", days=7) == []


# =============================================================================
# 3. 4 支唯讀日常工具與防 SSRF 測試（全離線 Mock）
# =============================================================================


async def test_web_and_daily_tools_including_ssrf_guard(tmp_path: Path) -> None:
    """驗證 web_search、read_webpage（含防 SSRF 與 HTML 抽取）、get_trending_topics 與 get_weather。"""
    # 1. SSRF 網址白名單防呆
    assert validate_public_http_url("https://example.com/news") == "https://example.com/news"
    for bad_url in (
        "file:///etc/passwd",
        "http://localhost:8000/api/characters",
        "http://127.0.0.1/secret",
        "http://192.168.1.10/admin",
        "http://10.0.0.5/internal",
        "http://nas.local/status",
    ):
        with pytest.raises(ValueError):
            validate_public_http_url(bad_url)

    # 2. 輕量 HTML 正文抽取（剔除 script/style/nav；正文長度需達 150 字以上方視為正常文章）
    sample_html = """
    <html><head><title>測試新聞標題</title><style>.x{color:red}</style></head>
    <body>
      <nav>首頁 登入 會員</nav>
      <article>
        <h1>重點來了</h1>
        <p>Python 3.13 在輕量 NAS 上表現非常穩定，搭配 FastAPI 與 SQLite WAL 模式及 FTS5 全文檢索，
        能在低記憶體預算內順暢承載多角色對話、短期記憶滾動摘要、長期核心記憶生命週期管理以及每日錯峰背景排程，
        完全不需要額外引入重型向量資料庫或分散式任務佇列，對於長期 24 小時運作的個人家用伺服器來說非常理想。</p>
      </article>
      <script>alert('evil')</script>
    </body></html>
    """
    title, body = extract_readable_html(sample_html)
    assert title == "測試新聞標題"
    assert "Python 3.13" in body
    assert "alert('evil')" not in body
    assert "首頁 登入" not in body

    # 3. 完整 4 支工具經 ToolRegistry 執行
    async def fake_generate_content(**kwargs: Any) -> Any:
        tools_passed = kwargs["config"].tools
        assert tools_passed is not None
        return SimpleNamespace(
            text="Debian 13 Trixie 已正式發布，內建新版核心與安全強化。",
            candidates=[
                SimpleNamespace(
                    grounding_metadata=SimpleNamespace(
                        web_search_queries=["Debian 13 release"],
                        grounding_chunks=[
                            SimpleNamespace(
                                web=SimpleNamespace(
                                    title="Debian Official",
                                    uri="https://www.debian.org/releases/trixie/",
                                )
                            )
                        ],
                    )
                )
            ],
        )

    fake_genai_client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate_content))
    )
    budget = DailyLLMBudgetGuard(daily_limit=10)
    search_client = GeminiWebSearchClient(
        api_key="dummy-key",
        model="gemini-3.5-flash-lite",
        budget_guard=budget,
        client=fake_genai_client,
    )

    async def fake_get_text(url: str) -> tuple[str, str]:
        if "js-empty" in url:
            return "text/html; charset=utf-8", "<html><body><div id='root'></div><script>app()</script></body></html>"
        return "text/html; charset=utf-8", sample_html

    async def fake_get_json(url: str, params: dict[str, Any]) -> dict[str, Any]:
        if "geocoding-api" in url:
            return {"results": [{"name": "高雄", "latitude": 22.6273, "longitude": 120.3014}]}
        return {
            "current": {
                "temperature_2m": 26.5,
                "apparent_temperature": 28.0,
                "relative_humidity_2m": 72,
                "weather_code": 2,
            },
            "daily": {
                "time": ["2026-11-29"],
                "weather_code": [80],
                "temperature_2m_max": [29.0],
                "temperature_2m_min": [22.0],
                "precipitation_probability_max": [60],
            },
        }

    async with Database(tmp_path / "tools.db") as db:
        ext_store = ExternalKnowledgeStore(db)
        await ext_store.create_trend_topic(
            category="acg",
            title="秋季新番神回討論",
            summary="本週最新一集作畫封神引發巴哈與脆熱議。",
            keywords=["新番", "神回"],
        )

        registry = ToolRegistry(
            create_web_and_daily_tools(
                external_store=ext_store,
                search_client=search_client,
                http_get_text=fake_get_text,
                http_get_json=fake_get_json,
            )
        )
        ctx = ToolContext(character_id="kuro", session_id=1)

        # A. web_search + 存外部新知筆記
        r_search = await registry.execute(
            ToolCall(id="t1", name="web_search", arguments={"query": "Debian 13", "save_note": True}),
            ctx,
        )
        assert r_search.is_error is False
        assert "Debian 13 Trixie" in r_search.output
        assert "debian.org" in r_search.output
        assert budget.used_today == 1
        assert len(await ext_store.list_knowledge_notes()) == 1

        # B. read_webpage 正常直接抽取、空白 JS 頁自動退回 url_context 與 SSRF 攔截
        r_page = await registry.execute(
            ToolCall(id="t2", name="read_webpage", arguments={"url": "https://example.com/article"}),
            ctx,
        )
        assert r_page.is_error is False
        assert "Python 3.13" in r_page.output
        assert '"via_url_context": false' in r_page.output

        r_js_page = await registry.execute(
            ToolCall(id="t2b", name="read_webpage", arguments={"url": "https://example.com/js-empty"}),
            ctx,
        )
        assert r_js_page.is_error is False
        assert '"via_url_context": true' in r_js_page.output

        r_ssrf = await registry.execute(
            ToolCall(id="t3", name="read_webpage", arguments={"url": "http://127.0.0.1:8000/"}),
            ctx,
        )
        assert r_ssrf.is_error is True
        assert "安全原則" in r_ssrf.output

        # C. get_trending_topics
        r_trends = await registry.execute(
            ToolCall(id="t4", name="get_trending_topics", arguments={"category": "acg", "limit": 3}),
            ctx,
        )
        assert r_trends.is_error is False
        assert "秋季新番神回討論" in r_trends.output

        # D. get_weather（查高雄）
        r_weather = await registry.execute(
            ToolCall(id="t5", name="get_weather", arguments={"location": "高雄", "days": 1}),
            ctx,
        )
        assert r_weather.is_error is False
        assert "高雄" in r_weather.output
        assert "局部多雲" in r_weather.output
        assert "短暫陣雨" in r_weather.output


# =============================================================================
# 4. TrendRadar 語意歸併加權、錯峰雙時段排程與 /api/trends/ingest 端點測試
# =============================================================================


async def test_trend_radar_semantic_merge_and_staggered_scheduler(tmp_path: Path) -> None:
    """驗證便宜模型語意歸併多篇重複文章加權，以及 11:30 / 21:30 錯峰排程不重複執行。"""
    assert parse_schedule_slots("21:30, 11:30") == ((11, 30), (21, 30))

    merge_provider = _ScriptedMergeProvider(
        replies=[
            # 第 1 批：將 index 0 與 1（Threads 高讚 + 搜尋新聞）語意歸併為同一迷因，index 2 為獨立 AI 新聞
            {
                "topics": [
                    {
                        "merge_into_id": None,
                        "category": "tw_meme",
                        "title": "手搖杯冰塊哲學梗",
                        "summary": "脆友熱烈爭論微冰去冰到底差幾顆冰塊，引發大量二創圖。",
                        "meme_usage": "點飲料時拿來開玩笑吐槽店員的微冰標準。",
                        "keywords": ["手搖杯", "微冰", "脆友"],
                        "item_indices": [0, 1],
                    },
                    {
                        "merge_into_id": None,
                        "category": "ai_tech",
                        "title": "輕量開源模型更新",
                        "summary": "新模型大幅降低推論記憶體需求。",
                        "meme_usage": "",
                        "keywords": ["開源模型", "低記憶體"],
                        "item_indices": [2],
                    },
                ]
            },
            # 第 2 批：把新進 Threads 貼文歸併進既有熱點 #1（merge_into_id=1）
            {
                "topics": [
                    {
                        "merge_into_id": 1,
                        "category": "tw_meme",
                        "title": "手搖杯冰塊哲學梗",
                        "summary": "梗圖持續延燒，連飲料店小編都出來自嘲。",
                        "meme_usage": "點微冰時拿來當自嘲梗。",
                        "keywords": ["手搖杯", "飲料店"],
                        "item_indices": [0],
                    }
                ]
            },
        ]
    )

    class _FakeCollector:
        def __init__(self) -> None:
            self.calls = 0

        async def collect(self, categories: Sequence[str]) -> list[RawTrendItem]:
            self.calls += 1
            if self.calls == 1:
                return [
                    RawTrendItem(
                        title="脆上破萬讚：微冰其實是半冰",
                        snippet="網友實測手搖店微冰冰塊量笑翻全網",
                        category="tw_meme",
                        source="threads",
                        likes=12000,
                    ),
                    RawTrendItem(
                        title="今日熱議：台灣手搖微冰迷因爆紅",
                        snippet="多家新聞整理近期手搖杯冰塊梗圖",
                        category="tw_meme",
                        source="gemini_search",
                    ),
                    RawTrendItem(
                        title="新輕量模型發布",
                        snippet="適合低配主機運行",
                        category="ai_tech",
                        source="gemini_search",
                    ),
                ]
            return [
                RawTrendItem(
                    title="飲料店官方也加入玩微冰梗",
                    snippet="脆友瘋傳店員拍的微冰教學影片",
                    category="tw_meme",
                    source="threads",
                    likes=8500,
                )
            ]

    async with Database(tmp_path / "radar.db") as db:
        ext_store = ExternalKnowledgeStore(db)
        collector = _FakeCollector()
        service = TrendRadarService(
            store=ext_store,
            provider=merge_provider,
            budget_guard=DailyLLMBudgetGuard(daily_limit=20),
            collectors=[collector],
        )
        scheduler = TrendRadarScheduler(
            service=service,
            schedule_slots=((11, 30), (21, 30)),
        )

        # 09:00 尚未到 11:30 -> 不觸發
        assert await scheduler.run_if_due(now=datetime(2026, 11, 29, 9, 0, tzinfo=UTC)) is None

        # 11:35 觸發第一輪錯峰採集與歸併
        r1 = await scheduler.run_if_due(now=datetime(2026, 11, 29, 11, 35, tzinfo=UTC))
        assert r1 is not None
        assert r1.created_count == 2
        # 11:45 同槽位不重複觸發
        assert await scheduler.run_if_due(now=datetime(2026, 11, 29, 11, 45, tzinfo=UTC)) is None

        # 21:35 觸發第二輪錯峰採集並語意歸併進既有熱點 #1
        r2 = await scheduler.run_if_due(now=datetime(2026, 11, 29, 21, 35, tzinfo=UTC))
        assert r2 is not None
        assert r2.merged_count == 1

        ranked = await ext_store.list_active_trends(unsurfaced_first=False)
        assert len(ranked) == 2
        # 重複歸併＋跨來源＋高讚的「手搖杯冰塊哲學梗」熱度穩居第 1 名！
        assert ranked[0].title == "手搖杯冰塊哲學梗"
        assert ranked[0].mention_count == 3
        assert ranked[0].heat_score > ranked[1].heat_score + 4.0
        # 確認背景歸併一律強制關閉思考（thinking_budget=0）
        assert all(c[2] is not None and c[2].thinking_budget == 0 for c in merge_provider.calls)


def test_web_trends_endpoints_and_threads_ingest_pipeline(tmp_path: Path) -> None:
    """驗證 /api/trends、/api/trends/ingest（供未來 Threads 錯峰投餵）與前端熱度榜元件。"""
    base_settings = Settings(_env_file=None)
    test_settings = Settings(
        _env_file=None,
        project_root=base_settings.project_root,
        characters_dir=base_settings.resolved_characters_dir,
        db_path=tmp_path / "web_trends.db",
        media_dir=tmp_path / "media",
    )
    mock_provider = _RecordingProvider()
    app = create_app(
        settings=test_settings,
        provider=mock_provider,
        summarizer_provider=mock_provider,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 前端已包含外部迷因熱度榜卡片與更新按鈕
        html = client.get("/").text
        assert "trendList" in html
        assert "refreshTrendsBtn" in html

        # 透過 /api/trends/ingest 投餵兩筆相似 Threads 貼文（use_llm=False 走純規則去重加權）
        ingest_res = client.post(
            "/api/trends/ingest",
            json={
                "use_llm": False,
                "items": [
                    {
                        "title": "Threads 熱門：台北冬天突然變冷穿羽絨衣",
                        "snippet": "大家都在笑台北 18 度就已經全員羽絨衣出動",
                        "category": "tw_meme",
                        "source": "threads",
                        "likes": 9500,
                    },
                    {
                        "title": "Threads 熱門：台北冬天突然變冷穿羽絨衣梗",
                        "snippet": "又一篇脆友拍捷運站整排羽絨衣",
                        "category": "tw_meme",
                        "source": "ptt",
                        "likes": 600,
                    },
                ],
            },
        )
        assert ingest_res.status_code == 200
        body = ingest_res.json()
        assert body["received_count"] == 2
        assert body["created_count"] == 1
        assert body["merged_count"] == 1

        # GET /api/trends 取得已歸併加權的熱度榜，且角色記憶維持 0 污染
        list_res = client.get("/api/trends?category=tw_meme")
        assert list_res.status_code == 200
        trends = list_res.json()["trends"]
        assert len(trends) == 1
        assert trends[0]["mention_count"] == 2
        assert set(trends[0]["distinct_sources"]) == {"threads", "ptt"}

        kuro_mem = client.get("/api/debug/memory/kuro").json()
        assert kuro_mem["core_memory"] == []
        assert kuro_mem["diaries"] == []


async def test_published_at_freshness_weighting_penalizes_old_memes(tmp_path: Path) -> None:
    """驗證原文章撰寫時間（published_at）加權：同讚數下，48 小時內新梗顯著高於 3 個月前舊盤點梗。"""
    now = datetime(2026, 11, 29, 15, 0, tzinfo=UTC)
    async with Database(tmp_path / "freshness.db") as db:
        store = ExternalKnowledgeStore(db)
        old_meme = await store.create_trend_topic(
            category="tw_meme",
            title="三個月前的舊流行語盤點",
            summary="9 月流行的老梗。",
            sources=[
                TrendSourceRef(
                    source="threads",
                    title="舊文",
                    likes=5000,
                    published_at="2026-08-25T10:00:00+08:00",
                )
            ],
            now=now,
        )
        fresh_meme = await store.create_trend_topic(
            category="tw_meme",
            title="今天凌晨剛爆紅的新脆梗",
            summary="今天剛出現的新梗。",
            sources=[
                TrendSourceRef(
                    source="threads",
                    title="新文",
                    likes=5000,
                    published_at="2026-11-29T08:00:00+08:00",
                )
            ],
            now=now,
        )
        assert fresh_meme.heat_score > old_meme.heat_score * 4.0
        ranked = await store.list_active_trends(unsurfaced_first=False)
        assert [t.id for t in ranked] == [fresh_meme.id, old_meme.id]
