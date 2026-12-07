"""Milestone 4 端對端測試：Prompt 組裝、ChatService 多角色隔離與 CLI 互動流程。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from nyx.characters import load_characters
from nyx.cli import InteractiveCLI, parse_attach_path
from nyx.config import Settings
from nyx.core import ChatService, PromptBuilder
from nyx.llm import BaseLLMProvider, ChatMessage, ContentPart, LLMGenerateOptions
from nyx.memory import AttachmentRef, Database, MediaStore, MemoryRepository


@dataclass
class RecordedCall:
    """記錄 FakeLLMProvider 收到的單次呼叫內容，供斷言驗證。"""

    system_instruction: str | None
    messages: list[ChatMessage]


class FakeLLMProvider(BaseLLMProvider):
    """離線測試用假 LLM Provider，依序回傳預設的串流文字片段並記錄收到的 Prompt。"""

    def __init__(self, scripted_streams: list[list[str]]) -> None:
        self._scripted: list[list[str]] = list(scripted_streams)
        self.calls: list[RecordedCall] = []

    @property
    def provider_name(self) -> str:
        return "fake"

    @property
    def model_name(self) -> str:
        return "fake-multimodal-v1"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        chunks = [delta async for delta in self.stream(messages, system_instruction=system_instruction, options=options)]
        return "".join(chunks)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        self.calls.append(
            RecordedCall(
                system_instruction=system_instruction,
                messages=list(messages),
            )
        )
        deltas = self._scripted.pop(0) if self._scripted else ["[EMO:NEUTRAL] 預設回覆。"]
        for delta in deltas:
            yield delta


def test_prompt_builder_cache_friendly_prefix_and_ooc_reminder(tmp_path: Path) -> None:
    """驗證固定角色卡 + 核心記憶置頂於靜態前綴，防 OOC 提醒緊鄰最新多模態訊息之前。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    kuro = registry.get("kuro")

    img_path = tmp_path / "shot.png"
    img_path.write_bytes(b"\x89PNG_TEST")

    builder = PromptBuilder()
    from nyx.memory import CoreMemoryItem, DiaryItem, MessageRecord

    core_mem = CoreMemoryItem(
        id=1,
        character_id="kuro",
        category="project",
        content="使用者正在開發 Nyx 專案",
        salience=2.0,
        hits=0,
        created_at="2026-11-24T00:00:00+00:00",
        updated_at="2026-11-24T00:00:00+00:00",
    )
    diary = DiaryItem(
        id=1,
        character_id="kuro",
        diary_date="2026-11-24",
        summary="一起完成了 SQLite WAL 記憶庫。",
        mood="SLIGHT_SMILE",
        created_at="2026-11-24T00:00:00+00:00",
    )
    past_msg = MessageRecord(
        id=1,
        character_id="kuro",
        role="user",
        content="之前傳過這張截圖",
        attachments=[
            AttachmentRef(
                kind="image",
                relative_path="kuro/old.png",
                mime_type="image/png",
                original_filename="old.png",
                size_bytes=128,
            )
        ],
        created_at="2026-11-24T00:00:00+00:00",
    )

    built = builder.build(
        kuro,
        user_text="幫我看這張新截圖",
        user_media_parts=[ContentPart.from_file(img_path)],
        history=[past_msg],
        core_memories=[core_mem],
        diaries=[diary],
    )

    # 1. 靜態前綴順序：角色卡人設 -> 說話規則 -> 表情規則 -> Few-Shot -> 核心記憶 -> 日記
    sys_prompt = built.system_instruction
    idx_persona = sys_prompt.index("## 底層人設")
    idx_rules = sys_prompt.index("## 說話與互動規則")
    idx_emo = sys_prompt.index("## 表情標籤規則")
    idx_few_shot = sys_prompt.index("## 對話風格範例")
    idx_core = sys_prompt.index("使用者正在開發 Nyx 專案")
    idx_diary = sys_prompt.index("一起完成了 SQLite WAL 記憶庫。")
    assert idx_persona < idx_rules < idx_emo < idx_few_shot < idx_core < idx_diary
    assert "防 OOC" not in sys_prompt

    # 2. 訊息結構：[歷史(文字註記舊附件), 防 OOC system 提醒, 最新多模態 user 訊息]
    assert len(built.messages) == 3
    assert built.messages[0].role == "user"
    assert not built.messages[0].has_multimodal
    assert "old.png" in built.messages[0].text_content

    assert built.messages[1].role == "system"
    assert "防 OOC" in built.messages[1].text_content
    assert kuro.name in built.messages[1].text_content

    assert built.messages[2].role == "user"
    assert built.messages[2].has_multimodal
    assert [p.kind for p in built.messages[2].parts] == ["text", "image"]


async def test_chat_service_multimodal_stream_and_three_character_isolation(
    tmp_path: Path,
) -> None:
    """驗證完整多模態串流對話、媒體歸檔、核心記憶召回計數，以及三角色記憶完全隔離。"""
    from conftest import build_test_characters_dir

    registry = load_characters(build_test_characters_dir(tmp_path))

    img_file = tmp_path / "desk.png"
    img_file.write_bytes(b"\x89PNG_DESK_PHOTO")
    audio_file = tmp_path / "memo.ogg"
    audio_file.write_bytes(b"OggS_VOICE_MEMO")

    fake_provider = FakeLLMProvider(
        scripted_streams=[
            ["[EMO:SIGH] ", "你桌面線也太亂了吧！", "快點整理一下。"],
            ["[EMO:WARM_SMILE] ", "晚安呀，今天過得還順利嗎？"],
            ["[EMO:GRIN] ", "走啦！晚上直接去逛夜市吃爆！"],
        ]
    )

    async with Database(tmp_path / "data" / "nyx.db") as db:
        repo = MemoryRepository(db)
        media_store = MediaStore(tmp_path / "data" / "media")
        service = ChatService(
            registry=registry,
            repository=repo,
            media_store=media_store,
            provider=fake_provider,
        )

        # 僅為 kuro 寫入一筆核心記憶
        kuro_mem = await repo.add_core_memory("kuro", "使用者喜歡喝無糖美式咖啡", category="preference")

        # 1. 與 kuro 進行多模態對話（文字 + 圖片 + 音訊）
        kuro_result = await service.chat(
            "kuro",
            "幫我看一下桌面順便聽這段語音",
            attachment_paths=[img_file, audio_file],
        )

        assert kuro_result.character_id == "kuro"
        assert [c.text for c in kuro_result.speech_chunks] == [
            "你桌面線也太亂了吧！",
            "快點整理一下。",
        ]
        assert kuro_result.speech_chunks[0].emotion == "sigh"
        assert kuro_result.recalled_core_memory_ids == [kuro_mem.id]

        # 驗證附件確實歸檔至 media/kuro/ 且寫入 DB attachments_json
        assert len(kuro_result.user_message.attachments) == 2
        assert all(
            a.relative_path.startswith("kuro/") for a in kuro_result.user_message.attachments
        )
        for ref in kuro_result.user_message.attachments:
            assert media_store.resolve_path(ref).is_file()

        # 驗證 Provider 收到實際圖片與音訊 ContentPart
        kuro_call = fake_provider.calls[0]
        assert kuro_call.system_instruction is not None
        assert "無糖美式咖啡" in kuro_call.system_instruction
        assert [p.kind for p in kuro_call.messages[-1].parts] == ["text", "image", "audio"]

        # 驗證 kuro 的核心記憶 hits 與 last_recalled_at 已自動更新
        refreshed_mem = (await repo.list_core_memories("kuro"))[0]
        assert refreshed_mem.hits == 1
        assert refreshed_mem.last_recalled_at is not None

        # 2. 依序切換與 haruka、rin 對話，確認完全隔離不沾染 kuro 記憶
        await service.chat("haruka", "今天有點累")
        await service.chat("rin", "週末要幹嘛")

        haruka_call = fake_provider.calls[1]
        rin_call = fake_provider.calls[2]
        for other_call in (haruka_call, rin_call):
            assert other_call.system_instruction is not None
            assert "無糖美式咖啡" not in other_call.system_instruction
            all_msg_text = "\n".join(m.text_content for m in other_call.messages)
            assert "桌面" not in all_msg_text
            assert "整理一下" not in all_msg_text

        assert await repo.count_messages("kuro") == 2
        assert await repo.count_messages("haruka") == 2
        assert await repo.count_messages("rin") == 2


async def test_chat_service_lorebook_injected_without_mutating_static_prefix(
    tmp_path: Path,
) -> None:
    """驗證命中 Lorebook 時注入於動態防 OOC 提醒，保持頂部靜態 system_instruction 不變（利於快取）。"""
    settings = Settings(_env_file=None)
    registry = load_characters(settings.resolved_characters_dir)
    fake_provider = FakeLLMProvider(
        scripted_streams=[
            ["[EMO:NEUTRAL] 沒問題，今天先聊聊。"],
            ["[EMO:SERIOUS] 放上輕量 NAS 記得控制記憶體。"],
        ]
    )

    async with Database(tmp_path / "nyx.db") as db:
        repo = MemoryRepository(db)
        await repo.add_lorebook_entry(
            "kuro",
            title="部署目標主機",
            content="未來會跑在 i3-8100 / 8GB RAM 的 NAS 上。",
            keywords=["NAS"],
        )
        service = ChatService(
            registry=registry,
            repository=repo,
            media_store=MediaStore(tmp_path / "media"),
            provider=fake_provider,
        )

        await service.chat("kuro", "今天天氣不錯")
        await service.chat("kuro", "準備把服務放上 NAS 了")

        # 兩輪的頂部靜態前綴完全一致（保護 Prompt Cache），且第二輪動態提醒包含 Lorebook
        assert fake_provider.calls[0].system_instruction == fake_provider.calls[1].system_instruction
        assert "i3-8100" not in fake_provider.calls[0].messages[-2].text_content
        assert "i3-8100" in fake_provider.calls[1].messages[-2].text_content


async def test_interactive_cli_commands_and_isolation(tmp_path: Path) -> None:
    """驗證 CLI 路徑解析與 /list、/core add、/attach、/memory、/use、/quit 互動流程。"""
    assert parse_attach_path('  "D:/pics/my cat.png"  ') == Path("D:/pics/my cat.png")
    assert parse_attach_path("'sample.wav'") == Path("sample.wav")

    from conftest import build_test_characters_dir

    registry = load_characters(build_test_characters_dir(tmp_path))
    fake_provider = FakeLLMProvider(
        scripted_streams=[
            ["[EMO:SMIRK] ", "這張測試圖看起來完全正常。"],
        ]
    )

    sample_img = tmp_path / "my photo.png"
    sample_img.write_bytes(b"\x89PNG_CLI")

    outputs: list[str] = []
    async with Database(tmp_path / "nyx.db") as db:
        service = ChatService(
            registry=registry,
            repository=MemoryRepository(db),
            media_store=MediaStore(tmp_path / "media"),
            provider=fake_provider,
        )
        cli = InteractiveCLI(service, "kuro", output_fn=outputs.append)

        assert await cli.handle_line("/list") is True
        assert await cli.handle_line("/core add 喜歡寫乾淨的 Python 程式") is True
        assert await cli.handle_line(f'/attach "{sample_img}"') is True
        assert len(cli.pending_attachments) == 1

        assert await cli.handle_line("幫我看看這張圖") is True
        assert cli.pending_attachments == []
        assert any("已收到首字 | TTFT:" in line for line in outputs)
        assert any("EMO:smirk" in line and "這張測試圖看起來完全正常。" in line for line in outputs)
        assert any("TTFT 首字耗時:" in line and "首句耗時:" in line for line in outputs)

        outputs.clear()
        assert await cli.handle_line("/memory") is True
        assert any("累積對話總則數：2" in line for line in outputs)
        assert any("喜歡寫乾淨的 Python 程式" in line for line in outputs)

        # 切換至 haruka 後查看 /memory，確認與 kuro 記憶完全隔離
        outputs.clear()
        assert await cli.handle_line("/use haruka") is True
        assert cli.current_character_id == "haruka"
        assert await cli.handle_line("/memory") is True
        assert any("累積對話總則數：0" in line for line in outputs)
        assert all("喜歡寫乾淨的 Python 程式" not in line for line in outputs)

        assert await cli.handle_line("/quit") is False
