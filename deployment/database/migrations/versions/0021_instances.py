"""Running instances, for the licence (instances).

Roadmap item 11: Parley runs only with a valid licence, and the licence says how many servers (instances) may run it.
Each Parley process records itself every 30 seconds so Admin › Licence can show the servers in use. One new table;
the uploaded licence itself is kept in app_settings.

Revision: 0021
Follows:  0020
Created:  2026-12-26
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable date-time type

revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('instances',
                    sa.Column('id', sa.String(length=160), nullable=False),
                    sa.Column('host', sa.String(length=128), nullable=False),
                    sa.Column('version', sa.String(length=32), nullable=True),
                    sa.Column('started_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('seen_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_instances_seen_at', 'instances', ['seen_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_instances_seen_at', table_name='instances')
    op.drop_table('instances')
