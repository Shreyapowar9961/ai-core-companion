"""
End-to-end verification tests for Saved Voice-Call Recordings, Automated Meta WhatsApp Cloud API
Delivery to Patient and Authorized Caretaker, Webhook Status Tracking, Partial-Failure Retry,
and Patient-Scoped Private Playback.
PostgreSQL 18 local database ONLY. Zero SQLite.
"""

import io
import math
import os
import struct
import subprocess
import tempfile
import time
import wave
from datetime import date, datetime
from unittest.mock import patch, AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import create_access_token
from app.models.patient import Patient, Caregiver, Consent, CarePlan
from app.models.clinical import MedicationSchedule
from app.models.conversation import CallSession, CallTurn, CallRecording, WhatsAppRecordingDispatch
from app.models.user import UserProfile
from app.models.monitoring import CommunicationLog
from app.models.audit import AuditLog

client = TestClient(app)


def _generate_real_webm_dual_channel_audio() -> bytes:
    """
    Generates a genuine short stereo WAV (simulating AI prompt + patient reply channels)
    and encodes it to audio/webm using imageio-ffmpeg so end-to-end WebM -> MP3 conversion works.
    """
    import imageio_ffmpeg

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmpdir:
        wav_path = os.path.join(tmpdir, "sample_stereo.wav")
        webm_path = os.path.join(tmpdir, "sample_stereo.webm")

        sample_rate = 16000
        num_samples = sample_rate // 2  # 0.5 seconds
        frames = bytearray()
        for i in range(num_samples):
            left = int(8000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            right = int(8000 * math.sin(2.0 * math.pi * 660.0 * i / sample_rate))
            frames.extend(struct.pack("<hh", left, right))

        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(bytes(frames))

        proc = subprocess.run(
            [ffmpeg_exe, "-y", "-i", wav_path, "-c:a", "libopus", "-b:a", "48k", webm_path],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, f"ffmpeg WebM test fixture failed: {proc.stderr}"
        with open(webm_path, "rb") as f:
            return f.read()


REAL_WEBM_AUDIO = _generate_real_webm_dual_channel_audio()


def _staff_headers(user_id: str, email: str, role: str, facility_id: str):
    token = create_access_token({
        "sub": user_id,
        "email": email,
        "role": role,
        "facility_id": facility_id,
    })
    return {"Authorization": f"Bearer {token}"}


def _patient_headers(user_id: str, email: str, patient_id: str, facility_id: str = "facility-apex-1"):
    token = create_access_token({
        "sub": user_id,
        "email": email,
        "role": "PATIENT",
        "patient_id": patient_id,
        "facility_id": facility_id,
    })
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def two_patients_env():
    """Creates synthetic patients + authorized caretakers in facility-apex-1 and cleans up afterward."""
    db = SessionLocal()
    ts = int(time.time() * 1000) % 1000000

    p1 = Patient(
        facility_id="facility-apex-1",
        first_name="Aarav",
        last_name="Mehta",
        dob=date(1972, 4, 10),
        gender="Male",
        phone=f"+919811{ts:06d}",
        email=f"aarav.{ts}@example.com",
        emergency_contact_phone="+919800000001",
        diagnosis="Post-PCI Cardiac Monitoring",
        discharge_date=date.today(),
        status="ACTIVE",
        preferred_language="en",
    )
    p2 = Patient(
        facility_id="facility-apex-1",
        first_name="Diya",
        last_name="Nair",
        dob=date(1968, 9, 22),
        gender="Female",
        phone=f"+447700{ts:06d}",
        email=f"diya.{ts}@example.com",
        emergency_contact_phone="+919800000002",
        diagnosis="Post-CABG Recovery",
        discharge_date=date.today(),
        status="ACTIVE",
        preferred_language="en",
    )
    p_bad_num = Patient(
        facility_id="facility-apex-1",
        first_name="LocalOnly",
        last_name="Number",
        dob=date(1965, 1, 15),
        gender="Male",
        phone="9800000012",  # Missing country code
        emergency_contact_phone="+919899999999",  # Must NEVER fall back to emergency contact
        diagnosis="Hypertension Follow-up",
        discharge_date=date.today(),
        status="ACTIVE",
        preferred_language="en",
    )
    p_no_cg_consent = Patient(
        facility_id="facility-apex-1",
        first_name="Karan",
        last_name="Rao",
        dob=date(1970, 3, 5),
        gender="Male",
        phone=f"+919877{ts:06d}",
        email=f"karan.{ts}@example.com",
        emergency_contact_phone="+919800000003",
        diagnosis="Valve Replacement Recovery",
        discharge_date=date.today(),
        status="ACTIVE",
        preferred_language="en",
    )
    db.add_all([p1, p2, p_bad_num, p_no_cg_consent])
    db.flush()

    db.add_all([
        Consent(
            patient_id=p1.id,
            voice_contact=True,
            call_recording=True,
            data_processing=True,
            caregiver_disclosure=True,
        ),
        Consent(
            patient_id=p2.id,
            voice_contact=True,
            call_recording=True,
            data_processing=True,
            caregiver_disclosure=True,
        ),
        Consent(
            patient_id=p_bad_num.id,
            voice_contact=True,
            call_recording=True,
            data_processing=True,
            caregiver_disclosure=False,
        ),
        Consent(
            patient_id=p_no_cg_consent.id,
            voice_contact=True,
            call_recording=True,
            data_processing=True,
            caregiver_disclosure=False,  # Caretaker disclosure disabled
        ),
    ])

    # Two distinct test numbers for Patient 1 (+919811...) and Caretaker (+919922...)
    cg1 = Caregiver(
        patient_id=p1.id,
        name="Kavita Mehta",
        relationship="Spouse",
        phone=f"+919922{ts:06d}",
        whatsapp_number=f"+919922{ts:06d}",
        is_authorized=True,
        consented_channels=["SMS", "WHATSAPP", "VOICE"],
    )
    cg_no_consent = Caregiver(
        patient_id=p_no_cg_consent.id,
        name="Rohan Rao",
        relationship="Son",
        phone=f"+919933{ts:06d}",
        is_authorized=True,
        consented_channels=["WHATSAPP"],
    )
    cg_unauth_p2 = Caregiver(
        patient_id=p2.id,
        name="Suresh Nair",
        relationship="Spouse",
        phone=f"+919944{ts:06d}",
        is_authorized=False,  # Unauthorized caretaker
        consented_channels=["SMS"],  # Also missing WHATSAPP channel
    )
    db.add_all([cg1, cg_no_consent, cg_unauth_p2])

    u1 = UserProfile(
        email=f"aarav.{ts}@example.com",
        full_name="Aarav Mehta",
        role="PATIENT",
        facility_id="facility-apex-1",
        patient_id=p1.id,
        is_active=True,
    )
    u2 = UserProfile(
        email=f"diya.{ts}@example.com",
        full_name="Diya Nair",
        role="PATIENT",
        facility_id="facility-apex-1",
        patient_id=p2.id,
        is_active=True,
    )
    db.add_all([u1, u2])
    db.commit()

    data = {
        "p1_id": p1.id,
        "p1_phone": p1.phone,
        "cg1_phone": cg1.phone,
        "p1_user_id": u1.id,
        "p1_email": u1.email,
        "p2_id": p2.id,
        "p2_phone": p2.phone,
        "p2_user_id": u2.id,
        "p2_email": u2.email,
        "p_bad_id": p_bad_num.id,
        "p_no_cg_consent_id": p_no_cg_consent.id,
    }
    db.close()

    try:
        yield data
    finally:
        clean_db = SessionLocal()
        for pid in (data["p1_id"], data["p2_id"], data["p_bad_id"], data["p_no_cg_consent_id"]):
            clean_db.query(WhatsAppRecordingDispatch).filter(WhatsAppRecordingDispatch.patient_id == pid).delete()
            clean_db.query(AuditLog).filter(AuditLog.patient_id == pid).delete()
            clean_db.query(CallRecording).filter(CallRecording.patient_id == pid).delete()
            clean_db.query(CallSession).filter(CallSession.patient_id == pid).delete()
            clean_db.query(Caregiver).filter(Caregiver.patient_id == pid).delete()
            clean_db.query(Consent).filter(Consent.patient_id == pid).delete()
            clean_db.query(UserProfile).filter(UserProfile.patient_id == pid).delete()
            clean_db.query(Patient).filter(Patient.id == pid).delete()
        clean_db.commit()
        clean_db.close()


def _create_completed_recorded_call(patient_id: str, doc_headers: dict, duration_seconds: int = 45):
    s = client.post(
        "/api/v1/conversation/start",
        json={"patient_id": patient_id, "call_type": "MORNING_CHECKIN", "recording_consent_confirmed": True},
        headers=doc_headers,
    )
    assert s.status_code == 200, s.text
    sess_id = s.json()["session_id"]
    end = client.post(
        f"/api/v1/conversation/sessions/{sess_id}/end?duration_seconds={duration_seconds}",
        headers=doc_headers,
    )
    assert end.status_code == 200
    up = client.post(
        f"/api/v1/conversation/sessions/{sess_id}/audio",
        files={"audio_file": ("call.webm", io.BytesIO(REAL_WEBM_AUDIO), "audio/webm")},
        data={"channels": "2", "duration_seconds": str(duration_seconds)},
        headers=doc_headers,
    )
    assert up.status_code == 200, up.text
    return sess_id, up.json()["recording_id"]


def test_call_recording_lifecycle_idempotency_and_failure_states(two_patients_env):
    """
    Verifies:
    - Call starts associated with doctor & patient with recording consent
    - Ending call sets status='PROCESSING' until audio arrives (playback & send blocked with 409)
    - Uploading audio marks status='READY', keeps 1 CallRecording row even on duplicate upload
    - Recording failure sets status='FAILED' clearly
    """
    doc_headers = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    p1_id = two_patients_env["p1_id"]

    start_res = client.post(
        "/api/v1/conversation/start",
        json={"patient_id": p1_id, "call_type": "MORNING_CHECKIN", "recording_consent_confirmed": True},
        headers=doc_headers,
    )
    assert start_res.status_code == 200, start_res.text
    start_data = start_res.json()
    session_id = start_data["session_id"]
    rec_id = start_data["recording_id"]
    assert start_data["recording_consent_granted"] is True
    assert start_data["recording_status"] == "RECORDING"
    assert start_data["clinician_id"] == "user-neha-101"

    end_res = client.post(f"/api/v1/conversation/sessions/{session_id}/end?duration_seconds=42", headers=doc_headers)
    assert end_res.status_code == 200
    assert end_res.json()["recording_status"] == "PROCESSING"

    calls_res = client.get("/api/v1/conversation/calls/completed", headers=doc_headers)
    assert calls_res.status_code == 200
    call_item = next(c for c in calls_res.json() if c["session_id"] == session_id)
    assert call_item["recording_status"] == "PROCESSING"
    assert call_item["recording_ready"] is False
    assert call_item["can_send_whatsapp"] is False

    # Attempting to send or stream while PROCESSING returns 409 Conflict
    send_early = client.post(f"/api/v1/conversation/sessions/{session_id}/send-whatsapp", headers=doc_headers)
    assert send_early.status_code == 409
    audio_early = client.get(f"/api/v1/conversation/recordings/{rec_id}/audio", headers=doc_headers)
    assert audio_early.status_code == 409

    up1 = client.post(
        f"/api/v1/conversation/sessions/{session_id}/audio",
        files={"audio_file": ("call.webm", io.BytesIO(REAL_WEBM_AUDIO), "audio/webm")},
        data={"channels": "2", "duration_seconds": "42"},
        headers=doc_headers,
    )
    assert up1.status_code == 200, up1.text
    assert up1.json()["recording_status"] == "READY"
    assert up1.json()["recording_id"] == rec_id

    # Duplicate completion/upload event keeps ONLY ONE CallRecording entry
    up2 = client.post(
        f"/api/v1/conversation/sessions/{session_id}/audio",
        files={"audio_file": ("call.webm", io.BytesIO(REAL_WEBM_AUDIO), "audio/webm")},
        headers=doc_headers,
    )
    assert up2.status_code == 200
    assert up2.json()["recording_id"] == rec_id

    db = SessionLocal()
    recs = db.execute(select(CallRecording).where(CallRecording.call_session_id == session_id)).scalars().all()
    assert len(recs) == 1
    assert recs[0].clinician_id == "user-neha-101"
    assert recs[0].patient_id == p1_id
    assert recs[0].channels == 2
    db.close()

    # Failure handling on a separate call
    start_fail = client.post(
        "/api/v1/conversation/start",
        json={"patient_id": p1_id, "recording_consent_confirmed": True},
        headers=doc_headers,
    ).json()
    fail_sess_id = start_fail["session_id"]
    client.post(f"/api/v1/conversation/sessions/{fail_sess_id}/end", headers=doc_headers)
    fail_res = client.post(
        f"/api/v1/conversation/sessions/{fail_sess_id}/recording-failed",
        json={"error_message": "Microphone hardware disconnected mid-call."},
        headers=doc_headers,
    )
    assert fail_res.status_code == 200
    assert fail_res.json()["recording_status"] == "FAILED"


def test_missing_whatsapp_credentials_reports_setup_required(two_patients_env, monkeypatch):
    """When WHATSAPP_PHONE_NUMBER_ID or WHATSAPP_ACCESS_TOKEN are empty, UI/API report setup required."""
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "")
    monkeypatch.setattr(settings, "WHATSAPP_ACCESS_TOKEN", "")

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    sess_id, _rec_id = _create_completed_recorded_call(two_patients_env["p1_id"], doc_apex, 45)

    calls = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    item = next(c for c in calls if c["session_id"] == sess_id)
    assert item["whatsapp_configured"] is False
    assert "WhatsApp sender setup required" in (item["whatsapp_setup_message"] or "")
    assert item["can_send_whatsapp"] is False
    # Intended patient and caretaker with masked numbers still visible for review
    roles = {r["role"]: r for r in item["whatsapp_recipients"]}
    assert roles["PATIENT"]["eligible"] is True
    assert "•" in (roles["PATIENT"]["masked_number"] or "")
    assert roles["CARETAKER"]["eligible"] is True
    assert "•" in (roles["CARETAKER"]["masked_number"] or "")

    resp = client.post(f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp", headers=doc_apex)
    assert resp.status_code == 503
    assert "WhatsApp sender setup required" in resp.json()["detail"]


def test_automated_meta_whatsapp_delivery_dedup_and_webhook(two_patients_env, monkeypatch):
    """
    Verifies full automated Meta WhatsApp Cloud API delivery workflow (mocked Meta endpoints):
    - Converts .webm recording to .mp3 and uploads to Meta /media ONCE
    - Reuses media_id to send playable audio + separate text message (with name, date, start time + TZ, duration)
      to TWO distinct numbers (patient and authorized caretaker)
    - Marks accepted messages as SENT (NOT DELIVERED) initially
    - Repeat click returns already_sent=True with ZERO duplicate API calls
    - Provider delivery webhook transitions ONLY matching items from SENT -> DELIVERED
    """
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "999888777666")
    monkeypatch.setattr(settings, "WHATSAPP_ACCESS_TOKEN", "test_secret_token_never_logged")
    monkeypatch.setattr(settings, "WHATSAPP_WEBHOOK_VERIFY_TOKEN", "verify_secret_123")
    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", "")
    monkeypatch.setattr(settings, "CLINIC_TIMEZONE", "Asia/Kolkata")

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    doc_metro = _staff_headers("user-patil-202", "dr.patil@metropolis.org", "CLINICIAN", "facility-metropolis-2")
    p1_hdrs = _patient_headers(two_patients_env["p1_user_id"], two_patients_env["p1_email"], two_patients_env["p1_id"])
    p2_hdrs = _patient_headers(two_patients_env["p2_user_id"], two_patients_env["p2_email"], two_patients_env["p2_id"])

    sess_id, rec_id = _create_completed_recorded_call(two_patients_env["p1_id"], doc_apex, 75)

    captured_uploads = []
    captured_messages = []
    msg_counter = {"n": 0}

    class MockMetaHttpClient:
        def __init__(self, *args, **kwargs):
            pass

        def post(self, url, headers=None, data=None, files=None, json=None):
            assert headers and headers.get("Authorization") == "Bearer test_secret_token_never_logged"
            req = httpx.Request("POST", url)
            if url.endswith("/media"):
                captured_uploads.append({"url": url, "data": data, "files": list(files.keys())})
                filename, content_bytes, mime = files["file"]
                assert filename.endswith(".mp3")
                assert mime == "audio/mpeg"
                assert len(content_bytes) > 100
                return httpx.Response(200, json={"id": "meta-media-12345"}, request=req)
            if url.endswith("/messages"):
                msg_counter["n"] += 1
                wamid = f"wamid.test_{msg_counter['n']}"
                captured_messages.append({"url": url, "json": json, "wamid": wamid})
                return httpx.Response(200, json={"messages": [{"id": wamid}]}, request=req)
            raise AssertionError(f"Unexpected Meta URL: {url}")

        def close(self):
            pass

    with patch("app.services.whatsapp_service.httpx.Client", MockMetaHttpClient):
        send_res = client.post(f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp", headers=doc_apex)
        assert send_res.status_code == 200, send_res.text
        send_data = send_res.json()

        assert send_data["already_sent"] is False
        assert send_data["overall_status"] == "SENT_AWAITING_DELIVERY"
        # Verify text includes patient name, date, start time with TZ, and duration
        summary = send_data["summary_text"]
        assert "Aarav Mehta" in summary
        assert "IST (UTC+05:30)" in summary
        assert "1m 15s" in summary

        # Uploaded to Meta /media ONCE and reused across patient + caretaker
        assert len(captured_uploads) == 1
        assert len(captured_messages) == 4  # 2 audio + 2 text

        p_digits = two_patients_env["p1_phone"].lstrip("+")
        cg_digits = two_patients_env["cg1_phone"].lstrip("+")
        assert p_digits != cg_digits

        by_to_and_type = {(m["json"]["to"], m["json"]["type"]): m["json"] for m in captured_messages}
        assert by_to_and_type[(p_digits, "audio")]["audio"]["id"] == "meta-media-12345"
        assert by_to_and_type[(cg_digits, "audio")]["audio"]["id"] == "meta-media-12345"
        assert by_to_and_type[(p_digits, "text")]["text"]["body"] == summary
        assert by_to_and_type[(cg_digits, "text")]["text"]["body"] == summary

        # Status must be SENT (not DELIVERED) prior to provider webhook
        recp_map = {r["role"]: r for r in send_data["recipients"]}
        assert recp_map["PATIENT"]["audio_status"] == "SENT"
        assert recp_map["PATIENT"]["text_status"] == "SENT"
        assert recp_map["CARETAKER"]["audio_status"] == "SENT"
        assert recp_map["CARETAKER"]["text_status"] == "SENT"

        # Repeat click MUST NOT fire duplicate sends
        dup_res = client.post(f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp", headers=doc_apex)
        assert dup_res.status_code == 200
        assert dup_res.json()["already_sent"] is True
        assert len(captured_uploads) == 1
        assert len(captured_messages) == 4

    # Verify secret token never leaks in audit logs
    db = SessionLocal()
    audits = db.execute(select(AuditLog).where(AuditLog.patient_id == two_patients_env["p1_id"])).scalars().all()
    for a in audits:
        assert "test_secret_token_never_logged" not in str(a.details_json or "")
    db.close()

    # Verify webhook challenge endpoint
    verify_res = client.get(
        "/api/v1/conversation/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify_secret_123", "hub.challenge": "987654"},
    )
    assert verify_res.status_code == 200
    assert verify_res.text == "987654"
    bad_verify = client.get(
        "/api/v1/conversation/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "987654"},
    )
    assert bad_verify.status_code == 403

    # Fire Meta webhook confirming delivery ONLY for Patient's two messages first
    p_wamids = [m["wamid"] for m in captured_messages if m["json"]["to"] == p_digits]
    cg_wamids = [m["wamid"] for m in captured_messages if m["json"]["to"] == cg_digits]
    wh1 = client.post(
        "/api/v1/conversation/whatsapp/webhook",
        json={
            "entry": [{
                "changes": [{
                    "value": {
                        "statuses": [
                            {"id": p_wamids[0], "status": "delivered"},
                            {"id": p_wamids[1], "status": "delivered"},
                        ]
                    }
                }]
            }]
        },
    )
    assert wh1.status_code == 200
    assert wh1.json()["updated"] == 2

    calls_mid = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    item_mid = next(c for c in calls_mid if c["session_id"] == sess_id)
    mid_roles = {r["role"]: r for r in item_mid["whatsapp_recipients"]}
    assert mid_roles["PATIENT"]["overall_status"] == "DELIVERED"
    assert mid_roles["CARETAKER"]["overall_status"] == "SENT"
    assert item_mid["all_delivered"] is False

    # Confirm delivery for Caretaker's two messages
    wh2 = client.post(
        "/api/v1/conversation/whatsapp/webhook",
        json={
            "entry": [{
                "changes": [{
                    "value": {
                        "statuses": [
                            {"id": cg_wamids[0], "status": "delivered"},
                            {"id": cg_wamids[1], "status": "delivered"},
                        ]
                    }
                }]
            }]
        },
    )
    assert wh2.status_code == 200
    assert wh2.json()["updated"] == 2

    calls_done = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    item_done = next(c for c in calls_done if c["session_id"] == sess_id)
    assert item_done["all_delivered"] is True

    # RBAC & privacy playback checks still hold
    assert client.get(f"/api/v1/conversation/recordings/{rec_id}/audio", headers=p1_hdrs).status_code == 200
    assert client.get(f"/api/v1/conversation/recordings/{rec_id}/audio", headers=p2_hdrs).status_code == 403
    assert client.post(f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp", headers=doc_metro).status_code == 403


def test_partial_failure_and_retry_sends_only_missing_item(two_patients_env, monkeypatch):
    """
    Verifies partial delivery failure recovery:
    - Patient audio+text succeed, Caretaker audio succeeds, Caretaker text fails (Meta 131047 window error)
    - Retry calls send-whatsapp again and sends ONLY the missing Caretaker text, preserving all succeeded items
    """
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "999888777666")
    monkeypatch.setattr(settings, "WHATSAPP_ACCESS_TOKEN", "test_token_retry")

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    sess_id, _rec_id = _create_completed_recorded_call(two_patients_env["p1_id"], doc_apex, 30)

    cg_digits = two_patients_env["cg1_phone"].lstrip("+")
    attempt_state = {"fail_cg_text": True, "upload_calls": 0, "messages_sent": []}

    class PartialFailureMockClient:
        def __init__(self, *args, **kwargs):
            pass

        def post(self, url, headers=None, data=None, files=None, json=None):
            req = httpx.Request("POST", url)
            if url.endswith("/media"):
                attempt_state["upload_calls"] += 1
                return httpx.Response(200, json={"id": "meta-media-partial-99"}, request=req)
            if url.endswith("/messages"):
                to_num = json["to"]
                mtype = json["type"]
                if attempt_state["fail_cg_text"] and to_num == cg_digits and mtype == "text":
                    return httpx.Response(
                        400,
                        json={
                            "error": {
                                "code": 131047,
                                "message": "Re-engagement message: more than 24 hours passed",
                            }
                        },
                        request=req,
                    )
                attempt_state["messages_sent"].append((to_num, mtype))
                return httpx.Response(
                    200,
                    json={"messages": [{"id": f"wamid.ok.{len(attempt_state['messages_sent'])}"}]},
                    request=req,
                )
            raise AssertionError(f"Unexpected URL: {url}")

        def close(self):
            pass

    with patch("app.services.whatsapp_service.httpx.Client", PartialFailureMockClient):
        first = client.post(f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp", headers=doc_apex)
        assert first.status_code == 200, first.text
        first_data = first.json()
        assert first_data["overall_status"] == "PARTIAL_FAILURE"

        r_map = {r["role"]: r for r in first_data["recipients"]}
        assert r_map["PATIENT"]["audio_status"] == "SENT"
        assert r_map["PATIENT"]["text_status"] == "SENT"
        assert r_map["CARETAKER"]["audio_status"] == "SENT"
        assert r_map["CARETAKER"]["text_status"] == "FAILED"
        assert "24-hour" in (r_map["CARETAKER"]["text_error"] or "")

        assert attempt_state["upload_calls"] == 1
        assert len(attempt_state["messages_sent"]) == 3  # patient audio, patient text, caretaker audio

        # Dashboard must show can_send_whatsapp=True because Caretaker text is FAILED
        calls_dash = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
        item_dash = next(c for c in calls_dash if c["session_id"] == sess_id)
        assert item_dash["can_send_whatsapp"] is True
        assert item_dash["has_pending_or_failed"] is True

        # Retry now succeeds for Caretaker text
        attempt_state["fail_cg_text"] = False
        attempt_state["messages_sent"].clear()

        retry = client.post(f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp", headers=doc_apex)
        assert retry.status_code == 200, retry.text
        retry_data = retry.json()
        assert retry_data["already_sent"] is False
        assert retry_data["overall_status"] == "SENT_AWAITING_DELIVERY"

        # CRITICAL: only Caretaker text was retried; upload was NOT called again; Patient wasn't resent
        assert attempt_state["upload_calls"] == 1
        assert attempt_state["messages_sent"] == [(cg_digits, "text")]


def test_consent_and_invalid_phone_blocking(two_patients_env, monkeypatch):
    """
    Verifies:
    - Missing country code on patient blocks patient recipient without guessing +91 or using emergency contact
    - Missing caretaker disclosure consent blocks caretaker while allowing patient
    - Unauthorized / non-WhatsApp caretaker is blocked with clear reason
    """
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "meta")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "999888777666")
    monkeypatch.setattr(settings, "WHATSAPP_ACCESS_TOKEN", "test_token_edge")

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")

    # 1. Patient with local-only number (no country code) & disclosure disabled
    s_bad_id, _ = _create_completed_recorded_call(two_patients_env["p_bad_id"], doc_apex, 25)
    calls1 = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    item1 = next(c for c in calls1 if c["session_id"] == s_bad_id)
    assert item1["can_send_whatsapp"] is False
    roles1 = {r["role"]: r for r in item1["whatsapp_recipients"]}
    assert roles1["PATIENT"]["eligible"] is False
    assert "country code" in (roles1["PATIENT"]["issue_reason"] or "").lower()
    assert roles1["CARETAKER"]["eligible"] is False

    # 2. Patient eligible, caretaker disclosure consent disabled
    s_nc_id, _ = _create_completed_recorded_call(two_patients_env["p_no_cg_consent_id"], doc_apex, 25)
    calls2 = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    item2 = next(c for c in calls2 if c["session_id"] == s_nc_id)
    roles2 = {r["role"]: r for r in item2["whatsapp_recipients"]}
    assert roles2["PATIENT"]["eligible"] is True
    assert roles2["CARETAKER"]["eligible"] is False
    assert "consent" in (roles2["CARETAKER"]["issue_reason"] or "").lower()

    # 3. Patient 2 has unauthorized caregiver
    s_p2_id, _ = _create_completed_recorded_call(two_patients_env["p2_id"], doc_apex, 25)
    calls3 = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    item3 = next(c for c in calls3 if c["session_id"] == s_p2_id)
    roles3 = {r["role"]: r for r in item3["whatsapp_recipients"]}
    assert roles3["PATIENT"]["eligible"] is True
    assert roles3["CARETAKER"]["eligible"] is False
    assert "unauthorized" in (roles3["CARETAKER"]["issue_reason"] or "").lower()


def test_twilio_recording_webhook_idempotent_and_tts_endpoint(two_patients_env):
    """
    Verifies Twilio recording webhook idempotency (duplicate RecordingSid keeps 1 row)
    and authenticated TTS endpoint returns real audio bytes.
    """
    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    p1_id = two_patients_env["p1_id"]

    tts_res = client.post(
        "/api/v1/conversation/tts",
        json={"text": "Hello Aarav, how is your recovery today?", "language": "en"},
        headers=doc_apex,
    )
    assert tts_res.status_code == 200
    assert "audio/" in tts_res.headers.get("content-type", "")
    assert len(tts_res.content) > 128

    s = client.post("/api/v1/conversation/start", json={"patient_id": p1_id}, headers=doc_apex).json()
    sid = s["session_id"]

    mock_resp = MagicMock()
    mock_resp.content = b"ID3_FAKE_TWILIO_DUAL_MP3_BYTES_123456"
    mock_resp.raise_for_status = MagicMock()

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value.get = AsyncMock(return_value=mock_resp)

    with patch("app.api.v1.telephony.httpx.AsyncClient", return_value=mock_client):
        cb1 = client.post(
            f"/api/v1/telephony/twilio/recording-status?session_id={sid}",
            data={
                "CallSid": "CA123456",
                "RecordingSid": f"RE_IDEM_{sid[:8]}",
                "RecordingStatus": "completed",
                "RecordingUrl": "https://api.twilio.com/2010-04-01/Accounts/ACtest/Recordings/REtest",
                "RecordingDuration": "55",
                "RecordingChannels": "2",
            },
        )
        assert cb1.status_code == 200
        assert cb1.json()["status"] == "ready"
        rec_id = cb1.json()["recording_id"]

        cb2 = client.post(
            f"/api/v1/telephony/twilio/recording-status?session_id={sid}",
            data={
                "CallSid": "CA123456",
                "RecordingSid": f"RE_IDEM_{sid[:8]}",
                "RecordingStatus": "completed",
                "RecordingUrl": "https://api.twilio.com/2010-04-01/Accounts/ACtest/Recordings/REtest",
                "RecordingDuration": "55",
                "RecordingChannels": "2",
            },
        )
        assert cb2.status_code == 200
        assert cb2.json()["status"] == "already_recorded"
        assert cb2.json()["recording_id"] == rec_id

    db = SessionLocal()
    recs = db.execute(select(CallRecording).where(CallRecording.call_session_id == sid)).scalars().all()
    assert len(recs) == 1
    assert recs[0].channels == 2
    assert recs[0].captures_both_sides is True
    db.close()


def test_completed_calls_endpoint_constant_sql_query_count():
    """
    Regression test preventing N+1 SQL queries on GET /api/v1/conversation/calls/completed.
    With 15 fictional patients/calls (each having Consent, Caregiver, CallRecording, Dispatch),
    total SQL statements must remain constant (<= 10), not scale linearly per row.
    """
    from sqlalchemy import event
    from app.core.database import engine

    db = SessionLocal()
    created_pids = []
    queries = []

    def _track_sql(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    try:
        for i in range(15):
            p = Patient(
                facility_id="facility-apex-1",
                first_name=f"Perf{i}",
                last_name="Regression",
                dob=date(1975, 1, 1),
                gender="Female",
                phone=f"+9198001{i:05d}",
                diagnosis="Post-Discharge Regression Check",
                discharge_date=date.today(),
                status="ACTIVE",
                preferred_language="en",
            )
            db.add(p)
            db.flush()
            created_pids.append(p.id)
            db.add(Consent(patient_id=p.id, voice_contact=True, call_recording=True, data_processing=True, caregiver_disclosure=True))
            db.add(Caregiver(patient_id=p.id, name=f"Caretaker{i}", relationship="Spouse", phone=f"+9199001{i:05d}", is_authorized=True))
            cs = CallSession(patient_id=p.id, clinician_id="user-neha-101", status="COMPLETED", duration_seconds=30, recording_status="PROCESSING")
            db.add(cs)
            db.flush()
            rec = CallRecording(call_session_id=cs.id, patient_id=p.id, clinician_id="user-neha-101", status="PROCESSING", consent_granted=True)
            db.add(rec)
            db.flush()
            db.add(WhatsAppRecordingDispatch(
                call_session_id=cs.id,
                recording_id=rec.id,
                patient_id=p.id,
                recipient_role="PATIENT",
                recipient_name=f"Perf{i} Regression",
                recipient_phone=f"9198001{i:05d}",
                masked_number=f"+91•••••{i:05d}",
            ))
        db.commit()
    finally:
        db.close()

    doc_headers = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    event.listen(engine, "before_cursor_execute", _track_sql)
    try:
        res = client.get("/api/v1/conversation/calls/completed?limit=50", headers=doc_headers)
        assert res.status_code == 200
        payload = res.json()
        assert len(payload) >= 15
        # Previously 6*N + 1 (~90+ queries for 15+ rows). Batched query count stays <= 10.
        assert len(queries) <= 10, f"Expected constant batched queries <= 10, got {len(queries)}"
    finally:
        event.remove(engine, "before_cursor_execute", _track_sql)
        clean_db = SessionLocal()
        for pid in created_pids:
            clean_db.query(WhatsAppRecordingDispatch).filter(WhatsAppRecordingDispatch.patient_id == pid).delete()
            clean_db.query(CallRecording).filter(CallRecording.patient_id == pid).delete()
            clean_db.query(CallSession).filter(CallSession.patient_id == pid).delete()
            clean_db.query(Caregiver).filter(Caregiver.patient_id == pid).delete()
            clean_db.query(Consent).filter(Consent.patient_id == pid).delete()
            clean_db.query(Patient).filter(Patient.id == pid).delete()
        clean_db.commit()
        clean_db.close()


def test_caregiver_whatsapp_update_and_separate_opt_in(two_patients_env):
    """
    Verifies Option A endpoint PATCH /api/v1/patients/{id}/caregivers/{cg_id}:
    - New registered caregiver via API defaults WhatsApp consent to unchecked (no WHATSAPP in consented_channels)
    - Cross-facility clinician gets 403 Forbidden
    - Invalid international WhatsApp number rejected with 400
    - Updating caretaker whatsapp_number & whatsapp_opt_in persists without changing patient.consent.caregiver_disclosure
    """
    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    doc_metro = _staff_headers("user-patil-202", "dr.patil@metropolis.org", "CLINICIAN", "facility-metropolis-2")

    ts = int(time.time() * 1000) % 1000000
    reg_payload = {
        "first_name": "TestPatil",
        "last_name": "DefaultOptOut",
        "dob": "1974-05-12",
        "gender": "Female",
        "phone": f"+9198344{ts:05d}",
        "diagnosis": "Post-Discharge Test",
        "discharge_date": date.today().isoformat(),
        "treating_doctor_name": "Dr. Neha Kulkarni",
        "caregivers": [
            {
                "name": "Veena Test",
                "relationship": "Spouse",
                "phone": f"+9191689{ts:05d}",
                "is_authorized": True,
            }
        ],
        "consent": {
            "voice_contact": True,
            "call_recording": True,
            "data_processing": True,
            "caregiver_disclosure": True,
        },
        "care_plan": {
            "medications": [{"medicine_name": "Atorvastatin", "dosage": "10mg", "frequency": "Once daily"}]
        },
        "activate_if_complete": True,
    }
    created_pid = None
    try:
        reg_res = client.post("/api/v1/patients/", json=reg_payload, headers=doc_apex)
        assert reg_res.status_code == 201, reg_res.text
        pdata = reg_res.json()
        created_pid = pdata["id"]
        cg_id = pdata["caregivers"][0]["id"]

        # Default WhatsApp consent is unchecked
        assert "WHATSAPP" not in [c.upper() for c in pdata["caregivers"][0]["consented_channels"]]
        assert pdata["consent"]["caregiver_disclosure"] is True

        # Cross-facility clinician is blocked (403)
        cross = client.patch(
            f"/api/v1/patients/{created_pid}/caregivers/{cg_id}",
            json={"whatsapp_number": "+919900004399", "whatsapp_opt_in": True},
            headers=doc_metro,
        )
        assert cross.status_code == 403

        # Missing '+' country code is rejected (400)
        bad_num = client.patch(
            f"/api/v1/patients/{created_pid}/caregivers/{cg_id}",
            json={"whatsapp_number": "9900004399"},
            headers=doc_apex,
        )
        assert bad_num.status_code == 400
        assert "country code" in bad_num.json()["detail"].lower()

        # Save valid WhatsApp number while leaving whatsapp_opt_in=False -> remains opted out
        up_num_only = client.patch(
            f"/api/v1/patients/{created_pid}/caregivers/{cg_id}",
            json={"whatsapp_number": "+919900004399", "whatsapp_opt_in": False},
            headers=doc_apex,
        )
        assert up_num_only.status_code == 200
        assert up_num_only.json()["whatsapp_number"] == "+919900004399"
        assert "WHATSAPP" not in [c.upper() for c in up_num_only.json()["consented_channels"]]

        # Opt caretaker in explicitly -> persists without altering patient caregiver_disclosure
        up_opt_in = client.patch(
            f"/api/v1/patients/{created_pid}/caregivers/{cg_id}",
            json={"whatsapp_number": "+919900004399", "whatsapp_opt_in": True},
            headers=doc_apex,
        )
        assert up_opt_in.status_code == 200
        assert "WHATSAPP" in [c.upper() for c in up_opt_in.json()["consented_channels"]]

        readback = client.get(f"/api/v1/patients/{created_pid}", headers=doc_apex).json()
        assert readback["caregivers"][0]["whatsapp_number"] == "+919900004399"
        assert "WHATSAPP" in [c.upper() for c in readback["caregivers"][0]["consented_channels"]]
        assert readback["consent"]["caregiver_disclosure"] is True
    finally:
        if created_pid:
            clean_db = SessionLocal()
            clean_db.query(AuditLog).filter(AuditLog.patient_id == created_pid).delete()
            clean_db.query(MedicationSchedule).filter(MedicationSchedule.patient_id == created_pid).delete()
            clean_db.query(CarePlan).filter(CarePlan.patient_id == created_pid).delete()
            clean_db.query(Caregiver).filter(Caregiver.patient_id == created_pid).delete()
            clean_db.query(Consent).filter(Consent.patient_id == created_pid).delete()
            clean_db.query(Patient).filter(Patient.id == created_pid).delete()
            clean_db.commit()
            clean_db.close()


def test_vonage_selects_one_of_two_recordings_signed_url_spacing_and_uuid_tracking(two_patients_env, monkeypatch):
    """
    Focused regression test for Doctor Dashboard Vonage Sandbox integration:
    - Creates TWO completed calls with saved recordings for the same patient (19s and 83s)
    - Selects ONLY Call #2 via Vonage provider (never calling Meta)
    - Exercises the real short-lived signed HTTPS media route (verifies audio/mpeg bytes,
      rejects invalid/tampered/other-recording tokens, rejects signed token on API auth routes)
    - Verifies both Patient and Caretaker receive audio + summary text belonging to Call #2 ONLY
    - Verifies >= 1s spacing between sandbox requests, persisted Vonage message_uuids,
      SENT -> DELIVERED separation via Vonage webhook, idempotent double-click, and secret redaction.
    """
    import base64
    import urllib.parse

    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "vonage")
    monkeypatch.setattr(settings, "VONAGE_API_KEY", "vk_test_secret_key")
    monkeypatch.setattr(settings, "VONAGE_API_SECRET", "vs_test_secret_value")
    monkeypatch.setattr(settings, "VONAGE_WHATSAPP_FROM", "14157386102")
    monkeypatch.setattr(settings, "VONAGE_MESSAGES_URL", "https://messages-sandbox.nexmo.com/v1/messages")
    monkeypatch.setattr(settings, "WHATSAPP_PUBLIC_BASE_URL", "https://demo-tunnel.example.test")
    monkeypatch.setattr(settings, "VONAGE_SANDBOX_DELAY_SECONDS", 1.1)
    monkeypatch.setattr(settings, "CLINIC_TIMEZONE", "Asia/Kolkata")

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    sess1_id, rec1_id = _create_completed_recorded_call(two_patients_env["p1_id"], doc_apex, 19)
    sess2_id, rec2_id = _create_completed_recorded_call(two_patients_env["p1_id"], doc_apex, 83)

    # Confirm dashboard returns Vonage as active provider
    dash_calls = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    c2 = next(c for c in dash_calls if c["session_id"] == sess2_id)
    assert c2["whatsapp_provider"] == "vonage"
    assert c2["whatsapp_configured"] is True
    assert c2["can_send_whatsapp"] is True

    captured_posts = []
    sleep_delays = []
    uuid_seq = {"n": 0}
    expected_auth = "Basic " + base64.b64encode(b"vk_test_secret_key:vs_test_secret_value").decode("ascii")

    class MockVonageHttpClient:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, url, follow_redirects=True, timeout=15.0):
            assert url.startswith("https://demo-tunnel.example.test/api/v1/conversation/whatsapp/media/")
            parsed = urllib.parse.urlsplit(url)
            api_res = client.get(f"{parsed.path}?{parsed.query}")
            req = httpx.Request("GET", url)
            return httpx.Response(
                api_res.status_code,
                headers={"content-type": api_res.headers.get("content-type", "")},
                content=api_res.content,
                request=req,
            )

        def post(self, url, headers=None, auth=None, json=None, data=None, files=None):
            assert url == "https://messages-sandbox.nexmo.com/v1/messages", f"Unexpected non-Vonage URL: {url}"
            assert auth == ("vk_test_secret_key", "vs_test_secret_value") or (
                headers and headers.get("Authorization") == expected_auth
            )
            uuid_seq["n"] += 1
            msg_uuid = f"vonage-uuid-{uuid_seq['n']}"
            captured_posts.append({"url": url, "json": json, "uuid": msg_uuid})
            return httpx.Response(202, json={"message_uuid": msg_uuid}, request=httpx.Request("POST", url))

        def close(self):
            pass

    with (
        patch("app.services.whatsapp_service.httpx.Client", MockVonageHttpClient),
        patch("app.services.whatsapp_service.time.sleep", side_effect=lambda d: sleep_delays.append(d)),
    ):
        send_res = client.post(
            f"/api/v1/conversation/sessions/{sess2_id}/send-whatsapp",
            json={"provider": "vonage"},
            headers=doc_apex,
        )
        assert send_res.status_code == 200, send_res.text
        send_data = send_res.json()

        assert send_data["provider"] == "vonage"
        assert send_data["session_id"] == sess2_id
        assert send_data["recording_id"] == rec2_id
        assert send_data["already_sent"] is False
        assert send_data["overall_status"] == "SENT_AWAITING_DELIVERY"

        # Duration & patient details must match Call #2 (83s -> 1m 23s), NOT Call #1 (19s)
        summary = send_data["summary_text"]
        assert "Aarav Mehta" in summary
        assert "IST (UTC+05:30)" in summary
        assert "1m 23s" in summary
        assert "19s" not in summary

        # 4 separate messages (patient audio+text, caretaker audio+text), spaced >= 1s between sends
        assert len(captured_posts) == 4
        assert len(sleep_delays) == 3
        assert all(d >= 1.0 for d in sleep_delays)

        p_digits = two_patients_env["p1_phone"].lstrip("+")
        cg_digits = two_patients_env["cg1_phone"].lstrip("+")
        by_key = {(m["json"]["to"], m["json"]["message_type"]): m["json"] for m in captured_posts}

        p_audio_url = by_key[(p_digits, "audio")]["audio"]["url"]
        cg_audio_url = by_key[(cg_digits, "audio")]["audio"]["url"]
        assert p_audio_url == cg_audio_url
        assert f"/whatsapp/media/{rec2_id}/audio.mp3?token=" in p_audio_url
        assert rec1_id not in p_audio_url
        assert by_key[(p_digits, "text")]["text"] == summary
        assert by_key[(cg_digits, "text")]["text"] == summary

        # Check signed URL security boundaries directly
        token_val = urllib.parse.parse_qs(urllib.parse.urlsplit(p_audio_url).query)["token"][0]
        # 1) Valid recording returns 200 audio/mpeg MP3
        ok_media = client.get(f"/api/v1/conversation/whatsapp/media/{rec2_id}/audio.mp3?token={token_val}")
        assert ok_media.status_code == 200
        assert ok_media.headers.get("content-type", "").startswith("audio/mpeg")
        assert len(ok_media.content) > 100
        # 2) Mismatched recording ID rejected (403)
        wrong_rec = client.get(f"/api/v1/conversation/whatsapp/media/{rec1_id}/audio.mp3?token={token_val}")
        assert wrong_rec.status_code == 403
        # 3) Tampered token rejected (403)
        bad_tok = client.get(f"/api/v1/conversation/whatsapp/media/{rec2_id}/audio.mp3?token={token_val}x")
        assert bad_tok.status_code == 403
        # 4) Signed media token cannot authenticate normal protected API routes (401)
        api_abuse = client.get("/api/v1/conversation/calls/completed", headers={"Authorization": f"Bearer {token_val}"})
        assert api_abuse.status_code == 401

        # Recipients store Vonage message_uuids and show SENT (not DELIVERED)
        recps = {r["role"]: r for r in send_data["recipients"]}
        assert recps["PATIENT"]["audio_status"] == "SENT"
        assert recps["PATIENT"]["text_status"] == "SENT"
        assert recps["PATIENT"]["audio_message_id"] == "vonage-uuid-1"
        assert recps["PATIENT"]["text_message_id"] == "vonage-uuid-2"
        assert recps["CARETAKER"]["audio_status"] == "SENT"
        assert recps["CARETAKER"]["text_status"] == "SENT"
        assert recps["CARETAKER"]["audio_message_id"] == "vonage-uuid-3"
        assert recps["CARETAKER"]["text_message_id"] == "vonage-uuid-4"

        # Double-click prevention: repeat click sends 0 messages
        dup = client.post(
            f"/api/v1/conversation/sessions/{sess2_id}/send-whatsapp",
            json={"provider": "vonage"},
            headers=doc_apex,
        )
        assert dup.status_code == 200
        assert dup.json()["already_sent"] is True
        assert len(captured_posts) == 4

    # Call #1 must remain completely unsent
    after_calls = client.get("/api/v1/conversation/calls/completed?provider=vonage", headers=doc_apex).json()
    c1_after = next(c for c in after_calls if c["session_id"] == sess1_id)
    assert all(r["audio_status"] == "PENDING" for r in c1_after["whatsapp_recipients"] if r["eligible"])

    # Vonage delivery webhook transitions ONLY matching message_uuid to DELIVERED
    wh = client.post(
        "/api/v1/conversation/vonage/webhook",
        json={"message_uuid": "vonage-uuid-1", "status": "delivered"},
    )
    assert wh.status_code == 200 and wh.json()["updated"] == 1
    after_wh = client.get("/api/v1/conversation/calls/completed?provider=vonage", headers=doc_apex).json()
    c2_wh = next(c for c in after_wh if c["session_id"] == sess2_id)
    roles_wh = {r["role"]: r for r in c2_wh["whatsapp_recipients"]}
    assert roles_wh["PATIENT"]["audio_status"] == "DELIVERED"
    assert roles_wh["PATIENT"]["text_status"] == "SENT"
    assert c2_wh["all_delivered"] is False

    # Verify secrets and signed ?token= never appear in AuditLogs
    db = SessionLocal()
    try:
        audits = db.execute(select(AuditLog).where(AuditLog.patient_id == two_patients_env["p1_id"])).scalars().all()
        for a in audits:
            dump = str(a.details_json or "")
            assert "vk_test_secret_key" not in dump
            assert "vs_test_secret_value" not in dump
            assert "?token=" not in dump
    finally:
        db.close()


def test_vonage_unreachable_media_and_partial_failure_retry(two_patients_env, monkeypatch):
    """
    Verifies:
    - Unreachable public MP3 URL (e.g. HTML warning page or 502 from stopped tunnel) surfaces a
      clear error without leaking the signed token or sending partial messages.
    - Partial failure (e.g. Caretaker text rejected 422) preserves Patient audio+text & Caretaker audio,
      marks Caretaker text FAILED, and retries ONLY Caretaker text on next click.
    """
    import urllib.parse

    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "vonage")
    monkeypatch.setattr(settings, "VONAGE_API_KEY", "vk_partial")
    monkeypatch.setattr(settings, "VONAGE_API_SECRET", "vs_partial")
    monkeypatch.setattr(settings, "VONAGE_WHATSAPP_FROM", "14157386102")
    monkeypatch.setattr(settings, "WHATSAPP_PUBLIC_BASE_URL", "https://tunnel.example.com")
    monkeypatch.setattr(settings, "VONAGE_SANDBOX_DELAY_SECONDS", 1.0)

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    sess_id, _rec_id = _create_completed_recorded_call(two_patients_env["p1_id"], doc_apex, 42)

    state = {"media_reachable": False, "fail_cg_text": True, "posts": []}
    cg_digits = two_patients_env["cg1_phone"].lstrip("+")

    class PartialVonageClient:
        def __init__(self, *args, **kwargs):
            pass

        def get(self, url, follow_redirects=True, timeout=15.0):
            req = httpx.Request("GET", url)
            if not state["media_reachable"]:
                return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>Tunnel offline</html>", request=req)
            parsed = urllib.parse.urlsplit(url)
            api_res = client.get(f"{parsed.path}?{parsed.query}")
            return httpx.Response(
                api_res.status_code,
                headers={"content-type": api_res.headers.get("content-type", "")},
                content=api_res.content,
                request=req,
            )

        def post(self, url, headers=None, auth=None, json=None):
            req = httpx.Request("POST", url)
            to_num = json["to"]
            mtype = json["message_type"]
            if state["fail_cg_text"] and to_num == cg_digits and mtype == "text":
                return httpx.Response(
                    422,
                    json={"title": "Unprocessable Entity", "detail": "Non-whitelisted recipient in sandbox."},
                    request=req,
                )
            state["posts"].append((to_num, mtype))
            return httpx.Response(202, json={"message_uuid": f"vonage-part-{len(state['posts'])}"}, request=req)

        def close(self):
            pass

    with (
        patch("app.services.whatsapp_service.httpx.Client", PartialVonageClient),
        patch("app.services.whatsapp_service.time.sleep", return_value=None),
    ):
        # 1. Unreachable / wrong Content-Type aborts cleanly without sending and without leaking token
        bad_media = client.post(
            f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp",
            json={"provider": "vonage"},
            headers=doc_apex,
        )
        assert bad_media.status_code == 502
        detail = bad_media.json()["detail"]
        assert "audio/mpeg" in detail
        assert "?token=" not in detail
        assert len(state["posts"]) == 0

        # 2. Tunnel comes up, Caretaker text fails -> partial failure recorded
        state["media_reachable"] = True
        partial = client.post(
            f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp",
            json={"provider": "vonage"},
            headers=doc_apex,
        )
        assert partial.status_code == 200, partial.text
        pdata = partial.json()
        assert pdata["overall_status"] == "PARTIAL_FAILURE"
        roles = {r["role"]: r for r in pdata["recipients"]}
        assert roles["PATIENT"]["audio_status"] == "SENT"
        assert roles["PATIENT"]["text_status"] == "SENT"
        assert roles["CARETAKER"]["audio_status"] == "SENT"
        assert roles["CARETAKER"]["text_status"] == "FAILED"
        assert "sandbox" in (roles["CARETAKER"]["text_error"] or "").lower()
        assert len(state["posts"]) == 3

        # 3. Retry fixes ONLY Caretaker text
        state["fail_cg_text"] = False
        state["posts"].clear()
        retry = client.post(
            f"/api/v1/conversation/sessions/{sess_id}/send-whatsapp",
            json={"provider": "vonage"},
            headers=doc_apex,
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["overall_status"] == "SENT_AWAITING_DELIVERY"
        assert state["posts"] == [(cg_digits, "text")]


def test_signed_media_proxy_exposes_only_signed_mp3_route():
    """Verifies scripts/start_signed_media_proxy.py blocks non-media routes with 404."""
    import sys
    import threading
    from http.server import HTTPServer

    scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from start_signed_media_proxy import make_handler

    proxy = HTTPServer(("127.0.0.1", 0), make_handler("http://127.0.0.1:9"))
    port = proxy.server_address[1]
    t = threading.Thread(target=proxy.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        assert httpx.get(f"{base}/").status_code == 404
        assert httpx.get(f"{base}/docs").status_code == 404
        assert httpx.get(f"{base}/api/v1/patients/").status_code == 404
        assert httpx.post(f"{base}/api/v1/conversation/whatsapp/media/rec-1/audio.mp3").status_code == 404
        # Matching path attempts upstream proxy (502 when no upstream on port 9), proving whitelist only
        assert httpx.get(f"{base}/api/v1/conversation/whatsapp/media/rec-1/audio.mp3?token=abc").status_code == 502
    finally:
        proxy.shutdown()
        proxy.server_close()


def _goertzel_magnitude(samples, sample_rate: int, target_freq: float) -> float:
    """Computes spectral energy at target_freq using Goertzel DFT bin."""
    if not samples:
        return 0.0
    n = len(samples)
    k = int(0.5 + (n * target_freq) / sample_rate)
    omega = (2.0 * math.pi * k) / n
    coeff = 2.0 * math.cos(omega)
    q1 = 0.0
    q2 = 0.0
    for s in samples:
        q0 = coeff * q1 - q2 + float(s)
        q2 = q1
        q1 = q0
    power = q1 * q1 + q2 * q2 - q1 * q2 * coeff
    return math.sqrt(max(0.0, power)) / n


def _decode_audio_pcm_16k(ffmpeg_exe: str, audio_bytes: bytes, suffix: str):
    with tempfile.TemporaryDirectory() as tmpdir:
        src = os.path.join(tmpdir, f"in{suffix}")
        wav_out = os.path.join(tmpdir, "out.wav")
        with open(src, "wb") as f:
            f.write(audio_bytes)
        proc = subprocess.run(
            [ffmpeg_exe, "-y", "-i", src, "-ac", "1", "-ar", "16000", wav_out],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, f"ffmpeg decode failed: {proc.stderr}"
        with wave.open(wav_out, "rb") as wf:
            raw = wf.readframes(wf.getnframes())
            return struct.unpack(f"<{len(raw) // 2}h", raw)


def test_both_simulator_and_patient_signals_survive_playback_and_mp3_and_one_sided_truthfulness(two_patients_env):
    """
    Regression test proving:
    1) Distinguishably toned simulator prompt (330Hz, 0.0-0.6s) AND patient reply (1100Hz, 0.8-1.4s)
       BOTH survive intact (including the final tail segment) in BOTH the saved .webm playback audio
       AND the converted _wa.mp3 audio served to Vonage/WhatsApp.
    2) When patient microphone audio is missing (has_mic_audio=false), backend & dashboard
       truthfully report captures_both_sides=False instead of falsely showing 'Both Sides'.
    """
    import imageio_ffmpeg
    from app.core.security import create_signed_media_token

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    sr = 16000
    with tempfile.TemporaryDirectory() as tmpdir:
        wav_p = os.path.join(tmpdir, "two_voices.wav")
        webm_p = os.path.join(tmpdir, "two_voices.webm")
        frames = bytearray()
        total_samples = int(sr * 1.4)
        for i in range(total_samples):
            t = i / sr
            if t < 0.6:
                val = int(12000 * math.sin(2.0 * math.pi * 330.0 * t))
            elif t < 0.8:
                val = 0
            else:
                val = int(12000 * math.sin(2.0 * math.pi * 1100.0 * t))
            frames.extend(struct.pack("<h", val))
        with wave.open(wav_p, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(frames))
        subprocess.run(
            [ffmpeg_exe, "-y", "-i", wav_p, "-c:a", "libopus", "-b:a", "48k", webm_p],
            capture_output=True,
            check=True,
            timeout=30,
        )
        two_voice_webm = open(webm_p, "rb").read()

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    p1_id = two_patients_env["p1_id"]

    # 1. Dual-signal recording upload & end-to-end verification
    s1 = client.post("/api/v1/conversation/start", json={"patient_id": p1_id, "recording_consent_confirmed": True}, headers=doc_apex).json()
    sid1 = s1["session_id"]
    client.post(f"/api/v1/conversation/sessions/{sid1}/end?duration_seconds=2", headers=doc_apex)
    up1 = client.post(
        f"/api/v1/conversation/sessions/{sid1}/audio",
        data={
            "channels": "2",
            "duration_seconds": "2",
            "has_mic_audio": "true",
            "has_ai_audio": "true",
            "captures_both_sides": "true",
        },
        files={"audio_file": ("dual.webm", io.BytesIO(two_voice_webm), "audio/webm")},
        headers=doc_apex,
    )
    assert up1.status_code == 200, up1.text
    rec1_id = up1.json()["recording_id"]
    assert up1.json()["captures_both_sides"] is True

    # Fetch playback audio bytes (dashboard / patient playback route)
    pb_res = client.get(f"/api/v1/conversation/recordings/{rec1_id}/audio", headers=doc_apex)
    assert pb_res.status_code == 200
    pb_samples = _decode_audio_pcm_16k(ffmpeg_exe, pb_res.content, ".webm")

    # Fetch signed MP3 audio bytes (Vonage / WhatsApp sharing route)
    signed_tok = create_signed_media_token(rec1_id, sid1, expires_in_seconds=120)
    mp3_res = client.get(f"/api/v1/conversation/whatsapp/media/{rec1_id}/audio.mp3?token={signed_tok}")
    assert mp3_res.status_code == 200
    assert mp3_res.headers.get("content-type", "").startswith("audio/mpeg")
    mp3_samples = _decode_audio_pcm_16k(ffmpeg_exe, mp3_res.content, ".mp3")

    for label, pcm in [("playback_webm", pb_samples), ("shared_mp3", mp3_samples)]:
        assert len(pcm) >= int(sr * 1.25), f"{label} truncated unexpectedly: {len(pcm)} samples"
        first_seg = pcm[int(0.05 * sr):int(0.55 * sr)]
        final_seg = pcm[int(0.85 * sr):int(1.30 * sr)]

        sim_in_first = _goertzel_magnitude(first_seg, sr, 330.0)
        pat_in_first = _goertzel_magnitude(first_seg, sr, 1100.0)
        assert sim_in_first > pat_in_first * 5.0 and sim_in_first > 500, f"{label}: simulator signal weak in first half"

        pat_in_final = _goertzel_magnitude(final_seg, sr, 1100.0)
        sim_in_final = _goertzel_magnitude(final_seg, sr, 330.0)
        assert pat_in_final > sim_in_final * 5.0 and pat_in_final > 500, f"{label}: patient signal missing/cutoff in final half"

    # 2. One-sided upload truthfulness (mic missing -> captures_both_sides must be False)
    s2 = client.post("/api/v1/conversation/start", json={"patient_id": p1_id, "recording_consent_confirmed": True}, headers=doc_apex).json()
    sid2 = s2["session_id"]
    client.post(f"/api/v1/conversation/sessions/{sid2}/end?duration_seconds=1", headers=doc_apex)
    up2 = client.post(
        f"/api/v1/conversation/sessions/{sid2}/audio",
        data={
            "channels": "1",
            "duration_seconds": "1",
            "has_mic_audio": "false",
            "has_ai_audio": "true",
            "captures_both_sides": "false",
        },
        files={"audio_file": ("one_side.webm", io.BytesIO(two_voice_webm), "audio/webm")},
        headers=doc_apex,
    )
    assert up2.status_code == 200
    assert up2.json()["captures_both_sides"] is False

    completed = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    c1 = next(c for c in completed if c["session_id"] == sid1)
    c2 = next(c for c in completed if c["session_id"] == sid2)
    assert c1["captures_both_sides"] is True
    assert c2["captures_both_sides"] is False


def test_multilingual_speech_capabilities_tts_and_devanagari_turn_progression(two_patients_env):
    """
    Verifies English, Hindi, and Marathi voice simulator behavior & truthful capability reporting:
    - /speech-capabilities reports honest native voice availability without faking HI/MR native support
    - /tts produces recordable WAV audio + truthful X-TTS-Native-Language header per language
    - Hindi & Marathi Devanagari spoken replies advance IDENTITY_CHECK, WELLBEING, SYMPTOMS,
      VITALS, MEDICATION (logged as TAKEN!), and HYDRATION cleanly through completion.
    """
    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    p1_id = two_patients_env["p1_id"]

    caps_res = client.get("/api/v1/conversation/speech-capabilities", headers=doc_apex)
    assert caps_res.status_code == 200
    caps = caps_res.json()
    assert set(caps.keys()) == {"en", "hi", "mr"}
    assert caps["en"]["tts_recordable"] is True
    assert caps["hi"]["tts_recordable"] is True
    assert caps["mr"]["tts_recordable"] is True
    # When local Windows SAPI only has EN voices and Sarvam is unconfigured, native_voice_available is False with explicit limitation
    if not caps["hi"]["native_voice_available"]:
        assert caps["hi"]["limitation"] and "hindi" in caps["hi"]["limitation"].lower()
    if not caps["mr"]["native_voice_available"]:
        assert caps["mr"]["limitation"] and "marathi" in caps["mr"]["limitation"].lower()

    for lang_code, sample_prompt in [
        ("en", "Hello, are you feeling well today?"),
        ("hi", "नमस्ते, क्या आप आज ठीक महसूस कर रहे हैं?"),
        ("mr", "नमस्कार, आज तुम्हाला कसे वाटत आहे?"),
    ]:
        tts_res = client.post(
            "/api/v1/conversation/tts",
            json={"text": sample_prompt, "language": lang_code},
            headers=doc_apex,
        )
        assert tts_res.status_code == 200
        assert "audio/" in tts_res.headers.get("content-type", "")
        assert len(tts_res.content) > 128
        assert tts_res.headers.get("x-tts-native-language") in ("true", "false")

    # Exercise full Devanagari turn progression for Hindi and Marathi independently
    from app.models.clinical import VitalReading, SymptomCheckin, MedicationLog, LifestyleLog

    setup_db = SessionLocal()
    try:
        cp = CarePlan(
            patient_id=p1_id,
            is_active=True,
        )
        setup_db.add(cp)
        setup_db.flush()
        med_sched = MedicationSchedule(
            care_plan_id=cp.id,
            patient_id=p1_id,
            medicine_name="Aspirin",
            dosage="75mg",
            frequency="Once daily",
            is_active=True,
        )
        setup_db.add(med_sched)
        setup_db.commit()
    finally:
        setup_db.close()

    lang_scripts = {
        "en": [
            "Yes, this is Aarav speaking.",
            "I am feeling fine today, recovering well.",
            "No pain at all today, 0 out of 10.",
            "Breathing normally, no breathlessness.",
            "Oxygen is 98 percent.",
            "Blood pressure is 120 over 80.",
            "Yes, I took my morning tablet.",
            "Yes, drank 6 glasses of water today.",
        ],
        "hi": [
            "हाँ, मैं बोल रहा हूँ",
            "मैं ठीक हूँ, आज अच्छा लग रहा है",
            "बिल्कुल दर्द नहीं है, शून्य",
            "साँस सामान्य है, कोई तकलीफ नहीं",
            "ऑक्सीजन 98 प्रतिशत है",
            "बीपी 120 और 80 है",
            "हाँ, मैंने सुबह की गोली ले ली है",
            "हाँ, 6 गिलास पानी पिया है",
        ],
        "mr": [
            "हो, मी बोलतेय",
            "आज मला कसं वाटतंय तर छान वाटतंय",
            "अजिबात दुखणे नाही, शून्य",
            "श्वास व्यवस्थित आहे, काही त्रास नाही",
            "ऑक्सिजन 98 टक्के आहे",
            "रक्तदाब 120 आणि 80 आहे",
            "हो, मी सकाळची गोळी घेतली आहे",
            "हो, 6 ग्लास पाणी प्यायलो आहे",
        ],
    }

    try:
        for lang_code, utterances in lang_scripts.items():
            started = client.post(
                "/api/v1/conversation/start",
                json={"patient_id": p1_id, "language": lang_code, "recording_consent_confirmed": True},
                headers=doc_apex,
            )
            assert started.status_code == 200, started.text
            sid = started.json()["session_id"]
            assert started.json()["language"] == lang_code

            completed = False
            med_logged = False
            for text in utterances:
                turn = client.post(
                    "/api/v1/conversation/turn",
                    json={"session_id": sid, "user_speech_text": text, "input_method": "voice"},
                    headers=doc_apex,
                )
                assert turn.status_code == 200, turn.text
                tdata = turn.json()
                assert tdata["language"] == lang_code
                med = (tdata.get("extracted_data") or {}).get("medication")
                if med:
                    assert med["status"] == "TAKEN", f"{lang_code} failed to parse medication TAKEN: {med}"
                    med_logged = True
                if tdata.get("is_completed"):
                    completed = True
                    break
            assert med_logged, f"{lang_code} did not reach/log TAKEN medication"
            assert completed, f"{lang_code} conversation did not complete across replies"
    finally:
        clean_db = SessionLocal()
        sids = [s.id for s in clean_db.query(CallSession).filter(CallSession.patient_id == p1_id).all()]
        if sids:
            clean_db.query(CallTurn).filter(CallTurn.call_session_id.in_(sids)).delete(synchronize_session=False)
        clean_db.query(VitalReading).filter(VitalReading.patient_id == p1_id).delete()
        clean_db.query(SymptomCheckin).filter(SymptomCheckin.patient_id == p1_id).delete()
        clean_db.query(MedicationLog).filter(MedicationLog.patient_id == p1_id).delete()
        clean_db.query(MedicationSchedule).filter(MedicationSchedule.patient_id == p1_id).delete()
        clean_db.query(CarePlan).filter(CarePlan.patient_id == p1_id).delete()
        clean_db.query(LifestyleLog).filter(LifestyleLog.patient_id == p1_id).delete()
        clean_db.commit()
        clean_db.close()


def test_caregiver_verification_repeat_clarification_typed_vs_voice_and_stt_regression(two_patients_env):
    """
    Regression coverage for natural conversation flow, privacy, audio/text distinction, and STT/TTS:
    1. Caregiver speaking in Marathi ("नाही, मी तिची आई बोलतेय.") triggers CAREGIVER_VERIFICATION
       without leaking patient details, blocks unrecognized names, and unlocks after verifying Caregiver Veena.
    2. "प्रश्न पुन्हा सांगा." repeats the same question without advancing steps.
    3. Unclear answer triggers one brief clarification prompt before proceeding.
    4. Each turn is saved once with accurate input_method ("typed" vs "voice"), and appears with
       offset_seconds in GET /calls/completed alongside saved dual-channel WAV/WebM->MP3 audio.
    5. POST /conversation/stt rejects silence with 422 and transcribes spoken WAV with mr-IN/hi-IN/en-IN;
       POST /conversation/tts returns 503 (never silently using en-US) when native Marathi TTS fails.
    """
    from unittest.mock import patch, AsyncMock
    import wave
    import io
    import math
    import struct
    from app.models.patient import Caregiver, Consent
    from app.models.clinical import VitalReading, SymptomCheckin, MedicationLog, LifestyleLog
    from app.core.security import create_signed_media_token

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    p1_id = two_patients_env["p1_id"]

    # Add Caregiver Veena Patil (preserving cg1 Kavita Mehta) cleanly on test patient p1
    db = SessionLocal()
    try:
        cg = Caregiver(
            patient_id=p1_id,
            name="Veena Patil",
            relationship="Mother",
            phone="+919900004399",
            whatsapp_number="+919900004399",
            is_authorized=True,
            consented_channels=["WHATSAPP", "VOICE"],
        )
        db.add(cg)
        consent = db.query(Consent).filter(Consent.patient_id == p1_id).first()
        if consent:
            consent.caregiver_disclosure = True
        else:
            db.add(Consent(patient_id=p1_id, call_recording=True, caregiver_disclosure=True))
        cp = CarePlan(patient_id=p1_id, is_active=True)
        db.add(cp)
        db.flush()
        db.add(
            MedicationSchedule(
                care_plan_id=cp.id,
                patient_id=p1_id,
                medicine_name="Metoprolol",
                dosage="25mg",
                frequency="Once daily",
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()

    try:
        # A. Caregiver fails verification -> patient privacy protected
        s_bad = client.post(
            "/api/v1/conversation/start",
            json={"patient_id": p1_id, "language": "mr", "recording_consent_confirmed": True},
            headers=doc_apex,
        ).json()
        sid_bad = s_bad["session_id"]
        t1 = client.post(
            "/api/v1/conversation/turn",
            json={"session_id": sid_bad, "user_speech_text": "नाही, मी तिची आई बोलतेय.", "input_method": "typed"},
            headers=doc_apex,
        ).json()
        assert t1["next_step_key"] == "CAREGIVER_VERIFICATION"
        assert "नाव" in t1["agent_prompt_text"]

        t2 = client.post(
            "/api/v1/conversation/turn",
            json={"session_id": sid_bad, "user_speech_text": "मी अनोळखी व्यक्ती बोलतेय", "input_method": "voice"},
            headers=doc_apex,
        ).json()
        assert t2["is_completed"] is False
        assert t2["next_step_key"] == "CAREGIVER_VERIFICATION"

        t3 = client.post(
            "/api/v1/conversation/turn",
            json={"session_id": sid_bad, "user_speech_text": "मी तिसरीच व्यक्ती आहे", "input_method": "voice"},
            headers=doc_apex,
        ).json()
        assert t3["is_completed"] is True
        assert t3["disposition"] == "WRONG_PERSON"
        assert "गोपनीयतेसाठी" in t3["agent_prompt_text"]

        # B. Caregiver Veena authorized -> repeat -> clarification -> mixed voice & typed + dual audio upload
        s_ok = client.post(
            "/api/v1/conversation/start",
            json={"patient_id": p1_id, "language": "mr", "recording_consent_confirmed": True},
            headers=doc_apex,
        ).json()
        sid_ok = s_ok["session_id"]

        r1 = client.post(
            "/api/v1/conversation/turn",
            json={"session_id": sid_ok, "user_speech_text": "नाही, मी तिची आई बोलतेय.", "input_method": "typed"},
            headers=doc_apex,
        ).json()
        assert r1["next_step_key"] == "CAREGIVER_VERIFICATION"

        r2 = client.post(
            "/api/v1/conversation/turn",
            json={"session_id": sid_ok, "user_speech_text": "मी वीणा पाटील बोलतेय", "input_method": "voice"},
            headers=doc_apex,
        ).json()
        assert r2["next_step_key"] == "WELLBEING"
        assert r2["input_method"] == "voice"
        assert "कसं वाटतंय" in r2["agent_prompt_text"]

        # Repeat current question -> stays on WELLBEING
        r_rep = client.post(
            "/api/v1/conversation/turn",
            json={"session_id": sid_ok, "user_speech_text": "प्रश्न पुन्हा सांगा.", "input_method": "voice"},
            headers=doc_apex,
        ).json()
        assert r_rep["next_step_key"] == "WELLBEING"
        assert "पुन्हा" in r_rep["agent_prompt_text"]

        # Unclear reply -> asks short clarification once
        r_unc = client.post(
            "/api/v1/conversation/turn",
            json={"session_id": sid_ok, "user_speech_text": "समजलं नाही", "input_method": "typed"},
            headers=doc_apex,
        ).json()
        assert r_unc["next_step_key"] == "WELLBEING"

        # Now clear answer -> moves to SYMPTOMS_PAIN, followed by typed/voice mix to complete
        remaining = [
            ("हो, आज तिला छान वाटतंय", "voice"),
            ("दुखणे नाही, शून्य", "typed"),
            ("श्वास व्यवस्थित आहे, काही त्रास नाही", "voice"),
            ("ऑक्सिजन 98 टक्के आहे", "typed"),
            ("रक्तदाब 120 आणि 80 आहे", "voice"),
            ("हो, सकाळची गोळी घेतली आहे", "typed"),
            ("हो, 6 ग्लास पाणी प्यायले आहे", "voice"),
        ]
        for msg, method in remaining:
            resp = client.post(
                "/api/v1/conversation/turn",
                json={"session_id": sid_ok, "user_speech_text": msg, "input_method": method},
                headers=doc_apex,
            ).json()
            assert resp["input_method"] == method

        assert resp["is_completed"] is True

        # Upload real dual-signal mixed WebM (simulator 330Hz + patient 1100Hz)
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        proc = subprocess.run(
            [
                ffmpeg_exe, "-v", "error", "-y",
                "-f", "lavfi", "-i", "sine=frequency=330:duration=0.9",
                "-f", "lavfi", "-i", "sine=frequency=1100:duration=0.9",
                "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=longest,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono",
                "-c:a", "libopus", "-f", "webm", "pipe:1",
            ],
            capture_output=True,
            timeout=20,
        )
        assert proc.returncode == 0
        up = client.post(
            f"/api/v1/conversation/sessions/{sid_ok}/audio",
            files={"audio_file": ("dual.webm", io.BytesIO(proc.stdout), "audio/webm")},
            data={
                "channels": "2",
                "duration_seconds": "18",
                "has_mic_audio": "true",
                "has_ai_audio": "true",
                "captures_both_sides": "true",
            },
            headers=doc_apex,
        )
        assert up.status_code == 200, up.text
        assert up.json()["captures_both_sides"] is True
        rec_id = up.json()["recording_id"]

        # Verify completed call transcript_turns preserves voice vs typed once per turn & MP3 exports clean dual signal
        comp = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
        item = next(c for c in comp if c["session_id"] == sid_ok)
        turns = item["transcript_turns"]
        assert len(turns) >= 10
        assert any(t["input_method"] == "typed" and t["patient_reply"] == "दुखणे नाही, शून्य" for t in turns)
        assert any(t["input_method"] == "voice" and t["patient_reply"] == "मी वीणा पाटील बोलतेय" for t in turns)
        assert not any(t["input_method"] == "voice" and t["patient_reply"] == "दुखणे नाही, शून्य" for t in turns)
        offsets = [t["offset_seconds"] for t in turns]
        assert offsets == sorted(offsets)

        # Verify signed MP3 endpoint serves valid audio/mpeg for Vonage/WhatsApp
        signed_tok = create_signed_media_token(rec_id, sid_ok, expires_in_seconds=120)
        mp3_res = client.get(f"/api/v1/conversation/whatsapp/media/{rec_id}/audio.mp3?token={signed_tok}")
        assert mp3_res.status_code == 200
        assert mp3_res.headers.get("content-type", "").startswith("audio/mpeg")
        assert len(mp3_res.content) > 500

        # C. /conversation/stt rejects silence with 422, transcribes speech with mr-IN locale
        def _make_wav(freq_hz: float, amp: int) -> bytes:
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                samples = [int(amp * math.sin(2 * math.pi * freq_hz * i / 16000)) for i in range(8000)]
                wf.writeframes(struct.pack("<" + "h" * len(samples), *samples))
            return buf.getvalue()

        silent_wav = _make_wav(440.0, 0)
        sil_res = client.post(
            "/api/v1/conversation/stt",
            files={"audio_file": ("sil.wav", silent_wav, "audio/wav")},
            data={"language": "mr"},
            headers=doc_apex,
        )
        assert sil_res.status_code == 422

        spoken_wav = _make_wav(440.0, 14000)
        with patch("speech_recognition.Recognizer.recognize_google", return_value="हो, मी श्रेया बोलतेय") as mock_stt:
            stt_res = client.post(
                "/api/v1/conversation/stt",
                files={"audio_file": ("voice.wav", spoken_wav, "audio/wav")},
                data={"language": "mr"},
                headers=doc_apex,
            )
            assert stt_res.status_code == 200, stt_res.text
            assert stt_res.json()["transcript"] == "हो, मी श्रेया बोलतेय"
            assert stt_res.json()["locale"] == "mr-IN"
            mock_stt.assert_called_once()
            assert mock_stt.call_args.kwargs.get("language") == "mr-IN"

        # D. Strictly no en-US silent fallback if Marathi TTS provider fails
        with patch("app.services.speech_service._synthesize_edge_neural_mp3", return_value=None):
            mr_tts = client.post(
                "/api/v1/conversation/tts",
                json={"text": "आज तुम्हाला कसं वाटतंय?", "language": "mr"},
                headers=doc_apex,
            )
            assert mr_tts.status_code == 503
            assert "marathi" in mr_tts.json()["detail"].lower()
    finally:
        clean_db = SessionLocal()
        sids = [s.id for s in clean_db.query(CallSession).filter(CallSession.patient_id == p1_id).all()]
        clean_db.query(VitalReading).filter(VitalReading.patient_id == p1_id).delete()
        clean_db.query(SymptomCheckin).filter(SymptomCheckin.patient_id == p1_id).delete()
        clean_db.query(MedicationLog).filter(MedicationLog.patient_id == p1_id).delete()
        clean_db.query(MedicationSchedule).filter(MedicationSchedule.patient_id == p1_id).delete()
        clean_db.query(CarePlan).filter(CarePlan.patient_id == p1_id).delete()
        clean_db.query(LifestyleLog).filter(LifestyleLog.patient_id == p1_id).delete()
        if sids:
            recs = clean_db.query(CallRecording).filter(CallRecording.call_session_id.in_(sids)).all()
            for r in recs:
                if r.storage_path and os.path.exists(r.storage_path):
                    os.remove(r.storage_path)
            clean_db.query(CallRecording).filter(CallRecording.call_session_id.in_(sids)).delete(synchronize_session=False)
            clean_db.query(CallTurn).filter(CallTurn.call_session_id.in_(sids)).delete(synchronize_session=False)
            clean_db.query(CallSession).filter(CallSession.id.in_(sids)).delete(synchronize_session=False)
        clean_db.query(Caregiver).filter(Caregiver.patient_id == p1_id, Caregiver.name == "Veena Patil").delete()
        clean_db.commit()
        clean_db.close()


def test_general_improvement_extraction_preserves_none_and_progression_en_hi_mr(two_patients_env):
    """
    Regression test for WELLBEING extraction accuracy:
    - Replies stating general improvement ("आज मला कालपेक्षा बरं वाटतंय",
      "आज मैं कल से बेहतर महसूस कर रही हूँ", "Today I am feeling better than yesterday.")
      must extract comparison["general"] == "improved" WITHOUT fabricating pain_level=0
      or wound_status="healing_well", must preserve existing findings, and must acknowledge
      improvement while asking the pain follow-up.
    """
    from app.models.clinical import VitalReading, SymptomCheckin, MedicationLog, LifestyleLog
    from app.services.llm_extraction import llm_extraction_service

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    p1_id = two_patients_env["p1_id"]

    # 1. Direct unit check on extractor across MR / HI / EN
    for utt in [
        "आज मला कालपेक्षा बरं वाटतंय",
        "आज मैं कल से बेहतर महसूस कर रही हूँ।",
        "Today I am feeling better than yesterday.",
    ]:
        ext = llm_extraction_service.extract_checkin_symptoms(utt)
        assert ext["comparison"].get("general") == "improved", f"Failed general improvement on: {utt} -> {ext}"
        assert ext["pain_level"] is None, f"Fabricated pain_level on general improvement: {utt} -> {ext}"
        assert ext["wound_status"] is None, f"Fabricated wound_status on general improvement: {utt} -> {ext}"

    # 2. Conversational integration check across MR, HI, and EN (preserving general improvement + NULL pain/wound)
    conv_cases = [
        ("mr", "हो, मी श्रेया बोलतेय", "आज मला कालपेक्षा बरं वाटतंय", "थोडं दुखतंय, ३", "श्वास व्यवस्थित आहे"),
        ("hi", "हाँ, मैं श्रेया बोल रही हूँ।", "आज मैं कल से बेहतर महसूस कर रही हूँ।", "हल्का दर्द है, 2", "साँस सामान्य है"),
        ("en", "Yes, this is Shreya speaking.", "Today I am feeling better than yesterday.", "Mild pain 2 out of 10", "Breathing normally"),
    ]
    try:
        for lang_code, id_reply, wb_reply, pain_reply, breath_reply in conv_cases:
            st = client.post(
                "/api/v1/conversation/start",
                json={"patient_id": p1_id, "language": lang_code, "recording_consent_confirmed": True},
                headers=doc_apex,
            ).json()
            sid = st["session_id"]

            t1 = client.post(
                "/api/v1/conversation/turn",
                json={"session_id": sid, "user_speech_text": id_reply, "input_method": "voice"},
                headers=doc_apex,
            ).json()
            assert t1["next_step_key"] == "WELLBEING"

            t2 = client.post(
                "/api/v1/conversation/turn",
                json={"session_id": sid, "user_speech_text": wb_reply, "input_method": "typed"},
                headers=doc_apex,
            ).json()
            assert t2["next_step_key"] == "SYMPTOMS_PAIN"
            assert t2["input_method"] == "typed"
            prelim = (t2.get("extracted_data") or {}).get("symptoms_preliminary") or {}
            assert prelim.get("comparison", {}).get("general") == "improved"
            assert prelim.get("pain_level") is None
            assert prelim.get("wound_status") is None

            t3 = client.post(
                "/api/v1/conversation/turn",
                json={"session_id": sid, "user_speech_text": pain_reply, "input_method": "voice"},
                headers=doc_apex,
            ).json()
            assert t3["next_step_key"] == "SYMPTOMS_BREATHLESSNESS"
            assert (t3.get("extracted_data") or {}).get("pain_level") in (2, 3)

            t4 = client.post(
                "/api/v1/conversation/turn",
                json={"session_id": sid, "user_speech_text": breath_reply, "input_method": "voice"},
                headers=doc_apex,
            ).json()
            assert t4["next_step_key"] == "VITALS_SPO2"

            chk_db = SessionLocal()
            try:
                ci = chk_db.query(SymptomCheckin).filter(SymptomCheckin.call_session_id == sid).first()
                assert ci is not None
                assert ci.pain_level in (2, 3)
                assert ci.wound_status == "not_assessed"
                assert (ci.comparison_with_yesterday or {}).get("general") == "improved"
            finally:
                chk_db.close()
    finally:
        clean_db = SessionLocal()
        sids = [s.id for s in clean_db.query(CallSession).filter(CallSession.patient_id == p1_id).all()]
        clean_db.query(VitalReading).filter(VitalReading.patient_id == p1_id).delete()
        clean_db.query(SymptomCheckin).filter(SymptomCheckin.patient_id == p1_id).delete()
        clean_db.query(MedicationLog).filter(MedicationLog.patient_id == p1_id).delete()
        clean_db.query(LifestyleLog).filter(LifestyleLog.patient_id == p1_id).delete()
        if sids:
            clean_db.query(CallRecording).filter(CallRecording.call_session_id.in_(sids)).delete(synchronize_session=False)
            clean_db.query(CallTurn).filter(CallTurn.call_session_id.in_(sids)).delete(synchronize_session=False)
            clean_db.query(CallSession).filter(CallSession.id.in_(sids)).delete(synchronize_session=False)
        clean_db.commit()
        clean_db.close()


def test_sms_recording_link_delivery_consent_verification_and_private_playback(two_patients_env, monkeypatch):
    """
    Verifies real SMS recording-link sharing workflow:
    1. When SMS_ENABLED=False, returns honest 503 setup message without pretending SMS delivered.
    2. With mocked Vonage SMS gateway, one doctor click sends neutral HTTPS links (ZERO PHI: no patient name,
       diagnosis, or phone) separately to eligible patient + authorized SMS-consented caretaker.
    3. Blocks duplicate clicks, handles partial failure & retry of only the failed recipient,
       and marks DELIVERED strictly on webhook DLR receipt.
    4. Expiring SMS link requires DOB + recipient phone last-4 verification before streaming private audio,
       supporting caretaker's own authorized verification and returning 403 for wrong identity.
    """
    from app.models.conversation import SmsRecordingDispatch

    doc_apex = _staff_headers("user-neha-101", "dr.neha@apexcare.org", "CLINICIAN", "facility-apex-1")
    p1_id = two_patients_env["p1_id"]
    p_no_cg_id = two_patients_env["p_no_cg_consent_id"]

    # Create completed call with READY dual-channel recording
    st = client.post(
        "/api/v1/conversation/start",
        json={"patient_id": p1_id, "language": "en", "recording_consent_confirmed": True},
        headers=doc_apex,
    ).json()
    sid = st["session_id"]
    client.post(f"/api/v1/conversation/sessions/{sid}/end?duration_seconds=22", headers=doc_apex)
    up = client.post(
        f"/api/v1/conversation/sessions/{sid}/audio",
        data={"channels": "2", "duration_seconds": "22", "has_mic_audio": "true", "has_ai_audio": "true", "captures_both_sides": "true"},
        files={"audio_file": ("call.webm", io.BytesIO(REAL_WEBM_AUDIO), "audio/webm")},
        headers=doc_apex,
    )
    assert up.status_code == 200
    rec_id = up.json()["recording_id"]

    # A. SMS_ENABLED=false -> honest 503 setup message
    monkeypatch.setattr(settings, "SMS_ENABLED", False)
    r_disabled = client.post(f"/api/v1/conversation/sessions/{sid}/send-sms", headers=doc_apex)
    assert r_disabled.status_code == 503
    assert "SMS sender setup required" in r_disabled.json()["detail"]

    # B. Mocked Vonage SMS provider with HTTPS playback URL & partial failure -> retry -> DLR webhook
    monkeypatch.setattr(settings, "SMS_ENABLED", True)
    monkeypatch.setattr(settings, "SMS_PROVIDER", "vonage")
    monkeypatch.setattr(settings, "SMS_PUBLIC_BASE_URL", "https://care-audit.example.test")
    monkeypatch.setattr(settings, "VONAGE_API_KEY", "test_v_key")
    monkeypatch.setattr(settings, "VONAGE_API_SECRET", "test_v_secret")

    sent_sms_calls = []
    fail_caretaker_once = {"flag": True}

    class _FakeSmsClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def post(self, url, **kwargs):
            data = kwargs.get("data") or {}
            sent_sms_calls.append({"url": url, "to": data.get("to"), "text": data.get("text")})
            if data.get("to") == two_patients_env["cg1_phone"].lstrip("+") and fail_caretaker_once["flag"]:
                fail_caretaker_once["flag"] = False
                return httpx.Response(200, json={"messages": [{"status": "4", "error-text": "Transient carrier error"}]})
            return httpx.Response(
                200,
                json={"messages": [{"status": "0", "message-id": f"sms-msg-{len(sent_sms_calls)}"}]},
            )

    with patch("app.services.sms_service.httpx.Client", _FakeSmsClient):
        r1 = client.post(f"/api/v1/conversation/sessions/{sid}/send-sms", headers=doc_apex)
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["overall_status"] == "PARTIAL_FAILURE"
        assert len(sent_sms_calls) == 2

        # Retry -> skips already-SENT patient, retries ONLY failed caretaker
        r2 = client.post(f"/api/v1/conversation/sessions/{sid}/send-sms", headers=doc_apex)
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert len(sent_sms_calls) == 3  # Only 1 extra HTTP send!
        assert all(recp["status"] == "SENT" for recp in d2["recipients"])

        # Duplicate click -> sends 0 additional SMS
        r3 = client.post(f"/api/v1/conversation/sessions/{sid}/send-sms", headers=doc_apex)
        assert r3.status_code == 200
        assert r3.json()["already_sent"] is True
        assert len(sent_sms_calls) == 3

    # Verify neutral SMS body (ZERO PHI) & collect both tokens
    assert all("Aarav" not in m["text"] and "Mehta" not in m["text"] and "Post-PCI" not in m["text"] for m in sent_sms_calls)
    patient_sms_text = next(m["text"] for m in sent_sms_calls if m["to"] == two_patients_env["p1_phone"].lstrip("+"))
    caretaker_sms_text = [m["text"] for m in sent_sms_calls if m["to"] == two_patients_env["cg1_phone"].lstrip("+")][-1]
    assert "https://care-audit.example.test/sms-recording/" in patient_sms_text
    assert "https://care-audit.example.test/sms-recording/" in caretaker_sms_text

    # Before DLR webhook: NOT marked DELIVERED
    comp_before = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    item_before = next(c for c in comp_before if c["session_id"] == sid)
    assert item_before["all_sms_delivered"] is False

    # DLR webhook marks patient DELIVERED
    p_msg_id = next(r["message_id"] for r in d2["recipients"] if r["role"] == "PATIENT")
    wh = client.post("/api/v1/conversation/sms/webhook", json={"messageId": p_msg_id, "status": "delivered"})
    assert wh.status_code == 200 and wh.json()["updated"] == 1

    # Extract tokens & test pre-verification zero-PHI + recipient verification + private playback
    p_tok = patient_sms_text.split("token=")[-1].strip()
    cg_tok = caretaker_sms_text.split("token=")[-1].strip()

    meta_res = client.get(f"/api/v1/conversation/sms-access/{rec_id}?token={p_tok}")
    assert meta_res.status_code == 200
    assert "Aarav" not in meta_res.text and "Post-PCI" not in meta_res.text

    # Unverified direct audio access blocked with 403
    unauth_audio = client.get(f"/api/v1/conversation/sms-access/{rec_id}/audio")
    assert unauth_audio.status_code == 403

    # Wrong DOB or wrong last4 returns 403
    bad_ver = client.post(
        f"/api/v1/conversation/sms-access/{rec_id}/verify",
        json={"token": p_tok, "phone_last4": "0000", "date_of_birth": "1972-04-10"},
    )
    assert bad_ver.status_code == 403

    # Valid patient verification unlocks private audio
    ok_p = client.post(
        f"/api/v1/conversation/sms-access/{rec_id}/verify",
        json={"token": p_tok, "phone_last4": two_patients_env["p1_phone"][-4:], "date_of_birth": "1972-04-10"},
    )
    assert ok_p.status_code == 200, ok_p.text
    p_audio_res = client.get(f"/api/v1/conversation/sms-access/{rec_id}/audio?access_token={ok_p.json()['access_token']}")
    assert p_audio_res.status_code == 200 and len(p_audio_res.content) > 500

    # Valid authorized caretaker verification also unlocks playback independently
    ok_cg = client.post(
        f"/api/v1/conversation/sms-access/{rec_id}/verify",
        json={"token": cg_tok, "phone_last4": two_patients_env["cg1_phone"][-4:], "date_of_birth": "1972-04-10"},
    )
    assert ok_cg.status_code == 200, ok_cg.text
    assert ok_cg.json()["recipient_role"] == "CARETAKER"

    # Caretaker SMS consent / disclosure enforcement: patient without caregiver_disclosure blocks caretaker SMS
    st2 = client.post(
        "/api/v1/conversation/start",
        json={"patient_id": p_no_cg_id, "language": "en", "recording_consent_confirmed": True},
        headers=doc_apex,
    ).json()
    sid2 = st2["session_id"]
    client.post(f"/api/v1/conversation/sessions/{sid2}/end?duration_seconds=10", headers=doc_apex)
    client.post(
        f"/api/v1/conversation/sessions/{sid2}/audio",
        data={"channels": "2", "duration_seconds": "10", "has_mic_audio": "true", "has_ai_audio": "true", "captures_both_sides": "true"},
        files={"audio_file": ("call2.webm", io.BytesIO(REAL_WEBM_AUDIO), "audio/webm")},
        headers=doc_apex,
    )
    comp2 = client.get("/api/v1/conversation/calls/completed", headers=doc_apex).json()
    item2 = next(c for c in comp2 if c["session_id"] == sid2)
    cg_sms_spec = next(r for r in item2["sms_recipients"] if r["role"] == "CARETAKER")
    assert cg_sms_spec["eligible"] is False
    assert "consent" in (cg_sms_spec["issue_reason"] or "").lower()

    # Clean up extra test records
    clean_db = SessionLocal()
    try:
        for r_obj in clean_db.query(CallRecording).filter(CallRecording.call_session_id.in_([sid, sid2])).all():
            if r_obj.storage_path and os.path.exists(r_obj.storage_path):
                os.remove(r_obj.storage_path)
        clean_db.query(SmsRecordingDispatch).filter(SmsRecordingDispatch.call_session_id.in_([sid, sid2])).delete(synchronize_session=False)
        clean_db.query(CallRecording).filter(CallRecording.call_session_id.in_([sid, sid2])).delete(synchronize_session=False)
        clean_db.query(CallSession).filter(CallSession.id.in_([sid, sid2])).delete(synchronize_session=False)
        clean_db.commit()
    finally:
        clean_db.close()
