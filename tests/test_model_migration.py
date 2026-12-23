import os
import tempfile
import unittest
from pathlib import Path

import ensure_models


class LegacyModelCleanupTests(unittest.TestCase):
    def test_cleanup_removes_only_previous_managed_qwen_files(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            models = base / "models"
            models.mkdir()
            legacy_paths = [
                models / "qwen2.5-1.5b-instruct.gguf",
                models / "qwen2.5-1.5b-instruct-q4_k_m.gguf",
                base / "qwen2.5-1.5b-instruct.gguf",
            ]
            unrelated = models / "user-custom-model.gguf"
            for path in legacy_paths + [unrelated]:
                path.write_bytes(b"test")

            old_base, old_models = ensure_models.BASE_DIR, ensure_models.MODELS_DIR
            try:
                ensure_models.BASE_DIR = str(base)
                ensure_models.MODELS_DIR = str(models)
                ensure_models._remove_legacy_qwen_model()
            finally:
                ensure_models.BASE_DIR, ensure_models.MODELS_DIR = old_base, old_models

            self.assertTrue(all(not path.exists() for path in legacy_paths))
            self.assertTrue(unrelated.exists())

    def test_only_qwen_05b_is_a_required_language_model(self):
        language_models = [
            name for name in ensure_models.REQUIRED_MODELS
            if name.lower().endswith(".gguf")
        ]
        self.assertEqual(language_models, ["qwen2.5-0.5b-instruct.gguf"])


if __name__ == "__main__":
    unittest.main()
