"""The Record model — what the library knows about one media file.

Split from ``record.py`` so a module that needs only the type can import it
without pulling in the database.
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Album:
    """An album in the export. Two albums can share a name, so the ID tells them apart."""

    # shared by every photo of the album
    id: str

    # folder name in the export, without the date
    name: str


@dataclass(frozen=True)
class Record:
    """One row of the ``records`` view, with the fields that the commands need."""

    # media filename in the library, such as ``3f2a1b8c.heic``
    name: str

    # shared by the files of one photo, such as the image and the video of a Live Photo
    photo_id: str

    # None when import found no usable date
    date: datetime | None

    # signed decimal degrees, or None
    latitude: float | None

    # signed decimal degrees, or None
    longitude: float | None

    # one-line VLM description, set by caption
    caption: str | None

    # album for the export: the proposed album, or else the album from the import
    album: Album | None

    # album the agent chose, set by propose
    proposed_album: Album | None

    def require_date(self) -> datetime:
        """Return the date, raising when import found none.

        Export names each file by its date, so a missing date fails loudly rather
        than creating an undated fallback. A date can come from the file system,
        so it is not always the capture date.
        """
        if self.date is None:
            raise RuntimeError(f"{self.name} has no date")
        return self.date
