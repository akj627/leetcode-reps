"""Storage: every read and write the app makes goes through a Store.

Two implementations with the same methods:

    SqlStore     SQLite on your Mac (or any SQL database SQLAlchemy supports)
    DynamoStore  DynamoDB on AWS

The routes in main.py only ever call these methods, so they don't know or care
which database is underneath. Pick one with the STORAGE environment variable
(see db.get_store). It's the repository pattern, the same idea as an
IRepository interface with two implementations in C#.

Question lists (problems, ranks) are shared. Everything else takes a user id.
"""
import os
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional

from sqlmodel import Session, delete, select

from .models import Attempt, CompanyRank, Problem, Progress, User

RankMap = Dict[int, Dict[str, Dict[str, int]]]  # problem_id -> {company: {window: rank}}


class Store:
    """The interface. Both stores implement every method below."""

    # ---- shared: the question lists
    def all_problems(self) -> List[Problem]: raise NotImplementedError
    def get_problem(self, pid: int) -> Optional[Problem]: raise NotImplementedError
    def save_problem(self, p: Problem) -> None: raise NotImplementedError

    def all_ranks(self) -> List[CompanyRank]: raise NotImplementedError
    def replace_company(self, company: str, lists: Dict[str, List[int]]) -> None:
        """Replace every list of one company. lists = {window: [problem numbers, rank 1 first]}"""
        raise NotImplementedError

    # ---- per user: progress
    def all_progress(self, user_id: str) -> Dict[int, Progress]: raise NotImplementedError
    def save_progress(self, p: Progress) -> None: raise NotImplementedError
    def delete_progress(self, user_id: str, pid: int) -> None: raise NotImplementedError

    def get_progress(self, user_id: str, pid: int) -> Progress:
        """This user's progress on one problem; a fresh, unsaved one if they haven't started it."""
        return self.all_progress(user_id).get(pid) or Progress(user_id=user_id, problem_id=pid)

    # ---- per user: attempt history
    def add_attempt(self, a: Attempt) -> None: raise NotImplementedError
    def attempts_for(self, user_id: str, pid: int) -> List[Attempt]: raise NotImplementedError  # newest first
    def count_attempts_on(self, user_id: str, day: date) -> int: raise NotImplementedError

    # ---- users
    def get_user(self, user_id: str) -> Optional[User]: raise NotImplementedError
    def save_user(self, u: User) -> None: raise NotImplementedError
    def user_by_feed_token(self, token: str) -> Optional[User]: raise NotImplementedError
    def all_users(self) -> List[User]: raise NotImplementedError
    def mark_reminded(self, user_id: str, day: date) -> None:
        """Record the reminder check for `day`. Written on its own, so it can't overwrite
        settings the user saves at the same moment (and saving settings can't undo it)."""
        raise NotImplementedError

    # ---- transactions (DynamoDB writes immediately, so these are no-ops there)
    def commit(self) -> None: pass
    def rollback(self) -> None: pass

    # ---- shared helpers built on the methods above
    def due_problems(self, user_id: str, day: date) -> List[Problem]:
        """The problems this user should redo on `day` (or earlier), oldest due first."""
        due = sorted((pr for pr in self.all_progress(user_id).values() if pr.due_date and pr.due_date <= day),
                     key=lambda pr: (pr.due_date, pr.problem_id))
        if not due:
            return []
        catalog = {p.id: p for p in self.all_problems()}
        return [catalog[pr.problem_id] for pr in due if pr.problem_id in catalog]

    def rank_map(self) -> RankMap:
        out: RankMap = defaultdict(lambda: defaultdict(dict))
        for r in self.all_ranks():
            out[r.problem_id][r.company][r.window] = r.rank
        return out

    def company_lists(self, company: str) -> Dict[str, List[int]]:
        """One company's lists rebuilt from the stored ranks, in rank order."""
        rows = sorted((r for r in self.all_ranks() if r.company == company), key=lambda r: (r.window, r.rank))
        lists: Dict[str, List[int]] = {}
        for r in rows:
            lists.setdefault(r.window, []).append(r.problem_id)
        return lists


# ---------------------------------------------------------------- SQL

class SqlStore(Store):
    def __init__(self, session: Session):
        self.s = session

    def all_problems(self):
        return list(self.s.exec(select(Problem)).all())

    def get_problem(self, pid):
        return self.s.get(Problem, pid)

    def save_problem(self, p):
        self.s.add(p)
        self.s.flush()

    def all_ranks(self):
        return list(self.s.exec(select(CompanyRank)).all())

    def replace_company(self, company, lists):
        self.s.exec(delete(CompanyRank).where(CompanyRank.company == company))
        for window, numbers in lists.items():
            for rank, n in enumerate(numbers, start=1):
                self.s.add(CompanyRank(company=company, window=window, rank=rank, problem_id=n))
        self.s.flush()

    def all_progress(self, user_id):
        return {p.problem_id: p for p in self.s.exec(select(Progress).where(Progress.user_id == user_id))}

    def get_progress(self, user_id, pid):
        return self.s.get(Progress, (user_id, pid)) or Progress(user_id=user_id, problem_id=pid)

    def save_progress(self, p):
        self.s.merge(p)  # insert or update by primary key (user_id, problem_id)
        self.s.flush()

    def delete_progress(self, user_id, pid):
        self.s.exec(delete(Progress).where(Progress.user_id == user_id, Progress.problem_id == pid))
        self.s.flush()

    def add_attempt(self, a):
        self.s.add(a)
        self.s.flush()

    def attempts_for(self, user_id, pid):
        return list(self.s.exec(select(Attempt).where(Attempt.user_id == user_id, Attempt.problem_id == pid)
                                .order_by(Attempt.reviewed_on.desc(), Attempt.id.desc())).all())

    def count_attempts_on(self, user_id, day):
        return len(self.s.exec(select(Attempt).where(Attempt.user_id == user_id, Attempt.reviewed_on == day)).all())

    def get_user(self, user_id):
        return self.s.get(User, user_id)

    def save_user(self, u):
        self.s.merge(u)
        self.s.flush()

    def user_by_feed_token(self, token):
        return self.s.exec(select(User).where(User.feed_token == token)).first()

    def all_users(self):
        return list(self.s.exec(select(User)).all())

    def mark_reminded(self, user_id, day):
        u = self.s.get(User, user_id)
        if u:
            u.last_reminded = day
            self.s.add(u)
            self.s.flush()

    def commit(self):
        self.s.commit()

    def rollback(self):
        self.s.rollback()


# ---------------------------------------------------------------- DynamoDB

# Single-table design: one table, items told apart by their keys.
#
#   PK                    SK                          item
#   PROBLEM               000001                      one problem (shared)
#   RANK                  Meta#3m#000001              one row of one company list (shared)
#   PROGRESS#<user>       000001                      one user's progress on problem #1
#   ATTEMPT#<user>#1      2026-11-12#1731400000000    one rating of problem #1
#   DAY#<user>            2026-11-12                  counter: ratings that user made that day
#   USER                  <user>                      email, feed token, reminder subscription
#   FEED                  <secret token>              which user a calendar feed link belongs to
#
# Every read the app needs is then one Query or one GetItem on a known key.

_dynamo = None


def _table(name: str):
    """Reuse one boto3 connection per Lambda container (cheaper, faster)."""
    global _dynamo
    if _dynamo is None:
        import boto3  # only needed in DynamoDB mode
        _dynamo = boto3.resource("dynamodb")
    return _dynamo.Table(name)


def _to_dynamo(v):
    if isinstance(v, float):
        return Decimal(str(v))  # DynamoDB stores numbers as Decimal, never float
    if isinstance(v, date):
        return v.isoformat()
    return v


def _num(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


def _day(v) -> Optional[date]:
    return date.fromisoformat(v) if v else None


PROBLEM_FIELDS = ["id", "title", "slug", "leetcode_url", "neetcode_url", "difficulty", "topic", "acceptance"]
PROGRESS_FIELDS = ["step", "reps", "lapses", "due_date", "last_reviewed"]


class DynamoStore(Store):
    def __init__(self, table):
        self.t = table

    @classmethod
    def from_env(cls) -> "DynamoStore":
        return cls(_table(os.environ["TABLE_NAME"]))

    def _query(self, **kw) -> List[dict]:
        items, start = [], None
        while True:  # a Query returns at most 1 MB per page, so follow the pages
            if start:
                kw["ExclusiveStartKey"] = start
            res = self.t.query(ConsistentRead=True, **kw)
            items += res["Items"]
            start = res.get("LastEvaluatedKey")
            if not start:
                return items

    def _pk(self, pk: str, prefix: Optional[str] = None) -> List[dict]:
        from boto3.dynamodb.conditions import Key
        cond = Key("PK").eq(pk)
        if prefix:
            cond = cond & Key("SK").begins_with(prefix)
        return self._query(KeyConditionExpression=cond)

    def _get(self, pk: str, sk: str) -> Optional[dict]:
        return self.t.get_item(Key={"PK": pk, "SK": sk}, ConsistentRead=True).get("Item")

    # ---- problems
    @staticmethod
    def _problem(item: dict) -> Problem:
        p = Problem(**{f: _num(item.get(f)) for f in PROBLEM_FIELDS})
        if isinstance(p.acceptance, int):
            p.acceptance = float(p.acceptance)
        return p

    def all_problems(self):
        return [self._problem(i) for i in self._pk("PROBLEM")]

    def get_problem(self, pid):
        item = self._get("PROBLEM", f"{pid:06d}")
        return self._problem(item) if item else None

    def save_problem(self, p):
        item = {f: _to_dynamo(getattr(p, f)) for f in PROBLEM_FIELDS}
        self.t.put_item(Item={"PK": "PROBLEM", "SK": f"{p.id:06d}", **item})

    # ---- company lists
    def all_ranks(self):
        return [CompanyRank(company=i["company"], window=i["window"], rank=_num(i["rank"]),
                            problem_id=_num(i["problem_id"])) for i in self._pk("RANK")]

    def replace_company(self, company, lists):
        old = self._pk("RANK", f"{company}#")
        with self.t.batch_writer() as b:  # batches of 25 under the hood
            for i in old:
                b.delete_item(Key={"PK": i["PK"], "SK": i["SK"]})
        with self.t.batch_writer() as b:
            for window, numbers in lists.items():
                for rank, n in enumerate(numbers, start=1):
                    b.put_item(Item={"PK": "RANK", "SK": f"{company}#{window}#{rank:06d}",
                                     "company": company, "window": window, "rank": rank, "problem_id": n})

    # ---- progress
    @staticmethod
    def _progress(user_id: str, i: dict) -> Progress:
        p = Progress(user_id=user_id, problem_id=_num(i["problem_id"]),
                     step=_num(i["step"]), reps=_num(i["reps"]), lapses=_num(i["lapses"]))
        p.due_date, p.last_reviewed = _day(i.get("due_date")), _day(i.get("last_reviewed"))
        return p

    def all_progress(self, user_id):
        return {p.problem_id: p for p in (self._progress(user_id, i) for i in self._pk(f"PROGRESS#{user_id}"))}

    def get_progress(self, user_id, pid):
        item = self._get(f"PROGRESS#{user_id}", f"{pid:06d}")
        return self._progress(user_id, item) if item else Progress(user_id=user_id, problem_id=pid)

    def save_progress(self, p):
        item = {f: _to_dynamo(getattr(p, f)) for f in PROGRESS_FIELDS}
        self.t.put_item(Item={"PK": f"PROGRESS#{p.user_id}", "SK": f"{p.problem_id:06d}",
                              "problem_id": p.problem_id, **item})

    def delete_progress(self, user_id, pid):
        self.t.delete_item(Key={"PK": f"PROGRESS#{user_id}", "SK": f"{pid:06d}"})

    # ---- attempts
    def add_attempt(self, a):
        if a.id is None:
            a.id = time.time_ns() // 1000  # microseconds: unique and sortable
        item = {k: _to_dynamo(v) for k, v in a.model_dump().items()}
        self.t.put_item(Item={"PK": f"ATTEMPT#{a.user_id}#{a.problem_id}",
                              "SK": f"{a.reviewed_on.isoformat()}#{a.id}", **item})
        # atomic counter: ADD increments in place, safe even with two writes at once
        self.t.update_item(Key={"PK": f"DAY#{a.user_id}", "SK": a.reviewed_on.isoformat()},
                           UpdateExpression="ADD n :one", ExpressionAttributeValues={":one": 1})

    @staticmethod
    def _attempt(i: dict) -> Attempt:
        a = Attempt(**{k: _num(v) for k, v in i.items() if k not in ("PK", "SK")})
        a.reviewed_on, a.next_due = _day(i["reviewed_on"]), _day(i["next_due"])
        return a

    def attempts_for(self, user_id, pid):
        out = [self._attempt(i) for i in self._pk(f"ATTEMPT#{user_id}#{pid}")]
        return sorted(out, key=lambda a: (a.reviewed_on, a.id), reverse=True)

    def count_attempts_on(self, user_id, day):
        item = self._get(f"DAY#{user_id}", day.isoformat())
        return _num(item["n"]) if item else 0

    # ---- users
    USER_FIELDS = ["email", "feed_token", "reminder_subscription", "reminder_time", "timezone"]

    @staticmethod
    def _user(i: dict) -> User:
        u = User(id=i["SK"], **{f: i.get(f) for f in DynamoStore.USER_FIELDS})
        u.last_reminded = _day(i.get("last_reminded"))
        return u

    def get_user(self, user_id):
        item = self._get("USER", user_id)
        return self._user(item) if item else None

    def save_user(self, u):
        old = self.get_user(u.id)
        # update_item sets just these fields, leaving last_reminded (written by mark_reminded) alone
        names = {f"#{f}": f for f in self.USER_FIELDS}
        values = {f":{f}": getattr(u, f) for f in self.USER_FIELDS}
        self.t.update_item(Key={"PK": "USER", "SK": u.id},
                           UpdateExpression="SET " + ", ".join(f"#{f} = :{f}" for f in self.USER_FIELDS),
                           ExpressionAttributeNames=names, ExpressionAttributeValues=values)
        if old and old.feed_token and old.feed_token != u.feed_token:  # link was reset: retire the old one
            self.t.delete_item(Key={"PK": "FEED", "SK": old.feed_token})
        if u.feed_token:
            self.t.put_item(Item={"PK": "FEED", "SK": u.feed_token, "user_id": u.id})

    def user_by_feed_token(self, token):
        item = self._get("FEED", token)
        return self.get_user(item["user_id"]) if item else None

    def all_users(self):
        return [self._user(i) for i in self._pk("USER")]

    def mark_reminded(self, user_id, day):
        self.t.update_item(Key={"PK": "USER", "SK": user_id}, UpdateExpression="SET last_reminded = :d",
                           ExpressionAttributeValues={":d": day.isoformat()})
