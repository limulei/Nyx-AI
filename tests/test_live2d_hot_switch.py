"""通用 Live2D 模型自動探測、路徑穿越防護、綁定持久化與開源優雅降級離線測試。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.config import Settings
from nyx.live2d import (
    Live2DModelInspector,
    auto_match_expressions,
    auto_match_motions,
    normalize_framing,
    validate_model_id,
)
from nyx.web.app import create_app


def _write_sample_model(
    models_root: Path,
    model_id: str,
    *,
    expressions: list[dict[str, str]] | None = None,
    motions: dict[str, list[dict[str, Any]]] | None = None,
    groups: list[dict[str, Any]] | None = None,
    filename: str = "avatar.model3.json",
) -> Path:
    mdir = models_root / model_id
    mdir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "Version": 3,
        "FileReferences": {
            "Moc": "avatar.moc3",
            "Textures": ["textures/0.png"],
            "Expressions": expressions if expressions is not None else [],
            "Motions": motions if motions is not None else {},
        },
        "Groups": groups if groups is not None else [],
    }
    target = mdir / filename
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def _build_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        project_root=tmp_path,
        characters_dir=Path(__file__).resolve().parents[1] / "characters",
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=tmp_path / "agent.db",
        media_dir=tmp_path / "media",
        tts_enabled=False,
        agent_bridge_url="",
        enable_web_tools=False,
        enable_nas_tools=False,
    )


def test_inspector_parses_model3_json_and_blocks_path_traversal(tmp_path: Path) -> None:
    """驗證 .model3.json 結構化解析、SDK 偵測與路徑穿越嚴格攔截。"""
    static_dir = tmp_path / "static"
    models_dir = static_dir / "live2d" / "models"
    _write_sample_model(
        models_dir,
        "miku_v4",
        expressions=[
            {"Name": "Smile", "File": "exp/smile.exp3.json"},
            {"Name": "", "File": "exp/Angry_01.exp3.json"},
            {"Name": "Cry", "File": "exp/cry.exp3.json"},
        ],
        motions={
            "Idle": [{"File": "m/idle1.motion3.json"}, {"File": "m/idle2.motion3.json"}],
            "TapBody": [{"File": "m/tap.motion3.json"}],
            "EmptyGroup": [],
        },
        groups=[
            {"Name": "LipSync", "Target": "Parameter", "Ids": ["ParamMouthOpenY"]},
            {"Name": "EyeBlink", "Target": "Parameter", "Ids": ["ParamEyeLOpen", "ParamEyeROpen"]},
        ],
    )
    # 建一個沒有 .model3.json 的雜訊資料夾，應被略過
    (models_dir / "not_a_model").mkdir(parents=True, exist_ok=True)

    inspector = Live2DModelInspector(static_dir)
    assert inspector.is_sdk_present() is False

    # 補上 live2dcubismcore.min.js 後應偵測為 True
    sdk_file = static_dir / "live2d" / "lib" / "live2dcubismcore.min.js"
    sdk_file.parent.mkdir(parents=True, exist_ok=True)
    sdk_file.write_text("// dummy sdk", encoding="utf-8")
    assert inspector.is_sdk_present() is True

    models = inspector.list_models()
    assert len(models) == 1
    m = models[0]
    assert m.model_id == "miku_v4"
    assert m.model_url == "/static/live2d/models/miku_v4/avatar.model3.json"
    assert m.expressions == ["Smile", "Angry_01", "Cry"]
    assert m.motions == {"Idle": 2, "TapBody": 1}
    assert m.lip_sync_params == ["ParamMouthOpenY"]
    assert m.eye_blink_params == ["ParamEyeLOpen", "ParamEyeROpen"]

    # 路徑穿越嚴格攔截
    for bad_id in ("../escape", "..\\escape", "a/b", "a\\b", "", ".hidden", "foo..bar"):
        with pytest.raises(ValueError):
            validate_model_id(bad_id)
        assert inspector.get_model(bad_id) is None


def test_auto_match_and_framing_normalization() -> None:
    """驗證智慧大小寫／別名自動配對與構圖參數安全夾限。"""
    expr_map = auto_match_expressions(
        ["neutral", "happy", "sad", "angry", "surprised"],
        ["Exp_Smile_01", "CRY", "MadFace", "Shocked"],
    )
    assert expr_map["happy"] == "Exp_Smile_01"
    assert expr_map["sad"] == "CRY"
    assert expr_map["angry"] == "MadFace"
    assert expr_map["surprised"] == "Shocked"
    assert "neutral" not in expr_map

    motion_map = auto_match_motions(
        ["idle", "happy", "surprised"],
        {"Idle": 2, "TapBody": 3, "FlickHead": 1},
    )
    assert motion_map["idle"] == "Idle:0"
    assert motion_map["happy"] == "TapBody:0"
    assert motion_map["surprised"] == "FlickHead:0"

    clamped = normalize_framing({"scale": 9.9, "offset_x": -5.0, "offset_y": 0.25})
    assert clamped == {"scale": 2.5, "offset_x": -0.5, "offset_y": 0.25}


def test_live2d_rest_bindings_emotion_profile_merge_and_graceful_degradation(tmp_path: Path) -> None:
    """驗證 REST 端點、缺檔/無 SDK 優雅降級、bindings 持久化覆寫 emotion-profile 與 capabilities。"""
    static_dir = tmp_path / "static"
    models_dir = static_dir / "live2d" / "models"

    # 模型 A：含自訂表情與動作群組
    _write_sample_model(
        models_dir,
        "custom_girl",
        expressions=[
            {"Name": "Joy", "File": "joy.exp3.json"},
            {"Name": "Blush", "File": "blush.exp3.json"},
        ],
        motions={
            "Idle": [{"File": "idle.motion3.json"}],
            "TapBody": [{"File": "tap0.motion3.json"}, {"File": "tap1.motion3.json"}],
        },
        groups=[{"Name": "LipSync", "Target": "Parameter", "Ids": ["ParamMouthOpenY"]}],
    )
    # 模型 B：完全無表情檔（測試安全降級為 None）
    _write_sample_model(models_dir, "no_expr_model", expressions=[], motions={})

    settings = _build_settings(tmp_path)
    app = create_app(
        settings=settings,
        static_dir=static_dir,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 1. 尚未放入 SDK 且角色卡預設 v0_4 不存在於 tmp static_dir -> 優雅降級
        models_resp = client.get("/api/live2d/models")
        assert models_resp.status_code == 200
        models_data = models_resp.json()
        assert models_data["sdk_present"] is False
        assert models_data["discovered_models_count"] == 2
        assert {m["model_id"] for m in models_data["models"]} == {"custom_girl", "no_expr_model"}

        prof_missing = client.get("/api/characters/kuro/emotion-profile")
        assert prof_missing.status_code == 200
        pm = prof_missing.json()
        assert pm["model_url"] is None
        assert pm["live2d_enabled"] is False
        assert pm["sdk_present"] is False

        # 2. capabilities 應回報 sdk_present 與 discovered_models_count
        cap = client.get("/api/capabilities").json()["live2d"]
        assert cap["sdk_present"] is False
        assert cap["discovered_models_count"] == 2

        # 3. PUT 路徑穿越與不存在模型回傳標準錯誤信封
        bad_put = client.put(
            "/api/live2d/bindings/kuro",
            json={"model_id": "../secret"},
        )
        assert bad_put.status_code == 400
        assert bad_put.json()["error"]["code"] == "INVALID_MODEL_ID"

        not_found_put = client.put(
            "/api/live2d/bindings/kuro",
            json={"model_id": "nonexistent_avatar"},
        )
        assert not_found_put.status_code == 404
        assert not_found_put.json()["error"]["code"] == "MODEL_NOT_FOUND"

        # 4. PUT 綁定 custom_girl 並驗證合併至 emotion-profile（含 motion_group_map 獨立輸出防重複）
        ok_put = client.put(
            "/api/live2d/bindings/kuro",
            json={
                "model_id": "custom_girl",
                "expression_map": {"slight_smile": "joy", "smirk": "Blush"},
                "motion_map": {"slight_smile": "TapBody:1", "idle": "Idle:0"},
                "framing": {"scale": 1.35, "offset_x": 0.12, "offset_y": -0.08},
            },
        )
        assert ok_put.status_code == 200
        put_body = ok_put.json()
        assert put_body["binding"]["model_id"] == "custom_girl"

        prof_custom = client.get("/api/characters/kuro/emotion-profile").json()
        assert prof_custom["live2d_enabled"] is True
        assert prof_custom["model_id"] == "custom_girl"
        assert prof_custom["model_url"] == "/static/live2d/models/custom_girl/avatar.model3.json"
        assert prof_custom["binding_source"] == "custom"
        assert prof_custom["lip_sync_params"] == ["ParamMouthOpenY"]
        assert prof_custom["framing"] == {"scale": 1.35, "offset_x": 0.12, "offset_y": -0.08}
        assert prof_custom["recipes"]["slight_smile"]["expression"] == "Joy"
        assert prof_custom["recipes"]["slight_smile"]["motion_group"] == "TapBody:1"
        # 清空原生 motion 避免與 playMotionByName 重複觸發
        assert prof_custom["recipes"]["slight_smile"]["motion"] is None
        assert prof_custom["motion_group_map"]["slight_smile"] == "TapBody:1"
        assert prof_custom["motion_group_map"]["idle"] == "Idle:0"

        # 5. GET /api/live2d/bindings/kuro 驗證持久化結果
        get_bind = client.get("/api/live2d/bindings/kuro").json()
        assert get_bind["binding_source"] == "custom"
        assert get_bind["effective_model_id"] == "custom_girl"
        assert get_bind["framing"]["scale"] == 1.35

        # 6. 切換到無表情檔模型 -> 所有表情安全降級為 None，不報錯
        no_expr_put = client.put(
            "/api/live2d/bindings/kuro",
            json={"model_id": "no_expr_model", "expression_map": {"happy": "nonexistent"}},
        )
        assert no_expr_put.status_code == 200
        prof_no_expr = no_expr_put.json()["emotion_profile"]
        assert prof_no_expr["live2d_enabled"] is True
        assert prof_no_expr["recipes"]["happy"]["expression"] is None
        assert prof_no_expr["recipes"]["neutral"]["expression"] is None

        # 7. DELETE 重設為角色卡預設（v0_4 不存在於暫存 static_dir，應回復降級）
        del_resp = client.delete("/api/live2d/bindings/kuro")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True
        assert del_resp.json()["emotion_profile"]["binding_source"] == "character_default"
        assert del_resp.json()["emotion_profile"]["model_url"] is None


def test_frontend_static_html_dynamic_live2d_and_graceful_fallback() -> None:
    """驗證前端已移除寫死 LIVE2D_DEFAULT_MODEL_URL，具備 SDK 判空降級與熱切換設定分頁。"""
    html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
    assert "LIVE2D_DEFAULT_MODEL_URL" not in html
    assert "window.Live2DCubismCore" in html
    assert 'data-stab="live2d"' in html
    assert "applyLive2DFraming" in html
    assert "triggerMappedMotionGroup" in html
    assert "/api/live2d/models" in html
    assert "/api/live2d/bindings/" in html
