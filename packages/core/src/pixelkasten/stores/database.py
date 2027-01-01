"""
The library's database — one SQLite file with the albums, the photos and their files.

Read from the ``records`` view: it has one row for each file, with the album that the
file goes to in the export. The tables are only for writing.
"""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager

from pixelkasten.configuration import DATABASE, RECORDS_DIR

_SCHEMA = """
-- Two albums can share a name
CREATE TABLE IF NOT EXISTS albums (
  id    TEXT NOT NULL PRIMARY KEY,
  name  TEXT NOT NULL
);

-- One photo can have several files, such as the image and the video of a Live Photo
CREATE TABLE IF NOT EXISTS photos (
  id                 TEXT NOT NULL PRIMARY KEY,
  import_album_id    TEXT REFERENCES albums (id),
  proposed_album_id  TEXT REFERENCES albums (id)
);

CREATE TABLE IF NOT EXISTS files (
  name       TEXT NOT NULL PRIMARY KEY,
  photo_id   TEXT NOT NULL REFERENCES photos (id),
  date       TEXT,
  latitude   REAL,
  longitude  REAL,
  altitude   REAL,
  city       TEXT,
  region     TEXT,
  country    TEXT,
  caption    TEXT
);

-- Agents compare the dates of many files, which takes up to a minute without the index
CREATE INDEX IF NOT EXISTS files_date ON files (date);

-- A proposed album wins over the album from the import
CREATE VIEW IF NOT EXISTS records AS
SELECT files.*, albums.id AS album_id, albums.name AS album, photos.proposed_album_id
FROM files
JOIN photos ON photos.id = files.photo_id
LEFT JOIN albums ON albums.id = coalesce(photos.proposed_album_id, photos.import_album_id);
"""


def create_database(library: str) -> None:
    """Make the database of a new library. A library that has one keeps it."""
    os.makedirs(os.path.join(library, RECORDS_DIR), exist_ok=True)

    with closing(sqlite3.connect(_database_path(library))) as db:
        db.executescript(_SCHEMA)


@contextmanager
def open_database(library: str) -> Iterator[sqlite3.Connection]:
    """Open the library's database. All changes are saved at the end, or none after an error."""
    path = _database_path(library)

    # sqlite3 would make an empty database
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Working library records not found: {path}")

    # Wait up to a minute when another command uses the database.
    # closing() closes the connection, and db itself saves or drops the changes.
    with closing(sqlite3.connect(path, timeout=60)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def _database_path(library: str) -> str:
    return os.path.join(library, RECORDS_DIR, DATABASE)
