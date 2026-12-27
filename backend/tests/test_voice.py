import asyncio

import pytest

from app import main
from app.db import store
from app.integrations.voice import MockVoiceProvider


def setup_voice_db(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "voice.db")
    monkeypatch.setattr(main, "VOICE_PROVIDER", "mock")
    monkeypatch.setattr(main, "is_within_calling_window", lambda: True)
    store.init_db()
    store.create_conversation("voice-conv", "AWB123", "en", "unreachable")


def test_mock_provider_is_explicit_and_does_not_call_phone():
    provider = MockVoiceProvider()
    call = provider.initiate_outbound("session", "en")
    assert call["status"] == "simulated_connected"
    assert provider.synthesize("Hello", "en")["audio_available"] is False
    assert provider.transcribe("yes", 0.5)["confidence"] == 0.5


def test_voice_session_cannot_be_retried(monkeypatch, tmp_path):
    setup_voice_db(monkeypatch, tmp_path)
    result = main.voice_start(main.VoiceStartRequest(conversation_id="voice-conv"))
    assert result["status"] == "simulated_connected"
    assert "no call was placed" in result["message"]
    with pytest.raises(main.HTTPException) as error:
        main.voice_start(main.VoiceStartRequest(conversation_id="voice-conv"))
    assert error.value.status_code == 409


def test_low_confidence_voice_transcript_hands_off_without_action(monkeypatch, tmp_path):
    setup_voice_db(monkeypatch, tmp_path)
    result = main.voice_start(main.VoiceStartRequest(conversation_id="voice-conv"))
    reply = asyncio.run(main.voice_transcript(result["session_id"], main.VoiceTranscriptRequest(text="yes", confidence=0.2)))
    conversation = store.get_conversation("voice-conv")
    session = store.list_voice_sessions()[0]
    assert reply["status"] == "needs_human"
    assert conversation["human_takeover"] == 1
    assert session["outcome"] == "low_confidence"

