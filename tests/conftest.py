"""公開版測試共用輔助函式（於 tmp_path 動態建立多角色測試目錄，確保不依賴倉庫內私人角色卡）。"""

from __future__ import annotations

import shutil
from pathlib import Path

REPO_CHARACTERS_DIR: Path = Path(__file__).resolve().parents[1] / "characters"


def build_test_characters_dir(tmp_path: Path, *, include_extra: tuple[str, ...] = ("haruka", "rin")) -> Path:
    """建立含 `_emotions_default.toml`、`kuro.toml` 與指定臨時測試角色的暫存角色目錄。"""
    dest = tmp_path / "test_characters"
    dest.mkdir(parents=True, exist_ok=True)
    for base_name in ("_emotions_default.toml", "kuro.toml"):
        src = REPO_CHARACTERS_DIR / base_name
        if src.is_file():
            shutil.copy2(src, dest / base_name)

    templates: dict[str, str] = {
        "haruka": """
character_id = "haruka"
name = "晴香 (Haruka)"
tagline = "測試用溫柔日常型角色"
persona = "你是測試用溫柔日常型角色晴香，說話溫暖貼近日常。"
speaking_rules = [
    "一律使用自然流暢的繁體中文。",
    "保持溫柔簡短的口吻。",
]

[emotion]
enabled = true
allowed_tags = ["NEUTRAL", "WARM_SMILE", "HAPPY", "WORRIED", "SHY", "GENTLE"]
rule = "每則回覆開頭加上 [EMO:標籤名]，僅限使用 allowed_tags 中列出的項目。"

[live2d]
enabled = true
model_id = "v0_4"
baseline_vad = [0.2, 0.0, 0.0]

[voice]
enabled = true
default_slot = "warm"
language = "zh"

[[few_shot_examples]]
user = "早安"
assistant = "[EMO:WARM_SMILE] 早安呀，今天也一起加油。"
""",
        "rin": """
character_id = "rin"
name = "凜 (Rin)"
tagline = "測試用活潑損友型角色"
persona = "你是測試用活潑損友型角色凜，精力充沛有節奏感。"
speaking_rules = [
    "一律使用自然流暢的繁體中文。",
    "保持輕快有活力的語氣。",
]

[emotion]
enabled = true
allowed_tags = ["NEUTRAL", "GRIN", "EXCITED", "TEASING", "SHOCKED", "LAUGH"]
rule = "每則回覆開頭加上 [EMO:標籤名]，僅限使用 allowed_tags 中列出的項目。"

[live2d]
enabled = true
model_id = "v0_4"
baseline_vad = [0.3, 0.35, 0.2]

[voice]
enabled = true
default_slot = "happy"
language = "zh"

[[few_shot_examples]]
user = "走吧去吃宵夜"
assistant = "[EMO:EXCITED] 讚啦！馬上出發！"
""",
    }
    for cid in include_extra:
        if cid in templates:
            (dest / f"{cid}.toml").write_text(templates[cid].strip() + "\n", encoding="utf-8")
    return dest
