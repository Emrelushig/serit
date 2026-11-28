"""opencode_usage.py - OpenCode yerel kullanım istatistikleri (token / maliyet).

Yalnızca OKUR: ``~/.local/share/opencode/opencode.db`` SQLite veritabanını
readonly modda açar. Ağ, kimlik doğrulama veya yazma yoktur. Veritabanı yoksa,
kilitliyse veya şeması beklenenden farklıysa boş durum döner; uydurma değer
üretilmez (dock'un genel "—" politikası).

Veri kaynağı:
  * ``session`` tablosu: toplam maliyet ve toplam token (hızlı toplam).
  * ``message`` tablosu: assistant mesajlarının ``tokens``/``cost`` alanları ve
    ``time_created`` (epoch ms) — bugünün kullanımı için.

KOTA BİLGİSİ: OpenCode Go canlı kota API'si (``GO_USAGE_URL``) 60 sn TTL önbellek
ve in-flight korumasıyla (arka plan iş parçacığından; asla GUI çizimi içinde
değil) sorgulanır. ``percent`` alanı KULLANILAN yüzde olduğu için kalan hak
``100 - percent`` olarak hesaplanır. API anahtarı auth.json'dan yalnızca bellek
içi okunur; asla loglanmaz/hata metnine yansıtılmaz. API'ye erişilemezse sahte
yüzde üretilmez — ``quota_windows = None`` dürüstçe bildirilir.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import threading
import time as _time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

_DATA_HOME = Path(
    os.environ.get("XDG_DATA_HOME")
    or (Path.home() / ".local" / "share")
)
DEFAULT_DB = _DATA_HOME / "opencode" / "opencode.db"

# Dürüst kimlik/kota durumları: yerel dosya eksikliği ücretsiz plan kanıtı DEĞİLDİR.
AUTH_STATUS_UNKNOWN = "Kota/Abonelik bilinmiyor"
AUTH_STATUS_KEY_UNVERIFIED = "Go anahtarı kayıtlı · Doğrulanmadı"
AUTH_STATUS_GO_API_VERIFIED = "Go API doğrulandı"
FREE_MODEL_SUFFIX = "-free"

# --- OpenCode Go canlı kota API'si ------------------------------------------
GO_USAGE_URL = "https://opencode.ai/zen/go/v1/usage"
QUOTA_TTL_S = 60.0
QUOTA_TIMEOUT_S = 8.0
# Cloudflare Error 1010: python-urllib/requests varsayılan UA engellenir.
QUOTA_USER_AGENT = "HermesAgent/1.0"
SOURCE_GO_API = "OpenCode Go API"
SOURCE_LOCAL_DB = "OpenCode yerel kayıtları"
QUOTA_STATUS_NONE = "Kota verisi yok · Yerel kullanım"
QUOTA_STATUS_ERROR = "Go kotası alınamadı"
# Test koşumlarında ağ çağrısı yapılmaması için modül düzeyinde kapatılabilir.
LIVE_QUOTA_ENABLED = True

# "10 Kas 23:44" biçimi için kısa Türkçe ay adları.
_TR_MONTHS_SHORT = ("Oca", "Şub", "Mar", "Nis", "May", "Haz",
                    "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara")


def _as_int(val: Any) -> int:
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def _as_float(val: Any) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if (f != f or f in (float("inf"), float("-inf"))) else max(0.0, f)


def _local_tz(now: dt.datetime) -> dt.tzinfo:
    return now.tzinfo or dt.datetime.now().astimezone().tzinfo or dt.timezone.utc


def _day_start_ms(day: dt.date, tz: dt.tzinfo) -> int:
    return int(dt.datetime.combine(day, dt.time.min, tzinfo=tz).timestamp() * 1000)


def empty_state(now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Veri yokken dönen nötr durum."""
    now = now or dt.datetime.now().astimezone()
    return {
        "available": False,
        "today_tokens": 0,
        "today_input": 0,
        "today_output": 0,
        "today_reasoning": 0,
        "today_cache_read": 0,
        "today_cache_write": 0,
        "today_cost": 0.0,
        "today_sessions": 0,
        # Kayan 24 saatlik pencere (gece yarısı sıfırlanmasını önler)
        "recent_tokens": 0,
        "recent_input": 0,
        "recent_output": 0,
        "recent_reasoning": 0,
        "recent_cache_read": 0,
        "recent_cost": 0.0,
        "recent_sessions": 0,
        "total_tokens": 0,
        "total_cost": 0.0,
        "total_sessions": 0,
        "updated": now.strftime("%H:%M"),
        "err": None,
        # Kota bilgisi: canlı Go API'den gelir; erişilemezse None (sahte yok)
        "quota_windows": None,
        "quota_supported": False,
        "quota_status": QUOTA_STATUS_NONE,
        "quota_err": None,
        "auth_status": None,
        "source": None,
        "fetched_at": None,
    }


def summarize(records: Iterable[Dict[str, Any]], now: dt.datetime, days: int = 1) -> Dict[str, Any]:
    """Saf özet: kayıtlardan son ``days`` günün token/maliyet toplamını çıkarır.

    Her kayıt: ``{"session_id": str, "created_ms": int, "cost": float, "model": str,
    "provider": str,
    "tokens": {"input": int, "output": int, "reasoning": int,
               "cache": {"read": int, "write": int}}}``
    """
    tz = _local_tz(now)
    start_day = now.date() - dt.timedelta(days=max(0, int(days) - 1))
    since_ms = _day_start_ms(start_day, tz)
    since24_ms = int((now - dt.timedelta(hours=24)).timestamp() * 1000)

    inp = out = reason = cache_r = cache_w = tokens_total = 0
    cost = 0.0
    cost_all = 0.0
    sessions = set()
    r_in = r_out = r_reason = r_cr = r_cw = 0
    r_cost = 0.0
    r_sessions = set()
    r_models: Dict[str, int] = {}
    t_models: Dict[str, int] = {}
    # Provider kırılımı (providerID bazlı): "opencode", "opencode-go", "unknown" vb.
    r_by_provider: Dict[str, int] = {}
    t_by_provider: Dict[str, int] = {}

    for rec in records:
        if not isinstance(rec, dict):
            continue
        try:
            created = int(rec.get("created_ms"))
        except (TypeError, ValueError):
            continue
        tokens = rec.get("tokens")
        if not isinstance(tokens, dict):
            continue
        t_in = _as_int(tokens.get("input"))
        t_out = _as_int(tokens.get("output"))
        t_reason = _as_int(tokens.get("reasoning"))
        cache = tokens.get("cache")
        c_read = _as_int(cache.get("read")) if isinstance(cache, dict) else 0
        c_write = _as_int(cache.get("write")) if isinstance(cache, dict) else 0
        t_total = _as_int(tokens.get("total")) or (t_in + t_out + t_reason + c_read + c_write)
        c_cost = _as_float(rec.get("cost"))
        provider = str(rec.get("provider") or "unknown") or "unknown"

        tokens_total += t_total
        cost_all += c_cost
        sid = rec.get("session_id")
        model = str(rec.get("model") or "")

        if created >= since24_ms:
            r_in += t_in
            r_out += t_out
            r_reason += t_reason
            r_cr += c_read
            r_cw += c_write
            r_cost += c_cost
            if sid:
                r_sessions.add(str(sid))
            if model:
                r_models[model] = r_models.get(model, 0) + t_total
            r_by_provider[provider] = r_by_provider.get(provider, 0) + t_total

        if created < since_ms:
            continue
        inp += t_in
        out += t_out
        reason += t_reason
        cache_r += c_read
        cache_w += c_write
        cost += c_cost
        if sid:
            sessions.add(str(sid))
        if model:
            t_models[model] = t_models.get(model, 0) + t_total
        t_by_provider[provider] = t_by_provider.get(provider, 0) + t_total

    return {
        "today_tokens": inp + out + reason + cache_r + cache_w,
        "today_input": inp,
        "today_output": out,
        "today_reasoning": reason,
        "today_cache_read": cache_r,
        "today_cache_write": cache_w,
        "today_cost": round(cost, 4),
        "today_sessions": len(sessions),
        "recent_tokens": r_in + r_out + r_reason + r_cr + r_cw,
        "recent_input": r_in,
        "recent_output": r_out,
        "recent_reasoning": r_reason,
        "recent_cache_read": r_cr,
        "recent_cost": round(r_cost, 4),
        "recent_sessions": len(r_sessions),
        "recent_by_model": r_models,
        "today_by_model": t_models,
        "recent_by_provider": r_by_provider,
        "today_by_provider": t_by_provider,
        "_msg_tokens_all": tokens_total,
        "_msg_cost_all": round(cost_all, 4),
    }


# Günlük kullanım için taranacak en fazla mesaj. Mesajlar kronolojik eklendiğinden
# rowid azalan sırada okunur; kesimden eski ilk satırda durulur. Böylece 60 s'lik
# tazeleme, veritabanı büyüdükçe tüm tabloyu JSON-parse etmez.
_MAX_SCAN_MESSAGES = 1500


def _load_message_records(con: sqlite3.Connection, since_ms: int) -> List[Dict[str, Any]]:
    # 1) Yalnız hafif sütunlarla son N mesajın zamanını oku (JSON parse yok).
    meta = con.execute(
        "select rowid, session_id, time_created from message order by rowid desc limit ?",
        (_MAX_SCAN_MESSAGES,),
    ).fetchall()
    wanted = [(int(rowid), str(sid or ""), _as_int(created))
              for rowid, sid, created in meta if _as_int(created) >= since_ms]
    if not wanted:
        return []

    # 2) Yalnız o satırların JSON gövdesini getir (SQLite parametre sınırı için 500'lük parçalar).
    by_rowid = {rowid: (sid, created) for rowid, sid, created in wanted}
    ids = list(by_rowid.keys())
    out: List[Dict[str, Any]] = []
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        placeholders = ",".join("?" for _ in chunk)
        rows = con.execute(
            f"select rowid, data from message where rowid in ({placeholders})",
            tuple(chunk),
        )
        for rowid, data in rows:
            try:
                payload = json.loads(data) if isinstance(data, (str, bytes)) else data
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            tokens = payload.get("tokens")
            if not isinstance(tokens, dict):
                continue
            sid, created_ms = by_rowid[int(rowid)]
            out.append({
                "session_id": sid,
                "created_ms": created_ms,
                "cost": _as_float(payload.get("cost")),
                "model": str(payload.get("modelID") or ""),
                "provider": str(payload.get("providerID") or ""),
                "tokens": tokens,
            })
    return out


def read_usage(
    db_path: Optional[Path] = None,
    now: Optional[dt.datetime] = None,
    days: int = 1,
) -> Dict[str, Any]:
    """OpenCode veritabanından son ``days`` günün kullanımını okur.

    Asla istisna fırlatmaz; hata durumunda ``empty_state`` benzeri bir sözlük döner.
    Hata varsa ``err`` alanı doldurulur ve ``available = False`` olur.
    """
    now = now or dt.datetime.now().astimezone()
    path = Path(db_path) if db_path is not None else DEFAULT_DB
    state = empty_state(now)

    # auth.json kontrolü: key varlığına bakarız, değerini asla loglama/döndürme.
    # Dürüstlük kuralı: auth.json yoksa/boşsa bu "ücretsiz" kanıtı DEĞİLDİR — bilinmiyorum.
    try:
        if _read_go_auth_key() is not None:
            # Go bakiyesi çevrimdışı doğrulanamaz; kayıtlı ama doğrulanmamış durumda.
            state["auth_provider"] = "opencode-go"
            state["key_present"] = True
            state["auth_status"] = AUTH_STATUS_KEY_UNVERIFIED
        else:
            state["auth_status"] = AUTH_STATUS_UNKNOWN
            state["key_present"] = False
    except Exception:
        state["auth_status"] = AUTH_STATUS_UNKNOWN
        state["key_present"] = False

    if not path.exists():
        state["available"] = False
        state["err"] = None
        _maybe_fetch_quota(state)
        return state

    con: Optional[sqlite3.Connection] = None
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1.0)
        con.execute("pragma query_only = on")

        row = con.execute(
            "select coalesce(sum(cost), 0), "
            "coalesce(sum(tokens_input + tokens_output + tokens_cache_read), 0), "
            "count(*) from session"
        ).fetchone()
        if row is not None:
            state["total_cost"] = round(_as_float(row[0]), 4)
            state["total_tokens"] = _as_int(row[1])
            state["total_sessions"] = _as_int(row[2])

        tz = _local_tz(now)
        start_day = now.date() - dt.timedelta(days=max(0, int(days) - 1))
        since_ms = _day_start_ms(start_day, tz)
        # "recent" (son 24 sa) penceresi için gün başından daha geriye gidebiliriz.
        load_since = min(since_ms, int((now - dt.timedelta(hours=24)).timestamp() * 1000))
        records = _load_message_records(con, load_since)
        summary = summarize(records, now, days=days)
        summary.pop("_msg_tokens_all", None)
        summary.pop("_msg_cost_all", None)
        state.update(summary)
        state["available"] = True
        state["updated"] = now.strftime("%H:%M")
        state["err"] = None
        _maybe_fetch_quota(state)
        return state
    except Exception as exc:
        # Bozuk/kilitli/şeması farklı veritabanı: hata kaydedilir, sessizce yutulmaz.
        state["available"] = False
        state["err"] = str(exc)
        _maybe_fetch_quota(state)
        return state
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


# ============================================================================
# OpenCode Go canlı kota API'si (3 pencere: 5 saat / haftalık / aylık)
# ============================================================================

_QUOTA_WINDOWS_ORDER: tuple = (
    ("five_hour", "rolling", "5 saatlik kalan"),
    ("weekly", "weekly", "Haftalık kalan"),
    ("monthly", "monthly", "Aylık kalan"),
)

_QUOTA_LOCK = threading.Lock()
_QUOTA_COND = threading.Condition(_QUOTA_LOCK)
_QUOTA_CACHE: Dict[str, Any] = {"at": 0.0, "result": None, "in_flight": False}


def _reset_quota_cache_for_tests() -> None:
    """Yalnızca testler: TTL önbelleğini sıfırlar."""
    with _QUOTA_COND:
        _QUOTA_CACHE["at"] = 0.0
        _QUOTA_CACHE["result"] = None
        _QUOTA_CACHE["in_flight"] = False
        _QUOTA_COND.notify_all()


def _default_auth_path() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
    return base / "opencode" / "auth.json"


def _read_go_auth_key(auth_path: Optional[Path] = None) -> Optional[str]:
    """auth.json'dan Go API anahtarını okur (yalnız bellek içi; asla loglanmaz).

    Sıra: ['opencode-go']['key'|'apiKey'|'token'], sonra kök ['key'|'apiKey'|'token'].
    """
    path = Path(auth_path) if auth_path is not None else _default_auth_path()
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    go = data.get("opencode-go")
    if isinstance(go, dict):
        for field in ("key", "apiKey", "token"):
            k = go.get(field)
            if isinstance(k, str) and k.strip():
                return k.strip()
    for field in ("key", "apiKey", "token"):
        k = data.get(field)
        if isinstance(k, str) and k.strip():
            return k.strip()
    return None


def format_reset_display_tr(reset_val: Any, now_local: Optional[dt.datetime] = None) -> str:
    """ISO sıfırlanma zamanını '10 Kas 23:44' TR biçimine çevirir; bilinmiyorsa '--'."""
    if not reset_val or not isinstance(reset_val, (str, dt.datetime)):
        return "--"
    target: Optional[dt.datetime] = None
    if isinstance(reset_val, dt.datetime):
        target = reset_val
    else:
        try:
            target = dt.datetime.fromisoformat(str(reset_val).strip().replace("Z", "+00:00"))
        except ValueError:
            return "--"
    if target.tzinfo is None:
        target = target.replace(tzinfo=dt.timezone.utc)
    if now_local is not None and now_local.tzinfo is not None:
        local = target.astimezone(now_local.tzinfo)
    elif now_local is not None:
        local = target.astimezone(now_local.tzinfo or dt.timezone.utc)
    else:
        local = target.astimezone()
    return f"{local.day} {_TR_MONTHS_SHORT[local.month - 1]} {local.hour:02d}:{local.minute:02d}"


def _clamp_pct(val: Any) -> Optional[float]:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return max(0.0, min(100.0, f))


def _map_single_window(raw: Any, label: str, now_local: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Tek pencereyi (rolling/weekly/monthly) standart limits sözlüğüne çevirir.

    CRITICAL: ham ``percent`` KULLANILAN yüzdedir; ``remaining_percent = 100 - percent``.
    """
    base: Dict[str, Any] = {
        "label": label,
        "remaining_percent": None,
        "used_percent": None,
        "reset_at": None,
        "reset_display": "--",
        "status": "not_provided",
        "disabled": False,
        "display_text": "—",
    }
    if not isinstance(raw, dict) or not raw:
        return base

    reset_at = raw.get("resetsAt")
    base["reset_at"] = reset_at if isinstance(reset_at, str) else None
    base["reset_display"] = format_reset_display_tr(base["reset_at"], now_local)

    status_raw = str(raw.get("status") or "").strip().lower()
    if status_raw == "disabled":
        base["status"] = "disabled"
        base["disabled"] = True
        return base

    used = _clamp_pct(raw.get("percent"))
    if used is None:
        base["status"] = "unknown"
        return base

    rem = max(0.0, min(100.0, 100.0 - used))
    base["status"] = "known"
    base["used_percent"] = used
    base["remaining_percent"] = rem
    base["display_text"] = f"%{int(round(rem))}"
    return base


def map_usage_windows(payload: Any, now_local: Optional[dt.datetime] = None) -> Dict[str, Dict[str, Any]]:
    """Ham /usage JSON'unu standart 3 pencereli limits sözleşmesine çevirir (saf)."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    out: Dict[str, Dict[str, Any]] = {}
    for out_key, raw_key, label in _QUOTA_WINDOWS_ORDER:
        out[out_key] = _map_single_window(usage.get(raw_key), label, now_local)
    return out


def _http_get_json(url: str, headers: Dict[str, str], timeout_s: float) -> Any:
    """httpx GET → JSON. Testler bu fonksiyonu patch'leyerek ağı taklit eder."""
    import httpx  # geç içe aktarma: modül yükleme maliyeti düşük kalsın

    resp = httpx.get(url, headers=headers, timeout=timeout_s)
    resp.raise_for_status()
    return resp.json()


def _quota_state_error() -> Dict[str, Any]:
    # Hata ayrıntısı (str(exc)) URL/anahtar içerebilir; yalnızca tür bildirilir.
    return {
        "ok": False,
        "quota_supported": False,
        "quota_windows": None,
        "quota_status": QUOTA_STATUS_ERROR,
        "auth_status": None,
        "source": None,
        "fetched_at": _time.time(),
        "quota_err": QUOTA_STATUS_ERROR,
    }


def _fetch_go_quota_uncached(key: str, fetcher: Optional[Callable[[str, Dict[str, str], float], Any]]) -> Dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
        "User-Agent": QUOTA_USER_AGENT,
    }
    try:
        payload = (fetcher or _http_get_json)(GO_USAGE_URL, headers, QUOTA_TIMEOUT_S)
        windows = map_usage_windows(payload)
        return {
            "ok": True,
            "quota_supported": True,
            "quota_windows": windows,
            "quota_status": AUTH_STATUS_GO_API_VERIFIED,
            "auth_status": AUTH_STATUS_GO_API_VERIFIED,
            "source": SOURCE_GO_API,
            "fetched_at": _time.time(),
            "quota_err": None,
        }
    except Exception as exc:  # noqa: BLE001 — genel yakalama; ayrıntı sızdırılmaz
        del exc  # yalnızca türü güvenlidir; mesaj anahtar/URL içerebilir
        return _quota_state_error()


def fetch_go_quota(
    force: bool = False,
    auth_path: Optional[Path] = None,
    fetcher: Optional[Callable[[str, Dict[str, str], float], Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Go /usage API'sini 60 sn TTL önbellek ve in-flight korumasıyla sorgular.

    - Anahtar yoksa None döner (ağ çağrısı hiç denenmez; sahte %100 üretilmez).
    - Eşzamanlı çağrılar tek HTTP isteğine indirgenir (ağ I/O süresince kilit tutulmaz).
    - Hata durumunda dürüst hata durumu döner; asla istisna fırlatmaz.
    """
    if not LIVE_QUOTA_ENABLED:
        return None
    key = _read_go_auth_key(auth_path)
    if not key:
        return None
    with _QUOTA_COND:
        if _QUOTA_CACHE.get("in_flight"):
            while _QUOTA_CACHE.get("in_flight"):
                _QUOTA_COND.wait(timeout=QUOTA_TIMEOUT_S + 2.0)
            if _QUOTA_CACHE["result"] is not None:
                return _QUOTA_CACHE["result"]
        if not force:
            age = _time.time() - _QUOTA_CACHE["at"]
            if _QUOTA_CACHE["result"] is not None and age < QUOTA_TTL_S:
                return _QUOTA_CACHE["result"]
        _QUOTA_CACHE["in_flight"] = True

    result: Optional[Dict[str, Any]] = None
    try:
        result = _fetch_go_quota_uncached(key, fetcher)
        return result
    finally:
        with _QUOTA_COND:
            if result is not None:
                _QUOTA_CACHE["at"] = _time.time()
                _QUOTA_CACHE["result"] = result
            _QUOTA_CACHE["in_flight"] = False
            _QUOTA_COND.notify_all()


def _apply_quota_state(state: Dict[str, Any], quota: Optional[Dict[str, Any]]) -> None:
    """Canlı kota sonucunu yerel kullanım durumuna ayrı alanlarla birleştirir.

    Yerel DB metrikleri (today/recent/token/maliyet) korunur; yalnızca kota
    alanları güncellenir.
    """
    if not isinstance(quota, dict):
        return
    if quota.get("ok") and quota.get("quota_supported"):
        state["quota_supported"] = True
        state["quota_windows"] = quota.get("quota_windows")
        state["quota_status"] = AUTH_STATUS_GO_API_VERIFIED
        state["auth_status"] = AUTH_STATUS_GO_API_VERIFIED
        state["source"] = SOURCE_GO_API
        state["fetched_at"] = quota.get("fetched_at")
        state["quota_err"] = None
    else:
        # Sahte kalan üretme: pencereler None kalır, hata durumu dürüstçe bildirilir.
        state["quota_supported"] = False
        state["quota_windows"] = None
        state["quota_status"] = quota.get("quota_status") or QUOTA_STATUS_ERROR
        state["quota_err"] = quota.get("quota_err") or QUOTA_STATUS_ERROR


def _maybe_fetch_quota(state: Dict[str, Any]) -> None:
    """Arka plan tazelemede canlı kotayı dener; GUI çiziminden çağrılmamalıdır.

    Test ortamlarında (pytest) ağ çağrısı hiç yapılmaz.
    """
    if not LIVE_QUOTA_ENABLED or "PYTEST_CURRENT_TEST" in os.environ:
        return
    try:
        _apply_quota_state(state, fetch_go_quota())
    except Exception as exc:  # noqa: BLE001 — kota başarısızlığı yerel veriyi bozmamalı
        del exc
        state["quota_err"] = QUOTA_STATUS_ERROR
