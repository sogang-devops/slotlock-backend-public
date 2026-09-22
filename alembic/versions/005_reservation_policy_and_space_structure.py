"""예약 정책, 공간 저장 구조, 관리자 설정을 확장한다.

Revision ID: 005
Revises: 004
Create Date: 2026-09-22
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "005"
down_revision: Union[str, None] = "004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


SPACE_TYPE_VALUES = (
    "STUDY_ROOM",
    "SEMINAR_ROOM",
    "MEETING_ROOM",
    "CLASSROOM",
    "PC_LAB",
    "MULTIMEDIA_ROOM",
    "SEAT",
)
SPACE_STATUS_VALUES = ("ACTIVE", "INACTIVE", "DELETED")


def upgrade() -> None:
    space_type = postgresql.ENUM(*SPACE_TYPE_VALUES, name="space_type")
    space_status = postgresql.ENUM(*SPACE_STATUS_VALUES, name="space_status")
    space_type.create(op.get_bind(), checkfirst=True)
    space_status.create(op.get_bind(), checkfirst=True)

    op.add_column("spaces", sa.Column("building_name", sa.String(length=100), nullable=False))
    op.add_column("spaces", sa.Column("location_detail", sa.String(length=50), nullable=False))
    op.add_column("spaces", sa.Column("space_label", sa.String(length=100), nullable=False))
    op.add_column(
        "spaces",
        sa.Column(
            "space_type",
            postgresql.ENUM(*SPACE_TYPE_VALUES, name="space_type", create_type=False),
            nullable=False,
        ),
    )
    op.add_column(
        "spaces",
        sa.Column(
            "status",
            postgresql.ENUM(*SPACE_STATUS_VALUES, name="space_status", create_type=False),
            nullable=False,
        ),
    )
    op.add_column("spaces", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint(
        "uq_spaces_building_location_detail_label",
        "spaces",
        ["building_name", "location_detail", "space_label"],
    )
    op.create_check_constraint("ck_spaces_positive_capacity", "spaces", "capacity > 0")
    op.create_check_constraint(
        "ck_spaces_seat_capacity_one",
        "spaces",
        "space_type != 'SEAT'::space_type OR capacity = 1",
    )

    op.create_table(
        "space_operating_hours",
        sa.Column("space_id", sa.Integer(), nullable=False),
        sa.Column("day_of_week", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.Time(), nullable=False),
        sa.Column("closed_at", sa.Time(), nullable=False),
        sa.CheckConstraint("day_of_week BETWEEN 0 AND 6", name="ck_space_operating_hours_day_of_week"),
        sa.CheckConstraint("closed_at > opened_at", name="ck_space_operating_hours_time_range"),
        sa.ForeignKeyConstraint(["space_id"], ["spaces.id"]),
        sa.PrimaryKeyConstraint("space_id", "day_of_week"),
    )
    op.execute(
        """
        INSERT INTO space_operating_hours (space_id, day_of_week, opened_at, closed_at)
        SELECT spaces.id, weekdays.day_of_week, spaces.open_time, spaces.close_time
        FROM spaces
        CROSS JOIN generate_series(0, 6) AS weekdays(day_of_week)
        """
    )
    op.drop_constraint("spaces_name_key", "spaces", type_="unique")
    op.drop_column("spaces", "created_at")
    op.drop_column("spaces", "is_active")
    op.drop_column("spaces", "close_time")
    op.drop_column("spaces", "open_time")
    op.drop_column("spaces", "location")
    op.drop_column("spaces", "name")

    op.execute(
        """
        ALTER TABLE reservations
        ADD CONSTRAINT excl_no_overlap_active_for_user
        EXCLUDE USING gist (
            user_id WITH =,
            tstzrange(start_at, end_at, '[)') WITH &&
        )
        WHERE (status IN ('confirmed', 'checked_in') AND is_admin_block = false)
        """
    )
    op.create_check_constraint(
        "ck_reservation_half_hour_alignment",
        "reservations",
        "EXTRACT(MINUTE FROM start_at)::integer % 30 = 0 "
        "AND EXTRACT(MINUTE FROM end_at)::integer % 30 = 0 "
        "AND EXTRACT(SECOND FROM start_at) = 0 "
        "AND EXTRACT(SECOND FROM end_at) = 0",
    )

    op.add_column(
        "app_settings",
        sa.Column("daily_reservation_limit_minutes", sa.Integer(), nullable=True),
    )
    op.execute(
        "UPDATE app_settings "
        "SET daily_reservation_limit_minutes = ROUND(daily_limit_hours * 60)::integer"
    )
    op.drop_column("app_settings", "daily_limit_hours")
    op.alter_column("app_settings", "id", server_default=sa.text("1"))
    op.alter_column("app_settings", "slot_minutes", server_default=sa.text("30"))
    op.alter_column("app_settings", "checkin_grace_minutes", server_default=sa.text("15"))
    op.create_check_constraint("ck_app_settings_singleton", "app_settings", "id = 1")
    op.create_check_constraint(
        "ck_app_settings_daily_limit",
        "app_settings",
        "daily_reservation_limit_minutes IS NULL OR daily_reservation_limit_minutes >= 30",
    )
    op.create_check_constraint(
        "ck_app_settings_slot_minutes",
        "app_settings",
        "slot_minutes >= 30 AND slot_minutes <= 240 AND slot_minutes % 30 = 0",
    )
    op.create_check_constraint(
        "ck_app_settings_checkin_grace_minutes",
        "app_settings",
        "checkin_grace_minutes BETWEEN 0 AND 180",
    )


def downgrade() -> None:
    op.drop_constraint("ck_app_settings_checkin_grace_minutes", "app_settings", type_="check")
    op.drop_constraint("ck_app_settings_slot_minutes", "app_settings", type_="check")
    op.drop_constraint("ck_app_settings_daily_limit", "app_settings", type_="check")
    op.drop_constraint("ck_app_settings_singleton", "app_settings", type_="check")
    op.alter_column("app_settings", "checkin_grace_minutes", server_default=None)
    op.alter_column("app_settings", "slot_minutes", server_default=None)
    op.alter_column("app_settings", "id", server_default=None)
    op.add_column(
        "app_settings",
        sa.Column("daily_limit_hours", sa.Float(), nullable=False, server_default=sa.text("2")),
    )
    op.execute(
        "UPDATE app_settings "
        "SET daily_limit_hours = COALESCE(daily_reservation_limit_minutes, 0) / 60.0"
    )
    op.drop_column("app_settings", "daily_reservation_limit_minutes")
    op.execute(
        "ALTER TABLE reservations DROP CONSTRAINT IF EXISTS excl_no_overlap_active_for_user"
    )
    op.drop_constraint("ck_reservation_half_hour_alignment", "reservations", type_="check")
    op.drop_table("space_operating_hours")
    op.drop_constraint("ck_spaces_seat_capacity_one", "spaces", type_="check")
    op.drop_constraint("ck_spaces_positive_capacity", "spaces", type_="check")
    op.drop_constraint("uq_spaces_building_location_detail_label", "spaces", type_="unique")
    op.drop_column("spaces", "deleted_at")
    op.drop_column("spaces", "status")
    op.drop_column("spaces", "space_type")
    op.drop_column("spaces", "space_label")
    op.drop_column("spaces", "location_detail")
    op.drop_column("spaces", "building_name")

    op.add_column(
        "spaces",
        sa.Column("name", sa.String(length=120), nullable=False, server_default="legacy-space"),
    )
    op.create_unique_constraint("spaces_name_key", "spaces", ["name"])
    op.add_column(
        "spaces",
        sa.Column("location", sa.String(length=200), nullable=False, server_default=""),
    )
    op.add_column("spaces", sa.Column("open_time", sa.Time(), nullable=False, server_default="09:00"))
    op.add_column("spaces", sa.Column("close_time", sa.Time(), nullable=False, server_default="22:00"))
    op.add_column(
        "spaces",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "spaces",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    postgresql.ENUM(name="space_status").drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(name="space_type").drop(op.get_bind(), checkfirst=True)
