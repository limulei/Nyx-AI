"""內建官方 LLM API 定價對照表（每百萬 Token 美金單價）。

資料整理自 Google AI Studio (`https://aistudio.google.com/docs/pricing`) 與
OpenAI API (`https://developers.openai.com/zh-Hant/api/docs/pricing`) 官方定價。
思考 Token 預設與 Output 同價（避免費用監控漏算思考成本），並支援精準比對、
前綴／版本號模糊匹配以及 Flex 層級 5 折自動換算。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_TRAILING_SUFFIX_RE = re.compile(
    r"(?:-(?:preview|latest|exp|experimental|chat-latest)|\-\d{4}-\d{2}-\d{2}|\-\d{8}|\-\d{3,4})+$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ModelPricingEntry:
    """單一模型的標準官方定價（USD / 1M tokens）。"""

    model_key: str
    provider: str  # "gemini" | "openai"
    input_price_per_1m: float
    cached_price_per_1m: float
    output_price_per_1m: float
    thinking_price_per_1m: float
    supports_flex: bool = True

    def for_tier(self, service_tier: str = "standard") -> dict[str, Any]:
        """依處理層級（standard / flex）回傳對應單價（支援 Flex 時自動 5 折）。"""
        tier = (service_tier or "standard").strip().lower()
        multiplier = 0.5 if (tier == "flex" and self.supports_flex) else 1.0
        return {
            "model_key": self.model_key,
            "provider": self.provider,
            "service_tier": "flex" if (tier == "flex" and self.supports_flex) else "standard",
            "supports_flex": self.supports_flex,
            "input_price_per_1m": round(self.input_price_per_1m * multiplier, 6),
            "cached_price_per_1m": round(self.cached_price_per_1m * multiplier, 6),
            "output_price_per_1m": round(self.output_price_per_1m * multiplier, 6),
            "thinking_price_per_1m": round(self.thinking_price_per_1m * multiplier, 6),
        }

    def to_catalog_dict(self) -> dict[str, Any]:
        """序列化為前端可用的標準定價字典。"""
        return {
            "model_key": self.model_key,
            "provider": self.provider,
            "supports_flex": self.supports_flex,
            "input_price_per_1m": self.input_price_per_1m,
            "cached_price_per_1m": self.cached_price_per_1m,
            "output_price_per_1m": self.output_price_per_1m,
            "thinking_price_per_1m": self.thinking_price_per_1m,
        }


# 內建主流模型官方標準定價表（USD per 1M tokens；Thinking 預設與 Output 同價）
PRICING_CATALOG: tuple[ModelPricingEntry, ...] = (
    # --- Google Gemini 4 系列 ---
    ModelPricingEntry("gemini-4-carbon", "gemini", 4.0, 0.20, 20.0, 20.0, True),
    ModelPricingEntry("gemini-4-argon", "gemini", 4.0, 0.20, 20.0, 20.0, True),
    ModelPricingEntry("gemini-4-neon", "gemini", 3.0, 0.15, 15.0, 15.0, True),
    ModelPricingEntry("gemini-4-hydrogen", "gemini", 1.50, 0.075, 7.50, 7.50, True),
    # --- Google Gemini 3 系列 ---
    ModelPricingEntry("gemini-3.8-flash", "gemini", 0.75, 0.075, 3.75, 3.75, True),
    ModelPricingEntry("gemini-3.5-flash-lite", "gemini", 0.30, 0.03, 2.50, 2.50, True),
    ModelPricingEntry("gemini-3.1-pro", "gemini", 2.00, 0.20, 12.00, 12.00, True),
    ModelPricingEntry("gemini-3.1-flash-lite", "gemini", 0.25, 0.025, 1.50, 1.50, True),
    # --- Google Gemini 2.5 系列 ---
    ModelPricingEntry("gemini-2.5-pro", "gemini", 1.25, 0.125, 10.00, 10.00, True),
    ModelPricingEntry("gemini-2.5-flash-lite", "gemini", 0.10, 0.01, 0.40, 0.40, True),
    ModelPricingEntry("gemini-2.5-flash", "gemini", 0.30, 0.03, 2.50, 2.50, True),
    # --- OpenAI GPT-6 系列 ---
    ModelPricingEntry("gpt-6-luna", "openai", 0.10, 0.01, 0.50, 0.50, True),
    ModelPricingEntry("gpt-6.2-sol", "openai", 2.00, 0.10, 10.00, 10.00, True),
    ModelPricingEntry("gpt-6.1-sol", "openai", 2.00, 0.10, 10.00, 10.00, True),
    ModelPricingEntry("gpt-6-sol", "openai", 2.00, 0.10, 10.00, 10.00, True),
    ModelPricingEntry("gpt-6.2-astra", "openai", 8.00, 0.40, 40.00, 40.00, True),
    ModelPricingEntry("gpt-6-astra", "openai", 8.00, 0.40, 40.00, 40.00, True),
    # --- OpenAI GPT-5 系列 ---
    ModelPricingEntry("gpt-5.4", "openai", 2.50, 0.25, 15.00, 15.00, True),
    ModelPricingEntry("gpt-5-mini", "openai", 0.25, 0.025, 1.00, 1.00, True),
    ModelPricingEntry("gpt-5", "openai", 1.25, 0.125, 10.00, 10.00, True),
    # --- OpenAI GPT-4.1 / GPT-4o / o 系列 ---
    ModelPricingEntry("gpt-4.1-mini", "openai", 0.40, 0.10, 1.60, 1.60, False),
    ModelPricingEntry("gpt-4.1-nano", "openai", 0.10, 0.025, 0.40, 0.40, False),
    ModelPricingEntry("gpt-4.1", "openai", 2.00, 0.50, 8.00, 8.00, False),
    ModelPricingEntry("gpt-4o-mini", "openai", 0.15, 0.075, 0.60, 0.60, False),
    ModelPricingEntry("gpt-4o", "openai", 2.50, 1.25, 10.00, 10.00, False),
    ModelPricingEntry("o4-mini", "openai", 1.10, 0.275, 4.40, 4.40, True),
    ModelPricingEntry("o3", "openai", 2.00, 0.50, 8.00, 8.00, True),
)

_EXACT_MAP: dict[str, ModelPricingEntry] = {entry.model_key: entry for entry in PRICING_CATALOG}
# 依 key 長度由長到短排序，確保前綴匹配時 `gemini-2.5-flash-lite` 優先於 `gemini-2.5-flash`
_PREFIX_ORDER: tuple[ModelPricingEntry, ...] = tuple(
    sorted(PRICING_CATALOG, key=lambda item: len(item.model_key), reverse=True)
)


def _normalize_model_id_for_pricing(model_id: str) -> str:
    cleaned = (model_id or "").strip().lower()
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/") :]
    # 兼容 OpenRouter 等帶供應商前綴格式（如 google/gemini-2.5-flash、openai/gpt-4o-mini）
    if "/" in cleaned:
        prefix, rest = cleaned.split("/", 1)
        if prefix in ("google", "openai"):
            cleaned = rest
    return cleaned.strip()


def lookup_model_pricing(
    model_id: str,
    *,
    service_tier: str = "standard",
) -> dict[str, Any] | None:
    """依模型 ID 查詢官方定價（精準比對 → 去後綴比對 → 長前綴模糊匹配），支援 Flex 5 折換算。"""
    normalized = _normalize_model_id_for_pricing(model_id)
    if not normalized:
        return None

    # 1. 精準比對
    exact = _EXACT_MAP.get(normalized)
    if exact is not None:
        return exact.for_tier(service_tier)

    # 2. 去除 -preview / -latest / 日期後綴後再精準比對
    stripped = _TRAILING_SUFFIX_RE.sub("", normalized).strip("-")
    if stripped and stripped in _EXACT_MAP:
        return _EXACT_MAP[stripped].for_tier(service_tier)

    # 3. 前綴模糊匹配（僅於邊界 '-' 或完整匹配，避免誤配）
    for candidate in (normalized, stripped):
        if not candidate:
            continue
        for entry in _PREFIX_ORDER:
            if candidate == entry.model_key or candidate.startswith(f"{entry.model_key}-"):
                return entry.for_tier(service_tier)

    return None


def export_pricing_catalog() -> list[dict[str, Any]]:
    """匯出完整內建官方價格表供前端自動帶價與 Flex 換算使用。"""
    return [entry.to_catalog_dict() for entry in PRICING_CATALOG]
