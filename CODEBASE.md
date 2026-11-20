# How LeetRepeat works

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

| Kind | Lives in | Who changes it | Shared? |
|---|---|---|---|
| **Question lists**: titles, links, difficulty, topic, company ranks | `backend/seed/problems.json`, `backend/seed/companies/*.json` (copied into the database on start) | You (by hand or via **+ Add problem**) | Yes, everyone sees the same lists |
| **Progress**: ratings, next due date, attempt history, notes | `backend/data/reps.db` (SQLite) locally; DynamoDB on AWS | The app, when someone rates a problem | No, each user has their own |

On your Mac there's no login, so there's one user, `"local"`. On AWS each Cognito
account is a user, identified by its Cognito id (the `sub` claim). Editing the JSON
never touches anyone's progress.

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

- **`Problem`** (shared): one row per LeetCode problem, keyed by its LeetCode number:
  title, slug, links, difficulty, topic.
- **`CompanyRank`**: "problem X is rank N on company C's list W", e.g. Meta /
  3m / #1. This is what makes the app company-agnostic: a company is just a value
  in this table.
- **`Progress`** (per user): one user's review state for one problem, keyed by
  `(user_id, problem_id)`: `step`, `reps`, `lapses`, `due_date`, `last_reviewed`. No
  row means that user hasn't started the problem. Progress is per problem, not per
  company, so solving Two Sum counts for Meta and Robinhood alike.
- **`Attempt`** (per user): one row each time someone rates a problem, holding the
  date, rating, minutes, notes and the due date it produced. History is append-only.
- **`User`**: email, the secret for that user's calendar link (`feed_token`), their
  reminder-email subscription on AWS, and activity for the admin page: `created_at`,
  `last_seen_at`, `last_sign_in_at`, `sign_in_count` and `last_auth_time`. Times are UTC.
- **`Event`**: the activity log, with one row per sign-in or rating and the exact
  time. It's append-only and feeds the admin page's "Recent activity".
- **`AttemptIn`, `ProblemIn`**: request bodies only (no `table=True`), the same
  idea as request DTOs.

### `store.py`: one interface, two databases

Every read and write goes through a `Store`. The shared methods (`all_problems`,
`get_problem`, `save_problem`, `all_ranks`, `replace_company`) take no user; everything
else takes a user id (`all_progress`, `get_progress`, `save_progress`,
`delete_progress`, `add_attempt`, `attempts_for`, `count_attempts_on`, `due_problems`),
plus `get_user`, `save_user`, `user_by_feed_token`, `all_users`. Two implementations:

- **`SqlStore`** wraps a SQLModel session. Used on your Mac.
- **`DynamoStore`** talks to one DynamoDB table. Used on AWS.

This is the repository pattern, like an `IRepository` with two classes behind it in
C#. Routes never know which one they have, which is why the test suite can run every
API test against both (see Tests below).

The DynamoDB version uses a **single-table design**: one table, with items told apart
by their keys, so every read the app makes is one Query on one key:

| PK | SK | Item |
|---|---|---|
| `PROBLEM` | `000001` | One problem (shared) |
| `RANK` | `Meta#3m#000001` | One row of one company list (shared) |
| `PROGRESS#<user>` | `000001` | One user's progress on problem #1 |
| `ATTEMPT#<user>#1` | `2026-11-12#1731400000000` | One rating of problem #1 by that user |
| `DAY#<user>` | `2026-11-12` | How many ratings that user made that day (an atomic `ADD` counter) |
| `USER` | `<user>` | Email, calendar secret, reminder subscription |
| `FEED` | `<calendar secret>` | Which user a calendar link belongs to, so the feed is one lookup |
| `EVENT` | `<UTC time>#<id>` | Activity log (sign-ins and ratings), read newest first for the admin page |

Putting the user id in the partition key is what keeps people apart: loading "my
progress" is one Query on `PROGRESS#<my id>`, and it physically can't return anyone else's.

Two DynamoDB details worth knowing: numbers come back as `Decimal`, never `float`,
so `_num()` converts them, and dates are stored as ISO strings.

### `clock.py`: what day and time it is, for one user
Each user can pick a time zone and reminder time (Schedule tab, saved on their `User`
row). `clock.now(tz)` and `clock.today(tz)` use the user's zone, else the default
(`APP_TIMEZONE` on AWS, whose own clock is UTC; your Mac's clock locally). In `main.py`,
`today` is a FastAPI dependency built on the signed-in user, so "due today" means *their*
today; tests replace it with a fixed date.

### `db.py`: configuration and startup

- `DATABASE_URL` defaults to `sqlite:///backend/data/reps.db`.
- `init_db()` (local only) creates missing tables, then calls `sync_all()` to load the
  JSON. It runs at startup through FastAPI's `lifespan` hook in `main.py`.
- `add_missing_columns()` adds a new *optional* model field to an existing SQLite table
  (`create_all` only creates missing tables). That's how the reminder-time columns got
  onto `user`, and how future optional fields will too.
- `migrate_legacy_sqlite()` upgrades a `reps.db` from before multi-user support, once:
  it backs the file up to `reps.db.before-multiuser.bak`, moves the progress columns out
  of the problem table into `progress` (as user `"local"`), and tags old attempts the
  same way. A classic SQLite move: rename the old table, create the new one, copy, drop.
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

### `users.py`: who is asking
`current_user` is a FastAPI dependency every `/api` route takes. On AWS, API Gateway
has already verified the Cognito token and passes its claims along in the Lambda
event; Mangum exposes the event as `request.scope["aws.event"]`, and `get_claims()`
reads `sub` and `email` from it. The code doesn't re-check the token, because a request
without a valid one is stopped by API Gateway and never reaches Lambda. Locally there
are no claims, so the user is `"local"`. A user's first request creates their `User`
row and their calendar secret.

It also records activity for the admin page. The ID token's `auth_time` is when the
person signed in with Google, and refreshed tokens keep it, so a new `auth_time` means a
new sign-in. `store.record_sign_in` counts it once, with a DynamoDB condition so two
requests arriving together can't both count it. `last_seen_at` is rewritten at most every
5 minutes, so an ordinary request doesn't cost an extra write.

### `admin.py`: the admin page's data
`require_admin` is a dependency like `current_user`. It answers 404, not 403, for anyone
whose token email isn't in `ADMIN_EMAILS`, so the page looks like it doesn't exist.
Trusting the email is safe because only you can create Cognito accounts. `overview()`
builds one row per person:
- **Cognito's user list** (`ListUsers`) gives everyone invited, including people who
  never signed in.
- **The `User` record** gives joined, last sign-in, sign-in count and last active.
- **Progress** gives started, solid and due.
- **The per-day rating counts** give the 7-day, total and 14-day numbers.

The feed comes from the `Event` log, which gets one row per sign-in and per rating with
the exact time. `Attempt` only has a date. Events are only ever added, never changed.

### `cognito_triggers.py`: who may sign in (AWS)
Sign-in is Google only, and invite-only. Cognito calls `pre_sign_up` the first time a
Google account signs in, before it creates a user for it. The function looks for an
**invited** account with that email (`aws-add-user.sh` creates one, with no password).
If there's none, it raises, and Cognito shows that message to the person. If there is
one, it calls `AdminLinkProviderForUser` to attach the Google identity to the invited
account. Without the link, Cognito would create a second, separate user, with a new id
and empty progress; with it, every Google sign-in *is* the invited account, the same
`sub`, so your existing progress carries over. It runs as its own small Lambda and
imports only `boto3`, because Cognito gives a trigger at most 5 seconds.

### `notify.py`: reminder emails (AWS)
One SNS topic for everybody. Turning reminders on calls `subscribe()`, which creates
an email subscription with a **filter policy** `{"user_id": ["<their id>"]}`. The
daily job publishes one message per user, tagged with that id, and SNS delivers it
only to the matching subscription. SNS makes each person click a confirmation link
first, so the app can't sign anyone up for email they didn't ask for.

### `main.py`: the API

Helpers at the top:
- `today()` is a dependency rather than `date.today()`, so tests can move the
  clock forward a day.
- `rank_map()` loads all ranks once into `{problem_id: {company: {window: rank}}}`
  so the routes don't query per problem.
- `card()` combines a shared `Problem` with one user's `Progress` into the single
  object the UI shows, and `serialize()` turns that into JSON, adding `ranks`,
  `status` (`new` / `due` / `scheduled`), `interval_days` and a ready-made
  `calendar_link`. So the UI's data shape didn't change when progress moved out of
  the problem table.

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
| `GET /api/me` | You: email, your calendar link, reminder status (`off` / `pending` / `on`), reminder time and time zone |
| `POST /api/me/settings` | `{"reminder_time": "07:30", "timezone": "America/Los_Angeles"}` |
| `POST /api/me/reminders` | `{"on": true}` subscribes your email (AWS); `false` unsubscribes |
| `POST /api/me/calendar-link` | New calendar secret; the old link stops working |
| `GET /api/health` | Returns `ok` (no login needed on AWS) |
| `GET /config.json` | Tells the page whether to sign in, and where (no login) |
| `GET /feed/{secret}.ics` | One user's Google Calendar subscription; the secret says whose |
| `GET /*` | Serves the built React app from `frontend/dist` |

The interactive API docs at http://localhost:8000/docs come free from FastAPI.
You can call every route from there.

### `calendar_links.py`: Google Calendar

- `google_calendar_link()` builds a `calendar.google.com/calendar/render?action=TEMPLATE...`
  URL. Opening it shows a prefilled event; nothing is sent to Google until you
  click Save.
- `ics_calendar()` builds a standard iCalendar file (`BEGIN:VEVENT` ...). The
  `UID` is `lr-<number>-<date>@leetrepeat`, so re-importing the same schedule updates
  events instead of duplicating them.
- Events deliberately omit the topic, so the reminder doesn't hint at the approach.
- Events start at the user's reminder time (Schedule tab), else `REMINDER_TIME` (default `08:00`).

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
On AWS it does the OAuth 2.0 authorization-code flow with PKCE: send you to Cognito
with `identity_provider=Google` (so you go straight to Google's account picker), get a
`?code=` back, trade it for tokens, and attach `Authorization: Bearer <ID token>` to
every `/api` call. If Cognito comes back with `?error=` instead, it either retries once
(Cognito's one-time "Already found an entry" after linking) or shows the message, for
example "hasn't been invited". The comments at the top of the file walk through each step.

### `Admin.jsx`
The `/admin` page. `main.jsx` picks it when the address is `/admin`, and the same
build serves both pages. It shows totals, a sortable users table with a small bar chart
of each person's last 14 days, and the recent-activity feed. If the server says 404,
the page shows only "There's nothing here." Signing in from `/admin` brings you back
to `/admin`: `login()` remembers the path, because Cognito can only return to `/`.

### `Landing.jsx`
What signed-out visitors see on AWS: the tagline, a picture of the review ladder, three
short feature notes, and **Sign in with Google**. `auth.js` reports
`{enabled: true, signedIn: false}` when there's no token, and `main.jsx` shows this page
instead of the app; the button calls `login()`. Sign-in problems such as "hasn't been
invited" appear on it too. Locally there's no sign-in, so it never shows.

### `theme.js`
Light, Dark or Auto. `styles.css` defines the light colors on `:root` and the dark ones
twice: under `prefers-color-scheme: dark` (unless `data-theme="light"`) and under
`data-theme="dark"`. So Auto means no attribute (follow the system), and Light/Dark set
the attribute on `<html>`. The choice is saved in the browser, and a tiny script in
`index.html` applies it before the page draws, so it never flashes the wrong theme.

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
3. → `record_attempt()` in `main.py` gets the current user from `current_user`, loads
   that user's `Progress` for #1 (a fresh one if they haven't started it), and calls
   `schedule(step=-1, "good", today)` → `(0, tomorrow)`.
4. It updates `step`, `due_date`, `last_reviewed` and `reps`, inserts an `Attempt`
   for that user, and commits.
5. It returns the problem combined with the new progress, now including a
   `calendar_link` for tomorrow.
6. `App.onRated` swaps the problem into state and shows the toast with
   **+ Add to Google Calendar**.

## Tests

`backend/tests/test_app.py` runs the real app against a temporary copy of the seed
folder, so your data is never touched. Its `client` fixture is parametrized: **every
test runs twice**, once on in-memory SQLite and once on DynamoDB faked by
[moto](https://github.com/getmoto/moto). If both pass, the two stores behave the same.
The fixture also freezes "today", which lets a test rate a problem, jump a day ahead,
and check it's due, and it has `client.sign_in(sub, email)` to switch users, which is
how `test_each_user_has_own_progress` proves two people's data stays apart.

`backend/tests/test_aws.py` covers the AWS-only pieces: real API Gateway events with
Cognito claims pushed through the Lambda handler, the reminder subscription and its
filter policy, one reminder per user, and both data moves into your account (an old
local `reps.db`, and data from the single-user AWS version).

```bash
cd backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest -q   # 35 tests
```

## Where to make common changes

| I want to… | Change |
|---|---|
| Change review intervals | `STEPS_DAYS` in `scheduler.py` and in `api.js` |
| Add a company | A new file in `seed/companies/`, or **+ Add problem** |
| Fix a title or link | `seed/problems.json`, then restart |
| Change the reminder time | `scripts/install-mac-reminder.sh 7 30`; for calendar events, `REMINDER_TIME=07:30` |
| Add a field to problems | `Problem` in `models.py`, `upsert_problems` in `sync.py`, then the UI. SQLite won't add a column to an existing table, so add a step to `migrate_legacy_sqlite`-style code in `db.py` |
| Add an API route | A function with `@app.get/post` in `main.py`, plus a line in `api.js` |
| Add an admin | `ADMIN_EMAILS` in `infra/main.tf` (comma-separated) |
| Add a column to the admin table | `user_row` in `admin.py`, then `COLS` and the row in `Admin.jsx` |

## The AWS version

Same scheduler, routes and UI. These files make it run on AWS:

| File | Role |
|---|---|
| `infra/main.tf` | Every AWS resource, with comments. Start here |
| `infra/iam.tf` | Permissions: each function can do exactly what its code does |
| `infra/variables.tf`, `outputs.tf` | Settings in (your email, time zone, reminder time) and results out (the URL) |
| `backend/app/lambda_handler.py` | Lambda entry points. Mangum turns API Gateway's event into a normal FastAPI request |
| `backend/app/users.py`, `notify.py` | Who's signed in; per-user reminder subscriptions |
| `backend/app/cognito_triggers.py` | The sign-in check: invited? link the Google login to the account; otherwise refuse |
| `backend/app/remind_cloud.py` | Runs every 30 minutes. For each user with reminders on whose chosen time (in their zone) passed in the last hour and who hasn't been checked today, finds what's due and publishes one SNS message tagged with their id |
| `backend/app/cloud_admin.py` | Run from your Mac: data setup on deploy (`setup`), inviting people (`add-user`), pushing edited JSON (`import-seed`), `status` |
| `frontend/src/auth.js` | Cognito sign-in in the browser |
| `scripts/deploy-aws.sh`, `aws-add-user.sh`, `destroy-aws.sh` | Build, package, `terraform apply`, data setup, smoke test; inviting people; tear-down |

### A request on AWS, end to end
1. The browser loads the page from API Gateway's `$default` route (no login), then fetches
   `/config.json`. It sees Cognito settings, so `auth.js` sends you to Cognito to sign in.
2. Back with tokens, the page calls `GET /api/problems` with `Authorization: Bearer <ID token>`.
   It sends the ID token, not the access token, because only the ID token carries your email.
3. API Gateway's **JWT authorizer** checks the token's signature, expiry, issuer and
   client id. A bad token gets a 401 here, and Lambda never runs (and is never billed).
4. Lambda starts (a *cold start* of about a second if it's been idle), and Mangum hands the
   request to FastAPI. `get_store()` sees `STORAGE=dynamodb` and returns a `DynamoStore`.
5. `current_user` reads your id and email from the claims API Gateway attached. The route
   runs exactly as it does locally, reading the shared lists plus your own progress.

### Why the calendar feed has no login
Google Calendar fetches subscribed calendars from Google's servers every few hours, and
it can't sign in to Cognito. So `/feed/<secret>.ics` skips the authorizer, and the
secret in the link is the password. Each user has their own 40-character secret
(240 random bits), stored as a `FEED` item that points at their user id, so the feed is
one lookup. A link that isn't even the right shape is rejected before the database is
opened. If a link leaks, **Make a new link** on the Schedule tab retires it.

### Things that behave differently on AWS
- **Add problem** saves to DynamoDB only; the JSON files on your Mac don't change.
- **Data loading** doesn't happen on every start. `cloud_admin setup` (run by the deploy
  script) loads it once; `import-seed` pushes later JSON edits.
- **Users:** "Sign in with Google", invite-only (`aws-add-user.sh`); each person's progress
  is theirs alone. Locally there's no sign-in at all.
- **Reminders** come by email (SNS), each person turning their own on, instead of a
  macOS notification.
- **Backups:** point-in-time recovery is on, so the table can be restored to any second
  in the last 35 days. Deletion protection is on too; `destroy-aws.sh` turns it off first.
