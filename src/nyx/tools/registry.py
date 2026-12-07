"""輕量工具註冊表與執行護欄（ToolRegistry）。

統一管理工具註冊、Schema 匯出、讀寫分離攔截、非同步超時保護、
同步函式自動 offload 至執行緒池，以及輸出字數截斷與錯誤安全包裝。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import time
from typing import Any

from nyx.llm.types import ToolCall, ToolResult, ToolSpec
from nyx.tools.models import ToolContext, ToolDefinition, ToolHandlerResult

TRUNCATION_SUFFIX: str = "\n...（輸出過長已截斷）"


def _serialize_tool_output(raw: Any) -> str:
    """將工具回傳值轉為乾淨的 UTF-8 字串（保留中文不跳脫）。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, (dict, list, tuple, int, float, bool)):
        try:
            return json.dumps(raw, ensure_ascii=False)
        except TypeError:
            return str(raw)
    return str(raw)


def _truncate_output(text: str, max_chars: int) -> tuple[str, bool]:
    """將過長的工具輸出安全截斷在 `max_chars` 字元內。"""
    if len(text) <= max_chars:
        return text, False
    budget = max(1, max_chars - len(TRUNCATION_SUFFIX))
    return text[:budget] + TRUNCATION_SUFFIX, True


class ToolRegistry:
    """集中管理主 Agent 可呼叫的白名單工具與執行護欄。"""

    def __init__(self, tools: list[ToolDefinition] | tuple[ToolDefinition, ...] = ()) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: ToolDefinition) -> None:
        """註冊一支工具（同名不可重複覆蓋，避免意外劫持）。"""
        key = tool.name.strip()
        if key in self._tools:
            raise ValueError(f"工具 '{key}' 已註冊，請先移除或使用不同名稱")
        self._tools[key] = tool

    def unregister(self, name: str) -> bool:
        """移除指定工具，若原本存在則回傳 True。"""
        return self._tools.pop(name.strip(), None) is not None

    def get(self, name: str) -> ToolDefinition | None:
        """依名稱查詢已註冊工具。"""
        return self._tools.get(name.strip())

    def list_tools(self) -> list[ToolDefinition]:
        """依註冊順序列出所有工具定義。"""
        return list(self._tools.values())

    def list_specs(self) -> tuple[ToolSpec, ...]:
        """依固定順序匯出所有可用工具的 `ToolSpec`（缺漏依賴者自動停用，維持前綴穩定）。"""
        specs: list[ToolSpec] = []
        for tool in self._tools.values():
            ok, _ = tool.check_requirements()
            if ok:
                specs.append(tool.to_spec())
        return tuple(specs)

    def list_capabilities(self) -> list[dict[str, Any]]:
        """彙報所有已註冊工具的可用狀態與依賴缺失原因（供 `/api/capabilities` 使用）。"""
        items: list[dict[str, Any]] = []
        for tool in self._tools.values():
            ok, reason = tool.check_requirements()
            items.append(
                {
                    "name": tool.name,
                    "risk_level": tool.risk_level,
                    "ephemeral": tool.ephemeral,
                    "required_binaries": list(tool.required_binaries),
                    "available": ok,
                    "missing_reason": reason,
                }
            )
        return items

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name.strip() in self._tools

    async def execute(self, call: ToolCall, ctx: ToolContext) -> ToolResult:
        """在完整安全護欄保護下執行單一 `ToolCall`，絕不向外拋出未處理例外。"""
        started = time.perf_counter()
        tool = self.get(call.name)
        if tool is None:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return ToolResult(
                call_id=call.id,
                name=call.name,
                output=f"錯誤：找不到已註冊的工具 '{call.name}'。",
                is_error=True,
                duration_ms=elapsed_ms,
                raw_metadata={"error_kind": "unknown_tool"},
            )

        # 二進位依賴檢查：缺漏時自動標記不可用而不崩潰
        req_ok, missing_reason = tool.check_requirements()
        if not req_ok:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return ToolResult(
                call_id=call.id,
                name=tool.name,
                output=f"工具 '{tool.name}' 目前不可用：{missing_reason}",
                is_error=True,
                duration_ms=elapsed_ms,
                raw_metadata={"error_kind": "missing_requirements", "missing_reason": missing_reason},
            )

        # 讀寫分離硬性護欄：write_confirm 類工具未獲明確人工核准前一律攔截
        if tool.risk_level == "write_confirm" and call.id not in ctx.approved_call_ids:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return ToolResult(
                call_id=call.id,
                name=tool.name,
                output=(
                    f"操作已暫停：工具 '{tool.name}' 屬於需要人工確認的寫入操作，"
                    "請先向使用者清楚說明預計執行的內容與影響，待使用者確認後再執行。"
                ),
                is_error=True,
                duration_ms=elapsed_ms,
                raw_metadata={
                    "blocked": True,
                    "blocked_reason": "requires_human_confirmation",
                    "risk_level": tool.risk_level,
                },
            )

        try:
            args = dict(call.arguments) if isinstance(call.arguments, dict) else {}
            if inspect.iscoroutinefunction(tool.handler):
                coro = tool.handler(args, ctx)
            else:
                # 同步阻塞函式（如 psutil 系統讀取）自動轉移至執行緒池，避免卡住 FastAPI Event Loop
                async def _run_sync() -> Any:
                    result = await asyncio.to_thread(tool.handler, args, ctx)
                    if inspect.isawaitable(result):
                        return await result
                    return result

                coro = _run_sync()

            raw_output = await asyncio.wait_for(coro, timeout=tool.timeout_seconds)
        except TimeoutError:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return ToolResult(
                call_id=call.id,
                name=tool.name,
                output=f"工具 '{tool.name}' 執行逾時（超過 {tool.timeout_seconds:g} 秒），請稍後再試或改以其他方式協助使用者。",
                is_error=True,
                duration_ms=elapsed_ms,
                raw_metadata={"error_kind": "timeout"},
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return ToolResult(
                call_id=call.id,
                name=tool.name,
                output=f"工具 '{tool.name}' 執行失敗：{exc}",
                is_error=True,
                duration_ms=elapsed_ms,
                raw_metadata={"error_kind": type(exc).__name__},
            )

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        extra_meta: dict[str, Any] = {}
        is_error = False
        payload_to_serialize: Any = raw_output

        if isinstance(raw_output, ToolHandlerResult):
            is_error = not raw_output.ok
            if raw_output.ephemeral:
                extra_meta["ephemeral"] = True
            if raw_output.prompt_hint and raw_output.prompt_hint.strip():
                extra_meta["prompt_hint"] = raw_output.prompt_hint.strip()
            if is_error:
                payload_to_serialize = raw_output.error or f"工具 '{tool.name}' 回報執行失敗。"
            else:
                payload_to_serialize = raw_output.data

        serialized = _serialize_tool_output(payload_to_serialize)
        final_output, truncated = _truncate_output(serialized, tool.max_output_chars)
        return ToolResult(
            call_id=call.id,
            name=tool.name,
            output=final_output,
            is_error=is_error,
            truncated=truncated,
            duration_ms=elapsed_ms,
            raw_metadata=extra_meta,
        )
