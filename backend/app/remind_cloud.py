"""Reminder emails on AWS. EventBridge Scheduler runs this every 30 minutes.

Each user picks their own reminder time and time zone (Schedule tab; the app's
defaults otherwise). On each run, a user is due an email if, where they are:
  - it's at or after their reminder time, but less than an hour after it
    (each run covers half an hour, so a late or skipped run is still caught), and
  - they haven't been checked yet today (last_reminded), so it's once a day.
If anything is due for them, it publishes one SNS message tagged with their user
id. Each user's email subscription has a filter for their own id, so SNS delivers
every message to exactly one person (see notify.py).

The email holds problem names and links but no topics, so it doesn't hint at
the approach.
"""
import os
from datetime import datetime, timedelta
from typing import List, Optional

from . import clock, notify
from .models import Problem, User
from .store import DynamoStore

WINDOW = timedelta(hours=1)

APP_URL = os.getenv("APP_URL", "").rstrip("/")


def build_message(due: List[Problem]) -> str:
    lines = [f"{len(due)} LeetCode problem{'s' if len(due) != 1 else ''} due for a redo today.", ""]
    for p in due:
        lines.append(f"#{p.id} {p.title} ({p.difficulty})")
        lines.append(f"  {p.leetcode_url}")
    lines += ["", "Solve each from scratch, then rate it in LeetRepeat:", APP_URL or "(app URL not set)",
              "", "Solve it. Forget it. LeetRepeat.",
              "", "To stop these emails, turn reminders off on the app's Schedule tab."]
    return "\n".join(lines)


def is_reminder_time(user: User, local_now: datetime) -> bool:
    """Within an hour after this user's reminder time, and not yet checked today."""
    h, m = (int(x) for x in (user.reminder_time or clock.DEFAULT_REMINDER_TIME).split(":"))
    target = local_now.replace(hour=h, minute=m, second=0, microsecond=0)
    return target <= local_now < target + WINDOW and user.last_reminded != local_now.date()


def handler(event=None, context=None, utc_now: Optional[datetime] = None) -> dict:
    store = DynamoStore.from_env()
    sent = checked = 0
    for user in store.all_users():
        if not user.reminder_subscription:
            continue
        local_now = clock.now(user.timezone, utc_now)
        if not is_reminder_time(user, local_now):
            continue
        checked += 1
        due = store.due_problems(user.id, local_now.date())
        if due:
            notify.publish(user.id, f"LeetRepeat: {len(due)} due today", build_message(due))
            sent += 1
        store.mark_reminded(user.id, local_now.date())  # once a day, even if nothing was due
    return {"checked": checked, "emails": sent}
