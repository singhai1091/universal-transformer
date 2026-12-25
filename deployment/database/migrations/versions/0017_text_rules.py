"""Fix rules for restricted character sets (text_rules).

Roadmap item 57.2: when a value can't be sent in the target's character set (a Chinese or Arabic name to SWIFT
MT), the operator's confirmed spelling is kept as a rule and used next time. The original value and the spelling
are encrypted with the data key; the original is found by a keyed hash. One new table.

Revision: 0017
Follows:  0016
Created:  2026-12-25
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable date-time types

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def _id():
    if op.get_bind().dialect.name == "oracle":           # Oracle has no autoincrement: a generated identity
        return sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False)
    return sa.Column('id', sa.Integer(), autoincrement=True, nullable=False)


def upgrade() -> None:
    op.create_table('text_rules',
                    _id(),
                    sa.Column('scope', sa.String(length=64), nullable=False),
                    sa.Column('profile', sa.String(length=32), nullable=True),
                    sa.Column('original_hash', sa.String(length=64), nullable=False),
                    sa.Column('original', sa.Text(), nullable=False),
                    sa.Column('replacement', sa.Text(), nullable=False),
                    sa.Column('active', sa.Boolean(), nullable=False),
                    sa.Column('used_count', sa.Integer(), nullable=False),
                    sa.Column('last_used_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('created_by', sa.String(length=128), nullable=True),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('updated_by', sa.String(length=128), nullable=True),
                    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('id'),
                    sa.UniqueConstraint('scope', 'original_hash', name='uq_text_rules_scope_hash'))
    op.create_index('ix_text_rules_scope', 'text_rules', ['scope'])
    op.create_index('ix_text_rules_original_hash', 'text_rules', ['original_hash'])


def downgrade() -> None:
    op.drop_index('ix_text_rules_original_hash', table_name='text_rules')
    op.drop_index('ix_text_rules_scope', table_name='text_rules')
    op.drop_table('text_rules')
