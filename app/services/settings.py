"""관리자 설정을 단일 행으로 조회·수정한다."""
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.app_settings import APP_SETTINGS_ROW_ID, AppSettings


def get_app_settings(db: Session) -> AppSettings:
    row = db.get(AppSettings, APP_SETTINGS_ROW_ID)
    if row is None:
        # 시드가 생략된 환경에서도 기본 설정 행을 생성한다.
        env = get_settings()
        row = AppSettings(
            id=APP_SETTINGS_ROW_ID,
            daily_reservation_limit_minutes=None,
            slot_minutes=env.slot_minutes,
            checkin_grace_minutes=env.checkin_grace_minutes,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def update_app_settings(
    db: Session,
    *,
    daily_reservation_limit_minutes: int | None,
    slot_minutes: int,
    checkin_grace_minutes: int,
) -> AppSettings:
    row = get_app_settings(db)
    row.daily_reservation_limit_minutes = daily_reservation_limit_minutes
    row.slot_minutes = slot_minutes
    row.checkin_grace_minutes = checkin_grace_minutes
    db.commit()
    db.refresh(row)
    return row
