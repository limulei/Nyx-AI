"""Milestone A0（Step 0）單元與整合測試：Agent 基礎設施（Tool Calling、raw_metadata、ToolRegistry、Tool Loop 與 WebSocket 事件）。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
from google.genai import types

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import ChatService
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    GeminiProvider,
    LLMGenerateOptions,
    OpenAICompatibleProvider,
    StreamEvent,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from nyx.memory import Database, MediaStore, SessionStore
from nyx.tools import ToolContext, ToolDefinition, ToolRegistry, ToolStatusEvent
from nyx.web import create_app


# =============================================================================
# 1. GeminiProvider Tool Calling 與 raw_metadata（thought_signature）透傳測試
# =============================================================================


async def test_gemini_provider_tool_calling_and_thought_signature_roundtrip() -> None:
    """驗證 Gemini 串流安全提取 function_call、過濾內部 thought，並於下一輪完整透傳 thought_signature。"""
    recorded_calls: list[dict[str, Any]] = []

    thought_part = types.Part(
        text="先查詢 NAS 溫度再回答",
        thought=True,
        thought_signature=b"sig-thought-001",
    )
    fc_part_1 = types.Part(
        function_call=types.FunctionCall(
            id="call-nas-1",
            name="get_nas_health",
            args={"include_temps": True},
        ),
        thought_signature=b"sig-fc-001",
    )
    fc_part_2 = types.Part(
        function_call=types.FunctionCall(
            id="call-docker-2",
            name="get_docker_status",
            args={"only_unhealthy": False},
        ),
        thought_signature=b"sig-fc-002",
    )

    class _ChunkOnlyFunctionCall:
        """模擬官方 SDK 含 function_call 的 chunk：直接存取 .text 會拋 ValueError。"""

        def __init__(self, parts: list[types.Part]) -> None:
            self.candidates = [SimpleNamespace(content=SimpleNamespace(parts=parts))]

        @property
        def text(self) -> str:
            raise ValueError("Cannot access .text on a function_call chunk")

    async def fake_generate_content_stream(**kwargs: Any) -> AsyncIterator[Any]:
        recorded_calls.append(kwargs)

        async def _gen() -> AsyncIterator[Any]:
            yield _ChunkOnlyFunctionCall([thought_part, fc_part_1])
            yield _ChunkOnlyFunctionCall([fc_part_2])

        return _gen()

    fake_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(
                generate_content_stream=fake_generate_content_stream,
            )
        )
    )
    provider = GeminiProvider(api_key="fake-key", model="gemini-3.8-flash", client=fake_client)

    specs = (
        ToolSpec(
            name="get_nas_health",
            description="讀取 NAS 系統健康狀態",
            parameters={
                "type": "object",
                "properties": {"include_temps": {"type": "boolean"}},
            },
        ),
        ToolSpec(
            name="get_docker_status",
            description="讀取 Docker 容器運作狀態",
        ),
    )

    events = [
        ev
        async for ev in provider.stream_events(
            [ChatMessage.text("user", "NAS 現在狀況如何？")],
            system_instruction="固定黑曜前綴",
            options=LLMGenerateOptions(tools=specs),
        )
    ]

    # 內部 thought 不可當作可見文字輸出給使用者，只應產出兩筆 tool_call 事件
    assert [e.kind for e in events] == ["tool_call", "tool_call"]
    assert all(e.tool_call is not None for e in events)
    tc1 = events[0].tool_call
    tc2 = events[1].tool_call
    assert tc1 is not None and tc2 is not None
    assert tc1.name == "get_nas_health"
    assert tc1.arguments == {"include_temps": True}
    assert tc1.raw_metadata["thought_signature"] == b"sig-fc-001"
    assert tc1.raw_metadata["gemini_part"] is fc_part_1
    assert tc1.raw_metadata["gemini_preceding_parts"] == [thought_part]
    assert tc2.raw_metadata["thought_signature"] == b"sig-fc-002"

    # 驗證第一輪送出的 tools Schema 正確轉換
    first_cfg = recorded_calls[0]["config"]
    assert first_cfg.tools is not None
    assert len(first_cfg.tools) == 1
    decls = first_cfg.tools[0].function_declarations
    assert [d.name for d in decls] == ["get_nas_health", "get_docker_status"]

    # 驗證第二輪回傳給 Gemini 時：
    # 1) model 輪次原樣保留 thought_part + 兩筆帶 thought_signature 的 function_call
    # 2) 連續兩則 tool 結果合併為同一則 user Content（含兩個 function_response）
    round2_messages = [
        ChatMessage.text("user", "NAS 現在狀況如何？"),
        ChatMessage.assistant_tool_calls([tc1, tc2]),
        ChatMessage.from_tool_result(
            ToolResult(call_id=tc1.id, name=tc1.name, output='{"cpu": 18, "temp_c": 46}')
        ),
        ChatMessage.from_tool_result(
            ToolResult(call_id=tc2.id, name=tc2.name, output='{"running": 5, "unhealthy": 0}')
        ),
    ]
    _, contents, _ = provider.build_request_params(
        round2_messages,
        system_instruction="固定黑曜前綴",
        options=LLMGenerateOptions(tools=specs),
    )

    assert [c.role for c in contents] == ["user", "model", "user"]
    model_parts = contents[1].parts
    assert len(model_parts) == 3
    assert model_parts[0].thought is True
    assert model_parts[0].thought_signature == b"sig-thought-001"
    assert model_parts[1].function_call.name == "get_nas_health"
    assert model_parts[1].thought_signature == b"sig-fc-001"
    assert model_parts[2].function_call.name == "get_docker_status"
    assert model_parts[2].thought_signature == b"sig-fc-002"

    tool_resp_parts = contents[2].parts
    assert len(tool_resp_parts) == 2
    assert tool_resp_parts[0].function_response.name == "get_nas_health"
    assert tool_resp_parts[0].function_response.id == "call-nas-1"
    assert tool_resp_parts[1].function_response.name == "get_docker_status"
    assert tool_resp_parts[1].function_response.id == "call-docker-2"


def test_gemini_provider_reconstructs_thought_signature_without_native_part() -> None:
    """即使僅在 raw_metadata 傳入 thought_signature（無原生 Part），仍須正確寫入重建的 Part。"""
    provider = GeminiProvider(api_key="fake-key", client=SimpleNamespace())
    tc = ToolCall(
        id="manual-1",
        name="ping_nas",
        arguments={"host": "local"},
        raw_metadata={"thought_signature": b"manual-sig-bytes"},
    )
    _, contents, _ = provider.build_request_params(
        [
            ChatMessage.text("user", "ping"),
            ChatMessage.assistant_tool_calls([tc]),
        ]
    )
    fc_part = contents[1].parts[0]
    assert fc_part.function_call.name == "ping_nas"
    assert fc_part.thought_signature == b"manual-sig-bytes"


# =============================================================================
# 2. OpenAICompatibleProvider Tool Calling 與串流分片拼裝測試
# =============================================================================


async def test_openai_compat_provider_streaming_tool_calls_and_message_payload() -> None:
    """驗證 OpenAI 相容供應商可拼裝跨 chunk 切分的平行 tool_calls 並組裝標準 tool 訊息。"""
    recorded_kwargs: list[dict[str, Any]] = []

    async def fake_create(**kwargs: Any) -> AsyncIterator[Any]:
        recorded_kwargs.append(kwargs)

        async def _gen() -> AsyncIterator[Any]:
            # 第 1 個 tool call 分兩片到達，第 2 個帶異常 JSON 驗證安全降級
            yield SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(
                            content=None,
                            tool_calls=[
                                SimpleNamespace(
                                    index=0,
                                    id="call_oai_1",
                                    function=SimpleNamespace(name="get_weather", arguments='{"city":'),
                                )
                            ],
                        )
                    )
                ]
            )
            yield SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(
                            content=None,
                            tool_calls=[
                                SimpleNamespace(
                                    index=0,
                                    id=None,
                                    function=SimpleNamespace(name="", arguments=' "台北"}'),
                                ),
                                SimpleNamespace(
                                    index=1,
                                    id="call_oai_2",
                                    function=SimpleNamespace(name="broken_args_tool", arguments="{bad-json"),
                                ),
                            ],
                        )
                    )
                ]
            )

        return _gen()

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )
    provider = OpenAICompatibleProvider(api_key="fake-key", client=fake_client)
    spec = ToolSpec(
        name="get_weather",
        description="查詢城市天氣",
        parameters={"type": "object", "properties": {"city": {"type": "string"}}},
    )

    events = [
        ev
        async for ev in provider.stream_events(
            [ChatMessage.text("user", "台北天氣")],
            system_instruction="系統設定",
            options=LLMGenerateOptions(tools=(spec,)),
        )
    ]

    assert "tools" in recorded_kwargs[0]
    assert recorded_kwargs[0]["tools"][0]["function"]["name"] == "get_weather"
    assert len(events) == 2
    assert events[0].tool_call == ToolCall(
        id="call_oai_1",
        name="get_weather",
        arguments={"city": "台北"},
    )
    assert events[1].tool_call is not None
    assert events[1].tool_call.arguments == {"_raw_arguments": "{bad-json"}

    # 驗證 build_messages 正確輸出 assistant(tool_calls) 與 tool 結果訊息
    payload = provider.build_messages(
        [
            ChatMessage.text("user", "台北天氣"),
            ChatMessage.assistant_tool_calls([events[0].tool_call]),
            ChatMessage.from_tool_result(
                ToolResult(call_id="call_oai_1", name="get_weather", output="24°C 多雲")
            ),
        ],
        system_instruction="系統設定",
    )
    assert payload[2]["role"] == "assistant"
    assert payload[2]["tool_calls"][0]["function"]["name"] == "get_weather"
    assert payload[3] == {
        "role": "tool",
        "tool_call_id": "call_oai_1",
        "name": "get_weather",
        "content": "24°C 多雲",
    }


# =============================================================================
# 3. ToolRegistry 權限分級、同步 offload、超時、截斷與錯誤安全護欄測試
# =============================================================================


async def test_tool_registry_guardrails() -> None:
    """驗證 ToolRegistry 的讀寫分離攔截、同步／非同步執行、逾時、截斷與例外安全包裝。"""
    executed_writes: list[dict[str, Any]] = []

    def sync_echo(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        return {"char": ctx.character_id, "echo": args.get("msg", "")}

    async def slow_tool(args: dict[str, Any], ctx: ToolContext) -> str:
        await asyncio.sleep(0.5)
        return "too late"

    async def huge_tool(args: dict[str, Any], ctx: ToolContext) -> str:
        return "A" * 500

    async def crash_tool(args: dict[str, Any], ctx: ToolContext) -> str:
        raise RuntimeError("模擬底層連線失敗")

    async def write_calendar(args: dict[str, Any], ctx: ToolContext) -> str:
        executed_writes.append(args)
        return "已新增行程"

    registry = ToolRegistry(
        [
            ToolDefinition(name="sync_echo", description="同步回聲", handler=sync_echo),
            ToolDefinition(
                name="slow_tool",
                description="測試逾時",
                handler=slow_tool,
                timeout_seconds=0.05,
            ),
            ToolDefinition(
                name="huge_tool",
                description="測試截斷",
                handler=huge_tool,
                max_output_chars=100,
            ),
            ToolDefinition(name="crash_tool", description="測試例外", handler=crash_tool),
            ToolDefinition(
                name="write_calendar",
                description="新增行事曆（需確認）",
                handler=write_calendar,
                risk_level="write_confirm",
            ),
        ]
    )

    ctx = ToolContext(character_id="kuro", session_id=1)

    # 1. 同步唯讀工具正常回傳 JSON
    res_sync = await registry.execute(
        ToolCall(id="c1", name="sync_echo", arguments={"msg": "早安"}), ctx
    )
    assert res_sync.is_error is False
    assert '"char": "kuro"' in res_sync.output
    assert '"echo": "早安"' in res_sync.output

    # 2. 未知工具不拋例外
    res_unknown = await registry.execute(ToolCall(id="c2", name="nonexistent"), ctx)
    assert res_unknown.is_error is True
    assert "找不到" in res_unknown.output

    # 3. 逾時保護
    res_timeout = await registry.execute(ToolCall(id="c3", name="slow_tool"), ctx)
    assert res_timeout.is_error is True
    assert "逾時" in res_timeout.output

    # 4. 輸出截斷保護
    res_huge = await registry.execute(ToolCall(id="c4", name="huge_tool"), ctx)
    assert res_huge.is_error is False
    assert res_huge.truncated is True
    assert len(res_huge.output) <= 100
    assert "已截斷" in res_huge.output

    # 5. 例外安全包裝
    res_crash = await registry.execute(ToolCall(id="c5", name="crash_tool"), ctx)
    assert res_crash.is_error is True
    assert "模擬底層連線失敗" in res_crash.output

    # 6. 讀寫分離攔截：未獲人工核准絕不執行 handler
    res_blocked = await registry.execute(
        ToolCall(id="c6", name="write_calendar", arguments={"title": "開會"}), ctx
    )
    assert res_blocked.is_error is True
    assert res_blocked.raw_metadata.get("blocked") is True
    assert executed_writes == []

    # 7. 帶入核准 call_id 後才放行執行
    approved_ctx = ToolContext(
        character_id="kuro",
        session_id=1,
        approved_call_ids=frozenset({"c6"}),
    )
    res_approved = await registry.execute(
        ToolCall(id="c6", name="write_calendar", arguments={"title": "開會"}),
        approved_ctx,
    )
    assert res_approved.is_error is False
    assert res_approved.output == "已新增行程"
    assert executed_writes == [{"title": "開會"}]


# =============================================================================
# 4. ChatService Tool Loop：防 OOC、Prompt Cache 穩定、記憶零污染與上限護欄測試
# =============================================================================


@dataclass
class _RecordedAgentCall:
    system_instruction: str | None
    messages: list[ChatMessage]
    tools: tuple[ToolSpec, ...] | None


class ScriptedToolLLMProvider(BaseLLMProvider):
    """依序回放結構化 StreamEvent 的測試用 Provider，模擬多輪工具呼叫與文字串流。"""

    def __init__(self, scripted_rounds: list[list[StreamEvent]]) -> None:
        self._rounds = list(scripted_rounds)
        self.calls: list[_RecordedAgentCall] = []

    @property
    def provider_name(self) -> str:
        return "scripted-tool-mock"

    @property
    def model_name(self) -> str:
        return "mock-agent-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        return ""

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        async for ev in self.stream_events(
            messages, system_instruction=system_instruction, options=options
        ):
            if ev.kind == "text_delta" and ev.text:
                yield ev.text

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.calls.append(
            _RecordedAgentCall(
                system_instruction=system_instruction,
                messages=list(messages),
                tools=options.tools if options is not None else None,
            )
        )
        events = self._rounds.pop(0) if self._rounds else [StreamEvent.text_delta("[EMO:NEUTRAL] 完成。")]
        for ev in events:
            yield ev


async def test_chat_service_tool_loop_zero_memory_pollution_and_cache_stability(
    tmp_path: Path,
) -> None:
    """驗證 Tool Loop 保留 raw_metadata、不破頂部快取、工具原始 JSON 絕不寫入 chat_messages。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)

    async def fake_nas_health(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        return {
            "SECRET_RAW_JSON_MARKER": "NEVER_SAVE_TO_CHAT_MESSAGES",
            "cpu_percent": 14.5,
            "temp_c": 44,
        }

    tool_registry = ToolRegistry(
        [
            ToolDefinition(
                name="get_nas_health",
                description="查詢 NAS CPU 與溫度",
                handler=fake_nas_health,
            )
        ]
    )

    provider = ScriptedToolLLMProvider(
        scripted_rounds=[
            # Round 1: 模型發起工具呼叫（附帶 Gemini thought_signature）
            [
                StreamEvent.from_tool_call(
                    ToolCall(
                        id="call_nas_99",
                        name="get_nas_health",
                        arguments={},
                        raw_metadata={"thought_signature": b"keep-this-signature"},
                    )
                )
            ],
            # Round 2: 模型讀完工具結果後，以黑曜口吻＋[EMO] 串流回覆
            [
                StreamEvent.text_delta("[EMO:SLIGHT_SMILE] "),
                StreamEvent.text_delta("剛幫你瞄了一眼，NAS 現在很健康，CPU 才 14.5%、溫度 44 度。"),
            ],
        ]
    )

    status_events: list[ToolStatusEvent] = []

    async with Database(tmp_path / "agent_test.db") as db:
        session_store = SessionStore(db)
        service = ChatService(
            registry=registry,
            session_store=session_store,
            media_store=MediaStore(tmp_path / "media"),
            provider=provider,
            tool_registry=tool_registry,
            enable_fts_retrieval=False,
        )

        result = await service.chat(
            "kuro",
            "幫我看一下 NAS 現在健康嗎？",
            on_tool_status=status_events.append,
        )

        # 1. 角色口吻與 [EMO] 正常解析（合併 TTS 切句後的完整口語文字）
        assert result.tool_calls_count == 1
        assert result.speech_chunks[0].emotion == "slight_smile"
        merged_spoken = "".join(c.text for c in result.speech_chunks)
        assert "44 度" in merged_spoken

        # 2. 完整發送 start -> end 工具狀態事件
        assert [(e.status, e.tool_name, e.call_id) for e in status_events] == [
            ("start", "get_nas_health", "call_nas_99"),
            ("end", "get_nas_health", "call_nas_99"),
        ]
        assert status_events[1].duration_ms is not None

        # 3. 兩輪呼叫頂部 system_instruction 100% 一致（保護 Prompt Caching）
        assert len(provider.calls) == 2
        assert provider.calls[0].system_instruction == provider.calls[1].system_instruction
        assert provider.calls[0].tools == tool_registry.list_specs()

        # 4. Round 2 的 working_messages 完整透傳 thought_signature 與工具結果
        round2_msgs = provider.calls[1].messages
        assert round2_msgs[-2].role == "assistant"
        assert round2_msgs[-2].tool_calls[0].raw_metadata["thought_signature"] == b"keep-this-signature"
        assert round2_msgs[-1].role == "tool"
        assert "SECRET_RAW_JSON_MARKER" in round2_msgs[-1].text_content

        # 5. 記憶零污染保證：DB 只存使用者提問與黑曜最終口語回覆，絕無工具 JSON
        saved_msgs = await session_store.get_recent_unsummarized_messages(
            "kuro",
            result.session_id,
            summarized_up_to_id=0,
            max_messages=20,
        )
        assert len(saved_msgs) == 2
        assert [m.role for m in saved_msgs] == ["user", "assistant"]
        assert all("SECRET_RAW_JSON_MARKER" not in m.content for m in saved_msgs)
        assert "44 度" in saved_msgs[1].content


async def test_chat_service_max_tool_rounds_stops_infinite_loop(tmp_path: Path) -> None:
    """驗證超過 max_tool_rounds 時，最後一輪自動移除 tools 強迫模型收斂回覆。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    tool_registry = ToolRegistry(
        [
            ToolDefinition(
                name="ping",
                description="測試工具",
                handler=lambda args, ctx: "pong",
            )
        ]
    )

    provider = ScriptedToolLLMProvider(
        scripted_rounds=[
            [StreamEvent.from_tool_call(ToolCall(id="p1", name="ping"))],
            [StreamEvent.from_tool_call(ToolCall(id="p2", name="ping"))],
            [StreamEvent.text_delta("[EMO:NEUTRAL] 好了，檢查完畢。")],
        ]
    )

    async with Database(tmp_path / "loop_cap.db") as db:
        service = ChatService(
            registry=registry,
            session_store=SessionStore(db),
            media_store=MediaStore(tmp_path / "media"),
            provider=provider,
            tool_registry=tool_registry,
            max_tool_rounds=2,
            enable_fts_retrieval=False,
        )

        result = await service.chat("kuro", "連續測試")
        assert result.tool_calls_count == 2
        assert len(provider.calls) == 3
        # 第 3 輪（round_idx == max_tool_rounds）必須省略 tools 防止無窮迴圈
        assert provider.calls[0].tools is not None
        assert provider.calls[1].tools is not None
        assert provider.calls[2].tools is None
        assert "檢查完畢" in result.raw_reply


# =============================================================================
# 5. WebSocket tool_status 推送與前端 UI 容錯驗證
# =============================================================================


def test_websocket_emits_tool_status_events_and_frontend_handles_it(tmp_path: Path) -> None:
    """驗證 /ws/chat/{character_id} 正確推送 tool_status(start/end) 與前端安全支援。"""
    base_settings = Settings(_env_file=None)
    test_settings = Settings(
        _env_file=None,
        project_root=base_settings.project_root,
        characters_dir=base_settings.resolved_characters_dir,
        db_path=tmp_path / "ws_agent.db",
        media_dir=tmp_path / "media",
    )

    tool_registry = ToolRegistry(
        [
            ToolDefinition(
                name="check_demo",
                description="示範唯讀檢查工具",
                handler=lambda args, ctx: {"ok": True},
            )
        ]
    )

    ws_provider = ScriptedToolLLMProvider(
        scripted_rounds=[
            [StreamEvent.from_tool_call(ToolCall(id="ws_call_1", name="check_demo"))],
            [StreamEvent.text_delta("[EMO:SMIRK] 檢查完了，系統一切正常。")],
        ]
    )

    app = create_app(
        settings=test_settings,
        provider=ws_provider,
        summarizer_provider=ws_provider,
        tool_registry=tool_registry,
        enable_dream_loop=False,
    )

    with TestClient(app) as client:
        # 確認前端 HTML 內建 tool_status 處理邏輯
        html = client.get("/").text
        assert 'msg.type === "tool_status"' in html

        events: list[dict[str, Any]] = []
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "幫我跑一下示範檢查"})
            while True:
                ev = ws.receive_json()
                events.append(ev)
                if ev["type"] in ("done", "error"):
                    break

        tool_events = [e for e in events if e["type"] == "tool_status"]
        assert len(tool_events) == 2
        assert tool_events[0]["status"] == "start"
        assert tool_events[0]["tool_name"] == "check_demo"
        assert tool_events[0]["risk_level"] == "read_only"
        assert tool_events[1]["status"] == "end"
        assert tool_events[1]["duration_ms"] is not None

        done_ev = events[-1]
        assert done_ev["type"] == "done"
        assert done_ev["tool_calls_count"] == 1
        chunk_text = "".join(e["text"] for e in events if e["type"] == "chunk")
        assert "系統一切正常" in chunk_text
