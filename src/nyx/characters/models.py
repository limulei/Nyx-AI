"""角色卡 Pydantic 資料模型與驗證規則。

定義 TOML 角色卡的嚴格欄位規範（包含人設、雙層情緒映射、Live2D 基線與 Genie-TTS 語音設定），
確保啟動載入時即可攔截缺漏或格式錯誤的設定，並完全向下相容舊版精簡角色卡。
"""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# 合法的 character_id 格式：小寫英數開頭，僅允許小寫英數、底線與連字號（方便作為資料夾名稱與資料庫鍵值）
CHARACTER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _validate_vad_tuple(value: tuple[float, float, float] | None) -> tuple[float, float, float] | None:
    """驗證連續情緒 VAD 三維向量每個分量皆落在 [-1.0, 1.0]。"""
    if value is None:
        return None
    if len(value) != 3:
        raise ValueError("vad 必須為長度 3 的數值陣列 [V, A, D]")
    for component in value:
        if component < -1.0 or component > 1.0:
            raise ValueError(f"vad 分量必須落在 -1.0 至 1.0 之間，收到：{component}")
    return (float(value[0]), float(value[1]), float(value[2]))


class EmotionMappingConfig(BaseModel):
    """單一情緒標籤的雙層映射設定（LLM 語意標籤 → Live2D 配方與 TTS 聲學槽位）。"""

    model_config = ConfigDict(extra="forbid")

    inherits: str | None = Field(
        default=None,
        description="選填：繼承全域預設表（_emotions_default.toml）中的核心情緒名稱",
    )
    expression: str | None = Field(
        default=None,
        description="Live2D 預設表情檔名；設為空字串代表不套用預設表情（改由 VAD + au_delta 合成）",
    )
    fallback_expression: str | None = Field(
        default=None,
        description="選填：當主表情資產缺檔時的降級預設表情（如 happy_closed -> happy）",
    )
    motion: str | None = Field(
        default=None,
        description="選填：伴隨觸發的 Live2D 肢體動作名稱（如 nod、wave）",
    )
    vad: tuple[float, float, float] | None = Field(
        default=None,
        description="連續情緒向量 [Valence, Arousal, Dominance]，各分量介於 -1.0 ~ 1.0",
    )
    attack_speed: float | None = Field(
        default=None,
        gt=0.0,
        le=5.0,
        description="切入此情緒的阻尼速度倍率（預設 1.0）",
    )
    tts_slot: str | None = Field(
        default=None,
        description="映射至 Genie-TTS 參考音池的聲學槽位名稱（如 calm、happy、tease）",
    )
    au_delta: dict[str, float] = Field(
        default_factory=dict,
        description="Live2D Cubism 4 標準參數微調疊加表（如 ParamMouthForm、ParamAngleZ）",
    )

    @field_validator("inherits", "tts_slot")
    @classmethod
    def _normalize_lower_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        return cleaned or None

    @field_validator("expression", "fallback_expression", "motion")
    @classmethod
    def _clean_asset_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        # 空字串保留為 "" 以區分「顯式覆寫為無表情」與「未填寫（走繼承）」
        return value.strip()

    @field_validator("vad")
    @classmethod
    def _check_vad(cls, value: tuple[float, float, float] | None) -> tuple[float, float, float] | None:
        return _validate_vad_tuple(value)


class EmotionRule(BaseModel):
    """預留給前端表情與語音情緒解析的 `[EMO]` 標籤規則與雙層映射表。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=True,
        description="是否啟用 [EMO] 表情標籤輸出規範",
    )
    allowed_tags: list[str] = Field(
        default_factory=list,
        description="允許使用的表情標籤名稱列表（如 NEUTRAL、SIGH）",
    )
    rule: str = Field(
        default="",
        description="提供給 LLM 遵循的表情標籤格式說明",
    )
    mappings: dict[str, EmotionMappingConfig] = Field(
        default_factory=dict,
        description="角色專屬情緒雙層映射表（鍵名自動正規化為小寫）",
    )

    @field_validator("allowed_tags")
    @classmethod
    def _clean_tags(cls, value: list[str]) -> list[str]:
        """清理標籤空白並確認不得包含空字串。"""
        cleaned: list[str] = []
        for raw_tag in value:
            tag = raw_tag.strip()
            if not tag:
                raise ValueError("allowed_tags 不可包含空白標籤")
            cleaned.append(tag)
        return cleaned

    @field_validator("rule")
    @classmethod
    def _strip_rule(cls, value: str) -> str:
        return value.strip()

    @field_validator("mappings")
    @classmethod
    def _normalize_mapping_keys(
        cls,
        value: dict[str, EmotionMappingConfig],
    ) -> dict[str, EmotionMappingConfig]:
        normalized: dict[str, EmotionMappingConfig] = {}
        for raw_key, cfg in value.items():
            key = raw_key.strip().lower()
            if not key:
                raise ValueError("emotion.mappings 不可包含空白鍵名")
            normalized[key] = cfg
        return normalized

    @model_validator(mode="after")
    def _validate_when_enabled(self) -> EmotionRule:
        """若啟用表情標籤，必須至少提供一個允許標籤與規則說明。"""
        if self.enabled:
            if not self.allowed_tags:
                raise ValueError("啟用 emotion 時，allowed_tags 至少需填寫一個表情標籤")
            if not self.rule:
                raise ValueError("啟用 emotion 時，rule 不可為空")
        return self


class Live2DConfig(BaseModel):
    """角色專屬 Live2D 表現基線與模型設定。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=True,
        description="是否啟用 Live2D 表現設定",
    )
    model_id: str = Field(
        default="v0_4",
        description="預設使用的 Live2D 模型識別碼",
    )
    baseline_vad: tuple[float, float, float] = Field(
        default=(0.0, 0.0, 0.0),
        description="角色待機基線氣質 VAD 向量 [V, A, D]",
    )
    idle_reset_delay_ms: int | None = Field(
        default=None,
        ge=0,
        description="選填：覆寫全域對話結束後退回 Idle 的餘韻延遲（毫秒）",
    )
    motion_cooldown_ms: int | None = Field(
        default=None,
        ge=0,
        description="選填：覆寫全域自動肢體動作冷卻時間（毫秒）",
    )

    @field_validator("model_id")
    @classmethod
    def _clean_model_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("live2d.model_id 不可為空白")
        return cleaned

    @field_validator("baseline_vad")
    @classmethod
    def _check_baseline_vad(cls, value: tuple[float, float, float]) -> tuple[float, float, float]:
        validated = _validate_vad_tuple(value)
        assert validated is not None
        return validated


class VoiceSlotConfig(BaseModel):
    """單一 TTS 參考音槽位設定（對應 5~8 秒標準化參考音）。"""

    model_config = ConfigDict(extra="forbid")

    ref_audio: str = Field(
        default="",
        description="參考音相對路徑（相對於該角色語音目錄，如 refs/calm.wav）",
    )
    ref_text: str = Field(
        default="",
        description="與參考音完全一致的逐字稿（供 GPT-SoVITS 音素對齊）",
    )


class VoiceBreathConfig(BaseModel):
    """情緒劇烈反轉時疊加的隨機換氣／氣音素材設定。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=False, description="是否啟用隨機換氣音疊加")
    gain_db: float = Field(
        default=-20.0,
        ge=-60.0,
        le=0.0,
        description="換氣音疊加增益（dB，建議 -18 ~ -24 dB）",
    )
    clips: list[str] = Field(
        default_factory=list,
        description="3~5 段換氣音相對路徑清單（如 breaths/inhale_short_1.wav）",
    )


class GPTSoVITSSlotConfig(BaseModel):
    """官方 GPT-SoVITS (`api_v2.py`) 單一情緒槽位的參考音與逐字稿設定。"""

    model_config = ConfigDict(extra="forbid")

    ref_audio_path: str = Field(
        default="",
        description="參考音檔路徑（相對於 api_v2.py 工作目錄或容器內絕對路徑）",
    )
    prompt_text: str = Field(
        default="",
        description="與參考音檔完全一致的逐字稿（供 GPT-SoVITS 音素對齊）",
    )
    prompt_lang: str | None = Field(
        default=None,
        description="選填：此槽位參考音檔語種（留空則沿用 voice.gpt_sovits.prompt_lang 或 voice.language）",
    )

    @field_validator("ref_audio_path", "prompt_text")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("prompt_lang")
    @classmethod
    def _clean_optional_lang(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        return cleaned or None


class GPTSoVITSConfig(BaseModel):
    """官方 RVC-Boss/GPT-SoVITS (`api_v2.py`) 專屬角色權重與情緒參考音設定。"""

    model_config = ConfigDict(extra="forbid")

    gpt_weights_path: str = Field(
        default="",
        description="選填：GPT (T2S) 權重路徑（留空表 Zero-Shot 模式，不呼叫 /set_gpt_weights）",
    )
    sovits_weights_path: str = Field(
        default="",
        description="選填：SoVITS (VITS) 權重路徑（留空表 Zero-Shot 模式，不呼叫 /set_sovits_weights）",
    )
    text_lang: str | None = Field(
        default=None,
        description="選填：待合成目標語種（如 zh / ja / en / all_zh / auto；留空沿用 voice.language）",
    )
    prompt_lang: str | None = Field(
        default=None,
        description="選填：參考音檔預設語種（留空沿用 text_lang 或 voice.language）",
    )
    text_split_method: str = Field(
        default="cut5",
        description="GPT-SoVITS 切句方法（如 cut0~cut5）",
    )
    repetition_penalty: float = Field(
        default=1.35,
        ge=0.5,
        le=3.0,
        description="T2S 模型重複懲罰係數（官方預設 1.35）",
    )
    top_k: int | None = Field(
        default=None,
        ge=1,
        le=100,
        description="選填：覆寫 voice.top_k",
    )
    top_p: float | None = Field(
        default=None,
        gt=0.0,
        le=1.0,
        description="選填：覆寫 voice.top_p",
    )
    temperature: float | None = Field(
        default=None,
        ge=0.0,
        le=2.0,
        description="選填：覆寫 voice.temperature",
    )
    speed_factor: float | None = Field(
        default=None,
        gt=0.2,
        le=2.5,
        description="選填：覆寫 voice.speed（對應 api_v2.py 的 speed_factor）",
    )
    ref_audio_path: str = Field(
        default="",
        description="選填：頂層預設參考音檔路徑（當 slots 未命中時的保底設定）",
    )
    prompt_text: str = Field(
        default="",
        description="選填：頂層預設參考文本",
    )
    slots: dict[str, GPTSoVITSSlotConfig] = Field(
        default_factory=dict,
        description="依情緒槽位對應的參考音與文本字典（如 neutral / default / calm / happy）",
    )

    @field_validator(
        "gpt_weights_path",
        "sovits_weights_path",
        "text_split_method",
        "ref_audio_path",
        "prompt_text",
    )
    @classmethod
    def _strip_fields(cls, value: str) -> str:
        return value.strip()

    @field_validator("text_lang", "prompt_lang")
    @classmethod
    def _clean_optional_langs(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        return cleaned or None

    @field_validator("slots")
    @classmethod
    def _normalize_gsv_slot_keys(
        cls,
        value: dict[str, GPTSoVITSSlotConfig],
    ) -> dict[str, GPTSoVITSSlotConfig]:
        return {k.strip().lower(): v for k, v in value.items() if k.strip()}


class VoiceConfig(BaseModel):
    """角色專屬語音設定（支援 GPT-SoVITS / Genie-TTS / OpenAI 相容，未配置時自動降級純文字）。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=False,
        description="此角色是否啟用 TTS 語音合成",
    )
    model_dir: str = Field(
        default="",
        description="角色語音權重目錄名稱（留空則預設沿用 character_id）",
    )
    default_slot: str = Field(
        default="calm",
        description="預設 TTS 參考音槽位名稱",
    )
    language: str = Field(
        default="zh",
        description="角色主要合成語種（如 zh、ja）",
    )
    target_lufs: float | None = Field(
        default=-18.0,
        ge=-40.0,
        le=-6.0,
        description="單句輸出二次響度對齊目標（LUFS；設為 null 跳過對齊）",
    )
    temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
        description="T2S 保守採樣溫度（建議 0.6~0.8 以防音色抽風）",
    )
    top_k: int = Field(
        default=8,
        ge=1,
        le=100,
        description="T2S top_k 採樣上限（建議 5~10）",
    )
    top_p: float = Field(
        default=0.85,
        gt=0.0,
        le=1.0,
        description="T2S top_p 採樣核門檻",
    )
    speed: float = Field(
        default=1.0,
        gt=0.2,
        le=2.5,
        description="預設語速倍率",
    )
    slots: dict[str, VoiceSlotConfig] = Field(
        default_factory=dict,
        description="4~6 個同錄音來源之情緒參考音槽位清單（Genie-TTS 用）",
    )
    breath: VoiceBreathConfig = Field(
        default_factory=VoiceBreathConfig,
        description="選配隨機換氣／氣音過渡素材設定",
    )
    gpt_sovits: GPTSoVITSConfig | None = Field(
        default=None,
        description="選填：官方 RVC-Boss/GPT-SoVITS (api_v2.py) 專屬權重與情緒參考音設定",
    )

    @field_validator("default_slot", "language")
    @classmethod
    def _clean_lower_non_empty(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("voice.default_slot 與 voice.language 不可為空白")
        return cleaned

    @field_validator("slots")
    @classmethod
    def _normalize_slot_keys(cls, value: dict[str, VoiceSlotConfig]) -> dict[str, VoiceSlotConfig]:
        return {k.strip().lower(): v for k, v in value.items() if k.strip()}


class FewShotExample(BaseModel):
    """單組角色對話範例（Few-Shot），用於穩定模型語氣與格式。"""

    model_config = ConfigDict(extra="forbid")

    user: str = Field(..., description="使用者示範提問")
    assistant: str = Field(..., description="角色示範回覆")

    @field_validator("user", "assistant")
    @classmethod
    def _validate_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("對話範例的 user 與 assistant 皆不可為空白")
        return cleaned


class CharacterCard(BaseModel):
    """完整角色卡資料結構。"""

    model_config = ConfigDict(extra="forbid")

    character_id: str = Field(..., description="角色唯一識別碼（全專案與資料庫隔離用）")
    name: str = Field(..., description="角色顯示名稱")
    tagline: str = Field(default="", description="一句話風格簡介")
    persona: str = Field(..., description="底層人設與性格背景描述")
    speaking_rules: list[str] = Field(
        ...,
        min_length=1,
        description="角色說話風格、語氣與禁語規則列表",
    )
    emotion: EmotionRule = Field(..., description="[EMO] 表情標籤規則與雙層映射")
    live2d: Live2DConfig = Field(
        default_factory=lambda: Live2DConfig(enabled=False),
        description="選填：角色專屬 Live2D 待機基線與模型設定（未宣告 [live2d] 區段時優雅降級為 disabled）",
    )
    voice: VoiceConfig = Field(
        default_factory=VoiceConfig,
        description="選填：角色專屬 Genie-TTS 語音與參考音槽位設定",
    )
    few_shot_examples: list[FewShotExample] = Field(
        ...,
        min_length=1,
        description="簡短對話範例（Few-Shot）列表",
    )
    source_path: Path | None = Field(
        default=None,
        exclude=True,
        description="來源 TOML 檔案路徑（載入後由載入器填入）",
    )

    @field_validator("character_id")
    @classmethod
    def _validate_character_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not CHARACTER_ID_PATTERN.match(cleaned):
            raise ValueError(
                "character_id 必須以小寫英文或數字開頭，且僅能包含小寫英數、底線 (_) 或連字號 (-)"
            )
        return cleaned

    @field_validator("name", "persona")
    @classmethod
    def _validate_required_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("必填文字欄位不可為空白")
        return cleaned

    @field_validator("tagline")
    @classmethod
    def _strip_tagline(cls, value: str) -> str:
        return value.strip()

    @field_validator("speaking_rules")
    @classmethod
    def _validate_speaking_rules(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item.strip()]
        if not cleaned:
            raise ValueError("speaking_rules 至少需包含一條非空規則")
        if len(cleaned) != len(value):
            raise ValueError("speaking_rules 不可包含空白項目")
        return cleaned
