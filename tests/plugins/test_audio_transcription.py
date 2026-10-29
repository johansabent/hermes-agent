"""Agent fallback uses the configured STT in the calling profile, never another home."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from hermes_constants import get_hermes_home


@pytest.fixture
def loaded_plugin(monkeypatch):
    from hermes_cli import plugins
    from tools.registry import registry

    home = get_hermes_home()
    (home / "config.yaml").write_text("plugins:\n  enabled: [audio-transcription]\n")
    monkeypatch.setattr(plugins, "_plugin_manager", plugins.PluginManager())
    plugins.discover_plugins()
    assert registry.get_entry("transcribe_audio") is not None
    return registry


def test_registered_fallback_dispatches_with_profile_scope(loaded_plugin):
    from agent.secret_scope import get_secret, set_secret_scope, reset_secret_scope

    from model_tools import get_tool_definitions
    definitions = get_tool_definitions(enabled_toolsets=["audio_transcription"], quiet_mode=True, skip_tool_search_assembly=True)
    assert any(d["function"]["name"] == "transcribe_audio" for d in definitions)
    home = get_hermes_home()
    audio = home / "cache/audio/fixture.ogg"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"fixture")
    token = set_secret_scope({"OPENAI_API_KEY": "fixture-only"}, profile_home=str(home))
    def transcribe(path, model=None, source=None):
        assert get_secret("OPENAI_API_KEY") == "fixture-only"
        assert Path(path) == audio
        assert source == "agent_tool"
        return {"success": True, "transcript": "fixture words", "provider": "openai"}
    try:
        with patch("tools.transcription_tools.transcribe_audio", side_effect=transcribe):
            result = json.loads(loaded_plugin.dispatch("transcribe_audio", {"path": str(audio)}))
        assert result["transcript"] == "fixture words"
    finally:
        reset_secret_scope(token)


@pytest.mark.parametrize("escape", ["other_profile", "symlink", "missing", "url"])
def test_fallback_refuses_paths_outside_own_audio_cache(loaded_plugin, tmp_path, escape):
    home = get_hermes_home()
    foreign = tmp_path / "other/cache/audio/private.ogg"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"private fixture")
    own = home / "cache/audio"
    own.mkdir(parents=True)
    link = own / "escape.ogg"
    link.symlink_to(foreign)
    path = {"other_profile": str(foreign), "symlink": str(link),
            "missing": str(own / "missing.ogg"), "url": "https://example.invalid/voice.ogg"}[escape]
    with patch("tools.transcription_tools.transcribe_audio") as provider:
        result = json.loads(loaded_plugin.dispatch("transcribe_audio", {"path": path}))
    assert result["success"] is False
    provider.assert_not_called()


def test_fallback_refuses_symlinked_cache_root(loaded_plugin, tmp_path):
    home = get_hermes_home()
    foreign = tmp_path / "foreign_audio"
    foreign.mkdir()
    audio = foreign / "private.ogg"
    audio.write_bytes(b"fixture")
    (home / "cache").mkdir()
    (home / "cache/audio").symlink_to(foreign, target_is_directory=True)
    with patch("tools.transcription_tools.transcribe_audio") as provider:
        result = json.loads(loaded_plugin.dispatch("transcribe_audio", {"path": str(audio)}))
    assert result["success"] is False
    provider.assert_not_called()


@pytest.mark.parametrize("link_root", ["cache", "audio"])
@pytest.mark.parametrize("path_kind", ["canonical", "alias"])
def test_fallback_refuses_cache_redirect_into_nested_profile(loaded_plugin, link_root, path_kind):
    home = get_hermes_home()
    foreign = home / "profiles/other/cache/audio/private.ogg"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"private fixture")
    if link_root == "cache":
        (home / "cache").symlink_to(foreign.parent.parent, target_is_directory=True)
    else:
        (home / "cache").mkdir()
        (home / "cache/audio").symlink_to(foreign.parent, target_is_directory=True)
    path = foreign if path_kind == "canonical" else home / "cache/audio/private.ogg"
    with patch("tools.transcription_tools.transcribe_audio") as provider:
        result = json.loads(loaded_plugin.dispatch("transcribe_audio", {"path": str(path)}))
    provider.assert_not_called()
    assert result["success"] is False


def test_dispatch_honors_stt_disabled(loaded_plugin):
    with patch("tools.transcription_tools.is_stt_enabled", return_value=False), patch("tools.transcription_tools.transcribe_audio") as provider:
        result = json.loads(loaded_plugin.dispatch("transcribe_audio", {"path": "unused"}))
    assert result["success"] is False
    provider.assert_not_called()
