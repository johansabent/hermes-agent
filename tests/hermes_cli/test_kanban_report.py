"""Renderer and creation policy, through the effective loader on isolated homes."""
from types import SimpleNamespace

import pytest

from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as kbn
from hermes_cli.config import atomic_config_write
from hermes_cli.kanban_report import build_closeout_report, verdict_for
from hermes_constants import get_hermes_home


def test_long_parent_keeps_details_time_and_redacts():
    task = SimpleNamespace(id='t_test', title='@user ' + 'Título ' * 200, assignee=None, result=None,
                           last_failure_error=None)
    report = build_closeout_report(task=task, board='test', kind='completed', when_ts=1792630000,
        summary='Resumo\ncontexto integral\n' * 100, children=[dict(id=f't_child{i}', status='done') for i in range(80)])
    tg = report['telegram']
    assert len(tg) <= 800 and tg.startswith('OK [test] t_test')
    assert 'Detalhes: /kanban show t_test (' in tg and tg.endswith('-03)')
    assert '@' not in tg
    assert 'contexto integral\n' * 2 not in tg
    assert report['email_body'].count('contexto integral') == 100
    assert 'Tipo:     parent' in report['email_body']
    assert 't_child79' in report['email_body']
    assert 'hermes kanban show t_test --board test' in report['email_body']


@pytest.mark.parametrize('kind,verdict', [('blocked', 'BLOQUEADA'), ('gave_up', 'FALHOU'), ('review_requested', 'REVISÃO')])
def test_verdict_and_error_shape(kind, verdict):
    task = SimpleNamespace(id='t_x', title=None, result=None)
    report = build_closeout_report(task=task, board=None, kind=kind, when_ts=0,
                                  errors=['SMTP indisponível'], metadata={'next_steps': ['Configurar transporte']})
    assert report['telegram'].startswith(verdict)
    assert verdict_for('archived') is None
    for lane in (report['telegram'], report['email_body'], report['email_subject']):
        assert '{{' not in lane and 'None' not in lane and 'null' not in lane
    assert 'SMTP indisponível' in report['email_body']


def configure():
    atomic_config_write(get_hermes_home() / 'config.yaml', {'kanban': {
        'default_telegram_chat_id': 'default-chat', 'default_telegram_profile': 'telegram-owner'}})


@pytest.mark.parametrize('board', ['default', 'second'])
def test_default_telegram_is_provisioned_at_shared_creation_seam(tmp_path, monkeypatch, board):
    # Two physical boards; no special tool-only create path or env fallback.
    monkeypatch.delenv('HERMES_KANBAN_DB', raising=False)
    configure()
    if board != 'default':
        kb.create_board(board)
    with kbc.connect_closing(board=board) as conn:
        tid = kb.create_task(conn, title='CLI/dashboard creation', assignee='worker', board=board)
        sub = kbn.list_notify_subs(conn, tid)[0]
        assert sub['chat_id'] == 'default-chat'
        assert sub['notifier_profile'] == 'telegram-owner' and sub['delivery_mode'] == 'notify'
        assert kb.complete_task(conn, tid, summary='evidência')
        _, events = kbn.unseen_events_for_sub(conn, task_id=tid, platform='telegram', chat_id='default-chat')
        assert [e.kind for e in events] == ['completed']


def test_origin_inheritance_never_skips_default_telegram(tmp_path, monkeypatch):
    import tools.kanban_tools as tools
    configure()
    with kbc.connect_closing(tmp_path / 'inherit.db') as conn:
        root = kb.create_task(conn, title='Origin', assignee='worker')
        kbn.add_notify_sub(conn, task_id=root, platform='discord', chat_id='origin', delivery_mode='notify')
        child = kb.create_task(conn, title='Child', assignee='worker', creator_task_id=root)
        monkeypatch.setattr(tools, '_resolve_notify_target', lambda: dict(platform='discord', chat_id='origin', thread_id='', delivery_mode='notify+wake'))
        assert tools._maybe_auto_subscribe(conn, child)
        subs = kbn.list_notify_subs(conn, child)
        assert {(s['platform'], s['chat_id'], s['delivery_mode']) for s in subs} == {
            ('telegram', 'default-chat', 'notify'), ('discord', 'origin', 'notify')}


def test_initial_block_event_is_not_skipped(tmp_path):
    configure()
    with kbc.connect_closing(tmp_path / 'blocked.db') as conn:
        tid = kb.create_task(conn, title='Blocked creation', initial_status='blocked')
        _, events = kbn.unseen_events_for_sub(conn, task_id=tid, platform='telegram', chat_id='default-chat')
        assert [ev.kind for ev in events] == ['blocked']


def test_decomposed_fanin_children_use_semantic_lineage(tmp_path):
    from hermes_cli.kanban_report_state import context
    from hermes_cli.kanban_db_graph import decompose_triage_task
    with kbc.connect_closing(tmp_path / 'decompose.db') as conn:
        root = kb.create_task(conn, title='Root', assignee='worker', triage=True)
        children = decompose_triage_task(conn, root, root_assignee='worker', children=[{'title': 'A', 'assignee': 'worker'}])
        assert children is not None
        for child in children:
            assert kb.complete_task(conn, child, summary='Filha concluída')
        assert kb.complete_task(conn, root, summary='Consolidação')
        ev = [e for e in kb.list_events(conn, root) if e.kind == 'completed'][0]
        data = context(conn, kb.get_task(conn, root), ev)
        assert data['children'] == [dict(id=children[0], title='A', status='done', summary='Filha concluída')]
