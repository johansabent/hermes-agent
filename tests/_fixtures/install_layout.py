"""Keep install-adjacent boot probes out of the operator's checkout metadata."""
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_install_layout(tmp_path, monkeypatch):
    # HERMES_HOME does not own Git's worktree admin dir or a sealed payload's
    # sibling manifest. Redirect only this running checkout's probes; explicit
    # temporary repositories/payloads in tests retain the real implementations.
    from hermes_cli import _early_recovery
    from hermes_cli import _launchers
    from pm import environments

    project_root = Path(__file__).resolve().parents[2]
    isolated_root = tmp_path / "install-layout" / "repo"
    (isolated_root / ".git").mkdir(parents=True)
    git_dir = _early_recovery._git_dir
    payload_manifest = environments._payload_manifest
    store_root = environments.store_root

    def isolated_git_dir(root):
        if Path(root).resolve() == project_root:
            return isolated_root / ".git"
        return git_dir(root)

    def isolated_payload_manifest(root):
        if Path(root).resolve() == project_root:
            root = isolated_root
        return payload_manifest(root)

    def isolated_store_root(root, *, honor_runtime_override=True):
        # Store lookup also walks ancestor install stamps, beyond the sibling
        # manifest. Run that whole lookup against the disposable layout.
        if Path(root).resolve() == project_root:
            root = isolated_root
        return store_root(root, honor_runtime_override=honor_runtime_override)

    monkeypatch.setattr(_early_recovery, "_git_dir", isolated_git_dir)
    monkeypatch.setattr(environments, "_payload_manifest", isolated_payload_manifest)
    monkeypatch.setattr(environments, "store_root", isolated_store_root)
    monkeypatch.setattr(_launchers, "store_root", isolated_store_root)
    return isolated_root
