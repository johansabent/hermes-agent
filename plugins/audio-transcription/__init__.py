"""Opt-in agent recovery for audio the automatic gateway STT did not transcribe."""
import json
import logging
from pathlib import Path

from hermes_constants import get_hermes_home

logger = logging.getLogger(__name__)


def _available():
    from tools.transcription_tools import is_stt_enabled
    return is_stt_enabled()


def _transcribe(args, **kwargs):
    from tools.transcription_tools import transcribe_audio

    if not _available():
        return json.dumps({"success": False, "error": "STT is disabled for this profile."})
    try:
        path = Path(args.get("path", "")).expanduser().resolve(strict=True)
        home = get_hermes_home().resolve()
        # Keep the authorization root fixed: default-home descendants include other profiles.
        cache = home / "cache" / "audio"
        if cache.resolve() != cache or not path.is_relative_to(cache) or not path.is_file():
            raise ValueError("outside audio cache")
    except (OSError, RuntimeError, TypeError, ValueError):
        return json.dumps({"success": False, "error": "Use an existing file in this profile's cache/audio directory."})
    # Use the same dispatcher and scoped key resolver as gateway STT. No subprocess,
    # profile switch, URL download, provider override or alternate cloud fallback.
    try:
        result = transcribe_audio(str(path), source="agent_tool")
    except Exception:
        # Provider exceptions may include request headers or credentials.
        result = {"success": False}
    transcript = result.get("transcript")
    transcript = transcript if isinstance(transcript, str) else ""
    success = bool(result.get("success") and transcript.strip())
    logger.info("Agent transcribe file=%s success=%s chars=%d", path.name, success, len(transcript))
    if not success:
        return json.dumps({"success": False, "error": "No transcript returned by the configured STT provider. Do not guess the audio contents."})
    return json.dumps({"success": True, "transcript": transcript, "provider": result.get("provider")}, ensure_ascii=False)


def register(ctx):
    ctx.register_tool(
        name="transcribe_audio", toolset="audio_transcription",
        description="Transcribe cached speech using this profile's configured STT provider.",
        schema={
            "name": "transcribe_audio",
            "description": "Transcribe a local audio file from this profile's cache/audio directory. Use to retry when automatic voice transcription is missing or failed. Uses only the current profile's configured STT provider and credentials; never send the audio to another profile. Returns transcript text. No URLs or provider overrides.",
            "parameters": {"type": "object", "properties": {
                "path": {"type": "string", "description": "Absolute path to an existing audio file in this profile's cache/audio."},
            }, "required": ["path"], "additionalProperties": False},
        },
        handler=_transcribe, check_fn=_available,
    )
