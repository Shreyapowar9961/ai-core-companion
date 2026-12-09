import uuid
import re
from datetime import datetime, date, timedelta
from typing import Dict, Any, Optional, List, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import select, desc
from app.models.patient import Patient, CarePlan, Caregiver, Consent
from app.models.clinical import (
    MedicationSchedule, MedicationLog, VitalsThreshold, VitalReading,
    SymptomCheckin, LifestyleLog
)
from app.models.conversation import CallSession, CallTurn
from app.models.appointment import Appointment
from app.models.knowledge import KnowledgeArticle, DeclinedQueryLog
from app.models.rules_alert import Alert
from app.services.language_service import LanguageService
from app.services.rules_engine import RulesEngine
from app.services.llm_extraction import llm_extraction_service
from app.core.audit import log_audit_event

def phrase_matches(phrase: str, text: str) -> bool:
    """Matches words or multi-word phrases using word boundaries to prevent substring collisions."""
    p = phrase.strip().lower()
    t = text.lower()
    if not p:
        return False
    if any(0x0900 <= ord(c) <= 0x097F for c in p):
        pattern = r"(?:^|[\s,।!?.]|\b)" + re.escape(p) + r"(?:$|[\s,।!?.]|\b)"
        return bool(re.search(pattern, t))
    pattern = r"(?:\b|^)" + re.escape(p) + r"(?:\b|$)"
    return bool(re.search(pattern, t))


class ConversationService:
    """
    Care Conversation State Engine
    """

    STEPS_ORDER = [
        "IDENTITY_CHECK",
        "CAREGIVER_VERIFICATION",
        "LANGUAGE_CHECK",
        "WELLBEING",
        "SYMPTOMS_PAIN",
        "SYMPTOMS_BREATHLESSNESS",
        "VITALS_SPO2",
        "VITALS_BP",
        "MEDICATION",
        "LIFESTYLE_HYDRATION",
        "APPOINTMENT",
        "WRAP_UP"
    ]

    REPEAT_TRIGGERS = [
        "repeat", "say again", "pardon", "again please", "once more", "did not hear", "didn't hear",
        "फिर से", "दोबारा", "फिर बोलिए", "फिरे पूछिए", "समझ नहीं आया",
        "पुन्हा सांगा", "पुन्हा विचारा", "परत सांगा", "परत विचारा", "नीट ऐकू आलं नाही", "नीट ऐकू आले नाही",
    ]

    CAREGIVER_SPEAKER_TERMS = [
        "mother", "mom", "father", "dad", "wife", "husband", "spouse", "son", "daughter",
        "brother", "sister", "caregiver", "caretaker", "guardian", "family member",
        "आई", "बाबा", "मुलगा", "मुलगी", "पती", "पत्नी", "भाऊ", "बहीण", "काळजीवाहक",
        "माँ", "माता", "पिता", "बेटा", "बेटी", "पति", "पत्नी", "देखभालकर्ता",
        "aai", "baba", "mummy", "papa", "maji", "tichi aai", "tyachi aai",
    ]

    @classmethod
    def initiate_session(
        cls,
        db: Session,
        patient_id: str,
        call_type: str = "MORNING_CHECKIN",
        direction: str = "OUTBOUND",
        caller_phone: Optional[str] = None
    ) -> CallSession:
        patient = db.get(Patient, patient_id)
        if not patient:
            raise ValueError(f"Patient {patient_id} not found")

        consent_stmt = select(Consent).where(Consent.patient_id == patient_id)
        consent = db.execute(consent_stmt).scalars().first()
        if not consent or not consent.voice_contact or patient.status == "CONSENT_WITHDRAWN":
            raise ValueError("Outbound call blocked: Explicit patient voice contact consent not granted or withdrawn.")

        session = CallSession(
            patient_id=patient_id,
            direction=direction,
            call_type=call_type,
            status="IN_PROGRESS",
            disposition="IN_PROGRESS",
            language_used=patient.preferred_language or "en",
            current_step_key="IDENTITY_CHECK",
            caller_phone=caller_phone or patient.phone,
            created_at=datetime.utcnow()
        )
        db.add(session)
        db.commit()
        db.refresh(session)

        log_audit_event(
            db=db,
            event_type="CALL_INITIATED",
            actor_id="SYSTEM",
            actor_role="SYSTEM",
            resource="call_session",
            details={
                "session_id": session.id,
                "direction": direction,
                "call_type": call_type,
                "language": session.language_used
            },
            patient_id=patient_id
        )

        return session

    @classmethod
    def get_initial_prompt(cls, db: Session, session: CallSession) -> Tuple[str, str]:
        patient = db.get(Patient, session.patient_id)
        lang = session.language_used

        prompt = LanguageService.get_prompt(
            "IDENTITY_VERIFICATION",
            lang=lang,
            name=patient.first_name
        )
        ctx = dict(session.resume_context or {})
        ctx["last_agent_prompt"] = prompt
        session.resume_context = ctx
        db.commit()
        return prompt, "IDENTITY_CHECK"

    @classmethod
    def _save_and_return_turn(
        cls,
        db: Session,
        session: CallSession,
        patient: Patient,
        current_step: str,
        next_step: str,
        agent_response_text: str,
        user_speech: str,
        lang: str,
        turn_index: int,
        input_method: str,
        turn_extracted_data: Dict[str, Any],
        resume_ctx: Dict[str, Any],
        is_completed: bool = False,
        disposition: Optional[str] = None,
        is_red_flag: bool = False,
        is_transferred: bool = False,
        intent: Optional[str] = None,
    ) -> Dict[str, Any]:
        resume_ctx["last_agent_prompt"] = agent_response_text
        session.current_step_key = next_step
        session.resume_context = resume_ctx
        if is_completed:
            session.status = "COMPLETED"
            if disposition:
                session.disposition = disposition
            session.duration_seconds = max(10, (turn_index + 1) * 15)

        normalized_input_method = "typed" if str(input_method).lower() == "typed" else "voice"
        turn = CallTurn(
            call_session_id=session.id,
            turn_index=turn_index,
            step_key=current_step,
            agent_prompt=agent_response_text,
            patient_audio_transcript=user_speech,
            detected_language=lang,
            intent=intent,
            input_method=normalized_input_method,
            extracted_entities=turn_extracted_data,
            was_unanswered=False,
        )
        db.add(turn)
        db.commit()

        log_audit_event(
            db=db,
            event_type="CALL_TURN_COMPLETED",
            actor_id="AI_COMPANION",
            actor_role="SYSTEM",
            resource="call_turn",
            details={
                "session_id": session.id,
                "turn": turn_index,
                "step": current_step,
                "next_step": next_step,
                "input_method": normalized_input_method,
                "extracted": turn_extracted_data,
            },
            patient_id=patient.id,
        )

        return {
            "session_id": session.id,
            "turn_index": turn_index,
            "step_key": current_step,
            "next_step_key": next_step,
            "agent_prompt_text": agent_response_text,
            "language": lang,
            "input_method": normalized_input_method,
            "is_completed": is_completed,
            "is_transferred": is_transferred,
            "disposition": disposition if is_completed else None,
            "is_red_flag": is_red_flag,
            "extracted_data": turn_extracted_data,
        }

    @classmethod
    def process_turn(
        cls,
        db: Session,
        session_id: str,
        user_speech: str,
        input_method: str = "voice",
    ) -> Dict[str, Any]:
        session = db.get(CallSession, session_id)
        if not session:
            raise ValueError(f"Session {session_id} not found")

        patient = db.get(Patient, session.patient_id)
        current_step = session.current_step_key
        resume_ctx = dict(session.resume_context or {})
        lang = session.language_used
        turn_index = len(session.turns or [])

        # 1. Mid-conversation Language Switch (LN-03)
        new_lang = LanguageService.detect_language_switch_request(user_speech)
        if new_lang and new_lang != lang:
            session.language_used = new_lang
            lang = new_lang
            patient.preferred_language = new_lang
            db.commit()

        speech_lower = user_speech.lower()

        # 1.5 Repeat Question Handling (must preserve current step & prompt)
        if any(phrase_matches(t, speech_lower) or t in speech_lower for t in cls.REPEAT_TRIGGERS):
            last_prompt = resume_ctx.get("last_agent_prompt") or LanguageService.get_prompt(
                "IDENTITY_VERIFICATION", lang=lang, name=patient.first_name
            )
            prefix = LanguageService.get_prompt("REPEAT_QUESTION_PREFIX", lang=lang)
            repeated_prompt = f"{prefix} {last_prompt}".strip()
            return cls._save_and_return_turn(
                db=db,
                session=session,
                patient=patient,
                current_step=current_step,
                next_step=current_step,
                agent_response_text=repeated_prompt,
                user_speech=user_speech,
                lang=lang,
                turn_index=turn_index,
                input_method=input_method,
                turn_extracted_data={"action": "repeat_question"},
                resume_ctx=resume_ctx,
                intent="REPEAT_QUESTION",
            )

        # 2. Transfer to Human Clinician Request (CV-07)
        if any(term in speech_lower for term in [
            "speak to doctor", "talk to doctor", "talk to nurse", "connect me", "connect to", "human", "care team",
            "doctor se baat", "nurse se baat", "doctorashi bola", "डॉक्टरांशी बोलायचं"
        ]):
            session.transferred_to_human = True
            session.transfer_reason = "Patient voice request"
            msg = LanguageService.get_prompt("TRANSFER_CALLBACK_LOGGED", lang=lang)
            return cls._save_and_return_turn(
                db=db,
                session=session,
                patient=patient,
                current_step="TRANSFER",
                next_step="TRANSFER",
                agent_response_text=msg,
                user_speech=user_speech,
                lang=lang,
                turn_index=turn_index,
                input_method=input_method,
                turn_extracted_data={"action": "human_transfer_requested"},
                resume_ctx=resume_ctx,
                is_completed=True,
                disposition="PARTIAL",
                is_transferred=True,
                intent="HUMAN_TRANSFER",
            )

        # 3. Check for Medication Dosage Guardrail (MD-07, KQ-03)
        if any(term in speech_lower for term in [
            "increase dose", "decrease dose", "change dose", "double the tablet",
            "dosage badha do", "dawa badha do", "goli kami karu ka", "dosage change", "गोळी बदलू का", "डोस बदलू"
        ]):
            declined_log = DeclinedQueryLog(
                patient_id=patient.id,
                call_session_id=session.id,
                query_text=user_speech,
                query_type="DOSAGE",
                routed_to="TREATING_DOCTOR",
                standard_response_delivered="Standard dosage guardrail script delivered. Clinician callback queued."
            )
            db.add(declined_log)
            db.flush()

            guardrail_prompt = LanguageService.get_prompt(
                "MEDICATION_DOSAGE_GUARDRAIL",
                lang=lang,
                doctor_name=patient.treating_doctor_name or "your doctor"
            )
            return cls._save_and_return_turn(
                db=db,
                session=session,
                patient=patient,
                current_step=current_step,
                next_step=current_step,
                agent_response_text=guardrail_prompt,
                user_speech=user_speech,
                lang=lang,
                turn_index=turn_index,
                input_method=input_method,
                turn_extracted_data={"guardrail_triggered": "MD-07_DOSAGE_ROUTED"},
                resume_ctx=resume_ctx,
                intent="DOSAGE_GUARDRAIL",
            )

        # 4. Step Processing State Machine
        turn_extracted_data: Dict[str, Any] = {}
        next_step = current_step
        agent_response_text = ""
        is_completed = False
        disposition = "IN_PROGRESS"
        is_red_flag = False

        if current_step == "IDENTITY_CHECK":
            inquiry_terms = [
                "who is this", "who is calling", "who are you", "who is speaking",
                "kaun bol raha", "kaun hai", "kon boltoy", "kon ahe", "koni call kela",
                "कौन बोल रहा", "कौन है", "कोण बोलतंय", "कोण आहे"
            ]
            caregiver_claimed = any(
                phrase_matches(t, speech_lower) or t in speech_lower for t in cls.CAREGIVER_SPEAKER_TERMS
            )
            affirmative_terms = [
                "yes", "speaking", "ha", "haan", "ho", "me boltoy", "bol raha hu",
                "it's me", "this is", "myself", "i am", "sure", "okay", "correct",
                "right", "yep", "yeah", "ji haan", "mi ahe", "boltoy", "boltey", "bolte",
                "bol raha hoon", "bol rahi hoon", "ahe", "speaking here",
                "हाँ", "हां", "जी हाँ", "जी हां", "हो", "होय", "मी आहे",
                "बोलतोय", "बोलतेय", "बोलते", "बोल रहा हूँ", "बोल रही हूँ", "बोल रहा हु"
            ]
            refusal_terms = [
                "wrong number", "not him", "not her", "not speaking",
                "nahi hai", "wrong person", "galat number", "chuki cha number", "not available", "nahi boltoy",
                "गलत नंबर", "चूकीचा नंबर", "उपलब्ध नाही", "wrong"
            ]
            bare_negative = any(
                phrase_matches(t, speech_lower) for t in ["no", "nahi", "नहीं", "नही", "नाही", "नाहीये"]
            )
            patient_name_present = any(
                phrase_matches(part, speech_lower) or LanguageService.caregiver_name_matches(part, user_speech)
                for part in [patient.first_name, patient.last_name] if part and len(part) > 2
            )
            is_inquiry = any(phrase_matches(t, speech_lower) for t in inquiry_terms)
            is_affirmative = (
                not caregiver_claimed
                and not is_inquiry
                and (any(phrase_matches(term, speech_lower) for term in affirmative_terms) or patient_name_present)
            )
            is_refusal = (not caregiver_claimed) and (
                any(phrase_matches(term, speech_lower) for term in refusal_terms)
                or (bare_negative and not is_affirmative)
            )

            if caregiver_claimed:
                # Protect patient details until caregiver disclosure consent and caregiver identity are verified
                consent_rec = db.execute(select(Consent).where(Consent.patient_id == patient.id)).scalars().first()
                if consent_rec is not None and not consent_rec.caregiver_disclosure:
                    agent_response_text = LanguageService.get_prompt("UNAUTHORIZED_CALLER_REFUSAL", lang=lang, name=patient.first_name)
                    return cls._save_and_return_turn(
                        db=db, session=session, patient=patient, current_step=current_step, next_step=current_step,
                        agent_response_text=agent_response_text, user_speech=user_speech, lang=lang,
                        turn_index=turn_index, input_method=input_method,
                        turn_extracted_data={"caller_verified": False, "caregiver_disclosure_blocked": True},
                        resume_ctx=resume_ctx, is_completed=True, disposition="WRONG_PERSON",
                        intent="CAREGIVER_BLOCKED",
                    )

                auth_cgs = db.execute(
                    select(Caregiver).where(Caregiver.patient_id == patient.id, Caregiver.is_authorized == True)
                ).scalars().all()
                matched_cg = next(
                    (cg for cg in auth_cgs if LanguageService.caregiver_name_matches(cg.name, user_speech)),
                    None,
                )
                if matched_cg:
                    resume_ctx["caller_verified"] = True
                    resume_ctx["speaker_role"] = "CAREGIVER"
                    resume_ctx["verified_caregiver_name"] = matched_cg.name
                    next_step = "WELLBEING"
                    turn_extracted_data = {"caller_verified": True, "speaker_role": "CAREGIVER", "caregiver_name": matched_cg.name}
                    agent_response_text = LanguageService.get_prompt(
                        "CAREGIVER_AUTHORIZED_WELCOME",
                        lang=lang,
                        caregiver_name=matched_cg.name.split()[0],
                        patient_name=patient.first_name,
                    )
                else:
                    next_step = "CAREGIVER_VERIFICATION"
                    turn_extracted_data = {"speaker_role": "CAREGIVER_PENDING_VERIFICATION"}
                    agent_response_text = LanguageService.get_prompt("CAREGIVER_IDENTITY_ASK", lang=lang)
            elif is_affirmative:
                resume_ctx["caller_verified"] = True
                resume_ctx["speaker_role"] = "PATIENT"
                next_step = "WELLBEING"
                turn_extracted_data = {"caller_verified": True, "speaker_role": "PATIENT"}
                agent_response_text = LanguageService.get_prompt(
                    "WELLBEING_MORNING" if session.call_type == "MORNING_CHECKIN" else "WELLBEING_EVENING",
                    lang=lang,
                    name=patient.first_name
                )
            elif is_refusal:
                agent_response_text = LanguageService.get_prompt(
                    "UNAUTHORIZED_CALLER_REFUSAL",
                    lang=lang,
                    name=patient.first_name
                )
                return cls._save_and_return_turn(
                    db=db, session=session, patient=patient, current_step=current_step, next_step=current_step,
                    agent_response_text=agent_response_text, user_speech=user_speech, lang=lang,
                    turn_index=turn_index, input_method=input_method,
                    turn_extracted_data={"caller_verified": False},
                    resume_ctx=resume_ctx, is_completed=True, disposition="WRONG_PERSON",
                    intent="IDENTITY_REFUSED",
                )
            else:
                retries = resume_ctx.get("identity_retries", 0)
                if retries < 2:
                    resume_ctx["identity_retries"] = retries + 1
                    agent_response_text = LanguageService.get_prompt(
                        "IDENTITY_CLARIFICATION",
                        lang=lang,
                        name=patient.first_name
                    )
                    next_step = "IDENTITY_CHECK"
                else:
                    agent_response_text = LanguageService.get_prompt(
                        "UNAUTHORIZED_CALLER_REFUSAL",
                        lang=lang,
                        name=patient.first_name
                    )
                    return cls._save_and_return_turn(
                        db=db, session=session, patient=patient, current_step=current_step, next_step=current_step,
                        agent_response_text=agent_response_text, user_speech=user_speech, lang=lang,
                        turn_index=turn_index, input_method=input_method,
                        turn_extracted_data={"caller_verified": False},
                        resume_ctx=resume_ctx, is_completed=True, disposition="WRONG_PERSON",
                        intent="IDENTITY_FAILED",
                    )

        elif current_step == "CAREGIVER_VERIFICATION":
            consent_rec = db.execute(select(Consent).where(Consent.patient_id == patient.id)).scalars().first()
            if consent_rec is not None and not consent_rec.caregiver_disclosure:
                agent_response_text = LanguageService.get_prompt("UNAUTHORIZED_CALLER_REFUSAL", lang=lang, name=patient.first_name)
                return cls._save_and_return_turn(
                    db=db, session=session, patient=patient, current_step=current_step, next_step=current_step,
                    agent_response_text=agent_response_text, user_speech=user_speech, lang=lang,
                    turn_index=turn_index, input_method=input_method,
                    turn_extracted_data={"caller_verified": False, "caregiver_disclosure_blocked": True},
                    resume_ctx=resume_ctx, is_completed=True, disposition="WRONG_PERSON",
                    intent="CAREGIVER_BLOCKED",
                )
            auth_cgs = db.execute(
                select(Caregiver).where(Caregiver.patient_id == patient.id, Caregiver.is_authorized == True)
            ).scalars().all()
            matched_cg = next(
                (cg for cg in auth_cgs if LanguageService.caregiver_name_matches(cg.name, user_speech)),
                None,
            )
            if matched_cg:
                resume_ctx["caller_verified"] = True
                resume_ctx["speaker_role"] = "CAREGIVER"
                resume_ctx["verified_caregiver_name"] = matched_cg.name
                next_step = "WELLBEING"
                turn_extracted_data = {"caller_verified": True, "speaker_role": "CAREGIVER", "caregiver_name": matched_cg.name}
                agent_response_text = LanguageService.get_prompt(
                    "CAREGIVER_AUTHORIZED_WELCOME",
                    lang=lang,
                    caregiver_name=matched_cg.name.split()[0],
                    patient_name=patient.first_name,
                )
            else:
                cg_retries = resume_ctx.get("cg_verify_retries", 0)
                if cg_retries < 1:
                    resume_ctx["cg_verify_retries"] = cg_retries + 1
                    next_step = "CAREGIVER_VERIFICATION"
                    turn_extracted_data = {"caller_verified": False}
                    agent_response_text = LanguageService.get_prompt("CAREGIVER_CLARIFY_NAME", lang=lang)
                else:
                    agent_response_text = LanguageService.get_prompt("UNAUTHORIZED_CALLER_REFUSAL", lang=lang, name=patient.first_name)
                    return cls._save_and_return_turn(
                        db=db, session=session, patient=patient, current_step=current_step, next_step=current_step,
                        agent_response_text=agent_response_text, user_speech=user_speech, lang=lang,
                        turn_index=turn_index, input_method=input_method,
                        turn_extracted_data={"caller_verified": False},
                        resume_ctx=resume_ctx, is_completed=True, disposition="WRONG_PERSON",
                        intent="CAREGIVER_UNAUTHORIZED",
                    )

        elif current_step == "WELLBEING":
            unclear_terms = ["what", "huh", "hmm", "काय", "समजलं नाही", "समझ नहीं आया", "कळलं नाही"]
            if (len(user_speech.strip()) < 2 or any(phrase_matches(u, speech_lower) for u in unclear_terms)) and not resume_ctx.get("clarify_WELLBEING"):
                resume_ctx["clarify_WELLBEING"] = True
                next_step = "WELLBEING"
                turn_extracted_data["clarification_requested"] = True
                agent_response_text = LanguageService.get_prompt("CLARIFY_YES_NO", lang=lang)
            else:
                extracted = llm_extraction_service.extract_checkin_symptoms(user_speech)
                resume_ctx["wellbeing_transcript"] = user_speech
                resume_ctx["extracted_symptoms"] = extracted
                if extracted.get("comparison"):
                    existing_cmp = dict(resume_ctx.get("symptom_comparison") or {})
                    existing_cmp.update(extracted["comparison"])
                    resume_ctx["symptom_comparison"] = existing_cmp
                if extracted.get("pain_level") is not None:
                    resume_ctx["pain_level"] = extracted["pain_level"]
                if extracted.get("wound_status") is not None:
                    resume_ctx["wound_status"] = extracted["wound_status"]
                if extracted.get("other_verbatim"):
                    resume_ctx["other_verbatim"] = extracted["other_verbatim"]
                turn_extracted_data["symptoms_preliminary"] = extracted

                next_step = "SYMPTOMS_PAIN"
                if (extracted.get("comparison") or {}).get("general") == "improved":
                    agent_response_text = LanguageService.get_prompt("WELLBEING_IMPROVED_ACK_PAIN_PROMPT", lang=lang)
                else:
                    agent_response_text = LanguageService.get_prompt("WELLBEING_ACK_PAIN_PROMPT", lang=lang)

        elif current_step == "SYMPTOMS_PAIN":
            extracted = llm_extraction_service.extract_checkin_symptoms(user_speech)
            pain_level = extracted.get("pain_level")
            if pain_level is None:
                # Explicitly preserve any prior finding rather than fabricating pain_level=0
                pain_level = resume_ctx.get("pain_level")
            if pain_level is not None:
                resume_ctx["pain_level"] = pain_level
                turn_extracted_data["pain_level"] = pain_level
            if extracted.get("wound_status") is not None:
                resume_ctx["wound_status"] = extracted["wound_status"]
            if extracted.get("comparison"):
                existing_cmp = dict(resume_ctx.get("symptom_comparison") or {})
                existing_cmp.update(extracted["comparison"])
                resume_ctx["symptom_comparison"] = existing_cmp

            if pain_level is not None and pain_level >= 8:
                is_red_flag = True
                agent_response_text = LanguageService.get_prompt("EMERGENCY_RED_FLAG_SCRIPT", lang=lang)
                merged_cmp = dict(resume_ctx.get("symptom_comparison") or {})
                merged_cmp["pain"] = "worsened"
                checkin = SymptomCheckin(
                    patient_id=patient.id,
                    call_session_id=session.id,
                    checkin_type=session.call_type,
                    pain_level=pain_level,
                    wound_status=resume_ctx.get("wound_status") or "not_assessed",
                    comparison_with_yesterday=merged_cmp,
                )
                db.add(checkin)
                db.flush()
                RulesEngine.evaluate_symptom_checkin(db, patient.id, checkin)
                session.status = "COMPLETED"
                session.disposition = "COMPLETED"
                is_completed = True
            else:
                next_step = "SYMPTOMS_BREATHLESSNESS"
                agent_response_text = LanguageService.get_prompt("SYMPTOMS_BREATHLESSNESS", lang=lang)

        elif current_step == "SYMPTOMS_BREATHLESSNESS":
            extracted = llm_extraction_service.extract_checkin_symptoms(user_speech)
            breathlessness = extracted.get("breathlessness") or "none"
            merged_comparison = dict(resume_ctx.get("symptom_comparison") or {})
            merged_comparison.update(extracted.get("comparison") or {})
            resume_ctx["breathlessness"] = breathlessness
            resume_ctx["symptom_comparison"] = merged_comparison
            if extracted.get("wound_status") is not None:
                resume_ctx["wound_status"] = extracted["wound_status"]
            turn_extracted_data["breathlessness"] = breathlessness
            turn_extracted_data["comparison"] = merged_comparison

            checkin = SymptomCheckin(
                patient_id=patient.id,
                call_session_id=session.id,
                checkin_type=session.call_type,
                pain_level=resume_ctx.get("pain_level") if resume_ctx.get("pain_level") is not None else 0,
                breathlessness=breathlessness,
                wound_status=resume_ctx.get("wound_status") or "not_assessed",
                comparison_with_yesterday=merged_comparison,
                other_symptoms_verbatim=extracted.get("other_verbatim") or resume_ctx.get("other_verbatim"),
            )
            db.add(checkin)
            db.flush()
            alerts = RulesEngine.evaluate_symptom_checkin(db, patient.id, checkin)
            if any(a.severity == "CRITICAL" for a in alerts):
                is_red_flag = True
                agent_response_text = LanguageService.get_prompt("EMERGENCY_RED_FLAG_SCRIPT", lang=lang)
                session.status = "COMPLETED"
                session.disposition = "COMPLETED"
                is_completed = True
            else:
                next_step = "VITALS_SPO2"
                agent_response_text = LanguageService.get_prompt("VITALS_SPO2_PROMPT", lang=lang)

        elif current_step == "VITALS_SPO2":
            parsed = LanguageService.parse_vitals_reading_from_speech("SPO2", user_speech)
            if not parsed or parsed[0] is None:
                reading = VitalReading(
                    patient_id=patient.id,
                    call_session_id=session.id,
                    vital_type="SPO2",
                    value=None,
                    unit="%",
                    status="NOT_PROVIDED",
                    voice_confirmed=False,
                    notes="Patient did not measure or provide SpO2"
                )
                db.add(reading)
                db.flush()
                next_step = "VITALS_BP"
                agent_response_text = LanguageService.get_prompt("VITALS_BP_PROMPT", lang=lang)
            else:
                val = parsed[0]
                status, alert = RulesEngine.evaluate_vital_reading(
                    db=db,
                    patient_id=patient.id,
                    vital_type="SPO2",
                    value=val,
                    unit="%"
                )
                if status == "IMPLAUSIBLE":
                    agent_response_text = LanguageService.get_prompt("VITALS_IMPLAUSIBLE_REASK", lang=lang, value=val)
                    next_step = "VITALS_SPO2"
                else:
                    reading = VitalReading(
                        patient_id=patient.id,
                        call_session_id=session.id,
                        vital_type="SPO2",
                        value=val,
                        unit="%",
                        status=status,
                        voice_confirmed=True
                    )
                    db.add(reading)
                    db.flush()
                    resume_ctx["spo2"] = val
                    turn_extracted_data["spo2"] = val
                    if status == "CRITICAL":
                        is_red_flag = True
                        agent_response_text = LanguageService.get_prompt("EMERGENCY_RED_FLAG_SCRIPT", lang=lang)
                        session.status = "COMPLETED"
                        session.disposition = "COMPLETED"
                        is_completed = True
                    else:
                        readback = LanguageService.get_prompt("VITALS_CONFIRMATION_READBACK", lang=lang, vital_name="Oxygen SpO2", value=val, unit="%")
                        bp_prompt = LanguageService.get_prompt("VITALS_BP_PROMPT", lang=lang)
                        agent_response_text = f"{readback} {bp_prompt}"
                        next_step = "VITALS_BP"

        elif current_step == "VITALS_BP":
            parsed = LanguageService.parse_vitals_reading_from_speech("BP", user_speech)
            bp_readback = ""
            if not parsed or parsed[0] is None:
                reading = VitalReading(
                    patient_id=patient.id,
                    call_session_id=session.id,
                    vital_type="BP_SYSTOLIC",
                    value=None,
                    unit="mmHg",
                    status="NOT_PROVIDED",
                    notes="Patient did not measure BP"
                )
                db.add(reading)
                db.flush()
            else:
                sys, dia = parsed
                status, alert = RulesEngine.evaluate_vital_reading(
                    db=db,
                    patient_id=patient.id,
                    vital_type="BP_SYSTOLIC",
                    value=sys,
                    secondary_value=dia,
                    unit="mmHg"
                )
                reading = VitalReading(
                    patient_id=patient.id,
                    call_session_id=session.id,
                    vital_type="BP_SYSTOLIC",
                    value=sys,
                    secondary_value=dia,
                    unit="mmHg",
                    status=status,
                    voice_confirmed=True
                )
                db.add(reading)
                db.flush()
                resume_ctx["bp_sys"] = sys
                resume_ctx["bp_dia"] = dia
                turn_extracted_data["bp"] = f"{sys}/{dia}"
                bp_val_str = f"{int(sys)} over {int(dia)}" if dia else f"{int(sys)}"
                bp_readback = LanguageService.get_prompt(
                    "VITALS_CONFIRMATION_READBACK",
                    lang=lang,
                    vital_name="Blood Pressure",
                    value=bp_val_str,
                    unit="mmHg"
                )

            med_stmt = select(MedicationSchedule).where(
                MedicationSchedule.patient_id == patient.id,
                MedicationSchedule.is_active == True
            )
            meds = db.execute(med_stmt).scalars().all()
            if meds:
                first_med = meds[0]
                resume_ctx["current_med_id"] = first_med.id
                resume_ctx["current_med_name"] = first_med.medicine_name
                med_prompt = LanguageService.get_prompt(
                    "MEDICATION_REMINDER",
                    lang=lang,
                    medicine_name=first_med.medicine_name,
                    dosage=first_med.dosage
                )
                agent_response_text = f"{bp_readback} {med_prompt}".strip()
                next_step = "MEDICATION"
            else:
                hydr_prompt = LanguageService.get_prompt("LIFESTYLE_HYDRATION_PROMPT", lang=lang)
                agent_response_text = f"{bp_readback} {hydr_prompt}".strip()
                next_step = "LIFESTYLE_HYDRATION"

        elif current_step == "MEDICATION":
            med_status, med_reason = LanguageService.parse_code_mixed_medication_response(user_speech)
            med_name = resume_ctx.get("current_med_name", "Prescribed Medication")
            med_id = resume_ctx.get("current_med_id")

            if med_status == "DEFERRED":
                med_log = MedicationLog(
                    patient_id=patient.id,
                    medication_schedule_id=med_id,
                    medicine_name=med_name,
                    scheduled_time=datetime.utcnow(),
                    status="DEFERRED",
                    stated_reason="Patient requested reminder later",
                    deferral_count=1,
                    recorded_via="VOICE_CALL"
                )
                db.add(med_log)
                db.flush()
                ack = LanguageService.get_prompt("MEDICATION_DEFERRED_ACK", lang=lang)
            elif med_status == "TAKEN":
                med_log = MedicationLog(
                    patient_id=patient.id,
                    medication_schedule_id=med_id,
                    medicine_name=med_name,
                    scheduled_time=datetime.utcnow(),
                    actual_time=datetime.utcnow(),
                    status="TAKEN",
                    recorded_via="VOICE_CALL"
                )
                db.add(med_log)
                db.flush()
                ack = LanguageService.get_prompt("MEDICATION_TAKEN_ACK", lang=lang, medicine_name=med_name)
            elif med_status == "MISSED":
                med_log = MedicationLog(
                    patient_id=patient.id,
                    medication_schedule_id=med_id,
                    medicine_name=med_name,
                    scheduled_time=datetime.utcnow(),
                    status="MISSED",
                    stated_reason=med_reason or "Patient reported missed dose",
                    recorded_via="VOICE_CALL"
                )
                db.add(med_log)
                db.flush()
                RulesEngine.evaluate_medication_miss(db, patient.id, med_name)
                ack = LanguageService.get_prompt("MEDICATION_MISSED_ACK", lang=lang, medicine_name=med_name)
            else:
                if not resume_ctx.get("clarify_MEDICATION"):
                    resume_ctx["clarify_MEDICATION"] = True
                    next_step = "MEDICATION"
                    turn_extracted_data["medication"] = {"name": med_name, "status": "CLARIFY_REQUESTED", "reason": None}
                    agent_response_text = LanguageService.get_prompt("CLARIFY_YES_NO", lang=lang)
                    return cls._save_and_return_turn(
                        db=db,
                        session=session,
                        patient=patient,
                        current_step=current_step,
                        next_step=next_step,
                        agent_response_text=agent_response_text,
                        user_speech=user_speech,
                        lang=lang,
                        turn_index=turn_index,
                        input_method=input_method,
                        turn_extracted_data=turn_extracted_data,
                        resume_ctx=resume_ctx,
                        intent="CLARIFY_MEDICATION",
                    )
                med_log = MedicationLog(
                    patient_id=patient.id,
                    medication_schedule_id=med_id,
                    medicine_name=med_name,
                    scheduled_time=datetime.utcnow(),
                    status="PENDING",
                    stated_reason="Unclear patient response",
                    recorded_via="VOICE_CALL"
                )
                db.add(med_log)
                db.flush()
                ack = LanguageService.get_prompt("MEDICATION_UNCLEAR_ACK", lang=lang)

            turn_extracted_data["medication"] = {"name": med_name, "status": med_status, "reason": med_reason}
            hydr_prompt = LanguageService.get_prompt("LIFESTYLE_HYDRATION_PROMPT", lang=lang)
            agent_response_text = f"{ack} {hydr_prompt}"
            next_step = "LIFESTYLE_HYDRATION"

        elif current_step == "LIFESTYLE_HYDRATION":
            hydr_positive = any(t in speech_lower for t in [
                "yes", "ha", "haan", "ho", "drank", "piya", "हाँ", "हां", "हो", "होय", "पिया", "प्यायलो", "पिऊन"
            ])
            log = LifestyleLog(
                patient_id=patient.id,
                log_type="HYDRATION",
                target_value=8.0,
                actual_value=5.0 if hydr_positive else 2.0,
                unit="glasses",
                completion_status="COMPLETED" if hydr_positive else "PARTIAL",
                recorded_at=datetime.utcnow()
            )
            db.add(log)
            db.flush()

            app_stmt = select(Appointment).where(
                Appointment.patient_id == patient.id,
                Appointment.scheduled_time >= datetime.utcnow()
            ).order_by(Appointment.scheduled_time).limit(1)
            appt = db.execute(app_stmt).scalars().first()

            if appt:
                next_step = "APPOINTMENT"
                resume_ctx["current_appointment_id"] = appt.id
                time_str = appt.scheduled_time.strftime("%A, %d %B at %I:%M %p")
                agent_response_text = LanguageService.get_prompt(
                    "APPOINTMENT_PROMPT",
                    lang=lang,
                    appointment_type=appt.appointment_type.replace('_', ' '),
                    facility=appt.doctor_facility_name,
                    time_str=time_str
                )
            else:
                next_step = "WRAP_UP"
                agent_response_text = LanguageService.get_prompt(
                    "WRAP_UP_COMPLETE",
                    lang=lang,
                    name=patient.first_name
                )
                is_completed = True
                disposition = "COMPLETED"

        elif current_step == "APPOINTMENT":
            appt_id = resume_ctx.get("current_appointment_id")
            ack = ""
            if appt_id:
                appt = db.get(Appointment, appt_id)
                if appt:
                    if any(w in speech_lower for w in [
                        "yes", "ha", "haan", "ho", "attend", "confirm",
                        "हाँ", "हां", "हो", "होय", "उपस्थित", "राहीन", "रहूँगा", "आऊँगा", "येईन"
                    ]):
                        appt.status = "CONFIRMED"
                        appt.attendance_confirmed_at = datetime.utcnow()
                        ack = LanguageService.get_prompt("APPOINTMENT_CONFIRMED", lang=lang)
                    elif any(w in speech_lower for w in ["reschedule", "change time", "badal do", "बदल", "पुढच्या", "अगले"]):
                        appt.status = "RESCHEDULE_REQUESTED"
                        appt.reschedule_reason = user_speech
                        appt.reschedule_task_created = True
                        ack = LanguageService.get_prompt("APPOINTMENT_RESCHEDULE", lang=lang)
                    elif any(w in speech_lower for w in ["no", "cannot", "nahi", "cancel"]):
                        appt.status = "DECLINED"
                        appt.decline_reason = user_speech
                        ack = LanguageService.get_prompt("APPOINTMENT_DECLINED", lang=lang)
                    db.commit()

            next_step = "WRAP_UP"
            wrap = LanguageService.get_prompt("WRAP_UP_COMPLETE", lang=lang, name=patient.first_name)
            agent_response_text = f"{ack} {wrap}".strip() if ack else wrap
            is_completed = True
            disposition = "COMPLETED"

        return cls._save_and_return_turn(
            db=db,
            session=session,
            patient=patient,
            current_step=current_step,
            next_step=next_step,
            agent_response_text=agent_response_text,
            user_speech=user_speech,
            lang=lang,
            turn_index=turn_index,
            input_method=input_method,
            turn_extracted_data=turn_extracted_data,
            resume_ctx=resume_ctx,
            is_completed=is_completed,
            disposition=disposition if is_completed else None,
            is_red_flag=is_red_flag,
        )

    @classmethod
    def resume_interrupted_session(
        cls,
        db: Session,
        session_id: str
    ) -> Dict[str, Any]:
        session = db.get(CallSession, session_id)
        if not session:
            raise ValueError(f"Session {session_id} not found")

        patient = db.get(Patient, session.patient_id)
        lang = session.language_used
        interrupted_step = session.current_step_key or "WELLBEING"

        prompt = f"Welcome back {patient.first_name}. We were interrupted during your check-in. Let us continue from where we left off."
        if interrupted_step == "VITALS_BP":
            prompt += " " + LanguageService.get_prompt("VITALS_BP_PROMPT", lang=lang)
        elif interrupted_step == "VITALS_SPO2":
            prompt += " " + LanguageService.get_prompt("VITALS_SPO2_PROMPT", lang=lang)
        elif interrupted_step == "MEDICATION":
            prompt += " " + LanguageService.get_prompt("MEDICATION_REMINDER", lang=lang, medicine_name="your medication", dosage="prescribed dose")
        else:
            prompt += " " + LanguageService.get_prompt("WELLBEING_MORNING", lang=lang, name=patient.first_name)

        session.status = "IN_PROGRESS"
        session.interrupted_at = None
        db.commit()

        return {
            "session_id": session.id,
            "resumed_at_step": interrupted_step,
            "agent_prompt_text": prompt,
            "language": lang,
            "saved_context": session.resume_context
        }

    @classmethod
    def handle_call_disposition(
        cls,
        db: Session,
        session_id: str,
        disposition: str,
        is_simulation: bool = False,
        notes: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Processes call disposition with bounded exponential backoff retry scheduling
        and clinical escalation rules when retry limits are reached.
        """
        session = db.get(CallSession, session_id)
        if not session:
            raise ValueError(f"Session {session_id} not found")

        patient = db.get(Patient, session.patient_id)
        retry_limit = patient.retry_limit if patient else 3

        session.disposition = disposition

        if disposition == "COMPLETED":
            session.status = "COMPLETED"
            session.is_deferred = False
            session.deferred_until = None
            db.commit()

            log_audit_event(
                db=db,
                event_type="CALL_COMPLETED",
                actor_id="AI_COMPANION",
                actor_role="SYSTEM",
                resource="call_session",
                details={"session_id": session.id, "disposition": "COMPLETED"},
                patient_id=session.patient_id
            )
            return {
                "message": "Call completed successfully.",
                "session_id": session.id,
                "status": "COMPLETED",
                "disposition": "COMPLETED",
                "retry_count": session.retry_count
            }

        # Failed / Unreachable / Deferred call attempt
        if disposition in ["NO_ANSWER", "BUSY", "UNREACHABLE", "DECLINED", "DISCONNECTED"]:
            session.retry_count = (session.retry_count or 0) + 1

            if session.retry_count >= retry_limit:
                session.status = "FAILED"
                session.is_deferred = False
                session.deferred_until = None
                db.commit()

                # Trigger clinical alert only for real operational failures (never for UI simulation demo)
                escalated = False
                if not is_simulation and patient:
                    RulesEngine.evaluate_contact_failure(
                        db=db,
                        patient_id=patient.id,
                        retry_count=session.retry_count,
                        retry_limit=retry_limit,
                        last_disposition=disposition
                    )
                    escalated = True

                log_audit_event(
                    db=db,
                    event_type="CALL_RETRY_LIMIT_EXHAUSTED",
                    actor_id="AI_COMPANION",
                    actor_role="SYSTEM",
                    resource="call_session",
                    details={
                        "session_id": session.id,
                        "retry_count": session.retry_count,
                        "retry_limit": retry_limit,
                        "is_simulation": is_simulation,
                        "escalated": escalated
                    },
                    patient_id=session.patient_id
                )

                return {
                    "message": f"Retry limit reached ({session.retry_count}/{retry_limit}).",
                    "session_id": session.id,
                    "status": "FAILED",
                    "disposition": disposition,
                    "retry_count": session.retry_count,
                    "retry_limit": retry_limit,
                    "escalated": escalated,
                    "is_simulation": is_simulation
                }
            else:
                # Bounded exponential backoff: attempt 1 -> 15 min, attempt 2 -> 45 min, attempt 3+ -> 120 min
                backoff_schedule = [15, 45, 120]
                backoff_index = min(session.retry_count - 1, len(backoff_schedule) - 1)
                backoff_mins = backoff_schedule[backoff_index]
                scheduled_retry_time = datetime.utcnow() + timedelta(minutes=backoff_mins)

                session.status = "RETRY_SCHEDULED"
                session.is_deferred = True
                session.deferred_until = scheduled_retry_time
                db.commit()

                log_audit_event(
                    db=db,
                    event_type="CALL_RETRY_SCHEDULED",
                    actor_id="AI_COMPANION",
                    actor_role="SYSTEM",
                    resource="call_session",
                    details={
                        "session_id": session.id,
                        "retry_count": session.retry_count,
                        "retry_limit": retry_limit,
                        "backoff_minutes": backoff_mins,
                        "scheduled_retry_at": scheduled_retry_time.isoformat(),
                        "is_simulation": is_simulation
                    },
                    patient_id=session.patient_id
                )

                return {
                    "message": f"Retry #{session.retry_count} scheduled with {backoff_mins}m backoff.",
                    "session_id": session.id,
                    "status": "RETRY_SCHEDULED",
                    "disposition": disposition,
                    "retry_count": session.retry_count,
                    "retry_limit": retry_limit,
                    "next_retry_at": scheduled_retry_time.isoformat(),
                    "backoff_minutes": backoff_mins,
                    "is_simulation": is_simulation
                }

        # Any other custom disposition
        session.status = "FAILED"
        session.is_deferred = False
        db.commit()
        return {
            "message": f"Disposition recorded: {disposition}",
            "session_id": session.id,
            "status": "FAILED",
            "disposition": disposition
        }
