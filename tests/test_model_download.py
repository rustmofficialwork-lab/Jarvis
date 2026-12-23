import ast
import io
import sys
import types
import os
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "ensure_models.py").read_text(encoding="utf-8"))
FUNCTIONS = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name in {"_valid_file", "_download"}
]
MODULE = ast.Module(body=FUNCTIONS, type_ignores=[])


class FakeResponse:
    def __init__(self, payload):
        self.stream = io.BytesIO(payload)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        return self.stream.read(size)


class ModelDownloadTests(unittest.TestCase):
    def _namespace(self):
        namespace = {"os": os, "urllib": urllib, "RuntimeError": RuntimeError}
        exec(compile(MODULE, str(ROOT / "ensure_models.py"), "exec"), namespace)
        return namespace

    def test_wakeword_setup_downloads_missing_assets_before_loading(self):
        tree = ast.parse((ROOT / "ensure_models.py").read_text(encoding="utf-8"))
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_prepare_wakeword_model"
        )
        module = ast.Module(body=[function], type_ignores=[])
        calls = []
        utils = types.ModuleType("openwakeword.utils")
        utils.download_models = lambda names: calls.append(("download", names))
        model = types.ModuleType("openwakeword.model")
        model.Model = lambda **kwargs: calls.append(("load", kwargs))
        package = types.ModuleType("openwakeword")
        package.__path__ = []
        namespace = {}
        exec(compile(module, str(ROOT / "ensure_models.py"), "exec"), namespace)
        with patch.dict(sys.modules, {
            "openwakeword": package,
            "openwakeword.utils": utils,
            "openwakeword.model": model,
        }):
            namespace["_prepare_wakeword_model"]()
        self.assertEqual(calls[0], ("download", ["hey_jarvis"]))
        self.assertEqual(calls[1][0], "load")
        self.assertEqual(calls[1][1]["wakeword_models"], ["hey_jarvis"])
        self.assertEqual(calls[1][1]["inference_framework"], "onnx")

    def test_download_replaces_destination_only_after_valid_file(self):
        namespace = self._namespace()
        with tempfile.TemporaryDirectory() as root:
            destination = os.path.join(root, "model.bin")
            with open(destination, "wb") as handle:
                handle.write(b"old")
            payload = b"new-model-data"
            with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
                namespace["_download"]("https://example.invalid/model", destination, len(payload))
            with open(destination, "rb") as handle:
                self.assertEqual(handle.read(), payload)
            self.assertFalse(os.path.exists(destination + ".part"))

    def test_incomplete_download_preserves_previous_file_and_cleans_partial(self):
        namespace = self._namespace()
        with tempfile.TemporaryDirectory() as root:
            destination = os.path.join(root, "model.bin")
            with open(destination, "wb") as handle:
                handle.write(b"known-good")
            with patch("urllib.request.urlopen", return_value=FakeResponse(b"short")):
                with self.assertRaises(RuntimeError):
                    namespace["_download"]("https://example.invalid/model", destination, 100)
            with open(destination, "rb") as handle:
                self.assertEqual(handle.read(), b"known-good")
            self.assertFalse(os.path.exists(destination + ".part"))


if __name__ == "__main__":
    unittest.main()
