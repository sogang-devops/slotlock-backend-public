"""Import the SAINT seminar and study-room inventory.

Revision ID: 008
Revises: 007
Create Date: 2026-10-11
"""

from datetime import time
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "008"
down_revision: Union[str, None] = "007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (capacity, building_name, location_detail, space_label)
# Source: SAINT reservation search, 2026-10-14 through 2026-10-24.
# PA303D-M do not expose capacity in SAINT. They are imported as
# one-person study spaces until an authoritative capacity is supplied.
STUDY_ROOMS = (
    (4, "정하상관 (J)", "1층", "J117"),
    (3, "정하상관 (J)", "1층", "J119"),
    (3, "정하상관 (J)", "1층", "J121"),
    (3, "정하상관 (J)", "1층", "J123"),
    (4, "정하상관 (J)", "1층", "J125"),
    (4, "정하상관 (J)", "1층", "J127"),
    (4, "정하상관 (J)", "1층", "J129"),
    (4, "정하상관 (J)", "1층", "J131"),
    (8, "정하상관 (J)", "1층", "J133"),
    (1, "바오로경영관 (PA)", "3층", "PA303D"),
    (1, "바오로경영관 (PA)", "3층", "PA303E"),
    (1, "바오로경영관 (PA)", "3층", "PA303F"),
    (1, "바오로경영관 (PA)", "3층", "PA303G"),
    (1, "바오로경영관 (PA)", "3층", "PA303H"),
    (1, "바오로경영관 (PA)", "3층", "PA303I"),
    (1, "바오로경영관 (PA)", "3층", "PA303J"),
    (1, "바오로경영관 (PA)", "3층", "PA303K"),
    (1, "바오로경영관 (PA)", "3층", "PA303L"),
    (1, "바오로경영관 (PA)", "3층", "PA303M"),
)


def upgrade() -> None:
    bind = op.get_bind()
    upsert_space = sa.text(
        """
        INSERT INTO spaces (
            description, capacity, building_name, location_detail, space_label,
            space_type, status, deleted_at
        ) VALUES (
            NULL, :capacity, :building_name, :location_detail, :space_label,
            CAST('STUDY_ROOM' AS space_type), CAST('ACTIVE' AS space_status), NULL
        )
        ON CONFLICT ON CONSTRAINT uq_spaces_building_location_detail_label
        DO UPDATE SET
            description = NULL,
            capacity = EXCLUDED.capacity,
            space_type = EXCLUDED.space_type,
            status = EXCLUDED.status,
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

    for capacity, building_name, location_detail, space_label in STUDY_ROOMS:
        space_id = bind.execute(
            upsert_space,
            {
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
    # Seeded operational data is intentionally retained on downgrade.
    pass
