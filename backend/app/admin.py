"""The admin page (/admin): everyone's sign-ins and practice, in one table.

Who counts as an admin: the emails in ADMIN_EMAILS (comma-separated). On AWS,
Terraform sets it to your owner_email. The email comes from the verified Cognito
token, and only you can create Cognito accounts (invite-only), so nobody can give
themselves your email. Everyone else gets 404 Not found, as if there were no admin
page at all. On your Mac there's no sign-in, so the single local user is the admin.

Where the numbers come from:
    invited         Cognito's user list (ListUsers): everyone you invited, including
                    people who haven't signed in yet. AWS only (needs USER_POOL_ID).
    joined, last    the User record: created_at, last_sign_in_at, sign_in_count,
    sign-in, active last_seen_at (written by users.current_user)
    practice        their Progress rows and the per-day rating counts
    recent activity Event log: one entry per sign-in and per rating
"""
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import Depends, HTTPException

from . import clock, notify
from .db import STORAGE
from .models import LOCAL_USER, User
from .store import Store
from .users import current_user

ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}
USER_POOL_ID = os.getenv("USER_POOL_ID", "")
RECENT_DAYS = 30  # how far back "Recent activity" and the 7-day counts look
RECENT_SHOWN = 100


def is_admin(user: User) -> bool:
    if STORAGE != "dynamodb" and user.id == LOCAL_USER:
        return True  # your Mac: no sign-in, one user
    return bool(user.email) and user.email.lower() in ADMIN_EMAILS


def require_admin(user: User = Depends(current_user)) -> User:
    if not is_admin(user):
        raise HTTPException(404, "Not found")
    return user


def invited_users() -> List[dict]:
    """Everyone with a Cognito account, i.e. everyone you invited. [] when not on AWS."""
    if not USER_POOL_ID:
        return []
    import boto3
    out = []
    for page in boto3.client("cognito-idp").get_paginator("list_users").paginate(UserPoolId=USER_POOL_ID):
        for u in page["Users"]:
            if u.get("UserStatus") == "EXTERNAL_PROVIDER":  # a Google login linked to an invite, not a person
                continue
            attrs = {a["Name"]: a["Value"] for a in u.get("Attributes", [])}
            out.append({"sub": attrs.get("sub") or u["Username"], "email": (attrs.get("email") or "").lower(),
                        "invited_at": u.get("UserCreateDate"), "enabled": u.get("Enabled", True)})
    return out


def _iso(t: Optional[datetime]) -> Optional[str]:
    t = clock.as_utc(t)
    return t.isoformat() if t else None


def _reminders(u: User) -> str:
    if not notify.available():
        return "n/a"  # local: the Mac notification does this job
    return notify.status(u.reminder_subscription)


def user_row(store: Store, u: User, now: datetime, invite: Optional[dict]) -> dict:
    progress = list(store.all_progress(u.id).values())
    daily = store.daily_counts(u.id)
    t = clock.now(u.timezone, now).date()  # today where they are
    last14 = [daily.get(t - timedelta(days=13 - i), 0) for i in range(14)]
    return {
        "id": u.id,
        "email": u.email or ("(this Mac)" if u.id == LOCAL_USER else None),
        "status": "disabled" if invite and not invite["enabled"] else "active",
        "is_admin": is_admin(u),
        "invited_at": _iso(invite and invite["invited_at"]),
        "joined_at": _iso(u.created_at),
        "last_sign_in_at": _iso(u.last_sign_in_at),
        "sign_ins": u.sign_in_count or 0,
        "last_seen_at": _iso(u.last_seen_at),
        "started": sum(1 for p in progress if p.reps > 0),
        "solid": sum(1 for p in progress if p.step >= 3),
        "due": sum(1 for p in progress if p.due_date and p.due_date <= t),
        "reviews_7d": sum(last14[-7:]),
        "reviews_total": sum(daily.values()),
        "last_review_on": max(daily).isoformat() if daily else None,
        "activity_14d": last14,  # oldest first, ending today
        "timezone": u.timezone or clock.APP_TIMEZONE,
        "reminder_time": u.reminder_time or clock.DEFAULT_REMINDER_TIME,
        "reminders": _reminders(u),
    }


def overview(store: Store, now: datetime) -> dict:
    invites = invited_users()
    by_sub = {i["sub"]: i for i in invites}
    by_email = {i["email"]: i for i in invites if i["email"]}
    matched = set()

    rows = []
    for u in store.all_users():
        invite = by_sub.get(u.id) or by_email.get((u.email or "").lower())
        if invite:
            matched.add(invite["sub"])
        rows.append(user_row(store, u, now, invite))
    for i in invites:  # invited, never opened the app
        if i["sub"] not in matched:
            rows.append({"id": i["sub"], "email": i["email"], "status": "invited" if i["enabled"] else "disabled",
                         "is_admin": i["email"] in ADMIN_EMAILS, "invited_at": _iso(i["invited_at"]),
                         "sign_ins": 0, "started": 0, "solid": 0, "due": 0, "reviews_7d": 0,
                         "reviews_total": 0, "activity_14d": [0] * 14})

    events = store.events_since(now - timedelta(days=RECENT_DAYS))
    emails: Dict[str, Optional[str]] = {r["id"]: r.get("email") for r in rows}
    titles = {p.id: p.title for p in store.all_problems()} if events else {}
    week_ago = now - timedelta(days=7)
    recent = [{"at": _iso(e.at), "user_id": e.user_id, "email": emails.get(e.user_id), "kind": e.kind,
               "problem_id": e.problem_id, "title": titles.get(e.problem_id), "rating": e.rating}
              for e in events[:RECENT_SHOWN]]

    return {
        "generated_at": _iso(now),
        "summary": {
            "users": sum(1 for r in rows if r["status"] == "active"),
            "invited": sum(1 for r in rows if r["status"] == "invited"),
            "active_7d": sum(1 for r in rows if r.get("last_seen_at") and clock.as_utc(
                datetime.fromisoformat(r["last_seen_at"])) >= week_ago),
            "sign_ins_7d": sum(1 for e in events if e.kind == "sign_in" and clock.as_utc(e.at) >= week_ago),
            "reviews_7d": sum(r["reviews_7d"] for r in rows),
        },
        "users": sorted(rows, key=lambda r: (r.get("last_seen_at") or "", r.get("invited_at") or ""), reverse=True),
        "recent": recent,
    }
