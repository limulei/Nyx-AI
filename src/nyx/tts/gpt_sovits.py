"""官方 RVC-Boss/GPT-SoVITS (`api_v2.py`) 非同步 HTTP 適配器（零新增依賴）。

對齊官方 `api_v2.py` 契約：
- `GET /openapi.json`：10 秒快取探活（FastAPI 內建端點，HTTP 200 即視為 online）。
- `GET /set_gpt_weights?weights_path=...` 與 `GET /set_sovits_weights?weights_path=...`：
  依角色卡 `[voice.gpt_sovits]` 動態切換權重並記憶上次載入路徑以避免重複載入；皆留空時走 Zero-Shot 模式直接回傳成功。
- `POST /tts`：維持 `asyncio.Lock` 單佇列序列化推論，依 `request.tts_slot` 查找 `[voice.gpt_sovits.slots]`
  （找不到時退回 `neutral` / `default`），並以標準庫 `wave` + `io.BytesIO` 計算實際音訊時長與 RTF。
"""

from __future__ import annotations

import asyncio
import io
import time
import wave
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import httpx

from nyx.tts.base import BaseTTSProvider
from nyx.tts.client import TTSHealthStatus, TTSSynthesisRequest, TTSSynthesisResult

if TYPE_CHECKING:
    from nyx.characters.loader import CharacterRegistry
    from nyx.characters.models import CharacterCard, GPTSoVITSConfig


def measure_wav_duration_ms(audio_bytes: bytes) -> int | None:
    """使用標準庫 `wave` + `io.BytesIO` 計算 WAV 音訊長度（毫秒），無效時安全回傳 None。"""
    if not audio_bytes:
        return None
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0 and frames >= 0:
                return int(round((frames / rate) * 1000.0))
    except (wave.Error, EOFError, ValueError):
        return None
    return None


def _extract_error_message(resp: httpx.Response) -> str:
    """嘗試從 GPT-SoVITS 錯誤回應（JSON 或純文字）擷取簡短錯誤摘要。"""
    try:
        data = resp.json()
        if isinstance(data, dict):
            msg = str(data.get("message") or "").strip()
            exc = str(data.get("Exception") or "").strip()
            if msg and exc:
                return f"{msg}: {exc}"[:240]
            if msg:
                return msg[:240]
            if exc:
                return exc[:240]
    except Exception:
        pass
    text = (resp.text or "").strip()
    return text[:240] if text else f"HTTP {resp.status_code}"


class GPTSoVITSProvider(BaseTTSProvider):
    """對齊官方 RVC-Boss/GPT-SoVITS (`api_v2.py`) 的輕量非同步 TTS 適配器。"""

    provider_name: str = "gpt_sovits"

    def __init__(
        self,
        *,
        base_url: str,
        registry: CharacterRegistry | None = None,
        card_lookup: Callable[[str], CharacterCard | None] | None = None,
        enabled: bool = True,
        timeout_seconds: float = 12.0,
        health_timeout_seconds: float = 0.8,
        health_cache_seconds: float = 10.0,
        default_text_lang: str = "zh",
        default_prompt_lang: str = "zh",
        default_text_split_method: str = "cut5",
        default_repetition_penalty: float = 1.35,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._base_url: str = base_url.strip().rstrip("/")
        self._registry = registry
        self._card_lookup = card_lookup
        self._enabled: bool = enabled and bool(self._base_url)
        self._timeout_seconds: float = max(0.5, float(timeout_seconds))
        self._health_timeout_seconds: float = max(0.1, float(health_timeout_seconds))
        self._health_cache_seconds: float = max(0.0, float(health_cache_seconds))
        self._default_text_lang: str = default_text_lang.strip().lower() or "zh"
        self._default_prompt_lang: str = default_prompt_lang.strip().lower() or "zh"
        self._default_text_split_method: str = default_text_split_method.strip() or "cut5"
        self._default_repetition_penalty: float = float(default_repetition_penalty)
        self._clock: Callable[[], float] = clock or time.monotonic

        self._owns_client: bool = client is None
        self._client: httpx.AsyncClient | None = client
        self._synth_lock: asyncio.Lock = asyncio.Lock()
        self._cached_health: TTSHealthStatus | None = None

        # 記憶最近一次成功載入的權重路徑，避免同角色或同權重重複觸發切換
        self._loaded_gpt_weights: str | None = None
        self._loaded_sovits_weights: str | None = None
        self._loaded_character_id: str | None = None

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def base_url(self) -> str:
        return self._base_url

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1)
            self._client = httpx.AsyncClient(base_url=self._base_url, transport=transport)
        return self._client

    def _get_card(self, character_id: str) -> CharacterCard | None:
        if self._card_lookup is not None:
            return self._card_lookup(character_id)
        if self._registry is not None and character_id in self._registry:
            return self._registry.get(character_id)
        return None

    def invalidate_health_cache(self) -> None:
        """清除健康狀態快取，下次探活將即時請求 `/openapi.json`。"""
        self._cached_health = None

    def _mark_offline_cache(self, error: str) -> None:
        self._cached_health = TTSHealthStatus(
            enabled=self._enabled,
            online=False,
            provider=self.provider_name,
            checked_at=self._clock(),
            error=error,
        )

    async def check_health(self, *, force: bool = False) -> TTSHealthStatus:
        """透過 `GET {base_url}/openapi.json` 探活官方 `api_v2.py`（維持 10 秒快取）。"""
        now = self._clock()
        if not self._enabled:
            return TTSHealthStatus(
                enabled=False,
                online=False,
                provider=self.provider_name,
                checked_at=now,
                error="GPT-SoVITS 尚未啟用或未設定 TTS_BASE_URL",
            )

        if (
            not force
            and self._cached_health is not None
            and (now - self._cached_health.checked_at) <= self._health_cache_seconds
        ):
            return self._cached_health

        client = self._get_client()
        url = f"{self._base_url}/openapi.json"
        try:
            resp = await client.get(url, timeout=self._health_timeout_seconds)
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            status = TTSHealthStatus(
                enabled=True,
                online=False,
                provider=self.provider_name,
                checked_at=self._clock(),
                error=f"無法連線至 GPT-SoVITS 服務：{exc}",
            )
            self._cached_health = status
            return status

        if resp.status_code != 200:
            status = TTSHealthStatus(
                enabled=True,
                online=False,
                provider=self.provider_name,
                checked_at=self._clock(),
                error=f"GPT-SoVITS /openapi.json 回傳異常狀態碼 {resp.status_code}",
            )
            self._cached_health = status
            return status

        loaded_chars = [self._loaded_character_id] if self._loaded_character_id else []
        status = TTSHealthStatus(
            enabled=True,
            online=True,
            provider=self.provider_name,
            loaded_character_id=self._loaded_character_id,
            loaded_characters=loaded_chars,
            active_voice=self._loaded_character_id,
            checked_at=self._clock(),
        )
        self._cached_health = status
        return status

    async def preload_character(self, character_id: str) -> dict[str, Any]:
        """依角色卡 `[voice.gpt_sovits]` 預熱切換 GPT / SoVITS 權重（具去重與 Zero-Shot 支援）。"""
        if not self._enabled:
            return {
                "status": "disabled",
                "provider": self.provider_name,
                "character_id": character_id,
                "loaded_character_id": None,
            }

        card = self._get_card(character_id)
        gsv: GPTSoVITSConfig | None = card.voice.gpt_sovits if card is not None else None
        gpt_path = gsv.gpt_weights_path.strip() if gsv is not None else ""
        sovits_path = gsv.sovits_weights_path.strip() if gsv is not None else ""

        # Zero-Shot 模式：兩個權重路徑皆為空時直接回傳成功，不呼叫權重切換端點
        if not gpt_path and not sovits_path:
            self._loaded_character_id = character_id
            return {
                "status": "loaded",
                "mode": "zero_shot",
                "changed": False,
                "provider": self.provider_name,
                "character_id": character_id,
                "loaded_character_id": character_id,
            }

        need_gpt = bool(gpt_path) and gpt_path != self._loaded_gpt_weights
        need_sovits = bool(sovits_path) and sovits_path != self._loaded_sovits_weights
        if not need_gpt and not need_sovits:
            self._loaded_character_id = character_id
            return {
                "status": "loaded",
                "changed": False,
                "provider": self.provider_name,
                "character_id": character_id,
                "loaded_character_id": character_id,
                "gpt_weights_path": self._loaded_gpt_weights,
                "sovits_weights_path": self._loaded_sovits_weights,
            }

        client = self._get_client()
        load_timeout = max(self._timeout_seconds, 30.0)
        async with self._synth_lock:
            # 進鎖後再檢查一次，避免併發預熱重複切換
            if gpt_path and gpt_path != self._loaded_gpt_weights:
                try:
                    resp = await client.get(
                        f"{self._base_url}/set_gpt_weights",
                        params={"weights_path": gpt_path},
                        timeout=load_timeout,
                    )
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    self._mark_offline_cache(str(exc))
                    return {
                        "status": "offline",
                        "provider": self.provider_name,
                        "character_id": character_id,
                        "loaded_character_id": self._loaded_character_id,
                        "error": f"切換 GPT 權重失敗：{exc}",
                    }
                if resp.status_code != 200:
                    return {
                        "status": "error",
                        "provider": self.provider_name,
                        "character_id": character_id,
                        "http_status": resp.status_code,
                        "detail": _extract_error_message(resp),
                    }
                self._loaded_gpt_weights = gpt_path

            if sovits_path and sovits_path != self._loaded_sovits_weights:
                try:
                    resp = await client.get(
                        f"{self._base_url}/set_sovits_weights",
                        params={"weights_path": sovits_path},
                        timeout=load_timeout,
                    )
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    self._mark_offline_cache(str(exc))
                    return {
                        "status": "offline",
                        "provider": self.provider_name,
                        "character_id": character_id,
                        "loaded_character_id": self._loaded_character_id,
                        "error": f"切換 SoVITS 權重失敗：{exc}",
                    }
                if resp.status_code != 200:
                    return {
                        "status": "error",
                        "provider": self.provider_name,
                        "character_id": character_id,
                        "http_status": resp.status_code,
                        "detail": _extract_error_message(resp),
                    }
                self._loaded_sovits_weights = sovits_path

            self._loaded_character_id = character_id
            self.invalidate_health_cache()

        return {
            "status": "loaded",
            "changed": True,
            "provider": self.provider_name,
            "character_id": character_id,
            "loaded_character_id": character_id,
            "gpt_weights_path": self._loaded_gpt_weights,
            "sovits_weights_path": self._loaded_sovits_weights,
        }

    def _resolve_reference(
        self,
        card: CharacterCard | None,
        requested_slot: str | None,
    ) -> tuple[str, str, str | None, str | None]:
        """依 `tts_slot` 從 `[voice.gpt_sovits.slots]` 解析 `(ref_audio_path, prompt_text, prompt_lang, resolved_slot)`。"""
        if card is None or card.voice.gpt_sovits is None:
            return ("", "", None, None)

        gsv = card.voice.gpt_sovits
        slots = gsv.slots
        candidates: list[str] = []
        if requested_slot and requested_slot.strip():
            candidates.append(requested_slot.strip().lower())
        for fallback_key in ("neutral", "default", card.voice.default_slot):
            cleaned = (fallback_key or "").strip().lower()
            if cleaned and cleaned not in candidates:
                candidates.append(cleaned)

        for key in candidates:
            slot_cfg = slots.get(key)
            if slot_cfg is not None and slot_cfg.ref_audio_path:
                return (
                    slot_cfg.ref_audio_path,
                    slot_cfg.prompt_text,
                    slot_cfg.prompt_lang,
                    key,
                )

        if gsv.ref_audio_path:
            return (
                gsv.ref_audio_path,
                gsv.prompt_text,
                gsv.prompt_lang,
                "default",
            )

        return ("", "", None, None)

    async def synthesize(self, request: TTSSynthesisRequest) -> TTSSynthesisResult:
        """序列化呼叫官方 `POST /tts` 合成 WAV 音訊並計算 `synthesis_ms`、`duration_ms` 與 `rtf`。"""
        if not self._enabled:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="disabled",
                error_detail="GPT-SoVITS 未啟用",
            )

        cleaned_text = request.text.strip()
        if not cleaned_text:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="unsupported_text",
                error_detail="待合成文字為空白",
            )

        card = self._get_card(request.character_id)
        gsv: GPTSoVITSConfig | None = card.voice.gpt_sovits if card is not None else None
        ref_audio_path, prompt_text, slot_prompt_lang, resolved_slot = self._resolve_reference(
            card,
            request.tts_slot,
        )
        if not ref_audio_path:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="missing_ref_audio",
                error_detail=(
                    f"角色 '{request.character_id}' 未在 [voice.gpt_sovits] 設定有效的 ref_audio_path"
                    f"（請求槽位：{request.tts_slot or 'none'}）"
                ),
            )

        text_lang = (
            (gsv.text_lang if gsv is not None and gsv.text_lang else None)
            or (card.voice.language if card is not None and card.voice.language else None)
            or self._default_text_lang
        ).lower()
        prompt_lang = (
            slot_prompt_lang
            or (gsv.prompt_lang if gsv is not None and gsv.prompt_lang else None)
            or text_lang
            or self._default_prompt_lang
        ).lower()

        top_k = (
            gsv.top_k
            if gsv is not None and gsv.top_k is not None
            else (request.top_k if request.top_k is not None else 15)
        )
        top_p = (
            gsv.top_p
            if gsv is not None and gsv.top_p is not None
            else (request.top_p if request.top_p is not None else 1.0)
        )
        temperature = (
            gsv.temperature
            if gsv is not None and gsv.temperature is not None
            else (request.temperature if request.temperature is not None else 1.0)
        )
        speed_factor = (
            gsv.speed_factor
            if gsv is not None and gsv.speed_factor is not None
            else (request.speed if request.speed is not None else 1.0)
        )
        text_split_method = (
            gsv.text_split_method
            if gsv is not None and gsv.text_split_method
            else self._default_text_split_method
        )
        repetition_penalty = (
            gsv.repetition_penalty
            if gsv is not None
            else self._default_repetition_penalty
        )

        payload: dict[str, Any] = {
            "text": cleaned_text,
            "text_lang": text_lang,
            "ref_audio_path": ref_audio_path,
            "prompt_lang": prompt_lang,
            "prompt_text": prompt_text,
            "top_k": int(top_k),
            "top_p": float(top_p),
            "temperature": float(temperature),
            "speed_factor": float(speed_factor),
            "text_split_method": text_split_method,
            "repetition_penalty": float(repetition_penalty),
            "media_type": "wav",
            "streaming_mode": False,
        }

        client = self._get_client()
        url = f"{self._base_url}/tts"

        async with self._synth_lock:
            started = time.perf_counter()
            try:
                resp = await client.post(
                    url,
                    json=payload,
                    timeout=self._timeout_seconds,
                )
            except httpx.TimeoutException as exc:
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="timeout",
                    error_detail=f"GPT-SoVITS 單句合成逾時 ({self._timeout_seconds}s)：{exc}",
                )
            except httpx.HTTPError as exc:
                self._mark_offline_cache(str(exc))
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="offline",
                    error_detail=f"無法連線至 GPT-SoVITS 服務：{exc}",
                )
            synthesis_ms = (time.perf_counter() - started) * 1000.0

            if resp.status_code == 503:
                self._mark_offline_cache("GPT-SoVITS 暫時無法提供服務 (503)")
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="offline",
                    error_detail=_extract_error_message(resp),
                )

            if resp.status_code != 200 or not resp.content:
                return TTSSynthesisResult(
                    ok=False,
                    failure_reason="synthesis_error",
                    error_detail=f"GPT-SoVITS 回傳狀態 {resp.status_code}：{_extract_error_message(resp)}",
                )

            audio_bytes = resp.content
            duration_ms = measure_wav_duration_ms(audio_bytes)
            rtf = (
                round(synthesis_ms / duration_ms, 4)
                if duration_ms is not None and duration_ms > 0
                else None
            )
            media_type = resp.headers.get("content-type", "audio/wav").split(";")[0].strip()

            return TTSSynthesisResult(
                ok=True,
                audio_bytes=audio_bytes,
                media_type=media_type or "audio/wav",
                duration_ms=duration_ms,
                synthesis_ms=round(synthesis_ms, 2),
                rtf=rtf,
                resolved_emotion=request.emotion,
                resolved_slot=resolved_slot,
                active_voice=request.character_id,
            )

    async def close(self) -> None:
        """關閉內部管理的 `httpx.AsyncClient`。"""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
