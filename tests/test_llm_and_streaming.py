"""Milestone 3 單元測試：多模態 LLM Provider、工廠切換與 TTS 串流切句器。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nyx.config import Settings
from nyx.llm import (
    ChatMessage,
    ContentPart,
    GeminiProvider,
    LLMGenerateOptions,
    LLMProviderError,
    OpenAICompatibleProvider,
    SpeechChunk,
    create_llm_provider,
    iter_speech_chunks,
)


async def _async_stream(items: list[str]) -> AsyncIterator[str]:
    """測試輔助：將字串清單轉為非同步串流產生器。"""
    for item in items:
        yield item


# =============================================================================
# 1. ContentPart 與 Provider 單元測試
# =============================================================================


def test_content_part_multimodal_helpers(tmp_path: Path) -> None:
    """驗證文字、圖片與音訊 ContentPart 建立與編碼工具。"""
    img_path = tmp_path / "sample.png"
    img_path.write_bytes(b"\x89PNGDATA")
    audio_path = tmp_path / "voice.wav"
    audio_path.write_bytes(b"RIFFWAVDATA")

    text_part = ContentPart.from_text("早安")
    img_part = ContentPart.from_file(img_path)
    audio_part = ContentPart.from_file(audio_path)

    assert text_part.kind == "text"
    assert img_part.kind == "image"
    assert img_part.mime_type == "image/png"
    assert img_part.to_data_url().startswith("data:image/png;base64,")
    assert audio_part.kind == "audio"
    assert audio_part.mime_type == "audio/wav"
    assert audio_part.read_bytes() == b"RIFFWAVDATA"


async def test_gemini_provider_multimodal_payload_and_stream() -> None:
    """驗證 GeminiProvider 的原生圖/音訊組裝、系統前綴保留、以及 generate/stream 呼叫。"""
    recorded_calls: list[dict[str, Any]] = []

    async def fake_generate_content(**kwargs: Any) -> Any:
        recorded_calls.append(kwargs)
        return SimpleNamespace(text="[EMO:SLIGHT_SMILE] 圖片跟語音我都收到了。")

    async def fake_generate_content_stream(**kwargs: Any) -> AsyncIterator[Any]:
        recorded_calls.append(kwargs)

        async def _gen() -> AsyncIterator[Any]:
            yield SimpleNamespace(text="[EMO:SIGH] ")
            yield SimpleNamespace(text="這張圖還挺清楚的。")

        return _gen()

    fake_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(
                generate_content=fake_generate_content,
                generate_content_stream=fake_generate_content_stream,
            )
        )
    )

    provider = GeminiProvider(api_key="fake-key", client=fake_client)
    assert provider.provider_name == "gemini"
    assert provider.model_name == "gemini-3.8-flash"

    messages = [
        ChatMessage.text("user", "上一句問題"),
        ChatMessage.text("assistant", "上一句回覆"),
        # 對話中段插入的防 OOC 提醒（不應污染頂部靜態 system_instruction）
        ChatMessage.text("system", "請維持黑曜人設，切勿出戲。"),
        ChatMessage(
            role="user",
            parts=[
                ContentPart.from_text("幫我看圖聽語音"),
                ContentPart.from_bytes("image", b"FAKE_PNG", "image/png"),
                ContentPart.from_bytes("audio", b"FAKE_OGG", "audio/ogg"),
            ],
        ),
    ]

    result = await provider.generate(
        messages,
        system_instruction="固定角色卡與核心記憶前綴",
        options=LLMGenerateOptions(temperature=0.5, max_output_tokens=256),
    )
    assert result == "[EMO:SLIGHT_SMILE] 圖片跟語音我都收到了。"

    call = recorded_calls[0]
    assert call["model"] == "gemini-3.8-flash"
    assert call["config"].system_instruction == "固定角色卡與核心記憶前綴"
    assert call["config"].temperature == 0.5
    assert call["config"].max_output_tokens == 256

    contents = call["contents"]
    # 角色對應：user / model / user(防 OOC) / user(多模態)
    assert [c.role for c in contents] == ["user", "model", "user", "user"]
    multimodal_parts = contents[-1].parts
    assert len(multimodal_parts) == 3
    assert multimodal_parts[0].text == "幫我看圖聽語音"
    assert multimodal_parts[1].inline_data.mime_type == "image/png"
    assert multimodal_parts[1].inline_data.data == b"FAKE_PNG"
    assert multimodal_parts[2].inline_data.mime_type == "audio/ogg"
    assert multimodal_parts[2].inline_data.data == b"FAKE_OGG"

    # 測試串流輸出
    streamed = [
        delta
        async for delta in provider.stream(
            [ChatMessage.text("user", "測試串流")],
            system_instruction="前綴",
        )
    ]
    assert streamed == ["[EMO:SIGH] ", "這張圖還挺清楚的。"]


async def test_openai_compat_provider_multimodal_and_safe_degradation() -> None:
    """驗證 OpenAICompatibleProvider 支援標準圖/音訊，以及不支援模態時的安全文字降級。"""
    recorded_kwargs: list[dict[str, Any]] = []

    async def fake_create(**kwargs: Any) -> Any:
        recorded_kwargs.append(kwargs)
        if kwargs.get("stream"):
            async def _stream_gen() -> AsyncIterator[Any]:
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="早安"))])
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="！今天還好嗎？"))])

            return _stream_gen()
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="收到回覆"))]
        )

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )

    # A. 同時支援圖片與音訊（wav）的模型
    multimodal_provider = OpenAICompatibleProvider(
        api_key="fake-key",
        base_url="https://openrouter.ai/api/v1",
        model="gpt-4o-audio-preview",
        supports_image=True,
        supports_audio=True,
        client=fake_client,
    )
    msg_with_media = ChatMessage(
        role="user",
        parts=[
            ContentPart.from_text("請分析這張圖與音訊"),
            ContentPart.from_bytes("image", b"IMG_BYTES", "image/jpeg"),
            ContentPart.from_bytes("audio", b"WAV_BYTES", "audio/wav"),
        ],
    )
    reply = await multimodal_provider.generate(
        [msg_with_media],
        system_instruction="系統人設",
    )
    assert reply == "收到回覆"

    sent_messages = recorded_kwargs[0]["messages"]
    assert sent_messages[0] == {"role": "system", "content": "系統人設"}
    content_blocks = sent_messages[1]["content"]
    assert isinstance(content_blocks, list)
    assert content_blocks[0] == {"type": "text", "text": "請分析這張圖與音訊"}
    assert content_blocks[1]["type"] == "image_url"
    assert content_blocks[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert content_blocks[2]["type"] == "input_audio"
    assert content_blocks[2]["input_audio"]["format"] == "wav"

    # B. 不支援圖片與音訊的純文字模型（如 DeepSeek / 本地純文字 Ollama）-> 應安全降級為純字串
    text_only_provider = OpenAICompatibleProvider(
        api_key="local-no-key",
        base_url="http://localhost:11434/v1",
        model="qwen2.5:7b",
        supports_image=False,
        supports_audio=False,
        client=fake_client,
    )
    degraded_messages = text_only_provider.build_messages([msg_with_media])
    assert isinstance(degraded_messages[0]["content"], str)
    assert "不支援直接解析圖片" in degraded_messages[0]["content"]
    assert "不支援直接解析音訊" in degraded_messages[0]["content"]

    # C. 支援音訊但遇到非 wav/mp3 容器格式（如 audio/ogg）-> 安全降級避免 API 400
    ogg_msg = ChatMessage(
        role="user",
        parts=[
            ContentPart.from_text("聽聽看"),
            ContentPart.from_bytes("audio", b"OGG_BYTES", "audio/ogg"),
        ],
    )
    ogg_payload = multimodal_provider.build_messages([ogg_msg])
    assert isinstance(ogg_payload[0]["content"], str)
    assert "僅支援 wav/mp3" in ogg_payload[0]["content"]

    # D. 驗證串流模式
    streamed = [
        delta
        async for delta in multimodal_provider.stream([ChatMessage.text("user", "早安")])
    ]
    assert streamed == ["早安", "！今天還好嗎？"]


def test_provider_factory_switching_and_key_validation() -> None:
    """驗證依 Settings 切換 Provider，以及本地端免金鑰／遠端必填金鑰檢查。"""
    gemini_settings = Settings(
        _env_file=None,
        llm_provider="gemini",
        gemini_api_key="test-gemini-key",
        gemini_model="gemini-3.8-flash",
    )
    p1 = create_llm_provider(gemini_settings)
    assert isinstance(p1, GeminiProvider)
    assert p1.model_name == "gemini-3.8-flash"

    with pytest.raises(LLMProviderError, match="GEMINI_API_KEY"):
        create_llm_provider(Settings(_env_file=None, llm_provider="gemini", gemini_api_key=""))

    # 遠端 OpenAI 相容端點缺金鑰應報錯
    with pytest.raises(LLMProviderError, match="OPENAI_API_KEY"):
        create_llm_provider(
            Settings(
                _env_file=None,
                llm_provider="openai_compatible",
                openai_base_url="https://api.openai.com/v1",
                openai_api_key="",
            )
        )

    # 本機 Ollama / LM Studio 端點無金鑰應可順利建立
    local_settings = Settings(
        _env_file=None,
        llm_provider="openai_compatible",
        openai_base_url="http://localhost:11434/v1",
        openai_api_key="",
        openai_model="qwen2.5:7b",
    )
    p2 = create_llm_provider(local_settings)
    assert isinstance(p2, OpenAICompatibleProvider)
    assert p2.model_name == "qwen2.5:7b"


# =============================================================================
# 2. 升級版 TTS 串流切句器（SpeechStreamChunker / iter_speech_chunks）測試
# =============================================================================


async def test_streaming_cross_chunk_emo_tags_and_normal_brackets() -> None:
    """驗證跨 chunk 截斷的 [EMO <tag>] 與 [EMO:<tag>] 皆能安全解析，且不誤傷一般中括號。"""
    deltas = [
        "[",
        "EMO ",
        "ang",
        "ry]",
        " 你怎麼可以",
        "這樣做！",
        "？",
        "[EMO:",
        "SLIGHT_",
        "SMILE] ",
        "好啦陣列 [0] 算你過關。",
    ]

    chunks = [chunk async for chunk in iter_speech_chunks(_async_stream(deltas))]

    assert chunks == [
        SpeechChunk(
            text="你怎麼可以這樣做！？",
            raw_text="[EMO angry] 你怎麼可以這樣做！？",
            emotion="angry",
        ),
        SpeechChunk(
            text="好啦陣列 [0] 算你過關。",
            raw_text="[EMO:SLIGHT_SMILE] 好啦陣列 [0] 算你過關。",
            emotion="slight_smile",
        ),
    ]
    # 確保 TTS 純文字內絕不殘留 EMO 標籤
    assert all("[EMO" not in chunk.text for chunk in chunks)


async def test_streaming_short_sentence_merging_and_final_flush() -> None:
    """驗證最短長度保護（min_chars=6）：超短句合併後輸出，串流結尾則強制 flush。"""
    deltas = ["嗯。", "好。", "沒問題。", "那我先去忙一下下。"]
    chunks = [chunk async for chunk in iter_speech_chunks(_async_stream(deltas), min_chars=6)]

    assert [c.text for c in chunks] == [
        "嗯。好。沒問題。",
        "那我先去忙一下下。",
    ]

    # 若整個回覆只有超短句，串流結束時仍必須強制 flush 出來
    short_only = [
        chunk
        async for chunk in iter_speech_chunks(
            _async_stream(["[EMO happy] ", "晚安！"]),
            min_chars=6,
        )
    ]
    assert short_only == [
        SpeechChunk(
            text="晚安！",
            raw_text="[EMO happy] 晚安！",
            emotion="happy",
        )
    ]


async def test_streaming_emotion_transition_splits_short_sentence() -> None:
    """即使前一句不足 min_chars，遇到不同 [EMO] 標籤切換時仍應先送出前一句以免表情錯位。"""
    deltas = ["[EMO happy] 收到！", "[EMO angry] 可是你忘記備份了！"]
    chunks = [chunk async for chunk in iter_speech_chunks(_async_stream(deltas), min_chars=6)]

    assert chunks == [
        SpeechChunk(text="收到！", raw_text="[EMO happy] 收到！", emotion="happy"),
        SpeechChunk(
            text="可是你忘記備份了！",
            raw_text="[EMO angry] 可是你忘記備份了！",
            emotion="angry",
        ),
    ]


async def test_streaming_long_sentence_soft_split_at_weak_punctuation() -> None:
    """超過 soft_max_chars（25 字）仍無強切點時，於弱標點提前切出；短於門檻與千分位逗號不切斷。"""
    deltas = [
        "今天早上的天氣真的超級舒服，",  # 14 字（< 25），此逗號不應切斷
        "而且微風吹起來非常涼爽讓人想散步，",  # 累積 30 字（>= 25），此逗號應觸發軟切
        "預算大概是 1,000 元以內就夠吃了。",  # 1,000 中的逗號不可被切斷
    ]

    chunks = [
        chunk
        async for chunk in iter_speech_chunks(
            _async_stream(deltas),
            min_chars=6,
            soft_max_chars=25,
        )
    ]

    assert [c.text for c in chunks] == [
        "今天早上的天氣真的超級舒服，而且微風吹起來非常涼爽讓人想散步，",
        "預算大概是 1,000 元以內就夠吃了。",
    ]


async def test_streaming_decimal_and_ellipsis_protection() -> None:
    """驗證跨 chunk 小數點（如 3.13、0.5.2）絕不被切斷，且連續省略號 ... 會完整合併。"""
    deltas = [
        "這個專案使用 Python 3.",
        "13 與版本 0.",
        "5.2 來開發。",
        "至於下一步我還得想想.",
        "..先別急著決定！",
    ]

    chunks = [chunk async for chunk in iter_speech_chunks(_async_stream(deltas), min_chars=6)]

    assert [c.text for c in chunks] == [
        "這個專案使用 Python 3.13 與版本 0.5.2 來開發。",
        "至於下一步我還得想想...",
        "先別急著決定！",
    ]


def test_gemini_thinking_config_and_api_key_repr_protection() -> None:
    """驗證 Gemini 思考模式設定（預設 0 降延遲）、Client 複用以及 Settings 不外洩金鑰明文。"""
    from google.genai import types

    # 1. Settings 的 repr 不應印出 API Key 明文
    settings = Settings(
        _env_file=None,
        gemini_api_key="dummy-secret-gemini-value",
        openai_api_key="dummy-secret-openai-value",
    )
    rendered = repr(settings)
    assert "dummy-secret-gemini-value" not in rendered
    assert "dummy-secret-openai-value" not in rendered
    assert settings.gemini_thinking_budget == 0

    # 2. Gemini 3+ 在 thinking_budget=0 時自動對應至通用最低等級 LOW 並關閉 include_thoughts
    fake_client = SimpleNamespace()
    p_v3 = GeminiProvider(
        api_key="dummy",
        model="gemini-3.8-flash",
        thinking_budget=0,
        client=fake_client,
    )
    _, _, cfg_v3 = p_v3.build_request_params([ChatMessage.text("user", "早安")])
    assert cfg_v3.thinking_config is not None
    assert cfg_v3.thinking_config.thinking_level == types.ThinkingLevel.LOW
    assert cfg_v3.thinking_config.include_thoughts is False
    # 確認重複呼叫使用同一個 client 實例
    assert p_v3._client is fake_client

    # 3. Gemini 2.5 在 thinking_budget=0 時直接傳遞 thinking_budget=0
    p_v25 = GeminiProvider(
        api_key="dummy",
        model="gemini-2.5-flash",
        thinking_budget=0,
        client=fake_client,
    )
    _, _, cfg_v25 = p_v25.build_request_params([ChatMessage.text("user", "早安")])
    assert cfg_v25.thinking_config is not None
    assert cfg_v25.thinking_config.thinking_budget == 0
    assert cfg_v25.thinking_config.include_thoughts is False

    # 4. 若明確設定 thinking_level，優先套用該等級
    p_med = GeminiProvider(
        api_key="dummy",
        model="gemini-3.8-flash",
        thinking_budget=0,
        thinking_level="medium",
        client=fake_client,
    )
    _, _, cfg_med = p_med.build_request_params([ChatMessage.text("user", "早安")])
    assert cfg_med.thinking_config is not None
    assert cfg_med.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM


async def test_streaming_first_chunk_acceleration() -> None:
    """驗證首句加速（first_chunk_soft_max=15）：首句達 15 字遇逗號即切出，後續句仍採 25 字門檻。"""
    deltas = [
        "這是一段剛好超過十五個字的首句，",  # 16 字（>= 15）-> 首句立即於逗號軟切
        "第二句到這裡也剛好超過十五個字，",  # 16 字（< 25）-> 非首句不提前切斷
        "所以會接著這段話一起唸完才結束。",
    ]

    chunks = [
        chunk
        async for chunk in iter_speech_chunks(
            _async_stream(deltas),
            min_chars=6,
            soft_max_chars=25,
            first_chunk_soft_max=15,
        )
    ]

    assert [c.text for c in chunks] == [
        "這是一段剛好超過十五個字的首句，",
        "第二句到這裡也剛好超過十五個字，所以會接著這段話一起唸完才結束。",
    ]


def test_background_provider_factory_and_per_call_thinking_budget_override() -> None:
    """驗證背景低價模型獨立設定（GEMINI_BG_MODEL / OPENAI_BG_MODEL）與單次 thinking_budget=0 強制覆寫。"""
    from google.genai import types

    from nyx.llm import create_background_llm_provider

    # 1. 可透過環境變數設定獨立的更便宜背景模型（如 gemini-3.5-flash-lite）
    s_bg = Settings(
        _env_file=None,
        llm_provider="gemini",
        gemini_api_key="dummy-key",
        gemini_model="gemini-3.8-flash",
        gemini_bg_model="gemini-3.5-flash-lite",
        gemini_thinking_level="high",
    )
    bg_provider = create_background_llm_provider(s_bg)
    assert isinstance(bg_provider, GeminiProvider)
    assert bg_provider.model_name == "gemini-3.5-flash-lite"

    _, _, bg_cfg = bg_provider.build_request_params(
        [ChatMessage.text("user", "整理摘要")],
        options=LLMGenerateOptions(temperature=0.2, thinking_budget=0),
    )
    assert bg_cfg.thinking_config is not None
    assert bg_cfg.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL
    assert bg_cfg.thinking_config.include_thoughts is False

    # 2. 即使主實例啟用了較高思考等級，單次呼叫帶入 thinking_budget=0 仍會強制覆寫關閉／降至最低
    high_provider = GeminiProvider(
        api_key="dummy-key",
        model="gemini-2.5-flash",
        thinking_level="high",
        client=SimpleNamespace(),
    )
    _, _, overridden_cfg = high_provider.build_request_params(
        [ChatMessage.text("user", "背景萃取")],
        options=LLMGenerateOptions(temperature=0.1, thinking_budget=0),
    )
    assert overridden_cfg.thinking_config is not None
    assert overridden_cfg.thinking_config.thinking_budget == 0
    assert overridden_cfg.thinking_config.include_thoughts is False

    # 3. OpenAI 相容供應商亦支援獨立設定 OPENAI_BG_MODEL
    s_oai = Settings(
        _env_file=None,
        llm_provider="openai_compatible",
        openai_base_url="http://localhost:11434/v1",
        openai_model="qwen2.5:14b",
        openai_bg_model="qwen2.5:3b",
    )
    oai_bg = create_background_llm_provider(s_oai)
    assert isinstance(oai_bg, OpenAICompatibleProvider)
    assert oai_bg.model_name == "qwen2.5:3b"
