import re
from typing import Dict, Any, Optional, Tuple

class LanguageService:
    """
    Multilingual Care Conversation & Localization Service
    Supports Marathi ('mr'), Hindi ('hi'), and English ('en') (LN-01).
    Extensible architecture to further regional languages without redesign.
    """

    SUPPORTED_LANGUAGES = ["en", "hi", "mr"]
    
    # Prompt library for unhurried, elder-friendly conversations (CV-02, LN-05)
    PROMPTS: Dict[str, Dict[str, str]] = {
        "WELCOME_FIRST_CALL": {
            "en": "Hello {name}, this is your AI Care Companion from {facility}. I will be calling you daily to check on your recovery. Are you comfortable speaking in English, or would you prefer Hindi or Marathi?",
            "hi": "नमस्ते {name} जी, मैं {facility} से आपका AI केयर साथी बात कर रहा हूँ। मैं आपकी सेहत जानने के लिए रोज़ कॉल करूँगा। क्या आप हिंदी में बात करना चाहेंगे?",
            "mr": "नमस्कार {name} जी, मी {facility} कडून तुमचा AI केअर सोबती बोलत आहे. मी दररोज तुमच्या प्रकृतीची विचारपूस करण्यासाठी कॉल करेन. आपण मराठीत बोलणे पसंत कराल का?"
        },
        "IDENTITY_VERIFICATION": {
            "en": "Hello! To protect your privacy, could you confirm if I am speaking with {name}?",
            "hi": "नमस्ते। आपकी गोपनीयता के लिए, क्या आप बता सकते हैं कि मैं {name} जी से बात कर रही हूँ?",
            "mr": "नमस्कार. मी {name} यांच्याशी बोलतेय का?"
        },
        "CAREGIVER_IDENTITY_ASK": {
            "en": "Thank you for letting me know. Before I share any health details, could you please tell me your full name to verify caregiver authorization?",
            "hi": "बताने के लिए धन्यवाद। किसी भी स्वास्थ्य जानकारी से पहले, पहचान की पुष्टि के लिए कृपया अपना पूरा नाम बताइए?",
            "mr": "ठीक आहे. रुग्णाच्या माहितीच्या सुरक्षेसाठी, कृपया तुमचं पूर्ण नाव सांगाल का?"
        },
        "CAREGIVER_AUTHORIZED_WELCOME": {
            "en": "Thank you, {caregiver_name}. Your authorization is verified. How is {patient_name} feeling overall today?",
            "hi": "धन्यवाद {caregiver_name} जी, आपकी पहचान की पुष्टि हो गई है। आज {patient_name} कैसा महसूस कर रही हैं?",
            "mr": "धन्यवाद {caregiver_name} जी, ओळख पटली आहे. आज {patient_name} यांना कसं वाटतंय?"
        },
        "CAREGIVER_CLARIFY_NAME": {
            "en": "I could not match that name to an authorized caregiver on record yet. Could you repeat your full name clearly?",
            "hi": "यह नाम रिकॉर्ड में दर्ज अधिकृत देखभालकर्ता से मेल नहीं खाया। कृपया अपना पूरा नाम स्पष्ट बताएँ?",
            "mr": "तुमचं नाव नोंदवलेल्या अधिकृत काळजीवाहकाशी जुळलं नाही. कृपया पूर्ण नाव स्पष्ट सांगाल का?"
        },
        "REPEAT_QUESTION_PREFIX": {
            "en": "Certainly, let me repeat that:",
            "hi": "जी हाँ, मैं फिर से पूछती हूँ:",
            "mr": "हो नक्कीच, मी पुन्हा विचारते:"
        },
        "UNAUTHORIZED_CALLER_REFUSAL": {
            "en": "Thank you for answering. For patient confidentiality, I can only discuss care details with the patient or an authorized caregiver. Goodbye.",
            "hi": "कॉल उठाने के लिए धन्यवाद। मरीज की गोपनीयता के लिए, मैं केवल मरीज या अधिकृत देखभालकर्ता से ही बात कर सकती हूँ। नमस्ते।",
            "mr": "कॉल घेतल्याबद्दल धन्यवाद. गोपनीयतेसाठी मी फक्त रुग्ण किंवा अधिकृत काळजीवाहकांशीच बोलू शकते. नमस्कार."
        },
        "WELLBEING_MORNING": {
            "en": "Good morning {name}. How are you feeling overall today? Take your time.",
            "hi": "नमस्ते {name} जी। आज आप कैसा महसूस कर रहे हैं? आराम से बताइए।",
            "mr": "नमस्कार {name}. आज तुम्हाला कसं वाटतंय?"
        },
        "WELLBEING_EVENING": {
            "en": "Good evening {name}. How did your day go, and how are you feeling this evening?",
            "hi": "शुभ संध्या {name} जी। आज शाम आपकी तबीयत कैसी लग रही है?",
            "mr": "शुभ संध्याकाळ {name}. आज संध्याकाळी तुम्हाला कसं वाटतंय?"
        },
        "SYMPTOMS_PAIN": {
            "en": "Are you experiencing any pain today? If yes, please rate it from 0 to 10.",
            "hi": "क्या आज आपको कहीं दर्द महसूस हो रहा है? यदि हाँ, तो 0 से 10 में कितना दर्द है?",
            "mr": "तुम्हाला कुठे दुखतंय का? असल्यास ० ते १० मध्ये किती?"
        },
        "SYMPTOMS_BREATHLESSNESS": {
            "en": "Thank you. Have you felt any shortness of breath or trouble breathing today?",
            "hi": "ठीक है। क्या आज आपको साँस लेने में कोई तकलीफ़ या बेचैनी हुई है?",
            "mr": "ठीक आहे. पुढचा प्रश्न विचारते. आज तुम्हाला श्वास घ्यायला काही त्रास किंवा धाप लागतेय का?"
        },
        "CLARIFY_YES_NO": {
            "en": "Sorry, I did not quite catch a clear answer. Could you tell me in a short sentence or yes/no?",
            "hi": "माफ़ कीजिए, मैं स्पष्ट समझ नहीं पाई। कृपया संक्षेप में हाँ या नहीं में बताइए?",
            "mr": "माफ करा, मला नीट समजलं नाही. कृपया हो, नाही किंवा थोडक्यात सांगाल का?"
        },
        "SYMPTOMS_PREVIOUS_COMPARISON": {
            "en": "Yesterday you mentioned feeling {previous_symptom}. Is that feeling better, the same, or worse today?",
            "hi": "कल आपने {previous_symptom} के बारे में बताया था। आज वह पहले से बेहतर है, वैसा ही है, या ज्यादा खराब है?",
            "mr": "काल तुम्ही {previous_symptom} बद्दल सांगितले होते. आज त्यात सुधारणा झाली आहे, तसेच आहे, की जास्त त्रास होत आहे?"
        },
        "MEDICATION_REMINDER": {
            "en": "It is time for your {medicine_name}, {dosage}. Have you taken this dose?",
            "hi": "अब आपकी {medicine_name}, {dosage} दवा का समय है। क्या आपने यह ले ली है?",
            "mr": "ठीक आहे. आता तुमच्या {medicine_name}, {dosage} गोळीची वेळ झाली आहे. तुम्ही घेतली का?"
        },
        "MEDICATION_REASON_INQUIRY": {
            "en": "Understood. Could you share the reason for missing this dose? For example, side effects or forgetting?",
            "hi": "समझ गया। क्या आप बता सकते हैं कि दवा न लेने का क्या कारण था? जैसे कि कोई समस्या या भूल जाना?",
            "mr": "समजले. हे औषध न घेण्याचे कारण सांगू शकाल का? जसे की काही त्रास किंवा विसर पडणे?"
        },
        "MEDICATION_DOSAGE_GUARDRAIL": {
            "en": "I cannot advise on changing your dose or stopping medications. Please take only the exact dosage prescribed by {doctor_name}. I will alert your care team to contact you regarding dosage questions.",
            "hi": "मैं दवा की खुराक बदलने या बंद करने की सलाह नहीं दे सकता। कृपया केवल {doctor_name} द्वारा लिखी गई खुराक ही लें। मैं आपकी स्वास्थ्य टीम को इस बारे में सूचित कर रहा हूँ।",
            "mr": "मी औषधाची मात्रा बदलण्याचा किंवा बंद करण्याचा सल्ला देऊ शकत नाही. कृपया फक्त {doctor_name} यांनी दिलेली नेमकी मात्राच घ्या. मी तुमच्या डॉक्टरांच्या टीमला माहिती देत आहे."
        },
        "VITALS_BP_PROMPT": {
            "en": "Could you share your blood pressure reading today, for example 120 over 80?",
            "hi": "क्या आप आज का ब्लड प्रेशर बता सकते हैं, जैसे 120 और 80?",
            "mr": "ठीक आहे. आज तुमचा बीपी किती आला, जसं १२० आणि ८०?"
        },
        "VITALS_SPO2_PROMPT": {
            "en": "Thank you. Please share your pulse oximeter oxygen reading, SpO2 percentage.",
            "hi": "ठीक है। अब अपने ऑक्सीमीटर की ऑक्सीजन रीडिंग बताइए।",
            "mr": "ठीक आहे. पुढचा प्रश्न विचारते. ऑक्सिमीटरवर ऑक्सिजन किती टक्के दाखवतंय?"
        },
        "VITALS_CONFIRMATION_READBACK": {
            "en": "I noted your {vital_name} as {value} {unit}.",
            "hi": "मैंने {vital_name} {value} {unit} दर्ज कर लिया है।",
            "mr": "मी {vital_name} {value} {unit} नोंदवलं आहे."
        },
        "VITALS_IMPLAUSIBLE_REASK": {
            "en": "That reading of {value} seems unusually high or low. Let us verify together: could you check your monitor and read the numbers once more?",
            "hi": "यह रीडिंग {value} सामान्य सीमा से काफी अलग लग रही है। कृपया एक बार दोबारा मशीन देखकर सही संख्या बताएँ।",
            "mr": "ही नोंद {value} नेहमीपेक्षा खूप जास्त किंवा कमी दिसत आहे. कृपया मशीन तपासून पुन्हा एकदा बरोबर आकडा सांगा."
        },
        "EMERGENCY_RED_FLAG_SCRIPT": {
            "en": "IMPORTANT NOTICE: What you described may require urgent medical attention. Please call emergency services immediately or have someone take you to the nearest hospital emergency room right now. I have notified your care team and caregiver.",
            "hi": "अत्यंत महत्वपूर्ण सूचना: आपने जो लक्षण बताए हैं, उनके लिए तत्काल आपातकालीन चिकित्सा सहायता की आवश्यकता है। कृपया तुरंत 108 पर कॉल करें या नजदीकी अस्पताल के इमरजेंसी वार्ड में जाएँ। मैंने आपकी केयर टीम और परिवार को तुरंत सूचित कर दिया है।",
            "mr": "अतिशय महत्त्वाची सूचना: तुम्ही सांगितलेली लक्षणे पाहता तातडीच्या वैद्यकीय उपचारांची गरज आहे. कृपया त्वरित 108 ला कॉल करा किंवा जवळच्या रुग्णालयाच्या इमर्जन्सी वॉर्डमध्ये जा. मी तुमच्या डॉक्टरांच्या टीमला आणि काळजीवाहकांना तात्काळ कळवले आहे."
        },
        "TRANSFER_HUMAN_CONNECTING": {
            "en": "Connecting you to a care team member now. Please stay on the line.",
            "hi": "मैं आपको अभी केयर टीम के सदस्य से कनेक्ट कर रहा हूँ। कृपया लाइन पर बने रहें।",
            "mr": "मी तुम्हाला आता डॉक्टरांच्या टीममधील सदस्याशी जोडून देत आहे. कृपया फोनवर थांबा."
        },
        "TRANSFER_CALLBACK_LOGGED": {
            "en": "Our clinical staff is currently on urgent calls. I have logged an immediate callback request with your conversation details. A nurse will reach you shortly.",
            "hi": "हमारी क्लिनिकल टीम अभी अन्य कॉल में व्यस्त है। मैंने आपके विवरण के साथ तुरंत कॉलबैक का अनुरोध दर्ज कर लिया है। एक नर्स जल्द ही आपसे संपर्क करेगी।",
            "mr": "आमचे वैद्यकीय कर्मचारी सध्या व्यस्त आहेत. मी तुमच्या कॉलच्या संपूर्ण माहितीसह तातडीचा कॉलबॅक नोंदवला आहे. एक परिचारिका लवकरच आपल्याशी संपर्क साधेल."
        },
        "PROGRAMME_CLOSING_MESSAGE": {
            "en": "Congratulations {name}! You have successfully completed your {programme_days}-day recovery programme. Your care team commends your commitment to recovery. Stay healthy!",
            "hi": "बधाई हो {name} जी! आपने अपना {programme_days} दिनों का रिकवरी कार्यक्रम सफलतापूर्वक पूरा कर लिया है। आपकी केयर टीम आपके स्वास्थ्य और सुधार की सराहना करती है। स्वस्थ रहें!",
            "mr": "अभिनंदन {name} जी! तुम्ही तुमचा {programme_days} दिवसांचा रिकव्हरी कार्यक्रम यशस्वीरीत्या पूर्ण केला आहे. तुमच्या काळजीवाहू टीमला तुमच्या प्रगतीचा अभिमान आहे. नेहमी निरोगी राहा!"
        },
        "IDENTITY_CLARIFICATION": {
            "en": "Hello, this is your AI Care Companion calling for {name}. Could you confirm if I am speaking with {name}, or a family caregiver?",
            "hi": "नमस्ते, मैं {name} जी के लिए AI केयर साथी से बोल रही हूँ। क्या आप {name} जी हैं या परिवार के कोई सदस्य?",
            "mr": "नमस्कार, मी {name} यांच्यासाठी AI केअर साथीकडून बोलतेय. मी {name} यांच्याशी बोलतेय का, की घरचे कोणी बोलताय?"
        },
        "WELLBEING_ACK_PAIN_PROMPT": {
            "en": "Thank you for sharing that. Let me ask the next question: are you experiencing any pain today, from 0 to 10?",
            "hi": "बताने के लिए धन्यवाद। अगला सवाल: क्या आज आपको कहीं दर्द महसूस हो रहा है, 0 से 10 में?",
            "mr": "ठीक आहे. पुढचा प्रश्न विचारते. तुम्हाला कुठे दुखतंय का? असल्यास ० ते १० मध्ये किती?"
        },
        "WELLBEING_IMPROVED_ACK_PAIN_PROMPT": {
            "en": "Glad to hear you are feeling better today. Next question: are you experiencing any pain right now, from 0 to 10?",
            "hi": "यह सुनकर अच्छा लगा कि आज आप पहले से बेहतर महसूस कर रहे हैं। अगला सवाल: क्या अभी आपको कहीं दर्द हो रहा है, 0 से 10 में?",
            "mr": "हे ऐकून छान वाटलं की आज तुम्हाला कालपेक्षा बरं वाटतंय. पुढचा प्रश्न: आता तुम्हाला कुठे दुखतंय का? असल्यास ० ते १० मध्ये किती?"
        },
        "MEDICATION_TAKEN_ACK": {
            "en": "Great, I have recorded that you took {medicine_name}.",
            "hi": "बहुत अच्छा, मैंने दर्ज कर लिया है कि आपने {medicine_name} ले ली है।",
            "mr": "खूप छान, तुम्ही {medicine_name} घेतली आहे असं नोंदवलं आहे."
        },
        "MEDICATION_MISSED_ACK": {
            "en": "I have noted that you missed {medicine_name}. Please do not take an extra dose without asking your doctor.",
            "hi": "मैंने नोट कर लिया है कि {medicine_name} छूट गई है। बिना डॉक्टर से पूछे अतिरिक्त खुराक न लें।",
            "mr": "तुमची {medicine_name} राहिली आहे असं नोंदवलं आहे. डॉक्टरांना विचारल्याशिवाय जादा गोळी घेऊ नका."
        },
        "MEDICATION_DEFERRED_ACK": {
            "en": "Understood. I will remind you again in 30 minutes.",
            "hi": "ठीक है, मैं 30 मिनट बाद फिर से याद दिला दूँगी।",
            "mr": "ठीक आहे, मी ३० मिनिटांनी पुन्हा आठवण करून देईन."
        },
        "MEDICATION_UNCLEAR_ACK": {
            "en": "Got it. Let us move to the next question.",
            "hi": "ठीक है, अब अगला सवाल पूछती हूँ।",
            "mr": "ठीक आहे. पुढचा प्रश्न विचारते."
        },
        "LIFESTYLE_HYDRATION_PROMPT": {
            "en": "Have you been drinking enough water today?",
            "hi": "क्या आप आज पर्याप्त पानी पी रहे हैं?",
            "mr": "आज तुम्ही पुरेसं पाणी प्यायलात का?"
        },
        "APPOINTMENT_PROMPT": {
            "en": "You have a {appointment_type} appointment at {facility} on {time_str}. Will you attend?",
            "hi": "{facility} में {time_str} को आपका {appointment_type} अपॉइंटमेंट है। क्या आप जाएँगे?",
            "mr": "{facility} इथे {time_str} ला तुमची {appointment_type} साठी भेट आहे. तुम्ही याल का?"
        },
        "APPOINTMENT_CONFIRMED": {
            "en": "Thank you, your appointment is confirmed.",
            "hi": "धन्यवाद, आपकी अपॉइंटमेंट की पुष्टि हो गई है।",
            "mr": "धन्यवाद, तुमची भेट निश्चित झाली आहे."
        },
        "APPOINTMENT_RESCHEDULE": {
            "en": "I have sent a reschedule request to your care team.",
            "hi": "मैंने समय बदलने का अनुरोध आपकी केयर टीम को भेज दिया है।",
            "mr": "वेळ बदलण्याची विनंती केअर टीमकडे पाठवली आहे."
        },
        "APPOINTMENT_DECLINED": {
            "en": "I have noted that you cannot attend. Please reschedule soon.",
            "hi": "मैंने नोट कर लिया है। कृपया जल्द नया समय ले लें।",
            "mr": "ठीक आहे, मी नोंद केली आहे. कृपया लवकरच नवीन वेळ घ्या."
        },
        "WRAP_UP_COMPLETE": {
            "en": "Thank you for completing today's check-in, {name}. Your care team has your updates. Take care and goodbye!",
            "hi": "आज की जाँच पूरी करने के लिए धन्यवाद, {name} जी। आपकी जानकारी केयर टीम को भेज दी गई है। अपना ध्यान रखें, नमस्ते!",
            "mr": "आजची तपासणी पूर्ण केल्याबद्दल धन्यवाद, {name}. तुमची माहिती डॉक्टरांच्या टीमकडे पाठवली आहे. काळजी घ्या, नमस्कार!"
        }
    }

    @classmethod
    def get_prompt(cls, key: str, lang: str = "en", **kwargs) -> str:
        lang = lang if lang in cls.SUPPORTED_LANGUAGES else "en"
        template_dict = cls.PROMPTS.get(key, {})
        template = template_dict.get(lang) or template_dict.get("en", "")
        try:
            return template.format(**kwargs)
        except Exception:
            return template

    @classmethod
    def detect_language_switch_request(cls, text: str) -> Optional[str]:
        """
        LN-03: Allow language change mid-conversation and continue without losing context.
        Returns target language code ('mr', 'hi', 'en') or None.
        """
        text_lower = text.lower()
        
        # Marathi switch triggers
        if any(term in text_lower for term in [
            "मराठी", "marathi", "marathit", "speak in marathi", "मराठीत बोला", "मराठी बोला", "mala marathi"
        ]):
            return "mr"
            
        # Hindi switch triggers
        if any(term in text_lower for term in [
            "हिंदी", "hindi", "hindime", "speak in hindi", "हिंदी में बोलो", "हिंदी में बात करो", "hindi me bolo"
        ]):
            return "hi"
            
        # English switch triggers
        if any(term in text_lower for term in [
            "english", "ingreji", "angrezi", "speak in english", "talk in english", "इंग्रजी", "अंग्रेजी"
        ]):
            return "en"
            
        return None

    @classmethod
    def normalize_indic_digits_and_words(cls, text: str) -> str:
        """Converts Devanagari digits (०-९) and common Hindi/Marathi 0-10 words into ASCII digits."""
        if not text:
            return ""
        dev_digit_map = str.maketrans("०१२३४५६७८९", "0123456789")
        normalized = text.translate(dev_digit_map)
        word_map = {
            "शून्य": "0", "नहीं": "0", "जीरो": "0", "zero": "0",
            "एक": "1", "दो": "2", "दोन": "2", "तीन": "3", "चार": "4",
            "पाँच": "5", "पांच": "5", "छह": "6", "सहा": "6", "सात": "7",
            "आठ": "8", "नौ": "9", "नऊ": "9", "दस": "10", "दहा": "10",
        }
        for w, d in word_map.items():
            if w in normalized:
                normalized = normalized.replace(w, f" {d} ")
        return normalized

    @classmethod
    def parse_code_mixed_medication_response(cls, text: str) -> Tuple[str, Optional[str]]:
        """
        LN-04: Interpret code-mixed & Devanagari speech (regional language with English clinical terms).
        Returns (status: 'TAKEN' | 'MISSED' | 'DEFERRED' | 'UNKNOWN', stated_reason: Optional[str])
        """
        text_lower = text.lower()

        # Check "Remind me later" / deferral triggers (MD-04)
        if any(term in text_lower for term in [
            "later", "remind me later", "after some time", "baad me", "baad mein", "thodi der me",
            "nantar", "thodya velani", "nantar gheto", "nantar ghein", "call me back",
            "बाद में", "बादमे", "थोड़ी देर", "नंतर", "थोड्या वेळाने", "पुन्हा आठवण"
        ]):
            return "DEFERRED", "Patient requested reminder later"

        # Check missed triggers BEFORE taken so "नहीं ली" / "नाही घेतली" does not false-match "ली"/"घेतली"
        missed_terms = [
            "no", "not yet", "missed", "forgot", "did not take", "haven't",
            "nahi li", "nahi liya", "nahi khaya", "nahi khayi", "bhul gaya", "bhul gayi", "chhoot gayi", "khatam ho gayi",
            "nahi ghetli", "nahi ghetla", "visarlo", "visarli", "sampali", "tras hoto", "chhakkar",
            "नहीं", "नही", "नहीं ली", "भूल गया", "भूल गई", "छूट गई", "खत्म हो गई", "चक्कर",
            "नाही", "घेतली नाही", "घेतले नाही", "विसरलो", "विसरली", "चुकली", "संपली"
        ]
        if any(term in text_lower for term in missed_terms):
            reason = "Patient reported not taken"
            if any(k in text_lower for k in ["bhul", "visar", "forgot", "भूल", "विसर"]):
                reason = "Forgot dose"
            elif any(k in text_lower for k in ["khatam", "samp", "out of stock", "stock", "खत्म", "संप"]):
                reason = "Medication out of stock"
            elif any(k in text_lower for k in ["side effect", "chhakkar", "chakkar", "dizziness", "tras", "vomit", "nausea", "unwell", "चक्कर", "त्रास"]):
                reason = "Side effects / feeling unwell"
            return "MISSED", reason

        # Check positive confirmation triggers (MD-02)
        taken_terms = [
            "yes", "taken", "took", "i took it", "have taken", "done",
            "le li", "le liya", "kha li", "kha liya", "pe li", "pe liya", "khaa li",
            "ghetli", "aadhi ghetli", "ghetla", "khalii", "khall", "piylo", "sampli", "ho ghetli",
            "हाँ", "हां", "ले ली", "ली है", "लिया है", "खा ली", "हो", "होय", "घेतली", "घेतले", "घेतलं"
        ]
        if any(term in text_lower for term in taken_terms):
            return "TAKEN", None

        return "UNKNOWN", None

    @classmethod
    def parse_vitals_reading_from_speech(cls, vital_type: str, text: str) -> Optional[Tuple[float, Optional[float]]]:
        """
        Extracts numbers from code-mixed & Devanagari speech for vitals (VT-01).
        """
        normalized = cls.normalize_indic_digits_and_words(text)
        numbers = re.findall(r"\b\d+(?:\.\d+)?\b", normalized)
        if not numbers:
            return None

        if vital_type in ["BP", "BP_SYSTOLIC"]:
            if len(numbers) >= 2:
                sys = float(numbers[0])
                dia = float(numbers[1])
                return (sys, dia)
            elif len(numbers) == 1:
                return (float(numbers[0]), None)
        return (float(numbers[0]), None)

    @classmethod
    def transliterate_devanagari_to_phonetic(cls, text: str) -> str:
        """Converts Devanagari text to approximate phonetic ASCII for bilingual name matching."""
        if not text or not re.search(r"[\u0900-\u097F]", text):
            return (text or "").lower()
        vowels = {
            "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
            "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "अं": "an", "अः": "ah",
        }
        matras = {
            "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri",
            "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ं": "n", "ँ": "n", "ः": "h", "्": "",
        }
        consonants = {
            "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
            "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
            "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
            "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
            "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
            "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
            "ष": "sh", "स": "s", "ह": "h", "ळ": "l", "क्ष": "ksh", "ज्ञ": "gya",
        }
        out = []
        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            if ch in vowels:
                out.append(vowels[ch])
            elif ch in consonants:
                base = consonants[ch]
                nxt = text[i + 1] if i + 1 < n else ""
                if nxt in matras:
                    out.append(base + matras[nxt])
                    i += 1
                else:
                    out.append(base + "a")
            elif ch in matras:
                out.append(matras[ch])
            else:
                out.append(ch)
            i += 1
        return "".join(out).lower()

    @classmethod
    def caregiver_name_matches(cls, caregiver_name: str, utterance: str) -> bool:
        """Matches English or Devanagari caregiver name against spoken/typed utterance."""
        if not caregiver_name or not utterance:
            return False
        utt_low = utterance.lower()
        utt_phon = cls.transliterate_devanagari_to_phonetic(utterance)

        def _skeleton(s: str) -> str:
            return (
                s.lower()
                .replace("ee", "i")
                .replace("oo", "u")
                .replace("aa", "a")
                .replace("w", "v")
            )

        utt_skel = _skeleton(utt_phon)
        parts = [p.strip().lower() for p in re.split(r"\s+", caregiver_name) if len(p.strip()) >= 3]
        for part in parts:
            if part in utt_low or _skeleton(part) in utt_skel:
                return True
        return False
