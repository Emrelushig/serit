"""notification_center.py - Windows + Şerit birleşik Bildirim Merkezi.

Özellikler:
  - WinRT `Windows.UI.Notifications.Management.UserNotificationListener` üzerinden
    olay tabanlı (event-driven) Windows bildirim geçmişi ve canlı bildirim takibi.
  - `winrt-Windows.UI.Notifications` paketi kurulu değilse zarifçe kapalı/devre dışı
    duruma geçer; eksik modülü raporlar ve Şerit'in kendi `alerts.py` uyarılarıyla
    çalışmaya devam eder.
  - Kullanıcı bildirim izni vermediyse panelde "Bildirim erişimi ver" düğmesiyle
    Windows Ayarlar (`ms-settings:privacy-notifications`) sayfasını açar.
  - Uygulamaya göre gruplu bildirim listesi (ikon, uygulama adı, başlık, metin, zaman),
    tek tek kapatma, uygulama grubunun tümünü temizleme ve hepsini temizleme.
  - Bildirime tıklandığında ilgili uygulamayı öne getirme / açma (Şerit uyarılarında
    ilgili panele yönlendirme).
  - Tamamen `panel_style.py` tasarım dili ve UI Spec v1 tokenları ile saf QPainter çizimi.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import datetime as dt
import importlib
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
import weakref

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, Signal
try:
    from shiboken6 import isValid as _qt_is_valid  # type: ignore
except Exception:
    def _qt_is_valid(_obj: Any) -> bool:
        return True
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

_SERIT_DIR = str(Path(__file__).resolve().parent)
if _SERIT_DIR not in sys.path:
    sys.path.insert(0, _SERIT_DIR)

import panel_style as ps  # noqa: E402
import ui_icons  # noqa: E402

try:
    import logpath  # noqa: E402
except Exception:
    logpath = None

try:
    import sources  # noqa: E402
except Exception:
    sources = None

try:
    import theme  # noqa: E402
except Exception:
    theme = None

try:
    import winapi  # noqa: E402
except Exception:
    winapi = None

try:
    import uwp  # noqa: E402
except Exception:
    uwp = None


__all__ = [
    "NOTIF_BTN_W",
    "PRIVACY_NOTIFICATIONS_URI",
    "REQUIRED_WINRT_PACKAGES",
    "NotificationItem",
    "NotificationGroup",
    "NotificationStore",
    "WinRTNotificationListener",
    "NotificationPanel",
    "winrt_notifications_supported",
    "open_notification_settings",
    "activate_notification_app",
    "format_relative_time",
    "draw_notification_bell_button",
]


PRIVACY_NOTIFICATIONS_URI: str = "ms-settings:privacy-notifications"
REQUIRED_WINRT_PACKAGES: Tuple[str, ...] = ("winrt-Windows.UI.Notifications",)
NOTIF_BTN_W: float = 34.0
MAX_HISTORY_ITEMS: int = 100
POLL_INTERVAL_ACTIVE_S: float = 5.0
POLL_INTERVAL_IDLE_S: float = 15.0

# Erişim durumları
ACCESS_UNKNOWN = "unknown"
ACCESS_ALLOWED = "allowed"
ACCESS_DENIED = "denied"
ACCESS_UNAVAILABLE = "unavailable"


def _log_err(scope: str, exc: Exception) -> None:
    if sources is not None and hasattr(sources, "log_err"):
        try:
            sources.log_err(scope, exc)
            return
        except Exception:
            pass


def _is_under_test() -> bool:
    if os.environ.get("SERIT_TEST") == "1":
        return True
    if logpath is not None and hasattr(logpath, "is_running_under_test"):
        try:
            return bool(logpath.is_running_under_test())
        except Exception:
            return False
    return False


# ==============================================================================
# 1. WINRT MODÜL ALGILAMA VE PERSİSTENT ARKA PLAN OLAY DÖNGÜSÜ
# ==============================================================================


def _load_winrt_modules() -> Tuple[Optional[Any], Optional[Any], List[str]]:
    """WinRT UserNotificationListener modüllerini güvenli şekilde yükler."""
    missing: List[str] = []
    mgmt = None
    notif = None
    try:
        mgmt = importlib.import_module("winrt.windows.ui.notifications.management")
    except Exception:
        missing.append("winrt-Windows.UI.Notifications")
    try:
        notif = importlib.import_module("winrt.windows.ui.notifications")
    except Exception:
        if "winrt-Windows.UI.Notifications" not in missing:
            missing.append("winrt-Windows.UI.Notifications")
    return mgmt, notif, missing


def winrt_notifications_supported() -> Dict[str, Any]:
    """Windows bildirim dinleyicisi için gereken WinRT modülünün kurulu olup olmadığını döner."""
    mgmt, notif, missing = _load_winrt_modules()
    listener_cls = getattr(mgmt, "UserNotificationListener", None) if mgmt is not None else None
    if mgmt is not None and notif is not None and listener_cls is not None:
        return {
            "supported": True,
            "missing": [],
            "reason": "WinRT Windows.UI.Notifications.Management kullanımda",
        }
    return {
        "supported": False,
        "missing": missing or list(REQUIRED_WINRT_PACKAGES),
        "reason": "winrt-Windows.UI.Notifications paketi yüklü değil",
    }


def _extract_winrt_timestamp(raw_time: Any) -> float:
    """WinRT DateTime / datetime / float zaman bilgisini Unix epoch saniyesine çevirir."""
    if raw_time is None:
        return time.time()
    if isinstance(raw_time, (int, float)):
        val = float(raw_time)
        # Windows FILETIME (100ns ticks since 1601-01-01) -> Unix epoch
        if val > 1e15:
            return max(0.0, (val - 116444736000000000.0) / 10_000_000.0)
        return val
    if isinstance(raw_time, dt.datetime):
        if raw_time.tzinfo is None:
            return raw_time.replace(tzinfo=dt.timezone.utc).timestamp()
        return raw_time.timestamp()
    uni = getattr(raw_time, "universal_time", None)
    if uni is not None:
        try:
            return max(0.0, (float(uni) - 116444736000000000.0) / 10_000_000.0)
        except Exception:
            pass
    return time.time()


def _extract_winrt_text(user_notif: Any, notif_mod: Any) -> Tuple[str, str]:
    """UserNotification nesnesinden (başlık, metin) çıkarır."""
    texts: List[str] = []
    try:
        n_obj = getattr(user_notif, "notification", None)
        visual = getattr(n_obj, "visual", None) if n_obj is not None else None
        if visual is not None:
            binding = None
            known = getattr(notif_mod, "KnownNotificationBindings", None) if notif_mod is not None else None
            toast_generic = None
            if known is not None:
                toast_generic = getattr(known, "toast_generic", None) or getattr(known, "TOAST_GENERIC", None)
            if not toast_generic:
                toast_generic = "ToastGeneric"
            if hasattr(visual, "get_binding"):
                try:
                    binding = visual.get_binding(toast_generic)
                except Exception:
                    binding = None
            if binding is None:
                bindings = getattr(visual, "bindings", None)
                if bindings:
                    try:
                        binding = bindings[0]
                    except Exception:
                        binding = None
            if binding is not None and hasattr(binding, "get_text_elements"):
                elems = binding.get_text_elements() or []
                for el in elems:
                    txt = str(getattr(el, "text", "") or "").strip()
                    if txt:
                        texts.append(txt)
    except Exception:
        pass

    if not texts:
        return "", ""
    title = texts[0]
    body = " ".join(texts[1:]).strip() if len(texts) > 1 else ""
    return title, body


def _read_logo_bytes_sync(app_info: Any) -> Optional[bytes]:
    """AppDisplayInfo.get_logo akışından ham PNG baytlarını (varsa) okur."""
    try:
        display_info = getattr(app_info, "display_info", None)
        if display_info is None or not hasattr(display_info, "get_logo"):
            return None
        # Bazı mock'larda get_logo() doğrudan bytes veya senkron nesne dönebilir
        logo_ref = None
        try:
            from winrt.windows.foundation import Size  # type: ignore
            logo_ref = display_info.get_logo(Size(32.0, 32.0))
        except Exception:
            try:
                logo_ref = display_info.get_logo((32, 32))
            except Exception:
                return None
        if isinstance(logo_ref, (bytes, bytearray)):
            return bytes(logo_ref)
    except Exception:
        pass
    return None


async def _read_logo_bytes_async(app_info: Any) -> Optional[bytes]:
    """WinRT RandomAccessStreamReference üzerinden uygulama logosunu asenkron okur."""
    try:
        display_info = getattr(app_info, "display_info", None)
        if display_info is None or not hasattr(display_info, "get_logo"):
            return None
        logo_ref = None
        try:
            from winrt.windows.foundation import Size  # type: ignore
            logo_ref = display_info.get_logo(Size(32.0, 32.0))
        except Exception:
            try:
                logo_ref = display_info.get_logo((32, 32))
            except Exception:
                return None
        if logo_ref is None:
            return None
        if isinstance(logo_ref, (bytes, bytearray)):
            return bytes(logo_ref)
        if hasattr(logo_ref, "open_read_async"):
            stream = await logo_ref.open_read_async()
            size = int(getattr(stream, "size", 0) or 0)
            if size <= 0 or size > 512 * 1024:
                return None
            try:
                from winrt.windows.storage.streams import DataReader  # type: ignore
                reader = DataReader(stream)
                await reader.load_async(size)
                buf = bytearray(size)
                reader.read_bytes(buf)
                return bytes(buf)
            except Exception:
                return None
    except Exception:
        return None
    return None


# ==============================================================================
# 2. VERİ MODELİ VE DEPO (NotificationStore)
# ==============================================================================


@dataclasses.dataclass
class NotificationItem:
    """Tekil bildirim öğesi (Windows WinRT bildirimi veya Şerit uyarısı)."""

    id: str
    source: str                 # "windows" | "serit"
    app_id: str                 # gruplama anahtarı (AUMID / "serit" / küçük harf ad)
    app_name: str               # görünen uygulama adı
    title: str
    body: str
    timestamp: float
    read: bool = False
    win_id: Optional[int] = None
    aumid: str = ""
    exe: str = ""
    accent: Optional[str] = None
    kind: str = ""
    icon_bytes: Optional[bytes] = None
    icon_pixmap: Optional[QPixmap] = None
    alert: Optional[Any] = None

    def is_critical(self) -> bool:
        acc = (self.accent or "").strip().upper()
        return acc in ("#FF453A", "#FF6E6E", "#FF3B30")


@dataclasses.dataclass
class NotificationGroup:
    """Aynı uygulamaya ait bildirim grubu (en yeni bildirim üstte)."""

    app_id: str
    app_name: str
    source: str
    items: List[NotificationItem]
    aumid: str = ""
    exe: str = ""
    accent: Optional[str] = None
    icon_pixmap: Optional[QPixmap] = None
    icon_bytes: Optional[bytes] = None

    @property
    def unread_count(self) -> int:
        return sum(1 for it in self.items if not it.read)

    @property
    def latest_timestamp(self) -> float:
        return max((it.timestamp for it in self.items), default=0.0)


def _normalize_app_id(app_id: str, app_name: str) -> str:
    raw = (app_id or "").strip()
    if raw:
        return raw.lower()
    name = (app_name or "").strip().lower()
    return name or "unknown"


def _clean_app_name(app_name: str, aumid: str = "", exe: str = "") -> str:
    name = (app_name or "").strip()
    if name:
        return name
    if aumid:
        base = aumid.split("!")[0].split("_")[0].split(".")[-1].strip()
        if base:
            return base
    if exe:
        stem = Path(exe).stem
        if stem:
            return stem
    return "Uygulama"


def format_relative_time(ts: float, now: Optional[float] = None) -> str:
    """Türkçe kısa zaman etiketi ('Şimdi', '3 dk', '2 sa', '14:25', 'Dün')."""
    cur = time.time() if now is None else float(now)
    diff = cur - float(ts)
    if diff < 60.0:
        return "Şimdi"
    if diff < 3600.0:
        return f"{int(diff // 60)} dk"
    if diff < 6 * 3600.0:
        return f"{int(diff // 3600)} sa"
    tz = getattr(sources, "LOCAL_TZ", dt.timezone(dt.timedelta(hours=3)))
    dt_item = dt.datetime.fromtimestamp(float(ts), tz=tz)
    dt_now = dt.datetime.fromtimestamp(cur, tz=tz)
    if dt_item.date() == dt_now.date():
        return dt_item.strftime("%H:%M")
    if (dt_now.date() - dt_item.date()).days == 1:
        return "Dün"
    return dt_item.strftime("%d.%m")


class NotificationStore(QObject):
    """Thread-safe bildirim deposu (Windows + Şerit uyarılarını birleştirir)."""

    changed = Signal()
    access_changed = Signal(str)

    def __init__(self, parent: Optional[QObject] = None, max_items: int = MAX_HISTORY_ITEMS) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._items: Dict[str, NotificationItem] = {}
        self._max_items: int = max(10, int(max_items))
        self._access_status: str = ACCESS_UNKNOWN
        self._missing_modules: Tuple[str, ...] = ()
        self._destroyed: bool = False
        try:
            self.destroyed.connect(self._on_destroyed)
        except Exception:
            pass

    def _on_destroyed(self, *_args: Any) -> None:
        self._destroyed = True

    def _safe_emit_changed(self) -> None:
        if self._destroyed or not _qt_is_valid(self):
            return
        try:
            self.changed.emit()
        except RuntimeError:
            self._destroyed = True

    def _safe_emit_access_changed(self, status: str) -> None:
        if self._destroyed or not _qt_is_valid(self):
            return
        try:
            self.access_changed.emit(status)
        except RuntimeError:
            self._destroyed = True

    @property
    def access_status(self) -> str:
        with self._lock:
            return self._access_status

    @property
    def missing_modules(self) -> Tuple[str, ...]:
        with self._lock:
            return self._missing_modules

    def set_access_status(
        self,
        status: str,
        missing_modules: Sequence[str] = (),
    ) -> None:
        clean_status = str(status or ACCESS_UNKNOWN)
        miss_t = tuple(str(m) for m in (missing_modules or ()))
        emit_sig = False
        with self._lock:
            if self._access_status != clean_status or self._missing_modules != miss_t:
                self._access_status = clean_status
                self._missing_modules = miss_t
                emit_sig = True
        if emit_sig:
            self._safe_emit_access_changed(clean_status)
            self._safe_emit_changed()

    def _trim_locked(self) -> None:
        if len(self._items) <= self._max_items:
            return
        ordered = sorted(self._items.values(), key=lambda it: it.timestamp, reverse=True)
        keep_ids = {it.id for it in ordered[: self._max_items]}
        self._items = {k: v for k, v in self._items.items() if k in keep_ids}

    def add_or_update(self, item: NotificationItem) -> None:
        with self._lock:
            existing = self._items.get(item.id)
            if existing is not None:
                # İçerik aynıysa mevcut okundu durumunu koru
                if (
                    existing.title == item.title
                    and existing.body == item.body
                    and abs(existing.timestamp - item.timestamp) < 1.0
                ):
                    item.read = existing.read
                if item.icon_pixmap is None and existing.icon_pixmap is not None:
                    item.icon_pixmap = existing.icon_pixmap
                if item.icon_bytes is None and existing.icon_bytes is not None:
                    item.icon_bytes = existing.icon_bytes
            self._items[item.id] = item
            self._trim_locked()
        self._safe_emit_changed()

    def replace_windows_notifications(self, items: Iterable[NotificationItem]) -> None:
        """Windows kaynaklı tüm bildirimleri taze listeyle senkronize eder; Şerit uyarılarını korur."""
        incoming = list(items)
        with self._lock:
            prev_win = {k: v for k, v in self._items.items() if v.source == "windows"}
            kept = {k: v for k, v in self._items.items() if v.source != "windows"}
            for it in incoming:
                old = prev_win.get(it.id)
                if old is not None:
                    it.read = old.read
                    if it.icon_pixmap is None and old.icon_pixmap is not None:
                        it.icon_pixmap = old.icon_pixmap
                    if it.icon_bytes is None and old.icon_bytes is not None:
                        it.icon_bytes = old.icon_bytes
                kept[it.id] = it
            self._items = kept
            self._trim_locked()
        self._safe_emit_changed()

    def apply_windows_diff(
        self,
        added: Iterable[NotificationItem] = (),
        removed_win_ids: Iterable[int] = (),
    ) -> bool:
        """Windows bildirim farkını (eklenenler / kaldırılan win_id'ler) atomik uygular.

        Yalnızca depo gerçekten değiştiyse `changed` sinyali yayar ve True döner.
        """
        added_list = list(added)
        removed_keys = [f"win:{int(wid)}" for wid in removed_win_ids]
        if not added_list and not removed_keys:
            return False

        mutated = False
        with self._lock:
            for key in removed_keys:
                if self._items.pop(key, None) is not None:
                    mutated = True

            for item in added_list:
                existing = self._items.get(item.id)
                if existing is not None:
                    if (
                        existing.title == item.title
                        and existing.body == item.body
                        and abs(existing.timestamp - item.timestamp) < 1.0
                    ):
                        item.read = existing.read
                    if item.icon_pixmap is None and existing.icon_pixmap is not None:
                        item.icon_pixmap = existing.icon_pixmap
                    if item.icon_bytes is None and existing.icon_bytes is not None:
                        item.icon_bytes = existing.icon_bytes
                self._items[item.id] = item
                mutated = True

            if mutated:
                self._trim_locked()

        if mutated:
            self._safe_emit_changed()
        return mutated

    def ingest_alert(self, alert: Any, *, timestamp: Optional[float] = None) -> Optional[NotificationItem]:
        """Şerit alerts.py Alert nesnesini Bildirim Merkezi'ne ekler."""
        if alert is None:
            return None
        if isinstance(alert, dict):
            aid = str(alert.get("id") or f"alert_{int(time.time() * 1000)}")
            title = str(alert.get("title") or "").strip()
            body = str(alert.get("body") or "").strip()
            accent = str(alert.get("accent") or ps.ACCENT.name())
            kind = str(alert.get("kind") or "general")
        else:
            aid = str(getattr(alert, "id", "") or f"alert_{int(time.time() * 1000)}")
            title = str(getattr(alert, "title", "") or "").strip()
            body = str(getattr(alert, "body", "") or "").strip()
            accent = str(getattr(alert, "accent", "") or ps.ACCENT.name())
            kind = str(getattr(alert, "kind", "") or "general")

        if not title and not body:
            return None

        item = NotificationItem(
            id=f"serit:{aid}",
            source="serit",
            app_id="serit",
            app_name="Şerit",
            title=title or "Şerit bildirimi",
            body=body,
            timestamp=time.time() if timestamp is None else float(timestamp),
            read=False,
            accent=accent,
            kind=kind,
            alert=alert,
        )
        self.add_or_update(item)
        return item

    def remove(self, item_id: str) -> Optional[NotificationItem]:
        with self._lock:
            removed = self._items.pop(str(item_id), None)
        if removed is not None:
            self._safe_emit_changed()
        return removed

    def remove_windows_id(self, win_id: int) -> Optional[NotificationItem]:
        return self.remove(f"win:{int(win_id)}")

    def clear_app(self, app_id: str) -> List[NotificationItem]:
        key = str(app_id or "").strip().lower()
        removed: List[NotificationItem] = []
        with self._lock:
            for k in list(self._items.keys()):
                if self._items[k].app_id == key:
                    removed.append(self._items.pop(k))
        if removed:
            self._safe_emit_changed()
        return removed

    def clear_all(self) -> List[NotificationItem]:
        with self._lock:
            removed = list(self._items.values())
            self._items.clear()
        if removed:
            self._safe_emit_changed()
        return removed

    def mark_all_read(self) -> int:
        changed_n = 0
        with self._lock:
            for it in self._items.values():
                if not it.read:
                    it.read = True
                    changed_n += 1
        if changed_n > 0:
            self._safe_emit_changed()
        return changed_n

    def mark_read(self, item_id: str) -> bool:
        with self._lock:
            it = self._items.get(str(item_id))
            if it is None or it.read:
                return False
            it.read = True
        self._safe_emit_changed()
        return True

    def items(self) -> List[NotificationItem]:
        with self._lock:
            vals = list(self._items.values())
        vals.sort(key=lambda it: it.timestamp, reverse=True)
        return vals

    def grouped_items(self) -> List[NotificationGroup]:
        """Bildirimleri uygulamaya göre gruplar; en yeni grubu ve en yeni bildirimi üste alır."""
        with self._lock:
            vals = list(self._items.values())
        if not vals:
            return []

        buckets: Dict[str, List[NotificationItem]] = {}
        for it in vals:
            buckets.setdefault(it.app_id, []).append(it)

        groups: List[NotificationGroup] = []
        for app_id, g_items in buckets.items():
            g_items.sort(key=lambda it: it.timestamp, reverse=True)
            head = g_items[0]
            icon_pm = next((it.icon_pixmap for it in g_items if it.icon_pixmap is not None), None)
            icon_b = next((it.icon_bytes for it in g_items if it.icon_bytes), None)
            aumid = next((it.aumid for it in g_items if it.aumid), "")
            exe = next((it.exe for it in g_items if it.exe), "")
            groups.append(
                NotificationGroup(
                    app_id=app_id,
                    app_name=head.app_name,
                    source=head.source,
                    items=g_items,
                    aumid=aumid,
                    exe=exe,
                    accent=head.accent,
                    icon_pixmap=icon_pm,
                    icon_bytes=icon_b,
                )
            )
        groups.sort(key=lambda g: g.latest_timestamp, reverse=True)
        return groups

    def total_count(self) -> int:
        with self._lock:
            return len(self._items)

    def unread_count(self) -> int:
        with self._lock:
            return sum(1 for it in self._items.values() if not it.read)

    def has_critical_unread(self) -> bool:
        with self._lock:
            return any((not it.read) and it.is_critical() for it in self._items.values())


# ==============================================================================
# 3. WINRT ARKA PLAN DİNLEYİCİSİ (Olay Tabanlı + Paketsiz Win32 Yoklama Yedeği)
# ==============================================================================


class WinRTNotificationListener:
    """Windows.UI.Notifications.Management.UserNotificationListener arka plan köprüsü.

    Kalıcı bir daemon asyncio iş parçacığında çalışır (power_net.py deseni):
      - Paketli ortamlarda WinRT `notification_changed` olayına abone olur ve yoklama YAPMAZ.
      - Paketsiz Win32 uygulamalarda `add_notification_changed` hata verirse erişim
        durumunu `ACCESS_ALLOWED` olarak korur ve düşük CPU'lu periyodik yoklama moduna
        geçer (panel açıkken veya okunmamış rozet varken ~5 sn, boşta ~15 sn).
    """

    def __init__(
        self,
        store: NotificationStore,
        *,
        winrt_loader: Optional[Callable[[], Tuple[Optional[Any], Optional[Any], List[str]]]] = None,
        poll_interval_active: float = POLL_INTERVAL_ACTIVE_S,
        poll_interval_idle: float = POLL_INTERVAL_IDLE_S,
    ) -> None:
        self._store = store
        self._custom_loader: bool = winrt_loader is not None
        self._winrt_loader = winrt_loader or _load_winrt_modules
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._listener: Optional[Any] = None
        self._mgmt_mod: Optional[Any] = None
        self._notif_mod: Optional[Any] = None
        self._event_token: Optional[Any] = None
        self._started: bool = False
        self._stopped: bool = False
        self._poll_interval_active: float = max(0.01, float(poll_interval_active))
        self._poll_interval_idle: float = max(self._poll_interval_active, float(poll_interval_idle))
        self._polling_mode: bool = False
        self._panel_open: bool = False
        self._known_win_ids: Set[int] = set()
        self._poll_task: Optional[asyncio.Task[Any]] = None
        self._poll_wake: Optional[asyncio.Event] = None
        self._poll_count: int = 0
        try:
            if hasattr(store, "destroyed"):
                self_ref = weakref.ref(self)

                def _stop_on_destroy(*_args: Any) -> None:
                    inst = self_ref()
                    if inst is not None:
                        inst.stop()

                store.destroyed.connect(_stop_on_destroy)
        except Exception:
            pass

    @property
    def is_running(self) -> bool:
        with self._lock:
            return bool(self._started and not self._stopped and self._thread is not None and self._thread.is_alive())

    @property
    def is_polling(self) -> bool:
        with self._lock:
            return bool(self._polling_mode)

    @property
    def poll_interval(self) -> float:
        return self._current_poll_interval()

    def _current_poll_interval(self) -> float:
        with self._lock:
            panel_open = self._panel_open
            active_s = self._poll_interval_active
            idle_s = self._poll_interval_idle
        if panel_open or self._store.unread_count() > 0:
            return active_s
        return idle_s

    def set_panel_open(self, is_open: bool) -> None:
        """Bildirim panelinin açık/kapalı durumunu bildirir (yoklama aralığını ayarlar)."""
        flag = bool(is_open)
        wake_needed = False
        with self._lock:
            prev = self._panel_open
            self._panel_open = flag
            loop = self._loop
            wake = self._poll_wake
            if flag and not prev and self._polling_mode and not self._stopped:
                wake_needed = True
        if wake_needed and loop is not None and not loop.is_closed() and wake is not None:
            try:
                loop.call_soon_threadsafe(wake.set)
            except Exception:
                pass

    def _run_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        try:
            loop.run_forever()
        except Exception as exc:
            _log_err("notif_winrt_loop", exc)
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            try:
                loop.close()
            except Exception:
                pass

    def start(self) -> bool:
        """Dinleyiciyi başlatır. WinRT modülü yoksa zarifçe 'unavailable' durumuna geçer."""
        if (
            not self._custom_loader
            and _is_under_test()
            and os.environ.get("SERIT_ALLOW_REAL_WINRT_NOTIF") != "1"
        ):
            return False

        with self._lock:
            if self._started and not self._stopped:
                return True

        mgmt, notif, missing = self._winrt_loader()
        listener_cls = getattr(mgmt, "UserNotificationListener", None) if mgmt is not None else None
        if mgmt is None or notif is None or listener_cls is None:
            self._store.set_access_status(
                ACCESS_UNAVAILABLE,
                missing_modules=missing or REQUIRED_WINRT_PACKAGES,
            )
            return False

        loop = asyncio.new_event_loop()
        thread = threading.Thread(
            target=self._run_loop,
            args=(loop,),
            name="serit-notif-winrt-loop",
            daemon=True,
        )
        with self._lock:
            self._mgmt_mod = mgmt
            self._notif_mod = notif
            self._loop = loop
            self._thread = thread
            self._started = True
            self._stopped = False
            self._polling_mode = False
            self._poll_task = None
            self._poll_wake = None
            self._known_win_ids.clear()

        thread.start()
        try:
            asyncio.run_coroutine_threadsafe(self._init_async(), loop)
        except Exception as exc:
            _log_err("notif_start", exc)
            return False
        return True

    def stop(self) -> None:
        """WinRT olay aboneliğini/yoklamasını durdurur ve arka plan döngüsünü temizce kapatır."""
        with self._lock:
            self._stopped = True
            self._started = False
            self._polling_mode = False
            listener = self._listener
            token = self._event_token
            loop = self._loop
            poll_task = self._poll_task
            wake = self._poll_wake
            self._listener = None
            self._event_token = None
            self._loop = None
            self._poll_task = None
            self._poll_wake = None
            self._known_win_ids.clear()

        if listener is not None and token is not None:
            try:
                if hasattr(listener, "remove_notification_changed"):
                    listener.remove_notification_changed(token)
            except Exception:
                pass

        if loop is not None and not loop.is_closed():
            def _shutdown_loop() -> None:
                if wake is not None:
                    try:
                        wake.set()
                    except Exception:
                        pass
                if poll_task is not None and not poll_task.done():
                    try:
                        poll_task.cancel()
                    except Exception:
                        pass
                loop.stop()

            try:
                loop.call_soon_threadsafe(_shutdown_loop)
            except Exception:
                pass

    def refresh_async(self) -> Optional[concurrent.futures.Future]:
        """Bildirim geçmişini arka plan döngüsünde tazeler (GUI thread'i bloklamaz)."""
        with self._lock:
            loop = self._loop
            started = self._started and not self._stopped
        if not started or loop is None or loop.is_closed():
            return None
        try:
            return asyncio.run_coroutine_threadsafe(self._refresh_history_async(), loop)
        except Exception as exc:
            _log_err("notif_refresh", exc)
            return None

    def _get_listener_instance(self, mgmt: Any) -> Any:
        cls = getattr(mgmt, "UserNotificationListener", None)
        if cls is None:
            return None
        cur = getattr(cls, "current", None)
        if cur is not None:
            return cur() if callable(cur) else cur
        getter = getattr(cls, "get_current", None)
        if callable(getter):
            return getter()
        return None

    def _is_access_allowed(self, status: Any, mgmt: Any) -> bool:
        enum_cls = getattr(mgmt, "UserNotificationListenerAccessStatus", None)
        allowed_val = getattr(enum_cls, "ALLOWED", None) if enum_cls is not None else None
        if allowed_val is not None and status == allowed_val:
            return True
        if isinstance(status, int) and status == 1:
            return True
        return str(status).upper().endswith("ALLOWED")

    def _is_access_denied(self, status: Any, mgmt: Any) -> bool:
        enum_cls = getattr(mgmt, "UserNotificationListenerAccessStatus", None)
        denied_val = getattr(enum_cls, "DENIED", None) if enum_cls is not None else None
        if denied_val is not None and status == denied_val:
            return True
        if isinstance(status, int) and status == 2:
            return True
        return str(status).upper().endswith("DENIED")

    def _toast_kind_value(self, notif_mod: Any) -> Any:
        kinds = getattr(notif_mod, "NotificationKinds", None)
        if kinds is not None:
            val = getattr(kinds, "TOAST", None)
            if val is not None:
                return val
        return 1

    async def _parse_user_notification(self, raw: Any) -> Optional[NotificationItem]:
        try:
            win_id = int(getattr(raw, "id", 0))
            app_info = getattr(raw, "app_info", None)
            aumid = str(
                getattr(app_info, "app_user_model_id", "")
                or getattr(app_info, "id", "")
                or ""
            ).strip()
            disp_info = getattr(app_info, "display_info", None) if app_info is not None else None
            raw_app_name = str(getattr(disp_info, "display_name", "") or "").strip() if disp_info is not None else ""
            app_name = _clean_app_name(raw_app_name, aumid=aumid)
            app_id = _normalize_app_id(aumid, app_name)

            title, body = _extract_winrt_text(raw, self._notif_mod)
            if not title and not body:
                return None

            ts = _extract_winrt_timestamp(getattr(raw, "creation_time", None))
            logo_bytes = await _read_logo_bytes_async(app_info)
            if logo_bytes is None:
                logo_bytes = _read_logo_bytes_sync(app_info)

            return NotificationItem(
                id=f"win:{win_id}",
                source="windows",
                app_id=app_id,
                app_name=app_name,
                title=title or app_name,
                body=body,
                timestamp=ts,
                read=False,
                win_id=win_id,
                aumid=aumid,
                icon_bytes=logo_bytes,
            )
        except Exception as exc:
            _log_err("notif_parse", exc)
            return None

    async def _init_async(self) -> None:
        with self._lock:
            mgmt = self._mgmt_mod
            notif = self._notif_mod
            stopped = self._stopped
        if stopped or mgmt is None or notif is None:
            return
        try:
            listener = self._get_listener_instance(mgmt)
            if listener is None:
                self._store.set_access_status(ACCESS_UNAVAILABLE, REQUIRED_WINRT_PACKAGES)
                return

            with self._lock:
                if self._stopped:
                    return
                self._listener = listener

            access = await listener.request_access_async()
            if self._is_access_denied(access, mgmt):
                self._store.set_access_status(ACCESS_DENIED)
                return
            if not self._is_access_allowed(access, mgmt):
                self._store.set_access_status(ACCESS_UNKNOWN)
                return

            self._store.set_access_status(ACCESS_ALLOWED)
            await self._refresh_history_async()

            with self._lock:
                if self._stopped:
                    return

            subscribed = False
            if hasattr(listener, "add_notification_changed"):
                try:
                    token = listener.add_notification_changed(self._on_winrt_event)
                    with self._lock:
                        self._event_token = token
                        self._polling_mode = False
                    subscribed = True
                except Exception as exc:
                    _log_err("notif_subscribe_fallback", exc)
                    subscribed = False

            if not subscribed:
                self._start_polling_task()
        except Exception as exc:
            _log_err("notif_init_async", exc)

    def _start_polling_task(self) -> None:
        """Olay aboneliği başarısız olduğunda düşük CPU'lu yoklama görevini başlatır."""
        with self._lock:
            if self._stopped or self._event_token is not None:
                return
            if self._poll_task is not None and not self._poll_task.done():
                self._polling_mode = True
                return
            self._polling_mode = True
            self._poll_task = asyncio.create_task(self._poll_loop_async())

    async def _poll_loop_async(self) -> None:
        wake = asyncio.Event()
        with self._lock:
            self._poll_wake = wake
        try:
            while True:
                with self._lock:
                    if self._stopped or not self._polling_mode:
                        break
                interval = self._current_poll_interval()
                wake.clear()
                try:
                    await asyncio.wait_for(wake.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    pass
                with self._lock:
                    if self._stopped or not self._polling_mode:
                        break
                await self._poll_once_async()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            _log_err("notif_poll_loop", exc)
        finally:
            with self._lock:
                if self._poll_wake is wake:
                    self._poll_wake = None
                self._poll_task = None

    async def _poll_once_async(self) -> None:
        """WinRT bildirim listesini okuyup kimliklere göre fark (eklenen/kaldırılan) uygular."""
        with self._lock:
            listener = self._listener
            notif = self._notif_mod
            stopped = self._stopped
            if stopped or listener is None or notif is None:
                return
            known_ids = set(self._known_win_ids)

        try:
            kind_val = self._toast_kind_value(notif)
            raw_list = await listener.get_notifications_async(kind_val)
            raw_by_id: Dict[int, Any] = {}
            for raw in (raw_list or ()):
                try:
                    wid = int(getattr(raw, "id", 0))
                except Exception:
                    continue
                raw_by_id[wid] = raw

            fetched_ids = set(raw_by_id.keys())
            added_ids = fetched_ids - known_ids
            removed_ids = known_ids - fetched_ids

            with self._lock:
                self._poll_count += 1
                if self._stopped:
                    return

            if not added_ids and not removed_ids:
                return

            new_items: List[NotificationItem] = []
            for wid in added_ids:
                item = await self._parse_user_notification(raw_by_id[wid])
                if item is not None:
                    new_items.append(item)

            with self._lock:
                if self._stopped:
                    return
                self._known_win_ids = (self._known_win_ids - removed_ids) | added_ids

            self._store.apply_windows_diff(added=new_items, removed_win_ids=removed_ids)
        except Exception as exc:
            _log_err("notif_poll", exc)

    async def _refresh_history_async(self) -> None:
        with self._lock:
            listener = self._listener
            notif = self._notif_mod
            mgmt = self._mgmt_mod
            stopped = self._stopped
        if stopped or listener is None or notif is None:
            return
        try:
            if self._store.access_status != ACCESS_ALLOWED and hasattr(listener, "request_access_async"):
                access = await listener.request_access_async()
                if self._is_access_denied(access, mgmt):
                    self._store.set_access_status(ACCESS_DENIED)
                    return
                if not self._is_access_allowed(access, mgmt):
                    self._store.set_access_status(ACCESS_UNKNOWN)
                    return
                self._store.set_access_status(ACCESS_ALLOWED)

            kind_val = self._toast_kind_value(notif)
            raw_list = await listener.get_notifications_async(kind_val)
            parsed: List[NotificationItem] = []
            fetched_ids: Set[int] = set()
            for raw in (raw_list or ()):
                try:
                    fetched_ids.add(int(getattr(raw, "id", 0)))
                except Exception:
                    pass
                item = await self._parse_user_notification(raw)
                if item is not None:
                    parsed.append(item)
            with self._lock:
                if self._stopped:
                    return
                self._known_win_ids = fetched_ids
            self._store.replace_windows_notifications(parsed)
        except Exception as exc:
            _log_err("notif_fetch_history", exc)

    def _on_winrt_event(self, _sender: Any, args: Any) -> None:
        """WinRT notification_changed callback'i — iş yükünü arka plan döngüsüne aktarır."""
        with self._lock:
            loop = self._loop
            stopped = self._stopped
        if stopped or loop is None or loop.is_closed():
            return
        try:
            change_kind = getattr(args, "change_kind", None)
            nid = getattr(args, "user_notification_id", None)
            asyncio.run_coroutine_threadsafe(
                self._handle_change_async(change_kind, nid),
                loop,
            )
        except Exception as exc:
            _log_err("notif_event_dispatch", exc)

    async def _handle_change_async(self, change_kind: Any, nid: Any) -> None:
        with self._lock:
            listener = self._listener
            notif = self._notif_mod
            stopped = self._stopped
        if stopped or listener is None or nid is None:
            return

        kind_cls = getattr(notif, "UserNotificationChangedKind", None) if notif is not None else None
        removed_val = getattr(kind_cls, "REMOVED", None) if kind_cls is not None else None
        is_removed = (
            (removed_val is not None and change_kind == removed_val)
            or (isinstance(change_kind, int) and change_kind == 1)
            or str(change_kind).upper().endswith("REMOVED")
        )

        try:
            nid_int = int(nid)
        except Exception:
            return

        if is_removed:
            with self._lock:
                self._known_win_ids.discard(nid_int)
            self._store.remove_windows_id(nid_int)
            return

        # ADDED: tekil bildirimi oku, olmazsa geçmişi yenile
        try:
            raw = None
            if hasattr(listener, "get_notification"):
                raw = listener.get_notification(nid_int)
            if raw is not None:
                item = await self._parse_user_notification(raw)
                if item is not None:
                    with self._lock:
                        self._known_win_ids.add(nid_int)
                    self._store.add_or_update(item)
                    return
            await self._refresh_history_async()
        except Exception as exc:
            _log_err("notif_handle_added", exc)

    def dismiss_windows_notification(self, win_id: int) -> None:
        """Tek bir Windows bildirimini arka planda temizler."""
        wid = int(win_id)
        with self._lock:
            loop = self._loop
            listener = self._listener
            stopped = self._stopped
        if stopped or loop is None or loop.is_closed() or listener is None:
            return

        def _dismiss() -> None:
            self._remove_one_safe(listener, wid)
            with self._lock:
                self._known_win_ids.discard(wid)

        try:
            loop.call_soon_threadsafe(_dismiss)
        except Exception:
            pass

    @staticmethod
    def _remove_one_safe(listener: Any, win_id: int) -> None:
        try:
            if hasattr(listener, "remove_notification"):
                listener.remove_notification(int(win_id))
        except Exception as exc:
            _log_err("notif_remove_winrt", exc)

    def clear_windows_notifications(self, win_ids: Iterable[int]) -> None:
        """Belirli Windows bildirim kimliklerini arka planda temizler."""
        ids = [int(i) for i in win_ids if i is not None]
        if not ids:
            return
        with self._lock:
            loop = self._loop
            listener = self._listener
            stopped = self._stopped
        if stopped or loop is None or loop.is_closed() or listener is None:
            return

        def _batch() -> None:
            for wid in ids:
                self._remove_one_safe(listener, wid)
            with self._lock:
                self._known_win_ids.difference_update(ids)

        try:
            loop.call_soon_threadsafe(_batch)
        except Exception:
            pass

    def clear_all_windows_notifications(self) -> None:
        """Tüm Windows bildirimlerini arka planda temizler."""
        with self._lock:
            loop = self._loop
            listener = self._listener
            stopped = self._stopped
        if stopped or loop is None or loop.is_closed() or listener is None:
            return

        def _clear_all() -> None:
            try:
                if hasattr(listener, "clear_notifications"):
                    listener.clear_notifications()
            except Exception as exc:
                _log_err("notif_clear_all_winrt", exc)
            with self._lock:
                self._known_win_ids.clear()

        try:
            loop.call_soon_threadsafe(_clear_all)
        except Exception:
            pass


# ==============================================================================
# 4. AYAR SAYFASI VE UYGULAMA ÖNE GETİRME / AÇMA
# ==============================================================================


def open_notification_settings(opener: Optional[Callable[[str], Any]] = None) -> bool:
    """Windows Bildirim Gizlilik ayarlarını (ms-settings:privacy-notifications) açar.

    Test ortamında özel `opener` verilmedikçe gerçek ayar penceresi açmaz (güvenlik).
    """
    if opener is not None:
        try:
            opener(PRIVACY_NOTIFICATIONS_URI)
            return True
        except Exception as exc:
            _log_err("notif_open_settings", exc)
            return False

    if _is_under_test() and os.environ.get("SERIT_ALLOW_REAL_NOTIF_SETTINGS") != "1":
        raise RuntimeError(
            f"Test sırasında gerçek Windows Ayarları açılamaz: {PRIVACY_NOTIFICATIONS_URI}"
        )

    try:
        os.startfile(PRIVACY_NOTIFICATIONS_URI)  # type: ignore[attr-defined]
        return True
    except Exception as exc:
        _log_err("notif_open_settings", exc)
        return False


def _match_window_for_notification(
    item: NotificationItem,
    windows: Sequence[Dict[str, Any]],
) -> Optional[int]:
    """Bildirim öğesine uyan açık pencerenin HWND'sini bulur."""
    app_name_low = (item.app_name or "").strip().lower()
    aumid_low = (item.aumid or "").strip().lower()
    exe_low = (item.exe or "").strip().lower()
    exe_stem = Path(exe_low).stem if exe_low else ""
    aumid_pkg = aumid_low.split("!")[0].split("_")[0] if aumid_low else ""
    aumid_short = aumid_pkg.split(".")[-1] if aumid_pkg else ""

    best_hwnd: Optional[int] = None
    best_score = 0

    for w in windows:
        if not isinstance(w, dict):
            continue
        hwnd = int(w.get("hwnd") or 0)
        if not hwnd:
            continue
        w_exe = str(w.get("exe") or "").strip().lower()
        w_stem = Path(w_exe).stem if w_exe else ""
        w_title = str(w.get("title") or "").strip().lower()
        w_name = str(w.get("name") or "").strip().lower()

        score = 0
        if exe_low and w_exe and exe_low == w_exe:
            score = 100
        elif exe_stem and w_stem and exe_stem == w_stem:
            score = 85
        elif aumid_short and w_stem and (aumid_short == w_stem or aumid_short in w_stem):
            score = 75
        elif app_name_low and (app_name_low == w_stem or app_name_low == w_name):
            score = 70
        elif app_name_low and len(app_name_low) >= 3 and (app_name_low in w_title or app_name_low in w_stem):
            score = 50
        elif aumid_short and len(aumid_short) >= 3 and aumid_short in w_title:
            score = 45

        if score > best_score:
            best_score = score
            best_hwnd = hwnd

    return best_hwnd if best_score > 0 else None


def activate_notification_app(
    item: NotificationItem,
    *,
    windows_provider: Optional[Callable[[], Sequence[Dict[str, Any]]]] = None,
    activator: Optional[Callable[[int], Any]] = None,
    launcher: Optional[Callable[[str], Any]] = None,
) -> bool:
    """Bildirimin ait olduğu uygulamayı öne getirir veya kapalıysa açar."""
    if item is None or item.source == "serit":
        return False

    under_test = _is_under_test()

    # 1. Açık pencereyi bul ve öne getir
    wins: Sequence[Dict[str, Any]] = ()
    if windows_provider is not None:
        try:
            wins = windows_provider() or ()
        except Exception:
            wins = ()
    elif not under_test and winapi is not None and hasattr(winapi, "list_windows"):
        try:
            wins = winapi.list_windows() or ()
        except Exception:
            wins = ()

    hwnd = _match_window_for_notification(item, wins)
    if hwnd:
        if activator is not None:
            activator(hwnd)
            return True
        if under_test:
            return False
        if winapi is not None and hasattr(winapi, "activate_window"):
            winapi.activate_window(hwnd)
            return True
        return False

    # 2. Açık pencere yoksa AUMID (UWP/Store) veya exe ile başlat
    target: Optional[str] = None
    if item.aumid and "!" in item.aumid:
        target = f"shell:AppsFolder\\{item.aumid}"
    elif item.exe and os.path.exists(item.exe):
        target = item.exe

    if target:
        if launcher is not None:
            launcher(target)
            return True
        if under_test:
            return False
        try:
            os.startfile(target)  # type: ignore[attr-defined]
            return True
        except Exception as exc:
            _log_err("notif_launch_app", exc)
            return False

    return False


# ==============================================================================
# 5. DOCK ZİL DÜĞMESİ + OKUNMAMIŞ ROZETİ ÇİZİMİ
# ==============================================================================


def draw_notification_bell_button(
    p: QPainter,
    rect: QRectF,
    unread_count: int = 0,
    *,
    hover: bool = False,
    active: bool = False,
    has_critical: bool = False,
    denied: bool = False,
    press_scale: float = 1.0,
) -> None:
    """Şerit üzerinde bildirim zili düğmesi ve okunmamış sayısı rozetini çizer."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    c = rect.center()
    if abs(press_scale - 1.0) > 0.001:
        p.translate(c)
        p.scale(press_scale, press_scale)
        p.translate(-c)

    # Kapsül zemin (Hızlı Ayarlar kapsülüyle uyumlu 36 px ritim)
    btn_h = min(36.0, rect.height())
    btn_w = min(NOTIF_BTN_W, rect.width())
    box = QRectF(c.x() - btn_w / 2.0, c.y() - btn_h / 2.0, btn_w, btn_h)
    rad = min(10.0, btn_h / 2.0)

    acc = theme.color("ACCENT_PRIMARY") if theme is not None and hasattr(theme, "color") else ps.ACCENT
    if active:
        bg = QColor(acc.red(), acc.green(), acc.blue(), 0x33)
        border = QColor(acc.red(), acc.green(), acc.blue(), 0x80)
    elif hover:
        bg = QColor(255, 255, 255, 0x1A)
        border = QColor(255, 255, 255, 0x26)
    else:
        bg = QColor(255, 255, 255, 0x0F)
        border = QColor(255, 255, 255, 0x17)

    p.setPen(QPen(border, 1.0))
    p.setBrush(bg)
    p.drawPath(ps.rounded(box.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, rad - 0.5)))

    icon_col = ps.TEXT if (active or hover or unread_count > 0) else QColor(230, 234, 242, 200)
    ui_icons.draw_bell(p, c, 7.6, icon_col, slashed=bool(denied and unread_count <= 0))

    # Okunmamış sayısı rozeti (Spec 3.4 & 4.2: min 9.5 px Bold, 14 px yükseklik)
    cnt = max(0, int(unread_count or 0))
    if cnt > 0:
        label = "99+" if cnt > 99 else str(cnt)
        f_badge = ps.font(9.5, QFont.Weight.Bold, tabular=True)
        fm = QFontMetricsF(f_badge)
        badge_h = 14.0
        badge_w = max(14.0, fm.horizontalAdvance(label) + 7.0)
        bx = box.right() - badge_w + 2.0
        by = box.top() - 2.0
        b_rect = QRectF(bx, by, badge_w, badge_h)

        badge_bg = ps.DANGER if has_critical else ps.ACCENT
        p.setPen(QPen(QColor(0x12, 0x14, 0x1A, 235), 1.4))
        p.setBrush(badge_bg)
        p.drawPath(ps.rounded(b_rect, badge_h / 2.0))

        p.setFont(f_badge)
        p.setPen(ps.TEXT)
        p.drawText(b_rect, Qt.AlignmentFlag.AlignCenter, label)

    p.restore()


# ==============================================================================
# 6. BİLDİRİM MERKEZİ PANELİ (panel_style PopoverBase)
# ==============================================================================


class NotificationPanel(ps.PopoverBase):
    """Şerit Bildirim Merkezi açılır paneli (panel_style ortak görsel dili)."""

    WIDTH: int = int(ps.WIDTH.get("notifications", ps.PANEL_W))
    RADIUS: float = float(ps.R_PANEL)
    MAX_PANEL_H: int = 540
    MIN_PANEL_H: int = 210
    GROUP_HDR_H: float = 34.0
    ITEM_PAD_Y: float = 9.0
    ICON_SZ: float = 20.0

    item_activated = Signal(object)       # NotificationItem
    grant_access_requested = Signal()
    refresh_requested = Signal()

    def __init__(
        self,
        store: Optional[NotificationStore] = None,
        listener: Optional[WinRTNotificationListener] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(
            parent,
            activate_on_show=True,
            outside_click_close=False,
            recently_closed_ms=250.0,
        )
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        self._store: NotificationStore = store if store is not None else NotificationStore(self)
        self._listener: Optional[WinRTNotificationListener] = listener

        self._store.changed.connect(self._on_store_changed)
        self._store.access_changed.connect(lambda _s: self._on_store_changed())

        # Önbellek / kaydırma / etkileşim durumu
        self._scroll_y: float = 0.0
        self._max_scroll_y: float = 0.0
        self._viewport_rect: QRectF = QRectF()
        self._icon_cache: Dict[str, QPixmap] = {}

        # Hit-test dikdörtgenleri (her çizimde güncellenir)
        self._close_rect: QRectF = QRectF()
        self._footer_btn_rect: Optional[QRectF] = None
        self._footer_btn_action: Optional[str] = None
        self._grant_btn_rect: Optional[QRectF] = None
        self._group_clear_rects: List[Tuple[QRectF, str]] = []       # (rect, app_id)
        self._item_close_rects: List[Tuple[QRectF, NotificationItem]] = []
        self._item_row_rects: List[Tuple[QRectF, NotificationItem]] = []

        # Hover durumu
        self._hover_close: bool = False
        self._hover_footer_btn: bool = False
        self._hover_grant_btn: bool = False
        self._hover_clear_app: Optional[str] = None
        self._hover_item_close_id: Optional[str] = None
        self._hover_item_id: Optional[str] = None

        # Testlerde sabit zaman gösterebilmek için
        self._now_override: Optional[float] = None

        # Yazı tipleri (panel_style)
        self._f_app = ps.font(12.5, QFont.Weight.DemiBold)
        self._f_item_title = ps.font(12.5, QFont.Weight.DemiBold)
        self._f_item_body = ps.font(11.5, QFont.Weight.Normal)
        self._f_time = ps.font(10.5, QFont.Weight.Normal, tabular=True)
        self._f_btn = ps.font(11.0, QFont.Weight.Medium)
        self._f_primary_btn = ps.font(12.0, QFont.Weight.DemiBold)

        self.resize(self.WIDTH, self.compute_height())

    @property
    def store(self) -> NotificationStore:
        return self._store

    def _now_ts(self) -> float:
        return time.time() if self._now_override is None else float(self._now_override)

    def _target_pos(self) -> QPoint:
        return ps.compute_anchor_pos(
            self._anchor_global,
            self.width(),
            self.height(),
            fallback=QPoint(int(self.x()), int(self.y())),
        )

    def _on_store_changed(self) -> None:
        self._relayout_in_place()

    def _relayout_in_place(self) -> None:
        new_h = self.compute_height()
        if self.height() != new_h or self.width() != self.WIDTH:
            self.resize(self.WIDTH, new_h)
            if self._anchor_global is not None and self.isVisible():
                self.move(self._target_pos())
        self.update()

    def show_for(
        self,
        anchor_global: Optional[QRectF] = None,
        *,
        mark_read: bool = True,
        switch_from_x: Optional[int] = None,
    ) -> None:
        self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
        self._scroll_y = 0.0
        if mark_read:
            self._store.mark_all_read()
        if self._listener is not None and hasattr(self._listener, "set_panel_open"):
            self._listener.set_panel_open(True)
        new_h = self.compute_height()
        self.resize(self.WIDTH, new_h)

        if winapi is not None and hasattr(winapi, "set_round_region"):
            try:
                dpr = 1.0
                if self._anchor_global is not None:
                    scr = QGuiApplication.screenAt(self._anchor_global.center().toPoint()) or QGuiApplication.primaryScreen()
                    if scr is not None:
                        dpr = float(scr.devicePixelRatio())
                winapi.set_round_region(int(self.winId()), self.width(), self.height(), int(self.RADIUS), dpr)
            except Exception:
                pass

        self._animate_in(switch_from_x)

    def _on_closed(self) -> None:
        if self._listener is not None and hasattr(self._listener, "set_panel_open"):
            self._listener.set_panel_open(False)

    def hideEvent(self, event: Any) -> None:
        if self._listener is not None and hasattr(self._listener, "set_panel_open"):
            self._listener.set_panel_open(False)
        super().hideEvent(event)

    # ------------------------------------------------------------ metin sarma & ölçü
    def _wrap_text(self, text: str, fm: QFontMetricsF, max_w: float, max_lines: int = 2) -> List[str]:
        clean = " ".join(str(text or "").split())
        if not clean:
            return []
        w_lim = max(24.0, float(max_w))
        lines: List[str] = []
        cur = ""
        for word in clean.split(" "):
            trial = word if not cur else f"{cur} {word}"
            if not cur or fm.horizontalAdvance(trial) <= w_lim:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        if len(lines) <= max_lines:
            return lines
        tail = " ".join(lines[max_lines - 1 :])
        out = lines[: max_lines - 1]
        out.append(fm.elidedText(tail, Qt.TextElideMode.ElideRight, w_lim))
        return out

    def _item_height(self, item: NotificationItem, content_w: float) -> float:
        fm_t = QFontMetricsF(self._f_item_title)
        fm_b = QFontMetricsF(self._f_item_body)
        text_w = max(40.0, content_w - 28.0)  # sağdaki tekil kapatma '✕' için yer
        body_lines = self._wrap_text(item.body, fm_b, text_w, max_lines=2)
        h = self.ITEM_PAD_Y + fm_t.height()
        if body_lines:
            h += 3.0 + len(body_lines) * fm_b.height()
        h += self.ITEM_PAD_Y
        return math.ceil(h)

    def _permission_banner_height(self) -> float:
        return 120.0

    def _empty_state_height(self) -> float:
        if self._store.access_status == ACCESS_UNAVAILABLE:
            return 154.0
        return 128.0

    def _content_width(self) -> float:
        return float(self.WIDTH) - 2.0 * ps.PAD

    def _measure_scroll_content_height(self, groups: Sequence[NotificationGroup]) -> float:
        cw = self._content_width()
        total = 0.0
        if self._store.access_status == ACCESS_DENIED:
            total += self._permission_banner_height()
            if groups:
                total += ps.GAP

        if not groups:
            if self._store.access_status != ACCESS_DENIED:
                total += self._empty_state_height()
            return total

        inner_w = cw - 2.0 * ps.CARD_PAD
        for idx, grp in enumerate(groups):
            g_h = ps.CARD_PAD + self.GROUP_HDR_H
            for item in grp.items:
                g_h += self._item_height(item, inner_w)
            g_h += ps.CARD_PAD - 4.0
            total += g_h
            if idx < len(groups) - 1:
                total += ps.CARD_GAP
        return total

    def compute_height(self) -> int:
        groups = self._store.grouped_items()
        content_h = self._measure_scroll_content_height(groups)
        chrome_h = ps.PAD + ps.HEADER_H + ps.GAP + ps.GAP + ps.FOOTER_H + ps.PAD
        desired = int(math.ceil(chrome_h + content_h))
        return max(self.MIN_PANEL_H, min(self.MAX_PANEL_H, desired))

    # ------------------------------------------------------------ ikon çözümleme
    def _resolve_group_icon(self, grp: NotificationGroup) -> Optional[QPixmap]:
        if grp.icon_pixmap is not None and not grp.icon_pixmap.isNull():
            return grp.icon_pixmap
        if grp.app_id in self._icon_cache:
            pm = self._icon_cache[grp.app_id]
            return pm if not pm.isNull() else None

        pm: Optional[QPixmap] = None
        if grp.icon_bytes:
            tmp = QPixmap()
            if tmp.loadFromData(grp.icon_bytes):
                pm = tmp
        elif grp.exe and winapi is not None and hasattr(winapi, "app_icon"):
            try:
                tmp = winapi.app_icon(grp.exe, 32)
                if tmp is not None and not tmp.isNull():
                    pm = tmp
            except Exception:
                pm = None
        if pm is not None and not pm.isNull():
            self._icon_cache[grp.app_id] = pm
            return pm
        return None

    def _group_accent(self, grp: NotificationGroup) -> QColor:
        if grp.source == "serit":
            raw = (grp.accent or "").strip().upper()
            if raw in ("#FF6E6E", "#FF453A"):
                return QColor(ps.DANGER)
            if raw in ("#FFC45C", "#FF9F0A"):
                return QColor(ps.WARN)
            if raw in ("#78DC96", "#30D158"):
                return QColor(ps.OK)
            return QColor(ps.CLAUDE)
        # Uygulama adına göre tutarlı, sade palet seçimi
        palette = (ps.ACCENT, ps.OK, ps.CLAUDE, ps.CODING, ps.WARN)
        h = sum(ord(ch) for ch in (grp.app_id or "app")) % len(palette)
        return QColor(palette[h])

    def _draw_group_icon(self, p: QPainter, rect: QRectF, grp: NotificationGroup) -> None:
        pm = self._resolve_group_icon(grp)
        if pm is not None:
            p.save()
            p.setClipPath(ps.rounded(rect, 5.0))
            p.drawPixmap(rect.toRect(), pm)
            p.restore()
            return

        acc = self._group_accent(grp)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(acc.red(), acc.green(), acc.blue(), 46))
        p.drawPath(ps.rounded(rect, 5.5))
        if grp.source == "serit":
            ui_icons.draw_bell(p, rect.center(), 5.8, acc)
        else:
            initial = (grp.app_name or "?").strip()[:1].upper()
            p.setFont(ps.font(11.0, QFont.Weight.Bold))
            p.setPen(acc)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, initial)
        p.restore()

    # ------------------------------------------------------------ eylemler
    def _dismiss_item(self, item: NotificationItem) -> None:
        self._store.remove(item.id)
        if item.source == "windows" and item.win_id is not None and self._listener is not None:
            self._listener.dismiss_windows_notification(item.win_id)

    def _clear_app(self, app_id: str) -> None:
        removed = self._store.clear_app(app_id)
        if self._listener is not None:
            win_ids = [it.win_id for it in removed if it.source == "windows" and it.win_id is not None]
            if win_ids:
                self._listener.clear_windows_notifications(win_ids)

    def _clear_all(self) -> None:
        removed = self._store.clear_all()
        if self._listener is not None:
            if any(it.source == "windows" for it in removed):
                self._listener.clear_all_windows_notifications()

    # ------------------------------------------------------------ çizim
    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._paint_panel(p, QRectF(0.0, 0.0, float(self.width()), float(self.height())))
        finally:
            p.end()

    def _paint_panel(self, p: QPainter, rect: QRectF) -> None:
        ps.draw_panel_shell(p, rect)

        self._group_clear_rects = []
        self._item_close_rects = []
        self._item_row_rects = []
        self._grant_btn_rect = None
        self._footer_btn_rect = None
        self._footer_btn_action = None

        groups = self._store.grouped_items()
        total = self._store.total_count()
        unread = self._store.unread_count()
        status = self._store.access_status

        # 1. Başlık (32 px)
        hdr_rect = QRectF(ps.PAD, ps.PAD, rect.width() - 2.0 * ps.PAD, ps.HEADER_H)
        chip_dot: Optional[QColor] = None
        if status == ACCESS_DENIED:
            chip_txt = "İzin gerekli"
            chip_dot = ps.WARN
        elif unread > 0:
            chip_txt = f"{unread} okunmamış"
            chip_dot = ps.DANGER if self._store.has_critical_unread() else ps.ACCENT
        elif total > 0:
            chip_txt = f"{total} bildirim"
        else:
            chip_txt = "Temiz"

        def _hdr_bell(qp: QPainter, r: QRectF) -> None:
            qp.setPen(Qt.PenStyle.NoPen)
            qp.setBrush(QColor(ps.ACCENT.red(), ps.ACCENT.green(), ps.ACCENT.blue(), 38))
            qp.drawPath(ps.rounded(r, ps.R_ICON_BOX))
            ui_icons.draw_bell(qp, r.center(), 6.2, ps.ACCENT, slashed=(status == ACCESS_DENIED))

        hdr_hits = ps.draw_header(
            p,
            hdr_rect,
            "Bildirimler",
            icon=_hdr_bell,
            chip=chip_txt,
            chip_dot=chip_dot,
            close_hover=self._hover_close,
        )
        self._close_rect = QRectF(hdr_hits["close"]) if hdr_hits.get("close") is not None else QRectF()

        # 2. Kaydırılabilir içerik alanı
        vp_top = hdr_rect.bottom() + ps.GAP
        footer_top = rect.height() - ps.PAD - ps.FOOTER_H
        vp_h = max(40.0, footer_top - ps.GAP - vp_top)
        vp = QRectF(ps.PAD, vp_top, rect.width() - 2.0 * ps.PAD, vp_h)
        self._viewport_rect = vp

        content_h = self._measure_scroll_content_height(groups)
        self._max_scroll_y = max(0.0, content_h - vp.height())
        self._scroll_y = max(0.0, min(self._scroll_y, self._max_scroll_y))
        card_w = vp.width() - (8.0 if self._max_scroll_y > 1.0 else 0.0)

        p.save()
        p.setClipRect(vp)
        cur_y = vp.top() - self._scroll_y

        # 2a. İzin yok kartı
        if status == ACCESS_DENIED:
            banner_r = QRectF(vp.left(), cur_y, card_w, self._permission_banner_height())
            self._paint_permission_banner(p, banner_r, vp)
            cur_y = banner_r.bottom() + ps.GAP

        # 2b. Boş durum veya gruplu liste
        if not groups:
            if status != ACCESS_DENIED:
                empty_r = QRectF(vp.left(), cur_y, card_w, self._empty_state_height())
                self._paint_empty_state(p, empty_r)
        else:
            for idx, grp in enumerate(groups):
                g_h = self._paint_group_card(p, vp.left(), cur_y, card_w, grp, vp)
                cur_y += g_h + (ps.CARD_GAP if idx < len(groups) - 1 else 0.0)

        # Kaydırma çubuğu (gerekliyse)
        if self._max_scroll_y > 1.0 and content_h > 0.0:
            thumb_h = max(24.0, vp.height() * (vp.height() / content_h))
            thumb_y = vp.top() + (self._scroll_y / self._max_scroll_y) * (vp.height() - thumb_h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 68))
            p.drawPath(ps.rounded(QRectF(vp.right() - 3.0, thumb_y, 3.0, thumb_h), 1.5))

        p.restore()

        # 3. Alt çubuk (32 px)
        footer_rect = QRectF(ps.PAD, footer_top, rect.width() - 2.0 * ps.PAD, ps.FOOTER_H)
        if status == ACCESS_ALLOWED:
            src_txt = "Windows · Şerit"
        elif status == ACCESS_DENIED:
            src_txt = "Windows izni kapalı · Şerit"
        elif status == ACCESS_UNAVAILABLE:
            src_txt = "Şerit uyarıları · WinRT modülü eksik"
        else:
            src_txt = "Windows · Şerit"

        if total > 0:
            btn_txt = "Tümünü temizle"
            self._footer_btn_action = "clear_all"
        elif status == ACCESS_ALLOWED:
            btn_txt = "Yenile"
            self._footer_btn_action = "refresh"
        else:
            btn_txt = None
            self._footer_btn_action = None

        self._footer_btn_rect = ps.draw_footer(
            p,
            footer_rect,
            src_txt,
            button_text=btn_txt,
            button_hover=self._hover_footer_btn,
        )

    def _paint_permission_banner(self, p: QPainter, rect: QRectF, clip_vp: QRectF) -> None:
        ps.draw_tile(p, rect)
        inner = rect.adjusted(ps.CARD_PAD, ps.CARD_PAD, -ps.CARD_PAD, -ps.CARD_PAD)

        # Sol uyarı rozeti
        icon_r = QRectF(inner.left(), inner.top() + 1.0, 26.0, 26.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ps.WARN.red(), ps.WARN.green(), ps.WARN.blue(), 44))
        p.drawPath(ps.rounded(icon_r, 7.0))
        ui_icons.draw_bell(p, icon_r.center(), 6.8, ps.WARN, slashed=True)

        tx = icon_r.right() + 10.0
        tw = max(40.0, inner.right() - tx)
        p.setFont(self._f_item_title)
        p.setPen(ps.TEXT)
        p.drawText(
            QRectF(tx, inner.top(), tw, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Windows bildirim erişimi kapalı",
        )

        p.setFont(self._f_item_body)
        p.setPen(ps.TEXT_MUTED)
        fm_b = QFontMetricsF(self._f_item_body)
        desc_lines = self._wrap_text(
            "Windows bildirim geçmişini görmek için Ayarlar'dan erişim izni verin.",
            fm_b,
            tw,
            max_lines=2,
        )
        ly = inner.top() + 19.0
        for line in desc_lines:
            p.drawText(QRectF(tx, ly, tw, fm_b.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
            ly += fm_b.height()

        # "Bildirim erişimi ver" birincil düğmesi
        btn_h = 28.0
        btn_r = QRectF(inner.left(), inner.bottom() - btn_h, inner.width(), btn_h)
        bg = ps.ACCENT.lighter(108) if self._hover_grant_btn else ps.ACCENT
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawPath(ps.rounded(btn_r, ps.R_BUTTON))

        p.setFont(self._f_primary_btn)
        p.setPen(QColor(0x0D, 0x0F, 0x13))
        p.drawText(btn_r, Qt.AlignmentFlag.AlignCenter, "Bildirim erişimi ver")

        clipped_btn = btn_r.intersected(clip_vp)
        if clipped_btn.isValid() and clipped_btn.height() > 1.0:
            self._grant_btn_rect = clipped_btn

    def _paint_empty_state(self, p: QPainter, rect: QRectF) -> None:
        ps.draw_tile(p, rect)
        inner = rect.adjusted(ps.CARD_PAD, ps.CARD_PAD, -ps.CARD_PAD, -ps.CARD_PAD)
        cx = inner.center().x()

        icon_box = QRectF(cx - 18.0, inner.top() + 6.0, 36.0, 36.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 14))
        p.drawPath(ps.rounded(icon_box, 10.0))
        ui_icons.draw_bell(p, icon_box.center(), 8.5, ps.TEXT_MUTED)

        p.setFont(self._f_app)
        p.setPen(ps.TEXT_BODY)
        p.drawText(
            QRectF(inner.left(), icon_box.bottom() + 8.0, inner.width(), 18.0),
            Qt.AlignmentFlag.AlignCenter,
            "Bildirim yok",
        )

        sub_txt = "Yeni Windows ve Şerit bildirimleri burada görünür."
        p.setFont(self._f_item_body)
        p.setPen(ps.TEXT_MUTED)
        fm_sub = QFontMetricsF(self._f_item_body)
        sub_lines = self._wrap_text(sub_txt, fm_sub, inner.width() - 8.0, max_lines=2)
        sy = icon_box.bottom() + 27.0
        for line in sub_lines:
            p.drawText(
                QRectF(inner.left(), sy, inner.width(), fm_sub.height()),
                Qt.AlignmentFlag.AlignCenter,
                line,
            )
            sy += fm_sub.height()

        if self._store.access_status == ACCESS_UNAVAILABLE:
            miss = ", ".join(self._store.missing_modules or REQUIRED_WINRT_PACKAGES)
            p.setFont(self._f_time)
            p.setPen(ps.WARN)
            p.drawText(
                QRectF(inner.left(), sy + 4.0, inner.width(), 18.0),
                Qt.AlignmentFlag.AlignCenter,
                f"Windows dinleyici kapalı ({miss} eksik)",
            )

    def _paint_group_card(
        self,
        p: QPainter,
        x: float,
        y: float,
        w: float,
        grp: NotificationGroup,
        clip_vp: QRectF,
    ) -> float:
        inner_w = w - 2.0 * ps.CARD_PAD
        item_heights = [self._item_height(it, inner_w) for it in grp.items]
        card_h = ps.CARD_PAD + self.GROUP_HDR_H + sum(item_heights) + ps.CARD_PAD - 4.0
        card_r = QRectF(x, y, w, card_h)

        # Görünürlük kontrolü (sadece görünürse boya)
        if card_r.bottom() < clip_vp.top() - 2.0 or card_r.top() > clip_vp.bottom() + 2.0:
            return card_h

        ps.draw_tile(p, card_r)
        ix = card_r.left() + ps.CARD_PAD
        iy = card_r.top() + ps.CARD_PAD

        # Grup başlığı: [İkon] [Uygulama adı] [N]   [Temizle]
        hdr_r = QRectF(ix, iy, inner_w, self.GROUP_HDR_H - 6.0)
        icon_r = QRectF(hdr_r.left(), hdr_r.center().y() - self.ICON_SZ / 2.0, self.ICON_SZ, self.ICON_SZ)
        self._draw_group_icon(p, icon_r, grp)

        # Sağda "Temizle" düğmesi
        fm_btn = QFontMetricsF(self._f_btn)
        clr_lbl = "Temizle"
        clr_w = fm_btn.horizontalAdvance(clr_lbl) + 14.0
        clr_h = 22.0
        clr_r = QRectF(hdr_r.right() - clr_w, hdr_r.center().y() - clr_h / 2.0, clr_w, clr_h)
        clr_hov = self._hover_clear_app == grp.app_id
        p.setPen(QPen(ps.BUTTON_BORDER if not clr_hov else QColor(255, 255, 255, 48), 1.0))
        p.setBrush(ps.BUTTON_HOVER if clr_hov else ps.BUTTON_BG)
        p.drawPath(ps.rounded(clr_r.adjusted(0.5, 0.5, -0.5, -0.5), 6.0))
        p.setFont(self._f_btn)
        p.setPen(ps.TEXT if clr_hov else ps.TEXT_BTN)
        p.drawText(clr_r, Qt.AlignmentFlag.AlignCenter, clr_lbl)

        clipped_clr = clr_r.intersected(clip_vp)
        if clipped_clr.isValid() and clipped_clr.height() > 1.0:
            self._group_clear_rects.append((clipped_clr, grp.app_id))

        # Uygulama adı + adet rozeti
        name_x = icon_r.right() + 8.0
        count_txt = str(len(grp.items)) if len(grp.items) > 1 else ""
        fm_app = QFontMetricsF(self._f_app)
        count_space = 26.0 if count_txt else 0.0
        max_name_w = max(24.0, clr_r.left() - 8.0 - name_x - count_space)
        elided_app = fm_app.elidedText(grp.app_name, Qt.TextElideMode.ElideRight, max_name_w)
        p.setFont(self._f_app)
        p.setPen(ps.TEXT)
        p.drawText(
            QRectF(name_x, hdr_r.top(), max_name_w, hdr_r.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_app,
        )

        if count_txt:
            actual_w = min(max_name_w, fm_app.horizontalAdvance(elided_app))
            pill_r = QRectF(name_x + actual_w + 6.0, hdr_r.center().y() - 8.0, 20.0, 16.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawPath(ps.rounded(pill_r, 8.0))
            p.setFont(ps.font(10.0, QFont.Weight.DemiBold, tabular=True))
            p.setPen(ps.TEXT_CHIP)
            p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, count_txt)

        # Bildirim satırları
        ry = iy + self.GROUP_HDR_H
        now_ts = self._now_ts()
        fm_t = QFontMetricsF(self._f_item_title)
        fm_b = QFontMetricsF(self._f_item_body)
        fm_tm = QFontMetricsF(self._f_time)

        for idx, (item, ih) in enumerate(zip(grp.items, item_heights)):
            # Üst ayırıcı çizgi
            p.setPen(QPen(ps.FOOTER_LINE, 1.0))
            p.drawLine(QPointF(ix, ry + 0.5), QPointF(ix + inner_w, ry + 0.5))

            row_r = QRectF(ix - 4.0, ry + 1.0, inner_w + 8.0, ih - 2.0)
            row_hov = self._hover_item_id == item.id
            close_hov = self._hover_item_close_id == item.id

            if row_hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 16))
                p.drawPath(ps.rounded(row_r, 8.0))

            # Tekil kapatma '✕' düğmesi (sağ üst)
            cls_sz = 20.0
            cls_r = QRectF(ix + inner_w - cls_sz, ry + self.ITEM_PAD_Y - 1.0, cls_sz, cls_sz)
            if close_hov or row_hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ps.BUTTON_HOVER if close_hov else QColor(255, 255, 255, 12))
                p.drawPath(ps.rounded(cls_r, 5.0))
            ui_icons.draw_close(
                p,
                cls_r.center(),
                3.2,
                ps.TEXT if close_hov else (ps.TEXT_BTN if row_hov else ps.TEXT_CLOSE),
                width=1.25,
            )

            # Zaman etiketi (✕'in solunda)
            t_str = format_relative_time(item.timestamp, now=now_ts)
            t_w = fm_tm.horizontalAdvance(t_str)
            t_r = QRectF(cls_r.left() - 6.0 - t_w, ry + self.ITEM_PAD_Y, t_w, fm_t.height())
            p.setFont(self._f_time)
            p.setPen(ps.TEXT_META)
            p.drawText(t_r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, t_str)

            # Okunmamış noktası + başlık
            title_x = ix
            if not item.read:
                dot_col = ps.DANGER if item.is_critical() else ps.ACCENT
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(dot_col)
                p.drawEllipse(QPointF(title_x + 3.0, ry + self.ITEM_PAD_Y + fm_t.height() / 2.0), 2.8, 2.8)
                title_x += 10.0

            title_w = max(24.0, t_r.left() - 8.0 - title_x)
            p.setFont(self._f_item_title)
            p.setPen(ps.TEXT)
            p.drawText(
                QRectF(title_x, ry + self.ITEM_PAD_Y, title_w, fm_t.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm_t.elidedText(item.title, Qt.TextElideMode.ElideRight, title_w),
            )

            # Gövde metni (en fazla 2 satır)
            body_w = max(40.0, inner_w - 28.0)
            body_lines = self._wrap_text(item.body, fm_b, body_w, max_lines=2)
            if body_lines:
                p.setFont(self._f_item_body)
                p.setPen(ps.TEXT_BODY)
                by = ry + self.ITEM_PAD_Y + fm_t.height() + 3.0
                for line in body_lines:
                    p.drawText(
                        QRectF(ix, by, body_w, fm_b.height()),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        line,
                    )
                    by += fm_b.height()

            clipped_cls = cls_r.intersected(clip_vp)
            if clipped_cls.isValid() and clipped_cls.height() > 1.0:
                self._item_close_rects.append((clipped_cls, item))
            clipped_row = row_r.intersected(clip_vp)
            if clipped_row.isValid() and clipped_row.height() > 1.0:
                self._item_row_rects.append((clipped_row, item))

            ry += ih

        return card_h

    # ------------------------------------------------------------ fare & klavye olayları
    def _update_hover(self, pos: QPointF) -> None:
        h_close = self._close_rect.contains(pos)
        h_footer = bool(self._footer_btn_rect is not None and self._footer_btn_rect.contains(pos))
        h_grant = bool(self._grant_btn_rect is not None and self._grant_btn_rect.contains(pos))
        h_clr_app: Optional[str] = None
        h_item_cls: Optional[str] = None
        h_item: Optional[str] = None

        for r, aid in self._group_clear_rects:
            if r.contains(pos):
                h_clr_app = aid
                break
        if h_clr_app is None:
            for r, it in self._item_close_rects:
                if r.contains(pos):
                    h_item_cls = it.id
                    h_item = it.id
                    break
        if h_clr_app is None and h_item_cls is None:
            for r, it in self._item_row_rects:
                if r.contains(pos):
                    h_item = it.id
                    break

        changed = (
            h_close != self._hover_close
            or h_footer != self._hover_footer_btn
            or h_grant != self._hover_grant_btn
            or h_clr_app != self._hover_clear_app
            or h_item_cls != self._hover_item_close_id
            or h_item != self._hover_item_id
        )
        self._hover_close = h_close
        self._hover_footer_btn = h_footer
        self._hover_grant_btn = h_grant
        self._hover_clear_app = h_clr_app
        self._hover_item_close_id = h_item_cls
        self._hover_item_id = h_item

        interactive = bool(h_close or h_footer or h_grant or h_clr_app or h_item_cls or h_item)
        self._set_hand_cursor(interactive)
        if changed:
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._update_hover(event.position())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover_close = False
        self._hover_footer_btn = False
        self._hover_grant_btn = False
        self._hover_clear_app = None
        self._hover_item_close_id = None
        self._hover_item_id = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()

        if self._close_rect.contains(pos):
            self.hide_animated()
            return

        if self._grant_btn_rect is not None and self._grant_btn_rect.contains(pos):
            self.grant_access_requested.emit()
            return

        if self._footer_btn_rect is not None and self._footer_btn_rect.contains(pos):
            if self._footer_btn_action == "clear_all":
                self._clear_all()
            elif self._footer_btn_action == "refresh":
                if self._listener is not None:
                    self._listener.refresh_async()
                self.refresh_requested.emit()
            return

        for r, aid in self._group_clear_rects:
            if r.contains(pos):
                self._clear_app(aid)
                return

        for r, it in self._item_close_rects:
            if r.contains(pos):
                self._dismiss_item(it)
                return

        for r, it in self._item_row_rects:
            if r.contains(pos):
                self._store.mark_read(it.id)
                self.item_activated.emit(it)
                self.hide_animated()
                return

        super().mousePressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._max_scroll_y <= 0.0:
            super().wheelEvent(event)
            return
        dy = event.angleDelta().y()
        if dy != 0:
            step = -float(dy) / 120.0 * 38.0
            new_y = max(0.0, min(self._max_scroll_y, self._scroll_y + step))
            if abs(new_y - self._scroll_y) > 0.1:
                self._scroll_y = new_y
                self.update()
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            event.accept()
            return
        super().keyPressEvent(event)

    def render_to_image(self, dpr: float = 2.0) -> QImage:
        """Paneli yüksek DPI offscreen QImage olarak üretir."""
        w = self.WIDTH
        h = self.compute_height()
        if self.width() != w or self.height() != h:
            self.resize(w, h)
        img = QImage(
            max(1, int(round(w * dpr))),
            max(1, int(round(h * dpr))),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._paint_panel(p, QRectF(0.0, 0.0, float(w), float(h)))
        finally:
            p.end()
        return img
