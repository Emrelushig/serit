"""Central path resolution for Şerit dock logs and caches.

Avoids polluting user data files during test runs or when environment
variables override destinations.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

DEFAULT_CACHE_DIR = Path(__file__).resolve().parent
DEFAULT_LOG_PATH = DEFAULT_CACHE_DIR / "serit.log"
# Gerçek log ve önbelleğe yalnız kurulu barın kendisi ve bekçisi yazar. Deneme betikleri, ajan
# kopyaları (worktree) ve "python -c" yoklamaları geçici dosyaya yazar (v23: bir ajan betiği gerçek
# log'a hata satırı düşürmüştü).
PRODUCTION_ENTRY_POINTS = frozenset({"serit_v5.pyw", "serit_bekci.pyw"})

_UNDER_TEST_CACHE: dict[tuple[Optional[str], Optional[str]], bool] = {}
_PROD_CACHE: dict[Optional[str], bool] = {}


def is_running_under_test() -> bool:
    """Return True if running inside pytest or a test script."""
    if "pytest" in sys.modules:
        return True
    env_test = os.environ.get("SERIT_TEST")
    if env_test == "1":
        return True
    main_mod = sys.modules.get("__main__")
    main_file = getattr(main_mod, "__file__", None) if main_mod else None
    cache_key = (env_test, main_file if isinstance(main_file, str) else None)
    cached = _UNDER_TEST_CACHE.get(cache_key)
    if cached is not None:
        return cached

    result = False
    if isinstance(main_file, str) and main_file:
        norm = main_file.replace("\\", "/").lower()
        parts = [p for p in norm.split("/") if p]
        if "tests" in parts or any(p.startswith("test_") or p.endswith("_test.py") for p in parts):
            result = True
        else:
            try:
                main_path = Path(main_file).resolve()
                if "tests" in main_path.parts:
                    result = True
            except Exception:
                result = False
    _UNDER_TEST_CACHE[cache_key] = result
    return result


def is_production_process(main_file: Optional[str] = None) -> bool:
    """Return whether the entry point belongs to this Şerit installation."""
    if main_file is None:
        main_mod = sys.modules.get("__main__")
        main_file = getattr(main_mod, "__file__", None) if main_mod else None
    if not isinstance(main_file, str) or not main_file:
        return False
    cached = _PROD_CACHE.get(main_file)
    if cached is not None:
        return cached
    try:
        mp = Path(main_file).resolve()
        res = mp.name.lower() in PRODUCTION_ENTRY_POINTS and mp.parent == DEFAULT_CACHE_DIR.resolve()
    except Exception:
        res = False
    _PROD_CACHE[main_file] = res
    return res


def get_log_path() -> Path:
    """Return path to serit.log (or test / dev redirect)."""
    env_log = os.environ.get("SERIT_LOG")
    if env_log:
        return Path(env_log)
    if is_running_under_test():
        return Path(tempfile.gettempdir()) / "serit-test.log"
    if not is_production_process():
        return Path(tempfile.gettempdir()) / "serit-dev.log"
    return DEFAULT_LOG_PATH


def get_claude_cache_path() -> Path:
    """Return path to claude_cache.json (or test redirect)."""
    env_dir = os.environ.get("SERIT_CACHE_DIR")
    if env_dir:
        return Path(env_dir) / "claude_cache.json"
    if is_running_under_test():
        return Path(tempfile.gettempdir()) / "claude_cache.json"
    if not is_production_process():
        return Path(tempfile.gettempdir()) / "serit-dev-claude_cache.json"
    return DEFAULT_CACHE_DIR / "claude_cache.json"


def get_cache_file(name: str) -> Path:
    """Return path to a small cache file (e.g. ag_argon_cache.json) with the same test/dev redirects."""
    env_dir = os.environ.get("SERIT_CACHE_DIR")
    if env_dir:
        return Path(env_dir) / name
    if is_running_under_test():
        return Path(tempfile.gettempdir()) / f"serit-test-{name}"
    if not is_production_process():
        return Path(tempfile.gettempdir()) / f"serit-dev-{name}"
    return DEFAULT_CACHE_DIR / name


def write_clean_exit_marker(app_dir: Path) -> bool:
    """Bekçiye "isteyerek kapandım" işareti yaz (yalnız gerçek kurulu bar yazar).

    Test, önizleme, worktree kopyası ve "python -c" süreçleri hiçbir şey yazmaz; böylece
    kurulu Şerit’in .clean_exit işareti asla yanlışlıkla oluşmaz. İçerik: pid, ppid (venv
    başlatıcısı = bekçinin izlediği pid) ve zaman. Atomik yazılır (tmp + os.replace).
    """
    try:
        if is_running_under_test() or not is_production_process():
            return False
        target = Path(app_dir) / ".clean_exit"
        tmp = target.with_name(target.name + ".tmp")
        payload = {"pid": os.getpid(), "ppid": os.getppid(), "t": time.time()}
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, target)
        return True
    except Exception:
        return False


LOG_PATH: Path = get_log_path()
CLAUDE_CACHE: Path = get_claude_cache_path()
CLAUDE_CACHE_PATH: Path = CLAUDE_CACHE
