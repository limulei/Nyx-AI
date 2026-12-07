"""AgentHost Web REST API、WebSocket、日常角色交接與防 OOC 工具整合測試。

涵蓋驗證項目：
1. 設定檔與機密安全：`agent_db_path` / `agent_bridge_url` / `agent_allowed_cwds` / `agent_workspace_idle_minutes`
   與 `agent_bridge_token`（僅從 `.env.secrets` 載入、`repr=False`，且 `.env.example` 絕不含任何金鑰欄位）。
2. 日常角色邊界工具（`src/nyx/tools/agent_tools.py`）：
   - `handoff_to_agent_project` 與 `get_agent_projects_summary` 皆為 `ephemeral=True`。
   - `get_agent_projects_summary` 為 `risk_level="read_only"`，最多回傳 5 筆、嚴格白名單 5 欄位，附上防 OOC 提醒，
     絕不外洩目錄路徑、終端 log、程式碼或錯誤堆疊。
   - 日常聊天透過 `WS /ws/chat/{character_id}` 呼叫 `handoff_to_agent_project` 時，推送 `agent_handoff` 跳轉事件，
     於獨立 `agent.db` 建立項目並保留使用者原話，且 `nyx.db` 零污染（`incognito_routed=True`）。
3. 規格書第 6.1 節全套 REST API：
   `/api/agent/status`、`/api/agent/projects`（GET/POST）、`/api/agent/projects/{id}`（GET/PATCH）、
   `/api/agent/projects/{id}/messages`（GET）、`/api/agent/jobs/{id}/decision`（POST）、
   `/api/agent/jobs/{id}/cancel`（POST）、`/api/agent/notes`（GET/POST/PATCH/DELETE）。
4. 規格書第 6.2 節 `WS /ws/agent/{project_id}`：串流 `chunk`、`job_update`、`approval_request`、`done`、
   高風險預審核准與 `blocked` 補句透傳、任務取消與無效項目拒絕連線。
5. 前端 `static/index.html` 升級為 Agent 項目聊天室且 100% 保留既有日常／無痕／Live2D／TTS 元件。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from nyx.agent import AgentHost, HerdrBridgeClient
from nyx.config import Settings
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, StreamEvent, ToolCall
from nyx.tools.agent_tools import ANTI_OOC_REMINDER, create_agent_boundary_tools
from nyx.tools.models import ToolContext
from nyx.web import create_app


class _ScriptedLLMProvider(BaseLLMProvider):
    """可依序回放工具呼叫與文字串流事件的離線測試 Provider。"""

    def __init__(self, rounds: list[list[StreamEvent]]) -> None:
        self._rounds = list(rounds)
        self.calls: list[list[ChatMessage]] = []

    @property
    def provider_name(self) -> str:
        return "mock-agent-web"

    @property
    def model_name(self) -> str:
        return "mock-agent-web-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append(list(messages))
        return json.dumps(
            {
                "tech_summary": "已完成初版調整。",
                "brief_for_chat": "目前正在順手處理你交代的那件事，進展順利。",
            },
            ensure_ascii=False,
        )

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        async for ev in self.stream_events(
            messages, system_instruction=system_instruction, options=options
        ):
            if ev.kind == "text_delta" and ev.text:
                yield ev.text

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.calls.append(list(messages))
        events = (
            self._rounds.pop(0)
            if self._rounds
            else [StreamEvent.text_delta("[EMO:CALM] 收到，沒問題。")]
        )
        for ev in events:
            yield ev


def _build_mock_bridge_client() -> tuple[HerdrBridgeClient, dict[str, Any]]:
    """使用 httpx.MockTransport 建立完全離線的可觀測 Herdr Bridge 客戶端。"""
    state: dict[str, Any] = {
        "ws_seq": 0,
        "pane_seq": 0,
        "closed_workspaces": [],
        "dispatched": [],
        "responses": [],
        "cancelled_panes": [],
        "pane_statuses": {},
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method.upper()

        if method == "GET" and path == "/health":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "herdr_version": "0.9.1-mock",
                    "herdr_alive": True,
                    "supported_engines": ["codex", "pi"],
                },
            )

        if method == "POST" and path == "/workspaces/ensure":
            body = json.loads(request.content.decode("utf-8"))
            existing = body.get("existing_workspace_id")
            if existing:
                return httpx.Response(
                    200,
                    json={"workspace_id": existing, "reused": True, "cwd": body.get("cwd", "")},
                )
            state["ws_seq"] += 1
            ws_id = f"ws_mock_{state['ws_seq']}"
            return httpx.Response(
                200,
                json={"workspace_id": ws_id, "reused": False, "cwd": body.get("cwd", "")},
            )

        if method == "DELETE" and path.startswith("/workspaces/"):
            ws_id = path.split("/")[-1]
            state["closed_workspaces"].append(ws_id)
            return httpx.Response(200, json={"closed": True})

        if method == "POST" and path == "/panes/dispatch":
            body = json.loads(request.content.decode("utf-8"))
            state["pane_seq"] += 1
            pane_id = body.get("pane_id") or f"pane_mock_{state['pane_seq']}"
            state["dispatched"].append(body)
            state["pane_statuses"][pane_id] = "working"
            return httpx.Response(
                200,
                json={
                    "pane_id": pane_id,
                    "engine": body.get("engine", "codex"),
                    "status": "working",
                },
            )

        if method == "GET" and path.startswith("/panes/") and path.endswith("/status"):
            pane_id = path.split("/")[2]
            pane_status = state["pane_statuses"].get(pane_id, "working")
            return httpx.Response(
                200,
                json={
                    "pane_id": pane_id,
                    "status": pane_status,
                    "tail_text": "tests running...",
                    "updated_at": "2026-12-04T00:00:00+00:00",
                },
            )

        if method == "POST" and path.startswith("/panes/") and path.endswith("/respond"):
            pane_id = path.split("/")[2]
            body = json.loads(request.content.decode("utf-8"))
            state["responses"].append({"pane_id": pane_id, **body})
            state["pane_statuses"][pane_id] = "working"
            return httpx.Response(200, json={"accepted": True, "status": "working"})

        if method == "POST" and path.startswith("/panes/") and path.endswith("/cancel"):
            pane_id = path.split("/")[2]
            state["cancelled_panes"].append(pane_id)
            state["pane_statuses"][pane_id] = "idle"
            return httpx.Response(200, json={"cancelled": True})

        if method == "GET" and path == "/files/project-docs":
            return httpx.Response(
                200,
                json={"agents_md": "# AGENTS\n繁體中文", "progress_md": "# PROGRESS"},
            )

        return httpx.Response(404, json={"detail": f"mock route not found: {method} {path}"})

    async_client = httpx.AsyncClient(
        base_url="http://127.0.0.1:18765",
        transport=httpx.MockTransport(_handler),
    )
    bridge = HerdrBridgeClient(
        base_url="http://127.0.0.1:18765",
        token="mock-test-token-not-real",
        client=async_client,
    )
    return bridge, state


# =============================================================================
# 1. 設定檔與雙設定檔機密安全驗證
# =============================================================================


def test_agent_config_defaults_and_secret_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 AgentHost 設定欄位預設值、repr=False 隱蔽，以及 .env.example 絕不含金鑰欄位。"""
    for var in (
        "AGENT_DB_PATH",
        "AGENT_BRIDGE_URL",
        "AGENT_BRIDGE_TOKEN",
        "AGENT_ALLOWED_CWDS",
        "AGENT_WORKSPACE_IDLE_MINUTES",
    ):
        monkeypatch.delenv(var, raising=False)

    env_file = tmp_path / ".env"
    secrets_file = tmp_path / ".env.secrets"
    env_file.write_text(
        "AGENT_DB_PATH=data/custom_agent.db\n"
        "AGENT_BRIDGE_URL=http://127.0.0.1:18765\n"
        "AGENT_ALLOWED_CWDS=/srv/docker/compose/nyx, /home/nyxuser/projects\n"
        "AGENT_WORKSPACE_IDLE_MINUTES=45\n"
        "AGENT_BRIDGE_TOKEN=wrong-env-token\n",
        encoding="utf-8",
    )
    secrets_file.write_text(
        "AGENT_BRIDGE_TOKEN=secret-from-secrets-file\n",
        encoding="utf-8",
    )

    loaded = Settings(_env_file=(env_file, secrets_file), project_root=tmp_path)
    assert loaded.resolved_agent_db_path == (tmp_path / "data" / "custom_agent.db").resolve()
    assert loaded.agent_bridge_url == "http://127.0.0.1:18765"
    assert loaded.parsed_agent_allowed_cwds == [
        "/srv/docker/compose/nyx",
        "/home/nyxuser/projects",
    ]
    assert loaded.agent_workspace_idle_minutes == 45
    assert loaded.agent_bridge_token == "secret-from-secrets-file"
    # 機密欄位必須設為 repr=False，絕不可出現在 repr() 中
    assert "secret-from-secrets-file" not in repr(loaded)

    # 驗證預設值
    defaults = Settings(_env_file=None, project_root=tmp_path)
    assert defaults.resolved_agent_db_path == (tmp_path / "data" / "agent.db").resolve()
    assert defaults.agent_workspace_idle_minutes == 60
    assert defaults.agent_bridge_token == ""

    # 驗證 .env.example 僅含非機密欄位，嚴禁包含 AGENT_BRIDGE_TOKEN 或任何 API Key
    project_root = Settings(_env_file=None).project_root
    env_example = (project_root / ".env.example").read_text(encoding="utf-8")
    assert "AGENT_DB_PATH=" in env_example
    assert "AGENT_WORKSPACE_IDLE_MINUTES=" in env_example
    assert "AGENT_BRIDGE_TOKEN" not in env_example
    assert "GEMINI_API_KEY=" not in env_example
    assert "OPENAI_API_KEY=" not in env_example


# =============================================================================
# 2. 日常角色邊界工具（ephemeral=True + 防 OOC 唯讀摘要）
# =============================================================================


async def test_agent_boundary_tools_anti_ooc_and_ephemeral(tmp_path: Path) -> None:
    """驗證兩支日常角色邊界工具皆為 ephemeral=True，且摘要工具嚴格白名單、防 OOC 不外洩技術細節。"""
    work_dir = tmp_path / "repo_alpha"
    work_dir.mkdir()
    bridge, _ = _build_mock_bridge_client()

    async with AgentHost(
        db_path=tmp_path / "agent_tools.db",
        bridge_client=bridge,
        allowed_cwds=[work_dir],
        poll_interval_seconds=0,
        reaper_interval_seconds=0,
    ) as host:
        tools = {t.name: t for t in create_agent_boundary_tools(host)}
        assert set(tools.keys()) == {"handoff_to_agent_project", "get_agent_projects_summary"}
        assert tools["handoff_to_agent_project"].ephemeral is True
        assert tools["get_agent_projects_summary"].ephemeral is True
        assert tools["get_agent_projects_summary"].risk_level == "read_only"

        # 建立 7 筆項目並寫入含程式碼／路徑／堆疊的 tech_summary 與乾淨 brief_for_chat
        for idx in range(1, 8):
            proj = await host.create_project(title=f"項目 {idx}", cwd=str(work_dir))
            await host.store.update_project_summaries(
                proj.id,
                tech_summary=f"Traceback: KeyError in {work_dir}/secret_module_{idx}.py `rm -rf`",
                brief_for_chat=f"第 {idx} 件事正在順利推進中。",
                summarized_up_to_id=0,
            )

        ctx = ToolContext(character_id="kuro", extra={})
        raw_out = await tools["get_agent_projects_summary"].handler({"limit": 10}, ctx)
        assert isinstance(raw_out, str)
        # 最多只回傳 5 筆（最新 5 筆：項目 7 到 項目 3）
        assert "項目 #7" in raw_out
        assert "項目 #3" in raw_out
        assert "項目 #2" not in raw_out
        assert "項目 #1" not in raw_out
        # 必含防 OOC 提醒，且絕不透出 cwd 路徑、Traceback、程式碼或 tech_summary
        assert ANTI_OOC_REMINDER in raw_out
        assert "Traceback" not in raw_out
        assert "secret_module" not in raw_out
        assert str(work_dir) not in raw_out
        assert "rm -rf" not in raw_out


# =============================================================================
# 3. 日常聊天 WS /ws/chat/{character_id} 轉交卡片與 nyx.db 記憶零污染
# =============================================================================


def test_daily_chat_handoff_ws_event_and_memory_isolation(tmp_path: Path) -> None:
    """日常角色呼叫 handoff_to_agent_project 時推送 agent_handoff 卡片、寫入 agent.db 且不污染 nyx.db。"""
    work_dir = tmp_path / "nyx_workspace"
    work_dir.mkdir()
    bridge, _ = _build_mock_bridge_client()

    base = Settings(_env_file=None)
    test_settings = Settings(
        _env_file=None,
        project_root=base.project_root,
        characters_dir=base.resolved_characters_dir,
        db_path=tmp_path / "nyx_isolated.db",
        agent_db_path=tmp_path / "agent_isolated.db",
        media_dir=tmp_path / "media",
        agent_allowed_cwds=str(work_dir),
    )

    daily_provider = _ScriptedLLMProvider(
        rounds=[
            # Round 1: 日常角色偵測到開發需求 -> 呼叫 handoff_to_agent_project
            [
                StreamEvent.from_tool_call(
                    ToolCall(
                        id="call_handoff_1",
                        name="handoff_to_agent_project",
                        arguments={
                            "title": "排查登入 500 錯誤並補單元測試",
                            "raw_user_message": "幫我修一下登入 API 的 500 錯誤，順便補測試",
                        },
                    )
                )
            ],
            # Round 2: 維持日常角色口吻回覆
            [StreamEvent.text_delta("[EMO:SMIRK] 好啦，這種寫程式的活我幫你開好獨立項目了，點卡片就能直接過去。")],
        ]
    )

    host = AgentHost(
        db_path=tmp_path / "agent_isolated.db",
        llm_provider=daily_provider,
        bg_llm_provider=daily_provider,
        bridge_client=bridge,
        allowed_cwds=[work_dir],
        poll_interval_seconds=0,
        reaper_interval_seconds=0,
    )

    app = create_app(
        settings=test_settings,
        provider=daily_provider,
        summarizer_provider=daily_provider,
        agent_host=host,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "幫我修一下登入 API 的 500 錯誤，順便補測試", "mode": "chat"})
            events: list[dict[str, Any]] = []
            while True:
                ev = ws.receive_json()
                events.append(ev)
                if ev["type"] == "done":
                    break

        handoff_events = [e for e in events if e["type"] == "agent_handoff"]
        assert len(handoff_events) == 1
        handoff_ev = handoff_events[0]
        assert isinstance(handoff_ev["project_id"], int)
        assert handoff_ev["title"] == "排查登入 500 錯誤並補單元測試"
        assert handoff_ev["cwd"] == str(work_dir.resolve())
        assert handoff_ev["summary"]

        done_ev = [e for e in events if e["type"] == "done"][0]
        # 標記 ephemeral=True -> 不寫入日常記憶表
        assert done_ev["incognito_routed"] is True
        assert done_ev["session_id"] is None

        # 驗證 nyx.db 完全沒有建立空 Session 或寫入該開發需求
        assert client.get("/api/sessions/kuro").json()["sessions"] == []

        # 驗證 agent.db 已正確建立項目並保存使用者原話
        proj_id = handoff_ev["project_id"]
        msgs_res = client.get(f"/api/agent/projects/{proj_id}/messages")
        assert msgs_res.status_code == 200
        msgs = msgs_res.json()["messages"]
        assert any("登入 API 的 500 錯誤" in m["content"] for m in msgs)


# =============================================================================
# 4. REST API（6.1）完整測試：status / projects / messages / notes
# =============================================================================


def test_agent_rest_api_projects_notes_status(tmp_path: Path) -> None:
    """驗證 /api/agent/status、projects CRUD、封存回收 workspace 與 agent_notes 全套 CRUD。"""
    allowed_dir = tmp_path / "allowed_repo"
    allowed_dir.mkdir()
    forbidden_dir = tmp_path / "forbidden_outside"
    forbidden_dir.mkdir()

    bridge, bridge_state = _build_mock_bridge_client()
    base = Settings(_env_file=None)
    test_settings = Settings(
        _env_file=None,
        project_root=base.project_root,
        characters_dir=base.resolved_characters_dir,
        db_path=tmp_path / "nyx_rest.db",
        agent_db_path=tmp_path / "agent_rest.db",
        media_dir=tmp_path / "media",
        agent_allowed_cwds=str(allowed_dir),
    )
    provider = _ScriptedLLMProvider([])
    host = AgentHost(
        db_path=tmp_path / "agent_rest.db",
        llm_provider=provider,
        bg_llm_provider=provider,
        bridge_client=bridge,
        allowed_cwds=[allowed_dir],
        poll_interval_seconds=0,
        reaper_interval_seconds=0,
    )
    app = create_app(
        settings=test_settings,
        provider=provider,
        summarizer_provider=provider,
        agent_host=host,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 1. GET /api/agent/status
        status_res = client.get("/api/agent/status")
        assert status_res.status_code == 200
        st = status_res.json()
        assert st["bridge_online"] is True
        assert st["herdr_alive"] is True
        assert "codex" in st["supported_engines"]
        assert str(allowed_dir.resolve()) in st["allowed_cwds"]

        # 2. POST /api/agent/projects（非白名單 cwd 應 400；空白標題應 400）
        bad_cwd = client.post(
            "/api/agent/projects",
            json={"title": "越界測試", "cwd": str(forbidden_dir)},
        )
        assert bad_cwd.status_code == 400
        bad_title = client.post(
            "/api/agent/projects",
            json={"title": "   ", "cwd": str(allowed_dir)},
        )
        assert bad_title.status_code == 400

        create_res = client.post(
            "/api/agent/projects",
            json={
                "title": "重構 WebSocket 測試",
                "cwd": str(allowed_dir),
                "initial_message": "先檢查既有的 WebSocket 端點",
            },
        )
        assert create_res.status_code == 200
        proj = create_res.json()["project"]
        proj_id = proj["id"]
        assert proj["status"] == "active"
        assert proj["status_label_zh"] == "進行中"

        # 3. GET /api/agent/projects（含篩選與無效狀態 400）
        all_res = client.get("/api/agent/projects?status=all")
        assert all_res.status_code == 200
        assert len(all_res.json()["projects"]) == 1

        active_res = client.get("/api/agent/projects?status=active,waiting_approval")
        assert active_res.status_code == 200
        assert len(active_res.json()["projects"]) == 1

        completed_res = client.get("/api/agent/projects?status=completed")
        assert completed_res.status_code == 200
        assert completed_res.json()["projects"] == []

        assert client.get("/api/agent/projects?status=not_a_status").status_code == 400

        # 4. GET /api/agent/projects/{id} & messages
        detail_res = client.get(f"/api/agent/projects/{proj_id}")
        assert detail_res.status_code == 200
        detail = detail_res.json()
        assert detail["project"]["id"] == proj_id
        assert detail["herdr_alive"] is True
        assert detail["recent_jobs"] == []

        assert client.get("/api/agent/projects/99999").status_code == 404
        assert client.get("/api/agent/projects/99999/messages").status_code == 404

        msgs_res = client.get(f"/api/agent/projects/{proj_id}/messages")
        assert msgs_res.status_code == 200
        assert len(msgs_res.json()["messages"]) == 1
        assert msgs_res.json()["messages"][0]["content"] == "先檢查既有的 WebSocket 端點"

        # 5. PATCH /api/agent/projects/{id}（改名與封存回收 Workspace）
        assert client.patch(f"/api/agent/projects/{proj_id}", json={}).status_code == 400
        patch_res = client.patch(
            f"/api/agent/projects/{proj_id}",
            json={"title": "重構 WebSocket 測試（已更名）", "status": "archived"},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["project"]["title"] == "重構 WebSocket 測試（已更名）"
        assert patch_res.json()["project"]["status"] == "archived"
        assert patch_res.json()["project"]["status_label_zh"] == "已封存"
        assert client.patch("/api/agent/projects/99999", json={"title": "X"}).status_code == 404

        # 6. /api/agent/notes 完整 CRUD
        n_create = client.post(
            "/api/agent/notes",
            json={
                "scope": "global",
                "title": "NAS 測試命令慣例",
                "content": "Windows 下跑 pytest 請加 --no-sync",
                "enabled": True,
            },
        )
        assert n_create.status_code == 200
        note_id = n_create.json()["note"]["id"]

        n_list = client.get("/api/agent/notes?scope=global&enabled_only=true")
        assert n_list.status_code == 200
        assert len(n_list.json()["notes"]) == 1

        n_patch = client.patch(
            f"/api/agent/notes/{note_id}",
            json={"enabled": False, "title": "NAS 測試命令慣例（暫停）"},
        )
        assert n_patch.status_code == 200
        assert n_patch.json()["note"]["enabled"] is False
        assert client.get("/api/agent/notes?enabled_only=true").json()["notes"] == []

        n_del = client.delete(f"/api/agent/notes/{note_id}")
        assert n_del.status_code == 200
        assert n_del.json()["deleted"] is True
        assert client.delete(f"/api/agent/notes/{note_id}").status_code == 404
        assert bridge_state["closed_workspaces"] == []


# =============================================================================
# 5. WS /ws/agent/{project_id} 串流、雙層審批決策與中止任務
# =============================================================================


def test_agent_ws_streaming_high_risk_approval_blocked_and_cancel(tmp_path: Path) -> None:
    """驗證 WS /ws/agent/{id} 推送 chunk/job_update/approval_request/done、審批核准/補句與取消 API。"""
    work_dir = tmp_path / "ws_repo"
    work_dir.mkdir()
    bridge, bridge_state = _build_mock_bridge_client()

    orchestrator_provider = _ScriptedLLMProvider(
        rounds=[
            # Round 1: 規劃高風險指令 docker compose restart -> 應觸發第一層高風險預審攔截
            [
                StreamEvent.from_tool_call(
                    ToolCall(
                        id="orch_call_1",
                        name="dispatch_agent_job",
                        arguments={
                            "engine": "codex",
                            "prompt": "重新啟動 nyx 容器服務",
                            "command_preview": "docker compose restart nyx",
                            "summary_zh": "重啟 nyx 容器",
                        },
                    )
                )
            ],
            # Round 2: 告知使用者已進入待審批狀態
            [StreamEvent.text_delta("偵測到高風險容器重啟操作，已鎖定並推送審批卡片，請確認後繼續。")],
        ]
    )

    base = Settings(_env_file=None)
    test_settings = Settings(
        _env_file=None,
        project_root=base.project_root,
        characters_dir=base.resolved_characters_dir,
        db_path=tmp_path / "nyx_ws_agent.db",
        agent_db_path=tmp_path / "agent_ws_agent.db",
        media_dir=tmp_path / "media",
        agent_allowed_cwds=str(work_dir),
    )

    host = AgentHost(
        db_path=tmp_path / "agent_ws_agent.db",
        llm_provider=orchestrator_provider,
        bg_llm_provider=orchestrator_provider,
        bridge_client=bridge,
        allowed_cwds=[work_dir],
        poll_interval_seconds=0,
        reaper_interval_seconds=0,
    )

    app = create_app(
        settings=test_settings,
        provider=orchestrator_provider,
        summarizer_provider=orchestrator_provider,
        agent_host=host,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 建立項目
        proj_id = client.post(
            "/api/agent/projects",
            json={"title": "重啟部署測試", "cwd": str(work_dir)},
        ).json()["project"]["id"]

        # 連不存在的項目 WS 應被拒絕
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/agent/99999") as bad_ws:
                bad_ws.receive_json()

        with client.websocket_connect(f"/ws/agent/{proj_id}") as ws:
            # 測試 ping -> pong
            ws.send_json({"type": "ping"})
            assert ws.receive_json()["type"] == "pong"

            # 測試上行 message -> 收到 approval_request + job_update + chunk + done
            ws.send_json(
                {
                    "type": "message",
                    "content": "幫我重啟 nyx 容器",
                    "preferred_engine": "codex",
                }
            )
            received: list[dict[str, Any]] = []
            while True:
                ev = ws.receive_json()
                received.append(ev)
                if ev["type"] == "done":
                    break

            event_types = {e["type"] for e in received}
            assert "approval_request" in event_types
            assert "job_update" in event_types
            assert "chunk" in event_types
            assert "done" in event_types

            approval_ev = [e for e in received if e["type"] == "approval_request"][0]
            job_id = approval_ev["job_id"]
            assert approval_ev["kind"] == "high_risk"
            assert approval_ev["engine"] == "codex"
            # 尚未核准前絕不呼叫 Bridge dispatch
            assert len(bridge_state["dispatched"]) == 0

            done_ev = [e for e in received if e["type"] == "done"][0]
            assert done_ev["project_status"] == "waiting_approval"

            # 透過 REST 核准該高風險任務 -> 觸發 Bridge dispatch 並回推 job_update
            dec_res = client.post(
                f"/api/agent/jobs/{job_id}/decision",
                json={"decision": "approved", "note": "已確認，請重啟"},
            )
            assert dec_res.status_code == 200
            dec_job = dec_res.json()["job"]
            assert dec_job["status"] == "running"
            assert dec_job["approval_decision"] == "approved"
            assert len(bridge_state["dispatched"]) == 1
            pane_id = dec_job["pane_id"]
            assert pane_id

            # 重複對非待審任務送審批應回傳 400；不存在的 job 應回傳 404
            assert (
                client.post(
                    f"/api/agent/jobs/{job_id}/decision",
                    json={"decision": "approved"},
                ).status_code
                == 400
            )
            assert (
                client.post(
                    "/api/agent/jobs/99999/decision",
                    json={"decision": "approved"},
                ).status_code
                == 404
            )

            # 測試第二層 blocked 狀態與網頁補句（manual_input）透傳給 Bridge respond
            bridge_state["pane_statuses"][pane_id] = "blocked"
            # 透過 TestClient 的同一事件迴圈觸發單次輪詢，將任務轉為 blocked 並推送 approval_request
            assert client.portal is not None
            client.portal.call(host.poll_active_jobs_once)

            got_blocked_req = False
            for _ in range(10):
                ev = ws.receive_json()
                if ev["type"] == "approval_request" and ev.get("kind") == "blocked":
                    got_blocked_req = True
                    assert ev["pane_id"] == pane_id
                    break
            assert got_blocked_req is True

            manual_res = client.post(
                f"/api/agent/jobs/{job_id}/decision",
                json={"decision": "manual_input", "note": "請改用方案 B 繼續跑測試"},
            )
            assert manual_res.status_code == 200
            assert manual_res.json()["job"]["status"] == "running"
            assert any(
                r["pane_id"] == pane_id
                and r["action"] == "input"
                and "方案 B" in r["text"]
                for r in bridge_state["responses"]
            )

            # 測試 cancel_job API
            cancel_res = client.post(f"/api/agent/jobs/{job_id}/cancel")
            assert cancel_res.status_code == 200
            assert cancel_res.json()["job"]["status"] == "cancelled"
            assert pane_id in bridge_state["cancelled_panes"]
            assert client.post("/api/agent/jobs/99999/cancel").status_code == 404

            # 測試 WS 上行 cancel
            ws.send_json({"type": "cancel"})
            # 排空可能殘留的 job_update 後收到 cancelled
            got_cancelled = False
            for _ in range(10):
                ev = ws.receive_json()
                if ev["type"] == "cancelled":
                    got_cancelled = True
                    break
            assert got_cancelled is True


# =============================================================================
# 6. 前端 HTML 升級驗證（Agent 項目聊天室＋保留既有日常／無痕／Live2D／TTS）
# =============================================================================


def test_frontend_agent_chatroom_ui_and_backward_compat(tmp_path: Path) -> None:
    """驗證 static/index.html 完整納入 Agent 項目聊天室與審批 UI，並保留所有既有元件。"""
    base = Settings(_env_file=None)
    test_settings = Settings(
        _env_file=None,
        project_root=base.project_root,
        characters_dir=base.resolved_characters_dir,
        db_path=tmp_path / "nyx_ui.db",
        agent_db_path=tmp_path / "agent_ui.db",
        media_dir=tmp_path / "media",
    )
    provider = _ScriptedLLMProvider([])
    app = create_app(
        settings=test_settings,
        provider=provider,
        summarizer_provider=provider,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        html = client.get("/").text
        # 新增的 Agent 項目聊天室與跨項目備忘核心標記
        for token in (
            "Agent 項目聊天室",
            "前往該項目聊天室 →",
            "agentProjectBanner",
            "agentNotesList",
            "stab-agent",
            "/api/agent/projects",
            "/ws/agent/",
            "approval-card",
            "SSH 接管資訊",
            "agent_handoff",
            "approval_request",
            "job_update",
        ):
            assert token in html, f"前端缺少 Agent 項目聊天室關鍵標記：{token}"

        # 既有日常／無痕／Live2D／TTS 關鍵標記必須 100% 保留
        for legacy_token in (
            "orbMenuBtn",
            "drawerPanel",
            "live2dColumn",
            "settingsPageView",
            "readonlyBottomBar",
            "data-theme",
            "切到無痕繼續問",
            "characterSelect",
            "newSessionBtn",
            "incognitoToggleBtn",
            "incognitoBanner",
            "無痕模式：不入記憶，30 分鐘閒置自動清除",
            "toggleTtsBtn",
        ):
            assert legacy_token in html, f"前端不應遺失既有標記：{legacy_token}"
