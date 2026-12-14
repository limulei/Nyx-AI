"""Host Ops Bridge 非同步 HTTP 客戶端（基於既有 httpx，零新增依賴）。

作為主專案所有純控制面系統維運（如 Genie-TTS 容器開關、內網 WOL 裝置喚醒、宿主健康快取與雙引擎代跑）
呼叫宿主機 Ops Bridge 的唯一共用入口，且嚴禁暴露為任何 LLM Tool。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx


class OpsBridgeError(RuntimeError):
    """Ops Bridge 呼叫失敗基底例外。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str = "OPS_BRIDGE_ERROR",
        is_offline: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.is_offline = is_offline


class OpsBridgeOfflineError(OpsBridgeError):
    """Ops Bridge 未設定、離線或連線逾時（供上層優雅降級）。"""

    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            status_code=None,
            error_code="OPS_BRIDGE_UNAVAILABLE",
            is_offline=True,
        )


class OpsBridgeAuthError(OpsBridgeError):
    """Ops Bridge Bearer Token 驗證失敗（HTTP 401/403）。"""

    def __init__(self, message: str, *, status_code: int = 401, error_code: str = "UNAUTHORIZED") -> None:
        super().__init__(
            message,
            status_code=status_code,
            error_code=error_code,
            is_offline=False,
        )


class OpsBridgeNotFoundError(OpsBridgeError):
    """目標服務、裝置或端點不存在（HTTP 404）。"""

    def __init__(self, message: str, *, error_code: str = "NOT_FOUND") -> None:
        super().__init__(
            message,
            status_code=404,
            error_code=error_code,
            is_offline=False,
        )


class OpsBridgeConflictError(OpsBridgeError):
    """目標容器正在執行其他操作或被 manual_stopped 護欄阻擋（HTTP 409）。"""

    def __init__(self, message: str, *, error_code: str = "CONTAINER_OPERATION_CONFLICT") -> None:
        super().__init__(
            message,
            status_code=409,
            error_code=error_code,
            is_offline=False,
        )


class OpsBridgeCooldownError(OpsBridgeError):
    """目標裝置處於喚醒冷卻期內（HTTP 429）。"""

    def __init__(
        self,
        message: str,
        *,
        cooldown_remaining_sec: int = 1,
        error_code: str = "WOL_COOLDOWN_ACTIVE",
    ) -> None:
        super().__init__(
            message,
            status_code=429,
            error_code=error_code,
            is_offline=False,
        )
        self.cooldown_remaining_sec = max(1, int(cooldown_remaining_sec))


class OpsBridgeModuleDisabledError(OpsBridgeError):
    """Ops Bridge 對應模組未啟用（HTTP 501）。"""

    def __init__(self, message: str, *, error_code: str = "MODULE_DISABLED") -> None:
        super().__init__(
            message,
            status_code=501,
            error_code=error_code,
            is_offline=False,
        )


class OpsBridgeRequestError(OpsBridgeError):
    """Ops Bridge 回傳其他非預期 HTTP 錯誤（4xx / 5xx）。"""


@dataclass(frozen=True, slots=True)
class OpsBridgeHealth:
    """Ops Bridge `/health` 探測結果。"""

    ok: bool
    enabled: bool
    protocol_version: str = "1.0"
    uptime_sec: float | None = None
    capabilities: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def docker_services(self) -> list[str]:
        docker = self.capabilities.get("docker")
        if isinstance(docker, dict) and docker.get("enabled"):
            return [str(s) for s in docker.get("services") or []]
        return []

    def wol_devices(self) -> list[str]:
        wol = self.capabilities.get("wol")
        if isinstance(wol, dict) and wol.get("enabled"):
            return [str(d) for d in wol.get("devices") or []]
        return []

    def agent_exec_engines(self) -> list[str]:
        agent_exec = self.capabilities.get("agent_exec")
        if isinstance(agent_exec, dict) and agent_exec.get("enabled"):
            return [str(e) for e in agent_exec.get("engines") or []]
        return []

    def host_health_enabled(self) -> bool:
        hh = self.capabilities.get("host_health")
        return bool(isinstance(hh, dict) and hh.get("enabled"))

    def to_capability_dict(self) -> dict[str, Any]:
        """序列化為 `GET /api/capabilities` 頂層 `ops_bridge` 區塊。"""
        return {
            "enabled": self.enabled,
            "available": bool(self.enabled and self.ok),
            "protocol_version": self.protocol_version,
            "capabilities": {
                "docker": self.docker_services(),
                "wol": self.wol_devices(),
                "agent_exec": self.agent_exec_engines(),
                "host_health": self.host_health_enabled(),
            },
            "detail": self.error,
        }


@dataclass(frozen=True, slots=True)
class DockerServiceStatus:
    """白名單 Docker 容器狀態快照。"""

    service_id: str
    state: str
    running: bool
    started_at: str | None = None
    health: str = "none"
    desired_state: str = "running"
    manual_stopped: bool = False
    protected: bool = False


@dataclass(frozen=True, slots=True)
class WolDeviceSummary:
    """白名單 WoL 裝置安全中繼資料（嚴禁包含 MAC/IP/Port）。"""

    device_id: str
    display_name: str
    probe_configured: bool = False
    cooldown_sec: int = 10

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "display_name": self.display_name,
            "probe_configured": self.probe_configured,
            "cooldown_sec": self.cooldown_sec,
        }


@dataclass(frozen=True, slots=True)
class WolDeviceStatus:
    """白名單 WoL 裝置在線狀態與冷卻快照（嚴禁包含 MAC/IP/Port）。"""

    device_id: str
    display_name: str = ""
    state: str = "unknown"
    checked_at: str | None = None
    last_wake_at: str | None = None
    cooldown_remaining_sec: int = 0

    @property
    def online(self) -> bool:
        return self.state == "online"

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "display_name": self.display_name or self.device_id,
            "state": self.state,
            "checked_at": self.checked_at,
            "last_wake_at": self.last_wake_at,
            "cooldown_remaining_sec": self.cooldown_remaining_sec,
        }


@dataclass(frozen=True, slots=True)
class WolWakeResult:
    """白名單 WoL 裝置喚醒觸發結果（嚴禁包含 MAC/IP/Port）。"""

    device_id: str
    accepted: bool = True
    sent_at: str | None = None
    cooldown_sec: int = 10

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "accepted": self.accepted,
            "sent_at": self.sent_at,
            "cooldown_sec": self.cooldown_sec,
        }


class OpsBridgeClient:
    """串接宿主機 Ops Bridge 的非同步 HTTP 客戶端。"""

    protocol_version: str = "1.0"

    def __init__(
        self,
        *,
        base_url: str = "",
        token: str = "",
        timeout_seconds: float = 15.0,
        health_timeout_seconds: float = 2.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url: str = base_url.strip().rstrip("/")
        # 認證權杖僅存於私有屬性，絕不出現在 __repr__、日誌或回應
        self._token: str = token.strip()
        self._timeout_seconds: float = max(1.0, float(timeout_seconds))
        self._health_timeout_seconds: float = max(0.3, float(health_timeout_seconds))
        self._owns_client: bool = client is None
        self._client: httpx.AsyncClient | None = client

    def __repr__(self) -> str:
        return (
            f"OpsBridgeClient(base_url={self._base_url!r}, "
            f"configured={self.is_configured}, token_set={bool(self._token)})"
        )

    @property
    def is_configured(self) -> bool:
        """是否已設定有效的 Ops Bridge URL。"""
        return bool(self._base_url)

    @property
    def base_url(self) -> str:
        return self._base_url

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self._base_url)
        return self._client

    def _auth_headers(self) -> dict[str, str]:
        if not self._token:
            return {}
        return {"Authorization": f"Bearer {self._token}"}

    def _ensure_configured(self) -> None:
        if not self._base_url:
            raise OpsBridgeOfflineError("尚未設定 OPS_BRIDGE_URL，Host Ops Bridge 未啟用")

    @staticmethod
    def _parse_json_dict(resp: httpx.Response) -> dict[str, Any]:
        try:
            parsed = resp.json()
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        require_auth: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        self._ensure_configured()
        client = self._get_client()
        url = f"{self._base_url}{path}"
        headers = self._auth_headers() if require_auth else {}
        req_timeout = timeout if timeout is not None else self._timeout_seconds

        try:
            resp = await client.request(
                method,
                url,
                json=json_body,
                headers=headers,
                timeout=req_timeout,
            )
        except httpx.TimeoutException as exc:
            raise OpsBridgeOfflineError(
                f"連線 Ops Bridge 逾時（{req_timeout:.1f}s）：{exc.__class__.__name__}"
            ) from exc
        except httpx.HTTPError as exc:
            raise OpsBridgeOfflineError(
                f"無法連線至 Ops Bridge：{exc.__class__.__name__}"
            ) from exc

        data = self._parse_json_dict(resp)
        raw_error = data.get("error")
        if isinstance(raw_error, dict):
            error_code = str(raw_error.get("code") or "OPS_BRIDGE_ERROR")
            error_msg = str(raw_error.get("message") or "")
        else:
            error_code = str(raw_error or "OPS_BRIDGE_ERROR")
            error_msg = ""
        detail = error_msg or str(data.get("detail") or f"HTTP {resp.status_code}")

        if resp.status_code in (401, 403):
            raise OpsBridgeAuthError(detail, status_code=resp.status_code, error_code=error_code)
        if resp.status_code == 404:
            raise OpsBridgeNotFoundError(detail, error_code=error_code)
        if resp.status_code == 409:
            raise OpsBridgeConflictError(detail, error_code=error_code)
        if resp.status_code == 429:
            rem_raw = raw_error.get("cooldown_remaining_sec") if isinstance(raw_error, dict) else None
            if rem_raw is None:
                retry_hdr = resp.headers.get("Retry-After", "").strip()
                if retry_hdr.isdigit():
                    rem_raw = int(retry_hdr)
            rem = int(rem_raw) if isinstance(rem_raw, (int, float)) and int(rem_raw) > 0 else 1
            raise OpsBridgeCooldownError(
                detail,
                cooldown_remaining_sec=rem,
                error_code=error_code,
            )
        if resp.status_code == 501:
            raise OpsBridgeModuleDisabledError(detail, error_code=error_code)
        if resp.status_code >= 400:
            raise OpsBridgeRequestError(
                detail,
                status_code=resp.status_code,
                error_code=error_code,
            )
        return data

    # ------------------------------------------------------------------
    # 系統健康與能力探測
    # ------------------------------------------------------------------

    async def health(self) -> OpsBridgeHealth:
        """探測 Ops Bridge 健康與可用能力（絕不拋錯，供 /api/capabilities 安全呼叫）。"""
        if not self.is_configured:
            return OpsBridgeHealth(
                ok=False,
                enabled=False,
                protocol_version=self.protocol_version,
                capabilities={},
                error="尚未設定 OPS_BRIDGE_URL",
            )
        try:
            data = await self._request_json(
                "GET",
                "/health",
                require_auth=False,
                timeout=self._health_timeout_seconds,
            )
            return OpsBridgeHealth(
                ok=bool(data.get("ok", True)),
                enabled=True,
                protocol_version=str(data.get("protocol_version") or self.protocol_version),
                uptime_sec=(
                    float(data["uptime_sec"])
                    if isinstance(data.get("uptime_sec"), (int, float))
                    else None
                ),
                capabilities=(
                    dict(data["capabilities"])
                    if isinstance(data.get("capabilities"), dict)
                    else {}
                ),
                error=None,
            )
        except OpsBridgeError as exc:
            return OpsBridgeHealth(
                ok=False,
                enabled=True,
                protocol_version=self.protocol_version,
                capabilities={},
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # 模組一：Docker 容器生命週期控制
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_docker_status(service_id: str, data: dict[str, Any]) -> DockerServiceStatus:
        return DockerServiceStatus(
            service_id=str(data.get("service_id") or service_id),
            state=str(data.get("state") or "not_found"),
            running=bool(data.get("running", False)),
            started_at=str(data["started_at"]) if data.get("started_at") else None,
            health=str(data.get("health") or "none"),
            desired_state=str(data.get("desired_state") or "running"),
            manual_stopped=bool(data.get("manual_stopped", False)),
            protected=bool(data.get("protected", False)),
        )

    async def docker_status(self, service_id: str) -> DockerServiceStatus:
        safe_id = quote(service_id.strip(), safe="")
        data = await self._request_json("GET", f"/v1/docker/{safe_id}/status")
        return self._parse_docker_status(service_id, data)

    async def docker_start(self, service_id: str) -> DockerServiceStatus:
        safe_id = quote(service_id.strip(), safe="")
        data = await self._request_json("POST", f"/v1/docker/{safe_id}/start")
        return self._parse_docker_status(service_id, data)

    async def docker_stop(
        self,
        service_id: str,
        *,
        timeout_sec: int = 10,
        manual: bool = True,
    ) -> DockerServiceStatus:
        safe_id = quote(service_id.strip(), safe="")
        clamped = max(1, min(30, int(timeout_sec)))
        data = await self._request_json(
            "POST",
            f"/v1/docker/{safe_id}/stop",
            json_body={"timeout_sec": clamped, "manual": bool(manual)},
            timeout=max(self._timeout_seconds, float(clamped) + 10.0),
        )
        return self._parse_docker_status(service_id, data)

    async def docker_restart(
        self,
        service_id: str,
        *,
        timeout_sec: int = 10,
    ) -> DockerServiceStatus:
        safe_id = quote(service_id.strip(), safe="")
        clamped = max(1, min(30, int(timeout_sec)))
        data = await self._request_json(
            "POST",
            f"/v1/docker/{safe_id}/restart",
            json_body={"timeout_sec": clamped},
            timeout=max(self._timeout_seconds, float(clamped) + 15.0),
        )
        return self._parse_docker_status(service_id, data)

    async def docker_auto_heal(
        self,
        service_id: str,
        *,
        timeout_sec: int = 10,
    ) -> dict[str, Any]:
        """觸發 L1 自動巡檢重啟（受 manual_stopped 與 30 分鐘 2 次熔斷保護）。"""
        safe_id = quote(service_id.strip(), safe="")
        clamped = max(1, min(30, int(timeout_sec)))
        return await self._request_json(
            "POST",
            f"/v1/docker/{safe_id}/auto-heal",
            json_body={"timeout_sec": clamped},
            timeout=max(self._timeout_seconds, float(clamped) + 15.0),
        )

    async def docker_logs(
        self,
        service_id: str,
        *,
        tail: int = 100,
    ) -> dict[str, Any]:
        """唯讀取得白名單容器已脫敏之近期日誌。"""
        safe_id = quote(service_id.strip(), safe="")
        clamped_tail = max(1, min(500, int(tail)))
        return await self._request_json("GET", f"/v1/docker/{safe_id}/logs?tail={clamped_tail}")

    async def docker_stats(self, service_id: str) -> dict[str, Any]:
        """唯讀取得白名單容器即時 CPU／記憶體佔用與效能快照。"""
        safe_id = quote(service_id.strip(), safe="")
        return await self._request_json("GET", f"/v1/docker/{safe_id}/stats")

    async def docker_update(
        self,
        service_id: str,
        *,
        image: str = "",
        approved: bool = False,
        health_timeout_sec: int = 60,
        timeout_sec: float = 1200.0,
    ) -> dict[str, Any]:
        """觸發 L2 容器更新（強制人工核准＋60 秒 Healthcheck 失敗自動舊 Digest Rollback，預設逾時放寬至 1200s 涵蓋大型映像）。"""
        safe_id = quote(service_id.strip(), safe="")
        ht = max(1, min(60, int(health_timeout_sec)))
        effective_timeout = max(self._timeout_seconds, float(timeout_sec), float(ht) + 60.0)
        return await self._request_json(
            "POST",
            f"/v1/docker/{safe_id}/update",
            json_body={
                "image": image,
                "approved": bool(approved),
                "health_timeout_sec": ht,
            },
            timeout=effective_timeout,
        )

    async def docker_list_containers(self) -> dict[str, Any]:
        """唯讀取得宿主機所有容器白名單狀態總覽（取代 nyx-docker-proxy，絕不含 Config.Env）。"""
        return await self._request_json("GET", "/v1/docker/containers")

    async def host_health(self, *, force: bool = False) -> dict[str, Any]:
        """唯讀取得宿主機健康快取快照（ZFS / Sanoid / systemd / smartd，絕不呼叫 smartctl）。"""
        query = "?force=true" if force else ""
        return await self._request_json("GET", f"/v1/host/health{query}")

    async def agent_exec(
        self,
        *,
        engine: str,
        prompt: str,
        cwd: str,
        timeout_sec: float = 300.0,
        pi_mode: str | None = None,
        agy_profile: str | None = None,
        agy_model: str | None = None,
        agy_effort: str | None = None,
        skill_path: str | None = None,
    ) -> dict[str, Any]:
        """透過 Host Ops Bridge 於宿主機代跑結構化雙引擎（`ops-pi` / `agy`）。

        僅傳送結構化參數：引擎名稱、提示詞、白名單 `cwd`、唯讀／提案模式與選填 AGY 模型／思考強度；
        實際執行檔路徑、唯讀 Extension 與 CLI 旗標一律由宿主機 Bridge 決定，絕不接受任意命令列。
        回傳 `{ok, engine, exit_code, stdout, stderr, cwd, ...}`（stdout/stderr 已於宿主機脫敏）。
        """
        engine_clean = engine.strip().lower()
        clamped = max(10.0, min(900.0, float(timeout_sec)))
        body: dict[str, Any] = {
            "engine": engine_clean,
            "prompt": prompt,
            "cwd": cwd,
            "timeout_sec": clamped,
        }
        if engine_clean == "pi" and pi_mode:
            body["pi_mode"] = pi_mode
        if engine_clean == "agy":
            if agy_profile:
                body["agy_profile"] = agy_profile
            if agy_model:
                body["agy_model"] = agy_model
            if agy_effort:
                body["agy_effort"] = agy_effort
        if skill_path:
            body["skill_path"] = skill_path
        return await self._request_json(
            "POST",
            "/v1/agent/exec",
            json_body=body,
            timeout=max(self._timeout_seconds, clamped + 30.0),
        )

    # ------------------------------------------------------------------
    # 模組二：純控制面內網 WoL 喚醒與在線探測（嚴禁暴露為 LLM Tool）
    # ------------------------------------------------------------------

    async def wol_list_devices(self) -> list[WolDeviceSummary]:
        data = await self._request_json("GET", "/v1/wol/devices")
        raw_list = data.get("devices")
        if not isinstance(raw_list, list):
            return []
        result: list[WolDeviceSummary] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            did = str(item.get("device_id") or "").strip()
            if not did:
                continue
            result.append(
                WolDeviceSummary(
                    device_id=did,
                    display_name=str(item.get("display_name") or did),
                    probe_configured=bool(item.get("probe_configured", False)),
                    cooldown_sec=max(1, int(item.get("cooldown_sec", 10))),
                )
            )
        return result

    async def wol_status(self, device_id: str, *, force: bool = False) -> WolDeviceStatus:
        safe_id = quote(device_id.strip(), safe="")
        query = "?force=true" if force else "?force=false"
        data = await self._request_json("GET", f"/v1/wol/{safe_id}/status{query}")
        state = str(data.get("state") or "unknown")
        if state not in {"online", "offline", "unknown"}:
            state = "unknown"
        return WolDeviceStatus(
            device_id=str(data.get("device_id") or device_id),
            display_name=str(data.get("display_name") or device_id),
            state=state,
            checked_at=str(data["checked_at"]) if data.get("checked_at") else None,
            last_wake_at=str(data["last_wake_at"]) if data.get("last_wake_at") else None,
            cooldown_remaining_sec=max(0, int(data.get("cooldown_remaining_sec", 0))),
        )

    async def wol_wake(self, device_id: str) -> WolWakeResult:
        safe_id = quote(device_id.strip(), safe="")
        data = await self._request_json("POST", f"/v1/wol/{safe_id}/wake")
        return WolWakeResult(
            device_id=str(data.get("device_id") or device_id),
            accepted=bool(data.get("accepted", True)),
            sent_at=str(data["sent_at"]) if data.get("sent_at") else None,
            cooldown_sec=max(1, int(data.get("cooldown_sec", 10))),
        )

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
