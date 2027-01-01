"""Shared test utilities.

Tests build and read a library with ``make_library`` and ``read_record``, so that they do
not have to know how it is stored.
"""

import json
import os
from pathlib import Path

from pixelkasten.configuration import IngestOptions
from pixelkasten.utils.progress import noop_progress


__all__ = ["make_library", "make_options", "noop_progress", "read_record"]


def make_options(**overrides) -> IngestOptions:
    """Build IngestOptions with test defaults. Override any field via kwargs."""
    defaults = {
        "source": "/src",
        "destination": "/dest",
        "mode": "takeout",
        "dry_run": False,
        "skip_dedupe": False,
        "skip_metadata_write": False,
        "prefer": "album",
        "fuzzy": True,
        "fuzzy_threshold": 40,
    }
    defaults.update(overrides)
    return IngestOptions(**defaults)


def make_library(tmp_path: Path, records: dict[str, dict]) -> str:
    """Make a working library with one media file for each record; return its path.

    A record needs only the fields of ``read_record`` that matter in the test. Files with
    the same ``photo_id`` are one photo, and albums with the same name are one album, unless
    they have different IDs.
    """
    library = tmp_path / "lib"
    (library / ".pixelkasten").mkdir(parents=True)

    for name, record in records.items():
        (library / name).write_bytes(b"\xff")

        raw = {
            "dates": [record["date"]] if "date" in record else [],
            "geo": _pick(record, "latitude", "longitude", "altitude"),
            "album": record.get("album"),
            "album_id": record.get("album_id", record.get("album")),
            "group_id": record.get("photo_id", name),
            "location": _pick(record, "city", "region", "country"),
            "caption": record.get("caption"),
            "proposed_album": record.get("proposed_album"),
            "proposed_album_id": record.get("proposed_album_id", record.get("proposed_album")),
        }
        (library / ".pixelkasten" / f"{name}.pk.json").write_text(json.dumps(raw))

    return str(library)


def read_record(library: str, name: str) -> dict:
    """Return everything that the library knows about one media file."""
    with open(os.path.join(library, ".pixelkasten", f"{name}.pk.json")) as f:
        raw = json.load(f)

    geo = raw["geo"] or {}
    location = raw.get("location") or {}

    return {
        "date": next(iter(raw["dates"]), None),
        "latitude": geo.get("latitude"),
        "longitude": geo.get("longitude"),
        "altitude": geo.get("altitude"),
        "city": location.get("city"),
        "region": location.get("region"),
        "country": location.get("country"),
        "caption": raw.get("caption"),
        "photo_id": raw["group_id"],
        "album": raw["album"],
        "album_id": raw["album_id"],
        "proposed_album": raw.get("proposed_album"),
        "proposed_album_id": raw.get("proposed_album_id"),
    }


def _pick(record: dict, *fields: str) -> dict | None:
    """Return these fields as their own object, or None when the record has none of them."""
    picked = {field: record.get(field) for field in fields}
    return picked if any(value is not None for value in picked.values()) else None
