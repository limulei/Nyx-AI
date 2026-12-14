#!/usr/bin/env python3
"""Debian 13 NAS 宿主機輕量 Ops Bridge（純 Python 3.13 標準庫，零第三方依賴）。

職責邊界：
- 作為宿主機唯一的確定性控制面（WOL、TTS 電源 `manual_stopped`＋Mutex、Docker L0–L2 熔斷回滾與按需容器啟停）。
- 預設僅綁定 127.0.0.1:18766（禁止 0.0.0.0 / :: 等全介面綁定）。
- 除 GET /health 外，所有端點強制驗證 Authorization: Bearer <OPS_BRIDGE_TOKEN>（常數時間比對）。
- 嚴格白名單制：僅操作設定檔中註冊之邏輯代號，不接受任意容器名稱、Shell 指令或 MAC 位址。
- 採模組註冊（Capability Registry）結構：
  - docker（白名單容器控制與唯讀容器總覽）：/v1/docker/containers、/v1/docker/{service_id}/{status,start,stop,restart,logs,stats,auto-heal,update}
  - host_health（宿主機唯讀健康快取：ZFS / Sanoid / systemd / smartd，絕不呼叫 smartctl）：/v1/host/health
  - wol（純控制面內網喚醒與 TCP 探測）：/v1/wol/devices、/v1/wol/{device_id}/{status,wake}
  - agent_exec（宿主機受控雙引擎 ops-pi / agy 代跑）：/v1/agent/exec
  - lan_probe（預留骨架）：/v1/net/... 命名空間供未來擴充
- 內建本機互動設定精靈：`python3 deploy/nas/ops_bridge.py --add-wol [--config <path>]`
"""

from __future__ import annotations

import argparse
import dataclasses
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import parse_qs, unquote, urlparse

# =============================================================================
# 常數與安全規範
# =============================================================================

DEFAULT_BIND_HOST = "127.0.0.1"
DEFAULT_PORT = 18766
DEFAULT_DOCKER_BIN = "docker"
DEFAULT_STOP_TIMEOUT_SEC = 10
MAX_STOP_TIMEOUT_SEC = 30
DEFAULT_L1_WINDOW_SEC = 1800  # 30 分鐘
DEFAULT_L1_MAX_RESTARTS = 2
DEFAULT_L2_HEALTH_TIMEOUT_SEC = 60
DEFAULT_L2_NO_HEALTHCHECK_OBSERVE_SEC = 10.0
DEFAULT_DOCKER_PULL_TIMEOUT_SEC = 900.0
DEFAULT_DOCKER_COMPOSE_UP_TIMEOUT_SEC = 180.0
DEFAULT_OPS_PI_BIN = "/home/nasadmin/.npm-global/bin/pi"
DEFAULT_OPS_PI_EXTENSION_PATH = "deploy/nas/ops_pi_readonly_extension.mjs"
DEFAULT_AGY_CLI_BIN = "/home/nasadmin/.local/bin/agy"
DEFAULT_SKILLS_STAGING_DIR = "/srv/docker/appdata/nyx/data/sandbox_skills/staging"
DEFAULT_AGENT_EXEC_TIMEOUT_SEC = 300.0
MAX_AGENT_EXEC_TIMEOUT_SEC = 900.0
DEFAULT_AGENT_EXEC_MAX_PROMPT_CHARS = 32_000
DEFAULT_AGENT_EXEC_MAX_OUTPUT_CHARS = 128_000
DEFAULT_HOST_HEALTH_ZFS_POOL = "tank"
DEFAULT_HOST_HEALTH_CACHE_TTL_SEC = 600.0
DEFAULT_HOST_HEALTH_MAX_HISTORY = 336
HOST_HEALTH_MONITORED_DATASETS: tuple[str, ...] = (
    "tank/data/SMB_public",
    "tank/data/local",
    "tank/photos",
    "tank/media",
    "tank/comics",
)
HOST_HEALTH_MONITORED_UNITS: tuple[str, ...] = (
    "smartd.service",
    "sanoid.timer",
    "zfs-scrub-monthly@tank.timer",
    "fstrim.timer",
    "e2scrub_all.timer",
)
AGENT_EXEC_PI_MODES: frozenset[str] = frozenset({"rpc", "json"})
AGENT_EXEC_AGY_EFFORTS: frozenset[str] = frozenset({"none", "low", "medium", "high", "xhigh", "max"})
SAFE_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")
# 僅允許結構化唯讀／提案模式（對齊 Debian NAS 實機 agy CLI，採 --mode auto --sandbox 避免非互動 Canceled；不開放 browser_agent）
AGENT_EXEC_AGY_PROFILE_FLAGS: dict[str, tuple[str, ...]] = {
    "readonly_diag": ("--mode", "auto", "--sandbox"),
    "proposal_diff": ("--mode", "auto", "--sandbox"),
}
DEFAULT_LOGS_MAX_CHARS = 8000
DEFAULT_ALLOWED_COMPOSE_ROOTS: tuple[str, ...] = (
    "/srv/docker/compose",
    "/home/nasadmin",
)
DEFAULT_PROTECTED_CONTAINERS: tuple[str, ...] = (
    "immich_postgres",
    "immich_redis",
    "nyx",
    "portainer",
    "sidestore-vpn",
)
DEFAULT_WOL_COOLDOWN_SEC = 10
MAX_WOL_COOLDOWN_SEC = 300
DEFAULT_WOL_PORT = 9
DEFAULT_WOL_REPEAT_COUNT = 3
MAX_WOL_REPEAT_COUNT = 5
DEFAULT_WOL_REPEAT_INTERVAL_MS = 100
MAX_WOL_REPEAT_INTERVAL_MS = 1000
DEFAULT_WOL_PROBE_TIMEOUT_MS = 1000
MAX_WOL_PROBE_TIMEOUT_MS = 5000
DEFAULT_WOL_PROBE_CACHE_TTL_SEC = 3.0
DEFAULT_MAX_BODY_BYTES = 262_144  # 256 KiB
OPS_BRIDGE_PROTOCOL_VERSION = "1.0"

FORBIDDEN_BIND_HOSTS: frozenset[str] = frozenset({"0.0.0.0", "::", "[::]", "*"})
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAC_COLON_OR_DASH_RE = re.compile(r"^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
VIRTUAL_IFACE_PREFIXES: tuple[str, ...] = (
    "lo",
    "docker",
    "br-",
    "veth",
    "tailscale",
    "wg",
    "tun",
    "tap",
    "virbr",
    "cni",
    "flannel",
    "podman",
)
VALID_DOCKER_STATES: frozenset[str] = frozenset(
    {"running", "exited", "paused", "restarting", "created", "dead", "not_found"}
)
_LOG_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{6,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{8,}"), "Basic [REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{8,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{8,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{12,})\b"), "[REDACTED_GH_TOKEN]"),
    (
        re.compile(r"(?i)((?:API_KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|COOKIE|AUTHORIZATION)\s*[=:]\s*)[^\s\"',;]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
)


def _redact_secrets_only(raw: str) -> str:
    """僅脫敏文字中的憑證／金鑰樣式，不做長度截斷。"""
    text = raw or ""
    for pat, repl in _LOG_SECRET_PATTERNS:
        text = pat.sub(repl, text)
    return text


def sanitize_log_text(raw: str, *, max_chars: int = DEFAULT_LOGS_MAX_CHARS) -> str:
    """脫敏容器日誌中的憑證／金鑰樣式並截斷長度。"""
    text = _redact_secrets_only(raw)
    if len(text) > max_chars:
        text = text[-max_chars:]
    return text


def compact_structured_agent_output(
    raw_stdout: str,
    *,
    max_chars: int = DEFAULT_AGENT_EXEC_MAX_OUTPUT_CHARS,
) -> str:
    """脫敏並以完整 NDJSON 行為單位壓縮雙引擎（`pi` / `agy`）大量輸出。

    解決 `pi --mode json` 在工具輸出大量資料（如 840 筆 ZFS 快照）時，結尾 `agent_end` 重複打包整輪
    `toolResult` 超過 128KB，若暴力字元截尾會裁掉前面的 `message_end` 正文並把 `agent_end` 攔腰斬斷成無效 JSON 的問題。
    """
    if not raw_stdout:
        return ""
    if len(raw_stdout) <= max_chars:
        return _redact_secrets_only(raw_stdout)

    raw_lines = [ln for ln in raw_stdout.splitlines() if ln.strip()]
    json_like_count = sum(1 for ln in raw_lines[:20] if ln.lstrip().startswith("{"))
    if not raw_lines or json_like_count == 0:
        return sanitize_log_text(raw_stdout, max_chars=max_chars)

    compacted_entries: list[tuple[bool, str]] = []  # (is_critical_reply, json_line)
    for ln in raw_lines:
        stripped = ln.strip()
        if not stripped.startswith("{"):
            compacted_entries.append((False, _redact_secrets_only(stripped[:2000])))
            continue
        try:
            ev = json.loads(stripped)
        except json.JSONDecodeError:
            compacted_entries.append((False, _redact_secrets_only(stripped[:2000])))
            continue
        if not isinstance(ev, dict):
            continue

        ev_type = str(ev.get("type") or "").strip().lower()
        ev_name = str(ev.get("event") or "").strip().lower()

        # 1. AGY CLI stream-json 事件處理
        if ev_name:
            if ev_name in ("result", "init"):
                compacted_entries.append((ev_name == "result", _redact_secrets_only(json.dumps(ev, ensure_ascii=False))))
                continue
            if ev_name == "step_update":
                su = ev.get("step_update") if isinstance(ev.get("step_update"), dict) else {}
                step_type = str(su.get("step_type") or "").strip().lower()
                if step_type == "agent_response" or len(stripped) <= 4096:
                    compacted_entries.append((step_type == "agent_response", _redact_secrets_only(json.dumps(ev, ensure_ascii=False))))
                else:
                    slim_su = {
                        k: su[k]
                        for k in ("conversation_id", "step_index", "state", "step_type", "title", "status")
                        if k in su
                    }
                    slim_su["compacted"] = True
                    compacted_entries.append((False, _redact_secrets_only(json.dumps({"event": "step_update", "step_update": slim_su}, ensure_ascii=False))))
                continue

        # 2. Pi --mode json / rpc 事件處理
        if ev_type in ("tool_execution_update", "message_update", "message_start") and len(stripped) > 2048:
            # 略過巨量串流中間碎片，保留後續完整事件
            continue
        if ev_type == "tool_execution_end" and len(stripped) > 2048:
            slim_te = {
                "type": "tool_execution_end",
                "toolCallId": ev.get("toolCallId"),
                "toolName": ev.get("toolName"),
                "isError": bool(ev.get("isError", False)),
                "compacted": True,
            }
            compacted_entries.append((False, _redact_secrets_only(json.dumps(slim_te, ensure_ascii=False))))
            continue
        if ev_type == "message_end":
            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            role = str(msg.get("role") or "").strip().lower()
            if role == "assistant":
                # 100% 完整保留 assistant 最終/中間回覆正文
                compacted_entries.append((True, _redact_secrets_only(json.dumps(ev, ensure_ascii=False))))
                continue
            if len(stripped) > 2048:
                slim_msg = {
                    "role": role,
                    "content": [{"type": "text", "text": "[大型工具輸出已壓縮]"}],
                    "isError": bool(msg.get("isError", False)),
                }
                compacted_entries.append((False, _redact_secrets_only(json.dumps({"type": "message_end", "message": slim_msg}, ensure_ascii=False))))
                continue
        if ev_type == "turn_end":
            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            role = str(msg.get("role") or "").strip().lower()
            if len(stripped) > 8192:
                # 保留完整 assistant message，僅精簡重複夾帶的巨量 toolResults
                slim_turn = {
                    "type": "turn_end",
                    "message": msg,
                    "toolResults": [],
                    "toolResultsCompacted": len(ev.get("toolResults") or []) if isinstance(ev.get("toolResults"), list) else 0,
                }
                compacted_entries.append((role == "assistant", _redact_secrets_only(json.dumps(slim_turn, ensure_ascii=False))))
                continue
            compacted_entries.append((role == "assistant", _redact_secrets_only(json.dumps(ev, ensure_ascii=False))))
            continue
        if ev_type == "agent_end" and len(stripped) > 8192:
            # agent_end 會重複打包整輪全部 messages（含 100KB+ toolResult），改為僅留最後一則 assistant 訊息
            msgs = ev.get("messages") if isinstance(ev.get("messages"), list) else []
            last_assistant = None
            for m in reversed(msgs):
                if isinstance(m, dict) and str(m.get("role") or "").strip().lower() == "assistant":
                    last_assistant = m
                    break
            slim_end = {
                "type": "agent_end",
                "messages": [last_assistant] if last_assistant is not None else [],
                "compacted": True,
            }
            compacted_entries.append((last_assistant is not None, _redact_secrets_only(json.dumps(slim_end, ensure_ascii=False))))
            continue

        compacted_entries.append((ev_type == "agent_settled", _redact_secrets_only(json.dumps(ev, ensure_ascii=False))))

    joined = "\n".join(line for _, line in compacted_entries)
    if len(joined) <= max_chars:
        return joined

    # 若壓縮後仍超過上限，優先保留所有關鍵回覆行（assistant / result / agent_settled），其餘由尾端補滿完整行
    selected_indices: set[int] = set()
    used_chars = 0
    for idx in range(len(compacted_entries) - 1, -1, -1):
        is_crit, line = compacted_entries[idx]
        if not is_crit:
            continue
        add_len = len(line) + (1 if selected_indices else 0)
        if used_chars + add_len <= max_chars or not selected_indices:
            selected_indices.add(idx)
            used_chars += add_len
    for idx in range(len(compacted_entries) - 1, -1, -1):
        if idx in selected_indices:
            continue
        _, line = compacted_entries[idx]
        add_len = len(line) + (1 if selected_indices else 0)
        if used_chars + add_len <= max_chars:
            selected_indices.add(idx)
            used_chars += add_len

    return "\n".join(compacted_entries[i][1] for i in sorted(selected_indices))


def summarize_command_error(prefix: str, proc: subprocess.CompletedProcess[str], *, max_chars: int = 320) -> str:
    """從 subprocess 輸出擷取已脫敏之精簡錯誤摘要，杜絕吞掉 stderr 造成誤判。"""
    raw = (proc.stderr or "").strip() or (proc.stdout or "").strip()
    if not raw:
        return f"{prefix}（exit_code={proc.returncode}）"
    cleaned = sanitize_log_text(raw, max_chars=1200)
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    snippet = " | ".join(lines[-3:]) if lines else cleaned.strip()
    if len(snippet) > max_chars:
        snippet = snippet[-max_chars:]
    low = snippet.lower()
    hint = ""
    if "permission denied" in low and ".env" in low:
        hint = "（宿主機 nyx-ops-bridge 缺少唯讀 .env 權限，請確認 systemd unit 已套用 AmbientCapabilities=CAP_DAC_READ_SEARCH）"
    return f"{prefix}：{snippet}{hint}"


def _parse_compose_files(raw_files: str, *, field_label: str = "compose_file") -> tuple[str, ...]:
    """驗證並拆解單一或逗號分隔之 compose 檔名（嚴禁路徑穿越）。"""
    text = (raw_files or "").strip()
    if not text:
        return ()
    result: list[str] = []
    for part in text.split(","):
        cfile = part.strip()
        if not cfile:
            continue
        if "/" in cfile or "\\" in cfile or ".." in cfile or "\x00" in cfile or "\n" in cfile or "\r" in cfile:
            raise ValueError(f"設定欄位 {field_label} 僅允許檔名，不可包含路徑穿越")
        result.append(cfile)
    return tuple(result)


def _resolve_default_state_file(
    cfg_file: Path | None,
    env: dict[str, str] | os._Environ[str],
) -> str:
    """決定可寫的 Ops Bridge 持久化狀態檔路徑（避免 /etc/nyx 唯讀導致 PermissionError）。"""
    state_dir = env.get("STATE_DIRECTORY", "").strip()
    if state_dir:
        # systemd StateDirectory 在 POSIX 以 ':' 分隔多個目錄（Windows 用 os.pathsep 避免誤切磁碟機代號）
        first_dir = state_dir.split(os.pathsep)[0].strip()
        if first_dir:
            return str(Path(first_dir) / "ops_bridge_state.json")
    if cfg_file is not None:
        parent = cfg_file.parent
        try:
            if parent.exists() and os.access(parent, os.W_OK):
                return str(parent / "ops_bridge_state.json")
        except OSError:
            pass
    xdg_state = env.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state) if xdg_state else (Path.home() / ".local" / "state")
    return str(base / "nyx" / "ops_bridge_state.json")

logger = logging.getLogger("nyx.ops_bridge")


# =============================================================================
# 統一錯誤階層（絕不洩漏 traceback 或金鑰）
# =============================================================================


class OpsBridgeError(Exception):
    """Ops Bridge 基礎結構化錯誤。"""

    status_code: int = HTTPStatus.INTERNAL_SERVER_ERROR
    error_code: str = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code
        self.extra: dict[str, Any] = dict(extra) if extra else {}

    def to_envelope(self) -> dict[str, Any]:
        err: dict[str, Any] = {"code": self.error_code, "message": self.message}
        err.update(self.extra)
        return {"error": err}


class UnauthorizedError(OpsBridgeError):
    status_code = HTTPStatus.UNAUTHORIZED
    error_code = "UNAUTHORIZED"


class BadRequestError(OpsBridgeError):
    status_code = HTTPStatus.BAD_REQUEST
    error_code = "INVALID_PAYLOAD"


class ForbiddenError(OpsBridgeError):
    status_code = HTTPStatus.FORBIDDEN
    error_code = "OPERATION_FORBIDDEN"


class NotFoundError(OpsBridgeError):
    status_code = HTTPStatus.NOT_FOUND
    error_code = "NOT_FOUND"


class ModuleDisabledError(OpsBridgeError):
    status_code = HTTPStatus.NOT_IMPLEMENTED
    error_code = "MODULE_DISABLED"


class CommandExecutionError(OpsBridgeError):
    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "DOCKER_COMMAND_FAILED"


class WolCooldownError(OpsBridgeError):
    status_code = HTTPStatus.TOO_MANY_REQUESTS
    error_code = "WOL_COOLDOWN_ACTIVE"

    def __init__(self, device_id: str, remaining_sec: int) -> None:
        rem = max(1, int(remaining_sec))
        super().__init__(
            f"裝置 {device_id} 處於喚醒冷卻中，請於 {rem} 秒後再試",
            extra={"cooldown_remaining_sec": rem},
        )
        self.cooldown_remaining_sec = rem


class WolSendError(OpsBridgeError):
    status_code = HTTPStatus.BAD_GATEWAY
    error_code = "WOL_SEND_FAILED"


class ContainerConflictError(OpsBridgeError):
    status_code = HTTPStatus.CONFLICT
    error_code = "CONTAINER_OPERATION_CONFLICT"


class CircuitBreakerOpenError(OpsBridgeError):
    status_code = HTTPStatus.TOO_MANY_REQUESTS
    error_code = "L1_CIRCUIT_BREAKER_OPEN"


# =============================================================================
# 設定與白名單模型
# =============================================================================


@dataclasses.dataclass(frozen=True)
class DockerServiceSpec:
    """單一白名單 Docker 容器規格。"""

    service_id: str
    container_name: str
    allow_stop: bool = True
    allow_restart: bool = True
    compose_dir: str = ""
    compose_service: str = ""
    compose_file: str = ""

    def __post_init__(self) -> None:
        cdir = (self.compose_dir or "").strip()
        if cdir:
            if "\x00" in cdir or "\n" in cdir or "\r" in cdir:
                raise ValueError(f"設定欄位 docker.services.{self.service_id}.compose_dir 包含非法控制字元")
            object.__setattr__(self, "compose_dir", cdir)
        else:
            object.__setattr__(self, "compose_dir", "")

        csvc = (self.compose_service or "").strip()
        if csvc:
            if not SAFE_ID_RE.match(csvc):
                raise ValueError(f"設定欄位 docker.services.{self.service_id}.compose_service 格式不合法")
            object.__setattr__(self, "compose_service", csvc)
        else:
            object.__setattr__(self, "compose_service", "")

        cfile = (self.compose_file or "").strip()
        if cfile:
            parsed_files = _parse_compose_files(
                cfile,
                field_label=f"docker.services.{self.service_id}.compose_file",
            )
            object.__setattr__(self, "compose_file", ",".join(parsed_files))
        else:
            object.__setattr__(self, "compose_file", "")


def normalize_mac(raw: str, *, device_id: str = "") -> str:
    """驗證並正規化 MAC 位址為大寫冒號分隔（AA:BB:CC:DD:EE:FF）。

    支援 `:` 或 `-` 分隔之 12 位十六進位字元；報錯時絕不輸出原始 MAC 值。
    """
    cleaned = (raw or "").strip()
    if not MAC_COLON_OR_DASH_RE.match(cleaned):
        prefix = f"wol.devices.{device_id}.mac" if device_id else "mac"
        raise ValueError(f"設定欄位 {prefix} 格式不合法（需為 6 組 2 位十六進位，以 ':' 或 '-' 分隔）")
    hex_digits = cleaned.replace(":", "").replace("-", "").upper()
    return ":".join(hex_digits[i : i + 2] for i in range(0, 12, 2))


def _validate_optional_ipv4(raw: str, *, device_id: str, field_name: str) -> str:
    """驗證選填 IPv4 位址格式；報錯時絕不輸出原始 IP 值。"""
    cleaned = (raw or "").strip()
    if not cleaned:
        return ""
    try:
        return str(ipaddress.IPv4Address(cleaned))
    except ValueError as exc:
        raise ValueError(f"設定欄位 wol.devices.{device_id}.{field_name} 必須為合法 IPv4 位址") from exc


def build_magic_packet(mac: str) -> bytes:
    """組裝標準 102 bytes WOL Magic Packet（6 個 0xFF + 16 次重複 6-byte MAC）。"""
    normalized = normalize_mac(mac)
    mac_bytes = bytes.fromhex(normalized.replace(":", ""))
    return b"\xff" * 6 + mac_bytes * 16


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclasses.dataclass(frozen=True)
class WolDeviceSpec:
    """單一白名單 WoL 喚醒裝置規格（所有區網拓撲欄位均設 repr=False 防外洩）。"""

    device_id: str
    display_name: str = ""
    mac: str = dataclasses.field(default="", repr=False)
    broadcast_ip: str = dataclasses.field(default="", repr=False)
    bind_ip: str = dataclasses.field(default="", repr=False)
    interface: str = dataclasses.field(default="", repr=False)
    port: int = DEFAULT_WOL_PORT
    repeat_count: int = DEFAULT_WOL_REPEAT_COUNT
    repeat_interval_ms: int = DEFAULT_WOL_REPEAT_INTERVAL_MS
    probe_host: str = dataclasses.field(default="", repr=False)
    probe_tcp_port: int | None = dataclasses.field(default=None, repr=False)
    probe_timeout_ms: int = DEFAULT_WOL_PROBE_TIMEOUT_MS
    cooldown_sec: int = DEFAULT_WOL_COOLDOWN_SEC

    def __post_init__(self) -> None:
        if not (self.display_name or "").strip():
            object.__setattr__(self, "display_name", self.device_id)
        if self.mac:
            object.__setattr__(self, "mac", normalize_mac(self.mac, device_id=self.device_id))
        if self.broadcast_ip:
            object.__setattr__(
                self,
                "broadcast_ip",
                _validate_optional_ipv4(self.broadcast_ip, device_id=self.device_id, field_name="broadcast_ip"),
            )
        if self.bind_ip:
            object.__setattr__(
                self,
                "bind_ip",
                _validate_optional_ipv4(self.bind_ip, device_id=self.device_id, field_name="bind_ip"),
            )
        port_val = int(self.port)
        if not (1 <= port_val <= 65535):
            raise ValueError(f"設定欄位 wol.devices.{self.device_id}.port 超出有效範圍（1~65535）")
        object.__setattr__(self, "port", port_val)
        object.__setattr__(self, "repeat_count", max(1, min(MAX_WOL_REPEAT_COUNT, int(self.repeat_count))))
        object.__setattr__(
            self,
            "repeat_interval_ms",
            max(0, min(MAX_WOL_REPEAT_INTERVAL_MS, int(self.repeat_interval_ms))),
        )
        if self.probe_tcp_port is not None:
            ptp = int(self.probe_tcp_port)
            if ptp <= 0:
                object.__setattr__(self, "probe_tcp_port", None)
            elif ptp > 65535:
                raise ValueError(f"設定欄位 wol.devices.{self.device_id}.probe_tcp_port 超出有效範圍（1~65535）")
            else:
                object.__setattr__(self, "probe_tcp_port", ptp)
        object.__setattr__(
            self,
            "probe_timeout_ms",
            max(100, min(MAX_WOL_PROBE_TIMEOUT_MS, int(self.probe_timeout_ms))),
        )
        object.__setattr__(
            self,
            "cooldown_sec",
            max(1, min(MAX_WOL_COOLDOWN_SEC, int(self.cooldown_sec))),
        )

    @property
    def probe_configured(self) -> bool:
        return bool((self.probe_host or "").strip() and self.probe_tcp_port is not None and self.probe_tcp_port > 0)


@dataclasses.dataclass(frozen=True)
class OpsBridgeConfig:
    """Ops Bridge 執行期設定。"""

    bind_host: str = DEFAULT_BIND_HOST
    port: int = DEFAULT_PORT
    token: str = dataclasses.field(default="", repr=False)
    docker_bin: str = DEFAULT_DOCKER_BIN
    docker_enabled: bool = True
    docker_services: dict[str, DockerServiceSpec] = dataclasses.field(default_factory=dict)
    docker_auto_discover: bool = False
    allowed_compose_roots: tuple[str, ...] = DEFAULT_ALLOWED_COMPOSE_ROOTS
    protected_containers: tuple[str, ...] = DEFAULT_PROTECTED_CONTAINERS
    state_file: str = ""
    wol_enabled: bool = False
    wol_cooldown_sec: int = DEFAULT_WOL_COOLDOWN_SEC
    wol_devices: dict[str, WolDeviceSpec] = dataclasses.field(default_factory=dict)
    lan_probe_enabled: bool = False
    lan_probe_targets: tuple[str, ...] = ()
    agent_exec_enabled: bool = True
    ops_pi_bin: str = DEFAULT_OPS_PI_BIN
    ops_pi_extension_path: str = DEFAULT_OPS_PI_EXTENSION_PATH
    agy_cli_bin: str = DEFAULT_AGY_CLI_BIN
    agy_model: str = ""
    agy_effort: str = ""
    nyx_ssot_root: str = ""
    skills_staging_dir: str = ""
    agent_allowed_cwds: tuple[str, ...] = ()
    host_health_enabled: bool = True
    host_health_zfs_pool: str = DEFAULT_HOST_HEALTH_ZFS_POOL
    host_health_cache_ttl_sec: float = DEFAULT_HOST_HEALTH_CACHE_TTL_SEC
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES

    def __post_init__(self) -> None:
        host = (self.bind_host or "").strip() or DEFAULT_BIND_HOST
        if host in FORBIDDEN_BIND_HOSTS:
            raise ValueError(
                f"OPS_BRIDGE_BIND_HOST 禁止設為 {host!r}，請改用 127.0.0.1 或 Docker 內部橋接介面 IP。"
            )
        object.__setattr__(self, "bind_host", host)
        if not (0 <= int(self.port) <= 65535):
            raise ValueError(f"OPS_BRIDGE_PORT 超出有效範圍：{self.port}")
        object.__setattr__(self, "port", int(self.port))
        object.__setattr__(self, "max_body_bytes", max(1024, int(self.max_body_bytes)))

    @classmethod
    def from_file_and_env(
        cls,
        config_path: Path | None = None,
        environ: dict[str, str] | os._Environ[str] | None = None,
    ) -> OpsBridgeConfig:
        """載入 JSON 白名單設定並覆蓋環境變數（Token 僅從環境變數讀取）。"""
        env = environ if environ is not None else os.environ
        raw_cfg: dict[str, Any] = {}
        cfg_file = config_path
        if cfg_file is None:
            env_path = env.get("OPS_BRIDGE_CONFIG", "").strip()
            if env_path:
                cfg_file = Path(env_path)
        if cfg_file is not None and cfg_file.exists():
            if os.name == "posix":
                try:
                    mode = stat.S_IMODE(cfg_file.stat().st_mode)
                    if mode not in (0o600, 0o640):
                        logger.warning(
                            "Ops Bridge 設定檔權限過寬（目前為 %03o），建議執行 chmod 600 以保護區網拓撲設定。",
                            mode,
                        )
                except OSError:
                    pass
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw_cfg = loaded

        bind_host = env.get("OPS_BRIDGE_BIND_HOST", "").strip() or str(
            raw_cfg.get("bind_host", DEFAULT_BIND_HOST)
        )
        raw_port = env.get("OPS_BRIDGE_PORT", "").strip() or str(raw_cfg.get("port", DEFAULT_PORT))
        port = int(raw_port)
        token = env.get("OPS_BRIDGE_TOKEN", "").strip()
        docker_bin = env.get("OPS_DOCKER_BIN", "").strip() or str(
            raw_cfg.get("docker_bin", DEFAULT_DOCKER_BIN)
        )

        # 解析 docker 白名單與可選自動探索設定
        docker_cfg = raw_cfg.get("docker") if isinstance(raw_cfg.get("docker"), dict) else {}
        docker_enabled = bool(docker_cfg.get("enabled", True))
        env_auto_discover = env.get("OPS_DOCKER_AUTO_DISCOVER", "").strip().lower()
        if env_auto_discover in ("1", "true", "yes", "on"):
            docker_auto_discover = True
        elif env_auto_discover in ("0", "false", "no", "off"):
            docker_auto_discover = False
        else:
            docker_auto_discover = bool(docker_cfg.get("auto_discover", False))

        env_roots = env.get("OPS_ALLOWED_COMPOSE_ROOTS", "").strip()
        if env_roots:
            allowed_compose_roots = tuple(
                item.strip() for item in env_roots.split(",") if item.strip()
            )
        elif isinstance(docker_cfg.get("allowed_compose_roots"), list):
            allowed_compose_roots = tuple(
                str(item).strip() for item in docker_cfg["allowed_compose_roots"] if str(item).strip()
            )
        else:
            allowed_compose_roots = DEFAULT_ALLOWED_COMPOSE_ROOTS

        docker_services: dict[str, DockerServiceSpec] = {}
        raw_services = docker_cfg.get("services")
        if isinstance(raw_services, dict):
            for sid, spec in raw_services.items():
                if not isinstance(spec, dict):
                    continue
                sid_clean = str(sid).strip()
                cname = str(spec.get("container_name", "")).strip()
                if sid_clean and cname and SAFE_ID_RE.match(sid_clean):
                    docker_services[sid_clean] = DockerServiceSpec(
                        service_id=sid_clean,
                        container_name=cname,
                        allow_stop=bool(spec.get("allow_stop", True)),
                        allow_restart=bool(spec.get("allow_restart", True)),
                        compose_dir=str(spec.get("compose_dir", "") or "").strip(),
                        compose_service=str(spec.get("compose_service", "") or "").strip(),
                        compose_file=str(spec.get("compose_file", "") or "").strip(),
                    )

        # 解析保護名單（預設 immich_postgres / immich_redis / nyx / portainer / sidestore-vpn）
        env_protected = env.get("OPS_PROTECTED_CONTAINERS", "").strip()
        if env_protected:
            protected_containers = tuple(
                item.strip() for item in env_protected.split(",") if item.strip()
            )
        elif isinstance(docker_cfg.get("protected_containers"), list):
            protected_containers = tuple(
                str(item).strip() for item in docker_cfg["protected_containers"] if str(item).strip()
            )
        else:
            protected_containers = DEFAULT_PROTECTED_CONTAINERS

        # 解析 wol 白名單設定（含 MAC 與網路欄位啟動期驗證，報錯絕不輸出原始值）
        wol_cfg = raw_cfg.get("wol") if isinstance(raw_cfg.get("wol"), dict) else {}
        wol_enabled = bool(wol_cfg.get("enabled", False))
        wol_cooldown_sec = max(
            1,
            min(MAX_WOL_COOLDOWN_SEC, int(wol_cfg.get("cooldown_sec", DEFAULT_WOL_COOLDOWN_SEC))),
        )
        wol_devices: dict[str, WolDeviceSpec] = {}
        raw_devices = wol_cfg.get("devices")
        if isinstance(raw_devices, dict):
            for did, dspec in raw_devices.items():
                if not isinstance(dspec, dict):
                    continue
                did_clean = str(did).strip()
                if not did_clean or not SAFE_ID_RE.match(did_clean):
                    raise ValueError("設定欄位 wol.devices 包含不合法的 device_id 格式")
                raw_mac = str(dspec.get("mac", "")).strip()
                if not raw_mac:
                    raise ValueError(f"設定欄位 wol.devices.{did_clean}.mac 不可為空")
                raw_probe_host = str(dspec.get("probe_host", "")).strip()
                raw_probe_port = dspec.get("probe_tcp_port")
                probe_tcp_port: int | None = None
                if raw_probe_port not in (None, ""):
                    probe_tcp_port = int(raw_probe_port)
                device_cooldown = int(dspec.get("cooldown_sec", wol_cooldown_sec))
                wol_devices[did_clean] = WolDeviceSpec(
                    device_id=did_clean,
                    display_name=str(dspec.get("display_name", "")).strip() or did_clean,
                    mac=raw_mac,
                    broadcast_ip=str(dspec.get("broadcast_ip", "")).strip(),
                    bind_ip=str(dspec.get("bind_ip", "")).strip(),
                    interface=str(dspec.get("interface", "")).strip(),
                    port=int(dspec.get("port", DEFAULT_WOL_PORT)),
                    repeat_count=int(dspec.get("repeat_count", DEFAULT_WOL_REPEAT_COUNT)),
                    repeat_interval_ms=int(dspec.get("repeat_interval_ms", DEFAULT_WOL_REPEAT_INTERVAL_MS)),
                    probe_host=raw_probe_host,
                    probe_tcp_port=probe_tcp_port,
                    probe_timeout_ms=int(dspec.get("probe_timeout_ms", DEFAULT_WOL_PROBE_TIMEOUT_MS)),
                    cooldown_sec=device_cooldown,
                )

        # 解析 lan_probe 預留設定
        lan_cfg = raw_cfg.get("lan_probe") if isinstance(raw_cfg.get("lan_probe"), dict) else {}
        lan_probe_enabled = bool(lan_cfg.get("enabled", False))
        raw_targets = lan_cfg.get("targets")
        lan_targets: tuple[str, ...] = ()
        if isinstance(raw_targets, dict):
            lan_targets = tuple(str(k).strip() for k in raw_targets.keys() if str(k).strip())
        elif isinstance(raw_targets, list):
            lan_targets = tuple(str(k).strip() for k in raw_targets if str(k).strip())

        # 解析 agent_exec（宿主機結構化雙引擎 ops-pi / agy 代跑設定）
        agent_cfg = raw_cfg.get("agent_exec") if isinstance(raw_cfg.get("agent_exec"), dict) else {}
        env_agent_enabled = env.get("OPS_AGENT_EXEC_ENABLED", "").strip().lower()
        if env_agent_enabled in ("1", "true", "yes", "on"):
            agent_exec_enabled = True
        elif env_agent_enabled in ("0", "false", "no", "off"):
            agent_exec_enabled = False
        else:
            agent_exec_enabled = bool(agent_cfg.get("enabled", True))

        ops_pi_bin = env.get("OPS_PI_BIN", "").strip() or str(
            agent_cfg.get("ops_pi_bin", DEFAULT_OPS_PI_BIN) or DEFAULT_OPS_PI_BIN
        ).strip()
        ops_pi_extension_path = env.get("OPS_PI_EXTENSION_PATH", "").strip() or str(
            agent_cfg.get("ops_pi_extension_path", DEFAULT_OPS_PI_EXTENSION_PATH) or DEFAULT_OPS_PI_EXTENSION_PATH
        ).strip()
        agy_cli_bin = env.get("AGY_CLI_BIN", "").strip() or str(
            agent_cfg.get("agy_cli_bin", DEFAULT_AGY_CLI_BIN) or DEFAULT_AGY_CLI_BIN
        ).strip()
        agy_model = env.get("AGY_CLI_MODEL", "").strip() or str(
            agent_cfg.get("agy_model", "") or ""
        ).strip()
        raw_effort = (
            env.get("AGY_CLI_EFFORT", "").strip()
            or str(agent_cfg.get("agy_effort", "") or "").strip()
        ).lower()
        agy_effort = raw_effort if raw_effort in AGENT_EXEC_AGY_EFFORTS else ""
        nyx_ssot_root = env.get("NYX_SSOT_ROOT", "").strip() or str(
            agent_cfg.get("nyx_ssot_root", "") or ""
        ).strip()
        skills_staging_dir = env.get("OPS_SKILLS_STAGING_DIR", "").strip() or str(
            agent_cfg.get("skills_staging_dir", "") or ""
        ).strip()

        env_agent_cwds = env.get("OPS_AGENT_ALLOWED_CWDS", "").strip()
        if env_agent_cwds:
            agent_allowed_cwds = tuple(item.strip() for item in env_agent_cwds.split(",") if item.strip())
        elif isinstance(agent_cfg.get("allowed_cwds"), list):
            agent_allowed_cwds = tuple(
                str(item).strip() for item in agent_cfg["allowed_cwds"] if str(item).strip()
            )
        else:
            agent_allowed_cwds = ()

        # 解析 host_health（宿主機唯讀健康快取：ZFS / Sanoid / systemd / smartd，絕不呼叫 smartctl）
        hh_cfg = raw_cfg.get("host_health") if isinstance(raw_cfg.get("host_health"), dict) else {}
        env_hh_enabled = env.get("OPS_HOST_HEALTH_ENABLED", "").strip().lower()
        if env_hh_enabled in ("1", "true", "yes", "on"):
            host_health_enabled = True
        elif env_hh_enabled in ("0", "false", "no", "off"):
            host_health_enabled = False
        else:
            host_health_enabled = bool(hh_cfg.get("enabled", True))
        host_health_zfs_pool = (
            env.get("OPS_HOST_HEALTH_ZFS_POOL", "").strip()
            or env.get("NYX_ZFS_POOL", "").strip()
            or str(hh_cfg.get("zfs_pool", DEFAULT_HOST_HEALTH_ZFS_POOL) or DEFAULT_HOST_HEALTH_ZFS_POOL).strip()
        )
        raw_hh_ttl = hh_cfg.get("cache_ttl_sec", DEFAULT_HOST_HEALTH_CACHE_TTL_SEC)
        try:
            host_health_cache_ttl_sec = max(0.0, min(3600.0, float(raw_hh_ttl)))
        except (TypeError, ValueError):
            host_health_cache_ttl_sec = DEFAULT_HOST_HEALTH_CACHE_TTL_SEC

        state_file = env.get("OPS_BRIDGE_STATE_FILE", "").strip() or str(
            raw_cfg.get("state_file", "") or ""
        ).strip()
        if not state_file:
            state_file = _resolve_default_state_file(cfg_file, env)

        return cls(
            bind_host=bind_host,
            port=port,
            token=token,
            docker_bin=docker_bin,
            docker_enabled=docker_enabled,
            docker_services=docker_services,
            docker_auto_discover=docker_auto_discover,
            allowed_compose_roots=allowed_compose_roots,
            protected_containers=protected_containers,
            state_file=state_file,
            wol_enabled=wol_enabled,
            wol_cooldown_sec=wol_cooldown_sec,
            wol_devices=wol_devices,
            lan_probe_enabled=lan_probe_enabled,
            lan_probe_targets=lan_targets,
            agent_exec_enabled=agent_exec_enabled,
            ops_pi_bin=ops_pi_bin,
            ops_pi_extension_path=ops_pi_extension_path,
            agy_cli_bin=agy_cli_bin,
            agy_model=agy_model,
            agy_effort=agy_effort,
            nyx_ssot_root=nyx_ssot_root,
            skills_staging_dir=skills_staging_dir,
            agent_allowed_cwds=agent_allowed_cwds,
            host_health_enabled=host_health_enabled,
            host_health_zfs_pool=host_health_zfs_pool,
            host_health_cache_ttl_sec=host_health_cache_ttl_sec,
        )


def verify_bearer_token(auth_header: str | None, expected_token: str) -> bool:
    """常數時間比對 Authorization: Bearer <token>（未設金鑰時 fail-closed）。"""
    if not expected_token or not auth_header:
        return False
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2:
        return False
    scheme, provided = parts[0], parts[1].strip()
    if scheme.lower() != "bearer" or not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected_token.encode("utf-8"))


# =============================================================================
# Docker 執行器介面（禁止 shell=True，易於測試替換）
# =============================================================================


class BaseDockerExecutor(Protocol):
    """Docker 容器控制底層介面。"""

    def inspect(self, container_name: str) -> dict[str, Any]: ...
    def start(self, container_name: str) -> None: ...
    def stop(self, container_name: str, timeout_sec: int) -> None: ...
    def restart(self, container_name: str, timeout_sec: int) -> None: ...


class SubprocessDockerExecutor:
    """使用 subprocess.run(shell=False) 呼叫本機 docker CLI。"""

    def __init__(self, docker_bin: str = DEFAULT_DOCKER_BIN) -> None:
        self._docker_bin = docker_bin

    def _run(
        self,
        args: list[str],
        *,
        timeout: float = 40.0,
        cwd: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [self._docker_bin, *args],
                cwd=cwd or None,
                capture_output=True,
                text=True,
                shell=False,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise CommandExecutionError("主機尚未安裝 docker CLI 或路徑不可用") from exc
        except subprocess.TimeoutExpired as exc:
            raise CommandExecutionError(f"執行 docker 指令逾時（{int(timeout)} 秒）") from exc
        except OSError as exc:
            raise CommandExecutionError(f"執行 docker 指令發生系統錯誤：{exc.__class__.__name__}") from exc

    def inspect(self, container_name: str) -> dict[str, Any]:
        proc = self._run(
            [
                "inspect",
                "--format",
                "{{json .State}}",
                container_name,
            ],
            timeout=10.0,
        )
        if proc.returncode != 0:
            stderr_low = (proc.stderr or "").lower()
            if "no such object" in stderr_low or "no such container" in stderr_low:
                return {"state": "not_found", "running": False, "started_at": None, "health": "none"}
            raise CommandExecutionError(summarize_command_error("查詢容器狀態失敗", proc))

        try:
            raw = json.loads((proc.stdout or "").strip() or "{}")
        except json.JSONDecodeError as exc:
            raise CommandExecutionError("解析容器狀態輸出失敗") from exc

        state = str(raw.get("Status") or "not_found").lower()
        if state not in VALID_DOCKER_STATES:
            state = "dead"
        running = bool(raw.get("Running", state == "running"))
        started_at = raw.get("StartedAt")
        if started_at in ("", "0001-01-01T00:00:00Z"):
            started_at = None
        health_obj = raw.get("Health")
        health = "none"
        if isinstance(health_obj, dict) and health_obj.get("Status"):
            health = str(health_obj["Status"]).lower()
        return {
            "state": state,
            "running": running,
            "started_at": started_at,
            "health": health,
        }

    def start(self, container_name: str) -> None:
        proc = self._run(["start", container_name], timeout=20.0)
        if proc.returncode != 0:
            raise CommandExecutionError(summarize_command_error("啟動容器失敗", proc))

    def stop(self, container_name: str, timeout_sec: int) -> None:
        proc = self._run(["stop", "-t", str(timeout_sec), container_name], timeout=timeout_sec + 15.0)
        if proc.returncode != 0:
            raise CommandExecutionError(summarize_command_error("停止容器失敗", proc))

    def restart(self, container_name: str, timeout_sec: int) -> None:
        proc = self._run(["restart", "-t", str(timeout_sec), container_name], timeout=timeout_sec + 25.0)
        if proc.returncode != 0:
            raise CommandExecutionError(summarize_command_error("重啟容器失敗", proc))

    def get_image_digest(self, container_name: str) -> str:
        proc = self._run(["inspect", "--format", "{{.Image}}", container_name], timeout=10.0)
        if proc.returncode != 0:
            raise CommandExecutionError(summarize_command_error("取得容器映像 Digest 失敗", proc))
        return (proc.stdout or "").strip()

    def get_image_ref(self, container_name: str) -> str:
        proc = self._run(["inspect", "--format", "{{.Config.Image}}", container_name], timeout=10.0)
        if proc.returncode != 0:
            return ""
        return (proc.stdout or "").strip()

    def get_compose_metadata(self, container_name: str) -> dict[str, str]:
        """從容器 Docker Compose Labels 自動擷取 working_dir / service / config_files。"""
        proc = self._run(["inspect", "--format", "{{json .Config.Labels}}", container_name], timeout=10.0)
        if proc.returncode != 0:
            return {}
        try:
            labels = json.loads((proc.stdout or "").strip() or "{}")
        except json.JSONDecodeError:
            return {}
        if not isinstance(labels, dict):
            return {}
        working_dir = str(labels.get("com.docker.compose.project.working_dir") or "").strip()
        service = str(labels.get("com.docker.compose.service") or "").strip()
        raw_cf = str(labels.get("com.docker.compose.project.config_files") or "").strip()
        compose_files: list[str] = []
        if working_dir and raw_cf:
            try:
                wd_resolved = Path(working_dir).expanduser().resolve()
                for item in raw_cf.split(","):
                    p_str = item.strip()
                    if not p_str:
                        continue
                    p_resolved = Path(p_str).expanduser().resolve()
                    if p_resolved.parent == wd_resolved and p_resolved.name:
                        compose_files.append(p_resolved.name)
            except OSError:
                compose_files = []
        return {
            "compose_dir": working_dir,
            "compose_service": service if SAFE_ID_RE.match(service) else "",
            "compose_file": ",".join(compose_files),
        }

    def list_containers_summary(self) -> list[dict[str, Any]]:
        """唯讀列出宿主機所有容器白名單狀態摘要（嚴禁輸出 Config.Env 或任何環境變數）。"""
        proc = self._run(["ps", "-a", "--format", "{{json .}}"], timeout=10.0)
        if proc.returncode != 0:
            raise CommandExecutionError(summarize_command_error("列出 Docker 容器總覽失敗", proc))
        items: list[dict[str, Any]] = []
        for line in (proc.stdout or "").splitlines():
            text = line.strip()
            if not text:
                continue
            try:
                row = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            name = str(row.get("Names") or "").strip().lstrip("/")
            if not name:
                continue
            state = str(row.get("State") or "").strip().lower()
            status_text = str(row.get("Status") or "").strip()
            low_status = status_text.lower()
            health = "none"
            if "(unhealthy)" in low_status:
                health = "unhealthy"
            elif "(healthy)" in low_status:
                health = "healthy"
            elif "(health: starting)" in low_status:
                health = "starting"
            items.append(
                {
                    "id": str(row.get("ID") or "").strip()[:12],
                    "name": name,
                    "image": str(row.get("Image") or "").strip(),
                    "state": state,
                    "status": status_text,
                    "health": health,
                    "running": state == "running",
                }
            )
        return items

    def list_containers(self) -> list[dict[str, str]]:
        """唯讀列出宿主機上所有容器名稱與基本中繼資料（供 auto_discover 模式使用）。"""
        try:
            summary = self.list_containers_summary()
        except CommandExecutionError:
            return []
        items: list[dict[str, str]] = []
        for row in summary:
            name = str(row.get("name") or "").strip()
            if not name or not SAFE_ID_RE.match(name):
                continue
            items.append(
                {
                    "name": name,
                    "state": str(row.get("state") or "").strip().lower(),
                    "image": str(row.get("image") or "").strip(),
                }
            )
        return items

    @staticmethod
    def _compose_prefix(compose_file: str = "") -> list[str]:
        cmd = ["compose"]
        for cfile in _parse_compose_files(compose_file):
            cmd.extend(["-f", cfile])
        return cmd

    def _ensure_compose_dir(self, compose_dir: str) -> str:
        resolved = Path(compose_dir).expanduser().resolve()
        if not resolved.is_dir():
            raise CommandExecutionError(f"找不到指定的 compose_dir 目錄：{compose_dir}")
        return str(resolved)

    def pull_and_recreate(
        self,
        container_name: str,
        image: str,
        *,
        start_after: bool = True,
        compose_dir: str = "",
        compose_service: str = "",
        compose_file: str = "",
    ) -> None:
        if compose_dir:
            cwd_str = self._ensure_compose_dir(compose_dir)
            base = self._compose_prefix(compose_file)
            if image:
                proc_pull = self._run(["pull", image], timeout=DEFAULT_DOCKER_PULL_TIMEOUT_SEC)
            else:
                pull_args = [*base, "pull"]
                if compose_service:
                    pull_args.append(compose_service)
                proc_pull = self._run(pull_args, timeout=DEFAULT_DOCKER_PULL_TIMEOUT_SEC, cwd=cwd_str)
            if proc_pull.returncode != 0:
                raise CommandExecutionError(summarize_command_error("拉取新映像失敗", proc_pull))
            if start_after:
                up_args = [*base, "up", "-d"]
                if compose_service:
                    up_args.extend(["--no-deps", compose_service])
                proc_up = self._run(up_args, timeout=DEFAULT_DOCKER_COMPOSE_UP_TIMEOUT_SEC, cwd=cwd_str)
                if proc_up.returncode != 0:
                    raise CommandExecutionError(
                        summarize_command_error("執行 docker compose up -d 重建容器失敗", proc_up)
                    )
            return

        if image:
            proc_pull = self._run(["pull", image], timeout=DEFAULT_DOCKER_PULL_TIMEOUT_SEC)
            if proc_pull.returncode != 0:
                raise CommandExecutionError(summarize_command_error("拉取新映像失敗", proc_pull))
        if start_after:
            self.restart(container_name, DEFAULT_STOP_TIMEOUT_SEC)

    def logs(self, container_name: str, *, tail: int = 100) -> str:
        """唯讀擷取容器近期日誌（已自動脫敏）。"""
        clamped = max(1, min(500, int(tail)))
        proc = self._run(["logs", "--tail", str(clamped), container_name], timeout=15.0)
        if proc.returncode != 0:
            raise CommandExecutionError(summarize_command_error("取得容器日誌失敗", proc))
        combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
        return sanitize_log_text(combined)

    def stats(self, container_name: str) -> dict[str, Any]:
        """唯讀擷取單容器即時資源佔用快照（CPU / RAM / PIDs）。"""
        proc = self._run(
            ["stats", "--no-stream", "--format", "{{json .}}", container_name],
            timeout=15.0,
        )
        if proc.returncode != 0:
            raise CommandExecutionError(summarize_command_error("取得容器資源統計失敗", proc))
        line = (proc.stdout or "").strip().splitlines()
        if not line:
            return {}
        try:
            raw = json.loads(line[0])
        except json.JSONDecodeError as exc:
            raise CommandExecutionError("解析容器資源統計失敗") from exc
        if not isinstance(raw, dict):
            return {}
        return {
            "cpu_percent": str(raw.get("CPUPerc") or "0.00%"),
            "mem_usage": str(raw.get("MemUsage") or ""),
            "mem_percent": str(raw.get("MemPerc") or "0.00%"),
            "net_io": str(raw.get("NetIO") or ""),
            "block_io": str(raw.get("BlockIO") or ""),
            "pids": str(raw.get("PIDs") or "0"),
        }

    def rollback_to_digest(
        self,
        container_name: str,
        old_digest: str,
        *,
        start_after: bool = True,
        image_ref: str = "",
        compose_dir: str = "",
        compose_service: str = "",
        compose_file: str = "",
    ) -> None:
        if not old_digest:
            raise CommandExecutionError("缺少舊映像 Digest，無法執行 Rollback")
        if compose_dir:
            cwd_str = self._ensure_compose_dir(compose_dir)
            if image_ref:
                proc_tag = self._run(["tag", old_digest, image_ref], timeout=20.0)
                if proc_tag.returncode != 0:
                    raise CommandExecutionError(
                        summarize_command_error("Rollback 重新標記舊映像 Digest 失敗", proc_tag)
                    )
            if start_after:
                base = self._compose_prefix(compose_file)
                up_args = [*base, "up", "-d", "--no-build", "--pull", "never"]
                if compose_service:
                    up_args.extend(["--no-deps", compose_service])
                proc_up = self._run(up_args, timeout=DEFAULT_DOCKER_COMPOSE_UP_TIMEOUT_SEC, cwd=cwd_str)
                if proc_up.returncode != 0:
                    # 相容不支援 --pull never 的舊版 docker compose CLI
                    stderr_low = (proc_up.stderr or "").lower()
                    if "unknown flag" in stderr_low and "--pull" in stderr_low:
                        fallback_args = [*base, "up", "-d", "--no-build"]
                        if compose_service:
                            fallback_args.extend(["--no-deps", compose_service])
                        proc_up = self._run(
                            fallback_args,
                            timeout=DEFAULT_DOCKER_COMPOSE_UP_TIMEOUT_SEC,
                            cwd=cwd_str,
                        )
                    if proc_up.returncode != 0:
                        raise CommandExecutionError(
                            summarize_command_error("Rollback 執行 docker compose up -d 失敗", proc_up)
                        )
            return

        if start_after:
            self.restart(container_name, DEFAULT_STOP_TIMEOUT_SEC)


# =============================================================================
# Capability Registry 與各模組 Router
# =============================================================================

RouteHandler = Callable[[str, dict[str, str], dict[str, Any]], tuple[int, dict[str, Any]]]


class CapabilityRegistry:
    """模組化能力註冊表，集中管理 /health 能力回報與路由派發。"""

    def __init__(self) -> None:
        self._routes: list[tuple[str, re.Pattern[str], RouteHandler]] = []
        self._capability_providers: dict[str, Callable[[], dict[str, Any]]] = {}

    def register_capability(self, name: str, provider: Callable[[], dict[str, Any]]) -> None:
        self._capability_providers[name] = provider

    def register_route(self, method: str, pattern: str, handler: RouteHandler) -> None:
        self._routes.append((method.upper(), re.compile(pattern), handler))

    def get_capabilities(self) -> dict[str, Any]:
        return {name: fn() for name, fn in self._capability_providers.items()}

    def dispatch(
        self,
        method: str,
        path: str,
        body: dict[str, Any],
        *,
        raw_path: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        method_up = method.upper()
        handler_path = raw_path if raw_path is not None else path
        for route_method, regex, handler in self._routes:
            if route_method != method_up:
                continue
            match = regex.match(path)
            if match:
                return handler(handler_path, match.groupdict(), body)
        raise NotFoundError(f"找不到端點：{method_up} {path}", error_code="ENDPOINT_NOT_FOUND")


class DockerModule:
    """模組一：白名單 Docker 容器生命週期與維運控制。

    內建防呆與護欄：
    1. Per-Container 非阻塞互斥鎖（Mutex）：維運更新／重啟期間若前端點擊電源開關，直接回傳 409 Conflict。
    2. 期望狀態標記（desired_state / manual_stopped）：手動關閉時標記 manual_stopped=True，
       自動巡檢（L1 auto_heal）與更新（L2 update）不得擅自開機；手動開啟後恢復 running。
    3. L1 自動重啟＋30 分鐘 2 次熔斷。
    4. L2 更新強制人工核准＋60 秒 Healthcheck 失敗自動以舊 Digest Rollback。
    5. OPS_PROTECTED_CONTAINERS 保護名單防誤操。
    """

    def __init__(
        self,
        config: OpsBridgeConfig,
        executor: BaseDockerExecutor,
        *,
        clock: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        wall_clock: Callable[[], float] | None = None,
        no_healthcheck_observe_sec: float = DEFAULT_L2_NO_HEALTHCHECK_OBSERVE_SEC,
    ) -> None:
        self._config = config
        self._executor = executor
        self._clock: Callable[[], float] = clock or time.monotonic
        self._wall_clock: Callable[[], float] = wall_clock or time.time
        self._sleep: Callable[[float], None] = sleep_fn or time.sleep
        self._no_healthcheck_observe_sec = max(0.0, float(no_healthcheck_observe_sec))
        self._state_path: Path | None = Path(config.state_file) if config.state_file else None
        self._locks_guard = threading.Lock()
        self._service_locks: dict[str, threading.Lock] = {}
        # 期望狀態標記：service_id -> {"desired_state": "running"|"stopped", "manual_stopped": bool}
        self._desired_states: dict[str, dict[str, Any]] = {}
        # L1 熔斷視窗：service_id -> [wall-clock epoch timestamps]
        self._l1_restart_history: dict[str, list[float]] = {}
        self._load_persisted_state()

    def _load_persisted_state(self) -> None:
        """從持久化 JSON 載入 manual_stopped 與 L1 熔斷歷史（重啟不遺失）。"""
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        ds = raw.get("desired_states")
        if isinstance(ds, dict):
            for sid, item in ds.items():
                if isinstance(item, dict):
                    self._desired_states[str(sid)] = {
                        "desired_state": str(item.get("desired_state") or "running"),
                        "manual_stopped": bool(item.get("manual_stopped", False)),
                    }
        hist = raw.get("l1_restart_history")
        if isinstance(hist, dict):
            for sid, ts_list in hist.items():
                if isinstance(ts_list, list):
                    self._l1_restart_history[str(sid)] = [
                        float(t) for t in ts_list if isinstance(t, (int, float))
                    ]

    def _save_persisted_state_locked(self) -> None:
        """原子寫入狀態檔（須於 _locks_guard 或呼叫方同步保護下呼叫）。"""
        if self._state_path is None:
            return
        payload = {
            "desired_states": self._desired_states,
            "l1_restart_history": self._l1_restart_history,
            "updated_at": _utc_now_iso(),
        }
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".ops_state_",
                suffix=".tmp",
                dir=str(self._state_path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fp:
                    json.dump(payload, fp, ensure_ascii=False, indent=2)
                os.replace(tmp_name, self._state_path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            logger.warning("寫入 Ops Bridge 狀態檔失敗：%s", exc.__class__.__name__)

    def _get_lock(self, service_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._service_locks.get(service_id)
            if lock is None:
                lock = threading.Lock()
                self._service_locks[service_id] = lock
            return lock

    def _acquire_mutex_or_409(self, service_id: str) -> threading.Lock:
        """非阻塞取得單容器互斥鎖，若已有維運或電源操作進行中則直接回傳 409 Conflict。"""
        lock = self._get_lock(service_id)
        if not lock.acquire(blocking=False):
            raise ContainerConflictError(
                f"容器 {service_id} 正在執行其他電源或維運操作，請稍後再試（409 Conflict）"
            )
        return lock

    def _get_desired(self, service_id: str) -> dict[str, Any]:
        with self._locks_guard:
            st = self._desired_states.get(service_id)
            if st is None:
                return {"desired_state": "running", "manual_stopped": False}
            return dict(st)

    def _set_desired(self, service_id: str, *, desired_state: str, manual_stopped: bool) -> None:
        with self._locks_guard:
            self._desired_states[service_id] = {
                "desired_state": desired_state,
                "manual_stopped": manual_stopped,
            }
            self._save_persisted_state_locked()

    def _is_protected(self, spec: DockerServiceSpec) -> bool:
        protected = set(self._config.protected_containers)
        return spec.container_name in protected or spec.service_id in protected

    def _is_allowed_compose_dir(self, compose_dir: str) -> bool:
        """驗證自動偵測之 compose_dir 落在白名單根目錄內（Fail-Closed）。"""
        cleaned = (compose_dir or "").strip()
        if not cleaned or not self._config.allowed_compose_roots:
            return False
        try:
            target = Path(cleaned).expanduser().resolve()
        except OSError:
            return False
        for root in self._config.allowed_compose_roots:
            try:
                root_path = Path(root).expanduser().resolve()
            except OSError:
                continue
            if target == root_path or target.is_relative_to(root_path):
                return True
        return False

    def _resolve_compose_context(self, spec: DockerServiceSpec) -> tuple[str, str, str]:
        """解析容器更新所需的 (compose_dir, compose_service, compose_file)。

        優先沿用設定檔顯式值；若缺漏則自動由容器 Docker Compose Labels 探索，
        並強制驗證落在 allowed_compose_roots 白名單目錄內。
        """
        cdir = spec.compose_dir
        csvc = spec.compose_service
        cfile = spec.compose_file
        get_meta = getattr(self._executor, "get_compose_metadata", None)
        if not callable(get_meta):
            return cdir, csvc, cfile

        # 僅在 compose_dir 缺漏，或 compose_service / compose_file 缺漏時才呼叫 docker inspect Labels
        if cdir and csvc and cfile:
            return cdir, csvc, cfile

        meta = get_meta(spec.container_name)
        if not isinstance(meta, dict):
            return cdir, csvc, cfile

        meta_dir = str(meta.get("compose_dir") or "").strip()
        meta_svc = str(meta.get("compose_service") or "").strip()
        meta_file = str(meta.get("compose_file") or "").strip()

        if cdir:
            try:
                same_dir = bool(
                    meta_dir
                    and Path(cdir).expanduser().resolve() == Path(meta_dir).expanduser().resolve()
                )
            except OSError:
                same_dir = False
            if same_dir:
                if not csvc and meta_svc:
                    csvc = meta_svc
                if not cfile and meta_file:
                    cfile = meta_file
            return cdir, csvc, cfile

        if meta_dir:
            if self._is_allowed_compose_dir(meta_dir):
                return meta_dir, (csvc or meta_svc), (cfile or meta_file)
            logger.warning(
                "容器 %s 自動偵測到的 compose_dir（%s）不在 allowed_compose_roots 白名單內，已略過",
                spec.service_id,
                meta_dir,
            )
        return "", csvc, cfile

    def _require_service(self, service_id: str) -> DockerServiceSpec:
        if not self._config.docker_enabled:
            raise ModuleDisabledError("docker 模組目前未啟用")
        if not SAFE_ID_RE.match(service_id):
            raise NotFoundError(
                f"白名單中找不到服務代號：{service_id}",
                error_code="SERVICE_NOT_FOUND",
            )
        static_spec = self._config.docker_services.get(service_id)
        if static_spec is not None:
            return static_spec

        # 支援 auto_discover 模式：若容器已透過別名納管則復用同一 spec（維持單一互斥鎖與 manual_stopped）
        if self._config.docker_auto_discover:
            for existing in self._config.docker_services.values():
                if existing.container_name == service_id:
                    return existing
            info = self._executor.inspect(service_id)
            if info.get("state") != "not_found":
                is_prot = service_id in set(self._config.protected_containers)
                return DockerServiceSpec(
                    service_id=service_id,
                    container_name=service_id,
                    allow_stop=not is_prot,
                    allow_restart=not is_prot,
                )

        raise NotFoundError(
            f"白名單中找不到服務代號：{service_id}",
            error_code="SERVICE_NOT_FOUND",
        )

    @staticmethod
    def _parse_timeout(body: dict[str, Any]) -> int:
        raw = body.get("timeout_sec", DEFAULT_STOP_TIMEOUT_SEC)
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            raise BadRequestError("timeout_sec 必須為數字")
        val = int(raw)
        if val < 1 or val > MAX_STOP_TIMEOUT_SEC:
            raise BadRequestError(f"timeout_sec 必須介於 1 至 {MAX_STOP_TIMEOUT_SEC} 秒之間")
        return val

    def capability_summary(self) -> dict[str, Any]:
        if not self._config.docker_enabled:
            return {"enabled": False, "services": []}
        services = set(self._config.docker_services.keys())
        mapped_containers = {s.container_name for s in self._config.docker_services.values()}
        if self._config.docker_auto_discover:
            list_fn = getattr(self._executor, "list_containers", None)
            if callable(list_fn):
                try:
                    for item in list_fn() or []:
                        cname = str(item.get("name") or "").strip() if isinstance(item, dict) else ""
                        if cname and SAFE_ID_RE.match(cname) and cname not in mapped_containers:
                            services.add(cname)
                except Exception:
                    pass
        summary: dict[str, Any] = {
            "enabled": True,
            "services": sorted(services),
        }
        if self._config.docker_auto_discover:
            summary["auto_discover"] = True
        return summary

    def handle_status(self, _path: str, params: dict[str, str], _body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        spec = self._require_service(params["service_id"])
        info = self._executor.inspect(spec.container_name)
        desired = self._get_desired(spec.service_id)
        return HTTPStatus.OK, {
            "service_id": spec.service_id,
            "state": info["state"],
            "running": bool(info["running"]),
            "started_at": info.get("started_at"),
            "health": info.get("health", "none"),
            "desired_state": desired["desired_state"],
            "manual_stopped": desired["manual_stopped"],
            "protected": self._is_protected(spec),
        }

    def handle_start(self, _path: str, params: dict[str, str], _body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        spec = self._require_service(params["service_id"])
        lock = self._acquire_mutex_or_409(spec.service_id)
        try:
            before = self._executor.inspect(spec.container_name)
            if before["state"] == "not_found":
                raise NotFoundError(
                    f"宿主機找不到白名單對應容器（service_id={spec.service_id}）",
                    error_code="CONTAINER_NOT_FOUND",
                )
            if not before["running"]:
                self._executor.start(spec.container_name)
            self._set_desired(spec.service_id, desired_state="running", manual_stopped=False)
            after = self._executor.inspect(spec.container_name)
        finally:
            lock.release()
        return HTTPStatus.OK, {
            "service_id": spec.service_id,
            "action": "start",
            "state": after["state"],
            "running": bool(after["running"]),
            "started_at": after.get("started_at"),
            "health": after.get("health", "none"),
            "desired_state": "running",
            "manual_stopped": False,
        }

    def handle_stop(self, _path: str, params: dict[str, str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        spec = self._require_service(params["service_id"])
        if not spec.allow_stop:
            raise ForbiddenError(f"服務 {spec.service_id} 不允許停止操作")
        timeout_sec = self._parse_timeout(body)
        manual = bool(body.get("manual", True))
        lock = self._acquire_mutex_or_409(spec.service_id)
        try:
            before = self._executor.inspect(spec.container_name)
            if before["state"] == "not_found":
                raise NotFoundError(
                    f"宿主機找不到白名單對應容器（service_id={spec.service_id}）",
                    error_code="CONTAINER_NOT_FOUND",
                )
            if before["running"]:
                self._executor.stop(spec.container_name, timeout_sec)
            self._set_desired(spec.service_id, desired_state="stopped", manual_stopped=manual)
            after = self._executor.inspect(spec.container_name)
        finally:
            lock.release()
        return HTTPStatus.OK, {
            "service_id": spec.service_id,
            "action": "stop",
            "state": after["state"],
            "running": bool(after["running"]),
            "started_at": after.get("started_at"),
            "health": after.get("health", "none"),
            "desired_state": "stopped",
            "manual_stopped": manual,
        }

    def handle_restart(self, _path: str, params: dict[str, str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        spec = self._require_service(params["service_id"])
        if not spec.allow_restart:
            raise ForbiddenError(f"服務 {spec.service_id} 不允許重啟操作")
        timeout_sec = self._parse_timeout(body)
        lock = self._acquire_mutex_or_409(spec.service_id)
        try:
            before = self._executor.inspect(spec.container_name)
            if before["state"] == "not_found":
                raise NotFoundError(
                    f"宿主機找不到白名單對應容器（service_id={spec.service_id}）",
                    error_code="CONTAINER_NOT_FOUND",
                )
            self._executor.restart(spec.container_name, timeout_sec)
            self._set_desired(spec.service_id, desired_state="running", manual_stopped=False)
            after = self._executor.inspect(spec.container_name)
        finally:
            lock.release()
        return HTTPStatus.OK, {
            "service_id": spec.service_id,
            "action": "restart",
            "state": after["state"],
            "running": bool(after["running"]),
            "started_at": after.get("started_at"),
            "health": after.get("health", "none"),
            "desired_state": "running",
            "manual_stopped": False,
        }

    def handle_auto_heal(self, _path: str, params: dict[str, str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """L1 自動巡檢重啟：遵守 manual_stopped 防呆與 30 分鐘 2 次熔斷護欄。"""
        spec = self._require_service(params["service_id"])
        if self._is_protected(spec):
            raise ForbiddenError(
                f"容器 {spec.service_id} 位於受保護名單，禁止自動維運操作",
                error_code="PROTECTED_CONTAINER",
            )
        desired = self._get_desired(spec.service_id)
        if desired["manual_stopped"]:
            raise ContainerConflictError(
                f"容器 {spec.service_id} 已被手動關閉（manual_stopped=true），L1 自動巡檢不得自動重啟",
                error_code="MANUAL_STOPPED_GUARD",
            )
        timeout_sec = self._parse_timeout(body)
        lock = self._acquire_mutex_or_409(spec.service_id)
        try:
            now = self._wall_clock() if self._state_path is not None else self._clock()
            with self._locks_guard:
                hist = [
                    ts
                    for ts in self._l1_restart_history.get(spec.service_id, [])
                    if (now - ts) < DEFAULT_L1_WINDOW_SEC
                ]
                if len(hist) >= DEFAULT_L1_MAX_RESTARTS:
                    self._l1_restart_history[spec.service_id] = hist
                    self._save_persisted_state_locked()
                    raise CircuitBreakerOpenError(
                        f"容器 {spec.service_id} 於 30 分鐘內已觸發 {DEFAULT_L1_MAX_RESTARTS} 次自動重啟，L1 熔斷器已開啟，請人工介入"
                    )
                hist.append(now)
                self._l1_restart_history[spec.service_id] = hist
                self._save_persisted_state_locked()
            self._executor.restart(spec.container_name, timeout_sec)
            after = self._executor.inspect(spec.container_name)
        finally:
            lock.release()
        return HTTPStatus.OK, {
            "service_id": spec.service_id,
            "action": "auto_heal",
            "state": after["state"],
            "running": bool(after["running"]),
            "l1_restarts_in_window": len(hist),
            "l1_max_restarts": DEFAULT_L1_MAX_RESTARTS,
        }

    def handle_update(self, _path: str, params: dict[str, str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """L2 容器更新：強制人工核准＋保護名單檢查＋60 秒 Healthcheck 失敗自動舊 Digest Rollback。"""
        spec = self._require_service(params["service_id"])
        if self._is_protected(spec):
            raise ForbiddenError(
                f"容器 {spec.service_id} 位於受保護名單，禁止自動更新",
                error_code="PROTECTED_CONTAINER",
            )
        if not bool(body.get("approved", False)):
            raise ForbiddenError(
                f"容器 {spec.service_id} 的 L2 更新必須經人工核准（approved=true）",
                error_code="UPDATE_APPROVAL_REQUIRED",
            )
        allow_restart_fallback = bool(body.get("allow_restart_fallback", False))
        compose_dir, compose_service, compose_file = self._resolve_compose_context(spec)
        if (
            not compose_dir
            and isinstance(self._executor, SubprocessDockerExecutor)
            and not allow_restart_fallback
        ):
            raise BadRequestError(
                f"服務 {spec.service_id} 無法解析有效的 compose_dir（未設定且容器無白名單內的 Compose Label），拒絕以 docker restart 假裝換新映像",
                error_code="COMPOSE_DIR_REQUIRED",
            )
        target_image = str(body.get("image") or "").strip()
        health_timeout_sec = max(
            1,
            min(DEFAULT_L2_HEALTH_TIMEOUT_SEC, int(body.get("health_timeout_sec", DEFAULT_L2_HEALTH_TIMEOUT_SEC))),
        )
        poll_interval_sec = max(0.01, min(5.0, float(body.get("poll_interval_sec", 2.0))))
        desired = self._get_desired(spec.service_id)
        start_after = not bool(desired["manual_stopped"])

        lock = self._acquire_mutex_or_409(spec.service_id)
        try:
            get_digest = getattr(self._executor, "get_image_digest", None)
            get_image_ref = getattr(self._executor, "get_image_ref", None)
            pull_recreate = getattr(self._executor, "pull_and_recreate", None)
            rollback_fn = getattr(self._executor, "rollback_to_digest", None)
            old_digest = get_digest(spec.container_name) if callable(get_digest) else ""
            old_image_ref = get_image_ref(spec.container_name) if callable(get_image_ref) else ""
            recreate_mode = "compose_up" if compose_dir else "restart_fallback"

            if callable(pull_recreate):
                if compose_dir:
                    pull_recreate(
                        spec.container_name,
                        target_image,
                        start_after=start_after,
                        compose_dir=compose_dir,
                        compose_service=compose_service,
                        compose_file=compose_file,
                    )
                else:
                    pull_recreate(spec.container_name, target_image, start_after=start_after)
            elif start_after:
                self._executor.restart(spec.container_name, DEFAULT_STOP_TIMEOUT_SEC)

            if not start_after:
                # manual_stopped=true 時收到更新亦不得擅自開機
                after = self._executor.inspect(spec.container_name)
                return HTTPStatus.OK, {
                    "service_id": spec.service_id,
                    "action": "update",
                    "updated": True,
                    "rolled_back": False,
                    "old_digest": old_digest,
                    "new_digest": old_digest,
                    "digest_changed": False,
                    "compose_dir": compose_dir,
                    "recreate_mode": recreate_mode,
                    "manual_stopped": True,
                    "state": after["state"],
                    "running": bool(after["running"]),
                }

            # 60 秒 Healthcheck 觀察窗（無 HEALTHCHECK 時強制穩定觀察期防剛啟動秒崩誤判）
            start_ts = self._clock()
            deadline = start_ts + float(health_timeout_sec)
            observe_sec = min(float(health_timeout_sec), self._no_healthcheck_observe_sec)
            healthy = False
            last_info = self._executor.inspect(spec.container_name)
            while True:
                last_info = self._executor.inspect(spec.container_name)
                h_state = str(last_info.get("health") or "none").lower()
                if last_info.get("running") and h_state == "healthy":
                    healthy = True
                    break
                if last_info.get("running") and h_state == "none":
                    if (self._clock() - start_ts) >= observe_sec:
                        healthy = True
                        break
                if self._clock() >= deadline:
                    if last_info.get("running") and h_state == "none":
                        healthy = True
                    break
                self._sleep(poll_interval_sec)

            if not healthy:
                if callable(rollback_fn) and old_digest:
                    if compose_dir:
                        rollback_fn(
                            spec.container_name,
                            old_digest,
                            start_after=True,
                            image_ref=old_image_ref or target_image,
                            compose_dir=compose_dir,
                            compose_service=compose_service,
                            compose_file=compose_file,
                        )
                    else:
                        rollback_fn(spec.container_name, old_digest, start_after=True)
                after_rb = self._executor.inspect(spec.container_name)
                return HTTPStatus.OK, {
                    "service_id": spec.service_id,
                    "action": "update",
                    "updated": False,
                    "rolled_back": True,
                    "old_digest": old_digest,
                    "new_digest": old_digest,
                    "digest_changed": False,
                    "compose_dir": compose_dir,
                    "recreate_mode": recreate_mode,
                    "reason": "Healthcheck 逾時失敗，已自動以舊 Digest Rollback",
                    "state": after_rb["state"],
                    "running": bool(after_rb["running"]),
                }

            new_digest = get_digest(spec.container_name) if callable(get_digest) else ""
            digest_changed = bool(old_digest and new_digest and new_digest != old_digest)
            return HTTPStatus.OK, {
                "service_id": spec.service_id,
                "action": "update",
                "updated": True,
                "rolled_back": False,
                "old_digest": old_digest,
                "new_digest": new_digest,
                "digest_changed": digest_changed,
                "compose_dir": compose_dir,
                "recreate_mode": recreate_mode,
                "state": last_info["state"],
                "running": bool(last_info["running"]),
                "health": last_info.get("health", "none"),
            }
        finally:
            lock.release()

    def handle_logs(self, raw_path: str, params: dict[str, str], _body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """L0 唯讀：擷取白名單容器已脫敏日誌（供維運診斷與效能排查）。"""
        spec = self._require_service(params["service_id"])
        qs = parse_qs(urlparse(raw_path).query)
        raw_tail = (qs.get("tail") or ["100"])[-1]
        try:
            tail = max(1, min(500, int(raw_tail)))
        except ValueError:
            tail = 100
        logs_fn = getattr(self._executor, "logs", None)
        if not callable(logs_fn):
            raise ModuleDisabledError("目前 Docker 執行器未實作日誌擷取功能")
        text = sanitize_log_text(str(logs_fn(spec.container_name, tail=tail) or ""))
        return HTTPStatus.OK, {
            "service_id": spec.service_id,
            "tail": tail,
            "logs": text,
        }

    def handle_stats(self, _path: str, params: dict[str, str], _body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """L0 唯讀：擷取白名單容器即時資源佔用快照。"""
        spec = self._require_service(params["service_id"])
        stats_fn = getattr(self._executor, "stats", None)
        if not callable(stats_fn):
            raise ModuleDisabledError("目前 Docker 執行器未實作資源統計功能")
        stats_data = stats_fn(spec.container_name) or {}
        return HTTPStatus.OK, {
            "service_id": spec.service_id,
            "stats": stats_data,
        }

    def handle_list_containers(
        self, _path: str, _params: dict[str, str], _body: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        """L0 唯讀：列出宿主機所有容器白名單狀態摘要（取代 nyx-docker-proxy，絕不輸出 Config.Env）。"""
        if not self._config.docker_enabled:
            raise ModuleDisabledError("docker 模組目前未啟用")
        list_summary_fn = getattr(self._executor, "list_containers_summary", None)
        list_basic_fn = getattr(self._executor, "list_containers", None)
        if callable(list_summary_fn):
            raw_items = list_summary_fn() or []
        elif callable(list_basic_fn):
            raw_items = list_basic_fn() or []
        else:
            raise ModuleDisabledError("目前 Docker 執行器未實作容器清單查詢功能")

        safe_containers: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip().lstrip("/")
            if not name:
                continue
            state = str(item.get("state") or "").strip().lower()
            status_text = str(item.get("status") or state).strip()
            health = str(item.get("health") or "none").strip().lower()
            if health not in ("healthy", "unhealthy", "starting", "none"):
                health = "none"
            safe_containers.append(
                {
                    "id": str(item.get("id") or "").strip()[:12],
                    "name": name,
                    "image": str(item.get("image") or "").strip(),
                    "state": state,
                    "status": status_text,
                    "health": health,
                    "running": bool(item.get("running", state == "running")),
                }
            )

        running_cnt = sum(1 for c in safe_containers if c["state"] == "running")
        exited_cnt = sum(1 for c in safe_containers if c["state"] == "exited")
        restarting_cnt = sum(1 for c in safe_containers if c["state"] == "restarting")
        unhealthy_cnt = sum(1 for c in safe_containers if c["health"] == "unhealthy")
        return HTTPStatus.OK, {
            "containers": safe_containers,
            "summary": {
                "total": len(safe_containers),
                "running": running_cnt,
                "exited": exited_cnt,
                "restarting": restarting_cnt,
                "unhealthy": unhealthy_cnt,
            },
        }

    def register(self, registry: CapabilityRegistry) -> None:
        registry.register_capability("docker", self.capability_summary)
        for prefix in ("/v1/docker", "/ops/docker"):
            registry.register_route("GET", rf"^{prefix}/containers$", self.handle_list_containers)
            registry.register_route("GET", rf"^{prefix}/(?P<service_id>[^/]+)/status$", self.handle_status)
            registry.register_route("GET", rf"^{prefix}/(?P<service_id>[^/]+)/logs$", self.handle_logs)
            registry.register_route("GET", rf"^{prefix}/(?P<service_id>[^/]+)/stats$", self.handle_stats)
            registry.register_route("POST", rf"^{prefix}/(?P<service_id>[^/]+)/start$", self.handle_start)
            registry.register_route("POST", rf"^{prefix}/(?P<service_id>[^/]+)/stop$", self.handle_stop)
            registry.register_route("POST", rf"^{prefix}/(?P<service_id>[^/]+)/restart$", self.handle_restart)
            registry.register_route("POST", rf"^{prefix}/(?P<service_id>[^/]+)/auto-heal$", self.handle_auto_heal)
            registry.register_route("POST", rf"^{prefix}/(?P<service_id>[^/]+)/update$", self.handle_update)


class BaseWolExecutor(Protocol):
    """WoL 喚醒與 TCP 在線探測底層介面（便於測試注入與零網路依賴驗證）。"""

    def send_magic_packet(self, spec: WolDeviceSpec) -> None: ...
    def probe_tcp(self, spec: WolDeviceSpec) -> str: ...


class SocketWolExecutor:
    """純 Python 標準庫 UDP Magic Packet 發送與非阻塞 TCP 握手探測器（免 root / 免 CAP_NET_RAW）。"""

    def send_magic_packet(self, spec: WolDeviceSpec) -> None:
        packet = build_magic_packet(spec.mac)
        target_ip = spec.broadcast_ip or "255.255.255.255"
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                if spec.bind_ip:
                    # 綁定實體網卡 IPv4，免 root/CAP_NET_RAW 即可強制從對應實體網卡發包，避開 Docker/VPN 虛擬網卡
                    sock.bind((spec.bind_ip, 0))
                for idx in range(spec.repeat_count):
                    sock.sendto(packet, (target_ip, spec.port))
                    if idx + 1 < spec.repeat_count and spec.repeat_interval_ms > 0:
                        time.sleep(spec.repeat_interval_ms / 1000.0)
        except OSError as exc:
            # 隱私零外洩防線：絕不記錄或拋出 str(exc)、MAC、IP 或 Port
            logger.warning(
                "WOL 封包發送失敗：device_id=%s, error=%s, errno=%s",
                spec.device_id,
                type(exc).__name__,
                getattr(exc, "errno", None),
            )
            raise WolSendError(f"裝置 {spec.device_id} 喚醒封包發送失敗") from exc

    def probe_tcp(self, spec: WolDeviceSpec) -> str:
        """以短逾時 TCP 握手探測目標服務在線狀態（免 ICMP / 免 root）。

        狀態判定原則：
        - 未設定 probe_host 或 probe_tcp_port：回傳 "unknown"（仍允許盲喚醒）。
        - TCP 三向握手成功：立即關閉連線並回傳 "online"。
        - 逾時、ConnectionRefusedError 或其他 OSError：統一回傳 "offline"
          （採嚴格服務就緒判定以維持穩定，且絕不將底層網路細節外洩至回應或日誌）。
        """
        if not spec.probe_configured or spec.probe_tcp_port is None:
            return "unknown"
        timeout_sec = spec.probe_timeout_ms / 1000.0
        try:
            with socket.create_connection((spec.probe_host, spec.probe_tcp_port), timeout=timeout_sec):
                return "online"
        except OSError:
            return "offline"


@dataclasses.dataclass
class _WolProbeCacheEntry:
    state: str
    checked_at: str
    checked_monotonic: float


class WolAndNetworkModule:
    """模組二：純控制面內網 WoL 喚醒、TCP 在線探測與 LAN 探測預留骨架。

    所有狀態（冷卻計時、最後喚醒時間、短效探測快取）僅存於記憶體，重啟即清空。
    """

    def __init__(
        self,
        config: OpsBridgeConfig,
        *,
        executor: BaseWolExecutor | None = None,
        probe_cache_ttl_sec: float = DEFAULT_WOL_PROBE_CACHE_TTL_SEC,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._config = config
        self._executor: BaseWolExecutor = executor or SocketWolExecutor()
        self._probe_cache_ttl_sec = max(0.0, float(probe_cache_ttl_sec))
        self._clock: Callable[[], float] = clock or time.monotonic

        self._guard = threading.Lock()
        self._device_locks: dict[str, threading.Lock] = {}
        self._last_wake_monotonic: dict[str, float] = {}
        self._last_wake_at: dict[str, str] = {}
        self._probe_cache: dict[str, _WolProbeCacheEntry] = {}

    def _get_lock(self, device_id: str) -> threading.Lock:
        with self._guard:
            lock = self._device_locks.get(device_id)
            if lock is None:
                lock = threading.Lock()
                self._device_locks[device_id] = lock
            return lock

    def _cooldown_remaining_sec(self, spec: WolDeviceSpec, now_mono: float) -> int:
        last_mono = self._last_wake_monotonic.get(spec.device_id)
        if last_mono is None:
            return 0
        elapsed = now_mono - last_mono
        remaining = spec.cooldown_sec - elapsed
        if remaining <= 0:
            return 0
        return int(math.ceil(remaining))

    def wol_capability_summary(self) -> dict[str, Any]:
        return {
            "enabled": self._config.wol_enabled,
            "devices": sorted(self._config.wol_devices.keys()) if self._config.wol_enabled else [],
        }

    def lan_probe_capability_summary(self) -> dict[str, Any]:
        return {
            "enabled": self._config.lan_probe_enabled,
            "targets": list(self._config.lan_probe_targets) if self._config.lan_probe_enabled else [],
        }

    def _require_wol_enabled(self) -> None:
        if not self._config.wol_enabled:
            raise ModuleDisabledError("wol 模組目前未啟用")

    def _require_wol_device(self, device_id: str) -> WolDeviceSpec:
        self._require_wol_enabled()
        if not SAFE_ID_RE.match(device_id) or device_id not in self._config.wol_devices:
            raise NotFoundError(
                f"白名單中找不到裝置代號：{device_id}",
                error_code="DEVICE_NOT_FOUND",
            )
        return self._config.wol_devices[device_id]

    @staticmethod
    def _is_force_query(raw_path: str) -> bool:
        qs = parse_qs(urlparse(raw_path).query)
        vals = qs.get("force")
        if not vals:
            return False
        return vals[-1].strip().lower() in {"1", "true", "yes", "on"}

    def handle_wol_devices(
        self,
        _path: str,
        _params: dict[str, str],
        _body: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        self._require_wol_enabled()
        devices = []
        for did in sorted(self._config.wol_devices.keys()):
            spec = self._config.wol_devices[did]
            devices.append(
                {
                    "device_id": spec.device_id,
                    "display_name": spec.display_name,
                    "probe_configured": spec.probe_configured,
                    "cooldown_sec": spec.cooldown_sec,
                }
            )
        return HTTPStatus.OK, {
            "enabled": True,
            "devices": devices,
        }

    def handle_wol_status(
        self,
        raw_path: str,
        params: dict[str, str],
        _body: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        spec = self._require_wol_device(params["device_id"])
        force = self._is_force_query(raw_path)

        with self._get_lock(spec.device_id):
            now_mono = self._clock()
            cached = self._probe_cache.get(spec.device_id)
            if (
                not force
                and cached is not None
                and self._probe_cache_ttl_sec > 0
                and (now_mono - cached.checked_monotonic) < self._probe_cache_ttl_sec
            ):
                state = cached.state
                checked_at = cached.checked_at
            else:
                state = self._executor.probe_tcp(spec)
                checked_at = _utc_now_iso()
                self._probe_cache[spec.device_id] = _WolProbeCacheEntry(
                    state=state,
                    checked_at=checked_at,
                    checked_monotonic=self._clock(),
                )
            cooldown_rem = self._cooldown_remaining_sec(spec, self._clock())
            last_wake_at = self._last_wake_at.get(spec.device_id)

        return HTTPStatus.OK, {
            "device_id": spec.device_id,
            "display_name": spec.display_name,
            "state": state,
            "checked_at": checked_at,
            "last_wake_at": last_wake_at,
            "cooldown_remaining_sec": cooldown_rem,
        }

    def handle_wol_wake(
        self,
        _path: str,
        params: dict[str, str],
        _body: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        spec = self._require_wol_device(params["device_id"])

        with self._get_lock(spec.device_id):
            now_mono = self._clock()
            remaining = self._cooldown_remaining_sec(spec, now_mono)
            if remaining > 0:
                raise WolCooldownError(spec.device_id, remaining)

            self._executor.send_magic_packet(spec)
            sent_at = _utc_now_iso()
            self._last_wake_monotonic[spec.device_id] = self._clock()
            self._last_wake_at[spec.device_id] = sent_at
            self._probe_cache.pop(spec.device_id, None)

        logger.info("已發送 WOL 喚醒封包：device_id=%s", spec.device_id)
        return HTTPStatus.OK, {
            "device_id": spec.device_id,
            "accepted": True,
            "sent_at": sent_at,
            "cooldown_sec": spec.cooldown_sec,
        }

    def register(self, registry: CapabilityRegistry) -> None:
        registry.register_capability("wol", self.wol_capability_summary)
        registry.register_capability("lan_probe", self.lan_probe_capability_summary)
        for prefix in ("/v1/wol", "/ops/wol"):
            registry.register_route("GET", rf"^{prefix}/devices$", self.handle_wol_devices)
            registry.register_route("POST", rf"^{prefix}/(?P<device_id>[^/]+)/wake$", self.handle_wol_wake)
            registry.register_route("GET", rf"^{prefix}/(?P<device_id>[^/]+)/status$", self.handle_wol_status)


# =============================================================================
# 宿主機結構化雙引擎代跑模組（ops-pi / agy，受白名單 cwd 與唯讀／提案模式限制）
# =============================================================================


class BaseAgentExecutor(Protocol):
    """宿主機結構化雙引擎（ops-pi / agy）執行抽象介面（便於單元測試替換）。"""

    def execute(
        self,
        *,
        engine: str,
        prompt: str,
        cwd: str,
        timeout_sec: float,
        pi_mode: str | None = None,
        agy_profile: str | None = None,
        agy_model: str | None = None,
        agy_effort: str | None = None,
        skill_path: str | None = None,
    ) -> dict[str, Any]: ...


class SubprocessAgentExecutor:
    """純標準庫子行程執行器：在宿主機以固定結構化參數代跑 `ops-pi` 或 `agy`（禁止 shell=True）。"""

    def __init__(
        self,
        *,
        ops_pi_bin: str = DEFAULT_OPS_PI_BIN,
        ops_pi_extension_path: str = DEFAULT_OPS_PI_EXTENSION_PATH,
        agy_cli_bin: str = DEFAULT_AGY_CLI_BIN,
        agy_model: str = "",
        agy_effort: str = "",
        nyx_ssot_root: str = "",
        skills_staging_dir: str = "",
    ) -> None:
        self._ops_pi_bin = (ops_pi_bin or DEFAULT_OPS_PI_BIN).strip()
        self._ops_pi_extension_path = (ops_pi_extension_path or "").strip()
        self._agy_cli_bin = (agy_cli_bin or DEFAULT_AGY_CLI_BIN).strip()
        self._agy_model = (agy_model or "").strip()
        self._agy_effort = (agy_effort or "").strip().lower()
        self._nyx_ssot_root = (nyx_ssot_root or "").strip()
        self._skills_staging_dir = (skills_staging_dir or "").strip()

    def _resolve_safe_staging_dir(self) -> Path | None:
        """驗證並解析可附加給 AGY 的 `staging/` 寫入目錄（嚴格禁止任何 `published` 路徑）。"""
        raw = self._skills_staging_dir
        if not raw:
            return None
        if "\x00" in raw or "\n" in raw or "\r" in raw or ".." in Path(raw).parts:
            raise ForbiddenError("skills_staging_dir 包含非法控制字元或路徑穿越")
        resolved = Path(raw).expanduser().resolve()
        lowered_parts = tuple(p.lower() for p in resolved.parts)
        if "published" in lowered_parts:
            raise ForbiddenError("安全紅線：禁止將 published 目錄加入 AGY 的 --add-dir 寫入範圍")
        if resolved.name.lower() != "staging":
            raise ForbiddenError("安全紅線：AGY --add-dir 僅允許放行 staging 目錄")
        if not resolved.is_dir():
            return None
        return resolved

    def _resolve_ssot_root(self) -> Path:
        if self._nyx_ssot_root:
            return Path(self._nyx_ssot_root).resolve()
        return Path(__file__).resolve().parents[2]

    def _inject_ssot_prefix_if_needed(self, prompt: str, skill_path: str | None) -> str:
        """若 prompt 尚未帶入 SSOT 規範路徑，依宿主機 Nyx 安裝根目錄檢查檔案實際存在後才前置注入。"""
        if "[必讀規範]" in prompt:
            return prompt
        root = self._resolve_ssot_root()
        sections: list[str] = []
        agents_file = root / "AGENTS.md"
        if agents_file.is_file():
            sections.append(f"[必讀規範] 請嚴格遵守專案根目錄規範檔：{agents_file.as_posix()}")
        if skill_path and ".." not in skill_path and "\x00" not in skill_path:
            try:
                candidate = (root / skill_path.lstrip("/")).resolve()
                if candidate.is_relative_to(root) and candidate.is_file():
                    sections.append(
                        f"[按需載入 SOP] 本任務請主動讀取並遵循技能手冊：{skill_path}（絕對路徑：{candidate.as_posix()}），並依手冊指定 JSON 格式結案。"
                    )
            except OSError:
                pass
        if not sections:
            return prompt
        return "\n\n".join(sections) + "\n\n" + prompt

    def _resolve_extension_path(self) -> Path | None:
        if not self._ops_pi_extension_path:
            return None
        raw = Path(self._ops_pi_extension_path)
        if raw.is_absolute():
            return raw if raw.is_file() else None
        # 先相對於專案根目錄（deploy/nas/ops_bridge.py 上兩層），再退回目前工作目錄
        repo_candidate = (Path(__file__).resolve().parents[2] / raw).resolve()
        if repo_candidate.is_file():
            return repo_candidate
        cwd_candidate = (Path.cwd() / raw).resolve()
        if cwd_candidate.is_file():
            return cwd_candidate
        return None

    def build_command(
        self,
        *,
        engine: str,
        prompt: str,
        pi_mode: str | None = None,
        agy_profile: str | None = None,
        agy_model: str | None = None,
        agy_effort: str | None = None,
        timeout_sec: float = DEFAULT_AGENT_EXEC_TIMEOUT_SEC,
    ) -> tuple[list[str], str | None]:
        """依引擎與受控模式組裝固定參數清單與可選 stdin 內容。"""
        if engine == "pi":
            use_mode = pi_mode or "json"
            if use_mode not in AGENT_EXEC_PI_MODES:
                raise BadRequestError(f"不支援的 ops-pi 模式：{use_mode}")
            cmd = [self._ops_pi_bin, "--offline", "--no-session"]
            ext_path = self._resolve_extension_path()
            if ext_path is not None:
                cmd.extend(["--extension", str(ext_path)])
            if use_mode == "rpc":
                cmd.extend(["--mode", "rpc"])
                stdin_text = json.dumps({"type": "prompt", "message": prompt}, ensure_ascii=False) + "\n"
                return cmd, stdin_text
            cmd.extend(["-p", "--mode", "json", prompt])
            return cmd, None

        if engine == "agy":
            use_profile = agy_profile or "proposal_diff"
            if use_profile not in AGENT_EXEC_AGY_PROFILE_FLAGS:
                raise ForbiddenError(
                    f"不允許的 AGY CLI 執行模式：{use_profile}（僅開放 readonly_diag 與 proposal_diff）"
                )
            clamped_timeout = max(10, int(timeout_sec))
            eff_model = (agy_model if agy_model is not None else self._agy_model).strip()
            eff_effort = (agy_effort if agy_effort is not None else self._agy_effort).strip().lower()
            if eff_model and eff_effort and any(eff_model.lower().endswith(f"-{lv}") for lv in AGENT_EXEC_AGY_EFFORTS):
                eff_effort = ""
            cmd = [
                self._agy_cli_bin,
                *AGENT_EXEC_AGY_PROFILE_FLAGS[use_profile],
            ]
            if eff_model:
                cmd.extend(["--model", eff_model])
            if eff_effort and eff_effort in AGENT_EXEC_AGY_EFFORTS:
                cmd.extend(["--effort", eff_effort])
            staging_dir = self._resolve_safe_staging_dir()
            if staging_dir is not None:
                cmd.extend(["--add-dir", str(staging_dir)])
            cmd.extend(
                [
                    "--output-format",
                    "stream-json",
                    "--print-timeout",
                    f"{clamped_timeout}s",
                    f"-p={prompt}",
                ]
            )
            return cmd, None

        raise BadRequestError(f"不支援的引擎：{engine}")

    def execute(
        self,
        *,
        engine: str,
        prompt: str,
        cwd: str,
        timeout_sec: float,
        pi_mode: str | None = None,
        agy_profile: str | None = None,
        agy_model: str | None = None,
        agy_effort: str | None = None,
        skill_path: str | None = None,
    ) -> dict[str, Any]:
        effective_prompt = self._inject_ssot_prefix_if_needed(prompt, skill_path)
        cmd, stdin_text = self.build_command(
            engine=engine,
            prompt=effective_prompt,
            pi_mode=pi_mode,
            agy_profile=agy_profile,
            agy_model=agy_model,
            agy_effort=agy_effort,
            timeout_sec=timeout_sec,
        )
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                input=stdin_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                check=False,
            )
            rc = int(proc.returncode)
            stdout = compact_structured_agent_output(proc.stdout or "", max_chars=DEFAULT_AGENT_EXEC_MAX_OUTPUT_CHARS)
            stderr = sanitize_log_text(proc.stderr or "", max_chars=DEFAULT_LOGS_MAX_CHARS)
        except FileNotFoundError as exc:
            rc = 127
            stdout = ""
            stderr = sanitize_log_text(f"宿主機找不到執行檔：{cmd[0]}（{exc}）", max_chars=1200)
        except subprocess.TimeoutExpired:
            rc = 124
            stdout = ""
            stderr = f"宿主機執行 {engine} 逾時（>{timeout_sec:g}s）"

        return {
            "ok": rc == 0,
            "engine": engine,
            "cwd": cwd,
            "exit_code": rc,
            "stdout": stdout,
            "stderr": stderr,
            "mode": pi_mode if engine == "pi" else agy_profile,
        }


class AgentExecModule:
    """宿主機受控雙引擎執行模組（POST /v1/agent/exec），僅開放白名單 cwd 與結構化參數。"""

    def __init__(
        self,
        config: OpsBridgeConfig,
        executor: BaseAgentExecutor | None = None,
    ) -> None:
        self._config = config
        self._executor: BaseAgentExecutor = executor or SubprocessAgentExecutor(
            ops_pi_bin=config.ops_pi_bin,
            ops_pi_extension_path=config.ops_pi_extension_path,
            agy_cli_bin=config.agy_cli_bin,
            agy_model=config.agy_model,
            agy_effort=config.agy_effort,
            nyx_ssot_root=config.nyx_ssot_root,
            skills_staging_dir=config.skills_staging_dir,
        )

    def _effective_allowed_cwds(self) -> tuple[str, ...]:
        return self._config.agent_allowed_cwds or self._config.allowed_compose_roots

    def _validate_cwd(self, raw_cwd: str) -> str:
        text = (raw_cwd or "").strip()
        if not text or "\x00" in text or "\n" in text or "\r" in text:
            raise BadRequestError("cwd 不可為空或包含控制字元")
        roots = self._effective_allowed_cwds()
        if not roots:
            raise ForbiddenError("宿主機未設定任何允許執行的白名單工作目錄")
        try:
            target = Path(text).resolve()
        except OSError as exc:
            raise BadRequestError("cwd 路徑格式無效") from exc
        allowed = False
        for root in roots:
            try:
                root_resolved = Path(root).resolve()
                if target == root_resolved or target.is_relative_to(root_resolved):
                    allowed = True
                    break
            except OSError:
                continue
        if not allowed:
            raise ForbiddenError("cwd 不在宿主機白名單工作目錄內，已拒絕執行")
        if not target.is_dir():
            raise BadRequestError("指定的 cwd 目錄不存在")
        return str(target)

    def capability_summary(self) -> dict[str, Any]:
        return {
            "enabled": self._config.agent_exec_enabled,
            "engines": ["pi", "agy"] if self._config.agent_exec_enabled else [],
            "agy_profiles": sorted(AGENT_EXEC_AGY_PROFILE_FLAGS.keys()),
            "pi_modes": sorted(AGENT_EXEC_PI_MODES),
            "allowed_cwds_count": len(self._effective_allowed_cwds()),
        }

    def handle_agent_exec(
        self,
        _path: str,
        _params: dict[str, str],
        body: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        """執行結構化 ops-pi / agy 任務（禁止任意指令與非白名單參數）。"""
        if not self._config.agent_exec_enabled:
            raise ModuleDisabledError("agent_exec 模組目前未啟用")

        raw_engine = str(body.get("engine") or "").strip().lower()
        if raw_engine == "ops-pi":
            raw_engine = "pi"
        if raw_engine not in ("pi", "agy"):
            raise BadRequestError("engine 僅支援 pi（ops-pi）或 agy")

        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            raise BadRequestError("prompt 不可為空白")
        if len(prompt) > DEFAULT_AGENT_EXEC_MAX_PROMPT_CHARS:
            raise BadRequestError(f"prompt 長度不可超過 {DEFAULT_AGENT_EXEC_MAX_PROMPT_CHARS} 字元")

        resolved_cwd = self._validate_cwd(str(body.get("cwd") or ""))

        raw_timeout = body.get("timeout_sec", DEFAULT_AGENT_EXEC_TIMEOUT_SEC)
        if not isinstance(raw_timeout, (int, float)) or isinstance(raw_timeout, bool):
            raise BadRequestError("timeout_sec 必須為數字")
        timeout_sec = max(10.0, min(MAX_AGENT_EXEC_TIMEOUT_SEC, float(raw_timeout)))

        pi_mode: str | None = None
        agy_profile: str | None = None
        agy_model: str | None = None
        agy_effort: str | None = None
        if raw_engine == "pi":
            pi_mode = str(body.get("pi_mode") or "json").strip().lower()
            if pi_mode not in AGENT_EXEC_PI_MODES:
                raise BadRequestError("pi_mode 僅支援 rpc 或 json")
        else:
            agy_profile = str(body.get("agy_profile") or "proposal_diff").strip().lower()
            if agy_profile not in AGENT_EXEC_AGY_PROFILE_FLAGS:
                raise ForbiddenError(
                    "agy_profile 僅允許結構化唯讀／提案模式（readonly_diag、proposal_diff）"
                )
            raw_model = str(body.get("agy_model") or "").strip()
            if raw_model:
                if not SAFE_MODEL_ID_RE.match(raw_model):
                    raise BadRequestError("agy_model 格式無效")
                agy_model = raw_model
            raw_eff = str(body.get("agy_effort") or "").strip().lower()
            if raw_eff:
                if raw_eff not in AGENT_EXEC_AGY_EFFORTS:
                    raise BadRequestError("agy_effort 僅支援 none|low|medium|high|xhigh|max")
                agy_effort = raw_eff

        raw_skill = str(body.get("skill_path") or "").strip() or None
        if raw_skill and (".." in raw_skill or "\x00" in raw_skill or "\n" in raw_skill):
            raise BadRequestError("skill_path 包含非法字元")

        result = self._executor.execute(
            engine=raw_engine,
            prompt=prompt,
            cwd=resolved_cwd,
            timeout_sec=timeout_sec,
            pi_mode=pi_mode,
            agy_profile=agy_profile,
            agy_model=agy_model,
            agy_effort=agy_effort,
            skill_path=raw_skill,
        )
        return HTTPStatus.OK, result

    def register(self, registry: CapabilityRegistry) -> None:
        registry.register_capability("agent_exec", self.capability_summary)
        for prefix in ("/v1/agent", "/ops/agent"):
            registry.register_route("POST", rf"^{prefix}/exec$", self.handle_agent_exec)


# =============================================================================
# 宿主機唯讀健康快取模組（整合原 nyx-host-health.timer，絕不呼叫 smartctl）
# =============================================================================


class BaseHostHealthCollector(Protocol):
    """宿主機健康快照收集器抽象介面（便於單元測試注入）。"""

    def collect(self, *, zfs_pool: str) -> dict[str, Any]: ...


class SubprocessHostHealthCollector:
    """純標準庫宿主機唯讀健康收集器（ZFS / Sanoid / systemd / smartd 日誌；絕不呼叫 smartctl）。"""

    @staticmethod
    def _run_cmd(cmd: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
                check=False,
            )
            return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
        except (OSError, subprocess.TimeoutExpired):
            return 1, "", ""

    def _collect_zfs(self, pool: str) -> dict[str, Any]:
        rc, out, _ = self._run_cmd(["zpool", "status", pool])
        if rc != 0 or not out:
            return {"pool": pool, "state": "UNAVAILABLE", "vdevs": [], "last_scrub": "", "errors": ""}
        state = "UNKNOWN"
        last_scrub = ""
        errors_line = ""
        vdevs: list[dict[str, Any]] = []
        in_config = False
        for line in out.splitlines():
            stripped = line.strip()
            if stripped.startswith("state:"):
                state = stripped.split(":", 1)[1].strip()
            elif stripped.startswith("scan:"):
                last_scrub = stripped.split(":", 1)[1].strip()
            elif stripped.startswith("errors:"):
                errors_line = stripped.split(":", 1)[1].strip()
                in_config = False
            elif stripped.startswith("NAME") and "CKSUM" in stripped:
                in_config = True
            elif in_config and stripped:
                parts = stripped.split()
                if len(parts) >= 5 and parts[2].isdigit() and parts[3].isdigit() and parts[4].isdigit():
                    vdevs.append(
                        {
                            "name": parts[0],
                            "state": parts[1],
                            "read": int(parts[2]),
                            "write": int(parts[3]),
                            "cksum": int(parts[4]),
                        }
                    )
        return {
            "pool": pool,
            "state": state,
            "last_scrub": last_scrub,
            "errors": errors_line,
            "vdevs": vdevs,
        }

    def _collect_sanoid(self) -> dict[str, Any]:
        rc, out, _ = self._run_cmd(
            ["zfs", "list", "-H", "-p", "-t", "snapshot", "-o", "name,creation", "-s", "creation"],
            timeout=8.0,
        )
        if rc != 0:
            return {"total_snapshots": 0, "datasets": []}
        total = 0
        latest_by_ds: dict[str, tuple[str, int]] = {}
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 2 or "@" not in parts[0]:
                continue
            total += 1
            ds_name, snap_name = parts[0].split("@", 1)
            try:
                ts_epoch = int(parts[1])
            except ValueError:
                continue
            prev = latest_by_ds.get(ds_name)
            if prev is None or ts_epoch >= prev[1]:
                latest_by_ds[ds_name] = (snap_name, ts_epoch)
        datasets_report: list[dict[str, Any]] = []
        for ds in HOST_HEALTH_MONITORED_DATASETS:
            entry = latest_by_ds.get(ds)
            if entry is None:
                datasets_report.append({"dataset": ds, "latest_snapshot": None, "latest_created_at": None})
            else:
                snap_name, ts_epoch = entry
                iso_ts = datetime.fromtimestamp(ts_epoch, tz=UTC).isoformat()
                datasets_report.append(
                    {
                        "dataset": ds,
                        "latest_snapshot": snap_name,
                        "latest_created_at": iso_ts,
                    }
                )
        return {"total_snapshots": total, "datasets": datasets_report}

    def _collect_services_and_smartd(self) -> tuple[dict[str, str], list[str], bool]:
        services: dict[str, str] = {}
        for unit in HOST_HEALTH_MONITORED_UNITS:
            _, out, _ = self._run_cmd(["systemctl", "is-active", unit])
            services[unit] = out or "unknown"

        # 僅唯讀查詢 smartd 系統日誌，絕不呼叫 smartctl（100% 尊重 -n standby 不喚醒休眠硬碟）
        rc, journal, err = self._run_cmd(
            [
                "journalctl",
                "-u",
                "smartd",
                "--since",
                "24 hours ago",
                "-p",
                "warning",
                "--no-pager",
                "-n",
                "10",
                "-o",
                "short-iso",
            ]
        )
        warnings: list[str] = []
        err_low = err.lower()
        journal_accessible = rc == 0 and "permission denied" not in err_low and "insufficient permissions" not in err_low
        if journal_accessible and journal:
            for line in journal.splitlines():
                clean = line.strip()
                if clean and not clean.startswith("-- No entries --"):
                    clean = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<redacted-email>", clean)
                    warnings.append(clean[:200])
        return services, warnings, journal_accessible

    def collect(self, *, zfs_pool: str = DEFAULT_HOST_HEALTH_ZFS_POOL) -> dict[str, Any]:
        now_iso = datetime.now(UTC).isoformat()
        zfs = self._collect_zfs(zfs_pool)
        sanoid = self._collect_sanoid()
        services, smartd_warnings, journal_accessible = self._collect_services_and_smartd()
        return {
            "generated_at": now_iso,
            "zfs": zfs,
            "sanoid": sanoid,
            "services": services,
            "smartd_warnings": smartd_warnings,
            "smartd_journal_accessible": journal_accessible,
        }


class HostHealthModule:
    """模組四：宿主機唯讀健康快取（GET /v1/host/health，取代 nyx-host-health.timer）。"""

    def __init__(
        self,
        config: OpsBridgeConfig,
        *,
        collector: BaseHostHealthCollector | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._config = config
        self._collector: BaseHostHealthCollector = collector or SubprocessHostHealthCollector()
        self._clock: Callable[[], float] = clock or time.monotonic
        self._lock = threading.Lock()
        self._cached_payload: dict[str, Any] | None = None
        self._cached_monotonic: float = 0.0
        self._history: list[dict[str, Any]] = []

    def capability_summary(self) -> dict[str, Any]:
        return {
            "enabled": self._config.host_health_enabled,
            "zfs_pool": self._config.host_health_zfs_pool,
            "cache_ttl_sec": self._config.host_health_cache_ttl_sec,
        }

    @staticmethod
    def _is_force_query(raw_path: str) -> bool:
        qs = parse_qs(urlparse(raw_path).query)
        vals = qs.get("force")
        if not vals:
            return False
        return vals[-1].strip().lower() in {"1", "true", "yes", "on"}

    def handle_host_health(
        self,
        raw_path: str,
        _params: dict[str, str],
        _body: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        if not self._config.host_health_enabled:
            raise ModuleDisabledError("host_health 模組目前未啟用")
        force = self._is_force_query(raw_path)
        ttl = self._config.host_health_cache_ttl_sec
        with self._lock:
            now_mono = self._clock()
            if (
                not force
                and self._cached_payload is not None
                and ttl > 0
                and (now_mono - self._cached_monotonic) < ttl
            ):
                payload = dict(self._cached_payload)
                payload["cached"] = True
                return HTTPStatus.OK, payload

            raw = self._collector.collect(zfs_pool=self._config.host_health_zfs_pool)
            generated_at = str(raw.get("generated_at") or datetime.now(UTC).isoformat())
            zfs = raw.get("zfs") if isinstance(raw.get("zfs"), dict) else {}
            sanoid = raw.get("sanoid") if isinstance(raw.get("sanoid"), dict) else {}
            services = raw.get("services") if isinstance(raw.get("services"), dict) else {}
            smartd_warnings = raw.get("smartd_warnings") if isinstance(raw.get("smartd_warnings"), list) else []
            journal_accessible = bool(raw.get("smartd_journal_accessible", True))

            inactive_units = [
                unit for unit, st in services.items() if str(st).lower() not in ("active", "waiting", "running")
            ]
            self._history.append(
                {
                    "generated_at": generated_at,
                    "zfs_state": str(zfs.get("state") or "UNKNOWN"),
                    "total_snapshots": int(sanoid.get("total_snapshots", 0) or 0),
                    "smartd_warning_count": len(smartd_warnings),
                    "inactive_units": inactive_units,
                }
            )
            if len(self._history) > DEFAULT_HOST_HEALTH_MAX_HISTORY:
                self._history = self._history[-DEFAULT_HOST_HEALTH_MAX_HISTORY:]

            result = {
                "generated_at": generated_at,
                "max_history_entries": DEFAULT_HOST_HEALTH_MAX_HISTORY,
                "zfs": zfs,
                "sanoid": sanoid,
                "services": services,
                "smartd_warnings": smartd_warnings,
                "smartd_journal_accessible": journal_accessible,
                "history": list(self._history),
                "cached": False,
            }
            self._cached_payload = dict(result)
            self._cached_monotonic = self._clock()
            return HTTPStatus.OK, result

    def register(self, registry: CapabilityRegistry) -> None:
        registry.register_capability("host_health", self.capability_summary)
        for prefix in ("/v1/host", "/ops/host"):
            registry.register_route("GET", rf"^{prefix}/health$", self.handle_host_health)


# =============================================================================
# HTTP 服務組裝（可供測試與正式執行共用）
# =============================================================================


class OpsBridgeApp:
    """封裝設定、CapabilityRegistry 與驗證邏輯的核心應用物件。"""

    def __init__(
        self,
        config: OpsBridgeConfig,
        *,
        docker_executor: BaseDockerExecutor | None = None,
        wol_executor: BaseWolExecutor | None = None,
        agent_executor: BaseAgentExecutor | None = None,
        host_health_collector: BaseHostHealthCollector | None = None,
        wol_probe_cache_ttl_sec: float = DEFAULT_WOL_PROBE_CACHE_TTL_SEC,
        wol_clock: Callable[[], float] | None = None,
        host_health_clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self.started_monotonic = time.monotonic()
        self.registry = CapabilityRegistry()

        executor = docker_executor or SubprocessDockerExecutor(docker_bin=config.docker_bin)
        DockerModule(config, executor).register(self.registry)
        WolAndNetworkModule(
            config,
            executor=wol_executor,
            probe_cache_ttl_sec=wol_probe_cache_ttl_sec,
            clock=wol_clock,
        ).register(self.registry)
        AgentExecModule(config, executor=agent_executor).register(self.registry)
        HostHealthModule(
            config,
            collector=host_health_collector,
            clock=host_health_clock,
        ).register(self.registry)

    def handle_request(
        self,
        method: str,
        raw_path: str,
        *,
        auth_header: str | None = None,
        raw_body: bytes = b"",
    ) -> tuple[int, dict[str, Any]]:
        """統一處理請求驗證、JSON 解析、模組派發與錯誤封裝（絕不洩漏 traceback）。"""
        try:
            parsed = urlparse(raw_path)
            path = unquote(parsed.path).rstrip("/") or "/"

            if method.upper() == "GET" and path == "/health":
                return HTTPStatus.OK, {
                    "ok": True,
                    "protocol_version": OPS_BRIDGE_PROTOCOL_VERSION,
                    "uptime_sec": round(time.monotonic() - self.started_monotonic, 2),
                    "capabilities": self.registry.get_capabilities(),
                }

            if not verify_bearer_token(auth_header, self.config.token):
                raise UnauthorizedError("缺少或無效的 Bearer Token")

            if len(raw_body) > self.config.max_body_bytes:
                raise OpsBridgeError(
                    "請求內容超過大小上限",
                    status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    error_code="PAYLOAD_TOO_LARGE",
                )

            body: dict[str, Any] = {}
            if raw_body.strip():
                try:
                    decoded = json.loads(raw_body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise BadRequestError("請求內容必須為合法 UTF-8 JSON") from exc
                if not isinstance(decoded, dict):
                    raise BadRequestError("請求內容必須為 JSON 物件")
                body = decoded

            return self.registry.dispatch(method, path, body, raw_path=raw_path)
        except OpsBridgeError as exc:
            return int(exc.status_code), exc.to_envelope()
        except Exception:
            logger.exception("Ops Bridge 處理請求時發生未預期錯誤（已隱藏詳細堆疊）")
            return int(HTTPStatus.INTERNAL_SERVER_ERROR), {
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "內部伺服器錯誤",
                }
            }


def create_ops_bridge_server(
    config: OpsBridgeConfig,
    *,
    docker_executor: BaseDockerExecutor | None = None,
    wol_executor: BaseWolExecutor | None = None,
    agent_executor: BaseAgentExecutor | None = None,
    host_health_collector: BaseHostHealthCollector | None = None,
) -> ThreadingHTTPServer:
    """建立可啟動或供測試使用的 ThreadingHTTPServer。"""
    app = OpsBridgeApp(
        config,
        docker_executor=docker_executor,
        wol_executor=wol_executor,
        agent_executor=agent_executor,
        host_health_collector=host_health_collector,
    )

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            logger.info("%s - %s", self.address_string(), format % args)

        def _handle(self, method: str) -> None:
            content_len = int(self.headers.get("Content-Length") or "0")
            raw_body = self.rfile.read(min(content_len, config.max_body_bytes + 1)) if content_len > 0 else b""
            status, payload = app.handle_request(
                method,
                self.path,
                auth_header=self.headers.get("Authorization"),
                raw_body=raw_body,
            )
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            err_obj = payload.get("error") if isinstance(payload, dict) else None
            if status == HTTPStatus.TOO_MANY_REQUESTS and isinstance(err_obj, dict):
                rem = err_obj.get("cooldown_remaining_sec")
                if isinstance(rem, int) and rem > 0:
                    self.send_header("Retry-After", str(rem))
            self.end_headers()
            self.wfile.write(encoded)

        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

    server = ThreadingHTTPServer((config.bind_host, config.port), _Handler)
    server.daemon_threads = True
    return server


# =============================================================================
# 本機 CLI 互動設定精靈（--add-wol，僅能於 NAS 本機 / SSH 執行）
# =============================================================================


@dataclasses.dataclass(frozen=True)
class LanInterfaceCandidate:
    """偵測到的宿主機 IPv4 介面候選資訊。"""

    ifname: str
    ip: str
    prefixlen: int
    broadcast_ip: str
    is_virtual: bool


def _is_virtual_interface(ifname: str) -> bool:
    low = (ifname or "").strip().lower()
    return any(low == p or low.startswith(p) for p in VIRTUAL_IFACE_PREFIXES)


def parse_ip_addr_json(raw_json: str) -> tuple[list[LanInterfaceCandidate], list[LanInterfaceCandidate]]:
    """解析 `ip -4 -j addr show up` JSON 輸出並自動計算 broadcast_ip。

    回傳 `(physical_candidates, all_non_loopback_candidates)`。
    """
    data = json.loads(raw_json)
    if not isinstance(data, list):
        return [], []
    physical: list[LanInterfaceCandidate] = []
    all_non_lo: list[LanInterfaceCandidate] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        ifname = str(entry.get("ifname") or "").strip()
        if not ifname or ifname == "lo":
            continue
        is_virt = _is_virtual_interface(ifname)
        addr_info = entry.get("addr_info")
        if not isinstance(addr_info, list):
            continue
        for addr in addr_info:
            if not isinstance(addr, dict) or addr.get("family") != "inet":
                continue
            local_ip = str(addr.get("local") or "").strip()
            prefixlen = addr.get("prefixlen")
            if not local_ip or not isinstance(prefixlen, int):
                continue
            try:
                iface = ipaddress.IPv4Interface(f"{local_ip}/{prefixlen}")
            except ValueError:
                continue
            if iface.ip.is_loopback:
                continue
            broadcast = str(addr.get("broadcast") or "").strip()
            if not broadcast:
                broadcast = str(iface.network.broadcast_address)
            cand = LanInterfaceCandidate(
                ifname=ifname,
                ip=str(iface.ip),
                prefixlen=prefixlen,
                broadcast_ip=broadcast,
                is_virtual=is_virt,
            )
            all_non_lo.append(cand)
            if not is_virt:
                physical.append(cand)
    return physical, all_non_lo


def detect_lan_ipv4_interfaces() -> tuple[list[LanInterfaceCandidate], list[LanInterfaceCandidate]]:
    """偵測宿主機啟用中的 IPv4 網卡（純標準庫呼叫 `ip -4 -j addr show up`）。"""
    try:
        proc = subprocess.run(
            ["ip", "-4", "-j", "addr", "show", "up"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=5.0,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return [], []
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return [], []
    try:
        return parse_ip_addr_json(proc.stdout)
    except (ValueError, json.JSONDecodeError):
        return [], []


def _write_json_atomic_600(target_path: Path, payload: dict[str, Any]) -> None:
    """以暫存檔先套用 0o600 再原子覆寫目標設定檔，避免權限競爭視窗。"""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".ops_bridge_cfg_", suffix=".tmp", dir=str(target_path.parent))
    tmp_path = Path(tmp_name)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
        os.replace(tmp_path, target_path)
        if os.name == "posix":
            os.chmod(target_path, 0o600)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _default_config_skeleton() -> dict[str, Any]:
    return {
        "bind_host": DEFAULT_BIND_HOST,
        "port": DEFAULT_PORT,
        "docker_bin": DEFAULT_DOCKER_BIN,
        "docker": {
            "enabled": True,
            "services": {},
        },
        "wol": {
            "enabled": True,
            "cooldown_sec": DEFAULT_WOL_COOLDOWN_SEC,
            "devices": {},
        },
        "lan_probe": {
            "enabled": False,
            "targets": [],
        },
    }


def _prompt_int(
    prompt: str,
    *,
    default: int,
    min_val: int,
    max_val: int,
    input_fn: Callable[[str], str],
    print_fn: Callable[[str], None],
) -> int:
    while True:
        raw = input_fn(f"{prompt} [預設 {default}]: ").strip()
        if not raw:
            return default
        try:
            val = int(raw)
        except ValueError:
            print_fn("請輸入整數。")
            continue
        if not (min_val <= val <= max_val):
            print_fn(f"數值必須介於 {min_val} 至 {max_val} 之間。")
            continue
        return val


def run_add_wol_wizard(
    *,
    config_path: Path,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
    interface_detector: Callable[[], tuple[list[LanInterfaceCandidate], list[LanInterfaceCandidate]]] = detect_lan_ipv4_interfaces,
    tcp_prober: Callable[[str, int, float], bool] | None = None,
) -> int:
    """本機 CLI 互動精靈：新增或更新白名單 WOL 裝置並以 0o600 寫入設定檔。"""
    print_fn("=== Nyx Ops Bridge — 新增內網 WOL 裝置精靈 ===")
    print_fn(f"目標設定檔：{config_path}")

    if config_path.exists():
        raw_loaded = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(raw_loaded, dict):
            raise ValueError("既有設定檔頂層必須為 JSON 物件")
        cfg_data: dict[str, Any] = raw_loaded
    else:
        cfg_data = _default_config_skeleton()

    wol_section = cfg_data.get("wol")
    if not isinstance(wol_section, dict):
        wol_section = {}
        cfg_data["wol"] = wol_section
    devices_section = wol_section.get("devices")
    if not isinstance(devices_section, dict):
        devices_section = {}
        wol_section["devices"] = devices_section

    # 1. device_id 與 display_name
    while True:
        device_id = input_fn("請輸入裝置邏輯代號 device_id（僅英數/._-，如 desktop）: ").strip()
        if not device_id or not SAFE_ID_RE.match(device_id):
            print_fn("device_id 格式不合法（限 1~64 字元，僅允許英數、.、_、-）。")
            continue
        if device_id in devices_section:
            ans = input_fn(f"裝置 '{device_id}' 已存在，是否覆蓋？[y/N]: ").strip().lower()
            if ans not in {"y", "yes"}:
                continue
        break

    display_name = input_fn(f"請輸入前端顯示名稱 display_name [預設 {device_id}]: ").strip() or device_id

    # 2. MAC 位址驗證與正規化
    while True:
        raw_mac = input_fn("請貼上目標裝置 MAC 位址（支援 : 或 - 分隔，如 00:11:22:33:44:55）: ").strip()
        try:
            normalized_mac = normalize_mac(raw_mac, device_id=device_id)
            print_fn(f"MAC 格式有效，已正規化為：{normalized_mac}")
            break
        except ValueError:
            print_fn("MAC 格式不正確，請重新輸入（需為 6 組 2 位十六進位，以 ':' 或 '-' 分隔）。")

    # 3. 選擇宿主機實體網卡 bind_ip 與自動計算 broadcast_ip
    physical_ifaces, all_ifaces = interface_detector()
    bind_ip = ""
    broadcast_ip = ""

    def _choose_from_list(candidates: list[LanInterfaceCandidate], *, has_more: bool) -> str:
        print_fn("\n偵測到以下宿主機 IPv4 網卡：")
        for idx, c in enumerate(candidates, start=1):
            tag = " [虛擬]" if c.is_virtual else ""
            print_fn(f"  [{idx}] {c.ifname}{tag} — IP: {c.ip}/{c.prefixlen}（自動廣播：{c.broadcast_ip}）")
        if has_more:
            print_fn("  [a] 顯示全部非 loopback 介面（含虛擬網卡）")
        print_fn("  [m] 手動輸入 bind_ip 與 broadcast_ip")
        return input_fn("請輸入選項編號 [預設 1]: ").strip().lower()

    active_candidates = physical_ifaces if physical_ifaces else all_ifaces
    showing_all = not bool(physical_ifaces)
    if active_candidates:
        while True:
            choice = _choose_from_list(
                active_candidates,
                has_more=(not showing_all and len(all_ifaces) > len(physical_ifaces)),
            )
            if choice == "":
                choice = "1"
            if choice == "a" and not showing_all:
                active_candidates = all_ifaces
                showing_all = True
                continue
            if choice == "m":
                break
            if choice.isdigit():
                idx = int(choice)
                if 1 <= idx <= len(active_candidates):
                    picked = active_candidates[idx - 1]
                    bind_ip = picked.ip
                    broadcast_ip = picked.broadcast_ip
                    print_fn(f"已選取 {picked.ifname}：bind_ip={bind_ip}，broadcast_ip={broadcast_ip}")
                    break
            print_fn("無效選項，請重新選擇。")

    if not broadcast_ip:
        while True:
            raw_bind = input_fn("請輸入宿主機發包網卡 IPv4（bind_ip，留空則不綁定）: ").strip()
            if not raw_bind:
                bind_ip = ""
                break
            try:
                bind_ip = str(ipaddress.IPv4Address(raw_bind))
                break
            except ValueError:
                print_fn("IPv4 格式不正確，請重新輸入。")
        while True:
            raw_bcast = input_fn("請輸入目標網段定向廣播 IPv4（broadcast_ip，如 192.0.2.255）: ").strip()
            try:
                broadcast_ip = str(ipaddress.IPv4Address(raw_bcast))
                break
            except ValueError:
                print_fn("broadcast_ip 必須為合法 IPv4 位址，請重新輸入。")

    # 4. 發包參數
    port = _prompt_int("UDP 埠號 port", default=DEFAULT_WOL_PORT, min_val=1, max_val=65535, input_fn=input_fn, print_fn=print_fn)
    repeat_count = _prompt_int(
        "重複發包次數 repeat_count",
        default=DEFAULT_WOL_REPEAT_COUNT,
        min_val=1,
        max_val=MAX_WOL_REPEAT_COUNT,
        input_fn=input_fn,
        print_fn=print_fn,
    )
    repeat_interval_ms = _prompt_int(
        "發包間隔毫秒 repeat_interval_ms",
        default=DEFAULT_WOL_REPEAT_INTERVAL_MS,
        min_val=0,
        max_val=MAX_WOL_REPEAT_INTERVAL_MS,
        input_fn=input_fn,
        print_fn=print_fn,
    )
    default_cooldown = int(wol_section.get("cooldown_sec", DEFAULT_WOL_COOLDOWN_SEC))
    cooldown_sec = _prompt_int(
        "喚醒冷卻秒數 cooldown_sec",
        default=max(1, min(MAX_WOL_COOLDOWN_SEC, default_cooldown)),
        min_val=1,
        max_val=MAX_WOL_COOLDOWN_SEC,
        input_fn=input_fn,
        print_fn=print_fn,
    )

    # 5. 選填 TCP 在線探測與即時測試
    probe_host = input_fn("\n[選填] 在線探測目標 IP 或主機名 probe_host（留空略過探測）: ").strip()
    probe_tcp_port: int | None = None
    probe_timeout_ms = DEFAULT_WOL_PROBE_TIMEOUT_MS
    if probe_host:
        probe_tcp_port = _prompt_int(
            "在線探測 TCP 埠號 probe_tcp_port（例如 SSH=22、RDP=3389、Sunshine=47989）",
            default=22,
            min_val=1,
            max_val=65535,
            input_fn=input_fn,
            print_fn=print_fn,
        )
        probe_timeout_ms = _prompt_int(
            "在線探測逾時毫秒 probe_timeout_ms",
            default=DEFAULT_WOL_PROBE_TIMEOUT_MS,
            min_val=100,
            max_val=MAX_WOL_PROBE_TIMEOUT_MS,
            input_fn=input_fn,
            print_fn=print_fn,
        )
        print_fn(f"正在測試 TCP 連通性（timeout={probe_timeout_ms}ms）...")
        if tcp_prober is not None:
            reachable = tcp_prober(probe_host, probe_tcp_port, probe_timeout_ms / 1000.0)
        else:
            try:
                with socket.create_connection((probe_host, probe_tcp_port), timeout=probe_timeout_ms / 1000.0):
                    reachable = True
            except OSError:
                reachable = False
        if reachable:
            print_fn("探測結果：連線成功（目標目前在線）。")
        else:
            print_fn("探測結果：目前無法連線（可能處於關機或埠號未開，不影響寫入設定）。")

    # 6. 組裝並原子寫入（自動 chmod 600）
    device_entry: dict[str, Any] = {
        "display_name": display_name,
        "mac": normalized_mac,
        "broadcast_ip": broadcast_ip,
        "port": port,
        "repeat_count": repeat_count,
        "repeat_interval_ms": repeat_interval_ms,
        "cooldown_sec": cooldown_sec,
    }
    if bind_ip:
        device_entry["bind_ip"] = bind_ip
    if probe_host and probe_tcp_port is not None:
        device_entry["probe_host"] = probe_host
        device_entry["probe_tcp_port"] = probe_tcp_port
        device_entry["probe_timeout_ms"] = probe_timeout_ms

    wol_section["enabled"] = True
    wol_section.setdefault("cooldown_sec", cooldown_sec)
    devices_section[device_id] = device_entry

    _write_json_atomic_600(config_path, cfg_data)
    print_fn(f"\n已完成寫入裝置 '{device_id}'（顯示名稱：{display_name}）至 {config_path}（已套用權限 600）。")
    print_fn("請執行以下指令重啟 Ops Bridge 以套用新設定：")
    print_fn("  systemctl --user restart nyx-ops-bridge.service")
    return 0


def _resolve_default_config_path() -> Path:
    env_path = os.environ.get("OPS_BRIDGE_CONFIG", "").strip()
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parent / "ops_bridge.config.json"


def _parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Nyx 宿主機輕量 Ops Bridge（Docker / WOL 純控制面）")
    parser.add_argument(
        "--config",
        type=str,
        default="",
        help="指定 ops_bridge.config.json 路徑（預設讀 OPS_BRIDGE_CONFIG 或同目錄 ops_bridge.config.json）",
    )
    parser.add_argument(
        "--add-wol",
        action="store_true",
        help="啟動本機互動設定精靈，新增或更新白名單 WOL 裝置並自動套用 chmod 600",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_cli_args(argv)
    config_path = Path(args.config) if args.config.strip() else _resolve_default_config_path()

    if args.add_wol:
        return run_add_wol_wizard(config_path=config_path)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    config = OpsBridgeConfig.from_file_and_env(config_path=config_path if config_path.exists() else None)
    if not config.token:
        logger.warning("OPS_BRIDGE_TOKEN 未設定，所有受保護端點將維持拒絕存取（fail-closed）")
    server = create_ops_bridge_server(config)

    def _shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    logger.info(
        "Nyx Ops Bridge 啟動於 http://%s:%d（protocol=%s, docker_services=%s, wol_devices=%s）",
        config.bind_host,
        config.port,
        OPS_BRIDGE_PROTOCOL_VERSION,
        sorted(config.docker_services.keys()),
        sorted(config.wol_devices.keys()) if config.wol_enabled else [],
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
