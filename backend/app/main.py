"""Dellivery NDR Rescue API."""
import json
import logging
import uuid
from fastapi import FastAPI, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.config import EVAL_ENABLED
from app.db import store
from app.integrations.tms import TMSClient
from app.agents.agent import start_message, response, detect_language, mask_pii

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dellivery")
app = FastAPI(title="Dellivery NDR Rescue", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.on_event("startup")
def startup(): store.init_db()

class StartRequest(BaseModel):
    awb: str = Field(min_length=3, max_length=100)
    tms_api_key: str = Field(min_length=5)

class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)

class TakeoverRequest(BaseModel):
    enabled: bool = True


def extract_event(data, awb):
    if isinstance(data, list): items = data
    elif isinstance(data, dict):
        items = data.get("items", data.get("ndr_events", data.get("data", [])))
        if isinstance(items, dict): items = [items]
        if not items and (data.get("awb") or data.get("tracking_number")): items = [data]
    else: items = []
    for item in items or []:
        if str(item.get("awb", item.get("tracking_number", ""))) == awb:
            return item
    return items[0] if len(items or []) == 1 else None

async def execute_action(conv, action):
    awb, key = conv["awb"], conv["tms_api_key"]
    client = TMSClient(key)
    payload = action["payload"]
    name = action["__action"]
    idem = f"ndr-rescue:{awb}:{name}:{uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(payload,sort_keys=True))}"
    if name == "address":
        serviceability = await client.request("GET", f"/v1/pincodes/{payload['pincode']}")
        # Sandbox response schema may expose serviceable as bool or status text.
        serviceable = serviceability.get("serviceable", serviceability.get("is_serviceable")) if isinstance(serviceability, dict) else None
        if serviceable is False or (isinstance(serviceability, dict) and str(serviceability.get("status", "")).lower() in ("unserviceable", "not_serviceable")):
            raise ValueError("Pincode is not serviceable")
    result = await client.write(awb, name, payload, idem)
    store.update_conversation(conv["id"], state="resolved", outcome_json=json.dumps({"type":name, **payload}))
    event_name = "rto_confirmed" if name == "rto" else ("address_updated" if name == "address" else ("payment_mode_updated" if name == "payment-mode" else "reattempt_scheduled"))
    store.add_timeline(awb, event_name, {"result": result, "outcome": payload})
    return "Thank you. Your request has been confirmed and the delivery system has been updated."

async def process_message(cid, text):
    conv = store.get_conversation(cid)
    if not conv: raise HTTPException(404, "Conversation not found")
    if conv["human_takeover"]: return ["A Dellivery support teammate is handling your conversation. Please wait for their reply."]
    store.add_message(cid, "customer", text)
    # Logs contain only masked text; raw content is persisted only as operational conversation history.
    log.info("customer_message conversation=%s text=%s", cid, mask_pii(text))
    replies = response(cid, text)
    safe_replies = []
    for reply in replies:
        if isinstance(reply, dict) and reply.get("__action"):
            conv = store.get_conversation(cid)
            try: reply = await execute_action(conv, reply)
            except Exception as exc:
                log.exception("TMS action failed for conversation=%s", cid)
                reply = "I couldn't confirm that update yet. Your request has not been confirmed. A support teammate can help you."
                store.update_conversation(cid, state="needs_human")
                store.add_timeline(conv["awb"], "writeback_failed", {"action": "reattempt", "error_type": type(exc).__name__})
        store.add_message(cid, "agent", str(reply))
        safe_replies.append({"text": str(reply)})
    store.add_timeline(conv["awb"], "message_exchanged", {"conversation_id": cid, "customer_text_masked": mask_pii(text), "reply_count": len(safe_replies)})
    return safe_replies

@app.get("/health")
def health(): return {"status": "ok"}

@app.post("/api/eval/conversations")
async def eval_start(body: StartRequest):
    if not EVAL_ENABLED: raise HTTPException(404, "Evaluation hooks are disabled")
    client = TMSClient(body.tms_api_key)
    try: data = await client.get_ndr(body.awb)
    except Exception as exc: raise HTTPException(502, f"TMS read failed: {type(exc).__name__}")
    event = extract_event(data, body.awb)
    if not event: raise HTTPException(404, "No NDR event found for this AWB")
    cid = str(uuid.uuid4())
    customer = event.get("customer") or {} # Customer information is nested in the actual TMS NDR response.
    raw_lang = str(customer.get("preferred_language", "en")).lower() # Read the customer's preferred language from the correct field.
    lang_aliases = {"hindi":"hi", "hi":"hi", "tamil":"ta", "ta":"ta", "hinglish":"hinglish", "english":"en", "en":"en"}
    lang = lang_aliases.get(raw_lang, detect_language(raw_lang))
    reason = str(event.get("reason_code", event.get("reason", "unknown")))
    store.create_conversation(cid, body.awb, body.tms_api_key, lang, reason)
    greeting = start_message(event, lang)
    store.add_message(cid, "agent", greeting)
    store.add_timeline(body.awb, "conversation_started", {"conversation_id": cid, "reason": reason, "language": lang})
    return {"conversation_id": cid, "messages": [{"text": greeting}]}

@app.post("/api/eval/conversations/{conversation_id}/messages")
async def eval_message(conversation_id: str, body: MessageRequest):
    if not EVAL_ENABLED: raise HTTPException(404, "Evaluation hooks are disabled")
    return {"messages": await process_message(conversation_id, body.text)}

@app.post("/api/conversations/{conversation_id}/messages")
async def chat_message(conversation_id: str, body: MessageRequest):
    return {"messages": await process_message(conversation_id, body.text)}

@app.post("/api/conversations/{conversation_id}/takeover")
def takeover(conversation_id: str, body: TakeoverRequest):
    conv = store.get_conversation(conversation_id)
    if not conv: raise HTTPException(404, "Conversation not found")
    store.update_conversation(conversation_id, human_takeover=int(body.enabled))
    store.add_timeline(conv["awb"], "human_takeover_changed", {"enabled": body.enabled})
    return {"ok": True, "human_takeover": body.enabled}

@app.get("/api/conversations")
def conversations():
    rows = store.list_conversations()
    for row in rows:
        row.pop("tms_api_key", None)
        row["outcome"] = json.loads(row.pop("outcome_json") or "null")
    return rows

@app.get("/api/conversations/{conversation_id}")
def conversation_detail(conversation_id: str):
    conv = store.get_conversation(conversation_id)
    if not conv: raise HTTPException(404, "Conversation not found")
    conv.pop("tms_api_key", None)
    conv["messages"] = store.get_messages(conversation_id)
    conv["timeline"] = store.get_timeline(conv["awb"])
    conv["outcome"] = json.loads(conv.pop("outcome_json") or "null")
    return conv

@app.post("/api/reminders/run")
def run_reminders():
    # Intended to be invoked periodically by a scheduler. Exactly one reminder per conversation.
    from datetime import datetime, timezone, timedelta
    rows = store.list_conversations()
    sent = 0
    for row in rows:
        if row["reminder_sent"] or row["opted_out"] or row["human_takeover"] or row["state"] not in ("started", "awaiting_slot", "awaiting_address"):
            continue
        try: created = datetime.fromisoformat(row["created_at"])
        except Exception: continue
        if created.tzinfo is None: created = created.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - created < timedelta(hours=24): continue
        from app.agents.agent import TRANSLATIONS
        lang = row["language"] if row["language"] in TRANSLATIONS else "en"
        reminder = "Just checking in: would you still like help arranging your delivery? Reply STOP to opt out."
        store.add_message(row["id"], "agent", reminder)
        store.update_conversation(row["id"], reminder_sent=1)
        store.add_timeline(row["awb"], "reminder_sent", {"conversation_id": row["id"]})
        sent += 1
    return {"reminders_sent": sent}

@app.get("/api/metrics")
def metrics():
    from datetime import datetime
    rows = store.list_conversations()
    total = len(rows)
    resolved_rows = [r for r in rows if r["state"] == "resolved"]
    resolved = len(resolved_rows)
    contacted = sum(1 for r in rows if r["state"] not in ("started",))
    durations = []
    for row in resolved_rows:
        try: durations.append((datetime.fromisoformat(row["updated_at"]) - datetime.fromisoformat(row["created_at"])).total_seconds())
        except Exception: pass
    return {"contacted": contacted, "resolved": resolved, "rescued_percent": round(100*resolved/total, 1) if total else 0,
            "average_time_to_resolve_seconds": round(sum(durations)/len(durations), 1) if durations else None, "total": total}

@app.get("/api/shipments/{awb}/timeline")
def shipment_timeline(awb: str): return {"awb": awb, "events": store.get_timeline(awb)}
