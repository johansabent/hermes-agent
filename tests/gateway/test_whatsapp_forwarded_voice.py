"""Non-PTT WhatsApp audio must enter the voice pipeline, not file ingestion."""
from unittest.mock import patch

import pytest

from gateway.config import PlatformConfig
from gateway.platforms.base import MessageType
from plugins.platforms.whatsapp.adapter import WhatsAppAdapter


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["audio", "ptt"])
async def test_bridge_audio_enters_stt_without_placeholder(tmp_path, kind):
    from gateway.run import _event_media_is_stt_input

    from hermes_constants import get_hermes_home
    audio = get_hermes_home() / "cache/audio/voice.ogg"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fixture")
    adapter = WhatsAppAdapter(PlatformConfig(enabled=True, extra={"dm_policy": "open"}))
    with patch.object(adapter, "_should_process_message", return_value=True):
        event = await adapter._build_message_event({
            "chatId": "fixture@s.whatsapp.net", "senderId": "fixture",
            "messageId": "voice", "hasMedia": True, "mediaType": kind,
            "mediaUrls": [str(audio)], "mime": "audio/ogg",
            "body": f"[{kind} received]",
        })
    assert event is not None
    assert event.message_type == MessageType.VOICE
    assert event.text == ""
    assert event.media_urls == [str(audio)]
    assert _event_media_is_stt_input(event, 0)


@pytest.mark.asyncio
async def test_whatsapp_retries_available_clip_once_before_local_fallback(tmp_path):
    from types import SimpleNamespace
    from gateway.config import Platform
    from gateway.run_inbound import GatewayInboundMixin

    runner = object.__new__(GatewayInboundMixin)
    runner.config = SimpleNamespace(stt_enabled=True)
    runner._should_echo_stt_transcripts = lambda: False
    path = tmp_path / "clip.ogg"
    path.write_bytes(b"fixture")
    source = SimpleNamespace(platform=Platform.WHATSAPP)
    with patch("tools.transcription_tools.transcribe_audio", side_effect=[
        {"success": False, "error": "temporarily unavailable"},
        {"success": True, "transcript": "recovered words"},
    ]) as provider, patch("tools.transcription_tools.transcribe_audio_local_fallback") as local:
        text = await runner._enrich_inbound_voice(None, source, "", [str(path)])
    assert text == '"recovered words"'
    assert provider.call_count == 2
    local.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("platform,exists,expected", [("whatsapp", True, 2), ("whatsapp", False, 1), ("telegram", True, 1)])
async def test_retry_is_bounded_and_whatsapp_only(tmp_path, platform, exists, expected):
    from types import SimpleNamespace
    from gateway.config import Platform
    from gateway.run_inbound import GatewayInboundMixin

    runner = object.__new__(GatewayInboundMixin)
    runner.config = SimpleNamespace(stt_enabled=True)
    runner._should_echo_stt_transcripts = lambda: False
    path = tmp_path / "clip.ogg"
    if exists:
        path.write_bytes(b"fixture")
    with patch(
        "tools.transcription_tools.transcribe_audio_local_fallback", return_value={"success": False}
    ) as local, patch("tools.transcription_tools.transcribe_audio", return_value={"success": False}) as provider:
        text = await runner._enrich_inbound_voice(None, SimpleNamespace(platform=Platform(platform)), "caption", [str(path)])
    assert "could not be transcribed" in text
    assert provider.call_count == expected
    local.assert_called_once()


@pytest.mark.asyncio
async def test_private_probe_exercises_pending_session_cache_without_outputting_words(caplog):
    import logging
    from hermes_constants import get_hermes_home
    from scripts.stt_whatsapp_probe import probe

    path = get_hermes_home() / "cache/audio/probe.ogg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fixture")
    with caplog.at_level(logging.INFO), patch("tools.transcription_tools.transcribe_audio", return_value={
        "success": True, "transcript": "private fixture words",
    }) as provider:
        assert await probe([path], False, logging.getLogger("probe_test"))
    provider.assert_called_once()
    assert "session_cache=True" in caplog.text
    assert "private fixture words" not in caplog.text


def test_document_is_not_promoted_to_voice():
    assert WhatsAppAdapter._classify_bridge_message({
        "hasMedia": True, "mediaType": "document", "mime": "audio/ogg",
    }) == MessageType.DOCUMENT
