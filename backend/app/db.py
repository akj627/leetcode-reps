"""Configuration: which database, where the files are, and how a request gets its Store.

Environment variables:
    STORAGE       sqlite (default, your Mac) or dynamodb (AWS)
    DATABASE_URL  SQL connection string; default backend/data/reps.db
    TABLE_NAME    DynamoDB table name (dynamodb mode)
    SEED_DIR      folder with problems.json and companies/ (default backend/seed)
    DATA_DIR      folder for reps.db (default backend/data)
"""
import os
from pathlib import Path
from typing import Iterator, Optional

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


def init_db(eng=None, seed_dir: Path = SEED_DIR) -> None:
    """SQL mode startup: create tables, then sync the JSON question lists into them."""
    from . import models  # noqa: F401  (register tables)
    from .sync import sync_all

    eng = eng or get_engine()
    SQLModel.metadata.create_all(eng)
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
    SQLModel.metadata.create_all(eng)
    return SqlStore(Session(eng))
