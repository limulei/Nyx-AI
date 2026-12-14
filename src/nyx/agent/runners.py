"""雙引擎結構化執行層（`ops-pi` RPC/JSON ＋ `AGY CLI` stream-json ＋ L3 自動升降級調度器）。

全面取代舊版 Herdr TUI 終端畫面解析（screen scraping）：
- **SSOT 共用規範注入**：自動讀取專案根目錄 `AGENTS.md`，並依任務軌道主動點名載入對應
  `.agents/skills/<name>/SKILL.md` 路徑。
- **`OpsPiRunner`**：執行 `pi --mode json` / `--mode rpc` 並掛載唯讀 Extension，統計工具輪次與擷取結構化回報。
- **`AgyCliRunner`**：執行 `agy -p --output-format stream-json`，配置 3 組分軌權限 Profile
  （`readonly_diag`、`proposal_diff`、`browser_agent` 預留 Phase 4），對齊 NAS 實機 `agy` 僅支援之
  `--mode (plan|accept-edits|auto)` 與 `--sandbox` 旗標（實機無 `--profile` 參數）。
- **雙執行路徑**：`nyx` 跑在 Docker 容器內而 `pi` / `agy` 安裝於宿主機，因此兩個 Runner 皆支援
  注入 `ops_bridge`（`OpsBridgeClient`），改由宿主機 `POST /v1/agent/exec` 白名單端點代跑；
  未注入時保留本機 `asyncio.create_subprocess_exec` 路徑供單機開發與測試使用。
- **`DualEngineDispatcher`**：整合三層路由、`Pi`→`AGY` 自動升級交棒、`AGY`→`Pi` 限流自動降級，
  以及 `event_translator` 3 行防 OOC 摘要產出。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, Protocol

from nyx.agent.event_translator import extract_summary_3lines, translate_to_three_lines
from nyx.agent.routing_policy import RouteDecision, ThreeTierRouter

AgyProfileName = Literal["readonly_diag", "proposal_diff", "browser_agent"]

# 對齊 Debian NAS 實機 agy CLI：僅支援 --mode (plan|accept-edits|auto)、--sandbox、--model、--effort、
# --settings、--output-format (text|json|stream-json)、-p、--print-timeout（無 --profile 參數）。
# 注意：實機 `--mode plan` 在 `-p` 非互動模式會進入 request-review 並自動 Canceled 任何讀檔操作，
# 故唯讀診斷與提案模式皆改採實機驗證通過之 `--mode auto --sandbox`（受終端沙盒與 SSOT 規範雙重約束）。
# deploy/nas/ops_bridge.py 的 AGENT_EXEC_AGY_PROFILE_FLAGS 必須與此表保持一致。
AGY_PROFILE_FLAGS: dict[AgyProfileName, tuple[str, ...]] = {
    "readonly_diag": ("--mode", "auto", "--sandbox"),
    "proposal_diff": ("--mode", "auto", "--sandbox"),
    "browser_agent": ("--mode", "auto", "--sandbox"),
}

ALLOWED_AGY_EFFORTS: frozenset[str] = frozenset({"none", "low", "medium", "high", "xhigh", "max"})

# Ops Bridge 代跑失敗（離線、驗證失敗、白名單拒絕等）時回報的保留結束碼
OPS_BRIDGE_EXEC_FAILURE_EXIT_CODE = 125


class EngineExecBridge(Protocol):
    """可代為於宿主機執行結構化引擎的 Ops Bridge 介面（由 `OpsBridgeClient.agent_exec` 實作）。"""

    async def agent_exec(
        self,
        *,
        engine: str,
        prompt: str,
        cwd: str,
        timeout_sec: float = ...,
        pi_mode: str | None = None,
        agy_profile: str | None = None,
        agy_model: str | None = None,
        agy_effort: str | None = None,
        skill_path: str | None = None,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class EngineRunResult:
    """單一結構化引擎（Pi 或 AGY CLI）的執行結果。"""

    engine: Literal["pi", "agy"]
    ok: bool
    exit_code: int
    raw_output: str
    stderr: str = ""
    summary_3lines: str = ""
    tool_rounds: int = 0
    sandbox_test_failures: int = 0
    escalate: bool = False
    escalation_reason: str = ""
    structured_payload: dict[str, Any] | None = None
    profile: str = ""
    loaded_skill_path: str | None = None
    escalated_from: str | None = None
    degraded_from: str | None = None
    paused_reason: str = ""


def build_ssot_prompt(
    user_prompt: str,
    *,
    project_root: Path,
    skill_path: str | None = None,
    handoff_evidence: str = "",
    host_root: str | None = None,
    defer_ssot_to_host: bool = False,
) -> str:
    """組裝共用 SSOT 指令：強制宣告遵循 `AGENTS.md` 並於需要時主動點名載入對應 `SKILL.md`。

    - `host_root`：明確指定的宿主機 Nyx 安裝根目錄（如 `/srv/docker/compose/nyx`），與任務 `cwd` 解耦。
    - `defer_ssot_to_host=True`：走 Ops Bridge 代跑且未顯式指定 `host_root` 時，不硬猜或套用任務 `cwd`，
      交由宿主機 `ops_bridge` 確認自身安裝根目錄下的 `AGENTS.md` / `SKILL.md` 實際存在後再前置注入。
    - 本機模式：僅在目標檔案實際存在（`.is_file()`）時才要求引擎讀取，絕不要求讀取不存在的路徑。
    """
    sections: list[str] = []
    if host_root:
        root = host_root.rstrip("/") or "/"
        sections.append(f"[必讀規範] 請嚴格遵守專案根目錄規範檔：{root}/AGENTS.md")
        if skill_path:
            sections.append(
                f"[按需載入 SOP] 本任務請主動讀取並遵循技能手冊：{skill_path}（絕對路徑：{root}/{skill_path.lstrip('/')}），並依手冊指定 JSON 格式結案。"
            )
    elif not defer_ssot_to_host:
        agents_file = project_root / "AGENTS.md"
        if agents_file.is_file():
            sections.append(f"[必讀規範] 請嚴格遵守專案根目錄規範檔：{agents_file.as_posix()}")

        if skill_path:
            resolved_skill = (project_root / skill_path).resolve()
            if resolved_skill.is_file():
                sections.append(
                    f"[按需載入 SOP] 本任務請主動讀取並遵循技能手冊：{skill_path}（絕對路徑：{resolved_skill.as_posix()}），並依手冊指定 JSON 格式結案。"
                )

    if handoff_evidence.strip():
        sections.append(f"[前段引擎已蒐集之證據與交棒脈絡]\n{handoff_evidence.strip()[:3000]}")

    sections.append(f"[使用者任務]\n{user_prompt.strip()}")
    return "\n\n".join(sections)


def parse_ndjson_stream(raw_stdout: str) -> list[dict[str, Any]]:
    """解析 `pi --mode json/rpc` 或 `agy -p --output-format stream-json` 之 NDJSON 事件列。"""
    events: list[dict[str, Any]] = []
    for line in (raw_stdout or "").splitlines():
        cleaned = line.strip()
        if not cleaned or not cleaned.startswith("{"):
            continue
        try:
            obj = json.loads(cleaned)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def _extract_last_json_object(text: str) -> dict[str, Any] | None:
    """從文字輸出中擷取最後一個包含結構化結果的 JSON 物件。"""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(cleaned[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _looks_like_ndjson_only(raw_stdout: str) -> bool:
    """判斷原始輸出是否全由 JSON 行構成（避免解析不到正文時把原始 NDJSON 印給使用者）。"""
    non_empty = [ln.strip() for ln in (raw_stdout or "").splitlines() if ln.strip()]
    if not non_empty:
        return False
    return all(ln.startswith("{") and ln.endswith("}") for ln in non_empty[:5])


def _extract_pi_assistant_text(msg: dict[str, Any]) -> tuple[str, int]:
    """從單則 Pi assistant 訊息物件中擷取合併後的文字內容與工具呼叫次數。"""
    content = msg.get("content")
    text_parts: list[str] = []
    tool_calls = 0
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "")
            if item_type in ("tool_call", "toolCall"):
                tool_calls += 1
            elif item_type == "text":
                t = str(item.get("text") or "").strip()
                if t:
                    text_parts.append(t)
    elif isinstance(content, str) and content.strip():
        text_parts.append(content.strip())
    return "\n".join(text_parts).strip(), tool_calls


_AGY_NON_TOOL_STEP_TYPES: frozenset[str] = frozenset(
    {"", "user_input", "agent_response", "thinking", "thought", "reasoning", "plan"}
)


_AGY_FAILED_STATUSES: frozenset[str] = frozenset({"CANCELED", "CANCELLED", "ERROR", "FAILED", "TIMEOUT", "ABORTED"})


def _analyze_structured_events(
    events: list[dict[str, Any]],
    raw_stdout: str,
) -> tuple[str, int, int, bool, str, dict[str, Any] | None, str]:
    """從結構化 NDJSON 事件中擷取最終文字、工具輪次、失敗次數、升級旗標與異常狀態原因。

    完整支援兩種實機格式：
    1. `pi --no-session -p --mode json`（頂層鍵 `type`：`message_end` / `turn_end` / `agent_end`）：
       僅取最終一則 assistant 回覆文字，絕不把 `message_end`、`turn_end`、`agent_end` 中的同一份文字重複拼接。
    2. `agy --mode ... --output-format stream-json`（頂層鍵 `event`：`init` / `step_update` / `result`）：
       - 優先取 `event == "result"` 的 `result.response`；
       - 若無 `result.response`，依 `step_index` 分組只取**最後一個非空 `agent_response` 步驟**的正文（不把開場旁白混入）；
       - 依 `step_index` 去重統計工具呼叫輪次（排除 `user_input` / `agent_response` 等非工具步驟）；
       - 偵測 `result.status` 非 `SUCCESS` 或工具步驟被 `CANCELED`／`FAILED` 且無正常結案，回傳 `failed_status_reason`。
    """
    pi_last_assistant_text = ""
    legacy_texts: list[str] = []
    agy_result_response = ""
    agy_result_status = ""
    agy_response_by_step: dict[int, list[str]] = {}
    agy_response_step_order: list[int] = []
    agy_response_fallback_deltas: list[str] = []
    agy_tool_step_indices: set[int] = set()
    agy_canceled_steps: list[str] = []
    agy_tool_anonymous_count = 0
    tool_rounds = 0
    test_failures = 0

    for ev in events:
        ev_type = str(ev.get("type") or "").lower()
        ev_event = str(ev.get("event") or "").lower()

        # --- 格式 A：NAS 實機 AGY CLI stream-json（頂層鍵為 "event"） ---
        if ev_event:
            if ev_event == "result":
                res_obj = ev.get("result")
                if isinstance(res_obj, dict):
                    st_raw = str(res_obj.get("status") or "").strip().upper()
                    if st_raw:
                        agy_result_status = st_raw
                    resp_val = res_obj.get("response")
                    if isinstance(resp_val, str) and resp_val.strip():
                        agy_result_response = resp_val.strip()
                elif isinstance(res_obj, str) and res_obj.strip():
                    agy_result_response = res_obj.strip()
            elif ev_event == "step_update":
                step_obj = ev.get("step_update")
                if isinstance(step_obj, dict):
                    step_type = str(step_obj.get("step_type") or "").strip().lower()
                    step_state = str(step_obj.get("state") or "").strip().upper()
                    idx = step_obj.get("step_index")
                    if step_type == "agent_response":
                        delta = step_obj.get("text_delta")
                        if isinstance(delta, str) and delta:
                            if isinstance(idx, int) and not isinstance(idx, bool):
                                if idx not in agy_response_by_step:
                                    agy_response_by_step[idx] = []
                                    agy_response_step_order.append(idx)
                                agy_response_by_step[idx].append(delta)
                            else:
                                agy_response_fallback_deltas.append(delta)
                    elif step_type not in _AGY_NON_TOOL_STEP_TYPES:
                        if isinstance(idx, int) and not isinstance(idx, bool):
                            agy_tool_step_indices.add(idx)
                        else:
                            agy_tool_anonymous_count += 1
                        if step_state in _AGY_FAILED_STATUSES:
                            agy_canceled_steps.append(f"{step_type}:{step_state}")
            continue

        # --- 格式 B：Pi --mode json / rpc（頂層鍵為 "type"） ---
        if ev_type in ("tool_call", "tool_use", "tool_execution_start"):
            tool_rounds += 1
        if ev_type == "test_result" and ev.get("passed") is False:
            test_failures += 1

        if ev_type == "agent_end":
            # agent_end 包含完整 messages 陣列；僅在尚未由 message_end/turn_end 取得時補撈最後一則 assistant 回覆
            if not pi_last_assistant_text and isinstance(ev.get("messages"), list):
                for m in reversed(ev["messages"]):
                    if isinstance(m, dict) and m.get("role") == "assistant":
                        txt, _ = _extract_pi_assistant_text(m)
                        if txt:
                            pi_last_assistant_text = txt
                            break
            continue

        msg = ev.get("message")
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            txt, msg_tools = _extract_pi_assistant_text(msg)
            # 僅於 message_end（或非 turn_end 事件）計入工具呼叫，避免 message_end + turn_end 重複計數
            if ev_type != "turn_end":
                tool_rounds += msg_tools
            if txt:
                pi_last_assistant_text = txt
            continue

        # 向下相容舊式／測試簡化事件：{"type": "result"|"assistant"|"text", "text"|"content"|"result": ...}
        for key in ("result", "text", "content"):
            val = ev.get(key)
            if isinstance(val, str) and val.strip():
                legacy_texts.append(val.strip())

    tool_rounds += len(agy_tool_step_indices) + agy_tool_anonymous_count

    # 多輪 agent_response 僅取最後一個非空步驟的最終結論，避免把第一步過渡開場白截入 summary_3lines
    agy_last_step_text = ""
    for step_idx in reversed(agy_response_step_order):
        joined = "".join(agy_response_by_step[step_idx]).strip()
        if joined:
            agy_last_step_text = joined
            break
    if not agy_last_step_text and agy_response_fallback_deltas:
        agy_last_step_text = "".join(agy_response_fallback_deltas).strip()

    # 判定 AGY 是否處於被取消或未正常完成狀態
    failed_status_reason = ""
    if agy_result_status and agy_result_status in _AGY_FAILED_STATUSES:
        failed_status_reason = f"AGY CLI 執行未完成（status={agy_result_status}）"
    elif agy_canceled_steps and agy_result_status != "SUCCESS":
        failed_status_reason = f"AGY CLI 工具操作遭取消或中止（{', '.join(agy_canceled_steps[:3])}）"

    if agy_result_response:
        final_text = agy_result_response
    elif agy_last_step_text:
        final_text = agy_last_step_text
    elif pi_last_assistant_text:
        final_text = pi_last_assistant_text
    elif legacy_texts:
        final_text = legacy_texts[-1]
    elif events or _looks_like_ndjson_only(raw_stdout):
        # 防呆：原始輸出為 NDJSON 但未解析出任何可讀正文時，絕不回退把原始 JSON 印給使用者
        final_text = ""
    else:
        final_text = (raw_stdout or "").strip()

    structured = _extract_last_json_object(final_text)
    escalate = False
    escalation_reason = ""
    if structured is not None:
        escalate = bool(structured.get("escalate", False))
        escalation_reason = str(structured.get("escalation_reason") or "").strip()
        if isinstance(structured.get("sandbox_test_failures"), int):
            test_failures = max(test_failures, int(structured["sandbox_test_failures"]))

    return final_text, tool_rounds, test_failures, escalate, escalation_reason, structured, failed_status_reason


class OpsPiRunner:
    """宿主機輕量／熱備援 `ops-pi` 結構化執行器（`pi --mode rpc` / `--mode json`，掛載唯讀 Extension）。"""

    def __init__(
        self,
        *,
        pi_bin: str = "pi",
        extension_path: Path | str | None = None,
        project_root: Path | None = None,
        ssot_root: str | None = None,
        mode: Literal["rpc", "json"] = "json",
        subprocess_runner: Callable[..., Any] | None = None,
        ops_bridge: EngineExecBridge | None = None,
    ) -> None:
        self._pi_bin = pi_bin.strip() or "pi"
        self._extension_path = Path(extension_path) if extension_path else None
        self._project_root = (project_root or Path.cwd()).resolve()
        self._ssot_root = (ssot_root or "").strip() or None
        self._mode = mode
        self._subprocess_runner = subprocess_runner
        self._ops_bridge = ops_bridge

    @property
    def uses_ops_bridge(self) -> bool:
        """是否改由宿主機 Ops Bridge 代跑（測試注入 subprocess_runner 時一律走本機路徑）。"""
        return self._ops_bridge is not None and self._subprocess_runner is None

    def build_command(self, prompt: str, *, mode: Literal["rpc", "json"] | None = None) -> list[str]:
        """組裝 `pi` 結構化無頭命令（單次任務預設 `--mode json`，避免 `--mode rpc` 因 stdin EOF 提早中止）。"""
        use_mode = mode or self._mode
        cmd = [self._pi_bin, "--offline", "--no-session"]
        if self._extension_path is not None:
            cmd.extend(["--extension", str(self._extension_path)])
        if use_mode == "rpc":
            cmd.extend(["--mode", "rpc"])
        else:
            cmd.extend(["-p", "--mode", "json", prompt])
        return cmd

    async def run(
        self,
        prompt: str,
        *,
        cwd: str | Path,
        skill_path: str | None = None,
        handoff_evidence: str = "",
        timeout_sec: float = 180.0,
    ) -> EngineRunResult:
        if self.uses_ops_bridge:
            assert self._ops_bridge is not None
            full_prompt = build_ssot_prompt(
                prompt,
                project_root=self._project_root,
                skill_path=skill_path,
                handoff_evidence=handoff_evidence,
                host_root=self._ssot_root,
                defer_ssot_to_host=(self._ssot_root is None),
            )
            rc, stdout, stderr = await _exec_via_ops_bridge(
                self._ops_bridge,
                engine="pi",
                prompt=full_prompt,
                cwd=_posix_cwd(cwd),
                timeout_sec=timeout_sec,
                pi_mode=self._mode,
                skill_path=skill_path,
            )
        else:
            full_prompt = build_ssot_prompt(
                prompt,
                project_root=self._project_root,
                skill_path=skill_path,
                handoff_evidence=handoff_evidence,
            )
            cmd = self.build_command(full_prompt)
            stdin_payload = (
                json.dumps({"type": "prompt", "message": full_prompt}, ensure_ascii=False) + "\n"
                if self._mode == "rpc"
                else None
            )

            rc, stdout, stderr = await _exec_structured_process(
                cmd,
                cwd=str(cwd),
                stdin_text=stdin_payload,
                timeout_sec=timeout_sec,
                custom_runner=self._subprocess_runner,
            )
        events = parse_ndjson_stream(stdout)
        final_text, tool_rounds, test_failures, escalate, esc_reason, structured, _ = _analyze_structured_events(
            events,
            stdout,
        )
        fallback_msg = (
            f"Pi 輕量引擎執行完成，但未回傳可讀正文（exit_code={rc}）。"
            if rc == 0
            else f"Pi 輕量引擎執行失敗（exit_code={rc}）。"
        )
        summary = extract_summary_3lines(structured or final_text) or translate_to_three_lines(
            final_text or stderr,
            fallback=fallback_msg,
        )
        return EngineRunResult(
            engine="pi",
            ok=(rc == 0),
            exit_code=rc,
            raw_output=final_text,
            stderr=stderr,
            summary_3lines=summary,
            tool_rounds=tool_rounds,
            sandbox_test_failures=test_failures,
            escalate=escalate,
            escalation_reason=esc_reason,
            structured_payload=structured,
            profile="ops_pi_readonly",
            loaded_skill_path=skill_path,
        )


class AgyCliRunner:
    """宿主機重型主力 `AGY CLI` 結構化執行器（`agy -p --output-format stream-json`，3 組分軌 Profile）。"""

    def __init__(
        self,
        *,
        agy_bin: str = "/usr/local/bin/agy",
        project_root: Path | None = None,
        ssot_root: str | None = None,
        model: str = "",
        effort: str = "",
        model_getter: Callable[[], str] | None = None,
        effort_getter: Callable[[], str] | None = None,
        subprocess_runner: Callable[..., Any] | None = None,
        ops_bridge: EngineExecBridge | None = None,
    ) -> None:
        self._agy_bin = agy_bin.strip() or "agy"
        self._project_root = (project_root or Path.cwd()).resolve()
        self._ssot_root = (ssot_root or "").strip() or None
        self._model = (model or "").strip()
        self._effort = (effort or "").strip().lower()
        self._model_getter = model_getter
        self._effort_getter = effort_getter
        self._subprocess_runner = subprocess_runner
        self._ops_bridge = ops_bridge

    @property
    def uses_ops_bridge(self) -> bool:
        """是否改由宿主機 Ops Bridge 代跑（測試注入 subprocess_runner 時一律走本機路徑）。"""
        return self._ops_bridge is not None and self._subprocess_runner is None

    def _resolve_model_and_effort(
        self,
        model: str | None = None,
        effort: str | None = None,
    ) -> tuple[str, str]:
        eff_model = (
            model.strip()
            if model is not None
            else (self._model_getter().strip() if self._model_getter is not None else self._model)
        )
        eff_effort = (
            effort.strip().lower()
            if effort is not None
            else (self._effort_getter().strip().lower() if self._effort_getter is not None else self._effort)
        )
        if eff_effort and eff_effort not in ALLOWED_AGY_EFFORTS:
            eff_effort = ""
        # 若模型 ID 本身已內嵌思考強度後綴（如 gemini-4-hydrogen-medium / claude-sonnet-5-5-low），
        # 實機 agy CLI 同時帶 --effort 會報 conflicts with --effort，故自動略過 --effort。
        if eff_model and eff_effort:
            low_model = eff_model.lower()
            if any(low_model.endswith(f"-{lv}") for lv in ALLOWED_AGY_EFFORTS):
                eff_effort = ""
        return eff_model, eff_effort

    def build_command(
        self,
        prompt: str,
        *,
        profile: AgyProfileName = "proposal_diff",
        timeout_sec: float = 300.0,
        model: str | None = None,
        effort: str | None = None,
    ) -> list[str]:
        """組裝 `agy` 分軌命令：`--mode ... [--sandbox] [--model ...] [--effort ...] --output-format stream-json --print-timeout <N>s -p=<prompt>`。

        NAS 實機 `agy` 會將 `-p` 緊接在後的參數視為 prompt，因此所有旗標必須置於 `-p=<prompt>` 之前。
        """
        if profile not in AGY_PROFILE_FLAGS:
            raise ValueError(f"不支援的 AGY CLI 權限 Profile：{profile}")
        clamped_timeout = max(10, int(timeout_sec))
        eff_model, eff_effort = self._resolve_model_and_effort(model, effort)
        cmd = [self._agy_bin, *AGY_PROFILE_FLAGS[profile]]
        if eff_model:
            cmd.extend(["--model", eff_model])
        if eff_effort:
            cmd.extend(["--effort", eff_effort])
        cmd.extend(
            [
                "--output-format",
                "stream-json",
                "--print-timeout",
                f"{clamped_timeout}s",
                f"-p={prompt}",
            ]
        )
        return cmd

    async def run(
        self,
        prompt: str,
        *,
        cwd: str | Path,
        profile: AgyProfileName = "proposal_diff",
        skill_path: str | None = None,
        handoff_evidence: str = "",
        timeout_sec: float = 300.0,
    ) -> EngineRunResult:
        if profile == "browser_agent":
            return EngineRunResult(
                engine="agy",
                ok=False,
                exit_code=0,
                raw_output="",
                stderr="Phase 4 瀏覽器代理（nyx-playwright-novnc）目前為預留插槽，尚未啟用。",
                summary_3lines="網頁瀏覽器代理功能尚未啟用（預留於 Phase 4），本次任務已暫停。",
                profile=profile,
                loaded_skill_path=skill_path,
                paused_reason="phase4_browser_not_enabled",
            )

        if profile not in AGY_PROFILE_FLAGS:
            raise ValueError(f"不支援的 AGY CLI 權限 Profile：{profile}")

        eff_model, eff_effort = self._resolve_model_and_effort()
        if self.uses_ops_bridge:
            assert self._ops_bridge is not None
            full_prompt = build_ssot_prompt(
                prompt,
                project_root=self._project_root,
                skill_path=skill_path,
                handoff_evidence=handoff_evidence,
                host_root=self._ssot_root,
                defer_ssot_to_host=(self._ssot_root is None),
            )
            rc, stdout, stderr = await _exec_via_ops_bridge(
                self._ops_bridge,
                engine="agy",
                prompt=full_prompt,
                cwd=_posix_cwd(cwd),
                timeout_sec=timeout_sec,
                agy_profile=profile,
                agy_model=eff_model or None,
                agy_effort=eff_effort or None,
                skill_path=skill_path,
            )
        else:
            full_prompt = build_ssot_prompt(
                prompt,
                project_root=self._project_root,
                skill_path=skill_path,
                handoff_evidence=handoff_evidence,
            )
            cmd = self.build_command(
                full_prompt,
                profile=profile,
                timeout_sec=timeout_sec,
                model=eff_model,
                effort=eff_effort,
            )
            rc, stdout, stderr = await _exec_structured_process(
                cmd,
                cwd=str(cwd),
                stdin_text=None,
                timeout_sec=timeout_sec,
                custom_runner=self._subprocess_runner,
            )
        events = parse_ndjson_stream(stdout)
        final_text, tool_rounds, test_failures, escalate, esc_reason, structured, failed_status_reason = (
            _analyze_structured_events(events, stdout)
        )
        effective_ok = (rc == 0) and not failed_status_reason
        effective_stderr = stderr
        if failed_status_reason:
            effective_stderr = f"{failed_status_reason}\n{stderr}".strip() if stderr else failed_status_reason

        fallback_msg = (
            f"AGY CLI 重型分析完成，但未回傳可讀正文（exit_code={rc}）。"
            if effective_ok
            else (failed_status_reason or f"AGY CLI 執行失敗（exit_code={rc}）。")
        )
        summary = (
            translate_to_three_lines(effective_stderr, fallback=fallback_msg)
            if failed_status_reason
            else (
                extract_summary_3lines(structured or final_text)
                or translate_to_three_lines(final_text or effective_stderr, fallback=fallback_msg)
            )
        )
        return EngineRunResult(
            engine="agy",
            ok=effective_ok,
            exit_code=rc,
            raw_output=final_text,
            stderr=effective_stderr,
            summary_3lines=summary,
            tool_rounds=tool_rounds,
            sandbox_test_failures=test_failures,
            escalate=escalate,
            escalation_reason=esc_reason,
            structured_payload=structured,
            profile=profile,
            loaded_skill_path=skill_path,
        )


def _posix_cwd(cwd: str | Path) -> str:
    """將工作目錄轉為宿主機 POSIX 路徑字串（容器內 Windows 測試路徑亦統一使用正斜線）。"""
    return str(cwd).replace("\\", "/")


async def _exec_via_ops_bridge(
    bridge: EngineExecBridge,
    *,
    engine: Literal["pi", "agy"],
    prompt: str,
    cwd: str,
    timeout_sec: float,
    pi_mode: str | None = None,
    agy_profile: str | None = None,
    agy_model: str | None = None,
    agy_effort: str | None = None,
    skill_path: str | None = None,
) -> tuple[int, str, str]:
    """透過宿主機 Ops Bridge `POST /v1/agent/exec` 代跑結構化引擎，回傳 (exit_code, stdout, stderr)。

    Bridge 只接受結構化參數（引擎、提示詞、白名單 cwd、唯讀／提案模式與選填 AGY 模型／強度），
    實際命令由宿主機組裝；任何連線、驗證或白名單拒絕錯誤一律轉為保留結束碼 125，絕不讓例外中斷調度流程。
    """
    try:
        data = await bridge.agent_exec(
            engine=engine,
            prompt=prompt,
            cwd=cwd,
            timeout_sec=timeout_sec,
            pi_mode=pi_mode,
            agy_profile=agy_profile,
            agy_model=agy_model,
            agy_effort=agy_effort,
            skill_path=skill_path,
        )
    except Exception as exc:  # noqa: BLE001 - 任何 Bridge 例外皆須轉為結構化失敗結果
        return (
            OPS_BRIDGE_EXEC_FAILURE_EXIT_CODE,
            "",
            f"Ops Bridge 代跑 {engine} 失敗（{exc.__class__.__name__}）：{exc}",
        )

    raw_rc = data.get("exit_code")
    rc = int(raw_rc) if isinstance(raw_rc, int) and not isinstance(raw_rc, bool) else OPS_BRIDGE_EXEC_FAILURE_EXIT_CODE
    return rc, str(data.get("stdout") or ""), str(data.get("stderr") or "")


async def _exec_structured_process(
    cmd: list[str],
    *,
    cwd: str,
    stdin_text: str | None,
    timeout_sec: float,
    custom_runner: Callable[..., Any] | None = None,
) -> tuple[int, str, str]:
    """安全執行子行程（禁止 shell=True），支援測試注入自訂 runner。"""
    if custom_runner is not None:
        res = custom_runner(cmd=cmd, cwd=cwd, stdin_text=stdin_text, timeout_sec=timeout_sec)
        if asyncio.iscoroutine(res):
            res = await res
        return int(res[0]), str(res[1]), str(res[2])

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        return 127, "", f"找不到執行檔：{cmd[0]}（{exc}）"

    try:
        out_b, err_b = await asyncio.wait_for(
            proc.communicate(stdin_text.encode("utf-8") if stdin_text is not None else None),
            timeout=timeout_sec,
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", f"指令執行逾時（>{timeout_sec:g}s）"

    return (
        int(proc.returncode or 0),
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
    )


class DualEngineDispatcher:
    """整合三層路由與 `Pi` ↔ `AGY CLI` 動態升降級的雙引擎調度器。"""

    def __init__(
        self,
        *,
        router: ThreeTierRouter,
        pi_runner: OpsPiRunner,
        agy_runner: AgyCliRunner,
    ) -> None:
        self._router = router
        self._pi_runner = pi_runner
        self._agy_runner = agy_runner

    @property
    def router(self) -> ThreeTierRouter:
        return self._router

    async def execute(
        self,
        prompt: str,
        *,
        cwd: str | Path,
        preferred_engine: str | None = None,
    ) -> tuple[RouteDecision, EngineRunResult]:
        """依三層路由決定初始引擎，並於執行中自動處理 L3 升級（Pi→AGY）與降級（AGY→Pi）。"""
        decision = await self._router.route(prompt, preferred_engine=preferred_engine)

        # Phase 4 預留：強依賴瀏覽器的任務目前暫停並回報，不硬切無瀏覽器能力的 Pi
        if decision.needs_browser:
            res = await self._agy_runner.run(
                decision.cleaned_prompt,
                cwd=cwd,
                profile="browser_agent",
                skill_path=decision.skill_path,
            )
            return decision, res

        # 軌道 A：初始分派至輕量 Pi，必要時自動升級交棒給 AGY CLI
        if decision.tier == "light_pi":
            pi_res = await self._pi_runner.run(
                decision.cleaned_prompt,
                cwd=cwd,
                skill_path=decision.skill_path,
            )
            need_esc, esc_reason = self._router.should_escalate_pi_to_agy(
                tool_rounds=pi_res.tool_rounds,
                sandbox_test_failures=pi_res.sandbox_test_failures,
                explicit_escalate=pi_res.escalate,
                escalation_reason=pi_res.escalation_reason,
                pi_ok=pi_res.ok,
                has_valid_output=bool((pi_res.raw_output or "").strip()),
            )
            if not need_esc:
                return decision, pi_res

            # 自動打包已蒐集證據交棒給 AGY CLI
            evidence = (
                f"升級原因：{esc_reason}\n"
                f"Pi 已執行輪次：{pi_res.tool_rounds}\n"
                f"Pi 已蒐集輸出：\n{pi_res.raw_output[:2000]}"
            )
            agy_res = await self._agy_runner.run(
                decision.cleaned_prompt,
                cwd=cwd,
                profile="proposal_diff",
                skill_path=decision.skill_path,
                handoff_evidence=evidence,
            )
            return (
                decision,
                EngineRunResult(
                    engine="agy",
                    ok=agy_res.ok,
                    exit_code=agy_res.exit_code,
                    raw_output=agy_res.raw_output,
                    stderr=agy_res.stderr,
                    summary_3lines=agy_res.summary_3lines,
                    tool_rounds=agy_res.tool_rounds,
                    sandbox_test_failures=agy_res.sandbox_test_failures,
                    escalate=False,
                    escalation_reason=esc_reason,
                    structured_payload=agy_res.structured_payload,
                    profile=agy_res.profile,
                    loaded_skill_path=agy_res.loaded_skill_path,
                    escalated_from="pi",
                ),
            )

        # 軌道 B：初始分派至重型 AGY CLI，遇 429 / 額度耗盡 / 認證過期自動降級至 Pi（走 LLMRouter）
        agy_profile: AgyProfileName = (
            "readonly_diag" if decision.lane == "docker_ops" and "diff" not in decision.cleaned_prompt.lower() else "proposal_diff"
        )
        agy_res = await self._agy_runner.run(
            decision.cleaned_prompt,
            cwd=cwd,
            profile=agy_profile,
            skill_path=decision.skill_path,
        )
        if not agy_res.ok:
            need_deg, deg_reason = self._router.should_degrade_agy_to_pi(
                error_text=f"{agy_res.stderr}\n{agy_res.raw_output}",
                exit_code=agy_res.exit_code,
            )
            if need_deg:
                pi_fallback = await self._pi_runner.run(
                    decision.cleaned_prompt,
                    cwd=cwd,
                    skill_path=decision.skill_path,
                    handoff_evidence=f"降級通知：{deg_reason}",
                )
                return (
                    decision,
                    EngineRunResult(
                        engine="pi",
                        ok=pi_fallback.ok,
                        exit_code=pi_fallback.exit_code,
                        raw_output=pi_fallback.raw_output,
                        stderr=pi_fallback.stderr,
                        summary_3lines=pi_fallback.summary_3lines,
                        tool_rounds=pi_fallback.tool_rounds,
                        sandbox_test_failures=pi_fallback.sandbox_test_failures,
                        escalate=pi_fallback.escalate,
                        escalation_reason=deg_reason,
                        structured_payload=pi_fallback.structured_payload,
                        profile=pi_fallback.profile,
                        loaded_skill_path=pi_fallback.loaded_skill_path,
                        degraded_from="agy",
                    ),
                )
        return decision, agy_res
