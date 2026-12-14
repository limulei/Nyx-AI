"""bibibobo 純 Python 零依賴語音合成引擎與角色音色綁定管理。

改寫自 hakihakii/bibibobo（https://github.com/hakihakii/bibibobo）之 `bibibobo.js` 核心演算法：
鋸齒波 (polyBLEP) → 雙帶通共振峰濾波器 → 按字哈希音高與口型 → 標點語氣 → 16-bit WAV。
作為 Nyx 的超輕量低消耗 TTS 供應商與備援方案，零外部依賴、免側車即可即時發聲。

Upstream Attribution & License (MIT License):
Copyright (c) hakihakii (https://github.com/hakihakii/bibibobo)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import struct
import time
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nyx.tts.base import BaseTTSProvider
from nyx.tts.gpt_sovits import measure_wav_duration_ms

if TYPE_CHECKING:
    from nyx.tts.client import TTSHealthStatus, TTSSynthesisRequest, TTSSynthesisResult

TAU = math.pi * 2.0
VOWELS: tuple[tuple[float, float], ...] = (
    (800.0, 1200.0),
    (400.0, 2200.0),
    (350.0, 800.0),
    (600.0, 1700.0),
    (300.0, 2600.0),
)

_SENTENCE_RE = re.compile(r"[^？?！!。.，,、；;…\n]+[？?！!。.，,、；;…]*")
_SYLLABLE_RE = re.compile(r"[A-Za-z_/.0-9]+|[\u4e00-\u9fff]")

# 常見 tts_slot 或小寫情緒名稱對應至黑曜 6 種標準情緒鍵
_EMOTION_ALIAS_MAP: dict[str, str] = {
    "CALM": "NEUTRAL",
    "NORMAL": "NEUTRAL",
    "DEFAULT": "NEUTRAL",
    "SAD": "SIGH",
    "UPSET": "SIGH",
    "TEASE": "SMIRK",
    "PLAYFUL": "SMIRK",
    "WARM": "SLIGHT_SMILE",
    "HAPPY": "SLIGHT_SMILE",
    "SMILE": "SLIGHT_SMILE",
    "THINKING": "SERIOUS",
    "ANGRY": "SERIOUS",
}

# 內建黑曜 (kuro) 綁定參數（來自 kuro_bibibobo_voice (1).json）
BUILTIN_KURO_VOICE: dict[str, Any] = {
    "character_id": "kuro",
    "name": "黑曜 (Kuro)",
    "engine": "bibibobo",
    "default_emotion": "NEUTRAL",
    "emotions": {
        "NEUTRAL": {
            "scale": [59, 61, 64, 66],
            "formant": 1.0,
            "step": 0.14,
            "maxDur": 0.145,
            "hold": 0.72,
            "chirp": 0.4,
            "fall": 0.5,
            "gain": 0.2,
            "gap": 0.22,
        },
        "SIGH": {
            "scale": [60, 62, 65, 67],
            "formant": 1.0,
            "step": 0.14,
            "maxDur": 0.145,
            "hold": 0.72,
            "chirp": 0.0,
            "fall": -2.0,
            "gain": 0.16,
            "gap": 0.22,
        },
        "SMIRK": {
            "scale": [63, 65, 68, 70],
            "formant": 1.06,
            "step": 0.14,
            "maxDur": 0.145,
            "hold": 0.72,
            "chirp": 1.1,
            "fall": 1.0,
            "gain": 0.26,
            "gap": 0.22,
        },
        "DEADPAN": {
            "scale": [58, 60, 63, 65],
            "formant": 1.0,
            "step": 0.14,
            "maxDur": 0.145,
            "hold": 0.72,
            "chirp": 0.4,
            "fall": 0.5,
            "gain": 0.2,
            "gap": 0.22,
        },
        "SLIGHT_SMILE": {
            "scale": [61, 63, 66, 68],
            "formant": 1.07,
            "step": 0.14,
            "maxDur": 0.145,
            "hold": 0.72,
            "chirp": 0.7,
            "fall": 0.8,
            "gain": 0.22,
            "gap": 0.22,
        },
        "SERIOUS": {
            "scale": [59, 61, 64, 66],
            "formant": 1.0,
            "step": 0.14,
            "maxDur": 0.145,
            "hold": 0.72,
            "chirp": 0.0,
            "fall": 0.2,
            "gain": 0.18,
            "gap": 0.22,
        },
    },
}

# 內建未綁定角色預設參數（來自 kuro_bibibobo_voice (2).json）
BUILTIN_DEFAULT_VOICE: dict[str, Any] = {
    "character_id": "_default",
    "name": "預設通用聲線",
    "engine": "bibibobo",
    "default_emotion": "NEUTRAL",
    "emotions": {
        "NEUTRAL": {
            "scale": [57, 59, 62, 64],
            "formant": 0.88,
            "step": 0.145,
            "maxDur": 0.16,
            "hold": 0.72,
            "chirp": 0.0,
            "fall": -1.5,
            "gain": 0.17,
            "gap": 0.2,
        },
        "SIGH": {
            "scale": [52, 55, 57, 59],
            "formant": 0.8,
            "step": 0.175,
            "maxDur": 0.21,
            "hold": 0.78,
            "chirp": -0.4,
            "fall": -3.5,
            "gain": 0.16,
            "gap": 0.28,
        },
        "SMIRK": {
            "scale": [59, 62, 64, 67],
            "formant": 0.96,
            "step": 0.135,
            "maxDur": 0.14,
            "hold": 0.68,
            "chirp": 0.9,
            "fall": 1.0,
            "gain": 0.17,
            "gap": 0.18,
        },
        "DEADPAN": {
            "scale": [55, 57, 58, 60],
            "formant": 0.84,
            "step": 0.15,
            "maxDur": 0.13,
            "hold": 0.6,
            "chirp": 0.0,
            "fall": -0.5,
            "gain": 0.16,
            "gap": 0.22,
        },
        "SLIGHT_SMILE": {
            "scale": [57, 60, 62, 64, 67],
            "formant": 0.92,
            "step": 0.15,
            "maxDur": 0.17,
            "hold": 0.76,
            "chirp": 0.4,
            "fall": -0.5,
            "gain": 0.17,
            "gap": 0.22,
        },
        "SERIOUS": {
            "scale": [53, 55, 58, 60],
            "formant": 0.82,
            "step": 0.13,
            "maxDur": 0.14,
            "hold": 0.68,
            "chirp": 0.0,
            "fall": -2.0,
            "gain": 0.19,
            "gap": 0.2,
        },
    },
}


def _hash_token(token: str) -> int:
    h = 7
    for ch in token:
        h = (h * 31 + ord(ch)) % 9973
    return h


def _mtof(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def _normalize_emotion_params(raw: dict[str, Any]) -> dict[str, Any]:
    """正規化並驗證單一情緒聲線參數。"""
    scale_raw = raw.get("scale", [57, 59, 62, 64])
    scale = [int(x) for x in scale_raw if isinstance(x, (int, float)) and 24 <= x <= 108]
    if not scale:
        scale = [57, 59, 62, 64]
    return {
        "scale": scale,
        "formant": max(0.4, min(2.0, float(raw.get("formant", 0.9)))),
        "step": max(0.05, min(0.5, float(raw.get("step", 0.145)))),
        "maxDur": max(0.04, min(0.5, float(raw.get("maxDur", 0.16)))),
        "hold": max(0.2, min(1.0, float(raw.get("hold", 0.72)))),
        "chirp": max(-6.0, min(6.0, float(raw.get("chirp", 0.0)))),
        "fall": max(-12.0, min(12.0, float(raw.get("fall", -1.5)))),
        "gain": max(0.02, min(0.5, float(raw.get("gain", 0.17)))),
        "gap": max(0.04, min(1.0, float(raw.get("gap", 0.20)))),
    }


def normalize_voice_profile(raw: dict[str, Any], *, target_id: str) -> dict[str, Any]:
    """驗證並正規化一整份 bibibobo 角色音色 JSON。"""
    if not isinstance(raw, dict):
        raise ValueError("音色設定必須為 JSON 物件")

    emotions_raw = raw.get("emotions")
    if isinstance(emotions_raw, dict) and emotions_raw:
        emotions = {
            str(k).strip().upper(): _normalize_emotion_params(v)
            for k, v in emotions_raw.items()
            if isinstance(v, dict)
        }
    elif "scale" in raw:
        # 容許直接上傳單一聲線物件
        emotions = {"NEUTRAL": _normalize_emotion_params(raw)}
    else:
        raise ValueError("音色 JSON 缺少有效的 emotions 物件或 scale 欄位")

    if not emotions:
        raise ValueError("emotions 不可為空")

    default_emo = str(raw.get("default_emotion", "NEUTRAL")).strip().upper()
    if default_emo not in emotions:
        default_emo = "NEUTRAL" if "NEUTRAL" in emotions else next(iter(emotions.keys()))

    return {
        "character_id": target_id,
        "name": str(raw.get("name") or target_id),
        "engine": "bibibobo",
        "default_emotion": default_emo,
        "emotions": emotions,
    }


def synth_bibibobo_wav(
    text: str,
    voice_params: dict[str, Any],
    *,
    sample_rate: int = 22050,
) -> bytes:
    """將文字依 bibibobo 參數即時合成為 16-bit 單聲道 WAV 位元組。"""
    v = _normalize_emotion_params(voice_params)
    scale: list[int] = v["scale"]
    formant: float = v["formant"]
    step: float = v["step"]
    max_dur: float = v["maxDur"]
    hold: float = v["hold"]
    chirp: float = v["chirp"]
    fall: float = v["fall"]
    gain: float = v["gain"]
    gap: float = v["gap"]

    sentences: list[tuple[str, list[str]]] = []
    for seg in _SENTENCE_RE.findall(text):
        tk = _SYLLABLE_RE.findall(seg)
        if tk:
            sentences.append((seg, tk))

    if not sentences:
        # 沒有可發聲字元時回傳極短靜音 WAV
        return _pack_wav([0.0] * int(sample_rate * 0.05), sample_rate)

    total_sec = sum(len(tk) * step + gap for _, tk in sentences) + 0.30
    out_len = max(1, int(math.ceil(total_sec * sample_rate)))
    out = [0.0] * out_len

    inv_sr = 1.0 / sample_rate
    max_fc = sample_rate / 6.0
    pi_over_sr = math.pi / sample_rate
    t = 0.02

    for seg_text, tk in sentences:
        ask = seg_text.endswith(("？", "?"))
        shout = ("！" in seg_text) or ("!" in seg_text)
        sad = seg_text.endswith(("……", "...", "…"))
        tk_len = len(tk)
        pitch_offset = (3 if shout else 0) - (3 if sad else 0)

        for idx, token in enumerate(tk):
            is_last = idx == tk_len - 1
            h = _hash_token(token)
            midi = scale[h % len(scale)] + pitch_offset
            dur = min(step * hold, max_dur) + (0.1 if is_last and (ask or shout or sad) else 0.0)
            glide = 5.0 if (is_last and ask) else (-4.0 if (is_last and sad) else (fall if is_last else 0.0))
            va, vb = VOWELS[h % len(VOWELS)]

            fc1 = min(va * formant, max_fc)
            fc2 = min(vb * formant, max_fc)
            f1_coeff = 2.0 * math.sin(pi_over_sr * fc1)
            f2_coeff = 2.0 * math.sin(pi_over_sr * fc2)

            start = int((t + idx * step) * sample_rate)
            n = int(dur * sample_rate)
            if start >= out_len or n <= 0:
                continue
            limit = min(n, out_len - start)

            ph = 0.0
            lp1 = 0.0
            bp1 = 0.0
            lp2 = 0.0
            bp2 = 0.0
            inv_dur = 1.0 / dur if dur > 0 else 0.0

            for i in range(limit):
                x = i * inv_sr
                pitch = _mtof(midi + glide * (x * inv_dur) + chirp * math.exp(-x * 30.0)) * (
                    1.0 + 0.012 * math.sin(TAU * 6.0 * x)
                )
                dt = pitch * inv_sr
                ph += dt
                if ph >= 1.0:
                    ph -= 1.0
                s = 2.0 * ph - 1.0
                if ph < dt:
                    u = ph / dt
                    s -= u + u - u * u - 1.0
                elif ph > 1.0 - dt:
                    u = (ph - 1.0) / dt
                    s -= u * u + u + u + 1.0

                hp1 = s - lp1 - bp1 * 0.25
                bp1 += f1_coeff * hp1
                lp1 += f1_coeff * bp1

                hp2 = s - lp2 - bp2 * 0.20
                bp2 += f2_coeff * hp2
                lp2 += f2_coeff * bp2

                env_a = x * 200.0
                if env_a > 1.0:
                    env_a = 1.0
                env_r = (dur - x) * 40.0
                if env_r > 1.0:
                    env_r = 1.0
                elif env_r < 0.0:
                    env_r = 0.0

                out[start + i] += (bp1 + 0.7 * bp2) * (env_a * env_r) * gain

        t += tk_len * step + gap

    for i in range(out_len):
        out[i] = math.tanh(out[i] * 2.4)

    return _pack_wav(out, sample_rate)


def _pack_wav(samples: list[float], sample_rate: int) -> bytes:
    n = len(samples)
    pcm = bytearray(n * 2)
    pack_into = struct.pack_into
    for i, sample in enumerate(samples):
        clamped = -1.0 if sample < -1.0 else (1.0 if sample > 1.0 else sample)
        pack_into("<h", pcm, i * 2, int(round(clamped * 32767.0)))
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(pcm),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        len(pcm),
    )
    return header + bytes(pcm)


class BibiboboVoiceStore:
    """管理 bibibobo 角色音色綁定與預設音色（持久化於 data/bibibobo_voices.json）。"""

    def __init__(self, storage_path: Path | None = None) -> None:
        self._path = storage_path or Path("data/bibibobo_voices.json")
        self._voices: dict[str, dict[str, Any]] = {
            "_default": deepcopy(BUILTIN_DEFAULT_VOICE),
            "kuro": deepcopy(BUILTIN_KURO_VOICE),
        }
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        for key, profile in raw.items():
            if isinstance(profile, dict):
                try:
                    self._voices[str(key)] = normalize_voice_profile(profile, target_id=str(key))
                except ValueError:
                    continue

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps(self._voices, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get_profile(self, character_id: str) -> tuple[dict[str, Any], bool]:
        """取得角色綁定音色；若無綁定則退回 `_default`。回傳 (profile, is_bound)。"""
        cid = (character_id or "").strip()
        if cid and cid in self._voices and cid != "_default":
            return self._voices[cid], True
        return self._voices["_default"], False

    def resolve_emotion_params(
        self,
        character_id: str,
        emotion: str | None = None,
    ) -> tuple[dict[str, Any], str, str]:
        """解析指定角色與情緒對應的 bibibobo 參數，回傳 (params, resolved_emotion, source_id)。"""
        profile, is_bound = self.get_profile(character_id)
        emotions: dict[str, dict[str, Any]] = profile["emotions"]
        source_id = character_id if is_bound else "_default"

        raw_key = (emotion or "").strip().upper()
        if raw_key in emotions:
            return emotions[raw_key], raw_key, source_id
        mapped = _EMOTION_ALIAS_MAP.get(raw_key)
        if mapped and mapped in emotions:
            return emotions[mapped], mapped, source_id

        default_emo = profile.get("default_emotion", "NEUTRAL")
        if default_emo in emotions:
            return emotions[default_emo], default_emo, source_id
        first_key = next(iter(emotions.keys()))
        return emotions[first_key], first_key, source_id

    def set_voice(self, target_id: str, raw_profile: dict[str, Any]) -> dict[str, Any]:
        """綁定或更新指定角色（或 `_default`）的 bibibobo 音色並持久化。"""
        key = target_id.strip() or "_default"
        normalized = normalize_voice_profile(raw_profile, target_id=key)
        self._voices[key] = normalized
        self._save()
        return deepcopy(normalized)

    def unbind_character(self, character_id: str) -> bool:
        """解除角色綁定（不可刪除 `_default`）。"""
        key = character_id.strip()
        if not key or key == "_default" or key not in self._voices:
            return False
        del self._voices[key]
        self._save()
        return True

    def list_summary(self, character_ids: list[str] | None = None) -> dict[str, Any]:
        """回傳給前端顯示的音色綁定摘要。"""
        default_profile = self._voices["_default"]
        bindings: dict[str, Any] = {}
        all_keys = set(k for k in self._voices.keys() if k != "_default")
        if character_ids:
            all_keys.update(character_ids)

        for cid in sorted(all_keys):
            is_bound = cid in self._voices
            prof = self._voices[cid] if is_bound else default_profile
            bindings[cid] = {
                "character_id": cid,
                "bound": is_bound,
                "source": cid if is_bound else "_default",
                "name": prof.get("name", cid),
                "default_emotion": prof.get("default_emotion", "NEUTRAL"),
                "emotions": list(prof.get("emotions", {}).keys()),
            }

        return {
            "default": {
                "character_id": "_default",
                "name": default_profile.get("name", "預設通用聲線"),
                "default_emotion": default_profile.get("default_emotion", "NEUTRAL"),
                "emotions": list(default_profile.get("emotions", {}).keys()),
            },
            "bindings": bindings,
        }


class BibiboboTTSProvider(BaseTTSProvider):
    """零依賴、極低消耗的 bibibobo 內建語音合成 Provider。"""

    provider_name: str = "bibibobo"

    def __init__(
        self,
        *,
        voice_store: BibiboboVoiceStore | None = None,
        sample_rate: int = 22050,
    ) -> None:
        self._store = voice_store or BibiboboVoiceStore()
        self._sample_rate = sample_rate

    @property
    def voice_store(self) -> BibiboboVoiceStore:
        return self._store

    @property
    def is_enabled(self) -> bool:
        return True

    async def check_health(self, *, force: bool = False) -> TTSHealthStatus:
        from nyx.tts.client import TTSHealthStatus

        bound_chars = [k for k in self._store._voices.keys() if k != "_default"]
        return TTSHealthStatus(
            enabled=True,
            online=True,
            provider=self.provider_name,
            loaded_character_id=bound_chars[0] if bound_chars else "_default",
            loaded_characters=bound_chars or ["_default"],
            active_voice="bibibobo",
            active_language="zh",
            available_slots=list(self._store._voices["_default"]["emotions"].keys()),
            checked_at=time.time(),
        )

    async def preload_character(self, character_id: str) -> dict[str, Any]:
        _, is_bound = self._store.get_profile(character_id)
        return {
            "status": "ready",
            "provider": self.provider_name,
            "character_id": character_id,
            "loaded_character_id": character_id if is_bound else "_default",
            "bound": is_bound,
        }

    async def synthesize(self, request: TTSSynthesisRequest) -> TTSSynthesisResult:
        from nyx.tts.client import TTSSynthesisResult

        text = request.text.strip()
        if not text:
            return TTSSynthesisResult(
                ok=False,
                failure_reason="unsupported_text",
                error_detail="待合成文字為空白",
            )

        params, resolved_emo, source_id = self._store.resolve_emotion_params(
            request.character_id,
            request.emotion,
        )
        started = time.perf_counter()
        wav_bytes = await asyncio.to_thread(
            synth_bibibobo_wav,
            text,
            params,
            sample_rate=self._sample_rate,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        duration_ms = measure_wav_duration_ms(wav_bytes)
        return TTSSynthesisResult(
            ok=True,
            audio_bytes=wav_bytes,
            media_type="audio/wav",
            duration_ms=duration_ms,
            synthesis_ms=elapsed_ms,
            active_voice=f"bibibobo:{source_id}:{resolved_emo}",
        )
