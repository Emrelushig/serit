"""ChatGPT (Codex) abonelik kotası — Hermes'in resmi `hermes usage` komutundan, salt okunur.

Şerit token'a dokunmaz: Hermes'in kendi `hermes usage --provider openai-codex --json`
çıktısını okur ve Claude kartıyla aynı sözlük şeklini döndürür:
    session / week          -> KULLANILAN yüzde (0-100) ya da None
    session_reset / week_reset -> ISO zaman
    plan, source, fetched_at (epoch), err (yalnız hata varsa)
Veri yoksa yüzde uydurulmaz; halka nötr kalır (\"—\" politikası).
"""
from __future__ import annotations

import json
import datetime as dt
import math
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import logpath

PROVIDER = "openai-codex"
SOURCE_LABEL = "OpenAI · Hermes Codex girişi"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
TIMEOUT_S = 25.0


def resolve_hermes_exe() -> Optional[Path]:
    env = os.environ.get("HERMES_EXE")
    if env and Path(env).is_file():
        return Path(env)
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "hermes"
    for cand in (
        base / "hermes-agent" / ".hermes" / "bin" / "hermes.exe",
        base / "bin" / "hermes.exe",
        base / "hermes-agent" / ".venv" / "Scripts" / "hermes.exe",
        base / "hermes-agent" / "venv" / "Scripts" / "hermes.exe",
    ):
        if cand.is_file():
            return cand
    which = shutil.which("hermes")
    return Path(which) if which else None


def _pct(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return max(0.0, min(100.0, round(f, 1)))


def _find_window(windows: List[Dict[str, Any]], *names: str) -> Dict[str, Any]:
    for w in windows:
        lbl = str(w.get("label") or "").strip().casefold()
        if lbl in names:
            return w
    return {}


def parse_usage(doc: Any) -> Dict[str, Any]:
    """`hermes usage --json` belgesini kart sözleşmesine çevirir (saf fonksiyon, test edilir)."""
    now = time.time()
    if not isinstance(doc, dict):
        return {"err": "ChatGPT kullanım verisi okunamadı", "source": SOURCE_LABEL, "fetched_at": now}
    reason = doc.get("unavailable_reason")
    windows = [w for w in (doc.get("windows") or []) if isinstance(w, dict)]
    if reason or not windows:
        return {"err": str(reason or "ChatGPT kota penceresi yok"), "source": SOURCE_LABEL,
                "plan": str(doc.get("plan") or ""), "fetched_at": now}
    s = _find_window(windows, "session", "5h", "5 hour", "five_hour", "primary")
    w = _find_window(windows, "weekly", "week", "secondary")
    def _win_used(win: Dict[str, Any]) -> Optional[float]:
        if not win:
            return None
        u = _pct(win.get("used_percent"))
        if u is not None:
            return u
        rem = _pct(win.get("remaining_percent"))
        if rem is not None:
            return round(max(0.0, min(100.0, 100.0 - rem)), 1)
        return None

    out: Dict[str, Any] = {
        "brand": "chatgpt",
        "plan": str(doc.get("plan") or ""),
        "source": SOURCE_LABEL,
        "session": _win_used(s),
        "week": _win_used(w),
        "session_reset": str(s.get("resets_at") or "") if s else "",
        "week_reset": str(w.get("resets_at") or "") if w else "",
        "fetched_at": now,
    }
    if out["session"] is None and out["week"] is None:
        out["err"] = "ChatGPT kota yüzdesi yok"
    return out


def read_codex_quota(home: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Read only recent token_count quota snapshots, never prompts or credentials.

    Bounded to 12 recent files / 2 MiB tails. Expired windows stay unknown rather
    than being presented as a freshly reset zero. CODEX_HOME selects the account.
    """
    root = (home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")) / "sessions"
    now = time.time()
    best = None
    try:
        days = sorted(root.glob("*/*/*"), reverse=True)[:7]
        files = sorted((p for day in days for p in day.glob("*.jsonl")),
                       key=lambda p: p.stat().st_mtime, reverse=True)[:12]
        for path in files:
            try:
                with path.open("rb") as stream:
                    stream.seek(max(0, path.stat().st_size - 2 * 1024 * 1024))
                    lines = stream.read().splitlines()
                for line in reversed(lines):
                    if b'"rate_limits"' not in line:
                        continue
                    try:
                        event = json.loads(line)
                        payload = event.get("payload") or {}
                        rates = payload.get("rate_limits") or {}
                        if event.get("type") != "event_msg" or payload.get("type") != "token_count":
                            continue
                        if rates.get("limit_id", "codex") != "codex":
                            continue
                        stamp = dt.datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).timestamp()
                        if not 0 <= now - stamp <= 7 * 86400:
                            continue
                        windows = []
                        for key, label, minutes in (("primary", "session", 300), ("secondary", "weekly", 10080)):
                            win = rates.get(key) or {}
                            if win.get("window_minutes") != minutes:
                                continue
                            reset = float(win.get("resets_at") or 0)
                            if reset <= now:
                                continue
                            windows.append({"label": label, "used_percent": win.get("used_percent"),
                                            "resets_at": dt.datetime.fromtimestamp(reset, dt.timezone.utc).isoformat()})
                        parsed = parse_usage({"windows": windows, "plan": rates.get("plan_type")})
                        if parsed.get("err"):
                            continue
                        parsed.update(source="Codex · yerel kota kaydı", observed_at=stamp,
                                      stale=now - stamp > 300)
                        if best is None or stamp > best["observed_at"]:
                            best = parsed
                        break
                    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
                        continue
            except OSError:
                continue
    except OSError:
        return None
    return best


def fetch_usage() -> Dict[str, Any]:
    if logpath.is_running_under_test():
        return {"err": "Test ortamında canlı kota sorgusu kapalı", "source": SOURCE_LABEL,
                "fetched_at": time.time()}
    local = read_codex_quota()
    # A current local snapshot avoids starting the CLI on the critical startup path.
    if local is not None and not local["stale"]:
        return local
    result = _fetch_hermes_usage()
    if result.get("err") and local is not None:
        local["last_error"] = result["err"]
        return local
    return result


def _fetch_hermes_usage() -> Dict[str, Any]:
    if logpath.is_running_under_test():
        return {"err": "Test ortamında canlı kota sorgusu kapalı", "source": SOURCE_LABEL,
                "fetched_at": time.time()}
    exe = resolve_hermes_exe()
    if exe is None:
        return {"err": "hermes komutu bulunamadı", "source": SOURCE_LABEL, "fetched_at": time.time()}
    try:
        proc = subprocess.run(
            [str(exe), "usage", "--provider", PROVIDER, "--json"],
            capture_output=True, timeout=TIMEOUT_S, creationflags=CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return {"err": "hermes usage zaman aşımı", "source": SOURCE_LABEL, "fetched_at": time.time()}
    except OSError as exc:
        return {"err": f"hermes çalıştırılamadı: {exc.__class__.__name__}", "source": SOURCE_LABEL,
                "fetched_at": time.time()}
    raw = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    try:
        doc = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        doc = None
    if doc is None:
        return {"err": f"hermes usage çıktısı okunamadı (kod {proc.returncode})", "source": SOURCE_LABEL,
                "fetched_at": time.time()}
    return parse_usage(doc)
