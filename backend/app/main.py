"""The HTTP API (FastAPI). Every route gets a Store from db.get_store, so the same
code runs against SQLite on your Mac and DynamoDB on AWS.

Routes under /api/ need a login on AWS (API Gateway checks the Cognito token before
the request reaches this code). /config.json, /feed/... and the web page itself don't.
"""
import hmac
import json
import os
import re
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, Optional

from fastapi import Body, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import calendar_links as cal
from . import sync
from .clock import today
from .db import SEED_DIR, SEED_WRITEBACK, STORAGE, get_store, init_db
from .models import Attempt, AttemptIn, Problem, ProblemIn
from .scheduler import RATINGS, STEPS_DAYS, schedule
from .store import RankMap, Store

# Set on AWS by Terraform; empty on your Mac.
APP_URL = os.getenv("APP_URL", "").rstrip("/")
CALENDAR_TOKEN = os.getenv("CALENDAR_TOKEN", "")
COGNITO_DOMAIN = os.getenv("COGNITO_DOMAIN", "")
COGNITO_CLIENT_ID = os.getenv("COGNITO_CLIENT_ID", "")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if STORAGE != "dynamodb":  # on AWS the data is loaded once by cloud_admin, not on every start
        init_db()
    yield


app = FastAPI(title="LeetCode Reps", lifespan=lifespan)


# ---------- helpers ----------

def rank_text(ranks: Dict[str, Dict[str, int]]) -> str:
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


def serialize(p: Problem, ranks: RankMap, t: date) -> dict:
    r = ranks.get(p.id, {})
    d = p.model_dump()
    d["ranks"] = r
    d["status"] = status(p, t)
    d["interval_days"] = STEPS_DAYS[p.step] if p.step >= 0 else None
    d["calendar_link"] = cal.google_calendar_link(p, p.due_date, rank_text(r)) if p.due_date else None
    return d


def ics_body(store: Store, t: date, days: int) -> str:
    ranks = store.rank_map()
    rows = [p for p in store.all_problems() if p.due_date and p.due_date <= t + timedelta(days=days)]
    for p in rows:  # anything overdue lands on today so it shows up
        if p.due_date < t:
            p.due_date = t
    return cal.ics_calendar(sorted(rows, key=lambda p: (p.due_date, p.id)),
                            {pid: rank_text(r) for pid, r in ranks.items()})


# ---------- API ----------

@app.get("/api/companies")
def companies(store: Store = Depends(get_store)):
    lists: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in store.all_ranks():
        lists[r.company][r.window] += 1
    return [
        {"company": c, "windows": [{"window": w, "count": n} for w, n in sorted(ws.items())]}
        for c, ws in sorted(lists.items())
    ]


@app.get("/api/problems")
def problems(company: Optional[str] = None, store: Store = Depends(get_store), t: date = Depends(today)):
    ranks = store.rank_map()
    rows = sorted(store.all_problems(), key=lambda p: p.id)
    if company:
        rows = [p for p in rows if company in ranks.get(p.id, {})]
    return [serialize(p, ranks, t) for p in rows]


@app.get("/api/due")
def due(store: Store = Depends(get_store), t: date = Depends(today)):
    ranks = store.rank_map()
    rows = [p for p in store.all_problems() if p.due_date and p.due_date <= t]
    rows.sort(key=lambda p: (p.due_date, -p.lapses, p.id))
    return [serialize(p, ranks, t) for p in rows]


@app.get("/api/upcoming")
def upcoming(days: int = 14, store: Store = Depends(get_store), t: date = Depends(today)):
    ranks = store.rank_map()
    rows = [p for p in store.all_problems() if p.due_date and t < p.due_date <= t + timedelta(days=days)]
    rows.sort(key=lambda p: (p.due_date, p.id))
    return [serialize(p, ranks, t) for p in rows]


@app.post("/api/problems")
def add_problem(body: ProblemIn, store: Store = Depends(get_store), t: date = Depends(today)):
    """Add a problem to the catalog and/or put it on a company list.
    Locally this also writes seed/problems.json and seed/companies/<company>.json."""
    n = body.number
    if n <= 0:
        raise HTTPException(422, "Problem number must be a positive LeetCode number")
    company = (body.company or "").strip()
    window = (body.window or "").strip()
    if company and not window:
        raise HTTPException(422, "Pick which list (for example 3m or 6m) to add it to")
    existing = store.get_problem(n)
    if existing and not company:
        raise HTTPException(409, f"#{n} {existing.title} is already in the catalog. "
                                 "Pick a company list to add it to, or edit problems.json to change its details.")

    entry = None
    if not existing:
        title = (body.title or "").strip()
        if not title or not body.difficulty:
            raise HTTPException(422, f"#{n} is new, so it needs a title and a difficulty")
        slug = sync.slugify(title)
        lc = (body.leetcode_url or "").strip()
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
            sync.upsert_problems(store, [{**entry, "slug": slug}])
        except ValueError as e:
            store.rollback()
            raise HTTPException(422, str(e))
        if SEED_WRITEBACK:  # catalog first, so a company list never points at a missing problem
            sync.save_problem_to_catalog(SEED_DIR, entry)

    if company:
        try:
            if SEED_WRITEBACK:
                data = sync.add_to_company_list(SEED_DIR, company, window, n, body.rank)
            else:
                # use the stored spelling if this company already exists ("meta" -> "Meta")
                name = next((r.company for r in store.all_ranks() if r.company.lower() == company.lower()), company)
                data = {"company": name,
                        "lists": sync.insert_into_list(store.company_lists(name), window, n, body.rank)}
            sync.load_company(store, data)
        except ValueError as e:
            store.rollback()
            raise HTTPException(422, str(e))

    store.commit()
    return serialize(store.get_problem(n), store.rank_map(), t)


@app.post("/api/problems/{pid}/attempts")
def record_attempt(pid: int, body: AttemptIn, store: Store = Depends(get_store), t: date = Depends(today)):
    p = store.get_problem(pid)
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
    store.add_attempt(Attempt(problem_id=pid, reviewed_on=t, rating=rating,
                              minutes=body.minutes, notes=body.notes, next_due=due_date))
    store.save_problem(p)
    store.commit()
    return serialize(store.get_problem(pid), store.rank_map(), t)


@app.get("/api/problems/{pid}/attempts")
def attempts(pid: int, store: Store = Depends(get_store)):
    return store.attempts_for(pid)


@app.post("/api/problems/{pid}/reset")
def reset(pid: int, store: Store = Depends(get_store), t: date = Depends(today)):
    p = store.get_problem(pid)
    if not p:
        raise HTTPException(404, f"Problem #{pid} is not in the database")
    p.step, p.reps, p.lapses, p.due_date, p.last_reviewed = -1, 0, 0, None, None
    store.save_problem(p)
    store.commit()
    return serialize(p, store.rank_map(), t)


@app.post("/api/companies")
def add_company(data: dict = Body(...), store: Store = Depends(get_store)):
    """Add or replace a company's lists. Same shape as seed/companies/<name>.json.
    Locally the file is saved there too, so it survives restarts and re-syncs."""
    try:
        result = sync.load_company(store, data)
    except (KeyError, ValueError, TypeError) as e:
        store.rollback()
        raise HTTPException(422, f"Could not load the company list: {e}")
    store.commit()
    if SEED_WRITEBACK:
        out = SEED_DIR / "companies" / f"{sync.slugify(result['company'])}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return result


@app.get("/api/stats")
def stats(store: Store = Depends(get_store), t: date = Depends(today)):
    rows = store.all_problems()
    return {
        "total": len(rows),
        "started": sum(1 for p in rows if p.reps > 0),
        "due_today": sum(1 for p in rows if p.due_date and p.due_date <= t),
        "reviewed_today": store.count_attempts_on(t),
        "solid": sum(1 for p in rows if p.step >= 3),  # interval of 14+ days
    }


@app.get("/api/settings")
def settings():
    """What the UI needs to know about this deployment. Behind the login on AWS,
    so the calendar feed's secret link is only shown to you."""
    feed = f"{APP_URL}/feed/{CALENDAR_TOKEN}.ics" if APP_URL and CALENDAR_TOKEN else None
    return {"calendar_feed_url": feed, "storage": STORAGE}


@app.get("/api/calendar.ics")
def calendar_ics(days: int = 30, store: Store = Depends(get_store), t: date = Depends(today)):
    return Response(ics_body(store, t, days), media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="leetcode-reps.ics"'})


@app.get("/api/health", response_class=PlainTextResponse)
def health():
    return "ok"


# ---------- public routes (no login) ----------

@app.get("/config.json", include_in_schema=False)
def config():
    """Read by the web page before anything else: tells it whether to sign in, and where."""
    auth = ({"domain": COGNITO_DOMAIN, "client_id": COGNITO_CLIENT_ID}
            if COGNITO_DOMAIN and COGNITO_CLIENT_ID else None)
    return {"auth": auth}


def feed_token_ok(file: str) -> None:
    """Runs before the database is opened, so a wrong link costs nothing.
    compare_digest takes the same time however many characters match, so the
    secret can't be guessed one character at a time."""
    token = file[:-4] if file.endswith(".ics") else file
    if not CALENDAR_TOKEN or not hmac.compare_digest(token, CALENDAR_TOKEN):
        raise HTTPException(404, "Not found")


@app.get("/feed/{file}", include_in_schema=False, dependencies=[Depends(feed_token_ok)])
def calendar_feed(store: Store = Depends(get_store), t: date = Depends(today)):
    """Google Calendar subscription. Google can't sign in to Cognito, so the URL itself
    carries a long random secret instead."""
    return Response(ics_body(store, t, days=60), media_type="text/calendar")


# ---------- frontend (built React app) ----------

DIST = Path(os.getenv("FRONTEND_DIST", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
