"""Tests for tools/caption.py — VLM captioning of one asset."""

import os
from unittest.mock import patch

from PIL import Image

from helpers import make_library, read_record
from pixelkasten.commands.caption import caption
from pixelkasten.commands.propose import propose
from pixelkasten.configuration import ProposeOptions

TEST_MODEL = "gemma4:e4b"
TEST_VIDEO_FRAMES = 5


def _run_caption(path: str, **overrides):
    kwargs = {"model": TEST_MODEL, "video_frames": TEST_VIDEO_FRAMES, **overrides}
    return caption(path, **kwargs)


def _make_image_library(tmp_path, **record) -> str:
    """Make a library with one photo that PIL can open."""
    lib = make_library(tmp_path, {"photo.jpg": record})
    Image.new("RGB", (32, 32), color="red").save(os.path.join(lib, "photo.jpg"))
    return lib


class TestCaptionImage:
    @patch("pixelkasten.tools.ollama.chat")
    def test_runs_ollama_and_writes_caption_to_sidecar(self, mock_chat, tmp_path):
        mock_chat.return_value = "A red square."
        lib = _make_image_library(tmp_path)

        result = _run_caption(os.path.join(lib, "photo.jpg"))

        # Returns the caption string
        assert result == "A red square."

        # Record now contains the caption
        assert read_record(lib, "photo.jpg")["caption"] == "A red square."

        # Ollama was called exactly once with the configured model
        assert mock_chat.call_count == 1
        called_args = mock_chat.call_args
        assert called_args[0][0] == TEST_MODEL

        # Image bytes were passed
        assert isinstance(called_args[1]["images"][0], bytes)

    @patch("pixelkasten.tools.ollama.chat")
    def test_returns_cached_caption_without_calling_model(self, mock_chat, tmp_path):
        lib = _make_image_library(tmp_path, caption="Already captioned.")

        result = _run_caption(os.path.join(lib, "photo.jpg"))

        # Cached caption returned; model not invoked
        assert result == "Already captioned."
        mock_chat.assert_not_called()

    @patch("pixelkasten.tools.ollama.chat")
    def test_force_recaptions_even_when_present(self, mock_chat, tmp_path):
        mock_chat.return_value = "Fresh caption."
        lib = _make_image_library(tmp_path, caption="Stale.")

        result = _run_caption(os.path.join(lib, "photo.jpg"), force=True)

        # Caption is regenerated and overwrites the cached value
        assert result == "Fresh caption."
        assert read_record(lib, "photo.jpg")["caption"] == "Fresh caption."

    @patch("pixelkasten.tools.ollama.chat")
    def test_returns_none_and_leaves_sidecar_when_ollama_fails(self, mock_chat, tmp_path, capsys):
        mock_chat.side_effect = RuntimeError("ollama not running")
        lib = _make_image_library(tmp_path)

        result = _run_caption(os.path.join(lib, "photo.jpg"))

        # Failure surfaces via None return and a stderr message
        assert result is None
        assert "failed for" in capsys.readouterr().err

        # Record is untouched: no caption written
        assert read_record(lib, "photo.jpg")["caption"] is None

    @patch("pixelkasten.tools.ollama.chat")
    def test_returns_none_when_model_returns_empty(self, mock_chat, tmp_path, capsys):
        mock_chat.return_value = None
        lib = _make_image_library(tmp_path)

        result = _run_caption(os.path.join(lib, "photo.jpg"))

        # Empty model output is treated as failure
        assert result is None
        assert "empty caption" in capsys.readouterr().err

    @patch("pixelkasten.tools.ollama.chat")
    def test_keeps_an_album_proposed_while_the_model_runs(self, mock_chat, tmp_path):
        lib = _make_image_library(tmp_path)
        photo = os.path.join(lib, "photo.jpg")

        # The model needs several seconds, so another command can change the record meanwhile
        def propose_and_answer(*args, **kwargs) -> str:
            propose([photo], lib, ProposeOptions(album="Trip"))
            return "A red square."

        mock_chat.side_effect = propose_and_answer
        _run_caption(photo)

        # The record has the new caption, and it still has the album
        assert read_record(lib, "photo.jpg")["caption"] == "A red square."
        assert read_record(lib, "photo.jpg")["proposed_album"] == "Trip"


class TestCaptionVideo:
    @patch("pixelkasten.tools.ollama.chat")
    @patch("pixelkasten.tools.ffmpeg.capture_frames")
    def test_extracts_frames_and_passes_them_to_ollama(self, mock_extract, mock_chat, tmp_path):
        # Build two real JPEG frames so PIL can open them
        frame_buf = []
        for _ in range(2):
            img = Image.new("RGB", (16, 16), color="blue")
            import io as _io

            b = _io.BytesIO()
            img.save(b, format="JPEG")
            frame_buf.append(b.getvalue())
        mock_extract.return_value = frame_buf
        mock_chat.return_value = "A short blue clip."
        lib = make_library(tmp_path, {"clip.mp4": {}})

        result = _run_caption(os.path.join(lib, "clip.mp4"), video_frames=2)

        # Caption recorded on the sidecar
        assert result == "A short blue clip."
        assert read_record(lib, "clip.mp4")["caption"] == "A short blue clip."

        # ffmpeg was asked for exactly the configured frame count
        mock_extract.assert_called_once_with(os.path.join(lib, "clip.mp4"), 2)

        # All extracted frames are forwarded to the VLM
        passed_images = mock_chat.call_args[1]["images"]
        assert len(passed_images) == 2

    @patch("pixelkasten.tools.ffmpeg.capture_frames")
    def test_returns_none_when_frame_extraction_fails(self, mock_extract, tmp_path, capsys):
        mock_extract.side_effect = RuntimeError("ffmpeg crashed")
        lib = make_library(tmp_path, {"clip.mov": {}})

        result = _run_caption(os.path.join(lib, "clip.mov"))

        # Failure surfaces; sidecar untouched
        assert result is None
        assert "failed for" in capsys.readouterr().err
        assert read_record(lib, "clip.mov")["caption"] is None


class TestCaptionValidation:
    @patch("pixelkasten.tools.ollama.chat")
    def test_raises_when_no_record(self, mock_chat, tmp_path):
        lib = _make_image_library(tmp_path)
        other = os.path.join(lib, "other.jpg")
        Image.new("RGB", (16, 16)).save(other)

        # No record -> caption raises rather than silently no-op'ing
        import pytest as _pytest

        with _pytest.raises(RuntimeError, match="No record"):
            _run_caption(other)

    @patch("pixelkasten.tools.ollama.chat")
    def test_returns_none_for_unsupported_extension(self, mock_chat, tmp_path, capsys):
        lib = make_library(tmp_path, {"raw.dng": {}})

        result = _run_caption(os.path.join(lib, "raw.dng"))

        # Unsupported extension surfaces as caption failure (no crash)
        assert result is None
        assert "failed for" in capsys.readouterr().err
