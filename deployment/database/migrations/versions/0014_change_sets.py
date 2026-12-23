"""One change across many integrations (change_requests.change_set).

Roadmap item 51: a change set (rename a field, a base URL, a secret name across many integrations) is one change
request per integration, linked by the set's number and approved together. One nullable column with an index;
nothing else changes.

Revision: 0014
Follows:  0013
Created:  2026-12-23
"""
from alembic import op
import sqlalchemy as sa

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('change_requests', sa.Column('change_set', sa.Integer(), nullable=True))
    op.create_index('ix_change_requests_change_set', 'change_requests', ['change_set'])


def downgrade() -> None:
    op.drop_index('ix_change_requests_change_set', table_name='change_requests')
    op.drop_column('change_requests', 'change_set')
