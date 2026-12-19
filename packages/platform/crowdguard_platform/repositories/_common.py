"""Small serialization helpers shared by repository implementations."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping


def timestamp(value: datetime | str | None = None) -> str:
    if value is None:
        value = datetime.now(timezone.utc)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        parsed = value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def value(raw: Any) -> Any:
    return raw.value if isinstance(raw, Enum) else raw


def json_dump(data: Mapping[str, Any] | list[Any] | None) -> str | None:
    if data is None:
        return None
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=_json_default)


def json_load(data: str | None) -> Any:
    return json.loads(data) if data is not None else None


def ensure_owner(connection, owner_id: str, *, now: str | None = None) -> None:
    if not owner_id or not owner_id.strip():
        raise ValueError("owner_id must be a non-empty string")
    connection.execute(
        "INSERT OR IGNORE INTO owners(owner_id, created_at) VALUES (?, ?)",
        (owner_id, now or timestamp()),
    )


def row_dict(row) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _json_default(item: Any) -> Any:
    if isinstance(item, Enum):
        return item.value
    if isinstance(item, datetime):
        return timestamp(item)
    if hasattr(item, "model_dump"):
        return item.model_dump(mode="json")
    raise TypeError(f"cannot encode {type(item).__name__} as JSON")
