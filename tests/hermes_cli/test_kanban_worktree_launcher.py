"""Workers must boot the dispatcher's install, not a Hermes checkout in their cwd.

The install-owned launcher is trusted; an arbitrary PATH shim is not (#111569).
The module fallback must suppress Python's implicit cwd before its pinned tree.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from gateway import run as gateway_run
from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_dispatch as dispatch


@pytest.fixture
def checkout_pair(tmp_path, monkeypatch):
    parent = tmp_path / "install"
    workspace = parent / ".worktrees" / "task"
    for tree in (parent, workspace):
        package = tree / "hermes_cli"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        probe = (
            "import json, os, pathlib, hermes_cli\n"
            "print(json.dumps({'tree': str(pathlib.Path(hermes_cli.__file__).parent.parent), "
            "'cwd': os.getcwd(), 'terminal_cwd': os.environ.get('TERMINAL_CWD')}))\n"
        )
        (package / "main.py").write_text(probe, encoding="utf-8")
        (package / "kanban_worker_client.py").write_text(probe, encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv("HERMES_BIN", raising=False)
    monkeypatch.setattr(dispatch, "__file__", str(parent / "hermes_cli" / "kanban_db_dispatch.py"))
    return parent, workspace


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("surface", ["kanban", "gateway"])
def test_install_launcher_beats_path_and_workspace(checkout_pair, monkeypatch, surface):
    from hermes_cli._launchers import _mint_shell_launcher

    parent, workspace = checkout_pair
    script = (
        f"import sys, runpy; sys.path.insert(0, {str(parent)!r}); "
        "runpy.run_module('hermes_cli.main', run_name='__main__')"
    )
    launcher_dir = parent / ".hermes" / "bin"
    launcher_dir.mkdir(parents=True)
    launcher = _mint_shell_launcher("hermes", launcher_dir, Path(sys.executable), script)
    assert launcher is not None
    # Both cwd and PATH offer another executable, neither of which is the install.
    planted = workspace / ".hermes" / "bin" / "hermes"
    planted.parent.mkdir(parents=True)
    planted.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
    planted.chmod(0o755)
    monkeypatch.setenv("PATH", str(planted.parent))
    monkeypatch.chdir(workspace)
    if surface == "gateway":
        monkeypatch.setattr(gateway_run, "__file__", str(parent / "gateway" / "run.py"))
        argv = gateway_run._resolve_hermes_bin()
    else:
        argv = dispatch._resolve_hermes_argv()
    assert argv == [str(launcher)]
    result = subprocess.run(argv, cwd=workspace, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["tree"] == str(parent)
    # An explicit user override still outranks the install-owned launcher.
    if surface == "kanban":
        monkeypatch.setenv("HERMES_BIN", str(planted))
        assert dispatch._resolve_hermes_argv() == [str(planted)]


@pytest.mark.parametrize("launcher_state", ["absent", "non_executable"])
def test_module_worker_imports_running_tree_from_worktree(checkout_pair, monkeypatch, launcher_state):
    parent, workspace = checkout_pair
    if launcher_state == "non_executable":
        launcher = parent / ".hermes" / "bin" / "hermes"
        launcher.parent.mkdir(parents=True)
        launcher.write_text("not executable\n", encoding="utf-8")
        launcher.chmod(0o644)
        if os.access(launcher, os.X_OK):
            pytest.skip("filesystem does not support non-executable files")
    # Do not inherit an opt-in safe-path setting: the dispatcher must supply it.
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setattr(dispatch, "_safe_which_no_cwd", lambda _name: "/planted/hermes")
    monkeypatch.setattr("shutil.which", lambda _name: "/planted/hermes")
    captured = {}

    class FakePopen:
        pid = 4242

        def __init__(self, cmd, **kwargs):
            captured.update(cmd=cmd, env=kwargs["env"], cwd=kwargs["cwd"])

    task = kb.Task(
        id="t_import_tree", title="import tree", body=None, assignee="worker", status="ready",
        priority=0, created_by=None, created_at=0, started_at=None, completed_at=None,
        workspace_kind="worktree", workspace_path=str(workspace), claim_lock=None,
        claim_expires=None, tenant=None, branch_name=None,
    )
    with monkeypatch.context() as spawn_patch:
        spawn_patch.setattr(subprocess, "Popen", FakePopen)
        dispatch._default_spawn(task, str(workspace))
    assert captured["cmd"] == [sys.executable, "-m", "hermes_cli.kanban_worker_client"]
    assert captured["env"]["PYTHONSAFEPATH"] == "1"
    assert captured["env"]["PYTHONPATH"].split(os.pathsep)[0] == str(parent)
    result = subprocess.run(
        captured["cmd"], cwd=captured["cwd"], env=captured["env"],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "tree": str(parent), "cwd": str(workspace), "terminal_cwd": str(workspace),
    }


def test_safe_module_import_keeps_file_tools_anchored(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    # A task's cwd offers both a competing entry module and a competing tools
    # package. Execute the real dispatch env, not a hand-built approximation.
    for name in ("hermes_cli", "tools"):
        package = workspace / name
        package.mkdir()
        (package / "__init__.py").write_text("raise RuntimeError('workspace imported')\n", encoding="utf-8")
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setenv("TERMINAL_ENV", "local")
    captured = {}

    class FakePopen:
        pid = 4242

        def __init__(self, cmd, **kwargs):
            captured.update(cmd=cmd, env=kwargs["env"], cwd=kwargs["cwd"])

    task = kb.Task(
        id="t_file_tools", title="file tools", body=None, assignee="worker", status="ready",
        priority=0, created_by=None, created_at=0, started_at=None, completed_at=None,
        workspace_kind="worktree", workspace_path=str(workspace), claim_lock=None,
        claim_expires=None, tenant=None, branch_name=None,
    )
    with monkeypatch.context() as spawn_patch:
        spawn_patch.setattr(subprocess, "Popen", FakePopen)
        dispatch._default_spawn(task, str(workspace))
    assert captured["cmd"] == [sys.executable, "-m", "hermes_cli.kanban_worker_client"]
    # Import the actual worker client (without contacting an owner), and the
    # actual file resolver under exactly the env/cwd used to spawn that client.
    result = subprocess.run(
        [sys.executable, "-c",
         "import json, hermes_cli.kanban_worker_client as worker; "
         "from tools.file_tools_paths import _resolve_base_dir; "
         "print(json.dumps([worker.__file__, str(_resolve_base_dir())]))"],
        cwd=captured["cwd"], env=captured["env"], capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    worker_file, base_dir = json.loads(result.stdout)
    assert Path(worker_file).resolve() == Path(dispatch.__file__).parent / "kanban_worker_client.py"
    assert base_dir == str(workspace)
