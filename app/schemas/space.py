from datetime import time

from pydantic import BaseModel, Field, model_validator

from app.models.space import SeatLayout, SpaceStatus, SpaceType


class SpaceOperatingHoursOut(BaseModel):
    day_of_week: int
    opened_at: time
    closed_at: time

    model_config = {"from_attributes": True}


class SpaceOperatingHoursCreate(SpaceOperatingHoursOut):
    @model_validator(mode="after")
    def validate_operating_hours(self):
        if not 0 <= self.day_of_week <= 6:
            raise ValueError("day_of_week must be between 0 and 6")
        if self.closed_at <= self.opened_at:
            raise ValueError("closed_at must be after opened_at")
        return self


class SpaceListOut(BaseModel):
    id: int
    building_name: str
    location_detail: str
    space_label: str
    space_type: SpaceType
    name: str
    description: str | None
    capacity: int
    status: SpaceStatus
    seat_layout: SeatLayout | None = None
    location: str
    open_time: time
    close_time: time
    is_active: bool
    is_currently_available: bool

    model_config = {"from_attributes": True}


class SpaceOut(SpaceListOut):
    operating_hours: list[SpaceOperatingHoursOut]


class SpaceCreate(BaseModel):
    building_name: str = Field(min_length=1, max_length=100)
    location_detail: str = Field(min_length=1, max_length=50)
    space_label: str = Field(min_length=1, max_length=100)
    space_type: SpaceType
    description: str | None = None
    capacity: int = Field(default=4, ge=1, le=100)
    seat_layout: SeatLayout | None = None
    operating_hours: list[SpaceOperatingHoursCreate] = Field(min_length=1, max_length=7)

    @model_validator(mode="after")
    def validate_unique_weekdays(self):
        days = [operating_hour.day_of_week for operating_hour in self.operating_hours]
        if len(days) != len(set(days)):
            raise ValueError("운영시간의 요일은 중복될 수 없습니다")
        if self.space_type == SpaceType.SEAT and self.capacity != 1:
            raise ValueError("좌석의 수용 인원은 1명이어야 합니다")
        return self
