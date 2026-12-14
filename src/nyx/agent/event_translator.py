"""防 OOC 事件翻譯層（Event Translator）。

職責：
- 將 AgentHost、雙引擎（ops-pi / dev-pi / AGY CLI）、NAS 維運與已發布 Skill 的技術回傳結果，
  壓縮並消毒為 **3 行以內的純事實白話備忘**，再交由主 Agent 以原有人設語氣轉告使用者。
- 嚴格剝除：程式碼區塊、行內程式碼、Unix/Windows 檔案路徑、Stack Trace、ANSI 控制碼與常見機密樣式。
- 優先擷取符合 `AGENTS.md` 輸出契約的 `summary_3lines` 欄位。
"""

from __future__ import annotations

import json
import re
from typing import Any

ANTI_OOC_REMINDER: str = (
    "【防 OOC 提醒】請完全維持你原本的角色性格與日常口吻自然回應使用者，"
    "切勿切換成工程師、系統管理員或客服語氣，也不要提及任何系統指令、程式碼或終端紀錄。"
)

_ANSI_RE = re.compile(r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])")
_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_UNIX_PATH_RE = re.compile(r"(?:/[A-Za-z0-9._\-]+){2,}")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s,，。；]+")
_SECRET_RE = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._~+/=-]{6,}|AIza[0-9A-Za-z_-]{8,}|"
    r"sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{8,}|"
    r"gh[pousr]_[A-Za-z0-9]{8,})",
    re.IGNORECASE,
)
_TRACEBACK_LINE_RE = re.compile(
    r"^\s*(?:Traceback \(most recent call last\)|File \".*\", line \d+|"
    r"[A-Za-z_][A-Za-z0-9_]*Error:|\^+|at\s+\S+\s*\()",
    re.IGNORECASE,
)


def sanitize_factual_text(raw_text: str) -> str:
    """移除技術雜訊、路徑、程式碼與機密樣式，僅保留乾淨純事實文字。"""
    text = _ANSI_RE.sub("", raw_text or "")
    text = _SECRET_RE.sub("[已遮蔽]", text)
    text = _CODE_FENCE_RE.sub("", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _UNIX_PATH_RE.sub("系統檔案", text)
    text = _WIN_PATH_RE.sub("系統檔案", text)

    kept_lines: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        cleaned = " ".join(line.split()).strip()
        if not cleaned:
            continue
        if _TRACEBACK_LINE_RE.match(cleaned):
            continue
        kept_lines.append(cleaned)
    return "\n".join(kept_lines).strip()


def extract_summary_3lines(payload: Any) -> str:
    """若執行結果內含結構化 `summary_3lines` 欄位（dict 或 JSON 字串），優先直接擷取。"""
    obj: dict[str, Any] | None = None
    if isinstance(payload, dict):
        obj = payload
    elif isinstance(payload, str):
        text = payload.strip()
        if text.startswith("{") and text.endswith("}"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    obj = parsed
            except json.JSONDecodeError:
                obj = None
        else:
            start = text.find("{")
            end = text.rfind("}")
            if start != -1 and end > start:
                try:
                    parsed = json.loads(text[start : end + 1])
                    if isinstance(parsed, dict) and "summary_3lines" in parsed:
                        obj = parsed
                except json.JSONDecodeError:
                    obj = None

    if obj is not None:
        raw_val = obj.get("summary_3lines")
        if isinstance(raw_val, list):
            joined = "\n".join(str(x).strip() for x in raw_val if str(x).strip())
            if joined:
                return joined
        elif isinstance(raw_val, str) and raw_val.strip():
            return raw_val.strip()
    return ""


def translate_to_three_lines(
    raw_input: Any,
    *,
    fallback: str = "背景任務狀態已更新，詳情可至工作區查看。",
    max_lines: int = 3,
    max_chars_per_line: int = 90,
) -> str:
    """將任意技術結果壓縮為最多 `max_lines`（預設 3）行的純事實白話備忘。"""
    max_lines = max(1, min(3, int(max_lines)))
    preferred = extract_summary_3lines(raw_input)
    if preferred:
        source_text = preferred
    elif isinstance(raw_input, dict):
        parts: list[str] = []
        for key in ("message", "summary", "status", "error", "detail"):
            val = raw_input.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
        source_text = "\n".join(parts) if parts else json.dumps(raw_input, ensure_ascii=False)
    else:
        source_text = str(raw_input or "")

    cleaned = sanitize_factual_text(source_text)
    if not cleaned:
        return fallback

    raw_lines = [ln.strip(" -•*") for ln in cleaned.splitlines() if ln.strip(" -•*")]
    if not raw_lines:
        return fallback

    compressed: list[str] = []
    for line in raw_lines:
        if len(line) > max_chars_per_line:
            line = line[: max_chars_per_line - 1].rstrip() + "…"
        compressed.append(line)
        if len(compressed) >= max_lines:
            break
    return "\n".join(compressed)


def format_anti_ooc_memo(
    raw_input: Any,
    *,
    header: str = "【事件事實備忘】",
    fallback: str = "任務已處理完成，詳情可至獨立工作區查看。",
) -> str:
    """產出附帶防 OOC 提醒的 ≤ 3 行純事實備忘，專供主 Agent 以原有人設轉述。"""
    memo_body = translate_to_three_lines(raw_input, fallback=fallback, max_lines=3)
    return f"{header}\n{memo_body}\n{ANTI_OOC_REMINDER}"
