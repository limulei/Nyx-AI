"""LLM Provider 工廠模組。

依據 `Settings.llm_provider` 動態建立對應的 `BaseLLMProvider` 實例，
達成透過 `.env` 一鍵切換 Gemini 或 OpenAI 相容服務（含本地 Ollama / LM Studio）。
"""

from __future__ import annotations

from urllib.parse import urlparse

from nyx.config import Settings
from nyx.llm.base import BaseLLMProvider, LLMProviderError
from nyx.llm.gemini import GeminiProvider
from nyx.llm.openai_compat import OpenAICompatibleProvider

LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})


def _is_local_base_url(base_url: str) -> bool:
    """判斷自訂 BASE_URL 是否指向本機服務（如 Ollama、LM Studio）。"""
    parsed = urlparse(base_url.strip())
    host = (parsed.hostname or "").lower()
    return host in LOCAL_HOSTS


def create_llm_provider(settings: Settings) -> BaseLLMProvider:
    """依系統設定建立對應的 LLM Provider 實例。

    Raises:
        LLMProviderError: 當供應商設定無效或遠端服務缺少必要 API 金鑰時拋出。
    """
    if settings.llm_provider == "gemini":
        if not settings.gemini_api_key.strip():
            raise LLMProviderError(
                "目前 LLM_PROVIDER=gemini，但尚未設定 GEMINI_API_KEY（請檢查 .env.secrets）"
            )
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            default_temperature=settings.llm_temperature,
            thinking_budget=settings.gemini_thinking_budget,
            thinking_level=settings.gemini_thinking_level,
        )

    if settings.llm_provider == "openai_compatible":
        api_key = settings.openai_api_key.strip()
        if not api_key and not _is_local_base_url(settings.openai_base_url):
            raise LLMProviderError(
                "目前 LLM_PROVIDER=openai_compatible 且指向遠端端點，"
                "請先於 .env.secrets 填入 OPENAI_API_KEY"
            )
        return OpenAICompatibleProvider(
            api_key=api_key or "local-no-key",
            base_url=settings.openai_base_url,
            model=settings.openai_model,
            default_temperature=settings.llm_temperature,
            supports_image=settings.openai_supports_image,
            supports_audio=settings.openai_supports_audio,
        )

    raise LLMProviderError(f"不支援的 LLM_PROVIDER 設定：{settings.llm_provider}")


def create_background_llm_provider(settings: Settings) -> BaseLLMProvider:
    """建立背景任務（滾動摘要／萃取／日記）專用 Provider。

    支援透過 `.env` 的 `GEMINI_BG_MODEL` 或 `OPENAI_BG_MODEL` 獨立指定更便宜輕量的模型
    （例如 Flash-Lite 級別），並對 Gemini 背景實例預設強制設定 `thinking_budget=0`、清除思考等級覆寫。
    """
    if settings.llm_provider == "gemini":
        if not settings.gemini_api_key.strip():
            raise LLMProviderError(
                "目前 LLM_PROVIDER=gemini，但尚未設定 GEMINI_API_KEY（請檢查 .env.secrets）"
            )
        bg_model = settings.gemini_bg_model.strip() or settings.gemini_model
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            model=bg_model,
            default_temperature=0.2,
            thinking_budget=0,
            thinking_level=None,
            fallback_model=settings.gemini_model,
        )

    if settings.llm_provider == "openai_compatible":
        api_key = settings.openai_api_key.strip()
        if not api_key and not _is_local_base_url(settings.openai_base_url):
            raise LLMProviderError(
                "目前 LLM_PROVIDER=openai_compatible 且指向遠端端點，"
                "請先於 .env.secrets 填入 OPENAI_API_KEY"
            )
        bg_model = settings.openai_bg_model.strip() or settings.openai_model
        return OpenAICompatibleProvider(
            api_key=api_key or "local-no-key",
            base_url=settings.openai_base_url,
            model=bg_model,
            default_temperature=0.2,
            supports_image=False,
            supports_audio=False,
        )

    raise LLMProviderError(f"不支援的 LLM_PROVIDER 設定：{settings.llm_provider}")
