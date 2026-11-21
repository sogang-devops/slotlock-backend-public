"""예약 공간과 요일별 운영시간 모델."""
from datetime import datetime, time
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SqlEnum,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class SpaceType(str, Enum):
    """예약 가능한 교내 공간 유형."""

    STUDY_ROOM = "STUDY_ROOM"
    SEMINAR_ROOM = "SEMINAR_ROOM"
    MEETING_ROOM = "MEETING_ROOM"
    CLASSROOM = "CLASSROOM"
    PC_LAB = "PC_LAB"
    MULTIMEDIA_ROOM = "MULTIMEDIA_ROOM"
    SEAT = "SEAT"


class SpaceStatus(str, Enum):
    """예약 공간 운영 상태."""

    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    DELETED = "DELETED"


class SeatLayout(str, Enum):
    """강의실 좌석 배치 유형."""

    FIXED = "FIXED"
    MOVABLE = "MOVABLE"


class Space(Base):
    __tablename__ = "spaces"
    __table_args__ = (
        UniqueConstraint(
            "building_name",
            "location_detail",
            "space_label",
            name="uq_spaces_building_location_detail_label",
        ),
        CheckConstraint("capacity > 0", name="ck_spaces_positive_capacity"),
        CheckConstraint(
            "space_type != 'SEAT' OR capacity = 1",
            name="ck_spaces_seat_capacity_one",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    building_name: Mapped[str] = mapped_column(String(100), nullable=False)
    location_detail: Mapped[str] = mapped_column(String(50), nullable=False)
    space_label: Mapped[str] = mapped_column(String(100), nullable=False)
    space_type: Mapped[SpaceType] = mapped_column(
        SqlEnum(SpaceType, name="space_type", values_callable=lambda values: [item.value for item in values]),
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    capacity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[SpaceStatus] = mapped_column(
        SqlEnum(SpaceStatus, name="space_status", values_callable=lambda values: [item.value for item in values]),
        default=SpaceStatus.ACTIVE,
        nullable=False,
    )
    seat_layout: Mapped[SeatLayout | None] = mapped_column(
        SqlEnum(SeatLayout, name="seat_layout", values_callable=lambda values: [item.value for item in values]),
        nullable=True,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    reservations = relationship("Reservation", back_populates="space")
    operating_hours = relationship(
        "SpaceOperatingHours",
        back_populates="space",
        cascade="all, delete-orphan",
    )


class SpaceOperatingHours(Base):
    """공간별 요일 운영시간."""

    __tablename__ = "space_operating_hours"
    __table_args__ = (
        CheckConstraint("day_of_week BETWEEN 0 AND 6", name="ck_space_operating_hours_day_of_week"),
        CheckConstraint("closed_at > opened_at", name="ck_space_operating_hours_time_range"),
    )

    space_id: Mapped[int] = mapped_column(ForeignKey("spaces.id"), primary_key=True)
    day_of_week: Mapped[int] = mapped_column(Integer, primary_key=True)
    opened_at: Mapped[time] = mapped_column(Time, nullable=False)
    closed_at: Mapped[time] = mapped_column(Time, nullable=False)

    space = relationship("Space", back_populates="operating_hours")
