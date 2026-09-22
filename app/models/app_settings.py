"""관리자가 조정하는 단일 운영 설정을 정의한다."""
from sqlalchemy import CheckConstraint, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

APP_SETTINGS_ROW_ID = 1


class AppSettings(Base):
    """설정 ID가 1인 행 하나만 유지한다."""

    __tablename__ = "app_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_app_settings_singleton"),
        CheckConstraint(
            "daily_reservation_limit_minutes IS NULL OR daily_reservation_limit_minutes >= 30",
            name="ck_app_settings_daily_limit",
        ),
        CheckConstraint(
            "slot_minutes >= 30 AND slot_minutes <= 240 AND slot_minutes % 30 = 0",
            name="ck_app_settings_slot_minutes",
        ),
        CheckConstraint(
            "checkin_grace_minutes BETWEEN 0 AND 180",
            name="ck_app_settings_checkin_grace_minutes",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=APP_SETTINGS_ROW_ID)
    daily_reservation_limit_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    slot_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    checkin_grace_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
