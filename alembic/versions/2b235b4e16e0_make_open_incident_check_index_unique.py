"""make open incident check index unique

Revision ID: 2b235b4e16e0
Revises: 0fc5761c1311
Create Date: 2026-12-26 22:49:12.470808

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2b235b4e16e0"
down_revision: Union[str, Sequence[str], None] = "0fc5761c1311"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Recria o índice parcial de incidentes abertos como UNIQUE."""
    op.drop_index(
        "ix_incidents_open_check_id",
        table_name="incidents",
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        "ix_incidents_open_check_id",
        "incidents",
        ["check_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )


def downgrade() -> None:
    """Restaura o índice parcial anterior (não único) em incidents."""
    op.drop_index(
        "ix_incidents_open_check_id",
        table_name="incidents",
        postgresql_where=sa.text("status = 'open'"),
    )
    op.create_index(
        "ix_incidents_open_check_id",
        "incidents",
        ["check_id"],
        unique=False,
        postgresql_where=sa.text("status = 'open'"),
    )
