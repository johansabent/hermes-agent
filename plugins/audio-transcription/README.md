# Audio transcription recovery (opt-in)

This plugin exposes `transcribe_audio(path)` in the `audio_transcription` toolset.
It retries an audio file already in the **calling profile's** `cache/audio` using
the existing configured STT dispatcher. It does not choose another provider,
spawn a process, accept URLs, transfer audio to another profile, or take a key
argument. STT's existing configured cloud provider may receive the audio, just
as it does for automatic voice ingestion. `stt.enabled: false` is respected.

Canonical paths must remain in the owning home and its audio cache. Foreign
profile paths and symlink escapes (including a foreign cache root) are rejected.
Errors returned to the agent do not include raw provider exception text.
Successful transcripts are returned to the calling session, not written to logs.
Use local terminal/cache paths; remote container aliases are not translated by
this plugin.

## Enable after review/apply, in the owning profile

```
hermes plugins enable audio-transcription
```

Use `hermes tools` to enable `audio_transcription` for the intended surface if its
toolset selection excludes plugin tools. Start a **new session** so its tool
surface is built once; do not mutate an existing session's cached prompt. The
agent can then discover/call `transcribe_audio` with the cached audio path when
automatic STT did not supply text. No key values need to be passed or printed.

## WhatsApp ingestion change accompanying this plugin

Native WhatsApp `audio` (non-PTT/forwarded) now has voice semantics, like `ptt`.
`[audio received]` and `[ptt received]` bridge placeholders are cleared only when
media is attached. Documents keep document semantics; Telegram and the global
AUDIO/DOCUMENT auto-STT exclusion remain unchanged.

For WhatsApp voice only, a failed transcription with an existing local file is
retried once with the same configured dispatcher before the existing local
fallback. Successful clips (including silence) are not retried. Pending-event
memoization prevents drain/interrupt paths from repeating successful STT.

## Owner-run private evidence

Run `scripts/stt_whatsapp_probe.py --help` from the reviewed checkout. In the
owning profile's existing environment, invoke its Python with:

```
python scripts/stt_whatsapp_probe.py --expected-profile PROFILE /absolute/own/cache/audio/long.ogg /absolute/own/cache/audio/control.ogg
```

The probe refuses a mismatched active home. It uses the official runtime scope,
constructs a WhatsApp non-PTT event, runs the real pending-STT path, and checks
cached replay. Output contains only metadata, never transcript text. Add `--tool`
after enabling the plugin to also exercise agent-tool dispatch (one additional
STT request per file). No gateway connect, sends, restart, or config edits occur
in the probe. It is **not** a live WhatsApp delivery or LLM-session acceptance test.
After an approved apply/restart, separately test a fresh WhatsApp session with
both audio forms and verify transcription plus fallback tool discovery/call.

Rollback: disable `audio-transcription` in the owning profile and, in the next
approved maintenance window, revert the reviewed adapter/transcription changes.
No credentials or provider settings need to change.
