import os
import sys
import time
import signal
import subprocess

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PID_PATH = os.path.join(BASE_DIR, "jarvis.pid")
MAIN_SCRIPT = os.path.join(BASE_DIR, "main.py")

# Start Jarvis with the same Python environment used by Start_Jarvis.bat.
PYTHONW_CANDIDATES = (
    os.path.join(BASE_DIR, ".venv", "Scripts", "pythonw.exe"),
    os.path.join(BASE_DIR, "venv", "Scripts", "pythonw.exe"),  # legacy install
)
PYTHONW_EXE = next((p for p in PYTHONW_CANDIDATES if os.path.isfile(p)), sys.executable)


def _kill_pid(pid: int) -> bool:
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        return True
    except Exception:
        try:
            os.kill(pid, signal.SIGTERM)
            return True
        except Exception:
            return False


def _find_running_jarvis_pids() -> list[int]:
    pids = []
    if os.path.isfile(PID_PATH):
        try:
            with open(PID_PATH, "r", encoding="utf-8") as f:
                pid = int(f.read().strip())
            # Do not trust a stale PID file: verify it belongs to this Jarvis folder.
            ps_cmd = (
                "$root = '" + BASE_DIR.replace("'", "''") + "'; "
                "$p = Get-CimInstance Win32_Process | Where-Object { "
                "$_.ProcessId -eq " + str(pid) + " -and $_.CommandLine -like ('*' + $root + '*main.py*') "
                "}; if ($p) { $p.ProcessId }"
            )
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if str(pid) in out.split():
                pids.append(pid)
        except Exception:
            pass

    try:
        root = BASE_DIR.replace("'", "''")
        ps_cmd = (
            "$root = '" + root + "'; "
            "Get-CimInstance Win32_Process | Where-Object { "
            "($_.Name -match '^pythonw?\.exe$') -and "
            "($_.CommandLine -like ('*' + $root + '*main.py*')) "
            "} | Select-Object -ExpandProperty ProcessId"
        )
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in out.splitlines():
            value = line.strip()
            if value.isdigit() and int(value) not in pids:
                pids.append(int(value))
    except Exception:
        pass
    return pids


def main():
    running = _find_running_jarvis_pids()
    if running:
        for pid in running:
            _kill_pid(pid)
        time.sleep(0.25)
        try:
            if os.path.exists(PID_PATH):
                os.remove(PID_PATH)
        except OSError:
            pass
        return

    subprocess.Popen(
        [PYTHONW_EXE, MAIN_SCRIPT],
        cwd=BASE_DIR,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0),
    )


if __name__ == "__main__":
    main()
