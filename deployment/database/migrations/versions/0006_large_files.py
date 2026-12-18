"""Very large files, chunk by chunk (large_files, large_file_chunks).

Roadmap item 20: an integration with large_file.enabled reads big files record by record in chunks. Each file
has a row in large_files (status, counts, totals, the configuration pinned at registration) and each processed
chunk a row in large_file_chunks (its place in the file and its stored output), so a stopped or failed file
resumes from the last good chunk. Nothing else changes.

Revision: 0006
Follows:  0005
Created:  2026-12-18
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('large_files',
                    sa.Column('id', sa.String(length=36), nullable=False),
                    sa.Column('integration_id', sa.String(length=64), nullable=False),
                    sa.Column('message_id', sa.String(length=36), nullable=True),
                    sa.Column('config_text', sa.Text(), nullable=False),
                    sa.Column('source_kind', sa.String(length=16), nullable=False),
                    sa.Column('source_ref', sa.Text(), nullable=False),
                    sa.Column('name', sa.String(length=255), nullable=False),
                    sa.Column('size', sa.BigInteger(), nullable=True),
                    sa.Column('sha256', sa.String(length=64), nullable=True),
                    sa.Column('status', sa.String(length=24), nullable=False),
                    sa.Column('duplicate_of', sa.String(length=36), nullable=True),
                    sa.Column('chunks_done', sa.Integer(), nullable=False),
                    sa.Column('chunks_delivered', sa.Integer(), nullable=False),
                    sa.Column('bytes_done', sa.BigInteger(), nullable=False),
                    sa.Column('records_in', sa.BigInteger(), nullable=False),
                    sa.Column('records_ok', sa.BigInteger(), nullable=False),
                    sa.Column('records_bad', sa.BigInteger(), nullable=False),
                    sa.Column('totals', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('error', sa.Text(), nullable=True),
                    sa.Column('output_ref', sa.Text(), nullable=True),
                    sa.Column('errors_ref', sa.Text(), nullable=True),
                    sa.Column('claimed_by', sa.String(length=128), nullable=True),
                    sa.Column('claimed_until', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('retry_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('created_by', sa.String(length=128), nullable=True),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.Column('started_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.Column('finished_at', dbtypes.UTCDateTime(), nullable=True),
                    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_large_files_integration_id', 'large_files', ['integration_id'], unique=False)
    op.create_index('ix_large_files_message_id', 'large_files', ['message_id'], unique=False)
    op.create_index('ix_large_files_sha256', 'large_files', ['sha256'], unique=False)
    op.create_index('ix_large_files_status', 'large_files', ['status'], unique=False)
    op.create_index('ix_large_files_created_at', 'large_files', ['created_at'], unique=False)
    op.create_table('large_file_chunks',
                    sa.Column('file_id', sa.String(length=36), nullable=False),
                    sa.Column('seq', sa.Integer(), nullable=False),
                    sa.Column('start_offset', sa.BigInteger(), nullable=False),
                    sa.Column('end_offset', sa.BigInteger(), nullable=False),
                    sa.Column('first_line', sa.BigInteger(), nullable=False),
                    sa.Column('records', sa.Integer(), nullable=False),
                    sa.Column('ok', sa.Integer(), nullable=False),
                    sa.Column('bad', sa.Integer(), nullable=False),
                    sa.Column('totals', dbtypes.PortableJSON(), nullable=True),
                    sa.Column('output_ref', sa.Text(), nullable=True),
                    sa.Column('output_sha256', sa.String(length=64), nullable=True),
                    sa.Column('delivered', sa.Boolean(), nullable=False),
                    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
                    sa.PrimaryKeyConstraint('file_id', 'seq'))


def downgrade() -> None:
    # Files still being processed are lost with the tables: let them finish first (GET /api/v1/large-files).
    op.drop_table('large_file_chunks')
    for ix in ('created_at', 'status', 'sha256', 'message_id', 'integration_id'):
        op.drop_index(f'ix_large_files_{ix}', table_name='large_files')
    op.drop_table('large_files')
