"""Data model.

Problem      one row per LeetCode problem, plus your review state for it
CompanyRank  where a problem sits in one company's frequency list for one
             time window (e.g. Meta / 3m / rank 1). A problem can have many.
Attempt      one row per time you solved a problem
"""
from datetime import date
from typing import Optional

from sqlmodel import Field, SQLModel, UniqueConstraint


class Problem(SQLModel, table=True):
    id: int = Field(primary_key=True)  # LeetCode problem number
    title: str
    slug: str
    leetcode_url: str
    neetcode_url: Optional[str] = None
    difficulty: str
    topic: str
    acceptance: Optional[float] = None

    # review state (company-independent: solving it counts everywhere)
    step: int = -1  # -1 = never reviewed
    reps: int = 0
    lapses: int = 0
    due_date: Optional[date] = None
    last_reviewed: Optional[date] = None


class CompanyRank(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("company", "window", "problem_id"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    company: str = Field(index=True)
    window: str  # "3m", "6m", "1y", "all"... whatever the source list used
    rank: int  # 1 = most frequent
    problem_id: int = Field(foreign_key="problem.id", index=True)


class Attempt(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    problem_id: int = Field(foreign_key="problem.id", index=True)
    reviewed_on: date
    rating: str
    minutes: Optional[int] = None
    notes: Optional[str] = None
    next_due: date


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
