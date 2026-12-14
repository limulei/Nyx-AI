"""Google Gemini 多模態 LLM Provider（使用官方 google-genai SDK）。

原生支援文字、圖片、音訊輸入與 Function Calling，並將靜態角色設定與核心記憶放置於
`GenerateContentConfig.system_instruction`，以利 Gemini Prompt Caching。
同時於多輪 Tool Calling 中完整透傳 `raw_metadata`（包含 Gemini 3+ 思考模式所需的
`thought_signature` 與原生 `Part`），避免 API 報錯。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from typing import Any

from google import genai
from google.genai import types

from nyx.llm.base import BaseLLMProvider, LLMProviderError
from nyx.llm.http_ipv4 import (
    build_gemini_http_options,
    is_gemini_not_found_error,
    is_transient_network_error,
    normalize_gemini_model_name,
    supports_gemini_thinking_config,
)
from nyx.llm.types import (
    ChatMessage,
    ContentPart,
    LLMGenerateOptions,
    StreamEvent,
    ToolCall,
    ToolSpec,
)
from nyx.llm.usage import UsageInfo, extract_gemini_usage

logger = logging.getLogger(__name__)
_SYNTHETIC_CALL_ID_PREFIX = "gemini_call_"


class GeminiProvider(BaseLLMProvider):
    """基於官方 `google-genai` 非同步客戶端的 Gemini 多模態適配器。

    注意：`genai.Client` 僅於初始化時建立一次並重複使用於所有對話輪次，
    以複用底層 HTTP 連線池並降低首字延遲。
    """

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.8-flash",
        default_temperature: float = 0.7,
        thinking_budget: int | None = 0,
        thinking_level: str | None = None,
        service_tier: str = "standard",
        fallback_model: str | None = None,
        client: Any | None = None,
    ) -> None:
        if client is None and not api_key.strip():
            raise LLMProviderError("未設定 GEMINI_API_KEY，請先於 .env.secrets 檔案填入有效金鑰")

        self._model: str = normalize_gemini_model_name(model, "gemini-3.8-flash")
        normalized_fallback = (
            normalize_gemini_model_name(fallback_model, "")
            if fallback_model and fallback_model.strip()
            else ""
        )
        self._fallback_model: str | None = (
            normalized_fallback if normalized_fallback and normalized_fallback != self._model else None
        )
        self._default_temperature: float = default_temperature
        self._thinking_budget: int | None = thinking_budget
        self._thinking_level: str | None = (
            thinking_level.strip().lower() if thinking_level and thinking_level.strip() else None
        )
        cleaned_tier = (service_tier or "standard").strip().lower()
        self._service_tier: str = cleaned_tier if cleaned_tier in ("standard", "flex") else "standard"
        # 僅建立一次 Client 實例，並強制走 IPv4 避免無 IPv6 網路環境下連線逾時或異常
        # Flex 彈性處理層延遲較高，放寬底層 HTTP 逾時至 600 秒
        http_options = (
            build_gemini_http_options(timeout_ms=600_000, retries=1)
            if self._service_tier == "flex"
            else build_gemini_http_options()
        )
        self._owns_client: bool = client is None
        self._client: Any = (
            client
            if client is not None
            else genai.Client(api_key=api_key, http_options=http_options)
        )

    def _build_thinking_config(
        self,
        target_model: str,
        *,
        override_thinking_budget: int | None = None,
        override_thinking_level: str | None = None,
    ) -> types.ThinkingConfig | None:
        """依設定與目標模型版本組裝 ThinkingConfig，降低日常對話與背景任務的內部思考耗時。

        優先序：
        1. 呼叫端顯式傳入 `override_thinking_budget`（例如背景管線強制 `thinking_budget=0`）
        2. 槽位路由層級 `override_thinking_level`（`off`/`low`/`medium`/`high`/`default`）
        3. 實例層級 `self._thinking_level` / 舊版 `self._thinking_budget`
        """
        if not supports_gemini_thinking_config(target_model):
            return None

        lower_model = target_model.strip().lower()
        is_v25 = lower_model.startswith("gemini-2.5")
        is_v3_plus = not is_v25  # 3.x / 4.x 及以上系列採用 ThinkingLevel

        # 1. 最高優先序：呼叫端顯式傳入 thinking_budget（保留既有背景管線 thinking_budget=0 向下相容）
        # 注意：僅 flash-lite 系列支援 ThinkingLevel.MINIMAL；gemini-3.8 / gemini-4 等不支援 MINIMAL，一律降級為 LOW
        if override_thinking_budget is not None:
            if override_thinking_budget == 0 and is_v3_plus:
                level = (
                    types.ThinkingLevel.MINIMAL
                    if "flash-lite" in lower_model
                    else types.ThinkingLevel.LOW
                )
                return types.ThinkingConfig(
                    thinking_level=level,
                    include_thoughts=False,
                )
            return types.ThinkingConfig(
                thinking_budget=override_thinking_budget,
                include_thoughts=False,
            )

        # 2. 次優先序：槽位路由 thinking_level，若未指定或為 default 則退回實例 self._thinking_level
        slot_level = (
            override_thinking_level.strip().lower()
            if override_thinking_level and override_thinking_level.strip()
            else None
        )
        effective_level = (
            slot_level
            if (slot_level is not None and slot_level != "default")
            else self._thinking_level
        )
        if effective_level is not None:
            if effective_level == "default":
                return None
            if effective_level == "off":
                if is_v25:
                    return types.ThinkingConfig(
                        thinking_budget=0,
                        include_thoughts=False,
                    )
                off_level = (
                    types.ThinkingLevel.MINIMAL
                    if "flash-lite" in lower_model
                    else types.ThinkingLevel.LOW
                )
                return types.ThinkingConfig(
                    thinking_level=off_level,
                    include_thoughts=False,
                )

            if is_v25:
                v25_budget_map: dict[str, int] = {
                    "minimal": 0,
                    "low": 1024,
                    "medium": 4096,
                    "high": 8192,
                }
                resolved_budget = v25_budget_map.get(effective_level)
                if resolved_budget is None:
                    raise LLMProviderError(
                        f"不支援的 GEMINI_THINKING_LEVEL：'{effective_level}'（僅支援 default/off/minimal/low/medium/high）"
                    )
                return types.ThinkingConfig(
                    thinking_budget=resolved_budget,
                    include_thoughts=False,
                )

            level_map: dict[str, types.ThinkingLevel] = {
                "minimal": types.ThinkingLevel.MINIMAL,
                "low": types.ThinkingLevel.LOW,
                "medium": types.ThinkingLevel.MEDIUM,
                "high": types.ThinkingLevel.HIGH,
            }
            resolved_level = level_map.get(effective_level)
            if resolved_level is None:
                raise LLMProviderError(
                    f"不支援的 GEMINI_THINKING_LEVEL：'{effective_level}'（僅支援 default/off/minimal/low/medium/high）"
                )
            return types.ThinkingConfig(
                thinking_level=resolved_level,
                include_thoughts=False,
            )

        # 3. 向下相容：舊有 thinking_budget 欄位設定
        if self._thinking_budget is not None:
            if self._thinking_budget == 0 and is_v3_plus:
                level = (
                    types.ThinkingLevel.MINIMAL
                    if "flash-lite" in lower_model
                    else types.ThinkingLevel.LOW
                )
                return types.ThinkingConfig(
                    thinking_level=level,
                    include_thoughts=False,
                )
            return types.ThinkingConfig(
                thinking_budget=self._thinking_budget,
                include_thoughts=False,
            )

        return None

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def service_tier(self) -> str:
        return self._service_tier

    @staticmethod
    def _convert_part(part: ContentPart) -> types.Part:
        """將內部 ContentPart 轉為 google-genai 原生 Part（支援圖/音訊 bytes）。"""
        if part.kind == "text":
            return types.Part.from_text(text=part.text or "")
        assert part.mime_type is not None
        return types.Part.from_bytes(
            data=part.read_bytes(),
            mime_type=part.mime_type,
        )

    @staticmethod
    def _convert_tools(tools: Sequence[ToolSpec]) -> list[types.Tool]:
        """將通用 `ToolSpec` 轉為 Gemini `FunctionDeclaration` 工具清單。"""
        declarations = [
            types.FunctionDeclaration(
                name=spec.name,
                description=spec.description,
                parameters_json_schema=spec.parameters,
            )
            for spec in tools
        ]
        return [types.Tool(function_declarations=declarations)]

    @staticmethod
    def _convert_tool_call_to_parts(call: ToolCall) -> list[types.Part]:
        """將 `ToolCall` 還原為 Gemini 原生 `Part` 序列，完整保留 `thought_signature`。"""
        restored: list[types.Part] = []

        # 若該工具呼叫前有伴隨的思考或簽章 Part，按原順序還原
        preceding = call.raw_metadata.get("gemini_preceding_parts")
        if isinstance(preceding, (list, tuple)):
            for item in preceding:
                if isinstance(item, types.Part):
                    restored.append(item)

        # 優先原樣回傳 SDK 產出的原生 Part（自動包含 thought_signature 與所有中繼欄位）
        native_part = call.raw_metadata.get("gemini_part")
        if isinstance(native_part, types.Part):
            restored.append(native_part)
            return restored

        fc_kwargs: dict[str, Any] = {
            "name": call.name,
            "args": dict(call.arguments),
        }
        if call.id and not call.id.startswith(_SYNTHETIC_CALL_ID_PREFIX):
            fc_kwargs["id"] = call.id

        part_kwargs: dict[str, Any] = {
            "function_call": types.FunctionCall(**fc_kwargs),
        }
        thought_sig = call.raw_metadata.get("thought_signature")
        if thought_sig is not None:
            part_kwargs["thought_signature"] = thought_sig

        restored.append(types.Part(**part_kwargs))
        return restored

    @staticmethod
    def _convert_tool_result_part(msg: ChatMessage) -> types.Part:
        """將 `role='tool'` 訊息轉為 Gemini `FunctionResponse` Part。

        注意：若 `tool_call_id` 為內部合成 ID（`gemini_call_*`，代表原始 FunctionCall 無原生 id），
        則不可帶入 `FunctionResponse.id`，否則 Gemini API 會回傳 400 BadRequest。
        """
        fr_kwargs: dict[str, Any] = {
            "name": msg.tool_name or "tool",
            "response": {"result": msg.text_content},
        }
        if msg.tool_call_id and not msg.tool_call_id.startswith(_SYNTHETIC_CALL_ID_PREFIX):
            fr_kwargs["id"] = msg.tool_call_id
        return types.Part(function_response=types.FunctionResponse(**fr_kwargs))

    def build_request_params(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> tuple[str, list[types.Content], types.GenerateContentConfig]:
        """組裝 Gemini SDK 呼叫參數。

        - 開頭的 `system_instruction` 與置頂 `system` 訊息會合併進 `config.system_instruction`。
        - 對話中段出現的 `system` 訊息（如最新訊息前的防 OOC 提醒）會保留在原位置，
          以 `user` 角色文字片段注入，避免破壞頂部靜態前綴的 Prompt Caching。
        - 多輪 Tool Calling 中，若 `assistant` 訊息帶有 `raw_metadata`（如 `gemini_parts` 或
          `thought_signature`），會原樣帶回給 Gemini，防止思考模型回傳 400 錯誤。
        - 連續多個 `tool` 訊息（平行工具呼叫結果）會自動合併為同一則 `user` Content。
        """
        target_model = (options.model if options and options.model else self._model).strip()
        temperature = (
            options.temperature
            if options and options.temperature is not None
            else self._default_temperature
        )

        system_blocks: list[str] = []
        if system_instruction and system_instruction.strip():
            system_blocks.append(system_instruction.strip())

        contents: list[types.Content] = []
        seen_conversation_turn = False
        pending_tool_response_parts: list[types.Part] = []

        def _flush_tool_responses() -> None:
            if pending_tool_response_parts:
                contents.append(
                    types.Content(
                        role="user",
                        parts=list(pending_tool_response_parts),
                    )
                )
                pending_tool_response_parts.clear()

        for msg in messages:
            if msg.role == "tool":
                seen_conversation_turn = True
                pending_tool_response_parts.append(self._convert_tool_result_part(msg))
                continue

            _flush_tool_responses()

            if msg.role == "system":
                sys_text = msg.text_content.strip()
                if not sys_text:
                    continue
                if not seen_conversation_turn:
                    system_blocks.append(sys_text)
                else:
                    # 保留在對話中後段的系統提醒（如防 OOC 提示），不更動頂部靜態前綴
                    contents.append(
                        types.Content(
                            role="user",
                            parts=[types.Part.from_text(text=sys_text)],
                        )
                    )
                continue

            seen_conversation_turn = True
            gemini_role = "model" if msg.role == "assistant" else "user"

            # 若為帶工具呼叫的 assistant 輪次，優先還原完整原生 parts（保留 thought_signature）
            if msg.role == "assistant" and msg.tool_calls:
                raw_turn_parts = msg.raw_metadata.get("gemini_parts")
                if isinstance(raw_turn_parts, (list, tuple)) and raw_turn_parts:
                    sdk_parts = [p for p in raw_turn_parts if isinstance(p, types.Part)]
                else:
                    sdk_parts = [self._convert_part(part) for part in msg.parts]
                    for call in msg.tool_calls:
                        sdk_parts.extend(self._convert_tool_call_to_parts(call))
                if not sdk_parts:
                    sdk_parts = [types.Part.from_text(text="")]
                contents.append(types.Content(role=gemini_role, parts=sdk_parts))
                continue

            sdk_parts = [self._convert_part(part) for part in msg.parts]
            if not sdk_parts:
                sdk_parts = [types.Part.from_text(text="")]
            contents.append(types.Content(role=gemini_role, parts=sdk_parts))

        _flush_tool_responses()

        config_kwargs: dict[str, Any] = {"temperature": temperature}
        if system_blocks:
            config_kwargs["system_instruction"] = "\n\n".join(system_blocks)
        if options and options.max_output_tokens is not None:
            config_kwargs["max_output_tokens"] = options.max_output_tokens
        if options and options.tools:
            config_kwargs["tools"] = self._convert_tools(options.tools)

        override_budget = options.thinking_budget if options is not None else None
        override_level = options.thinking_level if options is not None else None
        thinking_config = self._build_thinking_config(
            target_model,
            override_thinking_budget=override_budget,
            override_thinking_level=override_level,
        )
        if thinking_config is not None:
            config_kwargs["thinking_config"] = thinking_config

        # Flex 處理層級：僅在設定為 flex 時傳送 service_tier="flex"；standard 走預設不額外附帶
        if self._service_tier == "flex":
            config_kwargs["service_tier"] = "flex"

        return target_model, contents, types.GenerateContentConfig(**config_kwargs)

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        """非串流呼叫 Gemini 取得完整文字回覆（內建 404 模型回退與短暫網路抖動重試）。"""
        model, contents, config = self.build_request_params(
            messages,
            system_instruction=system_instruction,
            options=options,
        )
        try:
            response = await self._client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            # 若設定了 fallback_model 且主模型回傳 404 NotFound，自動切換並重試一次
            if (
                is_gemini_not_found_error(exc)
                and self._fallback_model
                and model != self._fallback_model
                and (options is None or not options.model)
            ):
                logger.warning(
                    "Gemini 模型 '%s' 回傳 404 NotFound，自動回退至 '%s' 並記憶本次切換",
                    model,
                    self._fallback_model,
                )
                self._model = self._fallback_model
                self._fallback_model = None
                fb_model, fb_contents, fb_config = self.build_request_params(
                    messages,
                    system_instruction=system_instruction,
                    options=options,
                )
                try:
                    response = await self._client.aio.models.generate_content(
                        model=fb_model,
                        contents=fb_contents,
                        config=fb_config,
                    )
                except Exception as retry_exc:
                    raise LLMProviderError(f"Gemini API 呼叫失敗：{retry_exc}") from retry_exc
            elif is_transient_network_error(exc):
                await asyncio.sleep(0.5)
                try:
                    response = await self._client.aio.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                except Exception as retry_exc:
                    raise LLMProviderError(f"Gemini API 呼叫失敗：{retry_exc}") from retry_exc
            else:
                raise LLMProviderError(f"Gemini API 呼叫失敗：{exc}") from exc

        return str(getattr(response, "text", None) or "")

    async def generate_with_usage(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> tuple[str, UsageInfo | None]:
        """非串流呼叫 Gemini 並同時回傳文字與 `usage_metadata` 統計。"""
        model, contents, config = self.build_request_params(
            messages,
            system_instruction=system_instruction,
            options=options,
        )
        try:
            response = await self._client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            if (
                is_gemini_not_found_error(exc)
                and self._fallback_model
                and model != self._fallback_model
                and (options is None or not options.model)
            ):
                logger.warning(
                    "Gemini 模型 '%s' 回傳 404 NotFound，自動回退至 '%s' 並記憶本次切換",
                    model,
                    self._fallback_model,
                )
                self._model = self._fallback_model
                self._fallback_model = None
                fb_model, fb_contents, fb_config = self.build_request_params(
                    messages,
                    system_instruction=system_instruction,
                    options=options,
                )
                try:
                    response = await self._client.aio.models.generate_content(
                        model=fb_model,
                        contents=fb_contents,
                        config=fb_config,
                    )
                except Exception as retry_exc:
                    raise LLMProviderError(f"Gemini API 呼叫失敗：{retry_exc}") from retry_exc
            elif is_transient_network_error(exc):
                await asyncio.sleep(0.5)
                try:
                    response = await self._client.aio.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                except Exception as retry_exc:
                    raise LLMProviderError(f"Gemini API 呼叫失敗：{retry_exc}") from retry_exc
            else:
                raise LLMProviderError(f"Gemini API 呼叫失敗：{exc}") from exc

        text = str(getattr(response, "text", None) or "")
        usage = extract_gemini_usage(response)
        return text, usage

    async def aclose(self) -> None:
        """安全關閉自建的 google-genai 連線池。"""
        if not self._owns_client or self._client is None:
            return
        aio_client = getattr(self._client, "aio", None)
        close_aio = getattr(aio_client, "aclose", None)
        if callable(close_aio):
            try:
                await close_aio()
            except Exception:
                pass
        close_sync = getattr(self._client, "close", None)
        if callable(close_sync):
            try:
                close_sync()
            except Exception:
                pass

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """串流呼叫 Gemini 並逐步產出結構化事件（文字 delta 與工具呼叫）。

        安全檢查 `candidates[0].content.parts`，避免直接讀取 `chunk.text` 在含
        `function_call` 時拋出例外，同時將 `thought_signature` 與原生 `Part`
        寫入 `raw_metadata` 供下一輪原樣帶回。
        """
        model, contents, config = self.build_request_params(
            messages,
            system_instruction=system_instruction,
            options=options,
        )
        try:
            try:
                response_stream = await self._client.aio.models.generate_content_stream(
                    model=model,
                    contents=contents,
                    config=config,
                )
            except Exception as open_exc:
                if (
                    is_gemini_not_found_error(open_exc)
                    and self._fallback_model
                    and model != self._fallback_model
                    and (options is None or not options.model)
                ):
                    logger.warning(
                        "Gemini 串流模型 '%s' 回傳 404 NotFound，自動回退至 '%s'",
                        model,
                        self._fallback_model,
                    )
                    self._model = self._fallback_model
                    self._fallback_model = None
                    model, contents, config = self.build_request_params(
                        messages,
                        system_instruction=system_instruction,
                        options=options,
                    )
                    response_stream = await self._client.aio.models.generate_content_stream(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                elif is_transient_network_error(open_exc):
                    await asyncio.sleep(0.5)
                    response_stream = await self._client.aio.models.generate_content_stream(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                else:
                    raise
            call_counter = 0
            preceding_parts: list[Any] = []
            last_usage: UsageInfo | None = None

            async for chunk in response_stream:
                chunk_usage = extract_gemini_usage(chunk)
                if chunk_usage is not None:
                    last_usage = chunk_usage

                candidates = getattr(chunk, "candidates", None)
                parts = None
                if candidates:
                    first_cand = candidates[0]
                    content = getattr(first_cand, "content", None)
                    parts = getattr(content, "parts", None)

                if parts:
                    for part in parts:
                        is_thought = bool(getattr(part, "thought", False))
                        thought_sig = getattr(part, "thought_signature", None)
                        fc = getattr(part, "function_call", None)

                        if fc is not None:
                            call_counter += 1
                            fc_id = str(getattr(fc, "id", None) or f"gemini_call_{call_counter}")
                            fc_name = str(getattr(fc, "name", "") or "")
                            raw_args = getattr(fc, "args", None)
                            fc_args = dict(raw_args) if isinstance(raw_args, dict) else {}

                            raw_meta: dict[str, Any] = {}
                            if isinstance(part, types.Part):
                                raw_meta["gemini_part"] = part
                            if thought_sig is not None:
                                raw_meta["thought_signature"] = thought_sig
                            if preceding_parts:
                                raw_meta["gemini_preceding_parts"] = list(preceding_parts)
                                preceding_parts.clear()

                            tool_call = ToolCall(
                                id=fc_id,
                                name=fc_name,
                                arguments=fc_args,
                                raw_metadata=raw_meta,
                            )
                            yield StreamEvent.from_tool_call(tool_call, raw_metadata=raw_meta)
                            continue

                        if is_thought:
                            # 內部思考內容不輸出給使用者，但保留其 Part（含簽章）以防後續接工具呼叫
                            if isinstance(part, types.Part):
                                preceding_parts.append(part)
                            continue

                        part_text = getattr(part, "text", None)
                        if part_text:
                            if thought_sig is not None and isinstance(part, types.Part):
                                preceding_parts.append(part)
                            yield StreamEvent.text_delta(
                                str(part_text),
                                raw_metadata=(
                                    {"thought_signature": thought_sig}
                                    if thought_sig is not None
                                    else None
                                ),
                            )
                    continue

                # 相容僅提供 `function_calls` 或 `text` 屬性的簡化 Mock chunk
                chunk_fcs = getattr(chunk, "function_calls", None)
                if chunk_fcs:
                    for fc in chunk_fcs:
                        call_counter += 1
                        fc_id = str(getattr(fc, "id", None) or f"gemini_call_{call_counter}")
                        fc_name = str(getattr(fc, "name", "") or "")
                        raw_args = getattr(fc, "args", None)
                        fc_args = dict(raw_args) if isinstance(raw_args, dict) else {}
                        yield StreamEvent.from_tool_call(
                            ToolCall(id=fc_id, name=fc_name, arguments=fc_args)
                        )
                    continue

                try:
                    delta = getattr(chunk, "text", None)
                except ValueError:
                    delta = None
                if delta:
                    yield StreamEvent.text_delta(str(delta))

            if last_usage is not None:
                yield StreamEvent.from_usage(last_usage)
        except Exception as exc:
            raise LLMProviderError(f"Gemini 串流 API 呼叫失敗：{exc}") from exc

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        """串流呼叫 Gemini 並逐步產出純文字 delta（向下相容介面）。"""
        async for event in self.stream_events(
            messages,
            system_instruction=system_instruction,
            options=options,
        ):
            if event.kind == "text_delta" and event.text:
                yield event.text
