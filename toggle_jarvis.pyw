import os
import sys
import time
import signal
import subprocess

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PID_PATH = os.path.join(BASE_DIR, "jarvis.pid")
MAIN_SCRIPT = os.path.join(BASE_DIR, "main.py")
PYTHONW_EXE = os.path.join(BASE_DIR, "venv", "Scripts", "pythonw.exe")
if not os.path.exists(PYTHONW_EXE):
    PYTHONW_EXE = sys.executable


def _kill_pid(pid: int) -> bool:
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW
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
    if os.path.exists(PID_PATH):
        try:
            with open(PID_PATH, "r", encoding="utf-8") as f:
                val = int(f.read().strip())
            if val > 0:
                pids.append(val)
        except Exception:
            pass
    try:
        ps_cmd = (
            "Get-CimInstance Win32_Process | Where-Object { "
            "($_.Name -match 'python') -and ($_.CommandLine -like '*GemmaAssistant*main.py*') "
            "} | Select-Object -ExpandProperty ProcessId"
        )
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                pid = int(line)
                if pid not in pids:
                    pids.append(pid)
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
        except Exception:
            pass
        return

    subprocess.Popen(
        [PYTHONW_EXE, MAIN_SCRIPT],
        cwd=BASE_DIR,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
    )


if __name__ == "__main__":
    main()