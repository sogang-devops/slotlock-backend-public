"""개발용 계정과 초기 공간 데이터를 생성한다."""
from datetime import time
import logging

from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.config import get_settings
from app.models.app_settings import APP_SETTINGS_ROW_ID, AppSettings
from app.models.space import Space, SpaceOperatingHours, SpaceStatus, SpaceType
from app.models.user import User

logger = logging.getLogger("slotlock.seed")

OPERATING_DAYS = range(7)
OPENED_AT = time(6, 0)
CLOSED_AT = time(23, 0)
STUDY_ROOM_LOCATIONS = (
    ("로욜라", "만레사존"),
    ("로욜라", "인벤툼"),
)

READING_ROOMS = (
    ("로욜라", "인벤툼 I", 113),
    ("로욜라", "인벤툼 II", 102),
    ("K관", "열람실", 311),
    ("PA관", "열람실", 101),
    ("J관", "일반열람실", 207),
    ("J관", "노트북전용실", 92),
    ("MA관", "열람실", 174),
)


def create_operating_hours() -> list[SpaceOperatingHours]:
    """모든 요일의 기본 운영시간을 만든다."""
    return [
        SpaceOperatingHours(day_of_week=day, opened_at=OPENED_AT, closed_at=CLOSED_AT)
        for day in OPERATING_DAYS
    ]


def seed_spaces(db: Session) -> None:
    """초기 스터디룸과 개별 좌석 예약 공간을 멱등하게 생성한다."""
    existing_keys = set(
        db.query(Space.building_name, Space.location_detail, Space.space_label).all()
    )

    spaces: list[Space] = []
    for building_name, location_detail in STUDY_ROOM_LOCATIONS:
        for room_number in range(1, 5):
            space_label = f"스터디룸 {room_number}"
            if (building_name, location_detail, space_label) in existing_keys:
                continue
            spaces.append(
                Space(
                    building_name=building_name,
                    location_detail=location_detail,
                    space_label=space_label,
                    space_type=SpaceType.STUDY_ROOM,
                    capacity=10,
                    status=SpaceStatus.ACTIVE,
                    operating_hours=create_operating_hours(),
                )
            )

    for building_name, location_detail, seat_count in READING_ROOMS:
        for seat_number in range(1, seat_count + 1):
            space_label = f"좌석 {seat_number:03d}"
            if (building_name, location_detail, space_label) in existing_keys:
                continue
            spaces.append(
                Space(
                    building_name=building_name,
                    location_detail=location_detail,
                    space_label=space_label,
                    space_type=SpaceType.SEAT,
                    capacity=1,
                    status=SpaceStatus.ACTIVE,
                    operating_hours=create_operating_hours(),
                )
            )

    if spaces:
        db.add_all(spaces)
        db.commit()
        logger.info("초기 예약 공간 %d개를 생성했습니다.", len(spaces))

def seed_demo_accounts(db: Session) -> None:
    settings = get_settings()
    accounts = (
        (settings.seed_admin_email, settings.seed_admin_password, "SlotLock Admin", True),
        (settings.seed_student_email, settings.seed_student_password, "Demo Student", False),
    )
    for email, password, full_name, is_admin in accounts:
        if not email or not password or db.query(User).filter(User.email == email.lower()).first():
            continue
        db.add(
            User(
                email=email.lower(),
                hashed_password=hash_password(password),
                full_name=full_name,
                is_admin=is_admin,
            )
        )
        db.commit()
        logger.info("개발용 계정을 생성했습니다: %s", email)


def seed_if_empty(db: Session) -> None:
    if get_settings().seed_demo_accounts:
        seed_demo_accounts(db)

    if db.query(AppSettings).count() == 0:
        db.add(
            AppSettings(
                id=APP_SETTINGS_ROW_ID,
                daily_reservation_limit_minutes=None,
                slot_minutes=30,
                checkin_grace_minutes=15,
            )
        )
        db.commit()
        logger.info("기본 관리자 설정을 생성했습니다.")

    seed_spaces(db)


if __name__ == "__main__":
    from app.database import SessionLocal

    session = SessionLocal()
    try:
        seed_if_empty(session)
    finally:
        session.close()
