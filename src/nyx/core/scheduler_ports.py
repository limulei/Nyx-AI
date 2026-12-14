"""Phase 4（類 Muse AI 背景常駐個人代理）擴充預留介面骨架。

本階段嚴格不實作背景排程器執行本體、外部推播通道或 Playwright noVNC 容器，
僅定義乾淨的抽象介面、停用預設實作與能力探測結構，確保未來開啟 Phase 4 時
無須重構 Phase 0～3 控制面。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

NotificationChannel = Literal["web", "telegram", "web_push", "noop"]


@dataclass(frozen=True, slots=True)
class BackgroundJobSpec:
    """[Phase 4 預留] 背景常駐個人代理任務規格契約。"""

    job_key: str
    lane: Literal["personal_agent", "docker_ops", "skill_dev"] = "personal_agent"
    trigger_type: Literal["cron", "interval", "event"] = "cron"
    schedule_expr: str = ""
    mcp_tool_name: str = ""
    requires_browser: bool = False
    notify_channel: NotificationChannel = "web"
    checkpoint: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class BasePersonalScheduler(Protocol):
    """[Phase 4 預留] SQLite 背景個人代理排程器介面。"""

    @property
    def enabled(self) -> bool:
        """排程器是否已啟用。"""
        ...

    async def start(self) -> None:
        """啟動排程迴圈。"""
        ...

    async def stop(self) -> None:
        """優雅停止排程迴圈。"""
        ...

    def capability_status(self) -> dict[str, Any]:
        """回報給 `GET /api/capabilities` 的狀態快照。"""
        ...


class DisabledPersonalScheduler:
    """Phase 4 尚未實作前的預設停用佔位實作（零資源消耗、零背景任務）。"""

    @property
    def enabled(self) -> bool:
        return False

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    def capability_status(self) -> dict[str, Any]:
        return {
            "enabled": False,
            "implemented": False,
            "reserved_for": "phase_4",
            "mode": "placeholder",
        }


@runtime_checkable
class BaseNotifier(Protocol):
    """[Phase 4 預留] 外部主動推播通道介面（Telegram Bot / Web Push 等）。"""

    @property
    def channel_name(self) -> NotificationChannel:
        ...

    @property
    def enabled(self) -> bool:
        ...

    async def notify(
        self,
        *,
        title: str,
        summary_3lines: str,
        action_url: str | None = None,
        needs_human: bool = False,
    ) -> bool:
        ...

    def capability_status(self) -> dict[str, Any]:
        ...


class NoopNotifier:
    """預設不發送外部推播的佔位實作（僅由既定 Web UI WebSocket 呈現）。"""

    @property
    def channel_name(self) -> NotificationChannel:
        return "noop"

    @property
    def enabled(self) -> bool:
        return False

    async def notify(
        self,
        *,
        title: str,
        summary_3lines: str,
        action_url: str | None = None,
        needs_human: bool = False,
    ) -> bool:
        del title, summary_3lines, action_url, needs_human
        return False

    def capability_status(self) -> dict[str, Any]:
        return {
            "enabled": False,
            "channel": "noop",
            "reserved_for": "phase_4",
            "supported_future_channels": ["telegram", "web_push"],
        }


def build_phase4_reserved_capabilities(
    *,
    personal_scheduler: BasePersonalScheduler | None = None,
    notifier: BaseNotifier | None = None,
) -> dict[str, Any]:
    """組裝 `GET /api/capabilities` 內的 `phase4_reserved` 區塊。"""
    sched = personal_scheduler or DisabledPersonalScheduler()
    notif = notifier or NoopNotifier()
    return {
        "personal_scheduler": sched.capability_status(),
        "notifier": notif.capability_status(),
        "playwright_novnc": {
            "enabled": False,
            "implemented": False,
            "reserved_for": "phase_4",
            "container_name": "nyx-playwright-novnc",
            "mem_limit": "768m",
        },
    }
