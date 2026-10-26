"""Actual CLI parser and dashboard route provision the same default target."""
import argparse
import importlib.util
from pathlib import Path
import sys

from hermes_cli import kanban as cli, kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as kbn
from hermes_cli.config import atomic_config_write
from hermes_constants import get_hermes_home, set_hermes_home_override, reset_hermes_home_override


def configure(home, target, owner):
    atomic_config_write(home / 'config.yaml', {'kanban': {
        'default_telegram_chat_id': target, 'default_telegram_profile': owner}})


def test_cli_parser_provisions_without_gateway_origin(monkeypatch, capsys):
    monkeypatch.delenv('HERMES_KANBAN_DB', raising=False)
    configure(get_hermes_home(), 'cli-target', 'default')
    parser = argparse.ArgumentParser()
    cli.build_parser(parser.add_subparsers())
    args = parser.parse_args(['kanban', 'create', 'Report from CLI', '--assignee', 'worker'])
    assert cli._cmd_create(args) == 0
    capsys.readouterr()
    with kbc.connect_closing() as conn:
        task = kb.list_tasks(conn)[-1]
        assert kbn.list_notify_subs(conn, task.id)[0]['chat_id'] == 'cli-target'


def test_dashboard_route_provisions_without_tool_or_gateway_origin(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.delenv('HERMES_KANBAN_DB', raising=False)
    configure(get_hermes_home(), 'dashboard-target', 'default')
    path = Path(__file__).resolve().parents[2] / 'plugins/kanban/dashboard/plugin_api.py'
    spec = importlib.util.spec_from_file_location('kanban_report_surface_test_api', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    app = FastAPI()
    app.include_router(module.router)
    with TestClient(app) as client:
        result = client.post('/tasks', json={'title': 'Report from dashboard', 'assignee': 'worker'})
    assert result.status_code == 200, result.text
    with kbc.connect_closing() as conn:
        task = kb.list_tasks(conn)[-1]
        assert kbn.list_notify_subs(conn, task.id)[0]['chat_id'] == 'dashboard-target'


def test_creator_profiles_do_not_inherit_launch_target(tmp_path):
    for owner in ('alpha', 'beta'):
        home = tmp_path / 'profiles' / owner
        configure(home, f'{owner}-target', owner)
        token = set_hermes_home_override(home)
        try:
            with kbc.connect_closing(tmp_path / f'{owner}.db') as conn:
                tid = kb.create_task(conn, title='Owned creation', assignee='worker')
                subs = kbn.list_notify_subs(conn, tid)
                assert [(s['chat_id'], s['notifier_profile']) for s in subs] == [(f'{owner}-target', owner)]
        finally:
            reset_hermes_home_override(token)
