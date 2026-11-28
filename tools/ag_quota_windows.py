"""ag_quota_windows.py - Backend parser and retriever for Antigravity quota summary endpoint.

Connects to Google Cloud Code /v1internal:retrieveUserQuotaSummary.
Extracts separate weekly and five_hour quota windows per group and per account.
Derives legacy binding usage percentage without losing raw window data.
Never logs or leaks credentials or tokens.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PRIMARY_ENDPOINT_HOST = "https://daily-cloudcode-pa.googleapis.com"
PRIMARY_ENDPOINT_URL = f"{PRIMARY_ENDPOINT_HOST}/v1internal:retrieveUserQuotaSummary"


def resolve_account_alias(identifier: str) -> str:
    """Map account email or filename to consistent display alias."""
    s = (identifier or "").lower()
    if "exampleteam" in s:
        return "TEAM"
    if "studio" in s:
        return "Studio"
    if "personalb" in s:
        return "Personalb"
    if "personala" in s:
        return "Personala"
    if "@" in identifier:
        return identifier.split("@")[0]
    return identifier or "Antigravity"


def compute_binding_usage(limits: Dict[str, Any]) -> Tuple[Optional[float], Optional[str]]:
    """Compute legacy (used_percent, reset_at) from multi-window limits.

    Rules:
    - If weekly is exhausted (remaining 0% or five_hour disabled=True), used_percent is 100.0%.
    - If both weekly and five_hour are active, the more constraining (lower remaining) binds.
    - If five_hour is disabled (e.g. weekly reached), weekly binds.
    - If only one window is known, that window binds.
    - If neither window has a known percentage, used_percent is None (never invent percentages).
    """
    w = limits.get("weekly") or {}
    f = limits.get("five_hour") or {}

    w_known = (w.get("status") == "known" and w.get("remaining_percent") is not None)
    f_known = (f.get("status") == "known" and f.get("remaining_percent") is not None)

    # Weekly exhausted case
    if w_known and w.get("remaining_percent") == 0.0:
        return (100.0, w.get("reset_at"))

    if w_known and f_known:
        if f.get("disabled"):
            rem = float(w["remaining_percent"])
            return (round(100.0 - rem, 1), w.get("reset_at"))
        w_rem = float(w["remaining_percent"])
        f_rem = float(f["remaining_percent"])
        if w_rem <= f_rem:
            return (round(100.0 - w_rem, 1), w.get("reset_at"))
        else:
            return (round(100.0 - f_rem, 1), f.get("reset_at"))

    if w_known:
        rem = float(w["remaining_percent"])
        return (round(100.0 - rem, 1), w.get("reset_at"))

    if f_known and not f.get("disabled"):
        rem = float(f["remaining_percent"])
        return (round(100.0 - rem, 1), f.get("reset_at"))

    return (None, None)


def parse_quota_summary_response(
    res_json: Any,
    alias: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Parse /v1internal:retrieveUserQuotaSummary response JSON into normalized items.

    Each item carries:
    - label: '{alias} · {group_name}' or '{group_name}'
    - account: alias
    - name: group_name (e.g. 'Gemini Models', 'Claude and GPT models', 'Gemini 4 Argon')
    - used_percent: binding used percent (float or None)
    - reset_at: binding reset_at ISO string (or None)
    - limits: {
        'weekly': {
            'remaining_percent': float | None,
            'reset_at': str | None,
            'disabled': bool,
            'status': 'known' | 'not_provided' | 'error'
        },
        'five_hour': {
            'remaining_percent': float | None,
            'reset_at': str | None,
            'disabled': bool,
            'status': 'known' | 'not_provided' | 'error'
        }
      }
    """
    if not isinstance(res_json, dict):
        return []

    groups = res_json.get("groups")
    if not isinstance(groups, list):
        return []

    parsed_items: List[Dict[str, Any]] = []

    for g in groups:
        if not isinstance(g, dict):
            continue

        group_name = str(g.get("displayName") or "Unknown").strip()
        buckets = g.get("buckets")
        if not isinstance(buckets, list) or not buckets:
            continue

        limits: Dict[str, Dict[str, Any]] = {
            "weekly": {
                "remaining_percent": None,
                "reset_at": None,
                "disabled": False,
                "status": "not_provided",
            },
            "five_hour": {
                "remaining_percent": None,
                "reset_at": None,
                "disabled": False,
                "status": "not_provided",
            },
        }

        for b in buckets:
            if not isinstance(b, dict):
                continue
            window = b.get("window")
            if window == "weekly":
                limit_key = "weekly"
            elif window in ("5h", "five_hour"):
                limit_key = "five_hour"
            else:
                continue

            rem_frac = b.get("remainingFraction")
            if rem_frac is not None:
                try:
                    rf_val = float(rem_frac)
                    rem_pct = max(0.0, min(100.0, round(rf_val * 100.0, 1)))
                except (ValueError, TypeError):
                    rem_pct = None
            else:
                rem_pct = None

            reset_raw = b.get("resetTime")
            reset_at = str(reset_raw).strip() if (reset_raw and isinstance(reset_raw, str) and str(reset_raw).strip()) else None
            disabled = bool(b.get("disabled", False))

            limits[limit_key] = {
                "remaining_percent": rem_pct,
                "reset_at": reset_at,
                "disabled": disabled,
                "status": "known",
            }

        binding_used, binding_reset_at = compute_binding_usage(limits)
        label = f"{alias} · {group_name}" if alias else group_name

        parsed_items.append({
            "label": label,
            "account": alias,
            "name": group_name,
            "used_percent": binding_used,
            "reset_at": binding_reset_at,
            "limits": limits,
        })

    return parsed_items


def fetch_account_quota_summary(
    mod: Any,
    auth_file: Path,
    http_timeout: float = 4.0,
) -> Optional[Tuple[str, List[Dict[str, Any]], str]]:
    """Fetch quota summary for a single account auth file via retrieveUserQuotaSummary."""
    try:
        raw_text = auth_file.read_text(encoding="utf-8")
        auth = json.loads(raw_text)
    except Exception:
        return None

    if not isinstance(auth, dict) or auth.get("disabled"):
        return None

    email = auth.get("email") or auth_file.stem.replace("antigravity-", "")
    alias = resolve_account_alias(email)

    try:
        token = mod._ag_token(auth)
    except Exception:
        token = None

    if not token:
        return None

    body = json.dumps({"project": auth.get("project_id") or ""}).encode()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "antigravity/hub/2.28.2 darwin/arm64",
    }

    # Primary and sole trusted endpoint is daily-cloudcode-pa.
    # Fallback to prod cloudcode-pa is strictly forbidden because it returns fake 100% data.
    custom_hosts = getattr(mod, "_AG_HOSTS", None)
    if custom_hosts and isinstance(custom_hosts, (list, tuple)):
        allowed = [h for h in custom_hosts if "cloudcode-pa.googleapis.com" not in h or "daily-cloudcode-pa" in h]
        hosts = tuple(allowed) if allowed else (PRIMARY_ENDPOINT_HOST,)
    else:
        hosts = (PRIMARY_ENDPOINT_HOST,)

    acc_data: Optional[Dict[str, Any]] = None
    used_host: Optional[str] = None
    for host in hosts:
        try:
            url = f"{host}/v1internal:retrieveUserQuotaSummary"
            acc_data = mod._ag_post(url, body, headers, timeout=http_timeout)
            if acc_data and isinstance(acc_data, dict) and acc_data.get("groups"):
                used_host = host
                break
        except Exception:
            continue

    if acc_data and isinstance(acc_data, dict) and acc_data.get("groups"):
        items = parse_quota_summary_response(acc_data, alias=alias)
        if items:
            return (alias, items, used_host or PRIMARY_ENDPOINT_HOST)

    return None


def fetch_antigravity_windows(
    mod: Any,
    http_timeout: float = 4.0,
    auth_files: Optional[List[Path]] = None,
) -> Dict[str, Any]:
    """Execute multi-account Antigravity quota retrieval concurrently."""
    fetched_at = (
        mod._iso(datetime.now(timezone.utc))
        if hasattr(mod, "_iso")
        else datetime.now(timezone.utc).isoformat()
    )

    if auth_files is not None:
        files = list(auth_files)
    else:
        try:
            files = sorted(mod._ag_dir().glob("auth/antigravity-*.json"))
        except Exception:
            files = []

    def _sort_key(p: Path) -> int:
        n = p.name.lower()
        if "personala" in n:
            return 0
        if "exampleteam" in n:
            return 1
        if "studio" in n:
            return 2
        if "personalb" in n:
            return 3
        return 4

    files.sort(key=_sort_key)
    if not files:
        return {
            "provider": "antigravity",
            "available": False,
            "reason": "oauth_required",
            "source": PRIMARY_ENDPOINT_HOST,
            "windows": [],
            "groups": [],
            "fetched_at": fetched_at,
        }

    # Ensure mod._ag_post defaults to reasonable timeout
    orig_post = getattr(mod, "_ag_post", None)
    if callable(orig_post):
        def _fast_ag_post(url: str, data: bytes, headers: Any, timeout: float = http_timeout) -> Any:
            return orig_post(url, data, headers, timeout=timeout)
        mod._ag_post = _fast_ag_post

    def _single(f: Path) -> Optional[Tuple[str, List[Dict[str, Any]], str]]:
        return fetch_account_quota_summary(mod, f, http_timeout=http_timeout)

    max_workers = min(4, len(files)) or 1
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        results = list(pool.map(_single, files))

    all_windows: List[Dict[str, Any]] = []
    accounts_info: List[str] = []
    resolved_source: str = PRIMARY_ENDPOINT_HOST

    for res in results:
        if not res:
            continue
        if len(res) == 3:
            alias, items, host_used = res
            if host_used:
                resolved_source = host_used
        else:
            alias, items = res  # type: ignore[misc]
        if alias not in accounts_info:
            accounts_info.append(alias)
        all_windows.extend(items)

    if not all_windows:
        return {
            "provider": "antigravity",
            "available": False,
            "reason": "unavailable",
            "source": resolved_source,
            "windows": [],
            "groups": [],
            "fetched_at": fetched_at,
        }

    return {
        "provider": "antigravity",
        "available": True,
        "source": resolved_source,
        "fetched_at": fetched_at,
        "windows": all_windows,
        "groups": all_windows,
        "accounts": accounts_info,
        "reason": None,
    }
