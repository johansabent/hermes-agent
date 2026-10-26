"""Durable receipt/queue invariants; fresh DB connections simulate worker restarts."""
from concurrent.futures import ThreadPoolExecutor

from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as kbn
from hermes_cli import kanban_report_state as state


def test_only_one_simultaneous_sender_and_sent_receipt_survives_reconnect(tmp_path):
    path = tmp_path / 'receipt.db'
    with kbc.connect_closing(path) as conn:
        state.init(conn)
    def claim(_):
        with kbc.connect_closing(path) as conn:
            return state.acquire(conn, 't_test', 1, 'email', 'r@example.invalid')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, range(2)))
    assert sorted(r[0] for r in results) == ['send', 'waiting']
    token = next(token for action, token in results if action == 'send')
    with kbc.connect_closing(path) as conn:
        state.finish(conn, 't_test', 1, 'email', 'r@example.invalid', token)
    assert claim(0) == ('sent', None)


def test_expired_lease_retries_but_stale_sender_cannot_settle_new_lease(tmp_path):
    with kbc.connect_closing(tmp_path / 'lease.db') as conn:
        _, old = state.acquire(conn, 't_test', 1, 'email', 'r@example.invalid')
        conn.execute('UPDATE kanban_report_receipts SET retry_at=0')
        conn.commit()
        action, new = state.acquire(conn, 't_test', 1, 'email', 'r@example.invalid')
        assert action == 'send' and old != new
        state.finish(conn, 't_test', 1, 'email', 'r@example.invalid', old)
        assert state.acquire(conn, 't_test', 1, 'email', 'r@example.invalid')[0] == 'waiting'
        state.finish(conn, 't_test', 1, 'email', 'r@example.invalid', new)
        assert state.acquire(conn, 't_test', 1, 'email', 'r@example.invalid')[0] == 'sent'


def test_email_outbox_survives_chat_unsubscribe(tmp_path):
    path = tmp_path / 'queue.db'
    with kbc.connect_closing(path) as conn:
        tid = kb.create_task(conn, title='durable', assignee='worker')
        kbn.add_notify_sub(conn, task_id=tid, platform='telegram', chat_id='chat')
        assert kb.complete_task(conn, tid, summary='Persisted context')
        state.enqueue(conn, kbn.list_notify_subs(conn))
        kbn.remove_notify_sub(conn, task_id=tid, platform='telegram', chat_id='chat')
    assert state.has_pending(path)
    with kbc.connect_closing(path) as conn:
        jobs = state.pending(conn, {'default'}, True)
        assert len(jobs) == 1 and jobs[0]['events'][0].kind == 'completed'
        ev = jobs[0]['events'][0]
        state.settle(conn, tid, ev.id, '')
    assert not state.has_pending(path)
