"""TTS 容器生命週期控制器（五態狀態機、Readiness Poll、閒置自動休眠與待機連動）。"""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from nyx.ops.client import OpsBridgeClient, OpsBridgeConflictError, OpsBridgeError
from nyx.tts.base import BaseTTSProvider, FallbackTTSProvider

if TYPE_CHECKING:
    from nyx.config import Settings

logger = logging.getLogger("nyx.tts.lifecycle")

ContainerState = Literal["unmanaged", "stopped", "starting", "running", "stopping", "error"]
PowerAction = Literal["start", "stop", "restart"]


class TTSLifecycleError(RuntimeError):
    """TTS 容器生命週期控制基礎錯誤。"""

    def __init__(self, message: str, *, status_code: int, error_code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class TTSLifecycleDisabledError(TTSLifecycleError):
    """未啟用 TTS 生命週期管理。"""

    def __init__(self, message: str = "TTS 容器生命週期管理未啟用（請檢查 OPS_BRIDGE_URL 與 TTS_LIFECYCLE_MODE）") -> None:
        super().__init__(message, status_code=503, error_code="TTS_LIFECYCLE_DISABLED")


class TTSContainerTransitioningError(TTSLifecycleError):
    """容器正處於啟動或停止過渡期，拒絕衝突操作。"""

    def __init__(self, state: str) -> None:
        super().__init__(
            f"TTS 容器目前正處於 {state} 過渡狀態，請稍後再試。",
            status_code=409,
            error_code="TTS_CONTAINER_TRANSITIONING",
        )


class TTSContainerConflictError(TTSLifecycleError):
    """宿主機 Ops Bridge 回報容器互斥鎖衝突（HTTP 409），絕不破壞 TTS 狀態機。"""

    def __init__(self, message: str, *, error_code: str = "CONTAINER_OPERATION_CONFLICT") -> None:
        super().__init__(message, status_code=409, error_code=error_code)


class TTSContainerTimeoutError(TTSLifecycleError):
    """同步等待容器就緒逾時。"""

    def __init__(self, message: str = "等待 TTS 容器就緒逾時") -> None:
        super().__init__(message, status_code=504, error_code="TTS_CONTAINER_TIMEOUT")


class TTSOpsBridgeUnavailableError(TTSLifecycleError):
    """無法透過 Ops Bridge 操作容器。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=503, error_code="OPS_BRIDGE_UNAVAILABLE")


@dataclass(frozen=True, slots=True)
class TTSLifecycleSnapshot:
    """TTS 容器生命週期即時狀態快照。"""

    lifecycle_managed: bool
    container_state: ContainerState
    last_active_at: str | None = None
    auto_sleep_sec: int = 0
    startup_error: str | None = None
    auto_slept: bool = False

    def to_status_fields(self) -> dict[str, Any]:
        return {
            "lifecycle_managed": self.lifecycle_managed,
            "container_state": self.container_state,
            "last_active_at": self.last_active_at,
            "auto_sleep_sec": self.auto_sleep_sec,
            "startup_error": self.startup_error,
        }


def _iso_from_epoch(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=UTC).isoformat()


def _extract_primary_tts_provider(provider: BaseTTSProvider | None) -> BaseTTSProvider | None:
    """若 TTS provider 外層包裝了 FallbackTTSProvider，取出主 provider 以免誤判備援在線為容器就緒。"""
    if isinstance(provider, FallbackTTSProvider):
        return provider._primary
    return provider


class BaseTTSLifecycleController(ABC):
    """可抽換的 TTS 容器生命週期控制介面。"""

    @property
    @abstractmethod
    def lifecycle_managed(self) -> bool:
        """是否已納管 TTS 容器生命週期。"""

    @property
    @abstractmethod
    def container_state(self) -> ContainerState:
        """目前容器狀態。"""

    @abstractmethod
    def snapshot(self) -> TTSLifecycleSnapshot:
        """取得目前即時狀態快照。"""

    @abstractmethod
    async def refresh_state(self) -> TTSLifecycleSnapshot:
        """向底層同步一次實際容器狀態（絕不拋錯）。"""

    @abstractmethod
    async def power(
        self,
        action: PowerAction,
        *,
        wait: bool = False,
        timeout_sec: float = 30.0,
    ) -> TTSLifecycleSnapshot:
        """執行 start / stop / restart 控制。"""

    @abstractmethod
    async def ensure_started(self, *, character_id: str | None = None) -> TTSLifecycleSnapshot:
        """非同步確保容器已開始喚醒（已啟動或啟動中則冪等返回，不阻塞呼叫者）。"""

    @abstractmethod
    async def stop_for_standby(self) -> None:
        """待機模式啟動時背景停止容器（失敗僅記錄日誌，不拋錯）。"""

    def mark_active(self, *, character_id: str | None = None) -> None:
        """更新最後活躍時間與目前活躍角色（供閒置計時與喚醒預熱使用）。"""

    def begin_synthesis(self) -> None:
        """標記一筆語音合成任務開始（防止閒置檢查誤停）。"""

    def end_synthesis(self, *, succeeded: bool = True, character_id: str | None = None) -> None:
        """標記一筆語音合成任務結束。"""

    async def start_background_tasks(self) -> None:
        """啟動背景閒置監控排程（若有）。"""
        return None

    async def close(self) -> None:
        """清理背景任務資源。"""
        return None


class DisabledTTSLifecycleController(BaseTTSLifecycleController):
    """未啟用容器生命週期管理時的優雅降級實作。"""

    def __init__(self, *, reason: str = "TTS 容器生命週期管理未啟用") -> None:
        self._reason = reason

    @property
    def lifecycle_managed(self) -> bool:
        return False

    @property
    def container_state(self) -> ContainerState:
        return "unmanaged"

    def snapshot(self) -> TTSLifecycleSnapshot:
        return TTSLifecycleSnapshot(
            lifecycle_managed=False,
            container_state="unmanaged",
            last_active_at=None,
            auto_sleep_sec=0,
            startup_error=None,
            auto_slept=False,
        )

    async def refresh_state(self) -> TTSLifecycleSnapshot:
        return self.snapshot()

    async def power(
        self,
        action: PowerAction,
        *,
        wait: bool = False,
        timeout_sec: float = 30.0,
    ) -> TTSLifecycleSnapshot:
        raise TTSLifecycleDisabledError(self._reason)

    async def ensure_started(self, *, character_id: str | None = None) -> TTSLifecycleSnapshot:
        return self.snapshot()

    async def stop_for_standby(self) -> None:
        return None


class OpsBridgeTTSLifecycleController(BaseTTSLifecycleController):
    """透過 Host Ops Bridge 管理 Genie-TTS 容器生命週期的完整五態狀態機。"""

    def __init__(
        self,
        *,
        ops_client: OpsBridgeClient,
        tts_provider_getter: Callable[[], BaseTTSProvider | None],
        service_id: str = "genie_tts",
        idle_stop_sec: int = 1800,
        startup_timeout_sec: float = 45.0,
        poll_interval_sec: float = 1.0,
        idle_check_interval_sec: float = 30.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ops = ops_client
        self._tts_provider_getter = tts_provider_getter
        self._service_id = service_id.strip() or "genie_tts"
        self._idle_stop_sec = max(0, int(idle_stop_sec))
        self._startup_timeout_sec = max(1.0, float(startup_timeout_sec))
        self._poll_interval_sec = max(0.01, float(poll_interval_sec))
        self._idle_check_interval_sec = max(0.05, float(idle_check_interval_sec))
        self._clock = clock or time.time

        self._lock = asyncio.Lock()
        self._state: ContainerState = "stopped"
        self._last_active_epoch: float | None = None
        self._startup_error: str | None = None
        self._auto_slept: bool = False
        self._active_character_id: str | None = None
        self._in_flight_syntheses: int = 0

        self._readiness_task: asyncio.Task[None] | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._closed: bool = False

    @property
    def lifecycle_managed(self) -> bool:
        return True

    @property
    def container_state(self) -> ContainerState:
        return self._state

    @property
    def auto_slept(self) -> bool:
        return self._auto_slept

    def snapshot(self) -> TTSLifecycleSnapshot:
        return TTSLifecycleSnapshot(
            lifecycle_managed=True,
            container_state=self._state,
            last_active_at=_iso_from_epoch(self._last_active_epoch),
            auto_sleep_sec=self._idle_stop_sec,
            startup_error=self._startup_error,
            auto_slept=self._auto_slept,
        )

    def mark_active(self, *, character_id: str | None = None) -> None:
        self._last_active_epoch = self._clock()
        if character_id:
            self._active_character_id = character_id

    def begin_synthesis(self) -> None:
        self._in_flight_syntheses += 1

    def end_synthesis(self, *, succeeded: bool = True, character_id: str | None = None) -> None:
        self._in_flight_syntheses = max(0, self._in_flight_syntheses - 1)
        if succeeded:
            self.mark_active(character_id=character_id)

    async def refresh_state(self) -> TTSLifecycleSnapshot:
        """向 Ops Bridge 查詢一次容器狀態；若正處於 starting/stopping 過渡期則保留過渡態。"""
        async with self._lock:
            if self._state in ("starting", "stopping"):
                return self.snapshot()
            try:
                status = await self._ops.docker_status(self._service_id)
            except OpsBridgeError as exc:
                self._startup_error = str(exc)
                return self.snapshot()

            if status.running:
                self._state = "running"
                self._startup_error = None
                self._auto_slept = False
                if self._last_active_epoch is None:
                    self._last_active_epoch = self._clock()
            else:
                self._state = "stopped"
            return self.snapshot()

    def _cancel_readiness_task(self) -> None:
        if self._readiness_task is not None and not self._readiness_task.done():
            self._readiness_task.cancel()
        self._readiness_task = None

    async def _poll_until_ready(self) -> None:
        """背景輪詢主 TTS 健康端點（繞過離線快取），就緒後切回 running 並靜默預熱。"""
        deadline = time.monotonic() + self._startup_timeout_sec
        try:
            while time.monotonic() < deadline:
                primary = _extract_primary_tts_provider(self._tts_provider_getter())
                if primary is not None and primary.is_enabled:
                    health = await primary.check_health(force=True)
                    if health.online:
                        char_to_preload: str | None = None
                        async with self._lock:
                            if self._state != "starting":
                                return
                            self._state = "running"
                            self._startup_error = None
                            self._auto_slept = False
                            self._last_active_epoch = self._clock()
                            char_to_preload = self._active_character_id
                        if char_to_preload:
                            try:
                                await primary.preload_character(char_to_preload)
                            except Exception:
                                logger.debug("容器就緒後靜默預熱角色 %s 失敗（已忽略）", char_to_preload)
                        return
                await asyncio.sleep(self._poll_interval_sec)

            async with self._lock:
                if self._state == "starting":
                    self._state = "error"
                    self._startup_error = f"容器啟動逾時（超過 {int(self._startup_timeout_sec)} 秒仍未就緒）"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            async with self._lock:
                if self._state == "starting":
                    self._state = "error"
                    self._startup_error = f"就緒探測異常：{exc.__class__.__name__}"

    async def power(
        self,
        action: PowerAction,
        *,
        wait: bool = False,
        timeout_sec: float = 30.0,
    ) -> TTSLifecycleSnapshot:
        """手動執行 start / stop / restart；過渡期收到衝突指令回傳 409。"""
        readiness_to_wait: asyncio.Task[None] | None = None

        async with self._lock:
            if self._state in ("starting", "stopping"):
                raise TTSContainerTransitioningError(self._state)

            if action == "start":
                if self._state == "running":
                    self.mark_active()
                    return self.snapshot()
                prev_state = self._state
                self._state = "starting"
                self._startup_error = None
                self._auto_slept = False
                try:
                    await self._ops.docker_start(self._service_id)
                except OpsBridgeConflictError as exc:
                    self._state = prev_state
                    raise TTSContainerConflictError(str(exc), error_code=exc.error_code) from exc
                except OpsBridgeError as exc:
                    self._state = "error"
                    self._startup_error = str(exc)
                    raise TTSOpsBridgeUnavailableError(str(exc)) from exc
                self.mark_active()
                self._cancel_readiness_task()
                self._readiness_task = asyncio.create_task(self._poll_until_ready())
                readiness_to_wait = self._readiness_task

            elif action == "stop":
                self._cancel_readiness_task()
                if self._state == "stopped":
                    return self.snapshot()
                prev_state = self._state
                self._state = "stopping"
                self._startup_error = None
                try:
                    await self._ops.docker_stop(self._service_id, timeout_sec=10, manual=True)
                except OpsBridgeConflictError as exc:
                    self._state = prev_state
                    raise TTSContainerConflictError(str(exc), error_code=exc.error_code) from exc
                except OpsBridgeError as exc:
                    self._state = "error"
                    self._startup_error = str(exc)
                    raise TTSOpsBridgeUnavailableError(str(exc)) from exc
                self._state = "stopped"
                self._auto_slept = False
                return self.snapshot()

            elif action == "restart":
                self._cancel_readiness_task()
                prev_state = self._state
                self._state = "starting"
                self._startup_error = None
                self._auto_slept = False
                try:
                    await self._ops.docker_restart(self._service_id, timeout_sec=10)
                except OpsBridgeConflictError as exc:
                    self._state = prev_state
                    raise TTSContainerConflictError(str(exc), error_code=exc.error_code) from exc
                except OpsBridgeError as exc:
                    self._state = "error"
                    self._startup_error = str(exc)
                    raise TTSOpsBridgeUnavailableError(str(exc)) from exc
                self.mark_active()
                self._readiness_task = asyncio.create_task(self._poll_until_ready())
                readiness_to_wait = self._readiness_task

        if wait and readiness_to_wait is not None:
            wait_sec = max(0.5, float(timeout_sec))
            try:
                await asyncio.wait_for(asyncio.shield(readiness_to_wait), timeout=wait_sec)
            except TimeoutError as exc:
                raise TTSContainerTimeoutError(f"等待 TTS 容器就緒逾時（{wait_sec:.1f}s）") from exc

        return self.snapshot()

    async def ensure_started(self, *, character_id: str | None = None) -> TTSLifecycleSnapshot:
        """聊天冷啟動或預熱時非同步觸發喚醒（絕不阻塞或拋錯）。"""
        if character_id:
            self._active_character_id = character_id
        async with self._lock:
            if self._state in ("running", "starting", "stopping"):
                if self._state == "running":
                    self.mark_active(character_id=character_id)
                return self.snapshot()
            self._state = "starting"
            self._startup_error = None
            self._auto_slept = False
            try:
                await self._ops.docker_start(self._service_id)
            except OpsBridgeError as exc:
                self._state = "error"
                self._startup_error = str(exc)
                logger.warning("背景喚醒 TTS 容器失敗：%s", exc)
                return self.snapshot()
            self.mark_active(character_id=character_id)
            self._cancel_readiness_task()
            self._readiness_task = asyncio.create_task(self._poll_until_ready())
            return self.snapshot()

    async def check_idle_once(self) -> bool:
        """執行單次閒置休眠檢查（於 Lock 內 double-check 活躍時間與進行中合成）。"""
        if self._idle_stop_sec <= 0:
            return False
        async with self._lock:
            if self._state != "running":
                return False
            if self._in_flight_syntheses > 0:
                return False
            if self._last_active_epoch is None:
                self._last_active_epoch = self._clock()
                return False
            idle_elapsed = self._clock() - self._last_active_epoch
            if idle_elapsed < self._idle_stop_sec:
                return False

            prev_state = self._state
            self._state = "stopping"
            self._startup_error = None
            try:
                # 閒置休眠屬自動節能而非人工關機，必須傳 manual=False 避免誤標 manual_stopped=True
                await self._ops.docker_stop(self._service_id, timeout_sec=10, manual=False)
            except OpsBridgeConflictError:
                self._state = prev_state
                logger.info("TTS 容器正在執行維運操作（409 Conflict），略過本輪閒置自動休眠")
                return False
            except OpsBridgeError as exc:
                self._state = "error"
                self._startup_error = str(exc)
                logger.warning("閒置自動停止 TTS 容器失敗：%s", exc)
                return False
            self._state = "stopped"
            self._auto_slept = True
            logger.info("TTS 容器閒置超過 %d 秒，已自動休眠釋放記憶體", self._idle_stop_sec)
            return True

    async def stop_for_standby(self) -> None:
        """進入長期待機模式時背景停止 TTS 容器以釋放記憶體。"""
        async with self._lock:
            self._cancel_readiness_task()
            if self._state == "stopped":
                return
            if self._state == "stopping":
                return
            prev_state = self._state
            self._state = "stopping"
            self._startup_error = None
            try:
                # 待機休眠不標記 manual_stopped=True，待解除掛機後可正常自動喚醒
                await self._ops.docker_stop(self._service_id, timeout_sec=10, manual=False)
            except OpsBridgeConflictError:
                self._state = prev_state
                logger.info("TTS 容器正在執行維運操作（409 Conflict），略過待機自動停止")
                return
            except OpsBridgeError as exc:
                self._state = "error"
                self._startup_error = str(exc)
                logger.warning("待機模式停止 TTS 容器失敗：%s", exc)
                return
            self._state = "stopped"
            self._auto_slept = True

    async def _idle_loop(self) -> None:
        try:
            while not self._closed:
                await asyncio.sleep(self._idle_check_interval_sec)
                await self.check_idle_once()
        except asyncio.CancelledError:
            raise

    async def start_background_tasks(self) -> None:
        await self.refresh_state()
        if self._idle_stop_sec > 0 and (self._idle_task is None or self._idle_task.done()):
            self._idle_task = asyncio.create_task(self._idle_loop())

    async def close(self) -> None:
        self._closed = True
        self._cancel_readiness_task()
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
            try:
                await self._idle_task
            except asyncio.CancelledError:
                pass
        self._idle_task = None


def create_tts_lifecycle_controller(
    settings: Settings,
    *,
    ops_client: OpsBridgeClient | None,
    tts_provider_getter: Callable[[], BaseTTSProvider | None],
) -> BaseTTSLifecycleController:
    """依系統設定建立對應的 TTS 容器生命週期控制器。"""
    if settings.tts_lifecycle_mode != "ops_bridge":
        return DisabledTTSLifecycleController(reason="TTS_LIFECYCLE_MODE 目前為 disabled")
    if ops_client is None or not ops_client.is_configured:
        return DisabledTTSLifecycleController(reason="尚未設定 OPS_BRIDGE_URL，無法啟用 TTS 容器生命週期管理")
    return OpsBridgeTTSLifecycleController(
        ops_client=ops_client,
        tts_provider_getter=tts_provider_getter,
        service_id=settings.tts_lifecycle_service_id,
        idle_stop_sec=settings.tts_idle_stop_sec,
        startup_timeout_sec=settings.tts_startup_timeout_sec,
    )
