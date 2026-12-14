"""Integration configurations and their side files (XSLT) in the database (config_files).

Roadmap item 48.1: the database becomes the source of truth for what each instance runs, so any number of
instances can run without shared storage. Each instance keeps a private copy on local disk and refreshes it
when `generation` moves on. On the first start after this upgrade, Parley fills the table from the
integrations folder and from the approved versions; nothing else changes.

Revision: 0003
Follows:  0002
Created:  2026-12-14
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('config_files',
                    sa.Column('path', sa.String(length=255), nullable=False),
                    sa.Column('kind', sa.String(length=16), nullable=False),
                    sa.Column('integration_id', sa.String(length=128), nullable=True),
                    sa.Column('content', sa.Text(), nullable=False),
                    sa.Column('sha', sa.String(length=64), nullable=False),
                    sa.Column('generation', sa.Integer(), nullable=False),
                    sa.Column('deleted', sa.Boolean(), nullable=False),
                    sa.Column('source', sa.String(length=32), nullable=True),
                    sa.Column('updated_by', sa.String(length=128), nullable=True),
                    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.PrimaryKeyConstraint('path'))
    op.create_index('ix_config_files_generation', 'config_files', ['generation'], unique=False)
    op.create_index('ix_config_files_integration_id', 'config_files', ['integration_id'], unique=False)


def downgrade() -> None:
    # Going back to 0002 drops the table; the integrations folder and the approved versions still hold the
    # configurations, so set UT_CONFIG_STORE=files on the older release.
    op.drop_index('ix_config_files_integration_id', table_name='config_files')
    op.drop_index('ix_config_files_generation', table_name='config_files')
    op.drop_table('config_files')
