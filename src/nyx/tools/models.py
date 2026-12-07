"""輕量工具系統資料模型（權限分級、執行上下文與即時狀態事件）。

零外部依賴設計，面向輕量 NAS 後端：
- `read_only`：唯讀查詢工具，主 Agent 可直接執行（如 NAS 狀態、天氣、查行程）。
- `write_confirm`：具副作用或寫入操作，未經人工核准前一律由護欄攔截（為 Milestone A3 鋪路）。
- `async_delegate`：非同步派工給背景子代理（如 Pi Agent 沙箱，為 Milestone A4 鋪路）。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import shutil
from typing import Any, Literal

from nyx.llm.types import ToolSpec

ToolRiskLevel = Literal["read_only", "write_confirm", "async_delegate"]
ToolStatusKind = Literal["start", "end", "blocked", "error"]

DEFAULT_TOOL_TIMEOUT_SECONDS: float = 8.0
DEFAULT_TOOL_MAX_OUTPUT_CHARS: int = 4000

ToolHandler = Callable[
    [dict[str, Any], "ToolContext"],
    Awaitable[Any] | Any,
]


@dataclass(frozen=True, slots=True)
class ToolContext:
    """單次工具執行的上下文資訊。"""

    character_id: str
    session_id: int | None = None
    approved_call_ids: frozenset[str] = field(default_factory=frozenset)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolStatusEvent:
    """工具執行過程中的即時狀態事件（供 WebSocket / CLI 通知使用者）。"""

    status: ToolStatusKind
    tool_name: str
    call_id: str
    risk_level: ToolRiskLevel | None = None
    duration_ms: float | None = None
    summary: str = ""


@dataclass(frozen=True, slots=True)
class ToolHandlerResult:
    """Tool Handler 統一標準回傳契約（避免與 `nyx.llm.types.ToolResult` 撞名）。

    `prompt_hint` 僅供當輪防 OOC 短提示使用，絕不寫入 `chat_messages`。
    """

    ok: bool = True
    data: Any = None
    error: str | None = None
    ephemeral: bool = False
    prompt_hint: str | None = None


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """單一已註冊工具的完整定義與安全護欄設定。"""

    name: str
    description: str
    handler: ToolHandler
    parameters: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    risk_level: ToolRiskLevel = "read_only"
    ephemeral: bool = False
    timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS
    max_output_chars: int = DEFAULT_TOOL_MAX_OUTPUT_CHARS
    required_binaries: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("ToolDefinition 的 name 不可為空白")
        if not self.description.strip():
            raise ValueError("ToolDefinition 的 description 不可為空白")
        if self.timeout_seconds <= 0:
            raise ValueError("ToolDefinition 的 timeout_seconds 必須大於 0")
        if self.max_output_chars < 64:
            raise ValueError("ToolDefinition 的 max_output_chars 不可小於 64")

    def check_requirements(self) -> tuple[bool, str | None]:
        """以 `shutil.which()` 檢查外部二進位依賴是否齊全，缺漏時回傳停用原因而不影響啟動。"""
        if not self.required_binaries:
            return True, None
        missing = [binary for binary in self.required_binaries if not shutil.which(binary)]
        if missing:
            return False, f"缺少必要系統指令：{', '.join(missing)}"
        return True, None

    def to_spec(self) -> ToolSpec:
        """轉出精簡且跨供應商相容的 `ToolSpec` 供 LLM 使用。"""
        return ToolSpec(
            name=self.name,
            description=self.description,
            parameters=self.parameters,
        )
