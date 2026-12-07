"""Nyx 通用 Live2D 模型探測與角色熱切換綁定模組。"""

from nyx.live2d.inspector import (
    DEFAULT_FRAMING,
    FRAMING_OFFSET_MAX,
    FRAMING_OFFSET_MIN,
    FRAMING_SCALE_MAX,
    FRAMING_SCALE_MIN,
    Live2DModelInfo,
    Live2DModelInspector,
    auto_match_expression,
    auto_match_expressions,
    auto_match_motions,
    merge_binding_into_emotion_profile,
    normalize_framing,
    parse_motion_group_spec,
    validate_model_id,
)
from nyx.live2d.store import Live2DBinding, Live2DBindingStore

__all__ = [
    "DEFAULT_FRAMING",
    "FRAMING_OFFSET_MAX",
    "FRAMING_OFFSET_MIN",
    "FRAMING_SCALE_MAX",
    "FRAMING_SCALE_MIN",
    "Live2DBinding",
    "Live2DBindingStore",
    "Live2DModelInfo",
    "Live2DModelInspector",
    "auto_match_expression",
    "auto_match_expressions",
    "auto_match_motions",
    "merge_binding_into_emotion_profile",
    "normalize_framing",
    "parse_motion_group_spec",
    "validate_model_id",
]
