"""Email task creation must not implicitly subscribe the human's reply thread."""
from unittest.mock import Mock

import pytest

from tools import kanban_tools as kt


@pytest.mark.parametrize("platform,chat_id,thread_id", [
    ("email", "person@example.com", None),
    ("inkbox", "contact-id", "email:thread-1"),
    ("inkbox", "email:thread-1", None),
])
def test_email_creation_does_not_auto_subscribe(monkeypatch, platform, chat_id, thread_id):
    monkeypatch.setattr(kt, "load_config", lambda: {})
    monkeypatch.setattr(kt, "_resolve_notify_target", lambda: {
        "platform": platform, "chat_id": chat_id, "thread_id": thread_id,
    })
    from hermes_cli import kanban_db_notify as notify
    add = Mock()
    monkeypatch.setattr(notify, "add_notify_sub", add)
    monkeypatch.setattr(notify, "list_notify_subs", lambda *_: [])
    assert kt._maybe_auto_subscribe(object(), "task") is False
    add.assert_not_called()


@pytest.mark.parametrize("thread_id", [None, "imessage:conversation", "call:123"])
def test_non_email_creation_keeps_auto_subscription(monkeypatch, thread_id):
    monkeypatch.setattr(kt, "load_config", lambda: {})
    target = {"platform": "inkbox", "chat_id": "contact-id", "thread_id": thread_id}
    monkeypatch.setattr(kt, "_resolve_notify_target", lambda: target)
    from hermes_cli import kanban_db_notify as notify
    add = Mock()
    monkeypatch.setattr(notify, "add_notify_sub", add)
    monkeypatch.setattr(notify, "list_notify_subs", lambda *_: [])
    assert kt._maybe_auto_subscribe(object(), "task") is True
    add.assert_called_once_with(add.call_args.args[0], task_id="task", **target)
