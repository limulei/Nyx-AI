"""記憶庫資料模型定義。

統一描述對話訊息、多模態附件參照、核心記憶、日記與設定書（Lorebook）結構。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

AttachmentKind = Literal["image", "audio", "document"]
MessageRole = Literal["user", "assistant", "system"]
CoreMemoryStatus = Literal["active", "archived", "superseded", "retired"]


class AttachmentRef(BaseModel):
    """儲存在 SQLite `attachments_json` 中的輕量媒體附件參照。

    實際二進位檔案或文件存放在本機磁碟，資料庫僅保留相對路徑與中繼資訊，
    嚴禁將 Base64 或大段文件原文寫入 SQLite。
    """

    kind: AttachmentKind = Field(..., description="附件類型：image、audio 或 document")
    relative_path: str = Field(..., description="相對於 media_dir 的 POSIX 路徑")
    mime_type: str = Field(..., description="MIME 類型（如 image/png、audio/mpeg）")
    original_filename: str = Field(default="", description="使用者原始檔名")
    size_bytes: int = Field(default=0, ge=0, description="檔案大小（位元組）")


class MessageRecord(BaseModel):
    """單筆對話紀錄（嚴格隸屬於特定 character_id）。"""

    id: int = Field(..., description="資料庫自動遞增主鍵")
    character_id: str = Field(..., description="所屬角色 ID")
    role: MessageRole = Field(..., description="訊息角色（user / assistant / system）")
    content: str = Field(..., description="文字內容")
    attachments: list[AttachmentRef] = Field(
        default_factory=list,
        description="附帶的多模態圖片或音訊參照清單",
    )
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC 字串）")


class CoreMemoryItem(BaseModel):
    """角色核心記憶條目（支援關鍵詞檢索、權重衰減與 Retire/Supersede 軟失效生命週期）。"""

    id: int = Field(..., description="資料庫自動遞增主鍵")
    character_id: str = Field(..., description="所屬角色 ID")
    category: str = Field(default="general", description="記憶分類（如 user_profile、preference）")
    content: str = Field(..., description="記憶內容描述")
    keywords: str = Field(default="", description="以空白分隔的 2~4 個關鍵詞（供 SQLite/FTS5 檢索）")
    status: CoreMemoryStatus = Field(
        default="active",
        description="生命週期狀態：active（常駐）/ archived（自然歸檔）/ superseded（已取代）/ retired（軟失效）",
    )
    weight: float = Field(default=1.0, ge=0.0, le=5.0, description="記憶提取權重（0.0~5.0）")
    last_mentioned_at: str | None = Field(
        default=None,
        description="最後一次被提及或召回時間（ISO-8601 UTC）",
    )
    superseded_by: int | None = Field(
        default=None,
        description="若狀態為 superseded，指向取代它的新 core_memory.id",
    )
    valid_until: str | None = Field(
        default=None,
        description="標記進入 superseded 或 retired 的時間點（ISO-8601 UTC）",
    )
    salience: float = Field(default=1.0, description="重要性分數（相容既有欄位）")
    hits: int = Field(default=0, ge=0, description="被成功召回或命中的次數")
    last_recalled_at: str | None = Field(default=None, description="上次被提起時間（ISO-8601 UTC）")
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")
    updated_at: str = Field(..., description="最後更新時間（ISO-8601 UTC）")


class SelfNoteItem(BaseModel):
    """L4 自我認知層條目（角色對自身心態與相處默契的精簡體悟，嚴格按角色隔離）。"""

    id: int = Field(..., description="資料庫自動遞增主鍵")
    character_id: str = Field(..., description="所屬角色 ID")
    content: str = Field(..., description="第一人稱相處體悟（約 40 字內）")
    created_at: str = Field(..., description="初次形成時間（ISO-8601 UTC）")
    last_reinforced_at: str = Field(..., description="最後一次強化時間（ISO-8601 UTC）")


class DiaryItem(BaseModel):
    """角色每日心情日記條目（同角色同日期唯一，含關鍵詞與預留遺忘曲線欄位）。"""

    id: int = Field(..., description="資料庫自動遞增主鍵")
    character_id: str = Field(..., description="所屬角色 ID")
    diary_date: str = Field(..., description="日記日期（YYYY-MM-DD）")
    summary: str = Field(default="", description="相容舊欄位：該日互動摘要")
    content: str = Field(default="", description="DreamCycle 生成之第一人稱心情日記內文（80~100 字）")
    keywords: str = Field(default="", description="以空白分隔的 3~5 個關鍵詞")
    mood: str = Field(default="", description="角色當日主觀情緒標籤或簡述")
    salience: float = Field(default=1.0, description="重要性分數")
    hits: int = Field(default=0, ge=0, description="被回顧命中的次數")
    last_recalled_at: str | None = Field(default=None, description="上次被提起時間（ISO-8601 UTC）")
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")

    @property
    def display_content(self) -> str:
        """回傳主要日記內文（優先讀取 DreamCycle 的 content，否則退回舊欄位 summary）。"""
        return (self.content or self.summary).strip()


class LorebookItem(BaseModel):
    """角色專屬世界觀 / 背景設定書條目（依關鍵字觸發補充上下文）。"""

    id: int = Field(..., description="資料庫自動遞增主鍵")
    character_id: str = Field(..., description="所屬角色 ID")
    keywords: list[str] = Field(default_factory=list, description="觸發此設定條目的關鍵字列表")
    title: str = Field(..., description="設定條目標題")
    content: str = Field(..., description="設定條目內容")
    priority: int = Field(default=0, description="排序優先度（數值越大越優先）")
    enabled: bool = Field(default=True, description="是否啟用此條目")
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")
    updated_at: str = Field(..., description="最後更新時間（ISO-8601 UTC）")


class ChatSessionRecord(BaseModel):
    """單一聊天視窗（Session）紀錄，負責維護短期滾動摘要與摘要游標。"""

    id: int = Field(..., description="Session 自動遞增主鍵")
    character_id: str = Field(..., description="所屬角色 ID（嚴格隔離）")
    summary: str = Field(default="", description="當前視窗的滾動對話摘要（150 字以內）")
    summarized_up_to_id: int = Field(
        default=0,
        ge=0,
        description="已納入摘要的最新 chat_messages.id 游標（兼作樂觀鎖版本號）",
    )
    last_active_at: str = Field(..., description="最後互動時間（ISO-8601 UTC）")
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")


class ChatSessionOverview(BaseModel):
    """非空白聊天視窗概覽（供左側「過往回憶」收納清單顯示，自動過濾空 Session）。"""

    id: int = Field(..., description="Session 主鍵 ID")
    character_id: str = Field(..., description="所屬角色 ID（嚴格隔離）")
    title: str = Field(..., description="精簡顯示標題（優先取摘要，否則取首句對話截斷）")
    summary: str = Field(default="", description="短期滾動摘要（若尚未摘要則為空字串）")
    message_count: int = Field(..., ge=1, description="該視窗內正常（非 ephemeral）訊息總則數")
    last_active_at: str = Field(..., description="最後互動時間（ISO-8601 UTC）")
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")


class ChatSessionMessage(BaseModel):
    """單一聊天視窗中的純粹逐字對話訊息（不夾帶未來萃取狀態旗標）。"""

    id: int = Field(..., description="訊息自動遞增主鍵")
    session_id: int = Field(..., description="所屬 chat_sessions.id")
    character_id: str = Field(..., description="所屬角色 ID（嚴格隔離）")
    role: MessageRole = Field(..., description="訊息角色（user / assistant / system）")
    content: str = Field(..., description="純文字對話內容")
    attachments: list[AttachmentRef] = Field(
        default_factory=list,
        description="本輪附帶的輕量本機檔案路徑與類型參照（無附件時資料庫存為 NULL）",
    )
    is_ephemeral: bool = Field(
        default=False,
        description="是否為高頻瞬時工具查詢輪（僅短期上下文活 4 輪，永久排除於摘要、核心記憶、日記與 FTS5）",
    )
    created_at: str = Field(..., description="建立時間（ISO-8601 UTC）")
