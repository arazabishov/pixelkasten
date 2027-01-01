"""Tests for commands/propose.py — write proposed_album to group siblings."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from helpers import make_library, read_record
from pixelkasten.commands.propose import propose
from pixelkasten.configuration import ProposeOptions


def _album_id(library: str, name: str):
    return read_record(library, name)["proposed_album_id"]


def _propose(library: str, names: list[str], **options) -> None:
    """Run propose on files of the library, given by name."""
    paths = [os.path.join(library, name) for name in names]
    propose(paths, library, ProposeOptions(**options))


class TestPropose:
    def test_writes_proposed_album_for_singleton(self, tmp_path):
        lib = make_library(tmp_path, {"abc.jpg": {}})

        _propose(lib, ["abc.jpg"], album="Vacation 2024")

        # The proposed_album field is set on the record
        assert read_record(lib, "abc.jpg")["proposed_album"] == "Vacation 2024"

    def test_propagates_to_all_group_siblings(self, tmp_path):
        lib = make_library(
            tmp_path,
            {
                "live-image.heic": {"photo_id": "live"},
                "live-video.mov": {"photo_id": "live"},
                "different.heic": {"photo_id": "other"},
            },
        )

        _propose(lib, ["live-image.heic"], album="Berlin 2024")

        # Both files of the first photo are updated, regardless of filename stem
        assert read_record(lib, "live-image.heic")["proposed_album"] == "Berlin 2024"
        assert read_record(lib, "live-video.mov")["proposed_album"] == "Berlin 2024"

        # The other photo is not touched
        assert read_record(lib, "different.heic")["proposed_album"] is None

    def test_propagates_to_siblings_with_unrelated_filenames(self, tmp_path):
        # Critical case: emit's new contract is that filenames are independently
        # unique (uuid4), so siblings of one logical asset no longer share a
        # filename stem. Propose must still propagate to the whole photo.
        lib = make_library(
            tmp_path,
            {
                "aaaaaa.heic": {"photo_id": "live"},  # the "original" HEIC
                "bbbbbb.heic": {"photo_id": "live"},  # the edited HEIC variant
                "cccccc.mov": {"photo_id": "live"},  # the Live Photo video
            },
        )

        _propose(lib, ["aaaaaa.heic"], album="Wedding")

        # All three siblings update even though no two share a stem
        for name in ("aaaaaa.heic", "bbbbbb.heic", "cccccc.mov"):
            assert read_record(lib, name)["proposed_album"] == "Wedding"

    def test_clear_removes_proposed_album(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {"album": "Imported"}})

        # First set the value
        _propose(lib, ["a.jpg"], album="Some Album")
        assert read_record(lib, "a.jpg")["proposed_album"] == "Some Album"

        # Then clear it
        _propose(lib, ["a.jpg"])

        # proposed_album is gone from the record
        assert read_record(lib, "a.jpg")["proposed_album"] is None

        # The album from the import is still there
        assert read_record(lib, "a.jpg")["album"] == "Imported"

    def test_clear_is_idempotent_when_no_proposed_album(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}})

        _propose(lib, ["a.jpg"])

        # Clearing a never-set value leaves the field empty
        assert read_record(lib, "a.jpg")["proposed_album"] is None

    def test_overwrites_existing_proposal(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}})
        _propose(lib, ["a.jpg"], album="First")
        _propose(lib, ["a.jpg"], album="Second")

        # The later proposal wins
        assert read_record(lib, "a.jpg")["proposed_album"] == "Second"

    def test_file_without_a_record_stops_before_anything_is_saved(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}})

        with pytest.raises(RuntimeError, match="unknown.jpg"):
            _propose(lib, ["a.jpg", "unknown.jpg"], album="Trip")

        # The file that the library knows has no album either
        assert read_record(lib, "a.jpg")["proposed_album"] is None

    def test_rejects_empty_album_name(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}})
        with pytest.raises(ValueError, match="non-empty"):
            _propose(lib, ["a.jpg"], album="   ")

    def test_rejects_literal_null_album_name(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}})
        with pytest.raises(ValueError, match="reserved"):
            _propose(lib, ["a.jpg"], album="null")


class TestAlbumIdentity:
    """Two albums can share a name, so every album gets an ID."""

    def test_files_of_one_call_share_an_album(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}, "b.jpg": {}})

        _propose(lib, ["a.jpg", "b.jpg"], album="Christmas")

        # Unrelated photos become one album because they came in one call
        assert _album_id(lib, "a.jpg") == _album_id(lib, "b.jpg")

    def test_taken_name_stops_before_anything_is_saved(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}, "b.jpg": {}})
        _propose(lib, ["a.jpg"], album="Christmas")

        with pytest.raises(ValueError, match="is taken") as error:
            _propose(lib, ["b.jpg"], album="Christmas")

        # The message has the ID that the agent needs to choose the existing album
        assert f"ID {_album_id(lib, 'a.jpg')}" in str(error.value)

        # The second photo has no album until the agent chooses one
        assert _album_id(lib, "b.jpg") is None

    def test_commands_at_the_same_time_make_one_album(self, tmp_path):
        names = [f"{i}.jpg" for i in range(5)]
        lib = make_library(tmp_path, {name: {} for name in names})
        start = Barrier(len(names))

        def propose_christmas(name: str) -> bool:
            start.wait()
            try:
                _propose(lib, [name], album="Christmas")
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(len(names)) as pool:
            succeeded = list(pool.map(propose_christmas, names))

        # The first command takes the name, and the others must choose
        assert succeeded.count(True) == 1

    def test_name_of_an_imported_album_is_taken(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {"album": "Italy"}, "b.jpg": {}})

        with pytest.raises(ValueError, match="is taken"):
            _propose(lib, ["b.jpg"], album="Italy")

        # The photo has no album until the agent chooses one
        assert _album_id(lib, "b.jpg") is None

    def test_album_without_photos_does_not_exist(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {"album": "Italy"}, "b.jpg": {}})
        album_id = read_record(lib, "a.jpg")["album_id"]
        _propose(lib, ["a.jpg"], album="Rome")

        # Nobody can add a photo to the empty album
        with pytest.raises(ValueError, match="No album has the ID"):
            _propose(lib, ["b.jpg"], album_id=album_id)

        # Its name is free for a new album
        _propose(lib, ["b.jpg"], album="Italy")
        assert read_record(lib, "b.jpg")["proposed_album"] == "Italy"

    def test_album_id_adds_files_to_that_album(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}, "b.jpg": {}, "c.jpg": {}})
        _propose(lib, ["a.jpg"], album="Christmas")
        _propose(lib, ["b.jpg"], album="Christmas", new=True)

        _propose(lib, ["c.jpg"], album_id=_album_id(lib, "a.jpg"))

        # The photo joins the album with that ID, not the other one with the same name
        assert _album_id(lib, "c.jpg") == _album_id(lib, "a.jpg")
        assert _album_id(lib, "c.jpg") != _album_id(lib, "b.jpg")

        # It also gets the name of that album
        assert read_record(lib, "c.jpg")["proposed_album"] == "Christmas"

    def test_unknown_album_id_does_not_make_an_album(self, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}})

        with pytest.raises(ValueError, match="No album has the ID"):
            _propose(lib, ["a.jpg"], album_id="typo")

        # A wrong ID is an error, not the name of a new album
        assert _album_id(lib, "a.jpg") is None
