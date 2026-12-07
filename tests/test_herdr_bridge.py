"""Milestone A3a 離線測試：Debian NAS 宿主機極輕量 Herdr Bridge（零第三方依賴）。"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

# 以 importlib 載入 deploy/nas/herdr_bridge.py（不更動 pyproject.toml 或全域 sys.path）
_BRIDGE_PATH = Path(__file__).resolve().parents[1] / "deploy" / "nas" / "herdr_bridge.py"
_SPEC = importlib.util.spec_from_file_location("nyx_deploy_herdr_bridge", _BRIDGE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
bridge = importlib.util.module_from_spec(_SPEC)
sys.modules["nyx_deploy_herdr_bridge"] = bridge
_SPEC.loader.exec_module(bridge)

TEST_TOKEN = "unit-test-dummy-bridge-token-9876543210"


# =============================================================================
# Mock Herdr Adapter（完全離線、可觀測每次呼叫）
# =============================================================================


class MockHerdrAdapter:
    """供測試使用的記憶體版 Herdr Adapter。"""

    def __init__(self, *, herdr_alive: bool = True, herdr_version: str = "herdr 0.4.2") -> None:
        self.herdr_alive = herdr_alive
        self.herdr_version = herdr_version
        self._supported_engines = ("codex", "pi")
        self.workspaces: dict[str, dict[str, Any]] = {}
        self.panes: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._ws_seq = 0
        self._pane_seq = 0

    @property
    def supported_engines(self) -> tuple[str, ...]:
        return self._supported_engines

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "herdr_version": self.herdr_version if self.herdr_alive else "",
            "herdr_alive": self.herdr_alive,
            "supported_engines": list(self._supported_engines),
        }

    def ensure_workspace(
        self,
        *,
        project_id: int,
        label: str,
        cwd: str,
        existing_workspace_id: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "ensure_workspace",
                {
                    "project_id": project_id,
                    "label": label,
                    "cwd": cwd,
                    "existing_workspace_id": existing_workspace_id,
                },
            )
        )
        if existing_workspace_id and existing_workspace_id in self.workspaces:
            return {"workspace_id": existing_workspace_id, "reused": True, "cwd": cwd}
        self._ws_seq += 1
        ws_id = f"ws_{self._ws_seq}"
        self.workspaces[ws_id] = {"project_id": project_id, "label": label, "cwd": cwd}
        return {"workspace_id": ws_id, "reused": False, "cwd": cwd}

    def close_workspace(self, workspace_id: str) -> bool:
        self.calls.append(("close_workspace", {"workspace_id": workspace_id}))
        return self.workspaces.pop(workspace_id, None) is not None

    def dispatch_pane(
        self,
        *,
        workspace_id: str,
        engine: str,
        cwd: str,
        prompt: str,
        pane_id: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "dispatch_pane",
                {
                    "workspace_id": workspace_id,
                    "engine": engine,
                    "cwd": cwd,
                    "prompt": prompt,
                    "pane_id": pane_id,
                },
            )
        )
        if workspace_id not in self.workspaces:
            raise bridge.BridgeNotFoundError(f"找不到 workspace：{workspace_id}")
        if pane_id and pane_id in self.panes:
            target = pane_id
            self.panes[target]["last_prompt"] = prompt
            self.panes[target]["status"] = "working"
        else:
            self._pane_seq += 1
            target = f"pane_{self._pane_seq}"
            self.panes[target] = {
                "workspace_id": workspace_id,
                "engine": engine,
                "cwd": cwd,
                "last_prompt": prompt,
                "status": "working",
                "tail_text": "",
                "updated_at": "2026-12-04T08:00:00+00:00",
            }
        return {"pane_id": target, "engine": engine, "status": "working"}

    def get_pane_status(self, pane_id: str, *, tail_lines: int = 40) -> dict[str, Any]:
        self.calls.append(("get_pane_status", {"pane_id": pane_id, "tail_lines": tail_lines}))
        pane = self.panes.get(pane_id)
        if pane is None:
            raise bridge.BridgeNotFoundError(f"找不到 pane：{pane_id}")
        return {
            "pane_id": pane_id,
            "status": pane["status"],
            "tail_text": pane["tail_text"],
            "updated_at": pane["updated_at"],
        }

    def respond_pane(
        self,
        pane_id: str,
        *,
        action: str,
        text: str = "",
        keys: list[str] | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            ("respond_pane", {"pane_id": pane_id, "action": action, "text": text, "keys": list(keys or [])})
        )
        pane = self.panes.get(pane_id)
        if pane is None:
            raise bridge.BridgeNotFoundError(f"找不到 pane：{pane_id}")
        pane["status"] = "working"
        return {"accepted": True, "status": "working"}

    def cancel_pane(self, pane_id: str) -> bool:
        self.calls.append(("cancel_pane", {"pane_id": pane_id}))
        pane = self.panes.get(pane_id)
        if pane is None:
            raise bridge.BridgeNotFoundError(f"找不到 pane：{pane_id}")
        pane["status"] = "idle"
        return True


# =============================================================================
# 測試用 HTTP 伺服器夾具與請求輔助函式
# =============================================================================


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = TEST_TOKEN,
    body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)

    data: bytes | None = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        return err.code, json.loads(raw)


@pytest.fixture()
def bridge_env(tmp_path: Path) -> Iterator[dict[str, Any]]:
    allowed_root = tmp_path / "allowed"
    project_dir = allowed_root / "nyx"
    project_dir.mkdir(parents=True)
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir(parents=True)

    adapter = MockHerdrAdapter()
    config = bridge.BridgeConfig(
        bind_host="127.0.0.1",
        port=0,
        token=TEST_TOKEN,
        allowed_cwds=(allowed_root,),
    )
    server = bridge.create_bridge_server(config, adapter=adapter)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield {
            "base_url": base_url,
            "adapter": adapter,
            "config": config,
            "allowed_root": allowed_root,
            "project_dir": project_dir,
            "outside_dir": outside_dir,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)


# =============================================================================
# 1. 環境變數設定與安全預設檢查
# =============================================================================


def test_bridge_config_defaults_and_security_guards(tmp_path: Path) -> None:
    """預設綁定 127.0.0.1:18765，絕不允許 0.0.0.0，且 repr() 不可洩漏 token。"""
    cfg = bridge.BridgeConfig.from_env(
        {
            "AGENT_BRIDGE_TOKEN": TEST_TOKEN,
            "BRIDGE_ALLOWED_CWDS": f"{tmp_path},  ",
        }
    )
    assert cfg.bind_host == "127.0.0.1"
    assert cfg.port == 18765
    assert cfg.herdr_bin == "herdr"
    assert cfg.allowed_cwds == (tmp_path.resolve(),)
    assert TEST_TOKEN not in repr(cfg)

    for forbidden in ("0.0.0.0", "::", "[::]", "*"):
        with pytest.raises(ValueError, match="禁止"):
            bridge.BridgeConfig.from_env({"BRIDGE_BIND_HOST": forbidden})


# =============================================================================
# 2. Bearer Token 驗證（除 /health 外全數保護 + fail-closed）
# =============================================================================


def test_auth_required_for_all_non_health_endpoints(bridge_env: dict[str, Any]) -> None:
    """除 GET /health 外，所有端點缺 Token 或錯誤 Token 一律回 401。"""
    base_url = bridge_env["base_url"]
    project_dir = str(bridge_env["project_dir"])

    # /health 免 Token
    status, data = _http_json(base_url, "GET", "/health", token=None)
    assert status == 200
    assert data == {
        "ok": True,
        "protocol_version": "1.0",
        "herdr_version": "herdr 0.4.2",
        "herdr_alive": True,
        "supported_engines": ["codex", "pi"],
        "engines": ["codex", "pi"],
    }

    protected_cases: list[tuple[str, str, dict[str, Any] | None]] = [
        ("POST", "/workspaces/ensure", {"project_id": 1, "label": "p1", "cwd": project_dir}),
        ("DELETE", "/workspaces/ws_1", None),
        (
            "POST",
            "/panes/dispatch",
            {"workspace_id": "ws_1", "engine": "codex", "prompt": "hi", "cwd": project_dir},
        ),
        ("GET", "/panes/pane_1/status", None),
        ("POST", "/panes/pane_1/respond", {"action": "approve"}),
        ("POST", "/panes/pane_1/cancel", None),
        ("GET", f"/files/project-docs?cwd={urllib.parse.quote(project_dir)}", None),
    ]

    for method, path, body in protected_cases:
        # 1) 缺 Authorization
        code_missing, err_missing = _http_json(base_url, method, path, token=None, body=body)
        assert code_missing == 401, f"{method} {path} 缺 token 應回 401"
        assert err_missing["error"]["code"] == "unauthorized"

        # 2) 錯誤 Token
        code_wrong, err_wrong = _http_json(base_url, method, path, token="wrong-token", body=body)
        assert code_wrong == 401, f"{method} {path} 錯 token 應回 401"
        assert TEST_TOKEN not in json.dumps(err_wrong)

        # 3) 錯誤 Scheme（非 Bearer）
        code_scheme, _ = _http_json(
            base_url,
            method,
            path,
            token=None,
            body=body,
            extra_headers={"Authorization": f"Basic {TEST_TOKEN}"},
        )
        assert code_scheme == 401


def test_empty_configured_token_fails_closed(tmp_path: Path) -> None:
    """若伺服器未設定 token，所有受保護端點必須 fail-closed 回 401。"""
    server = bridge.create_bridge_server(
        bridge.BridgeConfig(bind_host="127.0.0.1", port=0, token="", allowed_cwds=(tmp_path,)),
        adapter=MockHerdrAdapter(),
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        code, _ = _http_json(
            base_url,
            "GET",
            f"/files/project-docs?cwd={urllib.parse.quote(str(tmp_path))}",
            token="",
        )
        assert code == 401
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)


# =============================================================================
# 3. cwd 白名單驗證、.. 穿越與 symlink 逃逸防禦
# =============================================================================


def test_cwd_whitelist_traversal_and_symlink_escape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證白名單內放行、白名單外拒絕、.. 穿越與 symlink 逃逸阻擋。"""
    allowed = tmp_path / "allowed"
    sub = allowed / "repo"
    sub.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir(parents=True)

    # 合法子目錄應放行
    assert bridge.validate_cwd(str(sub), (allowed,)) == sub.resolve()

    # 白名單外路徑 -> 403
    with pytest.raises(bridge.CwdForbiddenError):
        bridge.validate_cwd(str(outside), (allowed,))

    # .. 路徑穿越逃逸 -> 403
    traversal = f"{sub}{os.sep}..{os.sep}..{os.sep}outside"
    with pytest.raises(bridge.CwdForbiddenError):
        bridge.validate_cwd(traversal, (allowed,))

    # 相對路徑與 NUL 字元 -> 403
    with pytest.raises(bridge.CwdForbiddenError):
        bridge.validate_cwd("../outside", (allowed,))
    with pytest.raises(bridge.CwdForbiddenError):
        bridge.validate_cwd(f"{sub}\x00evil", (allowed,))

    # 空白白名單 -> 403 (fail-closed)
    with pytest.raises(bridge.CwdForbiddenError):
        bridge.validate_cwd(str(sub), ())

    # 實機 symlink 測試（Windows 無權限時改走下方確定性模擬驗證）
    symlink_path = allowed / "escape_link"
    created_real_symlink = False
    try:
        os.symlink(outside, symlink_path, target_is_directory=True)
        created_real_symlink = True
    except OSError:
        created_real_symlink = False

    if created_real_symlink:
        with pytest.raises(bridge.CwdForbiddenError):
            bridge.validate_cwd(str(symlink_path), (allowed,))

    # 確定性模擬 symlink 逃逸：即使 OS 權限不允許建 symlink，也必測 Path.resolve() 指向外部被擋下
    fake_link = allowed / "simulated_symlink"
    orig_resolve = Path.resolve

    def _fake_resolve(self: Path, strict: bool = False) -> Path:
        if self == fake_link:
            return orig_resolve(outside, strict=False)
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _fake_resolve)
    with pytest.raises(bridge.CwdForbiddenError):
        bridge.validate_cwd(str(fake_link), (allowed,))


# =============================================================================
# 4. ANSI 剝離、密鑰遮蔽與截斷測試
# =============================================================================


def test_sanitize_tail_text_ansi_secrets_and_truncation() -> None:
    """驗證 ANSI 色碼/OSC 剝離、Bearer/AIza/sk-/ghp_/Bridge Token 遮蔽與 4000 字末段截斷。"""
    raw = (
        "\x1b[32mINFO\x1b[0m \x1b]8;;https://example.com\x07link\x1b]8;;\x07\r\n"
        "Authorization: Bearer synthetic_bearer_token_abc12345\n"
        "GOOGLE_KEY=AIzaSyntheticTestOnly1234567890\n"
        "OPENAI_KEY=sk-proj-SyntheticTestOnly1234567890\n"
        "LEGACY_KEY=sk-SyntheticTestOnly1234567890\n"
        "GH_TOKEN=ghp_SyntheticTestOnly1234567890\n"
        f"LEAKED={TEST_TOKEN}\n"
        "\x1b[31mDONE\x1b[0m"
    )
    cleaned = bridge.sanitize_tail_text(raw, extra_secrets=(TEST_TOKEN,))
    assert "\x1b" not in cleaned
    assert "\r" not in cleaned
    assert "INFO link" in cleaned
    assert "DONE" in cleaned
    assert "synthetic_bearer_token_abc12345" not in cleaned
    assert "AIzaSyntheticTestOnly1234567890" not in cleaned
    assert "sk-proj-SyntheticTestOnly1234567890" not in cleaned
    assert "sk-SyntheticTestOnly1234567890" not in cleaned
    assert "ghp_SyntheticTestOnly1234567890" not in cleaned
    assert TEST_TOKEN not in cleaned
    assert "Bearer [REDACTED]" in cleaned
    assert "[REDACTED_GOOGLE_KEY]" in cleaned
    assert "[REDACTED_API_KEY]" in cleaned
    assert "[REDACTED_GH_TOKEN]" in cleaned
    assert "[REDACTED_BRIDGE_TOKEN]" in cleaned

    # 預設截斷至 4000 字並保留終端最新尾段
    long_text = "A" * 5000 + "TAIL_END_MARKER"
    truncated = bridge.sanitize_tail_text(long_text)
    assert len(truncated) == 4000
    assert truncated.endswith("TAIL_END_MARKER")


# =============================================================================
# 5. 全端點端到端流程測試（規格書第 4.2 節）
# =============================================================================


def test_full_workspace_and_pane_lifecycle_endpoints(bridge_env: dict[str, Any]) -> None:
    """驗證 workspaces/ensure、DELETE workspace、panes/dispatch、status、respond、cancel 完整閉環。"""
    base_url = bridge_env["base_url"]
    adapter: MockHerdrAdapter = bridge_env["adapter"]
    project_dir = str(bridge_env["project_dir"])
    outside_dir = str(bridge_env["outside_dir"])

    # 1) POST /workspaces/ensure：新建
    code, ws1 = _http_json(
        base_url,
        "POST",
        "/workspaces/ensure",
        body={"project_id": 7, "label": "proj-7", "cwd": project_dir, "existing_workspace_id": None},
    )
    assert code == 200
    assert ws1["workspace_id"] == "ws_1"
    assert ws1["reused"] is False
    assert Path(ws1["cwd"]) == bridge_env["project_dir"].resolve()

    # 2) POST /workspaces/ensure：復用既有 workspace
    code, ws1_reused = _http_json(
        base_url,
        "POST",
        "/workspaces/ensure",
        body={"project_id": 7, "label": "proj-7", "cwd": project_dir, "existing_workspace_id": "ws_1"},
    )
    assert code == 200
    assert ws1_reused["workspace_id"] == "ws_1"
    assert ws1_reused["reused"] is True

    # 白名單外 cwd 必須 403
    code, err = _http_json(
        base_url,
        "POST",
        "/workspaces/ensure",
        body={"project_id": 7, "label": "proj-7", "cwd": outside_dir},
    )
    assert code == 403
    assert err["error"]["code"] == "cwd_forbidden"

    # 3) POST /panes/dispatch：codex 與 pi 皆支援
    code, pane_codex = _http_json(
        base_url,
        "POST",
        "/panes/dispatch",
        body={
            "workspace_id": "ws_1",
            "engine": "codex",
            "pane_id": None,
            "prompt": "請執行 pytest 確認單元測試",
            "cwd": project_dir,
        },
    )
    assert code == 200
    assert pane_codex == {"pane_id": "pane_1", "engine": "codex", "status": "working"}

    code, pane_pi = _http_json(
        base_url,
        "POST",
        "/panes/dispatch",
        body={
            "workspace_id": "ws_1",
            "engine": "pi",
            "pane_id": None,
            "prompt": "檢查專案結構",
            "cwd": project_dir,
        },
    )
    assert code == 200
    assert pane_pi == {"pane_id": "pane_2", "engine": "pi", "status": "working"}

    # A3a 尚未開放 agy -> 501；非法引擎 -> 400
    code_agy, err_agy = _http_json(
        base_url,
        "POST",
        "/panes/dispatch",
        body={"workspace_id": "ws_1", "engine": "agy", "prompt": "hi", "cwd": project_dir},
    )
    assert code_agy == 501
    assert err_agy["error"]["code"] == "unsupported_engine"

    code_bad_eng, _ = _http_json(
        base_url,
        "POST",
        "/panes/dispatch",
        body={"workspace_id": "ws_1", "engine": "bash", "prompt": "rm -rf /", "cwd": project_dir},
    )
    assert code_bad_eng == 400

    # 4) GET /panes/{pane_id}/status：確認強制執行 ANSI 剝離、密鑰脫敏與截斷
    adapter.panes["pane_1"]["status"] = "blocked"
    adapter.panes["pane_1"]["tail_text"] = (
        "\x1b[33mNeed approval\x1b[0m: "
        "token=Bearer secret_inline_999999 "
        "key=AIzaDummySecretKey123456789 "
        "gh=ghp_DummyTokenValue1234567890 "
        + ("X" * 4200)
        + "END_PROMPT?"
    )
    code, st = _http_json(base_url, "GET", "/panes/pane_1/status?tail_lines=25")
    assert code == 200
    assert st["pane_id"] == "pane_1"
    assert st["status"] == "blocked"
    assert len(st["tail_text"]) == 4000
    assert st["tail_text"].endswith("END_PROMPT?")
    assert "\x1b" not in st["tail_text"]
    assert "secret_inline_999999" not in st["tail_text"]
    assert "AIzaDummySecretKey123456789" not in st["tail_text"]
    assert "ghp_DummyTokenValue1234567890" not in st["tail_text"]
    assert ("get_pane_status", {"pane_id": "pane_1", "tail_lines": 25}) in adapter.calls

    # 5) POST /panes/{pane_id}/respond：approve / reject / input / keys 與參數驗證
    for payload in (
        {"action": "approve"},
        {"action": "reject"},
        {"action": "input", "text": "請只修測試檔"},
        {"action": "keys", "keys": ["Down", "Enter"]},
    ):
        code, resp = _http_json(base_url, "POST", "/panes/pane_1/respond", body=payload)
        assert code == 200
        assert resp == {"accepted": True, "status": "working"}

    code_empty_input, _ = _http_json(
        base_url,
        "POST",
        "/panes/pane_1/respond",
        body={"action": "input", "text": "   "},
    )
    assert code_empty_input == 400

    code_empty_keys, _ = _http_json(
        base_url,
        "POST",
        "/panes/pane_1/respond",
        body={"action": "keys", "keys": []},
    )
    assert code_empty_keys == 400

    # 6) POST /panes/{pane_id}/cancel（允許空 body）
    code, cancelled = _http_json(base_url, "POST", "/panes/pane_1/cancel", body=None)
    assert code == 200
    assert cancelled == {"cancelled": True}
    assert adapter.panes["pane_1"]["status"] == "idle"

    # 7) DELETE /workspaces/{workspace_id}
    code, deleted = _http_json(base_url, "DELETE", "/workspaces/ws_1")
    assert code == 200
    assert deleted == {"closed": True}

    # 再次 DELETE 同一個 workspace 應優雅回傳 closed=False
    code, deleted_again = _http_json(base_url, "DELETE", "/workspaces/ws_1")
    assert code == 200
    assert deleted_again == {"closed": False}


# =============================================================================
# 6. GET /files/project-docs 測試（含前段截斷、防密鑰外洩與防逃逸）
# =============================================================================


def test_project_docs_endpoint_and_escape_protection(
    bridge_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 /files/project-docs 讀取 AGENTS.md/PROGRESS.md、前段截斷與阻擋越權/symlink 逃逸。"""
    base_url = bridge_env["base_url"]
    project_dir: Path = bridge_env["project_dir"]
    outside_dir: Path = bridge_env["outside_dir"]

    (project_dir / "AGENTS.md").write_text(
        "# 規則\n內含誤貼 sk-SyntheticLeakTest123456\n" + ("規" * 300),
        encoding="utf-8",
    )
    (project_dir / "PROGRESS.md").write_text("# 進度\n目前完成 Milestone A2", encoding="utf-8")

    # 正常讀取並限制 max_chars=120
    qs = urllib.parse.urlencode({"cwd": str(project_dir), "max_chars": 120})
    code, docs = _http_json(base_url, "GET", f"/files/project-docs?{qs}")
    assert code == 200
    assert docs["agents_md"].startswith("# 規則")
    assert len(docs["agents_md"]) <= 120
    assert "sk-SyntheticLeakTest123456" not in docs["agents_md"]
    assert "[REDACTED_API_KEY]" in docs["agents_md"]
    assert docs["progress_md"] == "# 進度\n目前完成 Milestone A2"

    # 缺少 cwd 參數 -> 400
    code_missing, _ = _http_json(base_url, "GET", "/files/project-docs")
    assert code_missing == 400

    # 嘗試 .. 逃逸 -> 403
    escape_cwd = f"{project_dir}{os.sep}..{os.sep}..{os.sep}outside"
    code_escape, _ = _http_json(
        base_url,
        "GET",
        f"/files/project-docs?{urllib.parse.urlencode({'cwd': escape_cwd})}",
    )
    assert code_escape == 403

    # 檔案不存在時回傳空字串
    empty_sub = bridge_env["allowed_root"] / "empty_repo"
    empty_sub.mkdir()
    code_empty, empty_docs = _http_json(
        base_url,
        "GET",
        f"/files/project-docs?{urllib.parse.urlencode({'cwd': str(empty_sub)})}",
    )
    assert code_empty == 200
    assert empty_docs == {"agents_md": "", "progress_md": ""}

    # 模擬 AGENTS.md 為指向外部機密檔的 symlink -> 必須回 403 阻擋
    secret_outside = outside_dir / "secret.txt"
    secret_outside.write_text("TOP_SECRET", encoding="utf-8")
    agents_file = project_dir / "AGENTS.md"
    orig_resolve = Path.resolve

    def _fake_doc_resolve(self: Path, strict: bool = False) -> Path:
        if self == agents_file:
            return orig_resolve(secret_outside, strict=False)
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _fake_doc_resolve)
    code_sym, err_sym = _http_json(
        base_url,
        "GET",
        f"/files/project-docs?{urllib.parse.urlencode({'cwd': str(project_dir)})}",
    )
    assert code_sym == 403
    assert err_sym["error"]["code"] == "cwd_forbidden"


# =============================================================================
# 7. HerdrCLIAdapter 實作與未安裝 herdr 優雅降級
# =============================================================================


def test_herdr_cli_adapter_graceful_when_missing(tmp_path: Path) -> None:
    """宿主機未安裝 herdr 時，/health 仍回傳 HTTP 200 且 herdr_alive=False。"""
    real_adapter = bridge.HerdrCLIAdapter(herdr_bin="__definitely_missing_herdr_binary__")
    server = bridge.create_bridge_server(
        bridge.BridgeConfig(bind_host="127.0.0.1", port=0, token=TEST_TOKEN, allowed_cwds=(tmp_path,)),
        adapter=real_adapter,
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        code, health = _http_json(base_url, "GET", "/health", token=None)
        assert code == 200
        assert health == {
            "ok": True,
            "protocol_version": "1.0",
            "herdr_version": "",
            "herdr_alive": False,
            "supported_engines": ["codex", "pi"],
            "engines": ["codex", "pi"],
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)


def test_herdr_cli_adapter_095_workspace_pane_and_agent_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    """驗證 HerdrCLIAdapter 100% 對齊 Herdr 0.9.5 實機 CLI 子命令、旗標與 JSON 回應格式。"""
    invoked: list[list[str]] = []
    panes_state: list[dict[str, Any]] = [
        {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1", "agent": None, "display_agent": None},
    ]

    def _ok(result: dict[str, Any]) -> str:
        return json.dumps({"id": "req-1", "result": result}, ensure_ascii=False)

    def _err(code: str, message: str) -> str:
        return json.dumps({"id": "req-1", "error": {"code": code, "message": message}}, ensure_ascii=False)

    def _fake_run(
        cmd: list[str],
        *,
        capture_output: bool = True,
        text: bool = True,
        timeout: float = 15.0,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        assert capture_output is True and text is True and check is False
        invoked.append(cmd)
        args = cmd[1:]

        if args == ["--version"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="herdr 0.9.5\n", stderr="")
        if args == ["status"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="Client: 0.9.5\nServer: running (pid 4242)\n", stderr="")

        if args[:2] == ["workspace", "create"]:
            assert "--no-focus" in args
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ok(
                    {
                        "type": "workspace_created",
                        "workspace": {"workspace_id": "w1", "label": "proj-3", "number": 1},
                        "tab": {"tab_id": "w1:t1"},
                        "root_pane": {"pane_id": "w1:p1", "workspace_id": "w1", "tab_id": "w1:t1"},
                    }
                ),
                stderr="",
            )
        if args == ["workspace", "list"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ok({"type": "workspace_list", "workspaces": [{"workspace_id": "w1", "label": "proj-3"}]}),
                stderr="",
            )
        if args[:2] == ["workspace", "get"]:
            ws_id = args[2]
            if ws_id == "w99":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=_ok({"type": "workspace_info", "workspace": {"workspace_id": "w99", "label": "personal"}}),
                    stderr="",
                )
            if ws_id == "w88":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=_ok({"type": "workspace_info", "workspace": {"workspace_id": "w88", "label": "proj-88"}}),
                    stderr="",
                )
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=_err("workspace_not_found", "not found"))
        if args[:2] == ["workspace", "close"]:
            assert "--group" not in args
            return subprocess.CompletedProcess(cmd, 0, stdout=_ok({"type": "ok"}), stderr="")

        if args[:2] == ["pane", "list"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ok({"type": "pane_list", "panes": list(panes_state)}),
                stderr="",
            )
        if args[:2] == ["pane", "split"]:
            assert "--no-focus" in args
            assert "--direction" in args
            new_pane = {"pane_id": "w1:p2", "workspace_id": "w1", "tab_id": "w1:t1", "agent": None}
            panes_state.append(new_pane)
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ok({"type": "pane_info", "pane": new_pane}),
                stderr="",
            )
        if args[:2] == ["agent", "start"]:
            pane_id = args[args.index("--pane") + 1]
            kind = args[args.index("--kind") + 1]
            for p in panes_state:
                if p["pane_id"] == pane_id:
                    p["agent"] = kind
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ok(
                    {
                        "type": "agent_started",
                        "agent": {"pane_id": pane_id, "agent": kind, "agent_status": "idle"},
                        "argv": [kind],
                    }
                ),
                stderr="",
            )
        if args[:2] == ["agent", "prompt"]:
            assert "--" not in args
            target = args[2]
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ok({"type": "agent_prompted", "agent": {"pane_id": target, "agent_status": "working"}}),
                stderr="",
            )
        if args[:2] == ["agent", "get"]:
            target = args[2]
            if target == "w1:p2":
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=_ok({"type": "agent_info", "agent": {"pane_id": target, "agent_status": "unknown"}}),
                    stderr="",
                )
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ok({"type": "agent_info", "agent": {"pane_id": target, "agent_status": "blocked"}}),
                stderr="",
            )
        if args[:2] == ["agent", "read"]:
            assert "--source" in args and "recent-unwrapped" in args
            assert "--lines" in args
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=_ok({"type": "pane_read", "read": {"pane_id": args[2], "text": "allow edit? [y/N]"}}),
                stderr="",
            )
        if args[:2] in (["agent", "send-keys"], ["pane", "send-keys"], ["pane", "send-text"]):
            assert "--" not in args
            return subprocess.CompletedProcess(cmd, 0, stdout=_ok({"type": "ok"}), stderr="")

        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=_err("unknown_command", f"unexpected {args}"))

    monkeypatch.setattr(subprocess, "run", _fake_run)
    adapter = bridge.HerdrCLIAdapter(herdr_bin="/home/nyxuser/.local/bin/herdr")

    # 1) health
    h = adapter.health()
    assert h["herdr_alive"] is True
    assert h["herdr_version"] == "herdr 0.9.5"

    # 2) workspace create (--no-focus) 與 reuse
    ws = adapter.ensure_workspace(project_id=3, label="proj-3", cwd="/srv/docker/compose/nyx")
    assert ws == {"workspace_id": "w1", "reused": False, "cwd": "/srv/docker/compose/nyx"}
    ws_reused = adapter.ensure_workspace(
        project_id=3,
        label="proj-3",
        cwd="/srv/docker/compose/nyx",
        existing_workspace_id="w1",
    )
    assert ws_reused == {"workspace_id": "w1", "reused": True, "cwd": "/srv/docker/compose/nyx"}

    # 3) 首次派工 codex 應復用乾淨 root_pane (w1:p1) 並呼叫 agent start + agent prompt
    p1 = adapter.dispatch_pane(
        workspace_id="w1",
        engine="codex",
        cwd="/srv/docker/compose/nyx",
        prompt="- run tests",
    )
    assert p1 == {"pane_id": "w1:p1", "engine": "codex", "status": "working"}
    assert [
        "/home/nyxuser/.local/bin/herdr",
        "agent",
        "start",
        "nyx-codex-w1-p1",
        "--kind",
        "codex",
        "--pane",
        "w1:p1",
    ] in invoked
    assert ["/home/nyxuser/.local/bin/herdr", "agent", "prompt", "w1:p1", " - run tests"] in invoked

    # 4) 同 workspace 再派工 pi 應先 pane split --no-focus 得 w1:p2 再啟動 pi
    p2 = adapter.dispatch_pane(
        workspace_id="w1",
        engine="pi",
        cwd="/srv/docker/compose/nyx",
        prompt="check repo",
    )
    assert p2 == {"pane_id": "w1:p2", "engine": "pi", "status": "working"}
    assert any(cmd[1:3] == ["pane", "split"] and "--no-focus" in cmd for cmd in invoked)

    # 5) 狀態與輸出查詢（含 unknown -> working 防誤判完成）
    st1 = adapter.get_pane_status("w1:p1", tail_lines=30)
    assert st1["status"] == "blocked"
    assert "allow edit?" in st1["tail_text"]
    st2 = adapter.get_pane_status("w1:p2", tail_lines=20)
    assert st2["status"] == "working"

    # 6) 回應與中斷：approve / reject / input / keys（含別名正規化）/ cancel (ctrl+c)
    assert adapter.respond_pane("w1:p1", action="approve")["accepted"] is True
    assert ["/home/nyxuser/.local/bin/herdr", "agent", "send-keys", "w1:p1", "y", "enter"] in invoked
    assert adapter.respond_pane("w1:p1", action="reject")["accepted"] is True
    assert ["/home/nyxuser/.local/bin/herdr", "agent", "send-keys", "w1:p1", "n", "enter"] in invoked
    assert adapter.respond_pane("w1:p1", action="input", text="只跑單元測試")["accepted"] is True
    assert ["/home/nyxuser/.local/bin/herdr", "pane", "send-text", "w1:p1", "只跑單元測試"] in invoked
    assert adapter.respond_pane("w1:p1", action="keys", keys=["C-c", "Escape", "Enter"])["accepted"] is True
    assert ["/home/nyxuser/.local/bin/herdr", "agent", "send-keys", "w1:p1", "ctrl+c", "esc", "enter"] in invoked
    assert adapter.cancel_pane("w1:p1") is True
    assert ["/home/nyxuser/.local/bin/herdr", "agent", "send-keys", "w1:p1", "ctrl+c"] in invoked

    # 7) 安全規則：拒絕關閉非自有個人 workspace (w99)，允許關閉自有 (w1) 與納管 (w88)
    with pytest.raises(bridge.BridgeError) as exc_info:
        adapter.close_workspace("w99")
    assert exc_info.value.status_code == 403
    assert exc_info.value.error_code == "workspace_not_owned"
    assert not any(cmd[1:] == ["workspace", "close", "w99"] for cmd in invoked)

    assert adapter.close_workspace("w88") is True
    assert adapter.close_workspace("w1") is True
    assert adapter.close_workspace("w_missing") is False
    assert all(cmd[0] == "/home/nyxuser/.local/bin/herdr" for cmd in invoked)


def test_herdr_cli_adapter_status_stopped_and_blocked_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """驗證 herdr status 回報未啟動、agent_not_ready/agent_blocked 與窗格已退出之優雅處理。"""

    def _err(code: str, message: str) -> str:
        return json.dumps({"id": "req-e", "error": {"code": code, "message": message}}, ensure_ascii=False)

    def _fake_run(
        cmd: list[str],
        *,
        capture_output: bool = True,
        text: bool = True,
        timeout: float = 15.0,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        args = cmd[1:]
        if args == ["--version"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="herdr 0.9.5\n", stderr="")
        if args == ["status"]:
            # 即使 exit=0，只要輸出顯示 Server not running，就必須判定 herdr_alive=False
            return subprocess.CompletedProcess(cmd, 0, stdout="Client: 0.9.5\nServer: not running\n", stderr="")
        if args[:2] == ["pane", "list"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps({"id": "1", "result": {"type": "pane_list", "panes": [{"pane_id": "w2:p1"}]}}),
                stderr="",
            )
        if args[:2] == ["agent", "start"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=_err("agent_not_ready", "blocked on trust UI"))
        if args[:2] == ["agent", "prompt"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=_err("agent_blocked", "waiting for approval"))
        if args[:2] == ["agent", "get"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=_err("agent_not_found", "no agent"))
        if args[:2] == ["pane", "get"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=_err("pane_not_found", "pane closed"))
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=_err("unexpected", "unexpected"))

    monkeypatch.setattr(subprocess, "run", _fake_run)
    adapter = bridge.HerdrCLIAdapter(herdr_bin="herdr")

    h = adapter.health()
    assert h["herdr_version"] == "herdr 0.9.5"
    assert h["herdr_alive"] is False

    # 啟動期間卡在 trust/approval UI -> agent_not_ready 應優雅回傳 status="blocked"
    res_start = adapter.dispatch_pane(workspace_id="w2", engine="codex", cwd="/srv/nyx", prompt="hi")
    assert res_start == {"pane_id": "w2:p1", "engine": "codex", "status": "blocked"}

    # 已處於 blocked 的 pane 再送 prompt -> agent_blocked 應優雅回傳 status="blocked"
    res_prompt = adapter.dispatch_pane(
        workspace_id="w2",
        engine="codex",
        cwd="/srv/nyx",
        prompt="continue",
        pane_id="w2:p1",
    )
    assert res_prompt == {"pane_id": "w2:p1", "engine": "codex", "status": "blocked"}

    # 窗格已不存在 -> get_pane_status 優雅回傳 exited
    st = adapter.get_pane_status("w2:p1")
    assert st["status"] == "exited"
    assert st["tail_text"] == ""


def test_http_routes_accept_herdr_colon_pane_ids(bridge_env: dict[str, Any]) -> None:
    """驗證 HTTP 路由支援 Herdr 0.9.5 實機帶冒號之不透明 ID（如 w1:p1 與 URL 編碼 w1%3Ap1）。"""
    base_url = bridge_env["base_url"]
    adapter: MockHerdrAdapter = bridge_env["adapter"]
    adapter.panes["w1:p1"] = {
        "workspace_id": "w1",
        "engine": "codex",
        "cwd": str(bridge_env["project_dir"]),
        "status": "blocked",
        "tail_text": "confirm?",
        "updated_at": "2026-12-04T08:00:00+00:00",
    }

    code1, st1 = _http_json(base_url, "GET", "/panes/w1:p1/status?tail_lines=20")
    assert code1 == 200
    assert st1["pane_id"] == "w1:p1"
    assert st1["status"] == "blocked"

    code2, resp = _http_json(base_url, "POST", "/panes/w1%3Ap1/respond", body={"action": "approve"})
    assert code2 == 200
    assert resp == {"accepted": True, "status": "working"}

    code3, cancelled = _http_json(base_url, "POST", "/panes/w1%3Ap1/cancel")
    assert code3 == 200
    assert cancelled == {"cancelled": True}
