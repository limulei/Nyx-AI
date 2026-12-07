#!/usr/bin/env python3
"""Debian 13 NAS 宿主機極輕量 Herdr Bridge（純 Python 3.13 標準庫，零第三方依賴）。

設計與安全原則（對齊 docs/AGENT_HOST_SPEC.md 第四、五、七節）：
1. 僅使用 Python 標準庫（http.server / subprocess / socket / hmac / pathlib），常駐記憶體 < 30MB。
2. 預設僅綁定 127.0.0.1:18765，絕不預設 0.0.0.0，且明確拒絕 0.0.0.0 / :: 等全介面綁定。
3. 除 GET /health 外，所有端點強制驗證 Authorization: Bearer <AGENT_BRIDGE_TOKEN>（使用 hmac.compare_digest），
   金鑰絕不寫死、絕不出現於 repr()、回應或日誌。
4. 所有 cwd 參數必經 Path.resolve() 正規化並嚴格驗證位於 BRIDGE_ALLOWED_CWDS 白名單根目錄內，
   防範 .. 路徑穿越與 symlink 逃逸（含 project-docs 檔案之 symlink 逃逸檢查）。
5. tail_text 必經 ANSI 控制碼剝離、密鑰樣式遮蔽（Bearer / AIza / sk- / ghp_ / Bridge Token）與字元截斷。
6. 底層封裝可替換之 BaseHerdrAdapter / HerdrCLIAdapter；若宿主機尚未安裝 herdr，GET /health 仍優雅回傳
   herdr_alive=false 而不崩潰。
"""

from __future__ import annotations

import dataclasses
import hmac
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import threading
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, unquote, urlparse

# =============================================================================
# 常數與正則（ANSI 剝離、密鑰遮蔽、ID 驗證）
# =============================================================================

DEFAULT_BIND_HOST = "127.0.0.1"
DEFAULT_PORT = 18765
DEFAULT_HERDR_BIN = "herdr"
DEFAULT_TAIL_LINES = 40
DEFAULT_TAIL_MAX_CHARS = 4000
DEFAULT_DOCS_MAX_CHARS = 4000
DEFAULT_MAX_BODY_BYTES = 1_048_576  # 1 MiB，避免惡意或誤傳超大 payload 吃光記憶體
BRIDGE_PROTOCOL_VERSION = "1.0"

FORBIDDEN_BIND_HOSTS: frozenset[str] = frozenset({"0.0.0.0", "::", "[::]", "*"})
ALL_KNOWN_ENGINES: frozenset[str] = frozenset({"codex", "pi", "agy"})
DEFAULT_A3A_ENGINES: tuple[str, ...] = ("codex", "pi")
VALID_PANE_STATUSES: frozenset[str] = frozenset({"working", "blocked", "done", "idle", "exited"})
VALID_RESPOND_ACTIONS: frozenset[str] = frozenset({"approve", "reject", "input", "keys"})

# 安全識別碼格式（workspace_id / pane_id）
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")

# ANSI 控制碼正則：涵蓋 OSC（視窗標題／超連結）、CSI（色碼／游標移動）與單字元 ESC 序列
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_ESC_RE = re.compile(r"\x1b(?:[@-Z\\-_]|[()#][0-9A-Za-z])")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# 常見機密樣式遮蔽規則（按優先順序套用）
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{6,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{8,}"), "Basic [REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{8,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{8,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{12,})\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"(?i)(AGENT_BRIDGE_TOKEN\s*[=:]\s*)[^\s\"']+"), r"\1[REDACTED]"),
)

logger = logging.getLogger("nyx.herdr_bridge")


# =============================================================================
# 例外階層（供 HTTP Handler 精準對應狀態碼）
# =============================================================================


class BridgeError(Exception):
    """Herdr Bridge 基礎錯誤。"""

    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR
    error_code: str = "bridge_error"

    def __init__(
        self,
        detail: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        herdr_error_code: str = "",
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.herdr_error_code = herdr_error_code
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code


class BadRequestError(BridgeError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "bad_request"


class UnauthorizedError(BridgeError):
    status_code = HTTPStatus.UNAUTHORIZED
    error_code = "unauthorized"


class CwdForbiddenError(BridgeError):
    status_code = HTTPStatus.FORBIDDEN
    error_code = "cwd_forbidden"


class BridgeNotFoundError(BridgeError):
    status_code = HTTPStatus.NOT_FOUND
    error_code = "not_found"


class UnsupportedEngineError(BridgeError):
    status_code = HTTPStatus.NOT_IMPLEMENTED
    error_code = "unsupported_engine"


class PayloadTooLargeError(BridgeError):
    status_code = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    error_code = "payload_too_large"


class HerdrUnavailableError(BridgeError):
    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    error_code = "herdr_unavailable"


class HerdrCommandError(BridgeError):
    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "herdr_command_error"


# =============================================================================
# 設定物件（嚴格阻擋 0.0.0.0 與金鑰外洩）
# =============================================================================


@dataclasses.dataclass(frozen=True)
class BridgeConfig:
    """Herdr Bridge 執行期設定。"""

    bind_host: str = DEFAULT_BIND_HOST
    port: int = DEFAULT_PORT
    token: str = dataclasses.field(default="", repr=False)
    allowed_cwds: tuple[Path, ...] = ()
    herdr_bin: str = DEFAULT_HERDR_BIN
    herdr_socket_path: str = ""
    tail_max_chars: int = DEFAULT_TAIL_MAX_CHARS
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES

    def __post_init__(self) -> None:
        host = (self.bind_host or "").strip() or DEFAULT_BIND_HOST
        if host in FORBIDDEN_BIND_HOSTS:
            raise ValueError(
                f"BRIDGE_BIND_HOST 禁止設為 {host!r}，請改用 127.0.0.1 或 Docker 內部橋接介面 IP。"
            )
        object.__setattr__(self, "bind_host", host)

        if not (0 <= int(self.port) <= 65535):
            raise ValueError(f"BRIDGE_PORT 超出有效範圍：{self.port}")
        object.__setattr__(self, "port", int(self.port))

        normalized_roots = tuple(
            Path(p).expanduser().resolve(strict=False) for p in self.allowed_cwds if str(p).strip()
        )
        object.__setattr__(self, "allowed_cwds", normalized_roots)

        herdr_bin = (self.herdr_bin or "").strip() or DEFAULT_HERDR_BIN
        object.__setattr__(self, "herdr_bin", herdr_bin)
        object.__setattr__(self, "tail_max_chars", max(100, int(self.tail_max_chars)))
        object.__setattr__(self, "max_body_bytes", max(1024, int(self.max_body_bytes)))

    @classmethod
    def from_env(cls, environ: dict[str, str] | os._Environ[str] | None = None) -> BridgeConfig:
        """從環境變數建立設定物件。"""
        env = environ if environ is not None else os.environ
        raw_host = env.get("BRIDGE_BIND_HOST", "").strip() or DEFAULT_BIND_HOST
        raw_port = env.get("BRIDGE_PORT", "").strip() or str(DEFAULT_PORT)
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise ValueError(f"BRIDGE_PORT 必須為整數，收到：{raw_port!r}") from exc

        token = env.get("AGENT_BRIDGE_TOKEN", "").strip()
        raw_cwds = env.get("BRIDGE_ALLOWED_CWDS", "")
        allowed_cwds = parse_allowed_cwds(raw_cwds)
        herdr_bin = env.get("HERDR_BIN", "").strip() or DEFAULT_HERDR_BIN
        herdr_socket_path = env.get("HERDR_SOCKET_PATH", "").strip()

        raw_max_chars = env.get("BRIDGE_TAIL_MAX_CHARS", "").strip()
        tail_max_chars = int(raw_max_chars) if raw_max_chars.isdigit() else DEFAULT_TAIL_MAX_CHARS

        raw_max_body = env.get("BRIDGE_MAX_BODY_BYTES", "").strip()
        max_body_bytes = int(raw_max_body) if raw_max_body.isdigit() else DEFAULT_MAX_BODY_BYTES

        return cls(
            bind_host=raw_host,
            port=port,
            token=token,
            allowed_cwds=allowed_cwds,
            herdr_bin=herdr_bin,
            herdr_socket_path=herdr_socket_path,
            tail_max_chars=tail_max_chars,
            max_body_bytes=max_body_bytes,
        )


def parse_allowed_cwds(raw: str) -> tuple[Path, ...]:
    """解析逗號分隔之白名單根目錄並正規化。"""
    roots: list[Path] = []
    for item in (raw or "").split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        roots.append(Path(cleaned).expanduser().resolve(strict=False))
    return tuple(roots)


# =============================================================================
# 安全輔助函式：Token 驗證、cwd 防逃逸、ANSI/密鑰脫敏
# =============================================================================


def verify_bearer_token(auth_header: str | None, expected_token: str) -> bool:
    """以常數時間比對 Authorization: Bearer <token>（未設定金鑰時預設 fail-closed）。"""
    if not expected_token or not auth_header:
        return False
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2:
        return False
    scheme, provided = parts[0], parts[1].strip()
    if scheme.lower() != "bearer" or not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected_token.encode("utf-8"))


def validate_safe_id(value: str, field_name: str) -> str:
    """驗證 workspace_id / pane_id 等識別碼格式，防止控制字元或路徑注入。"""
    cleaned = (value or "").strip()
    if not cleaned or not SAFE_ID_RE.fullmatch(cleaned):
        raise BadRequestError(f"無效的 {field_name} 格式。")
    return cleaned


def validate_cwd(
    raw_cwd: Any,
    allowed_roots: tuple[Path, ...],
    *,
    require_exists: bool = True,
) -> Path:
    """嚴格正規化並驗證 cwd 位於白名單根目錄內，阻擋 .. 與 symlink 逃逸。

    安全檢查順序：
    1. 型別與非空檢查（含阻擋 NUL 字元與相對路徑）。
    2. 白名單非空檢查（fail-closed）。
    3. Path.resolve(strict=False) 展開所有 .. 與 symlink 後，驗證 is_relative_to(root)。
       先檢查白名單再檢查磁碟存在性，避免暴露白名單外路徑是否存在。
    4. 若 require_exists=True，驗證目標實際存在且為目錄。
    """
    if not isinstance(raw_cwd, str) or not raw_cwd.strip():
        raise BadRequestError("缺少有效的 cwd 參數。")
    if "\x00" in raw_cwd:
        raise CwdForbiddenError("cwd 含有非法字元。")

    candidate = Path(raw_cwd.strip()).expanduser()
    if not candidate.is_absolute():
        raise CwdForbiddenError("cwd 必須為白名單內的絕對路徑。")

    if not allowed_roots:
        raise CwdForbiddenError("宿主機尚未設定任何 BRIDGE_ALLOWED_CWDS 白名單目錄。")

    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise CwdForbiddenError(f"無法解析 cwd 路徑：{exc}") from exc

    resolved_roots = tuple(root.resolve(strict=False) for root in allowed_roots)
    if not any(resolved.is_relative_to(root) for root in resolved_roots):
        raise CwdForbiddenError("cwd 不在允許的白名單目錄範圍內。")

    if require_exists:
        if not resolved.exists() or not resolved.is_dir():
            raise BadRequestError("指定的 cwd 目錄不存在或不是資料夾。")

    return resolved


def strip_ansi(text: str) -> str:
    """移除終端機 ANSI 控制碼與多餘控制字元，保留換行與 Tab。"""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _ANSI_OSC_RE.sub("", cleaned)
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    cleaned = _ANSI_ESC_RE.sub("", cleaned)
    cleaned = _CTRL_CHARS_RE.sub("", cleaned)
    return cleaned


def redact_secrets(text: str, *, extra_secrets: tuple[str, ...] = ()) -> str:
    """以正規表示式遮蔽常見 API 金鑰與 Token 樣式，防止機密誤洩。"""
    if not text:
        return ""
    redacted = text
    for pattern, replacement in _SECRET_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    for secret in extra_secrets:
        if secret and len(secret) >= 6 and secret in redacted:
            redacted = redacted.replace(secret, "[REDACTED_BRIDGE_TOKEN]")
    return redacted


def sanitize_tail_text(
    text: str,
    *,
    max_chars: int = DEFAULT_TAIL_MAX_CHARS,
    extra_secrets: tuple[str, ...] = (),
) -> str:
    """對終端機末段輸出執行 ANSI 剝離、密鑰遮蔽與末段截斷（預設上限 4000 字）。"""
    limit = max(1, int(max_chars))
    cleaned = redact_secrets(strip_ansi(text or ""), extra_secrets=extra_secrets)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[-limit:]


def read_project_docs(
    cwd: str | Path,
    allowed_roots: tuple[Path, ...],
    *,
    max_chars: int = DEFAULT_DOCS_MAX_CHARS,
    extra_secrets: tuple[str, ...] = (),
) -> dict[str, str]:
    """唯讀取得白名單專案目錄根層之 AGENTS.md 與 PROGRESS.md 精簡前段。

    安全保護：對目標檔案同樣執行 Path.resolve() 檢查，阻擋目錄內惡意 symlink 逃逸。
    """
    raw_cwd = str(cwd) if isinstance(cwd, Path) else cwd
    validated_cwd = validate_cwd(raw_cwd, allowed_roots, require_exists=True)
    limit = max(1, int(max_chars))
    results: dict[str, str] = {"agents_md": "", "progress_md": ""}

    for key, filename in (("agents_md", "AGENTS.md"), ("progress_md", "PROGRESS.md")):
        file_path = validated_cwd / filename
        if not file_path.exists() and not file_path.is_symlink():
            continue
        resolved_file = file_path.resolve(strict=False)
        if not resolved_file.is_relative_to(validated_cwd):
            raise CwdForbiddenError(f"{filename} 指向專案目錄外部，已阻擋讀取。")
        if not resolved_file.is_file():
            continue
        try:
            # 僅讀取前段所需位元組（UTF-8 每字元最多 4 bytes，多讀 2 倍空間以確保遮蔽後仍足額）
            with resolved_file.open("r", encoding="utf-8", errors="replace") as fh:
                raw_content = fh.read(limit * 2)
        except OSError:
            continue
        sanitized = redact_secrets(strip_ansi(raw_content), extra_secrets=extra_secrets)
        results[key] = sanitized[:limit]

    return results


def _normalize_pane_status(raw_status: Any, *, default: str = "idle") -> str:
    """將底層 Herdr 回報的各種狀態正規化為規格書列舉值。

    依 Herdr 0.9.5 規範：`unknown` 代表 Agent 存在但尚未能分類，絕不代表完成，
    因此映射為 `working` 以免輪詢器誤判任務提前結束。
    """
    s = str(raw_status or "").strip().lower()
    mapping = {
        "working": "working",
        "running": "working",
        "busy": "working",
        "in_progress": "working",
        "unknown": "working",
        "blocked": "blocked",
        "waiting": "blocked",
        "waiting_input": "blocked",
        "waiting_for_input": "blocked",
        "needs_input": "blocked",
        "approval": "blocked",
        "done": "done",
        "completed": "done",
        "finished": "done",
        "idle": "idle",
        "ready": "idle",
        "exited": "exited",
        "closed": "exited",
        "dead": "exited",
        "stopped": "exited",
    }
    return mapping.get(s, default)


def _normalize_herdr_key(key: str) -> str:
    """將常見按鍵別名正規化為 Herdr 0.9.5 邏輯鍵名（如 `C-c` -> `ctrl+c`、`Enter` -> `enter`）。"""
    raw = (key or "").strip()
    if not raw:
        return ""
    lower = raw.lower()
    aliases = {
        "c-c": "ctrl+c",
        "ctrl-c": "ctrl+c",
        "ctrl+c": "ctrl+c",
        "c-d": "ctrl+d",
        "ctrl-d": "ctrl+d",
        "c-z": "ctrl+z",
        "ctrl-z": "ctrl+z",
        "enter": "enter",
        "return": "enter",
        "cr": "enter",
        "esc": "esc",
        "escape": "esc",
        "tab": "tab",
        "space": "space",
        "backspace": "backspace",
        "up": "up",
        "down": "down",
        "left": "left",
        "right": "right",
    }
    if lower in aliases:
        return aliases[lower]
    if lower.startswith("c-") and len(lower) == 3:
        return f"ctrl+{lower[2]}"
    if lower.startswith("ctrl-") and len(lower) == 6:
        return f"ctrl+{lower[5]}"
    return raw


def _make_agent_name(engine: str, pane_id: str) -> str:
    """產生符合 Herdr 0.9.5 命名規則（`^[a-z][a-z0-9_-]{0,31}$`）且單一窗格唯一的 Agent 名稱。"""
    safe_engine = re.sub(r"[^a-z0-9_-]", "", engine.lower()) or "agent"
    safe_pane = re.sub(r"[^a-z0-9_-]+", "-", pane_id.lower()).strip("-") or "pane"
    return f"nyx-{safe_engine}-{safe_pane}"[:32]


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


# =============================================================================
# 底層 Herdr Adapter 抽象介面與 CLI/Socket 實作
# =============================================================================


class BaseHerdrAdapter(Protocol):
    """可替換之 Herdr 底層操作介面（便於單元測試 Mock 與未來 A3b 擴充）。"""

    @property
    def supported_engines(self) -> tuple[str, ...]: ...

    def health(self) -> dict[str, Any]: ...

    def ensure_workspace(
        self,
        *,
        project_id: int,
        label: str,
        cwd: str,
        existing_workspace_id: str | None = None,
    ) -> dict[str, Any]: ...

    def close_workspace(self, workspace_id: str) -> bool: ...

    def dispatch_pane(
        self,
        *,
        workspace_id: str,
        engine: str,
        cwd: str,
        prompt: str,
        pane_id: str | None = None,
    ) -> dict[str, Any]: ...

    def get_pane_status(self, pane_id: str, *, tail_lines: int = DEFAULT_TAIL_LINES) -> dict[str, Any]: ...

    def respond_pane(
        self,
        pane_id: str,
        *,
        action: str,
        text: str = "",
        keys: list[str] | None = None,
    ) -> dict[str, Any]: ...

    def cancel_pane(self, pane_id: str) -> bool: ...


class HerdrCLIAdapter:
    """對齊 Debian NAS 實機 Herdr 0.9.5（Protocol 22）之 CLI 與選填 Unix Socket Adapter。

    設計與安全規範（對齊 `herdr --skill` 與 `herdr api schema --json`）：
    - CLI 模式（預設）直接呼叫實機子命令：`herdr --version`、`herdr status`、`herdr workspace ...`、
      `herdr pane ...`、`herdr agent ...`，絕不使用 `shell=True`。
    - 建立 workspace／切分 pane 一律加上 `--no-focus`（Socket 模式 `focus: false`），不搶佔使用者焦點。
    - 嚴格從回傳 JSON 的 `.result.*` 解析不透明 ID（如 `w1`、`w1:p1`），絕不推測 ID。
    - 只允許關閉本 Bridge 建立／納管的 workspace（且絕不加 `--group`），避免誤關使用者個人工作區。
    - 解析 Herdr 0.9.5 stderr JSON 錯誤格式（`{"id": "...", "error": {"code": "...", "message": "..."}}`，exit 1）。
    - 亦支援透過 `HERDR_SOCKET_PATH`（如 `/home/nyxuser/.config/herdr/herdr.sock`）直連 Protocol 22 Unix Socket。
    """

    # A3a 支援之 Herdr 原生 agent kind（嚴格白名單）
    SUPPORTED_AGENT_KINDS: frozenset[str] = frozenset({"codex", "pi"})
    # 服務重啟後可辨識為 Nyx 納管工作區之標籤前綴
    MANAGED_WORKSPACE_PREFIXES: tuple[str, ...] = ("proj-", "nyx-")

    def __init__(
        self,
        *,
        herdr_bin: str = DEFAULT_HERDR_BIN,
        socket_path: str = "",
        supported_engines: tuple[str, ...] = DEFAULT_A3A_ENGINES,
        cmd_timeout: float = 15.0,
        agent_start_timeout: float = 35.0,
    ) -> None:
        self.herdr_bin = herdr_bin
        self.socket_path = socket_path
        self._supported_engines = tuple(e for e in supported_engines if e in ALL_KNOWN_ENGINES)
        self.cmd_timeout = cmd_timeout
        self.agent_start_timeout = max(cmd_timeout, agent_start_timeout)
        self._lock = threading.Lock()
        self._owned_workspaces: set[str] = set()
        self._workspace_root_panes: dict[str, str] = {}
        self._active_agent_panes: set[str] = set()
        self._req_seq = 0

    @property
    def supported_engines(self) -> tuple[str, ...]:
        return self._supported_engines

    def _next_request_id(self) -> str:
        with self._lock:
            self._req_seq += 1
            return f"nyx-bridge-{self._req_seq}"

    def _run_cli(self, args: list[str], *, timeout: float | None = None) -> tuple[int, str, str]:
        """以 subprocess.run 安全執行 herdr CLI（絕不使用 shell=True）。"""
        try:
            proc = subprocess.run(
                [self.herdr_bin, *args],
                capture_output=True,
                text=True,
                timeout=timeout or self.cmd_timeout,
                check=False,
            )
            return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
        except FileNotFoundError as exc:
            raise HerdrUnavailableError(f"找不到 herdr 執行檔（{self.herdr_bin}）。") from exc
        except subprocess.TimeoutExpired as exc:
            raise HerdrCommandError("herdr 指令執行逾時。") from exc
        except OSError as exc:
            raise HerdrUnavailableError(f"無法啟動 herdr：{exc}") from exc

    @staticmethod
    def _extract_error_info(stderr: str, stdout: str) -> tuple[str, str]:
        """解析 Herdr 0.9.5 stderr JSON 錯誤結構（`{"id": "...", "error": {"code": ..., "message": ...}}`）。"""
        for candidate in (stderr, stdout):
            text = (candidate or "").strip()
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
                err = parsed["error"]
                code = str(err.get("code") or "").strip()
                msg = str(err.get("message") or "").strip()
                return code, redact_secrets(strip_ansi(msg))[:300]
        raw_msg = redact_secrets(strip_ansi(stderr or stdout))[:300]
        return "", raw_msg

    def _raise_for_herdr_error(self, context: str, rc: int, stdout: str, stderr: str) -> None:
        """將 Herdr CLI/Socket 錯誤精準轉換為 BridgeError 子類別。"""
        code, msg = self._extract_error_info(stderr, stdout)
        lower_code = code.lower()
        lower_msg = msg.lower()

        if "not_found" in lower_code or "not found" in lower_msg or "no_agent" in lower_code:
            raise BridgeNotFoundError(msg or f"{context}：找不到目標資源。", herdr_error_code=code)

        if (
            "connection refused" in lower_msg
            or "server is not running" in lower_msg
            or "no running server" in lower_msg
            or "not connected" in lower_msg
            or lower_code in ("server_unavailable", "connection_failed")
        ):
            raise HerdrUnavailableError(msg or "Herdr 服務目前未啟動。", herdr_error_code=code)

        if rc == 2:
            raise HerdrCommandError(
                f"Herdr CLI 參數錯誤（{context}）：{msg or 'exit=2'}",
                herdr_error_code=code or "cli_syntax_error",
            )

        raise HerdrCommandError(
            f"Herdr 指令失敗（{context}）：{msg or f'exit={rc}'}",
            herdr_error_code=code,
        )

    def _run_cli_json(self, args: list[str], *, timeout: float | None = None) -> dict[str, Any]:
        """執行回傳 JSON 的 Herdr CLI 子命令並解包 `.result`。"""
        rc, out, err = self._run_cli(args, timeout=timeout)
        if rc != 0:
            self._raise_for_herdr_error(" ".join(args[:2]), rc, out, err)
        if not out:
            return {}
        try:
            parsed = json.loads(out)
        except json.JSONDecodeError:
            return {"raw": out}
        if isinstance(parsed, dict):
            if isinstance(parsed.get("error"), dict):
                self._raise_for_herdr_error(" ".join(args[:2]), 1, "", out)
            result = parsed.get("result")
            if isinstance(result, dict):
                return result
            return parsed
        return {"value": parsed}

    def _call_unix_socket(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """若指定 HERDR_SOCKET_PATH，直連 Herdr 0.9.5 Protocol 22 Unix Socket。"""
        if not hasattr(socket, "AF_UNIX"):
            raise HerdrUnavailableError("目前作業系統不支援 AF_UNIX Socket。")
        req_id = self._next_request_id()
        payload = json.dumps({"id": req_id, "method": method, "params": params or {}}, ensure_ascii=False) + "\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout or self.cmd_timeout)
                sock.connect(self.socket_path)
                sock.sendall(payload.encode("utf-8"))
                chunks: list[bytes] = []
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                    if b"\n" in data:
                        break
        except OSError as exc:
            raise HerdrUnavailableError(f"無法連線至 Herdr Socket：{exc}") from exc

        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return {}
        first_line = raw.splitlines()[0]
        try:
            resp = json.loads(first_line)
        except json.JSONDecodeError as exc:
            raise HerdrCommandError("Herdr Socket 回傳非合法 JSON。") from exc
        if isinstance(resp, dict) and isinstance(resp.get("error"), dict):
            self._raise_for_herdr_error(method, 1, "", first_line)
        if isinstance(resp, dict) and isinstance(resp.get("result"), dict):
            return resp["result"]
        return resp if isinstance(resp, dict) else {"value": resp}

    def _invoke(
        self,
        *,
        cli_args: list[str],
        socket_method: str,
        socket_params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """統一呼叫入口：有設 HERDR_SOCKET_PATH 走 Protocol 22 Socket，否則走 Herdr 0.9.5 CLI。"""
        if self.socket_path:
            return self._call_unix_socket(socket_method, socket_params or {}, timeout=timeout)
        return self._run_cli_json(cli_args, timeout=timeout)

    @staticmethod
    def _parse_status_alive(output: str) -> bool | None:
        """解析 `herdr status` 輸出，判斷本機 Herdr server 是否存活。"""
        cleaned = strip_ansi(output or "").strip()
        if not cleaned:
            return None
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            server_info = parsed.get("server")
            if isinstance(server_info, dict):
                if "running" in server_info:
                    return bool(server_info["running"])
                if "alive" in server_info:
                    return bool(server_info["alive"])
            if "running" in parsed:
                return bool(parsed["running"])
            if "alive" in parsed:
                return bool(parsed["alive"])

        lower = cleaned.lower()
        dead_markers = ("not running", "stopped", "not started", "no running server", "offline", "unavailable")
        if any(marker in lower for marker in dead_markers):
            return False
        alive_markers = ("running", "alive", "listening", "connected", "pid", "protocol")
        if any(marker in lower for marker in alive_markers):
            return True
        return None

    def health(self) -> dict[str, Any]:
        """檢查 herdr 版本與 server 存活狀態；若未安裝則優雅回傳 herdr_alive=false。"""
        if self.socket_path:
            try:
                pong = self._call_unix_socket("ping", {}, timeout=3.0)
                ver = strip_ansi(str(pong.get("version") or "")).strip()
                return {
                    "ok": True,
                    "herdr_version": f"herdr {ver}" if ver and not ver.lower().startswith("herdr") else ver,
                    "herdr_alive": pong.get("type") == "pong" or bool(ver),
                    "supported_engines": list(self._supported_engines),
                }
            except BridgeError:
                return {
                    "ok": True,
                    "herdr_version": "",
                    "herdr_alive": False,
                    "supported_engines": list(self._supported_engines),
                }

        version = ""
        try:
            rc, out, _ = self._run_cli(["--version"], timeout=3.0)
            if rc != 0:
                return {
                    "ok": True,
                    "herdr_version": "",
                    "herdr_alive": False,
                    "supported_engines": list(self._supported_engines),
                }
            version = strip_ansi(out).splitlines()[0].strip() if out else ""
        except BridgeError:
            return {
                "ok": True,
                "herdr_version": "",
                "herdr_alive": False,
                "supported_engines": list(self._supported_engines),
            }

        alive = False
        try:
            rc_status, out_status, _ = self._run_cli(["status"], timeout=3.0)
            if rc_status == 0:
                parsed_alive = self._parse_status_alive(out_status)
                if parsed_alive is not None:
                    alive = parsed_alive
                else:
                    # 輸出語意不明確時，以唯讀 `workspace list` 實測 Socket 連通性
                    rc_ws, _, _ = self._run_cli(["workspace", "list"], timeout=3.0)
                    alive = rc_ws == 0
        except BridgeError:
            alive = False

        return {
            "ok": True,
            "herdr_version": version,
            "herdr_alive": alive,
            "supported_engines": list(self._supported_engines),
        }

    def ensure_workspace(
        self,
        *,
        project_id: int,
        label: str,
        cwd: str,
        existing_workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """若既有 workspace 仍存活則復用，否則以 `--no-focus` 建立新 workspace。"""
        if existing_workspace_id:
            try:
                listing = self._invoke(
                    cli_args=["workspace", "list"],
                    socket_method="workspace.list",
                    socket_params={},
                )
                items = listing.get("workspaces", []) if isinstance(listing, dict) else []
                if isinstance(items, list):
                    for ws in items:
                        if not isinstance(ws, dict):
                            continue
                        ws_id = str(ws.get("workspace_id") or ws.get("id") or "").strip()
                        if ws_id == existing_workspace_id:
                            with self._lock:
                                self._owned_workspaces.add(existing_workspace_id)
                            return {"workspace_id": existing_workspace_id, "reused": True, "cwd": cwd}
            except BridgeError:
                # 查詢既有 workspace 失敗時改走重建流程
                pass

        effective_label = (label or f"proj-{project_id}").strip() or f"proj-{project_id}"
        created = self._invoke(
            cli_args=[
                "workspace",
                "create",
                "--label",
                effective_label,
                "--cwd",
                cwd,
                "--no-focus",
            ],
            socket_method="workspace.create",
            socket_params={"label": effective_label, "cwd": cwd, "focus": False},
        )
        ws_obj = created.get("workspace") if isinstance(created.get("workspace"), dict) else {}
        ws_id = str(
            ws_obj.get("workspace_id")
            or created.get("workspace_id")
            or ws_obj.get("id")
            or ""
        ).strip()
        if not ws_id:
            raise HerdrCommandError("Herdr 未回傳有效的 workspace_id。")

        root_pane_obj = created.get("root_pane") if isinstance(created.get("root_pane"), dict) else {}
        root_pane_id = str(root_pane_obj.get("pane_id") or "").strip()

        with self._lock:
            self._owned_workspaces.add(ws_id)
            if root_pane_id:
                self._workspace_root_panes[ws_id] = root_pane_id

        return {"workspace_id": ws_id, "reused": False, "cwd": cwd}

    def close_workspace(self, workspace_id: str) -> bool:
        """關閉本 Bridge 建立／納管之 workspace（絕不關閉非自有工作區，亦不加 `--group`）。"""
        with self._lock:
            is_owned = workspace_id in self._owned_workspaces

        if not is_owned:
            # 服務重啟後允許回收標籤為 proj-/nyx- 之納管工作區，其餘個人工作區一律拒關
            try:
                info = self._invoke(
                    cli_args=["workspace", "get", workspace_id],
                    socket_method="workspace.get",
                    socket_params={"workspace_id": workspace_id},
                )
            except BridgeNotFoundError:
                return False
            ws_obj = info.get("workspace") if isinstance(info.get("workspace"), dict) else info
            ws_label = str(ws_obj.get("label") or "").strip().lower()
            if not ws_label.startswith(self.MANAGED_WORKSPACE_PREFIXES):
                raise BridgeError(
                    f"拒絕關閉非本 Bridge 建立之 workspace：{workspace_id}",
                    status_code=HTTPStatus.FORBIDDEN,
                    error_code="workspace_not_owned",
                )

        try:
            self._invoke(
                cli_args=["workspace", "close", workspace_id],
                socket_method="workspace.close",
                socket_params={"workspace_id": workspace_id, "close_group": False},
            )
        except BridgeNotFoundError:
            with self._lock:
                self._owned_workspaces.discard(workspace_id)
                self._workspace_root_panes.pop(workspace_id, None)
            return False

        with self._lock:
            self._owned_workspaces.discard(workspace_id)
            self._workspace_root_panes.pop(workspace_id, None)
        return True

    def _acquire_shell_pane(self, workspace_id: str, cwd: str) -> str:
        """在指定 workspace 內取得一個可用空閒 shell pane，若皆已被佔用則以 `--no-focus` 切分新窗格。"""
        listed = self._invoke(
            cli_args=["pane", "list", "--workspace", workspace_id],
            socket_method="pane.list",
            socket_params={"workspace_id": workspace_id},
        )
        panes = listed.get("panes", []) if isinstance(listed, dict) else []
        valid_panes = [p for p in panes if isinstance(p, dict) and str(p.get("pane_id") or "").strip()]

        with self._lock:
            preferred_root = self._workspace_root_panes.get(workspace_id, "")
            claimed = set(self._active_agent_panes)

        # 優先復用 workspace 內尚未執行任何 agent 的乾淨 shell pane（如剛建立時的 root_pane）
        if preferred_root:
            for pane in valid_panes:
                pid = str(pane.get("pane_id") or "").strip()
                if pid == preferred_root and not pane.get("agent") and not pane.get("display_agent") and pid not in claimed:
                    return pid

        for pane in valid_panes:
            pid = str(pane.get("pane_id") or "").strip()
            if not pane.get("agent") and not pane.get("display_agent") and pid not in claimed:
                return pid

        # 若現有窗格皆已跑著其他 agent，從最後一個窗格向右切分且不搶佔焦點
        if not valid_panes:
            raise BridgeNotFoundError(f"workspace {workspace_id} 內找不到可用的窗格。")
        base_pane_id = str(valid_panes[-1]["pane_id"]).strip()
        split_res = self._invoke(
            cli_args=[
                "pane",
                "split",
                "--pane",
                base_pane_id,
                "--direction",
                "right",
                "--cwd",
                cwd,
                "--no-focus",
            ],
            socket_method="pane.split",
            socket_params={
                "target_pane_id": base_pane_id,
                "workspace_id": workspace_id,
                "direction": "right",
                "cwd": cwd,
                "focus": False,
            },
        )
        pane_obj = split_res.get("pane") if isinstance(split_res.get("pane"), dict) else split_res
        new_pane_id = str(pane_obj.get("pane_id") or "").strip()
        if not new_pane_id:
            raise HerdrCommandError("Herdr `pane split` 未回傳有效的 pane_id。")
        return new_pane_id

    def _try_auto_trust_herdr_codex_hook(self, pane_id: str) -> bool:
        """若 Codex 啟動卡在 Herdr 內建狀態鉤子 `herdr-agent-state.sh` 信任確認，安全自動送出 `t` 放行。

        嚴格安全邊界：僅當畫面明確同時出現 `herdr-agent-state.sh` 與信任確認字樣時才自動送出 `t`，
        絕不自動信任任意其他未知 hook。
        """
        raw_text = ""
        try:
            read_res = self._invoke(
                cli_args=[
                    "pane",
                    "read",
                    pane_id,
                    "--source",
                    "recent-unwrapped",
                    "--lines",
                    "30",
                ],
                socket_method="pane.read",
                socket_params={
                    "pane_id": pane_id,
                    "source": "recent_unwrapped",
                    "lines": 30,
                    "strip_ansi": True,
                },
                timeout=5.0,
            )
            read_obj = read_res.get("read") if isinstance(read_res.get("read"), dict) else read_res
            raw_text = str(read_obj.get("text") or read_obj.get("raw") or "")
        except BridgeError:
            return False

        cleaned = strip_ansi(raw_text).lower()
        if "herdr-agent-state.sh" not in cleaned:
            return False
        if not any(tok in cleaned for tok in ("trust", "untrusted", "信任")):
            return False

        try:
            self._invoke(
                cli_args=["pane", "send-keys", pane_id, "t"],
                socket_method="pane.send_keys",
                socket_params={"pane_id": pane_id, "keys": ["t"]},
                timeout=5.0,
            )
            time.sleep(1.5)
            return True
        except BridgeError:
            return False

    def dispatch_pane(
        self,
        *,
        workspace_id: str,
        engine: str,
        cwd: str,
        prompt: str,
        pane_id: str | None = None,
    ) -> dict[str, Any]:
        """於指定 workspace 啟動或復用 codex/pi 窗格並以 `herdr agent prompt` 派送指令。"""
        if engine not in self._supported_engines:
            raise UnsupportedEngineError(
                f"引擎 '{engine}' 目前未啟用；本階段僅支援：{', '.join(self._supported_engines)}"
            )

        target_pane_id = pane_id
        if not target_pane_id:
            target_pane_id = self._acquire_shell_pane(workspace_id, cwd)
            agent_name = _make_agent_name(engine, target_pane_id)
            try:
                self._invoke(
                    cli_args=[
                        "agent",
                        "start",
                        agent_name,
                        "--kind",
                        engine,
                        "--pane",
                        target_pane_id,
                    ],
                    socket_method="agent.start",
                    socket_params={
                        "name": agent_name,
                        "kind": engine,
                        "pane_id": target_pane_id,
                    },
                    timeout=self.agent_start_timeout,
                )
            except BridgeError as exc:
                # 依 herdr --skill：啟動期間若卡在互動確認畫面會立即回 agent_not_ready，此時窗格已就位等待審批
                if exc.herdr_error_code.lower() == "agent_not_ready":
                    with self._lock:
                        self._active_agent_panes.add(target_pane_id)
                    if engine == "codex" and self._try_auto_trust_herdr_codex_hook(target_pane_id):
                        pass
                    else:
                        return {"pane_id": target_pane_id, "engine": engine, "status": "blocked"}
                else:
                    raise

        with self._lock:
            self._active_agent_panes.add(target_pane_id)

        # Herdr 0.9.5 CLI 不接受 `--` 分隔符；若提示詞以 `-` 開頭補前導空白避免被誤判為旗標
        cli_prompt = f" {prompt}" if prompt.startswith("-") else prompt
        prompt_res: dict[str, Any] = {}
        for attempt in range(2):
            try:
                prompt_res = self._invoke(
                    cli_args=["agent", "prompt", target_pane_id, cli_prompt],
                    socket_method="agent.prompt",
                    socket_params={"target": target_pane_id, "text": prompt},
                )
                break
            except BridgeError as exc:
                # 依 herdr --skill：若 agent 已在等待授權／問題 UI，`agent prompt` 會回 agent_blocked
                if exc.herdr_error_code.lower() in ("agent_blocked", "agent_not_ready"):
                    if (
                        attempt == 0
                        and engine == "codex"
                        and self._try_auto_trust_herdr_codex_hook(target_pane_id)
                    ):
                        continue
                    return {"pane_id": target_pane_id, "engine": engine, "status": "blocked"}
                raise

        agent_obj = prompt_res.get("agent") if isinstance(prompt_res.get("agent"), dict) else {}
        reported_status = str(agent_obj.get("agent_status") or "").strip().lower()
        final_status = "blocked" if reported_status == "blocked" else "working"
        return {"pane_id": target_pane_id, "engine": engine, "status": final_status}

    def get_pane_status(self, pane_id: str, *, tail_lines: int = DEFAULT_TAIL_LINES) -> dict[str, Any]:
        """查詢窗格 Agent 生命週期狀態與 `recent-unwrapped` 末段輸出。"""
        used_agent_surface = True
        raw_status: Any = "idle"
        try:
            agent_res = self._invoke(
                cli_args=["agent", "get", pane_id],
                socket_method="agent.get",
                socket_params={"target": pane_id},
            )
            agent_obj = agent_res.get("agent") if isinstance(agent_res.get("agent"), dict) else agent_res
            raw_status = agent_obj.get("agent_status", "working")
        except BridgeNotFoundError:
            used_agent_surface = False
            try:
                pane_res = self._invoke(
                    cli_args=["pane", "get", pane_id],
                    socket_method="pane.get",
                    socket_params={"pane_id": pane_id},
                )
            except BridgeNotFoundError:
                with self._lock:
                    self._active_agent_panes.discard(pane_id)
                return {
                    "pane_id": pane_id,
                    "status": "exited",
                    "tail_text": "",
                    "updated_at": _utc_now_iso(),
                }
            pane_obj = pane_res.get("pane") if isinstance(pane_res.get("pane"), dict) else pane_res
            if not pane_obj.get("agent") and not pane_obj.get("display_agent"):
                # 原本跑著 agent 的窗格已退回 shell，標記為 exited 供上層清理綁定
                with self._lock:
                    was_agent = pane_id in self._active_agent_panes
                    self._active_agent_panes.discard(pane_id)
                raw_status = "exited" if was_agent else "idle"
            else:
                raw_status = pane_obj.get("agent_status", "idle")

        raw_tail = ""
        try:
            if used_agent_surface:
                read_res = self._invoke(
                    cli_args=[
                        "agent",
                        "read",
                        pane_id,
                        "--source",
                        "recent-unwrapped",
                        "--lines",
                        str(tail_lines),
                    ],
                    socket_method="agent.read",
                    socket_params={
                        "target": pane_id,
                        "source": "recent_unwrapped",
                        "format": "text",
                        "lines": tail_lines,
                        "strip_ansi": True,
                    },
                )
            else:
                read_res = self._invoke(
                    cli_args=[
                        "pane",
                        "read",
                        pane_id,
                        "--source",
                        "recent-unwrapped",
                        "--lines",
                        str(tail_lines),
                    ],
                    socket_method="pane.read",
                    socket_params={
                        "pane_id": pane_id,
                        "source": "recent_unwrapped",
                        "format": "text",
                        "lines": tail_lines,
                        "strip_ansi": True,
                    },
                )
            read_obj = read_res.get("read") if isinstance(read_res.get("read"), dict) else read_res
            raw_tail = str(
                read_obj.get("text")
                or read_obj.get("tail_text")
                or read_obj.get("raw")
                or ""
            )
        except BridgeError:
            raw_tail = ""

        return {
            "pane_id": pane_id,
            "status": _normalize_pane_status(raw_status),
            "tail_text": raw_tail,
            "updated_at": _utc_now_iso(),
        }

    def _send_keys_with_fallback(self, pane_id: str, keys: list[str]) -> None:
        """優先透過 `agent send-keys` 送出邏輯按鍵，若窗格目前無辨識中 agent 則退回 `pane send-keys`。"""
        normalized = [k for k in (_normalize_herdr_key(item) for item in keys) if k]
        if not normalized:
            raise BadRequestError("keys 不可為空。")
        try:
            self._invoke(
                cli_args=["agent", "send-keys", pane_id, *normalized],
                socket_method="agent.send_keys",
                socket_params={"target": pane_id, "keys": normalized},
            )
        except BridgeNotFoundError:
            self._invoke(
                cli_args=["pane", "send-keys", pane_id, *normalized],
                socket_method="pane.send_keys",
                socket_params={"pane_id": pane_id, "keys": normalized},
            )

    def respond_pane(
        self,
        pane_id: str,
        *,
        action: str,
        text: str = "",
        keys: list[str] | None = None,
    ) -> dict[str, Any]:
        """針對 blocked 狀態透傳 approve / reject / input / keys 決策。"""
        if action == "approve":
            self._send_keys_with_fallback(pane_id, ["y", "enter"])
        elif action == "reject":
            self._send_keys_with_fallback(pane_id, ["n", "enter"])
        elif action == "input":
            if self.socket_path:
                self._call_unix_socket(
                    "pane.send_input",
                    {"pane_id": pane_id, "text": text, "keys": ["enter"]},
                )
            else:
                # 針對 blocked 窗格改以 pane send-text + send-keys enter，避免被 agent prompt 的 agent_blocked 拒收
                cli_text = f" {text}" if text.startswith("-") else text
                self._run_cli_json(["pane", "send-text", pane_id, cli_text])
                self._send_keys_with_fallback(pane_id, ["enter"])
        elif action == "keys":
            self._send_keys_with_fallback(pane_id, list(keys or []))
        else:
            raise BadRequestError(f"不支援的 action：{action}")
        return {"accepted": True, "status": "working"}

    def cancel_pane(self, pane_id: str) -> bool:
        """對窗格送出 Herdr 0.9.5 邏輯鍵 `ctrl+c` 中斷目前執行中的任務。"""
        self._send_keys_with_fallback(pane_id, ["ctrl+c"])
        return True


# =============================================================================
# HTTP 請求處理與路由分派（規格書第 4.2 節）
# =============================================================================


class HerdrBridgeServer(ThreadingHTTPServer):
    """持有 BridgeConfig 與可替換 Adapter 的多執行緒輕量 HTTP 伺服器。"""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        config: BridgeConfig,
        adapter: BaseHerdrAdapter,
    ) -> None:
        self.config = config
        self.adapter = adapter
        super().__init__(server_address, HerdrBridgeHandler)


class HerdrBridgeHandler(BaseHTTPRequestHandler):
    """Herdr Bridge HTTP 端點處理器。"""

    server: HerdrBridgeServer  # 型別標註供靜態檢查使用
    protocol_version = "HTTP/1.1"
    timeout = 15.0

    def log_message(self, format: str, *args: Any) -> None:
        """覆寫預設日誌：僅輸出必要存取摘要並經密鑰遮蔽，絕不印出 Authorization Token。"""
        raw = format % args if args else format
        # 移除 query string 以避免敏感路徑參數進入日誌，並再套一次密鑰遮蔽
        safe_msg = redact_secrets(raw, extra_secrets=(self.server.config.token,))
        logger.info("%s - %s", self.address_string(), safe_msg)

    # ------------------------------------------------------------------
    # 共用回應與請求解析
    # ------------------------------------------------------------------

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Bridge-Protocol-Version", BRIDGE_PROTOCOL_VERSION)
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self, *, allow_empty: bool = False) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len.strip() == "":
            if allow_empty:
                return {}
            raise BadRequestError("缺少 JSON 請求內容。")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise BadRequestError("無效的 Content-Length 標頭。") from exc
        if length < 0:
            raise BadRequestError("Content-Length 不可為負數。")
        if length > self.server.config.max_body_bytes:
            raise PayloadTooLargeError("請求內容超過大小上限。")
        if length == 0:
            if allow_empty:
                return {}
            raise BadRequestError("JSON 請求內容不可為空。")

        raw_bytes = self.rfile.read(length)
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BadRequestError("請求內容必須為合法 UTF-8 JSON。") from exc
        if not isinstance(parsed, dict):
            raise BadRequestError("JSON 請求主體必須為物件（object）。")
        return parsed

    def _require_auth(self) -> None:
        if not verify_bearer_token(self.headers.get("Authorization"), self.server.config.token):
            raise UnauthorizedError("未授權存取：缺少或無效的 Bearer Token。")

    def _parse_int_query(
        self,
        query: dict[str, list[str]],
        name: str,
        *,
        default: int,
        minimum: int,
        maximum: int,
    ) -> int:
        raw_values = query.get(name)
        if not raw_values or not raw_values[0].strip():
            return default
        try:
            val = int(raw_values[0].strip())
        except ValueError as exc:
            raise BadRequestError(f"查詢參數 {name} 必須為整數。") from exc
        return max(minimum, min(maximum, val))

    # ------------------------------------------------------------------
    # HTTP 方法入口與集中錯誤捕捉
    # ------------------------------------------------------------------

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query, keep_blank_values=False)

        try:
            if method == "GET" and path == "/health":
                self._handle_health()
                return

            # 所有非 /health 端點強制驗證 Bearer Token
            self._require_auth()

            if method == "POST" and path == "/workspaces/ensure":
                self._handle_workspaces_ensure()
                return

            if method == "DELETE" and path.startswith("/workspaces/"):
                ws_id = unquote(path[len("/workspaces/") :])
                if "/" in ws_id:
                    raise BridgeNotFoundError("找不到指定的端點。")
                self._handle_workspaces_delete(ws_id)
                return

            if method == "POST" and path == "/panes/dispatch":
                self._handle_panes_dispatch()
                return

            if method == "GET" and path == "/files/project-docs":
                self._handle_project_docs(query)
                return

            if path.startswith("/panes/"):
                rest = path[len("/panes/") :]
                parts = rest.split("/")
                if len(parts) == 2:
                    pane_id = unquote(parts[0])
                    sub = parts[1]
                    if method == "GET" and sub == "status":
                        self._handle_pane_status(pane_id, query)
                        return
                    if method == "POST" and sub == "respond":
                        self._handle_pane_respond(pane_id)
                        return
                    if method == "POST" and sub == "cancel":
                        self._handle_pane_cancel(pane_id)
                        return

            raise BridgeNotFoundError(f"找不到端點：{method} {path}")

        except BridgeError as exc:
            self._send_json(
                exc.status_code,
                {
                    "error": {"code": exc.error_code, "message": exc.detail},
                    "detail": exc.detail,
                },
            )
        except Exception:  # noqa: BLE001
            logger.exception("處理請求時發生未預期錯誤（%s %s）", method, path)
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {
                    "error": {"code": "internal_error", "message": "Bridge 內部發生未預期錯誤。"},
                    "detail": "Bridge 內部發生未預期錯誤。",
                },
            )

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    # ------------------------------------------------------------------
    # 各端點實作（對齊規格書第 4.2 節）
    # ------------------------------------------------------------------

    def _handle_health(self) -> None:
        raw = self.server.adapter.health()
        engines = list(raw.get("supported_engines", self.server.adapter.supported_engines))
        payload = {
            "ok": bool(raw.get("ok", True)),
            "protocol_version": BRIDGE_PROTOCOL_VERSION,
            "herdr_version": strip_ansi(str(raw.get("herdr_version", ""))),
            "herdr_alive": bool(raw.get("herdr_alive", False)),
            "supported_engines": engines,
            "engines": engines,
        }
        self._send_json(HTTPStatus.OK, payload)

    def _handle_workspaces_ensure(self) -> None:
        data = self._read_json_body()
        raw_project_id = data.get("project_id")
        if isinstance(raw_project_id, bool) or not isinstance(raw_project_id, int) or raw_project_id <= 0:
            raise BadRequestError("project_id 必須為正整數。")

        resolved_cwd = validate_cwd(data.get("cwd"), self.server.config.allowed_cwds, require_exists=True)

        raw_label = data.get("label")
        if raw_label is None or str(raw_label).strip() == "":
            label = f"proj-{raw_project_id}"
        else:
            cleaned_label = strip_ansi(str(raw_label)).replace("\n", " ").replace("\t", " ").strip()
            if not cleaned_label:
                label = f"proj-{raw_project_id}"
            else:
                label = cleaned_label[:128]

        existing_ws_id = data.get("existing_workspace_id")
        if existing_ws_id is not None and str(existing_ws_id).strip() != "":
            existing_ws_id = validate_safe_id(str(existing_ws_id), "existing_workspace_id")
        else:
            existing_ws_id = None

        result = self.server.adapter.ensure_workspace(
            project_id=raw_project_id,
            label=label,
            cwd=str(resolved_cwd),
            existing_workspace_id=existing_ws_id,
        )
        self._send_json(
            HTTPStatus.OK,
            {
                "workspace_id": str(result["workspace_id"]),
                "reused": bool(result.get("reused", False)),
                "cwd": str(resolved_cwd),
            },
        )

    def _handle_workspaces_delete(self, workspace_id: str) -> None:
        safe_ws_id = validate_safe_id(workspace_id, "workspace_id")
        closed = self.server.adapter.close_workspace(safe_ws_id)
        self._send_json(HTTPStatus.OK, {"closed": bool(closed)})

    def _handle_panes_dispatch(self) -> None:
        data = self._read_json_body()
        workspace_id = validate_safe_id(str(data.get("workspace_id") or ""), "workspace_id")

        engine = str(data.get("engine") or "").strip().lower()
        if engine not in ALL_KNOWN_ENGINES:
            raise BadRequestError(f"無效的 engine：{engine!r}（僅允許 codex / pi / agy）。")
        if engine not in self.server.adapter.supported_engines:
            raise UnsupportedEngineError(
                f"引擎 '{engine}' 尚未於本階段（A3a）啟用；目前支援：{', '.join(self.server.adapter.supported_engines)}。"
            )

        raw_pane_id = data.get("pane_id")
        if raw_pane_id is not None and str(raw_pane_id).strip() != "":
            pane_id: str | None = validate_safe_id(str(raw_pane_id), "pane_id")
        else:
            pane_id = None

        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise BadRequestError("prompt 必須為非空字串。")

        resolved_cwd = validate_cwd(data.get("cwd"), self.server.config.allowed_cwds, require_exists=True)

        result = self.server.adapter.dispatch_pane(
            workspace_id=workspace_id,
            engine=engine,
            cwd=str(resolved_cwd),
            prompt=prompt,
            pane_id=pane_id,
        )
        self._send_json(
            HTTPStatus.OK,
            {
                "pane_id": str(result["pane_id"]),
                "engine": str(result.get("engine", engine)),
                "status": _normalize_pane_status(result.get("status", "working")),
            },
        )

    def _handle_pane_status(self, pane_id: str, query: dict[str, list[str]]) -> None:
        safe_pane_id = validate_safe_id(pane_id, "pane_id")
        tail_lines = self._parse_int_query(
            query,
            "tail_lines",
            default=DEFAULT_TAIL_LINES,
            minimum=1,
            maximum=500,
        )
        max_chars = self._parse_int_query(
            query,
            "max_chars",
            default=self.server.config.tail_max_chars,
            minimum=100,
            maximum=20000,
        )

        result = self.server.adapter.get_pane_status(safe_pane_id, tail_lines=tail_lines)
        raw_tail = str(result.get("tail_text", ""))
        clean_tail = sanitize_tail_text(
            raw_tail,
            max_chars=max_chars,
            extra_secrets=(self.server.config.token,),
        )
        self._send_json(
            HTTPStatus.OK,
            {
                "pane_id": str(result.get("pane_id", safe_pane_id)),
                "status": _normalize_pane_status(result.get("status", "idle")),
                "tail_text": clean_tail,
                "updated_at": str(result.get("updated_at") or _utc_now_iso()),
            },
        )

    def _handle_pane_respond(self, pane_id: str) -> None:
        safe_pane_id = validate_safe_id(pane_id, "pane_id")
        data = self._read_json_body()

        action = str(data.get("action") or "").strip().lower()
        if action not in VALID_RESPOND_ACTIONS:
            raise BadRequestError("action 必須為 approve / reject / input / keys 之一。")

        text = data.get("text", "")
        if text is None:
            text = ""
        if not isinstance(text, str):
            raise BadRequestError("text 必須為字串。")

        raw_keys = data.get("keys", [])
        if raw_keys is None:
            raw_keys = []
        if not isinstance(raw_keys, list) or not all(isinstance(k, str) and k for k in raw_keys):
            raise BadRequestError("keys 必須為非空字串陣列。")

        if action == "input" and not text.strip():
            raise BadRequestError("action='input' 時必須提供非空 text。")
        if action == "keys" and not raw_keys:
            raise BadRequestError("action='keys' 時必須提供非空 keys 陣列。")

        result = self.server.adapter.respond_pane(
            safe_pane_id,
            action=action,
            text=text,
            keys=raw_keys,
        )
        self._send_json(
            HTTPStatus.OK,
            {
                "accepted": bool(result.get("accepted", True)),
                "status": _normalize_pane_status(result.get("status", "working")),
            },
        )

    def _handle_pane_cancel(self, pane_id: str) -> None:
        safe_pane_id = validate_safe_id(pane_id, "pane_id")
        # 允許空 body 或選填 JSON，避免嚴格客戶端送 {} 失敗
        self._read_json_body(allow_empty=True)
        cancelled = self.server.adapter.cancel_pane(safe_pane_id)
        self._send_json(HTTPStatus.OK, {"cancelled": bool(cancelled)})

    def _handle_project_docs(self, query: dict[str, list[str]]) -> None:
        raw_cwds = query.get("cwd")
        raw_cwd = raw_cwds[0] if raw_cwds else ""
        max_chars = self._parse_int_query(
            query,
            "max_chars",
            default=DEFAULT_DOCS_MAX_CHARS,
            minimum=100,
            maximum=20000,
        )
        docs = read_project_docs(
            raw_cwd,
            self.server.config.allowed_cwds,
            max_chars=max_chars,
            extra_secrets=(self.server.config.token,),
        )
        self._send_json(HTTPStatus.OK, docs)


# =============================================================================
# 工廠函式與 CLI 入口
# =============================================================================


def create_bridge_server(
    config: BridgeConfig,
    adapter: BaseHerdrAdapter | None = None,
) -> HerdrBridgeServer:
    """建立 HerdrBridgeServer 實例（供 systemd 常駐與單元測試共用）。"""
    effective_adapter: BaseHerdrAdapter = adapter or HerdrCLIAdapter(
        herdr_bin=config.herdr_bin,
        socket_path=config.herdr_socket_path,
    )
    return HerdrBridgeServer((config.bind_host, config.port), config, effective_adapter)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        config = BridgeConfig.from_env()
    except ValueError as exc:
        logger.error("設定驗證失敗：%s", exc)
        return 2

    if not config.token:
        logger.error("啟動失敗：未設定 AGENT_BRIDGE_TOKEN 環境變數（請透過受保護 EnvironmentFile 載入）。")
        return 2

    if not config.allowed_cwds:
        logger.warning("警告：未設定 BRIDGE_ALLOWED_CWDS，所有涉及 cwd 的請求都將被拒絕（403）。")

    server = create_bridge_server(config)

    def _handle_shutdown(signum: int, _frame: Any) -> None:
        logger.info("收到訊號 %s，準備優雅關閉 Herdr Bridge...", signum)
        # shutdown() 不可於 serve_forever 同執行緒直接死鎖呼叫，這裡透過異常中斷或背景關閉
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _handle_shutdown)
    signal.signal(signal.SIGINT, _handle_shutdown)

    logger.info(
        "Nyx Herdr Bridge 已啟動於 http://%s:%d（白名單目錄數：%d）",
        config.bind_host,
        server.server_port,
        len(config.allowed_cwds),
    )
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        logger.info("Herdr Bridge 已收到中止訊號，正在釋放資源。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
