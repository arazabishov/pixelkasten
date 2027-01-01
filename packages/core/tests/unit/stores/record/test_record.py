"""Tests for stores/record/record.py — reading and writing one record."""

from typing import Any

import pytest

from pixelkasten.stores.record import Record, read_record, write_record


def test_failed_write_keeps_the_old_record(tmp_path):
    path = str(tmp_path / "photo.jpg.pk.json")
    write_record(Record(path=path, group_id="g", caption="A street."))

    # JSON cannot store an object, so this write stops in the middle
    not_json: Any = object()
    with pytest.raises(TypeError):
        write_record(Record(path=path, group_id="g", caption=not_json))

    # The old record is still complete
    assert read_record(path).caption == "A street."
