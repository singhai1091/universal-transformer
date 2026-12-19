"""Waiting for a reply, and scheduled pick-ups (awaited_replies; messages.reply_status, messages.reply_link_id;
poller_state.missed_at).

Roadmap item 18: a message from an integration with expect_reply is remembered in awaited_replies by the key its
reply will quote; a reply arriving on an integration with reply_for is linked to it, and the original shows
accepted, rejected, pending or overdue. Polled sources with a schedule record a run that no instance made in time.
Nothing else changes.

Revision: 0008
Follows:  0007
Created:  2026-12-20
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('awaited_replies',
                    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
                    sa.Column('message_id', sa.String(length=36), nullable=False),
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('reply_key', sa.String(length=256), nullable=False),
                    sa.Column('status', sa.String(length=16), nullable=False),
                    sa.Column('reply_status', sa.String(length=16), nullable=False),
                    sa.Column('due_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('replied_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('reply_message_id', sa.String(length=36), nullable=True),
                    sa.Column('reply_value', sa.String(length=64), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_awaited_replies_message_id', 'awaited_replies', ['message_id'])
    op.create_index('ix_awaited_replies_integration_id', 'awaited_replies', ['integration_id'])
    op.create_index('ix_awaited_replies_reply_key', 'awaited_replies', ['reply_key'])
    op.create_index('ix_awaited_replies_status', 'awaited_replies', ['status'])
    op.create_index('ix_awaited_replies_due_at', 'awaited_replies', ['due_at'])
    with op.batch_alter_table('messages') as b:
        b.add_column(sa.Column('reply_status', sa.String(length=16), nullable=True))
        b.add_column(sa.Column('reply_link_id', sa.String(length=36), nullable=True))
        b.create_index('ix_messages_reply_status', ['reply_status'])
    with op.batch_alter_table('poller_state') as b:
        b.add_column(sa.Column('missed_at', dbtypes.UTCDateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('poller_state') as b:
        b.drop_column('missed_at')
    with op.batch_alter_table('messages') as b:
        b.drop_index('ix_messages_reply_status')
        b.drop_column('reply_link_id')
        b.drop_column('reply_status')
    op.drop_table('awaited_replies')
