"""Table review: fewer tables, the indexes the queries use, generated ids on Oracle.

Reviewed every table on 22 Dec 2026 (report: deployment/database/docs/TABLE_REVIEW.md).

- awaited_replies → messages.reply_key and messages.reply_due_at. The reply status and the link to the reply were
  already on the message; the original waiting for a reply is now found by (integration_id, reply_key).
- flow_waits → queue_items (status 'waiting', with needs and due_at). Both hold a message accepted now and processed
  later, its payload encrypted with the data key.
- poller_state + queue_rates → integration_state: one row of runtime state per integration (where its pick-up has
  got to, and its rate-limit slot).
- large_files.errors_ref dropped: never used (the error report is built from the chunks).
- messages: index (integration_id, created_at), how the screens, dashboards and retention read them.
- flow_keys: one index (integration_id, flow_key) instead of three single-column ones.
- Oracle: queue_items, merge_items and flow_keys had an id with no generated value, so no row could be added there.
  They are recreated with an identity column (they are empty on Oracle: inserting failed).

Existing data is copied across. Nothing else changes.

Revision: 0010
Follows:  0009
Created:  2026-12-22
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def _oracle() -> bool:
    return op.get_bind().dialect.name == "oracle"


def _id():
    return sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False) if _oracle() else \
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False)


def _queue_items(name='queue_items'):
    op.create_table(name,
                    _id(),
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
                    sa.Column('needs', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('due_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_queue_items_message_id', name, ['message_id'])
    op.create_index('ix_queue_items_integration_id', name, ['integration_id'])
    op.create_index('ix_queue_items_status', name, ['status'])
    op.create_index('ix_queue_items_enqueued_at', name, ['enqueued_at'])


def _recreate_empty_on_oracle(table: str) -> None:
    """Oracle can't turn a column into an identity column: drop the (necessarily empty) table to create it again."""
    from alembic import context
    if context.is_offline_mode():         # generated SQL for the DBA: the table can't have rows on Oracle (see above)
        op.drop_table(table)
        return
    n = op.get_bind().execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar()
    if n:
        raise RuntimeError(f"{table} has {n} rows but its id has no generated value on Oracle; "
                           "contact support before upgrading")
    op.drop_table(table)


def upgrade() -> None:
    # ---- awaited_replies → messages
    with op.batch_alter_table('messages') as b:
        b.add_column(sa.Column('reply_key', sa.String(length=256), nullable=True))
        b.add_column(sa.Column('reply_due_at', dbtypes.UTCDateTime(), nullable=True))
    latest = "(SELECT MAX(a2.id) FROM awaited_replies a2 WHERE a2.message_id = messages.id)"
    op.execute(f"UPDATE messages SET "
               f"reply_key = (SELECT a.reply_key FROM awaited_replies a WHERE a.id = {latest}), "
               f"reply_due_at = (SELECT a.due_at FROM awaited_replies a WHERE a.id = {latest}) "
               f"WHERE id IN (SELECT message_id FROM awaited_replies)")
    op.create_index('ix_messages_integration_created', 'messages', ['integration_id', 'created_at'])
    op.create_index('ix_messages_integration_reply_key', 'messages', ['integration_id', 'reply_key'])
    op.drop_table('awaited_replies')

    # ---- flow_waits → queue_items (and an identity id on Oracle)
    if _oracle():
        _recreate_empty_on_oracle('queue_items')
        _queue_items()
    else:
        with op.batch_alter_table('queue_items') as b:
            b.add_column(sa.Column('needs', dbtypes.PortableJSON(), nullable=True))
            b.add_column(sa.Column('due_at', dbtypes.UTCDateTime(), nullable=True))
    op.execute("INSERT INTO queue_items (message_id, integration_id, priority, order_key, payload, headers, channel, "
               "created_by, status, enqueued_at, attempts, needs, due_at) "
               "SELECT message_id, integration_id, 5, NULL, payload, headers, channel, created_by, 'waiting', "
               "created_at, 0, needs, due_at FROM flow_waits ORDER BY id")
    op.drop_table('flow_waits')

    # ---- poller_state + queue_rates → integration_state
    op.create_table('integration_state',
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('watermark', sa.Text(), nullable=True),
                    sa.Column('last_run_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('last_ok_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('last_count', sa.Integer(), nullable=False),
                    sa.Column('last_error', sa.Text(), nullable=True),
                    sa.Column('lease_until', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('lease_owner', sa.String(length=64), nullable=True),
                    sa.Column('missed_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('next_slot', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('integration_id'))
    op.execute("INSERT INTO integration_state (integration_id, watermark, last_run_at, last_ok_at, last_count, "
               "last_error, lease_until, lease_owner, missed_at, next_slot) "
               "SELECT p.integration_id, p.watermark, p.last_run_at, p.last_ok_at, p.last_count, p.last_error, "
               "p.lease_until, p.lease_owner, p.missed_at, "
               "(SELECT r.next_slot FROM queue_rates r WHERE r.integration_id = p.integration_id) FROM poller_state p")
    op.execute("INSERT INTO integration_state (integration_id, last_count, next_slot) "
               "SELECT r.integration_id, 0, r.next_slot FROM queue_rates r "
               "WHERE r.integration_id NOT IN (SELECT integration_id FROM poller_state)")
    op.drop_table('poller_state')
    op.drop_table('queue_rates')

    # ---- large_files: a column never used
    with op.batch_alter_table('large_files') as b:
        b.drop_column('errors_ref')

    # ---- flow_keys: the index its lookups use (and an identity id on Oracle)
    if _oracle():
        _recreate_empty_on_oracle('flow_keys')
        op.create_table('flow_keys',
                        _id(),
                        sa.Column('integration_id', sa.String(length=64), nullable=False),
                        sa.Column('flow_key', sa.String(length=256), nullable=False),
                        sa.Column('message_id', sa.String(length=36), nullable=False),
                        sa.Column('done', sa.Boolean(), nullable=False),
                        sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                        sa.PrimaryKeyConstraint('id'))
        op.create_index('ix_flow_keys_message_id', 'flow_keys', ['message_id'])
    else:
        op.drop_index('ix_flow_keys_integration_id', table_name='flow_keys')
        op.drop_index('ix_flow_keys_flow_key', table_name='flow_keys')
        op.drop_index('ix_flow_keys_done', table_name='flow_keys')
    op.create_index('ix_flow_keys_integration_key', 'flow_keys', ['integration_id', 'flow_key'])

    # ---- merge_items: an identity id on Oracle
    if _oracle():
        _recreate_empty_on_oracle('merge_items')
        op.create_table('merge_items',
                        _id(),
                        sa.Column('window_id', sa.String(length=36), nullable=False),
                        sa.Column('message_id', sa.String(length=36), nullable=False),
                        sa.Column('records', sa.Integer(), nullable=False),
                        sa.Column('payload', sa.Text(), nullable=True),
                        sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                        sa.PrimaryKeyConstraint('id'))
        op.create_index('ix_merge_items_window_id', 'merge_items', ['window_id'])
        op.create_index('ix_merge_items_message_id', 'merge_items', ['message_id'])


def downgrade() -> None:
    # integration_state → poller_state + queue_rates
    op.create_table('poller_state',
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('watermark', sa.Text(), nullable=True),
                    sa.Column('last_run_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('last_ok_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('last_count', sa.Integer(), nullable=False),
                    sa.Column('last_error', sa.Text(), nullable=True),
                    sa.Column('lease_until', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('lease_owner', sa.String(length=64), nullable=True),
                    sa.Column('missed_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('integration_id'))
    op.create_table('queue_rates',
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('next_slot', dbtypes.UTCDateTime(), nullable=False),
                    sa.PrimaryKeyConstraint('integration_id'))
    op.execute("INSERT INTO poller_state (integration_id, watermark, last_run_at, last_ok_at, last_count, last_error, "
               "lease_until, lease_owner, missed_at) SELECT integration_id, watermark, last_run_at, last_ok_at, "
               "last_count, last_error, lease_until, lease_owner, missed_at FROM integration_state "
               "WHERE last_run_at IS NOT NULL OR watermark IS NOT NULL OR lease_owner IS NOT NULL")
    op.execute("INSERT INTO queue_rates (integration_id, next_slot) SELECT integration_id, next_slot "
               "FROM integration_state WHERE next_slot IS NOT NULL")
    op.drop_table('integration_state')

    op.drop_index('ix_flow_keys_integration_key', table_name='flow_keys')
    op.create_index('ix_flow_keys_integration_id', 'flow_keys', ['integration_id'])
    op.create_index('ix_flow_keys_flow_key', 'flow_keys', ['flow_key'])
    op.create_index('ix_flow_keys_done', 'flow_keys', ['done'])

    with op.batch_alter_table('large_files') as b:
        b.add_column(sa.Column('errors_ref', sa.Text(), nullable=True))

    # queue_items (status waiting) → flow_waits
    op.create_table('flow_waits',
                    _id(),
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
    for col in ('message_id', 'integration_id', 'due_at', 'created_at'):
        op.create_index(f'ix_flow_waits_{col}', 'flow_waits', [col])
    op.execute("INSERT INTO flow_waits (message_id, integration_id, payload, headers, channel, created_by, needs, "
               "due_at, created_at) SELECT message_id, integration_id, payload, headers, channel, created_by, needs, "
               "due_at, enqueued_at FROM queue_items WHERE status = 'waiting'")
    op.execute("DELETE FROM queue_items WHERE status = 'waiting'")
    with op.batch_alter_table('queue_items') as b:
        b.drop_column('due_at')
        b.drop_column('needs')

    # messages.reply_key / reply_due_at → awaited_replies
    op.create_table('awaited_replies',
                    _id(),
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
    for col in ('message_id', 'integration_id', 'reply_key', 'status', 'due_at'):
        op.create_index(f'ix_awaited_replies_{col}', 'awaited_replies', [col])
    op.execute("INSERT INTO awaited_replies (message_id, integration_id, reply_key, status, reply_status, due_at, "
               "created_at, reply_message_id) SELECT id, integration_id, reply_key, "
               "CASE WHEN reply_status IN ('awaiting', 'pending', 'overdue') THEN 'open' ELSE 'closed' END, "
               "reply_status, reply_due_at, created_at, reply_link_id FROM messages "
               "WHERE reply_key IS NOT NULL AND reply_due_at IS NOT NULL")
    op.drop_index('ix_messages_integration_reply_key', table_name='messages')
    op.drop_index('ix_messages_integration_created', table_name='messages')
    with op.batch_alter_table('messages') as b:
        b.drop_column('reply_due_at')
        b.drop_column('reply_key')
