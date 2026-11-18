# LeetCode Reps

Spaced-repetition practice for company-tagged LeetCode lists. Solve a problem, rate it
(Again / Hard / Good / Easy), and the app schedules when you redo it. Reminders come
from Google Calendar events, a daily desktop notification, and the app's Today screen.

- **Backend:** Python, FastAPI, SQLModel; SQLite on your Mac, DynamoDB on AWS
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

## Deploy to AWS

Serverless, so it costs close to nothing for a handful of users. **Several people can
use it:** the question lists are shared, and each person has their own progress,
history, calendar link and reminder email. The local app keeps working exactly as
before (as the single user "local"); the AWS copy has its own data.

```
Browser ─▶ API Gateway ─┬─ /api/*   Cognito login checked ─┐
                        ├─ /feed/*  each user's secret     ├─▶ Lambda (FastAPI) ─▶ DynamoDB
                        │           calendar link          │
                        └─ the web page                    ┘
EventBridge Scheduler (daily) ─▶ Lambda (remind) ─▶ SNS ─▶ each user's email
```

**You need:** an AWS account with the CLI logged in (`aws configure`), Terraform
(`brew tap hashicorp/tap && brew install hashicorp/tap/terraform`), Node and Python 3.

```bash
OWNER_EMAIL=you@example.com bash scripts/deploy-aws.sh   # first time
bash scripts/deploy-aws.sh                               # every update after that
```

The script builds the UI, packages the Lambda code for arm64, shows you Terraform's
plan (type `yes`), then runs the data setup. On the first deploy that loads the
question lists and copies your local progress (`backend/data/reps.db`) into **your**
account. If the table holds data from the earlier single-user version, it moves that
into your account instead. Later runs find nothing to do.

### Signing in
The app opens Cognito's sign-in page. Your **username is your email**; the password
starts as the temporary one Cognito emails you ("Your LeetCode Reps sign-in", from
no-reply@verificationemail.com), and you choose your own the first time. Lost it, or
older than 7 days?
`aws cognito-idp admin-create-user --message-action RESEND --user-pool-id "$(terraform -chdir=infra output -raw user_pool_id)" --username you@example.com`

### Inviting people
```bash
bash scripts/aws-add-user.sh friend@example.com
```
There's no public sign-up: only people you invite can sign in. They get the same email
with a temporary password, and start with a clean slate.

### Each person, on the Schedule tab
- **Email reminders → Turn on.** AWS emails a "Subscription Confirmation"; clicking
  Confirm in it is required (that's SNS's rule, so nobody can be signed up for email
  they didn't ask for). After that: one email each morning when something is due.
- **Google Calendar link:** copy it, then in Google Calendar choose **Other calendars +
  → From URL**. It's private to that person; if it leaks, **Make a new link**.

### Running it
**Settings** live in `infra/terraform.tfvars`: `timezone` (default America/New_York) and
`reminder_time` (default 08:00). Change them, then run the deploy script again.

**Question lists are shared.** **+ Add problem** in the cloud app saves to DynamoDB (not
to the JSON files) and everyone sees it. To push edited JSON files to AWS:
`cd backend && .venv/bin/python -m app.cloud_admin import-seed --table leetcode-reps`.
That replaces each company's lists in the cloud with the ones in `seed/`; nobody's
progress changes.

**Who's using it:** `cd backend && .venv/bin/python -m app.cloud_admin status --table leetcode-reps`

**Logs:** `aws logs tail /aws/lambda/leetcode-reps-api --follow`

**Remove it all:** `bash scripts/destroy-aws.sh` (asks you to type `delete`; this also
deletes everyone's cloud progress).

**Cost:** expect $0–1 a month for a few users. Lambda, API Gateway, DynamoDB on-demand,
Cognito (free under 10,000 users) and SNS email (first 1,000 a month free) are billed per
use. API Gateway is capped at 10 requests a second, so a leaked URL can't run up a bill.
