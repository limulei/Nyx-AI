"""Live2D 角色模型與動作綁定持久化存取層（存於 `data/llm_ops.db` 的 `live2d_bindings` 表）。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from nyx.live2d.inspector import normalize_framing, validate_model_id
from nyx.llm.ops_db import LLMOpsDatabase


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_load_str_dict(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {
                str(k).strip().lower(): str(v).strip()
                for k, v in parsed.items()
                if str(k).strip()
            }
    except json.JSONDecodeError:
        pass
    return {}


def _safe_load_framing(raw: str | None) -> dict[str, float]:
    if not raw:
        return normalize_framing(None)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return normalize_framing(parsed)
    except json.JSONDecodeError:
        pass
    return normalize_framing(None)


@dataclass(frozen=True, slots=True)
class Live2DBinding:
    """單一角色的 Live2D 模型、表情／動作映射與構圖微調綁定紀錄。"""

    character_id: str
    model_id: str
    expression_map: dict[str, str] = field(default_factory=dict)
    motion_map: dict[str, str] = field(default_factory=dict)
    framing: dict[str, float] = field(default_factory=lambda: normalize_framing(None))
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "character_id": self.character_id,
            "model_id": self.model_id,
            "expression_map": dict(self.expression_map),
            "motion_map": dict(self.motion_map),
            "framing": dict(self.framing),
            "updated_at": self.updated_at,
        }


class Live2DBindingStore:
    """讀寫 `data/llm_ops.db` 中 `live2d_bindings` 表的非同步存取層。"""

    def __init__(self, db: LLMOpsDatabase) -> None:
        self._db = db

    @staticmethod
    def _row_to_binding(row: Any) -> Live2DBinding:
        return Live2DBinding(
            character_id=str(row["character_id"]),
            model_id=str(row["model_id"]),
            expression_map=_safe_load_str_dict(row["expression_map_json"]),
            motion_map=_safe_load_str_dict(row["motion_map_json"]),
            framing=_safe_load_framing(row["framing_json"]),
            updated_at=str(row["updated_at"]),
        )

    async def get(self, character_id: str) -> Live2DBinding | None:
        cid = character_id.strip().lower()
        cursor = await self._db.connection.execute(
            """
            SELECT character_id, model_id, expression_map_json, motion_map_json, framing_json, updated_at
            FROM live2d_bindings
            WHERE character_id = ?
            """,
            (cid,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return self._row_to_binding(row)

    async def list_all(self) -> list[Live2DBinding]:
        cursor = await self._db.connection.execute(
            """
            SELECT character_id, model_id, expression_map_json, motion_map_json, framing_json, updated_at
            FROM live2d_bindings
            ORDER BY character_id ASC
            """
        )
        rows = await cursor.fetchall()
        return [self._row_to_binding(r) for r in rows]

    async def upsert(
        self,
        *,
        character_id: str,
        model_id: str,
        expression_map: dict[str, str] | None = None,
        motion_map: dict[str, str] | None = None,
        framing: dict[str, Any] | None = None,
    ) -> Live2DBinding:
        cid = character_id.strip().lower()
        if not cid:
            raise ValueError("character_id 不可為空白")
        safe_model_id = validate_model_id(model_id)

        cleaned_expr_map = {
            str(k).strip().lower(): str(v).strip()
            for k, v in (expression_map or {}).items()
            if str(k).strip()
        }
        cleaned_motion_map = {
            str(k).strip().lower(): str(v).strip()
            for k, v in (motion_map or {}).items()
            if str(k).strip()
        }
        cleaned_framing = normalize_framing(framing)
        now_iso = _utc_now_iso()

        await self._db.connection.execute(
            """
            INSERT INTO live2d_bindings (
                character_id, model_id, expression_map_json, motion_map_json, framing_json, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(character_id) DO UPDATE SET
                model_id = excluded.model_id,
                expression_map_json = excluded.expression_map_json,
                motion_map_json = excluded.motion_map_json,
                framing_json = excluded.framing_json,
                updated_at = excluded.updated_at
            """,
            (
                cid,
                safe_model_id,
                json.dumps(cleaned_expr_map, ensure_ascii=False),
                json.dumps(cleaned_motion_map, ensure_ascii=False),
                json.dumps(cleaned_framing, ensure_ascii=False),
                now_iso,
            ),
        )
        await self._db.connection.commit()
        return Live2DBinding(
            character_id=cid,
            model_id=safe_model_id,
            expression_map=cleaned_expr_map,
            motion_map=cleaned_motion_map,
            framing=cleaned_framing,
            updated_at=now_iso,
        )

    async def delete(self, character_id: str) -> bool:
        cid = character_id.strip().lower()
        cursor = await self._db.connection.execute(
            "DELETE FROM live2d_bindings WHERE character_id = ?",
            (cid,),
        )
        await self._db.connection.commit()
        return bool(cursor.rowcount and cursor.rowcount > 0)
