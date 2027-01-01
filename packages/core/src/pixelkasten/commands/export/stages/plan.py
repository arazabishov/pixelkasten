"""Plan each entry's relative destination ``target`` from its loaded record data."""

import os
from datetime import datetime
from itertools import count

from pixelkasten.commands.export.types import Export, ExportEntry
from pixelkasten.stores.record.types import Album


def plan(state: Export) -> None:
    """Set each entry's relative ``target`` from its record. Assumes ``validate`` passed.

    Two layouts: ``<YYYY>/<YYYYMMDD>-<album>/<name>`` for albumed entries and
    ``<YYYY>/<name>`` for dated loose files, where ``<name>`` is
    ``<YYYYMMDD-HHMMSS>.<ext>``. Planning requires a date in every paired
    record and has no undated fallback. Import may find no date, which
    ``require_date`` rejects.
    """
    album_min_dates = _compute_album_min_dates(state.entries)
    used_paths: set[str] = set()

    # Keep the files of a photo together, so that the image and the video of a Live Photo
    # get the same collision suffix (-1, -2).
    for entry in sorted(state.entries, key=lambda e: e.record.photo_id):
        album = entry.record.album

        extension = os.path.splitext(entry.media)[1]
        own_date = entry.record.require_date()
        name = f"{own_date.strftime('%Y%m%d-%H%M%S')}{extension}"

        if album:
            # Folder uses the album-wide earliest date so all its photos collapse
            # into one folder; the filename uses the file's own date.
            folder_date = album_min_dates[album]
            folder = f"{folder_date.year}/{folder_date.strftime('%Y%m%d')}-{album.name}"

            target = os.path.join(folder, name)
        else:
            target = os.path.join(str(own_date.year), name)

        entry.target = _disambiguate(target, used_paths)
        used_paths.add(entry.target)


def _compute_album_min_dates(entries: list[ExportEntry]) -> dict[Album, datetime]:
    """For each album, the earliest date across all its files.

    Precomputed before any path is assigned because the folder date spans files:
    all files of one album collapse into a single folder named by that earliest date.
    """
    out: dict[Album, datetime] = {}
    for entry in entries:
        album = entry.record.album
        if album:
            date = entry.record.require_date()
            out[album] = min(date, out.get(album, date))
    return out


def _disambiguate(rel_path: str, used: set[str]) -> str:
    """Append -1, -2, ... before extension when ``rel_path`` is already taken."""
    if rel_path not in used:
        return rel_path
    root, ext = os.path.splitext(rel_path)
    candidates = (f"{root}-{n}{ext}" for n in count(1))
    return next(c for c in candidates if c not in used)
