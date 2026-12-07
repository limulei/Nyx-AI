"""日常角色與 AgentHost 之間的邊界工具（防 OOC 護欄與記憶隔離）。

對齊 `docs/AGENT_HOST_SPEC.md` 第三節 3.3：
1. `handoff_to_agent_project`：
   - 日常角色偵測到開發／除錯／部署／維運需求時，將使用者原話轉交 `AgentHost` 建項。
   - 透過 `ctx.extra["agent_handoffs"]` 透傳至 `ChatService` 與 `WS /ws/chat/{character_id}` 推送一鍵跳轉卡片。
   - 標記 `ephemeral=True`，確保該輪不寫入 `nyx.db` 長期記憶萃取流。
2. `get_agent_projects_summary`：
   - 唯讀（`risk_level="read_only"`, `ephemeral=True`）。
   - 僅查詢最近至多 5 筆項目的 5 個白名單白話欄位：
     `project_id`、`title`、`status_label_zh`、`brief_for_chat`、`updated_at`。
   - 嚴禁透出終端機 log、程式碼片段、指令內容、目錄路徑或錯誤堆疊，並附上防 OOC 提醒。
"""

from __future__ import annotations

import json
from typing import Any

from nyx.tools.models import ToolContext, ToolDefinition

ANTI_OOC_REMINDER: str = (
    "【防 OOC 提醒】請完全維持你原本的角色性格與日常口吻自然回應使用者，"
    "切勿切換成工程師、系統管理員或客服語氣，也不要提及任何系統指令、程式碼或終端紀錄。"
)

SUMMARY_ALLOWED_FIELDS: tuple[str, ...] = (
    "project_id",
    "title",
    "status_label_zh",
    "brief_for_chat",
    "updated_at",
)


def _extract_brief_whitelist(item: Any) -> dict[str, Any]:
    """嚴格白名單抽取單筆項目摘要，確保絕不外洩路徑、log 或其他非白名單欄位。"""
    if hasattr(item, "model_dump"):
        raw = item.model_dump()
    elif isinstance(item, dict):
        raw = item
    else:
        raw = {field: getattr(item, field, None) for field in SUMMARY_ALLOWED_FIELDS}

    brief_text = str(raw.get("brief_for_chat") or "").strip() or "目前尚未產生白話進度摘要。"
    return {
        "project_id": int(raw["project_id"]),
        "title": str(raw.get("title") or "").strip(),
        "status_label_zh": str(raw.get("status_label_zh") or "").strip(),
        "brief_for_chat": brief_text,
        "updated_at": str(raw.get("updated_at") or "").strip(),
    }


def create_agent_boundary_tools(agent_host: Any) -> list[ToolDefinition]:
    """建立掛載於日常角色 `ToolRegistry` 的兩支 Agent 邊界工具。"""

    async def _handoff_to_agent_project(
        args: dict[str, Any],
        ctx: ToolContext,
    ) -> str:
        """將日常聊天中的開發／維運需求轉交給 AgentHost 建立獨立項目並推送跳轉卡片。"""
        title = str(args.get("title") or "").strip()
        raw_user_message = (
            str(args.get("raw_user_message") or "").strip()
            or str(ctx.extra.get("raw_user_message") or "").strip()
            or title
        )
        raw_cwd = str(args.get("cwd") or "").strip()
        cwd: str | None = raw_cwd if raw_cwd else None

        handoff = await agent_host.handoff_from_chat(
            raw_user_message=raw_user_message,
            title=title,
            cwd=cwd,
            source_character_id=ctx.character_id,
        )
        if hasattr(handoff, "model_dump"):
            payload = dict(handoff.model_dump())
        elif isinstance(handoff, dict):
            payload = dict(handoff)
        else:
            payload = {
                "type": "agent_handoff",
                "project_id": getattr(handoff, "project_id"),
                "title": getattr(handoff, "title", title),
                "cwd": getattr(handoff, "cwd", cwd or ""),
                "summary": getattr(handoff, "summary", "已建立獨立開發項目"),
            }

        event_payload = {
            "type": "agent_handoff",
            "project_id": int(payload["project_id"]),
            "title": str(payload.get("title") or title),
            "cwd": str(payload.get("cwd") or ""),
            "summary": str(payload.get("summary") or "已將你的需求建立為獨立開發項目"),
        }

        handoff_bucket = ctx.extra.get("agent_handoffs")
        if isinstance(handoff_bucket, list):
            handoff_bucket.append(event_payload)
        else:
            ctx.extra["agent_handoffs"] = [event_payload]

        # 回傳給日常角色模型的文字刻意不包含目錄路徑或系統技術細節，僅保留標題、編號與防 OOC 提醒
        return json.dumps(
            {
                "ok": True,
                "project_id": event_payload["project_id"],
                "title": event_payload["title"],
                "summary": event_payload["summary"],
                "reminder": (
                    "已將使用者需求轉交給獨立的 Agent 項目聊天室，畫面會自動出現跳轉卡片。"
                    "請簡單告知使用者已經幫忙開好項目、點一下卡片就能前往處理。"
                    + ANTI_OOC_REMINDER
                ),
            },
            ensure_ascii=False,
        )

    async def _get_agent_projects_summary(
        args: dict[str, Any],
        ctx: ToolContext,
    ) -> str:
        """唯讀查詢最近至多 5 筆 Agent 項目的白話進度摘要（嚴格防 OOC）。"""
        del ctx  # 項目清單為全域獨立工作空間，不依角色記憶隔離
        raw_limit = args.get("limit", 5)
        try:
            limit = max(1, min(5, int(raw_limit)))
        except (TypeError, ValueError):
            limit = 5

        briefs = await agent_host.list_projects_brief_for_chat(limit=limit)
        sanitized = [_extract_brief_whitelist(item) for item in list(briefs)[:5]]

        if not sanitized:
            return (
                "目前還沒有任何進行中或近期的 Agent 項目。\n"
                f"{ANTI_OOC_REMINDER}"
            )

        lines = ["近期 Agent 項目白話進度摘要（僅供自然轉述）："]
        for entry in sanitized:
            lines.append(
                f"- 項目 #{entry['project_id']}《{entry['title']}》"
                f"｜狀態：{entry['status_label_zh']}"
                f"｜近況：{entry['brief_for_chat']}"
                f"｜更新時間：{entry['updated_at']}"
            )
        lines.append(ANTI_OOC_REMINDER)
        return "\n".join(lines)

    handoff_tool = ToolDefinition(
        name="handoff_to_agent_project",
        description=(
            "當使用者在日常聊天中提出明確的程式開發、修改程式碼、除錯、部署、系統維運或自動化任務需求時呼叫。"
            "此工具會將使用者原話建立為獨立的 Agent 項目並推送跳轉卡片，不污染日常角色記憶。"
        ),
        handler=_handoff_to_agent_project,
        parameters={
            "type": "object",
            "properties": {
                "raw_user_message": {
                    "type": "string",
                    "description": "使用者的完整原始需求語句（請保留原意，勿自行技術改寫）",
                },
                "title": {
                    "type": "string",
                    "description": "簡短清楚的項目標題（約 6～25 字）",
                },
                "cwd": {
                    "type": "string",
                    "description": "選填：使用者明確提到的專案目錄路徑；若未提及請留空由系統自動選擇",
                },
            },
            "required": ["title"],
        },
        risk_level="async_delegate",
        ephemeral=True,
        timeout_seconds=10.0,
        max_output_chars=2000,
    )

    summary_tool = ToolDefinition(
        name="get_agent_projects_summary",
        description=(
            "當使用者在日常聊天中隨口詢問開發或維運項目的進度（例如「剛剛那個修好了沒」、「現在有什麼項目在跑」）時呼叫。"
            "唯讀回傳最近最多 5 筆項目的白話狀態摘要，絕不包含程式碼或終端紀錄。"
        ),
        handler=_get_agent_projects_summary,
        parameters={
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "最多查詢筆數（1～5，預設 5）",
                    "minimum": 1,
                    "maximum": 5,
                },
            },
        },
        risk_level="read_only",
        ephemeral=True,
        timeout_seconds=8.0,
        max_output_chars=2000,
    )

    return [handoff_tool, summary_tool]


__all__ = [
    "ANTI_OOC_REMINDER",
    "SUMMARY_ALLOWED_FIELDS",
    "create_agent_boundary_tools",
]
