"""
Reading records, and library detection.

A *record* is what the library knows about one media file: a row of the
``records`` view in the library's database. (Distinct from a Google Takeout
*sidecar* — see ``stores/sidecar.py`` for those.) A working library is
identified by the presence of a records directory; that's how
``records_dir_home`` walks up from any path to find its enclosing library.

The ``Record`` model itself lives in ``types.py``.
"""

import os
import sqlite3
from datetime import datetime

from pixelkasten.configuration import RECORDS_DIR
from pixelkasten.stores.record.types import Album, Record


def records_dir_home(asset_path: str) -> str:
    """Return the directory that hosts the records directory for ``asset_path``.

    Walks up from ``asset_path`` until a directory containing
    ``RECORDS_DIR`` is found and returns that directory — i.e. the
    working library root.

    Raises ``RuntimeError`` if no working library is found.
    """
    current = os.path.abspath(asset_path)
    if os.path.isfile(current):
        current = os.path.dirname(current)
    while True:
        if os.path.isdir(os.path.join(current, RECORDS_DIR)):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            raise RuntimeError(f"No {RECORDS_DIR}/ found at or above {os.path.abspath(asset_path)}")
        current = parent


def read_records(db: sqlite3.Connection) -> list[Record]:
    """Read all records, sorted by filename."""
    return [_to_record(row) for row in db.execute("SELECT * FROM records ORDER BY name")]


def read_record(db: sqlite3.Connection, name: str) -> Record:
    """Read the record of one media file. Raises if missing — keepers always have one."""
    row = db.execute("SELECT * FROM records WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise RuntimeError(f"No record of {name}; was this asset emitted by import?")

    return _to_record(row)


def _to_record(row: sqlite3.Row) -> Record:
    date = datetime.fromisoformat(row["date"]) if row["date"] else None
    album = Album(id=row["album_id"], name=row["album"]) if row["album_id"] else None

    return Record(
        name=row["name"],
        photo_id=row["photo_id"],
        date=date,
        latitude=row["latitude"],
        longitude=row["longitude"],
        caption=row["caption"],
        album=album,
        proposed_album=album if row["proposed_album_id"] else None,
    )
