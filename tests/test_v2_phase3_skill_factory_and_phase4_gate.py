"""Nyx v2 Phase 3 與 Pre-Phase 4 預留閘門驗收測試。

覆蓋範圍：
1. 精簡技能工廠 AST 安全掃描紅線（subprocess/socket/pickle/eval/.env/私有網段 SSRF）。
2. 純 Tool 交付（manifest.json + tool.py，SKILL.md 選填）與 SkillPromoter 原子上架。
3. tool.py 三種執行進入點：同步 run(args)、非同步 async def run(args)、以及 stdin/stdout JSON。
4. SandboxMCPClient（JSON-RPC 2.0 over Streamable HTTP，支援 JSON 與 SSE）＋主 Agent 永遠鎖定 5 支工具。
5. Pre-Phase 4 預留閘門驗證（personal_scheduler / playwright_novnc / notifier 均為關閉預留，needs_human + handoff_url 就緒）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from nyx.agent import AgentEvent, SkillPromoter
from nyx.config import Settings
from nyx.core.scheduler_ports import (
    BackgroundJobSpec,
    DisabledPersonalScheduler,
    NoopNotifier,
)
from nyx.sandbox.skill_gateway import SkillExportGateway, audit_skill_directory
from nyx.tools import MAIN_AGENT_TOOL_NAMES, SandboxMCPClient
from nyx.tools.models import ToolContext
from nyx.web.app import create_app


def _write_pure_tool(
    base_dir: Path,
    skill_id: str,
    *,
    tool_code: str,
    manifest: dict[str, Any] | None = None,
    with_skill_md: bool = False,
) -> Path:
    d = base_dir / skill_id
    d.mkdir(parents=True, exist_ok=True)
    m = manifest if manifest is not None else {
        "name": skill_id,
        "version": "1.0.0",
        "description": "測試用純 MCP Tool",
        "timeout_sec": 10,
        "allowed_domains": ["example.com"],
        "input_schema": {
            "type": "object",
            "properties": {"q": {"type": "string"}},
            "required": ["q"],
        },
    }
    (d / "manifest.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    (d / "tool.py").write_text(tool_code, encoding="utf-8")
    if with_skill_md:
        (d / "SKILL.md").write_text(f"# {skill_id}\n\n選填說明\n", encoding="utf-8")
    return d


@pytest.mark.parametrize(
    ("bad_code", "expected_hint"),
    [
        ("import subprocess\ndef run(args): return {'ok': True}", "subprocess"),
        ("import socket\ndef run(args): return {'ok': True}", "socket"),
        ("import pickle\ndef run(args): return {'ok': True}", "pickle"),
        ("def run(args): return eval('1+1')", "eval"),
        ("import os\ndef run(args): os.system('id')", "os.system"),
        ("def run(args): return {'p': '/etc/passwd'}", "/etc"),
        ("def run(args): return {'p': '/var/run/docker.sock'}", "Docker Socket"),
        ("def run(args): return {'p': '.env.secrets'}", ".env"),
        ("def run(args): return {'url': 'http://127.0.0.1:8080/admin'}", "127.0.0.1"),
        ("def run(args): return {'url': 'http://192.168.1.10:2375'}", "192.168.1.10"),
        ("def run(args): return {'url': 'http://10.0.0.5/secret'}", "10.0.0.5"),
    ],
)
def test_ast_security_scan_blocks_forbidden_primitives(
    tmp_path: Path,
    bad_code: str,
    expected_hint: str,
) -> None:
    """驗證 AST 掃描完整攔截禁用模組、系統呼叫、敏感路徑與私有網段 SSRF。"""
    tool_dir = _write_pure_tool(tmp_path / "staging", "bad_tool", tool_code=bad_code)
    violations = audit_skill_directory(tool_dir)
    assert violations, f"預期攔截 {expected_hint}，卻回傳空違規清單"
    assert any(expected_hint in v for v in violations), f"違規訊息未含 {expected_hint}: {violations}"


def test_skill_promoter_pure_tool_without_skill_md_and_three_entrypoints(tmp_path: Path) -> None:
    """驗證純 Tool（無 SKILL.md）可通過 SkillPromoter 原子上架並執行同步/非同步/stdin 三種入口。"""
    gw = SkillExportGateway(tmp_path / "skills", readonly=False)
    promoter = SkillPromoter(gw)

    # 1. 同步 def run(args)（無 SKILL.md，並帶入 __pycache__ 驗證發布時自動忽略）
    sync_dir = _write_pure_tool(
        gw.staging_dir,
        "sync_echo",
        tool_code="def run(args):\n    return {'ok': True, 'data': {'echo': args.get('q', '')}}\n",
        with_skill_md=False,
    )
    (sync_dir / "test_tool.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    pycache = sync_dir / "__pycache__"
    pycache.mkdir()
    (pycache / "dummy.pyc").write_bytes(b"00")

    report = promoter.inspect_staging("sync_echo")
    assert report.passed is True
    assert report.has_skill_md is False
    assert report.has_tool_py is True
    assert report.has_tests is True
    assert report.approval_card["ast_scan_passed"] is True
    assert report.approval_card["allowed_domains"] == ["example.com"]

    _, art = promoter.promote("sync_echo")
    assert art.stage == "published"
    assert art.entry_file == "manifest.json"
    assert not (gw.staging_dir / "sync_echo").exists()
    assert not (gw.published_dir / "sync_echo" / "__pycache__").exists()

    res_sync = gw.invoke_published_tool("sync_echo", {"q": "hello"})
    assert res_sync["ok"] is True
    assert res_sync["result"] == {"ok": True, "data": {"echo": "hello"}}

    # 2. 非同步 async def run(args)
    _write_pure_tool(
        gw.staging_dir,
        "async_echo",
        tool_code="async def run(args):\n    return {'ok': True, 'async_q': args.get('q')}\n",
        with_skill_md=False,
    )
    promoter.promote("async_echo")
    res_async = gw.invoke_published_tool("async_echo", {"q": "nyx"})
    assert res_async["ok"] is True
    assert res_async["result"] == {"ok": True, "async_q": "nyx"}

    # 3. 傳統 stdin/stdout JSON 腳本
    _write_pure_tool(
        gw.staging_dir,
        "stdin_echo",
        tool_code=(
            "import json, sys\n"
            "data = json.loads(sys.stdin.read() or '{}')\n"
            "print(json.dumps({'ok': True, 'stdin_q': data.get('q')}, ensure_ascii=False))\n"
        ),
        with_skill_md=True,
    )
    promoter.promote("stdin_echo")
    res_stdin = gw.invoke_published_tool("stdin_echo", {"q": "legacy"})
    assert res_stdin["ok"] is True
    assert res_stdin["result"] == {"ok": True, "stdin_q": "legacy"}

    # 4. 唯讀說明讀取對純 Tool 也正常運作
    doc = gw.read_published_skill("sync_echo")
    assert "sync_echo" in doc
    assert "測試用純 MCP Tool" in doc

    # 5. 拒絕並移除不良 staging
    _write_pure_tool(
        gw.staging_dir,
        "unsafe_tool",
        tool_code="import subprocess\ndef run(args): return {}\n",
    )
    with pytest.raises(ValueError, match="靜態安全檢查未通過"):
        promoter.promote("unsafe_tool")
    assert promoter.reject("unsafe_tool") is True
    assert not (gw.staging_dir / "unsafe_tool").exists()


@pytest.mark.asyncio
async def test_sandbox_mcp_client_json_and_sse_streamable_http() -> None:
    """驗證 SandboxMCPClient 能解析 JSON 與 SSE 兩種 Streamable HTTP 回應格式。"""
    seen_calls: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_calls.append(body)
        tool_name = body["params"]["name"]
        if tool_name == "list_published_skills":
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    [{"skill_id": "fx_rate", "description": "即時匯率查詢", "has_tool_py": True}],
                                    ensure_ascii=False,
                                ),
                            }
                        ]
                    },
                },
            )
        if tool_name == "invoke_published_skill":
            sse_payload = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "result": {"ok": True, "result": {"usd_twd": 32.15}},
                        }
                    },
                },
                ensure_ascii=False,
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=f"event: message\ndata: {sse_payload}\n\n",
            )
        return httpx.Response(404, text="unknown tool")

    client = SandboxMCPClient(
        "http://nyx-skill-mcp-runner:8765/mcp",
        transport=httpx.MockTransport(_handler),
    )
    try:
        skills = await client.list_published_skills()
        assert len(skills) == 1
        assert skills[0]["skill_id"] == "fx_rate"

        outcome = await client.invoke_published_skill("fx_rate", {"pair": "USDTWD"})
        assert outcome["ok"] is True
        assert outcome["result"]["usd_twd"] == 32.15
        assert len(seen_calls) == 2
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_app_approval_keeps_main_agent_locked_to_5_tools_and_phase4_gate(tmp_path: Path) -> None:
    """驗證透過 API 上架新 Tool 後主 Agent 仍固定 5 支工具，且 Pre-Phase 4 預留閘門皆就緒並預設關閉。"""
    skills_root = tmp_path / "sandbox_skills"
    _write_pure_tool(
        skills_root / "staging",
        "price_checker",
        tool_code="def run(args):\n    return {'ok': True, 'summary_3lines': '查詢價格完成：目前特價 990 元。'}\n",
    )

    def _mcp_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        name = body["params"]["name"]
        if name == "invoke_published_skill":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "result": {"ok": True, "result": {"summary_3lines": "遠端 Runner 回報：特價 990 元。"}}
                        }
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "structuredContent": {
                        "result": [{"skill_id": "price_checker", "description": "查價工具", "has_tool_py": True}]
                    }
                },
            },
        )

    mcp_client = SandboxMCPClient(
        "http://nyx-skill-mcp-runner:8765/mcp",
        transport=httpx.MockTransport(_mcp_handler),
    )
    settings = Settings(
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        sandbox_skills_root=skills_root,
        enable_trend_radar=False,
    )
    app = create_app(
        settings=settings,
        sandbox_mcp_client=mcp_client,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 1. 核准上架純 Tool（走 SkillPromoter）
        resp = client.post("/api/sandbox/skills/price_checker/approve")
        assert resp.status_code == 200
        body = resp.json()
        assert body["approved"] is True
        assert body["report"]["passed"] is True
        assert body["skill"]["skill_id"] == "price_checker"

        # 2. 主 Agent 工具清單仍然嚴格鎖定在固定 5 支
        cap_resp = client.get("/api/capabilities")
        assert cap_resp.status_code == 200
        caps = cap_resp.json()
        tool_names = [t["name"] for t in caps["tools"]]
        assert set(tool_names) == set(MAIN_AGENT_TOOL_NAMES)
        assert len(tool_names) == 5

        # 3. 驗證 delegate_to_agent_host 走 SandboxMCPClient 執行已上架工具
        container = app.state.nyx
        delegate_tool = container.tool_registry.get("delegate_to_agent_host")
        assert delegate_tool is not None
        tool_res = await delegate_tool.handler(
            {"action": "run_skill", "skill_id": "price_checker", "skill_arguments": {"q": "gpu"}},
            ToolContext(character_id="kuro"),
        )
        assert tool_res.ok is True
        assert tool_res.ephemeral is True
        assert "遠端 Runner 回報" in str(tool_res.data)

        # 4. Pre-Phase 4 預留閘門檢查（全部預設關閉，不實作背景常駐邏輯）
        p4 = caps["phase4_reserved"]
        assert p4["personal_scheduler"]["enabled"] is False
        assert p4["playwright_novnc"]["enabled"] is False
        assert p4["notifier"]["enabled"] is False

        # 5. AgentHost capabilities 回報雙引擎路由版本與 3 份按需 SKILL.md 目錄
        ah = caps["agent_host"]
        assert ah["routing_policy_version"] == "2.0"
        assert "nas_diagnostics" in ah["skills_catalog"]
        assert "docker_update_review" in ah["skills_catalog"]
        assert "mcp_tool_dev" in ah["skills_catalog"]

    await mcp_client.aclose()


@pytest.mark.asyncio
async def test_phase4_reserved_interfaces_and_needs_human_event_contract() -> None:
    """驗證 Phase 4 預留抽象介面與 `needs_human` + `handoff_url` 事件契約。"""
    scheduler = DisabledPersonalScheduler()
    notifier = NoopNotifier()
    assert scheduler.enabled is False
    assert notifier.enabled is False
    await scheduler.start()
    await scheduler.stop()
    assert scheduler.capability_status()["enabled"] is False
    assert scheduler.capability_status()["reserved_for"] == "phase_4"
    assert notifier.capability_status()["enabled"] is False
    assert await notifier.notify(title="test", summary_3lines="hi") is False
    spec = BackgroundJobSpec(
        job_key="daily_mail",
        lane="personal_agent",
        trigger_type="cron",
        schedule_expr="0 8 * * *",
    )
    assert spec.job_key == "daily_mail"
    assert spec.requires_browser is False

    ev = AgentEvent.approval_request(
        1,
        job_id=99,
        kind="needs_human",
        engine="agy",
        reason="網頁需要 2FA 驗證碼，請透過 noVNC 接管操作",
        snippet="https://example.com/login",
        handoff_url="http://192.168.50.10:6080/vnc.html",
    )
    payload = ev.to_ws_dict()
    assert payload["type"] == "approval_request"
    assert payload["kind"] == "needs_human"
    assert payload["handoff_url"] == "http://192.168.50.10:6080/vnc.html"


def test_mcp_runner_lightweight_import_and_dockerfile_contract() -> None:
    """驗證 nyx/__init__.py 延遲匯入不拉進 pydantic/nyx.cli，且 Dockerfile.mcp-runner 與 compose 設定正確。"""
    import os
    import subprocess
    import sys

    project_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(project_root / "src")

    # 在隔離子行程中封鎖 pydantic，驗證匯入 nyx.sandbox.skill_gateway 與 mcp_skills_server.py 零重依賴
    code = (
        "import sys; sys.modules['pydantic'] = None; "
        "from nyx.sandbox.skill_gateway import SkillExportGateway; "
        "assert 'nyx.cli' not in sys.modules; "
        "print('LIGHTWEIGHT_IMPORT_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"輕量匯入失敗：{proc.stderr}"
    assert "LIGHTWEIGHT_IMPORT_OK" in proc.stdout

    dockerfile = (project_root / "deploy" / "sandbox" / "Dockerfile.mcp-runner").read_text(encoding="utf-8")
    assert "python:3.13-slim" in dockerfile
    assert "fastmcp" in dockerfile
    assert "httpx" in dockerfile
    assert "beautifulsoup4" in dockerfile
    assert "1000:1000" in dockerfile

    compose_text = (project_root / "deploy" / "sandbox" / "docker-compose.sandbox.yml").read_text(encoding="utf-8")
    assert "Dockerfile.mcp-runner" in compose_text
    assert "mcp_egress" in compose_text
    assert "/exports/skills/published:ro" in compose_text
    assert "nyx-dev-sandbox" not in compose_text

    main_compose = (project_root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "nyx-docker-proxy" not in main_compose
    assert "nas_monitor_internal" not in main_compose

    skill_md = (project_root / ".agents" / "skills" / "mcp-tool-dev" / "SKILL.md").read_text(encoding="utf-8")
    assert "方案 C" in skill_md
    assert "mcp_egress" in skill_md
    assert "staging" in skill_md


def test_run_skill_preserves_structured_list_results_without_3line_truncation() -> None:
    """驗證自建資料查詢工具回傳多筆清單（如前 5 篇貼文＋公開連結）不會被防 OOC 3 行翻譯器截斷，同時脫敏密鑰。"""
    from nyx.tools.main_agent_tools import _format_skill_result_for_main_agent

    payload = {
        "ok": True,
        "board": "綜合公仔玩具",
        "posts": [
            {
                "title": f"貼文標題 #{i}",
                "url": f"https://forum.gamer.com.tw/C.php?bsn=60036&snA={1000 + i}",
                "content": f"這是第 {i} 篇的一樓詳細開箱心得，Bearer secret-token-123456 不應外洩。",
            }
            for i in range(1, 6)
        ],
    }
    rendered = _format_skill_result_for_main_agent("fetch_bahamut_toy_board", payload)
    for i in range(1, 6):
        assert f"貼文標題 #{i}" in rendered
        assert f"https://forum.gamer.com.tw/C.php?bsn=60036&snA={1000 + i}" in rendered
    assert "secret-token-123456" not in rendered
    assert "[REDACTED]" in rendered
