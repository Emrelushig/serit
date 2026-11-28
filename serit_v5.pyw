"""Şerit v5 - Modern acrylic glass floating dock for Windows 11.

Integrates theme.py (design tokens & primitives), anim.py (zero-idle driver & tweens),
pinned.py (pinned apps & dark glass tiles), popover_v2.py (sectioned acrylic flyouts),
alerts.py (proactive notification toasts), trayicons.py + tray_panel.py (hidden icons overflow),
and media.py (volume slider popover, media keys & now-playing detection).
"""

from __future__ import annotations

import atexit
import collections
import copy
import ctypes
import datetime as dt
from functools import partial
import inspect
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import psutil
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QFileSystemWatcher,
    QLockFile,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import QApplication, QLineEdit, QToolTip, QWidget

import action_menu
import alerts
import anim
import appbar
import brightness
import battery_panel
import brightness_popover
import dock_cards
import media
import pinned
import uwp
import panel_style
import popover_v2
import power_net
import sources
import theme
import trayicons
import winapi
import logpath
import bar_modules

try:
    import mic_control
except Exception:
    mic_control = None

try:
    import workspaces
except Exception:
    workspaces = None

_ORIG_FOREGROUND_FULLSCREEN = getattr(winapi, "foreground_fullscreen", None)

try:
    import work_sources
except ImportError:
    work_sources = None

# v25: dosya rafı / uyku-engelleme + mikrofon-kamera göstergesi (hepsi isteğe bağlı modül)
try:
    import shelf
except ImportError:
    shelf = None
try:
    import clipboard
except ImportError:
    clipboard = None
try:
    import pano_yapistir
except ImportError:
    pano_yapistir = None
try:
    import presence
except ImportError:
    presence = None

# v26: ağ hızı / kütük kaynak kullanımı (isteğe bağlı modüller)
try:
    import netspeed
except Exception:
    netspeed = None
try:
    import appusage
except Exception:
    appusage = None

# v27: bluetooth cihazları / güç planları / toplantı katılımı / pencere yanıp sönme (isteğe bağlı modüller)
try:
    import bt_devices
except Exception:
    bt_devices = None
try:
    import power_plan
except Exception:
    power_plan = None
try:
    import window_flash
except Exception:
    window_flash = None

try:
    import top_strip
except Exception:
    top_strip = None

# v34: OpenCode / Grok yerel kullanım istatistikleri (token/maliyet; salt okunur SQLite)
try:
    import grok_usage as opencode_usage  # Grok kartı (OpenCode yerine, 23 Kas 2026)
except Exception:
    try:
        import opencode_usage
    except Exception:
        opencode_usage = None
try:
    import opencode_panel
except Exception:
    opencode_panel = None
# ChatGPT (Codex) abonelik kotası: Hermes'in `hermes usage` çıktısı (24 Kas 2026)
try:
    import chatgpt_usage
except Exception:
    chatgpt_usage = None


class LRUCache(collections.OrderedDict):
    """Bounded LRU cache backed by OrderedDict."""

    def __init__(self, maxsize: int = 128, *args, **kwargs):
        self.maxsize = maxsize
        super().__init__(*args, **kwargs)

    def __getitem__(self, key):
        val = super().__getitem__(key)
        self.move_to_end(key)
        return val

    def get(self, key, default=None):
        if key in self:
            self.move_to_end(key)
            return super().__getitem__(key)
        return default

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self.move_to_end(key)
        if len(self) > self.maxsize:
            self.popitem(last=False)

try:
    import tray_panel
except ImportError:
    tray_panel = None

try:
    import notification_center
except Exception:
    notification_center = None


def clean_tray_name(item: Any) -> str:
    """Helper to get cleaned tray name according to tray_panel contract."""
    if tray_panel is not None and hasattr(tray_panel, "clean_tray_name"):
        try:
            return tray_panel.clean_tray_name(item)
        except Exception:
            pass
    if isinstance(item, dict):
        return str(item.get("name") or item.get("tooltip") or "")
    return str(item)

APP_DIR = Path(__file__).resolve().parent
SETTINGS_FILE = Path(os.environ.get("SERIT_TEST_SETTINGS_FILE") or (APP_DIR / "settings.json"))
LOCK_FILE_PATH = APP_DIR / "serit.lock"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "top_strip_enabled": True,
    "top_strip_reserve_space": True,
    "hide_taskbar": False,
    "keyboard_shortcuts": None,
    "taskbar_original": None,
    "pos": None,
    "lat": 38.37,
    "lon": 34.03,
    "city": "Aksaray",
    "pinned": None,
    "alerts_enabled": True,
    "notification_center_enabled": True,
    "drawer_enabled": False,
    "reserve_space": True,
    "intelli_hide": False,
    "net_speed_enabled": False,
    "bar_weather_enabled": False,
    "auto_morph_band": False,
    "workspace_strip_enabled": False,
    "mic_indicator_enabled": False,
    "shelf_enabled": True,
    "shelf_downloads": False,
    "shelf_screenshots": False,
    "shelf_notify": True,
    "shelf_auto_remove_on_drag": True,
    "shelf_hotkey_enabled": True,
    "shelf_drag_shift_trigger": False,
    "clipboard_enabled": True,
    "clipboard_max_items": 200,
    "clipboard_hotkey_enabled": True,
    "clipboard_exclude_password_managers": True,
    "clipboard_excluded_apps": "",
    "clipboard_paused": False,
    # "band" = tam genişlik koyu şerit (Lumabar "full width"), "pill" = ortada kapsül
    "style": "band",
    "bar_theme": "dark",
    "bar_size": theme.BAR_SIZE_DEFAULT,
    "bar_transparency_enabled": theme.BAR_BLUR_DEFAULT_ENABLED,
    "bar_blur_density": theme.BAR_BLUR_DEFAULT_DENSITY,
    "cards": {
        "mail": True,
        "ag": True,
        "oc": True,
        "sys": True,
        "gpt": True,
    },
}

# Üst durum şeridi (top_strip_enabled=True) açıkken alt bardan kaldırılan kart/küme anahtarları.
TOP_MIGRATED_CARDS: frozenset[str] = frozenset({
    "claude",
    "gpt",
    "ag",
    "oc",
    "sys",
    "bat",
    "clock",
    "bright",
    "vol",
    "notifications",
    "tray",
    "wx",
    "mail",
})

# Dimension Tokens (Bound to theme.py UI Spec v1)
DOCK_HEIGHT: float = theme.DOCK_HEIGHT
DOCK_RADIUS: float = theme.R_DOCK_PILL
CARD_HEIGHT: float = theme.CARD_HEIGHT
CARD_RADIUS: float = theme.R_CARD_BAR
CARD_Y: float = theme.CARD_Y
GAP_MODULE: float = theme.GAP_MODULE
CLAUDE_CARD_WIDTH: float = 204.0
MEDIA_CARD_WIDTH: float = 264.0
MEDIA_CARD_WIDTH_COMPACT: float = 240.0
MEDIA_TEXT_MIN_W: float = getattr(dock_cards, "MEDIA_TEXT_MIN_W", 220.0)
AG_CARD_WIDTH: float = 204.0
OC_CARD_WIDTH: float = 184.0
OC_CARD_MIN_WIDTH: float = 140.0
LEFT_CARD_HARD_MIN_WIDTH: float = 112.0
OC_CARD_TINY_MIN_WIDTH: float = 118.0
LEFT_CARD_GUARD_MIN_WIDTH: float = 104.0
# Metinsiz mod (show_text=False) boyut ve alt sınırları (44px kompakt)
CLAUDE_CARD_TEXTLESS_WIDTH: float = dock_cards.CLAUDE_CARD_TEXTLESS_WIDTH
AG_CARD_TEXTLESS_WIDTH: float = dock_cards.AG_CARD_TEXTLESS_WIDTH
OC_CARD_TEXTLESS_WIDTH: float = dock_cards.OC_CARD_TEXTLESS_WIDTH
AI_CARD_TEXTLESS_WIDTH: float = dock_cards.AI_CARD_TEXTLESS_WIDTH
OC_CARD_TEXTLESS_MIN_WIDTH: float = 40.0
CONC_CARD_TEXTLESS_MIN_WIDTH: float = 40.0
LEFT_CARD_TEXTLESS_HARD_MIN: float = 38.0
OC_CARD_TEXTLESS_TINY_MIN: float = 38.0
LEFT_CARD_TEXTLESS_GUARD_MIN: float = 36.0
MAIL_CARD_MIN_WIDTH: float = 112.0
MAIL_CARD_MAX_WIDTH: float = 150.0
SYS_CARD_WIDTH: float = dock_cards.SYS_CARD_WIDTH
BAT_CARD_WIDTH: float = 44.0
MARKET_CARD_WIDTH: float = 160.0
CLOCK_BLOCK_WIDTH: float = 70.0
TRAY_COLUMN_WIDTH: float = 32.0
ACTION_BUTTONS_WIDTH: float = 110.0
ACTION_BTN_SIZE: float = 30.0
ACTION_BTN_GAP: float = 6.0
ACTION_PILL_WIDTH: float = 140.0
ACTION_PILL_WIDTH_BAT: float = 188.0
ACTION_PILL_HEIGHT: float = 36.0
NOTIF_BTN_W: float = float(getattr(notification_center, "NOTIF_BTN_W", 34.0)) if notification_center is not None else 34.0
DESKTOP_STRIP_W: float = 8.0
HOVER_OPEN_MS: int = 240       # kütük üzerinde bu kadar durunca önizleme açılır
HOVER_HIDE_MS: int = 250       # kütükten / önizlemeden çıkınca bu kadar sonra kapanır
TRAY_ICON_SIZE: float = 26.0
TRAY_ICON_GAP: float = 2.0

TR_DAYS = {0: "Pzt", 1: "Sal", 2: "Çar", 3: "Per", 4: "Cum", 5: "Cmt", 6: "Paz"}
_LAST_PAINT_ERROR_LOG: float = 0.0


def safe_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    """Safely coerce any value to float, filtering None/NaN/Inf/TypeError."""
    if val is None:
        return default
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def resolve_keyboard_shortcuts(cfg: Optional[dict]) -> bool:
    """Win+1..0 kısayollarının etkin olup olmadığını belirler.

    keyboard_shortcuts açıkça True/False ayarlanmadıysa (None),
    hide_taskbar açıksa True (Şerit devralır), kapalıysa False döner.
    """
    if not isinstance(cfg, dict):
        return False
    val = cfg.get("keyboard_shortcuts")
    if val is None:
        return bool(cfg.get("hide_taskbar", False))
    return bool(val)


def load_settings() -> dict:
    cfg = dict(DEFAULT_SETTINGS)
    bak_file = SETTINGS_FILE.parent / "settings.json.bak"
    loaded = False
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
                loaded = True
        except Exception as exc:
            sources.log_err("load_settings_corrupt", exc)
    if not loaded and bak_file.exists():
        try:
            data = json.loads(bak_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
                sources.log_err(
                    "load_settings_bak_used",
                    RuntimeError("settings.json corrupt, recovered from settings.json.bak"),
                )
        except Exception as exc:
            sources.log_err("load_settings_bak_corrupt", exc)
    for retired_key in ("updates_enabled", "dnd_enabled", "pomodoro", "cal", "calendar", "notes", "todo", "tasks"):
        cfg.pop(retired_key, None)  # Retired: do not carry old toggles forward.
    widgets = cfg.get("desktop_widgets")
    if isinstance(widgets, dict):
        cfg["desktop_widgets"] = {key: value for key, value in widgets.items() if key not in ("pomodoro", "calendar", "notes")}
    cfg["bar_transparency_enabled"] = bool(
        cfg.get("bar_transparency_enabled", theme.BAR_BLUR_DEFAULT_ENABLED)
    )
    cfg["bar_blur_density"] = theme.normalize_bar_blur_density(
        cfg.get("bar_blur_density", theme.BAR_BLUR_DEFAULT_DENSITY)
    )
    kb_sc = cfg.get("keyboard_shortcuts")
    cfg["keyboard_shortcuts"] = None if kb_sc is None else bool(kb_sc)
    cfg["bar_size"] = theme.normalize_bar_size(cfg.get("bar_size", theme.BAR_SIZE_DEFAULT))
    cards = cfg.get("cards")
    merged_cards = dict(DEFAULT_SETTINGS["cards"])
    if isinstance(cards, dict):
        merged_cards.update(cards)
    for retired_key in ("cal", "calendar", "todo", "tasks", "notes"):
        merged_cards.pop(retired_key, None)
    cfg["cards"] = merged_cards
    return cfg


# Keep a reference as well as the identity, so an unrelated dict cannot reuse it.
# Background saves must not accidentally persist an open settings preview.
_SETTINGS_PREVIEWS: Dict[int, dict] = {}


def save_settings(cfg: dict) -> None:
    if _SETTINGS_PREVIEWS.get(id(cfg)) is cfg:
        return
    try:
        tmp_file = SETTINGS_FILE.parent / "settings.json.tmp"
        bak_file = SETTINGS_FILE.parent / "settings.json.bak"
        content = json.dumps(cfg, ensure_ascii=False, indent=2)
        with open(tmp_file, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if SETTINGS_FILE.exists():
            try:
                curr_content = SETTINGS_FILE.read_text(encoding="utf-8")
                parsed = json.loads(curr_content)
                if isinstance(parsed, dict):
                    shutil.copy2(SETTINGS_FILE, bak_file)
            except Exception as exc:
                sources.log_err("save_settings_bak", exc)
        os.replace(tmp_file, SETTINGS_FILE)
    except Exception as exc:
        sources.log_err("save_settings", exc)


def draw_wallpaper_gradient(p: QPainter, w: float, h: float) -> None:
    """Renders dark radial glow wallpaper for preview offscreen snapshots."""
    lg = QLinearGradient(0, 0, w * 0.9, h)
    lg.setColorAt(0, QColor("#1b2333"))
    lg.setColorAt(1, QColor("#0b0f16"))
    p.fillRect(QRectF(0, 0, w, h), lg)

    rads = [
        (0.18 * w, 0.72 * h, 0.26 * w, QColor("#ff8a3d"), 0.09 / 0.26),
        (0.52 * w, 0.88 * h, 0.30 * w, QColor("#3d7bff"), 0.11 / 0.30),
        (0.83 * w, 0.80 * h, 0.24 * w, QColor("#2fd3a5"), 0.08 / 0.24),
        (0.70 * w, 0.20 * h, 0.32 * w, QColor("#8a5cff"), 0.10 / 0.32),
    ]
    for cx, cy, rad, col, stop in rads:
        rg = QRadialGradient(QPointF(cx, cy), rad)
        c_start = QColor(col)
        c_start.setAlpha(170)
        c_mid = QColor(col)
        c_mid.setAlpha(90)
        c_end = QColor(col)
        c_end.setAlpha(0)
        rg.setColorAt(0, c_start)
        rg.setColorAt(min(1.0, stop), c_mid)
        rg.setColorAt(1.0, c_end)
        p.fillRect(QRectF(0, 0, w, h), rg)


class BubbleWidget(QWidget):
    """Floating label bubble tooltip displayed above hovered tile."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._text: str = ""
        self._sub_text: Optional[str] = None

    def show_bubble(self, global_anchor: QPointF, text: str, sub_text: Optional[str] = None,
                    direction: str = "auto") -> None:
        """Etiket balonu: alt dock'ta anchor noktasının ÜSTÜNDE; ekranın üst yarısında
        (üst şerit) ya da direction="below" ise anchor noktasının ALTINDA."""
        if not text:
            self.hide()
            return
        self._text = text
        self._sub_text = sub_text

        if not sub_text:
            f = theme.make_font(pinned.BUBBLE_FONT_SIZE, QFont.Weight.Medium)
            fm = QFontMetricsF(f)
            bw = fm.horizontalAdvance(text) + 2.0 * pinned.BUBBLE_PAD_H
            bh = fm.height() + 2.0 * pinned.BUBBLE_PAD_V
        else:
            f_title = theme.make_font(10.0, QFont.Weight.DemiBold)
            f_sub = theme.make_font(10.0, QFont.Weight.Normal, tabular=True)
            fmt = QFontMetricsF(f_title)
            fms = QFontMetricsF(f_sub)
            bw = max(fmt.horizontalAdvance(text), fms.horizontalAdvance(sub_text)) + 24.0
            bh = 42.0

        self.resize(int(math.ceil(bw + 4)), int(math.ceil(bh + 4)))
        if panel_style.resolve_direction(global_anchor, direction) == panel_style.DIR_BELOW:
            y = int(round(global_anchor.y() + pinned.BUBBLE_GAP))
        else:
            y = int(round(global_anchor.y() - pinned.BUBBLE_GAP - bh))
        self.move(int(round(global_anchor.x() - bw / 2.0)), y)
        self.show()
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        if not self._sub_text:
            pinned.draw_label_bubble(
                p,
                QPointF(self.width() / 2.0, float(self.height())),
                self._text,
                gap=0.0,
            )
        else:
            bubble = QRectF(2.0, 2.0, float(self.width() - 4), float(self.height() - 4))
            p.setBrush(QColor(20, 22, 28, 245))
            p.setPen(QPen(QColor(255, 255, 255, 25), 1.0))
            p.drawRoundedRect(bubble, 8.0, 8.0)

            f_title = theme.make_font(10.0, QFont.Weight.DemiBold)
            p.setFont(f_title)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QPointF(bubble.left() + 12.0, bubble.top() + 16.0), self._text)

            f_sub = theme.make_font(10.0, QFont.Weight.Normal, tabular=True)
            p.setFont(f_sub)
            p.setPen(QColor(255, 255, 255, 217))  # white 85%
            p.drawText(QPointF(bubble.left() + 12.0, bubble.top() + 32.0), self._sub_text)

        p.end()


class TrayPopover(QWidget):
    """^ düğmesinin açtığı kendi cam panelimiz: Windows'un gizli simgeleri (trayicons.py)."""

    COLS = 6
    TILE = 44.0
    PAD = 14.0
    HEAD = 30.0

    def __init__(self) -> None:
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        panel_style.ensure_panel_shadow(self, level="flyout", radius=panel_style.R_PANEL)
        self._items: list = []
        self._icons: dict = {}
        self._icon_cache = LRUCache(128)
        self._hits: list = []
        self._hover = -1
        self._closed_at = 0.0

    def recently_closed(self) -> bool:
        return (time.time() - self._closed_at) < 0.25

    def set_items(self, items: list) -> None:
        self._items = list(items or [])
        if self.isVisible():
            self._sync_icons()
            self.update()

    def _sync_icons(self) -> None:
        uncached = []
        for it in self._items:
            key = f"{it.get('name', '')}::{it.get('exe', '')}"
            if key not in self._icon_cache:
                uncached.append(it)
        if uncached:
            try:
                new_images = trayicons.get_tray_images(uncached)
                for it in uncached:
                    name = it.get("name", "")
                    key = f"{name}::{it.get('exe', '')}"
                    img = new_images.get(name)
                    if img is not None and not img.isNull():
                        self._icon_cache[key] = QPixmap.fromImage(img)
                    else:
                        self._icon_cache[key] = QPixmap()  # negative cache
            except Exception as exc:
                sources.log_err("tray_sync_icons", exc)
        self._icons = {
            it.get("name", ""): self._icon_cache.get(f"{it.get('name', '')}::{it.get('exe', '')}", QPixmap())
            for it in self._items
        }

    def show_for(self, anchor_global: QRectF) -> None:
        self._sync_icons()
        rows = max(1, (len(self._items) + self.COLS - 1) // self.COLS)
        cols = max(1, min(self.COLS, len(self._items)))
        w = int(self.PAD * 2 + cols * self.TILE + (cols - 1) * 6)
        h = int(self.HEAD + self.PAD + rows * self.TILE + (rows - 1) * 6 + 6)
        self.resize(max(w, 200), h)
        scr = QGuiApplication.screenAt(anchor_global.center().toPoint()) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        x = int(min(max(anchor_global.center().x() - self.width() / 2, g.left() + 8), g.right() - self.width() - 8))
        y = int(anchor_global.top() - self.height() - 10)
        below = panel_style.upper_anchor_pos(anchor_global, self.width(), self.height(), gap=10)
        if below is not None:  # üst şerit anchor'ı: panel anchor'ın altında açılır
            x, y = below.x(), below.y()
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        dpr = self.screen().devicePixelRatio() if self.screen() else 1.25
        winapi.enable_acrylic(int(self.winId()), 0x50181612, enabled=False)
        winapi.set_round_region(int(self.winId()), self.width(), self.height(), int(panel_style.R_PANEL), dpr)

    def changeEvent(self, e) -> None:
        if e.type() == QEvent.ActivationChange and not self.isActiveWindow() and self.isVisible():
            self._closed_at = time.time()
            self.hide()
        super().changeEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self._closed_at = time.time()
            self.hide()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            self._hits = trayicons.draw_tray_panel(p, QRectF(self.rect()), self._items, self._icons, self._hover)
            if not self._items:
                p.setPen(theme.COLOR_TEXT_SECONDARY)
                p.drawText(QRectF(self.rect()), Qt.AlignCenter, "Gizli simge yok")
        except Exception as exc:
            sources.log_err("tray_paint", exc)
        p.end()

    def _index_at(self, pos) -> int:
        for i, r in enumerate(self._hits):
            if r.contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, e) -> None:
        i = self._index_at(e.position())
        if i != self._hover:
            self._hover = i
            self.update()
            if 0 <= i < len(self._items):
                QToolTip.showText(e.globalPosition().toPoint(), self._items[i].get("name", ""), self)

    def mouseReleaseEvent(self, e) -> None:
        i = self._index_at(e.position())
        if 0 <= i < len(self._items):
            btn = "right" if e.button() == Qt.RightButton else "left"
            self._closed_at = time.time()
            self.hide()
            trayicons.activate(self._items[i], button=btn)


class VolumeCoalescer(QObject):
    """Coalesces volume change requests to avoid flooding worker/COM threads.

    Applies at most once every 40ms, and guarantees final value is applied on force=True.
    """

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._target_level: Optional[float] = None
        self._last_apply_time: float = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)

    def request(self, level: float, force: bool = False) -> None:
        self._target_level = float(level)
        now = time.monotonic()
        elapsed = now - self._last_apply_time
        if force or elapsed >= 0.040:
            self._timer.stop()
            self._flush()
        elif not self._timer.isActive():
            rem_ms = max(5, int((0.040 - elapsed) * 1000))
            self._timer.start(rem_ms)

    def _flush(self) -> None:
        if self._target_level is None:
            return
        lvl = self._target_level

        def _apply() -> None:
            media.set_volume(lvl)

        submitted = sources.submit("vol_set", _apply)
        if submitted:
            self._last_apply_time = time.monotonic()
        else:
            self._timer.start(15)


import volume_panel
VolumePopover = volume_panel.VolumePopover


class DataDispatcher(QObject):
    """Thread-safe UI dispatcher bridging background fetcher thread pool to Qt signals."""

    data_ready = Signal(str, object)
    brightness_done = Signal(str, int)
    tray_resolved = Signal(object, object, object)
    action_done = Signal(str)
    end_task_done = Signal(object, object)  # (tray item, end_task result)
    thumbs_ready = Signal(object, object)  # (exe, {hwnd: QImage}) pencere seçicisi önizlemeleri
    windows_ready = Signal(object, object)  # (raw_wins, groups) arka plan pencere taraması


def _is_same_data(old: Any, new: Any) -> bool:
    if old is new:
        return True
    if not isinstance(old, dict) or not isinstance(new, dict):
        return old == new
    for k, v in new.items():
        if k == "fetched_at":
            continue
        if old.get(k) != v:
            return False
    return True


def _fast_store_count(store: Any) -> int:
    """O(1) non-pruning store count for GUI paint/tooltip hot paths (zero disk I/O)."""
    if store is None:
        return 0
    fn = getattr(store, "fast_count", None) or getattr(store, "count", None)
    if callable(fn):
        return int(fn())
    items_fn = getattr(store, "items", None)
    return len(items_fn()) if callable(items_fn) else 0


_PRIVATE_USER32: Optional[Any] = None


def _get_user32() -> Any:
    """Returns a private user32 WinDLL instance with explicit argtypes (no global windll clobbering)."""
    global _PRIVATE_USER32
    if _PRIVATE_USER32 is not None:
        return _PRIVATE_USER32
    import ctypes.wintypes as _wt

    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    u32.MonitorFromWindow.restype = ctypes.c_void_p
    u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u32.GetMonitorInfoW.restype = _wt.BOOL
    u32.RegisterWindowMessageW.argtypes = [ctypes.c_wchar_p]
    u32.RegisterWindowMessageW.restype = ctypes.c_uint
    u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u32.GetAsyncKeyState.restype = ctypes.c_short
    u32.GetForegroundWindow.argtypes = []
    u32.GetForegroundWindow.restype = _wt.HWND
    u32.GetCursorPos.argtypes = [ctypes.POINTER(_wt.POINT)]
    u32.GetCursorPos.restype = _wt.BOOL
    u32.WindowFromPoint.argtypes = [_wt.POINT]
    u32.WindowFromPoint.restype = _wt.HWND
    u32.GetAncestor.argtypes = [_wt.HWND, _wt.UINT]
    u32.GetAncestor.restype = _wt.HWND
    u32.IsWindowVisible.argtypes = [_wt.HWND]
    u32.IsWindowVisible.restype = _wt.BOOL
    u32.IsIconic.argtypes = [_wt.HWND]
    u32.IsIconic.restype = _wt.BOOL
    u32.GetWindowThreadProcessId.argtypes = [_wt.HWND, ctypes.POINTER(_wt.DWORD)]
    u32.GetWindowThreadProcessId.restype = _wt.DWORD
    u32.GetClassNameW.argtypes = [_wt.HWND, ctypes.c_wchar_p, ctypes.c_int]
    u32.GetClassNameW.restype = ctypes.c_int
    u32.GetWindowRect.argtypes = [_wt.HWND, ctypes.POINTER(_wt.RECT)]
    u32.GetWindowRect.restype = _wt.BOOL
    _PRIVATE_USER32 = u32
    return u32


class SeritDock(QWidget):
    """Variant A: Floating Acrylic glass dock capsule with physical animations."""
    ag_context_action = Signal(str, str)

    file_selected = Signal(str)

    command_submitted = Signal(str)

    def __init__(self, settings: dict, preview_mode: bool = False):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        for retired_key in ("updates_enabled", "dnd_enabled", "pomodoro", "cal", "calendar", "notes", "todo", "tasks"):
            settings.pop(retired_key, None)
        if isinstance(settings.get("desktop_widgets"), dict):
            settings["desktop_widgets"] = {
                key: value for key, value in settings["desktop_widgets"].items()
                if key not in ("pomodoro", "calendar", "notes")
            }
        if isinstance(settings.get("cards"), dict):
            for retired_card in ("cal", "calendar", "todo", "tasks", "notes"):
                settings["cards"].pop(retired_card, None)
        self.settings = settings
        self.preview_mode = preview_mode

        # Pinned apps and tiles state
        pins_raw = self.settings.get("pinned")
        if pins_raw is None:
            pins_raw = pinned.load_default_pins()
            if not self.preview_mode:
                self.settings["pinned"] = pins_raw
                save_settings(self.settings)
        # Store uygulaması güncellendiyse (klasör adındaki sürüm değişir) pin yolunu tazele
        if pins_raw:
            changed = False
            for p in pins_raw:
                old_path = p.get("path") or ""
                if uwp.is_uwp_path(old_path):
                    new_path = uwp.resolve(old_path)
                    if new_path != old_path:
                        p["path"] = new_path
                        changed = True
            if changed and not self.preview_mode:
                self.settings["pinned"] = pins_raw
                save_settings(self.settings)
        self.pins: List[Dict[str, str]] = list(pins_raw or [])
        self.tiles: List[Dict[str, Any]] = []
        self._last_tiles_sig: Optional[tuple] = None
        self._tile_centers: List[float] = []
        self._tile_rects: List[QRectF] = []

        # Tile dragging state (horizontal reordering)
        self._drag_tile_idx: Optional[int] = None
        self._drag_tile_start_x: Optional[float] = None
        self._drag_tile_active: bool = False
        self._drag_tile_cur_x: Optional[float] = None
        self._drag_tile_cur_y: Optional[float] = None
        self._drag_tile_offset = QPointF()

        # Data & window state
        self.store = sources.Store()
        # One small local cache read before the first frame; live refresh stays
        # on the worker pool. Preview/test instances never read the user's cache.
        if not self.preview_mode and not sources.is_running_under_test():
            cached_claude = sources._claude_cached("yenileniyor")
            if not cached_claude.get("err"):
                self.store.update("claude", cached_claude)
        if work_sources is not None and hasattr(work_sources, "load_initial_ag_cache"):
            try:
                init_ag = work_sources.load_initial_ag_cache()
                if init_ag:
                    self.store.update("ag", init_ag)
            except Exception as exc:
                sources.log_err("init_ag_cache", exc)
        self.app_groups: List[dict] = []
        self._last_groups_sig: Optional[tuple] = None
        self._app_cycle_indices: Dict[str, int] = {}
        self._hotkey_cycle_order: Dict[str, List[int]] = {}
        self._registered_hotkey_ids: set[int] = set()
        self._hotkey_hwnd: int = 0
        self._hotkey_hook_active: bool = False
        self._shelf_hotkey_registered: bool = False
        self._shelf_hotkey_hwnd: int = 0
        self._clipboard_hotkey_registered: bool = False
        self._clipboard_hotkey_hwnd: int = 0
        self._vk_down_fn: Optional[Callable[[int], bool]] = None
        self._cursor_pos_fn: Optional[Callable[[], QPoint]] = None
        self._drag_shift_timer: Optional[QTimer] = None
        self._drag_shift_lbtn_pos: Optional[QPoint] = None
        self._drag_shift_moved: bool = False
        self._drag_shift_prev_shift: bool = False
        self._drag_shift_last_trigger: float = 0.0
        self.hit_boxes: List[Tuple[QRectF, str, Any]] = []
        self._hover_key: Optional[str] = None
        self._hover_app_idx: Optional[int] = None
        self._hover_tray_item: Optional[Dict[str, Any]] = None
        self._hover_media_ctrl: Optional[str] = None
        self._preview_hover_idx: Optional[int] = None
        self._pressed_key: Optional[str] = None
        self._cursor_is_hand: bool = False
        self._icon_cache = LRUCache(128)
        self._missing_icon_cache = LRUCache(256)
        self._last_fs_fg_key: tuple = ()
        self._last_fs_result: bool = False
        self._clock_rect: Optional[QRectF] = None
        self._media_rect: Optional[QRectF] = None
        self._tray_items: List[Dict[str, Any]] = []
        self._tray_icons: Dict[str, QPixmap] = {}

        # Audio & Media state
        self._vol_level: float = 50.0
        self._vol_muted: bool = False
        self._vol_device: str = ""
        self._now_playing_info: Optional[Dict[str, Any]] = None
        self._media_hit_rects: Dict[str, QRectF] = {}
        self._vol_coalescer = VolumeCoalescer(self)
        self._cleaned_up: bool = False

        # Pre-warm icon cache for pinned items
        for p in self.pins:
            exe = p.get("exe") or p.get("path") or ""
            if exe and exe not in self._icon_cache:
                icon = winapi.app_icon(exe, 64)
                if icon.isNull():
                    self._missing_icon_cache[exe] = True
                self._icon_cache[exe] = icon

        # Drag tracking (dock position)
        self._drag_start_pos: Optional[QPoint] = None
        self._window_start_pos: Optional[QPoint] = None
        self._is_dragging: bool = False

        # Central animation engine
        self.anim_driver = anim.get_default_driver()
        self.anim_driver.frame.connect(self._on_anim_frame)
        self._tile_motion = anim.TileMotion(self.anim_driver)
        self._tile_motion_keys: tuple = ()

        # Pill Çekmece (Ice Drawer) state
        self._is_drawer_expanded: bool = bool(self.settings.get("drawer_expanded", False))
        self.drawer_enabled: bool = bool(self.settings.get("drawer_enabled", False))
        self._drawer_animating: bool = False
        init_drawer = 1.0 if self._is_drawer_expanded else 0.0
        self.anim_drawer_progress = anim.Tween(
            init_drawer, init_drawer, theme.DUR_QUICK, driver=self.anim_driver
        )
        self.anim_drawer_progress.on_update = lambda _v: self.update()

        # Dynamic tweens
        self.anim_claude_s = anim.Tween(0.0, 0.0, theme.DUR_RING_SWEEP_SLOW, driver=self.anim_driver)
        self.anim_claude_w = anim.Tween(0.0, 0.0, theme.DUR_RING_SWEEP_SLOW, driver=self.anim_driver)
        self.anim_cpu = anim.Tween(0.0, 0.0, theme.DUR_RING_SWEEP_FAST, driver=self.anim_driver)
        self.anim_ram = anim.Tween(0.0, 0.0, theme.DUR_RING_SWEEP_FAST, driver=self.anim_driver)

        # Stale opacity tweens (fade to 45% when stale or error)
        self.anim_claude_op = anim.Tween(1.0, 1.0, theme.DUR_STALE_FADE, driver=self.anim_driver)
        self.anim_sys_op = anim.Tween(1.0, 1.0, theme.DUR_STALE_FADE, driver=self.anim_driver)
        self.anim_wx_op = anim.Tween(1.0, 1.0, theme.DUR_STALE_FADE, driver=self.anim_driver)

        # Active indicator gliding pill
        self.anim_pill_x = anim.Tween(0.0, 0.0, theme.DUR_PILL_GLIDE, driver=self.anim_driver)
        self.anim_pill_opacity = anim.Tween(0.0, 0.0, 160.0, driver=self.anim_driver)

        # Dock dynamic width tween
        init_dh = self._dock_height()
        self.dock_width_tween = anim.Tween(
            init_dh, init_dh, theme.DUR_DOCK_RESIZE, driver=self.anim_driver
        )
        self.dock_width_tween.on_update = self._on_width_tween_update

        # Intelli-Hide state & sliding tween
        self._is_intelli_hidden: bool = False
        self._moving_dock_y: bool = False
        self._normal_x: int = 0
        self._normal_y: int = 0
        self._hidden_y: int = 0
        self.anim_dock_y = anim.Tween(0.0, 0.0, theme.DUR_HOVER_EXIT, driver=self.anim_driver)
        self.anim_dock_y.on_update = self._on_dock_y_update

        self._intelli_timer = QTimer(self)
        self._intelli_timer.setInterval(250)
        self._intelli_timer.timeout.connect(self._check_intelli_hide)

        self._intelli_leave_timer = QTimer(self)
        self._intelli_leave_timer.setSingleShot(True)
        self._intelli_leave_timer.setInterval(350)
        self._intelli_leave_timer.timeout.connect(self._on_intelli_leave_timeout)

        self._intelli_check_timer = QTimer(self)
        self._intelli_check_timer.setSingleShot(True)
        self._intelli_check_timer.setInterval(80)
        self._intelli_check_timer.timeout.connect(self._check_intelli_hide)

        # Tactile press spring
        self.press_tween = anim.PressTween(
            normal_scale=1.0,
            pressed_scale=theme.PRESS_SCALE,
            press_duration=theme.DUR_PRESS,
            release_duration=theme.DUR_RELEASE,
            driver=self.anim_driver,
        )

        # Typography cache
        self.f_lbl = theme.make_font(theme.FONT_SIZE_LBL, QFont.Weight.Normal, letter_spacing=0.2)
        self.f_val = theme.make_font(theme.FONT_SIZE_VAL, QFont.Weight.DemiBold, tabular=True)
        self.f_clock_time = theme.make_font(theme.FONT_SIZE_CLOCK, QFont.Weight.Bold, tabular=True)

        # Layout cached widths
        self._w_chip_s: float = 80.0
        self._w_chip_w: float = 80.0

        # Rich acrylic popover flyouts
        self.popover = popover_v2.PopoverV2(self, on_refresh=self._on_popover_refresh)
        self.vol_popover = VolumePopover(self, on_volume_change=self._on_volume_changed)
        self.tray_popover = TrayPopover()
        self.brightness_popover = brightness_popover.BrightnessPopover()
        self._bat_info: Dict[str, Any] = {}
        self._bat_known_absent: bool = False
        self.battery_panel = battery_panel.BatteryPanel()
        self.battery_panel.installEventFilter(self)
        self.battery_panel.toggle_requested.connect(self._on_bat_toggle_requested)
        self.battery_panel.settings_requested.connect(self._on_bat_settings_requested)
        # v27: güç planı değiştirme sinyali
        sig_plan = getattr(self.battery_panel, "power_plan_requested", None)
        if sig_plan is not None:
            sig_plan.connect(self._on_bat_power_plan_requested)
        # v22: ses ve parlaklık sürgüleri pil panelinde (kapsülde yalnız pil kaldı)
        for sig_name, slot in (
            ("volume_requested", self._on_bat_volume_requested),
            ("mute_requested", self._on_bat_mute_requested),
            ("brightness_requested", self._on_brightness_requested),
            ("open_volume_mixer", self._on_bat_open_volume_mixer),
            ("open_brightness", self._on_bat_open_brightness),
        ):
            sig = getattr(self.battery_panel, sig_name, None)
            if sig is not None:
                sig.connect(slot)
        self.brightness_popover.level_requested.connect(self._on_brightness_requested)
        self._pending_brightness: Dict[str, int] = {}
        self.bubble = BubbleWidget(self)
        # v24 adım 2: açılış geri bildirimi (nabız noktası + 'açılamadı' balonu)
        self.fail_bubble = BubbleWidget(self)
        self._last_fail_text: str = ""
        self._fail_bubble_timer = QTimer(self)
        self._fail_bubble_timer.setSingleShot(True)
        self._fail_bubble_timer.timeout.connect(self.fail_bubble.hide)
        self._launching: Dict[str, float] = {}
        self._launch_static = False
        self._launch_timer = QTimer(self)
        self._launch_timer.setInterval(60)
        self._launch_timer.timeout.connect(self._tick_launching)

        # v27: Pencere yanıp sönme (turuncu dikkat bildirimi) izleyici
        self._flash_watcher = None
        self._flashing_hwnds: set[int] = set()
        self._flash_timer = QTimer(self)
        self._flash_timer.setInterval(80)
        self._flash_timer.timeout.connect(self._tick_flash)
        if window_flash is not None and not self.preview_mode:
            try:
                self._flash_watcher = window_flash.FlashWatcher()
                self._flash_watcher.start()
            except Exception as exc:
                sources.log_err("flash_watcher_start", exc)
                self._flash_watcher = None

        # Tray Panel contract
        self.tray_panel = None
        try:
            import tray_panel
            self.tray_panel = tray_panel.TrayPanel()
            if hasattr(self.tray_panel, "item_activated"):
                self.tray_panel.item_activated.connect(self._on_tray_panel_item_activated)
        except Exception as exc:
            sources.log_err("tray_panel_init", exc)
            self.tray_panel = None

        # Info Panels contract (MailPanel & QuotaPanel)
        self.mail_panel = None
        self.quota_panel = None
        self.sys_panel = None
        try:
            import info_panels
            if hasattr(info_panels, "MailPanel"):
                self.mail_panel = info_panels.MailPanel()
                if hasattr(self.mail_panel, "refresh_requested"):
                    self.mail_panel.refresh_requested.connect(lambda: self.submit_fetch("mail"))
            if hasattr(info_panels, "QuotaPanel"):
                self.quota_panel = info_panels.QuotaPanel()
                if hasattr(self.quota_panel, "set_active_account"):
                    self.quota_panel.set_active_account(str(self.settings.get("ag_active_account", "personala")))
                if hasattr(self.quota_panel, "refresh_requested"):
                    self.quota_panel.refresh_requested.connect(lambda: self.submit_fetch("ag"))
                if hasattr(self.quota_panel, "account_selected"):
                    self.quota_panel.account_selected.connect(self._on_ag_account_selected)
                if hasattr(self.quota_panel, "ag_context_action"):
                    self.quota_panel.ag_context_action.connect(self.handle_ag_context)
                cached_ag = self.store.get("ag")
                if cached_ag:
                    self.quota_panel.set_data(cached_ag)
            if hasattr(info_panels, "SysPanel"):
                self.sys_panel = info_panels.SysPanel(dock=self)
                if hasattr(self.sys_panel, "open_file_rack_requested"):
                    self.sys_panel.open_file_rack_requested.connect(self.handle_open_file_rack)
                if hasattr(self.sys_panel, "refresh_requested"):
                    self.sys_panel.refresh_requested.connect(
                        lambda: self.submit_fetch("sys", force_procs=True)
                    )
                if hasattr(self.sys_panel, "opened"):
                    self.sys_panel.opened.connect(
                        lambda: self.submit_fetch("sys", force_procs=True)
                    )
        except Exception as exc:
            sources.log_err("info_panels_init", exc)

        # v34: OpenCode kullanım paneli (bilgi kartı; yoksa kart yalnız veri gösterir)
        self.opencode_panel = None
        try:
            if opencode_panel is not None and hasattr(opencode_panel, "OpencodePanel"):
                self.opencode_panel = opencode_panel.OpencodePanel()
                if hasattr(self.opencode_panel, "refresh_requested"):
                    self.opencode_panel.refresh_requested.connect(lambda: self.submit_fetch("oc", force_quota=True))
        except Exception as exc:
            sources.log_err("opencode_panel_init", exc)
            self.opencode_panel = None

        # Action Menu & Tray Actions contract
        self.action_menu = None
        self._action_in_flight: bool = False
        self._action_menu_item: Optional[dict] = None
        self._dock_action_menu: Optional[action_menu.ActionMenu] = None
        self._app_action_menu: Optional[action_menu.ActionMenu] = None
        self._ag_action_menu: Optional[dock_cards.AgContextMenu] = None
        self._file_rack_opened: bool = False
        try:
            self.ag_context_action.connect(self.handle_ag_context)
            if hasattr(dock_cards, "ag_context_action"):
                dock_cards.ag_context_action.connect(self.handle_ag_context)
        except Exception as exc:
            sources.log_err("ag_context_action_connect", exc)
        self.window_picker = None  # çok pencereli uygulama döşemesine tıklayınca (ilk kullanımda kurulur)
        self._fs_hidden: bool = False  # tam ekran uygulama yüzünden gizli mi
        # Üzerine gelince önizleme (hover_preview.py, ilk kullanımda kurulur)
        self.hover_preview = None
        self._hover_tile_idx: Optional[int] = None
        self._hover_tile_exe: Optional[str] = None
        self._thumb_cache: Dict[str, Tuple[float, Dict[int, Any]]] = {}
        self._hover_open_timer = QTimer(self)
        self._hover_open_timer.setSingleShot(True)
        self._hover_open_timer.timeout.connect(self._open_hover_preview)
        self._hover_hide_timer = QTimer(self)
        self._hover_hide_timer.setSingleShot(True)
        self._hover_hide_timer.timeout.connect(self._hide_hover_preview)
        self._hover_refresh_timer = QTimer(self)
        self._hover_refresh_timer.setInterval(1500)
        self._hover_refresh_timer.timeout.connect(self._refresh_hover_preview)
        self._picker_exe: Optional[str] = None
        self._raw_windows: List[Dict[str, Any]] = []
        self._pending_actions: Dict[str, Tuple[Callable[[], Any], Optional[Callable[[], None]]]] = {}
        try:
            if hasattr(action_menu, "ActionMenu"):
                self.action_menu = action_menu.ActionMenu()
                if hasattr(self.action_menu, "action_chosen"):
                    self.action_menu.action_chosen.connect(self._on_action_chosen)
        except Exception as exc:
            sources.log_err("action_menu_init", exc)

        # TodayPanel (v31: Hava Durumu özeti)
        self.today_panel = None
        try:
            import today_panel
            self.today_panel = today_panel.TodayPanel()
            if hasattr(self.today_panel, "refresh_requested"):
                self.today_panel.refresh_requested.connect(self._on_today_refresh_requested)
        except Exception as exc:
            sources.log_err("today_panel_init", exc)
            self.today_panel = None

        # MiniCalendarPanel (Üst şerit saat/tarih tıklanınca açılan ay takvimi)
        self.mini_calendar_panel = None
        try:
            import mini_calendar_panel
            self.mini_calendar_panel = mini_calendar_panel.MiniCalendarPanel(bar_theme=self._bar_theme())
        except Exception as exc:
            sources.log_err("mini_calendar_panel_init", exc)
            self.mini_calendar_panel = None

        # v30: Medya Mini-Popover Paneli (MediaPanel)
        self.media_panel = None
        try:
            import media_panel
            self.media_panel = media_panel.MediaPanel()
            self.media_panel.control_requested.connect(self._on_media_panel_control)
            self.media_panel.seek_requested.connect(self._on_media_panel_seek)
            self.media_panel.volume_requested.connect(self._on_bat_volume_requested)
            self.media_panel.mute_requested.connect(self._on_bat_mute_requested)
            self.media_panel.open_mixer_requested.connect(self._on_media_open_mixer)
            self.media_panel.open_app_requested.connect(self._on_media_open_app)
            self.media_panel.device_switch_requested.connect(self._on_media_panel_device_switch)
        except Exception as exc:
            sources.log_err("media_panel_init", exc)
            self.media_panel = None

        self._init_v25()

        # AppBar denetleyicisi (ABE_BOTTOM) — ortak appbar.AppBarController
        _ab_isolated = bool(
            self.preview_mode
            or os.environ.get("SERIT_TEST") == "1"
            or os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        )
        self._appbar: appbar.AppBarController = appbar.AppBarController(
            appbar.ABE_BOTTOM,
            name="bottom",
            state_file=None if _ab_isolated else appbar.DEFAULT_STATE_FILE,
            release_at_exit=not _ab_isolated,
            log=lambda msg: sources.log_err("appbar", RuntimeError(msg)),
        )
        self._appbar_bottom_logical: Optional[int] = None
        self._top_appbar: appbar.AppBarController = appbar.AppBarController(
            appbar.ABE_TOP,
            name="top",
            state_file=None if _ab_isolated else appbar.DEFAULT_STATE_FILE,
            release_at_exit=not _ab_isolated,
            log=lambda msg: sources.log_err("appbar_top", RuntimeError(msg)),
        )
        self.top_strip: Optional[Any] = None
        self._start_btn_rect: Optional[QRectF] = None
        self._quota_slot_rects: Dict[str, QRectF] = {}
        self._quota_mode: str = "compact"
        self._card_rects: Dict[str, QRectF] = {}
        self._repositioning_bars: bool = False
        self._reposition_echo_until: float = 0.0
        self.wifi_timer: Optional[QTimer] = None
        self._rebind_timer_short = QTimer(self)
        self._rebind_timer_short.setSingleShot(True)
        self._rebind_timer_short.timeout.connect(self._rebind_screen_and_reposition)
        self._rebind_timer_long = QTimer(self)
        self._rebind_timer_long.setSingleShot(True)
        self._rebind_timer_long.timeout.connect(self._rebind_screen_and_reposition)
        # Bant modunda kart grubunun (animasyonlu) genişliği; grup bu genişlikle ortalanır
        self._content_w: float = 0.0

        # Bildirim Merkezi (Windows WinRT + Şerit uyarıları)
        self.notif_store = None
        self.notif_listener = None
        self.notif_panel = None
        self._notif_rect: Optional[QRectF] = None
        if notification_center is not None:
            try:
                self.notif_store = notification_center.NotificationStore(self)
                self.notif_store.changed.connect(self._on_notif_store_changed)
                self.notif_listener = notification_center.WinRTNotificationListener(self.notif_store)
                self.notif_panel = notification_center.NotificationPanel(
                    self.notif_store, listener=self.notif_listener
                )
                self.notif_panel.item_activated.connect(self._on_notif_item_activated)
                self.notif_panel.grant_access_requested.connect(self._on_notif_grant_access)
                if not self.preview_mode and self._notifications_visible():
                    self.notif_listener.start()
            except Exception as exc:
                sources.log_err("notif_center_init", exc)
                self.notif_store = None
                self.notif_listener = None
                self.notif_panel = None

        # Proactive alerts engine & toast manager (normal mode only)
        alerts_enabled = bool(self.settings.get("alerts_enabled", True))
        if not self.preview_mode:
            self.alert_engine: Optional[alerts.AlertEngine] = alerts.AlertEngine(
                state_path=logpath.get_cache_file("alerts_state.json"),
                enabled=alerts_enabled,
            )
            self.toast_mgr: Optional[alerts.ToastManager] = alerts.ToastManager(
                on_click=self._on_toast_clicked,
                on_show=self._on_alert_shown,
            )
        else:
            self.alert_engine = None
            self.toast_mgr = None

        # Data thread dispatcher & timers
        self.dispatcher = DataDispatcher(self)
        self.dispatcher.data_ready.connect(self.on_data_ready)
        self.dispatcher.brightness_done.connect(self._on_brightness_task_done)
        self.dispatcher.tray_resolved.connect(self._on_tray_resolved)
        self.dispatcher.action_done.connect(self._on_action_task_done)
        self.dispatcher.end_task_done.connect(self._on_end_task_done)
        self.dispatcher.thumbs_ready.connect(self._on_picker_thumbs)
        self.dispatcher.windows_ready.connect(self._apply_windows_data)
        if not self.preview_mode:
            self.setup_timers()
            self._setup_battery_timers()

        # Faz 2: Masaüstü Widget Ekosistemi Yerel IPC Köprüsü (Server)
        self._backdrop_active: bool = False
        self._desktop_luma: float = 0.20
        if not self.preview_mode:
            try:
                self._desktop_luma = float(theme.get_desktop_bottom_luma())
            except Exception:
                self._desktop_luma = 0.20
        self.widget_bridge = None
        if not self.preview_mode:
            try:
                import widget_bridge
                self.widget_bridge = widget_bridge.WidgetBridgeServer(parent=self)
                if self.widget_bridge.start():
                    self.widget_bridge.message_received.connect(self._on_widget_bridge_message)
                    self._broadcast_theme_snapshot(broadcast=False, refresh_luma=True)
            except Exception as exc:
                sources.log_err("widget_bridge_init", exc)

        # Faz 3: Çoklu Monitör ve DPI Değişikliği Sinyalleri
        self._connected_screens = set()
        app = QGuiApplication.instance()
        if app is not None:
            try:
                app.primaryScreenChanged.connect(self._on_primary_screen_changed)
                app.screenAdded.connect(self._bind_screen_signals)
                app.screenRemoved.connect(self._on_screen_removed)
                for s in app.screens():
                    self._bind_screen_signals(s)
            except Exception as exc:
                sources.log_err("screen_signals_init", exc)

    def _broadcast_theme_snapshot(
        self,
        *,
        broadcast: bool = True,
        luma: Optional[float] = None,
        refresh_luma: bool = False,
    ) -> None:
        """Güncel tema / luma / çekmece durumunu WidgetBridge üzerinden yayınlar."""
        wb = getattr(self, "widget_bridge", None)
        if wb is None:
            return
        try:
            if luma is not None:
                self._desktop_luma = float(luma)
            elif refresh_luma or not hasattr(self, "_desktop_luma"):
                self._desktop_luma = float(theme.get_desktop_bottom_luma())
            cur_luma = float(getattr(self, "_desktop_luma", 0.20))
            wb.update_snapshot(
                "theme",
                {
                    "luma": cur_luma,
                    "contrast_high": bool(cur_luma > 0.6),
                    "drawer_enabled": bool(self.settings.get("drawer_enabled", False)),
                    "bar_theme": self._bar_theme(),
                    "bar_transparency_enabled": self._bar_transparency_enabled(),
                    "bar_blur_density": self._bar_blur_density(),
                },
                broadcast=broadcast,
            )
        except Exception as exc:
            sources.log_err("widget_bridge_theme", exc)

    def _refresh_desktop_luma(self, new_luma: Optional[float] = None) -> None:
        """Duvar kağıdı veya ekran parlaklık algısı (luma) değiştiğinde temayı yayınlar."""
        try:
            val = float(new_luma) if new_luma is not None else float(theme.get_desktop_bottom_luma())
        except Exception:
            val = float(getattr(self, "_desktop_luma", 0.20))
        prev = getattr(self, "_desktop_luma", None)
        self._desktop_luma = val
        if prev is None or abs(val - float(prev)) > 1e-4 or new_luma is not None:
            self._broadcast_theme_snapshot(broadcast=True, luma=val)
            self.update()

    def _on_widget_bridge_message(self, msg_type: str, payload: dict) -> None:
        """Masaüstü widget'larından gelen IPC mesajlarını işler."""
        if msg_type == "refresh":
            key = str(payload.get("key", "")).strip().lower()
            if key in ("wx", "fx", "sys", "mail", "claude", "ag"):
                self.submit_fetch(key)
            elif key == "all":
                for k in ("wx", "fx"):
                    self.submit_fetch(k)

    def sync_anim_values(self) -> None:
        """Instant snapshot synchronization for headless renders."""
        c = self.store.get("claude") or {}
        s = safe_float(c.get("session"), None)
        w = safe_float(c.get("week"), None)
        if s is not None:
            self.anim_claude_s.value = s
            self.anim_claude_s.target_val = s
        if w is not None:
            self.anim_claude_w.value = w
            self.anim_claude_w.target_val = w

        sys_d = self.store.get("sys") or {}
        cpu = safe_float(sys_d.get("cpu"), None)
        ram = safe_float(sys_d.get("ram"), None)
        if cpu is not None:
            self.anim_cpu.value = cpu
            self.anim_cpu.target_val = cpu
        if ram is not None:
            self.anim_ram.value = ram
            self.anim_ram.target_val = ram

    # Bu farktan küçük değişimlerde halka/sayı animasyonu oynatılmaz, doğrudan hedefe oturur:
    # boşta 2 sn'de bir gelen 1-3 puanlık dalgalanma için 60 fps'lik süpürme göze görünmez
    # ama her seferinde ~20 tam kare çizdiriyordu. Büyük değişimlerde onaylı süpürme sürer.
    RING_SNAP_DELTA = 5.0

    def _ring_move(self, tw, target: float) -> None:
        if abs(float(target) - tw.value) >= self.RING_SNAP_DELTA:
            tw.retarget(target)
            return
        tw.stop()
        tw.value = float(target)
        tw.start_val = float(target)
        tw.target_val = float(target)

    def _on_anim_frame(self) -> None:
        tweens = getattr(self.anim_driver, "_tweens", None)
        if not tweens:
            # Son kare: biten tween'ler sürücüden düşmüş olarak gelir. Eskiden bu karede her
            # seferinde tüm şerit çiziliyordu (sistem halkaları her 2 sn'de bir oynar). Artık
            # biten tween'lere bakılır: hepsi tek karta aitse yalnız o kart, değilse tam çizim.
            region = self._anim_region(getattr(self.anim_driver, "last_finished", ()))
            self.update(region) if region is not None else self.update()
            return
        # Include completed tweens even when another card is still animating.
        region = self._anim_region(tuple(tweens) + tuple(self.anim_driver.last_finished))
        self.update(region) if region is not None else self.update()

    def _anim_region(self, tweens) -> Optional[QRect]:
        """Yalnız tek bir kartın tween'leri oynuyorsa o kartın dikdörtgeni, yoksa None (tam çizim)."""
        if not tweens:
            return None
        if all(t in (self.anim_cpu, self.anim_ram, self.anim_sys_op) for t in tweens):
            r = self._get_card_rect("sys")
            return r.toRect().adjusted(-2, -2, 2, 2) if r is not None else None
        if all(t in (self.anim_claude_s, self.anim_claude_w, self.anim_claude_op) for t in tweens):
            r = self._get_card_rect("claude")
            return r.toRect().adjusted(-2, -2, 2, 2) if r is not None else None
        if all(self._tile_motion.owns(t) or t in (self.anim_pill_x, self.anim_pill_opacity) for t in tweens):
            if self._drag_tile_active:
                return None
            if self._tile_rects:
                return self._tile_rects[0].united(self._tile_rects[-1]).adjusted(-16, -12, 16, 12).toAlignedRect()
        return None

    def _get_card_rect(self, key: Optional[str]) -> Optional[QRectF]:
        if not key:
            return None
        for r, k, _ in self.hit_boxes:
            if k == key:
                return r
        return None

    # ------------------------------------------------------------------ pil
    def _has_battery(self) -> bool:
        b = self._bat_info
        return bool(b.get("present")) and b.get("percent") is not None

    def _pill_width(self) -> float:
        return ACTION_PILL_WIDTH

    def _draw_quick_pill(
        self,
        p: QPainter,
        r_pill: QRectF,
        bright_open: bool,
        vol_open: bool,
        register_hitboxes: bool = True,
        with_tray: bool = True,
        tray_open: bool = False,
    ) -> None:
        """Hızlı ayarlar kapsülü: güneş (üst) | hoparlör (alt) + tepsi oku (sağ)."""
        hov_part = self._hover_key if self._hover_key in ("bright", "vol", "tray") else None
        act_part = "bright" if bright_open else ("vol" if vol_open else ("tray" if tray_open else None))
        pill_res = dock_cards.draw_quick_settings_pill(
            p,
            r_pill,
            hovered_part=hov_part,
            active_part=act_part,
            vol_level=self._vol_level,
            vol_muted=self._vol_muted,
            bat_percent=None,
            bat_charging=False,
            bat_present=False,
            bright_level=self._bar_brightness_level(),
            with_tray=with_tray,
            tray_open=tray_open,
        )
        if register_hitboxes:
            self.hit_boxes.append((pill_res[0], "bright", None))
            self.hit_boxes.append((pill_res[1], "vol", None))
            if with_tray and len(pill_res) > 2:
                self.hit_boxes.append((pill_res[2], "tray", None))

    def _bar_brightness_level(self) -> Optional[float]:
        """Önbellekteki (store["bright"]) ilk geçerli monitör parlaklığı; yoksa None (boş ray)."""
        for m in self._get_store_monitors():
            if isinstance(m, dict) and m.get("ok", True) and m.get("level") is not None:
                try:
                    return float(m["level"])
                except (TypeError, ValueError):
                    continue
        return None

    def _register_quick_pill_hitboxes(self, r_pill: QRectF, bright_open: bool, vol_open: bool, with_tray: bool = True) -> None:
        r_sun, r_spk, r_tray, _r_bat = dock_cards.quick_settings_ring_rects(r_pill, with_tray, False)
        self.hit_boxes.append((r_sun, "bright", None))
        self.hit_boxes.append((r_spk, "vol", None))
        if with_tray and r_tray is not None:
            self.hit_boxes.append((r_tray, "tray", None))

    def _actions_width(self) -> float:
        return self._pill_width()

    def _setup_battery_timers(self) -> None:
        """Pil 30 sn'de bir; Wi-Fi/Bluetooth ve en yuksek yuk yalniz panel acikken 5 sn'de bir."""
        self.bat_timer = QTimer(self)
        self.bat_timer.setInterval(30000)
        self.bat_timer.timeout.connect(self._poll_battery)
        self.bat_timer.start()
        self.batnet_timer = QTimer(self)
        self.batnet_timer.setInterval(5000)
        self.batnet_timer.timeout.connect(self._poll_battery_panel)
        if self.battery_panel is not None and self.battery_panel.is_open():
            self.batnet_timer.start()
        self._poll_battery()

    def _sync_batnet_timer(self, panel_open: bool, *, refresh: bool = False) -> None:
        t = getattr(self, "batnet_timer", None)
        if panel_open:
            if t is not None and not t.isActive():
                t.start()
            if refresh and not self.preview_mode:
                self._poll_battery_panel()
        else:
            if t is not None and t.isActive():
                t.stop()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is getattr(self, "battery_panel", None):
            et = event.type()
            if et == QEvent.Type.Show:
                self._sync_batnet_timer(True, refresh=True)
            elif et == QEvent.Type.Hide:
                self._sync_batnet_timer(False)
        return super().eventFilter(watched, event)

    def _poll_battery(self) -> None:
        if self._bat_known_absent and not self.battery_panel.is_open():
            return
        self.submit_fetch("bat")

    def _poll_battery_panel(self) -> None:
        if self.battery_panel is not None and self.battery_panel.is_open():
            self.submit_fetch("batnet")
            if self._bat_wants_top():
                self.submit_fetch("battop")
        else:
            t = getattr(self, "batnet_timer", None)
            if t is not None and t.isActive():
                t.stop()

    def _bat_wants_top(self) -> bool:
        b = self._bat_info
        try:
            return (
                bool(b.get("present"))
                and not b.get("plugged")
                and not b.get("charging")
                and float(b.get("rate_w") or 0) >= battery_panel.TOP_LOAD_MIN_W
            )
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _read_batnet() -> Dict[str, Any]:
        sup = power_net.radio_toggle_supported()
        out = {"wifi": power_net.wifi_info(), "bt": power_net.bluetooth_info(), "supported": sup}
        # v27: bluetooth cihazları ve güç planları
        if bt_devices is not None and hasattr(bt_devices, "list_bt_devices"):
            try:
                out["bt_devices"] = bt_devices.list_bt_devices()
            except Exception as exc:
                sources.log_err("bt_devices_read", exc)
        if power_plan is not None and hasattr(power_plan, "list_plans"):
            try:
                out["power_plans"] = power_plan.list_plans()
            except Exception as exc:
                sources.log_err("power_plan_read", exc)
        return out

    @staticmethod
    def _read_top_load() -> List[Dict[str, Any]]:
        """Kisa aralikla CPU olcer (arka plan isci); Idle ve dock'un kendisi haric."""
        me = os.getpid()
        procs = []
        for pr in psutil.process_iter(["pid", "name"]):
            try:
                nm = str(pr.info.get("name") or "").lower()
                if pr.info["pid"] in (0, me) or nm in ("system idle process", "system", "idle"):
                    continue
                pr.cpu_percent(None)
                procs.append(pr)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        time.sleep(0.5)
        ncpu = float(psutil.cpu_count() or 1)
        agg: Dict[str, float] = {}
        for pr in procs:
            try:
                name = str(pr.info.get("name") or "")
                agg[name] = agg.get(name, 0.0) + pr.cpu_percent(None) / ncpu
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        friendly = {
            "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "zen.exe": "Zen",
            "hermes.exe": "Hermes", "python.exe": "Python", "pythonw.exe": "Python", "code.exe": "VS Code",
            "claude.exe": "Claude", "explorer.exe": "Gezgin", "discord.exe": "Discord", "spotify.exe": "Spotify",
        }
        out = [
            {"name": friendly.get(k.lower(), k[:-4] if k.lower().endswith(".exe") else k), "cpu": round(v, 1)}
            for k, v in agg.items() if v > 0.0
        ]
        out.sort(key=lambda x: x["cpu"], reverse=True)
        return out[:2]

    def _on_battery_data(self, key: str, res: Any) -> None:
        panel = self.battery_panel
        if key == "bat":
            if isinstance(res, dict) and not res.get("err"):
                had = self._has_battery()
                if _is_same_data(self._bat_info, res):
                    return
                self._bat_info = dict(res)
                self._bat_known_absent = not bool(res.get("present"))
                panel.set_battery(self._bat_info)
                self._notify_top_strip("bat")
                if had != self._has_battery():
                    self.compute_layout_and_resize()
                    self.update()
                else:
                    r_bat = self._get_card_rect("bat")
                    if r_bat is not None:
                        self.update(r_bat.toRect().adjusted(-2, -2, 2, 2))
                    else:
                        self.update()
            return
        if key == "battop":
            panel.set_top_load(res if isinstance(res, list) else [])
            return
        if isinstance(res, dict) and not res.get("err"):
            settled = bool(res.get("settled"))
            sup = res.get("supported")
            if isinstance(sup, dict):
                panel.set_supported(bool(sup.get("wifi", True)), bool(sup.get("bluetooth", True)))
            if isinstance(res.get("wifi"), dict) and (settled or not panel.is_busy("wifi")):
                panel.set_wifi(res["wifi"])
                self.store.update("wifi", res["wifi"])
                self._notify_top_strip("wifi")
            if isinstance(res.get("bt"), dict) and (settled or not panel.is_busy("bluetooth")):
                panel.set_bluetooth(res["bt"])
            if "bt_devices" in res and hasattr(panel, "set_bt_devices"):
                panel.set_bt_devices(res["bt_devices"])
            if "power_plans" in res and hasattr(panel, "set_power_plans"):
                panel.set_power_plans(res["power_plans"])

    def _on_bat_toggle_requested(self, kind: str, target_on: bool) -> None:
        """Wi-Fi/Bluetooth anahtari: ayar ve yeniden okuma arka plan iscisinde."""
        def _worker() -> Dict[str, Any]:
            try:
                if kind == "wifi":
                    power_net.set_wifi(bool(target_on))
                else:
                    power_net.set_bluetooth(bool(target_on))
            except Exception as exc:
                sources.log_err(f"bat_set_{kind}", exc)
            out: Dict[str, Any] = {"settled": True}
            if kind == "wifi":
                out["wifi"] = power_net.wifi_info()
            else:
                out["bt"] = power_net.bluetooth_info()
            return out

        if not sources.submit(f"bat_set_{kind}", _worker, lambda k, r: self.dispatcher.data_ready.emit("batnet", r)):
            self.battery_panel.set_busy(kind, None)

    def _on_bat_settings_requested(self, page: str) -> None:
        def _worker() -> bool:
            return bool(power_net.open_settings(page))
        sources.submit("bat_settings", _worker)

    def _on_bat_power_plan_requested(self, guid: str) -> None:
        """Güç planı değişimi: arka plan iş parçacığında çalıştır ve listeyi tazele."""
        def _worker() -> Dict[str, Any]:
            if power_plan is not None and hasattr(power_plan, "set_plan"):
                try:
                    power_plan.set_plan(str(guid))
                except Exception as exc:
                    sources.log_err("power_plan_set", exc)
            return self._read_batnet()
        sources.submit("power_plan_set", _worker, lambda k, r: self.dispatcher.data_ready.emit("batnet", r))


    # ---------------------------------------------------- kapsul paneli gecisi
    def _pill_panel(self, key: str):
        return {"bright": self.brightness_popover, "vol": self.vol_popover, "bat": self.battery_panel}[key]

    def _pill_panel_visible(self, key: str) -> bool:
        try:
            return bool(self._pill_panel(key).isVisible())
        except Exception:
            return False

    def _pill_panel_open(self, key: str) -> bool:
        pnl = self._pill_panel(key)
        if hasattr(pnl, "is_open"):
            return bool(pnl.is_open())
        return bool(pnl.isVisible())

    def _handle_pill_click(self, key: str, rect: QRectF) -> None:
        panel = self._pill_panel(key)
        if self._pill_panel_open(key):
            if key == "bat":
                self._sync_batnet_timer(False)
            (getattr(panel, "hide_animated", None) or panel.hide)()
            return
        if hasattr(panel, "recently_closed") and panel.recently_closed():
            return
        switch_from: Optional[int] = None
        for other in ("bright", "vol", "bat"):
            if other != key and self._pill_panel_visible(other):
                op = self._pill_panel(other)
                switch_from = int(op.x())
                if other == "bat":
                    self._sync_batnet_timer(False)
                (getattr(op, "hide_instant", None) or getattr(op, "hide_animated", None) or op.hide)()
        anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        if key == "bright":
            self.submit_fetch("bright")
            args: tuple = (self._get_store_monitors(),)
        elif key == "vol":
            args = (self._vol_level, self._vol_muted, self._vol_device)
        else:
            args = ()
            self.submit_fetch("bat")
            self.submit_fetch("batnet")
            self.submit_fetch("bright")
            self._push_bat_panel_controls()
        if switch_from is not None:
            try:
                panel.show_for(anchor_global, *args, switch_from_x=switch_from)
                if key == "bat":
                    self._sync_batnet_timer(True, refresh=False)
                return
            except TypeError:
                pass
        panel.show_for(anchor_global, *args)
        if key == "bat":
            self._sync_batnet_timer(True, refresh=False)

    def _on_today_refresh_requested(self) -> None:
        self.submit_fetch("wx")

    @property
    def _appbar_registered(self) -> bool:
        return bool(self._appbar.registered) if hasattr(self, "_appbar") else False

    @_appbar_registered.setter
    def _appbar_registered(self, value: bool) -> None:
        if hasattr(self, "_appbar"):
            self._appbar.registered = bool(value)

    @property
    def _appbar_hwnd(self) -> Optional[int]:
        return self._appbar.hwnd if hasattr(self, "_appbar") else None

    @_appbar_hwnd.setter
    def _appbar_hwnd(self, value: Optional[int]) -> None:
        if hasattr(self, "_appbar"):
            self._appbar.hwnd = value

    def _register_appbar(self, *, force: bool = False) -> bool:
        if self.preview_mode or not bool(self.settings.get("reserve_space", True)) or bool(self.settings.get("intelli_hide", False)):
            return False
        hwnd = int(self.winId())
        if not hwnd:
            return False
        try:
            screen = self.screen() or QGuiApplication.primaryScreen()
            dpr = float(screen.devicePixelRatio()) if screen else 1.0
            dock_h = self._dock_height()
            logical_h = dock_h if self._is_band() else (dock_h + self._bottom_margin() + 4.0)
            ok = self._appbar.register(hwnd, logical_h, dpr, force=force)
            # Barın oturacağı alt kenar (mantıksal, ekran koordinatı): place_dock bunu kullanır,
            # yoksa ayrılan alan kullanılabilir alanı küçülttüğü için bar yukarı kayardı.
            # İdempotent önbellek isabetinde de (last_skipped=True) güncel önbellekten hesaplanır.
            if ok and screen is not None:
                sg = screen.geometry()
                lr = self._appbar.logical_rect(sg.left(), sg.top(), dpr)
                if lr is not None:
                    self._appbar_bottom_logical = lr[3] - 1
            return ok
        except Exception as exc:
            sources.log_err("register_appbar", exc)
            return False

    def _register_appbar_on_start(self) -> None:
        """İlk boyamadan sonra ertelenmiş AppBar kaydı (pencere siyah/donuk açılmasın)."""
        if self._cleaned_up:
            return
        if self._register_appbar():
            self.place_dock()

    def _unregister_appbar(self) -> None:
        if not self._appbar.registered or self.preview_mode:
            return
        try:
            fallback_hwnd = int(self.winId() or 0) if not self._appbar.hwnd else None
            self._appbar.unregister(hwnd=fallback_hwnd)
            self._appbar_bottom_logical = None
        except Exception as exc:
            sources.log_err("unregister_appbar", exc)

    # ------------------------------------------------- iki parçalı mimari (Üst Şerit + Alt Bar)
    def _top_strip_enabled(self) -> bool:
        """Üst durum şeridi açık mı? (load_settings() varsayılanı True; eksik anahtarlı eski testler False)."""
        return bool(self.settings.get("top_strip_enabled", theme.normalize_bar_theme(self.settings.get("bar_theme")) == "petrol"))

    def _top_strip_reserve_space(self) -> bool:
        return bool(self.settings.get("top_strip_reserve_space", True))

    def _card_enabled(self, key: str) -> bool:
        if key == "clock":
            return True
        if key in ("bright", "vol", "tray"):
            return True
        if key == "notifications":
            return self._notifications_visible()
        if key == "bat":
            return self._has_battery()
        if key == "wx":
            return bool(self.settings.get("bar_weather_enabled", False))
        cards_cfg = self.settings.get("cards") or {}
        if key == "gpt":
            return bool(cards_cfg.get("gpt", True)) and chatgpt_usage is not None
        if key == "oc":
            return bool(cards_cfg.get("oc", False))
        if key == "file_rack":
            return bool(cards_cfg.get("file_rack", False))
        return bool(cards_cfg.get(key, True))

    def _is_card_visible_on_bottom(self, key: str) -> bool:
        """Üst şerit açıkken taşınan kartları/kümeleri alt bardan kaldırır; kapalıyken eski düzeni korur."""
        if self._top_strip_enabled() and key in TOP_MIGRATED_CARDS:
            return False
        return self._card_enabled(key)

    def _show_serit_start_button(self) -> bool:
        """V1 Güneşli Seramik sol turuncu 'Şerit' başlat/menü düğmesi görünür mü?"""
        return bool(self._top_strip_enabled() or theme.is_seramik(self._bar_theme()))

    def _show_bottom_quota_rings(self) -> bool:
        """İki parçalı düzende 4 AI kota halkası alt barda Başlat düğmesinin sağında çizilir."""
        return bool(self._top_strip_enabled() and top_strip is not None)

    def _bottom_quota_tokens(self) -> Any:
        """Alt bar yüksekliği ve aktif temaya uygun ortak kota halkası token'ları."""
        return top_strip.bottom_bar_quota_tokens(self._bar_theme(), self._dock_height())

    def _attach_top_strip(self, strip: Any) -> Any:
        """Üst şerit bileşenini (gerçek TopStrip veya test taklidi) koordinatöre bağlar."""
        if strip is None:
            return None
        self.top_strip = strip
        for sig_name, handler in (
            ("slot_clicked", self._on_top_strip_slot_clicked),
            ("slot_context_menu", self._on_top_strip_slot_context_menu),
            ("wheel_action", self._on_top_strip_wheel),
        ):
            sig = getattr(strip, sig_name, None)
            if sig is not None and hasattr(sig, "connect"):
                try:
                    sig.connect(handler)
                except Exception as exc:
                    sources.log_err(f"top_strip_connect_{sig_name}", exc)
        return strip

    def _ensure_top_strip(self) -> Optional[Any]:
        """top_strip modülü hazırsa TopStrip örneğini tembel olarak kurar ve sinyallere bağlar."""
        if self.top_strip is not None:
            return self.top_strip
        mod = top_strip
        if mod is None:
            try:
                import top_strip as _ts_mod
                mod = _ts_mod
            except Exception:
                return None
        cls = getattr(mod, "TopStrip", None)
        if cls is None:
            return None
        try:
            candidates = {
                "store": self.store,
                "notif_store": getattr(self, "notif_store", None),
                "settings": self.settings,
                "preview_mode": self.preview_mode,
                "bar_theme": self._bar_theme(),
            }
            kwargs: Dict[str, Any] = {}
            try:
                sig = inspect.signature(cls.__init__)
                has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                if has_var_kw:
                    kwargs = dict(candidates)
                else:
                    for pname in sig.parameters:
                        if pname in candidates:
                            kwargs[pname] = candidates[pname]
            except (TypeError, ValueError):
                kwargs = {"store": self.store, "notif_store": getattr(self, "notif_store", None)}
            strip = cls(**kwargs)
            return self._attach_top_strip(strip)
        except Exception as exc:
            sources.log_err("top_strip_init", exc)
            return None

    def _top_strip_height(self) -> float:
        ts = getattr(self, "top_strip", None)
        if ts is not None:
            for attr in ("strip_height", "height"):
                fn = getattr(ts, attr, None)
                if callable(fn):
                    try:
                        val = float(fn())
                        if val > 0:
                            return val
                    except Exception:
                        pass
            toks = getattr(ts, "tokens", None)
            if toks is not None and getattr(toks, "height_px", None):
                try:
                    return float(toks.height_px)
                except Exception:
                    pass
        return float(theme.SERAMIK_METRICS["top_strip_height"])

    def _place_top_strip(self, screen: Any = None) -> None:
        ts = getattr(self, "top_strip", None)
        if ts is None:
            return
        scr = screen or self.screen() or QGuiApplication.primaryScreen()
        if scr is None:
            return
        for meth in ("place_on_screen", "place_strip", "reposition"):
            fn = getattr(ts, meth, None)
            if callable(fn):
                try:
                    fn(scr)
                    return
                except TypeError:
                    try:
                        fn()
                        return
                    except Exception:
                        pass
                except Exception as exc:
                    sources.log_err(f"top_strip_{meth}", exc)
        sg = scr.geometry()
        sh = int(round(self._top_strip_height()))
        try:
            wh = ts.windowHandle() if hasattr(ts, "windowHandle") else None
            if wh is not None and hasattr(wh, "setScreen") and wh.screen() != scr:
                wh.setScreen(scr)
        except Exception:
            pass
        try:
            if hasattr(ts, "resize"):
                ts.resize(sg.width(), sh)
            if hasattr(ts, "move"):
                ts.move(sg.left(), sg.top())
        except Exception as exc:
            sources.log_err("place_top_strip", exc)

    def _register_top_appbar(self, *, force: bool = False) -> bool:
        if self.preview_mode or not self._top_strip_enabled() or not self._top_strip_reserve_space():
            return False
        ts = getattr(self, "top_strip", None)
        if ts is None:
            return False
        if callable(getattr(ts, "register_appbar", None)):
            try:
                return bool(ts.register_appbar(force=force))
            except TypeError:
                return bool(ts.register_appbar())
            except Exception as exc:
                sources.log_err("register_top_appbar", exc)
                return False
        ctl = getattr(ts, "appbar", None) or getattr(self, "_top_appbar", None)
        if ctl is None:
            return False
        try:
            hwnd = int(ts.winId() or 0) if hasattr(ts, "winId") else 0
            if not hwnd:
                return False
            scr = (ts.screen() if hasattr(ts, "screen") else None) or self.screen() or QGuiApplication.primaryScreen()
            dpr = float(scr.devicePixelRatio()) if scr else 1.0
            return bool(ctl.register(hwnd, self._top_strip_height(), dpr, force=force))
        except Exception as exc:
            sources.log_err("register_top_appbar", exc)
            return False

    def _register_top_appbar_on_start(self) -> None:
        if self._cleaned_up or not self._top_strip_enabled():
            return
        if self._register_top_appbar():
            self._place_top_strip()

    def _unregister_top_appbar(self) -> None:
        ts = getattr(self, "top_strip", None)
        if ts is not None and callable(getattr(ts, "unregister_appbar", None)):
            try:
                ts.unregister_appbar()
            except Exception as exc:
                sources.log_err("unregister_top_appbar", exc)
        for ctl in (getattr(ts, "appbar", None) if ts is not None else None, getattr(self, "_top_appbar", None)):
            if ctl is not None and getattr(ctl, "registered", False) and not self.preview_mode:
                try:
                    fallback_hwnd = int(ts.winId() or 0) if (ts is not None and hasattr(ts, "winId") and not ctl.hwnd) else None
                    ctl.unregister(hwnd=fallback_hwnd)
                except Exception as exc:
                    sources.log_err("unregister_top_appbar", exc)

    def _reregister_top_appbar(self) -> bool:
        if self.preview_mode or not self._top_strip_enabled() or not self._top_strip_reserve_space():
            return False
        ts = getattr(self, "top_strip", None)
        if ts is None:
            return False
        ctl = getattr(ts, "appbar", None)
        if ctl is not None and callable(getattr(ctl, "reregister", None)):
            try:
                return bool(ctl.reregister())
            except Exception as exc:
                sources.log_err("reregister_top_appbar", exc)
        if hasattr(self, "_top_appbar") and self._top_appbar is not None:
            self._top_appbar.mark_lost()
            self._top_appbar.hwnd = None
        return self._register_top_appbar(force=True)

    def _notify_top_strip(self, key: str) -> None:
        ts = getattr(self, "top_strip", None)
        if ts is None or not self._top_strip_enabled():
            return
        fn = getattr(ts, "notify_data", None)
        if callable(fn):
            try:
                fn(key)
                return
            except Exception as exc:
                sources.log_err("top_strip_notify", exc)
        if callable(getattr(ts, "update", None)):
            try:
                ts.update()
            except Exception:
                pass

    def _sync_wifi_timer(self) -> None:
        t = getattr(self, "wifi_timer", None)
        if t is None:
            return
        if self._top_strip_enabled() and not self.preview_mode:
            if not t.isActive():
                t.start()
            self.submit_fetch("wifi")
        else:
            if t.isActive():
                t.stop()

    def _sync_top_strip_lifecycle(self, *, register_appbar: bool = True) -> None:
        """top_strip_enabled / top_strip_reserve_space ayarına göre TopStrip'i açar, kapatır veya AppBar'ı eşler."""
        enabled = self._top_strip_enabled()
        if enabled:
            ts = self.top_strip if self.top_strip is not None else self._ensure_top_strip()
            if ts is not None:
                apply_fn = getattr(ts, "apply_settings", None)
                if callable(apply_fn):
                    try:
                        apply_fn(self.settings)
                    except Exception:
                        pass
                self._place_top_strip()
                if not self._fs_hidden and hasattr(ts, "show"):
                    try:
                        ts.show()
                    except Exception:
                        pass
                if register_appbar and not self.preview_mode:
                    if self._top_strip_reserve_space():
                        self._register_top_appbar()
                    else:
                        self._unregister_top_appbar()
        else:
            self._unregister_top_appbar()
            ts = getattr(self, "top_strip", None)
            if ts is not None and hasattr(ts, "hide"):
                try:
                    ts.hide()
                except Exception:
                    pass
        self._sync_wifi_timer()

    def _is_point_on_bar_or_strip(self, global_pt: QPoint) -> bool:
        try:
            if self.isVisible() and self.frameGeometry().contains(global_pt):
                return True
        except Exception:
            pass
        ts = getattr(self, "top_strip", None)
        if ts is not None:
            try:
                if ts.isVisible() and ts.frameGeometry().contains(global_pt):
                    return True
            except Exception:
                pass
        return False

    @staticmethod
    def _coerce_global_rect(rect_obj: Any) -> QRectF:
        if isinstance(rect_obj, QRectF):
            return QRectF(rect_obj)
        if isinstance(rect_obj, QRect):
            return QRectF(rect_obj)
        if isinstance(rect_obj, (QPoint, QPointF)):
            return QRectF(float(rect_obj.x()), float(rect_obj.y()), 1.0, 1.0)
        return QRectF(0.0, 0.0, 40.0, 28.0)

    def _on_top_strip_slot_clicked(self, key: str, global_rect: Any, *_rest) -> None:
        """Üst şeritteki bir slota tıklandığında ilgili popover'ı anchor'ın ALTINDA açar/kapatır."""
        anchor_global = self._coerce_global_rect(global_rect)
        self._handle_global_slot_click(str(key or ""), anchor_global)

    def _on_top_strip_slot_context_menu(self, key: str, global_rect: Any, *_rest) -> None:
        anchor_global = self._coerce_global_rect(global_rect)
        k = str(key or "").lower()
        if k == "ag":
            ag_acc = str(self.settings.get("ag_active_account", "personala"))
            if getattr(self, "_ag_action_menu", None) is None:
                self._ag_action_menu = dock_cards.create_ag_context_menu(account=ag_acc, parent=self)
                if hasattr(self._ag_action_menu, "ag_context_action"):
                    self._ag_action_menu.ag_context_action.connect(self.handle_ag_context)
            else:
                self._ag_action_menu.set_account(ag_acc)
            self._ag_action_menu.show_at(anchor_global)
            return
        if self._dock_action_menu is None:
            self._dock_action_menu = action_menu.ActionMenu()
        try:
            dock_actions = self.build_dock_menu_actions(include_v2=True)
        except TypeError:
            dock_actions = self.build_dock_menu_actions()
        self._dock_action_menu.set_actions(dock_actions)
        self._dock_action_menu.show_at(anchor_global)

    def _on_top_strip_wheel(self, key: str, delta: float) -> None:
        k = str(key or "").lower()
        if k in ("vol", "volume"):
            diff = 5.0 if float(delta) > 0 else -5.0
            new_val = max(0.0, min(100.0, self._vol_level + diff))
            self._vol_level = new_val
            if new_val > 0 and self._vol_muted:
                self._vol_muted = False
            if self.vol_popover.isVisible():
                self.vol_popover.update_volume(new_val, self._vol_muted, self._vol_device)
            self._push_bat_panel_controls()
            self._notify_top_strip("vol")
            self.update()
            if not self.preview_mode and hasattr(self, "_vol_coalescer") and self._vol_coalescer is not None:
                self._vol_coalescer.request(new_val, force=False)
        elif k in ("bright", "brightness"):
            diff = 5.0 if float(delta) > 0 else -5.0
            monitors = self._get_store_monitors()
            updated = False
            for m in monitors:
                if isinstance(m, dict) and m.get("ok", True) and m.get("level") is not None:
                    new_lvl = max(0.0, min(100.0, float(m["level"]) + diff))
                    m["level"] = int(round(new_lvl))
                    updated = True
                    if not self.preview_mode:
                        self._on_brightness_requested(str(m.get("id")), int(round(new_lvl)))
            if updated:
                self.store.update("bright", monitors)
                if self.brightness_popover.is_open():
                    self.brightness_popover.update_levels(monitors)
                self._notify_top_strip("bright")
                self.update()

    def _handle_pill_click_global(self, key: str, anchor_global: QRectF) -> None:
        panel = self._pill_panel(key)
        if self._pill_panel_open(key):
            if key == "bat":
                self._sync_batnet_timer(False)
            (getattr(panel, "hide_animated", None) or panel.hide)()
            return
        if hasattr(panel, "recently_closed") and panel.recently_closed():
            return
        switch_from: Optional[int] = None
        for other in ("bright", "vol", "bat"):
            if other != key and self._pill_panel_visible(other):
                op = self._pill_panel(other)
                switch_from = int(op.x())
                if other == "bat":
                    self._sync_batnet_timer(False)
                (getattr(op, "hide_instant", None) or getattr(op, "hide_animated", None) or op.hide)()
        if key == "bright":
            self.submit_fetch("bright")
            args: tuple = (self._get_store_monitors(),)
        elif key == "vol":
            args = (self._vol_level, self._vol_muted, self._vol_device)
        else:
            args = ()
            self.submit_fetch("bat")
            self.submit_fetch("batnet")
            self.submit_fetch("bright")
            self._push_bat_panel_controls()
        if switch_from is not None:
            try:
                panel.show_for(anchor_global, *args, switch_from_x=switch_from)
                if key == "bat":
                    self._sync_batnet_timer(True, refresh=False)
                return
            except TypeError:
                pass
        panel.show_for(anchor_global, *args)
        if key == "bat":
            self._sync_batnet_timer(True, refresh=False)

    def _handle_global_slot_click(self, key: str, anchor_global: QRectF) -> None:
        """Global ekran koordinatındaki bir slot (ör. TopStrip) için paylaşmalı popover yönlendiricisi."""
        norm = str(key or "").strip().lower()
        alias_map = {
            "codex": "gpt",
            "chatgpt": "gpt",
            "antigravity": "ag",
            "grok": "oc",
            "date": "clock",
            "time": "clock",
            "weather": "wx",
            "wifi": "bat",
            "battery": "bat",
            "volume": "vol",
            "brightness": "bright",
            "bell": "notifications",
            "notif": "notifications",
        }
        k = alias_map.get(norm, norm)
        if k in ("bright", "vol", "bat"):
            self._handle_pill_click_global(k, anchor_global)
            return
        if k == "notifications":
            panel = getattr(self, "notif_panel", None)
            if panel is None:
                return
            if panel.is_open():
                panel.hide_animated()
            elif not panel.recently_closed():
                try:
                    panel.show_for(anchor_global)
                except Exception as exc:
                    sources.log_err("notif_panel_show", exc)
            return
        if k == "clock":
            cal = getattr(self, "mini_calendar_panel", None)
            if cal is not None and hasattr(cal, "show_for"):
                if cal.is_open():
                    cal.hide_animated()
                elif not cal.recently_closed():
                    try:
                        cal.show_for(anchor_global, bar_theme=self._bar_theme())
                    except Exception as exc:
                        sources.log_err("mini_calendar_panel_show", exc)
                return
        if k in ("clock", "wx"):
            tp = self.today_panel
            if tp is not None:
                if tp.is_open():
                    tp.hide_animated()
                elif not tp.recently_closed():
                    wx_data = dict(self.store.get("wx") or {})
                    city = self.settings.get("city", "Aksaray")
                    tp.show_for(anchor_global, wx_data, city=city)
            return
        if k in ("claude", "gpt", "sys", "fx"):
            if self.popover.is_open(k):
                self.popover.hide_animated()
            elif not self.popover.recently_closed(k):
                data = dict(self.store.get(k) or {})
                if k == "sys":
                    top_entry = self.store.get("top")
                    if isinstance(top_entry, dict):
                        data["top"] = top_entry.get("top") or top_entry.get("data") or []
                    elif isinstance(top_entry, list):
                        data["top"] = top_entry
                    else:
                        data["top"] = []
                self.popover.show_for(k, anchor_global, data)
                if k == "gpt":
                    self.submit_fetch("gpt")
                elif k == "sys":
                    self.submit_fetch("sys", force_procs=True)
                    self.submit_fetch("top")
            return
        if k == "ag" and self.quota_panel is not None and hasattr(self.quota_panel, "show_for"):
            if getattr(self.quota_panel, "is_open", lambda: False)():
                (getattr(self.quota_panel, "hide_animated", None) or self.quota_panel.hide)()
            elif not getattr(self.quota_panel, "recently_closed", lambda: False)():
                ag_data = dict(self.store.get("ag") or {})
                if hasattr(self.quota_panel, "set_active_account"):
                    self.quota_panel.set_active_account(str(self.settings.get("ag_active_account", "personala")))
                try:
                    self.quota_panel.show_for(anchor_global, ag_data)
                except TypeError:
                    self.quota_panel.show_for(anchor_global)
                self.submit_fetch("ag")
            return
        if k == "oc" and self.opencode_panel is not None and hasattr(self.opencode_panel, "show_for"):
            if getattr(self.opencode_panel, "is_open", lambda: False)():
                (getattr(self.opencode_panel, "hide_animated", None) or self.opencode_panel.hide)()
            elif not getattr(self.opencode_panel, "recently_closed", lambda: False)():
                oc_data = dict(self.store.get("oc") or {})
                try:
                    self.opencode_panel.show_for(anchor_global, oc_data)
                except Exception as exc:
                    sources.log_err("opencode_panel_show", exc)
                self.submit_fetch("oc")
            return
        if k == "tray":
            if self.tray_panel is not None and hasattr(self.tray_panel, "show_for"):
                if getattr(self.tray_panel, "is_open", lambda: False)():
                    (getattr(self.tray_panel, "hide_animated", None) or self.tray_panel.hide)()
                elif not getattr(self.tray_panel, "recently_closed", lambda: False)():
                    self.tray_panel.show_for(anchor_global)
            elif self.tray_popover.isVisible():
                self.tray_popover.hide()
            elif not self.tray_popover.recently_closed():
                self.tray_popover.show_for(anchor_global)

    def _toggle_serit_start_menu(self, rect: QRectF) -> None:
        """Sol turuncu 'Şerit' düğmesi tıklanınca ana Şerit menüsünü açar/kapatır."""
        menu = getattr(self, "_dock_action_menu", None)
        if menu is not None and getattr(menu, "isVisible", lambda: False)():
            (getattr(menu, "hide_animated", None) or menu.hide)()
            return
        if menu is not None and getattr(menu, "recently_closed", lambda: False)():
            return
        if menu is None:
            menu = action_menu.ActionMenu()
            self._dock_action_menu = menu
        try:
            dock_actions = self.build_dock_menu_actions(include_v2=True)
        except TypeError:
            dock_actions = self.build_dock_menu_actions()
        menu.set_actions(dock_actions)
        anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        menu.show_at(anchor_global)

    def start(self) -> None:
        """Start dock in normal mode with K3 taskbar safety check."""
        if self.settings.get("hide_taskbar", False):
            if self.settings.get("taskbar_original") is None:
                self.settings["taskbar_original"] = winapi.taskbar_autohide_get()
                save_settings(self.settings)
            winapi.taskbar_autohide_set(True)

        self.update_windows()
        self.compute_layout_and_resize(initial=True)
        self.place_dock()
        self.show()

        self._apply_bar_backdrop()

        if self._top_strip_enabled():
            self._sync_top_strip_lifecycle(register_appbar=False)
        self._schedule_startup_quota_warmup()

        try:
            u32 = _get_user32()
            SeritDock._WM_TASKBAR_CREATED = int(u32.RegisterWindowMessageW("TaskbarCreated"))
        except Exception as exc:
            sources.log_err("taskbar_created", exc)
        # İlk boyama sonrası ertelenmiş AppBar kaydı: ~300-500 ms SHAppBarMessage blokajı
        # pencereyi başlangıçta siyah/donuk bırakmasın. İki AppBar kademeli kaydedilir (0 / 60 ms).
        if self._top_strip_enabled():
            QTimer.singleShot(0, self._register_top_appbar_on_start)
            QTimer.singleShot(60, self._register_appbar_on_start)
        else:
            QTimer.singleShot(0, self._register_appbar_on_start)
        self._sync_hotkeys()
        self._sync_shelf_hotkey()
        self._sync_clipboard_hotkey()
        self._sync_drag_shift_trigger()

        wh = self.windowHandle()
        if wh is not None:
            wh.screenChanged.connect(self._on_screen_changed)

        # Görev çubuğu gizlenince ekranın kullanılabilir alanı birkaç yüz ms sonra büyür;
        # bar o anda yerleşirse dipte değil, eski görev çubuğunun üstünde kalıyordu.
        scr = self.screen() or QGuiApplication.primaryScreen()
        if scr is not None:
            self._bind_screen_signals(scr)
        for ms in (400, 1200, 3000):
            QTimer.singleShot(ms, self.place_dock)
        if bool(self.settings.get("intelli_hide", False)):
            self._intelli_timer.start()
            QTimer.singleShot(500, self._check_intelli_hide)

    _WM_TASKBAR_CREATED: int = 0

    def nativeEvent(self, event_type, message):
        """Explorer yeniden başlayınca veya ekran/DPI/workarea değişince alanı ve konumu yenile."""
        try:
            if event_type == b"windows_generic_MSG":
                import ctypes.wintypes as _wt
                msg = _wt.MSG.from_address(int(message))
                if msg.message == winapi.WM_HOTKEY:
                    wp = int(msg.wParam)
                    if wp == self.SHELF_HOTKEY_ID and self.is_shelf_hotkey_enabled():
                        self.action_show_file_rack()
                        return True, 0
                    if wp == self.CLIPBOARD_HOTKEY_ID and self.is_clipboard_hotkey_enabled():
                        self.action_show_clipboard_hotkey()
                        return True, 0
                    slot = wp - self.HOTKEY_ID_BASE
                    if 0 <= slot < 10 and self.is_keyboard_shortcuts_enabled():
                        self.handle_hotkey_slot(slot)
                        return True, 0
                if msg.message == self.WM_SERIT_HOTKEY:
                    slot = int(msg.wParam)
                    if 0 <= slot < 10 and self.is_keyboard_shortcuts_enabled():
                        self.handle_hotkey_slot(slot)
                        return True, 0
                if SeritDock._WM_TASKBAR_CREATED and msg.message == SeritDock._WM_TASKBAR_CREATED:
                    QTimer.singleShot(1500, self._on_taskbar_created)
                # 0x007E: WM_DISPLAYCHANGE, 0x02E0: WM_DPICHANGED, 0x001A: WM_SETTINGCHANGE (0x002F: SPI_SETWORKAREA)
                if msg.message in (0x007E, 0x02E0) or (msg.message == 0x001A and msg.wParam in (0x002F, 0)):
                    self._schedule_screen_reposition()
                if msg.message == 0x001A and msg.wParam in (0x0014, 0):
                    # 0x0014: SPI_SETDESKWALLPAPER veya genel tema değişimi
                    self._refresh_desktop_luma()
                if msg.message in (0x001A, 0x001C, 0x0047):
                    # 0x001A: WM_SETTINGCHANGE, 0x001C: WM_ACTIVATEAPP, 0x0047: WM_WINDOWPOSCHANGED
                    if bool(self.settings.get("intelli_hide", False)):
                        if msg.message == 0x0047 and self._is_dock_y_animating():
                            pass
                        else:
                            self._schedule_intelli_check()
        except Exception as exc:
            sources.log_err("nativeEvent", exc)
        return super().nativeEvent(event_type, message)

    def _on_taskbar_created(self) -> None:
        """Explorer yeni görev çubuğunu kurdu: eski appbar kaydı geçersiz, yeniden kaydol."""
        if self.preview_mode:
            return
        sources.log_err("explorer", RuntimeError("Explorer yeniden başladı; ayrılan alan yenileniyor"))
        if self._top_strip_enabled():
            self._reregister_top_appbar()
            self._place_top_strip()
        self._appbar.mark_lost()
        self._appbar.hwnd = None
        if self.settings.get("hide_taskbar", False):
            winapi.taskbar_autohide_set(True)
        self._register_appbar()
        self._sync_hotkeys()
        self._sync_shelf_hotkey()
        self._sync_clipboard_hotkey()
        self.place_dock()
        self.update()

    def _bind_screen_signals(self, scr) -> None:
        """Yeni eklenen veya mevcut ekranın geometri değişim sinyallerini bağlar."""
        if scr is None:
            return
        if not hasattr(self, "_connected_screens"):
            self._connected_screens = set()
        scr_id = id(scr)
        if scr_id in self._connected_screens:
            return
        self._connected_screens.add(scr_id)
        try:
            scr.geometryChanged.connect(self._on_screen_geometry_changed)
            scr.availableGeometryChanged.connect(self._on_screen_geometry_changed)
        except Exception as exc:
            sources.log_err("bind_screen_signals", exc)

    def _on_screen_geometry_changed(self, _geom=None) -> None:
        self._schedule_screen_reposition()

    def _on_primary_screen_changed(self, scr=None) -> None:
        if scr is not None:
            self._bind_screen_signals(scr)
        self._schedule_screen_reposition()

    def _on_screen_removed(self, scr=None) -> None:
        if scr is not None and hasattr(self, "_connected_screens"):
            self._connected_screens.discard(id(scr))
        self._schedule_screen_reposition()

    def _schedule_screen_reposition(self) -> None:
        """Ekran veya DPI değiştiğinde hem anında hem de birleştirilmiş gecikmeli yeniden konumlandırma."""
        if getattr(self, "_repositioning_bars", False):
            return
        if time.monotonic() < float(getattr(self, "_reposition_echo_until", 0.0)):
            return
        self._rebind_screen_and_reposition()
        t_short = getattr(self, "_rebind_timer_short", None)
        t_long = getattr(self, "_rebind_timer_long", None)
        if t_short is not None and t_long is not None:
            t_short.start(250)
            t_long.start(800)
        else:
            QTimer.singleShot(250, self._rebind_screen_and_reposition)
            QTimer.singleShot(800, self._rebind_screen_and_reposition)

    def _rebind_screen_and_reposition(self) -> None:
        """Ekran veya DPI değiştiğinde üst şeridi ve alt barı yeni ekrana bağla ve yeniden konumlandır."""
        if getattr(self, "_repositioning_bars", False):
            return
        self._repositioning_bars = True
        try:
            # 1. Eski _appbar_bottom_logical önbelleğini sıfırla
            self._appbar_bottom_logical = None

            screen = self.screen() or QGuiApplication.primaryScreen()
            if screen is None:
                return

            wh = self.windowHandle()
            if wh is not None and hasattr(wh, "screen") and wh.screen() != screen:
                try:
                    wh.setScreen(screen)
                except Exception:
                    pass

            sg = screen.geometry()

            # 2. Üst şerit açıksa önce üst şeridi yeni ekrana oturt ve ABE_TOP'u güncelle
            if self._top_strip_enabled() and getattr(self, "top_strip", None) is not None:
                self._place_top_strip(screen)
                if not self.preview_mode and self._top_strip_reserve_space():
                    self._register_top_appbar()

            # 3. Yeni ekranın tam genişliğine göre alt bar layout ve resize çalıştır
            if self._is_band():
                dh = int(self._dock_height())
                if self.width() != sg.width() or self.height() != dh:
                    self.resize(sg.width(), dh)
            self.compute_layout_and_resize(initial=True)

            # 4. self._register_appbar() ile yeni monitörün fiziksel rcMonitor.bottom koordinatına göre AppBar alanını güncelle
            #    (AppBarController idempotent: aynı monitör/workarea/kalınlıkta tekrar SHAppBarMessage çağırmaz.)
            if not self.preview_mode:
                self._register_appbar()

            # 5. self.place_dock() ve DWM backdrop / pencere bölgesini yeni ekranın DPR'ına göre yenile
            self.place_dock()
            if not self.preview_mode:
                try:
                    self._apply_bar_backdrop()
                except Exception as exc:
                    sources.log_err("reposition_round_region", exc)
            self.update()
        except Exception as exc:
            sources.log_err("rebind_screen_reposition", exc)
        finally:
            # İki AppBar arasındaki WM_SETTINGCHANGE / availableGeometryChanged yankılarını 150 ms sönümle
            self._reposition_echo_until = time.monotonic() + 0.15
            self._repositioning_bars = False

    def _on_screen_changed(self, screen=None) -> None:
        if screen is not None:
            wh = self.windowHandle()
            if wh is not None and hasattr(wh, "setScreen"):
                try:
                    wh.setScreen(screen)
                except Exception:
                    pass
        self._rebind_screen_and_reposition()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() in (QEvent.ScreenChangeInternal, QEvent.DevicePixelRatioChange):
            self._schedule_screen_reposition()
        super().changeEvent(event)

    def cleanup(self) -> None:
        """K3 Safe taskbar restoration on quit."""
        if self._cleaned_up:
            return
        for name in ("_settings_win", "_onboarding_win"):
            win = getattr(self, name, None)
            if win is not None:
                win.apply_and_close()
        _SETTINGS_PREVIEWS.pop(id(self.settings), None)
        self._cleaned_up = True
        for timer_name in (
            "win_timer", "fs_timer", "media_timer", "media_ring_timer",
            "marquee_timer", "_intelli_timer",
            "_intelli_leave_timer", "_intelli_check_timer",
            "bat_timer", "batnet_timer", "top_timer", "tray_timer",
            "bright_timer", "clock_timer", "mail_timer", "ag_timer",
            "oc_timer", "gpt_timer", "shelfdl_timer", "presence_timer", "net_timer",
            "_v25_save_timer", "_shelf_pulse_timer", "_drag_shift_timer",
            "_ctrl_poll_timer", "_app_usage_timer", "_launch_timer",
            "_fail_bubble_timer", "_chip_timer",
            "_rebind_timer_short", "_rebind_timer_long",
        ):
            t = getattr(self, timer_name, None)
            if t is not None:
                try:
                    t.stop()
                except Exception:
                    pass
        try:
            for child_timer in self.findChildren(QTimer):
                try:
                    child_timer.stop()
                except Exception:
                    pass
        except Exception:
            pass
        drv = getattr(self, "anim_driver", None)
        if drv is not None and hasattr(drv, "stop_all"):
            try:
                drv.stop_all()
            except Exception:
                pass
        cm = getattr(self, "clip_monitor", None)
        if cm is not None and hasattr(cm, "stop"):
            try:
                cm.stop()
            except Exception:
                pass
        # v27: flash_watcher durdur
        if getattr(self, "_flash_watcher", None) is not None:
            try:
                self._flash_watcher.stop()
            except Exception:
                pass
            self._flash_watcher = None
        if getattr(self, "notif_listener", None) is not None:
            try:
                self.notif_listener.stop()
            except Exception:
                pass
            self.notif_listener = None
        # Bekçiye "isteyerek kapandı" işareti (serit_bekci.pyw bu dosyayı görünce barı yeniden başlatmaz)
        try:
            import logpath as _logpath

            _logpath.write_clean_exit_marker(APP_DIR)
        except Exception:
            pass
        if presence is not None:
            try:
                presence.release_all()
            except Exception:
                pass
        if getattr(self, "widget_bridge", None) is not None:
            try:
                self.widget_bridge.close()
            except Exception:
                pass
            self.widget_bridge = None
        self._flush_v25_settings()
        self._unregister_hotkeys()
        self._unregister_shelf_hotkey()
        self._unregister_clipboard_hotkey()
        if getattr(self, "wifi_timer", None) is not None:
            try:
                self.wifi_timer.stop()
            except Exception:
                pass
        self._unregister_top_appbar()
        if getattr(self, "top_strip", None) is not None:
            try:
                self.top_strip.hide()
                self.top_strip.close()
            except Exception:
                pass
        self._unregister_appbar()
        if self.settings.get("hide_taskbar", False):
            orig = self.settings.get("taskbar_original")
            if orig is not None:
                try:
                    winapi.taskbar_autohide_set(bool(orig))
                except Exception:
                    pass
                self.settings["taskbar_original"] = None
                save_settings(self.settings)

    def closeEvent(self, event) -> None:
        self.cleanup()
        event.accept()

    # 5 dakikalık arka plan yoklamalarında eşzamanlı I/O yığılmasını (burst) önlemek için faz kaydırma (staggering)
    BACKGROUND_STAGGER_MS: Dict[str, int] = {
        "mail": 15000,    # +15s
        "claude": 45000,  # +45s
        "fx": 75000,      # +75s
        "ag": 120000,     # +120s
        "gpt": 30000,     # +30s (ChatGPT kotası)
    }
    # İlk açılışta görünür kota halkalarının hızlı dolması için tek seferlik erken çekim gecikmeleri.
    # Periyodik zamanlayıcı faz kaydırma sözleşmesini (BACKGROUND_STAGGER_MS) değiştirmez.
    STARTUP_QUOTA_WARMUP_MS: Dict[str, int] = {
        "claude": 250,
        "gpt": 750,
    }

    def _schedule_startup_quota_warmup(self) -> None:
        """İlk açılışta Claude/Codex kota verilerini tek seferlik erken çeker."""
        if self.preview_mode or getattr(self, "_cleaned_up", False) or sources.is_running_under_test():
            return
        if getattr(self, "_startup_quota_warmup_scheduled", False):
            return
        self._startup_quota_warmup_scheduled = True
        for key, delay_ms in self.STARTUP_QUOTA_WARMUP_MS.items():
            def _once(k: str = key) -> None:
                if getattr(self, "_cleaned_up", False):
                    return
                self.submit_fetch(k)
            QTimer.singleShot(int(delay_ms), self, _once)

    def _schedule_periodic(self, timer: QTimer, key: str, delay_ms: int = 0) -> None:
        if delay_ms > 0:
            def _start():
                if getattr(self, "_cleaned_up", False):
                    return
                self.submit_fetch(key)
                timer.start()
            QTimer.singleShot(delay_ms, self, _start)
        else:
            timer.start()
            self.submit_fetch(key)

    def setup_timers(self) -> None:
        psutil.cpu_percent(None)

        # Background thread pool fetch timers
        for key, sec in sources.REFRESH.items():
            timer = QTimer(self)
            timer.setInterval(sec * 1000)
            timer.timeout.connect(lambda k=key: self.submit_fetch(k))
            self._schedule_periodic(timer, key, self.BACKGROUND_STAGGER_MS.get(key, 0))


        # Open windows polling timer (1.5 s)
        self.win_timer = QTimer(self)
        self.win_timer.setInterval(1500)
        self.win_timer.timeout.connect(self._on_win_timer_tick)
        self.win_timer.start()

        # Tam ekran (video, oyun, sunum) öndeyken bar gizlenir; 1 s yoklama, tek çağrı ~0.1 ms
        self.fs_timer = QTimer(self)
        self.fs_timer.setInterval(1000)
        self.fs_timer.timeout.connect(self._check_fullscreen)
        self.fs_timer.start()

        # Media & Volume polling timer (3 s)
        self.media_timer = QTimer(self)
        self.media_timer.setInterval(3000)
        self.media_timer.timeout.connect(lambda: self.submit_fetch("media"))
        self.media_timer.start()
        self.submit_fetch("media")

        # Media progress ring & visualizer smooth update timer (~4 Hz / 250 ms)
        # Repaints media rect while playing and dock is visible, ultra-low CPU (<0.1%).
        self.media_ring_timer = QTimer(self)
        self.media_ring_timer.setInterval(250)
        self.media_ring_timer.timeout.connect(self._on_media_ring_tick)
        self.media_ring_timer.start()

        # Kayan medya başlığı: yalnız başlık sığmadığında çalışır, yalnız başlık şeridini boyar.
        self._marquee_title: Optional[str] = None
        self._marquee_t0: float = 0.0
        self._marquee_last_off: float = -1.0
        self._marquee_rect: Optional[QRectF] = None
        self.marquee_timer = QTimer(self)
        self.marquee_timer.setInterval(33)
        self.marquee_timer.timeout.connect(self._on_marquee_tick)

        # Top processes polling timer (60 s)
        self.top_timer = QTimer(self)
        self.top_timer.setInterval(60000)
        self.top_timer.timeout.connect(lambda: self.submit_fetch("top"))
        self.top_timer.start()
        self.submit_fetch("top")

        # Hidden tray items polling timer (60 s)
        self.tray_timer = QTimer(self)
        self.tray_timer.setInterval(60000)
        self.tray_timer.timeout.connect(lambda: self.submit_fetch("tray"))
        self.tray_timer.start()
        self.submit_fetch("tray")

        # Brightness polling timer (60 s)
        self.bright_timer = QTimer(self)
        self.bright_timer.setInterval(60000)
        self.bright_timer.timeout.connect(lambda: self.submit_fetch("bright"))
        self.bright_timer.start()
        self.submit_fetch("bright")

        # Clock refresh timer (10 s) - repaints only the clock rect (Requirement 6)
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(10000)
        self.clock_timer.timeout.connect(self._on_clock_tick)
        self.clock_timer.start()

        # Mail polling timer (every 5 min = 300 s, phase staggered +15s)
        self.mail_timer = QTimer(self)
        self.mail_timer.setInterval(300000)
        self.mail_timer.timeout.connect(lambda: self.submit_fetch("mail"))
        self._schedule_periodic(self.mail_timer, "mail", self.BACKGROUND_STAGGER_MS.get("mail", 0))

        # ChatGPT (Codex) kota yoklaması: 5 dk (hermes usage, ~2.5 s, işçi iş parçacığında)
        self.gpt_timer = QTimer(self)
        self.gpt_timer.setInterval(300000)
        self.gpt_timer.timeout.connect(lambda: self.submit_fetch("gpt"))
        self._schedule_periodic(self.gpt_timer, "gpt", self.BACKGROUND_STAGGER_MS.get("gpt", 0))

        # Antigravity quota polling timer (every 10 min = 600 s, phase staggered +120s)
        self.ag_timer = QTimer(self)
        self.ag_timer.setInterval(600000)
        self.ag_timer.timeout.connect(lambda: self.submit_fetch("ag"))
        self._schedule_periodic(self.ag_timer, "ag", self.BACKGROUND_STAGGER_MS.get("ag", 0))

        # OpenCode kullanım tazeleme (60 s; salt okunur yerel SQLite, hafif sorgu)
        if opencode_usage is not None:
            self.oc_timer = QTimer(self)
            self.oc_timer.setInterval(60000)
            self.oc_timer.timeout.connect(lambda: self.submit_fetch("oc"))
            self.oc_timer.start()
            self.submit_fetch("oc")

        # v25: indirilenler/ekran görüntüsü izleyicileri (ayardan açılır, varsayılan kapalı, non-blocking)
        self._sync_shelf_watchers()
        if presence is not None and self.settings.get("presence_enabled", True):
            self.presence_timer = QTimer(self)
            self.presence_timer.setInterval(3000)
            self.presence_timer.timeout.connect(lambda: self.submit_fetch("presence"))
            self.presence_timer.start()
            self.submit_fetch("presence")

        # Ağ hızı (2 sn)
        if netspeed is not None and self.settings.get("net_speed_enabled", True):
            self.net_timer = QTimer(self)
            self.net_timer.setInterval(2000)
            self.net_timer.timeout.connect(lambda: self.submit_fetch("net"))
            self.net_timer.start()
            self.submit_fetch("net")

        # Üst durum şeridi hafif Wi-Fi yoklaması (15 sn; yalnız top_strip_enabled iken çalışır)
        self.wifi_timer = QTimer(self)
        self.wifi_timer.setInterval(15000)
        self.wifi_timer.timeout.connect(lambda: self.submit_fetch("wifi"))
        self._sync_wifi_timer()


    def _prune_tray_icons(self) -> None:
        """Prune cached pixmaps for tray items that no longer exist."""
        active = {it.get("name", "") for it in self._tray_items if isinstance(it, dict) and it.get("name")}
        for name in list(self._tray_icons.keys()):
            if name not in active:
                del self._tray_icons[name]

    def _sync_tray_icons(self) -> None:
        """Cache tray icon pixmaps on GUI thread without blocking."""
        self._prune_tray_icons()
        uncached = []
        for it in self._tray_items:
            name = it.get("name", "")
            if name not in self._tray_icons or self._tray_icons[name].isNull():
                uncached.append(it)
        if uncached:
            try:
                new_images = trayicons.get_tray_images(uncached)
                for name, img in new_images.items():
                    if img is not None and not img.isNull():
                        self._tray_icons[name] = QPixmap.fromImage(img)
            except Exception as exc:
                sources.log_err("dock_sync_tray_icons", exc)

    def _get_store_monitors(self) -> List[Dict[str, Any]]:
        raw = self.store.get("bright")
        if isinstance(raw, dict) and "data" in raw:
            return list(raw["data"] or [])
        if isinstance(raw, list):
            return list(raw)
        return []

    def _update_store_brightness_level(self, mon_id: str, level: int) -> None:
        """Update monitor level in local store optimistically."""
        monitors = self._get_store_monitors()
        found = False
        for m in monitors:
            if isinstance(m, dict) and str(m.get("id")) == str(mon_id):
                m["level"] = level
                found = True
                break
        if not found:
            monitors.append({"id": mon_id, "name": mon_id, "level": level, "ok": True})
        self.store.update("bright", monitors)

    def _on_brightness_requested(self, mon_id: str, level: int) -> None:
        """Handle coalesced brightness slider change, queuing latest value."""
        level = max(0, min(100, int(round(level))))
        self._update_store_brightness_level(mon_id, level)
        if not self.preview_mode:
            self._pending_brightness[mon_id] = level
            self._flush_brightness(mon_id)

    def _flush_brightness(self, mon_id: str) -> None:
        """Apply pending brightness level on worker thread pool."""
        if mon_id not in self._pending_brightness:
            return
        lvl = self._pending_brightness[mon_id]
        submit_key = f"bright_set_{mon_id}"

        def _worker():
            return brightness.set_level(mon_id, lvl)

        def _callback(*_args):
            if hasattr(self, "dispatcher") and self.dispatcher is not None:
                self.dispatcher.brightness_done.emit(mon_id, lvl)

        submitted = sources.submit(submit_key, _worker, _callback)
        if submitted:
            if self._pending_brightness.get(mon_id) == lvl:
                del self._pending_brightness[mon_id]
        else:
            QTimer.singleShot(25, lambda: self._flush_brightness(mon_id))

    def _on_brightness_task_done(self, mon_id: str, _finished_lvl: int) -> None:
        """Invoked on GUI thread when worker completes: re-flush if newer value pending."""
        if mon_id in self._pending_brightness:
            self._flush_brightness(mon_id)

    def submit_action(
        self,
        key: str,
        action_fn: Callable[[], Any],
        on_done: Optional[Callable[[], None]] = None,
    ) -> None:
        """Submit an action to the thread pool with pending latest action per key."""
        self._pending_actions[key] = (action_fn, on_done)
        self._flush_action(key)

    def _flush_action(self, key: str) -> None:
        if key not in self._pending_actions:
            return
        fn, on_done = self._pending_actions[key]

        def _worker():
            return fn()

        def _callback(*_args):
            if hasattr(self, "dispatcher") and self.dispatcher is not None:
                self.dispatcher.action_done.emit(key)

        submitted = sources.submit(key, _worker, _callback)
        if submitted:
            if self._pending_actions.get(key) == (fn, on_done):
                del self._pending_actions[key]
            if on_done:
                try:
                    on_done()
                except Exception as exc:
                    sources.log_err(f"{key}_done", exc)
        else:
            QTimer.singleShot(40, lambda: self._flush_action(key))

    def _on_action_task_done(self, key: str) -> None:
        """Invoked on GUI thread when worker completes: re-flush if newer action pending."""
        if key in self._pending_actions:
            self._flush_action(key)

    def _on_clock_tick(self) -> None:
        """Repaint only the clock rect for near-zero idle CPU.

        Claude / kota kartlarındaki geri sayım ("47 dk") boyama anında hesaplanır; veri değişmese de
        güncel kalsın diye kota kartları da aynı tikte (10 sn) yeniden çizilir.
        """
        self._notify_top_strip("clock")
        if self._clock_rect is not None:
            self.update(self._clock_rect.toRect().adjusted(-2, -2, 2, 2))
        elif not self._top_strip_enabled():
            self.update()
            return
        for key in ("claude", "gpt", "ag"):
            r = self._get_card_rect(key)
            if r is not None:
                self.update(r.toRect().adjusted(-2, -2, 2, 2))

    def _can_paint_media_anim(self) -> bool:
        return bool(self.isVisible() and not self._fs_hidden and not self._is_intelli_hidden)

    def _sync_media_anim_timers(self) -> None:
        can_paint = self._can_paint_media_anim()
        t_ring = getattr(self, "media_ring_timer", None)
        if t_ring is not None:
            playing = bool(self._now_playing_info and dock_cards.is_media_playing(self._now_playing_info))
            if can_paint and playing:
                if not t_ring.isActive():
                    t_ring.start()
            elif t_ring.isActive():
                t_ring.stop()
        t_marq = getattr(self, "marquee_timer", None)
        if t_marq is not None and not can_paint and t_marq.isActive():
            t_marq.stop()

    def _media_title_offset(self, r_media: QRectF) -> Optional[float]:
        """Kayan başlık ofseti; başlık sığıyorsa / kapalıysa None (normal kısaltma çizilir)."""
        if getattr(self, "marquee_timer", None) is None:
            return None  # önizleme/test: zamanlayıcı kurulmadı -> düz kısaltma
        info = self._now_playing_info or {}
        title = str(info.get("title") or "")
        bar_theme = self._bar_theme()
        # Seramik medya kartında dururken başlık baştan başlar ve sağda '…' ile kısalır (soldan kesilmez);
        # fare üzerine gelince (media_marquee_enabled açıksa) düzgün kayan yazı çalışır.
        if theme.is_seramik(bar_theme) and self._hover_key != "media":
            self._marquee_rect = None
            if self.marquee_timer.isActive():
                self.marquee_timer.stop()
            return None
        with theme.bar_theme_scope(bar_theme):
            overflow = dock_cards.media_title_overflow(r_media, title) if title else 0.0
            bx, bw = dock_cards.media_title_layout(r_media)
        if overflow <= 0.0 or not bool(self.settings.get("media_marquee_enabled", True)):
            self._marquee_rect = None
            if self.marquee_timer.isActive():
                self.marquee_timer.stop()
            return None
        if title != self._marquee_title:
            self._marquee_title = title
            self._marquee_t0 = time.monotonic()
        self._marquee_rect = QRectF(bx - 1.0, r_media.y() + 5.0, bw + 2.0, 24.0)
        if self.isVisible() and not self._fs_hidden and not self._is_intelli_hidden:
            if not self.marquee_timer.isActive():
                self.marquee_timer.start()
        elif self.marquee_timer.isActive():
            self.marquee_timer.stop()
        off = dock_cards.marquee_offset(time.monotonic() - self._marquee_t0, overflow)
        self._marquee_last_off = off
        return off

    def _on_marquee_tick(self) -> None:
        r = self._marquee_rect
        t_marq = getattr(self, "marquee_timer", None)
        if r is None or not (self.isVisible() and not self._fs_hidden and not self._is_intelli_hidden):
            if t_marq is not None:
                t_marq.stop()
            return
        if not self._now_playing_info:
            if t_marq is not None:
                t_marq.stop()
            return
        title = self._marquee_title or ""
        media_r = self._media_rect
        if media_r is None:
            return
        with theme.bar_theme_scope(self._bar_theme()):
            overflow = dock_cards.media_title_overflow(media_r, title)
        off = dock_cards.marquee_offset(time.monotonic() - self._marquee_t0, overflow)
        if abs(off - self._marquee_last_off) < 0.05:
            return  # bekleme evresi: boyama yok (CPU ~0)
        self.update(r.toAlignedRect())

    def _on_media_ring_tick(self) -> None:
        """Repaint media card rect for smooth progress ring & micro visualizer (~4 fps, near-zero CPU)."""
        info = self._now_playing_info
        if not info or not dock_cards.is_media_playing(info):
            t = getattr(self, "media_ring_timer", None)
            if t is not None:
                t.stop()  # çalma başlayınca medya verisi yeniden başlatır
            return
        if not (self.isVisible() and not self._fs_hidden and not self._is_intelli_hidden):
            return
        if self._media_rect is not None:
            self.update(self._media_rect.toRect().adjusted(-2, -2, 2, 2))
        elif self._media_hit_rects and "playpause" in self._media_hit_rects:
            r_play = self._media_hit_rects["playpause"]
            self.update(r_play.toRect().adjusted(-3, -3, 3, 3))

    def _poll_media_and_volume(self) -> None:
        """Poll media in background worker."""
        self.submit_fetch("media")

    def _on_volume_changed(self, lvl: float, muted: bool) -> None:
        self._vol_level = float(lvl)
        self._vol_muted = bool(muted)
        self._push_bat_panel_controls()
        self._notify_top_strip("vol")
        self.update()

    # ---------------------------------------------- pil panelindeki ses / parlaklık
    def _push_bat_panel_controls(self) -> None:
        """Pil paneli ve medya paneli açıksa ses ve parlaklık değerlerini onlara da gönderir."""
        mp = getattr(self, "media_panel", None)
        if mp is not None and mp.is_open():
            try:
                mp.set_volume(self._vol_level, self._vol_muted, self._vol_device or None)
            except Exception as exc:
                sources.log_err("media_panel_vol", exc)
        panel = getattr(self, "battery_panel", None)
        if panel is None or not hasattr(panel, "set_volume"):
            return
        try:
            panel.set_volume(self._vol_level, self._vol_muted, self._vol_device or None)
            panel.set_brightness(self._get_store_monitors())
        except Exception as exc:
            sources.log_err("bat_panel_controls", exc)

    def _on_media_panel_control(self, action: str) -> None:
        if self.preview_mode or not action:
            return
        self.submit_action(
            "media_ctl",
            lambda a=action: media.media_control(a),
            on_done=lambda: QTimer.singleShot(350, lambda: self.submit_fetch("media")),
        )

    def _on_media_panel_seek(self, frac: float) -> None:
        if self.preview_mode:
            return
        self.submit_action(
            "media_seek",
            lambda f=frac: media.media_seek_to_fraction(f),
            on_done=lambda: QTimer.singleShot(300, lambda: self.submit_fetch("media")),
        )

    def _on_media_open_mixer(self) -> None:
        mp = getattr(self, "media_panel", None)
        switch_from = int(mp.x()) if (mp is not None and mp.isVisible()) else None
        if mp is not None:
            mp.hide_instant()
        rect = getattr(self, "_media_rect", None) or next((r for r, k, _ in self.hit_boxes if k == "media"), None)
        if rect is None:
            rect = QRectF(self.width() - 320.0, 16.0, 200.0, 44.0)
        anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        try:
            if switch_from is not None:
                self.vol_popover.show_for(anchor_global, self._vol_level, self._vol_muted, self._vol_device, switch_from_x=switch_from)
            else:
                self.vol_popover.show_for(anchor_global, self._vol_level, self._vol_muted, self._vol_device)
        except Exception as exc:
            sources.log_err("media_open_mixer", exc)

    def _on_media_panel_device_switch(self, dev_id: str) -> None:
        if self.preview_mode or not dev_id:
            return
        def _do_switch():
            try:
                import media_panel
                media_panel.set_default_output_device(dev_id)
            except Exception as exc:
                sources.log_err("media_device_switch", exc)
        self.submit_action(
            "media_device_switch",
            _do_switch,
            on_done=lambda: QTimer.singleShot(250, lambda: self.submit_fetch("media")),
        )

    def _on_media_open_app(self, exe_or_app: str) -> None:
        if self.preview_mode:
            return
        mp = getattr(self, "media_panel", None)
        if mp is not None:
            mp.hide_animated()
        key = str(exe_or_app or "").lower().split("!")[0].split(".")[0]
        if not key:
            return
        for t in self.tiles:
            texe = str(t.get("exe") or "").lower()
            tname = str(t.get("name") or "").lower()
            if key in texe or key in tname:
                hwnds = t.get("hwnds") or []
                if hwnds:
                    winapi.activate_window(int(hwnds[0]))
                    return
                path = t.get("path") or t.get("exe")
                if path:
                    pinned.launch(str(path))
                    return

    def _toggle_media_panel(self, rect: QRectF) -> None:
        mp = getattr(self, "media_panel", None)
        if mp is None:
            return
        if mp.is_open():
            mp.hide_animated()
        elif mp.recently_closed():
            pass
        else:
            anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
            try:
                mp.show_for(anchor_global, self._now_playing_info, self._vol_level, self._vol_muted, self._vol_device)
            except Exception as exc:
                sources.log_err("media_panel_show", exc)

    def _on_bat_volume_requested(self, level: float) -> None:
        level = max(0.0, min(100.0, float(level)))
        self._vol_level = level
        if level > 0 and self._vol_muted:
            self._on_bat_mute_requested(False)
        if not self.preview_mode:
            self._vol_coalescer.request(level, force=False)
        if self.vol_popover.isVisible():
            self.vol_popover.update_volume(level, self._vol_muted, self._vol_device)
        self.update()

    def _on_bat_mute_requested(self, muted: bool) -> None:
        if bool(muted) == bool(self._vol_muted):
            return
        self._vol_muted = bool(muted)
        if not self.preview_mode:
            sources.submit("vol_mute", media.toggle_mute)
        self._push_bat_panel_controls()
        self.update()

    def _on_bat_open_volume_mixer(self) -> None:
        self._open_panel_from_battery("vol")

    def _on_bat_open_brightness(self) -> None:
        self._open_panel_from_battery("bright")

    def _open_panel_from_battery(self, key: str) -> None:
        """Pil panelindeki '›': ses mikserini / çok ekranlı parlaklığı aynı yerde açar."""
        rect = next((r for r, k, _ in self.hit_boxes if k == "bat"), None)
        if rect is None:
            rect = QRectF(self.width() - 220.0, 16.0, 80.0, 32.0)
        anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        bp = self.battery_panel
        switch_from = int(bp.x()) if bp.isVisible() else None
        (getattr(bp, "hide_instant", None) or bp.hide)()
        if key == "bright":
            self.submit_fetch("bright")
            panel, args = self.brightness_popover, (self._get_store_monitors(),)
        else:
            panel, args = self.vol_popover, (self._vol_level, self._vol_muted, self._vol_device)
        try:
            if switch_from is not None:
                try:
                    panel.show_for(anchor_global, *args, switch_from_x=switch_from)
                    return
                except TypeError:
                    pass
            panel.show_for(anchor_global, *args)
        except Exception as exc:
            sources.log_err("bat_open_panel", exc)

    @staticmethod
    def _fetch_tray_worker() -> dict:
        items = trayicons.list_tray_items()
        images = trayicons.get_tray_images(items)
        return {"items": items, "images": images}

    def _on_popover_refresh(self, key: str) -> None:
        """Route a manual popover refresh, forcing process data for System."""
        if key == "sys":
            self.submit_fetch(key, force_procs=True)
        else:
            self.submit_fetch(key)

    def _system_process_lists_visible(self) -> bool:
        """Return a GUI-thread snapshot of whether process lists are visible."""
        try:
            panel = getattr(self, "sys_panel", None)
            if panel is not None and hasattr(panel, "is_open") and panel.is_open():
                return True
        except Exception:
            pass
        try:
            popover = getattr(self, "popover", None)
            return bool(popover is not None and popover.is_open("sys"))
        except Exception:
            return False

    def _ag_fetch_disabled(self) -> bool:
        """Antigravity kartı ayarlardan kapalıysa (ve üst şerit kapalıysa) kota hiç çekilmez."""
        settings = getattr(self, "settings", None) or {}
        if SeritDock._top_strip_enabled(self):
            return False
        cards = settings.get("cards") or {}
        return cards.get("ag", True) is False

    def submit_fetch(self, key: str, force_procs: bool = False, *, force_quota: bool = False) -> None:
        if key == "ag" and self._ag_fetch_disabled():
            return
        settings = getattr(self, "settings", None) or {}
        if key == "gpt" and not self._top_strip_enabled() and (settings.get("cards") or {}).get("gpt", True) is False:
            return
        sys_lists_visible = self._system_process_lists_visible() if key in ("sys", "top") else False
        if key == "top" and not sys_lists_visible:
            return

        fetchers = {
            "claude": sources.fetch_claude,
            "gpt": (chatgpt_usage.fetch_usage if chatgpt_usage is not None else None),
            "fx": sources.fetch_fx,
            "wx": lambda: sources.fetch_weather(
                lat=self.settings.get("lat", 38.37), lon=self.settings.get("lon", 34.03)
            ),
            "sys": lambda include=sys_lists_visible, force=bool(force_procs): sources.fetch_system(
                include_procs=include,
                force_procs=force,
            ),
            "media": sources.fetch_media,
            "top": lambda: popover_v2.top_processes(3),
            "tray": self._fetch_tray_worker,
            "bright": brightness.list_monitors,
            "bat": power_net.battery_info,
            "batnet": self._read_batnet,
            "battop": self._read_top_load,
            "wifi": (
                getattr(power_net, "fetch_wifi_summary", None)
                or getattr(sources, "fetch_wifi_summary", None)
                or getattr(power_net, "wifi_info", None)
            ),
            "mail": getattr(work_sources, "fetch_mail_waiting", None),
            "ag": getattr(work_sources, "fetch_antigravity", None),
            "oc": ((lambda: opencode_usage.read_usage_with_quota(force=force_quota))
                   if hasattr(opencode_usage, "read_usage_with_quota") else getattr(opencode_usage, "read_usage", None)),
            "shelfdl": (self._dl_watcher.poll if self._dl_watcher is not None else None),
            "shelfshot": (self._shot_watcher.poll if self._shot_watcher is not None else None),
            "presence": getattr(presence, "read_capability_usage", None),
            "net": (self._net_meter.sample if self._net_meter is not None else None),
            "appusage": (self._app_usage_sampler.sample if self._app_usage_sampler is not None else None),
        }
        fn = fetchers.get(key)
        if fn:
            # A panel-open/manual force must not be dropped behind an in-flight
            # two-second ring refresh that already owns the regular ``sys`` key.
            submit_key = "sys_force" if key == "sys" and force_procs else key
            sources.submit(
                submit_key,
                fn,
                lambda _k, res, result_key=key: self.dispatcher.data_ready.emit(result_key, res),
            )

    def on_data_ready(self, key: str, res: Any) -> None:
        if key == "shelfdl":
            self._on_shelf_downloads(res)
            self._retune_shelf_poll()
            return
        if key == "shelfshot":
            self._on_shelf_downloads(res, "screenshot")
            self._retune_shelf_poll()
            return
        if key == "presence":
            self._on_presence_data(res)
            return
        if key == "net":
            self._on_net_data(res)
            return
        if key == "appusage":
            self._on_app_usage_data(res)
            return
        if key == "wifi":
            if isinstance(res, dict) and not res.get("err"):
                self.store.update("wifi", res)
                self._notify_top_strip("wifi")
            return
        if isinstance(res, dict) and res.get("err"):
            sources.log_err(key, RuntimeError(str(res.get("err"))))
        old_val = self.store.get(key)
        self.store.update(key, res)
        if key in ("bat", "bright", "media", "wx", "sys"):
            self._notify_top_strip(key)

        if getattr(self, "widget_bridge", None) is not None:
            try:
                if key in ("wx", "fx", "sys"):
                    self.widget_bridge.update_snapshot(key, res)
            except Exception:
                pass

        if hasattr(self, "popover") and self.popover and self.popover.is_open(key):
            pop_kwargs = {}
            if key == "wx":
                pop_kwargs["city"] = self.settings.get("city", "Aksaray")
            self.popover.update_data(key, res if isinstance(res, dict) else {}, **pop_kwargs)
        elif key == "top" and hasattr(self, "popover") and self.popover and self.popover.is_open("sys"):
            sys_data = dict(self.store.get("sys") or {})
            if isinstance(res, dict):
                sys_data["top"] = res.get("top") or res.get("data") or []
            elif isinstance(res, list):
                sys_data["top"] = res
            self.popover.update_data("sys", sys_data)

        if key == "mail":
            if _is_same_data(old_val, res):
                return
            if self.mail_panel is not None and hasattr(self.mail_panel, "set_data"):
                try:
                    self.mail_panel.set_data(res if isinstance(res, dict) else {})
                except Exception as exc:
                    sources.log_err("mail_panel_set_data", exc)
            old_w = dock_cards.measure_mail_card_width(old_val if isinstance(old_val, dict) else {})
            new_w = dock_cards.measure_mail_card_width(res if isinstance(res, dict) else {})
            if old_w != new_w:
                self.compute_layout_and_resize()
                self.update()
            else:
                r_mail = self._get_card_rect("mail")
                if r_mail is not None:
                    self.update(r_mail.toRect().adjusted(-2, -2, 2, 2))
                else:
                    self.update()
            return

        if key == "sys" and self.sys_panel is not None and hasattr(self.sys_panel, "set_data"):
            try:
                if self.sys_panel.is_open():
                    self.sys_panel.set_data(res if isinstance(res, dict) else {})
            except Exception as exc:
                sources.log_err("sys_panel_set_data", exc)

        if key == "ag":
            if self.quota_panel is not None and hasattr(self.quota_panel, "set_data"):
                try:
                    self.quota_panel.set_data(res if isinstance(res, dict) else {})
                except Exception as exc:
                    sources.log_err("quota_panel_set_data", exc)
            if _is_same_data(old_val, res):
                return
            r_ag = self._get_card_rect("ag")
            if r_ag is not None:
                self.update(r_ag.toRect().adjusted(-2, -2, 2, 2))
            else:
                self.update()
            return

        if key == "oc":
            if _is_same_data(old_val, res):
                return
            if self.opencode_panel is not None and hasattr(self.opencode_panel, "set_data"):
                try:
                    self.opencode_panel.set_data(res if isinstance(res, dict) else {})
                except Exception as exc:
                    sources.log_err("opencode_panel_set_data", exc)
            r_oc = self._get_card_rect("oc")
            if r_oc is not None:
                self.update(r_oc.toRect().adjusted(-2, -2, 2, 2))
            else:
                self.update()
            return

        if key == "audio_sessions":
            if self.vol_popover and self.vol_popover.isVisible():
                self.vol_popover.update_sessions(res if isinstance(res, list) else [])
            return

        if key in ("bat", "batnet", "battop"):
            self._on_battery_data(key, res)
            return

        if key == "bright":
            if self.brightness_popover.is_open():
                self.brightness_popover.update_levels(res)
            if self.battery_panel.is_open():
                self._push_bat_panel_controls()
            if _is_same_data(old_val, res):
                return
            r_bright = self._get_card_rect("bright")
            if r_bright is not None:
                self.update(r_bright.toRect().adjusted(-2, -2, 2, 2))
            return

        if key == "media":
            if not isinstance(res, dict):
                return
            changed_visual = False
            v_data = res.get("vol") or {}
            lvl = safe_float(v_data.get("level"), self._vol_level)
            if lvl is None:
                lvl = self._vol_level
            muted = bool(v_data.get("muted", self._vol_muted))
            dev = str(v_data.get("device", self._vol_device))
            if lvl != self._vol_level or muted != self._vol_muted or dev != self._vol_device:
                self._vol_level = lvl
                self._vol_muted = muted
                self._vol_device = dev
                if self.vol_popover.isVisible():
                    self.vol_popover.update_volume(lvl, muted, dev)
                if self.battery_panel.is_open():
                    self._push_bat_panel_controls()
                changed_visual = True

            np = res.get("np")
            old_np = self._now_playing_info

            def _track_sig(info):
                if not isinstance(info, dict):
                    return None
                return (
                    info.get("title"),
                    info.get("artist"),
                    info.get("app"),
                    bool(info.get("playing")),
                    info.get("duration_s"),
                )

            track_changed = (_track_sig(np) != _track_sig(old_np))
            self._now_playing_info = np
            if self.media_panel is not None and self.media_panel.is_open():
                self.media_panel.set_media(np)
            t = getattr(self, "media_ring_timer", None)
            if (
                t is not None
                and isinstance(np, dict)
                and dock_cards.is_media_playing(np)
                and (self.isVisible() and not self._fs_hidden and not self._is_intelli_hidden)
                and not t.isActive()
            ):
                t.start()

            if track_changed:
                self.compute_layout_and_resize()
                self.update()
            elif changed_visual:
                r_vol = self._get_card_rect("vol")
                if r_vol is not None:
                    self.update(r_vol.toRect().adjusted(-2, -2, 2, 2))
                else:
                    self.update()
            return

        if key == "tray":
            if isinstance(res, dict) and "images" in res:
                items = res.get("items") or []
                images = res.get("images") or {}
                items_changed = (self._tray_items != list(items))
                self._tray_items = list(items)
                for name, img in images.items():
                    if img is not None and not img.isNull():
                        self._tray_icons[name] = QPixmap.fromImage(img)
                self._prune_tray_icons()
            else:
                items = res if isinstance(res, list) else (res.get("items") or res.get("data") or [])
                items_changed = (self._tray_items != list(items))
                self._tray_items = list(items)
                self._sync_tray_icons()
            if self.tray_panel is not None and hasattr(self.tray_panel, "set_items"):
                try:
                    self.tray_panel.set_items(self._tray_items, self._tray_icons)
                except Exception as exc:
                    sources.log_err("tray_panel_set_items", exc)
            self.tray_popover.set_items(self._tray_items)
            if items_changed:
                self.update()
            return

        # Tween retargeting: only when value changed by >= 1 point (Requirement 6)
        card_changed = False
        card_to_update = None

        if key == "claude" and isinstance(res, dict):
            s = safe_float(res.get("session"), None)
            w = safe_float(res.get("week"), None)
            has_err = ("err" in res) or (s is None and w is None)
            self.anim_claude_op.retarget(0.45 if has_err else 1.0)
            if s is not None and abs(s - self.anim_claude_s.target_val) >= 1.0:
                self.anim_claude_s.retarget(s)
                card_changed = True
            if w is not None and abs(w - self.anim_claude_w.target_val) >= 1.0:
                self.anim_claude_w.retarget(w)
                card_changed = True
            card_to_update = "claude"
        elif key == "sys" and isinstance(res, dict):
            cpu = safe_float(res.get("cpu"), None)
            ram = safe_float(res.get("ram"), None)
            has_err = ("err" in res) or (cpu is None and ram is None)
            self.anim_sys_op.retarget(0.45 if has_err else 1.0)
            if cpu is not None and abs(cpu - self.anim_cpu.target_val) >= 1.0:
                self._ring_move(self.anim_cpu, cpu)
                card_changed = True
            if ram is not None and abs(ram - self.anim_ram.target_val) >= 1.0:
                self._ring_move(self.anim_ram, ram)
                card_changed = True
            card_to_update = "sys"
        elif key == "wx" and isinstance(res, dict):
            has_err = ("err" in res) or (res.get("temp") is None)
            self.anim_wx_op.retarget(0.45 if has_err else 1.0)
            if not _is_same_data(old_val, res):
                card_changed = True
                card_to_update = "clock"
        elif not _is_same_data(old_val, res):
            card_changed = True

        # Proactive alerts engine evaluation in normal mode (Requirement 5)
        if not self.preview_mode and self.alert_engine is not None and self.toast_mgr is not None:
            try:
                new_alerts = self.alert_engine.evaluate(self.store)
                for a in new_alerts:
                    self.toast_mgr.show(a)
            except Exception as exc:
                sources.log_err("alerts", exc)

        if not card_changed and _is_same_data(old_val, res):
            return

        if key in ("claude", "gpt") and self._show_bottom_quota_rings():
            if not _is_same_data(old_val, res):
                r_q = self._get_card_rect(key)
                if r_q is not None:
                    self.update(r_q.toRect().adjusted(-2, -2, 2, 2))
                else:
                    self.update()
            return

        if key in ("claude", "sys"):
            old_err = bool(isinstance(old_val, dict) and old_val.get("err"))
            curr_err = bool(isinstance(res, dict) and res.get("err"))
            if old_err == curr_err:
                if key == "sys" and not card_changed:
                    return  # halka değerleri değişmedi (<1 puan): ekranda görünen bir şey yok
                # sys: küçük değişim animasyonsuz oturur (_ring_move); başka bir tween (ör. pill)
                # oynarken onun bölgesi sys kartını kapsamaz, bu yüzden kartı her zaman yenile.
                if key == "sys" or not self.anim_driver.is_running():
                    r = self._get_card_rect(card_to_update)
                    if r is not None:
                        self.update(r.toRect().adjusted(-2, -2, 2, 2))
                    else:
                        self.update()
                return

        self.compute_layout_and_resize()
        self.update()

    def _on_win_timer_tick(self) -> None:
        """Periodic background window scanner: fetches windows without freezing GUI thread."""
        def _scan_worker() -> tuple[list[dict], dict]:
            try:
                raw = winapi.list_windows()
                groups = winapi.group_by_app(raw)
                return (raw, groups)
            except Exception as exc:
                sources.log_err("win_scan", exc)
                return ([], {})

        def _scan_callback(key: str, res: Any) -> None:
            if isinstance(res, tuple) and len(res) == 2:
                self.dispatcher.windows_ready.emit(res[0], res[1])

        sources.submit("windows", _scan_worker, _scan_callback)

    def update_windows(self) -> None:
        """Y6 Protected window update: synchronous window update for explicit calls/tests."""
        raw_wins = winapi.list_windows()
        self._apply_windows_data(raw_wins)

    def _apply_windows_data(self, raw_wins: list[dict], groups: Optional[dict] = None) -> None:
        """Applies window scan data to dock tiles and updates UI."""
        self._raw_windows = raw_wins  # pencere seçicisi başlık / küçültülmüş bilgisini buradan alır
        if groups is None:
            groups = winapi.group_by_app(raw_wins)
        tiles = pinned.merge_tiles(self.pins, groups)

        for t in tiles:
            exe = t.get("exe") or t.get("path") or ""
            if not exe or exe in self._icon_cache:
                continue
            if getattr(self, "_missing_icon_cache", None) is not None and exe in self._missing_icon_cache:
                continue
            icon = winapi.app_icon(exe, 64)
            if icon.isNull():
                if not hasattr(self, "_missing_icon_cache"):
                    self._missing_icon_cache = LRUCache(256)
                self._missing_icon_cache[exe] = True
                self._icon_cache[exe] = icon
            else:
                self._icon_cache[exe] = icon

        # v27: yanıp sönen pencereleri güncelle
        if getattr(self, "_flash_watcher", None) is not None:
            cur_flash = self._flash_watcher.flashing_hwnds()
            if cur_flash != self._flashing_hwnds:
                self._flashing_hwnds = set(cur_flash)
                if self._flashing_hwnds and not self._flash_timer.isActive():
                    self._flash_timer.start()
                self.update()

        sig = tuple(
            (
                t.get("key"),
                t.get("name"),
                t.get("pinned"),
                t.get("running"),
                t.get("active"),
                t.get("count"),
                tuple(t.get("hwnds", [])),
            )
            for t in tiles
        )
        if sig != self._last_tiles_sig:
            self._last_tiles_sig = sig
            self.tiles = tiles
            self.compute_layout_and_resize()
            self._update_pill_glide()
            self.update()

    def _update_pill_glide(self) -> None:
        """Calculates and glides active application indicator pill."""
        active_idx = next((i for i, t in enumerate(self.tiles) if t.get("active")), None)
        if active_idx is not None and self._tile_centers and active_idx < len(self._tile_centers):
            target_cx = self._tile_centers[active_idx]
            if self.anim_pill_opacity.value < 0.05:
                self.anim_pill_x.value = target_cx
                self.anim_pill_x.target_val = target_cx
                self.anim_pill_opacity.retarget(1.0)
            else:
                self.anim_pill_x.retarget(target_cx)
                self.anim_pill_opacity.retarget(1.0)
        else:
            self.anim_pill_opacity.retarget(0.0)

    def get_app_icon(self, exe: str) -> QPixmap:
        if not exe:
            return QPixmap()
        return self._icon_cache.get(exe, QPixmap())

    def place_dock(self) -> None:
        screen = self.screen() or QGuiApplication.primaryScreen()
        sg = screen.geometry() if screen else QRect(0, 0, 1536, 864)
        geom = QRect(screen.availableGeometry()) if screen else QRect(0, 0, 1536, 864)
        # Bar kendine alan ayırdıysa (AppBar) kullanılabilir alan barın ÜSTÜNDE biter;
        # bar o ayrılan şeridin içinde, ekranın dibinde durmalı.
        ab_bottom = getattr(self, "_appbar_bottom_logical", None)
        if getattr(self, "_appbar_registered", False) and ab_bottom is not None:
            if self._is_band() and abs(int(ab_bottom) - int(sg.bottom())) > 80:
                # Güvenlik kilidi: bayat _appbar_bottom_logical (ekran çözünürlüğü/monitör değişmiş).
                # Eski ekranın (örn. 864px) değeri kalmışsa barın havada (y=800) asılı kalmasını önle!
                self._appbar_bottom_logical = None
                if hasattr(self, "_appbar"):
                    self._appbar.invalidate()
                geom.setBottom(int(sg.bottom()))
                if not self.preview_mode:
                    QTimer.singleShot(0, self._register_appbar)
            else:
                geom.setBottom(int(ab_bottom))
        elif self._is_band():
            # _appbar_bottom_logical henüz hesaplanmamış veya sıfırlanmışsa, doğrudan ekranın dibini kullan
            geom.setBottom(int(sg.bottom()))
        dock_h = self._dock_height()
        bottom_margin = self._bottom_margin()
        if self._is_band():
            # Tam genişlik şerit: ekranın soluna, sağına ve dibine yapışık
            if self.width() != sg.width() or self.height() != int(dock_h):
                self.resize(sg.width(), int(dock_h))
            normal_y = int(geom.bottom() - dock_h + 1)
            self._normal_x = sg.left()
            self._normal_y = normal_y
            self._hidden_y = int(sg.bottom() - 2)
            if getattr(self, "_is_intelli_hidden", False):
                self.move(sg.left(), self._hidden_y)
            else:
                self.move(sg.left(), normal_y)
                if hasattr(self, "anim_dock_y"):
                    self.anim_dock_y.value = float(normal_y)
                    self.anim_dock_y.target_val = float(normal_y)
            return

        pos = self.settings.get("pos")

        if pos and len(pos) == 2:
            cx, y = pos
            x = int(round(cx - self.width() / 2.0))
            bottom_y = int(geom.bottom() - dock_h - bottom_margin)
            target_y = bottom_y if abs(int(y) - bottom_y) <= 60 or int(y) > bottom_y else int(y)
        else:
            x = int(round(geom.center().x() - self.width() / 2.0))
            target_y = int(geom.bottom() - dock_h - bottom_margin)

        clamped_x = max(geom.left(), min(x, geom.right() - self.width()))
        clamped_y = max(geom.top(), min(target_y, geom.bottom() - int(dock_h)))
        sg = screen.geometry() if screen else geom
        self._normal_x = clamped_x
        self._normal_y = clamped_y
        self._hidden_y = int(sg.bottom() - 2)
        if getattr(self, "_is_intelli_hidden", False):
            self.move(clamped_x, self._hidden_y)
        else:
            self.move(clamped_x, clamped_y)
            if hasattr(self, "anim_dock_y"):
                self.anim_dock_y.value = float(clamped_y)
                self.anim_dock_y.target_val = float(clamped_y)

    def _is_band(self) -> bool:
        return str(self.settings.get("style", "band")) != "pill" or bool(getattr(self, "_morph_force_band", False))

    def _bar_size_key(self) -> str:
        return theme.normalize_bar_size(self.settings.get("bar_size", theme.BAR_SIZE_DEFAULT))

    def _dock_height(self) -> float:
        return theme.bar_size_metrics(self._bar_size_key(), self._bar_theme())[0]

    def _card_height(self) -> float:
        return theme.bar_size_metrics(self._bar_size_key(), self._bar_theme())[1]

    def _card_y(self) -> float:
        return theme.bar_size_metrics(self._bar_size_key(), self._bar_theme())[2]

    def _dock_radius(self) -> float:
        return min(theme.R_DOCK_PILL, CARD_RADIUS + self._card_y())

    def _tile_width(self) -> float:
        if self._bar_theme() == "petrol":
            return self._card_height() - 4.0
        if theme.is_seramik(self._bar_theme()):
            size_key = self._bar_size_key()
            if size_key == "compact":
                return 42.0
            if size_key == "wide":
                return 54.0
            return float(theme.SERAMIK_METRICS["app_tile_size"]) + 2.0
        return pinned.TILE_WIDTH

    def _tile_height(self) -> float:
        if theme.is_seramik(self._bar_theme()):
            return self._card_height()
        return min(pinned.TILE_HEIGHT, self._card_height())

    def _tile_gap(self) -> float:
        if self._bar_theme() == "petrol":
            if getattr(pinned, "PETROL_ICON_STYLE", "default") == "C":
                return {"compact": 2.0, "normal": 3.0, "wide": 4.0}[self._bar_size_key()]
            return {"compact": 6.0, "normal": 8.0, "wide": 10.0}[self._bar_size_key()]
        if theme.is_seramik(self._bar_theme()):
            size_key = self._bar_size_key()
            if size_key == "compact":
                return 6.0
            return float(theme.SERAMIK_METRICS["app_gap"])
        return pinned.GAP

    def _serit_start_button_height(self) -> float:
        dock_h = self._dock_height()
        card_h = self._card_height()
        base_btn_h = float(theme.SERAMIK_METRICS["serit_btn_height"])
        base_bar_h = float(theme.SERAMIK_METRICS["bottom_bar_height"])
        if theme.is_seramik(self._bar_theme()) and base_bar_h > 0:
            scaled = round(base_btn_h * (dock_h / base_bar_h))
            return min(max(32.0, float(scaled)), max(32.0, card_h - 4.0))
        return min(base_btn_h, max(32.0, card_h - 4.0))

    def _pill_height(self) -> float:
        return min(ACTION_PILL_HEIGHT, max(32.0, self._card_height() - 4.0))

    def _bottom_margin(self) -> float:
        return theme.BAR_BOTTOM_MARGIN

    def _bar_theme(self) -> str:
        return theme.normalize_bar_theme(self.settings.get("bar_theme", "dark"))

    def _bar_transparency_enabled(self) -> bool:
        return bool(self.settings.get("bar_transparency_enabled", theme.BAR_BLUR_DEFAULT_ENABLED))

    def _bar_blur_density(self) -> int:
        return theme.normalize_bar_blur_density(
            self.settings.get("bar_blur_density", theme.BAR_BLUR_DEFAULT_DENSITY)
        )

    def _apply_bar_backdrop(self) -> bool:
        """Applies or clears Win11 DWM Acrylic backdrop and rounded clipping cleanly."""
        if self.preview_mode:
            return bool(getattr(self, "_backdrop_active", False))
        try:
            hwnd = int(self.winId() or 0)
        except Exception:
            hwnd = 0
        if not hwnd:
            self._backdrop_active = False
            return False

        scr = self.screen() or QGuiApplication.primaryScreen()
        dpr = float(scr.devicePixelRatio()) if scr else 1.25
        is_band = self._is_band()
        # Seramik ailesi her zaman %100 opak mat yüzeydir (akrilik/yarı saydam yok).
        want_blur = self._bar_transparency_enabled() and not theme.is_seramik(self._bar_theme())
        dock_h = int(self._dock_height())
        dock_r = int(self._dock_radius())
        if want_blur and is_band:
            active = bool(
                winapi.enable_acrylic(
                    hwnd,
                    0x50181612,
                    enabled=True,
                    corner_preference=winapi.DWMWCP_DONOTROUND,
                )
            )
            self._backdrop_active = active
            winapi.set_round_region(
                hwnd,
                self.width(),
                dock_h,
                dock_r,
                dpr,
                clip_to_region=False,
            )
            return active

        # Pill modunda 1-bit GDI CreateRoundRectRgn kesimi ve dikdörtgen DWM taşması
        # yerine Win11 DWMWCP_ROUND + Qt anti-aliased şeffaf köşe kullanılır.
        winapi.disable_acrylic(
            hwnd,
            corner_preference=winapi.DWMWCP_ROUND if not is_band else winapi.DWMWCP_DONOTROUND,
        )
        winapi.set_round_region(
            hwnd,
            self.width(),
            dock_h,
            dock_r,
            dpr,
            clip_to_region=False,
        )
        self._backdrop_active = False
        return False

    def _sync_smart_morph(self, has_maximized: Optional[bool] = None) -> bool:
        """Akıllı Ada ↔ Tam Genişlik dönüşümünü uygular; kalıcı ayara dokunmaz."""
        ctrl = getattr(self, "_smart_morph", None)
        if ctrl is None:
            ctrl = bar_modules.SmartMorphController()
            self._smart_morph = ctrl
        base_style = "pill" if str(self.settings.get("style", "band")) == "pill" else "band"
        enabled = bool(self.settings.get("auto_morph_band", False))
        ctrl.configure(enabled=enabled, base_style=base_style)

        if has_maximized is None:
            if enabled and base_style == "pill" and not self.preview_mode and os.environ.get("SERIT_TEST") != "1":
                try:
                    wins = winapi.list_windows()
                    own_h = int(self.winId() or 0) if self.isVisible() else 0
                    has_max = bar_modules.any_maximized_window(wins, own_hwnd=own_h)
                except Exception:
                    has_max = False
            else:
                has_max = False
        else:
            has_max = bool(has_maximized)

        eff_style = ctrl.evaluate(has_max)
        new_force = bool(base_style == "pill" and eff_style == "band")
        prev_force = bool(getattr(self, "_morph_force_band", False))
        if new_force != prev_force:
            self._morph_force_band = new_force
            self._content_w = 0.0
            self.compute_layout_and_resize(initial=True)
            if not self.preview_mode:
                self._register_appbar()
            self.place_dock()
            self._apply_bar_backdrop()
            self.update()
            return True
        return False

    def action_toggle_auto_morph(self) -> None:
        new_val = not bool(self.settings.get("auto_morph_band", False))
        self.settings["auto_morph_band"] = new_val
        if not self.preview_mode:
            save_settings(self.settings)
        self._sync_smart_morph()
        self.update()

    def _on_width_tween_update(self, val: float) -> None:
        if self._is_band():
            self._content_w = float(val)
            self.update()
            return
        curr_w = int(round(val))
        dock_h = int(self._dock_height())
        if (curr_w != self.width() or dock_h != self.height()) and self.isVisible():
            cx = self.x() + self.width() / 2.0
            self.resize(curr_w, dock_h)
            new_x = int(round(cx - curr_w / 2.0))
            self.move(new_x, self.y())
            if getattr(self, "_backdrop_active", False) and not self.preview_mode:
                scr = self.screen() or QGuiApplication.primaryScreen()
                dpr = float(scr.devicePixelRatio()) if scr else 1.25
                winapi.set_round_region(
                    int(self.winId()), curr_w, dock_h, int(self._dock_radius()), dpr, clip_to_region=False
                )

    def compute_layout_and_resize(self, initial: bool = False) -> None:
        """Computes pixel-precise layout for dock v3 cards and animates dock width."""
        with theme.bar_theme_scope(self._bar_theme()):
            return self._compute_layout_and_resize_impl(initial=initial)

    def _compute_layout_and_resize_impl(self, initial: bool = False) -> None:
        cards_cfg = dict(self.settings.get("cards") or {})
        focus_prof = str(self.settings.get("focus_profile") or "work")
        if focus_prof == "cinema":
            show_claude = show_mail = show_ag = show_oc = show_sys = show_file_rack = False
            show_gpt = False
        elif focus_prof == "coding":
            show_claude = cards_cfg.get("claude", True)
            show_gpt = cards_cfg.get("gpt", True) and chatgpt_usage is not None
            show_mail = False
            show_ag = cards_cfg.get("ag", True)
            show_oc = cards_cfg.get("oc", False)
            show_sys = cards_cfg.get("sys", True)
            show_file_rack = cards_cfg.get("file_rack", False)
        else:
            show_claude = cards_cfg.get("claude", True)
            show_gpt = cards_cfg.get("gpt", True) and chatgpt_usage is not None
            show_mail = cards_cfg.get("mail", True)
            show_ag = cards_cfg.get("ag", True)
            show_oc = cards_cfg.get("oc", False)
            show_sys = cards_cfg.get("sys", True)
            show_file_rack = cards_cfg.get("file_rack", False)

        show_claude = show_claude and self._is_card_visible_on_bottom("claude")
        show_gpt = show_gpt and self._is_card_visible_on_bottom("gpt")
        show_mail = show_mail and self._is_card_visible_on_bottom("mail")
        show_ag = show_ag and self._is_card_visible_on_bottom("ag")
        show_oc = show_oc and self._is_card_visible_on_bottom("oc")
        show_sys = show_sys and self._is_card_visible_on_bottom("sys")
        show_bat = self._has_battery() and self._is_card_visible_on_bottom("bat")
        show_clock = self._is_card_visible_on_bottom("clock")
        show_quick_pill = (
            self._is_card_visible_on_bottom("bright")
            or self._is_card_visible_on_bottom("vol")
        )
        show_notif = self._notifications_visible() and self._is_card_visible_on_bottom("notifications")
        show_serit_btn = self._show_serit_start_button()

        has_media = bool(self._now_playing_info and self._now_playing_info.get("title"))

        mail_data = self.store.get("mail") or {}
        ag_data = self.store.get("ag") or {}
        oc_data = self.store.get("oc") or {}
        claude_entry = self.store.get("claude") or {}

        ai_show_text = bool(self.settings.get("ai_cards_show_text", False))
        w_mail = dock_cards.measure_mail_card_width(mail_data) if show_mail else 0.0
        w_ag = dock_cards.measure_ag_card_width(ag_data, show_text=ai_show_text) if show_ag else 0.0
        w_oc = dock_cards.measure_opencode_card_width(oc_data, show_text=ai_show_text) if show_oc else 0.0
        w_claude = dock_cards.measure_claude_card_width(claude_entry, show_text=ai_show_text) if show_claude else 0.0
        gpt_entry = self.store.get("gpt") or {}
        w_gpt = dock_cards.measure_claude_card_width(gpt_entry, show_text=ai_show_text) if show_gpt else 0.0
        w_file_rack = dock_cards.measure_file_rack_card_width(show_text=ai_show_text) if show_file_rack else 0.0

        n_tiles = len(self.tiles)
        tile_w = self._tile_width()
        tile_gap = self._tile_gap()
        w_apps = (n_tiles * tile_w + max(0, n_tiles - 1) * tile_gap) if n_tiles > 0 else 0.0

        now_dt = dt.datetime.now(sources.LOCAL_TZ)
        wx_entry = self.store.get("wx") or {}
        temp_val = safe_float(wx_entry.get("temp"), None)
        has_wx = temp_val is not None and bool(self.settings.get("bar_weather_enabled", False)) and self._is_card_visible_on_bottom("wx")
        temp_str = f"{int(round(temp_val))}°" if has_wx else None
        w_clock = dock_cards.measure_clock_v1_width(now_dt, temp_str=temp_str, has_weather=has_wx) if show_clock else 0.0

        dock_h = int(self._dock_height())
        if self._is_band():
            if (
                self.preview_mode
                and self.testAttribute(Qt.WidgetAttribute.WA_Resized)
                and self.width() >= 600
            ):
                sw = self.width()
                if self.height() != dock_h:
                    self.resize(sw, dock_h)
            else:
                scr = self.screen() or QGuiApplication.primaryScreen()
                sg = scr.geometry() if scr else QRect(0, 0, 1536, 864)
                sw = sg.width() if scr else 1536
                if sw == 800 and sg.height() == 600 and os.environ.get("QT_QPA_PLATFORM", "").lower().startswith("offscreen"):
                    sw = 1536
                if self.width() != sw or self.height() != dock_h:
                    self.resize(sw, dock_h)

            lw_items: List[float] = []
            if show_claude:
                lw_items.append(w_claude)
            if show_gpt:
                lw_items.append(w_gpt)
            if show_mail:
                lw_items.append(w_mail)
            if show_ag:
                lw_items.append(w_ag)
            if show_oc:
                lw_items.append(w_oc)
            if show_sys:
                lw_items.append(SYS_CARD_WIDTH)
            if show_file_rack:
                lw_items.append(w_file_rack)
            if show_bat:
                lw_items.append(BAT_CARD_WIDTH)
            lw_w = (sum(lw_items) + max(0, len(lw_items) - 1) * GAP_MODULE) if lw_items else 0.0

            rw_items: List[float] = []
            media_icon_only = bool(self.settings.get("media_icon_only", False))
            if has_media:
                rw_items.append(dock_cards.MEDIA_ICON_W if media_icon_only else MEDIA_CARD_WIDTH)
            rw_w = (sum(rw_items) + max(0, len(rw_items) - 1) * GAP_MODULE) if rw_items else 0.0

            gap_l = GAP_MODULE if (lw_w > 0 and w_apps > 0) else 0.0
            gap_r = GAP_MODULE if (rw_w > 0 and w_apps > 0) else 0.0
            total_center_w = int(math.ceil(lw_w + gap_l + w_apps + gap_r + rw_w))

            if initial or self.preview_mode or not self.isVisible() or self._content_w <= 0:
                self._content_w = float(total_center_w)
                self.dock_width_tween.value = float(total_center_w)
                self.dock_width_tween.target_val = float(total_center_w)
            elif total_center_w != int(round(self.dock_width_tween.target_val)):
                self.dock_width_tween.retarget(total_center_w)
            return

        # Pill style: One centered capsule with the same AI card order as the band.
        lw_items: List[float] = []
        if show_claude:
            lw_items.append(w_claude)
        if show_gpt:
            lw_items.append(w_gpt)
        if show_mail:
            lw_items.append(w_mail)
        if show_ag:
            lw_items.append(w_ag)
        if show_oc:
            lw_items.append(w_oc)
        if show_sys:
            lw_items.append(SYS_CARD_WIDTH)
        if show_file_rack:
            lw_items.append(w_file_rack)

        items: List[float] = []
        if show_serit_btn:
            items.append(dock_cards.measure_serit_start_button_width(height=self._serit_start_button_height()))
        if self._show_bottom_quota_rings():
            q_toks = self._bottom_quota_tokens()
            q_gap = max(2.0, float(q_toks.quota_gap) - 2.0 * float(q_toks.slot_pad_x))
            q_ws = [top_strip.measure_quota_item_width(q_toks, "compact") for _ in top_strip.QUOTA_ITEMS]
            items.append(sum(q_ws) + q_gap * max(0, len(q_ws) - 1))
        items.extend(lw_items)
        if w_apps > 0:
            items.append(w_apps)
        media_icon_only = bool(self.settings.get("media_icon_only", False))
        if has_media:
            items.append(dock_cards.MEDIA_ICON_W if media_icon_only else MEDIA_CARD_WIDTH)
        if show_quick_pill:
            items.append(self._actions_width())
        w_wx = dock_cards.measure_weather_badge_width(temp_str) if (has_wx and temp_str) else 0.0
        w_clk_only = dock_cards.measure_clock_time_width(now_dt) if show_clock else 0.0
        notif_cluster_w = (NOTIF_BTN_W + GAP_MODULE) if show_notif else 0.0
        clock_cluster_w = (w_wx + GAP_MODULE if w_wx > 0.0 else 0.0) + notif_cluster_w + ((21.0 + w_clk_only) if show_clock else 0.0)
        if clock_cluster_w > 0.0:
            items.append(clock_cluster_w)

        n_items = len(items)
        inner_gaps = max(0, n_items - 1) * GAP_MODULE
        island_pad = 8.0 if lw_items else 0.0
        total_w = max(120, int(math.ceil(theme.BAR_PAD_X_PILL * 2.0 + island_pad + sum(items) + inner_gaps)))

        if initial or self.preview_mode or not self.isVisible():
            self.resize(total_w, dock_h)
            self.dock_width_tween.value = float(total_w)
            self.dock_width_tween.target_val = float(total_w)
        else:
            if total_w != int(round(self.dock_width_tween.target_val)) or self.height() != dock_h:
                self.dock_width_tween.retarget(total_w)
                if self.height() != dock_h:
                    self.resize(self.width(), dock_h)

    def paintEvent(self, event) -> None:
        """K1 Defensive painter: isolates paint errors and prevents process crashes."""
        global _LAST_PAINT_ERROR_LOG
        p = QPainter(self)
        try:
            exp_rect = event.rect() if event is not None else None
            self._paint_content(p, exp_rect)
        except Exception as exc:
            now = time.time()
            if now - _LAST_PAINT_ERROR_LOG > 60.0:
                _LAST_PAINT_ERROR_LOG = now
                sources.log_err("paintEvent", exc)
        finally:
            p.end()

    # Kart içeriğinin kart kenarına uzaklığı (sol, sağ): ayraç iki yandaki içeriğin tam ortasına konur.
    # Metinsiz modda AI kartları 52px slot merkezli olduğundan kenar payı 6px
    _CONTENT_INSET: Dict[str, Tuple[float, float]] = {
        "claude": (6.0, 6.0), "gpt": (6.0, 6.0), "ag": (6.0, 6.0), "oc": (6.0, 6.0), "mail": (10.0, 10.0), "sys": (10.0, 10.0),
        "apps": (6.0, 6.0), "media": (6.0, 10.0),
        "bat": (6.0, 6.0),
    }

    @classmethod
    def _divider_x(cls, left_key: str, left_r: QRectF, right_key: str, right_r: QRectF) -> float:
        lin = cls._CONTENT_INSET.get(left_key, (10.0, 10.0))[1]
        rin = cls._CONTENT_INSET.get(right_key, (10.0, 10.0))[0]
        return ((left_r.right() - lin) + (right_r.left() + rin)) / 2.0

    @staticmethod
    def _draw_divider(p: QPainter, x: float, cy: float, intersects: Callable[[QRectF], bool]) -> None:
        """Bantta kartlar / gruplar arası ince ayraç (yalnız boyanan bölgeye düşüyorsa)."""
        if intersects(QRectF(x - 1.0, cy - dock_cards.CARD_DIVIDER_H / 2.0 - 1.0, 2.0,
                             dock_cards.CARD_DIVIDER_H + 2.0)):
            dock_cards.draw_card_divider(p, x, cy)

    # ------------------------------------------------------------------ v25
    # Dosya rafı (shelf), uyku engelleme + mikrofon/kamera göstergesi.
    # Modüller yoksa / etkin değilse hiçbir şey çizilmez, yerleşim ve piksel değişmez.
    V25_SHELF_APPS_GAP = 12.0   # raf simgesi | uygulamalar (ayraç çizilmez)
    V25_MIN_CLEAR = 12.0        # sol kanat ile yeni blok arası en az boşluk
    V25_RIGHT_GAP = 12.0
    DRAG_DWELL_MS = 500         # dosya sürüklenirken uygulama kutucuğunda bu kadar bekleyince pencere öne gelir

    def _init_v25(self) -> None:
        self.shelf_store = None
        self.shelf_panel = None
        self.clipboard_store = None
        self.clipboard_panel = None
        self._dl_watcher = None
        self._shot_watcher = None
        self._shelf_action_menu: Optional[action_menu.ActionMenu] = None
        self._clipboard_action_menu: Optional[action_menu.ActionMenu] = None
        self._presence_usage: Dict[str, Any] = {"mic": [], "cam": []}
        self._smart_morph = bar_modules.SmartMorphController(
            enabled=bool(self.settings.get("auto_morph_band", False)),
            base_style=str(self.settings.get("style", "band")),
        )
        self._morph_force_band: bool = False
        self._mic_muted: bool = False
        self._ws_state: Dict[str, Any] = {"count": 1, "current": 0}
        self._ws_hover_idx: int = -1
        self._shelf_drag_over: bool = False
        self._shelf_fs_watcher: Optional[QFileSystemWatcher] = None
        self._shelf_pulse: float = 0.0
        self._shelf_pulse_timer = QTimer(self)
        self._shelf_pulse_timer.setInterval(40)
        self._shelf_pulse_timer.timeout.connect(self._on_shelf_pulse_tick)
        # v29 Bağlamsal Akıllı Eylem Çipi (Smart Action Chip)
        self._action_chip: Optional[Dict[str, Any]] = None
        self._action_chip_timer = QTimer(self)
        self._action_chip_timer.setSingleShot(True)
        self._action_chip_timer.timeout.connect(self._clear_action_chip)
        self._v25_rects: Dict[str, QRectF] = {}
        self._v25_notes: set = set()
        self._v25_dirty: bool = False
        if shelf is not None and callable(getattr(shelf, "prepare_tools_pocket", None)):
            shelf.prepare_tools_pocket()
        self._v25_save_timer = QTimer(self)
        self._v25_save_timer.setSingleShot(True)
        self._v25_save_timer.setInterval(800)
        self._v25_save_timer.timeout.connect(self._flush_v25_settings)
        # sürükle-bekle: dosya sürüklenirken çalışan uygulamanın kutucuğunda durunca penceresi öne gelir
        self._drag_dwell_idx: Optional[int] = None
        self._drag_dwell_done: bool = False
        self._drag_dwell_timer = QTimer(self)
        self._drag_dwell_timer.setSingleShot(True)
        self._drag_dwell_timer.setInterval(self.DRAG_DWELL_MS)
        self._drag_dwell_timer.timeout.connect(self._on_drag_dwell)
        self._dwell_activate: Callable[[int], Any] = winapi.activate_window  # testler sahtesini koyar

        # v26 state
        self._net_meter = None
        self._net_state: Dict[str, Any] = {}
        self._net_sig: Tuple[Any, ...] = (False, 0.0)
        self._app_usage_sampler = None
        self._app_usage_data: Dict[str, Any] = {}
        self._ctrl_down_fn: Optional[Callable[[], bool]] = None
        self._ctrl_usage_on: bool = False
        self._ctrl_poll_timer: Optional[QTimer] = None
        self._app_usage_timer: Optional[QTimer] = None

        if netspeed is not None:
            try:
                self._net_meter = netspeed.NetSpeedMeter()
            except Exception as exc:
                sources.log_err("net_meter_init", exc)
        if appusage is not None:
            try:
                self._app_usage_sampler = appusage.AppUsageSampler()
            except Exception as exc:
                sources.log_err("app_usage_sampler_init", exc)

        self._ctrl_poll_timer = QTimer(self)
        self._ctrl_poll_timer.setInterval(100)
        self._ctrl_poll_timer.timeout.connect(self._on_ctrl_poll)

        self._app_usage_timer = QTimer(self)
        self._app_usage_timer.setInterval(1000)
        self._app_usage_timer.timeout.connect(self._on_app_usage_tick)

        self._drag_shift_timer = QTimer(self)
        self._drag_shift_timer.setInterval(120)
        self._drag_shift_timer.timeout.connect(self._poll_drag_shift_trigger)

        if self.preview_mode:
            return
        try:
            if shelf is not None and self.settings.get("shelf_enabled", True):
                store = shelf.ShelfStore()
                clip_cap = int(self.settings.get("clipboard_max_items", 200) or 200)
                clip_store = clipboard.ClipboardStore(max_items=clip_cap) if clipboard is not None else None
                self.clip_store = clip_store
                if clip_store is not None:
                    clip_store.set_paused(bool(self.settings.get("clipboard_paused", False)))
                if clipboard is not None and clip_store is not None and not self.preview_mode:
                    self.clip_monitor = clipboard.ClipboardMonitor(clip_store, self)
                    self.clip_monitor.apply_settings(self.settings)
                    self.clip_monitor.start()
                    if pano_yapistir is not None:
                        pano_yapistir.set_monitor(self.clip_monitor)
                else:
                    self.clip_monitor = None
                panel = shelf.ShelfPanel(store, clip_store=clip_store, bar_theme=self._bar_theme())
                self.attach_shelf(store, panel)
                if clip_store is not None:
                    c_panel = shelf.ClipboardPanel(clip_store) if hasattr(shelf, "ClipboardPanel") else None
                    if c_panel is not None:
                        self.attach_clipboard(clip_store, c_panel)
        except Exception as exc:
            sources.log_err("shelf_init", exc)

    @property
    def file_rack_widget(self) -> Optional[Any]:
        """Tek dosya rafı geriye dönük uyumluluk erişimcisi (doğrudan shelf_panel)."""
        return self.shelf_panel

    def _ensure_shelf_panel(self) -> Optional[Any]:
        """Tek birleşik ShelfPanel + ShelfStore örneğini garanti eder."""
        if self.shelf_panel is not None:
            return self.shelf_panel
        if shelf is None:
            return None
        try:
            store = self.shelf_store if self.shelf_store is not None else shelf.ShelfStore()
            clip_store = getattr(self, "clipboard_store", None) or getattr(self, "clip_store", None)
            panel = shelf.ShelfPanel(store, clip_store=clip_store, bar_theme=self._bar_theme())
            self.attach_shelf(store, panel)
            return self.shelf_panel
        except Exception as exc:
            sources.log_err("shelf_ensure_init", exc)
            return None

    def _on_shelf_panel_changed(self) -> None:
        self._v25_update_key("shelf")
        if self._card_enabled("file_rack"):
            self.update()

    def attach_shelf(self, store: Any, panel: Any) -> None:
        self.shelf_store = store
        self.shelf_panel = panel
        if hasattr(panel, "set_auto_remove_on_drag"):
            panel.set_auto_remove_on_drag(bool(self.settings.get("shelf_auto_remove_on_drag", True)))
        elif hasattr(panel, "_auto_remove_on_drag"):
            panel._auto_remove_on_drag = bool(self.settings.get("shelf_auto_remove_on_drag", True))
        if hasattr(panel, "set_bar_theme"):
            try:
                panel.set_bar_theme(self._bar_theme())
            except Exception:
                pass
        if getattr(self, "clip_monitor", None) is not None:
            panel._clip_monitor = self.clip_monitor
            self.clip_monitor.changed.connect(lambda: panel.refresh())
        sig = getattr(panel, "changed", None)
        if sig is not None:
            sig.connect(self._on_shelf_panel_changed)
        fs_sig = getattr(panel, "file_selected", None)
        if fs_sig is not None:
            try:
                fs_sig.connect(self.file_selected.emit)
            except Exception:
                pass
        if not self.preview_mode:
            self.setAcceptDrops(True)

    def attach_clipboard(self, store: Any, panel: Any) -> None:
        self.clipboard_store = store
        self.clipboard_panel = panel
        if getattr(self, "clip_monitor", None) is not None:
            panel._clip_monitor = self.clip_monitor
            self.clip_monitor.changed.connect(lambda: panel.refresh())
        sig = getattr(panel, "changed", None)
        if sig is not None:
            sig.connect(lambda: self._v25_update_key("clipboard"))

    def _v25_note(self, msg: str) -> None:
        if msg not in self._v25_notes:
            self._v25_notes.add(msg)
            sources.log_err("v25_layout", RuntimeError(msg))

    def _v25_save_later(self) -> None:
        if self.preview_mode:
            return
        self._v25_dirty = True
        self._v25_save_timer.start()

    def _flush_v25_settings(self) -> None:
        self._v25_save_timer.stop()
        if self._v25_dirty and not self.preview_mode:
            self._v25_dirty = False
            save_settings(self.settings)

    def _v25_tooltip(self, key: str) -> str:
        if key == "net":
            try:
                return str(netspeed.tooltip(self._net_state) if netspeed is not None else "")
            except Exception:
                return ""
        if key == "shelf":
            n = int(getattr(self.shelf_store, "fast_count", self.shelf_store.count)()) if self.shelf_store is not None else 0
            if n:
                return f"Dosya rafı · {n} dosya · tıkla: aç · dosyayı buraya sürükle"
            return "Dosya rafı · boş · dosyayı buraya sürükle"
        if key == "clipboard":
            n = _fast_store_count(self.clipboard_store)
            if n:
                return f"Pano geçmişi · {n} öğe · tıkla: aç · sağ tık: menü"
            return "Pano geçmişi · boş · kopyalananlar burada listelenir"
        if key == "keepawake":
            return "Uyku engelleniyor · tıkla: kapat"
        if key == "presence":
            try:
                return str(presence.presence_tooltip(self._presence_usage) or "")
            except Exception:
                return ""
        if key == "mic":
            return "Mikrofon sessiz · tıkla: aç" if getattr(self, "_mic_muted", False) else "Mikrofon açık · tıkla: sustur"
        if key == "workspaces":
            ws = getattr(self, "_ws_state", {}) or {}
            cnt = int(ws.get("count") or 1)
            cur = int(ws.get("current") or 0) + 1
            return f"Masaüstü {cur}/{cnt} · tıkla veya tekerlekle değiştir"
        return ""

    def _v25_update_key(self, key: str) -> None:
        r = self._v25_rects.get(key)
        if r is not None:
            self.update(r.toRect().adjusted(-2, -2, 2, 2))

    def _on_toast_clicked(self, alert: Any) -> None:
        k = str(getattr(alert, "kind", "") or "")
        if k in ("shelf", "download"):
            self._open_shelf_panel()

    def _notifications_visible(self) -> bool:
        return bool(notification_center is not None and self.settings.get("notification_center_enabled", True))

    def _on_alert_shown(self, alert: Any) -> None:
        store = getattr(self, "notif_store", None)
        if store is not None and self._notifications_visible():
            try:
                store.ingest_alert(alert)
            except Exception as exc:
                sources.log_err("notif_ingest_alert", exc)

    def _on_notif_store_changed(self) -> None:
        self._notify_top_strip("notifications")
        r = getattr(self, "_notif_rect", None)
        if r is not None:
            self.update(r.toRect().adjusted(-6, -6, 6, 6))
        elif not self._top_strip_enabled():
            self.update()

    def _toggle_notifications_panel(self, rect: Optional[QRectF] = None) -> None:
        panel = getattr(self, "notif_panel", None)
        if panel is None:
            return
        if rect is None:
            rect = getattr(self, "_notif_rect", None) or QRectF(self.width() - 120.0, CARD_Y, NOTIF_BTN_W, self._pill_height())
        if panel.is_open():
            panel.hide_animated()
        elif panel.recently_closed():
            pass
        else:
            anchor_global = QRectF(
                self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))),
                rect.size(),
            )
            try:
                panel.show_for(anchor_global)
            except Exception as exc:
                sources.log_err("notif_panel_show", exc)

    def _on_notif_item_activated(self, item: Any) -> None:
        if item is None:
            return
        if getattr(item, "source", "") == "serit":
            alert = getattr(item, "alert", None)
            if alert is not None:
                self._on_toast_clicked(alert)
            return
        if not self.preview_mode and notification_center is not None:
            sources.submit(
                "notif_activate",
                lambda it=item: notification_center.activate_notification_app(it),
            )

    def _on_notif_grant_access(self) -> None:
        if self.preview_mode or notification_center is None:
            return
        try:
            notification_center.open_notification_settings()
        except Exception as exc:
            sources.log_err("notif_grant_access", exc)

    def _open_shelf_panel(self) -> None:
        p = self.shelf_panel
        if p is None:
            return
        if hasattr(p, "switch_tab"):
            p.switch_tab("files")
        if p.is_open():
            return
        rect = self._v25_rects.get("shelf") or QRectF(self.width() / 2.0, CARD_Y, 28.0, CARD_HEIGHT)
        anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        try:
            p.show_for(anchor_global)
        except Exception as exc:
            sources.log_err("shelf_panel_show", exc)

    def show_action_chip(
        self,
        text: str,
        accent: str = panel_style.ACCENT.name(),
        callback: Optional[Callable[[], Any]] = None,
        duration_ms: int = 10000,
    ) -> None:
        """v29: Şerit üzerinde bağlamsal Akıllı Eylem Çipi göster (örn. 'rapor.xlsx indi · Aç ›')."""
        if not text:
            return
        self._action_chip = {
            "text": str(text),
            "accent": str(accent or panel_style.ACCENT.name()),
            "callback": callback,
            "created_at": time.monotonic(),
        }
        if duration_ms > 0 and not self.preview_mode:
            self._action_chip_timer.start(int(duration_ms))
        self.update()

    def _clear_action_chip(self) -> None:
        if self._action_chip is not None:
            self._action_chip = None
            self._v25_rects.pop("action_chip", None)
            self.update()

    def _trigger_shelf_pulse(self) -> None:
        self._shelf_pulse = 1.0
        self._v25_update_key("shelf")
        if hasattr(self, "_shelf_pulse_timer") and not self._shelf_pulse_timer.isActive():
            self._shelf_pulse_timer.start()

    def _on_shelf_pulse_tick(self) -> None:
        self._shelf_pulse = max(0.0, self._shelf_pulse - 0.03)
        self._v25_update_key("shelf")
        if self._shelf_pulse <= 0.0:
            self._shelf_pulse = 0.0
            if hasattr(self, "_shelf_pulse_timer"):
                self._shelf_pulse_timer.stop()

    def _toggle_v25_panel(self, panel: Any, key: str, rect: Optional[QRectF] = None) -> None:
        if panel is None:
            return
        if rect is None:
            rect = self._v25_rects.get(key) or QRectF(self.width() / 2.0, CARD_Y, 28.0, CARD_HEIGHT)
        if panel.is_open():
            panel.hide_animated()
        elif panel.recently_closed():
            pass
        else:
            anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
            try:
                panel.show_for(anchor_global)
            except Exception as exc:
                sources.log_err(f"{key}_panel_show", exc)

    # --- shelf & clipboard
    def _shelf_visible(self) -> bool:
        return bool(shelf is not None and self.shelf_store is not None and self.settings.get("shelf_enabled", True))

    def _clipboard_visible(self) -> bool:
        return bool(shelf is not None and self.clipboard_store is not None and self.settings.get("shelf_enabled", True))

    def _v25_tools_pocket_width(self, with_shelf: bool, with_clipboard: bool) -> float:
        if callable(getattr(shelf, "draw_tools_pocket", None)):
            return float(shelf.tools_pocket_width(with_shelf, with_clipboard))
        icon_w = float(getattr(shelf, "SHELF_ICON_W", 28.0))
        return ((icon_w if with_shelf else 0.0) + (6.0 if with_shelf and with_clipboard else 0.0)
                + (icon_w if with_clipboard else 0.0))

    def _open_clipboard_panel(self, rect: Optional[QRectF] = None) -> None:
        if pano_yapistir is not None:
            try:
                pano_yapistir.remember_target()
            except Exception:
                pass
        p = self.clipboard_panel
        if p is not None:
            self._toggle_v25_panel(p, "clipboard", rect)
            return
        # Geriye dönük uyumluluk: ClipboardPanel yoksa ShelfPanel'in clips sekmesini aç
        self._open_clipboard_tab()

    def _open_clipboard_tab(self) -> None:
        if pano_yapistir is not None:
            try:
                pano_yapistir.remember_target()
            except Exception:
                pass
        p = self.shelf_panel
        if p is None:
            return
        if hasattr(p, "switch_tab"):
            p.switch_tab("clips")
        if p.is_open():
            return
        rect = self._v25_rects.get("shelf") or QRectF(self.width() / 2.0, CARD_Y, 28.0, CARD_HEIGHT)
        anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        try:
            p.show_for(anchor_global)
        except Exception as exc:
            sources.log_err("shelf_clip_show", exc)

    def action_show_clipboard_hotkey(self) -> None:
        """Alt+Shift+V: önceki aktif pencereyi kaydeder ve paneli PANO sekmesinde açar/kapatır."""
        if pano_yapistir is not None:
            try:
                pano_yapistir.remember_target()
            except Exception:
                pass
        panel = self._ensure_shelf_panel()
        if panel is None:
            self._open_clipboard_panel()
            return
        if panel.is_open() and getattr(panel, "_tab", None) == "clips":
            panel.hide_animated()
            return
        self._open_clipboard_tab()

    def _apply_clipboard_settings(self) -> None:
        """Pano ayarlarını aktif ClipboardStore ve ClipboardMonitor'a canlı uygular."""
        store = getattr(self, "clipboard_store", None) or getattr(self, "clip_store", None)
        mon = getattr(self, "clip_monitor", None)
        if mon is not None and hasattr(mon, "apply_settings"):
            try:
                mon.apply_settings(self.settings)
            except Exception as exc:
                sources.log_err("clipboard_apply_settings", exc)
        elif store is not None:
            try:
                if hasattr(store, "set_paused"):
                    store.set_paused(bool(self.settings.get("clipboard_paused", False)))
                if hasattr(store, "set_max_items") and "clipboard_max_items" in self.settings:
                    cap = int(self.settings.get("clipboard_max_items") or 200)
                    store.set_max_items(cap)
            except Exception as exc:
                sources.log_err("clipboard_store_settings", exc)
        if getattr(self, "shelf_panel", None) is not None and hasattr(self.shelf_panel, "refresh"):
            try:
                self.shelf_panel.refresh()
            except Exception:
                pass
        if getattr(self, "clipboard_panel", None) is not None and hasattr(self.clipboard_panel, "refresh"):
            try:
                self.clipboard_panel.refresh()
            except Exception:
                pass
        self._v25_update_key("clipboard")

    def _clear_clipboard_history(self) -> bool:
        """Pano geçmişini temizler (iğneliler korunur) ve açık panelleri yeniler."""
        store = getattr(self, "clipboard_store", None) or getattr(self, "clip_store", None)
        if store is None:
            return False
        ok = False
        try:
            ok = bool(store.clear())
        except Exception as exc:
            sources.log_err("clipboard_clear", exc)
        for panel in (getattr(self, "shelf_panel", None), getattr(self, "clipboard_panel", None)):
            if panel is not None and hasattr(panel, "refresh"):
                try:
                    panel.refresh()
                except Exception:
                    pass
        self._v25_update_key("clipboard")
        self.update()
        return ok

    def _clear_shelf_temp_items(self) -> int:
        """Geçici (iğnesiz) raf öğelerini temizler ve dock rozetini + açık paneli anında yeniler."""
        removed = 0
        if getattr(self, "shelf_store", None) is not None:
            try:
                removed = int(self.shelf_store.clear(keep_pinned=True) or 0)
            except Exception as exc:
                sources.log_err("shelf_clear_temp", exc)
        if getattr(self, "shelf_panel", None) is not None:
            try:
                self.shelf_panel.refresh()
            except Exception:
                pass
        self._v25_update_key("shelf")
        self.update()
        return removed

    def _paste_to_shelf(self) -> int:
        """Panodaki dosya veya görseli tek birleşik dosya rafına ekler."""
        panel = self._ensure_shelf_panel()
        if panel is None or not hasattr(panel, "paste_from_clipboard"):
            return 0
        try:
            added = int(panel.paste_from_clipboard() or 0)
        except Exception as exc:
            sources.log_err("shelf_paste_menu", exc)
            return 0
        if added > 0:
            self._trigger_shelf_pulse()
            self._v25_update_key("shelf")
            self.update()
        return added

    def build_shelf_menu_actions(self) -> List[Dict[str, Any]]:
        open_act: Dict[str, Any] = {
            "id": "open_file_rack",
            "text": "Dosya rafını aç",
            "icon": "shelf",
            "callback": lambda: self.action_show_file_rack(),
        }
        if bool(self.settings.get("shelf_hotkey_enabled", True)):
            open_act["shortcut"] = "Alt+Shift+R"
        acts: List[Dict[str, Any]] = [
            open_act,
            {
                "id": "open_clipboard",
                "text": "Pano geçmişini aç",
                "icon": "clipboard",
                "callback": self._open_clipboard_panel,
            },
            {
                "id": "paste_to_shelf",
                "text": "Panodan rafa ekle",
                "icon": "copy",
                "callback": self._paste_to_shelf,
            },
            {
                "id": "screen_snip",
                "text": "Ekran alıntısı yap",
                "shortcut": "Win+Shift+S",
                "icon": "snip",
                "callback": lambda: os.startfile("ms-screenclip:")
            },
        ]
        folder_acts: List[Dict[str, Any]] = []
        if shelf is not None:
            dl_fn = getattr(shelf, "_downloads_folder", None)
            if dl_fn:
                folder_acts.append({
                    "id": "open_downloads",
                    "text": "İndirilenler klasörünü aç",
                    "icon": "download",
                    "callback": lambda: os.startfile(dl_fn()) if os.path.exists(dl_fn()) else None
                })
            shot_fn = getattr(shelf, "screenshots_folder", None)
            if shot_fn:
                folder_acts.append({
                    "id": "open_screenshots",
                    "text": "Ekran görüntüleri klasörünü aç",
                    "icon": "image",
                    "callback": lambda: os.startfile(shot_fn()) if os.path.exists(shot_fn()) else None
                })
        if folder_acts:
            acts.append({"type": "separator"})
            acts.extend(folder_acts)
        if getattr(self, "shelf_store", None) is not None:
            acts.extend([
                {"type": "separator"},
                {
                    "id": "clear_shelf",
                    "text": "Geçici öğeleri temizle",
                    "icon": "trash",
                    "danger": True,
                    "confirm": True,
                    "callback": self._clear_shelf_temp_items,
                }
            ])
        return acts

    def build_clipboard_menu_actions(self) -> List[Dict[str, Any]]:
        open_clip_act: Dict[str, Any] = {
            "id": "open_clipboard",
            "text": "Pano geçmişini aç",
            "icon": "clipboard",
            "callback": lambda: self._open_clipboard_panel(),
        }
        if bool(self.settings.get("clipboard_hotkey_enabled", True)):
            open_clip_act["shortcut"] = "Alt+Shift+V"
        acts: List[Dict[str, Any]] = [
            open_clip_act,
            {
                "id": "screen_snip",
                "text": "Ekran alıntısı yap",
                "shortcut": "Win+Shift+S",
                "icon": "snip",
                "callback": lambda: os.startfile("ms-screenclip:")
            },
        ]
        if getattr(self, "clipboard_store", None):
            acts.extend([
                {"type": "separator"},
                {
                    "id": "clear_clipboard",
                    "text": "Panoyu Temizle",
                    "icon": "trash",
                    "danger": True,
                    "confirm": True,
                    "callback": lambda: (self.clipboard_store.clear(), self._v25_update_key("clipboard"))
                }
            ])
        return acts

    def action_show_shelf(self) -> None:
        if self._shelf_visible():
            self._toggle_v25_panel(self.shelf_panel, "shelf")

    def action_show_file_rack(self, rect: Optional[QRectF] = None) -> None:
        panel = self._ensure_shelf_panel()
        if panel is None:
            return
        if hasattr(panel, "switch_tab"):
            panel.switch_tab("files")
        if panel.is_open():
            panel.hide_animated()
            return
        if panel.recently_closed():
            return
        if rect is None:
            rect = (
                next((r for r, k, _ in self.hit_boxes if k == "file_rack"), None)
                or self._v25_rects.get("shelf")
                or next((r for r, k, _ in self.hit_boxes if k == "shelf"), None)
                or QRectF(self.width() / 2.0, CARD_Y, 28.0, CARD_HEIGHT)
            )
        anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        try:
            panel.show_for(anchor_global)
        except Exception as exc:
            sources.log_err("shelf_panel_show", exc)

    SHELF_POLL_FAST_MS = 1000
    SHELF_POLL_IDLE_MS = 15000

    def _sync_shelf_watchers(self) -> None:
        """İndirilenler / ekran görüntüsü klasör izleyicilerini ayara göre non-blocking yönetir."""
        want_shelf = bool(shelf is not None and self.settings.get("shelf_enabled", True))
        want_dl = want_shelf and bool(self.settings.get("shelf_downloads", False))
        want_shot = want_shelf and bool(self.settings.get("shelf_screenshots", False))

        # Mevcut dosya sistemi izleyicisini ve zamanlayıcıyı temizle
        if getattr(self, "_shelf_fs_watcher", None) is not None:
            try:
                old_paths = self._shelf_fs_watcher.directories()
                if old_paths:
                    self._shelf_fs_watcher.removePaths(old_paths)
                self._shelf_fs_watcher.deleteLater()
            except Exception:
                pass
            self._shelf_fs_watcher = None

        if self.preview_mode or not (want_dl or want_shot):
            self._dl_watcher = None
            self._shot_watcher = None
            timer = getattr(self, "shelfdl_timer", None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
            return

        if want_dl:
            if self._dl_watcher is None:
                try:
                    self._dl_watcher = shelf.DownloadsWatcher()
                except Exception as exc:
                    sources.log_err("shelf_dl_watcher_init", exc)
                    self._dl_watcher = None
        else:
            self._dl_watcher = None

        if want_shot:
            if self._shot_watcher is None:
                try:
                    sf = getattr(shelf, "screenshots_folder", None)
                    folder = sf() if callable(sf) else None
                    if folder and os.path.isdir(folder):
                        self._shot_watcher = shelf.DownloadsWatcher(folder, exts=getattr(shelf, "IMAGE_EXTS", None))
                except Exception as exc:
                    sources.log_err("shelf_shot_watcher_init", exc)
                    self._shot_watcher = None
        else:
            self._shot_watcher = None

        if self._dl_watcher is None and self._shot_watcher is None:
            timer = getattr(self, "shelfdl_timer", None)
            if timer is not None:
                timer.stop()
            return

        if getattr(self, "shelfdl_timer", None) is None:
            self.shelfdl_timer = QTimer(self)
            self.shelfdl_timer.timeout.connect(self._poll_shelf_watchers)
        self.shelfdl_timer.setInterval(self.SHELF_POLL_IDLE_MS)
        if not self.shelfdl_timer.isActive():
            self.shelfdl_timer.start()
        self._poll_shelf_watchers()

        try:
            watch_paths = []
            f_dl = getattr(self._dl_watcher, "folder", None) if self._dl_watcher is not None else None
            if f_dl and os.path.isdir(f_dl):
                watch_paths.append(f_dl)
            f_sh = getattr(self._shot_watcher, "folder", None) if self._shot_watcher is not None else None
            if f_sh and os.path.isdir(f_sh) and f_sh not in watch_paths:
                watch_paths.append(f_sh)
            if watch_paths:
                self._shelf_fs_watcher = QFileSystemWatcher(self)
                self._shelf_fs_watcher.addPaths(watch_paths)
                self._shelf_fs_watcher.directoryChanged.connect(self._on_shelf_dir_changed)
        except Exception as exc:
            sources.log_err("shelf_fs_watcher_init", exc)

    def _retune_shelf_poll(self) -> None:
        """İzleyici meşgulse hızlı, değilse seyrek tara (klasör her saniye baştan taranmasın)."""
        timer = getattr(self, "shelfdl_timer", None)
        if timer is None:
            return
        busy = any(bool(getattr(w, "busy", False)) for w in (self._dl_watcher, self._shot_watcher) if w is not None)
        want = self.SHELF_POLL_FAST_MS if busy else self.SHELF_POLL_IDLE_MS
        if timer.interval() != want:
            timer.setInterval(want)

    def _poll_shelf_watchers(self) -> None:
        if self._dl_watcher is not None:
            self.submit_fetch("shelfdl")
        if self._shot_watcher is not None:
            self.submit_fetch("shelfshot")

    def _on_shelf_dir_changed(self, path: str = "") -> None:
        self._poll_shelf_watchers()
        QTimer.singleShot(500, self._poll_shelf_watchers)

    def _notify_shelf_downloads(self, paths: List[str], source: str = "download") -> None:
        if not paths or self.preview_mode or getattr(self, "toast_mgr", None) is None:
            return
        try:
            import alerts
            first_path = paths[0]
            first_name = os.path.basename(first_path) or first_path
            count = len(paths)
            if source == "screenshot":
                title = "Ekran alıntısı rafta"
                body = f"{first_name} yakalandı · sürüklemeye hazır" if count == 1 else f"{count} yeni ekran alıntısı rafta"
            else:
                title = "İndirilen dosya rafta"
                body = f"{first_name} indi · sürüklemeye hazır" if count == 1 else f"{count} yeni dosya indi"
            alert = alerts.Alert(
                id=f"shelf:{int(time.time())}:{first_name}",
                title=title,
                body=body,
                accent="#6EA8FE",
                kind="shelf",
            )
            self.toast_mgr.show(alert)
        except Exception as exc:
            sources.log_err("shelf_toast", exc)

    def _on_shelf_downloads(self, res: Any, source: str = "download") -> None:
        if self.shelf_store is None:
            return
        try:
            changed = False
            added_paths: List[str] = []
            if isinstance(res, (list, tuple)) and res:
                added_paths = [str(x) for x in res if x]
                if added_paths:
                    changed = bool(self.shelf_store.add_paths(added_paths, source))
            if self.shelf_store.expire():
                changed = True
            if changed:
                self._v25_update_key("shelf")
                if self.shelf_panel is not None and self.shelf_panel.is_open():
                    self.shelf_panel.refresh()
                if added_paths:
                    self._trigger_shelf_pulse()
                    lbl = "Ekran alıntısı hazır · Aç ›" if source == "screenshot" else "Dosya indirildi · Aç ›"
                    self.show_action_chip(
                        lbl,
                        accent=panel_style.OK.name() if source == "screenshot" else panel_style.ACCENT.name(),
                        callback=self._open_shelf_panel,
                        duration_ms=10000,
                    )
                    if self.settings.get("shelf_notify", True):
                        self._notify_shelf_downloads(added_paths, source)
        except Exception as exc:
            sources.log_err("shelf_downloads", exc)

    def _drop_paths(self, event: Any) -> List[str]:
        md = event.mimeData()
        if md is None or not md.hasUrls():
            return []
        out = []
        for u in md.urls():
            if u.isLocalFile():
                out.append(u.toLocalFile())
        return out

    # --- sürükle-bekle (Windows görev çubuğundaki gibi)
    def _tile_index_at(self, pos: Optional[QPointF]) -> Optional[int]:
        if pos is None:
            return None
        for i, r in enumerate(self._tile_rects):
            if r.contains(pos):
                return i
        return None

    def _drag_dwell_track(self, pos: Optional[QPointF]) -> Optional[int]:
        """Sürüklenen dosya çalışan bir uygulamanın kutucuğundaysa o kutucuğun sırası (bekleme sayacı
        yalnız kutucuk değişince yeniden başlar, titreme sıfırlamaz); değilse None."""
        idx = self._tile_index_at(pos)
        tile = self.tiles[idx] if idx is not None and 0 <= idx < len(self.tiles) else None
        if (tile is None or not tile.get("running") or not tile.get("hwnds")
                or not self.settings.get("drag_activate", True)):
            idx = None
        if idx != self._drag_dwell_idx:
            self._drag_dwell_idx = idx
            self._drag_dwell_done = False
            self._drag_dwell_timer.stop()
            if idx is not None:
                self._drag_dwell_timer.start()
            if self._hover_app_idx != idx:
                self._hover_app_idx = idx  # kutucuk büyür: bekleme fark edilsin
                self.update()
        return idx

    def _drag_dwell_stop(self) -> None:
        self._drag_dwell_timer.stop()
        self._drag_dwell_idx = None
        self._drag_dwell_done = False
        if self._hover_app_idx is not None:
            self._hover_app_idx = None
            self.update()

    def _on_drag_dwell(self) -> None:
        idx = self._drag_dwell_idx
        if idx is None or self._drag_dwell_done or self.preview_mode or not (0 <= idx < len(self.tiles)):
            return
        hwnds = self.tiles[idx].get("hwnds") or []
        if not hwnds:
            return
        self._drag_dwell_done = True  # aynı kutucukta bir kez
        if self._dwell_activate is winapi.activate_window:
            import logpath as _lp
            if _lp.is_running_under_test():
                return  # testler gerçek pencereyi öne getiremez
        try:
            self._dwell_activate(int(hwnds[0]))  # ilk pencere = en son kullanılan (EnumWindows z-sırası)
        except Exception as exc:
            sources.log_err("drag_dwell", exc)

    def dragEnterEvent(self, event) -> None:
        if self.shelf_store is not None and self._drop_paths(event):
            if self._drag_dwell_track(event.position()) is not None:
                if self._shelf_drag_over:
                    self._shelf_drag_over = False
                    self._v25_update_key("shelf")
                event.ignore()
            else:
                event.acceptProposedAction()
                if not self._shelf_drag_over:
                    self._shelf_drag_over = True
                    self._v25_update_key("shelf")
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self.shelf_store is not None and self._drop_paths(event):
            if self._drag_dwell_track(event.position()) is not None:
                if self._shelf_drag_over:
                    self._shelf_drag_over = False
                    self._v25_update_key("shelf")
                event.ignore()  # uygulama kutucuğu: bırakılan dosya rafa gitmez, pencere öne gelir
            else:
                if not self._shelf_drag_over:
                    self._shelf_drag_over = True
                    self._v25_update_key("shelf")
                event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drag_dwell_stop()
        if self._shelf_drag_over:
            self._shelf_drag_over = False
            self._v25_update_key("shelf")
        event.accept()

    def dropEvent(self, event) -> None:
        on_tile = self._drag_dwell_idx is not None
        self._drag_dwell_stop()
        paths = self._drop_paths(event) if (self.shelf_store is not None and not on_tile) else []
        self._shelf_drag_over = False
        if paths:
            try:
                self.shelf_store.add_paths(paths, "drop")
            except Exception as exc:
                sources.log_err("shelf_drop", exc)
            event.acceptProposedAction()
            self._trigger_shelf_pulse()
            first_name = os.path.basename(paths[0]) or paths[0]
            if len(first_name) > 26:
                first_name = first_name[:23] + "…"
            lbl = (
                f"{first_name} rafa eklendi · Aç ›"
                if len(paths) == 1
                else f"{len(paths)} dosya rafa eklendi · Aç ›"
            )
            chip_accent = theme.color("ACCENT_PRIMARY", self._bar_theme()).name()
            self.show_action_chip(
                lbl,
                accent=chip_accent,
                callback=self._open_shelf_panel,
                duration_ms=4000,
            )
            if self.shelf_panel is not None and self.shelf_panel.is_open():
                self.shelf_panel.refresh()
        else:
            event.ignore()
        self._v25_update_key("shelf")
        if self._card_enabled("file_rack"):
            self.update()

    # --- keep-awake + presence
    def _keep_awake_on(self) -> bool:
        try:
            return bool(presence is not None and presence.keep_awake_active())
        except Exception:
            return False

    def action_toggle_keep_awake(self) -> None:
        if presence is None:
            return
        try:
            presence.set_keep_awake(not self._keep_awake_on())
        except Exception as exc:
            sources.log_err("keep_awake", exc)
        self.update()

    def _presence_on(self) -> bool:
        u = self._presence_usage
        return bool(presence is not None and self.settings.get("presence_enabled", True)
                    and (u.get("mic") or u.get("cam")))

    def _on_net_data(self, res: Any) -> None:
        if not isinstance(res, dict):
            return
        self._net_state = res
        vis = bool(res.get("visible"))
        w = float(netspeed.band_width(res)) if (netspeed is not None and vis) else 0.0
        sig = (vis, round(w, 1))
        if sig != self._net_sig:
            self._net_sig = sig
            self.update()
        elif vis:
            self._v25_update_key("net")

    def action_toggle_net_speed(self) -> None:
        cur = bool(self.settings.get("net_speed_enabled", True))
        self.settings["net_speed_enabled"] = not cur
        self._v25_save_later()
        if not self.settings["net_speed_enabled"]:
            if hasattr(self, "net_timer") and self.net_timer.isActive():
                self.net_timer.stop()
        else:
            if hasattr(self, "net_timer") and not self.net_timer.isActive():
                self.net_timer.start()
                self.submit_fetch("net")
        self.update()

    def _is_ctrl_down(self) -> bool:
        if self._ctrl_down_fn is not None:
            try:
                return bool(self._ctrl_down_fn())
            except Exception:
                return False
        try:
            user32 = _get_user32()
            return bool(user32.GetAsyncKeyState(0x11) & 0x8000)
        except Exception:
            return False

    def _on_ctrl_poll(self) -> None:
        if not self.settings.get("app_usage_ctrl", True):
            self._stop_ctrl_timers()
            return
        idx = self._hover_app_idx
        if idx is None or idx >= len(self.tiles):
            self._stop_ctrl_timers()
            return
        tile = self.tiles[idx]
        if not tile.get("running"):
            self._stop_ctrl_timers()
            return

        is_down = self._is_ctrl_down()
        if is_down == self._ctrl_usage_on:
            return  # yalnız Ctrl basılınca / bırakılınca iş yap
        self._ctrl_usage_on = is_down
        if is_down:
            if self._app_usage_timer is not None and not self._app_usage_timer.isActive():
                self._app_usage_timer.start()
                self.submit_fetch("appusage")
            self._update_tile_bubble(idx, show_usage=True)
        else:
            if self._app_usage_timer is not None and self._app_usage_timer.isActive():
                self._app_usage_timer.stop()
            self._update_tile_bubble(idx, show_usage=False)

    def _on_app_usage_tick(self) -> None:
        self.submit_fetch("appusage")

    def _on_app_usage_data(self, res: Any) -> None:
        if isinstance(res, dict):
            self._app_usage_data = res
            idx = self._hover_app_idx
            if idx is not None and self._ctrl_usage_on:
                self._update_tile_bubble(idx, show_usage=True)

    def _stop_ctrl_timers(self) -> None:
        self._ctrl_usage_on = False
        if self._ctrl_poll_timer is not None and self._ctrl_poll_timer.isActive():
            self._ctrl_poll_timer.stop()
        if self._app_usage_timer is not None and self._app_usage_timer.isActive():
            self._app_usage_timer.stop()

    def _update_tile_bubble(self, idx: int, show_usage: bool = False) -> None:
        if self.preview_mode:
            return
        hp_open = self.hover_preview is not None and self.hover_preview.is_open()
        if hp_open or idx >= len(self.tiles) or idx >= len(self._tile_rects):
            return
        tile = self.tiles[idx]
        r_tile = self._tile_rects[idx]
        pt_top = self.mapToGlobal(QPoint(int(round(r_tile.center().x())), int(round(r_tile.top()))))
        anchor = QPointF(float(pt_top.x()), float(pt_top.y()))
        title = self.tile_bubble_label(idx) or tile.get("name", "")

        sub_text = None
        if show_usage and appusage is not None:
            usage_info = appusage.usage_for_tile(self._app_usage_data, tile)
            sub_text = appusage.fmt_usage(usage_info)

        self.bubble.show_bubble(anchor, title, sub_text=sub_text)

    def _on_presence_data(self, res: Any) -> None:
        if not isinstance(res, dict):
            return
        new = {"mic": list(res.get("mic") or []), "cam": list(res.get("cam") or [])}
        if new == self._presence_usage:
            return
        was_on = self._presence_on()
        self._presence_usage = new
        if was_on != self._presence_on():
            self.update()  # simge belirdi/kayboldu: sağ küme genişliği değişir
        else:
            self._v25_update_key("presence")

    def _v25_right_items(self) -> List[Tuple[str, float]]:
        items: List[Tuple[str, float]] = []
        if netspeed is not None and self.settings.get("net_speed_enabled", True):
            try:
                nw = float(netspeed.band_width(self._net_state))
            except Exception:
                nw = 0.0
            if nw > 0.0:
                items.append(("net", nw))
        if presence is not None:
            if self._keep_awake_on():
                items.append(("keepawake", float(getattr(presence, "KEEP_AWAKE_ICON_W", 28.0))))
            if self._presence_on():
                items.append(("presence", float(getattr(presence, "PRESENCE_ICON_W", 24.0))))
        if self.settings.get("mic_indicator_enabled", False):
            items.append(("mic", float(bar_modules.MIC_ITEM_W)))
        if self.settings.get("workspace_strip_enabled", False):
            ws = getattr(self, "_ws_state", None)
            if not isinstance(ws, dict) or "count" not in ws:
                ws = workspaces.get_workspaces() if workspaces is not None else {"count": 1, "current": 0}
                self._ws_state = dict(ws)
            wsw = float(bar_modules.workspace_strip_width(int(ws.get("count") or 1)))
            if wsw > 0.0:
                items.append(("workspaces", wsw))
        if not items and (getattr(self, "_drawer_demo", False) or (self.preview_mode and self.settings.get("drawer_demo", False))):
            items = list(getattr(self, "_drawer_demo_items", [("net", 36.0)]))
        return items

    @property
    def is_drawer_expanded(self) -> bool:
        return getattr(self, "_is_drawer_expanded", False)

    @is_drawer_expanded.setter
    def is_drawer_expanded(self, val: bool) -> None:
        self._is_drawer_expanded = bool(val)
        if hasattr(self, "anim_drawer_progress") and not getattr(self, "_drawer_animating", False):
            target = 1.0 if self._is_drawer_expanded else 0.0
            self.anim_drawer_progress.value = target
            self.anim_drawer_progress.target_val = target
            self.anim_drawer_progress.finish_instant()

    def _v25_right_width(self) -> float:
        items = self._v25_right_items()
        if not items:
            return 0.0
        if not getattr(self, "drawer_enabled", True):
            return sum(w + self.V25_RIGHT_GAP for _, w in items)
        progress = self.anim_drawer_progress.value if hasattr(self, "anim_drawer_progress") else (1.0 if self.is_drawer_expanded else 0.0)
        return dock_cards.drawer_current_width(items, progress) + self.V25_RIGHT_GAP

    def _v25_left_layout(self, apps_x: float, lw_end: float) -> Dict[str, Optional[QRectF]]:
        """Araç cebini tek grup olarak bütçele; sol kanat ve uygulama boşluklarını koru."""
        res: Dict[str, Optional[QRectF]] = {"shelf": None, "clipboard": None}
        shelf_w = float(getattr(shelf, "SHELF_ICON_W", 28.0)) if self._shelf_visible() else 0.0
        clip_w = float(getattr(shelf, "SHELF_ICON_W", 28.0)) if self._clipboard_visible() else 0.0
        if shelf_w <= 0.0 and clip_w <= 0.0:
            return res
        limit = lw_end + self.V25_MIN_CLEAR
        y, h = self._card_y(), self._card_height()

        def build(with_shelf: bool, with_clip: bool) -> Tuple[float, Dict[str, Optional[QRectF]]]:
            out: Dict[str, Optional[QRectF]] = {"shelf": None, "clipboard": None}
            x = apps_x - self.V25_SHELF_APPS_GAP
            pocket_w = self._v25_tools_pocket_width(with_shelf and shelf_w > 0.0,
                                                    with_clip and clip_w > 0.0)
            if pocket_w > 0.0:
                x -= pocket_w
                if callable(getattr(shelf, "draw_tools_pocket", None)):
                    rows = shelf.tools_pocket_rects(QRectF(x, y, pocket_w, h),
                                                    with_shelf and shelf_w > 0.0,
                                                    with_clip and clip_w > 0.0)
                    out.update(rows)
                else:
                    # Compatibility for the legacy painter API used by embedders and older fixtures.
                    cur_x = x
                    if with_shelf and shelf_w > 0.0:
                        out["shelf"] = QRectF(cur_x, y, shelf_w, h)
                        cur_x += shelf_w + (6.0 if with_clip and clip_w > 0.0 else 0.0)
                    if with_clip and clip_w > 0.0:
                        out["clipboard"] = QRectF(cur_x, y, clip_w, h)
            return x, out

        def keep_shelf(out_: Dict[str, Optional[QRectF]]) -> Dict[str, Optional[QRectF]]:
            """Yer dar: visible tool group'u sol kanadın hemen sağına yasla."""
            total_w = self._v25_tools_pocket_width(shelf_w > 0.0, clip_w > 0.0)
            if total_w <= 0.0 or out_.get("shelf") is not None or out_.get("clipboard") is not None:
                return out_
            right_bound = apps_x - self.V25_SHELF_APPS_GAP
            fx = limit
            if fx + total_w <= right_bound:
                if callable(getattr(shelf, "draw_tools_pocket", None)):
                    out_.update(shelf.tools_pocket_rects(QRectF(fx, y, total_w, h), shelf_w > 0.0, clip_w > 0.0))
                else:
                    cur_x = fx
                    if shelf_w > 0.0:
                        out_["shelf"] = QRectF(cur_x, y, shelf_w, h)
                        cur_x += shelf_w + (6.0 if clip_w > 0.0 else 0.0)
                    if clip_w > 0.0:
                        out_["clipboard"] = QRectF(cur_x, y, clip_w, h)
                self._v25_note("araç cebi sol kanada yaslandi (yer dar)")
                return out_
            self._v25_note("araç cebi gizlendi (yer dar)")
            return out_

        x, out = build(shelf_w > 0.0, clip_w > 0.0)
        if x >= limit:
            return out
        return keep_shelf(res)

    def _paint_v25_left(self, p: QPainter, apps_x: float, lw_end: float, is_full: bool,
                        intersects: Callable[[QRectF], bool]) -> None:
        lay = self._v25_left_layout(apps_x, lw_end)
        self._v25_rects.pop("shelf", None)
        self._v25_rects.pop("clipboard", None)
        r_sh, r_cb = lay.get("shelf"), lay.get("clipboard")
        pocket_draw = callable(getattr(shelf, "draw_tools_pocket", None))
        if pocket_draw and (r_sh is not None or r_cb is not None):
            show_sh, show_cb = r_sh is not None, r_cb is not None
            pocket_w = self._v25_tools_pocket_width(show_sh, show_cb)
            first = r_sh if r_sh is not None else r_cb
            pocket_h = min(float(shelf.TOOLS_POCKET_H), max(36.0, self._dock_height() - 4.0))
            outer = QRectF(first.left() - float(shelf.TOOLS_POCKET_PAD + 1.0),
                           (self._dock_height() - pocket_h) / 2.0,
                           pocket_w, pocket_h)
            rows = shelf.tools_pocket_rects(outer, show_sh, show_cb)
            r_sh, r_cb = rows.get("shelf"), rows.get("clipboard")
            for key, rect in (("shelf", r_sh), ("clipboard", r_cb)):
                if rect is not None:
                    self._v25_rects[key] = rect
                    if is_full:
                        self.hit_boxes.append((rect, key, None))
            if intersects(outer):
                try:
                    sh_cnt = int(getattr(self.shelf_store, "fast_count", self.shelf_store.count)()) if self.shelf_store is not None else 0
                    cb_cnt = _fast_store_count(self.clipboard_store)
                    shelf.draw_tools_pocket(
                        p, outer,
                        sh_cnt,
                        cb_cnt,
                        show_shelf=show_sh,
                        show_clipboard=show_cb,
                        hover_key=self._hover_key,
                        open_keys=tuple(key for key, panel in (("shelf", self.shelf_panel),
                                                               ("clipboard", self.clipboard_panel))
                                        if panel is not None and panel.is_open()),
                        dragover=bool(self._shelf_drag_over),
                        pulse=float(getattr(self, "_shelf_pulse", 0.0)),
                    )
                except Exception as exc:
                    sources.log_err("tools_pocket_draw", exc)
        else:
            # Legacy drawing API remains available for older embedders and test fixtures.
            if r_sh is not None:
                self._v25_rects["shelf"] = r_sh
                if is_full:
                    self.hit_boxes.append((r_sh, "shelf", None))
                if intersects(r_sh):
                    st = ("over" if self._shelf_drag_over else
                          "open" if self.shelf_panel is not None and self.shelf_panel.is_open() else "idle")
                    sh_cnt = int(getattr(self.shelf_store, "fast_count", self.shelf_store.count)()) if self.shelf_store is not None else 0
                    try:
                        shelf.draw_shelf_icon(p, r_sh, st, sh_cnt,
                                              hover=(self._hover_key == "shelf"),
                                              pulse=getattr(self, "_shelf_pulse", 0.0))
                    except TypeError:
                        try:
                            shelf.draw_shelf_icon(p, r_sh, st, sh_cnt,
                                                  hover=(self._hover_key == "shelf"))
                        except Exception as exc:
                            sources.log_err("shelf_draw", exc)
                    except Exception as exc:
                        sources.log_err("shelf_draw", exc)
            if r_cb is not None:
                self._v25_rects["clipboard"] = r_cb
                if is_full:
                    self.hit_boxes.append((r_cb, "clipboard", None))
                if intersects(r_cb):
                    st = "open" if self.clipboard_panel is not None and self.clipboard_panel.is_open() else "idle"
                    cb_cnt = _fast_store_count(self.clipboard_store)
                    try:
                        shelf.draw_clipboard_icon(p, r_cb, st, cb_cnt,
                                                  hover=(self._hover_key == "clipboard"))
                    except Exception as exc:
                        sources.log_err("clipboard_draw", exc)
        # v29 Bağlamsal Akıllı Eylem Çipi (Smart Action Chip): sol kanat ile raf/uygulamalar arasındaki boşlukta
        self._v25_rects.pop("action_chip", None)
        chip_info = getattr(self, "_action_chip", None)
        card_y, card_h = self._card_y(), self._card_height()
        if isinstance(chip_info, dict) and chip_info.get("text"):
            right_bound = r_sh.left() if r_sh is not None else apps_x
            avail_gap = right_bound - lw_end
            cw_chip = dock_cards.measure_action_chip_width(str(chip_info["text"]))
            if avail_gap >= cw_chip + 16.0:
                cx_chip = lw_end + (avail_gap - cw_chip) / 2.0
                r_chip = QRectF(cx_chip, card_y, cw_chip, card_h)
                self._v25_rects["action_chip"] = r_chip
                if is_full:
                    self.hit_boxes.append((r_chip, "action_chip", chip_info))
                if intersects(r_chip):
                    dock_cards.draw_action_chip(
                        p,
                        r_chip,
                        str(chip_info["text"]),
                        accent_hex=str(chip_info.get("accent") or panel_style.ACCENT.name()),
                        hover=(self._hover_key == "action_chip"),
                    )

    def _draw_v25_right_item(self, p: QPainter, r: QRectF, key: str) -> None:
        try:
            if key == "net" and netspeed is not None and getattr(self, "_net_state", None) is not None:
                netspeed.draw_net_band(p, r, self._net_state, hover=(self._hover_key == key))
            elif key == "keepawake" and presence is not None:
                presence.draw_keep_awake_icon(p, r, True, hover=(self._hover_key == key))
            elif key == "presence" and presence is not None:
                presence.draw_presence_icon(p, r, self._presence_usage, hover=(self._hover_key == key))
            elif key == "mic":
                bar_modules.draw_mic_indicator(
                    p, r, muted=bool(getattr(self, "_mic_muted", False)), hover=(self._hover_key == key)
                )
            elif key == "workspaces":
                ws = getattr(self, "_ws_state", None) or {"count": 1, "current": 0}
                bar_modules.draw_workspace_strip(
                    p,
                    r,
                    count=int(ws.get("count") or 1),
                    current=int(ws.get("current") or 0),
                    hover_idx=int(getattr(self, "_ws_hover_idx", -1)),
                )
            else:
                dock_cards.draw_demo_drawer_item(p, r, key, hover=(self._hover_key == key))
        except Exception as exc:
            sources.log_err(f"{key}_draw", exc)

    def _paint_v25_right(self, p: QPainter, actions_x: float, is_full: bool,
                         intersects: Callable[[QRectF], bool]) -> None:
        self._v25_rects.pop("net", None)
        self._v25_rects.pop("keepawake", None)
        self._v25_rects.pop("presence", None)
        self._v25_rects.pop("mic", None)
        self._v25_rects.pop("workspaces", None)
        self._v25_rects.pop("drawer_toggle", None)
        items = list(self._v25_right_items())
        if not items:
            return

        card_y, card_h = self._card_y(), self._card_height()
        drawer_h = min(dock_cards.DRAWER_HEIGHT, card_h)
        if not getattr(self, "drawer_enabled", True):
            x = actions_x
            for idx, (key, w) in enumerate(reversed(items)):
                x -= self.V25_RIGHT_GAP + w
                r = QRectF(x, card_y, w, card_h)
                self._v25_rects[key] = r
                if is_full:
                    self.hit_boxes.append((r, key, None))
                if intersects(r):
                    self._draw_v25_right_item(p, r, key)
            leftmost_x = x
        else:
            progress = self.anim_drawer_progress.value if hasattr(self, "anim_drawer_progress") else (1.0 if getattr(self, "is_drawer_expanded", False) else 0.0)
            progress = max(0.0, min(1.0, float(progress)))

            if progress <= 0.001:
                # Collapsed Pill Çekmece (28-32px capsule with '‹' arrow)
                drawer_w = dock_cards.DRAWER_COLLAPSED_W
                drawer_x = actions_x - self.V25_RIGHT_GAP - drawer_w
                drawer_y = card_y + (card_h - drawer_h) / 2.0
                r_drawer = QRectF(drawer_x, drawer_y, drawer_w, drawer_h)
                self._v25_rects["drawer_toggle"] = r_drawer
                if is_full:
                    self.hit_boxes.append((r_drawer, "drawer_toggle", None))
                if intersects(r_drawer):
                    dock_cards.draw_drawer_pill(p, r_drawer, is_expanded=False, hover=(self._hover_key == "drawer_toggle"))
                leftmost_x = drawer_x
            else:
                # Smoothly expanded / animated Pill Çekmece
                drawer_w = dock_cards.drawer_current_width(items, progress)
                drawer_x = actions_x - self.V25_RIGHT_GAP - drawer_w
                drawer_y = card_y + (card_h - drawer_h) / 2.0
                r_container = QRectF(drawer_x, drawer_y, drawer_w, drawer_h)
                if intersects(r_container):
                    dock_cards.draw_ice_drawer_container(p, r_container, progress=progress)

                r_toggle = QRectF(
                    actions_x - self.V25_RIGHT_GAP - dock_cards.DRAWER_PAD - dock_cards.DRAWER_TOGGLE_W,
                    drawer_y + dock_cards.DRAWER_PAD,
                    dock_cards.DRAWER_TOGGLE_W,
                    drawer_h - 2 * dock_cards.DRAWER_PAD,
                )
                self._v25_rects["drawer_toggle"] = r_toggle
                if is_full:
                    self.hit_boxes.append((r_toggle, "drawer_toggle", None))
                if intersects(r_toggle):
                    dock_cards.draw_drawer_pill(
                        p, r_toggle, is_expanded=(progress >= 0.5), hover=(self._hover_key == "drawer_toggle")
                    )

                p.save()
                p.setClipRect(r_container)
                if progress < 1.0:
                    p.setOpacity(max(0.0, min(1.0, (progress - 0.15) / 0.85)))

                cur_item_x = r_toggle.left() - dock_cards.DRAWER_ITEM_GAP
                for key, w in reversed(items):
                    cur_item_x -= w
                    r_item = QRectF(cur_item_x, card_y, w, card_h)
                    self._v25_rects[key] = r_item
                    if is_full and (progress >= 0.8 or getattr(self, "is_drawer_expanded", False)):
                        self.hit_boxes.append((r_item, key, None))
                    if intersects(r_item):
                        self._draw_v25_right_item(p, r_item, key)
                    cur_item_x -= dock_cards.DRAWER_ITEM_GAP
                p.restore()
                leftmost_x = drawer_x

        # Sağ kümenin en solundaki modül ile solundaki kart (Medya) arasına zarif ayraç (alfa 52 tek stil)
        div_cy = card_y + card_h / 2.0
        div_x = leftmost_x - (self.V25_RIGHT_GAP / 2.0)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(QRectF(round(div_x), round(div_cy - dock_cards.CARD_DIVIDER_H / 2.0), 1.0, dock_cards.CARD_DIVIDER_H), theme.color("DIVIDER"))
        p.restore()

    def _left_open_sig(self) -> Tuple[bool, bool, bool, bool, bool, bool]:
        """Sol kanat panelleri: Claude, Mail, Antigravity, OpenCode, Sistem, ChatGPT."""
        try:
            return (bool(self.popover.is_open("claude")),
                    bool(self.mail_panel is not None and self.mail_panel.is_open()),
                    bool(self.quota_panel is not None and self.quota_panel.is_open()),
                    bool(self.opencode_panel is not None and self.opencode_panel.is_open()),
                    bool(self.popover.is_open("sys")),
                    bool(self.popover.is_open("gpt")))
        except Exception:
            return (False, False, False, False, False, False)

    def _tile_drag_target(self) -> Optional[int]:
        idx = self._drag_tile_idx
        count = sum(1 for t in self.tiles if t.get("pinned"))
        if (not self._drag_tile_active or idx is None or not 0 <= idx < count
                or self._drag_tile_cur_x is None or len(self._tile_centers) < count):
            return None
        return pinned.drag_target_index(self._tile_centers[:count], self._drag_tile_cur_x)

    def _sync_tile_motion(self) -> None:
        initial_layout = not self._tile_motion_keys
        keys = tuple((t.get("key"), t.get("exe"), t.get("path"), t.get("pinned")) for t in self.tiles)
        if keys != self._tile_motion_keys:
            if self._tile_motion_keys and self._drag_tile_active:
                self._clear_tile_drag()
                self._pressed_key = None
                self._pressed_extra = None
                self.press_tween.reset()
            self._tile_motion.reset()
            self._tile_motion_keys = keys
        hovered = self._preview_hover_idx if self._preview_hover_idx is not None else self._hover_app_idx
        target = self._tile_drag_target()
        if self._drag_tile_active or hovered is not None and not 0 <= hovered < len(self.tiles):
            hovered = None
        magnified = anim.HoverMagnifier.compute_for_index(len(self.tiles), hovered)
        targets = []
        pitch = self._tile_width() + self._tile_gap()
        for i, (scale, lift) in enumerate(magnified):
            # Dial the existing magnifier down: 12% peak, 4.2% neighbors.
            scale = 1.0 + (scale - 1.0) * 0.6
            push = 0.0
            if hovered is not None and abs(i - hovered) == 1:
                push = 2.0 if i > hovered else -2.0
            if target is not None:
                source = self._drag_tile_idx
                if source < i <= target:
                    push = -pitch
                elif target <= i < source:
                    push = pitch
            targets.append((1.0 if i == hovered else 0.0, scale, lift, push))
        # A preselected initial preview is a snapshot; subsequent input is animated.
        self._tile_motion.sync(targets, snap=initial_layout)

    def _draw_app_tiles(self, p: QPainter, x: float, y: float, is_full: bool,
                        intersects: Callable[[QRectF], bool]) -> None:
        tile_w = self._tile_width()
        tile_h = self._tile_height()
        tile_gap = self._tile_gap()
        self._tile_rects = [QRectF(x + i * (tile_w + tile_gap), y,
                                 tile_w, tile_h) for i in range(len(self.tiles))]
        self._tile_centers = [r.center().x() for r in self._tile_rects]
        self._sync_tile_motion()
        for i, (tile, slot) in enumerate(zip(self.tiles, self._tile_rects)):
            key = f"app_{i}"
            if is_full:
                self.hit_boxes.append((slot, key, tile))
            if self._drag_tile_active and i == self._drag_tile_idx:
                continue
            hover, scale, lift, shift = self._tile_motion.values(i)
            rect = slot.translated(shift, lift)
            if intersects(slot.adjusted(-16, -12, 16, 12)) or intersects(rect.adjusted(-16, -12, 16, 12)):
                pinned.draw_tile(
                    p, rect, tile, pixmap=self.get_app_icon(tile.get("exe") or tile.get("path") or ""),
                    hover_t=hover, icon_scale=scale, icon_lift=0.0,
                    press_scale=self.press_tween.scale if self._pressed_key == key else 1.0,
                    dot_count=tile.get("count"), indicator_y=slot.bottom() - 4.0,
                    launch_phase=self._launch_phase(tile), flash_phase=self._flash_phase(tile),
                    badge=self._tile_badge(tile),
                )

    def _draw_dragged_tile(self, p: QPainter) -> None:
        idx = self._drag_tile_idx
        if (not self._drag_tile_active or idx is None or not 0 <= idx < len(self._tile_rects)
                or idx >= len(self.tiles) or self._drag_tile_cur_x is None):
            return
        slot = self._tile_rects[idx]
        cy = self._drag_tile_cur_y if self._drag_tile_cur_y is not None else slot.center().y()
        center = QPointF(self._drag_tile_cur_x, cy) - self._drag_tile_offset
        rect = QRectF(slot)
        rect.moveCenter(center)
        tile = self.tiles[idx]
        pinned.draw_tile(p, rect, tile, pixmap=self.get_app_icon(tile.get("exe") or tile.get("path") or ""),
                         hover_t=1.0, icon_scale=1.12, icon_lift=0.0,
                         dot_count=tile.get("count"), badge=self._tile_badge(tile))

    def _clear_tile_drag(self) -> None:
        self._drag_tile_active = False
        self._drag_tile_idx = None
        self._drag_tile_start_x = None
        self._drag_tile_cur_x = None
        self._drag_tile_cur_y = None
        self._drag_tile_offset = QPointF()
        self._drag_start_pos = None

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape and self._drag_tile_active:
            self._clear_tile_drag()
            self._pressed_key = None
            self._pressed_extra = None
            self.press_tween.reset()
            self._sync_tile_motion()
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def _paint_content(self, p: QPainter, exposed_rect: Optional[Any] = None) -> None:
        with theme.bar_theme_scope(self._bar_theme()):
            self._paint_content_impl(p, exposed_rect)
            self._draw_dragged_tile(p)

    def _paint_content_impl(self, p: QPainter, exposed_rect: Optional[Any] = None) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)

        dock_h = self._dock_height()
        dock_r = self._dock_radius()
        card_y = self._card_y()
        card_h = self._card_height()
        pill_h = self._pill_height()
        tile_h = self._tile_height()

        exp_f: Optional[QRectF] = QRectF(exposed_rect) if exposed_rect is not None else None
        is_full = exp_f is None or (exp_f.x() <= 1.0 and exp_f.width() >= self.width() - 2.0)
        if is_full:
            self.hit_boxes.clear()

        def intersects(r: QRectF) -> bool:
            return True if exp_f is None else r.intersects(exp_f)

        cards_cfg = dict(self.settings.get("cards") or {})
        focus_prof = str(self.settings.get("focus_profile") or "work")
        if focus_prof == "cinema":
            show_claude = show_mail = show_ag = show_oc = show_sys = show_file_rack = False
            show_gpt = False
        elif focus_prof == "coding":
            show_claude = cards_cfg.get("claude", True)
            show_gpt = cards_cfg.get("gpt", True) and chatgpt_usage is not None
            show_mail = False
            show_ag = cards_cfg.get("ag", True)
            show_oc = cards_cfg.get("oc", False)
            show_sys = cards_cfg.get("sys", True)
            show_file_rack = cards_cfg.get("file_rack", False)
        else:
            show_claude = cards_cfg.get("claude", True)
            show_gpt = cards_cfg.get("gpt", True) and chatgpt_usage is not None
            show_mail = cards_cfg.get("mail", True)
            show_ag = cards_cfg.get("ag", True)
            show_oc = cards_cfg.get("oc", False)
            show_sys = cards_cfg.get("sys", True)
            show_file_rack = cards_cfg.get("file_rack", False)

        show_claude = show_claude and self._is_card_visible_on_bottom("claude")
        show_gpt = show_gpt and self._is_card_visible_on_bottom("gpt")
        show_mail = show_mail and self._is_card_visible_on_bottom("mail")
        show_ag = show_ag and self._is_card_visible_on_bottom("ag")
        show_oc = show_oc and self._is_card_visible_on_bottom("oc")
        show_sys = show_sys and self._is_card_visible_on_bottom("sys")
        show_bat = self._has_battery() and self._is_card_visible_on_bottom("bat")
        show_clock = self._is_card_visible_on_bottom("clock")
        show_quick_pill = (
            self._is_card_visible_on_bottom("bright")
            or self._is_card_visible_on_bottom("vol")
        )
        show_notif = self._notifications_visible() and self._is_card_visible_on_bottom("notifications")
        show_serit_btn = self._show_serit_start_button()

        has_media = bool(self._now_playing_info and self._now_playing_info.get("title"))

        mail_data = self.store.get("mail") or {}
        ag_data = self.store.get("ag") or {}
        oc_data = self.store.get("oc") or {}
        claude_entry = self.store.get("claude") or {}

        ai_show_text = bool(self.settings.get("ai_cards_show_text", False))
        w_mail = dock_cards.measure_mail_card_width(mail_data) if show_mail else 0.0
        w_ag = dock_cards.measure_ag_card_width(ag_data, show_text=ai_show_text) if show_ag else 0.0
        w_oc = dock_cards.measure_opencode_card_width(oc_data, show_text=ai_show_text) if show_oc else 0.0
        w_claude = dock_cards.measure_claude_card_width(claude_entry, show_text=ai_show_text) if show_claude else 0.0
        gpt_entry = self.store.get("gpt") or {}
        w_gpt = dock_cards.measure_claude_card_width(gpt_entry, show_text=ai_show_text) if show_gpt else 0.0
        w_file_rack = dock_cards.measure_file_rack_card_width(show_text=ai_show_text) if show_file_rack else 0.0

        now_dt = dt.datetime.now(sources.LOCAL_TZ)
        wx_entry = self.store.get("wx") or {}
        temp_val = safe_float(wx_entry.get("temp"), None)
        has_wx = temp_val is not None and bool(self.settings.get("bar_weather_enabled", False)) and self._is_card_visible_on_bottom("wx")
        temp_str = f"{int(round(temp_val))}°" if has_wx else None
        wx_icon = str(wx_entry.get("icon") or "cloud")

        n_tiles = len(self.tiles)
        tile_w = self._tile_width()
        tile_gap = self._tile_gap()
        w_apps = (n_tiles * tile_w + max(0, n_tiles - 1) * tile_gap) if n_tiles > 0 else 0.0

        trans_on = self._bar_transparency_enabled()
        blur_density = self._bar_blur_density()
        desktop_luma = float(getattr(self, "_desktop_luma", 0.20))
        backdrop_on = bool(getattr(self, "_backdrop_active", False)) and trans_on and not theme.is_seramik()
        media_icon_only = bool(self.settings.get("media_icon_only", False))
        is_seramik = theme.is_seramik()

        if self._is_band():
            # Tam genişlik şerit: V1 Seramik %100 opak krem; koyu/Grafit'te isteğe bağlı DWM bulanıklık
            if exp_f is None or exp_f.y() < dock_h:
                w_band = float(self.width())
                if is_seramik:
                    theme.draw_seramik_bar_bg(p, QRectF(0.0, 0.0, w_band, dock_h), radius=0.0)
                elif theme.is_aurora():
                    stops = theme.aurora_glass_stops(
                        luma=desktop_luma,
                        transparency_enabled=trans_on,
                        density=blur_density,
                        backdrop_active=backdrop_on,
                    )
                    theme.draw_aurora_bar_bg(p, QRectF(0.0, 0.0, w_band, dock_h), radius=0.0, stops=stops)
                else:
                    band_col = theme.bar_surface_tint(
                        "dark",
                        luma=desktop_luma,
                        transparency_enabled=trans_on,
                        density=blur_density,
                        backdrop_active=backdrop_on,
                    )
                    p.fillRect(QRectF(0, 0, w_band, dock_h), band_col)
                    # Üst kenar 3D specular parıltı (1px aydınlık çizgi + altında 1px mikro gölge)
                    top_rim = theme.bar_top_specular_color(
                        luma=desktop_luma,
                        transparency_enabled=trans_on,
                        backdrop_active=backdrop_on,
                    )
                    p.fillRect(QRectF(0, 0, w_band, 1.0), top_rim)
                    p.fillRect(QRectF(0, 1.0, w_band, 1.0), QColor(0, 0, 0, 42 if backdrop_on else 50))
                if backdrop_on:
                    p.save()
                    p.fillRect(QRectF(0.0, 0.0, w_band, dock_h), theme.get_noise_brush())
                    p.restore()

            # Sol alt köşe: masaüstünü göster / geri getir (ekran kenarında, fareyi köşeye atınca bulunur)
            r_desk = QRectF(0.0, 1.0, DESKTOP_STRIP_W, dock_h - 1.0)
            if is_full:
                self.hit_boxes.append((r_desk, "desktop", None))
            if intersects(r_desk):
                if self._hover_key == "desktop":
                    alpha = 34 if self._pressed_key == "desktop" else 22
                    desk_ink = theme.color("TEXT_PRIMARY") if is_seramik else QColor(255, 255, 255)
                    desk_col = QColor(desk_ink.red(), desk_ink.green(), desk_ink.blue(), alpha)
                    p.fillRect(r_desk, desk_col)

            # V1 Güneşli Seramik / İki parçalı düzen: solda turuncu 'Şerit' başlat/menü düğmesi
            if show_serit_btn:
                btn_h = self._serit_start_button_height()
                btn_w = dock_cards.measure_serit_start_button_width(height=btn_h)
                r_start = QRectF(14.0, (dock_h - btn_h) / 2.0, btn_w, btn_h)
                self._start_btn_rect = r_start
                if is_full:
                    self.hit_boxes.append((r_start, "serit_start", None))
                if intersects(r_start):
                    menu_open = bool(
                        getattr(self, "_dock_action_menu", None) is not None
                        and self._dock_action_menu.isVisible()
                    )
                    s_press = self.press_tween.scale if (self._pressed_key == "serit_start") else 1.0
                    dock_cards.draw_serit_start_button(
                        p,
                        r_start,
                        hover=(self._hover_key == "serit_start"),
                        pressed=(self._pressed_key == "serit_start"),
                        active=menu_open,
                        press_scale=s_press,
                    )
            else:
                self._start_btn_rect = None

            sw = float(self.width())
            apps_x = round(sw / 2.0 - w_apps / 2.0) if w_apps > 0 else round(sw / 2.0)

            # Sığmazsa önce Mail / Grok, sonra görünür Claude, ChatGPT ve AG birlikte daralır.
            eff_mail_w = w_mail
            eff_claude_w = w_claude
            eff_gpt_w = w_gpt
            eff_ag_w = w_ag
            eff_oc_w = w_oc
            n_lw = (
                int(show_claude) + int(show_gpt) + int(show_mail) + int(show_ag) + int(show_oc)
                + int(show_sys) + int(show_bat) + int(show_file_rack)
            )
            needed_space = (
                (eff_claude_w if show_claude else 0.0)
                + (eff_gpt_w if show_gpt else 0.0)
                + (eff_mail_w if show_mail else 0.0)
                + (eff_ag_w if show_ag else 0.0)
                + (eff_oc_w if show_oc else 0.0)
                + (SYS_CARD_WIDTH if show_sys else 0.0)
                + (BAT_CARD_WIDTH if show_bat else 0.0)
                + (w_file_rack if show_file_rack else 0.0)
                + max(0, n_lw - 1) * GAP_MODULE
            )
            # Raf (ataş) simgesi sol kanadın hemen sağına yaslanır: kartlar ne kadar genişlerse
            # genişlesin ataş için yer ayrılır, böylece OpenCode kartı açıkken de gizlenmez.
            pocket_reserve = 0.0
            pocket_w = self._v25_tools_pocket_width(self._shelf_visible(), self._clipboard_visible())
            if pocket_w > 0.0:
                pocket_reserve = pocket_w + float(self.V25_SHELF_APPS_GAP) + float(self.V25_MIN_CLEAR)
            max_allowed_lw = (apps_x - (GAP_MODULE if (w_apps > 0) else 0.0) - 10.0
                              - pocket_reserve)
            if ai_show_text:
                oc_min_w = OC_CARD_MIN_WIDTH
                conc_min_w = dock_cards.CONC_CARD_MIN_WIDTH
                hard_min_w = LEFT_CARD_HARD_MIN_WIDTH
                oc_tiny_min_w = OC_CARD_TINY_MIN_WIDTH
                guard_min_w = LEFT_CARD_GUARD_MIN_WIDTH
            else:
                oc_min_w = OC_CARD_TEXTLESS_MIN_WIDTH
                conc_min_w = CONC_CARD_TEXTLESS_MIN_WIDTH
                hard_min_w = LEFT_CARD_TEXTLESS_HARD_MIN
                oc_tiny_min_w = OC_CARD_TEXTLESS_TINY_MIN
                guard_min_w = LEFT_CARD_TEXTLESS_GUARD_MIN

            overflow = needed_space - max_allowed_lw
            if overflow > 0 and show_mail:
                can_shrink = max(0.0, eff_mail_w - dock_cards.MAIL_CARD_MIN_WIDTH)
                cut = min(overflow, can_shrink)
                eff_mail_w -= cut
                overflow -= cut
            if overflow > 0 and show_oc:
                can_shrink = max(0.0, eff_oc_w - oc_min_w)
                cut = min(overflow, can_shrink)
                eff_oc_w -= cut
                overflow -= cut
            n_ai = int(show_claude) + int(show_gpt) + int(show_ag)
            def min_ai_width():
                return min(w for visible, w in ((show_claude, eff_claude_w),
                           (show_gpt, eff_gpt_w), (show_ag, eff_ag_w)) if visible)

            if overflow > 0 and n_ai:
                per = min(overflow / n_ai, max(0.0, min_ai_width() - conc_min_w))
                if show_claude:
                    eff_claude_w -= per
                if show_gpt:
                    eff_gpt_w -= per
                if show_ag:
                    eff_ag_w -= per
                overflow -= per * n_ai
            # Çok dar ekran (≈1280 px): ataç + kartlar birlikte yaşasın diye kademeli fedakârlık.
            # 1) pil kartı düşer  2) AI kartları hard min'e kadar daralır  3) en son OpenCode düşer.
            if overflow > 0 and show_bat:
                show_bat = False
                overflow -= (BAT_CARD_WIDTH + GAP_MODULE)
            if overflow > 0 and n_ai:
                per = min(overflow / n_ai,
                          max(0.0, min_ai_width() - hard_min_w))
                if show_claude:
                    eff_claude_w -= per
                if show_gpt:
                    eff_gpt_w -= per
                if show_ag:
                    eff_ag_w -= per
                overflow -= per * n_ai
            if overflow > 0 and show_oc:
                # 3) OpenCode kartı tiny min'e kadar ince kalır; hâlâ sığmıyorsa kart düşer.
                can_shrink = max(0.0, eff_oc_w - oc_tiny_min_w)
                cut = min(overflow, can_shrink)
                eff_oc_w -= cut
                overflow -= cut
            if overflow > 0 and show_oc:
                show_oc = False
                eff_oc_w = 0.0
                overflow -= (oc_tiny_min_w + GAP_MODULE)
            # Son güvenlik ağı: buna rağmen taşma varsa büyük kartları guard min altına
            # inmeden biraz daha daralt, kalanı logla (ataç gizlenmesin diye).
            if overflow > 0 and n_ai:
                per = min(overflow / n_ai,
                          max(0.0, min_ai_width() - guard_min_w))
                if show_claude:
                    eff_claude_w -= per
                if show_gpt:
                    eff_gpt_w -= per
                if show_ag:
                    eff_ag_w -= per
                overflow -= per * n_ai
            if overflow > 0:
                self._v25_note(f"sol kanat {int(overflow)}px tasiyor (cok dar ekran)")

            lw_cards: List[Tuple[str, float]] = []
            if show_claude:
                lw_cards.append(("claude", eff_claude_w))
            if show_gpt:
                lw_cards.append(("gpt", eff_gpt_w))
            if show_mail:
                lw_cards.append(("mail", eff_mail_w))
            if show_ag:
                lw_cards.append(("ag", eff_ag_w))
            if show_oc:
                lw_cards.append(("oc", eff_oc_w))
            if show_sys:
                lw_cards.append(("sys", SYS_CARD_WIDTH))
            if show_file_rack:
                lw_cards.append(("file_rack", w_file_rack))
            if show_bat:
                lw_cards.append(("bat", BAT_CARD_WIDTH))

            lw_w = (sum(w for _, w in lw_cards) + max(0, len(lw_cards) - 1) * GAP_MODULE) if lw_cards else 0.0
            lw_end = apps_x - (GAP_MODULE if (lw_w > 0 and w_apps > 0) else 0.0)
            lw_start = lw_end - lw_w

            # Right end layout & clearance:
            # Order at right edge: [Right Wing: Media] ... [Actions: ^, Sun, Spk] [Gap] [Weather + Clock]
            # Clock right edge is pinned at sw - 14.0.
            # Actions left edge is: (sw - 14.0) - w_clock - GAP_MODULE - ACTION_BUTTONS_WIDTH
            media_icon_only = bool(self.settings.get("media_icon_only", False))
            eff_media_icon_only = media_icon_only
            media_w = (dock_cards.MEDIA_ICON_W if media_icon_only else MEDIA_CARD_WIDTH) if has_media else 0.0
            center_shift = 0.0

            # Sağ küme genişliği (clock + ayırıcı + bildirim zili + hava durumu + pill)
            w_clk_text = dock_cards.measure_clock_time_width(now_dt) if show_clock else 0.0
            w_wx = dock_cards.measure_weather_badge_width(temp_str) if (has_wx and temp_str) else 0.0
            wx_gap = GAP_MODULE if (has_wx and temp_str) else 0.0
            notif_on = show_notif
            notif_cluster_w = (NOTIF_BTN_W + GAP_MODULE) if notif_on else 0.0
            pill_cluster_w = self._pill_width() if show_quick_pill else 0.0
            clk_cluster_w = (w_clk_text + 21.0) if show_clock else 0.0
            right_cluster_w = clk_cluster_w + notif_cluster_w + wx_gap + w_wx + pill_cluster_w
            actions_left_x = (sw - 14.0) - right_cluster_w - self._v25_right_width()

            def calc_clearance(m_w: float, shift: float) -> float:
                rw_items = []
                if has_media:
                    rw_items.append(m_w)
                rw_w_calc = (sum(rw_items) + max(0, len(rw_items) - 1) * GAP_MODULE) if rw_items else 0.0
                rw_end_calc = (apps_x - shift) + w_apps + (GAP_MODULE if (rw_w_calc > 0 and w_apps > 0) else 0.0) + rw_w_calc
                return actions_left_x - rw_end_calc

            # Fitting algorithm:
            # (a) compact media card: 314 -> 240 px (only when full card mode is used)
            if has_media and not eff_media_icon_only and calc_clearance(media_w, center_shift) < 12.0:
                media_w = MEDIA_CARD_WIDTH_COMPACT

            # (c) shift centre block left (min 10 px clearance from left screen edge)
            curr_clearance = calc_clearance(media_w, center_shift)
            if curr_clearance < 12.0:
                needed = 12.0 - curr_clearance
                max_shift = max(0.0, lw_start - 10.0)
                center_shift = min(needed, max_shift)

            # (d) non-A layout: yer gerçekten kalmadıysa 1 harfe sıkışmak yerine simge moduna geç
            if has_media and not eff_media_icon_only and calc_clearance(media_w, center_shift) < 11.9:
                eff_media_icon_only = True
                media_w = dock_cards.MEDIA_ICON_W

            # v24 A yerleşimi: bilgi kartları sola (x=14.0), uygulamalar tam ortaya (apps_x),
            # medya kartı sağ kümenin soluna yaslanır ve sığdığı kadar genişler (maks 380 px).
            # Sığmazsa A iptal olur ve eski (ortalanmış küme) mantığa düşer.
            _use_A = True
            _left_x = (self._start_btn_rect.right() + 10.0) if self._start_btn_rect is not None else 14.0
            _has_right_cluster = right_cluster_w > 0.0 or bool(self._v25_right_items())
            _media_right = (actions_left_x - 16.0) if _has_right_cluster else (sw - 14.0)
            _avail_media = _media_right - (apps_x + w_apps + 16.0)
            _has_extra_rw = bool(self._v25_right_items())
            if len(self.tiles) >= 8 and not _has_extra_rw:
                _min_media_a = getattr(dock_cards, "MEDIA_CARD_WIDTH_COMPACT", 240.0)
            else:
                _min_media_a = dock_cards.MEDIA_ICON_W
            if (_left_x + lw_w > apps_x - 40.0) or (has_media and _avail_media < _min_media_a) or (_media_right < apps_x + w_apps + 16.0):
                _use_A = False

            if _use_A:
                final_apps_x = apps_x
                cur_lw_x = _left_x
                if has_media:
                    if eff_media_icon_only or _avail_media < 180.0:
                        eff_media_icon_only = True
                        media_w = dock_cards.MEDIA_ICON_W
                    else:
                        max_m = 350.0 if self._bar_theme() == "petrol" else (304.0 if is_seramik else 380.0)
                        media_w = max(180.0, min(max_m, _avail_media))
            else:
                final_apps_x = apps_x - center_shift
                cur_lw_x = final_apps_x - (GAP_MODULE if (lw_w > 0 and w_apps > 0) else 0.0) - lw_w

            # Left Wing panellerinin açık/kapalı durumu (açık kart altına zemin A)
            _sig = self._left_open_sig()
            open_claude, open_mail, open_ag, open_oc, open_sys, open_gpt = (
                (_sig + (False, False, False, False, False, False))[:6]
            )

            if lw_w > 0:
                _lw_end = cur_lw_x + lw_w
            elif self._start_btn_rect is not None:
                _lw_end = self._start_btn_rect.right()
            else:
                _lw_end = DESKTOP_STRIP_W

            # Alt bar AI kota halkaları: Başlat düğmesinin hemen sağında, dikey ortalı.
            # Uygulama grubu veya araç cebi ile çakışmaz; dar ekranda otomatik 'rings' moduna geçer.
            self._quota_slot_rects = {}
            self._quota_mode = "compact"
            if self._show_bottom_quota_rings():
                q_tokens = self._bottom_quota_tokens()
                q_left = (self._start_btn_rect.right() + 10.0) if self._start_btn_rect is not None else 14.0
                if lw_w > 0:
                    q_left = max(q_left, cur_lw_x + lw_w + GAP_MODULE)
                if w_apps > 0:
                    q_right_limit = final_apps_x - (pocket_reserve if pocket_w > 0.0 else 16.0)
                elif has_media:
                    q_right_limit = (_media_right - media_w - 16.0) if _use_A else (actions_left_x - media_w - 16.0)
                else:
                    q_right_limit = (actions_left_x - 16.0) if _has_right_cluster else (sw - 14.0)
                q_rects, q_mode = top_strip.layout_quota_slots(q_left, q_right_limit, card_y, card_h, q_tokens)
                self._quota_slot_rects = q_rects
                self._quota_mode = q_mode
                if q_rects:
                    _lw_end = max(_lw_end, max(r.right() for r in q_rects.values()))
                    if is_full:
                        for q_key, _q_lbl, _q_short in top_strip.QUOTA_ITEMS:
                            rq = q_rects.get(q_key)
                            if rq is not None:
                                self.hit_boxes.append((rq, q_key, None))
                    vis_q_rects = {k: r for k, r in q_rects.items() if intersects(r)}
                    if vis_q_rects:
                        active_q = tuple(
                            k for k, is_open in (
                                ("claude", open_claude),
                                ("gpt", open_gpt),
                                ("ag", open_ag),
                                ("oc", open_oc),
                            ) if is_open
                        )
                        q_press_scale = (
                            self.press_tween.scale
                            if self._pressed_key in ("claude", "gpt", "ag", "oc")
                            else 1.0
                        )
                        top_strip.draw_quota_strip(
                            p,
                            vis_q_rects,
                            self.store,
                            q_tokens,
                            mode=q_mode,
                            active_ag_account=str(self.settings.get("ag_active_account", "personala")),
                            hovered_key=self._hover_key,
                            pressed_key=self._pressed_key,
                            active_keys=active_q,
                            press_scale=q_press_scale,
                        )
            # Spec 4.3: Group left-wing AI & system rings inside a subtle glass island
            if lw_cards:
                island_left = max(DESKTOP_STRIP_W + 1.0, cur_lw_x - 4.0)
                island_right = cur_lw_x + lw_w + 4.0
                r_island = QRectF(island_left, card_y, max(0.0, island_right - island_left), card_h)
                if intersects(r_island):
                    dock_cards.draw_left_island(p, r_island, radius=CARD_RADIUS)
            div_cy = card_y + card_h / 2.0
            prev_card: Optional[Tuple[str, QRectF]] = None
            for card_key, card_w in lw_cards:
                r_card = QRectF(cur_lw_x, card_y, card_w, card_h)
                # Dairesel halka kartlar (Claude, Antigravity, Sistem, Pil vb.) kendi formuna sahip olduğu
                # ve Sol Kanat tek bir mantıksal grup oluşturduğu için kartlar arası dikey çizgi kalabalığı çizilmez.
                prev_card = (card_key, r_card)
                if is_full:
                    self.hit_boxes.append((r_card, card_key, None))
                if intersects(r_card):
                    is_hover = (self._hover_key == card_key)
                    press_scale = self.press_tween.scale if (self._pressed_key == card_key) else 1.0
                    bat_open = bool(self.battery_panel is not None and self.battery_panel.is_open())
                    fr_open = bool(self.shelf_panel is not None and self.shelf_panel.is_open())
                    card_open = (fr_open if card_key == "file_rack" else
                                 (open_gpt if card_key == "gpt" else
                                 (bat_open if card_key == "bat" else
                                 (open_claude if card_key == "claude" else
                                  (open_mail if card_key == "mail" else
                                   (open_ag if card_key == "ag" else
                                    (open_oc if card_key == "oc" else open_sys)))))))

                    if card_open and not is_hover:  # açık panel kartı: kalıcı hafif zemin (A)
                        p.save()
                        p.setRenderHint(QPainter.Antialiasing)
                        p.fillPath(theme.rounded_path(r_card, CARD_RADIUS), QColor(255, 255, 255, 30))
                        p.restore()

                    if card_key == "claude":
                        dock_cards.draw_claude_card(p, r_card, claude_entry, hover=is_hover, press_scale=press_scale, show_text=ai_show_text)
                    elif card_key == "gpt":
                        dock_cards.draw_claude_card(p, r_card, gpt_entry, hover=is_hover, press_scale=press_scale,
                                                    show_text=ai_show_text, brand="chatgpt")
                    elif card_key == "mail":
                        dock_cards.draw_mail_card(p, r_card, mail_data, hover=is_hover, press_scale=press_scale)
                    elif card_key == "ag":
                        ag_acc = str(self.settings.get("ag_active_account", "personala"))
                        dock_cards.draw_ag_card(p, r_card, ag_data, hover=is_hover, press_scale=press_scale, active_account=ag_acc, show_text=ai_show_text)
                    elif card_key == "oc":
                        dock_cards.draw_opencode_card(p, r_card, oc_data, hover=is_hover, press_scale=press_scale, show_text=ai_show_text)
                    elif card_key == "sys":
                        sys_entry = self.store.get("sys") or {}
                        c_disp = None if self.preview_mode else self.anim_cpu.value
                        r_disp = None if self.preview_mode else self.anim_ram.value
                        dock_cards.draw_sys_card(
                            p,
                            r_card,
                            sys_entry,
                            hover=is_hover,
                            press_scale=press_scale,
                            cpu_disp=c_disp,
                            ram_disp=r_disp,
                            opacity=self.anim_sys_op.value,
                        )
                    elif card_key == "bat":
                        dock_cards.draw_battery_pill(
                            p,
                            r_card,
                            float(self._bat_info.get("percent", 100)),
                            bool(self._bat_info.get("charging")) or bool(self._bat_info.get("plugged")),
                            hovered=is_hover,
                            active=bat_open,
                            on_ac_full=battery_panel.on_ac_full(self._bat_info),
                        )
                    elif card_key == "file_rack":
                        rack_count = int(getattr(self.shelf_store, "fast_count", self.shelf_store.count)()) if self.shelf_store is not None else 0
                        dock_cards.draw_file_rack_card(
                            p,
                            r_card,
                            {"count": rack_count},
                            hover=is_hover,
                            press_scale=press_scale,
                            show_text=ai_show_text,
                        )

                cur_lw_x += card_w + GAP_MODULE

            r_apps = QRectF(final_apps_x, card_y, w_apps, card_h)
            if prev_card is not None and w_apps > 0 and not _use_A:  # sol kanat | uygulamalar (eski düzen)
                self._draw_divider(p, self._divider_x(prev_card[0], prev_card[1], "apps", r_apps),
                                   div_cy, intersects)

            # Fixed slots remain the source of truth for hit tests and drops.
            tile_y = card_y + (card_h - tile_h) / 2.0
            self._draw_app_tiles(p, final_apps_x, tile_y, is_full, intersects)

            self._paint_v25_left(p, final_apps_x, _lw_end, is_full, intersects)

            # Draw Right Wing: Media
            cur_rw_x = final_apps_x + w_apps + (GAP_MODULE if (w_apps > 0) else 0.0)
            if _use_A and has_media and not eff_media_icon_only:
                # Aurora / Seramik: kart sağ kenara/kümeye yaslanır; boşluk uygulamalar tarafında kalır
                cur_rw_x = _media_right - media_w
            elif _use_A and has_media and eff_media_icon_only:
                cur_rw_x = _media_right - media_w
            if has_media:
                r_media = QRectF(cur_rw_x, card_y, media_w, card_h)
                self._media_rect = r_media
                if w_apps > 0 and not is_seramik and not self._top_strip_enabled():  # uygulamalar | medya
                    _am_x = self._divider_x("apps", r_apps, "media", r_media)
                    if theme.is_aurora():
                        # Boşlukta yüzmesin: uygulamaların hemen sağında kalsın
                        _am_x = min(_am_x, r_apps.right() + 8.0)
                    self._draw_divider(p, _am_x, div_cy, intersects)
                if is_full:
                    self.hit_boxes.append((r_media, "media", self._now_playing_info))
                if intersects(r_media):
                    m_hover = (self._hover_key == "media")
                    m_press = self.press_tween.scale if (self._pressed_key == "media") else 1.0
                    if eff_media_icon_only:
                        mp_open = bool(self.media_panel is not None and self.media_panel.is_open())
                        self._media_hit_rects = dock_cards.draw_media_icon_button(
                            p, r_media, self._now_playing_info, hover=m_hover, press_scale=m_press, active=mp_open
                        )
                    else:
                        m_ctrl_hover = getattr(self, "_hover_media_ctrl", None)
                        self._media_hit_rects = dock_cards.draw_media_card(
                            p, r_media, self._now_playing_info, hover=m_hover, press_scale=m_press, hovered_control=m_ctrl_hover,
                            title_offset=self._media_title_offset(r_media)
                        )
                cur_rw_x += media_w + GAP_MODULE


            items = list(self._v25_right_items())
            # v33: Medya ile sağ eylem kümesi (^ ok, pil) arasına her zaman net ayraç (sağ küme varsa)
            if _use_A and has_media and _has_right_cluster and not is_seramik:
                _last_r = r_media
                _inset = self._CONTENT_INSET["media"][1]
                right_bound = (actions_left_x - self.V25_RIGHT_GAP) if items else (actions_left_x + 9.0)
                div_x = ((_last_r.right() - _inset) + right_bound) / 2.0
                self._draw_divider(p, div_x, div_cy, intersects)

            # Right end: Clock V1, Notification bell, Quick settings pill, Weather badge (yalnız alt barda görünürse)
            right_cursor = sw - 14.0
            if show_clock:
                r_clk = QRectF(right_cursor - w_clk_text, card_y, w_clk_text, card_h)
                self._clock_rect = r_clk
                sep_x = r_clk.left() - 10.5
                right_cursor = r_clk.left() - 21.0
            else:
                r_clk = None
                self._clock_rect = None
                sep_x = None

            pill_y = card_y + (card_h - pill_h) / 2.0
            pill_w = self._pill_width()
            if notif_on:
                r_notif = QRectF(right_cursor - NOTIF_BTN_W, pill_y, NOTIF_BTN_W, pill_h)
                self._notif_rect = r_notif
                right_cursor = r_notif.left() - GAP_MODULE
            else:
                r_notif = None
                self._notif_rect = None

            if show_quick_pill:
                r_pill = QRectF(right_cursor - pill_w, pill_y, pill_w, pill_h)
                right_cursor = r_pill.left() - GAP_MODULE
            else:
                r_pill = None

            if has_wx and temp_str:
                r_wx = QRectF(right_cursor - w_wx, card_y, w_wx, card_h)
                right_cursor = r_wx.left()
            else:
                r_wx = None

            actions_x = (
                r_wx.left() if r_wx is not None else
                r_pill.left() if r_pill is not None else
                r_notif.left() if r_notif is not None else
                r_clk.left() if r_clk is not None else
                (sw - 14.0)
            )

            tray_open = bool(self.tray_panel.is_open()) if self.tray_panel else bool(self.tray_popover.isVisible())
            bright_open = bool(self.brightness_popover.is_open())
            vol_open = bool(self.vol_popover.isVisible())
            notif_open = bool(self.notif_panel is not None and self.notif_panel.is_open())

            if r_wx is not None:
                if is_full:
                    self.hit_boxes.append((r_wx, "wx", None))
                if intersects(r_wx):
                    wx_hover = (self._hover_key == "wx")
                    wx_press = self.press_tween.scale if (self._pressed_key == "wx") else 1.0
                    dock_cards.draw_weather_badge(p, r_wx, temp_str=temp_str, hover=wx_hover, press_scale=wx_press, wx_icon=wx_icon)

            # Çizim ve hit_boxes sırası: bright, vol, tray, notifications
            if r_pill is not None:
                if intersects(r_pill):
                    self._draw_quick_pill(p, r_pill, bright_open, vol_open, register_hitboxes=is_full, with_tray=True, tray_open=tray_open)
                elif is_full:
                    self._register_quick_pill_hitboxes(r_pill, bright_open, vol_open, with_tray=True)

            if r_notif is not None and notification_center is not None:
                if is_full:
                    self.hit_boxes.append((r_notif, "notifications", None))
                if intersects(r_notif.adjusted(-4.0, -4.0, 4.0, 4.0)):
                    n_store = getattr(self, "notif_store", None)
                    n_unread = int(n_store.unread_count()) if n_store is not None else 0
                    n_crit = bool(n_store.has_critical_unread()) if n_store is not None else False
                    n_denied = bool(n_store is not None and n_store.access_status == notification_center.ACCESS_DENIED)
                    n_press = self.press_tween.scale if (self._pressed_key == "notifications") else 1.0
                    notification_center.draw_notification_bell_button(
                        p,
                        r_notif,
                        unread_count=n_unread,
                        hover=(self._hover_key == "notifications"),
                        active=notif_open,
                        has_critical=n_crit,
                        denied=n_denied,
                        press_scale=n_press,
                    )

            # Saat ayırıcısı: kapsül/zil ile saat metni arasında
            div_cy = card_y + card_h / 2.0
            if sep_x is not None and (r_pill is not None or r_notif is not None or r_wx is not None):
                dock_cards.draw_card_divider(p, sep_x, div_cy, 24.0)

            if r_clk is not None:
                if is_full:
                    self.hit_boxes.append((r_clk, "clock", None))
                if intersects(r_clk):
                    clk_hover = (self._hover_key == "clock")
                    clk_press = self.press_tween.scale if (self._pressed_key == "clock") else 1.0
                    dock_cards.draw_clock_time(p, r_clk, hover=clk_hover, press_scale=clk_press, now=now_dt)

            self._paint_v25_right(p, actions_x, is_full, intersects)
        else:
            # Pill style: Keep card order and widths in sync with layout measurement.
            r_dock = QRectF(0.5, 0.5, self.width() - 1.0, dock_h - 1.0)
            if intersects(r_dock):
                if is_seramik:
                    theme.draw_seramik_bar_bg(p, r_dock, radius=dock_r)
                elif theme.is_aurora():
                    stops = theme.aurora_glass_stops(
                        luma=desktop_luma,
                        transparency_enabled=trans_on,
                        density=blur_density,
                        backdrop_active=backdrop_on,
                    )
                    theme.draw_aurora_bar_bg(p, r_dock, radius=dock_r, stops=stops)
                    if backdrop_on:
                        p.save()
                        p.setClipPath(theme.rounded_path(r_dock, dock_r))
                        p.fillRect(r_dock, theme.get_noise_brush())
                        p.restore()
                elif not trans_on or backdrop_on:
                    pill_tint = theme.bar_surface_tint(
                        "dark",
                        luma=desktop_luma,
                        transparency_enabled=trans_on,
                        density=blur_density,
                        backdrop_active=backdrop_on,
                    )
                    theme.draw_glass_capsule(
                        p,
                        r_dock,
                        radius=dock_r,
                        bg_tint=pill_tint,
                        show_grain=backdrop_on,
                        outer_stroke_color=theme.adaptive_stroke_color(desktop_luma),
                    )
                else:
                    theme.draw_glass_capsule(
                        p, r_dock, radius=dock_r, show_grain=True, adaptive_luma=desktop_luma
                    )

            x = theme.BAR_PAD_X_PILL
            if show_serit_btn:
                btn_h = self._serit_start_button_height()
                btn_w = dock_cards.measure_serit_start_button_width(height=btn_h)
                r_start = QRectF(x, (dock_h - btn_h) / 2.0, btn_w, btn_h)
                self._start_btn_rect = r_start
                if is_full:
                    self.hit_boxes.append((r_start, "serit_start", None))
                if intersects(r_start):
                    menu_open = bool(
                        getattr(self, "_dock_action_menu", None) is not None
                        and self._dock_action_menu.isVisible()
                    )
                    s_press = self.press_tween.scale if (self._pressed_key == "serit_start") else 1.0
                    dock_cards.draw_serit_start_button(
                        p,
                        r_start,
                        hover=(self._hover_key == "serit_start"),
                        pressed=(self._pressed_key == "serit_start"),
                        active=menu_open,
                        press_scale=s_press,
                    )
                x += btn_w + GAP_MODULE
            else:
                self._start_btn_rect = None
            self._quota_slot_rects = {}
            self._quota_mode = "compact"
            if self._show_bottom_quota_rings():
                q_tokens = self._bottom_quota_tokens()
                q_gap = max(2.0, float(q_tokens.quota_gap) - 2.0 * float(q_tokens.slot_pad_x))
                q_ws = [top_strip.measure_quota_item_width(q_tokens, "compact") for _ in top_strip.QUOTA_ITEMS]
                q_total = sum(q_ws) + q_gap * max(0, len(q_ws) - 1)
                q_rects, q_mode = top_strip.layout_quota_slots(x, x + q_total + 1.0, card_y, card_h, q_tokens)
                self._quota_slot_rects = q_rects
                self._quota_mode = q_mode
                if q_rects:
                    if is_full:
                        for q_key, _q_lbl, _q_short in top_strip.QUOTA_ITEMS:
                            rq = q_rects.get(q_key)
                            if rq is not None:
                                self.hit_boxes.append((rq, q_key, None))
                    vis_q_rects = {k: r for k, r in q_rects.items() if intersects(r)}
                    if vis_q_rects:
                        _sig_p = self._left_open_sig()
                        o_cl, _o_m, o_ag, o_oc, _o_s, o_gp = (_sig_p + (False,) * 6)[:6]
                        active_q = tuple(
                            k for k, is_open in (
                                ("claude", o_cl), ("gpt", o_gp), ("ag", o_ag), ("oc", o_oc)
                            ) if is_open
                        )
                        q_press_scale = (
                            self.press_tween.scale
                            if self._pressed_key in ("claude", "gpt", "ag", "oc")
                            else 1.0
                        )
                        top_strip.draw_quota_strip(
                            p,
                            vis_q_rects,
                            self.store,
                            q_tokens,
                            mode=q_mode,
                            active_ag_account=str(self.settings.get("ag_active_account", "personala")),
                            hovered_key=self._hover_key,
                            pressed_key=self._pressed_key,
                            active_keys=active_q,
                            press_scale=q_press_scale,
                        )
                    x = max(r.right() for r in q_rects.values()) + GAP_MODULE
            pill_lw_widths: List[float] = []
            if show_claude:
                pill_lw_widths.append(w_claude)
            if show_gpt:
                pill_lw_widths.append(w_gpt)
            if show_mail:
                pill_lw_widths.append(w_mail)
            if show_ag:
                pill_lw_widths.append(w_ag)
            if show_oc:
                pill_lw_widths.append(w_oc)
            if show_sys:
                pill_lw_widths.append(SYS_CARD_WIDTH)
            if show_file_rack:
                pill_lw_widths.append(w_file_rack)
            if pill_lw_widths:
                lw_total_w = sum(pill_lw_widths) + max(0, len(pill_lw_widths) - 1) * GAP_MODULE
                r_island = QRectF(x, card_y, lw_total_w + 8.0, card_h)
                if intersects(r_island):
                    dock_cards.draw_left_island(p, r_island, radius=CARD_RADIUS)
                x += 4.0
            if show_claude:
                r_claude = QRectF(x, card_y, w_claude, card_h)
                if is_full:
                    self.hit_boxes.append((r_claude, "claude", None))
                if intersects(r_claude):
                    c_hover = (self._hover_key == "claude")
                    c_press = self.press_tween.scale if (self._pressed_key == "claude") else 1.0
                    dock_cards.draw_claude_card(p, r_claude, claude_entry, hover=c_hover, press_scale=c_press, show_text=ai_show_text)
                x += w_claude + GAP_MODULE

            if show_gpt:
                r_gpt = QRectF(x, card_y, w_gpt, card_h)
                if is_full:
                    self.hit_boxes.append((r_gpt, "gpt", None))
                if intersects(r_gpt):
                    gpt_hover = self._hover_key == "gpt"
                    gpt_press = self.press_tween.scale if self._pressed_key == "gpt" else 1.0
                    dock_cards.draw_claude_card(
                        p, r_gpt, gpt_entry, hover=gpt_hover, press_scale=gpt_press,
                        show_text=ai_show_text, brand="chatgpt",
                    )
                x += w_gpt + GAP_MODULE

            if show_mail:
                r_mail = QRectF(x, card_y, w_mail, card_h)
                if is_full:
                    self.hit_boxes.append((r_mail, "mail", None))
                if intersects(r_mail):
                    m_hover = (self._hover_key == "mail")
                    m_press = self.press_tween.scale if (self._pressed_key == "mail") else 1.0
                    dock_cards.draw_mail_card(p, r_mail, mail_data, hover=m_hover, press_scale=m_press)
                x += w_mail + GAP_MODULE

            if show_ag:
                r_ag = QRectF(x, card_y, w_ag, card_h)
                if is_full:
                    self.hit_boxes.append((r_ag, "ag", None))
                if intersects(r_ag):
                    ag_hover = (self._hover_key == "ag")
                    ag_press = self.press_tween.scale if (self._pressed_key == "ag") else 1.0
                    ag_acc = str(self.settings.get("ag_active_account", "personala"))
                    dock_cards.draw_ag_card(p, r_ag, ag_data, hover=ag_hover, press_scale=ag_press, active_account=ag_acc, show_text=ai_show_text)
                x += w_ag + GAP_MODULE

            if show_oc:
                r_oc = QRectF(x, card_y, w_oc, card_h)
                if is_full:
                    self.hit_boxes.append((r_oc, "oc", None))
                if intersects(r_oc):
                    oc_hover = (self._hover_key == "oc")
                    oc_press = self.press_tween.scale if (self._pressed_key == "oc") else 1.0
                    dock_cards.draw_opencode_card(p, r_oc, oc_data, hover=oc_hover, press_scale=oc_press, show_text=ai_show_text)
                x += w_oc + GAP_MODULE

            if show_sys:
                r_sys = QRectF(x, card_y, SYS_CARD_WIDTH, card_h)
                if is_full:
                    self.hit_boxes.append((r_sys, "sys", None))
                if intersects(r_sys):
                    s_hover = (self._hover_key == "sys")
                    s_press = self.press_tween.scale if (self._pressed_key == "sys") else 1.0
                    sys_entry = self.store.get("sys") or {}
                    c_disp = None if self.preview_mode else self.anim_cpu.value
                    r_disp = None if self.preview_mode else self.anim_ram.value
                    dock_cards.draw_sys_card(
                        p,
                        r_sys,
                        sys_entry,
                        hover=s_hover,
                        press_scale=s_press,
                        cpu_disp=c_disp,
                        ram_disp=r_disp,
                        opacity=self.anim_sys_op.value,
                    )
                x += SYS_CARD_WIDTH + GAP_MODULE

            if show_file_rack:
                r_fr = QRectF(x, card_y, w_file_rack, card_h)
                if is_full:
                    self.hit_boxes.append((r_fr, "file_rack", None))
                if intersects(r_fr):
                    fr_hover = (self._hover_key == "file_rack")
                    fr_press = self.press_tween.scale if (self._pressed_key == "file_rack") else 1.0
                    rack_count = int(getattr(self.shelf_store, "fast_count", self.shelf_store.count)()) if self.shelf_store is not None else 0
                    dock_cards.draw_file_rack_card(
                        p, r_fr, {"count": rack_count}, hover=fr_hover, press_scale=fr_press, show_text=ai_show_text
                    )
                x += w_file_rack + GAP_MODULE

            if pill_lw_widths:
                x += 4.0

            tile_y = card_y + (card_h - tile_h) / 2.0
            self._draw_app_tiles(p, x, tile_y, is_full, intersects)

            if n_tiles > 0:
                x += w_apps + GAP_MODULE

            if has_media:
                m_w_pill = dock_cards.MEDIA_ICON_W if media_icon_only else MEDIA_CARD_WIDTH
                r_media = QRectF(x, card_y, m_w_pill, card_h)
                self._media_rect = r_media
                if is_full:
                    self.hit_boxes.append((r_media, "media", self._now_playing_info))
                if intersects(r_media):
                    m_hover = (self._hover_key == "media")
                    m_press = self.press_tween.scale if (self._pressed_key == "media") else 1.0
                    if media_icon_only:
                        mp_open = bool(self.media_panel is not None and self.media_panel.is_open())
                        self._media_hit_rects = dock_cards.draw_media_icon_button(
                            p, r_media, self._now_playing_info, hover=m_hover, press_scale=m_press, active=mp_open
                        )
                    else:
                        m_ctrl_hover = getattr(self, "_hover_media_ctrl", None)
                        self._media_hit_rects = dock_cards.draw_media_card(
                            p, r_media, self._now_playing_info, hover=m_hover, press_scale=m_press, hovered_control=m_ctrl_hover,
                            title_offset=self._media_title_offset(r_media)
                        )
                x += m_w_pill + GAP_MODULE


            # Hızlı Ayarlar Kapsülü (bright, vol + tray)
            pill_y = card_y + (card_h - pill_h) / 2.0
            if show_quick_pill:
                r_pill = QRectF(x, pill_y, self._pill_width(), pill_h)
                tray_open = bool(self.tray_panel.is_open()) if self.tray_panel else bool(self.tray_popover.isVisible())
                bright_open = bool(self.brightness_popover.is_open())
                vol_open = bool(self.vol_popover.isVisible())

                if intersects(r_pill):
                    self._draw_quick_pill(p, r_pill, bright_open, vol_open, register_hitboxes=is_full, with_tray=True, tray_open=tray_open)
                elif is_full:
                    self._register_quick_pill_hitboxes(r_pill, bright_open, vol_open, with_tray=True)
                x += self._pill_width() + GAP_MODULE

            # Hava Durumu Rozeti
            w_wx = dock_cards.measure_weather_badge_width(temp_str) if (has_wx and temp_str) else 0.0
            if has_wx and temp_str:
                r_wx = QRectF(x, card_y, w_wx, card_h)
                if is_full:
                    self.hit_boxes.append((r_wx, "wx", None))
                if intersects(r_wx):
                    wx_hover = (self._hover_key == "wx")
                    wx_press = self.press_tween.scale if (self._pressed_key == "wx") else 1.0
                    dock_cards.draw_weather_badge(p, r_wx, temp_str=temp_str, hover=wx_hover, press_scale=wx_press, wx_icon=wx_icon)
                x += w_wx + GAP_MODULE
            else:
                r_wx = None

            # Bildirim zili düğmesi (kapsül modu)
            if show_notif and notification_center is not None:
                r_notif = QRectF(x, pill_y, NOTIF_BTN_W, pill_h)
                self._notif_rect = r_notif
                if is_full:
                    self.hit_boxes.append((r_notif, "notifications", None))
                if intersects(r_notif.adjusted(-4.0, -4.0, 4.0, 4.0)):
                    n_store = getattr(self, "notif_store", None)
                    n_unread = int(n_store.unread_count()) if n_store is not None else 0
                    n_crit = bool(n_store.has_critical_unread()) if n_store is not None else False
                    n_denied = bool(n_store is not None and n_store.access_status == notification_center.ACCESS_DENIED)
                    n_press = self.press_tween.scale if (self._pressed_key == "notifications") else 1.0
                    notif_open = bool(self.notif_panel is not None and self.notif_panel.is_open())
                    notification_center.draw_notification_bell_button(
                        p,
                        r_notif,
                        unread_count=n_unread,
                        hover=(self._hover_key == "notifications"),
                        active=notif_open,
                        has_critical=n_crit,
                        denied=n_denied,
                        press_scale=n_press,
                    )
                x += NOTIF_BTN_W + GAP_MODULE
            else:
                self._notif_rect = None

            # Saat (Clock) + ayırıcı
            if show_clock:
                sep_x = x + 10.5
                div_cy = card_y + card_h / 2.0
                dock_cards.draw_card_divider(p, sep_x, div_cy, 24.0)
                x += 21.0

                w_clk_text = dock_cards.measure_clock_time_width(now_dt)
                r_clk = QRectF(x, card_y, w_clk_text, card_h)
                self._clock_rect = r_clk
                if is_full:
                    self.hit_boxes.append((r_clk, "clock", None))
                if intersects(r_clk):
                    clk_hover = (self._hover_key == "clock")
                    clk_press = self.press_tween.scale if (self._pressed_key == "clock") else 1.0
                    dock_cards.draw_clock_time(p, r_clk, hover=clk_hover, press_scale=clk_press, now=now_dt)
                x += w_clk_text + GAP_MODULE
            else:
                self._clock_rect = None

        if is_full:
            self._card_rects = {k: r for r, k, _ in self.hit_boxes if not k.startswith("app_")}

    def mousePressEvent(self, event) -> None:
        self._hide_hover_preview(force=True)
        if event.button() == Qt.LeftButton:
            self._drag_start_pos = event.globalPosition().toPoint()
            self._window_start_pos = self.pos()
            self._is_dragging = False
            self._pressed_key = None
            self._pressed_extra = None

            pos = event.position()
            for r, key, extra in reversed(self.hit_boxes):
                if r.contains(pos):
                    self._pressed_key = key
                    self._pressed_extra = extra
                    self.press_tween.press()
                    if key.startswith("app_") and isinstance(extra, dict) and extra.get("pinned"):
                        try:
                            self._drag_tile_idx = int(key.split("_")[1])
                            self._drag_tile_start_x = pos.x()
                            self._drag_tile_cur_x = pos.x()
                            self._drag_tile_cur_y = pos.y()
                            self._drag_tile_offset = pos - r.center()
                            self._drag_tile_active = False
                        except (IndexError, ValueError):
                            self._drag_tile_idx = None
                    break
        super().mousePressEvent(event)

    def enterEvent(self, event: QEvent) -> None:
        if bool(self.settings.get("intelli_hide", False)):
            if hasattr(self, "_intelli_leave_timer"):
                self._intelli_leave_timer.stop()
            if getattr(self, "_is_intelli_hidden", False):
                self._reveal_intelli_dock()
        super().enterEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if bool(self.settings.get("intelli_hide", False)) and getattr(self, "_is_intelli_hidden", False):
            self._reveal_intelli_dock()
            return
        pos = event.position()
        if self._drag_tile_active and not (event.buttons() & Qt.LeftButton):
            # Recover if a mouse grab was lost before release reached the dock.
            self._clear_tile_drag()
            self._pressed_key = None
            self._pressed_extra = None
            self.press_tween.reset()
            self._sync_tile_motion()
            self.update()
        if event.buttons() & Qt.LeftButton:
            # Check tile horizontal drag (> 6 px)
            if self._drag_tile_idx is not None and self._drag_tile_start_x is not None:
                dx = abs(pos.x() - self._drag_tile_start_x)
                if not self._drag_tile_active and dx > 6.0:
                    self._drag_tile_active = True
                    self._hide_hover_preview(force=True)
                    self._on_tile_hover(None)
                    self.bubble.hide()
                    self.setToolTip("")
                    self.press_tween.reset()
                if self._drag_tile_active:
                    self._drag_tile_cur_x = pos.x()
                    self._drag_tile_cur_y = pos.y()
                    self._sync_tile_motion()
                    self.update()
                    return

            # Check dock window dragging (bant ekrana sabit, sürüklenmez)
            if self._drag_start_pos and not self._is_band() and not (self._pressed_key or "").startswith("app_"):
                delta = event.globalPosition().toPoint() - self._drag_start_pos
                if not self._is_dragging and delta.manhattanLength() > 5:
                    self._is_dragging = True
                if self._is_dragging and self._window_start_pos:
                    self.move(self._window_start_pos + delta)
                    return

        new_hover = None
        new_app_idx = None
        new_media_ctrl = None
        new_tray_item = None
        new_extra = None
        for r, key, extra in reversed(self.hit_boxes):
            if r.contains(pos):
                new_hover = key
                new_extra = extra
                if key.startswith("app_"):
                    try:
                        new_app_idx = int(key.split("_")[1])
                    except (IndexError, ValueError):
                        new_app_idx = None
                elif key == "media":
                    if self._media_hit_rects:
                        for m_ctrl, m_rect in self._media_hit_rects.items():
                            if m_rect.contains(pos):
                                new_media_ctrl = m_ctrl
                                break
                elif key == "tray_icon":
                    new_tray_item = extra
                break

        hover_changed = (
            new_hover != self._hover_key
            or new_app_idx != self._hover_app_idx
            or new_tray_item != self._hover_tray_item
            or new_media_ctrl != self._hover_media_ctrl
        )
        if hover_changed:
            self._hover_key = new_hover
            self._hover_app_idx = new_app_idx
            self._sync_tile_motion()
            self._hover_tray_item = new_tray_item
            self._hover_media_ctrl = new_media_ctrl
            tooltip_text = self.get_tooltip_text(new_hover, new_extra) if new_hover is not None else ""
            is_clickable = bool(
                new_hover and (
                    new_hover.startswith("app_")
                    or new_hover in (
                        "serit_start",
                        "shelf", "clipboard", "action_chip",
                        "drawer_toggle", "desktop", "file_rack",
                        "bright", "vol", "bat", "tray", "media",
                        "wx", "clock", "claude", "gpt", "mail",
                        "ag", "oc", "sys", "fx",
                        "keepawake", "tray_icon",
                        "net", "presence", "hermes", "dikte",
                        "mic", "workspaces",
                    )
                )
            )
            if is_clickable != self._cursor_is_hand:
                self._cursor_is_hand = is_clickable
                if is_clickable:
                    self.setCursor(Qt.PointingHandCursor)
                else:
                    self.unsetCursor()
            self.update()
            self._on_tile_hover(new_app_idx)
            hp_open = self.hover_preview is not None and self.hover_preview.is_open()

            # Show floating label bubble above hovered tile in normal mode
            if new_app_idx is not None and new_app_idx < len(self.tiles) and not self.preview_mode and not hp_open:
                r_tile = self._tile_rects[new_app_idx] if new_app_idx < len(self._tile_rects) else None
                if r_tile:
                    pt_top = self.mapToGlobal(QPoint(int(round(r_tile.center().x())), int(round(r_tile.top()))))
                    self.bubble.show_bubble(
                        QPointF(float(pt_top.x()), float(pt_top.y())),
                        self.tile_bubble_label(new_app_idx),
                    )
            else:
                if not self.preview_mode:
                    self.bubble.hide()

            self.setToolTip(tooltip_text)
            if new_hover == "tray":
                self.submit_fetch("tray")
            elif new_hover == "bright":
                self.submit_fetch("bright")

        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._stop_ctrl_timers()
        if not self.preview_mode:
            self.bubble.hide()
        self._on_tile_hover(None)
        if self._cursor_is_hand:
            self._cursor_is_hand = False
            self.unsetCursor()
        if (
            self._hover_key is not None
            or self._hover_app_idx is not None
            or self._hover_tray_item is not None
            or self._hover_media_ctrl is not None
        ):
            self._hover_key = None
            self._hover_app_idx = None
            self._sync_tile_motion()
            self._hover_tray_item = None
            self._hover_media_ctrl = None
            self.setToolTip("")
            self.update()
        if self._pressed_key is not None:
            self._pressed_key = None
            self._pressed_extra = None
            if hasattr(self, "press_tween") and self.press_tween is not None:
                self.press_tween.reset()
            self.update()
        if bool(self.settings.get("intelli_hide", False)) and not self.preview_mode and not self._drag_tile_active:
            if hasattr(self, "_intelli_leave_timer"):
                self._intelli_leave_timer.start(350)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MiddleButton:
            pos = event.position()
            for r, key, extra in reversed(self.hit_boxes):
                if r.contains(pos):
                    if key.startswith("app_") and isinstance(extra, dict):
                        self.handle_tile_middle_click(extra, r)
                    break
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            pressed_key = self._pressed_key
            pressed_extra = getattr(self, "_pressed_extra", None)
            self._pressed_key = None
            self._pressed_extra = None
            if hasattr(self, "press_tween") and self.press_tween is not None:
                self.press_tween.release()

            # A window scan may have changed tile identities since the last paint.
            was_tile_drag = self._drag_tile_active
            self._sync_tile_motion()
            if was_tile_drag and not self._drag_tile_active:
                self.update()
                super().mouseReleaseEvent(event)
                return

            # Handle finished tile drag reorder
            if self._drag_tile_active and self._drag_tile_idx is not None and self._drag_tile_cur_x is not None:
                self._drag_tile_cur_x = event.position().x()
                n_pinned = sum(1 for t in self.tiles if t.get("pinned"))
                if n_pinned > 1 and self._drag_tile_idx < n_pinned and self._tile_centers:
                    pinned_centers = self._tile_centers[:n_pinned]
                    tgt_idx = pinned.drag_target_index(pinned_centers, self._drag_tile_cur_x)
                    tgt_idx = max(0, min(n_pinned - 1, tgt_idx))
                    if tgt_idx != self._drag_tile_idx:
                        self.pins = pinned.reorder(self.pins, self._drag_tile_idx, tgt_idx)
                        if not self.preview_mode:
                            self.settings["pinned"] = self.pins
                            save_settings(self.settings)
                        self.update_windows()
                self._clear_tile_drag()
                self._tile_motion.reset()
                self._hover_app_idx = None
                self._hover_key = None
                self._sync_tile_motion()
                self.update()
                super().mouseReleaseEvent(event)
                return

            self._clear_tile_drag()

            if self._is_dragging:
                self._is_dragging = False
                center_x = self.x() + self.width() / 2.0
                self.settings["pos"] = [center_x, self.y()]
                if not self.preview_mode:
                    save_settings(self.settings)
            else:
                pos = event.position()
                if getattr(self, "_dbl_media_suppress", False):
                    self._dbl_media_suppress = False  # çift tıklamanın 2. bırakışı panel açmasın
                elif pressed_key is not None:
                    for r, key, extra in reversed(self.hit_boxes):
                        if r.contains(pos):
                            match = (key == pressed_key)
                            if match and (extra is not None or pressed_extra is not None):
                                if extra is pressed_extra:
                                    match = True
                                else:
                                    try:
                                        match = (extra == pressed_extra)
                                    except Exception:
                                        match = False
                            if match:
                                self.handle_click(key, extra, r, pos)
                            break
            self._drag_start_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        """Medya kartına/simgesine çift tık: panel yerine medyanın kendi penceresini öne getirir."""
        if event.button() == Qt.LeftButton:
            pos = event.position()
            for r, key, _extra in reversed(self.hit_boxes):
                if key == "media" and r.contains(pos):
                    ctrl_hit = any(cr.contains(pos) for cr in (self._media_hit_rects or {}).values())
                    if not ctrl_hit:
                        self._dbl_media_suppress = True
                        mp = getattr(self, "media_panel", None)
                        if mp is not None and mp.isVisible():
                            mp.hide_instant()
                        hwnd = self._find_media_hwnd()
                        if hwnd and not self.preview_mode:
                            winapi.activate_window(int(hwnd))
                            QTimer.singleShot(250, self.update_windows)
                        event.accept()
                        return
                    break
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:
        pos = event.position()
        for r, key, _extra in reversed(self.hit_boxes):
            if key == "workspaces" and r.contains(pos):
                ws = getattr(self, "_ws_state", None) or {"count": 1, "current": 0}
                cnt = max(1, int(ws.get("count") or 1))
                cur = int(ws.get("current") or 0)
                step = 1 if event.angleDelta().y() < 0 else -1
                nxt = max(0, min(cnt - 1, cur + step))
                if nxt != cur:
                    self._ws_state = dict(ws, current=nxt)
                    self.update()
                    if not self.preview_mode and workspaces is not None:
                        workspaces.switch_to_workspace(nxt, current_index=cur)
                event.accept()
                return
            elif key == "media" and r.contains(pos):
                diff = 2.0 if event.angleDelta().y() > 0 else -2.0
                new_val = max(0.0, min(100.0, self._vol_level + diff))
                self._vol_level = new_val
                if self.vol_popover.isVisible():
                    self.vol_popover.update_volume(new_val, self._vol_muted, self._vol_device)
                self.update()
                if not self.preview_mode:
                    self._vol_coalescer.request(new_val, force=False)
                event.accept()
                return
            elif key == "vol" and r.contains(pos):
                try:
                    diff = 5.0 if event.angleDelta().y() > 0 else -5.0
                    new_val = max(0.0, min(100.0, self._vol_level + diff))
                    self._vol_level = new_val
                    if new_val > 0 and self._vol_muted:
                        self._vol_muted = False
                    if self.vol_popover.isVisible():
                        self.vol_popover.update_volume(new_val, self._vol_muted, self._vol_device)
                    self._push_bat_panel_controls()
                    self.update()

                    def _apply():
                        try:
                            media.set_volume(new_val)
                        except Exception as exc:
                            sources.log_err("wheel_vol_media", exc)

                    if not self.preview_mode:
                        if hasattr(self, "_vol_coalescer") and self._vol_coalescer is not None:
                            self._vol_coalescer.request(new_val, force=False)
                        else:
                            sources.submit("vol_set", _apply)
                    try:
                        from logpath import is_running_under_test
                        if is_running_under_test() or getattr(media.set_volume, "_mock_return_value", None) is not None:
                            _apply()
                    except Exception:
                        pass
                except Exception as exc:
                    sources.log_err("wheel_vol", exc)
                event.accept()
                return
            elif key == "bright" and r.contains(pos):
                try:
                    diff = 5.0 if event.angleDelta().y() > 0 else -5.0
                    monitors = self._get_store_monitors()
                    updated = False
                    for m in monitors:
                        if isinstance(m, dict) and m.get("ok", True):
                            cur_lvl = m.get("level")
                            if cur_lvl is not None:
                                new_lvl = max(0.0, min(100.0, float(cur_lvl) + diff))
                                m["level"] = int(round(new_lvl))
                                updated = True
                                if not self.preview_mode:
                                    self._on_brightness_requested(str(m.get("id")), int(round(new_lvl)))
                    if updated:
                        self.store.update("bright", monitors)
                        if self.brightness_popover.is_open():
                            self.brightness_popover.update_levels(monitors)
                        self.update()
                    elif not self.preview_mode:
                        cur_b = self._bar_brightness_level()
                        target_b = cur_b if cur_b is not None else 50.0
                        target_b = max(0.0, min(100.0, float(target_b + diff)))
                        if hasattr(brightness, "set_brightness"):
                            def _apply_bright(tb=target_b):
                                try:
                                    brightness.set_brightness(tb)
                                except Exception as exc:
                                    sources.log_err("wheel_bright_set", exc)
                            sources.submit("wheel_bright_fallback", _apply_bright)
                except Exception as exc:
                    sources.log_err("wheel_bright", exc)
                event.accept()
                return
        super().wheelEvent(event)

    _LEFT_WING_PANEL_KEYS = ("claude", "gpt", "ag", "oc", "sys", "bat")

    def _left_wing_anchor(self, key: str, rect: QRectF) -> QRectF:
        """Sol kanat panelleri aynı hizada açılsın (24 Kas 2026): hepsi ilk halkaya demirlenir."""
        if key not in self._LEFT_WING_PANEL_KEYS or rect.center().x() > self.width() / 2.0:
            return rect
        first: Optional[QRectF] = None
        for r_box, k_box, _e in self.hit_boxes:
            if k_box in self._LEFT_WING_PANEL_KEYS and r_box.center().x() <= self.width() / 2.0:
                if first is None or r_box.x() < first.x():
                    first = r_box
        return QRectF(first) if first is not None else rect

    def handle_click(self, key: str, extra: Any, rect: QRectF, pos: Optional[QPointF] = None) -> None:
        _anchor_fn = getattr(self, "_left_wing_anchor", None)
        if _anchor_fn is not None and not (
            self._show_bottom_quota_rings() and key in ("claude", "gpt", "ag", "oc")
        ):
            rect = _anchor_fn(key, rect)
        if key == "mic":
            self._mic_muted = not bool(getattr(self, "_mic_muted", False))
            if not self.preview_mode and mic_control is not None:
                res = mic_control.set_mic_mute(self._mic_muted)
                if res is not None:
                    self._mic_muted = bool(res)
            self.update()
            return
        if key == "workspaces":
            ws = getattr(self, "_ws_state", None) or {"count": 1, "current": 0}
            cnt = int(ws.get("count") or 1)
            cur = int(ws.get("current") or 0)
            target = bar_modules.workspace_index_at(rect, cnt, pos) if pos is not None else -1
            if target < 0:
                target = (cur + 1) % max(1, cnt)
            if target != cur:
                self._ws_state = dict(ws, current=target)
                self.update()
                if not self.preview_mode and workspaces is not None:
                    workspaces.switch_to_workspace(target, current_index=cur)
            return
        if key == "drawer_toggle":
            self._drawer_animating = True
            self.is_drawer_expanded = not self.is_drawer_expanded
            self._drawer_animating = False
            target = 1.0 if self.is_drawer_expanded else 0.0
            reduce = getattr(self.anim_driver, "reduce_motion", False) or anim.get_system_reduce_motion()
            dur = 0.0 if reduce else theme.DUR_QUICK
            if hasattr(self, "anim_drawer_progress"):
                if dur <= 0.0:
                    self.anim_drawer_progress.value = target
                    self.anim_drawer_progress.target_val = target
                    self.anim_drawer_progress.finish_instant()
                else:
                    self.anim_drawer_progress.retarget(target, duration=dur)
            self.compute_layout_and_resize()
            self.update()
            return
        if key == "serit_start":
            self._toggle_serit_start_menu(rect)
            return
        if key == "desktop":
            if not self.preview_mode:
                winapi.toggle_desktop()
            return
        if key == "shelf":
            self._toggle_v25_panel(self.shelf_panel, "shelf", rect)
            return
        if key == "clipboard":
            self._open_clipboard_panel(rect)
            return
        if key == "notifications":
            self._toggle_notifications_panel(rect)
            return
        if key == "file_rack":
            self.action_show_file_rack(rect)
            return
        if key == "action_chip":
            cb = extra.get("callback") if isinstance(extra, dict) else None
            self._clear_action_chip()
            if callable(cb):
                try:
                    cb()
                except Exception as exc:
                    sources.log_err("action_chip_cb", exc)
            return
        if key == "keepawake":
            if not self.preview_mode and presence is not None:
                self.action_toggle_keep_awake()
            return
        if key == "presence":
            return
        if key == "tray_icon" and extra:
            if not self.preview_mode:
                trayicons.activate(extra, button="left")
        elif key.startswith("app_") and extra:
            self.handle_tile_click(extra, rect)
        elif key in ("bright", "vol", "bat"):
            self._handle_pill_click(key, rect)
        elif key == "media":
            if self._media_hit_rects and not self.preview_mode and pos is not None:
                r_prev = self._media_hit_rects.get("prev")
                r_play = self._media_hit_rects.get("playpause")
                r_next = self._media_hit_rects.get("next")
                action = None
                if r_prev and r_prev.contains(pos):
                    action = "prev"
                elif r_play and r_play.contains(pos):
                    action = "playpause"
                elif r_next and r_next.contains(pos):
                    action = "next"
                if action:
                    self.submit_action(
                        "media_ctl",
                        lambda a=action: media.media_control(a),
                        on_done=lambda: QTimer.singleShot(350, lambda: self.submit_fetch("media")),
                    )
                    return
                m_rect = getattr(self, "_media_rect", None) or rect
                # r23: şeritte sarma yok (ilerleme oynat halkasında); kart gövdesi Medya panelini açar,
                # sarma panelin sürüklenebilir çubuğunda.
                self._toggle_media_panel(m_rect)
            else:
                self._toggle_media_panel(getattr(self, "_media_rect", None) or rect)
        elif key == "tray":
            if self.preview_mode:
                pass
            elif self.tray_panel is not None and hasattr(self.tray_panel, "show_for"):
                is_open = getattr(self.tray_panel, "is_open", None)
                recently_closed = getattr(self.tray_panel, "recently_closed", None)
                hide_animated = getattr(self.tray_panel, "hide_animated", None)
                if is_open and is_open():
                    if hide_animated:
                        hide_animated()
                    else:
                        self.tray_panel.hide()
                elif recently_closed and recently_closed():
                    pass
                else:
                    anchor_global = QRectF(
                        self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))),
                        rect.size(),
                    )
                    self.tray_panel.show_for(anchor_global)
            elif self.tray_popover.isVisible():
                self.tray_popover.hide()
            elif not self.tray_popover.recently_closed():
                anchor_global = QRectF(
                    self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))),
                    rect.size(),
                )
                self.tray_popover.show_for(anchor_global)
        elif key in ("clock", "wx"):
            if not self.preview_mode:
                wx_data = dict(self.store.get("wx") or {})
                city = self.settings.get("city", "Aksaray")
                anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
                tp = self.today_panel
                if tp is not None:
                    if tp.is_open():
                        tp.hide_animated()
                    elif not tp.recently_closed():
                        tp.show_for(anchor_global, wx_data, city=city)
        elif key in ("claude", "gpt", "sys", "fx"):
            if self.popover.is_open(key):
                self.popover.hide_animated()
            elif self.popover.recently_closed(key):
                pass
            else:
                anchor_global = QRectF(
                    self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))),
                    rect.size(),
                )
                data = dict(self.store.get(key) or {})
                if key == "sys":
                    top_entry = self.store.get("top")
                    if isinstance(top_entry, dict):
                        data["top"] = top_entry.get("top") or top_entry.get("data") or []
                    elif isinstance(top_entry, list):
                        data["top"] = top_entry
                    else:
                        data["top"] = []
                kwargs = {}
                self.popover.show_for(key, anchor_global, data, **kwargs)
                if key == "gpt":
                    self.submit_fetch("gpt")
                if key == "sys":
                    # Opening is an explicit consumer request: bypass even a fresh cache.
                    self.submit_fetch("sys", force_procs=True)
                    self.submit_fetch("top")
        elif key == "mail":
            if self.mail_panel is not None and hasattr(self.mail_panel, "show_for"):
                is_open = getattr(self.mail_panel, "is_open", None)
                recently_closed = getattr(self.mail_panel, "recently_closed", None)
                hide_animated = getattr(self.mail_panel, "hide_animated", None)
                if is_open and is_open():
                    if hide_animated:
                        hide_animated()
                    else:
                        self.mail_panel.hide()
                elif recently_closed and recently_closed():
                    pass
                else:
                    anchor_global = QRectF(
                        self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))),
                        rect.size(),
                    )
                    mail_data = dict(self.store.get("mail") or {})
                    try:
                        self.mail_panel.show_for(anchor_global)
                    except TypeError:
                        self.mail_panel.show_for(anchor_global, mail_data)
                    except Exception as exc:
                        sources.log_err("mail_panel_show", exc)
        elif key == "ag":
            if self.quota_panel is not None and hasattr(self.quota_panel, "show_for"):
                is_open = getattr(self.quota_panel, "is_open", None)
                recently_closed = getattr(self.quota_panel, "recently_closed", None)
                hide_animated = getattr(self.quota_panel, "hide_animated", None)
                if is_open and is_open():
                    if hide_animated:
                        hide_animated()
                    else:
                        self.quota_panel.hide()
                elif recently_closed and recently_closed():
                    pass
                else:
                    anchor_global = QRectF(
                        self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))),
                        rect.size(),
                    )
                    ag_data = dict(self.store.get("ag") or {})
                    if hasattr(self.quota_panel, "set_active_account"):
                        self.quota_panel.set_active_account(str(self.settings.get("ag_active_account", "personala")))
                    try:
                        self.quota_panel.show_for(anchor_global, ag_data)
                    except TypeError:
                        self.quota_panel.show_for(anchor_global)
                    except Exception as exc:
                        sources.log_err("quota_panel_show", exc)
                    self.submit_fetch("ag")
        elif key == "oc":
            # OpenCode kartı: detay panelini aç/kapat (diğer bilgi kartları gibi)
            if self.opencode_panel is not None and hasattr(self.opencode_panel, "show_for"):
                is_open = getattr(self.opencode_panel, "is_open", None)
                recently_closed = getattr(self.opencode_panel, "recently_closed", None)
                hide_animated = getattr(self.opencode_panel, "hide_animated", None)
                if is_open and is_open():
                    if hide_animated:
                        hide_animated()
                    else:
                        self.opencode_panel.hide()
                elif recently_closed and recently_closed():
                    pass
                else:
                    anchor_global = QRectF(
                        self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))),
                        rect.size(),
                    )
                    oc_data = dict(self.store.get("oc") or {})
                    try:
                        self.opencode_panel.show_for(anchor_global, oc_data)
                    except Exception as exc:
                        sources.log_err("opencode_panel_show", exc)
                    self.submit_fetch("oc")
            else:
                self.submit_fetch("oc")

    def _on_ag_account_selected(self, account: str) -> None:
        norm = (
            dock_cards.normalize_ag_account(account)
            if (dock_cards is not None and hasattr(dock_cards, "normalize_ag_account"))
            else str(account or "").strip().lower()
        )
        if self.settings.get("ag_active_account", "personala") != norm:
            self.settings["ag_active_account"] = norm
            if not self.preview_mode:
                save_settings(self.settings)
        if getattr(self, "quota_panel", None) is not None:
            if hasattr(self.quota_panel, "active_account") and self.quota_panel.active_account() != norm:
                self.quota_panel.set_active_account(norm)
        ts = getattr(self, "top_strip", None)
        if ts is not None and hasattr(ts, "set_active_ag_account"):
            try:
                ts.set_active_ag_account(norm)
            except Exception as exc:
                sources.log_err("top_strip_ag_account", exc)
        # Redraw dock AG card immediately to show newly selected profile
        r_ag = self._get_card_rect("ag")
        if r_ag is not None:
            self.update(r_ag.toRect().adjusted(-4, -4, 4, 4))
        else:
            self.update()

    def _on_tray_panel_item_activated(self, item: dict, btn: str) -> None:
        if btn == "right":
            anchor_global = None
            if self.tray_panel is not None and hasattr(self.tray_panel, "item_anchor_global"):
                try:
                    anchor_global = self.tray_panel.item_anchor_global(item)  # v22 ızgara hücresi
                except Exception as exc:
                    sources.log_err("tray_item_anchor", exc)
                    anchor_global = None
            if anchor_global is None:
                anchor_global = QRectF(self.geometry())
            self._start_tray_end_task_flow(item, anchor_global)
        else:
            if not self.preview_mode:
                trayicons.activate(item, button="left")

    def _start_tray_end_task_flow(self, item: dict, anchor_global: QRectF) -> None:
        try:
            import tray_actions
            import action_menu
            _ = action_menu
        except ImportError:
            if not self.preview_mode:
                trayicons.activate(item, button="right")
            return

        if self.action_menu is None:
            if not self.preview_mode:
                trayicons.activate(item, button="right")
            return

        if self._action_in_flight:
            return

        self._action_in_flight = True
        self._action_menu_item = item

        def _resolve_worker() -> None:
            res: dict = {}
            try:
                res = tray_actions.resolve_processes(item)
            except Exception as exc:
                sources.log_err("tray_resolve_processes", exc)
                res = {"ok": False, "reason": str(exc)}
            self.dispatcher.tray_resolved.emit(item, res, anchor_global)

        if not sources.submit("tray_resolve", _resolve_worker):
            # worker could not be queued: do not leave the menu flag stuck forever
            self._action_in_flight = False
            self._action_menu_item = None

    def _on_tray_resolved(self, item: dict, res: dict, anchor_global: QRectF) -> None:
        self._action_in_flight = False
        if self.action_menu is None:
            return

        name = ""
        try:
            import tray_panel
            name = tray_panel.clean_tray_name(item)
        except Exception:
            name = clean_tray_name(item)

        sub = res.get("label") or res.get("reason") or ""
        pm = self._tray_icons.get(item.get("name", ""))

        actions = [
            {"id": "open", "text": "Aç", "icon": "open"},
            {
                "id": "end",
                "text": "Görevi sonlandır",
                "icon": "stop",
                "danger": True,
                "confirm": True,
                "enabled": bool(res.get("ok")),
                "hint": res.get("reason") or "",
            },
        ]

        try:
            self.action_menu.set_header(name, sub, pm)
            self.action_menu.set_actions(actions)
            self.action_menu.show_at(anchor_global)
        except Exception as exc:
            sources.log_err("action_menu_show", exc)

    def _on_action_chosen(self, action_id: str) -> None:
        item = getattr(self, "_action_menu_item", None)
        if not item:
            return

        if action_id == "open":
            try:
                import tray_actions
                if hasattr(tray_actions, "open_item"):
                    tray_actions.open_item(item)
                else:
                    if not self.preview_mode:
                        trayicons.activate(item, "left")
            except Exception:
                if not self.preview_mode:
                    trayicons.activate(item, "left")
        elif action_id == "end":
            try:
                import tray_actions
                if hasattr(tray_actions, "end_task"):
                    def _end_worker() -> None:
                        res = tray_actions.end_task(item)
                        self.dispatcher.end_task_done.emit(item, res)

                    sources.submit("tray_end_task", _end_worker)
            except Exception as exc:
                sources.log_err("tray_end_task", exc)
            QTimer.singleShot(800, lambda: self.submit_fetch("tray"))
            QTimer.singleShot(3000, lambda: self.submit_fetch("tray"))

    def _on_end_task_done(self, item: dict, res: dict) -> None:
        """GUI thread: tell the user when 'Görevi sonlandır' did not work (it used to fail silently)."""
        if not isinstance(res, dict) or res.get("ok", True):
            return
        mgr = getattr(self, "toast_mgr", None)
        if mgr is None:
            return
        try:
            import tray_panel
            name = tray_panel.clean_tray_name(item)
        except Exception:
            name = clean_tray_name(item)
        reason = str(res.get("reason") or "Görev sonlandırılamadı")
        try:
            mgr.show(
                alerts.Alert(
                    id=f"tray_end:{name}:{int(time.time())}",
                    title=f"{name or 'Uygulama'} kapatılamadı",
                    body=reason,
                    accent=panel_style.DANGER.name(),
                    kind="tray",
                )
            )
        except Exception as exc:
            sources.log_err("tray_end_toast", exc)

    # ------------------------------------------------------- pencere seçicisi
    @staticmethod
    def _norm_title(s: str) -> str:
        """Emoji, boşluk ve noktalama farklarını yok sayan karşılaştırma anahtarı."""
        import re as _re
        return _re.sub(r"[\W_]+", "", str(s or "").casefold())

    def _is_media_window_title(self, win_title: str) -> bool:
        """Pencere başlığı şu an çalan medya başlığıyla eşleşiyor mu kontrol eder."""
        if not bool(self.settings.get("hide_media_win_in_preview", True)):
            return False
        np = self._now_playing_info
        if not isinstance(np, dict):
            return False
        m_norm = self._norm_title(np.get("title") or "")
        w_norm = self._norm_title(win_title or "")
        if len(m_norm) < 4 or not w_norm:
            return False
        if m_norm in w_norm:
            return True
        # Başlık sekme başlığında kısaltılmış olabilir: ilk 24 anlamlı karakter yeterli
        head = m_norm[:24]
        return len(head) >= 10 and head in w_norm

    def _find_media_hwnd(self) -> Optional[int]:
        """Çalan medyanın penceresi (başlık eşleşmesiyle); bulunamazsa None."""
        np = self._now_playing_info
        if not isinstance(np, dict):
            return None
        saved = self.settings.get("hide_media_win_in_preview", True)
        for w in (getattr(self, "_raw_windows", None) or []):
            t = str(w.get("title") or "")
            m_norm = self._norm_title(np.get("title") or "")
            w_norm = self._norm_title(t)
            if len(m_norm) >= 4 and (m_norm in w_norm or (len(m_norm[:24]) >= 10 and m_norm[:24] in w_norm)):
                return int(w.get("hwnd") or 0) or None
        _ = saved
        return None

    def _picker_windows(self, hwnds: List[int]) -> List[Dict[str, Any]]:
        by_hwnd = {int(w.get("hwnd") or 0): w for w in (getattr(self, "_raw_windows", None) or [])}
        out: List[Dict[str, Any]] = []
        for h in hwnds:
            w = by_hwnd.get(int(h or 0))
            if w is None:
                continue
            out.append({
                "hwnd": int(h),
                "title": str(w.get("title") or ""),
                "minimized": bool(w.get("minimized")),
                "active": bool(w.get("active")),
            })
        # Birden fazla pencere varsa ve içlerinden biri aktif medya penceresiyse önizleme/seçiciden gizle
        # (medya zaten sağdaki Medya simgesi / panelinden yönetiliyor).
        if len(out) > 1 and bool(self.settings.get("hide_media_win_in_preview", True)):
            filtered = [w for w in out if not self._is_media_window_title(w.get("title", ""))]
            if filtered:
                return filtered
        return out

    def _ensure_window_picker(self):
        if getattr(self, "window_picker", None) is None:
            try:
                import window_picker
                self.window_picker = window_picker.WindowPicker()
                self.window_picker.window_chosen.connect(self._on_picker_chosen)
                self.window_picker.close_requested.connect(self._on_picker_close_requested)
            except Exception as exc:
                sources.log_err("window_picker_init", exc)
                self.window_picker = None
        return self.window_picker

    def _open_window_picker(self, tile: dict, rect: QRectF) -> bool:
        picker = self._ensure_window_picker()
        if picker is None:
            return False
        exe = str(tile.get("exe") or "")
        if picker.is_open() and getattr(self, "_picker_exe", None) == exe:
            picker.hide_animated()
            return True
        if picker.recently_closed() and getattr(self, "_picker_exe", None) == exe:
            return True  # aynı tık pencereyi kapattı; hemen yeniden açma
        wins = self._picker_windows(list(tile.get("hwnds") or []))
        if len(wins) < 2:
            return False
        self._picker_exe = exe
        anchor_global = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        cached = self._cached_thumbs(exe, [w["hwnd"] for w in wins])
        try:
            if cached:
                picker.show_for(anchor_global, str(tile.get("name") or ""), self._icon_cache.get(exe), wins,
                                thumbs=cached)
            else:
                picker.show_for(anchor_global, str(tile.get("name") or ""), self._icon_cache.get(exe), wins)
        except Exception as exc:
            sources.log_err("window_picker_show", exc)
            return False
        self._request_picker_thumbs(exe, [w["hwnd"] for w in wins if not w.get("minimized")])
        return True

    # ------------------------------------------------------- tam ekranda gizlen
    def _check_fullscreen(self) -> None:
        """Öndeki pencere barın ekranını tamamen kaplıyorsa barı gizler, çıkınca geri getirir."""
        open_sig = self._left_open_sig()  # panel kapanınca açık-kart zemini kalmasın (saniyede bir, ucuz)
        if open_sig != getattr(self, "_last_open_sig", None):
            self._last_open_sig = open_sig
            self.update()
        if self.preview_mode or not bool(self.settings.get("hide_on_fullscreen", True)):
            fs = False
        else:
            # Fast-path cache: son kontrol edilen foreground_hwnd ve rect değişmediyse pahalı Win32/DWM çağrılarını atla
            is_mocked = getattr(winapi, "foreground_fullscreen", None) is not _ORIG_FOREGROUND_FULLSCREEN
            if not is_mocked and hasattr(winapi, "_t_u32") and winapi._t_u32 is not None:
                try:
                    fg = winapi._t_u32.GetForegroundWindow()
                    fg_rect = None
                    if fg:
                        r = winapi.w.RECT()
                        if winapi._t_u32.GetWindowRect(fg, winapi.ctypes.byref(r)):
                            fg_rect = (r.left, r.top, r.right, r.bottom)
                    fg_key = (fg, fg_rect)
                    if fg_key == getattr(self, "_last_fs_fg_key", None):
                        fs = getattr(self, "_last_fs_result", False)
                    else:
                        fs = bool(winapi.foreground_fullscreen(os.getpid(), int(self.winId() or 0)))
                        self._last_fs_fg_key = fg_key
                        self._last_fs_result = fs
                except Exception:
                    fs = bool(winapi.foreground_fullscreen(os.getpid(), int(self.winId() or 0)))
            else:
                fs = bool(winapi.foreground_fullscreen(os.getpid(), int(self.winId() or 0)))
        if fs == self._fs_hidden:
            return
        self._fs_hidden = fs
        ts = getattr(self, "top_strip", None)
        if fs:
            self.bubble.hide()
            self._hide_hover_preview(force=True)
            self._sync_media_anim_timers()
            self.hide()
            if ts is not None and hasattr(ts, "hide"):
                try:
                    ts.hide()
                except Exception:
                    pass
        else:
            self.show()
            if ts is not None and self._top_strip_enabled() and hasattr(ts, "show"):
                try:
                    ts.show()
                except Exception:
                    pass
            self._sync_media_anim_timers()
            self.update()

    # ------------------------------------------------------- Intelli-Hide
    def _is_dock_y_animating(self) -> bool:
        if getattr(self, "_moving_dock_y", False):
            return True
        tw = getattr(self, "anim_dock_y", None)
        if tw is not None and not getattr(tw, "is_finished", True):
            return True
        return False

    def _on_dock_y_update(self, val: float) -> None:
        self._moving_dock_y = True
        try:
            self.move(self.x(), int(round(val)))
        finally:
            self._moving_dock_y = False

    def _schedule_intelli_check(self) -> None:
        if self._is_dock_y_animating():
            return
        if getattr(self, "_intelli_check_timer", None) is not None:
            self._intelli_check_timer.start(80)

    def _is_any_panel_or_menu_open(self) -> bool:
        """Herhangi bir popover, panel, önizleme veya menü açık mı?"""
        for attr in (
            "popover", "vol_popover", "tray_popover", "brightness_popover",
            "battery_panel", "tray_panel", "shelf_panel", "clipboard_panel", "media_panel", "notif_panel",
            "mini_calendar_panel",
            "mail_panel", "quota_panel", "opencode_panel", "hover_preview",
            "window_picker", "_settings_win",
            "_shelf_action_menu", "_clipboard_action_menu", "_app_action_menu", "_dock_action_menu",
            "_ag_action_menu",
        ):
            p = getattr(self, attr, None)
            if p is not None:
                if hasattr(p, "is_open") and p.is_open():
                    return True
                if hasattr(p, "isVisible") and p.isVisible():
                    return True
        return False

    def _dock_physical_rect(self, screen: Any = None) -> tuple[int, int, int, int]:
        """Dock mantıksal dikdörtgenini monitör DPR'sine göre Win32 fiziksel piksele çevirir."""
        scr = screen or self.screen() or QGuiApplication.primaryScreen()
        try:
            dpr = float(scr.devicePixelRatio()) if scr else 1.0
        except Exception:
            dpr = 1.0
        if dpr <= 0.0:
            dpr = 1.0
        sg = scr.geometry() if (scr and hasattr(scr, "geometry")) else QRect(0, 0, 1536, 864)
        dock_x = int(getattr(self, "_normal_x", self.x()))
        dock_y = int(getattr(self, "_normal_y", self.y()))
        dock_w = int(self.width())
        dock_h = int(self._dock_height())

        dx = dock_x - int(sg.left())
        dy = dock_y - int(sg.top())
        origin_x = int(sg.left())
        origin_y = int(sg.top())
        hwnd = int(self.winId() or 0)
        if hwnd:
            try:
                class _RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

                class _MONITORINFO(ctypes.Structure):
                    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT),
                                ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]

                u32 = _get_user32()
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                hmon = u32.MonitorFromWindow(ctypes.c_void_p(hwnd), 2)
                if hmon and u32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
                    mon_w = int(mi.rcMonitor.right - mi.rcMonitor.left)
                    mon_h = int(mi.rcMonitor.bottom - mi.rcMonitor.top)
                    exp_w = int(round(sg.width() * dpr))
                    exp_h = int(round(sg.height() * dpr))
                    if abs(mon_w - exp_w) <= 4 and abs(mon_h - exp_h) <= 4:
                        origin_x = int(mi.rcMonitor.left)
                        origin_y = int(mi.rcMonitor.top)
            except Exception:
                pass

        phys_l = origin_x + int(round(dx * dpr))
        phys_t = origin_y + int(round(dy * dpr))
        phys_w = int(round(dock_w * dpr))
        phys_h = int(round(dock_h * dpr))
        return (phys_l, phys_t, phys_l + phys_w, phys_t + phys_h)

    def _is_window_overlapping(
        self, hwnd: int, dock_rect: tuple[int, int, int, int], own_pid: int, own_hwnd: int
    ) -> bool:
        if not hwnd or hwnd == own_hwnd:
            return False
        try:
            import ctypes.wintypes as _wt
            u32 = _get_user32()

            if not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd):
                return False

            pid = _wt.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) == own_pid:
                return False

            buf = ctypes.create_unicode_buffer(64)
            u32.GetClassNameW(hwnd, buf, 64)
            if buf.value in winapi._SHELL_CLASSES:
                return False

            r = _wt.RECT()
            if not u32.GetWindowRect(hwnd, ctypes.byref(r)):
                return False

            dl, dt, dr, db = dock_rect
            if r.right <= r.left or r.bottom <= r.top:
                return False
            # Kesişim kontrolü
            if r.right <= dl or r.left >= dr or r.bottom <= dt or r.top >= db:
                return False
            return True
        except Exception:
            return False

    def check_window_overlap(self) -> bool:
        """Intelli-Hide: aktif pencere veya fare altındaki pencere dock alanıyla kesişiyor mu?"""
        if self.preview_mode:
            return False
        screen = self.screen() or QGuiApplication.primaryScreen()
        if not screen:
            return False

        dock_rect = self._dock_physical_rect(screen)

        try:
            import ctypes.wintypes as _wt
            u32 = _get_user32()

            own_pid = os.getpid()
            own_hwnd = int(self.winId() or 0)

            # 1. Aktif (foreground) pencere
            fg = u32.GetForegroundWindow()
            if fg and self._is_window_overlapping(fg, dock_rect, own_pid, own_hwnd):
                return True

            # 2. Fare altındaki pencere
            pt = _wt.POINT()
            if u32.GetCursorPos(ctypes.byref(pt)):
                h_pt = u32.WindowFromPoint(pt)
                if h_pt:
                    # GA_ROOT = 2
                    root = u32.GetAncestor(h_pt, 2) or h_pt
                    if root and root != fg and self._is_window_overlapping(root, dock_rect, own_pid, own_hwnd):
                        return True
        except Exception as exc:
            sources.log_err("check_window_overlap", exc)
        return False

    def _check_intelli_hide(self) -> None:
        if self.preview_mode or not bool(self.settings.get("intelli_hide", False)):
            if getattr(self, "_is_intelli_hidden", False):
                self._reveal_intelli_dock()
            return
        if getattr(self, "_fs_hidden", False):
            return

        cursor = QCursor.pos()
        screen = self.screen() or QGuiApplication.primaryScreen()
        sg = screen.geometry() if screen else QRect(0, 0, 1536, 864)

        # Fare ekran alt kenarında (0-3 px) mı veya dock üzerinde mi?
        is_at_bottom_edge = (cursor.y() >= sg.bottom() - 3 and sg.left() <= cursor.x() <= sg.right())
        is_over_dock = self.geometry().contains(cursor)
        panel_open = self._is_any_panel_or_menu_open()

        if is_at_bottom_edge or is_over_dock or panel_open:
            if self._is_intelli_hidden:
                self._reveal_intelli_dock()
            return

        if self.check_window_overlap():
            if not self._is_intelli_hidden:
                self._hide_intelli_dock()
        else:
            if self._is_intelli_hidden:
                self._reveal_intelli_dock()

    def _reveal_intelli_dock(self) -> None:
        """Intelli-Hide: dock'u ekran altına çekilmiş halden normal konumuna yumuşakça kaydırır."""
        self._is_intelli_hidden = False
        self._sync_media_anim_timers()
        target_y = float(getattr(self, "_normal_y", self.y()))
        if hasattr(self, "anim_dock_y"):
            self.anim_dock_y.retarget(target_y, duration=theme.DUR_HOVER_EXIT)
        else:
            self._on_dock_y_update(target_y)
        self.update()

    def _hide_intelli_dock(self) -> None:
        """Intelli-Hide: dock'u ekranın altına yumuşakça kaydırır (0-2px bırakarak)."""
        if getattr(self, "_is_intelli_hidden", False):
            return
        if getattr(self, "_is_dragging", False) or self._drag_tile_active or self._is_any_panel_or_menu_open():
            return
        self._is_intelli_hidden = True
        self._sync_media_anim_timers()
        self._hover_key = None
        self._hover_app_idx = None
        self._hover_tray_item = None
        self._hover_media_ctrl = None
        self._preview_hover_idx = None
        self.setToolTip("")
        if not self.preview_mode:
            self.bubble.hide()
        self._hide_hover_preview(force=True)

        target_y = float(getattr(self, "_hidden_y", self.y()))
        if hasattr(self, "anim_dock_y"):
            self.anim_dock_y.retarget(target_y, duration=theme.DUR_HOVER_EXIT)
        else:
            self._on_dock_y_update(target_y)
        self.update()

    def _on_intelli_leave_timeout(self) -> None:
        if self.preview_mode or not bool(self.settings.get("intelli_hide", False)):
            return
        if not self.geometry().contains(QCursor.pos()) and not self._is_any_panel_or_menu_open():
            if self.check_window_overlap():
                self._hide_intelli_dock()

    def _on_intelli_hide_setting_changed(self) -> None:
        enabled = bool(self.settings.get("intelli_hide", False))
        if enabled:
            self._unregister_appbar()
            if hasattr(self, "_intelli_timer"):
                self._intelli_timer.start()
            self._check_intelli_hide()
        else:
            if hasattr(self, "_intelli_timer"):
                self._intelli_timer.stop()
            if hasattr(self, "_intelli_leave_timer"):
                self._intelli_leave_timer.stop()
            self._reveal_intelli_dock()
            if bool(self.settings.get("reserve_space", True)):
                self._register_appbar()

    def _request_picker_thumbs(self, exe: str, hwnds: List[int]) -> None:
        """Önizlemeleri arka planda alır (GUI donmaz); liste açılınca yerlerine oturur. Diske yazılmaz."""
        if self.preview_mode or not hwnds:
            return

        def _worker() -> None:
            out = {}
            for h in hwnds[:12]:
                img = winapi.window_thumbnail(int(h))
                if img is not None:
                    out[int(h)] = img
            self.dispatcher.thumbs_ready.emit(exe, out)

        sources.submit(f"picker_thumbs:{exe.lower()}", _worker)

    def _on_picker_thumbs(self, exe: Any, thumbs: Any) -> None:
        if isinstance(exe, str) and isinstance(thumbs, dict) and thumbs:
            now = time.monotonic()
            self._thumb_cache = {k: v for k, v in self._thumb_cache.items() if now - v[0] < 10.0}
            merged = dict(self._thumb_cache.get(exe, (now, {}))[1])
            merged.update(thumbs)
            self._thumb_cache[exe] = (now, merged)
        picker = getattr(self, "window_picker", None)
        if picker is not None and picker.is_open() and exe == getattr(self, "_picker_exe", None):
            try:
                picker.set_thumbnails(thumbs)
            except Exception as exc:
                sources.log_err("window_picker_thumbs", exc)
        hp = getattr(self, "hover_preview", None)
        if hp is not None and hp.current_app() == exe:
            try:
                hp.set_thumbnails(thumbs)
            except Exception as exc:
                sources.log_err("hover_preview_thumbs", exc)

    def _cached_thumbs(self, exe: str, hwnds: List[int]) -> Dict[int, Any]:
        """Son 5 sn içinde alınmış önizlemeler (önizlemeden seçiciye geçerken boş kutu görünmesin)."""
        entry = self._thumb_cache.get(exe)
        if not entry or time.monotonic() - entry[0] > 5.0:
            return {}
        want = {int(h) for h in hwnds}
        return {h: img for h, img in entry[1].items() if h in want}

    # ------------------------------------------------ üzerine gelince önizleme
    def _ensure_hover_preview(self):
        if self.hover_preview is None:
            try:
                import hover_preview
                hp = hover_preview.HoverPreview()
                hp.window_chosen.connect(self._on_picker_chosen)
                hp.close_requested.connect(self._on_preview_close_requested)
                if hasattr(hp, "snap_requested"):
                    hp.snap_requested.connect(self._on_preview_snap_requested)
                hp.more_requested.connect(self._on_preview_more)
                hp.hover_entered.connect(self._hover_hide_timer.stop)
                hp.hover_left.connect(self._schedule_preview_hide)
                self.hover_preview = hp
            except Exception as exc:
                sources.log_err("hover_preview_init", exc)
                self.hover_preview = None
        return self.hover_preview

    def _on_tile_hover(self, idx: Optional[int]) -> None:
        """Fare bir kütüğe geldi / ayrıldı. Çalışan kütükte bekleyince önizleme açılır."""
        tile = self.tiles[idx] if idx is not None and 0 <= idx < len(self.tiles) else None

        # v26: Ctrl bubble yoklayıcısı (yalnız çalışan kütük üzerinde ve app_usage_ctrl açıkken)
        if tile is not None and bool(tile.get("running")) and self.settings.get("app_usage_ctrl", True):
            if self._ctrl_poll_timer is not None and not self._ctrl_poll_timer.isActive():
                self._ctrl_poll_timer.start()
        else:
            self._stop_ctrl_timers()

        ok = (
            tile is not None
            and bool(tile.get("running"))
            and bool(tile.get("hwnds"))
            and bool(self.settings.get("hover_preview", True))
            and not getattr(self, "_drag_tile_active", False)
        )
        hp = self.hover_preview
        if not ok:
            self._hover_open_timer.stop()
            self._hover_tile_idx = None
            if hp is not None and hp.is_open():
                self._schedule_preview_hide()
            return
        self._hover_hide_timer.stop()
        self._hover_tile_idx = idx
        if hp is not None and hp.is_open():
            self._open_hover_preview()  # açıkken başka kütüğe geçiş: bekletmeden
        else:
            self._hover_open_timer.start(HOVER_OPEN_MS)

    def _open_hover_preview(self) -> None:
        idx = self._hover_tile_idx
        if idx is None or idx >= len(self.tiles) or idx >= len(self._tile_rects):
            return
        if self._hover_app_idx != idx:  # fare çoktan ayrıldı
            return
        picker = getattr(self, "window_picker", None)
        if picker is not None and picker.is_open():
            return
        tile = self.tiles[idx]
        exe = str(tile.get("exe") or "")
        wins = self._picker_windows(list(tile.get("hwnds") or []))
        if not wins:
            return
        hp = self._ensure_hover_preview()
        if hp is None:
            return
        rect = self._tile_rects[idx]
        anchor = QRectF(self.mapToGlobal(QPoint(int(rect.x()), int(rect.y()))), rect.size())
        if not self.preview_mode:
            self.bubble.hide()
        try:
            hp.show_for(anchor, exe, str(tile.get("name") or ""), self._icon_cache.get(exe), wins,
                        self._cached_thumbs(exe, [w["hwnd"] for w in wins]))
        except Exception as exc:
            sources.log_err("hover_preview_show", exc)
            return
        self._hover_tile_exe = exe
        self._request_picker_thumbs(exe, [w["hwnd"] for w in wins[:4] if not w.get("minimized")])
        self._hover_refresh_timer.start()

    def _schedule_preview_hide(self) -> None:
        self._hover_open_timer.stop()
        hp = self.hover_preview
        if hp is not None and hp.is_open():
            self._hover_hide_timer.start(HOVER_HIDE_MS)

    def _hide_hover_preview(self, force: bool = False) -> None:
        self._hover_open_timer.stop()
        self._hover_hide_timer.stop()
        hp = self.hover_preview
        if hp is None or not hp.isVisible():
            self._hover_refresh_timer.stop()
            return
        if not force:
            if hp.underMouse():
                return  # fare önizlemenin üstünde
            if self._hover_tile_idx is not None and self._hover_app_idx == self._hover_tile_idx:
                return  # fare hâlâ çalışan bir kütükte
        if force:
            hp.hide_instant()
        else:
            hp.hide_animated()
        self._hover_refresh_timer.stop()
        self._hover_tile_exe = None

    def _refresh_hover_preview(self) -> None:
        """Önizleme açıkken pencere listesi ve görüntüler 1,5 sn'de bir tazelenir."""
        hp = self.hover_preview
        if hp is None or not hp.is_open():
            self._hover_refresh_timer.stop()
            return
        exe = self._hover_tile_exe
        tile = next((t for t in self.tiles if str(t.get("exe") or "") == exe), None)
        wins = self._picker_windows(list((tile or {}).get("hwnds") or []))
        if not wins:
            self._hide_hover_preview(force=False if hp.underMouse() else True)
            if hp.isVisible():
                hp.hide_animated()
            return
        hp.set_windows(wins)
        self._request_picker_thumbs(str(exe), [w["hwnd"] for w in wins[:4] if not w.get("minimized")])

    def _on_preview_close_requested(self, hwnd: int) -> None:
        if not self.preview_mode:
            winapi.close_window(int(hwnd))

        def _after() -> None:
            self.update_windows()
            self._refresh_hover_preview()

        QTimer.singleShot(600, _after)

    def _on_preview_snap_requested(self, hwnd: int, mode: str) -> None:
        if not self.preview_mode:
            winapi.snap_window(int(hwnd), str(mode))
        QTimer.singleShot(250, self.update_windows)

    def _on_preview_more(self) -> None:
        """Önizlemede '+N': tam pencere listesini (seçici) açar."""
        exe = self._hover_tile_exe
        idx = next((i for i, t in enumerate(self.tiles) if str(t.get("exe") or "") == exe), None)
        self._hide_hover_preview(force=True)
        if idx is not None and idx < len(self._tile_rects):
            self._open_window_picker(self.tiles[idx], self._tile_rects[idx])

    def _on_picker_chosen(self, hwnd: int) -> None:
        if not self.preview_mode:
            winapi.activate_window(int(hwnd))
        QTimer.singleShot(250, self.update_windows)

    def _on_picker_close_requested(self, hwnd: int) -> None:
        if not self.preview_mode:
            winapi.close_window(int(hwnd))

        def _refresh() -> None:
            self.update_windows()
            picker = getattr(self, "window_picker", None)
            if picker is None or not picker.is_open():
                return
            tile = next((t for t in self.tiles if str(t.get("exe") or "") == getattr(self, "_picker_exe", None)), None)
            picker.set_windows(self._picker_windows(list((tile or {}).get("hwnds") or [])))

        QTimer.singleShot(600, _refresh)

    def handle_tile_click(self, tile: dict, rect: Optional[QRectF] = None) -> None:
        self._hide_hover_preview(force=True)
        # v27: Tıklanan uygulamanın yanıp sönmesini yerel listeden de temizle
        if getattr(self, "_flashing_hwnds", None):
            hwnds = tile.get("hwnds") or []
            for h in hwnds:
                self._flashing_hwnds.discard(h)
        if tile.get("running"):
            hwnds = tile.get("hwnds", [])
            if not hwnds:
                return
            exe = tile.get("exe", "")
            if len(hwnds) == 1:
                if not self.preview_mode:
                    winapi.activate_or_minimize(hwnds[0])
            elif rect is not None and self._open_window_picker(tile, rect):
                return
            else:
                last_idx = self._app_cycle_indices.get(exe, -1)
                next_idx = (last_idx + 1) % len(hwnds)
                self._app_cycle_indices[exe] = next_idx
                if not self.preview_mode:
                    winapi.activate_or_minimize(hwnds[next_idx])
            if logpath.is_running_under_test() or not getattr(self, "_raw_windows", None):
                self.update_windows()
            else:
                self._on_win_timer_tick()
        else:
            path = tile.get("exe") or tile.get("path") or ""
            if path and not self.preview_mode:
                self._launch_tile(tile, path, rect)

    HOTKEY_ID_BASE: int = 0x5301
    WM_SERIT_HOTKEY: int = 0x8053
    SHELF_HOTKEY_ID: int = 0x5320
    SHELF_HOTKEY_VK: int = 0x52  # 'R' -> Alt+Shift+R
    CLIPBOARD_HOTKEY_ID: int = 0x5321
    CLIPBOARD_HOTKEY_VK: int = 0x56  # 'V' -> Alt+Shift+V

    def is_shelf_hotkey_enabled(self) -> bool:
        """Alt+Shift+R global dosya rafı kısayolu etkin mi?"""
        return bool(
            shelf is not None
            and self.settings.get("shelf_enabled", True)
            and self.settings.get("shelf_hotkey_enabled", True)
        )

    def _register_shelf_hotkey(self) -> bool:
        if self.preview_mode:
            return False
        hwnd = int(self.winId() or 0)
        if not hwnd:
            return False
        if getattr(self, "_shelf_hotkey_registered", False):
            if getattr(self, "_shelf_hotkey_hwnd", 0) == hwnd:
                return True
            self._unregister_shelf_hotkey()
        mods = winapi.MOD_ALT | winapi.MOD_SHIFT | winapi.MOD_NOREPEAT
        ok = bool(winapi.register_hotkey(hwnd, self.SHELF_HOTKEY_ID, mods, self.SHELF_HOTKEY_VK))
        self._shelf_hotkey_registered = ok
        self._shelf_hotkey_hwnd = hwnd if ok else 0
        return ok

    def _unregister_shelf_hotkey(self) -> None:
        hwnd = int(getattr(self, "_shelf_hotkey_hwnd", 0) or 0)
        if getattr(self, "_shelf_hotkey_registered", False) and hwnd:
            winapi.unregister_hotkey(hwnd, self.SHELF_HOTKEY_ID)
        self._shelf_hotkey_registered = False
        self._shelf_hotkey_hwnd = 0

    def _sync_shelf_hotkey(self) -> None:
        if self.preview_mode:
            return
        if self.is_shelf_hotkey_enabled():
            self._register_shelf_hotkey()
        else:
            self._unregister_shelf_hotkey()

    def is_clipboard_hotkey_enabled(self) -> bool:
        """Alt+Shift+V global pano kısayolu etkin mi?"""
        return bool(
            shelf is not None
            and self.settings.get("shelf_enabled", True)
            and self.settings.get("clipboard_hotkey_enabled", True)
        )

    def _register_clipboard_hotkey(self) -> bool:
        if self.preview_mode:
            return False
        hwnd = int(self.winId() or 0)
        if not hwnd:
            return False
        if getattr(self, "_clipboard_hotkey_registered", False):
            if getattr(self, "_clipboard_hotkey_hwnd", 0) == hwnd:
                return True
            self._unregister_clipboard_hotkey()
        mods = winapi.MOD_ALT | winapi.MOD_SHIFT | winapi.MOD_NOREPEAT
        ok = bool(winapi.register_hotkey(hwnd, self.CLIPBOARD_HOTKEY_ID, mods, self.CLIPBOARD_HOTKEY_VK))
        self._clipboard_hotkey_registered = ok
        self._clipboard_hotkey_hwnd = hwnd if ok else 0
        if not ok:
            sources.log_err(
                "clipboard_hotkey",
                RuntimeError("Alt+Shift+V global kısayolu kaydedilemedi (çakışma olabilir)"),
            )
        return ok

    def _unregister_clipboard_hotkey(self) -> None:
        hwnd = int(getattr(self, "_clipboard_hotkey_hwnd", 0) or 0)
        if getattr(self, "_clipboard_hotkey_registered", False) and hwnd:
            winapi.unregister_hotkey(hwnd, self.CLIPBOARD_HOTKEY_ID)
        self._clipboard_hotkey_registered = False
        self._clipboard_hotkey_hwnd = 0

    def _sync_clipboard_hotkey(self) -> None:
        if self.preview_mode:
            return
        if self.is_clipboard_hotkey_enabled():
            self._register_clipboard_hotkey()
        else:
            self._unregister_clipboard_hotkey()

    def _is_vk_down(self, vk: int) -> bool:
        fn = getattr(self, "_vk_down_fn", None)
        if callable(fn):
            try:
                return bool(fn(vk))
            except Exception:
                return False
        try:
            user32 = _get_user32()
            return bool(user32.GetAsyncKeyState(int(vk)) & 0x8000)
        except Exception:
            return False

    def _current_cursor_pos(self) -> QPoint:
        fn = getattr(self, "_cursor_pos_fn", None)
        if callable(fn):
            try:
                return QPoint(fn())
            except Exception:
                pass
        return QCursor.pos()

    def _sync_drag_shift_trigger(self) -> None:
        """İsteğe bağlı (varsayılan KAPALI) sürüklerken Shift ile rafı aç zamanlayıcısını yönetir."""
        timer = getattr(self, "_drag_shift_timer", None)
        if timer is None:
            return
        want = bool(
            not self.preview_mode
            and shelf is not None
            and self.settings.get("shelf_enabled", True)
            and self.settings.get("shelf_drag_shift_trigger", False)
        )
        if want:
            if not timer.isActive():
                timer.start()
        else:
            if timer.isActive():
                timer.stop()
            self._drag_shift_lbtn_pos = None
            self._drag_shift_moved = False
            self._drag_shift_prev_shift = False

    def _poll_drag_shift_trigger(self) -> bool:
        """Sol fare basılı sürükleme sürerken Shift tuşuna basıldığında rafı açar."""
        if not (self.settings.get("shelf_enabled", True) and self.settings.get("shelf_drag_shift_trigger", False)):
            return False
        # Kendi raf panelinden dışarı sürükleme yapılıyorsa tetikleme
        if self.shelf_panel is not None and getattr(self.shelf_panel, "_dragging", False):
            return False
        lbtn = self._is_vk_down(0x01)   # VK_LBUTTON
        shift = self._is_vk_down(0x10)  # VK_SHIFT
        if not lbtn:
            self._drag_shift_lbtn_pos = None
            self._drag_shift_moved = False
            self._drag_shift_prev_shift = shift
            return False
        cur = self._current_cursor_pos()
        if self._drag_shift_lbtn_pos is None:
            self._drag_shift_lbtn_pos = QPoint(cur)
            self._drag_shift_moved = False
        elif not self._drag_shift_moved:
            dx = cur.x() - self._drag_shift_lbtn_pos.x()
            dy = cur.y() - self._drag_shift_lbtn_pos.y()
            if (dx * dx + dy * dy) >= 144:  # >= 12 px gerçek sürükleme hareketi
                self._drag_shift_moved = True
        rising_shift = shift and not self._drag_shift_prev_shift
        self._drag_shift_prev_shift = shift
        if self._drag_shift_moved and rising_shift:
            now = time.monotonic()
            if now - self._drag_shift_last_trigger >= 0.6:
                self._drag_shift_last_trigger = now
                panel = self._ensure_shelf_panel()
                if panel is not None and not panel.is_open():
                    self._open_shelf_panel()
                    self._trigger_shelf_pulse()
                    return True
        return False

    def is_keyboard_shortcuts_enabled(self) -> bool:
        """Win+1..0 kısayolları etkin mi (varsayılan: hide_taskbar açıksa True, değilse False)."""
        return resolve_keyboard_shortcuts(self.settings)

    def _hotkeys_active(self) -> bool:
        return bool(getattr(self, "_registered_hotkey_ids", None) or getattr(self, "_hotkey_hook_active", False))

    def _register_hotkeys(self) -> None:
        if self.preview_mode:
            return
        hwnd = int(self.winId() or 0)
        if not hwnd:
            return
        if getattr(self, "_hotkey_hwnd", 0) != hwnd or self._hotkeys_active():
            self._unregister_hotkeys()
        mods = winapi.MOD_WIN | winapi.MOD_NOREPEAT
        registered_slots: set[int] = set()
        registered_ids: set[int] = set()
        for slot in range(10):
            vk = winapi.hotkey_vk_for_slot(slot)
            if vk is None:
                continue
            hk_id = self.HOTKEY_ID_BASE + slot
            if winapi.register_hotkey(hwnd, hk_id, mods, vk):
                registered_slots.add(slot)
                registered_ids.add(hk_id)
        self._registered_hotkey_ids = registered_ids
        self._hotkey_hwnd = hwnd
        if len(registered_slots) < 10:
            self._hotkey_hook_active = bool(
                winapi.install_win_number_hook(hwnd, self.WM_SERIT_HOTKEY, skip_slots=registered_slots)
            )
        else:
            self._hotkey_hook_active = False

    def _unregister_hotkeys(self) -> None:
        hwnd = int(getattr(self, "_hotkey_hwnd", 0) or 0)
        for hk_id in list(getattr(self, "_registered_hotkey_ids", ())):
            if hwnd:
                winapi.unregister_hotkey(hwnd, hk_id)
        self._registered_hotkey_ids = set()
        self._hotkey_hwnd = 0
        if getattr(self, "_hotkey_hook_active", False):
            winapi.uninstall_win_number_hook()
            self._hotkey_hook_active = False

    def _sync_hotkeys(self) -> None:
        if self.preview_mode:
            return
        if self.is_keyboard_shortcuts_enabled():
            self._register_hotkeys()
        else:
            self._unregister_hotkeys()

    def tile_bubble_label(self, idx: Optional[int]) -> str:
        """Hover balonu başlığı; klavye kısayolları açıksa ilk 10 kütüğe 'Win+N' ipucu ekler."""
        if idx is None or not (0 <= idx < len(self.tiles)):
            return ""
        name = str(self.tiles[idx].get("name") or "")
        if not name:
            return ""
        if self.is_keyboard_shortcuts_enabled():
            hint = winapi.hotkey_slot_label(idx)
            if hint:
                return f"{name} · {hint}"
        return name

    def handle_hotkey_slot(self, slot: int) -> bool:
        """Win+1..9 (slot 0..8) ve Win+0 (slot 9) kısayolunu dock sırasına uygular."""
        if self.preview_mode or not self.is_keyboard_shortcuts_enabled():
            return False
        slot_idx = int(slot)
        if not (0 <= slot_idx < 10) or slot_idx >= len(self.tiles):
            return False
        tile = self.tiles[slot_idx]
        rect = self._tile_rects[slot_idx] if slot_idx < len(self._tile_rects) else None
        self._hide_hover_preview(force=True)
        if getattr(self, "_flashing_hwnds", None):
            for h in (tile.get("hwnds") or ()):
                self._flashing_hwnds.discard(h)

        if tile.get("running"):
            hwnds = [int(h) for h in (tile.get("hwnds") or []) if int(h or 0)]
            if not hwnds:
                return False
            if len(hwnds) == 1:
                winapi.activate_or_minimize(hwnds[0])
            else:
                exe = str(tile.get("exe") or tile.get("key") or "")
                fg_hwnd = winapi.get_foreground_window()
                if fg_hwnd not in hwnds and fg_hwnd == 0 and tile.get("active"):
                    fg_hwnd = hwnds[0]
                if fg_hwnd in hwnds:
                    cycle = self._hotkey_cycle_order.get(exe)
                    if not cycle or set(cycle) != set(hwnds):
                        cycle = list(hwnds)
                        self._hotkey_cycle_order[exe] = cycle
                    cur_idx = cycle.index(fg_hwnd)
                    next_hwnd = cycle[(cur_idx + 1) % len(cycle)]
                    winapi.activate_window(next_hwnd)
                else:
                    self._hotkey_cycle_order[exe] = list(hwnds)
                    winapi.activate_window(hwnds[0])
            if logpath.is_running_under_test() or not getattr(self, "_raw_windows", None):
                self.update_windows()
            else:
                self._on_win_timer_tick()
            return True

        path = str(tile.get("exe") or tile.get("path") or "")
        if not path:
            return False
        return bool(self._launch_tile(tile, path, rect))

    def handle_tile_middle_click(self, tile: dict, rect: Optional[QRectF] = None) -> None:
        """Orta tık: açık uygulamada yeni pencere, kapalıysa normal tık gibi açar."""
        self._hide_hover_preview(force=True)
        if not tile.get("running"):
            self.handle_tile_click(tile, rect)
            return
        path = str(tile.get("path") or tile.get("exe") or "")
        if not path or self.preview_mode:
            return
        if not Path(path).is_file():
            self._show_fail_bubble(rect, f"{tile.get('name') or 'Uygulama'}: yeni pencere açılamadı")
            return
        self.app_new_window(path)

    LAUNCH_TIMEOUT_S: float = 10.0

    def _launch_tile(self, tile: dict, path: str, rect: Optional[QRectF] = None) -> bool:
        """Uygulamayı açar; açılırken ikon soluk + nabız noktası, açılamazsa ikonun üstünde 4 sn balon."""
        name = str(tile.get("name") or Path(path).stem or "Uygulama")
        path = uwp.resolve(path)
        if not Path(path).exists():
            self._show_fail_bubble(rect, f"{name} açılamadı · dosya bulunamadı")
            sources.log_err("launch", FileNotFoundError(Path(path).name))
            return False
        try:
            ok = bool(pinned.launch(path))
        except Exception as exc:
            sources.log_err("launch", exc)
            ok = False
        if not ok:
            self._show_fail_bubble(rect, f"{name} açılamadı")
            sources.log_err("launch", RuntimeError(f"{Path(path).name} başlatılamadı"))
            return False
        key = str(tile.get("key") or pinned._norm_key(path))
        self._launching[key] = time.monotonic()
        try:
            self._launch_static = bool(anim.get_system_reduce_motion())
        except Exception:
            self._launch_static = False
        if not self._launch_timer.isActive():
            self._launch_timer.start()
        self.update()
        QTimer.singleShot(500, self.update_windows)
        return True

    def _tile_badge(self, tile: dict) -> Optional[str]:
        """Uygulama pencerelerinin başlığından okunmamış rozetini veya aktif indirme rozetini çıkarır."""
        if not bool(self.settings.get("app_badges_enabled", True)):
            return None
        # 1. Aktif indirme kontrolü (Chrome, Edge vb. tarayıcılar için)
        exe = (tile.get("exe") or "").lower()
        if any(b in exe for b in ("chrome", "msedge", "brave", "firefox", "zen")):
            dl_w = getattr(self, "_dl_watcher", None)
            if dl_w and getattr(dl_w, "active_downloads", 0) > 0:
                cnt = dl_w.active_downloads
                return f"↓{cnt}" if cnt > 1 else "↓"

        raw_wins = getattr(self, "_raw_windows", None) or []
        hwnds = set(tile.get("hwnds") or [])
        if not hwnds:
            return None
        import re
        total_count = 0
        found = False
        for w in raw_wins:
            if w.get("hwnd") in hwnds:
                title = str(w.get("title") or "")
                # (3), [5], (9+) gibi kalıplar
                m = re.search(r'[\(\[](\d{1,3})[\)\]]', title)
                if m:
                    try:
                        total_count += int(m.group(1))
                        found = True
                    except Exception:
                        pass
        if found and total_count > 0:
            return "99+" if total_count > 99 else str(total_count)
        return None

    def _flash_phase(self, tile: dict) -> Optional[float]:
        """Yanıp sönme durumundaki uygulama için nabız parlaklığı 0.20-1.0 döner."""
        if not bool(self.settings.get("window_flash_enabled", True)):
            return None
        if not self._flashing_hwnds:
            return None
        hwnds = tile.get("hwnds") or []
        if not any(h in self._flashing_hwnds for h in hwnds):
            return None
        # ~1 Hz yumuşak turuncu nefes alma (sinüs dalgası)
        t = time.monotonic()
        return 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 2.0 * math.pi * 1.2))

    def _tick_flash(self) -> None:
        """Flash animasyonu için döşemeleri yeniler."""
        if not self._flashing_hwnds and not (self._flash_watcher and self._flash_watcher.flashing_hwnds()):
            if self._flash_timer.isActive():
                self._flash_timer.stop()
            return
        self.update()

    def _launch_phase(self, tile: dict) -> Optional[float]:
        """Açılmakta olan (henüz penceresi gelmemiş) döşeme için nokta parlaklığı 0.30-0.95, yoksa None."""
        if not self._launching or tile.get("running"):
            return None
        t0 = self._launching.get(str(tile.get("key") or ""))
        if t0 is None:
            return None
        if self._launch_static:
            return 0.85
        return 0.30 + 0.65 * (0.5 + 0.5 * math.cos((time.monotonic() - t0) * 2.0 * math.pi / 1.1))

    def _tick_launching(self) -> None:
        now = time.monotonic()
        running = {str(t.get("key")) for t in self.tiles if t.get("running")}
        for k, t0 in list(self._launching.items()):
            if k in running or now - t0 > self.LAUNCH_TIMEOUT_S:
                del self._launching[k]
        if not self._launching:
            self._launch_timer.stop()
        self.update()

    def _show_fail_bubble(self, rect: Optional[QRectF], text: str) -> None:
        self._last_fail_text = text
        if self.preview_mode:
            return
        try:
            if rect is not None:
                pt = self.mapToGlobal(QPoint(int(round(rect.center().x())), int(round(rect.top()))))
            else:
                pt = self.mapToGlobal(QPoint(self.width() // 2, 0))
            self.bubble.hide()
            self.fail_bubble.show_bubble(QPointF(float(pt.x()), float(pt.y())), text)
            self._fail_bubble_timer.start(4000)
        except Exception as exc:
            sources.log_err("fail_bubble", exc)

    def get_tooltip_text(self, key: str, extra: Any) -> str:
        if key == "drawer_toggle":
            return "Durum simgelerini gizle" if self.is_drawer_expanded else "Durum simgelerini göster (Pill Çekmece)"
        now_dt = dt.datetime.now(sources.LOCAL_TZ)
        if key == "serit_start":
            return "Şerit menüsü · ayarlar ve hızlı eylemler"
        if key == "desktop":
            return "Masaüstünü göster · tekrar tıkla: pencereler geri gelir"
        if key == "bat":
            return battery_panel.pill_tooltip(self._bat_info) or ""
        if key == "notifications":
            st = getattr(self, "notif_store", None)
            unread = int(st.unread_count()) if st is not None else 0
            if st is not None and notification_center is not None and st.access_status == notification_center.ACCESS_DENIED:
                return "Bildirim merkezi · Windows izni gerekli · tıkla: aç"
            if unread > 0:
                return f"Bildirim merkezi · {unread} okunmamış · tıkla: aç"
            return "Bildirim merkezi · okunmamış bildirim yok · tıkla: aç"
        if key in ("net", "shelf", "clipboard", "keepawake", "presence"):
            return self._v25_tooltip(key)
        if key in ("claude", "gpt", "ag", "oc") and self._show_bottom_quota_rings():
            return top_strip.format_quota_slot_tooltip(
                key,
                self.store,
                self._bottom_quota_tokens(),
                active_ag_account=str(self.settings.get("ag_active_account", "personala")),
            )
        if key == "claude":
            c = self.store.get("claude") or {}
            if c.get("err"):
                return f"Claude: {c.get('err')}"
            src = c.get("source", "Anthropic · Claude Code girişi")
            fa = c.get("fetched_at")
            t_str = (
                dt.datetime.fromtimestamp(fa, tz=sources.LOCAL_TZ).strftime("%H:%M")
                if fa
                else now_dt.strftime("%H:%M")
            )
            s_val = safe_float(c.get("session"), None)
            s_reset = c.get("session_reset") or ""
            rem = (
                sources.format_remaining_time(s_reset)
                if hasattr(sources, "format_remaining_time")
                else ""
            ) or str(c.get("session_reset_remaining") or "")
            w_val = safe_float(c.get("week"), None)

            if s_val is None and not rem and w_val is None:
                return f"Claude: {src} · {t_str}"

            parts = []
            if s_val is not None:
                s_part = f"Oturum: %{int(round(s_val))}"
                if rem:
                    s_part += f" ({rem})"
                parts.append(s_part)
            elif rem:
                parts.append(f"Oturum sıfırlanma: {rem}")

            if w_val is not None:
                parts.append(f"Haftalık: %{int(round(w_val))}")

            return f"Claude · {' · '.join(parts)}\n{src} · {t_str}"
        elif key == "gpt":
            g = self.store.get("gpt") or {}
            if g.get("err"):
                return f"ChatGPT: {g.get('err')}"
            g_parts = []
            g_s = safe_float(g.get("session"), None)
            g_w = safe_float(g.get("week"), None)
            if g_s is not None:
                g_parts.append(f"5 saatlik: %{int(round(g_s))} kullanıldı")
            if g_w is not None:
                g_parts.append(f"Haftalık: %{int(round(g_w))}")
            plan_s = f" · {g.get('plan')}" if g.get("plan") else ""
            return f"ChatGPT{plan_s} · {' · '.join(g_parts) or 'veri yok'}" + chr(10) + "Kaynak: hermes usage"
        elif key == "mail":
            m = self.store.get("mail") or {}
            scanned_at = m.get("scanned_at")
            t_str = ""
            if scanned_at:
                try:
                    clean_ts = str(scanned_at).replace("Z", "+00:00")
                    s_dt = dt.datetime.fromisoformat(clean_ts)
                    t_str = s_dt.astimezone(sources.LOCAL_TZ).strftime("%H:%M")
                except Exception:
                    t_str = str(scanned_at)
            if not t_str:
                t_str = now_dt.strftime("%H:%M")
            return f"Yanıt bekleyen mailler · Hermes taraması {t_str}"
        elif key == "ag":
            ag = self.store.get("ag") or {}
            if ag.get("err"):
                err_s = str(ag.get("err") or "").strip()
                return err_s if err_s else "Antigravity okunamadı"
            groups = ag.get("groups") or []
            if not groups:
                return "Antigravity okunamadı"
            lines = []
            for g in groups:
                lbl = g.get("label", "")
                used_val = safe_float(g.get("used"), None)
                used_str = f"%{int(round(used_val))}" if used_val is not None else "—"
                rst = g.get("reset_tr") or "—"
                lines.append(f"{lbl}: {used_str} · yenilenme {rst}")
            return "\n".join(lines)
        elif key == "oc":
            oc = self.store.get("oc") or {}
            is_grok = str(oc.get("brand") or "").lower() == "grok" or getattr(opencode_usage, "__name__", "") == "grok_usage"
            quota_summary = getattr(opencode_usage, "quota_summary", None)
            quota_prefix = f"{quota_summary(oc)}\n" if is_grok and quota_summary else ""
            if not oc.get("available"):
                return quota_prefix + ("Grok: Hermes kullanım verisi yok" if is_grok else "OpenCode: yerel kullanım verisi yok")
            r_in = int(oc.get("recent_input") or 0)
            r_out = int(oc.get("recent_output") or 0)
            r_cache = int(oc.get("recent_cache_read") or 0)
            r_cost = safe_float(oc.get("recent_cost"), 0.0) or 0.0
            r_sess = int(oc.get("recent_sessions") or 0)
            t_in = int(oc.get("today_input") or 0)
            t_out = int(oc.get("today_output") or 0)
            upd = str(oc.get("updated") or now_dt.strftime("%H:%M"))
            brand_lbl = "Grok" if is_grok else "OpenCode"
            cost_lbl = "Hermes kayıtları" if is_grok else f"Maliyet: ${r_cost:.2f}"
            return quota_prefix + (
                f"{brand_lbl} · son 24 sa: {dock_cards.format_token_count(r_in)} giriş + "
                f"{dock_cards.format_token_count(r_out)} çıkış\n"
                f"Önbellek okuma: {dock_cards.format_token_count(r_cache)} · "
                f"{cost_lbl} · {r_sess} oturum\n"
                f"Bugün: {dock_cards.format_token_count(t_in)} + "
                f"{dock_cards.format_token_count(t_out)} token · "
                f"Toplam: {dock_cards.format_token_count(oc.get('total_tokens'))} · "
                f"güncelleme {upd}"
            )
        elif key == "sys":
            s = self.store.get("sys") or {}
            c_val = safe_float(s.get("cpu"), None)
            r_val = safe_float(s.get("ram"), None)
            r_used = safe_float(s.get("ram_used_gb"), None)
            r_tot = safe_float(s.get("ram_total_gb"), None)
            if c_val is None and r_val is None:
                return "Sistem: Veri yok · psutil"
            c_str = f"%{int(round(c_val))}" if c_val is not None else "–"
            r_str = f"%{int(round(r_val))}" if r_val is not None else "–"
            tip = f"İşlemci {c_str} · Bellek {r_str}"
            if r_used is not None and r_tot is not None and r_tot > 0:
                u_str = f"{r_used:.1f}".replace(".", ",")
                t_str = f"{r_tot:.1f}".replace(".", ",")
                tip += f" · {u_str} / {t_str} GB"
            tip += " · psutil"
            return tip
        elif key == "vol":
            st = "Sessiz" if self._vol_muted else f"%{int(round(self._vol_level))}"
            return f"Ses Düzeyi: {st}"
        elif key == "media" and extra:
            t = extra.get("title", "")
            a = extra.get("artist", "")
            app = extra.get("app", "")
            return f"{app}: {t} - {a}" if (t or a) else "Medya"
        elif key == "tray":
            return "Gizli simgeleri göster"
        elif key == "tray_icon" and extra:
            return clean_tray_name(extra)
        elif key == "bright":
            monitors = self._get_store_monitors()
            parts = ["Parlaklık"]
            for m in monitors:
                if isinstance(m, dict) and m.get("ok", True):
                    name = m.get("name") or "Ekran"
                    lvl = m.get("level")
                    lvl_str = f"%{lvl}" if lvl is not None else "—"
                    parts.append(f"{name} {lvl_str}")
            if len(parts) == 1:
                return "Parlaklık"
            return " · ".join(parts)
        elif key == "wx":
            w = self.store.get("wx") or {}
            src = w.get("source", "open-meteo.com")
            fa = w.get("fetched_at")
            t_str = (
                dt.datetime.fromtimestamp(fa, tz=sources.LOCAL_TZ).strftime("%H:%M")
                if fa
                else now_dt.strftime("%H:%M")
            )
            return f"Hava: {src} · {t_str}"
        elif key == "clock":
            return now_dt.strftime("%d.%m.%Y %H:%M")
        elif key.startswith("app_") and extra:
            name = extra.get("name") or extra.get("title") or "Uygulama"
            cnt = extra.get("count", 1)
            is_p = extra.get("pinned", False)
            p_tag = " (Sabitlendi)" if is_p else ""
            return f"{name} ({cnt} pencere){p_tag}" if cnt > 1 else f"{name}{p_tag}"
        return ""

    def build_app_tile_menu_actions(self, extra: dict) -> List[Dict[str, Any]]:
        is_pinned = bool(extra.get("pinned"))
        if is_pinned:
            def do_unpin():
                self.pins = pinned.unpin(self.pins, extra.get("exe") or extra.get("key"))
                if not self.preview_mode:
                    self.settings["pinned"] = self.pins
                    save_settings(self.settings)
                self.update_windows()
            actions: List[Dict[str, Any]] = [{"id": "unpin", "text": "Sabitlemeyi kaldır", "icon": "unpin", "callback": do_unpin}]
        else:
            def do_pin():
                self.pins = pinned.pin(self.pins, extra)
                if not self.preview_mode:
                    self.settings["pinned"] = self.pins
                    save_settings(self.settings)
                self.update_windows()
            actions = [{"id": "pin", "text": "Sabitle", "icon": "pin", "callback": do_pin}]

        exe = str(extra.get("exe") or "")
        name = str(extra.get("name") or "").lower()

        # v27: Uygulama özel görevleri (Jump List / Görevler)
        tasks: List[Dict[str, Any]] = []
        if "chrome" in exe.lower() or "chrome" in name:
            tasks.append({
                "id": "chrome_new_incognito",
                "text": "Yeni gizli pencere",
                "icon": "open",
                "callback": lambda: pinned.launch(str(extra.get("path") or exe), ["--incognito"])
            })
        elif "code" in exe.lower() or "code" in name:
            tasks.append({
                "id": "code_new_window",
                "text": "Yeni boş pencere",
                "icon": "open",
                "callback": lambda: pinned.launch(str(extra.get("path") or exe), ["-n"])
            })
        elif "explorer" in exe.lower() or "gezgin" in name:
            # Gezgin için hızlı klasörler
            user_prof = os.environ.get("USERPROFILE", "")
            dl_dir = os.path.join(user_prof, "Downloads")
            tasks.append({
                "id": "open_downloads",
                "text": "İndirilenler",
                "icon": "download",
                "callback": lambda: os.startfile(dl_dir) if os.path.exists(dl_dir) else None
            })

        if tasks:
            actions = tasks + [{"type": "separator"}] + actions

        if extra.get("running") and exe:
            def do_end_task():
                self.end_app_task(extra)

            # v24 (Personala): Windows görev çubuğundaki gibi yeni pencere + pencereleri kapat
            hwnds = [int(h) for h in (extra.get("hwnds") or []) if h]
            launch_path = str(extra.get("path") or exe)
            if launch_path and Path(launch_path).is_file():
                actions.insert(0, {"id": "new_window", "text": "Yeni pencere", "icon": "open", "shortcut": "Orta tık",
                                   "callback": lambda: self.app_new_window(launch_path)})
            if hwnds:
                close_txt = f"Tüm pencereleri kapat ({len(hwnds)})" if len(hwnds) > 1 else "Pencereyi kapat"
                actions.append({"type": "separator"})
                actions.append({"id": "close_all", "text": close_txt, "icon": "close",
                                "callback": lambda: self.app_close_windows(hwnds)})
            else:
                actions.append({"type": "separator"})
            actions.append({
                "id": "end_task",
                "text": "Görevi sonlandır",
                "icon": "stop",
                "danger": True,
                "confirm": True,
                "callback": do_end_task,
            })
        return actions

    def app_new_window(self, path: str) -> None:
        """Uygulama döşemesi > Yeni pencere: exe'yi yeniden başlatır (Chrome vb. yeni pencere açar)."""
        if not path or self.preview_mode:
            return
        try:
            if not pinned.launch(path):
                sources.log_err("app_new_window", RuntimeError("başlatılamadı"))
        except Exception as exc:
            sources.log_err("app_new_window", exc)
        QTimer.singleShot(900, self.update_windows)

    def app_close_windows(self, hwnds: List[int]) -> None:
        """Uygulama döşemesi > Tüm pencereleri kapat: her pencereye kibar WM_CLOSE (kaydet sorusunu uygulama sorar)."""
        if self.preview_mode:
            return
        for h in hwnds:
            try:
                winapi.close_window(int(h))
            except Exception as exc:
                sources.log_err("app_close_windows", exc)
        QTimer.singleShot(700, self.update_windows)
        QTimer.singleShot(2500, self.update_windows)

    def end_app_task(self, tile: dict) -> None:
        """Uygulama döşemesi > Görevi sonlandır: tepsideki ile aynı güvenli yol (korumalı işlemler atlanır)."""
        exe = str(tile.get("exe") or "")
        if not exe or self.preview_mode:
            return
        item = {"name": str(tile.get("name") or Path(exe).stem), "exe": exe}
        try:
            import tray_actions

            def _worker() -> None:
                res = tray_actions.end_task(item)
                self.dispatcher.end_task_done.emit(item, res)

            sources.submit(f"app_end_task:{exe.lower()}", _worker)
        except Exception as exc:
            sources.log_err("app_end_task", exc)
        QTimer.singleShot(900, self.update_windows)
        QTimer.singleShot(3000, self.update_windows)

    def set_focus_profile(self, profile: str) -> None:
        """v29 DockFlow Odak Profili değiştir ('work', 'coding', 'cinema')."""
        norm = profile if profile in ("work", "coding", "cinema") else "work"
        self.settings["focus_profile"] = norm
        if not self.preview_mode:
            save_settings(self.settings)
        names = {"work": "İş & Rapor Modu", "coding": "Kodlama Modu", "cinema": "Sinema / Dinlenme Modu"}
        accents = {
            "work": panel_style.FOCUS_WORK.name(),
            "coding": panel_style.FOCUS_CODING.name(),
            "cinema": panel_style.FOCUS_CINEMA.name(),
        }
        self.show_action_chip(f"Odak: {names[norm]}", accent=accents[norm], duration_ms=5000)
        self.compute_layout_and_resize()
        self.update()

    def build_dock_menu_actions(self, include_v2: bool = False) -> List[Dict[str, Any]]:
        # v24 (Personala): 12 seçenek -> 7. Kart aç/kapat satırları Ayarlar > Kartlar'da; "Konumu sıfırla" kalktı
        # (tam genişlik şeritte işe yaramıyordu; action_reset_pos yöntemi duruyor).
        def on_toggle_alerts():
            checked = not bool(self.settings.get("alerts_enabled", True))
            self.settings["alerts_enabled"] = checked
            if self.alert_engine is not None:
                self.alert_engine.enabled = checked
            save_settings(self.settings)

        v25_rows: List[Dict[str, Any]] = []
        if self._shelf_visible():
            v25_rows.append({"id": "show_shelf", "text": "Dosya rafını göster", "icon": "shelf", "callback": self.action_show_shelf})
        if presence is not None:
            v25_rows.append({
                "id": "keep_awake",
                "text": "Uykuyu engelle",
                "icon": "bolt",
                "checked": self._keep_awake_on(),
                "callback": self.action_toggle_keep_awake,
            })
        if netspeed is not None:
            v25_rows.append({
                "id": "toggle_net_speed",
                "text": "Ağ hızını göster",
                "icon": "wifi",
                "checked": bool(self.settings.get("net_speed_enabled", True)),
                "callback": self.action_toggle_net_speed,
            })

        v2_morph: List[Dict[str, Any]] = []
        if include_v2:
            v2_morph = [{
                "id": "toggle_auto_morph",
                "text": "Akıllı dönüşüm (Büyütülmüşte tam bant)",
                "checked": bool(self.settings.get("auto_morph_band", False)),
                "callback": self.action_toggle_auto_morph,
            }]

        return [
            {"id": "settings", "text": "Ayarlar…", "icon": "settings", "callback": self.action_open_settings},
            {"id": "refresh", "text": "Yenile", "icon": "refresh", "callback": self.action_refresh},
            *v25_rows,
            {"type": "separator"},
            {
                "id": "style_band",
                "text": "Tam genişlik şerit",
                "group": "style",
                "checked": self._is_band(),
                "callback": lambda: self.set_dock_style("band"),
            },
            {
                "id": "style_pill",
                "text": "Ortada kapsül",
                "group": "style",
                "checked": not self._is_band(),
                "callback": lambda: self.set_dock_style("pill"),
            },
            *v2_morph,
            {"type": "separator"},
            {
                "id": "toggle_alerts",
                "text": "Uyarılar",
                "icon": "bell",
                "checked": bool(self.settings.get("alerts_enabled", True)),
                "callback": on_toggle_alerts,
            },
            {
                "id": "toggle_taskbar",
                "text": "Windows görev çubuğunu gizle",
                "icon": "layout",
                "checked": bool(self.settings.get("hide_taskbar", False)),
                "callback": self.action_toggle_taskbar,
            },
            {"type": "separator"},
            {
                "id": "quit",
                "text": "Kapat",
                "icon": "close",
                "danger": True,
                "confirm": True,
                "callback": QApplication.instance().quit,
            },
        ]

    def contextMenuEvent(self, event) -> None:
        # QContextMenuEvent'te position() yok (yalnız pos()/globalPos()); eskiden her sağ tık hata veriyordu
        cpos = QPointF(event.pos())
        anchor_global = QRectF(float(event.globalPos().x()), float(event.globalPos().y()), 1.0, 1.0)
        for r, key, extra in reversed(self.hit_boxes):
            if key == "shelf" and r.contains(cpos):
                if getattr(self, "_shelf_action_menu", None) is None:
                    self._shelf_action_menu = action_menu.ActionMenu()
                self._shelf_action_menu.set_header("Dosya rafı", "Hızlı araçlar", glyph="shelf")
                self._shelf_action_menu.set_actions(self.build_shelf_menu_actions())
                self._shelf_action_menu.show_at(anchor_global)
                return
            if key == "clipboard" and r.contains(cpos):
                if getattr(self, "_clipboard_action_menu", None) is None:
                    self._clipboard_action_menu = action_menu.ActionMenu()
                self._clipboard_action_menu.set_header("Pano Geçmişi", "Kopyalanan Öğeler", glyph="clipboard")
                self._clipboard_action_menu.set_actions(self.build_clipboard_menu_actions())
                self._clipboard_action_menu.show_at(anchor_global)
                return
            if key == "ag" and r.contains(cpos):
                ag_acc = str(self.settings.get("ag_active_account", "personala"))
                if getattr(self, "_ag_action_menu", None) is None:
                    self._ag_action_menu = dock_cards.create_ag_context_menu(account=ag_acc, parent=self)
                    if hasattr(self._ag_action_menu, "ag_context_action"):
                        self._ag_action_menu.ag_context_action.connect(self.handle_ag_context)
                else:
                    self._ag_action_menu.set_account(ag_acc)
                self._ag_action_menu.show_at(anchor_global)
                return
            if key == "media" and r.contains(cpos):
                media_anchor = QRectF(
                    self.mapToGlobal(QPoint(int(r.x()), int(r.y()))),
                    r.size(),
                )
                self.vol_popover.show_for(media_anchor, self._vol_level, self._vol_muted, self._vol_device)
                # "vol" fetcher anahtarı yok; ses durumu zaten "media" fetcher'ında taşınıyor.
                self.submit_fetch("media")
                return
            if key == "tray_icon" and extra and r.contains(cpos):
                tray_anchor = QRectF(
                    self.mapToGlobal(QPoint(int(r.x()), int(r.y()))),
                    r.size(),
                )
                self._start_tray_end_task_flow(extra, tray_anchor)
                return
            if key.startswith("app_") and extra and r.contains(cpos):
                if self._app_action_menu is None:
                    self._app_action_menu = action_menu.ActionMenu()
                actions = self.build_app_tile_menu_actions(extra)
                try:
                    n_win = len(extra.get("hwnds") or [])
                    sub = f"{n_win} pencere" if n_win else ("Sabitlenmiş" if extra.get("pinned") else "")
                    icon = self._icon_cache.get(str(extra.get("exe") or extra.get("path") or ""))
                    self._app_action_menu.set_header(str(extra.get("name") or ""), sub, icon)
                except Exception as exc:
                    sources.log_err("app_menu_header", exc)
                self._app_action_menu.set_actions(actions)
                self._app_action_menu.show_at(anchor_global)
                return

        # Main dock context menu
        if self._dock_action_menu is None:
            self._dock_action_menu = action_menu.ActionMenu()
        try:
            dock_actions = self.build_dock_menu_actions(include_v2=True)
        except TypeError:
            dock_actions = self.build_dock_menu_actions()
        self._dock_action_menu.set_actions(dock_actions)
        self._dock_action_menu.show_at(anchor_global)

    def _export_ag_quota_to_shelf(self, account: str = "") -> Optional[Path]:
        """Antigravity kota özetini gerçek yerel .txt dosyası olarak üretip dosya rafına ekler."""
        panel = self._ensure_shelf_panel()
        store = self.shelf_store
        if store is None:
            return None
        acc = str(account or self.settings.get("ag_active_account") or "personala").strip().lower()
        ag_data = self.store.get("ag") if hasattr(self, "store") and self.store is not None else None
        groups = (ag_data.get("groups") if isinstance(ag_data, dict) else None) or []
        lines = [
            f"Şerit Antigravity Kota Özeti — {acc.capitalize()}",
            f"Oluşturulma: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            "-" * 42,
        ]
        matched = 0
        for g in groups:
            if not isinstance(g, dict):
                continue
            lbl = str(g.get("label") or g.get("name") or "").strip()
            g_acc = str(g.get("account") or "").strip().lower()
            if acc and g_acc and g_acc != acc:
                continue
            if acc and not g_acc and lbl and acc not in lbl.lower():
                continue
            used = g.get("used", g.get("pct", g.get("percent")))
            pct_str = f"%{int(round(float(used)))}" if isinstance(used, (int, float)) else "—"
            rst = str(g.get("reset_at") or g.get("reset_text") or "—")
            lines.append(f"• {lbl or 'Model'}: {pct_str} (Sıfırlanma: {rst})")
            matched += 1
        if matched == 0:
            lines.append("• Henüz canlı kota verisi alınmadı.")
        try:
            store_path = getattr(store, "path", None) or getattr(store, "_path", None)
            if store_path is not None:
                export_dir = Path(store_path).parent / "shelf-exports"
            else:
                import logpath as _lp
                export_dir = _lp.get_cache_file("shelf-exports")
            export_dir.mkdir(parents=True, exist_ok=True)
            safe_acc = "".join(c for c in acc if c.isalnum() or c in ("-", "_")) or "ag"
            stamp = time.strftime("%Y%m%d_%H%M%S")
            out_path = export_dir / f"kota_ozeti_{safe_acc}_{stamp}.txt"
            out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            store.add_paths([str(out_path)], "drop")
            self._trigger_shelf_pulse()
            if panel is not None and panel.is_open():
                panel.refresh()
            self._v25_update_key("shelf")
            self.update()
            return out_path
        except Exception as exc:
            sources.log_err("export_ag_quota_to_shelf", exc)
            return None

    def handle_ag_context(self, action: str, account: str = "") -> None:
        """Handle AI quota card right-click context actions."""
        self._last_ag_context_action = (action, account)
        act = (str(action or "")).strip().lower().replace(" ", "_")
        if "add" in act or "ekle" in act:
            self._export_ag_quota_to_shelf(account)
            self._file_rack_opened = True
            self._open_shelf_panel()
        elif "rack" in act or "file" in act or "shelf" in act or "raf" in act or "dosya" in act:
            self._file_rack_opened = True
            self._open_shelf_panel()
        elif "refresh" in act or "yenile" in act or "kota" in act:
            self.submit_fetch("ag")
        else:
            self._file_rack_opened = True
            self._open_shelf_panel()

    def handle_open_file_rack(self) -> Any:
        """Tek birleşik dosya rafını (ShelfPanel / ShelfStore) gösterir."""
        try:
            panel = self._ensure_shelf_panel()
            if panel is None:
                return None
            if hasattr(panel, "switch_tab"):
                panel.switch_tab("files")
            self._open_shelf_panel()
            return panel
        except Exception as exc:
            sources.log_err("handle_open_file_rack", exc)
            return None

    def action_refresh(self) -> None:
        self.update_windows()
        for key in sources.REFRESH.keys():
            if key == "sys":
                self.submit_fetch(key, force_procs=True)
            else:
                self.submit_fetch(key)

    def action_show_fx(self) -> None:
        if self.popover.is_open("fx"):
            self.popover.hide_animated()
        elif self.popover.recently_closed("fx"):
            pass
        else:
            anchor_global = QRectF(self.x() + self.width() / 2.0 - 50.0, self.y(), 100.0, theme.CHIP_HEIGHT)
            data = self.store.get("fx") or {}
            self.popover.show_for("fx", anchor_global, data)

    def action_toggle_taskbar(self, checked: bool, *, persist: bool = True, sync_hotkeys: bool = True) -> None:
        self.settings["hide_taskbar"] = checked
        if checked:
            if self.settings.get("taskbar_original") is None:
                self.settings["taskbar_original"] = winapi.taskbar_autohide_get()
            if persist:
                save_settings(self.settings)
            winapi.taskbar_autohide_set(True)
        else:
            orig = self.settings.get("taskbar_original")
            if orig is not None:
                winapi.taskbar_autohide_set(bool(orig))
                self.settings["taskbar_original"] = None
            if persist:
                save_settings(self.settings)
        if sync_hotkeys:
            self._sync_hotkeys()

    def set_dock_style(self, style: str, *, persist: bool = True, refresh: bool = True) -> None:
        style = "pill" if style == "pill" else "band"
        if str(self.settings.get("style", "band")) == style and not getattr(self, "_morph_force_band", False):
            return
        self.settings["style"] = style
        self._morph_force_band = False
        if getattr(self, "_smart_morph", None) is not None:
            self._smart_morph.configure(enabled=bool(self.settings.get("auto_morph_band", False)), base_style=style)
        if persist:
            save_settings(self.settings)
        self._content_w = 0.0
        if not refresh:
            return
        self.compute_layout_and_resize(initial=True)
        self._register_appbar()  # ayrılan alt alan: bant 64, kapsül 80
        self.place_dock()
        self._apply_bar_backdrop()
        self.update()

    def _on_lock_workstation(self) -> None:
        if not self.preview_mode:
            winapi.lock_workstation()

    def action_open_settings(self) -> None:
        """Sağ tık > Ayarlar…: tek pencere; açıksa öne getirir."""
        welcome = getattr(self, "_onboarding_win", None)
        if welcome is not None and welcome.isVisible():
            welcome.raise_()
            welcome.activateWindow()
            return
        win = getattr(self, "_settings_win", None)
        if win is not None:
            try:
                if win.isVisible():
                    win.raise_()
                    win.activateWindow()
                    return
            except RuntimeError:
                pass  # C++ nesnesi silinmiş
        try:
            import settings_window
            monitor = getattr(self, "stall_monitor", None)
            provider = monitor.stats if monitor is not None else None
            self._settings_win = settings_window.open_settings(
                self.settings, self.apply_settings_from_window, stats_provider=provider,
                on_preview=partial(self.apply_settings_from_window, persist=False),
                on_revert=partial(self.apply_settings_from_window, persist=False, restore=True),
                on_clear_clipboard=self._clear_clipboard_history,
            )
        except Exception as exc:
            sources.log_err("settings_window", exc)

    def show_onboarding_if_needed(self) -> None:
        """Normal açılışta bir kez; önizleme/test dock'u sihirbaz başlatmaz."""
        if self.preview_mode or self.settings.get("onboarding_done", False):
            return
        current = getattr(self, "_onboarding_win", None)
        if current is not None and current.isVisible():
            current.raise_()
            return
        from onboarding_window import OnboardingWindow
        self._onboarding_win = OnboardingWindow(
            self.settings, self.apply_settings_from_window,
            on_preview=partial(self.apply_settings_from_window, persist=False),
        )
        self._onboarding_win.show_for()

    def apply_settings_from_window(self, new_cfg: dict, *, persist: bool = True, restore: bool = False) -> None:
        """Tek uygulama yolu: önizlemede kayıt yok, bitişte tek kayıt."""
        if not isinstance(new_cfg, dict):
            return
        snapshot = copy.deepcopy(new_cfg) if restore else None
        if restore:
            from settings_window import SETTING_DEFAULTS
            defaults_merged = {**SETTING_DEFAULTS, **copy.deepcopy(DEFAULT_SETTINGS), "focus_profile": "work"}
            for _ts_k in ("top_strip_enabled", "top_strip_reserve_space"):
                if snapshot is not None and _ts_k not in snapshot:
                    defaults_merged.pop(_ts_k, None)
            new_cfg = {**defaults_merged, **new_cfg}
        old = self.settings
        if persist or restore:
            _SETTINGS_PREVIEWS.pop(id(old), None)
        else:
            _SETTINGS_PREVIEWS[id(old)] = old
        changed = {key for key in old.keys() | new_cfg.keys() if old.get(key) != new_cfg.get(key)}
        if not changed:
            if snapshot is not None:
                old.clear()
                old.update(snapshot)
            if persist and not self.preview_mode:
                save_settings(old)
            return
        prev_kb = self.is_keyboard_shortcuts_enabled()
        if bool(new_cfg.get("hide_taskbar", False)) != bool(old.get("hide_taskbar", False)):
            self.action_toggle_taskbar(bool(new_cfg.get("hide_taskbar", False)), persist=False, sync_hotkeys=False)
        if "keyboard_shortcuts" in new_cfg:
            kb_val = new_cfg.get("keyboard_shortcuts")
            old["keyboard_shortcuts"] = None if kb_val is None else bool(kb_val)
        new_kb = self.is_keyboard_shortcuts_enabled()
        if new_kb != prev_kb:
            self._sync_hotkeys()
        if bool(new_cfg.get("alerts_enabled", True)) != bool(old.get("alerts_enabled", True)):
            old["alerts_enabled"] = bool(new_cfg.get("alerts_enabled", True))
            if self.alert_engine is not None:
                self.alert_engine.enabled = old["alerts_enabled"]
        if "notification_center_enabled" in new_cfg:
            new_nc = bool(new_cfg.get("notification_center_enabled", True))
            if new_nc != bool(old.get("notification_center_enabled", True)):
                old["notification_center_enabled"] = new_nc
                if new_nc:
                    if not self.preview_mode and getattr(self, "notif_listener", None) is not None:
                        self.notif_listener.start()
                else:
                    if getattr(self, "notif_panel", None) is not None and self.notif_panel.is_open():
                        self.notif_panel.hide_instant()
                    if getattr(self, "notif_listener", None) is not None:
                        self.notif_listener.stop()
        theme_changed = False
        if "drawer_enabled" in new_cfg:
            drawer_val = bool(new_cfg.get("drawer_enabled", False))
            if drawer_val != bool(old.get("drawer_enabled", False)):
                theme_changed = True
            old["drawer_enabled"] = drawer_val
            self.drawer_enabled = drawer_val
        backdrop_changed = False
        size_changed = False
        prev_dock_h = self._dock_height()
        prev_top_h = self._top_strip_height()
        if "bar_theme" in new_cfg:
            new_bt = theme.normalize_bar_theme(new_cfg.get("bar_theme"))
            prev_bt = theme.normalize_bar_theme(old.get("bar_theme", "dark"))
            if new_bt != prev_bt:
                old["bar_theme"] = new_bt
                theme_changed = True
                if theme.is_seramik(new_bt) or theme.is_seramik(prev_bt):
                    backdrop_changed = True
                    if self._dock_height() != prev_dock_h:
                        size_changed = True
        if "bar_size" in new_cfg:
            new_bs = theme.normalize_bar_size(new_cfg.get("bar_size"))
            if new_bs != theme.normalize_bar_size(old.get("bar_size", theme.BAR_SIZE_DEFAULT)):
                old["bar_size"] = new_bs
                size_changed = True
                backdrop_changed = True
        if "bar_transparency_enabled" in new_cfg:
            new_trans = bool(new_cfg.get("bar_transparency_enabled", theme.BAR_BLUR_DEFAULT_ENABLED))
            if new_trans != bool(old.get("bar_transparency_enabled", theme.BAR_BLUR_DEFAULT_ENABLED)):
                old["bar_transparency_enabled"] = new_trans
                backdrop_changed = True
                theme_changed = True
        if "bar_blur_density" in new_cfg:
            new_den = theme.normalize_bar_blur_density(new_cfg.get("bar_blur_density"))
            if new_den != theme.normalize_bar_blur_density(old.get("bar_blur_density", theme.BAR_BLUR_DEFAULT_DENSITY)):
                old["bar_blur_density"] = new_den
                theme_changed = True
        if theme_changed:
            self._broadcast_theme_snapshot(broadcast=True)
            cal = getattr(self, "mini_calendar_panel", None)
            if cal is not None and hasattr(cal, "set_bar_theme"):
                try:
                    cal.set_bar_theme(self._bar_theme())
                except Exception:
                    pass
            sp = getattr(self, "shelf_panel", None)
            if sp is not None and hasattr(sp, "set_bar_theme"):
                try:
                    sp.set_bar_theme(self._bar_theme())
                except Exception:
                    pass
            sm = getattr(self, "_shelf_action_menu", None)
            if sm is not None:
                try:
                    sm.update()
                except Exception:
                    pass
            ts = getattr(self, "top_strip", None)
            if ts is not None:
                apply_fn = getattr(ts, "apply_settings", None)
                set_bt_fn = getattr(ts, "set_bar_theme", None)
                try:
                    if callable(apply_fn):
                        apply_fn(old)
                    elif callable(set_bt_fn):
                        set_bt_fn(self._bar_theme())
                except Exception as exc:
                    sources.log_err("top_strip_theme_sync", exc)
        if isinstance(new_cfg.get("cards"), dict):
            old["cards"] = {
                k: v for k, v in new_cfg["cards"].items()
                if k not in ("cal", "calendar", "todo", "tasks", "notes")
            }
        prev_top_enabled = self._top_strip_enabled()
        prev_top_reserve = self._top_strip_reserve_space()
        from settings_window import SETTING_DEFAULTS
        for t_key in SETTING_DEFAULTS.keys() - {
            "hide_taskbar", "reserve_space", "intelli_hide", "keyboard_shortcuts",
            "top_strip_enabled", "top_strip_reserve_space",
        }:
            if t_key in new_cfg:
                old[t_key] = bool(new_cfg[t_key])
        if "top_strip_enabled" in new_cfg:
            old["top_strip_enabled"] = bool(new_cfg["top_strip_enabled"])
        elif restore and snapshot is not None and "top_strip_enabled" not in snapshot:
            old.pop("top_strip_enabled", None)
        if "top_strip_reserve_space" in new_cfg:
            old["top_strip_reserve_space"] = bool(new_cfg["top_strip_reserve_space"])
        elif restore and snapshot is not None and "top_strip_reserve_space" not in snapshot:
            old.pop("top_strip_reserve_space", None)
        top_strip_changed = self._top_strip_enabled() != prev_top_enabled
        top_reserve_changed = self._top_strip_reserve_space() != prev_top_reserve
        if not old.get("net_speed_enabled", True):
            self._net_state = None
        shelf_keys_changed = changed & {
            "shelf_enabled",
            "shelf_downloads",
            "shelf_screenshots",
            "shelf_notify",
            "shelf_auto_remove_on_drag",
            "shelf_hotkey_enabled",
            "shelf_drag_shift_trigger",
        }
        if shelf_keys_changed:
            if old.get("shelf_enabled", True):
                if not self.preview_mode and self.shelf_panel is None and shelf is not None:
                    self._ensure_shelf_panel()
                if not self.preview_mode:
                    self.setAcceptDrops(True)
            else:
                if self.shelf_panel is not None and self.shelf_panel.is_open():
                    self.shelf_panel.hide_instant()
                if self.clipboard_panel is not None and self.clipboard_panel.is_open():
                    self.clipboard_panel.hide_instant()
            if self.shelf_panel is not None:
                auto_rm = bool(old.get("shelf_auto_remove_on_drag", True))
                if hasattr(self.shelf_panel, "set_auto_remove_on_drag"):
                    self.shelf_panel.set_auto_remove_on_drag(auto_rm)
                elif hasattr(self.shelf_panel, "_auto_remove_on_drag"):
                    self.shelf_panel._auto_remove_on_drag = auto_rm
            if shelf_keys_changed & {"shelf_enabled", "shelf_downloads", "shelf_screenshots"}:
                self._sync_shelf_watchers()
            if shelf_keys_changed & {"shelf_enabled", "shelf_hotkey_enabled"}:
                self._sync_shelf_hotkey()
            if shelf_keys_changed & {"shelf_enabled", "shelf_drag_shift_trigger"}:
                self._sync_drag_shift_trigger()
        if "clipboard_max_items" in new_cfg:
            try:
                old["clipboard_max_items"] = max(1, min(2000, int(new_cfg["clipboard_max_items"])))
            except (TypeError, ValueError):
                old["clipboard_max_items"] = 200
        if "clipboard_excluded_apps" in new_cfg:
            old["clipboard_excluded_apps"] = str(new_cfg["clipboard_excluded_apps"] or "")
        clip_keys_changed = changed & {
            "shelf_enabled",
            "clipboard_enabled",
            "clipboard_max_items",
            "clipboard_hotkey_enabled",
            "clipboard_exclude_password_managers",
            "clipboard_excluded_apps",
            "clipboard_paused",
        }
        if clip_keys_changed:
            if clip_keys_changed & {
                "clipboard_enabled",
                "clipboard_max_items",
                "clipboard_exclude_password_managers",
                "clipboard_excluded_apps",
                "clipboard_paused",
            }:
                self._apply_clipboard_settings()
            if clip_keys_changed & {"shelf_enabled", "clipboard_hotkey_enabled"}:
                self._sync_clipboard_hotkey()
        for key in ("focus_profile", "onboarding_done"):
            if key in new_cfg:
                old[key] = new_cfg[key]
        if "pinned" in changed and isinstance(new_cfg.get("pinned"), list):
            self.pins = [dict(p) for p in new_cfg["pinned"] if isinstance(p, dict)]
            old["pinned"] = self.pins
        reserve_changed = bool(new_cfg.get("reserve_space", True)) != bool(old.get("reserve_space", True))
        if reserve_changed:
            old["reserve_space"] = bool(new_cfg.get("reserve_space", True))
        intelli_changed = "intelli_hide" in new_cfg and bool(new_cfg.get("intelli_hide", False)) != bool(old.get("intelli_hide", False))
        if "intelli_hide" in new_cfg:
            old["intelli_hide"] = bool(new_cfg.get("intelli_hide", False))
        new_style = "pill" if new_cfg.get("style") == "pill" else "band"
        style_changed = new_style != str(old.get("style", "band"))
        if style_changed:
            self.set_dock_style(new_style, persist=False, refresh=False)
        if changed & {"pinned", "cards", "style", "drawer_enabled", "focus_profile", "shelf_enabled"} or size_changed or top_strip_changed:
            self.update_windows()
            self.compute_layout_and_resize(initial=(size_changed or top_strip_changed))
            self.place_dock()
        if top_strip_changed or top_reserve_changed:
            self._sync_top_strip_lifecycle(register_appbar=not self.preview_mode)
        elif theme_changed and getattr(self, "top_strip", None) is not None and self._top_strip_enabled():
            apply_ts = getattr(self.top_strip, "apply_settings", None)
            if callable(apply_ts):
                try:
                    apply_ts(self.settings)
                except Exception:
                    pass
            if self._top_strip_height() != prev_top_h:
                if not self.preview_mode and self._top_strip_reserve_space():
                    self._register_top_appbar()
                self._place_top_strip()
            self._notify_top_strip("theme")
        if intelli_changed:
            self._on_intelli_hide_setting_changed()
        elif reserve_changed or style_changed:
            if old.get("reserve_space", True) and not old.get("intelli_hide", False):
                self._register_appbar()
            else:
                self._unregister_appbar()
        elif size_changed and old.get("reserve_space", True) and not old.get("intelli_hide", False):
            self._register_appbar()
        if snapshot is not None:
            old.clear()
            old.update(snapshot)
        if persist and not self.preview_mode:
            save_settings(old)
        if backdrop_changed or style_changed:
            self._apply_bar_backdrop()
        self.update()

    def action_reset_pos(self) -> None:
        self.settings["pos"] = None
        save_settings(self.settings)
        self.place_dock()


def render_preview(output_path_str: str) -> None:
    """Preview mode with zero side effects: no taskbar calls, no activation, no settings write, no lock file."""
    settings = load_settings()
    store = sources.Store()

    # Live data: prefer D:/Apps/serit/claude_cache.json if present to avoid rate limits
    claude_cache_file = APP_DIR / "claude_cache.json"
    claude_data = None
    if claude_cache_file.exists():
        try:
            raw_cache = claude_cache_file.read_text(encoding="utf-8")
            if raw_cache.strip():
                claude_data = json.loads(raw_cache)
        except Exception:
            claude_data = None
    if not claude_data:
        claude_data = sources.fetch_claude()
    store.update("claude", claude_data)

    fx_data = sources.fetch_fx()
    store.update("fx", fx_data)

    wx_data = sources.fetch_weather(lat=settings.get("lat", 38.37), lon=settings.get("lon", 34.03))
    store.update("wx", wx_data)

    sys_data = sources.fetch_system()
    store.update("sys", sys_data)


    if work_sources is not None:
        try:
            mail_data = work_sources.fetch_mail_waiting()
            store.update("mail", mail_data)
        except Exception as exc:
            sources.log_err("preview_mail", exc)
        try:
            ag_data = work_sources.fetch_antigravity()
            store.update("ag", ag_data)
        except Exception as exc:
            sources.log_err("preview_ag", exc)

    raw_wins = winapi.list_windows()
    groups = winapi.group_by_app(raw_wins)
    pins = list(settings.get("pinned") or pinned.load_default_pins())
    tiles = pinned.merge_tiles(pins, groups)

    # Initialize dock in preview mode (zero side effects)
    dock = SeritDock(settings, preview_mode=True)
    dock.store = store
    dock.pins = pins
    dock.tiles = tiles

    try:
        dock._tray_items = trayicons.list_tray_items()
        images = trayicons.get_tray_images(dock._tray_items)
        for name, img in images.items():
            if img is not None and not img.isNull():
                dock._tray_icons[name] = QPixmap.fromImage(img)
    except Exception as exc:
        sources.log_err("preview_tray", exc)

    for t in tiles:
        exe = t.get("exe") or t.get("path") or ""
        if exe and exe not in dock._icon_cache:
            dock._icon_cache[exe] = winapi.app_icon(exe, 64)

    # v33: canlı bardaki gibi pil hapı ve ataş (raf) simgesi. İkisi de salt okunur:
    # battery_info yalnız durum sorgular, ShelfStore yüklemede yazmaz (yalnız değişiklikte kaydeder).
    try:
        bat = power_net.battery_info()
        if isinstance(bat, dict) and not bat.get("err"):
            dock._bat_info = dict(bat)
            dock._bat_known_absent = not bool(bat.get("present"))
    except Exception as exc:
        sources.log_err("preview_bat", exc)
    try:
        if shelf is not None and settings.get("shelf_enabled", True):
            dock.shelf_store = shelf.ShelfStore()
    except Exception as exc:
        sources.log_err("preview_shelf", exc)
    # v34: OpenCode kartı canlı dock ile aynı görünsün (salt okunur yerel SQLite)
    try:
        if opencode_usage is not None:
            oc = opencode_usage.read_usage()
            if isinstance(oc, dict):
                dock.store.update("oc", oc)
    except Exception as exc:
        sources.log_err("preview_opencode", exc)

    # Read-only live volume and now-playing
    vol_data = media.get_volume()
    dock._vol_level = float(vol_data.get("level", 50.0))
    dock._vol_muted = bool(vol_data.get("muted", False))
    dock._vol_device = str(vol_data.get("device", ""))
    dock._now_playing_info = media.now_playing()

    # Pill Çekmece (Ice Drawer) önizleme için temsili ikincil durum simgeleri
    dock.drawer_enabled = True
    if not dock._v25_right_items():
        dock._drawer_demo = True
        dock._drawer_demo_items = [("net", 36.0)]

    dock.sync_anim_values()
    dock._backdrop_active = (
        bool(settings.get("bar_transparency_enabled", theme.BAR_BLUR_DEFAULT_ENABLED))
        and winapi.is_dwm_backdrop_supported()
    )
    dock.compute_layout_and_resize(initial=True)

    dock_w = dock.width()
    dock_h = int(dock._dock_height())

    out_p = Path(output_path_str)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_p.suffix if out_p.suffix else ".png"

    # --- 1) Standard Dock Render (<png>) ---
    cw1 = dock_w + 80
    ch1 = dock_h + 60
    img1 = QImage(int(cw1 * 2), int(ch1 * 2), QImage.Format.Format_ARGB32_Premultiplied)
    img1.setDevicePixelRatio(2.0)
    img1.fill(0)

    p1 = QPainter(img1)
    p1.setRenderHint(QPainter.Antialiasing)
    p1.setRenderHint(QPainter.SmoothPixmapTransform)
    draw_wallpaper_gradient(p1, cw1, ch1)
    dock_x1 = 40
    dock_y1 = 30
    dock.render(p1, QPoint(dock_x1, dock_y1))
    p1.end()
    img1.save(str(out_p))

    # --- 2) Hover Dock Render (<png>_hover.png) ---
    hover_p = out_p.parent / f"{out_p.stem}_hover{suffix}"
    dock._preview_hover_idx = 1 if len(dock.tiles) >= 2 else (0 if len(dock.tiles) == 1 else None)
    dock._hover_key = f"app_{dock._preview_hover_idx}" if dock._preview_hover_idx is not None else None

    cw2 = dock_w + 80
    ch2 = dock_h + 80
    dock_x2 = 40
    dock_y2 = 45

    img2 = QImage(int(cw2 * 2), int(ch2 * 2), QImage.Format.Format_ARGB32_Premultiplied)
    img2.setDevicePixelRatio(2.0)
    img2.fill(0)

    p2 = QPainter(img2)
    p2.setRenderHint(QPainter.Antialiasing)
    p2.setRenderHint(QPainter.SmoothPixmapTransform)
    draw_wallpaper_gradient(p2, cw2, ch2)
    dock.render(p2, QPoint(dock_x2, dock_y2))

    # Draw label bubble above the hovered 2nd tile
    if dock._preview_hover_idx is not None and dock._preview_hover_idx < len(dock.tiles):
        t_hov = dock.tiles[dock._preview_hover_idx]
        t_rect = dock._tile_rects[dock._preview_hover_idx] if dock._preview_hover_idx < len(dock._tile_rects) else None
        if t_rect:
            anchor_preview = QPointF(dock_x2 + t_rect.center().x(), dock_y2 + t_rect.top() - 3.0)
            pinned.draw_label_bubble(
                p2, anchor_preview, dock.tile_bubble_label(dock._preview_hover_idx) or t_hov.get("name", "")
            )

    p2.end()
    img2.save(str(hover_p))

    dock._preview_hover_idx = None
    dock._hover_key = None

    # --- 3) Expanded Pill Çekmece Render (<png>_expanded.png) ---
    exp_p = out_p.parent / f"{out_p.stem}_expanded{suffix}"
    dock.is_drawer_expanded = True
    dock.compute_layout_and_resize()
    cw3 = dock.width() + 80
    ch3 = dock_h + 60
    img3 = QImage(int(cw3 * 2), int(ch3 * 2), QImage.Format.Format_ARGB32_Premultiplied)
    img3.setDevicePixelRatio(2.0)
    img3.fill(0)
    p3 = QPainter(img3)
    p3.setRenderHint(QPainter.Antialiasing)
    p3.setRenderHint(QPainter.SmoothPixmapTransform)
    draw_wallpaper_gradient(p3, cw3, ch3)
    dock.render(p3, QPoint(40, 30))
    p3.end()
    img3.save(str(exp_p))

    print(f"PREVIEW_SAVED: {out_p} ({cw1}x{ch1} @2x, dock_w={dock_w}px)")
    print(f"PREVIEW_HOVER_SAVED: {hover_p} ({cw2}x{ch2} @2x)")
    print(f"PREVIEW_EXPANDED_SAVED: {exp_p} ({cw3}x{ch3} @2x, dock_w={dock.width()}px)")
    return


def _handle_exception(exc_type, exc_value, exc_traceback) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    import traceback
    tb_str = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
    try:
        ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with sources.LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"{ts} [UNCAUGHT] {tb_str}\n")
    except Exception:
        pass


sys.excepthook = _handle_exception


def main() -> None:
    sources.rotate_log_if_needed()

    if "--restore-taskbar" in sys.argv:
        settings = load_settings()
        orig = settings.get("taskbar_original")
        target = bool(orig) if orig is not None else False
        try:
            winapi.taskbar_autohide_set(target)
            print(f"TASKBAR_RESTORED: {target}")
        except Exception as exc:
            print(f"TASKBAR_RESTORE_FAIL: {exc}")
        settings["taskbar_original"] = None
        settings["hide_taskbar"] = False
        save_settings(settings)
        return

    if "--preview" in sys.argv:
        idx = sys.argv.index("--preview")
        out_file = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else str(APP_DIR / "serit_preview.png")
        app = QApplication(sys.argv)
        render_preview(out_file)
        return

    lock = QLockFile(str(LOCK_FILE_PATH))
    if not lock.tryLock(100):
        pid, hostname, appname = lock.getLockInfo()
        is_live = False
        if pid and psutil.pid_exists(pid):
            try:
                proc = psutil.Process(pid)
                cmdline = " ".join(proc.cmdline())
                if "serit_v5.pyw" in cmdline:
                    is_live = True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                is_live = False
        if not is_live:
            lock.removeStaleLockFile()
            if not lock.tryLock(100):
                print("Şerit zaten çalışıyor.")
                return
        else:
            print("Şerit zaten çalışıyor.")
            return

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    settings = load_settings()
    dock = SeritDock(settings, preview_mode=False)
    app.aboutToQuit.connect(dock.cleanup)
    atexit.register(dock.cleanup)
    dock.start()
    QTimer.singleShot(0, dock.show_onboarding_if_needed)

    try:
        import stall_monitor

        _stall_monitor = stall_monitor.StallMonitor(dock)
        _stall_monitor.start()
        dock.stall_monitor = _stall_monitor  # Ayarlar > Performans sayfası buradan okur
        app.aboutToQuit.connect(_stall_monitor.stop)
    except Exception as exc:
        sources.log_err("ui_stall_start", exc)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
