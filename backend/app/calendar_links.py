"""Google Calendar links and .ics export.

Events are 30-minute blocks at REMINDER_TIME (default 08:00) in whatever time
zone your Google Calendar uses, so Google's own default notification fires.
"""
import os
from datetime import date, datetime, timezone
from typing import Dict, List, Optional
from urllib.parse import urlencode

from .models import Problem

REMINDER_TIME = os.getenv("REMINDER_TIME", "08:00")


def _times(due: date) -> tuple[str, str]:
    h, m = (int(x) for x in REMINDER_TIME.split(":"))
    start = datetime(due.year, due.month, due.day, h, m)
    end_min = m + 30
    end = datetime(due.year, due.month, due.day, h + end_min // 60, end_min % 60)
    fmt = "%Y%m%dT%H%M%S"
    return start.strftime(fmt), end.strftime(fmt)


def event_title(q: Problem) -> str:
    return f"LeetRepeat: #{q.id} {q.title}"


def event_details(q: Problem, ranks: str = "") -> str:
    # No topic/pattern here on purpose: the event shouldn't hint at the approach.
    extra = f" · {ranks}" if ranks else ""
    nc = f"NeetCode: {q.neetcode_url}\n" if q.neetcode_url else ""
    return (
        f"LeetCode: {q.leetcode_url}\n{nc}\n"
        f"{q.difficulty}{extra}\n"
        f"Solve it again from scratch, then rate it in the app.\nSolve it. Forget it. LeetRepeat."
    )


def google_calendar_link(q: Problem, due: date, ranks: str = "") -> str:
    start, end = _times(due)
    params = {
        "action": "TEMPLATE",
        "text": event_title(q),
        "dates": f"{start}/{end}",
        "details": event_details(q, ranks),
        "location": q.leetcode_url,
    }
    return "https://calendar.google.com/calendar/render?" + urlencode(params)


def _ics_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics_calendar(questions: List[Problem], ranks: Optional[Dict[int, str]] = None) -> str:
    ranks = ranks or {}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//LeetRepeat//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:LeetRepeat",
    ]
    for q in questions:
        if not q.due_date:
            continue
        start, end = _times(q.due_date)
        lines += [
            "BEGIN:VEVENT",
            f"UID:lc-{q.id}-{q.due_date.isoformat()}@leetcode-reps",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{start}",
            f"DTEND:{end}",
            f"SUMMARY:{_ics_escape(event_title(q))}",
            f"DESCRIPTION:{_ics_escape(event_details(q, ranks.get(q.id, '')))}",
            f"URL:{q.leetcode_url}",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "DESCRIPTION:LeetRepeat",
            "TRIGGER:-PT0M",
            "END:VALARM",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
