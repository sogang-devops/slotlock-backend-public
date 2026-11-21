from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.models.space import Space, SpaceType
from tests.conftest import TestingSessionLocal, auth_header


KST = ZoneInfo("Asia/Seoul")


def test_seat_rejects_future_date_reservation(client):
    """Reading seats cannot be reserved for a future date through the API."""
    session = TestingSessionLocal()
    try:
        seat = session.get(Space, client.space_id)
        seat.space_type = SpaceType.SEAT
        seat.capacity = 1
        session.commit()
    finally:
        session.close()

    tomorrow = datetime.now(KST).date() + timedelta(days=1)
    start = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 10, 0, tzinfo=KST)
    response = client.post(
        "/api/reservations",
        json={
            "space_id": client.space_id,
            "start_at": start.isoformat(),
            "end_at": (start + timedelta(hours=1)).isoformat(),
        },
        headers=auth_header(client, "u1@example.org"),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "열람 좌석은 오늘만 예약할 수 있습니다."
