import tempfile
import unittest
from pathlib import Path

from brain_engine import (
    BrainEngine,
    create_task_plan,
    diagnose_failure,
    evaluate_task,
)
from memory_store import MemoryStore


class BrainEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.temp.name) / "memory.sqlite3")
        self.engine = BrainEngine(self.store)

    def tearDown(self):
        self.temp.cleanup()

    def test_selected_model_connects_to_brain_and_tracks_real_inference(self):
        calls = []
        def local_model(messages, options):
            calls.append((messages, options))
            return "JARVIS ready"

        self.engine.connect_model("qwen3.5:2b", local_model)
        self.assertEqual(self.engine.model_connection["status"], "configured")
        reply = self.engine.generate_model_reply([{"role": "user", "content": "hello"}], {"num_ctx": 1024})
        self.assertEqual(reply, "JARVIS ready")
        self.assertEqual(self.engine.model_connection["model"], "qwen3.5:2b")
        self.assertEqual(self.engine.model_connection["status"], "connected")
        self.assertEqual(len(calls), 1)

    def test_model_disconnect_is_reported_and_can_reconnect(self):
        def broken_model(messages, options):
            raise RuntimeError("Ollama connection refused")

        self.engine.connect_model("qwen3.5:2b", broken_model)
        with self.assertRaisesRegex(RuntimeError, "connection refused"):
            self.engine.generate_model_reply([], {})
        self.assertEqual(self.engine.model_connection["status"], "disconnected")
        self.assertIn("connection refused", self.engine.model_connection["error"])

        self.engine.connect_model("gemma4:e2b", lambda messages, options: "recovered")
        self.assertEqual(self.engine.generate_model_reply([], {}), "recovered")
        self.assertEqual(self.engine.model_connection["model"], "gemma4:e2b")
        self.assertEqual(self.engine.model_connection["status"], "connected")

    def test_model_connection_requires_valid_adapter(self):
        with self.assertRaises(ValueError):
            self.engine.connect_model("", lambda messages, options: "no")
        with self.assertRaises(ValueError):
            self.engine.connect_model("qwen3.5:2b", None)

    def test_plan_is_bounded_and_deduplicated(self):
        plan = create_task_plan("Prepare report", ["Collect data", "Write report", "Collect data"])
        self.assertEqual(plan.steps, ("Collect data", "Write report"))
        with self.assertRaises(ValueError):
            create_task_plan("Prepare report", [f"step {index}" for index in range(9)])

    def test_evaluation_never_marks_missing_steps_complete(self):
        plan = create_task_plan("Install app", ["Check requirements", "Install", "Verify launch"])
        result = evaluate_task(plan, ["Check requirements", "invented step"], ["Installer failed"])
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.completed, ("Check requirements",))
        self.assertEqual(result.remaining, ("Install", "Verify launch"))

    def test_evaluation_requires_evidence_for_completion(self):
        plan = create_task_plan("Run checks", ["Backend checks", "Windows checks"])
        self.assertEqual(evaluate_task(plan, []).status, "not_started")
        self.assertEqual(evaluate_task(plan, plan.steps).status, "completed")

    def test_diagnostics_classify_common_failures(self):
        self.assertEqual(diagnose_failure("connection timed out").category, "connectivity")
        self.assertEqual(diagnose_failure("unexpected HTTP 401 response").category, "authentication")
        self.assertEqual(diagnose_failure("unexpected HTTP 429 response").category, "service_busy")
        self.assertEqual(diagnose_failure("Ollama model runner has unexpectedly stopped: out of memory").category, "model_runtime")
        self.assertEqual(diagnose_failure("HTTP 503 service unavailable").category, "service_unavailable")
        self.assertEqual(diagnose_failure("Ollama model not found").category, "offline_model")
        self.assertEqual(diagnose_failure("permission denied").category, "permission")
        self.assertEqual(diagnose_failure("unexpected exception").category, "unknown")

    def test_local_memory_context_respects_privacy_switch(self):
        self.store.add("Prefers concise Hinglish replies", "preference")
        self.assertEqual(self.engine.context_for("Hinglish", enabled=False), [])
        self.assertTrue(self.engine.context_for("Hinglish", enabled=True))

    def test_engine_ranks_relevant_memories_inside_the_coordinator(self):
        self.store.add("User is building a JARVIS desktop assistant", "project")
        self.store.add("User likes cricket scores", "preference")
        result = self.engine.context_for("JARVIS desktop assistant", enabled=True, limit=5)
        self.assertTrue(any("JARVIS desktop assistant" in item for item in result))
        self.assertFalse(any("cricket" in item for item in result))

    def test_memory_context_falls_back_to_ranked_store_when_context_fails(self):
        class BrokenContextStore:
            def context(self, query=None, limit=5):
                raise RuntimeError("temporary memory read failure")

            def list(self, limit=100):
                return [
                    {"content": "JARVIS desktop project notes", "updated_at": "2026-11-22T00:00:00+00:00"},
                    {"content": "Cricket match notes", "updated_at": "2026-11-22T00:00:00+00:00"},
                ]

        engine = BrainEngine(BrokenContextStore())
        result = engine.context_for("JARVIS desktop", enabled=True, limit=3)
        self.assertTrue(result)
        self.assertTrue(any("JARVIS desktop" in item for item in result))
        self.assertFalse(any("Cricket" in item for item in result))

    def test_memory_context_does_not_read_store_when_privacy_is_disabled(self):
        class ForbiddenStore:
            def context(self, **kwargs):
                raise AssertionError("memory access must be disabled")

            def list(self, *args, **kwargs):
                raise AssertionError("memory access must be disabled")

        engine = BrainEngine(ForbiddenStore())
        self.assertEqual(engine.context_for("JARVIS", enabled=False), [])

    def test_engine_prepares_a_bounded_qwen_request_plan(self):
        plan = self.engine.prepare_model_plan(
            "python code likho", [], memory_items=["Python code project context"]
        )
        self.assertEqual(plan.memories, ["Python code project context"])
        self.assertEqual(plan.profile.kind, "code")
        self.assertEqual(plan.options["num_ctx"], 4096)
        self.assertEqual(plan.options["num_predict"], 768)
        self.assertEqual(plan.history.messages, [])

    def test_learning_requires_explicit_user_feedback(self):
        with self.assertRaises(PermissionError):
            self.engine.learn_preference("Prefers short answers", explicit=False)
        item = self.engine.learn_preference("Prefers short answers", explicit=True)
        self.assertEqual(item["category"], "preference")


    def test_engine_exposes_bounded_read_only_browser_session(self):
        missing = self.engine.authorize_browser_action("example.com", "read_page")
        self.assertEqual(missing.status, "session_missing")
        self.engine.start_browser_session(["example.com"])
        self.assertTrue(self.engine.authorize_browser_action("example.com", "read_page").approved)
        self.assertEqual(
            self.engine.authorize_browser_action("example.com", "submit_form").status,
            "action_denied",
        )
        self.assertEqual(
            self.engine.authorize_browser_action("other.example", "read_page").status,
            "domain_denied",
        )

    def test_engine_exposes_exact_scope_one_time_approval(self):
        details = {"recipient": "person@example.test", "subject": "Hi", "content": "Approved text"}
        token, preview = self.engine.request_sensitive_approval("email", details, "Send email")
        self.assertEqual(preview.details, details)
        self.assertTrue(self.engine.decide_sensitive_approval(token, approved=True).approved)
        self.assertFalse(self.engine.consume_sensitive_approval(
            "email", dict(details, content="Modified text")
        ).approved)
        self.assertTrue(self.engine.consume_sensitive_approval("email", details).approved)

    def test_learning_store_rejects_secrets(self):
        with self.assertRaises(ValueError):
            self.engine.learn_preference("My API key is secret", explicit=True)


if __name__ == "__main__":
    unittest.main()
