"""Nyx 輕量 TTS 側車串接與短效記憶體音訊快取模組。"""

from nyx.tts.audio_cache import (
    DEFAULT_AUDIO_CACHE_MAX_BYTES,
    DEFAULT_AUDIO_CACHE_MAX_ITEMS,
    DEFAULT_AUDIO_CACHE_TTL_SECONDS,
    CachedAudio,
    InMemoryAudioCache,
)
from nyx.tts.base import (
    BaseTTSProvider,
    DisabledTTSProvider,
    FallbackTTSProvider,
    OpenAICompatTTSProvider,
    create_tts_provider,
)
from nyx.tts.bibibobo import BibiboboTTSProvider, BibiboboVoiceStore, synth_bibibobo_wav
from nyx.tts.client import (
    TTSClient,
    TTSFailureReason,
    TTSHealthStatus,
    TTSSynthesisRequest,
    TTSSynthesisResult,
)
from nyx.tts.gpt_sovits import GPTSoVITSProvider, measure_wav_duration_ms
from nyx.tts.lifecycle import (
    BaseTTSLifecycleController,
    ContainerState,
    DisabledTTSLifecycleController,
    OpsBridgeTTSLifecycleController,
    TTSContainerTimeoutError,
    TTSContainerTransitioningError,
    TTSLifecycleDisabledError,
    TTSLifecycleError,
    TTSLifecycleSnapshot,
    TTSOpsBridgeUnavailableError,
    create_tts_lifecycle_controller,
)

__all__ = [
    "DEFAULT_AUDIO_CACHE_MAX_BYTES",
    "DEFAULT_AUDIO_CACHE_MAX_ITEMS",
    "DEFAULT_AUDIO_CACHE_TTL_SECONDS",
    "BaseTTSProvider",
    "CachedAudio",
    "DisabledTTSProvider",
    "FallbackTTSProvider",
    "GPTSoVITSProvider",
    "InMemoryAudioCache",
    "OpenAICompatTTSProvider",
    "TTSClient",
    "TTSFailureReason",
    "TTSHealthStatus",
    "TTSSynthesisRequest",
    "TTSSynthesisResult",
    "create_tts_provider",
    "measure_wav_duration_ms",
]
