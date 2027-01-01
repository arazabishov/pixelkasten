"""
Tests for the check command (`pixelkasten check <library>`).

Builds working-library record fixtures on disk and asserts the reported
conflicts and invalid album names.
"""

import json
import os

import pytest

from helpers import make_library
from pixelkasten.commands.check import check


def test_reports_ok_for_a_clean_library(tmp_path):
    lib = make_library(
        tmp_path,
        {
            "a.jpg": {"proposed_album": "Berlin"},
            "b.jpg": {"proposed_album": "Wedding 2019"},
        },
    )

    report = check(lib)

    # A library with agreeing, valid proposals is ready to export
    assert report["ok"] is True


def test_reports_conflict_when_group_members_disagree(tmp_path):
    lib = make_library(
        tmp_path,
        {
            "a.jpg": {"photo_id": "live", "proposed_album": "Alice"},
            "b.jpg": {"photo_id": "live", "proposed_album": "Bob"},
        },
    )

    report = check(lib)

    # The group with two distinct proposals is surfaced
    assert report["conflicts"] == [{"group_id": "live", "proposals": ["Alice", "Bob"]}]

    # A conflict makes the library not ready
    assert report["ok"] is False


def test_reports_invalid_album_name(tmp_path):
    lib = make_library(tmp_path, {"a.jpg": {"proposed_album": "Trip/with/slashes"}})

    report = check(lib)

    # The unsafe folder name is surfaced
    assert report["invalid_album_names"] == ["Trip/with/slashes"]

    # An invalid name makes the library not ready
    assert report["ok"] is False


def test_reports_invalid_import_album_name_when_it_is_the_target(tmp_path):
    lib = make_library(tmp_path, {"a.jpg": {"album": "Trip/with/slashes"}})

    report = check(lib)

    # Invalid import-time album names are surfaced when no proposal overrides them
    assert report["invalid_album_names"] == ["Trip/with/slashes"]


def test_ignores_invalid_import_album_name_when_proposal_overrides_it(tmp_path):
    lib = make_library(
        tmp_path,
        {"a.jpg": {"album": "Trip/with/slashes", "proposed_album": "Trip"}},
    )

    report = check(lib)

    # Export will use the valid proposal, so the fallback import album is irrelevant
    assert report["ok"] is True


def test_reports_invalid_album_name_of_a_record_without_media(tmp_path):
    lib = make_library(tmp_path, {"a.jpg": {"album": "Trip/with/slashes"}})
    os.remove(os.path.join(lib, "a.jpg"))

    report = check(lib)

    # The record counts, also when its media file is gone
    assert report["invalid_album_names"] == ["Trip/with/slashes"]


def test_ignores_records_without_a_proposed_album(tmp_path):
    lib = make_library(tmp_path, {"a.jpg": {"proposed_album": "Berlin"}, "b.jpg": {}})

    report = check(lib)

    # Records that carry no proposal don't contribute conflicts
    assert report["ok"] is True


def test_raises_when_records_directory_is_missing(tmp_path):
    lib = tmp_path / "empty"
    lib.mkdir()

    raised = False
    try:
        check(str(lib))
    except FileNotFoundError:
        raised = True

    # A library with no .pixelkasten/ is a usage error, not an empty report
    assert raised is True


def test_raises_when_a_record_is_missing_group_id(tmp_path):
    lib = tmp_path / "lib"
    pk = lib / ".pixelkasten"
    pk.mkdir(parents=True)

    # Pre-1.0 record missing the group_id field
    (pk / "a.jpg.pk.json").write_text(json.dumps({"proposed_album": "Berlin"}))

    # group_id is an import invariant; check fails loudly rather than bucketing it
    with pytest.raises(RuntimeError, match="no group_id"):
        check(str(lib))
