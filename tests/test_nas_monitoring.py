"""Milestone A2 離線測試：NAS 唯讀監控（psutil、docker-socket-proxy 機密遮罩與 ZFS/Sanoid/SMART 快照）。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.config import Settings
from nyx.llm import ToolCall
from nyx.tools import (
    NASMonitorService,
    ToolContext,
    ToolRegistry,
    create_nas_monitoring_tools,
    parse_disk_mounts,
    read_linux_temperatures,
)
from nyx.web import create_app


# =============================================================================
# 1. get_nas_health：溫度感測器、高溫警示、磁碟掛載與 5 秒快取測試
# =============================================================================


async def test_nas_health_hwmon_temperatures_alerts_and_cache(tmp_path: Path) -> None:
    """驗證 sysfs hwmon 溫度讀取、超過 70°C 自動告警、磁碟解析與 5 秒快取機制。"""
    assert parse_disk_mounts("rootfs=/host/rootfs, srv=/host/srv, tank=/host/tank") == [
        ("rootfs", "/host/rootfs"),
        ("srv", "/host/srv"),
        ("tank", "/host/tank"),
    ]

    hwmon = tmp_path / "hwmon"
    cpu_node = hwmon / "hwmon5"
    cpu_node.mkdir(parents=True)
    (cpu_node / "name").write_text("coretemp\n", encoding="utf-8")
    (cpu_node / "temp1_label").write_text("Package id 0\n", encoding="utf-8")
    (cpu_node / "temp1_input").write_text("36000\n", encoding="utf-8")

    nvme_node = hwmon / "hwmon2"
    nvme_node.mkdir(parents=True)
    (nvme_node / "name").write_text("nvme\n", encoding="utf-8")
    (nvme_node / "temp1_label").write_text("Composite\n", encoding="utf-8")
    (nvme_node / "temp1_input").write_text("74500\n", encoding="utf-8")  # > 70°C 應觸發高溫告警

    temps = read_linux_temperatures(hwmon_dir=hwmon, thermal_dir=tmp_path / "no_thermal")
    assert len(temps) == 2
    assert any(t["device"] == "CPU" and t["temp_c"] == 36.0 for t in temps)
    assert any(t["device"] == "NVMe" and t["temp_c"] == 74.5 for t in temps)

    monitor = NASMonitorService(
        hwmon_path=str(hwmon),
        thermal_path=str(tmp_path / "no_thermal"),
        disk_mounts=f"work={tmp_path}",
        cache_ttl_seconds=5.0,
    )

    res1 = await monitor.get_nas_health(include_disks=True, include_temps=True)
    assert res1["status"] == "warning"
    assert any("NVMe" in a and "74.5" in a for a in res1["alerts"])
    assert res1["cpu"]["logical_cores"] >= 1
    assert res1["memory"]["total_gb"] > 0
    assert res1["disks"][0]["label"] == "work"
    assert res1["disks"][0]["total_gb"] > 0

    # 5 秒快取內重複呼叫應回傳完全同一個快取物件
    res2 = await monitor.get_nas_health(include_disks=True, include_temps=True)
    assert res2 is res1


# =============================================================================
# 2. get_docker_status：唯讀 proxy、異常篩選與 Config.Env 嚴格機密遮罩測試
# =============================================================================


async def test_docker_status_proxy_unhealthy_filter_and_strict_env_redaction() -> None:
    """驗證 docker-socket-proxy 統計、單容器查詢與絕對不外洩 Config.Env 任何金鑰。"""
    fake_containers = [
        {
            "Id": "aaa111",
            "Names": ["/nyx"],
            "Image": "nyx:latest",
            "State": "running",
            "Status": "Up 24 hours (healthy)",
        },
        {
            "Id": "bbb222",
            "Names": ["/immich_server"],
            "Image": "ghcr.io/immich-app/immich-server:v3",
            "State": "running",
            "Status": "Up 2 weeks (healthy)",
        },
        {
            "Id": "ccc333",
            "Names": ["/suwayomi"],
            "Image": "ghcr.io/suwayomi/suwayomi-server:stable",
            "State": "running",
            "Status": "Up 3 hours (unhealthy)",
        },
    ]
    fake_inspect = {
        "Name": "/suwayomi",
        "RestartCount": 4,
        "State": {
            "Status": "running",
            "Running": True,
            "OOMKilled": False,
            "ExitCode": 0,
            "StartedAt": "2026-11-29T10:00:00Z",
            "Health": {"Status": "unhealthy"},
        },
        "Config": {
            "Image": "ghcr.io/suwayomi/suwayomi-server:stable",
            # 模擬他容器敏感環境變數，工具層必須嚴格丟棄，絕不可出現在輸出中
            "Env": [
                "DB_PASSWORD=SUPER_SECRET_DB_PASS",
                "GEMINI_API_KEY=SECRET_KEY_NEVER_LEAK",
            ],
        },
    }

    async def fake_docker_get(url: str) -> Any:
        if url.endswith("/containers/json?all=1"):
            return fake_containers
        if url.endswith("/containers/ccc333/json"):
            return fake_inspect
        raise AssertionError(f"Unexpected URL: {url}")

    monitor = NASMonitorService(
        docker_proxy_url="http://docker-proxy:2375",
        docker_get_json=fake_docker_get,
    )
    registry = ToolRegistry(create_nas_monitoring_tools(monitor))
    ctx = ToolContext(character_id="kuro", session_id=1)

    # 1. 總覽與異常警示
    r_all = await registry.execute(
        ToolCall(id="d1", name="get_docker_status", arguments={"only_unhealthy": True}),
        ctx,
    )
    assert r_all.is_error is False
    data_all = json.loads(r_all.output)
    assert data_all["status"] == "warning"
    assert data_all["summary"] == {
        "total": 3,
        "running": 3,
        "exited": 0,
        "restarting": 0,
        "unhealthy": 1,
    }
    assert [c["name"] for c in data_all["containers"]] == ["suwayomi"]

    # 2. 單一容器 inspect：取得 restart_count 但嚴格遮罩 Config.Env
    r_one = await registry.execute(
        ToolCall(id="d2", name="get_docker_status", arguments={"container_name": "suwayomi"}),
        ctx,
    )
    assert r_one.is_error is False
    assert "SUPER_SECRET_DB_PASS" not in r_one.output
    assert "SECRET_KEY_NEVER_LEAK" not in r_one.output
    data_one = json.loads(r_one.output)
    assert data_one["matched"][0]["restart_count"] == 4
    assert data_one["matched"][0]["health"] == "unhealthy"

    # 3. 未設定 proxy 時安全回傳提示不拋錯
    monitor_no_proxy = NASMonitorService(docker_proxy_url="")
    res_no_proxy = await monitor_no_proxy.get_docker_status()
    assert res_no_proxy["available"] is False


# =============================================================================
# 3. get_nas_storage_and_jobs：ZFS、Sanoid 快照、SMART 與系統排程快照測試
# =============================================================================


async def test_nas_storage_and_jobs_healthy_and_alert_detection(tmp_path: Path) -> None:
    """驗證 host_health.json 健康判讀，以及 ZFS 降級／快照過期／smartd 告警偵測。"""
    now = datetime(2026, 11, 29, 23, 0, tzinfo=UTC)
    health_file = tmp_path / "host_health.json"

    # 1. 檔案不存在時友善回報
    monitor = NASMonitorService(host_health_path=health_file, clock=lambda: now)
    missing = await monitor.get_nas_storage_and_jobs()
    assert missing["available"] is False

    # 2. 寫入健康快照
    healthy_payload = {
        "generated_at": (now - timedelta(minutes=5)).isoformat(),
        "zfs": {
            "pool": "tank",
            "state": "ONLINE",
            "last_scrub": "scrub repaired 0B in 00:43:01 with 0 errors on Sun Nov 8 2026",
            "errors": "No known data errors",
            "vdevs": [
                {"name": "ata-WDC_1", "state": "ONLINE", "read": 0, "write": 0, "cksum": 0},
                {"name": "ata-WDC_2", "state": "ONLINE", "read": 0, "write": 0, "cksum": 0},
            ],
        },
        "sanoid": {
            "total_snapshots": 840,
            "datasets": [
                {
                    "dataset": "tank/photos",
                    "latest_snapshot": "autosnap_2026-11-29_22:00:02_hourly",
                    "latest_created_at": (now - timedelta(minutes=45)).isoformat(),
                }
            ],
        },
        "services": {
            "smartd.service": "active",
            "sanoid.timer": "active",
            "zfs-scrub-monthly@tank.timer": "active",
            "fstrim.timer": "active",
            "e2scrub_all.timer": "active",
        },
        "smartd_warnings": [],
    }
    health_file.write_text(json.dumps(healthy_payload, ensure_ascii=False), encoding="utf-8")
    ok_res = await monitor.get_nas_storage_and_jobs()
    assert ok_res["available"] is True
    assert ok_res["status"] == "healthy"
    assert ok_res["alerts"] == []
    assert ok_res["sanoid"]["total_snapshots"] == 840

    # 3. 模擬多項異常：快照檔過期 > 90 分鐘、ZFS DEGRADED + CKSUM 錯誤、dataset 快照逾 3 小時、smartd 異常
    broken_payload = {
        "generated_at": (now - timedelta(minutes=105)).isoformat(),
        "zfs": {
            "pool": "tank",
            "state": "DEGRADED",
            "vdevs": [
                {"name": "ata-WDC_1", "state": "DEGRADED", "read": 0, "write": 0, "cksum": 3},
            ],
        },
        "sanoid": {
            "total_snapshots": 840,
            "datasets": [
                {
                    "dataset": "tank/photos",
                    "latest_snapshot": "old_snap",
                    "latest_created_at": (now - timedelta(hours=3, minutes=30)).isoformat(),
                }
            ],
        },
        "services": {
            "smartd.service": "failed",
            "sanoid.timer": "active",
        },
        "smartd_warnings": ["2026-11-29 smartd: Device /dev/sdb pending sector count increased"],
    }
    health_file.write_text(json.dumps(broken_payload, ensure_ascii=False), encoding="utf-8")
    warn_res = await monitor.get_nas_storage_and_jobs()
    assert warn_res["status"] == "warning"
    joined_alerts = "\n".join(warn_res["alerts"])
    assert "未更新" in joined_alerts
    assert "DEGRADED" in joined_alerts
    assert "tank/photos" in joined_alerts
    assert "smartd.service" in joined_alerts
    assert "smartd 近 24 小時" in joined_alerts


# =============================================================================
# 4. FastAPI /api/debug/nas 與預設 ToolRegistry 掛載驗證
# =============================================================================


def test_web_app_mounts_nas_tools_and_debug_endpoint(tmp_path: Path) -> None:
    """驗證 create_app 自動註冊 3 支 NAS 監控工具，且 GET /api/debug/nas 正常回傳。"""
    base_settings = Settings(_env_file=None)
    test_settings = Settings(
        _env_file=None,
        project_root=base_settings.project_root,
        characters_dir=base_settings.resolved_characters_dir,
        db_path=tmp_path / "nas_web.db",
        media_dir=tmp_path / "media",
        nas_host_health_path=tmp_path / "host_health.json",
    )

    app = create_app(
        settings=test_settings,
        enable_dream_loop=False,
        enable_trend_loop=False,
    )
    with TestClient(app) as client:
        container = app.state.nyx
        assert container.tool_registry is not None
        # v2 Phase 1：主 Agent 固定 5 支入口，NAS 監控已下沉至 delegate_to_agent_host
        assert "delegate_to_agent_host" in container.tool_registry
        assert len(container.tool_registry.list_tools()) == 5
        assert "get_nas_health" not in container.tool_registry

        res = client.get("/api/debug/nas")
        assert res.status_code == 200
        data = res.json()
        assert "health" in data
        assert "docker" in data
        assert "storage_and_jobs" in data
        assert data["health"]["memory"]["total_gb"] > 0


def test_host_health_collector_prunes_history_at_336_entries() -> None:
    """驗證宿主機每小時快照累積超過 14 天（336 筆）時，會自動刪除最舊紀錄避免檔案膨脹。"""
    import importlib.util

    script_path = Path(__file__).resolve().parents[1] / "deploy" / "nas" / "collect_host_health.py"
    spec = importlib.util.spec_from_file_location("collect_host_health", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.MAX_HISTORY_ENTRIES == 336

    history: list[dict[str, Any]] = []
    for idx in range(350):
        history = mod.append_bounded_history(
            history,
            {"seq": idx, "zfs_state": "ONLINE"},
        )

    assert len(history) == 336
    # 最舊的 0~13 應已自動刪除，僅保留最新 14~349
    assert history[0]["seq"] == 14
    assert history[-1]["seq"] == 349


@pytest.mark.asyncio
async def test_nas_monitor_service_prefers_ops_bridge_for_docker_and_host_health() -> None:
    """驗證無 nyx-docker-proxy 與無 host_health.json 時，NASMonitorService 統一透過 ops_bridge 完成查詢且絕不洩漏 Env。"""
    fixed_now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)

    class _FakeOpsBridge:
        is_configured = True

        async def docker_list_containers(self) -> dict[str, Any]:
            return {
                "containers": [
                    {
                        "id": "111",
                        "name": "nyx",
                        "image": "nyx:latest",
                        "state": "running",
                        "status": "Up 3 hours (healthy)",
                        "health": "healthy",
                        "running": True,
                        "Env": ["GEMINI_API_KEY=should_not_leak"],
                    },
                    {
                        "id": "222",
                        "name": "suwayomi",
                        "image": "ghcr.io/suwayomi/tachidesk:latest",
                        "state": "running",
                        "status": "Up 1 hour",
                        "health": "none",
                        "running": True,
                    },
                ]
            }

        async def host_health(self, *, force: bool = False) -> dict[str, Any]:
            return {
                "generated_at": "2026-12-13T11:55:00+00:00",
                "max_history_entries": 336,
                "zfs": {"pool": "tank", "state": "ONLINE", "vdevs": []},
                "sanoid": {
                    "total_snapshots": 50,
                    "datasets": [
                        {"dataset": "tank/photos", "latest_snapshot": "autosnap_1", "latest_created_at": "2026-12-13T11:30:00+00:00"}
                    ],
                },
                "services": {"smartd.service": "active", "sanoid.timer": "active"},
                "smartd_warnings": [],
                "smartd_journal_accessible": True,
                "history": [{"generated_at": "2026-12-13T11:55:00+00:00", "zfs_state": "ONLINE"}],
            }

    monitor = NASMonitorService(
        docker_proxy_url="",
        host_health_path=None,
        ops_bridge=_FakeOpsBridge(),
        clock=lambda: fixed_now,
    )
    docker_res = await monitor.get_docker_status()
    assert docker_res["available"] is True
    assert docker_res["summary"]["total"] == 2
    assert docker_res["summary"]["running"] == 2
    assert "should_not_leak" not in str(docker_res)

    single_res = await monitor.get_docker_status(container_name="suwayomi")
    assert single_res["available"] is True
    assert len(single_res["matched"]) == 1
    assert single_res["matched"][0]["name"] == "suwayomi"

    hh_res = await monitor.get_nas_storage_and_jobs()
    assert hh_res["available"] is True
    assert hh_res["status"] == "healthy"
    assert hh_res["zfs"]["state"] == "ONLINE"
    assert hh_res["services"]["smartd.service"] == "active"
