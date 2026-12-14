#!/usr/bin/env bash
# Phase 3 防爆沙盒 ZFS 快照生命週期管理腳本（執行於 Debian NAS 宿主機）
# 用法：
#   ./zfs_snapshot_guard.sh snapshot            # 任務前建立安全快照
#   ./zfs_snapshot_guard.sh rollback <snap>     # 沙盒玩爛時毫秒級還原至指定快照（可用 latest）
#   ./zfs_snapshot_guard.sh list                # 列出沙盒所有快照
#   ./zfs_snapshot_guard.sh prune [keep_count]  # 清理過期快照（預設保留最新 10 份）
set -euo pipefail

DATASET="${SANDBOX_ZFS_DATASET:-tank/nyx-sandbox}"
ACTION="${1:-snapshot}"

case "${ACTION}" in
  snapshot)
    STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
    SNAP="${DATASET}@pre-sandbox-${STAMP}"
    echo "[nyx-sandbox] 建立 ZFS 安全快照：${SNAP}"
    zfs snapshot "${SNAP}"
    ;;
  list)
    zfs list -t snapshot -o name,used,creation -s creation "${DATASET}"
    ;;
  rollback)
    TARGET="${2:-latest}"
    if [ "${TARGET}" = "latest" ]; then
      TARGET="$(zfs list -H -t snapshot -o name -s creation "${DATASET}" | grep "@pre-sandbox-" | tail -n 1 || true)"
    fi
    if [ -z "${TARGET}" ]; then
      echo "[nyx-sandbox] 錯誤：找不到可還原的 pre-sandbox 快照" >&2
      exit 1
    fi
    echo "[nyx-sandbox] 正在還原 ZFS 快照：${TARGET}"
    zfs rollback -r "${TARGET}"
    ;;
  prune)
    KEEP="${2:-10}"
    mapfile -t SNAPS < <(zfs list -H -t snapshot -o name -s creation "${DATASET}" | grep "@pre-sandbox-" || true)
    TOTAL="${#SNAPS[@]}"
    if [ "${TOTAL}" -gt "${KEEP}" ]; then
      REMOVE_COUNT=$((TOTAL - KEEP))
      for ((i=0; i<REMOVE_COUNT; i++)); do
        echo "[nyx-sandbox] 清理舊快照：${SNAPS[$i]}"
        zfs destroy "${SNAPS[$i]}"
      done
    else
      echo "[nyx-sandbox] 目前共 ${TOTAL} 份快照（上限 ${KEEP}），無須清理"
    fi
    ;;
  *)
    echo "用法：$0 {snapshot|list|rollback [snap|latest]|prune [keep_count]}" >&2
    exit 2
    ;;
esac
