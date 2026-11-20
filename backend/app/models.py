"""Data model.

Shared by everyone (the question lists):
    Problem      one row per LeetCode problem: title, links, difficulty, topic
    CompanyRank  where a problem sits in one company's list for one time window
                 (e.g. Meta / 3m / rank 1). A problem can have many.

Per user (each person's own practice):
    Progress     your review state for one problem: step, due date, counts.
                 No row yet = you haven't started that problem.
    Attempt      one row per time you rated a problem
    User         who you are: email, calendar-feed secret, reminder email status,
                 and when you last signed in / were last active (admin page)
    Event        activity log: one row per sign-in or rating, with the exact time
                 (the admin page's "Recent activity")

On your Mac there is one user, "local". On AWS the user id is the Cognito "sub",
a permanent id Cognito gives each account.
"""
from datetime import date, datetime
from typing import Optional

from sqlmodel import Field, SQLModel, UniqueConstraint

LOCAL_USER = "local"


class Problem(SQLModel, table=True):
    id: int = Field(primary_key=True)  # LeetCode problem number
    title: str
    slug: str
    leetcode_url: str
    neetcode_url: Optional[str] = None
    difficulty: str
    topic: str
    acceptance: Optional[float] = None


class CompanyRank(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("company", "window", "problem_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    company: str = Field(index=True)
    window: str  # "3m", "6m", "1y", "all"... whatever the source list used
    rank: int  # 1 = most frequent
    problem_id: int = Field(foreign_key="problem.id", index=True)


class Progress(SQLModel, table=True):
    user_id: str = Field(primary_key=True)
    problem_id: int = Field(primary_key=True, foreign_key="problem.id")
    step: int = -1  # index into scheduler.STEPS_DAYS; -1 = never reviewed
    reps: int = 0
    lapses: int = 0
    due_date: Optional[date] = None
    last_reviewed: Optional[date] = None


class Attempt(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: str = Field(default=LOCAL_USER, index=True)
    problem_id: int = Field(foreign_key="problem.id", index=True)
    reviewed_on: date
    rating: str
    minutes: Optional[int] = None
    notes: Optional[str] = None
    next_due: date


class User(SQLModel, table=True):
    id: str = Field(primary_key=True)
    email: Optional[str] = None
    feed_token: Optional[str] = Field(default=None, index=True, unique=True)
    reminder_subscription: Optional[str] = None  # SNS subscription ARN (AWS only)
    # the user's own settings; None = use the app's defaults (REMINDER_TIME, APP_TIMEZONE)
    reminder_time: Optional[str] = None  # "HH:MM", 24-hour, in their time zone
    timezone: Optional[str] = None  # IANA name, e.g. "America/Los_Angeles"
    last_reminded: Optional[date] = None  # their local date of the last reminder check
    # activity, for the admin page. Times are UTC. Nullable so old databases gain the columns.
    created_at: Optional[datetime] = None  # first time they opened the app
    last_seen_at: Optional[datetime] = None  # last request, updated at most every few minutes
    last_sign_in_at: Optional[datetime] = None
    sign_in_count: Optional[int] = None
    last_auth_time: Optional[int] = None  # the token's auth_time: a new value = a new sign-in


class Event(SQLModel, table=True):
    """Something a user did, with the exact time. Only ever added to, never changed."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: str = Field(index=True)
    at: datetime = Field(index=True)  # UTC
    kind: str  # "sign_in" or "review"
    problem_id: Optional[int] = None  # review only
    rating: Optional[str] = None  # review only


class SettingsIn(SQLModel):
    """Body for saving your reminder settings. Leave a field out to keep it as it is."""
    reminder_time: Optional[str] = None
    timezone: Optional[str] = None


class AttemptIn(SQLModel):
    rating: str
    minutes: Optional[int] = None
    notes: Optional[str] = None


class ProblemIn(SQLModel):
    """Body for "Add problem". Catalog fields are needed only for a new number."""
    number: int
    title: Optional[str] = None
    difficulty: Optional[str] = None
    topic: Optional[str] = None
    acceptance: Optional[float] = None
    leetcode_url: Optional[str] = None
    neetcode_url: Optional[str] = None
    no_neetcode: bool = False
    company: Optional[str] = None
    window: Optional[str] = None
    rank: Optional[int] = None  # position on the list; empty = end
