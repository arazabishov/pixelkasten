"""
Inspect a working library for invalid album names.

The agent runs ``check`` after organizing. An album name must be safe as a folder name,
and ``export`` refuses to run while an invalid one remains, so ``check`` is the agent's
chance to find and fix it first (via ``propose``) before exporting. It does not validate
dates or guarantee that ``export`` will succeed.
"""

from pixelkasten.stores.database import open_database
from pixelkasten.utils.album import check_album_name


def check(library: str) -> dict:
    """Report the invalid names among the albums that the photos export to."""
    with open_database(library) as db:
        rows = db.execute("SELECT DISTINCT album FROM records WHERE album IS NOT NULL")
        invalid = sorted(row["album"] for row in rows if not check_album_name(row["album"]))

    return {"ok": not invalid, "invalid_album_names": invalid}
