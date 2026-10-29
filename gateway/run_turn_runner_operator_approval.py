"""Route A2A control prompts to the owning profile's Telegram Home, not its peer."""
from types import SimpleNamespace

from gateway.config import Platform


def render_operator_approval(turn, data: dict) -> None:
    from gateway.run import _approval_send_outcome, _redact_approval_command
    from gateway.run_turn_runner_approval_settle import register_timeout_notice
    from gateway.session_identity import identity_of

    ctx = turn._ctx
    identity = identity_of(ctx.source)
    profile = identity.runtime_profile if identity else getattr(ctx.source, 'profile', None)
    adapter = turn._runner._authorization_adapter(Platform.TELEGRAM, profile)
    home = getattr(getattr(adapter, 'config', None), 'home_channel', None)
    request_id = data.get('request_id')
    if adapter is None or home is None or not home.chat_id or not request_id:
        raise RuntimeError('A2A approval undeliverable: configure Telegram Home for the owning profile, then retry the action')
    command = _redact_approval_command(data.get('command', ''))
    description = f"A2A context {ctx.source.chat_id}; request {request_id}. " + (data.get('description') or 'Operator authorization required')
    future = turn._schedule(adapter.send_exec_approval(
        chat_id=home.chat_id, command=command, session_key=ctx.session_key,
        description=description, allow_session=False, allow_permanent=False,
        smart_denied=data.get('smart_denied', False),
        metadata={'approval_request_id': request_id, 'is_approval_prompt': True}),
        'A2A operator approval scheduling failed')
    if future is None:
        raise RuntimeError('A2A approval undeliverable: gateway loop unavailable; retry after recovery')
    outcome = _approval_send_outcome(future, timeout=15)
    # Do not retry ambiguous delivery: the first card might already exist. The
    # pending request fails closed; its request-bound stale card cannot run work.
    if outcome != 'sent':
        raise RuntimeError(f'A2A approval delivery {outcome}; action NOT authorized. Check Telegram delivery and retry with a new request')
    receipt = future.result(timeout=0)
    destination = SimpleNamespace(_status_adapter=adapter, _status_chat_id=home.chat_id,
                                  _status_thread_metadata=None)
    register_timeout_notice(turn, data, command=command,
                            card_message_id=getattr(receipt, 'message_id', None), destination=destination)
    import logging
    logging.getLogger(__name__).info(
        'A2A approval delivered request=%s origin=%s profile=%s receipt=%s',
        request_id, ctx.session_key, profile, getattr(receipt, 'message_id', None))
