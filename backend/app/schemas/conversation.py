from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime

class CallTurnResponse(BaseModel):
    id: str
    call_session_id: str
    turn_index: int
    step_key: str
    agent_prompt: str
    patient_audio_transcript: Optional[str] = None
    detected_language: Optional[str] = None
    intent: Optional[str] = None
    input_method: str = "voice"
    extracted_entities: Dict[str, Any] = {}
    repeated_count: int
    was_unanswered: bool
    created_at: datetime

    class Config:
        from_attributes = True


class CallTranscriptTurnItem(BaseModel):
    turn_index: int
    step_key: str
    agent_prompt: str
    patient_reply: Optional[str] = None
    input_method: str = "voice"
    detected_language: Optional[str] = None
    offset_seconds: int = 0
    created_at: datetime

class CallRecordingResponse(BaseModel):
    id: str
    call_session_id: str
    patient_id: str
    clinician_id: Optional[str] = None
    provider: str = "browser_mixed"
    status: str = "PENDING"
    consent_granted: bool = False
    consent_captured_at: Optional[datetime] = None
    mime_type: str = "audio/webm"
    file_size_bytes: Optional[int] = None
    duration_seconds: Optional[int] = None
    channels: int = 2
    captures_both_sides: bool = True
    error_message: Optional[str] = None
    ready_at: Optional[datetime] = None
    created_at: datetime

    class Config:
        from_attributes = True


class WhatsAppRecipientInfo(BaseModel):
    masked_number: Optional[str] = None
    number_valid: bool = False
    can_share: bool = False
    validation_error: Optional[str] = None


class WhatsAppRecipientDeliveryStatus(BaseModel):
    role: str
    recipient_id: Optional[str] = None
    name: str
    relationship: str
    masked_number: Optional[str] = None
    eligible: bool = False
    issue_reason: Optional[str] = None
    overall_status: str = "READY_TO_SEND"
    audio_status: str = "PENDING"
    audio_message_id: Optional[str] = None
    audio_error: Optional[str] = None
    text_status: str = "PENDING"
    text_message_id: Optional[str] = None
    text_error: Optional[str] = None


class SmsRecipientDeliveryStatus(BaseModel):
    role: str
    recipient_id: Optional[str] = None
    name: str
    relationship: str
    masked_number: Optional[str] = None
    eligible: bool = False
    issue_reason: Optional[str] = None
    status: str = "PENDING"  # PENDING, SENT, DELIVERED, FAILED, SKIPPED
    message_id: Optional[str] = None
    error: Optional[str] = None


class SmsLinkSendResponse(BaseModel):
    session_id: str
    recording_id: str
    provider: str = "vonage"
    already_sent: bool = False
    overall_status: str
    recipients: List[SmsRecipientDeliveryStatus]


class SmsRecordingAccessMetadataResponse(BaseModel):
    recording_id: str
    is_ready: bool
    status: str
    recipient_role: str
    masked_number_hint: Optional[str] = None
    facility_name: str
    expires_at: datetime


class SmsVerifyAccessRequest(BaseModel):
    token: str
    phone_last4: str = Field(..., min_length=4, max_length=4)
    date_of_birth: str = Field(..., min_length=8, max_length=10)  # YYYY-MM-DD


class SmsVerifyAccessResponse(BaseModel):
    verified: bool
    access_token: str
    recording_id: str
    recipient_role: str
    recipient_label: str
    facility_name: str
    clinician_name: str
    call_date_time: datetime
    duration_seconds: int = 0
    captures_both_sides: bool = True
    is_ready: bool = True
    error_message: Optional[str] = None


class CompletedCallItem(BaseModel):
    session_id: str
    recording_id: Optional[str] = None
    patient_id: str
    patient_name: str
    clinician_id: Optional[str] = None
    clinician_name: Optional[str] = None
    call_date_time: datetime
    duration_seconds: int = 0
    direction: str
    call_type: str
    language_used: str
    status: str
    disposition: Optional[str] = None
    recording_status: str = "NONE"
    recording_ready: bool = False
    recording_error: Optional[str] = None
    channels: int = 2
    captures_both_sides: bool = True
    whatsapp_provider: str = "meta"
    whatsapp_configured: bool = False
    whatsapp_setup_message: Optional[str] = None
    can_send_whatsapp: bool = False
    has_pending_or_failed: bool = False
    all_delivered: bool = False
    whatsapp_recipients: List[WhatsAppRecipientDeliveryStatus] = []
    whatsapp_recipient: WhatsAppRecipientInfo
    sms_provider: str = "vonage"
    sms_configured: bool = False
    sms_setup_message: Optional[str] = None
    can_send_sms: bool = False
    has_pending_or_failed_sms: bool = False
    all_sms_delivered: bool = False
    sms_recipients: List[SmsRecipientDeliveryStatus] = []
    transcript_turns: List[CallTranscriptTurnItem] = []


class SendWhatsAppRequest(BaseModel):
    provider: Optional[str] = None


class WhatsAppAutomatedSendResponse(BaseModel):
    session_id: str
    recording_id: str
    provider: str = "meta"
    already_sent: bool = False
    overall_status: str
    summary_text: str
    recipients: List[WhatsAppRecipientDeliveryStatus]


class RecordingFailedRequest(BaseModel):
    error_message: str = "Audio recording capture failed."


class CallSessionResponse(BaseModel):
    id: str
    patient_id: str
    clinician_id: Optional[str] = None
    direction: str
    call_type: str
    status: str
    disposition: Optional[str] = None
    language_used: str
    current_step_key: str
    interrupted_at: Optional[datetime] = None
    resume_context: Dict[str, Any] = {}
    is_deferred: bool
    deferred_until: Optional[datetime] = None
    deferral_reason: Optional[str] = None
    retry_count: int
    duration_seconds: int
    caller_phone: Optional[str] = None
    audio_url: Optional[str] = None
    recording_status: str = "NONE"
    recording_error: Optional[str] = None
    transferred_to_human: bool
    transfer_reason: Optional[str] = None
    callback_requested: bool
    created_at: datetime
    updated_at: datetime
    turns: List[CallTurnResponse] = []
    recording: Optional[CallRecordingResponse] = None

    class Config:
        from_attributes = True

class StartCallRequest(BaseModel):
    patient_id: str
    call_type: str = "MORNING_CHECKIN" # MORNING_CHECKIN, EVENING_CHECKIN, MEDICATION_REMINDER, APPOINTMENT_REMINDER
    direction: str = "OUTBOUND"
    language: Optional[str] = None # mr, hi, en (falls back to patient.preferred_language)
    initial_language: Optional[str] = None
    caller_phone: Optional[str] = None
    recording_consent_confirmed: bool = True

class ProcessTurnRequest(BaseModel):
    session_id: str
    user_speech_text: Optional[str] = None # Transcript from STT or live web simulator input
    user_speech: Optional[str] = None # Alias for web simulator
    audio_data_base64: Optional[str] = None # Optional voice audio chunk
    input_method: str = "voice" # "voice" or "typed"

class ProcessTurnResponse(BaseModel):
    session_id: str
    turn_index: int
    step_key: str
    agent_prompt_text: str
    language: str
    audio_url: Optional[str] = None
    is_completed: bool
    is_transferred: bool = False
    is_red_flag: bool = False
    disposition: Optional[str] = None
    extracted_data: Dict[str, Any] = {}
    next_step_key: Optional[str] = None
    input_method: str = "voice"

class InterruptionResumeRequest(BaseModel):
    session_id: str

class CallDispositionRequest(BaseModel):
    disposition: str # COMPLETED, PARTIAL, NO_ANSWER, BUSY, UNREACHABLE, WRONG_PERSON, DECLINED, DISCONNECTED
    notes: Optional[str] = None
    is_simulation: bool = False
