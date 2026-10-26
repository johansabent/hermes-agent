"""Install-layout fixtures redirect ambient probes, not explicit test installs."""
import json
from pathlib import Path

import pytest


def test_running_checkout_probes_use_disposable_layout(_isolate_install_layout):
    from hermes_cli import _early_recovery
    from pm import environments

    root = Path(__file__).resolve().parents[1]
    layout = _isolate_install_layout
    assert _early_recovery._git_dir(root) == layout / ".git"
    assert not _early_recovery.restore_interrupted_pull(root)
    assert environments._payload_manifest(root) is None
    (layout.parent / "manifest.json").write_text(
        json.dumps({"repo": "repo", "store": "store"}), encoding="utf-8",
    )
    assert environments._payload_manifest(root)["store"] == "store"
    assert environments.store_root(root) == layout.parent / "store"


def test_explicit_temporary_installs_keep_real_probes(tmp_path):
    from hermes_cli import _early_recovery
    from pm import environments

    root = tmp_path / "explicit" / "repo"
    admin = tmp_path / "explicit-admin"
    root.mkdir(parents=True)
    admin.mkdir()
    (root / ".git").write_text(f"gitdir: {admin}\n", encoding="utf-8")
    assert _early_recovery._git_dir(root) == admin
    (root.parent / "manifest.json").write_text(
        json.dumps({"repo": "repo", "store": "own-store"}), encoding="utf-8",
    )
    assert environments._payload_manifest(root)["store"] == "own-store"
    assert environments.store_root(root) == root.parent / "own-store"


def test_layout_fixture_does_not_allow_real_home_io():
    # This deliberate forbidden metadata call must fail before any host I/O.
    with pytest.raises(AssertionError, match="file I/O against the REAL hermes home"):
        (Path.home() / ".hermes" / "install-layout-guard-probe").is_file()
