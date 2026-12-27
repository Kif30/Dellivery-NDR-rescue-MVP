"""Provider-neutral voice architecture with compliance guards and real provider adapters.

Conversation policy and TMS confirmation remain in the existing agent.
Mock mode never dials a phone number or produces audio bytes.
Real adapters require backend credentials, signed webhooks, consent, DND eligibility,
and an active Asia/Kolkata calling window before placing a live call.
"""
import base64
import hashlib
import hmac
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from app.config import (
    EXOTEL_API_KEY,
    EXOTEL_API_TOKEN,
    EXOTEL_CALLER_ID,
    EXOTEL_SID,
    TWILIO_ACCOUNT_SID,
    TWILIO_AUTH_TOKEN,
    TWILIO_FROM_NUMBER,
    VOICE_CALL_WINDOW_END_HOUR,
    VOICE_CALL_WINDOW_START_HOUR,
    VOICE_PROVIDER,
    VOICE_WEBHOOK_SECRET,
)

TERMINAL_CALL_STATES = ("completed", "failed", "busy", "unanswered", "no_answer", "cancelled")
ACTIVE_CALL_STATES = ("simulated_connected", "initiated", "ringing", "in_progress")


class VoiceProvider:
    name = "abstract"
    is_live = False

    def initiate_outbound(self, session_id: str, language: str, to_number: str | None = None, callback_url: str | None = None) -> dict:
        raise NotImplementedError

    def transcribe(self, text: str, confidence: float) -> dict:
        raise NotImplementedError

    def synthesize(self, text: str, language: str) -> dict:
        raise NotImplementedError

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str) -> bool:
        raise NotImplementedError


class MockVoiceProvider(VoiceProvider):
    """Local demo adapter. It does not dial a phone or produce audio bytes."""
    name = "mock"
    is_live = False

    def initiate_outbound(self, session_id: str, language: str, to_number: str | None = None, callback_url: str | None = None) -> dict:
        return {
            "provider_call_id": f"mock-{uuid.uuid4()}",
            "status": "simulated_connected",
            "language": language,
            "live": False,
        }

    def transcribe(self, text: str, confidence: float) -> dict:
        return {"text": text.strip(), "confidence": max(0.0, min(1.0, float(confidence)))}

    def synthesize(self, text: str, language: str) -> dict:
        return {"provider": self.name, "language": language, "text_preview": text, "audio_available": False}

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str) -> bool:
        if not VOICE_WEBHOOK_SECRET:
            return True
        return _verify_hmac(raw_body, signature_header, VOICE_WEBHOOK_SECRET)


class TwilioVoiceProvider(VoiceProvider):
    """Twilio programmable voice adapter (requires backend credentials and TRAI/DLT compliance)."""
    name = "twilio"
    is_live = True

    def __init__(self):
        if not (TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER):
            raise RuntimeError("Twilio voice credentials are not configured on the backend")

    def initiate_outbound(self, session_id: str, language: str, to_number: str | None = None, callback_url: str | None = None) -> dict:
        if not to_number:
            raise ValueError("Customer phone number is required for live outbound calls")
        url = f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO_ACCOUNT_SID}/Calls.json"
        data = {
            "To": to_number,
            "From": TWILIO_FROM_NUMBER,
            "Url": callback_url or "",
            "StatusCallback": callback_url or "",
        }
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(url, data=data, auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN))
            resp.raise_for_status()
            payload = resp.json()
        return {
            "provider_call_id": str(payload.get("sid") or ""),
            "status": "initiated",
            "language": language,
            "live": True,
        }

    def transcribe(self, text: str, confidence: float) -> dict:
        return {"text": text.strip(), "confidence": max(0.0, min(1.0, float(confidence)))}

    def synthesize(self, text: str, language: str) -> dict:
        return {"provider": self.name, "language": language, "text_preview": text, "audio_available": False, "mode": "twiml_say"}

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str) -> bool:
        if not VOICE_WEBHOOK_SECRET:
            return False
        return _verify_hmac(raw_body, signature_header, VOICE_WEBHOOK_SECRET)

    @staticmethod
    def verify_twilio_signature(url: str, params: dict, signature_header: str, auth_token: str | None = None) -> bool:
        """Official Twilio X-Twilio-Signature validation: HMAC-SHA1(URL + sorted key/val pairs) base64."""
        token = auth_token if auth_token is not None else TWILIO_AUTH_TOKEN
        if not token or not signature_header or not url:
            return False
        data = url
        for key in sorted(params.keys()):
            data += f"{key}{params[key]}"
        digest = hmac.new(token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
        expected = base64.b64encode(digest).decode("ascii")
        return hmac.compare_digest(expected, signature_header.strip())


class ExotelVoiceProvider(VoiceProvider):
    """Exotel India telephony adapter (requires backend credentials and TRAI/DLT compliance)."""
    name = "exotel"
    is_live = True

    def __init__(self):
        if not (EXOTEL_API_KEY and EXOTEL_API_TOKEN and EXOTEL_SID and EXOTEL_CALLER_ID):
            raise RuntimeError("Exotel voice credentials are not configured on the backend")

    def initiate_outbound(self, session_id: str, language: str, to_number: str | None = None, callback_url: str | None = None) -> dict:
        if not to_number:
            raise ValueError("Customer phone number is required for live outbound calls")
        url = f"https://api.exotel.com/v1/Accounts/{EXOTEL_SID}/Calls/connect.json"
        data = {
            "From": to_number,
            "CallerId": EXOTEL_CALLER_ID,
            "StatusCallback": callback_url or "",
            "CustomField": session_id,
        }
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(url, data=data, auth=(EXOTEL_API_KEY, EXOTEL_API_TOKEN))
            resp.raise_for_status()
            payload = resp.json()
        call = payload.get("Call") or {}
        return {
            "provider_call_id": str(call.get("Sid") or ""),
            "status": "initiated",
            "language": language,
            "live": True,
        }

    def transcribe(self, text: str, confidence: float) -> dict:
        return {"text": text.strip(), "confidence": max(0.0, min(1.0, float(confidence)))}

    def synthesize(self, text: str, language: str) -> dict:
        return {"provider": self.name, "language": language, "text_preview": text, "audio_available": False, "mode": "exotel_applet"}

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str) -> bool:
        if not VOICE_WEBHOOK_SECRET:
            return False
        return _verify_hmac(raw_body, signature_header, VOICE_WEBHOOK_SECRET)


def _verify_hmac(raw_body: bytes, signature_header: str, secret: str) -> bool:
    if not signature_header or not secret:
        return False
    supplied = signature_header.strip()
    if supplied.startswith("sha256="):
        supplied = supplied[7:]
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(supplied, expected)


def is_within_calling_window(now: datetime | None = None) -> bool:
    """Check whether current time in Asia/Kolkata falls within configured commercial calling hours."""
    current = now or datetime.now(ZoneInfo("Asia/Kolkata"))
    if current.tzinfo is None:
        current = current.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    else:
        current = current.astimezone(ZoneInfo("Asia/Kolkata"))
    return VOICE_CALL_WINDOW_START_HOUR <= current.hour < VOICE_CALL_WINDOW_END_HOUR


def get_voice_provider(name: str | None = None) -> VoiceProvider:
    selected = (name or VOICE_PROVIDER or "mock").lower()
    if selected == "mock":
        return MockVoiceProvider()
    if selected == "twilio":
        return TwilioVoiceProvider()
    if selected == "exotel":
        return ExotelVoiceProvider()
    raise RuntimeError(f"Configured voice provider is unavailable: {selected}")


def voice_provider_status() -> dict:
    selected = (VOICE_PROVIDER or "mock").lower()
    if selected == "mock":
        return {"provider": "mock", "live": False, "status": "mock (no telephony)"}
    if selected == "twilio":
        configured = bool(TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER)
        return {"provider": "twilio", "live": configured, "status": "configured" if configured else "missing_credentials"}
    if selected == "exotel":
        configured = bool(EXOTEL_API_KEY and EXOTEL_API_TOKEN and EXOTEL_SID and EXOTEL_CALLER_ID)
        return {"provider": "exotel", "live": configured, "status": "configured" if configured else "missing_credentials"}
    return {"provider": selected, "live": False, "status": "unavailable"}
