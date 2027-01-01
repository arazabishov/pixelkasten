"""Tests for commands/propose.py — write proposed_album to group siblings."""

import json
import os

import pytest

from pixelkasten.commands.propose import propose
from pixelkasten.configuration import ProposeOptions


def _make_library(tmp_path, members: dict[str, str]) -> str:
    """Build a working library where ``members`` maps filename -> group_id.

    Members with the same group_id are siblings; emit no longer uses the
    filename stem for grouping, so the test fixture mirrors the real
    contract: each record carries a ``group_id`` field.
    """
    lib = tmp_path / "lib"
    pk = lib / ".pixelkasten"
    pk.mkdir(parents=True)
    for name, group_id in members.items():
        (lib / name).write_bytes(b"\xff")
        (pk / f"{name}.pk.json").write_text(
            json.dumps({"dates": [], "geo": None, "album": None, "group_id": group_id})
        )
    return str(lib)


def _read_record(library: str, name: str) -> dict:
    with open(os.path.join(library, ".pixelkasten", f"{name}.pk.json")) as f:
        return json.load(f)


def _album_id(library: str, name: str) -> str | None:
    return _read_record(library, name).get("proposed_album_id")


def _propose(library: str, names: list[str], **options) -> None:
    """Run propose on files of the library, given by name."""
    paths = [os.path.join(library, name) for name in names]
    propose(paths, library, ProposeOptions(**options))


class TestPropose:
    def test_writes_proposed_album_for_singleton(self, tmp_path):
        lib = _make_library(tmp_path, {"abc.jpg": "grp-1"})

        _propose(lib, ["abc.jpg"], album="Vacation 2024")

        # The proposed_album field is set on the record
        assert _read_record(lib, "abc.jpg")["proposed_album"] == "Vacation 2024"

    def test_propagates_to_all_group_siblings(self, tmp_path):
        lib = _make_library(
            tmp_path,
            {
                "live-image.heic": "grp-live",
                "live-video.mov": "grp-live",
                "different.heic": "grp-other",
            },
        )

        _propose(lib, ["live-image.heic"], album="Berlin 2024")

        # Both members of grp-live are updated, regardless of filename stem
        assert _read_record(lib, "live-image.heic")["proposed_album"] == "Berlin 2024"
        assert _read_record(lib, "live-video.mov")["proposed_album"] == "Berlin 2024"

        # The other group is not touched
        assert "proposed_album" not in _read_record(lib, "different.heic")

    def test_propagates_to_siblings_with_unrelated_filenames(self, tmp_path):
        # Critical case: emit's new contract is that filenames are independently
        # unique (uuid4), so siblings of one logical asset no longer share a
        # filename stem. Propose must still propagate via group_id.
        lib = _make_library(
            tmp_path,
            {
                "aaaaaa.heic": "grp-live",  # the "original" HEIC
                "bbbbbb.heic": "grp-live",  # the edited HEIC variant
                "cccccc.mov": "grp-live",  # the Live Photo video
            },
        )

        _propose(lib, ["aaaaaa.heic"], album="Wedding")

        # All three siblings update even though no two share a stem
        for name in ("aaaaaa.heic", "bbbbbb.heic", "cccccc.mov"):
            assert _read_record(lib, name)["proposed_album"] == "Wedding"

    def test_clear_removes_proposed_album(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g"})

        # First set the value
        _propose(lib, ["a.jpg"], album="Some Album")
        assert "proposed_album" in _read_record(lib, "a.jpg")

        # Then clear it
        _propose(lib, ["a.jpg"])

        # proposed_album is gone from the record
        assert "proposed_album" not in _read_record(lib, "a.jpg")

    def test_clear_is_idempotent_when_no_proposed_album(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g"})

        _propose(lib, ["a.jpg"])

        # Clearing a never-set value leaves the field absent
        assert "proposed_album" not in _read_record(lib, "a.jpg")

    def test_overwrites_existing_proposal(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g"})
        _propose(lib, ["a.jpg"], album="First")
        _propose(lib, ["a.jpg"], album="Second")

        # The later proposal wins
        assert _read_record(lib, "a.jpg")["proposed_album"] == "Second"

    def test_raises_when_record_missing_group_id(self, tmp_path):
        lib = tmp_path / "lib"
        pk = lib / ".pixelkasten"
        pk.mkdir(parents=True)
        (lib / "a.jpg").write_bytes(b"\xff")

        # Pre-1.0 record missing the group_id field
        (pk / "a.jpg.pk.json").write_text(json.dumps({"dates": [], "geo": None, "album": None}))

        # propose surfaces the missing field rather than silently producing
        # a singleton group; the user is told to re-import.
        with pytest.raises(RuntimeError, match="no group_id"):
            _propose(lib, ["a.jpg"], album="Album")

    def test_rejects_empty_album_name(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g"})
        with pytest.raises(ValueError, match="non-empty"):
            _propose(lib, ["a.jpg"], album="   ")

    def test_rejects_literal_null_album_name(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g"})
        with pytest.raises(ValueError, match="reserved"):
            _propose(lib, ["a.jpg"], album="null")


class TestAlbumIdentity:
    """Two albums can share a name, so every album gets an ID."""

    def test_files_of_one_call_share_an_album(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g1", "b.jpg": "g2"})

        _propose(lib, ["a.jpg", "b.jpg"], album="Christmas")

        # Unrelated photos become one album because they came in one call
        assert _album_id(lib, "a.jpg") == _album_id(lib, "b.jpg")

    def test_taken_name_stops_before_anything_is_saved(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g1", "b.jpg": "g2"})
        _propose(lib, ["a.jpg"], album="Christmas")

        with pytest.raises(ValueError, match="is taken") as error:
            _propose(lib, ["b.jpg"], album="Christmas")

        # The message has the ID that the agent needs to choose the existing album
        assert _read_record(lib, "a.jpg")["proposed_album_id"] in str(error.value)

        # The second photo has no album until the agent chooses one
        assert _album_id(lib, "b.jpg") is None

    def test_album_id_adds_files_to_that_album(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g1", "b.jpg": "g2", "c.jpg": "g3"})
        _propose(lib, ["a.jpg"], album="Christmas")
        _propose(lib, ["b.jpg"], album="Christmas", new=True)

        _propose(lib, ["c.jpg"], album_id=_album_id(lib, "a.jpg"))

        # The photo joins the album with that ID, not the other one with the same name
        assert _album_id(lib, "c.jpg") == _album_id(lib, "a.jpg")
        assert _album_id(lib, "c.jpg") != _album_id(lib, "b.jpg")

        # It also gets the name of that album
        assert _read_record(lib, "c.jpg")["proposed_album"] == "Christmas"

    def test_unknown_album_id_does_not_make_an_album(self, tmp_path):
        lib = _make_library(tmp_path, {"a.jpg": "g1"})

        with pytest.raises(ValueError, match="No album has the ID"):
            _propose(lib, ["a.jpg"], album_id="typo")

        # A wrong ID is an error, not the name of a new album
        assert _album_id(lib, "a.jpg") is None
