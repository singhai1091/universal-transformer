"""Merge many messages into one output (merge_windows, merge_items).

Roadmap item 18: an integration with merge.enabled maps each message as usual and keeps its records in an open
merge window; when the window closes, one output is built and delivered. Each window has a row in merge_windows
(open_key is the integration id while open, so there is one open window per integration) and each message's
records a row in merge_items (encrypted, cleared once the output is built). Nothing else changes.

Revision: 0007
Follows:  0006
Created:  2026-12-19
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('merge_windows',
                    sa.Column('id', sa.String(length=36), nullable=False),
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('open_key', sa.String(length=64), nullable=True),
                    sa.Column('config_text', sa.Text(), nullable=False),
                    sa.Column('config_hash', sa.String(length=64), nullable=False),
                    sa.Column('status', sa.String(length=16), nullable=False),
                    sa.Column('opened_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('closes_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('last_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('closed_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('close_reason', sa.String(length=64), nullable=True),
                    sa.Column('count', sa.Integer(), nullable=False),
                    sa.Column('records', sa.Integer(), nullable=False),
                    sa.Column('bytes', sa.BigInteger(), nullable=False),
                    sa.Column('output_message_id', sa.String(length=36), nullable=True),
                    sa.Column('error', sa.Text(), nullable=True),
                    sa.Column('closed_by', sa.String(length=128), nullable=True),
                    sa.PrimaryKeyConstraint('id'),
                    *([] if op.get_bind().dialect.name == "mssql" else [sa.UniqueConstraint('open_key')]))
    if op.get_bind().dialect.name == "mssql":   # SQL Server allows one NULL in a unique constraint: filter them out
        op.create_index('ux_merge_windows_open_key', 'merge_windows', ['open_key'], unique=True,
                        mssql_where=sa.text('open_key IS NOT NULL'))
    op.create_index('ix_merge_windows_integration_id', 'merge_windows', ['integration_id'])
    op.create_index('ix_merge_windows_status', 'merge_windows', ['status'])
    op.create_index('ix_merge_windows_opened_at', 'merge_windows', ['opened_at'])
    op.create_table('merge_items',
                    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
                    sa.Column('window_id', sa.String(length=36), nullable=False),
                    sa.Column('message_id', sa.String(length=36), nullable=False),
                    sa.Column('records', sa.Integer(), nullable=False),
                    sa.Column('payload', sa.Text(), nullable=True),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_merge_items_window_id', 'merge_items', ['window_id'])
    op.create_index('ix_merge_items_message_id', 'merge_items', ['message_id'])


def downgrade() -> None:
    op.drop_table('merge_items')
    op.drop_table('merge_windows')
