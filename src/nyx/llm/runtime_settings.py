"""執行期動態開關持久化存儲（存放於 `data/llm_ops.db` 的 `runtime_settings` 表）。

管理兩個免重啟即時切換的系統開關：
1. `trend_radar_enabled`（預設讀取 `.env` 的 `ENABLE_TREND_RADAR`）
   - 關閉時跳過 `TrendRadarScheduler` 排程（0 LLM 呼叫、0 外部抓取、停止 `trend_topics` 迷因庫時間權重衰減）、
     `POST /api/trends/refresh` 回傳已停用不消耗 API、且 `ChatService` Retrieval Gate 跳過外部迷因詞典查詢。
2. `standby_mode_enabled`（預設 `false`）與 `standby_started_at`（UTC ISO-8601）
   - 開啟時凍結 `DreamCycle` 的日記生成與所有 `core_memory` 時間權重衰減；
     若此時 `trend_radar_enabled = true`，外部迷因熱度榜的抓取與衰減仍照常執行。
   - 解除掛機（`true -> false`）時計算 `delta = now_utc - standby_started_at`，
     將所有 `status='active'` 的 `core_memory.last_mentioned_at` 往後平移相同時間差並立即清空 `standby_started_at`。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
from typing import Any

from nyx.llm.ops_db import LLMOpsDatabase

KEY_TREND_RADAR_ENABLED = "trend_radar_enabled"
KEY_STANDBY_MODE_ENABLED = "standby_mode_enabled"
KEY_STANDBY_STARTED_AT = "standby_started_at"
KEY_AGY_MODEL = "agy_model"
KEY_AGY_EFFORT = "agy_effort"
KEY_TTS_CONFIG_OVERRIDES = "tts_config_overrides"

ALLOWED_TTS_OVERRIDE_KEYS: frozenset[str] = frozenset({
    "tts_enabled",
    "tts_provider",
    "tts_fallback_provider",
    "tts_base_url",
    "tts_openai_base_url",
    "tts_openai_model",
    "tts_openai_voice",
})

ALLOWED_AGY_EFFORTS: frozenset[str] = frozenset({"", "none", "low", "medium", "high", "xhigh", "max"})

MemoryShiftCallback = Callable[[timedelta, datetime], Awaitable[int]]


def _parse_bool(raw: str | None, *, default: bool) -> bool:
    if raw is None:
        return default
    cleaned = raw.strip().lower()
    if cleaned in ("true", "1", "yes", "on"):
        return True
    if cleaned in ("false", "0", "no", "off"):
        return False
    return default


def _normalize_utc(dt: datetime | None) -> datetime:
    current = dt if dt is not None else datetime.now(UTC)
    if current.tzinfo is None:
        return current.replace(tzinfo=UTC)
    return current.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class RuntimeSettingsSnapshot:
    """執行期開關的不可變快照（供零 I/O 即時讀取與 API 序列化）。"""

    trend_radar_enabled: bool
    standby_mode_enabled: bool
    standby_started_at: str | None
    updated_at: str
    agy_model: str = ""
    agy_effort: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "trend_radar_enabled": self.trend_radar_enabled,
            "standby_mode_enabled": self.standby_mode_enabled,
            "standby_started_at": self.standby_started_at or None,
            "agy_model": self.agy_model,
            "agy_effort": self.agy_effort,
            "updated_at": self.updated_at,
        }


class RuntimeSettingsStore:
    """管理 `llm_ops.db` 中 `runtime_settings` 的讀寫與掛機解除時間平移補償。"""

    def __init__(
        self,
        db: LLMOpsDatabase,
        *,
        default_trend_radar_enabled: bool = True,
        default_standby_mode_enabled: bool = False,
        default_agy_model: str = "",
        default_agy_effort: str = "",
        on_standby_resume: MemoryShiftCallback | None = None,
    ) -> None:
        self._db = db
        self._default_trend_radar_enabled = bool(default_trend_radar_enabled)
        self._default_standby_mode_enabled = bool(default_standby_mode_enabled)
        self._default_agy_model = str(default_agy_model or "").strip()
        eff = str(default_agy_effort or "").strip().lower()
        self._default_agy_effort = eff if eff in ALLOWED_AGY_EFFORTS else ""
        self._on_standby_resume = on_standby_resume
        self._tts_overrides: dict[str, Any] = {}
        self._snapshot = RuntimeSettingsSnapshot(
            trend_radar_enabled=self._default_trend_radar_enabled,
            standby_mode_enabled=self._default_standby_mode_enabled,
            standby_started_at=None,
            agy_model=self._default_agy_model,
            agy_effort=self._default_agy_effort,
            updated_at=_normalize_utc(None).isoformat(),
        )

    @property
    def snapshot(self) -> RuntimeSettingsSnapshot:
        return self._snapshot

    def is_trend_radar_enabled(self) -> bool:
        return self._snapshot.trend_radar_enabled

    def is_standby_mode_enabled(self) -> bool:
        return self._snapshot.standby_mode_enabled

    async def initialize(self, *, now: datetime | None = None) -> RuntimeSettingsSnapshot:
        """從資料庫載入既有設定；若無紀錄則寫入預設值。"""
        now_iso = _normalize_utc(now).isoformat()
        conn = self._db.connection
        cursor = await conn.execute("SELECT key, value, updated_at FROM runtime_settings")
        rows = await cursor.fetchall()
        kv: dict[str, str] = {str(r["key"]): str(r["value"]) for r in rows}
        latest_updated = max((str(r["updated_at"]) for r in rows), default=now_iso)

        to_seed: list[tuple[str, str, str]] = []
        if KEY_TREND_RADAR_ENABLED not in kv:
            val = "true" if self._default_trend_radar_enabled else "false"
            kv[KEY_TREND_RADAR_ENABLED] = val
            to_seed.append((KEY_TREND_RADAR_ENABLED, val, now_iso))
        if KEY_STANDBY_MODE_ENABLED not in kv:
            val = "true" if self._default_standby_mode_enabled else "false"
            kv[KEY_STANDBY_MODE_ENABLED] = val
            to_seed.append((KEY_STANDBY_MODE_ENABLED, val, now_iso))
        if KEY_STANDBY_STARTED_AT not in kv:
            started_val = now_iso if _parse_bool(kv[KEY_STANDBY_MODE_ENABLED], default=False) else ""
            kv[KEY_STANDBY_STARTED_AT] = started_val
            to_seed.append((KEY_STANDBY_STARTED_AT, started_val, now_iso))
        if KEY_AGY_MODEL not in kv:
            kv[KEY_AGY_MODEL] = self._default_agy_model
            to_seed.append((KEY_AGY_MODEL, self._default_agy_model, now_iso))
        if KEY_AGY_EFFORT not in kv:
            kv[KEY_AGY_EFFORT] = self._default_agy_effort
            to_seed.append((KEY_AGY_EFFORT, self._default_agy_effort, now_iso))

        if to_seed:
            await conn.executemany(
                "INSERT OR IGNORE INTO runtime_settings (key, value, updated_at) VALUES (?, ?, ?)",
                to_seed,
            )
            await conn.commit()

        started_raw = kv.get(KEY_STANDBY_STARTED_AT, "").strip()
        raw_effort = kv.get(KEY_AGY_EFFORT, "").strip().lower()
        raw_tts_overrides = kv.get(KEY_TTS_CONFIG_OVERRIDES, "").strip()
        parsed_tts: dict[str, Any] = {}
        if raw_tts_overrides:
            try:
                loaded = json.loads(raw_tts_overrides)
                if isinstance(loaded, dict):
                    parsed_tts = {
                        k: v for k, v in loaded.items() if k in ALLOWED_TTS_OVERRIDE_KEYS
                    }
            except json.JSONDecodeError:
                parsed_tts = {}
        self._tts_overrides = parsed_tts
        self._snapshot = RuntimeSettingsSnapshot(
            trend_radar_enabled=_parse_bool(
                kv.get(KEY_TREND_RADAR_ENABLED),
                default=self._default_trend_radar_enabled,
            ),
            standby_mode_enabled=_parse_bool(
                kv.get(KEY_STANDBY_MODE_ENABLED),
                default=self._default_standby_mode_enabled,
            ),
            standby_started_at=started_raw or None,
            agy_model=kv.get(KEY_AGY_MODEL, "").strip(),
            agy_effort=raw_effort if raw_effort in ALLOWED_AGY_EFFORTS else "",
            updated_at=latest_updated,
        )
        return self._snapshot

    async def update(
        self,
        *,
        trend_radar_enabled: bool | None = None,
        standby_mode_enabled: bool | None = None,
        agy_model: str | None = None,
        agy_effort: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """更新執行期開關並持久化；解除掛機時觸發核心記憶時間平移並清空 `standby_started_at`。"""
        now_utc = _normalize_utc(now)
        now_iso = now_utc.isoformat()
        prev = self._snapshot

        next_trend = prev.trend_radar_enabled if trend_radar_enabled is None else bool(trend_radar_enabled)
        next_standby = prev.standby_mode_enabled if standby_mode_enabled is None else bool(standby_mode_enabled)
        next_started_at = prev.standby_started_at
        next_agy_model = prev.agy_model if agy_model is None else str(agy_model).strip()
        if agy_effort is None:
            next_agy_effort = prev.agy_effort
        else:
            cleaned_eff = str(agy_effort).strip().lower()
            if cleaned_eff not in ALLOWED_AGY_EFFORTS:
                raise ValueError(f"不支援的 agy_effort：{agy_effort}")
            next_agy_effort = cleaned_eff
        compensated_count = 0
        compensated_seconds = 0.0

        # 狀態轉換：false -> true（進入掛機，記錄 UTC 起始時間）
        if not prev.standby_mode_enabled and next_standby:
            next_started_at = now_iso

        # 狀態轉換：true -> false（解除掛機，平移所有 active 核心記憶並立即清空 standby_started_at）
        if prev.standby_mode_enabled and not next_standby:
            if prev.standby_started_at:
                try:
                    started_dt = _normalize_utc(datetime.fromisoformat(prev.standby_started_at))
                    delta = now_utc - started_dt
                    if delta.total_seconds() > 0:
                        compensated_seconds = delta.total_seconds()
                        if self._on_standby_resume is not None:
                            compensated_count = await self._on_standby_resume(delta, now_utc)
                except ValueError:
                    pass
            # 平移完成後立刻清空 standby_started_at 防止重複平移
            next_started_at = None

        conn = self._db.connection
        await conn.executemany(
            """
            INSERT INTO runtime_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            [
                (KEY_TREND_RADAR_ENABLED, "true" if next_trend else "false", now_iso),
                (KEY_STANDBY_MODE_ENABLED, "true" if next_standby else "false", now_iso),
                (KEY_STANDBY_STARTED_AT, next_started_at or "", now_iso),
                (KEY_AGY_MODEL, next_agy_model, now_iso),
                (KEY_AGY_EFFORT, next_agy_effort, now_iso),
            ],
        )
        await conn.commit()

        self._snapshot = RuntimeSettingsSnapshot(
            trend_radar_enabled=next_trend,
            standby_mode_enabled=next_standby,
            standby_started_at=next_started_at,
            agy_model=next_agy_model,
            agy_effort=next_agy_effort,
            updated_at=now_iso,
        )
        result = self._snapshot.to_dict()
        result["compensated_memories"] = compensated_count
        result["compensated_seconds"] = round(compensated_seconds, 2)
        return result

    def get_tts_overrides(self) -> dict[str, Any]:
        """取得已持久化的 TTS 執行期覆寫設定（若尚未透過 UI 儲存則回傳空字典）。"""
        return dict(self._tts_overrides)

    async def save_tts_overrides(
        self,
        overrides: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """將 TTS 主／備援與端點設定持久化至 `runtime_settings`，確保重啟後不重置。"""
        now_iso = _normalize_utc(now).isoformat()
        cleaned = {
            k: v for k, v in overrides.items() if k in ALLOWED_TTS_OVERRIDE_KEYS
        }
        payload_json = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))
        conn = self._db.connection
        await conn.execute(
            """
            INSERT INTO runtime_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (KEY_TTS_CONFIG_OVERRIDES, payload_json, now_iso),
        )
        await conn.commit()
        self._tts_overrides = cleaned
        return dict(cleaned)
