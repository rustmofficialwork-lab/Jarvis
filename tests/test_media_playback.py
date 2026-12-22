import ast
import glob
import os
import re
import subprocess
import unittest
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "brain.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTION = next(node for node in TREE.body if isinstance(node, ast.FunctionDef)
                and node.name == "_v2_play_media")
MODULE = ast.Module(body=[FUNCTION], type_ignores=[])


class MediaPlaybackTests(unittest.TestCase):
    def _player(self, os_module=None, files=None, browser=None, urlopen=None):
        os_module = os_module or Mock()
        os_module.path = Mock()
        os_module.path.expanduser.side_effect = lambda value: value
        os_module.path.isdir.return_value = True
        os_module.path.basename.side_effect = os.path.basename
        glob_module = Mock()
        glob_module.glob.side_effect = lambda pattern: list(files or [])
        browser = browser or Mock(return_value=True)
        url_module = Mock()
        url_module.Request.side_effect = urllib.request.Request
        url_module.urlopen.side_effect = urlopen or OSError("offline")
        namespace = {
            "_v2_re": re,
            "_v2_uparse": urllib.parse,
            "_v2_ureq": url_module,
            "_v2_wb": browser,
            "_v2_os": os_module,
            "_v2_glob": glob_module,
        }
        exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
        return namespace["_v2_play_media"], os_module, browser

    def test_local_request_does_not_play_an_unrelated_first_file(self):
        os_module = Mock()
        player, os_module, _ = self._player(
            os_module=os_module,
            files=[r"C:\\Users\\Test\\Music\\random-song.mp3"],
        )
        reply = player("offline jazz")
        self.assertIn("couldn't find a local audio file", reply)
        os_module.startfile.assert_not_called()

    def test_matching_local_file_is_opened(self):
        os_module = Mock()
        path = r"C:\\Users\\Test\\Music\\jazz-night.mp3"
        player, os_module, _ = self._player(os_module=os_module, files=[path])
        reply = player("offline jazz")
        self.assertIn("jazz-night.mp3", reply)
        os_module.startfile.assert_called_once_with(path)

    def test_failed_youtube_lookup_does_not_claim_playback(self):
        player, _, browser = self._player()
        reply = player("some rare song")
        self.assertIn("playback was not verified", reply)
        browser.open.assert_called_once()


if __name__ == "__main__":
    unittest.main()
