"""Opt-in multi-perspective reasoning for JARVIS.

This module deliberately contains no desktop-control tools. It can only reason over
the user's request; all real actions remain behind JARVIS's existing authorization
and execution pipeline.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from typing import Callable


ModelCall = Callable[[str], str]


def run_council(goal: str, model_call: ModelCall, timeout: int = 75) -> str:
    """Produce two independent drafts, synthesize them, then request a critique.

    The model callback is supplied by brain.py so provider credentials and local
    model selection stay centralized in the existing JARVIS configuration.
    """
    clean_goal = str(goal or "").strip()
    if not clean_goal:
        return "Please describe the problem you want JARVIS to analyze."
    if len(clean_goal) > 4000:
        return "That request is too long for Council mode (maximum 4,000 characters)."

    architect_prompt = (
        "Act as JARVIS Architect. Analyze the request from first principles. "
        "Cover assumptions, edge cases, reliability, and security. Be concise.\n\n"
        f"USER REQUEST:\n{clean_goal}"
    )
    pragmatist_prompt = (
        "Act as JARVIS Pragmatist. Give the most practical, minimal, implementable "
        "approach. Identify hidden costs and likely failure points. Be concise.\n\n"
        f"USER REQUEST:\n{clean_goal}"
    )

    try:
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="jarvis-council") as pool:
            future_a = pool.submit(model_call, architect_prompt)
            future_b = pool.submit(model_call, pragmatist_prompt)
            draft_a = future_a.result(timeout=timeout)
            draft_b = future_b.result(timeout=timeout)
    except TimeoutError:
        return "Council analysis timed out. No actions were performed; try a shorter request."
    except Exception as exc:
        return f"Council analysis could not complete ({type(exc).__name__}). No actions were performed."

    if not str(draft_a or "").strip() or not str(draft_b or "").strip():
        return "Council analysis returned an incomplete draft. No actions were performed."

    synthesis_prompt = (
        "You are JARVIS Synthesizer. Combine these two analyses into one accurate, "
        "direct answer in the user's language. Resolve disagreements explicitly. "
        "Do not claim that any computer action was performed.\n\n"
        f"USER REQUEST:\n{clean_goal}\n\n"
        f"ARCHITECT DRAFT:\n{draft_a}\n\n"
        f"PRAGMATIST DRAFT:\n{draft_b}"
    )
    try:
        final = str(model_call(synthesis_prompt) or "").strip()
    except Exception as exc:
        return (
            "Both Council drafts were produced, but synthesis failed "
            f"({type(exc).__name__}).\n\nArchitect:\n{draft_a}\n\nPragmatist:\n{draft_b}"
        )
    if not final:
        return "Council synthesis returned an empty answer. No actions were performed."
    return final
