"""Incident categories: fatal, critical, major, minor (incidents.severity).

Roadmap item 58.1: incidents are put in one of four categories instead of high / medium / low, so Teams rules and
the tools they are raised in can pick, say, fatal and critical only. Existing incidents keep their meaning:
high becomes critical, medium major, low minor. No new table or column.

Revision: 0020
Follows:  0019
Created:  2026-12-25
"""
from alembic import op

revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    for old, new in (("high", "critical"), ("medium", "major"), ("low", "minor")):
        op.execute(f"UPDATE incidents SET severity = '{new}' WHERE severity = '{old}'")


def downgrade() -> None:
    for old, new in (("high", "critical"), ("medium", "major"), ("low", "minor")):
        op.execute(f"UPDATE incidents SET severity = '{old}' WHERE severity = '{new}'")
    op.execute("UPDATE incidents SET severity = 'high' WHERE severity = 'fatal'")
