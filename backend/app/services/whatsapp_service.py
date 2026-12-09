import hashlib
import hmac
import logging
import os
import re
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import settings, _env_path
from app.core.phone_utils import mask_phone_number, validate_international_whatsapp_number
from app.core.security import create_signed_media_token
from app.models.conversation import CallRecording, CallSession, WhatsAppRecordingDispatch
from app.models.patient import Caregiver, Consent, Patient

logger = logging.getLogger("care-companion.whatsapp")

SUPPORTED_WHATSAPP_PROVIDERS = ("vonage", "meta")
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
_BOOT_PUBLIC_BASE_URL = settings.WHATSAPP_PUBLIC_BASE_URL


def _get_effective_public_base_url() -> str:
    """
    Returns WHATSAPP_PUBLIC_BASE_URL, honoring test monkeypatches on settings first while
    picking up live tunnel URL updates in backend/.env during local development.
    """
    if settings.WHATSAPP_PUBLIC_BASE_URL != _BOOT_PUBLIC_BASE_URL:
        return settings.WHATSAPP_PUBLIC_BASE_URL or ""
    if settings.ENVIRONMENT.lower() not in ("production", "prod") and os.path.exists(_env_path):
        live_val = (dotenv_values(_env_path).get("WHATSAPP_PUBLIC_BASE_URL") or "").strip()
        if live_val:
            return live_val
    return settings.WHATSAPP_PUBLIC_BASE_URL or ""

META_SUPPORTED_AUDIO_MIME_TYPES = {
    "audio/aac",
    "audio/mp4",
    "audio/mpeg",
    "audio/amr",
    "audio/ogg",
}

DELIVERED_STATES = {"DELIVERED", "READ"}
SENT_OR_BETTER_STATES = {"SENT", "DELIVERED", "READ"}

# Process-local guard preventing overlapping rapid clicks for the same call session + provider
_SESSION_SEND_LOCKS: Dict[str, threading.Lock] = {}
_LOCK_REGISTRY_GUARD = threading.Lock()


def _get_session_lock(lock_key: str) -> threading.Lock:
    with _LOCK_REGISTRY_GUARD:
        if lock_key not in _SESSION_SEND_LOCKS:
            _SESSION_SEND_LOCKS[lock_key] = threading.Lock()
        return _SESSION_SEND_LOCKS[lock_key]


def _redact_sensitive_text(message: Optional[str]) -> str:
    """Strips signed media tokens and provider credentials from logs and error strings."""
    if not message:
        return ""
    sanitized = re.sub(r"([?&]token=)[^&\s\"']+", r"\1[REDACTED]", str(message), flags=re.IGNORECASE)
    for secret_val in (
        settings.VONAGE_API_KEY,
        settings.VONAGE_API_SECRET,
        settings.WHATSAPP_ACCESS_TOKEN,
    ):
        cleaned = (secret_val or "").strip()
        if cleaned:
            sanitized = sanitized.replace(cleaned, "[REDACTED]")
    return sanitized


def normalize_whatsapp_provider(provider: Optional[str] = None) -> str:
    raw = (provider if provider is not None else settings.WHATSAPP_PROVIDER or "meta").strip().lower()
    if raw not in SUPPORTED_WHATSAPP_PROVIDERS:
        raise ValueError(f"Unsupported WhatsApp provider '{raw}'. Choose 'vonage' or 'meta'.")
    return raw


def is_public_https_url(raw_url: Optional[str]) -> Tuple[bool, Optional[str], Optional[str]]:
    """Validates that a configured media base URL is public HTTPS (not localhost/HTTP)."""
    cleaned = (raw_url or "").strip().rstrip("/")
    if not cleaned:
        return (
            False,
            None,
            "Public HTTPS media URL is not configured (set WHATSAPP_PUBLIC_BASE_URL in backend/.env and start the signed-media tunnel).",
        )
    parsed = urllib.parse.urlsplit(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or not host:
        return (
            False,
            None,
            "WHATSAPP_PUBLIC_BASE_URL must use https:// with a reachable public hostname.",
        )
    if host in LOOPBACK_HOSTS or host.endswith(".local"):
        return (
            False,
            None,
            "WHATSAPP_PUBLIC_BASE_URL cannot point to localhost or a loopback address; start the signed-media HTTPS tunnel.",
        )
    return True, cleaned, None


def get_whatsapp_provider_status(provider: Optional[str] = None) -> Tuple[str, bool, Optional[str]]:
    """Returns (normalized_provider, is_configured, setup_message_if_unconfigured)."""
    active = normalize_whatsapp_provider(provider)
    if active == "vonage":
        has_creds = (
            bool((settings.VONAGE_API_KEY or "").strip())
            and bool((settings.VONAGE_API_SECRET or "").strip())
            and bool(re.sub(r"\D", "", (settings.VONAGE_WHATSAPP_FROM or "").strip()))
        )
        if not has_creds:
            return (
                active,
                False,
                "WhatsApp sender setup required (configure VONAGE_API_KEY, VONAGE_API_SECRET, and VONAGE_WHATSAPP_FROM in backend/.env).",
            )
        pub_ok, _base, pub_err = is_public_https_url(_get_effective_public_base_url())
        if not pub_ok:
            return active, False, pub_err
        return active, True, None

    has_meta = bool((settings.WHATSAPP_PHONE_NUMBER_ID or "").strip()) and bool(
        (settings.WHATSAPP_ACCESS_TOKEN or "").strip()
    )
    if not has_meta:
        return (
            active,
            False,
            "WhatsApp sender setup required (configure WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_ACCESS_TOKEN in backend/.env).",
        )
    return active, True, None


def is_whatsapp_configured(provider: Optional[str] = None) -> bool:
    """Returns True only when the active WhatsApp provider has required credentials & config."""
    try:
        _, configured, _ = get_whatsapp_provider_status(provider)
        return configured
    except ValueError:
        return False


def format_call_duration(duration_seconds: Optional[int]) -> str:
    total = max(0, int(duration_seconds or 0))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}h {mins}m {secs}s"
    if mins > 0:
        return f"{mins}m {secs}s"
    return f"{secs}s"


def format_call_datetime_with_tz(dt: Optional[datetime], tz_name: Optional[str] = None) -> Tuple[str, str]:
    """Converts naive UTC datetime to clinic timezone and returns (date_str, time_with_tz_str)."""
    base_dt = dt or datetime.utcnow()
    if base_dt.tzinfo is None:
        base_dt = base_dt.replace(tzinfo=timezone.utc)
    zone_label = (tz_name or settings.CLINIC_TIMEZONE or "UTC").strip()
    try:
        tz = ZoneInfo(zone_label)
    except Exception:
        tz = timezone.utc
    local_dt = base_dt.astimezone(tz)
    raw_offset = local_dt.strftime("%z") or "+0000"
    formatted_offset = f"{raw_offset[:3]}:{raw_offset[3:]}" if len(raw_offset) == 5 else raw_offset
    tz_abbr = local_dt.tzname() or zone_label
    date_str = local_dt.strftime("%d %b %Y")
    time_with_tz_str = f"{local_dt.strftime('%I:%M %p').lstrip('0')} {tz_abbr} (UTC{formatted_offset})"
    return date_str, time_with_tz_str


def build_recording_summary_text(patient: Patient, session: CallSession) -> str:
    """Formats the accompanying WhatsApp text message with patient name, date, start time + TZ, and duration."""
    patient_name = f"{patient.first_name} {patient.last_name}".strip() or "Patient"
    date_str, time_tz_str = format_call_datetime_with_tz(session.created_at)
    duration_str = format_call_duration(session.duration_seconds)
    return (
        f"Voice Call Recording\n"
        f"Patient: {patient_name}\n"
        f"Date: {date_str}\n"
        f"Start Time: {time_tz_str}\n"
        f"Duration: {duration_str}"
    )


def _normalize_mime_type(mime_type: Optional[str]) -> str:
    return (mime_type or "").split(";", 1)[0].strip().lower()


def _get_ffmpeg_executable() -> str:
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except Exception as exc:
        logger.debug("imageio_ffmpeg lookup failed: %s", exc)
    return "ffmpeg"


def ensure_whatsapp_supported_audio(
    source_path: str,
    recording: CallRecording,
    storage_dir: str,
    db: Session
) -> Tuple[str, str, bytes]:
    """
    Ensures the audio file is in a Meta WhatsApp Cloud API supported format
    (audio/mpeg MP3 when converting from .webm/.wav).
    Returns (absolute_path, mime_type, file_bytes).
    """
    base_mime = _normalize_mime_type(recording.mime_type)

    # Reuse previously converted MP3 if present
    if recording.converted_storage_path:
        cached_abs = os.path.abspath(os.path.join(storage_dir, os.path.basename(recording.converted_storage_path)))
        if os.path.isfile(cached_abs) and os.path.getsize(cached_abs) > 0:
            with open(cached_abs, "rb") as f:
                return cached_abs, (recording.meta_media_mime_type or "audio/mpeg"), f.read()

    if base_mime in META_SUPPORTED_AUDIO_MIME_TYPES and os.path.isfile(source_path) and os.path.getsize(source_path) > 0:
        with open(source_path, "rb") as f:
            data = f.read()
        recording.meta_media_mime_type = base_mime
        db.commit()
        return source_path, base_mime, data

    # Convert .webm / .wav / unsupported container to MP3 (audio/mpeg) so WhatsApp plays it natively
    target_rel = f"{recording.call_session_id}_wa.mp3"
    target_abs = os.path.abspath(os.path.join(storage_dir, target_rel))
    os.makedirs(storage_dir, exist_ok=True)

    ffmpeg_exe = _get_ffmpeg_executable()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        source_path,
        "-vn",
        "-acodec",
        "libmp3lame",
        "-ar",
        "44100",
        "-b:a",
        "64k",
        target_abs,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception as exc:
        raise RuntimeError(f"Audio conversion to MP3 failed: {exc}") from exc

    if proc.returncode != 0 or not os.path.isfile(target_abs) or os.path.getsize(target_abs) == 0:
        stderr_snippet = (proc.stderr or "").strip().splitlines()[-1:] or ["unknown ffmpeg error"]
        raise RuntimeError(f"Audio conversion to MP3 failed ({stderr_snippet[0]}).")

    recording.converted_storage_path = target_rel
    recording.meta_media_mime_type = "audio/mpeg"
    db.commit()

    with open(target_abs, "rb") as f:
        return target_abs, "audio/mpeg", f.read()


def _select_caregiver_candidate(
    caregivers: List[Caregiver],
    consent: Optional[Consent]
) -> Tuple[Optional[Caregiver], bool, Optional[str], Optional[str], Optional[str]]:
    """
    Evaluates caretaker eligibility strictly from DB records (never falls back to patient or emergency number).
    Returns: (caregiver, eligible, digits_only, masked_number, issue_reason)
    """
    if not caregivers:
        return None, False, None, None, "No caretaker is listed on this patient's record."

    if consent is not None and not consent.caregiver_disclosure:
        first_cg = caregivers[0]
        raw_first = (first_cg.whatsapp_number or first_cg.phone or "").strip()
        return first_cg, False, None, mask_phone_number(raw_first), (
            "Patient consent for caretaker disclosure is not granted."
        )

    best_invalid: Optional[Tuple[Caregiver, Optional[str], str]] = None
    for cg in caregivers:
        raw_num = (cg.whatsapp_number or cg.phone or "").strip()
        masked = mask_phone_number(raw_num)
        if not cg.is_authorized:
            if not best_invalid:
                best_invalid = (cg, masked, "Caretaker is marked as unauthorized.")
            continue
        channels = [str(c).upper() for c in (cg.consented_channels or [])]
        if "WHATSAPP" not in channels:
            if not best_invalid:
                best_invalid = (cg, masked, "Caretaker has not consented to WhatsApp notifications.")
            continue
        valid, digits, err = validate_international_whatsapp_number(
            cg.whatsapp_number, cg.phone, subject_label="Caretaker"
        )
        if valid and digits:
            return cg, True, digits, masked, None
        best_invalid = (cg, masked, err or "Caretaker WhatsApp number is invalid.")

    assert best_invalid is not None
    cg, masked, issue = best_invalid
    return cg, False, None, masked, issue


def _compute_overall_recipient_status(
    eligible: bool,
    issue: Optional[str],
    dispatch: Optional[WhatsAppRecordingDispatch]
) -> str:
    if not eligible:
        return "INELIGIBLE"
    if not dispatch:
        return "READY_TO_SEND"
    statuses = {dispatch.audio_status, dispatch.text_status}
    if statuses <= DELIVERED_STATES:
        return "DELIVERED"
    if "FAILED" in statuses:
        if dispatch.audio_status in SENT_OR_BETTER_STATES or dispatch.text_status in SENT_OR_BETTER_STATES:
            return "PARTIAL_FAILED"
        return "FAILED"
    if statuses <= SENT_OR_BETTER_STATES:
        return "SENT"
    if dispatch.audio_status in SENT_OR_BETTER_STATES or dispatch.text_status in SENT_OR_BETTER_STATES:
        return "PARTIAL_PENDING"
    return "READY_TO_SEND"


def evaluate_call_recipients_from_prefetched(
    patient: Patient,
    consent: Optional[Consent],
    caregivers: List[Caregiver],
    dispatches: List[WhatsAppRecordingDispatch],
) -> List[Dict[str, Any]]:
    """
    Pure in-memory recipient evaluation from prefetched ORM entities (zero DB queries).
    """
    by_role = {d.recipient_role: d for d in dispatches}

    results: List[Dict[str, Any]] = []

    # 1. Patient recipient
    patient_name = f"{patient.first_name} {patient.last_name}".strip() or "Patient"
    p_raw = (patient.whatsapp_number or patient.phone or "").strip()
    p_valid, p_digits, p_err = validate_international_whatsapp_number(
        patient.whatsapp_number, patient.phone, subject_label="Patient"
    )
    p_masked = mask_phone_number(p_raw)
    p_dispatch = by_role.get("PATIENT")
    p_overall = _compute_overall_recipient_status(p_valid, p_err, p_dispatch)
    results.append({
        "role": "PATIENT",
        "recipient_id": patient.id,
        "name": patient_name,
        "relationship": "Patient",
        "masked_number": p_masked,
        "digits_only": p_digits,
        "eligible": p_valid,
        "issue_reason": p_err,
        "overall_status": p_overall,
        "audio_status": p_dispatch.audio_status if p_dispatch else ("PENDING" if p_valid else "SKIPPED"),
        "audio_message_id": p_dispatch.audio_wa_message_id if p_dispatch else None,
        "audio_error": p_dispatch.audio_error if p_dispatch else None,
        "audio_wa_message_id": p_dispatch.audio_wa_message_id if p_dispatch else None,
        "text_status": p_dispatch.text_status if p_dispatch else ("PENDING" if p_valid else "SKIPPED"),
        "text_message_id": p_dispatch.text_wa_message_id if p_dispatch else None,
        "text_error": p_dispatch.text_error if p_dispatch else None,
        "text_wa_message_id": p_dispatch.text_wa_message_id if p_dispatch else None,
        "dispatch": p_dispatch,
    })

    # 2. Authorized caretaker recipient
    cg, cg_eligible, cg_digits, cg_masked, cg_err = _select_caregiver_candidate(caregivers, consent)
    cg_dispatch = by_role.get("CARETAKER")
    cg_overall = _compute_overall_recipient_status(cg_eligible, cg_err, cg_dispatch)
    results.append({
        "role": "CARETAKER",
        "recipient_id": cg.id if cg else None,
        "name": cg.name if cg else "No Caretaker Assigned",
        "relationship": cg.relationship if cg else "Caretaker",
        "masked_number": cg_masked,
        "digits_only": cg_digits,
        "eligible": cg_eligible,
        "issue_reason": cg_err,
        "overall_status": cg_overall,
        "audio_status": cg_dispatch.audio_status if cg_dispatch else ("PENDING" if cg_eligible else "SKIPPED"),
        "audio_message_id": cg_dispatch.audio_wa_message_id if cg_dispatch else None,
        "audio_error": cg_dispatch.audio_error if cg_dispatch else None,
        "audio_wa_message_id": cg_dispatch.audio_wa_message_id if cg_dispatch else None,
        "text_status": cg_dispatch.text_status if cg_dispatch else ("PENDING" if cg_eligible else "SKIPPED"),
        "text_message_id": cg_dispatch.text_wa_message_id if cg_dispatch else None,
        "text_error": cg_dispatch.text_error if cg_dispatch else None,
        "text_wa_message_id": cg_dispatch.text_wa_message_id if cg_dispatch else None,
        "dispatch": cg_dispatch,
    })

    return results


def evaluate_call_recipients(
    db: Session,
    patient: Patient,
    session_id: str,
    provider: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    Returns ordered recipient specs (PATIENT, CARETAKER) combining live DB contact/consent
    state with any persisted WhatsAppRecordingDispatch delivery records for the selected provider.
    """
    active_provider = normalize_whatsapp_provider(provider)
    consent = db.execute(
        select(Consent).where(Consent.patient_id == patient.id)
    ).scalars().first()
    caregivers = db.execute(
        select(Caregiver).where(Caregiver.patient_id == patient.id).order_by(Caregiver.created_at.asc())
    ).scalars().all()
    dispatches = db.execute(
        select(WhatsAppRecordingDispatch).where(
            WhatsAppRecordingDispatch.call_session_id == session_id,
            WhatsAppRecordingDispatch.provider == active_provider,
        )
    ).scalars().all()
    return evaluate_call_recipients_from_prefetched(patient, consent, caregivers, dispatches)


def _parse_meta_error(response_or_exc: Any) -> Tuple[Optional[str], str]:
    """Extracts sanitized Meta WhatsApp Cloud API error code and actionable message."""
    if isinstance(response_or_exc, httpx.Response):
        try:
            body = response_or_exc.json()
        except Exception:
            body = {}
        err_obj = body.get("error") if isinstance(body, dict) else None
        if isinstance(err_obj, dict):
            code = str(err_obj.get("code")) if err_obj.get("code") is not None else None
            msg = err_obj.get("message") or response_or_exc.text or f"HTTP {response_or_exc.status_code}"
            details = ((err_obj.get("error_data") or {}).get("details")) if isinstance(err_obj.get("error_data"), dict) else None
            if code == "131047" or "24 hour" in msg.lower() or "re-engagement" in msg.lower():
                return (
                    code or "131047",
                    "Outside 24-hour WhatsApp customer care window (error 131047). Recipient must send a WhatsApp message first or use an approved template."
                )
            if code == "131026":
                return (
                    "131026",
                    "Message undeliverable: phone number may not be registered on WhatsApp (error 131026)."
                )
            combined = f"{msg} ({details})" if details else msg
            return code, combined
        return str(response_or_exc.status_code), f"Meta WhatsApp API returned HTTP {response_or_exc.status_code}."
    return None, str(response_or_exc)


def _upload_audio_to_meta(
    client: httpx.Client,
    phone_number_id: str,
    access_token: str,
    api_version: str,
    filename: str,
    mime_type: str,
    audio_bytes: bytes
) -> str:
    url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/media"
    headers = {"Authorization": f"Bearer {access_token}"}
    resp = client.post(
        url,
        headers=headers,
        data={"messaging_product": "whatsapp", "type": mime_type},
        files={"file": (filename, audio_bytes, mime_type)},
    )
    if resp.status_code >= 400:
        code, msg = _parse_meta_error(resp)
        raise RuntimeError(f"WhatsApp media upload failed ({code or resp.status_code}): {msg}")
    data = resp.json()
    media_id = data.get("id")
    if not media_id:
        raise RuntimeError("WhatsApp media upload did not return a media id.")
    return str(media_id)


def _send_meta_message(
    client: httpx.Client,
    phone_number_id: str,
    access_token: str,
    api_version: str,
    payload: Dict[str, Any]
) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
    """
    Sends one WhatsApp Cloud API message (`audio` or `text`).
    Returns: (accepted, wa_message_id, error_code, error_message)
    """
    url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    try:
        resp = client.post(url, headers=headers, json=payload)
    except Exception as exc:
        return False, None, None, f"Network error reaching WhatsApp Cloud API: {exc}"

    if resp.status_code >= 400:
        code, msg = _parse_meta_error(resp)
        return False, None, code, msg

    try:
        data = resp.json()
    except Exception:
        return False, None, None, "Invalid JSON response from WhatsApp Cloud API."

    messages = data.get("messages") or []
    wa_id = messages[0].get("id") if messages and isinstance(messages[0], dict) else None
    if not wa_id:
        return False, None, None, "WhatsApp Cloud API did not return a message ID."
    return True, str(wa_id), None, None


def build_signed_recording_media_url(recording: CallRecording, session: CallSession) -> str:
    """
    Builds a short-lived signed HTTPS URL pointing strictly to the recording's MP3 route.
    Never logs or embeds patient PII.
    """
    ok, base_url, err = is_public_https_url(_get_effective_public_base_url())
    if not ok or not base_url:
        raise RuntimeError(err or "Public HTTPS media base URL is unavailable.")
    ttl = max(60, int(settings.WHATSAPP_SIGNED_MEDIA_TTL_SECONDS or 300))
    token = create_signed_media_token(recording.id, session.id, expires_in_seconds=ttl)
    return f"{base_url}/api/v1/conversation/whatsapp/media/{recording.id}/audio.mp3?token={token}"


def _verify_public_media_url_reachable(
    client: httpx.Client,
    signed_url: str,
    expected_audio_bytes: bytes
) -> None:
    """
    Verifies before calling Vonage that the public HTTPS signed media URL returns HTTP 200,
    Content-Type: audio/mpeg, and the exact MP3 audio bytes (not an HTML tunnel page).
    Raises RuntimeError with redacted details if unreachable.
    """
    try:
        resp = client.get(signed_url, follow_redirects=True, timeout=15.0)
    except Exception as exc:
        raise RuntimeError(
            f"Recording MP3 is unreachable at the public HTTPS media URL ({_redact_sensitive_text(str(exc))}). "
            "Check that the signed-media proxy and HTTPS tunnel are running."
        ) from exc

    if resp.status_code != 200:
        raise RuntimeError(
            f"Recording MP3 public HTTPS URL returned HTTP {resp.status_code}. "
            "Check that the backend, signed-media proxy, and HTTPS tunnel are running."
        )

    ctype = _normalize_mime_type(resp.headers.get("content-type"))
    if ctype != "audio/mpeg":
        raise RuntimeError(
            f"Recording MP3 public HTTPS URL returned Content-Type '{ctype or 'unknown'}' instead of 'audio/mpeg'."
        )

    content = resp.content or b""
    if not content or len(content) != len(expected_audio_bytes) or content != expected_audio_bytes:
        raise RuntimeError(
            "Recording MP3 public HTTPS URL did not return the expected audio bytes."
        )


def _parse_vonage_error(response_or_exc: Any) -> Tuple[Optional[str], str]:
    """Extracts sanitized Vonage Messages API error code and actionable message."""
    if isinstance(response_or_exc, httpx.Response):
        try:
            body = response_or_exc.json()
        except Exception:
            body = {}
        if isinstance(body, dict):
            title = body.get("title") or ""
            detail = body.get("detail") or ""
            err_type = body.get("type") or ""
            invalid_params = body.get("invalid_parameters")
            code = str(response_or_exc.status_code)
            parts = [p for p in (title, detail) if p]
            if isinstance(invalid_params, list) and invalid_params:
                param_notes = "; ".join(
                    f"{p.get('name', 'param')}: {p.get('reason', '')}"
                    for p in invalid_params
                    if isinstance(p, dict)
                )
                if param_notes:
                    parts.append(param_notes)
            combined = " - ".join(parts) if parts else f"Vonage WhatsApp API returned HTTP {response_or_exc.status_code}."
            if "sandbox" in err_type.lower() or "non-whitelisted" in combined.lower() or response_or_exc.status_code == 402:
                combined = f"{combined} Verify the recipient is enrolled in your Vonage WhatsApp Sandbox."
            return code, _redact_sensitive_text(combined)
        return str(response_or_exc.status_code), f"Vonage WhatsApp API returned HTTP {response_or_exc.status_code}."
    return None, _redact_sensitive_text(str(response_or_exc))


def _send_vonage_message(
    client: httpx.Client,
    messages_url: str,
    api_key: str,
    api_secret: str,
    payload: Dict[str, Any]
) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
    """
    Sends one Vonage WhatsApp Sandbox/Messages API message (`audio` or `text`) using Basic auth.
    Returns: (accepted, message_uuid, error_code, error_message)
    """
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    try:
        resp = client.post(
            messages_url,
            headers=headers,
            auth=(api_key, api_secret),
            json=payload,
        )
    except Exception as exc:
        return False, None, None, f"Network error reaching Vonage WhatsApp API: {_redact_sensitive_text(str(exc))}"

    if resp.status_code >= 400:
        code, msg = _parse_vonage_error(resp)
        return False, None, code, msg

    try:
        data = resp.json()
    except Exception:
        return False, None, None, "Invalid JSON response from Vonage WhatsApp API."

    msg_uuid = data.get("message_uuid")
    if not msg_uuid:
        return False, None, None, "Vonage WhatsApp API did not return a message_uuid."
    return True, str(msg_uuid), None, None


def dispatch_recording_via_whatsapp(
    db: Session,
    session: CallSession,
    patient: Patient,
    recording: CallRecording,
    source_audio_path: str,
    storage_dir: str,
    provider: Optional[str] = None,
    http_client: Optional[httpx.Client] = None
) -> Dict[str, Any]:
    """
    Executes automated WhatsApp delivery (audio + summary text) for a completed call's
    READY recording using ONLY the selected provider ('vonage' or 'meta').

    - Resolves patient and authorized caretaker strictly from DB records for the selected call.
    - Tracks audio and text separately per recipient+provider in `whatsapp_recording_dispatches`.
    - For Vonage: converts/reuses MP3, builds a short-lived signed HTTPS URL, verifies reachability
      before sending, spaces sandbox requests >= 1s apart, and stores Vonage message UUIDs.
    - Prevents duplicate sends on repeated clicks; retries only PENDING/FAILED items.
    - Never sets DELIVERED without an actual provider delivery webhook.
    """
    active_provider, configured, setup_msg = get_whatsapp_provider_status(provider)
    if not configured:
        raise RuntimeError(setup_msg or "WhatsApp sender setup required.")

    session_lock = _get_session_lock(f"{session.id}:{active_provider}")
    with session_lock:
        recipient_specs = evaluate_call_recipients(db, patient, session.id, provider=active_provider)
        eligible_specs = [r for r in recipient_specs if r["eligible"]]
        if not eligible_specs:
            reasons = "; ".join(
                f"{r['relationship']}: {r['issue_reason']}"
                for r in recipient_specs
                if r.get("issue_reason")
            )
            raise ValueError(f"No eligible WhatsApp recipients for this call. {reasons}".strip())

        need_audio = False
        need_any = False
        for spec in eligible_specs:
            disp = spec["dispatch"]
            a_st = disp.audio_status if disp else "PENDING"
            t_st = disp.text_status if disp else "PENDING"
            if a_st in ("PENDING", "FAILED"):
                need_audio = True
                need_any = True
            if t_st in ("PENDING", "FAILED"):
                need_any = True

        summary_text = build_recording_summary_text(patient, session)
        if not need_any:
            updated_specs = evaluate_call_recipients(db, patient, session.id, provider=active_provider)
            return {
                "session_id": session.id,
                "recording_id": recording.id,
                "provider": active_provider,
                "already_sent": True,
                "media_id": recording.meta_media_id if active_provider == "meta" else None,
                "summary_text": summary_text,
                "recipients": updated_specs,
            }

        own_client = http_client is None
        client = http_client or httpx.Client(timeout=30.0)
        try:
            meta_media_id: Optional[str] = None
            vonage_signed_url: Optional[str] = None
            vonage_from_digits: Optional[str] = None
            vonage_url: Optional[str] = None
            vonage_key: Optional[str] = None
            vonage_secret: Optional[str] = None
            meta_phone_id: Optional[str] = None
            meta_token: Optional[str] = None
            meta_api_version: Optional[str] = None

            if active_provider == "vonage":
                vonage_key = settings.VONAGE_API_KEY.strip()
                vonage_secret = settings.VONAGE_API_SECRET.strip()
                vonage_from_digits = re.sub(r"\D", "", settings.VONAGE_WHATSAPP_FROM.strip())
                vonage_url = (settings.VONAGE_MESSAGES_URL or "https://messages-sandbox.nexmo.com/v1/messages").strip()

                if need_audio:
                    # Convert .webm/.wav -> .mp3 in private storage first if needed
                    _conv_path, mime_type, audio_bytes = ensure_whatsapp_supported_audio(
                        source_audio_path, recording, storage_dir, db
                    )
                    if mime_type != "audio/mpeg":
                        raise RuntimeError(f"Unsupported converted audio MIME type for Vonage: {mime_type}")
                    vonage_signed_url = build_signed_recording_media_url(recording, session)
                    _verify_public_media_url_reachable(client, vonage_signed_url, audio_bytes)
            else:
                meta_phone_id = settings.WHATSAPP_PHONE_NUMBER_ID.strip()
                meta_token = settings.WHATSAPP_ACCESS_TOKEN.strip()
                meta_api_version = (settings.WHATSAPP_API_VERSION or "v21.0").strip()

                meta_media_id = recording.meta_media_id
                if need_audio and not meta_media_id:
                    conv_path, mime_type, audio_bytes = ensure_whatsapp_supported_audio(
                        source_audio_path, recording, storage_dir, db
                    )
                    meta_media_id = _upload_audio_to_meta(
                        client=client,
                        phone_number_id=meta_phone_id,
                        access_token=meta_token,
                        api_version=meta_api_version,
                        filename=os.path.basename(conv_path),
                        mime_type=mime_type,
                        audio_bytes=audio_bytes,
                    )
                    recording.meta_media_id = meta_media_id
                    recording.meta_media_mime_type = mime_type
                    db.commit()

            now = datetime.utcnow()
            vonage_requests_sent = 0
            vonage_delay = max(1.0, float(settings.VONAGE_SANDBOX_DELAY_SECONDS or 1.1))

            for spec in eligible_specs:
                disp = spec["dispatch"]
                if not disp:
                    disp = WhatsAppRecordingDispatch(
                        call_session_id=session.id,
                        recording_id=recording.id,
                        patient_id=patient.id,
                        provider=active_provider,
                        recipient_role=spec["role"],
                        recipient_id=spec["recipient_id"],
                        recipient_name=spec["name"],
                        recipient_phone=spec["digits_only"],
                        masked_number=spec["masked_number"],
                        audio_status="PENDING",
                        text_status="PENDING",
                    )
                    db.add(disp)
                    db.commit()
                    db.refresh(disp)
                else:
                    disp.recipient_id = spec["recipient_id"]
                    disp.recipient_name = spec["name"]
                    disp.recipient_phone = spec["digits_only"]
                    disp.masked_number = spec["masked_number"]

                disp.last_attempt_at = now
                to_digits = spec["digits_only"]

                if disp.audio_status in ("PENDING", "FAILED"):
                    if active_provider == "vonage":
                        if vonage_requests_sent > 0:
                            time.sleep(vonage_delay)
                        vonage_payload = {
                            "from": vonage_from_digits,
                            "to": to_digits,
                            "channel": "whatsapp",
                            "message_type": "audio",
                            "audio": {"url": vonage_signed_url},
                        }
                        ok, msg_id, err_code, err_msg = _send_vonage_message(
                            client, vonage_url, vonage_key, vonage_secret, vonage_payload
                        )
                        vonage_requests_sent += 1
                    else:
                        audio_payload = {
                            "messaging_product": "whatsapp",
                            "recipient_type": "individual",
                            "to": to_digits,
                            "type": "audio",
                            "audio": {"id": meta_media_id},
                        }
                        ok, msg_id, err_code, err_msg = _send_meta_message(
                            client, meta_phone_id, meta_token, meta_api_version, audio_payload
                        )

                    if ok:
                        disp.audio_status = "SENT"
                        disp.audio_wa_message_id = msg_id
                        disp.audio_error = None
                        disp.audio_error_code = None
                        disp.audio_sent_at = datetime.utcnow()
                    else:
                        disp.audio_status = "FAILED"
                        disp.audio_error_code = err_code
                        disp.audio_error = _redact_sensitive_text(err_msg)
                    db.commit()

                if disp.text_status in ("PENDING", "FAILED"):
                    if active_provider == "vonage":
                        if vonage_requests_sent > 0:
                            time.sleep(vonage_delay)
                        vonage_payload = {
                            "from": vonage_from_digits,
                            "to": to_digits,
                            "channel": "whatsapp",
                            "message_type": "text",
                            "text": summary_text,
                        }
                        ok, msg_id, err_code, err_msg = _send_vonage_message(
                            client, vonage_url, vonage_key, vonage_secret, vonage_payload
                        )
                        vonage_requests_sent += 1
                    else:
                        text_payload = {
                            "messaging_product": "whatsapp",
                            "recipient_type": "individual",
                            "to": to_digits,
                            "type": "text",
                            "text": {"preview_url": False, "body": summary_text},
                        }
                        ok, msg_id, err_code, err_msg = _send_meta_message(
                            client, meta_phone_id, meta_token, meta_api_version, text_payload
                        )

                    if ok:
                        disp.text_status = "SENT"
                        disp.text_wa_message_id = msg_id
                        disp.text_error = None
                        disp.text_error_code = None
                        disp.text_sent_at = datetime.utcnow()
                    else:
                        disp.text_status = "FAILED"
                        disp.text_error_code = err_code
                        disp.text_error = _redact_sensitive_text(err_msg)
                    db.commit()
        finally:
            if own_client:
                client.close()

        refreshed = evaluate_call_recipients(db, patient, session.id, provider=active_provider)
        return {
            "session_id": session.id,
            "recording_id": recording.id,
            "provider": active_provider,
            "already_sent": False,
            "media_id": recording.meta_media_id if active_provider == "meta" else None,
            "summary_text": summary_text,
            "recipients": refreshed,
        }


def verify_meta_webhook_signature(raw_body: bytes, signature_header: Optional[str]) -> bool:
    """Verifies optional X-Hub-Signature-256 HMAC header when WHATSAPP_APP_SECRET is set."""
    app_secret = (settings.WHATSAPP_APP_SECRET or "").strip()
    if not app_secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided = signature_header.split("sha256=", 1)[1].strip()
    return hmac.compare_digest(expected, provided)


def process_whatsapp_webhook_payload(db: Session, payload: Dict[str, Any]) -> int:
    """
    Processes Meta WhatsApp Cloud API webhook delivery/read/failed status notifications.
    Only genuine provider webhooks transition an item from SENT -> DELIVERED/READ/FAILED.
    Returns count of matched status updates applied.
    """
    updated = 0
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for st in value.get("statuses") or []:
                wamid = st.get("id")
                raw_status = str(st.get("status") or "").lower()
                if not wamid or not raw_status:
                    continue

                disp = db.execute(
                    select(WhatsAppRecordingDispatch).where(
                        or_(
                            WhatsAppRecordingDispatch.audio_wa_message_id == wamid,
                            WhatsAppRecordingDispatch.text_wa_message_id == wamid,
                        )
                    )
                ).scalars().first()
                if not disp:
                    continue

                is_audio = disp.audio_wa_message_id == wamid
                now = datetime.utcnow()

                if raw_status == "delivered":
                    if is_audio and disp.audio_status != "READ":
                        disp.audio_status = "DELIVERED"
                        disp.audio_delivered_at = disp.audio_delivered_at or now
                        updated += 1
                    elif not is_audio and disp.text_status != "READ":
                        disp.text_status = "DELIVERED"
                        disp.text_delivered_at = disp.text_delivered_at or now
                        updated += 1
                elif raw_status == "read":
                    if is_audio:
                        disp.audio_status = "READ"
                        disp.audio_delivered_at = disp.audio_delivered_at or now
                        updated += 1
                    else:
                        disp.text_status = "READ"
                        disp.text_delivered_at = disp.text_delivered_at or now
                        updated += 1
                elif raw_status == "sent":
                    if is_audio and disp.audio_status == "PENDING":
                        disp.audio_status = "SENT"
                        updated += 1
                    elif not is_audio and disp.text_status == "PENDING":
                        disp.text_status = "SENT"
                        updated += 1
                elif raw_status == "failed":
                    errors = st.get("errors") or []
                    err_obj = errors[0] if errors and isinstance(errors[0], dict) else {}
                    code = str(err_obj.get("code")) if err_obj.get("code") is not None else None
                    msg = err_obj.get("message") or err_obj.get("title") or "Delivery failed at Meta WhatsApp."
                    if code == "131047" or "24 hour" in msg.lower() or "re-engagement" in msg.lower():
                        msg = (
                            "Outside 24-hour WhatsApp customer care window (error 131047). "
                            "Recipient must message first or use an approved template."
                        )
                    if is_audio:
                        disp.audio_status = "FAILED"
                        disp.audio_error_code = code
                        disp.audio_error = msg
                    else:
                        disp.text_status = "FAILED"
                        disp.text_error_code = code
                        disp.text_error = msg
                    updated += 1

    if updated > 0:
        db.commit()
    return updated


def process_vonage_webhook_payload(db: Session, payload: Dict[str, Any]) -> int:
    """
    Processes Vonage Messages API status callbacks (`submitted`, `delivered`, `read`, `rejected`, `failed`).
    Transitions matching `message_uuid` items without overwriting unrelated providers.
    """
    msg_uuid = payload.get("message_uuid")
    raw_status = str(payload.get("status") or "").lower()
    if not msg_uuid or not raw_status:
        return 0

    disp = db.execute(
        select(WhatsAppRecordingDispatch).where(
            WhatsAppRecordingDispatch.provider == "vonage",
            or_(
                WhatsAppRecordingDispatch.audio_wa_message_id == msg_uuid,
                WhatsAppRecordingDispatch.text_wa_message_id == msg_uuid,
            ),
        )
    ).scalars().first()
    if not disp:
        return 0

    is_audio = disp.audio_wa_message_id == msg_uuid
    now = datetime.utcnow()
    updated = 0

    if raw_status == "delivered":
        if is_audio and disp.audio_status != "READ":
            disp.audio_status = "DELIVERED"
            disp.audio_delivered_at = disp.audio_delivered_at or now
            updated = 1
        elif not is_audio and disp.text_status != "READ":
            disp.text_status = "DELIVERED"
            disp.text_delivered_at = disp.text_delivered_at or now
            updated = 1
    elif raw_status == "read":
        if is_audio:
            disp.audio_status = "READ"
            disp.audio_delivered_at = disp.audio_delivered_at or now
            updated = 1
        else:
            disp.text_status = "READ"
            disp.text_delivered_at = disp.text_delivered_at or now
            updated = 1
    elif raw_status == "submitted":
        if is_audio and disp.audio_status == "PENDING":
            disp.audio_status = "SENT"
            updated = 1
        elif not is_audio and disp.text_status == "PENDING":
            disp.text_status = "SENT"
            updated = 1
    elif raw_status in ("rejected", "undeliverable", "failed"):
        err_obj = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        code = str(err_obj.get("code")) if err_obj.get("code") is not None else None
        msg = _redact_sensitive_text(
            err_obj.get("reason") or err_obj.get("detail") or err_obj.get("title") or f"Vonage status: {raw_status}"
        )
        if is_audio:
            disp.audio_status = "FAILED"
            disp.audio_error_code = code
            disp.audio_error = msg
        else:
            disp.text_status = "FAILED"
            disp.text_error_code = code
            disp.text_error = msg
        updated = 1

    if updated > 0:
        db.commit()
    return updated
