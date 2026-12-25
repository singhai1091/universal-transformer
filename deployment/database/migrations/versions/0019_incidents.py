"""Incidents (incidents).

Roadmap item 58: every problem Parley finds is logged as an incident with its own number (INC000001): where it
happened, why, the likely fix, its history, and the same incident in Jira, ServiceNow or a webhook when the customer
chooses. One new table.

Revision: 0019
Follows:  0018
Created:  2026-12-25
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable date-time and JSON types

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def _id():
    if op.get_bind().dialect.name == "oracle":           # Oracle has no autoincrement: a generated identity
        return sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False)
    return sa.Column('id', sa.Integer(), autoincrement=True, nullable=False)


def upgrade() -> None:
    op.create_table('incidents',
                    _id(),
                    sa.Column('number', sa.String(length=16), nullable=True),
                    sa.Column('kind', sa.String(length=24), nullable=False),
                    sa.Column('source_key', sa.String(length=200), nullable=False),
                    sa.Column('severity', sa.String(length=8), nullable=False),
                    sa.Column('status', sa.String(length=16), nullable=False),
                    sa.Column('title', sa.String(length=300), nullable=False),
                    sa.Column('detail', sa.Text(), nullable=True),
                    sa.Column('cause', sa.Text(), nullable=True),
                    sa.Column('fix', sa.Text(), nullable=True),
                    sa.Column('link', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('actions', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('integration_id', sa.String(length=64), nullable=True),
                    sa.Column('occurrences', sa.Integer(), nullable=False),
                    sa.Column('first_seen', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('last_seen', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('assignee', sa.String(length=128), nullable=True),
                    sa.Column('resolved_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('resolved_by', sa.String(length=128), nullable=True),
                    sa.Column('resolution', sa.Text(), nullable=True),
                    sa.Column('history', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('external', dbtypes.PortableJSON(), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_incidents_number', 'incidents', ['number'])   # INC + the id: unique by construction
    op.create_index('ix_incidents_kind', 'incidents', ['kind'])
    op.create_index('ix_incidents_source_key', 'incidents', ['source_key'])
    op.create_index('ix_incidents_status', 'incidents', ['status'])
    op.create_index('ix_incidents_integration_id', 'incidents', ['integration_id'])
    op.create_index('ix_incidents_created_at', 'incidents', ['created_at'])


def downgrade() -> None:
    for ix in ('created_at', 'integration_id', 'status', 'source_key', 'kind', 'number'):
        op.drop_index(f'ix_incidents_{ix}', table_name='incidents')
    op.drop_table('incidents')
