"""Configuration: which database, where the files are, and how a request gets its Store.

Environment variables:
    STORAGE       sqlite (default, your Mac) or dynamodb (AWS)
    DATABASE_URL  SQL connection string; default backend/data/reps.db
    TABLE_NAME    DynamoDB table name (dynamodb mode)
    SEED_DIR      folder with problems.json and companies/ (default backend/seed)
    DATA_DIR      folder for reps.db (default backend/data)
"""
import os
import shutil
from pathlib import Path
from typing import Iterator, List, Optional

from sqlmodel import Session, SQLModel, create_engine

from .store import DynamoStore, SqlStore, Store

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
SEED_DIR = Path(os.getenv("SEED_DIR", ROOT / "seed"))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'reps.db'}")
STORAGE = os.getenv("STORAGE", "sqlite").lower()

# Locally, "+ Add problem" writes back to the JSON files. On AWS the code folder is
# read-only, so additions live in DynamoDB only.
SEED_WRITEBACK = STORAGE != "dynamodb"

_engine = None


def get_engine():
    """Created on first use, so DynamoDB mode never touches a SQL database or the disk."""
    global _engine
    if _engine is None:
        if DATABASE_URL.startswith("sqlite"):
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            _engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
        else:  # e.g. postgresql+psycopg://user:pass@host/db
            _engine = create_engine(DATABASE_URL)
    return _engine


def migrate_legacy_sqlite(eng) -> bool:
    """One-time upgrade of a reps.db from before multi-user support.

    Back then the problem table also held your progress (step, reps, due_date...).
    Now progress lives in its own table, one row per user and problem. This copies
    the file to reps.db.before-multiuser.bak, rebuilds the problem table without
    the progress columns, moves your progress to user "local", and tags existing
    attempts as "local". Runs once: afterwards the old columns are gone.
    """
    from sqlalchemy import inspect

    if eng.url.get_backend_name() != "sqlite":
        return False
    insp = inspect(eng)
    if "problem" not in insp.get_table_names() or "reps" not in {c["name"] for c in insp.get_columns("problem")}:
        return False

    db_file = eng.url.database
    if db_file and db_file != ":memory:" and Path(db_file).exists():
        shutil.copy2(db_file, f"{db_file}.before-multiuser.bak")

    from . import models  # noqa: F401
    with eng.begin() as c:
        # legacy_alter_table: rename only this table, without rewriting other tables'
        # foreign keys to point at the old name
        c.exec_driver_sql("PRAGMA legacy_alter_table=ON")
        c.exec_driver_sql("ALTER TABLE problem RENAME TO problem_old")
    SQLModel.metadata.create_all(eng)  # the new problem, progress and user tables
    with eng.begin() as c:
        c.exec_driver_sql(
            "INSERT INTO problem (id, title, slug, leetcode_url, neetcode_url, difficulty, topic, acceptance) "
            "SELECT id, title, slug, leetcode_url, neetcode_url, difficulty, topic, acceptance FROM problem_old")
        c.exec_driver_sql(
            "INSERT INTO progress (user_id, problem_id, step, reps, lapses, due_date, last_reviewed) "
            "SELECT 'local', id, step, reps, lapses, due_date, last_reviewed FROM problem_old WHERE reps > 0")
        if "attempt" in insp.get_table_names() and "user_id" not in {col["name"] for col in insp.get_columns("attempt")}:
            c.exec_driver_sql("ALTER TABLE attempt ADD COLUMN user_id VARCHAR NOT NULL DEFAULT 'local'")
            c.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_attempt_user_id ON attempt (user_id)")
        c.exec_driver_sql("DROP TABLE problem_old")
    return True


def add_missing_columns(eng) -> List[str]:
    """When a model gains a new optional field, add that column to an existing SQLite
    table (create_all only creates missing *tables*). Only nullable columns, which need
    no value for the rows already there."""
    from sqlalchemy import inspect

    if eng.url.get_backend_name() != "sqlite":
        return []
    insp, added = inspect(eng), []
    with eng.begin() as c:
        for table in SQLModel.metadata.sorted_tables:
            if table.name not in insp.get_table_names():
                continue
            have = {col["name"] for col in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have and col.nullable:
                    c.exec_driver_sql(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" '
                                      f'{col.type.compile(dialect=eng.dialect)}')
                    added.append(f"{table.name}.{col.name}")
    return added


def init_db(eng=None, seed_dir: Path = SEED_DIR) -> None:
    """SQL mode startup: upgrade an old database if needed, create tables, then sync
    the JSON question lists into them."""
    from . import models  # noqa: F401  (register tables)
    from .sync import sync_all

    eng = eng or get_engine()
    migrate_legacy_sqlite(eng)
    SQLModel.metadata.create_all(eng)
    add_missing_columns(eng)
    with Session(eng) as s:
        sync_all(SqlStore(s), seed_dir)


def get_store() -> Iterator[Store]:
    """FastAPI dependency: each request gets its own Store, closed when the request ends."""
    if STORAGE == "dynamodb":
        yield DynamoStore.from_env()
    else:
        with Session(get_engine()) as s:
            yield SqlStore(s)


def open_store(eng=None) -> Store:
    """For scripts outside a request (reminders, admin). Caller doesn't need to close it."""
    if STORAGE == "dynamodb":
        return DynamoStore.from_env()
    from . import models  # noqa: F401
    eng = eng or get_engine()
    migrate_legacy_sqlite(eng)
    SQLModel.metadata.create_all(eng)
    add_missing_columns(eng)
    return SqlStore(Session(eng))
