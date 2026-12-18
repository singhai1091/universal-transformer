"""One scheduler across instances (scheduler_lease, job_state).

Roadmap item 48.2: background jobs (retention, retries, alerts, SLA checks, pollers, the nightly checks) run in
one process across all instances, the holder of a renewable lease, instead of in every web process. job_state
records when each job last ran, where and how it went. Nothing else changes.

Revision: 0004
Follows:  0003
Created:  2026-12-18
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('scheduler_lease',
                    sa.Column('name', sa.String(length=32), nullable=False),
                    sa.Column('holder', sa.String(length=128), nullable=True),
                    sa.Column('acquired_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('expires_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('name'))
    op.create_table('job_state',
                    sa.Column('name', sa.String(length=64), nullable=False),
                    sa.Column('every_seconds', sa.Integer(), nullable=False),
                    sa.Column('last_started', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('last_finished', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('last_ok', sa.Boolean(), nullable=True),
                    sa.Column('last_error', sa.Text(), nullable=True),
                    sa.Column('last_ms', sa.Integer(), nullable=True),
                    sa.Column('runs', sa.Integer(), nullable=False),
                    sa.Column('failures', sa.Integer(), nullable=False),
                    sa.Column('holder', sa.String(length=128), nullable=True),
                    sa.PrimaryKeyConstraint('name'))


def downgrade() -> None:
    # The older release runs the jobs in every web process again; the jobs claim their work in the database,
    # so that stays safe.
    op.drop_table('job_state')
    op.drop_table('scheduler_lease')
