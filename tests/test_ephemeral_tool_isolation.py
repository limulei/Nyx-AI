"""純記憶體無痕工具視窗（IncognitoSessionStore）＋主對話誤問兜底隔離完整測試套件。

涵蓋驗證項目：
1. 工具層 `ephemeral` 分類：僅 3 支 NAS 系統監控工具為 True；天氣／迷因／搜尋／讀網頁皆為 False。
2. `IncognitoSessionStore` 純記憶體管理：8 輪上限、依 `character_id` 嚴格隔離、30 分鐘閒置自動刪除、`clear()` 清空。
3. 主動無痕模式（`incognito=True`）：保留角色卡人設與工具呼叫、支援連續追問、逾時自動清空、零資料庫寫入（不建 session／不寫 chat_messages／不觸發背景記憶管線）。
4. 主對話誤問兜底（`incognito=False` 呼叫 NAS 工具）：不寫入正式 `chat_messages`、不觸發摘要與萃取、自動轉存無痕區並回傳 `incognito_routed=True`；而呼叫 `get_weather` 則維持正常入庫。
5. FastAPI Web API 與 WebSocket 整合：`WS /ws/chat/{character_id}` 支援 `incognito` 與 `incognito_routed`、`GET /api/incognito/{character_id}`、`POST /api/incognito/{character_id}/clear`、前端含無痕切換 UI。
6. 既有底層 `chat_messages.is_ephemeral`（廢棄訊息標記）：4 條記憶／檢索管線永久排除，舊版資料庫冪等遷移零資料遺失。
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import (
    ChatService,
    DailyLLMBudgetGuard,
    DreamCycleScheduler,
    PostTurnExtractor,
    RollingSummaryManager,
)
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    LLMGenerateOptions,
    StreamEvent,
    ToolCall,
)
from nyx.memory import (
    Database,
    ExternalKnowledgeStore,
    FTSMemoryRetriever,
    IncognitoSessionStore,
    LongTermMemoryStore,
    MediaStore,
    SessionStore,
)
from nyx.tools import (
    NASMonitorService,
    ToolDefinition,
    ToolRegistry,
    create_nas_monitoring_tools,
    create_web_and_daily_tools,
)
from nyx.web.app import create_app


@dataclass
class _CapturedCall:
    system_instruction: str | None
    messages: list[ChatMessage]


class _ScriptedAgentProvider(BaseLLMProvider):
    """可依序回放工具呼叫與一般對話串流，並記錄每輪傳入之上下文訊息。"""

    def __init__(self, rounds: list[list[StreamEvent]]) -> None:
        self._rounds = list(rounds)
        self.calls: list[_CapturedCall] = []

    @property
    def provider_name(self) -> str:
        return "mock-incognito"

    @property
    def model_name(self) -> str:
        return "mock-incognito-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append(_CapturedCall(system_instruction=system_instruction, messages=list(messages)))
        return ""

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        async for ev in self.stream_events(
            messages, system_instruction=system_instruction, options=options
        ):
            if ev.kind == "text_delta" and ev.text:
                yield ev.text

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.calls.append(_CapturedCall(system_instruction=system_instruction, messages=list(messages)))
        events = self._rounds.pop(0) if self._rounds else [StreamEvent.text_delta("[EMO:NEUTRAL] 收到。")]
        for ev in events:
            yield ev


class _CaptureBgProvider(BaseLLMProvider):
    """記錄背景管線（PostTurn / DreamCycle / RollingSummary）收到的 prompt 並回傳指定回應。"""

    def __init__(self, response_text: str) -> None:
        self._response = response_text
        self.prompts: list[str] = []

    @property
    def provider_name(self) -> str:
        return "mock-bg"

    @property
    def model_name(self) -> str:
        return "mock-bg-lite"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.prompts.append("\n".join(m.text_content for m in messages))
        return self._response

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        yield await self.generate(messages, system_instruction=system_instruction, options=options)


# =============================================================================
# 1. 工具層 ephemeral 分類驗證（僅 3 支 NAS 監控工具為 True；天氣與上網工具為 False）
# =============================================================================


async def test_tool_definitions_ephemeral_flags(tmp_path: Path) -> None:
    """驗證僅 3 支 NAS 工具標記 ephemeral=True，天氣與迷因／搜尋／讀網頁皆為 ephemeral=False。"""
    async with Database(tmp_path / "flags.db") as db:
        ext_store = ExternalKnowledgeStore(db)
        nas_monitor = NASMonitorService()
        all_tools = {
            t.name: t
            for t in (
                create_nas_monitoring_tools(nas_monitor)
                + create_web_and_daily_tools(external_store=ext_store)
            )
        }

    for ephemeral_name in (
        "get_nas_health",
        "get_docker_status",
        "get_nas_storage_and_jobs",
    ):
        assert all_tools[ephemeral_name].ephemeral is True, f"{ephemeral_name} 應標記為 ephemeral=True"

    for normal_name in ("get_weather", "get_trending_topics", "web_search", "read_webpage"):
        assert all_tools[normal_name].ephemeral is False, f"{normal_name} 應維持 ephemeral=False"


# =============================================================================
# 2. IncognitoSessionStore 純記憶體管理：角色隔離、8 輪上限、30 分鐘 TTL、手動清空
# =============================================================================


def test_incognito_store_ttl_isolation_window_and_clear() -> None:
    """驗證純記憶體無痕視窗的角色隔離、最近 8 輪上限、30 分鐘閒置自動刪除與手動清空。"""
    clock_now = [datetime(2026, 12, 1, 10, 0, tzinfo=UTC)]
    store = IncognitoSessionStore(ttl_seconds=1800, max_turns=8, clock=lambda: clock_now[0])

    # 寫入 10 輪（20 則）給 kuro，僅保留最近 8 輪（16 則）
    for i in range(10):
        store.append_message("kuro", "user", f"問題 {i}")
        store.append_message("kuro", "assistant", f"回覆 {i}")

    # haruka 寫入 1 輪，驗證嚴格依 character_id 隔離
    store.append_message("haruka", "user", "晴的無痕測試")
    store.append_message("haruka", "assistant", "晴的回覆")

    kuro_msgs = store.get_messages("kuro")
    assert len(kuro_msgs) == 16
    assert kuro_msgs[0].content == "問題 2"
    assert kuro_msgs[-1].content == "回覆 9"
    assert all("晴的無痕測試" not in m.content for m in kuro_msgs)

    # 閒置 29 分 59 秒仍有效
    clock_now[0] += timedelta(seconds=1799)
    status_alive = store.get_status("kuro")
    assert status_alive["active"] is True
    assert status_alive["message_count"] == 16
    assert status_alive["remaining_seconds"] == 1

    # 滿 30 分鐘（1800 秒）後自動清除
    clock_now[0] += timedelta(seconds=1)
    assert store.get_messages("kuro") == []
    status_expired = store.get_status("kuro")
    assert status_expired["active"] is False
    assert status_expired["message_count"] == 0
    assert status_expired["remaining_seconds"] == 0

    # 手動 clear 僅影響指定角色
    store.append_message("kuro", "user", "新的無痕問題")
    store.append_message("haruka", "user", "haruka 新的無痕問題")
    assert store.clear("kuro") == 1
    assert store.get_messages("kuro") == []
    assert len(store.get_messages("haruka")) == 1


# =============================================================================
# 3. 主動無痕模式（incognito=True）：零資料庫寫入、保留人設與工具、30 分鐘過期
# =============================================================================


async def test_explicit_incognito_chat_zero_db_writes_and_ttl_expiry(tmp_path: Path) -> None:
    """驗證主動無痕模式保留角色卡人設與工具能力、支援多輪追問、30 分鐘後過期，且完全不碰 SQLite。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    clock_now = [datetime(2026, 12, 1, 12, 0, tzinfo=UTC)]

    nas_tool = ToolDefinition(
        name="get_nas_health",
        description="查詢 NAS 硬體健康",
        handler=lambda args, ctx: {"cpu": 8.5, "temp_c": 31.0, "disk": "WD20EZRZ"},
        ephemeral=True,
    )
    tool_registry = ToolRegistry([nas_tool])

    provider = _ScriptedAgentProvider(
        rounds=[
            # Incognito Turn 1: 呼叫 get_nas_health -> 口語回覆
            [StreamEvent.from_tool_call(ToolCall(id="inc_nas_1", name="get_nas_health"))],
            [StreamEvent.text_delta("[EMO:NEUTRAL] 無痕檢查完畢，WD20EZRZ 與 CPU 都是 31 度。")],
            # Incognito Turn 2: 5 分鐘後連續追問
            [StreamEvent.text_delta("[EMO:NEUTRAL] 沒錯，剛剛查的 WD20EZRZ 很冷靜。")],
            # Incognito Turn 3: 閒置 31 分鐘後再次提問（舊無痕紀錄已自動清空）
            [StreamEvent.text_delta("[EMO:NEUTRAL] 我們剛開始無痕視窗喔，想查什麼？")],
        ]
    )
    bg_provider = _CaptureBgProvider('{"ops": [{"action": "ADD", "content": "不該觸發", "keywords": ["NAS"]}]}')

    async with Database(tmp_path / "incognito_zero_db.db") as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)
        incognito_store = IncognitoSessionStore(ttl_seconds=1800, clock=lambda: clock_now[0])
        extractor = PostTurnExtractor(
            store=ltm_store,
            provider=bg_provider,
            budget_guard=DailyLLMBudgetGuard(daily_limit=50),
            idle_seconds=0.01,
        )
        service = ChatService(
            registry=registry,
            session_store=session_store,
            incognito_store=incognito_store,
            media_store=MediaStore(tmp_path / "media"),
            provider=provider,
            summarizer_provider=bg_provider,
            post_turn_extractor=extractor,
            tool_registry=tool_registry,
            enable_long_term_memory=True,
            clock=lambda: clock_now[0],
        )

        # 預先在正式庫放一條核心記憶，驗證無痕模式不會把它撈出來、也不會改動它
        await ltm_store.create_core_memory("kuro", "使用者喜歡深焙美式咖啡", keywords="咖啡")

        # Turn 1 (incognito=True)
        r1 = await service.chat("kuro", "幫我查一下 NAS 溫度", incognito=True)
        assert r1.incognito is True
        assert r1.incognito_routed is False
        assert r1.session_id is None
        assert r1.tool_calls_count == 1
        # 保留角色人設，但絕不載入正式核心記憶
        assert "黑曜" in (provider.calls[0].system_instruction or "")
        assert "深焙美式咖啡" not in (provider.calls[0].system_instruction or "")

        # Turn 2 (5 分鐘後連續追問)：讀得到 Turn 1 的無痕上下文
        clock_now[0] += timedelta(minutes=5)
        call_idx_t2 = len(provider.calls)
        r2 = await service.chat("kuro", "那顆硬碟型號是什麼？", incognito=True)
        assert r2.incognito is True
        sent_t2 = "\n".join(m.text_content for m in provider.calls[call_idx_t2].messages)
        assert "WD20EZRZ" in sent_t2

        # Turn 3 (再閒置 31 分鐘)：無痕對話已自動刪除，不應再看到 WD20EZRZ
        clock_now[0] += timedelta(minutes=31)
        call_idx_t3 = len(provider.calls)
        await service.chat("kuro", "我剛問了什麼？", incognito=True)
        sent_t3 = "\n".join(m.text_content for m in provider.calls[call_idx_t3].messages)
        assert "WD20EZRZ" not in sent_t3

        # 嚴格驗證：SQLite 的 chat_sessions 與 chat_messages 皆為 0 筆，且背景管線零呼叫！
        assert await session_store.get_latest_session("kuro") is None
        async with db.connection.execute("SELECT COUNT(*) AS cnt FROM chat_sessions") as cur:
            row_sessions = await cur.fetchone()
        async with db.connection.execute("SELECT COUNT(*) AS cnt FROM chat_messages") as cur:
            row_messages = await cur.fetchone()
        assert row_sessions is not None and int(row_sessions["cnt"]) == 0
        assert row_messages is not None and int(row_messages["cnt"]) == 0
        assert bg_provider.prompts == []


# =============================================================================
# 4. 主對話誤問兜底：呼叫 NAS 工具自動轉存無痕區（incognito_routed=True），天氣正常入庫
# =============================================================================


async def test_main_chat_nas_fallback_routes_to_incognito_and_weather_persists(
    tmp_path: Path,
) -> None:
    """驗證主對話呼叫 NAS 工具自動轉存無痕區不入庫，而呼叫 get_weather 則正常寫入 chat_messages。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    clock_now = [datetime(2026, 12, 1, 14, 0, tzinfo=UTC)]

    nas_tool = ToolDefinition(
        name="get_nas_health",
        description="查詢 NAS 硬體健康",
        handler=lambda args, ctx: {"cpu": 15.0, "temp_c": 35.0, "host": "nas-debian"},
        ephemeral=True,
    )
    weather_tool = ToolDefinition(
        name="get_weather",
        description="查詢天氣",
        handler=lambda args, ctx: {"location": "台北", "temp_c": 22.0, "weather": "晴時多雲"},
        ephemeral=False,
    )
    tool_registry = ToolRegistry([nas_tool, weather_tool])

    provider = _ScriptedAgentProvider(
        rounds=[
            # Turn 1: 一般閒聊
            [StreamEvent.text_delta("[EMO:SLIGHT_SMILE] 今天過得不錯喔。")],
            # Turn 2: 正常聊天問天氣（ephemeral=False -> 正常入庫）
            [StreamEvent.from_tool_call(ToolCall(id="w_1", name="get_weather"))],
            [StreamEvent.text_delta("[EMO:NEUTRAL] 台北現在 22 度晴時多雲，很適合出門。")],
            # Turn 3: 正常聊天室誤問 NAS（ephemeral=True -> 兜底轉存無痕區！）
            [StreamEvent.from_tool_call(ToolCall(id="nas_fb_1", name="get_nas_health"))],
            [StreamEvent.text_delta("[EMO:NEUTRAL] nas-debian 目前 CPU 15%、溫度 35 度。")],
            # Turn 4: 切到無痕模式追問剛剛誤問的 NAS 數據 -> 讀得到！
            [StreamEvent.text_delta("[EMO:NEUTRAL] 剛轉存進來的 nas-debian 溫度是 35 度。")],
            # Turn 5: 回到主對話繼續閒聊 -> 正式視窗完全沒有 nas-debian 的紀錄
            [StreamEvent.text_delta("[EMO:SLIGHT_SMILE] 剛聊到台北天氣很舒服呢。")],
        ]
    )
    bg_provider = _CaptureBgProvider("摘要內容")

    async with Database(tmp_path / "fallback.db") as db:
        session_store = SessionStore(db)
        incognito_store = IncognitoSessionStore(ttl_seconds=1800, clock=lambda: clock_now[0])
        service = ChatService(
            registry=registry,
            session_store=session_store,
            incognito_store=incognito_store,
            media_store=MediaStore(tmp_path / "media"),
            provider=provider,
            summarizer_provider=bg_provider,
            tool_registry=tool_registry,
            enable_fts_retrieval=False,
            summary_trigger_turns=3,  # 若 Turn 3 誤入庫就會達 3 輪門檻觸發摘要；正確兜底應只有 2 輪不觸發！
            summary_batch_turns=2,
            clock=lambda: clock_now[0],
        )

        # Turn 1: 正常聊天
        t1 = await service.chat("kuro", "早安呀")
        assert t1.incognito is False and t1.incognito_routed is False

        # Turn 2: 呼叫 get_weather（ephemeral=False）-> 正常寫入 chat_messages
        t2 = await service.chat("kuro", "今天台北天氣如何？")
        assert t2.incognito is False and t2.incognito_routed is False
        assert t2.user_message.is_ephemeral is False
        assert t2.assistant_message.is_ephemeral is False

        # Turn 3: 正常聊天室誤問 NAS -> 觸發兜底路由！
        t3 = await service.chat("kuro", "順便幫我看一下 NAS 溫度")
        assert t3.incognito is False
        assert t3.incognito_routed is True
        await service.wait_background_tasks()

        # 驗證正式 chat_messages 只有 Turn 1 + Turn 2（4 則），完全不含 nas-debian，且沒觸發摘要！
        assert t1.session_id is not None
        db_msgs = await session_store.get_recent_unsummarized_messages(
            "kuro", t1.session_id, summarized_up_to_id=0, max_messages=20
        )
        assert len(db_msgs) == 4
        assert any("22 度" in m.content for m in db_msgs)
        assert all("nas-debian" not in m.content for m in db_msgs)
        assert bg_provider.prompts == []  # 僅 2 輪未達 3 輪門檻，未觸發 RollingSummary

        # 驗證 Turn 3 已轉存到無痕區，切到無痕模式可直接連續追問！
        inc_msgs = incognito_store.get_messages("kuro")
        assert len(inc_msgs) == 2
        assert any("nas-debian" in m.content for m in inc_msgs)

        call_idx_t4 = len(provider.calls)
        await service.chat("kuro", "那台主機 CPU 幾趴？", incognito=True)
        sent_t4 = "\n".join(m.text_content for m in provider.calls[call_idx_t4].messages)
        assert "nas-debian" in sent_t4

        # 回到主對話：送進 LLM 的正式歷史完全不含 nas-debian，但保留台北天氣
        call_idx_t5 = len(provider.calls)
        await service.chat("kuro", "晚點出門走走好了")
        sent_t5 = "\n".join(m.text_content for m in provider.calls[call_idx_t5].messages)
        assert "22 度" in sent_t5
        assert "nas-debian" not in sent_t5


# =============================================================================
# 5. FastAPI WebSocket、REST 無痕端點與前端 UI 整合驗證
# =============================================================================


def test_web_incognito_api_websocket_and_frontend(tmp_path: Path) -> None:
    """驗證 /ws/chat/{character_id} 無痕與兜底事件、/api/incognito REST 端點與前端按鈕。"""
    settings = Settings(
        _env_file=None,
        db_path=tmp_path / "web_incognito.db",
        media_dir=tmp_path / "media",
    )
    nas_tool = ToolDefinition(
        name="get_nas_health",
        description="查詢 NAS 狀態",
        handler=lambda args, ctx: {"cpu": 11.0, "temp_c": 32.0},
        ephemeral=True,
    )
    provider = _ScriptedAgentProvider(
        rounds=[
            # WS 1: 主動無痕模式（incognito=True）
            [StreamEvent.text_delta("[EMO:NEUTRAL] 這是純無痕測試回覆。")],
            # WS 2: 正常模式誤問 NAS（incognito=False -> 呼叫 get_nas_health -> incognito_routed=True）
            [StreamEvent.from_tool_call(ToolCall(id="ws_nas_1", name="get_nas_health"))],
            [StreamEvent.text_delta("[EMO:NEUTRAL] NAS 目前 32 度，已轉存無痕區。")],
        ]
    )
    incognito_store = IncognitoSessionStore(ttl_seconds=1800)

    app = create_app(
        settings=settings,
        provider=provider,
        summarizer_provider=provider,
        tool_registry=ToolRegistry([nas_tool]),
        incognito_store=incognito_store,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 1. 前端 HTML 包含無痕視窗切換與橫幅元件
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "incognitoToggleBtn" in index_resp.text
        assert "incognitoBanner" in index_resp.text
        assert "無痕模式：不入記憶，30 分鐘閒置自動清除" in index_resp.text

        # 2. 透過 WebSocket 送出主動無痕對話
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "無痕打招呼", "incognito": True})
            events = []
            while True:
                ev = ws.receive_json()
                events.append(ev)
                if ev["type"] == "done":
                    break
            done_ev = events[-1]
            assert done_ev["incognito"] is True
            assert done_ev["incognito_routed"] is False
            assert done_ev["session_id"] is None

        # 驗證正式記憶庫仍為空（零 DB 寫入），而無痕 API 有 2 則訊息且 TTL > 0
        mem_resp = client.get("/api/debug/memory/kuro").json()
        assert mem_resp["short_term"]["session_id"] is None
        assert mem_resp["short_term"]["recent_messages"] == []

        inc_resp = client.get("/api/incognito/kuro").json()
        assert inc_resp["active"] is True
        assert inc_resp["message_count"] == 2
        assert inc_resp["remaining_seconds"] > 0

        # 3. 手動清空無痕視窗
        clr_resp = client.post("/api/incognito/kuro/clear").json()
        assert clr_resp == {"character_id": "kuro", "cleared_count": 2}
        assert client.get("/api/incognito/kuro").json()["active"] is False

        # 4. 正常聊天室誤問 NAS -> done 回傳 incognito_routed=True，正式庫 0 則、無痕區 2 則
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "幫我查一下 NAS 溫度", "incognito": False})
            events2 = []
            while True:
                ev = ws.receive_json()
                events2.append(ev)
                if ev["type"] == "done":
                    break
            done_ev2 = events2[-1]
            assert done_ev2["incognito"] is False
            assert done_ev2["incognito_routed"] is True
            assert done_ev2["tool_calls_count"] == 1

        mem_after = client.get("/api/debug/memory/kuro").json()
        assert mem_after["short_term"]["recent_messages"] == []
        inc_after = client.get("/api/incognito/kuro").json()
        assert inc_after["active"] is True
        assert inc_after["message_count"] == 2
        assert any("32 度" in m["content"] for m in inc_after["messages"])


# =============================================================================
# 6. 底層廢棄訊息標記（chat_messages.is_ephemeral=1）：4 條記憶／檢索管線永久排除
# =============================================================================


async def test_four_memory_pipelines_permanently_exclude_ephemeral_messages(
    tmp_path: Path,
) -> None:
    """驗證保留的 chat_messages.is_ephemeral 標記仍被 PostTurn / DreamCycle / RollingSummary / FTS5 永久略過。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    base_time = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)

    async with Database(tmp_path / "pipelines.db") as db:
        session_store = SessionStore(db)
        ltm_store = LongTermMemoryStore(db)
        fts = FTSMemoryRetriever(db)
        budget = DailyLLMBudgetGuard(daily_limit=50)

        s1 = await session_store.create_session("kuro", now=base_time)

        # --- A. 僅有 is_ephemeral=1 標記訊息時：PostTurnExtractor 不呼叫 LLM，但游標仍安全推進 ---
        await session_store.append_message(
            "kuro",
            s1.id,
            "user",
            "幫我查一下 NAS 專屬代號 WD20EZRZ 跟系統降級狀態",
            is_ephemeral=True,
            now=base_time,
        )
        eph_reply = await session_store.append_message(
            "kuro",
            s1.id,
            "assistant",
            "[EMO:NEUTRAL] WD20EZRZ 兩顆鏡像硬碟溫度 34 度，無降級異常。",
            is_ephemeral=True,
            now=base_time + timedelta(seconds=5),
        )

        extract_bg = _CaptureBgProvider('{"ops": [{"action": "ADD", "content": "不該被寫入", "keywords": ["NAS"]}]}')
        extractor = PostTurnExtractor(
            store=ltm_store,
            provider=extract_bg,
            budget_guard=budget,
            idle_seconds=180.0,
        )
        assert await ltm_store.count_unextracted_messages("kuro") == 0
        executed_only_eph = await extractor.extract_once("kuro")
        assert executed_only_eph is False
        assert extract_bg.prompts == []
        assert await ltm_store.get_cursor("kuro") == eph_reply.id
        assert await ltm_store.list_core_memories("kuro") == []

        # --- B. DreamCycle 在昨日只有 is_ephemeral=1 訊息時跳過 ---
        dream_bg = _CaptureBgProvider('{"content": "今天聊了咖啡與貓咪。", "keywords": ["咖啡", "貓咪"]}')
        dream = DreamCycleScheduler(
            store=ltm_store,
            registry=registry,
            provider=dream_bg,
            budget_guard=budget,
        )
        next_day_0400 = datetime(2026, 11, 30, 4, 0, tzinfo=UTC)
        assert await dream.run_if_due(now=next_day_0400) == []
        assert dream_bg.prompts == []

        # --- C. 混入正常訊息＋尾段廢棄訊息：PostTurn 與 DreamCycle 皆只看正常訊息 ---
        await session_store.append_message(
            "kuro",
            s1.id,
            "user",
            "今天下班後我去買了手沖耶加雪菲咖啡豆，香到不行！",
            is_ephemeral=False,
            now=base_time + timedelta(minutes=10),
        )
        await session_store.append_message(
            "kuro",
            s1.id,
            "assistant",
            "[EMO:SLIGHT_SMILE] 耶加雪菲確實不錯，記得別喝太晚睡不著。",
            is_ephemeral=False,
            now=base_time + timedelta(minutes=11),
        )
        await session_store.append_message(
            "kuro",
            s1.id,
            "user",
            "順便再看一下 docker 容器狀態跟 WD20EZRZ",
            is_ephemeral=True,
            now=base_time + timedelta(minutes=12),
        )
        tail_eph = await session_store.append_message(
            "kuro",
            s1.id,
            "assistant",
            "[EMO:NEUTRAL] 13 個容器與 WD20EZRZ 皆正常。",
            is_ephemeral=True,
            now=base_time + timedelta(minutes=13),
        )

        extract_bg2 = _CaptureBgProvider(
            '{"ops": [{"action": "ADD", "content": "使用者喜歡喝手沖耶加雪菲咖啡", "keywords": ["耶加雪菲", "咖啡"]}]}'
        )
        extractor2 = PostTurnExtractor(
            store=ltm_store,
            provider=extract_bg2,
            budget_guard=budget,
        )
        assert await extractor2.extract_once("kuro") is True
        assert len(extract_bg2.prompts) == 1
        assert "耶加雪菲" in extract_bg2.prompts[0]
        assert "WD20EZRZ" not in extract_bg2.prompts[0]
        assert await ltm_store.get_cursor("kuro") == tail_eph.id

        generated = await dream.run_if_due(now=next_day_0400)
        assert generated == ["kuro"]
        assert len(dream_bg.prompts) == 1
        assert "耶加雪菲" in dream_bg.prompts[0]
        assert "WD20EZRZ" not in dream_bg.prompts[0]

        # --- D. FTSMemoryRetriever 跨歷史檢索永不召回 is_ephemeral=1 ---
        s2 = await session_store.create_session("kuro", now=base_time + timedelta(hours=3))
        hits_wd = await fts.search("kuro", "WD20EZRZ 鏡像硬碟", exclude_session_id=s2.id, min_score=0.5)
        assert all(h.source != "message" for h in hits_wd)
        hits_2char = await fts.search("kuro", "系統降級", exclude_session_id=s2.id, min_score=0.5)
        assert all(h.source != "message" for h in hits_2char)
        hits_coffee = await fts.search("kuro", "耶加雪菲", exclude_session_id=s2.id, min_score=0.5)
        assert any(h.source == "message" and "耶加雪菲" in h.content for h in hits_coffee)

        # --- E. RollingSummaryManager：is_ephemeral=1 不計入觸發輪次也不進摘要逐字稿 ---
        s3 = await session_store.create_session("kuro", now=base_time + timedelta(hours=5))
        for i in range(3):
            await session_store.append_message("kuro", s3.id, "user", f"正常話題 {i}", is_ephemeral=False)
            await session_store.append_message("kuro", s3.id, "assistant", f"正常回覆 {i}", is_ephemeral=False)
        for i in range(4):
            await session_store.append_message("kuro", s3.id, "user", f"NAS 溫度查詢 {i} WD20EZRZ", is_ephemeral=True)
            await session_store.append_message("kuro", s3.id, "assistant", f"溫度 34 度 {i} WD20EZRZ", is_ephemeral=True)

        summary_bg = _CaptureBgProvider("雙方聊了三個正常日常話題。")
        summary_mgr = RollingSummaryManager(
            session_store=session_store,
            summarizer_provider=summary_bg,
            trigger_turns=4,
            batch_turns=2,
        )
        assert await session_store.count_unsummarized_messages("kuro", s3.id, summarized_up_to_id=0) == 6
        assert await summary_mgr.summarize_once("kuro", s3.id) is False
        assert summary_bg.prompts == []

        await session_store.append_message("kuro", s3.id, "user", "正常話題 3", is_ephemeral=False)
        await session_store.append_message("kuro", s3.id, "assistant", "正常回覆 3", is_ephemeral=False)
        assert await summary_mgr.summarize_once("kuro", s3.id) is True
        assert len(summary_bg.prompts) == 1
        assert "正常話題 0" in summary_bg.prompts[0]
        assert "WD20EZRZ" not in summary_bg.prompts[0]


# =============================================================================
# 7. 舊版 SQLite 資料庫冪等遷移驗證（無 is_ephemeral 欄位升級無資料遺失）
# =============================================================================


async def test_legacy_db_idempotent_migration_adds_is_ephemeral_without_data_loss(
    tmp_path: Path,
) -> None:
    """驗證舊版無 is_ephemeral 欄位的 nyx.db 升級後欄位完整、既有資料零遺失且重複啟動冪等。"""
    db_path = tmp_path / "legacy_nyx.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE chat_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            character_id TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '',
            summarized_up_to_id INTEGER NOT NULL DEFAULT 0,
            last_active_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            character_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            attachments_json TEXT,
            created_at TEXT NOT NULL
        );
        INSERT INTO chat_sessions (id, character_id, summary, summarized_up_to_id, last_active_at, created_at)
        VALUES (1, 'kuro', '', 0, '2026-11-28T10:00:00+00:00', '2026-11-28T10:00:00+00:00');
        INSERT INTO chat_messages (id, session_id, character_id, role, content, attachments_json, created_at)
        VALUES
            (1, 1, 'kuro', 'user', '舊資料庫的重要歷史訊息', NULL, '2026-11-28T10:00:00+00:00'),
            (2, 1, 'kuro', 'assistant', '[EMO:NEUTRAL] 舊回覆也在這裡。', NULL, '2026-11-28T10:00:01+00:00');
        """
    )
    conn.commit()
    conn.close()

    for _ in range(2):
        async with Database(db_path) as db:
            store = SessionStore(db)
            msgs = await store.get_recent_unsummarized_messages(
                "kuro", 1, summarized_up_to_id=0, max_messages=10
            )
            assert len(msgs) == 2
            assert msgs[0].content == "舊資料庫的重要歷史訊息"
            assert msgs[0].is_ephemeral is False
            assert msgs[1].is_ephemeral is False
