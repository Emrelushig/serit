"""ag_quota.py - Standalone helper for Şerit dock Antigravity quota retrieval.

Executes within Hermes Python environment to access hermes-overview plugin API.
Outputs strictly sanitized JSON to stdout: {available, reason, windows}.
Never exposes tokens, auth files, or sensitive error traces.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _resolve_agy_cmd() -> Optional[str]:
    """Locate official Antigravity CLI (`agy`) without touching tokens or private endpoints."""
    env_cmd = (os.environ.get("SERIT_AGY_PATH") or os.environ.get("AGY_PATH") or "").strip()
    if env_cmd and Path(env_cmd).is_file():
        return env_cmd
    which = shutil.which("agy")
    if which:
        return which
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    for cand in (
        local_app / "agy" / "bin" / "agy.exe",  # Official Windows CLI install location.
        local_app / "Programs" / "Antigravity" / "bin" / "agy.cmd",
        local_app / "Programs" / "Antigravity" / "bin" / "agy.exe",
        home / ".gemini" / "antigravity" / "bin" / "agy.exe",
        home / ".gemini" / "antigravity" / "bin" / "agy.cmd",
        home / ".local" / "bin" / "agy",
    ):
        if cand.is_file():
            return str(cand)
    return None


def _resolve_hermes_exe(base_h: Path) -> Optional[str]:
    """Locate official `hermes` CLI binary."""
    env_exe = (os.environ.get("HERMES_EXE") or "").strip()
    if env_exe and Path(env_exe).is_file():
        return env_exe
    for cand in (base_h / "bin" / "hermes.exe", base_h / "bin" / "hermes"):
        if cand.is_file():
            return str(cand)
    which = shutil.which("hermes")
    return which if which else None


def _find_groups_node(node: Any, depth: int = 0) -> Optional[Dict[str, Any]]:
    if not isinstance(node, dict) or depth > 12:
        return None
    if isinstance(node.get("groups"), list) and any(isinstance(g, dict) for g in node["groups"]):
        return node
    for val in node.values():
        found = _find_groups_node(val, depth + 1)
        if found is not None:
            return found
    return None


def _parse_agy_cli_usage(raw_stdout: str) -> Optional[Dict[str, Any]]:
    """Parse `agy -p "/usage" --output-format json` output into Şerit quota window format."""
    if not raw_stdout or not raw_stdout.strip():
        return None
    parsed: Any = None
    try:
        parsed = json.loads(raw_stdout)
    except json.JSONDecodeError:
        for line in reversed(raw_stdout.splitlines()):
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                cand = json.loads(s)
                if _find_groups_node(cand) is not None:
                    parsed = cand
                    break
            except json.JSONDecodeError:
                continue
    node = _find_groups_node(parsed) if parsed is not None else None
    if not node:
        return None

    fetched_at = datetime.now(timezone.utc).isoformat()
    windows: List[Dict[str, Any]] = []
    for grp in node.get("groups") or []:
        if not isinstance(grp, dict):
            continue
        gname = str(grp.get("name") or grp.get("label") or "").strip() or "Model"
        buckets = grp.get("buckets") or []
        limits: Dict[str, Any] = {}
        primary_used: Optional[float] = None
        primary_reset: Optional[str] = None
        for b in buckets:
            if not isinstance(b, dict):
                continue
            rem_f = b.get("remaining_fraction")
            if rem_f is None:
                rem_f = b.get("remainingFraction")
            try:
                rem_pct = max(0.0, min(100.0, round(float(rem_f) * 100.0, 1))) if rem_f is not None else None
            except (TypeError, ValueError):
                rem_pct = None
            used_pct = round(100.0 - rem_pct, 1) if rem_pct is not None else None
            reset_at = b.get("reset_time") or b.get("resetTime") or b.get("reset_at")
            reset_str = str(reset_at).strip() if reset_at else None
            win_kind = str(b.get("window") or b.get("id") or "").strip().lower()
            entry = {
                "remaining_percent": rem_pct,
                "reset_at": reset_str,
                "disabled": False,
                "status": "known" if rem_pct is not None else "unknown",
            }
            if "week" in win_kind:
                limits["weekly"] = entry
            elif "5h" in win_kind or "five" in win_kind or "session" in win_kind:
                limits["five_hour"] = entry
            if used_pct is not None and (primary_used is None or used_pct > primary_used):
                primary_used, primary_reset = used_pct, reset_str
        if limits and aqw is not None and hasattr(aqw, "compute_binding_usage"):
            b_used, b_reset = aqw.compute_binding_usage(limits)
            if b_used is not None:
                primary_used, primary_reset = b_used, b_reset
        if primary_used is not None or limits:
            item: Dict[str, Any] = {
                "label": gname,
                "name": gname,
                "used_percent": primary_used,
                "reset_at": primary_reset,
            }
            if limits:
                item["limits"] = limits
            windows.append(item)
    if not windows:
        return None
    return {
        "provider": "antigravity",
        "available": True,
        "reason": None,
        "source": "agy_cli",
        "fetched_at": fetched_at,
        "windows": windows,
        "accounts": [],
    }


def _fetch_antigravity_via_agy_cli(timeout: float = 8.0) -> Optional[Dict[str, Any]]:
    agy_cmd = _resolve_agy_cmd()
    if not agy_cmd:
        return None
    with tempfile.TemporaryDirectory(prefix="serit_agy_usage_") as tmp_dir:
        try:
            proc = subprocess.run(
                [agy_cmd, "-p", "/usage", "--output-format", "json"],
                cwd=tmp_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=timeout,
                creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if proc.returncode == 0:
                return _parse_agy_cli_usage(proc.stdout)
        except Exception:
            return None
    return None


def _fetch_codex_via_hermes_cli(base_h: Path, timeout: float = 8.0) -> Optional[Dict[str, Any]]:
    """Read-only Codex 5h/weekly quota via official `hermes usage --provider openai-codex --json`."""
    hermes_exe = _resolve_hermes_exe(base_h)
    if not hermes_exe:
        return None
    try:
        proc = subprocess.run(
            [hermes_exe, "usage", "--provider", "openai-codex", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout)
        if not isinstance(data, dict):
            return None
        raw_wins = data.get("windows") or []
        norm_wins = []
        for w in raw_wins:
            if not isinstance(w, dict):
                continue
            norm_wins.append({
                "label": str(w.get("label") or "").strip(),
                "used_percent": w.get("used_percent"),
                "reset_at": w.get("resets_at") or w.get("reset_at"),
                "detail": w.get("detail"),
            })
        if not norm_wins:
            return None
        return {
            "provider": "openai-codex",
            "available": True,
            "reason": None,
            "plan": data.get("plan"),
            "source": str(data.get("source") or "usage_api"),
            "fetched_at": data.get("fetched_at") or datetime.now(timezone.utc).isoformat(),
            "windows": norm_wins,
        }
    except Exception:
        return None

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

try:
    import ag_quota_windows as aqw
except ImportError:
    try:
        from tools import ag_quota_windows as aqw
    except ImportError:
        aqw = None


def _fetch_antigravity_parallel(mod: Any, http_timeout: float = 4.0) -> Dict[str, Any]:
    """Execute multi-account Antigravity quota queries concurrently.

    First attempts retrieveUserQuotaSummary to retrieve separate weekly and 5h windows.
    Falls back to fetchAvailableModels if retrieveUserQuotaSummary is not available.
    """
    if aqw is not None and hasattr(aqw, "fetch_antigravity_windows"):
        try:
            res = aqw.fetch_antigravity_windows(mod, http_timeout=http_timeout)
            if res.get("available"):
                return res
        except Exception:
            pass

    if not (hasattr(mod, "_ag_dir") and hasattr(mod, "_ag_token") and hasattr(mod, "_ag_post") and hasattr(mod, "_ag_windows")):
        if hasattr(mod, "_fetch_antigravity"):
            return mod._fetch_antigravity()
        return {"available": False, "reason": "func_missing", "windows": []}

    fetched_at = mod._iso(datetime.now(timezone.utc)) if hasattr(mod, "_iso") else datetime.now(timezone.utc).isoformat()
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
        if hasattr(mod, "_empty"):
            return mod._empty("antigravity", "oauth_required", fetched_at)
        return {"provider": "antigravity", "available": False, "reason": "oauth_required", "windows": [], "fetched_at": fetched_at}

    # Ensure mod._ag_post defaults to our reasonable timeout (4.0s) so token refreshes don't hang
    orig_post = getattr(mod, "_ag_post", None)
    if callable(orig_post):
        def _fast_ag_post(url: str, data: bytes, headers: Any, timeout: float = http_timeout) -> Any:
            return orig_post(url, data, headers, timeout=timeout)
        mod._ag_post = _fast_ag_post

    # Primary and sole trusted endpoint is daily-cloudcode-pa.
    # Fallback to prod cloudcode-pa is strictly forbidden because it returns fake 100% data.
    custom_hosts = getattr(mod, "_AG_HOSTS", None)
    if custom_hosts and isinstance(custom_hosts, (list, tuple)):
        allowed = [h for h in custom_hosts if "cloudcode-pa.googleapis.com" not in h or "daily-cloudcode-pa" in h]
        hosts = tuple(allowed) if allowed else ("https://daily-cloudcode-pa.googleapis.com",)
    else:
        hosts = ("https://daily-cloudcode-pa.googleapis.com",)

    def _fetch_single(f: Path) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
        email = f.stem.replace("antigravity-", "")
        el = email.lower()
        if "exampleteam" in el:
            alias = "TEAM"
        elif "studio" in el:
            alias = "Studio"
        elif "personala" in el:
            alias = "Personala"
        elif "personalb" in el:
            alias = "Personalb"
        else:
            alias = email.split("@")[0]

        try:
            auth = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return None
        if auth.get("disabled"):
            return None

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
        acc_data = None
        for host in hosts:
            try:
                acc_data = mod._ag_post(host + "/v1internal:fetchAvailableModels", body, headers, timeout=http_timeout)
                if acc_data and acc_data.get("models"):
                    break
            except Exception:
                continue

        if acc_data and acc_data.get("models"):
            wins = mod._ag_windows(acc_data.get("models"))
            if wins:
                w_list = []
                for w in wins:
                    w_copy = dict(w)
                    w_copy["account"] = alias
                    w_list.append(w_copy)
                return (alias, w_list)
        return None

    max_workers = min(4, len(files)) or 1
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        results = list(pool.map(_fetch_single, files))

    accounts_windows: List[Tuple[str, Dict[str, Any]]] = []
    accounts_info: List[str] = []
    for res in results:
        if not res:
            continue
        alias, wins = res
        accounts_info.append(alias)
        for w in wins:
            accounts_windows.append((alias, w))

    if not accounts_windows:
        if hasattr(mod, "_empty"):
            return mod._empty("antigravity", "unavailable", fetched_at)
        return {"provider": "antigravity", "available": False, "reason": "unavailable", "windows": [], "fetched_at": fetched_at}

    final_windows = []
    has_multiple = len(accounts_info) > 1
    for alias, w in accounts_windows:
        if has_multiple:
            w["label"] = f"{alias} · {w['label']}"
        final_windows.append(w)

    return {
        "provider": "antigravity",
        "available": True,
        "fetched_at": fetched_at,
        "windows": final_windows,
        "reason": None,
        "accounts": accounts_info,
    }


def main() -> None:
    try:
        # 8.0s socket timeout for network / HTTP operations across multi-account endpoints
        socket.setdefaulttimeout(8.0)

        provider = "antigravity"
        if len(sys.argv) > 1:
            arg = sys.argv[1].lower()
            if "codex" in arg:
                provider = "openai-codex"
            elif "claude" in arg or "anthropic" in arg:
                provider = "anthropic"

        # Resolve Hermes home directory
        base_h = Path(os.environ.get("HERMES_BASE") or Path.home() / "AppData" / "Local" / "hermes")
        raw_res: Optional[Dict[str, Any]] = None

        # 1) Resmi CLI yolları (hermes-overview eklentisi gerekmeden çalışır)
        if provider == "openai-codex":
            raw_res = _fetch_codex_via_hermes_cli(base_h, timeout=8.0)
        elif provider == "antigravity":
            raw_res = _fetch_antigravity_via_agy_cli(timeout=8.0)

        # 2) İsteğe bağlı eski hermes-overview eklenti yedeği (yalnızca kuruluysa)
        if raw_res is None:
            hermes_agent_dir = str(base_h / "hermes-agent")
            if hermes_agent_dir not in sys.path:
                sys.path.insert(0, hermes_agent_dir)

            plugin_api_path = base_h / "plugins" / "hermes-overview" / "dashboard" / "plugin_api.py"
            if not plugin_api_path.is_file():
                missing_reason = "agy_not_installed" if provider == "antigravity" else "plugin_missing"
                sys.stdout.write(json.dumps({"provider": provider, "available": False, "reason": missing_reason, "windows": []}) + "\n")
                return

            spec = importlib.util.spec_from_file_location("plugin_api", str(plugin_api_path))
            if spec is None or spec.loader is None:
                sys.stdout.write(json.dumps({"provider": provider, "available": False, "reason": "loader_missing", "windows": []}) + "\n")
                return

            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            if provider == "openai-codex":
                if not hasattr(mod, "_fetch_codex"):
                    sys.stdout.write(json.dumps({"provider": "openai-codex", "available": False, "reason": "func_missing", "windows": []}) + "\n")
                    return
                raw_res = mod._fetch_codex()
            elif provider == "anthropic":
                if not hasattr(mod, "_fetch_anthropic"):
                    sys.stdout.write(json.dumps({"provider": "anthropic", "available": False, "reason": "func_missing", "windows": []}) + "\n")
                    return
                raw_res = mod._fetch_anthropic()
            else:
                if not hasattr(mod, "_fetch_antigravity"):
                    sys.stdout.write(json.dumps({"available": False, "reason": "func_missing", "windows": []}) + "\n")
                    return
                raw_res = _fetch_antigravity_parallel(mod, http_timeout=4.0)

        if not isinstance(raw_res, dict):
            sys.stdout.write(json.dumps({"available": False, "reason": "invalid_response", "windows": []}) + "\n")
            return

        available = bool(raw_res.get("available"))
        raw_reason = raw_res.get("reason")
        # Generic reasons only - never expose sensitive exception or account strings
        if raw_reason in ("oauth_required", "unavailable", "agy_not_installed"):
            safe_reason = raw_reason
        else:
            safe_reason = "unavailable" if not available else None

        raw_windows = raw_res.get("windows") or []
        windows = []
        for w in raw_windows:
            if isinstance(w, dict):
                label = str(w.get("label") or "").strip()
                used_val = w.get("used_percent")
                if used_val is None:
                    used_val = w.get("used")
                if used_val is None:
                    used_val = w.get("pct")

                if used_val is not None:
                    try:
                        used_pct = max(0.0, min(100.0, round(float(used_val), 1)))
                    except (ValueError, TypeError):
                        used_pct = None
                else:
                    used_pct = None

                reset_at = w.get("reset_at")
                if reset_at is not None:
                    reset_at = str(reset_at).strip()

                win_item = {
                    "label": label,
                    "used_percent": used_pct,
                    "reset_at": reset_at,
                }
                if w.get("account"):
                    win_item["account"] = str(w["account"]).strip()
                if w.get("name"):
                    win_item["name"] = str(w["name"]).strip()
                if "limits" in w and isinstance(w["limits"], dict):
                    win_item["limits"] = w["limits"]
                windows.append(win_item)

        output = {
            "provider": provider,
            "available": available,
            "reason": safe_reason,
            "plan": raw_res.get("plan"),
            "windows": windows,
            "groups": windows,
            "source": raw_res.get(
                "source",
                "https://api.anthropic.com/api/oauth/usage" if provider == "anthropic"
                else ("usage_api" if provider == "openai-codex" else "agy_cli"),
            ),
            "fetched_at": raw_res.get("fetched_at"),
            "accounts": raw_res.get("accounts", []),
        }
        sys.stdout.write(json.dumps(output) + "\n")

    except Exception:
        # Strictly never print stack traces or raw exceptions
        sys.stdout.write(json.dumps({"available": False, "reason": "error", "windows": []}) + "\n")


if __name__ == "__main__":
    main()
