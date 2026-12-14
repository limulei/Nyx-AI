"""OpenAI 相容多模態 LLM Provider（使用官方 openai SDK）。

支援自訂 `base_url`，一份程式碼即可相容 OpenAI、OpenRouter、DeepSeek、
以及本地端 LM Studio / Ollama 等 OpenAI-compatible 介面，同時支援標準
Function Calling 與串流工具呼叫拼裝。
對於不支援圖片或音訊的模型，會自動降級為清楚的文字提示，避免 API 回傳 400 錯誤。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

from openai import AsyncOpenAI

from nyx.llm.base import BaseLLMProvider, LLMProviderError
from nyx.llm.types import (
    ChatMessage,
    ContentPart,
    LLMGenerateOptions,
    StreamEvent,
    ToolCall,
    ToolSpec,
)
from nyx.llm.usage import UsageInfo, extract_openai_usage

# OpenAI Chat Completions `input_audio` 標準格式對應表
OPENAI_AUDIO_FORMAT_MAP: dict[str, str] = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
}


class OpenAICompatibleProvider(BaseLLMProvider):
    """通用的 OpenAI 相容非同步多模態 Provider。"""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        default_temperature: float = 0.7,
        supports_image: bool = True,
        supports_audio: bool = False,
        thinking_level: str | None = None,
        service_tier: str = "standard",
        client: Any | None = None,
    ) -> None:
        self._base_url: str = base_url.strip() or "https://api.openai.com/v1"
        self._model: str = model.strip() or "gpt-4o-mini"
        self._default_temperature: float = default_temperature
        self._supports_image: bool = supports_image
        self._supports_audio: bool = supports_audio
        cleaned_tl = (thinking_level or "").strip().lower()
        self._thinking_level: str | None = cleaned_tl or None
        cleaned_tier = (service_tier or "standard").strip().lower()
        self._service_tier: str = cleaned_tier if cleaned_tier in ("standard", "flex") else "standard"
        self._owns_client: bool = client is None
        if client is not None:
            self._client: Any = client
        else:
            client_kwargs: dict[str, Any] = {
                "api_key": api_key or "local-no-key",
                "base_url": self._base_url,
            }
            # Flex 彈性處理層延遲較高，放寬 HTTP 逾時至 600 秒
            if self._service_tier == "flex":
                client_kwargs["timeout"] = 600.0
            self._client = AsyncOpenAI(**client_kwargs)

    @property
    def provider_name(self) -> str:
        return "openai_compatible"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def service_tier(self) -> str:
        return self._service_tier

    def _convert_part(self, part: ContentPart) -> dict[str, Any]:
        """將內部 ContentPart 轉換為 OpenAI Chat Completions content block。

        若模型不支援圖片或音訊（或音訊容器格式不支援 `input_audio`），
        會自動安全降級為文字提示區塊。
        """
        if part.kind == "text":
            return {"type": "text", "text": part.text or ""}

        if part.kind == "image":
            if self._supports_image:
                return {
                    "type": "image_url",
                    "image_url": {"url": part.to_data_url()},
                }
            return {
                "type": "text",
                "text": (
                    f"[系統提示：使用者附帶了一張圖片（{part.mime_type}），"
                    "但目前所使用的模型不支援直接解析圖片，請自然告知對方並改以文字互動。]"
                ),
            }

        # part.kind == "audio"
        mime = (part.mime_type or "").lower()
        audio_format = OPENAI_AUDIO_FORMAT_MAP.get(mime)
        if self._supports_audio and audio_format is not None:
            return {
                "type": "input_audio",
                "input_audio": {
                    "data": part.to_base64(),
                    "format": audio_format,
                },
            }

        if self._supports_audio and audio_format is None:
            return {
                "type": "text",
                "text": (
                    f"[系統提示：使用者附帶了一段 {mime} 音訊，"
                    "但 OpenAI 相容介面僅支援 wav/mp3 音訊輸入，已自動略過音訊內容。]"
                ),
            }

        return {
            "type": "text",
            "text": (
                f"[系統提示：使用者附帶了一段音訊（{mime}），"
                "但目前所使用的模型不支援直接解析音訊，請自然告知對方並改以文字互動。]"
            ),
        }

    @staticmethod
    def _convert_tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
        """將通用 `ToolSpec` 轉為 OpenAI Chat Completions `tools` 格式。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters,
                },
            }
            for spec in tools
        ]

    @staticmethod
    def _parse_tool_arguments(raw_args: str) -> dict[str, Any]:
        """安全解析串流拼裝後的工具參數 JSON（格式異常時不崩潰，改以安全鍵回傳）。"""
        cleaned = raw_args.strip()
        if not cleaned:
            return {}
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            return {"_raw_arguments": cleaned}
        return parsed if isinstance(parsed, dict) else {"value": parsed}

    def build_messages(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
    ) -> list[dict[str, Any]]:
        """將內部訊息序列組裝為 OpenAI Chat Completions `messages` payload。"""
        payload: list[dict[str, Any]] = []

        if system_instruction and system_instruction.strip():
            payload.append(
                {
                    "role": "system",
                    "content": system_instruction.strip(),
                }
            )

        for msg in messages:
            if msg.role == "tool":
                tool_msg: dict[str, Any] = {
                    "role": "tool",
                    "tool_call_id": msg.tool_call_id or "",
                    "content": msg.text_content,
                }
                if msg.tool_name:
                    tool_msg["name"] = msg.tool_name
                payload.append(tool_msg)
                continue

            if msg.role == "assistant" and msg.tool_calls:
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": msg.text_content or None,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                            },
                        }
                        for tc in msg.tool_calls
                    ],
                }
                payload.append(assistant_msg)
                continue

            if not msg.has_multimodal:
                payload.append({"role": msg.role, "content": msg.text_content})
                continue

            blocks = [self._convert_part(part) for part in msg.parts]
            # 若所有區塊在降級後均為純文字，直接折疊成單一字串以確保相容純文字模型（如 DeepSeek / Ollama）
            if all(block.get("type") == "text" for block in blocks):
                merged_text = "\n".join(
                    str(block["text"]) for block in blocks if str(block.get("text", "")).strip()
                )
                payload.append({"role": msg.role, "content": merged_text})
            else:
                payload.append({"role": msg.role, "content": blocks})

        return payload

    def _build_create_kwargs(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
        stream: bool,
    ) -> dict[str, Any]:
        target_model = (options.model if options and options.model else self._model).strip()
        temperature = (
            options.temperature
            if options and options.temperature is not None
            else self._default_temperature
        )
        kwargs: dict[str, Any] = {
            "model": target_model,
            "messages": self.build_messages(messages, system_instruction=system_instruction),
            "temperature": temperature,
            "stream": stream,
        }
        if stream:
            kwargs["stream_options"] = {"include_usage": True}
        if options and options.max_output_tokens is not None:
            kwargs["max_tokens"] = options.max_output_tokens
        if options and options.tools:
            kwargs["tools"] = self._convert_tools(options.tools)

        # OpenAI 相容端點思考程度映射：優先採用槽位層級 options.thinking_level；
        # default 不傳送 reasoning_effort（避免不相容端點報 400）
        effective_tl = (
            options.thinking_level.strip().lower()
            if options and options.thinking_level and options.thinking_level.strip()
            else self._thinking_level
        )
        if effective_tl and effective_tl != "default":
            if effective_tl == "off":
                kwargs["reasoning_effort"] = "none"
            elif effective_tl in ("low", "medium", "high"):
                kwargs["reasoning_effort"] = effective_tl

        # Flex 處理層級：僅在設定為 flex 時傳送 service_tier="flex"；
        # standard 絕不附帶此參數，避免 Groq / DeepSeek / LM Studio 等相容端點回傳 400
        if self._service_tier == "flex":
            kwargs["service_tier"] = "flex"
        return kwargs

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        """非串流呼叫 OpenAI 相容端點取得完整回覆。"""
        text, _ = await self.generate_with_usage(
            messages,
            system_instruction=system_instruction,
            options=options,
        )
        return text

    async def generate_with_usage(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> tuple[str, UsageInfo | None]:
        """非串流呼叫 OpenAI 相容端點，同時回傳文字與 Token 統計。"""
        kwargs = self._build_create_kwargs(
            messages,
            system_instruction=system_instruction,
            options=options,
            stream=False,
        )
        try:
            response = await self._client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise LLMProviderError(f"OpenAI 相容 API 呼叫失敗：{exc}") from exc

        usage = extract_openai_usage(response)
        choices = getattr(response, "choices", None) or []
        if not choices:
            return "", usage
        message = getattr(choices[0], "message", None)
        return str(getattr(message, "content", None) or ""), usage

    async def aclose(self) -> None:
        """安全關閉自建的 AsyncOpenAI 連線池。"""
        if not self._owns_client or self._client is None:
            return
        close_fn = getattr(self._client, "close", None)
        if callable(close_fn):
            try:
                res = close_fn()
                if hasattr(res, "__await__"):
                    await res
            except Exception:
                pass

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """串流呼叫 OpenAI 相容端點，即時產出文字 delta 並於串流尾段彙整工具呼叫。"""
        kwargs = self._build_create_kwargs(
            messages,
            system_instruction=system_instruction,
            options=options,
            stream=True,
        )
        try:
            response_stream = await self._client.chat.completions.create(**kwargs)
            # 依 OpenAI 串流規格以 index 收集跨 chunk 切分的 tool_calls
            pending_calls: dict[int, dict[str, Any]] = {}
            last_usage: UsageInfo | None = None

            async for chunk in response_stream:
                chunk_usage = extract_openai_usage(chunk)
                if chunk_usage is not None:
                    last_usage = chunk_usage

                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue

                content = getattr(delta, "content", None)
                if content:
                    yield StreamEvent.text_delta(str(content))

                tc_deltas = getattr(delta, "tool_calls", None) or []
                for tc_delta in tc_deltas:
                    idx = int(getattr(tc_delta, "index", 0) or 0)
                    bucket = pending_calls.setdefault(
                        idx,
                        {"id": "", "name": "", "arguments": []},
                    )
                    tc_id = getattr(tc_delta, "id", None)
                    if tc_id:
                        bucket["id"] = str(tc_id)
                    fn = getattr(tc_delta, "function", None)
                    if fn is not None:
                        fn_name = getattr(fn, "name", None)
                        if fn_name:
                            bucket["name"] += str(fn_name)
                        fn_args = getattr(fn, "arguments", None)
                        if fn_args:
                            bucket["arguments"].append(str(fn_args))

            for idx in sorted(pending_calls):
                bucket = pending_calls[idx]
                raw_args_str = "".join(bucket["arguments"])
                call_id = bucket["id"] or f"openai_call_{idx + 1}"
                tool_call = ToolCall(
                    id=call_id,
                    name=bucket["name"],
                    arguments=self._parse_tool_arguments(raw_args_str),
                )
                yield StreamEvent.from_tool_call(tool_call)

            if last_usage is not None:
                yield StreamEvent.from_usage(last_usage)
        except Exception as exc:
            raise LLMProviderError(f"OpenAI 相容串流 API 呼叫失敗：{exc}") from exc

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        """串流呼叫 OpenAI 相容端點並逐步產出純文字 delta（向下相容介面）。"""
        async for event in self.stream_events(
            messages,
            system_instruction=system_instruction,
            options=options,
        ):
            if event.kind == "text_delta" and event.text:
                yield event.text
