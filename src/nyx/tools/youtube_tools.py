"""日常角色專屬 YouTube 影片下載排程與影片摘要檢索工具。

設計原則：
1. **歸屬 `src/nyx/tools/` 輕量白名單工具系統**：不進 `AgentHost`，供日常角色直接協助使用者。
2. **記憶保留與原始 JSON 嚴格隔離**：
   - 兩支工具皆設為 `ephemeral=False`，日常討論影片的對話會自然留存於角色記憶流；
   - 工具呼叫與原始 JSON 僅存活於當輪記憶體，絕不寫入 `chat_messages`（由 `ChatService` Tool Loop 保證）；
   - 絕不把完整 SRT 塞進主對話，只透過 `ExternalKnowledgeStore` 檢索 300～500 字精煉大意。
3. **非同步秒回不阻塞主介面**：
   - `queue_youtube_video` 權限為 `async_delegate`，驗證 URL 與獨立配額後立即排入背景 `asyncio.Task` 秒回，
     處理進度與完成通知由 `WS /ws/chat/{character_id}` 透過 `job_update` 事件主動推送給前端。
"""

from __future__ import annotations

import json
from typing import Any

from nyx.core.youtube_pipeline import YouTubePipelineError, YouTubePipelineService
from nyx.memory.external_store import ExternalKnowledgeStore, KnowledgeNoteItem
from nyx.tools.models import ToolContext, ToolDefinition


def _format_youtube_notes(notes: list[KnowledgeNoteItem], *, header: str) -> str:
    lines: list[str] = [header]
    for item in notes:
        kw_part = f"｜關鍵詞：{item.keywords}" if item.keywords else ""
        url_part = f"｜網址：{item.source_url}" if item.source_url else ""
        lines.append(
            f"- {item.topic}（記錄時間：{item.updated_at[:16]}）{kw_part}{url_part}\n"
            f"  大意：{item.summary}"
        )
    lines.append("【提示】以上為已處理 YouTube 影片的精煉大意，請以原本角色性格自然與使用者討論。")
    return "\n".join(lines)


def create_youtube_tools(
    *,
    pipeline: YouTubePipelineService,
    external_store: ExternalKnowledgeStore,
) -> list[ToolDefinition]:
    """建立掛載於日常角色 `ToolRegistry` 的兩支 YouTube 工具。"""

    async def _queue_youtube_video(
        args: dict[str, Any],
        ctx: ToolContext,
    ) -> str:
        """驗證 YouTube 連結並以強引用背景任務秒回排程，不阻塞日常聊天。"""
        url = str(args.get("url") or "").strip()
        raw_download = args.get("download_video", True)
        if isinstance(raw_download, str):
            download_video = raw_download.strip().lower() not in ("false", "0", "no", "off")
        else:
            download_video = bool(raw_download)

        try:
            queued = await pipeline.enqueue_video(
                url,
                character_id=ctx.character_id,
                download_video=download_video,
            )
        except (ValueError, YouTubePipelineError) as exc:
            return json.dumps(
                {
                    "ok": False,
                    "error": str(exc),
                },
                ensure_ascii=False,
            )

        return json.dumps(
            {
                "ok": True,
                "job_id": queued.job_id,
                "status": queued.status,
                "url": queued.url,
                "download_video": queued.download_video,
                "remaining_daily_quota": pipeline.quota_guard.remaining_today,
                "daily_quota_limit": pipeline.quota_guard.daily_limit,
                "message": (
                    "已將這支 YouTube 影片排入背景下載、翻譯繁中軟字幕與大意整理佇列。"
                    "處理期間我們可以繼續正常聊天，完成後畫面會自動通知你，大意也會存入筆記庫方便隨時討論。"
                ),
            },
            ensure_ascii=False,
        )

    async def _query_youtube_notes(
        args: dict[str, Any],
        ctx: ToolContext,
    ) -> str:
        """透過 `ExternalKnowledgeStore` FTS5 檢索已處理的 YouTube 影片大意與重點。"""
        del ctx  # 外部影片筆記庫為全域共享，與角色私人記憶隔離
        query = str(args.get("query") or "").strip()
        raw_limit = args.get("limit", 3)
        try:
            limit = max(1, min(6, int(raw_limit)))
        except (TypeError, ValueError):
            limit = 3

        matched_notes: list[KnowledgeNoteItem] = []
        seen_ids: set[int] = set()

        if query:
            hits = await external_store.search_external(
                query,
                include_trends=False,
                include_knowledge=True,
                limit=max(6, limit * 3),
                min_score=1.2,
            )
            for hit in hits:
                if hit.category != "youtube" or hit.row_id in seen_ids:
                    continue
                note = await external_store.get_knowledge_note(hit.row_id)
                if note is not None:
                    seen_ids.add(note.id)
                    matched_notes.append(note)
                if len(matched_notes) >= limit:
                    break

        if matched_notes:
            return _format_youtube_notes(
                matched_notes,
                header=f"找到 {len(matched_notes)} 筆與「{query}」相關的 YouTube 影片大意：",
            )

        # 若無精確關鍵字命中（或使用者泛問「剛剛那支片／最近下載的影片」），回退列出近期 YouTube 筆記
        recent_notes = await external_store.list_knowledge_notes_by_source(
            "youtube",
            limit=limit,
        )
        if not recent_notes:
            return "目前筆記庫裡還沒有已處理完成的 YouTube 影片摘要。你可以先貼 YouTube 連結讓我幫你下載並整理大意。"

        fallback_header = (
            f"沒有完全命中「{query}」的影片筆記，以下列出最近 {len(recent_notes)} 筆已處理的 YouTube 影片大意："
            if query
            else f"最近 {len(recent_notes)} 筆已處理的 YouTube 影片大意："
        )
        return _format_youtube_notes(recent_notes, header=fallback_header)

    queue_tool = ToolDefinition(
        name="queue_youtube_video",
        description=(
            "當使用者貼出 YouTube 影片連結並希望協助下載影片、翻譯繁體中文字幕或整理影片大意時呼叫。"
            "此工具會立即排入背景非同步處理並秒回，絕不阻塞聊天；完成後會透過畫面通知使用者並自動把影片大意存入筆記庫。"
        ),
        handler=_queue_youtube_video,
        parameters={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "完整的 YouTube 影片連結（支援 youtube.com/watch?v=...、youtu.be/...、shorts/...）",
                },
                "download_video": {
                    "type": "boolean",
                    "description": "是否同時下載影片並零轉碼內封繁中軟字幕至 MKV（預設 true；若使用者只要翻譯整理大意可設為 false）",
                },
            },
            "required": ["url"],
        },
        risk_level="async_delegate",
        ephemeral=False,
        timeout_seconds=8.0,
        max_output_chars=1500,
        required_binaries=("yt-dlp", "ffmpeg"),
    )

    query_tool = ToolDefinition(
        name="query_youtube_notes",
        description=(
            "當使用者想討論、回顧或詢問先前下載／翻譯過的 YouTube 影片內容、主題、觀點或專有名詞時呼叫。"
            "透過 FTS5 檢索外部筆記庫中已整理的精煉影片大意（不含完整字幕）。"
        ),
        handler=_query_youtube_notes,
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "想查詢的影片標題關鍵詞、主題或專有名詞（若想看最近剛處理的影片可傳空字串）",
                },
                "limit": {
                    "type": "integer",
                    "description": "最多回傳筆數（1～6，預設 3）",
                    "minimum": 1,
                    "maximum": 6,
                },
            },
            "required": ["query"],
        },
        risk_level="read_only",
        ephemeral=False,
        timeout_seconds=8.0,
        max_output_chars=3000,
    )

    return [queue_tool, query_tool]


__all__ = [
    "create_youtube_tools",
]
