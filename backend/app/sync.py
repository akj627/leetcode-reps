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

sync_all() runs on every local start (and via cloud_admin on AWS). It updates problem details and replaces each
company's lists, and never touches review progress or attempt history.
"""
import json
import re
from pathlib import Path
from typing import Dict, List, Optional

from .models import Problem
from .store import Store

DIFFICULTIES = {"easy": "Easy", "medium": "Medium", "hard": "Hard"}


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9\s-]", "", title.lower()).strip()
    return re.sub(r"-+", "-", re.sub(r"\s+", "-", s))


def _catalog_fields(e: dict) -> dict:
    """Validate one problem entry from JSON and return its catalog fields."""
    n = int(e["number"])
    diff = DIFFICULTIES.get(str(e.get("difficulty", "")).lower())
    if not e.get("title") or not diff:
        raise ValueError(f"Problem #{n} needs a title and a difficulty of Easy, Medium or Hard")
    slug = e.get("slug") or slugify(e["title"])
    return dict(
        title=e["title"], slug=slug, difficulty=diff,
        topic=e.get("topic") or "Uncategorized",
        acceptance=e.get("acceptance"),
        leetcode_url=e.get("leetcode_url") or f"https://leetcode.com/problems/{slug}/",
        neetcode_url=e.get("neetcode_url", f"https://neetcode.io/solutions/{slug}"),
    )


def upsert_problems(store: Store, entries: List[dict]) -> int:
    """Insert new problems; update catalog fields of existing ones. Progress is never touched.
    Every entry is validated before anything is written."""
    prepared = [(int(e["number"]), _catalog_fields(e)) for e in entries]
    if not prepared:
        return 0
    existing = {p.id: p for p in store.all_problems()}
    added = 0
    for n, fields in prepared:
        p = existing.get(n)
        if p is None:
            p, added = Problem(id=n), added + 1
        changed = any(getattr(p, k, None) != v for k, v in fields.items())
        if changed:
            for k, v in fields.items():
                setattr(p, k, v)
            store.save_problem(p)
    return added


def load_company(store: Store, data: dict) -> dict:
    """Replace one company's lists. Validates every list before writing anything."""
    company = (data.get("company") or "").strip()
    if not company:
        raise ValueError("The company file needs a \"company\" name")
    lists = data.get("lists") or {}
    if not lists:
        raise ValueError(f"{company} has no lists")
    extra = data.get("problems", [])
    for e in extra:
        _catalog_fields(e)
    known = {p.id for p in store.all_problems()} | {int(e["number"]) for e in extra}
    clean: Dict[str, List[int]] = {}
    for window, numbers in lists.items():
        seen = []
        for n in numbers:
            n = int(n)
            if n in seen:
                raise ValueError(f"{company} {window}: #{n} appears twice")
            if n not in known:
                raise ValueError(f"{company} {window}: #{n} is not in problems.json or this file's \"problems\"")
            seen.append(n)
        clean[window] = seen
    added = upsert_problems(store, extra)
    store.replace_company(company, clean)
    return {"company": company, "added_problems": added,
            "lists": {w: len(v) for w, v in clean.items()}}


def sync_all(store: Store, seed_dir: Path) -> List[dict]:
    """Load problems.json and every companies/*.json into the store."""
    catalog = json.loads((seed_dir / "problems.json").read_text(encoding="utf-8"))
    upsert_problems(store, catalog["problems"])
    results = []
    for f in sorted((seed_dir / "companies").glob("*.json")):
        results.append(load_company(store, json.loads(f.read_text(encoding="utf-8"))))
    store.commit()
    return results


def insert_into_list(lists: Dict[str, List[int]], window: str, number: int,
                     rank: Optional[int] = None) -> Dict[str, List[int]]:
    """Put `number` on lists[window] at `rank` (1 = top) or at the end; moves it if already there."""
    lst = [int(x) for x in lists.get(window, []) if int(x) != number]
    pos = len(lst) if not rank or rank > len(lst) else max(rank, 1) - 1
    lst.insert(pos, number)
    return {**lists, window: lst}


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
    data["lists"] = insert_into_list(data.get("lists") or {}, window, number, rank)
    _write_json(path, data)
    return data
