"""004_call_recordings_and_whatsapp

Revision ID: 004_call_recordings_and_whatsapp
Revises: 003_push_device_registrations
Create Date: 2026-12-07 10:20:00.000000

Adds call_recordings table for private, idempotent dual-channel call audio storage,
call_sessions recording lifecycle columns, and patients.whatsapp_number.
"""
from alembic import op
import sqlalchemy as sa

revision = '004_call_recordings_and_whatsapp'
down_revision = '003_push_device_registrations'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('patients', sa.Column('whatsapp_number', sa.String(length=32), nullable=True))

    op.add_column('call_sessions', sa.Column('clinician_id', sa.String(length=64), sa.ForeignKey('user_profiles.id'), nullable=True))
    op.add_column('call_sessions', sa.Column('provider_call_sid', sa.String(length=128), nullable=True))
    op.add_column('call_sessions', sa.Column('recording_status', sa.String(length=32), server_default='NONE', nullable=False))
    op.add_column('call_sessions', sa.Column('recording_error', sa.Text(), nullable=True))
    op.create_index('ix_call_sessions_clinician_id', 'call_sessions', ['clinician_id'])
    op.create_index('ix_call_sessions_provider_call_sid', 'call_sessions', ['provider_call_sid'])

    op.create_table(
        'call_recordings',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('call_session_id', sa.String(length=64), sa.ForeignKey('call_sessions.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('patient_id', sa.String(length=64), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('clinician_id', sa.String(length=64), sa.ForeignKey('user_profiles.id'), nullable=True),
        sa.Column('provider', sa.String(length=32), server_default='browser_mixed', nullable=False),
        sa.Column('provider_call_sid', sa.String(length=128), nullable=True),
        sa.Column('provider_recording_sid', sa.String(length=128), nullable=True, unique=True),
        sa.Column('status', sa.String(length=32), server_default='PENDING', nullable=False),
        sa.Column('consent_granted', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('consent_captured_at', sa.DateTime(), nullable=True),
        sa.Column('storage_path', sa.String(length=512), nullable=True),
        sa.Column('mime_type', sa.String(length=64), server_default='audio/webm', nullable=False),
        sa.Column('file_size_bytes', sa.Integer(), nullable=True),
        sa.Column('duration_seconds', sa.Integer(), nullable=True),
        sa.Column('channels', sa.Integer(), server_default='2', nullable=False),
        sa.Column('captures_both_sides', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('ready_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_call_recordings_call_session_id', 'call_recordings', ['call_session_id'])
    op.create_index('ix_call_recordings_patient_id', 'call_recordings', ['patient_id'])
    op.create_index('ix_call_recordings_clinician_id', 'call_recordings', ['clinician_id'])
    op.create_index('ix_call_recordings_status', 'call_recordings', ['status'])


def downgrade() -> None:
    op.drop_index('ix_call_recordings_status', table_name='call_recordings')
    op.drop_index('ix_call_recordings_clinician_id', table_name='call_recordings')
    op.drop_index('ix_call_recordings_patient_id', table_name='call_recordings')
    op.drop_index('ix_call_recordings_call_session_id', table_name='call_recordings')
    op.drop_table('call_recordings')

    op.drop_index('ix_call_sessions_provider_call_sid', table_name='call_sessions')
    op.drop_index('ix_call_sessions_clinician_id', table_name='call_sessions')
    op.drop_column('call_sessions', 'recording_error')
    op.drop_column('call_sessions', 'recording_status')
    op.drop_column('call_sessions', 'provider_call_sid')
    op.drop_column('call_sessions', 'clinician_id')

    op.drop_column('patients', 'whatsapp_number')
