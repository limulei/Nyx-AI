"""AgentHost 三層宣告式路由引擎（`routing_policy.yaml`）。

零額外依賴設計（不需安裝 PyYAML）：
- 第 1 層（0 Token 硬規則）：手動前綴（`/pi`、`/agy`）、確定性短路、P1 嚴重警報強制 `AGY CLI`、
  唯讀盤點強制 `Pi`、瀏覽器代理（Phase 4 預留）攔截。
- 第 2 層（極輕量意圖分類）：僅對模糊自然語言呼叫背景最平價模型（`thinking_budget=0`），
  輸出精簡 JSON：`{"tier", "lane", "needs_browser", "reason"}`。
- 第 3 層（執行中動態升降級）：
  - `Pi` → `AGY CLI`：工具 > 5 輪、沙盒測試連敗 2 次、或回報 `escalate: true`。
  - `AGY CLI` → `Pi`：遇 429 限流、認證過期或額度耗盡（強依賴瀏覽器則暫停通知）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ChatMessage, LLMGenerateOptions

RoutingTier = Literal["deterministic", "light_pi", "heavy_agy"]
RoutingLane = Literal["docker_ops", "skill_dev", "personal_agent"]

CLASSIFIER_SYSTEM_PROMPT: str = """你是 Nyx AgentHost 的極輕量任務分類器。
請根據使用者自然語言需求，僅輸出一個合法 JSON 物件（不要任何 Markdown 圍欄或多餘文字）：
{
  "tier": "light_pi | heavy_agy | deterministic",
  "lane": "docker_ops | skill_dev | personal_agent",
  "needs_browser": false,
  "reason": "15字內簡短分類理由"
}
分類準則：
- deterministic：明確的單步容器開關／重啟／DIUN 更新／WOL／呼叫既有工具。
- light_pi：唯讀系統盤點、日誌摘要、系統／Docker 維運診斷、文字分類整理。
- heavy_agy：P1 異常根因排錯、技能工廠工具開發（mcp-tool-dev）、跨多檔重構、網路路由除錯、產出 git diff 提案。
- needs_browser：只有明確需要操作真實網頁登入／點擊／瀏覽器互動時才為 true。"""


@dataclass(frozen=True, slots=True)
class RoutingPolicyConfig:
    """從 `routing_policy.yaml` 載入的三層路由設定。"""

    version: str = "2.0"
    pi_prefix: str = "/pi"
    agy_prefix: str = "/agy"
    deterministic_keywords: tuple[str, ...] = (
        "wol",
        "喚醒電腦",
        "tts 開關",
        "啟動 genie",
        "停止 genie",
        "重啟容器",
        "auto-heal",
        "auto_heal",
        "l1 重啟",
        "l2 更新",
        "diun",
    )
    heavy_agy_keywords: tuple[str, ...] = (
        "熔斷鎖死",
        "zfs 降級",
        "degraded",
        "保護名單異常",
        "跨多檔案",
        "專案重構",
        "git diff",
        "網路路由異常",
        "crashloop",
        "oomkilled",
    )
    browser_keywords: tuple[str, ...] = (
        "瀏覽器",
        "playwright",
        "novnc",
        "網頁登入",
        "點按鈕",
        "結帳",
    )
    light_pi_keywords: tuple[str, ...] = (
        "zfs list",
        "zpool status",
        "docker stats",
        "logs",
        "日誌摘要",
        "系統盤點",
        "郵件整理",
        "文章重點",
        "文字分類",
    )
    skill_dev_keywords: tuple[str, ...] = (
        "mcp-tool-dev",
        "mcp tool",
        "技能工廠",
        "寫爬蟲",
        "開發工具",
        "開發一個",
        "staging",
        "sandbox_skills/staging",
        "/exports/skills",
    )
    max_pi_tool_rounds: int = 5
    max_sandbox_test_failures: int = 2
    agy_fallback_error_markers: tuple[str, ...] = (
        "429",
        "rate limit",
        "quota",
        "exhausted",
        "401",
        "unauthorized",
        "auth expired",
        "token expired",
    )
    skill_paths: dict[str, str] = field(
        default_factory=lambda: {
            "nas_diagnostics": ".agents/skills/nas-diagnostics/SKILL.md",
            "docker_update_review": ".agents/skills/docker-update-review/SKILL.md",
            "mcp_tool_dev": ".agents/skills/mcp-tool-dev/SKILL.md",
        }
    )


@dataclass(frozen=True, slots=True)
class RouteDecision:
    """三層路由分派結果。"""

    tier: RoutingTier
    lane: RoutingLane
    needs_browser: bool
    reason: str
    layer: Literal["L1_manual", "L1_rule", "L2_classifier"]
    cleaned_prompt: str
    skill_path: str | None = None
    manual_override: bool = False

    @property
    def target_engine(self) -> Literal["pi", "agy", "ops_bridge"]:
        if self.tier == "deterministic":
            return "ops_bridge"
        if self.tier == "heavy_agy":
            return "agy"
        return "pi"


def _strip_yaml_scalar(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        return val[1:-1]
    return val


def parse_simple_routing_yaml(text: str) -> dict[str, Any]:
    """零依賴解析 `routing_policy.yaml`（支援 2 層鍵值與清單，無需 PyYAML）。"""
    root: dict[str, Any] = {}
    current_section: str | None = None
    current_list_key: str | None = None

    for raw_line in text.splitlines():
        # 移除整行註解與行尾空白
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))

        if indent == 0:
            current_list_key = None
            if ":" in stripped:
                key, rest = stripped.split(":", 1)
                key = key.strip()
                rest = rest.strip()
                if not rest:
                    current_section = key
                    root[key] = {}
                else:
                    current_section = None
                    root[key] = _strip_yaml_scalar(rest)
            continue

        if current_section is None:
            continue

        if stripped.startswith("- "):
            item = _strip_yaml_scalar(stripped[2:])
            if current_list_key is not None:
                sec = root[current_section]
                if isinstance(sec, dict):
                    sec.setdefault(current_list_key, []).append(item)
            else:
                if not isinstance(root[current_section], list):
                    root[current_section] = []
                root[current_section].append(item)
        elif ":" in stripped:
            key, rest = stripped.split(":", 1)
            key = key.strip()
            rest = rest.strip()
            sec = root[current_section]
            if not isinstance(sec, dict):
                sec = {}
                root[current_section] = sec
            if not rest:
                current_list_key = key
                sec[key] = []
            else:
                current_list_key = None
                sec[key] = _strip_yaml_scalar(rest)
    return root


def load_routing_policy(path: Path | str | None = None) -> RoutingPolicyConfig:
    """從指定 YAML 檔案載入三層路由設定；檔案不存在時優雅退回內建預設值。"""
    defaults = RoutingPolicyConfig()
    if path is None:
        return defaults
    file_path = Path(path)
    if not file_path.is_file():
        return defaults

    try:
        parsed = parse_simple_routing_yaml(file_path.read_text(encoding="utf-8"))
    except OSError:
        return defaults

    def _tuple_of_str(val: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
        if isinstance(val, list) and val:
            return tuple(str(x).strip().lower() for x in val if str(x).strip())
        return fallback

    manual = parsed.get("manual_prefixes") if isinstance(parsed.get("manual_prefixes"), dict) else {}
    esc = parsed.get("escalation") if isinstance(parsed.get("escalation"), dict) else {}
    deg = parsed.get("degradation") if isinstance(parsed.get("degradation"), dict) else {}
    skills_raw = parsed.get("skills") if isinstance(parsed.get("skills"), dict) else {}
    merged_skills = dict(defaults.skill_paths)
    for k, v in skills_raw.items():
        if isinstance(v, str) and v.strip():
            merged_skills[str(k)] = v.strip()

    def _int_val(val: Any, fallback: int) -> int:
        try:
            return max(1, int(val))
        except (TypeError, ValueError):
            return fallback

    return RoutingPolicyConfig(
        version=str(parsed.get("version") or defaults.version),
        pi_prefix=str(manual.get("pi") or defaults.pi_prefix),
        agy_prefix=str(manual.get("agy") or defaults.agy_prefix),
        deterministic_keywords=_tuple_of_str(parsed.get("deterministic_keywords"), defaults.deterministic_keywords),
        heavy_agy_keywords=_tuple_of_str(parsed.get("heavy_agy_keywords"), defaults.heavy_agy_keywords),
        browser_keywords=_tuple_of_str(parsed.get("browser_keywords"), defaults.browser_keywords),
        light_pi_keywords=_tuple_of_str(parsed.get("light_pi_keywords"), defaults.light_pi_keywords),
        skill_dev_keywords=_tuple_of_str(parsed.get("skill_dev_keywords"), defaults.skill_dev_keywords),
        max_pi_tool_rounds=_int_val(esc.get("max_pi_tool_rounds"), defaults.max_pi_tool_rounds),
        max_sandbox_test_failures=_int_val(esc.get("max_sandbox_test_failures"), defaults.max_sandbox_test_failures),
        agy_fallback_error_markers=_tuple_of_str(
            deg.get("agy_fallback_error_markers"),
            defaults.agy_fallback_error_markers,
        ),
        skill_paths=merged_skills,
    )


class ThreeTierRouter:
    """實作 L1（0 Token 硬規則）、L2（背景小模型意圖分類）與 L3（動態升降級判斷）。"""

    def __init__(
        self,
        policy: RoutingPolicyConfig | None = None,
        *,
        classifier_llm: BaseLLMProvider | None = None,
    ) -> None:
        self._policy = policy or RoutingPolicyConfig()
        self._classifier_llm = classifier_llm

    @property
    def policy(self) -> RoutingPolicyConfig:
        return self._policy

    def _match_explicit_skill_path(self, prompt: str) -> str | None:
        """優先檢查使用者是否明確點名某份技能手冊（檔名、路徑或技能識別碼）。"""
        low = (prompt or "").lower()
        if not low:
            return None
        for skill_key, skill_path in self._policy.skill_paths.items():
            path_low = skill_path.lower()
            dir_slug = Path(skill_path).parent.name.lower()
            if path_low in low or skill_key.lower() in low or (dir_slug and dir_slug in low):
                return skill_path
        return None

    def select_skill_path(self, prompt: str, *, lane: RoutingLane) -> str | None:
        """依使用者明確點名、任務軌道與語意主動點名要載入的按需 `SKILL.md` 路徑。"""
        # 1. 最高優先：使用者明確點名特定 SKILL.md 或技能名稱（例如 nas-diagnostics）
        explicit = self._match_explicit_skill_path(prompt)
        if explicit:
            return explicit

        low = (prompt or "").lower()
        if lane == "skill_dev" or any(kw in low for kw in self._policy.skill_dev_keywords):
            return self._policy.skill_paths.get("mcp_tool_dev")
        if any(kw in low for kw in ("diun", "映像更新", "更新容器", "升級容器", "l2 更新", "docker update")):
            return self._policy.skill_paths.get("docker_update_review")
        if lane == "docker_ops" or any(
            kw in low
            for kw in ("zfs", "zpool", "oom", "crashloop", "熔斷", "unhealthy", "容器", "docker", "網路", "ip route", "日誌", "logs")
        ):
            return self._policy.skill_paths.get("nas_diagnostics")
        return None

    def _detect_needs_browser(self, prompt: str, *, lane: RoutingLane) -> bool:
        """區分「操控瀏覽器互動（登入／點擊／Playwright）」與「開發 HTTP 工具／設定瀏覽器 User-Agent」。"""
        low = (prompt or "").lower()
        if not low:
            return False
        if any(kw in low for kw in ("playwright", "novnc")):
            return True
        explicit_browser_action = any(
            kw in low for kw in ("網頁登入", "瀏覽器登入", "操控瀏覽器", "開啟瀏覽器", "用瀏覽器", "點按鈕", "結帳")
        )
        if lane == "skill_dev":
            return explicit_browser_action
        cleaned_for_browser = re.sub(r"瀏覽器\s*user[-_ ]?agent", "", low)
        return any(kw in cleaned_for_browser for kw in self._policy.browser_keywords) or explicit_browser_action

    def _infer_lane(self, prompt: str) -> RoutingLane:
        low = (prompt or "").lower()
        explicit = self._match_explicit_skill_path(prompt)
        if explicit:
            if "mcp-tool-dev" in explicit.lower():
                return "skill_dev"
            if "nas-diagnostics" in explicit.lower() or "docker-update-review" in explicit.lower():
                return "docker_ops"
        if any(kw in low for kw in self._policy.skill_dev_keywords):
            return "skill_dev"
        if any(kw in low for kw in ("郵件", "gmail", "行程", "價格監控", "論壇追蹤", "playwright", "novnc", "網頁登入", "用瀏覽器")):
            return "personal_agent"
        return "docker_ops"

    def route_l1(
        self,
        prompt: str,
        *,
        preferred_engine: str | None = None,
    ) -> RouteDecision | None:
        """第 1 層硬規則與覆寫（0 Token）；未命中模糊語句時回傳 None 交由第 2 層分類。"""
        raw = (prompt or "").strip()
        low = raw.lower()
        lane = self._infer_lane(raw)
        needs_browser = self._detect_needs_browser(raw, lane=lane)

        # 1. 手動前綴覆寫（/pi、/agy）優先度最高
        pi_pref = self._policy.pi_prefix.lower()
        agy_pref = self._policy.agy_prefix.lower()
        if low.startswith(pi_pref + " ") or low == pi_pref:
            cleaned = raw[len(self._policy.pi_prefix) :].strip() or raw
            return RouteDecision(
                tier="light_pi",
                lane=self._infer_lane(cleaned),
                needs_browser=False,
                reason="使用者以 /pi 前綴手動指定 Pi 引擎",
                layer="L1_manual",
                cleaned_prompt=cleaned,
                skill_path=self.select_skill_path(cleaned, lane=self._infer_lane(cleaned)),
                manual_override=True,
            )
        if low.startswith(agy_pref + " ") or low == agy_pref:
            cleaned = raw[len(self._policy.agy_prefix) :].strip() or raw
            return RouteDecision(
                tier="heavy_agy",
                lane=self._infer_lane(cleaned),
                needs_browser=needs_browser,
                reason="使用者以 /agy 前綴手動指定 AGY CLI 引擎",
                layer="L1_manual",
                cleaned_prompt=cleaned,
                skill_path=self.select_skill_path(cleaned, lane=self._infer_lane(cleaned)),
                manual_override=True,
            )

        # 2. UI 下拉顯式指定引擎
        pref = (preferred_engine or "").strip().lower()
        if pref == "pi":
            return RouteDecision(
                tier="light_pi",
                lane=lane,
                needs_browser=False,
                reason="UI 直通模式指定 Pi 引擎",
                layer="L1_manual",
                cleaned_prompt=raw,
                skill_path=self.select_skill_path(raw, lane=lane),
                manual_override=True,
            )
        if pref == "agy":
            return RouteDecision(
                tier="heavy_agy",
                lane=lane,
                needs_browser=needs_browser,
                reason="UI 直通模式指定 AGY CLI 引擎",
                layer="L1_manual",
                cleaned_prompt=raw,
                skill_path=self.select_skill_path(raw, lane=lane),
                manual_override=True,
            )

        # 3. 確定性短路（WOL / TTS / L1 重啟 / L2 更新 / DIUN）
        if any(kw in low for kw in self._policy.deterministic_keywords):
            return RouteDecision(
                tier="deterministic",
                lane="docker_ops",
                needs_browser=False,
                reason="命中確定性控制面規則，直走 Host Ops Bridge（0 LLM）",
                layer="L1_rule",
                cleaned_prompt=raw,
                skill_path=self.select_skill_path(raw, lane="docker_ops"),
            )

        # 4. 強制進 AGY CLI（瀏覽器互動 / P1 嚴重警報 / 跨多檔重構 / 方案 C 技能工廠開發）
        if needs_browser:
            return RouteDecision(
                tier="heavy_agy",
                lane="personal_agent",
                needs_browser=True,
                reason="偵測到瀏覽器操作需求，強制分流至 AGY CLI（Phase 4 預留軌道）",
                layer="L1_rule",
                cleaned_prompt=raw,
                skill_path=None,
            )
        if lane == "skill_dev":
            return RouteDecision(
                tier="heavy_agy",
                lane="skill_dev",
                needs_browser=False,
                reason="命中技能工廠開發規則（方案 C），分流至宿主機 AGY CLI 直寫 staging/",
                layer="L1_rule",
                cleaned_prompt=raw,
                skill_path=self.select_skill_path(raw, lane="skill_dev"),
            )
        if any(kw in low for kw in self._policy.heavy_agy_keywords):
            return RouteDecision(
                tier="heavy_agy",
                lane=lane,
                needs_browser=False,
                reason="命中 P1 異常或重型開發規則，強制分流至 AGY CLI",
                layer="L1_rule",
                cleaned_prompt=raw,
                skill_path=self.select_skill_path(raw, lane=lane),
            )

        # 5. 強制進 Pi（唯讀盤點、日誌摘要、系統／Docker 維運診斷與輕量文字分類）
        if any(kw in low for kw in self._policy.light_pi_keywords):
            return RouteDecision(
                tier="light_pi",
                lane=lane,
                needs_browser=False,
                reason="命中輕量唯讀盤點與系統診斷規則，分流至 ops-pi 引擎",
                layer="L1_rule",
                cleaned_prompt=raw,
                skill_path=self.select_skill_path(raw, lane=lane),
            )

        return None

    async def route(
        self,
        prompt: str,
        *,
        preferred_engine: str | None = None,
    ) -> RouteDecision:
        """執行完整 L1 → L2 路由決策（未配分類模型時安全降級至 light_pi）。"""
        l1 = self.route_l1(prompt, preferred_engine=preferred_engine)
        if l1 is not None:
            return l1

        cleaned = (prompt or "").strip()
        fallback_lane = self._infer_lane(cleaned)
        if self._classifier_llm is None:
            return RouteDecision(
                tier="light_pi",
                lane=fallback_lane,
                needs_browser=False,
                reason="未配置第 2 層分類模型，預設走輕量 Pi 引擎",
                layer="L2_classifier",
                cleaned_prompt=cleaned,
                skill_path=self.select_skill_path(cleaned, lane=fallback_lane),
            )

        try:
            raw_reply = await self._classifier_llm.generate(
                [ChatMessage.text("user", cleaned)],
                system_instruction=CLASSIFIER_SYSTEM_PROMPT,
                options=LLMGenerateOptions(temperature=0.0, thinking_budget=0),
            )
            parsed = self._parse_classifier_json(raw_reply)
        except Exception:
            parsed = None

        if parsed is None:
            return RouteDecision(
                tier="light_pi",
                lane=fallback_lane,
                needs_browser=False,
                reason="第 2 層分類 JSON 解析失敗，保守降級至輕量 Pi 引擎",
                layer="L2_classifier",
                cleaned_prompt=cleaned,
                skill_path=self.select_skill_path(cleaned, lane=fallback_lane),
            )

        tier = parsed["tier"]
        lane = parsed["lane"]
        needs_browser = parsed["needs_browser"]
        reason = parsed["reason"] or "第 2 層輕量意圖分類判定"
        return RouteDecision(
            tier=tier,
            lane=lane,
            needs_browser=needs_browser,
            reason=reason,
            layer="L2_classifier",
            cleaned_prompt=cleaned,
            skill_path=self.select_skill_path(cleaned, lane=lane),
        )

    @staticmethod
    def _parse_classifier_json(raw_text: str) -> dict[str, Any] | None:
        text = (raw_text or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
            text = re.sub(r"\s*```$", "", text)
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            obj = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
        if not isinstance(obj, dict):
            return None
        raw_tier = str(obj.get("tier") or "").strip().lower()
        raw_lane = str(obj.get("lane") or "").strip().lower()
        if raw_tier not in ("deterministic", "light_pi", "heavy_agy"):
            return None
        lane: RoutingLane = (
            raw_lane  # type: ignore[assignment]
            if raw_lane in ("docker_ops", "skill_dev", "personal_agent")
            else "docker_ops"
        )
        return {
            "tier": raw_tier,
            "lane": lane,
            "needs_browser": bool(obj.get("needs_browser", False)),
            "reason": str(obj.get("reason") or "").strip()[:120],
        }

    # ------------------------------------------------------------------
    # 第 3 層：執行中動態升級（Pi -> AGY）與降級（AGY -> Pi）
    # ------------------------------------------------------------------

    def should_escalate_pi_to_agy(
        self,
        *,
        tool_rounds: int = 0,
        sandbox_test_failures: int = 0,
        explicit_escalate: bool = False,
        escalation_reason: str = "",
        pi_ok: bool = True,
        has_valid_output: bool = False,
    ) -> tuple[bool, str]:
        """判斷 Pi 任務是否達自動升級門檻，須打包證據交棒給 AGY CLI。

        當 Pi 已正常結案（`pi_ok=True`）、未明確要求升級（`explicit_escalate=False`）
        且已產出有效回覆正文（`has_valid_output=True`）時，不應只因 `tool_rounds` 達標就覆寫並強制升級。
        """
        if explicit_escalate:
            return True, escalation_reason.strip() or "Pi 回報超出唯讀範圍（escalate=true），自動升級至 AGY CLI"
        if sandbox_test_failures >= self._policy.max_sandbox_test_failures:
            return True, f"沙盒單元測試連續失敗 {sandbox_test_failures} 次，自動升級至 AGY CLI 接手"
        if tool_rounds > self._policy.max_pi_tool_rounds:
            if pi_ok and has_valid_output:
                return False, ""
            return True, f"Pi 連續呼叫工具 {tool_rounds} 輪仍未收斂（超過上限 {self._policy.max_pi_tool_rounds} 輪），自動升級至 AGY CLI"
        return False, ""

    def should_degrade_agy_to_pi(
        self,
        *,
        error_text: str,
        exit_code: int = 0,
    ) -> tuple[bool, str]:
        """判斷 AGY CLI 是否遭遇限流（429）、認證過期或額度耗盡，須自動降級至 Pi（走 LLMRouter）。"""
        combined = (error_text or "").lower()
        if exit_code == 0 and not combined:
            return False, ""
        for marker in self._policy.agy_fallback_error_markers:
            if marker in combined:
                return True, f"AGY CLI 遭遇限流或憑證／額度異常（命中 {marker}），自動降級改由 Pi（LLMRouter）接手"
        return False, ""
