"""
Put photos into an album: write ``proposed_album`` to their records.

The agent calls ``propose`` once for each album, with all its photos, so one call is
one album. Every photo gets the same album ID, and ``export`` groups by that ID, because
two albums can share a name. Files under the same ``group_id`` always update together.
"""

import os
import uuid

from pixelkasten.utils.album import check_album_name
from pixelkasten.stores.record import Album, Record, read_record, write_record
from pixelkasten.stores.record import record_path, records_dir
from pixelkasten.configuration import RECORD_SUFFIX, ProposeOptions


def propose(paths: list[str], library: str, options: ProposeOptions) -> Album | None:
    """Put the files and their group siblings into one album; return that album."""
    own_record_paths = [record_path(library, os.path.basename(path)) for path in paths]
    own_records = [read_record(path) for path in own_record_paths]
    own_groups = {r.require_group_id() for r in own_records}

    all_records = _read_records(library)
    album = _choose_album(all_records, options)

    for record in all_records:
        if record.group_id in own_groups:
            record.proposed_album = album
            write_record(record)

    return album


def _read_records(library: str) -> list[Record]:
    rdir = records_dir(library)
    names = [n for n in sorted(os.listdir(rdir)) if n.endswith(RECORD_SUFFIX)]

    return [read_record(os.path.join(rdir, n)) for n in names]


def _choose_album(records: list[Record], options: ProposeOptions) -> Album | None:
    """An existing album for an ID, a new one for a name, or None to clear the proposal."""
    if options.album_id is not None:
        return _find_album(records, options.album_id)
    if options.album is not None:
        return _make_album(records, options.album, options.new)

    return None


def _find_album(records: list[Record], album_id: str) -> Album:
    """Find an existing album. An unknown ID raises, so that a typo never makes a new album."""
    albums = (r.target_album() for r in records)
    album = next((a for a in albums if a and a.id == album_id), None)

    if album is None:
        raise ValueError(f"No album has the ID {album_id!r}.")

    return album


def _make_album(records: list[Record], name: str, new: bool) -> Album:
    """Make an album with this name.

    A name that an album already has raises unless ``new`` is set, because only the agent
    knows if it means that album or a different one.
    """
    _check_album_name(name)

    albums = {r.target_album() for r in records}
    taken = [a for a in albums if a and a.name == name]

    if taken and not new:
        raise ValueError(_explain_choice(records, name, taken))

    return Album(id=uuid.uuid4().hex, name=name)


def _check_album_name(album: str) -> None:
    if album.lower() == "null":
        raise ValueError("'null' is reserved; use --clear to remove proposed_album.")
    if not check_album_name(album):
        raise ValueError(f"Invalid album name {album!r}: non-empty, no separators/control chars.")


def _explain_choice(records: list[Record], name: str, albums: list[Album]) -> str:
    """List the albums with this name, oldest first, so that the agent can choose."""
    choices = "\n".join(sorted(_describe(records, album) for album in albums))

    return (
        f"The name {name!r} is taken:\n{choices}\n"
        "Use --id to add the files to that album, or --new to make another one with this name."
    )


def _describe(records: list[Record], album: Album) -> str:
    """The album's first and last date, and its ID."""
    dates = [r.first_date() for r in records if r.target_album() == album and r.dates]
    return f"  {min(dates, default='no date')} to {max(dates, default='no date')}, ID {album.id}"
