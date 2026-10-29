"""Request-bound Telegram cards; a stale/replayed card cannot consume FIFO work."""
from agent.i18n import t


async def claim_approval(adapter, query, cb, approval_id, choice):
    from gateway.platforms.base import unauthorized_action_notice

    from gateway.config import Platform
    binding = await adapter._claim_callback_state(
        query, cb, adapter._approval_state, approval_id, unauthorized_action_notice(Platform.TELEGRAM),
        t('platform.telegram.approval.toast_already_resolved'), pop=False)
    if not binding:
        return None
    if isinstance(binding, dict):
        message = getattr(query, 'message', None)
        if (str(cb.get('chat_id')) != binding['chat_id']
                or str(getattr(message, 'message_id', '')) != binding['message_id']
                or choice not in binding['choices']):
            await query.answer(text=t('platform.telegram.approval.toast_invalid_data'))
            return None
        adapter._approval_state.pop(approval_id, None)
        return binding['session_key'], binding['request_id']
    # Existing callers without a request id retain the normal in-chat FIFO flow.
    adapter._approval_state.pop(approval_id, None)
    return binding, None


def card_binding(prompt, message):
    request_id = (prompt.metadata or {}).get('approval_request_id')
    if not request_id:
        return prompt.session_key
    return {'session_key': prompt.session_key, 'request_id': request_id,
            'chat_id': str(prompt.chat_id), 'message_id': str(message.message_id),
            'choices': tuple(prompt.choices)}
