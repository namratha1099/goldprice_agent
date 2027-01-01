"""Decide whether a scheduled run should go ahead, and hold it until RUN_AT_IST.

GitHub often starts scheduled workflows hours late, so the workflow is scheduled
several times. The first run to arrive within MAX_WAIT before the target time
waits for it; runs that are too early, or not needed any more, stop at once.
If every run arrives after the target time, the first one goes ahead late.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
MAX_WAIT = timedelta(hours=5, minutes=30)  # GitHub stops jobs after 6 hours
LATEST_JSON = Path(__file__).resolve().parent / "docs" / "data" / "latest.json"


def decide(now, run_at, last_update):
    """Return (go_ahead, seconds_to_wait, reason)."""
    hour, minute = map(int, run_at.split(":"))
    target = now.astimezone(IST).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if last_update and last_update >= target:
        return False, 0, "today's check is already done"
    wait = target - now
    if wait > MAX_WAIT:
        return False, 0, "too early, a later run will do today's check"
    if wait > timedelta(0):
        return True, wait.total_seconds(), f"waiting until {run_at} IST"
    return True, 0, f"GitHub started this run after {run_at} IST, checking now"


def main():
    try:
        last = datetime.fromisoformat(json.loads(LATEST_JSON.read_text())["updated_utc"])
    except (OSError, ValueError, KeyError):
        last = None
    go, seconds, reason = decide(datetime.now(timezone.utc), os.environ["RUN_AT_IST"], last)
    print(reason, flush=True)
    time.sleep(seconds)
    with open(os.environ["GITHUB_OUTPUT"], "a") as f:
        f.write(f"go={'true' if go else 'false'}\n")


if __name__ == "__main__":
    main()
