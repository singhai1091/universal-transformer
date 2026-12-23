"""Agent tokens for the MCP server (user_sessions.kind, name, scope, last_used_at).

Roadmap item 52: an AI agent connects to Parley's MCP server with a token its user creates. The token is a
long-lived session of kind 'agent', usable only at /mcp, with a name, a scope (read, or read and propose changes)
and when it was last used. Four nullable columns; existing sessions are browser sessions (kind 'web').

Revision: 0015
Follows:  0014
Created:  2026-12-23
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable date-time type

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('user_sessions', sa.Column('kind', sa.String(length=16), nullable=True))
    op.add_column('user_sessions', sa.Column('name', sa.String(length=80), nullable=True))
    op.add_column('user_sessions', sa.Column('scope', sa.String(length=16), nullable=True))
    op.add_column('user_sessions', sa.Column('last_used_at', dbtypes.UTCDateTime(), nullable=True))


def downgrade() -> None:
    op.execute("DELETE FROM user_sessions WHERE kind = 'agent'")
    for c in ('last_used_at', 'scope', 'name', 'kind'):
        op.drop_column('user_sessions', c)
