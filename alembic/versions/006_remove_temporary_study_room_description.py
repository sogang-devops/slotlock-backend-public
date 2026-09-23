from typing import Sequence, Union

from alembic import op


revision: str = "006"
down_revision: Union[str, None] = "005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE spaces
        SET description = NULL
        WHERE description = '수용 인원은 임시값이며, 실제 운영 기준 확정 후 수정 예정'
        """
    )


def downgrade() -> None:
    pass
