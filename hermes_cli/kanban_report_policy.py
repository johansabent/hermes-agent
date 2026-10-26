"""Creation-time report subscription policy, shared by CLI, tools and dashboard."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def provision(conn, task_id, created_at):
    """Inside creation's transaction; no nested commit or raw env configuration.

    Profiles are islands. Each creator profile must explicitly provision its
    default target/owner (or use the managed overlay). No fallback into another
    profile's config or credentials. Existing subscriptions retain their mode.
    """
    from hermes_cli.config_effective import load_user_config_effective
    from hermes_cli.profiles import current_profile_name
    try:
        cfg = (load_user_config_effective() or {}).get('kanban', {}) or {}
        chat = str(cfg.get('default_telegram_chat_id') or '').strip()
        if not chat:
            return
        owner = str(cfg.get('default_telegram_profile') or current_profile_name('default')).strip()
        conn.execute("""INSERT OR IGNORE INTO kanban_notify_subs
            (task_id, platform, chat_id, thread_id, chat_type, notifier_profile,
             delivery_mode, created_at, last_event_id)
            VALUES (?, 'telegram', ?, '', 'dm', ?, 'notify', ?,
                    COALESCE((SELECT MIN(id) FROM task_events WHERE task_id=? AND kind='created'),0))""",
                     (task_id, chat, owner, created_at, task_id))
    except Exception as exc:
        # Subscription provisioning cannot roll back a user's task, but it must
        # be visible. Do not log configuration content or exception text.
        logger.warning('Kanban default Telegram not provisioned for %s (%s)', task_id, type(exc).__name__)
