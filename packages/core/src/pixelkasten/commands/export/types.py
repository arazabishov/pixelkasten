"""State types for the export command."""

from dataclasses import dataclass, field

from pixelkasten.stores.record.types import Record


@dataclass
class ExportEntry:
    """One working-library media file paired with its record.

    `plan` reads typed fields from `record` and sets `target` (the relative
    destination path); `emit` copies `media` to `target`.
    """

    # top-level media file in the working library
    media: str

    # record of the media file
    record: Record

    # relative destination path, set by `plan` (None until planned)
    target: str | None = None


@dataclass
class Export:
    """Pipeline state for the `export` command: the paired entries plus the run
    output. `read` fills `entries`; `plan` sets each entry's `target`; `emit`
    records the `(src, dst)` operations it copied. The orchestrator returns this
    state directly — there is no separate result type (mirroring ingest's
    `Ingest` and enrich's `Enrich`). Counts shown to the user are derived from
    `operations` at render time; the state stores no counters.
    """

    # absolute destination root the export was written to
    destination: str

    # media paired with a record — the entries `plan` and `emit` act on
    entries: list[ExportEntry] = field(default_factory=list)

    # (src, dst) copies `emit` planned or executed — the source of truth for counts
    operations: list[tuple[str, str]] = field(default_factory=list)
