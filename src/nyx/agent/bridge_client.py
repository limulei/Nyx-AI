"""Debian NAS 宿主機 Herdr Bridge 非同步 HTTP 客戶端（基於既有 `httpx`）。

嚴格對齊 `docs/AGENT_HOST_SPEC.md` 第 4.2 節端點契約：
- `GET /health`
- `POST /workspaces/ensure`
- `DELETE /workspaces/{workspace_id}`
- `POST /panes/dispatch`
- `GET /panes/{pane_id}/status`
- `POST /panes/{pane_id}/respond`
- `POST /panes/{pane_id}/cancel`
- `GET /files/project-docs`

安全與穩定性設計：
- 所有非 `/health` 請求自動夾帶 `Authorization: Bearer <token>`。
- Token 絕不出現在 `__repr__`、錯誤訊息或日誌中。
- Bridge 未設定、離線或逾時時優雅回傳或拋出結構化 `HerdrBridgeOfflineError`，絕不造成後端崩潰。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal
from urllib.parse import quote

import httpx

from nyx.agent.bridge_base import BaseWorkerBridge, BridgeRespondAction
from nyx.agent.models import (
    AgentEngine,
    BridgeHealthResponse,
    BridgePaneDispatchResponse,
    BridgePaneRespondResponse,
    BridgePaneStatusResponse,
    BridgeProjectDocsResponse,
    BridgeWorkspaceResponse,
)


class HerdrBridgeError(RuntimeError):
    """Herdr Bridge 呼叫失敗基底例外。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        is_offline: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.is_offline = is_offline


class HerdrBridgeOfflineError(HerdrBridgeError):
    """Bridge 未設定、離線或連線逾時（供上層優雅降級）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=None, is_offline=True)


class HerdrBridgeAuthError(HerdrBridgeError):
    """Bridge Bearer Token 驗證失敗（HTTP 401/403）。"""

    def __init__(self, message: str, *, status_code: int = 401) -> None:
        super().__init__(message, status_code=status_code, is_offline=False)


class HerdrBridgeRequestError(HerdrBridgeError):
    """Bridge 回傳非預期 HTTP 錯誤（4xx / 5xx）。"""


class HerdrBridgeClient(BaseWorkerBridge):
    """串接宿主機 Herdr Bridge 的輕量非同步 HTTP 客戶端。"""

    bridge_name: str = "herdr"
    protocol_version: str = "1.0"

    def __init__(
        self,
        *,
        base_url: str = "",
        token: str = "",
        timeout_seconds: float = 15.0,
        health_timeout_seconds: float = 2.5,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url: str = base_url.strip().rstrip("/")
        # 機密欄位僅保留於私有屬性，絕不透過 repr 或日誌印出
        self._token: str = token.strip()
        self._timeout_seconds: float = max(1.0, float(timeout_seconds))
        self._health_timeout_seconds: float = max(0.3, float(health_timeout_seconds))
        self._owns_client: bool = client is None
        self._client: httpx.AsyncClient | None = client

    def __repr__(self) -> str:
        return (
            f"HerdrBridgeClient(base_url={self._base_url!r}, "
            f"configured={self.is_configured}, token_set={bool(self._token)})"
        )

    @property
    def is_configured(self) -> bool:
        """是否已設定有效的 Bridge Base URL。"""
        return bool(self._base_url)

    @property
    def base_url(self) -> str:
        """回傳 Bridge Base URL。"""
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
            raise HerdrBridgeOfflineError(
                "尚未設定 AGENT_BRIDGE_URL，Herdr Bridge 目前為離線狀態"
            )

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
        params: dict[str, Any] | None = None,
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
                params=params,
                headers=headers,
                timeout=req_timeout,
            )
        except httpx.TimeoutException as exc:
            raise HerdrBridgeOfflineError(
                f"連線 Herdr Bridge 逾時（{req_timeout:.1f}s）：{exc.__class__.__name__}"
            ) from exc
        except httpx.HTTPError as exc:
            raise HerdrBridgeOfflineError(
                f"無法連線至 Herdr Bridge：{exc.__class__.__name__}"
            ) from exc

        data = self._parse_json_dict(resp)
        raw_error = data.get("error")
        if isinstance(raw_error, dict):
            error_code = str(raw_error.get("code") or "")
            error_msg = str(raw_error.get("message") or "")
        else:
            error_code = str(raw_error or "")
            error_msg = ""
        detail = str(
            error_msg
            or data.get("detail")
            or error_code
            or resp.text[:200]
            or f"HTTP {resp.status_code}"
        )
        if resp.status_code == 401 or (
            resp.status_code == 403 and error_code != "cwd_forbidden"
        ):
            raise HerdrBridgeAuthError(
                f"Herdr Bridge 驗證失敗（HTTP {resp.status_code}）：{detail}",
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            raise HerdrBridgeRequestError(
                f"Herdr Bridge 請求失敗（HTTP {resp.status_code}）：{detail}",
                status_code=resp.status_code,
            )
        return data

    # ------------------------------------------------------------------
    # 規格書第 4.2 節端點實作
    # ------------------------------------------------------------------

    async def check_health(self) -> BridgeHealthResponse:
        """`GET /health`：檢查 Bridge 與 Herdr Daemon 狀態（離線時優雅降級不拋錯）。"""
        if not self.is_configured:
            return BridgeHealthResponse(
                ok=False,
                herdr_alive=False,
                error="尚未設定 AGENT_BRIDGE_URL",
            )
        try:
            data = await self._request_json(
                "GET",
                "/health",
                require_auth=False,
                timeout=self._health_timeout_seconds,
            )
        except HerdrBridgeError as exc:
            return BridgeHealthResponse(
                ok=False,
                herdr_alive=False,
                error=str(exc),
            )

        raw_engines = data.get("engines")
        if not isinstance(raw_engines, list):
            raw_engines = data.get("supported_engines")
        engines = (
            [str(item) for item in raw_engines]
            if isinstance(raw_engines, list)
            else []
        )
        return BridgeHealthResponse(
            ok=bool(data.get("ok", True)),
            herdr_version=str(data.get("herdr_version") or ""),
            herdr_alive=bool(data.get("herdr_alive", False)),
            supported_engines=engines,
            error=str(data["error"]) if data.get("error") else None,
        )

    async def ensure_workspace(
        self,
        *,
        project_id: int,
        label: str,
        cwd: str,
        existing_workspace_id: str | None = None,
    ) -> BridgeWorkspaceResponse:
        """`POST /workspaces/ensure`：依項目建立或復用 Herdr Workspace。"""
        data = await self._request_json(
            "POST",
            "/workspaces/ensure",
            json_body={
                "project_id": project_id,
                "label": label,
                "cwd": cwd,
                "existing_workspace_id": existing_workspace_id,
            },
        )
        workspace_id = str(data.get("workspace_id") or "").strip()
        if not workspace_id:
            raise HerdrBridgeRequestError("Herdr Bridge 未回傳有效的 workspace_id")
        return BridgeWorkspaceResponse(
            workspace_id=workspace_id,
            reused=bool(data.get("reused", False)),
            cwd=str(data.get("cwd") or cwd),
        )

    async def close_workspace(self, workspace_id: str) -> bool:
        """`DELETE /workspaces/{workspace_id}`：回收閒置或封存的 Workspace。"""
        safe_id = quote(workspace_id.strip(), safe="")
        data = await self._request_json("DELETE", f"/workspaces/{safe_id}")
        return bool(data.get("closed", True))

    async def dispatch_pane(
        self,
        *,
        workspace_id: str,
        engine: AgentEngine,
        prompt: str,
        cwd: str,
        pane_id: str | None = None,
    ) -> BridgePaneDispatchResponse:
        """`POST /panes/dispatch`：在 Workspace 內啟動或復用指定引擎窗格並派送指令。"""
        data = await self._request_json(
            "POST",
            "/panes/dispatch",
            json_body={
                "workspace_id": workspace_id,
                "engine": engine,
                "pane_id": pane_id,
                "prompt": prompt,
                "cwd": cwd,
            },
        )
        resolved_pane_id = str(data.get("pane_id") or pane_id or "").strip()
        if not resolved_pane_id:
            raise HerdrBridgeRequestError("Herdr Bridge 未回傳有效的 pane_id")
        return BridgePaneDispatchResponse(
            pane_id=resolved_pane_id,
            engine=data.get("engine") or engine,
            status=str(data.get("status") or "working"),
        )

    async def get_pane_status(
        self,
        pane_id: str,
        *,
        tail_lines: int = 40,
    ) -> BridgePaneStatusResponse:
        """`GET /panes/{pane_id}/status`：查詢窗格狀態與已去色碼／脫敏之末段輸出。"""
        safe_id = quote(pane_id.strip(), safe="")
        data = await self._request_json(
            "GET",
            f"/panes/{safe_id}/status",
            params={"tail_lines": max(5, min(int(tail_lines), 200))},
        )
        raw_status = str(data.get("status") or "unknown").lower()
        normalized_status = (
            raw_status
            if raw_status in ("working", "blocked", "done", "idle", "exited")
            else "unknown"
        )
        return BridgePaneStatusResponse(
            pane_id=str(data.get("pane_id") or pane_id),
            status=normalized_status,  # type: ignore[arg-type]
            tail_text=str(data.get("tail_text") or ""),
            updated_at=str(data.get("updated_at") or ""),
        )

    async def respond_pane(
        self,
        pane_id: str,
        *,
        action: BridgeRespondAction,
        text: str = "",
        keys: Sequence[str] = (),
    ) -> BridgePaneRespondResponse:
        """`POST /panes/{pane_id}/respond`：針對 `blocked` 窗格透傳核准、拒絕或補句。"""
        safe_id = quote(pane_id.strip(), safe="")
        data = await self._request_json(
            "POST",
            f"/panes/{safe_id}/respond",
            json_body={
                "action": action,
                "text": text,
                "keys": list(keys),
            },
        )
        return BridgePaneRespondResponse(
            accepted=bool(data.get("accepted", True)),
            status=str(data.get("status") or "working"),
        )

    async def cancel_pane(self, pane_id: str) -> bool:
        """`POST /panes/{pane_id}/cancel`：中斷該窗格目前執行中的任務（送 `ctrl+c`）。"""
        safe_id = quote(pane_id.strip(), safe="")
        data = await self._request_json("POST", f"/panes/{safe_id}/cancel")
        return bool(data.get("cancelled", True))

    async def get_project_docs(
        self,
        *,
        cwd: str,
        max_chars: int = 4000,
    ) -> BridgeProjectDocsResponse:
        """`GET /files/project-docs`：唯讀讀取目標專案之 `AGENTS.md` / `PROGRESS.md`（離線時優雅回傳空值）。"""
        if not self.is_configured:
            return BridgeProjectDocsResponse()
        try:
            data = await self._request_json(
                "GET",
                "/files/project-docs",
                params={"cwd": cwd, "max_chars": max(200, min(int(max_chars), 16000))},
                timeout=min(self._timeout_seconds, 5.0),
            )
        except HerdrBridgeError:
            return BridgeProjectDocsResponse()
        return BridgeProjectDocsResponse(
            agents_md=str(data.get("agents_md") or ""),
            progress_md=str(data.get("progress_md") or ""),
        )

    async def close(self) -> None:
        """關閉內部管理的 `httpx.AsyncClient`。"""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
