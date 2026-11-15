"""Storage: every read and write the app makes goes through a Store.

Two implementations with the same methods:

    SqlStore     SQLite on your Mac (or any SQL database SQLAlchemy supports)
    DynamoStore  DynamoDB on AWS

The routes in main.py only ever call these methods, so they don't know or care
which database is underneath. Pick one with the STORAGE environment variable
(see db.get_store). It's the repository pattern, the same idea as an
IRepository interface with two implementations in C#.
"""
import os
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional

from sqlmodel import Session, delete, select

from .models import Attempt, CompanyRank, Problem

RankMap = Dict[int, Dict[str, Dict[str, int]]]  # problem_id -> {company: {window: rank}}


class Store:
    """The interface. Both stores implement every method below."""

    # problems: catalog fields and review progress live on the same object
    def all_problems(self) -> List[Problem]: raise NotImplementedError
    def get_problem(self, pid: int) -> Optional[Problem]: raise NotImplementedError
    def save_problem(self, p: Problem) -> None: raise NotImplementedError

    # company lists
    def all_ranks(self) -> List[CompanyRank]: raise NotImplementedError
    def replace_company(self, company: str, lists: Dict[str, List[int]]) -> None:
        """Replace every list of one company. lists = {window: [problem numbers, rank 1 first]}"""
        raise NotImplementedError

    # attempt history
    def add_attempt(self, a: Attempt) -> None: raise NotImplementedError
    def attempts_for(self, pid: int) -> List[Attempt]: raise NotImplementedError  # newest first
    def count_attempts_on(self, day: date) -> int: raise NotImplementedError

    # transactions (DynamoDB writes immediately, so these are no-ops there)
    def commit(self) -> None: pass
    def rollback(self) -> None: pass

    # ---- shared helpers built on the methods above ----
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

    def add_attempt(self, a):
        self.s.add(a)
        self.s.flush()

    def attempts_for(self, pid):
        return list(self.s.exec(select(Attempt).where(Attempt.problem_id == pid)
                                .order_by(Attempt.reviewed_on.desc(), Attempt.id.desc())).all())

    def count_attempts_on(self, day):
        return len(self.s.exec(select(Attempt).where(Attempt.reviewed_on == day)).all())

    def commit(self):
        self.s.commit()

    def rollback(self):
        self.s.rollback()


# ---------------------------------------------------------------- DynamoDB

# Single-table design: one table, items told apart by their keys.
#
#   PK                SK                         item
#   PROBLEM           000001                     one problem: catalog + progress
#   RANK              Meta#3m#000001             one row of one company list
#   ATTEMPT#1         2026-11-12#1731400000000   one rating of problem #1
#   DAY               2026-11-12                 counter: ratings made that day
#
# Every read the app needs is then a single Query on one PK.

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


PROBLEM_FIELDS = ["id", "title", "slug", "leetcode_url", "neetcode_url", "difficulty", "topic",
                  "acceptance", "step", "reps", "lapses", "due_date", "last_reviewed"]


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

    # problems
    @staticmethod
    def _problem(item: dict) -> Problem:
        p = Problem(**{f: _num(item.get(f)) for f in PROBLEM_FIELDS if f not in ("due_date", "last_reviewed")})
        p.due_date, p.last_reviewed = _day(item.get("due_date")), _day(item.get("last_reviewed"))
        if isinstance(p.acceptance, int):
            p.acceptance = float(p.acceptance)
        return p

    def all_problems(self):
        return [self._problem(i) for i in self._pk("PROBLEM")]

    def get_problem(self, pid):
        item = self.t.get_item(Key={"PK": "PROBLEM", "SK": f"{pid:06d}"}, ConsistentRead=True).get("Item")
        return self._problem(item) if item else None

    def save_problem(self, p):
        item = {f: _to_dynamo(getattr(p, f)) for f in PROBLEM_FIELDS}
        self.t.put_item(Item={"PK": "PROBLEM", "SK": f"{p.id:06d}", **item})

    # company lists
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

    # attempts
    def add_attempt(self, a):
        if a.id is None:
            a.id = time.time_ns() // 1000  # microseconds: unique and sortable
        item = {k: _to_dynamo(v) for k, v in a.model_dump().items()}
        self.t.put_item(Item={"PK": f"ATTEMPT#{a.problem_id}", "SK": f"{a.reviewed_on.isoformat()}#{a.id}", **item})
        # atomic counter: ADD increments in place, safe even with two writes at once
        self.t.update_item(Key={"PK": "DAY", "SK": a.reviewed_on.isoformat()},
                           UpdateExpression="ADD n :one", ExpressionAttributeValues={":one": 1})

    def attempts_for(self, pid):
        out = []
        for i in self._pk(f"ATTEMPT#{pid}"):
            a = Attempt(**{k: _num(v) for k, v in i.items() if k not in ("PK", "SK")})
            a.reviewed_on, a.next_due = _day(i["reviewed_on"]), _day(i["next_due"])
            out.append(a)
        return sorted(out, key=lambda a: (a.reviewed_on, a.id), reverse=True)

    def count_attempts_on(self, day):
        item = self.t.get_item(Key={"PK": "DAY", "SK": day.isoformat()}, ConsistentRead=True).get("Item")
        return _num(item["n"]) if item else 0
