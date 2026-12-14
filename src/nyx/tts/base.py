"""TTS Adapter 抽象介面與多供應商實作（gpt_sovits / genie / openai_compat / disabled + 自動備援）。"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from nyx.characters.loader import CharacterRegistry
    from nyx.config import Settings
    from nyx.tts.client import TTSHealthStatus, TTSSynthesisRequest, TTSSynthesisResult


class BaseTTSProvider(ABC):
    """所有 TTS 語音合成適配器必須實作的統一非同步介面。"""

    provider_name: str = "disabled"  # "gpt_sovits" | "genie" | "openai_compat" | "disabled"

    @property
    @abstractmethod
    def is_enabled(self) -> bool:
        """是否已啟用並具備可用設定。"""

    @abstractmethod
    async def check_health(self, *, force: bool = False) -> TTSHealthStatus:
        """查詢 TTS 服務健康與駐留狀態（絕不拋錯）。"""

    @abstractmethod
    async def preload_character(self, character_id: str) -> dict[str, Any]:
        """靜默預熱指定角色語音權重（不支援時安全回傳狀態字典）。"""

    @abstractmethod
    async def synthesize(self, request: TTSSynthesisRequest) -> TTSSynthesisResult:
        """執行單句語音合成（失敗時優雅回傳 `TTSSynthesisResult(ok=False, ...)`）。"""

    async def close(self) -> None:
        """釋放底層連線資源。"""
        return None


class DisabledTTSProvider(BaseTTSProvider):
    """未啟用 TTS 時的優雅降級實作（零網路呼叫、不影響系統啟動）。"""

    provider_name: str = "disabled"

    def __init__(self, *, reason: str = "TTS 功能未啟用") -> None:
        self._reason = reason

    @property
    def is_enabled(self) -> bool:
        return False

    async def check_health(self, *, force: bool = False) -> TTSHealthStatus:
        from nyx.tts.client import TTSHealthStatus

        return TTSHealthStatus(
            enabled=False,
            online=False,
            provider=self.provider_name,
            error=self._reason,
        )

    async def preload_character(self, character_id: str) -> dict[str, Any]:
        return {
            "status": "disabled",
            "provider": self.provider_name,
            "character_id": character_id,
            "loaded_character_id": None,
        }

    async def synthesize(self, request: TTSSynthesisRequest) -> TTSSynthesisResult:
        from nyx.tts.client import TTSSynthesisResult

        return TTSSynthesisResult(
            ok=False,
            failure_reason="disabled",
            error_detail=self._reason,
        )


class OpenAICompatTTSProvider(BaseTTSProvider):
    """OpenAI `/audio/speech` 相容 TTS 適配器（基於 httpx，零新增依賴）。"""

    provider_name: str = "openai_compat"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str = "",
        model: str = "tts-1",
        voice: str = "alloy",
        timeout_seconds: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._api_key = api_key.strip()
        self._model = model.strip() or "tts-1"
        self._voice = voice.strip() or "alloy"
        self._timeout = max(1.0, float(timeout_seconds))
        self._owns_client = client is None
        self._client = client

    @property
    def is_enabled(self) -> bool:
        return bool(self._base_url)

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1)
            self._client = httpx.AsyncClient(base_url=self._base_url, transport=transport)
        return self._client

    async def check_health(self, *, force: bool = False) -> TTSHealthStatus:
        from nyx.tts.client import TTSHealthStatus

        if not self.is_enabled:
            return TTSHealthStatus(
                enabled=False,
                online=False,
                provider=self.provider_name,
                error="尚未設定 TTS_BASE_URL",
            )
        return TTSHealthStatus(
            enabled=True,
            online=True,
            provider=self.provider_name,
            active_voice=self._voice,
        )

    async def preload_character(self, character_id: str) -> dict[str, Any]:
        return {
            "status": "noop",
            "provider": self.provider_name,
            "character_id": character_id,
            "loaded_character_id": character_id if self.is_enabled else None,
        }

    async def synthesize(self, request: TTSSynthesisRequest) -> TTSSynthesisResult:
        from nyx.tts.client import TTSSynthesisResult

        if not self.is_enabled:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="disabled",
                error_detail="尚未設定 OpenAI 相容 TTS 端點",
            )
        headers: dict[str, str] = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        payload = {
            "model": self._model,
            "input": request.text,
            "voice": self._voice,
            "response_format": "wav" if request.format == "wav" else "mp3",
        }
        started = time.perf_counter()
        try:
            resp = await self._get_client().post(
                "/audio/speech",
                json=payload,
                headers=headers,
                timeout=self._timeout,
            )
            if resp.status_code >= 400:
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="synthesis_error",
                    error_detail=f"HTTP {resp.status_code}",
                )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            media_type = resp.headers.get("content-type") or (
                "audio/wav" if request.format == "wav" else "audio/mpeg"
            )
            return TTSSynthesisResult(
                ok=True,
                audio_bytes=resp.content,
                media_type=media_type,
                synthesis_ms=elapsed_ms,
                active_voice=self._voice,
            )
        except httpx.TimeoutException:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="timeout",
                error_detail="OpenAI 相容 TTS 請求逾時",
            )
        except httpx.HTTPError as exc:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="offline",
                error_detail=str(exc),
            )

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None


class FallbackTTSProvider(BaseTTSProvider):
    """主備援自動切換 TTS 適配器（主 Provider 離線或單句失敗時無縫退回備援 Provider）。"""

    def __init__(
        self,
        *,
        primary: BaseTTSProvider,
        fallback: BaseTTSProvider,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._fallback_active: bool = False

    @property
    def provider_name(self) -> str:  # type: ignore[override]
        return self._primary.provider_name

    @property
    def fallback_provider_name(self) -> str:
        return self._fallback.provider_name

    @property
    def fallback_active(self) -> bool:
        return self._fallback_active

    @property
    def is_enabled(self) -> bool:
        return self._primary.is_enabled or self._fallback.is_enabled

    async def check_health(self, *, force: bool = False) -> TTSHealthStatus:
        from nyx.tts.client import TTSHealthStatus

        primary_health = await self._primary.check_health(force=force)
        if primary_health.online:
            self._fallback_active = False
            return replace(
                primary_health,
                provider=self._primary.provider_name,
                fallback_provider=self._fallback.provider_name,
                fallback_active=False,
            )

        if self._fallback.is_enabled:
            fb_health = await self._fallback.check_health(force=force)
            if fb_health.online:
                self._fallback_active = True
                return TTSHealthStatus(
                    enabled=True,
                    online=True,
                    night_mode_unloaded=primary_health.night_mode_unloaded,
                    loaded_character_id=fb_health.loaded_character_id,
                    loaded_characters=list(fb_health.loaded_characters),
                    active_voice=fb_health.active_voice,
                    active_language=fb_health.active_language,
                    available_slots=list(fb_health.available_slots),
                    queue_depth=fb_health.queue_depth,
                    memory_mb=fb_health.memory_mb,
                    checked_at=fb_health.checked_at or primary_health.checked_at,
                    error=primary_health.error,
                    provider=self._primary.provider_name,
                    fallback_provider=self._fallback.provider_name,
                    fallback_active=True,
                )
            self._fallback_active = False
            combined_error = "；".join(
                part
                for part in (
                    f"主 TTS({self._primary.provider_name}): {primary_health.error}"
                    if primary_health.error
                    else "",
                    f"備援 TTS({self._fallback.provider_name}): {fb_health.error}"
                    if fb_health.error
                    else "",
                )
                if part
            ) or "主備援 TTS 皆離線"
            return TTSHealthStatus(
                enabled=self.is_enabled,
                online=False,
                night_mode_unloaded=primary_health.night_mode_unloaded,
                checked_at=primary_health.checked_at,
                error=combined_error,
                provider=self._primary.provider_name,
                fallback_provider=self._fallback.provider_name,
                fallback_active=False,
            )

        self._fallback_active = False
        return replace(
            primary_health,
            provider=self._primary.provider_name,
            fallback_provider=self._fallback.provider_name,
            fallback_active=False,
        )

    async def preload_character(self, character_id: str) -> dict[str, Any]:
        primary_res = await self._primary.preload_character(character_id)
        if primary_res.get("status") not in {"offline", "error", "disabled"}:
            self._fallback_active = False
            return {
                **primary_res,
                "provider": self._primary.provider_name,
                "fallback_provider": self._fallback.provider_name,
                "fallback_active": False,
            }

        if self._fallback.is_enabled:
            fb_res = await self._fallback.preload_character(character_id)
            if fb_res.get("status") not in {"offline", "error", "disabled"}:
                self._fallback_active = True
                return {
                    **fb_res,
                    "provider": self._primary.provider_name,
                    "fallback_provider": self._fallback.provider_name,
                    "fallback_active": True,
                }

        self._fallback_active = False
        return {
            **primary_res,
            "provider": self._primary.provider_name,
            "fallback_provider": self._fallback.provider_name,
            "fallback_active": False,
        }

    async def synthesize(self, request: TTSSynthesisRequest) -> TTSSynthesisResult:
        from nyx.tts.client import TTSSynthesisResult

        if not self.is_enabled:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="disabled",
                error_detail="主備援 TTS 皆未啟用",
            )

        if not request.text.strip():
            return TTSSynthesisResult(
                ok=False,
                failure_reason="unsupported_text",
                error_detail="待合成文字為空白",
            )

        primary_res: TTSSynthesisResult | None = None
        if self._primary.is_enabled:
            primary_res = await self._primary.synthesize(request)
            if primary_res.ok:
                self._fallback_active = False
                return primary_res

        if self._fallback.is_enabled:
            fb_res = await self._fallback.synthesize(request)
            if fb_res.ok:
                self._fallback_active = True
                return fb_res
            self._fallback_active = False
            primary_err = (
                primary_res.error_detail or primary_res.failure_reason
                if primary_res is not None
                else "未啟用"
            )
            fb_err = fb_res.error_detail or fb_res.failure_reason or "未知錯誤"
            return TTSSynthesisResult(
                ok=False,
                failure_reason=fb_res.failure_reason or (primary_res.failure_reason if primary_res else "offline"),
                error_detail=(
                    f"主 TTS（{self._primary.provider_name}）失敗：{primary_err}；"
                    f"備援 TTS（{self._fallback.provider_name}）亦失敗：{fb_err}"
                ),
            )

        self._fallback_active = False
        if primary_res is not None:
            return primary_res
        return TTSSynthesisResult(
            ok=False,
            failure_reason="disabled",
            error_detail="TTS 未啟用",
        )

    async def close(self) -> None:
        await self._primary.close()
        await self._fallback.close()


def create_tts_provider(
    settings: Settings,
    *,
    registry: CharacterRegistry | None = None,
    api_key_resolver: Callable[[str], str] | None = None,
    bibibobo_store: Any | None = None,
) -> BaseTTSProvider:
    """依系統設定建立主 TTS Provider（並於啟用 `tts_fallback_provider` 時自動包裝備援）。"""
    from nyx.tts.bibibobo import BibiboboTTSProvider
    from nyx.tts.client import TTSClient
    from nyx.tts.gpt_sovits import GPTSoVITSProvider

    if not settings.tts_enabled:
        return DisabledTTSProvider()

    def _resolve_openai_key() -> str:
        if api_key_resolver is not None:
            return api_key_resolver(settings.tts_openai_api_key_ref)
        if settings.tts_openai_api_key_ref == "OPENAI_API_KEY":
            return settings.openai_api_key
        return ""

    def _build_openai_provider(*, fallback_to_main_base_url: bool) -> OpenAICompatTTSProvider:
        base_url = settings.tts_openai_base_url.strip()
        if not base_url and fallback_to_main_base_url:
            base_url = settings.tts_base_url.strip()
        return OpenAICompatTTSProvider(
            base_url=base_url,
            api_key=_resolve_openai_key(),
            model=settings.tts_openai_model,
            voice=settings.tts_openai_voice,
            timeout_seconds=settings.tts_timeout_seconds,
        )

    primary_kind = settings.tts_provider
    primary: BaseTTSProvider
    if primary_kind == "disabled":
        primary = DisabledTTSProvider()
    elif primary_kind == "bibibobo":
        primary = BibiboboTTSProvider(voice_store=bibibobo_store)
    elif primary_kind == "gpt_sovits":
        primary = GPTSoVITSProvider(
            base_url=settings.tts_base_url,
            registry=registry,
            enabled=True,
            timeout_seconds=settings.tts_timeout_seconds,
            health_timeout_seconds=settings.tts_health_timeout_seconds,
            health_cache_seconds=settings.tts_health_cache_seconds,
            default_text_lang=settings.tts_gpt_sovits_text_lang,
            default_prompt_lang=settings.tts_gpt_sovits_prompt_lang,
            default_text_split_method=settings.tts_gpt_sovits_text_split_method,
            default_repetition_penalty=settings.tts_gpt_sovits_repetition_penalty,
        )
    elif primary_kind == "openai_compat":
        primary = _build_openai_provider(fallback_to_main_base_url=True)
    else:
        primary = TTSClient(
            base_url=settings.tts_base_url,
            enabled=True,
            timeout_seconds=settings.tts_timeout_seconds,
            health_timeout_seconds=settings.tts_health_timeout_seconds,
            health_cache_seconds=settings.tts_health_cache_seconds,
        )

    if settings.tts_fallback_provider == "openai_compat" and primary_kind != "openai_compat":
        fallback = _build_openai_provider(fallback_to_main_base_url=False)
        return FallbackTTSProvider(primary=primary, fallback=fallback)
    if settings.tts_fallback_provider == "bibibobo" and primary_kind != "bibibobo":
        fallback = BibiboboTTSProvider(voice_store=bibibobo_store)
        return FallbackTTSProvider(primary=primary, fallback=fallback)

    return primary
