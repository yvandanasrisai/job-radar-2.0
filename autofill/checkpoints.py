"""Orchestrator checkpoint telemetry — one record per state transition.

Every stage of an application run (ANALYZE → NAVIGATE → AUTH → FILL →
VALIDATE → REVIEW) logs a checkpoint so a "stuck" run is never opaque: the
tracker (and the debug log) show exactly which state stopped and why.
Persisted via database.record_checkpoint; prints under AUTOFILL_DEBUG.
"""
import os

from database import record_checkpoint, clear_checkpoints  # noqa: F401

# States (order = happy path)
ANALYZE = "ANALYZE"
NAVIGATE = "NAVIGATE"
AUTH = "AUTH"
FILL = "FILL"
VALIDATE = "VALIDATE"
REVIEW = "REVIEW"

# Statuses
OK = "ok"
BLOCKED = "blocked"      # needs human (captcha / manual login / verification)
FAILED = "failed"        # hard failure
SKIPPED = "skipped"      # state not applicable (e.g. no auth wall)

_DEBUG = os.getenv("AUTOFILL_DEBUG", "").strip().lower() in (
    "1", "true", "yes", "on")


def log(app_id: int, state: str, status: str, platform: str = "",
        detail: str = "", screenshot: str = "") -> None:
    """Record a checkpoint (never raises) and echo under AUTOFILL_DEBUG."""
    if _DEBUG:
        try:
            print(f"[ckpt] #{app_id} {state}={status} "
                  f"({platform}) {detail[:120]}", flush=True)
        except Exception:
            pass
    record_checkpoint(app_id, state, status, platform=platform,
                      detail=detail, screenshot=screenshot)


def reset(app_id: int) -> None:
    """Clear prior checkpoints at the start of a fresh run."""
    clear_checkpoints(app_id)
