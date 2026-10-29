"""Cards resolve the presented request, never the oldest pending command."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gateway.config import PlatformConfig
from plugins.platforms.telegram.adapter import TelegramAdapter
from tools.approval import list_gateway_approvals, resolve_gateway_approval
from tools.approval_gateway_wait import _await_gateway_decision


@pytest.mark.asyncio
async def test_out_of_order_cards_are_request_bound(monkeypatch):
    import asyncio
    from tests.waiting import async_wait_until

    monkeypatch.setattr('plugins.platforms.telegram.adapter.InlineKeyboardButton',
                        lambda text, callback_data: SimpleNamespace(callback_data=callback_data))
    monkeypatch.setattr('plugins.platforms.telegram.adapter.InlineKeyboardMarkup',
                        lambda rows: SimpleNamespace(inline_keyboard=rows))
    adapter = TelegramAdapter(PlatformConfig(enabled=True, token='fixture'))
    adapter._bot = AsyncMock()
    adapter._bot.send_message.side_effect = [SimpleNamespace(message_id=81), SimpleNamespace(message_id=82)]
    adapter._callback_authorized = AsyncMock(return_value=True)
    adapter._edit_md_quiet = AsyncMock()
    route = 'agent:main:a2a:dm:binding'
    loop = asyncio.get_running_loop()

    def notify(data):
        asyncio.run_coroutine_threadsafe(adapter.send_exec_approval(
            chat_id='102272550', command=data['command'], session_key=route,
            allow_session=False, allow_permanent=False,
            metadata={'approval_request_id': data['request_id']}), loop).result(10)

    tasks = []
    try:
        for index in range(2):
            tasks.append(asyncio.create_task(asyncio.to_thread(_await_gateway_decision, route, notify,
                         {'command': f'canary-{index}', 'pattern_keys': [str(index)]})))
            await async_wait_until(lambda: len(adapter._approval_state) == index + 1, timeout=15)
        callback_ids = [call.kwargs['reply_markup'].inline_keyboard[0][0].callback_data
                        for call in adapter._bot.send_message.call_args_list]
        query = SimpleNamespace(from_user=SimpleNamespace(first_name='Owner'),
                                message=SimpleNamespace(chat_id=102272550, message_id=82), answer=AsyncMock())
        cb = {'chat_id': 102272550}
        assert isinstance(adapter._approval_state[2], dict), adapter._approval_state
        assert adapter._approval_state[2]['message_id'] == '82', adapter._approval_state
        assert ':once:' in callback_ids[1], callback_ids
        # Approving the SECOND card must not run the first action.
        await adapter._handle_exec_approval_callback(query, callback_ids[1], cb)
        assert tasks[0].done() is False
        assert (await asyncio.wait_for(tasks[1], 3))['choice'] == 'once'
        assert len(list_gateway_approvals(route)) == 1
        # Replayed old card cannot consume the remaining request.
        await adapter._handle_exec_approval_callback(query, callback_ids[1], cb)
        assert len(list_gateway_approvals(route)) == 1
        query.message.message_id = 81
        deny = callback_ids[0].replace(':once:', ':deny:')
        await adapter._handle_exec_approval_callback(query, deny, cb)
        assert (await asyncio.wait_for(tasks[0], 3))['choice'] == 'deny'
        assert not list_gateway_approvals(route)
    finally:
        resolve_gateway_approval(route, 'deny', resolve_all=True)
        await asyncio.gather(*tasks)
