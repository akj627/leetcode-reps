"""Admin commands you run from your Mac against the AWS table.
They use your AWS CLI login (the same credentials `aws` uses).

    python -m app.cloud_admin bootstrap --table NAME
        First deploy only. If the table is empty: loads seed/ (problems + company
        lists), then copies your progress and history from backend/data/reps.db.
        Does nothing if the table already has data, so it's safe to re-run.

    python -m app.cloud_admin import-seed --table NAME
        After editing the JSON files: updates titles/links and REPLACES each
        company's lists on AWS with the ones in seed/. Progress is untouched.

    python -m app.cloud_admin status --table NAME
        Counts: problems, started, due today.
"""
import argparse
import os
import sys
from pathlib import Path

from .clock import today
from .db import DATA_DIR, SEED_DIR
from .store import DynamoStore, SqlStore, _table
from .sync import sync_all


def copy_progress(sqlite_path: Path, dst: DynamoStore) -> dict:
    """Copy review state and attempt history from the local SQLite file to DynamoDB."""
    from sqlmodel import Session, create_engine

    src = SqlStore(Session(create_engine(f"sqlite:///{sqlite_path}")))
    cloud = {p.id: p for p in dst.all_problems()}
    problems = attempts = 0
    for p in src.all_problems():
        if p.reps == 0 or p.id not in cloud:
            continue
        c = cloud[p.id]
        c.step, c.reps, c.lapses, c.due_date, c.last_reviewed = p.step, p.reps, p.lapses, p.due_date, p.last_reviewed
        dst.save_problem(c)
        problems += 1
        for a in src.attempts_for(p.id):
            a.id = None  # DynamoDB store assigns its own unique id
            dst.add_attempt(a)
            attempts += 1
    return {"problems_with_progress": problems, "attempts": attempts}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.cloud_admin")
    ap.add_argument("command", choices=["bootstrap", "import-seed", "status"])
    ap.add_argument("--table", default=os.getenv("TABLE_NAME"), required=os.getenv("TABLE_NAME") is None)
    ap.add_argument("--sqlite", default=str(DATA_DIR / "reps.db"), help="local progress file to copy (bootstrap)")
    args = ap.parse_args(argv)
    store = DynamoStore(_table(args.table))

    if args.command == "status":
        ps, t = store.all_problems(), today()
        print(f"{len(ps)} problems, {sum(p.reps > 0 for p in ps)} started, "
              f"{sum(1 for p in ps if p.due_date and p.due_date <= t)} due today")
    elif args.command == "import-seed":
        for r in sync_all(store, SEED_DIR):
            print(f"  {r['company']}: {r['lists']}")
        print("Seed imported.")
    else:  # bootstrap
        if store.all_problems():
            print("Table already has data; nothing to do.")
            return 0
        for r in sync_all(store, SEED_DIR):
            print(f"  {r['company']}: {r['lists']}")
        src = Path(args.sqlite)
        if src.exists():
            print("  progress copied:", copy_progress(src, store))
        else:
            print(f"  no local progress at {src}; starting fresh")
        print("Bootstrap done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
