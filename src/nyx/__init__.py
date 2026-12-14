"""Nyx 核心套件入口（採延遲匯入，避免子模組如 `nyx.sandbox.skill_gateway` 連鎖載入 `nyx.cli` 與重型依賴）。"""

from __future__ import annotations

from typing import Any

__all__ = ["main"]


def __getattr__(name: str) -> Any:
    if name == "main":
        from nyx.cli import main

        return main
    raise AttributeError(f"module 'nyx' has no attribute {name!r}")
