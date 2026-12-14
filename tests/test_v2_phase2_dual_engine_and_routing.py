"""Nyx v2 Phase 2 驗收測試：三層宣告式路由、雙引擎（ops-pi + AGY CLI）與 L3 動態升降級。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from nyx.agent import (
    AGY_PROFILE_FLAGS,
    AgentHost,
    AgyCliRunner,
    DualEngineDispatcher,
    OpsPiRunner,
    ThreeTierRouter,
    build_ssot_prompt,
    load_routing_policy,
)
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ChatMessage, LLMGenerateOptions
from nyx.ops.client import OpsBridgeClient


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _FakeClassifierLLM(BaseLLMProvider):
    """可控回應的模擬第 2 層極輕量意圖分類模型。"""

    def __init__(self, reply: str, *, raise_error: bool = False) -> None:
        self._reply = reply
        self._raise_error = raise_error
        self.calls: list[dict[str, Any]] = []

    @property
    def provider_name(self) -> str:
        return "fake_classifier"

    @property
    def model_name(self) -> str:
        return "fake-flash-lite"

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append(
            {
                "prompt": messages[-1].text_content if messages else "",
                "system_instruction": system_instruction,
                "thinking_budget": options.thinking_budget if options else None,
            }
        )
        if self._raise_error:
            raise RuntimeError("classifier offline")
        return self._reply

    async def stream(
        self,
        messages: list[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ):  # type: ignore[override]
        yield self._reply


def test_load_routing_policy_yaml_without_pyyaml() -> None:
    """驗證零依賴 YAML 解析器能完整讀取專案根目錄 routing_policy.yaml。"""
    policy = load_routing_policy(PROJECT_ROOT / "routing_policy.yaml")
    assert policy.version == "2.0"
    assert policy.pi_prefix == "/pi"
    assert policy.agy_prefix == "/agy"
    assert policy.max_pi_tool_rounds == 5
    assert policy.max_sandbox_test_failures == 2
    assert "429" in policy.agy_fallback_error_markers
    assert policy.skill_paths["nas_diagnostics"] == ".agents/skills/nas-diagnostics/SKILL.md"
    assert policy.skill_paths["docker_update_review"] == ".agents/skills/docker-update-review/SKILL.md"
    assert policy.skill_paths["mcp_tool_dev"] == ".agents/skills/mcp-tool-dev/SKILL.md"


@pytest.mark.asyncio
async def test_l1_rules_manual_prefixes_deterministic_heavy_light_and_browser() -> None:
    """驗證第 1 層 0 Token 硬規則：手動前綴、確定性短路、P1 強制 AGY、唯讀強制 Pi 與瀏覽器攔截。"""
    policy = load_routing_policy(PROJECT_ROOT / "routing_policy.yaml")
    classifier = _FakeClassifierLLM('{"tier": "heavy_agy", "lane": "docker_ops", "needs_browser": false}')
    router = ThreeTierRouter(policy, classifier_llm=classifier)

    # 1. 手動前綴覆寫（並剝除前綴）
    d_pi = await router.route("/pi 幫我重構整個專案")
    assert d_pi.tier == "light_pi"
    assert d_pi.layer == "L1_manual"
    assert d_pi.manual_override is True
    assert d_pi.cleaned_prompt == "幫我重構整個專案"

    d_agy = await router.route("/agy 幫我看一下 zfs list")
    assert d_agy.tier == "heavy_agy"
    assert d_agy.layer == "L1_manual"
    assert d_agy.cleaned_prompt == "幫我看一下 zfs list"
    assert d_agy.skill_path == ".agents/skills/nas-diagnostics/SKILL.md"

    # 2. 確定性短路（0 LLM）
    d_det = await router.route("請幫我透過 DIUN 檢查可更新映像")
    assert d_det.tier == "deterministic"
    assert d_det.target_engine == "ops_bridge"
    assert d_det.skill_path == ".agents/skills/docker-update-review/SKILL.md"

    # 3. P1 嚴重警報強制 AGY CLI
    d_p1 = await router.route("容器陷入 CrashLoop 而且熔斷鎖死，請查根因")
    assert d_p1.tier == "heavy_agy"
    assert d_p1.target_engine == "agy"
    assert d_p1.skill_path == ".agents/skills/nas-diagnostics/SKILL.md"

    # 4. 唯讀盤點強制 Pi
    d_light = await router.route("幫我跑一下 docker stats 看資源")
    assert d_light.tier == "light_pi"
    assert d_light.target_engine == "pi"

    # 5. 瀏覽器任務攔截（Phase 4 預留）
    d_browser = await router.route("請用 Playwright 幫我網頁登入領優惠券")
    assert d_browser.needs_browser is True
    assert d_browser.tier == "heavy_agy"

    # 以上全部在 L1 命中，分類器模型應為 0 呼叫
    assert len(classifier.calls) == 0


@pytest.mark.asyncio
async def test_l2_classifier_invoked_with_zero_thinking_and_safe_fallback() -> None:
    """驗證模糊自然語言才進入第 2 層分類器（thinking_budget=0），解析失敗保守退回 light_pi。"""
    policy = load_routing_policy(PROJECT_ROOT / "routing_policy.yaml")

    ok_llm = _FakeClassifierLLM(
        '{"tier": "heavy_agy", "lane": "docker_ops", "needs_browser": false, "reason": "需跨模組深度診斷"}'
    )
    router_ok = ThreeTierRouter(policy, classifier_llm=ok_llm)
    d1 = await router_ok.route("最近覺得家裡系統怪怪的，幫我追查背後原因")
    assert d1.layer == "L2_classifier"
    assert d1.tier == "heavy_agy"
    assert len(ok_llm.calls) == 1
    assert ok_llm.calls[0]["thinking_budget"] == 0

    bad_llm = _FakeClassifierLLM("這不是合法的 JSON 輸出")
    router_bad = ThreeTierRouter(policy, classifier_llm=bad_llm)
    d2 = await router_bad.route("幫我看看這段奇怪的現象")
    assert d2.layer == "L2_classifier"
    assert d2.tier == "light_pi"


def test_build_ssot_prompt_injects_agents_and_on_demand_skill() -> None:
    """驗證 SSOT 提示詞必附 AGENTS.md 並主動點名載入對應按需 SKILL.md。"""
    prompt = build_ssot_prompt(
        "請開發一個查詢匯率的 MCP tool",
        project_root=PROJECT_ROOT,
        skill_path=".agents/skills/mcp-tool-dev/SKILL.md",
    )
    assert "AGENTS.md" in prompt
    assert ".agents/skills/mcp-tool-dev/SKILL.md" in prompt
    assert "請開發一個查詢匯率的 MCP tool" in prompt


@pytest.mark.asyncio
async def test_l3_escalation_pi_to_agy_on_rounds_failures_and_explicit_flag() -> None:
    """驗證第 3 層動態升級：Pi 超過 5 輪、測試連敗 2 次或明確 escalate=true 時自動交棒 AGY CLI。"""
    policy = load_routing_policy(PROJECT_ROOT / "routing_policy.yaml")
    router = ThreeTierRouter(policy)

    agy_seen_prompts: list[str] = []

    def _fake_agy_proc(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        # cmd 形如 [agy_bin, --mode, plan, ..., --output-format, stream-json, --print-timeout, 300s, -p=<full_prompt>]
        assert cmd[-1].startswith("-p=")
        agy_seen_prompts.append(cmd[-1][3:])
        ndjson = json.dumps(
            {
                "event": "result",
                "result": {
                    "conversation_id": "conv-esc",
                    "status": "SUCCESS",
                    "response": json.dumps(
                        {"summary_3lines": "AGY CLI 已接手完成深層分析。\n已定位根本原因並產出修正方案。\n請於審批卡片確認後套用。"},
                        ensure_ascii=False,
                    ),
                    "num_turns": 1,
                },
            },
            ensure_ascii=False,
        )
        return 0, ndjson, ""

    # 情境 A1：Pi 呼叫工具 6 輪（> 5）但已成功結案（ok=True、escalate=False、具完整正文）→ 不應過度升級 AGY
    def _pi_6_rounds_completed(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        lines = [json.dumps({"type": "tool_call", "name": f"bash_{i}"}) for i in range(6)]
        lines.append(json.dumps({"type": "text", "text": "已完成 df -h 與 /proc/meminfo 盤點，磁碟與記憶體均正常。"}, ensure_ascii=False))
        return 0, "\n".join(lines), ""

    dispatcher_a1 = DualEngineDispatcher(
        router=router,
        pi_runner=OpsPiRunner(project_root=PROJECT_ROOT, subprocess_runner=_pi_6_rounds_completed),
        agy_runner=AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=_fake_agy_proc),
    )
    _, res_a1 = await dispatcher_a1.execute("幫我看 docker stats 與系統資源", cwd=PROJECT_ROOT)
    assert res_a1.engine == "pi"
    assert res_a1.escalated_from is None
    assert res_a1.ok is True

    # 情境 A2：Pi 呼叫工具 6 輪（> 5）且執行失敗（rc=1）或無正文 → 自動升級交棒 AGY
    def _pi_6_rounds_failed(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        lines = [json.dumps({"type": "tool_call", "name": f"bash_{i}"}) for i in range(6)]
        lines.append(json.dumps({"type": "text", "text": "已跑 6 輪唯讀查詢但仍無法確認根因"}, ensure_ascii=False))
        return 1, "\n".join(lines), "command failed"

    dispatcher_a = DualEngineDispatcher(
        router=router,
        pi_runner=OpsPiRunner(project_root=PROJECT_ROOT, subprocess_runner=_pi_6_rounds_failed),
        agy_runner=AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=_fake_agy_proc),
    )
    _, res_a = await dispatcher_a.execute("幫我看 docker stats 並查明異常", cwd=PROJECT_ROOT)
    assert res_a.engine == "agy"
    assert res_a.escalated_from == "pi"
    assert res_a.ok is True
    assert "前段引擎已蒐集之證據" in agy_seen_prompts[-1]

    # 情境 B：Pi 明確回報 {"escalate": true}
    def _pi_explicit_escalate(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        payload = json.dumps(
            {
                "escalate": True,
                "escalation_reason": "需要跨檔案產生 git diff 修正設定",
                "summary_3lines": "已確認設定檔有誤，需升級修改。",
            },
            ensure_ascii=False,
        )
        return 0, json.dumps({"type": "text", "text": payload}, ensure_ascii=False), ""

    dispatcher_b = DualEngineDispatcher(
        router=router,
        pi_runner=OpsPiRunner(project_root=PROJECT_ROOT, subprocess_runner=_pi_explicit_escalate),
        agy_runner=AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=_fake_agy_proc),
    )
    _, res_b = await dispatcher_b.execute("幫我盤點 logs 並看異常", cwd=PROJECT_ROOT)
    assert res_b.engine == "agy"
    assert res_b.escalated_from == "pi"
    assert "跨檔案" in res_b.escalation_reason

    # 情境 C：明確走 /pi 且單元測試連敗 2 次自動升級 AGY
    def _pi_2_test_failures(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        lines = [
            json.dumps({"type": "test_result", "passed": False}),
            json.dumps({"type": "test_result", "passed": False}),
            json.dumps({"type": "text", "text": "pytest 連續失敗兩次"}),
        ]
        return 0, "\n".join(lines), ""

    dispatcher_c = DualEngineDispatcher(
        router=router,
        pi_runner=OpsPiRunner(project_root=PROJECT_ROOT, subprocess_runner=_pi_2_test_failures),
        agy_runner=AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=_fake_agy_proc),
    )
    _, res_c = await dispatcher_c.execute("/pi 請開發一個 MCP tool 放到 staging", cwd=PROJECT_ROOT)
    assert res_c.engine == "agy"
    assert res_c.escalated_from == "pi"
    assert res_c.loaded_skill_path == ".agents/skills/mcp-tool-dev/SKILL.md"

    # 情境 D（方案 C）：一般技能工廠自然語言直接路由至宿主機 AGY（無需經過 dev-pi 沙盒）
    d_skill = await router.route("請開發一個 MCP tool 放到 staging")
    assert d_skill.tier == "heavy_agy"
    assert d_skill.lane == "skill_dev"
    assert d_skill.skill_path == ".agents/skills/mcp-tool-dev/SKILL.md"


@pytest.mark.asyncio
async def test_l3_degradation_agy_to_pi_and_browser_pause() -> None:
    """驗證第 3 層動態降級：AGY 遇 429 限流自動降級改由 Pi 接手；瀏覽器任務暫停不硬切 Pi。"""
    policy = load_routing_policy(PROJECT_ROOT / "routing_policy.yaml")
    router = ThreeTierRouter(policy)

    def _agy_rate_limited(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        return 1, "", "Error 429: rate limit exceeded / quota exhausted"

    def _pi_backup_ok(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        # 預設 --mode json 以位置參數傳遞 prompt，不透過 stdin
        assert stdin_text is None
        assert "--mode" in cmd and "json" in cmd
        assert "降級通知" in cmd[-1]
        return (
            0,
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "Pi 備援已完成唯讀分析與摘要。"}],
                    },
                },
                ensure_ascii=False,
            ),
            "",
        )

    dispatcher = DualEngineDispatcher(
        router=router,
        pi_runner=OpsPiRunner(project_root=PROJECT_ROOT, subprocess_runner=_pi_backup_ok),
        agy_runner=AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=_agy_rate_limited),
    )

    # 1. P1 任務進 AGY，遇 429 自動降級至 Pi
    decision, res = await dispatcher.execute("容器 CrashLoop 熔斷鎖死，請查根因", cwd=PROJECT_ROOT)
    assert decision.tier == "heavy_agy"
    assert res.engine == "pi"
    assert res.degraded_from == "agy"
    assert res.ok is True

    # 2. 瀏覽器任務不會硬切至 Pi，而是回報 Phase 4 預留暫停
    b_decision, b_res = await dispatcher.execute("請幫我用瀏覽器登入網站點按鈕", cwd=PROJECT_ROOT)
    assert b_decision.needs_browser is True
    assert b_res.ok is False
    assert b_res.paused_reason == "phase4_browser_not_enabled"
    assert b_res.degraded_from is None


def test_ops_pi_readonly_extension_guardrails() -> None:
    """驗證 ops_pi_readonly_extension.mjs 強制封鎖寫檔工具、敏感檔與危險指令。"""
    ext_path = PROJECT_ROOT / "deploy" / "nas" / "ops_pi_readonly_extension.mjs"
    assert ext_path.is_file()
    content = ext_path.read_text(encoding="utf-8")
    for required in (
        "write",
        "edit",
        "patch",
        "zfs list",
        "zpool status",
        "docker stats",
        "ip route",
        "journalctl",
        '"free"',
        '"df"',
        '"uptime"',
        '"nproc"',
        '"lscpu"',
        '"lsblk"',
        '"uname"',
        '"date"',
        '"hostname"',
        '"ps"',
        ".env.secrets",
        "READONLY_COMMAND_PREFIXES",
    ):
        assert required in content


@pytest.mark.asyncio
async def test_agent_host_direct_mode_dual_engine_integration(tmp_path: Path) -> None:
    """端對端驗證 AgentHost 直通模式整合雙引擎調度、防 OOC brief_for_chat 與瀏覽器暫停審批卡。"""
    policy = load_routing_policy(PROJECT_ROOT / "routing_policy.yaml")
    router = ThreeTierRouter(policy)

    def _pi_ok(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        return (
            0,
            json.dumps(
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "summary_3lines": "目前 NAS 磁碟與容器資源都在健康範圍內。\nCPU 與記憶體負載平穩，沒有異常重啟。\n整體運作正常。",
                            "escalate": False,
                        },
                        ensure_ascii=False,
                    ),
                },
                ensure_ascii=False,
            ),
            "",
        )

    def _agy_ok(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        return (
            0,
            json.dumps({"type": "result", "result": "已完成深度診斷並整理修復建議。"}, ensure_ascii=False),
            "",
        )

    dispatcher = DualEngineDispatcher(
        router=router,
        pi_runner=OpsPiRunner(project_root=PROJECT_ROOT, subprocess_runner=_pi_ok),
        agy_runner=AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=_agy_ok),
    )

    host = AgentHost(
        db_path=tmp_path / "agent.db",
        allowed_cwds=[str(PROJECT_ROOT)],
        dual_dispatcher=dispatcher,
        routing_policy_path=PROJECT_ROOT / "routing_policy.yaml",
    )
    async with host:
        assert host.dual_engine_enabled is True
        proj = await host.create_project(title="NAS 巡檢", cwd=str(PROJECT_ROOT))

        # 1. /pi 手動覆寫直通執行
        msg_pi = await host.send_message(proj.id, "/pi 幫我查一下 docker stats", dispatch_mode="direct")
        assert msg_pi is not None
        assert msg_pi.engine == "pi"
        assert "雙引擎直通完成" in msg_pi.content
        assert msg_pi.meta.get("route_layer") == "L1_manual"

        # 確認 brief_for_chat 已更新且不含終端機雜訊
        briefs = await host.list_projects_brief_for_chat(limit=5)
        assert len(briefs) == 1
        assert "健康範圍" in briefs[0].brief_for_chat

        # 2. /agy 手動覆寫直通執行
        msg_agy = await host.send_message(proj.id, "/agy 深度排查網路路由異常", dispatch_mode="direct")
        assert msg_agy is not None
        assert msg_agy.engine == "agy"
        assert msg_agy.meta.get("route_tier") == "heavy_agy"

        # 3. 瀏覽器任務（Phase 4 預留）明確暫停為 cancelled，不建立誤導性核准按鈕且標頭絕不寫「直通完成」
        msg_browser = await host.send_message(proj.id, "請用瀏覽器幫我網頁登入操作", dispatch_mode="direct")
        assert msg_browser is not None
        assert "雙引擎任務暫停" in msg_browser.content
        assert "雙引擎直通完成" not in msg_browser.content
        jobs = await host.store.list_jobs(proj.id, limit=5)
        assert jobs[0].status == "cancelled"
        assert jobs[0].approval_payload.get("kind") == "needs_human"


def _load_ops_bridge_module():
    mod_name = "nyx_ops_bridge_v2_phase2_test"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    path = PROJECT_ROOT / "deploy" / "nas" / "ops_bridge.py"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_agy_cli_profile_flags_match_nas_binary_without_profile_option() -> None:
    """驗證 AGY_PROFILE_FLAGS 對齊 NAS 實機支援參數（--mode auto --sandbox 避免非互動 Canceled，支援 --model/--effort，無 --profile）。"""
    assert AGY_PROFILE_FLAGS["readonly_diag"] == ("--mode", "auto", "--sandbox")
    assert AGY_PROFILE_FLAGS["proposal_diff"] == ("--mode", "auto", "--sandbox")
    assert AGY_PROFILE_FLAGS["browser_agent"] == ("--mode", "auto", "--sandbox")

    # 1. 模型 ID 內含 -medium 後綴時，自動略過 --effort 防衝突
    runner = AgyCliRunner(
        agy_bin="/home/nasadmin/.local/bin/agy",
        project_root=PROJECT_ROOT,
        model="gemini-4-hydrogen-medium",
        effort="low",
    )
    for profile in ("readonly_diag", "proposal_diff", "browser_agent"):
        cmd = runner.build_command("檢查磁碟狀態", profile=profile, timeout_sec=180.0)  # type: ignore[arg-type]
        assert "--profile" not in cmd
        assert "--effort" not in cmd
        assert cmd == [
            "/home/nasadmin/.local/bin/agy",
            "--mode",
            "auto",
            "--sandbox",
            "--model",
            "gemini-4-hydrogen-medium",
            "--output-format",
            "stream-json",
            "--print-timeout",
            "180s",
            "-p=檢查磁碟狀態",
        ]

    # 2. 不含強度後綴的模型（如 gemini-pro-orchestrator）可正常附帶 --effort
    runner_orch = AgyCliRunner(
        agy_bin="/home/nasadmin/.local/bin/agy",
        project_root=PROJECT_ROOT,
        model="gemini-pro-orchestrator",
        effort="low",
    )
    cmd_orch = runner_orch.build_command("檢查", profile="readonly_diag", timeout_sec=60.0)
    assert "--model" in cmd_orch and "gemini-pro-orchestrator" in cmd_orch
    assert "--effort" in cmd_orch and "low" in cmd_orch


def test_ops_bridge_agent_exec_guardrails_and_command_builder(tmp_path: Path) -> None:
    """驗證宿主機 ops_bridge POST /v1/agent/exec 的 cwd 白名單、唯讀／提案模式限制、--model/--effort 與 SSOT 解耦。"""
    mod = _load_ops_bridge_module()
    allowed_dir = tmp_path / "allowed_proj"
    allowed_dir.mkdir()
    outside_dir = tmp_path / "outside_proj"
    outside_dir.mkdir()

    # 1. SubprocessAgentExecutor 命令組裝（pi 預設 --mode json 必掛唯讀 Extension，agy 旗標順序正確且無 --profile）
    sub_exec = mod.SubprocessAgentExecutor(
        ops_pi_bin="/home/nasadmin/.npm-global/bin/pi",
        ops_pi_extension_path=str(PROJECT_ROOT / "deploy" / "nas" / "ops_pi_readonly_extension.mjs"),
        agy_cli_bin="/home/nasadmin/.local/bin/agy",
        agy_model="gemini-4-hydrogen-medium",
        agy_effort="medium",
        nyx_ssot_root=str(PROJECT_ROOT),
    )
    pi_cmd, pi_stdin = sub_exec.build_command(engine="pi", prompt="盤點容器")
    assert pi_cmd[0] == "/home/nasadmin/.npm-global/bin/pi"
    assert "--extension" in pi_cmd
    assert pi_cmd[-4:] == ["-p", "--mode", "json", "盤點容器"]
    assert pi_stdin is None

    pi_rpc_cmd, pi_rpc_stdin = sub_exec.build_command(engine="pi", prompt="盤點容器", pi_mode="rpc")
    assert pi_rpc_cmd[-2:] == ["--mode", "rpc"]
    assert pi_rpc_stdin is not None and "盤點容器" in pi_rpc_stdin

    agy_ro_cmd, agy_stdin = sub_exec.build_command(
        engine="agy",
        prompt="查日誌",
        agy_profile="readonly_diag",
        agy_model="gemini-4-neon-low",
        agy_effort="low",
        timeout_sec=240.0,
    )
    assert agy_stdin is None
    assert "--profile" not in agy_ro_cmd
    assert "--effort" not in agy_ro_cmd
    assert agy_ro_cmd == [
        "/home/nasadmin/.local/bin/agy",
        "--mode",
        "auto",
        "--sandbox",
        "--model",
        "gemini-4-neon-low",
        "--output-format",
        "stream-json",
        "--print-timeout",
        "240s",
        "-p=查日誌",
    ]

    # SSOT 根目錄解耦：即使任務 cwd 在 allowed_dir（無 AGENTS.md），宿主機仍從 nyx_ssot_root 注入實際存在的 AGENTS.md
    injected = sub_exec._inject_ssot_prefix_if_needed(
        "[使用者任務]\n巡檢", ".agents/skills/nas-diagnostics/SKILL.md"
    )
    assert f"{PROJECT_ROOT.as_posix()}/AGENTS.md" in injected
    assert "nas-diagnostics/SKILL.md" in injected
    assert str(allowed_dir) not in injected

    # 若 nyx_ssot_root 指向沒有 AGENTS.md 的目錄，絕不注入不存在的路徑
    empty_ssot_exec = mod.SubprocessAgentExecutor(nyx_ssot_root=str(allowed_dir))
    not_injected = empty_ssot_exec._inject_ssot_prefix_if_needed("[使用者任務]\n巡檢", ".agents/skills/not-exist/SKILL.md")
    assert "[必讀規範]" not in not_injected
    assert "not-exist" not in not_injected

    with pytest.raises(mod.ForbiddenError):
        sub_exec.build_command(engine="agy", prompt="開瀏覽器", agy_profile="browser_agent")

    # 2. HTTP 層白名單驗證
    recorded: list[dict[str, Any]] = []

    class _FakeAgentExecutor:
        def execute(self, **kwargs: Any) -> dict[str, Any]:
            recorded.append(kwargs)
            return {
                "ok": True,
                "engine": kwargs["engine"],
                "cwd": kwargs["cwd"],
                "exit_code": 0,
                "stdout": json.dumps({"type": "text", "text": "ok"}, ensure_ascii=False),
                "stderr": "",
                "mode": kwargs.get("pi_mode") or kwargs.get("agy_profile"),
            }

    cfg = mod.OpsBridgeConfig(
        token="test-secret-token",
        agent_allowed_cwds=(str(allowed_dir),),
        allowed_compose_roots=(str(allowed_dir),),
    )
    bridge_app = mod.OpsBridgeApp(cfg, agent_executor=_FakeAgentExecutor())
    auth = "Bearer test-secret-token"

    # /health 回報 agent_exec 能力
    st_h, body_h = bridge_app.handle_request("GET", "/health")
    assert st_h == 200
    assert body_h["capabilities"]["agent_exec"]["enabled"] is True
    assert body_h["capabilities"]["agent_exec"]["agy_profiles"] == ["proposal_diff", "readonly_diag"]

    # 未驗證回 401
    st_401, _ = bridge_app.handle_request(
        "POST",
        "/v1/agent/exec",
        raw_body=json.dumps({"engine": "pi", "prompt": "hi", "cwd": str(allowed_dir)}).encode("utf-8"),
    )
    assert st_401 == 401

    # 非白名單 cwd 回 403
    st_cwd, _ = bridge_app.handle_request(
        "POST",
        "/v1/agent/exec",
        auth_header=auth,
        raw_body=json.dumps({"engine": "pi", "prompt": "hi", "cwd": str(outside_dir)}).encode("utf-8"),
    )
    assert st_cwd == 403

    # browser_agent 禁止經由 /v1/agent/exec 執行
    st_browser, _ = bridge_app.handle_request(
        "POST",
        "/v1/agent/exec",
        auth_header=auth,
        raw_body=json.dumps(
            {"engine": "agy", "prompt": "hi", "cwd": str(allowed_dir), "agy_profile": "browser_agent"}
        ).encode("utf-8"),
    )
    assert st_browser == 403

    # 不支援引擎回 400
    st_bad_eng, _ = bridge_app.handle_request(
        "POST",
        "/v1/agent/exec",
        auth_header=auth,
        raw_body=json.dumps({"engine": "bash", "prompt": "rm -rf /", "cwd": str(allowed_dir)}).encode("utf-8"),
    )
    assert st_bad_eng == 400

    # 合法請求（含 ops-pi 別名正規化與預設 pi_mode=json）
    st_ok, body_ok = bridge_app.handle_request(
        "POST",
        "/v1/agent/exec",
        auth_header=auth,
        raw_body=json.dumps(
            {"engine": "ops-pi", "prompt": "檢查容器狀態", "cwd": str(allowed_dir)}
        ).encode("utf-8"),
    )
    assert st_ok == 200
    assert body_ok["ok"] is True
    assert recorded[-1]["engine"] == "pi"
    assert recorded[-1]["pi_mode"] == "json"


@pytest.mark.asyncio
async def test_runners_route_through_ops_bridge_when_configured(tmp_path: Path) -> None:
    """端對端驗證 OpsPiRunner 與 AgyCliRunner 設定 ops_bridge 時透過 POST /v1/agent/exec 於宿主機代跑。"""
    mod = _load_ops_bridge_module()
    work_dir = tmp_path / "nyx_repo"
    work_dir.mkdir()

    seen_calls: list[dict[str, Any]] = []

    class _FakeAgentExecutor:
        def execute(self, **kwargs: Any) -> dict[str, Any]:
            seen_calls.append(kwargs)
            if kwargs["engine"] == "pi":
                stdout = json.dumps(
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"summary_3lines": "宿主機 ops-pi 巡檢完成。\n所有容器狀態正常。\n無異常警報。"},
                            ensure_ascii=False,
                        ),
                    },
                    ensure_ascii=False,
                )
            else:
                stdout = json.dumps(
                    {
                        "type": "result",
                        "result": json.dumps(
                            {"summary_3lines": "宿主機 agy 已完成根因分析。\n建議維持目前網路設定。\n已附驗證紀錄。"},
                            ensure_ascii=False,
                        ),
                    },
                    ensure_ascii=False,
                )
            return {
                "ok": True,
                "engine": kwargs["engine"],
                "cwd": kwargs["cwd"],
                "exit_code": 0,
                "stdout": stdout,
                "stderr": "",
                "mode": kwargs.get("pi_mode") or kwargs.get("agy_profile"),
            }

    cfg = mod.OpsBridgeConfig(
        token="bridge-tok",
        agent_allowed_cwds=(str(work_dir),),
        allowed_compose_roots=(str(work_dir),),
    )
    bridge_app = mod.OpsBridgeApp(cfg, agent_executor=_FakeAgentExecutor())

    def _transport_handler(request: httpx.Request) -> httpx.Response:
        status, payload = bridge_app.handle_request(
            request.method,
            request.url.raw_path.decode("utf-8"),
            auth_header=request.headers.get("Authorization"),
            raw_body=request.content,
        )
        return httpx.Response(status, json=payload)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_transport_handler))
    ops_client = OpsBridgeClient(
        base_url="http://mock-ops.local:18766",
        token="bridge-tok",
        client=http_client,
    )
    try:
        pi_runner = OpsPiRunner(project_root=PROJECT_ROOT, ops_bridge=ops_client)
        agy_runner = AgyCliRunner(project_root=PROJECT_ROOT, ops_bridge=ops_client)
        assert pi_runner.uses_ops_bridge is True
        assert agy_runner.uses_ops_bridge is True

        pi_res = await pi_runner.run("查一下容器狀態", cwd=work_dir, skill_path=".agents/skills/nas-diagnostics/SKILL.md")
        assert pi_res.ok is True
        assert pi_res.engine == "pi"
        assert "ops-pi 巡檢完成" in pi_res.summary_3lines
        assert seen_calls[0]["engine"] == "pi"
        assert seen_calls[0]["pi_mode"] == "json"
        # 未設 ssot_root 時，不把任務 cwd 硬組為不存在的 <work_dir>/AGENTS.md，改透傳 skill_path 交由宿主機解析
        assert f"{work_dir.as_posix()}/AGENTS.md" not in seen_calls[0]["prompt"]
        assert seen_calls[0]["skill_path"] == ".agents/skills/nas-diagnostics/SKILL.md"

        agy_res = await agy_runner.run("深度診斷容器", cwd=work_dir, profile="readonly_diag")
        assert agy_res.ok is True
        assert agy_res.engine == "agy"
        assert agy_res.profile == "readonly_diag"
        assert "agy 已完成根因分析" in agy_res.summary_3lines
        assert seen_calls[1]["engine"] == "agy"
        assert seen_calls[1]["agy_profile"] == "readonly_diag"

        # 驗證 Ops Bridge 離線時優雅降級回報 exit_code=125（不拋例外）
        offline_client = OpsBridgeClient(base_url="", token="")
        offline_runner = AgyCliRunner(project_root=PROJECT_ROOT, ops_bridge=offline_client)
        fail_res = await offline_runner.run("測試離線", cwd=work_dir, profile="proposal_diff")
        assert fail_res.ok is False
        assert fail_res.exit_code == 125
        assert "Ops Bridge" in fail_res.stderr
    finally:
        await http_client.aclose()


def test_ops_bridge_systemd_unit_memory_and_host_bins() -> None:
    """驗證 nyx-ops-bridge.service 已放寬記憶體上限並宣告宿主機 pi / agy 路徑。"""
    unit_text = (PROJECT_ROOT / "deploy" / "nas" / "nyx-ops-bridge.service").read_text(encoding="utf-8")
    assert "MemoryMax=1536M" in unit_text
    assert "OPS_PI_BIN=/home/nasadmin/.npm-global/bin/pi" in unit_text
    assert "AGY_CLI_BIN=/home/nasadmin/.local/bin/agy" in unit_text


@pytest.mark.asyncio
async def test_real_pi_json_ndjson_deduplication() -> None:
    """使用 NAS 實機 `pi --no-session -p --mode json` 輸出樣本，驗證文字不重複拼接且工具輪次不重複計數。"""
    sample_stdout = "\n".join(
        [
            json.dumps({"type": "agent_start"}),
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "toolCall", "id": "call_1", "name": "bash"},
                            {"type": "text", "text": "測試成功"},
                        ],
                    },
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "type": "turn_end",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "toolCall", "id": "call_1", "name": "bash"},
                            {"type": "text", "text": "測試成功"},
                        ],
                    },
                    "toolResults": [],
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "type": "agent_end",
                    "messages": [
                        {"role": "assistant", "content": [{"type": "text", "text": "測試成功"}]},
                    ],
                },
                ensure_ascii=False,
            ),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ]
    )

    def _fake_pi(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        assert stdin_text is None
        assert "-p" in cmd and "--mode" in cmd and "json" in cmd
        return 0, sample_stdout, ""

    runner = OpsPiRunner(project_root=PROJECT_ROOT, subprocess_runner=_fake_pi)
    res = await runner.run("請回報測試成功", cwd=PROJECT_ROOT)
    assert res.ok is True
    assert res.raw_output == "測試成功"
    assert res.summary_3lines.count("測試成功") == 1
    assert res.tool_rounds == 1


@pytest.mark.asyncio
async def test_real_agy_stream_json_parsing_and_empty_ndjson_guard() -> None:
    """使用 NAS 實機 `agy --output-format stream-json` 輸出樣本，驗證解析、工具輪次統計與純 NDJSON 無正文防呆。"""
    # 1. 完整樣本：init + step_update(工具 + agent_response) + result.response
    full_sample = "\n".join(
        [
            json.dumps({"event": "init", "conversation_id": "c1", "init": {"cwd": "/srv", "tools": ["bash"]}}),
            json.dumps(
                {"event": "step_update", "step_update": {"step_index": 0, "state": "DONE", "step_type": "user_input"}}
            ),
            json.dumps(
                {"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "run_command"}}
            ),
            json.dumps(
                {"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "run_command"}}
            ),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {"step_index": 2, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "測試"},
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {"step_index": 2, "state": "DONE", "step_type": "agent_response", "text_delta": "成功\n"},
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "event": "result",
                    "result": {"conversation_id": "c1", "status": "SUCCESS", "response": "測試成功\n", "num_turns": 1},
                },
                ensure_ascii=False,
            ),
        ]
    )

    runner_full = AgyCliRunner(
        project_root=PROJECT_ROOT,
        subprocess_runner=lambda **_: (0, full_sample, ""),
    )
    res_full = await runner_full.run("請測試", cwd=PROJECT_ROOT, profile="readonly_diag")
    assert res_full.ok is True
    assert res_full.raw_output == "測試成功"
    assert res_full.summary_3lines == "測試成功"
    assert res_full.tool_rounds == 1

    # 2. 無 result 事件時，正確拼接 step_update(agent_response).text_delta
    delta_only = "\n".join(
        [
            json.dumps({"event": "init", "conversation_id": "c2"}),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "第一段"},
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "第二段"},
                },
                ensure_ascii=False,
            ),
        ]
    )
    runner_delta = AgyCliRunner(
        project_root=PROJECT_ROOT,
        subprocess_runner=lambda **_: (0, delta_only, ""),
    )
    res_delta = await runner_delta.run("請測試串流", cwd=PROJECT_ROOT, profile="proposal_diff")
    assert res_delta.raw_output == "第一段第二段"

    # 3. 純 NDJSON 無任何正文時，絕不可把原始 {"event":...} JSON 字串印給使用者
    empty_ndjson = "\n".join(
        [
            json.dumps({"event": "init", "conversation_id": "c3"}),
            json.dumps({"event": "result", "result": {"conversation_id": "c3", "status": "SUCCESS", "response": ""}}),
        ]
    )
    runner_empty = AgyCliRunner(
        project_root=PROJECT_ROOT,
        subprocess_runner=lambda **_: (0, empty_ndjson, ""),
    )
    res_empty = await runner_empty.run("空白測試", cwd=PROJECT_ROOT, profile="readonly_diag")
    assert res_empty.raw_output == ""
    assert '{"event"' not in res_empty.summary_3lines
    assert "未回傳可讀正文" in res_empty.summary_3lines


@pytest.mark.asyncio
async def test_orchestrator_tool_loop_exhausted_triggers_summary_call() -> None:
    """驗證協調器在工具迴圈耗盡且尚未輸出正文時，自動補發一次不帶 tools 的強制純文字總結呼叫。"""
    from nyx.agent.models import AgentMessage, AgentProject
    from nyx.agent.orchestrator import AgentOrchestrator
    from nyx.llm.types import StreamEvent, ToolCall, ToolResult

    class _ToolHeavyLLM(BaseLLMProvider):
        def __init__(self) -> None:
            self.call_tools_seen: list[bool] = []

        @property
        def provider_name(self) -> str:
            return "fake"

        @property
        def model_name(self) -> str:
            return "fake-agent"

        async def generate(self, messages, *, system_instruction=None, options=None) -> str:
            return ""

        async def stream(self, messages, *, system_instruction=None, options=None):  # type: ignore[override]
            yield ""

        async def stream_events(self, messages, *, system_instruction=None, options=None):  # type: ignore[override]
            has_tools = bool(options and options.tools)
            self.call_tools_seen.append(has_tools)
            if has_tools:
                # 前兩輪都只呼叫工具、不吐文字
                idx = len(self.call_tools_seen)
                yield StreamEvent.from_tool_call(
                    ToolCall(id=f"c_{idx}", name="ops_docker_status", arguments={"service_id": f"svc_{idx}"})
                )
            elif len(self.call_tools_seen) == 2:
                # 迴圈最後一輪（is_last_round=True）仍模擬模型沒吐文字
                return
            else:
                # 補發的純文字收斂總結呼叫（tools=None）
                yield StreamEvent.text_delta("目前已查詢 2 個 Docker 容器（svc_1、svc_2），全數運行正常，無異常項目。")

    llm = _ToolHeavyLLM()
    orch = AgentOrchestrator(llm_provider=llm, max_tool_rounds=2)
    now_iso = "2026-12-13T00:00:00+00:00"
    project = AgentProject(
        id=1,
        title="Docker 巡檢",
        cwd="/srv/docker/compose/nyx",
        last_active_at=now_iso,
        created_at=now_iso,
        updated_at=now_iso,
    )
    user_msg = AgentMessage(
        id=1,
        project_id=1,
        role="user",
        content="目前 NAS 上有哪幾個 Docker 容器正在跑，有沒有異常？",
        created_at=now_iso,
    )
    streamed: list[str] = []

    async def _exec_tool(call: ToolCall) -> ToolResult:
        return ToolResult(call_id=call.id, name=call.name, output='{"running": true, "health": "healthy"}')

    async def _on_chunk(text: str) -> None:
        streamed.append(text)

    res = await orch.run_turn(
        project=project,
        recent_messages=[user_msg],
        project_docs=None,
        notes=[],
        recent_jobs=[],
        tool_executor=_exec_tool,
        on_chunk=_on_chunk,
    )
    assert res.tool_calls_count == 1
    assert "已處理完成本輪協調動作" not in res.reply_text
    assert "運行正常" in res.reply_text
    assert llm.call_tools_seen == [True, False, False]


@pytest.mark.asyncio
async def test_capabilities_and_agent_status_report_ops_bridge_not_herdr_when_dual_engine_enabled(
    tmp_path: Path,
) -> None:
    """驗證啟用雙引擎模式時，即使殘留 AGENT_BRIDGE_URL，/api/capabilities 與 /api/agent/status 皆回報 ops_bridge 與 [pi, agy]。"""
    from fastapi.testclient import TestClient

    from nyx.config import Settings
    from nyx.web.app import create_app

    mod = _load_ops_bridge_module()
    cfg = mod.OpsBridgeConfig(
        token="cap-tok",
        agent_allowed_cwds=(str(tmp_path),),
        allowed_compose_roots=(str(tmp_path),),
    )
    bridge_app = mod.OpsBridgeApp(cfg)

    def _transport(request: httpx.Request) -> httpx.Response:
        st, payload = bridge_app.handle_request(
            request.method,
            request.url.raw_path.decode("utf-8"),
            auth_header=request.headers.get("Authorization"),
            raw_body=request.content,
        )
        return httpx.Response(st, json=payload)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_transport))
    ops_client = OpsBridgeClient(base_url="http://mock-ops.local:18766", token="cap-tok", client=http_client)
    settings = Settings(
        db_path=tmp_path / "nyx.db",
        agent_db_path=tmp_path / "agent.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        enable_dual_engine_runners=True,
        agent_allowed_cwds=str(tmp_path),
        ops_bridge_url="http://mock-ops.local:18766",
        ops_bridge_token="cap-tok",
    )
    app = create_app(
        settings=settings,
        provider=_FakeClassifierLLM("ok"),
        ops_bridge_client=ops_client,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    try:
        with TestClient(app) as client:
            r_cap = client.get("/api/capabilities")
            assert r_cap.status_code == 200
            cap = r_cap.json()
            assert cap["ops_bridge"]["capabilities"]["agent_exec"] == ["pi", "agy"]
            ah = cap["agent_host"]
            assert ah["dual_engine_enabled"] is True
            assert ah["bridge"] == "ops_bridge"
            assert ah["available"] is True
            assert ah["active_engines"] == ["pi", "agy"]
            assert "codex" not in ah["active_engines"]

            r_st = client.get("/api/agent/status")
            assert r_st.status_code == 200
            st = r_st.json()
            assert st["bridge_online"] is True
            assert st["supported_engines"] == ["pi", "agy"]
            assert "codex" not in st["supported_engines"]

            # 驗證 AGY 模型與思考強度可經由 /api/runtime/settings 熱切換與持久化
            r_rt_patch = client.patch(
                "/api/runtime/settings",
                json={"agy_model": "gemini-4-hydrogen-medium", "agy_effort": "low"},
            )
            assert r_rt_patch.status_code == 200
            rt_data = r_rt_patch.json()["settings"]
            assert rt_data["agy_model"] == "gemini-4-hydrogen-medium"
            assert rt_data["agy_effort"] == "low"

            r_rt_bad = client.patch("/api/runtime/settings", json={"agy_effort": "turbo_invalid"})
            assert r_rt_bad.status_code == 400
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_agy_multi_turn_response_takes_final_step_and_detects_canceled() -> None:
    """驗證多輪 agent_response 僅取最後一輪結論（不混入開場旁白），且遭 CANCELED 時明確判失敗。"""
    # 1. 多輪 agent_response（無 result 事件時）：step 1 為過渡開場白，step 3 為最終結論
    multi_step_ndjson = "\n".join(
        [
            json.dumps({"event": "init", "conversation_id": "m1"}),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "I will first inspect the directory."},
                }
            ),
            json.dumps(
                {"event": "step_update", "step_update": {"step_index": 2, "state": "DONE", "step_type": "view_file"}}
            ),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {"step_index": 3, "state": "DONE", "step_type": "agent_response", "text_delta": "已完成檢查，所有服務運作正常。"},
                },
                ensure_ascii=False,
            ),
        ]
    )
    runner_multi = AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=lambda **_: (0, multi_step_ndjson, ""))
    res_multi = await runner_multi.run("巡檢", cwd=PROJECT_ROOT, profile="readonly_diag")
    assert res_multi.ok is True
    assert res_multi.raw_output == "已完成檢查，所有服務運作正常。"
    assert "I will first inspect" not in res_multi.summary_3lines

    # 2. 工具被 CANCELED（無 SUCCESS result）→ ok 必須為 False，絕不誤判正常完成
    canceled_ndjson = "\n".join(
        [
            json.dumps({"event": "init", "conversation_id": "m2"}),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "I will first inspect..."},
                }
            ),
            json.dumps(
                {"event": "step_update", "step_update": {"step_index": 2, "state": "CANCELED", "step_type": "list_dir"}}
            ),
            json.dumps(
                {"event": "result", "result": {"conversation_id": "m2", "status": "CANCELED", "response": "I will first inspect..."}}
            ),
        ]
    )
    runner_canceled = AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=lambda **_: (0, canceled_ndjson, ""))
    res_canceled = await runner_canceled.run("巡檢", cwd=PROJECT_ROOT, profile="readonly_diag")
    assert res_canceled.ok is False
    assert "CANCELED" in res_canceled.stderr or "未完成" in res_canceled.summary_3lines


def test_frontend_llm_tab_has_agy_model_and_effort_controls() -> None:
    """驗證前端「模型與 API 管理」分頁具備 AGY 模型與思考強度選擇元件，且已清除廢棄 Herdr UI 字樣。"""
    html = (PROJECT_ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="agyModelSelect"' in html
    assert 'id="agyEffortSelect"' in html
    assert 'id="saveAgySettingsBtn"' in html
    assert "gemini-4-hydrogen-medium" in html
    assert "Herdr 離線降級" not in html
    assert "Workspace 待重建" not in html
    assert "封存並回收 Herdr Workspace" not in html


@pytest.mark.asyncio
async def test_explicit_skill_path_priority_and_browser_user_agent_not_misrouted() -> None:
    """驗證 Job #59 明確點名 nas-diagnostics 不誤配 mcp-tool-dev；Job #60 含瀏覽器 User-Agent 不誤判 Phase 4。"""
    policy = load_routing_policy(PROJECT_ROOT / "routing_policy.yaml")
    router = ThreeTierRouter(policy)

    # Job #59 原話
    d59 = await router.route(
        "/agy 請讀取 Nyx 專案的 AGENTS.md 與 .agents/skills/nas-diagnostics/SKILL.md，用三點中文總結核心規範與雙引擎的分工邊界。"
    )
    assert d59.skill_path == ".agents/skills/nas-diagnostics/SKILL.md"
    assert d59.needs_browser is False

    # Job #60 原話
    d60 = await router.route(
        "請依照 mcp-tool-dev 技能手冊，在技能工廠開發一個唯讀工具 fetch_bahamut_toy_board："
        "抓取巴哈姆特（https://forum.gamer.com.tw/B.php?bsn=60036）列表最新前 5 篇貼文。"
        "請求時請加上常見瀏覽器 User-Agent、適當逾時與錯誤處理。"
    )
    assert d60.needs_browser is False
    assert d60.lane == "skill_dev"
    assert d60.tier == "heavy_agy"
    assert d60.skill_path == ".agents/skills/mcp-tool-dev/SKILL.md"


@pytest.mark.asyncio
async def test_direct_dual_engine_preserves_full_body_and_approval_never_calls_herdr(tmp_path: Path) -> None:
    """驗證技術協調室保留引擎完整三點結論（不截成單句空殼），且雙引擎模式核准高風險任務絕不呼叫舊 Herdr Bridge。"""
    policy = load_routing_policy(PROJECT_ROOT / "routing_policy.yaml")
    router = ThreeTierRouter(policy)

    full_three_points = (
        "1. 安全紅線：嚴禁外洩 .env.secrets 與未經核准修改受保護容器。\n"
        "2. 誠實回報：不得偽造成功，超出唯讀範圍須主動升級交棒。\n"
        "3. 雙引擎分工：ops-pi 負責輕量唯讀快查，AGY CLI 負責深度診斷與跨檔提案。"
    )

    def _agy_three_points(cmd: list[str], cwd: str, stdin_text: str | None, timeout_sec: float):
        return (
            0,
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "status": "SUCCESS",
                        "response": full_three_points,
                    },
                },
                ensure_ascii=False,
            ),
            "",
        )

    dispatcher = DualEngineDispatcher(
        router=router,
        pi_runner=OpsPiRunner(project_root=PROJECT_ROOT, subprocess_runner=_agy_three_points),
        agy_runner=AgyCliRunner(project_root=PROJECT_ROOT, subprocess_runner=_agy_three_points),
    )

    host = AgentHost(
        db_path=tmp_path / "agent.db",
        allowed_cwds=[str(PROJECT_ROOT)],
        dual_dispatcher=dispatcher,
        routing_policy_path=PROJECT_ROOT / "routing_policy.yaml",
    )
    async with host:
        proj = await host.create_project(title="驗收項目", cwd=str(PROJECT_ROOT))
        msg = await host.send_message(
            proj.id,
            "/agy 請讀取 AGENTS.md 與 .agents/skills/nas-diagnostics/SKILL.md 並用三點總結",
            dispatch_mode="direct",
        )
        assert msg is not None
        assert "1. 安全紅線" in msg.content
        assert "2. 誠實回報" in msg.content
        assert "3. 雙引擎分工" in msg.content
        assert msg.meta.get("loaded_skill_path") == ".agents/skills/nas-diagnostics/SKILL.md"

        # 模擬高風險任務進入 awaiting_approval，核准後走雙引擎執行，絕不噴 Herdr Bridge 錯誤
        risky_job = await host.store.create_job(
            proj.id,
            engine="agy",
            prompt_text="請執行高風險分析",
            status="awaiting_approval",
            risk_reason="測試高風險核准",
            approval_payload={"kind": "high_risk"},
        )
        approved = await host.submit_job_decision(risky_job.id, decision="approved")
        assert approved.status in ("running", "done")
        # 等待背景任務結束
        import asyncio
        if host._background_tasks:
            await asyncio.gather(*list(host._background_tasks), return_exceptions=True)
        final_job = await host.store.get_job(risky_job.id)
        assert final_job is not None
        assert final_job.status == "done"
        assert "Herdr Bridge" not in (final_job.error_message or "")


def test_ops_bridge_compact_structured_pi_output_preserves_reply_beyond_128k() -> None:
    """回歸測試（Job #73）：pi --mode json 查 840 筆 ZFS 快照時 agent_end 超過 128KB，壓縮後須完整保留 assistant 正文且不截斷 JSON。"""
    from nyx.agent.runners import _analyze_structured_events

    bridge_path = PROJECT_ROOT / "deploy" / "nas" / "ops_bridge.py"
    spec = importlib.util.spec_from_file_location("nyx_ops_bridge_compact_test", bridge_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["nyx_ops_bridge_compact_test"] = mod
    spec.loader.exec_module(mod)

    huge_snapshot_list = "\n".join(
        f"tank/photos@autosnap_2026-12-13_{i:04d}  12K  52.0G  12K" for i in range(900)
    )
    tool_msg = {"role": "toolResult", "content": [{"type": "text", "text": huge_snapshot_list}]}
    final_answer = "目前系統共有 840 個 ZFS 快照，實際額外佔用空間合計約 2.07 MiB。"
    assistant_msg = {"role": "assistant", "content": [{"type": "text", "text": final_answer}]}

    raw_lines = [
        json.dumps({"type": "tool_execution_start", "toolName": "bash"}),
        json.dumps({"type": "tool_execution_end", "toolName": "bash", "output": huge_snapshot_list}),
        json.dumps({"type": "message_end", "message": tool_msg}),
        json.dumps({"type": "turn_end", "message": {"role": "assistant", "content": []}, "toolResults": [tool_msg]}),
        json.dumps({"type": "message_end", "message": assistant_msg}, ensure_ascii=False),
        json.dumps({"type": "turn_end", "message": assistant_msg, "toolResults": []}, ensure_ascii=False),
        # 模擬實機超過 128KB 的 agent_end（重複打包多份巨量 toolResult）
        json.dumps({"type": "agent_end", "messages": [tool_msg, tool_msg, tool_msg, assistant_msg]}, ensure_ascii=False),
        json.dumps({"type": "agent_settled", "aborted": False}),
    ]
    raw_stdout = "\n".join(raw_lines)
    assert len(raw_stdout) > 128_000

    compacted = mod.compact_structured_agent_output(raw_stdout, max_chars=128_000)
    assert len(compacted) <= 128_000
    # 每一行都必須是完整合法 JSON
    for ln in compacted.splitlines():
        json.loads(ln)

    events = [json.loads(ln) for ln in compacted.splitlines()]
    final_text, tool_rounds, _, _, _, _, _ = _analyze_structured_events(events, compacted)
    assert final_answer in final_text
    assert tool_rounds >= 1
