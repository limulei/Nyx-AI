"""Host Ops Bridge 與 Genie-TTS 容器生命週期控制自動化驗收測試。"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from nyx.config import Settings
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ChatMessage, StreamEvent
from nyx.ops.client import OpsBridgeClient
from nyx.tts.base import BaseTTSProvider
from nyx.tts.client import TTSHealthStatus, TTSSynthesisRequest, TTSSynthesisResult
from nyx.tts.lifecycle import OpsBridgeTTSLifecycleController
from nyx.web.app import create_app


# ---------------------------------------------------------------------------
# 動態載入 deploy/nas/ops_bridge.py（純標準庫主機端服務）
# ---------------------------------------------------------------------------
_OPS_BRIDGE_PATH = Path(__file__).resolve().parents[1] / "deploy" / "nas" / "ops_bridge.py"
_spec = importlib.util.spec_from_file_location("nyx_ops_bridge_mod", _OPS_BRIDGE_PATH)
assert _spec is not None and _spec.loader is not None
ops_bridge_mod = importlib.util.module_from_spec(_spec)
sys.modules["nyx_ops_bridge_mod"] = ops_bridge_mod
_spec.loader.exec_module(ops_bridge_mod)


class _FakeDockerExecutor:
    """供測試使用的記憶體 Docker 模擬執行器。"""

    def __init__(self, initial_running: dict[str, bool] | None = None) -> None:
        self.states: dict[str, bool] = dict(initial_running or {"genie-tts": False})
        self.calls: list[tuple[str, str]] = []
        self.raise_unexpected: bool = False

    def inspect(self, container_name: str) -> dict[str, Any]:
        if self.raise_unexpected:
            raise RuntimeError("sensitive_internal_trace_secret_token_xyz")
        if container_name not in self.states:
            return {"state": "not_found", "running": False, "started_at": None, "health": "none"}
        running = self.states[container_name]
        return {
            "state": "running" if running else "exited",
            "running": running,
            "started_at": "2026-12-08T10:00:00Z" if running else None,
            "health": "healthy" if running else "none",
        }

    def start(self, container_name: str) -> None:
        self.calls.append(("start", container_name))
        self.states[container_name] = True

    def stop(self, container_name: str, timeout_sec: int) -> None:
        self.calls.append(("stop", container_name))
        self.states[container_name] = False

    def restart(self, container_name: str, timeout_sec: int) -> None:
        self.calls.append(("restart", container_name))
        self.states[container_name] = True


class _ScriptedLLMProvider(BaseLLMProvider):
    provider_name = "mock"
    model_name = "mock-model"

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
        self._idx = 0

    async def generate(self, messages: list[ChatMessage], **kwargs: Any) -> str:
        reply = self._replies[min(self._idx, len(self._replies) - 1)]
        self._idx += 1
        return reply

    async def stream(
        self, messages: list[ChatMessage], **kwargs: Any
    ) -> AsyncIterator[str]:
        text = await self.generate(messages)
        yield text


class _MockTTSProvider(BaseTTSProvider):
    """可控在線狀態與延遲的 Mock TTS Provider。"""

    provider_name = "genie"

    def __init__(self, *, online: bool = False) -> None:
        self.online = online
        self.force_health_calls = 0
        self.preload_calls: list[str] = []
        self.synth_calls: list[str] = []

    @property
    def is_enabled(self) -> bool:
        return True

    async def check_health(self, *, force: bool = False) -> TTSHealthStatus:
        if force:
            self.force_health_calls += 1
        return TTSHealthStatus(
            enabled=True,
            online=self.online,
            provider="genie",
            loaded_character_id="kuro" if self.online else None,
            error=None if self.online else "offline",
        )

    async def preload_character(self, character_id: str) -> dict[str, Any]:
        self.preload_calls.append(character_id)
        return {"status": "ok" if self.online else "offline", "character_id": character_id}

    async def synthesize(self, request: TTSSynthesisRequest) -> TTSSynthesisResult:
        self.synth_calls.append(request.text)
        if not self.online:
            return TTSSynthesisResult(ok=False, failure_reason="offline", error_detail="TTS 離線")
        return TTSSynthesisResult(
            ok=True,
            audio_bytes=b"RIFF____WAVEfmt ",
            media_type="audio/wav",
            duration_ms=800,
            synthesis_ms=120.0,
        )


def _build_mock_ops_client(
    ops_app: Any,
    *,
    token: str = "secret-ops-token-123",
) -> OpsBridgeClient:
    """以 httpx.MockTransport 直接橋接 OpsBridgeApp（零網路埠開銷）。"""

    def _handler(request: httpx.Request) -> httpx.Response:
        status, payload = ops_app.handle_request(
            request.method,
            str(request.url.raw_path, "utf-8"),
            auth_header=request.headers.get("Authorization"),
            raw_body=request.content,
        )
        return httpx.Response(status, json=payload)

    http_client = httpx.AsyncClient(
        base_url="http://mock-ops.local:18766",
        transport=httpx.MockTransport(_handler),
    )
    return OpsBridgeClient(
        base_url="http://mock-ops.local:18766",
        token=token,
        client=http_client,
    )


def _build_ops_app(
    *,
    token: str = "secret-ops-token-123",
    initial_running: bool = False,
) -> tuple[Any, _FakeDockerExecutor]:
    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token=token,
        docker_enabled=True,
        docker_services={
            "genie_tts": ops_bridge_mod.DockerServiceSpec(
                service_id="genie_tts",
                container_name="genie-tts",
                allow_stop=True,
                allow_restart=True,
            )
        },
        wol_enabled=False,
        wol_devices={
            "pc": ops_bridge_mod.WolDeviceSpec(
                device_id="pc",
                mac="AA:BB:CC:DD:EE:FF",
                broadcast_ip="192.168.1.255",
            )
        },
    )
    executor = _FakeDockerExecutor({"genie-tts": initial_running})
    return ops_bridge_mod.OpsBridgeApp(cfg, docker_executor=executor), executor


# ===========================================================================
# 1. 白名單與安全驗證
# ===========================================================================


def test_ops_bridge_security_whitelist_and_no_traceback_leak() -> None:
    """驗證無效 Token 401、非白名單 404、/health 不洩漏敏感資訊、異常不含 traceback。"""
    with pytest.raises(ValueError):
        ops_bridge_mod.OpsBridgeConfig(bind_host="0.0.0.0", token="t")

    secret_token = "super-secret-ops-token-999"
    app, executor = _build_ops_app(token=secret_token, initial_running=False)

    # /health 無需 Token，且不含 MAC 或 Token
    st, body = app.handle_request("GET", "/health")
    assert st == 200
    assert body["ok"] is True
    assert body["protocol_version"] == "1.0"
    assert body["capabilities"]["docker"] == {"enabled": True, "services": ["genie_tts"]}
    assert body["capabilities"]["wol"] == {"enabled": False, "devices": []}
    assert "AA:BB:CC:DD:EE:FF" not in str(body)
    assert secret_token not in str(body)

    # 缺少或錯誤 Token -> 401
    st, body = app.handle_request("GET", "/v1/docker/genie_tts/status")
    assert st == 401
    assert body["error"]["code"] == "UNAUTHORIZED"

    st, body = app.handle_request(
        "POST",
        "/v1/docker/genie_tts/start",
        auth_header="Bearer wrong-token",
    )
    assert st == 401
    assert body["error"]["code"] == "UNAUTHORIZED"

    # 非白名單服務 -> 404 SERVICE_NOT_FOUND
    st, body = app.handle_request(
        "POST",
        "/v1/docker/arbitrary_container/start",
        auth_header=f"Bearer {secret_token}",
    )
    assert st == 404
    assert body["error"]["code"] == "SERVICE_NOT_FOUND"

    # 未啟用模組 wol -> 501 MODULE_DISABLED
    st, body = app.handle_request(
        "POST",
        "/v1/wol/pc/wake",
        auth_header=f"Bearer {secret_token}",
    )
    assert st == 501
    assert body["error"]["code"] == "MODULE_DISABLED"

    # 未預期異常絕不洩漏 traceback 或內部字串
    executor.raise_unexpected = True
    st, body = app.handle_request(
        "GET",
        "/v1/docker/genie_tts/status",
        auth_header=f"Bearer {secret_token}",
    )
    assert st == 500
    assert body == {"error": {"code": "INTERNAL_ERROR", "message": "內部伺服器錯誤"}}
    assert "Traceback" not in str(body)
    assert "sensitive_internal_trace" not in str(body)


# ===========================================================================
# 2. 未啟用降級
# ===========================================================================


def test_disabled_ops_bridge_graceful_degradation(tmp_path: Path) -> None:
    """未設定 OPS_BRIDGE_URL 時系統正常運作，/api/tts/power 回傳 503 TTS_LIFECYCLE_DISABLED。"""
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_disabled.db",
        llm_ops_db_path=tmp_path / "ops_disabled.db",
        media_dir=tmp_path / "media",
        ops_bridge_url="",
        tts_lifecycle_mode="disabled",
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_trend_radar=False,
    )
    app = create_app(
        settings=settings,
        provider=_ScriptedLLMProvider(["[EMO:NEUTRAL] 你好。"]),
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        cap = client.get("/api/capabilities")
        assert cap.status_code == 200
        cap_json = cap.json()
        assert cap_json["tts"]["lifecycle_managed"] is False
        assert cap_json["tts"]["container_state"] == "unmanaged"
        assert cap_json["ops_bridge"]["enabled"] is False
        assert cap_json["ops_bridge"]["available"] is False

        tts_st = client.get("/api/tts/status")
        assert tts_st.status_code == 200
        assert tts_st.json()["lifecycle_managed"] is False
        assert tts_st.json()["container_state"] == "unmanaged"

        pwr = client.post("/api/tts/power", json={"action": "start"})
        assert pwr.status_code == 503
        assert pwr.json()["error"]["code"] == "TTS_LIFECYCLE_DISABLED"


# ===========================================================================
# 3. 狀態機、併發衝突保護與 Readiness Poll
# ===========================================================================


def test_tts_power_state_machine_and_transition_conflict(tmp_path: Path) -> None:
    """驗證 202 非同步啟動、過渡期 409 衝突拒絕、Readiness Poll 繞過快取與就緒後恢復 running。"""
    ops_app, executor = _build_ops_app(initial_running=False)
    ops_client = _build_mock_ops_client(ops_app)
    mock_tts = _MockTTSProvider(online=False)

    controller = OpsBridgeTTSLifecycleController(
        ops_client=ops_client,
        tts_provider_getter=lambda: mock_tts,
        service_id="genie_tts",
        idle_stop_sec=1800,
        startup_timeout_sec=5.0,
        poll_interval_sec=0.02,
    )

    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_power.db",
        llm_ops_db_path=tmp_path / "ops_power.db",
        media_dir=tmp_path / "media",
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_trend_radar=False,
    )
    app = create_app(
        settings=settings,
        provider=_ScriptedLLMProvider(["[EMO:NEUTRAL] 測試。"]),
        tts_client=mock_tts,
        ops_bridge_client=ops_client,
        tts_lifecycle=controller,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 無效 payload -> 400
        bad = client.post("/api/tts/power", json={"action": "explode"})
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "INVALID_PAYLOAD"

        # 啟動 -> 202 starting
        r_start = client.post("/api/tts/power?wait=false", json={"action": "start"})
        assert r_start.status_code == 202
        assert r_start.json()["container_state"] == "starting"
        assert ("start", "genie-tts") in executor.calls

        # 過渡期內送衝突指令 -> 409 TTS_CONTAINER_TRANSITIONING
        r_conflict = client.post("/api/tts/power", json={"action": "stop"})
        assert r_conflict.status_code == 409
        assert r_conflict.json()["error"]["code"] == "TTS_CONTAINER_TRANSITIONING"

        # 模擬容器健康就緒，確認 Readiness Poll 以 force=True 探測並轉為 running
        mock_tts.online = True
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            st = client.get("/api/tts/status").json()
            if st["container_state"] == "running":
                break
            time.sleep(0.03)
        assert st["container_state"] == "running"
        assert st["startup_error"] is None
        assert mock_tts.force_health_calls >= 1

        # /api/capabilities 同步反映 ops_bridge 與 lifecycle 狀態
        cap = client.get("/api/capabilities").json()
        assert cap["ops_bridge"]["enabled"] is True
        assert cap["ops_bridge"]["available"] is True
        assert cap["ops_bridge"]["capabilities"]["docker"] == ["genie_tts"]
        assert cap["tts"]["lifecycle_managed"] is True
        assert cap["tts"]["container_state"] == "running"

        # 停止容器
        r_stop = client.post("/api/tts/power?wait=true", json={"action": "stop"})
        assert r_stop.status_code == 200
        assert r_stop.json()["container_state"] == "stopped"
        assert ("stop", "genie-tts") in executor.calls


# ===========================================================================
# 4. 冷啟動非同步喚醒與降級流（不阻塞 LLM）
# ===========================================================================


def test_ws_cold_start_non_blocking_fallback_and_recovery(tmp_path: Path) -> None:
    """容器 stopped 時聊天不阻塞、背景喚醒、帶出 container_starting，就緒後恢復主 TTS。"""
    ops_app, executor = _build_ops_app(initial_running=False)
    ops_client = _build_mock_ops_client(ops_app)
    mock_tts = _MockTTSProvider(online=False)
    controller = OpsBridgeTTSLifecycleController(
        ops_client=ops_client,
        tts_provider_getter=lambda: mock_tts,
        service_id="genie_tts",
        idle_stop_sec=0,
        startup_timeout_sec=5.0,
        poll_interval_sec=0.02,
    )

    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_cold.db",
        llm_ops_db_path=tmp_path / "ops_cold.db",
        media_dir=tmp_path / "media",
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_trend_radar=False,
    )
    mock_llm = _ScriptedLLMProvider(
        [
            "[EMO:NEUTRAL] 容器還在暖機中，先看文字吧。",
            "[EMO:SMIRK] 現在語音應該已經醒來了！",
        ]
    )
    app = create_app(
        settings=settings,
        provider=mock_llm,
        summarizer_provider=mock_llm,
        tts_client=mock_tts,
        ops_bridge_client=ops_client,
        tts_lifecycle=controller,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 驗證 preload 在 stopped 時提早背景喚醒且不報 500
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "嗨黑曜", "tts": True})
            events_turn1: list[dict[str, Any]] = []
            got_done = False
            fallback_evt: dict[str, Any] | None = None
            for _ in range(15):
                evt = ws.receive_json()
                events_turn1.append(evt)
                if evt.get("type") == "done":
                    got_done = True
                if evt.get("type") == "tts_fallback":
                    fallback_evt = evt
                if got_done and fallback_evt is not None:
                    break
            assert got_done is True
            assert fallback_evt is not None
            assert fallback_evt["reason"] == "container_starting"
            assert ("start", "genie-tts") in executor.calls

            # 容器就緒後自動切為 running
            mock_tts.online = True
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if controller.container_state == "running":
                    break
                time.sleep(0.03)
            assert controller.container_state == "running"

            # 第二輪聊天恢復主 TTS，收到 audio_ready
            ws.send_json({"text": "現在有聲音了嗎？", "tts": True})
            got_audio = False
            got_done = False
            for _ in range(10):
                evt = ws.receive_json()
                if evt.get("type") == "audio_ready":
                    got_audio = True
                if evt.get("type") == "done":
                    got_done = True
                if got_audio and got_done:
                    break
            assert got_done is True
            assert got_audio is True


# ===========================================================================
# 5. 閒置自動休眠 double-check 與待機模式連動
# ===========================================================================


@pytest.mark.asyncio
async def test_idle_auto_sleep_double_check_and_standby_link(tmp_path: Path) -> None:
    """驗證進行中合成不誤停、閒置超時自動休眠，以及 standby_mode_enabled 觸發停止。"""
    now = {"t": 1000.0}
    ops_app, executor = _build_ops_app(initial_running=True)
    ops_client = _build_mock_ops_client(ops_app)
    mock_tts = _MockTTSProvider(online=True)

    controller = OpsBridgeTTSLifecycleController(
        ops_client=ops_client,
        tts_provider_getter=lambda: mock_tts,
        service_id="genie_tts",
        idle_stop_sec=60,
        clock=lambda: now["t"],
    )
    await controller.refresh_state()
    assert controller.container_state == "running"

    # 1. 有進行中合成時，即使超過 60 秒也不得誤停
    controller.begin_synthesis()
    now["t"] += 120.0
    assert await controller.check_idle_once() is False
    assert controller.container_state == "running"

    # 2. 合成結束會刷新 last_active_at，立刻檢查也不會停
    controller.end_synthesis(succeeded=True, character_id="kuro")
    assert await controller.check_idle_once() is False
    assert controller.container_state == "running"

    # 3. 真正閒置超過 60 秒後自動停止並標記 auto_slept
    now["t"] += 61.0
    assert await controller.check_idle_once() is True
    assert controller.container_state == "stopped"
    assert controller.auto_slept is True
    assert ("stop", "genie-tts") in executor.calls

    await ops_client.close()


def test_standby_mode_triggers_container_stop(tmp_path: Path) -> None:
    """PATCH /api/runtime/settings 開啟 standby_mode_enabled 時背景停止 TTS 容器。"""
    ops_app, executor = _build_ops_app(initial_running=True)
    ops_client = _build_mock_ops_client(ops_app)
    mock_tts = _MockTTSProvider(online=True)
    controller = OpsBridgeTTSLifecycleController(
        ops_client=ops_client,
        tts_provider_getter=lambda: mock_tts,
        service_id="genie_tts",
        idle_stop_sec=0,
    )

    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_standby.db",
        llm_ops_db_path=tmp_path / "ops_standby.db",
        media_dir=tmp_path / "media",
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_trend_radar=False,
    )
    app = create_app(
        settings=settings,
        provider=_ScriptedLLMProvider(["[EMO:NEUTRAL] ok"]),
        tts_client=mock_tts,
        ops_bridge_client=ops_client,
        tts_lifecycle=controller,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        assert controller.container_state == "running"
        res = client.patch("/api/runtime/settings", json={"standby_mode_enabled": True})
        assert res.status_code == 200
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if controller.container_state == "stopped":
                break
            time.sleep(0.02)
        assert controller.container_state == "stopped"
        assert ("stop", "genie-tts") in executor.calls
        # 驗證 auto_slept 使 /api/tts/status 維持 night_mode_unloaded=True 語意一致
        st = client.get("/api/tts/status").json()
        assert st["night_mode_unloaded"] is True
