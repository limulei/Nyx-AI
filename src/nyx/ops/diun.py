"""crazymax/diun Webhook 更新偵測接收器與待核准佇列（支援輕量原子 JSON 持久化，零角色記憶污染）。"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclasses.dataclass
class DiunUpdateNotice:
    """單筆 DIUN 映像更新通知。"""

    notice_id: str
    image: str
    digest: str
    status: str
    hostname: str
    provider: str
    hub_link: str
    container_name: str
    protected: bool
    received_at: str
    state: str = "pending_approval"  # pending_approval | applied | dismissed

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


class DiunUpdateStore:
    """集中管理 DIUN Webhook 推送之映像更新通知（支援選填 JSON 檔持久化，上限 100 筆）。"""

    def __init__(
        self,
        *,
        protected_containers: tuple[str, ...] = (),
        max_items: int = 100,
        persist_path: Path | None = None,
    ) -> None:
        self._protected = set(protected_containers)
        self._max_items = max(10, int(max_items))
        self._persist_path = persist_path
        self._notices: list[DiunUpdateNotice] = []
        self._seq = 0
        self._load()

    def _load(self) -> None:
        if self._persist_path is None or not self._persist_path.is_file():
            return
        try:
            raw = json.loads(self._persist_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        self._seq = int(raw.get("seq") or 0)
        items = raw.get("notices")
        if isinstance(items, list):
            for entry in items[: self._max_items]:
                if not isinstance(entry, dict) or not entry.get("notice_id"):
                    continue
                cname = str(entry.get("container_name") or "").strip().lstrip("/")
                self._notices.append(
                    DiunUpdateNotice(
                        notice_id=str(entry["notice_id"]),
                        image=str(entry.get("image") or ""),
                        digest=str(entry.get("digest") or ""),
                        status=str(entry.get("status") or "update"),
                        hostname=str(entry.get("hostname") or ""),
                        provider=str(entry.get("provider") or "docker"),
                        hub_link=str(entry.get("hub_link") or ""),
                        container_name=cname,
                        protected=bool(entry.get("protected", False) or (cname and cname in self._protected)),
                        received_at=str(entry.get("received_at") or _utc_now_iso()),
                        state=str(entry.get("state") or "pending_approval"),
                    )
                )

    def _save(self) -> None:
        if self._persist_path is None:
            return
        payload = {
            "seq": self._seq,
            "notices": [n.to_dict() for n in self._notices],
        }
        try:
            self._persist_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".diun_updates_",
                suffix=".tmp",
                dir=str(self._persist_path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fp:
                    json.dump(payload, fp, ensure_ascii=False, indent=2)
                os.replace(tmp_name, self._persist_path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError:
            pass

    def ingest_webhook(self, payload: dict[str, Any]) -> DiunUpdateNotice:
        """解析 crazymax/diun 標準 Webhook JSON 並加入待人工核准清單。"""
        image = str(payload.get("image") or "").strip()
        if not image:
            raise ValueError("DIUN payload 缺少 image 欄位")
        digest = str(payload.get("digest") or "").strip()
        status = str(payload.get("status") or "update").strip().lower()
        hostname = str(payload.get("hostname") or "").strip()
        provider = str(payload.get("provider") or "docker").strip()
        hub_link = str(payload.get("hub_link") or "").strip()
        metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
        container_name = str(
            metadata.get("ctn_names")
            or metadata.get("container_name")
            or payload.get("container_name")
            or ""
        ).strip().lstrip("/")

        self._seq += 1
        notice = DiunUpdateNotice(
            notice_id=f"diun_{self._seq}",
            image=image,
            digest=digest,
            status=status,
            hostname=hostname,
            provider=provider,
            hub_link=hub_link,
            container_name=container_name,
            protected=bool(container_name and container_name in self._protected),
            received_at=_utc_now_iso(),
        )
        self._notices.insert(0, notice)
        if len(self._notices) > self._max_items:
            del self._notices[self._max_items :]
        self._save()
        return notice

    def list_notices(self, *, only_pending: bool = False) -> list[dict[str, Any]]:
        items = self._notices
        if only_pending:
            items = [n for n in items if n.state == "pending_approval"]
        return [n.to_dict() for n in items]

    def mark_state(self, notice_id: str, state: str) -> DiunUpdateNotice | None:
        for n in self._notices:
            if n.notice_id == notice_id:
                n.state = state
                self._save()
                return n
        return None
