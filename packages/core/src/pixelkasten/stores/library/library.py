"""Shared working-library reader: pair each media file with its record.

Both `enrich` and `export` consume the working library the same way — one
deterministic pass that finds each supported media file's record by its
filename (unlike ingest's scan+link, which partitions a messy source and
fuzzily matches Google sidecars). Each command maps the shared library
entries onto its own state type.
"""

import os

from pixelkasten.handlers import SUPPORTED_EXTENSIONS
from pixelkasten.stores.database import open_database
from pixelkasten.stores.library.types import Library, LibraryEntry
from pixelkasten.stores.record import read_records


def read_library(library: str) -> Library:
    """Walk the library, pairing each supported media file with its record.

    Returns:
      - ``entries``: matched media paths and records
      - ``unmatched_media``: supported media with no record
      - ``unmatched_records``: records with no media at the library root
      - ``unsupported_media``: visible files whose format isn't supported
    """
    # All records up front, so we can flag the ones no media file claims.
    with open_database(library) as db:
        records_remaining = {record.name: record for record in read_records(db)}

    entries: list[LibraryEntry] = []
    unmatched_media: list[str] = []
    unsupported_media: list[str] = []

    # Sort so embeddings.paths.json append order is stable across runs/filesystems.
    for filename in sorted(os.listdir(library)):
        full_path = os.path.join(library, filename)

        # Skip dotfiles: macOS writes AppleDouble `._IMG.heic` resource forks on
        # FAT/SMB/USB — same extension, but a 4 KB metadata blob, not media.
        if not os.path.isfile(full_path) or filename.startswith("."):
            continue

        if os.path.splitext(filename)[1].lower() not in SUPPORTED_EXTENSIONS:
            unsupported_media.append(full_path)
            continue

        record = records_remaining.pop(filename, None)
        if record:
            entries.append(LibraryEntry(full_path, record))
        else:
            unmatched_media.append(full_path)

    return Library(
        entries=entries,
        unmatched_media=unmatched_media,
        unmatched_records=list(records_remaining.values()),
        unsupported_media=unsupported_media,
    )
