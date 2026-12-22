"""Replays (replay_jobs).

Roadmap item 34: stored messages from a source system in a date range are run again through one or more target
integrations (for example a new system that replaces an old one), in the background, batch by batch. One row per
replay with its choices, progress and where it got to; the replayed messages are ordinary messages linked to their
originals. Nothing else changes.

Revision: 0012
Follows:  0011
Created:  2026-12-23
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def _id():
    if op.get_bind().dialect.name == "oracle":           # Oracle has no autoincrement: a generated identity
        return sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False)
    return sa.Column('id', sa.Integer(), autoincrement=True, nullable=False)


def upgrade() -> None:
    op.create_table('replay_jobs',
                    _id(),
                    sa.Column('mode', sa.String(length=16), nullable=False),
                    sa.Column('source_system', sa.String(length=200), nullable=True),
                    sa.Column('sources', dbtypes.PortableJSON(), nullable=False),
                    sa.Column('targets', dbtypes.PortableJSON(), nullable=False),
                    sa.Column('date_from', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('date_to', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('statuses', dbtypes.PortableJSON(), nullable=False),
                    sa.Column('batch_size', sa.Integer(), nullable=False),
                    sa.Column('rate_per_second', sa.Float(), nullable=True),
                    sa.Column('status', sa.String(length=16), nullable=False),
                    sa.Column('total', sa.Integer(), nullable=False),
                    sa.Column('processed', sa.Integer(), nullable=False),
                    sa.Column('sent', sa.Integer(), nullable=False),
                    sa.Column('failed', sa.Integer(), nullable=False),
                    sa.Column('skipped', sa.Integer(), nullable=False),
                    sa.Column('no_payload', sa.Integer(), nullable=False),
                    sa.Column('cursor_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('cursor_id', sa.String(length=36), nullable=True),
                    sa.Column('summary', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('note', sa.Text(), nullable=True),
                    sa.Column('created_by', sa.String(length=128), nullable=True),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('started_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('finished_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_replay_jobs_status', 'replay_jobs', ['status'])


def downgrade() -> None:
    op.drop_index('ix_replay_jobs_status', table_name='replay_jobs')
    op.drop_table('replay_jobs')
