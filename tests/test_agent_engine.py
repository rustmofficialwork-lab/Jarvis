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


    def test_planned_actions_execute_in_order(self):
        from agent_engine import run_planned_actions
        calls = []
        result = run_planned_actions(
            "open chrome then search cats",
            lambda _task: [
                {"type": "OPEN", "payload": "chrome"},
                {"type": "SEARCH", "payload": "cats"},
            ],
            lambda _kind, _payload, _task: True,
            lambda kind, payload: calls.append((kind, payload)) or f"{kind} completed",
        )
        self.assertEqual(result["status"], "done")
        self.assertEqual(calls, [("OPEN", "chrome"), ("SEARCH", "cats")])

    def test_planner_rejects_unauthorized_action_before_any_execution(self):
        from agent_engine import run_planned_actions
        calls = []
        result = run_planned_actions(
            "open chrome then delete files",
            lambda _task: [{"type": "OPEN", "payload": "chrome"},
                           {"type": "CLOSE", "payload": "files"}],
            lambda kind, _payload, _task: kind == "OPEN",
            lambda kind, payload: calls.append((kind, payload)) or "completed",
        )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(calls, [])

    def test_planner_enforces_step_limit(self):
        from agent_engine import run_planned_actions
        calls = []
        result = run_planned_actions(
            "do four things",
            lambda _task: [{"type": "OPEN", "payload": str(i)} for i in range(5)],
            lambda _kind, _payload, _task: True,
            lambda kind, payload: calls.append((kind, payload)) or "completed",
            max_steps=4,
        )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(calls, [])

    def test_execution_failure_stops_without_retry(self):
        from agent_engine import run_planned_actions
        calls = []
        def executor(kind, payload):
            calls.append((kind, payload))
            if len(calls) == 2:
                raise RuntimeError("uncertain result")
            return "completed"
        result = run_planned_actions(
            "open chrome then search cats then open notepad",
            lambda _task: [{"type": "OPEN", "payload": "chrome"},
                           {"type": "SEARCH", "payload": "cats"},
                           {"type": "OPEN", "payload": "notepad"}],
            lambda _kind, _payload, _task: True,
            executor,
        )
        self.assertEqual(result["status"], "execution_error")
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
