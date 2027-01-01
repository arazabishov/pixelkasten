"""
Ingest pipeline state — the in-memory manifest and its entry types.

Each stage enriches an ``IngestEntry`` in place; downstream stages consume
what upstream stages wrote. The pipeline carries all work as a list of these
entries (the "manifest"). Types are grouped by pipeline stage:

  scan → link → dedupe → reconcile → group → emit
"""

from dataclasses import dataclass, field
from enum import Enum

from pixelkasten.stores.record.types import Album
from pixelkasten.types import Status


class DedupeResult(Enum):
    # Omit from working-library output; the source file is never deleted.
    DELETE = "delete"
    KEEP = "keep"


class ApplyResult(Enum):
    WRITTEN = "written"
    COPIED = "copied"


@dataclass
class Source:
    # "album" or "loose" — from Takeout albums or archive folder structure
    type: str

    # Takeout album or immediate archive parent folder; None for loose files
    album: Album | None = None


@dataclass
class SidecarMatch:
    # path to the matched Google Takeout .json sidecar file
    path: str

    # 3=exact, 2=name-only, 1=fuzzy — shown in CSV report
    confidence: int


@dataclass
class Geo:
    # signed decimal degrees
    latitude: float

    # signed decimal degrees
    longitude: float

    # meters above sea level, can be negative
    altitude: float | None = None


@dataclass
class Dedupe:
    # tracks progress through hash → resolve phases
    status: Status

    # whether to keep or omit this copy from output — drives can_keep()
    result: DedupeResult | None = None

    # SHA-256 digest for grouping identical files
    hash: str | None = None

    # surfaced in CSV report when hashing fails
    error: str | None = None


@dataclass
class Metadata:
    # skipped when no handler exists for the file format
    status: Status

    # exiftool tag=value pairs, written to the destination copy during emit
    write_tags: list[str] = field(default_factory=list)

    # known dates in priority order — first entry drives export naming
    dates: list[str] = field(default_factory=list)

    # best available GPS — disk EXIF wins, sidecar as fallback
    geo: Geo | None = None

    # surfaced in CSV report — e.g. "No metadata handler for .mkv"
    error: str | None = None


@dataclass
class Apply:
    # tracks whether the copy/metadata write succeeded
    status: Status

    # whether exiftool tags were written or file was only copied
    result: ApplyResult | None = None

    # actual path of the emitted UUID-named copy
    target_path: str | None = None

    # surfaced in CSV report
    error: str | None = None


@dataclass
class IngestEntry:
    # absolute path to the source media file
    media_path: str

    # album or loose — determines dedupe preference
    source: Source

    # matched Google Takeout JSON sidecar — provides timestamps and geo for reconcile
    sidecar: SidecarMatch | None = None

    # content hash and keep/omit decision — gates all downstream stages
    dedupe: Dedupe | None = None

    # disk vs sidecar diff — carries write_tags for emit and dates for export
    metadata: Metadata | None = None

    # final outcome — copied/written result and actual disk path
    apply: Apply | None = None

    # uuid4 hex shared by group members (Live Photo, Motion Photo, edited variant)
    group_id: str | None = None

    def can_keep(self) -> bool:
        """
        Returns True if the entry should be processed (not omitted or errored during dedupe).

        When dedupe was skipped, the dedupe field is None, so the entry is kept.
        """
        if self.dedupe is None:
            return True
        return self.dedupe.result != DedupeResult.DELETE and self.dedupe.status != Status.ERROR


@dataclass
class Ingest:
    """Pipeline state for the `import` command: the manifest plus the scan/link
    side data that isn't derivable from the manifest. Stages enrich `manifest`
    in place; `scan` and `link` populate the collections. The orchestrator
    returns this state directly — there is no separate result type (mirroring
    enrich's `Enrich` and export's `Export`).
    """

    # every entry the pipeline processed, enriched stage by stage
    manifest: list[IngestEntry] = field(default_factory=list)

    # scan output (media / sidecars / album markers) — input to link
    raw_collections: dict = field(default_factory=dict)

    # link stage counters (matched / unmatched / confidence breakdown) for the report
    link_stats: dict = field(default_factory=dict)
