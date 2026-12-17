"""badges: the semester count of a jubilee band

Revision ID: d5a0da3cf7e9
Revises: d5f7b9c1e3a4
Create Date: 2026-12-17 10:00:00.000000

A jubilee band honours a number of semesters of membership. That number was
only part of the band's name ("50-Semester-Jubelband"), so code that needs it
would have to parse a display text. It becomes a column of its own: set for
every band of the jubelband group and for no other badge, positive, and unique
(two bands for the same number of semesters would make "already received"
ambiguous).

The upgrade fills the column from the existing names. A jubelband whose name
does not start with a number of semesters leaves the column empty, so the
group CHECK refuses it and the upgrade stops instead of storing a guess. The
downgrade drops the column; the names still carry the number.
"""

from typing import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d5a0da3cf7e9"
down_revision: str | Sequence[str] | None = "d5f7b9c1e3a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "badges"
POSITIVE_CHECK = "badges_semesters_check"
GROUP_CHECK = "badges_semesters_group_check"
UNIQUE_KEY = "badges_semesters_key"


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(TABLE, sa.Column("semesters", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE badges "
        "SET semesters = "
        "substring(name FROM '^([0-9]+)-Semester-Jubelband$')::integer "
        "WHERE \"group\" = 'jubelband'"
    )
    op.create_check_constraint(
        POSITIVE_CHECK, TABLE, "semesters IS NULL OR semesters > 0"
    )
    op.create_check_constraint(
        GROUP_CHECK,
        TABLE,
        "(semesters IS NOT NULL) = (\"group\" IS NOT DISTINCT FROM 'jubelband')",
    )
    op.create_unique_constraint(UNIQUE_KEY, TABLE, ["semesters"])


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(UNIQUE_KEY, TABLE, type_="unique")
    op.drop_constraint(GROUP_CHECK, TABLE, type_="check")
    op.drop_constraint(POSITIVE_CHECK, TABLE, type_="check")
    op.drop_column(TABLE, "semesters")
