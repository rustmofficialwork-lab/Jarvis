"""LangGraph-backed orchestration for JARVIS' deterministic command router.

The graph deliberately executes a route handler at most once: PC actions can have
side effects, so automatic retries could repeat an action after an uncertain result.
The existing streaming LLM path remains the fallback for commands not handled here.
"""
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
    handler = state["handler"]
    try:
        # Never retry this node automatically: the handler may have changed the PC.
        return {"result": handler(state["task"]), "status": "executed"}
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
    graph.add_conditional_edges(
        "validate",
        lambda state: "execute" if state.get("status") == "ready" else END,
        {"execute": "execute", END: END},
    )
    graph.add_conditional_edges(
        "execute",
        lambda state: "verify" if state.get("status") == "executed" else END,
        {"verify": "verify", END: END},
    )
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
    """Run one allowlisted JARVIS router callback through a validated graph."""
    try:
        state = _get_graph().invoke({"task": task, "handler": handler})
        return {
            "status": state.get("status", "error"),
            "result": state.get("result"),
            "error": state.get("error", ""),
        }
    except Exception as exc:
        return {"status": "error", "result": None, "error": f"{type(exc).__name__}: {exc}"}
