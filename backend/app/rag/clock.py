"""The single source of "today" for knowledge applicability (dates are Indian calendar days)."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

INDIA = ZoneInfo("Asia/Kolkata")


def india_today() -> date:
    return datetime.now(INDIA).date()
