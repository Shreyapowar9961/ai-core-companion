import json
import re
from typing import Dict, Any, Optional
from app.core.config import settings
from app.services.language_service import LanguageService

class LLMExtractionService:
    """
    Structured Clinical Extraction: Maps patient conversational responses into structured
    vitals and symptom models using regex patterns and language models for entity recognition.
    """

    def __init__(self):
        self.provider = settings.LLM_PROVIDER
        self.api_key = settings.OPENAI_API_KEY
        self.model = settings.OPENAI_MODEL

    def extract_checkin_symptoms(self, transcript: str) -> Dict[str, Any]:
        """
        Extracts structured symptom severity (pain, weakness, dizziness, breathlessness, etc.)
        from conversational speech transcript across English, Hindi, and Marathi (Latin & Devanagari).
        """
        result: Dict[str, Any] = {
            "pain_level": None,
            "breathlessness": None,
            "dizziness": None,
            "weakness": None,
            "fever": None,
            "wound_status": None,
            "comparison": {},
            "other_verbatim": None
        }

        normalized_transcript = LanguageService.normalize_indic_digits_and_words(transcript)
        transcript_lower = normalized_transcript.lower()

        no_pain_explicit = any(w in transcript_lower for w in [
            "no pain", "0 pain", "zero pain", "zero", "शून्य", "बिल्कुल नहीं", "दर्द नहीं", "दुखणे नाही", "अजिबात नाही", "अजिबात दुखत नाही"
        ])

        # Extract pain score (0-10) ONLY when pain is actually referenced or numerically rated
        pain_match = re.search(r"(\b\d{1,2}\b)(?:\s*(?:out of 10|/10|scale))?", transcript_lower)
        has_pain_kw = any(w in transcript_lower for w in [
            "pain", "dard", "dukh", "tras", "दर्द", "दुख", "वेदना", "त्रास", "तकलीफ", "तकलीफ़"
        ])
        if no_pain_explicit:
            result["pain_level"] = 0
        elif has_pain_kw or pain_match:
            if pain_match:
                val = int(pain_match.group(1))
                if 0 <= val <= 10:
                    result["pain_level"] = val
            elif any(w in transcript_lower for w in ["severe", "bahut", "khup", "बहुत", "तेज", "खूप", "तीव्र", "असह्य"]):
                result["pain_level"] = 8
            elif any(w in transcript_lower for w in ["mild", "thoda", "thodasa", "हल्का", "थोडा", "थोड़े", "थोडे"]):
                result["pain_level"] = 3
            elif has_pain_kw:
                result["pain_level"] = 5

        # Extract breathlessness ONLY when breathing is mentioned
        has_breath_no = any(w in transcript_lower for w in [
            "no breathlessness", "breathing normally", "सामान्य", "तकलीफ नहीं", "तकलीफ़ नहीं", "त्रास नाही", "व्यवस्थित"
        ])
        has_breath_kw = any(w in transcript_lower for w in [
            "breathless", "short of breath", "difficulty breathing", "saas", "dam", "dhap",
            "साँस", "सांस", "श्वास", "धाप", "फूलती"
        ])
        if has_breath_no:
            result["breathlessness"] = "none"
        elif has_breath_kw:
            if any(w in transcript_lower for w in ["severe", "bahut", "khup", "बहुत", "ज्यादा", "खूप", "तीव्र", "अडचण"]):
                result["breathlessness"] = "severe"
            elif any(w in transcript_lower for w in ["mild", "thoda", "थोड़ी", "थोडा", "थोडी"]):
                result["breathlessness"] = "mild"
            else:
                result["breathlessness"] = "moderate"

        # Extract dizziness
        if any(w in transcript_lower for w in ["dizzy", "dizziness", "chhakkar", "chakkar", "चक्कर", "गरगर"]):
            result["dizziness"] = "moderate"

        # Extract fever
        if any(w in transcript_lower for w in ["fever", "bukhar", "taap", "garam", "बुखार", "ताप"]):
            if any(w in transcript_lower for w in ["high", "tez", "तेज", "खूप"]):
                result["fever"] = "high"
            else:
                result["fever"] = "mild"

        # Extract wound status ONLY when wound/incision terms are explicitly mentioned
        has_wound_kw = any(w in transcript_lower for w in [
            "wound", "incision", "stitch", "stitches", "scar", "cut", "dressing",
            "जखम", "घाव", "टाके", "टांके", "मलमपट्टी", "पट्टी"
        ])
        if any(w in transcript_lower for w in ["pus", "discharge", "paani", "rakht", "bleeding", "मवाद", "रक्त"]):
            result["wound_status"] = "discharge"
        elif any(w in transcript_lower for w in ["redness", "lal", "laal", "लाल"]):
            result["wound_status"] = "redness"
        elif has_wound_kw and any(w in transcript_lower for w in [
            "healing", "clean", "dry", "good", "fine", "better", "स्वच्छ", "ठीक", "बरं", "बरी", "अच्छा"
        ]):
            result["wound_status"] = "healing_well"

        # Extract comparison with yesterday (improved, unchanged, worsened) across EN/HI/MR
        improved_terms = [
            "better", "improved", "improving", "recovering well", "feeling good", "feeling fine",
            "sudhaar", "accha", "thik", "bara", "baram",
            "ठीक", "अच्छा", "बेहतर", "सुधार", "तबीयत ठीक",
            "बरं", "बर", "बरे", "छान", "बरी", "चांगलं", "चांगली", "सुधारणा"
        ]
        worsened_terms = [
            "worse", "worsened", "kharab", "jyada", "waait", "traas vadla",
            "खराब", "ज्यादा", "बिगड़", "वाईट", "वाढला", "जास्त त्रास", "कालपेक्षा जास्त"
        ]
        unchanged_terms = [
            "same", "waisa hi", "tasach", "no change", "वैसा ही", "उतना ही", "तसंच", "कालसारखंच"
        ]
        if any(w in transcript_lower for w in worsened_terms):
            result["comparison"]["general"] = "worsened"
            if result["breathlessness"] not in (None, "none"):
                result["comparison"]["breathlessness"] = "worsened"
            if result["pain_level"] is not None and result["pain_level"] > 0:
                result["comparison"]["pain"] = "worsened"
        elif any(w in transcript_lower for w in improved_terms):
            result["comparison"]["general"] = "improved"
            if result["breathlessness"] not in (None, "none"):
                result["comparison"]["breathlessness"] = "improved"
        elif any(w in transcript_lower for w in unchanged_terms):
            result["comparison"]["general"] = "unchanged"

        # Check for unlisted symptoms (CI-04)
        outside_terms = ["vomit", "ultee", "rash", "khujli", "loose motion", "headache", "sar dard", "उल्टी", "डोकेदुखी", "सिर दर्द"]
        for t in outside_terms:
            if t in transcript_lower:
                result["other_verbatim"] = transcript

        return result

    def extract_vitals(self, vital_type: str, transcript: str) -> Dict[str, Any]:
        """
        Extracts numbers and units for vitals from speech.
        """
        numbers = re.findall(r"\b\d+(?:\.\d+)?\b", transcript)
        if not numbers:
            return {"value": None, "secondary_value": None, "confirmed": False}

        if vital_type in ["BP", "BP_SYSTOLIC"]:
            sys = float(numbers[0])
            dia = float(numbers[1]) if len(numbers) > 1 else None
            return {"value": sys, "secondary_value": dia, "confirmed": True}
        else:
            return {"value": float(numbers[0]), "secondary_value": None, "confirmed": True}

llm_extraction_service = LLMExtractionService()
