# Dellivery NDR Rescue — Discovery Note

## Users and workflow
- **Customer:** COD or prepaid recipient whose first delivery attempt failed; needs a low-friction way to clarify delivery availability, address, or intent in their preferred language.
- **Delivery operations agent:** monitors NDRs, contacts recipients, negotiates a reattempt or corrected address, and updates the transport management system (TMS).
- **Brand operations lead:** wants fewer returns-to-origin (RTOs), reliable audit trails, and visibility into rescue performance.

Today, an NDR reaches operations after a failed attempt. An agent manually reviews the reason, calls the customer, records a new slot or corrected address, then updates the TMS. This is slow, inconsistent across languages, and difficult to measure.

## Pilot scope
- Ingest/open NDR events from the TMS; start a customer conversation for an AWB.
- Support English, Hindi, Hinglish and Tamil; handle unreachable, address issue, not ordered/refused, and customer opt-out.
- Collect a date + delivery slot, corrected address + pincode + landmark, prepaid preference, or refusal.
- Confirm only actions accepted by the TMS; preserve a per-shipment event timeline.
- Provide an operations view with conversation status, metrics, and human takeover.

## Non-scope
- Production WhatsApp Business API approval and template management.
- Refunds, discounts, payment collection, carrier dispatch, or promises about delivery guarantees.
- Autonomous resolution of ambiguous or high-risk address changes without customer confirmation and pincode serviceability validation.
- Voice calling and multi-brand policy administration in the first pilot.

## Success metrics
- **RTO rate:** RTO-confirmed shipments / all NDR shipments, segmented by reason, language, brand and cohort.
- **Re-attempt success:** successfully delivered reattempts / reattempts scheduled.
- **Rescue rate:** NDR shipments that reach a valid non-RTO resolution / NDR shipments contacted.
- **Contact rate:** customers who respond / customers messaged.
- **Time to resolve:** time from NDR creation to confirmed outcome.
- Track opt-out, complaint, incorrect-writeback, duplicate-write and human-escalation rates as guardrails.

## Risks and mitigations
- **Lost TMS write response:** use a stable Idempotency-Key for every retry; reconcile state before creating a new logical action.
- **Rate limit / transient errors:** enforce a shared request budget, respect Retry-After, exponential backoff with jitter, and bounded retries.
- **Incorrect date or address:** validate date window, Sunday restriction, six-digit pincode and serviceability; ask for clarification rather than guess.
- **Language / intent ambiguity:** maintain explicit state, ask a short clarification, and escalate low-confidence or abusive conversations.
- **PII exposure:** mask phone, email and pincode in model prompts and logs; restrict access to raw conversation data and set retention policy.
- **Customer harm:** STOP immediately opts out; no refund/discount promises; refusal closes politely; human takeover pauses automation.

## Pilot rollout
Start with a small, monitored cohort and compare against a holdout or historical baseline. Review rescue rate and reattempt delivery success daily; pause automation on elevated wrong-action, complaint, or duplicate-write rates.
