"""AgentHost 無角色人設技術協調大腦（Orchestrator）與背景摘要器。

嚴格遵守 `docs/AGENT_HOST_SPEC.md` 第一、三節規範：
- 零角色人設、零日常伴侶記憶注入：純粹的繁體中文（台灣習慣用語）技術工程協調層。
- 依規格書第 3.2 節組裝項目 Context：
  1. 目標專案根目錄之 `AGENTS.md` / `PROGRESS.md`（由 Bridge 唯讀提供）
  2. 跨項目啟用備忘 `agent_notes`（`scope IN ('global', project.cwd)`）
  3. 本項目滾動技術摘要 `agent_projects.tech_summary`
  4. 尚未摘要之近期 `agent_messages`（預設最多 10 輪＝20 則）＋本輪使用者原話
- 內建雙引擎調度與受控 Docker Ops 工具組（透過 `BaseLLMProvider.stream_events` 執行多輪 Tool Calling）。
- 背景便宜模型（強制 `thinking_budget=0`）同步更新 `tech_summary` 與 1～2 句無技術細節的 `brief_for_chat`。
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from nyx.agent.models import (
    AgentEngine,
    AgentJob,
    AgentMessage,
    AgentNote,
    AgentProject,
)
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import (
    ChatMessage,
    LLMGenerateOptions,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from nyx.llm.usage import use_usage_context

# 預設背景摘要觸發門檻（規格書第 3.2 節：未摘要超過 16 則訊息）
DEFAULT_SUMMARY_TRIGGER_MESSAGES: int = 16
# 預設組裝 Context 載入的近期訊息則數上限（10 輪＝20 則）
DEFAULT_RECENT_MESSAGES_LIMIT: int = 20
# 單輪最多 Tool Calling 迴圈次數（最後一輪移除 tools 防止無窮迴圈）
DEFAULT_MAX_TOOL_ROUNDS: int = 4

ToolExecutor = Callable[[ToolCall], Awaitable[ToolResult]]
ChunkCallback = Callable[[str], Awaitable[None]]

ORCHESTRATOR_BASE_SYSTEM_PROMPT: str = """你是 Nyx AgentHost 內建的「技術協調工程師（Orchestrator）」。
請嚴格遵守以下工作準則：
1. 全程使用繁體中文（台灣習慣用語），保持專業、簡潔、務實的工程師風格，不扮演任何虛擬角色。
2. 你的職責是理解使用者的開發／除錯／維運需求：
   - **開發／改檔／技能工廠任務**：呼叫內部調度工具（`dispatch_agent_job`、`check_job_status`、`cancel_agent_job`、`get_project_context`），依任務輕重分派給雙引擎（`pi` 負責系統／Docker 唯讀診斷與維運兜底；`agy` 負責重型開發、跨檔重構與 `mcp-tool-dev` 技能工廠開發並輸出至 `staging/<tool_name>/`）。
   - **Docker 容器維運與診斷任務**（若已啟用 Ops Bridge 工具）：優先使用受控結構化工具（`ops_list_docker_services`、`ops_docker_status`、`ops_docker_stats`、`ops_docker_logs`、`ops_list_diun_updates`、`ops_request_docker_action`），絕不要為了查容器狀態／日誌或更新容器而派送重型代理！
3. 派工與維運策略：
   - 查詢容器是否卡住、佔用多少資源、近期報錯或有無新映像更新時，直接呼叫對應的 L0 唯讀工具（`ops_docker_status` / `ops_docker_stats` / `ops_docker_logs` / `ops_list_diun_updates`）並給出精準根因分析。
   - 任何容器狀態變更（L2 `update`、L1 `restart` / `auto_heal`、`start` / `stop`）一律呼叫 `ops_request_docker_action`，系統會自動校驗保護名單並於網頁彈出互動審批卡片，由使用者點擊核准後執行（絕不可偽稱已經完成更新或重啟）。
   - 若僅是純觀念討論或資訊整理且不需要動手改檔，可直接回覆，無需強行派工。
   - 派送任何涉及系統指令（如 docker、systemctl、git push、rm -rf、敏感路徑）的任務給開發引擎時，請務必填寫 `command_preview`，讓系統安全閘道進行透明審批。
4. 若工具回報任務進入 `awaiting_approval`（等待審批卡片核准）、命中受保護容器名單、或 Bridge 目前離線，請如實且清楚地向使用者說明狀態與後續操作方式，切勿捏造執行結果。
5. 絕對不可在回覆中輸出任何 API Key、Bearer Token 或 `.env.secrets` 內容。"""

SUMMARY_SYSTEM_PROMPT: str = """你是 Nyx AgentHost 的背景摘要整理器。
請根據既有技術摘要與新增的項目對話紀錄，同時產出兩份摘要，並嚴格只輸出 JSON 物件（不要任何多餘說明或 Markdown 圍欄）：
{
  "tech_summary": "給技術協調層與換手引擎看的滾動技術摘要（300字內，條列目標、已完成項目、涉及檔案、目前狀態與待辦）。",
  "brief_for_chat": "給日常伴侶角色參考的 1~2 句極簡白話進度摘要（60字內）。嚴禁出現任何終端機指令、程式碼、檔案路徑、副檔名、錯誤堆疊、JSON 或技術名詞縮寫。"
}"""

WORKER_REPORT_SYSTEM_PROMPT: str = """你是 Nyx AgentHost 的技術成果彙整器。
請將底層雙引擎（Pi Agent / AGY CLI）執行結束後的結構化輸出，整理成給使用者閱讀的「乾淨結構化繁體中文（台灣習慣用語）回報」：
1. 【防造假鐵律（最高優先）】：必須嚴格以「實際執行輸出」為唯一依據。如果輸出為空白、報錯或沒有任何實際指令執行紀錄與真實回傳數據，你**必須明確判定並回報未實際完成與原始錯誤原因**，嚴禁宣稱成功、嚴禁根據任務標題腦補執行結果或編造數據。
2. 若有真實執行紀錄，開頭用 1 句話直接說明本次任務結果（成功完成或執行失敗／中斷），並視實際內容精簡條列（有什麼才列什麼，絕不捏造）：
   - **建立／修改檔案**：列出實際涉及的檔案
   - **實作重點／執行輸出**：簡要說明完成了什麼，或關鍵指令的實際輸出結果與數據
   - **測試與驗證**：列出執行的測試指令與通過／失敗結果
3. 嚴格移除所有終端機雜訊：不可保留任何分隔線（如 ───、===）、Token／費用狀態列（如 ↑11k ↓889 $0.023）、耗時提示（Took 0.0s）、互動提示字元（esc to interrupt）或無關的原始程式碼大段傾印。
4. 全文精簡扼要（原則上 80～300 字內），可直接以純文字與簡潔 Markdown（`**粗體**`、`` `行內程式碼` ``）輸出。"""

# 供安全消毒 brief_for_chat 使用（防技術細節與路徑外洩給日常角色）
_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_UNIX_PATH_RE = re.compile(r"(?:/[a-zA-Z0-9._\-]+){2,}")
_WIN_PATH_RE = re.compile(r"[a-zA-Z]:\\[^\s,，。；]+")

# 終端雜訊過濾規則（分隔線、token/費用狀態列、互動倒數與耗時列）
_TERMINAL_DIVIDER_RE = re.compile(r"^[\s─━═\-=_~·•*│┌┐└┘├┤┬┴┼╭╮╰╯]+$")
_TERMINAL_TOKEN_COST_RE = re.compile(
    r"(?:[↑↓]\s*\d+(?:\.\d+)?[kKmM]?(?:\s+[↑↓]\s*\d+(?:\.\d+)?[kKmM]?)*|\$\s*\d+\.\d+|\b\d+(?:\.\d+)?[kKmM]?\s*tokens?\b)",
    re.IGNORECASE,
)
_TERMINAL_STATUS_LINE_RE = re.compile(
    r"^(?:[•·›>⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]\s*)?(?:Working|Thinking|Running|Loading|Waiting)\s*\(.*?\)$|"
    r"esc\s+to\s+interrupt|"
    r"^Took\s+\d+(?:\.\d+)?\s*(?:ms|s|m)\.?$|"
    r"^(?:context|ctx|cost)\s*[:=].*$",
    re.IGNORECASE,
)


def strip_terminal_noise(raw_text: str) -> str:
    """移除終端機分隔線、Token／費用狀態列與互動進度雜訊，保留有意義的輸出行。"""
    if not raw_text:
        return ""
    cleaned_lines: list[str] = []
    blank_streak = 0
    for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if not stripped:
            blank_streak += 1
            if blank_streak <= 1 and cleaned_lines:
                cleaned_lines.append("")
            continue
        if _TERMINAL_DIVIDER_RE.match(stripped):
            continue
        if _TERMINAL_STATUS_LINE_RE.search(stripped):
            continue
        # 若整行主要是 token 統計／費用資訊（如 `↑11k ↓889 $0.023 (model)`），直接濾除
        if _TERMINAL_TOKEN_COST_RE.search(stripped) and (
            "$" in stripped or "↑" in stripped or "↓" in stripped
        ):
            continue
        blank_streak = 0
        cleaned_lines.append(line.rstrip())
    return "\n".join(cleaned_lines).strip()


# 終端啟動歡迎畫面／無實質互動雜訊行（供防空轉假成功檢核使用）
_WELCOME_BANNER_LINE_RE = re.compile(
    r"^(?:"
    r"[•·›>$#%\s]*$|"
    r"(?:>_?\s*)?OpenAI\s+Codex\b.*$|"
    r"(?:>_?\s*)?Pi\s+Coding\s+Agent\b.*$|"
    r"model\s*:\s*.*$|"
    r"directory\s*:\s*.*$|"
    r"provider\s*:\s*.*$|"
    r"tip\s*:\s*.*$|"
    r".*\bfor\s+shortcuts\b.*$|"
    r".*\b/?model\s+to\s+change\b.*$|"
    r".*\buse\s+/help\b.*$|"
    r".*\bctrl\+[a-z]\b.*$|"
    r"^[›>$]\s*(?:Ask\s+anything|Type\s+a\s+message|Send\s+a\s+message).*$|"
    r"^[0-9]+%\s+left\b.*$|"
    r"^gpt-[a-z0-9.\-_]+\s+.*$"
    r")",
    re.IGNORECASE,
)


def is_welcome_only_output(raw_text: str) -> bool:
    """判斷終端輸出是否為空或僅剩 Codex / Pi 啟動歡迎畫面，無任何實際指令執行證據。"""
    cleaned = strip_terminal_noise(raw_text)
    if not cleaned:
        return True
    substantive_lines: list[str] = []
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # 剝除常見框線字元（如 │ ... │）後再比對歡迎詞
        inner = stripped.strip("│|╭╮╰╯─━═ ").strip()
        if not inner:
            continue
        if _WELCOME_BANNER_LINE_RE.match(inner):
            continue
        substantive_lines.append(inner)
    return len(substantive_lines) == 0
def build_orchestrator_tools() -> tuple[ToolSpec, ...]:
    """建立技術協調 LLM 專用的內部雙引擎調度工具宣告（pi / agy）。"""
    return (
        ToolSpec(
            name="dispatch_agent_job",
            description=(
                "將開發、修改程式碼、測試或維運任務派送給底層雙引擎（pi 輕量／熱備援，或 agy 重型主力）。"
                "系統會自動驗證白名單 cwd 與高風險指令閘道；若命中高風險規則會鎖定為待審批。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "engine": {
                        "type": "string",
                        "enum": ["pi", "agy"],
                        "description": "目標執行引擎：pi（輕量預設）或 agy（重型主力）",
                    },
                    "prompt": {
                        "type": "string",
                        "description": "交給執行引擎的具體技術任務描述與驗收條件",
                    },
                    "command_preview": {
                        "type": "string",
                        "description": "選填：預計執行的關鍵指令預覽（供高風險閘道精準判斷）",
                    },
                    "summary_zh": {
                        "type": "string",
                        "description": "選填：1 句繁體中文任務簡述（顯示於前端狀態徽章）",
                    },
                },
                "required": ["prompt"],
            },
        ),
        ToolSpec(
            name="check_job_status",
            description="查詢本項目最新任務或指定 job_id 的即時執行狀態與窗格摘要。",
            parameters={
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "integer",
                        "description": "選填：指定任務 ID；省略時查詢本項目最新進行中／最近一筆任務",
                    },
                },
            },
        ),
        ToolSpec(
            name="cancel_agent_job",
            description="中止本項目中指定 job_id 的執行中或待審任務。",
            parameters={
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "integer",
                        "description": "要中止的任務 ID",
                    },
                },
                "required": ["job_id"],
            },
        ),
        ToolSpec(
            name="get_project_context",
            description="取得目前項目的狀態、綁定 Workspace／窗格與最近任務清單。",
            parameters={
                "type": "object",
                "properties": {},
            },
        ),
    )


def build_ops_docker_tools() -> tuple[ToolSpec, ...]:
    """建立受控的 Host Ops Bridge Docker 維運工具宣告（僅限 Docker 與 DIUN，嚴禁暴露 WOL）。"""
    return (
        ToolSpec(
            name="ops_list_docker_services",
            description="L0 唯讀：列出宿主機 Host Ops Bridge 白名單納管的所有 Docker 服務代號與受保護名單。",
            parameters={"type": "object", "properties": {}},
        ),
        ToolSpec(
            name="ops_docker_status",
            description="L0 唯讀：查詢指定 Docker 服務的運行狀態、健康度、desired_state、manual_stopped 與是否受保護。",
            parameters={
                "type": "object",
                "properties": {
                    "service_id": {
                        "type": "string",
                        "description": "Ops Bridge 白名單服務代號（例如 kazumi-web、suwayomi、genie_tts）",
                    }
                },
                "required": ["service_id"],
            },
        ),
        ToolSpec(
            name="ops_docker_stats",
            description="L0 唯讀：查詢指定 Docker 服務的即時 CPU%、記憶體使用量／上限、網路／磁碟 I/O 與 PIDs。",
            parameters={
                "type": "object",
                "properties": {
                    "service_id": {
                        "type": "string",
                        "description": "Ops Bridge 白名單服務代號",
                    }
                },
                "required": ["service_id"],
            },
        ),
        ToolSpec(
            name="ops_docker_logs",
            description="L0 唯讀：擷取指定 Docker 服務近期已脫敏日誌（供診斷卡住、崩潰或報錯根因）。",
            parameters={
                "type": "object",
                "properties": {
                    "service_id": {
                        "type": "string",
                        "description": "Ops Bridge 白名單服務代號",
                    },
                    "tail": {
                        "type": "integer",
                        "description": "要讀取的最後行數（預設 80，上限 300）",
                    },
                },
                "required": ["service_id"],
            },
        ),
        ToolSpec(
            name="ops_list_diun_updates",
            description="L0 唯讀：查詢 DIUN 偵測並推送至 Nyx 的容器映像更新通知清單（含 notice_id 與是否受保護）。",
            parameters={
                "type": "object",
                "properties": {
                    "pending_only": {
                        "type": "boolean",
                        "description": "是否僅顯示待核准（pending_approval）的更新通知，預設 true",
                    }
                },
            },
        ),
        ToolSpec(
            name="ops_request_docker_action",
            description=(
                "L1/L2 寫入（強制彈出網頁互動審批卡片）：向使用者申請對指定白名單 Docker 容器執行維運變更。"
                "支援 action：update（L2 更新映像＋60s Healthcheck 失敗自動舊 Digest Rollback）、"
                "restart（L1 重啟）、auto_heal（L1 受 30 分鐘 2 次熔斷與 manual_stopped 保護重啟）、start、stop。"
                "本工具絕不會在未核准前直接執行，只會建立待審批卡片供使用者點擊核准。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["update", "restart", "auto_heal", "start", "stop"],
                        "description": "欲申請的 Docker 維運動作",
                    },
                    "service_id": {
                        "type": "string",
                        "description": "目標 Ops Bridge 白名單服務代號（例如 suwayomi、kazumi-web）",
                    },
                    "image": {
                        "type": "string",
                        "description": "選填（僅 update 使用）：指定要拉取的新映像 tag；留空則由 compose_dir 執行 docker compose pull",
                    },
                    "notice_id": {
                        "type": "string",
                        "description": "選填（僅 update 使用）：對應的 DIUN 通知 ID，核准更新成功後自動標記為 applied",
                    },
                    "reason": {
                        "type": "string",
                        "description": "給使用者閱讀的繁體中文變更說明與風險提示",
                    },
                },
                "required": ["action", "service_id"],
            },
        ),
    )


@dataclass(frozen=True, slots=True)
class OrchestratorTurnResult:
    """單輪技術協調對話結果。"""

    reply_text: str
    tool_calls_count: int = 0


@dataclass(frozen=True, slots=True)
class ProjectSummaryUpdate:
    """背景便宜模型產出的雙軌摘要結果。"""

    tech_summary: str
    brief_for_chat: str


def sanitize_brief_for_chat(raw_text: str, *, fallback_title: str) -> str:
    """清理 `brief_for_chat`，確保完全不含程式碼區塊、檔案路徑或過長技術細節。"""
    cleaned = _CODE_FENCE_RE.sub("", raw_text or "")
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _UNIX_PATH_RE.sub("專案檔案", cleaned)
    cleaned = _WIN_PATH_RE.sub("專案檔案", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return f"「{fallback_title}」正在處理中。"
    if len(cleaned) > 120:
        cleaned = cleaned[:117].rstrip() + "…"
    return cleaned


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """從模型回覆文字中寬鬆擷取 JSON 物件（容忍 Markdown code fence）。"""
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None
    return None


class AgentOrchestrator:
    """管理無角色人設技術協調 LLM 的 Context 組裝、Tool Loop 與背景摘要。"""

    def __init__(
        self,
        *,
        llm_provider: BaseLLMProvider | None,
        bg_llm_provider: BaseLLMProvider | None = None,
        max_tool_rounds: int = DEFAULT_MAX_TOOL_ROUNDS,
        recent_messages_limit: int = DEFAULT_RECENT_MESSAGES_LIMIT,
    ) -> None:
        self._llm = llm_provider
        self._bg_llm = bg_llm_provider or llm_provider
        self._max_tool_rounds = max(1, int(max_tool_rounds))
        self._recent_messages_limit = max(2, int(recent_messages_limit))
        self._tools = build_orchestrator_tools()

    @property
    def has_llm(self) -> bool:
        """是否已配置可用的主協調 LLM Provider。"""
        return self._llm is not None

    @property
    def tools(self) -> tuple[ToolSpec, ...]:
        """回傳協調層內部工具宣告清單。"""
        return self._tools

    def build_system_instruction(
        self,
        *,
        project: AgentProject,
        project_docs: Any | None = None,
        notes: Sequence[AgentNote] = (),
        recent_jobs: Sequence[AgentJob] = (),
        preferred_engine: AgentEngine | None = None,
        ops_context_summary: str = "",
    ) -> str:
        """嚴格依規格書第 3.2 節順序組裝技術協調層 System Instruction。"""
        sections: list[str] = [ORCHESTRATOR_BASE_SYSTEM_PROMPT]

        # 項目基本資訊
        project_meta = [
            "## 當前項目資訊",
            f"- 項目 ID：#{project.id}",
            f"- 標題：{project.title}",
            f"- 工作目錄（cwd）：{project.cwd}",
            f"- 目前狀態：{project.status}（{project.status_label_zh}）",
        ]
        if preferred_engine:
            project_meta.append(f"- 本輪使用者指定偏好引擎：{preferred_engine}")
        sections.append("\n".join(project_meta))

        # 1. 專案規範檔（AGENTS.md / PROGRESS.md）
        if project_docs is not None:
            doc_blocks: list[str] = []
            agents_md = str(getattr(project_docs, "agents_md", "") or "")
            progress_md = str(getattr(project_docs, "progress_md", "") or "")
            if agents_md.strip():
                doc_blocks.append(
                    f"### AGENTS.md（精簡前段）\n{agents_md.strip()[:2500]}"
                )
            if progress_md.strip():
                doc_blocks.append(
                    f"### PROGRESS.md（精簡前段）\n{progress_md.strip()[:2500]}"
                )
            if doc_blocks:
                sections.append("## 1. 專案規範與進度文件\n" + "\n\n".join(doc_blocks))

        # 2. 跨項目技術備忘（agent_notes）
        if notes:
            note_lines = [
                f"- [{note.scope}] {note.title}：{note.content}"
                for note in notes
            ]
            sections.append("## 2. 跨項目技術備忘（agent_notes）\n" + "\n".join(note_lines))

        # 3. 本項目滾動技術摘要（tech_summary）
        if project.tech_summary.strip():
            sections.append(
                f"## 3. 本項目滾動技術摘要\n{project.tech_summary.strip()}"
            )

        # 補充近期任務狀態（協助協調層掌握待審／執行中任務）
        if recent_jobs:
            job_lines = [
                f"- Job #{j.id} [{j.engine}] 狀態={j.status}"
                + (f"（風險：{j.risk_reason}）" if j.risk_reason else "")
                + (f"：{j.result_summary[:120]}" if j.result_summary else "")
                for j in recent_jobs[:5]
            ]
            sections.append("## 近期任務狀態\n" + "\n".join(job_lines))

        # 補充 Host Ops Bridge Docker 維運環境摘要（若有啟用）
        if ops_context_summary.strip():
            sections.append("## Docker 維運環境（Host Ops Bridge）\n" + ops_context_summary.strip())

        return "\n\n".join(sections)

    def build_messages(
        self,
        *,
        recent_messages: Sequence[AgentMessage],
        current_user_message: str | None = None,
    ) -> list[ChatMessage]:
        """將 `agent_messages` 轉為跨供應商相容的 `ChatMessage` 序列。"""
        chat_messages: list[ChatMessage] = []
        trimmed = list(recent_messages)[-self._recent_messages_limit :]

        for msg in trimmed:
            content = msg.content.strip()
            if not content:
                continue
            if msg.role == "user":
                chat_messages.append(ChatMessage.text("user", content))
            elif msg.role == "orchestrator":
                chat_messages.append(ChatMessage.text("assistant", content))
            elif msg.role == "worker":
                label = f"[執行引擎 {msg.engine or 'worker'} 回報]"
                chat_messages.append(ChatMessage.text("user", f"{label}\n{content}"))
            else:
                chat_messages.append(ChatMessage.text("user", f"[系統紀錄] {content}"))

        if current_user_message is not None and current_user_message.strip():
            chat_messages.append(ChatMessage.text("user", current_user_message.strip()))

        return chat_messages

    @staticmethod
    def build_worker_handoff_prompt(
        *,
        project: AgentProject,
        raw_prompt: str,
        notes: Sequence[AgentNote] = (),
        recent_messages: Sequence[AgentMessage] = (),
        is_rebuilt_workspace: bool = False,
    ) -> str:
        """組裝新開窗格或重建 Workspace 時注入給底層引擎的續聊脈絡前綴。"""
        context_parts: list[str] = []
        if is_rebuilt_workspace:
            context_parts.append(
                "【歷史項目續聊脈絡：請依據以下項目紀錄無縫接續】"
            )
        if project.tech_summary.strip():
            context_parts.append(f"## 項目技術摘要\n{project.tech_summary.strip()}")
        if notes:
            notes_text = "\n".join(f"- {n.title}: {n.content}" for n in notes[:8])
            context_parts.append(f"## 技術慣例備忘\n{notes_text}")
        if recent_messages:
            tail_lines = [
                f"- ({m.role}) {m.content.strip()[:220]}"
                for m in list(recent_messages)[-6:]
                if m.content.strip()
            ]
            if tail_lines:
                context_parts.append("## 近期對話重點\n" + "\n".join(tail_lines))

        if not context_parts:
            return raw_prompt.strip()
        return "\n\n".join(context_parts) + f"\n\n## 本次指派任務\n{raw_prompt.strip()}"

    async def run_turn(
        self,
        *,
        project: AgentProject,
        recent_messages: Sequence[AgentMessage],
        project_docs: Any | None = None,
        notes: Sequence[AgentNote],
        recent_jobs: Sequence[AgentJob],
        tool_executor: ToolExecutor,
        on_chunk: ChunkCallback,
        preferred_engine: AgentEngine | None = None,
        extra_tools: Sequence[ToolSpec] = (),
        ops_context_summary: str = "",
    ) -> OrchestratorTurnResult:
        """執行一輪技術協調 LLM 對話（支援串流輸出與有上限 Tool Loop）。"""
        if self._llm is None:
            raise RuntimeError("尚未設定可用的 LLM Provider，無法執行技術協調回覆")

        system_instruction = self.build_system_instruction(
            project=project,
            project_docs=project_docs,
            notes=notes,
            recent_jobs=recent_jobs,
            preferred_engine=preferred_engine,
            ops_context_summary=ops_context_summary,
        )
        # recent_messages 已包含本輪剛寫入的 user 訊息
        working_messages = self.build_messages(recent_messages=recent_messages)
        effective_tools = (*self._tools, *extra_tools) if extra_tools else self._tools

        collected_reply_parts: list[str] = []
        total_tool_calls = 0

        for round_idx in range(self._max_tool_rounds):
            is_last_round = round_idx == self._max_tool_rounds - 1
            options = LLMGenerateOptions(
                temperature=0.3,
                tools=None if is_last_round else effective_tools,
            )

            round_text_parts: list[str] = []
            round_tool_calls: list[ToolCall] = []
            round_raw_metadata: dict[str, Any] = {}

            with use_usage_context(slot="agent", feature="agent_orchestrator"):
                async for event in self._llm.stream_events(
                    working_messages,
                    system_instruction=system_instruction,
                    options=options,
                ):
                    if event.kind == "text_delta" and event.text:
                        round_text_parts.append(event.text)
                        collected_reply_parts.append(event.text)
                        await on_chunk(event.text)
                    elif event.kind == "tool_call" and event.tool_call is not None:
                        round_tool_calls.append(event.tool_call)
                        if event.raw_metadata:
                            round_raw_metadata.update(event.raw_metadata)

            if not round_tool_calls:
                break

            # 保留原生 raw_metadata（含 Gemini 3+ thought_signature）供下一輪回傳
            working_messages.append(
                ChatMessage.assistant_tool_calls(
                    round_tool_calls,
                    text="".join(round_text_parts),
                    raw_metadata=round_raw_metadata,
                )
            )

            for call in round_tool_calls:
                total_tool_calls += 1
                result = await tool_executor(call)
                working_messages.append(ChatMessage.from_tool_result(result))

        final_reply = "".join(collected_reply_parts).strip()
        if not final_reply and total_tool_calls > 0:
            # 工具迴圈耗盡（或最後一輪未產出文字）時，補發一次不帶 tools 的強制純文字總結呼叫，
            # 確保已查到的所有工具結果能完整整理回覆給使用者，不回傳空泛佔位句。
            summary_messages = [
                *working_messages,
                ChatMessage.text(
                    "user",
                    "請根據以上所有已取得的工具執行結果，直接用繁體中文條理整理並完整回覆使用者，不要再呼叫任何工具。",
                ),
            ]
            with use_usage_context(slot="agent", feature="agent_orchestrator"):
                async for event in self._llm.stream_events(
                    summary_messages,
                    system_instruction=system_instruction,
                    options=LLMGenerateOptions(temperature=0.3, tools=None),
                ):
                    if event.kind == "text_delta" and event.text:
                        collected_reply_parts.append(event.text)
                        await on_chunk(event.text)
            final_reply = "".join(collected_reply_parts).strip()

        if not final_reply:
            final_reply = "已處理完成本輪協調動作。"
            await on_chunk(final_reply)

        return OrchestratorTurnResult(
            reply_text=final_reply,
            tool_calls_count=total_tool_calls,
        )

    async def generate_summaries(
        self,
        *,
        project: AgentProject,
        new_messages: Sequence[AgentMessage],
    ) -> ProjectSummaryUpdate:
        """使用背景便宜模型（強制 `thinking_budget=0`）更新 `tech_summary` 與防 OOC `brief_for_chat`。"""
        if not new_messages:
            return ProjectSummaryUpdate(
                tech_summary=project.tech_summary,
                brief_for_chat=sanitize_brief_for_chat(
                    project.brief_for_chat,
                    fallback_title=project.title,
                ),
            )

        transcript_lines = [
            f"[{m.role}{f'/{m.engine}' if m.engine else ''}] {m.content.strip()[:400]}"
            for m in new_messages[-30:]
            if m.content.strip()
        ]
        user_prompt = (
            f"項目標題：{project.title}\n"
            f"目前狀態：{project.status_label_zh}\n"
            f"既有技術摘要：\n{project.tech_summary.strip() or '（無）'}\n\n"
            f"新增對話與事件紀錄：\n" + "\n".join(transcript_lines)
        )

        if self._bg_llm is not None:
            try:
                with use_usage_context(slot="background", feature="agent_orchestrator"):
                    raw = await self._bg_llm.generate(
                        [ChatMessage.text("user", user_prompt)],
                        system_instruction=SUMMARY_SYSTEM_PROMPT,
                        options=LLMGenerateOptions(
                            temperature=0.2,
                            max_output_tokens=600,
                            thinking_budget=0,
                        ),
                    )
                parsed = _extract_json_object(raw)
                if parsed is not None:
                    tech = str(parsed.get("tech_summary") or "").strip()
                    brief = str(parsed.get("brief_for_chat") or "").strip()
                    if tech or brief:
                        return ProjectSummaryUpdate(
                            tech_summary=tech or project.tech_summary,
                            brief_for_chat=sanitize_brief_for_chat(
                                brief or project.brief_for_chat,
                                fallback_title=project.title,
                            ),
                        )
            except Exception:
                # 背景摘要失敗絕不中斷主流程，優雅退回決定性精簡摘要
                pass

        # 離線或未配置 LLM 時的決定性降級摘要
        latest_user = next(
            (m.content.strip() for m in reversed(new_messages) if m.role == "user"),
            "",
        )
        latest_reply = next(
            (
                m.content.strip()
                for m in reversed(new_messages)
                if m.role in ("orchestrator", "worker")
            ),
            "",
        )
        merged_tech_parts = [
            part
            for part in (
                project.tech_summary.strip(),
                f"近期需求：{latest_user[:140]}" if latest_user else "",
                f"最新進度：{latest_reply[:160]}" if latest_reply else "",
            )
            if part
        ]
        fallback_tech = "\n".join(merged_tech_parts)[-800:]
        fallback_brief = sanitize_brief_for_chat(
            f"「{project.title}」目前{project.status_label_zh}，已有新的處理進度。",
            fallback_title=project.title,
        )
        return ProjectSummaryUpdate(
            tech_summary=fallback_tech,
            brief_for_chat=fallback_brief,
        )

    async def summarize_worker_output(
        self,
        *,
        project: AgentProject,
        job: AgentJob,
        raw_tail_text: str,
        failed: bool = False,
    ) -> str:
        """將子代理原始終端輸出整理為乾淨、無終端雜訊的結構化成果回覆（含防空轉假成功硬護欄）。"""
        cleaned_tail = strip_terminal_noise(raw_tail_text)

        # P0 硬護欄：若終端僅剩空白或啟動歡迎畫面（無實質執行證據），嚴禁交給摘要模型腦補成功
        if is_welcome_only_output(cleaned_tail):
            reason = (
                job.error_message
                if failed and job.error_message
                else "底層執行引擎停留在初始歡迎畫面，未偵測到實際指令執行紀錄或輸出數據（異常空轉）"
            )
            return (
                f"⚠️ 子代理 `{job.engine}`（任務 `#{job.id}`）**未實際執行指令**。\n"
                f"- **判定原因**：{reason}\n"
                f"- **建議處理**：請檢查底層窗格是否正常就緒，或改用直通／維運端點重新執行。"
            )

        status_label = "執行失敗或非預期結束" if failed else "窗格已結束（請嚴格依據實際輸出判斷成敗）"

        llm_for_report = self._bg_llm or self._llm
        if llm_for_report is not None and cleaned_tail:
            user_prompt = (
                f"項目標題：{project.title}\n"
                f"任務編號：#{job.id}（引擎：{job.engine}，狀態：{status_label}）\n"
                f"派送任務：{job.prompt_text.strip()[:400]}\n\n"
                f"子代理去雜訊後終端輸出：\n{cleaned_tail[-3000:]}"
            )
            try:
                with use_usage_context(slot="background", feature="agent_orchestrator"):
                    summary_text = await llm_for_report.generate(
                        [ChatMessage.text("user", user_prompt)],
                        system_instruction=WORKER_REPORT_SYSTEM_PROMPT,
                        options=LLMGenerateOptions(
                            temperature=0.2,
                            max_output_tokens=600,
                            thinking_budget=0,
                        ),
                    )
                polished = strip_terminal_noise(summary_text or "")
                if polished:
                    return polished
            except Exception:
                # 整理失敗時退回決定性精簡總結，絕不阻塞任務結案
                pass

        # 無 LLM 或呼叫失敗時的決定性乾淨回報（不含分隔線與費用列）
        fallback_status = "執行失敗或非預期結束" if failed else "已完成執行"
        header = f"子代理 `{job.engine}`（任務 `#{job.id}`）{fallback_status}。"
        if not cleaned_tail:
            if failed and job.error_message:
                return f"{header}\n- **原因**：{job.error_message}"
            return header
        preview_lines = [ln.strip() for ln in cleaned_tail.splitlines() if ln.strip()][-6:]
        preview = "\n".join(f"- {ln[:160]}" for ln in preview_lines)
        return f"{header}\n**重點輸出**：\n{preview}"
