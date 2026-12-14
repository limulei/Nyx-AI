"""精簡技能工廠（方案 C）產出隔離與 MCP Skill 唯一出口閘道。

目錄職責嚴格分離：
- `/srv/docker/appdata/nyx/data/sandbox_skills/staging`（容器內 `/app/data/sandbox_skills/staging`）：
  宿主機 AGY CLI 產出的待審核 Tool／Skill 暫存區（`ops_bridge` 僅透過 `--add-dir` 放行此目錄）。
- `/srv/docker/appdata/nyx/data/sandbox_skills/published`（`nyx-skill-mcp-runner` 掛載為 `/exports/skills/published:ro`）：
  經靜態 AST 安全掃描與人工審核通過後原子發布之唯讀區（FastMCP 唯一讀取來源）。

支援兩種合法交付形態（對齊 `.agents/skills/mcp-tool-dev/SKILL.md`）：
1. 純 Tool（推薦）：`manifest.json` ＋ `tool.py`（`SKILL.md` 選填）。
2. 傳統 Skill：`SKILL.md`（可搭配 `manifest.json` 與 `tool.py`）。
"""

from __future__ import annotations

import ast
import dataclasses
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SAFE_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# 掃描與轉正時一律忽略的 Python／測試快取目錄與檔案（避免 AGY 跑完 pytest 後殘留快取干擾審核與發布）
IGNORED_SKILL_CACHE_DIR_NAMES: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "venv",
    }
)
IGNORED_SKILL_CACHE_PATTERNS: tuple[str, ...] = (
    "__pycache__",
    "*.pyc",
    "*.pyo",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".coverage",
    ".DS_Store",
)


def is_ignored_skill_cache_entry(name: str) -> bool:
    """判斷目錄／檔名是否為隱藏檔或 Python／pytest 快取項目。"""
    cleaned = (name or "").strip()
    if not cleaned:
        return True
    if cleaned.startswith("."):
        return True
    return cleaned in IGNORED_SKILL_CACHE_DIR_NAMES

# 靜態 AST 安全檢查黑名單（對齊 .agents/skills/mcp-tool-dev/SKILL.md 第 3 節）
_FORBIDDEN_IMPORTS: frozenset[str] = frozenset(
    {
        "subprocess",
        "ctypes",
        "socket",
        "pickle",
        "pty",
        "fcntl",
        "resource",
        "signal",
    }
)
_FORBIDDEN_CALL_NAMES: frozenset[str] = frozenset({"eval", "exec", "__import__", "compile"})
_FORBIDDEN_ATTR_CALLS: frozenset[tuple[str, str]] = frozenset(
    {
        ("os", "system"),
        ("os", "popen"),
        ("os", "execv"),
        ("os", "execve"),
        ("os", "execl"),
        ("os", "execlp"),
        ("os", "execvp"),
        ("os", "spawnl"),
        ("os", "spawnv"),
        ("subprocess", "Popen"),
        ("subprocess", "run"),
        ("subprocess", "call"),
        ("subprocess", "check_output"),
        ("subprocess", "check_call"),
    }
)

# 禁止存取的敏感系統路徑與憑證檔案
_FORBIDDEN_PATH_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:^|['\"\s(])/etc(?:/|$)", re.IGNORECASE), "/etc 系統目錄"),
    (re.compile(r"(?:^|['\"\s(])/proc(?:/|$)", re.IGNORECASE), "/proc 核心目錄"),
    (re.compile(r"/var/run/docker\.sock", re.IGNORECASE), "Docker Socket"),
    (re.compile(r"(?:^|[\\/])\.env(?:\.[A-Za-z0-9_-]+)?$", re.IGNORECASE), ".env 憑證檔案"),
    (re.compile(r"\.env\.secrets", re.IGNORECASE), ".env.secrets 機密檔"),
)

# 禁止硬編碼連線的私有網段（SSRF 保護：127/8, 10/8, 172.16/12, 192.168/16, 100.64/10）
_PRIVATE_IP_RE = re.compile(
    r"\b(?:"
    r"127\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"
    r")\b"
)

# 獨立子行程呼叫 `tool.py` 之 `run(args)` / `async def run(args)` 的安全啟動器
_RUN_ENTRYPOINT_BOOTSTRAP = """
import asyncio, importlib.util, inspect, json, sys
tool_path = sys.argv[1]
raw_in = sys.stdin.read()
args = json.loads(raw_in) if raw_in.strip() else {}
spec = importlib.util.spec_from_file_location("nyx_published_tool", tool_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
fn = getattr(mod, "run", None)
if fn is None or not callable(fn):
    sys.exit(86)
res = fn(args)
if inspect.isawaitable(res):
    res = asyncio.run(res)
print(json.dumps(res, ensure_ascii=False))
""".strip()


@dataclasses.dataclass(frozen=True)
class SkillArtifact:
    """單一 Tool／Skill 產出中繼資料。"""

    skill_id: str
    stage: str  # "staging" | "published"
    entry_file: str
    size_bytes: int
    has_tool_py: bool = False
    has_manifest: bool = False
    has_skill_md: bool = False

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _has_valid_skill_entry(skill_dir: Path) -> bool:
    """判斷目錄是否符合交付契約：有 `SKILL.md`，或具備 `manifest.json` ＋ `tool.py`。"""
    if (skill_dir / "SKILL.md").is_file():
        return True
    return (skill_dir / "manifest.json").is_file() and (skill_dir / "tool.py").is_file()


def _resolve_entry_file(skill_dir: Path) -> Path:
    if (skill_dir / "SKILL.md").is_file():
        return skill_dir / "SKILL.md"
    return skill_dir / "manifest.json"


def _audit_string_literal(value: str, violations: list[str]) -> None:
    """檢查 AST 字串常值是否含敏感路徑、.env 憑證或私有內網 IP。"""
    text = value.strip()
    if not text or len(text) > 1000:
        return
    for pattern, label in _FORBIDDEN_PATH_PATTERNS:
        if pattern.search(text):
            msg = f"tool.py 禁止存取敏感系統路徑或憑證：{label}"
            if msg not in violations:
                violations.append(msg)
    match = _PRIVATE_IP_RE.search(text)
    if match is not None:
        msg = f"tool.py 禁止硬編碼私有網段位址（SSRF 保護）：{match.group(0)}"
        if msg not in violations:
            violations.append(msg)


def _validate_manifest_dict(manifest: Any, violations: list[str]) -> None:
    """驗證 `manifest.json` 結構與欄位約束。"""
    if not isinstance(manifest, dict) or not str(manifest.get("name") or "").strip():
        violations.append("manifest.json 必須為包含非空 name 欄位的 JSON 物件")
        return
    if "description" in manifest and not isinstance(manifest["description"], str):
        violations.append("manifest.json 的 description 必須為字串")
    if "timeout_sec" in manifest:
        t_val = manifest["timeout_sec"]
        if not isinstance(t_val, (int, float)) or isinstance(t_val, bool) or not (1 <= float(t_val) <= 60):
            violations.append("manifest.json 的 timeout_sec 必須為 1~60 之間的數值")
    if "input_schema" in manifest:
        schema = manifest["input_schema"]
        if not isinstance(schema, dict) or schema.get("type") != "object":
            violations.append("manifest.json 的 input_schema 必須為 type='object' 的 JSON Schema 物件")


def audit_skill_directory(skill_dir: Path) -> list[str]:
    """對待審核 Tool／Skill 目錄執行靜態結構與 AST 安全掃描，回傳違規清單（空清單表通過）。"""
    violations: list[str] = []
    skill_md = skill_dir / "SKILL.md"
    manifest_path = skill_dir / "manifest.json"
    tool_py = skill_dir / "tool.py"

    if not skill_md.is_file() and not (manifest_path.is_file() and tool_py.is_file()):
        violations.append("缺少交付入口：須提供 SKILL.md，或同時提供 manifest.json 與 tool.py")

    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            _validate_manifest_dict(manifest, violations)
        except (OSError, json.JSONDecodeError) as exc:
            violations.append(f"manifest.json 解析失敗：{exc}")

    if tool_py.is_file():
        try:
            source = tool_py.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(tool_py))
        except (OSError, SyntaxError) as exc:
            violations.append(f"tool.py 語法錯誤：{exc}")
            return violations

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in _FORBIDDEN_IMPORTS:
                        violations.append(f"tool.py 禁止匯入高風險模組：{top}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in _FORBIDDEN_IMPORTS:
                    violations.append(f"tool.py 禁止匯入高風險模組：{top}")
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALL_NAMES:
                    violations.append(f"tool.py 禁止呼叫動態求值函式：{node.func.id}")
                elif (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and (node.func.value.id, node.func.attr) in _FORBIDDEN_ATTR_CALLS
                ):
                    violations.append(f"tool.py 禁止呼叫系統命令：{node.func.value.id}.{node.func.attr}")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                _audit_string_literal(node.value, violations)
    return violations


def _tool_defines_run_function(tool_py: Path) -> bool:
    """靜態檢查 `tool.py` 頂層是否定義了 `def run(...)` 或 `async def run(...)`。"""
    try:
        tree = ast.parse(tool_py.read_text(encoding="utf-8"), filename=str(tool_py))
    except (OSError, SyntaxError):
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run":
            return True
    return False


class SkillExportGateway:
    """管理 `/exports/skills` 之 staging → 審核 → published 流程與防路徑穿越保護。

    支援 `readonly=True`（供掛載 `/exports/skills/published:ro` 的 FastMCP Runner 容器使用，
    啟動時絕不呼叫 `mkdir()` 避免 `Read-only file system` 崩潰）。
    """

    def __init__(self, skills_root: Path, *, readonly: bool = False) -> None:
        self._root = skills_root.resolve()
        self._readonly = bool(readonly)
        self._staging = self._root / "staging"
        self._published = self._root / "published"
        if not self._readonly:
            self._staging.mkdir(parents=True, exist_ok=True)
            self._published.mkdir(parents=True, exist_ok=True)

    @property
    def readonly(self) -> bool:
        return self._readonly

    @property
    def staging_dir(self) -> Path:
        return self._staging

    @property
    def published_dir(self) -> Path:
        return self._published

    @staticmethod
    def _validate_skill_id(skill_id: str) -> str:
        cleaned = (skill_id or "").strip()
        if not SAFE_SKILL_NAME_RE.match(cleaned):
            raise ValueError("skill_id 格式不合法（限小寫英數、_、-，1~64 字元）")
        return cleaned

    def _safe_child(self, base: Path, skill_id: str) -> Path:
        sid = self._validate_skill_id(skill_id)
        target = (base / sid).resolve()
        if base.resolve() not in target.parents:
            raise ValueError("偵測到非法路徑穿越")
        return target

    def list_skills(self, *, stage: str = "published") -> list[SkillArtifact]:
        if self._readonly and stage != "published":
            return []
        base = self._published if stage == "published" else self._staging
        result: list[SkillArtifact] = []
        if not base.exists():
            return result
        for child in sorted(base.iterdir()):
            if is_ignored_skill_cache_entry(child.name):
                continue
            if not child.is_dir() or not SAFE_SKILL_NAME_RE.match(child.name):
                continue
            if not _has_valid_skill_entry(child):
                continue
            entry = _resolve_entry_file(child)
            result.append(
                SkillArtifact(
                    skill_id=child.name,
                    stage=stage,
                    entry_file=entry.name,
                    size_bytes=entry.stat().st_size,
                    has_tool_py=(child / "tool.py").is_file(),
                    has_manifest=(child / "manifest.json").is_file(),
                    has_skill_md=(child / "SKILL.md").is_file(),
                )
            )
        return result

    def approve_skill(self, skill_id: str) -> SkillArtifact:
        """人工審核通過：執行靜態安全掃描後，將 Tool／Skill 從 staging 原子發布至 published。"""
        if self._readonly:
            raise PermissionError("唯讀模式不允許執行 Skill 發布操作")
        src = self._safe_child(self._staging, skill_id)
        if not src.is_dir() or not _has_valid_skill_entry(src):
            raise FileNotFoundError(
                f"staging 區找不到合法的 Tool／Skill（須含 SKILL.md 或 manifest.json + tool.py）：{skill_id}"
            )
        violations = audit_skill_directory(src)
        if violations:
            raise ValueError("Skill 靜態安全檢查未通過：" + "；".join(violations))
        dst = self._safe_child(self._published, skill_id)
        tmp_dst = self._published / f".tmp_{dst.name}"
        if tmp_dst.exists():
            shutil.rmtree(tmp_dst)
        shutil.copytree(src, tmp_dst, ignore=shutil.ignore_patterns(*IGNORED_SKILL_CACHE_PATTERNS))
        if dst.exists():
            shutil.rmtree(dst)
        tmp_dst.rename(dst)
        shutil.rmtree(src)
        entry = _resolve_entry_file(dst)
        return SkillArtifact(
            skill_id=dst.name,
            stage="published",
            entry_file=entry.name,
            size_bytes=entry.stat().st_size,
            has_tool_py=(dst / "tool.py").is_file(),
            has_manifest=(dst / "manifest.json").is_file(),
            has_skill_md=(dst / "SKILL.md").is_file(),
        )

    def reject_skill(self, skill_id: str) -> bool:
        """人工拒絕：移除 staging 區之待審核 Skill。"""
        if self._readonly:
            raise PermissionError("唯讀模式不允許執行 Skill 拒絕操作")
        src = self._safe_child(self._staging, skill_id)
        if not src.exists():
            return False
        shutil.rmtree(src)
        return True

    def read_published_skill(self, skill_id: str) -> str:
        """唯讀取得已發布（published）之 SKILL.md 或 manifest.json 說明（絕不讀取 staging）。"""
        dst = self._safe_child(self._published, skill_id)
        skill_md = dst / "SKILL.md"
        if skill_md.is_file():
            return skill_md.read_text(encoding="utf-8")
        manifest_path = dst / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                name = str(manifest.get("name") or skill_id)
                desc = str(manifest.get("description") or "已核准發布的 MCP Tool")
                return f"# {name}\n\n{desc}\n"
            except (OSError, json.JSONDecodeError):
                return manifest_path.read_text(encoding="utf-8")
        raise FileNotFoundError(f"published 區找不到已核准 Skill：{skill_id}")

    def read_published_manifest(self, skill_id: str) -> dict[str, Any] | None:
        """唯讀取得已發布 Tool 之 `manifest.json`（若無則回傳 None）。"""
        dst = self._safe_child(self._published, skill_id)
        manifest_path = dst / "manifest.json"
        if not manifest_path.is_file():
            return None
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def invoke_published_tool(
        self,
        skill_id: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_sec: float = 15.0,
    ) -> dict[str, Any]:
        """在獨立隔離子行程中執行已發布 Tool 之 `tool.py`（支援 `run(args)` 與 stdin/stdout JSON）。"""
        dst = self._safe_child(self._published, skill_id)
        tool_py = dst / "tool.py"
        if not tool_py.is_file():
            raise FileNotFoundError(f"published Skill '{skill_id}' 未提供可執行的 tool.py")

        effective_timeout = max(1.0, min(60.0, float(timeout_sec)))
        manifest = self.read_published_manifest(skill_id)
        if manifest and isinstance(manifest.get("timeout_sec"), (int, float)):
            effective_timeout = max(1.0, min(effective_timeout, float(manifest["timeout_sec"])))

        payload = json.dumps(arguments or {}, ensure_ascii=False)
        if _tool_defines_run_function(tool_py):
            cmd = [sys.executable, "-I", "-c", _RUN_ENTRYPOINT_BOOTSTRAP, str(tool_py)]
        else:
            cmd = [sys.executable, "-I", str(tool_py)]

        try:
            proc = subprocess.run(
                cmd,
                input=payload,
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Skill 工具執行逾時", "exit_code": 124}
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        if proc.returncode != 0:
            return {"ok": False, "exit_code": proc.returncode, "stderr": stderr[:1000], "stdout": stdout[:1000]}
        try:
            parsed = json.loads(stdout) if stdout else {}
            return {"ok": True, "exit_code": 0, "result": parsed}
        except json.JSONDecodeError:
            return {"ok": True, "exit_code": 0, "result": stdout[:4000]}
