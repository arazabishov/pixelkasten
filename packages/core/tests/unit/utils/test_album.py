"""Tests for album-name validation."""

from pixelkasten.utils.album import check_album_name


class TestCheckAlbumName:
    def test_accepts_a_plain_name(self):
        # A normal album name is a valid folder name
        assert check_album_name("Wedding 2019") is True

    def test_rejects_empty_or_whitespace(self):
        # Empty and whitespace-only names can't be folder names
        assert check_album_name("") is False
        assert check_album_name("   ") is False

    def test_rejects_path_separators(self):
        # Slashes and backslashes would split into nested folders
        assert check_album_name("Trip/with/slashes") is False
        assert check_album_name("back\\slash") is False

    def test_rejects_control_characters(self):
        # Control characters aren't safe in a folder name
        assert check_album_name("bad\x00name") is False
