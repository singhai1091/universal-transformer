"""Message queue: accept now, process from the queue (queue_items, queue_rates).

Roadmap item 48 (absorb peaks): an integration with queue.enabled answers the caller at once and its messages are
processed by every instance from queue_items, by priority, at most rate_per_second to its target (queue_rates),
and in order per key. Payloads in the queue are encrypted and deleted once processed. Nothing else changes.

Revision: 0005
Follows:  0004
Created:  2026-12-18
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('queue_items',
                    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
                    sa.Column('message_id', sa.String(length=36), nullable=False),
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('priority', sa.Integer(), nullable=False),
                    sa.Column('order_key', sa.String(length=256), nullable=True),
                    sa.Column('payload', sa.Text(), nullable=False),
                    sa.Column('headers', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('channel', sa.String(length=16), nullable=False),
                    sa.Column('created_by', sa.String(length=128), nullable=True),
                    sa.Column('status', sa.String(length=16), nullable=False),
                    sa.Column('enqueued_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('attempts', sa.Integer(), nullable=False),
                    sa.Column('claimed_by', sa.String(length=128), nullable=True),
                    sa.Column('claimed_until', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_queue_items_message_id', 'queue_items', ['message_id'], unique=False)
    op.create_index('ix_queue_items_integration_id', 'queue_items', ['integration_id'], unique=False)
    op.create_index('ix_queue_items_status', 'queue_items', ['status'], unique=False)
    op.create_index('ix_queue_items_enqueued_at', 'queue_items', ['enqueued_at'], unique=False)
    op.create_table('queue_rates',
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('next_slot', dbtypes.UTCDateTime(), nullable=False),
                    sa.PrimaryKeyConstraint('integration_id'))


def downgrade() -> None:
    # Messages still waiting in the queue are lost with the table: let the queue empty first
    # (GET /api/v1/queue shows 0 waiting), or set queue.enabled false and wait.
    op.drop_table('queue_rates')
    op.drop_index('ix_queue_items_enqueued_at', table_name='queue_items')
    op.drop_index('ix_queue_items_status', table_name='queue_items')
    op.drop_index('ix_queue_items_integration_id', table_name='queue_items')
    op.drop_index('ix_queue_items_message_id', table_name='queue_items')
    op.drop_table('queue_items')
