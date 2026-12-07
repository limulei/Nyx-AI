"""驗證 UI 粗體渲染、多模態圖片上傳、直屏 Live2D 構圖與 API 400/404/IPv4 穩定性修正。"""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.config import Settings
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, StreamEvent, ToolResult
from nyx.llm.gemini import GeminiProvider
from nyx.llm.http_ipv4 import build_gemini_http_options
from nyx.tools.web_tools import GeminiWebSearchClient
from nyx.web.app import _strip_markdown_for_tts, create_app

# 1x1 透明 PNG 最小合法樣本
TINY_PNG_BYTES: bytes = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
TINY_PNG_B64: str = base64.b64encode(TINY_PNG_BYTES).decode("ascii")


class _CaptureMultimodalProvider(BaseLLMProvider):
    """記錄收到的多模態訊息並回傳包含粗體書名號的測試回覆。"""

    def __init__(self) -> None:
        self.received_messages: list[list[ChatMessage]] = []

    @property
    def provider_name(self) -> str:
        return "mock-multimodal"

    @property
    def model_name(self) -> str:
        return "mock-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.received_messages.append(list(messages))
        return "摘要完成"

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        self.received_messages.append(list(messages))
        yield "[EMO:HAPPY]這張照片讓我想起**《鏈鋸人》（Chainsaw Man）**的經典畫面！"

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        async for chunk in self.stream(
            messages,
            system_instruction=system_instruction,
            options=options,
        ):
            yield StreamEvent.text_delta(chunk)


def test_static_ui_contains_bold_renderer_image_upload_ws_reconnect_and_portrait_live2d() -> None:
    """驗證前端 HTML 與 Live2D 腳本皆已包含本次四項重點修正。"""
    root = Path(__file__).resolve().parents[1]
    html = (root / "static" / "index.html").read_text(encoding="utf-8")
    live2d_js = (root / "static" / "live2d" / "nyx-live2d.es.js").read_text(encoding="utf-8")

    # 1. 粗體字安全渲染器
    assert "function appendFormattedText(" in html
    assert 'document.createElement("strong")' in html
    # 2. 輸入欄左側加號圖片上傳與預覽燈箱
    assert 'id="attachImageBtn"' in html
    assert 'id="imageFileInput"' in html
    assert 'id="pendingImagesBar"' in html
    assert 'id="imageLightbox"' in html
    assert html.index('id="attachImageBtn"') < html.index('id="messageInput"')
    # 3. 手機連線自動重連與心跳保活
    assert "function scheduleWsReconnect(" in html
    assert "function ensureWebSocketReady(" in html
    assert 'addEventListener("visibilitychange"' in html
    # 4. 直屏 Live2D 人物放大構圖與快取版本更新（v=6）
    assert "nyx-live2d.es.js?v=6" in html
    assert "scaleW: 2.9" in live2d_js
    assert "scaleH: 4.1" in live2d_js


def test_strip_markdown_for_tts() -> None:
    """送往 TTS 的文字應移除 Markdown 粗體與反引號標記但保留書名號與中文內容。"""
    raw = "你最近有看**《鏈鋸人》（Chainsaw Man）**嗎？這段 `code` 也很棒。"
    assert _strip_markdown_for_tts(raw) == "你最近有看《鏈鋸人》（Chainsaw Man）嗎？這段 code 也很棒。"


def test_websocket_multimodal_image_upload_and_media_endpoint(tmp_path: Path) -> None:
    """驗證透過 WebSocket 傳送圖片（含純圖片無文字）、媒體端點讀取與歷史附件回傳。"""
    project_root = Path(__file__).resolve().parents[1]
    settings = Settings(
        project_root=project_root,
        characters_dir=project_root / "characters",
        db_path=tmp_path / "nyx_mm.db",
        media_dir=tmp_path / "media",
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_trend_radar=False,
    )
    provider = _CaptureMultimodalProvider()
    app = create_app(
        settings=settings,
        provider=provider,
        summarizer_provider=provider,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws/chat/kuro") as ws:
            # 1. 純圖片（不打字）也能順利傳送並由 LLM 收到圖片 ContentPart
            ws.send_json(
                {
                    "text": "",
                    "images": [
                        {
                            "mime_type": "image/png",
                            "data_base64": TINY_PNG_B64,
                            "filename": "chainsaw.png",
                        }
                    ],
                    "tts": False,
                }
            )
            events: list[dict[str, Any]] = []
            while True:
                ev = ws.receive_json()
                events.append(ev)
                if ev["type"] in ("done", "error"):
                    break

            assert events[-1]["type"] == "done"
            assert len(provider.received_messages) >= 1
            last_user_msg = provider.received_messages[0][-1]
            assert any(p.kind == "image" and p.mime_type == "image/png" for p in last_user_msg.parts)

            # 2. 非圖片 MIME 應安全回報錯誤
            ws.send_json(
                {
                    "text": "測試錯誤格式",
                    "images": [
                        {
                            "mime_type": "application/pdf",
                            "data_base64": TINY_PNG_B64,
                            "filename": "bad.pdf",
                        }
                    ],
                }
            )
            err_ev = ws.receive_json()
            assert err_ev["type"] == "error"
            assert "圖片" in err_ev["message"]

        # 3. 檢查歷史對話 API 回傳 attachments，且 /api/media/{char}/{file} 可正常讀取
        mem_resp = client.get("/api/debug/memory/kuro")
        assert mem_resp.status_code == 200
        recent = mem_resp.json()["short_term"]["recent_messages"]
        assert recent[0]["role"] == "user"
        assert len(recent[0]["attachments"]) == 1
        media_url = recent[0]["attachments"][0]["url"]
        assert media_url.startswith("/api/media/kuro/")

        media_resp = client.get(media_url)
        assert media_resp.status_code == 200
        assert media_resp.content == TINY_PNG_BYTES

        # 4. 路徑穿越應被拒絕
        bad_resp = client.get("/api/media/kuro/..%2Fsecret.txt")
        assert bad_resp.status_code in (400, 404)


def test_gemini_ipv4_http_options_and_400_protections() -> None:
    """驗證強制 IPv4 HttpOptions、合成 tool_call_id 濾除與 ThinkingConfig 防護（防 400）。"""
    http_opts = build_gemini_http_options()
    assert http_opts.httpx_async_client is not None
    assert http_opts.httpx_client is not None

    provider = GeminiProvider(api_key="dummy-key", model="gemini-3.8-flash", client=object())

    # 1. 合成 ID (gemini_call_1) 不應帶入 FunctionResponse.id，原生 ID 則保留
    synth_tool_msg = ChatMessage.from_tool_result(
        ToolResult(
            call_id="gemini_call_1",
            name="get_weather",
            output='{"temp": 24}',
        )
    )
    synth_part = provider._convert_tool_result_part(synth_tool_msg)
    assert synth_part.function_response is not None
    assert synth_part.function_response.id is None

    native_tool_msg = ChatMessage.from_tool_result(
        ToolResult(
            call_id="call_native_99",
            name="get_weather",
            output='{"temp": 24}',
        )
    )
    native_part = provider._convert_tool_result_part(native_tool_msg)
    assert native_part.function_response is not None
    assert native_part.function_response.id == "call_native_99"

    # 2. 不支援 ThinkingConfig 的舊模型不應附帶 thinking_config（防 400）
    legacy_provider = GeminiProvider(api_key="dummy-key", model="gemini-2.0-flash", client=object())
    _, _, legacy_cfg = legacy_provider.build_request_params([ChatMessage.text("user", "你好")])
    assert legacy_cfg.thinking_config is None


@pytest.mark.asyncio
async def test_gemini_provider_and_search_client_fallback_on_404() -> None:
    """驗證背景模型回傳 404 NotFound 時自動回退至主模型並記憶切換，不再重複打 404。"""

    class _FakeNotFoundError(Exception):
        code = 404

    class _FakeModels:
        def __init__(self) -> None:
            self.called_models: list[str] = []

        async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            self.called_models.append(model)
            if model == "gemini-bad-bg-model":
                raise _FakeNotFoundError("404 NOT_FOUND: models/gemini-bad-bg-model is not found")

            class _Resp:
                text = "回退成功回覆"
                candidates = []

            return _Resp()

    class _FakeAio:
        def __init__(self, models: _FakeModels) -> None:
            self.models = models

    class _FakeClient:
        def __init__(self) -> None:
            self.models_impl = _FakeModels()
            self.aio = _FakeAio(self.models_impl)

    fake_client = _FakeClient()
    bg_provider = GeminiProvider(
        api_key="dummy",
        model="gemini-bad-bg-model",
        fallback_model="gemini-3.8-flash",
        client=fake_client,
    )
    out1 = await bg_provider.generate([ChatMessage.text("user", "測試")])
    assert out1 == "回退成功回覆"
    assert bg_provider.model_name == "gemini-3.8-flash"
    # 第二次呼叫應直接使用回退後的模型，不再打 404
    out2 = await bg_provider.generate([ChatMessage.text("user", "第二次")])
    assert out2 == "回退成功回覆"
    assert fake_client.models_impl.called_models == [
        "gemini-bad-bg-model",
        "gemini-3.8-flash",
        "gemini-3.8-flash",
    ]

    # 同步驗證 GeminiWebSearchClient 404 自動回退
    fake_search_client = _FakeClient()
    search = GeminiWebSearchClient(
        api_key="dummy",
        model="gemini-bad-bg-model",
        fallback_model="gemini-3.8-flash",
        client=fake_search_client,
    )
    res = await search.search("鏈鋸人最新一話")
    assert res.summary == "回退成功回覆"
    assert search.model_name == "gemini-3.8-flash"
