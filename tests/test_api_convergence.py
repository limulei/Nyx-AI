"""Step 2 驗收測試（C 項）：Live2D / TTS / Tool / AgentHost-Bridge 規範收斂與 REST 端點。"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import threading
import urllib.request
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.agent import (
    AgentHost,
    BaseWorkerBridge,
    DisabledWorkerBridge,
    HerdrBridgeClient,
    list_worker_engine_specs,
)
from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core.chat_service import ChatService
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    LLMGenerateOptions,
    LLMOpsDatabase,
    LLMProfile,
    LLMRouter,
    StreamEvent,
    ToolCall,
    UsageInfo,
)
from nyx.memory import Database, MediaStore, SessionStore
from nyx.tools import ToolContext, ToolDefinition, ToolHandlerResult, ToolRegistry
from nyx.tts import BaseTTSProvider, DisabledTTSProvider, TTSClient
from nyx.web.app import create_app


class _SimpleEchoProvider(BaseLLMProvider):
    """離線測試用簡易 Provider，支援記錄收到的工具提示並驗證不入庫。"""

    def __init__(self, *, trigger_tool: str | None = None) -> None:
        self._trigger_tool = trigger_tool
        self.seen_messages: list[list[ChatMessage]] = []
        self._round = 0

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
        return "mock reply"

    async def generate_with_usage(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> tuple[str, UsageInfo | None]:
        return "mock reply", UsageInfo(50, 10, 20, 0)

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.seen_messages.append(list(messages))
        self._round += 1
        if self._trigger_tool and self._round == 1:
            yield StreamEvent.from_tool_call(
                ToolCall(id="call_1", name=self._trigger_tool, arguments={})
            )
            yield StreamEvent.from_usage(UsageInfo(60, 0, 15, 0))
            return
        yield StreamEvent.text_delta("[EMO:neutral] 這是用角色口吻講出來的回覆。")
        yield StreamEvent.from_usage(UsageInfo(80, 20, 25, 0))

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


def _build_test_settings(tmp_path: Path, *, characters_dir: Path | None = None) -> Settings:
    secrets_path = tmp_path / ".env.secrets"
    secrets_path.write_text("GEMINI_API_KEY=AIzaDummySecretKey0001\n", encoding="utf-8")
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        characters_dir=characters_dir or (Path(__file__).resolve().parents[1] / "characters"),
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        tts_enabled=False,
        agent_bridge_url="",
        enable_web_tools=False,
        enable_nas_tools=False,
    )


def test_live2d_schema_version_and_graceful_degradation(tmp_path: Path) -> None:
    """驗證 emotion-profile 含 schema_version=1.0、renderer=live2d，且無 [live2d] 角色卡優雅降級。"""
    char_dir = tmp_path / "characters"
    char_dir.mkdir()
    (char_dir / "plain.toml").write_text(
        """
character_id = "plain"
name = "純文字角色"
tagline = "沒有 Live2D 的測試角色"
persona = "你是測試角色，請用繁體中文回覆。"
speaking_rules = ["使用自然流暢的繁體中文。"]

[emotion]
enabled = true
allowed_tags = ["NEUTRAL", "HAPPY"]
rule = "每則回覆開頭加上 [EMO:NEUTRAL]。"

[[few_shot_examples]]
user = "早安"
assistant = "[EMO:NEUTRAL] 早安呀。"
""",
        encoding="utf-8",
    )

    settings = _build_test_settings(tmp_path, characters_dir=char_dir)
    app = create_app(
        settings=settings,
        provider=_SimpleEchoProvider(),
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    with TestClient(app) as client:
        resp = client.get("/api/characters/plain/emotion-profile")
        assert resp.status_code == 200
        data = resp.json()
        assert data["schema_version"] == "1.0"
        assert data["renderer"] == "live2d"
        assert data["live2d_enabled"] is False
        assert data["live2d"]["enabled"] is False


def test_tts_provider_disabled_and_status_contains_provider(tmp_path: Path) -> None:
    """驗證 BaseTTSProvider / DisabledTTSProvider 與 /api/tts/status 的 provider 欄位。"""
    assert issubclass(TTSClient, BaseTTSProvider)
    assert issubclass(DisabledTTSProvider, BaseTTSProvider)

    settings = _build_test_settings(tmp_path)
    app = create_app(
        settings=settings,
        provider=_SimpleEchoProvider(),
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    with TestClient(app) as client:
        resp = client.get("/api/tts/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["provider"] == "disabled"
        assert body["enabled"] is False
        assert body["online"] is False


@pytest.mark.asyncio
async def test_tool_required_binaries_and_prompt_hint_not_persisted(tmp_path: Path) -> None:
    """驗證缺漏 required_binaries 自動停用，且 prompt_hint 僅當輪防 OOC 不寫入 chat_messages。"""
    missing_tool = ToolDefinition(
        name="needs_missing_bin",
        description="需要不存在的系統執行檔",
        handler=lambda args, ctx: ToolHandlerResult(ok=True, data={"ok": True}),
        required_binaries=("definitely_nonexistent_binary_xyz_9999",),
    )
    hint_secret_phrase = "INTERNAL_OOC_GUARD_HINT_NEVER_SAVE_TO_DB"
    hint_tool = ToolDefinition(
        name="weather_hint",
        description="回傳天氣並附帶防 OOC 提示",
        handler=lambda args, ctx: ToolHandlerResult(
            ok=True,
            data={"temp_c": 24},
            prompt_hint=hint_secret_phrase,
        ),
    )
    reg = ToolRegistry([missing_tool, hint_tool])

    # 缺漏依賴的工具不出現在 list_specs()，但會出現在 list_capabilities() 標記 available=False
    spec_names = {spec.name for spec in reg.list_specs()}
    assert "needs_missing_bin" not in spec_names
    assert "weather_hint" in spec_names

    caps = {item["name"]: item for item in reg.list_capabilities()}
    assert caps["needs_missing_bin"]["available"] is False
    assert caps["needs_missing_bin"]["missing_reason"]
    assert caps["weather_hint"]["available"] is True

    # 驗證 prompt_hint 只傳給當輪 LLM，絕不寫入 chat_messages
    db = Database(tmp_path / "nyx.db")
    await db.connect()
    try:
        char_registry = load_characters(Path(__file__).resolve().parents[1] / "characters")
        provider = _SimpleEchoProvider(trigger_tool="weather_hint")
        chat_service = ChatService(
            registry=char_registry,
            session_store=SessionStore(db),
            media_store=MediaStore(tmp_path / "media"),
            provider=provider,
            tool_registry=reg,
        )
        chunks = [ch async for ch in chat_service.stream_turn("kuro", "今天天氣如何？")]
        assert chunks
        # 第二輪送給 LLM 的訊息應包含防 OOC prompt_hint
        assert len(provider.seen_messages) == 2
        second_round_tool_texts = [
            m.text_content for m in provider.seen_messages[1] if m.role == "tool"
        ]
        assert any(hint_secret_phrase in txt for txt in second_round_tool_texts)

        # chat_messages 資料庫中絕不可出現 prompt_hint
        cur = await db.connection.execute("SELECT content FROM chat_messages")
        rows = await cur.fetchall()
        all_saved = "\n".join(str(r["content"]) for r in rows)
        assert hint_secret_phrase not in all_saved
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_agent_host_disabled_bridge_and_herdr_protocol_header(tmp_path: Path) -> None:
    """驗證未設定 AGENT_BRIDGE_URL 自動啟用 DisabledWorkerBridge，且 Herdr Bridge 附帶協定標頭與 engines。"""
    assert issubclass(HerdrBridgeClient, BaseWorkerBridge)
    assert issubclass(DisabledWorkerBridge, BaseWorkerBridge)
    engine_ids = {spec.id for spec in list_worker_engine_specs()}
    assert {"codex", "pi", "agy"} <= engine_ids

    host = AgentHost(db_path=tmp_path / "agent.db", bridge_url="")
    await host.start()
    try:
        assert isinstance(host._bridge, DisabledWorkerBridge)
        health = await host._bridge.check_health()
        assert health.ok is False
        assert health.herdr_alive is False
    finally:
        await host.close()

    # 啟動本機臨時 HerdrBridgeServer 驗證 X-Bridge-Protocol-Version 與 /health engines
    bridge_path = Path(__file__).resolve().parents[1] / "deploy" / "nas" / "herdr_bridge.py"
    spec = importlib.util.spec_from_file_location("nyx_herdr_bridge_conv", bridge_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["nyx_herdr_bridge_conv"] = mod
    spec.loader.exec_module(mod)

    class _StubAdapter:
        supported_engines = ("codex", "pi")

        def health(self) -> dict[str, Any]:
            return {
                "ok": True,
                "herdr_version": "0.9.5",
                "herdr_alive": True,
                "supported_engines": ["codex", "pi"],
            }

    cfg = mod.BridgeConfig(bind_host="127.0.0.1", port=0, token="dummy-token-123456")
    srv = mod.create_bridge_server(cfg, adapter=_StubAdapter())
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}/health"
        with urllib.request.urlopen(url, timeout=3) as resp:
            assert resp.headers.get("X-Bridge-Protocol-Version") == "1.0"
            payload = json.loads(resp.read().decode("utf-8"))
            assert payload["protocol_version"] == "1.0"
            assert payload["engines"] == ["codex", "pi"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_rest_capabilities_and_llm_ops_endpoints_with_error_envelope(tmp_path: Path) -> None:
    """驗證 /api/capabilities 與 /api/llm/* 全套端點、零明文金鑰與 409 標準錯誤信封。"""
    settings = _build_test_settings(tmp_path)

    def _mock_builder(profile: LLMProfile, api_key: str) -> BaseLLMProvider:
        return _SimpleEchoProvider()

    router = LLMRouter(
        db=LLMOpsDatabase(settings.resolved_llm_ops_db_path),
        settings=settings,
        secrets_path=tmp_path / ".env.secrets",
        provider_builder=_mock_builder,
    )

    app = create_app(
        settings=settings,
        provider=_SimpleEchoProvider(),
        llm_router=router,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    import asyncio

    asyncio.run(router.initialize())
    try:
        with TestClient(app) as client:
            # 1. GET /api/capabilities
            caps = client.get("/api/capabilities")
            assert caps.status_code == 200
            cap_data = caps.json()
            assert cap_data["api_version"] == "1.0"
            assert "main_chat" in cap_data["llm_slots"]
            assert cap_data["live2d"]["schema_version"] == "1.0"
            assert cap_data["tts"]["provider"] == "disabled"
            assert cap_data["agent_host"]["bridge"] == "disabled"
            assert cap_data["agent_host"]["enabled"] is False

            # 2. GET /api/llm/keys（絕不含明文）
            keys_resp = client.get("/api/llm/keys")
            assert keys_resp.status_code == 200
            assert "AIzaDummySecretKey0001" not in keys_resp.text
            assert any(k["name"] == "GEMINI_API_KEY" and k["masked"] == "****0001" for k in keys_resp.json()["keys"])

            # 3. 刪除綁定中的 Profile 回傳 409 + PROFILE_IN_USE 標準信封
            del_bound = client.delete("/api/llm/profiles/gemini-main")
            assert del_bound.status_code == 409
            assert del_bound.json()["error"]["code"] == "PROFILE_IN_USE"

            # 4. POST / PATCH / TEST / PUT routing / DELETE
            create_resp = client.post(
                "/api/llm/profiles",
                json={
                    "id": "custom-translate",
                    "display_name": "翻譯測試模型",
                    "provider_type": "openai_compat",
                    "model_id": "llama-3.3-70b",
                    "base_url": "https://api.example.com/v1",
                    "api_key_ref": "GEMINI_API_KEY",
                    "input_price_per_1m": 0.5,
                    "output_price_per_1m": 1.5,
                },
            )
            assert create_resp.status_code == 201

            patch_resp = client.patch(
                "/api/llm/profiles/custom-translate",
                json={"display_name": "翻譯測試模型 v2", "output_price_per_1m": 2.0},
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["profile"]["display_name"] == "翻譯測試模型 v2"

            test_resp = client.post("/api/llm/profiles/custom-translate/test")
            assert test_resp.status_code == 200
            assert test_resp.json()["ok"] is True

            route_resp = client.put(
                "/api/llm/routing",
                json={"slot": "translation", "profile_id": "custom-translate"},
            )
            assert route_resp.status_code == 200
            assert route_resp.json()["routing"]["translation"]["profile_id"] == "custom-translate"

            # 改回 gemini-bg 後即可刪除 custom-translate
            client.put(
                "/api/llm/routing",
                json={"slot": "translation", "profile_id": "gemini-bg"},
            )
            del_ok = client.delete("/api/llm/profiles/custom-translate")
            assert del_ok.status_code == 200

            # 5. usage summary & logs
            sum_resp = client.get("/api/llm/usage/summary?range=today")
            assert sum_resp.status_code == 200
            assert "total_tokens" in sum_resp.json()

            logs_resp = client.get("/api/llm/usage/logs?limit=10")
            assert logs_resp.status_code == 200
            assert isinstance(logs_resp.json()["logs"], list)
    finally:
        asyncio.run(router.close())


def test_frontend_ops_subtabs_and_opensource_hygiene() -> None:
    """驗證前端三個新設定子分頁 DOM 結構與開源設定範本衛生（無個人 IP／無真實金鑰）。"""
    root = Path(__file__).resolve().parents[1]
    html = (root / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-stab="usage"' in html
    assert 'data-stab="llm"' in html
    assert 'data-stab="capabilities"' in html
    assert 'id="stab-usage"' in html
    assert 'id="stab-llm"' in html
    assert 'id="stab-capabilities"' in html
    assert "/api/llm/usage/summary" in html
    assert "/api/llm/routing" in html
    assert "/api/capabilities" in html

    env_example = (root / ".env.example").read_text(encoding="utf-8")
    assert not re.search(r"\b100\.\d+\.\d+\.\d+\b", env_example)
    assert "nyxuser" not in env_example
    assert "LLM_OPS_DB_PATH=data/llm_ops.db" in env_example

    secrets_example = (root / ".env.secrets.example").read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=" in secrets_example
    assert "OPENAI_API_KEY=" in secrets_example
    assert "AGENT_BRIDGE_TOKEN=" in secrets_example
