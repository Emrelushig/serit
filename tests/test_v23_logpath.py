"""test_v23_logpath.py - gerçek serit.log / claude_cache.json'a yalnız kurulu bar ve bekçisi yazar (v23).

Zero side effects: only path decisions are checked; no file is written.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))

import logpath  # noqa: E402


def test_production_entry_points() -> None:
    assert logpath.is_production_process(str(APP_DIR / "serit_v5.pyw"))
    assert logpath.is_production_process(str(APP_DIR / "serit_bekci.pyw"))
    assert logpath.is_production_process(str(APP_DIR / "Serit_V5.pyw").swapcase())


def test_everything_else_is_not_production() -> None:
    temp = tempfile.gettempdir()
    for f in (
        os.path.join(temp, "serit-oc23-opt", "serit_v5.pyw"),   # ajan kopyası
        os.path.join(temp, "bench.py"),                           # deneme betiği
        "D:/Apps/serit/tests/test_x.py",
        "D:/Apps/serit/settings_window.py",
        "",
        None,
    ):
        assert not logpath.is_production_process(f) if f is not None else True, f


def test_paths_in_this_test_process() -> None:
    """Bu süreç tests/ altında: log ve önbellek gerçek dosyalara gitmez."""
    with patch.dict(os.environ):
        os.environ.pop("SERIT_LOG", None)
        os.environ.pop("SERIT_CACHE_DIR", None)
        assert logpath.get_log_path() != logpath.DEFAULT_LOG_PATH
        assert logpath.get_claude_cache_path() != logpath.DEFAULT_CACHE_DIR / "claude_cache.json"


def test_dev_script_redirect() -> None:
    """tests/ dışındaki bir betik (ajan yoklaması) de gerçek log'a yazmaz."""
    # Pytest'in yüklü olmadığı gerçek bir geliştirme sürecini çalıştır.
    env = os.environ.copy()
    for name in ("SERIT_LOG", "SERIT_CACHE_DIR", "SERIT_TEST", "PYTHONOPTIMIZE"):
        env.pop(name, None)
    probe = '''
import os
import tempfile
from pathlib import Path

import logpath

__file__ = str(Path.cwd() / "probe.py")
assert not logpath.is_running_under_test()
assert logpath.get_log_path().name == "serit-dev.log"
assert logpath.get_claude_cache_path().name == "serit-dev-claude_cache.json"

__file__ = str(Path.cwd() / "serit_v5.pyw")
assert logpath.get_log_path() == logpath.DEFAULT_LOG_PATH
assert logpath.get_claude_cache_path() == logpath.DEFAULT_CACHE_DIR / "claude_cache.json"

os.environ["SERIT_LOG"] = os.path.join(tempfile.gettempdir(), "x.log")
assert logpath.get_log_path().name == "x.log"
'''
    result = subprocess.run(
        [sys.executable, "-c", probe], cwd=APP_DIR, env=env,
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr


def run_all() -> None:
    for fn in (test_production_entry_points, test_everything_else_is_not_production,
               test_paths_in_this_test_process, test_dev_script_redirect):
        fn()
        print(f"  [PASS] {fn.__name__}")
    print("ALL TEST_V23_LOGPATH TESTS PASSED")


if __name__ == "__main__":
    run_all()
