"""驗證 TTS 預設值與重啟持久化、以及 Agent 項目刪除 API。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from nyx.agent.host import AgentHost
from nyx.config import Settings
from nyx.web.app import create_app


def test_tts_default_providers_are_genie_and_bibibobo() -> None:
    """預設主 TTS 應為 genie、備援應為 bibibobo，避免每次重啟手動調整。"""
    s = Settings(_env_file=None)
    assert s.tts_provider == "genie"
    assert s.tts_fallback_provider == "bibibobo"


def test_tts_config_persists_across_app_restart(tmp_path: Path) -> None:
    """透過 POST /api/tts/config 切換後重啟 app，應自動還原持久化的 TTS 設定。"""
    base = Settings(_env_file=None)
    db_path = tmp_path / "nyx.db"
    ops_db_path = tmp_path / "llm_ops.db"
    agent_db_path = tmp_path / "agent.db"

    def _make_settings() -> Settings:
        return Settings(
            _env_file=None,
            project_root=base.project_root,
            characters_dir=base.resolved_characters_dir,
            db_path=db_path,
            llm_ops_db_path=ops_db_path,
            agent_db_path=agent_db_path,
            media_dir=tmp_path / "media",
            tts_enabled=False,
            tts_provider="gpt_sovits",
            tts_fallback_provider="disabled",
        )

    app1 = create_app(
        settings=_make_settings(),
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    with TestClient(app1) as client1:
        res = client1.post(
            "/api/tts/config",
            json={
                "tts_provider": "genie",
                "tts_fallback_provider": "bibibobo",
                "tts_base_url": "http://127.0.0.1:8810",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["tts_provider"] == "genie"
        assert body["tts_fallback_provider"] == "bibibobo"
        assert body["tts_base_url"] == "http://127.0.0.1:8810"

    # 模擬容器重啟：即便 Settings 初始值仍是舊值，啟動時應由 runtime_settings 還原
    app2 = create_app(
        settings=_make_settings(),
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    with TestClient(app2) as client2:
        cfg = client2.get("/api/tts/config")
        assert cfg.status_code == 200
        data = cfg.json()
        assert data["tts_provider"] == "genie"
        assert data["tts_fallback_provider"] == "bibibobo"
        assert data["tts_base_url"] == "http://127.0.0.1:8810"
        assert data["tts_enabled"] is True


def test_agent_project_delete_api_and_cascade(tmp_path: Path) -> None:
    """驗證 DELETE /api/agent/projects/{project_id} 可安全刪除項目並級聯清除訊息與任務。"""
    work_dir = tmp_path / "repo"
    work_dir.mkdir()
    base = Settings(_env_file=None)
    agent_db = tmp_path / "agent.db"

    test_settings = Settings(
        _env_file=None,
        project_root=base.project_root,
        characters_dir=base.resolved_characters_dir,
        db_path=tmp_path / "nyx.db",
        llm_ops_db_path=tmp_path / "llm_ops.db",
        agent_db_path=agent_db,
        media_dir=tmp_path / "media",
        agent_allowed_cwds=str(work_dir),
    )

    host = AgentHost(
        db_path=agent_db,
        allowed_cwds=[work_dir],
    )
    app = create_app(
        settings=test_settings,
        agent_host=host,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/agent/projects",
            json={
                "title": "待刪除測試對話",
                "cwd": str(work_dir),
                "initial_message": "測試首句",
            },
        )
        assert created.status_code == 200
        pid = created.json()["project"]["id"]

        # 確認建立成功且有初始訊息
        assert client.get(f"/api/agent/projects/{pid}").status_code == 200
        assert len(client.get(f"/api/agent/projects/{pid}/messages").json()["messages"]) >= 1

        # 執行刪除
        del_res = client.delete(f"/api/agent/projects/{pid}")
        assert del_res.status_code == 200
        assert del_res.json() == {"deleted": True, "project_id": pid}

        # 刪除後查詢與清單皆不存在
        assert client.get(f"/api/agent/projects/{pid}").status_code == 404
        assert client.get(f"/api/agent/projects/{pid}/messages").status_code == 404
        listed = client.get("/api/agent/projects").json()["projects"]
        assert all(p["id"] != pid for p in listed)

        # 重複刪除回 404
        assert client.delete(f"/api/agent/projects/{pid}").status_code == 404
