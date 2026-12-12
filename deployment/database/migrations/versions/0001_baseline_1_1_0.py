"""Baseline: every table of Parley 1.1.0.

An existing installation that was set up before database upgrades existed is recognised and marked as
being at this revision (nothing is recreated). New installations get these tables.

Revision: 0001
Follows:  
Created:  2026-12-12 11:56:52.051495
"""
from alembic import op
import sqlalchemy as sa
from app import dbtypes  # noqa: F401  portable JSON and date-time types (PostgreSQL, Oracle 19c+, SQLite)

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('alert_rules',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=True),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('threshold', sa.Float(), nullable=False),
    sa.Column('window_minutes', sa.Integer(), nullable=False),
    sa.Column('min_messages', sa.Integer(), nullable=True),
    sa.Column('cooldown_minutes', sa.Integer(), nullable=False),
    sa.Column('channels', dbtypes.PortableJSON(), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('created_by', sa.String(length=128), nullable=True),
    sa.Column('last_fired_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('last_message', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('app_settings',
    sa.Column('key', sa.String(length=64), nullable=False),
    sa.Column('value', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('key')
    )
    op.create_table('audit_events',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('actor', sa.String(length=128), nullable=False),
    sa.Column('action', sa.String(length=64), nullable=False),
    sa.Column('target', sa.String(length=256), nullable=True),
    sa.Column('detail', dbtypes.PortableJSON(), nullable=True),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('prev_hash', sa.String(length=64), nullable=False),
    sa.Column('hash', sa.String(length=64), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_audit_events_action', 'audit_events', ['action'], unique=False)
    op.create_index('ix_audit_events_actor', 'audit_events', ['actor'], unique=False)
    op.create_index('ix_audit_events_at', 'audit_events', ['at'], unique=False)
    op.create_index('ix_audit_events_target', 'audit_events', ['target'], unique=False)
    op.create_table('business_metrics',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('message_id', sa.String(length=36), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('tenant', sa.String(length=64), nullable=True),
    sa.Column('kind', sa.String(length=40), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=True),
    sa.Column('count', sa.Integer(), nullable=False),
    sa.Column('amount', sa.Numeric(precision=24, scale=6), nullable=True),
    sa.Column('at', dbtypes.UTCDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_business_metrics_at', 'business_metrics', ['at'], unique=False)
    op.create_index('ix_business_metrics_integration_id', 'business_metrics', ['integration_id'], unique=False)
    op.create_index('ix_business_metrics_kind', 'business_metrics', ['kind'], unique=False)
    op.create_index('ix_business_metrics_message_id', 'business_metrics', ['message_id'], unique=False)
    op.create_table('change_requests',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('action', sa.String(length=16), nullable=False),
    sa.Column('content', sa.Text(), nullable=True),
    sa.Column('base_content', sa.Text(), nullable=True),
    sa.Column('base_hash', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('maker', sa.String(length=128), nullable=False),
    sa.Column('maker_comment', sa.Text(), nullable=True),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('checker', sa.String(length=128), nullable=True),
    sa.Column('checker_comment', sa.Text(), nullable=True),
    sa.Column('decided_at', dbtypes.UTCDateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_change_requests_created_at', 'change_requests', ['created_at'], unique=False)
    op.create_index('ix_change_requests_integration_id', 'change_requests', ['integration_id'], unique=False)
    op.create_index('ix_change_requests_status', 'change_requests', ['status'], unique=False)
    op.create_table('compliance_runs',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('trigger', sa.String(length=16), nullable=False),
    sa.Column('started_by', sa.String(length=128), nullable=True),
    sa.Column('at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('summary', dbtypes.PortableJSON(), nullable=True),
    sa.Column('results', dbtypes.PortableJSON(), nullable=True),
    sa.Column('alerted', dbtypes.PortableJSON(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_compliance_runs_at', 'compliance_runs', ['at'], unique=False)
    op.create_table('drift_findings',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('path', sa.String(length=400), nullable=False),
    sa.Column('baseline_rate', sa.Float(), nullable=False),
    sa.Column('recent_rate', sa.Float(), nullable=False),
    sa.Column('detail', dbtypes.PortableJSON(), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('first_seen', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('last_seen', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('decided_by', sa.String(length=128), nullable=True),
    sa.Column('decided_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_drift_findings_integration_id', 'drift_findings', ['integration_id'], unique=False)
    op.create_index('ix_drift_findings_status', 'drift_findings', ['status'], unique=False)
    op.create_table('format_changes',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('entry_id', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=10), nullable=False),
    sa.Column('payload', dbtypes.PortableJSON(), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('requested_by', sa.String(length=128), nullable=False),
    sa.Column('requested_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('decided_by', sa.String(length=128), nullable=True),
    sa.Column('decided_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('decision_comment', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_format_changes_entry_id', 'format_changes', ['entry_id'], unique=False)
    op.create_index('ix_format_changes_status', 'format_changes', ['status'], unique=False)
    op.create_table('format_comparisons',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('entry_id', sa.Integer(), nullable=False),
    sa.Column('direction', sa.String(length=24), nullable=False),
    sa.Column('user_source_name', sa.String(length=255), nullable=False),
    sa.Column('user_format', sa.String(length=8), nullable=True),
    sa.Column('user_options', dbtypes.PortableJSON(), nullable=True),
    sa.Column('user_sample', sa.Text(), nullable=True),
    sa.Column('report', dbtypes.PortableJSON(), nullable=False),
    sa.Column('created_by', sa.String(length=128), nullable=False),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=True),
    sa.Column('spec_id', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_format_comparisons_entry_id', 'format_comparisons', ['entry_id'], unique=False)
    op.create_table('format_entries',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('key', sa.String(length=200), nullable=False),
    sa.Column('family', sa.String(length=160), nullable=False),
    sa.Column('standard', sa.String(length=120), nullable=False),
    sa.Column('message_type', sa.String(length=120), nullable=False),
    sa.Column('version', sa.String(length=60), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('definition_type', sa.String(length=20), nullable=False),
    sa.Column('format', sa.String(length=8), nullable=True),
    sa.Column('options', dbtypes.PortableJSON(), nullable=True),
    sa.Column('root_element', sa.String(length=200), nullable=True),
    sa.Column('source_name', sa.String(length=255), nullable=True),
    sa.Column('source_content', sa.Text(), nullable=True),
    sa.Column('source_encoding', sa.String(length=10), nullable=False),
    sa.Column('content_sha', sa.String(length=64), nullable=False),
    sa.Column('fields', dbtypes.PortableJSON(), nullable=False),
    sa.Column('field_count', sa.Integer(), nullable=False),
    sa.Column('is_demo', sa.Boolean(), nullable=False),
    sa.Column('uploaded_by', sa.String(length=128), nullable=False),
    sa.Column('uploaded_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('approved_by', sa.String(length=128), nullable=True),
    sa.Column('approved_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('retired_by', sa.String(length=128), nullable=True),
    sa.Column('retired_at', dbtypes.UTCDateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_format_entries_family', 'format_entries', ['family'], unique=False)
    op.create_index('ix_format_entries_key', 'format_entries', ['key'], unique=False)
    op.create_index('ix_format_entries_status', 'format_entries', ['status'], unique=False)
    op.create_table('glossary_terms',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('term', sa.String(length=160), nullable=False),
    sa.Column('definition', sa.Text(), nullable=True),
    sa.Column('owner', sa.String(length=160), nullable=True),
    sa.Column('fields', dbtypes.PortableJSON(), nullable=False),
    sa.Column('created_by', sa.String(length=128), nullable=True),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('updated_by', sa.String(length=128), nullable=True),
    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_glossary_terms_term', 'glossary_terms', ['term'], unique=True)
    op.create_table('integration_versions',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('action', sa.String(length=16), nullable=False),
    sa.Column('changed_by', sa.String(length=128), nullable=True),
    sa.Column('changed_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('approved_by', sa.String(length=128), nullable=True),
    sa.Column('change_id', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_integration_versions_integration_id', 'integration_versions', ['integration_id'], unique=False)
    op.create_table('mapping_memory',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('src_key', sa.String(length=256), nullable=False),
    sa.Column('tgt_key', sa.String(length=256), nullable=False),
    sa.Column('src_path', sa.String(length=512), nullable=False),
    sa.Column('tgt_path', sa.String(length=512), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('uses', sa.Integer(), nullable=False),
    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_mapping_memory_src_key', 'mapping_memory', ['src_key'], unique=False)
    op.create_index('ix_mapping_memory_tgt_key', 'mapping_memory', ['tgt_key'], unique=False)
    op.create_table('match_jobs',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('config', dbtypes.PortableJSON(), nullable=False),
    sa.Column('left_name', sa.String(length=255), nullable=False),
    sa.Column('right_name', sa.String(length=255), nullable=False),
    sa.Column('left_rows', dbtypes.PortableJSON(), nullable=False),
    sa.Column('right_rows', dbtypes.PortableJSON(), nullable=False),
    sa.Column('result', dbtypes.PortableJSON(), nullable=False),
    sa.Column('created_by', sa.String(length=128), nullable=False),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('messages',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant', sa.String(length=64), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('correlation_id', sa.String(length=128), nullable=True),
    sa.Column('parent_id', sa.String(length=36), nullable=True),
    sa.Column('channel', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('error_stage', sa.String(length=32), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('source_format', sa.String(length=8), nullable=True),
    sa.Column('target_format', sa.String(length=8), nullable=True),
    sa.Column('request_payload', sa.Text(), nullable=True),
    sa.Column('request_headers', dbtypes.PortableJSON(), nullable=True),
    sa.Column('transformed_payload', sa.Text(), nullable=True),
    sa.Column('target_status', sa.Integer(), nullable=True),
    sa.Column('target_response', sa.Text(), nullable=True),
    sa.Column('response_payload', sa.Text(), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('duration_ms', sa.Float(), nullable=True),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('created_by', sa.String(length=128), nullable=True),
    sa.Column('payload_purged_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('retry_count', sa.Integer(), nullable=True),
    sa.Column('next_retry_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('retry_payload', sa.Text(), nullable=True),
    sa.Column('retry_content_type', sa.String(length=128), nullable=True),
    sa.Column('dedup_key', sa.String(length=256), nullable=True),
    sa.Column('dedup_text', sa.Text(), nullable=True),
    sa.Column('extracted_payload', sa.Text(), nullable=True),
    sa.Column('completed_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('lineage', sa.Text(), nullable=True),
    sa.Column('stage_ms', dbtypes.PortableJSON(), nullable=True),
    sa.ForeignKeyConstraint(['parent_id'], ['messages.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_messages_completed_at', 'messages', ['completed_at'], unique=False)
    op.create_index('ix_messages_correlation_id', 'messages', ['correlation_id'], unique=False)
    op.create_index('ix_messages_created_at', 'messages', ['created_at'], unique=False)
    op.create_index('ix_messages_dedup_key', 'messages', ['dedup_key'], unique=False)
    op.create_index('ix_messages_integration_id', 'messages', ['integration_id'], unique=False)
    op.create_index('ix_messages_next_retry_at', 'messages', ['next_retry_at'], unique=False)
    op.create_index('ix_messages_parent_id', 'messages', ['parent_id'], unique=False)
    op.create_index('ix_messages_status', 'messages', ['status'], unique=False)
    op.create_index('ix_messages_tenant', 'messages', ['tenant'], unique=False)
    op.create_table('poller_state',
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('watermark', sa.Text(), nullable=True),
    sa.Column('last_run_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('last_ok_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('last_count', sa.Integer(), nullable=False),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('lease_until', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('lease_owner', sa.String(length=64), nullable=True),
    sa.PrimaryKeyConstraint('integration_id')
    )
    op.create_table('protection_rules',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('field', sa.String(length=128), nullable=False),
    sa.Column('scope', sa.String(length=16), nullable=False),
    sa.Column('integrations', dbtypes.PortableJSON(), nullable=True),
    sa.Column('message_id', sa.String(length=36), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('apply_stored', sa.Boolean(), nullable=False),
    sa.Column('backfill', dbtypes.PortableJSON(), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('created_by', sa.String(length=128), nullable=True),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('removed_by', sa.String(length=128), nullable=True),
    sa.Column('removed_at', dbtypes.UTCDateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_protection_rules_active', 'protection_rules', ['active'], unique=False)
    op.create_index('ix_protection_rules_field', 'protection_rules', ['field'], unique=False)
    op.create_index('ix_protection_rules_message_id', 'protection_rules', ['message_id'], unique=False)
    op.create_table('reference_tables',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('name', sa.String(length=64), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=10), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('key_columns', dbtypes.PortableJSON(), nullable=False),
    sa.Column('columns', dbtypes.PortableJSON(), nullable=False),
    sa.Column('rows', dbtypes.PortableJSON(), nullable=False, quote=True),
    sa.Column('row_count', sa.Integer(), nullable=False),
    sa.Column('source_name', sa.String(length=255), nullable=True),
    sa.Column('requested_by', sa.String(length=128), nullable=False),
    sa.Column('requested_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('decided_by', sa.String(length=128), nullable=True),
    sa.Column('decided_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('decision_comment', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_reference_tables_name', 'reference_tables', ['name'], unique=False)
    op.create_index('ix_reference_tables_status', 'reference_tables', ['status'], unique=False)
    op.create_table('regression_cases',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('payload', sa.Text(), nullable=False),
    sa.Column('expected', dbtypes.PortableJSON(), nullable=True),
    sa.Column('source_message_id', sa.String(length=36), nullable=True),
    sa.Column('created_by', sa.String(length=128), nullable=True),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_regression_cases_integration_id', 'regression_cases', ['integration_id'], unique=False)
    op.create_table('regression_runs',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('change_id', sa.Integer(), nullable=True),
    sa.Column('batch_id', sa.String(length=36), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('started_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('progress', dbtypes.PortableJSON(), nullable=True),
    sa.Column('created_by', sa.String(length=128), nullable=True),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('finished_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('summary', dbtypes.PortableJSON(), nullable=True),
    sa.Column('results', dbtypes.PortableJSON(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_regression_runs_batch_id', 'regression_runs', ['batch_id'], unique=False)
    op.create_index('ix_regression_runs_change_id', 'regression_runs', ['change_id'], unique=False)
    op.create_index('ix_regression_runs_created_at', 'regression_runs', ['created_at'], unique=False)
    op.create_index('ix_regression_runs_integration_id', 'regression_runs', ['integration_id'], unique=False)
    op.create_table('roles',
    sa.Column('name', sa.String(length=32), nullable=False),
    sa.Column('description', sa.String(length=256), nullable=True),
    sa.Column('permissions', dbtypes.PortableJSON(), nullable=False),
    sa.Column('builtin', sa.Boolean(), nullable=False),
    sa.Column('locked', sa.Boolean(), nullable=False),
    sa.PrimaryKeyConstraint('name')
    )
    op.create_table('sla_events',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('sla_key', sa.String(length=120), nullable=False),
    sa.Column('period', sa.String(length=20), nullable=False),
    sa.Column('level', sa.String(length=10), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('alerted', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_sla_events_at', 'sla_events', ['at'], unique=False)
    op.create_index('ix_sla_events_integration_id', 'sla_events', ['integration_id'], unique=False)
    op.create_index('ix_sla_events_period', 'sla_events', ['period'], unique=False)
    op.create_table('specs',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('fields', dbtypes.PortableJSON(), nullable=True),
    sa.Column('config_text', sa.Text(), nullable=True),
    sa.Column('config_hash', sa.String(length=64), nullable=True),
    sa.Column('config_source', sa.String(length=32), nullable=True),
    sa.Column('document', dbtypes.PortableJSON(), nullable=True),
    sa.Column('author', sa.String(length=128), nullable=False),
    sa.Column('round', sa.Integer(), nullable=False),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('updated_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('submitted_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('signed_off_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('gap_analysis', dbtypes.PortableJSON(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_specs_integration_id', 'specs', ['integration_id'], unique=False)
    op.create_index('ix_specs_status', 'specs', ['status'], unique=False)
    op.create_table('users',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('username', sa.String(length=64), nullable=False),
    sa.Column('full_name', sa.String(length=128), nullable=True),
    sa.Column('email', sa.String(length=256), nullable=True),
    sa.Column('password_hash', sa.String(length=256), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('tenant', sa.String(length=64), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('must_change_password', sa.Boolean(), nullable=False),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('last_login_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('totp_enabled', sa.Boolean(), nullable=True),
    sa.Column('totp_secret', sa.Text(), nullable=True),
    sa.Column('totp_pending_secret', sa.Text(), nullable=True),
    sa.Column('totp_last_step', sa.Integer(), nullable=True),
    sa.Column('recovery_codes', dbtypes.PortableJSON(), nullable=True),
    sa.Column('auth_source', sa.String(length=16), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_users_username', 'users', ['username'], unique=True)
    op.create_table('message_events',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('message_id', sa.String(length=36), nullable=False),
    sa.Column('at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('event', sa.String(length=32), nullable=False),
    sa.Column('detail', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['message_id'], ['messages.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_message_events_message_id', 'message_events', ['message_id'], unique=False)
    op.create_table('repair_requests',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('message_id', sa.String(length=36), nullable=False),
    sa.Column('integration_id', sa.String(length=64), nullable=False),
    sa.Column('original_payload', sa.Text(), nullable=True),
    sa.Column('edited_payload', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('maker', sa.String(length=128), nullable=False),
    sa.Column('maker_comment', sa.Text(), nullable=True),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('checker', sa.String(length=128), nullable=True),
    sa.Column('checker_comment', sa.Text(), nullable=True),
    sa.Column('decided_at', dbtypes.UTCDateTime(), nullable=True),
    sa.Column('result_message_id', sa.String(length=36), nullable=True),
    sa.Column('result_ok', sa.Boolean(), nullable=True),
    sa.ForeignKeyConstraint(['message_id'], ['messages.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_repair_requests_created_at', 'repair_requests', ['created_at'], unique=False)
    op.create_index('ix_repair_requests_integration_id', 'repair_requests', ['integration_id'], unique=False)
    op.create_index('ix_repair_requests_message_id', 'repair_requests', ['message_id'], unique=False)
    op.create_index('ix_repair_requests_status', 'repair_requests', ['status'], unique=False)
    op.create_table('spec_signoffs',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('spec_id', sa.Integer(), nullable=False),
    sa.Column('round', sa.Integer(), nullable=False),
    sa.Column('reviewer', sa.String(length=128), nullable=False),
    sa.Column('decision', sa.String(length=16), nullable=False),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('decided_at', dbtypes.UTCDateTime(), nullable=True),
    sa.ForeignKeyConstraint(['spec_id'], ['specs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_spec_signoffs_reviewer', 'spec_signoffs', ['reviewer'], unique=False)
    op.create_index('ix_spec_signoffs_spec_id', 'spec_signoffs', ['spec_id'], unique=False)
    op.create_table('user_sessions',
    sa.Column('id', sa.Integer(), sa.Identity(always=False), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('created_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('expires_at', dbtypes.UTCDateTime(), nullable=False),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('user_agent', sa.String(length=256), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_user_sessions_token_hash', 'user_sessions', ['token_hash'], unique=True)
    op.create_index('ix_user_sessions_user_id', 'user_sessions', ['user_id'], unique=False)


def downgrade() -> None:
    # Going below the baseline would drop every table and its data. Restore a backup instead.
    raise RuntimeError("The baseline can't be downgraded: restore the database backup taken before the upgrade")
