"""Milestone 1 單元測試：系統設定與 TOML 角色卡載入驗證。"""

from __future__ import annotations

from pathlib import Path

import pytest

from nyx.characters import CharacterLoadError, load_character_file, load_characters
from nyx.config import Settings


def test_settings_defaults_and_path_resolution(tmp_path: Path) -> None:
    """確認預設設定值正確，且相對路徑會依 project_root 正確解析。"""
    settings = Settings(_env_file=None, project_root=tmp_path)

    assert settings.llm_provider == "gemini"
    assert settings.gemini_model == "gemini-3.8-flash"
    assert settings.resolved_characters_dir == (tmp_path / "characters").resolve()
    assert settings.resolved_db_path == (tmp_path / "data" / "nyx.db").resolve()
    assert settings.resolved_media_dir == (tmp_path / "data" / "media").resolve()


def test_dual_env_files_loading_and_secrets_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 .env 與 .env.secrets 雙檔載入順序（.env.secrets 優先覆蓋 .env），且範本檔職責分離。"""
    # 清除可能存在於測試程序中的同名環境變數，避免干擾檔案優先順序測試
    for var in ("LLM_PROVIDER", "GEMINI_MODEL", "GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    env_file = tmp_path / ".env"
    secrets_file = tmp_path / ".env.secrets"
    env_file.write_text(
        "LLM_PROVIDER=gemini\n"
        "GEMINI_MODEL=gemini-2.5-flash\n"
        "GEMINI_API_KEY=should-be-overridden\n",
        encoding="utf-8",
    )
    secrets_file.write_text(
        "GEMINI_API_KEY=from-secrets-file\n"
        "OPENAI_API_KEY=from-secrets-openai\n",
        encoding="utf-8",
    )

    loaded = Settings(_env_file=(env_file, secrets_file), project_root=tmp_path)
    assert loaded.llm_provider == "gemini"
    assert loaded.gemini_model == "gemini-2.5-flash"
    assert loaded.gemini_api_key == "from-secrets-file"
    assert loaded.openai_api_key == "from-secrets-openai"

    # 驗證預設設定類別的 env_file 確實設定為 (".env", ".env.secrets")
    assert Settings.model_config.get("env_file") == (".env", ".env.secrets")

    # 驗證專案根目錄的 .env.example 絕不含任何 API Key 欄位，且 .env.secrets.example 僅放金鑰
    project_root = Settings(_env_file=None).project_root
    env_example_text = (project_root / ".env.example").read_text(encoding="utf-8")
    secrets_example_text = (project_root / ".env.secrets.example").read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=" not in env_example_text
    assert "OPENAI_API_KEY=" not in env_example_text
    assert "GEMINI_API_KEY=" in secrets_example_text
    assert "OPENAI_API_KEY=" in secrets_example_text


def test_load_default_characters() -> None:
    """確認專案內建的預設角色卡（至少包含 kuro）都能完整載入與驗證。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)

    assert len(registry) >= 1
    assert "kuro" in registry

    for cid in registry.ids():
        assert cid in registry
        card = registry.get(cid)
        assert card.character_id == cid
        assert card.name
        assert card.persona
        assert len(card.speaking_rules) >= 1
        assert card.emotion.enabled is True
        assert len(card.emotion.allowed_tags) >= 3
        assert "[EMO:" in card.emotion.rule
        assert len(card.few_shot_examples) >= 1
        assert card.source_path is not None and card.source_path.is_file()

    with pytest.raises(KeyError, match="找不到角色"):
        registry.get("non_existent")


def test_load_character_missing_required_field(tmp_path: Path) -> None:
    """缺少必填欄位（如 persona）時應拋出 CharacterLoadError。"""
    bad_file = tmp_path / "broken.toml"
    bad_file.write_text(
        """
character_id = "broken"
name = "測試角色"
speaking_rules = ["規則一"]

[emotion]
enabled = false

[[few_shot_examples]]
user = "嗨"
assistant = "哈囉"
""",
        encoding="utf-8",
    )

    with pytest.raises(CharacterLoadError, match="欄位驗證失敗"):
        load_character_file(bad_file)


def test_load_character_invalid_id_and_extra_field(tmp_path: Path) -> None:
    """不合法的 character_id（如路徑穿越字元或大寫）或未知欄位應被攔截。"""
    bad_id_file = tmp_path / "bad_id.toml"
    bad_id_file.write_text(
        """
character_id = "../BadID"
name = "異常角色"
persona = "測試"
speaking_rules = ["規則"]

[emotion]
enabled = false

[[few_shot_examples]]
user = "a"
assistant = "b"
""",
        encoding="utf-8",
    )

    with pytest.raises(CharacterLoadError, match="character_id"):
        load_character_file(bad_id_file)

    typo_file = tmp_path / "typo.toml"
    typo_file.write_text(
        """
character_id = "valid_id"
name = "拼錯欄位"
persona = "測試"
unknown_field = "oops"
speaking_rules = ["規則"]

[emotion]
enabled = false

[[few_shot_examples]]
user = "a"
assistant = "b"
""",
        encoding="utf-8",
    )

    with pytest.raises(CharacterLoadError, match="欄位驗證失敗"):
        load_character_file(typo_file)


def test_load_character_invalid_toml_syntax(tmp_path: Path) -> None:
    """TOML 語法錯誤時應拋出 CharacterLoadError。"""
    syntax_err_file = tmp_path / "syntax.toml"
    syntax_err_file.write_text('character_id = "unclosed\n', encoding="utf-8")

    with pytest.raises(CharacterLoadError, match="TOML 語法解析失敗"):
        load_character_file(syntax_err_file)


def test_load_characters_duplicate_id_rejected(tmp_path: Path) -> None:
    """不同檔案宣告重複 character_id 時應拋出 CharacterLoadError。"""
    sample = """
character_id = "dup"
name = "重複角色"
persona = "測試人設"
speaking_rules = ["規則一"]

[emotion]
enabled = true
allowed_tags = ["NEUTRAL"]
rule = "句首加上 [EMO:NEUTRAL]"

[[few_shot_examples]]
user = "你好"
assistant = "[EMO:NEUTRAL] 你好"
"""
    (tmp_path / "a.toml").write_text(sample, encoding="utf-8")
    (tmp_path / "b.toml").write_text(sample, encoding="utf-8")

    with pytest.raises(CharacterLoadError, match="重複的 character_id"):
        load_characters(tmp_path)


def test_load_characters_empty_or_missing_dir(tmp_path: Path) -> None:
    """目錄不存在或沒有任何 .toml 檔案時應拋出 CharacterLoadError。"""
    with pytest.raises(CharacterLoadError, match="資料夾不存在"):
        load_characters(tmp_path / "does_not_exist")

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(CharacterLoadError, match="找不到任何 .toml"):
        load_characters(empty_dir)
