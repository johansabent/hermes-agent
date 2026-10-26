"""Dedicated closeout outbox/receipts and read-side hydration; no changes to kanban_db.

The board DB is the namespace. Receipts key task/event/channel/recipient (not a
chat subscription). SMTP/chat are at-least-once across a crash between external
acceptance and receipt commit; no provider offers an atomic send+SQLite commit.
"""
from __future__ import annotations

import json
import time
import uuid
import sqlite3

EMAIL_KINDS = ("completed", "blocked", "gave_up", "review_requested", "changes_requested", "crashed", "timed_out")

def has_pending(path):
    if not path.exists():
        return False
    conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='kanban_report_outbox'").fetchone():
            return False
        return conn.execute('SELECT 1 FROM kanban_report_outbox WHERE settled=0 LIMIT 1').fetchone() is not None
    finally:
        conn.close()


def init(conn):
    from hermes_cli.kanban_db import write_txn
    with write_txn(conn, allow_nested=True):
        conn.execute("""CREATE TABLE IF NOT EXISTS kanban_report_receipts (
            task_id TEXT NOT NULL, event_id INTEGER NOT NULL, channel TEXT NOT NULL,
            recipient TEXT NOT NULL, status TEXT NOT NULL, token TEXT, retry_at REAL NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0, error TEXT, updated_at REAL NOT NULL,
            PRIMARY KEY(task_id, event_id, channel, recipient))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS kanban_report_outbox (
            task_id TEXT NOT NULL, event_id INTEGER NOT NULL, owner TEXT NOT NULL,
            subscription TEXT NOT NULL, settled INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(task_id, event_id, owner))""")


def acquire(conn, task_id, event_id, channel, recipient):
    from hermes_cli.kanban_db import write_txn
    init(conn)
    key = (task_id, event_id, channel, recipient)
    now, token = time.time(), uuid.uuid4().hex
    with write_txn(conn):
        row = conn.execute("SELECT status, retry_at FROM kanban_report_receipts WHERE "
                           "task_id=? AND event_id=? AND channel=? AND recipient=?", key).fetchone()
        if row and row["status"] == "sent":
            return "sent", None
        if row and row["retry_at"] > now:
            return "waiting", None
        conn.execute("""INSERT INTO kanban_report_receipts
            (task_id,event_id,channel,recipient,status,token,retry_at,attempts,updated_at)
            VALUES (?,?,?,?,'sending',?,?,1,?) ON CONFLICT(task_id,event_id,channel,recipient)
            DO UPDATE SET status='sending', token=excluded.token, retry_at=excluded.retry_at,
            attempts=attempts+1, updated_at=excluded.updated_at""", (*key, token, now + 120, now))
    return "send", token


def finish(conn, task_id, event_id, channel, recipient, token, error=None):
    from hermes_cli.kanban_db import write_txn
    with write_txn(conn):
        conn.execute("""UPDATE kanban_report_receipts SET status=?,error=?,retry_at=?,updated_at=?
            WHERE task_id=? AND event_id=? AND channel=? AND recipient=? AND token=? AND status='sending'""",
                     ("failed" if error else "sent", error, time.time() + 5 if error and channel == 'email' else 0,
                      time.time(), task_id, event_id, channel, recipient, token))


def failures(conn, task_id, event_id):
    init(conn)
    return [f"Falha parcial ({r['channel']}): {r['error']}" for r in conn.execute(
        "SELECT channel,error FROM kanban_report_receipts WHERE task_id=? AND event_id=? AND error IS NOT NULL",
        (task_id, event_id))]


def enqueue(conn, subs):
    """Snapshot eligible unseen email work BEFORE chat claims advance their cursors.

    Pending outbox rows survive cursor advancement, wake retries, GC, unsubscribe,
    adapter outages and restarts. Two subscriptions sharing owner create one job.
    """
    from hermes_cli import kanban_db_notify as notify
    from hermes_cli.kanban_db import write_txn
    init(conn)
    with write_txn(conn):
        for sub in subs:
            _, events = notify.unseen_events_for_sub(conn, task_id=sub['task_id'], platform=sub['platform'],
                                                    chat_id=sub['chat_id'], thread_id=sub.get('thread_id'), kinds=EMAIL_KINDS)
            for ev in events:
                conn.execute("INSERT OR IGNORE INTO kanban_report_outbox "
                             "(task_id,event_id,owner,subscription) VALUES (?,?,?,?)",
                             (sub['task_id'], ev.id, sub.get('notifier_profile') or '', json.dumps(sub)))


def pending(conn, owners, include_unowned):
    from hermes_cli import kanban_db as kb
    init(conn)
    jobs = []
    for row in conn.execute("SELECT o.subscription,e.* FROM kanban_report_outbox o "
                            "JOIN task_events e ON e.id=o.event_id AND e.task_id=o.task_id WHERE o.settled=0"):
        sub = json.loads(row['subscription'])
        owner = sub.get('notifier_profile') or ''
        if owner not in owners and not (not owner and include_unowned):
            continue
        jobs.append({'sub': sub, 'task': kb.get_task(conn, row['task_id']),
                     'events': [kb.Event.from_row(row)], 'cursor': row['id'], 'email_only': True})
    return jobs


def settle(conn, task_id, event_id, owner):
    from hermes_cli.kanban_db import write_txn
    with write_txn(conn):
        conn.execute("UPDATE kanban_report_outbox SET settled=1 WHERE task_id=? AND event_id=? AND owner=?",
                     (task_id, event_id, owner or ''))


def context(conn, task, ev):
    """Run identified by THIS event, never the newest run of a reopened task."""
    from hermes_cli import kanban_db as kb
    payload = ev.payload or {}
    run = kb.get_run(conn, ev.run_id) if getattr(ev, 'run_id', None) else None
    if run and run.task_id != task.id:
        run = None
    meta = dict((run.metadata if run else None) or payload.get('metadata') or {})
    for key in ('reviewer', 'implementer'):
        if payload.get(key):
            meta[key] = payload[key]
    meta['artifacts'] = list(dict.fromkeys([
        *(meta.get('artifacts') or []), *(payload.get('artifacts') or []),
        *(a.stored_path for a in kb.list_attachments(conn, task.id) if a.created_at <= ev.created_at),
    ]))
    meta['created_cards'] = list(dict.fromkeys([*(meta.get('created_cards') or []), *(payload.get('verified_cards') or [])]))
    errors = [str(payload[k]) for k in ('reason', 'error') if payload.get(k)]
    if run and run.error:
        errors.append(run.error)
    # Outgoing dependencies are children; decomposition's root is a FAN-IN and
    # records its semantic children explicitly (reverse links alone aren't lineage).
    ids = {r['child_id'] for r in conn.execute('SELECT child_id FROM task_links WHERE parent_id=?', (task.id,))}
    for row in conn.execute("SELECT payload FROM task_events WHERE task_id=? AND kind='decomposed'", (task.id,)):
        ids.update(json.loads(row['payload'] or '{}').get('child_ids') or [])
    for row in conn.execute("SELECT task_id,payload FROM task_events WHERE kind='created' AND "
                            "(json_extract(payload,'$.creator_task_id')=? OR json_extract(payload,'$.from_decompose_of')=?)",
                            (task.id, task.id)):
        data = json.loads(row['payload'] or '{}')
        if data.get('creator_task_id') == task.id or data.get('from_decompose_of') == task.id:
            ids.add(row['task_id'])
    children = []
    for cid in sorted(ids - {task.id}):
        child = kb.get_task(conn, cid)
        if child:
            children.append(dict(id=cid, title=child.title, status=child.status, summary=kb.latest_summary(conn, cid) or child.result))
    return dict(summary=(run.summary if run else None) or payload.get('summary') or getattr(task, 'result', None),
                metadata=meta, children=children, errors=errors + failures(conn, task.id, ev.id),
                when_ts=(run.ended_at if run else None) or ev.created_at)
