"""add scheduled_for and unique constraint to check_runs

Revision ID: d5f9eb599286
Revises: 2b235b4e16e0
Create Date: 2027-01-01 21:48:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d5f9eb599286"
down_revision: Union[str, Sequence[str], None] = "2b235b4e16e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Adiciona scheduled_for e constraint UNIQUE (check_id, scheduled_for) em check_runs."""
    op.add_column(
        "check_runs",
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_unique_constraint(
        "uq_check_runs_check_id_scheduled_for",
        "check_runs",
        ["check_id", "scheduled_for"],
    )


def downgrade() -> None:
    """Remove constraint UNIQUE e coluna scheduled_for de check_runs."""
    op.drop_constraint(
        "uq_check_runs_check_id_scheduled_for",
        "check_runs",
        type_="unique",
    )
    op.drop_column("check_runs", "scheduled_for")
