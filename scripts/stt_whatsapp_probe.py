#!/usr/bin/env python3
"""Private STT smoke probe. Run ONLY by the owner in the owning profile.

No audio/transcript copies, transcript output, credential arguments or profile switches.
This exercises adapter + pending session ingestion, NOT a live WhatsApp delivery/LLM turn.
"""
import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-profile", required=True)
    parser.add_argument("--tool", action="store_true", help="Also dispatch the enabled agent fallback tool (one additional STT request per file)")
    parser.add_argument("files", nargs="+")
    args = parser.parse_args()
    from hermes_constants import get_hermes_home
    home = get_hermes_home().resolve()
    if home.name != args.expected_profile:
        parser.error("Active HERMES_HOME does not match expected profile; run in its own context.")
    files = [Path(p).expanduser().resolve(strict=True) for p in args.files]
    # Nested profiles live below the default home; containment in home is insufficient.
    cache = home / "cache/audio"
    if cache.resolve() != cache or any(not p.is_relative_to(cache) or not p.is_file() for p in files):
        parser.error("Every file must be inside this profile's audio cache.")

    # Only our metadata records are emitted; provider HTTP debug/errors may contain
    # private response bodies. Do not enable root DEBUG for this probe.
    logging.basicConfig(level=logging.CRITICAL)
    log = logging.getLogger("stt_probe")
    log.setLevel(logging.INFO)
    from gateway.run import _profile_runtime_scope
    with _profile_runtime_scope(home):
        ok = asyncio.run(probe(files, args.tool, log))
    return 0 if ok else 1


async def probe(files, tool, log):
    from gateway.config import PlatformConfig
    from gateway.run_inbound import GatewayInboundMixin
    from plugins.platforms.whatsapp.adapter import WhatsAppAdapter
    from gateway.run import _event_media_is_stt_input

    adapter = WhatsAppAdapter(PlatformConfig(enabled=True, extra={
        "dm_policy": "allowlist", "allow_from": ["15555550100"],
    }))
    runner = object.__new__(GatewayInboundMixin)
    runner.config = SimpleNamespace(stt_enabled=True)
    registry = None
    if tool:
        from hermes_cli.plugins import discover_plugins
        from tools.registry import registry
        discover_plugins()
        if registry.get_entry("transcribe_audio") is None:
            log.info("transcribe_audio unavailable: enable audio-transcription in THIS profile first")
            return False
    ok = True
    for path in files:
        event = await adapter._build_message_event({
            "chatId": "15555550100@s.whatsapp.net", "senderId": "15555550100@s.whatsapp.net",
            "messageId": path.stem, "hasMedia": True, "mediaType": "audio",
            "mediaUrls": [str(path)], "mime": "audio/ogg", "body": "[audio received]",
        })
        if event is None or not _event_media_is_stt_input(event, 0):
            log.info("transcribe file=%s eligible=False", path.name)
            ok = False
            continue
        text, transcripts = await runner._transcribe_pending_audio_event_once(event)
        again, cached = await runner._transcribe_pending_audio_event_once(event)
        success = bool(transcripts and transcripts[0].strip())
        memo_ok = text == again and transcripts == cached
        log.info("transcribe file=%s success=%s chars=%d session_cache=%s", path.name, success,
                 sum(len(t) for t in transcripts), memo_ok)
        ok = ok and success and memo_ok
        if registry is not None:
            result = json.loads(await asyncio.to_thread(registry.dispatch, "transcribe_audio", {"path": str(path)}))
            log.info("agent_tool transcribe file=%s success=%s chars=%d", path.name,
                     result.get("success", False), len(result.get("transcript") or ""))
            ok = ok and bool(result.get("success"))
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
