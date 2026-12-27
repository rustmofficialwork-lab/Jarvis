"""Structured JSONL logging, automatic secret redaction, crash reports, and timing."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import traceback
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Dict, Optional

_SECRET_PATTERNS = [
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(sk-[0-9A-Za-z\-_]{16,})"),
    re.compile(r"(gsk_[0-9A-Za-z\-_]{16,})"),
    re.compile(r"(csk-[0-9A-Za-z\-_]{16,})"),
    re.compile(r"(nvapi-[0-9A-Za-z\-_]{16,})"),
    re.compile(r"(Bearer\s+)[0-9A-Za-z\.\-_]{16,}", re.IGNORECASE),
    re.compile(r"((?:api[_-]?key|token|secret|password)\s*[=:]\s*)['\"]?[^\s'\",;]{8,}", re.IGNORECASE),
]


def redact_secrets(text: str) -> str:
    """Scrub likely API keys, tokens, and passwords from log text."""
    out = str(text or "")
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 1:
            if "Bearer" in pat.pattern or "api" in pat.pattern:
                out = pat.sub(r"\1[REDACTED]", out)
            else:
                out = pat.sub("[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


class JsonlFormatter(logging.Formatter):
    """Emit compact single-line JSON log records with secrets redacted."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, object] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact_secrets(record.getMessage()),
        }
        event = getattr(record, "event", None)
        if event:
            payload["event"] = str(event)
        data = getattr(record, "data", None)
        if isinstance(data, dict):
            payload["data"] = json.loads(redact_secrets(json.dumps(data, default=str)))
        if record.exc_info:
            payload["exc"] = redact_secrets("".join(traceback.format_exception(*record.exc_info)))
        return json.dumps(payload, ensure_ascii=False)


_LOG_LOCK = threading.Lock()
_CONFIGURED_LOGS: Dict[str, Path] = {}


def configure_structured_logging(logs_dir: Path, level: int = logging.INFO) -> Path:
    """Attach a rotating JSONL handler to the `jarvis` logger hierarchy."""
    logs_path = Path(logs_dir).resolve()
    logs_path.mkdir(parents=True, exist_ok=True)
    log_file = logs_path / "jarvis.jsonl"
    key = str(log_file)

    with _LOG_LOCK:
        root_logger = logging.getLogger("jarvis")
        root_logger.setLevel(level)
        if key in _CONFIGURED_LOGS:
            return log_file
        handler = RotatingFileHandler(
            log_file,
            maxBytes=2 * 1024 * 1024,
            backupCount=4,
            encoding="utf-8",
        )
        handler.setFormatter(JsonlFormatter())
        root_logger.addHandler(handler)
        root_logger.propagate = False
        _CONFIGURED_LOGS[key] = log_file
    return log_file


def write_crash_report(logs_dir: Path, context: str, exc: BaseException) -> Path:
    """Persist a sanitized crash report for diagnostics and recovery."""
    logs_path = Path(logs_dir).resolve()
    crash_dir = logs_path / "crashes"
    crash_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_path = crash_dir / f"crash_{ts}.json"
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "context": redact_secrets(context),
        "error_type": type(exc).__name__,
        "error_message": redact_secrets(str(exc)),
        "traceback": redact_secrets("".join(traceback.format_exception(type(exc), exc, exc.__traceback__))),
    }
    report_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return report_path


class PerfTimer:
    """Lightweight context manager for measuring operation latency in milliseconds."""

    def __init__(self, label: str = "", logger: Optional[logging.Logger] = None):
        self.label = label
        self.logger = logger or logging.getLogger("jarvis.perf")
        self.start = 0.0
        self.elapsed_ms = 0.0

    def __enter__(self) -> "PerfTimer":
        self.start = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.elapsed_ms = round((time.perf_counter() - self.start) * 1000.0, 2)
        if self.label:
            self.logger.debug(
                "perf",
                extra={"event": "perf_timing", "data": {"label": self.label, "elapsed_ms": self.elapsed_ms}},
            )
