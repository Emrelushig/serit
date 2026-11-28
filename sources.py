"""Data-source module for Şerit. Pure Python, no Qt dependencies."""

import atexit
from collections import deque
import concurrent.futures
import datetime as dt
import inspect
import json
import math
import os
import queue
import re
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import httpx
import psutil

CRED_PATH = Path.home() / ".claude" / ".credentials.json"
from logpath import get_claude_cache_path, LOG_PATH, is_running_under_test

CLAUDE_CACHE = get_claude_cache_path()

_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=16)
_IN_FLIGHT: set[str] = set()
_LOCK = threading.Lock()


def _invoke_submit_callback(callback: Callable[..., None], key: str, res: Any) -> None:
    """Invoke submit callback with (key, res) or (res,) based on its signature without masking internal TypeErrors."""
    single_arg = False
    try:
        sig = inspect.signature(callback)
        pos_params = [
            p for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
        if not has_varargs and len(pos_params) == 1:
            single_arg = True
    except (ValueError, TypeError):
        single_arg = False

    if single_arg:
        callback(res)
    else:
        callback(key, res)


def submit(key: str, fn: Callable[[], Any], callback: Optional[Callable[..., None]] = None) -> bool:
    """Submit a fetch task to the thread pool in a thread-safe way.

    If a task with the same key is already running/in flight, skips submission
    and returns False. Returns True if the task was successfully submitted.
    Callback is invoked with (key, result) or (result,) when finished.
    """
    with _LOCK:
        if key in _IN_FLIGHT:
            return False
        _IN_FLIGHT.add(key)

    def _worker() -> None:
        res: Any = None
        try:
            try:
                res = fn()
            except Exception as exc:
                log_err(key, exc)
                res = {"err": "Bağlantı yok"}

            if callback is not None:
                try:
                    _invoke_submit_callback(callback, key, res)
                except Exception as cb_exc:
                    log_err(f"{key}_cb", cb_exc)
        finally:
            with _LOCK:
                _IN_FLIGHT.discard(key)

    try:
        _EXECUTOR.submit(_worker)
        return True
    except Exception as exc:
        with _LOCK:
            _IN_FLIGHT.discard(key)
        log_err(f"submit_{key}", exc)
        return False


def _safe_float(v: Any, default: Optional[float] = None) -> Optional[float]:
    """Safely coerce value to float; returns default on None/NaN/Inf/ValueError."""
    if v is None:
        return default
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (ValueError, TypeError):
        return default


REFRESH = {
    "claude": 300,
    "fx": 300,
    "wx": 900,
    "sys": 2,
}

# WMO Weather interpretation codes
WMO_DESC = {
    0: "Açık",
    1: "Az bulutlu",
    2: "Parçalı bulutlu",
    3: "Kapalı",
    45: "Sis",
    48: "Sis",
    51: "Hafif çisenti",
    53: "Orta çisenti",
    55: "Yoğun çisenti",
    56: "Hafif donan çisenti",
    57: "Yoğun donan çisenti",
    61: "Hafif yağmur",
    63: "Orta şiddette yağmur",
    65: "Kuvvetli yağmur",
    66: "Hafif donan yağmur",
    67: "Kuvvetli donan yağmur",
    71: "Hafif kar",
    73: "Orta şiddette kar",
    75: "Yoğun kar",
    77: "Kar taneleri",
    80: "Hafif sağanak",
    81: "Orta şiddette sağanak",
    82: "Kuvvetli sağanak",
    85: "Hafif kar sağanağı",
    86: "Yoğun kar sağanağı",
    95: "Fırtına",
    96: "Hafif dolu fırtınası",
    99: "Kuvvetli dolu fırtınası",
}

WMO_ICON = {
    0: "sun",
    1: "partly",
    2: "partly",
    3: "cloud",
    45: "fog",
    48: "fog",
    51: "rain",
    53: "rain",
    55: "rain",
    56: "rain",
    57: "rain",
    61: "rain",
    63: "rain",
    65: "rain",
    66: "rain",
    67: "rain",
    71: "snow",
    73: "snow",
    75: "snow",
    77: "snow",
    80: "rain",
    81: "rain",
    82: "rain",
    85: "snow",
    86: "snow",
    95: "storm",
    96: "storm",
    99: "storm",
}

TR_MONTHS = {
    1: "Oca",
    2: "Şub",
    3: "Mar",
    4: "Nis",
    5: "May",
    6: "Haz",
    7: "Tem",
    8: "Ağu",
    9: "Eyl",
    10: "Eki",
    11: "Kas",
    12: "Ara",
}

try:
    import zoneinfo

    LOCAL_TZ = zoneinfo.ZoneInfo("Europe/Istanbul")
except Exception:
    LOCAL_TZ = dt.timezone(dt.timedelta(hours=3))


def rotate_log_if_needed() -> None:
    """Rotate serit.log to serit.log.1 if it exceeds 1 MB."""
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 1024 * 1024:
            log1 = LOG_PATH.with_name(LOG_PATH.name + ".1")
            if log1.exists():
                try:
                    log1.unlink()
                except OSError:
                    pass
            os.replace(LOG_PATH, log1)
    except Exception:
        pass


rotate_log_if_needed()


_LOG_DEDUP_LOCK = threading.Lock()
_LOG_DEDUP_WINDOW_S = 600.0
_LOG_DEDUP_MAX_KEYS = 200
_LOG_DEDUP: Dict[Tuple[str, str, str], List[Any]] = {}

_LOG_QUEUE: queue.Queue = queue.Queue(maxsize=10000)
_LOG_WORKER_THREAD: Optional[threading.Thread] = None
_LOG_WORKER_LOCK = threading.Lock()


def _is_sync_mode() -> bool:
    sync_env = os.environ.get("SERIT_LOG_SYNC")
    if sync_env is not None:
        return sync_env == "1"
    if os.environ.get("SERIT_TEST") == "1":
        return True
    try:
        if is_running_under_test():
            return True
    except Exception:
        pass
    return False


def _write_log_line_sync(line: str) -> None:
    """Synchronous disk write of a formatted log line with rotation check."""
    try:
        rotate_log_if_needed()
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def _log_worker_loop() -> None:
    while True:
        try:
            line = _LOG_QUEUE.get()
            if line is None:
                _LOG_QUEUE.task_done()
                break
            _write_log_line_sync(line)
        except Exception:
            pass
        finally:
            try:
                _LOG_QUEUE.task_done()
            except Exception:
                pass


def _ensure_log_worker() -> None:
    global _LOG_WORKER_THREAD
    with _LOG_WORKER_LOCK:
        if _LOG_WORKER_THREAD is None or not _LOG_WORKER_THREAD.is_alive():
            _LOG_WORKER_THREAD = threading.Thread(
                target=_log_worker_loop,
                name="SeritLogWriter",
                daemon=True,
            )
            _LOG_WORKER_THREAD.start()


def _enqueue_log_line(line: str) -> None:
    _ensure_log_worker()
    try:
        _LOG_QUEUE.put_nowait(line)
    except queue.Full:
        pass
    except Exception:
        pass


def flush_logs(timeout: float = 2.0) -> None:
    """Flush any queued log entries to disk.

    Blocks until all queued log lines have been written or timeout expires.
    """
    end = time.monotonic() + timeout
    while _LOG_QUEUE.unfinished_tasks > 0 and time.monotonic() < end:
        with _LOG_WORKER_LOCK:
            active = _LOG_WORKER_THREAD is not None and _LOG_WORKER_THREAD.is_alive()
        if not active:
            while True:
                try:
                    line = _LOG_QUEUE.get_nowait()
                except queue.Empty:
                    break
                try:
                    if line is not None:
                        _write_log_line_sync(line)
                finally:
                    _LOG_QUEUE.task_done()
            return
        time.sleep(0.005)


atexit.register(flush_logs)


def _log_now() -> float:
    """Monotonic clock used by log de-duplication (patchable in tests)."""
    return time.monotonic()


def _format_log_line(source: str, exc: Exception, suffix: str = "") -> str:
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"{ts} [{source}] {type(exc).__name__}: {exc}{suffix}\n"


def _write_log_line(source: str, exc: Exception, suffix: str = "") -> None:
    """Append one log line in the established serit.log format (async via queue or sync in test)."""
    line = _format_log_line(source, exc, suffix)
    if _is_sync_mode():
        _write_log_line_sync(line)
    else:
        _enqueue_log_line(line)


def log_err(source: str, exc: Exception) -> None:
    """Log network/source exception without sensitive tokens.

    Identical (source, exception type, message) triples are written once per
    10 minutes. Suppressed repeats are counted and reported as " (×N tekrar)"
    on the next write. The cache holds at most 200 keys; the oldest is dropped.
    """
    key = (str(source), type(exc).__name__, str(exc))
    now = _log_now()
    suffix = ""
    with _LOG_DEDUP_LOCK:
        entry = _LOG_DEDUP.pop(key, None)
        if entry is not None:
            last_ts, repeats = entry
            if now - last_ts < _LOG_DEDUP_WINDOW_S:
                entry[1] = repeats + 1
                _LOG_DEDUP[key] = entry
                return
            if repeats:
                suffix = f" (×{repeats} tekrar)"
        _LOG_DEDUP[key] = [now, 0]
        while len(_LOG_DEDUP) > _LOG_DEDUP_MAX_KEYS:
            _LOG_DEDUP.pop(next(iter(_LOG_DEDUP)))
        try:
            _write_log_line(source, exc, suffix)
        except OSError:
            pass

# --- Paylaşılan HTTP istemcisi -------------------------------------------------
# Her istekte httpx.get yeni SSL bağlamı kuruyordu (~0.7 sn CPU). Tek istemci tembel kurulur.
# Aktif istek referans sayımı sayesinde bir iş parçacığı istemciyi sıfırladığında, aynı anda
# istek yürüten kardeş iş parçacıklarının istemcisi yarıda kapatılmaz (son biten kapatır).
_HTTP_LOCK = threading.Lock()
_HTTP_CLIENT: Optional[httpx.Client] = None
_HTTP_IN_USE: Dict[int, int] = {}
_HTTP_RETIRED: Dict[int, httpx.Client] = {}


def _http_client() -> httpx.Client:
    global _HTTP_CLIENT
    with _HTTP_LOCK:
        if _HTTP_CLIENT is None:
            _HTTP_CLIENT = httpx.Client(timeout=15)
        return _HTTP_CLIENT


def _http_acquire() -> httpx.Client:
    global _HTTP_CLIENT
    with _HTTP_LOCK:
        if _HTTP_CLIENT is None:
            _HTTP_CLIENT = httpx.Client(timeout=15)
        client = _HTTP_CLIENT
        cid = id(client)
        _HTTP_IN_USE[cid] = _HTTP_IN_USE.get(cid, 0) + 1
        return client


def _http_release(client: httpx.Client) -> None:
    to_close: Optional[httpx.Client] = None
    cid = id(client)
    with _HTTP_LOCK:
        rem = _HTTP_IN_USE.get(cid, 0) - 1
        if rem <= 0:
            _HTTP_IN_USE.pop(cid, None)
            to_close = _HTTP_RETIRED.pop(cid, None)
        else:
            _HTTP_IN_USE[cid] = rem
    if to_close is not None:
        try:
            to_close.close()
        except Exception:
            pass


def _http_reset(bad: Optional[httpx.Client] = None) -> None:
    """Bozuk istemciyi emekliye ayır; aktif istek yoksa hemen, varsa son istek bitince kapat."""
    global _HTTP_CLIENT
    to_close: Optional[httpx.Client] = None
    with _HTTP_LOCK:
        if bad is not None and _HTTP_CLIENT is not bad:
            return
        old, _HTTP_CLIENT = _HTTP_CLIENT, None
        if old is not None:
            cid = id(old)
            if _HTTP_IN_USE.get(cid, 0) > 0:
                _HTTP_RETIRED[cid] = old
            else:
                to_close = old
    if to_close is not None:
        try:
            to_close.close()
        except Exception:
            pass


def _http_get(url: str, **kw: Any) -> httpx.Response:
    """GET; ağ (taşıma) hatasında istemciyi yenileyip bir kez daha dener. Testler bunu yamalar."""
    kw.setdefault("timeout", 15)
    client = _http_acquire()
    try:
        return client.get(url, **kw)
    except httpx.TransportError:
        _http_release(client)
        client = None  # type: ignore[assignment]
        _http_reset()
        retry_client = _http_acquire()
        try:
            return retry_client.get(url, **kw)
        finally:
            _http_release(retry_client)
    finally:
        if client is not None:
            _http_release(client)


_FX_LOG_WINDOW_S = 3600.0
_FX_LOG_MAX_KEYS = 64
_FX_LOG_LAST: Dict[str, float] = {}


def _fx_log_once(kind: str, exc: Exception) -> None:
    """Hata türü başına saatte en fazla bir satır."""
    now = _log_now()
    with _LOG_DEDUP_LOCK:
        last = _FX_LOG_LAST.get(kind)
        if last is not None and now - last < _FX_LOG_WINDOW_S:
            return
        _FX_LOG_LAST.pop(kind, None)
        _FX_LOG_LAST[kind] = now
        while len(_FX_LOG_LAST) > _FX_LOG_MAX_KEYS:
            _FX_LOG_LAST.pop(next(iter(_FX_LOG_LAST)))
    log_err("fx", exc)


def tr_num(s: Any) -> float:
    """Convert Turkish or plain formatted number string or numeric value to float.

    Rules:
      - Numeric types (int, float) pass through directly (NaN/Inf return 0.0).
      - Strings with commas: Turkish format, e.g. '6.397,04' -> 6397.04, '49,77' -> 49.77.
        Dots are removed as thousands separators, comma replaced by dot.
      - Strings without commas:
          - Multiple dots (e.g. '1.234.567'): dots removed as thousands separators.
          - Exactly one dot:
              - Ambiguous case: if exactly 3 digits follow the dot (e.g. '1.234'),
                treated as thousands separator only when no comma is present (returns 1234.0).
              - Otherwise (e.g. <=2 decimals like '49.77', or >3 decimals):
                treated as standard decimal point (returns 49.77).
          - No dots: plain integer string.
      - Returns 0.0 on invalid string or conversion error.
    """
    if s is None:
        return 0.0
    if isinstance(s, (int, float)):
        if math.isnan(s) or math.isinf(s):
            return 0.0
        return float(s)

    try:
        clean = str(s).strip().replace("%", "")
        if not clean:
            return 0.0

        if "," in clean:
            clean = clean.replace(".", "").replace(",", ".")
        elif "." in clean:
            dot_count = clean.count(".")
            if dot_count > 1:
                clean = clean.replace(".", "")
            else:
                parts = clean.split(".")
                if len(parts[1]) == 3 and parts[1].isdigit():
                    clean = parts[0] + parts[1]

        val = float(clean)
        if math.isnan(val) or math.isinf(val):
            return 0.0
        return val
    except (ValueError, TypeError):
        return 0.0


def fmt_tr(x: Any, dec: int = 2) -> str:
    """Format float into Turkish number format (e.g. 6423.18 -> '6.423,18').

    Returns '—' on None, NaN, inf, or non-numeric values.
    """
    if x is None:
        return "—"
    try:
        f = float(x)
        if math.isnan(f) or math.isinf(f):
            return "—"
        fmt = f"{f:,.{dec}f}"
        return fmt.replace(",", "X").replace(".", ",").replace("X", ".")
    except (ValueError, TypeError):
        return "—"


def fetch_media() -> Dict[str, Any]:
    """Fetch current media playback and volume state off the GUI thread."""
    try:
        import media
        np = media.now_playing()
    except Exception as exc:
        log_err("fetch_media_np", exc)
        np = None

    try:
        import media
        vol = media.get_volume()
    except Exception as exc:
        log_err("fetch_media_vol", exc)
        vol = {"level": 0, "muted": False, "device": ""}

    return {"np": np, "vol": vol}


def format_remaining_time(iso: Any, now_utc: Optional[dt.datetime] = None) -> str:
    """Calculate human-friendly remaining time from session_reset ISO timestamp (e.g. '2 sa 15 dk kaldı')."""
    if not iso or not isinstance(iso, (str, dt.datetime)):
        return ""
    if now_utc is None:
        now_utc = dt.datetime.now(dt.timezone.utc)
    elif now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt.timezone.utc)

    target_dt: Optional[dt.datetime] = None
    if isinstance(iso, dt.datetime):
        target_dt = iso
    else:
        s = str(iso).strip()
        if not s:
            return ""
        m_rel = re.match(r"^(\d+)\s*(sa|dk|g)(\s*(\d+)\s*dk)?(\s*kaldı)?$", s)
        if m_rel:
            parts = [f"{m_rel.group(1)} {m_rel.group(2)}"]
            if m_rel.group(4):
                parts.append(f"{m_rel.group(4)} dk")
            return f"{' '.join(parts)} kaldı"
        try:
            clean = s.replace("Z", "+00:00")
            target_dt = dt.datetime.fromisoformat(clean)
        except Exception:
            return ""

    if target_dt.tzinfo is None:
        target_dt = target_dt.replace(tzinfo=dt.timezone.utc)
    diff_sec = (target_dt - now_utc).total_seconds()
    if diff_sec <= 0:
        return "sıfırlandı"
    sec = max(0, int(round(diff_sec)))
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m = (rem % 3600) // 60
    parts = []
    if d > 0:
        parts.append(f"{d}g")
    if h > 0:
        parts.append(f"{h} sa")
    if m > 0:
        parts.append(f"{m} dk")
    if not parts:
        return "<1 dk kaldı"
    return f"{' '.join(parts)} kaldı"


def left_text(iso: str) -> str:
    """Calculate remaining time until iso UTC timestamp like '4sa 35dk' / '4g 18sa' / '12dk'."""
    try:
        end = dt.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    if end.tzinfo is None:
        end = end.replace(tzinfo=dt.timezone.utc)
    diff = (end - dt.datetime.now(dt.timezone.utc)).total_seconds()
    if diff <= 0:
        return "sıfırlandı"
    sec = max(0, diff)
    d, rem = divmod(int(sec), 86400)
    h, m = rem // 3600, (rem % 3600) // 60
    if d:
        return f"{d}g {h}sa"
    if h:
        return f"{h}sa {m}dk"
    return f"{max(1, m)}dk"


def reset_clock(iso: str) -> str:
    """Format iso timestamp to local Europe/Istanbul time like '19:09' or '31 Eki 08:59' if not today."""
    try:
        t = dt.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    loc = t.astimezone(LOCAL_TZ)
    now_loc = dt.datetime.now(LOCAL_TZ)
    if loc.date() == now_loc.date():
        return f"{loc.hour:02d}:{loc.minute:02d}"
    m = TR_MONTHS.get(loc.month, f"{loc.month:02d}")
    return f"{loc.day} {m} {loc.hour:02d}:{loc.minute:02d}"


_claude_cooldown_until = 0.0


def _claude_cached(reason: str) -> Dict[str, Any]:
    """Son iyi Claude değerini döndür (kaynak satırında önbellek saati yazar); yoksa hata."""
    try:
        cache_path = get_claude_cache_path()
        c = json.loads(cache_path.read_text(encoding="utf-8"))
        cached_at = float(c.pop("cached_at"))
        at = dt.datetime.fromtimestamp(cached_at).strftime("%d.%m %H:%M")
        c["source"] = f"Anthropic · önbellek {at} ({reason})"
        c["stale"] = True
        c["last_error"] = reason
        c["observed_at"] = cached_at
        return c
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {"err": reason}


def fetch_claude() -> Dict[str, Any]:
    """429/ağ hatasında bekleme süresine uyar ve son iyi değeri gösterir."""
    global _claude_cooldown_until
    if time.time() < _claude_cooldown_until:
        res = _claude_cached("Anthropic limiti, bekleniyor")
        if "session_reset" in res:
            res["session_reset_remaining"] = format_remaining_time(res["session_reset"])
        return res
    res = _fetch_claude_live()
    if "err" not in res:
        tmp_path: Optional[Path] = None
        try:
            cache_path = get_claude_cache_path()
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = cache_path.with_name(f"{cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp_path.write_text(
                json.dumps({**res, "cached_at": time.time()}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp_path, cache_path)
            tmp_path = None
        except OSError:
            pass
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        if "session_reset" in res and not res.get("session_reset_remaining"):
            res["session_reset_remaining"] = format_remaining_time(res["session_reset"])
        return res
    if res.get("err") == "Hata 429":
        _claude_cooldown_until = time.time() + res.pop("_retry_after", 600)
        res_c = _claude_cached("Anthropic limiti, bekleniyor")
        if "session_reset" in res_c:
            res_c["session_reset_remaining"] = format_remaining_time(res_c["session_reset"])
        return res_c
    if res.get("err") in ("Bağlantı yok",) or str(res.get("err", "")).startswith("Hata 5"):
        res_c = _claude_cached(res["err"])
        if "session_reset" in res_c:
            res_c["session_reset_remaining"] = format_remaining_time(res_c["session_reset"])
        return res_c
    if res.get("err"):
        return _claude_cached(str(res["err"]))
    return res


def _fetch_claude_live() -> Dict[str, Any]:
    """Fetch Claude usage from Anthropic OAuth usage endpoint."""
    try:
        if not CRED_PATH.exists():
            return {"err": "Claude Code girişi yok"}
        creds_json = json.loads(CRED_PATH.read_text(encoding="utf-8"))
        c = creds_json.get("claudeAiOauth")
        if not isinstance(c, dict):
            return {"err": "Claude Code girişi yok"}

        token = c.get("accessToken")
        expires_at = c.get("expiresAt", 0)
        plan = c.get("subscriptionType", "")

        if not token:
            return {"err": "Claude Code girişi yok"}

        # expiresAt is in milliseconds
        if (expires_at / 1000.0) < time.time():
            return {"err": "Giriş süresi doldu, Claude Code’u bir kez aç"}

        headers = {
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
        }
        resp = _http_get(
            "https://api.anthropic.com/api/oauth/usage",
            headers=headers,
            timeout=15,
        )
        if resp.status_code == 429:
            try:
                ra = max(120.0, min(float(resp.headers.get("retry-after", 600)), 3600.0))
            except ValueError:
                ra = 600.0
            return {"err": "Hata 429", "_retry_after": ra}
        if resp.status_code != 200:
            return {"err": f"Hata {resp.status_code}"}

        data = resp.json()
        if not isinstance(data, dict):
            return {"err": "Geçersiz veri"}

        fh = data.get("five_hour")
        if not isinstance(fh, dict):
            fh = {}
        sd = data.get("seven_day")
        if not isinstance(sd, dict):
            sd = {}
        opus_data = data.get("seven_day_opus")

        opus_val = None
        if isinstance(opus_data, dict):
            opus_raw = opus_data.get("utilization")
            opus_val = _safe_float(opus_raw, None)
        elif opus_data is not None:
            opus_val = _safe_float(opus_data, None)

        session_raw = fh.get("utilization")
        week_raw = sd.get("utilization")

        session_val = _safe_float(session_raw, None)
        week_val = _safe_float(week_raw, None)

        # Read subscription metadata from ~/.claude.json (same as Lumabar)
        sub_since = ""
        tier_label = str(plan or "")
        try:
            claude_cfg = Path.home() / ".claude.json"
            if claude_cfg.exists():
                cfg_j = json.loads(claude_cfg.read_text(encoding="utf-8"))
                acct = cfg_j.get("oauthAccount") or {}
                raw_tier = str(acct.get("organizationRateLimitTier") or "")
                if "max_20x" in raw_tier:
                    tier_label = "Max 20x"
                elif "max_5x" in raw_tier:
                    tier_label = "Max 5x"
                elif "max" in raw_tier or acct.get("organizationType") == "claude_max":
                    tier_label = "Max"
                sub_iso = str(acct.get("subscriptionCreatedAt") or "")
                if sub_iso:
                    sub_since = sub_iso
        except Exception:
            pass

        extra_obj = data.get("extra_usage") or {}
        extra_enabled = bool(extra_obj.get("is_enabled", False)) if isinstance(extra_obj, dict) else False

        s_reset_str = str(fh.get("resets_at", "") or "")
        w_reset_str = str(sd.get("resets_at", "") or "")

        # --- Limits sözleşmesi ---
        def _remaining(util: Optional[float]) -> Optional[float]:
            if util is None:
                return None
            return max(0.0, min(100.0, round(100.0 - util, 1)))

        s_raw_util = _safe_float(fh.get("utilization"), None)
        w_raw_util = _safe_float(sd.get("utilization"), None)

        s_rem = _remaining(s_raw_util)
        w_rem = _remaining(w_raw_util)

        # Disabled / dolum sebebi
        locked_reason = str(data.get("locked_reason") or "").strip()

        s_disabled = False
        s_disabled_reason = ""
        if locked_reason:
            s_disabled = True
            s_disabled_reason = locked_reason
        elif s_raw_util is not None and s_raw_util >= 100.0:
            s_disabled = True
            s_disabled_reason = "Oturum limiti dolu"

        w_disabled = False
        w_disabled_reason = ""
        if locked_reason:
            w_disabled = True
            w_disabled_reason = locked_reason
        elif w_raw_util is not None and w_raw_util >= 100.0:
            w_disabled = True
            w_disabled_reason = "Haftalık limit dolu"

        s_status = "known" if s_raw_util is not None else "not_provided"
        w_status = "known" if w_raw_util is not None else "not_provided"

        s_reset_display = reset_clock(s_reset_str) if s_reset_str else ""
        w_reset_display = reset_clock(w_reset_str) if w_reset_str else ""

        # Model bazlı limitler (seven_day_opus veya limits listesi)
        models_list: List[Dict[str, Any]] = []
        if opus_val is not None:
            opus_reset = str(opus_data.get("resets_at", w_reset_str) or w_reset_str) \
                if isinstance(opus_data, dict) else w_reset_str
            models_list.append({
                "name": "Opus",
                "remaining_percent": _remaining(opus_val) if isinstance(opus_data, dict) else None,
                "reset_at": opus_reset or None,
                "reset_display": reset_clock(opus_reset) if opus_reset else "",
            })
        raw_model_limits = data.get("limits")
        if isinstance(raw_model_limits, list):
            for ml in raw_model_limits:
                if isinstance(ml, dict) and ml.get("name"):
                    ml_util = _safe_float(ml.get("utilization"), None)
                    ml_reset = str(ml.get("resets_at", "") or "")
                    models_list.append({
                        "name": str(ml["name"]),
                        "remaining_percent": _remaining(ml_util),
                        "reset_at": ml_reset or None,
                        "reset_display": reset_clock(ml_reset) if ml_reset else "",
                    })

        limits_contract: Dict[str, Any] = {
            "five_hour": {
                "label": "5 saatlik kalan",
                "remaining_percent": s_rem,
                "reset_at": s_reset_str or None,
                "reset_display": s_reset_display,
                "disabled": s_disabled,
                "disabled_reason": s_disabled_reason,
                "status": s_status,
            },
            "weekly": {
                "label": "Haftalık kalan",
                "remaining_percent": w_rem,
                "reset_at": w_reset_str or None,
                "reset_display": w_reset_display,
                "disabled": w_disabled,
                "disabled_reason": w_disabled_reason,
                "status": w_status,
            },
        }
        if models_list:
            limits_contract["models"] = models_list

        return {
            # Geriye dönük uyumluluk alanları
            "session": session_val,
            "session_reset": s_reset_str,
            "session_reset_remaining": format_remaining_time(s_reset_str),
            "week": week_val,
            "week_reset": w_reset_str,
            "opus": opus_val,
            "plan": tier_label or "",
            "subscribed_at": sub_since,
            "extra_usage": extra_enabled,
            "source": "Anthropic · Claude Code girişi",
            "fetched_at": time.time(),
            # Yeni açık sözleşme
            "limits": limits_contract,
        }
    except (httpx.RequestError, httpx.HTTPStatusError) as exc:
        log_err("claude", exc)
        return {"err": "Bağlantı yok"}
    except Exception as exc:
        log_err("claude", exc)
        return {"err": "Bağlantı yok"}


_FX_URL = "https://finans.truncgil.com/today.json"
_FX_RETRY_DELAY_S = 2.0


def fetch_fx() -> Dict[str, Any]:
    """Fetch exchange rates and gold prices from finans.truncgil.com."""
    try:
        resp = _http_get(_FX_URL, timeout=15)
        if resp.status_code != 200:
            return {"err": f"Hata {resp.status_code}"}
        try:
            j = resp.json()
        except (ValueError, UnicodeDecodeError):
            # Sunucu bazen gövdeyi eksik gönderiyor (kesik JSON / yarım UTF-8): 2 sn sonra bir kez daha dene.
            time.sleep(_FX_RETRY_DELAY_S)
            try:
                resp = _http_get(_FX_URL, timeout=15)
                if resp.status_code != 200:
                    return {"err": f"Hata {resp.status_code}"}
                j = resp.json()
            except (ValueError, UnicodeDecodeError) as second:
                _fx_log_once(type(second).__name__, second)
                return {"err": "Bağlantı yok"}
        if not isinstance(j, dict):
            return {"err": "Geçersiz veri"}
        usd = j.get("USD")
        eur = j.get("EUR")
        gold = j.get("gram-altin")
        if not isinstance(usd, dict) or not isinstance(eur, dict) or not isinstance(gold, dict):
            return {"err": "Geçersiz veri"}

        usd_val = tr_num(usd.get("Satış", "0"))
        usd_chg = tr_num(usd.get("Değişim", "0"))
        eur_val = tr_num(eur.get("Satış", "0"))
        eur_chg = tr_num(eur.get("Değişim", "0"))
        gold_val = tr_num(gold.get("Satış", "0"))
        gold_chg = tr_num(gold.get("Değişim", "0"))

        if usd_val <= 0:
            return {"err": "Geçersiz veri"}

        return {
            "usd": usd_val,
            "usd_chg": usd_chg,
            "eur": eur_val,
            "eur_chg": eur_chg,
            "gold": gold_val,
            "gold_chg": gold_chg,
            "updated": str(j.get("Update_Date", "")),
            "source": "finans.truncgil.com",
        }
    except (httpx.RequestError, httpx.HTTPStatusError) as exc:
        log_err("fx", exc)
        return {"err": "Bağlantı yok"}
    except Exception as exc:
        log_err("fx", exc)
        return {"err": "Bağlantı yok"}


def fetch_weather(lat: float = 38.37, lon: float = 34.03) -> Dict[str, Any]:
    """Fetch weather forecast from open-meteo."""
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
            "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m"
            "&hourly=temperature_2m,weather_code"
            "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
            "&forecast_days=2&timezone=Europe/Istanbul"
        )
        resp = _http_get(url, timeout=15)
        if resp.status_code != 200:
            return {"err": f"Hata {resp.status_code}"}
        j = resp.json()
        if not isinstance(j, dict):
            return {"err": "Geçersiz veri"}
        cur = j.get("current")
        daily = j.get("daily")
        if not isinstance(cur, dict) or not isinstance(daily, dict):
            return {"err": "Geçersiz veri"}

        temp_val = _safe_float(cur.get("temperature_2m"), None)
        feel_val = _safe_float(cur.get("apparent_temperature"), None)
        if temp_val is None or feel_val is None:
            return {"err": "Geçersiz veri"}

        # Eksik değer None kalır -> panelde "—" (uydurma 0 km/sa gösterme)
        wind_val = _safe_float(cur.get("wind_speed_10m"), None)

        code_raw = cur.get("weather_code")
        try:
            code = int(code_raw) if code_raw is not None else 0
        except (ValueError, TypeError):
            code = 0

        desc = WMO_DESC.get(code, "Bilinmiyor")
        icon = WMO_ICON.get(code, "cloud")

        max_list = daily.get("temperature_2m_max")
        min_list = daily.get("temperature_2m_min")
        max_raw = max_list[0] if isinstance(max_list, list) and max_list else None
        min_raw = min_list[0] if isinstance(min_list, list) and min_list else None
        # Günlük en yüksek/en düşük gelmezse anlık sıcaklığı kopyalama; None -> "—"
        max_val = _safe_float(max_raw, None)
        min_val = _safe_float(min_raw, None)

        # Ek alanlar (v31 birleşik panel): eksikse None / boş liste, uydurma yok.
        hum_val = _safe_float(cur.get("relative_humidity_2m"), None)
        rain_list = daily.get("precipitation_probability_max")
        rain_val = _safe_float(rain_list[0], None) if isinstance(rain_list, list) and rain_list else None
        hourly_out: List[Dict[str, Any]] = []
        try:
            hj = j.get("hourly") or {}
            h_times = hj.get("time") or []
            h_temps = hj.get("temperature_2m") or []
            h_codes = hj.get("weather_code") or []
            cur_time = str(cur.get("time") or "")
            for k, ts in enumerate(h_times):
                if str(ts) <= cur_time:
                    continue
                t_h = _safe_float(h_temps[k] if k < len(h_temps) else None, None)
                if t_h is None:
                    continue
                try:
                    c_h = int(h_codes[k]) if k < len(h_codes) and h_codes[k] is not None else 0
                except (ValueError, TypeError):
                    c_h = 0
                hourly_out.append({"time": str(ts), "temp": t_h, "code": c_h,
                                   "icon": WMO_ICON.get(c_h, "cloud")})
                if len(hourly_out) >= 6:
                    break
        except Exception as exc:
            log_err("wx_hourly", exc)
            hourly_out = []

        return {
            "temp": temp_val,
            "feel": feel_val,
            "code": code,
            "desc": desc,
            "icon": icon,
            "max": max_val,
            "min": min_val,
            "temp_max": max_val,
            "temp_min": min_val,
            "wind": wind_val,
            "humidity": hum_val,
            "rain": rain_val,
            "precip_prob": rain_val,
            "hourly": hourly_out,
            "source": "open-meteo.com",
        }
    except (httpx.RequestError, httpx.HTTPStatusError) as exc:
        log_err("wx", exc)
        return {"err": "Bağlantı yok"}
    except Exception as exc:
        log_err("wx", exc)
        return {"err": "Bağlantı yok"}


_PROC_CPU_CACHE: Dict[int, Tuple[float, float]] = {}
_TOP_PROCS_CACHE: Dict[str, Any] = {
    "ts": 0.0,
    "cpu": [],
    "ram": [],
}
_TOP_PROCS_TTL: float = 10.0


def _collect_single_pass_procs(
    limit: int = 10,
    total_memory: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Collect both top lists with one minimal ``process_iter`` pass."""
    global _PROC_CPU_CACHE
    cpu_procs: List[Dict[str, Any]] = []
    ram_procs: List[Dict[str, Any]] = []
    now = time.time()
    num_cpus = psutil.cpu_count() or 1
    new_cpu_cache: Dict[int, Tuple[float, float]] = {}

    if not total_memory or total_memory <= 0:
        try:
            total_memory = int(psutil.virtual_memory().total)
        except Exception:
            total_memory = 0

    try:
        for p in psutil.process_iter(["pid", "name", "memory_info", "cpu_times"]):
            try:
                info = p.info if hasattr(p, "info") and isinstance(p.info, dict) else {}
                pid = info.get("pid") or getattr(p, "pid", None)
                if pid is None or pid == 0:
                    continue
                name = info.get("name") or (p.name() if hasattr(p, "name") else "—")
                name_str = str(name or "—")

                # CPU hesabı
                cpu_pct: float = 0.0
                times = info.get("cpu_times")
                if times is not None:
                    total_time = float(getattr(times, "user", 0.0)) + float(getattr(times, "system", 0.0))
                    if pid in _PROC_CPU_CACHE:
                        prev_time, prev_ts = _PROC_CPU_CACHE[pid]
                        dt_s = now - prev_ts
                        if dt_s > 0.05:
                            cpu_pct = ((total_time - prev_time) / dt_s) * 100.0 / num_cpus
                    new_cpu_cache[pid] = (total_time, now)

                cpu_pct = max(0.0, min(100.0, float(cpu_pct)))
                cpu_round = round(cpu_pct, 1)
                cpu_procs.append({
                    "pid": int(pid),
                    "name": name_str,
                    "percent": cpu_round,
                    "cpu": cpu_round,
                    "cpu_percent": cpu_round,
                })

                # RAM hesabı
                mb_val = 0.0
                mem_info = info.get("memory_info")
                if mem_info is None and hasattr(p, "memory_info"):
                    try:
                        mem_info = p.memory_info()
                    except Exception:
                        mem_info = None
                if mem_info is not None and hasattr(mem_info, "rss"):
                    rss = max(0.0, float(mem_info.rss))
                    mb_val = rss / (1024.0 * 1024.0)
                    mem_pct_val = (rss / float(total_memory)) * 100.0 if total_memory else 0.0
                else:
                    mem_pct_val = 0.0

                ram_round = round(mem_pct_val, 1)
                ram_procs.append({
                    "pid": int(pid),
                    "name": name_str,
                    "percent": ram_round,
                    "ram": ram_round,
                    "ram_percent": ram_round,
                    "mb": round(mb_val, 1),
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception:
                continue

        _PROC_CPU_CACHE = new_cpu_cache
        cpu_procs.sort(key=lambda x: x["percent"], reverse=True)
        ram_procs.sort(key=lambda x: x["percent"], reverse=True)
        return cpu_procs[:limit], ram_procs[:limit]
    except Exception as exc:
        log_err("collect_single_pass_procs", exc)
        return [], []


def _get_top_procs(
    limit: int = 5,
    force: bool = False,
    total_memory: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Önbellekteki süreç listesini döner; süresi dolmuşsa tek geçişle günceller."""
    now = time.time()
    cache_age = now - _TOP_PROCS_CACHE.get("ts", 0.0)
    has_cache = bool(_TOP_PROCS_CACHE.get("cpu")) and bool(_TOP_PROCS_CACHE.get("ram"))
    if force or cache_age >= _TOP_PROCS_TTL or not has_cache:
        fetch_limit = max(10, limit)
        cpu_items, ram_items = _collect_single_pass_procs(fetch_limit, total_memory=total_memory)
        if cpu_items or ram_items:
            _TOP_PROCS_CACHE["ts"] = now
            _TOP_PROCS_CACHE["cpu"] = cpu_items
            _TOP_PROCS_CACHE["ram"] = ram_items
    return _TOP_PROCS_CACHE.get("cpu", [])[:limit], _TOP_PROCS_CACHE.get("ram", [])[:limit]


def top_cpu_procs(limit: int = 5, force: bool = False) -> List[Dict[str, Any]]:
    """Return top processes sorted by CPU utilization percentage.

    Each item contains 'pid', 'name', 'percent', 'cpu', and 'cpu_percent'.
    """
    cpu_list, _ = _get_top_procs(limit=limit, force=force)
    return cpu_list[:limit]


def top_ram_procs(limit: int = 5, force: bool = False) -> List[Dict[str, Any]]:
    """Return top processes sorted by RAM utilization percentage.

    Each item contains 'pid', 'name', 'percent', 'ram_percent', and 'mb'.
    """
    _, ram_list = _get_top_procs(limit=limit, force=force)
    return ram_list[:limit]


def fetch_system(include_procs: bool = True, force_procs: bool = False) -> Dict[str, Any]:
    """Fetch current system statistics: cpu, ram, disk_c."""
    try:
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage("C:/")

        cpu = _safe_float(psutil.cpu_percent(None), None)
        ram = _safe_float(vm.percent, None)
        ram_used = _safe_float(vm.used / (1024**3), None)
        ram_total = _safe_float(vm.total / (1024**3), None)
        disk_c = _safe_float(disk.percent, None)

        if include_procs or force_procs:
            top_cpu, top_ram = _get_top_procs(
                limit=5,
                force=force_procs,
                total_memory=int(vm.total),
            )
        else:
            top_cpu = _TOP_PROCS_CACHE.get("cpu", [])[:5]
            top_ram = _TOP_PROCS_CACHE.get("ram", [])[:5]

        return {
            "cpu": cpu,
            "ram": ram,
            "ram_used_gb": ram_used,
            "ram_total_gb": ram_total,
            "disk_c": disk_c,
            "source": "Bu bilgisayar",
            "top_cpu_procs": top_cpu,
            "top_ram_procs": top_ram,
            "top_cpu": top_cpu,
            "top_ram": top_ram,
        }
    except Exception as exc:
        log_err("sys", exc)
        return {"err": "Bağlantı yok"}


# --- Ağ Hızı (Netspeed) & Sparkline Geçmişi -----------------------------------
_NET_HISTORY_DOWN: deque[float] = deque(maxlen=10)
_NET_HISTORY_UP: deque[float] = deque(maxlen=10)
_NET_METER: Optional[Any] = None


def _get_net_meter() -> Optional[Any]:
    global _NET_METER
    if _NET_METER is None:
        try:
            import netspeed
            _NET_METER = netspeed.NetSpeedMeter()
        except Exception as exc:
            log_err("net_meter_init", exc)
            return None
    return _NET_METER


def fetch_netspeed(meter: Optional[Any] = None) -> Dict[str, Any]:
    """Ağ indirme ve yükleme hızlarını ölçer; son 10 ölçümü sparkline geçmişinde tutar."""
    m = meter if meter is not None else _get_net_meter()
    if m is None:
        return {
            "down": None,
            "up": None,
            "history_down": list(_NET_HISTORY_DOWN),
            "history_up": list(_NET_HISTORY_UP),
            "visible": False,
            "source": "Ağ sayaçları",
            "err": "Ağ ölçer başlatılamadı",
        }
    try:
        sample = m.sample()
    except Exception as exc:
        log_err("netspeed_sample", exc)
        return {
            "down": None,
            "up": None,
            "history_down": list(_NET_HISTORY_DOWN),
            "history_up": list(_NET_HISTORY_UP),
            "visible": False,
            "source": "Ağ sayaçları",
            "err": "Bağlantı yok",
        }

    res = dict(sample) if isinstance(sample, dict) else {}
    down = res.get("down")
    up = res.get("up")

    if down is not None:
        try:
            _NET_HISTORY_DOWN.append(float(down))
        except (ValueError, TypeError):
            pass
    if up is not None:
        try:
            _NET_HISTORY_UP.append(float(up))
        except (ValueError, TypeError):
            pass

    res["history_down"] = list(_NET_HISTORY_DOWN)
    res["history_up"] = list(_NET_HISTORY_UP)
    if "source" not in res:
        res["source"] = "Ağ sayaçları"
    return res


class Store:
    """Holds latest value per key ('claude','fx','wx','sys'), with timestamps and stale caching."""

    def __init__(self) -> None:
        self._data: Dict[str, Dict[str, Any]] = {}

    def update(self, key: str, result: Any) -> None:
        now = time.time()
        if not isinstance(result, dict):
            self._data[key] = {"data": result, "fetched_at": now, "stale": False}
            return
        prev = self._data.get(key)
        # 'err': None hata değildir; yalnız boş olmayan hata metni hata sayılır.
        has_err = bool(result.get("err"))

        if has_err and prev and not prev.get("err"):
            prev["stale"] = True
            prev["last_error"] = result["err"]
            return

        entry = dict(result)
        entry["fetched_at"] = now
        # Kaynağın kendi 'stale' bilgisini koru.
        entry["stale"] = has_err or bool(result.get("stale", False))
        if has_err and "last_error" not in entry:
            entry["last_error"] = result["err"]
        self._data[key] = entry

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        return self._data.get(key)


def _safe_read_json_file(path: Path) -> Tuple[Optional[Any], Optional[Exception]]:
    """Read and parse JSON file, retrying once after 150ms on a partial write.

    A half-written file can raise JSONDecodeError or UnicodeDecodeError (cut inside a
    multi-byte char); both are reported to callers as JSONDecodeError (keep last good value).
    """
    def _once() -> Any:
        text = path.read_text(encoding="utf-8")
        return json.loads(text)

    try:
        return _once(), None
    except ValueError:
        time.sleep(0.15)
        try:
            return _once(), None
        except json.JSONDecodeError as retry_exc:
            return None, retry_exc
        except ValueError as retry_exc:  # UnicodeDecodeError
            return None, json.JSONDecodeError(str(retry_exc), "", 0)
        except Exception as exc:
            return None, exc
    except Exception as exc:
        return None, exc


def fetch_hermes_status(hermes_dir: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Hermes Agent canlı oturum ve log durumunu güvenle kontrol eder.

    Durum olarak 'idle', 'thinking', 'working' ve son görev özetini döndürür.
    Öncelikle AppData/Local/hermes altındaki state.db SQLite veritabanını,
    erişilemez veya kilitli ise logs/agent.log dosyasını güvenle inceler.
    """
    if hermes_dir is not None:
        base_dir = Path(hermes_dir)
    else:
        env_dir = os.environ.get("HERMES_HOME")
        if env_dir:
            base_dir = Path(env_dir)
        else:
            base_dir = Path.home() / "AppData" / "Local" / "hermes"

    now = time.time()
    now_dt = dt.datetime.now(LOCAL_TZ)

    # 1. State DB Kontrolü (SQLite read-only)
    db_path = base_dir / "state.db"
    if db_path.exists() and db_path.is_file():
        con: Optional[sqlite3.Connection] = None
        try:
            uri = f"file:{db_path.as_posix()}?mode=ro"
            con = sqlite3.connect(uri, uri=True, timeout=1.0)
            con.row_factory = sqlite3.Row
            cur = con.cursor()

            # Aktif oturum turn kiraları (leases)
            active_ids: set[str] = set()
            try:
                cur.execute(
                    "SELECT conversation_id, holder, expires_at FROM session_turn_leases WHERE expires_at > ?",
                    (now,),
                )
                active_leases = cur.fetchall()
                active_ids = {r["conversation_id"] for r in active_leases if r["conversation_id"]}
            except sqlite3.OperationalError:
                pass

            # Son oturumları ve aktiviteleri sorgula
            cur.execute(
                """
                SELECT s.id, s.title, s.display_name, s.parent_session_id,
                       s.last_activity_at, s.last_activity_description,
                       p.title AS parent_title
                FROM sessions s
                LEFT JOIN sessions p ON s.parent_session_id = p.id
                ORDER BY s.last_activity_at DESC NULLS LAST
                LIMIT 25
                """
            )
            sessions_list = cur.fetchall()
            con.close()
            con = None

            # Aktif oturumları belirle
            active_sessions = [s for s in sessions_list if s["id"] in active_ids]
            most_recent = sessions_list[0] if sessions_list else None

            is_active = bool(active_ids)
            if not is_active and most_recent and most_recent["last_activity_at"]:
                # Lease temizlenmiş olsa bile son 15 saniyede taze aktivite ve açıklama varsa
                if (now - most_recent["last_activity_at"] < 15.0) and bool(most_recent["last_activity_description"]):
                    is_active = True
                    active_sessions = [most_recent]

            task = ""
            subtask = ""
            activity = ""
            last_ts = None

            if is_active and active_sessions:
                primary = active_sessions[0]
                task = primary["parent_title"] or primary["title"] or primary["display_name"] or ""
                if primary["parent_title"]:
                    subtask = primary["title"] or ""
                activity = primary["last_activity_description"] or ""
                last_ts = primary["last_activity_at"]
            elif most_recent:
                task = most_recent["parent_title"] or most_recent["title"] or most_recent["display_name"] or ""
                activity = most_recent["last_activity_description"] or ""
                last_ts = most_recent["last_activity_at"]

            if not is_active:
                status = "idle"
            else:
                working_keywords = (
                    "tool running",
                    "sequential tool running",
                    "executing tool",
                    "terminal command running",
                    "running tool",
                    "executing ",
                    "tool completed",
                    "patch",
                    "write_file",
                    "read_file",
                    "search_files",
                    "subagent running",
                )
                descs = [
                    (s["last_activity_description"] or "").lower()
                    for s in active_sessions
                    if s["last_activity_description"]
                ]
                if any(any(k in d for k in working_keywords) for d in descs):
                    status = "working"
                else:
                    status = "thinking"

            upd = (
                dt.datetime.fromtimestamp(last_ts, tz=LOCAL_TZ)
                if last_ts
                else now_dt
            )
            return {
                "status": status,
                "task": str(task),
                "task_summary": str(task),
                "subtask": str(subtask),
                "activity": str(activity),
                "active": is_active,
                "updated": upd.strftime("%H:%M"),
                "source": "hermes",
            }
        except Exception as exc:
            log_err("hermes_db", exc)
        finally:
            if con is not None:
                try:
                    con.close()
                except Exception:
                    pass

    # 2. Log Fallback Kontrolü (state.db yoksa veya okunamadıysa)
    log_path = base_dir / "logs" / "agent.log"
    if log_path.exists() and log_path.is_file():
        try:
            with open(log_path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 32768))
                tail_bytes = f.read()
            tail_text = tail_bytes.decode("utf-8", errors="replace")
            lines = [l.strip() for l in tail_text.splitlines() if l.strip()]
            if lines:
                ts_re = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
                last_dt = None
                last_line = ""
                for line in reversed(lines):
                    m = ts_re.match(line)
                    if m:
                        try:
                            last_dt = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=LOCAL_TZ)
                            last_line = line
                            break
                        except ValueError:
                            pass
                if last_dt:
                    diff_s = (now_dt - last_dt).total_seconds()
                    if diff_s <= 180:
                        recent_chunk = "\n".join(lines[-20:]).lower()
                        if any(k in recent_chunk for k in ("tool_executor", "tool ", "executing")):
                            status = "working"
                        elif any(k in recent_chunk for k in ("api call", "stream", "conversation_loop")):
                            status = "thinking"
                        else:
                            status = "working"
                        return {
                            "status": status,
                            "task": "Hermes Agent",
                            "task_summary": "Hermes Agent",
                            "subtask": "",
                            "activity": last_line,
                            "active": True,
                            "updated": last_dt.strftime("%H:%M"),
                            "source": "hermes_log",
                        }
                    else:
                        return {
                            "status": "idle",
                            "task": "Hermes Agent",
                            "task_summary": "Hermes Agent",
                            "subtask": "",
                            "activity": "",
                            "active": False,
                            "updated": last_dt.strftime("%H:%M"),
                            "source": "hermes_log",
                        }
        except Exception as exc:
            log_err("hermes_log", exc)

    # 3. Güvenli Boş Dönüş
    return {
        "status": "idle",
        "task": "",
        "task_summary": "",
        "subtask": "",
        "activity": "",
        "active": False,
        "updated": now_dt.strftime("%H:%M"),
        "source": "hermes",
    }


# ---------------------------------------------------------------------------
# Dikte Dictation App Status Listener
# ---------------------------------------------------------------------------
DEFAULT_DIKTE_DIR = Path(os.environ.get("DIKTE_DIR", r"D:\Apps\dikte"))
DEFAULT_DIKTE_STATE = Path(os.environ.get("DIKTE_STATE_PATH", r"D:\Apps\dikte\dikte.state"))


class DikteStatus(dict):
    """Dictionary-compatible status object that also supports direct string equality.

    Returned by fetch_dikte_status(). Status is one of:
      - 'idle'
      - 'recording'
      - 'transcribing'

    Examples:
        res = fetch_dikte_status()
        res == "idle"            # True (when status is idle)
        res["status"] == "idle"  # True
        res.status == "idle"     # True
        res.running              # True / False
        res.pid                  # PID or None
    """

    def __init__(
        self,
        status: str = "idle",
        running: bool = False,
        pid: Optional[int] = None,
        source: str = "default",
        err: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        data: Dict[str, Any] = {
            "status": status,
            "running": running,
            "pid": pid,
            "source": source,
        }
        if err is not None:
            data["err"] = err
        data.update(kwargs)
        super().__init__(data)

    @property
    def status(self) -> str:
        return str(self.get("status", "idle"))

    @property
    def running(self) -> bool:
        return bool(self.get("running", False))

    @property
    def pid(self) -> Optional[int]:
        return self.get("pid")

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, str):
            return self.get("status") == other
        return super().__eq__(other)

    def __str__(self) -> str:
        return self.get("status", "idle")

    def __repr__(self) -> str:
        return f"DikteStatus({dict(self)!r})"


def _normalize_dikte_status(raw: Any) -> Optional[str]:
    """Normalize state strings to 'idle', 'recording', or 'transcribing'."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if cleaned in ("recording", "record", "rec", "kayit", "kayıt", "listening", "listen"):
        return "recording"
    if cleaned in ("transcribing", "transcribe", "write", "writing", "yaziyor", "yazıyor", "yazi", "yazı"):
        return "transcribing"
    if cleaned in ("idle", "ready", "off", "standby", "beklemede", "bosta", "boşta"):
        return "idle"
    return None


def _find_dikte_process(dikte_dir: Optional[Path] = None) -> Optional[psutil.Process]:
    """Locate the active Dikte process via dikte.pid or psutil process table scan."""
    d_dir = dikte_dir or DEFAULT_DIKTE_DIR
    pid_file = d_dir / "dikte.pid"

    # 1. Fast check via pid file
    if pid_file.is_file():
        try:
            pid_txt = pid_file.read_text(encoding="utf-8", errors="replace").strip()
            if pid_txt.isdigit():
                pid = int(pid_txt)
                if psutil.pid_exists(pid):
                    p = psutil.Process(pid)
                    cmd = " ".join(p.cmdline()).lower()
                    name = p.name().lower()
                    if ("dikte.pyw" in cmd or "dikte.py" in cmd or name == "dikte.exe") and not any(
                        skip in cmd for skip in ("bekci.pyw", "serit_bekci", "pytest", "test_")
                    ):
                        return p
        except Exception:
            pass

    # 2. Table scan fallback
    try:
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmd = " ".join(p.info.get("cmdline") or []).lower()
                name = (p.info.get("name") or "").lower()
                if ("dikte.pyw" in cmd or "dikte.py" in cmd or name == "dikte.exe") and not any(
                    skip in cmd for skip in ("bekci.pyw", "serit_bekci", "pytest", "test_")
                ):
                    return p
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        pass

    return None


def fetch_dikte_status(
    state_file: Optional[Union[str, Path]] = None,
    dikte_dir: Optional[Union[str, Path]] = None,
    proc: Optional[Any] = None,
) -> DikteStatus:
    """Fetch Dikte dictation app status ('idle', 'recording', 'transcribing').

    Detection order:
    1. Check state_file (default: D:/Apps/dikte/dikte.state or DIKTE_STATE_PATH).
       Supports plain text or JSON (status/state/mode/phase keys).
    2. Check active dikte process (via PID, process table scan, or provided proc):
       - If proc has explicit state attribute (for test mocks), returns it.
       - If dikte.log exists, scans recent log markers:
         'hold -> dictation' -> 'recording'
         'Audio recorded:' -> 'transcribing'
         'Transcription completed' / 'Yazıya dökülemedi' -> 'idle'
       - Defaults to 'idle' when running but no active recording/transcribing event.
    3. Returns 'idle' (running=False) if no state file or process is active.
    """
    try:
        d_dir = Path(dikte_dir or DEFAULT_DIKTE_DIR)
        s_file = Path(state_file) if state_file is not None else (d_dir / "dikte.state" if dikte_dir else DEFAULT_DIKTE_STATE)

        # 1. Check state file
        if s_file.is_file():
            try:
                content = s_file.read_text(encoding="utf-8", errors="replace").strip()
                if content:
                    status_val = None
                    file_running: Optional[bool] = None
                    file_pid: Optional[int] = None
                    try:
                        parsed = json.loads(content)
                        if isinstance(parsed, dict):
                            for key in ("status", "state", "mode", "phase"):
                                if key in parsed and isinstance(parsed[key], str):
                                    status_val = parsed[key]
                                    break
                            file_running = parsed.get("running")
                            file_pid = parsed.get("pid")
                        elif isinstance(parsed, str):
                            status_val = parsed
                    except Exception:
                        status_val = content

                    norm = _normalize_dikte_status(status_val)
                    if norm:
                        # Determine running / pid
                        active_proc = proc or _find_dikte_process(d_dir)
                        is_run = bool(file_running) if file_running is not None else bool(active_proc)
                        pid = file_pid if file_pid is not None else (active_proc.pid if (active_proc and hasattr(active_proc, "pid")) else None)
                        return DikteStatus(status=norm, running=is_run, pid=pid, source="state_file")
            except Exception as f_exc:
                log_err("fetch_dikte_status_file", f_exc)

        # 2. Check active process
        active_proc = proc or _find_dikte_process(d_dir)
        if not active_proc:
            return DikteStatus(status="idle", running=False, pid=None, source="default")

        pid = getattr(active_proc, "pid", None)

        # Check explicit mock attribute
        mock_state = (
            getattr(active_proc, "dikte_state", None)
            or getattr(active_proc, "status_override", None)
            or getattr(active_proc, "state", None)
        )
        if mock_state:
            norm = _normalize_dikte_status(str(mock_state))
            if norm:
                return DikteStatus(status=norm, running=True, pid=pid, source="process")

        # Check dikte.log
        l_file = d_dir / "dikte.log"
        if l_file.is_file():
            try:
                size = l_file.stat().st_size
                with open(l_file, "r", encoding="utf-8", errors="replace") as f:
                    if size > 16384:
                        f.seek(size - 16384)
                    lines = f.readlines()
                for line in reversed(lines):
                    if "Transcription completed" in line or "Yazıya dökülemedi" in line or "Dikte başlatıldı" in line:
                        return DikteStatus(status="idle", running=True, pid=pid, source="log")
                    if "Audio recorded:" in line:
                        return DikteStatus(status="transcribing", running=True, pid=pid, source="log")
                    if "hold -> dictation" in line:
                        return DikteStatus(status="recording", running=True, pid=pid, source="log")
            except Exception as l_exc:
                log_err("fetch_dikte_status_log", l_exc)

        return DikteStatus(status="idle", running=True, pid=pid, source="process")

    except Exception as exc:
        log_err("fetch_dikte_status", exc)
        return DikteStatus(status="idle", running=False, pid=None, source="error", err="Dikte durumu okunamadı")
