"""
End-to-end integration test for the agent-driven flow:
    init  →  enrich (mocked CLIP)  →  propose  →  apply --to

Mocks CLIP embedding and the reverse_geocoder so the test stays offline.
The propose step is what an agent would call; we just invoke the tool
directly.
"""

import json
import os
import shutil
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from helpers import make_options, noop_progress
from pixelkasten.configuration import ExportOptions, EnrichOptions, ProposeOptions
from pixelkasten.commands.ingest import ingest
from pixelkasten.commands.enrich import enrich
from pixelkasten.commands.export import export as run_export
from pixelkasten.tools.exiftool import check_exiftool
from pixelkasten.commands.propose import propose

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "media"


try:
    check_exiftool()
    _has_exiftool = True
except RuntimeError:
    _has_exiftool = False

pytestmark = pytest.mark.skipif(not _has_exiftool, reason="exiftool not installed")


def _build_takeout_source(source: Path) -> None:
    """A minimal Takeout source: one album-bound photo and one loose."""
    folder = source / "Photos from 2024"
    folder.mkdir(parents=True)
    shutil.copy2(FIXTURES_DIR / "with-datetime-and-gps.jpg", folder / "IMG_001.jpg")
    sidecar = {
        "title": "IMG_001.jpg",
        "description": "",
        "photoTakenTime": {"timestamp": "1719935787"},  # 2024-07-02 15:56:27
        "geoData": {
            "latitude": 48.86,
            "longitude": 2.29,
            "altitude": 35,
            "latitudeSpan": 0.0,
            "longitudeSpan": 0.0,
        },
        "geoDataExif": {
            "latitude": 48.86,
            "longitude": 2.29,
            "altitude": 35,
            "latitudeSpan": 0.0,
            "longitudeSpan": 0.0,
        },
    }
    (folder / "IMG_001.jpg.supplemental-metadata.json").write_text(json.dumps(sidecar))


def _media_basename(lib: Path) -> str:
    """Return the GUID-named media file emitted by init (skips report.csv etc.)."""
    media_exts = {".jpg", ".jpeg", ".heic", ".png", ".mp4", ".mov", ".mp"}
    return next(
        f
        for f in os.listdir(lib)
        if not f.startswith(".") and os.path.splitext(f)[1].lower() in media_exts
    )


def _listing(root: str) -> list[str]:
    out: list[str] = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            out.append(os.path.relpath(os.path.join(dirpath, f), root))
    return sorted(out)


def _import_archive(source: Path, lib: Path) -> dict[str, str]:
    """Import ``source`` into ``lib``; map each source filename to its library copy."""
    state = ingest(
        make_options(source=str(source), destination=str(lib), mode="archive"),
        progress=noop_progress,
    )
    return {
        # source filename -> library copy
        os.path.basename(e.media_path): e.apply.target_path
        for e in state.manifest
        if e.apply is not None and e.apply.target_path is not None
    }


class TestAgentWorkflow:
    @patch("reverse_geocoder.search")
    @patch("pixelkasten.tools.clip.embed_images")
    def test_init_enrich_propose_apply_writes_proposed_album(self, mock_embed, mock_rg, tmp_path):
        source = tmp_path / "source"
        lib = tmp_path / "lib"
        export = tmp_path / "export"
        source.mkdir()
        lib.mkdir()
        _build_takeout_source(source)

        # 1. init -> working library
        ingest(
            make_options(source=str(source), destination=str(lib)),
            progress=noop_progress,
        )
        media_name = _media_basename(lib)

        # 2. enrich -> geocode + embed (mocked)
        mock_rg.return_value = [{"name": "Paris", "admin1": "IDF", "cc": "FR"}]
        mock_embed.return_value = np.full((1, 768), 0.1, dtype=np.float32)
        with patch("PIL.Image.open") as mock_open:
            mock_open.return_value = object()
            enrich(EnrichOptions(library=str(lib), video_frames=5))

        # Geocode result is now persisted in the sidecar
        sidecar_path = lib / ".pixelkasten" / f"{media_name}.pk.json"
        with open(sidecar_path) as f:
            sidecar = json.load(f)
        assert sidecar["location"] == {"city": "Paris", "region": "IDF", "country": "FR"}

        # 3. propose -> agent's decision recorded
        propose([str(lib / media_name)], str(lib), ProposeOptions(album="Paris weekend"))
        with open(sidecar_path) as f:
            sidecar = json.load(f)
        assert sidecar["proposed_album"] == "Paris weekend"

        # 4. apply -> proposed_album drives the export folder
        run_export(str(lib), str(export), ExportOptions())

        files = []
        for dirpath, _dirs, fns in os.walk(str(export)):
            for f in fns:
                files.append(os.path.relpath(os.path.join(dirpath, f), str(export)))

        # File lands in the proposed album folder, prefixed with its date
        expected = os.path.join("2024", "20240702-Paris weekend", "20240702-155627.jpg")
        assert expected in files

    def test_two_holidays_in_one_flat_folder_become_two_albums(self, tmp_path):
        source = tmp_path / "source"
        lib = tmp_path / "lib"
        export = tmp_path / "export"
        source.mkdir()

        # All photos are in one folder, so only the agent can tell the holidays apart
        shutil.copy2(FIXTURES_DIR / "2025-12-24.jpg", source / "a.jpg")
        shutil.copy2(FIXTURES_DIR / "2026-01-02.jpg", source / "b.jpg")
        shutil.copy2(FIXTURES_DIR / "2026-12-24.jpg", source / "c.jpg")
        media = _import_archive(source, lib)

        propose([media["a.jpg"], media["b.jpg"]], str(lib), ProposeOptions(album="Christmas"))

        # The name is taken now, so the agent sees that album and must choose
        with pytest.raises(ValueError, match="2025-12-24 18:00:00 to 2026-01-02 12:00:00"):
            propose([media["c.jpg"]], str(lib), ProposeOptions(album="Christmas"))
        propose([media["c.jpg"]], str(lib), ProposeOptions(album="Christmas", new=True))

        run_export(str(lib), str(export), ExportOptions())

        # Each holiday has its own folder, and the January photo stays with its holiday
        assert _listing(str(export)) == [
            os.path.join("2025", "20251224-Christmas", "20251224-180000.jpg"),
            os.path.join("2025", "20251224-Christmas", "20260102-120000.jpg"),
            os.path.join("2026", "20261224-Christmas", "20261224-180000.jpg"),
        ]

    def test_loose_photo_joins_an_imported_album(self, tmp_path):
        source = tmp_path / "source"
        lib = tmp_path / "lib"
        export = tmp_path / "export"
        (source / "Christmas").mkdir(parents=True)

        shutil.copy2(FIXTURES_DIR / "2025-12-24.jpg", source / "Christmas" / "a.jpg")
        shutil.copy2(FIXTURES_DIR / "2026-01-02.jpg", source / "loose.jpg")
        media = _import_archive(source, lib)

        # The agent reads the album ID from a photo that is already in the album
        with open(lib / ".pixelkasten" / f"{os.path.basename(media['a.jpg'])}.pk.json") as f:
            album_id = json.load(f)["album_id"]
        propose([media["loose.jpg"]], str(lib), ProposeOptions(album_id=album_id))

        run_export(str(lib), str(export), ExportOptions())

        # Both photos share the folder of the imported album
        assert _listing(str(export)) == [
            os.path.join("2025", "20251224-Christmas", "20251224-180000.jpg"),
            os.path.join("2025", "20251224-Christmas", "20260102-120000.jpg"),
        ]
