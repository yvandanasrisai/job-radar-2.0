"""Exclusive lock so only one Playwright session uses the browser profile."""
import contextlib
import os
import sys
import time

LOCK_PATH = r"C:\JobRadar\autofill\.browser.lock"


@contextlib.contextmanager
def acquire_browser(timeout: float = 300):
    """Block until the browser profile is free, then hold until the block exits."""
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    deadline = time.time() + timeout
    f = None
    while time.time() < deadline:
        try:
            f = open(LOCK_PATH, "a+b")
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except (OSError, BlockingIOError):
            if f:
                try:
                    f.close()
                except Exception:
                    pass
                f = None
            time.sleep(1.5)
    else:
        raise TimeoutError(
            "Another autofill browser session is still running. "
            "Wait for it to finish or press Stop in the tracker.")

    try:
        yield
    finally:
        try:
            if sys.platform == "win32" and f:
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        if f:
            try:
                f.close()
            except Exception:
                pass
