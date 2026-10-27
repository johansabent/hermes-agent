"""Six review regressions, exercised with real DB events/runs and fake transports.

Unlike the initial probes, fixtures persist a run/graph: completed event payloads
intentionally do not carry metadata, and Task has no children attribute.
"""
import asyncio
import contextlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from gateway.config import GatewayConfig, HomeChannel, Platform, PlatformConfig
from gateway.kanban_watchers_notifier import _Collector, _KanbanNotification
from gateway.run import GatewayRunner
from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as kbn
from hermes_cli import kanban_report_state as state


class Chat:
    def __init__(self):
        self.sent = []
        self.down = False

    async def send(self, chat_id, text, metadata=None):
        if self.down:
            raise ConnectionError('fake chat offline')
        self.sent.append((chat_id, text))


def config(address='recipient@example.invalid', sender='sender@example.invalid'):
    return GatewayConfig(platforms={Platform.EMAIL: PlatformConfig(
        enabled=True, extra={'address': sender},
        home_channel=HomeChannel(platform=Platform.EMAIL, chat_id=address, name='test'))})


@pytest.fixture
def flow(tmp_path, monkeypatch):
    from hermes_cli.config import atomic_config_write
    from hermes_constants import get_hermes_home
    # Legacy transport/receipt contracts explicitly opt into unit-task email.
    atomic_config_write(get_hermes_home() / 'config.yaml',
                        {'kanban': {'report_email_parents_only': False}})
    db = tmp_path / 'isolated.db'
    monkeypatch.setenv('HERMES_KANBAN_DB', str(db))
    runner = GatewayRunner.__new__(GatewayRunner)
    runner.config = config()
    runner._primary_profile_name = 'default'
    runner._kanban_notifier_profile = 'default'
    runner._kanban_dispatcher_lock_handle = object()
    runner._profile_adapters = {}
    runner._profile_configs = {}
    runner._kanban_sub_fail_counts = {}
    chat = Chat()
    runner.adapters = {Platform.TELEGRAM: chat, Platform.DISCORD: chat}
    mail = []
    async def sender(pconfig, to, body, **kwargs):
        mail.append((pconfig, to, body, kwargs))
        return {'success': True}
    import gateway.platform_registry as preg
    real_get = preg.platform_registry.get
    monkeypatch.setattr(preg.platform_registry, 'get', lambda name: SimpleNamespace(standalone_sender_fn=sender) if name == 'email' else real_get(name))
    return SimpleNamespace(db=db, runner=runner, chat=chat, mail=mail, monkeypatch=monkeypatch)


def create(flow, *, parent=False, two=False, mode='notify', owner=None):
    with kbc.connect_closing() as conn:
        tid = kb.create_task(conn, title='Review probe', assignee='worker')
        kbn.add_notify_sub(conn, task_id=tid, platform='telegram', chat_id='probe-chat',
                           delivery_mode=mode, notifier_profile=owner)
        if two:
            kbn.add_notify_sub(conn, task_id=tid, platform='discord', chat_id='other-chat', notifier_profile=owner)
        child = None
        if parent:
            child = kb.create_task(conn, title='Filha real', assignee='worker', parents=[tid])
        artifact = flow.db.parent / 'artifact.txt'
        artifact.write_text('local test evidence')
        summary = 'Resumo verificado\n' + 'Contexto integral. ' * 80
        assert kb.complete_task(conn, tid, summary=summary, metadata={
            'changed_files': ['real_change.py'], 'next_steps': ['Validar deploy'], 'artifacts': [str(artifact)]})
        events = [ev for ev in kb.list_events(conn, tid) if ev.kind == 'completed']
        return tid, child, events[-1]


def collect(flow):
    collector = _Collector(flow.runner, kb, notifier_profile='default', gc_due=False, gc_retention_days=30)
    with kb.pin_first_board_resolution():
        collector.collect_board('default')
    return collector.deliveries


def tick(flow):
    jobs = collect(flow)
    async def deliver():
        for d in jobs:
            await _KanbanNotification(flow.runner, d, platform_cls=Platform, sub_fail_counts={}).deliver()
    asyncio.run(deliver())
    return jobs


def retry_ready(flow):
    with kbc.connect_closing() as conn:
        conn.execute('UPDATE kanban_report_receipts SET retry_at=0 WHERE status != ?', ('sent',))
        conn.commit()


def notification(flow, ev, tid):
    with kbc.connect_closing() as conn:
        sub = kbn.list_notify_subs(conn, tid)[0]
        task = kb.get_task(conn, tid)
    return _KanbanNotification(flow.runner, dict(sub=sub, task=task, events=[ev], board='default',
                                                cursor=ev.id, db_path=str(flow.db)), platform_cls=Platform, sub_fail_counts={})


def test_live_telegram_uses_approved_template(flow):
    tid, _, ev = create(flow)
    text = notification(flow, ev, tid).format_event(ev)
    assert isinstance(text, str)
    assert text.startswith(f'OK [default] {tid} — Review probe')
    assert 'Detalhes:' in text and '-03)' in text
    assert len(text) <= 800 and '@' not in text


def test_status_bookkeeping_does_not_become_blocked_closeout(flow):
    tid, _, ev = create(flow)
    ev = SimpleNamespace(id=ev.id, task_id=tid, kind='status', created_at=ev.created_at,
                         payload={'status': 'ready'}, run_id=None)
    text = notification(flow, ev, tid).format_event(ev)
    assert isinstance(text, str)
    assert 'ready' in text and not text.startswith('BLOQUEADA') and '@' not in text


def test_email_preserves_real_completion_metadata(flow):
    tid, _, ev = create(flow)
    assert 'metadata' not in (ev.payload or {})
    asyncio.run(notification(flow, ev, tid)._deliver_email_report(ev))
    body = flow.mail[0][2]
    assert 'real_change.py' in body and 'Validar deploy' in body
    assert 'Contexto integral. ' * 70 in body
    assert 'artifact.txt' in body


def test_parent_email_lists_real_children(flow):
    tid, child, ev = create(flow, parent=True)
    asyncio.run(notification(flow, ev, tid)._deliver_email_report(ev))
    body = flow.mail[0][2]
    assert f'- {child} (todo): Filha real' not in body  # completion releases dependency
    assert f'- {child} (ready): Filha real' in body
    assert 'Tipo:     parent' in body

def test_parent_real_collector_delivery_is_consolidated(flow):
    tid, child, _ = create(flow, parent=True, two=True)
    tick(flow)
    assert len(flow.mail) == 1 and len(flow.chat.sent) == 2
    assert f'{child} (ready)' in flow.mail[0][2]
    assert all('[parent, 0/1 filhas OK]' in text for chat, text in flow.chat.sent if chat == 'probe-chat')
    assert tid in flow.mail[0][3]['subject']


def test_email_deduplicates_across_chat_subscriptions(flow):
    create(flow, two=True)
    tick(flow)
    assert len(flow.mail) == 1 and len(flow.chat.sent) == 2
    # Re-run/recreate notifier objects; receipts survive process-local state.
    tick(flow)
    assert len(flow.mail) == 1 and len(flow.chat.sent) == 2


def smtp_module(monkeypatch):
    path = Path(__file__).resolve().parents[2] / 'plugins/platforms/email/adapter.py'
    spec = importlib.util.spec_from_file_location('report_test_email_adapter', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    messages = []
    smtp = SimpleNamespace(login=lambda *a: None, send_message=messages.append, quit=lambda: None)
    monkeypatch.setattr(module, '_get_secret', lambda key, default='': {
        'EMAIL_ADDRESS': 'sender@example.invalid', 'EMAIL_PASSWORD': 'fake-only',
        'EMAIL_SMTP_HOST': 'smtp.example.invalid'}.get(key, default))
    monkeypatch.setattr(module, '_open_smtp', lambda *a: smtp)
    monkeypatch.setattr(module, '_tls_context', lambda *a: None)
    return module, messages


def test_smtp_subject_matches_approved_template(flow):
    import gateway.platform_registry as preg
    module, messages = smtp_module(flow.monkeypatch)
    real_get = preg.platform_registry.get
    flow.monkeypatch.setattr(preg.platform_registry, 'get', lambda name: SimpleNamespace(standalone_sender_fn=module._standalone_send) if name == 'email' else real_get(name))
    tid, _, _ = create(flow)
    tick(flow)
    assert len(messages) == 1
    assert str(messages[0]['Subject']).startswith(f'[Hermes Kanban OK] [default] {tid}')
    assert 'real_change.py' in messages[0].get_payload(decode=True).decode('utf-8')
    # Existing generic callers keep their default Subject.
    asyncio.run(module._standalone_send(PlatformConfig(enabled=True), 'r@example.invalid', 'legacy'))
    assert messages[-1]['Subject'] == module.t('platform.email.standalone_subject')


def test_chat_failure_does_not_suppress_email(flow):
    create(flow)
    flow.chat.down = True
    tick(flow)
    assert len(flow.mail) == 1
    assert 'Falha parcial (telegram)' in flow.mail[0][2]
    flow.chat.down = False
    retry_ready(flow)
    tick(flow)
    assert len(flow.chat.sent) == 1 and len(flow.mail) == 1


def test_smtp_failure_retries_only_email_after_chat_cursor_advanced(flow):
    import gateway.platform_registry as preg
    real_get = preg.platform_registry.get
    async def down(*args, **kwargs):
        return {'error': 'SMTP offline'}
    with flow.monkeypatch.context() as m:
        m.setattr(preg.platform_registry, 'get', lambda name: SimpleNamespace(standalone_sender_fn=down) if name == 'email' else real_get(name))
        tid, _, ev = create(flow, two=True)
        tick(flow)
    with kbc.connect_closing() as conn:
        assert all(s['last_event_id'] == ev.id for s in kbn.list_notify_subs(conn, tid))
        assert state.failures(conn, tid, ev.id)
    assert len(flow.chat.sent) == 2 and not flow.mail
    retry_ready(flow)
    tick(flow)
    assert len(flow.mail) == 1 and len(flow.chat.sent) == 2
    assert 'Falha parcial (email)' in flow.mail[0][2]


def test_disconnected_chat_still_sends_email(flow):
    create(flow)
    flow.runner.adapters = {}
    tick(flow)
    assert len(flow.mail) == 1 and not flow.chat.sent


def test_wake_retry_does_not_repeat_either_channel(flow):
    from gateway.wake import WakeNotAccepted
    tid, _, _ = create(flow, mode='notify+wake')
    async def refused(n):
        raise WakeNotAccepted('queue busy')
    with flow.monkeypatch.context() as m:
        m.setattr(_KanbanNotification, 'wake', refused)
        tick(flow)
    async def accepted(n):
        pass
    flow.monkeypatch.setattr(_KanbanNotification, 'wake', accepted)
    tick(flow)
    assert len(flow.mail) == 1 and len(flow.chat.sent) == 1
    with kbc.connect_closing() as conn:
        assert not kbn.unseen_events_for_sub(conn, task_id=tid, platform='telegram', chat_id='probe-chat')[1]


@pytest.mark.parametrize('kind', ['blocked', 'gave_up', 'review_requested', 'changes_requested', 'crashed', 'timed_out'])
def test_all_report_events_and_silent_bookkeeping(flow, kind):
    with kbc.connect_closing() as conn:
        tid = kb.create_task(conn, title='Evento', assignee='worker')
        kbn.add_notify_sub(conn, task_id=tid, platform='telegram', chat_id='probe-chat')
        kb._append_event(conn, tid, kind, {'reason': 'Motivo registrado'})
        kb._append_event(conn, tid, 'unblocked')
        kb._append_event(conn, tid, 'archived')
    tick(flow)
    assert len(flow.mail) == 1 and len(flow.chat.sent) == 1
    assert 'Motivo registrado' in flow.mail[0][2]


def test_missing_email_configuration_records_failure_without_blocking_chat(flow):
    create(flow)
    flow.runner.config = GatewayConfig()
    tick(flow)
    assert len(flow.chat.sent) == 1
    with kbc.connect_closing() as conn:
        row = conn.execute("SELECT status,error FROM kanban_report_receipts WHERE channel='email'").fetchone()
        assert row['status'] == 'failed' and 'pendente' in row['error']

def test_missing_secondary_pconfig_never_borrows_launch_config(flow):
    flow.runner.config.multiplex_profiles = True
    tid, _, ev = create(flow, owner='alpha')
    n = notification(flow, ev, tid)
    assert asyncio.run(n._deliver_email_report(ev)) is False
    assert not flow.mail
    with kbc.connect_closing() as conn:
        assert state.failures(conn, tid, ev.id)


def test_board_opt_out_uses_effective_config_loader(flow):
    from hermes_cli.config import atomic_config_write
    from hermes_constants import get_hermes_home
    atomic_config_write(get_hermes_home() / 'config.yaml', {'kanban': {
        'report_email_parents_only': False,
        'report_board_overrides': {'default': {'report_email': False}}}})
    create(flow)
    tick(flow)
    assert not flow.mail and len(flow.chat.sent) == 1


def test_same_recipient_distinct_boards_is_not_deduplicated(flow):
    tid, _, ev = create(flow)
    first = notification(flow, ev, tid)
    asyncio.run(first._deliver_email_report(ev))
    other = flow.db.parent / 'other.db'
    flow.monkeypatch.setenv('HERMES_KANBAN_DB', str(other))
    with kbc.connect_closing() as conn:
        # Same identifiers can legitimately occur in independent board DBs.
        conn.execute('INSERT INTO tasks (id,title,status,created_at) VALUES (?,?,?,?)', (tid, 'Other board', 'done', ev.created_at))
        conn.commit()
    first.d = {**first.d, 'db_path': str(other)}
    first.board_slug = 'other'
    asyncio.run(first._deliver_email_report(ev))
    assert len(flow.mail) == 2


def test_multiplex_email_uses_owning_pconfig_recipient_and_scope(flow, tmp_path):
    from hermes_constants import get_hermes_home, set_hermes_home_override, reset_hermes_home_override
    from agent.secret_scope import get_secret, set_secret_scope, reset_secret_scope
    # Real scope binding with entirely synthetic secrets; never open live .env.
    from gateway import run
    homes = {name: tmp_path / name for name in ('alpha', 'beta')}
    for home in homes.values():
        home.mkdir()
    seen = []
    @contextlib.asynccontextmanager
    async def scope(home):
        token = set_hermes_home_override(home)
        secret_token = set_secret_scope({'EMAIL_PASSWORD': home.name}, profile_home=str(home))
        try:
            yield
        finally:
            reset_secret_scope(secret_token)
            reset_hermes_home_override(token)
    flow.monkeypatch.setattr(run, '_async_profile_runtime_scope', scope)
    flow.runner._resolve_profile_home_for_source = lambda src: homes[src.profile]
    flow.runner.config.multiplex_profiles = True
    flow.runner._profile_configs = {p: config(f'{p}@example.invalid', f'{p}-sender@example.invalid') for p in homes}
    import gateway.platform_registry as preg
    real_get = preg.platform_registry.get
    async def scoped_sender(pconfig, recipient, body, **kwargs):
        seen.append((get_hermes_home(), recipient, pconfig.extra['address'], get_secret('EMAIL_PASSWORD')))
        return {'success': True}
    flow.monkeypatch.setattr(preg.platform_registry, 'get', lambda name: SimpleNamespace(standalone_sender_fn=scoped_sender) if name == 'email' else real_get(name))
    for p in homes:
        tid, _, ev = create(flow, parent=True, owner=p)
        n = notification(flow, ev, tid)
        n.d['email_only'] = True
        asyncio.run(n.deliver())
    assert seen == [(homes[p], f'{p}@example.invalid', f'{p}-sender@example.invalid', p) for p in homes]


@pytest.mark.parametrize('parent', [False, True])
@pytest.mark.parametrize('kind', ['completed', 'blocked', 'gave_up', 'crashed', 'timed_out',
                                  'review_requested', 'changes_requested'])
def test_default_email_parent_policy_preserves_chat_and_settles_units(flow, caplog, parent, kind):
    from hermes_cli.config import atomic_config_replace
    from hermes_constants import get_hermes_home
    # Exercise the consuming effective loader with the new key absent.
    atomic_config_replace(get_hermes_home() / 'config.yaml', {'kanban': {}})
    tid, _, completed = create(flow, parent=parent)
    with kbc.connect_closing() as conn:
        if kind != 'completed':
            # Start the subscription after completion to isolate the tested event.
            conn.execute('UPDATE kanban_notify_subs SET last_event_id=? WHERE task_id=?',
                         (completed.id, tid))
            kb._append_event(conn, tid, kind, {'reason': 'Synthetic failure'})
    tick(flow)
    assert len(flow.chat.sent) == 1
    assert len(flow.mail) == int(parent)
    with kbc.connect_closing() as conn:
        rows = conn.execute('SELECT settled FROM kanban_report_outbox WHERE task_id=?', (tid,)).fetchall()
        assert rows and all(row['settled'] == 1 for row in rows)
        receipts = conn.execute("SELECT status,attempts FROM kanban_report_receipts WHERE task_id=? AND channel='email'",
                                (tid,)).fetchall()
        if parent:
            assert len(receipts) == 1 and receipts[0]['status'] == 'sent' and receipts[0]['attempts'] == 1
        else:
            assert not receipts
    assert not state.has_pending(flow.db)
    assert not [record for record in caplog.records if record.levelno >= 30]
    tick(flow)
    assert len(flow.chat.sent) == 1 and len(flow.mail) == int(parent)
