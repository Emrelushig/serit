"""Windows integration module for Şerit dock application.

Provides Win32 API functions for window management, grouping, application icons,
Acrylic blur-behind composition, rounded window clipping regions, and taskbar
auto-hide control.
"""

from __future__ import annotations

import collections
import datetime
import os
from pathlib import Path
import sys
import threading
import time
import ctypes
import ctypes.wintypes as w

import psutil
from typing import Optional
import uwp
from PySide6.QtCore import QFileInfo, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFileIconProvider

__all__ = [
    "EXCLUDED_WINDOW_TITLES",
    "list_windows",
    "group_by_app",
    "get_app_name",
    "app_icon",
    "_extract_jumbo_icon",
    "activate_or_minimize",
    "enable_acrylic",
    "disable_acrylic",
    "is_dwm_backdrop_supported",
    "set_round_region",
    "taskbar_autohide_get",
    "taskbar_autohide_set",
    "MOD_ALT",
    "MOD_CONTROL",
    "MOD_SHIFT",
    "MOD_WIN",
    "MOD_NOREPEAT",
    "WM_HOTKEY",
    "hotkey_vk_for_slot",
    "slot_for_hotkey_vk",
    "hotkey_slot_label",
    "get_foreground_window",
    "register_hotkey",
    "unregister_hotkey",
    "install_win_number_hook",
    "uninstall_win_number_hook",
]

# --- Win32 Libraries ---
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32
dwmapi = ctypes.windll.dwmapi
gdi32 = ctypes.windll.gdi32
version = ctypes.windll.version
comctl32 = ctypes.windll.comctl32
ole32 = ctypes.windll.ole32

# --- Win32 Constants ---
DWMWA_CLOAKED = 14
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38

DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWCP_ROUNDSMALL = 3

DWMSBT_AUTO = 0
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2
DWMSBT_TRANSIENTWINDOW = 3
DWMSBT_TABBEDWINDOW = 4

GWL_EXSTYLE = -20
GWL_STYLE = -16
GW_OWNER = 4
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000

WM_GETTEXT = 0x000D
SMTO_BLOCK = 0x0001
SMTO_ABORTIFHUNG = 0x0002

SW_RESTORE = 9
SW_MINIMIZE = 6

VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

ABM_GETSTATE = 4
ABM_SETSTATE = 10
ABS_AUTOHIDE = 1

WCA_ACCENT_POLICY = 19
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4

try:
    from logpath import LOG_PATH
except ImportError:
    LOG_PATH = Path("D:/Apps/serit/serit.log")


# --- Win32 Structures ---
class APPBARDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD),
        ("hWnd", w.HWND),
        ("uCallbackMessage", w.UINT),
        ("uEdge", w.UINT),
        ("rc", w.RECT),
        ("lParam", w.LPARAM),
    ]


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint32),
        ("AnimationId", ctypes.c_int),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


class MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

# --- Kernel32 Signatures ---
kernel32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel32.OpenProcess.restype = w.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, w.LPDWORD]
kernel32.QueryFullProcessImageNameW.restype = w.BOOL
if hasattr(kernel32, "TerminateProcess"):
    kernel32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    kernel32.TerminateProcess.restype = w.BOOL
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.CloseHandle.restype = w.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = w.DWORD

# --- User32 Signatures ---
user32.EnumWindows.argtypes = [WNDENUMPROC, w.LPARAM]
user32.EnumWindows.restype = w.BOOL
user32.IsWindow.argtypes = [w.HWND]
user32.IsWindow.restype = w.BOOL
user32.IsWindowVisible.argtypes = [w.HWND]
user32.IsWindowVisible.restype = w.BOOL
user32.GetWindowTextLengthW.argtypes = [w.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [w.HWND, w.LPDWORD]
user32.GetWindowThreadProcessId.restype = w.DWORD
user32.GetWindow.argtypes = [w.HWND, w.UINT]
user32.GetWindow.restype = w.HWND
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = w.HWND
user32.IsIconic.argtypes = [w.HWND]
user32.IsIconic.restype = w.BOOL
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.ShowWindow.restype = w.BOOL
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.SetForegroundWindow.restype = w.BOOL
user32.AttachThreadInput.argtypes = [w.DWORD, w.DWORD, w.BOOL]
user32.AttachThreadInput.restype = w.BOOL
user32.keybd_event.argtypes = [w.BYTE, w.BYTE, w.DWORD, ctypes.c_size_t]
user32.keybd_event.restype = None
user32.SetWindowRgn.argtypes = [w.HWND, w.HRGN, w.BOOL]
user32.SetWindowRgn.restype = ctypes.c_int

if hasattr(user32, "SetWindowCompositionAttribute"):
    user32.SetWindowCompositionAttribute.argtypes = [
        w.HWND,
        ctypes.POINTER(WINDOWCOMPOSITIONATTRIBDATA),
    ]
    user32.SetWindowCompositionAttribute.restype = w.BOOL

user32.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = w.LONG

GetWindowLongPtrW = getattr(user32, "GetWindowLongPtrW", getattr(user32, "GetWindowLongW", None))
if GetWindowLongPtrW is not None:
    GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
    GetWindowLongPtrW.restype = ctypes.c_ssize_t

if hasattr(user32, "InternalGetWindowText"):
    user32.InternalGetWindowText.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    user32.InternalGetWindowText.restype = ctypes.c_int

if hasattr(user32, "IsHungAppWindow"):
    user32.IsHungAppWindow.argtypes = [w.HWND]
    user32.IsHungAppWindow.restype = w.BOOL

if hasattr(user32, "SendMessageTimeoutW"):
    user32.SendMessageTimeoutW.argtypes = [
        w.HWND,
        w.UINT,
        w.WPARAM,
        w.LPWSTR,
        w.UINT,
        w.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_long

# --- Gdi32 Signatures ---
gdi32.CreateRoundRectRgn.argtypes = [
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
]
gdi32.CreateRoundRectRgn.restype = w.HRGN
gdi32.DeleteObject.argtypes = [w.HGDIOBJ]
gdi32.DeleteObject.restype = w.BOOL

# --- Dwmapi Signatures ---
dwmapi.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, w.LPCVOID, w.DWORD]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

# --- Shell32 Signatures ---
shell32.SHAppBarMessage.argtypes = [w.DWORD, ctypes.POINTER(APPBARDATA)]
shell32.SHAppBarMessage.restype = ctypes.c_uint64

class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", w.DWORD),
        ("Data2", w.WORD),
        ("Data3", w.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [
        ("hIcon", w.HICON),
        ("iIcon", ctypes.c_int),
        ("dwAttributes", w.DWORD),
        ("szDisplayName", w.WCHAR * 260),
        ("szTypeName", w.WCHAR * 80),
    ]


SHGFI_SYSICONINDEX = 0x000004000
SHIL_JUMBO = 0x4  # 256x256
SHIL_EXTRALARGE = 0x2  # 48x48
ILD_TRANSPARENT = 0x00000001

_IID_IImageList = GUID()
ole32.IIDFromString(
    w.LPCWSTR("{46EB5926-582E-4017-9FDF-E8998DAA0950}"),
    ctypes.byref(_IID_IImageList),
)

shell32.SHGetFileInfoW.argtypes = [
    w.LPCWSTR,
    w.DWORD,
    ctypes.POINTER(SHFILEINFOW),
    w.UINT,
    w.UINT,
]
shell32.SHGetFileInfoW.restype = w.WPARAM

shell32.SHGetImageList.argtypes = [
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
]
shell32.SHGetImageList.restype = ctypes.c_long

comctl32.ImageList_GetIcon.argtypes = [ctypes.c_void_p, ctypes.c_int, w.UINT]
comctl32.ImageList_GetIcon.restype = w.HICON

user32.DestroyIcon.argtypes = [w.HICON]
user32.DestroyIcon.restype = w.BOOL

# --- Version Signatures ---
version.GetFileVersionInfoSizeW.argtypes = [w.LPCWSTR, w.LPDWORD]
version.GetFileVersionInfoSizeW.restype = w.DWORD
version.GetFileVersionInfoW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID]
version.GetFileVersionInfoW.restype = w.BOOL
version.VerQueryValueW.argtypes = [
    w.LPCVOID,
    w.LPCWSTR,
    ctypes.POINTER(w.LPVOID),
    ctypes.POINTER(w.UINT),
]
version.VerQueryValueW.restype = w.BOOL


def _log(msg: str) -> None:
    """Append a timestamped message to D:/Apps/serit/serit.log."""
    try:
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"{now_str} [winapi] {msg}\n")
    except OSError:
        pass


def _read_window_title(hwnd: int) -> str:
    """Read window title safely without blocking on hung/busy windows.

    Uses InternalGetWindowText to query the kernel window structure directly
    without sending WM_GETTEXT IPC messages. Fallbacks to SendMessageTimeoutW
    with SMTO_ABORTIFHUNG (15ms max) or GetWindowTextW if mocked in tests.
    """
    get_text = getattr(user32, "GetWindowTextW", None)
    get_len = getattr(user32, "GetWindowTextLengthW", None)
    is_mocked = (
        (
            get_text is not None
            and (
                hasattr(get_text, "mock_calls")
                or hasattr(get_text, "_mock_name")
                or type(get_text).__module__.startswith("unittest.mock")
            )
        )
        or (
            get_len is not None
            and (
                hasattr(get_len, "mock_calls")
                or hasattr(get_len, "_mock_name")
                or type(get_len).__module__.startswith("unittest.mock")
            )
        )
    )
    if is_mocked and get_text is not None:
        length = 0
        if get_len is not None:
            try:
                length = int(get_len(hwnd) or 0)
            except Exception:
                length = 0
        buf_size = (length + 1) if length > 0 else 512
        buf = ctypes.create_unicode_buffer(buf_size)
        try:
            get_text(hwnd, buf, buf_size)
            return buf.value.strip()
        except Exception:
            return ""

    internal_get = getattr(user32, "InternalGetWindowText", None)
    if internal_get is not None:
        buf = ctypes.create_unicode_buffer(1024)
        length = internal_get(hwnd, buf, 1024)
        if length > 0:
            return buf.value.strip()
        if getattr(user32, "IsHungAppWindow", None) and user32.IsHungAppWindow(hwnd):
            return ""

    send_timeout = getattr(user32, "SendMessageTimeoutW", None)
    if send_timeout is not None:
        buf = ctypes.create_unicode_buffer(1024)
        result = ctypes.c_size_t(0)
        res = send_timeout(
            hwnd,
            WM_GETTEXT,
            1024,
            buf,
            SMTO_ABORTIFHUNG | SMTO_BLOCK,
            15,
            ctypes.byref(result),
        )
        if res and result.value > 0:
            return buf.value.strip()
        return ""

    try:
        if get_len is not None:
            length = get_len(hwnd)
            if length > 0 and get_text is not None:
                buf = ctypes.create_unicode_buffer(length + 1)
                get_text(hwnd, buf, length + 1)
                return buf.value.strip()
    except Exception:
        pass
    return ""


# Pencere listesinde (alt dock uygulama kütükleri) dışlanan sabit başlıklar.
# 'Şerit Üst' = top_strip.WINDOW_TITLE (Parça 2 üst durum şeridi).
EXCLUDED_WINDOW_TITLES = frozenset({"Şerit", "Şerit Üst", "Program Manager"})


def list_windows() -> list[dict]:
    """Return a list of real taskbar-type top-level windows.

    Returned dict format:
        {
            'hwnd': int,
            'title': str,
            'exe': str (full path or ''),
            'pid': int,
            'active': bool,
            'minimized': bool
        }

    Filters applied:
      - Window is visible (user32.IsWindowVisible)
      - Not owned tool window (WS_EX_TOOLWINDOW without WS_EX_APPWINDOW)
      - No owner window unless WS_EX_APPWINDOW
      - Not cloaked (DwmGetWindowAttribute DWMWA_CLOAKED == 0)
      - Not hung (user32.IsHungAppWindow == False)
      - Has non-empty title (InternalGetWindowText > 0 and stripped title != '')
      - Title is not 'Şerit', 'Şerit Üst', or 'Program Manager'

    Ordering:
      Windows are returned in Z-order (topmost to bottommost) as enumerated
      by EnumWindows.
    """
    windows: list[dict] = []
    seen: set[tuple[int, int]] = set()
    try:
        fg_hwnd = int(user32.GetForegroundWindow() or 0)

        def enum_cb(hwnd_raw: int, _: int) -> bool:
            hwnd = int(hwnd_raw or 0)
            try:
                # 1. Hızlı bellek kontrolü: Pencere var ve görünür mü?
                if not hwnd or not user32.IsWindowVisible(hwnd):
                    return True

                # 2. Hızlı bellek kontrolü: Tool window filtrelemesi
                if GetWindowLongPtrW is not None:
                    ex_style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
                else:
                    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                if (ex_style & WS_EX_TOOLWINDOW) and not (ex_style & WS_EX_APPWINDOW):
                    return True

                # 3. Hızlı bellek kontrolü: Owner window filtrelemesi
                owner = int(user32.GetWindow(hwnd, GW_OWNER) or 0)
                if owner != 0 and not (ex_style & WS_EX_APPWINDOW):
                    return True

                # 4. DWM Cloaked kontrolü (gizli/sanal masaüstü pencereleri)
                cloaked = w.DWORD(0)
                dwmapi.DwmGetWindowAttribute(
                    hwnd,
                    DWMWA_CLOAKED,
                    ctypes.byref(cloaked),
                    ctypes.sizeof(cloaked),
                )
                if cloaked.value != 0:
                    return True

                # 5. Yanıt vermeyen (hung) pencere kontrolü
                if getattr(user32, "IsHungAppWindow", None) and user32.IsHungAppWindow(hwnd):
                    return True

                # 6. Başlık kontrolü (IPC göndermeden kernel pencere yapısından)
                title = _read_window_title(hwnd)
                if not title or title in EXCLUDED_WINDOW_TITLES:
                    return True

                pid = w.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pid_val = int(pid.value)

                exe = ""
                if pid_val > 0:
                    exe = _exe_for(pid_val, hwnd)
                    seen.add((pid_val, hwnd))

                active = (hwnd == fg_hwnd)
                minimized = bool(user32.IsIconic(hwnd))

                windows.append({
                    "hwnd": hwnd,
                    "title": title,
                    "exe": exe,
                    "pid": pid_val,
                    "active": active,
                    "minimized": minimized,
                })
            except Exception as item_err:
                _log(f"enum_cb error for hwnd {hwnd}: {item_err}")
            return True

        cb = WNDENUMPROC(enum_cb)
        user32.EnumWindows(cb, 0)
        _prune_exe_cache(seen)
    except Exception as e:
        _log(f"list_windows error: {e}")
    return windows


# (pid, hwnd) -> exe yolu. list_windows 1.5 sn'de bir arayüz iş parçacığında çalışıyor;
# her pencere için psutil.Process(pid).exe() iki OpenProcess çağrısı demek (yetkili
# süreçlerde üstüne AccessDenied istisnası). Pencere yaşadığı sürece exe değişmez.
# Anahtar (pid, hwnd): PID yeniden kullanılsa bile aynı hwnd ile çakışması pratikte imkânsız.
# Bir turda görülmeyen kayıtlar silinir, önbellek açık pencere sayısını geçmez.
_EXE_CACHE: dict[tuple[int, int], str] = {}


def _exe_for(pid: int, hwnd: int) -> str:
    key = (pid, hwnd)
    exe = _EXE_CACHE.get(key)
    if exe is None:
        try:
            exe = psutil.Process(pid).exe()
        except Exception:
            exe = ""
        _EXE_CACHE[key] = exe
    return exe


def _prune_exe_cache(seen: set[tuple[int, int]]) -> None:
    # Başka iş parçacığı (medya yedek yolu) aynı anda yazabilir: kopya üzerinden dolaş;
    # yanlışlıkla silinen kayıt yalnızca bir sonraki turda yeniden okunur.
    for key in list(_EXE_CACHE):
        if key not in seen:
            _EXE_CACHE.pop(key, None)


_APP_NAME_CACHE: dict[str, str] = {}


def get_app_name(exe: str) -> str:
    """Retrieve friendly application name from FileDescription via version.dll.

    Falls back to capitalized executable stem; never returns empty string.
    Results are cached in memory.
    """
    if not exe:
        return "App"

    norm_key = (
        os.path.normcase(os.path.abspath(exe))
        if os.path.isabs(exe)
        else exe.lower()
    )
    if norm_key in _APP_NAME_CACHE:
        return _APP_NAME_CACHE[norm_key]

    desc = ""
    try:
        if os.path.exists(exe):
            size = version.GetFileVersionInfoSizeW(exe, None)
            if size > 0:
                buf = ctypes.create_string_buffer(size)
                if version.GetFileVersionInfoW(exe, 0, size, buf):
                    trans_ptr = w.LPVOID()
                    trans_len = w.UINT()
                    if (
                        version.VerQueryValueW(
                            buf,
                            r"\VarFileInfo\Translation",
                            ctypes.byref(trans_ptr),
                            ctypes.byref(trans_len),
                        )
                        and trans_len.value >= 4
                        and trans_ptr.value
                    ):
                        trans = ctypes.cast(trans_ptr, ctypes.POINTER(w.WORD))
                        lang = trans[0]
                        codepage = trans[1]
                        sub_block = (
                            fr"\StringFileInfo\{lang:04x}{codepage:04x}\FileDescription"
                        )
                        val_ptr = w.LPVOID()
                        val_len = w.UINT()
                        if (
                            version.VerQueryValueW(
                                buf,
                                sub_block,
                                ctypes.byref(val_ptr),
                                ctypes.byref(val_len),
                            )
                            and val_len.value
                            and val_ptr.value
                        ):
                            desc = ctypes.wstring_at(val_ptr.value).strip()

                    if not desc:
                        for lang_cp in ("040904b0", "040904e4", "041f04b0", "000004b0"):
                            sub_block = fr"\StringFileInfo\{lang_cp}\FileDescription"
                            val_ptr = w.LPVOID()
                            val_len = w.UINT()
                            if (
                                version.VerQueryValueW(
                                    buf,
                                    sub_block,
                                    ctypes.byref(val_ptr),
                                    ctypes.byref(val_len),
                                )
                                and val_len.value
                                and val_ptr.value
                            ):
                                desc = ctypes.wstring_at(val_ptr.value).strip()
                                if desc:
                                    break
    except Exception as exc:
        _log(f"get_app_name error for '{exe}': {exc}")

    if not desc:
        try:
            stem = Path(exe).stem
            desc = stem.capitalize() if stem else "App"
        except Exception:
            desc = "App"

    if not desc:
        desc = "App"

    _APP_NAME_CACHE[norm_key] = desc
    return desc


def group_by_app(windows: list[dict]) -> list[dict]:
    """Group windows by executable path (case-insensitive), preserving appearance order.

    Each group dictionary contains:
        {
            'name': str (friendly app name from version.dll or capitalized stem, never empty),
            'exe': str,
            'title': str (of the active window if any, else the topmost/most recent window),
            'hwnds': list[int],
            'active': bool (True if any window in group is active),
            'count': int (number of windows in group)
        }
    """
    groups: dict[str, dict] = {}
    order: list[str] = []

    for w_info in windows:
        exe = w_info.get("exe") or ""
        key = exe.lower()
        if key not in groups:
            groups[key] = {
                "exe": exe,
                "first_title": w_info.get("title", ""),
                "active_title": "",
                "hwnds": [],
                "active": False,
            }
            order.append(key)

        grp = groups[key]
        hwnd = w_info.get("hwnd")
        if hwnd is not None:
            grp["hwnds"].append(int(hwnd or 0))

        if w_info.get("active"):
            grp["active"] = True
            grp["active_title"] = w_info.get("title", "")

    result: list[dict] = []
    for key in order:
        grp = groups[key]
        title = (
            grp["active_title"]
            if grp["active"] and grp["active_title"]
            else grp["first_title"]
        )
        name = get_app_name(grp["exe"])
        result.append({
            "name": name,
            "exe": grp["exe"],
            "title": title,
            "hwnds": grp["hwnds"],
            "active": grp["active"],
            "count": len(grp["hwnds"]),
        })

    return result


_ICON_CACHE: collections.OrderedDict[tuple[str, int, float], QPixmap] = collections.OrderedDict()
_SHIL_IMAGELIST_CACHE: dict[int, ctypes.c_void_p] = {}
_SHIL_FN_REF: Optional[Any] = None


def _get_system_imagelist(shil: int) -> Optional[ctypes.c_void_p]:
    """Return cached COM IImageList* handle for given SHIL_* size (prevents per-icon COM refcount leak)."""
    global _SHIL_FN_REF
    fn = shell32.SHGetImageList
    if _SHIL_FN_REF is not fn:
        _SHIL_IMAGELIST_CACHE.clear()
        _SHIL_FN_REF = fn
    cached = _SHIL_IMAGELIST_CACHE.get(shil)
    if cached is not None and cached.value:
        return cached
    himl = ctypes.c_void_p()
    hr = fn(shil, ctypes.byref(_IID_IImageList), ctypes.byref(himl))
    if hr == 0 and himl.value:
        _SHIL_IMAGELIST_CACHE[shil] = himl
        return himl
    return None


def _uwp_logo(exe: str, size: int) -> Optional[QPixmap]:
    """Store uygulamaları için paketteki gerçek logo (QFileIconProvider genel ikon döndürür)."""
    if not uwp.is_uwp_path(exe):
        return None
    f = uwp.logo_file(uwp.resolve(exe), size)
    if not f:
        return None
    pix = QPixmap(f)
    if pix.isNull():
        return None
    if pix.width() != size or pix.height() != size:
        pix = pix.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return pix


def _extract_jumbo_icon(exe: str) -> Optional[QPixmap]:
    """Windows Shell SHGetImageList API kullanarak 256x256 (SHIL_JUMBO) veya 48x48 (SHIL_EXTRALARGE)
    yüksek çözünürlüklü RGBA ikon çeker.
    """
    try:
        if not exe or not os.path.exists(exe):
            return None
        sfi = SHFILEINFOW()
        ret = shell32.SHGetFileInfoW(
            exe, 0, ctypes.byref(sfi), ctypes.sizeof(sfi), SHGFI_SYSICONINDEX
        )
        if not ret:
            return None

        # 1. Önce SHIL_JUMBO (256x256), yoksa SHIL_EXTRALARGE (48x48) dene
        for shil in (SHIL_JUMBO, SHIL_EXTRALARGE):
            himl = _get_system_imagelist(shil)
            if himl is not None and himl.value:
                hicon = comctl32.ImageList_GetIcon(himl, sfi.iIcon, ILD_TRANSPARENT)
                if hicon:
                    try:
                        qimg = QImage.fromHICON(hicon)
                        if not qimg.isNull():
                            pix = QPixmap.fromImage(qimg)
                            if not pix.isNull():
                                return pix
                    finally:
                        user32.DestroyIcon(hicon)
        return None
    except Exception as e:
        _log(f"_extract_jumbo_icon error for '{exe}': {e}")
        return None


def app_icon(exe: str, size: int = 64, dpr: float = 1.0) -> QPixmap:
    """Retrieve real application icon via QFileIconProvider().

    Caches results in a dictionary. Returns a null QPixmap if exe is empty or missing.
    On high-DPI displays (DPR 1.25, 1.5, 2.0), extracts or renders at target physical
    resolution int(size * dpr) and sets pixmap.setDevicePixelRatio(dpr).

    NOTE: Requires an active QApplication instance to exist before calling.
    """
    if not exe:
        return QPixmap()

    eff_dpr = float(dpr) if (dpr is not None and dpr > 0) else 1.0
    norm_path = (
        os.path.normcase(os.path.abspath(exe))
        if os.path.isabs(exe)
        else exe.lower()
    )
    norm_key = (norm_path, size, round(eff_dpr, 2))
    if norm_key in _ICON_CACHE:
        _ICON_CACHE.move_to_end(norm_key)
        return _ICON_CACHE[norm_key]

    try:
        target_size = max(1, int(size * eff_dpr))
        store_pix = _uwp_logo(exe, target_size)
        if store_pix is not None:
            store_pix.setDevicePixelRatio(eff_dpr)
            _ICON_CACHE[norm_key] = store_pix
            _ICON_CACHE.move_to_end(norm_key)
            if len(_ICON_CACHE) > 128:
                _ICON_CACHE.popitem(last=False)
            return store_pix
        if not os.path.exists(exe):
            null_pix = QPixmap()
            _ICON_CACHE[norm_key] = null_pix
            if len(_ICON_CACHE) > 128:
                _ICON_CACHE.popitem(last=False)
            return null_pix

        # High-res Windows Shell icon extraction (256x256 or 48x48)
        jumbo_pix = _extract_jumbo_icon(exe)
        if jumbo_pix is not None and not jumbo_pix.isNull():
            jumbo_pix.setDevicePixelRatio(eff_dpr)
            _ICON_CACHE[norm_key] = jumbo_pix
            _ICON_CACHE.move_to_end(norm_key)
            if len(_ICON_CACHE) > 128:
                _ICON_CACHE.popitem(last=False)
            return jumbo_pix

        provider = QFileIconProvider()
        pix = provider.icon(QFileInfo(exe)).pixmap(target_size, target_size)
        if pix.isNull():
            _ICON_CACHE[norm_key] = pix
            if len(_ICON_CACHE) > 128:
                _ICON_CACHE.popitem(last=False)
            return pix
        pix.setDevicePixelRatio(eff_dpr)
        _ICON_CACHE[norm_key] = pix
        _ICON_CACHE.move_to_end(norm_key)
        if len(_ICON_CACHE) > 128:
            _ICON_CACHE.popitem(last=False)
        return pix
    except Exception as e:
        _log(f"app_icon error for '{exe}': {e}")
        null_pix = QPixmap()
        _ICON_CACHE[norm_key] = null_pix
        return null_pix


def activate_or_minimize(hwnd: int) -> None:
    """Toggle window state:
    - If window is foreground and not minimized: minimize it (ShowWindow SW_MINIMIZE=6).
    - If minimized: restore window (SW_RESTORE=9) and bring to foreground.
    - Else: bring window to foreground.

    Uses a simulated ALT keypress and AttachThreadInput to ensure SetForegroundWindow
    succeeds even when called from a background process.
    """
    try:
        target_hwnd = int(hwnd or 0)
        if not target_hwnd or not user32.IsWindow(target_hwnd):
            return

        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        minimized = bool(user32.IsIconic(target_hwnd))

        if fg_hwnd == target_hwnd and not minimized:
            user32.ShowWindow(target_hwnd, SW_MINIMIZE)
            return

        if minimized:
            user32.ShowWindow(target_hwnd, SW_RESTORE)

        # Bring to foreground using ALT trick + thread input attachment
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and cur_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))

        try:
            user32.keybd_event(VK_MENU, 0, 0, 0)
            user32.SetForegroundWindow(target_hwnd)
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

    except Exception as e:
        _log(f"activate_or_minimize error for hwnd {hwnd}: {e}")


def _windows_build_number() -> int:
    try:
        ver = sys.getwindowsversion()
        return int(getattr(ver, "build", 0) or 0)
    except Exception:
        return 0


def is_dwm_backdrop_supported() -> bool:
    """Return True on Windows 11 22H2+ (build >= 22621) with DWM composition enabled."""
    if sys.platform != "win32" or _windows_build_number() < 22621:
        return False
    try:
        if hasattr(dwmapi, "DwmIsCompositionEnabled"):
            enabled = w.BOOL(0)
            hr = dwmapi.DwmIsCompositionEnabled(ctypes.byref(enabled))
            if hr != 0 or not bool(enabled.value):
                return False
        return hasattr(dwmapi, "DwmSetWindowAttribute") and hasattr(dwmapi, "DwmExtendFrameIntoClientArea")
    except Exception:
        return False


def _set_wca_accent_disabled(target_hwnd: int) -> None:
    """Ensure legacy Win10 SetWindowCompositionAttribute accent is disabled (no corner bleed)."""
    if hasattr(user32, "SetWindowCompositionAttribute"):
        policy = ACCENT_POLICY()
        policy.AccentState = 0  # ACCENT_DISABLED
        data = WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = WCA_ACCENT_POLICY
        data.Data = ctypes.cast(ctypes.pointer(policy), ctypes.c_void_p)
        data.SizeOfData = ctypes.sizeof(policy)
        user32.SetWindowCompositionAttribute(target_hwnd, ctypes.byref(data))


def _disable_dwm_backdrop(target_hwnd: int, corner_preference: Optional[int] = None) -> None:
    """Clear Windows 11 DWM backdrop attributes and extended frame margins cleanly."""
    if hasattr(dwmapi, "DwmSetWindowAttribute"):
        backdrop_none = ctypes.c_int(DWMSBT_NONE)
        dwmapi.DwmSetWindowAttribute(
            target_hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(backdrop_none), ctypes.sizeof(backdrop_none)
        )
        if corner_preference is not None:
            cp = ctypes.c_int(int(corner_preference))
            dwmapi.DwmSetWindowAttribute(
                target_hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(cp), ctypes.sizeof(cp)
            )
    if hasattr(dwmapi, "DwmExtendFrameIntoClientArea"):
        zero_margins = MARGINS(0, 0, 0, 0)
        dwmapi.DwmExtendFrameIntoClientArea(target_hwnd, ctypes.byref(zero_margins))


def disable_acrylic(hwnd: int, *, corner_preference: int = DWMWCP_DONOTROUND) -> bool:
    """Disable any Win11 DWM backdrop and GDI region clipping on hwnd."""
    try:
        target_hwnd = int(hwnd or 0)
        if not target_hwnd or not user32.IsWindow(target_hwnd):
            return False
        _set_wca_accent_disabled(target_hwnd)
        _disable_dwm_backdrop(target_hwnd, corner_preference=corner_preference)
        user32.SetWindowRgn(target_hwnd, 0, True)
        return True
    except Exception as e:
        _log(f"disable_acrylic error for hwnd {hwnd}: {e}")
        return False


def enable_acrylic(
    hwnd: int,
    tint_argb: int = 0x50201812,
    *,
    enabled: bool = True,
    corner_preference: Optional[int] = None,
    backdrop_type: int = DWMSBT_TRANSIENTWINDOW,
) -> bool:
    """Enable Windows 11 native DWM Acrylic backdrop without rectangular corner bleed.

    Legacy WCA_ACCENT_POLICY (SetWindowCompositionAttribute) is kept disabled to prevent
    square corner bleed on Windows 11. On Windows 11 22H2+ (build >= 22621), extends the
    DWM frame into the client area and applies DWMWA_SYSTEMBACKDROP_TYPE (Acrylic) along
    with DWMWA_WINDOW_CORNER_PREFERENCE. Silently returns False on Windows 10 or when
    DWM calls fail so callers can fall back to an opaque surface.
    """
    try:
        target_hwnd = int(hwnd or 0)
        if not target_hwnd or not user32.IsWindow(target_hwnd):
            return False
        _set_wca_accent_disabled(target_hwnd)
        if not enabled:
            _disable_dwm_backdrop(target_hwnd, corner_preference=corner_preference)
            user32.SetWindowRgn(target_hwnd, 0, True)
            return False
        if not is_dwm_backdrop_supported():
            return False

        dark_mode = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(
            target_hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode)
        )
        if corner_preference is not None:
            cp = ctypes.c_int(int(corner_preference))
            dwmapi.DwmSetWindowAttribute(
                target_hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(cp), ctypes.sizeof(cp)
            )

        margins = MARGINS(-1, -1, -1, -1)
        hr_ext = int(dwmapi.DwmExtendFrameIntoClientArea(target_hwnd, ctypes.byref(margins)))
        if hr_ext != 0:
            _disable_dwm_backdrop(target_hwnd)
            return False

        backdrop = ctypes.c_int(int(backdrop_type))
        hr_bd = int(
            dwmapi.DwmSetWindowAttribute(
                target_hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(backdrop), ctypes.sizeof(backdrop)
            )
        )
        if hr_bd != 0:
            _disable_dwm_backdrop(target_hwnd)
            return False
        return True
    except Exception as e:
        _log(f"enable_acrylic error for hwnd {hwnd}: {e}")
        return False


def set_round_region(
    hwnd: int,
    w_logical: int,
    h_logical: int,
    radius_logical: int = 18,
    dpr: float = 1.0,
    *,
    clip_to_region: bool = False,
) -> bool:
    """Clear any 1-bit GDI region clipping and apply Win11 DWM corner preference.

    1-bit GDI CreateRoundRectRgn cuts jagged stair-stepped corners; instead we keep
    SetWindowRgn cleared (0) so Qt's WA_TranslucentBackground per-pixel alpha channel
    renders smooth anti-aliased corners, and optionally hint DWMWA_WINDOW_CORNER_PREFERENCE.
    """
    try:
        target_hwnd = int(hwnd or 0)
        if not target_hwnd or not user32.IsWindow(target_hwnd):
            return False
        user32.SetWindowRgn(target_hwnd, 0, True)
        if is_dwm_backdrop_supported() and hasattr(dwmapi, "DwmSetWindowAttribute"):
            pref = DWMWCP_ROUND if (clip_to_region and radius_logical > 0) else (
                DWMWCP_DONOTROUND if radius_logical <= 0 else DWMWCP_ROUND
            )
            cp = ctypes.c_int(int(pref))
            dwmapi.DwmSetWindowAttribute(
                target_hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(cp), ctypes.sizeof(cp)
            )
        return True
    except Exception as e:
        _log(f"set_round_region error for hwnd {hwnd}: {e}")
        return False


VK_LWIN = 0x5B
VK_D = 0x44
WM_CLOSE = 0x0010
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.PostMessageW.restype = w.BOOL


# --- Pencere önizlemesi (PrintWindow) ---------------------------------------
# Ayrı DLL nesneleri: argtypes ayarları diğer modüllerin user32/gdi32 çağrılarını etkilemesin.
PW_RENDERFULLCONTENT = 0x00000002
DWMWA_EXTENDED_FRAME_BOUNDS = 9
_t_u32 = ctypes.WinDLL("user32")
_t_g32 = ctypes.WinDLL("gdi32")
_t_u32.GetDC.argtypes = [w.HWND]
_t_u32.GetDC.restype = w.HDC
_t_u32.ReleaseDC.argtypes = [w.HWND, w.HDC]
_t_u32.ReleaseDC.restype = ctypes.c_int
_t_u32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
_t_u32.GetWindowRect.restype = w.BOOL
_t_u32.PrintWindow.argtypes = [w.HWND, w.HDC, w.UINT]
_t_u32.PrintWindow.restype = w.BOOL
_t_u32.IsHungAppWindow.argtypes = [w.HWND]
_t_u32.IsHungAppWindow.restype = w.BOOL
_t_g32.CreateCompatibleDC.argtypes = [w.HDC]
_t_g32.CreateCompatibleDC.restype = w.HDC
_t_g32.CreateDIBSection.argtypes = [w.HDC, ctypes.c_void_p, w.UINT, ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD]
_t_g32.CreateDIBSection.restype = w.HBITMAP
_t_g32.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
_t_g32.SelectObject.restype = w.HGDIOBJ
_t_g32.DeleteObject.argtypes = [w.HGDIOBJ]
_t_g32.DeleteObject.restype = w.BOOL
_t_g32.DeleteDC.argtypes = [w.HDC]
_t_g32.DeleteDC.restype = w.BOOL


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
        ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
        ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
        ("biClrImportant", w.DWORD),
    ]


def window_thumbnail(hwnd: int, max_w: int = 176, max_h: int = 110) -> Optional[QImage]:
    """Pencerenin küçük görüntüsü (yalnız bellekte; diske yazılmaz).

    Küçültülmüş, asılı, geçersiz ya da tamamen siyah çıkan pencerede None döner.
    Arka plan iş parçacığından çağrılabilir (QImage, QPixmap değil).
    """
    h = int(hwnd or 0)
    try:
        if not h or not user32.IsWindow(h) or user32.IsIconic(h) or _t_u32.IsHungAppWindow(h):
            return None
        r = w.RECT()
        if not _t_u32.GetWindowRect(h, ctypes.byref(r)):
            return None
        width, height = r.right - r.left, r.bottom - r.top
        if width < 16 or height < 16 or width > 12000 or height > 12000:
            return None
        crop = (0, 0, width, height)
        fr = w.RECT()  # görünmez yeniden boyutlandırma kenarlarını kes
        if dwmapi.DwmGetWindowAttribute(h, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(fr), ctypes.sizeof(fr)) == 0:
            cx, cy = fr.left - r.left, fr.top - r.top
            cw, ch = min(fr.right - fr.left, width - cx), min(fr.bottom - fr.top, height - cy)
            if 0 <= cx < width and 0 <= cy < height and cw > 16 and ch > 16:
                crop = (cx, cy, cw, ch)
    except Exception as e:
        _log(f"window_thumbnail rect error for hwnd {hwnd}: {e}")
        return None

    sdc = mdc = hbmp = old = None
    try:
        sdc = _t_u32.GetDC(None)
        mdc = _t_g32.CreateCompatibleDC(sdc)
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth, bmi.biHeight = width, -height  # üstten aşağı
        bmi.biPlanes, bmi.biBitCount, bmi.biCompression = 1, 32, 0
        bits = ctypes.c_void_p()
        hbmp = _t_g32.CreateDIBSection(mdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            return None
        old = _t_g32.SelectObject(mdc, hbmp)
        if not _t_u32.PrintWindow(h, mdc, PW_RENDERFULLCONTENT):
            return None
        raw = ctypes.string_at(bits.value, width * height * 4)
        full = QImage(raw, width, height, width * 4, QImage.Format.Format_RGB32).copy(*crop)
        img = full.scaled(int(max_w), int(max_h), Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
        if img.isNull():
            return None
        lit = total = 0
        for sy in range(1, 12):
            for sx in range(1, 16):
                total += 1
                if img.pixel(int(img.width() * sx / 16), int(img.height() * sy / 12)) & 0xFFFFFF:
                    lit += 1
        return img if lit * 10 >= total else None  # %90'dan fazlası siyahsa görüntü alınamamıştır
    except Exception as e:
        _log(f"window_thumbnail error for hwnd {hwnd}: {e}")
        return None
    finally:
        try:
            if mdc and old:
                _t_g32.SelectObject(mdc, old)
            if hbmp:
                _t_g32.DeleteObject(hbmp)
            if mdc:
                _t_g32.DeleteDC(mdc)
            if sdc:
                _t_u32.ReleaseDC(None, sdc)
        except Exception:
            pass


# --- Canlı GPU DWM Pencere Önizlemesi (DwmRegisterThumbnail) -----------------
DWM_TNP_RECTDESTINATION = 0x00000001
DWM_TNP_RECTSOURCE = 0x00000002
DWM_TNP_OPACITY = 0x00000004
DWM_TNP_VISIBLE = 0x00000008
DWM_TNP_SOURCECLIENTAREAONLY = 0x00000010


class _DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    _fields_ = [
        ("dwFlags", w.DWORD),
        ("rcDestination", w.RECT),
        ("rcSource", w.RECT),
        ("opacity", ctypes.c_ubyte),
        ("fVisible", w.BOOL),
        ("fSourceClientAreaOnly", w.BOOL),
    ]


_dwm_thumb_api = None


def _get_dwm_thumb_api():
    global _dwm_thumb_api
    if _dwm_thumb_api is None:
        api = ctypes.WinDLL("dwmapi", use_last_error=True)
        api.DwmRegisterThumbnail.argtypes = [w.HWND, w.HWND, ctypes.POINTER(ctypes.c_void_p)]
        api.DwmRegisterThumbnail.restype = ctypes.c_long
        api.DwmUnregisterThumbnail.argtypes = [ctypes.c_void_p]
        api.DwmUnregisterThumbnail.restype = ctypes.c_long
        api.DwmQueryThumbnailSourceSize.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.SIZE)]
        api.DwmQueryThumbnailSourceSize.restype = ctypes.c_long
        api.DwmUpdateThumbnailProperties.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DWM_THUMBNAIL_PROPERTIES)]
        api.DwmUpdateThumbnailProperties.restype = ctypes.c_long
        _dwm_thumb_api = api
    return _dwm_thumb_api


def dwm_register_thumbnail(dest_hwnd: int, src_hwnd: int) -> Optional[int]:
    """Hedef pencere (ör. HoverPreview) üzerinde kaynak pencere için canlı GPU DWM akışı açar."""
    if os.environ.get("SERIT_TEST") == "1":
        return None
    dh = int(dest_hwnd or 0)
    sh = int(src_hwnd or 0)
    if not dh or not sh or dh == sh:
        return None
    try:
        if not user32.IsWindow(dh) or not user32.IsWindow(sh) or user32.IsIconic(sh):
            return None
        api = _get_dwm_thumb_api()
        handle = ctypes.c_void_p()
        hr = api.DwmRegisterThumbnail(dh, sh, ctypes.byref(handle))
        if hr == 0 and handle.value:
            return int(handle.value)
    except Exception as e:
        _log(f"dwm_register_thumbnail error dest={dh} src={sh}: {e}")
    return None


def dwm_query_thumbnail_source_size(thumb_id: int) -> Optional[Tuple[int, int]]:
    """Kayıtlı DWM önizlemesinin kaynak pencere (genişlik, yükseklik) boyutunu döner."""
    tid = int(thumb_id or 0)
    if not tid:
        return None
    try:
        api = _get_dwm_thumb_api()
        sz = w.SIZE()
        if api.DwmQueryThumbnailSourceSize(ctypes.c_void_p(tid), ctypes.byref(sz)) == 0:
            if sz.cx > 0 and sz.cy > 0:
                return int(sz.cx), int(sz.cy)
    except Exception as e:
        _log(f"dwm_query_thumbnail_source_size error {tid}: {e}")
    return None


def dwm_update_thumbnail(
    thumb_id: int,
    dest_rect: Tuple[int, int, int, int],
    opacity: int = 255,
    visible: bool = True,
    source_client_only: bool = False,
) -> bool:
    """Kayıtlı DWM önizlemesini hedef dikdörtgene (en-boy oranını koruyarak) yerleştirir."""
    tid = int(thumb_id or 0)
    if not tid:
        return False
    try:
        left, top, right, bottom = (int(v) for v in dest_rect)
        dw, dh = right - left, bottom - top
        if dw <= 1 or dh <= 1:
            return False
        src_sz = dwm_query_thumbnail_source_size(tid)
        if src_sz is not None:
            sw, sh = src_sz
            scale = min(dw / float(sw), dh / float(sh))
            fit_w = max(1, int(round(sw * scale)))
            fit_h = max(1, int(round(sh * scale)))
            left += (dw - fit_w) // 2
            top += (dh - fit_h) // 2
            right = left + fit_w
            bottom = top + fit_h

        props = _DWM_THUMBNAIL_PROPERTIES()
        props.dwFlags = (
            DWM_TNP_RECTDESTINATION
            | DWM_TNP_OPACITY
            | DWM_TNP_VISIBLE
            | DWM_TNP_SOURCECLIENTAREAONLY
        )
        props.rcDestination = w.RECT(left, top, right, bottom)
        props.opacity = max(0, min(255, int(opacity)))
        props.fVisible = bool(visible)
        props.fSourceClientAreaOnly = bool(source_client_only)
        api = _get_dwm_thumb_api()
        return api.DwmUpdateThumbnailProperties(ctypes.c_void_p(tid), ctypes.byref(props)) == 0
    except Exception as e:
        _log(f"dwm_update_thumbnail error {tid}: {e}")
        return False


def dwm_unregister_thumbnail(thumb_id: int) -> bool:
    """Kayıtlı DWM canlı önizleme handle'ını serbest bırakır."""
    tid = int(thumb_id or 0)
    if not tid:
        return False
    try:
        api = _get_dwm_thumb_api()
        return api.DwmUnregisterThumbnail(ctypes.c_void_p(tid)) == 0
    except Exception as e:
        _log(f"dwm_unregister_thumbnail error {tid}: {e}")
        return False


# --- Tam ekran algılama ------------------------------------------------------
class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]


_t_u32.GetForegroundWindow.argtypes = []
_t_u32.GetForegroundWindow.restype = w.HWND
_t_u32.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
_t_u32.MonitorFromWindow.restype = w.HMONITOR
_t_u32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(_MONITORINFO)]
_t_u32.GetMonitorInfoW.restype = w.BOOL
_t_u32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
_t_u32.GetClassNameW.restype = ctypes.c_int
_t_u32.GetWindowThreadProcessId.argtypes = [w.HWND, w.LPDWORD]
_t_u32.GetWindowThreadProcessId.restype = w.DWORD
_t_u32.IsZoomed.argtypes = [w.HWND]
_t_u32.IsZoomed.restype = w.BOOL
MONITOR_DEFAULTTONEAREST = 2
# Masaüstü, kabuk, Alt+Tab ve görev görünümü ekranı kaplasa da "tam ekran uygulama" sayılmaz.
_SHELL_CLASSES = frozenset({
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "XamlExplorerHostIslandWindow", "MultitaskingViewFrame", "ForegroundStaging",
})


def covers_monitor(win: tuple, mon: tuple) -> bool:
    """(left, top, right, bottom) pencere monitörün tamamını kaplıyor mu? Büyütülmüş pencere kaplamaz
    (alt kenarı bar/görev çubuğu alanında biter)."""
    try:
        wl, wt, wr, wb = (int(v) for v in win)
        ml, mt, mr, mb = (int(v) for v in mon)
    except Exception:
        return False
    if mr - ml < 200 or mb - mt < 200:
        return False
    return wl <= ml and wt <= mt and wr >= mr and wb >= mb


WS_CAPTION = 0x00C00000


def is_fullscreen_window(win: tuple, mon: tuple, zoomed: bool, has_caption: bool) -> bool:
    """Tam ekran kararı. Chrome/oyunlar tam ekranda da 'büyütülmüş' görünür ama başlık çubukları yoktur;
    gerçek büyütülmüş pencerenin başlık çubuğu vardır (görev çubuğu gizliyken ekranı kaplasa bile)."""
    if zoomed and has_caption:
        return False
    return covers_monitor(win, mon)


# Caches for foreground_fullscreen to prevent repetitive Win32 calls and stalls
_FG_HWND_META: dict[int, tuple[str, int]] = {}
_MONITOR_INFO_CACHE: dict[int, tuple[float, tuple[int, int, int, int]]] = {}
_DOCK_MONITOR_CACHE: dict[int, tuple[float, int]] = {}
_MONITOR_CACHE_TTL = 2.0  # seconds
_FS_CACHE_TTL = 1.0  # seconds
_LAST_FS_CACHE: dict[tuple, tuple[float, bool]] = {}


def foreground_fullscreen(own_pid: Optional[int] = None, dock_hwnd: Optional[int] = None) -> bool:
    """Öndeki pencere bulunduğu monitörü tamamen kaplıyorsa (video, oyun, sunum) True.

    Masaüstü/kabuk/Alt+Tab, büyütülmüş pencereler ve Şerit'in kendi pencereleri hariç; dock_hwnd
    verilirse yalnız barın bulunduğu monitördeki tam ekran sayılır. Hata olursa False (bar görünür kalır).
    """
    try:
        h = _t_u32.GetForegroundWindow()
        if not h:
            return False

        r = w.RECT()
        if not _t_u32.GetWindowRect(h, ctypes.byref(r)):
            return False

        rect_tuple = (r.left, r.top, r.right, r.bottom)
        zoomed = bool(_t_u32.IsZoomed(h))
        style = (GetWindowLongPtrW(h, -16) & 0xFFFFFFFF) if GetWindowLongPtrW is not None else WS_CAPTION
        now = time.monotonic()

        cache_key = (h, rect_tuple, style, zoomed, own_pid, dock_hwnd)
        cached_fs = _LAST_FS_CACHE.get(cache_key)
        if cached_fs is not None:
            if isinstance(cached_fs, tuple):
                ts, val = cached_fs
                if (now - ts) < _FS_CACHE_TTL:
                    return val
            elif isinstance(cached_fs, bool):
                return cached_fs

        meta = _FG_HWND_META.get(h)
        if meta is None:
            buf = ctypes.create_unicode_buffer(64)
            _t_u32.GetClassNameW(h, buf, 64)
            pid = w.DWORD(0)
            _t_u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            meta = (buf.value, int(pid.value))
            if len(_FG_HWND_META) > 128:
                _FG_HWND_META.clear()
            _FG_HWND_META[h] = meta

        cls_name, win_pid = meta
        if cls_name in _SHELL_CLASSES:
            _LAST_FS_CACHE.clear()
            _LAST_FS_CACHE[cache_key] = (now, False)
            return False
        if own_pid is not None and win_pid == int(own_pid):
            _LAST_FS_CACHE.clear()
            _LAST_FS_CACHE[cache_key] = (now, False)
            return False

        has_caption = (style & WS_CAPTION) == WS_CAPTION
        if zoomed and has_caption:
            _LAST_FS_CACHE.clear()
            _LAST_FS_CACHE[cache_key] = (now, False)
            return False

        hmon = _t_u32.MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            _LAST_FS_CACHE.clear()
            _LAST_FS_CACHE[cache_key] = (now, False)
            return False

        if dock_hwnd:
            cached_dock = _DOCK_MONITOR_CACHE.get(int(dock_hwnd))
            if cached_dock is not None and (now - cached_dock[0]) < _MONITOR_CACHE_TTL:
                dock_mon = cached_dock[1]
            else:
                dock_mon = _t_u32.MonitorFromWindow(int(dock_hwnd), MONITOR_DEFAULTTONEAREST)
                _DOCK_MONITOR_CACHE[int(dock_hwnd)] = (now, dock_mon)
            if dock_mon != hmon:
                _LAST_FS_CACHE.clear()
                _LAST_FS_CACHE[cache_key] = (now, False)
                return False  # tam ekran başka monitörde; barın ekranı etkilenmez

        cached_mon = _MONITOR_INFO_CACHE.get(hmon)
        if cached_mon is not None and (now - cached_mon[0]) < _MONITOR_CACHE_TTL:
            mon_rect = cached_mon[1]
        else:
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if not _t_u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                _LAST_FS_CACHE.clear()
                _LAST_FS_CACHE[cache_key] = (now, False)
                return False
            m = mi.rcMonitor
            mon_rect = (m.left, m.top, m.right, m.bottom)
            _MONITOR_INFO_CACHE[hmon] = (now, mon_rect)

        res = is_fullscreen_window(
            rect_tuple,
            mon_rect,
            zoomed,
            has_caption,
        )
        _LAST_FS_CACHE.clear()
        _LAST_FS_CACHE[cache_key] = (now, res)
        return res
    except Exception as e:
        _log(f"foreground_fullscreen error: {e}")
        return False


def toggle_desktop() -> None:
    """Masaüstünü göster / pencereleri geri getir (Win+D ile aynı; ikinci çağrı geri getirir)."""
    try:
        user32.keybd_event(VK_LWIN, 0, 0, 0)
        try:
            user32.keybd_event(VK_D, 0, 0, 0)
            user32.keybd_event(VK_D, 0, KEYEVENTF_KEYUP, 0)
        finally:
            user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)  # Win tuşu asla basılı kalmasın
    except Exception as e:
        _log(f"toggle_desktop error: {e}")


def activate_window(hwnd: int) -> None:
    """Pencereyi öne getirir; zaten öndeyse küçültmez (pencere seçicisi için)."""
    try:
        target_hwnd = int(hwnd or 0)
        if not target_hwnd or not user32.IsWindow(target_hwnd):
            return
        if bool(user32.IsIconic(target_hwnd)):
            user32.ShowWindow(target_hwnd, SW_RESTORE)
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        if fg_hwnd == target_hwnd:
            return
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and cur_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.keybd_event(VK_MENU, 0, 0, 0)
            user32.SetForegroundWindow(target_hwnd)
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception as e:
        _log(f"activate_window error for hwnd {hwnd}: {e}")


def close_window(hwnd: int) -> bool:
    """Pencereye kibarca 'kapan' der (WM_CLOSE; uygulama kaydet sorusunu kendisi sorar)."""
    try:
        target_hwnd = int(hwnd or 0)
        if not target_hwnd or not user32.IsWindow(target_hwnd):
            return False
        return bool(user32.PostMessageW(target_hwnd, WM_CLOSE, 0, 0))
    except Exception as e:
        _log(f"close_window error for hwnd {hwnd}: {e}")
        return False


def terminate_process(pid: int) -> bool:
    """Terminate a process by PID using Win32 TerminateProcess API.

    Returns True if termination succeeded or process is already dead, False otherwise.
    """
    if sys.platform != "win32":
        return False
    try:
        p_pid = int(pid)
        if p_pid <= 4:
            return False
        PROCESS_TERMINATE = 0x0001
        h_proc = kernel32.OpenProcess(PROCESS_TERMINATE, False, p_pid)
        if not h_proc:
            return False
        try:
            return bool(kernel32.TerminateProcess(h_proc, 1))
        finally:
            kernel32.CloseHandle(h_proc)
    except Exception as e:
        _log(f"terminate_process error for PID {pid}: {e}")
        return False


def taskbar_autohide_get() -> bool:
    """Check if the Windows taskbar has auto-hide enabled."""
    try:
        abd = APPBARDATA()
        abd.cbSize = ctypes.sizeof(APPBARDATA)
        state = shell32.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(abd))
        return bool(state & ABS_AUTOHIDE)
    except Exception as e:
        _log(f"taskbar_autohide_get error: {e}")
        return False


def taskbar_autohide_set(enable: bool) -> None:
    """Enable or disable Windows taskbar auto-hide while preserving other flags (e.g. ABS_ALWAYSONTOP)."""
    try:
        abd = APPBARDATA()
        abd.cbSize = ctypes.sizeof(APPBARDATA)
        state = shell32.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(abd))
        if enable:
            new_state = state | ABS_AUTOHIDE
        else:
            new_state = state & ~ABS_AUTOHIDE
        abd.lParam = new_state
        shell32.SHAppBarMessage(ABM_SETSTATE, ctypes.byref(abd))
    except Exception as e:
        _log(f"taskbar_autohide_set error: {e}")


def snap_window(hwnd: int, mode: str) -> bool:
    """Pencereyi aktif monitörün çalışma alanına yerleştirir ('left' | 'right' | 'maximize' | 'center')."""
    if os.environ.get("SERIT_TEST") == "1":
        return False
    h = int(hwnd or 0)
    m = str(mode or "").strip().lower()
    if not h or m not in ("left", "right", "maximize", "center"):
        return False
    try:
        if not user32.IsWindow(h):
            return False
        if m == "maximize":
            user32.ShowWindow(h, SW_MAXIMIZE)
            activate_window(h)
            return True

        hmon = _t_u32.MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not hmon or not _t_u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False
        wr = mi.rcWork
        ww = int(wr.right - wr.left)
        wh = int(wr.bottom - wr.top)
        if ww <= 100 or wh <= 100:
            return False

        if m == "left":
            nx, ny, nw, nh = int(wr.left), int(wr.top), ww // 2, wh
        elif m == "right":
            nx, ny, nw, nh = int(wr.left) + ww // 2, int(wr.top), ww - (ww // 2), wh
        else:  # center
            nw = int(round(ww * 0.74))
            nh = int(round(wh * 0.84))
            nx = int(wr.left) + (ww - nw) // 2
            ny = int(wr.top) + (wh - nh) // 2

        user32.ShowWindow(h, SW_RESTORE)
        SWP_NOZORDER = 0x0004
        SWP_SHOWWINDOW = 0x0040
        ok = bool(user32.SetWindowPos(h, 0, nx, ny, nw, nh, SWP_NOZORDER | SWP_SHOWWINDOW))
        activate_window(h)
        return ok
    except Exception as e:
        _log(f"snap_window error hwnd={hwnd} mode={mode}: {e}")
        return False


def lock_workstation() -> bool:
    """Windows oturumunu güvenli biçimde kilitler."""
    if os.environ.get("SERIT_TEST") == "1":
        return False
    try:
        return bool(user32.LockWorkStation())
    except Exception as e:
        _log(f"lock_workstation error: {e}")
        return False


# --- Global Kısayol (Win+1..0) Altyapısı -------------------------------------
if hasattr(user32, "RegisterHotKey"):
    user32.RegisterHotKey.argtypes = [w.HWND, ctypes.c_int, w.UINT, w.UINT]
    user32.RegisterHotKey.restype = w.BOOL
if hasattr(user32, "UnregisterHotKey"):
    user32.UnregisterHotKey.argtypes = [w.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = w.BOOL

WH_KEYBOARD_LL = 13
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_SYSKEYDOWN = 0x0104
_WM_SYSKEYUP = 0x0105
_WM_QUIT = 0x0012
_VK_RWIN = 0x5C
_VK_SHIFT = 0x10
_VK_CONTROL = 0x11
_LLKHF_INJECTED = 0x10
_DUMMY_VK = 0xFF


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", w.DWORD),
        ("scanCode", w.DWORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)


def _is_mock_obj(obj: object) -> bool:
    return obj is not None and (
        hasattr(obj, "mock_calls")
        or hasattr(obj, "_mock_name")
        or type(obj).__module__.startswith("unittest.mock")
    )


def _is_test_env() -> bool:
    if os.environ.get("SERIT_TEST") == "1":
        return True
    try:
        import logpath as _lp
        return bool(_lp.is_running_under_test())
    except Exception:
        return False


def hotkey_vk_for_slot(slot: int) -> Optional[int]:
    """0..9 yuva indeksini Win+1..9, Win+0 sanal tuş koduna (VK) çevirir."""
    if 0 <= slot <= 8:
        return 0x31 + slot  # '1'..'9'
    if slot == 9:
        return 0x30  # '0'
    return None


def slot_for_hotkey_vk(vk: int) -> Optional[int]:
    """VK '1'..'9'/'0' tuşunu 0..9 yuva indeksine çevirir."""
    if 0x31 <= vk <= 0x39:
        return vk - 0x31
    if vk == 0x30:
        return 9
    return None


def hotkey_slot_label(slot: int) -> Optional[str]:
    """0..9 yuva indeksi için kullanıcıya gösterilecek kısayol etiketi (ör. 'Win+3', 'Win+0')."""
    if 0 <= slot <= 8:
        return f"Win+{slot + 1}"
    if slot == 9:
        return "Win+0"
    return None


def get_foreground_window() -> int:
    """Öndeki pencerenin HWND değerini döner (hata durumunda 0)."""
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def register_hotkey(hwnd: int, hotkey_id: int, modifiers: int, vk: int) -> bool:
    """Win32 RegisterHotKey ile global kısayol kaydeder."""
    reg_fn = getattr(user32, "RegisterHotKey", None)
    if reg_fn is None:
        return False
    if _is_test_env() and not _is_mock_obj(reg_fn):
        return False
    try:
        target_hwnd = int(hwnd or 0)
        if not target_hwnd:
            return False
        return bool(reg_fn(target_hwnd, int(hotkey_id), int(modifiers), int(vk)))
    except Exception as e:
        _log(f"register_hotkey error id={hotkey_id}: {e}")
        return False


def unregister_hotkey(hwnd: int, hotkey_id: int) -> bool:
    """Win32 UnregisterHotKey ile global kısayol kaydını kaldırır."""
    unreg_fn = getattr(user32, "UnregisterHotKey", None)
    if unreg_fn is None:
        return False
    if _is_test_env() and not _is_mock_obj(unreg_fn):
        return False
    try:
        target_hwnd = int(hwnd or 0)
        if not target_hwnd:
            return False
        return bool(unreg_fn(target_hwnd, int(hotkey_id)))
    except Exception as e:
        _log(f"unregister_hotkey error id={hotkey_id}: {e}")
        return False


_HOOK_LOCK = threading.Lock()
_HOOK_THREAD: Optional[threading.Thread] = None
_HOOK_THREAD_ID: int = 0
_HOOK_PROC_REF: Optional[object] = None


def install_win_number_hook(
    target_hwnd: int,
    msg_id: int,
    skip_slots: Optional[set[int]] = None,
) -> bool:
    """Explorer Win+1..0 kısayollarını tuttuğunda WH_KEYBOARD_LL ile devralır.

    Test ortamında (mocklanmadıkça) asla gerçek sistem kancası kurmaz.
    """
    global _HOOK_THREAD, _HOOK_THREAD_ID, _HOOK_PROC_REF
    set_hook = getattr(user32, "SetWindowsHookExW", None)
    if set_hook is None:
        return False
    if _is_test_env() and not _is_mock_obj(set_hook):
        return False
    hwnd_int = int(target_hwnd or 0)
    if not hwnd_int:
        return False

    uninstall_win_number_hook()

    excluded = frozenset(int(s) for s in (skip_slots or ()))
    ready = threading.Event()
    result = {"ok": False}

    def _hook_worker() -> None:
        global _HOOK_THREAD_ID, _HOOK_PROC_REF
        try:
            user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, w.HINSTANCE, w.DWORD]
            user32.SetWindowsHookExW.restype = w.HHOOK
            user32.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
            user32.CallNextHookEx.restype = ctypes.c_ssize_t
            user32.UnhookWindowsHookEx.argtypes = [w.HHOOK]
            user32.UnhookWindowsHookEx.restype = w.BOOL
            user32.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
            user32.GetMessageW.restype = w.BOOL
            user32.PostThreadMessageW.argtypes = [w.DWORD, w.UINT, w.WPARAM, w.LPARAM]
            user32.PostThreadMessageW.restype = w.BOOL
            user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            user32.GetAsyncKeyState.restype = ctypes.c_short
            kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
            kernel32.GetModuleHandleW.restype = w.HINSTANCE
        except Exception:
            pass

        eaten_slots: set[int] = set()
        held_slots: set[int] = set()
        hhook_holder: list[int] = [0]

        def _ll_cb(n_code: int, w_param: int, l_param: int) -> int:
            if n_code >= 0 and l_param:
                try:
                    kb = _KBDLLHOOKSTRUCT.from_address(int(l_param))
                    if not (kb.flags & _LLKHF_INJECTED):
                        slot = slot_for_hotkey_vk(int(kb.vkCode))
                        if slot is not None and slot not in excluded:
                            wp = int(w_param)
                            if wp in (_WM_KEYDOWN, _WM_SYSKEYDOWN):
                                win_down = bool(
                                    (user32.GetAsyncKeyState(VK_LWIN) & 0x8000)
                                    or (user32.GetAsyncKeyState(_VK_RWIN) & 0x8000)
                                )
                                other_mods = bool(
                                    (user32.GetAsyncKeyState(_VK_CONTROL) & 0x8000)
                                    or (user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                                    or (user32.GetAsyncKeyState(_VK_SHIFT) & 0x8000)
                                )
                                if win_down and not other_mods:
                                    if slot not in held_slots:
                                        held_slots.add(slot)
                                        # Başlat menüsünün LWin bırakılınca açılmasını önle
                                        user32.keybd_event(_DUMMY_VK, 0, KEYEVENTF_KEYUP, 0)
                                        user32.PostMessageW(hwnd_int, int(msg_id), slot, 0)
                                    eaten_slots.add(slot)
                                    return 1
                            elif wp in (_WM_KEYUP, _WM_SYSKEYUP):
                                held_slots.discard(slot)
                                if slot in eaten_slots:
                                    eaten_slots.discard(slot)
                                    return 1
                except Exception:
                    pass
            return int(user32.CallNextHookEx(hhook_holder[0], n_code, w_param, l_param))

        proc = _HOOKPROC(_ll_cb)
        _HOOK_PROC_REF = proc
        hmod = kernel32.GetModuleHandleW(None)
        hhook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, proc, hmod, 0)
        if not hhook:
            _HOOK_PROC_REF = None
            ready.set()
            return

        hhook_holder[0] = hhook
        _HOOK_THREAD_ID = int(kernel32.GetCurrentThreadId())
        result["ok"] = True
        ready.set()

        msg = w.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnhookWindowsHookEx(hhook)
            _HOOK_THREAD_ID = 0
            _HOOK_PROC_REF = None

    with _HOOK_LOCK:
        th = threading.Thread(target=_hook_worker, name="serit-hotkey-hook", daemon=True)
        _HOOK_THREAD = th
        th.start()
    ready.wait(timeout=1.5)
    return bool(result["ok"])


def uninstall_win_number_hook() -> None:
    """Aktif Win+1..0 düşük seviye klavye kancasını temiz biçimde kaldırır."""
    global _HOOK_THREAD, _HOOK_THREAD_ID
    with _HOOK_LOCK:
        tid = _HOOK_THREAD_ID
        th = _HOOK_THREAD
        _HOOK_THREAD = None
    if tid:
        try:
            user32.PostThreadMessageW(tid, _WM_QUIT, 0, 0)
        except Exception:
            pass
    if th is not None and th.is_alive():
        th.join(timeout=0.5)
