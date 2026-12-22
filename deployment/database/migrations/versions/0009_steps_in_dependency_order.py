"""Steps in dependency order (flow_keys, flow_waits).

Roadmap item 18: an integration with depends_on waits, message by message, until the records it refers to have been
delivered by the integration that goes first. flow_keys notes the records each message of such an integration
carried; flow_waits keeps a waiting message (payload encrypted with the data key) until it is released or its
deadline passes. Nothing else changes.

Revision: 0009
Follows:  0008
Created:  2026-12-22
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('flow_keys',
                    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('flow_key', sa.String(length=256), nullable=False),
                    sa.Column('message_id', sa.String(length=36), nullable=False),
                    sa.Column('done', sa.Boolean(), nullable=False),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_flow_keys_integration_id', 'flow_keys', ['integration_id'])
    op.create_index('ix_flow_keys_flow_key', 'flow_keys', ['flow_key'])
    op.create_index('ix_flow_keys_message_id', 'flow_keys', ['message_id'])
    op.create_index('ix_flow_keys_done', 'flow_keys', ['done'])
    op.create_table('flow_waits',
                    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
                    sa.Column('message_id', sa.String(length=36), nullable=False),
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('payload', sa.Text(), nullable=False),
                    sa.Column('headers', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('channel', sa.String(length=16), nullable=False),
                    sa.Column('created_by', sa.String(length=128), nullable=True),
                    sa.Column('needs', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('due_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('checked_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_flow_waits_message_id', 'flow_waits', ['message_id'])
    op.create_index('ix_flow_waits_integration_id', 'flow_waits', ['integration_id'])
    op.create_index('ix_flow_waits_due_at', 'flow_waits', ['due_at'])
    op.create_index('ix_flow_waits_created_at', 'flow_waits', ['created_at'])


def downgrade() -> None:
    op.drop_table('flow_waits')
    op.drop_table('flow_keys')
