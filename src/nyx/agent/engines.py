"""工具人 Agent 執行引擎宣告契約（WorkerEngineSpec）。

將 `codex`、`pi` 與預留的 `agy`（Milestone A3b）從硬編碼字串收斂為統一結構，
供 `AgentHost`、`HerdrBridgeClient` 與 `/api/capabilities` 共用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class WorkerEngineSpec:
    """單一底層工具人執行引擎的宣告規格。"""

    id: str  # "codex" | "pi" | "agy"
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
        id="codex",
        display_name="Codex CLI",
        supports_interactive=True,
        default_timeout_sec=300,
        enabled=True,
    ),
    WorkerEngineSpec(
        id="pi",
        display_name="Pi Coding Agent",
        supports_interactive=True,
        default_timeout_sec=300,
        enabled=True,
    ),
    WorkerEngineSpec(
        id="agy",
        display_name="Antigravity CLI (預留 A3b)",
        supports_interactive=True,
        default_timeout_sec=600,
        enabled=False,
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
    """列出工具人執行引擎規格清單。"""
    if enabled_only:
        return [spec for spec in DEFAULT_WORKER_ENGINES if spec.enabled]
    return list(DEFAULT_WORKER_ENGINES)
