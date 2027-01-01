"""Reverse-geocode records with geo coordinates."""

from collections.abc import Callable

from pixelkasten.commands.enrich.types import EnrichEntry, Enrich


def geocode(state: Enrich, progress: Callable) -> None:
    """Set `location` on every entry that has geo coordinates.

    Stays pure with respect to disk: `emit` is the only stage that persists
    the location. Every run recomputes from scratch — there is no
    skip-if-already-set, matching ingest's "each run is a full run".
    """
    coordinates: list[tuple[float, float]] = []
    located: list[EnrichEntry] = []
    for entry in state.entries:
        latitude, longitude = entry.record.latitude, entry.record.longitude
        if latitude is not None and longitude is not None:
            coordinates.append((latitude, longitude))
            located.append(entry)

    if not coordinates:
        return

    import reverse_geocoder as rg

    # One offline, batched search — a single vectorized k-d-tree query (the tree builds once
    # per process), so passing every coord is as cheap as deduping to unique ones first.
    results = rg.search(coordinates, verbose=False)

    with progress("Reverse geocoding", len(located)) as tick:
        for i, (entry, hit) in enumerate(zip(located, results)):
            entry.location = {
                "city": hit.get("name", ""),
                "region": hit.get("admin1", ""),
                "country": hit.get("cc", ""),
            }
            tick(i + 1)
