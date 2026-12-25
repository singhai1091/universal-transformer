"""The language each person sees Parley's screens in (users.language).

Roadmap item 57.7: screens in English, French, Thai, Greek, Arabic and Chinese (Simplified and Traditional). One
nullable column; empty means English.

Revision: 0018
Follows:  0017
Created:  2026-12-25
"""
from alembic import op
import sqlalchemy as sa

revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('language', sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'language')
