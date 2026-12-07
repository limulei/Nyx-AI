"""通用多模態 LLM 內部資料結構。

定義不綁定單一廠商的 `ContentPart`（支援文字、圖片、音訊）、`ChatMessage`、
工具呼叫原語（`ToolSpec` / `ToolCall` / `ToolResult`）、結構化串流事件 `StreamEvent`
與生成參數，供 `GeminiProvider`、`OpenAICompatibleProvider` 及上層對話服務共用。
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from nyx.llm.usage import UsageInfo
from nyx.memory.media_store import detect_media_kind_and_mime

ContentKind = Literal["text", "image", "audio"]
ChatRole = Literal["system", "user", "assistant", "tool"]
StreamEventKind = Literal["text_delta", "tool_call", "usage"]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """提供給 LLM 的標準工具宣告（跨 Gemini / OpenAI 通用 JSON Schema）。"""

    name: str
    description: str
    parameters: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("ToolSpec 的 name 不可為空白")
        if not self.description.strip():
            raise ValueError("ToolSpec 的 description 不可為空白")


@dataclass(frozen=True, slots=True)
class ToolCall:
    """LLM 要求呼叫單一工具的結構化請求。

    `raw_metadata` 用於透傳供應商特有的原生中繼資料（例如 Gemini 3+ 思考模式下的
    `thought_signature` 或原生 SDK `Part`），於多輪 Tool Calling 回傳給模型時原樣帶回，
    避免 Gemini API 因缺少 `thought_signature` 而回傳 400 錯誤。
    """

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolResult:
    """單一工具執行完畢後的標準化回傳結果。"""

    call_id: str
    name: str
    output: str
    is_error: bool = False
    truncated: bool = False
    duration_ms: float = 0.0
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class StreamEvent:
    """LLM 串流產出的單一結構化事件（文字片段、工具呼叫或內部用量統計）。"""

    kind: StreamEventKind
    text: str = ""
    tool_call: ToolCall | None = None
    usage: UsageInfo | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def text_delta(
        cls,
        text: str,
        *,
        raw_metadata: dict[str, Any] | None = None,
    ) -> StreamEvent:
        """建立文字片段串流事件。"""
        return cls(
            kind="text_delta",
            text=text,
            raw_metadata=dict(raw_metadata) if raw_metadata else {},
        )

    @classmethod
    def from_tool_call(
        cls,
        tool_call: ToolCall,
        *,
        raw_metadata: dict[str, Any] | None = None,
    ) -> StreamEvent:
        """建立工具呼叫串流事件。"""
        merged_meta = (
            dict(raw_metadata)
            if raw_metadata is not None
            else dict(tool_call.raw_metadata)
        )
        return cls(
            kind="tool_call",
            tool_call=tool_call,
            raw_metadata=merged_meta,
        )

    @classmethod
    def from_usage(cls, usage: UsageInfo) -> StreamEvent:
        """建立內部 Token 用量串流事件（僅供後端計量消費，不推送至前端對話氣泡）。"""
        return cls(kind="usage", usage=usage)


@dataclass(frozen=True, slots=True)
class ContentPart:
    """多模態訊息中的單一內容片段（文字、圖片或音訊）。"""

    kind: ContentKind
    text: str | None = None
    mime_type: str | None = None
    data: bytes | None = None
    file_path: Path | None = None

    def __post_init__(self) -> None:
        if self.kind == "text":
            if self.text is None:
                raise ValueError("text 類型的 ContentPart 必須提供 text 欄位")
        else:
            if not self.mime_type:
                raise ValueError(f"{self.kind} 類型的 ContentPart 必須提供 mime_type")
            if self.data is None and self.file_path is None:
                raise ValueError(
                    f"{self.kind} 類型的 ContentPart 必須提供 data（bytes）或 file_path"
                )

    @classmethod
    def from_text(cls, text: str) -> ContentPart:
        """建立純文字內容片段。"""
        return cls(kind="text", text=text)

    @classmethod
    def from_bytes(
        cls,
        kind: Literal["image", "audio"],
        data: bytes,
        mime_type: str,
    ) -> ContentPart:
        """從記憶體位元組建立圖片或音訊內容片段。"""
        return cls(kind=kind, data=data, mime_type=mime_type.strip().lower())

    @classmethod
    def from_file(
        cls,
        path: Path,
        mime_type: str | None = None,
    ) -> ContentPart:
        """從本機圖片或音訊檔案路徑建立多模態內容片段（採延遲讀取以節省記憶體）。"""
        if not path.is_file():
            raise FileNotFoundError(f"找不到多模態檔案：{path}")
        kind, resolved_mime = detect_media_kind_and_mime(path=path, mime_type=mime_type)
        return cls(kind=kind, mime_type=resolved_mime, file_path=path.resolve())

    def read_bytes(self) -> bytes:
        """讀取多模態附件的原始位元組內容。"""
        if self.kind == "text":
            raise ValueError("text 類型的 ContentPart 不支援 read_bytes()")
        if self.data is not None:
            return self.data
        if self.file_path is not None:
            return self.file_path.read_bytes()
        raise ValueError("此 ContentPart 未包含資料或檔案路徑")

    def to_base64(self) -> str:
        """將多模態位元組編碼為 ASCII Base64 字串。"""
        return base64.b64encode(self.read_bytes()).decode("ascii")

    def to_data_url(self) -> str:
        """組裝標準 `data:<mime>;base64,...` 字串（供 OpenAI 相容圖片輸入使用）。"""
        if not self.mime_type:
            raise ValueError("缺少 mime_type，無法產生 Data URL")
        return f"data:{self.mime_type};base64,{self.to_base64()}"


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """內部統一對話訊息結構，支援文字、多模態附件、工具呼叫與工具結果。"""

    role: ChatRole
    parts: list[ContentPart] = field(default_factory=list)
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    tool_name: str | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def text(
        cls,
        role: ChatRole,
        content: str,
        *,
        raw_metadata: dict[str, Any] | None = None,
    ) -> ChatMessage:
        """快速建立純文字訊息。"""
        return cls(
            role=role,
            parts=[ContentPart.from_text(content)],
            raw_metadata=dict(raw_metadata) if raw_metadata else {},
        )

    @classmethod
    def assistant_tool_calls(
        cls,
        tool_calls: Sequence[ToolCall],
        *,
        text: str = "",
        raw_metadata: dict[str, Any] | None = None,
    ) -> ChatMessage:
        """建立包含工具呼叫請求的 assistant 訊息（保留 `raw_metadata` 供多輪回傳）。"""
        parts = [ContentPart.from_text(text)] if text else []
        return cls(
            role="assistant",
            parts=parts,
            tool_calls=tuple(tool_calls),
            raw_metadata=dict(raw_metadata) if raw_metadata else {},
        )

    @classmethod
    def from_tool_result(cls, result: ToolResult) -> ChatMessage:
        """將 `ToolResult` 轉為標準 `role="tool"` 訊息供下一輪 LLM 讀取。"""
        return cls(
            role="tool",
            parts=[ContentPart.from_text(result.output)],
            tool_call_id=result.call_id,
            tool_name=result.name,
            raw_metadata=dict(result.raw_metadata),
        )

    @property
    def text_content(self) -> str:
        """合併此訊息中的所有文字片段。"""
        return "\n".join(part.text for part in self.parts if part.kind == "text" and part.text)

    @property
    def has_multimodal(self) -> bool:
        """檢查此訊息是否包含非純文字（圖片或音訊）附件。"""
        return any(part.kind != "text" for part in self.parts)


@dataclass(frozen=True, slots=True)
class LLMGenerateOptions:
    """單次 LLM 呼叫的可選覆寫參數。"""

    temperature: float | None = None
    max_output_tokens: int | None = None
    model: str | None = None
    thinking_budget: int | None = None
    thinking_level: str | None = None
    tools: tuple[ToolSpec, ...] | None = None
