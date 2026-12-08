"""Event records. Parsers set free_verified only after a source-specific check."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime


@dataclass
class Event:
    id: str
    title: str
    description: str
    start: datetime
    end: datetime | None
    timezone: str
    venue: str
    address: str
    city: str
    state: str
    postal_code: str
    country: str
    lat: float | None
    lon: float | None
    category: str
    source_id: str
    source_name: str
    source_url: str
    source_dataset: str
    free_basis: str
    updated_at: datetime
    source_updated_at: datetime | None
    online: bool
    free_verified: bool
    sample: bool = False
    metro: str = ""

    def to_json(self) -> dict:
        raw = asdict(self)
        for key in ("start", "end", "updated_at", "source_updated_at"):
            value = raw[key]
            raw[key] = value.isoformat() if isinstance(value, datetime) else None
        return raw

    @classmethod
    def from_json(cls, raw: dict) -> "Event":
        data = dict(raw)
        for key in ("start", "end", "updated_at", "source_updated_at"):
            value = data.get(key)
            data[key] = datetime.fromisoformat(value) if value else None
        return cls(**data)
