"""Deterministic, auditable NDR rescue conversation state machine.

LLM can be added later for free-form interpretation. Critical TMS actions remain
validated deterministic operations, never direct model tool calls.
"""
import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.db import store
from app.integrations.llm import classify_message, understand_message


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

FLOW_TEXT = {
    "en": {
        "rto_confirm": "I understand. Please confirm that you want us to stop delivery attempts and return this shipment to the seller. Reply YES to confirm or NO to cancel.",
        "address_format": "Please send: Address: house/street, City: city name, Pincode: 6 digits, Landmark: nearby place.",
        "address_confirm": "Please confirm this address: {line1}, {city}, pincode {pincode}, landmark {landmark}. Reply YES to submit or NO to cancel.",
        "prepaid_confirm": "I can record a request to switch this shipment to prepaid. Please confirm: reply YES.",
        "reattempt_confirm": "Please confirm: should we schedule delivery on {date} in the {slot} slot? Reply YES or NO.",
        "pincode_unsupported": "I couldn't confirm that this pincode is serviceable. Please send a different six-digit pincode or ask for support.",
        "voice_unclear": "I couldn't clearly understand that. A support teammate will help you shortly.",
        "address_missing": "Thanks. To verify and update your address, please share your {missing}.",
        "ask_slot_only": "Certainly. I understood {weekday}, {date}. Would morning, afternoon or evening work better?",
        "ask_date_only": "Got it, {slot} slot. Which date works best? Available dates: {options}.",
        "date_sunday": "Sorry, deliveries are not available on Sundays ({weekday}, {date}). Please choose one of these available dates: {options}.",
        "date_out_of_range": "Sorry, {weekday}, {date} is outside our allowed delivery window (next {window} days). Please choose one of these available dates: {options}.",
        "reattempt_confirm": "I can schedule delivery for {weekday}, {date} in the {slot} slot. Shall I confirm this? Reply YES or NO.",
        "human_handoff": "Absolutely. I'll connect you with a human support agent. Your conversation has been flagged for human assistance. Please wait while our support team takes over.",
    },
    "hi": {
        "rto_confirm": "समझ गया। क्या आप डिलीवरी रोककर पार्सल विक्रेता को वापस भेजने की पुष्टि करते हैं? पुष्टि के लिए YES या रद्द करने के लिए NO लिखें।",
        "address_format": "कृपया भेजें: पता, शहर, 6 अंकों का पिनकोड और पास का लैंडमार्क।",
        "address_confirm": "कृपया इस पते की पुष्टि करें: {line1}, {city}, पिनकोड {pincode}, लैंडमार्क {landmark}। भेजने के लिए YES या रद्द करने के लिए NO लिखें।",
        "prepaid_confirm": "मैं इस पार्सल को प्रीपेड करने का अनुरोध दर्ज कर सकता हूँ। पुष्टि के लिए YES लिखें।",
        "reattempt_confirm": "कृपया पुष्टि करें: क्या {date} को {slot} समय में डिलीवरी तय करें? YES या NO लिखें।",
        "ask_slot_only": "जी बिल्कुल। मैंने तारीख {weekday}, {date} समझी है। सुबह, दोपहर या शाम में कौन सा समय सही रहेगा?",
        "ask_date_only": "ठीक है, {slot} समय। कौन सी तारीख सही रहेगी? उपलब्ध तारीखें: {options}।",
        "date_sunday": "माफ़ करें, रविवार ({weekday}, {date}) को डिलीवरी उपलब्ध नहीं है। कृपया इन उपलब्ध तारीखों में से चुनें: {options}।",
        "date_out_of_range": "माफ़ करें, {weekday}, {date} उपलब्ध डिलीवरी समय सीमा (अगले {window} दिन) से बाहर है। कृपया इन उपलब्ध तारीखों में से चुनें: {options}।",
        "pincode_unsupported": "इस पिनकोड पर डिलीवरी की पुष्टि नहीं हो सकी। कृपया दूसरा 6 अंकों का पिनकोड भेजें या सहायता माँगें।",
        "voice_unclear": "आवाज़ साफ़ समझ नहीं आई। सहायता टीम जल्द मदद करेगी।",
        "address_missing": "धन्यवाद। पता सत्यापित करने के लिए कृपया {missing} भेजें।",
        "human_handoff": "बिल्कुल। मैं आपको एक मानव सहायता एजेंट से जोड़ रहा हूँ। आपकी बातचीत को सहायता टीम के लिए चिह्नित कर दिया गया है। कृपया प्रतीक्षा करें।",
    },
    "hinglish": {
        "rto_confirm": "Samajh gaya. Kya aap delivery rok kar parcel seller ko return karne ki pushti karte hain? YES confirm ke liye ya NO cancel ke liye bhejein.",
        "address_format": "Address, city, 6-digit pincode aur nearby landmark bhejein.",
        "address_confirm": "Address confirm karein: {line1}, {city}, pincode {pincode}, landmark {landmark}. Submit ke liye YES ya cancel ke liye NO bhejein.",
        "prepaid_confirm": "Main prepaid karne ki request record kar sakta hoon. Confirm karne ke liye YES bhejein.",
        "reattempt_confirm": "Confirm karein: {date} ko {slot} slot mein delivery schedule karein? YES ya NO bhejein.",
        "pincode_unsupported": "Is pincode par delivery confirm nahi ho paayi. Koi doosra 6-digit pincode bhejein ya support maangein.",
        "voice_unclear": "Awaaz clear samajh nahi aayi. Support teammate jald help karega.",
        "address_missing": "Thanks! Address verify karne ke liye please apna {missing} share karein.",
        "ask_slot_only": "Bilkul. Maine date {weekday}, {date} samjhi hai. Morning, afternoon ya evening kaun sa slot theek rahega?",
        "ask_date_only": "Theek hai, {slot} slot. Kaun si date best rahegi? Available dates: {options}.",
        "date_sunday": "Sorry, Sunday ({weekday}, {date}) ko delivery available nahi hai. Please in available dates mein se choose karein: {options}.",
        "date_out_of_range": "Sorry, {weekday}, {date} allowed delivery window (next {window} days) ke bahar hai. Please in available dates mein se choose karein: {options}.",
        "human_handoff": "Bilkul. Main aapko human support agent se connect kar raha hoon. Aapki conversation support team ke liye flag kar di gayi hai. Please wait karein jab tak hamari team takeover karti hai.",
    },
    "ta": {
        "rto_confirm": "புரிந்தது. விநியோகத்தை நிறுத்தி பார்சலை விற்பனையாளருக்குத் திருப்புவதை உறுதிப்படுத்துகிறீர்களா? உறுதிக்கு YES அல்லது ரத்துசெய்ய NO என அனுப்பவும்.",
        "address_format": "சரியான முகவரி, நகரம், 6 இலக்க அஞ்சல் குறியீடு மற்றும் அருகிலுள்ள அடையாளத்தை அனுப்பவும்.",
        "address_confirm": "இந்த முகவரியை உறுதிப்படுத்தவும்: {line1}, {city}, அஞ்சல் குறியீடு {pincode}, அடையாளம் {landmark}. அனுப்ப YES அல்லது ரத்துசெய்ய NO என பதிலளிக்கவும்.",
        "prepaid_confirm": "முன்பணம் செலுத்தும் கோரிக்கையைப் பதிவு செய்யலாம். உறுதிப்படுத்த YES என பதிலளிக்கவும்.",
        "reattempt_confirm": "உறுதிப்படுத்தவும்: {date} அன்று {slot} நேரத்தில் விநியோகத்தைத் திட்டமிடலாமா? YES அல்லது NO என பதிலளிக்கவும்.",
        "pincode_unsupported": "இந்த அஞ்சல் குறியீட்டில் விநியோகத்தை உறுதிப்படுத்த முடியவில்லை. வேறு 6 இலக்கக் குறியீட்டை அனுப்பவும் அல்லது உதவி கேட்கவும்.",
        "voice_unclear": "குரல் தெளிவாகப் புரியவில்லை. உதவிக் குழு விரைவில் தொடர்புகொள்ளும்.",
        "address_missing": "நன்றி. முகவரியைச் சரிபார்க்க தயவுசெய்து {missing} அனுப்பவும்.",
        "ask_slot_only": "சரி. {weekday}, {date} எனப் புரிந்துகொண்டேன். காலை (morning), மதியம் (afternoon) அல்லது மாலை (evening) எது வசதியானது?",
        "ask_date_only": "சரி, {slot} நேரம். எந்தத் தேதி வசதியானது? கிடைக்கும் தேதிகள்: {options}.",
        "date_sunday": "மன்னிக்கவும், ஞாயிற்றுக்கிழமை ({weekday}, {date}) விநியோகம் இல்லை. கிடைக்கும் தேதிகளில் ஒன்றைத் தேர்வுசெய்யவும்: {options}.",
        "date_out_of_range": "மன்னிக்கவும், {weekday}, {date} அனுமதிக்கப்பட்ட விநியோக வரம்பிற்கு (அடுத்த {window} நாட்கள்) வெளியே உள்ளது. கிடைக்கும் தேதிகளில் ஒன்றைத் தேர்வுசெய்யவும்: {options}.",
        "human_handoff": "நிச்சயமாக. நான் உங்களை மனித ஆதரவு முகவருடன் இணைக்கிறேன். உங்கள் உரையாடல் உதவிக்குறிக்கப்பட்டுள்ளது. எங்கள் ஆதரவுக் குழு பொறுப்பேற்கும் வரை காத்திருக்கவும்.",
    },
}


def flow_text(language, key, brand_config=None, **values):
    template = (brand_config or {}).get("templates", {}).get(key)
    try:
        if template:
            return template.format(**values)
    except (KeyError, ValueError):
        pass
    return FLOW_TEXT.get(language, FLOW_TEXT["en"])[key].format(**values)


def brand_message(brand_config, key, fallback):
    value = (brand_config or {}).get("templates", {}).get(key)
    return value if isinstance(value, str) and value.strip() else fallback
def detect_language(text, fallback="en"):
    if re.search(r'[அ-ஹ]', text): return "ta"
    if re.search(r'[\u0900-\u097F]', text): return "hi"
    low = text.lower()
    if any(re.search(rf'\b{w}\b', low) for w in ["kya", "hai", "nahi", "nahin", "haan", "karna", "mera", "aap", "kal", "parso", "subah", "shaam", "dopahar", "pata", "bhejo", "theek"]): return "hinglish"
    return fallback if fallback in TRANSLATIONS else "en"


def norm_reason(event):
    raw = str(event.get("reason_code", event.get("reason", event.get("ndr_reason", "unknown")))).lower()
    for key in REASON_TEXT:
        if key in raw: return key
    return "unreachable" if raw in ("customer_not_available", "cnr", "no_response") else raw


def start_message(event, language, brand_config=None):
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
    values = {
        "name": name,
        "awb": awb,
        "reason": reason,
    }
    template = (brand_config or {}).get("templates", {}).get("opening")
    try:
        return template.format(**values) if template else t["hello"].format(**values)
    except (KeyError, ValueError):
        return t["hello"].format(**values)


WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

WEEKDAY_PATTERNS = [
    (0, (r"\bmonday\b", r"\bmon\b", "सोमवार", "திங்கட்கிழமை", "திங்கள்")),
    (1, (r"\btuesday\b", r"\btues?\b", "मंगलवार", "செவ்வாய்க்கிழமை", "செவ்வாய்")),
    (2, (r"\bwednesday\b", r"\bwed\b", "बुधवार", "புதன்கிழமை", "புதன்")),
    (3, (r"\bthursday\b", r"\bthurs?\b", "गुरुवार", "बृहस्पतिवार", "வியாழக்கிழமை", "வியாழன்")),
    (4, (r"\bfriday\b", r"\bfri\b", "शुक्रवार", "வெள்ளிக்கிழமை", "வெள்ளி")),
    (5, (r"\bsaturday\b", r"\bsat\b", "शनिवार", "சனிக்கிழமை", "சனி")),
    (6, (r"\bsunday\b", r"\bsun\b", "रविवार", "इतवार", "ஞாயிற்றுக்கிழமை", "ஞாயிறு")),
]

NEXT_MODIFIERS = (r"\bnext\b", r"\bagle\b", r"\bagla\b", "अगले", "अगला", "அடுத்த")
THIS_MODIFIERS = (r"\bthis\b", r"\bcoming\b", r"\bis\b", "इस", "இந்த")


def _now_ist():
    """Return current datetime in Asia/Kolkata timezone (monkeypatchable in tests)."""
    return datetime.now(ZoneInfo("Asia/Kolkata"))


def valid_reattempt_dates(today=None, max_days=3):
    ref = today or _now_ist().date()
    return [
        ref + timedelta(days=offset)
        for offset in range(max_days + 1)
        if (ref + timedelta(days=offset)).weekday() != 6
    ]


def format_date_options(today=None, max_days=3):
    return ", ".join(f"{WEEKDAY_NAMES[d.weekday()]} ({d.isoformat()})" for d in valid_reattempt_dates(today, max_days))


def _find_weekday(text):
    low = text.lower()
    for wd, patterns in WEEKDAY_PATTERNS:
        for pat in patterns:
            if pat.startswith(r"\b"):
                if re.search(pat, low):
                    return wd
            elif pat in low:
                return wd
    return None


def _has_modifier(text, modifiers):
    low = text.lower()
    for mod in modifiers:
        if mod.startswith(r"\b"):
            if re.search(mod, low):
                return True
        elif mod in low:
            return True
    return False


def _validate_target_date(target, today, max_days):
    weekday = WEEKDAY_NAMES[target.weekday()]
    iso = target.isoformat()
    if target.weekday() == 6:
        return {"date": None, "raw_date": iso, "weekday": weekday, "status": "sunday"}
    if target < today or target > today + timedelta(days=max_days):
        return {"date": None, "raw_date": iso, "weekday": weekday, "status": "out_of_range"}
    return {"date": iso, "raw_date": iso, "weekday": weekday, "status": "valid"}


def extract_date_expression(text, today=None, max_days=3):
    """Interpret English, Hindi, Hinglish, and Tamil date phrases using Asia/Kolkata time."""
    if not text:
        return {"date": None, "raw_date": None, "weekday": None, "status": "none"}

    ref = today or _now_ist().date()
    value = str(text).strip().lower()

    # 1. Explicit ISO date
    iso_match = re.search(r'\b(20\d{2}-\d{2}-\d{2})\b', value)
    if iso_match:
        try:
            target = date.fromisoformat(iso_match.group(1))
            return _validate_target_date(target, ref, max_days)
        except ValueError:
            return {"date": None, "raw_date": None, "weekday": None, "status": "none"}

    # 2. Multi-day relative expressions ("day after tomorrow", "do din baad", "in 3 days", etc.)
    if any(p in value for p in ("day after tomorrow", "परसों", "parso", "நாளை மறுநாள்", "after two days", "in two days", "after 2 days", "in 2 days", "do din baad", "2 din baad", "दो दिन बाद", "இரண்டு நாட்களுக்குப் பிறகு", "இரண்டு நாள் கழித்து")):
        return _validate_target_date(ref + timedelta(days=2), ref, max_days)
    if any(p in value for p in ("after three days", "in three days", "after 3 days", "in 3 days", "teen din baad", "3 din baad", "तीन दिन बाद", "மூன்று நாட்களுக்குப் பிறகு")):
        return _validate_target_date(ref + timedelta(days=3), ref, max_days)

    rel_num = re.search(r'\b(?:in|after)\s+(\d+)\s+days?\b|\b(\d+)\s+din\s+baad\b', value)
    if rel_num:
        offset = int(rel_num.group(1) or rel_num.group(2))
        return _validate_target_date(ref + timedelta(days=offset), ref, max_days)

    # 3. Weekday expressions ("this Friday", "next Monday", "agle Monday", "अगले सोमवार", "அடுத்த திங்கள்")
    wd = _find_weekday(value)
    if wd is not None:
        is_next = _has_modifier(value, NEXT_MODIFIERS)
        days_ahead = (wd - ref.weekday()) % 7
        if is_next:
            # Distinguish "next <weekday>" from "this/coming <weekday>".
            days_ahead = days_ahead + 7 if days_ahead > 0 else 7
        target = ref + timedelta(days=days_ahead)
        return _validate_target_date(target, ref, max_days)

    # 4. Tomorrow / Today
    if any(p in value for p in ("tomorrow", "कल", "kal", "நாளை")):
        return _validate_target_date(ref + timedelta(days=1), ref, max_days)
    if any(p in value for p in ("today", "आज", "இன்று")):
        return _validate_target_date(ref, ref, max_days)

    return {"date": None, "raw_date": None, "weekday": None, "status": "none"}


def parse_date(text, today=None, max_days=3):
    match = re.search(r'\b(20\d{2}-\d{2}-\d{2})\b', text)
    if not match: return None
    try:
        d = date.fromisoformat(match.group(1))
        ref = today or _now_ist().date()
        if d < ref or d > ref + timedelta(days=max_days) or d.weekday() == 6:
            return None
        return d.isoformat()
    except ValueError: return None


def resolve_delivery_date(date_text, today=None, max_days=3):
    """Convert natural-language or ISO date expressions into a valid YYYY-MM-DD in IST."""
    if not date_text:
        return None
    return extract_date_expression(date_text, today=today, max_days=max_days)["date"]


def detect_slot(text):
    value = text.lower()
    terms = {
        "morning": ("morning", "सुबह", "subah", "காலை"),
        "afternoon": ("afternoon", "दोपहर", "dopahar", "மதியம்"),
        "evening": ("evening", "शाम", "shaam", "மாலை"),
    }
    return next((slot for slot, words in terms.items() if any(word in value for word in words)), None)


def detect_relative_date(text):
    value = text.lower()
    for phrase in ("day after tomorrow", "परसों", "parso", "நாளை மறுநாள்", "after two days", "in two days", "do din baad", "दो दिन बाद", "after three days", "in three days", "teen din baad", "तीन दिन बाद", "இரண்டு நாட்களுக்குப் பிறகு", "மூன்று நாட்களுக்குப் பிறகு"):
        if phrase in value:
            return phrase
    if _find_weekday(value) is not None or re.search(r'\b(?:in|after)\s+\d+\s+days?\b|\b\d+\s+din\s+baad\b', value):
        return text
    for phrase in ("tomorrow", "कल", "kal", "நாளை"):
        if phrase in value:
            return phrase
    for phrase in ("today", "आज", "இன்று"):
        if phrase in value:
            return phrase
    return None


def _has_negated_address(s):
    return any(p in s for p in (
        "don't change my address", "dont change my address", "do not change my address",
        "don't update my address", "dont update my address", "do not update my address",
        "keep my address", "address mat badlo",
    ))


def _is_human_handoff_request(s):
    phrases = (
        # English
        "real person", "talk to a person", "speak to a person", "talk to person",
        "speak to a human", "talk to a human", "human please", "human agent",
        "connect me to an agent", "talk to an agent", "speak to an agent", "speak with an agent",
        "customer support", "customer care", "live agent", "support agent", "human support",
        "transfer me", "someone real", "stop talking to a bot", "don't want to talk to a bot",
        "dont want to talk to a bot", "no bot", "not a bot", "talk to someone", "speak to someone",
        # Hinglish / Hindi (romanized + Devanagari)
        "insaan se baat", "insan se baat", "kisi insaan", "agent se baat", "human se baat",
        "customer care se", "support se baat", "bot se baat nahi", "kisi se baat karni",
        "इंसान से बात", "एजेंट से बात", "कस्टमर केयर", "किसी से बात करनी",
        # Tamil
        "மனிதருடன் பேச", "மனிதர்", "ஆதரவு முகவர்", "வாடிக்கையாளர் சேவை", "யாராவது பேச",
        "human kitta", "agent kitta", "support kitta", "pesanum",
    )
    if any(p in s for p in phrases):
        return True
    if re.search(r'\b(human|agent|representative|operator)\b', s) and re.search(r'\b(talk|speak|connect|transfer|want|need|please|help|call)\b', s):
        return True
    return False


def detect_intent(text):
    s = text.lower().strip()
    if s == "stop" or s.startswith("stop ") or s in ("unsubscribe", "opt out", "opt-out", "stop messages", "stop sending") or s in ("रोकें", "बंद करो", "நிறுத்து"): return "stop"
    if _is_human_handoff_request(s): return "human_handoff"
    if s in ("no", "nope", "नहीं", "இல்லை", "nahi", "nahin"): return "no"
    if any(x in s for x in ["not ordered", "didn't order", "did not order", "cancel", "don't want", "do not want", "refuse", "decline", "வேண்டாம்", "நहीं चाहिए", "nahi chahiye", "nahin chahiye"]): return "refuse"
    if not _has_negated_address(s) and any(x in s for x in ["address", "पता", "முகவரி", "landmark", "pin code", "pincode"]): return "address"
    if any(x in s for x in ["prepaid", "pay online", "online payment", "cash not ready", "cod not ready", "முன்பணம்", "प्रीपेड"]): return "prepaid"
    if detect_slot(s) or extract_date_expression(s)["status"] != "none": return "reattempt"
    if any(x in s for x in ["abuse", "fuck", "idiot", "stupid", "போடா"]): return "abuse"
    if any(x in s for x in ["maybe", "not sure", "later", "need more time", "soch ke"]): return "uncertain"
    clean = re.sub(r'[.,!?]+', ' ', s)
    clean = re.sub(r'\s+', ' ', clean).strip()
    if clean in ("yes", "haan", "हाँ", "ஆம்", "ok", "okay", "sure", "theek hai", "haan theek hai", "சரி", "yes please", "yes that's correct", "that's correct", "correct"): return "yes"
    return "unknown"


def _mask_history(history):
    if not history:
        return None
    return [
        {"sender": turn.get("sender", "unknown"), "text": mask_pii(str(turn.get("text", "")))}
        for turn in history[-6:]
    ]


def get_intent_details(text, language, current_state, history=None, pending=None):
    """Return intent and structured entities using context-aware NLU without trusting LLM actions."""
    deterministic_intent = detect_intent(text)
    relative_date = detect_relative_date(text)
    deterministic_slot = detect_slot(text)
    # Fast-path unambiguous safety/control inputs without an LLM call.
    if deterministic_intent in ("stop", "human_handoff", "no", "yes", "uncertain", "refuse", "abuse", "address", "prepaid"):
        return {
            "intent": deterministic_intent,
            "date_text": relative_date,
            "slot": deterministic_slot,
            "confirmation_status": "confirmed" if deterministic_intent == "yes" else ("rejected" if deterministic_intent == "no" else ("uncertain" if deterministic_intent == "uncertain" else "none")),
        }

    if deterministic_intent in ("reattempt", "unknown"):
        try:
            masked_text = mask_pii(text)
            from app.integrations import llm as _llm_mod
            if (history or pending) and classify_message is _llm_mod.classify_message:
                # Prefer context-aware LLM call in multi-turn conversations.
                result = understand_message(
                    masked_text,
                    language=language,
                    state=current_state,
                    history=_mask_history(history),
                    pending=pending,
                )
            else:
                result = classify_message(masked_text, language)
            if not isinstance(result, dict):
                raise ValueError("Invalid classifier response")
            confidence = result.get("confidence", 0)
            if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1 or confidence < 0.75:
                return {"intent": deterministic_intent if deterministic_intent == "reattempt" else "unknown",
                        "date_text": relative_date, "slot": deterministic_slot, "confirmation_status": "none"}
            mapping = {
                "reschedule": "reattempt", "address": "address", "prepaid": "prepaid",
                "refuse": "refuse", "stop": "stop", "abuse": "abuse", "human_handoff": "human_handoff",
                "confirm": "yes", "reject": "no", "question": "question",
            }
            mapped_intent = mapping.get(result.get("intent"), "unknown")
            confirmation_status = result.get("confirmation_status", "none")
            # Never treat uncertain or negated responses as confirmation.
            if confirmation_status == "uncertain":
                mapped_intent = "uncertain"
            elif deterministic_intent == "reattempt" and mapped_intent in ("unknown", "question", "no"):
                # Preserve deterministic date/slot replies (e.g. "afternoon", "Monday").
                mapped_intent = "reattempt"
            slot = result.get("slot")
            return {
                "intent": mapped_intent,
                "detected_language": result.get("detected_language"),
                "date_text": result.get("date_text") or relative_date,
                "slot": slot if slot in ("morning", "afternoon", "evening") else deterministic_slot,
                "confirmation_status": confirmation_status,
                "address_line1": result.get("address_line1") or "",
                "address_city": result.get("address_city") or "",
                "address_pincode": result.get("address_pincode") or "",
                "address_landmark": result.get("address_landmark") or "",
                "needs_clarification": bool(result.get("needs_clarification", False)),
                "missing_information": result.get("missing_information") or [],
            }
        except Exception:
            return {"intent": deterministic_intent if deterministic_intent == "reattempt" else "unknown",
                    "date_text": relative_date, "slot": deterministic_slot, "confirmation_status": "none"}

    return {"intent": deterministic_intent, "date_text": relative_date, "slot": deterministic_slot, "confirmation_status": "none"}


def get_intent(text, language, current_state):
    """Backward-compatible intent-only helper."""
    return get_intent_details(text, language, current_state)["intent"]

def mask_pii(text):
    text = re.sub(r'(?:\+?91[\s-]?)?\b[6-9]\d{9}\b', '[PHONE]', text)
    text = re.sub(r'\b\d{6}\b', '[PINCODE]', text)
    text = re.sub(r'\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b', '[EMAIL]', text, flags=re.I)
    return text


KNOWN_CITIES = (
    "Mumbai", "Delhi", "New Delhi", "Bengaluru", "Bangalore", "Hyderabad", "Ahmedabad",
    "Chennai", "Kolkata", "Pune", "Jaipur", "Surat", "Lucknow", "Kanpur", "Nagpur",
    "Indore", "Thane", "Bhopal", "Visakhapatnam", "Patna", "Vadodara", "Ghaziabad",
    "Ludhiana", "Agra", "Nashik", "Faridabad", "Meerut", "Rajkot", "Varanasi",
    "Noida", "Gurugram", "Gurgaon", "Kochi", "Coimbatore", "Madurai", "Chandigarh",
    "Mysuru", "Mysore", "Tiruchirappalli", "Trichy", "Salem", "Tiruppur", "Erode",
)

MISSING_FIELD_LABELS = {
    "en": {"line1": "house/street address", "city": "city name", "pincode": "6-digit pincode"},
    "hi": {"line1": "मकान/गली का पता", "city": "शहर का नाम", "pincode": "6 अंकों का पिनकोड"},
    "hinglish": {"line1": "house/street address", "city": "city name", "pincode": "6-digit pincode"},
    "ta": {"line1": "வீடு/தெரு முகவரி", "city": "நகரம்", "pincode": "6 இலக்க அஞ்சல் குறியீடு"},
}


def extract_address(text, previous=None):
    """Extract address fields from labelled or natural-language text without inventing missing data."""
    previous = previous or {}
    raw = text.strip()
    lines = [part.strip() for part in re.split(r'[\n,;]+', raw) if part.strip()]

    line1 = next((x.split(":", 1)[1].strip() for x in lines if x.lower().startswith(("address:", "line1:"))), None)
    city = next((x.split(":", 1)[1].strip() for x in lines if x.lower().startswith("city:")), None)
    landmark = next((x.split(":", 1)[1].strip() for x in lines if x.lower().startswith("landmark:")), None)

    pin_match = re.search(r'(?<!\d)(\d{6})(?!\d)', raw)
    pincode = pin_match.group(1) if pin_match else previous.get("pincode")

    # Natural-language landmark extraction (English, Hindi, Hinglish, Tamil).
    if landmark is None:
        lm_match = re.search(
            r'(?:landmark\s*[:\-]?\s*|\bnear\b|\bopp\.?\b|\bopposite\b|\bbehind\b|\bnext\s+to\b|\bke\s+paas\b|\bke\s+samne\b)\s*([^,;\n]+)',
            raw,
            flags=re.I,
        )
        if not lm_match:
            lm_match = re.search(r'([^,;\n]+?)\s*(?:के\s+पास|पास\s+में|அருகில்|பக்கத்தில்)', raw)
        if lm_match:
            candidate = lm_match.group(1).strip(" .,-:")
            candidate = re.sub(r'\b\d{6}\b', '', candidate).strip(" .,-:")
            if candidate:
                landmark = candidate

    # Natural-language city extraction from known Indian cities (case-insensitive).
    if not city:
        for known in KNOWN_CITIES:
            if re.search(rf'\b{re.escape(known)}\b', raw, flags=re.I):
                city = known
                break
        if not city:
            # Handle common Tamil/Hindi city names for major hubs.
            native_cities = {
                "சென்னை": "Chennai", "மதுரை": "Madurai", "கோயம்புத்தூர்": "Coimbatore",
                "मुंबई": "Mumbai", "दिल्ली": "Delhi", "पुणे": "Pune", "बेंगलुरु": "Bengaluru",
                "बंगलौर": "Bengaluru", "हैदराबाद": "Hyderabad", "चेन्नई": "Chennai",
                "कोलकाता": "Kolkata", "जयपुर": "Jaipur", "लखनऊ": "Lucknow", "नोएडा": "Noida",
            }
            for token, normalized in native_cities.items():
                if token in raw:
                    city = normalized
                    break

    # Natural-language street/address line extraction when not explicitly labelled.
    if not line1:
        cleaned = raw
        # Strip leading intent phrases without dropping actual address content.
        cleaned = re.sub(
            r'^(?:please\s+)?(?:update|change|correct|my|new|send\s+to|deliver\s+to|mera|naya|pata|address|is|to|hai|मेरा\s+पता|नया\s+पता|புதிய\s+முகவரி|என்\s+முகவரி)\b[\s:,\-]*',
            '',
            cleaned,
            flags=re.I,
        )
        cleaned = re.sub(
            r'^(?:please\s+)?(?:update|change|correct|my|new|send\s+to|deliver\s+to|mera|naya|pata|address|is|to|hai)\b[\s:,\-]*',
            '',
            cleaned,
            flags=re.I,
        )
        # Remove pincode, landmark clause, and standalone city segment.
        if pincode:
            cleaned = re.sub(rf'\b(?:pin\s*code|pincode|pin|पिनकोड|அஞ்சல்\s*குறியீடு)?\s*[:\-]?\s*{re.escape(pincode)}\b', '', cleaned, flags=re.I)
        if landmark:
            cleaned = re.sub(
                r'(?:,?\s*(?:landmark\s*[:\-]?\s*|\bnear\b|\bopp\.?\b|\bopposite\b|\bbehind\b|\bnext\s+to\b|\bke\s+paas\b|\bke\s+samne\b)\s*' + re.escape(landmark) + r')',
                '',
                cleaned,
                flags=re.I,
            )
        if city:
            cleaned = re.sub(rf',?\s*\b{re.escape(city)}\b(?:\s*[-,]\s*)?', ' ', cleaned, flags=re.I)
        # Reject pure intent/command phrases that contain no actual house/street data.
        cleaned = re.sub(r'\s+', ' ', cleaned).strip(" ,.;:-")
        noise_only = re.fullmatch(
            r'(?:my\s+address\s+is\s+wrong|wrong\s+address|change\s+address|update\s+address|address\s+issue|correct\s+it|please\s+correct\s+it|पता\s+गलत\s+है|गलत\s+पता|முகவரி\s+தவறாக\s+உள்ளது|pata\s+galat\s+hai|no|cancel|stop)?',
            cleaned,
            flags=re.I,
        )
        if cleaned and not noise_only and not re.fullmatch(r'\d{6}', cleaned):
            # Keep meaningful street/house info (contains digit or at least 2 words or >= 5 chars).
            if re.search(r'\d', cleaned) or len(cleaned.split()) >= 2 or len(cleaned) >= 5:
                line1 = cleaned

    return {
        "line1": line1 or previous.get("line1") or "",
        "city": city or previous.get("city") or "",
        "pincode": pincode or "",
        "landmark": landmark if landmark is not None else (previous.get("landmark") or ""),
    }


def _missing_address_prompt(language, missing_fields, brand_config=None):
    labels = MISSING_FIELD_LABELS.get(language, MISSING_FIELD_LABELS["en"])
    joined = ", ".join(labels[f] for f in missing_fields)
    return flow_text(language, "address_missing", brand_config, missing=joined)


def response(cid, text):
    conv = store.get_conversation(cid)
    brand_config = store.get_brand(conv.get("brand_id", "default"))
    lang = detect_language(text, conv["language"])
    settings = brand_config.get("config", {}) if brand_config else {}
    supported = settings.get("supported_languages", ["en", "hi", "hinglish", "ta"])
    if lang not in supported:
        lang = settings.get("default_language", "en")
    store.update_conversation(cid, language=lang)
    t = dict(TRANSLATIONS[lang])
    for key in ("slot", "address", "confirm", "refuse", "stop", "clarify"):
        t[key] = brand_message(brand_config.get("config") if brand_config else None, key, t[key])
    if conv["opted_out"]:
        return []

    pending_data = json.loads(conv["outcome_json"] or "{}") if conv.get("outcome_json") else None
    try:
        recent_history = store.get_messages(cid)[-6:]
    except Exception:
        recent_history = None
    intent_details = get_intent_details(text, lang, conv["state"], history=recent_history, pending=pending_data)
    intent = intent_details["intent"]

    if intent == "stop":
        return [{"__action":"opt-out","payload":{"reason":"Customer requested STOP"},"success_message":t["stop"]}]
    if intent == "human_handoff":
        existing_outcome = json.loads(conv["outcome_json"] or "{}") if conv.get("outcome_json") else {}
        existing_outcome["escalation_reason"] = "CUSTOMER_REQUESTED_HUMAN"
        store.update_conversation(
            cid,
            state="needs_human",
            human_takeover=1,
            outcome_json=json.dumps(existing_outcome),
        )
        store.add_timeline(
            conv["awb"],
            "human_handoff_requested",
            {"conversation_id": cid, "reason": "CUSTOMER_REQUESTED_HUMAN"},
        )
        return [flow_text(lang, "human_handoff", brand_config.get("config") if brand_config else None)]
    if intent == "abuse":
        store.update_conversation(cid, state="closed_abuse")
        return [t["refuse"]]
    if intent == "uncertain" and conv["state"].startswith("awaiting_"):
        # Never treat uncertain responses ("maybe", "later") as confirmation.
        return [t["clarify"]]
    if intent == "refuse":
        store.update_conversation(cid, state="awaiting_rto_confirmation", outcome_json=json.dumps({"type":"rto_pending"}))
        return [flow_text(lang, "rto_confirm", brand_config.get("config") if brand_config else None)]
    if intent == "yes" and conv["state"] == "awaiting_rto_confirmation":
        return [{"__action":"rto","payload":{"reason":"Customer declined delivery via rescue chat"}}]
    if intent == "no" and conv["state"] in ("awaiting_rto_confirmation", "awaiting_slot_confirmation", "awaiting_address_confirmation", "awaiting_prepaid_confirmation"):
        store.update_conversation(cid, state="open", outcome_json=None)
        return [t["clarify"]]
    if intent == "address" or conv["state"] == "awaiting_address":
        previous = json.loads(conv["outcome_json"] or "{}")
        extracted = extract_address(text, previous if previous.get("type") == "address_pending" else None)
        # Merge any validated LLM-extracted address entities without overwriting explicit deterministic hits.
        for key, llm_key in (("line1", "address_line1"), ("city", "address_city"), ("pincode", "address_pincode"), ("landmark", "address_landmark")):
            if not extracted.get(key) and intent_details.get(llm_key):
                val = str(intent_details[llm_key]).strip()
                if key == "pincode" and not re.fullmatch(r"\d{6}", val):
                    continue
                extracted[key] = val
        missing = [field for field in ("line1", "city", "pincode") if not extracted.get(field)]
        if missing:
            store.update_conversation(
                cid,
                state="awaiting_address",
                outcome_json=json.dumps({"type": "address_pending", **extracted}),
            )
            if len(missing) == 3:
                return [t["address"]]
            return [_missing_address_prompt(lang, missing, brand_config.get("config") if brand_config else None)]
        payload = {
            "line1": extracted["line1"],
            "city": extracted["city"],
            "pincode": extracted["pincode"],
            "landmark": extracted["landmark"] or "",
        }
        store.update_conversation(cid, state="awaiting_address_confirmation", outcome_json=json.dumps({"type": "address_pending", **payload}))
        return [{"__action": "validate-address", "payload": payload}]
    if intent == "yes" and conv["state"] == "awaiting_address_confirmation":
        outcome = json.loads(conv["outcome_json"] or "{}")
        return [{"__action":"address","payload":{k:outcome[k] for k in ["line1","city","pincode","landmark"]}}]
    if intent == "prepaid":
        store.update_conversation(cid, state="awaiting_prepaid_confirmation", outcome_json=json.dumps({"type":"prepaid_pending"}))
        return [flow_text(lang, "prepaid_confirm", brand_config.get("config") if brand_config else None)]
    if intent == "yes" and conv["state"] == "awaiting_prepaid_confirmation":
        return [{"__action":"payment-mode","payload":{"mode":"prepaid"}}]
    if intent == "reattempt":
        previous = json.loads(conv["outcome_json"] or "{}")
        policy_days = (brand_config or {}).get("config", {}).get("reattempt_window_days", 3)
        today = _now_ist().date()
        date_info = extract_date_expression(text, today=today, max_days=policy_days)
        if date_info["status"] == "none" and intent_details.get("date_text"):
            date_info = extract_date_expression(intent_details.get("date_text"), today=today, max_days=policy_days)

        # Reject invalid dates explicitly without silently substituting another date.
        if date_info["status"] in ("sunday", "out_of_range"):
            key = "date_sunday" if date_info["status"] == "sunday" else "date_out_of_range"
            store.update_conversation(cid, state="awaiting_slot", outcome_json=json.dumps({"type": "reattempt_pending", "date": None, "slot": previous.get("slot")}))
            return [flow_text(
                lang, key, brand_config.get("config") if brand_config else None,
                weekday=date_info["weekday"], date=date_info["raw_date"],
                window=policy_days, options=format_date_options(today, policy_days),
            )]

        d = date_info["date"] or previous.get("date")
        slot = intent_details.get("slot")
        if slot not in ("morning", "afternoon", "evening"):
            slot = detect_slot(text)
        if not slot:
            slot = previous.get("slot")

        if d and not slot:
            weekday = WEEKDAY_NAMES[date.fromisoformat(d).weekday()]
            store.update_conversation(cid, state="awaiting_slot", outcome_json=json.dumps({"type": "reattempt_pending", "date": d, "slot": None}))
            return [flow_text(lang, "ask_slot_only", brand_config.get("config") if brand_config else None, weekday=weekday, date=d)]

        if slot and not d:
            store.update_conversation(cid, state="awaiting_slot", outcome_json=json.dumps({"type": "reattempt_pending", "date": None, "slot": slot}))
            return [flow_text(lang, "ask_date_only", brand_config.get("config") if brand_config else None, slot=slot, options=format_date_options(today, policy_days))]

        if not d or not slot:
            store.update_conversation(cid, state="awaiting_slot", outcome_json=json.dumps({"type": "reattempt_pending", "date": d, "slot": slot}))
            return [t["slot"]]

        weekday = WEEKDAY_NAMES[date.fromisoformat(d).weekday()]
        store.update_conversation(
            cid,
            state="awaiting_slot_confirmation",
            outcome_json=json.dumps({"type": "reattempt_pending", "date": d, "slot": slot}),
        )
        return [flow_text(lang, "reattempt_confirm", brand_config.get("config") if brand_config else None, weekday=weekday, date=d, slot=slot)]
    if intent == "yes" and conv["state"] == "awaiting_slot_confirmation":
        outcome = json.loads(conv["outcome_json"] or "{}")
        return [{"__action":"reattempt","payload":{"date":outcome["date"],"slot":outcome["slot"],"note":"Customer confirmed via rescue chat"}}]
    return [t["clarify"]]
