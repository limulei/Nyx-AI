"""短效記憶體音訊快取（專為 WS 非同步補推 `audio_ready` 設計）。

核心原則：
1. 嚴格 TTL（預設 60 秒）＋筆數上限（預設 64 筆）＋總位元組上限（預設 32 MB），絕不威脅 NAS 2GB 預算。
2. 支援依 `turn_id` 即時作廢清除（配合使用者插話打斷 Barge-in）。
"""

from __future__ import annotations

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

DEFAULT_AUDIO_CACHE_TTL_SECONDS: float = 60.0
DEFAULT_AUDIO_CACHE_MAX_ITEMS: int = 64
DEFAULT_AUDIO_CACHE_MAX_BYTES: int = 32 * 1024 * 1024  # 32 MB


@dataclass(frozen=True, slots=True)
class CachedAudio:
    """單筆短效快取音訊資料。"""

    audio_id: str
    data: bytes
    media_type: str
    duration_ms: int | None
    character_id: str
    turn_id: str
    chunk_id: int
    created_at: float


class InMemoryAudioCache:
    """有容量與存活時間上限的記憶體音訊快取。"""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_AUDIO_CACHE_TTL_SECONDS,
        max_items: int = DEFAULT_AUDIO_CACHE_MAX_ITEMS,
        max_total_bytes: int = DEFAULT_AUDIO_CACHE_MAX_BYTES,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds 必須大於 0")
        if max_items < 1:
            raise ValueError("max_items 必須大於等於 1")
        if max_total_bytes < 1024:
            raise ValueError("max_total_bytes 必須大於等於 1024")

        self._ttl_seconds: float = ttl_seconds
        self._max_items: int = max_items
        self._max_total_bytes: int = max_total_bytes
        self._clock: Callable[[], float] = clock or time.monotonic
        self._entries: OrderedDict[str, CachedAudio] = OrderedDict()
        self._total_bytes: int = 0

    def purge_expired(self) -> int:
        """清除所有超過 TTL 的過期音訊並回傳清除筆數。"""
        now = self._clock()
        expired_ids = [
            audio_id
            for audio_id, item in self._entries.items()
            if (now - item.created_at) > self._ttl_seconds
        ]
        for audio_id in expired_ids:
            removed = self._entries.pop(audio_id, None)
            if removed is not None:
                self._total_bytes -= len(removed.data)
        return len(expired_ids)

    def put(
        self,
        data: bytes,
        *,
        media_type: str = "audio/wav",
        duration_ms: int | None = None,
        character_id: str = "",
        turn_id: str = "",
        chunk_id: int = 0,
    ) -> CachedAudio:
        """寫入單筆合成音訊並自動執行過期清理與容量淘汰。"""
        self.purge_expired()
        audio_id = f"a_{uuid.uuid4().hex[:12]}"
        item = CachedAudio(
            audio_id=audio_id,
            data=data,
            media_type=media_type,
            duration_ms=duration_ms,
            character_id=character_id,
            turn_id=turn_id,
            chunk_id=chunk_id,
            created_at=self._clock(),
        )
        self._entries[audio_id] = item
        self._total_bytes += len(data)

        # 超出筆數或總容量上限時，淘汰最舊項目（保留剛寫入的項目）
        while len(self._entries) > 1 and (
            len(self._entries) > self._max_items or self._total_bytes > self._max_total_bytes
        ):
            _, oldest = self._entries.popitem(last=False)
            self._total_bytes -= len(oldest.data)

        return item

    def get(self, audio_id: str) -> CachedAudio | None:
        """讀取尚未過期的快取音訊；若不存在或已過期則回傳 None。"""
        item = self._entries.get(audio_id)
        if item is None:
            return None
        if (self._clock() - item.created_at) > self._ttl_seconds:
            self._entries.pop(audio_id, None)
            self._total_bytes -= len(item.data)
            return None
        return item

    def delete_turn(self, turn_id: str) -> int:
        """立即移除屬於指定對話輪次（turn_id）的所有快取音訊（供 Barge-in 打斷使用）。"""
        if not turn_id:
            return 0
        target_ids = [
            audio_id for audio_id, item in self._entries.items() if item.turn_id == turn_id
        ]
        for audio_id in target_ids:
            removed = self._entries.pop(audio_id, None)
            if removed is not None:
                self._total_bytes -= len(removed.data)
        return len(target_ids)

    def clear(self) -> None:
        """清空全部快取。"""
        self._entries.clear()
        self._total_bytes = 0

    @property
    def item_count(self) -> int:
        """目前尚未過期的快取筆數。"""
        self.purge_expired()
        return len(self._entries)

    @property
    def total_bytes(self) -> int:
        """目前快取佔用的總位元組數。"""
        self.purge_expired()
        return self._total_bytes
