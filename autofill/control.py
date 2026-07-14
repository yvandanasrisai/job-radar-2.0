"""Autofill process control - pause/stop/resume from the tracker."""
import os
import subprocess
import sys
from datetime import datetime, timezone

from database import get_state, reset_stuck_autofill_jobs, set_state

_PID_KEY = "autofill_pid"
_PAUSED_KEY = "autofill_paused"
_ROOT = r"C:\JobRadar"
_LOG_PATH = os.path.join(_ROOT, "autofill", "pipeline.log")


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            r = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}"],
                capture_output=True, text=True, timeout=3,
            )
            return str(pid) in (r.stdout or "")
        os.kill(pid, 0)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def get_autofill_pid() -> int | None:
    raw = get_state(_PID_KEY, "")
    return int(raw) if raw.isdigit() else None


def is_autofill_running() -> bool:
    pid = get_autofill_pid()
    if pid and _pid_alive(pid):
        return True
    if pid:
        set_state(_PID_KEY, "")
    return False


def register_current_process():
    set_state(_PID_KEY, str(os.getpid()))


def clear_process_registration():
    set_state(_PID_KEY, "")


def is_paused() -> bool:
    return get_state(_PAUSED_KEY, "0") == "1"


def kill_autofill_process() -> bool:
    """Force-stop the running autofill subprocess tree. Returns True if killed."""
    pid = get_autofill_pid()
    if not pid:
        return False
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True, timeout=20,
            )
        else:
            os.kill(pid, 9)
    except (OSError, subprocess.SubprocessError):
        pass
    set_state(_PID_KEY, "")
    return True


def kill_all_autofill_workers():
    """Kill every python worker running autofill.run (registered or orphaned)."""
    kill_autofill_process()
    if sys.platform != "win32":
        return
    try:
        r = subprocess.run(
            ["wmic", "process", "where",
             "commandline like '%autofill.run%'",
             "get", "processid"],
            capture_output=True, text=True, timeout=20,
        )
        for line in (r.stdout or "").splitlines():
            pid_s = line.strip()
            if pid_s.isdigit():
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", pid_s],
                        capture_output=True, timeout=15,
                    )
                except subprocess.SubprocessError:
                    pass
    except subprocess.SubprocessError:
        pass
    set_state(_PID_KEY, "")


def stop_autofill():
    """Pause + kill running worker + reset in-progress job statuses."""
    set_state(_PAUSED_KEY, "1")
    kill_all_autofill_workers()
    reset_stuck_autofill_jobs()


def _append_log(msg: str):
    try:
        os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            ts = datetime.now(timezone.utc).isoformat()
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def start_autofill_pipeline(*, new_console: bool = False) -> subprocess.Popen | None:
    """Launch pipeline if not already running and not paused.

    Default new_console=False: starts are usually triggered from the tracker
    (possibly from a phone) — a console window is useless then; all output
    goes to autofill/pipeline.log. Pass new_console=True for local debugging.
    """
    from autofill.browser_bootstrap import autofill_env, ensure_chromium_installed
    if not ensure_chromium_installed():
        _append_log("Chromium missing - run setup_autofill.bat")
        print("[autofill] Chromium missing - run setup_autofill.bat", flush=True)
        return None
    kill_all_autofill_workers()
    if is_paused():
        _append_log("start blocked: paused")
        return None
    flags = (getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if new_console
             else getattr(subprocess, "CREATE_NO_WINDOW", 0))
    log_f = open(_LOG_PATH, "a", encoding="utf-8")
    log_f.write(f"\n=== pipeline start {datetime.now(timezone.utc).isoformat()} ===\n")
    log_f.flush()
    proc = subprocess.Popen(
        [sys.executable, "-m", "autofill.run", "pipeline"],
        cwd=_ROOT,
        env=autofill_env(),
        creationflags=flags,
        stdout=log_f,
        stderr=subprocess.STDOUT,
    )
    set_state(_PID_KEY, str(proc.pid))
    set_state(_PAUSED_KEY, "0")
    _append_log(f"started PID {proc.pid}")
    return proc


def resume_autofill(*, new_console: bool = False) -> subprocess.Popen | None:
    """Unpause and continue the queue from where it left off."""
    set_state(_PAUSED_KEY, "0")
    reset_stuck_autofill_jobs()
    if is_autofill_running():
        return None
    return start_autofill_pipeline(new_console=new_console)
