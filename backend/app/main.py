import json
import re
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from fastapi import Body, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, select

from . import calendar_links as cal
from .db import SEED_DIR, get_session, init_db
from .sync import (add_to_company_list, load_company, save_problem_to_catalog,
                   slugify, upsert_problems)
from .models import Attempt, AttemptIn, CompanyRank, Problem, ProblemIn
from .scheduler import RATINGS, STEPS_DAYS, schedule


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="LeetCode Reps", lifespan=lifespan)


def today() -> date:
    """Overridable in tests."""
    return date.today()


# ---------- helpers ----------

def rank_map(session: Session) -> dict[int, dict[str, dict[str, int]]]:
    """problem_id -> {company: {window: rank}}"""
    out: dict[int, dict[str, dict[str, int]]] = defaultdict(lambda: defaultdict(dict))
    for r in session.exec(select(CompanyRank)):
        out[r.problem_id][r.company][r.window] = r.rank
    return out


def rank_text(ranks: dict[str, dict[str, int]]) -> str:
    parts = []
    for company in sorted(ranks):
        wins = ", ".join(f"{w} #{r}" for w, r in sorted(ranks[company].items()))
        parts.append(f"{company} {wins}")
    return " · ".join(parts)


def status(p: Problem, t: date) -> str:
    if p.reps == 0:
        return "new"
    if p.due_date and p.due_date <= t:
        return "due"
    return "scheduled"


def serialize(p: Problem, ranks: dict, t: date) -> dict:
    r = ranks.get(p.id, {})
    d = p.model_dump()
    d["ranks"] = r
    d["status"] = status(p, t)
    d["interval_days"] = STEPS_DAYS[p.step] if p.step >= 0 else None
    d["calendar_link"] = cal.google_calendar_link(p, p.due_date, rank_text(r)) if p.due_date else None
    return d


# ---------- API ----------

@app.get("/api/companies")
def companies(session: Session = Depends(get_session)):
    lists: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in session.exec(select(CompanyRank)):
        lists[r.company][r.window] += 1
    return [
        {"company": c, "windows": [{"window": w, "count": n} for w, n in sorted(ws.items())]}
        for c, ws in sorted(lists.items())
    ]


@app.get("/api/problems")
def problems(company: Optional[str] = None, session: Session = Depends(get_session), t: date = Depends(today)):
    ranks = rank_map(session)
    rows = session.exec(select(Problem)).all()
    if company:
        rows = [p for p in rows if company in ranks.get(p.id, {})]
    return [serialize(p, ranks, t) for p in rows]


@app.get("/api/due")
def due(session: Session = Depends(get_session), t: date = Depends(today)):
    ranks = rank_map(session)
    rows = session.exec(select(Problem).where(Problem.due_date <= t)).all()
    rows.sort(key=lambda p: (p.due_date, p.lapses * -1, p.id))
    return [serialize(p, ranks, t) for p in rows]


@app.get("/api/upcoming")
def upcoming(days: int = 14, session: Session = Depends(get_session), t: date = Depends(today)):
    ranks = rank_map(session)
    rows = session.exec(
        select(Problem).where(Problem.due_date > t, Problem.due_date <= t + timedelta(days=days))
    ).all()
    rows.sort(key=lambda p: (p.due_date, p.id))
    return [serialize(p, ranks, t) for p in rows]


@app.post("/api/problems")
def add_problem(body: ProblemIn, session: Session = Depends(get_session), t: date = Depends(today)):
    """Add a problem to the catalog and/or put it on a company list.
    Writes seed/problems.json and seed/companies/<company>.json so it survives restarts."""
    n = body.number
    if n <= 0:
        raise HTTPException(422, "Problem number must be a positive LeetCode number")
    company = (body.company or "").strip()
    window = (body.window or "").strip()
    if company and not window:
        raise HTTPException(422, "Pick which list (for example 3m or 6m) to add it to")
    existing = session.get(Problem, n)
    if existing and not company:
        raise HTTPException(409, f"#{n} {existing.title} is already in the catalog. "
                                 "Pick a company list to add it to, or edit problems.json to change its details.")

    entry = None
    if not existing:
        title = (body.title or "").strip()
        if not title or not body.difficulty:
            raise HTTPException(422, f"#{n} is new, so it needs a title and a difficulty")
        slug = slugify(title)
        lc = (body.leetcode_url or "").strip()
        if lc:
            m = re.search(r"leetcode\.com/problems/([a-z0-9-]+)", lc)
            if m:
                slug = m.group(1)
        entry = {"number": n, "title": title, "difficulty": body.difficulty.strip().capitalize(),
                 "topic": (body.topic or "").strip() or "Uncategorized"}
        if body.acceptance is not None:
            entry["acceptance"] = body.acceptance
        entry["leetcode_url"] = lc or f"https://leetcode.com/problems/{slug}/"
        entry["neetcode_url"] = None if body.no_neetcode else (
            (body.neetcode_url or "").strip() or f"https://neetcode.io/solutions/{slug}")
        try:
            upsert_problems(session, [{**entry, "slug": slug}])
        except ValueError as e:
            session.rollback()
            raise HTTPException(422, str(e))

    if entry:  # catalog first, so a company list never points at a missing problem
        save_problem_to_catalog(SEED_DIR, entry)
    if company:
        try:
            load_company(session, add_to_company_list(SEED_DIR, company, window, n, body.rank))
        except ValueError as e:
            session.rollback()
            raise HTTPException(422, str(e))

    session.commit()
    p = session.get(Problem, n)
    return serialize(p, rank_map(session), t)


@app.post("/api/problems/{pid}/attempts")
def record_attempt(pid: int, body: AttemptIn, session: Session = Depends(get_session), t: date = Depends(today)):
    p = session.get(Problem, pid)
    if not p:
        raise HTTPException(404, f"Problem #{pid} is not in the database")
    rating = body.rating.lower()
    if rating not in RATINGS:
        raise HTTPException(422, f"Rating must be one of: {', '.join(RATINGS)}")
    new_step, due_date = schedule(p.step, rating, t)
    p.step, p.due_date, p.last_reviewed = new_step, due_date, t
    p.reps += 1
    if rating == "again" and p.reps > 1:
        p.lapses += 1
    session.add(Attempt(problem_id=pid, reviewed_on=t, rating=rating,
                        minutes=body.minutes, notes=body.notes, next_due=due_date))
    session.add(p)
    session.commit()
    session.refresh(p)
    return serialize(p, rank_map(session), t)


@app.get("/api/problems/{pid}/attempts")
def attempts(pid: int, session: Session = Depends(get_session)):
    return session.exec(
        select(Attempt).where(Attempt.problem_id == pid).order_by(Attempt.reviewed_on.desc(), Attempt.id.desc())
    ).all()


@app.post("/api/problems/{pid}/reset")
def reset(pid: int, session: Session = Depends(get_session), t: date = Depends(today)):
    p = session.get(Problem, pid)
    if not p:
        raise HTTPException(404, f"Problem #{pid} is not in the database")
    p.step, p.reps, p.lapses, p.due_date, p.last_reviewed = -1, 0, 0, None, None
    session.add(p)
    session.commit()
    return serialize(p, rank_map(session), t)


@app.post("/api/companies")
def add_company(data: dict = Body(...), session: Session = Depends(get_session)):
    """Add or replace a company's lists. Same shape as seed/companies/<name>.json.
    The file is saved there too, so it survives restarts and re-syncs."""
    try:
        result = load_company(session, data)
    except (KeyError, ValueError, TypeError) as e:
        session.rollback()
        raise HTTPException(422, f"Could not load the company list: {e}")
    session.commit()
    out = SEED_DIR / "companies" / f"{slugify(result['company'])}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return result


@app.get("/api/stats")
def stats(session: Session = Depends(get_session), t: date = Depends(today)):
    rows = session.exec(select(Problem)).all()
    reviews_today = len(session.exec(select(Attempt).where(Attempt.reviewed_on == t)).all())
    return {
        "total": len(rows),
        "started": sum(1 for p in rows if p.reps > 0),
        "due_today": sum(1 for p in rows if p.due_date and p.due_date <= t),
        "reviewed_today": reviews_today,
        "solid": sum(1 for p in rows if p.step >= 3),  # interval of 14+ days
    }


@app.get("/api/calendar.ics")
def calendar_ics(days: int = 30, session: Session = Depends(get_session), t: date = Depends(today)):
    ranks = rank_map(session)
    rows = session.exec(select(Problem).where(Problem.due_date <= t + timedelta(days=days))).all()
    # anything overdue lands on today so it shows up
    for p in rows:
        if p.due_date < t:
            p.due_date = t
    body = cal.ics_calendar(sorted(rows, key=lambda p: p.due_date),
                            {pid: rank_text(r) for pid, r in ranks.items()})
    return Response(body, media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="leetcode-reps.ics"'})


@app.get("/api/health", response_class=PlainTextResponse)
def health():
    return "ok"


# ---------- frontend (built React app) ----------

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
