"""全站 LLM Token 遙測資料模型、費用計算與 ContextVar 上下文追蹤。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

# 支援的 5 個功能路由槽位
VALID_LLM_SLOTS: tuple[str, ...] = (
    "main_chat",
    "background",
    "web_search",
    "agent",
    "translation",
)


@dataclass(slots=True)
class UsageInfo:
    """單次 LLM API 呼叫的 Token 消耗明細。"""

    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    thinking_tokens: int = 0

    def has_any(self) -> bool:
        """是否包含任何非零 Token 統計。"""
        return bool(
            self.prompt_tokens
            or self.cached_tokens
            or self.completion_tokens
            or self.thinking_tokens
        )


@dataclass(slots=True)
class UsageContext:
    """目前非同步執行脈絡所歸屬的槽位、功能標籤與選填角色 ID。"""

    slot: str
    feature: str
    character_id: str | None = None


current_usage_context: ContextVar[UsageContext | None] = ContextVar(
    "current_usage_context",
    default=None,
)


@contextmanager
def use_usage_context(
    *,
    slot: str,
    feature: str,
    character_id: str | None = None,
) -> Iterator[UsageContext]:
    """暫時設定目前 async task 的 LLM 用量歸屬上下文，離開時自動還原。"""
    ctx = UsageContext(slot=slot, feature=feature, character_id=character_id)
    token = current_usage_context.set(ctx)
    try:
        yield ctx
    finally:
        current_usage_context.reset(token)


def calculate_cost_usd(
    usage: UsageInfo,
    input_price_per_1m: float,
    cached_price_per_1m: float,
    output_price_per_1m: float,
    thinking_price_per_1m: float | None = None,
) -> float:
    """依每百萬 Token 單價計算預估美元費用（未指定思考單價或為 0 時沿用輸出單價）。"""
    uncached_prompt = max(0, int(usage.prompt_tokens) - int(usage.cached_tokens))
    cached_prompt = max(0, int(usage.cached_tokens))
    completion_out = max(0, int(usage.completion_tokens))
    thinking_out = max(0, int(usage.thinking_tokens))
    effective_thinking_price = (
        float(thinking_price_per_1m)
        if thinking_price_per_1m is not None and float(thinking_price_per_1m) > 0.0
        else float(output_price_per_1m)
    )
    return (
        (uncached_prompt * float(input_price_per_1m))
        + (cached_prompt * float(cached_price_per_1m))
        + (completion_out * float(output_price_per_1m))
        + (thinking_out * effective_thinking_price)
    ) / 1_000_000.0


def _to_non_negative_int(value: Any) -> int:
    if value is None:
        return 0
    try:
        parsed = int(value)
        return parsed if parsed > 0 else 0
    except (TypeError, ValueError):
        return 0


def extract_gemini_usage(obj: Any) -> UsageInfo | None:
    """從 google-genai 回應或串流 chunk 的 `usage_metadata` 提取 Token 統計。"""
    if obj is None:
        return None
    meta = getattr(obj, "usage_metadata", None)
    if meta is None and isinstance(obj, dict):
        meta = obj.get("usage_metadata")
    if meta is None:
        return None

    if isinstance(meta, dict):
        prompt = _to_non_negative_int(meta.get("prompt_token_count"))
        cached = _to_non_negative_int(meta.get("cached_content_token_count"))
        completion = _to_non_negative_int(meta.get("candidates_token_count"))
        thinking = _to_non_negative_int(meta.get("thoughts_token_count"))
    else:
        prompt = _to_non_negative_int(getattr(meta, "prompt_token_count", None))
        cached = _to_non_negative_int(getattr(meta, "cached_content_token_count", None))
        completion = _to_non_negative_int(getattr(meta, "candidates_token_count", None))
        thinking = _to_non_negative_int(getattr(meta, "thoughts_token_count", None))

    info = UsageInfo(
        prompt_tokens=prompt,
        cached_tokens=cached,
        completion_tokens=completion,
        thinking_tokens=thinking,
    )
    return info if info.has_any() else None


def extract_openai_usage(obj: Any) -> UsageInfo | None:
    """從 OpenAI 相容回應或串流末包的 `usage` 欄位提取 Token 統計。"""
    if obj is None:
        return None
    usage = getattr(obj, "usage", None)
    if usage is None and isinstance(obj, dict):
        usage = obj.get("usage")
    if usage is None:
        return None

    if isinstance(usage, dict):
        prompt = _to_non_negative_int(usage.get("prompt_tokens"))
        completion = _to_non_negative_int(usage.get("completion_tokens"))
        prompt_details = usage.get("prompt_tokens_details") or {}
        completion_details = usage.get("completion_tokens_details") or {}
        cached = (
            _to_non_negative_int(prompt_details.get("cached_tokens"))
            if isinstance(prompt_details, dict)
            else 0
        )
        thinking = (
            _to_non_negative_int(completion_details.get("reasoning_tokens"))
            if isinstance(completion_details, dict)
            else 0
        )
    else:
        prompt = _to_non_negative_int(getattr(usage, "prompt_tokens", None))
        completion = _to_non_negative_int(getattr(usage, "completion_tokens", None))
        prompt_details = getattr(usage, "prompt_tokens_details", None)
        completion_details = getattr(usage, "completion_tokens_details", None)
        cached = (
            _to_non_negative_int(
                prompt_details.get("cached_tokens")
                if isinstance(prompt_details, dict)
                else getattr(prompt_details, "cached_tokens", None)
            )
            if prompt_details is not None
            else 0
        )
        thinking = (
            _to_non_negative_int(
                completion_details.get("reasoning_tokens")
                if isinstance(completion_details, dict)
                else getattr(completion_details, "reasoning_tokens", None)
            )
            if completion_details is not None
            else 0
        )

    info = UsageInfo(
        prompt_tokens=prompt,
        cached_tokens=cached,
        completion_tokens=completion,
        thinking_tokens=thinking,
    )
    return info if info.has_any() else None
