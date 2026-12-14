#!/usr/bin/env python3
"""Phase 3 MCP Skill 唯一唯讀出口（FastMCP Streamable HTTP Stateless）。

安全邊界：
- 以 `readonly=True` 啟動 `SkillExportGateway`，相容唯讀卷 `/exports/skills/published:ro` 絕不執行 `mkdir()`。
- 僅暴露 `/exports/skills/published` 下已通過人工審核與靜態掃描的 Skill（含 `tool.py` 子行程隔離執行）。
- 絕不讀取 `/exports/skills/staging` 或 `/workspace/projects`。
"""

from __future__ import annotations

import inspect
import os
from pathlib import Path
from typing import Any

from nyx.sandbox.skill_gateway import SkillExportGateway


def create_readonly_skills_mcp(skills_root: Path | None = None) -> Any:
    """建立僅唯讀暴露 published Skills 的 FastMCP 伺服器實例（stateless_http=True 防記憶體累積）。"""
    try:
        from fastmcp import FastMCP
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("請先安裝 fastmcp 套件以啟動 MCP Skill 唯讀出口") from exc

    root = skills_root or Path(os.environ.get("NYX_SKILLS_EXPORT_ROOT", "/exports/skills"))
    gateway = SkillExportGateway(root, readonly=True)
    init_params = inspect.signature(FastMCP.__init__).parameters
    mcp_kwargs: dict[str, Any] = {}
    if "stateless_http" in init_params:
        mcp_kwargs["stateless_http"] = True
    mcp = FastMCP("nyx-published-skills", **mcp_kwargs)

    @mcp.tool()
    def list_published_skills() -> list[dict[str, Any]]:
        """唯讀列出所有已核准發布的 Tool／Skill 清單（含 manifest.json 描述與參數綱要）。"""
        items: list[dict[str, Any]] = []
        for s in gateway.list_skills(stage="published"):
            entry = s.to_dict()
            manifest = gateway.read_published_manifest(s.skill_id)
            if manifest:
                entry["name"] = str(manifest.get("name") or s.skill_id)
                entry["description"] = str(manifest.get("description") or "")
                entry["input_schema"] = manifest.get("input_schema")
            items.append(entry)
        return items

    @mcp.tool()
    def read_published_skill(skill_id: str) -> str:
        """唯讀讀取指定已發布 Skill 的 SKILL.md 內容。"""
        return gateway.read_published_skill(skill_id)

    @mcp.tool()
    def invoke_published_skill(skill_id: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """在唯讀 Runner 容器內隔離執行指定已發布 Skill 的 tool.py（程式碼絕不離開沙盒）。"""
        return gateway.invoke_published_tool(skill_id, arguments or {})

    return mcp


if __name__ == "__main__":  # pragma: no cover
    server = create_readonly_skills_mcp()
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8765"))
    # 跨容器使用 streamable-http（FastMCP 4.x 透過 **transport_kwargs 接受 stateless_http=True）
    server.run(transport="streamable-http", host=host, port=port, stateless_http=True)
