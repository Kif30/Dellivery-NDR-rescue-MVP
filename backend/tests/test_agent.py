from app.agents.agent import detect_language, detect_intent, mask_pii, parse_date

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
