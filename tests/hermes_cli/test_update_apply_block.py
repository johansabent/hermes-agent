"""Regression tests for the Contabo carried-checkout update apply lock."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest


def test_update_apply_block_message_reads_isolated_home(tmp_path, monkeypatch):
    from hermes_cli.config import update_apply_block_message

    marker = tmp_path / "UPDATE_BLOCKED"
    marker.write_text("managed replay required\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.delenv("HERMES_ALLOW_UPDATE", raising=False)
    monkeypatch.setattr("hermes_cli.config.Path.home", lambda: tmp_path.parent)

    assert update_apply_block_message() == "managed replay required"

    monkeypatch.setenv("HERMES_ALLOW_UPDATE", "yes")
    assert update_apply_block_message() is None


def test_cmd_update_check_remains_read_only_when_apply_is_blocked():
    from hermes_cli import main

    args = SimpleNamespace(check=True, plan=False, branch=None)
    with (
        patch("hermes_cli.config.is_managed", return_value=False),
        patch("hermes_cli.config.detect_install_method", return_value="git"),
        patch("hermes_cli.update_contract.evaluate_update_admission", return_value=None),
        patch("hermes_cli.config.update_apply_block_message", return_value="blocked") as block,
        patch.object(main, "_resolve_update_branch", return_value="main"),
        patch("hermes_cli.update_cmd._cmd_update_check") as check,
    ):
        main.cmd_update(args)

    check.assert_called_once_with(branch="main", branch_explicit=False)
    block.assert_not_called()


def test_cmd_update_apply_refuses_before_update_io():
    from hermes_cli import main

    args = SimpleNamespace(check=False, plan=False)
    with (
        patch("hermes_cli.config.is_managed", return_value=False),
        patch("hermes_cli.config.detect_install_method", return_value="git"),
        patch("hermes_cli.update_contract.evaluate_update_admission", return_value=None),
        patch("hermes_cli.config.update_apply_block_message", return_value="managed replay required"),
        patch.object(
            main,
            "_install_hangup_protection",
            side_effect=AssertionError("update I/O must not start"),
        ),
        pytest.raises(SystemExit) as exc_info,
    ):
        main.cmd_update(args)

    assert exc_info.value.code == 2


@pytest.mark.asyncio
async def test_dashboard_apply_refuses_without_spawning(monkeypatch, tmp_path):
    from hermes_cli.web_routers import actions

    monkeypatch.setattr(actions, "update_apply_block_message", lambda: "managed replay required")
    monkeypatch.setattr(actions, "_record_completed_action", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        actions,
        "_spawn_hermes_action",
        lambda *_args, **_kwargs: pytest.fail("blocked update must not spawn"),
    )

    result = await actions.update_hermes()

    assert result["ok"] is False
    assert result["error"] == "update_apply_blocked"
    assert result["pid"] is None


@pytest.mark.asyncio
async def test_dashboard_check_disables_apply_but_stays_read_only(monkeypatch):
    from hermes_cli.web_routers import actions

    monkeypatch.setattr(actions, "_dashboard_local_update_managed_externally", lambda: False)
    monkeypatch.setattr(actions, "detect_install_method", lambda _root: "git")
    monkeypatch.setattr(actions, "update_apply_block_message", lambda: "managed replay required")
    monkeypatch.setattr("hermes_cli.banner.check_for_updates", lambda: 2)
    monkeypatch.setattr("hermes_cli.banner.upstream_commits_behind", lambda: [])

    result = await actions.check_hermes_update()

    assert result["behind"] == 2
    assert result["can_apply"] is False
    assert result["update_command"] == "blocked: carried checkout"
    assert result["message"] == "managed replay required"
