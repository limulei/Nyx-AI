"""真實 API 端對端煙霧測試（@pytest.mark.e2e，預設 pytest 自動略過）。

執行方式（需已於 .env / .env.secrets 設定有效 API 金鑰，全程絕不印出金鑰明文）：
    uv run pytest -m e2e -s -v

驗證流程（全程使用暫存 SQLite 與暫存媒體目錄，不影響 data/nyx.db）：
- 將保留視窗與摘要批次門檻調為 2 輪（`context_window_turns=2`、`summary_trigger_turns=4`、`summary_batch_turns=2`）。
- 第 1 輪：附帶真實 PNG 圖片對 `kuro` 提問。
- 第 2 輪：驗證第 1 輪圖片在歷史視窗中已退場為 `[附圖：red_square.png]` 純文字佔位符。
- 第 3 輪：正常延續對話，尚未觸發背景摘要。
- 第 4 輪：達 4 輪（8 則）門檻，觸發真實模型背景滾動摘要，等待完成後印出真實摘要與游標位置。
- 第 5 輪：驗證 `system_instruction` 已注入真實前情提要摘要且原始歷史僅留第 3、4 輪，並觀察模型回覆是否記得第 1 輪事實。
- 第 6 輪（60 分鐘逾時切分）：直接將 DB 的 `last_active_at` 往前調 61 分鐘，驗證自動開啟新 Session 且不沿用舊摘要。
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core import ChatService
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    LLMGenerateOptions,
    LLMProviderError,
    create_llm_provider,
)
from nyx.memory import Database, MediaStore, SessionStore


def _create_solid_red_png(path: Path, width: int = 32, height: int = 32) -> Path:
    """僅用 Python 標準庫產生一張 100% 合法的 32x32 純紅色 PNG 測試圖片（零重型依賴）。"""

    def _make_chunk(chunk_type: bytes, data: bytes) -> bytes:
        body = chunk_type + data
        crc = zlib.crc32(body) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_scanlines = b"".join(b"\x00" + (b"\xff\x00\x00" * width) for _ in range(height))
    idat = zlib.compress(raw_scanlines)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _make_chunk(b"IHDR", ihdr)
        + _make_chunk(b"IDAT", idat)
        + _make_chunk(b"IEND", b"")
    )
    path.write_bytes(png_bytes)
    return path


@dataclass
class ObservedCall:
    """記錄真實 Provider 實際送出的每次請求，供客觀斷言驗證退場與注入規則。"""

    method: str
    system_instruction: str | None
    messages: list[ChatMessage]


class SpyLLMProvider(BaseLLMProvider):
    """薄包裝真實 Provider：原封不動轉發 API 呼叫，僅側錄送出的 Prompt 結構供斷言檢查。"""

    def __init__(self, inner: BaseLLMProvider) -> None:
        self._inner = inner
        self.calls: list[ObservedCall] = []

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    @property
    def model_name(self) -> str:
        return self._inner.model_name

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self.calls.append(
            ObservedCall("generate", system_instruction, list(messages))
        )
        return await self._inner.generate(
            messages,
            system_instruction=system_instruction,
            options=options,
        )

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        self.calls.append(
            ObservedCall("stream", system_instruction, list(messages))
        )
        async for delta in self._inner.stream(
            messages,
            system_instruction=system_instruction,
            options=options,
        ):
            yield delta


@pytest.mark.e2e
async def test_e2e_short_term_session_rolling_summary_and_timeout(tmp_path: Path) -> None:
    """真實 API 端對端煙霧測試：5 輪對話（帶圖 -> 退場 -> 觸發摘要 -> 前情注入）+ 60 分鐘切分。"""
    settings = Settings()
    try:
        real_provider = create_llm_provider(settings)
    except LLMProviderError as exc:
        pytest.skip(f"未偵測到可用的真實 API 金鑰設定，略過 e2e 煙霧測試：{exc}")

    spy_chat = SpyLLMProvider(real_provider)
    spy_summarizer = SpyLLMProvider(real_provider)

    registry = load_characters(settings.resolved_characters_dir)
    sample_png = _create_solid_red_png(tmp_path / "red_square.png")

    db_path = tmp_path / "e2e_nyx.db"
    media_dir = tmp_path / "media"

    print("\n" + "=" * 72)
    print(f"[E2E 實機煙霧測試] Provider={real_provider.provider_name} | Model={real_provider.model_name}")
    print(f"[暫存資料庫] {db_path}")
    print("[參數設定] 保留視窗=2輪(4則) | 觸發摘要=4輪(8則) | 批次摘要=2輪(4則) | Session逾時=60分鐘")
    print("=" * 72)

    async with Database(db_path) as db:
        store = SessionStore(db)
        service = ChatService(
            registry=registry,
            session_store=store,
            media_store=MediaStore(media_dir),
            provider=spy_chat,
            summarizer_provider=spy_summarizer,
            session_timeout_minutes=60,
            context_window_turns=2,
            summary_trigger_turns=4,
            summary_batch_turns=2,
            summary_max_chars=150,
        )

        # ---------------------------------------------------------------------
        # 第 1 輪：帶入真實純紅 PNG 圖片 + 明確前情事實（紅色手沖壺、密碼代號「北極星」）
        # ---------------------------------------------------------------------
        r1 = await service.chat(
            "kuro",
            "這張是我剛拍的色卡，順便記一下：我剛買了一支「紅色的手沖咖啡壺」，外號叫「北極星」。請簡單回應我看起來怎麼樣。",
            attachment_paths=[sample_png],
        )
        assert r1.raw_reply.strip()
        assert [p.kind for p in spy_chat.calls[0].messages[-1].parts] == ["text", "image"]
        print(
            f"\n[第 1 輪 | Session #{r1.session_id} | 帶圖 red_square.png]"
            f" (TTFT={r1.ttft_ms:.0f}ms, 首句={r1.first_chunk_ms:.0f}ms)"
        )
        print(f"  Kuro 回覆：{r1.raw_reply}")

        # ---------------------------------------------------------------------
        # 第 2 輪：純文字 -> 驗證第 1 輪圖片在歷史視窗中已退場為純文字佔位符
        # ---------------------------------------------------------------------
        r2 = await service.chat(
            "kuro",
            "這週末我想帶這支咖啡壺去陽明山露營，順便測試行動電源，你覺得還需要準備什麼？",
        )
        assert r2.session_id == r1.session_id
        turn2_history_user = spy_chat.calls[1].messages[0]
        assert not turn2_history_user.has_multimodal, "第 1 輪附件進入歷史後不應重送二進位圖片！"
        assert "[附圖：red_square.png]" in turn2_history_user.text_content
        assert len(spy_summarizer.calls) == 0
        print(
            f"\n[第 2 輪 | Session #{r2.session_id} | 驗證附件退場]"
            f" (TTFT={r2.ttft_ms:.0f}ms, 首句={r2.first_chunk_ms:.0f}ms)"
        )
        print(f"  歷史視窗第 1 則確認（has_multimodal={turn2_history_user.has_multimodal}）：包含 [附圖：red_square.png]")
        print(f"  Kuro 回覆：{r2.raw_reply}")

        # ---------------------------------------------------------------------
        # 第 3 輪：繼續對話（累積 3 輪 = 6 則，尚未達 4 輪 = 8 則門檻）
        # ---------------------------------------------------------------------
        r3 = await service.chat(
            "kuro",
            "好，營地離市區開車大概四十分鐘，晚上氣溫聽說只有十二度。",
        )
        assert r3.session_id == r1.session_id
        assert len(spy_summarizer.calls) == 0
        print(
            f"\n[第 3 輪 | Session #{r3.session_id} | 未達摘要門檻]"
            f" (TTFT={r3.ttft_ms:.0f}ms, 首句={r3.first_chunk_ms:.0f}ms)"
        )
        print(f"  Kuro 回覆：{r3.raw_reply}")

        # ---------------------------------------------------------------------
        # 第 4 輪：累積達 4 輪（8 則）-> 觸發背景滾動摘要（將最舊 2 輪合併成 <=150 字摘要）
        # ---------------------------------------------------------------------
        r4 = await service.chat(
            "kuro",
            "那我晚上早點睡，明天再整理露營裝備清單好了。",
        )
        assert r4.session_id == r1.session_id
        print(
            f"\n[第 4 輪 | Session #{r4.session_id} | 觸發背景滾動摘要]"
            f" (TTFT={r4.ttft_ms:.0f}ms, 首句={r4.first_chunk_ms:.0f}ms)"
        )
        print(f"  Kuro 回覆：{r4.raw_reply}")

        # 等待背景摘要任務完成並驗證真實摘要結果
        await service.wait_background_tasks()
        assert service.summary_manager.pending_task_count == 0
        assert len(spy_summarizer.calls) == 1, "第 4 輪應恰好觸發 1 次背景滾動摘要"

        session_after_t4 = await store.get_session("kuro", r1.session_id)
        assert session_after_t4 is not None
        assert session_after_t4.summarized_up_to_id == r2.assistant_message.id
        assert session_after_t4.summary != ""
        assert len(session_after_t4.summary) <= 150

        remaining_unsummarized = await store.count_unsummarized_messages(
            "kuro",
            r1.session_id,
            summarized_up_to_id=session_after_t4.summarized_up_to_id,
        )
        assert remaining_unsummarized == 4  # 第 3、4 輪（4 則）保留未摘要

        print("\n" + "-" * 72)
        print(
            f"[真實模型生成之滾動摘要] 字數={len(session_after_t4.summary)}/150 | "
            f"summarized_up_to_id={session_after_t4.summarized_up_to_id} | 剩餘未摘要={remaining_unsummarized}則"
        )
        print(f"  摘要內容：{session_after_t4.summary}")
        print("-" * 72)

        # ---------------------------------------------------------------------
        # 第 5 輪：驗證前情提要注入（System Prompt 含真實摘要，且歷史僅剩第 3、4 輪不含第 1、2 輪）
        # ---------------------------------------------------------------------
        r5 = await service.chat(
            "kuro",
            "考考你，你還記得我剛買的手沖壺是什麼顏色、外號叫什麼嗎？",
        )
        assert r5.session_id == r1.session_id
        call5 = spy_chat.calls[4]
        assert call5.system_instruction is not None
        assert "## 當前對話短期摘要" in call5.system_instruction
        assert session_after_t4.summary in call5.system_instruction

        # 歷史視窗只包含第 3、4 輪（4 則）+ 防 OOC(1) + 第 5 輪最新輸入(1) = 6 則，絕不含第 1、2 輪原始提問與附圖
        assert len(call5.messages) == 6
        assert call5.messages[0].text_content == "好，營地離市區開車大概四十分鐘，晚上氣溫聽說只有十二度。"
        assert call5.messages[2].text_content == "那我晚上早點睡，明天再整理露營裝備清單好了。"
        history_5_text = "\n".join(m.text_content for m in call5.messages[:4])
        assert "[附圖：red_square.png]" not in history_5_text, "第 1 輪原文與附圖佔位符應已移出原始視窗"
        assert "這張是我剛拍的色卡" not in history_5_text, "第 1 輪原文應已移出原始視窗"
        assert "這週末我想帶這支咖啡壺去陽明山露營" not in history_5_text, "第 2 輪原文應已移出原始視窗"

        print(
            f"\n[第 5 輪 | Session #{r5.session_id} | 驗證前情提要注入]"
            f" (TTFT={r5.ttft_ms:.0f}ms, 首句={r5.first_chunk_ms:.0f}ms)"
        )
        print("  Prompt 驗證：System Prompt 已注入短期摘要；歷史原始訊息僅留第 3、4 輪（不含第 1、2 輪原文）")
        print(f"  Kuro 憑摘要回憶回覆：{r5.raw_reply}")

        # ---------------------------------------------------------------------
        # 第 6 輪（60 分鐘切分實測）：將 SQLite 中該 Session 的 last_active_at 往前調 61 分鐘
        # ---------------------------------------------------------------------
        stale_time_iso = (datetime.now(UTC) - timedelta(minutes=61)).isoformat()
        await db.connection.execute(
            "UPDATE chat_sessions SET last_active_at = ? WHERE id = ? AND character_id = ?",
            (stale_time_iso, r1.session_id, "kuro"),
        )
        await db.connection.commit()

        r6 = await service.chat(
            "kuro",
            "剛過了一個多小時，換個新話題，晚點吃什麼好？",
        )
        assert r6.session_id != r1.session_id, "修改 last_active_at 超過 60 分鐘後應自動建立新 Session"
        assert r6.session_summary == ""

        new_session = await store.get_session("kuro", r6.session_id)
        assert new_session is not None
        assert new_session.summary == ""
        assert new_session.summarized_up_to_id == 0

        call6 = spy_chat.calls[5]
        assert call6.system_instruction is not None
        assert "## 當前對話短期摘要" not in call6.system_instruction
        assert len(call6.messages) == 2  # 僅有 [防 OOC 提醒, 第 6 輪最新輸入]

        print("\n" + "-" * 72)
        print(
            f"[60 分鐘逾時切分驗證] 已將 Session #{r1.session_id} 的 last_active_at 調前 61 分鐘 -> "
            f"自動建立新 Session #{r6.session_id}"
        )
        print(
            f"  新 Session 狀態：summary='{new_session.summary}' | "
            f"summarized_up_to_id={new_session.summarized_up_to_id} | 送出歷史則數=0"
        )
        print(f"  Kuro 新視窗回覆：{r6.raw_reply}")
        print("=" * 72 + "\n")
