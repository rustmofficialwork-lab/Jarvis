"""Self-benchmarking tracker to monitor speed, reliability, and bottlenecks."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Dict, List


class SelfBenchmark:
    """Tracks per-skill/per-route latency and failure rates."""

    def __init__(self, stats_path: Path):
        """Load persisted component metrics and prepare the metrics directory."""
        self.stats_path = Path(stats_path)
        self.stats_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._metrics: Dict[str, Dict[str, float]] = self._load()

    def _load(self) -> Dict[str, Dict[str, float]]:
        """Read persisted metrics, returning an empty mapping for missing or invalid data."""
        if not self.stats_path.exists():
            return {}
        try:
            raw = json.loads(self.stats_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self) -> None:
        """Persist the current metrics using a temporary file and atomic replacement."""
        try:
            tmp = self.stats_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._metrics, indent=2), encoding="utf-8")
            tmp.replace(self.stats_path)
        except OSError:
            pass

    def record(self, component: str, latency_ms: float, success: bool) -> None:
        """Record one component call, its latency, and its success state."""
        with self._lock:
            entry = self._metrics.setdefault(
                component,
                {"calls": 0, "successes": 0, "failures": 0, "total_ms": 0.0, "max_ms": 0.0, "last_ts": 0.0},
            )
            entry["calls"] += 1
            if success:
                entry["successes"] += 1
            else:
                entry["failures"] += 1
            entry["total_ms"] += max(0.0, latency_ms)
            entry["max_ms"] = max(entry["max_ms"], max(0.0, latency_ms))
            entry["last_ts"] = time.time()
            self._save()

    def report(self) -> Dict[str, object]:
        """Summarize latency and success rates and identify repeated weak spots."""
        with self._lock:
            summary: Dict[str, Dict[str, float]] = {}
            weak_spots: List[str] = []
            for name, m in self._metrics.items():
                calls = max(1.0, m["calls"])
                avg_ms = round(m["total_ms"] / calls, 1)
                fail_rate = round((m["failures"] / calls) * 100.0, 1)
                summary[name] = {
                    "calls": int(m["calls"]),
                    "success_rate_pct": round((m["successes"] / calls) * 100.0, 1),
                    "avg_ms": avg_ms,
                    "max_ms": round(m["max_ms"], 1),
                }
                if m["calls"] >= 3 and (fail_rate >= 30.0 or avg_ms >= 4000.0):
                    weak_spots.append(f"{name} (avg {avg_ms}ms, fail {fail_rate}%)")
            return {"components": summary, "weak_spots": weak_spots}
