from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, selectinload

from app.core.deps import get_admin_user, get_current_user
from app.database import get_db
from app.models.reservation import Reservation, ReservationStatus
from app.models.space import Space, SpaceOperatingHours, SpaceStatus
from app.models.user import User
from app.schemas.reservation import SlotOut, SlotsResponse
from app.schemas.space import SpaceCreate, SpaceListOut, SpaceOperatingHoursOut, SpaceOut
from app.services.slots import generate_slots

router = APIRouter(prefix="/spaces", tags=["spaces"])
KST = ZoneInfo("Asia/Seoul")


def to_space_out(space: Space, is_currently_available: bool = True) -> SpaceOut:
    """기존 화면 호환용 표시값과 새 구조화 공간 정보를 함께 반환한다."""
    operating_hours = sorted(space.operating_hours, key=lambda item: item.day_of_week)
    return SpaceOut(
        id=space.id,
        building_name=space.building_name,
        location_detail=space.location_detail,
        space_label=space.space_label,
        space_type=space.space_type,
        description=space.description,
        capacity=space.capacity,
        status=space.status,
        seat_layout=space.seat_layout,
        operating_hours=[SpaceOperatingHoursOut.model_validate(item) for item in operating_hours],
        name=f"{space.building_name} {space.location_detail} {space.space_label}",
        location=f"{space.building_name} {space.location_detail}",
        open_time=min(item.opened_at for item in operating_hours),
        close_time=max(item.closed_at for item in operating_hours),
        is_active=space.status == SpaceStatus.ACTIVE,
        is_currently_available=is_currently_available,
    )


def to_space_list_out(space: Space, unavailable_space_ids: set[int] | None = None) -> SpaceListOut:
    """공간 목록 화면에 필요한 요약 정보만 반환한다."""
    operating_hours = sorted(space.operating_hours, key=lambda item: item.day_of_week)
    return SpaceListOut(
        id=space.id,
        building_name=space.building_name,
        location_detail=space.location_detail,
        space_label=space.space_label,
        space_type=space.space_type,
        description=space.description,
        capacity=space.capacity,
        status=space.status,
        seat_layout=space.seat_layout,
        name=f"{space.building_name} {space.location_detail} {space.space_label}",
        location=f"{space.building_name} {space.location_detail}",
        open_time=min(item.opened_at for item in operating_hours),
        close_time=max(item.closed_at for item in operating_hours),
        is_active=space.status == SpaceStatus.ACTIVE,
        is_currently_available=space.id not in (unavailable_space_ids or set()),
    )


def current_unavailable_space_ids(db: Session) -> set[int]:
    now = datetime.now(KST)
    return {
        space_id
        for (space_id,) in (
            db.query(Reservation.space_id)
            .filter(
                Reservation.status.in_(ReservationStatus.ACTIVE),
                Reservation.start_at <= now,
                Reservation.end_at > now,
            )
            .distinct()
            .all()
        )
    }


@router.get("", response_model=list[SpaceListOut])
def list_spaces(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    unavailable_space_ids = current_unavailable_space_ids(db)
    spaces = (
        db.query(Space)
        .options(selectinload(Space.operating_hours))
        .filter(Space.status == SpaceStatus.ACTIVE)
        .order_by(Space.building_name, Space.location_detail, Space.space_label)
        .all()
    )
    return [to_space_list_out(space, unavailable_space_ids) for space in spaces]


@router.get("/{space_id}", response_model=SpaceOut)
def get_space(space_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    space = (
        db.query(Space)
        .options(selectinload(Space.operating_hours))
        .filter(Space.id == space_id, Space.status == SpaceStatus.ACTIVE)
        .first()
    )
    if not space:
        raise HTTPException(status_code=404, detail="Space not found")
    return to_space_out(space, space.id not in current_unavailable_space_ids(db))


@router.get("/{space_id}/slots", response_model=SlotsResponse)
def get_slots(
    space_id: int,
    day: date = Query(..., alias="date", description="YYYY-MM-DD (campus local KST)"),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    space = (
        db.query(Space)
        .options(selectinload(Space.operating_hours))
        .filter(Space.id == space_id, Space.status == SpaceStatus.ACTIVE)
        .first()
    )
    if not space:
        raise HTTPException(status_code=404, detail="Space not found")
    raw = generate_slots(db, space, day)
    slots = [
        SlotOut(
            start_at=datetime.fromisoformat(s["start_at"]),
            end_at=datetime.fromisoformat(s["end_at"]),
            available=s["available"],
        )
        for s in raw
    ]
    return SlotsResponse(space_id=space_id, date=day, slots=slots)


@router.post("", response_model=SpaceOut, status_code=201)
def create_space(
    body: SpaceCreate,
    db: Session = Depends(get_db),
    _: User = Depends(get_admin_user),
):
    existing = (
        db.query(Space)
        .filter(
            Space.building_name == body.building_name,
            Space.location_detail == body.location_detail,
            Space.space_label == body.space_label,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="같은 위치와 이름의 공간이 이미 존재합니다")

    space = Space(
        building_name=body.building_name,
        location_detail=body.location_detail,
        space_label=body.space_label,
        space_type=body.space_type,
        description=body.description,
        capacity=body.capacity,
        status=SpaceStatus.ACTIVE,
        seat_layout=body.seat_layout,
        operating_hours=[
            SpaceOperatingHours(
                day_of_week=item.day_of_week,
                opened_at=item.opened_at,
                closed_at=item.closed_at,
            )
            for item in body.operating_hours
        ],
    )
    db.add(space)
    db.commit()
    db.refresh(space)
    return to_space_out(space)
