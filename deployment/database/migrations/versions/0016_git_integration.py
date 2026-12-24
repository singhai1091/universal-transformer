"""Git integration (git_pull_requests; change_requests.git_pr; integration_versions.git_commit).

Roadmap item 26: integrations are kept in the customer's Git repository and every change is a pull request. One
row per pull request Parley follows (its state, head commit, what Parley last posted on it and the problems it
found); the change requests a pull request carries point to it by its number; an approved version records the
commit it came from. One new table and two nullable columns.

Revision: 0016
Follows:  0015
Created:  2026-12-24
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable date-time and JSON types

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def _id():
    if op.get_bind().dialect.name == "oracle":           # Oracle has no autoincrement: a generated identity
        return sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False)
    return sa.Column('id', sa.Integer(), autoincrement=True, nullable=False)


def upgrade() -> None:
    op.create_table('git_pull_requests',
                    _id(),
                    sa.Column('pr', sa.String(length=32), nullable=False),
                    sa.Column('url', sa.String(length=512), nullable=True),
                    sa.Column('title', sa.String(length=300), nullable=True),
                    sa.Column('state', sa.String(length=16), nullable=False),
                    sa.Column('origin', sa.String(length=16), nullable=False),
                    sa.Column('source', sa.String(length=255), nullable=True),
                    sa.Column('target', sa.String(length=255), nullable=True),
                    sa.Column('author', sa.String(length=128), nullable=True),
                    sa.Column('head_sha', sa.String(length=64), nullable=True),
                    sa.Column('merge_sha', sa.String(length=64), nullable=True),
                    sa.Column('posted', sa.String(length=64), nullable=True),
                    sa.Column('problems', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_git_pull_requests_pr', 'git_pull_requests', ['pr'], unique=True)
    op.create_index('ix_git_pull_requests_state', 'git_pull_requests', ['state'])
    op.add_column('change_requests', sa.Column('git_pr', sa.String(length=32), nullable=True))
    op.create_index('ix_change_requests_git_pr', 'change_requests', ['git_pr'])
    op.add_column('integration_versions', sa.Column('git_commit', sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column('integration_versions', 'git_commit')
    op.drop_index('ix_change_requests_git_pr', table_name='change_requests')
    op.drop_column('change_requests', 'git_pr')
    op.drop_index('ix_git_pull_requests_state', table_name='git_pull_requests')
    op.drop_index('ix_git_pull_requests_pr', table_name='git_pull_requests')
    op.drop_table('git_pull_requests')
