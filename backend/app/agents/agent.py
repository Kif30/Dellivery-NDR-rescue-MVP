"""Deterministic, auditable NDR rescue conversation state machine.

LLM can be added later for free-form interpretation. Critical TMS actions remain
validated deterministic operations, never direct model tool calls.
"""
import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.db import store
from app.integrations.llm import classify_message


REASON_TEXT = {
    "unreachable": "We couldn't reach you during the delivery attempt.",
    "customer_unavailable": "We couldn't reach you during the delivery attempt.",
    "address_issue": "The delivery partner reported an address issue.",
    "wrong_address": "The delivery partner reported an address issue.",
    "not_ordered": "The order was marked as not recognised.",
    "refused": "The delivery was marked as refused.",
    #actual tms reason codes
    "customer_not_reachable": "We couldn't reach you during the delivery attempt.",
    "future_delivery_requested": "A future delivery was requested.",
    "cod_not_ready": "Cash payment was not ready during the delivery attempt.",
}

TRANSLATIONS = {
 "en": {"hello":"Hello {name}. We tried delivering order {awb}, but it was unsuccessful. {reason} Would you like to arrange another delivery? Reply with a date and preferred slot (morning, afternoon or evening), or tell me what needs correcting. Reply STOP to opt out.","slot":"Thanks. Please share a delivery date (YYYY-MM-DD) and slot: morning, afternoon or evening.","address":"Please share your corrected address, city and 6-digit pincode. Add a nearby landmark if possible.","confirm":"Thank you. I've recorded your request and updated the delivery system. We'll use the confirmed details for the next step.","refuse":"Understood. I won't arrange another attempt. Thank you for your time.","stop":"You are opted out of automated delivery messages. We will not message you again.","clarify":"I can help reschedule delivery, correct the address, switch to prepaid, or record that you do not want another attempt. Which would you prefer?"},
 "hi": {"hello":"नमस्ते {name}। आपके ऑर्डर {awb} की डिलीवरी नहीं हो पाई। {reason} क्या आप दोबारा डिलीवरी का समय तय करना चाहेंगे? सुबह, दोपहर या शाम में से बताएं। STOP लिखकर संदेश बंद कर सकते हैं।","slot":"कृपया डिलीवरी की तारीख YYYY-MM-DD में और समय बताएं: morning, afternoon या evening।","address":"कृपया सही पता, शहर, 6 अंकों का पिनकोड और पास का लैंडमार्क भेजें।","confirm":"धन्यवाद। आपका अनुरोध दर्ज करके डिलीवरी सिस्टम में अपडेट कर दिया गया है।","refuse":"ठीक है। हम दोबारा डिलीवरी की व्यवस्था नहीं करेंगे। धन्यवाद।","stop":"आपको स्वचालित संदेशों से हटा दिया गया है।","clarify":"मैं डिलीवरी का समय बदल सकता हूँ, पता सुधार सकता हूँ, प्रीपेड विकल्प दर्ज कर सकता हूँ या डिलीवरी से मना करने का अनुरोध दर्ज कर सकता हूँ। आप क्या चाहेंगे?"},
 "hinglish": {"hello":"Namaste {name}! Aapke order {awb} ki delivery nahi ho paayi. {reason} Kya hum dobara delivery schedule karein? Morning, afternoon ya evening batayein. STOP bhejkar messages band kar sakte hain.","slot":"Please delivery date YYYY-MM-DD aur slot morning, afternoon ya evening mein bhejein.","address":"Correct address, city, 6-digit pincode aur nearby landmark share karein.","confirm":"Thanks! Aapka request record karke delivery system update kar diya hai.","refuse":"Theek hai. Hum dobara delivery arrange nahi karenge. Thank you.","stop":"Aap automated messages se opt out ho gaye hain.","clarify":"Main delivery reschedule, address correction, prepaid request ya delivery refusal record kar sakta hoon. Aap kya prefer karenge?"},
 "ta": {"hello":"வணக்கம் {name}. உங்கள் ஆர்டர் {awb} விநியோகிக்க முடியவில்லை. {reason} மீண்டும் விநியோகிக்க ஒரு தேதியும் நேரமும் தேர்வு செய்ய விரும்புகிறீர்களா? morning, afternoon அல்லது evening என பதிலளிக்கவும். நிறுத்த STOP என அனுப்பவும்.","slot":"தயவுசெய்து தேதியை YYYY-MM-DD வடிவிலும் நேரத்தை morning, afternoon அல்லது evening எனவும் அனுப்பவும்.","address":"சரியான முகவரி, நகரம், 6 இலக்க அஞ்சல் குறியீடு மற்றும் அருகிலுள்ள அடையாளத்தை அனுப்பவும்.","confirm":"நன்றி. உங்கள் கோரிக்கை பதிவு செய்யப்பட்டு விநியோக அமைப்பில் புதுப்பிக்கப்பட்டது.","refuse":"சரி. மீண்டும் விநியோக முயற்சி ஏற்பாடு செய்யமாட்டோம். நன்றி.","stop":"தானியங்கி செய்திகளிலிருந்து விலகியுள்ளீர்கள்.","clarify":"மீண்டும் விநியோகம், முகவரி திருத்தம், முன்பணம் அல்லது மறுப்பு ஆகியவற்றில் எது வேண்டும்?"}
}

# Reason-specific messages in the customer's preferred language.
REASON_TRANSLATIONS = {
    "en": {
        "customer_not_reachable": "We couldn't reach you during delivery.",
        "address_issue": "There was an issue with your delivery address.",
        "future_delivery_requested": "A future delivery was requested.",
        "refused": "The delivery was marked as refused.",
        "cod_not_ready": "Cash payment was not ready during delivery.",
    },
    "hi": {
        "customer_not_reachable": "डिलीवरी के समय आपसे संपर्क नहीं हो पाया।",
        "address_issue": "आपके डिलीवरी पते में समस्या बताई गई है।",
        "future_delivery_requested": "आपने बाद में डिलीवरी का अनुरोध किया था।",
        "refused": "डिलीवरी लेने से मना किया गया था।",
        "cod_not_ready": "डिलीवरी के समय नकद भुगतान तैयार नहीं था।",
    },
    "hinglish": {
        "customer_not_reachable": "Delivery ke time aapse contact nahi ho paya.",
        "address_issue": "Aapke delivery address mein problem report hui hai.",
        "future_delivery_requested": "Aapne future delivery request ki thi.",
        "refused": "Delivery receive karne se mana kiya gaya tha.",
        "cod_not_ready": "Delivery ke time cash payment ready nahi tha.",
    },
    "ta": {
        "customer_not_reachable": "விநியோக நேரத்தில் உங்களைத் தொடர்புகொள்ள முடியவில்லை.",
        "address_issue": "உங்கள் விநியோக முகவரியில் சிக்கல் உள்ளது.",
        "future_delivery_requested": "பின்னர் விநியோகிக்கக் கோரிக்கை விடுக்கப்பட்டது.",
        "refused": "விநியோகத்தைப் பெற மறுத்ததாகப் பதிவு செய்யப்பட்டுள்ளது.",
        "cod_not_ready": "விநியோக நேரத்தில் பணம் தயாராக இல்லை.",
    },
}
def detect_language(text, fallback="en"):
    if re.search(r'[அ-ஹ]', text): return "ta"
    if re.search(r'[\u0900-\u097F]', text): return "hi"
    low = text.lower()
    if any(x in low for x in ["kya", "hai", "nahi", "haan", "karna", "mera", "aap"]): return "hinglish"
    return fallback if fallback in TRANSLATIONS else "en"


def norm_reason(event):
    raw = str(event.get("reason_code", event.get("reason", event.get("ndr_reason", "unknown")))).lower()
    for key in REASON_TEXT:
        if key in raw: return key
    return "unreachable" if raw in ("customer_not_available", "cnr", "no_response") else raw


def start_message(event, language):
    # Get the translations for the customer's preferred language.
    # Fall back to English if the language is unsupported.
    t = TRANSLATIONS.get(language, TRANSLATIONS["en"])

    # Extract customer information from the nested TMS response.
    customer = event.get("customer") or {}
    name = str(customer.get("name") or event.get("customer_name") or "there")

    # Extract shipment tracking number.
    awb = str(event.get("awb") or event.get("tracking_number") or "your shipment")

    # Identify the actual NDR reason.
    reason_code = norm_reason(event)

    # Select the reason message in the customer's language.
    language_reasons = REASON_TRANSLATIONS.get(
        language,
        REASON_TRANSLATIONS["en"]
    )

    reason = language_reasons.get(
        reason_code,
        "The delivery attempt was unsuccessful."
    )

    # Construct the final personalised greeting.
    return t["hello"].format(
        name=name,
        awb=awb,
        reason=reason
    )


def parse_date(text):
    match = re.search(r'\b(20\d{2}-\d{2}-\d{2})\b', text)
    if not match: return None
    try:
        d = date.fromisoformat(match.group(1))
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()

        if d < today or d > today + timedelta(days=3) or d.weekday() == 6:
            return None
        return d.isoformat()
    except ValueError: return None

def resolve_delivery_date(date_text):
    """
    Convert common relative date expressions into YYYY-MM-DD.

    All date calculations use Indian Standard Time.
    """

    if not date_text:
        return None

    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    value = str(date_text).strip().lower()

    # Handle explicit ISO dates.
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        parsed = None

    if parsed is not None:
        target = parsed

    # Handle common relative date expressions.
    elif value in ("today", "आज", "இன்று"):
        target = today

    elif value in ("tomorrow", "कल", "நாளை"):
        target = today + timedelta(days=1)

    elif value in (
        "day after tomorrow",
        "परसों",
        "நாளை மறுநாள்",
    ):
        target = today + timedelta(days=2)

    else:
        return None

    # Challenge restrictions: today through three days ahead.
    if target < today or target > today + timedelta(days=3):
        return None

    # Sunday reattempts are prohibited.
    if target.weekday() == 6:
        return None

    return target.isoformat()
def detect_intent(text):
    s = text.lower().strip()
    if s == "stop" or s.startswith("stop "): return "stop"
    if s in ("no", "nope", "नहीं", "இல்லை"): return "no"
    if any(x in s for x in ["not ordered", "didn't order", "did not order", "cancel", "don't want", "do not want", "வேண்டாம்", "नहीं चाहिए"]): return "refuse"
    if any(x in s for x in ["address", "पता", "முகவரி", "landmark", "pin code", "pincode"]): return "address"
    if any(x in s for x in ["prepaid", "pay online", "online payment", "முன்பணம்"]): return "prepaid"
    if any(x in s for x in ["morning", "afternoon", "evening", "tomorrow", "कल", "நாளை"]) or parse_date(s): return "reattempt"
    if any(x in s for x in ["abuse", "fuck", "idiot", "stupid", "போடா"]): return "abuse"
    if any(x in s for x in ["yes", "haan", "हाँ", "ஆம்", "ok", "okay", "sure"]): return "yes"
    return "unknown"

def get_intent_details(text, language, current_state):
    """
    Return the intent together with any extracted delivery date and slot.
    """

    deterministic_intent = detect_intent(text)

    # Safety-critical and straightforward intents stay deterministic.
    if deterministic_intent in ("stop", "no", "yes", "refuse", "abuse",
                                "address", "prepaid"):
        return {
            "intent": deterministic_intent,
            "date_text": None,
            "slot": None,
        }

    # Groq is useful for extracting dates and slots from natural language.
    # This also handles messages that the keyword detector cannot understand.
    if deterministic_intent in ("reattempt", "unknown"):
        try:
            result = classify_message(mask_pii(text), language)

            if not isinstance(result, dict):
                raise ValueError("Invalid classifier response")

            confidence = result.get("confidence", 0)
            if not isinstance(confidence, (int, float)):
                raise ValueError("Invalid confidence")

            if not 0 <= confidence <= 1 or confidence < 0.75:
                return {
                    "intent": deterministic_intent if deterministic_intent == "reattempt" else "unknown",
                    "date_text": None,
                    "slot": None,
                }

            mapping = {
                "reschedule": "reattempt",
                "address": "address",
                "prepaid": "prepaid",
                "refuse": "refuse",
                "stop": "stop",
                "abuse": "abuse",
            }

            return {
                "intent": mapping.get(result.get("intent"), "unknown"),
                "date_text": result.get("date_text"),
                "slot": result.get("slot"),
            }

        except Exception:
            return {
                "intent": deterministic_intent if deterministic_intent == "reattempt" else "unknown",
                "date_text": None,
                "slot": None,
            }

    return {
        "intent": deterministic_intent,
        "date_text": None,
        "slot": None,
    }


def get_intent(text, language, current_state):
    """Backward-compatible intent-only helper."""
    return get_intent_details(text, language, current_state)["intent"]

def mask_pii(text):
    text = re.sub(r'\b[6-9]\d{9}\b', '[PHONE]', text)
    text = re.sub(r'\b\d{6}\b', '[PINCODE]', text)
    text = re.sub(r'\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b', '[EMAIL]', text, flags=re.I)
    return text


def response(cid, text):
    conv = store.get_conversation(cid)
    lang = detect_language(text, conv["language"])
    store.update_conversation(cid, language=lang)
    t = TRANSLATIONS[lang]
    if conv["opted_out"]:
        return []

    intent_details = get_intent_details(text, lang, conv["state"])
    intent = intent_details["intent"]

    if intent == "stop":
        store.update_conversation(
            cid,
            opted_out=1,
            state="opted_out"
        )
        return [t["stop"]]
    if intent == "abuse":
        store.update_conversation(cid, state="closed_abuse")
        return [t["refuse"]]
    if intent == "refuse":
        store.update_conversation(cid, state="awaiting_rto_confirmation", outcome_json=json.dumps({"type":"rto_pending"}))
        return ["I understand. Please confirm that you want us to stop delivery attempts and return this shipment to the seller. Reply YES to confirm or NO to cancel."]
    if intent == "yes" and conv["state"] == "awaiting_rto_confirmation":
        return [{"__action":"rto","payload":{"reason":"Customer declined delivery via rescue chat"}}]
    if intent == "no" and conv["state"] in ("awaiting_rto_confirmation", "awaiting_slot_confirmation", "awaiting_address_confirmation", "awaiting_prepaid_confirmation"):
        store.update_conversation(cid, state="open", outcome_json=None)
        return [t["clarify"]]
    if intent == "address" or conv["state"] == "awaiting_address":
        # Accept a compact labelled format so the address can be validated before write-back.
        pin = re.search(r'(?<!\d)(\d{6})(?!\d)', text)
        if not pin:
            store.update_conversation(cid, state="awaiting_address")
            return [t["address"]]
        lines = [part.strip() for part in re.split(r'[\n,;]+', text) if part.strip()]
        line1 = next((x.split(":",1)[1].strip() for x in lines if x.lower().startswith(("address:", "line1:"))), None)
        city = next((x.split(":",1)[1].strip() for x in lines if x.lower().startswith("city:")), None)
        landmark = next((x.split(":",1)[1].strip() for x in lines if x.lower().startswith("landmark:")), None)
        if not line1 or not city:
            store.update_conversation(cid, state="awaiting_address")
            return ["Please send the details as: Address: house/street, City: city name, Pincode: 6 digits, Landmark: nearby place."]
        payload = {"line1": line1, "city": city, "pincode": pin.group(1), "landmark": landmark or ""}
        store.update_conversation(cid, state="awaiting_address_confirmation", outcome_json=json.dumps({"type":"address_pending", **payload}))
        return [f"Please confirm this address: {line1}, {city}, pincode {pin.group(1)}, landmark {landmark or 'not provided'}. Reply YES to submit or NO to cancel."]
    if intent == "yes" and conv["state"] == "awaiting_address_confirmation":
        outcome = json.loads(conv["outcome_json"] or "{}")
        return [{"__action":"address","payload":{k:outcome[k] for k in ["line1","city","pincode","landmark"]}}]
    if intent == "prepaid":
        store.update_conversation(cid, state="awaiting_prepaid_confirmation", outcome_json=json.dumps({"type":"prepaid_pending"}))
        return ["I can record a request to switch this shipment to prepaid. Please confirm: reply YES."]
    if intent == "yes" and conv["state"] == "awaiting_prepaid_confirmation":
        return [{"__action":"payment-mode","payload":{"mode":"prepaid"}}]
    if intent == "reattempt":

        # Recover any previously saved delivery preferences.
        previous = json.loads(conv["outcome_json"] or "{}")

        # Resolve the date from the current message first.
        d = (
            resolve_delivery_date(intent_details.get("date_text"))
            or parse_date(text)
            or previous.get("date")
        )

        # Resolve the slot from the current message first.
        slot = intent_details.get("slot")

        if slot not in ("morning", "afternoon", "evening"):
            slot = next(
                (
                    s for s in ("morning", "afternoon", "evening")
                    if s in text.lower()
                ),
                None
            )

        # Preserve any previously collected slot.
        if not slot:
            slot = previous.get("slot")

        # Save incomplete preferences instead of losing them.
        if not d or not slot:

            pending = {
                "type": "reattempt_pending",
                "date": d,
                "slot": slot
            }

            store.update_conversation(
                cid,
                state="awaiting_slot",
                outcome_json=json.dumps(pending)
            )

            return [t["slot"]]

        # Both values are available. Ask for explicit confirmation.
        store.update_conversation(
            cid,
            state="awaiting_slot_confirmation",
            outcome_json=json.dumps({
                "type": "reattempt_pending",
                "date": d,
                "slot": slot
            })
        )

        return [
            f"Please confirm: should we schedule delivery on {d} "
            f"in the {slot} slot? Reply YES or NO."
        ]
    if intent == "yes" and conv["state"] == "awaiting_slot_confirmation":
        outcome = json.loads(conv["outcome_json"] or "{}")
        return [{"__action":"reattempt","payload":{"date":outcome["date"],"slot":outcome["slot"],"note":"Customer confirmed via rescue chat"}}]
    return [t["clarify"]]
