"""Weekly scheduler for the self-hosted knowledge-sync container (no cron daemon, no Docker socket).

    python -m app.scheduler            run ``sync-run --trigger schedule`` every Sunday 03:00 IST
    python -m app.scheduler --next     print the next run time and exit

Same schedule as the hosted cron job (``30 21 * * 6`` UTC). The job itself holds the database lease, limits its own
runtime and writes the durable ``sync_run`` row; this module only decides when to start it, never publishes, and
kills a run that outlives the job's own watchdog. If the container was down at the scheduled time, the missed run is
started once after start-up. A database with no scheduled run yet simply waits for the next Sunday.
"""

from __future__ import annotations

import argparse
import logging
import signal
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

INDIA = ZoneInfo("Asia/Kolkata")
WEEKDAY, HOUR = 6, 3  # Sunday 03:00 IST
WEEK = timedelta(days=7)
START_DELAY_S = 60  # let the database settle after a host start before a catch-up run
log = logging.getLogger("app.scheduler")


def next_run(now: datetime) -> datetime:
    """The first Sunday 03:00 IST strictly after ``now`` (timezone-aware)."""
    local = now.astimezone(INDIA)
    slot = local.replace(hour=HOUR, minute=0, second=0, microsecond=0) + timedelta(days=(WEEKDAY - local.weekday()) % 7)
    return slot if slot > local else slot + WEEK


def missed(last_started: datetime | None, now: datetime) -> bool:
    """True if a scheduled run has happened before, but not since the most recent slot."""
    return last_started is not None and last_started < next_run(now) - WEEK


def last_scheduled_start(url: str) -> datetime | None:
    from sqlalchemy import func, select

    from app.db.models import SyncRun
    from app.db.session import Database

    db = Database(url)
    try:
        with db.session() as s:
            at = s.scalar(select(func.max(SyncRun.started_at)).where(SyncRun.trigger == "schedule"))
        return at.replace(tzinfo=UTC) if at else None
    finally:
        db.engine.dispose()


def run_once(timeout_s: float, command: list[str] | None = None) -> int:
    command = command or [sys.executable, "-m", "app.cli", "sync-run", "--trigger", "schedule"]
    try:
        code = subprocess.run(command, timeout=timeout_s, check=False).returncode  # noqa: S603 - fixed arguments
    except subprocess.TimeoutExpired:
        log.error("sync run exceeded %ds and was stopped", timeout_s)
        return 124
    log.log(logging.INFO if code == 0 else logging.WARNING, "sync run finished exit_code=%d", code)
    return code


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--next", action="store_true")
    args = p.parse_args(argv)
    if args.next:
        print(next_run(datetime.now(UTC)).isoformat())
        return 0
    from app.config import get_settings
    from app.logging_config import configure_logging

    settings = get_settings()
    configure_logging(settings)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    timeout = settings.sync_max_runtime_s + 120  # the job's own watchdog fires first, at +60 s
    try:
        catch_up = missed(last_scheduled_start(settings.database_url), datetime.now(UTC))
    except Exception as exc:  # noqa: BLE001 - keep the normal schedule even if this check fails
        log.warning("could not check for a missed run error=%s", type(exc).__name__)
        catch_up = False
    if catch_up:
        log.info("the last scheduled run was missed; starting it now")
        if not stop.wait(START_DELAY_S):
            run_once(timeout)
    while not stop.is_set():
        due = next_run(datetime.now(UTC))
        log.info("next knowledge sync at %s", due.isoformat())
        while not stop.is_set() and (left := (due - datetime.now(UTC)).total_seconds()) > 0:
            stop.wait(min(left, 3600))  # wall clock is re-read hourly, so clock corrections cannot shift the slot
        if not stop.is_set():
            run_once(timeout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
