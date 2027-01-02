"""Non-Blocking Background Autonomous Worker Pool for JARVIS.

Allows heavy tasks (e.g. "background me AI agents par research karke Desktop par report save karo")
to run asynchronously without freezing voice or orb interactions, notifying the user on completion.
"""
from __future__ import annotations

import concurrent.futures
import threading
import time
from typing import Callable, Dict, List, Optional


class BackgroundWorkerPool:
    """Bounded thread-pool manager for asynchronous autonomous missions."""

    def __init__(
        self,
        max_workers: int = 2,
        *,
        on_complete: Optional[Callable[[Dict[str, object]], None]] = None,
    ):
        self._pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=max(1, min(4, int(max_workers))),
            thread_name_prefix="jarvis-bg-mission",
        )
        self._lock = threading.Lock()
        self._on_complete = on_complete
        self._next_id = 1
        self._jobs: Dict[int, Dict[str, object]] = {}
        self._futures: Dict[int, concurrent.futures.Future] = {}

    def submit(
        self,
        title: str,
        fn: Callable[[], Dict[str, object]],
    ) -> Dict[str, object]:
        """Submit a background autonomous job and return its job metadata immediately."""
        clean_title = (title or "Background Mission").strip()[:160]
        with self._lock:
            jid = self._next_id
            self._next_id += 1
            job: Dict[str, object] = {
                "id": jid,
                "title": clean_title,
                "status": "running",
                "started_at": time.time(),
                "finished_at": None,
                "output": "",
                "error": "",
                "artifact_path": "",
            }
            self._jobs[jid] = job

        def _runner() -> None:
            try:
                res = fn() or {}
                ok = bool(res.get("ok", True))
                out = str(res.get("output") or "").strip()
                err = str(res.get("error") or "").strip()
                artifact = str(res.get("path") or res.get("artifact_path") or "").strip()
                with self._lock:
                    job["status"] = "completed" if ok else "failed"
                    job["finished_at"] = time.time()
                    job["output"] = out[:800]
                    job["error"] = err[:400]
                    job["artifact_path"] = artifact
            except Exception as exc:
                with self._lock:
                    job["status"] = "failed"
                    job["finished_at"] = time.time()
                    job["error"] = str(exc)[:400]
            if self._on_complete:
                try:
                    self._on_complete(dict(job))
                except Exception:
                    pass

        fut = self._pool.submit(_runner)
        with self._lock:
            self._futures[jid] = fut
        return dict(job)

    def list_jobs(self, limit: int = 15) -> List[Dict[str, object]]:
        with self._lock:
            items = sorted(self._jobs.values(), key=lambda j: int(j["id"]), reverse=True)
            return [dict(j) for j in items[: max(1, int(limit))]]

    def get_job(self, job_id: int) -> Optional[Dict[str, object]]:
        with self._lock:
            job = self._jobs.get(int(job_id))
            return dict(job) if job else None

    def shutdown(self) -> None:
        try:
            self._pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
