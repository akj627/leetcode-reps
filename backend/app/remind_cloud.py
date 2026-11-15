"""Daily reminder on AWS: EventBridge Scheduler runs this every morning. If anything
is due, it publishes one message to an SNS topic, and SNS emails it to you.

The email holds problem names and links but no topics, so it doesn't hint at
the approach.
"""
import os
from typing import List

from .clock import today
from .models import Problem
from .store import DynamoStore

APP_URL = os.getenv("APP_URL", "").rstrip("/")


def build_message(due: List[Problem]) -> str:
    lines = [f"{len(due)} LeetCode problem{'s' if len(due) != 1 else ''} due for a redo today.", ""]
    for p in due:
        lines.append(f"#{p.id} {p.title} ({p.difficulty})")
        lines.append(f"  {p.leetcode_url}")
    lines += ["", "Solve each from scratch, then rate it in LeetCode Reps:", APP_URL or "(app URL not set)"]
    return "\n".join(lines)


def handler(event=None, context=None) -> dict:
    t = today()
    due = sorted((p for p in DynamoStore.from_env().all_problems() if p.due_date and p.due_date <= t),
                 key=lambda p: (p.due_date, p.id))
    if not due:
        return {"due": 0, "sent": False}
    import boto3
    boto3.client("sns").publish(
        TopicArn=os.environ["REMINDER_TOPIC_ARN"],
        Subject=f"LeetCode Reps: {len(due)} due today",
        Message=build_message(due),
    )
    return {"due": len(due), "sent": True}
