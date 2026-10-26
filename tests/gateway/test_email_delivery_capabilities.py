"""Batch-only chats must not turn commentary into permanent outbound messages."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from gateway.config import StreamingConfig
from gateway.run_turn_runner import TurnRunner
from gateway.turn_context import TurnContext


def test_batch_chat_disables_both_stream_deltas_and_interim_fallback():
    from plugins.platforms.email.adapter import EmailAdapter
    adapter = object.__new__(EmailAdapter)
    gateway = SimpleNamespace(
        config=SimpleNamespace(streaming=StreamingConfig(enabled=True)),
        _delivery_adapter_for=lambda source: adapter,
        _build_stream_consumer_config=Mock(),
    )
    ctx = TurnContext(
        source=SimpleNamespace(chat_id="email:thread"),
        interim_assistant_messages_enabled=True,
        resolve_display_setting=lambda *_: None,
        _run_still_current=lambda: True,
    )
    consumer, delta, interim, enabled = TurnRunner(gateway, ctx)._setup_stream_consumer("batch")
    assert consumer is None
    assert delta is None
    assert enabled is False
    gateway._build_stream_consumer_config.assert_not_called()
    # Even an accidental direct invocation cannot fall through to a status send.
    interim("Checking item one...")


def test_voice_retains_tts_and_interim_callbacks():
    speech = Mock()
    adapter = SimpleNamespace(
        SUPPORTS_MESSAGE_EDITING=False,
        supports_interim_messages=lambda chat_id: True,
    )
    gateway = SimpleNamespace(
        config=SimpleNamespace(streaming=StreamingConfig(enabled=False)),
        _delivery_adapter_for=lambda source: adapter,
        _build_stream_consumer_config=Mock(side_effect=ValueError("no text cursor")),
    )
    ctx = TurnContext(
        source=SimpleNamespace(chat_id="call"),
        interim_assistant_messages_enabled=True,
        resolve_display_setting=lambda *_: None,
        streaming_tts_consumer_holder=[speech],
        _run_still_current=lambda: True,
    )
    _, delta, interim, enabled = TurnRunner(gateway, ctx)._setup_stream_consumer("voice")
    assert enabled is True
    delta("Hello")
    interim("Checking")
    assert speech.on_delta.call_args_list[0].args == ("Hello",)
    assert any(call.args == ("Checking",) for call in speech.on_delta.call_args_list)


@pytest.mark.parametrize("progress,interim", [(False, False), (True, True), (False, True)])
def test_display_settings_honor_per_chat_capabilities(monkeypatch, progress, interim):
    monkeypatch.setattr("hermes_cli.venv_sync.prepare_launch", lambda *_: None)
    monkeypatch.setattr("pm.environments.activate_dependencies", lambda *_: None)
    from gateway import run
    from gateway.config import Platform
    from gateway.session import SessionSource

    monkeypatch.setattr(run, "_load_gateway_config", lambda: {
        "display": {"tool_progress": "all", "interim_assistant_messages": True, "thinking_progress": True},
    })
    adapter = SimpleNamespace(
        supports_progress_updates=lambda _: progress,
        supports_interim_messages=lambda _: interim,
    )
    runner = object.__new__(run.GatewayRunner)
    runner._resolve_turn_toolsets = lambda *_: ([], [])
    runner._delivery_adapter_for = lambda _: adapter
    display = runner._run_agent_display_settings(SessionSource(platform=Platform.LOCAL, chat_id="chat"))
    assert display.tool_progress_enabled is progress
    assert display._thinking_enabled is progress
    assert display.interim_assistant_messages_enabled is interim


@pytest.mark.asyncio
async def test_batch_chat_disables_long_running_email_before_sleep(monkeypatch):
    monkeypatch.setattr("hermes_cli.venv_sync.prepare_launch", lambda *_: None)
    monkeypatch.setattr("pm.environments.activate_dependencies", lambda *_: None)
    from gateway.run_turn import GatewayTurnMixin

    adapter = SimpleNamespace(supports_interim_messages=lambda _: False)
    runner = SimpleNamespace(_delivery_adapter_for=lambda _: adapter)
    display = SimpleNamespace(_display_surface_mode=lambda *_, **__: "raw")
    ctx = TurnContext(source=SimpleNamespace(chat_id="email:thread"))
    await GatewayTurnMixin._run_agent_notify_long_running(runner, display, ctx, [None])
