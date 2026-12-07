"""Worker Bridge 抽象介面（BaseWorkerBridge）與離線降級實作（DisabledWorkerBridge）。

沿用既有 `HerdrBridgeClient` 的 8 支端點方法簽名以確保 `AgentHost` 與既有測試完全相容，
同時提供標準化的 `bridge_name`、`protocol_version` 與 `DisabledWorkerBridge` 優雅降級實作。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Literal

from nyx.agent.models import (
    AgentEngine,
    BridgeHealthResponse,
    BridgePaneDispatchResponse,
    BridgePaneRespondResponse,
    BridgePaneStatusResponse,
    BridgeProjectDocsResponse,
    BridgeWorkspaceResponse,
)

BridgeRespondAction = Literal["approve", "reject", "input", "keys"]


class BaseWorkerBridge(ABC):
    """底層工具人執行橋接器的統一非同步抽象介面。"""

    bridge_name: str = "disabled"  # "herdr" | "disabled"
    protocol_version: str = "1.0"

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        """是否已設定並啟用 Bridge 連線。"""

    @property
    def base_url(self) -> str:
        """回傳 Bridge Base URL（停用時為空字串）。"""
        return ""

    @abstractmethod
    async def check_health(self) -> BridgeHealthResponse:
        """查詢 Bridge 健康狀態與可用工具人引擎（絕不拋錯）。"""

    @abstractmethod
    async def ensure_workspace(
        self,
        *,
        project_id: int,
        label: str,
        cwd: str,
        existing_workspace_id: str | None = None,
    ) -> BridgeWorkspaceResponse:
        """建立或復用項目專屬 Workspace。"""

    @abstractmethod
    async def close_workspace(self, workspace_id: str) -> bool:
        """回收閒置或封存的 Workspace。"""

    @abstractmethod
    async def dispatch_pane(
        self,
        *,
        workspace_id: str,
        engine: AgentEngine,
        prompt: str,
        cwd: str,
        pane_id: str | None = None,
    ) -> BridgePaneDispatchResponse:
        """在 Workspace 內啟動或復用指定引擎窗格並派送指令。"""

    @abstractmethod
    async def get_pane_status(
        self,
        pane_id: str,
        *,
        tail_lines: int = 40,
    ) -> BridgePaneStatusResponse:
        """查詢窗格狀態與已去色碼／脫敏之末段輸出。"""

    @abstractmethod
    async def respond_pane(
        self,
        pane_id: str,
        *,
        action: BridgeRespondAction,
        text: str = "",
        keys: Sequence[str] = (),
    ) -> BridgePaneRespondResponse:
        """針對 `blocked` 窗格透傳核准、拒絕或補句。"""

    @abstractmethod
    async def cancel_pane(self, pane_id: str) -> bool:
        """中斷該窗格目前執行中的任務。"""

    @abstractmethod
    async def get_project_docs(
        self,
        *,
        cwd: str,
        max_chars: int = 4000,
    ) -> BridgeProjectDocsResponse:
        """唯讀讀取目標專案之 `AGENTS.md` / `PROGRESS.md`。"""

    async def close(self) -> None:
        """釋放底層連線資源。"""
        return None


class DisabledWorkerBridge(BaseWorkerBridge):
    """未設定 `AGENT_BRIDGE_URL` 時自動啟用的優雅降級實作（不報錯不崩潰）。"""

    bridge_name: str = "disabled"
    protocol_version: str = "1.0"

    def __init__(self, *, reason: str = "尚未設定 AGENT_BRIDGE_URL，Worker Bridge 目前為停用狀態") -> None:
        self._reason = reason

    @property
    def is_configured(self) -> bool:
        return False

    def _raise_offline(self) -> None:
        from nyx.agent.bridge_client import HerdrBridgeOfflineError

        raise HerdrBridgeOfflineError(self._reason)

    async def check_health(self) -> BridgeHealthResponse:
        return BridgeHealthResponse(
            ok=False,
            herdr_alive=False,
            supported_engines=[],
            error=self._reason,
        )

    async def ensure_workspace(
        self,
        *,
        project_id: int,
        label: str,
        cwd: str,
        existing_workspace_id: str | None = None,
    ) -> BridgeWorkspaceResponse:
        self._raise_offline()
        raise AssertionError("unreachable")

    async def close_workspace(self, workspace_id: str) -> bool:
        self._raise_offline()
        raise AssertionError("unreachable")

    async def dispatch_pane(
        self,
        *,
        workspace_id: str,
        engine: AgentEngine,
        prompt: str,
        cwd: str,
        pane_id: str | None = None,
    ) -> BridgePaneDispatchResponse:
        self._raise_offline()
        raise AssertionError("unreachable")

    async def get_pane_status(
        self,
        pane_id: str,
        *,
        tail_lines: int = 40,
    ) -> BridgePaneStatusResponse:
        self._raise_offline()
        raise AssertionError("unreachable")

    async def respond_pane(
        self,
        pane_id: str,
        *,
        action: BridgeRespondAction,
        text: str = "",
        keys: Sequence[str] = (),
    ) -> BridgePaneRespondResponse:
        self._raise_offline()
        raise AssertionError("unreachable")

    async def cancel_pane(self, pane_id: str) -> bool:
        self._raise_offline()
        raise AssertionError("unreachable")

    async def get_project_docs(
        self,
        *,
        cwd: str,
        max_chars: int = 4000,
    ) -> BridgeProjectDocsResponse:
        return BridgeProjectDocsResponse()
