"""Alembic 적용 후 초기 데이터를 생성하는 CLI."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import SessionLocal
from app.scripts.seed import seed_if_empty

if __name__ == "__main__":
    db = SessionLocal()
    try:
        seed_if_empty(db)
    finally:
        db.close()
