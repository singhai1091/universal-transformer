"""The partner's API definition per integration (api_definitions).

Roadmap item 39: an integration that calls or polls an API can name the partner's OpenAPI or WSDL definition. The
version it was built on (baseline) and the one last fetched or uploaded (latest) are kept, so a change in the
published definition is found before any message fails. Nothing else changes.

Revision: 0011
Follows:  0010
Created:  2026-12-23
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('api_definitions',
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('role', sa.String(length=16), nullable=False),
                    sa.Column('content', sa.Text(), nullable=False),
                    sa.Column('sha256', sa.String(length=64), nullable=False),
                    sa.Column('kind', sa.String(length=16), nullable=False),
                    sa.Column('source', sa.String(length=16), nullable=False),
                    sa.Column('fetched_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('fetched_by', sa.String(length=128), nullable=True),
                    sa.PrimaryKeyConstraint('integration_id', 'role'))


def downgrade() -> None:
    op.drop_table('api_definitions')
