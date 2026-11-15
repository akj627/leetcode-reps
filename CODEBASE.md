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
3. `backend/app/store.py`: the one interface all reads and writes go through, with SQLite and DynamoDB versions.
4. `backend/app/sync.py`: how JSON becomes stored rows, and how rows get written back.
5. `backend/app/main.py`: every API route.
6. `frontend/src/api.js` and then `frontend/src/App.jsx`: the UI.
7. `backend/tests/test_app.py`: executable examples of everything above.
8. For AWS: `infra/main.tf`, `backend/app/lambda_handler.py`, `frontend/src/auth.js`.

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

### `store.py`: one interface, two databases

Every read and write goes through a `Store`: `all_problems`, `get_problem`,
`save_problem`, `all_ranks`, `replace_company`, `add_attempt`, `attempts_for`,
`count_attempts_on`. There are two implementations:

- **`SqlStore`** wraps a SQLModel session. Used on your Mac.
- **`DynamoStore`** talks to one DynamoDB table. Used on AWS.

This is the repository pattern, like an `IRepository` with two classes behind it in
C#. Routes never know which one they have, which is why the test suite can run every
API test against both (see Tests below).

The DynamoDB version uses a **single-table design**: one table, with items told apart
by their keys, so every read the app makes is one Query on one key:

| PK | SK | Item |
|---|---|---|
| `PROBLEM` | `000001` | One problem: catalog and progress |
| `RANK` | `Meta#3m#000001` | One row of one company list |
| `ATTEMPT#1` | `2026-11-12#1731400000000` | One rating of problem #1 |
| `DAY` | `2026-11-12` | How many ratings that day (an atomic `ADD` counter) |

Two DynamoDB details worth knowing: numbers come back as `Decimal`, never `float`,
so `_num()` converts them, and dates are stored as ISO strings.

### `clock.py`: what day it is
`today()` is a FastAPI dependency so tests can freeze it. On AWS, Lambda's clock is UTC,
so `APP_TIMEZONE=America/New_York` keeps 9 PM in New Jersey from counting as tomorrow.

### `db.py`: configuration and startup

- `DATABASE_URL` defaults to `sqlite:///backend/data/reps.db`.
- `init_db()` (local only) creates missing tables, then calls `sync_all()` to load the
  JSON. It runs at startup through FastAPI's `lifespan` hook in `main.py`.
- `STORAGE` (`sqlite` or `dynamodb`) picks the store. `get_engine()` creates the SQL
  engine only on first use, so AWS never touches SQLite or the disk.
- `get_store()` is a FastAPI *dependency*: each request gets its own Store, closed when
  the request ends (similar to a scoped `DbContext` in ASP.NET).
- `SEED_WRITEBACK` is true locally, so **+ Add problem** also writes the JSON files. On
  AWS the code folder is read-only, so additions stay in DynamoDB.

### `sync.py`: JSON in and out

Reading (on every start):
- `upsert_problems()` inserts new problems and updates catalog fields on
  existing ones. It never touches the progress columns. The NeetCode link
  defaults to `neetcode.io/solutions/<slug>` unless the JSON says otherwise
  (`null` hides it).
- `load_company()` checks every list first (duplicate numbers and unknown problems are
  rejected with a clear message), and only then replaces that company's rows. Checking
  before writing matters on DynamoDB, which has no rollback.
- `sync_all()` runs both over `problems.json` and every file in `companies/`.

Writing (used by **+ Add problem**):
- `save_problem_to_catalog()` adds a problem to `problems.json`, keeping it sorted.
- `insert_into_list()` puts a number on a list at a rank, or moves it there if it's
  already on it. `add_to_company_list()` does the same to a company's JSON file.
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
| `GET /api/settings` | The calendar feed link (only set on AWS) |
| `GET /api/health` | Returns `ok` (no login needed on AWS) |
| `GET /config.json` | Tells the page whether to sign in, and where (no login) |
| `GET /feed/{secret}.ics` | Google Calendar subscription; the secret in the link is the password |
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

### `auth.js`
Sign-in with Cognito, written by hand rather than with AWS's Amplify library so every
step is visible. Locally `/config.json` returns `{"auth": null}` and none of it runs.
On AWS it does the OAuth 2.0 authorization-code flow with PKCE: send you to Cognito's
sign-in page, get a `?code=` back, trade it for tokens, and attach
`Authorization: Bearer <token>` to every `/api` call. The comments at the top of the
file walk through each step.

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

`backend/tests/test_app.py` runs the real app against a temporary copy of the seed
folder, so your data is never touched. Its `client` fixture is parametrized: **every
test runs twice**, once on in-memory SQLite and once on DynamoDB faked by
[moto](https://github.com/getmoto/moto). If both pass, the two stores behave the same.
The fixture also freezes "today", which lets a test rate a problem, jump a day ahead,
and check it's due.

`backend/tests/test_aws.py` covers the AWS-only pieces: a real API Gateway event
pushed through the Lambda handler, the reminder email, and the one-time copy of your
local progress to DynamoDB.

```bash
cd backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest -q   # 28 tests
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

## The AWS version

Same scheduler, routes and UI. These files make it run on AWS:

| File | Role |
|---|---|
| `infra/main.tf` | Every AWS resource, with comments. Start here |
| `infra/iam.tf` | Permissions: each function can do exactly what its code does |
| `infra/variables.tf`, `outputs.tf` | Settings in (your email, time zone, reminder time) and results out (the URL) |
| `backend/app/lambda_handler.py` | Lambda entry points. Mangum turns API Gateway's event into a normal FastAPI request |
| `backend/app/remind_cloud.py` | The daily reminder: finds what's due and publishes one SNS message, which SNS emails to you |
| `backend/app/cloud_admin.py` | Run from your Mac: first-time data load (`bootstrap`), pushing edited JSON (`import-seed`), `status` |
| `frontend/src/auth.js` | Cognito sign-in in the browser |
| `scripts/deploy-aws.sh`, `destroy-aws.sh` | Build, package, `terraform apply`, load data, smoke test; and tear-down |

### A request on AWS, end to end
1. The browser loads the page from API Gateway's `$default` route (no login), then fetches
   `/config.json`. It sees Cognito settings, so `auth.js` sends you to Cognito to sign in.
2. Back with a token, the page calls `GET /api/problems` with `Authorization: Bearer …`.
3. API Gateway's **JWT authorizer** checks the token's signature, expiry, issuer and
   client id. A bad token gets a 401 here, and Lambda never runs (and is never billed).
4. Lambda starts (a *cold start* of about a second if it's been idle), and Mangum hands the
   request to FastAPI. `get_store()` sees `STORAGE=dynamodb` and returns a `DynamoStore`.
5. The route runs exactly as it does locally, reading DynamoDB with one Query per item type.

### Why the calendar feed has no login
Google Calendar fetches subscribed calendars from Google's servers every few hours, and
it can't sign in to Cognito. So `/feed/<40-character secret>.ics` skips the authorizer,
and the secret in the link is the password. The check runs before the database is
touched and uses `hmac.compare_digest`, which takes the same time however many
characters match. If the link leaks, change it with
`terraform -chdir=infra apply -replace=random_password.calendar_token`.

### Things that behave differently on AWS
- **Add problem** saves to DynamoDB only; the JSON files on your Mac don't change.
- **Data loading** doesn't happen on every start. `cloud_admin bootstrap` loads it once;
  `import-seed` pushes later JSON edits.
- **Reminders** come by email (SNS) instead of a macOS notification.
- **Backups:** point-in-time recovery is on, so the table can be restored to any second
  in the last 35 days. Deletion protection is on too; `destroy-aws.sh` turns it off first.
