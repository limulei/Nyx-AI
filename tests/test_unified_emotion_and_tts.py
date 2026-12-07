"""Phase E1 離線測試：統一情緒 SSOT、串流切句轉折、TTSClient、短效快取與 FastAPI/WS 整合。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, iter_speech_chunks
from nyx.tts import InMemoryAudioCache, TTSClient, TTSSynthesisRequest
from nyx.web.app import create_app


class _ScriptedLLMProvider(BaseLLMProvider):
    """可依腳本逐片串流輸出測試文字（含段內情緒轉折）的離線 Mock Provider。"""

    def __init__(self, deltas: list[str]) -> None:
        self._deltas = list(deltas)

    @property
    def provider_name(self) -> str:
        return "mock_emotion"

    @property
    def model_name(self) -> str:
        return "mock-emotion-1"

    async def generate(
        self,
        messages: Any,
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        return "".join(self._deltas)

    async def stream(
        self,
        messages: Any,
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        for delta in self._deltas:
            yield delta


async def _async_stream(items: list[str]) -> AsyncIterator[str]:
    for item in items:
        yield item


# =============================================================================
# 1. SSOT 雙層映射與多角色擴充測試
# =============================================================================


def test_ssot_default_characters_and_fallback_chain() -> None:
    """驗證預設角色卡（kuro）之 Live2D 基線、雙層映射、別名與未知標籤安全降級。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)

    # _emotions_default.toml 應被自動排除於角色列表之外，且包含預設角色 kuro
    assert "_emotions_default" not in registry.ids()
    assert "kuro" in registry.ids()

    # 黑曜（kuro）：角色專屬配方 + 繼承 + 共用槽位
    kuro_smirk = registry.resolve_emotion("kuro", "SMIRK")
    assert kuro_smirk.resolved_tag == "smirk"
    assert kuro_smirk.expression is None
    assert kuro_smirk.tts_slot == "tease"
    assert kuro_smirk.au_delta["ParamMouthForm"] == 0.55

    kuro_deadpan = registry.resolve_emotion("kuro", "deadpan")
    assert kuro_deadpan.tts_slot == "calm"

    kuro_sigh = registry.resolve_emotion("kuro", "sigh")
    assert kuro_sigh.expression == "sad"  # 繼承全域 sad
    assert kuro_sigh.tts_slot == "sigh"

    # 別名對照：annoyed -> angry
    kuro_alias = registry.resolve_emotion("kuro", "annoyed")
    assert kuro_alias.resolved_tag == "angry"
    assert kuro_alias.expression == "angry"
    assert kuro_alias.tts_slot == "angry"

    # 未知標籤安全降級至該角色 neutral 基線
    kuro_unknown = registry.resolve_emotion("kuro", "totally_unknown_tag")
    assert kuro_unknown.resolved_tag == "neutral"
    assert kuro_unknown.vad == (0.0, -0.1, 0.2)
    assert kuro_unknown.tts_slot == "calm"

    # 驗證匯出的 Live2D SSOT profile 欄位契約
    profile = registry.build_live2d_profile("kuro")
    assert profile["character_id"] == "kuro"
    assert profile["model_id"] == "v0_4"
    assert profile["baseline_vad"] == [0.0, -0.1, 0.2]
    assert profile["idle_reset_delay_ms"] == 30000
    assert "smirk" in profile["recipes"]
    assert profile["tts_slot_map"]["smirk"] == "tease"
    assert profile["aliases"]["normal"] == "neutral"


def test_ssot_zero_code_fourth_character_and_transition_vad(tmp_path: Path) -> None:
    """驗證新增第 4 角色卡零改碼自動繼承，以及依 VAD 距離判定 soft / sharp_shift。"""
    (tmp_path / "nova.toml").write_text(
        """
character_id = "nova"
name = "諾娃 (Nova)"
tagline = "測試第四角色"
persona = "你是諾娃。"
speaking_rules = ["使用繁體中文"]

[emotion]
enabled = true
allowed_tags = ["NEUTRAL", "CALM_SMILE", "FURY"]
rule = "句首加 [EMO:標籤]"

[live2d]
model_id = "v0_5"
baseline_vad = [0.1, 0.0, 0.1]

[emotion.mappings.calm_smile]
inherits = "happy"
tts_slot = "warm"
vad = [0.4, 0.1, 0.1]

[emotion.mappings.fury]
inherits = "angry"
tts_slot = "angry"
vad = [-0.8, 0.85, 0.6]

[voice]
enabled = true
default_slot = "calm"
temperature = 0.65
top_k = 6

[[few_shot_examples]]
user = "嗨"
assistant = "[EMO:NEUTRAL] 嗨。"
""",
        encoding="utf-8",
    )

    registry = load_characters(tmp_path)
    assert registry.ids() == ["nova"]
    card = registry.get("nova")
    resolver = registry.emotion_resolver

    profile = registry.build_live2d_profile("nova")
    assert profile["model_id"] == "v0_5"
    assert profile["recipes"]["calm_smile"]["expression"] == "happy"
    assert profile["recipes"]["calm_smile"]["vad"] == [0.4, 0.1, 0.1]

    # 溫和轉折：neutral (0.1, 0.0) -> calm_smile (0.4, 0.1)，VAD 距離 ~0.316 < 0.7 -> soft
    pause_soft, trans_soft = resolver.compute_transition(
        card,
        current_emotion="neutral",
        next_emotion="calm_smile",
        boundary_kind="emotion_shift",
    )
    assert trans_soft == "soft"
    assert pause_soft == 320

    # 劇烈反轉：calm_smile (0.4, 0.1) -> fury (-0.8, 0.85)，VAD 距離 ~1.415 >= 0.7 -> sharp_shift
    pause_sharp, trans_sharp = resolver.compute_transition(
        card,
        current_emotion="calm_smile",
        next_emotion="fury",
        boundary_kind="emotion_shift",
    )
    assert trans_sharp == "sharp_shift"
    assert pause_sharp == 380

    # 句尾 final -> 0ms
    assert resolver.compute_transition(
        card, current_emotion="fury", next_emotion=None, boundary_kind="final"
    ) == (0, "none")


# =============================================================================
# 2. SpeechStreamChunker 升級欄位與段內情緒轉折測試
# =============================================================================


async def test_chunker_metadata_inheritance_and_mid_paragraph_shift() -> None:
    """驗證 chunk_id 遞增、emotion=None 繼承 effective_emotion、以及段內情緒轉折標記。"""
    deltas = [
        "[EMO:SIGH] 恭喜，你又刷新了紀錄。",
        "算了先從最簡單的開始，",
        "[EMO:SMIRK] 不然明天又要熬夜啦！",
    ]
    chunks = [c async for c in iter_speech_chunks(_async_stream(deltas), min_chars=6)]

    assert len(chunks) == 3
    assert [c.chunk_id for c in chunks] == [1, 2, 3]

    # 第 1 句：顯式 sigh
    assert chunks[0].emotion == "sigh"
    assert chunks[0].effective_emotion == "sigh"
    assert chunks[0].boundary_kind == "strong"

    # 第 2 句：無新標籤（Live2D 不重置），但 TTS 繼承 sigh，且結尾遇見 SMIRK 標記為 emotion_shift
    assert chunks[1].emotion is None
    assert chunks[1].effective_emotion == "sigh"
    assert chunks[1].boundary_kind == "emotion_shift"
    assert chunks[1].next_emotion == "smirk"

    # 第 3 句：顯式 smirk，串流結束為 final，pause_after_ms == 0
    assert chunks[2].emotion == "smirk"
    assert chunks[2].effective_emotion == "smirk"
    assert chunks[2].boundary_kind == "final"
    assert chunks[2].pause_after_ms == 0


# =============================================================================
# 3. InMemoryAudioCache 容量、TTL 與打斷清理測試
# =============================================================================


def test_audio_cache_ttl_eviction_and_turn_delete() -> None:
    """驗證短效音訊快取之 TTL 過期、筆數／位元組淘汰與依 turn_id 清除。"""
    now = [100.0]
    cache = InMemoryAudioCache(
        ttl_seconds=10.0,
        max_items=2,
        max_total_bytes=2048,
        clock=lambda: now[0],
    )

    a1 = cache.put(b"1" * 600, turn_id="t1", chunk_id=1, duration_ms=500)
    a2 = cache.put(b"2" * 600, turn_id="t1", chunk_id=2, duration_ms=600)
    assert cache.item_count == 2
    assert cache.get(a1.audio_id) is not None

    # 寫入第 3 筆超過 max_items=2，應淘汰最舊的 a1
    a3 = cache.put(b"3" * 600, turn_id="t2", chunk_id=1, duration_ms=700)
    assert cache.get(a1.audio_id) is None
    assert cache.get(a2.audio_id) is not None
    assert cache.get(a3.audio_id) is not None

    # 模擬 Barge-in 打斷清除 t1
    removed = cache.delete_turn("t1")
    assert removed == 1
    assert cache.get(a2.audio_id) is None
    assert cache.get(a3.audio_id) is not None

    # 模擬超過 TTL 10 秒自動失效
    now[0] = 115.0
    assert cache.get(a3.audio_id) is None
    assert cache.item_count == 0


# =============================================================================
# 4. TTSClient 離線 MockTransport 測試
# =============================================================================


async def test_tts_client_health_preload_synthesize_and_fallback() -> None:
    """驗證 TTSClient 健康快取、503 夜間卸載、POST /tts 參數透傳與 422 降級處理。"""
    calls: list[tuple[str, str, dict[str, Any] | None]] = []
    mode = {"health": 200, "tts": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, body))

        if request.url.path == "/health":
            if mode["health"] == 503:
                return httpx.Response(503, json={"status": "unloaded", "loaded_characters": []})
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "loaded_character_id": "kuro",
                    "loaded_characters": ["kuro", "haruka", "rin"],
                    "active_voice": "feibi",
                    "active_language": "zh",
                    "available_slots": ["default"],
                    "queue_depth": 0,
                    "memory_mb": 1245.5,
                },
            )

        if request.url.path == "/admin/load":
            return httpx.Response(
                200,
                json={"status": "ok", "loaded_character_id": "kuro", "active_voice": "feibi"},
            )

        if request.url.path == "/tts":
            if mode["tts"] == 422:
                return httpx.Response(422, json={"detail": "不支援純英文輸入"})
            if mode["tts"] == 503:
                return httpx.Response(503, json={"detail": "model unloaded"})
            return httpx.Response(
                200,
                content=b"RIFF_FAKE_WAV_DATA",
                headers={
                    "Content-Type": "audio/wav",
                    "X-Audio-Duration-Ms": "1280",
                    "X-Synthesis-Ms": "740.5",
                    "X-RTF": "0.58",
                    "X-Resolved-Emotion": "smirk",
                    "X-Resolved-Slot": "default",
                    "X-Active-Voice": "feibi",
                },
            )

        return httpx.Response(404)

    now = [10.0]
    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tts = TTSClient(
        base_url="http://genie-tts.local:8810",
        enabled=True,
        health_cache_seconds=10.0,
        client=mock_http,
        clock=lambda: now[0],
    )

    try:
        # 1. 健康檢查與快取命中
        h1 = await tts.check_health()
        assert h1.online is True
        assert h1.active_voice == "feibi"
        assert h1.memory_mb == 1245.5
        h2 = await tts.check_health()
        assert h2.online is True
        assert sum(1 for _, p, _ in calls if p == "/health") == 1  # 快取命中

        # 2. 預熱角色
        preload = await tts.preload_character("kuro", voice="kuro")
        assert preload["status"] == "loaded"
        assert preload["active_voice"] == "feibi"

        # 3. 正常合成 + 參數透傳
        res = await tts.synthesize(
            TTSSynthesisRequest(
                character_id="kuro",
                text="總算搞定了，算你還有點耐心。",
                emotion="slight_smile",
                tts_slot="warm",
                temperature=0.7,
                top_k=8,
                target_lufs=-18.0,
            )
        )
        assert res.ok is True
        assert res.audio_bytes == b"RIFF_FAKE_WAV_DATA"
        assert res.duration_ms == 1280
        assert res.rtf == 0.58
        assert res.resolved_slot == "default"
        tts_req_body = [b for _, p, b in calls if p == "/tts"][-1]
        assert tts_req_body is not None
        assert tts_req_body["tts_slot"] == "warm"
        assert tts_req_body["temperature"] == 0.7
        assert tts_req_body["top_k"] == 8

        # 4. 422 單句不支援 -> unsupported_text（不誤判整台離線）
        mode["tts"] = 422
        res_422 = await tts.synthesize(TTSSynthesisRequest(character_id="kuro", text="Python"))
        assert res_422.ok is False
        assert res_422.failure_reason == "unsupported_text"

        # 5. 503 夜間卸載 -> offline 並立即標記健康快取離線
        mode["health"] = 503
        mode["tts"] = 503
        res_503 = await tts.synthesize(TTSSynthesisRequest(character_id="kuro", text="晚安"))
        assert res_503.ok is False
        assert res_503.failure_reason == "offline"

        h_night = await tts.check_health()
        assert h_night.online is False
        assert h_night.night_mode_unloaded is True
    finally:
        await mock_http.aclose()


# =============================================================================
# 5. FastAPI REST + WebSocket 統一事件流整合測試
# =============================================================================


def test_web_api_emotion_profile_tts_stream_fallback_and_cancel(tmp_path: Path) -> None:
    """驗證 REST SSOT 端點、WS chunk/audio_ready/tts_fallback 事件流、快取讀取與打斷。"""
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_e1.db",
        media_dir=tmp_path / "media",
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_trend_radar=False,
    )

    synth_counter = {"n": 0}
    tts_state = {"online": True, "fail_second_422": False}

    def tts_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            if not tts_state["online"]:
                return httpx.Response(503, json={"status": "unloaded", "loaded_characters": []})
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "loaded_character_id": "kuro",
                    "loaded_characters": ["kuro", "haruka", "rin"],
                    "active_voice": "feibi",
                    "active_language": "zh",
                    "available_slots": ["default"],
                    "queue_depth": 0,
                    "memory_mb": 1200.0,
                },
            )
        if request.url.path == "/admin/load":
            return httpx.Response(
                200, json={"status": "ok", "loaded_character_id": "kuro", "active_voice": "feibi"}
            )
        if request.url.path == "/tts":
            synth_counter["n"] += 1
            if tts_state["fail_second_422"] and synth_counter["n"] == 2:
                return httpx.Response(422, json={"detail": "unsupported"})
            return httpx.Response(
                200,
                content=f"WAV_{synth_counter['n']}".encode(),
                headers={
                    "Content-Type": "audio/wav",
                    "X-Audio-Duration-Ms": str(900 + synth_counter["n"] * 100),
                    "X-Synthesis-Ms": "500.0",
                    "X-RTF": "0.55",
                    "X-Resolved-Slot": "default",
                },
            )
        return httpx.Response(404)

    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(tts_handler))
    mock_tts = TTSClient(
        base_url="http://mock-tts.local:8810",
        enabled=True,
        health_cache_seconds=0.0,
        client=mock_http,
    )
    mock_llm = _ScriptedLLMProvider(
        [
            "[EMO:SIGH] 恭喜，你又成功刷新了紀錄。",
            "[EMO:SMIRK] 不過這次倒是有點長進呢！",
        ]
    )

    app = create_app(
        settings=settings,
        provider=mock_llm,
        summarizer_provider=mock_llm,
        tts_client=mock_tts,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 1. GET /api/characters 包含擴充能力欄位
        chars_resp = client.get("/api/characters")
        assert chars_resp.status_code == 200
        kuro_entry = next(
            c for c in chars_resp.json()["characters"] if c["character_id"] == "kuro"
        )
        assert kuro_entry["has_live2d"] is True
        assert kuro_entry["has_voice"] is True
        assert "smirk" in kuro_entry["allowed_emotions"]

        # 2. GET /api/characters/{id}/emotion-profile
        prof_resp = client.get("/api/characters/kuro/emotion-profile")
        assert prof_resp.status_code == 200
        prof = prof_resp.json()
        assert prof["baseline_vad"] == [0.0, -0.1, 0.2]
        assert prof["recipes"]["smirk"]["au_delta"]["ParamMouthForm"] == 0.55
        assert client.get("/api/characters/unknown_x/emotion-profile").status_code == 404

        # 3. GET /api/tts/status & POST /api/tts/preload/kuro
        status_resp = client.get("/api/tts/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["online"] is True

        preload_resp = client.post("/api/tts/preload/kuro")
        assert preload_resp.status_code == 200
        assert preload_resp.json()["status"] == "loaded"

        # 4. WS 正常串流：2 句情緒劇烈轉折（sigh -> smirk，VAD 距離 > 0.7 -> sharp_shift）+ audio_ready
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "我終於寫完報告了"})

            events: list[dict[str, Any]] = []
            audio_events: list[dict[str, Any]] = []
            got_done = False
            while not (got_done and len(audio_events) == 2):
                ev = ws.receive_json()
                events.append(ev)
                if ev["type"] == "audio_ready":
                    audio_events.append(ev)
                elif ev["type"] == "done":
                    got_done = True

            chunk_events = [e for e in events if e["type"] == "chunk"]
            done_events = [e for e in events if e["type"] == "done"]
            assert len(chunk_events) == 2
            assert len(done_events) == 1
            assert done_events[0]["chunks_count"] == 2
            assert done_events[0]["tts_expected"] is True

            # 第 1 句為 sigh -> smirk 劇烈轉折
            assert chunk_events[0]["chunk_id"] == 1
            assert chunk_events[0]["emotion"] == "sigh"
            assert chunk_events[0]["tts_slot"] == "sigh"
            assert chunk_events[0]["tts_expected"] is True
            assert chunk_events[0]["transition"] == "sharp_shift"
            assert chunk_events[0]["pause_after_ms"] == 380

            # 第 2 句為 final
            assert chunk_events[1]["chunk_id"] == 2
            assert chunk_events[1]["emotion"] == "smirk"
            assert chunk_events[1]["tts_slot"] == "tease"
            assert chunk_events[1]["pause_after_ms"] == 0

            # 驗證兩段 audio_ready 保序且可由 HTTP GET 取得 WAV
            assert [a["chunk_id"] for a in audio_events] == [1, 2]
            audio_resp = client.get(audio_events[0]["audio_url"])
            assert audio_resp.status_code == 200
            assert audio_resp.content == b"WAV_1"
            assert audio_resp.headers["cache-control"] == "no-store"
            assert audio_resp.headers["x-audio-duration-ms"] == "1000"

            # 測試 cancel 事件
            ws.send_json({"type": "cancel"})
            cancel_ev = ws.receive_json()
            assert cancel_ev["type"] == "cancelled"

        # 5. 單句 422 失敗時推送 tts_fallback，不阻塞其他句
        synth_counter["n"] = 0
        tts_state["fail_second_422"] = True
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "再試一次"})
            collected: list[dict[str, Any]] = []
            tts_results = 0
            got_done_2 = False
            while not (got_done_2 and tts_results == 2):
                ev = ws.receive_json()
                collected.append(ev)
                if ev["type"] in ("audio_ready", "tts_fallback"):
                    tts_results += 1
                elif ev["type"] == "done":
                    got_done_2 = True
            assert any(e["type"] == "audio_ready" and e["chunk_id"] == 1 for e in collected)
            fb = next(e for e in collected if e["type"] == "tts_fallback")
            assert fb["chunk_id"] == 2
            assert fb["reason"] == "unsupported_text"

        # 6. 夜間卸載（503）自動降級：tts_expected=False，不發送任何 /tts 請求
        tts_state["online"] = False
        before_calls = synth_counter["n"]
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "深夜測試"})
            night_events: list[dict[str, Any]] = []
            while True:
                ev = ws.receive_json()
                night_events.append(ev)
                if ev["type"] == "done":
                    break
            night_chunks = [e for e in night_events if e["type"] == "chunk"]
            assert len(night_chunks) == 2
            assert all(c["tts_expected"] is False for c in night_chunks)
            assert synth_counter["n"] == before_calls


def test_live2d_static_assets_and_frontend_audio_scheduler_hooks(tmp_path: Path) -> None:
    """驗證 /static/live2d/* 靜態資產可正常下載，且 index.html 已接齊 Live2D 與 Web Audio 排程鉤子。"""
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "nyx_e4.db",
        media_dir=tmp_path / "media",
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_trend_radar=False,
    )
    app = create_app(
        settings=settings,
        provider=_ScriptedLLMProvider(["[EMO:NEUTRAL] 測試"]),
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 1. Live2D 打包檔必可由 /static 正常讀取；專有 SDK 與選配模型僅於存在時檢查 200
        resp_bundle = client.get("/static/live2d/nyx-live2d.es.js")
        assert resp_bundle.status_code == 200
        assert len(resp_bundle.content) > 100

        static_root = settings.project_root / "static"
        for rel_file, asset_path in (
            ("live2d/lib/live2dcubismcore.min.js", "/static/live2d/lib/live2dcubismcore.min.js"),
            ("live2d/models/v0_4/model.model3.json", "/static/live2d/models/v0_4/model.model3.json"),
        ):
            if (static_root / rel_file).is_file():
                resp = client.get(asset_path)
                assert resp.status_code == 200, f"靜態資產讀取失敗：{asset_path}"
                assert len(resp.content) > 100

        # 2. index.html 包含 Live2D 掛載與 Web Audio 排程同步契約
        html = client.get("/").text
        for token in (
            "/static/live2d/lib/live2dcubismcore.min.js",
            "/static/live2d/nyx-live2d.es.js",
            "loadEmotionProfile",
            "attachAudioNode",
            "applySpeechChunk",
            "notifySpeechEnded",
            "interruptSpeech",
            "audio_ready",
            "tts_fallback",
            "/api/tts/status",
            "/api/tts/preload/",
        ):
            assert token in html, f"index.html 缺少預期整合鉤子：{token}"
