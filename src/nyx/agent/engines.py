"""雙引擎執行器宣告契約（WorkerEngineSpec：Pi 輕量／熱備援 ＋ AGY 重型主力）。

已移除舊版 Codex CLI 與 Herdr TUI 引擎，統一收斂為 `pi` 與 `agy` 雙引擎，
供 `AgentHost`、雙引擎執行器與 `/api/capabilities` 共用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class WorkerEngineSpec:
    """單一底層執行引擎的宣告規格。"""

    id: str  # "pi" | "agy"
    display_name: str
    supports_interactive: bool
    default_timeout_sec: int = 300
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "supports_interactive": self.supports_interactive,
            "default_timeout_sec": self.default_timeout_sec,
            "enabled": self.enabled,
        }


DEFAULT_WORKER_ENGINES: tuple[WorkerEngineSpec, ...] = (
    WorkerEngineSpec(
        id="pi",
        display_name="Pi Coding Agent（輕量／熱備援）",
        supports_interactive=False,
        default_timeout_sec=300,
        enabled=True,
    ),
    WorkerEngineSpec(
        id="agy",
        display_name="Antigravity CLI（重型主力）",
        supports_interactive=False,
        default_timeout_sec=600,
        enabled=True,
    ),
)


def get_worker_engine_spec(engine_id: str) -> WorkerEngineSpec | None:
    """依引擎 ID 查詢內建規格。"""
    key = engine_id.strip().lower()
    for spec in DEFAULT_WORKER_ENGINES:
        if spec.id == key:
            return spec
    return None


def list_worker_engine_specs(*, enabled_only: bool = False) -> list[WorkerEngineSpec]:
    """列出雙引擎規格清單。"""
    if enabled_only:
        return [spec for spec in DEFAULT_WORKER_ENGINES if spec.enabled]
    return list(DEFAULT_WORKER_ENGINES)
