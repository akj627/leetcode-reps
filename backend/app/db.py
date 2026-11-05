import os
from pathlib import Path

from sqlmodel import Session, SQLModel, create_engine

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
SEED_DIR = Path(os.getenv("SEED_DIR", ROOT / "seed"))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'reps.db'}")

if DATABASE_URL.startswith("sqlite"):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
else:  # e.g. postgresql+psycopg://user:pass@host/db on AWS RDS
    engine = create_engine(DATABASE_URL)


def init_db(eng=None, seed_dir: Path = SEED_DIR) -> None:
    """Create tables, then sync the JSON question lists into the database."""
    from . import models  # noqa: F401  (register tables)
    from .sync import sync_all

    eng = eng or engine
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        sync_all(s, seed_dir)


def get_session():
    with Session(engine) as s:
        yield s
