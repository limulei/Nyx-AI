"""Step 1 驗收測試（A、B 項）：獨立 llm_ops.db、金鑰安全、Token 計量與原子熱切換。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nyx.config import Settings
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    GeminiProvider,
    LLMGenerateOptions,
    LLMOpsDatabase,
    LLMProfile,
    LLMProviderError,
    LLMRouter,
    OpenAICompatibleProvider,
    ProfileCreateOrUpdate,
    ProfileInUseError,
    StreamEvent,
    UsageInfo,
    calculate_cost_usd,
    use_usage_context,
)


class _MockClosableProvider(BaseLLMProvider):
    """可模擬延遲串流、404/429 錯誤與追蹤連線關閉狀態的離線 Mock Provider。"""

    def __init__(
        self,
        *,
        name: str,
        model_id: str,
        usage: UsageInfo | None = None,
        reply_text: str = "ok",
        stream_chunks: list[str] | None = None,
        fail_with: Exception | None = None,
        gate_event: asyncio.Event | None = None,
        started_event: asyncio.Event | None = None,
    ) -> None:
        self._name = name
        self._model_id = model_id
        self._usage = usage or UsageInfo(
            prompt_tokens=100,
            cached_tokens=20,
            completion_tokens=40,
            thinking_tokens=10,
        )
        self._reply_text = reply_text
        self._stream_chunks = stream_chunks or [reply_text]
        self._fail_with = fail_with
        self._gate_event = gate_event
        self._started_event = started_event
        self.closed: bool = False
        self.calls: int = 0

    @property
    def provider_name(self) -> str:
        return self._name

    @property
    def model_name(self) -> str:
        return self._model_id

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
        if self._fail_with is not None:
            raise self._fail_with
        return self._reply_text, self._usage

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.calls += 1
        if self._fail_with is not None:
            raise self._fail_with
        if self._started_event is not None:
            self._started_event.set()
        for idx, chunk in enumerate(self._stream_chunks):
            if idx == 1 and self._gate_event is not None:
                await self._gate_event.wait()
            yield StreamEvent.text_delta(chunk)
        yield StreamEvent.from_usage(self._usage)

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

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_ops_db_wal_foreign_keys_and_seed_defaults(tmp_path: Path) -> None:
    """驗證 llm_ops.db 獨立建立（WAL + foreign_keys=ON）且空庫自動匯入 .env 預設設定。"""
    db_path = tmp_path / "llm_ops.db"
    secrets_path = tmp_path / ".env.secrets"
    secrets_path.write_text("GEMINI_API_KEY=AIzaSecretTestKey1234\n", encoding="utf-8")

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=db_path,
        llm_provider="gemini",
        gemini_model="gemini-3.8-flash",
        gemini_bg_model="gemini-3.5-flash-lite",
    )
    db = LLMOpsDatabase(db_path)
    built: dict[str, _MockClosableProvider] = {}

    def _builder(profile: LLMProfile, api_key: str) -> BaseLLMProvider:
        inst = _MockClosableProvider(name=profile.provider_type, model_id=profile.model_id)
        built[profile.id] = inst
        return inst

    router = LLMRouter(
        db=db,
        settings=settings,
        secrets_path=secrets_path,
        provider_builder=_builder,
    )
    await router.initialize()

    try:
        # 驗證 WAL 與 foreign_keys=ON
        cur = await db.connection.execute("PRAGMA journal_mode;")
        journal_mode = (await cur.fetchone())[0]
        assert str(journal_mode).lower() == "wal"

        cur_fk = await db.connection.execute("PRAGMA foreign_keys;")
        assert int((await cur_fk.fetchone())[0]) == 1

        # 獨立檔案，不建立 nyx.db 或 agent.db
        assert db_path.is_file()
        assert not (tmp_path / "nyx.db").exists()
        assert not (tmp_path / "agent.db").exists()

        # 驗證預設 Profile 與 5 槽位路由
        profiles = router.list_profiles()
        ids = {p["id"] for p in profiles}
        assert {"gemini-main", "gemini-bg"} <= ids
        routing = router.get_routing()
        assert routing["main_chat"]["profile_id"] == "gemini-main"
        assert routing["background"]["profile_id"] == "gemini-bg"
        assert routing["background"]["fallback_profile_id"] == "gemini-main"

        # 刪除綁定中的 Profile 必須拋出 ProfileInUseError (409)
        with pytest.raises(ProfileInUseError) as exc_info:
            await router.delete_profile("gemini-main")
        assert exc_info.value.code == "PROFILE_IN_USE"
        assert exc_info.value.status_code == 409
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_secrets_live_reload_and_zero_plaintext_leak(tmp_path: Path) -> None:
    """驗證即時讀取 .env.secrets（免重啟生效）且列表／設定檔絕不出現明文金鑰。"""
    db_path = tmp_path / "llm_ops.db"
    secrets_path = tmp_path / ".env.secrets"
    secret_a = "AIzaSuperSecretKey9876"
    secret_b = "gsk_GroqLiveAddedKey5432"
    secrets_path.write_text(f"GEMINI_API_KEY={secret_a}\nAGENT_BRIDGE_TOKEN=bridge-tok\n", encoding="utf-8")

    settings = Settings(_env_file=None, project_root=tmp_path, llm_ops_db_path=db_path)  # type: ignore[call-arg]
    router = LLMRouter(
        db=LLMOpsDatabase(db_path),
        settings=settings,
        secrets_path=secrets_path,
        provider_builder=lambda p, k: _MockClosableProvider(name=p.provider_type, model_id=p.model_id),
    )
    await router.initialize()

    try:
        keys_before = {item["name"]: item for item in router.list_available_key_refs()}
        assert "AGENT_BRIDGE_TOKEN" not in keys_before
        assert keys_before["GEMINI_API_KEY"]["configured"] is True
        assert keys_before["GEMINI_API_KEY"]["masked"] == "****9876"
        assert secret_a not in str(keys_before)

        # 不重啟 router，直接於 .env.secrets 新增 GROQ_API_KEY，應立即生效
        secrets_path.write_text(
            f"GEMINI_API_KEY={secret_a}\nGROQ_API_KEY={secret_b}\n",
            encoding="utf-8",
        )
        keys_after = {item["name"]: item for item in router.list_available_key_refs()}
        assert "GROQ_API_KEY" in keys_after
        assert keys_after["GROQ_API_KEY"]["configured"] is True
        assert keys_after["GROQ_API_KEY"]["masked"] == "****5432"
        assert secret_b not in str(keys_after)
        assert router.resolve_api_key("GROQ_API_KEY") == secret_b
    finally:
        await router.close()


def test_calculate_cost_usd_precision() -> None:
    """驗證未快取輸入、快取輸入與輸出＋思考 Token 費用計算精準無誤。"""
    usage = UsageInfo(
        prompt_tokens=1_000_000,
        cached_tokens=400_000,
        completion_tokens=200_000,
        thinking_tokens=100_000,
    )
    # uncached = 600k * $0.50 + cached = 400k * $0.10 + output+thinking = 300k * $2.00
    # = 0.30 + 0.04 + 0.60 = 0.94 USD
    cost = calculate_cost_usd(usage, 0.50, 0.10, 2.00)
    assert cost == pytest.approx(0.94, rel=1e-6)


@pytest.mark.asyncio
async def test_gemini_and_openai_providers_extract_usage_both_modes() -> None:
    """驗證 GeminiProvider 與 OpenAICompatibleProvider 於非串流與串流皆正確提取 4 類 Token。"""
    # 1. Mock Gemini
    gemini_meta = SimpleNamespace(
        prompt_token_count=120,
        cached_content_token_count=40,
        candidates_token_count=35,
        thoughts_token_count=15,
    )

    class _FakeGeminiModels:
        async def generate_content(self, **kwargs: Any) -> Any:
            return SimpleNamespace(text="hello gemini", usage_metadata=gemini_meta)

        async def generate_content_stream(self, **kwargs: Any) -> AsyncIterator[Any]:
            async def _gen() -> AsyncIterator[Any]:
                yield SimpleNamespace(text="hel", usage_metadata=None)
                yield SimpleNamespace(text="lo", usage_metadata=gemini_meta)

            return _gen()

    g_provider = GeminiProvider(
        api_key="fake",
        model="gemini-3.8-flash",
        client=SimpleNamespace(aio=SimpleNamespace(models=_FakeGeminiModels())),
    )
    text, usage = await g_provider.generate_with_usage([ChatMessage.text("user", "hi")])
    assert text == "hello gemini"
    assert usage == UsageInfo(120, 40, 35, 15)

    g_events = [ev async for ev in g_provider.stream_events([ChatMessage.text("user", "hi")])]
    usage_events = [ev for ev in g_events if ev.kind == "usage"]
    assert len(usage_events) == 1
    assert usage_events[0].usage == UsageInfo(120, 40, 35, 15)

    # 2. Mock OpenAI-compatible
    captured_stream_kwargs: dict[str, Any] = {}
    oai_usage = SimpleNamespace(
        prompt_tokens=200,
        completion_tokens=60,
        prompt_tokens_details=SimpleNamespace(cached_tokens=50),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=25),
    )

    class _FakeOAICompletions:
        async def create(self, **kwargs: Any) -> Any:
            if kwargs.get("stream"):
                captured_stream_kwargs.update(kwargs)

                async def _gen() -> AsyncIterator[Any]:
                    yield SimpleNamespace(
                        choices=[SimpleNamespace(delta=SimpleNamespace(content="hi ", tool_calls=None))],
                        usage=None,
                    )
                    yield SimpleNamespace(
                        choices=[],
                        usage=oai_usage,
                    )

                return _gen()
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="hello oai"))],
                usage=oai_usage,
            )

    o_provider = OpenAICompatibleProvider(
        api_key="fake",
        model="gpt-4o-mini",
        client=SimpleNamespace(chat=SimpleNamespace(completions=_FakeOAICompletions())),
    )
    o_text, o_u = await o_provider.generate_with_usage([ChatMessage.text("user", "hi")])
    assert o_text == "hello oai"
    assert o_u == UsageInfo(200, 50, 60, 25)

    o_events = [ev async for ev in o_provider.stream_events([ChatMessage.text("user", "hi")])]
    assert captured_stream_kwargs.get("stream_options") == {"include_usage": True}
    o_usage_events = [ev for ev in o_events if ev.kind == "usage"]
    assert len(o_usage_events) == 1
    assert o_usage_events[0].usage == UsageInfo(200, 50, 60, 25)


@pytest.mark.asyncio
async def test_hot_reload_atomic_swap_safe_close_and_fallback(tmp_path: Path) -> None:
    """驗證原子熱切換不中斷進行中串流、釋放舊連線、UsageContext 分組彙總與 404/429 自動回退。"""
    db_path = tmp_path / "llm_ops.db"
    secrets_path = tmp_path / ".env.secrets"
    secrets_path.write_text("GEMINI_API_KEY=key-1\nGROQ_API_KEY=key-2\n", encoding="utf-8")

    settings = Settings(_env_file=None, project_root=tmp_path, llm_ops_db_path=db_path)  # type: ignore[call-arg]
    gate = asyncio.Event()
    started = asyncio.Event()
    instances: dict[str, list[_MockClosableProvider]] = {}

    def _builder(profile: LLMProfile, api_key: str) -> BaseLLMProvider:
        if profile.id == "gemini-main":
            inst = _MockClosableProvider(
                name="gemini",
                model_id=profile.model_id,
                stream_chunks=["第一段", "第二段"],
                gate_event=gate,
                started_event=started,
                usage=UsageInfo(1000, 500, 200, 50),
            )
        elif profile.id == "flaky-429":
            inst = _MockClosableProvider(
                name="openai_compat",
                model_id=profile.model_id,
                fail_with=LLMProviderError("HTTP 429 rate limit exceeded"),
            )
        else:
            inst = _MockClosableProvider(
                name=profile.provider_type,
                model_id=profile.model_id,
                reply_text=f"from:{profile.id}",
                usage=UsageInfo(500, 100, 100, 0),
            )
        instances.setdefault(profile.id, []).append(inst)
        return inst

    router = LLMRouter(
        db=LLMOpsDatabase(db_path),
        settings=settings,
        secrets_path=secrets_path,
        provider_builder=_builder,
    )
    await router.initialize()

    try:
        # 1. 新增兩個模型並設定單價
        await router.upsert_profile(
            ProfileCreateOrUpdate(
                id="groq-fast",
                display_name="Groq Fast",
                provider_type="openai_compat",
                model_id="llama-3.3-70b",
                base_url="https://api.groq.com/openai/v1",
                api_key_ref="GROQ_API_KEY",
                input_price_per_1m=1.0,
                cached_price_per_1m=0.2,
                output_price_per_1m=2.0,
            )
        )
        await router.upsert_profile(
            ProfileCreateOrUpdate(
                id="flaky-429",
                display_name="Flaky 429",
                provider_type="openai_compat",
                model_id="flaky-model",
                base_url="https://api.example.com/v1",
                api_key_ref="GROQ_API_KEY",
            )
        )

        # 2. 開始一條進行中的 main_chat 串流，中途熱切換 main_chat -> groq-fast
        main_proxy = router.get_provider("main_chat")
        old_main_inst = instances["gemini-main"][-1]

        async def _consume_stream() -> list[str]:
            out: list[str] = []
            with use_usage_context(slot="main_chat", feature="chat", character_id="kuro"):
                async for ev in main_proxy.stream_events([ChatMessage.text("user", "hi")]):
                    # 內部 usage 事件不應外洩到上層
                    assert ev.kind != "usage"
                    if ev.kind == "text_delta":
                        out.append(ev.text)
            return out

        stream_task = asyncio.create_task(_consume_stream())
        await started.wait()

        # 中途修改 gemini-main 模型名稱以強制淘汰舊實例，並把 main_chat 路由熱切換至 groq-fast
        await router.upsert_profile(
            ProfileCreateOrUpdate(
                id="gemini-main",
                display_name="Gemini Main v2",
                provider_type="gemini",
                model_id="gemini-3.8-flash-v2",
                api_key_ref="GEMINI_API_KEY",
            )
        )
        await router.update_routing("main_chat", "groq-fast")

        # 進行中的串流尚未結束 -> 舊實例不可提早關閉
        assert old_main_inst.closed is False

        # 下一次呼叫已立即切到新模型 groq-fast
        with use_usage_context(slot="main_chat", feature="translation"):
            new_reply = await main_proxy.generate([ChatMessage.text("user", "translate")])
        assert new_reply == "from:groq-fast"

        # 放行舊串流並確認完整收完，且結束後舊實例自動關閉釋放連線
        gate.set()
        chunks = await stream_task
        assert chunks == ["第一段", "第二段"]
        assert old_main_inst.closed is True

        # 3. 驗證 429 自動回退至 fallback_profile_id
        await router.update_routing("background", "flaky-429", fallback_profile_id="groq-fast")
        bg_proxy = router.get_provider("background")
        with use_usage_context(slot="background", feature="diary", character_id="kuro"):
            fb_reply = await bg_proxy.generate([ChatMessage.text("user", "write diary")])
        assert fb_reply == "from:groq-fast"

        # 4. 驗證 usage/summary 分組加總與錯誤紀錄
        summary = await router.tracker.get_summary("today")
        assert summary["total_calls"] == 4  # chat(ok) + translation(ok) + diary(429 err) + diary(fallback ok)
        assert summary["error_calls"] == 1
        feat_map = {item["feature"]: item for item in summary["by_feature"]}
        assert feat_map["chat"]["prompt_tokens"] == 1000
        assert feat_map["chat"]["cached_tokens"] == 500
        assert feat_map["translation"]["calls"] == 1
        assert feat_map["diary"]["errors"] == 1
        assert feat_map["diary"]["calls"] == 2
    finally:
        await router.close()
