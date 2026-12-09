import logging
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.phone_utils import mask_phone_number, validate_international_whatsapp_number
from app.core.security import create_sms_recording_link_token
from app.models.conversation import CallRecording, CallSession, SmsRecordingDispatch
from app.models.patient import Caregiver, Consent, Patient
from app.services.whatsapp_service import _get_effective_public_base_url, _get_session_lock, is_public_https_url

logger = logging.getLogger("care-companion.sms")

SUPPORTED_SMS_PROVIDERS = ("vonage", "twilio")
SMS_SENT_OR_DELIVERED = {"SENT", "DELIVERED"}


def normalize_sms_provider(provider: Optional[str] = None) -> str:
    raw = (provider if provider is not None else settings.SMS_PROVIDER or "vonage").strip().lower()
    if raw not in SUPPORTED_SMS_PROVIDERS:
        raise ValueError(f"Unsupported SMS provider '{raw}'. Choose 'vonage' or 'twilio'.")
    return raw


def _get_sms_public_base_url() -> str:
    explicit = (settings.SMS_PUBLIC_BASE_URL or "").strip().rstrip("/")
    if explicit:
        return explicit
    return _get_effective_public_base_url().strip().rstrip("/")


def _redact_sms_secrets(message: Optional[str]) -> str:
    if not message:
        return ""
    sanitized = re.sub(r"([?&]token=)[^&\s\"']+", r"\1[REDACTED]", str(message), flags=re.IGNORECASE)
    for secret in (
        settings.VONAGE_API_KEY,
        settings.VONAGE_API_SECRET,
        settings.TWILIO_ACCOUNT_SID,
        settings.TWILIO_AUTH_TOKEN,
    ):
        val = (secret or "").strip()
        if val:
            sanitized = sanitized.replace(val, "[REDACTED]")
    return sanitized


def get_sms_provider_status(provider: Optional[str] = None) -> Tuple[str, bool, Optional[str]]:
    """
    Checks whether live SMS recording-link sending is enabled and backed by approved credentials/HTTPS link origin.
    Never treats mock or deferred simulation as live SMS delivery.
    """
    active = normalize_sms_provider(provider)
    if not settings.SMS_ENABLED:
        if active == "twilio":
            return (
                active,
                False,
                "SMS sender setup required: set SMS_ENABLED=true with a funded Twilio account (or approved India DLT header/route), TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, SMS_FROM, and SMS_PUBLIC_BASE_URL in backend/.env.",
            )
        return (
            active,
            False,
            "SMS sender setup required: Vonage free trial / domestic India SMS requires paid credit, ILDO transactional approval or TRAI DLT registration, plus SMS_ENABLED=true and SMS_PUBLIC_BASE_URL in backend/.env.",
        )

    pub_ok, _base, pub_err = is_public_https_url(_get_sms_public_base_url())
    if not pub_ok:
        return active, False, pub_err or "SMS_PUBLIC_BASE_URL (https://) must be configured for SMS playback links."

    if active == "vonage":
        has_creds = bool((settings.VONAGE_API_KEY or "").strip()) and bool((settings.VONAGE_API_SECRET or "").strip())
        if not has_creds:
            return (
                active,
                False,
                "SMS sender setup required: set VONAGE_API_KEY, VONAGE_API_SECRET, SMS_ENABLED=true, and SMS_FROM in backend/.env.",
            )
        return active, True, None

    sid = (settings.TWILIO_ACCOUNT_SID or "").strip()
    token = (settings.TWILIO_AUTH_TOKEN or "").strip()
    sender = (settings.SMS_FROM or settings.TWILIO_PHONE_NUMBER or "").strip()
    if not sid or sid.startswith("AC_demo") or not token or token == "demo_auth_token" or not sender:
        return (
            active,
            False,
            "SMS sender setup required: set real TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, SMS_FROM, and SMS_ENABLED=true in backend/.env.",
        )
    return active, True, None


def _select_sms_caregiver_candidate(
    caregivers: List[Caregiver],
    consent: Optional[Consent],
) -> Tuple[Optional[Caregiver], bool, Optional[str], Optional[str], Optional[str]]:
    if not caregivers:
        return None, False, None, None, "No caretaker is listed on this patient's record."

    if consent is not None and not consent.caregiver_disclosure:
        first_cg = caregivers[0]
        raw_first = (first_cg.phone or "").strip()
        return first_cg, False, None, mask_phone_number(raw_first), (
            "Patient consent for caretaker disclosure is not granted."
        )

    best_invalid: Optional[Tuple[Caregiver, Optional[str], str]] = None
    for cg in caregivers:
        raw_num = (cg.phone or "").strip()
        masked = mask_phone_number(raw_num)
        if not cg.is_authorized:
            if not best_invalid:
                best_invalid = (cg, masked, "Caretaker is marked as unauthorized.")
            continue
        channels = [str(c).upper() for c in (cg.consented_channels or [])]
        if "SMS" not in channels:
            if not best_invalid:
                best_invalid = (cg, masked, "Caretaker has not consented to SMS notifications.")
            continue
        valid, digits, err = validate_international_whatsapp_number(cg.phone, None, subject_label="Caretaker SMS")
        if valid and digits:
            return cg, True, digits, masked, None
        best_invalid = (cg, masked, err or "Caretaker SMS phone number is invalid.")

    assert best_invalid is not None
    cg, masked, issue = best_invalid
    return cg, False, None, masked, issue


def evaluate_sms_recipients_from_prefetched(
    patient: Patient,
    consent: Optional[Consent],
    caregivers: List[Caregiver],
    dispatches: List[SmsRecordingDispatch],
) -> List[Dict[str, Any]]:
    by_role = {d.recipient_role: d for d in dispatches}
    results: List[Dict[str, Any]] = []

    patient_name = f"{patient.first_name} {patient.last_name}".strip() or "Patient"
    p_raw = (patient.phone or "").strip()
    p_masked = mask_phone_number(p_raw)
    if consent is not None and not consent.voice_contact:
        p_valid, p_digits, p_err = False, None, "Patient consent for phone/SMS contact is not granted."
    else:
        p_valid, p_digits, p_err = validate_international_whatsapp_number(
            patient.phone, None, subject_label="Patient SMS"
        )
    p_disp = by_role.get("PATIENT")
    results.append({
        "role": "PATIENT",
        "recipient_id": patient.id,
        "name": patient_name,
        "relationship": "Patient",
        "masked_number": p_masked,
        "digits_only": p_digits,
        "eligible": p_valid,
        "issue_reason": p_err,
        "status": p_disp.status if p_disp else ("PENDING" if p_valid else "SKIPPED"),
        "message_id": p_disp.provider_message_id if p_disp else None,
        "error": p_disp.error_message if p_disp else None,
        "dispatch": p_disp,
    })

    cg, cg_valid, cg_digits, cg_masked, cg_err = _select_sms_caregiver_candidate(caregivers, consent)
    cg_disp = by_role.get("CARETAKER")
    results.append({
        "role": "CARETAKER",
        "recipient_id": cg.id if cg else None,
        "name": cg.name if cg else "No Caretaker Assigned",
        "relationship": cg.relationship if cg else "Caretaker",
        "masked_number": cg_masked,
        "digits_only": cg_digits,
        "eligible": cg_valid,
        "issue_reason": cg_err,
        "status": cg_disp.status if cg_disp else ("PENDING" if cg_valid else "SKIPPED"),
        "message_id": cg_disp.provider_message_id if cg_disp else None,
        "error": cg_disp.error_message if cg_disp else None,
        "dispatch": cg_disp,
    })
    return results


def _build_neutral_sms_body(access_url: str) -> str:
    """Short, neutral SMS containing zero patient names, diagnoses, or clinical details."""
    return (
        "AI Care Companion: A care call recording is ready. "
        f"Open to verify your identity and listen (link expires in 24h): {access_url}"
    )


def _send_via_vonage_sms(client: httpx.Client, to_digits: str, text_body: str) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
    sender = (settings.SMS_FROM or "CareCompanion").strip()[:11] or "CareComp"
    resp = client.post(
        "https://rest.nexmo.com/sms/json",
        data={
            "api_key": settings.VONAGE_API_KEY.strip(),
            "api_secret": settings.VONAGE_API_SECRET.strip(),
            "from": sender,
            "to": to_digits,
            "text": text_body,
        },
        timeout=20.0,
    )
    if resp.status_code >= 400:
        return False, None, str(resp.status_code), f"Vonage SMS API returned HTTP {resp.status_code}."
    try:
        body = resp.json()
    except Exception:
        return False, None, "INVALID_RESPONSE", "Vonage SMS API returned invalid JSON."
    msgs = body.get("messages") or []
    first = msgs[0] if msgs else {}
    if str(first.get("status")) == "0":
        return True, first.get("message-id"), None, None
    err_code = str(first.get("status") or resp.status_code)
    err_text = first.get("error-text") or "Vonage SMS rejected request."
    return False, None, err_code, err_text


def _send_via_twilio_sms(client: httpx.Client, to_e164: str, text_body: str) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
    sid = settings.TWILIO_ACCOUNT_SID.strip()
    token = settings.TWILIO_AUTH_TOKEN.strip()
    sender = (settings.SMS_FROM or settings.TWILIO_PHONE_NUMBER or "").strip()
    resp = client.post(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        auth=(sid, token),
        data={"From": sender, "To": to_e164, "Body": text_body},
        timeout=20.0,
    )
    try:
        body = resp.json()
    except Exception:
        body = {}
    if resp.status_code in (200, 201) and body.get("sid"):
        return True, body.get("sid"), None, None
    err_code = str(body.get("code") or resp.status_code)
    err_msg = body.get("message") or f"Twilio SMS API returned HTTP {resp.status_code}."
    return False, None, err_code, err_msg


def dispatch_recording_link_via_sms(
    db: Session,
    session: CallSession,
    patient: Patient,
    recording: CallRecording,
    provider: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Sends an expiring HTTPS playback link via SMS (neutral copy, zero PHI) independently to
    eligible consented recipients, blocking duplicate clicks and retrying only missing/failed items.
    """
    active_provider, configured, setup_msg = get_sms_provider_status(provider)
    if not configured:
        raise ValueError(setup_msg or "SMS sender setup required.")

    pub_base = _get_sms_public_base_url()
    session_lock = _get_session_lock(f"sms:{session.id}:{active_provider}")
    with session_lock:
        consent = db.execute(select(Consent).where(Consent.patient_id == patient.id)).scalars().first()
        caregivers = db.execute(
            select(Caregiver).where(Caregiver.patient_id == patient.id).order_by(Caregiver.created_at.asc())
        ).scalars().all()
        dispatches = db.execute(
            select(SmsRecordingDispatch).where(
                SmsRecordingDispatch.call_session_id == session.id,
                SmsRecordingDispatch.provider == active_provider,
            )
        ).scalars().all()

        specs = evaluate_sms_recipients_from_prefetched(patient, consent, caregivers, dispatches)
        eligible_specs = [s for s in specs if s["eligible"] and s["digits_only"]]
        if not eligible_specs:
            reasons = [s["issue_reason"] for s in specs if s["issue_reason"]]
            raise ValueError("; ".join(reasons) or "No eligible SMS recipients with consent and valid phone numbers.")

        needs_work = [
            s for s in eligible_specs
            if not s["dispatch"] or s["dispatch"].status not in SMS_SENT_OR_DELIVERED
        ]
        if not needs_work:
            return {"provider": active_provider, "already_sent": True, "recipients": specs}

        with httpx.Client(timeout=20.0) as client:
            for idx, spec in enumerate(specs):
                if not spec["eligible"] or not spec["digits_only"]:
                    continue
                disp = spec["dispatch"]
                if not disp:
                    disp = SmsRecordingDispatch(
                        call_session_id=session.id,
                        recording_id=recording.id,
                        patient_id=patient.id,
                        provider=active_provider,
                        recipient_role=spec["role"],
                        recipient_id=spec["recipient_id"],
                        recipient_name=spec["name"],
                        recipient_phone=f"+{spec['digits_only']}",
                        masked_number=spec["masked_number"],
                        status="PENDING",
                    )
                    db.add(disp)
                    db.flush()
                    spec["dispatch"] = disp

                if disp.status in SMS_SENT_OR_DELIVERED:
                    continue

                if idx > 0 and active_provider == "vonage":
                    time.sleep(0.5)

                link_token = create_sms_recording_link_token(
                    recording_id=recording.id,
                    session_id=session.id,
                    recipient_role=spec["role"],
                    recipient_id=str(spec["recipient_id"] or ""),
                    expires_in_seconds=settings.SMS_PLAYBACK_TTL_SECONDS,
                )
                access_url = f"{pub_base}/sms-recording/{recording.id}?token={link_token}"
                sms_body = _build_neutral_sms_body(access_url)

                disp.last_attempt_at = datetime.utcnow()
                try:
                    if active_provider == "twilio":
                        ok, msg_id, err_code, err_msg = _send_via_twilio_sms(
                            client, f"+{spec['digits_only']}", sms_body
                        )
                    else:
                        ok, msg_id, err_code, err_msg = _send_via_vonage_sms(
                            client, spec["digits_only"], sms_body
                        )
                except Exception as exc:
                    ok, msg_id, err_code, err_msg = False, None, "NETWORK_ERROR", str(exc)

                if ok:
                    disp.status = "SENT"
                    disp.provider_message_id = msg_id
                    disp.error_message = None
                    disp.error_code = None
                    disp.sent_at = datetime.utcnow()
                    logger.info(
                        "SMS recording link accepted by %s for session=%s role=%s recipient=%s msg_id=%s",
                        active_provider, session.id, spec["role"], spec["masked_number"], msg_id,
                    )
                else:
                    disp.status = "FAILED"
                    disp.error_code = err_code
                    disp.error_message = _redact_sms_secrets(err_msg)
                    logger.warning(
                        "SMS recording link failed via %s for session=%s role=%s recipient=%s err=%s",
                        active_provider, session.id, spec["role"], spec["masked_number"], disp.error_message,
                    )
                db.commit()

        refreshed = db.execute(
            select(SmsRecordingDispatch).where(
                SmsRecordingDispatch.call_session_id == session.id,
                SmsRecordingDispatch.provider == active_provider,
            )
        ).scalars().all()
        final_specs = evaluate_sms_recipients_from_prefetched(patient, consent, caregivers, refreshed)
        return {"provider": active_provider, "already_sent": False, "recipients": final_specs}


def process_sms_webhook_payload(db: Session, payload: Dict[str, Any]) -> int:
    """
    Handles Vonage SMS DLR and Twilio SMS status callbacks.
    Marks DELIVERED strictly on verified delivery confirmation.
    """
    msg_id = str(
        payload.get("messageId")
        or payload.get("message-id")
        or payload.get("MessageSid")
        or ""
    ).strip()
    raw_status = str(
        payload.get("status")
        or payload.get("MessageStatus")
        or ""
    ).strip().lower()
    if not msg_id or not raw_status:
        return 0

    disp = db.execute(
        select(SmsRecordingDispatch).where(SmsRecordingDispatch.provider_message_id == msg_id)
    ).scalars().first()
    if not disp:
        return 0

    if raw_status == "delivered":
        disp.status = "DELIVERED"
        disp.delivered_at = datetime.utcnow()
        disp.error_message = None
        db.commit()
        return 1
    if raw_status in ("failed", "undelivered", "rejected", "expired"):
        disp.status = "FAILED"
        disp.error_code = str(payload.get("err-code") or payload.get("ErrorCode") or disp.error_code or "") or None
        disp.error_message = _redact_sms_secrets(
            str(payload.get("error-text") or payload.get("ErrorMessage") or f"SMS carrier status: {raw_status}")
        )
        db.commit()
        return 1
    return 0
