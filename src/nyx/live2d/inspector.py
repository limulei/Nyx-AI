"""通用 Live2D Cubism 3/4 模型自動探測器、智慧配對與 emotion-profile 合併器（零新增依賴）。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

# 嚴格限制合法的 model_id 資料夾名稱（禁止 ..、斜線與控制字元）
SAFE_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# 構圖微調安全範圍（相對容器寬高比例，確保跨裝置切換不跑版）
FRAMING_SCALE_MIN: float = 0.5
FRAMING_SCALE_MAX: float = 2.5
FRAMING_OFFSET_MIN: float = -0.5
FRAMING_OFFSET_MAX: float = 0.5

DEFAULT_FRAMING: dict[str, float] = {
    "scale": 1.0,
    "offset_x": 0.0,
    "offset_y": 0.0,
}

# 常見 Nyx 情緒標籤與通用 Cubism 模型表情命名對照（供智慧自動配對使用）
_EMOTION_EXPRESSION_SYNONYMS: dict[str, tuple[str, ...]] = {
    "neutral": ("neutral", "normal", "default", "calm", "idle", "plain"),
    "happy": ("happy", "smile", "joy", "glad", "laugh", "grin", "happy_closed", "warm_smile"),
    "warm_smile": ("warm_smile", "smile", "happy", "gentle", "soft"),
    "slight_smile": ("slight_smile", "smile", "happy", "gentle"),
    "grin": ("grin", "happy", "smile", "laugh"),
    "laugh": ("laugh", "happy_closed", "happy", "grin", "smile"),
    "excited": ("excited", "happy", "star", "sparkle", "joy", "smile"),
    "sad": ("sad", "cry", "tear", "tears", "unhappy", "down", "depressed", "sigh"),
    "sigh": ("sigh", "sad", "tired", "sweat", "unhappy"),
    "worried": ("worried", "sad", "trouble", "anxious", "sweat", "nervous"),
    "angry": ("angry", "mad", "furious", "rage", "annoyed", "pout"),
    "surprised": ("surprised", "surprise", "shock", "shocked", "amazed", "wow"),
    "shocked": ("shocked", "surprised", "shock", "panic", "wow"),
    "shy": ("shy", "blush", "embarrassed", "bashful", "red"),
    "thinking": ("thinking", "think", "serious", "confused", "doubt", "question"),
    "serious": ("serious", "thinking", "stern", "focus", "focused"),
    "smirk": ("smirk", "tease", "teasing", "wink", "confident", "smile"),
    "teasing": ("teasing", "tease", "wink", "smirk", "playful", "smile"),
    "deadpan": ("deadpan", "blank", "bored", "stare", "speechless", "neutral"),
    "gentle": ("gentle", "warm_smile", "smile", "soft", "happy"),
}

_EMOTION_MOTION_SYNONYMS: dict[str, tuple[str, ...]] = {
    "idle": ("idle", "stand", "breath", "wait"),
    "neutral": ("idle", "normal"),
    "happy": ("happy", "joy", "tap", "tapbody", "wave", "nod", "flick"),
    "excited": ("excited", "happy", "tap", "tapbody", "wave"),
    "surprised": ("surprised", "shock", "flickhead", "taphead", "tap"),
    "angry": ("angry", "shake", "flick", "tapbody"),
    "sad": ("sad", "sigh", "shake"),
    "thinking": ("thinking", "nod", "taphead"),
}


def validate_model_id(model_id: str) -> str:
    """驗證 model_id 是否為安全單層資料夾名稱，不合法時拋出 ValueError。"""
    cleaned = (model_id or "").strip()
    if (
        not cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or not SAFE_MODEL_ID_RE.match(cleaned)
    ):
        raise ValueError(
            "model_id 僅允許英數字、底線、連字號與單點，且禁止包含路徑穿越字元"
        )
    return cleaned


def normalize_framing(raw: dict[str, Any] | None) -> dict[str, float]:
    """將構圖微調參數正規化並夾限於安全範圍（scale: 0.5~2.5，offset_x/y: -0.5~0.5）。"""
    if not isinstance(raw, dict):
        return dict(DEFAULT_FRAMING)

    def _clamp(value: Any, default: float, low: float, high: float) -> float:
        try:
            num = float(value)
        except (TypeError, ValueError):
            return default
        if num != num:  # NaN 防護
            return default
        return round(max(low, min(high, num)), 3)

    return {
        "scale": _clamp(raw.get("scale"), 1.0, FRAMING_SCALE_MIN, FRAMING_SCALE_MAX),
        "offset_x": _clamp(raw.get("offset_x"), 0.0, FRAMING_OFFSET_MIN, FRAMING_OFFSET_MAX),
        "offset_y": _clamp(raw.get("offset_y"), 0.0, FRAMING_OFFSET_MIN, FRAMING_OFFSET_MAX),
    }


def parse_motion_group_spec(spec: str | None) -> tuple[str, int] | None:
    """解析 `group:index` 或 `group` 字串為 `(group, index)`；無效回傳 None。"""
    if not spec or not isinstance(spec, str):
        return None
    cleaned = spec.strip()
    if not cleaned:
        return None
    if ":" in cleaned:
        group_part, idx_part = cleaned.rsplit(":", maxsplit=1)
        group = group_part.strip()
        if not group:
            return None
        try:
            idx = max(0, int(idx_part.strip()))
        except ValueError:
            idx = 0
        return (group, idx)
    return (cleaned, 0)


def auto_match_expression(
    emotion: str,
    available_expressions: list[str],
) -> str | None:
    """智慧大小寫與別名配對單一 Nyx 情緒至模型現有表情名稱（無匹配回傳 None）。"""
    if not available_expressions:
        return None
    key = emotion.strip().lower()
    if not key:
        return None

    lower_to_actual: dict[str, str] = {}
    for name in available_expressions:
        norm = name.strip().lower()
        if norm and norm not in lower_to_actual:
            lower_to_actual[norm] = name

    # 1. 精確大小寫無關匹配
    if key in lower_to_actual:
        return lower_to_actual[key]

    # 2. 常見別名精確匹配
    synonyms = _EMOTION_EXPRESSION_SYNONYMS.get(key, (key,))
    for syn in synonyms:
        if syn in lower_to_actual:
            return lower_to_actual[syn]

    # 3. 詞幹子字串包含匹配（例如 exp_happy_01 匹配 happy）
    for syn in synonyms:
        if len(syn) < 3:
            continue
        for norm, actual in lower_to_actual.items():
            if syn in norm:
                return actual

    return None


def auto_match_expressions(
    emotions: list[str],
    available_expressions: list[str],
) -> dict[str, str]:
    """批次為多個情緒自動配對最合適的表情檔名。"""
    matched: dict[str, str] = {}
    for emo in emotions:
        norm = emo.strip().lower()
        if not norm:
            continue
        found = auto_match_expression(norm, available_expressions)
        if found:
            matched[norm] = found
    return matched


def auto_match_motions(
    emotions: list[str],
    available_motions: dict[str, int],
) -> dict[str, str]:
    """批次為多個情緒自動配對合適的動作群組（輸出為明確 `group:0` 格式）。"""
    if not available_motions:
        return {}
    lower_to_group: dict[str, str] = {
        grp.strip().lower(): grp
        for grp, count in available_motions.items()
        if grp.strip() and count > 0
    }
    matched: dict[str, str] = {}
    for emo in emotions:
        norm = emo.strip().lower()
        if not norm:
            continue
        if norm in lower_to_group:
            matched[norm] = f"{lower_to_group[norm]}:0"
            continue
        for syn in _EMOTION_MOTION_SYNONYMS.get(norm, ()):
            if syn in lower_to_group:
                matched[norm] = f"{lower_to_group[syn]}:0"
                break
    return matched


@dataclass(frozen=True, slots=True)
class Live2DModelInfo:
    """單一 Cubism 3/4 Live2D 模型的結構化探測結果。"""

    model_id: str
    model_url: str
    expressions: list[str] = field(default_factory=list)
    motions: dict[str, int] = field(default_factory=dict)
    lip_sync_params: list[str] = field(default_factory=list)
    eye_blink_params: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "model_url": self.model_url,
            "expressions": list(self.expressions),
            "motions": dict(self.motions),
            "lip_sync_params": list(self.lip_sync_params),
            "eye_blink_params": list(self.eye_blink_params),
        }


class Live2DModelInspector:
    """安全掃描 `static/live2d/models/` 並解析各模型 `.model3.json` 的探測器。"""

    def __init__(self, static_dir: Path) -> None:
        self._static_dir: Path = Path(static_dir).resolve()
        self._live2d_dir: Path = (self._static_dir / "live2d").resolve()
        self._models_dir: Path = (self._live2d_dir / "models").resolve()

    @property
    def static_dir(self) -> Path:
        return self._static_dir

    @property
    def models_dir(self) -> Path:
        return self._models_dir

    def is_sdk_present(self) -> bool:
        """檢查 `live2dcubismcore.min.js` 是否存在於 `static/live2d/` 或 `static/live2d/lib/`。"""
        for candidate in (
            self._live2d_dir / "live2dcubismcore.min.js",
            self._live2d_dir / "lib" / "live2dcubismcore.min.js",
        ):
            resolved = candidate.resolve()
            try:
                resolved.relative_to(self._live2d_dir)
            except ValueError:
                continue
            if resolved.is_file():
                return True
        return False

    def _is_within(self, target: Path, base: Path) -> bool:
        try:
            target.resolve().relative_to(base.resolve())
            return True
        except ValueError:
            return False

    def _parse_model_dir(self, model_id: str, model_dir: Path) -> Live2DModelInfo | None:
        resolved_dir = model_dir.resolve()
        if not resolved_dir.is_dir() or not self._is_within(resolved_dir, self._models_dir):
            return None

        # 尋找資料夾內第一個 *.model3.json（支援子層或頂層，排序取第一個且嚴格防 symlink 逃逸）
        candidates = sorted(
            p
            for p in resolved_dir.rglob("*.model3.json")
            if p.is_file() and self._is_within(p, resolved_dir)
        )
        if not candidates:
            return None

        model_json_path = candidates[0]
        try:
            raw = json.loads(model_json_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return None
        if not isinstance(raw, dict):
            return None

        file_refs = raw.get("FileReferences")
        if not isinstance(file_refs, dict):
            file_refs = {}

        # 1. 解析 Expressions
        expressions: list[str] = []
        seen_expr: set[str] = set()
        raw_exprs = file_refs.get("Expressions")
        if isinstance(raw_exprs, list):
            for entry in raw_exprs:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("Name") or "").strip()
                if not name:
                    file_val = str(entry.get("File") or "").strip()
                    if file_val:
                        fname = Path(file_val).name
                        name = re.sub(r"\.exp3\.json$", "", fname, flags=re.IGNORECASE)
                        name = re.sub(r"\.json$", "", name, flags=re.IGNORECASE)
                if name and name not in seen_expr:
                    seen_expr.add(name)
                    expressions.append(name)

        # 2. 解析 Motions（群組名 -> 數量）
        motions: dict[str, int] = {}
        raw_motions = file_refs.get("Motions")
        if isinstance(raw_motions, dict):
            for group_name, entries in raw_motions.items():
                grp = str(group_name or "").strip()
                if grp and isinstance(entries, list) and len(entries) > 0:
                    motions[grp] = len(entries)

        # 3. 解析 Groups（LipSync 與 EyeBlink 參數 ID）
        lip_sync_params: list[str] = []
        eye_blink_params: list[str] = []
        raw_groups = raw.get("Groups")
        if isinstance(raw_groups, list):
            for grp_obj in raw_groups:
                if not isinstance(grp_obj, dict):
                    continue
                gname = str(grp_obj.get("Name") or "").strip().lower()
                ids = grp_obj.get("Ids")
                if not isinstance(ids, list):
                    continue
                cleaned_ids = [str(item).strip() for item in ids if str(item).strip()]
                if gname == "lipsync":
                    lip_sync_params.extend(cleaned_ids)
                elif gname == "eyeblink":
                    eye_blink_params.extend(cleaned_ids)

        rel_posix = model_json_path.resolve().relative_to(self._models_dir).as_posix()
        encoded_rel = "/".join(quote(part, safe="") for part in rel_posix.split("/"))
        model_url = f"/static/live2d/models/{encoded_rel}"

        return Live2DModelInfo(
            model_id=model_id,
            model_url=model_url,
            expressions=expressions,
            motions=motions,
            lip_sync_params=lip_sync_params,
            eye_blink_params=eye_blink_params,
        )

    def list_models(self) -> list[Live2DModelInfo]:
        """即時掃描 `static/live2d/models/` 並回傳所有有效 Cubism 3/4 模型清單。"""
        if not self._models_dir.is_dir():
            return []

        discovered: list[Live2DModelInfo] = []
        for child in sorted(self._models_dir.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir():
                continue
            try:
                safe_id = validate_model_id(child.name)
            except ValueError:
                continue
            info = self._parse_model_dir(safe_id, child)
            if info is not None:
                discovered.append(info)
        return discovered

    def get_model(self, model_id: str) -> Live2DModelInfo | None:
        """安全解析單一指定 model_id；不合法或不存在時回傳 None。"""
        try:
            safe_id = validate_model_id(model_id)
        except ValueError:
            return None
        if not self._models_dir.is_dir():
            return None
        target_dir = self._models_dir / safe_id
        return self._parse_model_dir(safe_id, target_dir)


def merge_binding_into_emotion_profile(
    base_profile: dict[str, Any],
    *,
    inspector: Live2DModelInspector,
    binding: Any | None = None,
) -> dict[str, Any]:
    """將持久化 `live2d_bindings` 與探測到的 `.model3.json` 資產資訊安全合併至 emotion-profile。

    規則：
    - 優先使用 `binding.model_id`，無綁定時回退角色卡預設 `model_id`。
    - 若目標模型不存在於 `static/live2d/models/`，強制回傳 `model_url: None` 與 `live2d_enabled: False`。
    - 表情依序套用：使用者手動 `expression_map` → 既有配方（大小寫對齊）→ `fallback_expression` → 智慧自動配對 → `None`（安全降級）。
    - 動作群組（`group:index`）透過獨立 `motion_group_map` 與 `recipes[emo].motion_group` 下發，
      並於該情緒設有 `motion_group` 時清空 `recipes[emo].motion`，避免與 `nyx-live2d.es.js` 原生 `playMotionByName` 重複觸發。
    """
    profile = dict(base_profile)
    recipes: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in (base_profile.get("recipes") or {}).items()
    }
    profile["recipes"] = recipes

    card_live2d_enabled = bool(base_profile.get("live2d_enabled", False))
    effective_model_id = (
        str(binding.model_id).strip()
        if binding is not None and getattr(binding, "model_id", "")
        else str(base_profile.get("model_id") or "").strip()
    )

    sdk_present = inspector.is_sdk_present()
    model_info = inspector.get_model(effective_model_id) if effective_model_id else None
    framing = normalize_framing(getattr(binding, "framing", None) if binding is not None else None)
    expr_map_raw: dict[str, str] = (
        {
            str(k).strip().lower(): str(v).strip()
            for k, v in (getattr(binding, "expression_map", None) or {}).items()
            if str(k).strip()
        }
        if binding is not None
        else {}
    )
    motion_map_raw: dict[str, str] = (
        {
            str(k).strip().lower(): str(v).strip()
            for k, v in (getattr(binding, "motion_map", None) or {}).items()
            if str(k).strip()
        }
        if binding is not None
        else {}
    )

    # 模型不存在，或角色卡原本未啟用且沒有使用者綁定 -> 安全降級
    if model_info is None or (not card_live2d_enabled and binding is None):
        profile["model_id"] = effective_model_id or None
        profile["model_url"] = None
        profile["live2d_enabled"] = False
        profile["live2d"] = {
            "enabled": False,
            "model_id": effective_model_id or None,
            "model_url": None,
            "sdk_present": sdk_present,
            "framing": framing,
            "lip_sync_params": [],
            "eye_blink_params": [],
        }
        profile["sdk_present"] = sdk_present
        profile["framing"] = framing
        profile["lip_sync_params"] = []
        profile["eye_blink_params"] = []
        profile["motion_group_map"] = {}
        profile["expression_map"] = expr_map_raw
        profile["binding_source"] = "custom" if binding is not None else "character_default"
        return profile

    avail_exprs = model_info.expressions
    lower_expr_map = {name.lower(): name for name in avail_exprs}
    avail_motions = model_info.motions
    lower_motion_groups = {grp.lower(): grp for grp, cnt in avail_motions.items() if cnt > 0}

    resolved_motion_group_map: dict[str, str] = {}
    resolved_expr_map: dict[str, str] = {}

    # 確保使用者手動設定的額外情緒鍵也能在 recipes 中生效
    for extra_emo in set(expr_map_raw.keys()) | set(motion_map_raw.keys()):
        if extra_emo not in recipes and extra_emo != "idle":
            recipes[extra_emo] = {
                "expression": None,
                "fallback_expression": None,
                "motion": None,
                "vad": list(profile.get("baseline_vad") or [0.0, 0.0, 0.0]),
                "attack_speed": 1.0,
                "au_delta": {},
            }

    for emo_key, recipe in recipes.items():
        # 1. 表情映射與安全降級
        chosen_expr: str | None = None
        if emo_key in expr_map_raw:
            manual_expr = expr_map_raw[emo_key]
            if manual_expr:
                chosen_expr = lower_expr_map.get(manual_expr.lower())
        else:
            existing_expr = recipe.get("expression")
            existing_fb = recipe.get("fallback_expression")
            if isinstance(existing_expr, str) and existing_expr.strip():
                chosen_expr = lower_expr_map.get(existing_expr.strip().lower())
            if chosen_expr is None and isinstance(existing_fb, str) and existing_fb.strip():
                chosen_expr = lower_expr_map.get(existing_fb.strip().lower())
            if chosen_expr is None and binding is not None:
                # 切換為自訂模型且未逐一指定時，自動智慧配對（無表情檔時自然回傳 None）
                chosen_expr = auto_match_expression(emo_key, avail_exprs)

        recipe["expression"] = chosen_expr
        if chosen_expr:
            resolved_expr_map[emo_key] = chosen_expr

        # 2. 動作群組映射（使用獨立 motion_group 欄位，與原生 playMotionByName 徹底分離）
        if emo_key in motion_map_raw:
            spec = parse_motion_group_spec(motion_map_raw[emo_key])
            if spec is not None:
                grp_actual = lower_motion_groups.get(spec[0].lower())
                if grp_actual is not None:
                    max_idx = max(0, avail_motions.get(grp_actual, 1) - 1)
                    safe_idx = min(spec[1], max_idx)
                    canonical_spec = f"{grp_actual}:{safe_idx}"
                    recipe["motion_group"] = canonical_spec
                    recipe["motion"] = None  # 清空原生欄位，防止同名時重複觸發
                    resolved_motion_group_map[emo_key] = canonical_spec

    # 若有設定 idle 群組動作，也一併放入 motion_group_map
    if "idle" in motion_map_raw:
        spec = parse_motion_group_spec(motion_map_raw["idle"])
        if spec is not None:
            grp_actual = lower_motion_groups.get(spec[0].lower())
            if grp_actual is not None:
                max_idx = max(0, avail_motions.get(grp_actual, 1) - 1)
                resolved_motion_group_map["idle"] = f"{grp_actual}:{min(spec[1], max_idx)}"

    profile["model_id"] = model_info.model_id
    profile["model_url"] = model_info.model_url
    profile["live2d_enabled"] = True
    profile["sdk_present"] = sdk_present
    profile["framing"] = framing
    profile["lip_sync_params"] = list(model_info.lip_sync_params)
    profile["eye_blink_params"] = list(model_info.eye_blink_params)
    profile["available_expressions"] = list(avail_exprs)
    profile["available_motions"] = dict(avail_motions)
    profile["expression_map"] = resolved_expr_map
    profile["motion_group_map"] = resolved_motion_group_map
    profile["binding_source"] = "custom" if binding is not None else "character_default"
    profile["live2d"] = {
        "enabled": True,
        "model_id": model_info.model_id,
        "model_url": model_info.model_url,
        "sdk_present": sdk_present,
        "framing": framing,
        "lip_sync_params": list(model_info.lip_sync_params),
        "eye_blink_params": list(model_info.eye_blink_params),
    }
    return profile
