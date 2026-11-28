"""Şerit pil paneli (panel_style v2): 'Pil ve bağlantılar'.

Pil durumu kartı + Wi-Fi / Bluetooth anahtarları. Panel yalnızca veri gösterir ve sinyal yayar;
gerçek radyo/ayar işlemleri ve ağır okumalar (power_net, psutil) panelin dışında, dock'un arka plan
işçisinde yapılır. Veri yoksa '—' gösterilir, hiçbir değer uydurulmaz.
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

_dir = str(Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import panel_style as ps  # noqa: E402
import panel_language as pl  # noqa: E402
from action_menu import ActionMenu  # noqa: E402
from battery_cards import draw_charging_shimmer  # noqa: E402

try:
    import winapi  # noqa: E402
except Exception:  # pragma: no cover
    winapi = None

try:
    from brightness_popover import draw_sun_icon as _draw_sun_icon  # noqa: E402
except Exception:  # pragma: no cover
    _draw_sun_icon = None

try:
    from volume_panel import draw_speaker_icon as _draw_speaker_icon  # noqa: E402
except Exception:  # pragma: no cover
    _draw_speaker_icon = None

TOP_LOAD_MIN_W = 35.0
LOW_PCT = 20
WARN_PCT = 35
WHEEL_STEP = 2.0

BATTERY_BASE_H = 70.0
AV_SURFACE_H = 112.0
AV_ROWS_TOP = 4.0
AV_ROW_H = 36.0
AV_ROW_GAP = 16.0
AV_CHEV_SZ = 20.0

CONNECTIONS_BASE_H = 104.0
CONNECTIONS_FIRST_DEVICE_H = 44.0
POWER_SURFACE_H = 84.0
TOGGLE_H = 78.0
TOGGLE_GAP = 10.0

BT_ROW_H = 20.0
BT_ROW_GAP = 6.0
BT_BAR_W = 54.0
BT_BAR_H = 6.0
BT_PCT_W = 38.0

SHARED_GREEN = QColor(ps.OK)
SHARED_BLUE = QColor(ps.ACCENT)
SHARED_AMBER = QColor(ps.BRIGHT_FILL)

POWER_PLAN_LABELS = {
    "Balanced": "Dengeli",
    "Power saver": "Tasarruf",
    "High performance": "Yüksek performans",
    "Gaming": "Oyun",
    "Office": "Ofis",
}


def _clamp_level(value: Any) -> Optional[float]:
    """0-100 arası float; geçersiz/None ise None (uydurma yok)."""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return max(0.0, min(100.0, f))


def _is_laptop(mon: Dict[str, Any]) -> bool:
    name = str(mon.get("name", "")).lower()
    return str(mon.get("kind", "")) == "wmi" or "dizüstü" in name or "laptop" in name


def level_color(percent: Optional[float], charging: bool, plugged: bool = False) -> QColor:
    """Pil renk kuralı (v24, bant ile aynı): prizde/şarjda OK yeşili, <=20 DANGER, 21-35 WARN, aksi halde beyaz."""
    if charging or plugged:
        return ps.OK
    if percent is None:
        return ps.TEXT_MUTED
    if percent <= LOW_PCT:
        return ps.DANGER
    if percent <= WARN_PCT:
        return ps.WARN
    return ps.TEXT_BODY


def fmt_remaining(secs: Optional[float]) -> Optional[str]:
    """'~22 dk kaldı' / '~1 sa 5 dk kaldı'; bilinmiyorsa None."""
    if secs is None:
        return None
    try:
        m = int(round(float(secs) / 60.0))
    except (TypeError, ValueError):
        return None
    if m < 0:
        return None
    m = max(1, m)
    if m >= 60:
        h, mm = divmod(m, 60)
        return f"~{h} sa {mm} dk kaldı" if mm else f"~{h} sa kaldı"
    return f"~{m} dk kaldı"


def fmt_mwh(v: Any) -> str:
    try:
        return f"{int(v):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "—"


def fmt_watt(w: Any) -> Optional[str]:
    try:
        return f"~{int(round(abs(float(w))))} W"
    except (TypeError, ValueError):
        return None


def battery_state(b: Dict[str, Any]) -> str:
    """'charging' | 'full' | 'battery' | 'unknown'."""
    if not b or not b.get("present"):
        return "unknown"
    if b.get("charging"):
        return "charging"
    pct = b.get("percent")
    if b.get("plugged"):
        return "full" if (pct is not None and pct >= 95) else "plugged"
    return "battery"


def on_ac_full(b: Dict[str, Any]) -> bool:
    """Prizde, şarj olmuyor ve dolu (>=95): makine prizden çalışıyor, pil boşta (v24 bant göstergesi)."""
    return battery_state(b) == "full"


def health_parts(b: Dict[str, Any]) -> Optional[tuple]:
    """Pil sağlığı satırı: (etiket, değer, sağ metin, değer rengi) ya da veri yoksa None.

    Kaynak: Windows WMI tam dolum / tasarım kapasitesi (power_net). Uyarı rengi yalnız gerçekten zayıfta:
    <%50 kırmızı, <%70 turuncu, aksi halde normal yazı (v24: %79 için turuncu fazla alarmlıydı).
    """
    full, design = b.get("full_mwh"), b.get("design_mwh")
    if full is None or design is None:
        return None
    cap = b.get("capacity_pct")
    try:
        right = f"{float(full) / 1000:.1f} / {float(design) / 1000:.1f} Wh".replace(".", ",")
    except (TypeError, ValueError):
        return None
    if cap is None:
        return "Pil sağlığı ", "—", right, ps.TEXT_MUTED
    col = ps.DANGER if cap < 50 else (ps.WARN if cap < 70 else ps.TEXT_BODY)
    return "Pil sağlığı ", f"%{int(round(cap))}", right, col


def state_label(b: Dict[str, Any]) -> str:
    st = battery_state(b)
    return {
        "charging": "Şarj oluyor",
        "full": "Prizden çalışıyor",
        "plugged": "Prizde",
        "battery": "Pilde",
    }.get(st, "—")


def chip_text(b: Dict[str, Any]) -> Optional[str]:
    st = battery_state(b)
    pct = b.get("percent") if b else None
    if st == "charging":
        return "Şarj oluyor"
    if st == "battery":
        if pct is not None and pct <= LOW_PCT:
            return "Düşük pil"
        w = fmt_watt(b.get("rate_w"))
        return f"Pilde · {w}" if w else "Pilde"
    if st in ("full", "plugged"):
        return "Prizde"
    return None


def pill_tooltip(b: Dict[str, Any]) -> Optional[str]:
    """Kapsül ipucu; yalnızca gerçek değerler."""
    if not b or not b.get("present") or b.get("percent") is None:
        return None
    pct = f"%{int(round(b['percent']))}"
    st = battery_state(b)
    if st == "charging":
        return f"{pct} · Şarj oluyor"
    if st == "full":
        return f"{pct} · Prizden çalışıyor"
    if st == "plugged":
        return f"{pct} · Prizde"
    rem = fmt_remaining(b.get("secs_left"))
    return f"{pct} · Pilde · {rem}" if rem else f"{pct} · Pilde"


def _icon_wifi(p: QPainter, r: QRectF) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor(255, 255, 255, 220), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    cx, by = r.center().x(), r.center().y() + 5.0
    for rad in (3.5, 7.0, 10.5):
        arc = QRectF(cx - rad, by - rad, rad * 2, rad * 2)
        p.drawArc(arc, 45 * 16, 90 * 16)
    p.setBrush(QColor(255, 255, 255, 220))
    p.drawEllipse(QPointF(cx, by), 1.2, 1.2)
    p.restore()


def _icon_bt(p: QPainter, r: QRectF) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor(255, 255, 255, 220), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    cx, cy = r.center().x(), r.center().y()
    path = QPainterPath()
    path.moveTo(cx - 4.0, cy - 3.5)
    path.lineTo(cx + 4.0, cy + 3.5)
    path.lineTo(cx, cy + 7.0)
    path.lineTo(cx, cy - 7.0)
    path.lineTo(cx + 4.0, cy - 3.5)
    path.lineTo(cx - 4.0, cy + 3.5)
    p.drawPath(path)
    p.restore()


class BatteryPanel(QWidget):
    """Pil ve bağlantılar paneli, ortak panel dilinde 436 px geniş."""

    WIDTH = int(pl.WIDTH)

    toggle_requested = Signal(str, bool)   # 'wifi' | 'bluetooth', istenen durum
    settings_requested = Signal(str)       # 'wifi' | 'bluetooth' | 'power'
    volume_requested = Signal(float)       # 0-100 (basış, sürükleme, tekerlek)
    mute_requested = Signal(bool)          # istenen yeni sessiz durumu
    brightness_requested = Signal(str, int)  # monitör id, 0-100
    open_volume_mixer = Signal()
    open_brightness = Signal()
    power_plan_requested = Signal(str)     # guid

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        ps.ensure_panel_shadow(self, level="flyout", radius=ps.R_PANEL)

        self._bat: Dict[str, Any] = {}
        self._wifi: Dict[str, Any] = {}
        self._bt: Dict[str, Any] = {}
        self._bt_devices: List[Dict[str, Any]] = []
        self._power_plans: List[Dict[str, Any]] = []
        self._top: List[Dict[str, Any]] = []
        self._busy: Dict[str, Optional[str]] = {"wifi": None, "bluetooth": None}  # None | 'on' | 'off' (istenen)
        self._supported: Dict[str, bool] = {"wifi": True, "bluetooth": True}
        self._stamp: str = "—"

        self._volume: Optional[float] = None
        self._muted: bool = False
        self._volume_device: Optional[str] = None
        self._monitors: List[Dict[str, Any]] = []
        self._drag: Optional[str] = None          # 'vol' | 'bright'
        self._drag_monitor_id: Optional[str] = None
        self._av: Dict[str, Dict[str, Any]] = {}  # çizimde doldurulan satır isabet alanları

        self._anchor_global: Optional[QRectF] = None
        self._last_close_time: float = 0.0
        self._hover: Optional[str] = None
        self._rects: Dict[str, QRectF] = {}
        self._surface_rects: Dict[str, QRectF] = {}
        self._power_menu: Optional[ActionMenu] = None
        self._power_menu_guids: Dict[str, Dict[str, Any]] = {}
        self._anchor_timer = QTimer(self)
        self._anchor_timer.setSingleShot(True)
        self._anchor_timer.timeout.connect(self._on_anchor_timeout)
        self._shimmer_timer = QTimer(self)
        self._shimmer_timer.setInterval(40)
        self._shimmer_timer.timeout.connect(self._on_shimmer_tick)
        self.resize(self.WIDTH, self.compute_height())

    def _on_shimmer_tick(self) -> None:
        if self.isVisible():
            self.update()

    def _check_shimmer_timer(self) -> None:
        is_charging = bool(self._bat.get("charging") or self._bat.get("is_charging"))
        if self.isVisible() and is_charging:
            if not self._shimmer_timer.isActive():
                self._shimmer_timer.start()
        else:
            if self._shimmer_timer.isActive():
                self._shimmer_timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._check_shimmer_timer()

    # ------------------------------------------------------------------ veri
    def set_battery(self, info: Optional[Dict[str, Any]]) -> None:
        self._bat = dict(info) if isinstance(info, dict) else {}
        self._stamp = time.strftime("%H:%M")
        self._check_shimmer_timer()
        self._relayout()

    def set_wifi(self, info: Optional[Dict[str, Any]]) -> None:
        self._wifi = dict(info) if isinstance(info, dict) else {}
        self._busy["wifi"] = None
        self.update()

    def set_bluetooth(self, info: Optional[Dict[str, Any]]) -> None:
        self._bt = dict(info) if isinstance(info, dict) else {}
        self._busy["bluetooth"] = None
        self._relayout()

    def set_bt_devices(self, devices: Any) -> None:
        raw = devices if isinstance(devices, list) else []
        out: List[Dict[str, Any]] = []
        f = ps.font(12.0, QFont.Weight.Medium)
        fm = QFontMetricsF(f)
        max_name_w = 180.0
        for d in raw:
            if not isinstance(d, dict):
                continue
            raw_name = d.get("name")
            name_str = str(raw_name) if raw_name is not None and not (isinstance(raw_name, float) and math.isnan(raw_name)) else ""
            name_str = name_str.strip() or "—"
            elided_name = fm.elidedText(name_str, Qt.TextElideMode.ElideRight, max_name_w)

            bat = d.get("battery")
            bat_val: Optional[int] = None
            if bat is not None:
                try:
                    fval = float(bat)
                    if not math.isnan(fval) and not math.isinf(fval):
                        bat_val = max(0, min(100, int(round(fval))))
                except (TypeError, ValueError):
                    bat_val = None

            connected = bool(d.get("connected", True))
            kind = str(d.get("kind") or "")
            out.append({
                "name": elided_name,
                "battery": bat_val,
                "connected": connected,
                "kind": kind,
            })
        self._bt_devices = out[:4]
        self._relayout()

    def set_power_plans(self, plans: Any) -> None:
        raw = plans if isinstance(plans, list) else []
        out: List[Dict[str, Any]] = []
        f = ps.font(12.0, QFont.Weight.Medium)
        fm = QFontMetricsF(f)
        for p in raw:
            if not isinstance(p, dict):
                continue
            guid = str(p.get("guid") or "").strip()
            raw_name = p.get("name")
            name_str = str(raw_name) if raw_name is not None and not (isinstance(raw_name, float) and math.isnan(raw_name)) else ""
            name_str = name_str.strip() or "—"
            elided_name = fm.elidedText(name_str, Qt.TextElideMode.ElideRight, 120.0)
            active = bool(p.get("active", False))
            out.append({
                "guid": guid,
                "name": elided_name,
                "active": active,
            })
        self._power_plans = out
        self._relayout()

    def set_top_load(self, procs: Optional[List[Dict[str, Any]]]) -> None:
        self._top = [dict(x) for x in (procs or []) if isinstance(x, dict)][:2]
        self._relayout()

    def set_supported(self, wifi: bool, bluetooth: bool) -> None:
        self._supported = {"wifi": bool(wifi), "bluetooth": bool(bluetooth)}
        self.update()

    def set_busy(self, kind: str, target_on: Optional[bool]) -> None:
        if kind in self._busy:
            self._busy[kind] = None if target_on is None else ("on" if target_on else "off")
            self.update()

    def is_busy(self, kind: str) -> bool:
        return self._busy.get(kind) is not None

    # ------------------------------------------------------- ses / parlaklık
    def set_volume(self, level: Optional[float], muted: bool = False, device: Optional[str] = None) -> None:
        """Ana ses düzeyi; sürükleme sırasında gelen güncelleme tutacı geri zıplatmasın."""
        self._muted = bool(muted)
        self._volume_device = str(device) if device is not None else None
        if self._drag != "vol":
            self._volume = _clamp_level(level)
        self.update()

    def set_brightness(self, monitors: List[Dict[str, Any]]) -> None:
        """brightness_popover sözlük biçimi: id, name, level, ok (kind isteğe bağlı)."""
        raw = monitors if isinstance(monitors, list) else []
        old_levels = {m.get("id"): m.get("level") for m in self._monitors}
        out: List[Dict[str, Any]] = []
        for i, m in enumerate(raw):
            if not isinstance(m, dict):
                continue
            lvl = _clamp_level(m.get("level"))
            mid = str(m.get("id") or f"mon_{i}")
            name = str(m.get("name") or ("Dizüstü" if _is_laptop(m) else f"Ekran {i + 1}"))
            ok = bool(m.get("ok", lvl is not None)) and lvl is not None
            out.append({
                "id": mid,
                "name": name,
                "kind": str(m.get("kind") or ""),
                "level": lvl,
                "ok": ok,
            })
        if self._drag == "bright" and self._drag_monitor_id is not None:
            for m in out:
                if m["id"] == self._drag_monitor_id and self._drag_monitor_id in old_levels:
                    m["level"] = old_levels[self._drag_monitor_id]
        self._monitors = out
        self.update()

    def _bright_monitor(self) -> Optional[Dict[str, Any]]:
        """Önce dizüstü ekranı, yoksa ilk denetlenebilir monitör."""
        for m in self._monitors:
            if _is_laptop(m) and m.get("ok") and m.get("level") is not None:
                return m
        for m in self._monitors:
            if m.get("ok") and m.get("level") is not None:
                return m
        return None

    def _relayout(self) -> None:
        h = self.compute_height()
        if h != self.height():
            self.resize(self.WIDTH, h)
        self.update()

    # ------------------------------------------------------------ türetilmiş
    def show_top_load(self) -> bool:
        b = self._bat
        try:
            rate = float(b.get("rate_w")) if b.get("rate_w") is not None else None
        except (TypeError, ValueError):
            rate = None
        return bool(b.get("present") and battery_state(b) == "battery" and rate is not None
                    and abs(rate) >= TOP_LOAD_MIN_W and self._top)

    def _toggle_state(self, kind: str) -> str:
        if self._busy.get(kind):
            return "busy"
        info = self._wifi if kind == "wifi" else self._bt
        if not self._supported.get(kind, True) or not info or not info.get("available", False):
            return "unavailable"
        return "on" if info.get("on") else "off"

    def _toggle_texts(self, kind: str) -> tuple[str, str]:
        st = self._toggle_state(kind)
        if kind == "wifi":
            title = "Wi-Fi"
            if st == "busy":
                return title, "Açılıyor…" if self._busy["wifi"] == "on" else "Kapatılıyor…"
            if st == "unavailable":
                return title, "Kullanılamıyor"
            if st == "off":
                return title, "Kapalı"
            if self._wifi.get("connected"):
                sig = self._wifi.get("signal")
                ssid = self._wifi.get("ssid") or title
                return str(ssid), (f"Sinyal %{int(round(sig))}" if sig is not None else "Bağlı")
            return title, "Bağlı değil"
        title = "Bluetooth"
        if st == "busy":
            return title, "Açılıyor…" if self._busy["bluetooth"] == "on" else "Kapatılıyor…"
        if st == "unavailable":
            return title, "Kullanılamıyor"
        return title, "Açık" if st == "on" else "Kapalı"

    # -------------------------------------------------------------- yerleşim
    def _bat_card_height(self) -> float:
        return BATTERY_BASE_H if bool(self._bat.get("present")) else 0.0

    def _wireless_card_height(self) -> float:
        if not self._should_draw_bt_devices():
            return CONNECTIONS_BASE_H
        n = len(self._bt_devices)
        return CONNECTIONS_BASE_H + CONNECTIONS_FIRST_DEVICE_H + max(0, n - 1) * (BT_ROW_H + BT_ROW_GAP)

    def _av_card_height(self) -> float:
        return AV_SURFACE_H

    def _should_draw_bt_devices(self) -> bool:
        return bool(self._bt_devices)

    def _should_draw_power_plans(self) -> bool:
        return bool(self._power_plans)

    def _bt_devices_card_height(self) -> float:
        if not self._bt_devices:
            return 0.0
        n = len(self._bt_devices)
        return CONNECTIONS_FIRST_DEVICE_H + max(0, n - 1) * (BT_ROW_H + BT_ROW_GAP)

    def _power_plans_card_height(self) -> float:
        return POWER_SURFACE_H if self._should_draw_power_plans() else 0.0

    def compute_height(self) -> int:
        h = pl.PAD + pl.HEADER_H + pl.GAP + TOGGLE_H
        h += pl.GAP + self._av_card_height()
        if self._bat_card_height() > 0.0:
            h += pl.GAP + self._bat_card_height()
        h += pl.GAP + pl.FOOTER_H + pl.PAD * 0.5
        # Include the outer shell's final antialiased stroke in the integer widget bounds.
        return int(math.ceil(h + 1.0))

    # ------------------------------------------------------------- genel API
    def is_open(self) -> bool:
        return self.isVisible() and not getattr(self, "_closing", False)

    def recently_closed(self, threshold_ms: float = 250.0) -> bool:
        if self._last_close_time <= 0.0:
            return False
        return (time.monotonic() - self._last_close_time) * 1000.0 <= threshold_ms

    def show_for(self, anchor_global: Optional[QRectF], *args: Any, switch_from_x: Optional[int] = None, **kw: Any) -> None:
        self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
        self._closing = False
        self.resize(self.WIDTH, self.compute_height())
        tx, ty, dpr = 100, 100, 1.0
        if self._anchor_global is not None:
            tx = int(self._anchor_global.center().x() - self.width() / 2.0)
            ty = int(self._anchor_global.top() - self.height() - ps.ANCHOR_GAP)
            scr = QGuiApplication.screenAt(self._anchor_global.center().toPoint()) or QGuiApplication.primaryScreen()
            if scr is not None:
                g = scr.availableGeometry()
                dpr = scr.devicePixelRatio()
                m = 8
                tx = max(g.left() + m, min(g.right() - self.width() - m, tx))
                if ty < g.top() + m:
                    ty = int(self._anchor_global.bottom() + ps.ANCHOR_GAP)
                if ty + self.height() > g.bottom() - m:
                    ty = max(g.top() + m, g.bottom() - self.height() - m)
            # Üst şeritten (ekranın üst yarısı) açılış: anchor'ın ALTINDA (panel_style yön sözleşmesi).
            below = ps.upper_anchor_pos(self._anchor_global, self.width(), self.height())
            if below is not None:
                tx, ty = below.x(), below.y()
        winid = int(self.winId())
        if winapi is not None and hasattr(winapi, "set_round_region"):
            try:
                winapi.set_round_region(winid, self.width(), self.height(), int(ps.R_PANEL), dpr)
            except Exception:
                pass
        ps.animate_in(self, QPoint(tx, ty), switch_from_x=switch_from_x)
        self.activateWindow()
        self.setFocus()

    def hide_animated(self) -> None:
        if not self.isVisible() or getattr(self, "_closing", False):
            return
        self._closing = True
        self._last_close_time = time.monotonic()

        def _done() -> None:
            self._closing = False

        ps.animate_out(self, on_done=_done)

    def hide_instant(self) -> None:
        if self.isVisible():
            self._last_close_time = time.monotonic()
        self._closing = False
        ps.animate_out(self, instant=True)

    def panel_x(self) -> int:
        return int(self.x())

    # ---------------------------------------------------------------- olaylar
    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.ActivationChange:
            if not self.isActiveWindow() and self.isVisible() and not getattr(self, "_closing", False):
                if self._anchor_global is not None and self._anchor_global.contains(QPointF(QCursor.pos())):
                    # Kapsül kendi tıklamasında kapatacak; sekmeyi yeniden açmasın
                    self._last_close_time = time.monotonic()
                    self._anchor_timer.start(300)
                else:
                    self.hide_animated()
        super().changeEvent(event)

    def _on_anchor_timeout(self) -> None:
        if self.isVisible() and not self.isActiveWindow() and not getattr(self, "_closing", False):
            self.hide_animated()

    def hideEvent(self, event) -> None:
        self._closing = False
        self._last_close_time = time.monotonic()
        if hasattr(self, "_shimmer_timer"):
            self._shimmer_timer.stop()
        super().hideEvent(event)

    def _hit(self, pos: QPointF) -> Optional[str]:
        for key in ("close", "vol_icon", "vol_chev", "bright_chev",
                    "vol_slider", "bright_slider",
                    "wifi_chev", "wifi_main", "bt_chev", "bt_main",
                    "power_main", "footer_btn"):
            r = self._rects.get(key)
            if r is not None and r.contains(pos):
                return key
        for key, r in self._rects.items():
            if key.startswith("plan_") and r is not None and r.contains(pos):
                return key
        return None

    def _av_row(self, key: str) -> Optional[Dict[str, Any]]:
        row = self._av.get(key)
        return row if isinstance(row, dict) else None

    def _update_volume_at(self, x: float) -> None:
        row = self._av_row("vol")
        if row is None or not row.get("draggable"):
            return
        lvl = float(ps.slider_value_at(row["track"], x))
        self._volume = lvl
        self.volume_requested.emit(lvl)
        self.update()

    def _update_brightness_at(self, x: float) -> None:
        row = self._av_row("bright")
        if row is None or not row.get("draggable"):
            return
        mon = row.get("monitor")
        if not isinstance(mon, dict):
            return
        lvl = int(ps.slider_value_at(row["track"], x))
        mon["level"] = float(lvl)
        self.brightness_requested.emit(str(mon.get("id")), lvl)
        self.update()

    def _press_av(self, pos: QPointF) -> bool:
        """Ses/parlaklık satırı: simge, '›' ve kaydırıcı basışı."""
        vol = self._av_row("vol")
        if vol is not None:
            if vol["icon_rect"].contains(pos):
                self.mute_requested.emit(not self._muted)
                return True
            if vol["chev_rect"].contains(pos):
                self.activate("vol_chev")
                return True
            if vol.get("draggable") and vol["hit_rect"].contains(pos):
                self._drag = "vol"
                self._update_volume_at(pos.x())
                return True
        bright = self._av_row("bright")
        if bright is not None:
            if bright["chev_rect"].contains(pos):
                self.activate("bright_chev")
                return True
            if bright.get("draggable") and bright["hit_rect"].contains(pos):
                mon = bright.get("monitor")
                self._drag = "bright"
                self._drag_monitor_id = str(mon.get("id")) if isinstance(mon, dict) else None
                self._update_brightness_at(pos.x())
                return True
        return False

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._drag == "vol":
            self._update_volume_at(pos.x())
            event.accept()
            return
        if self._drag == "bright":
            self._update_brightness_at(pos.x())
            event.accept()
            return
        h = self._hit(pos)
        if h != self._hover:
            self._hover = h
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._press_av(pos):
                event.accept()
                return
            self.activate(self._hit(pos))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag is not None:
            # Basış ve her sürükleme adımı değeri zaten yayar. Bırakmada
            # aynı değeri ikinci kez yaymak tek tıklamayı çift isteğe çevirir.
            self._drag = None
            self._drag_monitor_id = None
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        pos = event.position()
        delta = WHEEL_STEP if event.angleDelta().y() > 0 else -WHEEL_STEP
        vol = self._av_row("vol")
        if vol is not None and vol["row_rect"].contains(pos) and vol.get("draggable"):
            cur = self._volume if self._volume is not None else 0.0
            new_lvl = max(0.0, min(100.0, float(cur) + delta))
            self._volume = new_lvl
            self.volume_requested.emit(new_lvl)
            self.update()
            event.accept()
            return
        bright = self._av_row("bright")
        if bright is not None and bright["row_rect"].contains(pos) and bright.get("draggable"):
            mon = bright.get("monitor")
            if isinstance(mon, dict) and mon.get("level") is not None:
                new_lvl = int(max(0.0, min(100.0, float(mon["level"]) + delta)))
                mon["level"] = float(new_lvl)
                self.brightness_requested.emit(str(mon.get("id")), new_lvl)
                self.update()
            event.accept()
            return
        super().wheelEvent(event)

    def activate(self, key: Optional[str]) -> None:
        """Tıklama davranışı (testlerde doğrudan çağrılabilir)."""
        if key == "close":
            self.hide_animated()
        elif key == "vol_icon":
            self.mute_requested.emit(not self._muted)
        elif key == "vol_chev":
            self.hide_animated()
            self.open_volume_mixer.emit()
        elif key == "bright_chev":
            self.hide_animated()
            self.open_brightness.emit()
        elif key in ("wifi_main", "bt_main"):
            kind = "wifi" if key == "wifi_main" else "bluetooth"
            st = self._toggle_state(kind)
            if st in ("busy", "unavailable"):
                return
            target = st != "on"
            self.set_busy(kind, target)
            self.toggle_requested.emit(kind, target)
        elif key in ("wifi_chev", "bt_chev"):
            kind = "wifi" if key == "wifi_chev" else "bluetooth"
            self.hide_animated()
            self.settings_requested.emit(kind)
        elif key == "power_main":
            if self._power_plans:
                self._open_power_menu(self._rects.get("power_tile"))
            else:
                self.hide_animated()
                self.settings_requested.emit("power")
        elif key == "footer_btn":
            self.hide_animated()
            self.settings_requested.emit("power")
        elif key and key.startswith("plan_"):
            try:
                idx = int(key.split("_")[1])
                if 0 <= idx < len(self._power_plans):
                    plan = self._power_plans[idx]
                    if not plan.get("active") and not plan.get("busy"):
                        guid = plan.get("guid")
                        if guid:
                            self.power_plan_requested.emit(str(guid))
            except (ValueError, IndexError):
                pass

    def _open_power_menu(self, anchor: Optional[QRectF]) -> None:
        plans = [plan for plan in self._power_plans if plan.get("guid")]
        if not plans:
            self.hide_animated()
            self.settings_requested.emit("power")
            return
        menu = self._power_menu
        if menu is None:
            menu = ActionMenu()
            self._power_menu = menu
            menu.action_chosen.connect(self._on_power_menu_chosen)
        menu.set_header("Güç modu", "Güç planı seçin", glyph="bolt")
        self._power_menu_guids = {}
        actions = []
        for index, plan in enumerate(plans):
            action_id = f"power_plan_{index}"
            self._power_menu_guids[action_id] = plan
            actions.append({
                "id": action_id,
                "text": self._power_plan_label(plan),
                "icon": "bolt",
                "group": "power_plan",
                "checked": bool(plan.get("active")),
            })
        menu.set_actions(actions)
        if anchor is None:
            return
        top_left = self.mapToGlobal(anchor.topLeft().toPoint())
        bottom_right = self.mapToGlobal(anchor.bottomRight().toPoint())
        menu.show_at(QRectF(top_left, bottom_right))

    def _on_power_menu_chosen(self, action_id: str) -> None:
        plan = self._power_menu_guids.get(str(action_id))
        if not isinstance(plan, dict) or plan.get("active"):
            return
        guid = str(plan.get("guid") or "")
        if guid:
            self.power_plan_requested.emit(guid)

    # ----------------------------------------------------------------- çizim
    def render_to_image(self, dpr: float = 2.0) -> QImage:
        img = QImage(max(1, int(math.ceil(self.width() * dpr))),
                     max(1, int(math.ceil(self.height() * dpr))),
                     QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._paint(p)
        p.end()
        return img

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        ps.draw_panel_shell(p, QRectF(0, 0, w, h))
        self._rects = {}
        self._surface_rects = {}
        self._av = {}
        x0 = pl.PAD
        cw = w - 2.0 * pl.PAD
        y = pl.PAD

        header = pl.draw_header(
            p,
            QRectF(x0, y, cw, pl.HEADER_H),
            "Pil ve bağlantılar",
            self._draw_header_icon,
            close_hover=(self._hover == "close"),
        )
        close_rect = header.get("close")
        if close_rect is not None:
            self._rects["close"] = QRectF(close_rect)
        y += pl.HEADER_H + pl.GAP

        tiles_rect = QRectF(x0, y, cw, TOGGLE_H)
        self._surface_rects["tiles"] = QRectF(tiles_rect)
        self._paint_quick_tiles(p, tiles_rect)
        y += tiles_rect.height() + pl.GAP

        av_rect = QRectF(x0, y, cw, self._av_card_height())
        self._surface_rects["av"] = QRectF(av_rect)
        av_inner = pl.draw_surface(p, av_rect)
        self._paint_av(p, av_inner)
        y += av_rect.height() + pl.GAP

        if self._bat_card_height() > 0.0:
            battery_rect = QRectF(x0, y, cw, BATTERY_BASE_H)
            self._surface_rects["battery"] = QRectF(battery_rect)
            battery_inner = pl.draw_surface(p, battery_rect)
            self._paint_battery(p, battery_inner)
            y += battery_rect.height() + pl.GAP

        footer_rect = QRectF(x0, y, cw, pl.FOOTER_H)
        self._rects["footer_btn"] = self._paint_footer(p, footer_rect)
        self._painted_content_bottom = footer_rect.bottom() + pl.PAD * 0.5 + 1.0

    def _paint_av(self, p: QPainter, r: QRectF) -> None:
        """Ortak dilde ses ve parlaklık satırları; ses her zaman önce gelir."""
        self._av = {}
        ry = r.top() + AV_ROWS_TOP
        volume_label = (self._volume_device or "Hoparlör").strip() or "Hoparlör"
        vol_muted = self._muted and self._volume is not None
        self._paint_av_row(
            p, "vol", volume_label, r, ry,
            value=self._volume,
            fill=SHARED_BLUE,
            icon=(lambda pp, rr: _draw_speaker_icon(
                pp, rr, pl.COLOR_MUTED if vol_muted else SHARED_BLUE,
                muted=self._muted, level=self._volume
            )) if _draw_speaker_icon is not None else None,
            muted=vol_muted,
            draggable=self._volume is not None,
            monitor=None,
            disabled_text=None,
        )

        ry += AV_ROW_H + AV_ROW_GAP
        mon = self._bright_monitor()
        brightness_label = str(mon.get("name") or "Parlaklık") if mon is not None else "Parlaklık"
        self._paint_av_row(
            p, "bright", brightness_label, r, ry,
            value=mon.get("level") if mon is not None else None,
            fill=SHARED_AMBER,
            icon=(lambda pp, rr: _draw_sun_icon(pp, rr, SHARED_AMBER if mon is not None else pl.COLOR_MUTED))
            if _draw_sun_icon is not None else None,
            muted=False,
            draggable=mon is not None,
            monitor=mon,
            disabled_text=None if mon is not None else "Desteklenmiyor",
        )
    def _paint_av_row(self, p: QPainter, key: str, label: str, card: QRectF, y: float,
                      value: Optional[float], fill: QColor, icon: Any, muted: bool,
                      draggable: bool, monitor: Optional[Dict[str, Any]],
                      disabled_text: Optional[str]) -> None:
        row = QRectF(card.left(), y, card.width(), AV_ROW_H)
        chev = QRectF(row.right() - AV_CHEV_SZ, row.top() - 1.0, AV_CHEV_SZ, 20.0)
        icon_rect = QRectF(row.left(), row.top() + 1.0, 16.0, 16.0)
        label_rect = QRectF(icon_rect.right() + 8.0, row.top(),
                            max(20.0, row.width() - 118.0), 18.0)
        value_rect = QRectF(row.right() - 108.0, row.top(), 80.0, 18.0)
        track = QRectF(row.left(), row.top() + 26.5, max(20.0, row.width() - 28.0), 6.0)

        p.save()
        if callable(icon):
            icon(p, icon_rect)
        self._draw_text(p, label_rect, label, 12, pl.COLOR_MUTED)
        value_text = disabled_text or (f"%{int(round(value))}" if value is not None else "—")
        self._draw_text(
            p, value_rect, value_text, 13 if disabled_text is None else 11,
            pl.COLOR_TEXT if value is not None and disabled_text is None else pl.COLOR_MUTED,
            bold=disabled_text is None and value is not None,
            align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            tabular=disabled_text is None,
        )

        self._draw_bar(p, track, value, pl.COLOR_TRACE if muted else fill)
        if value is not None:
            level = max(0.0, min(100.0, float(value)))
            hx = track.left() + track.width() * level / 100.0
            p.setPen(QPen(pl.COLOR_SURFACE, 1.5))
            p.setBrush(pl.COLOR_TEXT if not muted else pl.COLOR_MUTED)
            p.drawEllipse(QPointF(hx, track.center().y()), 6.5, 6.5)

        if self._hover == f"{key}_chev":
            pl._rounded(p, chev.adjusted(1.0, 1.0, -1.0, -1.0), pl.COLOR_BUTTON_HOVER, 5.0)
        self._draw_text(
            p, chev, "›", 15, pl.COLOR_TEXT if self._hover == f"{key}_chev" else pl.COLOR_MUTED,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        p.restore()

        self._rects[f"{key}_slider"] = track.adjusted(-3.0, -9.0, 3.0, 9.0)
        self._rects[f"{key}_chev"] = chev
        if key == "vol":
            self._rects["vol_icon"] = icon_rect.adjusted(-3.0, -3.0, 3.0, 3.0)
        self._av[key] = {
            "row_rect": row,
            "track": track,
            "hit_rect": track.adjusted(-3.0, -9.0, 3.0, 9.0),
            "icon_rect": icon_rect.adjusted(-3.0, -3.0, 3.0, 3.0),
            "chev_rect": chev,
            "draggable": bool(draggable),
            "monitor": monitor,
        }

    @staticmethod
    def _draw_text(p: QPainter, rect: QRectF, text: Any, size: int,
                   color: QColor = pl.COLOR_TEXT, *, bold: bool = False,
                   align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   tabular: bool = False) -> None:
        font = pl._font(size, bold=bold, tabular=tabular)
        p.setFont(font)
        p.setPen(color)
        width = max(0.0, rect.width())
        clipped = QFontMetricsF(font).elidedText(str(text), Qt.TextElideMode.ElideRight, width)
        p.drawText(rect, align, clipped)

    @staticmethod
    def _draw_bar(p: QPainter, rect: QRectF, value: Optional[float], color: QColor) -> Optional[QRectF]:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(p, rect, pl.COLOR_TRACK, rect.height() / 2.0)
        level = _clamp_level(value)
        if level is None or level <= 0.0:
            return None
        fill_rect = QRectF(rect.left(), rect.top(), rect.width() * level / 100.0, rect.height())
        pl._rounded(p, fill_rect, color, rect.height() / 2.0)
        return fill_rect

    @staticmethod
    def _paint_disabled_value(p: QPainter, slider_rect: QRectF, track: QRectF, text: str) -> None:
        """draw_slider'ın '—' değerini kart zeminiyle örtüp 'Desteklenmiyor' yazar."""
        label_h = max(14.0, track.top() - slider_rect.top() - 4.0)
        label_rect = QRectF(slider_rect.left(), slider_rect.top(), slider_rect.width(), label_h)
        f = ps.font(12.0, QFont.Weight.Medium)
        fm = QFontMetricsF(f)
        tw = fm.horizontalAdvance(text) + 4.0
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ps.TILE_BG)
        p.drawRect(QRectF(label_rect.right() - tw, label_rect.top(), tw, label_rect.height()))
        p.setFont(f)
        p.setPen(ps.TEXT_LABEL)
        p.drawText(label_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)
        p.restore()

    @staticmethod
    def _draw_header_icon(p: QPainter, r: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(p, r, QColor(48, 209, 88, 40), 8.0)
        c = r.center()
        bolt = QPainterPath()
        bolt.moveTo(c.x() + 1.5, c.y() - 8.0)
        bolt.lineTo(c.x() - 5.0, c.y() + 1.0)
        bolt.lineTo(c.x() - 0.5, c.y() + 1.0)
        bolt.lineTo(c.x() - 1.5, c.y() + 8.0)
        bolt.lineTo(c.x() + 5.0, c.y() - 1.0)
        bolt.lineTo(c.x() + 0.5, c.y() - 1.0)
        bolt.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(SHARED_GREEN)
        p.drawPath(bolt)
        p.restore()

    def _paint_battery(self, p: QPainter, r: QRectF) -> None:
        b = self._bat
        pct = _clamp_level(b.get("percent")) if bool(b.get("present")) else None
        charging = bool(b.get("charging") or b.get("is_charging"))
        plugged = bool(b.get("plugged"))
        is_charging = charging
        col = level_color(pct, charging, plugged)
        p.save()
        p.setClipRect(r)

        state = battery_state(b)
        if state == "battery":
            status = state_label(b)
            remaining = fmt_remaining(b.get("secs_left"))
            if remaining:
                status = f"{status} · {remaining}"
        elif state == "full":
            status = "Prizde · dolu"
        else:
            status = state_label(b)
        hp = health_parts(b)
        health = hp[1] if hp is not None else "—"
        status_line = f"{status} · sağlık {health}" if (hp is not None and health != "—") else status
        self._draw_text(
            p, QRectF(r.left() + 104.0, r.top(), max(0.0, r.width() - 104.0), 24.0),
            status_line, 12, pl.COLOR_MUTED,
            align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        )

        bolt_rect = QRectF(r.left() + 1.0, r.top() + 2.0, 16.0, 20.0)
        self._draw_small_bolt(p, bolt_rect.center(), 0.9, col)
        self._draw_text(
            p, QRectF(r.left() + 22.0, r.top(), 120.0, 24.0),
            f"%{int(round(pct))}" if pct is not None else "—", 16,
            pl.COLOR_TEXT, bold=True, tabular=True,
        )

        bar = QRectF(r.left(), r.top() + 33.0, r.width(), 6.5)
        fill_rect = self._draw_bar(p, bar, pct, col)
        if is_charging:
            draw_charging_shimmer(
                p, fill_rect if fill_rect is not None else bar,
                radius=bar.height() / 2.0, is_charging=True,
            )
        p.restore()

    @staticmethod
    def _draw_small_bolt(p: QPainter, center: QPointF, scale: float, color: QColor) -> None:
        path = QPainterPath()
        path.moveTo(center.x() + 1.5 * scale, center.y() - 8.0 * scale)
        path.lineTo(center.x() - 5.0 * scale, center.y() + scale)
        path.lineTo(center.x() - 0.5 * scale, center.y() + scale)
        path.lineTo(center.x() - 1.5 * scale, center.y() + 8.0 * scale)
        path.lineTo(center.x() + 5.0 * scale, center.y() - scale)
        path.lineTo(center.x() + 0.5 * scale, center.y() - scale)
        path.closeSubpath()
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(path)
        p.restore()

    @staticmethod
    def _battery_status_text(b: Dict[str, Any]) -> str:
        state = battery_state(b)
        if state == "full":
            return "Prizde · dolu"
        label = state_label(b)
        if state == "battery":
            remaining = fmt_remaining(b.get("secs_left"))
            return f"{label} · {remaining}" if remaining else label
        return label

    @staticmethod
    def _battery_detail_text(b: Dict[str, Any]) -> str:
        state = battery_state(b)
        watts = fmt_watt(b.get("rate_w"))
        if state == "full":
            return "Şarj gerekmiyor"
        if state == "charging":
            return f"Şarj · {watts}" if watts else "Güce bağlı"
        if state == "plugged":
            return "Güce bağlı"
        if state == "battery":
            return f"Deşarj · {watts}" if watts else ""
        return "Veri alınamadı"

    def _paint_quick_tiles(self, p: QPainter, row: QRectF) -> None:
        tile_w = (row.width() - 2.0 * TOGGLE_GAP) / 3.0
        tiles = []
        for index, kind in enumerate(("wifi", "bluetooth", "power")):
            tile = QRectF(
                row.left() + index * (tile_w + TOGGLE_GAP),
                row.top(),
                tile_w,
                row.height(),
            )
            tiles.append(tile)
            if kind == "power":
                self._paint_power_tile(p, tile)
            else:
                self._paint_toggle_tile(p, kind, tile)
        self._quick_tile_rects = tiles

    def _paint_connections(self, p: QPainter, inner: QRectF) -> None:
        tile_top = inner.top() + 30.0
        tile_w = (inner.width() - TOGGLE_GAP) / 2.0
        for index, kind in enumerate(("wifi", "bluetooth")):
            tile = QRectF(
                inner.left() + index * (tile_w + TOGGLE_GAP),
                tile_top,
                tile_w,
                TOGGLE_H,
            )
            self._paint_toggle_tile(p, kind, tile)

        if not self._should_draw_bt_devices():
            return
        divider_y = inner.top() + 88.0
        p.save()
        p.setClipRect(inner)
        p.setPen(QPen(pl.COLOR_EDGE, 1.0))
        p.drawLine(QPointF(inner.left(), divider_y), QPointF(inner.right(), divider_y))
        devices_rect = QRectF(
            inner.left(), inner.top() + 98.0, inner.width(),
            max(0.0, inner.bottom() - (inner.top() + 98.0)),
        )
        self._paint_bt_devices(p, devices_rect)
        p.restore()

    def _paint_toggle_tile(self, p: QPainter, kind: str, tile: QRectF) -> None:
        state = self._toggle_state(kind)
        prefix = "wifi" if kind == "wifi" else "bt"
        main = QRectF(tile)
        chevron = QRectF(tile.right() - 25.0, tile.top(), 25.0, 25.0)

        if state == "on":
            bg = QColor("#24476e")
            edge = QColor("#3a6696")
        elif state == "busy":
            bg = QColor("#2D2F35")  # Grafit (24 Kas 2026)
            edge = pl.COLOR_TRACE
        else:
            bg = pl.COLOR_SURFACE
            edge = QColor(pl.COLOR_SURFACE_EDGE)

        p.save()
        p.setClipRect(tile.adjusted(-1.0, -1.0, 1.0, 1.0))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if state == "on":
            tile_grad = QLinearGradient(tile.topLeft(), tile.bottomRight())
            tile_grad.setColorAt(0.0, ps.ACCENT.darker(140))
            tile_grad.setColorAt(1.0, ps.ACCENT.darker(175))
            tile_path = ps.rounded(tile.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_TOGGLE)
            p.setPen(QPen(ps.ACCENT, 1.0))
            p.setBrush(tile_grad)
            p.drawPath(tile_path)
        else:
            pl._rounded(p, tile, bg, ps.R_TOGGLE, edge)
        if self._hover == f"{prefix}_main" and state not in ("busy", "unavailable"):
            pl._rounded(p, main.adjusted(1.0, 1.0, -1.0, -1.0), QColor(255, 255, 255, 16), 9.0)
        if self._hover == f"{prefix}_chev":
            pl._rounded(p, chevron.adjusted(2.0, 2.0, -2.0, -2.0), QColor(255, 255, 255, 22), 6.0)

        opacity = 0.55 if state == "unavailable" else 1.0
        p.setOpacity(opacity)
        badge_r = QRectF(tile.left() + 10.0, tile.top() + 8.0, 26.0, 26.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 46) if state == "on" else QColor(255, 255, 255, 15))
        p.drawEllipse(badge_r)
        icon_rect = QRectF(tile.left() + 15.0, tile.top() + 13.0, 16.0, 16.0)
        (_icon_wifi if kind == "wifi" else _icon_bt)(p, icon_rect)
        title, subtitle = self._tile_display_texts(kind)
        self._draw_text(
            p, QRectF(tile.left() + 12.0, tile.top() + 38.0, tile.width() - 24.0, 18.0),
            title, 12, pl.COLOR_TEXT, bold=True,
        )
        self._draw_text(
            p, QRectF(tile.left() + 12.0, tile.top() + 56.0, tile.width() - 24.0, 16.0),
            subtitle, 11, QColor(226, 238, 255, 215) if state == "on" else pl.COLOR_MUTED,
        )
        p.setOpacity(1.0)
        self._draw_text(p, chevron, "›", 13,
                        pl.COLOR_TEXT if (self._hover == f"{prefix}_chev" or state == "on") else pl.COLOR_MUTED,
                        align=Qt.AlignmentFlag.AlignCenter)
        p.restore()

        self._rects[f"{prefix}_main"] = main
        self._rects[f"{prefix}_chev"] = chevron

    def _paint_power_tile(self, p: QPainter, tile: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(
            p, tile,
            pl.COLOR_BUTTON_HOVER if self._hover == "power_main" else pl.COLOR_SURFACE,
            10.0,
            pl.COLOR_SURFACE_EDGE,
        )
        active = next((plan for plan in self._power_plans if plan.get("active")), None)
        subtitle = self._power_plan_label(active) if active is not None else "—"
        raw_name = str((active or {}).get("name") or "").lower()
        if "high" in raw_name or "perform" in raw_name:
            badge_bg, bolt_col = QColor(246, 196, 83, 38), SHARED_AMBER
        elif "saver" in raw_name or "tasarruf" in raw_name:
            badge_bg, bolt_col = QColor(48, 209, 88, 34), SHARED_GREEN
        elif active is not None:
            badge_bg, bolt_col = QColor(110, 168, 254, 34), SHARED_BLUE
        else:
            badge_bg, bolt_col = QColor(255, 255, 255, 15), pl.COLOR_MUTED

        badge_r = QRectF(tile.left() + 10.0, tile.top() + 8.0, 26.0, 26.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(badge_bg)
        p.drawEllipse(badge_r)
        self._draw_small_bolt(p, QPointF(tile.left() + 23.0, tile.top() + 21.0), 0.9, bolt_col)
        self._draw_text(
            p, QRectF(tile.left() + 12.0, tile.top() + 38.0, tile.width() - 24.0, 18.0),
            "Güç modu", 12, pl.COLOR_TEXT, bold=True,
        )
        self._draw_text(
            p, QRectF(tile.left() + 12.0, tile.top() + 56.0, tile.width() - 24.0, 16.0),
            subtitle, 11, pl.COLOR_MUTED,
        )
        p.restore()
        self._rects["power_tile"] = QRectF(tile)
        self._rects["power_main"] = QRectF(tile)

    def _tile_display_texts(self, kind: str) -> tuple[str, str]:
        state = self._toggle_state(kind)
        title = "Wi-Fi" if kind == "wifi" else "Bluetooth"
        if state == "busy":
            return title, "Açılıyor…" if self._busy[kind] == "on" else "Kapatılıyor…"
        if state == "unavailable":
            return title, "Kullanılamıyor"
        if state == "off":
            return title, "Kapalı"
        if kind == "wifi":
            if not self._wifi.get("connected"):
                return title, "Bağlı değil"
            return title, str(self._wifi.get("ssid") or "Bağlı")

        for device in self._bt_devices:
            if not device.get("connected"):
                continue
            name = str(device.get("name") or "—")
            battery = _clamp_level(device.get("battery"))
            if battery is not None:
                suffix = f" · %{int(round(battery))}"
                tile_text_width = (self.width() - 2.0 * pl.PAD - 2.0 * TOGGLE_GAP) / 3.0 - 24.0
                font = pl._font(11)
                metrics = QFontMetricsF(font)
                name_width = max(0.0, tile_text_width - metrics.horizontalAdvance(suffix))
                name = metrics.elidedText(name, Qt.TextElideMode.ElideRight, name_width) + suffix
            return title, name
        count = self._bt.get("connected_count")
        try:
            count_int = max(0, int(count)) if count is not None else len(self._bt_devices)
        except (TypeError, ValueError, OverflowError):
            count_int = len(self._bt_devices)
        return title, f"{count_int} bağlı" if count_int else "Açık"

    @staticmethod
    def _power_plan_label(plan: Dict[str, Any]) -> str:
        raw_name = str(plan.get("name") or "—")
        return POWER_PLAN_LABELS.get(raw_name, raw_name)

    def _paint_bt_devices(self, p: QPainter, inner: QRectF) -> None:
        if not self._bt_devices:
            return
        p.save()
        p.setClipRect(inner)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ry = inner.top()
        for dev in self._bt_devices:
            name = str(dev.get("name") or "—")
            battery = _clamp_level(dev.get("battery"))
            pct_rect = QRectF(inner.right() - BT_PCT_W, ry, BT_PCT_W, BT_ROW_H)
            self._draw_text(
                p, pct_rect, f"%{int(round(battery))}" if battery is not None else "—",
                12, pl.COLOR_TEXT if battery is not None else pl.COLOR_MUTED,
                bold=battery is not None,
                align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                tabular=True,
            )

            bar_x = pct_rect.left() - 8.0 - BT_BAR_W
            bar_rect = QRectF(bar_x, ry + (BT_ROW_H - BT_BAR_H) / 2.0, BT_BAR_W, BT_BAR_H)
            self._draw_bar(p, bar_rect, battery, SHARED_BLUE)
            name_rect = QRectF(inner.left(), ry, max(20.0, bar_x - inner.left() - 8.0), BT_ROW_H)
            self._draw_text(p, name_rect, name, 12, pl.COLOR_TEXT)
            ry += BT_ROW_H + BT_ROW_GAP
        p.restore()

    def _paint_power_plans(self, p: QPainter, inner: QRectF) -> None:
        if not self._power_plans:
            return
        selector = QRectF(inner.left(), inner.top() + 28.0, inner.width(), 32.0)
        p.save()
        p.setClipRect(inner)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(p, selector, QColor(255, 255, 255, 10), 8.0, pl.COLOR_SURFACE_EDGE)

        count = len(self._power_plans)
        segment_w = selector.width() / max(1, count)
        for index, plan in enumerate(self._power_plans):
            hit = QRectF(selector.left() + index * segment_w, selector.top(), segment_w, selector.height())
            selected = bool(plan.get("active"))
            hovered = self._hover == f"plan_{index}"
            if selected or hovered:
                color = pl.COLOR_BUTTON_HOVER if selected else QColor(255, 255, 255, 16)
                pl._rounded(p, hit.adjusted(3.0, 3.0, -3.0, -3.0), color, 6.0)
            if index:
                p.setPen(QPen(QColor(255, 255, 255, 14), 1.0))
                p.drawLine(QPointF(hit.left(), hit.top() + 7.0), QPointF(hit.left(), hit.bottom() - 7.0))

            raw_name = str(plan.get("name") or "—")
            label = POWER_PLAN_LABELS.get(raw_name, raw_name)
            self._draw_text(
                p, hit.adjusted(7.0, 0.0, -7.0, 0.0), label, 12,
                pl.COLOR_TEXT if selected else pl.COLOR_MUTED,
                bold=selected,
                align=Qt.AlignmentFlag.AlignCenter,
            )
            self._rects[f"plan_{index}"] = hit
        p.restore()

    def _paint_footer(self, p: QPainter, rect: QRectF) -> QRectF:
        """``pl.draw_footer`` geometrisinin Güç ayarları etiketli eşdeğeri."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(pl.COLOR_EDGE, 1.0))
        p.drawLine(rect.topLeft(), rect.topRight())

        button_w = 104.0
        button_h = min(30.0, max(24.0, rect.height() - 5.0))
        button = QRectF(rect.right() - button_w, rect.center().y() - button_h / 2.0,
                        button_w, button_h)
        pl._rounded(
            p, button,
            pl.COLOR_BUTTON_HOVER if self._hover == "footer_btn" else pl.COLOR_BUTTON,
            6.0,
        )
        self._draw_text(p, button, "Güç ayarları", 11, pl.COLOR_TEXT, bold=True,
                        align=Qt.AlignmentFlag.AlignCenter)
        p.restore()
        return button
