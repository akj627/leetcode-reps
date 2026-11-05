# LeetCode Reps

Spaced-repetition practice for company-tagged LeetCode lists. Solve a problem, rate it
(Again / Hard / Good / Easy), and the app schedules when you redo it. Reminders come
from Google Calendar events, a daily desktop notification, and the app's Today screen.

- **Backend:** Python, FastAPI, SQLModel, SQLite (Postgres on AWS)
- **Frontend:** React + Vite
- **Question lists:** JSON files in `backend/seed/`, re-synced on every start

New to the code? Start with [CODEBASE.md](CODEBASE.md), a guided tour of every file.

## Run it locally

Needs Python 3.9+ (the one that ships with macOS works) and Node 18+.

```bash
scripts/run.sh            # first run creates the venv, builds the UI, opens http://localhost:8000
REBUILD=1 scripts/run.sh  # rebuild the UI after changing frontend code
```

Your progress lives in `backend/data/reps.db`. Back up that one file.

### Daily reminder on macOS

```bash
scripts/install-mac-reminder.sh        # every day at 08:00
scripts/install-mac-reminder.sh 19 30  # or pick a time
```

It reads the database directly, so the app doesn't need to be running.

### Google Calendar

- After every rating, the toast has **+ Add to Google Calendar**. It opens a prefilled
  event for the next redo date with the LeetCode and NeetCode links.
- **Schedule → Download next 30 days (.ics)**, then Google Calendar → Settings →
  Import & export, adds everything at once.
- Event time defaults to 08:00. Change it with `REMINDER_TIME=07:30 scripts/run.sh`.

### Develop

```bash
cd backend && .venv/bin/uvicorn app.main:app --reload   # API on :8000, docs at /docs
cd frontend && npm run dev                              # UI on :5173, proxies /api
cd backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest
```

## Question lists (JSON)

```
backend/seed/problems.json          every problem: number, title, difficulty, topic,
                                    acceptance, leetcode_url, neetcode_url
backend/seed/companies/meta.json    {"company": "Meta", "lists": {"3m": [1, 4, 15, ...], "6m": [...]}}
```

Each company list holds problem numbers in frequency order, so the first entry is rank 1.
Edit the files and restart. The app updates titles, links and ranks, and never touches
your review history.

**Adding problems from the app:** click **+ Add problem**. Enter the LeetCode number, title
and difficulty; topic and links are optional. To put it on a company list, fill in Company,
List (e.g. `3m`) and optionally Rank (empty = end of list). A new company name creates a new
company file. Entering a number that's already in the catalog just adds it to the list you pick.
Everything is written back to the JSON files below, so additions survive restarts.

**Adding a company by hand** (Robinhood, say): create `backend/seed/companies/robinhood.json`:

```json
{
  "company": "Robinhood",
  "updated": "2026-11",
  "lists": { "6m": [1, 146, 20, 3] },
  "problems": [
    { "number": 2034, "title": "Stock Price Fluctuation", "difficulty": "Medium", "topic": "Heaps & Priority Queues" }
  ]
}
```

`problems` is only needed for problem numbers that aren't already in `problems.json`.
You can also `POST` the same JSON to `/api/companies`; that saves the file for you.
Progress is per problem, so a problem you've solved for Meta is already scheduled when
it shows up in Robinhood's list.

**NeetCode links** default to `https://neetcode.io/solutions/<leetcode-slug>`. If one is
wrong, fix `neetcode_url` in `problems.json`, or set it to `null` to hide the link.

## How scheduling works

Each problem sits on a ladder of 1 → 3 → 7 → 14 → 30 → 60 → 120 days.
Again drops it to 1 day, Hard keeps the step, Good moves one step up, Easy moves two.
The rating buttons show the resulting interval before you click. The logic is in
`backend/app/scheduler.py`.

## Deploy to AWS (later)

The `Dockerfile` builds the UI and API into one image that listens on port 8000.

1. Push the image to ECR and run it on **App Runner** (simplest) or ECS Fargate.
2. Use **RDS Postgres** for storage: set
   `DATABASE_URL=postgresql+psycopg://user:pass@host:5432/reps` and add `psycopg[binary]`
   to `requirements.txt`. Without it, mount a volume at `/data` for SQLite.
3. Put it behind auth (an App Runner custom domain with Cognito, or an ALB with OIDC),
   because the app has no login of its own.
4. For reminders when your laptop is off: an **EventBridge Scheduler** rule runs
   `python -m app.remind` daily. Swap its `notify()` for **SES** email, or have Google
   Calendar subscribe to `https://<your-domain>/api/calendar.ics`, which works once
   the app is publicly reachable.
