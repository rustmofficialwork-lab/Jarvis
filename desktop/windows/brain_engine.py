"""Unified orchestration primitives for the JARVIS desktop AI brain.

The engine composes existing policy, memory, and routing components. It does
not execute model-generated code or actions; callers must still use the
allowlisted tool executor and explicit user-consent UI for sensitive actions.
"""
from __future__ import annotations

from dataclasses import dataclass
import inspect
from typing import Iterable

from brain_core import ToolDecision, authorize_tool_call, choose_mode
from memory_store import MemoryStore
from sensitive_action_guard import (
    ApprovalLedger, ApprovalRequest, ApprovalResult, BrowserSessionPolicy, build_approval_request,
)


MAX_PLAN_STEPS = 8
MAX_STEP_LENGTH = 240
MAX_FEEDBACK_LENGTH = 500


@dataclass(frozen=True)
class TaskPlan:
    goal: str
    steps: tuple[str, ...]


@dataclass(frozen=True)
class TaskEvaluation:
    status: str
    completed: tuple[str, ...]
    remaining: tuple[str, ...]
    failures: tuple[str, ...]


@dataclass(frozen=True)
class Diagnostic:
    category: str
    explanation: str
    next_step: str


def create_task_plan(goal: str, steps: Iterable[str]) -> TaskPlan:
    """Validate a bounded plan supplied by the planner; never invent execution."""
    clean_goal = " ".join(str(goal or "").split())
    if not clean_goal or len(clean_goal) > MAX_STEP_LENGTH:
        raise ValueError("A task goal of 1–240 characters is required.")
    clean_steps: list[str] = []
    for raw in steps:
        step = " ".join(str(raw or "").split())
        if not step:
            continue
        if len(step) > MAX_STEP_LENGTH:
            raise ValueError("Each task step must be 240 characters or fewer.")
        if step not in clean_steps:
            clean_steps.append(step)
        if len(clean_steps) > MAX_PLAN_STEPS:
            raise ValueError(f"A task plan may contain at most {MAX_PLAN_STEPS} steps.")
    if not clean_steps:
        raise ValueError("A task plan must contain at least one step.")
    return TaskPlan(clean_goal, tuple(clean_steps))


def evaluate_task(
    plan: TaskPlan,
    completed_steps: Iterable[str],
    failures: Iterable[str] = (),
) -> TaskEvaluation:
    """Evaluate only explicit step evidence; never infer success from a model claim."""
    completed_set = {
        " ".join(str(item or "").split())
        for item in completed_steps
        if " ".join(str(item or "").split()) in plan.steps
    }
    completed = tuple(step for step in plan.steps if step in completed_set)
    remaining = tuple(step for step in plan.steps if step not in completed_set)
    clean_failures = tuple(
        " ".join(str(item or "").split())[:MAX_STEP_LENGTH]
        for item in failures
        if " ".join(str(item or "").split())
    )[:MAX_PLAN_STEPS]
    if remaining and completed:
        status = "partial"
    elif remaining:
        status = "failed" if clean_failures else "not_started"
    else:
        status = "completed"
    return TaskEvaluation(status, completed, remaining, clean_failures)


def diagnose_failure(error: object) -> Diagnostic:
    """Translate local runtime and live-service failures into actionable guidance."""
    message = str(error or "").strip()
    lowered = message.casefold()
    if any(token in lowered for token in ("timed out", "timeout", "connection refused", "network is unreachable", "urlerror", "name or service not known")):
        return Diagnostic(
            "connectivity",
            "JARVIS could not establish a reliable connection to the requested service.",
            "Check the internet connection and retry the requested live service. General AI chat remains local through Ollama.",
        )
    if any(token in lowered for token in ("ollama is not installed", "model is not installed", "model not found", "offline model")):
        return Diagnostic(
            "offline_model",
            "The local AI runtime or required model is unavailable.",
            "Install the supported local model while online, then verify that the Ollama service is running.",
        )
    if any(token in lowered for token in ("out of memory", "not enough memory", "model runner has unexpectedly stopped", "failed to load model")):
        return Diagnostic(
            "model_runtime",
            "The local model could not load or keep running, usually because system memory is insufficient.",
            "Close memory-heavy apps, keep the normal (non-deep-think) mode, and retry. If it repeats, verify the selected model with JARVIS Brain Check.",
        )
    if any(token in lowered for token in ("http 401", "http 403", "unauthorized", "forbidden")):
        return Diagnostic(
            "authentication",
            "The requested service rejected its credentials or access permissions.",
            "Check the service's sign-in or permission state. Do not paste passwords or API keys into JARVIS chat.",
        )
    if any(token in lowered for token in ("http 429", "rate limit", "too many requests")):
        return Diagnostic(
            "service_busy",
            "The requested service is temporarily rate-limiting requests.",
            "Wait briefly and retry once; local general AI chat remains available through Ollama.",
        )
    if any(token in lowered for token in ("http 500", "http 502", "http 503", "http 504", "internal server error", "bad gateway", "service unavailable")):
        return Diagnostic(
            "service_unavailable",
            "The requested service is currently failing on its server side.",
            "Retry later and check the service status. This does not mean the local Ollama model has failed.",
        )
    if any(token in lowered for token in ("permission", "access denied", "confirmation_required")):
        return Diagnostic(
            "permission",
            "The requested operation is blocked because the required permission was not granted.",
            "Review the exact action and approve it through JARVIS's trusted confirmation interface if supported.",
        )
    return Diagnostic(
        "unknown",
        "JARVIS encountered an error it cannot confidently classify.",
        "Keep the error details in the local diagnostic log, check the local Ollama or requested live-service status, and retry once the cause is understood.",
    )


class BrainEngine:
    """Small coordinator for the core brain policies already used by JARVIS."""

    def __init__(self, memory: MemoryStore):
        self.memory = memory
        # Ephemeral approvals are intentionally lost when JARVIS restarts.
        self.approvals = ApprovalLedger()
        self.browser_session: BrowserSessionPolicy | None = None
        self._model_name: str | None = None
        self._model_client = None
        self._model_status = "disconnected"
        self._model_error: str | None = None

    @property
    def model_connection(self) -> dict:
        """Expose truthful model-to-brain connection state without leaking prompts."""
        return {
            "model": self._model_name,
            "status": self._model_status,
            "error": self._model_error,
        }

    def connect_model(self, model_name: str, client) -> None:
        """Bind the selected local model adapter to the brain; inference verifies readiness."""
        name = str(model_name or "").strip()
        if not name or not callable(client):
            raise ValueError("A selected model and callable local model client are required.")
        if self._model_name != name or self._model_client is not client:
            self._model_status = "configured"
            self._model_error = None
        self._model_name = name
        self._model_client = client

    def generate_model_reply(self, messages: list[dict], options: dict) -> str:
        """Route a model request through the currently bound adapter and track real health."""
        if not callable(self._model_client) or not self._model_name:
            self._model_status = "disconnected"
            raise RuntimeError("The JARVIS Brain is not connected to a selected local model.")
        self._model_status = "connecting"
        self._model_error = None
        try:
            reply = self._model_client(messages, options)
            if not isinstance(reply, str) or not reply.strip():
                raise RuntimeError("The selected model returned an empty response.")
        except Exception as exc:
            self._model_status = "disconnected"
            self._model_error = str(exc)[:300]
            raise
        self._model_status = "connected"
        return reply.strip()

    def request_sensitive_approval(
        self, action_type: str, details: dict, summary: str
    ) -> tuple[str, ApprovalRequest]:
        """Create an exact-detail preview; this does not execute the action."""
        request = build_approval_request(action_type, details, summary)
        return self.approvals.request(request), request

    def decide_sensitive_approval(self, token: str, *, approved: bool) -> ApprovalResult:
        """Record a user's decision for one pending, short-lived request."""
        return self.approvals.decide(token, approved=approved)

    def consume_sensitive_approval(self, action_type: str, details: dict) -> ApprovalResult:
        """Require an exact matching one-time grant before a future executor acts."""
        return self.approvals.consume(action_type, details)

    def start_browser_session(self, allowed_domains: list[str]) -> None:
        """Start one bounded, read-only browser session for exact hostnames."""
        self.browser_session = BrowserSessionPolicy(allowed_domains)

    def authorize_browser_action(self, domain: str, action: str) -> ApprovalResult:
        """Authorize one read-only action within the current bounded browser session."""
        if self.browser_session is None:
            return ApprovalResult(False, "session_missing", "No browser domain session has been approved.")
        return self.browser_session.authorize(domain, action)


    @staticmethod
    def select_mode(
        preference: str,
        *,
        internet_available: bool,
        local_model_available: bool,
    ) -> str:
        return choose_mode(
            preference,
            internet_available=internet_available,
            local_model_available=local_model_available,
        )

    @staticmethod
    def authorize(
        tool_name: str,
        arguments: dict,
        user_request: str,
    ) -> ToolDecision:
        return authorize_tool_call(tool_name, arguments, user_request)

    def context_for(self, query: str, *, enabled: bool, limit: int = 5) -> list[str]:
        """Return bounded, relevant local memory only when the privacy switch allows it.

        Memory providers are optional adapters. A broken context() implementation must
        not break chat: fall back to the provider's list() and BM25 ranking when possible.
        """
        if not enabled:
            return []
        limit = max(1, min(int(limit), 10))
        items: list[str] = []
        context_method = getattr(self.memory, "context", None)
        if callable(context_method):
            try:
                parameters = inspect.signature(context_method).parameters
                accepts_extra = any(
                    parameter.kind is inspect.Parameter.VAR_KEYWORD
                    for parameter in parameters.values()
                )
                kwargs = {}
                if "query" in parameters or accepts_extra:
                    kwargs["query"] = query
                if "limit" in parameters or accepts_extra:
                    kwargs["limit"] = limit
                raw_items = context_method(**kwargs)
                if isinstance(raw_items, (list, tuple)):
                    items = [
                        str(item).strip()[:MAX_FEEDBACK_LENGTH]
                        for item in raw_items
                        if isinstance(item, str) and item.strip()
                    ]
            except Exception:
                # Continue to the deterministic list/ranker fallback below.
                items = []

        try:
            list_method = getattr(self.memory, "list", None)
            if callable(list_method):
                from smart_brain import rank_memories

                ranked = rank_memories(query, list_method(), limit=limit)
                return list(dict.fromkeys([*ranked, *items]))[:limit]
        except Exception:
            pass
        return items[:limit]

    def prepare_model_plan(
        self,
        prompt: str,
        history: list[dict],
        *,
        memory_items: Iterable[str] | None = None,
        fixed_chars: int = 2400,
    ):
        """Prepare the single local-model request through JARVIS's brain coordinator.

        The smart-brain module remains the deterministic planning implementation;
        BrainEngine owns the application-facing orchestration boundary. The import
        is local to avoid a module cycle and keeps non-chat brain features lightweight.
        """
        from smart_brain import prepare

        return prepare(
            prompt,
            history,
            memory_items,
            fixed_chars=fixed_chars,
            authorize=self.authorize,
        )

    def learn_preference(self, feedback: str, *, explicit: bool) -> dict:
        """Persist only explicitly offered feedback; memory_store rejects secret-like data."""
        if not explicit:
            raise PermissionError("JARVIS can save a preference only after an explicit user request.")
        value = " ".join(str(feedback or "").split())
        if not value or len(value) > MAX_FEEDBACK_LENGTH:
            raise ValueError("Preference feedback must contain 1–500 characters.")
        return self.memory.add(value, "preference")
