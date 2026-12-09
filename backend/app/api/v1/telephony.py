import os
import base64
from datetime import datetime
from typing import Optional
import httpx
from fastapi import APIRouter, Depends, Request, Response, Form, Query
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.core.database import get_db
from app.core.config import settings
from app.core.audit import log_audit_event
from app.services.telephony.twilio_adapter import TwilioCallChannel
from app.services.conversation_service import ConversationService
from app.services.speech_service import speech_service
from app.models.conversation import CallSession, CallRecording
from app.models.patient import Consent

router = APIRouter(prefix="/telephony", tags=["Telephony Provider Integration"])

twilio_channel = TwilioCallChannel()

AUDIO_STORAGE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "uploads",
    "audio_recordings"
)
os.makedirs(AUDIO_STORAGE_DIR, exist_ok=True)


@router.post("/twilio/webhook")
async def twilio_webhook(
    request: Request,
    session_id: Optional[str] = Query(None),
    lang: Optional[str] = Query("en"),
    SpeechResult: Optional[str] = Form(None),
    CallSid: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    """
    Twilio Voice Webhook: receives speech input from <Gather> and returns dynamic TwiML.
    """
    if not session_id:
        twiml = await twilio_channel.generate_response(
            session_id="new_session",
            prompt_text="Hello, this is your AI Care Companion. With your consent, this call may be recorded for your care team.",
            language=lang or "en",
            gather_speech=True
        )
        return Response(content=twiml, media_type="application/xml")

    session = db.get(CallSession, session_id)
    if session and CallSid and not session.provider_call_sid:
        session.provider_call_sid = CallSid
        db.commit()

    user_speech = SpeechResult or ""
    result = ConversationService.process_turn(
        db=db,
        session_id=session_id,
        user_speech=user_speech
    )

    twiml = await twilio_channel.generate_response(
        session_id=session_id,
        prompt_text=result["agent_prompt_text"],
        language=result["language"],
        gather_speech=not result["is_completed"],
        next_step=result.get("next_step_key")
    )
    return Response(content=twiml, media_type="application/xml")


@router.post("/twilio/status")
async def twilio_status_callback(
    request: Request,
    session_id: Optional[str] = Query(None),
    CallStatus: Optional[str] = Form(None),
    CallDuration: Optional[int] = Form(0),
    CallSid: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    """
    Twilio Call Status Webhook: tracks initiated, ringing, answered, completed, busy, no-answer.
    If the call finishes before the recording webhook arrives, marks recording_status='PROCESSING'.
    """
    session = None
    if session_id:
        session = db.get(CallSession, session_id)
    elif CallSid:
        session = db.execute(
            select(CallSession).where(CallSession.provider_call_sid == CallSid)
        ).scalars().first()

    if session:
        if CallSid and not session.provider_call_sid:
            session.provider_call_sid = CallSid
        status_map = {
            "completed": "COMPLETED",
            "busy": "BUSY",
            "no-answer": "NO_ANSWER",
            "failed": "UNREACHABLE",
            "canceled": "DECLINED"
        }
        normalized = (CallStatus or "").lower()
        session.disposition = status_map.get(normalized, session.disposition or "PARTIAL")
        session.status = "COMPLETED" if normalized == "completed" else ("IN_PROGRESS" if normalized in ("initiated", "ringing", "in-progress", "answered") else "FAILED")
        session.duration_seconds = CallDuration or session.duration_seconds

        if normalized == "completed":
            rec = db.execute(
                select(CallRecording).where(CallRecording.call_session_id == session.id)
            ).scalars().first()
            consent = db.execute(
                select(Consent).where(Consent.patient_id == session.patient_id)
            ).scalars().first()
            consent_ok = bool(consent and consent.call_recording)
            if rec and rec.status not in ("READY", "FAILED", "CONSENT_DECLINED"):
                rec.status = "PROCESSING" if consent_ok else "CONSENT_DECLINED"
                session.recording_status = rec.status
            elif not rec and consent_ok and session.recording_status in ("NONE", "RECORDING"):
                session.recording_status = "PROCESSING"

        db.commit()

    return {"status": "ok"}


@router.post("/twilio/recording-status")
async def twilio_recording_status_callback(
    request: Request,
    session_id: Optional[str] = Query(None),
    CallSid: Optional[str] = Form(None),
    RecordingSid: Optional[str] = Form(None),
    RecordingStatus: Optional[str] = Form(None),
    RecordingUrl: Optional[str] = Form(None),
    RecordingDuration: Optional[int] = Form(None),
    RecordingChannels: Optional[int] = Form(2),
    ErrorCode: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    """
    Twilio Recording Status Callback:
    - Idempotent: keeps ONE CallRecording entry per CallSession even if Twilio retries/duplicates the webhook.
    - Enforces patient call_recording consent before saving.
    - Downloads audio privately using server-side credentials (never exposed) and stores in local private storage.
    """
    session = None
    if session_id:
        session = db.get(CallSession, session_id)
    if not session and CallSid:
        session = db.execute(
            select(CallSession).where(CallSession.provider_call_sid == CallSid)
        ).scalars().first()

    if not session:
        return {"status": "ignored", "reason": "session_not_found"}

    # Deduplicate by existing CallRecording for this session OR provider_recording_sid
    existing_rec = db.execute(
        select(CallRecording).where(CallRecording.call_session_id == session.id)
    ).scalars().first()

    if existing_rec and RecordingSid and existing_rec.provider_recording_sid == RecordingSid and existing_rec.status == "READY":
        return {"status": "already_recorded", "recording_id": existing_rec.id}

    if RecordingSid:
        dup_by_sid = db.execute(
            select(CallRecording).where(CallRecording.provider_recording_sid == RecordingSid)
        ).scalars().first()
        if dup_by_sid and dup_by_sid.status == "READY":
            return {"status": "already_recorded", "recording_id": dup_by_sid.id}

    consent = db.execute(
        select(Consent).where(Consent.patient_id == session.patient_id)
    ).scalars().first()
    if consent and not consent.call_recording:
        if existing_rec:
            existing_rec.status = "CONSENT_DECLINED"
            existing_rec.consent_granted = False
            existing_rec.error_message = "Patient withheld recording consent."
        session.recording_status = "CONSENT_DECLINED"
        db.commit()
        return {"status": "consent_declined"}

    rec = existing_rec or CallRecording(
        call_session_id=session.id,
        patient_id=session.patient_id,
        clinician_id=session.clinician_id,
        provider="twilio",
        consent_granted=True,
        consent_captured_at=datetime.utcnow(),
    )
    if not existing_rec:
        db.add(rec)

    rec.provider = "twilio"
    rec.provider_call_sid = CallSid or rec.provider_call_sid or session.provider_call_sid
    if RecordingSid:
        rec.provider_recording_sid = RecordingSid

    norm_status = (RecordingStatus or "").lower()

    if norm_status in ("in-progress", "processing"):
        rec.status = "PROCESSING"
        session.recording_status = "PROCESSING"
        db.commit()
        return {"status": "processing", "recording_id": rec.id}

    if norm_status in ("failed", "absent"):
        err_msg = f"Provider recording {norm_status}" + (f" (code {ErrorCode})" if ErrorCode else "")
        rec.status = "FAILED"
        rec.error_message = err_msg
        session.recording_status = "FAILED"
        session.recording_error = err_msg
        db.commit()
        return {"status": "failed", "recording_id": rec.id, "error": err_msg}

    if norm_status == "completed" and RecordingUrl:
        try:
            download_url = RecordingUrl if RecordingUrl.endswith((".mp3", ".wav")) else f"{RecordingUrl}.mp3"
            auth = (
                (settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
                if twilio_channel.has_real_credentials()
                else None
            )
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                resp = await client.get(download_url, auth=auth)
                resp.raise_for_status()
                audio_bytes = resp.content

            if not audio_bytes:
                raise ValueError("Downloaded empty recording from provider")

            ext = ".wav" if download_url.endswith(".wav") else ".mp3"
            mime = "audio/wav" if ext == ".wav" else "audio/mpeg"
            rel_name = f"{session.id}{ext}"
            target_path = os.path.join(AUDIO_STORAGE_DIR, rel_name)
            with open(target_path, "wb") as f:
                f.write(audio_bytes)

            rec.status = "READY"
            rec.storage_path = rel_name
            rec.mime_type = mime
            rec.file_size_bytes = len(audio_bytes)
            rec.duration_seconds = RecordingDuration or session.duration_seconds
            rec.channels = int(RecordingChannels or 2)
            rec.captures_both_sides = rec.channels >= 2
            rec.error_message = None
            rec.ready_at = datetime.utcnow()

            session.recording_status = "READY"
            session.recording_error = None
            session.audio_url = f"/api/v1/conversation/recordings/{rec.id}/audio"
            db.commit()

            log_audit_event(
                db=db,
                event_type="CALL_AUDIO_RECORDED",
                actor_id="TWILIO_WEBHOOK",
                actor_role="SYSTEM",
                resource="call_recording",
                details={
                    "recording_id": rec.id,
                    "session_id": session.id,
                    "channels": rec.channels,
                    "size_bytes": len(audio_bytes)
                },
                patient_id=session.patient_id
            )
            return {"status": "ready", "recording_id": rec.id}
        except Exception as exc:
            err_msg = f"Failed to fetch private recording from provider: {type(exc).__name__}"
            rec.status = "FAILED"
            rec.error_message = err_msg
            session.recording_status = "FAILED"
            session.recording_error = err_msg
            db.commit()
            return {"status": "failed", "recording_id": rec.id, "error": err_msg}

    return {"status": "ignored", "recording_status": norm_status}


@router.get("/audio-stream")
async def get_synthetic_audio(
    lang: str = "en",
    text: Optional[str] = None
):
    """
    Audio generation endpoint for browser testing and speech verification.
    """
    if text:
        audio_bytes, media_type = speech_service.synthesize_audio_bytes(text, language=lang)
        return Response(content=audio_bytes, media_type=media_type)
    silent_mp3_base64 = "SUQzBAAAAAAAI1RTU0UAAAAPAAADTGF2ZjU4Ljc2LjEwMAAAAAAAAAAAAAAA//OEAAAAAAAAAAAAAAAAAAAAAAAASW5mbwAAAA8AAAAFAAAAZgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=="
    return Response(content=base64.b64decode(silent_mp3_base64), media_type="audio/mp3")
