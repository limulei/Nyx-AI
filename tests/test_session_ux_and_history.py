"""新聊天視窗延遲建庫（force_new_session）、過往回憶唯讀 API 與新版毛玻璃 UI 整合測試。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import ChatService
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions, StreamEvent, ToolCall
from nyx.memory import Database, IncognitoSessionStore, MediaStore, SessionStore
from nyx.tools import ToolDefinition, ToolRegistry
from nyx.web import create_app


class _ScriptedProvider(BaseLLMProvider):
    """依序回放腳本事件的離線測試 Provider，並記錄每輪送入的歷史訊息。"""

    def __init__(self, rounds: list[list[StreamEvent]]) -> None:
        self._rounds = list(rounds)
        self.received_histories: list[list[str]] = []

    @property
    def provider_name(self) -> str:
        return "mock-ux"

    @property
    def model_name(self) -> str:
        return "mock-ux-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        return "摘要"

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        yield "[EMO:CALM] 收到。"

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.received_histories.append([m.text_content for m in messages])
        events = self._rounds.pop(0) if self._rounds else [StreamEvent.text_delta("[EMO:CALM] 好的。")]
        for ev in events:
            yield ev


async def test_lazy_force_new_session_and_zero_ghost_sessions(tmp_path: Path) -> None:
    """驗證延遲建庫：force_new_session 切斷舊上下文，且誤問 NAS 兜底時絕不殘留空白 Session。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    now = [datetime(2026, 12, 3, 10, 0, tzinfo=UTC)]

    nas_tool = ToolDefinition(
        name="get_nas_health",
        description="查詢 NAS 狀態",
        handler=lambda args, ctx: {"cpu": 12.0, "temp_c": 38.0},
        ephemeral=True,
    )
    provider = _ScriptedProvider(
        rounds=[
            # Turn 1: 正常建立第一個 Session
            [StreamEvent.text_delta("[EMO:HAPPY] 耶加雪菲花香調很適合今晚。")],
            # Turn 2: force_new_session=True 但誤問 NAS -> 走無痕兜底，不應殘留空 Session！
            [StreamEvent.from_tool_call(ToolCall(id="c1", name="get_nas_health"))],
            [StreamEvent.text_delta("[EMO:THINK] NAS 目前 38 度，一切正常。")],
            # Turn 3: force_new_session=True 正常聊新話題 -> 這才建立第二個 Session 且不帶入舊上下文
            [StreamEvent.text_delta("[EMO:CALM] 換個全新話題吧！")],
        ]
    )

    async with Database(tmp_path / "lazy_sessions.db") as db:
        session_store = SessionStore(db)
        incognito_store = IncognitoSessionStore(ttl_seconds=1800, clock=lambda: now[0])
        service = ChatService(
            registry=registry,
            session_store=session_store,
            incognito_store=incognito_store,
            media_store=MediaStore(tmp_path / "media"),
            provider=provider,
            tool_registry=ToolRegistry([nas_tool]),
            enable_fts_retrieval=False,
            clock=lambda: now[0],
        )

        # Turn 1
        r1 = await service.chat("kuro", "今晚想泡一杯水洗耶加雪菲")
        assert r1.session_id is not None
        assert len(await session_store.list_sessions("kuro")) == 1

        # Turn 2: 要求新話題卻誤問 NAS -> 轉存無痕，資料庫仍只有原本 1 筆 Session（無空 Session！）
        now[0] += timedelta(minutes=2)
        r2 = await service.chat("kuro", "順便查一下 NAS 溫度", force_new_session=True)
        assert r2.incognito_routed is True
        assert r2.session_id is None
        assert len(await session_store.list_sessions("kuro")) == 1
        assert len(incognito_store.get_messages("kuro")) == 2

        # Turn 3: 正式送出新話題 -> 建立第 2 筆 Session，且送進 LLM 的短期歷史不含耶加雪菲
        now[0] += timedelta(minutes=2)
        call_idx = len(provider.received_histories)
        r3 = await service.chat("kuro", "週末想去淡水走走", force_new_session=True)
        assert r3.session_id is not None
        assert r3.session_id != r1.session_id
        assert len(await session_store.list_sessions("kuro")) == 2
        assert all("耶加雪菲" not in text for text in provider.received_histories[call_idx])


def test_web_sessions_history_api_ws_lazy_and_modern_ui(tmp_path: Path) -> None:
    """驗證 /api/sessions 過濾空視窗、唯讀歷史隔離、WS force_new_session 與新版毛玻璃 UI。"""
    base = Settings(_env_file=None)
    test_settings = Settings(
        _env_file=None,
        project_root=base.project_root,
        characters_dir=base.resolved_characters_dir,
        db_path=tmp_path / "web_ux.db",
        media_dir=tmp_path / "media",
    )
    provider = _ScriptedProvider(
        rounds=[
            [StreamEvent.text_delta("[EMO:SMIRK] 第一段話題的回覆。")],
            [StreamEvent.text_delta("[EMO:HAPPY] 第二段新話題已建立。")],
            [StreamEvent.text_delta("[EMO:CALM] 無痕模式透過 mode 欄位運作正常。")],
        ]
    )
    app = create_app(
        settings=test_settings,
        provider=provider,
        summarizer_provider=provider,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 1. 檢查新版毛玻璃雙主題 UI 關鍵元件與相容 ID
        html = client.get("/").text
        for token in (
            "orbMenuBtn",
            "drawerPanel",
            "live2dColumn",
            "settingsPageView",
            "readonlyBottomBar",
            "data-theme",
            "切到無痕繼續問",
            "characterSelect",
            "newSessionBtn",
            "incognitoToggleBtn",
            "incognitoBanner",
            "無痕模式：不入記憶，30 分鐘閒置自動清除",
        ):
            assert token in html, f"新版前端缺少關鍵標記：{token}"

        # 2. 先透過舊端點建一個空 Session，驗證 GET /api/sessions/{cid} 會自動過濾空 Session
        empty_res = client.post("/api/sessions/new", json={"character_id": "kuro"})
        assert empty_res.status_code == 200
        assert client.get("/api/sessions/kuro").json()["sessions"] == []

        # 3. 第一則 WS 對話寫入 s1，接著帶 force_new_session=True 開啟 s2（延遲建庫）
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "聊聊台北咖啡廳", "mode": "chat", "force_new_session": False})
            ev1 = None
            while True:
                ev1 = ws.receive_json()
                if ev1["type"] == "done":
                    break
            s1_id = ev1["session_id"]
            assert isinstance(s1_id, int)

            ws.send_json({"text": "換個話題聊週末爬山", "mode": "chat", "force_new_session": True})
            ev2 = None
            while True:
                ev2 = ws.receive_json()
                if ev2["type"] == "done":
                    break
            s2_id = ev2["session_id"]
            assert isinstance(s2_id, int)
            assert s2_id != s1_id

            # 測試透過 mode="incognito" 觸發純記憶體無痕模式
            ws.send_json({"text": "無痕測試句", "mode": "incognito"})
            ev3 = None
            while True:
                ev3 = ws.receive_json()
                if ev3["type"] == "done":
                    break
            assert ev3["incognito"] is True
            assert ev3["session_id"] is None

        # 4. 驗證 GET /api/sessions/kuro 只列出 2 個非空視窗且最新標記正確
        list_res = client.get("/api/sessions/kuro")
        assert list_res.status_code == 200
        list_data = list_res.json()
        assert list_data["latest_session_id"] == s2_id
        sessions = list_data["sessions"]
        assert len(sessions) == 2
        assert sessions[0]["session_id"] == s2_id
        assert sessions[0]["is_latest"] is True
        assert "週末爬山" in sessions[0]["title"]
        assert sessions[1]["session_id"] == s1_id
        assert sessions[1]["is_latest"] is False
        assert "台北咖啡廳" in sessions[1]["title"]

        # 5. 驗證唯讀歷史訊息讀取與嚴格角色隔離
        hist_res = client.get(f"/api/sessions/kuro/{s1_id}/messages")
        assert hist_res.status_code == 200
        hist_data = hist_res.json()
        assert hist_data["readonly"] is True
        assert len(hist_data["messages"]) == 2
        assert hist_data["messages"][0]["content"] == "聊聊台北咖啡廳"
        assert "第一段話題" in hist_data["messages"][1]["content"]

        # 跨角色或不存在角色／視窗皆回傳 404
        assert client.get(f"/api/sessions/haruka/{s1_id}/messages").status_code == 404
        assert client.get("/api/sessions/ghost").status_code == 404
        assert client.get("/api/sessions/kuro/99999/messages").status_code == 404
