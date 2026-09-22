"""Pytest fixtures – use dedicated test database."""

import os as _slotlock_os
import secrets as _slotlock_secrets
_slotlock_os.environ.setdefault("SLOTLOCK_TEST_ADMIN_PASSWORD", _slotlock_secrets.token_urlsafe(24))
_slotlock_os.environ.setdefault("SLOTLOCK_TEST_REGISTRATION_PASSWORD", _slotlock_secrets.token_urlsafe(24))
_slotlock_os.environ.setdefault("SLOTLOCK_TEST_STUDENT_PASSWORD", _slotlock_secrets.token_urlsafe(24))
import os

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

load_dotenv()

# 설정 캐시가 생성되기 전에 테스트 DB를 적용한다.
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ["REDIS_ENABLED"] = "false"
os.environ["ALLOW_IN_MEMORY_SESSIONS"] = "true"
os.environ["SECRET_KEY"] = _slotlock_secrets.token_urlsafe(48)

from app.config import get_settings

get_settings.cache_clear()

from app.database import Base, get_db
from app.main import create_app
from app.models import AppSettings, Reservation, Space, SpaceOperatingHours, User  # noqa: F401
from app.core.security import hash_password
from app.models.space import SpaceStatus, SpaceType
from datetime import time


TEST_URL = os.environ["DATABASE_URL"]
engine = create_engine(TEST_URL, pool_pre_ping=True)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="session", autouse=True)
def prepare_db():
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS btree_gist"))
        conn.execute(text("DROP TABLE IF EXISTS reservations CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS spaces CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS users CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS app_settings CASCADE"))
        Base.metadata.create_all(bind=conn)
    yield
    with engine.begin() as conn:
        Base.metadata.drop_all(bind=conn)


@pytest.fixture
def db():
    connection = engine.connect()
    transaction = connection.begin()
    session = TestingSessionLocal(bind=connection)
    # Nested savepoint so app commits don't escape
    session.begin_nested()

    @pytest.fixture  # noqa – marker unused; keep session clean via truncates below
    def _noop():
        pass

    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture
def client(db):
    # Truncate between tests for isolation (exclusion constraint needs real commits)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE reservations, spaces, users, app_settings RESTART IDENTITY CASCADE"))

    # Seed space + users outside request
    session = TestingSessionLocal()
    space = Space(
        building_name="테스트관",
        location_detail="1층",
        space_label="테스트룸",
        space_type=SpaceType.STUDY_ROOM,
        description="pytest",
        capacity=4,
        status=SpaceStatus.ACTIVE,
    )
    space.operating_hours = [
        SpaceOperatingHours(
            day_of_week=day_of_week,
            opened_at=time(9, 0),
            closed_at=time(22, 0),
        )
        for day_of_week in range(7)
    ]
    u1 = User(email="u1@example.org", hashed_password=hash_password(_slotlock_os.environ["SLOTLOCK_TEST_STUDENT_PASSWORD"]), full_name="User One")
    u2 = User(email="u2@example.org", hashed_password=hash_password(_slotlock_os.environ["SLOTLOCK_TEST_STUDENT_PASSWORD"]), full_name="User Two")
    u3 = User(email="u3@example.org", hashed_password=hash_password(_slotlock_os.environ["SLOTLOCK_TEST_STUDENT_PASSWORD"]), full_name="User Three")
    admin = User(
        email="admin@example.org",
        hashed_password=hash_password(_slotlock_os.environ["SLOTLOCK_TEST_ADMIN_PASSWORD"]),
        full_name="Test Admin",
        is_admin=True,
    )
    session.add_all([space, u1, u2, u3, admin])
    session.commit()
    space_id = space.id
    session.close()

    app = create_app()

    def _override():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        c.space_id = space_id  # type: ignore[attr-defined]
        yield c
    app.dependency_overrides.clear()


def auth_header(client: TestClient, email: str, password: str = _slotlock_os.environ["SLOTLOCK_TEST_STUDENT_PASSWORD"]) -> dict:
    if email == "admin":
        email = "admin@example.org"
        password = _slotlock_os.environ["SLOTLOCK_TEST_ADMIN_PASSWORD"]
    r = client.post(
        "/api/auth/login",
        json={"login_id": email, "password": password},
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
