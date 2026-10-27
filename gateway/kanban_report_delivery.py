"""Profile-owned report delivery, separated from subscription cursor/wake handling."""
from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

from gateway.kanban_watchers_common import logger


def state_op(n, name, *args):
    from hermes_cli import kanban_db_connect as kbc, kanban_report_state as state
    # Collection captures the physical DB before entering a subscriber's scope.
    with kbc.connect_closing(Path(n.d['db_path']) if n.d.get('db_path') else None, board=n.board_slug) as conn:
        return getattr(state, name)(conn, *args)


def report(n, ev):
    from hermes_cli.kanban_report import build_closeout_report
    context = state_op(n, 'context', n.task, ev)
    return build_closeout_report(task=n.task, board=n.board_slug, kind=ev.kind, **context)


def owner_config(n):
    runner = n.runner
    launch = getattr(runner, '_primary_profile_name', None) or getattr(runner, '_kanban_notifier_profile', None)
    if getattr(getattr(runner, 'config', None), 'multiplex_profiles', False) and n.sub_profile and n.sub_profile != launch:
        # Binding secrets alone does NOT change runner.config. Never borrow launch pconfig.
        cfg = (getattr(runner, '_profile_configs', {}) or {}).get(n.sub_profile)
        if cfg is None:
            raise RuntimeError('configuração do perfil assinante indisponível')
        return cfg
    return getattr(runner, 'config', None)


def report_email_settings(n):
    from hermes_cli.config_effective import load_user_config_effective
    cfg = (load_user_config_effective() or {}).get('kanban', {}) or {}
    overrides = (cfg.get('report_board_overrides') or {}).get(n.board_slug, {})
    return (
        overrides.get('report_email', cfg.get('report_email', True)) is not False,
        overrides.get('report_email_platform', cfg.get('report_email_platform', 'email')),
        overrides.get('report_email_parents_only', cfg.get('report_email_parents_only', True)) is not False,
    )


async def email(n, ev):
    from gateway.platform_registry import platform_registry
    from hermes_cli.kanban_report_state import EMAIL_KINDS
    from tools.send_message_tool import _home_chat_id
    if ev.kind not in EMAIL_KINDS:
        return True
    recipient, token = f"config:{n.sub_profile or 'launch'}", None
    error = None
    try:
        enabled, provider, parents_only = report_email_settings(n)
        if enabled and parents_only:
            # Match report lineage, including fan-in roots and worker-created cards.
            context = await asyncio.to_thread(state_op, n, 'context', n.task, ev)
            enabled = bool(context['children'])
        if not enabled:
            await asyncio.to_thread(state_op, n, 'settle', n.task_id, ev.id, n.sub_profile)
            return True
        cfg = owner_config(n)
        email_platform = n.platform_cls('email')
        recipient_value, target_error = _home_chat_id(cfg, email_platform, 'email') if cfg else (None, 'config ausente')
        recipient = str(recipient_value).strip().lower() if recipient_value else recipient
        action, token = await asyncio.to_thread(state_op, n, 'acquire', n.task_id, ev.id, 'email', recipient)
        if action == 'waiting':
            return False
        if action != 'sent':
            if target_error:
                raise RuntimeError('destino de email não configurado no perfil assinante')
            if not isinstance(provider, str) or not provider.strip():
                raise RuntimeError('plataforma de email inválida no perfil assinante')
            provider = provider.strip().lower()
            entry = platform_registry.get(provider)
            sender = entry.standalone_sender_fn if entry else None
            pconfig = next((value for key, value in cfg.platforms.items()
                            if getattr(key, 'value', key) == provider), None) if cfg else None
            if not sender or not pconfig or not pconfig.enabled:
                raise RuntimeError('plugin/configuração da plataforma de email indisponível no perfil assinante')
            params = inspect.signature(sender).parameters
            if 'subject' not in params and not any(p.kind == p.VAR_KEYWORD for p in params.values()):
                raise RuntimeError('sender não suporta Subject opcional; atualizar plugin de email')
            payload = await asyncio.to_thread(report, n, ev)
            result = await sender(pconfig, recipient_value, payload['email_body'],
                                  subject=payload['email_subject'])
            if not isinstance(result, dict) or result.get('error') or result.get('success') is not True:
                raise RuntimeError('transporte selecionado não confirmou aceitação')
            await asyncio.to_thread(state_op, n, 'finish', n.task_id, ev.id, 'email', recipient, token)
        await asyncio.to_thread(state_op, n, 'settle', n.task_id, ev.id, n.sub_profile)
        return True
    except Exception as exc:
        # Exceptions from transports may include credentials. Persist classification only.
        error = f"entrega de email pendente ({type(exc).__name__}); verificar configuração/transporte do perfil"
        if token is None:
            action, token = await asyncio.to_thread(state_op, n, 'acquire', n.task_id, ev.id, 'email', recipient)
        if token:
            await asyncio.to_thread(state_op, n, 'finish', n.task_id, ev.id, 'email', recipient, token, error)
        logger.warning('kanban report %s event %s: %s', n.task_id, ev.id, error)
        return False


async def send_ping(n, ev, msg):
    """Recipient includes topic/scope, independent of subscription identity/profile."""
    import json
    recipient = json.dumps([n.sub['chat_id'], n.sub.get('thread_id') or '',
                            (n.sub.get('delivery_metadata') or {}).get('scope_id') or
                            (n.sub.get('delivery_metadata') or {}).get('guild_id') or ''])
    action, token = await asyncio.to_thread(state_op, n, 'acquire', n.task_id, ev.id, n.platform_str, recipient)
    if action == 'sent':
        return True
    if action == 'waiting':
        raise RuntimeError('entrega de chat aguardando retry/lease')
    try:
        sent = await n._send_event(ev, msg)
        # Policy suppression is intentional; don't create a retry obligation.
        await asyncio.to_thread(state_op, n, 'finish', n.task_id, ev.id, n.platform_str, recipient, token)
        return sent
    except Exception as exc:
        await asyncio.to_thread(state_op, n, 'finish', n.task_id, ev.id, n.platform_str, recipient, token,
                                f'entrega de chat pendente ({type(exc).__name__})')
        raise
