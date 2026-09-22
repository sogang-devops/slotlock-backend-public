from pydantic import BaseModel, Field, field_validator


class AppSettingsOut(BaseModel):
    daily_reservation_limit_minutes: int | None
    slot_minutes: int
    checkin_grace_minutes: int

    model_config = {"from_attributes": True}


class AppSettingsUpdate(BaseModel):
    daily_reservation_limit_minutes: int | None = Field(default=None, ge=30, le=1440)
    slot_minutes: int = Field(ge=30, le=240)
    checkin_grace_minutes: int = Field(ge=0, le=180)

    @field_validator("slot_minutes")
    @classmethod
    def validate_slot_minutes(cls, value: int) -> int:
        if value % 30 != 0:
            raise ValueError("예약 슬롯 단위는 30분 배수여야 합니다.")
        return value
