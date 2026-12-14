"""官方 RVC-Boss/GPT-SoVITS (`api_v2.py`) 適配器與自動備援 `FallbackTTSProvider` 離線單元測試。"""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from nyx.characters import (
    CharacterCard,
    EmotionRule,
    FewShotExample,
    GPTSoVITSConfig,
    GPTSoVITSSlotConfig,
    VoiceConfig,
)
from nyx.config import Settings
from nyx.tts import (
    DisabledTTSProvider,
    FallbackTTSProvider,
    GPTSoVITSProvider,
    OpenAICompatTTSProvider,
    TTSClient,
    TTSSynthesisRequest,
    create_tts_provider,
)
from nyx.web.app import create_app


def _make_wav_bytes(*, sample_rate: int = 16000, duration_seconds: float = 1.0) -> bytes:
    """用標準庫 wave 產生指定長度的合法單聲道 16-bit PCM WAV 位元組。"""
    buf = io.BytesIO()
    nframes = int(round(sample_rate * duration_seconds))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * nframes)
    return buf.getvalue()


def _make_card(
    character_id: str = "kuro",
    *,
    gpt_sovits: GPTSoVITSConfig | None = None,
    default_slot: str = "calm",
    language: str = "zh",
) -> CharacterCard:
    return CharacterCard(
        character_id=character_id,
        name="測試角色",
        tagline="測試用",
        persona="你是測試角色。",
        speaking_rules=["使用繁體中文。"],
        emotion=EmotionRule(
            enabled=True,
            allowed_tags=["NEUTRAL", "HAPPY"],
            rule="開頭加上 [EMO:NEUTRAL]。",
        ),
        voice=VoiceConfig(
            enabled=True,
            default_slot=default_slot,
            language=language,
            temperature=0.7,
            top_k=8,
            top_p=0.85,
            speed=1.05,
            gpt_sovits=gpt_sovits,
        ),
        few_shot_examples=[FewShotExample(user="嗨", assistant="[EMO:NEUTRAL] 嗨。")],
    )


@pytest.mark.asyncio
async def test_gpt_sovits_health_check_and_10s_cache() -> None:
    """驗證 /openapi.json 探活（200=online）、10 秒快取與異常狀態離線判斷。"""
    calls = 0
    now = 100.0
    status_code = 200

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.method == "GET"
        assert request.url.path == "/openapi.json"
        return httpx.Response(status_code, json={"openapi": "3.1.0"})

    async with httpx.AsyncClient(
        base_url="http://gsv.local:9880",
        transport=httpx.MockTransport(handler),
    ) as client:
        provider = GPTSoVITSProvider(
            base_url="http://gsv.local:9880",
            client=client,
            clock=lambda: now,
            health_cache_seconds=10.0,
        )

        h1 = await provider.check_health()
        assert h1.online is True
        assert h1.enabled is True
        assert h1.provider == "gpt_sovits"
        assert calls == 1

        # 5 秒內命中快取，不再發請求
        now = 105.0
        h2 = await provider.check_health()
        assert h2.online is True
        assert calls == 1

        # 超過 10 秒且遠端回傳 503，應更新為 offline
        now = 112.0
        status_code = 503
        h3 = await provider.check_health()
        assert h3.online is False
        assert h3.provider == "gpt_sovits"
        assert calls == 2


@pytest.mark.asyncio
async def test_gpt_sovits_preload_weights_dedup_and_zero_shot() -> None:
    """驗證 preload_character 權重切換順序、重複呼叫去重與 Zero-Shot 免切換模式。"""
    recorded: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append((request.url.path, str(request.url.params.get("weights_path") or "")))
        return httpx.Response(200, json={"message": "success"})

    cards = {
        "kuro": _make_card(
            "kuro",
            gpt_sovits=GPTSoVITSConfig(
                gpt_weights_path="GPT_weights_v2/kuro.ckpt",
                sovits_weights_path="SoVITS_weights_v2/kuro.pth",
            ),
        ),
        "haruka": _make_card(
            "haruka",
            gpt_sovits=GPTSoVITSConfig(
                gpt_weights_path="",
                sovits_weights_path="",
            ),
        ),
    }

    async with httpx.AsyncClient(
        base_url="http://gsv.local:9880",
        transport=httpx.MockTransport(handler),
    ) as client:
        provider = GPTSoVITSProvider(
            base_url="http://gsv.local:9880",
            card_lookup=cards.get,
            client=client,
        )

        # 1. 首次載入 kuro：依序切換 GPT 與 SoVITS 權重
        r1 = await provider.preload_character("kuro")
        assert r1["status"] == "loaded"
        assert r1["changed"] is True
        assert recorded == [
            ("/set_gpt_weights", "GPT_weights_v2/kuro.ckpt"),
            ("/set_sovits_weights", "SoVITS_weights_v2/kuro.pth"),
        ]

        # 2. 再次預熱同權重 kuro：應完全去重，不發額外請求
        r2 = await provider.preload_character("kuro")
        assert r2["status"] == "loaded"
        assert r2["changed"] is False
        assert len(recorded) == 2

        # 3. 切換至 Zero-Shot 角色 haruka：直接回傳成功，不發請求
        r3 = await provider.preload_character("haruka")
        assert r3["status"] == "loaded"
        assert r3["mode"] == "zero_shot"
        assert r3["changed"] is False
        assert len(recorded) == 2


@pytest.mark.asyncio
async def test_gpt_sovits_synthesize_slot_resolution_missing_ref_and_wav_duration() -> None:
    """驗證 tts_slot 解析（含 neutral/default 回退）、缺 ref_audio 攔截與 wave 時長/RTF 計算。"""
    sent_payloads: list[dict[str, Any]] = []
    wav_1_5s = _make_wav_bytes(sample_rate=16000, duration_seconds=1.5)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/tts"
        sent_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, content=wav_1_5s, headers={"content-type": "audio/wav"})

    cards = {
        "kuro": _make_card(
            "kuro",
            gpt_sovits=GPTSoVITSConfig(
                text_lang="zh",
                prompt_lang="zh",
                text_split_method="cut5",
                repetition_penalty=1.4,
                slots={
                    "neutral": GPTSoVITSSlotConfig(
                        ref_audio_path="refs/kuro/neutral.wav",
                        prompt_text="平靜的預設參考文本。",
                    ),
                    "tease": GPTSoVITSSlotConfig(
                        ref_audio_path="refs/kuro/tease.wav",
                        prompt_text="微帶吐槽語氣的參考文本。",
                        prompt_lang="all_zh",
                    ),
                },
            ),
        ),
        "empty_ref": _make_card("empty_ref", gpt_sovits=GPTSoVITSConfig()),
    }

    async with httpx.AsyncClient(
        base_url="http://gsv.local:9880",
        transport=httpx.MockTransport(handler),
    ) as client:
        provider = GPTSoVITSProvider(
            base_url="http://gsv.local:9880",
            card_lookup=cards.get,
            client=client,
        )

        # 1. 命中指定 tts_slot="tease"
        res1 = await provider.synthesize(
            TTSSynthesisRequest(
                character_id="kuro",
                text="這隻蟲終於修好了。",
                emotion="smirk",
                tts_slot="tease",
                top_k=8,
                top_p=0.85,
                temperature=0.7,
                speed=1.05,
            )
        )
        assert res1.ok is True
        assert res1.resolved_slot == "tease"
        assert res1.duration_ms == 1500
        assert res1.synthesis_ms is not None and res1.synthesis_ms >= 0.0
        assert res1.rtf is not None and res1.rtf >= 0.0
        assert len(sent_payloads) == 1
        p1 = sent_payloads[0]
        assert p1["text"] == "這隻蟲終於修好了。"
        assert p1["text_lang"] == "zh"
        assert p1["ref_audio_path"] == "refs/kuro/tease.wav"
        assert p1["prompt_lang"] == "all_zh"
        assert p1["prompt_text"] == "微帶吐槽語氣的參考文本。"
        assert p1["top_k"] == 8
        assert p1["top_p"] == 0.85
        assert p1["temperature"] == 0.7
        assert p1["speed_factor"] == 1.05
        assert p1["text_split_method"] == "cut5"
        assert p1["repetition_penalty"] == 1.4
        assert p1["media_type"] == "wav"
        assert p1["streaming_mode"] is False

        # 2. 找不到槽位 "excited" 時自動退回 "neutral"
        res2 = await provider.synthesize(
            TTSSynthesisRequest(
                character_id="kuro",
                text="測試回退槽位。",
                tts_slot="excited",
            )
        )
        assert res2.ok is True
        assert res2.resolved_slot == "neutral"
        assert sent_payloads[1]["ref_audio_path"] == "refs/kuro/neutral.wav"
        assert sent_payloads[1]["prompt_lang"] == "zh"

        # 3. 完全未設定 ref_audio_path 時不發無效請求並回傳清楚 failure_reason
        res3 = await provider.synthesize(
            TTSSynthesisRequest(
                character_id="empty_ref",
                text="這句不該送出 HTTP。",
                tts_slot="calm",
            )
        )
        assert res3.ok is False
        assert res3.failure_reason == "missing_ref_audio"
        assert "ref_audio_path" in (res3.error_detail or "")
        assert len(sent_payloads) == 2


@pytest.mark.asyncio
async def test_fallback_provider_on_primary_offline_and_400_and_both_down() -> None:
    """驗證主 gpt_sovits 斷線或 400 時自動切換 openai_compat，雙雙離線時優雅降級純文字。"""
    wav_bytes = _make_wav_bytes(sample_rate=16000, duration_seconds=0.5)
    primary_mode = "offline"
    fallback_online = True
    fallback_calls = 0

    def primary_handler(request: httpx.Request) -> httpx.Response:
        if primary_mode == "offline":
            raise httpx.ConnectError("connection refused", request=request)
        if primary_mode == "400":
            return httpx.Response(400, json={"message": "ref_audio_path not found"})
        if request.url.path == "/openapi.json":
            return httpx.Response(200, json={"openapi": "3.1.0"})
        return httpx.Response(200, content=wav_bytes, headers={"content-type": "audio/wav"})

    def fallback_handler(request: httpx.Request) -> httpx.Response:
        nonlocal fallback_calls
        fallback_calls += 1
        if not fallback_online:
            raise httpx.ConnectError("openai unreachable", request=request)
        assert request.url.path == "/v1/audio/speech"
        return httpx.Response(200, content=wav_bytes, headers={"content-type": "audio/wav"})

    card = _make_card(
        "kuro",
        gpt_sovits=GPTSoVITSConfig(
            slots={
                "default": GPTSoVITSSlotConfig(
                    ref_audio_path="refs/kuro/default.wav",
                    prompt_text="預設參考句。",
                )
            }
        ),
    )

    async with (
        httpx.AsyncClient(
            base_url="http://gsv.local:9880",
            transport=httpx.MockTransport(primary_handler),
        ) as gsv_client,
        httpx.AsyncClient(
            base_url="http://openai.local/v1",
            transport=httpx.MockTransport(fallback_handler),
        ) as oai_client,
    ):
        primary = GPTSoVITSProvider(
            base_url="http://gsv.local:9880",
            card_lookup=lambda cid: card if cid == "kuro" else None,
            client=gsv_client,
            health_cache_seconds=0.0,
        )
        fallback = OpenAICompatTTSProvider(
            base_url="http://openai.local/v1",
            api_key="dummy-key",
            model="tts-1",
            voice="alloy",
            client=oai_client,
        )
        wrapper = FallbackTTSProvider(primary=primary, fallback=fallback)

        # 情境 A：主 GPT-SoVITS 斷線 -> 探活標示 fallback_active=True，合成無縫改走備援
        h_a = await wrapper.check_health(force=True)
        assert h_a.online is True
        assert h_a.provider == "gpt_sovits"
        assert h_a.fallback_provider == "openai_compat"
        assert h_a.fallback_active is True

        res_a = await wrapper.synthesize(
            TTSSynthesisRequest(character_id="kuro", text="主線斷線測試")
        )
        assert res_a.ok is True
        assert res_a.active_voice == "alloy"
        assert wrapper.fallback_active is True
        assert fallback_calls == 1

        # 情境 B：主 GPT-SoVITS 回傳 400 -> 單句自動退回備援成功
        primary_mode = "400"
        res_b = await wrapper.synthesize(
            TTSSynthesisRequest(character_id="kuro", text="主線 400 測試")
        )
        assert res_b.ok is True
        assert res_b.active_voice == "alloy"
        assert wrapper.fallback_active is True
        assert fallback_calls == 2

        # 情境 C：主備援雙雙失敗 -> 優雅降級為純文字（ok=False，不拋異常）
        primary_mode = "offline"
        fallback_online = False
        res_c = await wrapper.synthesize(
            TTSSynthesisRequest(character_id="kuro", text="雙雙離線測試")
        )
        assert res_c.ok is False
        assert res_c.failure_reason == "offline"
        assert "gpt_sovits" in (res_c.error_detail or "")
        assert "openai_compat" in (res_c.error_detail or "")
        assert wrapper.fallback_active is False


def test_tts_factory_and_status_capabilities_fallback_fields(tmp_path: Path) -> None:
    """驗證 create_tts_provider 各組合與 /api/tts/status、/api/capabilities 補齊備援狀態欄位。"""
    base_kwargs: dict[str, Any] = {
        "_env_file": None,
        "project_root": tmp_path,
        "characters_dir": Path(__file__).resolve().parents[1] / "characters",
        "db_path": tmp_path / "nyx.db",
        "llm_ops_db_path": tmp_path / "llm_ops.db",
        "agent_db_path": tmp_path / "agent.db",
        "media_dir": tmp_path / "media",
        "enable_web_tools": False,
        "enable_nas_tools": False,
    }

    # 1. 工廠相容性驗證：disabled / genie / openai_compat / gpt_sovits + fallback
    assert isinstance(create_tts_provider(Settings(tts_enabled=False, **base_kwargs)), DisabledTTSProvider)
    assert isinstance(
        create_tts_provider(
            Settings(
                tts_enabled=True,
                tts_provider="genie",
                tts_fallback_provider="disabled",
                tts_base_url="http://127.0.0.1:8810",
                **base_kwargs,
            )
        ),
        TTSClient,
    )
    assert isinstance(
        create_tts_provider(
            Settings(
                tts_enabled=True,
                tts_provider="openai_compat",
                tts_fallback_provider="disabled",
                tts_base_url="http://127.0.0.1:8880/v1",
                **base_kwargs,
            )
        ),
        OpenAICompatTTSProvider,
    )
    wrapped = create_tts_provider(
        Settings(
            tts_enabled=True,
            tts_provider="gpt_sovits",
            tts_base_url="http://127.0.0.1:9880",
            tts_fallback_provider="openai_compat",
            tts_openai_base_url="http://127.0.0.1:8880/v1",
            **base_kwargs,
        )
    )
    assert isinstance(wrapped, FallbackTTSProvider)
    assert wrapped.provider_name == "gpt_sovits"
    assert wrapped.fallback_provider_name == "openai_compat"

    # 2. 透過 FastAPI TestClient 驗證 /api/tts/status 與 /api/capabilities 欄位
    def offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("gsv offline", request=request)

    gsv_primary = GPTSoVITSProvider(
        base_url="http://gsv.local:9880",
        client=httpx.AsyncClient(
            base_url="http://gsv.local:9880",
            transport=httpx.MockTransport(offline_handler),
        ),
    )
    oai_fallback = OpenAICompatTTSProvider(
        base_url="http://openai.local/v1",
        voice="nova",
    )
    fb_provider = FallbackTTSProvider(primary=gsv_primary, fallback=oai_fallback)

    app = create_app(
        settings=Settings(tts_enabled=True, **base_kwargs),
        tts_client=fb_provider,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    with TestClient(app) as client:
        status_resp = client.get("/api/tts/status")
        assert status_resp.status_code == 200
        status_body = status_resp.json()
        assert status_body["provider"] == "gpt_sovits"
        assert status_body["fallback_provider"] == "openai_compat"
        assert status_body["fallback_active"] is True
        assert status_body["online"] is True

        cap_resp = client.get("/api/capabilities")
        assert cap_resp.status_code == 200
        tts_cap = cap_resp.json()["tts"]
        assert tts_cap["provider"] == "gpt_sovits"
        assert tts_cap["fallback_provider"] == "openai_compat"
        assert tts_cap["fallback_active"] is True
        assert tts_cap["available"] is True
