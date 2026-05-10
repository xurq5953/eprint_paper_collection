from __future__ import annotations

import csv
import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCAL_DIR = PROJECT_ROOT / "local"
PID_FILE = LOCAL_DIR / "eprint_flow.pid"
PORT = "8501"


def _pid_is_running(pid: int) -> bool:
    try:
        output = subprocess.check_output(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return False
    return str(pid) in output


def _taskkill(pid: int) -> bool:
    if not _pid_is_running(pid):
        return False
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False)
    print(f"Stopped ePrint Flow service PID {pid}.")
    return True


def _pid_from_file() -> int | None:
    try:
        return int(PID_FILE.read_text(encoding="ascii").strip())
    except Exception:
        return None


def _fallback_pids() -> list[int]:
    try:
        output = subprocess.check_output(
            ["wmic", "process", "get", "ProcessId,CommandLine", "/FORMAT:CSV"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return []

    pids: list[int] = []
    for row in csv.DictReader(output.splitlines()):
        command = row.get("CommandLine") or ""
        process_id = row.get("ProcessId") or ""
        if (
            "review_app.py" in command
            and "--server.port" in command
            and PORT in command
            and str(PROJECT_ROOT) in command
        ):
            try:
                pids.append(int(process_id))
            except ValueError:
                pass
    return pids


def main() -> int:
    stopped = False
    pid = _pid_from_file()
    if pid is not None:
        stopped = _taskkill(pid)

    if not stopped:
        for fallback_pid in _fallback_pids():
            stopped = _taskkill(fallback_pid) or stopped

    if PID_FILE.exists():
        PID_FILE.unlink()

    if not stopped:
        print("No running ePrint Flow service found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
