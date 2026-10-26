"""A verification run can leave its candidate tree free of runner writes."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.mark.platforms("posix")
def test_readonly_runner_preserves_bytecode_and_duration_caches(tmp_path):
    source = Path(__file__).resolve().parents[2]
    root = tmp_path / "candidate"
    scripts = root / "scripts"
    (scripts / "ci").mkdir(parents=True)
    for relative in ("run_tests.sh", "run_tests_parallel.py", "_activation.sh", "ci/list_os_marked_tests.py"):
        shutil.copy2(source / "scripts" / relative, scripts / relative)
    case = root / "test_readonly_probe.py"
    case.write_text(
        "import os, sys\n"
        "def test_no_bytecode():\n"
        "    assert sys.dont_write_bytecode\n"
        "    assert os.environ['PYTHONDONTWRITEBYTECODE'] == '1'\n",
        encoding="utf-8",
    )
    cache = root / "test_durations.json"
    cache.write_text('{}\n', encoding="utf-8")
    before = cache.stat().st_mtime_ns
    env = {**os.environ, "HERMES_PYTHON": sys.executable, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("__HERMES_ACTIVATED", None)
    result = subprocess.run(
        ["bash", str(scripts / "run_tests.sh"), "-j", "1", "--file-retries", "0",
         "--no-duration-cache", str(case), "-p", "no:cacheprovider"],
        cwd=root, env=env, capture_output=True, text=True, timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 tests passed" in result.stdout
    assert "pre-compiling bytecode" not in result.stdout
    assert cache.read_text(encoding="utf-8") == '{}\n'
    assert cache.stat().st_mtime_ns == before
    assert not list(root.rglob("__pycache__"))
    assert not list(root.rglob(".pytest_cache"))
