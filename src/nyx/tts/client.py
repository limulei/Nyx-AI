"""輕量 Genie-TTS 側車非同步 HTTP 客戶端（基於 httpx，零額外依賴）。

對齊 `docs/handoff/TTS_API_SPEC.md` 契約：
- `GET /health`：10 秒快取健康狀態，辨識夜間卸載（HTTP 503）並自動降級純文字。
- `POST /tts`：單佇列 `asyncio.Lock` 序列化呼叫，避免壓垮 NAS i3-8100；支援保守採樣與 `tts_slot` 參數透傳。
- `POST /admin/load`：切換角色時靜默預熱 TTS 單槽權重（失敗不拋錯）。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from nyx.tts.base import BaseTTSProvider

TTSFailureReason = Literal[
    "disabled",
    "offline",
    "timeout",
    "unsupported_text",
    "synthesis_error",
    "missing_ref_audio",
    "container_starting",
]


def _parse_optional_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(round(float(raw.strip())))
    except (ValueError, TypeError):
        return None


def _parse_optional_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw.strip())
    except (ValueError, TypeError):
        return None


@dataclass(frozen=True, slots=True)
class TTSHealthStatus:
    """Genie-TTS 側車即時健康與駐留狀態。"""

    enabled: bool
    online: bool
    night_mode_unloaded: bool = False
    loaded_character_id: str | None = None
    loaded_characters: list[str] = field(default_factory=list)
    active_voice: str | None = None
    active_language: str | None = None
    available_slots: list[str] = field(default_factory=list)
    queue_depth: int = 0
    memory_mb: float | None = None
    checked_at: float = 0.0
    error: str | None = None
    provider: str = "genie"
    fallback_provider: str = "disabled"
    fallback_active: bool = False

    def to_dict(self) -> dict[str, Any]:
        """序列化為 REST `/api/tts/status` 回應字典。"""
        return {
            "provider": self.provider,
            "fallback_provider": self.fallback_provider,
            "fallback_active": self.fallback_active,
            "enabled": self.enabled,
            "online": self.online,
            "night_mode_unloaded": self.night_mode_unloaded,
            "loaded_character_id": self.loaded_character_id,
            "loaded_characters": list(self.loaded_characters),
            "active_voice": self.active_voice,
            "active_language": self.active_language,
            "available_slots": list(self.available_slots),
            "queue_depth": self.queue_depth,
            "memory_mb": self.memory_mb,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class TTSSynthesisRequest:
    """單句語音合成請求參數（完全對齊 `TTS_API_SPEC.md`）。"""

    character_id: str
    text: str
    emotion: str | None = None
    tts_slot: str | None = None
    format: str = "wav"
    stream: bool = False
    temperature: float | None = 0.7
    top_k: int | None = 8
    top_p: float | None = 0.85
    speed: float | None = 1.0
    target_lufs: float | None = -18.0

    def to_payload(self) -> dict[str, Any]:
        """轉為傳送給 `POST /tts` 的 JSON 字典。"""
        payload: dict[str, Any] = {
            "character_id": self.character_id,
            "text": self.text,
            "emotion": self.emotion,
            "tts_slot": self.tts_slot,
            "format": self.format,
            "stream": self.stream,
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.top_k is not None:
            payload["top_k"] = self.top_k
        if self.top_p is not None:
            payload["top_p"] = self.top_p
        if self.speed is not None:
            payload["speed"] = self.speed
        if self.target_lufs is not None:
            payload["target_lufs"] = self.target_lufs
        return payload


@dataclass(frozen=True, slots=True)
class TTSSynthesisResult:
    """單句語音合成結果（成功附 WAV 位元組與標頭指標；失敗附安全降級原因）。"""

    ok: bool
    audio_bytes: bytes = b""
    media_type: str = "audio/wav"
    duration_ms: int | None = None
    synthesis_ms: float | None = None
    rtf: float | None = None
    resolved_emotion: str | None = None
    resolved_slot: str | None = None
    active_voice: str | None = None
    failure_reason: TTSFailureReason | None = None
    error_detail: str | None = None


class TTSClient(BaseTTSProvider):
    """串接 Genie-TTS 側車的輕量非同步 HTTP 客戶端。"""

    provider_name: str = "genie"

    def __init__(
        self,
        *,
        base_url: str,
        enabled: bool = True,
        timeout_seconds: float = 12.0,
        health_timeout_seconds: float = 0.8,
        health_cache_seconds: float = 10.0,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._base_url: str = base_url.strip().rstrip("/")
        self._enabled: bool = enabled and bool(self._base_url)
        self._timeout_seconds: float = max(0.5, float(timeout_seconds))
        self._health_timeout_seconds: float = max(0.1, float(health_timeout_seconds))
        self._health_cache_seconds: float = max(0.0, float(health_cache_seconds))
        self._clock: Callable[[], float] = clock or time.monotonic

        self._owns_client: bool = client is None
        self._client: httpx.AsyncClient | None = client
        # 序列化單句推論，保護 NAS i3-8100 避免同時併發多句導致延遲與峰值 RAM 飆升
        self._synth_lock: asyncio.Lock = asyncio.Lock()
        self._cached_health: TTSHealthStatus | None = None

    @property
    def is_enabled(self) -> bool:
        """TTS 服務是否已啟用且配置有效 Base URL。"""
        return self._enabled

    @property
    def base_url(self) -> str:
        """TTS 側車服務基底網址。"""
        return self._base_url

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            # 強制使用 IPv4 傳輸層，避免無 IPv6 網路環境下連線逾時或異常
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1)
            self._client = httpx.AsyncClient(base_url=self._base_url, transport=transport)
        return self._client

    def invalidate_health_cache(self) -> None:
        """清除健康狀態快取，下次檢查將即時探測側車。"""
        self._cached_health = None

    def _mark_offline_cache(self, *, night_mode_unloaded: bool, error: str) -> None:
        self._cached_health = TTSHealthStatus(
            enabled=self._enabled,
            online=False,
            night_mode_unloaded=night_mode_unloaded,
            checked_at=self._clock(),
            error=error,
        )

    async def check_health(self, *, force: bool = False) -> TTSHealthStatus:
        """檢查 Genie-TTS 側車是否在線（內建短時快取，夜間 503 自動回報離線降級）。"""
        now = self._clock()
        if not self._enabled:
            return TTSHealthStatus(
                enabled=False,
                online=False,
                checked_at=now,
                error="TTS 尚未啟用或未設定 TTS_BASE_URL",
            )

        if (
            not force
            and self._cached_health is not None
            and (now - self._cached_health.checked_at) <= self._health_cache_seconds
        ):
            return self._cached_health

        client = self._get_client()
        url = f"{self._base_url}/health"
        try:
            resp = await client.get(url, timeout=self._health_timeout_seconds)
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            status = TTSHealthStatus(
                enabled=True,
                online=False,
                night_mode_unloaded=False,
                checked_at=self._clock(),
                error=f"無法連線至 TTS 服務：{exc}",
            )
            self._cached_health = status
            return status

        data: dict[str, Any] = {}
        try:
            parsed = resp.json()
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            data = {}

        if resp.status_code == 503 or str(data.get("status", "")).lower() == "unloaded":
            status = TTSHealthStatus(
                enabled=True,
                online=False,
                night_mode_unloaded=True,
                loaded_character_id=None,
                loaded_characters=[],
                active_voice=None,
                memory_mb=_parse_optional_float(str(data.get("memory_mb")))
                if data.get("memory_mb") is not None
                else None,
                checked_at=self._clock(),
                error="TTS 目前處於夜間卸載狀態",
            )
            self._cached_health = status
            return status

        if resp.status_code != 200:
            status = TTSHealthStatus(
                enabled=True,
                online=False,
                checked_at=self._clock(),
                error=f"TTS /health 回傳異常狀態碼 {resp.status_code}",
            )
            self._cached_health = status
            return status

        raw_loaded_chars = data.get("loaded_characters")
        loaded_chars = (
            [str(c) for c in raw_loaded_chars]
            if isinstance(raw_loaded_chars, list)
            else []
        )
        raw_slots = data.get("available_slots")
        avail_slots = [str(s) for s in raw_slots] if isinstance(raw_slots, list) else []

        status = TTSHealthStatus(
            enabled=True,
            online=True,
            night_mode_unloaded=False,
            loaded_character_id=(
                str(data["loaded_character_id"])
                if data.get("loaded_character_id") is not None
                else None
            ),
            loaded_characters=loaded_chars,
            active_voice=str(data["active_voice"]) if data.get("active_voice") is not None else None,
            active_language=(
                str(data["active_language"]) if data.get("active_language") is not None else None
            ),
            available_slots=avail_slots,
            queue_depth=int(data.get("queue_depth") or 0),
            memory_mb=(
                float(data["memory_mb"])
                if isinstance(data.get("memory_mb"), (int, float))
                else None
            ),
            checked_at=self._clock(),
        )
        self._cached_health = status
        return status

    async def preload_character(
        self,
        character_id: str,
        *,
        voice: str | None = None,
    ) -> dict[str, Any]:
        """切換角色時靜默預熱 TTS 單槽權重（絕不因離線拋錯）。"""
        if not self._enabled:
            return {
                "status": "disabled",
                "character_id": character_id,
                "loaded_character_id": None,
            }

        client = self._get_client()
        params: dict[str, str] = {"character_id": character_id}
        if voice:
            params["voice"] = voice
        url = f"{self._base_url}/admin/load"
        try:
            resp = await client.post(
                url,
                params=params,
                json={"character_id": character_id, **({"voice": voice} if voice else {})},
                timeout=max(self._timeout_seconds, 15.0),
            )
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            self._mark_offline_cache(night_mode_unloaded=False, error=str(exc))
            return {
                "status": "offline",
                "character_id": character_id,
                "loaded_character_id": None,
                "error": str(exc),
            }

        self.invalidate_health_cache()
        if resp.status_code != 200:
            return {
                "status": "error",
                "character_id": character_id,
                "http_status": resp.status_code,
                "detail": resp.text[:200],
            }

        payload: dict[str, Any] = {}
        try:
            parsed = resp.json()
            if isinstance(parsed, dict):
                payload = parsed
        except Exception:
            payload = {}

        return {
            "status": "loaded",
            "character_id": character_id,
            "loaded_character_id": payload.get("loaded_character_id") or character_id,
            "active_voice": payload.get("active_voice") or payload.get("voice"),
        }

    async def synthesize(self, request: TTSSynthesisRequest) -> TTSSynthesisResult:
        """序列化合成單句 WAV 音訊（失敗時回傳結構化降級原因，絕不拋未捕獲異常）。"""
        if not self._enabled:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="disabled",
                error_detail="TTS 未啟用",
            )

        cleaned_text = request.text.strip()
        if not cleaned_text:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="unsupported_text",
                error_detail="待合成文字為空白",
            )

        client = self._get_client()
        url = f"{self._base_url}/tts"

        async with self._synth_lock:
            try:
                resp = await client.post(
                    url,
                    json=request.to_payload(),
                    timeout=self._timeout_seconds,
                )
            except httpx.TimeoutException as exc:
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="timeout",
                    error_detail=f"單句合成逾時 ({self._timeout_seconds}s)：{exc}",
                )
            except httpx.HTTPError as exc:
                self._mark_offline_cache(night_mode_unloaded=False, error=str(exc))
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="offline",
                    error_detail=f"無法連線至 TTS 服務：{exc}",
                )

            if resp.status_code == 503:
                self._mark_offline_cache(
                    night_mode_unloaded=True,
                    error="TTS 目前處於夜間卸載或未載入狀態",
                )
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="offline",
                    error_detail="TTS 側車回傳 503（未載入或夜間卸載）",
                )

            if resp.status_code == 422:
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="unsupported_text",
                    error_detail=resp.text[:200] or "文字無法合成（422）",
                )

            if resp.status_code != 200 or not resp.content:
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="synthesis_error",
                    error_detail=f"TTS 回傳異常狀態 {resp.status_code} 或空音訊",
                )

            media_type = resp.headers.get("content-type", "audio/wav").split(";")[0].strip()
            return TTSSynthesisResult(
                ok=True,
                audio_bytes=resp.content,
                media_type=media_type or "audio/wav",
                duration_ms=_parse_optional_int(resp.headers.get("x-audio-duration-ms")),
                synthesis_ms=_parse_optional_float(resp.headers.get("x-synthesis-ms")),
                rtf=_parse_optional_float(resp.headers.get("x-rtf")),
                resolved_emotion=resp.headers.get("x-resolved-emotion"),
                resolved_slot=resp.headers.get("x-resolved-slot"),
                active_voice=resp.headers.get("x-active-voice"),
            )

    async def close(self) -> None:
        """關閉內部管理的 `httpx.AsyncClient`。"""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
