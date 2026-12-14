"""主 Agent 動態掛載已發布沙盒 Skill 之安全橋接工具。

職責與安全邊界：
- 嚴格只讀 `/exports/skills/published`（絕不讀取或執行 `staging` 區未審核程式碼）。
- 透過 `SkillExportGateway(..., readonly=True).invoke_published_tool()` 以獨立 `python3 -I` 子行程隔離執行。
- 提供 `refresh_sandbox_skill_tools(registry, gateway)`，於啟動時及每次 `approve / delete` Skill 後
  即時刷新 `run_published_skill` 工具描述中的可用 Skill 目錄，免重啟即可讓主 Agent 立即感知並調用新 Skill。
"""

from __future__ import annotations

import json
from typing import Any

from nyx.sandbox.skill_gateway import SkillExportGateway
from nyx.tools.models import ToolContext, ToolDefinition, ToolHandlerResult

RUN_PUBLISHED_SKILL_TOOL_NAME = "run_published_skill"
LIST_PUBLISHED_SKILLS_TOOL_NAME = "list_published_skills"


def _summarize_published_skills(gateway: SkillExportGateway) -> list[dict[str, Any]]:
    """讀取 published 區所有已核准 Skill 的中繼資料與摘要。"""
    items: list[dict[str, Any]] = []
    for art in gateway.list_skills(stage="published"):
        skill_dir = gateway.published_dir / art.skill_id
        name = art.skill_id
        description = ""
        manifest_path = skill_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(manifest, dict):
                    name = str(manifest.get("name") or art.skill_id).strip() or art.skill_id
                    description = str(manifest.get("description") or "").strip()
            except (OSError, json.JSONDecodeError):
                pass
        if not description:
            try:
                md = gateway.read_published_skill(art.skill_id)
                first_lines = [ln.strip("# ").strip() for ln in md.splitlines() if ln.strip()]
                description = " ".join(first_lines[:2])[:160]
            except OSError:
                description = "已核准發布的沙盒 Skill"
        items.append(
            {
                "skill_id": art.skill_id,
                "name": name,
                "description": description,
                "has_tool_py": art.has_tool_py,
            }
        )
    return items


def _build_run_skill_description(gateway: SkillExportGateway) -> str:
    """組合包含目前所有已發布 Skill 清單的動態工具說明，讓主 Agent 第一輪即可精準命中。"""
    base = (
        "隔離執行已通過人工審核並發布至 published 區的沙盒自建 Skill 工具（唯讀子行程執行）。"
        "當使用者的需求符合下方任一已發布 Skill 用途時，請優先呼叫本工具而非僅依賴一般搜尋。"
    )
    items = [it for it in _summarize_published_skills(gateway) if it.get("has_tool_py")]
    if not items:
        return base + "（目前尚無已發布的可執行 Skill，若不確定可先呼叫 list_published_skills 查詢。）"
    catalog = "；".join(f"{it['skill_id']}（{it['description']}）" for it in items[:20])
    return f"{base} 目前已發布可用 Skill：{catalog}。"


def create_sandbox_skill_tools(skill_gateway: SkillExportGateway) -> list[ToolDefinition]:
    """建立掛載於主 Agent `ToolRegistry` 的已發布沙盒 Skill 橋接工具組。"""
    ro_gateway = (
        skill_gateway
        if skill_gateway.readonly
        else SkillExportGateway(skill_gateway.published_dir.parent, readonly=True)
    )

    def _list_skills_handler(_args: dict[str, Any], _ctx: ToolContext) -> ToolHandlerResult:
        items = _summarize_published_skills(ro_gateway)
        return ToolHandlerResult(
            ok=True,
            data={
                "count": len(items),
                "published_skills": items,
            },
            ephemeral=True,
        )

    def _run_skill_handler(args: dict[str, Any], _ctx: ToolContext) -> ToolHandlerResult:
        skill_id = str(args.get("skill_id") or "").strip()
        if not skill_id:
            return ToolHandlerResult(
                ok=False,
                error="缺少必要參數 skill_id，請先確認欲執行的已發布 Skill 代號。",
                ephemeral=True,
            )
        raw_arguments = args.get("arguments")
        if raw_arguments is None:
            tool_args: dict[str, Any] = {}
        elif isinstance(raw_arguments, dict):
            tool_args = dict(raw_arguments)
        elif isinstance(raw_arguments, str) and raw_arguments.strip():
            try:
                parsed = json.loads(raw_arguments)
                tool_args = parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return ToolHandlerResult(
                    ok=False,
                    error="arguments 若為字串必須為合法 JSON 物件。",
                    ephemeral=True,
                )
        else:
            tool_args = {}

        try:
            outcome = ro_gateway.invoke_published_tool(
                skill_id,
                tool_args,
                timeout_sec=20.0,
            )
        except (ValueError, FileNotFoundError) as exc:
            return ToolHandlerResult(
                ok=False,
                error=str(exc),
                ephemeral=True,
            )

        ok = bool(outcome.get("ok", False))
        inner = outcome.get("result")
        if ok and isinstance(inner, dict) and inner.get("ok") is False:
            return ToolHandlerResult(
                ok=False,
                error=str(inner.get("error") or "Skill 工具回報執行失敗"),
                data={"skill_id": skill_id, "result": inner},
                ephemeral=True,
            )
        if not ok:
            return ToolHandlerResult(
                ok=False,
                error=str(outcome.get("error") or outcome.get("stderr") or "Skill 工具執行失敗"),
                data={"skill_id": skill_id, **outcome},
                ephemeral=True,
            )
        return ToolHandlerResult(
            ok=True,
            data={"skill_id": skill_id, "result": inner},
            ephemeral=True,
        )

    list_tool = ToolDefinition(
        name=LIST_PUBLISHED_SKILLS_TOOL_NAME,
        description="列出目前所有已通過審核並發布至 published 區的沙盒自建 Skill 清單與說明。",
        parameters={
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        handler=_list_skills_handler,
        risk_level="read_only",
        timeout_seconds=10.0,
        max_output_chars=4000,
        ephemeral=True,
    )

    run_tool = ToolDefinition(
        name=RUN_PUBLISHED_SKILL_TOOL_NAME,
        description=_build_run_skill_description(ro_gateway),
        parameters={
            "type": "object",
            "properties": {
                "skill_id": {
                    "type": "string",
                    "description": "欲執行之已發布 Skill 代號（例如 baha-wuwa-top10）。",
                },
                "arguments": {
                    "type": "object",
                    "description": "選填，傳給該 Skill tool.py stdin 的 JSON 參數物件（例如 {\"limit\": 10}）。",
                },
            },
            "required": ["skill_id"],
            "additionalProperties": False,
        },
        handler=_run_skill_handler,
        risk_level="read_only",
        timeout_seconds=25.0,
        max_output_chars=6000,
        ephemeral=True,
    )

    return [list_tool, run_tool]


def refresh_sandbox_skill_tools(registry: Any, skill_gateway: SkillExportGateway) -> None:
    """於 Skill 核准發布或下架後，熱刷新 `ToolRegistry` 中的 `run_published_skill` 說明清單。"""
    if registry is None:
        return
    for name in (LIST_PUBLISHED_SKILLS_TOOL_NAME, RUN_PUBLISHED_SKILL_TOOL_NAME):
        registry.unregister(name)
    for tool in create_sandbox_skill_tools(skill_gateway):
        registry.register(tool)
