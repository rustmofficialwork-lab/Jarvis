"""Tests for persistent resumable download with auto-retry and compact cyan HUD."""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import bootstrap_launcher
from core.hud import STATE_COLORS


class _FakeResp(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200, content_length: int | None = None):
        super().__init__(data)
        self.status = status
        cl = len(data) if content_length is None else content_length
        self.headers = {"Content-Length": str(cl)}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestResumableDownloadAndHUD(unittest.TestCase):
    def test_download_skips_when_already_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "python-3.11.9-amd64.exe"
            dest.write_bytes(b"x" * (11 * 1024 * 1024))
            with patch("urllib.request.urlopen") as mock_open:
                bootstrap_launcher.download("https://example.com/py.exe", dest)
                mock_open.assert_not_called()

    def test_download_retries_and_resumes_from_partial(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "python.exe"
            part = dest.with_suffix(".exe.part")
            part.write_bytes(b"hello ")

            def fake_open(req, timeout=90):
                # First retry fails, second succeeds with 206 resume
                if fake_open.calls == 0:
                    fake_open.calls += 1
                    raise TimeoutError("simulated timeout")
                fake_open.calls += 1
                self.assertEqual(req.get_header("Range"), "bytes=6-")
                return _FakeResp(b"world!", status=206)

            fake_open.calls = 0
            with patch("urllib.request.urlopen", side_effect=fake_open):
                with patch("bootstrap_launcher.time.sleep"):
                    bootstrap_launcher.download("https://example.com/py.exe", dest, max_retries=3)

            self.assertEqual(dest.read_bytes(), b"hello world!")
            self.assertFalse(part.exists())

    def test_hud_thinking_is_cyan_not_purple(self) -> None:
        outer, _inner, _accent = STATE_COLORS["THINKING"]
        self.assertEqual(outer, "#00e5ff")


if __name__ == "__main__":
    unittest.main()
