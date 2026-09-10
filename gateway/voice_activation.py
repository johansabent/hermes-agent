"""Discord VC speech activation gate (phrase + sticky window helpers).

Used by the gateway voice-channel path so the bot only treats speech as an
agent turn after a configured activation phrase (e.g. "ok vise"), with an
optional sticky listen window for natural follow-ups.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def normalize_voice_text(text: str) -> str:
    """Casefold, strip accents/punct, collapse whitespace."""
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.casefold()
    s = _PUNCT.sub(" ", s)
    s = _WS.sub(" ", s).strip()
    return s


def _tokenize_light(text: str) -> List[str]:
    """Tokenize original text after light normalization (keep order for stripping)."""
    s = (text or "").strip()
    s = _PUNCT.sub(" ", s)
    s = _WS.sub(" ", s).strip()
    return s.split() if s else []


def _strip_prefix_tokens(raw: str, n_tokens: int) -> str:
    """Drop the first n light-tokens from raw, preserving the remainder text-ish."""
    if n_tokens <= 0:
        return (raw or "").strip()
    tokens = _tokenize_light(raw)
    if n_tokens >= len(tokens):
        return ""
    return " ".join(tokens[n_tokens:]).strip()


def match_voice_activation(
    transcript: str,
    phrases: Iterable[str],
) -> Tuple[bool, str, Optional[str]]:
    """Return ``(matched, agent_text, matched_phrase_or_None)``.

    Match only as a *prefix* of the normalized transcript (word-boundary safe
    via whole-phrase equality or ``phrase + " "`` prefix). Bare mid-sentence
    hits do not count.
    """
    raw = (transcript or "").strip()
    if not raw:
        return False, raw, None

    norm_t = normalize_voice_text(raw)
    if not norm_t:
        return False, raw, None

    ordered = sorted(
        {normalize_voice_text(p) for p in phrases if p and str(p).strip()},
        key=len,
        reverse=True,
    )
    for phrase in ordered:
        if not phrase:
            continue
        if norm_t == phrase:
            return True, "", phrase
        if norm_t.startswith(phrase + " "):
            remainder = _strip_prefix_tokens(raw, n_tokens=len(phrase.split()))
            return True, remainder, phrase
    return False, raw, None


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_phrase_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",")]
        return [p for p in parts if p]
    if isinstance(value, (list, tuple, set)):
        out: List[str] = []
        for item in value:
            s = str(item).strip()
            if s:
                out.append(s)
        return out
    s = str(value).strip()
    return [s] if s else []


@dataclass
class VoiceActivationConfig:
    enabled: bool = False
    phrases: List[str] = field(default_factory=lambda: ["ok vise", "okay vise"])
    sticky_seconds: float = 45.0
    debug_echo_drops: bool = False

    @classmethod
    def from_mapping(cls, data: Optional[Dict[str, Any]]) -> "VoiceActivationConfig":
        data = data or {}
        phrases = _as_phrase_list(data.get("phrases"))
        if not phrases:
            phrases = ["ok vise", "okay vise"]
        return cls(
            enabled=_as_bool(data.get("enabled"), False),
            phrases=phrases,
            sticky_seconds=max(0.0, _as_float(data.get("sticky_seconds"), 45.0)),
            debug_echo_drops=_as_bool(data.get("debug_echo_drops"), False),
        )

    @classmethod
    def from_env_and_config(
        cls,
        discord_cfg: Optional[Dict[str, Any]] = None,
        environ: Optional[Dict[str, str]] = None,
    ) -> "VoiceActivationConfig":
        """Merge ``discord.voice_activation`` with optional env overrides."""
        env = environ if environ is not None else os.environ
        discord_cfg = discord_cfg or {}
        raw = discord_cfg.get("voice_activation")
        if not isinstance(raw, dict):
            raw = {}
        cfg = cls.from_mapping(raw)

        if "DISCORD_VOICE_ACTIVATION_ENABLED" in env:
            cfg.enabled = _as_bool(env.get("DISCORD_VOICE_ACTIVATION_ENABLED"), cfg.enabled)
        if env.get("DISCORD_VOICE_ACTIVATION_PHRASES"):
            cfg.phrases = _as_phrase_list(env.get("DISCORD_VOICE_ACTIVATION_PHRASES")) or cfg.phrases
        if "DISCORD_VOICE_ACTIVATION_STICKY_SECONDS" in env:
            cfg.sticky_seconds = max(
                0.0,
                _as_float(env.get("DISCORD_VOICE_ACTIVATION_STICKY_SECONDS"), cfg.sticky_seconds),
            )
        if "DISCORD_VOICE_ACTIVATION_DEBUG_ECHO_DROPS" in env:
            cfg.debug_echo_drops = _as_bool(
                env.get("DISCORD_VOICE_ACTIVATION_DEBUG_ECHO_DROPS"),
                cfg.debug_echo_drops,
            )
        return cfg


@dataclass
class VoiceActivationDecision:
    accept: bool
    display_text: str
    agent_text: str
    matched_phrase: Optional[str] = None
    via_sticky: bool = False
    reason: str = ""


def decide_voice_activation(
    transcript: str,
    *,
    cfg: VoiceActivationConfig,
    sticky_active: bool,
    empty_phrase_prompt: str = "Estou te ouvindo. Pode falar.",
) -> VoiceActivationDecision:
    """Decide whether a VC transcript should become an agent turn."""
    raw = (transcript or "").strip()
    if not cfg.enabled:
        return VoiceActivationDecision(
            accept=True,
            display_text=raw,
            agent_text=raw,
            reason="disabled",
        )
    if not raw:
        return VoiceActivationDecision(
            accept=False,
            display_text=raw,
            agent_text=raw,
            reason="empty",
        )

    matched, remainder, phrase = match_voice_activation(raw, cfg.phrases)
    if matched:
        agent_text = remainder.strip() if remainder and remainder.strip() else empty_phrase_prompt
        return VoiceActivationDecision(
            accept=True,
            display_text=raw,
            agent_text=agent_text,
            matched_phrase=phrase,
            via_sticky=False,
            reason="phrase",
        )
    if sticky_active:
        return VoiceActivationDecision(
            accept=True,
            display_text=raw,
            agent_text=raw,
            via_sticky=True,
            reason="sticky",
        )
    return VoiceActivationDecision(
        accept=False,
        display_text=raw,
        agent_text=raw,
        reason="no_activation",
    )
