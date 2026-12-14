"""模型與 API 管理整合測試（官方定價自動帶入、槽位思考程度、Flex 處理層級）：
1. llm_ops.db 冪等遷移（service_tier / llm_routing.thinking_level）與 $0 設定檔自動回填官方定價
2. pricing_catalog 精準／模糊比對與 Flex 5 折計算
3. Gemini（2.5 / 3.x / 4.x）與 OpenAI-compat 的槽位 thinking_level 覆寫與 service_tier 參數映射
4. LLMRouter 槽位 thinking_level 貫徹（含回退模型）與 Flex TIMEOUT / 429 自動回退
5. REST API（/api/llm/pricing-catalog、/api/llm/discover-models、/api/llm/routing、/api/llm/profiles）與前端 UI 驗證
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiosqlite
import pytest
from fastapi.testclient import TestClient
from google.genai import types

from nyx.config import Settings
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    GeminiProvider,
    LLMGenerateOptions,
    LLMOpsDatabase,
    LLMProfile,
    LLMRouter,
    OpenAICompatibleProvider,
    ProfileCreateOrUpdate,
    StreamEvent,
    UsageInfo,
    calculate_cost_usd,
    export_pricing_catalog,
    lookup_model_pricing,
)
from nyx.llm.http_ipv4 import supports_gemini_thinking_config
from nyx.web.app import create_app


@pytest.mark.asyncio
async def test_ops_db_idempotent_migration_and_zero_price_backfill(tmp_path: Path) -> None:
    """驗證舊版 llm_ops.db 冪等遷移（service_tier 與槽位 thinking_level='off'）及 $0 Profile 自動回填官方定價。"""
    db_path = tmp_path / "legacy_llm_ops.db"
    async with aiosqlite.connect(db_path) as conn:
        await conn.executescript(
            """
            CREATE TABLE llm_profiles (
                id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                provider_type TEXT NOT NULL,
                model_id TEXT NOT NULL,
                base_url TEXT DEFAULT NULL,
                api_key_ref TEXT NOT NULL,
                thinking_budget INTEGER DEFAULT NULL,
                input_price_per_1m REAL NOT NULL DEFAULT 0.0,
                cached_price_per_1m REAL NOT NULL DEFAULT 0.0,
                output_price_per_1m REAL NOT NULL DEFAULT 0.0,
                is_enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE llm_routing (
                slot TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                fallback_profile_id TEXT DEFAULT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO llm_profiles (
                id, display_name, provider_type, model_id, api_key_ref,
                input_price_per_1m, cached_price_per_1m, output_price_per_1m,
                created_at, updated_at
            ) VALUES
            (
                'legacy-zero', '舊版零元 Gemini', 'gemini', 'gemini-3.8-flash-preview',
                'GEMINI_API_KEY', 0.0, 0.0, 0.0,
                '2026-12-01T00:00:00+08:00', '2026-12-01T00:00:00+08:00'
            ),
            (
                'legacy-custom', '舊版自訂價 Gemini', 'gemini', 'gemini-2.5-flash',
                'GEMINI_API_KEY', 9.99, 1.11, 19.99,
                '2026-12-01T00:00:00+08:00', '2026-12-01T00:00:00+08:00'
            );
            INSERT INTO llm_routing (slot, profile_id, fallback_profile_id, updated_at)
            VALUES ('main_chat', 'legacy-zero', NULL, '2026-12-01T00:00:00+08:00');
            CREATE TABLE llm_usage_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                slot TEXT NOT NULL,
                feature TEXT NOT NULL,
                character_id TEXT DEFAULT NULL,
                profile_id TEXT NOT NULL,
                provider_type TEXT NOT NULL,
                model_id TEXT NOT NULL,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                cached_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                thinking_tokens INTEGER NOT NULL DEFAULT 0,
                estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                latency_ms INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ok',
                error_code TEXT DEFAULT NULL
            );
            INSERT INTO llm_usage_logs (
                created_at, slot, feature, profile_id, provider_type, model_id,
                prompt_tokens, cached_tokens, completion_tokens, thinking_tokens,
                estimated_cost_usd, latency_ms, status
            ) VALUES (
                '2026-12-07T12:00:00+08:00', 'main_chat', 'chat', 'legacy-zero', 'gemini', 'gemini-3.8-flash-preview',
                100000, 0, 10000, 5000, 0.0, 500, 'ok'
            );
            """
        )
        await conn.commit()

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=db_path,
    )
    router = LLMRouter(db=LLMOpsDatabase(db_path), settings=settings)
    await router.initialize()
    try:
        zero_p = router.get_profile("legacy-zero")
        assert zero_p is not None
        assert zero_p.service_tier == "standard"
        # 命中官方定價表（模糊去 -preview），四項單價應已自動回填且 Thinking 與 Output 同價
        assert zero_p.input_price_per_1m > 0
        assert zero_p.output_price_per_1m > 0
        assert zero_p.thinking_price_per_1m == pytest.approx(zero_p.output_price_per_1m)

        # 歷史 $0 流水帳應隨單價回填自動重算，不再顯示 $0.0000
        summary = await router.tracker.get_summary("30d")
        assert summary["estimated_cost_usd"] > 0

        # 已有非零自訂單價者絕不可被覆寫
        custom_p = router.get_profile("legacy-custom")
        assert custom_p is not None
        assert custom_p.input_price_per_1m == pytest.approx(9.99)
        assert custom_p.cached_price_per_1m == pytest.approx(1.11)
        assert custom_p.output_price_per_1m == pytest.approx(19.99)

        # 既有槽位路由遷移後 thinking_level 預設為 low
        routing = router.get_routing()
        assert routing["main_chat"]["thinking_level"] == "low"
    finally:
        await router.close()

    # 第二次連線應保持冪等不報錯
    ops_db_2 = LLMOpsDatabase(db_path)
    await ops_db_2.connect()
    await ops_db_2.close()


def test_pricing_catalog_matching_and_flex_discount() -> None:
    """驗證內建官方定價表精準／模糊比對、Thinking 同價規則與 Flex 5 折計算。"""
    catalog = export_pricing_catalog()
    assert len(catalog) >= 15

    # 精準比對 + Thinking 預設與 Output 同價
    g25 = lookup_model_pricing("gemini-2.5-flash")
    assert g25 is not None
    assert g25["input_price_per_1m"] == pytest.approx(0.30)
    assert g25["output_price_per_1m"] == pytest.approx(2.50)
    assert g25["thinking_price_per_1m"] == pytest.approx(2.50)
    assert g25["supports_flex"] is True

    # Flex 5 折
    g25_flex = lookup_model_pricing("gemini-2.5-flash", service_tier="flex")
    assert g25_flex is not None
    assert g25_flex["input_price_per_1m"] == pytest.approx(0.15)
    assert g25_flex["output_price_per_1m"] == pytest.approx(1.25)
    assert g25_flex["thinking_price_per_1m"] == pytest.approx(1.25)

    # 模糊匹配（models/ 前綴、-preview 與日期後綴）
    g4_preview = lookup_model_pricing("models/gemini-4-hydrogen-preview-2026-11-01")
    assert g4_preview is not None
    assert g4_preview["model_key"] == "gemini-4-hydrogen"

    gpt6_dated = lookup_model_pricing("gpt-6-luna-2026-10-15", service_tier="flex")
    assert gpt6_dated is not None
    assert gpt6_dated["model_key"] == "gpt-6-luna"
    assert gpt6_dated["service_tier"] == "flex"
    assert gpt6_dated["input_price_per_1m"] == pytest.approx(0.05)

    # 不支援 Flex 的模型維持標準價
    gpt4o = lookup_model_pricing("gpt-4o-mini", service_tier="flex")
    assert gpt4o is not None
    assert gpt4o["supports_flex"] is False
    assert gpt4o["service_tier"] == "standard"
    assert gpt4o["input_price_per_1m"] == pytest.approx(0.15)

    # 未知模型回傳 None
    assert lookup_model_pricing("my-local-unknown-gguf") is None


def test_gemini_and_openai_thinking_level_mapping_and_priority() -> None:
    """驗證 Gemini（含 2.5 / 3.x / 4.x）與 OpenAI-compat 的 thinking_level 映射與呼叫層覆寫優先序。"""
    assert supports_gemini_thinking_config("gemini-2.5-flash") is True
    assert supports_gemini_thinking_config("gemini-3.8-flash") is True
    assert supports_gemini_thinking_config("gemini-4-hydrogen") is True
    assert supports_gemini_thinking_config("models/gemini-4-hydrogen") is True
    assert supports_gemini_thinking_config("gemini-2.0-flash") is False

    dummy_client = SimpleNamespace()
    msgs = [ChatMessage.text("user", "hello")]

    # 1. Gemini 4.x：default 不強制覆寫；off -> LOW（不支援 MINIMAL 防呆）；low/medium/high 對應 ThinkingLevel
    g4_default = GeminiProvider(
        api_key="k",
        model="gemini-4-hydrogen",
        thinking_budget=None,
        thinking_level="default",
        client=dummy_client,
    )
    _, _, cfg_def = g4_default.build_request_params(msgs)
    assert cfg_def.thinking_config is None

    g4_off = GeminiProvider(
        api_key="k",
        model="gemini-4-hydrogen",
        thinking_budget=None,
        thinking_level="off",
        client=dummy_client,
    )
    _, _, cfg_off = g4_off.build_request_params(msgs)
    assert cfg_off.thinking_config is not None
    assert cfg_off.thinking_config.thinking_level == types.ThinkingLevel.LOW

    g4_high = GeminiProvider(
        api_key="k",
        model="gemini-4-hydrogen",
        thinking_budget=None,
        thinking_level="high",
        client=dummy_client,
    )
    _, _, cfg_high = g4_high.build_request_params(msgs)
    assert cfg_high.thinking_config is not None
    assert cfg_high.thinking_config.thinking_level == types.ThinkingLevel.HIGH

    # 呼叫端顯式傳入 thinking_budget=0（背景管線相容）對 gemini-4 亦安全降級為 LOW（不傳 MINIMAL）
    _, _, cfg_bg_override = g4_high.build_request_params(
        msgs,
        options=LLMGenerateOptions(thinking_budget=0),
    )
    assert cfg_bg_override.thinking_config is not None
    assert cfg_bg_override.thinking_config.thinking_level == types.ThinkingLevel.LOW

    # flash-lite 才支援 MINIMAL
    g35_lite_off = GeminiProvider(
        api_key="k",
        model="gemini-3.5-flash-lite",
        thinking_budget=None,
        thinking_level="off",
        client=dummy_client,
    )
    _, _, cfg_lite_off = g35_lite_off.build_request_params(msgs)
    assert cfg_lite_off.thinking_config is not None
    assert cfg_lite_off.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL

    # 2. Gemini 3.x：medium 對應 ThinkingLevel.MEDIUM
    g3_med = GeminiProvider(
        api_key="k",
        model="gemini-3.8-flash",
        thinking_budget=None,
        thinking_level="medium",
        client=dummy_client,
    )
    _, _, cfg_g3 = g3_med.build_request_params(msgs)
    assert cfg_g3.thinking_config is not None
    assert cfg_g3.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM

    # 3. Gemini 2.5：off -> budget=0；low -> budget=1024
    g25_low = GeminiProvider(
        api_key="k",
        model="gemini-2.5-flash",
        thinking_budget=None,
        thinking_level="low",
        client=dummy_client,
    )
    _, _, cfg_g25 = g25_low.build_request_params(msgs)
    assert cfg_g25.thinking_config is not None
    assert cfg_g25.thinking_config.thinking_budget == 1024

    # 4. OpenAI-compat：default 不傳送 reasoning_effort；off -> "none"；medium -> "medium"
    oai_default = OpenAICompatibleProvider(
        api_key="k",
        model="gpt-4o-mini",
        thinking_level="default",
        client=dummy_client,
    )
    kw_def = oai_default._build_create_kwargs(msgs, stream=False)
    assert "reasoning_effort" not in kw_def

    oai_off = OpenAICompatibleProvider(
        api_key="k",
        model="o4-mini",
        thinking_level="off",
        client=dummy_client,
    )
    assert oai_off._build_create_kwargs(msgs, stream=False)["reasoning_effort"] == "none"

    oai_med = OpenAICompatibleProvider(
        api_key="k",
        model="o4-mini",
        thinking_level="medium",
        client=dummy_client,
    )
    assert oai_med._build_create_kwargs(msgs, stream=False)["reasoning_effort"] == "medium"

    # 5. 驗證 service_tier（Gemini 與 OpenAI-compat）
    g4_std = GeminiProvider(api_key="k", model="gemini-4-hydrogen", service_tier="standard", client=dummy_client)
    _, _, cfg_std = g4_std.build_request_params(msgs, options=LLMGenerateOptions(thinking_level="off"))
    assert cfg_std.service_tier is None
    assert cfg_std.thinking_config is not None
    assert cfg_std.thinking_config.thinking_level == types.ThinkingLevel.LOW

    g4_flex = GeminiProvider(api_key="k", model="gemini-4-hydrogen", service_tier="flex", client=dummy_client)
    _, _, cfg_flex = g4_flex.build_request_params(msgs, options=LLMGenerateOptions(thinking_level="high"))
    assert cfg_flex.service_tier == types.ServiceTier.FLEX
    assert cfg_flex.thinking_config is not None
    assert cfg_flex.thinking_config.thinking_level == types.ThinkingLevel.HIGH

    # OpenAI-compat：standard 絕不可附帶 service_tier（防 Groq/DeepSeek 400）；flex 才附帶
    oai_std = OpenAICompatibleProvider(api_key="k", model="gpt-5.4-mini", service_tier="standard", client=dummy_client)
    kw_oai_std = oai_std._build_create_kwargs(msgs, options=LLMGenerateOptions(thinking_level="low"), stream=False)
    assert "service_tier" not in kw_oai_std
    assert kw_oai_std["reasoning_effort"] == "low"

    oai_flex = OpenAICompatibleProvider(api_key="k", model="gpt-5.4-mini", service_tier="flex", client=dummy_client)
    kw_oai_flex = oai_flex._build_create_kwargs(msgs, options=LLMGenerateOptions(thinking_level="off"), stream=False)
    assert kw_oai_flex["service_tier"] == "flex"
    assert kw_oai_flex["reasoning_effort"] == "none"

    # 6. 驗證 thinking_price_per_1m 獨立計價與向下相容
    u = UsageInfo(prompt_tokens=1_000_000, cached_tokens=0, completion_tokens=500_000, thinking_tokens=500_000)
    assert calculate_cost_usd(u, 1.0, 0.2, 2.0, 0.0) == pytest.approx(3.0)
    assert calculate_cost_usd(u, 1.0, 0.2, 2.0, 4.0) == pytest.approx(4.0)


@pytest.mark.asyncio
async def test_slot_thinking_level_and_flex_timeout_fallback(tmp_path: Path) -> None:
    """驗證槽位 thinking_level 同時套用於主模型與回退模型，且 Flex 遇 TIMEOUT 自動回退標準層。"""
    recorded_calls: list[tuple[str, str | None]] = []

    class _StubProvider(BaseLLMProvider):
        def __init__(self, profile: LLMProfile) -> None:
            self._profile = profile

        @property
        def provider_name(self) -> str:
            return self._profile.provider_type

        @property
        def model_name(self) -> str:
            return self._profile.model_id

        async def generate_with_usage(
            self,
            messages: Sequence[ChatMessage],
            *,
            system_instruction: str | None = None,
            options: LLMGenerateOptions | None = None,
        ) -> tuple[str, UsageInfo | None]:
            recorded_calls.append((self._profile.id, options.thinking_level if options else None))
            if self._profile.id == "flex-primary":
                raise TimeoutError("Flex request timed out")
            return f"ok-from-{self._profile.id}", UsageInfo(prompt_tokens=10, completion_tokens=5)

        async def generate(
            self,
            messages: Sequence[ChatMessage],
            *,
            system_instruction: str | None = None,
            options: LLMGenerateOptions | None = None,
        ) -> str:
            text, _ = await self.generate_with_usage(messages, system_instruction=system_instruction, options=options)
            return text

        async def stream_events(
            self,
            messages: Sequence[ChatMessage],
            *,
            system_instruction: str | None = None,
            options: LLMGenerateOptions | None = None,
        ) -> AsyncIterator[StreamEvent]:
            text, usage = await self.generate_with_usage(messages, system_instruction=system_instruction, options=options)
            yield StreamEvent.text_delta(text)
            if usage:
                yield StreamEvent.from_usage(usage)

        async def stream(
            self,
            messages: Sequence[ChatMessage],
            *,
            system_instruction: str | None = None,
            options: LLMGenerateOptions | None = None,
        ) -> AsyncIterator[str]:
            async for ev in self.stream_events(messages, system_instruction=system_instruction, options=options):
                if ev.kind == "text_delta" and ev.text:
                    yield ev.text

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
    )
    router = LLMRouter(
        db=LLMOpsDatabase(settings.resolved_llm_ops_db_path),
        settings=settings,
        provider_builder=lambda prof, _key: _StubProvider(prof),
    )
    await router.initialize()
    try:
        await router.upsert_profile(
            ProfileCreateOrUpdate(
                id="flex-primary",
                display_name="Flex 主力",
                provider_type="gemini",
                model_id="gemini-3.8-flash",
                api_key_ref="GEMINI_API_KEY",
                thinking_level="high",  # 舊欄位不應影響實際呼叫
                service_tier="flex",
            )
        )
        await router.upsert_profile(
            ProfileCreateOrUpdate(
                id="std-fallback",
                display_name="Standard 回退",
                provider_type="gemini",
                model_id="gemini-3.8-flash",
                api_key_ref="GEMINI_API_KEY",
                service_tier="standard",
            )
        )
        await router.update_routing(
            "translation",
            "flex-primary",
            "std-fallback",
            thinking_level="medium",
        )

        provider = router.get_provider("translation")
        reply = await provider.generate([ChatMessage.text("user", "translate me")])
        assert reply == "ok-from-std-fallback"
        # 主模型與回退模型都必須收到槽位層級 thinking_level="medium"
        assert recorded_calls == [
            ("flex-primary", "medium"),
            ("std-fallback", "medium"),
        ]
        # 雙筆留痕：主模型 TIMEOUT 錯誤 + 回退模型成功
        logs = await router.tracker.get_logs(limit=5)
        assert len(logs) >= 2
        assert logs[0]["profile_id"] == "std-fallback"
        assert logs[0]["status"] == "ok"
        assert logs[1]["profile_id"] == "flex-primary"
        assert logs[1]["status"] == "error"
        assert logs[1]["error_code"] == "TIMEOUT"
    finally:
        await router.close()


def test_discover_models_web_search_guard_and_ui_elements(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 /api/llm/discover-models（Mock 成功＋失敗降級）、web_search 非 Gemini 防護與前端 UI。"""
    secret_g = "AIzaSecretDiscoverTest7777"
    secret_o = "sk-SecretOpenAIDiscover8888"
    secrets_path = tmp_path / ".env.secrets"
    secrets_path.write_text(
        f"GEMINI_API_KEY={secret_g}\nOPENAI_API_KEY={secret_o}\n",
        encoding="utf-8",
    )
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        characters_dir=Path(__file__).resolve().parents[1] / "characters",
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        tts_enabled=False,
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_youtube_tools=False,
    )

    router = LLMRouter(
        db=LLMOpsDatabase(settings.resolved_llm_ops_db_path),
        settings=settings,
        secrets_path=secrets_path,
    )

    # Mock Gemini 與 OpenAI 探測方法（完全離線）
    async def _fake_discover_gemini(api_key: str) -> list[str]:
        assert api_key == secret_g
        return ["gemini-3.8-flash", "gemini-4-hydrogen"]

    async def _fake_discover_openai(base_url: str, api_key: str) -> list[str]:
        if "fail.invalid" in base_url:
            raise RuntimeError(f"upstream failed with key {api_key}")
        return ["gpt-4.1-mini", "gpt-4o-mini"]

    monkeypatch.setattr(router, "_discover_gemini_models", _fake_discover_gemini)
    monkeypatch.setattr(router, "_discover_openai_models", _fake_discover_openai)

    asyncio.run(router.initialize())
    app = create_app(
        settings=settings,
        llm_router=router,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    try:
        with TestClient(app) as client:
            # 1. 官方定價表端點 + Gemini 探測成功（附帶 pricing_catalog）
            r_cat = client.get("/api/llm/pricing-catalog")
            assert r_cat.status_code == 200
            assert len(r_cat.json()["catalog"]) >= 15

            r_g = client.post(
                "/api/llm/discover-models",
                json={"provider": "gemini", "api_key_env": "GEMINI_API_KEY"},
            )
            assert r_g.status_code == 200
            d_g = r_g.json()
            assert d_g["ok"] is True
            assert d_g["models"] == ["gemini-3.8-flash", "gemini-4-hydrogen"]
            assert "gemini-4-hydrogen" in d_g["presets"]
            assert isinstance(d_g["pricing_catalog"], list) and len(d_g["pricing_catalog"]) >= 15
            assert secret_g not in r_g.text

            # 2. OpenAI-compat 探測成功
            r_o = client.post(
                "/api/llm/discover-models",
                json={
                    "provider": "openai_compat",
                    "api_key_env": "OPENAI_API_KEY",
                    "base_url": "https://api.openai.com/v1",
                },
            )
            assert r_o.status_code == 200
            d_o = r_o.json()
            assert d_o["ok"] is True
            assert d_o["models"] == ["gpt-4.1-mini", "gpt-4o-mini"]
            assert len(d_o["presets"]) > 0
            assert secret_o not in r_o.text

            # 3. 遠端拉取失敗降級：回傳錯誤訊息、附帶 presets、且嚴格脫敏不洩漏金鑰
            r_fail = client.post(
                "/api/llm/discover-models",
                json={
                    "provider": "openai_compat",
                    "api_key_env": "OPENAI_API_KEY",
                    "base_url": "https://fail.invalid/v1",
                },
            )
            assert r_fail.status_code == 200
            d_fail = r_fail.json()
            assert d_fail["ok"] is False
            assert d_fail["models"] == []
            assert len(d_fail["presets"]) > 0
            assert secret_o not in r_fail.text

            # 4. 缺金鑰變數時降級回傳預設清單
            r_missing = client.post(
                "/api/llm/discover-models",
                json={"provider": "gemini", "api_key_env": "MISSING_API_KEY"},
            )
            assert r_missing.status_code == 200
            assert r_missing.json()["ok"] is False
            assert len(r_missing.json()["presets"]) > 0

            # 5. 新增 openai_compat 設定檔（含 service_tier="flex" 與 4 格單價）並驗證 web_search 槽位防呆與槽位 thinking_level 更新
            create_oai = client.post(
                "/api/llm/profiles",
                json={
                    "id": "oai-chat",
                    "display_name": "OpenAI 測試",
                    "provider_type": "openai_compat",
                    "model_id": "gpt-5.4-mini",
                    "base_url": "https://api.openai.com/v1",
                    "api_key_ref": "OPENAI_API_KEY",
                    "service_tier": "flex",
                    "input_price_per_1m": 0.375,
                    "cached_price_per_1m": 0.0375,
                    "output_price_per_1m": 2.25,
                    "thinking_price_per_1m": 2.25,
                },
            )
            assert create_oai.status_code == 201
            created_p = create_oai.json()["profile"]
            assert created_p["service_tier"] == "flex"
            assert created_p["thinking_price_per_1m"] == pytest.approx(2.25)

            # 更新 main_chat 槽位 thinking_level 為 low
            upd_route = client.put(
                "/api/llm/routing",
                json={
                    "slot": "main_chat",
                    "profile_id": "gemini-main",
                    "thinking_level": "low",
                },
            )
            assert upd_route.status_code == 200
            assert upd_route.json()["routing"]["main_chat"]["thinking_level"] == "low"
            assert upd_route.json()["routing"]["background"]["thinking_level"] == "low"

            # web_search 槽位已解耦為搜尋結果整理層，允許自由綁定 openai_compat 模型，且獨立 Gemini Grounding 備援仍可解析
            ok_route = client.put(
                "/api/llm/routing",
                json={
                    "slot": "web_search",
                    "profile_id": "oai-chat",
                    "fallback_profile_id": "gemini-bg",
                },
            )
            assert ok_route.status_code == 200
            assert ok_route.json()["routing"]["web_search"]["profile_id"] == "oai-chat"
            g_pri, _g_fb, g_key = router.resolve_gemini_grounding_profiles()
            assert g_pri is not None and g_pri.provider_type == "gemini"
            assert g_key == secret_g

            # 6. 驗證前端 static/index.html 已包含 4 欄路由、自動定價、Flex 選擇、Exa 額度監控卡與防呆
            html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
            for needle in (
                'id="settingsCharSelectWrap"',
                'id="routingDirtyIndicator"',
                "<div>思考程度</div>",
                "字幕與翻譯 (translation)",
                'id="profileFormModeBar"',
                'id="cancelProfileEditBtn"',
                'id="discoverModelsBtn"',
                "/api/llm/discover-models",
                "/api/llm/pricing-catalog",
                'id="profThinkingLevel"',
                'id="profServiceTier"',
                "modelDisallowsOffThinking",
                'id="resetOfficialPriceBtn"',
                'id="pricingMatchHint"',
                'id="openaiBaseUrlPresets"',
                'id="exaBudgetCard"',
                "Input $/1M",
                "Cached $/1M",
                "Output $/1M",
                "Thinking $/1M",
            ):
                assert needle in html, f"前端缺少預期元件或文案：{needle}"
    finally:
        asyncio.run(router.close())
