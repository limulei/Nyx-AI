"""主對話協調服務（ChatService）。

串聯角色卡登錄表、單一聊天視窗短期上下文（SessionStore + RollingSummaryManager）、
輕量媒體存儲、Prompt 組裝器、多模態 LLM Provider、輕量白名單工具迴圈（Tool Loop）
與升級版 TTS 串流切句器，同時保持與既有多角色記憶介面與 CLI 的完整相容。
"""

from __future__ import annotations

import inspect
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nyx.characters import CharacterCard, CharacterRegistry
from nyx.core.long_term_memory import (
    DEFAULT_RECENT_DIARY_DAYS,
    build_long_term_memory_block,
    format_self_notes_opening_block,
)
from nyx.core.post_turn_extractor import PostTurnExtractor
from nyx.core.prompt_builder import PromptBuilder
from nyx.core.retrieval_gate import MemoryRetrievalGate
from nyx.core.rolling_summary import RollingSummaryManager
from nyx.llm import (
    BaseLLMProvider,
    ChatMessage,
    ContentPart,
    LLMGenerateOptions,
    SpeechChunk,
    ToolCall,
    ToolSpec,
    iter_speech_chunks,
    use_usage_context,
)
from nyx.memory import (
    DEFAULT_CONTEXT_WINDOW_TURNS,
    DEFAULT_SELF_NOTES_OPENING_LIMIT,
    DEFAULT_SESSION_TIMEOUT_MINUTES,
    DEFAULT_SUMMARY_BATCH_TURNS,
    DEFAULT_SUMMARY_MAX_CHARS,
    DEFAULT_SUMMARY_TRIGGER_TURNS,
    AttachmentRef,
    ChatSessionMessage,
    ExternalKnowledgeStore,
    FTSMemoryRetriever,
    IncognitoSessionStore,
    LongTermMemoryStore,
    MediaStore,
    MemoryRepository,
    MessageRecord,
    SessionStore,
    format_external_reference_block,
)
from nyx.tools import ToolContext, ToolRegistry, ToolStatusEvent

# 單輪對話允許的最大工具呼叫輪次（防止無窮迴圈與過高延遲）
DEFAULT_MAX_TOOL_ROUNDS: int = 3


@dataclass(frozen=True, slots=True)
class ChatTurnResult:
    """單輪完整對話的彙總結果（供非串流呼叫、WebSocket 或測試驗證使用）。"""

    character_id: str
    session_id: int | None
    user_message: MessageRecord | ChatSessionMessage
    assistant_message: MessageRecord | ChatSessionMessage
    raw_reply: str
    speech_chunks: list[SpeechChunk]
    recalled_core_memory_ids: list[int]
    session_summary: str = ""
    ttft_ms: float | None = None
    first_chunk_ms: float | None = None
    recalled_fts_count: int = 0
    retrieval_latency_ms: float = 0.0
    tool_calls_count: int = 0
    incognito: bool = False
    incognito_routed: bool = False
    agent_handoffs: tuple[dict[str, Any], ...] = ()


class ChatService:
    """協調單一角色的多模態串流對話、有上限工具迴圈、短期視窗與背景記憶管線。"""

    def __init__(
        self,
        *,
        registry: CharacterRegistry,
        media_store: MediaStore,
        provider: BaseLLMProvider,
        repository: MemoryRepository | None = None,
        session_store: SessionStore | None = None,
        incognito_store: IncognitoSessionStore | None = None,
        summarizer_provider: BaseLLMProvider | None = None,
        post_turn_extractor: PostTurnExtractor | None = None,
        enable_long_term_memory: bool = False,
        retrieval_gate: MemoryRetrievalGate | None = None,
        enable_fts_retrieval: bool | None = None,
        prompt_builder: PromptBuilder | None = None,
        tool_registry: ToolRegistry | None = None,
        external_store: ExternalKnowledgeStore | None = None,
        max_tool_rounds: int = DEFAULT_MAX_TOOL_ROUNDS,
        history_window_size: int = DEFAULT_CONTEXT_WINDOW_TURNS * 2,
        session_timeout_minutes: int = DEFAULT_SESSION_TIMEOUT_MINUTES,
        context_window_turns: int | None = None,
        summary_trigger_turns: int = DEFAULT_SUMMARY_TRIGGER_TURNS,
        summary_batch_turns: int = DEFAULT_SUMMARY_BATCH_TURNS,
        summary_max_chars: int = DEFAULT_SUMMARY_MAX_CHARS,
        min_speech_chars: int = 6,
        soft_max_speech_chars: int = 25,
        first_chunk_soft_max_chars: int = 15,
        clock: Callable[[], datetime] | None = None,
        is_trend_radar_enabled: Callable[[], bool] | None = None,
    ) -> None:
        if session_store is None and repository is None:
            raise ValueError("ChatService 初始化時必須提供 session_store 或 repository 至少其一")
        if max_tool_rounds < 0:
            raise ValueError("max_tool_rounds 不可小於 0")

        self._registry: CharacterRegistry = registry
        self._repository: MemoryRepository | None = repository
        self._session_store: SessionStore = (
            session_store if session_store is not None else SessionStore(repository.database)  # type: ignore[union-attr]
        )
        self._media_store: MediaStore = media_store
        self._provider: BaseLLMProvider = provider
        self._tool_registry: ToolRegistry | None = tool_registry
        self._external_store: ExternalKnowledgeStore | None = external_store
        self._max_tool_rounds: int = max_tool_rounds
        self._post_turn_extractor: PostTurnExtractor | None = post_turn_extractor
        self._enable_long_term_memory: bool = (
            enable_long_term_memory or post_turn_extractor is not None
        )
        use_fts = (
            enable_fts_retrieval
            if enable_fts_retrieval is not None
            else (retrieval_gate is not None or self._enable_long_term_memory)
        )
        self._retrieval_gate: MemoryRetrievalGate | None = (
            retrieval_gate
            if retrieval_gate is not None
            else (
                MemoryRetrievalGate(FTSMemoryRetriever(self._session_store.database))
                if use_fts
                else None
            )
        )
        self._prompt_builder: PromptBuilder = prompt_builder or PromptBuilder()
        self._session_timeout_minutes: int = session_timeout_minutes
        # 預設取最近 8 輪（16 則）未摘要訊息；若明確傳入 context_window_turns 則優先採用
        self._context_window_messages: int = (
            context_window_turns * 2
            if context_window_turns is not None
            else min(history_window_size, DEFAULT_CONTEXT_WINDOW_TURNS * 2)
        )
        self._min_speech_chars: int = min_speech_chars
        self._soft_max_speech_chars: int = soft_max_speech_chars
        self._first_chunk_soft_max_chars: int = first_chunk_soft_max_chars
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
        self._is_trend_radar_enabled: Callable[[], bool] | None = is_trend_radar_enabled
        self._incognito_store: IncognitoSessionStore = (
            incognito_store
            if incognito_store is not None
            else IncognitoSessionStore(clock=self._clock)
        )

        self._summary_manager: RollingSummaryManager = RollingSummaryManager(
            session_store=self._session_store,
            summarizer_provider=summarizer_provider or provider,
            trigger_turns=summary_trigger_turns,
            batch_turns=summary_batch_turns,
            max_summary_chars=summary_max_chars,
        )

    @property
    def provider(self) -> BaseLLMProvider:
        """取得目前使用的主對話 LLM Provider。"""
        return self._provider

    @property
    def tool_registry(self) -> ToolRegistry | None:
        """取得掛載的輕量工具註冊表（未啟用時為 None）。"""
        return self._tool_registry

    @property
    def repository(self) -> MemoryRepository:
        """取得既有記憶庫 Repository（相容既有的 CLI 與整合測試）。"""
        if self._repository is None:
            raise RuntimeError("此 ChatService 實例僅啟用純短期 SessionStore，未掛載 MemoryRepository")
        return self._repository

    @property
    def session_store(self) -> SessionStore:
        """取得單一視窗短期記憶存取層（chat_sessions / chat_messages）。"""
        return self._session_store

    @property
    def incognito_store(self) -> IncognitoSessionStore:
        """取得純記憶體無痕工具視窗管理器（30 分鐘閒置自動清除，絕不寫入資料庫）。"""
        return self._incognito_store

    @property
    def summary_manager(self) -> RollingSummaryManager:
        """取得背景滾動摘要管理器。"""
        return self._summary_manager

    @property
    def registry(self) -> CharacterRegistry:
        """取得角色卡登錄表。"""
        return self._registry

    def list_characters(self) -> list[CharacterCard]:
        """列出所有可用的角色卡。"""
        return self._registry.list_all()

    def get_character(self, character_id: str) -> CharacterCard:
        """依 ID 取得指定角色卡。"""
        return self._registry.get(character_id)

    @property
    def post_turn_extractor(self) -> PostTurnExtractor | None:
        """取得掛載的 Post-Turn 核心記憶背景萃取器（未啟用時為 None）。"""
        return self._post_turn_extractor

    @property
    def retrieval_gate(self) -> MemoryRetrievalGate | None:
        """取得掛載的零延遲 FTS5 按需召回門控器（未啟用時為 None）。"""
        return self._retrieval_gate

    async def wait_background_tasks(self) -> None:
        """等待所有背景滾動摘要與執行中的核心記憶萃取任務結束（供測試同步使用）。"""
        await self._summary_manager.wait_all()
        if self._post_turn_extractor is not None:
            await self._post_turn_extractor.wait_all(include_timers=False)

    async def shutdown_background_tasks(self) -> None:
        """優雅關閉所有背景任務（取消未到期的防抖動計時器並等待執行中的任務安全寫回）。"""
        await self._summary_manager.wait_all()
        if self._post_turn_extractor is not None:
            await self._post_turn_extractor.shutdown()

    @staticmethod
    async def _emit_tool_status(
        callback: Callable[[ToolStatusEvent], Awaitable[None] | None] | None,
        event: ToolStatusEvent,
    ) -> None:
        """安全觸發同步或非同步的 `on_tool_status` 狀態通知回呼。"""
        if callback is None:
            return
        maybe_awaitable = callback(event)
        if inspect.isawaitable(maybe_awaitable):
            await maybe_awaitable

    @staticmethod
    async def _emit_agent_handoff(
        callback: Callable[[dict[str, Any]], Awaitable[None] | None] | None,
        payload: dict[str, Any],
    ) -> None:
        """安全觸發同步或非同步的 `on_agent_handoff` 項目轉交事件回呼。"""
        if callback is None:
            return
        maybe_awaitable = callback(payload)
        if inspect.isawaitable(maybe_awaitable):
            await maybe_awaitable

    def _resolve_round_options(
        self,
        base_options: LLMGenerateOptions | None,
        tool_specs: tuple[ToolSpec, ...] | None,
    ) -> LLMGenerateOptions | None:
        """組裝單輪 LLM 呼叫選項（維持靜態工具宣告，最後強制回覆輪次則移除 tools）。"""
        if tool_specs:
            if base_options is None:
                return LLMGenerateOptions(tools=tool_specs)
            return replace(base_options, tools=tool_specs)
        if base_options is None:
            return None
        if base_options.tools is None:
            return base_options
        return replace(base_options, tools=None)

    async def stream_turn(
        self,
        character_id: str,
        user_text: str,
        *,
        incognito: bool = False,
        force_new_session: bool = False,
        attachment_paths: Sequence[Path] | None = None,
        extra_memory_block: str = "",
        options: LLMGenerateOptions | None = None,
        now: datetime | None = None,
        on_first_token: Callable[[float], None] | None = None,
        on_metrics: Callable[[float | None, float | None], None] | None = None,
        on_tool_status: Callable[[ToolStatusEvent], Awaitable[None] | None] | None = None,
        on_agent_handoff: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        _result_holder: dict[str, ChatTurnResult] | None = None,
    ) -> AsyncIterator[SpeechChunk]:
        """執行一輪多模態串流對話，支援有上限白名單工具迴圈、無痕工具視窗、延遲建新視窗與記憶隔離。

        記憶零污染保證：
        - 中間的 `tool_call` 與原始工具回傳 JSON 僅存活於單輪記憶體的 `working_messages`，
          絕不寫入 `chat_messages`，避免污染短期滾動摘要、Post-Turn 萃取與 FTS5 檢索。
        - **`incognito=True`（主動無痕模式）**：僅讀寫純記憶體 `IncognitoSessionStore`
          （30 分鐘閒置自動刪除），不讀寫 `nyx.db`、不載入 `session.summary`，亦不觸發任何背景記憶管線。
        - **`force_new_session=True`（延遲建庫開新話題）**：切斷舊短期上下文，但**延遲至確認非無痕兜底且寫回正式訊息時才建立新 `chat_sessions`**，徹底杜絕殘留空白 Session。
        - **`incognito=False`（正常聊天室誤問兜底）**：若本輪呼叫了任一 `ephemeral=True` 工具
          （例如 NAS 系統監控工具），該輪不寫入正式 `chat_messages`，亦不觸發 `RollingSummary` /
          `PostTurnExtractor`，自動轉存至該角色的 `IncognitoSessionStore` 並回傳 `incognito_routed=True`。
        - 頂部 `built.system_instruction` 在多輪工具迴圈中保持完全一致，保護 Prompt Caching。
        """
        card = self._registry.get(character_id)
        cleaned_text = user_text.strip()
        paths = list(attachment_paths) if attachment_paths else []

        if not cleaned_text and not paths:
            raise ValueError("請輸入對話文字，或至少附帶一個圖片／音訊檔案")

        current_time = now if now is not None else self._clock()

        saved_refs: list[AttachmentRef] = []
        media_parts: list[ContentPart] = []
        recent_session_messages: list[ChatSessionMessage] = []
        effective_extra_memory = extra_memory_block
        opening_self_notes_block = ""
        recalled_memory_block = ""
        recalled_fts_count = 0
        retrieval_latency_ms = 0.0
        external_reference_block = ""
        core_memories = []
        diaries = []
        matched_lorebook = []
        session_id: int | None = None
        session_summary = ""

        if incognito:
            # 主動無痕模式：完全不碰資料庫、不歸檔媒體、不載入短期摘要與個人長期記憶，僅保留角色人設＋無痕上下文＋工具
            for path in paths:
                media_parts.append(ContentPart.from_file(path))
            recent_session_messages = self._incognito_store.get_messages(
                card.character_id,
                now=current_time,
            )
        else:
            # 收到使用者新訊息當下立刻取消舊防抖動計時器，避免連續對話途中誤觸發背景萃取
            if self._post_turn_extractor is not None:
                self._post_turn_extractor.cancel_pending_timer(card.character_id)

            # 1. 檢查尚未逾時的活躍 Session（force_new_session=True 或已逾時／不存在時採延遲建庫，先不寫入空 Session）
            active_session = (
                None
                if force_new_session
                else await self._session_store.get_active_session_if_valid(
                    card.character_id,
                    now=current_time,
                    timeout_minutes=self._session_timeout_minutes,
                )
            )
            session_id = active_session.id if active_session is not None else None
            session_summary = active_session.summary if active_session is not None else ""

            # 2. 將本機媒體歸檔至 data/media/<character_id>/ 並轉成當輪多模態 ContentPart
            for path in paths:
                ref = self._media_store.save_file(card.character_id, path)
                saved_refs.append(ref)
                archived_path = self._media_store.resolve_path(ref)
                media_parts.append(ContentPart.from_file(archived_path, mime_type=ref.mime_type))

            # 3. 讀取當前 Session 尚未被摘要的最近 8 輪（16 則）原始訊息（嚴格依 character_id 隔離）
            if active_session is not None:
                recent_session_messages = await self._session_store.get_recent_unsummarized_messages(
                    card.character_id,
                    active_session.id,
                    summarized_up_to_id=active_session.summarized_up_to_id,
                    max_messages=self._context_window_messages,
                )
            else:
                recent_session_messages = []

            # 3.5 組裝長期記憶掛載區塊（若啟用雙層長期記憶且未由外部覆寫 extra_memory_block）
            exclude_diary_dates: list[str] = []
            if self._enable_long_term_memory:
                ltm_store = LongTermMemoryStore(self._session_store.database)
                recent_diaries = await ltm_store.get_recent_diaries_chronological(
                    card.character_id,
                    days=DEFAULT_RECENT_DIARY_DAYS,
                )
                exclude_diary_dates = [entry.diary_date for entry in recent_diaries]
                if not effective_extra_memory:
                    effective_extra_memory = await build_long_term_memory_block(
                        ltm_store,
                        card.character_id,
                    )
                # L4 自我認知層：嚴格僅在「新 Session 的第 1 輪」放進尾段動態 reminder，第 2 輪起不重複注入
                is_new_session_first_turn = (
                    active_session is None
                    or (active_session.summarized_up_to_id == 0 and len(recent_session_messages) == 0)
                )
                if is_new_session_first_turn:
                    recent_notes = await ltm_store.list_self_notes(
                        card.character_id,
                        limit=DEFAULT_SELF_NOTES_OPENING_LIMIT,
                    )
                    opening_self_notes_block = format_self_notes_opening_block(recent_notes)

            # 3.6 零延遲規則式 Retrieval Gate：按需從 FTS5 (trigram) + 2 字中文混合檢索跨歷史日記、舊對話與歸檔核心記憶
            if self._retrieval_gate is not None and cleaned_text:
                exclude_message_ids = [msg.id for msg in recent_session_messages]
                retrieval_res = await self._retrieval_gate.retrieve(
                    card.character_id,
                    cleaned_text,
                    exclude_diary_dates=exclude_diary_dates,
                    exclude_message_ids=exclude_message_ids,
                    exclude_session_id=session_id,
                    reinforce_recalled=True,
                    now=current_time,
                )
                recalled_memory_block = retrieval_res.formatted_block
                recalled_fts_count = len(retrieval_res.snippets)
                retrieval_latency_ms = retrieval_res.latency_ms

            # 3.7 「只記不入腦」外部迷因／新知隔離詞典：僅於使用者主動提及高相關詞彙時補在尾段（純寒暄 0 查詢、0 Token）
            # 若手動關閉外部迷因熱度榜，則跳過外部迷因詞典（trend_topics）查詢，仍保留 knowledge_notes（如 YouTube 筆記）
            trend_enabled = (
                self._is_trend_radar_enabled()
                if self._is_trend_radar_enabled is not None
                else True
            )
            if (
                self._external_store is not None
                and cleaned_text
                and not MemoryRetrievalGate._is_pure_smalltalk(cleaned_text)
            ):
                ext_hits = await self._external_store.search_external(
                    cleaned_text,
                    include_trends=trend_enabled,
                    include_knowledge=True,
                    limit=2,
                    min_score=2.5,
                )
                if ext_hits:
                    external_reference_block = format_external_reference_block(ext_hits)

            # 既有相容：若掛載了舊 MemoryRepository 且未改走雙層長期記憶，則保留其讀取行為（避免重複注入）
            use_legacy_repo_memories = (
                self._repository is not None and not self._enable_long_term_memory
            )
            core_memories = (
                await self._repository.list_core_memories(card.character_id)
                if use_legacy_repo_memories and self._repository is not None
                else []
            )
            diaries = (
                await self._repository.list_diaries(card.character_id, limit=5)
                if use_legacy_repo_memories and self._repository is not None
                else []
            )
            matched_lorebook = (
                await self._repository.find_matching_lorebook(card.character_id, cleaned_text)
                if (self._repository is not None and cleaned_text)
                else []
            )

        # 4. 組裝 Prompt：角色 System Prompt -> extra_memory_block -> session.summary -> 最近 8 輪 -> 動態首輪體悟/FTS5 回憶 + 最新輸入
        built = self._prompt_builder.build(
            card,
            user_text=cleaned_text,
            user_media_parts=media_parts,
            history=recent_session_messages,
            core_memories=core_memories,
            diaries=diaries,
            matched_lorebook=matched_lorebook,
            extra_memory_block=effective_extra_memory,
            session_summary=session_summary,
            recalled_memory_block=recalled_memory_block,
            opening_self_notes_block=opening_self_notes_block,
            external_reference_block=external_reference_block,
        )

        # 5. 呼叫 LLM 串流（含可選的受限 Tool Loop），記錄 TTFT 與首句耗時並即時產出 SpeechChunk
        collected_chunks: list[SpeechChunk] = []
        raw_reply_parts: list[str] = []
        stream_started_at = time.perf_counter()
        ttft_ms: float | None = None
        first_chunk_ms: float | None = None
        total_tool_calls = 0
        turn_hit_ephemeral_tool = False

        # 解析固定工具清單（未掛載任何工具時為 None，走原版零負擔純對話管線）
        registered_specs: tuple[ToolSpec, ...] | None = None
        if options is not None and options.tools:
            registered_specs = options.tools
        elif self._tool_registry is not None and len(self._tool_registry) > 0:
            registered_specs = self._tool_registry.list_specs()

        can_execute_tools = (
            registered_specs is not None
            and self._tool_registry is not None
            and self._max_tool_rounds > 0
        )
        max_rounds = self._max_tool_rounds if can_execute_tools else 0
        working_messages: list[ChatMessage] = list(built.messages)
        collected_handoffs: list[dict[str, Any]] = []
        tool_ctx = ToolContext(
            character_id=card.character_id,
            session_id=session_id,
            extra={
                "raw_user_message": cleaned_text,
                "agent_handoffs": collected_handoffs,
            },
        )

        for round_idx in range(max_rounds + 1):
            # 最後一輪強制關閉 tools，保證模型必能產出角色口語回覆而不陷入無窮工具呼叫
            round_specs = registered_specs if (can_execute_tools and round_idx < max_rounds) else None
            round_options = self._resolve_round_options(options, round_specs)

            round_tool_calls: list[ToolCall] = []
            round_text_parts: list[str] = []

            event_stream = self._provider.stream_events(
                working_messages,
                system_instruction=built.system_instruction,
                options=round_options,
            )

            async def _round_text_stream() -> AsyncIterator[str]:
                nonlocal ttft_ms
                with use_usage_context(
                    slot="main_chat",
                    feature="chat",
                    character_id=card.character_id,
                ):
                    async for event in event_stream:
                        if event.kind == "tool_call" and event.tool_call is not None:
                            round_tool_calls.append(event.tool_call)
                            continue
                        if event.kind == "text_delta" and event.text:
                            if ttft_ms is None:
                                ttft_ms = (time.perf_counter() - stream_started_at) * 1000.0
                                if on_first_token is not None:
                                    on_first_token(ttft_ms)
                            round_text_parts.append(event.text)
                            yield event.text

            async for speech_chunk in iter_speech_chunks(
                _round_text_stream(),
                min_chars=self._min_speech_chars,
                soft_max_chars=self._soft_max_speech_chars,
                first_chunk_soft_max=self._first_chunk_soft_max_chars,
            ):
                if first_chunk_ms is None:
                    first_chunk_ms = (time.perf_counter() - stream_started_at) * 1000.0
                collected_chunks.append(speech_chunk)
                raw_reply_parts.append(speech_chunk.raw_text)
                yield speech_chunk

            # 本輪無工具呼叫，或已達最大工具輪次 -> 結束迴圈
            if not round_tool_calls or not can_execute_tools or self._tool_registry is None:
                break

            # 將本輪 assistant 的工具請求（含 raw_metadata / thought_signature）寫入當輪記憶體上下文
            round_preamble = "".join(round_text_parts)
            working_messages.append(
                ChatMessage.assistant_tool_calls(
                    round_tool_calls,
                    text=round_preamble,
                )
            )

            # 依序執行本輪要求的所有工具，即時回報 tool_status 並將結果寫回當輪記憶體上下文
            for call in round_tool_calls:
                total_tool_calls += 1
                tool_def = self._tool_registry.get(call.name)
                if tool_def is not None and tool_def.ephemeral:
                    turn_hit_ephemeral_tool = True
                risk_level = tool_def.risk_level if tool_def is not None else None
                await self._emit_tool_status(
                    on_tool_status,
                    ToolStatusEvent(
                        status="start",
                        tool_name=call.name,
                        call_id=call.id,
                        risk_level=risk_level,
                        summary=f"正在執行工具：{call.name}",
                    ),
                )

                handoff_count_before = len(collected_handoffs)
                result = await self._tool_registry.execute(call, tool_ctx)
                if result.raw_metadata.get("ephemeral"):
                    turn_hit_ephemeral_tool = True
                for handoff_event in collected_handoffs[handoff_count_before:]:
                    await self._emit_agent_handoff(on_agent_handoff, handoff_event)

                if result.raw_metadata.get("blocked"):
                    end_status = "blocked"
                    end_summary = f"工具 {call.name} 需要人工確認"
                elif result.is_error:
                    end_status = "error"
                    end_summary = f"工具 {call.name} 執行異常"
                else:
                    end_status = "end"
                    end_summary = f"工具 {call.name} 執行完成"

                await self._emit_tool_status(
                    on_tool_status,
                    ToolStatusEvent(
                        status=end_status,
                        tool_name=call.name,
                        call_id=call.id,
                        risk_level=risk_level,
                        duration_ms=result.duration_ms,
                        summary=end_summary,
                    ),
                )
                prompt_hint = str(result.raw_metadata.get("prompt_hint") or "").strip()
                if prompt_hint:
                    # 僅供當輪防 OOC 短提示使用，絕不寫入 chat_messages
                    ephemeral_result = replace(
                        result,
                        output=f"{result.output}\n\n[防 OOC 轉述提示（僅本輪有效）] {prompt_hint}",
                    )
                    working_messages.append(ChatMessage.from_tool_result(ephemeral_result))
                else:
                    working_messages.append(ChatMessage.from_tool_result(result))

        if on_metrics is not None:
            on_metrics(ttft_ms, first_chunk_ms)

        full_raw_reply = "".join(raw_reply_parts).strip()
        recalled_core_ids = [item.id for item in core_memories]
        incognito_routed = (not incognito) and turn_hit_ephemeral_tool

        # 6. 寫入策略：主動無痕模式或主對話誤問 NAS 兜底皆僅寫入純記憶體 IncognitoSessionStore（絕不污染 nyx.db）
        if incognito or incognito_routed:
            saved_user_msg = self._incognito_store.append_message(
                card.character_id,
                "user",
                cleaned_text,
                attachments=saved_refs,
                now=current_time,
            )
            saved_assistant_msg = self._incognito_store.append_message(
                card.character_id,
                "assistant",
                full_raw_reply,
                now=current_time,
            )
        else:
            # 延遲建庫（Lazy Creation）：真正確認為正式對話且需寫回時，若尚無活躍 Session 才建立新 chat_sessions
            if session_id is None:
                created_session = await self._session_store.create_session(
                    card.character_id,
                    now=current_time,
                )
                session_id = created_session.id
                session_summary = created_session.summary
            # 正常對話：將純淨逐字對話寫入正式 chat_messages 並更新 last_active_at
            saved_user_msg = await self._session_store.append_message(
                card.character_id,
                session_id,
                "user",
                cleaned_text,
                attachments=saved_refs,
                is_ephemeral=False,
                now=current_time,
            )
            saved_assistant_msg = await self._session_store.append_message(
                card.character_id,
                session_id,
                "assistant",
                full_raw_reply,
                is_ephemeral=False,
                now=current_time,
            )

            # 既有相容：對話已統一單寫於 chat_messages，僅於使用舊 Repository 記憶時補更新召回計數
            if self._repository is not None:
                if recalled_core_ids:
                    await self._repository.record_core_memory_recall(
                        card.character_id, recalled_core_ids
                    )
                if diaries:
                    await self._repository.record_diary_recall(
                        card.character_id, [entry.id for entry in diaries]
                    )

            # 7. 背景非同步排程滾動摘要與 Post-Turn 核心記憶萃取（絕不阻塞前台返回）
            await self._summary_manager.maybe_schedule(card.character_id, session_id)
            if self._post_turn_extractor is not None:
                await self._post_turn_extractor.notify_turn_saved(card.character_id)

        if _result_holder is not None:
            _result_holder["result"] = ChatTurnResult(
                character_id=card.character_id,
                session_id=session_id,
                user_message=saved_user_msg,
                assistant_message=saved_assistant_msg,
                raw_reply=full_raw_reply,
                speech_chunks=collected_chunks,
                recalled_core_memory_ids=recalled_core_ids,
                session_summary=session_summary,
                ttft_ms=ttft_ms,
                first_chunk_ms=first_chunk_ms,
                recalled_fts_count=recalled_fts_count,
                retrieval_latency_ms=retrieval_latency_ms,
                tool_calls_count=total_tool_calls,
                incognito=incognito,
                incognito_routed=incognito_routed,
                agent_handoffs=tuple(collected_handoffs),
            )

    async def chat(
        self,
        character_id: str,
        user_text: str,
        *,
        incognito: bool = False,
        force_new_session: bool = False,
        attachment_paths: Sequence[Path] | None = None,
        extra_memory_block: str = "",
        options: LLMGenerateOptions | None = None,
        now: datetime | None = None,
        on_tool_status: Callable[[ToolStatusEvent], Awaitable[None] | None] | None = None,
        on_agent_handoff: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    ) -> ChatTurnResult:
        """執行單輪完整對話並回傳彙總結果（內部同樣走串流與切句管線）。"""
        holder: dict[str, ChatTurnResult] = {}
        async for _ in self.stream_turn(
            character_id,
            user_text,
            incognito=incognito,
            force_new_session=force_new_session,
            attachment_paths=attachment_paths,
            extra_memory_block=extra_memory_block,
            options=options,
            now=now,
            on_tool_status=on_tool_status,
            on_agent_handoff=on_agent_handoff,
            _result_holder=holder,
        ):
            pass
        return holder["result"]
