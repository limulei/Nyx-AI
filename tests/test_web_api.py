"""FastAPI Web 測試介面、除錯端點與 WebSocket 串流單元測試（使用 TestClient + Mock LLM）。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

from fastapi.testclient import TestClient

from nyx.config import Settings
from nyx.llm import BaseLLMProvider, ChatMessage, LLMGenerateOptions
from nyx.web import create_app


class MockWebChatProvider(BaseLLMProvider):
    """Web 端點測試用主對話 Provider。"""

    @property
    def provider_name(self) -> str:
        return "mock-web-chat"

    @property
    def model_name(self) -> str:
        return "mock-chat-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        return "[EMO:SMIRK] 收到你的訊息了，這套介面看起來挺俐落的。"

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        yield "[EMO:SMIRK] 收到你的訊息了，"
        yield "這套介面看起來挺俐落的。"


class MockWebBackgroundProvider(BaseLLMProvider):
    """Web 除錯端點測試用背景模型（依請求類型回傳核心記憶 Patch JSON 或日記 JSON）。"""

    @property
    def provider_name(self) -> str:
        return "mock-web-bg"

    @property
    def model_name(self) -> str:
        return "mock-cheap-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        prompt_text = messages[0].text_content if messages else ""
        if "日記日期" in prompt_text:
            return json.dumps(
                {
                    "content": "今天跟他一起測試全新的雙欄網頁介面，功能都很順暢，總算不用一直盯著黑漆漆的終端機了。",
                    "keywords": ["網頁介面", "測試", "順暢"],
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "ops": [
                    {
                        "action": "ADD",
                        "content": "使用者正在測試 Nyx 雙欄 Web 記憶檢視介面",
                        "keywords": ["Nyx", "Web介面", "測試"],
                    }
                ]
            },
            ensure_ascii=False,
        )

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        yield await self.generate(
            messages, system_instruction=system_instruction, options=options
        )


def _make_test_app(tmp_path: Path, *, multi_chars: bool = False):
    """建立使用暫存資料庫與 Mock Provider 的 FastAPI 測試應用程式。"""
    from conftest import build_test_characters_dir

    base_settings = Settings(_env_file=None)
    chars_dir = (
        build_test_characters_dir(tmp_path)
        if multi_chars
        else base_settings.resolved_characters_dir
    )
    test_settings = Settings(
        _env_file=None,
        project_root=base_settings.project_root,
        characters_dir=chars_dir,
        db_path=tmp_path / "web_test.db",
        media_dir=tmp_path / "media",
    )
    return create_app(
        settings=test_settings,
        provider=MockWebChatProvider(),
        summarizer_provider=MockWebBackgroundProvider(),
        daily_bg_llm_limit=50,
        enable_dream_loop=False,
    )


def test_web_index_and_characters_endpoint(tmp_path: Path) -> None:
    """驗證 GET / 提供單檔靜態 HTML，GET /api/characters 回傳預設角色 kuro。"""
    app = _make_test_app(tmp_path)
    with TestClient(app) as client:
        index_res = client.get("/")
        assert index_res.status_code == 200
        assert "text/html" in index_res.headers["content-type"]
        assert "characterSelect" in index_res.text
        assert "newSessionBtn" in index_res.text
        assert "/ws/chat/" in index_res.text
        assert "addCoreForm" in index_res.text
        assert "exportMdBtn" in index_res.text
        assert "coreHistoryDetails" in index_res.text

        chars_res = client.get("/api/characters")
        assert chars_res.status_code == 200
        chars = chars_res.json()["characters"]
        assert "kuro" in [c["character_id"] for c in chars]
        assert all(c["name"] and c["tagline"] for c in chars)


def test_new_session_ws_chat_debug_memory_and_strict_isolation(tmp_path: Path) -> None:
    """驗證新建 Session、WebSocket 串流延遲量測、手動萃取／日記與三角色記憶嚴格隔離。"""
    app = _make_test_app(tmp_path, multi_chars=True)
    with TestClient(app) as client:
        # 1. 不存在的角色應回傳 404
        assert client.post("/api/sessions/new", json={"character_id": "ghost"}).status_code == 404
        assert client.get("/api/debug/memory/ghost").status_code == 404

        # 2. 強制建立 kuro 新聊天視窗
        s1_res = client.post("/api/sessions/new", json={"character_id": "kuro"})
        assert s1_res.status_code == 200
        s1_id = s1_res.json()["session_id"]
        assert isinstance(s1_id, int)

        # 3. 透過 WebSocket 與 kuro 串流對話，確認回傳 ttft、chunk 與 done（含 TTFT / Total）
        ws_events: list[dict] = []
        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "我現在正在用瀏覽器測試這套雙欄 Web 記憶檢視介面，感覺非常方便！"})
            while True:
                event = ws.receive_json()
                ws_events.append(event)
                if event["type"] in ("done", "error"):
                    break

        event_types = [e["type"] for e in ws_events]
        assert "ttft" in event_types
        assert "chunk" in event_types
        assert event_types[-1] == "done"

        chunk_events = [e for e in ws_events if e["type"] == "chunk"]
        assert any(e["emotion"] == "smirk" for e in chunk_events)
        assert "這套介面看起來挺俐落的" in "".join(e["text"] for e in chunk_events)

        done_event = ws_events[-1]
        assert done_event["session_id"] == s1_id
        assert isinstance(done_event["ttft_ms"], (int, float))
        assert isinstance(done_event["total_ms"], (int, float))
        assert done_event["total_ms"] >= 0

        # 4. 手動觸發 Post-Turn Extraction 與 DreamCycle 日記
        ext_res = client.post("/api/debug/extract/kuro")
        assert ext_res.status_code == 200
        ext_data = ext_res.json()
        assert ext_data["executed"] is True
        assert ext_data["core_memory_count"] == 1
        assert ext_data["daily_bg_llm_used"] == 1

        dream_res = client.post("/api/debug/dream/kuro")
        assert dream_res.status_code == 200
        dream_data = dream_res.json()
        assert dream_data["generated"] is True
        assert dream_data["daily_bg_llm_used"] == 2

        # 5. 檢視 kuro 記憶狀態 JSON（確認全部欄位完整）
        kuro_mem = client.get("/api/debug/memory/kuro").json()
        assert kuro_mem["character_id"] == "kuro"
        assert kuro_mem["short_term"]["session_id"] == s1_id
        assert kuro_mem["short_term"]["unsummarized_count"] == 2
        assert len(kuro_mem["short_term"]["recent_messages"]) == 2
        assert len(kuro_mem["core_memory"]) == 1
        assert kuro_mem["core_memory"][0]["keywords"] == "Nyx Web介面 測試"
        assert len(kuro_mem["diaries"]) == 1
        assert kuro_mem["diaries"][0]["keywords"] == "網頁介面 測試 順暢"
        assert kuro_mem["system_guard"]["last_extracted_msg_id"] > 0
        assert kuro_mem["system_guard"]["daily_bg_llm_used"] == 2
        assert kuro_mem["system_guard"]["daily_bg_llm_limit"] == 50

        # 6. 嚴格隔離驗證：haruka 與 rin 完全看不到 kuro 的 Session、core_memory 或日記
        for other_id in ("haruka", "rin"):
            other_mem = client.get(f"/api/debug/memory/{other_id}").json()
            assert other_mem["character_id"] == other_id
            assert other_mem["short_term"]["session_id"] is None
            assert other_mem["short_term"]["unsummarized_count"] == 0
            assert other_mem["short_term"]["recent_messages"] == []
            assert other_mem["core_memory"] == []
            assert other_mem["diaries"] == []
            assert other_mem["system_guard"]["last_extracted_msg_id"] == 0

        # 7. 再次強制為 kuro 開啟新視窗 -> 新 session_id 覆蓋活躍視窗，短期訊息歸零，長期記憶保留
        s2_res = client.post("/api/sessions/new", json={"character_id": "kuro"})
        assert s2_res.status_code == 200
        s2_id = s2_res.json()["session_id"]
        assert s2_id > s1_id

        kuro_after_new = client.get("/api/debug/memory/kuro").json()
        assert kuro_after_new["short_term"]["session_id"] == s2_id
        assert kuro_after_new["short_term"]["unsummarized_count"] == 0
        assert kuro_after_new["short_term"]["summary"] == ""
        assert len(kuro_after_new["core_memory"]) == 1
        assert len(kuro_after_new["diaries"]) == 1


def test_core_memory_crud_restore_markdown_export_and_isolation(tmp_path: Path) -> None:
    """驗證 core_memory 手動新增／編輯／軟刪除／一鍵復原／Markdown 匯出與嚴格跨角色隔離。"""
    import asyncio
    from nyx.memory import CoreMemoryPatchOp

    app = _make_test_app(tmp_path, multi_chars=True)
    with TestClient(app) as client:
        # 1. 手動新增（空白拒絕 400；正常新增回傳 active 條目）
        bad_add = client.post("/api/debug/memory/kuro", json={"content": "   ", "keywords": "測試"})
        assert bad_add.status_code == 400

        add_k = client.post(
            "/api/debug/memory/kuro",
            json={"content": "居住在新北板橋", "keywords": "板橋, 居住地"},
        )
        assert add_k.status_code == 200
        k_item = add_k.json()["item"]
        k_id = k_item["id"]
        assert k_item["content"] == "居住在新北板橋"
        assert k_item["keywords"] == "板橋 居住地"
        assert k_item["status"] == "active"

        add_h = client.post(
            "/api/debug/memory/haruka",
            json={"content": "晴香限定：愛喝宇治抹茶拿鐵", "keywords": ["抹茶", "飲品"]},
        )
        assert add_h.status_code == 200
        h_id = add_h.json()["item"]["id"]

        # 2. 手動修改 PATCH（跨角色修改必須擋回 404 且不可污染原資料）
        cross_patch = client.patch(
            f"/api/debug/memory/haruka/{k_id}",
            json={"content": "企圖越權竄改"},
        )
        assert cross_patch.status_code == 404

        patch_k = client.patch(
            f"/api/debug/memory/kuro/{k_id}",
            json={"content": "居住在新北板橋區", "keywords": ["板橋", "新北", "住處"]},
        )
        assert patch_k.status_code == 200
        assert patch_k.json()["item"]["content"] == "居住在新北板橋區"
        assert patch_k.json()["item"]["keywords"] == "板橋 新北 住處"

        # 3. 軟刪除 DELETE -> 標記 status='retired'（跨角色刪除回 404）
        cross_del = client.delete(f"/api/debug/memory/rin/{k_id}")
        assert cross_del.status_code == 404

        del_k = client.delete(f"/api/debug/memory/kuro/{k_id}")
        assert del_k.status_code == 200
        assert del_k.json()["item"]["status"] == "retired"
        assert del_k.json()["item"]["valid_until"] is not None

        mem_after_del = client.get("/api/debug/memory/kuro").json()
        assert mem_after_del["core_memory"] == []
        assert len(mem_after_del["core_memory_history"]) == 1
        assert mem_after_del["core_memory_history"][0]["id"] == k_id

        # 4. 一鍵復原 POST /restore（支援 retired 與 superseded 皆復原為 active，跨角色回 404）
        cross_restore = client.post(f"/api/debug/memory/haruka/{k_id}/restore")
        assert cross_restore.status_code == 404

        res_restore = client.post(f"/api/debug/memory/kuro/{k_id}/restore")
        assert res_restore.status_code == 200
        restored = res_restore.json()["item"]
        assert restored["status"] == "active"
        assert restored["valid_until"] is None
        assert restored["weight"] >= 1.0

        # 同時建立一筆 superseded 記憶與一篇日記，驗證 superseded 復原與 Markdown 匯出
        container = app.state.nyx

        async def _seed_superseded_and_diary() -> tuple[int, int]:
            ltm = container.long_term_store
            old_drink = await ltm.create_core_memory("kuro", "每天喝冰美式", keywords="冰美式 咖啡")
            await ltm.apply_core_memory_ops(
                "kuro",
                [CoreMemoryPatchOp(action="UPDATE", id=old_drink.id, content="最近改喝無糖熱紅茶", keywords=("熱紅茶",))],
            )
            await ltm.save_diary(
                "kuro",
                diary_date="2026-11-27",
                content="今天黑曜寫了一篇測試日記，順便確認 Markdown 匯出格式夠不夠乾淨。",
                keywords=["測試", "匯出"],
            )
            all_k = await ltm.list_all_core_memories("kuro")
            sup = next(m for m in all_k if m.status == "superseded")
            return sup.id, h_id

        sup_id, _ = asyncio.run(_seed_superseded_and_diary())

        # 5. Markdown 匯出驗證（含 active + superseded 歷史 + diaries，絕不混入 haruka）
        exp_res = client.get("/api/debug/memory/kuro/export")
        assert exp_res.status_code == 200
        assert "text/markdown" in exp_res.headers["content-type"]
        assert "charset=utf-8" in exp_res.headers["content-type"].lower()
        assert "kuro_memory.md" in exp_res.headers.get("content-disposition", "")
        md_text = exp_res.text
        assert "居住在新北板橋區" in md_text
        assert "最近改喝無糖熱紅茶" in md_text
        assert "每天喝冰美式" in md_text
        assert "superseded" in md_text
        assert "2026-11-27" in md_text
        assert "宇治抹茶拿鐵" not in md_text  # 嚴格隔離

        # 6. 復原 superseded 記憶為 active（清除 superseded_by）
        sup_restore = client.post(f"/api/debug/memory/kuro/{sup_id}/restore")
        assert sup_restore.status_code == 200
        assert sup_restore.json()["item"]["status"] == "active"
        assert sup_restore.json()["item"]["superseded_by"] is None
