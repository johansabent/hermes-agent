"""A2A approval uses operator controls, never the peer's final-reply lane."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gateway.config import Platform
from gateway.run_turn_runner import TurnRunner
from tools.approval import list_gateway_approvals, resolve_gateway_approval
from tools.approval_gateway_wait import _await_gateway_decision


class OperatorAdapter:
    def __init__(self):
        self.config = SimpleNamespace(home_channel=SimpleNamespace(chat_id='102272550'))
        self.sent = asyncio.Event()
        self.calls = []

    async def send_exec_approval(self, **kwargs):
        self.calls.append(kwargs)
        self.sent.set()
        return SimpleNamespace(success=True, message_id='receipt-1')


@pytest.mark.asyncio
@pytest.mark.parametrize('choice', ['once', 'deny'])
async def test_a2a_prompt_reaches_operator_and_keeps_origin(monkeypatch, choice, caplog):
    caplog.set_level('INFO')
    operator = OperatorAdapter()
    origin = SimpleNamespace(pause_typing_for_chat=lambda chat: None, send=AsyncMock())
    runner = SimpleNamespace(_authorization_adapter=lambda platform, profile: operator)
    ctx = SimpleNamespace(source=SimpleNamespace(platform='a2a', profile='default', chat_id='peer-context'),
                          session_key='agent:main:a2a:dm:peer-context', session_id='a2a-test',
                          _status_adapter=origin, _status_chat_id='peer-context', _status_thread_metadata=None,
                          _loop_for_step=asyncio.get_running_loop(), stream_consumer_holder=[None])
    turn = TurnRunner(runner, ctx)
    task = asyncio.create_task(asyncio.to_thread(_await_gateway_decision, ctx.session_key,
                               turn._approval_notify_sync, {'command': 'harmless-canary', 'pattern_keys': ['canary']}))
    try:
        await asyncio.wait_for(operator.sent.wait(), 15)
        call = operator.calls[0]
        assert call['chat_id'] == '102272550'
        assert call['session_key'] == ctx.session_key
        request_id = call['metadata']['approval_request_id']
        assert request_id == list_gateway_approvals(ctx.session_key)[0]['request_id']
        assert call['allow_session'] is False and call['allow_permanent'] is False
        assert 'peer-context' in call['description']
        assert resolve_gateway_approval(ctx.session_key, choice, request_id=request_id) == 1
        assert (await asyncio.wait_for(task, 3))['choice'] == choice
        assert resolve_gateway_approval(ctx.session_key, 'once', request_id=request_id) == 0
        assert f'request={request_id}' in caplog.text
        assert 'receipt=receipt-1' in caplog.text
        assert 'origin=agent:main:a2a:dm:peer-context' in caplog.text
        origin.send.assert_not_called()
    finally:
        resolve_gateway_approval(ctx.session_key, 'deny', resolve_all=True)
        await task


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['missing_adapter', 'missing_home', 'error', 'declined', 'ambiguous'])
async def test_a2a_delivery_failure_closes_queue(monkeypatch, mode, caplog):
    operator = OperatorAdapter()
    operator.send_exec_approval = AsyncMock(return_value=SimpleNamespace(success=False, error='fixture delivery failed'))
    if mode == 'missing_home':
        operator.config.home_channel = None
    if mode in ('declined', 'ambiguous'):
        monkeypatch.setattr('gateway.run._approval_send_outcome', lambda *args, **kw: mode)
    calls = []

    def lookup(platform, profile):
        calls.append((platform, profile))
        return None if mode == 'missing_adapter' else operator

    ctx = SimpleNamespace(source=SimpleNamespace(platform='a2a', profile='isolated', chat_id='failure-context'),
                          session_key='agent:isolated:a2a:dm:failure', session_id='failure',
                          _loop_for_step=asyncio.get_running_loop())
    turn = TurnRunner(SimpleNamespace(_authorization_adapter=lookup), ctx)
    result = await asyncio.to_thread(_await_gateway_decision, ctx.session_key, turn._approval_notify_sync,
                                    {'command': 'failure-canary', 'pattern_keys': ['failure']})
    assert result['notify_failed'] and result['choice'] is None
    assert not list_gateway_approvals(ctx.session_key)
    assert calls == [(Platform.TELEGRAM, 'isolated')]
    assert 'A2A approval' in caplog.text
    assert operator.send_exec_approval.call_count <= 1
