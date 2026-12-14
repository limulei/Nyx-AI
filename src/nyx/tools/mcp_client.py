"""唯讀 FastMCP 技能執行器輕量客戶端（`SandboxMCPClient`）。

職責：
- 以零重型依賴（純 `httpx` JSON-RPC 2.0 over Streamable HTTP）連線至唯讀容器
  `nyx-skill-mcp-runner`（例如 `http://nyx-skill-mcp-runner:8765/mcp`）。
- 支援 `list_published_skills`、`read_published_skill`、`invoke_published_skill`。
- 同時相容 `application/json` 與 `text/event-stream`（SSE）兩種 Streamable HTTP 回應格式。
- 遠端未設定或暫時離線時，優雅回退至本機唯讀 `SkillExportGateway`，確保不影響主對話。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx


class SandboxMCPClientError(RuntimeError):
    """呼叫 `nyx-skill-mcp-runner` FastMCP 端點失敗時拋出的例外。"""


def _parse_mcp_http_body(content_type: str, raw_text: str) -> dict[str, Any]:
    """解析 Streamable HTTP 回應（支援純 JSON 與 SSE `data: {...}` 片段）。"""
    ct = (content_type or "").lower()
    text = (raw_text or "").strip()
    if not text:
        raise SandboxMCPClientError("FastMCP 回應內容為空")

    if "text/event-stream" in ct or text.startswith("event:") or text.startswith("data:"):
        last_obj: dict[str, Any] | None = None
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("data:"):
                continue
            payload_str = stripped[5:].strip()
            if not payload_str or payload_str == "[DONE]":
                continue
            try:
                parsed = json.loads(payload_str)
                if isinstance(parsed, dict):
                    last_obj = parsed
            except json.JSONDecodeError:
                continue
        if last_obj is not None:
            return last_obj
        raise SandboxMCPClientError("無法從 FastMCP SSE 串流解析有效的 JSON-RPC 回應")

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SandboxMCPClientError(f"FastMCP JSON 回應解析失敗：{exc}") from exc
    if not isinstance(parsed, dict):
        raise SandboxMCPClientError("FastMCP 回應必須為 JSON 物件")
    return parsed


def _unwrap_mcp_tool_result(rpc_payload: dict[str, Any]) -> Any:
    """從標準 MCP JSON-RPC `tools/call` 回應中萃取工具實際回傳資料。"""
    if "error" in rpc_payload and rpc_payload["error"]:
        err = rpc_payload["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise SandboxMCPClientError(f"FastMCP RPC 錯誤：{msg}")

    result = rpc_payload.get("result")
    if not isinstance(result, dict):
        return result

    if "structuredContent" in result and result["structuredContent"] is not None:
        sc = result["structuredContent"]
        if isinstance(sc, dict) and "result" in sc and len(sc) == 1:
            return sc["result"]
        return sc

    content = result.get("content")
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, dict) and first.get("type") == "text":
            txt = str(first.get("text") or "").strip()
            if not txt:
                return ""
            try:
                return json.loads(txt)
            except json.JSONDecodeError:
                return txt
    return result


class SandboxMCPClient:
    """連線至 `nyx-skill-mcp-runner`（FastMCP Streamable HTTP）的輕量非同步客戶端。"""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = (base_url or "").strip()
        self._timeout = max(1.0, float(timeout_seconds))
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self._url)

    @property
    def endpoint_url(self) -> str:
        return self._url

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> Any:
        """透過 JSON-RPC 2.0 `tools/call` 呼叫遠端 FastMCP 工具。"""
        if not self._url:
            raise SandboxMCPClientError("尚未設定 SANDBOX_MCP_URL")

        body = {
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex[:12],
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": dict(arguments or {}),
            },
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        try:
            resp = await self._get_client().post(self._url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise SandboxMCPClientError(f"無法連線至 FastMCP Runner：{exc}") from exc

        if resp.status_code >= 400:
            raise SandboxMCPClientError(f"FastMCP Runner 回傳 HTTP {resp.status_code}：{resp.text[:300]}")

        parsed = _parse_mcp_http_body(resp.headers.get("content-type", ""), resp.text)
        return _unwrap_mcp_tool_result(parsed)

    async def list_published_skills(self) -> list[dict[str, Any]]:
        """查詢遠端唯讀容器內所有已核准上架的 Tool／Skill。"""
        data = await self.call_tool("list_published_skills", {})
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        return []

    async def read_published_skill(self, skill_id: str) -> str:
        """讀取遠端已核准上架 Skill 之說明內容。"""
        data = await self.call_tool("read_published_skill", {"skill_id": skill_id})
        return str(data or "")

    async def invoke_published_skill(
        self,
        skill_id: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """在遠端唯讀 Runner 容器內執行指定已發布 Tool（0 LLM 推理）。"""
        data = await self.call_tool(
            "invoke_published_skill",
            {"skill_id": skill_id, "arguments": dict(arguments or {})},
        )
        if isinstance(data, dict):
            return data
        return {"ok": True, "result": data}
