"""TOML 角色卡自動掃描與載入器。

使用 Python 3.13 標準庫 `tomllib` 解析角色卡與全域情緒預設表（`_emotions_default.toml`），
並透過 Pydantic 驗證欄位完整性與 ID 唯一性。
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from nyx.characters.emotions import (
    EmotionDefaultsLoadError,
    EmotionResolver,
    GlobalEmotionDefaults,
    ResolvedEmotion,
    build_builtin_emotion_defaults,
    load_global_emotion_defaults,
)
from nyx.characters.models import CharacterCard


class CharacterLoadError(ValueError):
    """當角色卡目錄不存在、TOML 語法錯誤、欄位缺漏或 ID 重複時拋出。"""


def load_character_file(path: Path) -> CharacterCard:
    """讀取並驗證單一 TOML 角色卡檔案。

    Args:
        path: 角色卡 `.toml` 檔案路徑。

    Returns:
        驗證完成後的 `CharacterCard` 實例。

    Raises:
        CharacterLoadError: 檔案不存在、TOML 格式無效或欄位驗證失敗時拋出。
    """
    if not path.is_file():
        raise CharacterLoadError(f"找不到角色卡檔案：{path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
        data = tomllib.loads(raw_text)
    except OSError as exc:
        raise CharacterLoadError(f"讀取角色卡檔案失敗 ({path})：{exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise CharacterLoadError(f"角色卡 TOML 語法解析失敗 ({path})：{exc}") from exc

    try:
        card = CharacterCard.model_validate(data)
    except ValidationError as exc:
        raise CharacterLoadError(f"角色卡欄位驗證失敗 ({path})：{exc}") from exc

    return card.model_copy(update={"source_path": path.resolve()})


class CharacterRegistry:
    """已載入角色卡與全域情緒解析器的唯讀登錄表，提供依 character_id 查詢與列舉功能。"""

    def __init__(
        self,
        cards: dict[str, CharacterCard],
        *,
        emotion_defaults: GlobalEmotionDefaults | None = None,
    ) -> None:
        self._cards: dict[str, CharacterCard] = dict(cards)
        self._emotion_defaults: GlobalEmotionDefaults = (
            emotion_defaults or build_builtin_emotion_defaults()
        )
        self._emotion_resolver: EmotionResolver = EmotionResolver(self._emotion_defaults)

    @classmethod
    def load_from_directory(cls, directory: Path) -> CharacterRegistry:
        """掃描指定資料夾內的所有角色 `*.toml`（自動排除底線 `_` 開頭系統檔）並完成驗證。

        Args:
            directory: 存放角色卡與選配 `_emotions_default.toml` 的資料夾路徑。

        Returns:
            包含所有合法角色卡與統一情緒解析器的 `CharacterRegistry`。

        Raises:
            CharacterLoadError: 目錄不存在、查無任何角色 `.toml` 檔、檔案驗證失敗或 `character_id` 重複。
        """
        if not directory.is_dir():
            raise CharacterLoadError(f"角色卡資料夾不存在：{directory}")

        try:
            emotion_defaults = load_global_emotion_defaults(directory)
        except EmotionDefaultsLoadError as exc:
            raise CharacterLoadError(str(exc)) from exc

        toml_files = sorted(
            path for path in directory.glob("*.toml") if not path.name.startswith("_")
        )
        if not toml_files:
            raise CharacterLoadError(f"角色卡資料夾中找不到任何 .toml 檔案：{directory}")

        cards: dict[str, CharacterCard] = {}
        for file_path in toml_files:
            card = load_character_file(file_path)
            if card.character_id in cards:
                existing_path = cards[card.character_id].source_path
                raise CharacterLoadError(
                    f"偵測到重複的 character_id '{card.character_id}'："
                    f"{existing_path} 與 {file_path}"
                )
            cards[card.character_id] = card

        return cls(cards, emotion_defaults=emotion_defaults)

    @property
    def emotion_defaults(self) -> GlobalEmotionDefaults:
        """取得全域情緒預設表。"""
        return self._emotion_defaults

    @property
    def emotion_resolver(self) -> EmotionResolver:
        """取得統一情緒雙層解析器。"""
        return self._emotion_resolver

    def resolve_emotion(self, character_id: str, raw_tag: str | None) -> ResolvedEmotion:
        """依雙層映射與安全降級鏈解析指定角色的情緒標籤。"""
        card = self.get(character_id)
        return self._emotion_resolver.resolve(card, raw_tag)

    def build_live2d_profile(self, character_id: str) -> dict[str, Any]:
        """匯出指定角色的 Live2D 統一情緒配方與語音設定 JSON（SSOT）。"""
        card = self.get(character_id)
        return self._emotion_resolver.build_live2d_profile(card)

    def get(self, character_id: str) -> CharacterCard:
        """依 `character_id` 取得對應角色卡，不存在時拋出明確錯誤。"""
        try:
            return self._cards[character_id]
        except KeyError as exc:
            available = ", ".join(self.ids())
            raise KeyError(
                f"找不到角色 '{character_id}'，目前可用的角色 ID：{available}"
            ) from exc

    def list_all(self) -> list[CharacterCard]:
        """回傳所有已載入的角色卡列表（依 character_id 排序）。"""
        return [self._cards[cid] for cid in sorted(self._cards)]

    def ids(self) -> list[str]:
        """回傳所有已載入的 character_id 列表（已排序）。"""
        return sorted(self._cards)

    def __contains__(self, character_id: object) -> bool:
        return isinstance(character_id, str) and character_id in self._cards

    def __len__(self) -> int:
        return len(self._cards)


def load_characters(directory: Path) -> CharacterRegistry:
    """從指定資料夾載入所有角色卡與全域情緒設定的便捷函式。"""
    return CharacterRegistry.load_from_directory(directory)
