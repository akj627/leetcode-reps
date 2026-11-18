"""What day and time is it, for one user?

Each user can pick their own time zone (Schedule tab). Without one, the app's
default applies: APP_TIMEZONE on AWS (Terraform sets America/New_York; Lambda's
own clock is UTC, so 9 PM in New Jersey would otherwise count as tomorrow), and
the Mac's own clock locally.
"""
import os
import re
from datetime import date, datetime, timezone
from typing import Optional

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

APP_TIMEZONE: Optional[str] = os.getenv("APP_TIMEZONE")
DEFAULT_REMINDER_TIME = os.getenv("REMINDER_TIME", "08:00")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")  # 24-hour HH:MM


def valid_timezone(tz: str) -> bool:
    try:
        ZoneInfo(tz)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def now(tz: Optional[str] = None, utc_now: Optional[datetime] = None) -> datetime:
    """The current time in `tz` (or the default zone). utc_now lets tests pick the moment."""
    zone = tz or APP_TIMEZONE
    moment = utc_now or datetime.now(timezone.utc)
    if zone:
        return moment.astimezone(ZoneInfo(zone))
    return moment.astimezone()  # the machine's local zone (your Mac)


def today(tz: Optional[str] = None) -> date:
    return now(tz).date()
