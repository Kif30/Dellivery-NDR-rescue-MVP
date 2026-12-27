"""Provider-neutral customer messaging architecture (WhatsApp/SMS/mock).

Supports inbound webhook verification, outbound message delivery with opt-out safety,
and deterministic mock mode for local development without external credentials.
"""
import hashlib
import hmac
import uuid
import httpx

from app.config import (
    MESSAGING_PROVIDER,
    WHATSAPP_ACCESS_TOKEN,
    WHATSAPP_PHONE_NUMBER_ID,
    WHATSAPP_APP_SECRET,
)


class MessagingProvider:
    name = "abstract"
    is_live = False

    def send_message(self, recipient: str, text: str, language: str = "en", idempotency_key: str | None = None) -> dict:
        raise NotImplementedError

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str) -> bool:
        raise NotImplementedError


class MockMessagingProvider(MessagingProvider):
    """Local simulation adapter. Records outbound deliveries without contacting WhatsApp/SMS."""
    name = "mock"
    is_live = False

    def send_message(self, recipient: str, text: str, language: str = "en", idempotency_key: str | None = None) -> dict:
        return {
            "provider": self.name,
            "provider_message_id": f"mock-msg-{uuid.uuid4()}",
            "status": "simulated_sent",
            "live": False,
            "language": language,
            "idempotency_key": idempotency_key,
        }

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str) -> bool:
        if not WHATSAPP_APP_SECRET:
            return True
        return _verify_hmac_sha256(raw_body, signature_header, WHATSAPP_APP_SECRET)


class WhatsAppCloudProvider(MessagingProvider):
    """Meta WhatsApp Cloud API adapter. Requires WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID."""
    name = "whatsapp_cloud"
    is_live = True

    def __init__(self, access_token: str = WHATSAPP_ACCESS_TOKEN, phone_number_id: str = WHATSAPP_PHONE_NUMBER_ID):
        if not access_token or not phone_number_id:
            raise RuntimeError("WhatsApp Cloud credentials are not configured on the backend")
        self.access_token = access_token
        self.phone_number_id = phone_number_id

    def send_message(self, recipient: str, text: str, language: str = "en", idempotency_key: str | None = None) -> dict:
        url = f"https://graph.facebook.com/v20.0/{self.phone_number_id}/messages"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }
        payload = {
            "messaging_product": "whatsapp",
            "to": recipient,
            "type": "text",
            "text": {"body": text},
        }
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        msg_id = ""
        messages = data.get("messages") or []
        if messages and isinstance(messages[0], dict):
            msg_id = str(messages[0].get("id") or "")
        return {
            "provider": self.name,
            "provider_message_id": msg_id,
            "status": "sent",
            "live": True,
            "language": language,
            "idempotency_key": idempotency_key,
        }

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str) -> bool:
        if not WHATSAPP_APP_SECRET:
            return False
        return _verify_hmac_sha256(raw_body, signature_header, WHATSAPP_APP_SECRET)


def _verify_hmac_sha256(raw_body: bytes, signature_header: str, secret: str) -> bool:
    if not signature_header or not secret:
        return False
    supplied = signature_header.strip()
    if supplied.startswith("sha256="):
        supplied = supplied[7:]
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(supplied, expected)


def get_messaging_provider(name: str | None = None) -> MessagingProvider:
    selected = (name or MESSAGING_PROVIDER or "mock").lower()
    if selected == "mock":
        return MockMessagingProvider()
    if selected in ("whatsapp", "whatsapp_cloud"):
        return WhatsAppCloudProvider()
    raise RuntimeError(f"Unsupported messaging provider: {selected}")


def messaging_provider_status() -> dict:
    selected = (MESSAGING_PROVIDER or "mock").lower()
    if selected == "mock":
        return {"provider": "mock", "live": False, "status": "mock (no live WhatsApp/SMS delivery)"}
    if selected in ("whatsapp", "whatsapp_cloud"):
        configured = bool(WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID)
        return {
            "provider": "whatsapp_cloud",
            "live": configured,
            "status": "configured" if configured else "missing_credentials",
        }
    return {"provider": selected, "live": False, "status": "unsupported"}
