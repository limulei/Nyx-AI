"""Ops Bridge 純控制面內網 WOL 觸發器單元、整合、隱私零洩漏與不入腦／不入庫隔離測試。"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import sqlite3
import stat
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from nyx.config import Settings
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ChatMessage
from nyx.ops.client import OpsBridgeClient
from nyx.web.app import create_app

# ---------------------------------------------------------------------------
# 動態載入 deploy/nas/ops_bridge.py（純標準庫宿主機服務）
# ---------------------------------------------------------------------------
_OPS_BRIDGE_PATH = Path(__file__).resolve().parents[1] / "deploy" / "nas" / "ops_bridge.py"
_spec = importlib.util.spec_from_file_location("nyx_ops_bridge_wol_mod", _OPS_BRIDGE_PATH)
assert _spec is not None and _spec.loader is not None
ops_bridge_mod = importlib.util.module_from_spec(_spec)
sys.modules["nyx_ops_bridge_wol_mod"] = ops_bridge_mod
_spec.loader.exec_module(ops_bridge_mod)


class _CountingLLMProvider(BaseLLMProvider):
    """記錄呼叫次數的 Mock LLM Provider（用來斷言 WOL 觸發 0 LLM 呼叫）。"""

    provider_name = "mock"
    model_name = "mock-model"

    def __init__(self) -> None:
        self.calls: int = 0

    async def generate(self, messages: list[ChatMessage], **kwargs: Any) -> str:
        self.calls += 1
        return "unexpected"

    async def stream(
        self, messages: list[ChatMessage], **kwargs: Any
    ) -> AsyncIterator[str]:
        self.calls += 1
        yield "unexpected"


class _FakeWolExecutor:
    """可控發包與 TCP 探測結果的記憶體模擬器。"""

    def __init__(
        self,
        *,
        probe_state: str = "offline",
        fail_send: bool = False,
        fail_send_secret: str = "",
    ) -> None:
        self.probe_state = probe_state
        self.fail_send = fail_send
        self.fail_send_secret = fail_send_secret
        self.wake_calls: list[str] = []
        self.probe_calls: list[str] = []

    def send_magic_packet(self, spec: Any) -> None:
        self.wake_calls.append(spec.device_id)
        if self.fail_send:
            # 模擬底層 socket OSError 內部訊息夾帶敏感位址，驗證 Ops Bridge 絕不外洩
            raise ops_bridge_mod.WolSendError(f"裝置 {spec.device_id} 喚醒封包發送失敗")

    def probe_tcp(self, spec: Any) -> str:
        self.probe_calls.append(spec.device_id)
        if not spec.probe_configured:
            return "unknown"
        return self.probe_state


def _build_mock_ops_client(
    ops_app: Any,
    *,
    token: str = "secret-wol-token-123",
) -> OpsBridgeClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        raw_path = request.url.raw_path.decode("utf-8")
        status, payload = ops_app.handle_request(
            request.method,
            raw_path,
            auth_header=request.headers.get("Authorization"),
            raw_body=request.content,
        )
        headers: dict[str, str] = {}
        err_obj = payload.get("error") if isinstance(payload, dict) else None
        if status == 429 and isinstance(err_obj, dict) and err_obj.get("cooldown_remaining_sec"):
            headers["Retry-After"] = str(err_obj["cooldown_remaining_sec"])
        return httpx.Response(status, json=payload, headers=headers)

    http_client = httpx.AsyncClient(
        base_url="http://mock-ops.local:18766",
        transport=httpx.MockTransport(_handler),
    )
    return OpsBridgeClient(
        base_url="http://mock-ops.local:18766",
        token=token,
        client=http_client,
    )


def _build_test_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        tts_enabled=False,
        enable_trend_radar=False,
        ops_bridge_url="http://mock-ops.local:18766",
        ops_bridge_token="secret-wol-token-123",
    )


# ===========================================================================
# 1. Magic Packet 正確性與 Socket 定向綁定測試
# ===========================================================================


def test_magic_packet_format_and_socket_bind_broadcast() -> None:
    """驗證 Magic Packet 必為 102 bytes、使用 bind_ip 與 broadcast_ip 發送正確次數。"""
    packet_colon = ops_bridge_mod.build_magic_packet("00:11:22:33:44:55")
    packet_dash = ops_bridge_mod.build_magic_packet("00-11-22-33-44-55")
    assert len(packet_colon) == 102
    assert packet_colon == packet_dash
    assert packet_colon[:6] == b"\xff" * 6
    assert packet_colon[6:] == bytes.fromhex("001122334455") * 16

    spec = ops_bridge_mod.WolDeviceSpec(
        device_id="desktop",
        display_name="Main PC",
        mac="00-11-22-33-44-55",
        broadcast_ip="192.0.2.255",
        bind_ip="192.0.2.2",
        port=9,
        repeat_count=3,
        repeat_interval_ms=0,
    )
    mock_sock = MagicMock()
    mock_sock.__enter__.return_value = mock_sock

    with patch.object(ops_bridge_mod.socket, "socket", return_value=mock_sock):
        ops_bridge_mod.SocketWolExecutor().send_magic_packet(spec)

    mock_sock.setsockopt.assert_called_once_with(
        ops_bridge_mod.socket.SOL_SOCKET,
        ops_bridge_mod.socket.SO_BROADCAST,
        1,
    )
    mock_sock.bind.assert_called_once_with(("192.0.2.2", 0))
    assert mock_sock.sendto.call_count == 3
    for call in mock_sock.sendto.call_args_list:
        sent_bytes, addr = call.args
        assert sent_bytes == packet_colon
        assert addr == ("192.0.2.255", 9)


def test_config_invalid_mac_rejected_without_leaking_raw_value(tmp_path: Path) -> None:
    """啟動期驗證不合法 MAC 時必報錯，且錯誤訊息不得包含原始 MAC 字串。"""
    bad_mac_sentinel = "ZZ:YY:XX:11:22:33"
    cfg_file = tmp_path / "ops_bridge.config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "wol": {
                    "enabled": True,
                    "devices": {
                        "desktop": {
                            "display_name": "Main PC",
                            "mac": bad_mac_sentinel,
                            "broadcast_ip": "192.0.2.255",
                        }
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as exc_info:
        ops_bridge_mod.OpsBridgeConfig.from_file_and_env(config_path=cfg_file, environ={})
    msg = str(exc_info.value)
    assert "desktop" in msg
    assert "mac" in msg
    assert bad_mac_sentinel not in msg


# ===========================================================================
# 2. 白名單、冷卻鎖、快取與未啟用降級測試
# ===========================================================================


def test_wol_whitelist_cooldown_cache_and_graceful_degradation(tmp_path: Path) -> None:
    """驗證白名單 404、冷卻 429、3 秒探測快取與 ?force=true 繞過、以及未啟用優雅降級。"""
    now = [100.0]
    wol_exec = _FakeWolExecutor(probe_state="offline")
    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token="tok",
        wol_enabled=True,
        wol_cooldown_sec=10,
        wol_devices={
            "desktop": ops_bridge_mod.WolDeviceSpec(
                device_id="desktop",
                display_name="Main PC",
                mac="00:11:22:33:44:55",
                broadcast_ip="192.0.2.255",
                probe_host="192.0.2.10",
                probe_tcp_port=22,
                cooldown_sec=10,
            ),
            "blind_pc": ops_bridge_mod.WolDeviceSpec(
                device_id="blind_pc",
                display_name="Blind PC",
                mac="00:11:22:33:44:66",
                broadcast_ip="192.0.2.255",
            ),
        },
    )
    ops_app = ops_bridge_mod.OpsBridgeApp(
        cfg,
        wol_executor=wol_exec,
        wol_probe_cache_ttl_sec=3.0,
        wol_clock=lambda: now[0],
    )
    auth = "Bearer tok"

    # 非白名單裝置 -> 404 DEVICE_NOT_FOUND
    st, body = ops_app.handle_request("POST", "/v1/wol/unknown_pc/wake", auth_header=auth)
    assert st == 404
    assert body["error"]["code"] == "DEVICE_NOT_FOUND"

    # 未設定 probe -> state: "unknown"
    st, body = ops_app.handle_request("GET", "/v1/wol/blind_pc/status", auth_header=auth)
    assert st == 200
    assert body["state"] == "unknown"

    # 3 秒快取命中與 force=true 繞過
    st, body = ops_app.handle_request("GET", "/v1/wol/desktop/status", auth_header=auth)
    assert st == 200
    assert body["state"] == "offline"
    assert wol_exec.probe_calls.count("desktop") == 1

    now[0] += 1.0
    wol_exec.probe_state = "online"
    st, body = ops_app.handle_request("GET", "/v1/wol/desktop/status", auth_header=auth)
    assert body["state"] == "offline"  # 快取內不重探
    assert wol_exec.probe_calls.count("desktop") == 1

    st, body = ops_app.handle_request("GET", "/v1/wol/desktop/status?force=true", auth_header=auth)
    assert body["state"] == "online"  # force=true 繞過快取
    assert wol_exec.probe_calls.count("desktop") == 2

    # 首次喚醒成功 -> 200；冷卻中連點 -> 429 WOL_COOLDOWN_ACTIVE
    st, body = ops_app.handle_request("POST", "/v1/wol/desktop/wake", auth_header=auth)
    assert st == 200
    assert body["accepted"] is True
    assert body["cooldown_sec"] == 10

    now[0] += 3.0
    st, body = ops_app.handle_request("POST", "/v1/wol/desktop/wake", auth_header=auth)
    assert st == 429
    assert body["error"]["code"] == "WOL_COOLDOWN_ACTIVE"
    assert body["error"]["cooldown_remaining_sec"] == 7

    # 冷卻期滿後可再次喚醒
    now[0] += 8.0
    st, body = ops_app.handle_request("POST", "/v1/wol/desktop/wake", auth_header=auth)
    assert st == 200
    assert len(wol_exec.wake_calls) == 2

    # 未啟用 OPS_BRIDGE_URL 時 FastAPI 優雅降級
    disabled_settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_dis.db",
        llm_ops_db_path=tmp_path / "llm_ops_dis.db",
        agent_db_path=tmp_path / "agent_dis.db",
        media_dir=tmp_path / "media_dis",
        tts_enabled=False,
        enable_trend_radar=False,
        ops_bridge_url="",
    )
    app = create_app(settings=disabled_settings, provider=_CountingLLMProvider())
    with TestClient(app) as client:
        r = client.get("/api/ops/wol/devices")
        assert r.status_code == 200
        assert r.json() == {"enabled": False, "available": False, "devices": []}

        r_wake = client.post("/api/ops/wol/desktop/wake")
        assert r_wake.status_code == 503
        assert r_wake.json()["error"]["code"] == "OPS_BRIDGE_DISABLED"


# ===========================================================================
# 3. 哨兵值隱私零洩漏斷言測試（強制）
# ===========================================================================


def test_wol_privacy_zero_leak_sentinel_across_responses_and_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """以顯眼哨兵值呼叫所有正常與錯誤端點，斷言 HTTP 回應與日誌均零外洩。"""
    sentinel_mac = "DE:AD:BE:EF:12:34"
    sentinel_mac_low = sentinel_mac.lower()
    sentinel_mac_compact = "DEADBEEF1234"
    sentinel_bind_ip = "192.0.2.88"
    sentinel_probe_host = "192.0.2.99"
    sentinel_broadcast_ip = "192.0.2.255"
    sentinel_probe_port = "47989"
    sentinels = [
        sentinel_mac,
        sentinel_mac_low,
        sentinel_mac_compact,
        sentinel_bind_ip,
        sentinel_probe_host,
        sentinel_broadcast_ip,
        sentinel_probe_port,
    ]

    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token="secret-wol-token-123",
        wol_enabled=True,
        wol_cooldown_sec=10,
        wol_devices={
            "desktop": ops_bridge_mod.WolDeviceSpec(
                device_id="desktop",
                display_name="Main PC",
                mac=sentinel_mac,
                broadcast_ip=sentinel_broadcast_ip,
                bind_ip=sentinel_bind_ip,
                port=9,
                repeat_count=2,
                repeat_interval_ms=0,
                probe_host=sentinel_probe_host,
                probe_tcp_port=int(sentinel_probe_port),
            )
        },
    )

    # 1. 測試 SocketWolExecutor 在 OSError 夾帶敏感字串時也不會外洩至日誌或例外
    caplog.set_level(logging.DEBUG)
    bad_sock = MagicMock()
    bad_sock.__enter__.return_value = bad_sock
    bad_sock.sendto.side_effect = OSError(
        101, f"Network unreachable {sentinel_broadcast_ip} {sentinel_bind_ip} {sentinel_mac}"
    )
    with patch.object(ops_bridge_mod.socket, "socket", return_value=bad_sock):
        ops_app_err = ops_bridge_mod.OpsBridgeApp(cfg)
        st_err, body_err = ops_app_err.handle_request(
            "POST",
            "/v1/wol/desktop/wake",
            auth_header="Bearer secret-wol-token-123",
        )
        assert st_err == 502
        assert body_err["error"]["code"] == "WOL_SEND_FAILED"
        for s in sentinels:
            assert s not in json.dumps(body_err, ensure_ascii=False)

    # 2. 透過 FastAPI 呼叫所有正常與錯誤端點（含 202、429、404、502）
    now = [200.0]
    wol_exec = _FakeWolExecutor(probe_state="offline")
    ops_app = ops_bridge_mod.OpsBridgeApp(cfg, wol_executor=wol_exec, wol_clock=lambda: now[0])
    ops_client = _build_mock_ops_client(ops_app)

    settings = _build_test_settings(tmp_path)
    app = create_app(settings=settings, provider=_CountingLLMProvider())

    collected_payloads: list[str] = []
    # 檢查 OpsBridge 直接端點
    for method, path in [
        ("GET", "/health"),
        ("GET", "/v1/wol/devices"),
        ("GET", "/v1/wol/desktop/status"),
        ("GET", "/v1/wol/nonexistent/status"),
    ]:
        _, p = ops_app.handle_request(method, path, auth_header="Bearer secret-wol-token-123")
        collected_payloads.append(json.dumps(p, ensure_ascii=False))

    with TestClient(app) as client:
        app.state.nyx.ops_bridge = ops_client

        for resp in [
            client.get("/api/capabilities"),
            client.get("/api/ops/wol/devices"),
            client.get("/api/ops/wol/desktop/status?force=true"),
            client.post("/api/ops/wol/desktop/wake"),      # 202 Accepted
            client.post("/api/ops/wol/desktop/wake"),      # 429 Cooldown
            client.post("/api/ops/wol/not_listed/wake"),   # 404 Not Found
        ]:
            collected_payloads.append(resp.text)

        # 刻意觸發 502 WOL_SEND_FAILED
        now[0] += 20.0
        wol_exec.fail_send = True
        r502 = client.post("/api/ops/wol/desktop/wake")
        assert r502.status_code == 502
        assert r502.json()["error"]["code"] == "WOL_SEND_FAILED"
        collected_payloads.append(r502.text)

    combined_output = "\n".join(collected_payloads) + "\n" + caplog.text
    for s in sentinels:
        assert s not in combined_output, f"偵測到敏感哨兵值外洩：{s}"


# ===========================================================================
# 4. 不入腦、不入庫隔離測試（強制）
# ===========================================================================


def _snapshot_db_counts(db_path: Path, tables: list[str]) -> dict[str, int]:
    if not db_path.exists():
        return {t: 0 for t in tables}
    conn = sqlite3.connect(db_path)
    try:
        counts: dict[str, int] = {}
        for t in tables:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (t,),
            ).fetchone()
            if row is None:
                counts[t] = 0
            else:
                counts[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
        return counts
    finally:
        conn.close()


def test_wol_zero_llm_and_zero_db_footprint(tmp_path: Path) -> None:
    """驗證 WOL 絕不進入 LLM Tool Registry、LLM 呼叫次數為 0，且三大 SQLite DB 零寫入。"""
    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token="secret-wol-token-123",
        wol_enabled=True,
        wol_devices={
            "desktop": ops_bridge_mod.WolDeviceSpec(
                device_id="desktop",
                display_name="Main PC",
                mac="00:11:22:33:44:55",
                broadcast_ip="192.0.2.255",
                probe_host="192.0.2.10",
                probe_tcp_port=22,
            )
        },
    )
    wol_exec = _FakeWolExecutor(probe_state="offline")
    ops_app = ops_bridge_mod.OpsBridgeApp(cfg, wol_executor=wol_exec)
    ops_client = _build_mock_ops_client(ops_app)

    llm_mock = _CountingLLMProvider()
    settings = _build_test_settings(tmp_path)
    app = create_app(settings=settings, provider=llm_mock)

    nyx_tables = ["chat_sessions", "chat_messages", "core_memory", "diaries", "self_notes"]
    ops_tables = ["llm_usage_logs"]
    agent_tables = ["agent_projects", "agent_messages", "agent_jobs"]

    with TestClient(app) as client:
        app.state.nyx.ops_bridge = ops_client

        # 1. 驗證 /api/capabilities 與 ToolRegistry 不含任何 wol 工具
        cap_resp = client.get("/api/capabilities")
        assert cap_resp.status_code == 200
        cap_data = cap_resp.json()
        assert cap_data["ops_bridge"]["capabilities"]["wol"] == ["desktop"]
        for tool in cap_data["tools"]:
            assert "wol" not in str(tool.get("name", "")).lower()

        registry = app.state.nyx.tool_registry
        if registry is not None:
            for tool_cap in registry.list_capabilities():
                assert "wol" not in str(tool_cap.get("name", "")).lower()

        # 2. 紀錄呼叫前三大資料庫筆數
        before_nyx = _snapshot_db_counts(settings.resolved_db_path, nyx_tables)
        before_ops = _snapshot_db_counts(settings.resolved_llm_ops_db_path, ops_tables)
        before_agent = _snapshot_db_counts(settings.resolved_agent_db_path, agent_tables)

        # 3. 執行所有 WOL 控制面端點
        r_list = client.get("/api/ops/wol/devices")
        assert r_list.status_code == 200
        assert r_list.json()["enabled"] is True
        assert len(r_list.json()["devices"]) == 1

        r_status = client.get("/api/ops/wol/desktop/status?force=true")
        assert r_status.status_code == 200
        assert r_status.json()["state"] == "offline"

        r_wake = client.post("/api/ops/wol/desktop/wake")
        assert r_wake.status_code == 202
        assert r_wake.json()["accepted"] is True

        # 4. 驗證三大資料庫零新增紀錄且 LLM 呼叫次數為 0
        assert _snapshot_db_counts(settings.resolved_db_path, nyx_tables) == before_nyx
        assert _snapshot_db_counts(settings.resolved_llm_ops_db_path, ops_tables) == before_ops
        assert _snapshot_db_counts(settings.resolved_agent_db_path, agent_tables) == before_agent
        assert llm_mock.calls == 0


# ===========================================================================
# 5. 本機 CLI 互動設定精靈（--add-wol）測試
# ===========================================================================


def test_cli_add_wol_wizard_interface_detection_and_config_write(tmp_path: Path) -> None:
    """驗證 --add-wol 精靈能自動過濾虛擬網卡、算 broadcast_ip、正規化 MAC 並保留既有設定。"""
    sample_ip_json = json.dumps(
        [
            {
                "ifname": "lo",
                "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8}],
            },
            {
                "ifname": "docker0",
                "addr_info": [{"family": "inet", "local": "172.17.0.1", "prefixlen": 16}],
            },
            {
                "ifname": "veth99aa",
                "addr_info": [{"family": "inet", "local": "172.18.0.2", "prefixlen": 16}],
            },
            {
                "ifname": "tailscale0",
                "addr_info": [{"family": "inet", "local": "100.64.0.1", "prefixlen": 32}],
            },
            {
                "ifname": "enp3s0",
                "addr_info": [{"family": "inet", "local": "192.0.2.5", "prefixlen": 24}],
            },
        ]
    )
    physical, all_non_lo = ops_bridge_mod.parse_ip_addr_json(sample_ip_json)
    assert len(physical) == 1
    assert physical[0].ifname == "enp3s0"
    assert physical[0].ip == "192.0.2.5"
    assert physical[0].broadcast_ip == "192.0.2.255"
    assert len(all_non_lo) == 4

    # 先放一個既有 docker 設定的 config 檔，確認精靈寫入後不會覆蓋掉既有 docker 服務
    cfg_file = tmp_path / "ops_bridge.config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "bind_host": "127.0.0.1",
                "port": 18766,
                "docker": {
                    "enabled": True,
                    "services": {"genie_tts": {"container_name": "genie-tts"}},
                },
            }
        ),
        encoding="utf-8",
    )

    answers = iter(
        [
            "desktop",              # device_id
            "Main PC",              # display_name
            "aa-bb-cc-dd-ee-ff",    # mac（小寫 + dash）
            "1",                    # 選擇編號 1 (enp3s0)
            "",                     # port 預設 9
            "",                     # repeat_count 預設 3
            "",                     # repeat_interval_ms 預設 100
            "15",                   # cooldown_sec
            "192.0.2.10",           # probe_host
            "3389",                 # probe_tcp_port
            "800",                  # probe_timeout_ms
        ]
    )
    printed: list[str] = []
    probed_targets: list[tuple[str, int, float]] = []

    def _fake_probe(host: str, port: int, timeout: float) -> bool:
        probed_targets.append((host, port, timeout))
        return True

    rc = ops_bridge_mod.run_add_wol_wizard(
        config_path=cfg_file,
        input_fn=lambda _p: next(answers),
        print_fn=printed.append,
        interface_detector=lambda: (physical, all_non_lo),
        tcp_prober=_fake_probe,
    )
    assert rc == 0
    assert probed_targets == [("192.0.2.10", 3389, 0.8)]

    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert saved["docker"]["services"]["genie_tts"]["container_name"] == "genie-tts"
    assert saved["wol"]["enabled"] is True
    dev = saved["wol"]["devices"]["desktop"]
    assert dev["display_name"] == "Main PC"
    assert dev["mac"] == "AA:BB:CC:DD:EE:FF"
    assert dev["bind_ip"] == "192.0.2.5"
    assert dev["broadcast_ip"] == "192.0.2.255"
    assert dev["probe_host"] == "192.0.2.10"
    assert dev["probe_tcp_port"] == 3389
    assert dev["cooldown_sec"] == 15

    # 驗證寫出檔案可直接被 OpsBridgeConfig 載入
    loaded_cfg = ops_bridge_mod.OpsBridgeConfig.from_file_and_env(config_path=cfg_file, environ={})
    assert loaded_cfg.wol_enabled is True
    assert "desktop" in loaded_cfg.wol_devices
    if os.name == "posix":
        assert stat.S_IMODE(cfg_file.stat().st_mode) == 0o600
