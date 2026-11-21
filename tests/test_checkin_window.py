from datetime import datetime, timedelta, timezone

from app.models.reservation import Reservation
from app.services.reservations import _check_in_deadline


def _reservation(*, start_at: datetime, created_at: datetime) -> Reservation:
    return Reservation(start_at=start_at, end_at=start_at + timedelta(hours=1), created_at=created_at)


def test_regular_booking_uses_start_time_grace_period():
    start = datetime(2026, 10, 11, 15, 30, tzinfo=timezone.utc)
    reservation = _reservation(start_at=start, created_at=start - timedelta(minutes=20))

    assert _check_in_deadline(reservation, timedelta(minutes=15)) == start + timedelta(minutes=15)


def test_late_booking_gets_ten_minutes_from_creation_time():
    start = datetime(2026, 10, 11, 15, 30, tzinfo=timezone.utc)
    created_at = start + timedelta(minutes=10)
    reservation = _reservation(start_at=start, created_at=created_at)

    assert _check_in_deadline(reservation, timedelta(minutes=15)) == created_at + timedelta(minutes=10)
