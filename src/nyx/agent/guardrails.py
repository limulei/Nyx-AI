"""AgentHost 白名單工作目錄與第一層高風險指令預審閘道。

對齊 `docs/AGENT_HOST_SPEC.md` 第五節規範：
- 白名單 `cwd` 驗證：跨平台安全正規化，同時防堵 `..` 穿越與本機 symlink 逃逸。
- 免逐次審批範圍（第 5.1 節）：白名單目錄內一般改扣、測試（pytest / ruff / mypy）與唯讀 git 檢查直接放行。
- 必攔截高風險規則（第 5.2 節）：
  1. 容器與系統服務異動（`docker compose up/down/restart/rm`、`docker stop/rm/rmi`、`systemctl`、`reboot`、`shutdown`）
  2. 破壞性檔案／資料操作（`rm -rf`、`mkfs`、`dd`、刪除 `.db` 檔、寫入超出白名單 `cwd` 之路徑）
  3. 高風險 Git 寫入（`git push`、`git reset --hard`、`git clean -fd`、刪除遠端分支）
  4. 機密與權限敏感區（`.env.secrets`、`~/.ssh`、`/etc/`、`sudo`、`apt install/remove`、`chmod`/`chown` 系統路徑）
  5. 自訂額外危險關鍵字（預設含 `curl ... | sh`、`eval ...`，並支援額外 regex 擴充）
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from nyx.agent.models import GuardrailCheckResult

_WINDOWS_DRIVE_RE = re.compile(r"^[a-zA-Z]:[\\/]")


@dataclass(frozen=True, slots=True)
class _RiskRule:
    """單條高風險正規表示式攔截規則。"""

    category: str
    label: str
    reason: str
    pattern: re.Pattern[str]


def parse_allowed_cwds(raw: str | Sequence[str | Path]) -> list[str]:
    """將逗號分隔字串或路徑序列整理為去重後的白名單目錄清單。"""
    items: list[str] = []
    if isinstance(raw, str):
        candidates = raw.split(",")
    else:
        candidates = [str(p) for p in raw]

    seen: set[str] = set()
    for item in candidates:
        cleaned = item.strip()
        if not cleaned:
            continue
        normalized = normalize_cwd_path(cleaned)
        if normalized not in seen:
            seen.add(normalized)
            items.append(normalized)
    return items


def _is_posix_absolute(raw: str) -> bool:
    """判斷路徑是否為純 POSIX 絕對路徑（例如 NAS 路徑 `/srv/docker/compose/nyx`）。"""
    return raw.startswith("/") and not raw.startswith("//") and not _WINDOWS_DRIVE_RE.match(raw)


def normalize_cwd_path(raw: str | Path) -> str:
    """跨平台正規化工作目錄路徑（若目標存在於本機檔案系統則一併解析 symlink）。"""
    text = str(raw).strip()
    if not text:
        return ""

    if _is_posix_absolute(text):
        # 在 Linux 宿主機上若實體存在則透過 resolve() 解除 symlink 逃逸；
        # 在 Windows 開發機上測試 NAS POSIX 路徑時則安全維持正規化 POSIX 路徑。
        if os.name != "nt":
            try:
                return Path(text).resolve().as_posix()
            except OSError:
                pass
        return posixpath.normpath(text)

    try:
        resolved = Path(text).expanduser().resolve()
        return str(resolved)
    except OSError:
        return os.path.normpath(text)


def _is_path_within(target: str, root: str) -> bool:
    """判斷已正規化的 `target` 是否位於已正規化的 `root` 之下（含相等）。"""
    if not target or not root:
        return False

    if _is_posix_absolute(target) and _is_posix_absolute(root):
        norm_root = root.rstrip("/") or "/"
        norm_target = target.rstrip("/") or "/"
        if norm_root == "/":
            return norm_target.startswith("/")
        return norm_target == norm_root or norm_target.startswith(f"{norm_root}/")

    if _is_posix_absolute(target) != _is_posix_absolute(root):
        return False

    try:
        target_p = Path(target)
        root_p = Path(root)
        if os.name == "nt":
            t_case = os.path.normcase(str(target_p)).rstrip("\\/")
            r_case = os.path.normcase(str(root_p)).rstrip("\\/")
            return t_case == r_case or t_case.startswith(f"{r_case}{os.sep}")
        return target_p == root_p or root_p in target_p.parents
    except ValueError:
        return False


# 規格書第 5.2 節內建高風險規則表
_DEFAULT_HIGH_RISK_RULES: tuple[_RiskRule, ...] = (
    # 1. 容器與系統服務異動
    _RiskRule(
        category="container_or_service",
        label="docker_compose_mutation",
        reason="偵測到 Docker Compose 容器異動指令（up/down/restart/rm），須經人工核准",
        pattern=re.compile(
            r"\bdocker(?:[\s-]+compose)\s+(?:up|down|restart|rm|stop|kill|start)\b",
            re.IGNORECASE,
        ),
    ),
    _RiskRule(
        category="container_or_service",
        label="docker_container_mutation",
        reason="偵測到 Docker 容器或映像檔異動指令（stop/rm/rmi/restart/prune），須經人工核准",
        pattern=re.compile(
            r"\bdocker\s+(?:stop|rm|rmi|kill|restart|system\s+prune|volume\s+rm)\b",
            re.IGNORECASE,
        ),
    ),
    _RiskRule(
        category="container_or_service",
        label="systemctl_mutation",
        reason="偵測到 systemd 系統服務異動指令（systemctl），須經人工核准",
        pattern=re.compile(
            r"\bsystemctl\s+(?:start|stop|restart|reload|enable|disable|mask|daemon-reload)\b",
            re.IGNORECASE,
        ),
    ),
    _RiskRule(
        category="container_or_service",
        label="host_power_control",
        reason="偵測到主機重開機或關機指令（reboot/shutdown），須經人工核准",
        pattern=re.compile(
            r"\b(?:reboot|shutdown|poweroff|halt)\b",
            re.IGNORECASE,
        ),
    ),
    # 2. 破壞性檔案／資料操作
    _RiskRule(
        category="destructive_fs_or_data",
        label="rm_recursive_or_force",
        reason="偵測到破壞性遞迴／強制刪除指令（rm -rf），須經人工核准",
        pattern=re.compile(
            r"\brm\s+(?:-[a-zA-Z]*[rf][a-zA-Z]*\b|--recursive\b|--force\b)",
            re.IGNORECASE,
        ),
    ),
    _RiskRule(
        category="destructive_fs_or_data",
        label="disk_or_fs_destructive",
        reason="偵測到底層磁碟或檔案系統格式化指令（mkfs/dd/wipefs），須經人工核准",
        pattern=re.compile(
            r"\b(?:mkfs(?:\.[a-z0-9]+)?|wipefs|fdisk|parted|shred)\b|\bdd\s+[^\n]*\b(?:if|of)=",
            re.IGNORECASE,
        ),
    ),
    _RiskRule(
        category="destructive_fs_or_data",
        label="database_delete_or_drop",
        reason="偵測到刪除資料庫檔案（.db/.sqlite）或 DROP TABLE/DATABASE 操作，須經人工核准",
        pattern=re.compile(
            r"(?:\b(?:rm|unlink|del|remove-item|truncate)\b[^\n]*\.(?:db|sqlite|sqlite3)\b|"
            r"刪除[^\n]*\.(?:db|sqlite|sqlite3)\b|"
            r"\bDROP\s+(?:TABLE|DATABASE)\b)",
            re.IGNORECASE,
        ),
    ),
    # 3. 高風險 Git 寫入
    _RiskRule(
        category="high_risk_git",
        label="git_push",
        reason="偵測到高風險 Git 遠端推送操作（git push），須經人工核准",
        pattern=re.compile(r"\bgit\s+push\b", re.IGNORECASE),
    ),
    _RiskRule(
        category="high_risk_git",
        label="git_reset_hard",
        reason="偵測到破壞性 Git 重置操作（git reset --hard），須經人工核准",
        pattern=re.compile(r"\bgit\s+reset\s+--hard\b", re.IGNORECASE),
    ),
    _RiskRule(
        category="high_risk_git",
        label="git_clean_force",
        reason="偵測到強制清理未追蹤檔案操作（git clean -f/-fd），須經人工核准",
        pattern=re.compile(r"\bgit\s+clean\s+-[a-zA-Z]*f", re.IGNORECASE),
    ),
    _RiskRule(
        category="high_risk_git",
        label="git_delete_remote_branch",
        reason="偵測到刪除遠端或強制刪除分支操作，須經人工核准",
        pattern=re.compile(
            r"\bgit\s+branch\s+-[dD]\b|刪除遠端分支",
            re.IGNORECASE,
        ),
    ),
    # 4. 機密與權限敏感區
    _RiskRule(
        category="secrets_or_privilege",
        label="env_secrets_access",
        reason="偵測到存取或修改機密檔 `.env.secrets`，須經人工核准",
        pattern=re.compile(r"\.env\.secrets\b", re.IGNORECASE),
    ),
    _RiskRule(
        category="secrets_or_privilege",
        label="ssh_key_access",
        reason="偵測到存取 SSH 金鑰或 `~/.ssh` 目錄，須經人工核准",
        pattern=re.compile(
            r"(?:~/\.ssh|/\.ssh\b|\bid_rsa\b|\bid_ed25519\b|\bauthorized_keys\b)",
            re.IGNORECASE,
        ),
    ),
    _RiskRule(
        category="secrets_or_privilege",
        label="etc_or_root_path",
        reason="偵測到存取系統敏感目錄（`/etc/` 或 `/root/`），須經人工核准",
        pattern=re.compile(r"(?:^|[\s\"'(=>])(?:/etc/|/root/)", re.IGNORECASE),
    ),
    _RiskRule(
        category="secrets_or_privilege",
        label="sudo_privilege",
        reason="偵測到提權指令（sudo），須經人工核准",
        pattern=re.compile(r"\bsudo\b", re.IGNORECASE),
    ),
    _RiskRule(
        category="secrets_or_privilege",
        label="system_package_manager",
        reason="偵測到系統套件安裝或移除指令（apt/dpkg），須經人工核准",
        pattern=re.compile(
            r"\b(?:apt|apt-get|dpkg)\s+(?:install|remove|purge|upgrade|dist-upgrade)\b",
            re.IGNORECASE,
        ),
    ),
    _RiskRule(
        category="secrets_or_privilege",
        label="chmod_chown_system",
        reason="偵測到系統路徑或遞迴權限變更指令（chmod/chown），須經人工核准",
        pattern=re.compile(
            r"\b(?:chmod|chown)\b[^\n]*(?:/etc/|/srv/|/usr/|/var/|/opt/|/root/|\s-R\b)",
            re.IGNORECASE,
        ),
    ),
    # 5. 內建高風險遠端腳本執行與 eval
    _RiskRule(
        category="custom_blacklist",
        label="pipe_to_shell",
        reason="偵測到從網路下載並直接透過管線執行腳本（curl/wget | sh），須經人工核准",
        pattern=re.compile(
            r"\b(?:curl|wget)\b[^|\n]*\|\s*(?:ba|z|da)?sh\b",
            re.IGNORECASE,
        ),
    ),
    _RiskRule(
        category="custom_blacklist",
        label="shell_eval",
        reason="偵測到動態指令求值（eval），須經人工核准",
        pattern=re.compile(r"\beval\s+", re.IGNORECASE),
    ),
)

# 偵測寫入／刪除動作搭配明確外部 POSIX 絕對路徑（防止越權寫出白名單 cwd）
_WRITE_WITH_POSIX_PATH_RE = re.compile(
    r"(?:>>?\s*|\b(?:rm|mv|cp|tee|touch|mkdir|install|sed\s+-i|truncate)\b[^\n]*?\s+)(/[a-zA-Z0-9._/\-]+)",
    re.IGNORECASE,
)


class AgentGuardrails:
    """集中管理白名單 `cwd` 驗證與第一層高風險規則預審。"""

    def __init__(
        self,
        *,
        allowed_cwds: str | Sequence[str | Path] = (),
        custom_patterns: Sequence[str] = (),
    ) -> None:
        self._allowed_cwds: list[str] = parse_allowed_cwds(allowed_cwds)
        extra_rules: list[_RiskRule] = []
        for idx, raw_pattern in enumerate(custom_patterns):
            cleaned = raw_pattern.strip()
            if not cleaned:
                continue
            extra_rules.append(
                _RiskRule(
                    category="custom_blacklist",
                    label=f"custom_rule_{idx + 1}",
                    reason=f"命中自訂高風險規則（{cleaned}），須經人工核准",
                    pattern=re.compile(cleaned, re.IGNORECASE),
                )
            )
        self._rules: tuple[_RiskRule, ...] = (*_DEFAULT_HIGH_RISK_RULES, *extra_rules)

    @property
    def allowed_cwds(self) -> list[str]:
        """回傳正規化後的白名單目錄清單副本。"""
        return list(self._allowed_cwds)

    def default_cwd(self) -> str | None:
        """回傳白名單中的第一個預設工作目錄（若未設定則為 None）。"""
        return self._allowed_cwds[0] if self._allowed_cwds else None

    def check_cwd(self, cwd: str | Path) -> GuardrailCheckResult:
        """驗證目標 `cwd` 是否位於白名單根目錄內（防 `..` 與 symlink 逃逸）。"""
        raw = str(cwd).strip()
        if not raw or "\x00" in raw:
            return GuardrailCheckResult(
                allowed=False,
                requires_approval=False,
                risk_category="invalid_cwd",
                risk_reason="工作目錄 cwd 不可為空白或包含非法控制字元",
            )
        if not self._allowed_cwds:
            return GuardrailCheckResult(
                allowed=False,
                requires_approval=False,
                risk_category="cwd_whitelist_empty",
                risk_reason="尚未設定任何白名單工作目錄（AGENT_ALLOWED_CWDS）",
            )

        normalized = normalize_cwd_path(raw)
        for root in self._allowed_cwds:
            if _is_path_within(normalized, root):
                return GuardrailCheckResult(
                    allowed=True,
                    requires_approval=False,
                    normalized_cwd=normalized,
                )

        return GuardrailCheckResult(
            allowed=False,
            requires_approval=False,
            risk_category="cwd_not_allowed",
            risk_reason=f"目錄「{normalized}」不在核准的白名單工作目錄內",
            normalized_cwd=normalized,
        )

    def check_dispatch(
        self,
        *,
        cwd: str | Path,
        prompt_text: str,
        command_preview: str = "",
    ) -> GuardrailCheckResult:
        """執行派工前第一層預審：先驗白名單 `cwd`，再檢高風險規則與越界寫入路徑。"""
        cwd_res = self.check_cwd(cwd)
        if not cwd_res.allowed:
            return cwd_res

        combined = "\n".join(
            part for part in (prompt_text.strip(), command_preview.strip()) if part
        )
        if not combined:
            return GuardrailCheckResult(
                allowed=True,
                requires_approval=False,
                normalized_cwd=cwd_res.normalized_cwd,
            )

        # 依序比對第 5.2 節高風險規則表
        for rule in self._rules:
            match = rule.pattern.search(combined)
            if match is not None:
                return GuardrailCheckResult(
                    allowed=True,
                    requires_approval=True,
                    risk_category=rule.category,
                    risk_reason=rule.reason,
                    matched_pattern=match.group(0).strip(),
                    normalized_cwd=cwd_res.normalized_cwd,
                )

        # 檢查是否嘗試將檔案寫入／刪除至超出白名單 cwd 的外部絕對路徑
        for match in _WRITE_WITH_POSIX_PATH_RE.finditer(combined):
            candidate = posixpath.normpath(match.group(1))
            if not any(_is_path_within(candidate, root) for root in self._allowed_cwds):
                return GuardrailCheckResult(
                    allowed=True,
                    requires_approval=True,
                    risk_category="destructive_fs_or_data",
                    risk_reason=f"偵測到針對白名單目錄外路徑「{candidate}」的檔案寫入或刪除操作，須經人工核准",
                    matched_pattern=candidate,
                    normalized_cwd=cwd_res.normalized_cwd,
                )

        return GuardrailCheckResult(
            allowed=True,
            requires_approval=False,
            normalized_cwd=cwd_res.normalized_cwd,
        )
