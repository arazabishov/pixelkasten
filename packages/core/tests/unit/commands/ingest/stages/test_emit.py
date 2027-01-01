"""
Tests for the emit stage.

Emit copies keepers to a flat <dst>/<file_id>.<ext> layout and writes a
record for each of them. Tests run against a real tmp filesystem (not
mocked) so we can inspect the written records.

EXIF writes are mocked to avoid an exiftool dependency in unit tests; the
integration suite covers the real exiftool path.
"""

import os
import re
from datetime import datetime
from unittest.mock import patch

from helpers import make_options, read_record
from pixelkasten.commands.ingest.types import (
    ApplyResult,
    Dedupe,
    DedupeResult,
    Geo,
    IngestEntry,
    Metadata,
    SidecarMatch,
    Source,
)
from pixelkasten.stores.record.types import Album
from pixelkasten.types import Status
from pixelkasten.commands.ingest.stages.emit import emit

UUID_HEX = re.compile(r"^[0-9a-f]{32}$")


def _make_source_file(tmp_path, name, content=b"fixture") -> str:
    path = tmp_path / "src" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return str(path)


def _entry(
    media_path,
    group_id="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    dates=None,
    geo=None,
    write_tags=None,
    metadata_status=Status.PROCESSED,
    source_album=None,
    sidecar_path=None,
    dedupe_result=DedupeResult.KEEP,
):
    """Build a manifest entry positioned just before emit runs."""
    metadata = None
    if dates is not None or geo is not None or write_tags is not None:
        metadata = Metadata(
            status=metadata_status,
            dates=dates or [],
            write_tags=write_tags or [],
            geo=geo,
        )
    if metadata_status == Status.SKIPPED and metadata is None:
        metadata = Metadata(status=Status.SKIPPED, error="unsupported")
    return IngestEntry(
        media_path=media_path,
        source=Source(type="album" if source_album else "loose", album=source_album),
        dedupe=Dedupe(status=Status.PROCESSED, result=dedupe_result, hash="abc"),
        metadata=metadata,
        sidecar=SidecarMatch(path=sidecar_path, confidence=3) if sidecar_path else None,
        group_id=group_id,
    )


def _target_path(entry: IngestEntry) -> str:
    """The path of the copy that emit made; fails the test when emit made none."""
    assert entry.apply is not None
    assert entry.apply.target_path is not None
    return entry.apply.target_path


def _emitted_file_id(apply_target_path: str) -> str:
    return os.path.splitext(os.path.basename(apply_target_path))[0]


def _read_entry(dest: str, entry: IngestEntry) -> dict:
    """The record of the copy that emit made."""
    return read_record(dest, os.path.basename(_target_path(entry)))


class TestEmit:
    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_emits_singleton_with_uuid_filename(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "photo.heic", b"image-bytes")
        manifest = [_entry(src, group_id="abc123", dates=["2024-06-01T14:30:22"])]

        emit(manifest, make_options(destination=dest))

        # File lands at <dest>/<uuid>.<ext>
        target = _target_path(manifest[0])

        # Filename is a fresh uuid4 hex, not derived from group_id
        file_id = _emitted_file_id(target)
        assert UUID_HEX.match(file_id), file_id
        assert file_id != "abc123"

        # Content is preserved
        assert open(target, "rb").read() == b"image-bytes"

        # Apply result reflects a plain copy (no write_tags queued)
        assert manifest[0].apply is not None
        assert manifest[0].apply.result == ApplyResult.COPIED

    def test_drops_pixel_mode_tag_keeping_only_format_extension(self, tmp_path):
        # Pixel bakes capture-mode tags into the name (.MP Motion Photo,
        # .NIGHT Night Sight); the file is a plain JPEG, so the working-library
        # copy keeps only .jpg and drops the tag with the rest of the name.
        dest = str(tmp_path / "dest")
        manifest = [
            _entry(_make_source_file(tmp_path, "PXL_001.MP.jpg"), group_id="g1"),
            _entry(_make_source_file(tmp_path, "PXL_002.NIGHT.jpg"), group_id="g2"),
        ]

        emit(manifest, make_options(destination=dest))

        for entry in manifest:
            name = os.path.basename(_target_path(entry))
            file_id, ext = os.path.splitext(name)

            # Only the format extension survives — the mode tag is gone
            assert ext == ".jpg", name

            # The uuid stem carries no leftover .MP / .NIGHT segment
            assert UUID_HEX.match(file_id), name

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_writes_record_with_date_geo_and_album(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "photo.heic")
        manifest = [
            _entry(
                src,
                group_id="grp-abc",
                dates=["2024-06-01T14:30:22"],
                geo=Geo(latitude=52.52, longitude=13.40, altitude=34.0),
                source_album=Album(id="alb-abc", name="Wedding 2019"),
            )
        ]

        emit(manifest, make_options(destination=dest))

        record = _read_entry(dest, manifest[0])

        # All import-time fields are present
        assert datetime.fromisoformat(record["date"]) == datetime(2024, 6, 1, 14, 30, 22)
        assert (record["latitude"], record["longitude"]) == (52.52, 13.40)
        assert record["altitude"] == 34.0
        assert record["album"] == "Wedding 2019"

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_photos_of_one_album_share_the_album(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        wedding = Album(id="first", name="Wedding")
        other_wedding = Album(id="second", name="Wedding")
        manifest = [
            _entry(_make_source_file(tmp_path, "a.jpg"), group_id="a", source_album=wedding),
            _entry(_make_source_file(tmp_path, "b.jpg"), group_id="b", source_album=wedding),
            _entry(_make_source_file(tmp_path, "c.jpg"), group_id="c", source_album=other_wedding),
        ]

        emit(manifest, make_options(destination=dest))

        first, second, other = (_read_entry(dest, entry) for entry in manifest)

        # Two photos of one album share it, but they stay two photos
        assert first["album_id"] == second["album_id"]
        assert first["photo_id"] != second["photo_id"]

        # Another album with the same name stays apart
        assert other["album"] == "Wedding"
        assert other["album_id"] != first["album_id"]

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_second_import_adds_to_the_library(self, mock_write_metadata, tmp_path):
        # Two parts of a large Takeout, imported one after the other
        dest = str(tmp_path / "dest")
        wedding = Album(id="wedding", name="Wedding")
        first = _entry(_make_source_file(tmp_path, "a.jpg"), group_id="a", source_album=wedding)
        second = _entry(_make_source_file(tmp_path, "b.jpg"), group_id="b", source_album=wedding)

        emit([first], make_options(destination=dest))
        emit([second], make_options(destination=dest))

        # The library has both photos, and the second one joins the album of the first one
        assert _read_entry(dest, first)["album"] == "Wedding"
        assert _read_entry(dest, second)["album_id"] == _read_entry(dest, first)["album_id"]
        assert _read_entry(dest, second)["photo_id"] != _read_entry(dest, first)["photo_id"]

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_record_has_no_date_when_metadata_absent(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "photo.jpg")
        manifest = [_entry(src, group_id="zzz")]

        emit(manifest, make_options(destination=dest))

        record = _read_entry(dest, manifest[0])

        # No metadata -> no date, no geo, no album, but the file still belongs to a photo
        assert record["date"] is None
        assert record["latitude"] is None
        assert record["album"] is None
        assert record["photo_id"] is not None

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_record_geo_null_when_geo_absent(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "photo.jpg")
        manifest = [_entry(src, group_id="ggg", dates=["2024-01-01T00:00:00"])]

        emit(manifest, make_options(destination=dest))

        record = _read_entry(dest, manifest[0])

        # Geo missing on the entry -> null in the record
        assert (record["latitude"], record["longitude"]) == (None, None)

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_record_album_null_for_loose_entries(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "photo.jpg")
        manifest = [_entry(src, group_id="lll", dates=["2024-01-01T00:00:00"])]

        emit(manifest, make_options(destination=dest))

        # Loose entry -> album is null even when source has no name
        assert _read_entry(dest, manifest[0])["album"] is None

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_group_members_get_distinct_filenames_sharing_group_id(
        self, mock_write_metadata, tmp_path
    ):
        dest = str(tmp_path / "dest")
        heic = _make_source_file(tmp_path, "live.heic", b"image")
        mov = _make_source_file(tmp_path, "live.mov", b"video")
        manifest = [
            _entry(heic, group_id="grp", dates=["2024-06-01T14:30:22"]),
            _entry(mov, group_id="grp", dates=["2024-06-01T14:30:22"]),
        ]

        emit(manifest, make_options(destination=dest))

        # Both members land on disk under their own uuid filenames
        targets = [_target_path(manifest[0]), _target_path(manifest[1])]
        for t in targets:
            assert os.path.exists(t)
            assert UUID_HEX.match(_emitted_file_id(t))

        # Filenames are distinct (no shared stem any more)
        assert _emitted_file_id(targets[0]) != _emitted_file_id(targets[1])

        # But both files belong to the same photo
        records = [_read_entry(dest, entry) for entry in manifest]
        assert records[0]["photo_id"] == records[1]["photo_id"]

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_same_extension_siblings_get_distinct_filenames_no_underscore_suffix(
        self, mock_write_metadata, tmp_path
    ):
        # This is the case the original `_disambiguate` _N suffix was for:
        # two same-extension members of one group (e.g. an edited HEIC variant).
        # The new contract: each file gets its own uuid filename and the group
        # identity travels in the record, so no _2 suffix is needed.
        dest = str(tmp_path / "dest")
        a = _make_source_file(tmp_path, "a.heic", b"original")
        b = _make_source_file(tmp_path, "a-edited.heic", b"edited")
        manifest = [
            _entry(a, group_id="grp", dates=["2024-06-01T14:30:22"]),
            _entry(b, group_id="grp", dates=["2024-06-01T14:30:22"]),
        ]

        emit(manifest, make_options(destination=dest))

        targets = [_target_path(manifest[0]), _target_path(manifest[1])]

        # Both files exist and have distinct names
        assert os.path.exists(targets[0])
        assert os.path.exists(targets[1])
        assert targets[0] != targets[1]

        # No "_2" disambiguation suffix in either filename
        for t in targets:
            assert "_" not in os.path.basename(t)

        # Both files belong to the same photo, so downstream tools find them
        records = [_read_entry(dest, entry) for entry in manifest]
        assert records[0]["photo_id"] == records[1]["photo_id"]

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_invokes_exiftool_when_write_tags_present(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "photo.jpg")
        manifest = [
            _entry(
                src,
                group_id="aaa",
                dates=["2024-06-01T14:30:22"],
                write_tags=["DateTimeOriginal=2024:06:01 14:30:22"],
            )
        ]

        emit(manifest, make_options(destination=dest))

        # exiftool wrapper is invoked on the destination copy, with the queued tags
        assert mock_write_metadata.call_count == 1
        called_path, called_tags = mock_write_metadata.call_args_list[0][0]
        assert called_path == _target_path(manifest[0])
        assert called_tags == ["DateTimeOriginal=2024:06:01 14:30:22"]

        # Result reflects the write
        assert manifest[0].apply is not None
        assert manifest[0].apply.result == ApplyResult.WRITTEN

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_does_not_invoke_exiftool_when_write_tags_empty(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "photo.jpg")
        manifest = [_entry(src, group_id="aaa", dates=["2024-06-01T14:30:22"], write_tags=[])]

        emit(manifest, make_options(destination=dest))

        # No queued writes -> exiftool never invoked
        mock_write_metadata.assert_not_called()

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_skips_unsupported_entries(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "video.mkv", b"data")
        manifest = [_entry(src, group_id="mkv", metadata_status=Status.SKIPPED)]

        emit(manifest, make_options(destination=dest))

        # Unsupported format never reaches the working library — no file emitted
        assert manifest[0].apply is not None
        assert manifest[0].apply.target_path is None

        # No artifacts left on disk for the skipped entry
        assert not list(
            f
            for f in os.listdir(dest)
            if not f.startswith(".") and os.path.isfile(os.path.join(dest, f))
        )

        # Apply field records the skip
        assert manifest[0].apply.status == Status.SKIPPED

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_skips_entries_marked_for_deletion(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        src = _make_source_file(tmp_path, "dup.jpg")
        manifest = [
            _entry(
                src,
                group_id="dup",
                dates=["2024-06-01T14:30:22"],
                dedupe_result=DedupeResult.DELETE,
            ),
        ]

        emit(manifest, make_options(destination=dest))

        # Nothing is copied
        assert list(tmp_path.glob("dest/*.jpg")) == []

        # And no apply state is set on the entry
        assert manifest[0].apply is None

    @patch("pixelkasten.commands.ingest.stages.emit.write_metadata")
    def test_records_apply_error_when_copy_fails(self, mock_write_metadata, tmp_path):
        dest = str(tmp_path / "dest")
        manifest = [
            _entry(
                "/does/not/exist.jpg",
                group_id="missing",
                dates=["2024-06-01T14:30:22"],
            )
        ]

        emit(manifest, make_options(destination=dest))

        # Copy failure surfaces on the apply field with the error
        assert manifest[0].apply is not None
        assert manifest[0].apply.status == Status.ERROR
        assert manifest[0].apply.error
