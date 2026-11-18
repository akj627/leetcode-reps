"""Admin commands you run from your Mac against AWS. They use your AWS CLI login
(the same credentials `aws` uses). scripts/deploy-aws.sh runs `setup` for you.

    python -m app.cloud_admin setup --table T --user-pool P --owner-email you@x.com
        Safe to run on every deploy; each step only acts when needed:
        - empty table: load seed/ (problems + company lists), then copy your local
          progress from backend/data/reps.db to your Cognito account
        - data from the single-user version: move it to your Cognito account

    python -m app.cloud_admin add-user --user-pool P --email friend@x.com
        Invite someone. They sign in with the Google account for that email.

    python -m app.cloud_admin import-seed --table T
        After editing the JSON files: updates titles/links and REPLACES each
        company's lists on AWS with the ones in seed/. Nobody's progress changes.

    python -m app.cloud_admin status --table T
        Users, and how far along each one is.
"""
import argparse
import os
import sys
from pathlib import Path

from .clock import today
from .db import DATA_DIR, SEED_DIR
from .models import LOCAL_USER, Progress
from .store import DynamoStore, SqlStore, _num, _table
from .sync import sync_all


def _cognito():
    import boto3
    return boto3.client("cognito-idp")


def cognito_user_id(user_pool: str, email: str) -> str:
    """The permanent id ("sub") Cognito gave this email's account."""
    attrs = _cognito().admin_get_user(UserPoolId=user_pool, Username=email)["UserAttributes"]
    return next(a["Value"] for a in attrs if a["Name"] == "sub")


def add_user(user_pool: str, email: str) -> None:
    """Invite: create a password-less account for this email. When they sign in with
    Google, cognito_triggers.pre_sign_up finds it and links their Google login to it."""
    email = email.strip().lower()
    _cognito().admin_create_user(
        UserPoolId=user_pool, Username=email, MessageAction="SUPPRESS",  # no password email: Google only
        UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}])


def copy_local_progress(sqlite_path: Path, dst: DynamoStore, user_id: str) -> dict:
    """Copy the "local" user's progress and history from a SQLite file to one cloud user."""
    from sqlmodel import Session, SQLModel, create_engine

    from .db import migrate_legacy_sqlite
    eng = create_engine(f"sqlite:///{sqlite_path}")
    migrate_legacy_sqlite(eng)  # an old-format file is upgraded first (with a backup)
    SQLModel.metadata.create_all(eng)
    src = SqlStore(Session(eng))
    problems = attempts = 0
    for pid, pr in src.all_progress(LOCAL_USER).items():
        if dst.get_problem(pid) is None:
            continue
        pr.user_id = user_id
        dst.save_progress(Progress(**pr.model_dump()))
        problems += 1
        for a in src.attempts_for(LOCAL_USER, pid):
            a.id, a.user_id = None, user_id  # DynamoDB store assigns its own unique id
            dst.add_attempt(a)
            attempts += 1
    return {"problems_with_progress": problems, "attempts": attempts}


def migrate_single_user_data(store: DynamoStore, user_id: str) -> dict:
    """The first AWS version kept one shared set of progress: on the PROBLEM items, under
    ATTEMPT#<problem>, and under DAY. Move all of it to `user_id`. Writes the new items
    before removing the old ones, so if it's interrupted, running it again finishes the job."""
    t = store.t
    legacy = [i for i in store._pk("PROBLEM") if "reps" in i]
    days = store._pk("DAY")
    if not legacy and not days:
        return {}
    moved = {"progress": 0, "attempts": 0, "days": 0}
    for i in legacy:
        pid = _num(i["id"])
        if _num(i.get("reps") or 0) > 0:
            pr = Progress(user_id=user_id, problem_id=pid, step=_num(i["step"]), reps=_num(i["reps"]),
                          lapses=_num(i["lapses"]))
            pr.due_date = date_or_none(i.get("due_date"))
            pr.last_reviewed = date_or_none(i.get("last_reviewed"))
            store.save_progress(pr)
            moved["progress"] += 1
        for a in store._pk(f"ATTEMPT#{pid}"):
            t.put_item(Item={**a, "PK": f"ATTEMPT#{user_id}#{pid}", "user_id": user_id})
            t.delete_item(Key={"PK": a["PK"], "SK": a["SK"]})
            moved["attempts"] += 1
        store.save_problem(DynamoStore._problem(i))  # rewrite without the progress fields
    for d in days:
        t.put_item(Item={**d, "PK": f"DAY#{user_id}"})
        t.delete_item(Key={"PK": d["PK"], "SK": d["SK"]})
        moved["days"] += 1
    return moved


def date_or_none(v):
    from datetime import date
    return date.fromisoformat(v) if v else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.cloud_admin")
    ap.add_argument("command", choices=["setup", "add-user", "import-seed", "status"])
    ap.add_argument("--table", default=os.getenv("TABLE_NAME"))
    ap.add_argument("--user-pool", default=os.getenv("USER_POOL_ID"))
    ap.add_argument("--owner-email", help="setup: whose account gets the existing progress")
    ap.add_argument("--email", help="add-user: who to invite")
    ap.add_argument("--sqlite", default=str(DATA_DIR / "reps.db"), help="setup: local progress file to copy")
    args = ap.parse_args(argv)

    if args.command == "add-user":
        if not (args.user_pool and args.email):
            ap.error("add-user needs --user-pool and --email")
        add_user(args.user_pool, args.email)
        print(f"Invited {args.email}. They sign in with the Google account for that email.")
        return 0

    if not args.table:
        ap.error("--table is required")
    store = DynamoStore(_table(args.table))

    if args.command == "status":
        problems = len(store.all_problems())
        print(f"{problems} problems in the catalog")
        t = today()
        for u in store.all_users():
            pr = store.all_progress(u.id).values()
            print(f"  {u.email or u.id}: {sum(p.reps > 0 for p in pr)} started, "
                  f"{sum(1 for p in pr if p.due_date and p.due_date <= t)} due today, "
                  f"reminders {'on' if u.reminder_subscription else 'off'}")
    elif args.command == "import-seed":
        for r in sync_all(store, SEED_DIR):
            print(f"  {r['company']}: {r['lists']}")
        print("Seed imported.")
    else:  # setup
        if not (args.user_pool and args.owner_email):
            ap.error("setup needs --user-pool and --owner-email")
        owner = cognito_user_id(args.user_pool, args.owner_email)
        if not store.all_problems():
            for r in sync_all(store, SEED_DIR):
                print(f"  loaded {r['company']}: {r['lists']}")
            src = Path(args.sqlite)
            if src.exists():
                print(f"  your local progress copied to {args.owner_email}:", copy_local_progress(src, store, owner))
        moved = migrate_single_user_data(store, owner)
        if moved:
            print(f"  progress from the single-user version moved to {args.owner_email}:", moved)
        print("Setup done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
