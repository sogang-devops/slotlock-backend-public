"""DB 연결 풀 설정, 풀 고갈 시 503 응답, 공간 목록 캐시 검증."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app import database
from app.api import spaces as spaces_api
from app.config import get_settings
from app.main import create_app
from app.models.reservation import Reservation, ReservationStatus
from app.models.user import User
from tests.conftest import TestingSessionLocal, auth_header

KST = ZoneInfo("Asia/Seoul")


def test_engine_pool_uses_settings(monkeypatch):
    monkeypatch.setenv("DB_POOL_SIZE", "3")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "4")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "7")
    get_settings.cache_clear()
    try:
        engine = database._make_engine()
        assert engine.pool.size() == 3
        assert engine.pool._max_overflow == 4
        assert engine.pool.timeout() == 7
        engine.dispose()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_pool_timeout_returns_503_with_retry_after():
    app = create_app()

    @app.get("/__pool_timeout")
    def pool_timeout():
        raise PoolTimeoutError("QueuePool limit of size 1 overflow 0 reached")

    # lifespan(DB 시드)을 실행하지 않도록 with 없이 사용한다
    response = TestClient(app).get("/__pool_timeout")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    assert "detail" in response.json()


def _fake_cache(monkeypatch):
    store: dict = {}
    ttls: dict = {}
    monkeypatch.setattr(spaces_api, "cache_get", lambda key: store.get(key))

    def _set(key, value, ttl=30):
        store[key] = value
        ttls[key] = ttl

    monkeypatch.setattr(spaces_api, "cache_set", _set)
    return store, ttls


def test_space_list_is_cached_and_served_without_db_rebuild(client, monkeypatch):
    store, ttls = _fake_cache(monkeypatch)
    header = auth_header(client, "u1@example.org")

    first = client.get("/api/spaces", headers=header)
    assert first.status_code == 200, first.text
    assert spaces_api.SPACES_CACHE_KEY in store
    assert ttls[spaces_api.SPACES_CACHE_KEY] == get_settings().spaces_cache_ttl_seconds

    # 캐시가 있으면 공간 목록을 DB 에서 다시 만들지 않아야 한다
    def _must_not_rebuild(_db):
        raise AssertionError("캐시 적중인데 DB 에서 목록을 다시 만들었다")

    monkeypatch.setattr(spaces_api, "build_space_list_payload", _must_not_rebuild)
    second = client.get("/api/spaces", headers=header)

    assert second.status_code == 200, second.text
    assert second.json() == first.json()


def test_cached_space_list_still_reflects_current_availability(client, monkeypatch):
    _fake_cache(monkeypatch)
    header = auth_header(client, "u1@example.org")
    before = client.get("/api/spaces", headers=header).json()
    target = next(item for item in before if item["id"] == client.space_id)
    assert target["is_currently_available"] is True

    # 지금 진행 중인 예약을 만든다. (30분 단위 정렬 제약 때문에 현재 시각을 30분 단위로 내림)
    now = datetime.now(KST)
    start = now.replace(minute=0 if now.minute < 30 else 30, second=0, microsecond=0)
    session = TestingSessionLocal()
    try:
        user = session.query(User).filter(User.email == "u1@example.org").one()
        session.add(
            Reservation(
                user_id=user.id,
                space_id=client.space_id,
                start_at=start,
                end_at=start + timedelta(minutes=30),
                status=ReservationStatus.CONFIRMED,
            )
        )
        session.commit()
    finally:
        session.close()

    # 목록 본문은 캐시에서 나오지만 is_currently_available 은 예약 상태를 반영해 다시 계산되어야 한다
    after = client.get("/api/spaces", headers=header).json()
    target_after = next(item for item in after if item["id"] == client.space_id)
    assert target_after["is_currently_available"] is False


def test_creating_space_invalidates_cached_list(client, monkeypatch):
    deleted: list[str] = []
    monkeypatch.setattr(spaces_api, "cache_delete_pattern", deleted.append)
    header = auth_header(client, "admin", "admin")

    response = client.post(
        "/api/spaces",
        headers=header,
        json={
            "building_name": "캐시관",
            "location_detail": "1층",
            "space_label": "캐시룸 101",
            "space_type": "STUDY_ROOM",
            "capacity": 4,
            "operating_hours": [{"day_of_week": 1, "opened_at": "09:00:00", "closed_at": "18:00:00"}],
        },
    )

    assert response.status_code == 201, response.text
    assert deleted == ["spaces:list:*"]
