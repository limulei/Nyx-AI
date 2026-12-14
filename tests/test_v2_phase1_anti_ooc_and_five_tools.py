"""v2 Phase 1 驗收測試：主 Agent 固定 5 支入口、事件翻譯層防 OOC 與 Phase 4 擴充預留。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.agent.event_translator import format_anti_ooc_memo, translate_to_three_lines
from nyx.config import Settings
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ChatMessage, StreamEvent, ToolCall
from nyx.tools.main_agent_tools import MAIN_AGENT_TOOL_NAMES
from nyx.tools.models import ToolContext
from nyx.web.app import create_app


class _StubLLM(BaseLLMProvider):
    provider_name = "mock"
    model_name = "mock-model"

    async def generate(self, messages: list[ChatMessage], **kwargs: Any) -> str:
        return "ok"

    async def stream(self, messages: list[ChatMessage], **kwargs: Any) -> AsyncIterator[str]:
        yield "ok"


def test_event_translator_prefers_summary_3lines_and_strips_tech_noise() -> None:
    """驗證事件翻譯層優先擷取 summary_3lines，並剝除路徑、程式碼、堆疊與機密樣式。"""
    structured = {
        "summary_3lines": "第一行：容器狀態正常。\n第二行：無錯誤紀錄。\n第三行：不需重啟。\n第四行應截斷。",
        "evidence": ["Bearer secret_token_123456", "/srv/docker/compose/nyx/.env.secrets"],
    }
    res = translate_to_three_lines(structured)
    lines = res.splitlines()
    assert len(lines) == 3
    assert "第一行" in lines[0]
    assert "第四行" not in res

    noisy_raw = (
        "\x1b[31mTraceback (most recent call last):\x1b[0m\n"
        '  File "/srv/docker/compose/nyx/src/app.py", line 42\n'
        "ValueError: boom\n"
        "檢查 /srv/docker/compose/nyx/config.py 時發現 Bearer abcd1234567890 與 ```rm -rf /```\n"
        "目前服務已經自動恢復正常。"
    )
    memo = format_anti_ooc_memo(noisy_raw)
    assert "Traceback" not in memo
    assert "/srv/docker/compose/nyx" not in memo
    assert "abcd1234567890" not in memo
    assert "rm -rf" not in memo
    assert "防 OOC 提醒" in memo


def test_main_agent_fixed_five_tools_and_skill_lock_and_phase4_capabilities(tmp_path: Path) -> None:
    """驗證主 Agent 固定 5 支工具、上架 Skill 後仍鎖死 5 支、delegate 代理執行與 Phase 4 預留回報。"""
    skills_root = tmp_path / "skills_export"
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        sandbox_skills_root=skills_root,
        tts_enabled=False,
        enable_trend_radar=False,
    )
    app = create_app(settings=settings, provider=_StubLLM())
    with TestClient(app) as client:
        # 1. 驗證主 Agent 工具嚴格鎖定為固定 5 支
        reg = app.state.nyx.tool_registry
        assert reg is not None
        names = [t.name for t in reg.list_tools()]
        assert tuple(names) == MAIN_AGENT_TOOL_NAMES
        assert len(names) == 5
        assert "get_weather" in names
        assert "get_nas_health" not in names

        # 2. 驗證 /api/capabilities 回報 phase4_reserved（皆為停用預留）
        cap = client.get("/api/capabilities").json()
        assert cap["phase4_reserved"]["personal_scheduler"]["enabled"] is False
        assert cap["phase4_reserved"]["playwright_novnc"]["enabled"] is False
        assert cap["phase4_reserved"]["notifier"]["enabled"] is False

        # 3. 上架一個新 Skill 至 staging 並核准發布 -> 主 Agent 工具總數必須依然鎖定在 5 支
        staged = skills_root / "staging" / "demo_ping"
        staged.mkdir(parents=True)
        (staged / "SKILL.md").write_text("# Demo Ping\n", encoding="utf-8")
        (staged / "manifest.json").write_text(
            '{"name": "demo_ping", "description": "簡單回傳 pong"}',
            encoding="utf-8",
        )
        (staged / "tool.py").write_text(
            "import json, sys\n"
            "args = json.loads(sys.stdin.read() or '{}')\n"
            "print(json.dumps({'ok': True, 'summary_3lines': '回傳結果：pong ' + str(args.get('tag', ''))}))\n",
            encoding="utf-8",
        )
        r_approve = client.post("/api/sandbox/skills/demo_ping/approve")
        assert r_approve.status_code == 200
        assert len(reg.list_tools()) == 5
        assert "demo_ping" in reg.get("delegate_to_agent_host").description  # type: ignore[union-attr]

        # 4. 經由 delegate_to_agent_host(action="run_skill") 隔離執行並經事件翻譯層消毒
        assert client.portal is not None
        exec_res = client.portal.call(
            reg.execute,
            ToolCall(
                id="call_run_skill",
                name="delegate_to_agent_host",
                arguments={
                    "action": "run_skill",
                    "skill_id": "demo_ping",
                    "skill_arguments": {"tag": "v2"},
                },
            ),
            ToolContext(character_id="kuro"),
        )
        assert exec_res.is_error is False
        assert "pong v2" in exec_res.output
        assert "防 OOC 提醒" in exec_res.output
