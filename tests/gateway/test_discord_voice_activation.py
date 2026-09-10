"""Unit tests for Discord VC voice activation phrase matching."""

from gateway.voice_activation import (
    VoiceActivationConfig,
    decide_voice_activation,
    match_voice_activation,
    normalize_voice_text,
)


def test_normalize_strips_accents_and_punct():
    assert normalize_voice_text("Okay, Vise — me ouve?") == "okay vise me ouve"


def test_match_exact_ok_vise():
    matched, agent, phrase = match_voice_activation("ok vise", ["ok vise"])
    assert matched is True
    assert agent == ""
    assert phrase == "ok vise"


def test_match_prefix_with_command():
    matched, agent, phrase = match_voice_activation(
        "ok vise, status do gateway",
        ["ok vise"],
    )
    assert matched is True
    assert "status do gateway" in agent.lower()
    assert phrase == "ok vise"


def test_match_okay_vise_variants():
    matched, agent, phrase = match_voice_activation(
        "Okay, Vise — me ouve?",
        ["ok vise", "okay vise"],
    )
    assert matched is True
    assert "me ouve" in agent.lower()
    assert phrase == "okay vise"


def test_reject_bare_vise():
    matched, agent, phrase = match_voice_activation("vise status", ["ok vise"])
    assert matched is False
    assert agent == "vise status"
    assert phrase is None


def test_reject_ok_device():
    matched, _, phrase = match_voice_activation("ok device", ["ok vise"])
    assert matched is False
    assert phrase is None


def test_reject_unrelated_pt_speech():
    text = "você não está me escutando"
    matched, agent, phrase = match_voice_activation(text, ["ok vise"])
    assert matched is False
    assert agent == text
    assert phrase is None


def test_match_all_caps_prefix():
    matched, agent, phrase = match_voice_activation(
        "OK VISE reinicia o bot",
        ["ok vise"],
    )
    assert matched is True
    assert "reinicia o bot" in agent.lower()
    assert phrase == "ok vise"


def test_prefer_longer_phrase():
    matched, agent, phrase = match_voice_activation(
        "okay vise status",
        ["ok", "okay vise", "ok vise"],
    )
    assert matched is True
    assert phrase == "okay vise"
    assert agent.lower() == "status"


def test_decide_disabled_passes_all():
    cfg = VoiceActivationConfig(enabled=False, phrases=["ok vise"])
    d = decide_voice_activation("qualquer coisa", cfg=cfg, sticky_active=False)
    assert d.accept is True
    assert d.agent_text == "qualquer coisa"
    assert d.reason == "disabled"


def test_decide_requires_phrase_when_not_sticky():
    cfg = VoiceActivationConfig(enabled=True, phrases=["ok vise"], sticky_seconds=45)
    d = decide_voice_activation(
        "você não está me escutando",
        cfg=cfg,
        sticky_active=False,
    )
    assert d.accept is False
    assert d.reason == "no_activation"


def test_decide_sticky_allows_followup():
    cfg = VoiceActivationConfig(enabled=True, phrases=["ok vise"])
    d = decide_voice_activation("e agora?", cfg=cfg, sticky_active=True)
    assert d.accept is True
    assert d.via_sticky is True
    assert d.agent_text == "e agora?"


def test_decide_phrase_only_becomes_ping_prompt():
    cfg = VoiceActivationConfig(enabled=True, phrases=["ok vise"])
    d = decide_voice_activation("ok vise", cfg=cfg, sticky_active=False)
    assert d.accept is True
    assert d.matched_phrase == "ok vise"
    assert "ouvindo" in d.agent_text.lower()


def test_config_from_env_overrides():
    cfg = VoiceActivationConfig.from_env_and_config(
        {"voice_activation": {"enabled": False, "phrases": ["ok vise"], "sticky_seconds": 10}},
        environ={
            "DISCORD_VOICE_ACTIVATION_ENABLED": "true",
            "DISCORD_VOICE_ACTIVATION_PHRASES": "ok vise, okay vise",
            "DISCORD_VOICE_ACTIVATION_STICKY_SECONDS": "30",
        },
    )
    assert cfg.enabled is True
    assert cfg.phrases == ["ok vise", "okay vise"]
    assert cfg.sticky_seconds == 30.0


def test_config_default_debug_key_matches_parser():
    from hermes_cli.config_defaults import DEFAULT_CONFIG

    raw = DEFAULT_CONFIG["discord"]["voice_activation"]
    cfg = VoiceActivationConfig.from_mapping(raw)

    assert "debug_echo_drops" in raw
    assert "echo_ignored" not in raw
    assert cfg.debug_echo_drops is False
