"""Nyx 系統設定模組。

集中管理環境變數（.env）、資料路徑與多模態 LLM Provider 參數。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 專案根目錄（相對於本檔案 src/nyx/config.py 往上兩層）
DEFAULT_PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Nyx 核心應用程式設定。

    採雙設定檔架構：先讀取一般設定 `.env`，再讀取機密金鑰 `.env.secrets`
    （`.env.secrets` 會覆蓋 `.env`，系統環境變數則保有最高優先權）。
    """

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.secrets"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- 路徑設定 ---
    project_root: Path = Field(
        default=DEFAULT_PROJECT_ROOT,
        description="專案根目錄，用於解析相對路徑",
    )
    characters_dir: Path = Field(
        default=Path("characters"),
        description="TOML 角色卡存放資料夾",
    )
    db_path: Path = Field(
        default=Path("data/nyx.db"),
        description="SQLite 記憶庫檔案路徑",
    )
    llm_ops_db_path: Path = Field(
        default=Path("data/llm_ops.db"),
        description="獨立 LLM 維運與 Token 計量 SQLite 資料庫路徑（與 nyx.db / agent.db 物理分檔）",
    )
    media_dir: Path = Field(
        default=Path("data/media"),
        description="多模態媒體檔案（圖片/音訊）存放資料夾",
    )

    # --- LLM 通用設定 ---
    llm_provider: Literal["gemini", "openai_compatible"] = Field(
        default="gemini",
        description="預設使用的 LLM 供應商（gemini 或 openai_compatible）",
    )
    llm_temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
        description="LLM 生成溫度參數",
    )
    history_window_size: int = Field(
        default=20,
        ge=1,
        le=200,
        description="組裝對話歷史時最多載入的近期訊息則數",
    )

    # --- Gemini Provider 設定 ---
    gemini_api_key: str = Field(
        default="",
        repr=False,
        description="Google Gemini API 金鑰（僅從 .env.secrets 讀取，禁止印出明文）",
    )
    gemini_model: str = Field(
        default="gemini-3.8-flash",
        description="預設 Gemini 主對話模型名稱",
    )
    gemini_bg_model: str = Field(
        default="",
        description="選填：背景任務（滾動摘要／萃取／日記）專用之低價 Gemini 模型（如 gemini-3.5-flash-lite）；留空則沿用 gemini_model",
    )
    gemini_thinking_budget: int | None = Field(
        default=0,
        ge=0,
        description="Gemini 思考 token 預算（預設 0 以關閉／降至最低思考，減少日常對話首字延遲）",
    )
    gemini_thinking_level: Literal["minimal", "low", "medium", "high"] | None = Field(
        default=None,
        description="Gemini 3+ 思考等級（minimal / low / medium / high）；若設定則優先於 thinking_budget",
    )

    # --- OpenAI 相容 Provider 設定（支援 OpenAI / OpenRouter / DeepSeek / LM Studio / Ollama） ---
    openai_api_key: str = Field(
        default="",
        repr=False,
        description="OpenAI 或相容服務的 API 金鑰（僅從 .env.secrets 讀取，禁止印出明文）",
    )
    openai_base_url: str = Field(
        default="https://api.openai.com/v1",
        description="OpenAI 相容服務的 API Base URL",
    )
    openai_model: str = Field(
        default="gpt-4o-mini",
        description="OpenAI 相容服務預設主對話模型名稱",
    )
    openai_bg_model: str = Field(
        default="",
        description="選填：背景任務專用之低價 OpenAI 相容模型；留空則沿用 openai_model",
    )
    openai_supports_image: bool = Field(
        default=True,
        description="目前的 OpenAI 相容模型是否支援圖片輸入（不支援時將自動降級為文字提示）",
    )
    openai_supports_audio: bool = Field(
        default=False,
        description="目前的 OpenAI 相容模型是否支援音訊輸入（不支援時將自動降級為文字提示）",
    )

    # --- 日常工具與迷因熱度雷達一般設定（非機密） ---
    enable_web_tools: bool = Field(
        default=True,
        description="是否啟用主 Agent 唯讀日常上網工具（搜尋／讀網頁／熱點／天氣）",
    )
    default_location_name: str = Field(
        default="台北",
        description="查詢天氣時未指定地點之預設城市名稱",
    )
    default_latitude: float = Field(
        default=25.0330,
        ge=-90.0,
        le=90.0,
        description="預設城市緯度（Open-Meteo 免費天氣查詢用）",
    )
    default_longitude: float = Field(
        default=121.5654,
        ge=-180.0,
        le=180.0,
        description="預設城市經度（Open-Meteo 免費天氣查詢用）",
    )
    enable_trend_radar: bool = Field(
        default=True,
        description="是否啟用每日錯峰迷因與熱點背景雷達排程（只記不入腦，與角色記憶隔離）",
    )
    trend_radar_schedule: str = Field(
        default="11:30,21:30",
        description="每日錯峰觸發時間清單（24 小時制 HH:MM，逗號分隔，預設避開 03:30 DreamCycle）",
    )
    trend_radar_categories: str = Field(
        default="tw_meme,acg,ai_tech",
        description="迷因雷達預設追蹤分類（逗號分隔：tw_meme / acg / ai_tech）",
    )

    # --- NAS 唯讀監控一般設定（非機密，皆為唯讀路徑或內部代理位址） ---
    enable_nas_tools: bool = Field(
        default=True,
        description="是否啟用主 Agent 的 NAS 唯讀監控工具（get_nas_health / get_docker_status / get_nas_storage_and_jobs）",
    )
    nas_procfs_path: str = Field(
        default="",
        description="選填：Docker 容器內掛載宿主機 /proc 的唯讀路徑（如 /host/proc；留空則用本機預設）",
    )
    nas_hwmon_path: str = Field(
        default="/sys/class/hwmon",
        description="Linux hwmon 溫度感測器唯讀路徑",
    )
    nas_thermal_path: str = Field(
        default="/sys/class/thermal",
        description="Linux thermal_zone 溫度感測器唯讀路徑",
    )
    nas_disk_mounts: str = Field(
        default="",
        description="選填：要監控的磁碟掛載點清單，格式為 label=path（逗號分隔，如 root=/host/rootfs,srv=/host/srv,tank=/host/tank）",
    )
    nas_docker_proxy_url: str = Field(
        default="",
        description="選填：內部唯讀 docker-socket-proxy 位址（如 http://docker-proxy:2375；留空則回報未啟用）",
    )
    nas_host_health_path: Path = Field(
        default=Path("data/host_health.json"),
        description="宿主機定時寫入的唯讀 ZFS/Sanoid/SMART 狀態快照 JSON 路徑",
    )

    # --- TTS 語音合成側車一般設定（非機密，預設關閉以免離線開發試圖連線） ---
    tts_provider: Literal["gpt_sovits", "genie", "openai_compat", "disabled"] = Field(
        default="gpt_sovits",
        description="主 TTS 供應商類型（gpt_sovits / genie / openai_compat / disabled）；當 tts_enabled=false 時自動降級為 disabled",
    )
    tts_fallback_provider: Literal["openai_compat", "disabled"] = Field(
        default="disabled",
        description="主 TTS 離線或單句合成失敗時自動切換之備援供應商（openai_compat / disabled）",
    )
    tts_enabled: bool = Field(
        default=False,
        description="是否啟用 TTS 語音合成整合（需同時設定對應端點位址）",
    )
    tts_base_url: str = Field(
        default="",
        description="主 TTS 服務基底位址（例如官方 GPT-SoVITS http://127.0.0.1:9880 或 Genie-TTS http://127.0.0.1:8810）",
    )
    tts_gpt_sovits_text_lang: str = Field(
        default="zh",
        description="GPT-SoVITS 預設待合成語種（如 zh / ja / en / all_zh / auto）",
    )
    tts_gpt_sovits_prompt_lang: str = Field(
        default="zh",
        description="GPT-SoVITS 預設參考音檔語種",
    )
    tts_gpt_sovits_text_split_method: str = Field(
        default="cut5",
        description="GPT-SoVITS 預設切句方法（如 cut0~cut5）",
    )
    tts_gpt_sovits_repetition_penalty: float = Field(
        default=1.35,
        ge=0.5,
        le=3.0,
        description="GPT-SoVITS 預設 T2S 重複懲罰係數",
    )
    tts_openai_base_url: str = Field(
        default="",
        description="OpenAI 相容 TTS 專用基底位址（如 https://api.openai.com/v1 或 http://127.0.0.1:8880/v1；主供應商即為 openai_compat 且此欄留空時回退使用 TTS_BASE_URL）",
    )
    tts_openai_model: str = Field(
        default="tts-1",
        description="OpenAI 相容 TTS 使用的模型名稱",
    )
    tts_openai_voice: str = Field(
        default="alloy",
        description="OpenAI 相容 TTS 預設聲線名稱",
    )
    tts_openai_api_key_ref: str = Field(
        default="OPENAI_API_KEY",
        description="OpenAI 相容 TTS 所參考之 .env.secrets 金鑰環境變數名稱",
    )
    tts_timeout_seconds: float = Field(
        default=12.0,
        gt=0.5,
        le=60.0,
        description="單句語音合成請求逾時秒數（逾時自動發送 tts_fallback 降級純文字）",
    )
    tts_health_timeout_seconds: float = Field(
        default=0.8,
        gt=0.1,
        le=10.0,
        description="TTS /health 快速探測逾時秒數（低延遲判斷是否處於夜間卸載）",
    )
    tts_health_cache_seconds: float = Field(
        default=10.0,
        ge=0.0,
        le=120.0,
        description="TTS 健康狀態快取秒數（避免每句重複探測）",
    )
    tts_audio_cache_ttl_seconds: float = Field(
        default=60.0,
        gt=5.0,
        le=600.0,
        description="單句合成音訊短效記憶體快取存活秒數",
    )

    # --- AgentHost 與 Herdr Bridge 設定（非機密放 .env，驗證權杖僅放 .env.secrets） ---
    enable_agent_tools: bool = Field(
        default=True,
        description="是否啟用日常角色的 Agent 項目交接（handoff_to_agent_project）與防 OOC 唯讀摘要工具（get_agent_projects_summary）",
    )
    agent_db_path: Path = Field(
        default=Path("data/agent.db"),
        description="獨立 AgentHost SQLite 資料庫路徑（與角色記憶 nyx.db 徹底分檔隔離）",
    )
    agent_bridge_url: str = Field(
        default="",
        description="選填：Debian 宿主機 Herdr Bridge 內部服務位址（如 http://127.0.0.1:18765；留空則離線降級）",
    )
    agent_bridge_token: str = Field(
        default="",
        repr=False,
        description="Herdr Bridge Bearer 驗證權杖（僅從 .env.secrets 讀取，禁止印出明文）",
    )
    agent_allowed_cwds: str = Field(
        default="",
        description="選填：允許 Agent 操作的專案目錄白名單（逗號分隔，如 /srv/docker/compose/nyx,/path/to/your/projects）",
    )
    agent_workspace_idle_minutes: int = Field(
        default=60,
        ge=1,
        le=1440,
        description="Herdr Workspace 閒置自動回收時間門檻（分鐘）",
    )
    agent_extra_risk_patterns: str = Field(
        default="",
        description="選填：自訂額外高風險指令黑名單正規表示式（多組請以換行或 ;; 分隔）",
    )

    # --- YouTube 影片下載、AI 字幕翻譯與摘要管線設定（金鑰僅放 .env.secrets） ---
    enable_youtube_tools: bool = Field(
        default=True,
        description="是否啟用主 Agent 的 YouTube 下載翻譯排程（queue_youtube_video）與影片大意查詢（query_youtube_notes）工具",
    )
    groq_api_key: str = Field(
        default="",
        repr=False,
        description="Groq Whisper ASR API 金鑰（僅從 .env.secrets 讀取，禁止印出明文）",
    )
    groq_whisper_model: str = Field(
        default="whisper-large-v3",
        description="Groq Whisper ASR 模型名稱（預設 whisper-large-v3，抗漏聽與日文合成語音表現較穩，可覆寫）",
    )
    youtube_output_dir: Path = Field(
        default=Path("data/youtube"),
        description="YouTube 零轉碼封裝成品 .mkv 輸出目錄（可透過 YOUTUBE_OUTPUT_DIR 覆寫）",
    )
    youtube_daily_video_limit: int = Field(
        default=10,
        ge=1,
        le=200,
        description="每日允許排程處理的 YouTube 影片上限（獨立於既有 DailyLLMBudgetGuard）",
    )

    def _resolve_path(self, target: Path) -> Path:
        """若路徑為相對路徑，則以 project_root 為基準解析為絕對路徑。"""
        if target.is_absolute():
            return target
        return (self.project_root / target).resolve()

    @property
    def resolved_characters_dir(self) -> Path:
        """取得解析後的角色卡資料夾絕對路徑。"""
        return self._resolve_path(self.characters_dir)

    @property
    def resolved_db_path(self) -> Path:
        """取得解析後的 SQLite 資料庫絕對路徑。"""
        return self._resolve_path(self.db_path)

    @property
    def resolved_llm_ops_db_path(self) -> Path:
        """取得解析後的獨立 LLM 維運 SQLite 資料庫絕對路徑。"""
        return self._resolve_path(self.llm_ops_db_path)

    @property
    def resolved_media_dir(self) -> Path:
        """取得解析後的媒體檔案存放資料夾絕對路徑。"""
        return self._resolve_path(self.media_dir)

    @property
    def resolved_nas_host_health_path(self) -> Path:
        """取得解析後的宿主機 ZFS/Sanoid/SMART 狀態快照 JSON 絕對路徑。"""
        return self._resolve_path(self.nas_host_health_path)

    @property
    def resolved_agent_db_path(self) -> Path:
        """取得解析後的獨立 AgentHost SQLite 資料庫絕對路徑。"""
        return self._resolve_path(self.agent_db_path)

    @property
    def resolved_youtube_output_dir(self) -> Path:
        """取得解析後的 YouTube 成品輸出資料夾路徑。"""
        return self._resolve_path(self.youtube_output_dir)

    @property
    def parsed_agent_allowed_cwds(self) -> list[str]:
        """解析逗號分隔的白名單專案目錄清單（去除空白與空項）。"""
        return [item.strip() for item in self.agent_allowed_cwds.split(",") if item.strip()]

    @property
    def parsed_agent_extra_risk_patterns(self) -> list[str]:
        """解析額外高風險指令正規表示式清單（支援換行或 ;; 分隔）。"""
        raw = self.agent_extra_risk_patterns.replace(";;", "\n")
        return [line.strip() for line in raw.splitlines() if line.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """取得快取的系統設定實例。"""
    return Settings()
