"""예약 생성·취소·입실·퇴실 비즈니스 로직."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models.reservation import Reservation, ReservationStatus
from app.models.space import Space, SpaceStatus, SpaceType
from app.models.user import User
from app.services.cache import cache_delete_pattern
from app.services.settings import get_app_settings

KST = ZoneInfo("Asia/Seoul")
LATE_BOOKING_CHECKIN_WINDOW = timedelta(minutes=10)


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def _as_utc(dt: datetime) -> datetime:
    """Normalize persisted timestamps before comparing them with the current UTC time."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _check_in_deadline(reservation: Reservation, grace: timedelta) -> datetime:
    """Return the last moment a reservation can be checked in.

    A booking made after its start time must not already be expired.  In that
    case the member has a fixed ten-minute window from the booking creation
    time; otherwise the usual configurable window from the start time applies.
    """
    start = _as_utc(reservation.start_at)
    created = _as_utc(reservation.created_at)
    if created > start:
        return created + LATE_BOOKING_CHECKIN_WINDOW
    return start + grace


def _ensure_slot_aligned(start_at: datetime, end_at: datetime, slot_minutes: int) -> None:
    values = (start_at, end_at)
    if any(
        value.minute % slot_minutes != 0 or value.second != 0 or value.microsecond != 0
        for value in values
    ):
        raise HTTPException(status_code=400, detail=f"예약 시각은 {slot_minutes}분 단위여야 합니다.")


def _daily_used_minutes(db: Session, user_id: int, day_local: datetime) -> int:
    day_start = day_local.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    rows = (
        db.query(Reservation)
        .filter(
            Reservation.user_id == user_id,
            Reservation.status.in_(ReservationStatus.ACTIVE),
            Reservation.is_admin_block.is_(False),
            Reservation.start_at >= day_start,
            Reservation.start_at < day_end,
        )
        .all()
    )
    return sum(int((row.end_at - row.start_at).total_seconds() // 60) for row in rows)


def _ensure_within_operating_hours(db: Session, space: Space, start_at: datetime, end_at: datetime) -> None:
    if start_at.date() != end_at.date():
        raise HTTPException(status_code=400, detail="Reservation must start and end on the same day")

    day_of_week = (start_at.weekday() + 1) % 7
    operating_hour = next(
        (item for item in space.operating_hours if item.day_of_week == day_of_week),
        None,
    )
    if operating_hour is None:
        raise HTTPException(status_code=400, detail="Space is closed on this day")

    open_dt = start_at.replace(
        hour=operating_hour.opened_at.hour,
        minute=operating_hour.opened_at.minute,
        second=0,
        microsecond=0,
    )
    close_dt = start_at.replace(
        hour=operating_hour.closed_at.hour,
        minute=operating_hour.closed_at.minute,
        second=0,
        microsecond=0,
    )
    if start_at < open_dt or end_at > close_dt:
        raise HTTPException(status_code=400, detail="Outside space operating hours")


def _ensure_realtime_seat_booking(space: Space, start_at: datetime, end_at: datetime) -> None:
    """Seats are for same-day use only; other spaces retain advance booking."""
    if space.space_type != SpaceType.SEAT:
        return

    today = datetime.now(KST).date()
    if start_at.date() != today or end_at.date() != today:
        raise HTTPException(status_code=400, detail="열람 좌석은 오늘만 예약할 수 있습니다.")

    if end_at <= datetime.now(KST):
        raise HTTPException(status_code=400, detail="종료된 시간대는 예약할 수 없습니다.")


def create_reservation(
    db: Session,
    user: User,
    space_id: int,
    start_at: datetime,
    end_at: datetime,
    party_size: int = 1,
    note: str | None = None,
) -> Reservation:
    start_at = _ensure_aware(start_at)
    end_at = _ensure_aware(end_at)

    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="end_at must be after start_at")
    settings = get_app_settings(db)
    _ensure_slot_aligned(start_at, end_at, settings.slot_minutes)

    space = db.get(Space, space_id)
    if not space or space.status != SpaceStatus.ACTIVE:
        raise HTTPException(status_code=404, detail="Space not found")

    if party_size < 1 or party_size > space.capacity:
        raise HTTPException(
            status_code=400,
            detail=f"party_size must be between 1 and this space's capacity ({space.capacity})",
        )

    _ensure_within_operating_hours(db, space, start_at, end_at)
    _ensure_realtime_seat_booking(space, start_at, end_at)

    if settings.daily_reservation_limit_minutes is not None:
        duration_minutes = int((end_at - start_at).total_seconds() // 60)
        if duration_minutes > settings.daily_reservation_limit_minutes:
            raise HTTPException(status_code=400, detail="일일 예약 한도를 초과했습니다.")

        db.execute(text("SELECT pg_advisory_xact_lock(:user_id)"), {"user_id": user.id})
        used_minutes = _daily_used_minutes(db, user.id, start_at)
        if used_minutes + duration_minutes > settings.daily_reservation_limit_minutes:
            raise HTTPException(status_code=400, detail="일일 예약 한도를 초과했습니다.")

    reservation = Reservation(
        user_id=user.id,
        space_id=space_id,
        start_at=start_at,
        end_at=end_at,
        status=ReservationStatus.CONFIRMED,
        party_size=party_size,
        note=note,
    )
    db.add(reservation)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="활성 예약 시간이 기존 예약 또는 사용자의 다른 예약과 겹칩니다",
        ) from None

    db.refresh(reservation)
    db.get(Reservation, reservation.id, options=[joinedload(Reservation.space), joinedload(Reservation.user)])
    cache_delete_pattern(f"slots:{space_id}:*")
    return reservation


def create_admin_block(
    db: Session,
    admin: User,
    space_id: int,
    start_at: datetime,
    end_at: datetime,
    reason: str | None = None,
) -> Reservation:
    """Block off a time range on a space (e.g. a school class) instead of a real booking.

    일반 예약과 달리 이용 인원을 적용하지 않고 공간의 특정 시간을 차단한다.
    """
    start_at = _ensure_aware(start_at)
    end_at = _ensure_aware(end_at)

    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="end_at must be after start_at")
    _ensure_slot_aligned(start_at, end_at, get_app_settings(db).slot_minutes)

    space = db.get(Space, space_id)
    if not space or space.status != SpaceStatus.ACTIVE:
        raise HTTPException(status_code=404, detail="Space not found")

    _ensure_within_operating_hours(db, space, start_at, end_at)

    block = Reservation(
        user_id=admin.id,
        space_id=space_id,
        start_at=start_at,
        end_at=end_at,
        status=ReservationStatus.CONFIRMED,
        party_size=1,
        is_admin_block=True,
        note=reason,
    )
    db.add(block)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Time slot already reserved (overlap excluded by DB constraint)",
        ) from None

    db.refresh(block)
    db.get(Reservation, block.id, options=[joinedload(Reservation.space), joinedload(Reservation.user)])
    cache_delete_pattern(f"slots:{space_id}:*")
    return block


def cancel_reservation(db: Session, user: User, reservation_id: int) -> Reservation:
    # Lock the row so a concurrent check-in/check-out/cancel on the same reservation
    # can't race past this status check with a stale read (lost-update).
    r = db.get(Reservation, reservation_id, with_for_update=True)
    if not r:
        raise HTTPException(status_code=404, detail="Reservation not found")
    if r.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not your reservation")
    if r.status not in ReservationStatus.ACTIVE:
        raise HTTPException(status_code=400, detail=f"Cannot cancel status={r.status}")
    r.status = ReservationStatus.CANCELLED
    db.commit()
    db.refresh(r)
    cache_delete_pattern(f"slots:{r.space_id}:*")
    return r


def check_in(db: Session, user: User, reservation_id: int) -> Reservation:
    r = db.get(Reservation, reservation_id, with_for_update=True)
    if not r:
        raise HTTPException(status_code=404, detail="Reservation not found")
    if r.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not your reservation")
    if r.is_admin_block:
        raise HTTPException(status_code=400, detail="Cannot check in to an admin block")
    if r.status != ReservationStatus.CONFIRMED:
        raise HTTPException(status_code=400, detail=f"Cannot check in status={r.status}")
    now = datetime.now(timezone.utc)
    grace = timedelta(minutes=get_app_settings(db).checkin_grace_minutes)
    start = _as_utc(r.start_at)
    if now < start - grace:
        raise HTTPException(status_code=400, detail="Too early to check in")
    if now > _check_in_deadline(r, grace):
        raise HTTPException(status_code=400, detail="Check-in window expired")
    r.status = ReservationStatus.CHECKED_IN
    r.checked_in_at = now
    db.commit()
    db.refresh(r)
    return r


def check_out(db: Session, user: User, reservation_id: int) -> Reservation:
    """End a checked-in reservation early, freeing the remaining time for others to book."""
    r = db.get(Reservation, reservation_id, with_for_update=True)
    if not r:
        raise HTTPException(status_code=404, detail="Reservation not found")
    if r.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not your reservation")
    if r.status != ReservationStatus.CHECKED_IN:
        raise HTTPException(status_code=400, detail=f"Cannot check out status={r.status}")
    r.status = ReservationStatus.COMPLETED
    db.commit()
    db.refresh(r)
    cache_delete_pattern(f"slots:{r.space_id}:*")
    return r


def list_my_reservations(db: Session, user: User) -> list[Reservation]:
    """A user's own bookings — excludes admin blocks, which aren't personal reservations."""
    return (
        db.query(Reservation)
        .options(joinedload(Reservation.space))
        .filter(Reservation.user_id == user.id, Reservation.is_admin_block.is_(False))
        .order_by(Reservation.start_at.desc())
        .all()
    )


def list_reservations_for_day(
    db: Session, day_local: datetime, space_id: int | None = None
) -> list[Reservation]:
    """All reservations (any status) starting on the given KST calendar day — for the admin dashboard."""
    day_start = day_local.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    query = (
        db.query(Reservation)
        .options(joinedload(Reservation.space), joinedload(Reservation.user))
        .filter(Reservation.start_at >= day_start, Reservation.start_at < day_end)
    )
    if space_id is not None:
        query = query.filter(Reservation.space_id == space_id)
    return query.order_by(Reservation.start_at).all()


def auto_cancel_no_shows(db: Session) -> int:
    """Mark confirmed reservations past grace as no_show and free the slot.

    Admin blocks are excluded — nobody "shows up" to a block, and flipping it to
    no_show would free the room again after the grace period, defeating the block.
    """
    settings = get_app_settings(db)
    now = datetime.now(timezone.utc)
    rows = (
        db.query(Reservation)
        .filter(
            Reservation.status == ReservationStatus.CONFIRMED,
            Reservation.is_admin_block.is_(False),
            Reservation.start_at < now,
        )
        .all()
    )
    count = 0
    for r in rows:
        grace = timedelta(minutes=settings.checkin_grace_minutes)
        if now <= _check_in_deadline(r, grace):
            continue
        r.status = ReservationStatus.NO_SHOW
        count += 1
        cache_delete_pattern(f"slots:{r.space_id}:*")
    if count:
        db.commit()
    return count
