"""統一情緒 SSOT（全域預設配方、別名降級表與雙層情緒解析器）。

職責：
1. 載入並驗證 `characters/_emotions_default.toml`（若目錄未提供則回退內建預設值，確保測試與隔離環境零阻礙）。
2. 將角色專屬 LLM 標籤（如 `SMIRK`、`DEADPAN`、`WARM_SMILE`）依安全降級鏈解析為：
   - Live2D 表現配方（`expression`、`fallback_expression`、`motion`、`vad`、`attack_speed`、`au_delta`）
   - Genie-TTS 聲學槽位（`tts_slot`）
3. 匯出符合 `LIVE2D_API_SPEC.md` 的角色情緒設定 JSON，供 `GET /api/characters/{character_id}/emotion-profile` 下發。
4. 依據前後句 VAD 距離自動計算段內停頓毫秒數（`pause_after_ms`）與情緒轉折等級（`none` / `soft` / `sharp_shift`）。
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from nyx.characters.models import CharacterCard, EmotionMappingConfig, _validate_vad_tuple

DEFAULT_EMOTIONS_FILENAME = "_emotions_default.toml"

TransitionKind = Literal["none", "soft", "sharp_shift"]


class EmotionDefaultsLoadError(ValueError):
    """全域情緒預設檔（_emotions_default.toml）語法或欄位驗證失敗時拋出。"""


class PauseRulesConfig(BaseModel):
    """段內停頓與跨句 Crossfade 預設規則。"""

    model_config = ConfigDict(extra="forbid")

    weak_punct_ms: int = Field(default=175, ge=0, le=2000)
    strong_punct_ms: int = Field(default=320, ge=0, le=3000)
    emotion_shift_ms: int = Field(default=380, ge=0, le=3000)
    crossfade_ms: int = Field(default=22, ge=0, le=200)
    sharp_shift_vad_threshold: float = Field(default=0.7, ge=0.0, le=3.0)


class EmotionGlobalDefaultsBlock(BaseModel):
    """`_emotions_default.toml` 之 `[defaults]` 區塊。"""

    model_config = ConfigDict(extra="forbid")

    idle_reset_delay_ms: int = Field(default=30000, ge=0)
    motion_cooldown_ms: int = Field(default=3500, ge=0)
    default_tts_slot: str = Field(default="calm")

    @field_validator("default_tts_slot")
    @classmethod
    def _clean_slot(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("default_tts_slot 不可為空白")
        return cleaned


class GlobalEmotionRecipe(BaseModel):
    """全域核心情緒配方定義。"""

    model_config = ConfigDict(extra="forbid")

    expression: str | None = None
    fallback_expression: str | None = None
    motion: str | None = None
    vad: tuple[float, float, float] = (0.0, 0.0, 0.0)
    attack_speed: float = Field(default=1.0, gt=0.0, le=5.0)
    tts_slot: str = Field(default="calm")
    au_delta: dict[str, float] = Field(default_factory=dict)

    @field_validator("expression", "fallback_expression", "motion")
    @classmethod
    def _empty_to_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("tts_slot")
    @classmethod
    def _clean_slot(cls, value: str) -> str:
        cleaned = value.strip().lower()
        return cleaned or "calm"

    @field_validator("vad")
    @classmethod
    def _check_vad(cls, value: tuple[float, float, float]) -> tuple[float, float, float]:
        validated = _validate_vad_tuple(value)
        assert validated is not None
        return validated


class GlobalEmotionDefaults(BaseModel):
    """完整全域情緒預設表。"""

    model_config = ConfigDict(extra="forbid")

    defaults: EmotionGlobalDefaultsBlock = Field(default_factory=EmotionGlobalDefaultsBlock)
    pause_rules: PauseRulesConfig = Field(default_factory=PauseRulesConfig)
    aliases: dict[str, str] = Field(default_factory=dict)
    recipes: dict[str, GlobalEmotionRecipe] = Field(default_factory=dict)

    @field_validator("aliases")
    @classmethod
    def _normalize_aliases(cls, value: dict[str, str]) -> dict[str, str]:
        return {
            k.strip().lower(): v.strip().lower()
            for k, v in value.items()
            if k.strip() and v.strip()
        }

    @field_validator("recipes")
    @classmethod
    def _normalize_recipes(
        cls,
        value: dict[str, GlobalEmotionRecipe],
    ) -> dict[str, GlobalEmotionRecipe]:
        return {k.strip().lower(): v for k, v in value.items() if k.strip()}


def build_builtin_emotion_defaults() -> GlobalEmotionDefaults:
    """建立內建預設情緒表（當測試或隔離資料夾未放置 `_emotions_default.toml` 時使用）。"""
    return GlobalEmotionDefaults(
        defaults=EmotionGlobalDefaultsBlock(),
        pause_rules=PauseRulesConfig(),
        aliases={
            "normal": "neutral",
            "calm": "neutral",
            "default": "neutral",
            "joy": "happy",
            "smile": "happy",
            "cheerful": "happy",
            "annoyed": "angry",
            "mad": "angry",
            "upset": "sad",
            "depressed": "sad",
            "embarrassed": "shy",
            "blush": "shy",
            "surprise": "surprised",
            "amazed": "surprised",
            "think": "thinking",
        },
        recipes={
            "neutral": GlobalEmotionRecipe(
                expression=None,
                vad=(0.0, 0.0, 0.0),
                attack_speed=1.0,
                tts_slot="calm",
            ),
            "happy": GlobalEmotionRecipe(
                expression="happy",
                motion="nod",
                vad=(0.80, 0.50, 0.15),
                attack_speed=1.2,
                tts_slot="happy",
                au_delta={"ParamAngleY": 3.0},
            ),
            "sad": GlobalEmotionRecipe(
                expression="sad",
                vad=(-0.50, -0.35, -0.30),
                attack_speed=0.8,
                tts_slot="sad",
                au_delta={"ParamAngleY": -4.0, "ParamBodyAngleY": -2.0},
            ),
            "angry": GlobalEmotionRecipe(
                expression="angry",
                vad=(-0.65, 0.70, 0.55),
                attack_speed=1.4,
                tts_slot="angry",
                au_delta={"ParamBrowLAngle": -0.35, "ParamBrowRAngle": -0.35},
            ),
            "surprised": GlobalEmotionRecipe(
                expression="surprised",
                vad=(0.05, 0.85, -0.30),
                attack_speed=1.8,
                tts_slot="surprised",
                au_delta={"ParamAngleY": 4.0, "ParamBodyAngleY": -3.0},
            ),
            "shy": GlobalEmotionRecipe(
                expression="shy",
                vad=(0.30, 0.35, -0.55),
                attack_speed=1.0,
                tts_slot="shy",
                au_delta={"ParamEyeBallX": -0.30, "ParamAngleZ": -5.0},
            ),
            "thinking": GlobalEmotionRecipe(
                expression="thinking",
                vad=(-0.05, 0.15, 0.30),
                attack_speed=1.0,
                tts_slot="calm",
                au_delta={"ParamBrowLAngle": -0.20, "ParamBrowRAngle": -0.20},
            ),
        },
    )


def load_global_emotion_defaults(directory: Path) -> GlobalEmotionDefaults:
    """從角色卡目錄載入 `_emotions_default.toml`，若檔案不存在則安全回退內建預設值。"""
    target = directory / DEFAULT_EMOTIONS_FILENAME
    if not target.is_file():
        return build_builtin_emotion_defaults()

    try:
        raw_text = target.read_text(encoding="utf-8")
        data = tomllib.loads(raw_text)
    except OSError as exc:
        raise EmotionDefaultsLoadError(f"讀取全域情緒預設檔失敗 ({target})：{exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise EmotionDefaultsLoadError(f"全域情緒預設檔 TOML 語法錯誤 ({target})：{exc}") from exc

    try:
        return GlobalEmotionDefaults.model_validate(data)
    except ValidationError as exc:
        raise EmotionDefaultsLoadError(f"全域情緒預設檔欄位驗證失敗 ({target})：{exc}") from exc


@dataclass(frozen=True, slots=True)
class ResolvedEmotion:
    """經雙層映射與安全降級鏈解析後的統一情緒結果。"""

    requested_tag: str | None
    resolved_tag: str
    expression: str | None
    fallback_expression: str | None
    motion: str | None
    vad: tuple[float, float, float]
    attack_speed: float
    au_delta: dict[str, float]
    tts_slot: str

    def to_live2d_recipe_dict(self) -> dict[str, Any]:
        """轉換為符合 `LIVE2D_API_SPEC.md` 契約之單一配方字典。"""
        return {
            "expression": self.expression,
            "fallback_expression": self.fallback_expression,
            "motion": self.motion,
            "vad": [round(self.vad[0], 4), round(self.vad[1], 4), round(self.vad[2], 4)],
            "attack_speed": self.attack_speed,
            "au_delta": dict(self.au_delta),
        }


class EmotionResolver:
    """統一情緒雙層映射解析器（同時服務 Live2D SSOT 下發與 Genie-TTS 槽位映射）。"""

    def __init__(self, defaults: GlobalEmotionDefaults | None = None) -> None:
        self._defaults: GlobalEmotionDefaults = defaults or build_builtin_emotion_defaults()

    @property
    def defaults(self) -> GlobalEmotionDefaults:
        """取得目前使用的全域情緒預設表。"""
        return self._defaults

    def _merge_mapping(
        self,
        *,
        card: CharacterCard,
        requested_tag: str | None,
        resolved_tag: str,
        mapping: EmotionMappingConfig,
    ) -> ResolvedEmotion:
        """將角色專屬映射與其繼承之全域配方（若有）合併為完整 `ResolvedEmotion`。"""
        parent_key = mapping.inherits or resolved_tag
        parent = self._defaults.recipes.get(parent_key)

        default_slot = card.voice.default_slot or self._defaults.defaults.default_tts_slot
        base_expression = parent.expression if parent is not None else None
        base_fallback_expr = parent.fallback_expression if parent is not None else None
        base_motion = parent.motion if parent is not None else None
        base_vad = parent.vad if parent is not None else card.live2d.baseline_vad
        base_attack = parent.attack_speed if parent is not None else 1.0
        base_slot = parent.tts_slot if parent is not None else default_slot
        base_au = dict(parent.au_delta) if parent is not None else {}

        # 若角色卡明確指定 expression / fallback_expression / motion（包含空字串 ""），則覆蓋繼承值
        if "expression" in mapping.model_fields_set:
            expression = mapping.expression or None
        else:
            expression = base_expression

        if "fallback_expression" in mapping.model_fields_set:
            fallback_expression = mapping.fallback_expression or None
        else:
            fallback_expression = base_fallback_expr

        if "motion" in mapping.model_fields_set:
            motion = mapping.motion or None
        else:
            motion = base_motion

        vad = mapping.vad if mapping.vad is not None else base_vad
        attack_speed = mapping.attack_speed if mapping.attack_speed is not None else base_attack
        tts_slot = mapping.tts_slot or base_slot

        # 若角色卡顯式填寫 au_delta，合併覆寫至父配方上
        if "au_delta" in mapping.model_fields_set:
            merged_au = dict(base_au)
            merged_au.update(mapping.au_delta)
        else:
            merged_au = base_au

        return ResolvedEmotion(
            requested_tag=requested_tag,
            resolved_tag=resolved_tag,
            expression=expression,
            fallback_expression=fallback_expression,
            motion=motion,
            vad=vad,
            attack_speed=attack_speed,
            au_delta=merged_au,
            tts_slot=tts_slot,
        )

    def _from_global_recipe(
        self,
        *,
        card: CharacterCard,
        requested_tag: str | None,
        resolved_tag: str,
        recipe: GlobalEmotionRecipe,
    ) -> ResolvedEmotion:
        """將全域核心配方轉為角色對應之 `ResolvedEmotion`（`neutral` 自動採用角色待機基線）。"""
        vad = card.live2d.baseline_vad if resolved_tag == "neutral" else recipe.vad
        tts_slot = recipe.tts_slot or card.voice.default_slot or self._defaults.defaults.default_tts_slot
        return ResolvedEmotion(
            requested_tag=requested_tag,
            resolved_tag=resolved_tag,
            expression=recipe.expression,
            fallback_expression=recipe.fallback_expression,
            motion=recipe.motion,
            vad=vad,
            attack_speed=recipe.attack_speed,
            au_delta=dict(recipe.au_delta),
            tts_slot=tts_slot,
        )

    def _resolve_neutral_fallback(
        self,
        card: CharacterCard,
        requested_tag: str | None,
    ) -> ResolvedEmotion:
        """最終安全兜底：回退該角色的 neutral 配方或待機基線 VAD。"""
        neutral_mapping = card.emotion.mappings.get("neutral")
        if neutral_mapping is not None:
            return self._merge_mapping(
                card=card,
                requested_tag=requested_tag,
                resolved_tag="neutral",
                mapping=neutral_mapping,
            )
        default_slot = card.voice.default_slot or self._defaults.defaults.default_tts_slot
        return ResolvedEmotion(
            requested_tag=requested_tag,
            resolved_tag="neutral",
            expression=None,
            fallback_expression=None,
            motion=None,
            vad=card.live2d.baseline_vad,
            attack_speed=1.0,
            au_delta={},
            tts_slot=default_slot,
        )

    def resolve(self, card: CharacterCard, raw_tag: str | None) -> ResolvedEmotion:
        """依安全降級鏈解析情緒標籤（絕不拋錯）。

        解析順序：
        1. 角色專屬映射（`card.emotion.mappings[tag]`）
        2. 全域核心配方（`_emotions_default.toml` → `[recipes.<tag>]`）
        3. 全域別名對照（`_emotions_default.toml` → `[aliases]` → 再查角色與全域）
        4. 最終兜底回角色 `neutral` 基線
        """
        normalized = raw_tag.strip().lower() if isinstance(raw_tag, str) else ""
        if not normalized:
            return self._resolve_neutral_fallback(card, requested_tag=raw_tag)

        # 1. 角色專屬映射
        if normalized in card.emotion.mappings:
            return self._merge_mapping(
                card=card,
                requested_tag=normalized,
                resolved_tag=normalized,
                mapping=card.emotion.mappings[normalized],
            )

        # 2. 全域核心配方
        if normalized in self._defaults.recipes:
            return self._from_global_recipe(
                card=card,
                requested_tag=normalized,
                resolved_tag=normalized,
                recipe=self._defaults.recipes[normalized],
            )

        # 3. 全域別名對照
        aliased = self._defaults.aliases.get(normalized)
        if aliased:
            if aliased in card.emotion.mappings:
                return self._merge_mapping(
                    card=card,
                    requested_tag=normalized,
                    resolved_tag=aliased,
                    mapping=card.emotion.mappings[aliased],
                )
            if aliased in self._defaults.recipes:
                return self._from_global_recipe(
                    card=card,
                    requested_tag=normalized,
                    resolved_tag=aliased,
                    recipe=self._defaults.recipes[aliased],
                )

        # 4. 安全兜底至角色 neutral 基線
        return self._resolve_neutral_fallback(card, requested_tag=normalized)

    def compute_transition(
        self,
        card: CharacterCard,
        *,
        current_emotion: str | None,
        next_emotion: str | None,
        boundary_kind: Literal["weak", "strong", "emotion_shift", "final"],
    ) -> tuple[int, TransitionKind]:
        """依據切分邊界與前後句 VAD 距離，計算建議停頓毫秒數與情緒轉折等級。"""
        rules = self._defaults.pause_rules

        if boundary_kind == "final":
            return (0, "none")

        if boundary_kind == "emotion_shift" and next_emotion:
            curr_res = self.resolve(card, current_emotion)
            next_res = self.resolve(card, next_emotion)
            if curr_res.resolved_tag != next_res.resolved_tag:
                dv = next_res.vad[0] - curr_res.vad[0]
                da = next_res.vad[1] - curr_res.vad[1]
                vad_distance = math.hypot(dv, da)
                if vad_distance >= rules.sharp_shift_vad_threshold:
                    return (rules.emotion_shift_ms, "sharp_shift")
                return (rules.strong_punct_ms, "soft")
            return (rules.strong_punct_ms, "none")

        if boundary_kind == "weak":
            return (rules.weak_punct_ms, "none")

        return (rules.strong_punct_ms, "none")

    def build_live2d_profile(self, card: CharacterCard) -> dict[str, Any]:
        """匯出符合 `LIVE2D_API_SPEC.md` 契約之角色完整情緒與語音設定 JSON。"""
        # 收集需要下發的所有標籤：全域核心 + 角色 allowed_tags + 角色 mappings + neutral
        tag_order: list[str] = ["neutral"]
        seen: set[str] = {"neutral"}

        for raw in (
            list(self._defaults.recipes.keys())
            + [t.lower() for t in card.emotion.allowed_tags]
            + list(card.emotion.mappings.keys())
        ):
            key = raw.strip().lower()
            if key and key not in seen:
                seen.add(key)
                tag_order.append(key)

        recipes_payload: dict[str, dict[str, Any]] = {}
        tts_slot_map: dict[str, str] = {}
        for tag in tag_order:
            resolved = self.resolve(card, tag)
            recipes_payload[tag] = resolved.to_live2d_recipe_dict()
            tts_slot_map[tag] = resolved.tts_slot

        idle_reset_delay_ms = (
            card.live2d.idle_reset_delay_ms
            if card.live2d.idle_reset_delay_ms is not None
            else self._defaults.defaults.idle_reset_delay_ms
        )
        motion_cooldown_ms = (
            card.live2d.motion_cooldown_ms
            if card.live2d.motion_cooldown_ms is not None
            else self._defaults.defaults.motion_cooldown_ms
        )

        return {
            "schema_version": "1.0",
            "renderer": "live2d",
            "character_id": card.character_id,
            "model_id": card.live2d.model_id,
            "live2d_enabled": card.live2d.enabled,
            "live2d": {
                "enabled": card.live2d.enabled,
                "model_id": card.live2d.model_id,
            },
            "baseline_vad": [
                round(card.live2d.baseline_vad[0], 4),
                round(card.live2d.baseline_vad[1], 4),
                round(card.live2d.baseline_vad[2], 4),
            ],
            "idle_reset_delay_ms": idle_reset_delay_ms,
            "motion_cooldown_ms": motion_cooldown_ms,
            "aliases": dict(self._defaults.aliases),
            "allowed_emotions": [t.lower() for t in card.emotion.allowed_tags],
            "recipes": recipes_payload,
            "tts_slot_map": tts_slot_map,
            "voice_enabled": card.voice.enabled,
            "pause_rules": {
                "weak_punct_ms": self._defaults.pause_rules.weak_punct_ms,
                "strong_punct_ms": self._defaults.pause_rules.strong_punct_ms,
                "emotion_shift_ms": self._defaults.pause_rules.emotion_shift_ms,
                "crossfade_ms": self._defaults.pause_rules.crossfade_ms,
                "sharp_shift_vad_threshold": self._defaults.pause_rules.sharp_shift_vad_threshold,
            },
            "breath": {
                "enabled": card.voice.breath.enabled,
                "gain_db": card.voice.breath.gain_db,
                "clips": list(card.voice.breath.clips),
            },
        }
