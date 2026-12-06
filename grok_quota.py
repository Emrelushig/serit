"""Grok Build included credits, via the official CLI's read-only ACP billing method."""
from __future__ import annotations

import copy
import datetime as dt
import json

import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
from typing import Any

import logpath
from opencode_usage import format_reset_display_tr

SOURCE = "Grok Build"
VERIFIED = "Grok Build aboneliği doğrulandı"
UNAVAILABLE = "Grok Build abonelik kotası alınamadı"
WINDOWS = {
    "USAGE_PERIOD_TYPE_WEEKLY": ("weekly", "Haftalık kalan"),
    "USAGE_PERIOD_TYPE_MONTHLY": ("monthly", "Aylık kalan"),
}
_cache_lock = threading.Lock()
_cached: tuple[float, dict[str, Any]] | None = None


def unavailable(status: str = UNAVAILABLE) -> dict[str, Any]:
    return {"quota_supported": False, "quota_windows": None, "quota_status": status}


def normalize_billing(data: Any, now: dt.datetime) -> dict[str, Any]:
    """Keep a verified active period even if the CLI omits the usage percentage."""
    config = data.get("config") if isinstance(data, dict) else None
    if not isinstance(config, dict):
        return unavailable()
    period = config.get("currentPeriod")
    used = config.get("creditUsagePercent")
    if not isinstance(period, dict):
        return unavailable()
    if used is not None and (type(used) not in (int, float) or not 0 <= used <= 100):
        return unavailable()
    period_type = period.get("type")
    spec = WINDOWS.get(period_type) if isinstance(period_type, str) else None
    reset = period.get("end")
    if spec is None or not isinstance(reset, str):
        return unavailable()
    try:
        expires = dt.datetime.fromisoformat(reset.replace("Z", "+00:00"))
        if expires.tzinfo is None or expires <= now:
            return unavailable()
    except (ValueError, TypeError, OverflowError):
        return unavailable()
    key, label = spec
    remaining = None if used is None else 100.0 - used
    return {
        "quota_supported": True,
        "quota_source": SOURCE,
        "quota_status": (
            "Grok Build kullanım yüzdesi bildirilmedi"
            if used is None else "Canlı abonelik kotası · Grok Build"
        ),
        "fetched_at": now.timestamp(),
        "auth_status": VERIFIED,
        "quota_windows": {key: {
            "label": label,
            "used_percent": used,
            "remaining_percent": remaining,
            "reset_at": reset,
            "reset_display": format_reset_display_tr(expires, now),
            "status": "percentage_not_reported" if used is None else "ok",
            "disabled": False,
        }},
    }


def window(data: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    raw = data.get("quota_windows")
    if not data.get("quota_supported") or not isinstance(raw, dict):
        return None
    without_percentage = None
    for name, _ in WINDOWS.values():
        win = raw.get(name)
        if isinstance(win, dict):
            percent = win.get("remaining_percent")
            if type(percent) in (float, int) and 0 <= percent <= 100:
                return name, win
            if percent is None and win.get("status") == "percentage_not_reported" and without_percentage is None:
                without_percentage = (name, win)
    return without_percentage


def _local_home() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "hermes"


def resolve_cli() -> Path | None:
    for p in (_local_home() / "integrations/grok-build/grok.exe", Path.home() / ".grok/bin/grok.exe"):
        if p.is_file():
            return p
    lookup = shutil.which("grok")
    if lookup and Path(lookup).suffix.lower() in (".exe", ""):
        return Path(lookup)
    return None


def _get_billing(exe: Path) -> dict[str, Any]:
    if logpath.is_running_under_test():
        return {}
    # Avoid inheriting API-key/alternate endpoint overrides. CLI manages its own OAuth.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("XAI_", "GROK_"))}
    env["GROK_DISABLE_AUTOUPDATER"] = "1"
    cwd = _local_home() / "cache/scratch/grok-billing-work"
    cwd.mkdir(parents=True, exist_ok=True)
    messages: queue.Queue = queue.Queue()
    timeout_at = time.monotonic() + 19.0
    with subprocess.Popen([str(exe), "agent", "stdio"], cwd=cwd, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        def reader() -> None:
            try:
                while line := proc.stdout.readline(512 * 1024):
                    if not line.endswith("\n"):
                        break
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and "id" in msg:
                        messages.put(msg)
            finally:
                messages.put(None)

        def rpc(i: int, method: str, params: dict) -> dict:
            proc.stdin.write(json.dumps({"jsonrpc":"2.0", "id":i, "method":method, "params":params}) + "\n")
            proc.stdin.flush()
            while True:
                remaining = timeout_at - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                msg = messages.get(timeout=remaining)
                if msg is None:
                    raise EOFError
                if msg.get("id") == i:
                    return msg

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        try:
            init = rpc(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            if not isinstance(init.get("result"), dict):
                return {}
            response = rpc(2, "_x.ai/billing", {})
            result = response.get("result")
            return result if isinstance(result, dict) else {}
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
            thread.join(timeout=1)


def read_quota(*, now: dt.datetime | None = None, force: bool = False) -> dict[str, Any]:
    """Poll through a background worker; never retain a value across its reset time."""
    global _cached
    if logpath.is_running_under_test():
        return unavailable()
    now = now or dt.datetime.now().astimezone()
    with _cache_lock:
        if _cached is not None and not force and time.monotonic() < _cached[0]:
            data = copy.deepcopy(_cached[1])
            if data.get("quota_supported"):
                data["quota_cached"] = True
            return data
        try:
            exe = resolve_cli()
            if exe is None:
                data = unavailable("Grok Build kurulu değil")
            else:
                data = normalize_billing(_get_billing(exe), now)
        except (OSError, ValueError, EOFError, queue.Empty, subprocess.SubprocessError):
            data = unavailable()
        found = window(data)
        delay = 40.0
        if found:
            end = dt.datetime.fromisoformat(found[1]["reset_at"].replace("Z", "+00:00"))
            if found[1]["remaining_percent"] is not None:
                delay = 180.0
            delay = max(0.0, min(delay, end.timestamp() - time.time()))
        _cached = (time.monotonic() + delay, data)
        return copy.deepcopy(data)
