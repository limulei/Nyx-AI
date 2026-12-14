"""NAS 唯讀監控工具（Milestone A2 / 方案 C 整併版：psutil + Host Ops Bridge）。

提供 3 支高內聚唯讀工具（全部 `risk_level="read_only"`）：
1. `get_nas_health(include_disks=True, include_temps=True)`：
   透過 `psutil` 與唯讀掛載之 `/host/proc`、`/sys/class/hwmon`、`/sys/class/thermal`
   讀取宿主機 CPU、負載、開機天數、RAM/Swap、磁碟空間與溫度感測器，內建 5 秒快取與門檻警示。
2. `get_docker_status(only_unhealthy=False, container_name=None)`：
   優先透過宿主機 `nyx-ops-bridge`（`GET /v1/docker/containers`）取得白名單容器狀態摘要
   （選填相容舊 `docker-socket-proxy`），**嚴格丟棄 `Config.Env`** 杜絕他容器機密外洩。
3. `get_nas_storage_and_jobs()`：
   優先透過宿主機 `nyx-ops-bridge`（`GET /v1/host/health`，內建 10 分鐘快取）取得 ZFS `tank` 狀態與 Scrub、
   `sanoid` 5 個 dataset 最新快照時間、`smartd` 與 systemd timer 狀態（可向下相容本地 `host_health.json`），
   不開容器特權、**絕不呼叫 `smartctl`**，100% 尊重 `-n standby` 不喚醒休眠硬碟。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

from nyx.tools.models import ToolContext, ToolDefinition

DEFAULT_NAS_CACHE_TTL_SECONDS: float = 5.0
TEMP_WARN_C: float = 70.0
RAM_WARN_PCT: float = 85.0
DISK_WARN_PCT: float = 85.0
SNAPSHOT_STALE_HOURS: float = 2.0
HOST_HEALTH_STALE_MINUTES: float = 90.0

# Linux hwmon 感測器友善名稱對照（貼合 Debian NAS 實機硬體）
_HWMON_FRIENDLY_NAMES: dict[str, str] = {
    "coretemp": "CPU",
    "k10temp": "CPU",
    "nvme": "NVMe",
    "pch_cannonlake": "晶片組(PCH)",
    "acpitz": "主機板(ACPI)",
    "drivetemp": "硬碟",
}


def parse_disk_mounts(spec: str) -> list[tuple[str, str]]:
    """解析 `label=path,label2=path2` 格式磁碟掛載點設定；留空時回落至系統根目錄。"""
    mounts: list[tuple[str, str]] = []
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        if "=" in item:
            label, path_str = item.split("=", maxsplit=1)
            label, path_str = label.strip(), path_str.strip()
            if label and path_str:
                mounts.append((label, path_str))
        else:
            mounts.append((item, item))
    if mounts:
        return mounts
    if sys.platform == "win32":
        anchor = Path.cwd().anchor or "C:\\"
        return [("system", anchor)]
    return [("rootfs", "/")]


def _bytes_to_gb(value: int | float) -> float:
    return round(float(value) / (1024**3), 2)


def read_linux_temperatures(
    *,
    hwmon_dir: Path = Path("/sys/class/hwmon"),
    thermal_dir: Path = Path("/sys/class/thermal"),
) -> list[dict[str, Any]]:
    """純標準庫唯讀讀取 Linux `/sys/class/hwmon` 與 `/sys/class/thermal` 溫度感測器。"""
    readings: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()

    if hwmon_dir.is_dir():
        for node in sorted(hwmon_dir.iterdir()):
            if not node.is_dir():
                continue
            name_file = node / "name"
            try:
                sensor_raw = name_file.read_text(encoding="utf-8").strip() if name_file.is_file() else node.name
            except OSError:
                continue
            sensor_label = _HWMON_FRIENDLY_NAMES.get(sensor_raw, sensor_raw)

            for temp_input in sorted(node.glob("temp*_input")):
                prefix = temp_input.name[: -len("_input")]
                label_file = node / f"{prefix}_label"
                try:
                    milli_c = int(temp_input.read_text(encoding="utf-8").strip())
                except (OSError, ValueError):
                    continue
                temp_c = round(milli_c / 1000.0, 1)
                if temp_c <= 0.0 or temp_c > 150.0:
                    continue
                try:
                    sub_label = label_file.read_text(encoding="utf-8").strip() if label_file.is_file() else prefix
                except OSError:
                    sub_label = prefix
                key = (sensor_raw, sub_label)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                readings.append(
                    {
                        "sensor": sensor_raw,
                        "device": sensor_label,
                        "label": sub_label,
                        "temp_c": temp_c,
                    }
                )

    # 若 hwmon 無結果或缺少 thermal_zone，補充讀取 thermal_zone
    if not readings and thermal_dir.is_dir():
        for zone in sorted(thermal_dir.glob("thermal_zone*")):
            type_file = zone / "type"
            temp_file = zone / "temp"
            if not temp_file.is_file():
                continue
            try:
                zone_type = type_file.read_text(encoding="utf-8").strip() if type_file.is_file() else zone.name
                milli_c = int(temp_file.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                continue
            temp_c = round(milli_c / 1000.0, 1)
            if temp_c <= 0.0 or temp_c > 150.0:
                continue
            readings.append(
                {
                    "sensor": zone_type,
                    "device": _HWMON_FRIENDLY_NAMES.get(zone_type, zone_type),
                    "label": zone.name,
                    "temp_c": temp_c,
                }
            )

    return readings


def _extract_safe_container_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """僅從 Docker `/containers/json` 項目擷取白名單欄位（絕不讀入環境變數或機密）。"""
    raw_names = raw.get("Names") or []
    name = str(raw_names[0]).lstrip("/") if raw_names else str(raw.get("Id", ""))[:12]
    status_text = str(raw.get("Status", "") or "")
    state = str(raw.get("State", "") or "").lower()

    health = "none"
    lower_status = status_text.lower()
    if "(unhealthy)" in lower_status:
        health = "unhealthy"
    elif "(healthy)" in lower_status:
        health = "healthy"
    elif "(health: starting)" in lower_status:
        health = "starting"

    return {
        "name": name,
        "image": str(raw.get("Image", "") or ""),
        "state": state,
        "status": status_text,
        "health": health,
    }


def _extract_safe_container_inspect(raw: dict[str, Any]) -> dict[str, Any]:
    """從 Docker `/containers/{id}/json` 僅取白名單狀態欄位，嚴格丟棄 `Config.Env` 與機密。"""
    state_obj = raw.get("State") if isinstance(raw.get("State"), dict) else {}
    health_obj = state_obj.get("Health") if isinstance(state_obj.get("Health"), dict) else {}
    config_obj = raw.get("Config") if isinstance(raw.get("Config"), dict) else {}
    return {
        "name": str(raw.get("Name", "") or "").lstrip("/"),
        "image": str(config_obj.get("Image", "") or ""),
        "state": str(state_obj.get("Status", "") or "").lower(),
        "running": bool(state_obj.get("Running", False)),
        "oom_killed": bool(state_obj.get("OOMKilled", False)),
        "exit_code": int(state_obj.get("ExitCode", 0) or 0),
        "restart_count": int(raw.get("RestartCount", 0) or 0),
        "started_at": str(state_obj.get("StartedAt", "") or ""),
        "health": str(health_obj.get("Status", "none") or "none").lower(),
    }


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def _default_docker_get_json(url: str, *, timeout: float = 5.0) -> Any:
    """以 `httpx` 非同步呼叫內部唯讀 `docker-socket-proxy` HTTP API。"""
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.json()


class NASMonitorService:
    """整合系統資源、Docker 唯讀狀態與宿主機儲存／排程快照的輕量監控服務。"""

    def __init__(
        self,
        *,
        procfs_path: str = "",
        hwmon_path: str = "/sys/class/hwmon",
        thermal_path: str = "/sys/class/thermal",
        disk_mounts: str = "",
        docker_proxy_url: str = "",
        host_health_path: Path | None = None,
        ops_bridge: Any | None = None,
        cache_ttl_seconds: float = DEFAULT_NAS_CACHE_TTL_SECONDS,
        docker_get_json: Callable[[str], Awaitable[Any]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._procfs_path: str = procfs_path.strip()
        self._hwmon_path: Path = Path(hwmon_path)
        self._thermal_path: Path = Path(thermal_path)
        self._disk_mounts: list[tuple[str, str]] = parse_disk_mounts(disk_mounts)
        self._docker_proxy_url: str = docker_proxy_url.strip().rstrip("/")
        self._host_health_path: Path | None = host_health_path
        self._ops_bridge: Any | None = ops_bridge
        self._cache_ttl_seconds: float = max(0.0, cache_ttl_seconds)
        self._docker_get_json = docker_get_json or (lambda u: _default_docker_get_json(u))
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))

        # 5 秒短快取，避免連續追問重複掃描系統
        self._health_cache: dict[tuple[bool, bool], tuple[float, dict[str, Any]]] = {}

    def _collect_health_sync(
        self,
        *,
        include_disks: bool,
        include_temps: bool,
    ) -> dict[str, Any]:
        """在執行緒池內執行阻塞式 `psutil` 與 sysfs 唯讀採樣，避免卡住 FastAPI Event Loop。"""
        if self._procfs_path and hasattr(psutil, "PROCFS_PATH") and Path(self._procfs_path).is_dir():
            psutil.PROCFS_PATH = self._procfs_path

        cpu_percent = round(float(psutil.cpu_percent(interval=0.15)), 1)
        cpu_count = int(psutil.cpu_count(logical=True) or 1)
        try:
            load_1, load_5, load_15 = os.getloadavg()
            load_avg = [round(load_1, 2), round(load_5, 2), round(load_15, 2)]
        except (AttributeError, OSError):
            load_avg = None

        boot_ts = float(psutil.boot_time())
        uptime_seconds = max(0.0, time.time() - boot_ts)
        uptime_days = round(uptime_seconds / 86400.0, 2)

        vm = psutil.virtual_memory()
        swap = psutil.swap_memory()
        memory_info = {
            "total_gb": _bytes_to_gb(vm.total),
            "used_gb": _bytes_to_gb(vm.used),
            "available_gb": _bytes_to_gb(vm.available),
            "percent": round(float(vm.percent), 1),
        }
        swap_info = {
            "total_gb": _bytes_to_gb(swap.total),
            "used_gb": _bytes_to_gb(swap.used),
            "percent": round(float(swap.percent), 1),
        }

        alerts: list[str] = []
        if memory_info["percent"] >= RAM_WARN_PCT:
            alerts.append(f"記憶體使用率偏高（{memory_info['percent']}%）")

        disks_info: list[dict[str, Any]] = []
        if include_disks:
            for label, mount_path in self._disk_mounts:
                if not Path(mount_path).exists():
                    disks_info.append({"label": label, "path": mount_path, "available": False})
                    continue
                try:
                    usage = psutil.disk_usage(mount_path)
                except OSError as exc:
                    disks_info.append(
                        {"label": label, "path": mount_path, "error": str(exc)}
                    )
                    continue
                pct = round(float(usage.percent), 1)
                disks_info.append(
                    {
                        "label": label,
                        "path": mount_path,
                        "total_gb": _bytes_to_gb(usage.total),
                        "used_gb": _bytes_to_gb(usage.used),
                        "free_gb": _bytes_to_gb(usage.free),
                        "percent": pct,
                    }
                )
                if pct >= DISK_WARN_PCT:
                    alerts.append(f"磁碟 {label} 使用率偏高（{pct}%）")

        temps_info: list[dict[str, Any]] = []
        if include_temps:
            temps_info = read_linux_temperatures(
                hwmon_dir=self._hwmon_path,
                thermal_dir=self._thermal_path,
            )
            for t in temps_info:
                if float(t["temp_c"]) >= TEMP_WARN_C:
                    alerts.append(
                        f"溫度偏高：{t['device']}({t['label']}) {t['temp_c']}°C"
                    )

        payload: dict[str, Any] = {
            "status": "warning" if alerts else "healthy",
            "alerts": alerts,
            "cpu": {
                "percent": cpu_percent,
                "logical_cores": cpu_count,
                "load_avg_1m_5m_15m": load_avg,
            },
            "uptime_days": uptime_days,
            "memory": memory_info,
            "swap": swap_info,
        }
        if include_disks:
            payload["disks"] = disks_info
        if include_temps:
            payload["temperatures"] = temps_info
        return payload

    async def get_nas_health(
        self,
        *,
        include_disks: bool = True,
        include_temps: bool = True,
    ) -> dict[str, Any]:
        """非同步取得 NAS 硬體與資源健康度（內建 5 秒快取）。"""
        cache_key = (bool(include_disks), bool(include_temps))
        now_mono = time.monotonic()
        cached = self._health_cache.get(cache_key)
        if cached is not None and (now_mono - cached[0]) < self._cache_ttl_seconds:
            return cached[1]

        result = await asyncio.to_thread(
            self._collect_health_sync,
            include_disks=include_disks,
            include_temps=include_temps,
        )
        self._health_cache[cache_key] = (now_mono, result)
        return result

    def _has_ops_bridge(self) -> bool:
        return self._ops_bridge is not None and bool(getattr(self._ops_bridge, "is_configured", False))

    @staticmethod
    def _build_docker_status_response(
        summaries: list[dict[str, Any]],
        *,
        only_unhealthy: bool,
        container_name: str | None,
    ) -> dict[str, Any]:
        running_cnt = sum(1 for c in summaries if c["state"] == "running")
        exited_cnt = sum(1 for c in summaries if c["state"] == "exited")
        unhealthy_cnt = sum(1 for c in summaries if c["health"] == "unhealthy")
        restarting_cnt = sum(1 for c in summaries if c["state"] == "restarting")

        alerts: list[str] = []
        for c in summaries:
            if c["health"] == "unhealthy":
                alerts.append(f"容器 {c['name']} 健康檢查失敗（unhealthy）")
            elif c["state"] == "restarting":
                alerts.append(f"容器 {c['name']} 處於重啟迴圈（restarting）")
            elif c["state"] != "running":
                alerts.append(f"容器 {c['name']} 目前未運行（{c['state']}）")

        target = (container_name or "").strip().lower()
        if target:
            matched = [c for c in summaries if target in str(c.get("name") or "").lower()]
            if not matched:
                return {
                    "available": True,
                    "query": container_name,
                    "matched": [],
                    "message": f"找不到名稱包含 '{container_name}' 的容器",
                }
            return {
                "available": True,
                "query": container_name,
                "matched": matched[:3],
            }

        filtered = (
            [c for c in summaries if c["state"] != "running" or c["health"] == "unhealthy"]
            if only_unhealthy
            else summaries
        )
        return {
            "available": True,
            "status": "warning" if alerts else "healthy",
            "summary": {
                "total": len(summaries),
                "running": running_cnt,
                "exited": exited_cnt,
                "restarting": restarting_cnt,
                "unhealthy": unhealthy_cnt,
            },
            "alerts": alerts,
            "containers": filtered,
        }

    async def get_docker_status(
        self,
        *,
        only_unhealthy: bool = False,
        container_name: str | None = None,
    ) -> dict[str, Any]:
        """優先透過宿主機 Ops Bridge（`GET /v1/docker/containers`）查詢容器狀態（嚴格遮罩環境變數）。"""
        if self._has_ops_bridge():
            try:
                payload = await self._ops_bridge.docker_list_containers()
                raw_containers = payload.get("containers") if isinstance(payload, dict) else None
                if isinstance(raw_containers, list):
                    safe_summaries: list[dict[str, Any]] = []
                    for item in raw_containers:
                        if not isinstance(item, dict):
                            continue
                        name = str(item.get("name") or "").strip().lstrip("/")
                        if not name:
                            continue
                        state = str(item.get("state") or "").strip().lower()
                        safe_summaries.append(
                            {
                                "name": name,
                                "image": str(item.get("image") or ""),
                                "state": state,
                                "status": str(item.get("status") or state),
                                "health": str(item.get("health") or "none").lower(),
                            }
                        )
                    return self._build_docker_status_response(
                        safe_summaries,
                        only_unhealthy=only_unhealthy,
                        container_name=container_name,
                    )
            except Exception as exc:
                if not self._docker_proxy_url:
                    return {
                        "available": False,
                        "error": f"無法透過 Host Ops Bridge 取得容器清單：{exc}",
                    }

        if not self._docker_proxy_url:
            return {
                "available": False,
                "error": "尚未設定 OPS_BRIDGE_URL（亦未設定備用 NAS_DOCKER_PROXY_URL）",
            }

        try:
            raw_list = await self._docker_get_json(f"{self._docker_proxy_url}/containers/json?all=1")
        except Exception as exc:
            return {
                "available": False,
                "error": f"無法連線至唯讀 docker-socket-proxy：{exc}",
            }

        if not isinstance(raw_list, list):
            return {"available": False, "error": "docker-socket-proxy 回傳格式非預期清單"}

        summaries = [
            _extract_safe_container_summary(item)
            for item in raw_list
            if isinstance(item, dict)
        ]

        running_cnt = sum(1 for c in summaries if c["state"] == "running")
        exited_cnt = sum(1 for c in summaries if c["state"] == "exited")
        unhealthy_cnt = sum(1 for c in summaries if c["health"] == "unhealthy")
        restarting_cnt = sum(1 for c in summaries if c["state"] == "restarting")

        alerts: list[str] = []
        for c in summaries:
            if c["health"] == "unhealthy":
                alerts.append(f"容器 {c['name']} 健康檢查失敗（unhealthy）")
            elif c["state"] == "restarting":
                alerts.append(f"容器 {c['name']} 處於重啟迴圈（restarting）")
            elif c["state"] != "running":
                alerts.append(f"容器 {c['name']} 目前未運行（{c['state']}）")

        # 若指定單一容器名稱，補充白名單 inspect 詳細狀態（絕不包含 Config.Env）
        target = (container_name or "").strip().lower()
        if target:
            matched_raw = [
                item
                for item in raw_list
                if isinstance(item, dict)
                and any(target in str(n).lstrip("/").lower() for n in (item.get("Names") or []))
            ]
            if not matched_raw:
                return {
                    "available": True,
                    "query": container_name,
                    "matched": [],
                    "message": f"找不到名稱包含 '{container_name}' 的容器",
                }
            detailed: list[dict[str, Any]] = []
            for item in matched_raw[:3]:
                cid = str(item.get("Id", "") or "")
                if cid:
                    try:
                        insp = await self._docker_get_json(
                            f"{self._docker_proxy_url}/containers/{cid}/json"
                        )
                        if isinstance(insp, dict):
                            detailed.append(_extract_safe_container_inspect(insp))
                            continue
                    except Exception:
                        pass
                detailed.append(_extract_safe_container_summary(item))
            return {
                "available": True,
                "query": container_name,
                "matched": detailed,
            }

        filtered = (
            [c for c in summaries if c["state"] != "running" or c["health"] == "unhealthy"]
            if only_unhealthy
            else summaries
        )
        return {
            "available": True,
            "status": "warning" if alerts else "healthy",
            "summary": {
                "total": len(summaries),
                "running": running_cnt,
                "exited": exited_cnt,
                "restarting": restarting_cnt,
                "unhealthy": unhealthy_cnt,
            },
            "alerts": alerts,
            "containers": filtered,
        }

    async def get_nas_storage_and_jobs(self) -> dict[str, Any]:
        """唯讀取得宿主機健康快照（優先透過 Ops Bridge `GET /v1/host/health`，可回落本地 `host_health.json`）。"""
        data: Any = None
        bridge_error: str | None = None
        if self._has_ops_bridge():
            try:
                data = await self._ops_bridge.host_health()
            except Exception as exc:
                bridge_error = str(exc)
                data = None

        if not isinstance(data, dict):
            if self._host_health_path is not None and self._host_health_path.is_file():
                try:
                    raw_text = await asyncio.to_thread(
                        self._host_health_path.read_text, encoding="utf-8"
                    )
                    data = json.loads(raw_text)
                except Exception as exc:
                    return {"available": False, "error": f"讀取 host_health.json 失敗：{exc}"}
            else:
                if bridge_error:
                    return {
                        "available": False,
                        "error": f"透過 Host Ops Bridge 讀取宿主機健康狀態失敗：{bridge_error}",
                    }
                return {
                    "available": False,
                    "message": (
                        "尚未取得宿主機狀態快照；"
                        "請確認 Debian 宿主機已啟用 nyx-ops-bridge.service（GET /v1/host/health）或提供 host_health.json。"
                    ),
                }

        if not isinstance(data, dict):
            return {"available": False, "error": "宿主機健康快照格式錯誤"}

        now_utc = self._clock()
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=UTC)
        now_utc = now_utc.astimezone(UTC)

        alerts: list[str] = []

        # 1. 檢查快照檔本身的新鮮度（逾 30 分鐘未更新代表宿主機 timer 可能停擺）
        gen_dt = _parse_iso_datetime(str(data.get("generated_at", "") or ""))
        stale_minutes: float | None = None
        if gen_dt is not None:
            stale_minutes = round(max(0.0, (now_utc - gen_dt).total_seconds() / 60.0), 1)
            if stale_minutes > HOST_HEALTH_STALE_MINUTES:
                alerts.append(
                    f"宿主機狀態快照已超過 {int(stale_minutes)} 分鐘未更新（請檢查 nyx-ops-bridge.service）"
                )

        # 2. 檢查 ZFS 陣列健康度與錯誤計數
        zfs = data.get("zfs") if isinstance(data.get("zfs"), dict) else {}
        pool_state = str(zfs.get("state", "UNKNOWN") or "UNKNOWN").upper()
        if pool_state and pool_state != "ONLINE":
            alerts.append(f"ZFS 陣列 {zfs.get('pool', 'tank')} 狀態異常：{pool_state}")
        for vdev in zfs.get("vdevs") or []:
            if not isinstance(vdev, dict):
                continue
            v_state = str(vdev.get("state", "ONLINE") or "ONLINE").upper()
            err_sum = (
                int(vdev.get("read", 0) or 0)
                + int(vdev.get("write", 0) or 0)
                + int(vdev.get("cksum", 0) or 0)
            )
            if v_state != "ONLINE" or err_sum > 0:
                alerts.append(
                    f"ZFS 裝置 {vdev.get('name', '?')} 異常（狀態={v_state}, 錯誤數={err_sum}）"
                )

        # 3. 檢查 Sanoid 快照新鮮度（任一 dataset 超過 2 小時沒新快照即告警）
        sanoid = data.get("sanoid") if isinstance(data.get("sanoid"), dict) else {}
        for ds in sanoid.get("datasets") or []:
            if not isinstance(ds, dict):
                continue
            latest_dt = _parse_iso_datetime(str(ds.get("latest_created_at", "") or ""))
            if latest_dt is None:
                alerts.append(f"Dataset {ds.get('dataset', '?')} 查無快照紀錄")
            else:
                age_hours = (now_utc - latest_dt).total_seconds() / 3600.0
                if age_hours > SNAPSHOT_STALE_HOURS:
                    alerts.append(
                        f"Dataset {ds.get('dataset', '?')} 已 {age_hours:.1f} 小時未產生新快照"
                    )

        # 4. 檢查 smartd 與系統保護排程服務
        services = data.get("services") if isinstance(data.get("services"), dict) else {}
        for unit, state in services.items():
            if str(state).lower() not in ("active", "waiting", "running"):
                alerts.append(f"系統服務／排程 {unit} 目前狀態異常：{state}")

        smartd_warnings = data.get("smartd_warnings") or []
        if isinstance(smartd_warnings, list) and smartd_warnings:
            alerts.append(f"smartd 近 24 小時出現 {len(smartd_warnings)} 筆硬碟警示日誌")

        history_raw = data.get("history")
        history_items = [h for h in history_raw if isinstance(h, dict)] if isinstance(history_raw, list) else []
        history_abnormal_count = sum(
            1
            for h in history_items
            if str(h.get("zfs_state", "ONLINE")).upper() != "ONLINE"
            or int(h.get("smartd_warning_count", 0) or 0) > 0
            or bool(h.get("inactive_units"))
        )
        return {
            "available": True,
            "status": "warning" if alerts else "healthy",
            "generated_at": data.get("generated_at"),
            "snapshot_age_minutes": stale_minutes,
            "history_summary": {
                "recorded_hours": len(history_items),
                "max_entries": int(data.get("max_history_entries", 336) or 336),
                "abnormal_hours": history_abnormal_count,
            },
            "alerts": alerts,
            "zfs": zfs,
            "sanoid": sanoid,
            "services": services,
            "smartd_warnings": smartd_warnings[:5] if isinstance(smartd_warnings, list) else [],
        }


def create_nas_monitoring_tools(monitor: NASMonitorService) -> list[ToolDefinition]:
    """建立 Milestone A2 的 3 支高內聚 NAS 唯讀監控工具。"""

    async def _handle_nas_health(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        include_disks = bool(args.get("include_disks", True))
        include_temps = bool(args.get("include_temps", True))
        return await monitor.get_nas_health(
            include_disks=include_disks,
            include_temps=include_temps,
        )

    async def _handle_docker_status(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        only_unhealthy = bool(args.get("only_unhealthy", False))
        container_name = str(args.get("container_name", "") or "").strip() or None
        return await monitor.get_docker_status(
            only_unhealthy=only_unhealthy,
            container_name=container_name,
        )

    async def _handle_storage_and_jobs(_args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
        return await monitor.get_nas_storage_and_jobs()

    return [
        ToolDefinition(
            name="get_nas_health",
            description="查詢 NAS 宿主機即時硬體與資源狀態（CPU、負載、開機天數、RAM/Swap、各磁碟空間、CPU/NVMe 溫度與異常警示）。",
            parameters={
                "type": "object",
                "properties": {
                    "include_disks": {"type": "boolean", "description": "是否包含磁碟空間（預設 true）"},
                    "include_temps": {"type": "boolean", "description": "是否包含溫度感測器（預設 true）"},
                },
            },
            handler=_handle_nas_health,
            risk_level="read_only",
            ephemeral=True,
            timeout_seconds=5.0,
        ),
        ToolDefinition(
            name="get_docker_status",
            description="查詢 NAS 上運作中的 Docker 容器清單、健康度、異常容器或指定單一容器狀態（唯讀）。",
            parameters={
                "type": "object",
                "properties": {
                    "only_unhealthy": {
                        "type": "boolean",
                        "description": "是否只回傳異常或未運行容器（預設 false）",
                    },
                    "container_name": {
                        "type": "string",
                        "description": "選填：指定單一容器名稱（如 suwayomi、immich_server、jellyfin）查詢詳細狀態",
                    },
                },
            },
            handler=_handle_docker_status,
            risk_level="read_only",
            ephemeral=True,
            timeout_seconds=6.0,
        ),
        ToolDefinition(
            name="get_nas_storage_and_jobs",
            description="查詢 NAS 的 ZFS tank 陣列健康度與 Scrub、Sanoid 每小時快照狀態、smartd 硬碟健康與系統排程狀態（唯讀，不喚醒休眠硬碟）。",
            parameters={"type": "object", "properties": {}},
            handler=_handle_storage_and_jobs,
            risk_level="read_only",
            ephemeral=True,
            timeout_seconds=5.0,
        ),
    ]
