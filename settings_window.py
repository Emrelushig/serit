"""settings_window.py - Şerit dock ayarlar penceresi (panel_style v2 ortak dili).

640 x 560 px, panel_style köşeleri ve canlı önizleme. Sol tarafta 172 px
gezinti çubuğu, sağda kartlardan oluşan içerik ve altta Vazgeç / Tamam çubuğu.
Bölümler: Görünüm, Kartlar, Sabitlenen uygulamalar, Uyarılar, Performans, Hakkında.
"""

from __future__ import annotations

import copy
import math
import os
from pathlib import Path
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QFileDialog, QWidget

import panel_style as ps
import theme
import winapi
from logpath import get_log_path

WINDOW_WIDTH: int = 640
WINDOW_HEIGHT: int = 560
CORNER_RADIUS: float = ps.R_PANEL
SIDEBAR_WIDTH: float = 172.0
BOTTOM_BAR_HEIGHT: float = 56.0

SECTIONS: List[Tuple[str, str]] = [
    ("appearance", "Görünüm"),
    ("cards", "Kartlar"),
    ("shelf", "Dosya rafı"),
    ("clipboard", "Pano"),
    ("pinned", "Sabitlenen uygulamalar"),
    ("alerts", "Uyarılar"),
    ("performance", "Performans"),
    ("about", "Hakkında"),
]

SHELF_PRIMARY_DEFS: List[Tuple[str, str, str]] = [
    ("shelf_enabled", "Dosya rafı ve Pano", "Alt barda araç cebini ve dosya rafını göster"),
    ("shelf_hotkey_enabled", "Global kısayol (Alt+Shift+R)", "Herhangi bir pencereden dosya rafını aç veya kapat"),
    ("shelf_auto_remove_on_drag", "Sürükleyince raftan çıkar", "Dışarı sürüklenen iğnesiz dosyaları otomatik kaldır"),
    ("shelf_drag_shift_trigger", "Sürüklerken Shift ile rafı aç", "Dosya sürüklerken Shift tuşuna basıldığında rafı göster"),
]

SHELF_AUTO_DEFS: List[Tuple[str, str, str]] = [
    ("shelf_downloads", "İndirilenleri otomatik rafa al", "İndirilenler klasörüne düşen yeni dosyaları arka planda ekle"),
    ("shelf_screenshots", "Ekran görüntülerini otomatik rafa al", "Yeni ekran görüntülerini arka planda otomatik rafa ekle"),
    ("shelf_notify", "Raf bildirimleri", "Yeni dosya rafa eklendiğinde kısa bildirim göster"),
]

CLIPBOARD_MAX_ITEMS_DEFAULT: int = 200
CLIPBOARD_MAX_ITEMS_OPTIONS: Tuple[int, ...] = (50, 100, 200, 500)
CLIPBOARD_EXCLUDED_APPS_DEFAULT: str = ""

CLIPBOARD_PRIMARY_DEFS: List[Tuple[str, str, str]] = [
    ("clipboard_enabled", "Pano geçmişini kaydet", "Kopyalanan metin ve görselleri yerel geçmişte tut"),
    ("clipboard_paused", "Kaydı duraklat", "Geçici olarak yeni kopyaları kaydetme (gizli mod)"),
    ("clipboard_hotkey_enabled", "Global kısayol (Alt+Shift+V)", "Herhangi bir pencereden pano geçmişini aç veya kapat"),
]

CARD_DEFS: List[Tuple[str, str, str]] = [
    ("claude", "Claude", "Kullanım ve kota bilgisi"),
    ("mail", "Mail", "Cevap bekleyen mailler"),
    ("gpt", "ChatGPT", "Codex abonelik kotası (hermes usage)"),
    ("ag", "Antigravity", "Model kotaları ve durum"),
    ("oc", "Grok", "Canlı Grok Build kotası ve Hermes token kullanımı"),
    ("sys", "Sistem halkaları", "İşlemci ve bellek kullanımı"),
    ("media", "Müzik", "Şu an çalan medya ve kontroller"),
]

TOOL_DEFS: List[Tuple[str, str, str]] = [
    ("bar_weather_enabled", "Şeritte hava durumu", "Saatin yanında hava durumu rozetini göster"),
    ("shelf_enabled", "Dosya rafı ve Pano", "İndirilenler, ekran görüntüleri ve kopyalananlar"),
    ("net_speed_enabled", "Canlı ağ hızı", "50 KB/sn üstü trafikte ↓/↑ hız göstergesi"),
    ("drag_activate", "Sürükle-öne-getir", "Dosya sürüklerken uygulama penceresini aç"),
    ("app_usage_ctrl", "Ctrl ile kullanım süresi", "İkon üzerinde Ctrl basılıyken süreyi göster"),
    ("window_flash_enabled", "Pencere dikkat bildirimi", "Arka planda dikkat isteyen uygulamalarda turuncu nabız"),
    ("app_badges_enabled", "Uygulama rozetleri", "Okunmamış mesaj sayısı ve indirme rozetleri"),
    ("media_icon_only", "Kompakt medya simgesi", "Şeritte uzun medya yazısı yerine yalnız simge göster, tıklayınca aç"),
    ("hide_media_win_in_preview", "Medya penceresini önizlemede gizle", "Tarayıcı önizlemesinde video/müzik penceresini gizle"),
    ("media_seek_enabled", "Medya ilerleme ve sarma", "Kart altında canlı ilerleme çizgisi, tıklayarak sarma ve ses"),
    ("media_marquee_enabled", "Kayan medya başlığı", "Sığmayan şarkı/video adı yavaşça kayar"),
    ("drawer_enabled", "‹: Pill Çekmece (Ice Drawer)", "İkincil durum simgelerini daralan kapsülde topla"),
    ("keyboard_shortcuts", "Klavye kısayolları", "Win+1..0 ile dock uygulamalarını odakla veya başlat"),
]

SETTING_DEFAULTS: Dict[str, bool] = {
    "top_strip_enabled": True,
    "top_strip_reserve_space": True,
    "bar_weather_enabled": False,
    "bar_transparency_enabled": theme.BAR_BLUR_DEFAULT_ENABLED,
    "hide_taskbar": False,
    "reserve_space": True,
    "alerts_enabled": True,
    "notification_center_enabled": True,
    "drawer_enabled": False,
    "keyboard_shortcuts": False,
    "shelf_enabled": True,
    "shelf_downloads": False,
    "shelf_screenshots": False,
    "shelf_notify": True,
    "shelf_auto_remove_on_drag": True,
    "shelf_hotkey_enabled": True,
    "shelf_drag_shift_trigger": False,
    "clipboard_enabled": True,
    "clipboard_hotkey_enabled": True,
    "clipboard_exclude_password_managers": True,
    "clipboard_paused": False,
    "drag_activate": True,
    "net_speed_enabled": True,
    "app_usage_ctrl": True,
    "presence_enabled": True,
    "hide_on_fullscreen": True,
    "intelli_hide": False,
    "hover_preview": True,
    "window_flash_enabled": True,
    "app_badges_enabled": True,
    "media_icon_only": False,
    "hide_media_win_in_preview": True,
    "media_seek_enabled": True,
    "media_marquee_enabled": True,
}


def resolve_keyboard_shortcuts(cfg: Optional[dict]) -> bool:
    """Win+1..0 kısayolları açıkça ayarlanmadıysa hide_taskbar durumunu izler."""
    if not isinstance(cfg, dict):
        return False
    val = cfg.get("keyboard_shortcuts")
    if val is None:
        return bool(cfg.get("hide_taskbar", False))
    return bool(val)

STALL_NOTE = "300 ms ve üstü takılmalar sayılır · uyku süresi sayılmaz"
STALL_UNAVAILABLE = "Donma ölçer çalışmıyor"
STALL_NONE = "Bu oturumda donma yok"
STALL_ROW_H = 21.0


_GIT_VER_CACHE: Optional[str] = None


def _get_git_version() -> str:
    """Kısa commit kimliği, doğrudan .git dosyalarından okunur.

    Eskiden `git describe` alt süreci GUI iş parçacığında çalışıyordu ve pencere her
    açılışta ~2 sn donuyordu (28 Eki, ui_stall_stack). Artık alt süreç yok ve sonuç önbellekte.
    """
    global _GIT_VER_CACHE
    if _GIT_VER_CACHE is not None:
        return _GIT_VER_CACHE
    ver = "—"
    try:
        git_dir = Path(__file__).resolve().parent / ".git"
        if git_dir.is_file():  # worktree: "gitdir: <yol>"
            txt = git_dir.read_text(encoding="utf-8").strip()
            if txt.startswith("gitdir:"):
                git_dir = Path(txt.split(":", 1)[1].strip())
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        sha = head
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            common = git_dir
            common_file = git_dir / "commondir"
            if common_file.is_file():
                common = (git_dir / common_file.read_text(encoding="utf-8").strip()).resolve()
            sha = ""
            for base in (git_dir, common):
                ref_file = base / ref
                if ref_file.is_file():
                    sha = ref_file.read_text(encoding="utf-8").strip()
                    break
            if not sha:
                packed = common / "packed-refs"
                if packed.is_file():
                    for line in packed.read_text(encoding="utf-8").splitlines():
                        if line.endswith(" " + ref):
                            sha = line.split(" ", 1)[0]
                            break
        if len(sha) >= 7 and all(c in "0123456789abcdef" for c in sha[:7].lower()):
            ver = sha[:7]
    except Exception:
        ver = "—"
    _GIT_VER_CACHE = ver
    return ver


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return int(value)
    return None


def _as_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    return None


def normalize_stall_stats(raw: Any) -> Optional[Dict[str, Any]]:
    """StallMonitor.stats() çıktısını doğrular; bozuksa None döner, sayı uydurmaz."""
    if not isinstance(raw, dict):
        return None
    count = _as_int(raw.get("count"))
    worst = _as_int(raw.get("worst_ms"))
    if count is None or worst is None or count < 0 or worst < 0:
        return None
    last = raw.get("last", [])
    if last is None:
        last = []
    if not isinstance(last, list):
        return None
    items: List[Dict[str, Any]] = []
    for entry in last:
        if not isinstance(entry, dict):
            return None
        ms = _as_int(entry.get("ms"))
        stamp = _as_float(entry.get("time"))
        if ms is None or stamp is None or ms < 0:
            return None
        top = entry.get("top")
        items.append({"ms": ms, "time": stamp, "top": str(top) if top is not None else "—"})
    return {"count": count, "worst_ms": worst, "last": items[-20:]}


def format_ms(ms: int) -> str:
    """Türkçe binlik ayırıcı: 1250 -> '1.250 ms'."""
    try:
        return f"{int(ms):,}".replace(",", ".") + " ms"
    except (TypeError, ValueError):
        return "—"


def stall_color(ms: int) -> QColor:
    if ms >= 1000:
        return ps.DANGER
    if ms >= 300:
        return ps.WARN
    return ps.TEXT_BODY


class FluentToggle(QWidget):
    """40 x 20 px pill anahtar; panel_style renkleriyle çizilir."""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked: bool = bool(checked)
        self._hover: bool = False
        self._pressed: bool = False
        self.setFixedSize(40, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
            self.toggled.emit(self._checked)
            self.update()

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            self.setChecked(not self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(0.5, 0.5, float(self.width()) - 1.0, float(self.height()) - 1.0)
            _paint_toggle_shape(p, rect, self._checked, self._hover, self._pressed)
        finally:
            p.end()


def _paint_toggle_shape(p: QPainter, rect: QRectF, checked: bool, hover: bool, pressed: bool) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    radius = rect.height() / 2.0
    path = ps.rounded(rect, radius)
    w = rect.width()
    h = rect.height()

    if checked:
        track = ps.ACCENT.lighter(112) if (hover or pressed) else ps.ACCENT
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawPath(path)
        thumb_sz = 12.0
        thumb_w = 14.0 if pressed else thumb_sz
        thumb = QRectF(rect.x() + w - 4.0 - thumb_w, rect.y() + (h - thumb_sz) / 2.0, thumb_w, thumb_sz)
        p.setBrush(ps.TEXT)
        p.drawPath(ps.rounded(thumb, thumb_sz / 2.0))
    else:
        p.setPen(QPen(ps.TEXT_MUTED if hover else ps.TRACK, 1.0))
        p.setBrush(ps.TRACK)
        p.drawPath(path)
        thumb_sz = 10.0
        thumb_w = 12.0 if pressed else thumb_sz
        thumb = QRectF(rect.x() + 4.0, rect.y() + (h - thumb_sz) / 2.0, thumb_w, thumb_sz)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ps.TEXT_MUTED)
        p.drawPath(ps.rounded(thumb, thumb_sz / 2.0))
    p.restore()


def _draw_brand_emblem(p: QPainter, rect: QRectF) -> None:
    """Control Center mavi gradyanlı Şerit Dock simgesi."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    box = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    radius = max(5.0, box.width() * 0.28)
    grad = QLinearGradient(box.left(), box.top(), box.right(), box.bottom())
    grad.setColorAt(0.0, ps.ACCENT.darker(135))
    grad.setColorAt(1.0, ps.ACCENT.darker(165))
    p.setPen(QPen(QColor(ps.ACCENT.red(), ps.ACCENT.green(), ps.ACCENT.blue(), 140), 1.0))
    p.setBrush(grad)
    p.drawPath(ps.rounded(box, radius))

    w, h = box.width(), box.height()
    # Üstte üç mini kapsül/modül noktası
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 200))
    dot_r = max(1.2, w * 0.065)
    cy_dots = box.top() + h * 0.36
    for frac in (0.30, 0.50, 0.70):
        p.drawEllipse(QPointF(box.left() + w * frac, cy_dots), dot_r, dot_r)

    # Altta yatay şerit dock çubuğu
    bar = QRectF(box.left() + w * 0.18, box.top() + h * 0.58, w * 0.64, max(2.8, h * 0.16))
    p.setBrush(QColor(255, 255, 255, 240))
    p.drawPath(ps.rounded(bar, bar.height() / 2.0))
    p.restore()


def _draw_section_icon(p: QPainter, rect: QRectF, section_id: str, color: QColor) -> None:
    """Sol gezinti çubuğu için sade vektör simgeler."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    x, y, w, h = rect.left(), rect.top(), rect.width(), rect.height()
    cx, cy = rect.center().x(), rect.center().y()

    if section_id == "appearance":
        p.drawRoundedRect(QRectF(x + 1.5, y + 2.0, w - 3.0, h - 4.0), 2.5, 2.5)
        p.drawLine(QPointF(x + 3.5, y + h - 4.2), QPointF(x + w - 3.5, y + h - 4.2))
        p.drawLine(QPointF(x + 4.0, y + 5.2), QPointF(x + w - 5.5, y + 5.2))
    elif section_id == "cards":
        sz = (w - 5.5) / 2.0
        for row in range(2):
            for col in range(2):
                p.drawRoundedRect(QRectF(x + 1.5 + col * (sz + 2.5), y + 1.5 + row * (sz + 2.5), sz, sz), 1.4, 1.4)
    elif section_id == "shelf":
        tray = QPainterPath()
        tray.moveTo(x + 1.5, cy + 0.5)
        tray.lineTo(x + 1.5, y + h - 2.0)
        tray.lineTo(x + w - 1.5, y + h - 2.0)
        tray.lineTo(x + w - 1.5, cy + 0.5)
        p.drawPath(tray)
        p.drawLine(QPointF(x + 3.5, cy - 2.5), QPointF(x + w - 3.5, cy - 2.5))
        p.drawLine(QPointF(x + 4.5, cy + 1.2), QPointF(x + w - 4.5, cy + 1.2))
    elif section_id == "clipboard":
        p.drawRoundedRect(QRectF(x + 2.0, y + 2.6, w - 4.0, h - 4.0), 2.0, 2.0)
        p.drawRoundedRect(QRectF(cx - 2.3, y + 1.0, 4.6, 2.6), 1.0, 1.0)
        p.drawLine(QPointF(x + 4.2, cy + 0.4), QPointF(x + w - 4.2, cy + 0.4))
        p.drawLine(QPointF(x + 4.2, cy + 3.0), QPointF(x + w - 5.4, cy + 3.0))
    elif section_id == "pinned":
        path = QPainterPath()
        path.moveTo(cx - 2.6, y + 2.0)
        path.lineTo(cx + 2.6, y + 2.0)
        path.lineTo(cx + 1.9, cy - 0.5)
        path.lineTo(cx + 4.2, cy + 1.5)
        path.lineTo(cx - 4.2, cy + 1.5)
        path.lineTo(cx - 1.9, cy - 0.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(cx, cy + 1.5), QPointF(cx, y + h - 1.5))
    elif section_id == "alerts":
        bell = QPainterPath()
        bell.moveTo(cx - 4.2, cy + 2.4)
        bell.lineTo(cx - 3.4, cy - 1.0)
        bell.quadTo(cx - 3.2, y + 2.0, cx, y + 2.0)
        bell.quadTo(cx + 3.2, y + 2.0, cx + 3.4, cy - 1.0)
        bell.lineTo(cx + 4.2, cy + 2.4)
        bell.closeSubpath()
        p.drawPath(bell)
        p.drawArc(QRectF(cx - 1.6, cy + 1.5, 3.2, 2.8), 180 * 16, 180 * 16)
    elif section_id == "performance":
        pulse = QPainterPath()
        pulse.moveTo(x + 1.5, cy + 0.5)
        pulse.lineTo(x + 4.2, cy + 0.5)
        pulse.lineTo(x + 6.0, y + 2.8)
        pulse.lineTo(x + 8.4, y + h - 2.6)
        pulse.lineTo(x + 10.4, cy - 0.5)
        pulse.lineTo(x + w - 1.5, cy - 0.5)
        p.drawPath(pulse)
    elif section_id == "about":
        p.drawEllipse(QRectF(x + 1.5, y + 1.5, w - 3.0, h - 3.0))
        p.drawLine(QPointF(cx, cy - 0.5), QPointF(cx, y + h - 4.2))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx, y + 4.4), 0.9, 0.9)
    p.restore()


def _draw_row_badge(p: QPainter, rect: QRectF, icon_kind: str) -> None:
    """Uyarılar satırları için koyu mavi cam vektör rozet."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    box = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    grad = QLinearGradient(box.left(), box.top(), box.left(), box.bottom())
    grad.setColorAt(0.0, QColor("#223650"))
    grad.setColorAt(1.0, QColor("#182538"))
    p.setPen(QPen(QColor(110, 168, 254, 82), 1.0))
    p.setBrush(grad)
    p.drawPath(ps.rounded(box, 7.0))

    cx, cy = rect.center().x(), rect.center().y()
    p.setPen(QPen(ps.ACCENT, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    if icon_kind == "bell":
        bell = QPainterPath()
        bell.moveTo(cx - 4.6, cy + 2.8)
        bell.lineTo(cx - 3.7, cy - 1.2)
        bell.quadTo(cx - 3.5, cy - 5.2, cx, cy - 5.2)
        bell.quadTo(cx + 3.5, cy - 5.2, cx + 3.7, cy - 1.2)
        bell.lineTo(cx + 4.6, cy + 2.8)
        bell.closeSubpath()
        p.drawPath(bell)
        p.drawArc(QRectF(cx - 1.8, cy + 1.8, 3.6, 3.0), 180 * 16, 180 * 16)
    p.restore()


class SettingsWindow(QWidget):
    """Önizleme geçicidir; Tamam kaydeder, Vazgeç açılış anına döner."""

    def __init__(
        self,
        settings: dict,
        on_apply: Callable[[dict], None],
        parent: Optional[QWidget] = None,
        *,
        stats_provider: Optional[Callable[[], dict]] = None,
        on_preview: Optional[Callable[[dict], None]] = None,
        on_revert: Optional[Callable[[dict], None]] = None,
        on_clear_clipboard: Optional[Callable[[], Any]] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        ps.ensure_panel_shadow(self, level="modal", radius=CORNER_RADIUS)

        self.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
        self.setFixedSize(WINDOW_WIDTH, WINDOW_HEIGHT)

        self._original_settings: dict = copy.deepcopy(settings)
        self._on_apply_cb: Callable[[dict], None] = on_apply
        self._on_preview_cb = on_preview or on_apply
        self._on_revert_cb = on_revert or self._on_preview_cb
        self._last_preview = copy.deepcopy(settings)
        self._finished = False
        self._preview_applied = False
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(150)
        self._preview_timer.timeout.connect(self._flush_preview)
        self._stats_provider = stats_provider
        self._on_clear_clipboard = on_clear_clipboard
        self._excluded_input_focused: bool = False
        self._excluded_input_rect: QRectF = QRectF()
        self._excluded_select_all: bool = False
        self._clip_cleared_note: bool = False
        self._clip_cleared_timer = QTimer(self)
        self._clip_cleared_timer.setSingleShot(True)
        self._clip_cleared_timer.setInterval(2200)
        self._clip_cleared_timer.timeout.connect(self._clear_clip_note)

        self.working_settings: dict = copy.deepcopy(settings)
        if "cards" not in self.working_settings or not isinstance(self.working_settings["cards"], dict):
            self.working_settings["cards"] = {}
        if "pinned" not in self.working_settings or not isinstance(self.working_settings["pinned"], list):
            self.working_settings["pinned"] = []
        else:
            self.working_settings["pinned"] = [
                dict(item) for item in self.working_settings["pinned"] if isinstance(item, dict)
            ]

        self.current_section: str = "appearance"

        self._hover_section: Optional[str] = None
        self._hover_btn: Optional[str] = None
        self._hover_item_key: Optional[str] = None

        self._content_hit_boxes: List[Tuple[QRectF, str, Any]] = []
        self._toggle_rects: Dict[str, QRectF] = {}
        self._toggle_checked: Dict[str, bool] = {}
        self._close_rect: QRectF = QRectF()
        self._blur_slider_track_rect: QRectF = QRectF()
        self._dragging_blur_slider: bool = False

        self._scroll_offset_y: float = 0.0
        self._pinned_inner_h: float = 0.0
        self._pinned_content_h: float = 0.0
        self._cards_view_h: float = 0.0
        self._cards_total_h: float = 0.0

        self._git_ver = _get_git_version()

        self._stats: Optional[Dict[str, Any]] = None
        self._stats_ok: bool = False
        self._last_close_time: float = 0.0

        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(1000)
        self._stats_timer.timeout.connect(self._on_stats_tick)

    # ------------------------------------------------------------------ API
    def _ensure_layout(self) -> None:
        """Hit kutularını çizimden bağımsız olarak hesapla.

        _paint_all _content_hit_boxes'u boyama sırasında doldurur; fare olayı ilk
        boyamadan önce gelirse kutular boş olur ve tıklama boşa çıkar. Bu yöntem
        gösterimden önce bir defa dönerek kutuları hazırlar.
        """
        if self._content_hit_boxes:
            return
        img = QImage(max(1, int(self.width())), max(1, int(self.height())),
                     QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(img)
        try:
            self._paint_all(p)
        finally:
            p.end()

    def switch_section(self, section_id: str) -> None:
        valid_ids = [s[0] for s in SECTIONS]
        if section_id not in valid_ids or self.current_section == section_id:
            return
        self.current_section = section_id
        self._excluded_input_focused = False
        self._excluded_select_all = False
        self._content_hit_boxes.clear()
        self._scroll_offset_y = 0.0
        if section_id == "performance":
            self._load_stats()
        self._sync_stats_timer()
        self.update()

    def _clear_clip_note(self) -> None:
        self._clip_cleared_note = False
        self.update()

    def set_clipboard_excluded_apps(self, value: str) -> None:
        """Dışlanan uygulamalar alanını günceller ve canlı önizlemeyi tetikler."""
        self._begin_session()
        self.working_settings["clipboard_excluded_apps"] = str(value or "")
        self._settings_changed()

    def _on_clear_clipboard_clicked(self) -> None:
        cb = self._on_clear_clipboard
        if callable(cb):
            try:
                cb()
            except Exception:
                pass
        self._clip_cleared_note = True
        self._clip_cleared_timer.start()
        self.update()

    def apply_and_close(self) -> None:
        if self._finished:
            return
        self._preview_timer.stop()
        cfg_out = copy.deepcopy(self.working_settings)
        if callable(self._on_apply_cb):
            self._on_apply_cb(cfg_out)
        self._finished = True
        self._hide_animated()

    def cancel_and_close(self) -> None:
        if self._finished:
            return
        self._preview_timer.stop()
        if self._preview_applied:
            self._on_revert_cb(copy.deepcopy(self._original_settings))
        self.working_settings = copy.deepcopy(self._original_settings)
        self._finished = True
        self._hide_animated()

    def _settings_changed(self) -> None:
        self._content_hit_boxes.clear()
        if not self._finished:
            self._preview_timer.start()
        self.update()

    def _flush_preview(self) -> None:
        if self._finished or self.working_settings == self._last_preview:
            return
        cfg = copy.deepcopy(self.working_settings)
        self._on_preview_cb(copy.deepcopy(cfg))
        self._preview_applied = True
        self._last_preview = cfg
        self.update()

    def move_pin(self, index: int, delta: int) -> None:
        pins = self.working_settings["pinned"]
        target = index + delta
        if 0 <= index < len(pins) and 0 <= target < len(pins):
            pins.insert(target, pins.pop(index))
            self._settings_changed()

    def add_pin(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Uygulama ekle", "", "Uygulamalar (*.exe *.lnk)"
        )
        if not path or Path(path).suffix.lower() not in (".exe", ".lnk"):
            return
        key = os.path.normcase(os.path.normpath(path))
        pins = self.working_settings["pinned"]
        if any(os.path.normcase(os.path.normpath(p.get("path") or p.get("exe") or "")) == key for p in pins):
            return
        # Keep .lnk itself: launching it preserves arguments and working directory.
        pins.append({"path": path, "name": Path(path).stem})
        self._settings_changed()

    def show_for(self, anchor_global: Optional[QRectF] = None, *, switch_from_x: Optional[int] = None) -> None:
        self._begin_session()
        self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
        target = self._target_position(anchor_global)
        dpr = 1.0
        screen = QGuiApplication.primaryScreen()
        if anchor_global is not None:
            screen = QGuiApplication.screenAt(anchor_global.center().toPoint()) or screen
        if screen is not None:
            dpr = screen.devicePixelRatio()
        if winapi is not None and hasattr(winapi, "set_round_region"):
            try:
                winapi.set_round_region(int(self.winId()), self.width(), self.height(), int(ps.R_PANEL), dpr)
            except Exception:
                pass
        self._last_close_time = 0.0
        if self.current_section == "performance":
            self._load_stats()
        self._ensure_layout()
        open_dir = ps.resolve_direction(anchor_global, screen=screen) if anchor_global is not None else ps.DIR_ABOVE
        ps.animate_in(self, target, switch_from_x=switch_from_x, direction=open_dir)
        self.activateWindow()
        self.setFocus()

    def hide_instant(self) -> None:
        self.apply_and_close()
        if self.isVisible():
            self._last_close_time = time.monotonic()
        ps.animate_out(self, instant=True)

    def recently_closed(self, threshold_ms: float = 250.0) -> bool:
        if self._last_close_time <= 0.0:
            return False
        return (time.monotonic() - self._last_close_time) * 1000.0 <= threshold_ms

    # --------------------------------------------------------------- konum
    def _target_position(self, anchor_global: Optional[QRectF]) -> QPoint:
        screen = QGuiApplication.primaryScreen()
        if anchor_global is not None:
            screen = QGuiApplication.screenAt(anchor_global.center().toPoint()) or screen
        if screen is None:
            return QPoint(100, 100)
        if anchor_global is not None:
            below = ps.upper_anchor_pos(anchor_global, self.width(), self.height())
            if below is not None:  # üst şerit anchor'ı: pencere anchor'ın altında açılır
                return below
        geom = screen.availableGeometry()
        margin = 8
        if anchor_global is None:
            tx = int(geom.center().x() - self.width() / 2.0)
            ty = int(geom.center().y() - self.height() / 2.0)
        else:
            tx = int(anchor_global.center().x() - self.width() / 2.0)
            ty = int(anchor_global.top() - self.height() - ps.ANCHOR_GAP)
            if ty < geom.top() + margin:
                ty = int(anchor_global.bottom() + ps.ANCHOR_GAP)
        max_x = geom.right() - self.width() - margin
        tx = max(geom.left() + margin, min(max_x, tx)) if max_x >= geom.left() + margin else geom.left() + margin
        max_y = geom.bottom() - self.height() - margin
        ty = max(geom.top() + margin, min(max_y, ty)) if max_y >= geom.top() + margin else geom.top() + margin
        return QPoint(tx, ty)

    # -------------------------------------------------------------- istatistik
    def _load_stats(self) -> None:
        self._stats = None
        self._stats_ok = False
        provider = self._stats_provider
        if not callable(provider):
            return
        try:
            raw = provider()
        except Exception:
            return
        normalized = normalize_stall_stats(raw)
        if normalized is None:
            return
        self._stats = normalized
        self._stats_ok = True

    def _on_stats_tick(self) -> None:
        if self.current_section != "performance" or not self.isVisible():
            self._stats_timer.stop()
            return
        self._load_stats()
        self.update()

    def _sync_stats_timer(self) -> None:
        should_run = self.isVisible() and self.current_section == "performance"
        if should_run and not self._stats_timer.isActive():
            self._stats_timer.start()
        elif not should_run and self._stats_timer.isActive():
            self._stats_timer.stop()

    def performance_strings(self) -> Dict[str, str]:
        """Performans kartında çizilen metinler (testler de bunu okur)."""
        if not self._stats_ok or self._stats is None:
            return {"count": "—", "worst": "—", "status": STALL_UNAVAILABLE}
        count = int(self._stats["count"])
        worst = int(self._stats["worst_ms"])
        if count == 0:
            return {"count": "0", "worst": "—", "status": STALL_NONE}
        return {"count": str(count), "worst": format_ms(worst), "status": ""}

    def performance_rows(self) -> List[Dict[str, Any]]:
        """En yeni önce, en çok 8 satır; renk eşikleriyle."""
        if not self._stats_ok or self._stats is None:
            return []
        rows: List[Dict[str, Any]] = []
        for entry in reversed(self._stats["last"][-8:]):
            try:
                stamp = time.strftime("%H:%M:%S", time.localtime(entry["time"]))
            except (ValueError, OSError, OverflowError):
                stamp = "—"
            ms = int(entry["ms"])
            rows.append(
                {
                    "time": stamp,
                    "ms": ms,
                    "ms_text": format_ms(ms),
                    "top": str(entry.get("top") or "—"),
                    "color": stall_color(ms),
                }
            )
        return rows

    def _card_checked(self, key: str) -> bool:
        cards = self.working_settings.get("cards")
        if not isinstance(cards, dict):
            return True
        return bool(cards.get(key, True))

    # ---------------------------------------------------------------- olaylar
    def _begin_session(self) -> None:
        if self._finished:
            self._original_settings = copy.deepcopy(self.working_settings)
            self._last_preview = copy.deepcopy(self.working_settings)
            self._preview_applied = False
            self._finished = False

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._excluded_input_focused and self.current_section == "clipboard":
            key = event.key()
            mods = event.modifiers()
            cur = str(self.working_settings.get("clipboard_excluded_apps", CLIPBOARD_EXCLUDED_APPS_DEFAULT) or "")
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
                self._excluded_input_focused = False
                self._excluded_select_all = False
                self.update()
                event.accept()
                return
            if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_A:
                self._excluded_select_all = True
                self.update()
                event.accept()
                return
            if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_V:
                clip = QGuiApplication.clipboard()
                pasted = str(clip.text() if clip is not None else "").replace("\r", " ").replace("\n", ", ").strip()
                if pasted:
                    nxt = pasted if self._excluded_select_all else (cur + pasted)
                    self._excluded_select_all = False
                    self.set_clipboard_excluded_apps(nxt[:240])
                event.accept()
                return
            if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
                nxt = "" if self._excluded_select_all else cur[:-1]
                self._excluded_select_all = False
                self.set_clipboard_excluded_apps(nxt)
                event.accept()
                return
            txt = event.text()
            if txt and txt.isprintable() and not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
                nxt = txt if self._excluded_select_all else (cur + txt)
                self._excluded_select_all = False
                self.set_clipboard_excluded_apps(nxt[:240])
                event.accept()
                return
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_and_close()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:
        if self.current_section == "performance":
            self._load_stats()
        self._sync_stats_timer()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        if not self._finished:
            self.apply_and_close()
        self._stats_timer.stop()
        self._last_close_time = time.monotonic()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self.apply_and_close()
        self._stats_timer.stop()
        super().closeEvent(event)

    def _hide_animated(self) -> None:
        if self.isVisible():
            self._last_close_time = time.monotonic()
            ps.animate_out(self)
        else:
            self.hide()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        self._ensure_layout()
        pos = QPointF(event.position())

        if self._close_rect.isNull():
            self._close_rect = QRectF(
                float(self.width()) - 40.0, 24.0, ps.CLOSE_SZ, ps.CLOSE_SZ
            )
        if self._close_rect.contains(pos):
            self.apply_and_close()
            return

        if self._get_apply_button_rect().contains(pos):
            self.apply_and_close()
            return
        if self._get_cancel_button_rect().contains(pos):
            self.cancel_and_close()
            return

        for s_rect, sid, _ in self._get_sidebar_items():
            if s_rect.contains(pos):
                self.switch_section(sid)
                return

        if self._excluded_input_focused and not self._excluded_input_rect.contains(pos):
            self._excluded_input_focused = False
            self._excluded_select_all = False
            self.update()

        for r, kind, extra in self._content_hit_boxes:
            if not r.contains(pos):
                continue
            self._begin_session()
            if kind == "toggle_style":
                self.working_settings["style"] = str(extra)
                self._settings_changed()
                return
            if kind == "toggle_bar_theme":
                self.working_settings["bar_theme"] = theme.normalize_bar_theme(extra)
                self._settings_changed()
                return
            if kind == "toggle_bar_size":
                self.working_settings["bar_size"] = theme.normalize_bar_size(extra)
                self._settings_changed()
                return
            if kind == "toggle_bar_transparency":
                cur_val = bool(self.working_settings.get("bar_transparency_enabled", theme.BAR_BLUR_DEFAULT_ENABLED))
                self.working_settings["bar_transparency_enabled"] = not cur_val
                self._settings_changed()
                return
            if kind == "toggle_top_strip":
                default_val = SETTING_DEFAULTS.get(str(extra), True)
                cur_val = bool(self.working_settings.get(extra, default_val))
                self.working_settings[extra] = not cur_val
                self._settings_changed()
                return
            if kind == "slider_bar_blur_density":
                self._dragging_blur_slider = True
                self._set_blur_density_from_x(pos.x())
                return
            if kind == "toggle_focus":
                self.working_settings["focus_profile"] = str(extra)
                self._settings_changed()
                return
            if kind == "toggle_setting":
                if str(extra) == "keyboard_shortcuts":
                    cur_val = resolve_keyboard_shortcuts(self.working_settings)
                else:
                    default_val = SETTING_DEFAULTS.get(str(extra), False)
                    cur_val = bool(self.working_settings.get(extra, default_val))
                self.working_settings[extra] = not cur_val
                self._settings_changed()
                return
            if kind == "toggle_card":
                cards = self.working_settings.setdefault("cards", {})
                cur_val = bool(cards.get(extra, True))
                cards[extra] = not cur_val
                self._settings_changed()
                return
            if kind == "remove_pin":
                pins = self.working_settings.get("pinned", [])
                if 0 <= extra < len(pins):
                    del pins[extra]
                    self._settings_changed()
                return
            if kind == "move_pin":
                self.move_pin(*extra)
                return
            if kind == "add_pin":
                self.add_pin()
                return
            if kind == "open_logs":
                self._on_open_logs_clicked()
                return
            if kind == "set_clipboard_max_items":
                self.working_settings["clipboard_max_items"] = int(extra)
                self._settings_changed()
                return
            if kind == "focus_clipboard_excluded":
                self._excluded_input_focused = True
                self._excluded_select_all = False
                self.setFocus()
                self.update()
                return
            if kind == "clear_clipboard":
                self._on_clear_clipboard_clicked()
                return

        super().mousePressEvent(event)

    def _set_blur_density_from_x(self, x: float) -> None:
        tr = self._blur_slider_track_rect
        if tr.width() <= 1.0:
            return
        ratio = max(0.0, min(1.0, (float(x) - tr.left()) / tr.width()))
        self.working_settings["bar_blur_density"] = int(round(ratio * 100.0))
        self._settings_changed()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._ensure_layout()
        pos = QPointF(event.position())
        if self._dragging_blur_slider and (event.buttons() & Qt.MouseButton.LeftButton):
            self._set_blur_density_from_x(pos.x())
            return

        prev_hover_sec = self._hover_section
        prev_hover_btn = self._hover_btn
        prev_hover_item = self._hover_item_key

        self._hover_section = None
        self._hover_btn = None
        self._hover_item_key = None

        if self._close_rect.contains(pos):
            self._hover_btn = "close"

        for s_rect, sid, _ in self._get_sidebar_items():
            if s_rect.contains(pos):
                self._hover_section = sid
                break

        if self._get_apply_button_rect().contains(pos):
            self._hover_btn = "apply"
        elif self._get_cancel_button_rect().contains(pos):
            self._hover_btn = "cancel"

        for r, kind, extra in (self._content_hit_boxes if self._content_rect().contains(pos) else ()):
            if r.contains(pos):
                self._hover_item_key = f"{kind}:{extra}"
                break

        any_hover = bool(self._hover_section or self._hover_btn or self._hover_item_key)
        self.setCursor(Qt.CursorShape.PointingHandCursor if any_hover else Qt.CursorShape.ArrowCursor)

        if (
            self._hover_section != prev_hover_sec
            or self._hover_btn != prev_hover_btn
            or self._hover_item_key != prev_hover_item
        ):
            self.update()

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging_blur_slider and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_blur_slider = False
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_section = None
        self._hover_btn = None
        self._hover_item_key = None
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.current_section == "pinned":
            delta = event.angleDelta().y()
            self._scroll_offset_y = min(0.0, self._scroll_offset_y + delta * 0.4)
            min_offset = min(0.0, self._pinned_inner_h - self._pinned_content_h)
            self._scroll_offset_y = max(min_offset, self._scroll_offset_y)
            self.update()
            event.accept()
            return
        if self.current_section == "cards":
            delta = event.angleDelta().y()
            self._scroll_offset_y = min(0.0, self._scroll_offset_y + delta * 0.4)
            min_offset = min(0.0, self._cards_view_h - self._cards_total_h)
            self._scroll_offset_y = max(min_offset, self._scroll_offset_y)
            self.update()
            event.accept()
            return
        super().wheelEvent(event)

    def _on_open_logs_clicked(self) -> None:
        try:
            log_p = get_log_path()
            folder = log_p.parent
            if folder.exists():
                os.startfile(str(folder))
        except Exception:
            pass

    # -------------------------------------------------------------- yerleşim
    def _get_sidebar_items(self) -> List[Tuple[QRectF, str, str]]:
        items: List[Tuple[QRectF, str, str]] = []
        top_y = 60.0
        row_h = 36.0
        gap = 4.0
        for i, (sid, title) in enumerate(SECTIONS):
            y = top_y + i * (row_h + gap)
            items.append((QRectF(8.0, y, SIDEBAR_WIDTH - 16.0, row_h), sid, title))
        return items

    def _get_apply_button_rect(self) -> QRectF:
        btn_w = 88.0
        btn_h = 32.0
        x = float(self.width()) - 20.0 - btn_w
        y = float(self.height()) - 16.0 - btn_h
        return QRectF(x, y, btn_w, btn_h)

    def _get_cancel_button_rect(self) -> QRectF:
        btn_w = 88.0
        btn_h = 32.0
        x = float(self.width()) - 20.0 - btn_w - 10.0 - btn_w
        y = float(self.height()) - 16.0 - btn_h
        return QRectF(x, y, btn_w, btn_h)

    def _content_rect(self) -> QRectF:
        return QRectF(
            SIDEBAR_WIDTH + 24.0,
            24.0,
            float(self.width()) - SIDEBAR_WIDTH - 48.0,
            float(self.height()) - BOTTOM_BAR_HEIGHT - 36.0,
        )

    # ------------------------------------------------------------ görüntü
    def render_to_image(self, dpr: float = 2.0) -> QImage:
        w_phys = max(1, int(round(float(self.width()) * dpr)))
        h_phys = max(1, int(round(float(self.height()) * dpr)))
        img = QImage(w_phys, h_phys, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)

        p = QPainter(img)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._paint_all(p)
        finally:
            p.end()
        return img

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._paint_all(p)
        finally:
            p.end()

    def _paint_all(self, p: QPainter) -> None:
        self._content_hit_boxes.clear()
        self._toggle_rects.clear()
        self._toggle_checked.clear()

        w = float(self.width())
        h = float(self.height())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        shell = ps.rounded(QRectF(0.0, 0.0, w, h), ps.R_PANEL)

        p.save()
        p.setClipPath(shell)
        p.fillRect(QRectF(0.0, 0.0, SIDEBAR_WIDTH, h), QColor(ps.TILE_BG.red(), ps.TILE_BG.green(), ps.TILE_BG.blue(), 120))
        p.setPen(QPen(ps.FOOTER_LINE, 1.0))
        p.drawLine(QPointF(SIDEBAR_WIDTH - 0.5, 0.0), QPointF(SIDEBAR_WIDTH - 0.5, h - BOTTOM_BAR_HEIGHT))
        p.drawLine(QPointF(0.0, h - BOTTOM_BAR_HEIGHT + 0.5), QPointF(w, h - BOTTOM_BAR_HEIGHT + 0.5))
        p.restore()

        _draw_brand_emblem(p, QRectF(16.0, 19.0, 22.0, 22.0))
        p.setFont(ps.f_title())
        p.setPen(ps.TEXT)
        p.drawText(
            QRectF(46.0, 16.0, SIDEBAR_WIDTH - 58.0, 28.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Ayarlar",
        )

        self._paint_sidebar(p)

        content = self._content_rect()
        p.save()
        p.setClipRect(content)
        hdr = ps.draw_header(
            p,
            QRectF(content.x(), content.y(), content.width(), ps.HEADER_H),
            dict(SECTIONS).get(self.current_section, ""),
            chip=None,
            close_hover=(self._hover_btn == "close"),
        )
        close = hdr.get("close")
        self._close_rect = QRectF(close) if isinstance(close, QRectF) else QRectF()
        self._paint_section(p, content)
        p.restore()

        self._paint_bottom_bar(p)

    def _paint_sidebar(self, p: QPainter) -> None:
        for rect, sid, title in self._get_sidebar_items():
            is_active = self.current_section == sid
            is_hover = self._hover_section == sid

            if is_active:
                p.setPen(QPen(QColor(110, 168, 254, 72), 1.0))
                p.setBrush(QColor(110, 168, 254, 28))
                p.drawPath(ps.rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ps.ACCENT)
                p.drawPath(ps.rounded(QRectF(rect.left() + 3.0, rect.top() + 10.0, 3.0, 16.0), 1.5))
            elif is_hover:
                p.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
                p.setBrush(ps.BUTTON_BG)
                p.drawPath(ps.rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))

            icon_col = ps.ACCENT if is_active else (ps.TEXT_BODY if is_hover else ps.TEXT_MUTED)
            icon_rect = QRectF(rect.left() + 10.0, rect.center().y() - 6.5, 13.0, 13.0)
            _draw_section_icon(p, icon_rect, sid, icon_col)

            p.setFont(ps.font(11.0, QFont.Weight.DemiBold if is_active else QFont.Weight.Normal))
            p.setPen(ps.TEXT if is_active else ps.TEXT_BODY)
            fm = QFontMetricsF(p.font())
            text_left = rect.left() + 28.0
            avail_w = max(10.0, rect.right() - 5.0 - text_left)
            text = fm.elidedText(title, Qt.TextElideMode.ElideRight, avail_w)
            p.drawText(
                QRectF(text_left, rect.top(), avail_w, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )

    def _paint_bottom_bar(self, p: QPainter) -> None:
        h = float(self.height())
        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_MUTED)
        fm_ver = QFontMetricsF(p.font())
        brand_txt = fm_ver.elidedText(f"Şerit · {self._git_ver}", Qt.TextElideMode.ElideRight, SIDEBAR_WIDTH - 24.0)
        p.drawText(
            QRectF(16.0, h - BOTTOM_BAR_HEIGHT, SIDEBAR_WIDTH - 24.0, BOTTOM_BAR_HEIGHT),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            brand_txt,
        )

        r_cancel = self._get_cancel_button_rect()
        hover_cancel = self._hover_btn == "cancel"
        p.setPen(QPen(ps.BUTTON_BORDER, 1.0))
        p.setBrush(ps.BUTTON_HOVER if hover_cancel else ps.BUTTON_BG)
        p.drawPath(ps.rounded(r_cancel.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))
        p.setFont(ps.font(11.5, QFont.Weight.Medium))
        p.setPen(ps.TEXT if hover_cancel else ps.TEXT_BTN)
        p.drawText(r_cancel, Qt.AlignmentFlag.AlignCenter, "Vazgeç")

        r_apply = self._get_apply_button_rect()
        hover_apply = self._hover_btn == "apply"
        apply_box = r_apply.adjusted(0.5, 0.5, -0.5, -0.5)
        apply_grad = QLinearGradient(apply_box.left(), apply_box.top(), apply_box.right(), apply_box.bottom())
        apply_grad.setColorAt(0.0, ps.ACCENT.darker(115) if hover_apply else ps.ACCENT.darker(135))
        apply_grad.setColorAt(1.0, ps.ACCENT.darker(135) if hover_apply else ps.ACCENT.darker(165))
        p.setPen(QPen(ps.ACCENT if hover_apply else QColor(ps.ACCENT.red(), ps.ACCENT.green(), ps.ACCENT.blue(), 140), 1.0))
        p.setBrush(apply_grad)
        p.drawPath(ps.rounded(apply_box, ps.R_BUTTON))
        p.setPen(QPen(QColor(255, 255, 255, 48), 1.0))
        p.drawLine(QPointF(apply_box.left() + ps.R_BUTTON, apply_box.top() + 0.8),
                   QPointF(apply_box.right() - ps.R_BUTTON, apply_box.top() + 0.8))
        p.setFont(ps.font(11.5, QFont.Weight.DemiBold))
        p.setPen(ps.TEXT)
        p.drawText(r_apply, Qt.AlignmentFlag.AlignCenter, "Tamam")
        p.setFont(ps.f_small())
        p.setPen(ps.ACCENT)
        p.drawText(QRectF(SIDEBAR_WIDTH + 16, h - BOTTOM_BAR_HEIGHT, 210, BOTTOM_BAR_HEIGHT),
                   Qt.AlignmentFlag.AlignVCenter, "Canlı önizleme · Vazgeç ile geri al")

    # ------------------------------------------------------------- bölümler
    def _paint_section(self, p: QPainter, area: QRectF) -> None:
        x = area.x()
        w = area.width()
        y = area.y() + ps.HEADER_H + ps.GAP
        bottom = area.bottom()

        if self.current_section == "appearance":
            self._paint_appearance(p, x, y, w)
        elif self.current_section == "cards":
            self._paint_cards(p, x, y, w, max(0.0, bottom - y))
        elif self.current_section == "shelf":
            self._paint_shelf(p, x, y, w)
        elif self.current_section == "clipboard":
            self._paint_clipboard(p, x, y, w)
        elif self.current_section == "pinned":
            self._paint_pinned(p, x, y, w, max(0.0, bottom - y))
        elif self.current_section == "alerts":
            self._paint_alerts(p, x, y, w)
        elif self.current_section == "performance":
            self._paint_performance(p, x, y, w)
        elif self.current_section == "about":
            self._paint_about(p, x, y, w)

    @staticmethod
    def _card_height(row_heights: List[float]) -> float:
        seps = max(0, len(row_heights) - 1)
        return ps.CARD_PAD * 2 + 15.0 + ps.CARD_GAP + sum(row_heights) + seps

    @staticmethod
    def _paint_separator(p: QPainter, x: float, y: float, w: float) -> None:
        p.setPen(QPen(ps.FOOTER_LINE, 1.0))
        p.drawLine(QPointF(x, y + 0.5), QPointF(x + w, y + 0.5))

    def _append_hit_box(
        self,
        rect: QRectF,
        kind: str,
        extra: Any = None,
        clip_rect: Optional[QRectF] = None,
    ) -> None:
        """Kayıt edilen tıklama alanını (isteğe bağlı) görünür kaydırma penceresine kırpar."""
        hit_rect = QRectF(rect)
        if clip_rect is not None:
            hit_rect = hit_rect.intersected(clip_rect)
        if hit_rect.isValid() and hit_rect.width() > 0.0 and hit_rect.height() > 0.0:
            self._content_hit_boxes.append((hit_rect, kind, extra))

    def _draw_row(
        self,
        p: QPainter,
        rect: QRectF,
        title: str,
        subtitle: Optional[str] = None,
        checked: Optional[bool] = None,
        radio: bool = False,
        kind: Optional[str] = None,
        extra: Any = None,
        icon_kind: Optional[str] = None,
        clip_rect: Optional[QRectF] = None,
    ) -> None:
        key = f"{kind}:{extra}" if kind else ""
        hovered = bool(key) and self._hover_item_key == key

        if hovered:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ps.BUTTON_BG)
            p.drawPath(ps.rounded(rect.adjusted(0.0, 1.0, 0.0, -1.0), ps.R_BUTTON))

        control_w = 0.0
        if checked is not None:
            control_w = 34.0 if radio else 56.0
        text_left = rect.left() + 10.0
        icon_offset = 0.0
        if icon_kind:
            badge_r = QRectF(rect.left() + 10.0, rect.center().y() - 13.0, 26.0, 26.0)
            _draw_row_badge(p, badge_r, icon_kind)
            text_left = badge_r.right() + 8.0
            icon_offset = 34.0
        text_w = max(0.0, rect.width() - 20.0 - control_w - icon_offset)

        if subtitle:
            compact = rect.height() < 35.0
            title_h = 14.5 if compact else 20.0
            sub_h = 12.0 if compact else 18.0
            block_h = min(rect.height(), title_h + sub_h)
            ty = rect.top() + (rect.height() - block_h) / 2.0
            p.setFont(ps.f_body())
            p.setPen(ps.TEXT)
            fm_t = QFontMetricsF(p.font())
            p.drawText(
                QRectF(text_left, ty, text_w, title_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_t.elidedText(title, Qt.TextElideMode.ElideRight, max(10.0, text_w)),
            )
            p.setFont(ps.f_small())
            p.setPen(ps.TEXT_MUTED)
            fm_s = QFontMetricsF(p.font())
            p.drawText(
                QRectF(text_left, ty + title_h, text_w, sub_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_s.elidedText(subtitle, Qt.TextElideMode.ElideRight, max(10.0, text_w)),
            )
        else:
            p.setFont(ps.f_body())
            p.setPen(ps.TEXT)
            fm_t = QFontMetricsF(p.font())
            p.drawText(
                QRectF(text_left, rect.top(), text_w, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_t.elidedText(title, Qt.TextElideMode.ElideRight, max(10.0, text_w)),
            )

        if checked is not None:
            if radio:
                r_radio = QRectF(rect.right() - 32.0, rect.center().y() - 9.0, 18.0, 18.0)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(ps.ACCENT if checked else ps.TEXT_MUTED, 1.5))
                p.drawEllipse(r_radio)
                if checked:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(ps.ACCENT)
                    p.drawPath(ps.rounded(QRectF(r_radio.x() + 4.5, r_radio.y() + 4.5, 9.0, 9.0), 4.5))
                if key:
                    self._toggle_rects[key] = r_radio
            else:
                r_toggle = QRectF(rect.right() - 52.0, rect.center().y() - 10.0, 40.0, 20.0)
                _paint_toggle_shape(p, r_toggle, bool(checked), hovered, False)
                if key:
                    self._toggle_rects[key] = r_toggle
            if key:
                self._toggle_checked[key] = bool(checked)

        if kind:
            self._append_hit_box(rect, kind, extra, clip_rect=clip_rect)

    # ------------------------------------------------------------- Görünüm
    def _paint_appearance_pill_choice(
        self,
        p: QPainter,
        tile_r: QRectF,
        kind: str,
        opt_id: str,
        title: str,
        is_sel: bool,
        draw_swatch_fn: Callable[[QPainter, QRectF, bool], None],
    ) -> None:
        """Görünüm sayfasındaki kompakt yatay seçim hapını (düzen / tema) ortak dille çizer."""
        hov = self._hover_item_key == f"{kind}:{opt_id}"
        box = tile_r.adjusted(0.5, 0.5, -0.5, -0.5)
        if is_sel:
            p.setPen(QPen(ps.ACCENT, 1.4))
            p.setBrush(QColor(110, 168, 254, 24))
        else:
            p.setPen(QPen(QColor(110, 168, 254, 65) if hov else ps.TILE_BORDER, 1.0))
            p.setBrush(QColor(16, 22, 30, 180))
        p.drawPath(ps.rounded(box, 7.5))

        sw_r = QRectF(tile_r.left() + 8.0, tile_r.center().y() - 7.0, 28.0, 14.0)
        draw_swatch_fn(p, sw_r, is_sel)

        r_radio = QRectF(tile_r.right() - 19.0, tile_r.center().y() - 6.0, 12.0, 12.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(ps.ACCENT if is_sel else ps.TEXT_MUTED, 1.4))
        p.drawEllipse(r_radio)
        if is_sel:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ps.ACCENT)
            p.drawEllipse(QPointF(r_radio.center().x(), r_radio.center().y()), 3.0, 3.0)

        f_ttl = ps.font(11.0, QFont.Weight.DemiBold if is_sel else QFont.Weight.Medium)
        fm_ttl = QFontMetricsF(f_ttl)
        txt_x = sw_r.right() + 7.0
        txt_w = max(12.0, (r_radio.left() - 6.0) - txt_x)
        p.setFont(f_ttl)
        p.setPen(ps.TEXT if is_sel else ps.TEXT_BODY)
        p.drawText(
            QRectF(txt_x, tile_r.top(), txt_w, tile_r.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_ttl.elidedText(title, Qt.TextElideMode.ElideRight, txt_w),
        )

        self._toggle_rects[f"{kind}:{opt_id}"] = r_radio
        self._toggle_checked[f"{kind}:{opt_id}"] = bool(is_sel)
        self._content_hit_boxes.append((tile_r, kind, opt_id))

    def _paint_appearance(self, p: QPainter, x: float, y: float, w: float) -> None:
        cur_style = str(self.working_settings.get("style", "band"))
        is_band = cur_style != "pill"
        cur_bar_theme = theme.normalize_bar_theme(self.working_settings.get("bar_theme", "dark"))
        cur_bar_size = theme.normalize_bar_size(self.working_settings.get("bar_size", theme.BAR_SIZE_DEFAULT))
        trans_enabled = bool(self.working_settings.get("bar_transparency_enabled", theme.BAR_BLUR_DEFAULT_ENABLED))
        blur_density = theme.normalize_bar_blur_density(
            self.working_settings.get("bar_blur_density", theme.BAR_BLUR_DEFAULT_DENSITY)
        )

        card1_h = 178.0
        inner = ps.draw_card(p, QRectF(x, y, w, card1_h), "Şerit düzeni, Boyut ve Tema")
        tile_gap = 8.0
        tile_w = (inner.width() - tile_gap) / 2.0
        tile_h = 21.0

        style_opts = [
            ("band", "Tam genişlik", is_band),
            ("pill", "Ortada kapsül", not is_band),
        ]
        for idx, (s_id, s_title, is_sel) in enumerate(style_opts):
            tile_r = QRectF(inner.left() + idx * (tile_w + tile_gap), inner.top(), tile_w, tile_h)
            def _draw_style_sw(qp: QPainter, sw: QRectF, sel: bool, sid: str = s_id) -> None:
                qp.setPen(QPen(QColor(255, 255, 255, 46 if sel else 26), 0.9))
                qp.setBrush(QColor(255, 255, 255, 10))
                qp.drawPath(ps.rounded(sw, 3.0))
                qp.setPen(Qt.PenStyle.NoPen)
                qp.setBrush(ps.ACCENT if sel else ps.TEXT_MUTED)
                dock_mini = (
                    QRectF(sw.left() + 2.0, sw.bottom() - 4.0, sw.width() - 4.0, 2.2)
                    if sid == "band"
                    else QRectF(sw.center().x() - 7.0, sw.bottom() - 4.0, 14.0, 2.2)
                )
                qp.drawPath(ps.rounded(dock_mini, 1.1))
            self._paint_appearance_pill_choice(p, tile_r, "toggle_style", s_id, s_title, is_sel, _draw_style_sw)

        theme_rows = [
            [
                ("dark", "Klasik Koyu", cur_bar_theme == "dark"),
                ("aurora", "Grafit", cur_bar_theme == "aurora"),
                ("seramik", "Seramik", cur_bar_theme == "seramik"),
                ("petrol", "Petrol", cur_bar_theme == "petrol"),
            ],
            [
                ("seramik_kum", "Seramik Kum", cur_bar_theme == "seramik_kum"),
                ("seramik_kil", "Seramik Kil", cur_bar_theme == "seramik_kil"),
                ("seramik_gece", "Seramik Gece", cur_bar_theme == "seramik_gece"),
            ],
        ]
        theme_gap = 6.0
        for row_idx, theme_opts in enumerate(theme_rows):
            row_y = inner.top() + 23.0 + row_idx * 23.0
            theme_tile_w = (inner.width() - theme_gap * (len(theme_opts) - 1)) / len(theme_opts)
            for idx, (t_id, t_title, is_sel) in enumerate(theme_opts):
                tile_r = QRectF(inner.left() + idx * (theme_tile_w + theme_gap), row_y, theme_tile_w, tile_h)
                def _draw_theme_sw(qp: QPainter, sw: QRectF, _sel: bool, tid: str = t_id) -> None:
                    if theme.is_seramik(tid):
                        qp.setPen(QPen(theme.color("BOTTOM_BAR_BORDER_TOP", tid), 0.9))
                        qp.setBrush(theme.color("BG_BAR_FALLBACK", tid))
                        qp.drawPath(ps.rounded(sw, 3.0))
                        qp.setPen(Qt.PenStyle.NoPen)
                        dots = (
                            (6.0, theme.color("SERIT_BTN_BG", tid)),
                            (14.0, theme.color("APP_ACTIVE_BAR", tid)),
                            (22.0, theme.color("APP_OPEN_DOT", tid)),
                        )
                        for dx_dot, dcol in dots:
                            qp.setBrush(dcol)
                            qp.drawEllipse(QPointF(sw.left() + dx_dot, sw.center().y()), 1.6, 1.6)
                    elif tid == "aurora":
                        grad_t = QLinearGradient(sw.left(), 0.0, sw.right(), 0.0)
                        grad_t.setColorAt(0.0, theme.AURORA_STOPS[0])
                        grad_t.setColorAt(0.5, theme.AURORA_STOPS[1])
                        grad_t.setColorAt(1.0, theme.AURORA_STOPS[2])
                        qp.setPen(QPen(QColor(255, 255, 255, 110), 0.9))
                        qp.setBrush(grad_t)
                        qp.drawPath(ps.rounded(sw, 3.0))
                        qp.setPen(Qt.PenStyle.NoPen)
                        qp.setBrush(QColor(255, 255, 255, 235))
                        for dx_dot in (6.0, 14.0, 22.0):
                            qp.drawEllipse(QPointF(sw.left() + dx_dot, sw.center().y()), 1.6, 1.6)
                    else:
                        qp.setPen(QPen(QColor(255, 255, 255, 45), 0.9))
                        qp.setBrush(theme.BG_BAR_FALLBACK)
                        qp.drawPath(ps.rounded(sw, 3.0))
                        qp.setPen(Qt.PenStyle.NoPen)
                        for dx_dot, dcol in ((6.0, "#D97757"), (14.0, "#6EA8FE"), (22.0, "#F5F7FA")):
                            qp.setBrush(QColor(dcol))
                            qp.drawEllipse(QPointF(sw.left() + dx_dot, sw.center().y()), 1.6, 1.6)
                self._paint_appearance_pill_choice(p, tile_r, "toggle_bar_theme", t_id, t_title, is_sel, _draw_theme_sw)

        # Row 3: Bar boyutu (Klasik/Grafit: 48/56/64, Seramik ailesi: 52/60/68)
        row3_y = inner.top() + 70.0
        size_lbl_w = 72.0
        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_BODY)
        p.drawText(
            QRectF(inner.left() + 4.0, row3_y, size_lbl_w, 21.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Bar boyutu",
        )
        size_seg = QRectF(inner.left() + size_lbl_w, row3_y, inner.width() - size_lbl_w, 21.0)
        p.setPen(QPen(ps.TILE_BORDER, 1.0))
        p.setBrush(QColor(16, 22, 30))
        p.drawPath(ps.rounded(size_seg.adjusted(0.5, 0.5, -0.5, -0.5), 8.0))
        h_cmp = int(round(theme.bar_size_metrics("compact", cur_bar_theme)[0]))
        h_nrm = int(round(theme.bar_size_metrics("normal", cur_bar_theme)[0]))
        h_wid = int(round(theme.bar_size_metrics("wide", cur_bar_theme)[0]))
        size_opts = [
            ("compact", f"Kompakt ({h_cmp})"),
            ("normal", f"Normal ({h_nrm})"),
            ("wide", f"Geniş ({h_wid})"),
        ]
        s_seg_w = size_seg.width() / len(size_opts)
        f_sz_seg = ps.font(10.0, QFont.Weight.DemiBold)
        fm_sz_seg = QFontMetricsF(f_sz_seg)
        p.setFont(f_sz_seg)
        for idx, (sz_id, sz_title) in enumerate(size_opts):
            rf = QRectF(size_seg.left() + idx * s_seg_w, size_seg.top(), s_seg_w, size_seg.height())
            pill = rf.adjusted(2.0, 2.0, -2.0, -2.0)
            is_act = (cur_bar_size == sz_id)
            is_hov = self._hover_item_key == f"toggle_bar_size:{sz_id}"
            if is_act:
                pill_grad = QLinearGradient(pill.left(), pill.top(), pill.right(), pill.bottom())
                pill_grad.setColorAt(0.0, ps.ACCENT.darker(135))
                pill_grad.setColorAt(1.0, ps.ACCENT.darker(165))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pill_grad)
                p.drawPath(ps.rounded(pill, 6.0))
                p.setPen(ps.TEXT)
            elif is_hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ps.BUTTON_BG)
                p.drawPath(ps.rounded(pill, 6.0))
                p.setPen(ps.TEXT_BODY)
            else:
                p.setPen(ps.TEXT_MUTED)
            elided_sz = fm_sz_seg.elidedText(sz_title, Qt.TextElideMode.ElideRight, max(10.0, pill.width() - 4.0))
            p.drawText(rf, Qt.AlignmentFlag.AlignCenter, elided_sz)
            self._toggle_checked[f"toggle_bar_size:{sz_id}"] = is_act
            self._content_hit_boxes.append((rf, "toggle_bar_size", sz_id))

        self._paint_separator(p, inner.left(), inner.top() + 94.0, inner.width())

        # Bar saydamlığı / bulanıklık (açık/kapalı + yoğunluk)
        r_trans = QRectF(inner.left(), inner.top() + 96.0, inner.width(), 21.0)
        self._draw_row(
            p, r_trans, "Bar saydamlığı/bulanıklık", None,
            checked=trans_enabled, kind="toggle_bar_transparency", extra="bar_transparency_enabled",
        )

        r_slider = QRectF(inner.left(), inner.top() + 118.0, inner.width(), 18.0)
        hov_slider = self._hover_item_key == "slider_bar_blur_density:bar_blur_density"
        p.save()
        if not trans_enabled:
            p.setOpacity(0.45)
        lbl_w = 112.0
        val_w = 38.0
        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_BODY if trans_enabled else ps.TEXT_MUTED)
        p.drawText(
            QRectF(r_slider.left() + 10.0, r_slider.top(), lbl_w, r_slider.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Yoğunluk",
        )
        track_left = r_slider.left() + 10.0 + lbl_w + 4.0
        track_right = r_slider.right() - 10.0 - val_w - 8.0
        track_h = 6.0
        track_r = QRectF(track_left, r_slider.center().y() - track_h / 2.0, max(32.0, track_right - track_left), track_h)
        self._blur_slider_track_rect = track_r

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ps.SLIDER_TRACK)
        p.drawPath(ps.rounded(track_r, track_h / 2.0))
        fill_ratio = float(blur_density) / 100.0
        fill_w = max(track_h, track_r.width() * fill_ratio) if blur_density > 0 else 0.0
        if fill_w > 0.0:
            p.setBrush(ps.ACCENT)
            p.drawPath(ps.rounded(QRectF(track_r.left(), track_r.top(), fill_w, track_h), track_h / 2.0))

        knob_x = track_r.left() + track_r.width() * fill_ratio
        knob_r = 6.0 if hov_slider else 5.2
        p.setBrush(ps.TEXT)
        p.setPen(QPen(ps.ACCENT, 1.4))
        p.drawEllipse(QPointF(knob_x, track_r.center().y()), knob_r, knob_r)

        p.setFont(ps.font(10.5, QFont.Weight.DemiBold, tabular=True))
        p.setPen(ps.TEXT_SLIDER if trans_enabled else ps.TEXT_MUTED)
        p.drawText(
            QRectF(r_slider.right() - 10.0 - val_w, r_slider.top(), val_w, r_slider.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            f"%{blur_density}",
        )
        p.restore()
        self._content_hit_boxes.append((r_slider, "slider_bar_blur_density", "bar_blur_density"))

        # Kart 2: Üst Durum Şeridi, Görev Çubuğu ve Gizleme
        y += card1_h + 4.0
        rows2 = [23.0, 23.0, 23.0, 23.0, 23.0]
        card2_h = self._card_height(rows2)
        inner2 = ps.draw_card(p, QRectF(x, y, w, card2_h), "Üst şerit, Görev çubuğu ve Gizleme")
        top_strip_on = bool(self.working_settings.get("top_strip_enabled", SETTING_DEFAULTS["top_strip_enabled"]))
        r_ts1 = QRectF(inner2.left(), inner2.top(), inner2.width(), rows2[0])
        self._draw_row(
            p, r_ts1, "Üst durum şeridi", "Saat ve sistem simgelerini üst şeritte göster",
            checked=top_strip_on, kind="toggle_top_strip", extra="top_strip_enabled",
        )
        self._paint_separator(p, inner2.left(), r_ts1.bottom(), inner2.width())
        top_res_on = bool(self.working_settings.get("top_strip_reserve_space", SETTING_DEFAULTS["top_strip_reserve_space"]))
        r_ts2 = QRectF(inner2.left(), r_ts1.bottom() + 1.0, inner2.width(), rows2[1])
        self._draw_row(
            p, r_ts2, "Üst alan rezervasyonu", "Pencereler üst şeridin altına girmesin",
            checked=top_res_on, kind="toggle_top_strip", extra="top_strip_reserve_space",
        )
        self._paint_separator(p, inner2.left(), r_ts2.bottom(), inner2.width())
        hide_tb = bool(self.working_settings.get("hide_taskbar", False))
        r3 = QRectF(inner2.left(), r_ts2.bottom() + 1.0, inner2.width(), rows2[2])
        self._draw_row(
            p, r3, "Görev çubuğunu gizle", "Windows görev çubuğunu otomatik gizle",
            checked=hide_tb, kind="toggle_setting", extra="hide_taskbar",
        )
        self._paint_separator(p, inner2.left(), r3.bottom(), inner2.width())
        reserve_sp = bool(self.working_settings.get("reserve_space", True))
        r4 = QRectF(inner2.left(), r3.bottom() + 1.0, inner2.width(), rows2[3])
        self._draw_row(
            p, r4, "Ekran alanını ayır", "Pencereler şeridin altına girmesin",
            checked=reserve_sp, kind="toggle_setting", extra="reserve_space",
        )
        self._paint_separator(p, inner2.left(), r4.bottom(), inner2.width())
        intelli_h = bool(self.working_settings.get("intelli_hide", False))
        r5 = QRectF(inner2.left(), r4.bottom() + 1.0, inner2.width(), rows2[4])
        self._draw_row(
            p, r5, "Intelli-Hide (akıllı gizleme)", "Pencere çakıştığında dock'u aşağı kaydır",
            checked=intelli_h, kind="toggle_setting", extra="intelli_hide",
        )

        # Kart 3: Odak profili (DockFlow)
        y += card2_h + 4.0
        cur_focus = str(self.working_settings.get("focus_profile", "work"))
        seg_card_h = 54.0
        inner3 = ps.draw_card(p, QRectF(x, y, w, seg_card_h), "Odak profili (DockFlow)")
        seg_bar = QRectF(inner3.left(), inner3.top(), inner3.width(), 26.0)
        p.setPen(QPen(ps.TILE_BORDER, 1.0))
        p.setBrush(QColor(16, 22, 30))
        p.drawPath(ps.rounded(seg_bar.adjusted(0.5, 0.5, -0.5, -0.5), 9.0))

        focus_opts = [
            ("work", "İş & Rapor"),
            ("coding", "Kodlama"),
            ("cinema", "Sinema / Dinlenme"),
        ]
        seg_w = seg_bar.width() / len(focus_opts)
        f_seg = ps.font(10.5, QFont.Weight.DemiBold)
        fm_seg = QFontMetricsF(f_seg)
        p.setFont(f_seg)
        for idx, (f_id, f_title) in enumerate(focus_opts):
            rf = QRectF(seg_bar.left() + idx * seg_w, seg_bar.top(), seg_w, seg_bar.height())
            pill = rf.adjusted(2.5, 2.5, -2.5, -2.5)
            is_act = (cur_focus == f_id)
            is_hov = self._hover_item_key == f"toggle_focus:{f_id}"
            if is_act:
                pill_grad = QLinearGradient(pill.left(), pill.top(), pill.right(), pill.bottom())
                pill_grad.setColorAt(0.0, ps.ACCENT.darker(135))
                pill_grad.setColorAt(1.0, ps.ACCENT.darker(165))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pill_grad)
                p.drawPath(ps.rounded(pill, 6.5))
                p.setPen(QPen(QColor(255, 255, 255, 44), 1.0))
                p.drawLine(QPointF(pill.left() + 6.5, pill.top() + 0.8), QPointF(pill.right() - 6.5, pill.top() + 0.8))
                p.setPen(ps.TEXT)
            elif is_hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ps.BUTTON_BG)
                p.drawPath(ps.rounded(pill, 6.5))
                p.setPen(ps.TEXT_BODY)
            else:
                p.setPen(ps.TEXT_MUTED)
            elided_focus = fm_seg.elidedText(f_title, Qt.TextElideMode.ElideRight, max(12.0, pill.width() - 8.0))
            p.drawText(rf, Qt.AlignmentFlag.AlignCenter, elided_focus)
            self._content_hit_boxes.append((rf, "toggle_focus", f_id))

    # -------------------------------------------------------------- Kartlar
    def _paint_cards(self, p: QPainter, x: float, y: float, w: float, max_h: float = 360.0) -> None:
        row_h = 44.0
        rows1 = [row_h] * len(CARD_DEFS)
        card1_h = self._card_height(rows1)
        rows2 = [row_h] * len(TOOL_DEFS)
        card2_h = self._card_height(rows2)
        total_h = card1_h + ps.GAP + card2_h
        self._cards_view_h = max_h
        self._cards_total_h = total_h

        min_offset = min(0.0, max_h - total_h)
        self._scroll_offset_y = max(min_offset, min(0.0, self._scroll_offset_y))

        has_scroll = total_h > max_h + 1.0
        card_w = w - 8.0 if has_scroll else w

        clip_rect = QRectF(x, y, w, max_h)
        hit_clip = clip_rect if self._scroll_offset_y < -0.5 else None
        p.save()
        p.setClipRect(clip_rect)
        cy = y + self._scroll_offset_y

        inner = ps.draw_card(p, QRectF(x, cy, card_w, card1_h), "Gösterilecek kartlar")
        ry = inner.top()
        for idx, (key, title, subtitle) in enumerate(CARD_DEFS):
            rect = QRectF(inner.left(), ry, inner.width(), row_h)
            self._draw_row(
                p, rect, title, subtitle,
                checked=self._card_checked(key), kind="toggle_card", extra=key,
                clip_rect=hit_clip,
            )
            if idx < len(CARD_DEFS) - 1:
                self._paint_separator(p, inner.left(), rect.bottom(), inner.width())
            ry += row_h + 1.0

        cy += card1_h + ps.GAP
        inner2 = ps.draw_card(p, QRectF(x, cy, card_w, card2_h), "Akıllı araçlar")
        ry2 = inner2.top()
        for idx, (key, title, subtitle) in enumerate(TOOL_DEFS):
            rect = QRectF(inner2.left(), ry2, inner2.width(), row_h)
            if key == "keyboard_shortcuts":
                val = resolve_keyboard_shortcuts(self.working_settings)
            else:
                def_val = SETTING_DEFAULTS.get(key, True)
                val = bool(self.working_settings.get(key, def_val))
            self._draw_row(
                p, rect, title, subtitle,
                checked=val, kind="toggle_setting", extra=key,
                clip_rect=hit_clip,
            )
            if idx < len(TOOL_DEFS) - 1:
                self._paint_separator(p, inner2.left(), rect.bottom(), inner2.width())
            ry2 += row_h + 1.0

        if has_scroll:
            max_scr = total_h - max_h
            thumb_h = max(24.0, max_h * (max_h / total_h))
            thumb_y = y + (-self._scroll_offset_y / max_scr) * (max_h - thumb_h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 65))
            p.drawPath(ps.rounded(QRectF(x + w - 4.0, thumb_y, 3.0, thumb_h), 1.5))

        p.restore()

    # ------------------------------------------------------------ Dosya rafı
    def _paint_shelf(self, p: QPainter, x: float, y: float, w: float) -> None:
        row_h = 40.0
        rows1 = [row_h] * len(SHELF_PRIMARY_DEFS)
        card1_h = self._card_height(rows1)
        inner1 = ps.draw_card(p, QRectF(x, y, w, card1_h), "Dosya rafı ve etkileşim")
        ry1 = inner1.top()
        for idx, (key, title, subtitle) in enumerate(SHELF_PRIMARY_DEFS):
            rect = QRectF(inner1.left(), ry1, inner1.width(), row_h)
            def_val = SETTING_DEFAULTS.get(key, False)
            val = bool(self.working_settings.get(key, def_val))
            self._draw_row(
                p, rect, title, subtitle,
                checked=val, kind="toggle_setting", extra=key,
            )
            if idx < len(SHELF_PRIMARY_DEFS) - 1:
                self._paint_separator(p, inner1.left(), rect.bottom(), inner1.width())
            ry1 += row_h + 1.0

        y += card1_h + 10.0
        rows2 = [row_h] * len(SHELF_AUTO_DEFS)
        card2_h = self._card_height(rows2)
        inner2 = ps.draw_card(p, QRectF(x, y, w, card2_h), "Otomatik alma ve bildirimler")
        ry2 = inner2.top()
        for idx, (key, title, subtitle) in enumerate(SHELF_AUTO_DEFS):
            rect = QRectF(inner2.left(), ry2, inner2.width(), row_h)
            def_val = SETTING_DEFAULTS.get(key, False)
            val = bool(self.working_settings.get(key, def_val))
            self._draw_row(
                p, rect, title, subtitle,
                checked=val, kind="toggle_setting", extra=key,
            )
            if idx < len(SHELF_AUTO_DEFS) - 1:
                self._paint_separator(p, inner2.left(), rect.bottom(), inner2.width())
            ry2 += row_h + 1.0

    # ------------------------------------------------------------------ Pano
    def _paint_clipboard(self, p: QPainter, x: float, y: float, w: float) -> None:
        row_h = 40.0
        cap_h = 34.0
        rows1 = [row_h] * len(CLIPBOARD_PRIMARY_DEFS) + [cap_h]
        card1_h = self._card_height(rows1)
        inner1 = ps.draw_card(p, QRectF(x, y, w, card1_h), "Genel ve kısayol")
        ry1 = inner1.top()
        for key, title, subtitle in CLIPBOARD_PRIMARY_DEFS:
            rect = QRectF(inner1.left(), ry1, inner1.width(), row_h)
            def_val = SETTING_DEFAULTS.get(key, False)
            val = bool(self.working_settings.get(key, def_val))
            self._draw_row(
                p, rect, title, subtitle,
                checked=val, kind="toggle_setting", extra=key,
            )
            self._paint_separator(p, inner1.left(), rect.bottom(), inner1.width())
            ry1 += row_h + 1.0

        # Kapasite satırı: 50 / 100 / 200 / 500
        cap_row = QRectF(inner1.left(), ry1, inner1.width(), cap_h)
        try:
            cur_cap = int(self.working_settings.get("clipboard_max_items", CLIPBOARD_MAX_ITEMS_DEFAULT))
        except (TypeError, ValueError):
            cur_cap = CLIPBOARD_MAX_ITEMS_DEFAULT
        if cur_cap not in CLIPBOARD_MAX_ITEMS_OPTIONS:
            cur_cap = CLIPBOARD_MAX_ITEMS_DEFAULT

        lbl_x = cap_row.left() + 10.0
        seg_w_total = 196.0
        seg_bar = QRectF(
            cap_row.right() - 10.0 - seg_w_total,
            cap_row.center().y() - 12.0,
            seg_w_total,
            24.0,
        )
        lbl_w = max(40.0, seg_bar.left() - lbl_x - 8.0)
        p.setFont(ps.f_body())
        p.setPen(ps.TEXT)
        p.drawText(
            QRectF(lbl_x, cap_row.top(), lbl_w, cap_row.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Geçmiş kapasitesi",
        )

        p.setPen(QPen(ps.TILE_BORDER, 1.0))
        p.setBrush(QColor(16, 22, 30))
        p.drawPath(ps.rounded(seg_bar.adjusted(0.5, 0.5, -0.5, -0.5), 8.0))
        opt_w = seg_bar.width() / len(CLIPBOARD_MAX_ITEMS_OPTIONS)
        f_cap = ps.font(10.5, QFont.Weight.DemiBold, tabular=True)
        p.setFont(f_cap)
        for idx, cap_val in enumerate(CLIPBOARD_MAX_ITEMS_OPTIONS):
            rf = QRectF(seg_bar.left() + idx * opt_w, seg_bar.top(), opt_w, seg_bar.height())
            pill = rf.adjusted(2.0, 2.0, -2.0, -2.0)
            is_act = cur_cap == cap_val
            is_hov = self._hover_item_key == f"set_clipboard_max_items:{cap_val}"
            if is_act:
                pill_grad = QLinearGradient(pill.left(), pill.top(), pill.right(), pill.bottom())
                pill_grad.setColorAt(0.0, ps.ACCENT.darker(135))
                pill_grad.setColorAt(1.0, ps.ACCENT.darker(165))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pill_grad)
                p.drawPath(ps.rounded(pill, 6.0))
                p.setPen(ps.TEXT)
            elif is_hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(ps.BUTTON_BG)
                p.drawPath(ps.rounded(pill, 6.0))
                p.setPen(ps.TEXT_BODY)
            else:
                p.setPen(ps.TEXT_MUTED)
            p.drawText(rf, Qt.AlignmentFlag.AlignCenter, str(cap_val))
            self._toggle_checked[f"set_clipboard_max_items:{cap_val}"] = is_act
            self._content_hit_boxes.append((rf, "set_clipboard_max_items", cap_val))

        # Kart 2: Gizlilik ve dışlama
        y += card1_h + 10.0
        excl_row_h = 56.0
        rows2 = [row_h, excl_row_h]
        card2_h = self._card_height(rows2)
        inner2 = ps.draw_card(p, QRectF(x, y, w, card2_h), "Gizlilik ve dışlama")
        r_pw = QRectF(inner2.left(), inner2.top(), inner2.width(), row_h)
        pw_val = bool(
            self.working_settings.get(
                "clipboard_exclude_password_managers",
                SETTING_DEFAULTS["clipboard_exclude_password_managers"],
            )
        )
        self._draw_row(
            p,
            r_pw,
            "Parola yöneticilerini hariç tut",
            "1Password, Bitwarden, KeePass, LastPass, Dashlane vb.",
            checked=pw_val,
            kind="toggle_setting",
            extra="clipboard_exclude_password_managers",
        )
        self._paint_separator(p, inner2.left(), r_pw.bottom(), inner2.width())

        # Dışlanan uygulamalar (virgülle exe) giriş alanı
        r_ex = QRectF(inner2.left(), r_pw.bottom() + 1.0, inner2.width(), excl_row_h)
        p.setFont(ps.f_body())
        p.setPen(ps.TEXT)
        p.drawText(
            QRectF(r_ex.left() + 10.0, r_ex.top() + 5.0, 210.0, 17.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Dışlanan uygulamalar",
        )
        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_MUTED)
        p.drawText(
            QRectF(r_ex.right() - 150.0, r_ex.top() + 5.0, 140.0, 17.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            "virgülle exe adı",
        )

        inp_r = QRectF(r_ex.left() + 10.0, r_ex.top() + 26.0, r_ex.width() - 20.0, 28.0)
        self._excluded_input_rect = QRectF(inp_r)
        inp_hov = self._hover_item_key == "focus_clipboard_excluded:input"
        border_col = ps.ACCENT if self._excluded_input_focused else (ps.TEXT_MUTED if inp_hov else ps.TILE_BORDER)
        p.setPen(QPen(border_col, 1.3 if self._excluded_input_focused else 1.0))
        p.setBrush(QColor(16, 22, 30))
        p.drawPath(ps.rounded(inp_r.adjusted(0.5, 0.5, -0.5, -0.5), 7.0))

        raw_val = str(self.working_settings.get("clipboard_excluded_apps", CLIPBOARD_EXCLUDED_APPS_DEFAULT) or "")
        text_box = inp_r.adjusted(10.0, 0.0, -10.0, 0.0)
        f_inp = ps.font(11.0, QFont.Weight.Normal)
        fm_inp = QFontMetricsF(f_inp)
        p.setFont(f_inp)
        if raw_val:
            shown = fm_inp.elidedText(raw_val, Qt.TextElideMode.ElideLeft, max(10.0, text_box.width() - 4.0))
            if self._excluded_select_all and self._excluded_input_focused:
                sel_w = min(text_box.width(), fm_inp.horizontalAdvance(shown) + 2.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(ps.ACCENT.red(), ps.ACCENT.green(), ps.ACCENT.blue(), 68))
                p.drawRoundedRect(QRectF(text_box.left(), inp_r.top() + 5.0, sel_w, inp_r.height() - 10.0), 3.0, 3.0)
            p.setPen(ps.TEXT)
            p.drawText(text_box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, shown)
            if self._excluded_input_focused and not self._excluded_select_all:
                cx_caret = min(text_box.right() - 1.0, text_box.left() + fm_inp.horizontalAdvance(shown) + 1.5)
                p.setPen(QPen(ps.ACCENT, 1.3))
                p.drawLine(QPointF(cx_caret, inp_r.top() + 6.0), QPointF(cx_caret, inp_r.bottom() - 6.0))
        else:
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                text_box,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_inp.elidedText("örn. mstsc.exe, gizli.exe", Qt.TextElideMode.ElideRight, max(10.0, text_box.width())),
            )
            if self._excluded_input_focused:
                p.setPen(QPen(ps.ACCENT, 1.3))
                p.drawLine(QPointF(text_box.left() + 1.0, inp_r.top() + 6.0), QPointF(text_box.left() + 1.0, inp_r.bottom() - 6.0))
        self._content_hit_boxes.append((inp_r, "focus_clipboard_excluded", "input"))

        # Alt eylem satırı: Geçmişi temizle (iğneliler kalır)
        y += card2_h + 12.0
        btn_txt = "Geçmişi temizle (iğneliler kalır)"
        f_btn = ps.font(11.5, QFont.Weight.Medium)
        fm_btn = QFontMetricsF(f_btn)
        btn_w = min(w, max(232.0, fm_btn.horizontalAdvance(btn_txt) + 46.0))
        btn_rect = QRectF(x, y, btn_w, 34.0)
        hov_clear = self._hover_item_key == "clear_clipboard:btn"
        p.setPen(QPen(QColor(255, 69, 58, 128) if hov_clear else ps.BUTTON_BORDER, 1.0))
        p.setBrush(QColor(255, 69, 58, 36) if hov_clear else ps.BUTTON_BG)
        p.drawPath(ps.rounded(btn_rect.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))

        fg = QColor("#FF8D86") if hov_clear else ps.TEXT_BTN
        txt_w = fm_btn.horizontalAdvance(btn_txt)
        gw, gh, gap = 12.0, 12.0, 8.0
        sx = btn_rect.left() + (btn_rect.width() - (gw + gap + txt_w)) / 2.0
        sy = btn_rect.center().y() - gh / 2.0

        # Temiz çöp kutusu vektör simgesi
        p.save()
        p.setPen(QPen(fg, 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(sx + 1.0, sy + 2.8), QPointF(sx + gw - 1.0, sy + 2.8))
        p.drawLine(QPointF(sx + 4.0, sy + 1.0), QPointF(sx + gw - 4.0, sy + 1.0))
        p.drawRoundedRect(QRectF(sx + 2.2, sy + 2.8, gw - 4.4, gh - 3.6), 1.4, 1.4)
        p.restore()

        p.setFont(f_btn)
        p.setPen(fg)
        p.drawText(
            QRectF(sx + gw + gap, btn_rect.top(), txt_w + 4.0, btn_rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            btn_txt,
        )
        self._content_hit_boxes.append((btn_rect, "clear_clipboard", "btn"))

        if self._clip_cleared_note:
            note_x = btn_rect.right() + 12.0
            note_w = max(0.0, (x + w) - note_x)
            if note_w >= 60.0:
                p.setFont(ps.font(11.0, QFont.Weight.DemiBold))
                p.setPen(ps.OK)
                p.drawText(
                    QRectF(note_x, btn_rect.top(), note_w, btn_rect.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    "Temizlendi ✓",
                )

    # --------------------------------------------------- Sabitlenen uygulamalar
    def _paint_pinned(self, p: QPainter, x: float, y: float, w: float, max_h: float) -> None:
        pins = self.working_settings.get("pinned", [])
        add_rect = QRectF(x, y, w, 32)
        self._paint_pin_button(p, add_rect, "+  Uygulama ekle", "add_pin", None)
        y += 40
        max_h -= 40
        row_h = 44.0
        gap = 1.0
        content_h = len(pins) * (row_h + gap) - gap if pins else 0.0
        needed = ps.CARD_PAD * 2 + 15.0 + ps.CARD_GAP + max(44.0, content_h)
        card_h = min(max_h, max(120.0, needed))
        inner = ps.draw_card(
            p, QRectF(x, y, w, card_h), f"Sabitlenen uygulamalar ({len(pins)})"
        )
        self._pinned_inner_h = inner.height()
        self._pinned_content_h = content_h

        if not pins:
            p.setFont(ps.f_small())
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                QRectF(inner.left(), inner.top(), inner.width(), inner.height()),
                Qt.AlignmentFlag.AlignCenter,
                "Henüz sabitlenmiş bir uygulama yok.",
            )
            return

        has_scroll = content_h > inner.height() + 1.0
        min_offset = min(0.0, inner.height() - content_h)
        self._scroll_offset_y = max(min_offset, min(0.0, self._scroll_offset_y))

        p.save()
        p.setClipRect(inner)
        cur_y = inner.top() + self._scroll_offset_y
        for idx, item in enumerate(pins):
            if not isinstance(item, dict):
                cur_y += row_h + gap
                continue
            if cur_y + row_h >= inner.top() and cur_y <= inner.bottom():
                r_row = QRectF(inner.left(), cur_y, inner.width(), row_h)
                key = f"remove_pin:{idx}"
                hovered = self._hover_item_key == key
                if hovered:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(ps.BUTTON_BG)
                    p.drawPath(ps.rounded(r_row.adjusted(0.0, 1.0, 0.0, -1.0), ps.R_BUTTON))

                name = str(item.get("name") or "Uygulama")
                exe = str(item.get("path") or item.get("exe") or "")

                icon_rect = QRectF(inner.left() + 9.0, cur_y + (row_h - 24.0) / 2.0, 24.0, 24.0)
                drawn = False
                if exe:
                    try:
                        pix = winapi.app_icon(exe, 32)
                        if isinstance(pix, QPixmap) and not pix.isNull():
                            theme.draw_icon_crisp(p, pix, icon_rect)
                            drawn = True
                    except Exception:
                        drawn = False
                if not drawn:
                    box = icon_rect.adjusted(0.5, 0.5, -0.5, -0.5)
                    m_grad = QLinearGradient(box.left(), box.top(), box.left(), box.bottom())
                    m_grad.setColorAt(0.0, QColor("#243246"))
                    m_grad.setColorAt(1.0, QColor("#182230"))
                    p.setPen(QPen(QColor(110, 168, 254, 72), 1.0))
                    p.setBrush(m_grad)
                    p.drawPath(ps.rounded(box, 6.5))
                    p.setFont(ps.font(10.5, QFont.Weight.DemiBold))
                    p.setPen(ps.ACCENT)
                    p.drawText(icon_rect, Qt.AlignmentFlag.AlignCenter, name[:1].upper())

                btn_w = 58.0
                btn_h = 24.0
                btn_right_pad = 10.0 if has_scroll else 8.0
                btn_rect = QRectF(inner.right() - btn_w - btn_right_pad, cur_y + (row_h - btn_h) / 2.0, btn_w, btn_h)

                text_left = icon_rect.right() + 9.0
                text_w = max(10.0, btn_rect.left() - 80.0 - text_left)
                for delta, label, offset in ((-1, "↑", 72), (1, "↓", 36)):
                    arrow = QRectF(btn_rect.left() - offset, btn_rect.top(), 32, btn_h)
                    self._paint_pin_button(p, arrow, label, "move_pin", (idx, delta),
                                           enabled=0 <= idx + delta < len(pins), clip=inner)
                p.setFont(ps.f_body())
                p.setPen(ps.TEXT)
                fm_name = QFontMetricsF(p.font())
                p.drawText(
                    QRectF(text_left, cur_y + 5.0, text_w, 18.0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    fm_name.elidedText(name, Qt.TextElideMode.ElideRight, text_w),
                )
                p.setFont(ps.f_small())
                p.setPen(ps.TEXT_MUTED)
                fm_path = QFontMetricsF(p.font())
                p.drawText(
                    QRectF(text_left, cur_y + 23.0, text_w, 16.0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    fm_path.elidedText(exe or "—", Qt.TextElideMode.ElideMiddle, text_w),
                )

                p.setPen(QPen(QColor(255, 69, 58, 110) if hovered else ps.BUTTON_BORDER, 1.0))
                p.setBrush(QColor(255, 69, 58, 34) if hovered else ps.BUTTON_BG)
                p.drawPath(ps.rounded(btn_rect.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))
                p.setFont(ps.font(11.0, QFont.Weight.Medium))
                p.setPen(QColor("#FF8D86") if hovered else ps.TEXT_BTN)
                p.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, "Kaldır")

                btn_hit = btn_rect.intersected(inner)
                if btn_hit.isValid() and btn_hit.width() > 0.0 and btn_hit.height() > 0.0:
                    self._content_hit_boxes.append((btn_hit, "remove_pin", idx))

            if idx < len(pins) - 1:
                self._paint_separator(p, inner.left(), cur_y + row_h, inner.width())
            cur_y += row_h + gap

        if has_scroll:
            max_scr = content_h - inner.height()
            thumb_h = max(24.0, inner.height() * (inner.height() / content_h))
            thumb_y = inner.top() + (-self._scroll_offset_y / max_scr) * (inner.height() - thumb_h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 65))
            p.drawPath(ps.rounded(QRectF(inner.right() - 3.0, thumb_y, 3.0, thumb_h), 1.5))

        p.restore()

    def _paint_pin_button(self, p, rect, label, kind, extra, *, enabled=True, clip=None):
        hovered = self._hover_item_key == f"{kind}:{extra}"
        p.setPen(QPen(ps.BUTTON_BORDER, 1))
        p.setBrush(ps.BUTTON_HOVER if hovered and enabled else ps.BUTTON_BG)
        p.drawPath(ps.rounded(rect, ps.R_BUTTON))
        p.setFont(ps.f_body())
        p.setPen(ps.TEXT_BTN if enabled else ps.TEXT_MUTED)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        hit = rect.intersected(clip) if clip is not None else rect
        if enabled and not hit.isEmpty():
            self._content_hit_boxes.append((hit, kind, extra))

    # ------------------------------------------------------------- Uyarılar
    def _paint_alerts(self, p: QPainter, x: float, y: float, w: float) -> None:
        rows = [52.0, 52.0]
        card_h = self._card_height(rows)
        inner = ps.draw_card(p, QRectF(x, y, w, card_h), "Sistem ve kullanım bildirimleri")
        alerts_enabled = bool(self.working_settings.get("alerts_enabled", True))
        notif_center_enabled = bool(self.working_settings.get("notification_center_enabled", True))
        rect1 = QRectF(inner.left(), inner.top(), inner.width(), rows[0])
        self._draw_row(
            p, rect1, "Uyarıları etkinleştir",
            "Kota, döviz ve bellek uyarıları",
            checked=alerts_enabled, kind="toggle_setting", extra="alerts_enabled", icon_kind="bell",
        )
        self._paint_separator(p, inner.left(), rect1.bottom(), inner.width())
        rect2 = QRectF(inner.left(), rect1.bottom() + 1.0, inner.width(), rows[1])
        self._draw_row(
            p, rect2, "Bildirim merkezi",
            "Şeritte zil simgesi ve bildirim geçmişi paneli",
            checked=notif_center_enabled, kind="toggle_setting", extra="notification_center_enabled", icon_kind="bell",
        )

    # ----------------------------------------------------------- Performans
    def _paint_performance(self, p: QPainter, x: float, y: float, w: float) -> None:
        texts = self.performance_strings()

        card1_h = ps.CARD_PAD * 2 + 15.0 + ps.CARD_GAP + 72.0
        inner = ps.draw_card(p, QRectF(x, y, w, card1_h), "Arayüz donmaları")
        status = texts["status"]
        tile_gap = 10.0
        tile_w = (inner.width() - tile_gap) / 2.0
        tile_h = 52.0 if status else 70.0
        tile1 = QRectF(inner.left(), inner.top(), tile_w, tile_h)
        tile2 = QRectF(inner.left() + tile_w + tile_gap, inner.top(), tile_w, tile_h)

        for tile in (tile1, tile2):
            p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
            p.setBrush(QColor(16, 22, 30, 150))
            p.drawPath(ps.rounded(tile.adjusted(0.5, 0.5, -0.5, -0.5), 8.0))

        f_label = ps.f_small()
        f_num = ps.font(22.0 if status else 24.0, QFont.Weight.Bold, tabular=True)

        p.setFont(f_label)
        p.setPen(ps.TEXT_MUTED)
        lbl_top = 6.0 if status else 9.0
        p.drawText(
            QRectF(tile1.left() + 10.0, tile1.top() + lbl_top, tile1.width() - 20.0, 14.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Bu oturumda",
        )
        p.drawText(
            QRectF(tile2.left() + 10.0, tile2.top() + lbl_top, tile2.width() - 20.0, 14.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "En uzun",
        )

        count = texts["count"]
        worst = texts["worst"]
        num_top = 20.0 if status else 26.0
        num_h = 28.0 if status else 34.0
        p.setFont(f_num)
        p.setPen(ps.TEXT)
        p.drawText(
            QRectF(tile1.left() + 10.0, tile1.top() + num_top, tile1.width() - 20.0, num_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            count,
        )
        if self._stats_ok and self._stats is not None and int(self._stats["count"]) > 0:
            worst_col = stall_color(int(self._stats["worst_ms"]))
        else:
            worst_col = ps.TEXT_LABEL
        p.setPen(worst_col)
        p.drawText(
            QRectF(tile2.left() + 10.0, tile2.top() + num_top, tile2.width() - 20.0, num_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            worst,
        )

        if status:
            dot_col = ps.OK if (self._stats_ok and self._stats is not None and int(self._stats["count"]) == 0) else ps.TEXT_MUTED
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot_col)
            p.drawEllipse(QPointF(inner.left() + 4.0, inner.top() + 64.0), 2.5, 2.5)
            p.setFont(f_label)
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                QRectF(inner.left() + 12.0, inner.top() + 56.0, inner.width() - 12.0, 16.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                status,
            )

        y += card1_h + ps.GAP

        rows = self.performance_rows()
        if rows:
            rows_h = len(rows) * STALL_ROW_H + (len(rows) - 1)
        else:
            rows_h = 18.0
        card2_h = ps.CARD_PAD * 2 + 15.0 + ps.CARD_GAP + rows_h
        right = f"son {len(rows)}" if rows else None
        inner2 = ps.draw_card(p, QRectF(x, y, w, card2_h), "Son donmalar", right)

        if not self._stats_ok:
            p.setFont(ps.f_small())
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                QRectF(inner2.left(), inner2.top(), inner2.width(), 18.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                "—",
            )
        elif not rows:
            p.setFont(ps.f_small())
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                QRectF(inner2.left(), inner2.top(), inner2.width(), 18.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                "Kayıt yok",
            )
        else:
            ry = inner2.top()
            for idx, row in enumerate(rows):
                r_row = QRectF(inner2.left(), ry, inner2.width(), STALL_ROW_H)
                time_w = 58.0
                ms_w = 66.0

                p.setFont(ps.f_small())
                p.setPen(ps.TEXT_MUTED)
                p.drawText(
                    QRectF(r_row.left(), r_row.top(), time_w, r_row.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    row["time"],
                )

                p.setFont(ps.font(11.5, QFont.Weight.Medium, tabular=True))
                p.setPen(row["color"])
                p.drawText(
                    QRectF(r_row.left() + time_w + 2.0, r_row.top(), ms_w, r_row.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    row["ms_text"],
                )

                top_left = r_row.left() + time_w + 2.0 + ms_w + 6.0
                top_w = max(10.0, r_row.right() - top_left)
                p.setFont(ps.f_small())
                p.setPen(ps.TEXT_MUTED)
                fm_top = QFontMetricsF(p.font())
                p.drawText(
                    QRectF(top_left, r_row.top(), top_w, r_row.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    fm_top.elidedText(str(row["top"]), Qt.TextElideMode.ElideMiddle, top_w),
                )

                if idx < len(rows) - 1:
                    self._paint_separator(p, inner2.left(), r_row.bottom() - 0.5, inner2.width())
                ry += STALL_ROW_H + 1.0

        y += card2_h + 8.0
        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_MUTED)
        fm_note = QFontMetricsF(p.font())
        p.drawText(
            QRectF(x, y, w, 16.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_note.elidedText(STALL_NOTE, Qt.TextElideMode.ElideRight, w),
        )

    # ------------------------------------------------------------- Hakkında
    def _paint_about(self, p: QPainter, x: float, y: float, w: float) -> None:
        card_h = 148.0
        inner = ps.draw_card(p, QRectF(x, y, w, card_h), "Uygulama bilgisi")

        _draw_brand_emblem(p, QRectF(inner.left(), inner.top() + 2.0, 32.0, 32.0))
        title_x = inner.left() + 42.0
        title_w = max(20.0, inner.right() - title_x)

        p.setFont(ps.font(13.5, QFont.Weight.DemiBold))
        p.setPen(ps.TEXT)
        p.drawText(
            QRectF(title_x, inner.top(), title_w, 19.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Şerit Dock",
        )

        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_MUTED)
        p.drawText(
            QRectF(title_x, inner.top() + 19.0, title_w, 16.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Windows 11 için görev çubuğu ve bilgi şeridi",
        )

        p.setPen(QPen(ps.FOOTER_LINE, 1.0))
        p.drawLine(
            QPointF(inner.left(), inner.top() + 46.0),
            QPointF(inner.right(), inner.top() + 46.0),
        )

        label_w = 62.0
        row1_y = inner.top() + 55.0
        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_MUTED)
        p.drawText(
            QRectF(inner.left(), row1_y, label_w, 20.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Sürüm",
        )
        f_ver = ps.font(10.5, QFont.Weight.DemiBold, tabular=True)
        fm_ver = QFontMetricsF(f_ver)
        ver_str = str(self._git_ver or "—")
        pill_w = min(inner.width() - label_w, fm_ver.horizontalAdvance(ver_str) + 16.0)
        pill_r = QRectF(inner.left() + label_w, row1_y + 1.0, pill_w, 18.0)
        p.setPen(QPen(QColor(110, 168, 254, 65), 1.0))
        p.setBrush(QColor(110, 168, 254, 24))
        p.drawPath(ps.rounded(pill_r.adjusted(0.5, 0.5, -0.5, -0.5), 9.0))
        p.setFont(f_ver)
        p.setPen(ps.ACCENT)
        elided_ver = fm_ver.elidedText(ver_str, Qt.TextElideMode.ElideRight, max(10.0, pill_w - 12.0))
        p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, elided_ver)

        row2_y = row1_y + 24.0
        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_MUTED)
        p.drawText(
            QRectF(inner.left(), row2_y, label_w, 18.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Günlük",
        )
        log_str = str(get_log_path())
        avail = max(10.0, inner.width() - label_w)
        fm_log = QFontMetricsF(ps.f_small())
        p.setPen(ps.TEXT_BODY)
        p.drawText(
            QRectF(inner.left() + label_w, row2_y, avail, 18.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_log.elidedText(log_str, Qt.TextElideMode.ElideMiddle, avail),
        )

        y += card_h + 14.0
        btn_rect = QRectF(x, y, 166.0, 32.0)
        hovered = self._hover_item_key == "open_logs:btn"
        p.setPen(QPen(ps.BUTTON_BORDER, 1.0))
        p.setBrush(ps.BUTTON_HOVER if hovered else ps.BUTTON_BG)
        p.drawPath(ps.rounded(btn_rect.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))

        f_btn = ps.font(11.5, QFont.Weight.Medium)
        fm_btn = QFontMetricsF(f_btn)
        btn_txt = "Log klasörünü aç"
        txt_w = fm_btn.horizontalAdvance(btn_txt)
        gw, gh, gap = 13.0, 11.0, 7.0
        sx = btn_rect.left() + (btn_rect.width() - (gw + gap + txt_w)) / 2.0
        sy = btn_rect.center().y() - gh / 2.0
        fg = ps.TEXT if hovered else ps.TEXT_BTN

        p.save()
        p.setPen(QPen(fg, 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        folder = QPainterPath()
        folder.moveTo(sx + 1.0, sy + 2.0)
        folder.lineTo(sx + 5.2, sy + 2.0)
        folder.lineTo(sx + 6.6, sy + 3.6)
        folder.lineTo(sx + gw - 1.0, sy + 3.6)
        folder.lineTo(sx + gw - 1.0, sy + gh - 1.0)
        folder.lineTo(sx + 1.0, sy + gh - 1.0)
        folder.closeSubpath()
        p.drawPath(folder)
        p.restore()

        p.setFont(f_btn)
        p.setPen(fg)
        p.drawText(
            QRectF(sx + gw + gap, btn_rect.top(), txt_w + 2.0, btn_rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            btn_txt,
        )
        self._content_hit_boxes.append((btn_rect, "open_logs", "btn"))


def open_settings(
    settings: dict,
    on_apply: Callable[[dict], None],
    parent: Optional[QWidget] = None,
    *,
    stats_provider: Optional[Callable[[], dict]] = None,
    on_preview: Optional[Callable[[dict], None]] = None,
    on_revert: Optional[Callable[[dict], None]] = None,
    on_clear_clipboard: Optional[Callable[[], Any]] = None,
) -> SettingsWindow:
    """Pencereyi oluşturur ve ortak panel hareketiyle gösterir; diske yazmaz."""
    win = SettingsWindow(
        settings=settings,
        on_apply=on_apply,
        parent=parent,
        stats_provider=stats_provider,
        on_preview=on_preview,
        on_revert=on_revert,
        on_clear_clipboard=on_clear_clipboard,
    )
    win.show_for()
    return win
