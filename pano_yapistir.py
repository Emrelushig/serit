"""pano_yapistir.py - Şerit Pano P0 doğrudan yapıştırma (Auto-Paste) motoru.

Görevler:
  * remember_target(): Şerit pano paneli açılmadan önceki ön plan penceresini (HWND) kaydeder.
  * paste_item(item, plain=False):
      1. Kendi koyduğumuz içeriğin geçmişe yeniden eklenmemesi için ClipboardMonitor'ı bastırır.
      2. Öğeyi sistem panosuna koyar (plain=True ise yalnız CF_UNICODETEXT; görselse QImage).
      3. Hedef pencereyi AttachThreadInput + SetForegroundWindow ile güvenle öne getirir.
      4. Win32 SendInput ile Ctrl+V gönderir.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as _w
import os
import sys
import threading
import time
import weakref
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtGui import QGuiApplication, QImage

_dir = str(Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import clipboard  # noqa: E402
import logpath  # noqa: E402

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
SW_RESTORE = 9

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_V = 0x56


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", _w.LONG),
        ("dy", _w.LONG),
        ("mouseData", _w.DWORD),
        ("dwFlags", _w.DWORD),
        ("time", _w.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", _w.WORD),
        ("wScan", _w.WORD),
        ("dwFlags", _w.DWORD),
        ("time", _w.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", _w.DWORD),
        ("wParamL", _w.WORD),
        ("wParamH", _w.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [
        ("type", _w.DWORD),
        ("_u", _INPUT_UNION),
    ]


try:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = _w.HWND
    user32.IsWindow.argtypes = [_w.HWND]
    user32.IsWindow.restype = _w.BOOL
    user32.IsIconic.argtypes = [_w.HWND]
    user32.IsIconic.restype = _w.BOOL
    user32.ShowWindow.argtypes = [_w.HWND, ctypes.c_int]
    user32.ShowWindow.restype = _w.BOOL
    user32.GetWindowThreadProcessId.argtypes = [_w.HWND, _w.LPDWORD]
    user32.GetWindowThreadProcessId.restype = _w.DWORD
    user32.AttachThreadInput.argtypes = [_w.DWORD, _w.DWORD, _w.BOOL]
    user32.AttachThreadInput.restype = _w.BOOL
    user32.SetForegroundWindow.argtypes = [_w.HWND]
    user32.SetForegroundWindow.restype = _w.BOOL
    user32.BringWindowToTop.argtypes = [_w.HWND]
    user32.BringWindowToTop.restype = _w.BOOL
    user32.SendInput.argtypes = [_w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = _w.UINT

    user32.OpenClipboard.argtypes = [_w.HWND]
    user32.OpenClipboard.restype = _w.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = _w.BOOL
    user32.SetClipboardData.argtypes = [_w.UINT, _w.HANDLE]
    user32.SetClipboardData.restype = _w.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = _w.BOOL

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = _w.DWORD
    kernel32.GlobalAlloc.argtypes = [_w.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = _w.HGLOBAL
    kernel32.GlobalLock.argtypes = [_w.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [_w.HGLOBAL]
    kernel32.GlobalUnlock.restype = _w.BOOL
    kernel32.GlobalFree.argtypes = [_w.HGLOBAL]
    kernel32.GlobalFree.restype = _w.HGLOBAL
except Exception:  # pragma: no cover - Windows dışı ortam
    user32 = None
    kernel32 = None

_LOCK = threading.Lock()
_TARGET_HWND: int = 0
_MONITOR_REF: Optional[weakref.ReferenceType[Any]] = None


def _is_mock_obj(obj: Any) -> bool:
    return obj is not None and (
        hasattr(obj, "mock_calls")
        or hasattr(obj, "_mock_name")
        or type(obj).__module__.startswith("unittest.mock")
    )


def _is_test_env() -> bool:
    if os.environ.get("SERIT_ALLOW_REAL_UI") == "1":
        return False
    if os.environ.get("SERIT_TEST") == "1":
        return True
    try:
        return bool(logpath.is_running_under_test())
    except Exception:
        return False


def _allow_win32_call(fn: Any) -> bool:
    """Testlerde mocklanmamış gerçek Win32 yan etkilerini engeller."""
    if fn is None:
        return False
    if _is_test_env() and not _is_mock_obj(fn):
        return False
    return True


def set_monitor(monitor: Optional[Any]) -> None:
    """Aktif ClipboardMonitor örneğini kaydeder (yapıştırma sırasında bastırma için)."""
    global _MONITOR_REF
    with _LOCK:
        _MONITOR_REF = weakref.ref(monitor) if monitor is not None else None


def get_monitor() -> Optional[Any]:
    with _LOCK:
        return _MONITOR_REF() if _MONITOR_REF is not None else None


def _window_pid(hwnd: int) -> int:
    if user32 is None or not hwnd:
        return 0
    try:
        pid = _w.DWORD(0)
        user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        return int(pid.value or 0)
    except Exception:
        return 0


def remember_target(hwnd: Optional[int] = None) -> int:
    """Şerit paneli açılmadan önceki ön plan penceresini (HWND) kaydeder.

    Şerit'in kendi sürecine ait pencereler hedef olarak kaydedilmez; böylece önceki gerçek
    hedef uygulama korunur.
    """
    global _TARGET_HWND
    if user32 is None:
        return 0
    try:
        candidate = int(hwnd) if hwnd is not None else int(user32.GetForegroundWindow() or 0)
        if not candidate:
            return get_target_hwnd()
        if not user32.IsWindow(candidate):
            return get_target_hwnd()
        pid = _window_pid(candidate)
        if pid and pid == os.getpid():
            return get_target_hwnd()
        with _LOCK:
            _TARGET_HWND = candidate
        return candidate
    except Exception:
        return get_target_hwnd()


def get_target_hwnd() -> int:
    with _LOCK:
        return _TARGET_HWND


def clear_target() -> None:
    global _TARGET_HWND
    with _LOCK:
        _TARGET_HWND = 0


def put_clipboard_plain_text(text: str) -> bool:
    """Panoya YALNIZCA CF_UNICODETEXT formatında düz metin yazar (biçimlendirme yok)."""
    if not isinstance(text, str) or not text:
        return False
    if user32 is None or kernel32 is None:
        return False
    open_fn = getattr(user32, "OpenClipboard", None)
    if not _allow_win32_call(open_fn):
        return True
    data = (text + "\x00").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(hmem)
        res = user32.SetClipboardData(CF_UNICODETEXT, hmem)
        if not res:
            kernel32.GlobalFree(hmem)
            return False
        return True
    except Exception:
        return False
    finally:
        try:
            user32.CloseClipboard()
        except Exception:
            pass


def put_clipboard_image(image_path: str) -> bool:
    """Yerel PNG yolundaki görseli sistem panosuna yazar."""
    if not image_path or not os.path.isfile(image_path):
        return False
    img = QImage(image_path)
    if img.isNull():
        return False
    clip = QGuiApplication.clipboard()
    if clip is None:
        return False
    set_img = getattr(clip, "setImage", None)
    if _is_test_env() and not _is_mock_obj(set_img) and not _is_mock_obj(clip):
        return True
    try:
        clip.setImage(img)
        return True
    except Exception:
        return False


def _put_clipboard_text(text: str) -> bool:
    """Metni sistem panosuna yazar (Qt veya Win32 CF_UNICODETEXT)."""
    if not isinstance(text, str) or not text:
        return False
    clip = QGuiApplication.clipboard()
    if clip is not None:
        set_txt = getattr(clip, "setText", None)
        if not _is_test_env() or _is_mock_obj(set_txt) or _is_mock_obj(clip):
            try:
                clip.setText(text)
                return True
            except Exception:
                pass
    return put_clipboard_plain_text(text)


def focus_window(hwnd: int) -> bool:
    """Hedef pencereyi AttachThreadInput + SetForegroundWindow ile güvenle öne getirir."""
    target = int(hwnd or 0)
    if not target or user32 is None or kernel32 is None:
        return False
    set_fg = getattr(user32, "SetForegroundWindow", None)
    if not _allow_win32_call(set_fg):
        return False
    try:
        if not user32.IsWindow(target):
            return False
        if bool(user32.IsIconic(target)):
            user32.ShowWindow(target, SW_RESTORE)

        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        if fg_hwnd == target:
            return True

        cur_tid = int(kernel32.GetCurrentThreadId() or 0)
        fg_tid = int(user32.GetWindowThreadProcessId(fg_hwnd, None) or 0) if fg_hwnd else 0
        target_tid = int(user32.GetWindowThreadProcessId(target, None) or 0)

        attached_fg = False
        attached_target = False
        if cur_tid and fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if cur_tid and target_tid and target_tid != cur_tid and target_tid != fg_tid:
            attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))

        try:
            if hasattr(user32, "BringWindowToTop"):
                user32.BringWindowToTop(target)
            return bool(user32.SetForegroundWindow(target))
        finally:
            if attached_target:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        return False


def _make_key_input(vk: int, *, key_up: bool = False) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki.wVk = int(vk)
    inp.ki.wScan = 0
    inp.ki.dwFlags = KEYEVENTF_KEYUP if key_up else 0
    inp.ki.time = 0
    inp.ki.dwExtraInfo = 0
    return inp


def send_ctrl_v() -> bool:
    """Win32 SendInput ile Ctrl+V tuş dizisi gönderir."""
    if user32 is None:
        return False
    send_fn = getattr(user32, "SendInput", None)
    if not _allow_win32_call(send_fn):
        return False
    try:
        events = (INPUT * 4)(
            _make_key_input(VK_CONTROL, key_up=False),
            _make_key_input(VK_V, key_up=False),
            _make_key_input(VK_V, key_up=True),
            _make_key_input(VK_CONTROL, key_up=True),
        )
        sent = int(send_fn(4, events, ctypes.sizeof(INPUT)) or 0)
        return sent == 4
    except Exception:
        return False


def paste_item(
    item: Dict[str, Any],
    plain: bool = False,
    *,
    target_hwnd: Optional[int] = None,
    monitor: Optional[Any] = None,
    delay_ms: int = 35,
) -> bool:
    """Pano öğesini sistem panosuna yazar, önceki pencereyi odaklar ve Ctrl+V gönderir.

    * plain=True ise yalnız CF_UNICODETEXT olarak düz metin koyar.
    * kind=='image' ve plain=False ise görseli koyar.
    * Monitör bastırma bayrağıyla kendi koyduğumuz öğenin geçmişe tekrar girmesini önler.
    """
    if not isinstance(item, dict):
        return False

    kind = str(item.get("kind") or "text").lower()
    text = str(item.get("text") or "")
    image_path = str(item.get("image_path") or "")
    image_hash = str(item.get("image_hash") or (Path(image_path).stem if image_path else ""))

    is_image_paste = (kind == "image" and not plain)
    if is_image_paste:
        if not image_path:
            return False
    else:
        if not text:
            return False

    # 1. Monitörü bastır (kendi koyduğumuz kopya geçmişe yeniden eklenmesin).
    mon = monitor if monitor is not None else get_monitor()
    if is_image_paste:
        clipboard.suppress_next_capture(image_hash=image_hash or None, ttl_s=2.0)
        if mon is not None and hasattr(mon, "suppress_next"):
            mon.suppress_next(image_hash=image_hash or None, ttl_s=2.0)
    else:
        clipboard.suppress_next_capture(text=text, ttl_s=2.0)
        if mon is not None and hasattr(mon, "suppress_next"):
            mon.suppress_next(text=text, ttl_s=2.0)

    # 2. Öğeyi panoya yerleştir.
    if is_image_paste:
        placed = put_clipboard_image(image_path)
    elif plain:
        placed = put_clipboard_plain_text(text)
    else:
        placed = _put_clipboard_text(text)

    if not placed:
        return False

    # 3. Hedef pencereyi öne getir ve Ctrl+V gönder.
    hwnd = int(target_hwnd) if target_hwnd is not None else get_target_hwnd()
    if not hwnd:
        return False
    if not focus_window(hwnd):
        return False
    if delay_ms > 0:
        time.sleep(float(delay_ms) / 1000.0)
    return send_ctrl_v()
