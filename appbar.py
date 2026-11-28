"""appbar.py — Şerit'in ortak Windows AppBar (SHAppBarMessage) denetleyicisi.

İki parçalı Şerit'te iki AppBar olacak: üstte ince durum şeridi (ABE_TOP) ve altta
dock (ABE_BOTTOM). Bu modül ikisi için tek bir sözleşme sunar:

* Fiziksel piksel hesabı: SHAppBarMessage FİZİKSEL piksel ister, Qt mantıksal piksel
  verir (%125 ölçekte 864 mantıksal = 1080 fiziksel). Monitör dikdörtgeni doğrudan
  Windows'tan (MonitorFromWindow + GetMonitorInfoW) alınır, kalınlık
  ``round(thickness_logical * dpr)`` ile fiziksele çevrilir.
* ABM_QUERYPOS sonucuna uyulur: başka bir AppBar (görev çubuğu, Rainmeter, …) varsa
  Windows'un önerdiği kenara dizilir; zorla monitör kenarı dayatılmaz.
* İdempotent: ``(hwnd, edge, rcMonitor, rcWork, kalınlık, dpr)`` değişmediyse
  ``register()`` HİÇ SHAppBarMessage çağırmaz. ABM_SETPOS Explorer'a senkron RPC
  yapıp tüm maksimize pencereleri yeniden boyutlandırdığı için (~300–500 ms GUI
  takılması) ve her SETPOS bir WM_SETTINGCHANGE(SPI_SETWORKAREA) yankısı ürettiği
  için bu önbellek tekrarlı/yankı çağrılarını eler.
* ABM_REMOVE temizliği: ``unregister()`` + isteğe bağlı ``atexit`` güvencesi.
* Çalışma zamanı durum dosyası (``serit_appbars.json``): kayıtlı HWND'ler yazılır,
  unregister'da çıkarılır (boş kalınca dosya silinir). Bekçi ani çökmede bu dosyadan
  her HWND için ABM_REMOVE çağırabilir (bkz. ``load_state``).

Not: SHAppBarMessage, hWnd'nin sahibi GUI thread'inden çağrılmalıdır (worker
thread'den çağrı Explorer ↔ hWnd senkron mesajlaşmasında kilitlenme riski taşır).
"""

from __future__ import annotations

import atexit
import ctypes
import json
import os
from pathlib import Path
import threading
import time
import weakref
from typing import Any, Callable, Dict, List, Optional, Tuple

try:  # winapi, global shell32.SHAppBarMessage argtypes'ını APPBARDATA ile kurar; aynı tip şart.
    import winapi as _winapi

    APPBARDATA = _winapi.APPBARDATA
except Exception:  # pragma: no cover - winapi yüklenemezse (ör. bekçi tek başına) yerel tanım
    import ctypes.wintypes as _w

    _winapi = None

    class APPBARDATA(ctypes.Structure):  # type: ignore[no-redef]
        _fields_ = [
            ("cbSize", _w.DWORD),
            ("hWnd", _w.HWND),
            ("uCallbackMessage", _w.UINT),
            ("uEdge", _w.UINT),
            ("rc", _w.RECT),
            ("lParam", _w.LPARAM),
        ]


# --- Sabitler ---------------------------------------------------------------
ABM_NEW = 0
ABM_REMOVE = 1
ABM_QUERYPOS = 2
ABM_SETPOS = 3

ABE_LEFT = 0
ABE_TOP = 1
ABE_RIGHT = 2
ABE_BOTTOM = 3

MONITOR_DEFAULTTONEAREST = 2

STATE_FILE_NAME = "serit_appbars.json"
DEFAULT_STATE_FILE = Path(__file__).resolve().parent / STATE_FILE_NAME

# Bu süreyi aşan SHAppBarMessage dizileri log'a yazılır (GUI takılması teşhisi).
SLOW_CALL_MS = 250.0

Rect = Tuple[int, int, int, int]  # (left, top, right, bottom) — fiziksel piksel
MonitorInfoFn = Callable[[int], Optional[Tuple[Rect, Rect]]]  # hwnd -> (rcMonitor, rcWork)

_EDGE_NAMES = {ABE_LEFT: "left", ABE_TOP: "top", ABE_RIGHT: "right", ABE_BOTTOM: "bottom"}


# --- Win32 yardımcıları -----------------------------------------------------
_PRIVATE_USER32: Optional[Any] = None


def _private_user32() -> Any:
    """Global windll.user32 argtypes'ını ezmeyen özel bir user32 örneği."""
    global _PRIVATE_USER32
    if _PRIVATE_USER32 is None:
        import ctypes.wintypes as _wt

        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        u32.MonitorFromWindow.restype = ctypes.c_void_p
        u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u32.GetMonitorInfoW.restype = _wt.BOOL
        _PRIVATE_USER32 = u32
    return _PRIVATE_USER32


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]


def win32_monitor_info(hwnd: int) -> Optional[Tuple[Rect, Rect]]:
    """hwnd'nin bulunduğu monitörün (rcMonitor, rcWork) dikdörtgenleri — fiziksel piksel."""
    try:
        u32 = _private_user32()
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        hmon = u32.MonitorFromWindow(ctypes.c_void_p(int(hwnd)), MONITOR_DEFAULTTONEAREST)
        if not hmon or not u32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
            return None
        m, wk = mi.rcMonitor, mi.rcWork
        return (int(m.left), int(m.top), int(m.right), int(m.bottom)), (
            int(wk.left), int(wk.top), int(wk.right), int(wk.bottom))
    except Exception:
        return None


def _default_shell32() -> Any:
    # Çağrı anında çözülür: testlerin patch("ctypes.windll.shell32...") yamaları geçerli olsun.
    return ctypes.windll.shell32


# --- Durum dosyası ----------------------------------------------------------
_STATE_LOCK = threading.Lock()


def _read_state_raw(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_state(path: Optional[Path] = None) -> Tuple[Optional[int], List[int]]:
    """Durum dosyasını okur: (pid, [hwnd, ...]). Dosya yok/bozuksa (None, [])."""
    data = _read_state_raw(Path(path) if path is not None else DEFAULT_STATE_FILE)
    pid = data.get("pid")
    try:
        pid = int(pid) if pid is not None else None
    except (TypeError, ValueError):
        pid = None
    hwnds: List[int] = []
    for h in data.get("hwnds") or []:
        try:
            hv = int(h)
        except (TypeError, ValueError):
            continue
        if hv and hv not in hwnds:
            hwnds.append(hv)
    return pid, hwnds


def _write_state(path: Path, data: Dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _state_add(path: Path, pid: int, hwnd: int, edge: int, name: str, rect: Optional[Rect]) -> None:
    with _STATE_LOCK:
        data = _read_state_raw(path)
        if data.get("pid") != pid:  # önceki (ölmüş) sürecin kaydı: bu süreç devraldı
            data = {}
        bars = data.get("appbars") if isinstance(data.get("appbars"), dict) else {}
        bars[str(int(hwnd))] = {"edge": int(edge), "name": str(name),
                                "rect": list(rect) if rect else None}
        _write_state(path, {"pid": int(pid), "hwnds": [int(k) for k in bars], "appbars": bars,
                            "updated": time.time()})


def _state_remove(path: Path, pid: int, hwnd: int) -> None:
    with _STATE_LOCK:
        path = Path(path)
        if not path.exists():
            return
        data = _read_state_raw(path)
        if data.get("pid") not in (None, pid):
            return  # başka sürecin dosyası; dokunma
        bars = data.get("appbars") if isinstance(data.get("appbars"), dict) else {}
        bars.pop(str(int(hwnd)), None)
        if not bars:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            return
        _write_state(path, {"pid": int(pid), "hwnds": [int(k) for k in bars], "appbars": bars,
                            "updated": time.time()})


# --- atexit güvencesi -------------------------------------------------------
_LIVE: "weakref.WeakSet[AppBarController]" = weakref.WeakSet()
_ATEXIT_INSTALLED = False


def _release_all_at_exit() -> None:
    for ctl in list(_LIVE):
        try:
            if ctl.registered:
                ctl.unregister()
        except Exception:
            pass


def _ensure_atexit() -> None:
    global _ATEXIT_INSTALLED
    if not _ATEXIT_INSTALLED:
        atexit.register(_release_all_at_exit)
        _ATEXIT_INSTALLED = True


# --- Denetleyici ------------------------------------------------------------
class AppBarController:
    """Tek bir kenar (ABE_TOP / ABE_BOTTOM) için AppBar kaydı.

    Kullanım (GUI thread'inden)::

        ab = AppBarController(ABE_TOP, name="top")
        ab.register(int(widget.winId()), thickness_logical=26, dpr=screen.devicePixelRatio())
        l, t, r, b = ab.logical_rect(screen.geometry().x(), screen.geometry().y())
        ...
        ab.unregister()

    ``register`` aynı girdilerle tekrar çağrılırsa SHAppBarMessage çağrılmaz
    (``last_skipped`` True olur). Explorer yeniden başladığında ``reregister()``.
    """

    def __init__(
        self,
        edge: int = ABE_BOTTOM,
        *,
        name: str = "",
        state_file: Optional[Path] = DEFAULT_STATE_FILE,
        shell32: Any = None,
        monitor_info: Optional[MonitorInfoFn] = None,
        release_at_exit: bool = False,
        log: Optional[Callable[[str], None]] = None,
        pid: Optional[int] = None,
    ) -> None:
        if edge not in (ABE_TOP, ABE_BOTTOM):
            raise ValueError(f"desteklenmeyen AppBar kenarı: {edge!r} (yalnız ABE_TOP / ABE_BOTTOM)")
        self.edge: int = int(edge)
        self.name: str = name or _EDGE_NAMES.get(self.edge, str(edge))
        self.state_file: Optional[Path] = Path(state_file) if state_file is not None else None
        self._shell32 = shell32
        self._monitor_info: MonitorInfoFn = monitor_info or win32_monitor_info
        self._log = log
        self._pid = int(pid) if pid is not None else os.getpid()

        self._registered: bool = False
        self._hwnd: Optional[int] = None
        self._cache_key: Optional[tuple] = None
        self.rect_phys: Optional[Rect] = None      # SETPOS ile ayrılan dikdörtgen
        self.monitor_phys: Optional[Rect] = None   # rcMonitor
        self.work_phys: Optional[Rect] = None      # SETPOS sonrası rcWork
        self.dpr: float = 1.0
        self.thickness_phys: int = 0
        self._last_thickness_logical: Optional[float] = None
        self.last_skipped: bool = False
        self.message_count: int = 0                # toplam SHAppBarMessage çağrısı (teşhis/test)
        self.last_call_ms: float = 0.0

        if release_at_exit:
            _LIVE.add(self)
            _ensure_atexit()

    # ------------------------------------------------------------------ durum
    @property
    def registered(self) -> bool:
        return self._registered

    @registered.setter
    def registered(self, value: bool) -> None:
        """Geriye uyum: False atamak kaydı 'kaybolmuş' sayar (ABM_REMOVE ÇAĞIRMAZ)."""
        if value:
            self._registered = True
        else:
            self.mark_lost()

    @property
    def hwnd(self) -> Optional[int]:
        return self._hwnd

    @hwnd.setter
    def hwnd(self, value: Optional[int]) -> None:
        self._hwnd = int(value) if value else None
        if value is None:
            self._cache_key = None

    def mark_lost(self) -> None:
        """Kayıt dışarıdan geçersizleşti (ör. Explorer yeniden başladı): bayrak + önbellek sıfırlanır."""
        self._registered = False
        self._cache_key = None

    def invalidate(self) -> None:
        """İdempotent önbelleği unut: bir sonraki register() QUERYPOS/SETPOS'u yeniden yapar."""
        self._cache_key = None

    # ------------------------------------------------------------------ çekirdek
    def _shell(self) -> Any:
        return self._shell32 if self._shell32 is not None else _default_shell32()

    def _send(self, msg: int, abd: Any) -> int:
        self.message_count += 1
        return self._shell().SHAppBarMessage(msg, ctypes.byref(abd))

    def _new_abd(self, hwnd: int) -> Any:
        abd = APPBARDATA()
        abd.cbSize = ctypes.sizeof(APPBARDATA)
        abd.hWnd = int(hwnd)
        abd.uCallbackMessage = 0
        abd.uEdge = self.edge
        return abd

    def compute_rect(self, monitor: Rect, thickness_phys: int) -> Rect:
        """İstenen (QUERYPOS öncesi) dikdörtgen: monitörün tam genişliği, kenara yapışık şerit."""
        left, top, right, bottom = monitor
        t = max(0, int(thickness_phys))
        if self.edge == ABE_TOP:
            return (left, top, right, top + t)
        return (left, bottom - t, right, bottom)

    def register(self, hwnd: int, thickness_logical: float, dpr: float = 1.0, *, force: bool = False) -> bool:
        """AppBar'ı kaydet/konumlandır. Başarılıysa True.

        Aynı (hwnd, kenar, monitör, çalışma alanı, kalınlık, dpr) için ikinci çağrı
        SHAppBarMessage çalıştırmadan True döner (``last_skipped=True``).
        """
        self.last_skipped = False
        hwnd = int(hwnd or 0)
        if not hwnd:
            return False
        try:
            dpr_f = float(dpr) if dpr and float(dpr) > 0 else 1.0
        except (TypeError, ValueError):
            dpr_f = 1.0
        thick = int(round(float(thickness_logical) * dpr_f))
        self._last_thickness_logical = float(thickness_logical)
        mon = self._monitor_info(hwnd)
        if mon is None:
            return False
        if self._registered and self._hwnd not in (None, hwnd):
            # Pencere tutamacı değişti: eskisini bırak, yenisiyle kaydol.
            self.unregister()
        key = (hwnd, self.edge, tuple(mon[0]), tuple(mon[1]), thick, round(dpr_f, 4))
        if (not force and self._registered and key == self._cache_key
                and self.rect_phys is not None):
            self.last_skipped = True
            self.dpr = dpr_f
            return True

        t0 = time.perf_counter()
        try:
            abd = self._new_abd(hwnd)
            if not self._registered:
                if not self._send(ABM_NEW, abd):
                    return False
                self._registered = True
                self._hwnd = hwnd
                self._cache_key = None
            monitor, _work = mon
            r = self.compute_rect(monitor, thick)
            abd.rc.left, abd.rc.top, abd.rc.right, abd.rc.bottom = r
            self._send(ABM_QUERYPOS, abd)
            # QUERYPOS'un önerdiği kenara uy, kalınlığı koru.
            if self.edge == ABE_TOP:
                abd.rc.bottom = abd.rc.top + thick
            else:
                abd.rc.top = abd.rc.bottom - thick
            self._send(ABM_SETPOS, abd)
            self.rect_phys = (int(abd.rc.left), int(abd.rc.top), int(abd.rc.right), int(abd.rc.bottom))
            self.monitor_phys = tuple(int(v) for v in monitor)  # type: ignore[assignment]
            self.thickness_phys = thick
            self.dpr = dpr_f
            # SETPOS çalışma alanını değiştirir; önbellek anahtarını SONRAKİ rcWork ile kur ki
            # kendi WM_SETTINGCHANGE yankımız bir daha SETPOS tetiklemesin.
            after = self._monitor_info(hwnd) or mon
            self.work_phys = tuple(int(v) for v in after[1])  # type: ignore[assignment]
            self._cache_key = (hwnd, self.edge, tuple(after[0]), tuple(after[1]), thick, round(dpr_f, 4))
            self._write_state_add(hwnd)
            return True
        finally:
            self.last_call_ms = (time.perf_counter() - t0) * 1000.0
            if self.last_call_ms >= SLOW_CALL_MS and self._log is not None:
                try:
                    self._log(f"appbar[{self.name}] register {self.last_call_ms:.0f} ms")
                except Exception:
                    pass

    def reregister(self, hwnd: Optional[int] = None, thickness_logical: Optional[float] = None,
                   dpr: Optional[float] = None) -> bool:
        """Explorer yeniden başladıktan sonra: kaydı kayıp say, son değerlerle yeniden kaydol."""
        h = hwnd if hwnd is not None else self._hwnd
        th = thickness_logical if thickness_logical is not None else self._last_thickness_logical
        self.mark_lost()
        self._hwnd = None
        if not h or th is None:
            return False
        return self.register(int(h), float(th), self.dpr if dpr is None else dpr)

    def unregister(self, hwnd: Optional[int] = None) -> bool:
        """ABM_REMOVE ile alanı serbest bırak ve durum dosyasından çıkar."""
        if not self._registered:
            return False
        h = int(self._hwnd or hwnd or 0)
        if not h:
            return False
        ok = True
        try:
            self._send(ABM_REMOVE, self._new_abd(h))
        except Exception:
            ok = False
            raise
        finally:
            self._registered = False
            self._hwnd = None
            self._cache_key = None
            self.rect_phys = None
            self._write_state_remove(h)
        return ok

    # ------------------------------------------------------------------ dönüşümler
    def logical_rect(self, screen_x: int, screen_y: int, dpr: Optional[float] = None) -> Optional[Rect]:
        """Ayrılan dikdörtgen (mantıksal, ekran koordinatı; right/bottom HARİÇ uç).

        ``screen_x/screen_y``: QScreen.geometry() sol-üst köşesi (mantıksal).
        Alt dock için barın oturacağı son satır ``bottom - 1``; üst şerit için
        popover'ların açılabileceği ilk satır ``bottom``.
        """
        if self.rect_phys is None or self.monitor_phys is None:
            return None
        d = float(dpr) if dpr else (self.dpr or 1.0)
        ml, mt = self.monitor_phys[0], self.monitor_phys[1]
        l, t, r, b = self.rect_phys
        return (int(screen_x) + int(round((l - ml) / d)), int(screen_y) + int(round((t - mt) / d)),
                int(screen_x) + int(round((r - ml) / d)), int(screen_y) + int(round((b - mt) / d)))

    # ------------------------------------------------------------------ durum dosyası
    def _write_state_add(self, hwnd: int) -> None:
        if self.state_file is None:
            return
        try:
            _state_add(self.state_file, self._pid, hwnd, self.edge, self.name, self.rect_phys)
        except Exception as exc:
            if self._log is not None:
                try:
                    self._log(f"appbar[{self.name}] durum dosyası yazılamadı: {exc}")
                except Exception:
                    pass

    def _write_state_remove(self, hwnd: int) -> None:
        if self.state_file is None:
            return
        try:
            _state_remove(self.state_file, self._pid, hwnd)
        except Exception as exc:
            if self._log is not None:
                try:
                    self._log(f"appbar[{self.name}] durum dosyası güncellenemedi: {exc}")
                except Exception:
                    pass


__all__ = [
    "ABE_BOTTOM",
    "ABE_TOP",
    "ABM_NEW",
    "ABM_QUERYPOS",
    "ABM_REMOVE",
    "ABM_SETPOS",
    "APPBARDATA",
    "AppBarController",
    "DEFAULT_STATE_FILE",
    "STATE_FILE_NAME",
    "load_state",
    "win32_monitor_info",
]
