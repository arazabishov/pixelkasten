"""Tests for stores/database.py — making and opening the library's database."""

import os
import sqlite3

import pytest

from helpers import make_library
from pixelkasten.stores.database import create_database, open_database


def _album_names(library: str) -> list[str]:
    with open_database(library) as db:
        return [row["name"] for row in db.execute("SELECT name FROM albums")]


def test_error_in_the_middle_saves_nothing(tmp_path):
    library = str(tmp_path)
    create_database(library)

    with pytest.raises(RuntimeError, match="stopped"):
        with open_database(library) as db:
            db.execute("INSERT INTO albums VALUES ('a', 'Italy')")
            raise RuntimeError("stopped")

    # The change from before the error is gone too
    assert _album_names(library) == []


def test_existing_library_keeps_its_content(tmp_path):
    library = str(tmp_path)
    create_database(library)
    with open_database(library) as db:
        db.execute("INSERT INTO albums VALUES ('a', 'Italy')")

    # A second import into the same library does this
    create_database(library)

    # The album is still there
    assert _album_names(library) == ["Italy"]


def test_records_show_each_file_with_its_album_for_the_export(tmp_path):
    library = make_library(
        tmp_path,
        {
            "imported.jpg": {"album": "Italy"},
            "loose.jpg": {},
            "proposed.jpg": {"album": "Italy", "proposed_album": "Rome"},
        },
    )

    query = "SELECT name, album, proposed_album_id IS NOT NULL FROM records ORDER BY name"
    with open_database(library) as db:
        records = [tuple(row) for row in db.execute(query)]

    # The proposed album wins, and a file without an album is there too
    assert records == [
        ("imported.jpg", "Italy", False),
        ("loose.jpg", None, False),
        ("proposed.jpg", "Rome", True),
    ]


def test_album_of_a_photo_cannot_be_deleted(tmp_path):
    library = str(tmp_path)
    create_database(library)
    with open_database(library) as db:
        db.execute("INSERT INTO albums VALUES ('a', 'Italy')")
        db.execute("INSERT INTO photos VALUES ('p', 'a', NULL)")

    # A photo never points to an album that does not exist
    with pytest.raises(sqlite3.IntegrityError):
        with open_database(library) as db:
            db.execute("DELETE FROM albums")


def test_missing_database_is_an_error(tmp_path):
    (tmp_path / ".pixelkasten").mkdir()

    with pytest.raises(FileNotFoundError, match="records not found"):
        with open_database(str(tmp_path)):
            pass

    # The attempt does not leave an empty database behind
    assert os.listdir(tmp_path / ".pixelkasten") == []
