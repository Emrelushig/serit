"""Ses mikseri paneli — panel_style v2 ortak panel kiti üzerinde (27 Eki 2026, A tasarımı).

- Başlık: 'Ses' + etkileşimli cihaz rozeti ('Hoparlör · Realtek Audio ›') + kapat ×.
- GENEL SES kartı: ana kaydırıcı (SOUND dolgu, gerçek seviye; sessizde 'Sessiz') + sağıda sessiz düğmesi.
- UYGULAMALAR kartı: oturum başına satır — 24 px uygulama ikonu, ad, compact kaydırıcı
  (10 px iz + 14 px tutaç), yüzde, küçük sessiz düğmesi; oynatan uygulamada mavi nokta.
  Boş durum: 'Ses çalan uygulama yok'. 6 satırdan fazlası kaydırılır.
- Alt bilgi: 'Windows ses · HH:MM' + 'Ses ayarları' hayalet düğmesi (ms-settings:apps-volume).
- Ana/AP düzey τ birleştirme: ~40 ms ana, ~60 ms uygulama (ağır iş GUI dışı işçi iş parçacığında).
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import (
    QObject,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

# Add serit dir to sys.path if not present
_serit_dir = str(Path(__file__).resolve().parent)
if _serit_dir not in sys.path:
    sys.path.insert(0, _serit_dir)

import panel_style

try:
    import media
except ImportError:
    media = None

try:
    import winapi
except ImportError:
    winapi = None

try:
    import sources
except ImportError:
    sources = None

try:
    import audio_mixer
except ImportError:
    audio_mixer = None


def _log_err(source: str, exc: Exception) -> None:
    """Log an exception through sources.log_err if available."""
    if sources and hasattr(sources, "log_err"):
        try:
            sources.log_err(source, exc)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Vector Mark Drawings
# ---------------------------------------------------------------------------

def draw_equalizer_icon(p: QPainter, rect: QRectF, color: QColor) -> None:
    """Draw crisp 3-slider equalizer vector mark."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    cx = rect.center().x()
    cy = rect.center().y()
    h = 14.0

    # Vertical track lines
    x1 = cx - 5.0
    x2 = cx
    x3 = cx + 5.0
    y_top = cy - h / 2.0
    y_bot = cy + h / 2.0

    p.drawLine(QPointF(x1, y_top), QPointF(x1, y_bot))
    p.drawLine(QPointF(x2, y_top), QPointF(x2, y_bot))
    p.drawLine(QPointF(x3, y_top), QPointF(x3, y_bot))

    # Knob tick marks
    p.drawLine(QPointF(x1 - 2.0, cy - 2.5), QPointF(x1 + 2.0, cy - 2.5))
    p.drawLine(QPointF(x2 - 2.0, cy + 2.5), QPointF(x2 + 2.0, cy + 2.5))
    p.drawLine(QPointF(x3 - 2.0, cy - 1.0), QPointF(x3 + 2.0, cy - 1.0))
    p.restore()


def draw_speaker_icon(
    p: QPainter,
    rect: QRectF,
    color: QColor,
    muted: bool = False,
    level: Optional[float] = None,
) -> None:
    """Draw clean vector speaker icon with concentric sound arcs or mute cross/slash."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = rect.center().x()
    cy = rect.center().y()

    pen = QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(color)

    # 1. Hoparlör gövdesi (kutu + genişleyen huni)
    path = QPainterPath()
    # Sol arkalık kutusu
    path.moveTo(cx - 5.5, cy - 2.5)
    path.lineTo(cx - 3.2, cy - 2.5)
    # Genişleyen huni
    path.lineTo(cx - 0.5, cy - 5.2)
    path.lineTo(cx - 0.5, cy + 5.2)
    path.lineTo(cx - 3.2, cy + 2.5)
    path.lineTo(cx - 5.5, cy + 2.5)
    path.closeSubpath()
    p.drawPath(path)

    if muted:
        # Sessiz: Net ve şık çapraz 'x' işareti
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen_slash = QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen_slash)
        p.drawLine(QPointF(cx + 2.2, cy - 3.2), QPointF(cx + 6.6, cy + 3.2))
        p.drawLine(QPointF(cx + 6.6, cy - 3.2), QPointF(cx + 2.2, cy + 3.2))
    else:
        # Temiz ve eşmerkezli (concentric) ses dalgaları
        p.setBrush(Qt.BrushStyle.NoBrush)
        wave_pen = QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(wave_pen)

        # Huni ağzından çıkan eşmerkezli yaylar (tek merkez: cx - 1.0, cy)
        origin_x = cx - 1.0
        origin_y = cy

        # Ses seviyesine göre dalga sayısı (level verilmemişse standart 2 dalga)
        val = 100.0 if level is None else max(0.0, min(100.0, float(level)))
        if val > 0.0:
            # 1. Dalga (küçük yay)
            r1 = 4.2
            box1 = QRectF(origin_x - r1, origin_y - r1, 2.0 * r1, 2.0 * r1)
            p.drawArc(box1, -38 * 16, 76 * 16)

        if val > 40.0:
            # 2. Dalga (büyük yay)
            r2 = 7.4
            box2 = QRectF(origin_x - r2, origin_y - r2, 2.0 * r2, 2.0 * r2)
            p.drawArc(box2, -38 * 16, 76 * 16)

    p.restore()


def draw_bell_icon(p: QPainter, rect: QRectF, color: QColor) -> None:
    """Draw small vector bell icon (system sounds row fallback)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = rect.center().x()
    cy = rect.center().y()

    pen = QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    # Dome (top half circle)
    dome = QRectF(cx - 5.0, cy - 6.0, 10.0, 10.0)
    p.drawArc(dome, 0 * 16, 180 * 16)
    # Sides flaring slightly outwards
    p.drawLine(QPointF(cx - 5.0, cy - 1.0), QPointF(cx - 6.5, cy + 4.0))
    p.drawLine(QPointF(cx + 5.0, cy - 1.0), QPointF(cx + 6.5, cy + 4.0))
    # Base rim
    p.drawLine(QPointF(cx - 6.5, cy + 4.0), QPointF(cx + 6.5, cy + 4.0))
    # Clapper
    p.drawLine(QPointF(cx - 1.6, cy + 6.5), QPointF(cx + 1.6, cy + 6.5))
    p.restore()


def draw_fallback_app_icon(p: QPainter, rect: QRectF, name: str) -> None:
    """Draw sleek dark-glass monogram squircle when application icon is unavailable."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    box = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    grad = QLinearGradient(box.left(), box.top(), box.left(), box.bottom())
    grad.setColorAt(0.0, QColor(36, 50, 70))
    grad.setColorAt(1.0, QColor(24, 34, 48))
    p.setPen(QPen(QColor(110, 168, 254, 72), 1.0))
    p.setBrush(grad)
    p.drawPath(panel_style.rounded(box, 6.5))

    letter = (name.strip()[:1].upper()) if name.strip() else "S"
    p.setPen(panel_style.ACCENT)
    f = panel_style.font(11.0, QFont.Weight.DemiBold)
    p.setFont(f)
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, letter)
    p.restore()


# ---------------------------------------------------------------------------
# Rate-Limiting Coalescers
# ---------------------------------------------------------------------------

class MasterVolumeCoalescer(QObject):
    """Coalesces master volume changes (~40ms) to prevent flooding worker threads."""

    def __init__(self, parent: Optional[QObject] = None, interval_ms: int = 40) -> None:
        super().__init__(parent)
        self._interval_ms: int = interval_ms
        self._target_level: Optional[float] = None
        self._last_apply_time: float = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)

    def request(self, level: float, force: bool = False) -> None:
        self._target_level = float(level)
        now = time.monotonic()
        elapsed = now - self._last_apply_time
        if force or elapsed >= (self._interval_ms / 1000.0):
            self._timer.stop()
            self._flush()
        elif not self._timer.isActive():
            rem_ms = max(5, int((self._interval_ms / 1000.0 - elapsed) * 1000))
            self._timer.start(rem_ms)

    def _flush(self) -> None:
        if self._target_level is None:
            return
        lvl = self._target_level

        def _apply() -> None:
            if media and hasattr(media, "set_volume"):
                media.set_volume(lvl)

        if sources and hasattr(sources, "submit"):
            submitted = sources.submit("vol_set", _apply)
            if submitted:
                self._last_apply_time = time.monotonic()
            else:
                self._timer.start(15)
        else:
            _apply()
            self._last_apply_time = time.monotonic()

    def stop(self) -> None:
        self._timer.stop()


class AppVolumeCoalescer(QObject):
    """Coalesces per-application volume changes (~60ms), keeping pending latest per key."""

    def __init__(self, parent: Optional[QObject] = None, interval_ms: int = 60) -> None:
        super().__init__(parent)
        self._interval_ms: int = interval_ms
        self._pending: Dict[str, float] = {}
        self._last_submit_time: Dict[str, float] = {}
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)

    def request(self, key: str, level: float, force: bool = False) -> None:
        level = max(0.0, min(100.0, float(level)))
        self._pending[key] = level
        now = time.monotonic()
        last = self._last_submit_time.get(key, 0.0)
        elapsed_ms = (now - last) * 1000.0

        if force or elapsed_ms >= self._interval_ms:
            self._timer.stop()
            self._flush()
        elif not self._timer.isActive():
            rem_ms = max(5, int(self._interval_ms - elapsed_ms))
            self._timer.start(rem_ms)

    def _flush(self) -> None:
        if not self._pending:
            return
        items = list(self._pending.items())
        for key, lvl in items:
            target_int = max(0, min(100, int(round(lvl))))

            def _apply(k=key, v=target_int) -> None:
                if audio_mixer is not None and hasattr(audio_mixer, "set_session_level"):
                    audio_mixer.set_session_level(k, v)

            if sources and hasattr(sources, "submit"):
                sub_key = f"app_vol_{key}"
                submitted = sources.submit(sub_key, _apply)
                if submitted:
                    self._last_submit_time[key] = time.monotonic()
                    self._pending.pop(key, None)
                else:
                    self._timer.start(20)
            else:
                _apply()
                self._last_submit_time[key] = time.monotonic()
                self._pending.pop(key, None)

    def stop(self) -> None:
        self._timer.stop()


# ---------------------------------------------------------------------------
# VolumePopover Class (panel_style v2 'Ses' paneli)
# ---------------------------------------------------------------------------

CARD_OVER_H = 25.0    # draw_card üst başlığı: 15 px etiket + 10 px boşluk
MAIN_ROW_H = 46.0     # ana ses kaydırıcı satırı
ROW_H = 38.0          # uygulama satırı (etiket + 10 px iz + 14 px tutaç)
ROW_GAP = 10.0
EMPTY_H = 30.0        # 'Ses çalan uygulama yok'
MAX_VISIBLE_ROWS = 6
WHEEL_STEP = 2.0      # tekerleğin seviye adımı (eski davranış)
MASTER_MUTE_SZ = 28.0
APP_MUTE_SZ = 24.0
EMPTY_APPS_TEXT = "Ses çalan uygulama yok"


def _device_display(device: str) -> str:
    """'Speakers (Realtek(R) Audio)' -> 'Hoparlör · Realtek Audio' (media'dan)."""
    raw = str(device or "").strip()
    if not raw:
        return ""
    if media is not None and hasattr(media, "tr_device_name"):
        try:
            out = str(media.tr_device_name(raw) or "")
            return out or raw
        except Exception:
            return raw
    return raw


def _device_kind(display: str) -> str:
    """'Hoparlör · Realtek Audio' -> 'Hoparlör' (ana kaydırıcı etiketi)."""
    return display.split(" · ", 1)[0].strip() if display else ""


def _sanitize_session(raw: Any, idx: int) -> Dict[str, Any]:
    """Robustly sanitize an audio session dict; unknown level stays None ('—')."""
    if not isinstance(raw, dict):
        return {"key": f"app_{idx}", "name": "Uygulama", "exe": "", "level": None, "muted": False, "active": False}
    key = str(raw.get("key", raw.get("name", "")) or f"app_{idx}")
    nm_raw = raw.get("name")
    name = str(nm_raw).strip() if nm_raw is not None else ""
    level: Optional[float] = None
    if raw.get("level") is not None:
        try:
            f = float(raw["level"])
            if not (math.isnan(f) or math.isinf(f)):
                level = max(0.0, min(100.0, f))
        except (ValueError, TypeError):
            level = None
    return {
        "key": key,
        "name": name or "Uygulama",
        "exe": str(raw.get("exe") or ""),
        "level": level,
        "muted": bool(raw.get("muted", False)),
        "active": bool(raw.get("active", False)),
    }


class VolumePopover(panel_style.PopoverBase):
    """'Ses' mikser paneli — panel_style v2 ortak kit (352 px)."""

    WIDTH: int = int(panel_style.WIDTH["vol"])

    sessions_loaded = Signal(object)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        on_volume_change: Optional[Callable[[float, bool], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            activate_on_show=True,
            outside_click_close=False,
            recently_closed_ms=250.0,
        )
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        self.parent_dock = parent
        self.on_volume_change = on_volume_change

        # Master Audio State
        self._level: Optional[float] = 50.0
        self._muted: bool = False
        self._device: str = ""
        self._stamp: str = "—"

        # Sessions State
        self._sessions: List[Dict[str, Any]] = []

        # Interactive state
        self._dragging: Optional[str] = None  # "master" or "app:<key>"
        self._scroll_y: float = 0.0
        self._max_scroll_y: float = 0.0

        # Hover states
        self._hover_close: bool = False
        self._hover_footer: bool = False
        self._hover_master_mute: bool = False
        self._hover_master_slider: bool = False
        self._hover_session_mute: Optional[str] = None
        self._hover_session_slider: Optional[str] = None
        self._hover_session_row: Optional[str] = None

        # Hit rectangles cache
        self._btn_close_rect = QRectF()
        self._chip_rect = QRectF()
        self._footer_btn_rect = QRectF()
        self._hit_master_slider = QRectF()
        self._hit_master_mute = QRectF()
        self._hit_app_rows: List[Dict[str, Any]] = []

        # Rate-limiting coalescers
        self._master_coalescer = MasterVolumeCoalescer(self, interval_ms=40)
        self._app_coalescer = AppVolumeCoalescer(self, interval_ms=60)

        # 2s Periodic Session Refresher
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(2000)
        self._poll_timer.timeout.connect(self.refresh_sessions)

        # Signal connections
        self.sessions_loaded.connect(self._on_sessions_loaded)

        self.resize(self.WIDTH, self.compute_height())

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    def _target_pos(self) -> QPoint:
        """Anchor'ın üzerinde ortalanmış, ekran sınırlarına sıkışmış hedef konum."""
        if self._anchor_global is None:
            return QPoint(int(self.x()), int(self.y()))
        below = panel_style.upper_anchor_pos(self._anchor_global, self.width(), self.height())
        if below is not None:  # üst şerit anchor'ı: panel anchor'ın altında açılır
            return below
        anchor_cx = self._anchor_global.center().x()
        target_x = int(anchor_cx - self.width() / 2.0)
        target_y = int(self._anchor_global.top() - self.height() - panel_style.ANCHOR_GAP)

        screen = QGuiApplication.screenAt(self._anchor_global.center().toPoint())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geom = screen.availableGeometry()
            margin = 8
            min_x = geom.left() + margin
            max_x = geom.right() + 1 - self.width() - margin
            target_x = max(min_x, min(max_x, target_x)) if max_x >= min_x else min_x
            min_y = geom.top() + margin
            max_y = geom.bottom() + 1 - self.height() - margin
            if target_y < min_y:
                below_y = int(round(self._anchor_global.bottom() + panel_style.ANCHOR_GAP))
                target_y = below_y if below_y + self.height() <= geom.bottom() - margin else min_y
            elif target_y > max_y:
                target_y = max_y
        return QPoint(target_x, target_y)

    def _apps_rows_height(self) -> float:
        n = len(self._sessions)
        if n == 0:
            return EMPTY_H
        v = min(n, MAX_VISIBLE_ROWS)
        return v * ROW_H + (v - 1) * ROW_GAP

    def compute_height(self) -> int:
        """Panel yüksekliği kart ölçülerinden hesaplanır."""
        PAD, GAP = panel_style.PAD, panel_style.GAP
        master_card = 2 * panel_style.CARD_PAD + MAIN_ROW_H
        apps_card = 2 * panel_style.CARD_PAD + CARD_OVER_H + self._apps_rows_height()
        total = PAD + panel_style.HEADER_H + GAP + master_card + GAP + apps_card
        total += GAP + panel_style.FOOTER_H + PAD * 0.5
        return int(math.ceil(total))

    def show_for(
        self,
        anchor_global: Optional[QRectF] = None,
        level: Optional[float] = 50.0,
        muted: bool = False,
        device: str = "",
        *,
        switch_from_x: Optional[int] = None,
    ) -> None:
        """Position above anchor, clamp to screen, and animate in (ortak hareket)."""
        self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
        self._level = None if level is None else max(0.0, min(100.0, float(level)))
        self._muted = bool(muted)
        self._device = str(device)
        self._stamp = time.strftime("%H:%M")
        self._dragging = None
        self._scroll_y = 0.0

        self.resize(self.WIDTH, self.compute_height())

        dpr = 1.0
        if self._anchor_global is not None:
            screen = QGuiApplication.screenAt(self._anchor_global.center().toPoint())
            if screen is None:
                screen = QGuiApplication.primaryScreen()
            if screen is not None:
                dpr = screen.devicePixelRatio()

        hwnd = int(self.winId())
        if winapi and hasattr(winapi, "set_round_region"):
            try:
                winapi.set_round_region(hwnd, self.width(), self.height(), int(panel_style.R_PANEL), dpr)
            except Exception:
                pass

        # Start periodic 2s polling and fetch immediately
        self._poll_timer.start(2000)
        self.refresh_sessions()

        self._animate_in(switch_from_x)
        self.update()
        self.update()

    def update_volume(self, level: Optional[float], muted: bool, device: Optional[str] = None) -> None:
        """Update master volume level, mute state, and optional device name."""
        self._level = None if level is None else max(0.0, min(100.0, float(level)))
        self._muted = bool(muted)
        if device is not None:
            self._device = str(device)
        self.update()

    def update_sessions(self, sessions: List[Dict[str, Any]]) -> None:
        """Update active audio application sessions."""
        self._on_sessions_loaded(sessions)

    def refresh_sessions(self) -> None:
        """Trigger background audio session enumeration via worker thread."""
        def _fetch() -> list:
            if audio_mixer is not None and hasattr(audio_mixer, "list_sessions"):
                try:
                    res = audio_mixer.list_sessions()
                    return list(res) if isinstance(res, (list, tuple)) else []
                except Exception as exc:
                    _log_err("audio_mixer.list_sessions", exc)
                    return []
            return []

        def _on_done(key: str, res: Any) -> None:
            if isinstance(res, list):
                self.sessions_loaded.emit(res)
                if (
                    self.parent_dock
                    and hasattr(self.parent_dock, "dispatcher")
                    and self.parent_dock.dispatcher is not None
                ):
                    try:
                        self.parent_dock.dispatcher.data_ready.emit("audio_sessions", res)
                    except Exception:
                        pass

        if sources and hasattr(sources, "submit"):
            sources.submit("audio_sessions", _fetch, _on_done)
        else:
            res = _fetch()
            _on_done("audio_sessions", res)

    def hide(self) -> None:
        """Hide panel (hard close) and stop timers."""
        self._poll_timer.stop()
        self._master_coalescer.stop()
        self._app_coalescer.stop()
        self._dragging = None
        self._is_closing = False
        self._last_close_time = time.monotonic()
        super().hide()

    def hide_animated(self, on_done: Optional[Callable[[], None]] = None) -> None:
        """Close with the shared animate_out motion; durdurulabilir kaynakları önce serbest bırak."""
        self._poll_timer.stop()
        self._master_coalescer.stop()
        self._app_coalescer.stop()
        self._dragging = None
        super().hide_animated(on_done=on_done)

    def hide_instant(self) -> None:
        """Close without animation (e.g. switching to another capsule panel)."""
        self._poll_timer.stop()
        self._dragging = None
        super().hide_instant()

    # -----------------------------------------------------------------------
    # Internal Helpers & Thread-Safe Slots
    # -----------------------------------------------------------------------

    def _on_sessions_loaded(self, sessions: List[Dict[str, Any]]) -> None:
        """Handle sessions loaded on GUI thread without disrupting active drag."""
        raw_list = sessions if isinstance(sessions, list) else []
        old_count = len(self._sessions)

        # Merge or replace sessions, preserving current level if dragging
        active_drag_key = (
            self._dragging.split(":", 1)[1]
            if self._dragging and self._dragging.startswith("app:")
            else None
        )

        new_sessions: List[Dict[str, Any]] = []
        for i, s in enumerate(raw_list):
            item = _sanitize_session(s, i)
            if active_drag_key and item["key"] == active_drag_key:
                # Keep currently dragged local level
                for ex in self._sessions:
                    if str(ex.get("key", "")) == active_drag_key:
                        item["level"] = ex.get("level", item.get("level"))
                        break
            new_sessions.append(item)

        self._sessions = new_sessions

        # Recompute height if row count changed
        if len(self._sessions) != old_count:
            h = self.compute_height()
            if h != self.height():
                self.resize(self.WIDTH, h)
                self._reposition()

        self.update()

    def _reposition(self) -> None:
        """Position panel centered above anchor and clamp strictly inside screen bounds.

        Kullanılabilir alan (availableGeometry) esas alınır: AppBar/görev çubuğunun ayırdığı
        şeritlerin üstüne taşmaz. Üst şerit anchor'ında panel anchor'ın altına yerleşir.
        """
        if self._anchor_global is None:
            return

        below = panel_style.upper_anchor_pos(self._anchor_global, self.width(), self.height())
        if below is not None:
            self.move(below)
            return

        cx = self._anchor_global.center().x()
        target_x = int(round(cx - self.width() / 2.0))
        target_y = int(round(self._anchor_global.top() - self.height() - panel_style.ANCHOR_GAP))

        center_pt = self._anchor_global.center().toPoint()
        scr = QGuiApplication.screenAt(center_pt) or QGuiApplication.primaryScreen()
        if scr is not None:
            geom = scr.availableGeometry()
            margin = 8
            min_x = geom.left() + margin
            max_x = geom.right() + 1 - self.width() - margin
            if max_x >= min_x:
                target_x = max(min_x, min(max_x, target_x))
            else:
                target_x = min_x

            min_y = geom.top() + margin
            max_y = geom.bottom() + 1 - self.height() - margin
            if target_y < min_y:
                below_y = int(round(self._anchor_global.bottom() + panel_style.ANCHOR_GAP))
                if below_y + self.height() <= geom.bottom() - margin:
                    target_y = below_y
                else:
                    target_y = min_y
            elif target_y > max_y:
                target_y = max_y

        self.move(target_x, target_y)

    def _request_master_volume(self, level: float, force: bool = False) -> None:
        """Apply master volume request via coalescer and invoke dock callback."""
        self._level = max(0.0, min(100.0, float(level)))
        if self.on_volume_change:
            try:
                self.on_volume_change(self._level, self._muted)
            except Exception as exc:
                _log_err("on_volume_change", exc)
        self.update()

        if self.parent_dock and getattr(self.parent_dock, "preview_mode", False):
            return
        self._master_coalescer.request(self._level, force=force)

    def _request_session_level(self, key: str, level: float, force: bool = False) -> None:
        """Apply session level request via coalescer."""
        level = max(0.0, min(100.0, float(level)))
        for s in self._sessions:
            if str(s.get("key", "")) == key:
                s["level"] = level
                break
        self.update()

        if self.parent_dock and getattr(self.parent_dock, "preview_mode", False):
            return
        self._app_coalescer.request(key, level, force=force)

    def toggle_master_mute(self) -> None:
        """Toggle master mute state."""
        self._muted = not self._muted
        if self.on_volume_change:
            try:
                self.on_volume_change(self._level, self._muted)
            except Exception as exc:
                _log_err("on_volume_change", exc)
        self.update()

        def _apply() -> None:
            if media and hasattr(media, "toggle_mute"):
                media.toggle_mute()

        if self.parent_dock and getattr(self.parent_dock, "preview_mode", False):
            return
        if sources and hasattr(sources, "submit"):
            sources.submit("vol_mute", _apply)
        else:
            _apply()

    def toggle_session_mute(self, key: str) -> None:
        """Toggle mute state for an application session."""
        target_muted = False
        for s in self._sessions:
            if str(s.get("key", "")) == key:
                target_muted = not bool(s.get("muted", False))
                s["muted"] = target_muted
                break
        self.update()

        def _apply(k=key, m=target_muted) -> None:
            if audio_mixer is not None and hasattr(audio_mixer, "set_session_mute"):
                audio_mixer.set_session_mute(k, m)

        if self.parent_dock and getattr(self.parent_dock, "preview_mode", False):
            return
        if sources and hasattr(sources, "submit"):
            sources.submit(f"app_mute_{key}", _apply)
        else:
            _apply()

    def _open_windows_sound_settings(self) -> None:
        """Open Windows volume mixer settings page."""
        try:
            if hasattr(os, "startfile"):
                os.startfile("ms-settings:apps-volume")
            else:
                import subprocess
                subprocess.Popen(["start", "ms-settings:apps-volume"], shell=True)
        except Exception as exc:
            _log_err("open_audio_settings", exc)

    # -----------------------------------------------------------------------
    # Rendering (offscreen ölçekleme için ortak yol)
    # -----------------------------------------------------------------------

    def render_to_image(self, dpr: float = 2.0) -> Any:
        from PySide6.QtGui import QImage
        w_phys = max(1, int(self.width() * dpr))
        h_phys = max(1, int(self.height() * dpr))
        img = QImage(w_phys, h_phys, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._paint_card(p)
        p.end()
        return img

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint_card(p)
        finally:
            p.end()

    @staticmethod
    def _draw_header_icon(p: QPainter, r: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(110, 168, 254, 72), 1.0))
        p.setBrush(QColor(110, 168, 254, 34))
        p.drawPath(panel_style.rounded(r.adjusted(0.5, 0.5, -0.5, -0.5), 6.5))
        draw_equalizer_icon(p, r.adjusted(2.0, 2.0, -2.0, -2.0), panel_style.SOUND)
        p.restore()

    def _paint_card(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        PAD, GAP = panel_style.PAD, panel_style.GAP
        cw = w - 2.0 * PAD
        panel_style.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))

        # ------------------------------------------------------------------
        # 1. Başlık: 'Ses' + cihaz rozeti ('… ›') + kapat ×
        # ------------------------------------------------------------------
        dev_disp = _device_display(self._device)
        chip = f"{dev_disp} ›" if dev_disp else None
        hdr = panel_style.draw_header(
            p,
            QRectF(PAD, PAD, cw, panel_style.HEADER_H),
            "Ses",
            icon=self._draw_header_icon,
            chip=chip,
            close_hover=self._hover_close,
        )
        self._btn_close_rect = QRectF(hdr["close"]) if hdr.get("close") is not None else QRectF()
        self._chip_rect = QRectF(hdr["chip"]) if hdr.get("chip") is not None else QRectF()

        y = PAD + panel_style.HEADER_H + GAP

        # ------------------------------------------------------------------
        # 2. Ana çıkış ses kartı: sade kaydırıcı + sessiz düğmesi
        # ------------------------------------------------------------------
        master_h = 2 * panel_style.CARD_PAD + MAIN_ROW_H
        inner = panel_style.draw_card(p, QRectF(PAD, y, cw, master_h), overline=None)
        self._paint_master(p, inner)
        y += master_h + GAP

        # ------------------------------------------------------------------
        # 3. Uygulama mikseri kartı: oturum satırları / boş durum / kaydırma
        # ------------------------------------------------------------------
        apps_h = 2 * panel_style.CARD_PAD + CARD_OVER_H + self._apps_rows_height()
        n_sessions = len(self._sessions)
        over_right = (
            panel_style.turkish_upper(f"{n_sessions} uygulama") if n_sessions else None
        )
        inner2 = panel_style.draw_card(
            p, QRectF(PAD, y, cw, apps_h), "Uygulama mikseri", overline_right=over_right
        )
        self._paint_apps(p, inner2)
        y += apps_h + GAP

        # ------------------------------------------------------------------
        # 4. Alt bilgi: yalnız 'Ses ayarları' düğmesi
        # ------------------------------------------------------------------
        btn = panel_style.draw_footer(
            p,
            QRectF(PAD, y, cw, panel_style.FOOTER_H),
            "",
            "Ses ayarları",
            button_hover=self._hover_footer,
        )
        self._footer_btn_rect = QRectF(btn) if btn is not None else QRectF()
        assert h >= y + panel_style.FOOTER_H  # yükseklik formülü tutarlı kalmalı

    def _paint_master(self, p: QPainter, inner: QRectF) -> None:
        """GENEL SES satırı: hoparlör ikonu + etiket + % / 'Sessiz', hap iz, sessiz düğmesi."""
        lvl = self._level
        dev_disp = _device_display(self._device)
        main_label = _device_kind(dev_disp) or "—"

        mute_r = QRectF(inner.right() - MASTER_MUTE_SZ, inner.center().y() - MASTER_MUTE_SZ / 2.0,
                        MASTER_MUTE_SZ, MASTER_MUTE_SZ)
        self._hit_master_mute = QRectF(mute_r)

        slider_r = QRectF(inner.left(), inner.top(),
                          max(40.0, mute_r.left() - 10.0 - inner.left()), inner.height())
        hover = self._hover_master_slider or self._dragging == "master"
        res = panel_style.draw_slider(
            p,
            slider_r,
            main_label,
            lvl,
            fill=panel_style.SOUND,
            icon=lambda pp, r: draw_speaker_icon(
                pp, r, panel_style.DANGER if self._muted else panel_style.TEXT_BODY,
                muted=self._muted),
            hover=hover,
            muted=self._muted,
        )
        track = QRectF(res["track"])
        self._hit_master_slider = track.adjusted(-4.0, -10.0, 4.0, 10.0)

        # Sürükleme (slider drag) sırasında master anlık ses seviyesi görsel ipucu
        is_dragging_master = (self._dragging == "master")
        if is_dragging_master and lvl is not None and not self._muted:
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

            cue_text = panel_style.pct(lvl)
            cue_font = panel_style.font(11.5, QFont.Weight.Bold, tabular=True)
            p.setFont(cue_font)
            fm = panel_style.QFontMetricsF(cue_font)
            text_w = fm.horizontalAdvance(cue_text)

            badge_w = max(34.0, text_w + 12.0)
            badge_h = 18.0
            knob_center_x = (
                res["knob"].center().x()
                if not res["knob"].isNull()
                else track.left() + (max(0.0, min(100.0, float(lvl))) / 100.0) * track.width()
            )

            badge_x = max(track.left(), min(track.right() - badge_w, knob_center_x - badge_w / 2.0))
            badge_y = max(inner.top(), track.top() - badge_h - 4.0)
            badge_rect = QRectF(badge_x, badge_y, badge_w, badge_h)

            badge_path = panel_style.rounded(badge_rect, badge_h / 2.0)
            b_grad = QLinearGradient(badge_rect.left(), badge_rect.top(), badge_rect.left(), badge_rect.bottom())
            b_grad.setColorAt(0.0, QColor(14, 28, 48, 245))
            b_grad.setColorAt(1.0, QColor(8, 16, 30, 245))
            p.fillPath(badge_path, b_grad)
            p.setPen(QPen(panel_style.SOUND, 1.2))
            p.drawPath(badge_path)

            p.setPen(panel_style.SOUND)
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, cue_text)

            if not res["knob"].isNull():
                p.setPen(QPen(panel_style.SOUND, 1.5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(res["knob"].center(), 11.0, 11.0)

            p.restore()

        # Sessiz düğmesi (yuvarlak hap — akrilik hover durumu ve temiz simge)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._hover_master_mute:
            h_grad = QLinearGradient(mute_r.left(), mute_r.top(), mute_r.left(), mute_r.bottom())
            h_grad.setColorAt(0.0, QColor(255, 255, 255, 38))
            h_grad.setColorAt(1.0, QColor(255, 255, 255, 16))
            p.setBrush(h_grad)
            p.setPen(QPen(QColor(255, 255, 255, 45), 1.0))
        else:
            p.setPen(QPen(panel_style.BUTTON_BORDER, 1.0))
            p.setBrush(panel_style.BUTTON_BG)
        p.drawPath(panel_style.rounded(mute_r.adjusted(0.5, 0.5, -0.5, -0.5), panel_style.R_BUTTON))
        mute_icon_col = panel_style.DANGER if self._muted else (
            panel_style.TEXT if self._hover_master_mute else panel_style.TEXT_BODY)
        draw_speaker_icon(p, mute_r, mute_icon_col, muted=self._muted, level=self._level)
        p.restore()

    def _paint_apps(self, p: QPainter, inner: QRectF) -> None:
        """UYGULAMALAR satırları; boş durum metni; 6 satırdan fazlası kaydırılır."""
        n = len(self._sessions)
        self._hit_app_rows = []
        content_r = QRectF(inner)

        if n == 0:
            p.setFont(panel_style.f_body())
            p.setPen(panel_style.TEXT_MUTED)
            p.drawText(content_r, Qt.AlignmentFlag.AlignCenter, EMPTY_APPS_TEXT)
            return

        total_content_h = n * ROW_H + (n - 1) * ROW_GAP
        self._max_scroll_y = max(0.0, total_content_h - content_r.height())
        self._scroll_y = max(0.0, min(self._max_scroll_y, self._scroll_y))

        p.save()
        p.setClipRect(content_r)

        for i, session in enumerate(self._sessions):
            row_y = content_r.top() + i * (ROW_H + ROW_GAP) - self._scroll_y
            if row_y + ROW_H < content_r.top() or row_y > content_r.bottom():
                continue

            key = str(session["key"])
            name = str(session["name"])
            exe = str(session["exe"])
            level = session["level"]
            muted = bool(session["muted"])
            active = bool(session["active"])

            # Satır sınırları
            row_rect = QRectF(content_r.left(), row_y, content_r.width(), ROW_H)

            # Akrilik hover kart durumu (kullanıcı satır üzerine gelince veya bu satırı sürüklerken)
            is_hover_row = (self._hover_session_row == key) or (self._dragging == f"app:{key}")
            if is_hover_row:
                p.save()
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                row_bg = row_rect.adjusted(0.0, -1.0, 0.0, 1.0)
                row_path = panel_style.rounded(row_bg, 7.0)
                # Akrilik degrade dolgu: tepede ince aydınlık, tabanda sönümlenme
                row_grad = QLinearGradient(row_bg.left(), row_bg.top(), row_bg.left(), row_bg.bottom())
                row_grad.setColorAt(0.0, QColor(255, 255, 255, 18))
                row_grad.setColorAt(1.0, QColor(255, 255, 255, 7))
                p.fillPath(row_path, row_grad)
                # İnce specular üst kenar
                p.setPen(QPen(QColor(255, 255, 255, 26), 0.8))
                p.drawPath(row_path)
                p.restore()

            # 24 px uygulama ikonu (gerçek ikon; yoksa harf dolgusu / zil)
            icon_r = QRectF(content_r.left(), row_y + (ROW_H - 24.0) / 2.0, 24.0, 24.0)
            pix = QPixmap()
            if exe and winapi and hasattr(winapi, "app_icon"):
                try:
                    pix = winapi.app_icon(exe, 32)
                except Exception:
                    pix = QPixmap()
            if pix is not None and not pix.isNull():
                p.drawPixmap(icon_r.toRect(), pix)
            else:
                if key == "system" or name == "Sistem sesleri":
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(panel_style.BUTTON_BG)
                    p.drawEllipse(icon_r)
                    draw_bell_icon(p, icon_r, panel_style.TEXT_BODY)
                else:
                    draw_fallback_app_icon(p, icon_r, name)

            # 'Özel çalıyor' mavi nokta (ikonun sağ üst köşesinde)
            if active:
                p.save()
                p.setPen(Qt.PenStyle.NoPen)
                glow = QColor(panel_style.SOUND)
                glow.setAlpha(90)
                p.setBrush(glow)
                p.drawEllipse(QPointF(icon_r.right() - 2.0, icon_r.top() + 2.0), 5.0, 5.0)
                p.setBrush(panel_style.SOUND)
                p.drawEllipse(QPointF(icon_r.right() - 2.0, icon_r.top() + 2.0), 3.0, 3.0)
                p.restore()

            # Küçük sessiz düğmesi (sağda — akrilik hover durumu ve temiz simge)
            mute_r = QRectF(content_r.right() - APP_MUTE_SZ,
                            row_y + (ROW_H - APP_MUTE_SZ) / 2.0, APP_MUTE_SZ, APP_MUTE_SZ)
            hover_mute = (self._hover_session_mute == key)
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if hover_mute:
                # Akrilik hover durumu: parlak üst ışık, yumuşak cam degrade
                h_grad = QLinearGradient(mute_r.left(), mute_r.top(), mute_r.left(), mute_r.bottom())
                h_grad.setColorAt(0.0, QColor(255, 255, 255, 38))
                h_grad.setColorAt(1.0, QColor(255, 255, 255, 16))
                p.setBrush(h_grad)
                p.setPen(QPen(QColor(255, 255, 255, 45), 1.0))
            else:
                p.setPen(QPen(panel_style.BUTTON_BORDER, 1.0))
                p.setBrush(panel_style.BUTTON_BG)
            p.drawPath(panel_style.rounded(mute_r.adjusted(0.5, 0.5, -0.5, -0.5), panel_style.R_BUTTON))
            icon_mute_col = panel_style.DANGER if muted else (
                panel_style.TEXT if hover_mute else panel_style.TEXT_MUTED)
            draw_speaker_icon(p, mute_r, icon_mute_col, muted=muted, level=level)
            p.restore()

            # Compact kaydırıcı (10 px iz + 14 px tutaç); yüzde etiket satırının sağında
            slider_left = icon_r.right() + 10.0
            slider_r = QRectF(slider_left, row_y,
                              max(30.0, mute_r.left() - 10.0 - slider_left), ROW_H)
            is_dragging_app = (self._dragging == f"app:{key}")
            hover_row = (self._hover_session_slider == key) or is_dragging_app
            res = panel_style.draw_slider(
                p, slider_r, name, level, fill=panel_style.SOUND, muted=muted, hover=hover_row,
                compact=True,
            )
            track = QRectF(res["track"])

            # Sürükleme (slider drag) sırasında anlık ses seviyesi yüzdesi görsel ipucu
            if is_dragging_app and level is not None and not muted:
                p.save()
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

                cue_text = panel_style.pct(level)
                cue_font = panel_style.font(10.5, QFont.Weight.Bold, tabular=True)
                p.setFont(cue_font)
                fm = panel_style.QFontMetricsF(cue_font)
                text_w = fm.horizontalAdvance(cue_text)

                badge_w = max(32.0, text_w + 10.0)
                badge_h = 16.0
                knob_center_x = (
                    res["knob"].center().x()
                    if not res["knob"].isNull()
                    else track.left() + (max(0.0, min(100.0, float(level))) / 100.0) * track.width()
                )

                badge_x = max(track.left(), min(track.right() - badge_w, knob_center_x - badge_w / 2.0))
                badge_y = max(row_y, track.top() - badge_h - 2.0)
                badge_rect = QRectF(badge_x, badge_y, badge_w, badge_h)

                badge_path = panel_style.rounded(badge_rect, badge_h / 2.0)
                b_grad = QLinearGradient(badge_rect.left(), badge_rect.top(), badge_rect.left(), badge_rect.bottom())
                b_grad.setColorAt(0.0, QColor(14, 28, 48, 245))
                b_grad.setColorAt(1.0, QColor(8, 16, 30, 245))
                p.fillPath(badge_path, b_grad)
                p.setPen(QPen(panel_style.SOUND, 1.2))
                p.drawPath(badge_path)

                p.setPen(panel_style.SOUND)
                p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, cue_text)

                if not res["knob"].isNull():
                    p.setPen(QPen(panel_style.SOUND, 1.5))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawEllipse(res["knob"].center(), 8.0, 8.0)

                p.restore()

            self._hit_app_rows.append({
                "key": key,
                "row_rect": row_rect,
                "track_rect": track,
                "track": track,
                "slider_rect": track.adjusted(-4.0, -4.0, 4.0, 4.0),
                "hit_rect": track.adjusted(-4.0, -4.0, 4.0, 4.0),
                "mute_rect": QRectF(mute_r),
                "level": level,
                "muted": muted,
            })

        p.restore()

        # Kaydırma göstergesi
        if n > MAX_VISIBLE_ROWS and self._max_scroll_y > 0.0:
            sb_w = 3.0
            sb_x = content_r.right() + 4.0
            sb_track_h = content_r.height()
            sb_thumb_h = max(24.0, (content_r.height() / total_content_h) * sb_track_h)
            sb_thumb_y = content_r.top() + (self._scroll_y / self._max_scroll_y) * (sb_track_h - sb_thumb_h)
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 60))
            p.drawPath(panel_style.rounded(QRectF(sb_x, sb_thumb_y, sb_w, sb_thumb_h), 1.5))
            p.restore()

    # -----------------------------------------------------------------------
    # Interactive Events
    # -----------------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()

            # Kapat ×
            if self._btn_close_rect.contains(pos):
                self.hide_animated()
                event.accept()
                return

            # Cihaz rozeti ('›'): bugünkü ayar eylemi — Windows ses ayarları
            if self._chip_rect.contains(pos):
                self._open_windows_sound_settings()
                event.accept()
                return

            # Alt bilgi düğmesi: 'Ses ayarları'
            if self._footer_btn_rect.contains(pos):
                self._open_windows_sound_settings()
                event.accept()
                return

            # Ana sessiz düğmesi
            if self._hit_master_mute.contains(pos):
                self.toggle_master_mute()
                event.accept()
                return

            # Ana kaydırıcı
            if self._hit_master_slider.contains(pos):
                self._dragging = "master"
                value = panel_style.slider_value_at(self._hit_master_slider, pos.x())
                self._request_master_volume(value, force=False)
                event.accept()
                return

            # Uygulama satırları
            for row in self._hit_app_rows:
                key = row["key"]
                if row["mute_rect"].contains(pos):
                    self.toggle_session_mute(key)
                    event.accept()
                    return
                if row["slider_rect"].contains(pos):
                    self._dragging = f"app:{key}"
                    value = panel_style.slider_value_at(row["track_rect"], pos.x())
                    self._request_session_level(key, value, force=False)
                    event.accept()
                    return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()

        if self._dragging == "master":
            value = panel_style.slider_value_at(self._hit_master_slider, pos.x())
            self._request_master_volume(value, force=False)
            event.accept()
            return

        if self._dragging and self._dragging.startswith("app:"):
            key = self._dragging.split(":", 1)[1]
            for row in self._hit_app_rows:
                if row["key"] == key:
                    value = panel_style.slider_value_at(row["track_rect"], pos.x())
                    self._request_session_level(key, value, force=False)
                    break
            event.accept()
            return

        # Hover durumları
        hover_close = self._btn_close_rect.contains(pos)
        hover_footer = self._footer_btn_rect.contains(pos)
        hover_master_mute = self._hit_master_mute.contains(pos)
        hover_master_slider = self._hit_master_slider.contains(pos)

        hover_session_mute: Optional[str] = None
        hover_session_slider: Optional[str] = None
        hover_session_row: Optional[str] = None
        for row in self._hit_app_rows:
            if row["mute_rect"].contains(pos):
                hover_session_mute = row["key"]
            if row["slider_rect"].contains(pos):
                hover_session_slider = row["key"]
            if row["row_rect"].contains(pos):
                hover_session_row = row["key"]

        needs_update = (
            hover_close != self._hover_close
            or hover_footer != self._hover_footer
            or hover_master_mute != self._hover_master_mute
            or hover_master_slider != self._hover_master_slider
            or hover_session_mute != self._hover_session_mute
            or hover_session_slider != self._hover_session_slider
            or hover_session_row != self._hover_session_row
        )

        self._hover_close = hover_close
        self._hover_footer = hover_footer
        self._hover_master_mute = hover_master_mute
        self._hover_master_slider = hover_master_slider
        self._hover_session_mute = hover_session_mute
        self._hover_session_slider = hover_session_slider
        self._hover_session_row = hover_session_row

        # Cursor shaping
        if any((hover_close, hover_footer, hover_master_mute, hover_master_slider,
                hover_session_mute is not None, hover_session_slider is not None)):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

        if needs_update:
            self.update()

        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_close = False
        self._hover_footer = False
        self._hover_master_mute = False
        self._hover_master_slider = False
        self._hover_session_mute = None
        self._hover_session_slider = None
        self._hover_session_row = None
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._dragging == "master":
                self._request_master_volume(self._level if self._level is not None else 0.0, force=True)
                self._dragging = None
                event.accept()
                return

            if self._dragging and self._dragging.startswith("app:"):
                key = self._dragging.split(":", 1)[1]
                cur_lvl = 50.0
                for s in self._sessions:
                    if str(s.get("key", "")) == key:
                        cur_lvl = float(s.get("level") if s.get("level") is not None else 50.0)
                        break
                self._request_session_level(key, cur_lvl, force=True)
                self._dragging = None
                event.accept()
                return

        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        pos = event.position()
        delta = event.angleDelta().y()
        diff = WHEEL_STEP if delta > 0 else -WHEEL_STEP

        # Ana kaydırıcı tekerleği
        if self._hit_master_slider.contains(pos):
            if self._level is not None:
                new_lvl = max(0.0, min(100.0, self._level + diff))
                self._request_master_volume(new_lvl, force=False)
            event.accept()
            return

        # Uygulama kaydırıcı tekerleği (sıkı isabet; boşluktan liste kaydırılır)
        for row in self._hit_app_rows:
            if row["slider_rect"].contains(pos):
                key = row["key"]
                base = row["level"] if row["level"] is not None else None
                if base is not None:
                    new_lvl = max(0.0, min(100.0, float(base) + diff))
                    self._request_session_level(key, new_lvl, force=False)
                event.accept()
                return

        # 6 satırdan fazla ise liste kaydır
        if len(self._sessions) > MAX_VISIBLE_ROWS and self._max_scroll_y > 0.0:
            step = 35.0 if delta < 0 else -35.0
            self._scroll_y = max(0.0, min(self._max_scroll_y, self._scroll_y + step))
            self.update()
            event.accept()
            return

        super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        self._poll_timer.stop()
        self._master_coalescer.stop()
        self._app_coalescer.stop()
        self._dragging = None
        self._hover_session_row = None
        super().hideEvent(event)


# Alias for backward compatibility / explicit naming
VolumeMixerPopover = VolumePopover
