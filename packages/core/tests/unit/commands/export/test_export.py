"""
Tests for the export command (`pixelkasten export --to <dst>`).

Builds working-library fixtures on disk (real files + records in
.pixelkasten/) and asserts the exported layout. Heavy steps are not mocked
since these are pure file-system operations.
"""

import os

import pytest

from helpers import make_library, read_record
from pixelkasten.configuration import ExportOptions
from pixelkasten.commands.export import export


def _listing(root: str) -> list[str]:
    """Sorted list of relative file paths under `root` (excluding empty)."""
    out: list[str] = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            out.append(os.path.relpath(os.path.join(dirpath, f), root))
    return sorted(out)


class TestExportTargets:
    def test_proposed_album_takes_precedence_over_init_album(self, tmp_path):
        lib = make_library(
            tmp_path,
            {
                "abc.jpg": {
                    "date": "2024-06-01 14:30:22",
                    "album": "Original Album",
                    "proposed_album": "Agent's Choice",
                }
            },
        )
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        # File lands under the agent's proposed album, not the init-time album
        expected = os.path.join("2024", "20240601-Agent's Choice", "20240601-143022.jpg")
        assert _listing(dst) == [expected]

    def test_init_album_used_when_no_proposed_album(self, tmp_path):
        lib = make_library(
            tmp_path,
            {"abc.jpg": {"date": "2024-06-01 14:30:22", "album": "Wedding 2019"}},
        )
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        # Without a proposal, the init-time album is honored
        assert _listing(dst) == [
            os.path.join("2024", "20240601-Wedding 2019", "20240601-143022.jpg")
        ]

    def test_loose_with_date_goes_to_year_folder(self, tmp_path):
        lib = make_library(tmp_path, {"abc.jpg": {"date": "2024-06-01 14:30:22"}})
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        # No album anywhere -> top-level year folder
        assert _listing(dst) == [os.path.join("2024", "20240601-143022.jpg")]

    @pytest.mark.parametrize("album", [None, "Trip"])
    def test_undated_record_reports_missing_dates_before_copying(self, tmp_path, album):
        lib = make_library(tmp_path, {"abc.jpg": {"album": album}})
        dst = os.path.join(str(tmp_path), "out")

        # The message names the file, so that the user can find it
        with pytest.raises(RuntimeError, match=r"abc\.jpg.* has no date"):
            export(lib, dst, ExportOptions())

        # Planning fails before any destination or exported media is created.
        assert not os.path.exists(dst)


class TestGroupBehavior:
    def test_group_members_co_locate_in_same_folder(self, tmp_path):
        photo = {"photo_id": "live", "date": "2024-06-01 14:30:22", "album": "Vacation"}
        lib = make_library(tmp_path, {"aaaaaa.heic": photo, "bbbbbb.mov": photo})
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        out = _listing(dst)

        # Both group members co-locate in the same album folder, named by timestamp
        assert out == [
            os.path.join("2024", "20240601-Vacation", "20240601-143022.heic"),
            os.path.join("2024", "20240601-Vacation", "20240601-143022.mov"),
        ]

    def test_propagates_proposed_album_to_siblings_without_it(self, tmp_path):
        # One member has proposed_album, the other doesn't — both should
        # end up in the proposed album folder because they are one photo.
        photo = {"photo_id": "live", "date": "2024-06-01 14:30:22"}
        lib = make_library(
            tmp_path,
            {
                "aaaaaa.heic": {**photo, "proposed_album": "Berlin Trip"},
                "bbbbbb.mov": photo,
            },
        )
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        out = _listing(dst)

        # Both files live under the same album folder
        assert out == [
            os.path.join("2024", "20240601-Berlin Trip", "20240601-143022.heic"),
            os.path.join("2024", "20240601-Berlin Trip", "20240601-143022.mov"),
        ]

    def test_conflict_in_proposed_album_aborts_run(self, tmp_path):
        photo = {"photo_id": "live", "date": "2024-06-01 14:30:22"}
        lib = make_library(
            tmp_path,
            {
                "aaaaaa.heic": {**photo, "proposed_album": "Alice's choice"},
                "bbbbbb.mov": {**photo, "proposed_album": "Bob's choice"},
            },
        )
        dst = str(tmp_path / "out")

        with pytest.raises(RuntimeError, match="disagreement"):
            export(lib, dst, ExportOptions())

        # Destination was never touched on conflict
        assert not os.path.exists(dst) or _listing(dst) == []

    def test_uses_min_date_across_group_for_album_folder(self, tmp_path):
        # Group members have different dates; folder uses the earliest.
        photo = {"photo_id": "live", "album": "Trip"}
        lib = make_library(
            tmp_path,
            {
                "aaaaaa.heic": {**photo, "date": "2024-06-05 10:00:00"},
                "bbbbbb.mov": {**photo, "date": "2024-06-01 08:00:00"},
            },
        )
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        out = _listing(dst)

        # Album folder is prefixed with the earliest date across the group
        assert out == [
            os.path.join("2024", "20240601-Trip", "20240601-080000.mov"),
            os.path.join("2024", "20240601-Trip", "20240605-100000.heic"),
        ]

    def test_collapses_all_groups_in_same_album_into_one_folder(self, tmp_path):
        # Two distinct groups (different stems) share an album. The folder
        # date must be the album-wide min, not each group's own min — so they
        # collapse into one folder instead of two.
        lib = make_library(
            tmp_path,
            {
                "aaa.jpg": {"date": "2024-01-13 18:06:22", "album": "Baku trip"},
                "bbb.jpg": {"date": "2024-01-01 12:00:00", "album": "Baku trip"},
                "ccc.jpg": {"date": "2024-01-07 09:00:00", "album": "Baku trip"},
            },
        )
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        out = _listing(dst)

        # All three entries land in ONE folder, prefixed with 20240101 (the
        # album-wide earliest date), not each group's own date.
        assert out == [
            os.path.join("2024", "20240101-Baku trip", "20240101-120000.jpg"),
            os.path.join("2024", "20240101-Baku trip", "20240107-090000.jpg"),
            os.path.join("2024", "20240101-Baku trip", "20240113-180622.jpg"),
        ]

    @pytest.mark.parametrize("field", ["album", "proposed_album"])
    def test_separates_albums_that_share_a_name(self, tmp_path, field):
        # The album ID decides, also when the dates could suggest something else:
        # the first holiday goes into January, and the second starts in that year.
        first = {field: "Christmas", f"{field}_id": "first"}
        second = {field: "Christmas", f"{field}_id": "second"}
        lib = make_library(
            tmp_path,
            {
                "aaa.jpg": {**first, "date": "2025-12-24 18:00:00"},
                "bbb.jpg": {**first, "date": "2026-01-02 12:00:00"},
                "ccc.jpg": {**second, "date": "2026-12-24 18:00:00"},
            },
        )
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        # Each holiday has its own folder, dated by its first photo
        assert _listing(dst) == [
            os.path.join("2025", "20251224-Christmas", "20251224-180000.jpg"),
            os.path.join("2025", "20251224-Christmas", "20260102-120000.jpg"),
            os.path.join("2026", "20261224-Christmas", "20261224-180000.jpg"),
        ]


class TestCollisionHandling:
    def test_unrelated_assets_with_same_timestamp_get_dash_n_suffix(self, tmp_path):
        # Two unrelated stems with the same timestamp -> -1 suffix
        lib = make_library(
            tmp_path,
            {
                "aaa.jpg": {"date": "2024-06-01 14:30:22"},
                "bbb.jpg": {"date": "2024-06-01 14:30:22"},
            },
        )
        dst = str(tmp_path / "out")

        export(lib, dst, ExportOptions())

        out = _listing(dst)

        # First wins the bare timestamp name; second gets the -1 suffix
        assert out == [
            os.path.join("2024", "20240601-143022-1.jpg"),
            os.path.join("2024", "20240601-143022.jpg"),
        ]

    def test_files_of_one_photo_get_the_same_suffix(self, tmp_path):
        # Two Live Photos from the same second. Library filenames are random, so the files
        # of both photos can be mixed.
        first = {"photo_id": "first", "date": "2024-06-01 14:30:22"}
        second = {"photo_id": "second", "date": "2024-06-01 14:30:22"}
        lib = make_library(
            tmp_path,
            {"aaa.heic": first, "bbb.mov": second, "ccc.mov": first, "ddd.heic": second},
        )

        state = export(lib, str(tmp_path / "out"), ExportOptions())
        names = {os.path.basename(src): os.path.basename(dst) for src, dst in state.operations}

        # The image and the video of each photo still belong together by name
        assert names == {
            "aaa.heic": "20240601-143022.heic",
            "ccc.mov": "20240601-143022.mov",
            "ddd.heic": "20240601-143022-1.heic",
            "bbb.mov": "20240601-143022-1.mov",
        }


class TestForceAndDryRun:
    def test_refuses_when_destination_is_nonempty(self, tmp_path):
        lib = make_library(tmp_path, {"abc.jpg": {"date": "2024-06-01 14:30:22"}})
        dst = tmp_path / "out"
        dst.mkdir()
        (dst / "preexisting.txt").write_text("hi")

        with pytest.raises(RuntimeError, match="already exists"):
            export(str(lib), str(dst), ExportOptions())

    def test_force_overwrites_existing_destination(self, tmp_path):
        lib = make_library(tmp_path, {"abc.jpg": {"date": "2024-06-01 14:30:22"}})
        dst = tmp_path / "out"
        dst.mkdir()
        (dst / "preexisting.txt").write_text("hi")

        export(str(lib), str(dst), ExportOptions(force=True))

        # Pre-existing file is gone after force-overwrite
        assert _listing(str(dst)) == [os.path.join("2024", "20240601-143022.jpg")]

    def test_dry_run_writes_nothing(self, tmp_path):
        lib = make_library(tmp_path, {"abc.jpg": {"date": "2024-06-01 14:30:22"}})
        dst = tmp_path / "out"

        state = export(str(lib), str(dst), ExportOptions(dry_run=True))

        # No files created
        assert not dst.exists()

        # The plan still reports the one copy that would have run
        assert len(state.operations) == 1

    def test_working_library_is_untouched_after_export(self, tmp_path):
        lib = make_library(
            tmp_path,
            {
                "abc.jpg": {
                    "date": "2024-06-01 14:30:22",
                    "album": "Wedding",
                    "proposed_album": "Berlin",
                }
            },
        )

        # Snapshot the working library before
        before = _listing(lib)
        record_before = read_record(lib, "abc.jpg")

        export(lib, str(tmp_path / "out"), ExportOptions())

        # File listing unchanged
        assert _listing(lib) == before

        # Record unchanged — proposed_album persists for re-runs
        assert read_record(lib, "abc.jpg") == record_before


class TestInvalidAlbumNames:
    def test_rejects_invalid_album_path_separators(self, tmp_path):
        lib = make_library(
            tmp_path,
            {"abc.jpg": {"date": "2024-06-01 14:30:22", "album": "Trip/with/slashes"}},
        )
        dst = str(tmp_path / "out")

        with pytest.raises(RuntimeError, match="invalid album name"):
            export(lib, dst, ExportOptions())

        # Invalid names fail before export writes anything
        assert not os.path.exists(dst) or _listing(dst) == []
