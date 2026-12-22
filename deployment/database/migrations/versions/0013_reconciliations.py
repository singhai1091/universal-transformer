"""Reconciliation of two systems (reconciliations, reconciliation_runs).

Roadmap item 50: a reconciliation compares the records of two systems (database, API, Parley's own messages or
an uploaded file), matched by key and compared field by field with tolerances; each run keeps its counts and the
differences found, with the decision and the fix sent for each. Nothing else changes.

Revision: 0013
Follows:  0012
Created:  2026-12-23
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def _id():
    if op.get_bind().dialect.name == "oracle":           # Oracle has no autoincrement: a generated identity
        return sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False)
    return sa.Column('id', sa.Integer(), autoincrement=True, nullable=False)


def upgrade() -> None:
    op.create_table('reconciliations',
                    _id(),
                    sa.Column('name', sa.String(length=120), nullable=False),
                    sa.Column('content', sa.Text(), nullable=False),
                    sa.Column('enabled', sa.Boolean(), nullable=False),
                    sa.Column('created_by', sa.String(length=128), nullable=True),
                    sa.Column('updated_by', sa.String(length=128), nullable=True),
                    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('last_run_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_table('reconciliation_runs',
                    _id(),
                    sa.Column('recon_id', sa.Integer(), nullable=False),
                    sa.Column('trigger', sa.String(length=16), nullable=False),
                    sa.Column('status', sa.String(length=16), nullable=False),
                    sa.Column('started_by', sa.String(length=128), nullable=True),
                    sa.Column('started_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('finished_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('summary', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('differences', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('error', sa.Text(), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_reconciliation_runs_recon_id', 'reconciliation_runs', ['recon_id'])


def downgrade() -> None:
    op.drop_index('ix_reconciliation_runs_recon_id', table_name='reconciliation_runs')
    op.drop_table('reconciliation_runs')
    op.drop_table('reconciliations')
