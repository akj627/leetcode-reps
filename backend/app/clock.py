"""What day is it, for the scheduler?

On your Mac, the Mac's local date. On AWS, Lambda's clock is UTC, so 9 PM in New
Jersey would already count as tomorrow. APP_TIMEZONE (e.g. America/New_York)
fixes that.
"""
import os
from datetime import date, datetime
from typing import Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

APP_TIMEZONE: Optional[str] = os.getenv("APP_TIMEZONE")


def today() -> date:
    """A FastAPI dependency, so tests can replace it with a fixed date."""
    if APP_TIMEZONE and ZoneInfo:
        return datetime.now(ZoneInfo(APP_TIMEZONE)).date()
    return date.today()
