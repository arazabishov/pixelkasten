"""Apply pending changes from enrich stages to disk.

Mirrors `commands/ingest/stages/emit.py`: the stages above stay pure (they
record outcomes on each entry), and this stage is the single place the
working library is mutated. `--dry-run` skips it, leaving the library
untouched. Each run overwrites prior output rather than merging with it —
enrich re-derives everything from scratch every run.
"""

import os

import numpy as np

from pixelkasten.commands.enrich.types import Enrich
from pixelkasten.types import Status
from pixelkasten.stores.database import open_database
from pixelkasten.stores.embeddings import write_embeddings


def emit(library: str, state: Enrich) -> None:
    """Persist the locations from geocode, then overwrite the embeddings store."""
    # geocode set `location` on every geo-bearing entry; persist those.
    located = [{**e.location, "name": e.record.name} for e in state.entries if e.location]
    query = "UPDATE files SET city = :city, region = :region, country = :country WHERE name = :name"

    with open_database(library) as db:
        db.executemany(query, located)

    # Overwrite the embeddings store with this run's successful embeddings. Skipped
    # when empty (no entries, or all failed per-item — a hard CLIP failure aborts
    # upstream); np.vstack([]) would raise, and we won't clobber a good store with nothing.
    embeddings: list[np.ndarray] = []
    names: list[str] = []
    for e in state.entries:
        embed = e.embed
        if embed and embed.status == Status.PROCESSED and embed.embedding is not None:
            embeddings.append(embed.embedding)
            names.append(os.path.basename(e.media))

    if embeddings:
        write_embeddings(library, np.vstack(embeddings).astype(np.float32), names)
