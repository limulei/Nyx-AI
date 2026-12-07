#!/usr/bin/env python3
"""Debian NAS 宿主機唯讀健康快照收集器（零第三方依賴，供 Nyx 容器安全讀取）。

設計原則：
1. 由宿主機 systemd timer 每 10 分鐘執行一次（耗時 < 0.2 秒），不常駐佔用 RAM。
2. 僅讀取 ZFS `tank` 狀態、Sanoid 快照最新時間、systemd timer/service 狀態與
   `smartd` 近 24 小時 warning 日誌——**絕不呼叫 `smartctl`**，100% 尊重 `-n standby` 不喚醒休眠硬碟。
3. 以暫存檔＋`os.replace()` 原子寫入目標 JSON（預設 `/srv/docker/appdata/nyx/data/host_health.json`），
   避免容器讀取到寫一半的檔案。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_OUTPUT_PATH = Path(
    os.environ.get("NYX_HOST_HEALTH_OUTPUT", "/srv/docker/appdata/nyx/data/host_health.json")
)
ZFS_POOL_NAME = os.environ.get("NYX_ZFS_POOL", "tank")
# 每小時寫入 1 筆，累積滿 14 天（336 筆）自動刪除最舊紀錄（整檔約 45KB，不膨脹）
MAX_HISTORY_ENTRIES = max(1, int(os.environ.get("NYX_HOST_HEALTH_MAX_HISTORY", "336")))
MONITORED_DATASETS: tuple[str, ...] = (
    "tank/data/SMB_public",
    "tank/data/local",
    "tank/photos",
    "tank/media",
    "tank/comics",
)
MONITORED_UNITS: tuple[str, ...] = (
    "smartd.service",
    "sanoid.timer",
    "zfs-scrub-monthly@tank.timer",
    "fstrim.timer",
    "e2scrub_all.timer",
)


def _run_cmd(cmd: list[str], timeout: float = 5.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, (proc.stdout or "").strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def collect_zfs_status(pool: str) -> dict[str, Any]:
    rc, out = _run_cmd(["zpool", "status", pool])
    if rc != 0 or not out:
        return {"pool": pool, "state": "UNAVAILABLE", "vdevs": [], "last_scrub": ""}

    state = "UNKNOWN"
    last_scrub = ""
    errors_line = ""
    vdevs: list[dict[str, Any]] = []
    in_config = False

    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("state:"):
            state = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("scan:"):
            last_scrub = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("errors:"):
            errors_line = stripped.split(":", 1)[1].strip()
            in_config = False
        elif stripped.startswith("NAME") and "CKSUM" in stripped:
            in_config = True
        elif in_config and stripped:
            parts = stripped.split()
            if len(parts) >= 5 and parts[2].isdigit() and parts[3].isdigit() and parts[4].isdigit():
                vdevs.append(
                    {
                        "name": parts[0],
                        "state": parts[1],
                        "read": int(parts[2]),
                        "write": int(parts[3]),
                        "cksum": int(parts[4]),
                    }
                )

    return {
        "pool": pool,
        "state": state,
        "last_scrub": last_scrub,
        "errors": errors_line,
        "vdevs": vdevs,
    }


def collect_sanoid_snapshots() -> dict[str, Any]:
    rc, out = _run_cmd(
        ["zfs", "list", "-H", "-p", "-t", "snapshot", "-o", "name,creation", "-s", "creation"],
        timeout=8.0,
    )
    if rc != 0:
        return {"total_snapshots": 0, "datasets": []}

    total = 0
    latest_by_ds: dict[str, tuple[str, int]] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or "@" not in parts[0]:
            continue
        total += 1
        ds_name, snap_name = parts[0].split("@", 1)
        try:
            ts_epoch = int(parts[1])
        except ValueError:
            continue
        prev = latest_by_ds.get(ds_name)
        if prev is None or ts_epoch >= prev[1]:
            latest_by_ds[ds_name] = (snap_name, ts_epoch)

    datasets_report: list[dict[str, Any]] = []
    for ds in MONITORED_DATASETS:
        entry = latest_by_ds.get(ds)
        if entry is None:
            datasets_report.append({"dataset": ds, "latest_snapshot": None, "latest_created_at": None})
        else:
            snap_name, ts_epoch = entry
            iso_ts = datetime.fromtimestamp(ts_epoch, tz=UTC).isoformat()
            datasets_report.append(
                {
                    "dataset": ds,
                    "latest_snapshot": snap_name,
                    "latest_created_at": iso_ts,
                }
            )
    return {"total_snapshots": total, "datasets": datasets_report}


def collect_services_and_smartd() -> tuple[dict[str, str], list[str]]:
    services: dict[str, str] = {}
    for unit in MONITORED_UNITS:
        _, out = _run_cmd(["systemctl", "is-active", unit])
        services[unit] = out or "unknown"

    rc, journal = _run_cmd(
        [
            "journalctl",
            "-u",
            "smartd",
            "--since",
            "24 hours ago",
            "-p",
            "warning",
            "--no-pager",
            "-n",
            "10",
            "-o",
            "short-iso",
        ]
    )
    warnings: list[str] = []
    if rc == 0 and journal:
        for line in journal.splitlines():
            clean = line.strip()
            if clean and not clean.startswith("-- No entries --"):
                # 遮罩可能出現的 email 位址，避免敏感聯絡資訊進日誌
                clean = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "<redacted-email>", clean)
                warnings.append(clean[:200])
    return services, warnings


def append_bounded_history(
    existing_history: Any,
    entry: dict[str, Any],
    *,
    max_entries: int = MAX_HISTORY_ENTRIES,
) -> list[dict[str, Any]]:
    """將本次精簡摘要加入歷史清單，累積超過 `max_entries`（預設 14 天／336 筆）即自動刪除最舊紀錄。"""
    items = [h for h in existing_history if isinstance(h, dict)] if isinstance(existing_history, list) else []
    items.append(entry)
    if len(items) > max_entries:
        items = items[-max_entries:]
    return items


def main() -> int:
    output_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT_PATH
    output_path.parent.mkdir(parents=True, exist_ok=True)

    prev_history: list[Any] = []
    if output_path.is_file():
        try:
            prev_data = json.loads(output_path.read_text(encoding="utf-8"))
            if isinstance(prev_data, dict) and isinstance(prev_data.get("history"), list):
                prev_history = prev_data["history"]
        except (OSError, json.JSONDecodeError):
            prev_history = []

    now_iso = datetime.now(UTC).isoformat()
    zfs = collect_zfs_status(ZFS_POOL_NAME)
    sanoid = collect_sanoid_snapshots()
    services, smartd_warnings = collect_services_and_smartd()

    inactive_units = [
        unit for unit, st in services.items() if str(st).lower() not in ("active", "waiting", "running")
    ]
    history_entry = {
        "generated_at": now_iso,
        "zfs_state": zfs.get("state", "UNKNOWN"),
        "total_snapshots": sanoid.get("total_snapshots", 0),
        "smartd_warning_count": len(smartd_warnings),
        "inactive_units": inactive_units,
    }
    history = append_bounded_history(prev_history, history_entry, max_entries=MAX_HISTORY_ENTRIES)

    payload = {
        "generated_at": now_iso,
        "max_history_entries": MAX_HISTORY_ENTRIES,
        "zfs": zfs,
        "sanoid": sanoid,
        "services": services,
        "smartd_warnings": smartd_warnings,
        "history": history,
    }

    tmp_path = output_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp_path, 0o644)
    os.replace(tmp_path, output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
