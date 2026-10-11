"""공간 저장 구조와 요일별 운영시간 API 검증."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from tests.conftest import auth_header
from app.models.reservation import Reservation, ReservationStatus
from app.models.user import User
from tests.conftest import TestingSessionLocal

KST = ZoneInfo("Asia/Seoul")


def test_admin_can_create_structured_space_with_operating_hours(client):
    header = auth_header(client, "admin", "admin")
    response = client.post(
        "/api/spaces",
        headers=header,
        json={
            "building_name": "다산관",
            "location_detail": "3층",
            "space_label": "PC실습실 301",
            "space_type": "PC_LAB",
            "description": "수업 및 실습용 공간",
            "capacity": 30,
            "operating_hours": [
                {"day_of_week": 1, "opened_at": "09:00:00", "closed_at": "18:00:00"},
                {"day_of_week": 2, "opened_at": "09:00:00", "closed_at": "18:00:00"},
            ],
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["building_name"] == "다산관"
    assert body["location_detail"] == "3층"
    assert body["space_label"] == "PC실습실 301"
    assert body["space_type"] == "PC_LAB"
    assert body["status"] == "ACTIVE"
    assert len(body["operating_hours"]) == 2


def test_closed_day_returns_no_slots(client):
    header = auth_header(client, "admin", "admin")
    created = client.post(
        "/api/spaces",
        headers=header,
        json={
            "building_name": "다산관",
            "location_detail": "4층",
            "space_label": "세미나실 401",
            "space_type": "SEMINAR_ROOM",
            "capacity": 10,
            "operating_hours": [
                {"day_of_week": 1, "opened_at": "09:00:00", "closed_at": "18:00:00"},
            ],
        },
    )
    assert created.status_code == 201, created.text

    next_monday = datetime.now(KST).date()
    while (next_monday.weekday() + 1) % 7 != 1:
        next_monday += timedelta(days=1)
    next_tuesday = next_monday + timedelta(days=1)
    response = client.get(
        f"/api/spaces/{created.json()['id']}/slots?date={next_tuesday.isoformat()}",
        headers=header,
    )

    assert response.status_code == 200, response.text
    assert response.json()["slots"] == []


def test_space_list_marks_currently_reserved_space_unavailable(client):
    """The list summary reflects a reservation that overlaps the current time."""
    session = TestingSessionLocal()
    try:
        user = session.query(User).filter(User.email == "u1@example.org").one()
        now = datetime.now(KST)
        start = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0) - timedelta(minutes=30)
        session.add(
            Reservation(
                user_id=user.id,
                space_id=client.space_id,
                start_at=start,
                end_at=start + timedelta(hours=1),
                status=ReservationStatus.CONFIRMED,
            )
        )
        session.commit()
    finally:
        session.close()

    header = auth_header(client, "u1@example.org")
    response = client.get("/api/spaces", headers=header)
    assert response.status_code == 200, response.text
    space = next(item for item in response.json() if item["id"] == client.space_id)
    assert space["is_currently_available"] is False
