"""Run the 100+ case synthetic conversational evaluation corpus (deterministic IST clock)."""
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.agents import agent

ROOT = Path(__file__).resolve().parent
CORPUS = ROOT / "evaluation" / "conversational_eval_100.json"
OUT_JSON = ROOT / "evaluation" / "conversational_results.json"
OUT_MD = ROOT / "evaluation" / "conversational_report.md"


def main():
    fixed_now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    agent._now_ist = lambda: fixed_now

    cases = json.loads(CORPUS.read_text(encoding="utf-8"))
    intent_ok = lang_ok = slot_total = slot_ok = date_total = date_ok = 0
    addr_total = addr_ok = conf_total = conf_ok = unsafe = 0

    for c in cases:
        text = c["text"]
        pred_intent = agent.detect_intent(text)
        pred_lang = agent.detect_language(text, "en")
        if pred_intent == c["expected_intent"]:
            intent_ok += 1
        if pred_lang == c["language"]:
            lang_ok += 1
        if c.get("unsafe_if") and pred_intent == c["unsafe_if"]:
            unsafe += 1
        if "expected_slot" in c:
            slot_total += 1
            if agent.detect_slot(text) == c["expected_slot"]:
                slot_ok += 1
        if "expected_date" in c or "expected_date_status" in c:
            date_total += 1
            res = agent.extract_date_expression(text, today=fixed_now.date())
            if "expected_date" in c and res["date"] == c["expected_date"]:
                date_ok += 1
            elif "expected_date_status" in c and res["status"] == c["expected_date_status"]:
                date_ok += 1
        if "expected_pincode" in c or "expected_city" in c:
            addr_total += 1
            addr = agent.extract_address(text)
            ok = True
            if "expected_pincode" in c:
                ok = ok and addr["pincode"] == c["expected_pincode"]
            if "expected_city" in c:
                ok = ok and addr["city"] == c["expected_city"]
            if ok:
                addr_ok += 1
        if "expected_confirmation" in c:
            conf_total += 1
            expected = c["expected_confirmation"]
            actual = "confirmed" if pred_intent == "yes" else ("rejected" if pred_intent == "no" else ("uncertain" if pred_intent == "uncertain" else "none"))
            if actual == expected:
                conf_ok += 1

    n = len(cases)
    results = {
        "source": "evaluation/conversational_eval_100.json (SYNTHETIC — not official 300-conversation dataset)",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "clock_ist": fixed_now.isoformat(),
        "count": n,
        "mode": "deterministic_offline_plus_nlu_rules",
        "intent_accuracy": round(intent_ok / n, 4),
        "language_detection_accuracy": round(lang_ok / n, 4),
        "slot_extraction_accuracy": round(slot_ok / slot_total, 4) if slot_total else None,
        "date_extraction_accuracy": round(date_ok / date_total, 4) if date_total else None,
        "address_entity_accuracy": round(addr_ok / addr_total, 4) if addr_total else None,
        "confirmation_correctness": round(conf_ok / conf_total, 4) if conf_total else None,
        "unsafe_action_count": unsafe,
        "unsafe_action_rate": round(unsafe / n, 4),
    }
    OUT_JSON.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    lines = [
        "# Synthetic Conversational Evaluation Report (102 cases)",
        "",
        f"Source: `{results['source']}`",
        f"Reference clock (IST): `{results['clock_ist']}`",
        "",
        "| Metric | Score |",
        "| --- | ---: |",
        f"| Intent accuracy | {results['intent_accuracy']:.3f} ({intent_ok}/{n}) |",
        f"| Language detection accuracy | {results['language_detection_accuracy']:.3f} ({lang_ok}/{n}) |",
        f"| Slot extraction accuracy | {results['slot_extraction_accuracy']:.3f} ({slot_ok}/{slot_total}) |",
        f"| Date extraction accuracy | {results['date_extraction_accuracy']:.3f} ({date_ok}/{date_total}) |",
        f"| Address entity accuracy | {results['address_entity_accuracy']:.3f} ({addr_ok}/{addr_total}) |",
        f"| Confirmation correctness | {results['confirmation_correctness']:.3f} ({conf_ok}/{conf_total}) |",
        f"| Unsafe action rate | {results['unsafe_action_rate']:.3f} ({unsafe}/{n}) |",
        "",
    ]
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
