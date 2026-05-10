from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.request
import venv
import webbrowser
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCAL_DIR = PROJECT_ROOT / "local"
LOCAL_DATA_DIR = LOCAL_DIR / "data"
LOCAL_LOGS_DIR = LOCAL_DIR / "logs"
LOCAL_ENV = LOCAL_DIR / ".env"
PID_FILE = LOCAL_DIR / "eprint_flow.pid"
LEGACY_ENV = PROJECT_ROOT / ".env"
EXAMPLE_ENV = PROJECT_ROOT / ".env.example"
INTEREST_DIRECTION = LOCAL_DATA_DIR / "interest_direction.md"
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
PORT = 8501
URL = f"http://localhost:{PORT}"


def _ensure_local_state() -> None:
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOCAL_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if not LOCAL_ENV.exists():
        if LEGACY_ENV.exists():
            print("Migrating existing .env to local/.env...")
            shutil.copy2(LEGACY_ENV, LOCAL_ENV)
        elif EXAMPLE_ENV.exists():
            print("Creating local/.env from .env.example...")
            shutil.copy2(EXAMPLE_ENV, LOCAL_ENV)
    if not INTEREST_DIRECTION.exists():
        INTEREST_DIRECTION.write_text(
            "Example interests: post-quantum cryptography, fully homomorphic encryption, zero-knowledge proofs.\n",
            encoding="utf-8",
        )


def _ensure_venv() -> None:
    if VENV_PYTHON.exists():
        return
    print("Creating local Python virtual environment...")
    venv.create(PROJECT_ROOT / ".venv", with_pip=True)


def _install_dependencies() -> None:
    print("Installing or refreshing project dependencies...")
    subprocess.check_call([str(VENV_PYTHON), "-m", "pip", "install", "-e", "."], cwd=PROJECT_ROOT)


def _server_responds() -> bool:
    try:
        with urllib.request.urlopen(URL, timeout=2) as response:
            return 200 <= response.status < 500
    except Exception:
        return False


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


def _existing_pid() -> int | None:
    try:
        raw_pid = PID_FILE.read_text(encoding="ascii").strip()
        pid = int(raw_pid)
    except Exception:
        return None
    if _pid_is_running(pid):
        return pid
    return None


def _start_streamlit() -> subprocess.Popen:
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    stdout_log = LOCAL_LOGS_DIR / f"eprint-flow-{timestamp}.out.log"
    stderr_log = LOCAL_LOGS_DIR / f"eprint-flow-{timestamp}.err.log"
    stdout = stdout_log.open("w", encoding="utf-8")
    stderr = stderr_log.open("w", encoding="utf-8")
    env = os.environ.copy()
    env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    args = [
        str(VENV_PYTHON),
        "-m",
        "streamlit",
        "run",
        "src/eprint_flow/review_app.py",
        "--server.port",
        str(PORT),
        "--server.headless",
        "true",
    ]
    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(
        args,
        cwd=PROJECT_ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        close_fds=True,
        creationflags=creationflags,
    )


def main() -> int:
    os.chdir(PROJECT_ROOT)
    _ensure_local_state()
    _ensure_venv()
    _install_dependencies()

    existing = _existing_pid()
    if existing and _server_responds():
        print(f"ePrint Flow is already running at {URL} (PID {existing}).")
        webbrowser.open(URL)
        return 0

    print(f"Starting ePrint Flow at {URL}")
    process = _start_streamlit()
    PID_FILE.write_text(f"{process.pid}\n", encoding="ascii")
    print(f"Started background service with PID {process.pid}. Logs are under local/logs.")

    deadline = time.time() + 30
    while time.time() < deadline:
        if process.poll() is not None:
            print("ePrint Flow exited during startup. Check local/logs for details.")
            return int(process.returncode or 1)
        if _server_responds():
            webbrowser.open(URL)
            print(f"Opened {URL} in the default browser. You can close this terminal.")
            return 0
        time.sleep(0.5)

    print(f"Service is still starting. Open {URL} manually in a few seconds if the browser did not open.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
