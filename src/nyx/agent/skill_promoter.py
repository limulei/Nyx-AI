"""精簡技能工廠審核與原子上架器（`skill_promoter.py`）。

職責（對齊 `AGENTS.md` 與 `.agents/skills/mcp-tool-dev/SKILL.md`）：
- 掃描 `/exports/skills/staging/<tool_name>/`，執行靜態 AST 安全檢查、驗證 `manifest.json`
  並盤點是否附帶 `test_tool.py` 與選填 `SKILL.md`。
- 組裝結構化的「Tool 發布審批卡」（`approval_card`），交由人工核准。
- 核准後透過 `SkillExportGateway.approve_skill()` 原子搬移至 `/exports/skills/published/`，
  確保 `dev-pi` / `AGY CLI` 絕無法直寫發布區。
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from nyx.sandbox.skill_gateway import (
    SkillArtifact,
    SkillExportGateway,
    audit_skill_directory,
    is_ignored_skill_cache_entry,
)


@dataclasses.dataclass(frozen=True, slots=True)
class SkillPromotionReport:
    """單一待審核 Tool／Skill 的安全掃描報告與審批卡資料。"""

    skill_id: str
    passed: bool
    violations: tuple[str, ...]
    manifest: dict[str, Any]
    has_tool_py: bool
    has_skill_md: bool
    has_tests: bool
    approval_card: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "passed": self.passed,
            "violations": list(self.violations),
            "manifest": dict(self.manifest),
            "has_tool_py": self.has_tool_py,
            "has_skill_md": self.has_skill_md,
            "has_tests": self.has_tests,
            "approval_card": dict(self.approval_card),
        }


class SkillPromoter:
    """管理 `staging/` 靜態安全審查、審批卡組裝與原子發布至 `published/`。"""

    def __init__(self, gateway: SkillExportGateway) -> None:
        self._gateway = gateway

    @property
    def gateway(self) -> SkillExportGateway:
        return self._gateway

    def inspect_staging(self, skill_id: str) -> SkillPromotionReport:
        """檢核單一 `staging/<skill_id>`，產出 AST 安全報告與人工審批卡。"""
        safe_id = self._gateway._validate_skill_id(skill_id)
        skill_dir = self._gateway._safe_child(self._gateway.staging_dir, safe_id)
        if not skill_dir.is_dir():
            raise FileNotFoundError(f"staging 區找不到待審目錄：{safe_id}")

        violations = tuple(audit_skill_directory(skill_dir))
        manifest: dict[str, Any] = {}
        manifest_path = skill_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    manifest = raw
            except (OSError, json.JSONDecodeError):
                pass

        has_tool_py = (skill_dir / "tool.py").is_file()
        has_skill_md = (skill_dir / "SKILL.md").is_file()
        has_tests = (skill_dir / "test_tool.py").is_file() or any(
            p.is_file()
            and not is_ignored_skill_cache_entry(p.name)
            and p.name.startswith("test_")
            and p.suffix == ".py"
            for p in skill_dir.iterdir()
        )
        passed = len(violations) == 0

        allowed_domains = manifest.get("allowed_domains")
        if not isinstance(allowed_domains, list):
            allowed_domains = []

        approval_card = {
            "kind": "tool_promotion",
            "skill_id": safe_id,
            "name": str(manifest.get("name") or safe_id),
            "version": str(manifest.get("version") or "0.1.0"),
            "description": str(manifest.get("description") or "待核准之沙盒自建工具"),
            "timeout_sec": manifest.get("timeout_sec", 15),
            "allowed_domains": [str(d) for d in allowed_domains],
            "ast_scan_passed": passed,
            "violations": list(violations),
            "has_tests": has_tests,
            "has_skill_md": has_skill_md,
            "summary_3lines": (
                f"工具 {safe_id} 已通過 AST 靜態安全掃描，等待人工核准上架至 published。"
                if passed
                else f"工具 {safe_id} 未通過 AST 安全掃描（{len(violations)} 項違規），已禁止上架。"
            ),
        }
        return SkillPromotionReport(
            skill_id=safe_id,
            passed=passed,
            violations=violations,
            manifest=manifest,
            has_tool_py=has_tool_py,
            has_skill_md=has_skill_md,
            has_tests=has_tests,
            approval_card=approval_card,
        )

    def list_pending(self) -> list[SkillPromotionReport]:
        """掃描所有位於 `staging/` 的待審核 Tool／Skill 並回傳報告清單。"""
        reports: list[SkillPromotionReport] = []
        if not self._gateway.staging_dir.exists():
            return reports
        for child in sorted(self._gateway.staging_dir.iterdir()):
            if not child.is_dir() or is_ignored_skill_cache_entry(child.name):
                continue
            try:
                reports.append(self.inspect_staging(child.name))
            except ValueError:
                continue
        return reports

    def promote(self, skill_id: str) -> tuple[SkillPromotionReport, SkillArtifact]:
        """先執行完整安全審查，通過後原子搬移至 `published/`。"""
        report = self.inspect_staging(skill_id)
        if not report.passed:
            raise ValueError("Skill 靜態安全檢查未通過：" + "；".join(report.violations))
        artifact = self._gateway.approve_skill(skill_id)
        return report, artifact

    def reject(self, skill_id: str) -> bool:
        """拒絕並清除 `staging/<skill_id>`。"""
        return self._gateway.reject_skill(skill_id)
