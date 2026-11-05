# How LeetCode Reps works

A guided tour of the code. Read it top to bottom once, then use it as a map.
Every file mentioned is small enough to read in one sitting.

## The big picture

```
 Browser (React UI)                         Your Mac
 ┌──────────────────────────┐   HTTP/JSON   ┌───────────────────────────────┐
 │ frontend/src/App.jsx     │ ────────────► │ FastAPI  backend/app/main.py  │
 │  Today / All / Schedule  │ ◄──────────── │  routes under /api/...        │
 │ frontend/src/api.js      │               │        │                      │
 └──────────────────────────┘               │        ▼                      │
                                            │ SQLModel  backend/app/models.py
 Google Calendar  ◄── links / .ics file ─── │        │                      │
                                            │        ▼                      │
 macOS notification ◄── app/remind.py ───── │ SQLite  backend/data/reps.db  │
                                            │        ▲                      │
                                            │ JSON seed files ── app/sync.py│
                                            └───────────────────────────────┘
```

Two kinds of data, kept apart on purpose:

| Kind | Lives in | Who changes it | Survives |
|---|---|---|---|
| **Question lists**: titles, links, difficulty, topic, company ranks | `backend/seed/problems.json`, `backend/seed/companies/*.json` | You (by hand or via **+ Add problem**) | Restarts; it's the source of truth |
| **Your progress**: ratings, next due date, attempt history, notes | `backend/data/reps.db` (SQLite) | The app, when you rate a problem | Everything; back up this file |

On every start the app copies the question lists from JSON into the database.
It never overwrites progress columns, so you can edit JSON freely.

## Reading order

1. `backend/app/scheduler.py`: the core rule, about 40 lines with no dependencies.
2. `backend/app/models.py`: the three database tables.
3. `backend/app/sync.py`: how JSON becomes database rows, and how rows get written back.
4. `backend/app/main.py`: every API route.
5. `frontend/src/api.js` and then `frontend/src/App.jsx`: the UI.
6. `backend/tests/test_app.py`: executable examples of everything above.

## Backend, file by file

### `scheduler.py`: the spaced-repetition rule

```python
STEPS_DAYS = [1, 3, 7, 14, 30, 60, 120]
```

Each problem has a `step`, an index into that list (`-1` means never reviewed).
A rating moves the step:

| Rating | New step | Meaning |
|---|---|---|
| again | 0 | Back to tomorrow |
| hard | same (at least 0) | Repeat the same interval |
| good | +1 | Next interval |
| easy | +2 | Skip one interval |

`schedule(step, rating, today)` returns `(new_step, due_date)`. That's the
whole algorithm. To make the intervals longer or shorter, change `STEPS_DAYS`.
`frontend/src/api.js` has a copy (`previewDays`) so the buttons can show "3d"
before you click. Keep the two in sync.

### `models.py`: the tables

SQLModel is Pydantic and SQLAlchemy in one: each class is both a database table
and a typed object (a C# entity class plus its DTO).

- **`Problem`**: one row per LeetCode problem, keyed by its LeetCode number.
  The first half is catalog data (title, slug, links, difficulty, topic). The
  second half is your progress (`step`, `reps`, `lapses`, `due_date`,
  `last_reviewed`). Progress is per problem, not per company, so solving Two Sum
  counts for Meta and Robinhood alike.
- **`CompanyRank`**: "problem X is rank N on company C's list W", e.g. Meta /
  3m / #1. This is what makes the app company-agnostic: a company is just a value
  in this table.
- **`Attempt`**: one row each time you rate a problem, holding the date, rating,
  minutes, notes and the due date it produced. History is append-only.
- **`AttemptIn`, `ProblemIn`**: request bodies only (no `table=True`), the same
  idea as request DTOs.

### `db.py`: connection and startup

- `DATABASE_URL` defaults to `sqlite:///backend/data/reps.db`. Setting it to a
  Postgres URL is all it takes to switch databases.
- `init_db()` creates any missing tables (`SQLModel.metadata.create_all`), then
  calls `sync_all()` to load the JSON. It runs once at startup through
  FastAPI's `lifespan` hook in `main.py`.
- `get_session()` is a FastAPI *dependency*: each request gets its own database
  session, closed when the request ends (similar to a scoped `DbContext` in
  ASP.NET).

### `sync.py`: JSON in and out

Reading (on every start):
- `upsert_problems()` inserts new problems and updates catalog fields on
  existing ones. It never touches the progress columns. The NeetCode link
  defaults to `neetcode.io/solutions/<slug>` unless the JSON says otherwise
  (`null` hides it).
- `load_company()` deletes that company's `CompanyRank` rows and re-inserts them
  from the JSON lists, where list position = rank. It validates as it goes:
  duplicate numbers and unknown problems are rejected with a clear message.
- `sync_all()` runs both over `problems.json` and every file in `companies/`.

Writing (used by **+ Add problem**):
- `save_problem_to_catalog()` adds a problem to `problems.json`, keeping it sorted.
- `add_to_company_list()` inserts a number into one list at a rank, or moves it
  there if it's already on the list.
- `company_file()` finds the right file by its `"company"` field, so "Meta"
  finds `meta.json` whatever the file is named.
- `_write_json()` writes to a temp file and renames it, so a crash can't leave
  half a file.

### `main.py`: the API

Helpers at the top:
- `today()` is a dependency rather than `date.today()`, so tests can move the
  clock forward a day.
- `rank_map()` loads all ranks once into `{problem_id: {company: {window: rank}}}`
  so the routes don't query per problem.
- `serialize()` turns a `Problem` into the JSON the UI uses, adding `ranks`,
  `status` (`new` / `due` / `scheduled`), `interval_days` and a ready-made
  `calendar_link`.

Routes:

| Method and path | What it does |
|---|---|
| `GET /api/problems?company=` | All problems, optionally only one company's |
| `GET /api/due` | Problems with `due_date <= today` |
| `GET /api/upcoming?days=14` | Problems due in the next N days |
| `GET /api/stats` | Counts for the stats bar |
| `GET /api/companies` | Each company and its lists with sizes |
| `POST /api/problems` | **Add problem**: catalog entry and/or list placement, then writes JSON |
| `POST /api/problems/{id}/attempts` | **Rate a problem**: runs the scheduler, saves an Attempt |
| `GET /api/problems/{id}/attempts` | History for one problem |
| `POST /api/problems/{id}/reset` | Clears the schedule; history stays |
| `POST /api/companies` | Load a whole company file at once |
| `GET /api/calendar.ics?days=30` | Calendar file for Google Calendar import |
| `GET /api/health` | Returns `ok` |
| `GET /*` | Serves the built React app from `frontend/dist` |

The interactive API docs at http://localhost:8000/docs come free from FastAPI.
You can call every route from there.

### `calendar_links.py`: Google Calendar

- `google_calendar_link()` builds a `calendar.google.com/calendar/render?action=TEMPLATE...`
  URL. Opening it shows a prefilled event; nothing is sent to Google until you
  click Save.
- `ics_calendar()` builds a standard iCalendar file (`BEGIN:VEVENT` ...). The
  `UID` is `lc-<number>-<date>`, so re-importing the same schedule updates
  events instead of duplicating them.
- Events deliberately omit the topic, so the reminder doesn't hint at the approach.
- `REMINDER_TIME` (default `08:00`) sets the event time.

### `remind.py`: the morning notification

A standalone script: it opens the database directly, counts due problems, and
shows a macOS notification through `osascript`. Because it doesn't call the API,
the app doesn't need to be running. `scripts/install-mac-reminder.sh` registers it
with `launchd`, macOS's built-in scheduler, to run daily.

## Frontend, file by file

### `api.js`
A thin `fetch` wrapper: one function per backend route, plus helpers such as
`previewDays` (the scheduler copy), `fmtDate`, and `rankFor` (which rank to show
for the selected company and list).

### `App.jsx`
One file, split into components. In order:

| Component | Job |
|---|---|
| `useReminders` | A hook that shows the due count in the tab title and a browser notification once a day if you allowed them |
| `RankChips`, `Links`, `StatusPill`, `Diff` | Small display pieces |
| `ReviewCard` | One problem with minutes/notes inputs and the four rating buttons; calls `api.rate` |
| `TodayView` | Due problems, plus four suggestions: the best-ranked untouched problem from each of four different topics |
| `AllView` | The sortable, filterable table. Filters and sort are remembered in `localStorage` |
| `UpcomingView` | Schedule grouped by day, with per-problem calendar links and the `.ics` download |
| `ProblemModal` | Detail view with history and reset |
| `AddProblemModal` | The add form. If the number already exists it switches to "add to list" mode |
| `App` | Holds state: problems, companies, stats, selected tab/company/list, the open modal, the toast |

Data flow is one-directional. `App` loads everything once (`load()`). Child
components call the API, then hand the updated problem back up (`onRated`,
`onAdded`), and `App` replaces it in its list so every view re-renders. The app
also reloads when the browser tab becomes visible again, so a new day's due
list appears without a refresh.

### Dev versus normal mode
- **Normal** (`scripts/run.sh`): React is built into `frontend/dist` and
  FastAPI serves it, so there's one process on port 8000.
- **Dev** (`npm run dev`): Vite serves the UI on :5173 with live reload and
  forwards `/api` to FastAPI on :8000 (see `vite.config.js`).

## Follow one click: rating "Good"

1. `ReviewCard` → `api.rate(1, {rating: "good", minutes: 12})`
2. → `POST /api/problems/1/attempts`
3. → `record_attempt()` in `main.py` loads Problem #1 and calls
   `schedule(step=-1, "good", today)` → `(0, tomorrow)`.
4. It updates `step`, `due_date`, `last_reviewed` and `reps`, inserts an
   `Attempt`, and commits to SQLite.
5. It returns `serialize(problem)`, which now includes a `calendar_link` for tomorrow.
6. `App.onRated` swaps the problem into state and shows the toast with
   **+ Add to Google Calendar**.

## Tests

`backend/tests/test_app.py` runs the real app against an in-memory SQLite
database and a temporary copy of the seed folder, so your data is never touched.
The `client` fixture also freezes "today", which lets a test rate a problem, jump
a day ahead, and check it's due.

```bash
cd backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest -q
```

## Where to make common changes

| I want to… | Change |
|---|---|
| Change review intervals | `STEPS_DAYS` in `scheduler.py` and in `api.js` |
| Add a company | A new file in `seed/companies/`, or **+ Add problem** |
| Fix a title or link | `seed/problems.json`, then restart |
| Change the reminder time | `scripts/install-mac-reminder.sh 7 30`; for calendar events, `REMINDER_TIME=07:30` |
| Add a field to problems | `Problem` in `models.py`, `upsert_problems` in `sync.py`, then the UI. SQLite won't add a column to an existing table, so either add it by hand or recreate `reps.db` |
| Add an API route | A function with `@app.get/post` in `main.py`, plus a line in `api.js` |

## What the AWS version will change

The planned serverless version (Terraform, Cognito, Google Calendar
subscription) keeps the scheduler, the routes and the UI. What changes:

- **Storage:** Lambda has no lasting disk, so SQLite gives way to DynamoDB in the
  cloud, behind the same functions the routes call. Locally, SQLite stays the default.
- **Login:** Cognito signs you in, and API Gateway checks the token before
  any `/api` call reaches the code.
- **Calendar feed:** Google Calendar can't log in to Cognito, so the feed URL
  carries a long secret token instead. Treat that URL like a password.
- **Reminders:** an EventBridge schedule runs the reminder daily in the cloud and
  emails you through SES, with no Mac involved.
