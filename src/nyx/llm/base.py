"""通用 LLM Provider 抽象介面定義。

透過抽象基底類別解耦底層供應商（Gemini / OpenAI 相容服務），
讓上層對話服務與測試可無縫抽換實作，並支援結構化串流與 Tool Calling。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence

from nyx.llm.types import ChatMessage, LLMGenerateOptions, StreamEvent
from nyx.llm.usage import UsageInfo


class LLMProviderError(RuntimeError):
    """LLM 供應商設定錯誤、缺少金鑰或 API 呼叫失敗時拋出。"""


class BaseLLMProvider(ABC):
    """所有多模態 LLM 適配器必須實作的統一非同步介面。"""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """回傳供應商識別名稱（例如 gemini、openai_compatible）。"""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """回傳目前預設使用的模型名稱。"""

    @property
    def service_tier(self) -> str:
        """回傳目前處理層級（standard 或 flex；預設 standard）。"""
        return "standard"

    @abstractmethod
    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        """一次性取得完整回覆文字。

        Args:
            messages: 對話訊息序列（支援多模態 ContentPart 與工具訊息）。
            system_instruction: 置頂靜態系統指令（利於各家 Prompt Caching）。
            options: 單次呼叫的溫度、token 上限、工具清單或模型覆寫參數。

        Returns:
            模型回覆的完整字串。
        """

    @abstractmethod
    def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        """以非同步串流方式逐步產出模型回覆的純文字片段（delta）。"""

    async def generate_with_usage(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> tuple[str, UsageInfo | None]:
        """非串流取得回覆文字與可選的 Token 用量統計（預設向下相容 `generate()`）。"""
        text = await self.generate(
            messages,
            system_instruction=system_instruction,
            options=options,
        )
        return text, None

    async def aclose(self) -> None:
        """釋放底層 HTTP 連線資源（預設無操作，由持有連線池的子類覆寫）。"""
        return None

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """以非同步結構化事件串流產出文字片段與工具呼叫請求。

        預設實作直接轉呼叫 `stream()` 並包裝為 `text_delta`，確保所有既有或測試用
        `BaseLLMProvider` 子類無須改寫即可相容；支援原生 Function Calling 的 Provider
        則覆寫此方法以同時產出 `text_delta` 與 `tool_call` 事件。
        """
        async for delta in self.stream(
            messages,
            system_instruction=system_instruction,
            options=options,
        ):
            if delta:
                yield StreamEvent.text_delta(delta)
