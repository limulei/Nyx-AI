"""Milestone 2 單元測試：SQLite WAL 記憶庫、角色嚴格隔離與多模態附件存儲。"""

from __future__ import annotations

from pathlib import Path

import pytest

from nyx.memory import (
    AttachmentRef,
    Database,
    MediaStore,
    MediaStoreError,
    MemoryRepository,
)


async def test_database_wal_mode_tables_and_indexes(tmp_path: Path) -> None:
    """驗證 SQLite 啟用 WAL 模式，統一僅建立 chat_messages（無重複舊 messages 表）與索引。"""
    db_path = tmp_path / "data" / "nyx.db"
    async with Database(db_path) as db:
        assert db_path.is_file()
        assert await db.get_journal_mode() == "wal"

        async with db.connection.execute(
            "SELECT type, name FROM sqlite_master WHERE type IN ('table', 'index')"
        ) as cursor:
            rows = await cursor.fetchall()

        tables = {row["name"] for row in rows if row["type"] == "table"}
        indexes = {row["name"] for row in rows if row["type"] == "index"}

        assert {
            "chat_sessions",
            "chat_messages",
            "core_memory",
            "diaries",
            "lorebook",
            "memory_cursors",
            "self_notes",
        }.issubset(tables)
        assert "messages" not in tables
        assert {
            "idx_chat_messages_char_session_id",
            "idx_core_memory_char_salience",
            "idx_diaries_char_date",
            "idx_diaries_char_salience",
            "idx_lorebook_char_enabled",
        }.issubset(indexes)


async def test_legacy_messages_table_migrated_deduped_and_dropped(tmp_path: Path) -> None:
    """驗證舊資料庫的重複 messages 表會自動去重搬遷至 chat_messages 並移除舊表。"""
    import sqlite3

    db_path = tmp_path / "legacy_dual_messages.db"
    raw = sqlite3.connect(db_path)
    try:
        raw.executescript(
            """
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                character_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                attachments_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            );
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
            INSERT INTO chat_sessions (id, character_id, last_active_at, created_at)
            VALUES (1, 'kuro', '2026-11-27T10:00:00+00:00', '2026-11-27T10:00:00+00:00');
            INSERT INTO chat_messages (session_id, character_id, role, content, attachments_json, created_at)
            VALUES (1, 'kuro', 'user', '已經在 chat_messages 裡的訊息', NULL, '2026-11-27T10:00:00+00:00');
            -- 舊表內含一筆重複（應去重）與一筆僅存舊表的唯一訊息（應搬遷）
            INSERT INTO messages (character_id, role, content, attachments_json, created_at)
            VALUES ('kuro', 'user', '已經在 chat_messages 裡的訊息', '[]', '2026-11-27T10:00:00+00:00');
            INSERT INTO messages (character_id, role, content, attachments_json, created_at)
            VALUES ('kuro', 'user', '早期只寫在舊表的歷史訊息', '[]', '2026-11-26T09:00:00+00:00');
            """
        )
        raw.commit()
    finally:
        raw.close()

    async with Database(db_path) as db:
        async with db.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ) as cur:
            tables = {str(r["name"]) for r in await cur.fetchall()}
        assert "messages" not in tables

        repo = MemoryRepository(db)
        msgs = await repo.get_recent_messages("kuro", limit=10)
        assert len(msgs) == 2
        assert {m.content for m in msgs} == {
            "已經在 chat_messages 裡的訊息",
            "早期只寫在舊表的歷史訊息",
        }


async def test_messages_character_isolation_and_recent_ordering(tmp_path: Path) -> None:
    """驗證三個角色的對話紀錄完全獨立不互通，且近期訊息依時間正序回傳。"""
    async with Database(tmp_path / "nyx.db") as db:
        repo = MemoryRepository(db)

        await repo.add_message("kuro", "user", "Kuro 第一句")
        await repo.add_message("haruka", "user", "Haruka 專屬悄悄話")
        await repo.add_message("kuro", "assistant", "Kuro 第一句回覆")
        await repo.add_message("rin", "user", "Rin 揪團吃夜市")
        await repo.add_message("kuro", "user", "Kuro 第二句")

        assert await repo.count_messages("kuro") == 3
        assert await repo.count_messages("haruka") == 1
        assert await repo.count_messages("rin") == 1

        # 取 Kuro 最近 2 則，應由舊到新排序，且不含其他角色訊息
        kuro_recent = await repo.get_recent_messages("kuro", limit=2)
        assert [m.content for m in kuro_recent] == ["Kuro 第一句回覆", "Kuro 第二句"]
        assert all(m.character_id == "kuro" for m in kuro_recent)

        haruka_msgs = await repo.get_recent_messages("haruka", limit=10)
        assert [m.content for m in haruka_msgs] == ["Haruka 專屬悄悄話"]

        rin_msgs = await repo.get_recent_messages("rin", limit=10)
        assert [m.content for m in rin_msgs] == ["Rin 揪團吃夜市"]


async def test_multimodal_attachments_stored_on_disk_and_referenced_in_db(
    tmp_path: Path,
) -> None:
    """驗證圖片與音訊歸檔至 data/media/<character_id>/，資料庫僅儲存輕量 JSON 參照。"""
    media_store = MediaStore(tmp_path / "media")

    # 建立測試用假圖片與假音訊檔
    sample_img = tmp_path / "cat.png"
    img_bytes = b"\x89PNG\r\n\x1a\nFAKE_PNG_PAYLOAD"
    sample_img.write_bytes(img_bytes)

    sample_audio = tmp_path / "voice.ogg"
    audio_bytes = b"OggS_FAKE_AUDIO_PAYLOAD"
    sample_audio.write_bytes(audio_bytes)

    img_ref = media_store.save_file("kuro", sample_img)
    audio_ref = media_store.save_file("kuro", sample_audio)
    rin_bytes_ref = media_store.save_bytes(
        "rin", b"FAKE_WEBP_BYTES", mime_type="image/webp", original_filename="snack.webp"
    )

    assert img_ref.kind == "image"
    assert img_ref.mime_type == "image/png"
    assert img_ref.relative_path.startswith("kuro/")
    assert media_store.resolve_path(img_ref).read_bytes() == img_bytes

    assert audio_ref.kind == "audio"
    assert audio_ref.mime_type == "audio/ogg"
    assert audio_ref.relative_path.startswith("kuro/")
    assert media_store.resolve_path(audio_ref).read_bytes() == audio_bytes

    assert rin_bytes_ref.kind == "image"
    assert rin_bytes_ref.relative_path.startswith("rin/")
    assert media_store.resolve_path(rin_bytes_ref).read_bytes() == b"FAKE_WEBP_BYTES"

    async with Database(tmp_path / "nyx.db") as db:
        repo = MemoryRepository(db)
        saved = await repo.add_message(
            "kuro",
            "user",
            "幫我看這張圖並聽這段語音",
            attachments=[img_ref, audio_ref],
        )
        assert len(saved.attachments) == 2

        reloaded = await repo.get_recent_messages("kuro", limit=5)
        assert len(reloaded) == 1
        assert [a.kind for a in reloaded[0].attachments] == ["image", "audio"]
        assert reloaded[0].attachments[0].relative_path == img_ref.relative_path
        assert reloaded[0].attachments[1].mime_type == "audio/ogg"

        # 確認其他角色查不到這則附件訊息
        assert await repo.get_recent_messages("haruka", limit=5) == []

    # 不支援的檔案類型應明確拒絕
    bad_file = tmp_path / "notes.txt"
    bad_file.write_text("plain text", encoding="utf-8")
    with pytest.raises(MediaStoreError, match="不支援的媒體檔案類型"):
        media_store.save_file("kuro", bad_file)

    # 防範路徑穿越攻擊
    evil_ref = AttachmentRef(
        kind="image",
        relative_path="../../outside.png",
        mime_type="image/png",
    )
    with pytest.raises(MediaStoreError, match="不安全的附件路徑"):
        media_store.resolve_path(evil_ref)


async def test_core_memory_isolation_and_recall_tracking(tmp_path: Path) -> None:
    """驗證核心記憶依 salience 排序、跨角色隔離，以及 hits / last_recalled_at 更新。"""
    async with Database(tmp_path / "nyx.db") as db:
        repo = MemoryRepository(db)

        kuro_low = await repo.add_core_memory("kuro", "使用者喜歡黑咖啡", category="preference", salience=1.0)
        kuro_high = await repo.add_core_memory("kuro", "使用者目前在開發 Nyx 專案", category="project", salience=2.5)
        haruka_mem = await repo.add_core_memory("haruka", "使用者喜歡草莓蛋糕", category="preference", salience=3.0)

        kuro_list = await repo.list_core_memories("kuro")
        assert [m.id for m in kuro_list] == [kuro_high.id, kuro_low.id]

        haruka_list = await repo.list_core_memories("haruka")
        assert [m.id for m in haruka_list] == [haruka_mem.id]

        # 嘗試用 kuro 的身分同時召回 kuro 與 haruka 的 ID，僅應更新 kuro 自己的記憶
        updated = await repo.record_core_memory_recall("kuro", [kuro_high.id, haruka_mem.id])
        assert updated == 1

        kuro_after = {m.id: m for m in await repo.list_core_memories("kuro")}
        assert kuro_after[kuro_high.id].hits == 1
        assert kuro_after[kuro_high.id].last_recalled_at is not None
        assert kuro_after[kuro_low.id].hits == 0
        assert kuro_after[kuro_low.id].last_recalled_at is None

        # Haruka 的記憶完全不受影響
        haruka_after = (await repo.list_core_memories("haruka"))[0]
        assert haruka_after.hits == 0
        assert haruka_after.last_recalled_at is None

        # 跨角色刪除不得生效
        assert await repo.delete_core_memory("kuro", haruka_mem.id) is False
        assert len(await repo.list_core_memories("haruka")) == 1
        assert await repo.delete_core_memory("haruka", haruka_mem.id) is True
        assert await repo.list_core_memories("haruka") == []


async def test_diaries_and_lorebook_isolation(tmp_path: Path) -> None:
    """驗證日記與設定書（Lorebook）的角色隔離、遺忘曲線欄位與關鍵字比對。"""
    async with Database(tmp_path / "nyx.db") as db:
        repo = MemoryRepository(db)

        # --- 日記測試 ---
        d1 = await repo.add_diary("haruka", "2026-11-23", "一起聊了加班的辛苦", mood="WORRIED", salience=1.5)
        d2 = await repo.add_diary("haruka", "2026-11-24", "分享了巷口草莓蛋糕", mood="HAPPY", salience=2.0)
        rin_d = await repo.add_diary("rin", "2026-11-24", "打賭明天六點起床運動", mood="LAUGH", salience=1.8)

        haruka_diaries = await repo.list_diaries("haruka")
        assert [d.id for d in haruka_diaries] == [d2.id, d1.id]

        # 僅更新 haruka 自己的日記命中次數，不影響 rin
        assert await repo.record_diary_recall("haruka", [d2.id, rin_d.id]) == 1
        haruka_diaries_after = {d.id: d for d in await repo.list_diaries("haruka")}
        assert haruka_diaries_after[d2.id].hits == 1
        assert haruka_diaries_after[d2.id].last_recalled_at is not None
        assert (await repo.list_diaries("rin"))[0].hits == 0

        # --- Lorebook 測試 ---
        await repo.add_lorebook_entry(
            "kuro",
            title="NAS 主機規格",
            content="目標部署在 i3-8100 / 8GB RAM 輕量 NAS 上。",
            keywords=["NAS", "部署"],
            priority=10,
        )
        await repo.add_lorebook_entry(
            "kuro",
            title="已停用的舊設定",
            content="不應被觸發",
            keywords=["NAS"],
            priority=99,
            enabled=False,
        )
        await repo.add_lorebook_entry(
            "rin",
            title="Rin 的 NAS 秘密基地",
            content="這是 Rin 專屬設定，不該出現在 Kuro 查詢中。",
            keywords=["NAS"],
            priority=50,
        )

        kuro_hits = await repo.find_matching_lorebook("kuro", "我們下週要準備把系統放到 nas 上")
        assert len(kuro_hits) == 1
        assert kuro_hits[0].title == "NAS 主機規格"

        rin_hits = await repo.find_matching_lorebook("rin", "nas 準備好了嗎")
        assert len(rin_hits) == 1
        assert rin_hits[0].title == "Rin 的 NAS 秘密基地"
