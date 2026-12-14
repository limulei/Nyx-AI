"""Phase 1（狀態重整）、Phase 2（單一 Ops Bridge 防呆與 DIUN）、Phase 3（防爆沙盒與 Skill 出口）驗收測試。"""

from __future__ import annotations

import importlib.util
import sys
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.agent.models import compute_project_dynamic_state, compute_project_lifecycle
from nyx.config import Settings
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ChatMessage
from nyx.sandbox import SkillExportGateway
from nyx.web.app import create_app

_OPS_BRIDGE_PATH = Path(__file__).resolve().parents[1] / "deploy" / "nas" / "ops_bridge.py"
_spec = importlib.util.spec_from_file_location("nyx_ops_bridge_p2_mod", _OPS_BRIDGE_PATH)
assert _spec is not None and _spec.loader is not None
ops_bridge_mod = importlib.util.module_from_spec(_spec)
sys.modules["nyx_ops_bridge_p2_mod"] = ops_bridge_mod
_spec.loader.exec_module(ops_bridge_mod)


class _DummyLLM(BaseLLMProvider):
    provider_name = "mock"
    model_name = "mock-sandbox-model"

    async def generate(self, messages: list[ChatMessage], **kwargs: Any) -> str:
        return "zero-cred-proxy-ok"

    async def stream(self, messages: list[ChatMessage], **kwargs: Any) -> AsyncIterator[str]:
        yield "zero-cred-proxy-ok"


class _MutableDockerExecutor:
    """可控健康狀態、Digest 與鎖競爭的模擬 Docker 執行器。"""

    def __init__(self, *, running: bool = True, health: str = "healthy", digest: str = "sha256:old111") -> None:
        self.running = running
        self.health = health
        self.digest = digest
        self.restarts = 0
        self.rollbacks: list[str] = []
        self.pull_calls: list[tuple[str, bool]] = []
        self.block_event: threading.Event | None = None
        self.in_call_event: threading.Event | None = None

    def inspect(self, container_name: str) -> dict[str, Any]:
        return {
            "state": "running" if self.running else "exited",
            "running": self.running,
            "started_at": "2026-12-09T00:00:00Z" if self.running else None,
            "health": self.health if self.running else "none",
        }

    def start(self, container_name: str) -> None:
        self.running = True

    def stop(self, container_name: str, timeout_sec: int) -> None:
        self.running = False

    def restart(self, container_name: str, timeout_sec: int) -> None:
        if self.in_call_event is not None:
            self.in_call_event.set()
        if self.block_event is not None:
            self.block_event.wait(timeout=3.0)
        self.restarts += 1
        self.running = True

    def get_image_digest(self, container_name: str) -> str:
        return self.digest

    def pull_and_recreate(
        self,
        container_name: str,
        image: str,
        *,
        start_after: bool = True,
        compose_dir: str = "",
        compose_service: str = "",
        compose_file: str = "",
    ) -> None:
        self.pull_calls.append((image, start_after))
        if start_after:
            self.running = True

    def rollback_to_digest(
        self,
        container_name: str,
        old_digest: str,
        *,
        start_after: bool = True,
        image_ref: str = "",
        compose_dir: str = "",
        compose_service: str = "",
        compose_file: str = "",
    ) -> None:
        self.rollbacks.append(old_digest)
        self.health = "healthy"
        if start_after:
            self.running = True


# ===========================================================================
# Phase 1：生命週期收斂與動態狀態即時計算
# ===========================================================================


def test_phase1_lifecycle_and_dynamic_state_mapping() -> None:
    assert compute_project_lifecycle("open") == "open"
    assert compute_project_lifecycle("active") == "open"
    assert compute_project_lifecycle("completed") == "archived"
    assert compute_project_lifecycle("archived") == "archived"

    assert compute_project_dynamic_state("awaiting_approval") == "needs_attention"
    assert compute_project_dynamic_state("blocked") == "needs_attention"
    assert compute_project_dynamic_state("queued") == "running"
    assert compute_project_dynamic_state("running") == "running"
    assert compute_project_dynamic_state("failed") == "failed"
    assert compute_project_dynamic_state("done") == "idle"
    assert compute_project_dynamic_state(None) == "idle"


# ===========================================================================
# Phase 2：Mutex 409、manual_stopped、L1 熔斷、L2 Rollback、保護名單與 DIUN
# ===========================================================================


def test_phase2_ops_bridge_mutex_manual_stopped_l1_l2_and_protected() -> None:
    now = [1000.0]
    exec_mock = _MutableDockerExecutor(running=True, health="healthy", digest="sha256:old_digest_abc")
    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token="tok",
        docker_enabled=True,
        docker_services={
            "genie_tts": ops_bridge_mod.DockerServiceSpec(
                service_id="genie_tts",
                container_name="genie-tts-nas",
            ),
            "nyx": ops_bridge_mod.DockerServiceSpec(
                service_id="nyx",
                container_name="nyx",
            ),
        },
    )
    # 驗證預設保護名單（nyx-docker-proxy 已收斂移除）
    for name in ("immich_postgres", "immich_redis", "nyx", "portainer", "sidestore-vpn"):
        assert name in cfg.protected_containers
    assert "nyx-docker-proxy" not in cfg.protected_containers

    app = ops_bridge_mod.OpsBridgeApp(cfg, docker_executor=exec_mock)
    # 替換時鐘與 sleep 以便瞬時測試 L1/L2
    docker_mod = ops_bridge_mod.DockerModule(
        cfg,
        exec_mock,
        clock=lambda: now[0],
        sleep_fn=lambda sec: now.__setitem__(0, now[0] + sec),
    )
    reg = ops_bridge_mod.CapabilityRegistry()
    docker_mod.register(reg)
    app.registry = reg
    auth = "Bearer tok"

    # 1. 保護名單禁止自動重啟與更新
    st, body = app.handle_request("POST", "/ops/docker/nyx/auto-heal", auth_header=auth)
    assert st == 403
    assert body["error"]["code"] == "PROTECTED_CONTAINER"

    # 2. 手動停止 -> manual_stopped=True -> L1 禁止重啟、L2 更新不得擅自開機
    st, body = app.handle_request("POST", "/ops/docker/genie_tts/stop", auth_header=auth, raw_body=b'{"manual": true}')
    assert st == 200
    assert body["manual_stopped"] is True

    st, body = app.handle_request("POST", "/ops/docker/genie_tts/auto-heal", auth_header=auth)
    assert st == 409
    assert body["error"]["code"] == "MANUAL_STOPPED_GUARD"

    st, body = app.handle_request(
        "POST",
        "/ops/docker/genie_tts/update",
        auth_header=auth,
        raw_body=b'{"approved": true, "image": "genie:new"}',
    )
    assert st == 200
    assert body["manual_stopped"] is True
    assert exec_mock.pull_calls[-1] == ("genie:new", False)  # 絕不擅自開機

    # 3. 手動開啟 -> 恢復 running -> L1 30 分鐘 2 次熔斷
    st, body = app.handle_request("POST", "/ops/docker/genie_tts/start", auth_header=auth)
    assert st == 200
    assert body["manual_stopped"] is False

    st1, _ = app.handle_request("POST", "/ops/docker/genie_tts/auto-heal", auth_header=auth)
    st2, _ = app.handle_request("POST", "/ops/docker/genie_tts/auto-heal", auth_header=auth)
    st3, b3 = app.handle_request("POST", "/ops/docker/genie_tts/auto-heal", auth_header=auth)
    assert (st1, st2, st3) == (200, 200, 429)
    assert b3["error"]["code"] == "L1_CIRCUIT_BREAKER_OPEN"

    # 4. L2 更新未核准 -> 403；核准但 60 秒 Healthcheck 失敗 -> 自動舊 Digest Rollback
    st, b_no = app.handle_request("POST", "/ops/docker/genie_tts/update", auth_header=auth, raw_body=b'{"approved": false}')
    assert st == 403
    assert b_no["error"]["code"] == "UPDATE_APPROVAL_REQUIRED"

    exec_mock.health = "unhealthy"
    st, b_rb = app.handle_request(
        "POST",
        "/ops/docker/genie_tts/update",
        auth_header=auth,
        raw_body=b'{"approved": true, "image": "genie:broken", "health_timeout_sec": 60, "poll_interval_sec": 5}',
    )
    assert st == 200
    assert b_rb["rolled_back"] is True
    assert exec_mock.rollbacks == ["sha256:old_digest_abc"]

    # 5. Per-Container Mutex 併發衝突 -> 409 Conflict
    exec_mock.in_call_event = threading.Event()
    exec_mock.block_event = threading.Event()
    t = threading.Thread(
        target=lambda: app.handle_request("POST", "/ops/docker/genie_tts/restart", auth_header=auth)
    )
    t.start()
    assert exec_mock.in_call_event.wait(timeout=2.0)
    st_conflict, b_conflict = app.handle_request("POST", "/ops/docker/genie_tts/stop", auth_header=auth)
    exec_mock.block_event.set()
    t.join(timeout=2.0)
    assert st_conflict == 409
    assert b_conflict["error"]["code"] == "CONTAINER_OPERATION_CONFLICT"


def test_phase2_diun_webhook_and_removed_sandbox_llm_proxy(tmp_path: Path) -> None:
    # 1. Fail-Closed 驗證：未設定 Token 時 DIUN Webhook 必須拒絕（503）；已移除的沙盒 LLM Proxy 必須回傳 404
    settings_closed = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_closed.db",
        llm_ops_db_path=tmp_path / "llm_ops_closed.db",
        agent_db_path=tmp_path / "agent_closed.db",
        media_dir=tmp_path / "media_closed",
        tts_enabled=False,
        enable_trend_radar=False,
    )
    app_closed = create_app(settings=settings_closed, provider=_DummyLLM())
    with TestClient(app_closed) as client_closed:
        assert client_closed.post("/api/ops/diun/webhook", json={"image": "x:1"}).status_code == 503
        assert (
            client_closed.post(
                "/api/sandbox/llm/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}]},
            ).status_code
            == 404
        )

    # 2. 設定 Token 後完整驗證 DIUN 持久化與 dismiss
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        diun_webhook_token="diun-tok-123",
        sandbox_skills_root=tmp_path / "sandbox_skills",
        tts_enabled=False,
        enable_trend_radar=False,
    )
    assert "immich_postgres" in settings.parsed_ops_protected_containers
    assert "sidestore-vpn" in settings.parsed_ops_protected_containers
    assert "nyx-docker-proxy" not in settings.parsed_ops_protected_containers

    app = create_app(settings=settings, provider=_DummyLLM())
    with TestClient(app) as client:
        # DIUN Webhook 接收、持久化與忽略
        r_wh = client.post(
            "/api/ops/diun/webhook",
            headers={"Authorization": "Bearer diun-tok-123"},
            json={
                "image": "ghcr.io/example/app:latest",
                "digest": "sha256:new999",
                "status": "update",
                "metadata": {"ctn_names": "nyx"},
            },
        )
        assert r_wh.status_code == 202
        notice_id = r_wh.json()["notice"]["notice_id"]
        assert r_wh.json()["notice"]["protected"] is True
        assert (tmp_path / "diun_updates.json").is_file()

        r_list = client.get("/api/ops/diun/updates")
        assert r_list.status_code == 200
        assert len(r_list.json()["updates"]) == 1

        r_dis = client.post(f"/api/ops/diun/updates/{notice_id}/dismiss")
        assert r_dis.status_code == 200
        assert r_dis.json()["notice"]["state"] == "dismissed"


# ===========================================================================
# Phase 3：精簡技能工廠（方案 C）Skill staging -> published 唯讀出口
# ===========================================================================


def test_phase3_skill_gateway_staging_to_published_flow(tmp_path: Path) -> None:
    # Skill staging -> 審核 -> published 唯讀出口
    gw = SkillExportGateway(tmp_path / "exports" / "skills")
    staged_dir = gw.staging_dir / "demo_skill"
    staged_dir.mkdir(parents=True)
    (staged_dir / "SKILL.md").write_text("# Demo Skill\n", encoding="utf-8")

    # 未核准前 published 看不到，也無法讀取
    assert gw.list_skills(stage="published") == []
    with pytest.raises(FileNotFoundError):
        gw.read_published_skill("demo_skill")

    # 人工核准後移入 published 並可唯讀取得
    art = gw.approve_skill("demo_skill")
    assert art.stage == "published"
    assert gw.list_skills(stage="staging") == []
    assert gw.read_published_skill("demo_skill") == "# Demo Skill\n"

    # 防路徑穿越
    with pytest.raises(ValueError):
        gw.read_published_skill("../staging/demo_skill")


# ===========================================================================
# 修正驗證：compose_dir 真正 docker compose up -d 換映像、600s 逾時、Phase 1 直通/解封與 Proxy 驗證
# ===========================================================================


def test_phase2_compose_dir_recreate_rollback_and_config_parsing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 DockerServiceSpec.compose_dir 真正執行 docker compose up -d 換新映像與真實 Digest Rollback。"""
    import json
    import subprocess

    compose_dir = tmp_path / "genie-tts"
    compose_dir.mkdir()
    cfg_file = tmp_path / "ops_bridge.json"
    cfg_file.write_text(
        json.dumps(
            {
                "docker": {
                    "enabled": True,
                    "services": {
                        "genie_tts": {
                            "container_name": "genie-tts-nas",
                            "compose_dir": str(compose_dir),
                            "compose_service": "genie-tts",
                            "compose_file": "docker-compose.yml",
                        }
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    loaded_cfg = ops_bridge_mod.OpsBridgeConfig.from_file_and_env(
        config_path=cfg_file,
        environ={"OPS_BRIDGE_TOKEN": "tok"},
    )
    spec = loaded_cfg.docker_services["genie_tts"]
    assert spec.compose_dir == str(compose_dir)
    assert spec.compose_service == "genie-tts"
    assert spec.compose_file == "docker-compose.yml"

    # compose_file 防路徑穿越
    with pytest.raises(ValueError):
        ops_bridge_mod.DockerServiceSpec(
            service_id="bad",
            container_name="bad-ctn",
            compose_dir=str(compose_dir),
            compose_file="../escape.yml",
        )

    recorded_cmds: list[dict[str, Any]] = []

    def _fake_subprocess_run(
        cmd: list[str],
        *,
        cwd: str | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append({"cmd": list(cmd), "cwd": cwd, "timeout": timeout})
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(ops_bridge_mod.subprocess, "run", _fake_subprocess_run)
    executor = ops_bridge_mod.SubprocessDockerExecutor(docker_bin="docker")

    # 1. 有 compose_dir + start_after=True：compose pull + compose up -d --no-deps
    executor.pull_and_recreate(
        "genie-tts-nas",
        "",
        start_after=True,
        compose_dir=str(compose_dir),
        compose_service="genie-tts",
        compose_file="docker-compose.yml",
    )
    assert recorded_cmds[0]["cmd"] == ["docker", "compose", "-f", "docker-compose.yml", "pull", "genie-tts"]
    assert recorded_cmds[0]["cwd"] == str(compose_dir.resolve())
    assert recorded_cmds[0]["timeout"] >= 420.0
    assert recorded_cmds[1]["cmd"] == [
        "docker",
        "compose",
        "-f",
        "docker-compose.yml",
        "up",
        "-d",
        "--no-deps",
        "genie-tts",
    ]
    assert recorded_cmds[1]["cwd"] == str(compose_dir.resolve())
    assert recorded_cmds[1]["timeout"] >= 180.0

    # 2. manual_stopped=True（start_after=False）：只拉新映像，絕不啟動容器
    recorded_cmds.clear()
    executor.pull_and_recreate(
        "genie-tts-nas",
        "ghcr.io/genie/tts:v2",
        start_after=False,
        compose_dir=str(compose_dir),
        compose_service="genie-tts",
    )
    assert len(recorded_cmds) == 1
    assert recorded_cmds[0]["cmd"] == ["docker", "pull", "ghcr.io/genie/tts:v2"]

    # 3. 真實 Digest Rollback：docker tag <old_digest> <image_ref> + docker compose up -d --no-build --pull never
    recorded_cmds.clear()
    executor.rollback_to_digest(
        "genie-tts-nas",
        "sha256:old999",
        start_after=True,
        image_ref="ghcr.io/genie/tts:latest",
        compose_dir=str(compose_dir),
        compose_service="genie-tts",
    )
    assert recorded_cmds[0]["cmd"] == ["docker", "tag", "sha256:old999", "ghcr.io/genie/tts:latest"]
    assert recorded_cmds[1]["cmd"] == [
        "docker",
        "compose",
        "up",
        "-d",
        "--no-build",
        "--pull",
        "never",
        "--no-deps",
        "genie-tts",
    ]
    assert recorded_cmds[1]["cwd"] == str(compose_dir.resolve())


@pytest.mark.asyncio
async def test_phase2_ops_bridge_client_docker_update_timeout_600s() -> None:
    """驗證 OpsBridgeClient.docker_update 預設逾時已放寬至 600s 且狀態保留 desired_state/manual_stopped。"""
    from nyx.ops.client import OpsBridgeClient

    captured: dict[str, Any] = {}

    class _RecordingClient(OpsBridgeClient):
        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            json_body: dict[str, Any] | None = None,
            require_auth: bool = True,
            timeout: float | None = None,
        ) -> dict[str, Any]:
            captured["method"] = method
            captured["path"] = path
            captured["json_body"] = json_body
            captured["timeout"] = timeout
            if path.endswith("/status"):
                return {
                    "service_id": "genie_tts",
                    "state": "exited",
                    "running": False,
                    "desired_state": "stopped",
                    "manual_stopped": True,
                    "protected": False,
                }
            return {"updated": True, "recreate_mode": "compose_up"}

    client = _RecordingClient(base_url="http://127.0.0.1:18766", token="tok")
    res = await client.docker_update("genie_tts", image="genie:new", approved=True, health_timeout_sec=60)
    assert res["updated"] is True
    assert captured["timeout"] == 1200.0
    assert captured["path"] == "/v1/docker/genie_tts/update"

    st = await client.docker_status("genie_tts")
    assert st.desired_state == "stopped"
    assert st.manual_stopped is True
    assert st.protected is False


def test_phase1_unarchive_open_and_ws_direct_mode_and_sandbox_proxy_auth(tmp_path: Path) -> None:
    """驗證 Phase 1 解封為 open（SQLite 不炸 CHECK）、WS 直通模式零 Orchestrator 呼叫與舊 Proxy 404。"""
    from nyx.agent import AgentHost
    from nyx.agent.routing_policy import ThreeTierRouter, load_routing_policy
    from nyx.agent.runners import AgyCliRunner, DualEngineDispatcher, EngineRunResult, OpsPiRunner

    work_dir = tmp_path / "repo"
    work_dir.mkdir()
    dispatched: list[dict[str, Any]] = []
    llm_calls = 0

    class _CountingLLM(_DummyLLM):
        async def generate(self, messages: list[ChatMessage], **kwargs: Any) -> str:
            nonlocal llm_calls
            llm_calls += 1
            return "should-not-run-in-direct"

    class _FakePiRunner(OpsPiRunner):
        async def run(self, prompt: str, *, cwd: Path | str, **kwargs: Any) -> EngineRunResult:
            dispatched.append({"engine": "pi", "prompt": prompt, "cwd": str(cwd)})
            return EngineRunResult(
                engine="pi",
                ok=True,
                summary_3lines="pytest 驗證通過（3 passed）",
                raw_output="3 passed in 0.12s",
                exit_code=0,
            )

    class _FakeAgyRunner(AgyCliRunner):
        async def run(self, prompt: str, *, cwd: Path | str, **kwargs: Any) -> EngineRunResult:
            dispatched.append({"engine": "agy", "prompt": prompt, "cwd": str(cwd)})
            return EngineRunResult(
                engine="agy",
                ok=True,
                summary_3lines="AGY 執行完成",
                raw_output="AGY OK",
                exit_code=0,
            )

    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        agent_allowed_cwds=str(work_dir),
        tts_enabled=False,
        enable_trend_radar=False,
    )
    counting_llm = _CountingLLM()
    dispatcher = DualEngineDispatcher(
        router=ThreeTierRouter(load_routing_policy()),
        pi_runner=_FakePiRunner(),
        agy_runner=_FakeAgyRunner(),
    )
    host = AgentHost(
        db_path=tmp_path / "agent.db",
        llm_provider=counting_llm,
        bg_llm_provider=counting_llm,
        allowed_cwds=[work_dir],
        dual_dispatcher=dispatcher,
    )
    app = create_app(settings=settings, provider=counting_llm, agent_host=host)

    with TestClient(app) as client:
        # 1. 建立 -> 封存 -> 恢復開啟（status='open'）必須通過 Pydantic 與 SQLite CHECK
        proj_id = client.post(
            "/api/agent/projects",
            json={"title": "直通測試項目", "cwd": str(work_dir)},
        ).json()["project"]["id"]
        assert client.patch(f"/api/agent/projects/{proj_id}", json={"status": "archived"}).status_code == 200
        reopen = client.patch(f"/api/agent/projects/{proj_id}", json={"status": "open"})
        assert reopen.status_code == 200
        assert reopen.json()["project"]["lifecycle"] == "open"

        # 2. WS 直通模式：直接派送給雙引擎，Orchestrator LLM 呼叫次數必須為 0
        with client.websocket_connect(f"/ws/agent/{proj_id}") as ws:
            ws.send_json(
                {
                    "type": "message",
                    "content": "請幫我跑 pytest 驗證單元測試",
                    "preferred_engine": "pi",
                    "dispatch_mode": "direct",
                }
            )
            events: list[dict[str, Any]] = []
            while True:
                ev = ws.receive_json()
                events.append(ev)
                if ev["type"] == "done":
                    break
        assert llm_calls == 0
        assert len(dispatched) == 1
        assert dispatched[0]["engine"] == "pi"
        assert any(e["type"] == "job_update" and e["status"] == "done" for e in events)

        # 3. 方案 C 已徹底移除 /api/sandbox/llm/v1/chat/completions（必須回傳 404）
        r_gone = client.post(
            "/api/sandbox/llm/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
        assert r_gone.status_code == 404


# ===========================================================================
# 審計補救驗證：P0 防靜默假成功、TTS 409 透傳、Ops 持久化/logs/stats、Skill AST 與唯讀卷
# ===========================================================================


def test_p0_anti_fake_success_welcome_idle_guard() -> None:
    """驗證 P0 防靜默造假成功輔助函式：歡迎頁空白畫面必須被辨識，真實輸出則放行。"""
    from nyx.agent.orchestrator import is_welcome_only_output

    codex_welcome = (
        "╭──────────────────────────────────────────────╮\n"
        "│ >_ OpenAI Codex (v0.118.0)                   │\n"
        "│ model: gpt-5.3-codex                         │\n"
        "│ directory: ~/projects/nyx-smoke              │\n"
        "╰──────────────────────────────────────────────╯\n"
        "Tip: Use /help for shortcuts\n"
        "› Ask anything\n"
    )
    assert is_welcome_only_output(codex_welcome) is True
    assert is_welcome_only_output("tank@auto-2026 12.4M\ntank/media@auto-2026 4.1M") is False


@pytest.mark.asyncio
async def test_phase2_tts_lifecycle_409_conflict_and_manual_false_idle_stop(tmp_path: Path) -> None:
    """驗證 TTSLifecycleController 遇 409 Conflict 保留原狀態不變 error，且閒置/待機停機傳 manual=False。"""
    from nyx.ops.client import OpsBridgeClient, OpsBridgeConflictError
    from nyx.tts.lifecycle import OpsBridgeTTSLifecycleController, TTSContainerConflictError

    stop_calls: list[dict[str, Any]] = []
    raise_conflict = [True]

    class _FakeOps(OpsBridgeClient):
        async def docker_start(self, service_id: str) -> Any:
            if raise_conflict[0]:
                raise OpsBridgeConflictError("容器正在執行維運更新（409 Conflict）")
            return await super().docker_start(service_id)

        async def docker_stop(self, service_id: str, *, timeout_sec: int = 10, manual: bool = True) -> Any:
            stop_calls.append({"service_id": service_id, "manual": manual})
            from nyx.ops.client import DockerServiceStatus

            return DockerServiceStatus(service_id=service_id, state="exited", running=False, manual_stopped=manual)

    now = [1000.0]
    ops = _FakeOps(base_url="http://127.0.0.1:18766", token="tok")
    ctrl = OpsBridgeTTSLifecycleController(
        ops_client=ops,
        tts_provider_getter=lambda: None,
        service_id="genie_tts",
        idle_stop_sec=60,
        clock=lambda: now[0],
    )
    ctrl._state = "stopped"

    # 1. 409 Conflict 必須原封不動拋 409 且狀態維持 stopped（絕不變成 error）
    with pytest.raises(TTSContainerConflictError) as exc_info:
        await ctrl.power("start")
    assert exc_info.value.status_code == 409
    assert ctrl.container_state == "stopped"

    # 2. 閒置自動休眠與待機停機必須傳 manual=False
    ctrl._state = "running"
    ctrl._last_active_epoch = 900.0
    assert await ctrl.check_idle_once() is True
    assert stop_calls[-1] == {"service_id": "genie_tts", "manual": False}

    ctrl._state = "running"
    await ctrl.stop_for_standby()
    assert stop_calls[-1] == {"service_id": "genie_tts", "manual": False}


def test_phase2_ops_bridge_persistence_logs_stats_and_no_healthcheck_observe(tmp_path: Path) -> None:
    """驗證 Ops Bridge 狀態持久化、脫敏日誌、資源 stats、無 Healthcheck 穩定觀察期與強制 compose_dir。"""
    state_file = tmp_path / "ops_state.json"

    class _FullExec(_MutableDockerExecutor):
        def logs(self, container_name: str, *, tail: int = 100) -> str:
            return "INFO boot\nAuthorization: Bearer topsecret123456\nOPENAI_API_KEY=sk-live1234567890"

        def stats(self, container_name: str) -> dict[str, Any]:
            return {"cpu_percent": "2.50%", "mem_usage": "120MiB / 1GiB", "mem_percent": "11.7%", "pids": "14"}

    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token="tok",
        docker_enabled=True,
        state_file=str(state_file),
        docker_services={
            "genie_tts": ops_bridge_mod.DockerServiceSpec(service_id="genie_tts", container_name="genie-tts-nas")
        },
    )
    now = [2000.0]
    exec1 = _FullExec(running=True, health="none")
    mod1 = ops_bridge_mod.DockerModule(
        cfg,
        exec1,
        clock=lambda: now[0],
        wall_clock=lambda: now[0],
        sleep_fn=lambda sec: now.__setitem__(0, now[0] + sec),
        no_healthcheck_observe_sec=10.0,
    )
    reg1 = ops_bridge_mod.CapabilityRegistry()
    mod1.register(reg1)
    app1 = ops_bridge_mod.OpsBridgeApp(cfg, docker_executor=exec1)
    app1.registry = reg1
    auth = "Bearer tok"

    # 1. 手動停機寫入持久化檔，新實例重啟後仍保持 manual_stopped=True
    assert app1.handle_request("POST", "/ops/docker/genie_tts/stop", auth_header=auth, raw_body=b'{"manual": true}')[0] == 200
    assert state_file.is_file()

    mod2 = ops_bridge_mod.DockerModule(
        cfg,
        exec1,
        clock=lambda: now[0],
        wall_clock=lambda: now[0],
        sleep_fn=lambda sec: now.__setitem__(0, now[0] + sec),
        no_healthcheck_observe_sec=10.0,
    )
    reg2 = ops_bridge_mod.CapabilityRegistry()
    mod2.register(reg2)
    app2 = ops_bridge_mod.OpsBridgeApp(cfg, docker_executor=exec1)
    app2.registry = reg2
    st_res, body_res = app2.handle_request("GET", "/ops/docker/genie_tts/status", auth_header=auth)
    assert st_res == 200 and body_res["manual_stopped"] is True

    # 2. 脫敏日誌與資源 stats
    st_log, body_log = app2.handle_request("GET", "/ops/docker/genie_tts/logs?tail=50", auth_header=auth)
    assert st_log == 200
    assert "topsecret123456" not in body_log["logs"]
    assert "sk-live1234567890" not in body_log["logs"]
    assert "[REDACTED]" in body_log["logs"]

    st_stats, body_stats = app2.handle_request("GET", "/ops/docker/genie_tts/stats", auth_header=auth)
    assert st_stats == 200 and body_stats["stats"]["cpu_percent"] == "2.50%"

    # 3. 無 HEALTHCHECK 容器更新時必須經過 10 秒穩定觀察期才通過
    app2.handle_request("POST", "/ops/docker/genie_tts/start", auth_header=auth)
    t_before = now[0]
    st_upd, body_upd = app2.handle_request(
        "POST",
        "/ops/docker/genie_tts/update",
        auth_header=auth,
        raw_body=b'{"approved": true, "image": "genie:v2", "poll_interval_sec": 5}',
    )
    assert st_upd == 200 and body_upd["updated"] is True
    assert (now[0] - t_before) >= 10.0

    # 4. 真實 SubprocessDockerExecutor 未設 compose_dir 時拒絕假更新
    real_mod = ops_bridge_mod.DockerModule(cfg, ops_bridge_mod.SubprocessDockerExecutor())
    real_reg = ops_bridge_mod.CapabilityRegistry()
    real_mod.register(real_reg)
    real_app = ops_bridge_mod.OpsBridgeApp(cfg)
    real_app.registry = real_reg
    st_no_cdir, b_no_cdir = real_app.handle_request(
        "POST",
        "/ops/docker/genie_tts/update",
        auth_header=auth,
        raw_body=b'{"approved": true}',
    )
    assert st_no_cdir == 400 and b_no_cdir["error"]["code"] == "COMPOSE_DIR_REQUIRED"


def test_phase3_skill_readonly_ast_audit_and_container_exec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """驗證 SkillExportGateway 唯讀模式不呼 mkdir、靜態 AST 擋危險 tool.py、合法 tool 隔離執行與 docker exec 編排。"""
    skills_root = tmp_path / "exports" / "skills"
    gw = SkillExportGateway(skills_root)

    # 1. 危險 tool.py（含 os.system）審核必須被阻擋
    bad_dir = gw.staging_dir / "bad_skill"
    bad_dir.mkdir(parents=True)
    (bad_dir / "SKILL.md").write_text("# Bad\n", encoding="utf-8")
    (bad_dir / "tool.py").write_text("import os\nos.system('id')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="靜態安全檢查未通過"):
        gw.approve_skill("bad_skill")

    # 2. 安全 tool.py 通過審核並可在唯讀模式（絕不 mkdir）下讀取與隔離執行
    good_dir = gw.staging_dir / "echo_tool"
    good_dir.mkdir(parents=True)
    (good_dir / "SKILL.md").write_text("# Echo Tool\n", encoding="utf-8")
    (good_dir / "tool.py").write_text(
        "import json, sys\ndata = json.loads(sys.stdin.read() or '{}')\nprint(json.dumps({'echo': data.get('msg')}))\n",
        encoding="utf-8",
    )
    art = gw.approve_skill("echo_tool")
    assert art.has_tool_py is True

    # 確保 readonly=True 初始化絕不呼叫 Path.mkdir
    def _forbid_mkdir(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("Read-only file system")

    monkeypatch.setattr(Path, "mkdir", _forbid_mkdir)
    ro_gw = SkillExportGateway(skills_root, readonly=True)
    assert len(ro_gw.list_skills(stage="published")) == 1
    assert ro_gw.list_skills(stage="staging") == []
    inv = ro_gw.invoke_published_tool("echo_tool", {"msg": "sandbox-safe"})
    assert inv["ok"] is True and inv["result"] == {"echo": "sandbox-safe"}


# ===========================================================================
# 自然語言 Docker 維運端到端驗收（AgentHost ⇄ Host Ops Bridge ＋ 審批卡片 ＋ 零 WOL）
# ===========================================================================


def test_natural_language_docker_ops_readonly_approval_flow_and_zero_wol(tmp_path: Path) -> None:
    """驗證自然語言查容器日誌/stats、觸發 L2 更新審批卡片並核准執行、DIUN 連動與嚴格零 WOL 暴露。"""
    from nyx.agent import AgentHost
    from nyx.llm.types import StreamEvent, ToolCall
    from nyx.ops.client import DockerServiceStatus, OpsBridgeClient, OpsBridgeHealth

    work_dir = tmp_path / "repo"
    work_dir.mkdir()
    seen_tool_names: set[str] = set()
    ops_calls: list[tuple[str, Any]] = []

    class _FakeOpsBridge(OpsBridgeClient):
        async def health(self) -> OpsBridgeHealth:
            return OpsBridgeHealth(
                ok=True,
                enabled=True,
                capabilities={
                    "docker": {"enabled": True, "services": ["kazumi-web", "suwayomi", "sidestore-vpn"]},
                    "wol": {"enabled": True, "devices": ["gaming-pc"]},
                },
            )

        async def docker_status(self, service_id: str) -> DockerServiceStatus:
            ops_calls.append(("status", service_id))
            return DockerServiceStatus(
                service_id=service_id,
                state="running",
                running=True,
                health="healthy",
                desired_state="running",
                manual_stopped=False,
                protected=(service_id == "sidestore-vpn"),
            )

        async def docker_stats(self, service_id: str) -> dict[str, Any]:
            ops_calls.append(("stats", service_id))
            return {"service_id": service_id, "stats": {"cpu_percent": "12.4%", "mem_usage": "210MiB / 1GiB"}}

        async def docker_logs(self, service_id: str, *, tail: int = 100) -> dict[str, Any]:
            ops_calls.append(("logs", (service_id, tail)))
            return {"service_id": service_id, "tail": tail, "logs": "WARN upstream timeout on /api"}

        async def docker_update(
            self,
            service_id: str,
            *,
            image: str = "",
            approved: bool = False,
            health_timeout_sec: int = 60,
            timeout_sec: float = 600.0,
        ) -> dict[str, Any]:
            ops_calls.append(("update", (service_id, image, approved)))
            return {
                "service_id": service_id,
                "action": "update",
                "updated": True,
                "rolled_back": False,
                "recreate_mode": "compose_up",
                "old_digest": "sha256:old_suwayomi",
                "state": "running",
                "running": True,
                "health": "healthy",
            }

    rounds: list[list[StreamEvent]] = [
        # 回合 1（查 kazumi-web 為什麼卡住）：呼叫 stats + logs
        [
            StreamEvent.from_tool_call(ToolCall(id="c1", name="ops_docker_stats", arguments={"service_id": "kazumi-web"})),
            StreamEvent.from_tool_call(
                ToolCall(id="c2", name="ops_docker_logs", arguments={"service_id": "kazumi-web", "tail": 40})
            ),
        ],
        [StreamEvent.text_delta("已查完 kazumi-web：CPU 12.4%、記憶體 210MiB，近期日誌顯示 upstream timeout。")],
        # 回合 2（幫我更新 suwayomi）：查 DIUN 後呼叫 ops_request_docker_action 彈審批卡
        [StreamEvent.from_tool_call(ToolCall(id="c3", name="ops_list_diun_updates", arguments={"pending_only": True}))],
        [
            StreamEvent.from_tool_call(
                ToolCall(
                    id="c4",
                    name="ops_request_docker_action",
                    arguments={
                        "action": "update",
                        "service_id": "suwayomi",
                        "notice_id": "diun_1",
                        "reason": "核准更新 suwayomi 至最新映像（含 60s Healthcheck 失敗自動 Rollback）",
                    },
                )
            )
        ],
        [StreamEvent.text_delta("已彈出 suwayomi 的 L2 更新審批卡片，點擊核准後立即執行。")],
        # 回合 3（嘗試更新受保護容器 sidestore-vpn）：應被保護名單直接攔截不建卡
        [
            StreamEvent.from_tool_call(
                ToolCall(
                    id="c5",
                    name="ops_request_docker_action",
                    arguments={"action": "update", "service_id": "sidestore-vpn", "reason": "測試保護名單"},
                )
            )
        ],
        [StreamEvent.text_delta("sidestore-vpn 位於受保護名單，已攔截禁止更新。")],
    ]

    class _ScriptedOpsLLM(_DummyLLM):
        async def stream_events(
            self,
            messages: Any,
            *,
            system_instruction: str | None = None,
            options: Any = None,
        ) -> AsyncIterator[StreamEvent]:
            if options is not None and getattr(options, "tools", None):
                for t in options.tools:
                    seen_tool_names.add(t.name)
            evs = rounds.pop(0) if rounds else [StreamEvent.text_delta("ok")]
            for ev in evs:
                yield ev

    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_ops_nl.db",
        llm_ops_db_path=tmp_path / "llm_ops_nl.db",
        agent_db_path=tmp_path / "agent_ops_nl.db",
        media_dir=tmp_path / "media",
        agent_allowed_cwds=str(work_dir),
        diun_webhook_token="diun-nl-tok",
        tts_enabled=False,
        enable_trend_radar=False,
    )
    scripted_llm = _ScriptedOpsLLM()
    fake_ops = _FakeOpsBridge(base_url="http://127.0.0.1:18766", token="ops-tok")
    host = AgentHost(
        db_path=tmp_path / "agent_ops_nl.db",
        llm_provider=scripted_llm,
        bg_llm_provider=scripted_llm,
        allowed_cwds=[work_dir],
    )
    app = create_app(
        settings=settings,
        provider=scripted_llm,
        agent_host=host,
        ops_bridge_client=fake_ops,
    )

    with TestClient(app) as client:
        # 先塞一筆 DIUN 更新通知
        assert (
            client.post(
                "/api/ops/diun/webhook",
                headers={"Authorization": "Bearer diun-nl-tok"},
                json={"image": "ghcr.io/suwayomi/suwayomi-server:stable", "metadata": {"ctn_names": "suwayomi"}},
            ).status_code
            == 202
        )

        proj_id = client.post(
            "/api/agent/projects",
            json={"title": "Docker 維運測試", "cwd": str(work_dir)},
        ).json()["project"]["id"]

        def _recv_until_done(ws_obj: Any, *, max_events: int = 30) -> list[dict[str, Any]]:
            collected: list[dict[str, Any]] = []
            for _ in range(max_events):
                ev = ws_obj.receive_json()
                collected.append(ev)
                if ev.get("type") == "error":
                    raise AssertionError(f"WS 收到非預期錯誤事件：{ev}")
                if ev.get("type") == "done":
                    return collected
            raise AssertionError(f"超過 {max_events} 筆事件仍未收到 done：{collected}")

        with client.websocket_connect(f"/ws/agent/{proj_id}?dispatch_mode=direct") as ws:
            # 1. 即使前端開著 direct 直通模式，問 kazumi-web 為什麼卡住也要智慧分流去查 Ops stats/logs
            ws.send_json({"type": "message", "content": "查 kazumi-web 為什麼卡住，看一下日誌", "dispatch_mode": "direct"})
            evs1 = _recv_until_done(ws)
            assert any("upstream timeout" in (e.get("text") or e.get("content") or "") for e in evs1)
            assert ("stats", "kazumi-web") in ops_calls
            assert ("logs", ("kazumi-web", 40)) in ops_calls
            # 嚴格紅線：傳給 LLM 的工具清單中絕不可有任何 WOL 工具
            assert "ops_docker_stats" in seen_tool_names
            assert "ops_request_docker_action" in seen_tool_names
            assert not any("wol" in name.lower() for name in seen_tool_names)

            # 2. 自然語言「幫我更新 suwayomi」-> 彈互動審批卡片（尚未核准前絕不執行 update）
            ws.send_json({"type": "message", "content": "幫我更新 suwayomi", "dispatch_mode": "direct"})
            evs2 = _recv_until_done(ws)
            approvals = [e for e in evs2 if e["type"] == "approval_request"]
            assert len(approvals) == 1
            job_id = approvals[0]["job_id"]
            assert approvals[0]["engine"] == "ops_bridge"
            assert not any(k == "update" for k, _ in ops_calls)

            # 3. 網頁點「核准執行」-> 立即回傳 running（不阻塞 HTTP），背景完成 docker_update 後推送 done 並標記 DIUN applied
            dec = client.post(f"/api/agent/jobs/{job_id}/decision", json={"decision": "approved"})
            assert dec.status_code == 200
            assert dec.json()["job"]["status"] in ("running", "done")

            # 等待背景 Ops 任務完成並推送 WS job_update / done
            evs_after = _recv_until_done(ws)
            assert evs_after[-1]["dynamic_state"] == "idle"
            assert ("update", ("suwayomi", "", True)) in ops_calls

            diun_after = client.get("/api/ops/diun/updates").json()["updates"]
            assert diun_after[0]["state"] == "applied"

            # 4. 受保護容器 sidestore-vpn -> 直接被攔截，不可產生審批卡
            ws.send_json({"type": "message", "content": "幫我更新 sidestore-vpn", "dispatch_mode": "direct"})
            evs3 = _recv_until_done(ws)
            assert not any(e["type"] == "approval_request" for e in evs3)


@pytest.mark.asyncio
async def test_agent_db_legacy_migration_allows_open_and_ops_bridge(tmp_path: Path) -> None:
    """驗證舊版 agent.db（無 'open' 與 'ops_bridge' CHECK 約束）啟動時冪等遷移且舊資料零遺失。"""
    import aiosqlite
    from nyx.agent.database import AgentDatabase
    from nyx.agent.store import AgentStore

    db_path = tmp_path / "legacy_agent.db"
    async with aiosqlite.connect(db_path) as conn:
        await conn.executescript(
            """
            CREATE TABLE agent_projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active', 'waiting_approval', 'completed', 'failed', 'archived')),
                cwd TEXT NOT NULL,
                source_character_id TEXT,
                herdr_workspace_id TEXT,
                active_panes_json TEXT NOT NULL DEFAULT '{}',
                tech_summary TEXT NOT NULL DEFAULT '',
                brief_for_chat TEXT NOT NULL DEFAULT '',
                summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
                last_active_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE agent_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'orchestrator', 'worker', 'system')),
                engine TEXT CHECK(engine IS NULL OR engine IN ('codex', 'pi', 'agy', 'herdr_cmd')),
                content TEXT NOT NULL,
                meta_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES agent_projects(id) ON DELETE CASCADE
            );
            CREATE TABLE agent_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL,
                engine TEXT NOT NULL CHECK(engine IN ('codex', 'pi', 'agy', 'herdr_cmd')),
                pane_id TEXT,
                prompt_text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK(status IN ('queued', 'running', 'blocked', 'awaiting_approval', 'done', 'failed', 'cancelled')),
                risk_reason TEXT NOT NULL DEFAULT '',
                approval_payload_json TEXT NOT NULL DEFAULT '{}',
                approval_decision TEXT,
                approval_note TEXT NOT NULL DEFAULT '',
                approved_at TEXT,
                result_summary TEXT NOT NULL DEFAULT '',
                error_message TEXT NOT NULL DEFAULT '',
                started_at TEXT,
                finished_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES agent_projects(id) ON DELETE CASCADE
            );
            INSERT INTO agent_projects (title, status, cwd, last_active_at, created_at, updated_at)
            VALUES ('舊項目', 'active', '/srv/docker/compose/nyx', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z');
            """
        )
        await conn.commit()

    async with AgentDatabase(db_path) as db:
        store = AgentStore(db)
        old_proj = await store.get_project(1)
        assert old_proj is not None and old_proj.title == "舊項目"
        reopened = await store.update_project(1, status="open")
        assert reopened is not None and reopened.status == "open"
        ops_job = await store.create_job(1, engine="ops_bridge", prompt_text="ops_bridge:update:suwayomi", status="awaiting_approval")
        assert ops_job.engine == "ops_bridge"
        ops_msg = await store.add_message(1, role="system", engine="ops_bridge", content="審批已建立")
        assert ops_msg.engine == "ops_bridge"


def test_ops_bridge_sanitized_stderr_and_env_permission_hint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """驗證 SubprocessDockerExecutor 失敗時會回傳已脫敏之 stderr 摘要，且 .env permission denied 會附精準診斷提示。"""
    import subprocess

    compose_dir = tmp_path / "suwayomi"
    compose_dir.mkdir()
    executor = ops_bridge_mod.SubprocessDockerExecutor(docker_bin="docker")

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=1,
            stdout="",
            stderr=(
                "WARN[0000] token=sk-secret999999999\n"
                "open /srv/docker/compose/suwayomi/.env: permission denied\n"
            ),
        )

    monkeypatch.setattr(ops_bridge_mod.subprocess, "run", _fake_run)
    with pytest.raises(ops_bridge_mod.CommandExecutionError) as exc_info:
        executor.pull_and_recreate(
            "suwayomi",
            "",
            start_after=True,
            compose_dir=str(compose_dir),
            compose_service="suwayomi",
            compose_file="docker-compose.yml",
        )
    msg = str(exc_info.value)
    assert "permission denied" in msg
    assert "CAP_DAC_READ_SEARCH" in msg
    assert "sk-secret999999999" not in msg


def test_ops_bridge_state_file_prefers_systemd_state_dir_and_avoids_readonly_etc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """驗證 STATE_DIRECTORY 優先使用，且當設定目錄不可寫時不嘗試寫入該目錄（避免 /etc/nyx PermissionError）。"""
    cfg_dir = tmp_path / "etc_nyx"
    cfg_dir.mkdir()
    cfg_file = cfg_dir / "ops-bridge.config.json"
    cfg_file.write_text('{"docker": {"enabled": true, "services": {}}}', encoding="utf-8")

    # 1. systemd StateDirectory 注入時優先使用
    state_dir = tmp_path / "var_lib_state"
    cfg1 = ops_bridge_mod.OpsBridgeConfig.from_file_and_env(
        config_path=cfg_file,
        environ={"OPS_BRIDGE_TOKEN": "tok", "STATE_DIRECTORY": str(state_dir)},
    )
    assert Path(cfg1.state_file) == state_dir / "ops_bridge_state.json"

    # 2. 無 STATE_DIRECTORY 且設定目錄唯讀時，回退至 XDG_STATE_HOME/nyx/ops_bridge_state.json
    xdg_state = tmp_path / "xdg_state"
    monkeypatch.setattr(ops_bridge_mod.os, "access", lambda _p, _m: False)
    cfg2 = ops_bridge_mod.OpsBridgeConfig.from_file_and_env(
        config_path=cfg_file,
        environ={"OPS_BRIDGE_TOKEN": "tok", "XDG_STATE_HOME": str(xdg_state)},
    )
    assert Path(cfg2.state_file) == xdg_state / "nyx" / "ops_bridge_state.json"


def test_ops_bridge_compose_label_autodiscovery_multi_files_and_digest_change(tmp_path: Path) -> None:
    """驗證未手填 compose_dir 時可從容器 Labels 自動解析（受 allowed_compose_roots 保護）並回傳 digest_changed。"""
    allowed_root = tmp_path / "compose"
    app_dir = allowed_root / "kazumi"
    app_dir.mkdir(parents=True)
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir(parents=True)

    class _LabelAwareExecutor(_MutableDockerExecutor):
        def __init__(self, meta_map: dict[str, dict[str, str]]) -> None:
            super().__init__(running=True, health="healthy", digest="sha256:old_111")
            self.meta_map = meta_map
            self.recreate_kwargs: list[dict[str, Any]] = []

        def get_compose_metadata(self, container_name: str) -> dict[str, str]:
            return dict(self.meta_map.get(container_name, {}))

        def pull_and_recreate(self, container_name: str, image: str, **kwargs: Any) -> None:
            self.recreate_kwargs.append({"container_name": container_name, "image": image, **kwargs})
            self.digest = "sha256:new_222"

    exec_mock = _LabelAwareExecutor(
        {
            "kazumi-web": {
                "compose_dir": str(app_dir),
                "compose_service": "kazumi-web",
                "compose_file": "docker-compose.yml,docker-compose.source.yml",
            },
            "rogue-app": {
                "compose_dir": str(outside_dir),
                "compose_service": "rogue",
                "compose_file": "docker-compose.yml",
            },
        }
    )
    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token="tok",
        docker_enabled=True,
        allowed_compose_roots=(str(allowed_root),),
        docker_services={
            "kazumi-web": ops_bridge_mod.DockerServiceSpec(
                service_id="kazumi-web",
                container_name="kazumi-web",
            ),
            "rogue-app": ops_bridge_mod.DockerServiceSpec(
                service_id="rogue-app",
                container_name="rogue-app",
            ),
        },
    )
    app = ops_bridge_mod.OpsBridgeApp(cfg, docker_executor=exec_mock)

    # 白名單內的 compose label 自動啟用 compose_up（含雙 compose 檔）並回報 digest_changed=True
    st, body = app.handle_request(
        "POST",
        "/ops/docker/kazumi-web/update",
        auth_header="Bearer tok",
        raw_body=b'{"approved": true, "health_timeout_sec": 5, "poll_interval_sec": 0.01}',
    )
    assert st == 200
    assert body["recreate_mode"] == "compose_up"
    assert body["old_digest"] == "sha256:old_111"
    assert body["new_digest"] == "sha256:new_222"
    assert body["digest_changed"] is True
    assert exec_mock.recreate_kwargs[-1]["compose_dir"] == str(app_dir)
    assert exec_mock.recreate_kwargs[-1]["compose_file"] == "docker-compose.yml,docker-compose.source.yml"

    # 多檔 compose_prefix 組裝驗證
    assert ops_bridge_mod.SubprocessDockerExecutor._compose_prefix(
        "docker-compose.yml,docker-compose.source.yml"
    ) == ["compose", "-f", "docker-compose.yml", "-f", "docker-compose.source.yml"]

    # 白名單外的 compose label 被 Fail-Closed 忽略，不得傳給 pull_and_recreate
    st2, body2 = app.handle_request(
        "POST",
        "/ops/docker/rogue-app/update",
        auth_header="Bearer tok",
        raw_body=b'{"approved": true, "health_timeout_sec": 5, "poll_interval_sec": 0.01}',
    )
    assert st2 == 200
    assert body2["recreate_mode"] == "restart_fallback"
    assert "compose_dir" not in exec_mock.recreate_kwargs[-1]


def test_ops_bridge_auto_discover_respects_protected_and_static_alias() -> None:
    """驗證 docker.auto_discover=True 可自動發現新容器，同時嚴守保護名單並與靜態別名共用鎖與狀態。"""

    class _DiscoverExecutor(_MutableDockerExecutor):
        def __init__(self) -> None:
            super().__init__(running=True, health="healthy")
            self.existing = {"genie-tts-nas", "immich_server", "immich_postgres"}

        def inspect(self, container_name: str) -> dict[str, Any]:
            if container_name not in self.existing:
                return {"state": "not_found", "running": False, "started_at": None, "health": "none"}
            return super().inspect(container_name)

        def list_containers(self) -> list[dict[str, str]]:
            return [{"name": n, "state": "running", "image": "img"} for n in sorted(self.existing)]

    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token="tok",
        docker_enabled=True,
        docker_auto_discover=True,
        docker_services={
            "genie_tts": ops_bridge_mod.DockerServiceSpec(
                service_id="genie_tts",
                container_name="genie-tts-nas",
            )
        },
    )
    app = ops_bridge_mod.OpsBridgeApp(cfg, docker_executor=_DiscoverExecutor())
    auth = "Bearer tok"

    # /health 列出靜態別名與新發現容器，但不重複列出已被 genie_tts 映射的 genie-tts-nas
    st_h, health = app.handle_request("GET", "/health")
    assert st_h == 200
    services = health["capabilities"]["docker"]["services"]
    assert "genie_tts" in services
    assert "genie-tts-nas" not in services
    assert "immich_server" in services
    assert health["capabilities"]["docker"]["auto_discover"] is True

    # 自動發現的非保護容器可查詢狀態
    st_im, body_im = app.handle_request("GET", "/ops/docker/immich_server/status", auth_header=auth)
    assert st_im == 200
    assert body_im["protected"] is False

    # 自動發現的受保護容器仍被禁止 auto-heal / update / stop
    st_pg_heal, _ = app.handle_request("POST", "/ops/docker/immich_postgres/auto-heal", auth_header=auth)
    assert st_pg_heal == 403
    st_pg_stop, _ = app.handle_request("POST", "/ops/docker/immich_postgres/stop", auth_header=auth)
    assert st_pg_stop == 403

    # 透過容器原名 genie-tts-nas 操作會對齊到靜態別名 genie_tts，共用同一份 manual_stopped 狀態
    st_stop, body_stop = app.handle_request(
        "POST",
        "/ops/docker/genie-tts-nas/stop",
        auth_header=auth,
        raw_body=b'{"manual": true}',
    )
    assert st_stop == 200
    assert body_stop["service_id"] == "genie_tts"
    st_alias, body_alias = app.handle_request("GET", "/ops/docker/genie_tts/status", auth_header=auth)
    assert st_alias == 200
    assert body_alias["manual_stopped"] is True


@pytest.mark.asyncio
async def test_ops_bridge_job_cancel_and_direct_mode_job_status_query(tmp_path: Path) -> None:
    """驗證 ops_bridge 任務取消與直通模式查詢 Job 狀態絕不誤派雙引擎。"""
    from nyx.agent.host import AgentHost
    from nyx.agent.routing_policy import ThreeTierRouter, load_routing_policy
    from nyx.agent.runners import AgyCliRunner, DualEngineDispatcher, EngineRunResult, OpsPiRunner

    dispatch_calls: list[str] = []

    class _TrackingPiRunner(OpsPiRunner):
        async def run(self, prompt: str, *, cwd: Path | str, **kwargs: Any) -> EngineRunResult:
            dispatch_calls.append(f"pi:{prompt}")
            return EngineRunResult(engine="pi", ok=True, summary_3lines="OK", raw_output="OK", exit_code=0)

    class _TrackingAgyRunner(AgyCliRunner):
        async def run(self, prompt: str, *, cwd: Path | str, **kwargs: Any) -> EngineRunResult:
            dispatch_calls.append(f"agy:{prompt}")
            return EngineRunResult(engine="agy", ok=True, summary_3lines="OK", raw_output="OK", exit_code=0)

    dispatcher = DualEngineDispatcher(
        router=ThreeTierRouter(load_routing_policy()),
        pi_runner=_TrackingPiRunner(),
        agy_runner=_TrackingAgyRunner(),
    )
    host = AgentHost(
        db_path=tmp_path / "agent_direct_query.db",
        allowed_cwds=[str(tmp_path)],
        dual_dispatcher=dispatcher,
    )
    await host.start()
    try:
        proj = await host.create_project(title="直通查進度與取消測試", cwd=str(tmp_path))
        ops_job = await host.store.create_job(
            proj.id,
            engine="ops_bridge",
            prompt_text="ops_bridge:update:immich_server",
            status="running",
            pane_id="docker:immich_server",
        )

        # 1. SQL 層 list_pollable_jobs 排除 ops_bridge
        pollable = await host.store.list_pollable_jobs()
        assert all(j.id != ops_job.id for j in pollable)

        # 2. 直通模式問「Job #1運行的如何？」-> 直接查 agent.db 回報，絕不派給雙引擎
        reply = await host.send_message(proj.id, f"Job #{ops_job.id}運行的如何？", dispatch_mode="direct")
        assert reply is not None
        assert f"Job #{ops_job.id}" in reply.content
        assert "執行中" in reply.content
        assert dispatch_calls == []

        # 3. 取消 ops_bridge 任務後狀態為 cancelled
        cancelled = await host.cancel_job(ops_job.id)
        assert cancelled.status == "cancelled"
    finally:
        await host.close()


def test_skill_approve_ignores_caches_and_hot_mounts_to_main_agent(tmp_path: Path) -> None:
    """驗證方案 C 下 staging（即使殘留 __pycache__ / .pytest_cache）核准上架後即時熱掛載給主 Agent，且舊 LLM Proxy 已 404。"""
    import asyncio
    from nyx.llm.types import ToolCall
    from nyx.tools.models import ToolContext

    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_sbx.db",
        llm_ops_db_path=tmp_path / "llm_ops_sbx.db",
        agent_db_path=tmp_path / "agent_sbx.db",
        media_dir=tmp_path / "media_sbx",
        sandbox_skills_root=tmp_path / "sandbox_skills",
        tts_enabled=False,
        enable_trend_radar=False,
    )
    app = create_app(settings=settings, provider=_DummyLLM())
    with TestClient(app) as client:
        # 舊沙盒 LLM Proxy 必須已移除（404）
        assert (
            client.post(
                "/api/sandbox/llm/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}]},
            ).status_code
            == 404
        )

        # 建立 staging 工具並故意塞入 __pycache__ 與 .pytest_cache（含頂層與子目錄）
        staging_root = tmp_path / "sandbox_skills" / "staging"
        (staging_root / "__pycache__").mkdir(parents=True)
        (staging_root / ".pytest_cache").mkdir(parents=True)
        staging_skill = staging_root / "demo-echo"
        staging_skill.mkdir(parents=True)
        (staging_skill / "__pycache__").mkdir()
        (staging_skill / "__pycache__" / "tool.cpython-313.pyc").write_bytes(b"00")
        (staging_skill / ".pytest_cache").mkdir()
        (staging_skill / ".pytest_cache" / "README.md").write_text("cache", encoding="utf-8")
        (staging_skill / "SKILL.md").write_text("# Demo Echo\n回傳測試文章", encoding="utf-8")
        (staging_skill / "manifest.json").write_text(
            '{"name": "demo-echo", "description": "測試回傳前 N 篇文章"}',
            encoding="utf-8",
        )
        (staging_skill / "tool.py").write_text(
            'import json, sys\n'
            'raw = sys.stdin.read().strip()\n'
            'args = json.loads(raw) if raw else {}\n'
            'print(json.dumps({"ok": True, "limit": args.get("limit", 10)}, ensure_ascii=False))\n',
            encoding="utf-8",
        )

        # 列表與預覽應忽略快取目錄，僅出現 demo-echo
        r_list = client.get("/api/sandbox/skills")
        assert r_list.status_code == 200
        staging_ids = [item["skill_id"] for item in r_list.json()["staging"]]
        assert staging_ids == ["demo-echo"]

        r_prev = client.get("/api/sandbox/skills/staging/demo-echo")
        assert r_prev.status_code == 200
        assert "SKILL.md" in r_prev.json()["files"]

        r_app = client.post("/api/sandbox/skills/demo-echo/approve")
        assert r_app.status_code == 200
        assert r_app.json()["approved"] is True
        published_dir = tmp_path / "sandbox_skills" / "published" / "demo-echo"
        assert not (published_dir / "__pycache__").exists()
        assert not (published_dir / ".pytest_cache").exists()

        # 主 Agent ToolRegistry 維持固定 5 支工具，但 delegate_to_agent_host 立刻可見 demo-echo 並隔離執行
        registry = app.state.nyx.tool_registry
        assert registry is not None
        assert len(registry.list_tools()) == 5
        delegate_spec = next(s for s in registry.list_specs() if s.name == "delegate_to_agent_host")
        assert "demo-echo" in delegate_spec.description

        res = asyncio.run(
            registry.execute(
                ToolCall(
                    id="tc_run",
                    name="delegate_to_agent_host",
                    arguments={"action": "run_skill", "skill_id": "demo-echo", "skill_arguments": {"limit": 7}},
                ),
                ToolContext(character_id="kuro"),
            )
        )
        assert not res.is_error
        assert "7" in res.output


def test_ops_bridge_docker_list_containers_and_host_health_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    """驗證 Ops Bridge 整併端點：/v1/docker/containers（嚴禁 Config.Env）、/v1/host/health（快取＋零 smartctl）與已移除之 /v1/sandbox/run。"""

    class _ListExec(_MutableDockerExecutor):
        def list_containers_summary(self) -> list[dict[str, Any]]:
            return [
                {
                    "id": "abc123456789",
                    "name": "nyx",
                    "image": "nyx:latest",
                    "state": "running",
                    "status": "Up 2 hours (healthy)",
                    "health": "healthy",
                    "running": True,
                    "Env": ["SECRET_API_KEY=should_never_leak"],
                },
                {
                    "id": "def987654321",
                    "name": "suwayomi",
                    "image": "ghcr.io/suwayomi/tachidesk:latest",
                    "state": "exited",
                    "status": "Exited (0) 5 minutes ago",
                    "health": "none",
                    "running": False,
                },
            ]

    collect_calls: list[str] = []

    class _FakeHostHealthCollector:
        def collect(self, *, zfs_pool: str) -> dict[str, Any]:
            collect_calls.append(zfs_pool)
            return {
                "generated_at": f"2026-12-13T12:00:{len(collect_calls):02d}+00:00",
                "zfs": {"pool": zfs_pool, "state": "ONLINE", "vdevs": [], "last_scrub": "none", "errors": "No known data errors"},
                "sanoid": {"total_snapshots": 120, "datasets": []},
                "services": {"smartd.service": "active", "sanoid.timer": "active"},
                "smartd_warnings": [],
                "smartd_journal_accessible": True,
            }

    now = [1000.0]
    cfg = ops_bridge_mod.OpsBridgeConfig(
        bind_host="127.0.0.1",
        port=18766,
        token="tok",
        docker_enabled=True,
        host_health_enabled=True,
        host_health_zfs_pool="tank",
        host_health_cache_ttl_sec=600.0,
    )
    app = ops_bridge_mod.OpsBridgeApp(
        cfg,
        docker_executor=_ListExec(),
        host_health_collector=_FakeHostHealthCollector(),
        host_health_clock=lambda: now[0],
    )
    auth = "Bearer tok"

    # 1. /v1/sandbox/run 已被徹底移除 -> 404
    st_sbx, _ = app.handle_request("POST", "/v1/sandbox/run", auth_header=auth, raw_body=b'{"prompt":"hi"}')
    assert st_sbx == 404

    # 2. GET /v1/docker/containers -> 僅含白名單欄位，嚴禁 Config.Env / Env
    st_c, body_c = app.handle_request("GET", "/v1/docker/containers", auth_header=auth)
    assert st_c == 200
    assert body_c["summary"]["total"] == 2
    assert body_c["summary"]["running"] == 1
    assert body_c["summary"]["exited"] == 1
    assert "SECRET_API_KEY" not in str(body_c)
    assert all("Env" not in c and "Config" not in c for c in body_c["containers"])

    # 3. GET /v1/host/health -> 命中 10 分鐘快取，?force=true 強制重新採樣
    st_h1, body_h1 = app.handle_request("GET", "/v1/host/health", auth_header=auth)
    assert st_h1 == 200
    assert body_h1["cached"] is False
    assert body_h1["smartd_journal_accessible"] is True
    assert len(collect_calls) == 1

    now[0] += 60.0
    st_h2, body_h2 = app.handle_request("GET", "/v1/host/health", auth_header=auth)
    assert st_h2 == 200
    assert body_h2["cached"] is True
    assert len(collect_calls) == 1

    st_h3, body_h3 = app.handle_request("GET", "/v1/host/health?force=true", auth_header=auth)
    assert st_h3 == 200
    assert body_h3["cached"] is False
    assert len(collect_calls) == 2

    # 4. 確認 SubprocessHostHealthCollector 絕不呼叫 smartctl（保護 -n standby 硬碟休眠）
    called_bins: list[str] = []

    def _fake_run_cmd(cmd: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
        called_bins.append(cmd[0])
        return 0, "", ""

    collector = ops_bridge_mod.SubprocessHostHealthCollector()
    monkeypatch.setattr(collector, "_run_cmd", _fake_run_cmd)
    collector.collect(zfs_pool="tank")
    assert "smartctl" not in called_bins
    assert "journalctl" in called_bins


def test_ops_bridge_agy_add_dir_staging_only_forbids_published(tmp_path: Path) -> None:
    """驗證 SubprocessAgentExecutor 僅允許透過 --add-dir 放行 staging/，嚴禁放行 published/ 或非 staging 目錄。"""
    staging_dir = tmp_path / "sandbox_skills" / "staging"
    published_dir = tmp_path / "sandbox_skills" / "published"
    staging_dir.mkdir(parents=True)
    published_dir.mkdir(parents=True)

    # 1. 合法 staging/ 目錄 -> AGY 指令應包含 --add-dir <staging_dir>
    ok_exec = ops_bridge_mod.SubprocessAgentExecutor(
        agy_cli_bin="/usr/local/bin/agy",
        skills_staging_dir=str(staging_dir),
    )
    cmd, _ = ok_exec.build_command(engine="agy", prompt="開發工具", agy_profile="proposal_diff")
    assert "--add-dir" in cmd
    idx = cmd.index("--add-dir")
    assert Path(cmd[idx + 1]).resolve() == staging_dir.resolve()
    assert cmd[-1].startswith("-p=")

    # 2. 嘗試放行 published/ -> 必須拋出 ForbiddenError
    bad_pub_exec = ops_bridge_mod.SubprocessAgentExecutor(
        agy_cli_bin="/usr/local/bin/agy",
        skills_staging_dir=str(published_dir),
    )
    with pytest.raises(ops_bridge_mod.ForbiddenError, match="published"):
        bad_pub_exec.build_command(engine="agy", prompt="開發工具", agy_profile="proposal_diff")

    # 3. 嘗試放行任意非 staging 目錄 -> 必須拋出 ForbiddenError
    other_dir = tmp_path / "etc_fake"
    other_dir.mkdir()
    bad_other_exec = ops_bridge_mod.SubprocessAgentExecutor(
        agy_cli_bin="/usr/local/bin/agy",
        skills_staging_dir=str(other_dir),
    )
    with pytest.raises(ops_bridge_mod.ForbiddenError, match="staging"):
        bad_other_exec.build_command(engine="agy", prompt="開發工具", agy_profile="proposal_diff")
