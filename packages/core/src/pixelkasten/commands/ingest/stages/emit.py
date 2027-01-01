"""
Emit stage — write the working library.

Per keeper entry:
  1. Compute the target filename: <file_id>.<lowercased_ext>, where
     ``file_id`` is a fresh uuid4 hex per file. Group identity travels in
     the record (``photo_id`` field), not the filename, so filename
     collisions inside a working library are impossible by construction.
  2. Copy the source file to <dst>/<filename>.
  3. If write_tags is non-empty, apply them via exiftool on the copy.
  4. Save the record: the file's date and geo, its photo and its album.

Unsupported formats (reconcile marked them SKIPPED) are not emitted. The
working library only contains files the pipeline can reason about.
"""

import os
import shutil
import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime

from pixelkasten.configuration import IngestOptions
from pixelkasten.commands.ingest.types import Apply, ApplyResult, IngestEntry
from pixelkasten.types import Status
from pixelkasten.tools.exiftool import write_metadata
from pixelkasten.utils.progress import noop_progress
from pixelkasten.stores.database import create_database, open_database


def emit(
    manifest: list[IngestEntry],
    options: IngestOptions,
    progress: Callable = noop_progress,
) -> None:
    """Emit the working library: per-file uuid-named copies + per-asset records."""
    if options.destination is None:
        raise ValueError("destination is required for emit")
    destination = options.destination

    create_database(destination)

    keepers = [e for e in manifest if e.can_keep()]
    if not keepers:
        return

    with progress("Emitting working library", len(keepers)) as tick:
        for i, entry in enumerate(keepers):
            try:
                entry.apply = _emit_entry(entry, destination)
            except Exception as e:
                entry.apply = Apply(status=Status.ERROR, error=str(e))
            tick(i + 1)


def _emit_entry(entry: IngestEntry, destination: str) -> Apply:
    """Copy one entry to the working library and write its record."""
    if entry.metadata and entry.metadata.status == Status.SKIPPED:
        # Unsupported handlers leave the file out of the working library.
        return Apply(status=Status.SKIPPED, error=entry.metadata.error)

    # The destination keeps the *format* extension only: a fresh uuid4 hex +
    # the last ``os.path.splitext`` component, lowercased. Pixel bakes capture-mode
    # tags into the name (``.MP`` Motion Photo, ``.NIGHT`` Night Sight) that look
    # like extensions but aren't — the file is a plain JPEG, so ``.jpg`` is the
    # real extension and the tag is dropped along with the rest of the descriptive
    # name (no bytes lost; the Motion Photo's embedded video stays in the JPEG).
    # Examples:
    #   "IMG_001.HEIC"        -> ".heic"
    #   "IMG_001-edited.jpg"  -> ".jpg"    (suffixes are part of the basename)
    #   "PXL_001.MP.jpg"      -> ".jpg"    (Motion Photo tag dropped)
    #   "PXL_001.NIGHT.jpg"   -> ".jpg"    (Night Sight tag dropped)
    #   "<uuid>-000"          -> ""        (no extension; dest_name has none)
    # Same extraction link's ``_parse_media`` uses for its ``extension`` field,
    # so the two stages agree on what the extension is.
    dest_name = f"{uuid.uuid4().hex}{os.path.splitext(entry.media_path)[1].lower()}"
    dest_path = os.path.join(destination, dest_name)
    shutil.copy2(entry.media_path, dest_path)

    write_tags = entry.metadata.write_tags if entry.metadata else []
    if write_tags:
        write_metadata(dest_path, write_tags)

    _save_record(destination, _build_record(dest_name, entry))

    return Apply(
        status=Status.PROCESSED,
        result=ApplyResult.WRITTEN if write_tags else ApplyResult.COPIED,
        target_path=dest_path,
    )


def _build_record(name: str, entry: IngestEntry) -> dict:
    """Everything that import knows about the file, as columns of the database."""
    record = {
        "name": name,
        "photo_id": entry.group_id,
        "date": None,
        "latitude": None,
        "longitude": None,
        "altitude": None,
        "album_id": None,
        "album": None,
    }

    if entry.metadata and entry.metadata.dates:
        # The format of SQLite's own date functions, so that queries can compare both
        record["date"] = str(datetime.fromisoformat(entry.metadata.dates[0]))

    if entry.metadata and entry.metadata.geo:
        record.update(asdict(entry.metadata.geo))

    if entry.source.folder:
        # Hash the folder, so that all photos of one album get the same ID
        record["album_id"] = uuid.uuid5(uuid.NAMESPACE_URL, entry.source.folder).hex
        record["album"] = os.path.basename(entry.source.folder)

    return record


def _save_record(library: str, record: dict) -> None:
    """Save the file, and also its photo and its album when no other file made them yet."""
    with open_database(library) as db:
        if record["album_id"]:
            db.execute("INSERT OR IGNORE INTO albums (id, name) VALUES (:album_id, :album)", record)

        db.execute(
            "INSERT OR IGNORE INTO photos (id, import_album_id) VALUES (:photo_id, :album_id)",
            record,
        )
        db.execute(
            """
            INSERT INTO files (name, photo_id, date, latitude, longitude, altitude)
            VALUES (:name, :photo_id, :date, :latitude, :longitude, :altitude)
            """,
            record,
        )
