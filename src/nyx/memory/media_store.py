"""輕量多模態媒體檔案存儲模組。

不依賴任何重型影像/音訊處理函式庫，僅使用 Python 標準庫將圖片與音訊歸檔至
`data/media/<character_id>/`，並產生可序列化進 SQLite `attachments_json` 的參照物件。
"""

from __future__ import annotations

import mimetypes
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

from nyx.characters.models import CHARACTER_ID_PATTERN
from nyx.memory.models import AttachmentKind, AttachmentRef

# 補充常見多模態副檔名對應（避免不同作業系統的系統 MIME 表缺漏 webp/m4a/opus 等格式）
EXTENSION_TO_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".webm": "audio/webm",
}

MIME_TO_EXTENSION: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/mp4": ".m4a",
    "audio/flac": ".flac",
    "audio/aac": ".aac",
    "audio/webm": ".webm",
}


class MediaStoreError(ValueError):
    """媒體檔案不存在、格式不受支援或路徑不安全時拋出。"""


def _validate_character_id(character_id: str) -> str:
    """確保 character_id 合法，防止路徑穿越。"""
    cleaned = character_id.strip()
    if not CHARACTER_ID_PATTERN.match(cleaned):
        raise MediaStoreError(f"不合法的 character_id：'{character_id}'")
    return cleaned


def detect_media_kind_and_mime(
    path: Path | None = None,
    mime_type: str | None = None,
) -> tuple[AttachmentKind, str]:
    """依 MIME 類型或副檔名判斷媒體屬於 image 或 audio。

    Args:
        path: 檔案路徑（可選，若未提供 mime_type 則依副檔名推測）。
        mime_type: 明確指定的 MIME 類型（可選）。

    Returns:
        `(kind, resolved_mime_type)` 二元組。

    Raises:
        MediaStoreError: 無法辨識或不屬於支援的圖片/音訊類型時拋出。
    """
    resolved_mime = (mime_type or "").strip().lower()
    if not resolved_mime and path is not None:
        ext = path.suffix.lower()
        resolved_mime = EXTENSION_TO_MIME.get(ext, "")
        if not resolved_mime:
            guessed, _ = mimetypes.guess_type(path.name)
            resolved_mime = (guessed or "").lower()

    if resolved_mime.startswith("image/"):
        return "image", resolved_mime
    if resolved_mime.startswith("audio/"):
        return "audio", resolved_mime

    target_desc = str(path) if path is not None else (mime_type or "<unknown>")
    raise MediaStoreError(
        f"不支援的媒體檔案類型（僅支援圖片 image/* 與音訊 audio/*）：{target_desc}"
    )


class MediaStore:
    """管理本機 `data/media/<character_id>/` 目錄下的多模態媒體檔案。"""

    def __init__(self, media_root: Path) -> None:
        self._media_root: Path = media_root.resolve()

    @property
    def media_root(self) -> Path:
        """取得媒體檔案根目錄的絕對路徑。"""
        return self._media_root

    def _build_target_path(self, character_id: str, extension: str) -> Path:
        """為指定角色產生不重複的媒體歸檔路徑。"""
        safe_cid = _validate_character_id(character_id)
        char_dir = self._media_root / safe_cid
        char_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        short_id = uuid.uuid4().hex[:8]
        ext = extension if extension.startswith(".") else (f".{extension}" if extension else "")
        return char_dir / f"{timestamp}_{short_id}{ext.lower()}"

    def save_file(
        self,
        character_id: str,
        source_path: Path,
        mime_type: str | None = None,
    ) -> AttachmentRef:
        """將本機圖片或音訊檔複製歸檔至該角色專屬的媒體資料夾。

        Args:
            character_id: 所屬角色 ID。
            source_path: 原始本地檔案路徑。
            mime_type: 選填；若未提供則依副檔名自動判斷。

        Returns:
            可寫入 SQLite `attachments_json` 的 `AttachmentRef`。
        """
        if not source_path.is_file():
            raise MediaStoreError(f"找不到要附帶的媒體檔案：{source_path}")

        kind, resolved_mime = detect_media_kind_and_mime(path=source_path, mime_type=mime_type)
        ext = source_path.suffix.lower() or MIME_TO_EXTENSION.get(resolved_mime, "")
        target_path = self._build_target_path(character_id, ext)

        shutil.copy2(source_path, target_path)
        size_bytes = target_path.stat().st_size
        relative_posix = target_path.relative_to(self._media_root).as_posix()

        return AttachmentRef(
            kind=kind,
            relative_path=relative_posix,
            mime_type=resolved_mime,
            original_filename=source_path.name,
            size_bytes=size_bytes,
        )

    def save_bytes(
        self,
        character_id: str,
        data: bytes,
        mime_type: str,
        original_filename: str = "",
    ) -> AttachmentRef:
        """將記憶體中的圖片/音訊位元組存檔（供未來 FastAPI 上傳端點直接複用）。"""
        if not data:
            raise MediaStoreError("不可儲存空的媒體檔案內容")

        filename_path = Path(original_filename) if original_filename else None
        kind, resolved_mime = detect_media_kind_and_mime(path=filename_path, mime_type=mime_type)
        ext = (
            (filename_path.suffix.lower() if filename_path is not None else "")
            or MIME_TO_EXTENSION.get(resolved_mime, "")
        )
        target_path = self._build_target_path(character_id, ext)
        target_path.write_bytes(data)

        relative_posix = target_path.relative_to(self._media_root).as_posix()
        return AttachmentRef(
            kind=kind,
            relative_path=relative_posix,
            mime_type=resolved_mime,
            original_filename=original_filename or target_path.name,
            size_bytes=len(data),
        )

    def resolve_path(self, attachment: AttachmentRef) -> Path:
        """將 `AttachmentRef` 的相對路徑安全解析回本機實體路徑，防止目錄穿越。"""
        candidate = (self._media_root / attachment.relative_path).resolve()
        if not candidate.is_relative_to(self._media_root):
            raise MediaStoreError(f"偵測到不安全的附件路徑：{attachment.relative_path}")
        return candidate
