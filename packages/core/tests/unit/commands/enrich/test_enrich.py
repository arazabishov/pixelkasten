"""
Tests for the enrich command.

CLIP and reverse_geocoder are mocked so the suite stays fast and offline.
Tests run against a real tmp working library and inspect records +
embeddings files (or the returned state) directly.
"""

import json
import os
from unittest.mock import patch

import numpy as np
import pytest

from helpers import make_library, read_record
from pixelkasten.commands.enrich import enrich
from pixelkasten.commands.propose import propose
from pixelkasten.configuration import EnrichOptions, ProposeOptions
from pixelkasten.types import Status


def _location(library: str, name: str) -> tuple:
    record = read_record(library, name)
    return record["city"], record["region"], record["country"]


def _write_store(library: str, names: list[str]) -> None:
    """Write a pre-existing embeddings store so a re-run can be shown to overwrite it."""
    with open(os.path.join(library, ".pixelkasten", "embeddings.paths.json"), "w") as f:
        json.dump(names, f)
    np.save(
        os.path.join(library, ".pixelkasten", "embeddings.npy"),
        np.full((len(names), 768), 0.5, dtype=np.float32),
    )


@pytest.fixture
def fake_clip():
    """Neutralize CLIP so a test can exercise the pipeline without loading the
    real model. Yields the embed_images mock for tests that assert on it or
    want to override its behavior (e.g. simulate a forward-pass crash)."""
    with (
        patch("PIL.Image.open", return_value=object()),
        patch("pixelkasten.tools.clip.embed_images") as mock_embed,
    ):
        mock_embed.side_effect = lambda images: np.full((len(images), 768), 0.1, dtype=np.float32)
        yield mock_embed


class TestGeocodeStep:
    @patch("reverse_geocoder.search")
    def test_writes_location_for_records_with_geo(self, mock_rg, fake_clip, tmp_path):
        mock_rg.return_value = [{"name": "Berlin", "admin1": "Berlin", "cc": "DE"}]
        lib = make_library(tmp_path, {"a.jpg": {"latitude": 52.52, "longitude": 13.40}})

        enrich(EnrichOptions(library=lib, video_frames=5))

        # location: atomic fields straight from the reverse-geocode result
        assert _location(lib, "a.jpg") == ("Berlin", "Berlin", "DE")

    @patch("reverse_geocoder.search")
    def test_skips_records_without_geo(self, mock_rg, fake_clip, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}})

        enrich(EnrichOptions(library=lib, video_frames=5))

        # Nothing to geocode -> reverse_geocoder never called
        mock_rg.assert_not_called()

        # location remains absent
        assert _location(lib, "a.jpg") == (None, None, None)

    @patch("reverse_geocoder.search")
    def test_recomputes_location_even_when_already_set(self, mock_rg, fake_clip, tmp_path):
        mock_rg.return_value = [{"name": "Berlin", "admin1": "Berlin", "cc": "DE"}]
        stale = {"city": "Stale", "region": "X", "country": "X"}
        lib = make_library(tmp_path, {"a.jpg": {"latitude": 52.52, "longitude": 13.40, **stale}})

        enrich(EnrichOptions(library=lib, video_frames=5))

        # No resume: a record with geo is geocoded again, overwriting the stale value
        mock_rg.assert_called_once()
        assert _location(lib, "a.jpg") == ("Berlin", "Berlin", "DE")

    @patch("reverse_geocoder.search")
    def test_geocodes_all_records_in_one_search_call(self, mock_rg, fake_clip, tmp_path):
        # rg.search returns one hit per input coord, in order; here two distinct places.
        # Greenwich is on the prime meridian, so its longitude is a valid zero.
        mock_rg.return_value = [
            {"name": "Paris", "admin1": "IDF", "cc": "FR"},
            {"name": "Greenwich", "admin1": "England", "cc": "GB"},
        ]
        lib = make_library(
            tmp_path,
            {
                "a.jpg": {"latitude": 48.8584, "longitude": 2.2945},
                "b.jpg": {"latitude": 51.48, "longitude": 0.0},
            },
        )

        enrich(EnrichOptions(library=lib, video_frames=5))

        # All geo'd records are reverse-geocoded in a single batched call, in input order
        mock_rg.assert_called_once_with([(48.8584, 2.2945), (51.48, 0.0)], verbose=False)
        assert read_record(lib, "a.jpg")["city"] == "Paris"
        assert read_record(lib, "b.jpg")["city"] == "Greenwich"

    @patch("reverse_geocoder.search")
    def test_keeps_an_album_proposed_while_enrich_runs(self, mock_rg, fake_clip, tmp_path):
        mock_rg.return_value = [{"name": "Berlin", "admin1": "Berlin", "cc": "DE"}]
        lib = make_library(tmp_path, {"a.jpg": {"latitude": 52.52, "longitude": 13.40}})

        # A large library takes long to embed, so another command can change it meanwhile
        def propose_and_embed(images: list) -> np.ndarray:
            propose([os.path.join(lib, "a.jpg")], lib, ProposeOptions(album="Trip"))
            return np.full((len(images), 768), 0.1, dtype=np.float32)

        fake_clip.side_effect = propose_and_embed
        enrich(EnrichOptions(library=lib, video_frames=5))

        # The photo has its location, and it still has the album
        assert _location(lib, "a.jpg") == ("Berlin", "Berlin", "DE")
        assert read_record(lib, "a.jpg")["proposed_album"] == "Trip"


class TestEmbedStep:
    def test_writes_embeddings_npy_and_paths_json(self, fake_clip, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}, "b.jpg": {}})

        enrich(EnrichOptions(library=lib, video_frames=5))

        # CLIP invoked once for both images in a single batch
        assert fake_clip.call_count == 1
        matrix = np.load(os.path.join(lib, ".pixelkasten", "embeddings.npy"))
        assert matrix.shape == (2, 768)
        with open(os.path.join(lib, ".pixelkasten", "embeddings.paths.json")) as f:
            paths = json.load(f)
        assert set(paths) == {"a.jpg", "b.jpg"}

    def test_overwrites_existing_store_each_run(self, fake_clip, tmp_path):
        lib = make_library(tmp_path, {"a.jpg": {}})

        # A prior store exists; no-resume means this run rebuilds it from scratch.
        _write_store(lib, ["a.jpg", "stale.jpg"])

        enrich(EnrichOptions(library=lib, video_frames=5))

        # CLIP runs again (no skip), and the store reflects only this run's media
        assert fake_clip.call_count == 1
        with open(os.path.join(lib, ".pixelkasten", "embeddings.paths.json")) as f:
            paths = json.load(f)
        assert paths == ["a.jpg"]

    @patch("pixelkasten.tools.clip.embed_images")
    @patch("pixelkasten.tools.ffmpeg.capture_frames")
    def test_embeds_video_via_mean_of_frame_embeddings(self, mock_extract, mock_embed, tmp_path):
        mock_extract.return_value = [b"f1", b"f2", b"f3"]

        # Three frame embeddings; mean should be normalized to unit length.
        mock_embed.return_value = np.array(
            [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
            dtype=np.float32,
        )
        lib = make_library(tmp_path, {"v.mp4": {}})

        with patch("PIL.Image.open", return_value=object()):
            enrich(EnrichOptions(library=lib, video_frames=3))

        matrix = np.load(os.path.join(lib, ".pixelkasten", "embeddings.npy"))

        # One row written for the video
        assert matrix.shape == (1, 3)

        # The video's embedding is the L2-normalized mean of frame embeddings
        norm = np.linalg.norm(matrix[0])
        assert abs(norm - 1.0) < 1e-5

        # frame extraction was called with the configured frame count
        mock_extract.assert_called_once_with(os.path.join(lib, "v.mp4"), 3)

    def test_batch_clip_failure_is_fatal(self, fake_clip, tmp_path):
        # A hard CLIP failure aborts the run (fail fast), like a broken exiftool
        # aborts import — rather than silently marking everything failed.
        fake_clip.side_effect = RuntimeError("CLIP died")
        lib = make_library(tmp_path, {"a.jpg": {}})

        with pytest.raises(RuntimeError, match="CLIP died"):
            enrich(EnrichOptions(library=lib, video_frames=5))

        # The run aborts before emit, so no store is written
        assert not os.path.exists(os.path.join(lib, ".pixelkasten", "embeddings.npy"))

    @patch("pixelkasten.tools.clip.embed_images")
    def test_per_file_decode_failure_is_isolated(self, mock_embed, tmp_path):
        # One unreadable image is marked ERROR; the rest still embed and the run continues.
        mock_embed.side_effect = lambda imgs: np.full((len(imgs), 768), 0.1, dtype=np.float32)

        def fake_open(path):
            if path.endswith("bad.jpg"):
                raise OSError("cannot identify image file")
            return object()

        lib = make_library(tmp_path, {"good.jpg": {}, "bad.jpg": {}})

        with patch("PIL.Image.open", side_effect=fake_open):
            summary = enrich(EnrichOptions(library=lib, video_frames=5))

        statuses = {os.path.basename(e.media): e.embed.status for e in summary.entries if e.embed}

        # the corrupt file is isolated as ERROR; the good one is embedded
        assert statuses == {"bad.jpg": Status.ERROR, "good.jpg": Status.PROCESSED}

        # only the good file lands in the store
        with open(os.path.join(lib, ".pixelkasten", "embeddings.paths.json")) as f:
            assert json.load(f) == ["good.jpg"]


class TestEnrichValidation:
    def test_rejects_missing_library(self, tmp_path):
        missing = tmp_path / "missing-library"

        with pytest.raises(FileNotFoundError, match="Working library records not found"):
            enrich(EnrichOptions(library=str(missing), video_frames=5))

    def test_rejects_non_working_library(self, tmp_path):
        bare = tmp_path / "not-a-library"
        bare.mkdir()

        with pytest.raises(FileNotFoundError, match="Working library records not found"):
            enrich(EnrichOptions(library=str(bare), video_frames=5))


class TestEnrich:
    """Verifies the `Enrich` state returned by enrich() reflects what changed."""

    @patch("reverse_geocoder.search")
    def test_state_reflects_what_was_written(self, mock_rg, fake_clip, tmp_path):
        mock_rg.return_value = [{"name": "Berlin", "admin1": "Berlin", "cc": "DE"}]
        lib = make_library(tmp_path, {"a.jpg": {"latitude": 52.52, "longitude": 13.40}})

        summary = enrich(EnrichOptions(library=lib, video_frames=5))

        # One paired entry, geocoded and embedded
        assert len(summary.entries) == 1
        entry = summary.entries[0]
        assert entry.location is not None
        assert entry.embed is not None
        assert entry.embed.status == Status.PROCESSED

        # No leftover files on either side
        assert summary.unmatched_media == []
        assert summary.unmatched_records == []
        assert summary.unsupported_media == []

    @patch("reverse_geocoder.search")
    def test_reports_unsupported_top_level_files(self, mock_rg, tmp_path):
        lib = make_library(tmp_path, {})
        (tmp_path / "lib" / "notes.txt").write_bytes(b"not-media")

        summary = enrich(EnrichOptions(library=lib, video_frames=5))

        # Verify unsupported top-level files are captured for reporting
        assert [os.path.basename(p) for p in summary.unsupported_media] == ["notes.txt"]

        # No records with geo -> geocoder is not called
        mock_rg.assert_not_called()

    @patch("reverse_geocoder.search")
    def test_reports_supported_media_without_record(self, mock_rg, tmp_path):
        lib = make_library(tmp_path, {})
        (tmp_path / "lib" / "orphan.jpg").write_bytes(b"image-bytes")

        summary = enrich(EnrichOptions(library=lib, video_frames=5))

        # Verify supported media without a record is captured for reporting
        assert [os.path.basename(p) for p in summary.unmatched_media] == ["orphan.jpg"]

        # No paired entries -> geocoder is not called
        mock_rg.assert_not_called()

    @patch("reverse_geocoder.search")
    def test_reports_records_without_matching_media(self, mock_rg, tmp_path):
        # Record exists but its media file was deleted from the library root.
        lib = make_library(tmp_path, {"ghost.jpg": {}})
        (tmp_path / "lib" / "ghost.jpg").unlink()

        summary = enrich(EnrichOptions(library=lib, video_frames=5))

        # Verify the unmatched record is captured for reporting
        assert [r.name for r in summary.unmatched_records] == ["ghost.jpg"]

        # No paired entries -> geocoder is not called
        mock_rg.assert_not_called()

    @patch("reverse_geocoder.search")
    def test_rerun_redoes_all_work(self, mock_rg, fake_clip, tmp_path):
        mock_rg.return_value = [{"name": "Berlin", "admin1": "Berlin", "cc": "DE"}]
        lib = make_library(tmp_path, {"a.jpg": {"latitude": 52.52, "longitude": 13.40}})

        enrich(EnrichOptions(library=lib, video_frames=5))
        summary = enrich(EnrichOptions(library=lib, video_frames=5))

        # No resume: the second run geocodes and embeds the same file again
        assert mock_rg.call_count == 2
        assert fake_clip.call_count == 2
        entry = summary.entries[0]
        assert entry.location is not None
        assert entry.embed is not None
        assert entry.embed.status == Status.PROCESSED


class TestDryRun:
    @patch("reverse_geocoder.search")
    def test_populates_state_without_touching_disk(self, mock_rg, fake_clip, tmp_path):
        mock_rg.return_value = [{"name": "Berlin", "admin1": "Berlin", "cc": "DE"}]
        lib = make_library(tmp_path, {"a.jpg": {"latitude": 52.52, "longitude": 13.40}})

        summary = enrich(EnrichOptions(library=lib, video_frames=5, dry_run=True))

        # The work is computed and staged on the entry...
        entry = summary.entries[0]
        assert entry.location is not None
        assert entry.embed is not None
        assert entry.embed.status == Status.PROCESSED
        assert entry.embed.embedding is not None
        assert entry.embed.embedding.shape == (768,)

        # ...but emit never ran: the record has no location and no store exists
        assert _location(lib, "a.jpg") == (None, None, None)
        assert not os.path.exists(os.path.join(lib, ".pixelkasten", "embeddings.npy"))
        assert not os.path.exists(os.path.join(lib, ".pixelkasten", "embeddings.paths.json"))
