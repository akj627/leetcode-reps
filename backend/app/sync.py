"""Load the question lists from JSON into the database.

seed/problems.json            the problem catalog (one entry per LeetCode problem)
seed/companies/<name>.json    one file per company, e.g. meta.json, robinhood.json

Problem entry:
    {"number": 1, "title": "Two Sum", "difficulty": "Easy", "topic": "Arrays & Hashing",
     "acceptance": 58.0,
     "leetcode_url": "https://leetcode.com/problems/two-sum/",       # optional, derived from title
     "neetcode_url": "https://neetcode.io/solutions/two-sum"}        # optional, null = none

Company file:
    {"company": "Robinhood", "updated": "2026-11",
     "lists": {"3m": [1, 15, 20], "6m": [1, 20, 146, 15]},   # problem numbers, rank 1 first
     "problems": [ ...optional extra problem entries not yet in problems.json... ]}

sync_all() runs on every start. It updates problem details and replaces each
company's lists, and never touches review progress or attempt history.
"""
import json
import re
from pathlib import Path
from typing import Optional

from sqlmodel import Session, delete, select

from .models import CompanyRank, Problem

DIFFICULTIES = {"easy": "Easy", "medium": "Medium", "hard": "Hard"}


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9\s-]", "", title.lower()).strip()
    return re.sub(r"-+", "-", re.sub(r"\s+", "-", s))


def upsert_problems(session: Session, entries: list[dict]) -> int:
    added = 0
    for e in entries:
        n = int(e["number"])
        diff = DIFFICULTIES.get(str(e.get("difficulty", "")).lower())
        if not e.get("title") or not diff:
            raise ValueError(f"Problem #{n} needs a title and a difficulty of Easy, Medium or Hard")
        slug = e.get("slug") or slugify(e["title"])
        fields = dict(
            title=e["title"], slug=slug, difficulty=diff,
            topic=e.get("topic") or "Uncategorized",
            acceptance=e.get("acceptance"),
            leetcode_url=e.get("leetcode_url") or f"https://leetcode.com/problems/{slug}/",
            neetcode_url=e.get("neetcode_url", f"https://neetcode.io/solutions/{slug}"),
        )
        p = session.get(Problem, n)
        if p:
            for k, v in fields.items():
                setattr(p, k, v)
        else:
            p = Problem(id=n, **fields)
            added += 1
        session.add(p)
    session.flush()
    return added


def load_company(session: Session, data: dict) -> dict:
    company = (data.get("company") or "").strip()
    if not company:
        raise ValueError("The company file needs a \"company\" name")
    added = upsert_problems(session, data.get("problems", []))
    lists = data.get("lists") or {}
    if not lists:
        raise ValueError(f"{company} has no lists")
    session.exec(delete(CompanyRank).where(CompanyRank.company == company))
    for window, numbers in lists.items():
        seen = set()
        for rank, n in enumerate(numbers, start=1):
            n = int(n)
            if n in seen:
                raise ValueError(f"{company} {window}: #{n} appears twice")
            seen.add(n)
            if not session.get(Problem, n):
                raise ValueError(f"{company} {window}: #{n} is not in problems.json or this file's \"problems\"")
            session.add(CompanyRank(company=company, window=window, rank=rank, problem_id=n))
    session.flush()
    return {"company": company, "added_problems": added,
            "lists": {w: len(v) for w, v in lists.items()}}


def sync_all(session: Session, seed_dir: Path) -> list[dict]:
    catalog = json.loads((seed_dir / "problems.json").read_text(encoding="utf-8"))
    upsert_problems(session, catalog["problems"])
    results = []
    for f in sorted((seed_dir / "companies").glob("*.json")):
        results.append(load_company(session, json.loads(f.read_text(encoding="utf-8"))))
    session.commit()
    return results


# ---------- writing back to the JSON files (used by "Add problem") ----------

def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)  # atomic, so a crash never leaves a half-written file


def save_problem_to_catalog(seed_dir: Path, entry: dict) -> None:
    """Add or replace one entry in problems.json, keeping it sorted by number."""
    path = seed_dir / "problems.json"
    catalog = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"problems": []}
    n = int(entry["number"])
    problems = [p for p in catalog.get("problems", []) if int(p["number"]) != n]
    problems.append(entry)
    catalog["problems"] = sorted(problems, key=lambda p: int(p["number"]))
    _write_json(path, catalog)


def company_file(seed_dir: Path, company: str) -> Path:
    """The file holding this company's lists. Matches on the "company" field first,
    so a hand-named file like meta.json is found for "Meta"."""
    folder = seed_dir / "companies"
    for f in sorted(folder.glob("*.json")):
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("company", "").lower() == company.lower():
                return f
        except (ValueError, OSError):
            continue
    return folder / f"{slugify(company)}.json"


def add_to_company_list(seed_dir: Path, company: str, window: str, number: int,
                        rank: Optional[int] = None) -> dict:
    """Put a problem on one company list at `rank` (1 = top), or at the end.
    If it is already on that list it moves. Returns the updated company data."""
    path = company_file(seed_dir, company)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"company": company, "lists": {}}
    lst = [int(x) for x in data.setdefault("lists", {}).get(window, []) if int(x) != number]
    pos = len(lst) if not rank or rank > len(lst) else max(rank, 1) - 1
    lst.insert(pos, number)
    data["lists"][window] = lst
    _write_json(path, data)
    return data
