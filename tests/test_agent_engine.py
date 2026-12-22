import unittest

from agent_engine import run_reflex_route


class AgentEngineTests(unittest.TestCase):
    def test_handled_command_returns_verified_result(self):
        calls = []
        def handler(task):
            calls.append(task)
            return {"reply": "Browser opened."}

        result = run_reflex_route("open browser", handler)
        self.assertEqual(result["status"], "handled")
        self.assertEqual(result["result"], {"reply": "Browser opened."})
        self.assertEqual(calls, ["open browser"])

    def test_unrecognized_command_is_left_for_existing_llm_fallback(self):
        result = run_reflex_route("do something unfamiliar", lambda _task: None)
        self.assertEqual(result["status"], "unhandled")
        self.assertIsNone(result["result"])

    def test_action_handler_is_never_retried(self):
        calls = []
        def handler(_task):
            calls.append(1)
            raise RuntimeError("uncertain action result")

        result = run_reflex_route("open browser", handler)
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(calls), 1)

    def test_invalid_task_does_not_call_handler(self):
        calls = []
        result = run_reflex_route("   ", lambda task: calls.append(task))
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
