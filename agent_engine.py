"""LangGraph orchestration for deterministic and bounded JARVIS task plans."""
from __future__ import annotations

import threading
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph


RouteHandler = Callable[[str], Any]


class RouteState(TypedDict, total=False):
    task: str
    handler: RouteHandler
    result: Any
    status: str
    error: str


def _validate(state: RouteState) -> dict:
    task = state.get("task")
    handler = state.get("handler")
    if not isinstance(task, str) or not task.strip():
        return {"status": "invalid", "error": "empty_task"}
    if len(task) > 2000:
        return {"status": "invalid", "error": "task_too_long"}
    if not callable(handler):
        return {"status": "invalid", "error": "missing_route_handler"}
    return {"task": task.strip(), "status": "ready"}


def _execute(state: RouteState) -> dict:
    try:
        return {"result": state["handler"](state["task"]), "status": "executed"}
    except Exception as exc:
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"}


def _verify(state: RouteState) -> dict:
    result = state.get("result")
    if result is None:
        return {"status": "unhandled"}
    if isinstance(result, dict):
        reply = result.get("reply")
        if not isinstance(reply, str) or not reply.strip():
            return {"status": "error", "error": "route_returned_invalid_reply"}
    elif not isinstance(result, str) or not result.strip():
        return {"status": "error", "error": "route_returned_empty_result"}
    return {"status": "handled"}


def _build_graph():
    graph = StateGraph(RouteState)
    graph.add_node("validate", _validate)
    graph.add_node("execute", _execute)
    graph.add_node("verify", _verify)
    graph.add_edge(START, "validate")
    graph.add_conditional_edges("validate", lambda s: "execute" if s.get("status") == "ready" else END,
                                {"execute": "execute", END: END})
    graph.add_conditional_edges("execute", lambda s: "verify" if s.get("status") == "executed" else END,
                                {"verify": "verify", END: END})
    graph.add_edge("verify", END)
    return graph.compile()


_graph = None
_graph_lock = threading.Lock()


def _get_graph():
    global _graph
    if _graph is None:
        with _graph_lock:
            if _graph is None:
                _graph = _build_graph()
    return _graph


def run_reflex_route(task: str, handler: RouteHandler) -> dict:
    """Run one existing allowlisted JARVIS route callback at most once."""
    try:
        state = _get_graph().invoke({"task": task, "handler": handler})
        return {"status": state.get("status", "error"), "result": state.get("result"),
                "error": state.get("error", "")}
    except Exception as exc:
        return {"status": "error", "result": None, "error": f"{type(exc).__name__}: {exc}"}


class PlanState(TypedDict, total=False):
    task: str
    planner: Callable[[str], Any]
    authorizer: Callable[[str, str, str], bool]
    executor: Callable[[str, str], Any]
    max_steps: int
    actions: list
    index: int
    results: list
    status: str
    error: str


def _plan_node(state: PlanState) -> dict:
    try:
        actions = state["planner"](state["task"])
    except Exception as exc:
        return {"status": "planning_error", "error": f"{type(exc).__name__}: {exc}"}
    if not isinstance(actions, list) or not actions:
        return {"status": "unhandled", "error": "empty_or_invalid_plan"}
    if len(actions) > state["max_steps"]:
        return {"status": "rejected", "error": "plan_exceeds_step_limit"}
    clean = []
    for item in actions:
        if not isinstance(item, dict):
            return {"status": "rejected", "error": "invalid_action_shape"}
        action_type, payload = item.get("type"), item.get("payload")
        if not isinstance(action_type, str) or not isinstance(payload, str):
            return {"status": "rejected", "error": "invalid_action_fields"}
        action_type, payload = action_type.strip().upper(), payload.strip()
        if not action_type or not payload or len(payload) > 300:
            return {"status": "rejected", "error": "invalid_action_payload"}
        if not state["authorizer"](action_type, payload, state["task"]):
            return {"status": "rejected", "error": f"action_not_explicitly_authorized:{action_type}"}
        clean.append({"type": action_type, "payload": payload})
    return {"actions": clean, "index": 0, "results": [], "status": "ready"}


def _plan_execute_node(state: PlanState) -> dict:
    action = state["actions"][state["index"]]
    try:
        result = state["executor"](action["type"], action["payload"])
    except Exception as exc:
        return {"status": "execution_error", "error": f"{type(exc).__name__}: {exc}"}
    if not isinstance(result, str) or not result.strip():
        return {"status": "verification_failed", "error": "tool_returned_no_confirmation"}
    return {"results": state["results"] + [result.strip()], "index": state["index"] + 1,
            "status": "done" if state["index"] + 1 >= len(state["actions"]) else "ready"}


def _build_plan_graph():
    graph = StateGraph(PlanState)
    graph.add_node("plan", _plan_node)
    graph.add_node("execute", _plan_execute_node)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", lambda s: "execute" if s.get("status") == "ready" else END,
                                {"execute": "execute", END: END})
    graph.add_conditional_edges(
        "execute",
        lambda s: "execute" if s.get("status") == "ready" else END,
        {"execute": "execute", END: END},
    )
    return graph.compile()


_plan_graph = None
_plan_graph_lock = threading.Lock()


def run_planned_actions(task: str, planner: Callable[[str], Any],
                        authorizer: Callable[[str, str, str], bool],
                        executor: Callable[[str, str], Any], max_steps: int = 4) -> dict:
    """Plan and execute a small, pre-authorized sequence; never retry side effects."""
    global _plan_graph
    if not isinstance(task, str) or not task.strip() or len(task) > 2000:
        return {"status": "invalid", "results": [], "error": "invalid_task"}
    if not all(callable(fn) for fn in (planner, authorizer, executor)):
        return {"status": "invalid", "results": [], "error": "missing_callback"}
    if not isinstance(max_steps, int) or not 1 <= max_steps <= 6:
        return {"status": "invalid", "results": [], "error": "invalid_step_limit"}
    try:
        if _plan_graph is None:
            with _plan_graph_lock:
                if _plan_graph is None:
                    _plan_graph = _build_plan_graph()
        state = _plan_graph.invoke({"task": task.strip(), "planner": planner,
                                    "authorizer": authorizer, "executor": executor,
                                    "max_steps": max_steps})
        return {"status": state.get("status", "error"), "results": state.get("results", []),
                "error": state.get("error", "")}
    except Exception as exc:
        return {"status": "error", "results": [], "error": f"{type(exc).__name__}: {exc}"}
