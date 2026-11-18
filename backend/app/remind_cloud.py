"""Daily reminder on AWS: EventBridge Scheduler runs this every morning.

For every user who turned reminders on, it works out what's due for them and
publishes one SNS message tagged with their user id. Each user's email
subscription has a filter for their own id, so SNS delivers every message to
exactly one person (see notify.py).

The email holds problem names and links but no topics, so it doesn't hint at
the approach.
"""
import os
from typing import List

from . import notify
from .clock import today
from .models import Problem
from .store import DynamoStore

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


def handler(event=None, context=None) -> dict:
    store, t = DynamoStore.from_env(), today()
    sent = 0
    for user in store.all_users():
        if not user.reminder_subscription:
            continue
        due = store.due_problems(user.id, t)
        if due:
            notify.publish(user.id, f"LeetRepeat: {len(due)} due today", build_message(due))
            sent += 1
    return {"emails": sent}
