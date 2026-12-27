from app.agents.agent import detect_language, detect_intent, mask_pii, parse_date
from app.agents.agent import start_message
from app.agents.agent import norm_reason
def test_language_detection():
    assert detect_language("नमस्ते") == "hi"
    assert detect_language("வணக்கம்") == "ta"
    assert detect_language("haan kal aana") == "hinglish"

def test_stop_and_refusal():
    assert detect_intent("STOP") == "stop"
    assert detect_intent("I did not order this") == "refuse"

def test_pii_masking():
    masked = mask_pii("Call 9876543210 and use pincode 560001")
    assert "9876543210" not in masked and "560001" not in masked
def test_start_message_reads_nested_customer():
    event = {
        "awb": "DLV123456",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "customer": {
            "name": "Kavya Sharma",
            "preferred_language": "hi"
        }
    }

    message = start_message(event, "hi")

    assert "Kavya Sharma" in message
    assert "DLV123456" in message
def test_actual_tms_reason_codes():
    cases = {
        "CUSTOMER_NOT_REACHABLE": "customer_not_reachable",
        "ADDRESS_ISSUE": "address_issue",
        "FUTURE_DELIVERY_REQUESTED": "future_delivery_requested",
        "CUSTOMER_REFUSED": "refused",
        "COD_NOT_READY": "cod_not_ready",
    }

    for reason_code, expected in cases.items():
        event = {"reason_code": reason_code}
        assert norm_reason(event) == expected

def test_reason_messages_are_localised():
    event = {
        "awb": "DLV123",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "customer": {"name": "Kavya Sharma"}
    }

    hindi_message = start_message(event, "hi")
    tamil_message = start_message(event, "ta")
    hinglish_message = start_message(event, "hinglish")
    english_message = start_message(event, "en")

    assert "संपर्क" in hindi_message
    assert "தொடர்புகொள்ள" in tamil_message
    assert "contact" in hinglish_message.lower()
    assert "reach" in english_message.lower()