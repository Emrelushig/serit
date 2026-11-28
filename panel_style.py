"""Şerit açılır panelleri için ortak görsel dil v2 — Yön A "Lumabar Disiplini" (27 Eki 2026, Personala onayladı).

Tek kaynak: tüm paneller (Claude, Sistem, Mail, Antigravity, Parlaklık, Ses, Pil/Hızlı Ayar)
renk, köşe, boşluk, yazı boyutları ve saf QPainter çizim yardımcılarını buradan alır.
Şartname: hermes/cache/scratch/serit-mockups/v18/A_ortak_dil.html ve B_pil_hizli_ayar.html.

Kurallar: panel tamamen opak (#141518), dış köşe 16, iç kart 12 (#1D1F24), düğme 8, rozet hap.
Eksik değerler (None) her zaman boş iz veya '—' olarak çizilir; uydurma sayı üretilmez.
"""
from __future__ import annotations

import math
import time
import weakref
from collections import OrderedDict
from typing import Callable, Optional, Tuple
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QTimer, Qt
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

# --- Yüzeyler -------------------------------------------------------------------------------
PANEL_BG = QColor(0x1B, 0x1C, 0x20)  # Grafit (24 Kas 2026); eski            # #161C24 derin slate-obsidian opak
PANEL_BORDER = QColor(255, 255, 255, 28)       # rgba(255,255,255,.11) belirgin saç teli
TILE_BG = QColor(0x25, 0x27, 0x2C)  # Grafit (24 Kas 2026); eski             # #1E2836 yükseltilmiş iç kart
CARD_BG = TILE_BG
TILE_BORDER = QColor(255, 255, 255, 24)        # rgba(255,255,255,.095)
CARD_BORDER = TILE_BORDER
TILE_HOVER = QColor(0x2D, 0x2F, 0x35)  # Grafit (24 Kas 2026); eski          # #253142 net hover yüzeyi
CARD_HOVER = TILE_HOVER
BUTTON_BG = QColor(255, 255, 255, 18)          # rgba(255,255,255,.07)
BUTTON_BORDER = QColor(255, 255, 255, 28)      # rgba(255,255,255,.11)
BUTTON_HOVER = QColor(255, 255, 255, 34)       # rgba(255,255,255,.13)
BUTTON_PRESS = QColor(255, 255, 255, 48)       # basılı düğme yüzeyi
CHIP_BG = QColor(255, 255, 255, 18)            # rgba(255,255,255,.07)
CHIP_BORDER = QColor(255, 255, 255, 26)        # rgba(255,255,255,.10)
FOOTER_LINE = QColor(255, 255, 255, 20)        # rgba(255,255,255,.08)

# --- Metin ----------------------------------------------------------------------------------
TEXT = QColor(255, 255, 255)
TEXT_BODY = QColor(255, 255, 255, 217)         # .85
TEXT_SLIDER = QColor(255, 255, 255, 230)       # .90
TEXT_CHIP = QColor(255, 255, 255, 166)         # .65
TEXT_BTN = QColor(255, 255, 255, 191)          # .75
TEXT_MUTED = QColor(255, 255, 255, 128)        # .50
TEXT_CLOSE = QColor(255, 255, 255, 115)        # .45
TEXT_LABEL = QColor(255, 255, 255, 122)        # .48 (BÜYÜK HARF bölüm etiketi / alt kaynak)
TEXT_META = QColor(255, 255, 255, 122)         # .48

# --- Anlamlı renkler ------------------------------------------------------------------------
# v24 (Personala: bar ile aynı iki renk): Claude turuncusu + tek mavi; turuncu/kırmızı yalnız uyarı, yeşil yalnız
# prizde/şarjda. Eski mor (#BF5AF2), açık mavi (#64D2FF), yeşil disk (#30D158) ve #0A84FF kalktı.
CLAUDE = QColor("#D97757")
CHATGPT = QColor("#10A37F")
ACCENT = QColor("#6EA8FE")
CODING = QColor("#9F8FEF")
CPU = QColor(ACCENT)
RAM = QColor(ACCENT)
DISK = QColor(ACCENT)
BRIGHT = QColor(255, 255, 255, 217)
BRIGHT_FILL = QColor("#F6C453")
SOUND = QColor(ACCENT)
WARN = QColor("#FF9F0A")
DANGER = QColor("#FF453A")
OK = QColor("#30D158")
FX_UP = QColor(OK)
FX_DOWN = QColor(DANGER)
FX_FLAT = QColor(TEXT_CHIP)
FOCUS_WORK = QColor(ACCENT)
FOCUS_CODING = QColor(CODING)
FOCUS_CINEMA = QColor(WARN)
BADGE_NEUTRAL_BG = QColor(CHIP_BG)
BADGE_NEUTRAL_TXT = QColor(TEXT_CHIP)
BADGE_STALE_BG = QColor(255, 159, 10, 45)
BADGE_STALE_TXT = QColor(WARN)
BADGE_ERR_BG = QColor(255, 69, 58, 51)
BADGE_ERR_TXT = QColor(DANGER)
BADGE_LIVE_BG = QColor(CHIP_BG)
BADGE_LIVE_TXT = QColor(TEXT_CHIP)
TRACK = QColor(255, 255, 255, 26)              # rgba(255,255,255,.10)
RING_TRACK = QColor(255, 255, 255, 20)         # rgba(255,255,255,.08)
SLIDER_TRACK = QColor(255, 255, 255, 31)       # rgba(255,255,255,.12)

# --- Ölçüler --------------------------------------------------------------------------------
R_PANEL = 16.0
R_TILE = 12.0
R_CARD = 12.0
R_BUTTON = 8.0
R_ICON_BOX = 6.0
R_CLOSE = 6.0
R_TOGGLE = 10.0
PAD = 16.0            # panel iç boşluğu
TILE_PAD = 13.0       # kart iç boşluğu (eski ad)
CARD_PAD = 13.0       # kart iç boşluğu (v2 ad)
CARD_GAP = 10.0       # kart içi öğeler arası boşluk
GAP = 12.0            # kartlar / bölümler arası dikey boşluk
HEADER_H = 32.0       # v2 standart başlık yüksekliği (32 px)
FOOTER_H = 32.0       # v2 standart alt bilgi yüksekliği (32 px)
ICON_BOX_SZ = 22.0
CLOSE_SZ = 24.0
SLIDER_TRACK_H = 8.0
SLIDER_KNOB_SZ = 15.0
RING_SZ = 64.0
RING_STROKE = 5.0
THIN_BAR_H = 6.0
PRESET_PILL_H = 28.0
TOGGLE_H = 38.0
ANCHOR_GAP = 8.0      # panel ile şerit arası

# 27 Eki 2026: tek sütunlu tüm paneller aynı genişlikte (kapsülde geçerken kenar oynamasın)
PANEL_W = 352
PANEL_W_WIDE = 436
PANEL_W_TODAY = 360
WIDTH = {"mail": PANEL_W, "claude": PANEL_W, "ag": PANEL_W, "sys": PANEL_W_WIDE,  # sys: sol kanat ortak genişliği (24 Kas 2026)
          "bright": PANEL_W, "vol": PANEL_W, "bat": PANEL_W, "tray": PANEL_W, "wx": PANEL_W, "fx": PANEL_W, "hermes": PANEL_W, "dikte": PANEL_W,
          "today": PANEL_W_TODAY, "shelf": PANEL_W, "clip": PANEL_W, "picker": PANEL_W, "notifications": PANEL_W}

FONT_FAMILY = "Segoe UI Variable Text"

# --- Hareket (tüm paneller aynı — Spec 3.5) --------------------------------------------------
ANIM_OPEN_MS = 180     # Spec 3.5 MOTION_POP_OPEN: saydamlık 0->1 + 6 px kayma, Fluent Decelerate
ANIM_CLOSE_MS = 120    # Spec 3.5 MOTION_POP_CLOSE: saydamlık 1->0 + 4 px aşağı, Fluent Accelerate
ANIM_OPEN_SLIDE = 6.0
ANIM_CLOSE_SLIDE = 4.0
ANIM_SWITCH_MS = 140   # Spec 3.5 MOTION_SWITCH: kapsülde güneş/hoparlör/pil arası geçiş

# --- Derinlik / Gölge (Spec 3.6 — Fluent 2 çift katman: Ambient + Key) -----------------------
ELEV_FLYOUT_AMBIENT_BLUR = 4.0
ELEV_FLYOUT_AMBIENT_ALPHA = 0x3D   # 61 (~%24)
ELEV_FLYOUT_KEY_BLUR = 16.0
ELEV_FLYOUT_KEY_OFFSET_Y = 6.0
ELEV_FLYOUT_KEY_ALPHA = 0x47       # 71 (~%28)

ELEV_MODAL_AMBIENT_BLUR = 8.0
ELEV_MODAL_AMBIENT_ALPHA = 0x3D
ELEV_MODAL_KEY_BLUR = 28.0
ELEV_MODAL_KEY_OFFSET_Y = 12.0
ELEV_MODAL_KEY_ALPHA = 0x47


def elevation_margins(level: str = "flyout") -> tuple[int, int, int, int]:
    """Gölge katmanı için (sol, üst, sağ, alt) şeffaf kenar boşluğu."""
    if level == "modal":
        return (30, 20, 30, 42)
    return (18, 14, 18, 24)


_SHADOW_CACHE: "OrderedDict[tuple, QPixmap]" = OrderedDict()
_SHADOW_CACHE_MAX: int = 24


def _draw_feathered_rect(
    p: QPainter,
    rect: QRectF,
    radius: float,
    blur: float,
    total_alpha: int,
    steps: int,
) -> None:
    """Yumuşak Gaussian-benzeri çok katmanlı yuvarlatılmış gölge halkası çizer."""
    if blur <= 0.0 or total_alpha <= 0 or steps <= 0:
        return
    weights = [math.exp(-2.6 * ((i + 0.5) / steps) ** 2) for i in range(steps)]
    w_sum = sum(weights) or 1.0
    p.setPen(Qt.PenStyle.NoPen)
    for i, w in enumerate(weights):
        t = (i + 1) / steps
        spread = blur * t
        a = max(1, int(round(total_alpha * (w / w_sum))))
        p.setBrush(QColor(0, 0, 0, min(255, a)))
        r_exp = rect.adjusted(-spread, -spread, spread, spread)
        p.drawPath(rounded(r_exp, max(0.0, radius + spread)))


def draw_elevation_shadow(
    p: QPainter,
    shell_rect: QRectF,
    radius: float = R_PANEL,
    *,
    level: str = "flyout",
) -> None:
    """Spec 3.6 Fluent 2 iki katmanlı (Ambient + Key) gölgesini shell_rect dışına çizer.

    İç alan CompositionMode_Clear ile oyularak yarı saydam panellerin içini karartmaz.
    """
    w = shell_rect.width()
    h = shell_rect.height()
    if w <= 0.0 or h <= 0.0:
        return

    left, top, right, bottom = elevation_margins(level)
    total_w = w + left + right
    total_h = h + top + bottom

    dev = p.device()
    dpr = float(dev.devicePixelRatioF()) if dev is not None else 1.0
    key = (round(w, 1), round(h, 1), round(radius, 1), round(dpr, 2), level)
    pm = _SHADOW_CACHE.get(key)
    if pm is None:
        pw = max(1, int(round(total_w * dpr)))
        ph = max(1, int(round(total_h * dpr)))
        pm = QPixmap(pw, ph)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        sp = QPainter(pm)
        sp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        local_shell = QRectF(float(left), float(top), w, h)
        if level == "modal":
            amb_blur, amb_a = ELEV_MODAL_AMBIENT_BLUR, ELEV_MODAL_AMBIENT_ALPHA
            key_blur, key_dy, key_a = ELEV_MODAL_KEY_BLUR, ELEV_MODAL_KEY_OFFSET_Y, ELEV_MODAL_KEY_ALPHA
            key_steps = 16
        else:
            amb_blur, amb_a = ELEV_FLYOUT_AMBIENT_BLUR, ELEV_FLYOUT_AMBIENT_ALPHA
            key_blur, key_dy, key_a = ELEV_FLYOUT_KEY_BLUR, ELEV_FLYOUT_KEY_OFFSET_Y, ELEV_FLYOUT_KEY_ALPHA
            key_steps = 12

        _draw_feathered_rect(sp, local_shell.translated(0.0, key_dy), radius, key_blur, key_a, key_steps)
        _draw_feathered_rect(sp, local_shell, radius, amb_blur, amb_a, 6)

        # Panelin kendi iç bölgesini temizle (yarı saydam cam yüzeyi karartmasın)
        sp.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        sp.setPen(Qt.PenStyle.NoPen)
        sp.setBrush(Qt.GlobalColor.black)
        sp.drawPath(rounded(local_shell.adjusted(1.0, 1.0, -1.0, -1.0), max(0.0, radius - 1.0)))
        sp.end()

        if len(_SHADOW_CACHE) >= _SHADOW_CACHE_MAX:
            _SHADOW_CACHE.popitem(last=False)
        _SHADOW_CACHE[key] = pm
    else:
        _SHADOW_CACHE.move_to_end(key)

    p.drawPixmap(QPointF(shell_rect.left() - left, shell_rect.top() - top), pm)


class _ElevationShadowWindow(QWidget):
    """Tıklama-geçirgen, odak almayan yardımcı gölge penceresi (pencere sınırını bozmaz)."""

    def __init__(self, target: QWidget, level: str = "flyout", radius: float = R_PANEL) -> None:
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        try:
            if target.windowFlags() & Qt.WindowType.WindowStaysOnTopHint:
                flags |= Qt.WindowType.WindowStaysOnTopHint
        except Exception:
            pass
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._target_ref = weakref.ref(target)
        self._alive: bool = True
        self._level = level
        self._radius = float(radius)

    def _get_target(self) -> Optional[QWidget]:
        if not self._alive:
            return None
        return self._target_ref()

    def _on_target_destroyed(self) -> None:
        self._alive = False
        try:
            self.hide()
            self.deleteLater()
        except RuntimeError:
            pass

    def sync_to_target(self, *, ensure_visible: bool = False) -> None:
        t = self._get_target()
        if t is None:
            return
        try:
            left, top, right, bottom = elevation_margins(self._level)
            tw = max(1, int(t.width()))
            th = max(1, int(t.height()))
            self.resize(tw + left + right, th + top + bottom)
            self.move(int(t.x()) - left, int(t.y()) - top)
            self.setWindowOpacity(float(t.windowOpacity()))
            if ensure_visible or t.isVisible():
                if not self.isVisible():
                    self.show()
                if QGuiApplication.platformName() != "offscreen":
                    try:
                        self.stackUnder(t)
                    except Exception:
                        pass
                self.update()
        except RuntimeError:
            pass

    def paintEvent(self, _event) -> None:
        t = self._get_target()
        if t is None:
            return
        try:
            left, top, _, _ = elevation_margins(self._level)
            shell = QRectF(float(left), float(top), float(t.width()), float(t.height()))
        except RuntimeError:
            return
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            draw_elevation_shadow(p, shell, radius=self._radius, level=self._level)
        finally:
            p.end()


class _ShadowSyncFilter(QObject):
    """Hedef panelin hareket/boyut/görünürlük olaylarını gölge penceresine yansıtır."""

    def __init__(self, target: QWidget, shadow: _ElevationShadowWindow) -> None:
        super().__init__(target)
        self._target_ref = weakref.ref(target)
        self._shadow_ref = weakref.ref(shadow)

    def eventFilter(self, obj, event) -> bool:
        t = self._target_ref()
        sh = self._shadow_ref()
        if t is not None and obj is t and sh is not None and sh._alive:
            try:
                et = event.type()
                if et in (QEvent.Type.Show, QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.ZOrderChange):
                    sh.sync_to_target(ensure_visible=(et == QEvent.Type.Show))
                elif et in (QEvent.Type.Hide, QEvent.Type.Close):
                    sh.hide()
            except RuntimeError:
                pass
        return False


def ensure_panel_shadow(
    widget: QWidget,
    *,
    level: str = "flyout",
    radius: float = R_PANEL,
) -> _ElevationShadowWindow:
    """Panele tıklama/konumlandırmayı bozmadan Fluent 2 çift katmanlı gölge ekler."""
    existing = getattr(widget, "_ps_shadow", None)
    if existing is not None:
        try:
            if existing._alive:
                existing._level = level
                existing._radius = float(radius)
                return existing
        except RuntimeError:
            pass
    shadow = _ElevationShadowWindow(widget, level=level, radius=radius)
    filt = _ShadowSyncFilter(widget, shadow)
    widget.installEventFilter(filt)
    widget._ps_shadow = shadow
    widget._ps_shadow_filter = filt
    try:
        widget.destroyed.connect(shadow._on_target_destroyed)
    except Exception:
        pass
    return shadow


def render_panel_with_shadow(
    widget: QWidget,
    dpr: float = 2.0,
    *,
    level: str = "flyout",
    radius: float = R_PANEL,
) -> "QImage":
    """Paneli ve dışındaki Fluent 2 gölge halkasını tek bir offscreen QImage olarak üretir."""
    from PySide6.QtGui import QImage
    left, top, right, bottom = elevation_margins(level)
    w = max(1, int(widget.width()))
    h = max(1, int(widget.height()))
    total_w = w + left + right
    total_h = h + top + bottom
    img = QImage(
        max(1, int(round(total_w * dpr))),
        max(1, int(round(total_h * dpr))),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        draw_elevation_shadow(p, QRectF(float(left), float(top), float(w), float(h)), radius=radius, level=level)
        if hasattr(widget, "render_to_image"):
            fg = widget.render_to_image(dpr=dpr)
        else:
            fg = QImage(
                max(1, int(round(w * dpr))),
                max(1, int(round(h * dpr))),
                QImage.Format.Format_ARGB32_Premultiplied,
            )
            fg.setDevicePixelRatio(dpr)
            fg.fill(Qt.GlobalColor.transparent)
            widget.render(fg)
        p.drawImage(QPointF(float(left), float(top)), fg)
    finally:
        p.end()
    return img


def _fluent_decelerate():
    """Fluent 2 Decelerate: cubic-bezier(0.1, 0.9, 0.2, 1.0)."""
    from PySide6.QtCore import QEasingCurve
    try:
        c = QEasingCurve(QEasingCurve.Type.BezierSpline)
        c.addCubicBezierSegment(QPointF(0.1, 0.9), QPointF(0.2, 1.0), QPointF(1.0, 1.0))
        return c
    except Exception:
        return QEasingCurve(QEasingCurve.Type.OutCubic)


def _fluent_accelerate():
    """Fluent 2 Accelerate: cubic-bezier(0.9, 0.1, 1.0, 0.2)."""
    from PySide6.QtCore import QEasingCurve
    try:
        c = QEasingCurve(QEasingCurve.Type.BezierSpline)
        c.addCubicBezierSegment(QPointF(0.9, 0.1), QPointF(1.0, 0.2), QPointF(1.0, 1.0))
        return c
    except Exception:
        return QEasingCurve(QEasingCurve.Type.InCubic)


def reduced_motion() -> bool:
    """Windows 'Animasyon efektleri' kapalıysa True (o zaman tüm süreler 0 ms kullanılır)."""
    try:
        import ctypes
        val = ctypes.c_int(1)
        # SPI_GETCLIENTAREAANIMATION = 0x1042
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(val), 0):
            return not bool(val.value)
    except Exception:
        pass
    return False


def anim_ms(ms: int) -> int:
    """Hareket süresi; Windows'ta animasyonlar kapalıysa 0."""
    return 0 if reduced_motion() else int(ms)


def _stop_anim(w) -> None:
    g = getattr(w, "_ps_anim", None)
    if g is not None:
        try:
            g.stop()
        except RuntimeError:
            pass
        w._ps_anim = None


# --------------------------------------------------------------------------
# Yön sözleşmesi (iki parçalı Şerit: üst durum şeridi + alt dock)
# --------------------------------------------------------------------------
# "above": panel anchor'ın ÜSTÜNDE açılır, aşağıdan yukarı kayar (alt dock — bugünkü davranış).
# "below": panel anchor'ın ALTINDA açılır, yukarıdan aşağı kayar (üst şerit).
# "auto" : anchor ekranın üst yarısındaysa "below", aksi halde "above".
DIR_AUTO = "auto"
DIR_ABOVE = "above"
DIR_BELOW = "below"
_DIR_ALIASES = {
    "above": DIR_ABOVE, "top": DIR_ABOVE, "up": DIR_ABOVE,
    "below": DIR_BELOW, "bottom": DIR_BELOW, "down": DIR_BELOW,
}


def _anchor_rect(anchor) -> Optional[QRectF]:
    """QRect / QRectF / QPoint(F) anchor'ı QRectF'ye çevirir (bilinmeyen tip → None)."""
    if anchor is None:
        return None
    if isinstance(anchor, QRectF):
        return anchor
    if isinstance(anchor, QRect):
        return QRectF(anchor)
    if isinstance(anchor, (QPoint, QPointF)):
        return QRectF(float(anchor.x()), float(anchor.y()), 0.0, 0.0)
    return None


def _screen_for_anchor(anchor: QRectF):
    screen = QGuiApplication.screenAt(anchor.center().toPoint())
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    return screen


def resolve_direction(anchor_global, direction: str = DIR_AUTO, screen=None) -> str:
    """Tercih edilen açılış yönünü çözer: "above" | "below".

    Açık "above"/"below" olduğu gibi döner. "auto": anchor'ın merkezi ekranın
    (QScreen.geometry) dikey ortasından yukarıdaysa "below", değilse "above".
    """
    d = _DIR_ALIASES.get(str(direction or DIR_AUTO).lower())
    if d is not None:
        return d
    a = _anchor_rect(anchor_global)
    if a is None:
        return DIR_ABOVE
    scr = screen if screen is not None else _screen_for_anchor(a)
    if scr is None:
        return DIR_ABOVE
    g = scr.geometry()
    mid_y = g.y() + g.height() / 2.0
    return DIR_BELOW if a.center().y() < mid_y else DIR_ABOVE


def compute_anchor_placement(
    anchor_global,
    width: int,
    height: int,
    *,
    direction: str = DIR_AUTO,
    gap: float = ANCHOR_GAP,
    margin: int = 8,
    align: str = "center",
    fallback: Optional[QPoint] = None,
    screen=None,
) -> Tuple[QPoint, str]:
    """Ortak popover yerleşimi: (sol-üst QPoint, gerçekleşen yön "above" | "below").

    * Yatay: align ("center" | "left" | "right") + availableGeometry içine kelepçe.
    * "above" tercihi (alt dock): anchor'ın üstü; sığmazsa alta flip, sonra dikey kelepçe
      (eski compute_anchor_pos ile birebir aynı).
    * "below" tercihi (üst şerit): ``anchor.bottom() + gap``; alta sığmazsa ve üstte yer varsa
      üste flip, yoksa ``availableGeometry`` içine kelepçe.
    """
    a = _anchor_rect(anchor_global)
    if a is None:
        return (QPoint(fallback) if fallback is not None else QPoint(100, 100)), DIR_ABOVE

    if align == "right":
        tx = int(round(a.right() - width))
    elif align == "left":
        tx = int(round(a.left()))
    else:
        tx = int(round(a.center().x() - width / 2.0))

    scr = screen if screen is not None else _screen_for_anchor(a)
    pref = resolve_direction(a, direction, scr)
    above_y = int(round(a.top() - height - gap))
    below_y = int(round(a.bottom() + gap))
    ty = above_y if pref == DIR_ABOVE else below_y
    side = pref
    if scr is None:
        return QPoint(tx, ty), side

    geom = scr.availableGeometry()
    min_x = geom.x() + margin
    max_x = geom.x() + geom.width() - width - margin
    tx = max(min_x, min(max_x, tx)) if max_x >= min_x else min_x

    min_y = geom.y() + margin
    max_y = geom.y() + geom.height() - height - margin
    if pref == DIR_ABOVE:
        if ty < min_y:
            side = DIR_BELOW
            if below_y + height <= geom.y() + geom.height() - margin:
                ty = below_y
            else:
                ty = max(min_y, min(max_y, below_y)) if max_y >= min_y else min_y
        elif ty > max_y:
            ty = max(min_y, max_y) if max_y >= min_y else min_y
    else:
        if ty > max_y:
            if above_y >= min_y:
                ty = above_y
                side = DIR_ABOVE
            else:
                ty = max(min_y, max_y) if max_y >= min_y else min_y
        elif ty < min_y:
            ty = min_y
    return QPoint(tx, ty), side


def upper_anchor_pos(
    anchor_global,
    width: int,
    height: int,
    *,
    align: str = "center",
    gap: float = ANCHOR_GAP,
    margin: int = 8,
) -> Optional[QPoint]:
    """Anchor ekranın üst yarısındaysa "below" yerleşimini döndürür, değilse None.

    Kendi "above" hesabını yapan paneller için: alt dock anchor'larında None döner ve
    panelin bugünkü (piksel-piksel) hesabı aynen kullanılır.
    """
    a = _anchor_rect(anchor_global)
    if a is None or resolve_direction(a) != DIR_BELOW:
        return None
    pos, _side = compute_anchor_placement(a, width, height, direction=DIR_BELOW,
                                          gap=gap, margin=margin, align=align)
    return pos


def _infer_open_direction(w, target) -> str:
    """animate_in yön verilmeden çağrıldığında: panel anchor'ının altındaysa "below"."""
    anchor = None
    for name in ("_anchor_global", "_anchor_rect_global", "_anchor"):
        anchor = _anchor_rect(getattr(w, name, None))
        if anchor is not None:
            break
    if anchor is None:
        return DIR_ABOVE
    if float(target.y()) >= anchor.center().y():
        return DIR_BELOW
    if float(target.y() + int(getattr(w, "height", lambda: 0)())) <= anchor.center().y():
        return DIR_ABOVE
    return resolve_direction(anchor)


def open_direction(w) -> str:
    """Panelin son açılış yönü ("above" | "below"); hiç açılmadıysa "above"."""
    d = _DIR_ALIASES.get(str(getattr(w, "_ps_open_dir", DIR_ABOVE) or DIR_ABOVE).lower())
    return d or DIR_ABOVE


def animate_in(w, target, switch_from_x: int | None = None, direction: Optional[str] = None) -> None:
    """Paneli ortak hareketle göster (Spec 3.5).

    Normal açılış: 180 ms, saydamlık 0->1 ve 6 px kayma (Fluent Decelerate):
      direction "above" (alt dock) → aşağıdan yukarı (target.y()+6 → target.y()),
      direction "below" (üst şerit) → yukarıdan aşağı (target.y()-6 → target.y()).
    direction None/"auto": panelin anchor'ına göre çıkarılır (anchor'ın altındaysa "below").
    Çözülen yön ``w._ps_open_dir`` içinde saklanır; animate_out kapanışı ona göre yapar.
    switch_from_x verilirse (kapsülde başka bölümden geçiş): saydamlık hep 1, 140 ms yatay kayma.
    Ölçek animasyonu yok (DPR 1,25'te yazı bulanıklaşmasın). Animasyonlar kapalıysa anında gösterir.
    """
    from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPoint, QPropertyAnimation
    _stop_anim(w)
    target = QPoint(int(target.x()), int(target.y()))
    open_dir = _DIR_ALIASES.get(str(direction).lower()) if direction else None
    if open_dir is None:
        open_dir = _infer_open_direction(w, target)
    try:
        w._ps_open_dir = open_dir
    except Exception:
        pass
    slide = int(ANIM_OPEN_SLIDE) if open_dir == DIR_ABOVE else -int(ANIM_OPEN_SLIDE)
    switching = switch_from_x is not None
    ms = anim_ms(ANIM_SWITCH_MS if switching else ANIM_OPEN_MS)
    shadow = getattr(w, "_ps_shadow", None)
    sh_ref = weakref.ref(shadow) if shadow is not None else None

    def _sync_sh() -> None:
        if sh_ref is None:
            return
        sh = sh_ref()
        if sh is not None and sh._alive:
            sh.sync_to_target()

    def _op_sh(val) -> None:
        if sh_ref is None:
            return
        sh = sh_ref()
        if sh is not None and sh._alive:
            try:
                sh.setWindowOpacity(float(val))
            except RuntimeError:
                pass

    if ms <= 0:
        w.setWindowOpacity(1.0)
        w.move(target)
        w.show()
        if shadow is not None and shadow._alive:
            shadow.sync_to_target(ensure_visible=True)
        return
    start = QPoint(int(switch_from_x), target.y()) if switching else QPoint(target.x(), target.y() + slide)
    w.setWindowOpacity(1.0 if switching else 0.0)
    w.move(start)
    w.show()
    if shadow is not None and shadow._alive:
        shadow.sync_to_target(ensure_visible=True)
    g = QParallelAnimationGroup(w)
    curve_in = QEasingCurve(QEasingCurve.Type.OutCubic) if switching else _fluent_decelerate()
    a_pos = QPropertyAnimation(w, b"pos", g)
    a_pos.setDuration(ms)
    a_pos.setStartValue(start)
    a_pos.setEndValue(target)
    a_pos.setEasingCurve(curve_in)
    if sh_ref is not None:
        a_pos.valueChanged.connect(lambda _v: _sync_sh())
    g.addAnimation(a_pos)
    if not switching:
        a_op = QPropertyAnimation(w, b"windowOpacity", g)
        a_op.setDuration(ms)
        a_op.setStartValue(0.0)
        a_op.setEndValue(1.0)
        a_op.setEasingCurve(curve_in)
        if sh_ref is not None:
            a_op.valueChanged.connect(_op_sh)
        g.addAnimation(a_op)
    w._ps_anim = g
    g.start()


def animate_out(w, on_done=None, instant: bool = False, direction: Optional[str] = None) -> None:
    """Paneli ortak hareketle gizle: 120 ms, saydamlık 1->0 ve 4 px kayma (Fluent Accelerate), sonra hide().

    Kayma yönü açılışın tersidir: "above" (alt dock) paneller aşağı, "below" (üst şerit)
    paneller yukarı kayarak kapanır. direction None ise ``w._ps_open_dir`` (animate_in'in
    sakladığı yön) kullanılır.
    instant=True (ör. kapsülde başka bölüme geçiş) ya da animasyonlar kapalıysa anında gizler.
    Gizledikten sonra saydamlık 1'e döner (konumu bir sonraki animate_in zaten belirler); on_done() çağrılır.
    """
    from PySide6.QtCore import QParallelAnimationGroup, QPoint, QPropertyAnimation
    _stop_anim(w)
    shadow = getattr(w, "_ps_shadow", None)
    sh_ref = weakref.ref(shadow) if shadow is not None else None

    def _finish() -> None:
        w.hide()
        w.setWindowOpacity(1.0)
        sh = sh_ref() if sh_ref is not None else None
        if sh is not None and sh._alive:
            try:
                sh.hide()
                sh.setWindowOpacity(1.0)
            except RuntimeError:
                pass
        w._ps_anim = None
        if on_done is not None:
            on_done()

    if not w.isVisible():
        if shadow is not None and shadow._alive:
            try:
                shadow.hide()
            except RuntimeError:
                pass
        if on_done is not None:
            on_done()
        return
    ms = 0 if instant else anim_ms(ANIM_CLOSE_MS)
    if ms <= 0:
        _finish()
        return
    orig = QPoint(w.pos())
    close_dir = _DIR_ALIASES.get(str(direction).lower()) if direction else None
    if close_dir is None:
        close_dir = open_direction(w)
    close_slide = int(ANIM_CLOSE_SLIDE) if close_dir == DIR_ABOVE else -int(ANIM_CLOSE_SLIDE)
    end = QPoint(orig.x(), orig.y() + close_slide)
    curve_out = _fluent_accelerate()
    g = QParallelAnimationGroup(w)
    a_pos = QPropertyAnimation(w, b"pos", g)
    a_pos.setDuration(ms)
    a_pos.setStartValue(orig)
    a_pos.setEndValue(end)
    a_pos.setEasingCurve(curve_out)
    if sh_ref is not None:
        a_pos.valueChanged.connect(lambda _v: sh_ref() and sh_ref()._alive and sh_ref().sync_to_target())
    g.addAnimation(a_pos)
    a_op = QPropertyAnimation(w, b"windowOpacity", g)
    a_op.setDuration(ms)
    a_op.setStartValue(float(w.windowOpacity()))
    a_op.setEndValue(0.0)
    a_op.setEasingCurve(curve_out)
    if sh_ref is not None:
        a_op.valueChanged.connect(lambda v: sh_ref() and sh_ref()._alive and sh_ref().setWindowOpacity(float(v)))
    g.addAnimation(a_op)
    g.finished.connect(_finish)
    w._ps_anim = g
    g.start()


def compute_anchor_pos(
    anchor_global: Optional[QRectF],
    width: int,
    height: int,
    *,
    gap: float = ANCHOR_GAP,
    margin: int = 8,
    align: str = "center",
    fallback: Optional[QPoint] = None,
    direction: str = DIR_AUTO,
) -> QPoint:
    """Ortak ekran-kenarı uyumlu popover konum hesabı (yatay clamp + üst/alt flip + dikey clamp).

    ``compute_anchor_placement`` sarmalayıcısı; yalnız konumu döndürür. direction="auto":
    alt yarıdaki anchor'da bugünkü "above" davranışı, üst yarıdakinde "below".
    """
    pos, _side = compute_anchor_placement(
        anchor_global, width, height,
        direction=direction, gap=gap, margin=margin, align=align, fallback=fallback,
    )
    return pos


class PopoverBase(QWidget):
    """Ortak popover/popunder-panel yaşam döngüsü taban sınıfı.

    Kapsüllenmişler:
      - is_open() / recently_closed() — görünüm ve kapanış eşiği
      - _animate_in(switch_from_x) — bayrak sıfırlama, isteğe bağlı odak,
        dış-tıklama-kapama eventFilter'i, sonra panel_style.animate_in
      - hide_animated(on_done) / hide_instant() — panel_style.animate_out,
        eventFilter temizliği, _on_closed kanca
      - changeEvent() / hideEvent() / _on_anchor_timeout() — aktivasyon-kayıp
        kapanışı ve 300 ms 'anchor üzerindeyken bekleme' önlemi
      - eventFilter() — panel dışına tıklandığında kapatma (opt-in)

    Alt sınıf sözleşmesi:
      - super().__init__(parent, activate_on_show=..., outside_click_close=...,
        recently_closed_ms=...) çağır (genelde kendi __init__'inin başında)
      - Kendi setWindowFlags() / focus policy'ını ayarla (base buna müdahale etmez)
      - _target_pos() -> QPoint uygula (panel'e özgü konumlandırma)
      - show_for() içinde kendi veri kurulumunu yap, ardından self._animate_in(switch_from_x) çağır
      - _on_closed() kancasını geçersiz kılarsa temizlik işi yapar
      - self._outside_click_close = True ise panel dışına tıkınca kapanır
      - self._activate_on_show = False ise açılışta odak çalınmaz
    """

    RECENTLY_CLOSED_DEFAULT_MS = 250.0
    ANCHOR_TIMER_MS = 300

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        activate_on_show: bool = True,
        outside_click_close: bool = False,
        recently_closed_ms: Optional[float] = None,
    ) -> None:
        super().__init__(parent)

        self._is_closing: bool = False
        self._last_close_time: float = 0.0
        self._anchor_global: Optional[QRectF] = None
        self._activate_on_show: bool = activate_on_show
        self._outside_click_close: bool = outside_click_close
        self._recently_closed_ms: float = (
            recently_closed_ms
            if recently_closed_ms is not None
            else self.RECENTLY_CLOSED_DEFAULT_MS
        )

        self._hand_cursor: bool = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(
            Qt.FocusPolicy.StrongFocus if activate_on_show else Qt.FocusPolicy.NoFocus
        )
        self.setMouseTracking(True)

        self._anchor_timer = QTimer(self)
        self._anchor_timer.setSingleShot(True)
        self._anchor_timer.timeout.connect(self._on_anchor_timeout)

        self._ever_activated: bool = False
        self._deact_timer = QTimer(self)
        self._deact_timer.setSingleShot(True)
        self._deact_timer.timeout.connect(self._handle_deactivation)
        ensure_panel_shadow(self, level="flyout", radius=R_PANEL)

    # ------------------------------------------------------------------ durum
    def is_open(self) -> bool:
        """Panel görünür ve kanimasyon içinde değilse True."""
        return bool(self.isVisible() and not self._is_closing)

    def recently_closed(self, threshold_ms: Optional[float] = None) -> bool:
        """Son threshold_ms içinde kapanıldıysa True (yeniden açılış bounce'ını engeller)."""
        if threshold_ms is None:
            threshold_ms = self._recently_closed_ms
        if self._last_close_time <= 0.0:
            return False
        return (time.monotonic() - self._last_close_time) * 1000.0 <= threshold_ms

    # ------------------------------------------------------------------ giriş / çıkış
    def _animate_in(self, switch_from_x: Optional[int] = None, direction: Optional[str] = None) -> None:
        """Ortak giriş animasyonu: alt sınıf önce konumu/veriyi hazırlar, sonra bunu çağırır."""
        self._is_closing = False
        self._ever_activated = False
        self._deact_timer.stop()
        self._anchor_timer.stop()
        if self._outside_click_close:
            app = QGuiApplication.instance()
            if app is not None:
                app.installEventFilter(self)
        animate_in(self, self._target_pos(), switch_from_x=switch_from_x, direction=direction)
        self.raise_()
        if self._activate_on_show:
            self.activateWindow()
            self.setFocus()
            self._ever_activated = bool(self.isActiveWindow())

    def hide_animated(self, on_done: Optional[Callable[[], None]] = None) -> None:
        """Kapanış animasyonu; biterse _on_closed() çağırır."""
        self._remove_outside_click_filter()
        self._deact_timer.stop()
        self._anchor_timer.stop()
        if not self.isVisible() or self._is_closing:
            return
        self._is_closing = True
        self._ever_activated = False
        self._last_close_time = time.monotonic()

        def _done() -> None:
            self._is_closing = False
            if callable(on_done):
                on_done()
            self._on_closed()

        animate_out(self, on_done=_done)

    def hide_instant(self) -> None:
        """Anında gizle (kapsülde başka bölüme geçiş gibi)."""
        self._remove_outside_click_filter()
        self._deact_timer.stop()
        self._anchor_timer.stop()
        if self.isVisible():
            self._last_close_time = time.monotonic()
        self._is_closing = False
        self._ever_activated = False
        animate_out(self, instant=True)
        self._on_closed()

    # ------------------------------------------------------------------ olaylar
    def _handle_deactivation(self) -> None:
        """Gerçek aktivasyon kaybında: imleç anchor üzerindeyse 300 ms bekle, yoksa kapan."""
        if self.isActiveWindow() or not self.isVisible() or self._is_closing:
            return
        if (
            self._anchor_global is not None
            and self._anchor_global.contains(QPointF(QCursor.pos()))
        ):
            self._last_close_time = time.monotonic()
            self._anchor_timer.start(self.ANCHOR_TIMER_MS)
        else:
            self.hide_animated()

    def changeEvent(self, event: QEvent) -> None:
        """Aktivasyon kayıbında (Qt.Tool açılış sıçramalarını yutarak) kapanışı yönet."""
        if event.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow():
                self._ever_activated = True
                self._deact_timer.stop()
                self._anchor_timer.stop()
            elif self.isVisible() and not self._is_closing:
                if event.spontaneous():
                    if self._ever_activated:
                        self._deact_timer.start(0)
                else:
                    self._handle_deactivation()
        super().changeEvent(event)

    def hideEvent(self, event) -> None:
        self._is_closing = False
        self._ever_activated = False
        self._deact_timer.stop()
        self._anchor_timer.stop()
        self._last_close_time = time.monotonic()
        self._remove_outside_click_filter()
        super().hideEvent(event)

    def _on_anchor_timeout(self) -> None:
        """Anchor üstündeki imleç beklemesi sonu: hala aktif değilse kapan."""
        if self.isVisible() and not self.isActiveWindow() and not self._is_closing:
            self.hide_animated()

    def eventFilter(self, obj, event) -> bool:
        """Panel dışına tıklandığında kapat (sadece _outside_click_close=True iken)."""
        if (
            self._outside_click_close
            and event.type() == QEvent.Type.MouseButtonPress
            and self.isVisible()
            and not self._is_closing
        ):
            pos = (
                event.globalPosition().toPoint()
                if hasattr(event, "globalPosition")
                else event.globalPos()
            )
            if not self.geometry().contains(pos):
                self.hide_animated()
        return super().eventFilter(obj, event)

    def _remove_outside_click_filter(self) -> None:
        app = QGuiApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass

    def _set_hand_cursor(self, hovering: bool) -> None:
        """Etkileşimli alan üzerinde el imlecini yalnızca değiştiğinde günceller."""
        want = bool(hovering)
        if want == self._hand_cursor:
            return
        self._hand_cursor = want
        if want:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def leaveEvent(self, event) -> None:
        self._set_hand_cursor(False)
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            event.accept()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------ alt sınıf kancaları
    def _target_pos(self) -> QPoint:
        """Varsayılan hedef konum: çapa üstünde ortalanmış, ekran kenarlarına kelepçeli."""
        return compute_anchor_pos(self._anchor_global, self.width(), self.height())

    def _on_closed(self) -> None:
        """Kapanış animasyonu bittikten sonra çalıştırılacak alt sınıf temizliği."""
        pass


_TR_UPPER_MAP = str.maketrans({
    "i": "İ",
    "ı": "I",
    "ğ": "Ğ",
    "ü": "Ü",
    "ş": "Ş",
    "ö": "Ö",
    "ç": "Ç",
})


def turkish_upper(text: str) -> str:
    """Türkçe kurallarına uygun büyük harfe çevirme (i -> İ, ı -> I)."""
    if not text:
        return ""
    return str(text).translate(_TR_UPPER_MAP).upper()


_PANEL_FONT_CACHE: "OrderedDict[tuple, QFont]" = OrderedDict()
_PANEL_FONT_CACHE_MAX: int = 96


def font(
    px: float,
    weight: QFont.Weight = QFont.Weight.Normal,
    tabular: bool = False,
    *,
    italic: bool = False,
    letter_spacing: float = 0.0,
) -> QFont:
    """Piksel boyutlu yazı tipi (optik Segoe UI Variable eksenleri; mutasyon-güvenli kopya döner)."""
    ls = round(float(letter_spacing or 0.0), 2)
    key = (round(float(px), 2), weight, bool(tabular), bool(italic), ls)
    cached = _PANEL_FONT_CACHE.get(key)
    if cached is not None:
        _PANEL_FONT_CACHE.move_to_end(key)
        return QFont(cached)

    sz = float(px)
    if sz >= 15.0:
        fam = "Segoe UI Variable Display"
        fallbacks = ["Segoe UI Variable", "Segoe UI", "sans-serif"]
    elif sz <= 10.5:
        fam = "Segoe UI Variable Small"
        fallbacks = ["Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", "sans-serif"]
    else:
        fam = "Segoe UI Variable Text"
        fallbacks = ["Segoe UI Variable", "Segoe UI", "sans-serif"]

    f = QFont(fam)
    f.setFamilies(fallbacks)
    f.setPixelSize(max(1, int(round(px))))
    f.setWeight(weight)
    if italic:
        f.setItalic(True)
    if ls != 0.0:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, ls)
    if tabular:
        try:
            f.setFeature(QFont.Tag("tnum"), 1)  # Qt 6.7+
        except Exception:
            pass
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if len(_PANEL_FONT_CACHE) >= _PANEL_FONT_CACHE_MAX:
        _PANEL_FONT_CACHE.popitem(last=False)
    _PANEL_FONT_CACHE[key] = f
    return QFont(f)


# Hazır hiyerarşi
def f_hero(px: float = 34.0) -> QFont:
    return font(px, QFont.Weight.Bold, tabular=True)


def f_title() -> QFont:
    return font(15.0, QFont.Weight.DemiBold)


def f_label() -> QFont:
    return font(10.0, QFont.Weight.DemiBold, letter_spacing=1.1)


def f_body() -> QFont:
    return font(12.5, QFont.Weight.Medium)


def f_small() -> QFont:
    return font(11.0)


def rounded(r: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(r, radius, radius)
    return path


def draw_panel_shell(p: QPainter, r: QRectF) -> None:
    """Opak panel gövdesi + saç teli kenar + Raycast/macOS 1px üst ışık yansıması."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    # Ana gövde
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(PANEL_BG)
    p.drawPath(rounded(r, R_PANEL))
    # Saç teli dış çerçeve
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(PANEL_BORDER, 1.0))
    p.drawPath(rounded(r.adjusted(0.5, 0.5, -0.5, -0.5), R_PANEL - 0.5))
    # Üst kenarda 1px zarif ışık çizgisi (Spec 3.1 SPECULAR_TOP: #FFFFFF29)
    p.setPen(QPen(QColor(255, 255, 255, 41), 1.0))
    p.drawLine(QPointF(r.left() + R_PANEL, r.top() + 1.0), QPointF(r.right() - R_PANEL, r.top() + 1.0))
    p.restore()


def draw_tile(p: QPainter, r: QRectF, hover: bool = False) -> None:
    """Yükseltilmiş iç kart (#1E2836) + 1px üst ışık çizgisi."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    # Kart çerçevesi ve arka planı
    border = QColor(110, 168, 254, 72) if hover else TILE_BORDER
    p.setPen(QPen(border, 1.0))
    p.setBrush(TILE_HOVER if hover else TILE_BG)
    p.drawPath(rounded(r.adjusted(0.5, 0.5, -0.5, -0.5), R_TILE))
    # Üst kenar mikro ışık çizgisi (kartı gömülü değil havada hissettirir)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 34 if hover else 20), 1.0))
    p.drawLine(QPointF(r.left() + R_TILE, r.top() + 1.0), QPointF(r.right() - R_TILE, r.top() + 1.0))
    p.restore()


def draw_ring(p: QPainter, center_x: float, center_y: float, diameter: float, stroke: float,
              value: float | None, color: QColor) -> None:
    """Halka gösterge; value None ise yalnız iz çizilir (uydurma değer yok)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    r = QRectF(center_x - diameter / 2.0 + stroke / 2.0, center_y - diameter / 2.0 + stroke / 2.0,
               diameter - stroke, diameter - stroke)
    pen = QPen(RING_TRACK, stroke)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(r)
    if value is not None and value > 0:
        pen.setColor(color)
        p.setPen(pen)
        span = -int(round(max(0.0, min(100.0, float(value))) / 100.0 * 360 * 16))
        p.drawArc(r, 90 * 16, span)
    p.restore()


def pct(value: float | None) -> str:
    """Türkçe yüzde: %25; veri yoksa uzun çizgi."""
    if value is None:
        return "—"
    return f"%{int(round(float(value)))}"


# =============================================================================================
# v2 ORTAK PANEL KİTİ YARDIMCILARI (Sheet A & B)
# =============================================================================================

def _paint_icon(p: QPainter, rect: QRectF, icon: QPixmap | Callable | None) -> None:
    if icon is None:
        return
    if isinstance(icon, QPixmap):
        if not icon.isNull():
            p.drawPixmap(rect.toRect(), icon)
    elif callable(icon):
        p.save()
        try:
            icon(p, rect)
        finally:
            p.restore()


def draw_header(
    p: QPainter,
    rect: QRectF,
    title: str,
    icon: QPixmap | Callable[[QPainter, QRectF], None] | None = None,
    chip: str | None = None,
    chip_dot: QColor | None = None,
    close_hover: bool = False,
) -> dict[str, QRectF | None]:
    """Standart 32 px panel başlığı: sol 22x22 ikon kutusu + 15 px başlık, sağ hap rozet + 24x24 kapat."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    cy = rect.center().y()
    cur_x = rect.left()

    if icon is not None:
        icon_box = QRectF(cur_x, cy - ICON_BOX_SZ / 2.0, ICON_BOX_SZ, ICON_BOX_SZ)
        _paint_icon(p, icon_box, icon)
        cur_x = icon_box.right() + 10.0

    # Kapat '✕' çizimi (hover kutulu)
    close_sz = min(CLOSE_SZ, rect.height())
    close_rect = QRectF(rect.right() - close_sz, cy - close_sz / 2.0, close_sz, close_sz)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(BUTTON_HOVER if close_hover else QColor(255, 255, 255, 10))
    p.drawPath(rounded(close_rect, R_CLOSE))

    cross_col = TEXT if close_hover else TEXT_CLOSE
    pen_x = QPen(cross_col, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen_x)
    p.setBrush(Qt.BrushStyle.NoBrush)
    cx_close, cy_close = close_rect.center().x(), close_rect.center().y()
    d = 3.8
    p.drawLine(QPointF(cx_close - d, cy_close - d), QPointF(cx_close + d, cy_close + d))
    p.drawLine(QPointF(cx_close + d, cy_close - d), QPointF(cx_close - d, cy_close + d))

    right_limit = close_rect.left() - 8.0
    chip_rect: QRectF | None = None
    f_t = f_title()
    fm_t = QFontMetricsF(f_t)

    if chip:
        f_chip = font(11.0, QFont.Weight.Medium)
        fm_chip = QFontMetricsF(f_chip)
        tw = fm_chip.horizontalAdvance(chip)
        dot_space = 11.0 if chip_dot is not None else 0.0
        avail_total = max(0.0, right_limit - cur_x)
        title_min_w = min(fm_t.horizontalAdvance(title) + 4.0, max(56.0, avail_total * 0.42))
        chip_w = min(tw + 16.0 + dot_space, max(24.0, avail_total - title_min_w - 8.0))
        chip_h = min(22.0, rect.height())
        chip_rect = QRectF(right_limit - chip_w, cy - chip_h / 2.0, chip_w, chip_h)

        is_interactive = "›" in chip or "▾" in chip
        # Tıklanabilir etiket: koyu dolgu + belirgin kenar; bilgi etiketi: kenarsız soluk
        p.setPen(QPen(BUTTON_BORDER, 1.0) if is_interactive else Qt.PenStyle.NoPen)
        p.setBrush(BUTTON_BG if is_interactive else QColor(255, 255, 255, 13))
        p.drawPath(rounded(chip_rect.adjusted(0.5, 0.5, -0.5, -0.5), chip_h / 2.0))

        text_left = chip_rect.left() + 8.0
        if chip_dot is not None:
            dot_r = 3.0
            dot_cx = text_left + dot_r
            dot_cy = chip_rect.center().y()
            glow = QColor(chip_dot)
            glow.setAlpha(90)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(dot_cx, dot_cy), dot_r + 2.0, dot_r + 2.0)
            p.setBrush(chip_dot)
            p.drawEllipse(QPointF(dot_cx, dot_cy), dot_r, dot_r)
            text_left += 11.0

        p.setFont(f_chip)
        p.setPen(TEXT if is_interactive else QColor(255, 255, 255, 140))
        t_rect = QRectF(text_left, chip_rect.top(), max(0.0, chip_rect.right() - 8.0 - text_left), chip_h)
        elide_mode = Qt.TextElideMode.ElideMiddle if is_interactive else Qt.TextElideMode.ElideRight
        elided_chip = fm_chip.elidedText(chip, elide_mode, max(8.0, t_rect.width()))
        p.drawText(t_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_chip)
        right_limit = chip_rect.left() - 8.0

    # Başlık metni (15 px DemiBold)
    p.setFont(f_t)
    p.setPen(TEXT)
    title_w = max(0.0, right_limit - cur_x)
    title_rect = QRectF(cur_x, rect.top(), title_w, rect.height())
    elided_title = fm_t.elidedText(title, Qt.TextElideMode.ElideRight, max(10.0, title_w))
    p.drawText(title_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_title)

    p.restore()
    return {"close": close_rect, "chip": chip_rect}


def draw_card(
    p: QPainter,
    rect: QRectF,
    overline: str | None = None,
    overline_right: str | None = None,
    hover: bool = False,
) -> QRectF:
    """İç kart (#1D1F24, 12px köşe, 13px iç boşluk) + isteğe bağlı Türkçe büyük harf üst başlık.
    İçeriğin çizileceği iç QRectF alanını döndürür.
    """
    draw_tile(p, rect, hover=hover)
    inner = rect.adjusted(CARD_PAD, CARD_PAD, -CARD_PAD, -CARD_PAD)
    if inner.width() <= 0 or inner.height() <= 0:
        return QRectF(rect.center().x(), rect.center().y(), 0.0, 0.0)

    if overline is None and overline_right is None:
        return inner

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    over_h = min(15.0, inner.height())
    over_rect = QRectF(inner.left(), inner.top(), inner.width(), over_h)

    right_w = 0.0
    if overline_right:
        f_ovr = font(10.5, QFont.Weight.DemiBold)
        fm_ovr = QFontMetricsF(f_ovr)
        right_w = min(inner.width(), fm_ovr.horizontalAdvance(overline_right))
        p.setFont(f_ovr)
        p.setPen(ACCENT if "›" in overline_right else TEXT_MUTED)
        ovr_rect = QRectF(inner.right() - right_w, inner.top(), right_w, over_h)
        p.drawText(
            ovr_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            fm_ovr.elidedText(overline_right, Qt.TextElideMode.ElideRight, max(8.0, right_w)),
        )

    if overline:
        f_ov = f_label()
        fm_ov = QFontMetricsF(f_ov)
        left_w = max(0.0, inner.width() - (right_w + 8.0 if overline_right else 0.0))
        if left_w > 4.0:
            p.setFont(f_ov)
            p.setPen(TEXT_LABEL)
            left_rect = QRectF(inner.left(), inner.top(), left_w, over_h)
            p.drawText(
                left_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_ov.elidedText(turkish_upper(overline), Qt.TextElideMode.ElideRight, left_w),
            )

    p.restore()
    top_offset = min(inner.height(), over_h + CARD_GAP)
    return QRectF(inner.left(), inner.top() + top_offset, inner.width(), max(0.0, inner.height() - top_offset))


def draw_footer(
    p: QPainter,
    rect: QRectF,
    source_text: str,
    button_text: str | None = None,
    button_hover: bool = False,
    button_spinning: bool = False,
    spin_angle: float = 0.0,
) -> QRectF | None:
    """Standart 32 px alt bilgi: üstte 1 px çizgi, solda kaynak metni, sağda yenileme/eylem düğmesi."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Üst 1 px ayırıcı çizgi
    line_y = rect.top() + 0.5
    p.setPen(QPen(FOOTER_LINE, 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawLine(QPointF(rect.left(), line_y), QPointF(rect.right(), line_y))

    content_rect = QRectF(rect.left(), rect.top() + 3.0, rect.width(), max(0.0, rect.height() - 3.0))
    cy = content_rect.center().y()
    right_limit = content_rect.right()
    btn_rect: QRectF | None = None

    if button_text:
        f_btn = font(11.0, QFont.Weight.Medium)
        fm_btn = QFontMetricsF(f_btn)
        tw = fm_btn.horizontalAdvance(button_text)
        has_spin_glyph = ("Yenile" in button_text or "refresh" in button_text.lower())
        extra_w = 29.0 if has_spin_glyph else 16.0
        btn_w = min(tw + extra_w, max(32.0, content_rect.width() * 0.55))
        btn_h = min(22.0, content_rect.height())
        btn_rect = QRectF(content_rect.right() - btn_w, cy - btn_h / 2.0, btn_w, btn_h)

        p.setPen(QPen(QColor(255, 255, 255, 26) if button_hover else BUTTON_BORDER, 1.0))
        p.setBrush(BUTTON_HOVER if button_hover else BUTTON_BG)
        p.drawPath(rounded(btn_rect.adjusted(0.5, 0.5, -0.5, -0.5), R_BUTTON))

        if has_spin_glyph and btn_rect is not None:
            # Minik ↻ simgesi
            p.save()
            icon_cx = btn_rect.left() + 9.5
            icon_cy = btn_rect.center().y()
            p.translate(icon_cx, icon_cy)
            if button_spinning:
                p.rotate(spin_angle)
            pen_spin = QPen(TEXT if button_hover else TEXT_BTN, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen_spin)
            p.setBrush(Qt.BrushStyle.NoBrush)
            arc_r = 3.6
            p.drawArc(QRectF(-arc_r, -arc_r, arc_r * 2.0, arc_r * 2.0), 45 * 16, 270 * 16)
            # Ok ucu
            p.drawLine(QPointF(arc_r - 1.4, -0.8), QPointF(arc_r + 0.3, 1.0))
            p.drawLine(QPointF(arc_r + 0.3, 1.0), QPointF(arc_r + 2.0, -0.8))
            p.restore()

            text_rect = QRectF(btn_rect.left() + 19.5, btn_rect.top(), btn_rect.width() - 22.0, btn_rect.height())
            p.setFont(f_btn)
            p.setPen(TEXT if button_hover else TEXT_BTN)
            p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, button_text)
        elif btn_rect is not None:
            p.setFont(f_btn)
            p.setPen(TEXT if button_hover else TEXT_BTN)
            p.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, button_text)

        right_limit = btn_rect.left() - 8.0

    # Sol kaynak metni (11.0 px, hafif daha belirgin ve net)
    src_clean = (source_text or "").strip()
    if src_clean:
        f_src = font(10.5, QFont.Weight.Normal)
        p.setFont(f_src)
        p.setPen(TEXT_LABEL)
        src_w = max(0.0, right_limit - content_rect.left())
        src_rect = QRectF(content_rect.left(), content_rect.top(), src_w, content_rect.height())
        fm_src = QFontMetricsF(f_src)
        elided_src = fm_src.elidedText(src_clean, Qt.TextElideMode.ElideRight, max(10.0, src_w))
        p.drawText(src_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_src)

    p.restore()
    return btn_rect


def slider_value_at(track_rect: QRectF, x: float) -> int:
    """Kaydırıcı izi üzerindeki x koordinatını [0, 100] tam sayısına eşler ve sınırlar."""
    w = track_rect.width()
    if w <= 0.0:
        return 0
    ratio = (float(x) - track_rect.left()) / w
    clamped = max(0.0, min(1.0, ratio))
    return int(round(clamped * 100.0))


def draw_slider(
    p: QPainter,
    rect: QRectF,
    label: str,
    value: float | None,
    fill: QColor = ACCENT,
    icon: QPixmap | Callable[[QPainter, QRectF], None] | None = None,
    hover: bool = False,
    muted: bool = False,
    compact: bool = False,
) -> dict[str, QRectF]:
    """compact=True: uygulama satırı için 6 px iz + 12 px tutaç (v24: dört dolu çubuk paneli ağırlaştırıyordu).

    Lumabar yatay kalın hap kaydırıcı: üstte etiket + Türkçe %, altta 18 px hap iz + 20 px beyaz tutaç.
    value None ise dolum ve tutaç çizilmez, sağda '—' yazar.
    """
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    track_h = 6.0 if compact else SLIDER_TRACK_H
    knob_sz = 12.0 if compact else (16.5 if hover else SLIDER_KNOB_SZ)
    track_y = rect.bottom() - track_h - max(0.0, (knob_sz - track_h) / 2.0)
    track_rect = QRectF(rect.left(), track_y, rect.width(), track_h)

    # Üst etiket satırı
    label_h = max(14.0, track_rect.top() - rect.top() - 4.0)
    label_rect = QRectF(rect.left(), rect.top(), rect.width(), label_h)

    cur_x = label_rect.left()
    if icon is not None:
        ic_sz = min(14.0, label_h)
        ic_rect = QRectF(cur_x, label_rect.center().y() - ic_sz / 2.0, ic_sz, ic_sz)
        _paint_icon(p, ic_rect, icon)
        cur_x = ic_rect.right() + 7.0

    # Sağ yüzde / durum metni
    f_val = font(13.0, QFont.Weight.DemiBold, tabular=True)
    p.setFont(f_val)
    if muted:
        val_str = "Sessiz"
        val_col = DANGER
    elif value is None:
        val_str = "—"
        val_col = TEXT_LABEL
    else:
        val_str = pct(value)
        val_col = fill if fill.rgb() != QColor(255, 255, 255).rgb() else TEXT

    fm_val = QFontMetricsF(f_val)
    val_w = fm_val.horizontalAdvance(val_str)
    p.setPen(val_col)
    p.drawText(label_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, val_str)

    # Sol isim metni
    f_name = font(13.0, QFont.Weight.Medium)
    p.setFont(f_name)
    p.setPen(TEXT_MUTED if (muted or value is None) else TEXT_SLIDER)
    name_w = max(0.0, label_rect.right() - val_w - 8.0 - cur_x)
    name_rect = QRectF(cur_x, label_rect.top(), name_w, label_h)
    fm_name = QFontMetricsF(f_name)
    p.drawText(
        name_rect,
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
        fm_name.elidedText(label, Qt.TextElideMode.ElideRight, max(10.0, name_w)),
    )

    # Hap iz (track)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 38) if hover else SLIDER_TRACK)
    p.drawPath(rounded(track_rect, track_h / 2.0))

    knob_rect = QRectF(track_rect.left(), track_rect.center().y() - knob_sz / 2.0, 0.0, 0.0)

    if value is not None and not muted:
        clamped = max(0.0, min(100.0, float(value)))
        ratio = clamped / 100.0
        if clamped > 0.0:
            fill_w = max(track_h, track_rect.width() * ratio)
            fill_w = min(track_rect.width(), fill_w)
            fill_rect = QRectF(track_rect.left(), track_rect.top(), fill_w, track_h)
            fill_grad = QLinearGradient(fill_rect.left(), fill_rect.top(), fill_rect.right(), fill_rect.top())
            fill_grad.setColorAt(0.0, fill.darker(108))
            fill_grad.setColorAt(1.0, fill.lighter(112))
            p.setBrush(fill_grad)
            p.drawPath(rounded(fill_rect, track_h / 2.0))

        # Yuvarlak beyaz tutaç (knob) — iz sınırları içinde kalacak şekilde konumlanır
        knob_cx = track_rect.left() + knob_sz / 2.0 + ratio * max(0.0, track_rect.width() - knob_sz)
        knob_cy = track_rect.center().y()
        knob_rect = QRectF(knob_cx - knob_sz / 2.0, knob_cy - knob_sz / 2.0, knob_sz, knob_sz)

        # Yumuşak gölge
        shadow_grad = QRadialGradient(QPointF(knob_cx, knob_cy + 1.0), knob_sz * 0.65)
        shadow_grad.setColorAt(0.0, QColor(0, 0, 0, 120))
        shadow_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(shadow_grad)
        p.drawEllipse(knob_rect.adjusted(-2.0, -1.0, 2.0, 3.0))

        # Beyaz tutaç gövdesi + hover vurgusu / kart ayırıcı halka
        p.setPen(QPen(fill if hover else TILE_BG, 1.5))
        p.setBrush(TEXT)
        p.drawEllipse(knob_rect)
        p.setPen(Qt.PenStyle.NoPen)

    p.restore()
    return {"track": track_rect, "knob": knob_rect}


def draw_ring_with_text(
    p: QPainter,
    cx: float,
    cy: float,
    value: float | None,
    color: QColor,
    size: float = RING_SZ,
    stroke: float = RING_STROKE,
    text: str | None = None,
    sub: str | None = None,
    meta: str | None = None,
) -> None:
    """64 px halka sayaç + merkezde 14 px zarif yüzde + altta sub ve meta etiketleri."""
    draw_ring(p, cx, cy, size, stroke, value, color)

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    center_str = text if text is not None else pct(value)
    # Rakam ve yüzde işareti dengesi
    f_center = font(14.0, QFont.Weight.Bold, tabular=True)
    p.setFont(f_center)
    p.setPen(TEXT if value is not None else TEXT_LABEL)
    ring_box = QRectF(cx - size / 2.0, cy - size / 2.0, size, size)
    p.drawText(ring_box, Qt.AlignmentFlag.AlignCenter, center_str)

    cur_y = cy + size / 2.0 + 8.0
    col_w = max(size + 36.0, 96.0)

    if sub:
        f_sub = font(11.5, QFont.Weight.DemiBold)
        p.setFont(f_sub)
        p.setPen(TEXT_BODY)
        sub_rect = QRectF(cx - col_w / 2.0, cur_y, col_w, 16.0)
        p.drawText(sub_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, sub)
        cur_y += 16.0

    if meta:
        f_meta = font(10.0, QFont.Weight.Normal)
        p.setFont(f_meta)
        p.setPen(TEXT_LABEL)
        meta_rect = QRectF(cx - col_w / 2.0, cur_y, col_w, 14.0)
        p.drawText(meta_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, meta)

    p.restore()


def draw_thin_bar(p: QPainter, rect: QRectF, value: float | None, color: QColor) -> None:
    """6 px ince durum çubuğu; value None veya <= 0 ise yalnız iz çizilir."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    h = min(THIN_BAR_H, rect.height())
    bar_rect = QRectF(rect.left(), rect.center().y() - h / 2.0, rect.width(), h)
    r = h / 2.0

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(TRACK)
    p.drawPath(rounded(bar_rect, r))

    if value is not None and value > 0:
        clamped = max(0.0, min(100.0, float(value)))
        fill_w = max(h, bar_rect.width() * (clamped / 100.0))
        fill_w = min(bar_rect.width(), fill_w)
        fill_rect = QRectF(bar_rect.left(), bar_rect.top(), fill_w, h)
        p.setBrush(color)
        p.drawPath(rounded(fill_rect, r))

    p.restore()


def draw_preset_pills(
    p: QPainter,
    rect: QRectF,
    labels: list[str] | tuple[str, ...],
    active_index: int | None = None,
    hover_index: int | None = None,
) -> list[QRectF]:
    """Eşit genişlikte 28 px yüksekliğinde önayar hapları (%25, %50, %75, %100). Aktif: ACCENT."""
    n = len(labels)
    if n == 0:
        return []

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    gap = 8.0 if rect.width() > n * 36.0 else 4.0
    total_gap = gap * (n - 1)
    pill_w = max(4.0, (rect.width() - total_gap) / n)
    pill_h = min(PRESET_PILL_H, rect.height())
    y = rect.center().y() - pill_h / 2.0

    rects: list[QRectF] = []
    for i, lbl in enumerate(labels):
        x = rect.left() + i * (pill_w + gap)
        pr = QRectF(x, y, pill_w, pill_h)
        rects.append(pr)

        is_active = (i == active_index)
        is_hover = (i == hover_index)

        if is_active:
            p.setPen(QPen(ACCENT, 1.0))
            p.setBrush(ACCENT)
            f_p = font(12.0, QFont.Weight.DemiBold)
            txt_col = TEXT
        else:
            p.setPen(QPen(BUTTON_BORDER, 1.0))
            p.setBrush(BUTTON_HOVER if is_hover else BUTTON_BG)
            f_p = font(12.0, QFont.Weight.Medium)
            txt_col = TEXT if is_hover else QColor(255, 255, 255, 204)

        p.drawPath(rounded(pr.adjusted(0.5, 0.5, -0.5, -0.5), pill_h / 2.0))
        p.setFont(f_p)
        p.setPen(txt_col)
        p.drawText(pr, Qt.AlignmentFlag.AlignCenter, str(lbl))

    p.restore()
    return rects


def draw_toggle_button(
    p: QPainter,
    rect: QRectF,
    title: str,
    subtitle: str | None = None,
    icon: QPixmap | Callable[[QPainter, QRectF], None] | None = None,
    state: str = "off",
    hover_part: str | None = None,
    has_chevron: bool = True,
) -> dict[str, QRectF | None]:
    """Hızlı ayar / bağlantı anahtarı (on/off/unavailable/busy) + isteğe bağlı sağ bölünmüş ok ('›')."""
    if state not in {"on", "off", "unavailable", "busy"}:
        state = "off"

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    is_on = (state == "on")
    is_unavail = (state == "unavailable")
    is_busy = (state == "busy")

    if is_on:
        bg = QColor(110, 168, 254, 52 if hover_part == "main" else 38)  # rgba(10,132,255,.15)
        border = ACCENT
    elif is_unavail:
        bg = QColor(255, 255, 255, 8)
        border = QColor(255, 255, 255, 12)
    else:
        bg = QColor(255, 255, 255, 26 if hover_part == "main" else 15)  # rgba(255,255,255,.06)
        border = BUTTON_BORDER

    p.setPen(QPen(border, 1.0))
    p.setBrush(bg)
    p.drawPath(rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), R_TOGGLE))

    chev_rect: QRectF | None = None
    main_rect = QRectF(rect)

    if has_chevron:
        chev_w = min(26.0, max(18.0, rect.width() * 0.22))
        chev_rect = QRectF(rect.right() - chev_w, rect.top(), chev_w, rect.height())
        main_rect = QRectF(rect.left(), rect.top(), max(0.0, rect.width() - chev_w), rect.height())

        if hover_part == "chevron" and not is_unavail:
            p.save()
            p.setClipPath(rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), R_TOGGLE))
            p.fillRect(chev_rect, QColor(255, 255, 255, 22))
            p.restore()

        # İnce dikey ayırıcı
        div_col = QColor(110, 168, 254, 90) if is_on else QColor(255, 255, 255, 18)
        p.setPen(QPen(div_col, 1.0))
        p.drawLine(
            QPointF(chev_rect.left(), rect.top() + 7.0),
            QPointF(chev_rect.left(), rect.bottom() - 7.0),
        )

        # Sağ ok '›' (vektör çizgi — her platformda/fontta kusursuz görünür)
        ch_col = ACCENT if is_on else (TEXT_META if is_unavail else QColor(255, 255, 255, 115))
        pen_ch = QPen(ch_col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen_ch)
        p.setBrush(Qt.BrushStyle.NoBrush)
        ccx, ccy = chev_rect.center().x(), chev_rect.center().y()
        p.drawLine(QPointF(ccx - 1.8, ccy - 3.5), QPointF(ccx + 1.8, ccy))
        p.drawLine(QPointF(ccx + 1.8, ccy), QPointF(ccx - 1.8, ccy + 3.5))

    cur_x = main_rect.left() + 10.0
    cy = main_rect.center().y()

    if icon is not None:
        ic_sz = min(15.0, main_rect.height() - 8.0)
        ic_rect = QRectF(cur_x, cy - ic_sz / 2.0, ic_sz, ic_sz)
        _paint_icon(p, ic_rect, icon)
        cur_x = ic_rect.right() + 8.0

    text_w = max(0.0, main_rect.right() - 6.0 - cur_x)
    primary_col = TEXT if is_on else (TEXT_META if is_unavail else TEXT_BODY)
    sub_col = QColor(255, 255, 255, 190) if is_on else TEXT_MUTED

    sub_str = subtitle
    if is_busy and not sub_str:
        sub_str = "..."

    if sub_str and title and rect.height() >= 34.0:
        f_t = font(11.5, QFont.Weight.DemiBold if is_on else QFont.Weight.Medium)
        f_s = font(10.0, QFont.Weight.Normal)
        fm_t = QFontMetricsF(f_t)
        fm_s = QFontMetricsF(f_s)

        t_box = QRectF(cur_x, cy - 13.0, text_w, 13.0)
        s_box = QRectF(cur_x, cy + 0.5, text_w, 12.0)

        p.setFont(f_t)
        p.setPen(primary_col)
        p.drawText(
            t_box,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_t.elidedText(title, Qt.TextElideMode.ElideRight, max(8.0, text_w)),
        )

        p.setFont(f_s)
        p.setPen(sub_col)
        p.drawText(
            s_box,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_s.elidedText(sub_str, Qt.TextElideMode.ElideRight, max(8.0, text_w)),
        )
    else:
        label_str = sub_str if (sub_str and is_on) else (title or sub_str or "—")
        f_single = font(12.0, QFont.Weight.DemiBold if is_on else QFont.Weight.Medium)
        fm_single = QFontMetricsF(f_single)
        p.setFont(f_single)
        p.setPen(primary_col)
        t_box = QRectF(cur_x, main_rect.top(), text_w, main_rect.height())
        p.drawText(
            t_box,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_single.elidedText(label_str, Qt.TextElideMode.ElideRight, max(8.0, text_w)),
        )

    p.restore()
    return {"main": main_rect, "chevron": chev_rect}


_BADGE_STYLES: dict[str, tuple[QColor, QColor, QColor]] = {
    "danger": (QColor(255, 69, 58, 51), QColor(255, 69, 58, 89), DANGER),
    "ok": (QColor(48, 209, 88, 46), QColor(48, 209, 88, 77), OK),
    "info": (QColor(110, 168, 254, 51), QColor(110, 168, 254, 89), ACCENT),
    "muted": (QColor(255, 255, 255, 18), QColor(255, 255, 255, 20), TEXT_CHIP),
}


def draw_badge(
    p: QPainter,
    rect_or_point: QRectF | QPointF | tuple[float, float],
    text: str,
    kind: str = "muted",
) -> QRectF:
    """Durum rozeti (danger/ok/info/muted): DOLU, AKTİF, Kapalı vb. Çizilen QRectF'i döndürür."""
    bg, border, fg = _BADGE_STYLES.get(kind, _BADGE_STYLES["muted"])

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    f_b = font(
        10.0,
        QFont.Weight.Bold if kind in {"danger", "info", "ok"} else QFont.Weight.Medium,
        letter_spacing=0.35,
    )
    fm = QFontMetricsF(f_b)
    tw = fm.horizontalAdvance(text)

    if isinstance(rect_or_point, QRectF):
        if rect_or_point.width() > 0 and rect_or_point.height() > 0:
            w = min(rect_or_point.width(), tw + 12.0)
            h = min(rect_or_point.height(), 18.0)
            badge_rect = QRectF(rect_or_point.left(), rect_or_point.center().y() - h / 2.0, w, h)
        else:
            badge_rect = QRectF(rect_or_point.left(), rect_or_point.top(), tw + 12.0, 18.0)
    elif isinstance(rect_or_point, QPointF):
        badge_rect = QRectF(rect_or_point.x(), rect_or_point.y(), tw + 12.0, 18.0)
    else:
        px, py = float(rect_or_point[0]), float(rect_or_point[1])
        badge_rect = QRectF(px, py, tw + 12.0, 18.0)

    radius = 4.0 if kind in {"danger", "info", "ok"} else badge_rect.height() / 2.0
    p.setPen(QPen(border, 1.0))
    p.setBrush(bg)
    p.drawPath(rounded(badge_rect.adjusted(0.5, 0.5, -0.5, -0.5), radius))

    p.setFont(f_b)
    p.setPen(fg)
    p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, text)

    p.restore()
    return badge_rect
