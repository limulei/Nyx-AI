"""Exa 主力搜尋 ＋ LLM 整理 ＋ 獨立 Gemini Grounding 自動備援全套離線測試。

驗證重點：
1. Exa 原生 `costDollars.total` 真實扣款記帳與 UTC 月份邊界對齊（防止 UTC+8 月初提前重置）。
2. 單例 `httpx.AsyncClient` 不綁定金鑰標頭，支援 `.env.secrets` 熱載入即時更換 `EXA_API_KEY`。
3. 記憶體級 HTTP 402 熔斷（同月同 Key 秒跳 Exa，換新 Key 或跨 UTC 月自動解除）。
4. 雙層月預算守衛（$9.00 全域軟上限 + $2.50 TrendRadar 獨立子上限）與分離式每日次數護欄。
5. 品質門檻自動補查（< 2 筆或 highlights < 200 字不快取且切 Gemini Grounding 直接回傳，絕不重送整理層）。
6. `LLMRouter` 整理槽位解耦（切非 Gemini 模型＋統一 `thinking_level="off"`）＋ 獨立 Gemini Grounding 解析。
7. `web_search` Schema 潔淨化（僅 `queries`/`time_range`/`topic`[`general`/`news`]/`save_note`）、Handler 向下相容與 Prompt Cache 不變性。
8. `read_webpage` 三層備援鏈（150 字＋反爬特徵／403 → Exa `/contents` `text` + `livecrawl="fallback"` → Gemini `UrlContext`）。
9. 有界 LRU+TTL 快取淘汰與 `GET /api/llm/usage/summary` 附帶 `exa_budget` 監控。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from nyx.config import Settings
from nyx.core import DailyLLMBudgetGuard, ExaTrendCollector, parse_optional_trend_categories
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, LLMOpsDatabase, LLMRouter
from nyx.llm.router import ProfileCreateOrUpdate, UsageLogCreate
from nyx.memory import Database, ExternalKnowledgeStore
from nyx.tools import (
    ExaSearchClient,
    GeminiWebSearchClient,
    ToolContext,
    ToolRegistry,
    WebSearchService,
    create_web_and_daily_tools,
    is_low_quality_or_blocked_webpage,
)
from nyx.llm.types import ToolCall
from nyx.tools.web_tools import _BoundedTTLCache, RawSearchHit, RawSearchResult
from nyx.web.app import create_app


class _RecordingSynthesizerProvider(BaseLLMProvider):
    """記錄呼叫次數與 `options.thinking_level` / `thinking_budget` 的模擬整理模型。"""

    def __init__(self, reply: str = "- 整理後的事實重點（含日期 2026-12-10）") -> None:
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    @property
    def provider_name(self) -> str:
        return "openai_compat"

    @property
    def model_name(self) -> str:
        return "deepseek-chat"

    async def generate(
        self,
        messages: Any,
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append(
            {
                "messages": list(messages),
                "system_instruction": system_instruction,
                "options": options,
            }
        )
        return self.reply

    async def stream(
        self,
        messages: Any,
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        yield await self.generate(
            messages,
            system_instruction=system_instruction,
            options=options,
        )


def _make_fake_gemini_client(text: str = "Gemini Grounding 備援摘要結果") -> Any:
    calls: list[dict[str, Any]] = []

    async def fake_generate_content(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return SimpleNamespace(
            text=text,
            usage_metadata=SimpleNamespace(
                prompt_token_count=120,
                candidates_token_count=60,
                cached_content_token_count=0,
                thoughts_token_count=0,
            ),
            candidates=[
                SimpleNamespace(
                    grounding_metadata=SimpleNamespace(
                        web_search_queries=["fallback query"],
                        grounding_chunks=[
                            SimpleNamespace(
                                web=SimpleNamespace(
                                    title="Fallback Source",
                                    uri="https://fallback.example.com/news",
                                )
                            )
                        ],
                    )
                )
            ],
        )

    client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate_content)),
        calls=calls,
    )
    return client


async def _init_router(tmp_path: Path, secrets_content: str) -> tuple[LLMRouter, Path, Settings]:
    secrets_path = tmp_path / ".env.secrets"
    secrets_path.write_text(secrets_content, encoding="utf-8")
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        characters_dir=Path(__file__).resolve().parents[1] / "characters",
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        tts_enabled=False,
        enable_web_tools=True,
        enable_nas_tools=False,
        enable_youtube_tools=False,
    )
    router = LLMRouter(
        db=LLMOpsDatabase(settings.resolved_llm_ops_db_path),
        settings=settings,
        secrets_path=secrets_path,
    )
    await router.initialize()
    return router, secrets_path, settings


@pytest.mark.asyncio
async def test_exa_real_cost_utc_month_hot_key_and_402_circuit_breaker(tmp_path: Path) -> None:
    """驗證 costDollars.total 真實記帳、UTC 月份對齊、單例 Client 金鑰熱載入與 HTTP 402 熔斷復原。"""
    router, secrets_path, _ = await _init_router(
        tmp_path,
        "GEMINI_API_KEY=AIzaGeminiKey111\nEXA_API_KEY=exa-key-v1\n",
    )
    try:
        seen_headers: list[str] = []
        seen_payloads: list[dict[str, Any]] = []
        mode = {"status": 200}

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append(request.headers.get("x-api-key", ""))
            payload = json.loads(request.content.decode("utf-8"))
            seen_payloads.append(payload)
            if mode["status"] == 402:
                return httpx.Response(402, json={"error": "credits exhausted"})
            return httpx.Response(
                200,
                json={
                    "costDollars": {"total": 0.0068},
                    "results": [
                        {
                            "title": "Exa Hit 1",
                            "url": "https://a.example.com/1",
                            "publishedDate": "2026-12-09T10:00:00Z",
                            "highlights": ["A" * 130],
                        },
                        {
                            "title": "Exa Hit 2",
                            "url": "https://b.example.com/2",
                            "publishedDate": "2026-12-09T11:00:00Z",
                            "highlights": ["B" * 130],
                        },
                    ],
                },
            )

        http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        exa_client = ExaSearchClient(router=router, http_client=http_client)
        synth = _RecordingSynthesizerProvider()
        fake_gemini = _make_fake_gemini_client()
        gemini_fb = GeminiWebSearchClient(router=router, client=fake_gemini)
        service = WebSearchService(
            exa_client=exa_client,
            gemini_fallback=gemini_fb,
            router=router,
            synthesizer_provider=synth,
            monthly_budget_usd=9.0,
            trend_monthly_budget_usd=2.5,
        )

        # 1. 正常搜尋：帶 news 才傳 category="news"，記錄真實 costDollars.total=0.0068
        res1 = await service.search(["台灣 最新科技"], time_range="week", topic="news")
        assert res1.engine == "exa"
        assert seen_headers[-1] == "exa-key-v1"
        assert seen_payloads[-1]["category"] == "news"
        assert "startPublishedDate" in seen_payloads[-1]
        assert "highlights" in seen_payloads[-1]["contents"]
        assert "text" not in seen_payloads[-1]["contents"]
        # 整理層統一走跨供應商無思考抽象參數 thinking_level="off"，絕不寫死 thinking_budget=0
        assert len(synth.calls) == 1
        assert synth.calls[0]["options"].thinking_level == "off"
        assert synth.calls[0]["options"].thinking_budget is None

        # 2. general 主題絕不傳 category，避免非法枚舉噴 400
        res2 = await service.search(["Python 3.13"], time_range="any", topic="general")
        assert res2.engine == "exa"
        assert "category" not in seen_payloads[-1]

        # 3. 驗證 UTC 月份對齊：台灣時間 2026-12-01T02:00:00+08:00 實為 UTC 2026-11-30T18:00:00Z
        await router.tracker.record(
            UsageLogCreate(
                slot="web_search",
                feature="exa_search",
                profile_id="exa-api",
                provider_type="exa",
                model_id="exa-auto",
                estimated_cost_usd=5.5,
                status="ok",
                created_at="2026-12-01T02:00:00+08:00",
            )
        )
        await router.tracker.record(
            UsageLogCreate(
                slot="web_search",
                feature="exa_search",
                profile_id="exa-api",
                provider_type="exa",
                model_id="exa-auto",
                estimated_cost_usd=0.01,
                status="ok",
                created_at="2026-12-01T09:00:00+08:00",  # UTC 2026-12-01T01:00:00Z
            )
        )
        utc_dec = await router.tracker.get_exa_monthly_spend(
            now_utc=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
        )
        # 2026-12-01T02:00:00+08:00 的 $5.5 必須歸屬 UTC 11 月，不可計入 UTC 12 月
        assert utc_dec["utc_month"] == "2026-12"
        assert utc_dec["total_spend_usd"] < 1.0

        # 4. 觸發 HTTP 402 熔斷 -> 立即切 Gemini Grounding 並直接回傳（絕不重送整理層）
        mode["status"] = 402
        synth_count_before = len(synth.calls)
        res_402 = await service.search(["測試 402 熔斷"])
        assert res_402.engine == "gemini_grounding"
        assert res_402.fallback_reason == "circuit_open_402"
        assert len(synth.calls) == synth_count_before  # 確認未二次送進整理層
        calls_after_402 = len(seen_headers)

        # 同一把 Key 在同 UTC 月份再次搜尋：熔斷生效，完全不再發 HTTP 給 Exa
        res_402_again = await service.search(["熔斷後第二次搜尋"])
        assert res_402_again.engine == "gemini_grounding"
        assert res_402_again.fallback_reason == "circuit_open_402"
        assert len(seen_headers) == calls_after_402

        # 5. 免重啟更換 .env.secrets 中的 EXA_API_KEY -> 熔斷自動解除，單例 Client 立即帶入新 Key
        secrets_path.write_text("GEMINI_API_KEY=AIzaGeminiKey111\nEXA_API_KEY=exa-key-v2\n", encoding="utf-8")
        mode["status"] = 200
        res_new_key = await service.search(["換新金鑰查詢"])
        assert res_new_key.engine == "exa"
        assert seen_headers[-1] == "exa-key-v2"

        await http_client.aclose()
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_low_quality_fallback_router_decoupling_and_budget_isolation(tmp_path: Path) -> None:
    """驗證低品質自動補查、非 Gemini 整理槽位解耦＋獨立 Gemini 備援、以及 TrendRadar 獨立子額度隔離。"""
    router, _, _ = await _init_router(
        tmp_path,
        "GEMINI_API_KEY=AIzaGeminiKey222\nOPENAI_API_KEY=sk-DeepSeekKey222\nEXA_API_KEY=exa-key-budget\n",
    )
    try:
        # 新增非 Gemini 設定檔並熱切換至 web_search 整理槽位
        await router.upsert_profile(
            ProfileCreateOrUpdate(
                id="deepseek-synth",
                display_name="DeepSeek 整理",
                provider_type="openai_compat",
                model_id="deepseek-chat",
                base_url="https://api.deepseek.com/v1",
                api_key_ref="OPENAI_API_KEY",
            )
        )
        await router.update_routing(slot="web_search", profile_id="deepseek-synth", fallback_profile_id=None)
        assert router.get_slot_profile("web_search").provider_type == "openai_compat"  # type: ignore[union-attr]

        # 獨立 Gemini Grounding 解析器必須不受影響，仍能找出可用 Gemini Profile 與金鑰
        g_pri, _g_fb, g_key = router.resolve_gemini_grounding_profiles()
        assert g_pri is not None and g_pri.provider_type == "gemini"
        assert g_key == "AIzaGeminiKey222"

        # 模擬 Exa 回傳只有 1 筆擦邊短結果（不達 2 筆 / 200 字門檻）
        exa_requests = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal exa_requests
            exa_requests += 1
            payload = json.loads(request.content.decode("utf-8"))
            if "低品質" in payload["query"]:
                return httpx.Response(
                    200,
                    json={
                        "costDollars": {"total": 0.007},
                        "results": [
                            {"title": "擦邊新聞", "url": "https://old.example.com", "highlights": ["太短了"]}
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "costDollars": {"total": 0.007},
                    "results": [
                        {"title": "有效1", "url": "https://ok1.example.com", "publishedDate": "2026-12-10", "highlights": ["X" * 140]},
                        {"title": "有效2", "url": "https://ok2.example.com", "publishedDate": "2026-12-10", "highlights": ["Y" * 140]},
                    ],
                },
            )

        http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        fake_gemini = _make_fake_gemini_client("Gemini 補查最新 PTT 爆紅梗")
        gemini_fb = GeminiWebSearchClient(router=router, client=fake_gemini)
        synth = _RecordingSynthesizerProvider()
        service = WebSearchService(
            exa_client=ExaSearchClient(router=router, http_client=http_client),
            gemini_fallback=gemini_fb,
            router=router,
            synthesizer_provider=synth,
            monthly_budget_usd=9.0,
            trend_monthly_budget_usd=2.5,
            chat_daily_guard=DailyLLMBudgetGuard(daily_limit=10),
            trend_daily_guard=DailyLLMBudgetGuard(daily_limit=10),
        )

        # A. 低品質結果 -> 自動補查 Gemini 且不快取（第二次仍不命中快取）
        r_low = await service.search(["低品質冷門梗"])
        assert r_low.engine == "gemini_grounding"
        assert r_low.fallback_reason == "low_quality"
        assert len(service._cache) == 0

        # B. 灌入 TrendRadar 月子額度已滿（$2.60 >= $2.50），總額度仍遠低於 $9.00
        await router.tracker.record(
            UsageLogCreate(
                slot="web_search",
                feature="exa_trend",
                profile_id="exa-api",
                provider_type="exa",
                model_id="exa-auto",
                estimated_cost_usd=2.60,
                status="ok",
            )
        )
        # TrendRadar 採集應直接略過（不吃 Gemini 備援！）
        gemini_calls_before = len(fake_gemini.calls)
        collector = ExaTrendCollector(service, provider=synth)
        trend_items = await collector.collect(["ai_tech", "acg"])
        assert trend_items == []
        assert len(fake_gemini.calls) == gemini_calls_before  # 確認絕未偷吃 Gemini 備援

        # 但日常對話 web_search 依然正常走 Exa（不受 TrendRadar 子額度影響）
        r_chat = await service.search(["正常日常查詢"])
        assert r_chat.engine == "exa"

        # C. TREND_RADAR_GEMINI_CATEGORIES 覆寫：指定 tw_meme 走 Gemini Grounding
        gemini_collector = ExaTrendCollector(
            service,
            provider=synth,
            gemini_categories=parse_optional_trend_categories("tw_meme"),
        )
        tw_items = await gemini_collector.collect(["tw_meme"])
        assert len(fake_gemini.calls) == gemini_calls_before + 1
        assert len(tw_items) >= 1

        await http_client.aclose()
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_read_webpage_three_tier_fallback_and_prompt_cache_schema_invariance(tmp_path: Path) -> None:
    """驗證 read_webpage 三層備援（150 字／反爬／403 → Exa /contents text → Gemini UrlContext）與 Tool Schema 不變性。"""
    assert is_low_quality_or_blocked_webpage("You need to enable JavaScript to run this app.") is True
    assert is_low_quality_or_blocked_webpage("Just a moment... Checking your browser before accessing.") is True
    assert is_low_quality_or_blocked_webpage("這是一篇正常的長文章。" * 25) is False

    router, _, _ = await _init_router(
        tmp_path,
        "GEMINI_API_KEY=AIzaGeminiKey333\nEXA_API_KEY=exa-key-contents\n",
    )
    try:
        contents_payloads: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            contents_payloads.append(payload)
            if "exa-empty" in payload["urls"][0]:
                return httpx.Response(200, json={"costDollars": {"total": 0.001}, "results": []})
            return httpx.Response(
                200,
                json={
                    "costDollars": {"total": 0.001},
                    "results": [
                        {
                            "url": payload["urls"][0],
                            "title": "SPA 真實標題",
                            "text": "這是透過 Exa /contents livecrawl=fallback 抓取到的完整文章正文內容。",
                        }
                    ],
                },
            )

        http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        fake_gemini = _make_fake_gemini_client("Gemini UrlContext 第三層摘要")
        service = WebSearchService(
            exa_client=ExaSearchClient(router=router, http_client=http_client),
            gemini_fallback=GeminiWebSearchClient(router=router, client=fake_gemini),
            router=router,
        )

        async def fake_http_get(url: str) -> tuple[str, str]:
            if "forbidden" in url:
                req = httpx.Request("GET", url)
                raise httpx.HTTPStatusError("403", request=req, response=httpx.Response(403, request=req))
            if "spa-blocked" in url or "exa-empty" in url:
                return "text/html", "<html><body><p>You need to enable JavaScript to run this app.</p></body></html>"
            return "text/html", f"<html><head><title>正常頁</title></head><body><article><p>{'完整正文內容測試。' * 30}</p></article></body></html>"

        async with Database(tmp_path / "tools_exa.db") as db:
            ext_store = ExternalKnowledgeStore(db)
            tools_with_key = create_web_and_daily_tools(
                external_store=ext_store,
                search_client=service,
                http_get_text=fake_http_get,
            )
            tools_without_key = create_web_and_daily_tools(
                external_store=ext_store,
                search_client=None,
                http_get_text=fake_http_get,
            )

            # 1. Prompt Cache 不變性：有無 search_client／EXA_API_KEY，web_search Schema 必須 100% 相同
            ws_spec_a = [t for t in tools_with_key if t.name == "web_search"][0].to_spec()
            ws_spec_b = [t for t in tools_without_key if t.name == "web_search"][0].to_spec()
            assert ws_spec_a == ws_spec_b
            props = ws_spec_a.parameters["properties"]
            assert set(props.keys()) == {"queries", "time_range", "topic", "save_note"}
            assert "query" not in props  # 舊參數不可污染 Schema
            assert props["topic"]["enum"] == ["general", "news"]  # 絕不含非法 tech

            registry = ToolRegistry(tools_with_key)
            ctx = ToolContext(character_id="kuro", session_id=1)

            # 2. HTTP 403 -> 自動切 Exa /contents，且必須抓 text + livecrawl="fallback"（絕不開 highlights）
            r_403 = await registry.execute(
                ToolCall(id="w1", name="read_webpage", arguments={"url": "https://example.com/forbidden"}),
                ctx,
            )
            assert r_403.is_error is False
            assert '"via_source": "exa_contents"' in r_403.output
            assert "SPA 真實標題" in r_403.output
            assert contents_payloads[-1]["livecrawl"] == "fallback"
            assert "text" in contents_payloads[-1]
            assert "highlights" not in contents_payloads[-1]

            # 3. Exa /contents 回空 -> 自動退回第三層 Gemini UrlContext
            r_third = await registry.execute(
                ToolCall(id="w2", name="read_webpage", arguments={"url": "https://example.com/exa-empty"}),
                ctx,
            )
            assert r_third.is_error is False
            assert '"via_source": "gemini_url_context"' in r_third.output
            assert "Gemini UrlContext 第三層摘要" in r_third.output

        await http_client.aclose()
    finally:
        await router.close()


def test_bounded_ttl_cache_lru_and_usage_api_exa_budget(tmp_path: Path) -> None:
    """驗證有界 LRU+TTL 快取淘汰、絕不快取空／錯誤結果，以及 /api/llm/usage/summary 附帶 exa_budget。"""
    cache = _BoundedTTLCache(max_size=2, ttl_seconds=60.0)
    ok_hit = RawSearchHit(title="T", url="https://t.example.com", highlights="H" * 220)
    ok_res = RawSearchResult(hits=(ok_hit,), status="ok", queries=("q1",))
    low_res = RawSearchResult(hits=(), status="low_quality", queries=("q0",))

    cache.set("k_low", low_res, now_monotonic=100.0)
    assert len(cache) == 0  # 不快取非 ok 或空結果

    cache.set("k1", ok_res, now_monotonic=100.0)
    cache.set("k2", ok_res, now_monotonic=101.0)
    assert cache.get("k1", now_monotonic=102.0) is not None  # k1 變最新
    cache.set("k3", ok_res, now_monotonic=103.0)  # 應淘汰 k2
    assert cache.get("k2", now_monotonic=104.0) is None
    assert cache.get("k1", now_monotonic=104.0) is not None
    assert cache.get("k1", now_monotonic=200.0) is None  # TTL 過期

    # 驗證 /api/llm/usage/summary 附帶 exa_budget 欄位
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        characters_dir=Path(__file__).resolve().parents[1] / "characters",
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        tts_enabled=False,
        enable_web_tools=True,
        enable_nas_tools=False,
        enable_youtube_tools=False,
        exa_monthly_budget_usd=9.0,
        exa_trend_monthly_budget_usd=2.5,
    )
    app = create_app(settings=settings, enable_dream_loop=False, enable_trend_loop=False)
    with TestClient(app) as client:
        resp = client.get("/api/llm/usage/summary?range=today")
        assert resp.status_code == 200
        body = resp.json()
        assert "exa_budget" in body
        assert body["exa_budget"]["monthly_limit_usd"] == pytest.approx(9.0)
        assert body["exa_budget"]["trend_limit_usd"] == pytest.approx(2.5)
        assert "resets_at_utc" in body["exa_budget"]
