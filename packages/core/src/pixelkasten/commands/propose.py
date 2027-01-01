"""
Put photos into an album.

The agent calls ``propose`` once for each album, with all its photos, so one call is
one album. Every photo gets the same album ID, and ``export`` groups by that ID, because
two albums can share a name. The album belongs to the photo, so all its files, such as
the image and the video of a Live Photo, move together.
"""

import os
import sqlite3
import uuid

from pixelkasten.utils.album import check_album_name
from pixelkasten.stores.database import open_database
from pixelkasten.stores.record import Album, read_record
from pixelkasten.configuration import ProposeOptions


def propose(paths: list[str], library: str, options: ProposeOptions) -> Album | None:
    """Put the photos of these files into one album; return that album."""
    with open_database(library) as db:
        # Lock the database now, so that no other command takes the name before the save
        db.execute("BEGIN IMMEDIATE")

        photo_ids = {read_record(db, os.path.basename(path)).photo_id for path in paths}
        album = _choose_album(db, options)

        album_id = album.id if album else None
        rows = [(album_id, photo_id) for photo_id in photo_ids]
        db.executemany("UPDATE photos SET proposed_album_id = ? WHERE id = ?", rows)

    return album


def _choose_album(db: sqlite3.Connection, options: ProposeOptions) -> Album | None:
    """An existing album for an ID, a new one for a name, or None to clear the proposal."""
    if options.album_id is not None:
        return _find_album(db, options.album_id)
    if options.album is not None:
        return _make_album(db, options.album, options.new)

    return None


def _find_album(db: sqlite3.Connection, album_id: str) -> Album:
    """Find an existing album. An unknown ID raises, so that a typo never makes a new album."""
    row = db.execute("SELECT album FROM records WHERE album_id = ?", (album_id,)).fetchone()
    if row is None:
        raise ValueError(f"No album has the ID {album_id!r}.")

    return Album(id=album_id, name=row["album"])


def _make_album(db: sqlite3.Connection, name: str, new: bool) -> Album:
    """Make an album with this name.

    A name that an album already has raises unless ``new`` is set, because only the agent
    knows if it means that album or a different one.
    """
    _check_album_name(name)

    if not new:
        _check_name_is_free(db, name)

    album = Album(id=uuid.uuid4().hex, name=name)
    db.execute("INSERT INTO albums (id, name) VALUES (?, ?)", (album.id, album.name))

    return album


def _check_album_name(album: str) -> None:
    if album.lower() == "null":
        raise ValueError("'null' is reserved; use --clear to remove the proposed album.")
    if not check_album_name(album):
        raise ValueError(f"Invalid album name {album!r}: non-empty, no separators/control chars.")


def _check_name_is_free(db: sqlite3.Connection, name: str) -> None:
    """Raise when an album has this name, and list these albums, so that the agent can choose."""
    query = """
        SELECT
          album_id,
          coalesce(min(date), 'no date') AS first,
          coalesce(max(date), 'no date') AS last
        FROM records
        WHERE album = ?
        GROUP BY album_id
        ORDER BY first, last
    """
    taken = db.execute(query, (name,)).fetchall()
    if not taken:
        return

    choices = "\n".join(f"  {a['first']} to {a['last']}, ID {a['album_id']}" for a in taken)
    raise ValueError(
        f"The name {name!r} is taken:\n{choices}\n"
        "Use --id to add the files to that album, or --new to make another one with this name."
    )
