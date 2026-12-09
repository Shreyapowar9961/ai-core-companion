import os
import base64
import urllib.parse
from datetime import datetime
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Body, Depends, HTTPException, status, Request, Response, Query
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import select, desc

from app.core.database import get_db
from app.core.config import settings
from app.core.security import (
    get_current_user, AuthUser, UserRole, require_roles, verify_patient_access,
    verify_signed_media_token,
    verify_sms_recording_link_token,
    create_sms_verified_audio_token,
    verify_sms_verified_audio_token,
    verify_jwt_token,
)
from app.core.audit import log_audit_event
from app.core.phone_utils import validate_international_whatsapp_number, mask_phone_number
from app.models.conversation import CallSession, CallTurn, CallRecording, WhatsAppRecordingDispatch, SmsRecordingDispatch
from app.models.patient import Consent, Patient, Caregiver, Facility
from app.models.user import UserProfile
from app.services.conversation_service import ConversationService
from app.services.speech_service import speech_service, SpeechVoiceUnavailableError
from app.services.sms_service import (
    get_sms_provider_status,
    evaluate_sms_recipients_from_prefetched,
    dispatch_recording_link_via_sms,
    process_sms_webhook_payload,
    _redact_sms_secrets,
)
from app.services.whatsapp_service import (
    is_whatsapp_configured,
    get_whatsapp_provider_status,
    normalize_whatsapp_provider,
    ensure_whatsapp_supported_audio,
    evaluate_call_recipients,
    evaluate_call_recipients_from_prefetched,
    dispatch_recording_via_whatsapp,
    verify_meta_webhook_signature,
    process_whatsapp_webhook_payload,
    process_vonage_webhook_payload,
    _redact_sensitive_text,
)
from app.schemas.conversation import (
    StartCallRequest, ProcessTurnRequest, ProcessTurnResponse,
    InterruptionResumeRequest, CallDispositionRequest, CallSessionResponse,
    CallRecordingResponse, CompletedCallItem, WhatsAppRecipientInfo,
    WhatsAppRecipientDeliveryStatus, SendWhatsAppRequest, WhatsAppAutomatedSendResponse,
    SmsRecipientDeliveryStatus, SmsLinkSendResponse, SmsRecordingAccessMetadataResponse,
    SmsVerifyAccessRequest, SmsVerifyAccessResponse,
    RecordingFailedRequest, CallTranscriptTurnItem
)

AUDIO_STORAGE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "uploads",
    "audio_recordings"
)
os.makedirs(AUDIO_STORAGE_DIR, exist_ok=True)

router = APIRouter(prefix="/conversation", tags=["Voice Conversation Engine"])


def _resolve_private_audio_path(session: CallSession, recording: Optional[CallRecording]) -> Optional[str]:
    """Resolves the private on-disk recording path, rejecting path traversal."""
    candidates: List[str] = []
    if recording and recording.storage_path:
        safe_name = os.path.basename(recording.storage_path)
        candidates.append(os.path.join(AUDIO_STORAGE_DIR, safe_name))
    for ext in (".webm", ".mp3", ".wav"):
        candidates.append(os.path.join(AUDIO_STORAGE_DIR, f"{session.id}{ext}"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def _get_frontend_base_url(request: Request) -> str:
    """Determines the deployed or local frontend origin for generating private playback links."""
    if settings.FRONTEND_APP_URL and settings.FRONTEND_APP_URL.strip():
        return settings.FRONTEND_APP_URL.strip().rstrip("/")
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if origin.startswith(("http://", "https://")):
        return origin
    referer = (request.headers.get("referer") or "").strip()
    if referer.startswith(("http://", "https://")):
        parsed = urllib.parse.urlsplit(referer)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return "http://localhost:5173"


class TTSRequest(BaseModel):
    text: str
    language: str = "en"


@router.get("/speech-capabilities")
def get_speech_capabilities(
    current_user: AuthUser = Depends(get_current_user)
):
    """
    Reports per-language backend TTS voice availability & limitations honestly
    for English, Hindi, and Marathi without silently switching unsupported voices.
    """
    return speech_service.get_language_capabilities()


@router.get("/tts")
@router.post("/tts")
def synthesize_prompt_audio(
    text: Optional[str] = Query(None),
    lang: str = Query("en"),
    req: Optional[TTSRequest] = None,
    current_user: AuthUser = Depends(get_current_user)
):
    """
    Authenticated TTS synthesis endpoint used by the integrated browser call
    so both the AI Care Companion voice and patient voice are mixed into the call recording.
    """
    target_text = (req.text if req else text) or ""
    target_lang = (req.language if req else lang) or "en"
    try:
        audio_bytes, media_type, meta = speech_service.synthesize_audio_with_meta(target_text, language=target_lang)
    except SpeechVoiceUnavailableError as sve:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(sve))
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={
            "Cache-Control": "no-store",
            "X-TTS-Provider": str(meta.get("provider", "")),
            "X-TTS-Voice": str(meta.get("voice_name", "")),
            "X-TTS-Native-Language": "true" if meta.get("native_voice_available") else "false",
        }
    )


@router.post("/stt")
async def transcribe_patient_audio(
    request: Request,
    current_user: AuthUser = Depends(get_current_user)
):
    """
    Transcribes a patient's captured microphone clip using the exact selected language locale
    (en-IN, hi-IN, or mr-IN). Preserves error separation so UI can keep the audio clip on failure.
    """
    audio_bytes = b""
    mime_type = "audio/wav"
    language = "en"

    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type:
        form = await request.form()
        up = form.get("audio_file") or form.get("file")
        if up and hasattr(up, "read"):
            audio_bytes = await up.read()
            if getattr(up, "content_type", None):
                mime_type = up.content_type
        if form.get("language"):
            language = str(form.get("language")).strip().lower()
    else:
        audio_bytes = await request.body()

    try:
        return speech_service.transcribe_audio_bytes(audio_bytes, mime_type=mime_type, language=language)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(ve))
    except RuntimeError as re_err:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(re_err))


@router.post("/start", response_model=Dict[str, Any])
@router.post("/sessions/initiate", response_model=Dict[str, Any])
def start_call(
    req: StartCallRequest,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    patient = db.get(Patient, req.patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    try:
        session = ConversationService.initiate_session(
            db=db,
            patient_id=req.patient_id,
            call_type=req.call_type,
            direction=req.direction,
            caller_phone=req.caller_phone
        )

        # Associate initiating doctor if valid in user_profiles
        clinician_id = None
        if current_user.role in (UserRole.CLINICIAN, UserRole.ADMIN):
            if db.get(UserProfile, current_user.id):
                clinician_id = current_user.id
                session.clinician_id = clinician_id

        if req.language or req.initial_language:
            session.language_used = req.language or req.initial_language

        consent = db.execute(
            select(Consent).where(Consent.patient_id == patient.id)
        ).scalars().first()
        consent_granted = bool(consent and consent.call_recording and req.recording_consent_confirmed)

        rec = CallRecording(
            call_session_id=session.id,
            patient_id=patient.id,
            clinician_id=clinician_id,
            provider="browser_mixed",
            status="RECORDING" if consent_granted else "CONSENT_DECLINED",
            consent_granted=consent_granted,
            consent_captured_at=datetime.utcnow() if consent_granted else None,
            error_message=None if consent_granted else "Call recording disabled: patient recording consent not granted or confirmed.",
        )
        session.recording_status = rec.status
        db.add(rec)
        db.commit()
        db.refresh(rec)

        prompt, step = ConversationService.get_initial_prompt(db, session)
        return {
            "session_id": session.id,
            "id": session.id,
            "patient_id": session.patient_id,
            "clinician_id": session.clinician_id,
            "recording_id": rec.id,
            "recording_consent_granted": consent_granted,
            "recording_status": rec.status,
            "status": session.status,
            "current_step": step,
            "current_step_key": step,
            "initial_prompt": prompt,
            "initial_prompt_text": prompt,
            "language": session.language_used
        }
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@router.post("/turn", response_model=ProcessTurnResponse)
@router.post("/turns/process", response_model=ProcessTurnResponse)
def process_turn(
    req: ProcessTurnRequest,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    session = db.get(CallSession, req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    try:
        speech = req.user_speech_text or req.user_speech or ""
        result = ConversationService.process_turn(
            db=db,
            session_id=req.session_id,
            user_speech=speech,
            input_method=req.input_method or "voice",
        )
        if result.get("is_completed"):
            rec = db.execute(
                select(CallRecording).where(CallRecording.call_session_id == session.id)
            ).scalars().first()
            if rec and rec.consent_granted and rec.status not in ("READY", "FAILED", "CONSENT_DECLINED"):
                rec.status = "PROCESSING"
                session.recording_status = "PROCESSING"
                db.commit()

        return ProcessTurnResponse(
            session_id=result["session_id"],
            turn_index=result["turn_index"],
            step_key=result["step_key"],
            agent_prompt_text=result["agent_prompt_text"],
            language=result["language"],
            is_completed=result["is_completed"],
            is_transferred=result.get("is_transferred", False),
            is_red_flag=result.get("is_red_flag", False),
            disposition=result.get("disposition"),
            extracted_data=result.get("extracted_data", {}),
            next_step_key=result.get("next_step_key"),
            input_method=result.get("input_method", "voice"),
        )
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))


@router.post("/sessions/{session_id}/end")
def end_call_session(
    session_id: str,
    duration_seconds: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    """Marks an active browser call as COMPLETED and transitions consented recording to PROCESSING."""
    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    session.status = "COMPLETED"
    if not session.disposition or session.disposition == "IN_PROGRESS":
        session.disposition = "COMPLETED"
    if duration_seconds is not None and duration_seconds >= 0:
        session.duration_seconds = duration_seconds

    rec = db.execute(
        select(CallRecording).where(CallRecording.call_session_id == session.id)
    ).scalars().first()
    if rec and rec.consent_granted and rec.status not in ("READY", "FAILED", "CONSENT_DECLINED"):
        rec.status = "PROCESSING"
        session.recording_status = "PROCESSING"
    elif not rec:
        consent = db.execute(
            select(Consent).where(Consent.patient_id == session.patient_id)
        ).scalars().first()
        if consent and consent.call_recording and session.recording_status in ("NONE", "RECORDING"):
            session.recording_status = "PROCESSING"

    db.commit()
    return {
        "session_id": session.id,
        "status": session.status,
        "recording_status": session.recording_status,
        "recording_id": rec.id if rec else None
    }


@router.post("/resume", response_model=Dict[str, Any])
def resume_interrupted_call(
    req: InterruptionResumeRequest,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    session = db.get(CallSession, req.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)
    try:
        return ConversationService.resume_interrupted_session(db, req.session_id)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))


@router.post("/sessions/{session_id}/resume", response_model=Dict[str, Any])
def resume_interrupted_call_path(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)
    try:
        return ConversationService.resume_interrupted_session(db, session_id)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))


@router.get("/calls/completed", response_model=List[CompletedCallItem])
def list_completed_calls_for_doctor(
    facility_id: Optional[str] = None,
    provider: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.CLINICIAN, UserRole.ADMIN]))
):
    """
    Doctor Dashboard endpoint: lists completed calls with authorization checks,
    recording lifecycle status, and validated masked WhatsApp recipient metadata
    for the active WhatsApp provider ('vonage' or 'meta').
    """
    try:
        active_provider = normalize_whatsapp_provider(provider)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))

    stmt = (
        select(CallSession, Patient, CallRecording)
        .join(Patient, CallSession.patient_id == Patient.id)
        .outerjoin(CallRecording, CallRecording.call_session_id == CallSession.id)
        .where(CallSession.status == "COMPLETED")
        .order_by(desc(CallSession.created_at))
        .limit(limit)
    )
    if current_user.role == UserRole.CLINICIAN and current_user.facility_id:
        stmt = stmt.where(Patient.facility_id == current_user.facility_id)
    elif facility_id:
        stmt = stmt.where(Patient.facility_id == facility_id)

    rows = db.execute(stmt).all()
    if not rows:
        return []

    # Batch-prefetch all related records in constant queries instead of N+1 per-row queries
    session_ids = [session.id for session, _, _ in rows]
    patient_ids = list({patient.id for _, patient, _ in rows})
    clinician_ids = list({session.clinician_id for session, _, _ in rows if session.clinician_id})

    consents_by_patient = {
        c.patient_id: c
        for c in db.execute(
            select(Consent).where(Consent.patient_id.in_(patient_ids))
        ).scalars().all()
    }
    caregivers_by_patient: Dict[str, List[Caregiver]] = {}
    for cg in db.execute(
        select(Caregiver)
        .where(Caregiver.patient_id.in_(patient_ids))
        .order_by(Caregiver.created_at.asc())
    ).scalars().all():
        caregivers_by_patient.setdefault(cg.patient_id, []).append(cg)

    dispatches_by_session: Dict[str, List[WhatsAppRecordingDispatch]] = {}
    for disp in db.execute(
        select(WhatsAppRecordingDispatch).where(
            WhatsAppRecordingDispatch.call_session_id.in_(session_ids),
            WhatsAppRecordingDispatch.provider == active_provider,
        )
    ).scalars().all():
        dispatches_by_session.setdefault(disp.call_session_id, []).append(disp)

    active_sms_provider, sms_configured, sms_setup_msg = get_sms_provider_status()
    sms_dispatches_by_session: Dict[str, List[SmsRecordingDispatch]] = {}
    for sdisp in db.execute(
        select(SmsRecordingDispatch).where(
            SmsRecordingDispatch.call_session_id.in_(session_ids),
            SmsRecordingDispatch.provider == active_sms_provider,
        )
    ).scalars().all():
        sms_dispatches_by_session.setdefault(sdisp.call_session_id, []).append(sdisp)

    clinicians_by_id: Dict[str, UserProfile] = {}
    if clinician_ids:
        clinicians_by_id = {
            u.id: u
            for u in db.execute(
                select(UserProfile).where(UserProfile.id.in_(clinician_ids))
            ).scalars().all()
        }

    turns_by_session: Dict[str, List[CallTurn]] = {}
    for tr in db.execute(
        select(CallTurn)
        .where(CallTurn.call_session_id.in_(session_ids))
        .order_by(CallTurn.turn_index.asc())
    ).scalars().all():
        turns_by_session.setdefault(tr.call_session_id, []).append(tr)

    _, wa_configured, setup_msg = get_whatsapp_provider_status(active_provider)

    items: List[CompletedCallItem] = []

    for session, patient, rec in rows:
        consent = consents_by_patient.get(patient.id)

        audio_file = _resolve_private_audio_path(session, rec)
        effective_status = rec.status if rec else (session.recording_status or "NONE")
        if effective_status == "NONE" and audio_file:
            effective_status = "READY"
        if consent and not consent.call_recording and effective_status not in ("READY",):
            effective_status = "CONSENT_DECLINED"

        recording_ready = (effective_status == "READY") and (audio_file is not None)
        if effective_status == "READY" and audio_file is None:
            effective_status = "FAILED"

        clinician_name = None
        if session.clinician_id:
            doc_user = clinicians_by_id.get(session.clinician_id)
            clinician_name = doc_user.full_name if doc_user else None
        if not clinician_name:
            clinician_name = patient.treating_doctor_name

        recipient_specs = evaluate_call_recipients_from_prefetched(
            patient=patient,
            consent=consent,
            caregivers=caregivers_by_patient.get(patient.id, []),
            dispatches=dispatches_by_session.get(session.id, []),
        )
        recipient_models = [
            WhatsAppRecipientDeliveryStatus(
                role=r["role"],
                recipient_id=r["recipient_id"],
                name=r["name"],
                relationship=r["relationship"],
                masked_number=r["masked_number"],
                eligible=r["eligible"],
                issue_reason=r["issue_reason"],
                overall_status=r["overall_status"],
                audio_status=r["audio_status"],
                audio_message_id=r.get("audio_message_id"),
                audio_error=r["audio_error"],
                text_status=r["text_status"],
                text_message_id=r.get("text_message_id"),
                text_error=r["text_error"],
            )
            for r in recipient_specs
        ]
        patient_spec = next((r for r in recipient_specs if r["role"] == "PATIENT"), None)
        eligible_specs = [r for r in recipient_specs if r["eligible"]]
        has_pending_or_failed = any(
            r["audio_status"] in ("PENDING", "FAILED") or r["text_status"] in ("PENDING", "FAILED")
            for r in eligible_specs
        )
        all_delivered = bool(eligible_specs) and all(
            r["overall_status"] == "DELIVERED" for r in eligible_specs
        )
        can_send = bool(recording_ready and eligible_specs and has_pending_or_failed and wa_configured)

        sms_specs = evaluate_sms_recipients_from_prefetched(
            patient=patient,
            consent=consent,
            caregivers=caregivers_by_patient.get(patient.id, []),
            dispatches=sms_dispatches_by_session.get(session.id, []),
        )
        sms_models = [
            SmsRecipientDeliveryStatus(
                role=r["role"],
                recipient_id=r["recipient_id"],
                name=r["name"],
                relationship=r["relationship"],
                masked_number=r["masked_number"],
                eligible=r["eligible"],
                issue_reason=r["issue_reason"],
                status=r["status"],
                message_id=r.get("message_id"),
                error=r.get("error"),
            )
            for r in sms_specs
        ]
        sms_eligible = [r for r in sms_specs if r["eligible"]]
        has_pending_or_failed_sms = any(r["status"] in ("PENDING", "FAILED") for r in sms_eligible)
        all_sms_delivered = bool(sms_eligible) and all(r["status"] == "DELIVERED" for r in sms_eligible)
        can_send_sms = bool(recording_ready and sms_eligible and has_pending_or_failed_sms and sms_configured)

        items.append(
            CompletedCallItem(
                session_id=session.id,
                recording_id=rec.id if rec else None,
                patient_id=patient.id,
                patient_name=f"{patient.first_name} {patient.last_name}".strip(),
                clinician_id=session.clinician_id,
                clinician_name=clinician_name,
                call_date_time=session.created_at,
                duration_seconds=session.duration_seconds or 0,
                direction=session.direction or "OUTBOUND",
                call_type=session.call_type or "MORNING_CHECKIN",
                language_used=session.language_used or "en",
                status=session.status,
                disposition=session.disposition,
                recording_status=effective_status,
                recording_ready=recording_ready,
                recording_error=(rec.error_message if rec else None) or session.recording_error,
                channels=rec.channels if rec else 2,
                captures_both_sides=rec.captures_both_sides if rec else True,
                whatsapp_provider=active_provider,
                whatsapp_configured=wa_configured,
                whatsapp_setup_message=setup_msg,
                can_send_whatsapp=can_send,
                has_pending_or_failed=has_pending_or_failed,
                all_delivered=all_delivered,
                whatsapp_recipients=recipient_models,
                whatsapp_recipient=WhatsAppRecipientInfo(
                    masked_number=patient_spec["masked_number"] if patient_spec else None,
                    number_valid=patient_spec["eligible"] if patient_spec else False,
                    can_share=can_send,
                    validation_error=patient_spec["issue_reason"] if (patient_spec and not patient_spec["eligible"]) else None,
                ),
                sms_provider=active_sms_provider,
                sms_configured=sms_configured,
                sms_setup_message=sms_setup_msg,
                can_send_sms=can_send_sms,
                has_pending_or_failed_sms=has_pending_or_failed_sms,
                all_sms_delivered=all_sms_delivered,
                sms_recipients=sms_models,
                transcript_turns=[
                    CallTranscriptTurnItem(
                        turn_index=tr.turn_index,
                        step_key=tr.step_key,
                        agent_prompt=tr.agent_prompt,
                        patient_reply=tr.patient_audio_transcript,
                        input_method=getattr(tr, "input_method", "voice") or "voice",
                        detected_language=tr.detected_language,
                        offset_seconds=max(
                            0,
                            int((tr.created_at - session.created_at).total_seconds())
                            if (tr.created_at and session.created_at)
                            else 0,
                        ),
                        created_at=tr.created_at,
                    )
                    for tr in turns_by_session.get(session.id, [])
                ],
            )
        )

    return items


@router.get("/patient/{patient_id}/calls", response_model=List[CallSessionResponse])
def get_patient_calls(
    patient_id: str,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    patient = db.get(Patient, patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    stmt = select(CallSession).where(CallSession.patient_id == patient_id).order_by(CallSession.created_at.desc())
    return db.execute(stmt).scalars().all()


@router.post("/sessions/{session_id}/disposition")
def record_disposition(
    session_id: str,
    req: CallDispositionRequest,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)
    try:
        return ConversationService.handle_call_disposition(
            db=db,
            session_id=session_id,
            disposition=req.disposition,
            is_simulation=req.is_simulation,
            notes=req.notes
        )
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))


@router.get("/sessions/{session_id}", response_model=CallSessionResponse)
def get_session(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)
    return session


@router.post("/sessions/{session_id}/audio")
async def upload_call_audio(
    session_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    """
    CV-08: Consent-controlled, idempotent audio upload for completed or in-progress calls.
    Subject to patient recording consent (GV-02). Stores audio in private backend storage
    and keeps exactly ONE CallRecording entry per call session.
    """
    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Call session not found")

    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    consent = db.execute(
        select(Consent).where(Consent.patient_id == session.patient_id)
    ).scalars().first()

    if consent and not consent.call_recording:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Call recording is prohibited because patient withheld recording consent (CV-08, GV-02)."
        )

    file_bytes = b""
    content_type = request.headers.get("content-type", "")
    uploaded_mime = "audio/webm"
    channels = 2
    duration_seconds = session.duration_seconds
    has_mic_audio: Optional[bool] = None
    has_ai_audio: Optional[bool] = None
    captures_both_sides_flag: Optional[bool] = None

    def _parse_opt_bool(raw_val: Any) -> Optional[bool]:
        if raw_val is None:
            return None
        if isinstance(raw_val, bool):
            return raw_val
        s = str(raw_val).strip().lower()
        if s in ("true", "1", "yes"):
            return True
        if s in ("false", "0", "no"):
            return False
        return None

    if "multipart/form-data" in content_type:
        form = await request.form()
        uploaded_file = form.get("audio_file") or form.get("file")
        if uploaded_file and hasattr(uploaded_file, "read"):
            file_bytes = await uploaded_file.read()
            if getattr(uploaded_file, "content_type", None):
                uploaded_mime = uploaded_file.content_type
        if form.get("channels"):
            try:
                channels = int(form.get("channels"))
            except ValueError:
                pass
        if form.get("duration_seconds"):
            try:
                duration_seconds = int(form.get("duration_seconds"))
            except ValueError:
                pass
        has_mic_audio = _parse_opt_bool(form.get("has_mic_audio"))
        has_ai_audio = _parse_opt_bool(form.get("has_ai_audio"))
        captures_both_sides_flag = _parse_opt_bool(form.get("captures_both_sides"))
    elif "application/json" in content_type:
        body = await request.json()
        b64_data = body.get("audio_base64") or body.get("audio_data_base64")
        if b64_data:
            if "," in b64_data:
                b64_data = b64_data.split(",", 1)[1]
            file_bytes = base64.b64decode(b64_data)
        uploaded_mime = body.get("mime_type", uploaded_mime)
        channels = int(body.get("channels", channels))
        has_mic_audio = _parse_opt_bool(body.get("has_mic_audio"))
        has_ai_audio = _parse_opt_bool(body.get("has_ai_audio"))
        captures_both_sides_flag = _parse_opt_bool(body.get("captures_both_sides"))
    else:
        file_bytes = await request.body()

    if not file_bytes:
        raise HTTPException(status_code=400, detail="No audio data received in payload")

    if has_mic_audio is not None and has_ai_audio is not None:
        captures_both_sides = bool(has_mic_audio and has_ai_audio and channels >= 2)
    elif captures_both_sides_flag is not None:
        captures_both_sides = bool(captures_both_sides_flag and channels >= 2)
    else:
        captures_both_sides = channels >= 2

    ext = ".wav" if "wav" in uploaded_mime else (".mp3" if "mpeg" in uploaded_mime or "mp3" in uploaded_mime else ".webm")
    rel_filename = f"{session_id}{ext}"
    audio_path = os.path.join(AUDIO_STORAGE_DIR, rel_filename)
    with open(audio_path, "wb") as f:
        f.write(file_bytes)

    # Idempotent upsert of CallRecording (1:1 per CallSession)
    rec = db.execute(
        select(CallRecording).where(CallRecording.call_session_id == session.id)
    ).scalars().first()

    clinician_id = session.clinician_id
    if not clinician_id and current_user.role in (UserRole.CLINICIAN, UserRole.ADMIN):
        if db.get(UserProfile, current_user.id):
            clinician_id = current_user.id
            session.clinician_id = clinician_id

    if not rec:
        rec = CallRecording(
            call_session_id=session.id,
            patient_id=session.patient_id,
            clinician_id=clinician_id,
            provider="browser_mixed",
            consent_granted=True,
            consent_captured_at=datetime.utcnow(),
        )
        db.add(rec)

    rec.status = "READY"
    rec.consent_granted = True
    if not rec.consent_captured_at:
        rec.consent_captured_at = datetime.utcnow()
    rec.storage_path = rel_filename
    rec.converted_storage_path = None
    rec.meta_media_id = None
    rec.mime_type = uploaded_mime
    rec.file_size_bytes = len(file_bytes)
    rec.duration_seconds = duration_seconds
    rec.channels = channels
    rec.captures_both_sides = captures_both_sides
    rec.error_message = (
        None
        if captures_both_sides
        else "One-sided audio only: patient microphone audio signal was not detected in the mixed stream."
    )
    rec.ready_at = datetime.utcnow()

    session.audio_url = f"/api/v1/conversation/sessions/{session_id}/audio/stream"
    session.recording_status = "READY"
    session.recording_error = None
    db.commit()
    db.refresh(rec)

    log_audit_event(
        db=db,
        event_type="CALL_AUDIO_RECORDED",
        actor_id=current_user.id,
        actor_role=current_user.role.value,
        resource="call_session",
        details={
            "recording_id": rec.id,
            "session_id": session_id,
            "patient_id": session.patient_id,
            "clinician_id": clinician_id,
            "audio_size_bytes": len(file_bytes),
            "channels": channels,
            "captures_both_sides": captures_both_sides,
        },
        patient_id=session.patient_id
    )

    return {
        "success": True,
        "session_id": session_id,
        "recording_id": rec.id,
        "audio_url": session.audio_url,
        "recording_url": f"/api/v1/conversation/recordings/{rec.id}/audio",
        "size_bytes": len(file_bytes),
        "channels": channels,
        "captures_both_sides": captures_both_sides,
        "has_mic_audio": has_mic_audio,
        "has_ai_audio": has_ai_audio,
        "recording_status": "READY",
        "status": "RECORDED"
    }


@router.post("/sessions/{session_id}/recording-failed")
def mark_recording_failed(
    session_id: str,
    req: RecordingFailedRequest,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    """Records a clear recording failure status when audio capture or upload fails."""
    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Call session not found")
    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    rec = db.execute(
        select(CallRecording).where(CallRecording.call_session_id == session.id)
    ).scalars().first()
    if rec and rec.status == "READY":
        return {"session_id": session.id, "recording_id": rec.id, "recording_status": "READY"}

    if not rec:
        rec = CallRecording(
            call_session_id=session.id,
            patient_id=session.patient_id,
            clinician_id=session.clinician_id,
            provider="browser_mixed",
        )
        db.add(rec)

    rec.status = "FAILED"
    rec.error_message = req.error_message
    session.recording_status = "FAILED"
    session.recording_error = req.error_message
    db.commit()
    db.refresh(rec)

    return {
        "session_id": session.id,
        "recording_id": rec.id,
        "recording_status": "FAILED",
        "error_message": req.error_message
    }


@router.post("/sessions/{session_id}/send-whatsapp", response_model=WhatsAppAutomatedSendResponse)
def send_recording_to_whatsapp(
    session_id: str,
    req: Optional[SendWhatsAppRequest] = Body(default=None),
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.CLINICIAN, UserRole.ADMIN]))
):
    """
    Doctor one-click automated WhatsApp delivery using ONLY the selected provider ('vonage' or 'meta'):
    - Looks up patient and authorized caretaker from DB records for this call.
    - Converts audio if needed (e.g., .webm/.wav -> .mp3).
    - For Vonage: builds a short-lived signed HTTPS MP3 URL, verifies reachability, spaces sandbox
      requests >= 1s apart, and stores Vonage message_uuids.
    - For Meta: uploads once to Meta /media and sends via Cloud API.
    - Preserves per-item state to avoid duplicates on repeat clicks and retry only missing items.
    """
    try:
        active_provider = normalize_whatsapp_provider(req.provider if req else None)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))

    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Call session not found.")

    patient = db.get(Patient, session.patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Linked patient not found.")

    verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    if session.status != "COMPLETED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Call must be completed before sending its recording."
        )

    rec = db.execute(
        select(CallRecording).where(CallRecording.call_session_id == session.id)
    ).scalars().first()
    audio_path = _resolve_private_audio_path(session, rec)

    if not rec or rec.status != "READY" or not audio_path:
        status_label = rec.status if rec else session.recording_status
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Recording is not ready to send yet (current status: {status_label})."
        )

    _, wa_configured, setup_msg = get_whatsapp_provider_status(active_provider)
    if not wa_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=setup_msg or "WhatsApp sender setup required."
        )

    try:
        result = dispatch_recording_via_whatsapp(
            db=db,
            session=session,
            patient=patient,
            recording=rec,
            source_audio_path=audio_path,
            storage_dir=AUDIO_STORAGE_DIR,
            provider=active_provider,
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except RuntimeError as re_err:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_redact_sensitive_text(str(re_err)))

    recipient_models = [
        WhatsAppRecipientDeliveryStatus(
            role=r["role"],
            recipient_id=r["recipient_id"],
            name=r["name"],
            relationship=r["relationship"],
            masked_number=r["masked_number"],
            eligible=r["eligible"],
            issue_reason=r["issue_reason"],
            overall_status=r["overall_status"],
            audio_status=r["audio_status"],
            audio_message_id=r.get("audio_message_id"),
            audio_error=r["audio_error"],
            text_status=r["text_status"],
            text_message_id=r.get("text_message_id"),
            text_error=r["text_error"],
        )
        for r in result["recipients"]
    ]
    eligible_models = [m for m in recipient_models if m.eligible]
    if eligible_models and all(m.overall_status == "DELIVERED" for m in eligible_models):
        overall = "DELIVERED"
    elif any(m.overall_status in ("FAILED", "PARTIAL_FAILED") for m in eligible_models):
        overall = "PARTIAL_FAILURE"
    elif eligible_models and all(m.overall_status in ("SENT", "DELIVERED") for m in eligible_models):
        overall = "SENT_AWAITING_DELIVERY"
    else:
        overall = "SENT_AWAITING_DELIVERY"

    log_audit_event(
        db=db,
        event_type="WHATSAPP_CLOUD_RECORDING_DISPATCHED",
        actor_id=current_user.id,
        actor_role=current_user.role.value,
        resource="call_recording",
        details={
            "provider": active_provider,
            "recording_id": rec.id,
            "session_id": session.id,
            "already_sent": result["already_sent"],
            "overall_status": overall,
            "recipients": [
                {
                    "role": m.role,
                    "masked_number": m.masked_number,
                    "audio_status": m.audio_status,
                    "audio_message_id": m.audio_message_id,
                    "text_status": m.text_status,
                    "text_message_id": m.text_message_id,
                }
                for m in recipient_models
            ],
        },
        patient_id=patient.id
    )

    return WhatsAppAutomatedSendResponse(
        session_id=session.id,
        recording_id=rec.id,
        provider=active_provider,
        already_sent=result["already_sent"],
        overall_status=overall,
        summary_text=result["summary_text"],
        recipients=recipient_models,
    )


@router.get("/whatsapp/webhook")
def verify_whatsapp_webhook(
    hub_mode: Optional[str] = Query(None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(None, alias="hub.challenge"),
):
    """Meta WhatsApp Cloud API webhook verification handshake."""
    expected_token = (settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN or "").strip()
    if not expected_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WHATSAPP_WEBHOOK_VERIFY_TOKEN is not configured."
        )
    if hub_mode == "subscribe" and hub_verify_token == expected_token and hub_challenge is not None:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Webhook verification failed.")


@router.post("/whatsapp/webhook")
async def receive_whatsapp_webhook(
    request: Request,
    db: Session = Depends(get_db),
):
    """Receives Meta WhatsApp Cloud API delivery/read/failed status webhooks."""
    raw_body = await request.body()
    sig_header = request.headers.get("X-Hub-Signature-256")
    if not verify_meta_webhook_signature(raw_body, sig_header):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid webhook signature.")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid webhook JSON payload.")

    updated_count = process_whatsapp_webhook_payload(db, payload)
    return {"status": "ok", "updated": updated_count}


@router.post("/vonage/webhook")
async def receive_vonage_whatsapp_webhook(
    request: Request,
    db: Session = Depends(get_db),
):
    """Receives Vonage Messages API status callbacks (`submitted`, `delivered`, `read`, `failed`)."""
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid Vonage webhook JSON payload.")

    updated_count = process_vonage_webhook_payload(db, payload)
    return {"status": "ok", "updated": updated_count}


@router.api_route("/whatsapp/media/{recording_id}/audio.mp3", methods=["GET", "HEAD"])
def serve_signed_whatsapp_audio(
    recording_id: str,
    token: str = Query(...),
    db: Session = Depends(get_db),
):
    """
    Short-lived HMAC-signed MP3 download route strictly for external WhatsApp media fetchers (Vonage).
    Enforces token signature, expiration, recording ID match, READY state, and recording consent.
    Never leaks signed URL tokens into audit logs.
    """
    claims = verify_signed_media_token(token, recording_id)
    if not claims:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or expired signed media token.",
        )

    rec = db.get(CallRecording, recording_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Call recording not found.")

    session = db.get(CallSession, rec.call_session_id)
    if not session or claims.get("sess_id") != session.id:
        raise HTTPException(status_code=403, detail="Signed media token does not match call session.")

    consent = db.execute(
        select(Consent).where(Consent.patient_id == rec.patient_id)
    ).scalars().first()
    if consent and not consent.call_recording:
        raise HTTPException(status_code=403, detail="Recording consent was declined for this call.")

    if rec.status != "READY":
        raise HTTPException(status_code=409, detail="Recording is not ready yet.")

    source_path = _resolve_private_audio_path(session, rec)
    if not source_path:
        raise HTTPException(status_code=404, detail="Recording audio file not found in private storage.")

    mp3_path, mime_type, _bytes = ensure_whatsapp_supported_audio(source_path, rec, AUDIO_STORAGE_DIR, db)
    if mime_type != "audio/mpeg" or not os.path.isfile(mp3_path):
        raise HTTPException(status_code=500, detail="Converted MP3 recording is unavailable.")

    return FileResponse(
        mp3_path,
        media_type="audio/mpeg",
        filename=f"recording_{rec.id}.mp3",
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/sessions/{session_id}/send-sms", response_model=SmsLinkSendResponse)
def send_recording_link_via_sms(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(require_roles([UserRole.CLINICIAN, UserRole.ADMIN])),
):
    """
    Doctor action: sends an expiring neutral HTTPS playback link via SMS independently
    to eligible consented patient and authorized caretaker recipients.
    """
    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Call session not found.")
    patient = db.get(Patient, session.patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Linked patient not found.")

    verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    if session.status != "COMPLETED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Call must be completed before sending its recording link.",
        )

    rec = db.execute(
        select(CallRecording).where(CallRecording.call_session_id == session.id)
    ).scalars().first()
    audio_path = _resolve_private_audio_path(session, rec)
    if not rec or rec.status != "READY" or not audio_path:
        status_label = rec.status if rec else session.recording_status
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Recording is not ready to share yet (current status: {status_label}).",
        )

    active_provider, sms_configured, setup_msg = get_sms_provider_status()
    if not sms_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=setup_msg or "SMS sender setup required.",
        )

    try:
        result = dispatch_recording_link_via_sms(
            db=db,
            session=session,
            patient=patient,
            recording=rec,
            provider=active_provider,
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except RuntimeError as re_err:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_redact_sms_secrets(str(re_err)))

    recipient_models = [
        SmsRecipientDeliveryStatus(
            role=r["role"],
            recipient_id=r["recipient_id"],
            name=r["name"],
            relationship=r["relationship"],
            masked_number=r["masked_number"],
            eligible=r["eligible"],
            issue_reason=r["issue_reason"],
            status=r["status"],
            message_id=r.get("message_id"),
            error=r.get("error"),
        )
        for r in result["recipients"]
    ]
    eligible_models = [m for m in recipient_models if m.eligible]
    if eligible_models and all(m.status == "DELIVERED" for m in eligible_models):
        overall = "DELIVERED"
    elif any(m.status == "FAILED" for m in eligible_models):
        overall = "PARTIAL_FAILURE" if any(m.status in ("SENT", "DELIVERED") for m in eligible_models) else "FAILED"
    else:
        overall = "SENT_AWAITING_DELIVERY"

    log_audit_event(
        db=db,
        event_type="SMS_RECORDING_LINK_DISPATCHED",
        actor_id=current_user.id,
        actor_role=current_user.role.value,
        resource="call_recording",
        details={
            "provider": result["provider"],
            "recording_id": rec.id,
            "session_id": session.id,
            "already_sent": result["already_sent"],
            "overall_status": overall,
            "recipients": [
                {"role": m.role, "masked_number": m.masked_number, "status": m.status, "message_id": m.message_id}
                for m in recipient_models
            ],
        },
        patient_id=patient.id,
    )

    return SmsLinkSendResponse(
        session_id=session.id,
        recording_id=rec.id,
        provider=result["provider"],
        already_sent=result["already_sent"],
        overall_status=overall,
        recipients=recipient_models,
    )


@router.post("/sms/webhook")
async def receive_sms_status_webhook(request: Request, db: Session = Depends(get_db)):
    """Receives SMS provider delivery receipts (`delivered`, `failed`, etc.)."""
    payload: Dict[str, Any] = {}
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
    else:
        form = await request.form()
        payload = {k: v for k, v in form.items()}
    if not payload:
        payload = dict(request.query_params)
    updated = process_sms_webhook_payload(db, payload)
    return {"status": "ok", "updated": updated}


@router.get("/sms-access/{recording_id}", response_model=SmsRecordingAccessMetadataResponse)
def get_sms_recording_access_metadata(
    recording_id: str,
    token: str = Query(...),
    db: Session = Depends(get_db),
):
    """
    Pre-verification step for SMS link recipients. Never exposes patient names, diagnoses,
    or clinical details until recipient verification succeeds.
    """
    claims = verify_sms_recording_link_token(token, recording_id)
    if not claims:
        raise HTTPException(status_code=403, detail="Invalid or expired SMS recording access link.")

    rec = db.get(CallRecording, recording_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Recording not found.")
    session = db.get(CallSession, rec.call_session_id)
    patient = db.get(Patient, rec.patient_id)
    if not session or not patient or claims.get("sess_id") != session.id:
        raise HTTPException(status_code=403, detail="Access token does not match call session.")

    facility = db.get(Facility, patient.facility_id) if patient.facility_id else None
    masked_hint: Optional[str] = None
    if claims.get("role") == "CARETAKER":
        cg = db.get(Caregiver, claims.get("recip_id"))
        if cg:
            masked_hint = mask_phone_number(cg.phone or "")
    else:
        masked_hint = mask_phone_number(patient.phone or "")

    return SmsRecordingAccessMetadataResponse(
        recording_id=rec.id,
        is_ready=(rec.status == "READY"),
        status=rec.status,
        recipient_role=str(claims.get("role") or "PATIENT"),
        masked_number_hint=masked_hint,
        facility_name=facility.name if facility else "Care Center",
        expires_at=datetime.utcfromtimestamp(int(claims.get("exp") or 0)),
    )


@router.post("/sms-access/{recording_id}/verify", response_model=SmsVerifyAccessResponse)
def verify_sms_recording_recipient(
    recording_id: str,
    req: SmsVerifyAccessRequest,
    db: Session = Depends(get_db),
):
    """
    Verifies the recipient's phone last-4 digits AND patient date of birth before minting
    a short-lived verified audio playback token. Supports authorized caretakers directly.
    """
    claims = verify_sms_recording_link_token(req.token, recording_id)
    if not claims:
        raise HTTPException(status_code=403, detail="Invalid or expired SMS recording access link.")

    rec = db.get(CallRecording, recording_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Recording not found.")
    session = db.get(CallSession, rec.call_session_id)
    patient = db.get(Patient, rec.patient_id)
    if not session or not patient or claims.get("sess_id") != session.id:
        raise HTTPException(status_code=403, detail="Access token does not match call session.")

    entered_last4 = "".join(ch for ch in (req.phone_last4 or "") if ch.isdigit())
    entered_dob = (req.date_of_birth or "").strip()
    patient_dob = patient.dob.isoformat() if patient.dob else ""
    if len(entered_last4) != 4 or not patient_dob or entered_dob != patient_dob:
        raise HTTPException(status_code=403, detail="Verification details do not match recipient records.")

    role = str(claims.get("role") or "PATIENT")
    recip_id = str(claims.get("recip_id") or "")
    recipient_label = f"{patient.first_name} {patient.last_name}".strip() or "Patient"

    consent = db.execute(select(Consent).where(Consent.patient_id == patient.id)).scalars().first()
    if role == "CARETAKER":
        if consent is not None and not consent.caregiver_disclosure:
            raise HTTPException(status_code=403, detail="Caretaker disclosure consent is not enabled.")
        cg = db.get(Caregiver, recip_id)
        if not cg or cg.patient_id != patient.id or not cg.is_authorized:
            raise HTTPException(status_code=403, detail="Caretaker authorization could not be verified.")
        channels = [str(c).upper() for c in (cg.consented_channels or [])]
        if "SMS" not in channels:
            raise HTTPException(status_code=403, detail="Caretaker SMS consent is not enabled.")
        cg_digits = "".join(ch for ch in (cg.phone or "") if ch.isdigit())
        if not cg_digits.endswith(entered_last4):
            raise HTTPException(status_code=403, detail="Verification details do not match recipient records.")
        recipient_label = f"{cg.name} ({cg.relationship})"
    else:
        if consent is not None and not consent.voice_contact:
            raise HTTPException(status_code=403, detail="Patient contact consent is not active.")
        if recip_id and recip_id != patient.id:
            raise HTTPException(status_code=403, detail="Recipient mismatch.")
        p_digits = "".join(ch for ch in (patient.phone or "") if ch.isdigit())
        if not p_digits.endswith(entered_last4):
            raise HTTPException(status_code=403, detail="Verification details do not match recipient records.")

    audio_token = create_sms_verified_audio_token(
        recording_id=rec.id,
        session_id=session.id,
        recipient_role=role,
        recipient_id=recip_id,
        expires_in_seconds=600,
    )
    facility = db.get(Facility, patient.facility_id) if patient.facility_id else None
    doc_user = db.get(UserProfile, rec.clinician_id) if rec.clinician_id else None
    clinician_name = (doc_user.full_name if doc_user else None) or patient.treating_doctor_name or "Attending Clinician"

    return SmsVerifyAccessResponse(
        verified=True,
        access_token=audio_token,
        recording_id=rec.id,
        recipient_role=role,
        recipient_label=recipient_label,
        facility_name=facility.name if facility else "Care Center",
        clinician_name=clinician_name,
        call_date_time=session.created_at,
        duration_seconds=session.duration_seconds or 0,
        captures_both_sides=bool(rec.captures_both_sides),
        is_ready=(rec.status == "READY"),
        error_message=rec.error_message,
    )


@router.get("/sms-access/{recording_id}/audio")
def stream_verified_sms_recording_audio(
    recording_id: str,
    request: Request,
    access_token: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """
    Private audio playback endpoint for SMS recipients after verification (or matching authenticated patient).
    """
    rec = db.get(CallRecording, recording_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Call recording not found.")
    session = db.get(CallSession, rec.call_session_id)
    patient = db.get(Patient, rec.patient_id)
    if not session or not patient:
        raise HTTPException(status_code=404, detail="Call session not found.")

    authorized = False
    if access_token:
        vclaims = verify_sms_verified_audio_token(access_token, recording_id)
        if vclaims and vclaims.get("sess_id") == session.id:
            authorized = True

    if not authorized:
        auth_header = request.headers.get("authorization") or ""
        if auth_header.lower().startswith("bearer "):
            bearer = auth_header.split(" ", 1)[1].strip()
            payload = verify_jwt_token(bearer)
            if payload and payload.get("typ") not in ("SIGNED_MEDIA", "SMS_RECORDING_LINK", "SMS_VERIFIED_AUDIO"):
                role_str = str(payload.get("role") or "").upper()
                if role_str == "PATIENT" and payload.get("patient_id") == patient.id:
                    authorized = True
                elif role_str in ("ADMIN", "CLINICIAN"):
                    if role_str == "ADMIN" or not payload.get("facility_id") or payload.get("facility_id") == patient.facility_id:
                        authorized = True

    if not authorized:
        raise HTTPException(status_code=403, detail="Recipient verification is required to stream this recording.")

    if rec.status != "READY":
        raise HTTPException(status_code=409, detail="Recording is not ready yet.")

    audio_path = _resolve_private_audio_path(session, rec)
    if not audio_path or not os.path.isfile(audio_path):
        raise HTTPException(status_code=404, detail="Recording audio file not found.")

    return FileResponse(
        audio_path,
        media_type=rec.mime_type or "audio/webm",
        filename=f"sms_recording_{rec.id}.webm",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/recordings/{recording_id}")
def get_recording_details(
    recording_id: str,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    """
    Private recording metadata endpoint for the intended patient or authorized clinician/admin.
    Strictly enforces RBAC & patient isolation (HTTP 403 for any other patient).
    """
    rec = db.get(CallRecording, recording_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Call recording not found.")

    patient = db.get(Patient, rec.patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient record not found.")

    verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    session = db.get(CallSession, rec.call_session_id)
    audio_path = _resolve_private_audio_path(session, rec) if session else None

    effective_status = rec.status
    if effective_status == "READY" and not audio_path:
        effective_status = "FAILED"

    clinician_name = None
    if rec.clinician_id:
        doc_user = db.get(UserProfile, rec.clinician_id)
        clinician_name = doc_user.full_name if doc_user else None
    if not clinician_name:
        clinician_name = patient.treating_doctor_name

    facility = db.get(Facility, patient.facility_id) if patient.facility_id else None

    return {
        "recording_id": rec.id,
        "call_session_id": rec.call_session_id,
        "status": effective_status,
        "is_ready": effective_status == "READY" and audio_path is not None,
        "call_date_time": session.created_at.isoformat() if session else rec.created_at.isoformat(),
        "duration_seconds": rec.duration_seconds or (session.duration_seconds if session else 0) or 0,
        "call_type": session.call_type if session else "CHECKIN",
        "language_used": session.language_used if session else "en",
        "channels": rec.channels,
        "captures_both_sides": rec.captures_both_sides,
        "mime_type": rec.mime_type,
        "error_message": rec.error_message or (session.recording_error if session else None),
        "clinician_name": clinician_name or "Care Team Clinician",
        "facility_name": facility.name if facility else "Apex Care Center",
        "patient_first_name": patient.first_name,
        "audio_endpoint": f"/api/v1/conversation/recordings/{rec.id}/audio"
    }


@router.get("/recordings/{recording_id}/audio")
def stream_recording_audio(
    recording_id: str,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    """
    Private authenticated audio streaming endpoint by opaque recording ID.
    Enforces strict patient/clinician authorization on every audio fetch.
    """
    rec = db.get(CallRecording, recording_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Call recording not found.")

    patient = db.get(Patient, rec.patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient record not found.")

    verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    if rec.status == "CONSENT_DECLINED":
        raise HTTPException(status_code=403, detail="Recording consent was declined for this call.")
    if rec.status in ("PENDING", "RECORDING", "PROCESSING"):
        raise HTTPException(status_code=409, detail="Recording is still processing.")
    if rec.status == "FAILED":
        raise HTTPException(status_code=404, detail=rec.error_message or "Recording failed.")

    session = db.get(CallSession, rec.call_session_id)
    audio_path = _resolve_private_audio_path(session, rec) if session else None
    if not audio_path:
        raise HTTPException(status_code=404, detail="Recording audio file not found in private storage.")

    log_audit_event(
        db=db,
        event_type="CALL_AUDIO_ACCESSED",
        actor_id=current_user.id,
        actor_role=current_user.role.value,
        resource="call_recording",
        details={
            "recording_id": rec.id,
            "session_id": rec.call_session_id,
            "patient_id": rec.patient_id
        },
        patient_id=rec.patient_id
    )

    ext = os.path.splitext(audio_path)[1] or ".webm"
    return FileResponse(
        audio_path,
        media_type=rec.mime_type or "audio/webm",
        filename=f"recording_{rec.id}{ext}",
        headers={"Cache-Control": "private, no-store"}
    )


@router.get("/sessions/{session_id}/audio")
@router.get("/sessions/{session_id}/audio/stream")
def stream_call_audio(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: AuthUser = Depends(get_current_user)
):
    """
    CV-08: Authenticated audio streaming by session ID for authorized clinicians or the patient.
    """
    session = db.get(CallSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Call session not found")

    patient = db.get(Patient, session.patient_id)
    if patient:
        verify_patient_access(patient.id, current_user, patient.facility_id, db=db)

    rec = db.execute(
        select(CallRecording).where(CallRecording.call_session_id == session_id)
    ).scalars().first()
    audio_path = _resolve_private_audio_path(session, rec)
    if not audio_path:
        raise HTTPException(status_code=404, detail="Audio recording file not found on disk")

    log_audit_event(
        db=db,
        event_type="CALL_AUDIO_ACCESSED",
        actor_id=current_user.id,
        actor_role=current_user.role.value,
        resource="call_session",
        details={
            "session_id": session_id,
            "patient_id": session.patient_id
        },
        patient_id=session.patient_id
    )

    ext = os.path.splitext(audio_path)[1] or ".webm"
    return FileResponse(
        audio_path,
        media_type=(rec.mime_type if rec else None) or "audio/webm",
        filename=f"call_{session_id}{ext}",
        headers={"Cache-Control": "private, no-store"}
    )
