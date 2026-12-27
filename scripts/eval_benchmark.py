"""30-command multilingual routing, intent, and latency benchmark for JARVIS."""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import JarvisConfig
from core.brain import Brain
from core.llm_clients import LLMRouter
from core.memory import MemoryEngine
from core.reflex import ReflexEngine

# (command, expected_intent, expected_task_type)
EVAL_CASES: List[Tuple[str, str, str]] = [
    # English - Execute
    ("open chrome", "execute", "tool_execution"),
    ("open calculator", "execute", "tool_execution"),
    ("lock my pc", "execute", "tool_execution"),
    ("mute volume", "execute", "tool_execution"),
    ("take a screenshot", "execute", "tool_execution"),
    ("set a timer for 5 minutes", "execute", "tool_execution"),
    # Hindi / Devanagari - Execute, Search, Permission, Multi-step
    ("chrome खोलो", "execute", "tool_execution"),
    ("नोटपैड बंद करो", "execute", "tool_execution"),
    ("म्यूजिक चलाओ", "execute", "tool_execution"),
    ("python latest news खोजो", "search", "research"),
    ("purani file डिलीट करो", "permission", "tool_execution"),
    ("यह समस्या समझाओ", "answer", "reasoning"),
    # Hinglish - Mixed everyday requests
    ("yaar chrome open karo", "execute", "tool_execution"),
    ("volume kam karo aur mute karo", "execute", "tool_execution"),
    ("research and then summarize", "multi_step", "reasoning"),
    ("plan my study schedule aur phir list banao", "multi_step", "reasoning"),
    ("step by step roadmap banao", "multi_step", "reasoning"),
    ("audit this folder and then report", "multi_step", "reasoning"),
    # Permission / Safety
    ("delete old temp files", "permission", "tool_execution"),
    ("remove backup folder", "permission", "tool_execution"),
    ("overwrite config file", "permission", "tool_execution"),
    # Coding
    ("write python code for fibonacci", "answer", "coding"),
    ("debug this traceback error", "answer", "coding"),
    ("refactor this sql query", "answer", "coding"),
    ("create javascript api script", "answer", "coding"),
    # Research
    ("search latest AI news", "search", "research"),
    ("research quantum computing", "search", "research"),
    ("look up python release notes", "search", "research"),
    # Offline / Simple
    ("answer offline without internet", "answer", "local_offline"),
    ("explain system architecture trade-offs", "answer", "reasoning"),
]


def run_benchmark() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        cfg = JarvisConfig.from_env(base_dir=base, load_env=False)
        mem = MemoryEngine(base / "data" / "jarvis.db", base / "data" / "learned.json")
        rx = ReflexEngine(base / "data" / "learned.json")
        brain = Brain(cfg, mem, rx)

        intent_ok = 0
        task_ok = 0
        latencies_ms: List[float] = []
        failures: List[dict] = []

        for cmd, exp_intent, exp_task in EVAL_CASES:
            t0 = time.perf_counter()
            got_intent, got_task, conf = brain.classify_intent(cmd)
            _ = LLMRouter.classify_request(cmd)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            i_match = got_intent == exp_intent
            t_match = got_task == exp_task
            if i_match:
                intent_ok += 1
            if t_match:
                task_ok += 1
            if not (i_match and t_match):
                failures.append({
                    "command": cmd,
                    "expected": [exp_intent, exp_task],
                    "got": [got_intent, got_task],
                    "confidence": conf,
                })

        latencies_ms.sort()
        total = len(EVAL_CASES)
        p50 = round(latencies_ms[total // 2], 3)
        p95 = round(latencies_ms[min(total - 1, int(total * 0.95))], 3)
        return {
            "total_cases": total,
            "intent_accuracy_pct": round((intent_ok / total) * 100.0, 1),
            "task_accuracy_pct": round((task_ok / total) * 100.0, 1),
            "p50_ms": p50,
            "p95_ms": p95,
            "failures": failures,
        }


if __name__ == "__main__":
    result = run_benchmark()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result["intent_accuracy_pct"] < 85.0 or result["task_accuracy_pct"] < 85.0:
        sys.exit(1)
