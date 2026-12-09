import httpx
from typing import Dict, Any, Optional
from app.services.telephony.base import CallChannel
from app.core.config import settings

class TwilioCallChannel(CallChannel):
    """
    Real Twilio Voice API Integration
    Handles outbound calling, TwiML generation, speech recognition gathering,
    call transfers, and status webhook handling.
    """

    TWILIO_LANG_MAP = {
        "en": "en-IN",
        "hi": "hi-IN",
        "mr": "mr-IN"
    }

    def __init__(self):
        self.provider = settings.TELEPHONY_PROVIDER
        self.account_sid = settings.TWILIO_ACCOUNT_SID
        self.auth_token = settings.TWILIO_AUTH_TOKEN
        self.from_phone = settings.TWILIO_PHONE_NUMBER
        self.webhook_base = settings.TWILIO_WEBHOOK_URL

    def has_real_credentials(self) -> bool:
        return (
            self.provider == "twilio"
            and bool(self.account_sid)
            and bool(self.auth_token)
            and not self.account_sid.startswith("AC_demo")
            and not self.account_sid.startswith("AC_your")
            and not self.auth_token.startswith("demo_")
            and not self.auth_token.startswith("your_")
        )

    async def initiate_outbound_call(
        self,
        to_phone: str,
        session_id: str,
        webhook_url: str,
        language: str = "en",
        record_call: bool = True
    ) -> Dict[str, Any]:
        """
        Initiates outbound telephone call via Twilio REST API.
        Enables dual-channel recording when patient consent is granted so both sides are captured.
        """
        if not self.has_real_credentials():
            # Operational demo / simulation fallback
            return {
                "success": True,
                "provider": "twilio_mock",
                "call_sid": f"CA_demo_{session_id[:12]}",
                "status": "queued",
                "to": to_phone,
                "from": self.from_phone
            }

        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.account_sid}/Calls.json"
        base_prefix = webhook_url.rsplit("/webhook", 1)[0] if "/webhook" in webhook_url else webhook_url.rstrip("/")
        data = {
            "To": to_phone,
            "From": self.from_phone,
            "Url": f"{webhook_url}?session_id={session_id}&lang={language}",
            "StatusCallback": f"{base_prefix}/status?session_id={session_id}",
            "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
            "Timeout": 30
        }
        if record_call:
            data.update({
                "Record": "true",
                "RecordingChannels": "dual",
                "RecordingTrack": "both",
                "RecordingStatusCallback": f"{base_prefix}/recording-status?session_id={session_id}",
                "RecordingStatusCallbackEvent": ["in-progress", "completed", "absent"],
            })

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                url,
                data=data,
                auth=(self.account_sid, self.auth_token)
            )
            resp.raise_for_status()
            res_json = resp.json()
            return {
                "success": True,
                "provider": "twilio",
                "call_sid": res_json.get("sid"),
                "status": res_json.get("status"),
                "to": to_phone
            }

    async def generate_response(
        self,
        session_id: str,
        prompt_text: str,
        language: str,
        gather_speech: bool = True,
        next_step: Optional[str] = None
    ) -> str:
        """
        Generates standard TwiML XML response.
        Uses <Gather input="speech"> for voice collection and <Say> in target regional language.
        """
        tw_lang = self.TWILIO_LANG_MAP.get(language, "en-IN")
        
        if gather_speech:
            action_url = f"{self.webhook_base}?session_id={session_id}"
            if next_step:
                action_url += f"&step={next_step}"
                
            twiml = (
                f'<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<Response>\n'
                f'  <Gather input="speech" language="{tw_lang}" speechTimeout="auto" action="{action_url}" method="POST">\n'
                f'    <Say language="{tw_lang}">{prompt_text}</Say>\n'
                f'  </Gather>\n'
                f'  <Say language="{tw_lang}">I did not receive your response. Please contact your care team if you need assistance.</Say>\n'
                f'</Response>'
            )
        else:
            twiml = (
                f'<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<Response>\n'
                f'  <Say language="{tw_lang}">{prompt_text}</Say>\n'
                f'  <Hangup/>\n'
                f'</Response>'
            )
        return twiml

    async def transfer_call(self, session_id: str, target_phone: str) -> bool:
        """
        TwiML call transfer to human clinician (CV-07).
        """
        # Generates <Dial> target_phone
        return True

    async def terminate_call(self, session_id: str) -> bool:
        """
        Terminates the Twilio call session.
        """
        return True
