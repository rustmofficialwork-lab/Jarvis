"""Proactive Intelligence monitor: battery, RAM, CPU, disk & connectivity alerts."""
from __future__ import annotations

import shutil
import socket
import threading
import time
from typing import Callable, Dict, List, Optional


def collect_system_metrics() -> Dict[str, object]:
    metrics: Dict[str, object] = {
        "cpu_pct": None,
        "ram_pct": None,
        "battery_pct": None,
        "battery_plugged": None,
        "disk_free_gb": None,
        "online": False,
    }
    try:
        usage = shutil.disk_usage(".")
        metrics["disk_free_gb"] = round(usage.free / (1024 ** 3), 2)
    except OSError:
        pass

    try:
        import psutil  # type: ignore
        metrics["cpu_pct"] = psutil.cpu_percent(interval=0.1)
        metrics["ram_pct"] = psutil.virtual_memory().percent
        batt = psutil.sensors_battery()
        if batt is not None:
            metrics["battery_pct"] = round(batt.percent, 1)
            metrics["battery_plugged"] = bool(batt.power_plugged)
    except Exception:
        pass

    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=1.5):
            metrics["online"] = True
    except OSError:
        metrics["online"] = False

    return metrics


class ProactiveMonitor:
    def __init__(self, interval_sec: int = 120, on_alert: Optional[Callable[[str], None]] = None):
        self.interval_sec = max(15, interval_sec)
        self.on_alert = on_alert
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_alert_ts: Dict[str, float] = {}

    def evaluate(self, metrics: Dict[str, object]) -> List[str]:
        alerts: List[str] = []
        now = time.time()

        def emit(key: str, msg: str, cooldown: float = 900.0) -> None:
            if now - self._last_alert_ts.get(key, 0.0) >= cooldown:
                self._last_alert_ts[key] = now
                alerts.append(msg)

        batt = metrics.get("battery_pct")
        if isinstance(batt, (int, float)) and batt <= 20 and not metrics.get("battery_plugged"):
            emit("battery_low", f"Battery low ({batt}%). Charger laga lena sahi rahega.")
        ram = metrics.get("ram_pct")
        if isinstance(ram, (int, float)) and ram >= 88:
            emit("ram_high", f"RAM usage high ({ram}%). Heavy background apps band karne ka option hai.")
        cpu = metrics.get("cpu_pct")
        if isinstance(cpu, (int, float)) and cpu >= 90:
            emit("cpu_high", f"CPU load high ({cpu}%).")
        disk = metrics.get("disk_free_gb")
        if isinstance(disk, (int, float)) and disk < 5.0:
            emit("disk_low", f"Disk space low ({disk} GB free).")
        return alerts

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_sec):
            try:
                metrics = collect_system_metrics()
                for alert in self.evaluate(metrics):
                    if self.on_alert:
                        try:
                            self.on_alert(alert)
                        except Exception:
                            pass
            except Exception:
                continue
