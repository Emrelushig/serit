"""work_sources.py - Read-only, worker-thread-safe data fetchers for Şerit dock cards.

Data fetchers:
1) fetch_mail_waiting: Waiting email summary from Hermes cron scans (TEAM, Kişisel, Studio).
2) fetch_antigravity: Antigravity model quota usage and reset windows.
3) fetch_dikte_status: Dikte voice app status ('idle', 'recording', 'transcribing').

Shared helpers:
- tr_relative_hours(h): '13 g' / '5 sa' / '40 dk'
- tr_days_left(n): 'bugün' / 'yarın' / '4 gün' / 'gecikti 2 gün'
- tr_short_date(date): '31 Eki Cum'
- tr_reset_time(val): '29 Eki Per 16:40'
"""

import copy
import datetime as dt
import email.utils
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    import sources
except ImportError:
    sources = None

try:
    import dock_cards
except ImportError:
    dock_cards = None


def _log_err(source: str, exc: Exception) -> None:
    """Log an exception through sources.log_err if available, never raising."""
    if sources is not None and hasattr(sources, "log_err"):
        try:
            sources.log_err(source, exc)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Path & Environment Defaults (Overridable via env or module vars for tests)
# ---------------------------------------------------------------------------
DEFAULT_HERMES_BASE = Path(os.environ.get("HERMES_BASE") or Path.home() / "AppData" / "Local" / "hermes")
SERIT_DIR = Path(os.environ.get("SERIT_DIR", str(Path(__file__).resolve().parent)))


def resolve_hermes_python(base_dir: Optional[Union[str, Path]] = None) -> Path:
    """Resolve Python executable for Hermes/Serit helpers (.venv -> venv -> serit .venv -> sys.executable)."""
    env_py = os.environ.get("HERMES_PYTHON")
    if env_py:
        return Path(env_py)
    base = Path(base_dir or DEFAULT_HERMES_BASE)
    for cand in (
        base / "hermes-agent" / ".venv" / "Scripts" / "python.exe",
        base / "hermes-agent" / "venv" / "Scripts" / "python.exe",
        SERIT_DIR / ".venv" / "Scripts" / "python.exe",
        Path(sys.executable),
    ):
        if cand.is_file():
            return cand
    return base / "hermes-agent" / ".venv" / "Scripts" / "python.exe"


def resolve_hermes_exe(base_dir: Optional[Union[str, Path]] = None) -> Optional[Path]:
    """Locate official `hermes` CLI binary for read-only usage queries."""
    env_exe = os.environ.get("HERMES_EXE")
    if env_exe and Path(env_exe).is_file():
        return Path(env_exe)
    base = Path(base_dir or DEFAULT_HERMES_BASE)
    for cand in (base / "bin" / "hermes.exe", base / "bin" / "hermes"):
        if cand.is_file():
            return cand
    which = shutil.which("hermes")
    return Path(which) if which else None


HERMES_PYTHON = resolve_hermes_python()

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

TR_MONTHS = ["", "Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
TR_WEEKDAYS = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]

# Account configurations for waiting mail
MAIL_ACCOUNT_CONFIGS = [
    ("team", "TEAM", "team.json"),
    ("personalmail", "Kişisel", "personalmail.json"),
    ("studio", "Studio", "studio.json"),
]


# ---------------------------------------------------------------------------
# Shared Formatting Helpers
# ---------------------------------------------------------------------------
def tr_relative_hours(h: Any) -> str:
    """Format elapsed hours into Turkish relative duration string.

    Examples:
        >= 24 h -> '13 g'
        1..23 h -> '5 sa'
        < 1 h   -> '40 dk'
    """
    if h is None:
        return ""
    try:
        val = float(h)
    except (ValueError, TypeError):
        return ""
    if val >= 24:
        return f"{int(val // 24)} g"
    if val >= 1:
        return f"{int(val)} sa"
    if val > 0:
        return f"{max(1, int(round(val * 60)))} dk"
    return "0 dk"


def tr_days_left(n: Any) -> str:
    """Format days remaining into Turkish relative day label.

    Examples:
        0 -> 'bugün'
        1 -> 'yarın'
        4 -> '4 gün'
        -2 -> 'gecikti 2 gün'
    """
    if n is None:
        return ""
    try:
        val = int(round(float(n)))
    except (ValueError, TypeError):
        return ""
    if val == 0:
        return "bugün"
    if val == 1:
        return "yarın"
    if val > 1:
        return f"{val} gün"
    return f"gecikti {abs(val)} gün"


def tr_short_date(date_val: Union[dt.date, dt.datetime, str, None]) -> str:
    """Format date to Turkish short representation (e.g. '31 Eki Cum')."""
    if date_val is None:
        return ""
    d: Optional[dt.date] = None
    if isinstance(date_val, str):
        clean = date_val.strip()
        if not clean:
            return ""
        try:
            if "T" in clean:
                d = dt.datetime.fromisoformat(clean.replace("Z", "+00:00")).date()
            else:
                d = dt.date.fromisoformat(clean[:10])
        except Exception:
            return clean
    elif isinstance(date_val, dt.datetime):
        d = date_val.date()
    elif isinstance(date_val, dt.date):
        d = date_val

    if d is None:
        return ""
    day = d.day
    m_idx = d.month
    w_idx = d.weekday()
    m_str = TR_MONTHS[m_idx] if 1 <= m_idx <= 12 else str(m_idx)
    w_str = TR_WEEKDAYS[w_idx] if 0 <= w_idx < 7 else ""
    return f"{day} {m_str} {w_str}".strip()


def tr_reset_time(val: Union[dt.datetime, str, None]) -> Optional[str]:
    """Convert UTC or ISO timestamp to local Turkish reset label (e.g. '29 Eki Per 16:40')."""
    if not val:
        return None
    d: Optional[dt.datetime] = None
    if isinstance(val, str):
        try:
            clean = val.replace("Z", "+00:00")
            d = dt.datetime.fromisoformat(clean)
        except Exception:
            return None
    elif isinstance(val, dt.datetime):
        d = val
    if d is None:
        return None

    # Ensure timezone conversion to local time (naive ISO strings from APIs are UTC)
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    local_d = d.astimezone()

    day = local_d.day
    m_idx = local_d.month
    w_idx = local_d.weekday()
    m_str = TR_MONTHS[m_idx] if 1 <= m_idx <= 12 else str(m_idx)
    w_str = TR_WEEKDAYS[w_idx] if 0 <= w_idx < 7 else ""
    time_str = local_d.strftime("%H:%M")
    return f"{day} {m_str} {w_str} {time_str}"


def clean_sender_name(kimden: Any) -> str:
    """Extract display name without email address, or fallback to cleaned address."""
    if not kimden:
        return ""
    text = str(kimden).strip()
    if "<" not in text and "@" not in text:
        return text.strip(" \"'")
    name, addr = email.utils.parseaddr(text)
    clean_name = name.strip(" \"'")
    if clean_name:
        return clean_name
    if "<" in text:
        before = text.split("<")[0].strip(" \"'")
        if before:
            return before
    clean_addr = addr.strip(" \"'")
    if clean_addr:
        return clean_addr
    return text.strip(" \"'")


def shorten_ag_label(raw_label: Any) -> str:
    """Shorten Antigravity model family labels for dock display."""
    s = str(raw_label or "").strip()
    prefix = ""
    if " · " in s:
        parts = s.split(" · ", 1)
        prefix = parts[0] + " · "
        s = parts[1]

    short = s
    if s in ("Claude (Opus/Sonnet)", "Claude and GPT models", "Claude & GPT") or s.startswith("Claude ("):
        short = "Claude"
    elif s in ("Gemini Models", "Gemini …", "Gemini ...") or s.startswith("Gemini (") or s.startswith("Gemini …") or s.startswith("Gemini ..."):
        short = "Gemini"
    elif s in ("Gemini 4 Argon", "Argon"):
        short = "Argon"
    elif s == "Gemini Pro":
        short = "Gemini Pro"
    elif s == "GPT-OSS":
        short = "GPT-OSS"

    res = prefix + short
    if len(res) > 24:
        return res[:23] + "…"
    return res


# ---------------------------------------------------------------------------
# Automated Mail Filter (Notification / Transactional Email Filtering)
# ---------------------------------------------------------------------------
AUTO_LOCAL_REGEX = re.compile(
    r"^(?:noreply|no-reply|donotreply|do-not-reply|notifications?|mailer-daemon|appleid|accounts?|security|alerts?|newsletter)(?:[-_.+].*)?$",
    re.IGNORECASE,
)

KNOWN_AUTO_ADDRS = {
    "appleid@apple.com",
    "account@nvidia.com",
}

KNOWN_AUTO_DOMAINS = {
    "accounts.google.com",
    "mail.instagram.com",
    "facebookmail.com",
    "linkedin.com",
}


def extract_sender_address(kimden: Any) -> str:
    """Extract clean lowercase email address from sender string."""
    if not kimden:
        return ""
    text = str(kimden).strip()
    _, addr = email.utils.parseaddr(text)
    if addr:
        return addr.strip().lower()
    m = re.search(r"[\w\.-]+@[\w\.-]+", text)
    if m:
        return m.group(0).strip().lower()
    return ""


def is_auto_sender(kimden: Any, ignore_substrings: Optional[List[str]] = None) -> bool:
    """Determine whether an email is an automated notification based on sender address.

    Checks:
    1) Local part matches noreply / no-reply / donotreply / do-not-reply /
       notification(s) / mailer-daemon / appleid / account(s) / security / alerts / newsletter
    2) Known exact addresses/domains (appleid@apple.com, account@nvidia.com,
       accounts.google.com, *.mail.instagram.com, *.facebookmail.com, *.linkedin.com, *@email.*)
    3) Optional user ignore substrings from settings.json ('mail_ignore_senders')

    Preserves human senders such as person@example.com.
    """
    addr = extract_sender_address(kimden)
    if not addr:
        return False

    local_part, _, domain = addr.partition("@")

    if AUTO_LOCAL_REGEX.match(local_part):
        return True

    if addr in KNOWN_AUTO_ADDRS:
        return True

    if domain in KNOWN_AUTO_DOMAINS or any(domain.endswith("." + d) for d in KNOWN_AUTO_DOMAINS):
        return True

    if domain.startswith("email.") or domain == "email":
        return True

    if ignore_substrings:
        for s in ignore_substrings:
            if s and str(s).lower() in addr:
                return True

    return False


def _get_mail_ignore_senders() -> List[str]:
    """Read optional 'mail_ignore_senders' list from settings.json (read-only)."""
    try:
        settings_file = SERIT_DIR / "settings.json"
        if settings_file.is_file():
            data = json.loads(settings_file.read_text(encoding="utf-8"))
            val = data.get("mail_ignore_senders")
            if isinstance(val, list):
                return [str(s).strip().lower() for s in val if s]
    except Exception:
        pass
    return []


# ---------------------------------------------------------------------------
# 1) fetch_mail_waiting
# ---------------------------------------------------------------------------
_MAIL_CACHE_LOCK = threading.Lock()
_MAIL_CACHE_MTIMES: Dict[str, float] = {}
_MAIL_CACHE_RESULT: Optional[Dict[str, Any]] = None


def fetch_mail_waiting(mail_dir: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Read waiting email summaries from Hermes cron scans.

    Thread-safe, read-only, cached by file mtime.
    Never exposes email summary or body text.
    """
    global _MAIL_CACHE_RESULT, _MAIL_CACHE_MTIMES
    try:
        base_dir = Path(mail_dir) if mail_dir else (DEFAULT_HERMES_BASE / "mail-bekleyen")
        if not base_dir.is_dir():
            return {
                "accounts": [],
                "total_open": 0,
                "hidden_auto": 0,
                "oldest_h": None,
                "scanned_at": None,
                "stale": True,
                "source": "Hermes mail taraması",
                "warnings": [f"Dizin bulunamadı: {base_dir}"],
            }

        # Check mtimes for caching (keyed by base_dir, mail files, and settings.json)
        tracked_files = [f for _, _, f in MAIL_ACCOUNT_CONFIGS] + ["_durum.json"]
        current_mtimes: Dict[str, float] = {}
        try:
            current_mtimes["__base_dir__"] = float(hash(str(base_dir.resolve())))
        except Exception:
            current_mtimes["__base_dir__"] = float(hash(str(base_dir)))
        for fname in tracked_files:
            fpath = base_dir / fname
            try:
                current_mtimes[fname] = fpath.stat().st_mtime if fpath.is_file() else -1.0
            except OSError:
                current_mtimes[fname] = -1.0
        settings_file = SERIT_DIR / "settings.json"
        try:
            current_mtimes["__settings__"] = (
                settings_file.stat().st_mtime if settings_file.is_file() else -1.0
            )
        except OSError:
            current_mtimes["__settings__"] = -1.0

        with _MAIL_CACHE_LOCK:
            if _MAIL_CACHE_RESULT is not None and current_mtimes == _MAIL_CACHE_MTIMES:
                return copy.deepcopy(_MAIL_CACHE_RESULT)

        accounts: List[Dict[str, Any]] = []
        warnings: List[str] = []
        newest_scan_dt: Optional[dt.datetime] = None
        user_ignores = _get_mail_ignore_senders()

        # Check _durum.json for latest scan timestamp
        durum_file = base_dir / "_durum.json"
        if durum_file.is_file():
            try:
                durum_data = json.loads(durum_file.read_text(encoding="utf-8"))
                zaman_str = durum_data.get("zaman")
                if zaman_str:
                    zaman_dt = dt.datetime.fromisoformat(zaman_str.replace("Z", "+00:00"))
                    newest_scan_dt = zaman_dt
            except Exception as d_exc:
                _log_err("mail_durum_parse", d_exc)

        for key, label, fname in MAIL_ACCOUNT_CONFIGS:
            fpath = base_dir / fname
            if not fpath.is_file():
                warnings.append(f"{label} hesabı dosyası eksik ({fname})")
                continue

            try:
                raw_json = fpath.read_text(encoding="utf-8")
                data = json.loads(raw_json)
            except Exception as f_exc:
                _log_err(f"mail_parse_{key}", f_exc)
                warnings.append(f"{label} dosyası okunamadı")
                continue

            adres = str(data.get("adres") or "").strip()
            olusturma_str = data.get("olusturma")
            scanned_at_iso = None
            if olusturma_str:
                try:
                    scan_dt = dt.datetime.fromisoformat(str(olusturma_str).replace("Z", "+00:00"))
                    local_scan = scan_dt.astimezone()
                    scanned_at_iso = local_scan.isoformat()
                    if newest_scan_dt is None or scan_dt > newest_scan_dt:
                        newest_scan_dt = scan_dt
                except Exception:
                    scanned_at_iso = str(olusturma_str)

            raw_items = data.get("bekleyen") or []
            cleaned_items: List[Dict[str, Any]] = []
            open_count = 0
            auto_count = 0

            for it in raw_items:
                if not isinstance(it, dict):
                    continue
                raw_kimden = it.get("kimden")
                is_auto = is_auto_sender(raw_kimden, user_ignores)
                kapanis_tahmini = bool(it.get("kapanis_tahmini", False))

                if is_auto:
                    auto_count += 1
                elif not kapanis_tahmini:
                    open_count += 1

                try:
                    bekleme_saat = int(it.get("bekleme_saat") or 0)
                except (ValueError, TypeError):
                    bekleme_saat = 0

                thread_id = str(it.get("thread_id") or "").strip()
                url = f"https://mail.google.com/mail/u/?authuser={adres}#all/{thread_id}" if (adres and thread_id) else ""

                # Strictly keep only allowed keys, NEVER ozet or message_id or body
                cleaned_item = {
                    "kimden": clean_sender_name(raw_kimden),
                    "konu": str(it.get("konu") or "").strip(),
                    "bekleme_saat": bekleme_saat,
                    "okunmamis": bool(it.get("okunmamis", False)),
                    "kapanis_tahmini": kapanis_tahmini,
                    "auto": is_auto,
                    "rol": str(it.get("rol") or "").strip(),
                    "thread_id": thread_id,
                    "url": url,
                }
                cleaned_items.append(cleaned_item)

            # Sort items: active open first (not kapanis_tahmini and not auto), then kapanis_tahmini, then auto; by bekleme_saat desc
            cleaned_items.sort(
                key=lambda x: (
                    2 if x["auto"] else (1 if x["kapanis_tahmini"] else 0),
                    -x["bekleme_saat"],
                )
            )

            accounts.append({
                "key": key,
                "label": label,
                "adres": adres,
                "scanned_at": scanned_at_iso,
                "open": open_count,
                "hidden_auto": auto_count,
                "items": cleaned_items,
            })

        total_open = sum(a["open"] for a in accounts)
        total_hidden_auto = sum(a.get("hidden_auto", 0) for a in accounts)

        # Oldest waiting hours among open items (excluding auto and closed)
        open_hours = [
            it["bekleme_saat"]
            for a in accounts
            for it in a["items"]
            if not it.get("kapanis_tahmini") and not it.get("auto")
        ]
        oldest_h = max(open_hours) if open_hours else None

        # Determine overall scanned_at and stale status (> 14 h)
        overall_scanned_iso = newest_scan_dt.astimezone().isoformat() if newest_scan_dt else None
        now_utc = dt.datetime.now(dt.timezone.utc)
        if newest_scan_dt is not None:
            utc_scan = newest_scan_dt if newest_scan_dt.tzinfo else newest_scan_dt.replace(tzinfo=dt.timezone.utc)
            diff_h = (now_utc - utc_scan).total_seconds() / 3600.0
            stale = diff_h > 14.0
        else:
            stale = True

        result: Dict[str, Any] = {
            "accounts": accounts,
            "total_open": total_open,
            "hidden_auto": total_hidden_auto,
            "oldest_h": oldest_h,
            "scanned_at": overall_scanned_iso,
            "stale": stale,
            "source": "Hermes mail taraması",
        }
        if warnings:
            result["warnings"] = warnings

        with _MAIL_CACHE_LOCK:
            _MAIL_CACHE_MTIMES = current_mtimes
            _MAIL_CACHE_RESULT = result
            return copy.deepcopy(result)

    except Exception as exc:
        _log_err("fetch_mail_waiting", exc)
        return {"err": "Mail verisi okunamadı"}


# ---------------------------------------------------------------------------
# 3) fetch_antigravity
# ---------------------------------------------------------------------------
def _argon_group() -> Optional[Dict[str, Any]]:
    """Eski yerel dil sunucusu taraması (ag_local) kaldırıldı; resmi agy CLI kullanın."""
    return None


DEFAULT_AG_CACHE_NAME = "ag_last_cache.json"


def get_ag_cache_path(
    custom_path: Optional[Union[str, Path]] = None,
    tool_script: Optional[Union[str, Path]] = None,
) -> Path:
    """Resolve destination path for Antigravity quotas cache."""
    if custom_path is not None:
        return Path(custom_path)
    if tool_script is not None:
        ts_path = Path(tool_script)
        try:
            if ts_path.parent.resolve() != (SERIT_DIR / "tools").resolve():
                return ts_path.parent / DEFAULT_AG_CACHE_NAME
        except Exception:
            return ts_path.parent / DEFAULT_AG_CACHE_NAME
    env_cache = os.environ.get("SERIT_AG_CACHE") or os.environ.get("AG_CACHE_FILE")
    if env_cache:
        return Path(env_cache)
    try:
        import logpath
        if logpath.is_running_under_test() or not logpath.is_production_process():
            return logpath.get_cache_file(DEFAULT_AG_CACHE_NAME)
    except Exception:
        pass
    hermes_scratch = Path.home() / ".hermes" / "cache" / "scratch"
    if (Path.home() / ".hermes").exists():
        try:
            hermes_scratch.mkdir(parents=True, exist_ok=True)
            return hermes_scratch / DEFAULT_AG_CACHE_NAME
        except Exception:
            pass
    return SERIT_DIR / DEFAULT_AG_CACHE_NAME


def _parse_ag_used(val: Any) -> Optional[float]:
    """Normalize an AG quota usage percentage to 0.0..100.0, or None if missing/invalid."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (ValueError, TypeError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    return max(0.0, min(100.0, round(num, 1)))


def _load_ag_cache(cpath: Path) -> Optional[Dict[str, Any]]:
    """Return cached Antigravity quota data if valid, otherwise None."""
    try:
        if not cpath.is_file():
            return None
        raw = cpath.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None

        # Invalidate cache if source is from fake prod endpoint (cloudcode-pa without daily)
        source_val = str(data.get("source") or "").lower()
        if ("cloudcode-pa.googleapis.com" in source_val and "daily" not in source_val) or source_val == "prod":
            return None

        groups = data.get("groups")
        if not isinstance(groups, list) or not groups:
            return None

        # Normalize groups to ensure both (account, name, pct, reset_in) and (label, used, reset_at, reset_tr) exist
        norm_groups: List[Dict[str, Any]] = []
        for g in groups:
            if not isinstance(g, dict):
                continue
            lbl = g.get("label")
            acc = g.get("account")
            name = g.get("name") or g.get("model")
            if not lbl:
                if acc and name:
                    lbl = f"{acc} · {name}"
                elif name:
                    lbl = str(name)
                elif acc:
                    lbl = str(acc)
                else:
                    lbl = "—"
            if not acc and " · " in str(lbl):
                acc = str(lbl).split(" · ", 1)[0].strip()
            if not name and " · " in str(lbl):
                name = str(lbl).split(" · ", 1)[1].strip()

            used_raw = g.get("used")
            if used_raw is None:
                used_raw = g.get("pct")
            if used_raw is None:
                used_raw = g.get("used_percent")
            used = _parse_ag_used(used_raw)

            reset_at = g.get("reset_at")
            reset_tr = g.get("reset_tr") or g.get("reset_in") or g.get("reset_text")
            reset_in = g.get("reset_in") or g.get("reset_tr")

            norm_g: Dict[str, Any] = {
                "label": lbl,
                "account": acc,
                "name": name,
                "used": used,
                "pct": used,
                "reset_at": reset_at,
                "reset_tr": reset_tr,
                "reset_in": reset_in,
            }
            if "limits" in g and isinstance(g["limits"], dict):
                norm_g["limits"] = g["limits"]
            norm_groups.append(norm_g)

        cached_at = (
            data.get("cached_at")
            or data.get("fetched_at")
            or dt.datetime.now().astimezone().isoformat()
        )
        return {
            "groups": norm_groups,
            "fetched_at": data.get("fetched_at") or cached_at,
            "cached_at": cached_at,
            "is_cached": True,
            "source": data.get("source", "Antigravity"),
        }
    except Exception as exc:
        _log_err("load_ag_cache", exc)
        return None


def load_initial_ag_cache(
    custom_path: Optional[Union[str, Path]] = None,
    tool_script: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Load Antigravity quota from local scratch cache without network latency."""
    cpath = get_ag_cache_path(custom_path, tool_script=tool_script)
    return _load_ag_cache(cpath)


def _save_ag_cache(cpath: Path, payload: Dict[str, Any]) -> None:
    """Persist quota payload atomically to local cache file."""
    try:
        cpath.parent.mkdir(parents=True, exist_ok=True)
        tmp = cpath.with_name(f"{cpath.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(cpath)
    except Exception as exc:
        _log_err("save_ag_cache", exc)


def _ag_fallback_or_err(cpath: Path, err_msg: str = "Antigravity okunamadı") -> Dict[str, Any]:
    cached = _load_ag_cache(cpath)
    if cached is not None:
        return cached
    return {"err": err_msg, "is_cached": False}


def fetch_antigravity(
    hermes_py: Optional[Union[str, Path]] = None,
    tool_script: Optional[Union[str, Path]] = None,
    timeout: Union[int, float] = 12.0,
    local_argon: Optional[bool] = None,
    cache_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Fetch Antigravity model quotas and reset windows with offline cache resilience.

    Runs tools/ag_quota.py with Hermes Python subject to a 12.0s timeout (parallel query ~1-2s).
    Successful calls are cached locally (e.g. ~/.hermes/cache/scratch/ag_last_cache.json).
    If the endpoint or helper is unreachable (401, timeout, connection refused, etc.),
    returns the last valid cache data with 'is_cached': True and 'cached_at' timestamp.
    local_argon=None -> on, except under tests (keeps fixtures deterministic).
    """
    cpath = get_ag_cache_path(cache_path, tool_script=tool_script)
    try:
        h_py = str(hermes_py or HERMES_PYTHON)
        script = str(tool_script or (SERIT_DIR / "tools" / "ag_quota.py"))

        if not Path(h_py).is_file() or not Path(script).is_file():
            _log_err("fetch_antigravity", FileNotFoundError(f"AG binary or helper script missing: {h_py}, {script}"))
            return _ag_fallback_or_err(cpath)

        cmd = [h_py, script]
        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

        if proc.returncode != 0:
            _log_err("fetch_antigravity", RuntimeError(f"ag_quota.py exited with {proc.returncode}"))
            return _ag_fallback_or_err(cpath)

        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as j_exc:
            _log_err("fetch_antigravity_json", j_exc)
            return _ag_fallback_or_err(cpath)

        if not isinstance(data, dict) or not data.get("available"):
            reason = data.get("reason") if isinstance(data, dict) else "unavailable"
            _log_err("fetch_antigravity_unavailable", RuntimeError(f"ag_quota returned unavailable: {reason}"))
            if reason == "agy_not_installed":
                cached = _load_ag_cache(cpath)
                if cached is not None:
                    return cached
                return {
                    "err": "agy CLI kurulu değil (antigravity.google/cli)",
                    "reason": "agy_not_installed",
                    "is_cached": False,
                }
            return _ag_fallback_or_err(cpath)

        raw_windows = data.get("windows") or []
        groups: List[Dict[str, Any]] = []

        for w in raw_windows:
            if not isinstance(w, dict):
                continue
            lbl = shorten_ag_label(w.get("label"))
            used_val = w.get("used_percent")
            if used_val is None:
                used_val = w.get("used")
            if used_val is None:
                used_val = w.get("pct")

            used = _parse_ag_used(used_val)

            reset_raw = w.get("reset_at")
            reset_at_iso = None
            reset_tr_str = None
            if reset_raw:
                try:
                    reset_clean = str(reset_raw).replace("Z", "+00:00")
                    reset_dt = dt.datetime.fromisoformat(reset_clean)
                    reset_at_iso = reset_dt.astimezone().isoformat()
                    reset_tr_str = tr_reset_time(reset_dt)
                except Exception:
                    reset_at_iso = str(reset_raw)
                    reset_tr_str = None

            account_val = None
            name_val = lbl
            if " · " in lbl:
                p0, p1 = lbl.split(" · ", 1)
                account_val = p0.strip()
                name_val = p1.strip()
            elif w.get("account"):
                account_val = str(w.get("account")).strip()
            if w.get("name"):
                name_val = str(w.get("name")).strip()

            reset_in_str = None
            if reset_raw and dock_cards is not None and hasattr(dock_cards, "format_reset_display"):
                reset_in_str = dock_cards.format_reset_display(reset_raw)
            elif reset_tr_str:
                reset_in_str = reset_tr_str

            grp: Dict[str, Any] = {
                "label": lbl,
                "account": account_val,
                "name": name_val,
                "used": used,
                "pct": used,
                "reset_at": reset_at_iso,
                "reset_tr": reset_tr_str,
                "reset_in": reset_in_str,
            }
            if "limits" in w and isinstance(w["limits"], dict):
                grp["limits"] = w["limits"]
            groups.append(grp)

        # v24: Argon yalnız testlerde veya açıkça local_argon=True istendiğinde eklenir (hesapta yoksa zorla eklenmez)
        if local_argon is True and not any("argon" in str(g.get("label", "")).lower() for g in groups):
            argon = _argon_group()
            if argon:
                groups.append(argon)

        now_local = dt.datetime.now().astimezone().isoformat()
        res_payload = {
            "groups": groups,
            "fetched_at": data.get("fetched_at") or now_local,
            "cached_at": now_local,
            "is_cached": False,
            "source": data.get("source") or "Antigravity",
        }
        if groups:
            _save_ag_cache(cpath, res_payload)
        return res_payload

    except subprocess.TimeoutExpired as t_exc:
        _log_err("fetch_antigravity_timeout", t_exc)
        return _ag_fallback_or_err(cpath)
    except Exception as exc:
        _log_err("fetch_antigravity", exc)
        return _ag_fallback_or_err(cpath)


def fetch_claude_code() -> Dict[str, Any]:
    """Fetch Claude Code usage via sources.fetch_claude() or direct OAuth."""
    if sources is not None and hasattr(sources, "fetch_claude"):
        try:
            res = sources.fetch_claude()
            if isinstance(res, dict):
                res.setdefault("available", "err" not in res)
                return res
        except Exception as exc:
            _log_err("fetch_claude_code", exc)
    return {"err": "Claude Code girişi yok", "available": False}


_CODEX_CACHE_LOCK = threading.Lock()
_CODEX_CACHE_DATA: Optional[Dict[str, Any]] = None
_CODEX_CACHE_TS: float = 0.0
_CODEX_CACHE_TTL_S: float = 120.0


def _normalize_codex_payload(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize Codex usage JSON into a uniform dict with session/week percentages."""
    windows_in = raw.get("windows") or []
    windows_out: List[Dict[str, Any]] = []
    session_pct: Optional[float] = None
    session_reset: Optional[str] = None
    week_pct: Optional[float] = None
    week_reset: Optional[str] = None

    for w in windows_in:
        if not isinstance(w, dict):
            continue
        lbl = str(w.get("label") or "").strip()
        used = _parse_ag_used(w.get("used_percent") if w.get("used_percent") is not None else w.get("used"))
        reset_at = w.get("reset_at") or w.get("resets_at")
        reset_str = str(reset_at).strip() if reset_at else None
        windows_out.append({
            "label": lbl,
            "used_percent": used,
            "reset_at": reset_str,
        })
        low = lbl.lower()
        if "week" in low or "hafta" in low:
            week_pct, week_reset = used, reset_str
        elif "session" in low or "5h" in low or "oturum" in low or session_pct is None:
            session_pct, session_reset = used, reset_str

    return {
        "provider": "openai-codex",
        "available": bool(raw.get("available", bool(windows_out))),
        "reason": raw.get("reason"),
        "plan": raw.get("plan"),
        "session": session_pct,
        "session_reset": session_reset,
        "week": week_pct,
        "week_reset": week_reset,
        "windows": windows_out,
        "source": str(raw.get("source") or "usage_api"),
        "fetched_at": raw.get("fetched_at") or dt.datetime.now().astimezone().isoformat(),
        "is_cached": False,
    }


def fetch_codex_quota(
    hermes_py: Optional[Union[str, Path]] = None,
    tool_script: Optional[Union[str, Path]] = None,
    timeout: Union[int, float] = 10.0,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Fetch OpenAI Codex 5h/weekly quota strictly read-only via Hermes CLI / ag_quota.py."""
    global _CODEX_CACHE_DATA, _CODEX_CACHE_TS
    import time as _time

    now_m = _time.monotonic()
    if not force_refresh and hermes_py is None and tool_script is None:
        with _CODEX_CACHE_LOCK:
            if _CODEX_CACHE_DATA is not None and (now_m - _CODEX_CACHE_TS) < _CODEX_CACHE_TTL_S:
                return copy.deepcopy(_CODEX_CACHE_DATA)

    try:
        # Direct official read-only `hermes usage --provider openai-codex --json` when no custom helper is injected
        if hermes_py is None and tool_script is None:
            hermes_exe = resolve_hermes_exe()
            if hermes_exe is not None and hermes_exe.is_file():
                proc = subprocess.run(
                    [str(hermes_exe), "usage", "--provider", "openai-codex", "--json"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    timeout=timeout,
                    creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    raw = json.loads(proc.stdout)
                    if isinstance(raw, dict) and raw.get("windows"):
                        norm = _normalize_codex_payload(raw)
                        with _CODEX_CACHE_LOCK:
                            _CODEX_CACHE_DATA = copy.deepcopy(norm)
                            _CODEX_CACHE_TS = _time.monotonic()
                        return norm

        h_py = str(hermes_py or HERMES_PYTHON)
        script = str(tool_script or (SERIT_DIR / "tools" / "ag_quota.py"))
        if not Path(h_py).is_file() or not Path(script).is_file():
            return {"provider": "openai-codex", "available": False, "reason": "helper_missing", "windows": []}

        cmd = [h_py, script, "--codex"]
        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            if isinstance(data, dict):
                data.setdefault("provider", "openai-codex")
                if not data.get("windows"):
                    return data
                norm = _normalize_codex_payload(data)
                if norm.get("available"):
                    with _CODEX_CACHE_LOCK:
                        _CODEX_CACHE_DATA = copy.deepcopy(norm)
                        _CODEX_CACHE_TS = _time.monotonic()
                return norm
    except Exception as exc:
        _log_err("fetch_codex_quota", exc)

    with _CODEX_CACHE_LOCK:
        if _CODEX_CACHE_DATA is not None and hermes_py is None and tool_script is None:
            stale = copy.deepcopy(_CODEX_CACHE_DATA)
            stale["is_cached"] = True
            return stale
    return {"provider": "openai-codex", "available": False, "reason": "unavailable", "windows": []}


def fetch_gemini_quota(
    account: Optional[str] = None,
    hermes_py: Optional[Union[str, Path]] = None,
    tool_script: Optional[Union[str, Path]] = None,
    timeout: Union[int, float] = 12.0,
) -> Dict[str, Any]:
    """Fetch Gemini model quotas from Antigravity multi-account groups."""
    ag_data = fetch_antigravity(hermes_py=hermes_py, tool_script=tool_script, timeout=timeout)
    groups = ag_data.get("groups") or []
    req_acc = None
    if account:
        clean = (
            str(account)
            .replace("İ", "i")
            .replace("I", "i")
            .replace("ı", "i")
            .replace("Ü", "u")
            .replace("ü", "u")
            .replace("Ş", "s")
            .replace("ş", "s")
            .replace("Ğ", "g")
            .replace("ğ", "g")
            .replace("Ö", "o")
            .replace("ö", "o")
            .replace("Ç", "c")
            .replace("ç", "c")
            .lower()
        )
        if "personalb" in clean:
            req_acc = "personalb"
        elif "team" in clean or "exampleteam" in clean:
            req_acc = "team"
        elif "studio" in clean:
            req_acc = "studio"
        elif "personala" in clean:
            req_acc = "personala"

    gemini_groups: List[Dict[str, Any]] = []
    for g in groups:
        if not isinstance(g, dict):
            continue
        lbl = str(g.get("label") or "")
        name = str(g.get("name") or "")
        combined = (lbl + " " + name).lower()
        if "gemini" in combined or "argon" in combined:
            if req_acc is not None:
                g_acc = str(g.get("account") or "").lower()
                clean_lbl = (
                    lbl.replace("İ", "i")
                    .replace("I", "i")
                    .replace("ı", "i")
                    .replace("Ü", "u")
                    .replace("ü", "u")
                    .replace("Ş", "s")
                    .replace("ş", "s")
                    .replace("Ğ", "g")
                    .replace("ğ", "g")
                    .replace("Ö", "o")
                    .replace("ö", "o")
                    .replace("Ç", "c")
                    .replace("ç", "c")
                    .lower()
                )
                if req_acc == "personalb" and ("personalb" in g_acc or "personalb" in clean_lbl):
                    gemini_groups.append(g)
                elif req_acc == "team" and ("team" in g_acc or "team" in clean_lbl or "exampleteam" in clean_lbl):
                    gemini_groups.append(g)
                elif req_acc == "studio" and ("studio" in g_acc or "studio" in clean_lbl):
                    gemini_groups.append(g)
                elif req_acc == "personala" and ("personala" in g_acc or "personala" in clean_lbl):
                    gemini_groups.append(g)
            else:
                gemini_groups.append(g)

    return {
        "provider": "gemini",
        "available": bool(gemini_groups),
        "account": account,
        "groups": gemini_groups,
        "models": [g.get("name") or g.get("label") for g in gemini_groups],
        "fetched_at": ag_data.get("fetched_at"),
        "is_cached": ag_data.get("is_cached", False),
    }


# ---------------------------------------------------------------------------
# 4) Dikte Status Listener
# ---------------------------------------------------------------------------
if sources is not None and hasattr(sources, "fetch_dikte_status"):
    fetch_dikte_status = sources.fetch_dikte_status
    DikteStatus = getattr(sources, "DikteStatus", dict)
else:
    def fetch_dikte_status(*args: Any, **kwargs: Any) -> Any:  # type: ignore[misc]
        return {"status": "idle", "running": False, "pid": None, "source": "default"}

    DikteStatus = dict  # type: ignore[misc, assignment]
