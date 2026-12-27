"""Thread-pool background worker for parallel non-blocking tasks."""
from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional


class BackgroundWorker:
    """Run bounded background jobs and retain a small status history."""
    def __init__(self, max_workers: int = 3, on_complete: Optional[Callable[[Dict[str, object]], None]] = None):
        """Create the worker pool and optional completion callback."""
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="jarvis-bg")
        self.on_complete = on_complete
        self._lock = threading.Lock()
        self.jobs: Dict[str, Dict[str, object]] = {}

    def submit(self, label: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
        """Schedule a callable and return its job ID without blocking for its result."""
        job_id = uuid.uuid4().hex[:8]
        meta: Dict[str, object] = {
            "id": job_id,
            "label": label,
            "status": "running",
            "created_at": time.time(),
            "finished_at": None,
            "result": None,
            "error": "",
        }
        with self._lock:
            if len(self.jobs) >= 100:
                finished = [
                    jid for jid, info in sorted(self.jobs.items(), key=lambda kv: float(kv[1]["created_at"]))
                    if info.get("status") in {"completed", "failed"}
                ]
                for jid in finished[: max(1, len(self.jobs) - 80)]:
                    self.jobs.pop(jid, None)
            self.jobs[job_id] = meta

        def _runner() -> Any:
            try:
                res = fn(*args, **kwargs)
                with self._lock:
                    meta["status"] = "completed"
                    meta["result"] = str(res)[:400]
                    meta["finished_at"] = time.time()
                if self.on_complete:
                    try:
                        self.on_complete({k: v for k, v in meta.items() if not k.startswith("_")})
                    except Exception:
                        pass
                return res
            except Exception as exc:
                with self._lock:
                    meta["status"] = "failed"
                    meta["error"] = str(exc)
                    meta["finished_at"] = time.time()
                if self.on_complete:
                    try:
                        self.on_complete({k: v for k, v in meta.items() if not k.startswith("_")})
                    except Exception:
                        pass
                raise

        fut: Future = self.executor.submit(_runner)
        meta["_future"] = fut
        return job_id

    def list_jobs(self, limit: int = 15) -> List[Dict[str, object]]:
        """Return the newest job metadata without exposing internal Future objects."""
        with self._lock:
            items = []
            for m in sorted(self.jobs.values(), key=lambda x: float(x["created_at"]), reverse=True)[:limit]:
                items.append({k: v for k, v in m.items() if not k.startswith("_")})
            return items

    def shutdown(self) -> None:
        """Stop accepting work and cancel tasks that have not started."""
        self.executor.shutdown(wait=False, cancel_futures=True)
