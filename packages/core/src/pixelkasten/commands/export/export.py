"""
Export a working library to a user-facing organized photo library.

Pipeline: ``read -> validate -> plan -> emit``. ``read`` pairs each media file
with its record (and reads its fields); ``validate`` hard-stops on unsafe album
names; ``plan`` resolves a date/album destination path per entry via the
fallback chain (proposed album → album from the import → year folder);
``emit`` copies. Planning is pure; ``emit``
is the single disk mutation, so ``--dry-run`` skips the copy. The working
library is read-only here; re-running produces the same export deterministically.
"""

from pixelkasten.commands.export.stages.emit import emit
from pixelkasten.commands.export.stages.plan import plan
from pixelkasten.commands.export.stages.validate import validate
from pixelkasten.commands.export.types import ExportEntry, Export
from pixelkasten.configuration import ExportOptions
from pixelkasten.stores.library import read_library


def export(library: str, destination: str, options: ExportOptions) -> Export:
    """Export ``library`` to ``destination``; return the ``Export`` state.

    Raises:
        FileNotFoundError if ``library`` is not a working library.
        RuntimeError if ``destination`` is non-empty and ``force`` is unset.
        RuntimeError if an album name isn't a safe folder name.
    """

    # Read the working library: pair each supported media file with its record.
    raw_library = read_library(library)

    state = Export(
        destination=destination,
        entries=[
            ExportEntry(media=entry.media, record=entry.record) for entry in raw_library.entries
        ],
    )

    # Hard-stop on unsafe album names before touching disk.
    validate(state)

    # Resolve each entry's date/album destination path.
    plan(state)

    # Copy each entry to its planned target — the single disk mutation.
    emit(state, options)

    return state
