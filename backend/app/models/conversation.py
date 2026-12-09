import uuid
from datetime import datetime
from sqlalchemy import Column, String, Integer, Float, Boolean, DateTime, JSON, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from app.core.database import Base

def gen_uuid():
    return str(uuid.uuid4())

class CallSession(Base):
    __tablename__ = "call_sessions"
    
    id = Column(String(64), primary_key=True, default=gen_uuid)
    patient_id = Column(String(64), ForeignKey("patients.id"), nullable=False, index=True)
    clinician_id = Column(String(64), ForeignKey("user_profiles.id"), nullable=True, index=True)
    
    direction = Column(String(32), default="OUTBOUND") # OUTBOUND, INBOUND (CV-01)
    call_type = Column(String(64), default="MORNING_CHECKIN") # MORNING_CHECKIN, EVENING_CHECKIN, MEDICATION_REMINDER, APPOINTMENT_REMINDER
    
    # Status lifecycle
    status = Column(String(32), default="INITIATED", index=True) # INITIATED, RINGING, IN_PROGRESS, COMPLETED, INTERRUPTED, FAILED
    # Dispositions per CM-07
    disposition = Column(String(32), nullable=True, index=True) # COMPLETED, PARTIAL, NO_ANSWER, BUSY, UNREACHABLE, WRONG_PERSON, DECLINED, DISCONNECTED
    
    language_used = Column(String(16), default="en") # mr, hi, en (LN-01, LN-03)
    
    # Interruption recovery (CM-05)
    current_step_key = Column(String(64), default="WELCOME")
    interrupted_at = Column(DateTime, nullable=True)
    resume_context = Column(JSON, default=dict) # Persisted responses captured before disconnect
    
    # Deferral / DND handling (CM-03, CM-04)
    is_deferred = Column(Boolean, default=False)
    deferred_until = Column(DateTime, nullable=True)
    deferral_reason = Column(String(255), nullable=True)
    
    retry_count = Column(Integer, default=0) # (CM-01)
    duration_seconds = Column(Integer, default=0)
    caller_phone = Column(String(32), nullable=True)
    provider_call_sid = Column(String(128), nullable=True, index=True)
    audio_url = Column(String(512), nullable=True) # (CV-08)
    recording_status = Column(String(32), default="NONE", nullable=False) # NONE, RECORDING, PROCESSING, READY, FAILED, CONSENT_DECLINED
    recording_error = Column(Text, nullable=True)
    
    # Handoff / Transfer details (CV-07)
    transferred_to_human = Column(Boolean, default=False)
    transfer_reason = Column(String(255), nullable=True)
    callback_requested = Column(Boolean, default=False)
    
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    patient = relationship("Patient", back_populates="call_sessions")
    turns = relationship("CallTurn", back_populates="session", cascade="all, delete-orphan", order_by="CallTurn.turn_index")
    recording = relationship("CallRecording", back_populates="session", uselist=False, cascade="all, delete-orphan")


class CallRecording(Base):
    """
    Private, durable call recording metadata linked 1:1 with a CallSession (idempotent per call).
    Never exposes provider credentials or public audio file paths.
    """
    __tablename__ = "call_recordings"

    id = Column(String(64), primary_key=True, default=gen_uuid)
    call_session_id = Column(String(64), ForeignKey("call_sessions.id"), nullable=False, unique=True, index=True)
    patient_id = Column(String(64), ForeignKey("patients.id"), nullable=False, index=True)
    clinician_id = Column(String(64), ForeignKey("user_profiles.id"), nullable=True, index=True)

    provider = Column(String(32), default="browser_mixed", nullable=False) # browser_mixed, twilio
    provider_call_sid = Column(String(128), nullable=True)
    provider_recording_sid = Column(String(128), nullable=True, unique=True)

    status = Column(String(32), default="PENDING", nullable=False, index=True) # PENDING, RECORDING, PROCESSING, READY, FAILED, CONSENT_DECLINED
    consent_granted = Column(Boolean, default=False, nullable=False)
    consent_captured_at = Column(DateTime, nullable=True)

    storage_path = Column(String(512), nullable=True) # Private relative path inside AUDIO_STORAGE_DIR
    mime_type = Column(String(64), default="audio/webm", nullable=False)
    converted_storage_path = Column(String(512), nullable=True) # Private relative path to WhatsApp-compatible audio (.mp3)
    meta_media_id = Column(String(128), nullable=True)
    meta_media_mime_type = Column(String(64), nullable=True)
    file_size_bytes = Column(Integer, nullable=True)
    duration_seconds = Column(Integer, nullable=True)
    channels = Column(Integer, default=2, nullable=False)
    captures_both_sides = Column(Boolean, default=True, nullable=False)
    error_message = Column(Text, nullable=True)

    ready_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    session = relationship("CallSession", back_populates="recording")


class WhatsAppRecordingDispatch(Base):
    """Per-recipient, per-item (audio + text) WhatsApp delivery tracking across providers (Vonage / Meta)."""
    __tablename__ = "whatsapp_recording_dispatches"
    __table_args__ = (
        UniqueConstraint(
            "call_session_id",
            "recipient_role",
            "provider",
            name="uq_wa_dispatch_session_role_provider",
        ),
    )

    id = Column(String(64), primary_key=True, default=gen_uuid)
    call_session_id = Column(String(64), ForeignKey("call_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    recording_id = Column(String(64), ForeignKey("call_recordings.id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = Column(String(64), ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(32), default="meta", nullable=False, index=True)  # vonage, meta

    recipient_role = Column(String(32), nullable=False)  # PATIENT, CARETAKER
    recipient_id = Column(String(64), nullable=True)
    recipient_name = Column(String(256), nullable=False)
    recipient_phone = Column(String(32), nullable=True)  # Digits-only international E.164 without '+'
    masked_number = Column(String(32), nullable=True)

    audio_status = Column(String(32), default="PENDING", nullable=False)  # PENDING, SENT, DELIVERED, READ, FAILED, SKIPPED
    audio_wa_message_id = Column(String(128), nullable=True, index=True)
    audio_error = Column(Text, nullable=True)
    audio_error_code = Column(String(32), nullable=True)
    audio_sent_at = Column(DateTime, nullable=True)
    audio_delivered_at = Column(DateTime, nullable=True)

    text_status = Column(String(32), default="PENDING", nullable=False)   # PENDING, SENT, DELIVERED, READ, FAILED, SKIPPED
    text_wa_message_id = Column(String(128), nullable=True, index=True)
    text_error = Column(Text, nullable=True)
    text_error_code = Column(String(32), nullable=True)
    text_sent_at = Column(DateTime, nullable=True)
    text_delivered_at = Column(DateTime, nullable=True)

    last_attempt_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class SmsRecordingDispatch(Base):
    """Per-recipient SMS recording-link delivery tracking (never marks simulated SMS as delivered)."""
    __tablename__ = "sms_recording_dispatches"
    __table_args__ = (
        UniqueConstraint(
            "call_session_id",
            "recipient_role",
            "provider",
            name="uq_sms_dispatch_session_role_provider",
        ),
    )

    id = Column(String(64), primary_key=True, default=gen_uuid)
    call_session_id = Column(String(64), ForeignKey("call_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    recording_id = Column(String(64), ForeignKey("call_recordings.id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = Column(String(64), ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(32), default="vonage", nullable=False, index=True)  # vonage, twilio

    recipient_role = Column(String(32), nullable=False)  # PATIENT, CARETAKER
    recipient_id = Column(String(64), nullable=True)
    recipient_name = Column(String(256), nullable=False)
    recipient_phone = Column(String(32), nullable=True)  # E.164 with '+'
    masked_number = Column(String(32), nullable=True)

    status = Column(String(32), default="PENDING", nullable=False)  # PENDING, SENT, DELIVERED, FAILED, SKIPPED
    provider_message_id = Column(String(128), nullable=True, index=True)
    error_message = Column(Text, nullable=True)
    error_code = Column(String(32), nullable=True)
    sent_at = Column(DateTime, nullable=True)
    delivered_at = Column(DateTime, nullable=True)

    last_attempt_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

class CallTurn(Base):
    __tablename__ = "call_turns"
    
    id = Column(String(64), primary_key=True, default=gen_uuid)
    call_session_id = Column(String(64), ForeignKey("call_sessions.id"), nullable=False, index=True)
    
    turn_index = Column(Integer, nullable=False)
    step_key = Column(String(64), nullable=False) # e.g. "WELLBEING", "SYMPTOMS_PAIN", "VITALS_BP", "MEDICATION"
    agent_prompt = Column(Text, nullable=False)
    patient_audio_transcript = Column(Text, nullable=True) # (CV-08)
    detected_language = Column(String(16), nullable=True) # (LN-03, LN-04)
    
    intent = Column(String(64), nullable=True)
    input_method = Column(String(16), default="voice", nullable=False)  # voice, typed
    extracted_entities = Column(JSON, default=dict) # Normalized data extracted
    
    # Repeat / Unanswered handling (CV-04, CV-05)
    repeated_count = Column(Integer, default=0)
    was_unanswered = Column(Boolean, default=False) # True if user gave no valid response
    
    created_at = Column(DateTime, default=datetime.utcnow)
    session = relationship("CallSession", back_populates="turns")
