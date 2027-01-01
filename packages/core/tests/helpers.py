"""Shared test utilities.

Tests build and read a library with ``make_library`` and ``read_record``, so that they do
not have to know how it is stored.
"""

import sqlite3
from pathlib import Path

from pixelkasten.configuration import IngestOptions
from pixelkasten.stores.database import create_database, open_database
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
    library = str(tmp_path / "lib")
    create_database(library)

    with open_database(library) as db:
        for name, record in records.items():
            (tmp_path / "lib" / name).write_bytes(b"\xff")

            album_id = _insert_album(db, record, "album")
            proposed_album_id = _insert_album(db, record, "proposed_album")

            photo_id = record.get("photo_id", name)
            photo = (photo_id, album_id, proposed_album_id)
            db.execute("INSERT OR IGNORE INTO photos VALUES (?, ?, ?)", photo)

            fields = "date latitude longitude altitude city region country caption".split()
            file = (name, photo_id, *(record.get(field) for field in fields))
            db.execute("INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", file)

    return library


def read_record(library: str, name: str) -> dict:
    """Return everything that the library knows about one media file."""
    query = """
        SELECT
          files.*,
          imported.id AS album_id,
          imported.name AS album,
          proposed.id AS proposed_album_id,
          proposed.name AS proposed_album
        FROM files
        JOIN photos ON photos.id = files.photo_id
        LEFT JOIN albums AS imported ON imported.id = photos.import_album_id
        LEFT JOIN albums AS proposed ON proposed.id = photos.proposed_album_id
        WHERE files.name = ?
    """
    with open_database(library) as db:
        return dict(db.execute(query, (name,)).fetchone())


def _insert_album(db: sqlite3.Connection, record: dict, field: str) -> str | None:
    """Add the album of this field and return its ID. Without an ID, the name is the ID."""
    album_id = record.get(f"{field}_id", record.get(field))
    if album_id:
        db.execute("INSERT OR IGNORE INTO albums VALUES (?, ?)", (album_id, record[field]))

    return album_id
