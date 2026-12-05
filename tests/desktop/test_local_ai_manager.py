import io
import json
import unittest

import local_ai_manager as manager


class FakeResponse:
    def __init__(self, body):
        self.body = body
    def __enter__(self):
        return self
    def __exit__(self, *_args):
        return False
    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]
    def __iter__(self):
        return iter(self.body.splitlines(keepends=True))


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
    def open(self, request, timeout=None):
        self.requests.append((request, timeout))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class ModelCatalogueTests(unittest.TestCase):
    def test_catalog_contains_only_the_three_approved_models(self):
        self.assertEqual(
            set(manager.MODEL_CATALOG),
            {"qwen3.5:2b", "gemma4:e2b", "ministral-3:3b"},
        )
        self.assertEqual(manager.DEFAULT_MODEL, "qwen3.5:2b")
        self.assertTrue(manager.MODEL_CATALOG[manager.DEFAULT_MODEL]["recommended"])

    def test_selected_model_rejects_untrusted_or_retired_setting(self):
        self.assertEqual(manager.selected_model({"ai_model": "qwen3.5:2b"}), "qwen3.5:2b")
        self.assertEqual(manager.selected_model({"ai_model": "gemma4:e2b"}), "gemma4:e2b")
        self.assertEqual(manager.selected_model({"ai_model": "llama3.2:3b"}), manager.DEFAULT_MODEL)
        self.assertEqual(manager.selected_model({"ai_model": "arbitrary:latest"}), manager.DEFAULT_MODEL)
        self.assertEqual(manager.selected_model(None), manager.DEFAULT_MODEL)

    def test_installed_models_reads_only_local_ollama_tags(self):
        body = json.dumps({"models": [{"name": "qwen3.5:2b"}, {"name": "gemma4:e2b"}]}).encode()
        opener = FakeOpener([FakeResponse(body)])
        self.assertEqual(manager.installed_models(opener=opener), {"qwen3.5:2b", "gemma4:e2b"})
        request, _timeout = opener.requests[0]
        self.assertEqual(request.full_url, manager.OLLAMA_BASE + "/api/tags")

    def test_pull_rejects_model_outside_allowlist(self):
        with self.assertRaises(ValueError):
            manager.pull_model("unknown-model:7b", opener=FakeOpener([]))

    def test_pull_verifies_model_is_registered_after_download(self):
        progress = b'{"status":"pulling","completed":100,"total":100}\n{"status":"success"}\n'
        tags = json.dumps({"models": [{"name": "ministral-3:3b"}]}).encode()
        opener = FakeOpener([FakeResponse(progress), FakeResponse(tags)])
        seen = []
        manager.pull_model("ministral-3:3b", progress=seen.append, opener=opener)
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(opener.requests), 2)

    def test_verify_model_requires_nonempty_local_inference_and_disables_thinking(self):
        body = json.dumps({"message": {"content": "JARVIS READY"}}).encode()
        opener = FakeOpener([FakeResponse(body)])
        self.assertEqual(manager.verify_model("qwen3.5:2b", opener=opener), "JARVIS READY")
        request, _timeout = opener.requests[0]
        payload = json.loads(request.data.decode())
        self.assertEqual(payload["model"], "qwen3.5:2b")
        self.assertIs(payload["think"], False)
        self.assertEqual(payload["options"]["num_predict"], 64)
        self.assertEqual(request.full_url, manager.OLLAMA_BASE + "/api/chat")

    def test_verify_model_rejects_empty_output(self):
        body = json.dumps({"message": {"content": "  "}}).encode()
        with self.assertRaises(RuntimeError):
            manager.verify_model("gemma4:e2b", opener=FakeOpener([FakeResponse(body)]))

    def test_remove_retired_models_deletes_only_known_legacy_tags(self):
        before = json.dumps({"models": [
            {"name": "qwen3.5:2b"}, {"name": "qwen3.5:4b"},
            {"name": "qwen3:4b"}, {"name": "llama3.2:3b"},
            {"name": "gemma3:1b"}, {"name": "custom-user-model:latest"},
        ]}).encode()
        # Ollama DELETE /api/delete succeeds with HTTP 200 and an empty body.
        success = b""
        after = json.dumps({"models": [
            {"name": "qwen3.5:2b"}, {"name": "custom-user-model:latest"},
        ]}).encode()
        opener = FakeOpener([
            FakeResponse(before), FakeResponse(success), FakeResponse(success),
            FakeResponse(success), FakeResponse(success), FakeResponse(after),
        ])
        self.assertEqual(
            manager.remove_retired_models(opener=opener),
            ["gemma3:1b", "llama3.2:3b", "qwen3.5:4b", "qwen3:4b"],
        )
        deleted = [
            json.loads(request.data.decode())["name"]
            for request, _timeout in opener.requests if request.get_method() == "DELETE"
        ]
        self.assertEqual(deleted, ["gemma3:1b", "llama3.2:3b", "qwen3.5:4b", "qwen3:4b"])

    def test_remove_retired_models_does_not_touch_unrelated_models(self):
        body = json.dumps({"models": [{"name": "qwen3.5:2b"}, {"name": "my-own-model:latest"}]}).encode()
        opener = FakeOpener([FakeResponse(body), FakeResponse(body)])
        self.assertEqual(manager.remove_retired_models(opener=opener), [])
        self.assertTrue(all(request.get_method() != "DELETE" for request, _timeout in opener.requests))


if __name__ == "__main__":
    unittest.main()
