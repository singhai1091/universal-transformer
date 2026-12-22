"""Named locks for Oracle (app_locks).

Oracle has no advisory locks like PostgreSQL. Parley locks a row of this table with SELECT ... FOR UPDATE
instead, for the audit chain and for duplicate checks (64 shared rows). The rows are added here so no
process has to insert them at run time. Unused on PostgreSQL and SQLite, but created everywhere so the
schema is the same on every database.

Revision: 0002
Follows:  0001
Created:  2026-12-12
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    locks = op.create_table('app_locks',
                            sa.Column('name', sa.String(length=64), nullable=False),
                            sa.PrimaryKeyConstraint('name'))
    names = ["audit-chain"] + [f"key-{i}" for i in range(64)]
    if op.get_bind().dialect.name == "mssql":   # Alembic's bulk insert adds SET IDENTITY_INSERT, which this table
        op.execute("INSERT INTO app_locks (name) VALUES " +          # (no identity column) refuses
                   ", ".join(f"('{n}')" for n in names))
    else:
        op.bulk_insert(locks, [{"name": n} for n in names])


def downgrade() -> None:
    op.drop_table('app_locks')
