"""Cross-context and stale Telegram cards must fail closed."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from plugins.platforms.telegram.approval_binding import card_binding, claim_approval


@pytest.mark.asyncio
@pytest.mark.parametrize('mismatch', ['chat', 'message', 'choice', 'unauthorized'])
async def test_invalid_callback_never_consumes_request(mismatch):
    prompt = SimpleNamespace(session_key='agent:main:a2a:dm:origin', chat_id='102272550',
                             metadata={'approval_request_id': 'request-exact'}, choices=('once', 'deny'))
    binding = card_binding(prompt, SimpleNamespace(message_id=7))
    state = {1: binding}
    adapter = SimpleNamespace(_approval_state=state,
                              _claim_callback_state=AsyncMock(return_value=None if mismatch == 'unauthorized' else binding))
    query = SimpleNamespace(message=SimpleNamespace(message_id=8 if mismatch == 'message' else 7), answer=AsyncMock())
    cb = {'chat_id': 'different' if mismatch == 'chat' else '102272550'}
    result = await claim_approval(adapter, query, cb, 1, 'always' if mismatch == 'choice' else 'once')
    assert result is None
    assert state == {1: binding}


@pytest.mark.asyncio
async def test_exact_card_consumed_once():
    prompt = SimpleNamespace(session_key='origin', chat_id='102272550',
                             metadata={'approval_request_id': 'exact'}, choices=('once', 'deny'))
    state = {1: card_binding(prompt, SimpleNamespace(message_id=7))}
    adapter = SimpleNamespace(_approval_state=state)
    adapter._claim_callback_state = AsyncMock(side_effect=lambda *args, **kw: state.get(1))
    query = SimpleNamespace(message=SimpleNamespace(message_id=7), answer=AsyncMock())
    assert await claim_approval(adapter, query, {'chat_id': '102272550'}, 1, 'deny') == ('origin', 'exact')
    assert await claim_approval(adapter, query, {'chat_id': '102272550'}, 1, 'once') is None
    assert not state
