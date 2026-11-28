"""Crash watchdog for the Şerit dock application.

Monitors the Şerit dock process (serit_v5.pyw). If the dock process dies
unexpectedly, restores the Windows taskbar (respecting 'taskbar_original')
and releases the dock's AppBar space reservation via SHAppBarMessage ABM_REMOVE.
Then it restarts the dock, with a budget of at most 3 restarts within a sliding
10-minute window. If the dock crashes a 4th time within 10 minutes, the watchdog
stops restarting, restores the Windows taskbar to visible (autohide off), and exits.

Dikte Process Isolation:
Dikte (D:/Apps/dikte/dikte.pyw and bekci.pyw) may also run with a pythonw.exe
interpreter. The watchdog identifies the dock exclusively by checking command-line
arguments ending with 'serit_v5.pyw' and never by executable path.

Clean Exit Detection (marker + pid + age):
The real dock (only when running as D:/Apps/serit/serit_v5.pyw, never from tests, previews
or worktree copies) writes APP_DIR/.clean_exit in DockBar.cleanup() via
logpath.write_clean_exit_marker(): JSON {"pid", "ppid", "t"}. The watchdog accepts a marker
ONLY if it parses, its pid or ppid is the process being watched (child_proc.pid, the external
monitored pid, or a child process recorded while it ran: the venv pythonw is a launcher whose
child runs the code) and its time is not older than that process' start (2 s slack).
Anything else (empty/foreign/old marker) is stale: it is deleted, logged as
'stale marker ignored' and the exit is treated as a crash. The exit code is irrelevant.
No valid marker = crash -> restart (3 per 10 min budget), unless another live dock already
exists (e.g. the single-instance lock made ours exit); then the watchdog attaches to it.
The marker is deleted at watchdog startup and right before every dock launch.
The old 'hide_taskbar' heuristic for external docks was dropped: a user close ('Kapat')
always writes a matching marker, so the marker rule covers it fully.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

import psutil

try:
    from logpath import LOG_PATH, is_running_under_test
except ImportError:
    LOG_PATH = Path("D:/Apps/serit/serit.log")
    def is_running_under_test() -> bool:
        return False

try:
    import appbar
except ImportError:  # pragma: no cover
    appbar = None  # type: ignore[assignment]

import winapi

APP_DIR = Path(__file__).resolve().parent
DOCK_SCRIPT = APP_DIR / "serit_v5.pyw"
SETTINGS_FILE = APP_DIR / "settings.json"
MARKER_FILE = APP_DIR / ".clean_exit"
APPBAR_STATE_NAME = (
    getattr(appbar, "STATE_FILE_NAME", "serit_appbars.json")
    if appbar is not None
    else "serit_appbars.json"
)
APPBAR_STATE_FILE = APP_DIR / APPBAR_STATE_NAME
PYTHONW_PATH = APP_DIR / ".venv" / "Scripts" / "pythonw.exe"  # Şerit kendi ortamı (Dikte'den ayrı)

TOOLS_DIR = APP_DIR / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

try:
    import ecosystem_launcher as el
except ImportError:
    try:
        from tools import ecosystem_launcher as el
    except ImportError:
        el = None

MUTEX_NAME = "Local\\SeritBekci"
ABM_REMOVE = 1


def _log(msg: str) -> None:
    """Append a timestamped message to LOG_PATH with prefix [bekci]."""
    try:
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"{now_str} [bekci] {msg}\n")
    except OSError:
        pass


def is_dock_process(proc: psutil.Process) -> bool:
    """Return True if the process has a command-line argument ending with serit_v5.pyw.

    Ignores bekci itself and processes that do not explicitly target serit_v5.pyw.
    """
    try:
        if proc.pid == os.getpid():
            return False
        cmdline = proc.cmdline()
        if not cmdline:
            return False
        for arg in cmdline:
            norm_arg = str(arg).strip().replace("\\", "/").lower()
            if norm_arg.endswith("serit_v5.pyw"):
                return True
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False
    except Exception:
        return False
    return False


def find_dock_process() -> Optional[psutil.Process]:
    """Find a running dock process by inspecting cmdline arguments."""
    for proc in psutil.process_iter(["pid"]):
        try:
            if is_dock_process(proc):
                return proc
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return None


def read_appbar_state(
    state_path: Optional[Path] = APPBAR_STATE_FILE,
) -> Tuple[Optional[int], List[int]]:
    """Read registered AppBar (pid, [hwnd, ...]) via appbar.load_state()."""
    if state_path is None:
        return None, []
    path = Path(state_path)
    if appbar is not None and hasattr(appbar, "load_state"):
        try:
            return appbar.load_state(path)
        except Exception as exc:
            _log(f"read_appbar_state error: {exc}")
            return None, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None, []
        raw_pid = data.get("pid")
        pid = int(raw_pid) if raw_pid is not None else None
        hwnds: List[int] = []
        for raw in data.get("hwnds") or []:
            hv = int(raw)
            if hv > 0 and hv not in hwnds:
                hwnds.append(hv)
        return pid, hwnds
    except Exception:
        return None, []


def _normalize_pids(pid: Union[int, Iterable[int], None]) -> set[int]:
    if not pid:
        return set()
    if isinstance(pid, int):
        return {int(pid)} if int(pid) > 0 else set()
    result: set[int] = set()
    for p in pid:
        try:
            pv = int(p)
        except (TypeError, ValueError):
            continue
        if pv > 0:
            result.add(pv)
    return result


def find_dock_hwnds(
    pid: Union[int, Iterable[int], None] = None,
    state_path: Optional[Path] = APPBAR_STATE_FILE,
) -> List[int]:
    """Find all top-level/AppBar window handles for the dock process(es).

    Combines registered AppBar HWNDs from serit_appbars.json (via appbar.load_state)
    with a full EnumWindows scan for all top-level windows owned by ``pid`` so
    both ABE_TOP (TopStrip) and ABE_BOTTOM (SeritDock) are always covered.
    """
    target_pids = _normalize_pids(pid)

    state_hwnds: List[int] = []
    if state_path is not None:
        state_pid, loaded_hwnds = read_appbar_state(state_path)
        if loaded_hwnds and (
            not target_pids or state_pid is None or state_pid in target_pids
        ):
            for h in loaded_hwnds:
                if h > 0 and h not in state_hwnds:
                    state_hwnds.append(h)

    visible_hwnds: List[int] = []
    hidden_hwnds: List[int] = []
    if target_pids:
        try:
            user32 = getattr(winapi, "user32", None)
            if user32 is not None:
                is_visible_fn = getattr(user32, "IsWindowVisible", None)

                def enum_cb(hwnd_raw: int, _: int) -> bool:
                    hwnd = int(hwnd_raw or 0)
                    if hwnd <= 0:
                        return True
                    owner_pid = w.DWORD(0)
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
                    if owner_pid.value in target_pids:
                        visible = True
                        if is_visible_fn is not None:
                            try:
                                visible = bool(is_visible_fn(hwnd))
                            except Exception:
                                visible = True
                        if visible:
                            if hwnd not in visible_hwnds:
                                visible_hwnds.append(hwnd)
                        elif hwnd not in hidden_hwnds:
                            hidden_hwnds.append(hwnd)
                    return True  # Continue enumerating so all AppBar windows are found.

                cb_type = getattr(winapi, "WNDENUMPROC", None)
                if cb_type is not None:
                    user32.EnumWindows(cb_type(enum_cb), 0)
        except Exception as exc:
            _log(f"find_dock_hwnds error: {exc}")

    merged: List[int] = []
    for h in state_hwnds:
        if h not in merged:
            merged.append(h)
    for h in visible_hwnds:
        if h not in merged:
            merged.append(h)
    if not merged:
        for h in hidden_hwnds:
            if h not in merged:
                merged.append(h)
    return merged


def find_dock_hwnd(
    pid: Union[int, Iterable[int]],
    state_path: Optional[Path] = APPBAR_STATE_FILE,
) -> int:
    """Backward-compatible helper returning the first dock HWND (or 0)."""
    hwnds = find_dock_hwnds(pid, state_path=state_path)
    return hwnds[0] if hwnds else 0


def release_appbar(hwnd: int = 0) -> bool:
    """Release dock AppBar reservation via winapi APPBARDATA and ABM_REMOVE."""
    try:
        shell32 = getattr(winapi, "shell32", None)
        appbar_cls = getattr(winapi, "APPBARDATA", None)
        if shell32 is None or appbar_cls is None:
            return False
        abd = appbar_cls()
        abd.cbSize = ctypes.sizeof(appbar_cls)
        abd.hWnd = int(hwnd or 0)
        shell32.SHAppBarMessage(ABM_REMOVE, ctypes.byref(abd))
        _log(f"released appbar for hwnd {hwnd}")
        return True
    except Exception as exc:
        _log(f"release_appbar error: {exc}")
        return False


def release_appbars(hwnds: Iterable[int]) -> List[int]:
    """Release AppBar reservations for all given HWNDs (deduplicated, order-preserving)."""
    seen: set[int] = set()
    released: List[int] = []
    for raw in hwnds:
        try:
            h = int(raw or 0)
        except (TypeError, ValueError):
            continue
        if h <= 0 or h in seen:
            continue
        seen.add(h)
        if release_appbar(h):
            released.append(h)
    return released


def restore_taskbar(
    settings_path: Path = SETTINGS_FILE,
    force_visible: bool = False,
) -> bool:
    """Restore Windows taskbar autohide state.

    Respects settings.json 'taskbar_original' unless force_visible is True.
    If taskbar_original was False (or missing), autohide is set to False (visible).
    Never writes to settings.json.
    """
    target_autohide = False
    if not force_visible:
        try:
            if settings_path.exists():
                data = json.loads(settings_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    orig = data.get("taskbar_original")
                    if orig is not None:
                        target_autohide = bool(orig)
        except Exception as exc:
            _log(f"restore_taskbar settings read error: {exc}")

    try:
        winapi.taskbar_autohide_set(target_autohide)
        _log(f"taskbar restored (autohide={target_autohide}, force_visible={force_visible})")
        return True
    except Exception as exc:
        _log(f"restore_taskbar error: {exc}")
        return False


def read_marker(marker_path: Path) -> Optional[dict]:
    """Parse the marker JSON; None if missing or unparseable."""
    try:
        data = json.loads(marker_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def evaluate_exit(
    marker_path: Path = MARKER_FILE,
    watched_pids: Optional[Iterable[int]] = None,
    started_at: float = 0.0,
) -> Tuple[bool, str]:
    """Decide whether an exit was deliberate. Returns (clean, reason).

    A marker counts only if its pid/ppid is in watched_pids and its time >= started_at - 2 s.
    A marker that exists but does not qualify is deleted (stale).
    """
    if not marker_path.exists():
        return False, "no marker"
    pids = {int(p) for p in (watched_pids or []) if p}
    data = read_marker(marker_path)
    reason = ""
    ok = False
    if data is None:
        reason = "unparseable/empty marker"
    else:
        try:
            m_pid = int(data.get("pid", 0) or 0)
            m_ppid = int(data.get("ppid", 0) or 0)
            m_t = float(data.get("t", 0) or 0)
        except (TypeError, ValueError):
            m_pid = m_ppid = 0
            m_t = 0.0
        if not m_t:
            try:
                m_t = marker_path.stat().st_mtime
            except OSError:
                m_t = 0.0
        hit = m_pid if m_pid in pids else (m_ppid if m_ppid in pids else 0)
        if not hit:
            reason = f"foreign pid (marker pid={m_pid} ppid={m_ppid}, watching {sorted(pids)})"
        elif m_t < started_at - 2.0:
            reason = f"older than process start (marker t={m_t:.0f} < start {started_at:.0f})"
        else:
            ok = True
            reason = f"marker matched pid {hit}"
    if not ok:
        try:
            marker_path.unlink()
        except Exception:
            pass
        _log(f"stale marker ignored ({reason})")
    return ok, reason


def is_clean_exit(
    marker_path: Path = MARKER_FILE,
    watched_pids: Optional[Iterable[int]] = None,
    started_at: float = 0.0,
) -> bool:
    """True only if a valid marker (see evaluate_exit) proves a deliberate close.

    Exit code and the hide_taskbar setting play no role: no valid marker = crash.
    A valid marker is consumed (deleted).
    """
    ok, _ = evaluate_exit(marker_path, watched_pids, started_at)
    if ok:
        try:
            marker_path.unlink()
        except Exception:
            pass
    return ok


def clear_marker(marker_path: Path) -> None:
    try:
        if marker_path.exists():
            marker_path.unlink()
            _log("cleared existing .clean_exit marker")
    except Exception:
        pass


def ensure_desktop_widgets(
    settings_path: Path = SETTINGS_FILE,
    pythonw_path: Path = PYTHONW_PATH,
    dismissed_widgets: Optional[set] = None,
) -> Dict[str, subprocess.Popen]:
    """Ensure enabled desktop widgets (e.g. clipboard, fx) are running.

    Reads enabled widgets from ecosystem_launcher.get_enabled_components().
    Launches any enabled desktop widget (excluding 'dock' and 'bekci') that is not
    currently running, unless it is present in dismissed_widgets (user closed).
    Never launches widgets in test mode.
    """
    if is_running_under_test():
        return {}

    if el is None:
        return {}

    dismissed = dismissed_widgets or set()
    started_procs: Dict[str, subprocess.Popen] = {}
    try:
        enabled = el.get_enabled_components(settings_path=settings_path)
        comps = el.get_components()
        for key in enabled:
            if key in ("dock", "bekci") or key in dismissed:
                continue
            comp = comps.get(key)
            if not comp or not comp.script_path.exists():
                continue
            existing = el.find_component_processes(comp)
            if existing:
                continue
            ok, msg, proc = el.launch_component_process(comp, pythonw_path=pythonw_path)
            if ok and proc:
                started_procs[key] = proc
                _log(f"Started desktop widget '{comp.name}' (PID: {proc.pid})")
    except Exception as exc:
        _log(f"Error ensuring desktop widgets: {exc}")
    return started_procs


def launch_dock(
    pythonw_path: Path = PYTHONW_PATH,
    dock_script: Path = DOCK_SCRIPT,
    app_dir: Path = APP_DIR,
) -> subprocess.Popen:
    """Launch the dock as a child process."""
    py_exe = pythonw_path if pythonw_path.exists() else Path(sys.executable)
    cmd = [str(py_exe), str(dock_script)]
    creationflags = 0
    if sys.platform == "win32":
        c_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        c_new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        creationflags = c_no_window | c_new_group
    _log(f"Launching dock: {cmd} (cwd={app_dir})")
    proc = subprocess.Popen(
        cmd,
        cwd=str(app_dir),
        creationflags=creationflags,
    )
    return proc


class SingleInstance:
    """Named mutex to prevent multiple watchdog instances from running concurrently."""

    def __init__(self, name: str = MUTEX_NAME):
        self.name = name
        self.handle = None
        self.already_running = False

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True

        kernel32 = getattr(ctypes, "windll", None)
        if kernel32 is None or not hasattr(kernel32, "kernel32"):
            return True
        k32 = kernel32.kernel32
        create_mutex = getattr(k32, "CreateMutexW", None)
        get_last_error = getattr(k32, "GetLastError", None)
        if create_mutex is None or get_last_error is None:
            return True

        create_mutex.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]
        create_mutex.restype = w.HANDLE
        get_last_error.argtypes = []
        get_last_error.restype = w.DWORD

        # When unmocked, use a WinDLL with use_last_error=True so Python's FFI
        # captures GetLastError() before any internal allocations can clobber it.
        if isinstance(create_mutex, ctypes._CFuncPtr) and isinstance(get_last_error, ctypes._CFuncPtr):
            k32_err = ctypes.WinDLL("kernel32", use_last_error=True)
            cm = k32_err.CreateMutexW
            cm.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]
            cm.restype = w.HANDLE
            ctypes.set_last_error(0)
            self.handle = cm(None, False, self.name)
            last_err = ctypes.get_last_error()
        else:
            self.handle = create_mutex(None, False, self.name)
            last_err = get_last_error()

        # ERROR_ALREADY_EXISTS = 183
        if not self.handle or last_err == 183:
            self.already_running = True
            if self.handle:
                try:
                    k32.CloseHandle(self.handle)
                except Exception:
                    pass
                self.handle = None
            return False
        return True

    def release(self) -> None:
        if self.handle:
            try:
                kernel32 = getattr(ctypes, "windll", None)
                if kernel32 and hasattr(kernel32, "kernel32"):
                    kernel32.kernel32.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None

    def __enter__(self) -> SingleInstance:
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()


class SeritBekci:
    """Watchdog daemon for Şerit dock."""

    def __init__(
        self,
        poll_interval: float = 3.0,
        max_restarts: int = 3,
        window_seconds: float = 600.0,
        settings_path: Path = SETTINGS_FILE,
        marker_path: Path = MARKER_FILE,
        pythonw_path: Path = PYTHONW_PATH,
        dock_script: Path = DOCK_SCRIPT,
        app_dir: Path = APP_DIR,
        manage_widgets: Optional[bool] = None,
        appbar_state_path: Optional[Path] = None,
    ):
        self.poll_interval = poll_interval
        self.max_restarts = max_restarts
        self.window_seconds = window_seconds
        self.settings_path = settings_path
        self.marker_path = marker_path
        self.pythonw_path = pythonw_path
        self.dock_script = dock_script
        self.app_dir = Path(app_dir)
        self.appbar_state_path: Path = (
            Path(appbar_state_path)
            if appbar_state_path is not None
            else (self.app_dir / APPBAR_STATE_NAME)
        )

        if manage_widgets is None:
            self.manage_widgets = not is_running_under_test()
        else:
            self.manage_widgets = manage_widgets

        self.widgets_ensured: bool = False
        self.dismissed_widgets: set = set()
        self.widget_procs: Dict[str, subprocess.Popen] = {}
        self.widget_pids: Dict[str, int] = {}
        self.widget_crash_timestamps: Dict[str, List[float]] = {}

        self.crash_timestamps: List[float] = []
        self.child_proc: Optional[subprocess.Popen] = None
        self.monitored_pid: Optional[int] = None
        self.dock_hwnd: Optional[int] = None
        self.dock_hwnds: List[int] = []
        self.running: bool = False
        self.started_at: float = 0.0
        self.watched_pids: set = set()

    def _refresh_dock_hwnds(self, pids: Union[int, Iterable[int]]) -> List[int]:
        """Refresh tracked AppBar/top-level HWNDs from serit_appbars.json and EnumWindows."""
        found = find_dock_hwnds(pids, state_path=self.appbar_state_path)
        if found:
            self.dock_hwnds = found
            self.dock_hwnd = found[0]
        return found

    def _collect_crash_appbar_hwnds(self) -> List[int]:
        """Collect all unique non-zero AppBar HWNDs to release after a crash."""
        hwnds: List[int] = []
        _, state_hwnds = read_appbar_state(self.appbar_state_path)
        for h in state_hwnds:
            if h > 0 and h not in hwnds:
                hwnds.append(h)
        for h in self.dock_hwnds:
            try:
                hv = int(h or 0)
            except (TypeError, ValueError):
                continue
            if hv > 0 and hv not in hwnds:
                hwnds.append(hv)
        if self.dock_hwnd:
            try:
                hv = int(self.dock_hwnd)
                if hv > 0 and hv not in hwnds:
                    hwnds.append(hv)
            except (TypeError, ValueError):
                pass
        return hwnds

    def _clear_stale_appbar_state(self) -> None:
        """Delete stale serit_appbars.json after crash cleanup."""
        try:
            if self.appbar_state_path.exists():
                self.appbar_state_path.unlink()
                _log(f"removed stale appbar state file {self.appbar_state_path.name}")
        except OSError as exc:
            _log(f"failed to remove stale appbar state file: {exc}")

    def _track_children(self, pid: int) -> None:
        """Remember the pids of the watched process and its children (launcher -> real dock)."""
        try:
            self.watched_pids.add(pid)
            for ch in psutil.Process(pid).children(recursive=True):
                self.watched_pids.add(ch.pid)
        except Exception:
            pass

    def _attach_existing(self, reason: str) -> bool:
        """If another live dock exists, watch it instead of launching a second one."""
        existing = find_dock_process()
        if existing is None:
            return False
        self.monitored_pid = existing.pid
        self.watched_pids = {existing.pid}
        try:
            self.started_at = existing.create_time()
        except Exception:
            self.started_at = time.time()
        self._track_children(existing.pid)
        self.dock_hwnd = None
        self.dock_hwnds = []
        self._refresh_dock_hwnds(self.watched_pids or existing.pid)
        _log(f"attached to existing dock PID {existing.pid} ({reason})")
        return True

    def start_dock(self) -> None:
        """Start or restart the dock as a child process."""
        clear_marker(self.marker_path)
        self.started_at = time.time()
        self.watched_pids = set()
        self.child_proc = launch_dock(
            pythonw_path=self.pythonw_path,
            dock_script=self.dock_script,
            app_dir=self.app_dir,
        )
        self.monitored_pid = self.child_proc.pid
        self.watched_pids = {self.child_proc.pid}
        self.dock_hwnd = None
        self.dock_hwnds = []
        _log(f"Dock child process started with PID {self.child_proc.pid}")
        self.ensure_widgets()

    def handle_crash(self) -> bool:
        """Handle dock process crash: restore taskbar, release appbars, and restart if allowed.

        Returns True if restarted, False if budget exceeded (stopped).
        """
        now = time.time()
        self.crash_timestamps = [
            t for t in self.crash_timestamps if (now - t) <= self.window_seconds
        ]
        self.crash_timestamps.append(now)
        crash_count = len(self.crash_timestamps)

        budget_exceeded = crash_count > self.max_restarts

        _log(
            f"Dock crash #{crash_count} within {self.window_seconds}s "
            f"(budget_exceeded={budget_exceeded})"
        )

        # Restore taskbar: force visible if budget exceeded
        restore_taskbar(
            settings_path=self.settings_path,
            force_visible=budget_exceeded,
        )

        # Release all registered/tracked AppBars (ABE_TOP + ABE_BOTTOM)
        hwnds_to_release = self._collect_crash_appbar_hwnds()
        if hwnds_to_release:
            release_appbars(hwnds_to_release)
        else:
            release_appbar(0)
        self.dock_hwnd = None
        self.dock_hwnds = []
        self._clear_stale_appbar_state()

        if budget_exceeded:
            _log(
                f"Crash limit ({self.max_restarts} in {self.window_seconds}s) exceeded. "
                "Taskbar restored to visible. Stopping watchdog."
            )
            self.running = False
            return False

        _log(f"Restarting dock ({crash_count}/{self.max_restarts})...")
        self.start_dock()
        return True

    def ensure_widgets(self) -> None:
        """Launch enabled desktop widgets if manage_widgets is active."""
        if not self.manage_widgets or is_running_under_test():
            return
        if el is None:
            return
        try:
            enabled = el.get_enabled_components(settings_path=self.settings_path)
            comps = el.get_components()
            for key in enabled:
                if key in ("dock", "bekci") or key in self.dismissed_widgets:
                    continue
                comp = comps.get(key)
                if not comp or not comp.script_path.exists():
                    continue

                # Child check
                child_p = self.widget_procs.get(key)
                if child_p is not None and child_p.poll() is None:
                    continue

                # External process check
                existing = el.find_component_processes(comp)
                if existing:
                    self.widget_pids[key] = existing[0].pid
                    continue

                ok, msg, proc = el.launch_component_process(comp, pythonw_path=self.pythonw_path)
                if ok and proc:
                    self.widget_procs[key] = proc
                    self.widget_pids[key] = proc.pid
                    _log(f"Started desktop widget '{comp.name}' (PID: {proc.pid})")
        except Exception as exc:
            _log(f"Failed to ensure desktop widgets: {exc}")

    def check_widgets(self) -> None:
        """Periodic check for tracked desktop widgets."""
        if not self.manage_widgets or is_running_under_test():
            return
        if el is None:
            return

        # 1. Child processes
        for key, proc in list(self.widget_procs.items()):
            ret = proc.poll()
            if ret is None:
                continue
            del self.widget_procs[key]
            self.widget_pids.pop(key, None)
            if ret == 0:
                _log(f"Desktop widget '{key}' closed cleanly (code 0). User closed; not restarting.")
                self.dismissed_widgets.add(key)
            else:
                _log(f"Desktop widget '{key}' exited unexpectedly (code {ret}).")
                self._handle_widget_crash(key)

        # 2. External processes
        comps = el.get_components()
        for key, pid in list(self.widget_pids.items()):
            if key in self.widget_procs:
                continue
            comp = comps.get(key)
            if not comp:
                continue
            alive = False
            try:
                p = psutil.Process(pid)
                if p.is_running() and el.is_matching_process(p, comp):
                    alive = True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                alive = False
            except Exception:
                alive = False

            if not alive:
                del self.widget_pids[key]
                _log(f"External desktop widget '{key}' (PID {pid}) stopped. Marking dismissed to prevent restart loop.")
                self.dismissed_widgets.add(key)

    def _handle_widget_crash(self, key: str) -> bool:
        """Handle crash of a desktop widget with sliding restart budget."""
        now = time.time()
        crashes = self.widget_crash_timestamps.setdefault(key, [])
        crashes[:] = [t for t in crashes if (now - t) <= self.window_seconds]
        crashes.append(now)
        crash_count = len(crashes)

        if crash_count > self.max_restarts:
            _log(
                f"Widget '{key}' crash limit ({self.max_restarts} in {self.window_seconds}s) "
                "exceeded. Not restarting."
            )
            self.dismissed_widgets.add(key)
            return False

        _log(f"Restarting desktop widget '{key}' ({crash_count}/{self.max_restarts})...")
        if el is None:
            return False
        comp = el.get_components().get(key)
        if not comp:
            return False
        ok, msg, proc = el.launch_component_process(comp, pythonw_path=self.pythonw_path)
        if ok and proc:
            self.widget_procs[key] = proc
            self.widget_pids[key] = proc.pid
            _log(f"Desktop widget '{key}' restarted with PID {proc.pid}")
            return True
        return False

    def step(self) -> None:
        """Perform one monitoring tick. Suitable for direct testing."""
        # Widget monitoring and auto-start
        if not self.widgets_ensured:
            self.ensure_widgets()
            self.widgets_ensured = True
        else:
            self.check_widgets()

        # 1. Monitoring child process started by bekci
        if self.child_proc is not None:
            ret = self.child_proc.poll()
            if ret is None:
                # Still running
                self._track_children(self.child_proc.pid)
                if self.child_proc.pid:
                    self._refresh_dock_hwnds(self.watched_pids or self.child_proc.pid)
                return

            # Child process has exited!
            pid = self.child_proc.pid
            self.watched_pids.add(pid)
            clean, reason = evaluate_exit(self.marker_path, self.watched_pids, self.started_at)
            if clean:
                clear_marker(self.marker_path)
            self.child_proc = None
            self.monitored_pid = None

            if clean:
                self.dock_hwnd = None
                self.dock_hwnds = []
                _log(f"Dock child process {pid} exited cleanly (code {ret}; {reason}). Watchdog stopping.")
                self.running = False
            else:
                _log(f"Dock child process {pid} exited without valid marker (code {ret}; {reason}): crash.")
                if self._attach_existing("another dock is alive"):
                    return
                self.handle_crash()
            return

        # 2. Monitoring external dock process
        if self.monitored_pid is not None:
            is_alive = False
            try:
                p = psutil.Process(self.monitored_pid)
                if p.is_running() and is_dock_process(p):
                    is_alive = True
                    self._track_children(self.monitored_pid)
                    self._refresh_dock_hwnds(self.watched_pids or self.monitored_pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                is_alive = False
            except Exception:
                is_alive = False

            if is_alive:
                self._track_children(self.monitored_pid)
                return

            # External process is no longer running!
            pid = self.monitored_pid
            self.monitored_pid = None
            self.watched_pids.add(pid)
            clean, reason = evaluate_exit(self.marker_path, self.watched_pids, self.started_at)
            if clean:
                clear_marker(self.marker_path)
                self.dock_hwnd = None
                self.dock_hwnds = []
                _log(f"External dock process {pid} exited cleanly ({reason}). Watchdog stopping.")
                self.running = False
            else:
                _log(f"External dock process {pid} disappeared without valid marker ({reason}): crash.")
                if self._attach_existing("another dock is alive"):
                    return
                self.handle_crash()
            return

        # 3. Neither child nor external process is currently tracked.
        if self._attach_existing("startup"):
            pass
        else:
            _log("No active dock process found. Starting dock.")
            self.start_dock()

    def run(self) -> None:
        """Main loop: run step() every poll_interval seconds."""
        self.running = True
        _log("Şerit bekçi watchdog started.")
        clear_marker(self.marker_path)
        try:
            while self.running:
                self.step()
                if not self.running:
                    break
                time.sleep(self.poll_interval)
        except KeyboardInterrupt:
            _log("Watchdog interrupted by user.")
        finally:
            _log("Şerit bekçi watchdog stopped.")


def main() -> int:
    mutex = SingleInstance()
    if not mutex.acquire():
        _log("Another bekci instance is already running (mutex held). Exiting.")
        return 0

    try:
        bekci = SeritBekci()
        bekci.run()
    finally:
        mutex.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
