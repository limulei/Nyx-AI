"""Nyx 終端機互動測試介面（CLI）。

提供第一階段核心底層的實機驗收工具，支援：
- 切換 3 個不同風格角色（`/use kuro`、`/use haruka`、`/use rin`）
- 附帶本機圖片或音訊發問（`/attach <檔案路徑>`）
- 即時檢視串流分句（`SpeechChunk`）與 `[EMO]` 表情解析結果
- 隨時檢查各角色於 `data/nyx.db` 中的獨立記憶與核心記憶（`/memory`、`/core add`）
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from nyx.characters import CharacterLoadError, load_characters
from nyx.config import Settings, get_settings
from nyx.core import ChatService, DailyLLMBudgetGuard, PostTurnExtractor
from nyx.llm import (
    LLMProviderError,
    SpeechChunk,
    create_background_llm_provider,
    create_llm_provider,
)
from nyx.memory import (
    Database,
    LongTermMemoryStore,
    MediaStore,
    MediaStoreError,
    MemoryRepository,
    detect_media_kind_and_mime,
)

HELP_TEXT = """可用指令：
  /list                   列出所有已載入的角色卡
  /use <character_id>     切換目前對話角色（例如 /use kuro、/use haruka、/use rin）
  /attach <檔案路徑>       為下一則訊息附帶本機圖片或音訊（支援含空白與引號的路徑）
  /clear-attach           清除尚未送出的暫存附件清單
  /memory                 查看目前角色的獨立對話紀錄、附件與核心記憶
  /core add <內容>        為目前角色新增一筆核心記憶（立即注入該角色 Prompt 前綴）
  /help                   顯示這份說明
  /quit 或 /exit          結束程式並安全關閉資料庫"""


def parse_attach_path(raw_arg: str) -> Path:
    """清理使用者輸入的附件路徑（自動去除前後空白與成對單／雙引號）。"""
    cleaned = raw_arg.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        cleaned = cleaned[1:-1].strip()
    return Path(cleaned).expanduser()


def format_speech_chunk(index: int, chunk: SpeechChunk) -> str:
    """將單段 SpeechChunk 格式化為易讀的終端機輸出列（顯示切句編號與 EMO 標籤）。"""
    if chunk.emotion:
        return f"  [分句 #{index} | EMO:{chunk.emotion}] {chunk.text}"
    return f"  [分句 #{index}] {chunk.text}"


class InteractiveCLI:
    """封裝互動式 REPL 狀態與指令分派邏輯（方便獨立進行單元測試）。"""

    def __init__(
        self,
        service: ChatService,
        initial_character_id: str,
        *,
        output_fn: Callable[[str], None] = print,
    ) -> None:
        self._service: ChatService = service
        self._output: Callable[[str], None] = output_fn
        # 確認初始角色存在
        self._service.get_character(initial_character_id)
        self.current_character_id: str = initial_character_id
        self.pending_attachments: list[Path] = []

    def _print_characters(self) -> None:
        self._output("已載入的角色卡：")
        for card in self._service.list_characters():
            marker = "*" if card.character_id == self.current_character_id else " "
            tagline = f" — {card.tagline}" if card.tagline else ""
            self._output(f"  {marker} {card.character_id:<8} | {card.name}{tagline}")

    async def _print_memory_summary(self) -> None:
        cid = self.current_character_id
        card = self._service.get_character(cid)
        repo = self._service.repository

        total_msgs = await repo.count_messages(cid)
        recent_msgs = await repo.get_recent_messages(cid, limit=6)
        core_memories = await repo.list_core_memories(cid)

        self._output(f"=== [{card.name} ({cid})] 獨立記憶概覽 ===")
        latest_session = await self._service.session_store.get_latest_session(cid)
        if latest_session is not None:
            unsummarized_count = await self._service.session_store.count_unsummarized_messages(
                cid,
                latest_session.id,
                summarized_up_to_id=latest_session.summarized_up_to_id,
            )
            summary_preview = latest_session.summary or "（尚未產生滾動摘要）"
            self._output(
                f"當前短期視窗：Session #{latest_session.id} "
                f"（未摘要訊息：{unsummarized_count} 則，游標 <= #{latest_session.summarized_up_to_id}）"
            )
            self._output(f"短期視窗摘要：{summary_preview}")
        self._output(f"累積對話總則數：{total_msgs}")

        if core_memories:
            self._output(f"核心記憶（共 {len(core_memories)} 筆）：")
            for item in core_memories:
                recalled = item.last_recalled_at or "尚未召回"
                self._output(
                    f"  - #{item.id} [{item.category}] {item.content} "
                    f"(salience={item.salience}, hits={item.hits}, last={recalled})"
                )
        else:
            self._output("核心記憶：目前尚無資料（可用 /core add <內容> 新增）")

        if recent_msgs:
            self._output(f"最近 {len(recent_msgs)} 則對話：")
            for msg in recent_msgs:
                att_info = ""
                if msg.attachments:
                    names = ", ".join(f"{a.kind}:{a.relative_path}" for a in msg.attachments)
                    att_info = f" [附件: {names}]"
                preview = msg.content.replace("\n", " ")
                if len(preview) > 80:
                    preview = preview[:77] + "..."
                self._output(f"  [{msg.role}] {preview}{att_info}")
        else:
            self._output("近期對話：尚無任何紀錄")

    async def handle_command(self, line: str) -> bool:
        """處理以 `/` 開頭的控制指令；回傳 False 代表使用者要求離開。"""
        stripped = line.strip()
        parts = stripped.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/quit", "/exit"):
            self._output("已安全結束 Nyx 互動測試。")
            return False

        if cmd == "/help":
            self._output(HELP_TEXT)
            return True

        if cmd == "/list":
            self._print_characters()
            return True

        if cmd == "/use":
            if not arg:
                self._output("用法：/use <character_id>（例如 /use kuro、/use haruka、/use rin）")
                return True
            try:
                card = self._service.get_character(arg)
            except KeyError as exc:
                self._output(f"切換失敗：{exc}")
                return True

            self.current_character_id = card.character_id
            self.pending_attachments.clear()
            msg_count = await self._service.repository.count_messages(card.character_id)
            mem_count = len(await self._service.repository.list_core_memories(card.character_id))
            self._output(
                f"已切換角色為：{card.name} ({card.character_id}) "
                f"[既有訊息：{msg_count} 則、核心記憶：{mem_count} 筆]"
            )
            return True

        if cmd == "/attach":
            if not arg:
                self._output("用法：/attach <本機圖片或音訊路徑>")
                return True
            path = parse_attach_path(arg)
            if not path.is_file():
                self._output(f"找不到檔案：{path}")
                return True
            try:
                kind, mime = detect_media_kind_and_mime(path=path)
            except MediaStoreError as exc:
                self._output(f"附加失敗：{exc}")
                return True

            self.pending_attachments.append(path.resolve())
            self._output(
                f"已加入待傳送附件（{kind}, {mime}）：{path.name} "
                f"（目前共 {len(self.pending_attachments)} 個附件，輸入訊息後將一併送出）"
            )
            return True

        if cmd == "/clear-attach":
            self.pending_attachments.clear()
            self._output("已清空待傳送附件清單。")
            return True

        if cmd == "/memory":
            await self._print_memory_summary()
            return True

        if cmd == "/core":
            subparts = arg.split(maxsplit=1)
            if len(subparts) < 2 or subparts[0].lower() != "add" or not subparts[1].strip():
                self._output("用法：/core add <核心記憶內容>")
                return True
            item = await self._service.repository.add_core_memory(
                self.current_character_id,
                subparts[1].strip(),
            )
            self._output(
                f"已寫入 [{self.current_character_id}] 的核心記憶 #{item.id}：{item.content}"
            )
            return True

        self._output(f"未知指令：{cmd}（輸入 /help 查看可用指令）")
        return True

    async def handle_line(self, line: str) -> bool:
        """處理使用者單行輸入（指令或對話訊息）；回傳 False 代表結束迴圈。"""
        stripped = line.strip()
        if stripped.startswith("/"):
            return await self.handle_command(stripped)

        if not stripped and not self.pending_attachments:
            return True

        card = self._service.get_character(self.current_character_id)
        attachments_to_send = list(self.pending_attachments)
        self.pending_attachments.clear()

        self._output(f"\n{card.name} 回覆中（等待 API 回應...）")
        chunk_index = 0
        latency_metrics: dict[str, float | None] = {"ttft_ms": None, "first_chunk_ms": None}

        def _on_first_token(ttft_ms: float) -> None:
            latency_metrics["ttft_ms"] = ttft_ms
            self._output(f"  [已收到首字 | TTFT: {ttft_ms:.0f} ms] 串流生成中...")

        def _on_metrics(ttft_ms: float | None, first_chunk_ms: float | None) -> None:
            latency_metrics["ttft_ms"] = ttft_ms
            latency_metrics["first_chunk_ms"] = first_chunk_ms

        try:
            async for chunk in self._service.stream_turn(
                self.current_character_id,
                stripped,
                attachment_paths=attachments_to_send,
                on_first_token=_on_first_token,
                on_metrics=_on_metrics,
            ):
                chunk_index += 1
                self._output(format_speech_chunk(chunk_index, chunk))
        except (LLMProviderError, MediaStoreError, ValueError) as exc:
            # 發生錯誤時將原附件放回，方便使用者修正後重試
            self.pending_attachments = attachments_to_send
            self._output(f"對話執行失敗：{exc}")
            return True

        if chunk_index == 0:
            self._output("  （模型回傳了空白內容）")

        ttft_val = latency_metrics["ttft_ms"]
        first_chunk_val = latency_metrics["first_chunk_ms"]
        ttft_text = f"{ttft_val:.0f} ms" if ttft_val is not None else "N/A"
        first_chunk_text = f"{first_chunk_val:.0f} ms" if first_chunk_val is not None else "N/A"
        self._output(f"  [TTFT 首字耗時: {ttft_text} | 首句耗時: {first_chunk_text}]")
        self._output("")
        return True


def _pick_initial_character(available_ids: list[str], requested: str | None) -> str:
    """決定啟動時預設選取的角色 ID。"""
    if requested:
        return requested
    if "kuro" in available_ids:
        return "kuro"
    return available_ids[0]


async def run_interactive_cli(
    settings: Settings,
    *,
    initial_character: str | None = None,
) -> int:
    """初始化 Nyx 核心元件並啟動互動式終端機迴圈。"""
    try:
        registry = load_characters(settings.resolved_characters_dir)
    except CharacterLoadError as exc:
        print(f"角色卡載入失敗：{exc}", file=sys.stderr)
        return 1

    try:
        provider = create_llm_provider(settings)
    except LLMProviderError as exc:
        print(f"LLM Provider 初始化失敗：{exc}", file=sys.stderr)
        print(
            "請確認已複製 .env.example 為 .env（一般設定）與 .env.secrets.example 為 .env.secrets，"
            "並在 .env.secrets 填入對應的 GEMINI_API_KEY 或 OPENAI_API_KEY。",
            file=sys.stderr,
        )
        return 1

    start_cid = _pick_initial_character(registry.ids(), initial_character)
    if start_cid not in registry:
        print(
            f"找不到指定的啟動角色 '{start_cid}'，可用角色：{', '.join(registry.ids())}",
            file=sys.stderr,
        )
        return 1

    async with Database(settings.resolved_db_path) as db:
        repo = MemoryRepository(db)
        media_store = MediaStore(settings.resolved_media_dir)
        long_term_store = LongTermMemoryStore(db)
        budget_guard = DailyLLMBudgetGuard()
        try:
            bg_provider = create_background_llm_provider(settings)
        except LLMProviderError:
            bg_provider = provider
        post_turn_extractor = PostTurnExtractor(
            store=long_term_store,
            provider=bg_provider,
            budget_guard=budget_guard,
        )
        service = ChatService(
            registry=registry,
            repository=repo,
            media_store=media_store,
            provider=provider,
            summarizer_provider=bg_provider,
            post_turn_extractor=post_turn_extractor,
            enable_long_term_memory=True,
            history_window_size=settings.history_window_size,
        )
        cli = InteractiveCLI(service, start_cid)

        print("==================================================")
        print("Nyx 第一階段核心底層 — 終端機互動測試工具")
        print(f"LLM Provider : {provider.provider_name} ({provider.model_name})")
        print(f"SQLite 資料庫 : {settings.resolved_db_path}")
        print(f"多模態媒體庫  : {settings.resolved_media_dir}")
        print("==================================================")
        cli._print_characters()
        print("輸入 /help 查看全部指令，或直接開始聊天（/quit 離開）。\n")

        while True:
            att_badge = (
                f" [待送附件:{len(cli.pending_attachments)}]" if cli.pending_attachments else ""
            )
            prompt = f"你 -> [{cli.current_character_id}]{att_badge}> "
            try:
                line = await asyncio.to_thread(input, prompt)
            except (EOFError, KeyboardInterrupt):
                print("\n已安全結束 Nyx 互動測試。")
                break

            should_continue = await cli.handle_line(line)
            if not should_continue:
                break

        # 關閉資料庫前優雅取消閒置計時器並等待執行中的背景任務安全結束
        await service.shutdown_background_tasks()

    return 0


def main(argv: Sequence[str] | None = None) -> None:
    """CLI 命令列進入點（對應 `uv run nyx`）。"""
    parser = argparse.ArgumentParser(
        prog="nyx",
        description="Nyx 第一階段核心底層終端機互動測試腳本",
    )
    parser.add_argument(
        "-c",
        "--character",
        default=None,
        help="啟動時預設選擇的 character_id（例如 kuro、haruka、rin）",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    settings = get_settings()
    exit_code = asyncio.run(run_interactive_cli(settings, initial_character=args.character))
    if exit_code != 0:
        raise SystemExit(exit_code)
