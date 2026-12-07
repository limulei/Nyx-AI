"""Prompt 組裝器（單一視窗短期上下文 + 預留長期記憶掛載點 + 防 OOC）。

組裝順序（省 Token 且利於 Prompt Caching）：
1. **System Prompt（`system_instruction`）**：
   - 固定角色卡（人設、說話規則、`[EMO]` 規則、Few-Shot）
   - `extra_memory_block`（預留長期記憶掛載點，非空時注入）
   - 當前 `session.summary`（非空時注入短期滾動摘要）
2. **動態對話序列（`messages`）**：
   - 該 Session 中尚未被摘要的最近 8 輪（16 則）原始訊息（歷史附件一律退場為極簡文字佔位符）
   - 簡短防 OOC 系統提醒（若有命中 Lorebook 亦置於此處，不更動頂部靜態前綴）
   - 使用者最新輸入（唯一攜帶當下多模態圖片／音訊／文件實際內容的輪次）
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from nyx.characters.models import CharacterCard
from nyx.llm.types import ChatMessage, ContentPart
from nyx.memory.models import (
    AttachmentRef,
    ChatSessionMessage,
    CoreMemoryItem,
    DiaryItem,
    LorebookItem,
    MessageRecord,
)


@dataclass(frozen=True, slots=True)
class BuiltPrompt:
    """組裝完成、可直接送往 BaseLLMProvider 的標準請求內容。"""

    system_instruction: str
    messages: list[ChatMessage]


def format_history_attachments_note(attachments: Sequence[AttachmentRef]) -> str:
    """將進入歷史視窗（超過 1 輪）的附件退場為極簡文字佔位符，避免重複消耗多模態 Token。"""
    if not attachments:
        return ""
    labels: list[str] = []
    for item in attachments:
        if item.kind == "image":
            if item.original_filename:
                labels.append(f"[附圖：{item.original_filename}]")
            else:
                labels.append("[附圖]")
        else:
            name = item.original_filename or item.relative_path
            labels.append(f"[附件：{name}]")
    return " ".join(labels)


class PromptBuilder:
    """負責將角色卡、預留長期記憶區塊、單一視窗短期上下文與最新多模態輸入編排為 LLM Prompt。"""

    def build_system_instruction(
        self,
        card: CharacterCard,
        core_memories: Sequence[CoreMemoryItem] = (),
        diaries: Sequence[DiaryItem] = (),
        *,
        extra_memory_block: str = "",
        session_summary: str = "",
    ) -> str:
        """組裝置頂 System Prompt。

        順序：角色 System Prompt -> `extra_memory_block`（若有）-> 既有記憶相容區塊（若有）
        -> 當前 `session.summary`（若有）。
        """
        sections: list[str] = []

        # 1. 固定角色基本資料與底層人設（最穩定，永遠在最頂端以利 Prompt Caching）
        header_lines = [f"# 角色身分：{card.name}（ID: {card.character_id}）"]
        if card.tagline:
            header_lines.append(f"定位簡介：{card.tagline}")
        header_lines.append("")
        header_lines.append("## 底層人設")
        header_lines.append(card.persona.strip())
        sections.append("\n".join(header_lines))

        # 2. 說話規則
        rules_lines = ["## 說話與互動規則"]
        for idx, rule in enumerate(card.speaking_rules, start=1):
            rules_lines.append(f"{idx}. {rule}")
        sections.append("\n".join(rules_lines))

        # 3. [EMO] 表情標籤規則
        if card.emotion.enabled:
            tags_text = "、".join(card.emotion.allowed_tags)
            emo_lines = [
                "## 表情標籤規則（供系統解析使用）",
                f"- 允許的標籤：{tags_text}",
                f"- 格式要求：{card.emotion.rule}",
            ]
            sections.append("\n".join(emo_lines))

        # 4. Few-Shot 對話範例
        if card.few_shot_examples:
            example_lines = ["## 對話風格範例（Few-Shot）"]
            for idx, ex in enumerate(card.few_shot_examples, start=1):
                example_lines.append(f"範例 {idx}：")
                example_lines.append(f"使用者：{ex.user}")
                example_lines.append(f"{card.name}：{ex.assistant}")
            sections.append("\n".join(example_lines))

        # 5. 預留給未來多層長期記憶的掛載區塊（非空時注入）
        cleaned_extra_memory = extra_memory_block.strip()
        if cleaned_extra_memory:
            sections.append(f"## 長期記憶補充\n{cleaned_extra_memory}")

        # 6. 相容既有核心記憶與日記參數（未傳入時不佔任何內容）
        if core_memories:
            mem_lines = [f"## 你對使用者的核心記憶（僅屬於 {card.name}）"]
            for item in core_memories:
                mem_lines.append(f"- [{item.category}] {item.content}")
            sections.append("\n".join(mem_lines))

        if diaries:
            diary_lines = [f"## 你的近期互動日記（僅屬於 {card.name}）"]
            for entry in diaries:
                mood_prefix = f"（心情：{entry.mood}）" if entry.mood else ""
                diary_lines.append(f"- [{entry.diary_date}]{mood_prefix} {entry.summary}")
            sections.append("\n".join(diary_lines))

        # 7. 當前單一聊天視窗（Session）的短期滾動摘要（非空時注入）
        cleaned_summary = session_summary.strip()
        if cleaned_summary:
            sections.append(f"## 當前對話短期摘要\n{cleaned_summary}")

        return "\n\n".join(sections)

    def build_ooc_reminder(
        self,
        card: CharacterCard,
        matched_lorebook: Sequence[LorebookItem] = (),
        recalled_memory_block: str = "",
        opening_self_notes_block: str = "",
        external_reference_block: str = "",
    ) -> str:
        """組裝放置於最新使用者訊息正前方的簡短防 OOC 提醒（與動態喚醒之 Lorebook／歷史回憶／開場體悟／隔離外部詞典）。"""
        lines = [
            f"【系統提醒／防 OOC】請始終維持「{card.name}」的性格、第一人稱視角與台灣繁體中文口吻回覆，"
            "不要自稱 AI 或跳脫角色設定。"
        ]
        if card.emotion.enabled:
            allowed = ", ".join(card.emotion.allowed_tags)
            lines.append(
                f"回覆開頭請務必附上合法表情標籤（可用：{allowed}），並直接自然回應使用者。"
            )

        if matched_lorebook:
            lines.append("【本輪觸發的專屬背景設定】")
            for item in matched_lorebook:
                lines.append(f"- {item.title}：{item.content}")

        cleaned_opening_notes = opening_self_notes_block.strip()
        if cleaned_opening_notes:
            lines.append(cleaned_opening_notes)

        cleaned_recalled = recalled_memory_block.strip()
        if cleaned_recalled:
            lines.append(cleaned_recalled)

        cleaned_external = external_reference_block.strip()
        if cleaned_external:
            lines.append(cleaned_external)

        return "\n".join(lines)

    def build(
        self,
        card: CharacterCard,
        *,
        user_text: str,
        user_media_parts: Sequence[ContentPart] = (),
        history: Sequence[MessageRecord | ChatSessionMessage] = (),
        core_memories: Sequence[CoreMemoryItem] = (),
        diaries: Sequence[DiaryItem] = (),
        matched_lorebook: Sequence[LorebookItem] = (),
        extra_memory_block: str = "",
        session_summary: str = "",
        recalled_memory_block: str = "",
        opening_self_notes_block: str = "",
        external_reference_block: str = "",
    ) -> BuiltPrompt:
        """組裝完整的 `BuiltPrompt`。

        - 只有最新這 1 輪會攜帶實際多模態 `user_media_parts`；
        - 凡是 `history` 中的舊訊息附件一律只以極簡文字佔位符呈現；
        - 按需喚醒的 `recalled_memory_block` 與新 Session 首輪的 `opening_self_notes_block`
          皆置於最新訊息前動態區段，完全不破壞頂部靜態前綴快取。
        """
        system_instruction = self.build_system_instruction(
            card,
            core_memories=core_memories,
            diaries=diaries,
            extra_memory_block=extra_memory_block,
            session_summary=session_summary,
        )

        messages: list[ChatMessage] = []

        # 1. 轉譯當前 Session 未摘要的近期原始訊息（歷史附件退場為純文字佔位符）
        for record in history:
            note = format_history_attachments_note(record.attachments)
            if record.content and note:
                merged_text = f"{record.content}\n{note}"
            else:
                merged_text = record.content or note
            messages.append(ChatMessage.text(record.role, merged_text))

        # 2. 在最新使用者訊息前插入簡短防 OOC 系統提醒、首輪開場體悟、按需喚醒歷史回憶與隔離外部詞典（不污染頂部靜態前綴）
        ooc_reminder = self.build_ooc_reminder(
            card,
            matched_lorebook=matched_lorebook,
            recalled_memory_block=recalled_memory_block,
            opening_self_notes_block=opening_self_notes_block,
            external_reference_block=external_reference_block,
        )
        messages.append(ChatMessage.text("system", ooc_reminder))

        # 3. 組裝最新使用者訊息（僅當下這 1 輪攜帶實際多模態 ContentPart）
        latest_parts: list[ContentPart] = []
        cleaned_user_text = user_text.strip()
        if cleaned_user_text:
            latest_parts.append(ContentPart.from_text(cleaned_user_text))
        elif user_media_parts:
            latest_parts.append(ContentPart.from_text("（使用者傳送了附件，請依內容自然回應。）"))

        latest_parts.extend(user_media_parts)
        if not latest_parts:
            raise ValueError("使用者輸入文字與多模態附件不可同時為空")

        messages.append(ChatMessage(role="user", parts=latest_parts))

        return BuiltPrompt(system_instruction=system_instruction, messages=messages)
