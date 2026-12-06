"""grok_usage.py - Hermes içindeki Grok (xAI) kullanımı (token / oturum).

Yalnızca OKUR: Hermes'in ``state.db`` SQLite oturum veritabanını readonly modda
açar; ağ, kimlik doğrulama veya yazma yoktur. ``opencode_usage`` ile aynı sözlük
şeklini döndürür; böylece şeritteki kart ve panel aynı çizim kodunu kullanır.

Veri kaynağı: ``sessions`` tablosu, ``billing_provider`` 'xai' / 'xai-oauth' veya
``model`` 'grok%' olan satırlar. Zaman damgası olarak oturumun son etkinliği
(yoksa başlangıcı) kullanılır. Oturum ortasında model değiştirilirse token'lar
oturumun kayıtlı modeline yazılır (Hermes oturum düzeyinde tutar).

KOTA: Arka plan işçisi ``read_usage_with_quota`` üzerinden resmî Grok Build
istemcisinin bildirdiği abonelik kotasını ayrı alanlarda birleştirir.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

import opencode_usage as _base  # saf yardımcılar: summarize, empty_state
import grok_quota

_HERMES_HOME = Path(
    os.environ.get("HERMES_HOME")
    or (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "hermes")
)
DEFAULT_DB = _HERMES_HOME / "state.db"
AUTH_FILE = _HERMES_HOME / "auth.json"

# opencode_panel'in beklediği sabit adlarıyla (panel bu modülü opencode_usage diye içe alır)
AUTH_STATUS_UNKNOWN = "Grok girişi bulunamadı"
AUTH_STATUS_KEY_UNVERIFIED = "X aboneliği bağlı (xai-oauth)"
AUTH_STATUS_GO_API_VERIFIED = grok_quota.VERIFIED
FREE_MODEL_SUFFIX = "-free"
SOURCE_GO_API = grok_quota.SOURCE
SOURCE_LOCAL_DB = "Hermes kayıtları"
QUOTA_STATUS_NONE = "Abonelik kotası xAI'dan alınamıyor"
QUOTA_STATUS_ERROR = QUOTA_STATUS_NONE


format_token_count = getattr(_base, "format_token_count", None)
format_reset_display_tr = _base.format_reset_display_tr


def _has_xai_login(auth_path: Optional[Path] = None) -> bool:
    """auth.json'da xai-oauth kaydı var mı (değer asla okunup döndürülmez)."""
    path = Path(auth_path) if auth_path is not None else AUTH_FILE
    try:
        import json
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        pool = (data.get("credential_pool") or {}).get("xai-oauth") or []
        return bool(pool) or bool((data.get("providers") or {}).get("xai-oauth"))
    except Exception:
        return False


def empty_state(now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    state = _base.empty_state(now)
    state["quota_status"] = QUOTA_STATUS_NONE
    state["brand"] = "grok"
    return state


def read_usage(
    db_path: Optional[Path] = None,
    now: Optional[dt.datetime] = None,
    days: int = 1,
    auth_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Hermes oturumlarından Grok kullanımını okur. Asla istisna fırlatmaz."""
    now = now or dt.datetime.now().astimezone()
    path = Path(db_path) if db_path is not None else DEFAULT_DB
    state = empty_state(now)
    logged_in = _has_xai_login(auth_path)
    state["key_present"] = logged_in
    state["auth_provider"] = "xai-oauth" if logged_in else None
    state["auth_status"] = AUTH_STATUS_KEY_UNVERIFIED if logged_in else AUTH_STATUS_UNKNOWN

    if not path.exists():
        return state

    con: Optional[sqlite3.Connection] = None
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1.0)
        con.execute("pragma query_only = on")
        where = (
            "(lower(coalesce(billing_provider,'')) in ('xai','xai-oauth') "
            "or lower(coalesce(model,'')) like 'grok%' "
            "or lower(coalesce(model,'')) like 'x-ai/grok%')"
        )
        has_smu = bool(
            con.execute(
                "select 1 from sqlite_master where type='table' and name='session_model_usage'"
            ).fetchone()
        )
        since = (now - dt.timedelta(days=max(1, int(days)) + 1)).timestamp()
        if has_smu:
            # Gerçek model bazlı tablo: model değişen oturumlarda Anthropic token'ları Grok'a sızmaz.
            row = con.execute(
                "select coalesce(sum(input_tokens + output_tokens + cache_read_tokens"
                " + cache_write_tokens + reasoning_tokens), 0), count(distinct session_id)"
                " from session_model_usage where " + where
            ).fetchone()
            if row is not None:
                state["total_tokens"] = int(row[0] or 0)
                state["total_sessions"] = int(row[1] or 0)
                state["total_cost"] = 0.0
            rows = con.execute(
                "select session_id, model, billing_provider, input_tokens, output_tokens, reasoning_tokens,"
                " cache_read_tokens, cache_write_tokens,"
                " coalesce(last_seen, first_seen) as ts"
                " from session_model_usage where " + where + " and coalesce(last_seen, first_seen) >= ?",
                (since,),
            ).fetchall()
            state["usage_table"] = "session_model_usage"
        else:
            row = con.execute(
                "select coalesce(sum(input_tokens + output_tokens + cache_read_tokens"
                " + cache_write_tokens + reasoning_tokens), 0), count(*) from sessions where " + where
            ).fetchone()
            if row is not None:
                state["total_tokens"] = int(row[0] or 0)
                state["total_sessions"] = int(row[1] or 0)
                state["total_cost"] = 0.0
            rows = con.execute(
                "select id, model, billing_provider, input_tokens, output_tokens, reasoning_tokens,"
                " cache_read_tokens, cache_write_tokens,"
                " coalesce(last_activity_at, ended_at, started_at) as ts"
                " from sessions where " + where + " and coalesce(last_activity_at, ended_at, started_at) >= ?",
                (since,),
            ).fetchall()
            state["usage_table"] = "sessions"
        records = [
            {
                "session_id": r[0],
                "created_ms": int(float(r[8]) * 1000),
                "cost": 0.0,  # abonelik: token başı ücret yok
                "model": str(r[1] or "grok"),
                "provider": str(r[2] or "xai"),
                "tokens": {
                    "input": int(r[3] or 0),
                    "output": int(r[4] or 0),
                    "reasoning": int(r[5] or 0),
                    "cache": {"read": int(r[6] or 0), "write": int(r[7] or 0)},
                },
            }
            for r in rows
        ]
        summary = _base.summarize(records, now, days=days)
        summary.pop("_msg_tokens_all", None)
        summary.pop("_msg_cost_all", None)
        state.update(summary)
        state["available"] = True
        state["source"] = SOURCE_LOCAL_DB
        state["updated"] = now.strftime("%H:%M")
        state["err"] = None
        return state
    except Exception as exc:  # kilitli/şema farklı: dürüstçe bildir
        state["available"] = False
        state["err"] = str(exc)
        return state
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def read_usage_with_quota(
    db_path: Optional[Path] = None,
    now: Optional[dt.datetime] = None,
    days: int = 1,
    auth_path: Optional[Path] = None,
    *,
    force: bool = False,
) -> Dict[str, Any]:
    """Read local usage plus independent subscription quota from the background worker."""
    state = read_usage(db_path=db_path, now=now, days=days, auth_path=auth_path)
    state.update(grok_quota.read_quota(now=now, force=force))
    return state


def quota_summary(data: Dict[str, Any]) -> str:
    item = grok_quota.window(data)
    if item is None:
        return str(data.get("quota_status") or QUOTA_STATUS_NONE)
    _, window = item
    percentage = window["remaining_percent"]
    value = "—" if percentage is None else f"%{percentage:g}"
    text = f"Grok · {window['label']}: {value}"
    reset = window.get("reset_display")
    return f"{text} · yenilenme {reset}" if reset and reset != "--" else text


if __name__ == "__main__":  # elle kontrol: python grok_usage.py
    import json as _json
    print(_json.dumps(read_usage(), ensure_ascii=False, indent=2, default=str))
