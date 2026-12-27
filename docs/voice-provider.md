# Voice provider integration guide

The backend voice adapter lives in `backend/app/integrations/voice.py`. Conversation policy and TMS action confirmation remain in the existing agent; providers should only initiate calls, return transcripts with confidence, and synthesize approved agent text.

## Current mock

Set `VOICE_PROVIDER=mock` (the default). The mock records a simulated connected session, accepts operator-supplied transcript text and confidence, and returns a text preview instead of audio. It never dials or stores a phone number. Low-confidence transcripts hand the conversation to a human and do not enter the agent action flow. One voice attempt is permitted per conversation.

## Adding a real provider

Implement the `VoiceProvider` operations for outbound initiation, speech transcription and text synthesis, then select that adapter through `get_voice_provider`. Keep provider credentials in backend-only environment variables. Add signed webhook verification, call-state reconciliation, retry/idempotency rules and provider-specific timeout handling before enabling calls. The current project has no configured telephony account, customer consent workflow, secure phone-number source, audio upload endpoint or real provider integration. Do not mark a mock session as a live call.

Any production adapter must pass transcripts into the existing conversation state machine. It must not invoke a TMS write itself: the agent's explicit YES confirmation and TMS success handling remain authoritative.
