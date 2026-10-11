"""Add classroom seating layout and import SAINT classroom inventory.

Revision ID: 007
Revises: 006
Create Date: 2026-10-11
"""
from datetime import time
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "007"
down_revision: Union[str, None] = "006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


SEAT_LAYOUT_VALUES = ("FIXED", "MOVABLE")
# (seat_layout, capacity, building_name, location_detail, space_label)
CLASSROOMS = (
    # 가브리엘관
    ("MOVABLE", 60, "가브리엘관 (GA)", "3층", "GA305"),
    ("MOVABLE", 70, "가브리엘관 (GA)", "4층", "GA401"),
    ("MOVABLE", 30, "가브리엘관 (GA)", "4층", "GA402"),
    ("MOVABLE", 82, "가브리엘관 (GA)", "4층", "GA403"),
    ("MOVABLE", 35, "가브리엘관 (GA)", "4층", "GA404"),
    # 김대건관
    ("MOVABLE", 200, "김대건관 (K)", "2층", "K201"),
    ("FIXED", 250, "김대건관 (K)", "2층", "K202"),
    ("MOVABLE", 150, "김대건관 (K)", "2층", "K203"),
    ("MOVABLE", 50, "김대건관 (K)", "2층", "K208"),
    ("MOVABLE", 80, "김대건관 (K)", "2층", "K212"),
    ("MOVABLE", 200, "김대건관 (K)", "3층", "K301"),
    ("FIXED", 250, "김대건관 (K)", "3층", "K302"),
    ("MOVABLE", 150, "김대건관 (K)", "3층", "K303"),
    ("MOVABLE", 95, "김대건관 (K)", "3층", "K304"),
    ("MOVABLE", 100, "김대건관 (K)", "3층", "K305"),
    ("MOVABLE", 50, "김대건관 (K)", "3층", "K306"),
    ("MOVABLE", 80, "김대건관 (K)", "3층", "K307"),
    ("MOVABLE", 60, "김대건관 (K)", "3층", "K309"),
    ("FIXED", 160, "김대건관 (K)", "4층", "K401"),
    ("FIXED", 135, "김대건관 (K)", "4층", "K402"),
    ("FIXED", 130, "김대건관 (K)", "4층", "K403"),
    ("MOVABLE", 95, "김대건관 (K)", "4층", "K404"),
    ("MOVABLE", 95, "김대건관 (K)", "4층", "K405"),
    ("MOVABLE", 60, "김대건관 (K)", "4층", "K406"),
    ("MOVABLE", 200, "김대건관 (K)", "5층", "K501"),
    ("MOVABLE", 135, "김대건관 (K)", "5층", "K502"),
    ("MOVABLE", 140, "김대건관 (K)", "5층", "K503"),
    ("MOVABLE", 90, "김대건관 (K)", "5층", "K504"),
    ("MOVABLE", 80, "김대건관 (K)", "5층", "K507"),
    # 다산관
    ("MOVABLE", 60, "다산관 (D)", "2층", "D201"),
    ("MOVABLE", 128, "다산관 (D)", "2층", "D202"),
    ("MOVABLE", 95, "다산관 (D)", "3층", "D301"),
    ("MOVABLE", 90, "다산관 (D)", "3층", "D302"),
    ("MOVABLE", 25, "다산관 (D)", "3층", "D304"),
    ("MOVABLE", 65, "다산관 (D)", "5층", "D502"),
    ("MOVABLE", 65, "다산관 (D)", "5층", "D504"),
    ("MOVABLE", 40, "다산관 (D)", "6층", "D601"),
    # 리찌과학관 · 리찌별관
    ("FIXED", 150, "리찌과학관 (R)", "4층", "R404"),
    ("FIXED", 160, "리찌별관 (RA)", "2층", "RA204"),
    ("MOVABLE", 100, "리찌별관 (RA)", "3층", "RA308"),
    ("MOVABLE", 100, "리찌별관 (RA)", "3층", "RA310"),
    ("MOVABLE", 80, "리찌별관 (RA)", "4층", "RA408"),
    ("MOVABLE", 95, "리찌별관 (RA)", "4층", "RA410"),
    # 마태오관
    ("MOVABLE", 182, "마태오관 (MA)", "1층", "MA102"),
    ("MOVABLE", 140, "마태오관 (MA)", "1층", "MA104"),
    ("MOVABLE", 140, "마태오관 (MA)", "1층", "MA106"),
    ("FIXED", 80, "마태오관 (MA)", "2층", "MA201"),
    ("MOVABLE", 140, "마태오관 (MA)", "2층", "MA202"),
    ("FIXED", 80, "마태오관 (MA)", "2층", "MA203"),
    ("FIXED", 96, "마태오관 (MA)", "2층", "MA204"),
    ("FIXED", 96, "마태오관 (MA)", "2층", "MA206"),
    ("FIXED", 96, "마태오관 (MA)", "2층", "MA208"),
    ("FIXED", 70, "마태오관 (MA)", "4층", "MA402"),
    # 바오로경영관 · 아담샬관
    ("FIXED", 148, "바오로경영관 (PA)", "1층", "PA101"),
    ("FIXED", 78, "바오로경영관 (PA)", "2층", "PA201"),
    ("FIXED", 78, "바오로경영관 (PA)", "2층", "PA203"),
    ("MOVABLE", 90, "아담샬관 (AS)", "3층", "AS301"),
    ("MOVABLE", 90, "아담샬관 (AS)", "3층", "AS303"),
    ("MOVABLE", 44, "아담샬관 (AS)", "3층", "AS305"),
    ("MOVABLE", 30, "아담샬관 (AS)", "3층", "AS311"),
    ("MOVABLE", 55, "아담샬관 (AS)", "4층", "AS412"),
    ("MOVABLE", 130, "아담샬관 (AS)", "4층", "AS414"),
    ("FIXED", 123, "아담샬관 (AS)", "5층", "AS510"),
    # 정하상관
    ("FIXED", 205, "정하상관 (J)", "1층", "J102"),
    ("MOVABLE", 56, "정하상관 (J)", "1층", "J104"),
    ("MOVABLE", 56, "정하상관 (J)", "1층", "J106"),
    ("MOVABLE", 135, "정하상관 (J)", "1층", "J107"),
    ("MOVABLE", 56, "정하상관 (J)", "1층", "J108"),
    ("MOVABLE", 29, "정하상관 (J)", "1층", "J110"),
    ("MOVABLE", 29, "정하상관 (J)", "1층", "J112"),
    ("MOVABLE", 29, "정하상관 (J)", "1층", "J114"),
    ("MOVABLE", 29, "정하상관 (J)", "1층", "J116"),
    ("FIXED", 240, "정하상관 (J)", "1층", "J118"),
    ("MOVABLE", 75, "정하상관 (J)", "1층", "J128"),
    ("MOVABLE", 42, "정하상관 (J)", "2층", "J202"),
    ("MOVABLE", 42, "정하상관 (J)", "2층", "J204"),
    ("MOVABLE", 55, "정하상관 (J)", "2층", "J207"),
    ("MOVABLE", 62, "정하상관 (J)", "2층", "J209"),
    ("MOVABLE", 25, "정하상관 (J)", "2층", "J211"),
    ("MOVABLE", 69, "정하상관 (J)", "2층", "J215"),
    ("MOVABLE", 57, "정하상관 (J)", "2층", "J217"),
    ("MOVABLE", 69, "정하상관 (J)", "2층", "J219"),
    ("FIXED", 90, "정하상관 (J)", "3층", "J307"),
    ("FIXED", 90, "정하상관 (J)", "3층", "J309"),
    ("FIXED", 95, "정하상관 (J)", "3층", "J311"),
    ("MOVABLE", 41, "정하상관 (J)", "3층", "J313"),
    ("MOVABLE", 30, "정하상관 (J)", "3층", "J315"),
    ("MOVABLE", 30, "정하상관 (J)", "3층", "J317"),
    ("MOVABLE", 30, "정하상관 (J)", "3층", "J319"),
    ("MOVABLE", 30, "정하상관 (J)", "3층", "J321"),
    ("MOVABLE", 29, "정하상관 (J)", "3층", "J323"),
    ("MOVABLE", 48, "정하상관 (J)", "3층", "J325"),
    ("MOVABLE", 68, "정하상관 (J)", "3층", "J327"),
    ("MOVABLE", 52, "정하상관 (J)", "6층", "J602"),
    ("MOVABLE", 28, "정하상관 (J)", "6층", "J609"),
    # 하비에르관
    ("MOVABLE", 60, "하비에르관 (X)", "3층", "X349"),
    ("MOVABLE", 60, "하비에르관 (X)", "3층", "X353"),
    ("MOVABLE", 30, "하비에르관 (X)", "4층", "X426"),
    ("MOVABLE", 30, "하비에르관 (X)", "4층", "X428"),
    ("MOVABLE", 55, "하비에르관 (X)", "4층", "X429"),
    ("MOVABLE", 30, "하비에르관 (X)", "4층", "X430"),
)


def upgrade() -> None:
    bind = op.get_bind()
    seat_layout = postgresql.ENUM(*SEAT_LAYOUT_VALUES, name="seat_layout")
    seat_layout.create(bind, checkfirst=True)
    op.add_column(
        "spaces",
        sa.Column(
            "seat_layout",
            postgresql.ENUM(*SEAT_LAYOUT_VALUES, name="seat_layout", create_type=False),
            nullable=True,
        ),
    )

    upsert_space = sa.text(
        """
        INSERT INTO spaces (
            description, capacity, building_name, location_detail, space_label,
            space_type, status, seat_layout, deleted_at
        ) VALUES (
            NULL, :capacity, :building_name, :location_detail, :space_label,
            CAST('CLASSROOM' AS space_type), CAST('ACTIVE' AS space_status),
            CAST(:seat_layout AS seat_layout), NULL
        )
        ON CONFLICT ON CONSTRAINT uq_spaces_building_location_detail_label
        DO UPDATE SET
            description = NULL,
            capacity = EXCLUDED.capacity,
            space_type = EXCLUDED.space_type,
            status = EXCLUDED.status,
            seat_layout = EXCLUDED.seat_layout,
            deleted_at = NULL
        RETURNING id
        """
    )
    upsert_hours = sa.text(
        """
        INSERT INTO space_operating_hours (space_id, day_of_week, opened_at, closed_at)
        VALUES (:space_id, :day_of_week, :opened_at, :closed_at)
        ON CONFLICT (space_id, day_of_week)
        DO UPDATE SET opened_at = EXCLUDED.opened_at, closed_at = EXCLUDED.closed_at
        """
    )

    for layout, capacity, building_name, location_detail, space_label in CLASSROOMS:
        space_id = bind.execute(
            upsert_space,
            {
                "seat_layout": layout,
                "capacity": capacity,
                "building_name": building_name,
                "location_detail": location_detail,
                "space_label": space_label,
            },
        ).scalar_one()
        for day_of_week in range(7):
            bind.execute(
                upsert_hours,
                {
                    "space_id": space_id,
                    "day_of_week": day_of_week,
                    "opened_at": time(9, 0),
                    "closed_at": time(22, 0),
                },
            )


def downgrade() -> None:
    # Imported operational data is intentionally retained on downgrade.
    op.drop_column("spaces", "seat_layout")
    postgresql.ENUM(name="seat_layout").drop(op.get_bind(), checkfirst=True)
