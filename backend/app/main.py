"""The HTTP API (FastAPI). Every route gets a Store from db.get_store, so the same
code runs against SQLite on your Mac and DynamoDB on AWS, and a User from
users.current_user, so each person sees only their own progress.

Routes under /api/ need a login on AWS (API Gateway checks the Cognito token before
the request reaches this code). /config.json, /feed/... and the web page itself don't.
"""
import json
import os
import re
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Optional

from fastapi import Body, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import calendar_links as cal
from . import admin, notify, sync
from . import clock
from .db import SEED_DIR, SEED_WRITEBACK, STORAGE, get_store, init_db
from .models import Attempt, AttemptIn, Event, Problem, ProblemIn, Progress, SettingsIn, User
from .scheduler import RATINGS, STEPS_DAYS, schedule
from .store import RankMap, Store
from .users import current_user, new_feed_token

# Set on AWS by Terraform; empty on your Mac.
APP_URL = os.getenv("APP_URL", "").rstrip("/")
COGNITO_DOMAIN = os.getenv("COGNITO_DOMAIN", "")
COGNITO_CLIENT_ID = os.getenv("COGNITO_CLIENT_ID", "")
COGNITO_PROVIDER = os.getenv("COGNITO_PROVIDER", "")  # e.g. "Google": send people straight there


@asynccontextmanager
async def lifespan(_: FastAPI):
    if STORAGE != "dynamodb":  # on AWS the data is loaded once by cloud_admin, not on every start
        init_db()
    yield


app = FastAPI(title="LeetRepeat", lifespan=lifespan)


def today(user: User = Depends(current_user)) -> date:
    """Today's date where this user is (their time zone, or the app's default).
    A dependency, so tests can replace it with a fixed date."""
    return clock.today(user.timezone)


# ---------- helpers ----------

def rank_text(ranks: Dict[str, Dict[str, int]]) -> str:
    parts = []
    for company in sorted(ranks):
        wins = ", ".join(f"{w} #{r}" for w, r in sorted(ranks[company].items()))
        parts.append(f"{company} {wins}")
    return " · ".join(parts)


def card(p: Problem, pr: Optional[Progress]) -> SimpleNamespace:
    """One problem as one user sees it: shared catalog fields plus their own progress."""
    pr = pr or Progress(user_id="", problem_id=p.id)
    return SimpleNamespace(**p.model_dump(), step=pr.step, reps=pr.reps, lapses=pr.lapses,
                           due_date=pr.due_date, last_reviewed=pr.last_reviewed)


def status(c: SimpleNamespace, t: date) -> str:
    if c.reps == 0:
        return "new"
    if c.due_date and c.due_date <= t:
        return "due"
    return "scheduled"


def serialize(c: SimpleNamespace, ranks: RankMap, t: date, at: Optional[str] = None) -> dict:
    r = ranks.get(c.id, {})
    d = dict(vars(c))
    d["ranks"] = r
    d["status"] = status(c, t)
    d["interval_days"] = STEPS_DAYS[c.step] if c.step >= 0 else None
    d["calendar_link"] = cal.google_calendar_link(c, c.due_date, rank_text(r), at) if c.due_date else None
    return d


def cards(store: Store, user: User):
    progress = store.all_progress(user.id)
    return [card(p, progress.get(p.id)) for p in store.all_problems()]


def one(store: Store, user: User, pid: int, t: date) -> dict:
    p = store.get_problem(pid)
    return serialize(card(p, store.get_progress(user.id, pid)), store.rank_map(), t, user.reminder_time)


def ics_body(store: Store, user: User, t: date, days: int) -> str:
    ranks = store.rank_map()
    rows = [c for c in cards(store, user) if c.due_date and c.due_date <= t + timedelta(days=days)]
    for c in rows:  # anything overdue lands on today so it shows up
        if c.due_date < t:
            c.due_date = t
    return cal.ics_calendar(sorted(rows, key=lambda c: (c.due_date, c.id)),
                            {pid: rank_text(r) for pid, r in ranks.items()}, user.reminder_time)


def feed_url(user: User) -> Optional[str]:
    return f"{APP_URL}/feed/{user.feed_token}.ics" if APP_URL and user.feed_token else None


# ---------- API: problems and progress ----------

@app.get("/api/companies")
def companies(store: Store = Depends(get_store), user: User = Depends(current_user)):
    lists: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for r in store.all_ranks():
        lists[r.company][r.window] += 1
    return [
        {"company": c, "windows": [{"window": w, "count": n} for w, n in sorted(ws.items())]}
        for c, ws in sorted(lists.items())
    ]


@app.get("/api/problems")
def problems(company: Optional[str] = None, store: Store = Depends(get_store),
             user: User = Depends(current_user), t: date = Depends(today)):
    ranks = store.rank_map()
    rows = sorted(cards(store, user), key=lambda c: c.id)
    if company:
        rows = [c for c in rows if company in ranks.get(c.id, {})]
    return [serialize(c, ranks, t, user.reminder_time) for c in rows]


@app.get("/api/due")
def due(store: Store = Depends(get_store), user: User = Depends(current_user), t: date = Depends(today)):
    ranks = store.rank_map()
    rows = [c for c in cards(store, user) if c.due_date and c.due_date <= t]
    rows.sort(key=lambda c: (c.due_date, -c.lapses, c.id))
    return [serialize(c, ranks, t, user.reminder_time) for c in rows]


@app.get("/api/upcoming")
def upcoming(days: int = 14, store: Store = Depends(get_store),
             user: User = Depends(current_user), t: date = Depends(today)):
    ranks = store.rank_map()
    rows = [c for c in cards(store, user) if c.due_date and t < c.due_date <= t + timedelta(days=days)]
    rows.sort(key=lambda c: (c.due_date, c.id))
    return [serialize(c, ranks, t, user.reminder_time) for c in rows]


@app.post("/api/problems")
def add_problem(body: ProblemIn, store: Store = Depends(get_store),
                user: User = Depends(current_user), t: date = Depends(today)):
    """Add a problem to the shared catalog and/or put it on a company list.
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
    return one(store, user, n, t)


@app.post("/api/problems/{pid}/attempts")
def record_attempt(pid: int, body: AttemptIn, store: Store = Depends(get_store),
                   user: User = Depends(current_user), t: date = Depends(today)):
    if not store.get_problem(pid):
        raise HTTPException(404, f"Problem #{pid} is not in the database")
    rating = body.rating.lower()
    if rating not in RATINGS:
        raise HTTPException(422, f"Rating must be one of: {', '.join(RATINGS)}")
    pr = store.get_progress(user.id, pid)
    new_step, due_date = schedule(pr.step, rating, t)
    pr.step, pr.due_date, pr.last_reviewed = new_step, due_date, t
    pr.reps += 1
    if rating == "again" and pr.reps > 1:
        pr.lapses += 1
    store.add_attempt(Attempt(user_id=user.id, problem_id=pid, reviewed_on=t, rating=rating,
                              minutes=body.minutes, notes=body.notes, next_due=due_date))
    store.save_progress(pr)
    store.add_event(Event(user_id=user.id, at=clock.utc_now(), kind="review", problem_id=pid, rating=rating))
    store.commit()
    return one(store, user, pid, t)


@app.get("/api/problems/{pid}/attempts")
def attempts(pid: int, store: Store = Depends(get_store), user: User = Depends(current_user)):
    return store.attempts_for(user.id, pid)


@app.post("/api/problems/{pid}/reset")
def reset(pid: int, store: Store = Depends(get_store), user: User = Depends(current_user),
          t: date = Depends(today)):
    if not store.get_problem(pid):
        raise HTTPException(404, f"Problem #{pid} is not in the database")
    store.delete_progress(user.id, pid)  # history stays
    store.commit()
    return one(store, user, pid, t)


@app.post("/api/companies")
def add_company(data: dict = Body(...), store: Store = Depends(get_store), user: User = Depends(current_user)):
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
def stats(store: Store = Depends(get_store), user: User = Depends(current_user), t: date = Depends(today)):
    progress = store.all_progress(user.id).values()
    return {
        "total": len(store.all_problems()),
        "started": sum(1 for p in progress if p.reps > 0),
        "due_today": sum(1 for p in progress if p.due_date and p.due_date <= t),
        "reviewed_today": store.count_attempts_on(user.id, t),
        "solid": sum(1 for p in progress if p.step >= 3),  # interval of 14+ days
    }


@app.get("/api/calendar.ics")
def calendar_ics(days: int = 30, store: Store = Depends(get_store), user: User = Depends(current_user),
                 t: date = Depends(today)):
    return Response(ics_body(store, user, t, days), media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="leetcode-reps.ics"'})


# ---------- API: you (account, calendar link, reminder email) ----------

def me_view(user: User) -> dict:
    return {
        "email": user.email,
        "calendar_feed_url": feed_url(user),
        # your settings, with what applies when you haven't chosen
        "reminder_time": user.reminder_time or clock.DEFAULT_REMINDER_TIME,
        "timezone": user.timezone or clock.APP_TIMEZONE,
        "timezone_saved": bool(user.timezone),
        # local: the Mac notification (scripts/install-mac-reminder.sh) does this job
        "reminders": notify.status(user.reminder_subscription) if notify.available() else "unavailable",
    }


@app.get("/api/me")
def me(user: User = Depends(current_user)):
    return me_view(user)


@app.post("/api/me/reminders")
def set_reminders(on: bool = Body(..., embed=True), store: Store = Depends(get_store),
                  user: User = Depends(current_user)):
    """Turn your daily reminder email on (SNS sends you a confirm link) or off."""
    if not notify.available():
        raise HTTPException(409, "Email reminders are only available in the AWS version")
    if on:
        if not user.email:
            raise HTTPException(422, "Your account has no email address")
        if notify.status(user.reminder_subscription) == "off":
            user.reminder_subscription = notify.subscribe(user.email, user.id)
    else:
        notify.unsubscribe(user.reminder_subscription)
        user.reminder_subscription = None
    store.save_user(user)
    store.commit()
    return me_view(user)


@app.post("/api/me/settings")
def save_settings(body: SettingsIn, store: Store = Depends(get_store), user: User = Depends(current_user)):
    """Your reminder time and time zone. The time zone also decides when your day
    starts, so it changes which problems count as due today."""
    if body.reminder_time is not None:
        if not clock.TIME_RE.match(body.reminder_time):
            raise HTTPException(422, "Reminder time must be HH:MM in 24-hour time, e.g. 07:30")
        user.reminder_time = body.reminder_time
    if body.timezone is not None:
        if not clock.valid_timezone(body.timezone):
            raise HTTPException(422, f"Unknown time zone: {body.timezone}")
        user.timezone = body.timezone
    store.save_user(user)
    store.commit()
    return me_view(user)


@app.post("/api/me/calendar-link")
def reset_calendar_link(store: Store = Depends(get_store), user: User = Depends(current_user)):
    """Make a new calendar link; the old one stops working (use it if a link leaked)."""
    user.feed_token = new_feed_token()
    store.save_user(user)
    store.commit()
    return me_view(user)


# ---------- API: admin page (/admin), only for ADMIN_EMAILS; everyone else gets 404 ----------

@app.get("/api/admin/overview")
def admin_overview(store: Store = Depends(get_store), user: User = Depends(admin.require_admin)):
    return admin.overview(store, clock.utc_now())


@app.get("/api/health", response_class=PlainTextResponse)
def health():
    return "ok"


# ---------- public routes (no login) ----------

@app.get("/config.json", include_in_schema=False)
def config():
    """Read by the web page before anything else: tells it whether to sign in, and where."""
    auth = ({"domain": COGNITO_DOMAIN, "client_id": COGNITO_CLIENT_ID, "provider": COGNITO_PROVIDER or None}
            if COGNITO_DOMAIN and COGNITO_CLIENT_ID else None)
    return {"auth": auth}


def feed_token(file: str) -> str:
    """Runs before the database is opened (route dependencies go first), so junk links cost nothing."""
    token = file[:-4] if file.endswith(".ics") else file
    if not re.fullmatch(r"[A-Za-z0-9_-]{30,64}", token):
        raise HTTPException(404, "Not found")
    return token


@app.get("/feed/{file}", include_in_schema=False, dependencies=[Depends(feed_token)])
def calendar_feed(token: str = Depends(feed_token), store: Store = Depends(get_store)):
    """Google Calendar subscription. Google can't sign in to Cognito, so each user's
    link carries their own long random secret, and the secret says whose calendar it is."""
    user = store.user_by_feed_token(token)
    if not user:
        raise HTTPException(404, "Not found")
    return Response(ics_body(store, user, clock.today(user.timezone), days=60), media_type="text/calendar")


# ---------- frontend (built React app) ----------

DIST = Path(os.getenv("FRONTEND_DIST", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = DIST / path
        return FileResponse(f if path and f.is_file() else DIST / "index.html")
