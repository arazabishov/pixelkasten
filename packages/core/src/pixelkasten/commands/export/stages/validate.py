"""Reject a library with an unsafe album name — the hard stop behind ``check``.

``check`` reports the same problem so the agent can fix it via ``propose`` before
exporting. This stage is ``export``'s last-line defense if a library reaches it
unchecked: it inspects the entries and raises, never touching state or disk. It runs
before ``plan`` so path computation can use every album name as a folder name.
"""

from pixelkasten.commands.export.types import Export
from pixelkasten.utils.album import check_album_name


def validate(state: Export) -> None:
    """Raise if the album of any entry isn't a safe folder name."""
    albums = {e.record.album.name for e in state.entries if e.record.album}
    invalid = sorted(album for album in albums if not check_album_name(album))
    if not invalid:
        return

    detail = "\n".join(f"  {album!r}" for album in invalid)
    raise RuntimeError("invalid album name(s); resolve before exporting:\n" + detail)
