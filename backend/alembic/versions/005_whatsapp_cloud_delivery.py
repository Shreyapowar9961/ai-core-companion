"""005_whatsapp_cloud_delivery

Revision ID: 005_whatsapp_cloud_delivery
Revises: 004_call_recordings_and_whatsapp
Create Date: 2026-12-08 12:38:00.000000

Adds Meta WhatsApp Cloud API media caching columns on call_recordings,
caregivers.whatsapp_number, and whatsapp_recording_dispatches table for
per-recipient, per-item (audio + text) delivery and webhook status tracking.
"""
from alembic import op
import sqlalchemy as sa

revision = '005_whatsapp_cloud_delivery'
down_revision = '004_call_recordings_and_whatsapp'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('caregivers', sa.Column('whatsapp_number', sa.String(length=32), nullable=True))

    op.add_column('call_recordings', sa.Column('converted_storage_path', sa.String(length=512), nullable=True))
    op.add_column('call_recordings', sa.Column('meta_media_id', sa.String(length=128), nullable=True))
    op.add_column('call_recordings', sa.Column('meta_media_mime_type', sa.String(length=64), nullable=True))

    op.create_table(
        'whatsapp_recording_dispatches',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('call_session_id', sa.String(length=64), sa.ForeignKey('call_sessions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('recording_id', sa.String(length=64), sa.ForeignKey('call_recordings.id', ondelete='CASCADE'), nullable=False),
        sa.Column('patient_id', sa.String(length=64), sa.ForeignKey('patients.id', ondelete='CASCADE'), nullable=False),
        sa.Column('recipient_role', sa.String(length=32), nullable=False),
        sa.Column('recipient_id', sa.String(length=64), nullable=True),
        sa.Column('recipient_name', sa.String(length=256), nullable=False),
        sa.Column('recipient_phone', sa.String(length=32), nullable=True),
        sa.Column('masked_number', sa.String(length=32), nullable=True),
        sa.Column('audio_status', sa.String(length=32), server_default='PENDING', nullable=False),
        sa.Column('audio_wa_message_id', sa.String(length=128), nullable=True),
        sa.Column('audio_error', sa.Text(), nullable=True),
        sa.Column('audio_error_code', sa.String(length=32), nullable=True),
        sa.Column('audio_sent_at', sa.DateTime(), nullable=True),
        sa.Column('audio_delivered_at', sa.DateTime(), nullable=True),
        sa.Column('text_status', sa.String(length=32), server_default='PENDING', nullable=False),
        sa.Column('text_wa_message_id', sa.String(length=128), nullable=True),
        sa.Column('text_error', sa.Text(), nullable=True),
        sa.Column('text_error_code', sa.String(length=32), nullable=True),
        sa.Column('text_sent_at', sa.DateTime(), nullable=True),
        sa.Column('text_delivered_at', sa.DateTime(), nullable=True),
        sa.Column('last_attempt_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('call_session_id', 'recipient_role', name='uq_wa_dispatch_session_role'),
    )
    op.create_index('ix_wa_dispatch_call_session_id', 'whatsapp_recording_dispatches', ['call_session_id'])
    op.create_index('ix_wa_dispatch_recording_id', 'whatsapp_recording_dispatches', ['recording_id'])
    op.create_index('ix_wa_dispatch_patient_id', 'whatsapp_recording_dispatches', ['patient_id'])
    op.create_index('ix_wa_dispatch_audio_wamid', 'whatsapp_recording_dispatches', ['audio_wa_message_id'])
    op.create_index('ix_wa_dispatch_text_wamid', 'whatsapp_recording_dispatches', ['text_wa_message_id'])


def downgrade() -> None:
    op.drop_index('ix_wa_dispatch_text_wamid', table_name='whatsapp_recording_dispatches')
    op.drop_index('ix_wa_dispatch_audio_wamid', table_name='whatsapp_recording_dispatches')
    op.drop_index('ix_wa_dispatch_patient_id', table_name='whatsapp_recording_dispatches')
    op.drop_index('ix_wa_dispatch_recording_id', table_name='whatsapp_recording_dispatches')
    op.drop_index('ix_wa_dispatch_call_session_id', table_name='whatsapp_recording_dispatches')
    op.drop_table('whatsapp_recording_dispatches')

    op.drop_column('call_recordings', 'meta_media_mime_type')
    op.drop_column('call_recordings', 'meta_media_id')
    op.drop_column('call_recordings', 'converted_storage_path')

    op.drop_column('caregivers', 'whatsapp_number')
