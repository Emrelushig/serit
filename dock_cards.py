"""dock_cards.py - Modern dock v3 modular cards rendering for Şerit dock.

Implements approved 'dock v3' cards:
  - ClaudeCard: 40x40 coral tile (#D97757) with 6-spoke star, Oturum/time-left, %/Hafta %, progress bar
  - MediaCard: 40x40 purple gradient tile (#a2456f -> #4b2a7a) with equalizer bars, title, subtitle, controls
  - SysCard: Optional system telemetry card (İşlemci % / Bellek %)
  - MarketCard: Optional market/FX card (Dolar / Gram altın)
  - ClockBlock: 70x52 split clock widget (top red HH:MM, bottom weekday + day + weather circle)
  - TrayColumn: 32px stacked tray column (volume button + hidden icons chevron)
"""

from __future__ import annotations

import base64
import collections
import datetime as dt
import math
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt, QObject, Signal
from PySide6.QtGui import (
    QImage,
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget
from PySide6.QtSvg import QSvgRenderer

import action_menu
import panel_style
import sources
import theme
from battery_cards import draw_charging_shimmer

# ==============================================================================
# DIMENSION & COLOR CONSTANTS (Bound to theme.py UI Spec v1 tokens)
# ==============================================================================

CARD_HEIGHT: float = theme.CARD_HEIGHT
CARD_RADIUS: float = theme.R_CARD_BAR
CARD_FILL: QColor = QColor(theme.BG_SURFACE_ELEVATED)
CARD_FILL_HOVER: QColor = QColor(theme.BG_SURFACE_HOVER)
CARD_BORDER: QColor = QColor(theme.BORDER_CARD)
CARD_DIVIDER: QColor = QColor(theme.DIVIDER)
CARD_DIVIDER_H: float = 24.0

FONT_SZ_LBL: float = theme.TYPE_CAPTION[0]   # 11.0 px
FONT_SZ_META: float = theme.FONT_MIN_PX      # 10.0 px (min floor)

COLOR_ACCENT_BLUE: QColor = QColor(theme.ACCENT_PRIMARY)
COLOR_CLAUDE_TILE: QColor = QColor(theme.BRAND_CLAUDE)
COLOR_CLAUDE_CORAL: QColor = QColor(theme.BRAND_CLAUDE)  # brand mark only
COLOR_RING_OUTER: QColor = QColor(theme.ACCENT_PRIMARY)
COLOR_RING_INNER: QColor = QColor(theme.ACCENT_SECONDARY)
COLOR_CLAUDE_SKY: QColor = QColor(theme.ACCENT_SECONDARY)
COLOR_GEMINI_BLUE: QColor = QColor(theme.ACCENT_SECONDARY)
COLOR_OC_TILE: QColor = QColor("#2F6FEB")
COLOR_OC_GLYPH: QColor = QColor(255, 255, 255, 235)

# Hermes assistant colors
COLOR_HERMES_ONLINE: QColor = QColor(theme.STATUS_OK)
COLOR_HERMES_BUSY: QColor = QColor("#A855F7")
COLOR_HERMES_OFFLINE: QColor = QColor(255, 255, 255, 70)

# Dikte voice assistant colors
COLOR_DIKTE_RECORDING: QColor = QColor(theme.STATUS_DANGER)
COLOR_DIKTE_READY: QColor = QColor(theme.ACCENT_PRIMARY)
COLOR_DIKTE_IDLE: QColor = COLOR_DIKTE_READY
COLOR_DIKTE_OFFLINE: QColor = QColor(255, 255, 255, 70)
COLOR_RING_WARN: QColor = QColor(theme.STATUS_WARN)
COLOR_RING_CRITICAL: QColor = QColor(theme.STATUS_DANGER)
RING_WARN_AT: float = 75.0
RING_CRIT_AT: float = 90.0
RING_STROKE: float = 2.4
COLOR_RING_TRACK: QColor = QColor(theme.COLOR_RING_TRACK)
COLOR_CONCENTRIC_TRACK: QColor = COLOR_RING_TRACK
COLOR_PEAK_NOTCH: QColor = QColor(255, 255, 255, 245)
COLOR_BAR_GREEN: QColor = QColor(theme.STATUS_OK)
COLOR_BAR_AMBER: QColor = QColor(theme.STATUS_WARN)
COLOR_BAR_RED: QColor = QColor(theme.STATUS_DANGER)
COLOR_BAR_TRACK: QColor = QColor(255, 255, 255, int(255 * 0.13))

COLOR_MEDIA_GRAD_START: QColor = QColor(255, 255, 255, 40)
COLOR_MEDIA_GRAD_END: QColor = QColor(255, 255, 255, 18)
COLOR_MEDIA_BTN_BG: QColor = QColor(255, 255, 255, int(255 * 0.09))
COLOR_MEDIA_PLAY_BG: QColor = QColor(theme.ACCENT_PRIMARY)

COLOR_CPU_BAR: QColor = QColor(theme.ACCENT_PRIMARY)
COLOR_RAM_BAR: QColor = QColor(theme.ACCENT_PRIMARY)

COLOR_TXT_PRIMARY: QColor = QColor(theme.TEXT_PRIMARY)
COLOR_TXT_MUTED: QColor = QColor(theme.TEXT_SECONDARY)
COLOR_TXT_FAINT: QColor = QColor(theme.TEXT_MUTED)
COLOR_TXT_LABEL: QColor = QColor(theme.TEXT_SECONDARY)
COLOR_TXT_SECONDARY: QColor = QColor(theme.TEXT_SECONDARY)
COLOR_TXT_DATE: QColor = QColor(theme.TEXT_SECONDARY)

TR_DAYS_SHORT = {0: "Pzt", 1: "Sal", 2: "Çar", 3: "Per", 4: "Cum", 5: "Cmt", 6: "Paz"}

CLAUDE_CARD_WIDTH: float = 204.0
MEDIA_CARD_WIDTH: float = 314.0
MEDIA_CARD_WIDTH_COMPACT: float = 240.0
MEDIA_TEXT_MIN_W: float = 220.0
AG_CARD_WIDTH: float = 204.0
OC_CARD_WIDTH: float = 184.0
CONC_CARD_MIN_WIDTH: float = 132.0
# Textless mode (show_text=False): compact 44x44 ring cell (UI Spec v1 Sec 4.3)
CLAUDE_CARD_TEXTLESS_WIDTH: float = 44.0
AG_CARD_TEXTLESS_WIDTH: float = 44.0
OC_CARD_TEXTLESS_WIDTH: float = 44.0
AI_CARD_TEXTLESS_WIDTH: float = 44.0
HERMES_CARD_WIDTH: float = 184.0
HERMES_CARD_TEXTLESS_WIDTH: float = 44.0
DIKTE_CARD_WIDTH: float = 170.0
DIKTE_CARD_TEXTLESS_WIDTH: float = 44.0
FILE_RACK_CARD_WIDTH: float = 160.0
FILE_RACK_CARD_TEXTLESS_WIDTH: float = 44.0
MAIL_CARD_MIN_WIDTH: float = 112.0
MAIL_CARD_MAX_WIDTH: float = 150.0
SYS_CARD_WIDTH: float = 44.0
SYS_RING_SIZE: float = 40.0
SYS_RING_STROKE: float = RING_STROKE

_PEN_CARD_BORDER: QPen = QPen(CARD_BORDER, 1.0)
_PEN_BAR_TRACK_2: QPen = QPen(QColor(255, 255, 255, int(255 * 0.14)), 2.0, Qt.SolidLine, Qt.RoundCap)
_PEN_SYS_TRACK: QPen = QPen(COLOR_RING_TRACK, SYS_RING_STROKE, Qt.SolidLine, Qt.FlatCap)
_PEN_ARC_ACCENT: QPen = QPen(COLOR_ACCENT_BLUE, 2.0, Qt.SolidLine, Qt.RoundCap)
_PEN_BAT_BOLT: QPen = QPen(QColor(13, 15, 19), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)

_FONT_CACHE: Dict[Tuple[float, QFont.Weight, bool, Optional[float]], QFont] = {}


def _get_font(
    size_px: float,
    weight: QFont.Weight = QFont.Weight.Normal,
    tabular: bool = False,
    letter_spacing: Optional[float] = None,
) -> QFont:
    """Modül düzeyinde önbellekli QFont döndürür (60 FPS boyamada GC ve nesne üretimini sıfırlar)."""
    key = (round(float(size_px), 2), weight, tabular, letter_spacing)
    f = _FONT_CACHE.get(key)
    if f is None:
        f = theme.make_font(size_px, weight=weight, tabular=tabular, letter_spacing=letter_spacing)
        if len(_FONT_CACHE) > 128:
            _FONT_CACHE.clear()
        _FONT_CACHE[key] = f
    return f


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


def _device_ratio(p: QPainter) -> float:
    try:
        dev = p.device()
        if dev is not None:
            dpr = float(dev.devicePixelRatioF())
            if dpr > 0.0:
                return dpr
    except Exception:
        pass
    return 1.0


_FM_CACHE: Dict[str, QFontMetricsF] = {}
_FM_CACHE_BY_ID: Dict[int, QFontMetricsF] = {}
_TEXT_WIDTH_CACHE: Dict[Tuple[int, str], float] = {}
_ELIDED_CACHE: Dict[Tuple[int, str, float], str] = {}


def _font_key(font: QFont) -> str:
    """Önbellek anahtarı: yazı tipinin tam tanımı + OpenType özellikleri (tnum gibi; toString bunları içermeyebilir)."""
    try:
        tags = ",".join(sorted(str(t.toString()) for t in font.featureTags()))
    except Exception:
        tags = ""
    return f"{font.toString()}|{tags}"


def _get_fm(font: QFont) -> QFontMetricsF:
    fid = id(font)
    fm = _FM_CACHE_BY_ID.get(fid)
    if fm is not None:
        return fm
    key = _font_key(font)
    fm = _FM_CACHE.get(key)
    if fm is None:
        fm = QFontMetricsF(font)
        _FM_CACHE[key] = fm
    if len(_FM_CACHE_BY_ID) > 256:
        _FM_CACHE_BY_ID.clear()
    _FM_CACHE_BY_ID[fid] = fm
    return fm


def _text_width(fm: QFontMetricsF, text: str) -> float:
    key = (id(fm), text)
    w = _TEXT_WIDTH_CACHE.get(key)
    if w is None:
        w = fm.horizontalAdvance(text)
        if len(_TEXT_WIDTH_CACHE) > 512:
            _TEXT_WIDTH_CACHE.clear()
        _TEXT_WIDTH_CACHE[key] = w
    return w


def _elided_text(fm: QFontMetricsF, text: str, width: float) -> str:
    key = (id(fm), text, round(width, 1))
    s = _ELIDED_CACHE.get(key)
    if s is None:
        s = fm.elidedText(text, Qt.ElideRight, width)
        if len(_ELIDED_CACHE) > 256:
            _ELIDED_CACHE.clear()
        _ELIDED_CACHE[key] = s
    return s


_PATH_MEDIA_PREV = QPainterPath()
_PATH_MEDIA_PREV.addRoundedRect(QRectF(3.5, 4.0, 2.0, 12.0), 1.0, 1.0)
_PATH_MEDIA_PREV.moveTo(15.7, 5.4)
_PATH_MEDIA_PREV.lineTo(8.7, 9.9)
_PATH_MEDIA_PREV.lineTo(8.7, 10.1)
_PATH_MEDIA_PREV.lineTo(15.7, 14.6)
_PATH_MEDIA_PREV.closeSubpath()

_PATH_MEDIA_PAUSE = QPainterPath()
_PATH_MEDIA_PAUSE.addRoundedRect(QRectF(5.2, 4.0, 3.4, 12.0), 1.7, 1.7)
_PATH_MEDIA_PAUSE.addRoundedRect(QRectF(11.4, 4.0, 3.4, 12.0), 1.7, 1.7)

_PATH_MEDIA_PLAY = QPainterPath()
_PATH_MEDIA_PLAY.moveTo(7.0, 4.5)
_PATH_MEDIA_PLAY.lineTo(7.0, 15.5)
_PATH_MEDIA_PLAY.lineTo(16.0, 10.0)
_PATH_MEDIA_PLAY.closeSubpath()

_PATH_MEDIA_NEXT = QPainterPath()
_PATH_MEDIA_NEXT.addRoundedRect(QRectF(14.5, 4.0, 2.0, 12.0), 1.0, 1.0)
_PATH_MEDIA_NEXT.moveTo(4.3, 5.4)
_PATH_MEDIA_NEXT.lineTo(11.3, 9.9)
_PATH_MEDIA_NEXT.lineTo(11.3, 10.1)
_PATH_MEDIA_NEXT.lineTo(4.3, 14.6)
_PATH_MEDIA_NEXT.closeSubpath()

_EQUALIZER_GRAD_CACHE: LRUCache = LRUCache(32)


def _get_equalizer_grad(rect: QRectF) -> QLinearGradient:
    key = (
        round(rect.x() * 2.0) / 2.0,
        round(rect.y() * 2.0) / 2.0,
        round(rect.width() * 2.0) / 2.0,
        round(rect.height() * 2.0) / 2.0,
    )
    g = _EQUALIZER_GRAD_CACHE.get(key)
    if g is None:
        g = QLinearGradient(rect.topLeft(), rect.bottomRight())
        g.setColorAt(0.0, COLOR_MEDIA_GRAD_START)
        g.setColorAt(1.0, COLOR_MEDIA_GRAD_END)
        _EQUALIZER_GRAD_CACHE[key] = g
    return g


_HOVER_ACRYLIC_GRAD_CACHE: Dict[Tuple[float, float, float, float], Tuple[QLinearGradient, QLinearGradient]] = {}


def _get_hover_acrylic_grads(rect: QRectF) -> Tuple[QLinearGradient, QLinearGradient]:
    key = (round(rect.left(), 1), round(rect.top(), 1), round(rect.width(), 1), round(rect.height(), 1))
    pair = _HOVER_ACRYLIC_GRAD_CACHE.get(key)
    if pair is None:
        hg = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        hg.setColorAt(0.00, QColor(255, 255, 255, 28))
        hg.setColorAt(0.35, QColor(255, 255, 255, 18))
        hg.setColorAt(0.70, QColor(255, 255, 255, 12))
        hg.setColorAt(1.00, QColor(255, 255, 255, 7))

        sg = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        sg.setColorAt(0.00, QColor(255, 255, 255, 56))
        sg.setColorAt(0.25, QColor(255, 255, 255, 28))
        sg.setColorAt(0.70, QColor(255, 255, 255, 12))
        sg.setColorAt(1.00, QColor(255, 255, 255, 6))

        if len(_HOVER_ACRYLIC_GRAD_CACHE) > 64:
            _HOVER_ACRYLIC_GRAD_CACHE.clear()
        pair = (hg, sg)
        _HOVER_ACRYLIC_GRAD_CACHE[key] = pair
    return pair


_AUDIO_RING_HOVER_GRAD_CACHE: Dict[Tuple[float, float, float, float], QLinearGradient] = {}


def _get_audio_ring_hover_grad(rect: QRectF) -> QLinearGradient:
    key = (round(rect.left(), 1), round(rect.top(), 1), round(rect.width(), 1), round(rect.height(), 1))
    g = _AUDIO_RING_HOVER_GRAD_CACHE.get(key)
    if g is None:
        g = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        g.setColorAt(0.0, QColor(255, 255, 255, 26))
        g.setColorAt(1.0, QColor(255, 255, 255, 13))
        if len(_AUDIO_RING_HOVER_GRAD_CACHE) > 32:
            _AUDIO_RING_HOVER_GRAD_CACHE.clear()
        _AUDIO_RING_HOVER_GRAD_CACHE[key] = g
    return g


_ALBUM_SCRIM_CACHE: Dict[Tuple[float, float, float, float, bool], QLinearGradient] = {}


def _get_album_scrim_grad(rect: QRectF, playing: bool) -> QLinearGradient:
    key = (round(rect.left(), 1), round(rect.top(), 1), round(rect.width(), 1), round(rect.height(), 1), playing)
    scrim = _ALBUM_SCRIM_CACHE.get(key)
    if scrim is None:
        scrim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        if playing:
            scrim.setColorAt(0.0, QColor(8, 10, 14, 45))
            scrim.setColorAt(0.55, QColor(8, 10, 14, 95))
            scrim.setColorAt(1.0, QColor(8, 10, 14, 135))
        else:
            scrim.setColorAt(0.0, QColor(8, 10, 14, 75))
            scrim.setColorAt(1.0, QColor(8, 10, 14, 140))
        if len(_ALBUM_SCRIM_CACHE) > 32:
            _ALBUM_SCRIM_CACHE.clear()
        _ALBUM_SCRIM_CACHE[key] = scrim
    return scrim


_PATH_CTRL_SPK_BODY = QPainterPath()
_PATH_CTRL_SPK_BODY.moveTo(4.4, 7.4)
_PATH_CTRL_SPK_BODY.lineTo(7.0, 7.4)
_PATH_CTRL_SPK_BODY.lineTo(11.0, 3.8)
_PATH_CTRL_SPK_BODY.lineTo(11.0, 16.2)
_PATH_CTRL_SPK_BODY.lineTo(7.0, 12.6)
_PATH_CTRL_SPK_BODY.lineTo(4.4, 12.6)
_PATH_CTRL_SPK_BODY.closeSubpath()

_PATH_CTRL_SPK_W1 = QPainterPath()
_PATH_CTRL_SPK_W1.moveTo(14.2, 6.5)
_PATH_CTRL_SPK_W1.cubicTo(15.8, 8.3, 15.8, 11.3, 14.2, 13.1)

_PATH_CTRL_SPK_W2 = QPainterPath()
_PATH_CTRL_SPK_W2.moveTo(16.6, 4.2)
_PATH_CTRL_SPK_W2.cubicTo(19.4, 7.3, 19.4, 12.1, 16.6, 15.2)

_PATH_CTRL_SPK_W3 = QPainterPath()
_PATH_CTRL_SPK_W3.moveTo(19.0, 2.0)
_PATH_CTRL_SPK_W3.cubicTo(22.8, 5.8, 22.8, 13.8, 19.0, 17.6)

_PATH_TRAY_SPK = QPainterPath()
_PATH_TRAY_SPK.moveTo(4, 9)
_PATH_TRAY_SPK.lineTo(4, 15)
_PATH_TRAY_SPK.lineTo(8, 15)
_PATH_TRAY_SPK.lineTo(13, 19)
_PATH_TRAY_SPK.lineTo(13, 5)
_PATH_TRAY_SPK.lineTo(8, 9)
_PATH_TRAY_SPK.closeSubpath()

_PATH_TRAY_WAVE = QPainterPath()
_PATH_TRAY_WAVE.arcMoveTo(QRectF(11.5, 3.5, 10.0, 17.0), -60.0)
_PATH_TRAY_WAVE.arcTo(QRectF(11.5, 3.5, 10.0, 17.0), -60.0, 120.0)

_PATH_TRAY_CHV = QPainterPath()
_PATH_TRAY_CHV.moveTo(6, 14.5)
_PATH_TRAY_CHV.lineTo(12, 8.5)
_PATH_TRAY_CHV.lineTo(18, 14.5)

_OPENCODE_GLYPH_CACHE: Dict[Tuple[float, float], QPainterPath] = {}


def _get_opencode_glyph_path(cx: float, cy: float) -> QPainterPath:
    key = (round(cx, 2), round(cy, 2))
    p = _OPENCODE_GLYPH_CACHE.get(key)
    if p is None:
        p = QPainterPath()
        p.moveTo(cx - 5.5, cy - 4.5)
        p.lineTo(cx - 1.0, cy)
        p.lineTo(cx - 5.5, cy + 4.5)
        if len(_OPENCODE_GLYPH_CACHE) > 32:
            _OPENCODE_GLYPH_CACHE.clear()
        _OPENCODE_GLYPH_CACHE[key] = p
    return p


_HERMES_GLYPH_CACHE: Dict[Tuple[float, float], Tuple[QPainterPath, QPainterPath]] = {}


def _get_hermes_glyph_paths(cx: float, cy: float) -> Tuple[QPainterPath, QPainterPath]:
    key = (round(cx, 2), round(cy, 2))
    pair = _HERMES_GLYPH_CACHE.get(key)
    if pair is None:
        pl = QPainterPath()
        pl.moveTo(cx - 5.0, cy + 6.5)
        pl.lineTo(cx - 5.0, cy - 4.5)
        pl.quadTo(cx - 8.5, cy - 8.0, cx - 10.0, cy - 4.0)

        pr = QPainterPath()
        pr.moveTo(cx + 5.0, cy + 6.5)
        pr.lineTo(cx + 5.0, cy - 4.5)
        pr.quadTo(cx + 8.5, cy - 8.0, cx + 10.0, cy - 4.0)

        if len(_HERMES_GLYPH_CACHE) > 32:
            _HERMES_GLYPH_CACHE.clear()
        pair = (pl, pr)
        _HERMES_GLYPH_CACHE[key] = pair
    return pair


_MIC_CRADLE_CACHE: Dict[Tuple[float, float], QPainterPath] = {}


def _get_mic_cradle_path(cx: float, cy: float) -> QPainterPath:
    key = (round(cx, 2), round(cy, 2))
    p = _MIC_CRADLE_CACHE.get(key)
    if p is None:
        p = QPainterPath()
        p.moveTo(cx - 6.5, cy - 2.5)
        p.lineTo(cx - 6.5, cy + 0.5)
        p.arcTo(cx - 6.5, cy - 4.5, 13.0, 10.0, 180, 180)
        p.lineTo(cx + 6.5, cy - 2.5)
        if len(_MIC_CRADLE_CACHE) > 32:
            _MIC_CRADLE_CACHE.clear()
        _MIC_CRADLE_CACHE[key] = p
    return p


_BATTERY_BOLT_CACHE: Dict[Tuple[float, float, float, float], QPainterPath] = {}
_PLUG_PATH_CACHE: Dict[Tuple[float, float, float], QPainterPath] = {}


def _get_plug_path(x: float, cy: float, dpr: float) -> QPainterPath:
    def snap(v: float) -> float:
        return round(v * dpr) / dpr

    key = (round(x, 2), round(cy, 2), round(dpr, 2))
    path = _PLUG_PATH_CACHE.get(key)
    if path is None:
        body = QRectF(snap(x + 6.0), snap(cy - 6.0), snap(9.0), snap(12.0))
        path = QPainterPath()
        path.addRoundedRect(body, 2.6, 2.6)
        for py in (cy - 4.0, cy + 2.0):
            path.addRoundedRect(QRectF(body.right() - 0.5, snap(py), 5.5, 2.0), 0.9, 0.9)
        if len(_PLUG_PATH_CACHE) > 32:
            _PLUG_PATH_CACHE.clear()
        _PLUG_PATH_CACHE[key] = path
    return path


_MINI_CHEVRON_CACHE: Dict[Tuple[float, float, float], QPainterPath] = {}
_MINI_SPK_CACHE: Dict[Tuple[float, float], QPainterPath] = {}
_MINI_WAVE_CACHE: Dict[Tuple[float, float, int], QPainterPath] = {}


def _get_mini_chevron_path(cx: float, cy: float, scale: float = 1.0) -> QPainterPath:
    key = (round(cx, 2), round(cy, 2), round(scale, 3))
    p = _MINI_CHEVRON_CACHE.get(key)
    if p is None:
        p = QPainterPath()
        p.moveTo(cx - 5.5 * scale, cy + 2.25 * scale)
        p.lineTo(cx, cy - 3.25 * scale)
        p.lineTo(cx + 5.5 * scale, cy + 2.25 * scale)
        if len(_MINI_CHEVRON_CACHE) > 32:
            _MINI_CHEVRON_CACHE.clear()
        _MINI_CHEVRON_CACHE[key] = p
    return p


def _get_mini_spk_path(cx: float, cy: float) -> QPainterPath:
    key = (round(cx, 2), round(cy, 2))
    p = _MINI_SPK_CACHE.get(key)
    if p is None:
        p = QPainterPath()
        p.moveTo(cx - 6.0, cy - 3.0)
        p.lineTo(cx - 3.0, cy - 3.0)
        p.lineTo(cx + 1.0, cy - 7.0)
        p.lineTo(cx + 1.0, cy + 7.0)
        p.lineTo(cx - 3.0, cy + 3.0)
        p.lineTo(cx - 6.0, cy + 3.0)
        p.closeSubpath()
        if len(_MINI_SPK_CACHE) > 32:
            _MINI_SPK_CACHE.clear()
        _MINI_SPK_CACHE[key] = p
    return p


def _get_mini_wave_path(cx: float, cy: float, wave_idx: int) -> QPainterPath:
    key = (round(cx, 2), round(cy, 2), wave_idx)
    p = _MINI_WAVE_CACHE.get(key)
    if p is None:
        p = QPainterPath()
        if wave_idx == 1:
            p.arcMoveTo(QRectF(cx - 1.0, cy - 5.0, 6.0, 10.0), -50.0)
            p.arcTo(QRectF(cx - 1.0, cy - 5.0, 6.0, 10.0), -50.0, 100.0)
        else:
            p.arcMoveTo(QRectF(cx + 1.0, cy - 8.0, 8.0, 16.0), -50.0)
            p.arcTo(QRectF(cx + 1.0, cy - 8.0, 8.0, 16.0), -50.0, 100.0)
        if len(_MINI_WAVE_CACHE) > 32:
            _MINI_WAVE_CACHE.clear()
        _MINI_WAVE_CACHE[key] = p
    return p


_DRAWER_CHEVRON_CACHE: Dict[Tuple[float, float, bool], QPainterPath] = {}


def _get_drawer_chevron_path(cx: float, cy: float, is_expanded: bool) -> QPainterPath:
    key = (round(cx, 2), round(cy, 2), is_expanded)
    p = _DRAWER_CHEVRON_CACHE.get(key)
    if p is None:
        p = QPainterPath()
        if not is_expanded:
            p.moveTo(cx + 2.5, cy - 4.5)
            p.lineTo(cx - 2.5, cy)
            p.lineTo(cx + 2.5, cy + 4.5)
        else:
            p.moveTo(cx - 2.5, cy - 4.5)
            p.lineTo(cx + 2.5, cy)
            p.lineTo(cx - 2.5, cy + 4.5)
        if len(_DRAWER_CHEVRON_CACHE) > 32:
            _DRAWER_CHEVRON_CACHE.clear()
        _DRAWER_CHEVRON_CACHE[key] = p
    return p


def format_reset_display(
    reset_val: Any,
    now_utc: Optional[dt.datetime] = None,
) -> str:
    """Format reset time for D4 concentric card rows.

    If the reset is less than 24h away, returns remaining time like '47 dk', '1 sa 59 dk'.
    Otherwise returns short Turkish weekday + time like 'Per 16:40', 'Cmt 09:00'.
    Unknown -> '—'.
    """
    if not reset_val or not isinstance(reset_val, (str, dt.datetime)):
        return "—"

    if now_utc is None:
        now_utc = dt.datetime.now(dt.timezone.utc)

    target_dt: Optional[dt.datetime] = None
    if isinstance(reset_val, dt.datetime):
        target_dt = reset_val
    else:
        s = reset_val.strip()
        # 1. Direct relative time pattern like '47 dk', '1 sa 59 dk', '4s 59d', '4sa 12dk'
        m_rel = re.match(r"^(\d+)\s*(sa|s|h|dk|d|m|g)(\s*(\d+)\s*(dk|d|m))?$", s, re.IGNORECASE)
        if m_rel:
            g1, u1 = m_rel.group(1), m_rel.group(2).lower()
            unit1 = "sa" if u1 in ("sa", "s", "h") else ("dk" if u1 in ("dk", "d", "m") else "g")
            parts = [f"{g1} {unit1}"]
            if m_rel.group(4):
                parts.append(f"{m_rel.group(4)} dk")
            return " ".join(parts)

        # 2. Try parsing ISO string
        try:
            clean = s.replace("Z", "+00:00")
            target_dt = dt.datetime.fromisoformat(clean)
        except Exception:
            target_dt = None

    if target_dt is not None:
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=dt.timezone.utc)
        diff_sec = (target_dt - now_utc).total_seconds()
        if diff_sec <= 0:
            return "yenilendi"
        if diff_sec < 86400.0:  # less than 24h away
            sec = int(round(diff_sec))
            h, rem = divmod(sec, 3600)
            m = (rem % 3600) // 60
            if h > 0 and m > 0:
                return f"{h} sa {m} dk"
            elif h > 0:
                return f"{h} sa"
            else:
                return f"{max(1, m)} dk"
        else:
            tz_tr = getattr(sources, "LOCAL_TZ", dt.timezone(dt.timedelta(hours=3)))
            # Anthropic sıfırlamayı 05:59:59.79 UTC verir: yalnızca 59. saniyedeki değerler yukarı
            # yuvarlanır ('Cmt 09:00'); diğerleri kesilir (Antigravity 16:40:xx -> 'Per 16:40').
            bump = dt.timedelta(seconds=1) if target_dt.second >= 59 else dt.timedelta(0)
            local_dt = (target_dt + bump).astimezone(tz_tr)
            w_idx = local_dt.weekday()
            w_str = TR_DAYS_SHORT.get(w_idx, "")
            return f"{w_str} {local_dt.hour:02d}:{local_dt.minute:02d}".strip()

    # 3. Fallback for strings that already carry TR weekday and time (e.g. '29 Eki Per 16:40')
    m_tr = re.search(r"(Pzt|Sal|Çar|Per|Cum|Cmt|Paz)\s+(\d{1,2}:\d{2})", str(reset_val))
    if m_tr:
        return f"{m_tr.group(1)} {m_tr.group(2)}"

    return "—"


def usage_color(val: Optional[float], base_col: QColor, warn_at: float = RING_WARN_AT,
                crit_at: float = RING_CRIT_AT) -> QColor:
    """Bant halkaları ve yüzdeleri için tek renk kuralı: normal -> base, >=warn turuncu, >=crit kırmızı."""
    if val is None:
        return base_col
    v = float(val)
    if v >= crit_at:
        return COLOR_RING_CRITICAL
    if v >= warn_at:
        return COLOR_RING_WARN
    return base_col


def _draw_ring_peak_notch(
    p: QPainter,
    cx: float,
    cy: float,
    radius: float,
    stroke_w: float,
    pct: float,
    scale: float = 1.0,
    color: Optional[QColor] = None,
    *,
    start_deg: float = 90.0,
    sweep_deg: float = 360.0,
) -> None:
    """Draw a peak notch using the same angle domain as its value arc."""
    val_clamped = max(0.0, min(100.0, float(pct)))
    if val_clamped <= 0.0:
        return
    theta_deg = start_deg - (val_clamped / 100.0) * sweep_deg
    theta_rad = math.radians(theta_deg)
    cos_t = math.cos(theta_rad)
    sin_t = math.sin(theta_rad)

    r_inner = radius - stroke_w / 2.0
    r_outer = radius + stroke_w / 2.0

    p1 = QPointF(cx + r_inner * cos_t, cy - r_inner * sin_t)
    p2 = QPointF(cx + r_outer * cos_t, cy - r_outer * sin_t)

    col = color if color is not None else COLOR_PEAK_NOTCH
    pen = QPen(col, max(1.0, 1.0 * scale), Qt.SolidLine, Qt.FlatCap)
    p.setPen(pen)
    p.drawLine(p1, p2)


SPLIT_RING_RADIUS = 16.5
SPLIT_RING_STROKE = 2.4
SPLIT_RING_SWEEP = 168.0


def _card_slot_rect(rect: QRectF, show_text: bool, base_pad_x: float = 10.0) -> QRectF:
    """Computes a vertically centered square ring slot sized cleanly for 40/44/52 px cards."""
    slot_sz = min(40.0, max(32.0, rect.height() - 4.0))
    slot_x = (
        rect.x() + (rect.width() - slot_sz) / 2.0
        if (not show_text and rect.width() <= 64.0)
        else (rect.x() + base_pad_x)
    )
    slot_y = rect.y() + (rect.height() - slot_sz) / 2.0
    return QRectF(slot_x, slot_y, slot_sz, slot_sz)


def split_ring_arc_angles(value: Optional[float], upper: bool) -> Tuple[int, int]:
    """Qt angles: former outer channel stays above, former inner stays below."""
    start = 174.0 if upper else -6.0
    fraction = 0.0 if value is None else max(0.0, min(100.0, float(value))) / 100.0
    return int(start * 16), -int(round(SPLIT_RING_SWEEP * fraction * 16))


def ag_account_badge_rect(slot_rect: QRectF) -> QRectF:
    """12x12 corner chip kept clear of the ring and within card bounds."""
    scale = slot_rect.width() / 40.0
    sz = 12.0 * scale
    return QRectF(
        slot_rect.center().x() + 14.0 * scale,
        slot_rect.top() - 4.0 * scale,
        sz,
        sz,
    )


def draw_concentric_rings_slot(
    p: QPainter,
    slot_rect: QRectF,
    outer_pct: Optional[float],
    outer_color: QColor,
    inner_pct: Optional[float],
    inner_color: QColor,
    logo_pixmap: Optional[QPixmap],
    fallback_icon_fn: Optional[Any] = None,
    outer_warn_at: float = RING_WARN_AT,
    outer_crit_at: float = RING_CRIT_AT,
    inner_warn_at: float = RING_WARN_AT,
    inner_crit_at: float = RING_CRIT_AT,
    outer_peak_pct: Optional[float] = None,
    inner_peak_pct: Optional[float] = None,
    tile_style: Optional[str] = None,
) -> None:
    """Draw approved upper/lower arcs; keep the legacy public calling contract.

    Unified across Dark and Graphite: radius 16.5 px, stroke 2.4 px, single threshold palette.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    center = slot_rect.center()
    cx, cy = center.x(), center.y()
    scale = slot_rect.width() / 40.0
    aurora = theme.is_aurora()
    radius = SPLIT_RING_RADIUS * scale
    stroke = SPLIT_RING_STROKE * scale
    track_col = QColor(255, 255, 255, 72) if aurora else COLOR_CONCENTRIC_TRACK
    arc_rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
    p.setBrush(Qt.NoBrush)

    channels = (
        (True, outer_pct, outer_color, outer_warn_at, outer_crit_at, outer_peak_pct),
        (False, inner_pct, inner_color, inner_warn_at, inner_crit_at, inner_peak_pct),
    )
    for upper, value, base_color, warn_at, crit_at, peak in channels:
        start, full_span = split_ring_arc_angles(100.0, upper)
        p.setPen(QPen(track_col, stroke, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(arc_rect, start, full_span)
        if value is not None and value > 0.0:
            clamped = max(0.0, min(100.0, float(value)))
            _, span = split_ring_arc_angles(clamped, upper)
            if span:
                if aurora:
                    if clamped >= crit_at:
                        color = theme.color("STATUS_DANGER", "aurora")
                    elif clamped >= warn_at:
                        color = theme.color("STATUS_WARN", "aurora")
                    else:
                        color = QColor(255, 255, 255, 245)
                else:
                    color = usage_color(clamped, base_color, warn_at=warn_at, crit_at=crit_at)
                p.setPen(QPen(color, stroke, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(arc_rect, start, span)
        if peak is not None and peak > 0.0:
            _draw_ring_peak_notch(p, cx, cy, radius, stroke, peak, scale=scale,
                                  start_deg=start / 16.0, sweep_deg=SPLIT_RING_SWEEP)

    if aurora and tile_style in ("glass", "white"):
        tile_sz = 32.0 * scale
        tile_r = QRectF(cx - tile_sz / 2.0, cy - tile_sz / 2.0, tile_sz, tile_sz)
        theme.draw_aurora_glass_tile(
            p, tile_r, radius=10.0 * scale, solid_white=(tile_style == "white")
        )

    if logo_pixmap is not None and not logo_pixmap.isNull():
        lw = logo_pixmap.width() / logo_pixmap.devicePixelRatioF()
        lh = logo_pixmap.height() / logo_pixmap.devicePixelRatioF()
        p.drawPixmap(QPointF(cx - lw / 2.0, cy - lh / 2.0), logo_pixmap)
    elif fallback_icon_fn is not None:
        fallback_icon_fn(p, slot_rect)
    p.restore()


def _draw_grok_quota_ring(p: QPainter, slot: QRectF, used: Optional[float]) -> None:
    """Grok reports one allowance: one full circle, not two windows."""
    aurora = theme.is_aurora()
    center = slot.center()
    radius = SPLIT_RING_RADIUS * slot.width() / 40.0
    stroke = SPLIT_RING_STROKE * slot.width() / 40.0
    rect = QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius)
    p.setBrush(Qt.NoBrush)
    track = QColor(255, 255, 255, 72) if aurora else COLOR_CONCENTRIC_TRACK
    p.setPen(QPen(track, stroke, Qt.SolidLine, Qt.RoundCap))
    p.drawEllipse(rect)
    if used is not None and used > 0:
        if aurora:
            if used >= RING_CRIT_AT:
                color = theme.color("STATUS_DANGER", "aurora")
            elif used >= RING_WARN_AT:
                color = theme.color("STATUS_WARN", "aurora")
            else:
                color = QColor("#FFFFFF")
        else:
            color = usage_color(used, COLOR_RING_OUTER)
        p.setPen(QPen(color, stroke, Qt.SolidLine, Qt.RoundCap))
        if used >= 100:
            p.drawEllipse(rect)
        else:
            p.drawArc(rect, 90 * 16, -round(used * 57.6))


def draw_concentric_text_rows(
    p: QPainter,
    text_rect: QRectF,
    row1: Tuple[Optional[float], QColor, str, str],
    row2: Tuple[Optional[float], QColor, str, str],
    enabled: bool = True,
) -> None:
    """Draw two text rows for concentric card (v24):

    Each row: percentage 12 Bold tabular in ring colour, label 10.5 Medium, reset time 10 faint
    right-aligned (only when it fits). All three share one baseline per row.
    """
    if not enabled:
        return
    f_pct = _get_font(12.0, QFont.Weight.Bold, tabular=True, letter_spacing=-0.2)
    f_lbl = _get_font(FONT_SZ_LBL, QFont.Weight.Medium)
    f_rst = _get_font(10.0, QFont.Weight.Normal)

    rx = text_rect.x()
    rw = text_rect.width()
    # Sabit yüzde sütunu (%100 genişliği): tüm nokta etiketleri kartlarda aynı hizada dizilir
    f_pct_probe = _get_fm(f_pct)
    col_w = f_pct_probe.horizontalAdvance("%100")
    row_step = 18.5  # iki satırın taban çizgileri arası (optik ritim: 18.5px)
    cap = _get_fm(f_pct).capHeight()
    base1 = text_rect.center().y() - (row_step - cap) / 2.0  # görsel blok tam optik ortada (mid=32.0)

    fm_lbl = _get_fm(f_lbl)
    fm_rst = _get_fm(f_rst)
    rows = ((row1, base1), (row2, base1 + row_step))

    # Her iki satır sütun kuralına sığıyor mu? Sığmıyorsa ama flush (sola dayalı) sığıyorsa
    # dar kart istisnası: yüzde flush çizilir — tam etiket kurtarılır, kırpmaktan iyidir.
    _pre = []
    for (pct_val, _bc, lbl_text, _rs), _by in rows:
        if pct_val is not None:
            _pct = f"%{int(round(float(pct_val)))}"
        else:
            _pct = "—"
        _wl = fm_lbl.horizontalAdvance(lbl_text) if lbl_text else 0.0
        _wp = f_pct_probe.horizontalAdvance(_pct)
        _pre.append((_wl, _wp))
    col_total = col_w + 6.0
    fits_col = all(_wl == 0 or _wl <= rw - col_total for _wl, _wp in _pre)
    fits_flush = all(_wl == 0 or _wl <= rw - _wp - 6.0 for _wl, _wp in _pre)
    use_flush = (not fits_col) and fits_flush

    p.save()
    for (pct_val, base_col, lbl_text, rst_text), base_y in rows:
        if pct_val is not None:
            pct_num = int(round(float(pct_val)))
            pct_str = f"%{pct_num}"
            pct_col = usage_color(pct_num, base_col)
        else:
            pct_str = "—"
            pct_col = COLOR_TXT_MUTED

        # 1. Percent — sabit sütuna sağa hizalı; dar kartta istisna ile flush
        p.setFont(f_pct)
        fm_pct = p.fontMetrics()  # cihaz ölçüsü (1.25 ölçekte çizimle aynı)
        p.setPen(pct_col)
        wp = fm_pct.horizontalAdvance(pct_str)
        if use_flush:
            label_x = rx + wp + 6.0
            p.drawText(QPointF(rx, base_y), pct_str)
            space = rw - wp - 6.0
        else:
            label_x = rx + col_w + 6.0
            p.drawText(QPointF(rx + col_w - wp, base_y), pct_str)
            space = rw - (col_w + 6.0)
        # Yerleşim önceliği: tam etiket + saat sığıyorsa ikisi de; sığmıyorsa saat düşer,
        # etiket tam kalır; etiket de sığmıyorsa kırpılır. Hiçbir durumda üst üste binmez.
        wl = fm_lbl.horizontalAdvance(lbl_text) if lbl_text else 0.0
        wr = fm_rst.horizontalAdvance(rst_text) if rst_text else 0.0
        show_rst = bool(rst_text) and (space - wl) >= (wr + 6.0)
        if show_rst:
            label_w = wl
        elif wl and wl <= space:
            label_w = wl
        else:
            label_w = max(0.0, space)
        if lbl_text and label_w >= 14.0:
            elided_lbl = _elided_text(fm_lbl, lbl_text, label_w)
            if elided_lbl:
                p.setFont(f_lbl)
                p.setPen(COLOR_TXT_LABEL)
                p.drawText(QPointF(label_x, base_y), elided_lbl)
        if show_rst:
            p.setFont(f_rst)
            p.setPen(COLOR_TXT_FAINT)
            p.drawText(QPointF(rx + rw - wr, base_y), rst_text)

    p.restore()


def get_progress_bar_color(pct: float) -> QColor:
    """Select green, amber (>=70%), or red (>=90%) for usage bar."""
    if pct >= 90.0:
        return COLOR_BAR_RED
    if pct >= 70.0:
        return COLOR_BAR_AMBER
    return COLOR_BAR_GREEN


def draw_card_base(
    p: QPainter,
    rect: QRectF,
    radius: float = CARD_RADIUS,
    hover: bool = False,
    press_scale: float = 1.0,
) -> None:
    """v24 kutusuz kart: yalnız üzerine gelince zarif akrilik vurgu ve ince specular üst kenar."""
    if not hover:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if press_scale != 1.0:
        pc = rect.center()
        p.translate(pc)
        p.scale(press_scale, press_scale)
        p.translate(-pc)
    c_path = theme.rounded_path(rect, radius)
    # Akrilik gövde: tepede hafif aydınlık, gövdede pürüzsüzce eriyen yumuşak gradyan
    hover_grad, stroke_grad = _get_hover_acrylic_grads(rect)
    p.fillPath(c_path, hover_grad)

    # İnce specular üst kenar ve akrilik rim: üst kenarda parlaklık, yan ve alt kenarda sönümlenme
    p.setPen(QPen(QBrush(stroke_grad), 0.8))
    p.drawPath(c_path)
    p.restore()


def draw_left_island(p: QPainter, rect: QRectF, radius: float = CARD_RADIUS) -> None:
    """Draws the thin glass island grouping left-wing AI & system rings (UI Spec v1 Sec 4.3)."""
    if rect.width() <= 2.0 or rect.height() <= 2.0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    path = theme.rounded_path(rect, radius)
    p.fillPath(path, theme.color("ISLAND_BG"))
    border_r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    p.setPen(QPen(theme.color("ISLAND_BORDER"), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawPath(theme.rounded_path(border_r, max(0.0, radius - 0.5)))
    p.restore()


def draw_card_divider(p: QPainter, x: float, cy: float, height: float = CARD_DIVIDER_H) -> None:
    """Kartlar arası ince dikey ayraç: 1 cihaz pikseli kalın, cihaz pikseline oturur (1.25'te bulanmaz)."""
    # Dock genelinde sakin ve eşit görünüm: standart CARD_DIVIDER_H yüksekliği ve sakin ayraç rengi
    h = CARD_DIVIDER_H if (height is None or height <= 0 or abs(height - CARD_DIVIDER_H) <= 4.0) else height
    dpr = _device_ratio(p)
    px = round(x * dpr) / dpr
    top = round((cy - h / 2.0) * dpr) / dpr
    bottom = round((cy + h / 2.0) * dpr) / dpr
    div_col = theme.color("DIVIDER")
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.fillRect(QRectF(px, top, 1.0 / dpr, bottom - top), div_col)
    p.restore()


# ==============================================================================
# 1. CLAUDE CARD
# ==============================================================================

APP_DIR = Path(__file__).resolve().parent
_CLAUDE_SVG_CACHE: Dict[Tuple[Any, ...], QPixmap] = {}


def get_claude_symbol_pixmap(
    target_size: float = 29.0,
    dpr: float = 1.0,
    color: Optional[str] = None,
    asset: str = "claude-symbol.svg",
) -> Optional[QPixmap]:
    """Render and cache Claude official symbol Option C (#D97757 or custom color).

    `asset` lets other brands (ChatGPT: openai-symbol.svg, 24 Kas 2026) reuse the renderer.
    """
    fill_hex = str(color).strip() if color else "#D97757"
    key: Tuple[Any, ...] = (
        (target_size, dpr)
        if fill_hex.upper() == "#D97757" and asset == "claude-symbol.svg"
        else (target_size, dpr, fill_hex.upper(), asset)
    )
    if key in _CLAUDE_SVG_CACHE:
        return _CLAUDE_SVG_CACHE[key]

    svg_file = APP_DIR / "assets" / asset
    if not svg_file.is_file():
        return None

    try:
        raw_svg = svg_file.read_text(encoding="utf-8")
        # Ensure fill colour matches requested color (replacing hsl(...) or unset)
        fixed_svg = re.sub(r'fill="[^"]*"', f'fill="{fill_hex}"', raw_svg)
        if f'fill="{fill_hex}"' not in fixed_svg:
            fixed_svg = fixed_svg.replace("<path ", f'<path fill="{fill_hex}" ')

        renderer = QSvgRenderer(QByteArray(fixed_svg.encode("utf-8")))
        if not renderer.isValid():
            return None

        px_w = max(1, int(round(target_size * dpr)))
        px_h = max(1, int(round(target_size * dpr)))
        pm = QPixmap(px_w, px_h)
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(dpr)

        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        renderer.render(p, QRectF(0.0, 0.0, target_size, target_size))
        p.end()

        _CLAUDE_SVG_CACHE[key] = pm
        return pm
    except Exception as exc:
        try:
            sources.log_err("claude_svg_render", exc)
        except Exception:
            pass
        return None


def draw_claude_star_glyph(p: QPainter, rect: QRectF, size: float = 18.0) -> None:
    """Draw crisp Claude star glyph centered inside slot."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    cx = rect.center().x()
    cy = rect.center().y()
    stroke_w = 2.1
    r = (size - stroke_w) / 2.0
    d = r * 0.7071
    col = QColor(255, 255, 255, 245) if theme.is_aurora() else COLOR_CLAUDE_CORAL
    pen = QPen(col, stroke_w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
    p.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))
    p.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
    p.drawLine(QPointF(cx - d, cy + d), QPointF(cx + d, cy - d))
    p.restore()


def draw_claude_tile_star(p: QPainter, rect: QRectF) -> None:
    """Draw Claude star glyph fallback."""
    draw_claude_star_glyph(p, rect, size=18.0)


def draw_chatgpt_fallback_glyph(p: QPainter, rect: QRectF) -> None:
    """Neutral chat bubble when the OpenAI SVG cannot be loaded."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    cx, cy = rect.center().x(), rect.center().y()
    path = QPainterPath()
    path.moveTo(cx - 7.0, cy - 6.0)
    path.lineTo(cx + 7.0, cy - 6.0)
    path.quadTo(cx + 9.0, cy - 6.0, cx + 9.0, cy - 4.0)
    path.lineTo(cx + 9.0, cy + 4.0)
    path.quadTo(cx + 9.0, cy + 6.0, cx + 7.0, cy + 6.0)
    path.lineTo(cx - 2.0, cy + 6.0)
    path.lineTo(cx - 6.0, cy + 9.0)
    path.lineTo(cx - 6.0, cy + 6.0)
    path.lineTo(cx - 7.0, cy + 6.0)
    path.quadTo(cx - 9.0, cy + 6.0, cx - 9.0, cy + 4.0)
    path.lineTo(cx - 9.0, cy - 4.0)
    path.quadTo(cx - 9.0, cy - 6.0, cx - 7.0, cy - 6.0)
    path.closeSubpath()
    p.setPen(QPen(QColor("#FFFFFF"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.restore()


def measure_claude_card_width(
    claude_data: Optional[Dict[str, Any]] = None,
    show_text: bool = False,
) -> float:
    """Claude kota kartının genişliğini döndürür (metinsiz modda dar ~104px, show_text=True'da 204px)."""
    return CLAUDE_CARD_WIDTH if show_text else CLAUDE_CARD_TEXTLESS_WIDTH


def measure_ag_card_width(
    ag_data: Optional[Dict[str, Any]] = None,
    show_text: bool = False,
) -> float:
    """Antigravity kota kartının genişliğini döndürür (metinsiz modda dar ~104px, show_text=True'da 204px)."""
    return AG_CARD_WIDTH if show_text else AG_CARD_TEXTLESS_WIDTH


def measure_opencode_card_width(
    oc_data: Optional[Dict[str, Any]] = None,
    show_text: bool = False,
) -> float:
    """OpenCode kota kartının genişliğini döndürür (metinsiz modda dar ~104px, show_text=True'da 184px)."""
    return OC_CARD_WIDTH if show_text else OC_CARD_TEXTLESS_WIDTH


measure_oc_card_width = measure_opencode_card_width


def draw_claude_card(
    p: QPainter,
    rect: QRectF,
    claude_data: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    show_text: bool = False,
    brand: str = "claude",
) -> None:
    """Renders 184x52 Claude card according to D4 'Konsantrik çift halka' spec.

    brand="chatgpt" (24 Kas 2026): same rings/contract, OpenAI mark and "ChatGPT" label.
    """
    is_gpt = str(brand or "").lower() == "chatgpt"
    brand_label = "ChatGPT" if is_gpt else "Claude"
    draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    slot_rect = _card_slot_rect(rect, show_text, base_pad_x=10.0)
    dev = p.device()
    dpr = dev.devicePixelRatioF() if dev is not None else 1.0
    aurora = theme.is_aurora()
    sym_sz = min(20.0, slot_rect.width() * 0.5)
    if is_gpt:
        claude_pm = get_claude_symbol_pixmap(sym_sz, dpr, color="#FFFFFF",
                                             asset="openai-symbol.svg")
    else:
        claude_pm = (
            get_claude_symbol_pixmap(sym_sz, dpr, color="#FFBC9E")
            if aurora
            else get_claude_symbol_pixmap(min(18.0, slot_rect.width() * 0.45), dpr)
        )

    # Data
    s_pct = claude_data.get("session")
    w_pct = claude_data.get("week")
    s_reset = claude_data.get("session_reset", "")
    w_reset = claude_data.get("week_reset", "")
    has_err = ("err" in claude_data) or (s_pct is None and w_pct is None and not s_reset and not w_reset)

    outer_pct = float(s_pct) if s_pct is not None else None
    inner_pct = float(w_pct) if w_pct is not None else None

    # Concentric rings slot (Outer: session, Inner: week)
    draw_concentric_rings_slot(
        p,
        slot_rect,
        outer_pct=outer_pct if not has_err else None,
        outer_color=COLOR_RING_OUTER,
        inner_pct=inner_pct if not has_err else None,
        inner_color=COLOR_CLAUDE_SKY,
        logo_pixmap=claude_pm,
        fallback_icon_fn=draw_chatgpt_fallback_glyph if is_gpt else draw_claude_tile_star,
        tile_style=None,
    )

    # Right side text area: gap 7px -> x = 10 + 40 + 7 = rect.x() + 57.0, right pad 8px
    bx = rect.x() + 57.0
    bw = max(20.0, rect.right() - 8.0 - bx)

    p.save()
    if has_err:
        p.setRenderHint(QPainter.Antialiasing, True)
        if show_text:
            f_title = _get_font(FONT_SZ_LBL, QFont.Weight.Medium)
            f_sub = _get_font(10.0, QFont.Weight.Normal)
            fm_sub = _get_fm(f_sub)
            p.setFont(f_title)
            p.setPen(COLOR_TXT_PRIMARY)
            p.drawText(QRectF(bx, rect.y() + 9.0, bw - 10.0, 18.0), Qt.AlignLeft | Qt.AlignVCenter, brand_label)
            p.setFont(f_sub)
            p.setPen(COLOR_TXT_MUTED)
            p.drawText(QRectF(bx, rect.y() + 27.0, bw, 16.0), Qt.AlignLeft | Qt.AlignVCenter, _elided_text(fm_sub, "Okunamadı", bw))
        p.setPen(Qt.NoPen)
        p.setBrush(COLOR_BAR_AMBER)
        p.drawEllipse(QPointF(rect.right() - 8.0, rect.top() + 8.0), 3.0, 3.0)
        p.restore()
        return

    if not show_text:
        p.restore()
        return

    # Reset strings
    s_reset_str = format_reset_display(s_reset)
    w_reset_str = format_reset_display(w_reset)

    text_rect = QRectF(bx, rect.y() + (rect.height() - 36.0) / 2.0, bw, 36.0)
    row1 = (outer_pct, COLOR_RING_OUTER, "Oturum", s_reset_str)
    row2 = (inner_pct, COLOR_CLAUDE_SKY, "Hafta", w_reset_str)
    draw_concentric_text_rows(p, text_rect, row1, row2)

    p.restore()


# ==============================================================================
# 2. MEDIA CARD
# ==============================================================================

_ART_CACHE: LRUCache = LRUCache(64)
_ART_DECODE_CACHE = _ART_CACHE
_ROUNDED_ART_CACHE: LRUCache = LRUCache(64)


def _decode_media_art(art_bytes: Any) -> Tuple[Optional[QImage], Optional[QColor]]:
    """Decode raw SMTC thumbnail bytes or base64 str into QImage and extract vibrant dominant accent color."""
    if not art_bytes:
        return None, None

    # Handle string (base64 str or file path)
    if isinstance(art_bytes, str):
        s = art_bytes.strip()
        if not s:
            return None, None
        key = ("str", len(s), hash(s[:128]), hash(s[-128:]), hash(s))
        cached = _ART_CACHE.get(key)
        if cached is not None:
            return cached

        raw: Optional[bytes] = None
        if s.startswith("data:"):
            comma = s.find(",")
            if comma != -1:
                try:
                    raw = base64.b64decode(s[comma + 1:])
                except Exception:
                    raw = None
        else:
            try:
                raw = base64.b64decode(s)
            except Exception:
                raw = None
            if (raw is None or len(raw) < 16) and len(s) < 1024 and ("/" in s or "\\" in s or s.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp"))):
                try:
                    p_file = Path(s)
                    if p_file.is_file():
                        raw = p_file.read_bytes()
                except Exception:
                    raw = None

        if not raw or len(raw) < 16:
            _ART_CACHE[key] = (None, None)
            return None, None
        b = raw
    elif isinstance(art_bytes, (bytes, bytearray, memoryview)):
        b = bytes(art_bytes)
        if len(b) < 16:
            return None, None
        key = ("bytes", len(b), hash(b[:128]), hash(b[-128:]), hash(b))
        cached = _ART_CACHE.get(key)
        if cached is not None:
            return cached
    else:
        return None, None

    img = QImage.fromData(b)
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        _ART_CACHE[key] = (None, None)
        return None, None

    # Downscale excessively large cover art to max 256x256 to prevent memory & paint stalls
    if img.width() > 256 or img.height() > 256:
        img = img.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

    # Küçük 16x16 örneklemeden en canlı/doygun rengi bul
    small = img.scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    r_sum = g_sum = b_sum = w_sum = 0.0
    for y in range(small.height()):
        for x in range(small.width()):
            c = QColor(small.pixel(x, y))
            h, s, v, _ = c.getHsvF()
            if v < 0.18 or v > 0.96:
                continue
            w = (s + 0.15) * v
            r_sum += c.red() * w
            g_sum += c.green() * w
            b_sum += c.blue() * w
            w_sum += w
    if w_sum > 0.5:
        avg = QColor(int(r_sum / w_sum), int(g_sum / w_sum), int(b_sum / w_sum))
        h, s, v, _ = avg.getHsvF()
        # Koyu zeminde okunaklı ve canlı olması için doygunluk ve parlaklık dengelenir
        accent = QColor.fromHsvF(max(0.0, h), max(0.55, min(0.90, s * 1.25)), max(0.78, min(0.96, v * 1.15)))
    else:
        accent = None

    _ART_CACHE[key] = (img, accent)
    return img, accent


def get_rounded_art_pixmap(
    art_img: QImage,
    width: float,
    height: float,
    corner_radius: float = 6.0,
    dpr: float = 1.0,
    playing: bool = True,
) -> Optional[QPixmap]:
    """Return cached DPR-aware pre-clipped rounded album art QPixmap with scrim."""
    if art_img is None or art_img.isNull():
        return None
    w = int(round(float(width)))
    h = int(round(float(height)))
    if w <= 0 or h <= 0:
        return None
    r = round(float(corner_radius), 1)
    d = round(float(dpr), 2)
    key = (art_img.cacheKey(), w, h, r, d, bool(playing))
    cached = _ROUNDED_ART_CACHE.get(key)
    if cached is not None:
        return cached

    dev_w = max(1, int(round(w * d)))
    dev_h = max(1, int(round(h * d)))
    pm = QPixmap(dev_w, dev_h)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(d)

    p2 = QPainter(pm)
    p2.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p2.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    local_rect = QRectF(0.0, 0.0, float(w), float(h))
    clip_path = theme.rounded_path(local_rect, corner_radius)
    p2.setClipPath(clip_path)

    iw, ih = art_img.width(), art_img.height()
    sz = min(iw, ih)
    src = QRectF((iw - sz) / 2.0, (ih - sz) / 2.0, float(sz), float(sz))
    p2.drawImage(local_rect, art_img, src)

    scrim = _get_album_scrim_grad(local_rect, playing)
    p2.fillRect(local_rect, scrim)
    p2.end()

    _ROUNDED_ART_CACHE[key] = pm
    return pm


def get_blurred_art_pixmap(
    art_img: QImage,
    width: float,
    height: float,
    corner_radius: float = 13.0,
    dpr: float = 1.0,
) -> Optional[QPixmap]:
    """Cache rounded blurred backdrop for media card."""
    if art_img is None or art_img.isNull():
        return None
    w = int(round(float(width)))
    h = int(round(float(height)))
    if w <= 0 or h <= 0:
        return None
    r = round(float(corner_radius), 1)
    d = round(float(dpr), 2)
    key = ("blur", art_img.cacheKey(), w, h, r, d)
    cached = _ROUNDED_ART_CACHE.get(key)
    if cached is not None:
        return cached

    dev_w = max(1, int(round(w * d)))
    dev_h = max(1, int(round(h * d)))
    pm = QPixmap(dev_w, dev_h)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(d)

    small = art_img.scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    p2 = QPainter(pm)
    p2.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p2.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    local_rect = QRectF(0.0, 0.0, float(w), float(h))
    p2.setClipPath(theme.rounded_path(local_rect, corner_radius))
    p2.drawImage(local_rect, small)
    p2.fillRect(local_rect, QColor(0, 0, 0, 160))
    p2.end()

    _ROUNDED_ART_CACHE[key] = pm
    return pm


def draw_equalizer_tile(
    p: QPainter,
    rect: QRectF,
    playing: bool = True,
    phase: Optional[float] = None,
    art_img: Optional[QImage] = None,
    accent_color: Optional[QColor] = None,
    corner_radius: float = 6.0,
) -> None:
    """Recessed well tile with cover art (if available) and 5 symmetric Dynamic Edge equalizer bars."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    tile_path = theme.rounded_path(rect, corner_radius)

    if art_img is not None and not art_img.isNull():
        dpr = _device_ratio(p)
        pm = get_rounded_art_pixmap(art_img, rect.width(), rect.height(), corner_radius, dpr, playing)
        if pm is not None:
            p.drawPixmap(rect.topLeft(), pm)
        else:
            p.save()
            p.setClipPath(tile_path)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            # Kare kırpma (ortadan)
            iw, ih = art_img.width(), art_img.height()
            sz = min(iw, ih)
            src = QRectF((iw - sz) / 2.0, (ih - sz) / 2.0, float(sz), float(sz))
            p.drawImage(rect, art_img, src)
            # Yumuşak dikey scrim: kapağın üstü aydınlık, barlar alt-orta kısımda net okunur
            scrim = _get_album_scrim_grad(rect, playing)
            p.fillRect(rect, scrim)
            p.restore()
    else:
        aurora = theme.is_aurora()
        if aurora:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            grad.setColorAt(0.0, QColor("#ff5e62"))
            grad.setColorAt(1.0, QColor("#b3122e"))
            p.fillPath(tile_path, QBrush(grad))
        else:
            grad = _get_equalizer_grad(rect)
            p.fillPath(tile_path, QBrush(grad))

    # İnce iç kenarlık (vurgu rengi varsa hafif renkli)
    if theme.is_aurora():
        rim_col = QColor(255, 255, 255, 95)
    else:
        rim_col = QColor(accent_color) if accent_color is not None else QColor(255, 255, 255, 28)
        rim_col.setAlpha(90 if accent_color is not None else 28)
    p.setPen(QPen(rim_col, 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawPath(theme.rounded_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), max(1.0, corner_radius - 0.5)))

    # 7 symmetric equalizer bars: Option C style [very short, med, long, center max, long, med, very short]
    scale = min(rect.width(), rect.height()) / 40.0
    bar_w = 2.0 * scale
    bar_gap = 1.5 * scale
    bar_r = 1.0 * scale
    if not playing:
        heights = (
            2.8 * scale,
            4.8 * scale,
            7.5 * scale,
            11.0 * scale,
            7.5 * scale,
            4.8 * scale,
            2.8 * scale,
        )
        bar_col = QColor(255, 255, 255, 210 if theme.is_aurora() else 115)
    else:
        t = time.monotonic() if phase is None else float(phase)
        # 7 dikey beyaz (#FFFFFF) yuvarlatılmış çubuk: çok kısa - orta - uzun - en uzun merkez - uzun - orta - çok kısa
        w0 = 0.5 + 0.5 * math.sin(t * 3.2)
        w1 = 0.5 + 0.5 * math.sin(t * 4.1 + 0.8)
        w2 = 0.5 + 0.5 * math.sin(t * 4.8 + 1.6)
        w3 = 0.5 + 0.5 * math.sin(t * 5.5 + 2.4)
        h_vshort = (4.0 + 3.0 * w0) * scale
        h_med = (7.5 + 4.5 * w1) * scale
        h_long = (11.5 + 5.5 * w2) * scale
        h_center = (16.0 + 6.0 * w3) * scale
        heights = (h_vshort, h_med, h_long, h_center, h_long, h_med, h_vshort)
        bar_col = QColor("#FFFFFF")

    total_w = len(heights) * bar_w + (len(heights) - 1) * bar_gap
    start_x = rect.x() + (rect.width() - total_w) / 2.0
    cy = rect.center().y()

    p.setPen(Qt.NoPen)
    # Kapak resmi varsa barların arkasına hafif gölge, kontrastı kusursuzlaştırır
    if art_img is not None and not art_img.isNull() and playing:
        p.setBrush(QColor(0, 0, 0, 80))
        for i, bh in enumerate(heights):
            bx = start_x + i * (bar_w + bar_gap)
            by = cy - bh / 2.0 + 1.0 * scale
            p.drawRoundedRect(QRectF(bx, by, bar_w, bh), bar_r, bar_r)

    p.setBrush(bar_col)
    for i, bh in enumerate(heights):
        bx = start_x + i * (bar_w + bar_gap)
        by = cy - bh / 2.0
        p.drawRoundedRect(QRectF(bx, by, bar_w, bh), bar_r, bar_r)

    p.restore()


def is_media_playing(media_info: Optional[Dict[str, Any]]) -> bool:
    """Return True if media is actively playing, checking playback_status and playing flag.

    Supports:
      - playback_status: 'Playing' (or WinRT 4) -> True, 'Paused' (or WinRT 5) -> False
      - status: 4 -> True, 5 -> False
      - playing: bool (fallback; defaults to True if no status field is present)
    """
    if not isinstance(media_info, dict):
        return False
    if "playback_status" in media_info:
        val = media_info.get("playback_status")
        if isinstance(val, str):
            return val.strip().lower() == "playing"
        if isinstance(val, (int, float)):
            return int(val) == 4
        return bool(val)
    if "status" in media_info and isinstance(media_info["status"], (int, float)):
        return int(media_info["status"]) == 4
    return bool(media_info.get("playing", True))


def draw_mini_visualizer(
    p: QPainter,
    rect: QRectF,
    playing: bool = True,
    phase: Optional[float] = None,
    color: Optional[QColor] = None,
    bar_count: int = 4,
) -> None:
    """Renders 3-4 bar micro audio visualizer.

    When playing is True, bars oscillate dynamically with phase/time.
    When playing is False (paused), bars drop to a flat resting line.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)

    col = QColor(color) if color is not None else QColor(COLOR_ACCENT_BLUE)
    if not playing:
        col.setAlpha(120)
    elif col.alpha() == 255:
        col.setAlpha(235)
    p.setBrush(col)

    n = max(3, min(4, int(bar_count)))
    total_w = rect.width()
    h = rect.height()

    bar_w = 2.0
    gap = max(1.0, (total_w - n * bar_w) / max(1, n - 1))
    bar_r = 1.0
    base_y = rect.bottom()

    if not playing:
        # Şarkı duraklatıldığında barlar düz çizgiye insin (2.0px flat baseline)
        flat_h = 2.0
        for i in range(n):
            bx = rect.x() + i * (bar_w + gap)
            p.drawRoundedRect(QRectF(bx, base_y - flat_h, bar_w, flat_h), bar_r, bar_r)
    else:
        # Çalarken hafif animasyonlu mikro ses vizualizer barları
        t = time.monotonic() if phase is None else float(phase)
        t = round(t, 2)
        freqs = (6.2, 8.4, 5.7, 7.5) if n == 4 else (6.2, 8.4, 6.0)
        phases = (0.0, 1.4, 2.8, 4.1) if n == 4 else (0.0, 1.4, 3.0)
        min_factors = (0.25, 0.20, 0.30, 0.15) if n == 4 else (0.25, 0.20, 0.25)

        min_h = 2.0
        max_h = max(min_h + 1.0, h)
        for i in range(n):
            s = 0.5 + 0.5 * math.sin(t * freqs[i] + phases[i])
            bh = min_h + (max_h - min_h) * (min_factors[i] + (1.0 - min_factors[i]) * s)
            bx = rect.x() + i * (bar_w + gap)
            p.drawRoundedRect(QRectF(bx, base_y - bh, bar_w, bh), bar_r, bar_r)

    p.restore()


def fmt_media_time(seconds: Any) -> str:
    """Format seconds into 'm:ss' or 'h:mm:ss'. Returns '--:--' if None, NaN or invalid."""
    if seconds is None:
        return "--:--"
    try:
        val = float(seconds)
    except (TypeError, ValueError):
        return "--:--"
    if math.isnan(val) or math.isinf(val):
        return "--:--"
    s = max(0, int(val))
    h = s // 3600
    m = (s % 3600) // 60
    sec = s % 60
    if h > 0:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def media_progress_fraction(
    media_info: Dict[str, Any],
    now_monotonic: Optional[float] = None,
) -> Optional[float]:
    """Calculate normalized media playback progress fraction [0.0, 1.0].

    Returns None if duration is unknown, non-positive, or invalid.
    Interpolates position when playing and updated_at timestamp is present.
    """
    if not isinstance(media_info, dict):
        return None
    dur_raw = media_info.get("duration_s")
    if dur_raw is None:
        return None
    try:
        dur = float(dur_raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(dur) or math.isinf(dur) or dur <= 0.0:
        return None

    pos_raw = media_info.get("position_s")
    try:
        pos = float(pos_raw) if pos_raw is not None else 0.0
        if math.isnan(pos) or math.isinf(pos):
            pos = 0.0
    except (TypeError, ValueError):
        pos = 0.0

    playing = bool(media_info.get("playing", True))
    if playing and media_info.get("updated_at") is not None:
        try:
            upd = float(media_info["updated_at"])
            now = time.monotonic() if now_monotonic is None else float(now_monotonic)
            elapsed = max(0.0, now - upd)
            pos += elapsed
        except Exception:
            pass

    return max(0.0, min(1.0, pos / dur))


def media_current_position(
    media_info: Dict[str, Any],
    now_monotonic: Optional[float] = None,
) -> Optional[float]:
    """Returns interpolated current playback position in seconds, or None if unknown."""
    if not isinstance(media_info, dict):
        return None
    pos_raw = media_info.get("position_s")
    if pos_raw is None:
        return None
    try:
        pos = float(pos_raw)
        if math.isnan(pos) or math.isinf(pos):
            return None
    except (TypeError, ValueError):
        return None

    playing = bool(media_info.get("playing", True))
    if playing and media_info.get("updated_at") is not None:
        try:
            upd = float(media_info["updated_at"])
            now = time.monotonic() if now_monotonic is None else float(now_monotonic)
            pos += max(0.0, now - upd)
        except Exception:
            pass

    dur_raw = media_info.get("duration_s")
    if dur_raw is not None:
        try:
            dur = float(dur_raw)
            if not (math.isnan(dur) or math.isinf(dur)) and dur > 0.0:
                pos = min(dur, pos)
        except (TypeError, ValueError):
            pass

    return max(0.0, pos)


MARQUEE_SPEED_PX_S: float = 32.0   # kayan başlık hızı
MARQUEE_PAUSE_S: float = 1.2       # başta ve sonda bekleme
MARQUEE_FADE_PX: float = 10.0      # kenar solma genişliği


def _seramik_media_capsule_metrics(rect: QRectF) -> Tuple[float, float, float, float, float, float, float]:
    """Seramik medya kapsülü ölçüleri: (cap_h, art_sz, btn_w, btn_h, ctrl_gap, font_title, font_sub)."""
    base_cap = float(theme.SERAMIK_METRICS["media_capsule_height"])
    rh = float(rect.height())
    if rh >= 56.0:
        cap_h = min(base_cap + 6.0, rh - 10.0)
    elif rh >= 48.0:
        cap_h = base_cap
    elif rh >= 43.0:
        cap_h = min(36.0, rh - 6.0)
    else:
        cap_h = min(base_cap, max(32.0, rh))
    if theme.active_bar_theme() == "petrol":
        cap_h = min(50.0, max(34.0, rh - 4.0))
        scale = cap_h / base_cap if base_cap > 0 else 1.0
        art_sz = min(round(30.5 * scale, 1), max(24.0, cap_h - 10.0))
        btn_w = btn_h = round(30.5 * scale, 1)
        ctrl_gap = 3.0
        font_title = max(11.5, round(12.2 * scale, 1))
        font_sub = max(10.0, round(10.5 * scale, 1))
        return cap_h, art_sz, btn_w, btn_h, ctrl_gap, font_title, font_sub
    scale = cap_h / base_cap if base_cap > 0 else 1.0
    art_sz = min(
        round(float(theme.SERAMIK_METRICS["media_art_size"]) * scale, 1),
        max(22.0, cap_h - 10.0),
    )
    btn_w = round(25.0 * scale, 1)
    btn_h = round(28.0 * scale, 1)
    ctrl_gap = 4.0
    font_title = round(13.5 * scale, 1) if cap_h >= 40.0 else 12.5
    font_sub = round(11.5 * scale, 1) if cap_h >= 40.0 else 11.0
    return cap_h, art_sz, btn_w, btn_h, ctrl_gap, font_title, font_sub


def _petrol_media_nav_width(play_sz: float) -> float:
    """Petrol medya kartındaki önceki/sonraki düğmelerinin genişliği."""
    return max(20.0, round(play_sz * 0.75, 1))


def media_title_layout(rect: QRectF) -> Tuple[float, float]:
    """Başlık sütununun (x, genişlik) değeri; draw_media_card ile aynı hesap."""
    if theme.is_seramik():
        _cap_h, art_sz, btn_w, _btn_h, ctrl_gap, _ft, _fs = _seramik_media_capsule_metrics(rect)
        if theme.active_bar_theme() == "petrol":
            nav_w = _petrol_media_nav_width(btn_w)
            bx = rect.left() + 7.0 + art_sz + 9.0
            ctrl_total_w = nav_w * 2.0 + btn_w + ctrl_gap * 2.0
            ctrl_x = rect.right() - 8.0 - ctrl_total_w
            return bx, max(24.0, (ctrl_x - 8.0) - bx)
        bx = rect.left() + 6.0 + art_sz + 10.0
        ctrl_total_w = btn_w * 3.0 + ctrl_gap * 2.0
        ctrl_x = rect.right() - 10.0 - ctrl_total_w
        return bx, max(24.0, (ctrl_x - 8.0) - bx)
    bx = rect.x() + (53.0 if theme.is_aurora() else 56.0)
    ctrl_x = rect.right() - 88.0 - 6.0
    return bx, max(20.0, ctrl_x - 8.0 - bx)


def media_title_overflow(rect: QRectF, title: str) -> float:
    """Başlık sütuna sığmıyorsa taşan piksel miktarı (0 = sığıyor, kayan yazı gerekmez)."""
    _bx, bw = media_title_layout(rect)
    if theme.is_seramik():
        font_sz = _seramik_media_capsule_metrics(rect)[5]
    else:
        font_sz = 13.0
    fm = _get_fm(_get_font(font_sz, QFont.Weight.DemiBold))
    return max(0.0, fm.horizontalAdvance(title or "") - bw)


def media_progress_track_geometry(rect: QRectF) -> Tuple[float, float, float]:
    """Medya kartı ilerleme çizgisi koordinatları: (lx1, lx2, ly)."""
    if theme.active_bar_theme() == "petrol":
        cap_h = _seramik_media_capsule_metrics(rect)[0]
        cap_bottom = rect.center().y() + cap_h / 2.0
        return rect.left(), rect.right(), cap_bottom - 1.0
    if theme.is_aurora():
        bx, bw = media_title_layout(rect)
        return bx, bx + bw, rect.bottom() - 10.0
    bx = rect.x() + 56.0
    ctrl_x = rect.right() - 88.0 - 6.0
    return bx, max(bx + 20.0, ctrl_x - 4.0), rect.bottom() - 4.0


def media_progress_track_rect(rect: QRectF, hit_height: float = 12.0) -> QRectF:
    """Medya kartı ilerleme çizgisi tıklama/etkileşim alanı QRectF."""
    lx1, lx2, _ly = media_progress_track_geometry(rect)
    top = rect.bottom() - hit_height
    return QRectF(lx1, top, max(0.0, lx2 - lx1), hit_height)


def media_progress_seek_fraction(rect: QRectF, x: float) -> float:
    """İlerleme çizgisi üzerindeki x koordinatından [0.0, 1.0] oranını hesaplar.
    lx1 -> 0.0, lx2 -> 1.0, orta -> 0.5; dışındakiler [0.0, 1.0] arasına clamp edilir."""
    lx1, lx2, _ly = media_progress_track_geometry(rect)
    width = lx2 - lx1
    if width <= 0.0:
        return 0.0
    return max(0.0, min(1.0, (x - lx1) / width))


def marquee_offset(elapsed_s: float, overflow_px: float) -> float:
    """Git-gel kayan yazı ofseti: bekle -> sola kay -> bekle -> geri kay (döngü)."""
    if overflow_px <= 0.0:
        return 0.0
    travel = overflow_px / MARQUEE_SPEED_PX_S
    cycle = 2.0 * (MARQUEE_PAUSE_S + travel)
    t = elapsed_s % cycle
    if t < MARQUEE_PAUSE_S:
        return 0.0
    t -= MARQUEE_PAUSE_S
    if t < travel:
        return overflow_px * _ease_in_out(t / travel)
    t -= travel
    if t < MARQUEE_PAUSE_S:
        return overflow_px
    t -= MARQUEE_PAUSE_S
    return overflow_px * (1.0 - _ease_in_out(min(1.0, t / travel)))


def _ease_in_out(x: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, x)))


def draw_media_card(
    p: QPainter,
    rect: QRectF,
    media_info: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    hovered_control: Optional[str] = None,
    title_offset: Optional[float] = None,
    visualizer_phase: Optional[float] = None,
) -> Dict[str, QRectF]:
    """Renders Seçenek C capsule media card with album tile, title, sub, and playback control buttons.

    Returns hit rects dictionary: {'prev': QRectF, 'playpause': QRectF, 'next': QRectF}
    """
    if theme.is_seramik():
        return _draw_seramik_media_card(
            p,
            rect,
            media_info,
            hover=hover,
            press_scale=press_scale,
            hovered_control=hovered_control,
            title_offset=title_offset,
        )
    aurora = theme.is_aurora()
    # 1. Kapsül zemini: Aurora'da her zaman buzlu cam hap; koyuda yalnız hover'da hafif yüzey
    if aurora:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if press_scale != 1.0:
            pc = rect.center()
            p.translate(pc)
            p.scale(press_scale, press_scale)
            p.translate(-pc)
        cap_pad = 2.0 if rect.height() <= 44.0 else 4.0
        cap_rect = rect.adjusted(0.0, cap_pad, 0.0, -cap_pad)
        cap_path = theme.rounded_path(cap_rect, CARD_RADIUS)
        p.fillPath(cap_path, theme.color("BG_SURFACE_HOVER") if hover else theme.color("ISLAND_BG"))
        p.setPen(QPen(theme.color("BORDER_HAIRLINE") if hover else theme.color("BORDER_CARD"), 0.8))
        p.setBrush(Qt.NoBrush)
        p.drawPath(theme.rounded_path(cap_rect.adjusted(0.4, 0.4, -0.4, -0.4), max(0.0, CARD_RADIUS - 0.4)))
        p.restore()
    elif hover:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if press_scale != 1.0:
            pc = rect.center()
            p.translate(pc)
            p.scale(press_scale, press_scale)
            p.translate(-pc)
        p.fillPath(theme.rounded_path(rect, CARD_RADIUS), theme.color("BG_SURFACE_HOVER"))
        p.restore()

    art_img, art_accent = _decode_media_art(media_info.get("art_bytes"))
    if art_accent is None and art_img is not None:
        art_accent = theme.extract_dominant_color(art_img)
    if art_accent is None and media_info.get("ambient_hex"):
        art_accent = QColor(str(media_info["ambient_hex"]))

    # Tile geometry: scales cleanly for 40/44/52 px card height
    if aurora:
        tile_sz = min(34.0, max(28.0, rect.height() - 8.0))
        tile_rect = QRectF(rect.x() + 7.0, rect.center().y() - tile_sz / 2.0, tile_sz, tile_sz)
    else:
        tile_sz = min(40.0, max(32.0, rect.height() - 4.0))
        tile_rect = QRectF(rect.x() + 6.0, rect.y() + (rect.height() - tile_sz) / 2.0, tile_sz, tile_sz)
    playing = is_media_playing(media_info)

    if not aurora and playing and art_accent is not None:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setClipPath(theme.rounded_path(rect, CARD_RADIUS), Qt.ClipOperation.IntersectClip)
        glow_c = QPointF(tile_rect.center().x() + 12.0, tile_rect.center().y())
        rg = QRadialGradient(glow_c, rect.width() * 0.48)
        rg.setColorAt(0.0, QColor(art_accent.red(), art_accent.green(), art_accent.blue(), 22 if hover else 14))
        rg.setColorAt(0.55, QColor(art_accent.red(), art_accent.green(), art_accent.blue(), 6))
        rg.setColorAt(1.0, QColor(art_accent.red(), art_accent.green(), art_accent.blue(), 0))
        p.fillRect(rect, rg)
        p.restore()

    draw_equalizer_tile(
        p, tile_rect, playing=playing, art_img=art_img, accent_color=art_accent,
        corner_radius=8.0 if aurora else 6.0,
    )

    # Title & Subtitle text column
    bx, bw = media_title_layout(rect)
    by = rect.y() + (rect.height() - 34.0) / 2.0
    ctrl_x = rect.right() - 88.0 - 6.0

    progress_frac = media_progress_fraction(media_info)

    title = str(media_info.get("title") or "Bilinmeyen Başlık")
    tabular_sub = False
    if hover and hovered_control is None:
        cur_pos = media_current_position(media_info)
        dur_s = media_info.get("duration_s")
        sub = f"{fmt_media_time(cur_pos)} / {fmt_media_time(dur_s)}"
        tabular_sub = True
    else:
        app_name = str(media_info.get("app") or "Medya")
        artist_raw = str(media_info.get("artist") or "").strip()
        # v33: YouTube / web yayını başlığı sanatçıyla aynı döndüğünde tekrarı önle ('Chrome · Başlık' yerine sadece 'Chrome')
        if not artist_raw or artist_raw.lower() == "web yayını" or artist_raw.lower() == title.strip().lower():
            sub = app_name
        else:
            sub = f"{app_name} · {artist_raw}"

    f_lbl = _get_font(12.5, QFont.Weight.DemiBold)
    f_sub = _get_font(10.5, QFont.Weight.Normal, tabular=tabular_sub)

    fm_l = _get_fm(f_lbl)
    fm_s = _get_fm(f_sub)

    elided_sub = _elided_text(fm_s, sub, bw)
    title_w = fm_l.horizontalAdvance(title)

    avail_title_w = bw
    scrolling = title_offset is not None and title_w > avail_title_w

    p.save()
    p.setFont(f_lbl)
    if scrolling:
        # Kayan yazı: sütuna kırp, kenarlarda yumuşak solma (kesik kenar görünmesin)
        off = max(0.0, min(float(title_offset or 0.0), title_w - avail_title_w))
        r_title = QRectF(bx, by, avail_title_w, 18.0)
        fade = MARQUEE_FADE_PX / avail_title_w
        grad = QLinearGradient(bx, 0.0, bx + avail_title_w, 0.0)
        c_on = QColor(255, 255, 255)
        c_off = QColor(255, 255, 255, 0)
        grad.setColorAt(0.0, c_off if off > 0.5 else c_on)
        grad.setColorAt(fade, c_on)
        grad.setColorAt(1.0 - fade, c_on)
        grad.setColorAt(1.0, c_off if off < title_w - avail_title_w - 0.5 else c_on)
        p.setClipRect(r_title.adjusted(0.0, -2.0, 0.0, 2.0))
        p.setPen(QPen(QBrush(grad), 1.0))
        p.drawText(QRectF(bx - off, by, title_w + 2.0, 18.0), Qt.AlignLeft | Qt.AlignVCenter, title)
        p.setClipping(False)
    else:
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(bx, by, avail_title_w, 18.0), Qt.AlignLeft | Qt.AlignVCenter, _elided_text(fm_l, title, avail_title_w))

    p.setFont(f_sub)
    if aurora:
        sub_col = QColor(255, 255, 255, 235 if tabular_sub else 215)
    else:
        sub_col = QColor(255, 255, 255, 205) if tabular_sub else QColor("#A0A5B0")
    p.setPen(sub_col)
    p.drawText(QRectF(bx, by + 16.5, bw, 16.0), Qt.AlignLeft | Qt.AlignVCenter, elided_sub)
    p.restore()

    # Controls: prev (glyph), play/pause hero button (32x32), next (glyph)
    cy = rect.center().y()

    # Hit targets: prev (24x28), play (32x32), next (24x28)
    r_prev = QRectF(ctrl_x, cy - 14.0, 24.0, 28.0)
    r_play = QRectF(ctrl_x + 24.0 + 4.0, cy - 16.0, 32.0, 32.0)
    r_next = QRectF(ctrl_x + 24.0 + 4.0 + 32.0 + 4.0, cy - 14.0, 24.0, 28.0)

    # 1. Prev button (ikincil kontrol: rölantide sakin, üzerine gelince yumuşak çip)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    prev_hover = (hovered_control == "prev")
    if prev_hover:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 36 if aurora else 22))
        p.drawRoundedRect(r_prev.adjusted(1.0, 2.0, -1.0, -2.0), 6.0, 6.0)

    p.translate(r_prev.center().x(), r_prev.center().y())
    _nav_s = (17.0 if aurora else 13.0) / 20.0  # Aurora: prev/next match the pause glyph (24 Kas 2026)
    p.scale(_nav_s, _nav_s)
    p.translate(-10.0, -10.0)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, (255 if prev_hover else 225) if aurora else (235 if prev_hover else 190)))
    p.drawPath(_PATH_MEDIA_PREV)
    p.restore()

    # 2. Play/Pause button (Aurora: beyaz disk + bordo #8A2D5A simge; koyu: Seçenek C halkası)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)

    pcx = r_play.center().x()
    pcy = r_play.center().y()
    play_hover = (hovered_control == "playpause")
    disc_r = 14.0
    disc_rect = QRectF(pcx - disc_r, pcy - disc_r, disc_r * 2.0, disc_r * 2.0)

    if aurora:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 255 if play_hover else 242))
        p.drawEllipse(disc_rect)
    else:
        # r23: bölünmüş iz + ilerleme (üst yay, sonra alt yay); süre yoksa yalnız iz
        if play_hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawEllipse(disc_rect)
        pc_pt = QPointF(pcx, pcy)
        theme.draw_split_track(p, pc_pt, QColor(255, 255, 255, 70) if play_hover else None)
        arc_col = QColor(art_accent) if art_accent is not None else QColor("#C86D58")
        arc_col.setAlpha(230)
        theme.draw_value_arc(p, pc_pt, progress_frac, arc_col)

    # Center Play / Pause Icon
    p.save()
    p.translate(pcx, pcy)
    p.scale(15.0 / 20.0, 15.0 / 20.0)
    p.translate(-10.0, -10.0)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#26282e") if aurora else Qt.white)
    p.drawPath(_PATH_MEDIA_PAUSE if playing else _PATH_MEDIA_PLAY)
    p.restore()
    p.restore()

    # 3. Next button (ikincil kontrol: rölantide sakin, üzerine gelince yumuşak çip)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    next_hover = (hovered_control == "next")
    if next_hover:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 36 if aurora else 22))
        p.drawRoundedRect(r_next.adjusted(1.0, 2.0, -1.0, -2.0), 6.0, 6.0)

    p.translate(r_next.center().x(), r_next.center().y())
    p.scale(_nav_s, _nav_s)
    p.translate(-10.0, -10.0)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, (255 if next_hover else 225) if aurora else (235 if next_hover else 190)))
    p.drawPath(_PATH_MEDIA_NEXT)
    p.restore()

    if aurora and progress_frac is not None:
        lx1, lx2, ly = media_progress_track_geometry(rect)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 48), 2.0, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(lx1, ly), QPointF(lx2, ly))
        if progress_frac > 0.0:
            # İlerleme rengi kapaktan (24 Kas 2026); kapak yoksa beyaz
            _acc = QColor(art_accent).lighter(135) if art_accent is not None else QColor(255, 255, 255)
            _acc.setAlpha(240)
            p.setPen(QPen(_acc, 2.0, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(lx1, ly), QPointF(lx1 + (lx2 - lx1) * progress_frac, ly))
        p.restore()
    # Seeking remains available in the media panel.
    return {"prev": r_prev, "playpause": r_play, "next": r_next}


MEDIA_ICON_W: float = 44.0


def draw_media_icon_button(
    p: QPainter,
    rect: QRectF,
    media_info: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    active: bool = False,
) -> Dict[str, QRectF]:
    """Renders a compact 44x44 icon-only media button (cover/equalizer tile + bottom progress line).
    Clicking opens the MediaPanel mini-popover.
    """
    seramik = theme.is_seramik()
    aurora = theme.is_aurora()
    tile_sz = min(44.0 if seramik else 38.0, max(28.0, rect.height() - 6.0))
    tile_rect = QRectF(
        rect.center().x() - tile_sz / 2.0,
        rect.center().y() - tile_sz / 2.0,
        tile_sz,
        tile_sz,
    )
    if seramik:
        bt = theme.active_bar_theme() if theme.is_seramik() else "seramik"
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        bg = theme.color("MEDIA_CAPSULE_HOVER", bt) if (hover or active) else theme.color("MEDIA_CAPSULE_BG", bt)
        p.fillPath(theme.rounded_path(rect, 12.0), bg)
        p.setPen(QPen(theme.color("MEDIA_CAPSULE_BORDER", bt), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(theme.rounded_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), 11.5))
        p.restore()
    elif aurora:
        theme.draw_aurora_glass_tile(p, tile_rect.adjusted(-2.0, -2.0, 2.0, 2.0), radius=10.0, hover=(hover or active))
    else:
        draw_card_base(p, rect, CARD_RADIUS, hover=(hover or active), press_scale=press_scale)

    art_img, art_accent = _decode_media_art(media_info.get("art_bytes"))
    if art_accent is None and media_info.get("ambient_hex"):
        art_accent = QColor(str(media_info["ambient_hex"]))

    playing = is_media_playing(media_info)
    draw_equalizer_tile(
        p, tile_rect, playing=playing, art_img=art_img, accent_color=art_accent,
        corner_radius=8.0 if aurora else 6.0,
    )

    progress_frac = media_progress_fraction(media_info)
    if progress_frac is not None:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        lx1 = tile_rect.left() + 4.0
        lx2 = tile_rect.right() - 4.0
        ly = rect.bottom() - 3.5
        p.setPen(QPen(QColor(255, 255, 255, 64 if aurora else 16), 1.5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(lx1, ly), QPointF(lx2, ly))
        if progress_frac > 0.0:
            fill_col = QColor(255, 255, 255, 235) if aurora else (QColor(art_accent) if art_accent is not None else QColor(COLOR_ACCENT_BLUE))
            if not aurora:
                fill_col.setAlpha(180)
            p.setPen(QPen(fill_col, 1.5, Qt.SolidLine, Qt.RoundCap))
            fill_x2 = lx1 + (lx2 - lx1) * progress_frac
            p.drawLine(QPointF(lx1, ly), QPointF(fill_x2, ly))
        p.restore()

    return {}


def _draw_seramik_media_card(
    p: QPainter,
    rect: QRectF,
    media_info: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    hovered_control: Optional[str] = None,
    title_offset: Optional[float] = None,
) -> Dict[str, QRectF]:
    """Seramik ailesi medya kapsülü (aktif bar_theme paletine uyumlu nane kapsül)."""
    bt = theme.active_bar_theme() if theme.is_seramik() else "seramik"
    base_cap = float(theme.SERAMIK_METRICS["media_capsule_height"])
    cap_h, art_sz, btn_w, btn_h, ctrl_gap, font_title, font_sub = _seramik_media_capsule_metrics(rect)
    cap_scale = cap_h / base_cap if base_cap > 0 else 1.0
    if bt == "petrol":
        cap_r = min(round(10.0 * (cap_h / 44.0), 1), cap_h / 2.0)
    else:
        cap_r = min(float(theme.SERAMIK_METRICS["media_capsule_radius"]) * cap_scale, cap_h / 2.0)
    cap_rect = QRectF(rect.left(), rect.center().y() - cap_h / 2.0, rect.width(), cap_h)

    bg_col = theme.color("MEDIA_CAPSULE_HOVER", bt) if hover else theme.color("MEDIA_CAPSULE_BG", bt)
    border_col = theme.color("MEDIA_CAPSULE_BORDER", bt)
    ink_primary = theme.color("TEXT_PRIMARY", bt)
    ink_secondary = theme.color("TEXT_SECONDARY", bt)
    ctrl_col = theme.color("MEDIA_CONTROLS", bt)
    art_fallback_col = theme.color("MEDIA_ART_FALLBACK", bt)
    progress_frac = media_progress_fraction(media_info) if bt == "petrol" else None
    prog_h = 2.0 if (bt == "petrol" and progress_frac is not None) else 0.0
    content_cy = cap_rect.center().y() - prog_h / 2.0

    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if press_scale != 1.0:
        pc = cap_rect.center()
        p.translate(pc)
        p.scale(press_scale, press_scale)
        p.translate(-pc)
    cap_path = theme.rounded_path(cap_rect, cap_r)
    p.fillPath(cap_path, bg_col)
    if bt == "petrol" and hover:
        eff_border = QColor(border_col).lighter(118)
    else:
        eff_border = border_col
    p.setPen(QPen(eff_border, 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawPath(theme.rounded_path(cap_rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, cap_r - 0.5)))

    # 1. Albüm kapağı (Normal 60px barda 32x32, petrol 56px kartta ~32x32)
    art_rad_base = 7.0 if bt == "petrol" else float(theme.SERAMIK_METRICS["media_art_radius"])
    art_rad = min(art_rad_base * (cap_h / 44.0 if bt == "petrol" else cap_scale), art_sz / 2.0)
    art_pad_x = 7.0 if bt == "petrol" else 6.0
    art_rect = QRectF(cap_rect.left() + art_pad_x, content_cy - art_sz / 2.0, art_sz, art_sz)
    art_img, _art_accent = _decode_media_art(media_info.get("art_bytes"))
    playing = is_media_playing(media_info)
    if art_img is not None and not art_img.isNull():
        p.save()
        p.setClipPath(theme.rounded_path(art_rect, art_rad), Qt.ClipOperation.IntersectClip)
        p.drawImage(art_rect, art_img)
        p.restore()
    else:
        p.fillPath(theme.rounded_path(art_rect, art_rad), art_fallback_col)
        # Minimal müzik notası ikonu (kapak boyutuna orantılı)
        p.save()
        acx, acy = art_rect.center().x(), art_rect.center().y()
        note_s = art_sz / 26.0
        p.translate(acx, acy)
        p.scale(note_s, note_s)
        p.setPen(QPen(ctrl_col, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(ctrl_col)
        p.drawEllipse(QPointF(-3.2, 3.2), 2.1, 1.7)
        p.drawEllipse(QPointF(2.8, 2.2), 2.1, 1.7)
        p.drawLine(QPointF(-1.3, 3.0), QPointF(-1.3, -4.2))
        p.drawLine(QPointF(4.7, 2.0), QPointF(4.7, -5.2))
        p.drawLine(QPointF(-1.3, -4.2), QPointF(4.7, -5.2))
        p.restore()

    # 2. Sağ tarafta kontroller: prev | play/pause | next
    cy = content_cy
    if bt == "petrol":
        nav_w = _petrol_media_nav_width(btn_w)
        nav_h = min(btn_h, 28.0 * cap_scale)
        ctrl_total_w = nav_w * 2.0 + btn_w + ctrl_gap * 2.0
        ctrl_x = cap_rect.right() - 8.0 - ctrl_total_w
        r_prev = QRectF(ctrl_x, cy - nav_h / 2.0, nav_w, nav_h)
        r_play = QRectF(r_prev.right() + ctrl_gap, cy - btn_h / 2.0, btn_w, btn_h)
        r_next = QRectF(r_play.right() + ctrl_gap, cy - nav_h / 2.0, nav_w, nav_h)
    else:
        ctrl_total_w = btn_w * 3.0 + ctrl_gap * 2.0
        ctrl_x = cap_rect.right() - 10.0 - ctrl_total_w
        r_prev = QRectF(ctrl_x, cy - btn_h / 2.0, btn_w, btn_h)
        r_play = QRectF(r_prev.right() + ctrl_gap, cy - btn_h / 2.0, btn_w, btn_h)
        r_next = QRectF(r_play.right() + ctrl_gap, cy - btn_h / 2.0, btn_w, btn_h)

    # 3. Başlık & Sanatçı sütunu (media_title_layout ile ortak kaynak)
    txt_x, txt_w = media_title_layout(rect)
    title = str(media_info.get("title") or "Bilinmeyen Başlık")
    artist_raw = str(media_info.get("artist") or "").strip()
    app_name = str(media_info.get("app") or "Medya")
    if hover and hovered_control is None:
        cur_pos = media_current_position(media_info)
        dur_s = media_info.get("duration_s")
        sub = f"{fmt_media_time(cur_pos)} / {fmt_media_time(dur_s)}"
        tabular_sub = True
    elif artist_raw and artist_raw.lower() != "web yayını" and artist_raw.lower() != title.strip().lower():
        sub = artist_raw
        tabular_sub = False
    else:
        sub = app_name
        tabular_sub = False

    f_lbl = _get_font(font_title, QFont.Weight.DemiBold)
    f_sub = _get_font(font_sub, QFont.Weight.Normal, tabular=tabular_sub)
    fm_l = _get_fm(f_lbl)
    fm_s = _get_fm(f_sub)
    title_w = fm_l.horizontalAdvance(title)
    title_h = round(font_title + 4.0)
    sub_h = round(font_sub + 3.0)
    block_h = title_h + sub_h - 1.0
    by = content_cy - block_h / 2.0

    p.save()
    p.setFont(f_lbl)
    eff_off = float(title_offset or 0.0) if title_offset is not None else 0.0
    if title_offset is not None and eff_off > 0.5 and title_w > txt_w:
        off = max(0.0, min(eff_off, title_w - txt_w))
        r_title = QRectF(txt_x, by, txt_w, float(title_h))
        fade = min(0.22, MARQUEE_FADE_PX / max(1.0, txt_w))
        grad = QLinearGradient(txt_x, 0.0, txt_x + txt_w, 0.0)
        c_on = QColor(ink_primary)
        c_off = QColor(ink_primary.red(), ink_primary.green(), ink_primary.blue(), 0)
        grad.setColorAt(0.0, c_off if off > 0.5 else c_on)
        grad.setColorAt(fade, c_on)
        grad.setColorAt(1.0 - fade, c_on)
        grad.setColorAt(1.0, c_off if off < title_w - txt_w - 0.5 else c_on)
        p.setClipRect(r_title.adjusted(0.0, -1.0, 0.0, 1.0))
        p.setPen(QPen(QBrush(grad), 1.0))
        p.drawText(QRectF(txt_x - off, by, title_w + 2.0, float(title_h)), Qt.AlignLeft | Qt.AlignVCenter, title)
        p.setClipping(False)
    else:
        p.setPen(ink_primary)
        p.drawText(QRectF(txt_x, by, txt_w, float(title_h)), Qt.AlignLeft | Qt.AlignVCenter, _elided_text(fm_l, title, txt_w))
    p.setFont(f_sub)
    p.setPen(ink_secondary)
    p.drawText(QRectF(txt_x, by + float(title_h - 1), txt_w, float(sub_h)), Qt.AlignLeft | Qt.AlignVCenter, _elided_text(fm_s, sub, txt_w))
    p.restore()

    # 4. Kontrol simgeleri
    icon_scale = (float(theme.SERAMIK_METRICS["media_ctrl_size"]) * cap_scale) / 20.0
    dark_cap = bg_col.lightness() < 128
    for c_key, c_rect, c_path in (
        ("prev", r_prev, _PATH_MEDIA_PREV),
        ("playpause", r_play, _PATH_MEDIA_PAUSE if playing else _PATH_MEDIA_PLAY),
        ("next", r_next, _PATH_MEDIA_NEXT),
    ):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        is_c_hov = (hovered_control == c_key)
        petrol_play = bt == "petrol" and c_key == "playpause"
        if petrol_play:
            p.setPen(Qt.NoPen)
            p.setBrush(ctrl_col.lighter(110) if is_c_hov else ctrl_col)
            p.drawEllipse(c_rect)
        elif is_c_hov:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(ctrl_col.red(), ctrl_col.green(), ctrl_col.blue(), 38 if dark_cap else 34))
            p.drawRoundedRect(c_rect, 7.0, 7.0)
        p.translate(c_rect.center().x(), c_rect.center().y())
        eff_scale = ((16.0 if petrol_play else 13.5) * cap_scale / 20.0) if bt == "petrol" else icon_scale
        p.scale(eff_scale, eff_scale)
        p.translate(-10.0, -10.0)
        p.setPen(Qt.NoPen)
        hov_col = ctrl_col.lighter(115) if dark_cap else ctrl_col.darker(115)
        p.setBrush(theme.color("BG_BAR_FALLBACK", bt) if petrol_play else (hov_col if is_c_hov else (ink_primary if bt == "petrol" else ctrl_col)))
        p.drawPath(c_path)
        p.restore()

    # 5. Petrol kartının altında ince (2 px) ilerleme çubuğu (ilerleme bilgisi yoksa gizli)
    if bt == "petrol" and progress_frac is not None:
        p.save()
        p.setClipPath(cap_path, Qt.ClipOperation.IntersectClip)
        prog_y = cap_rect.bottom() - prog_h
        track_col = QColor(ctrl_col.red(), ctrl_col.green(), ctrl_col.blue(), 52)
        p.fillRect(QRectF(cap_rect.left(), prog_y, cap_rect.width(), prog_h), track_col)
        if progress_frac > 0.0:
            fill_w = cap_rect.width() * max(0.0, min(1.0, progress_frac))
            p.fillRect(QRectF(cap_rect.left(), prog_y, fill_w, prog_h), ctrl_col)
        p.restore()

    p.restore()
    return {"prev": r_prev, "playpause": r_play, "next": r_next}


SERIT_START_BTN_HEIGHT: float = float(theme.SERAMIK_METRICS["serit_btn_height"])


def _serit_start_button_metrics(height: Optional[float] = None) -> Tuple[float, float, float, float]:
    """Turuncu 'Şerit' düğmesi iç ölçüleri: (pad_x, icon_w, gap, font_sz)."""
    base_h = float(theme.SERAMIK_METRICS["serit_btn_height"])
    eff_h = float(height) if height is not None else base_h
    scale = max(0.82, min(1.18, eff_h / base_h)) if base_h > 0 else 1.0
    pad_x = round(float(theme.SERAMIK_METRICS["serit_btn_pad_x"]) * scale, 1)
    icon_w = round(18.0 * scale, 1)
    gap = round(8.0 * scale, 1)
    font_sz = round(14.0 * scale, 1)
    if theme.active_bar_theme() == "petrol":
        scale = max(0.78, min(1.25, eff_h / base_h))
        pad_x = round(10.0 * scale, 1)
        icon_w = round(23.0 * scale, 1)
        gap = round(7.5 * scale, 1)
        font_sz = round(16.0 * scale, 1)
    return pad_x, icon_w, gap, font_sz


def measure_serit_start_button_width(label: str = "Şerit", height: Optional[float] = None) -> float:
    """V1 Güneşli Seramik sol başlangıç 'Şerit' hap düğmesinin genişliği (px)."""
    if theme.active_bar_theme() == "petrol":
        # Windows 11 tarzı: yalnızca logo, kare düğme (patron isteği, 26 Kas 2026)
        h = float(height) if height is not None else float(theme.SERAMIK_METRICS["serit_btn_height"])
        return round(h)
    pad_x, icon_w, gap, font_sz = _serit_start_button_metrics(height)
    f = _get_font(font_sz, QFont.Weight.DemiBold)
    fm = _get_fm(f)
    return round(pad_x * 2.0 + icon_w + gap + fm.horizontalAdvance(label) + 2.0)


def draw_serit_start_button(
    p: QPainter,
    rect: QRectF,
    *,
    hover: bool = False,
    pressed: bool = False,
    active: bool = False,
    press_scale: float = 1.0,
    label: str = "Şerit",
) -> None:
    """Seramik sol turuncu 'Şerit' başlat/menü düğmesi (Normal 60px barda 42px yükseklik, tam hap)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    if press_scale != 1.0:
        pc = rect.center()
        p.translate(pc)
        p.scale(press_scale, press_scale)
        p.translate(-pc)

    bt = theme.active_bar_theme() if theme.is_seramik() else "seramik"
    if bt == "petrol":
        # Windows 11 başlat düğmesi: boş zemin, hover/basılıda yumuşak karo, ortada mavi 4 kare logo
        if pressed or active or hover:
            tile = QColor(255, 255, 255, 30 if (pressed or active) else 18)
            p.fillPath(theme.rounded_path(rect.adjusted(2, 2, -2, -2), 8.0), tile)
        s = round(rect.height() * 0.46)
        g = max(1.0, round(s * 0.07))
        q = (s - g) / 2.0
        x0 = rect.center().x() - s / 2.0
        y0 = rect.center().y() - s / 2.0
        grad = QLinearGradient(x0, y0, x0 + s, y0 + s)
        grad.setColorAt(0.0, QColor("#5FC1F7"))
        grad.setColorAt(1.0, QColor("#0A78D7"))
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        for dx, dy in ((0, 0), (q + g, 0), (0, q + g), (q + g, q + g)):
            p.drawRoundedRect(QRectF(x0 + dx, y0 + dy, q, q), 1.2, 1.2)
        p.restore()
        return
    if pressed or active:
        bg = theme.color("SERIT_BTN_PRESS", bt)
    elif hover:
        bg = theme.color("SERIT_BTN_HOVER", bt)
    else:
        bg = theme.color("SERIT_BTN_BG", bt)
    fg = theme.color("SERIT_BTN_FG", bt)

    rad = min(float(theme.SERAMIK_METRICS["serit_btn_radius"]), rect.height() / 2.0)
    p.fillPath(theme.rounded_path(rect, rad), bg)

    pad_x, icon_w, gap, font_sz = _serit_start_button_metrics(rect.height())
    cy = rect.center().y()
    ix = rect.left() + pad_x
    # Beyaz şerit/kurdele amblemi (düğme yüksekliğine orantılı)
    ribbon_scale = icon_w / 16.0
    p.save()
    p.translate(ix + icon_w / 2.0, cy)
    p.scale(ribbon_scale, ribbon_scale)
    p.setPen(QPen(theme.color("ACCENT_PRIMARY", bt) if bt == "petrol" else fg,
                  2.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    ribbon = QPainterPath()
    if bt == "petrol":
        # Microsoft dört renkli kare logosu (patron isteği, 26 Kas 2026)
        p.setPen(Qt.NoPen)
        sq, gap_sq = 7.2, 1.6
        for (sx, sy), col in (((-8.0, -8.0), "#F25022"), ((-8.0 + sq + gap_sq, -8.0), "#7FBA00"),
                              ((-8.0, -8.0 + sq + gap_sq), "#00A4EF"),
                              ((-8.0 + sq + gap_sq, -8.0 + sq + gap_sq), "#FFB900")):
            p.fillRect(QRectF(sx, sy, sq, sq), QColor(col))
    else:
        ribbon.moveTo(-4.8, 6.2)
        ribbon.cubicTo(-2.4, 2.0, 3.8, -1.8, 3.2, -5.0)
        ribbon.cubicTo(2.7, -7.2, -2.7, -7.2, -3.2, -5.0)
        ribbon.cubicTo(-3.8, -1.8, 2.4, 2.0, 4.8, 6.2)
    p.drawPath(ribbon)
    p.restore()

    f = _get_font(font_sz, QFont.Weight.DemiBold)
    p.setFont(f)
    p.setPen(fg)
    tx = ix + icon_w + gap
    p.drawText(
        QRectF(tx, rect.top(), max(10.0, rect.right() - pad_x - tx + 4.0), rect.height()),
        Qt.AlignLeft | Qt.AlignVCenter,
        label,
    )
    p.restore()


# ==============================================================================
# 2B. MAIL CARD
# ==============================================================================

_GMAIL_SVG_CACHE: Dict[Tuple[float, float], QPixmap] = {}


def get_gmail_pixmap(target_size: float = 28.0, dpr: float = 1.0) -> Optional[QPixmap]:
    """Render and cache Gmail official SVG logo."""
    key = (target_size, dpr)
    if key in _GMAIL_SVG_CACHE:
        return _GMAIL_SVG_CACHE[key]

    svg_file = APP_DIR / "assets" / "gmail.svg"
    if not svg_file.is_file():
        return None

    try:
        renderer = QSvgRenderer(str(svg_file))
        if not renderer.isValid():
            return None

        px_w = max(1, int(round(target_size * dpr)))
        px_h = max(1, int(round(target_size * dpr)))
        pm = QPixmap(px_w, px_h)
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(dpr)

        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        # Preserve 88x66 aspect ratio (4:3) centered in square slot
        aspect = 88.0 / 66.0
        draw_w = target_size
        draw_h = draw_w / aspect
        draw_y = (target_size - draw_h) / 2.0
        renderer.render(p, QRectF(0.0, draw_y, draw_w, draw_h))
        p.end()

        _GMAIL_SVG_CACHE[key] = pm
        return pm
    except Exception as exc:
        sources.log_err("get_gmail_pixmap", exc)
        return None


def format_mail_card_text(mail_data: Dict[str, Any]) -> Tuple[str, str, bool, bool]:
    """Extract (val_str, lbl_str, has_err, is_stale) from mail data."""
    has_err = bool(mail_data.get("err")) or ("total_open" not in mail_data and "accounts" not in mail_data)
    is_stale = bool(mail_data.get("stale", False))
    if has_err:
        return "—", "Mail okunamadı", True, is_stale

    total_open = int(mail_data.get("total_open", 0))
    if total_open == 0:
        return "Yanıt yok", "Hepsi yanıtlandı", False, is_stale

    val_str = f"{total_open} bekliyor"
    accounts = mail_data.get("accounts") or []
    parts = [f"{a.get('label', '')} {a.get('open', 0)}" for a in accounts if int(a.get("open", 0)) > 0]
    lbl_str = " · ".join(parts) if parts else "Hepsi yanıtlandı"
    return val_str, lbl_str, False, is_stale


def measure_mail_card_width(mail_data: Dict[str, Any]) -> float:
    """Measure dynamic width for mail card based on content (clamped 112..150 px)."""
    val_str, lbl_str, _err, _stale = format_mail_card_text(mail_data)
    f_val = _get_font(13.0, QFont.Weight.DemiBold, tabular=True)
    f_lbl = _get_font(11.0, QFont.Weight.Normal)
    fm_v = _get_fm(f_val)
    fm_l = _get_fm(f_lbl)
    w_text = max(fm_v.horizontalAdvance(val_str), fm_l.horizontalAdvance(lbl_str))
    # 10px pad left + 28px logo + 8px gap + text + 10px pad right = 56px + w_text
    w_total = 56.0 + w_text
    return max(MAIL_CARD_MIN_WIDTH, min(MAIL_CARD_MAX_WIDTH, float(math.ceil(w_total))))


def draw_mail_card(
    p: QPainter,
    rect: QRectF,
    mail_data: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
) -> None:
    """Renders Mail card (Gmail logo + pending counts) according to mockups v6 spec."""
    draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    val_str, lbl_str, has_err, is_stale = format_mail_card_text(mail_data)

    # 28x28 Slot at left with 10px padding
    slot_rect = QRectF(rect.x() + 10.0, rect.y() + (rect.height() - 28.0) / 2.0, 28.0, 28.0)
    dev = p.device()
    dpr = dev.devicePixelRatioF() if dev is not None else 1.0
    pm = get_gmail_pixmap(28.0, dpr)
    if pm is not None and not pm.isNull():
        p.drawPixmap(slot_rect.topLeft(), pm)

    # Body rect (x = rect.x() + 46px)
    bx = rect.x() + 46.0
    by = rect.y() + (rect.height() - 34.0) / 2.0
    bw = max(20.0, rect.right() - 10.0 - bx)

    f_val = _get_font(13.0, QFont.Weight.DemiBold, tabular=True)
    f_lbl = _get_font(11.0, QFont.Weight.Normal)

    p.save()
    p.setFont(f_val)
    p.setPen(COLOR_TXT_PRIMARY)
    p.drawText(
        QRectF(bx, by, bw, 18.0),
        Qt.AlignLeft | Qt.AlignVCenter,
        _elided_text(_get_fm(f_val), val_str, bw),
    )

    p.setFont(f_lbl)
    p.setPen(COLOR_TXT_MUTED)
    p.drawText(
        QRectF(bx, by + 18.0, bw, 16.0),
        Qt.AlignLeft | Qt.AlignVCenter,
        _elided_text(_get_fm(f_lbl), lbl_str, bw),
    )

    # Stale or error indicator: small amber dot top-right
    if is_stale or has_err:
        p.setPen(Qt.NoPen)
        p.setBrush(COLOR_BAR_AMBER)
        p.drawEllipse(QPointF(rect.right() - 8.0, rect.top() + 8.0), 3.0, 3.0)

    p.restore()


# ==============================================================================
# 2C. ANTIGRAVITY QUOTA CARD
# ==============================================================================

_AG_ICON_CACHE: Dict[Tuple[float, float, bool], QPixmap] = {}


def get_antigravity_pixmap(target_size: float = 35.0, dpr: float = 1.0,
                          *, glyph_only: bool = False) -> Optional[QPixmap]:
    """Cache original app artwork or its transparent ring-only glyph variant."""
    key = (target_size, dpr, glyph_only)
    if key in _AG_ICON_CACHE:
        return _AG_ICON_CACHE[key]

    png_file = APP_DIR / "assets" / ("antigravity-glyph.png" if glyph_only else "antigravity.png")
    if not png_file.is_file():
        return None

    try:
        orig = QPixmap(str(png_file))
        if orig.isNull():
            return None
        px = max(1, int(round(target_size * dpr)))
        scaled = orig.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        _AG_ICON_CACHE[key] = scaled
        return scaled
    except Exception as exc:
        sources.log_err("get_antigravity_pixmap", exc)
        return None


def normalize_ag_account(account: Any) -> str:
    """Normalize account name/identifier into one of 4 canonical profiles:
    'personala', 'team', 'studio', 'personalb'.
    Safe against Turkish uppercase İ/I, Ş/ş, Ü/ü, etc.
    """
    if not account:
        return "personala"
    s = str(account).strip()
    s = s.replace("İ", "i").replace("I", "i").replace("ı", "i")
    s = s.replace("Ü", "u").replace("ü", "u")
    s = s.replace("Ş", "s").replace("ş", "s")
    s = s.replace("Ğ", "g").replace("ğ", "g")
    s = s.replace("Ö", "o").replace("ö", "o")
    s = s.replace("Ç", "c").replace("ç", "c")
    s = s.lower()
    if "personalb" in s:
        return "personalb"
    if "team" in s or "exampleteam" in s:
        return "team"
    if "studio" in s:
        return "studio"
    if "personala" in s or "kisisel" in s or "personal" in s:
        return "personala"
    return "personala"


def account_matches_label(account: Any, label: Any) -> bool:
    """Check if an Antigravity group label matches the given account profile."""
    norm = normalize_ag_account(account)
    s = str(label or "").strip()
    s = s.replace("İ", "i").replace("I", "i").replace("ı", "i")
    s = s.replace("Ü", "u").replace("ü", "u")
    s = s.replace("Ş", "s").replace("ş", "s")
    s = s.replace("Ğ", "g").replace("ğ", "g")
    s = s.replace("Ö", "o").replace("ö", "o")
    s = s.replace("Ç", "c").replace("ç", "c")
    clean = s.lower()

    if norm == "personalb":
        return "personalb" in clean
    if norm == "team":
        return "team" in clean or "exampleteam" in clean
    if norm == "studio":
        return "studio" in clean
    return not any(other in clean for other in ("personalb", "team", "studio"))


class AgAccountBadge(tuple):
    """Account badge tuple (char, color) with attribute and dict-like access."""
    def __new__(cls, char: str, color: QColor):
        return tuple.__new__(cls, (char, color))

    @property
    def char(self) -> str:
        return self[0]

    @property
    def color(self) -> QColor:
        return self[1]

    def __getitem__(self, item: Any) -> Any:
        if isinstance(item, str):
            if item == "char":
                return self[0]
            if item == "color":
                return self[1]
            raise KeyError(item)
        return tuple.__getitem__(self, item)

    def get(self, key: str, default: Any = None) -> Any:
        if key == "char":
            return self[0]
        if key == "color":
            return self[1]
        return default


class _AgAccountBadgeDict(dict):
    """Dict mapping account names to AgAccountBadge with normalization fallback."""
    def __getitem__(self, key: Any) -> Any:
        norm = normalize_ag_account(key)
        return super().__getitem__(norm)

    def get(self, key: Any, default: Any = None) -> Any:
        norm = normalize_ag_account(key)
        return super().get(norm, default)

    def __contains__(self, key: Any) -> bool:
        norm = normalize_ag_account(key)
        return super().__contains__(norm)


AG_ACCOUNT_BADGES: Dict[str, AgAccountBadge] = _AgAccountBadgeDict({
    "personala": AgAccountBadge("E", COLOR_ACCENT_BLUE),
    "team": AgAccountBadge("I", QColor("#4285F4")),
    "studio": AgAccountBadge("L", QColor("#30D158")),
    "personalb": AgAccountBadge("B", QColor("#F08A5D")),
})


class AgCardSignals(QObject):
    """Signals for Antigravity AI quota card events and context actions."""
    ag_context_action = Signal(str, str)  # (action, account)


ag_card_signals: AgCardSignals = AgCardSignals()
ag_context_action = ag_card_signals.ag_context_action


def build_ag_context_menu_actions(
    account: Optional[str] = None,
    menu: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Build action rows for AI quota card context menu."""
    acc = normalize_ag_account(account) if account is not None else "personala"

    def _trigger(act_id: str):
        def _cb():
            if menu is not None and hasattr(menu, "ag_context_action"):
                try:
                    menu.ag_context_action.emit(act_id, acc)
                except Exception:
                    pass
            ag_card_signals.ag_context_action.emit(act_id, acc)
        return _cb

    return [
        {
            "id": "add_to_shelf",
            "action": "add_to_shelf",
            "text": "Dosya Rafına Ekle",
            "icon": "shelf",
            "callback": _trigger("add_to_shelf"),
        },
        {
            "id": "open_file_rack",
            "action": "open_file_rack",
            "text": "Dosya Rafını Aç",
            "icon": "shelf",
            "callback": _trigger("open_file_rack"),
        },
        {
            "id": "refresh_quota",
            "action": "refresh_quota",
            "text": "Kotayı Yenile",
            "icon": "refresh",
            "callback": _trigger("refresh_quota"),
        },
    ]


class AgContextMenu(action_menu.ActionMenu):
    """Specialized ActionMenu for AI quota card."""

    ag_context_action = Signal(str, str)  # (action, account)

    def __init__(
        self,
        account: Optional[str] = "personala",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.blue_acrylic_hover: bool = False
        self.account: str = normalize_ag_account(account) if account is not None else "personala"
        self._init_menu()

    def set_account(self, account: Optional[str]) -> None:
        """Update active account profile and rebuild actions/header."""
        self.account = normalize_ag_account(account) if account is not None else "personala"
        self._init_menu()

    def _init_menu(self) -> None:
        title = "Antigravity"
        acc_label = self.account.capitalize()
        subtitle = f"{acc_label} Hesabı"
        icon = get_antigravity_pixmap(20.0, 1.0)
        self.set_header(title, subtitle, icon)
        self.set_actions(build_ag_context_menu_actions(self.account, menu=self))

    def trigger_action(self, action_id_or_text: str) -> None:
        """Trigger an action item by ID or text string."""
        target = str(action_id_or_text or "").strip().lower()
        for idx, act in enumerate(self._actions):
            a_id = str(act.get("id", "")).strip().lower()
            a_text = str(act.get("text", "")).strip().lower()
            if target in (a_id, a_text) or target.replace(" ", "_") == a_id:
                self._trigger_row(idx)
                return


def create_ag_context_menu(
    account: Optional[str] = "personala",
    parent: Optional[QWidget] = None,
) -> AgContextMenu:
    """Create and return an AgContextMenu instance configured for the account."""
    return AgContextMenu(account=account, parent=parent)


def draw_ag_card(
    p: QPainter,
    rect: QRectF,
    ag_data: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    active_account: Optional[str] = None,
    show_text: bool = False,
    context_menu: bool = False,
) -> Optional[AgContextMenu]:
    """Renders 184x52 Antigravity quota card according to D4 'Konsantrik çift halka' spec."""
    req_acc = normalize_ag_account(active_account if active_account is not None else ag_data.get("active_account"))
    if context_menu:
        menu = create_ag_context_menu(account=req_acc)
        draw_ag_card.context_menu = menu
        return menu

    draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    slot_rect = _card_slot_rect(rect, show_text, base_pad_x=10.0)
    dev = p.device()
    dpr = dev.devicePixelRatioF() if dev is not None else 1.0
    # The dock uses the transparent glyph; menu/header artwork remains original.
    aurora = theme.is_aurora()
    ag_pm = get_antigravity_pixmap(min(20.5, slot_rect.width() * 0.52), dpr, glyph_only=True)

    has_err = bool(ag_data.get("err")) or not ag_data.get("groups")

    groups = ag_data.get("groups") or []
    req_acc = normalize_ag_account(active_account if active_account is not None else ag_data.get("active_account"))

    def _matches_acc(g: dict) -> bool:
        if not isinstance(g, dict):
            return False
        g_acc = g.get("account")
        if g_acc and normalize_ag_account(g_acc) == req_acc:
            return True
        lbl = g.get("label") or ""
        return account_matches_label(req_acc, lbl)

    def _grp_used(g: Optional[dict]) -> Optional[float]:
        if not g:
            return None
        direct: Optional[float] = None
        for k in ("used", "pct", "percent", "used_percent"):
            val = g.get(k)
            if val is not None:
                try:
                    direct = max(0.0, min(100.0, float(val)))
                    break
                except (ValueError, TypeError):
                    pass
        lim_used: Optional[float] = None
        limits = g.get("limits")
        if isinstance(limits, dict):
            w_lim = limits.get("weekly") if isinstance(limits.get("weekly"), dict) else None
            f_lim = limits.get("five_hour") if isinstance(limits.get("five_hour"), dict) else None
            cand: List[float] = []
            if w_lim and w_lim.get("status") == "known" and w_lim.get("remaining_percent") is not None:
                try:
                    rem_w = max(0.0, min(100.0, float(w_lim["remaining_percent"])))
                    if rem_w <= 0.0:
                        cand.append(100.0)
                    else:
                        cand.append(round(100.0 - rem_w, 1))
                except (ValueError, TypeError):
                    pass
            if f_lim and f_lim.get("status") == "known" and not f_lim.get("disabled") and f_lim.get("remaining_percent") is not None:
                try:
                    rem_f = max(0.0, min(100.0, float(f_lim["remaining_percent"])))
                    cand.append(round(100.0 - rem_f, 1))
                except (ValueError, TypeError):
                    pass
            if cand:
                lim_used = max(cand)
        if lim_used is not None and direct is not None:
            return max(lim_used, direct)
        if lim_used is not None:
            return lim_used
        if direct is not None:
            return direct
        if g.get("remaining_percent") is not None:
            try:
                return round(max(0.0, min(100.0, 100.0 - float(g["remaining_percent"]))), 1)
            except (ValueError, TypeError):
                pass
        return None

    def _grp_reset(g: Optional[dict]) -> str:
        if not g:
            return ""
        for k in ("reset_at", "reset_tr", "reset_in", "reset_text"):
            val = g.get(k)
            if val:
                return str(val)
        return ""

    def _is_claude(g: dict) -> bool:
        combined = (str(g.get("name") or "") + " " + str(g.get("label") or "")).lower()
        return "claude" in combined

    def _is_gemini(g: dict) -> bool:
        combined = (str(g.get("name") or "") + " " + str(g.get("label") or "")).lower()
        return "gemini" in combined or "argon" in combined

    multi_accounts = any(
        (" · " in str(g.get("label", "")) or g.get("account") is not None)
        for g in groups if isinstance(g, dict)
    )

    acc_groups = [g for g in groups if isinstance(g, dict) and _matches_acc(g)]
    candidate_groups = acc_groups if acc_groups else [g for g in groups if isinstance(g, dict)]

    # Claude: prefer requested account's group if present, otherwise any group with 'claude'
    claude_grps = [g for g in candidate_groups if _is_claude(g)]
    claude_grp = max(claude_grps, key=lambda g: (-1.0 if _grp_used(g) is None else _grp_used(g))) if claude_grps else None
    used_claude: Optional[float] = _grp_used(claude_grp)
    claude_reset_raw = _grp_reset(claude_grp)

    # Gemini: prefer requested account's group if present, otherwise max among groups with 'gemini'
    gemini_grps = [g for g in candidate_groups if _is_gemini(g)]
    gemini_grp = max(gemini_grps, key=lambda g: (-1.0 if _grp_used(g) is None else _grp_used(g))) if gemini_grps else None
    used_gemini: Optional[float] = _grp_used(gemini_grp)
    gemini_reset_raw = _grp_reset(gemini_grp)

    # Concentric rings slot (Aurora'da saf beyaz squircle + renkli A simgesi)
    if has_err:
        if aurora:
            c_ag = slot_rect.center()
            if ag_pm is not None and not ag_pm.isNull():
                lw = ag_pm.width() / ag_pm.devicePixelRatioF()
                lh = ag_pm.height() / ag_pm.devicePixelRatioF()
                p.drawPixmap(QPointF(c_ag.x() - lw / 2.0, c_ag.y() - lh / 2.0), ag_pm)
        else:
            p.save()
            p.setOpacity(0.55)
            draw_concentric_rings_slot(
                p,
                slot_rect,
                outer_pct=None,
                outer_color=COLOR_RING_OUTER,
                inner_pct=None,
                inner_color=COLOR_GEMINI_BLUE,
                logo_pixmap=ag_pm,
            )
            p.restore()
    else:
        draw_concentric_rings_slot(
            p,
            slot_rect,
            outer_pct=used_claude,
            outer_color=COLOR_RING_OUTER,
            inner_pct=used_gemini,
            inner_color=COLOR_GEMINI_BLUE,
            logo_pixmap=ag_pm,
            tile_style=None,
        )

    # A quiet rectangular account chip, clear of the new upper arc.
    if ag_data.get("source") != "agy_cli" and (
        multi_accounts or active_account is not None or ag_data.get("active_account") is not None
    ):
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        badge_r = ag_account_badge_rect(slot_rect)
        badge_info = AG_ACCOUNT_BADGES.get(req_acc, AG_ACCOUNT_BADGES["personala"])
        badge_col = QColor(badge_info.color)
        if has_err:
            badge_col.setAlpha(180)
        border = QColor(badge_col)
        border.setAlpha(90)
        p.setPen(QPen(border, 0.7))
        p.setBrush(theme.color("BG_PANEL"))
        p.drawRoundedRect(badge_r, theme.R_BADGE, theme.R_BADGE)
        p.setPen(badge_col.lighter(120))
        p.setFont(_get_font(theme.FONT_MIN_PX, QFont.Weight.Bold))
        p.drawText(badge_r, Qt.AlignCenter, badge_info.char)
        p.restore()

    # Right side text area: rozet halka disina tasindigi icin 4px ek pay -> x = rect.x() + 62.0
    bx = rect.x() + 62.0
    bw = max(20.0, rect.right() - 8.0 - bx)

    p.save()
    if has_err:
        if show_text:
            f_err_title = _get_font(11.0, QFont.Weight.Medium)
            f_err_sub = _get_font(10.0, QFont.Weight.Normal)
            fm_title = _get_fm(f_err_title)

            if bw >= 80.0:
                p.setFont(f_err_title)
                p.setPen(COLOR_TXT_PRIMARY)
                p.drawText(QRectF(bx, rect.y() + 9.0, bw - 14.0, 16.0), Qt.AlignLeft | Qt.AlignVCenter, "Antigravity")
                p.setFont(f_err_sub)
                p.setPen(COLOR_BAR_AMBER)
                p.drawText(QRectF(bx, rect.y() + 27.0, bw - 14.0, 15.0), Qt.AlignLeft | Qt.AlignVCenter, "Okunamadı")
            else:
                p.setFont(f_err_title)
                p.setPen(COLOR_TXT_MUTED)
                txt = _elided_text(fm_title, "Okunamadı", bw - 12.0)
                p.drawText(QRectF(bx, rect.y(), bw - 12.0, rect.height()), Qt.AlignLeft | Qt.AlignVCenter, txt)

        # Amber uyari noktasi (Aurora'da beyaz karo sag altinda cerceveli temiz nokta; sag ustteki E rozetinden ayri)
        if aurora and not show_text:
            c_ag = slot_rect.center()
            p.setPen(QPen(theme.AURORA_STOPS[0], 1.6))
            p.setBrush(COLOR_BAR_AMBER)
            p.drawEllipse(QPointF(c_ag.x() + 14.0, c_ag.y() + 14.0), 3.6, 3.6)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(COLOR_BAR_AMBER)
            p.drawEllipse(QPointF(rect.right() - 8.0, rect.top() + 8.0), 3.0, 3.0)
        p.restore()
        return

    if not show_text:
        p.restore()
        return

    # Reset strings
    claude_rst_str = format_reset_display(claude_reset_raw)
    gemini_rst_str = format_reset_display(gemini_reset_raw)

    text_rect = QRectF(bx, rect.y() + (rect.height() - 36.0) / 2.0, bw, 36.0)
    row1 = (used_claude, COLOR_RING_OUTER, "Claude", claude_rst_str)
    row2 = (used_gemini, COLOR_GEMINI_BLUE, "Gemini", gemini_rst_str)
    draw_concentric_text_rows(p, text_rect, row1, row2)

    p.restore()


draw_ag_card.create_context_menu = create_ag_context_menu
draw_ag_card.AgContextMenu = AgContextMenu
draw_ag_card.context_menu = None
draw_ag_card.signals = ag_card_signals
draw_ag_card.ag_context_action = ag_context_action


# ==============================================================================
# 2b. OPENCODE CARD (LOCAL TOKEN/COST USAGE)
# ==============================================================================

def format_token_count(n: Any) -> str:
    """Token sayısını kısa, okunur biçime çevirir: 999 / 12.3K / 1.5M."""
    try:
        val = int(n)
    except (TypeError, ValueError):
        return "—"
    if val < 0:
        return "—"
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}M".replace(".", ",")
    if val >= 1_000:
        return f"{val / 1_000:.1f}K".replace(".", ",")
    return str(val)


def draw_opencode_glyph(p: QPainter, rect: QRectF, color: Optional[QColor] = None) -> None:
    """OpenCode terminal glifi (>_) halka göbeğinde zarif ve net vektörel form."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    center = rect.center()
    cx, cy = center.x(), center.y()
    fg = color if color is not None else (QColor(255, 255, 255, 245) if theme.is_aurora() else COLOR_TXT_PRIMARY)
    pen = QPen(fg, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    path = _get_opencode_glyph_path(cx, cy)
    p.drawPath(path)
    p.drawLine(QPointF(cx + 2.0, cy + 4.5), QPointF(cx + 6.5, cy + 4.5))
    p.restore()


_GROK_GLYPHS: LRUCache = LRUCache(20)


def draw_grok_glyph(p: QPainter, rect: QRectF, color: Optional[QColor] = None) -> None:
    """Render the Grok brand mark from its transparent SVG; use a small fallback if missing."""
    fg = color if color is not None else (QColor(255, 255, 255, 245) if theme.is_aurora() else COLOR_TXT_PRIMARY)
    size = min(25.0, rect.width(), rect.height())
    dpr = _device_ratio(p)
    key = (size, dpr, fg.rgba())
    pm = _GROK_GLYPHS.get(key)
    if pm is None:
        try:
            svg = (APP_DIR / "assets" / "grok-symbol.svg").read_text(encoding="utf-8")
            svg = svg.replace('1em', '24').replace('currentColor', fg.name())
            renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            if renderer.isValid():
                px = max(1, round(size * dpr))
                pm = QPixmap(px, px)
                pm.fill(Qt.transparent)
                pm.setDevicePixelRatio(dpr)
                painter = QPainter(pm)
                try:
                    painter.setRenderHint(QPainter.Antialiasing)
                    renderer.render(painter, QRectF(0, 0, size, size))
                finally:
                    painter.end()
                _GROK_GLYPHS[key] = pm
        except OSError:
            pass
    if pm is not None and not pm.isNull():
        c = rect.center()
        p.drawPixmap(QPointF(c.x() - pm.width() / (2 * dpr), c.y() - pm.height() / (2 * dpr)), pm)
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    center = rect.center()
    cx, cy = center.x(), center.y()
    p.setPen(QPen(fg, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(cx - 6.0, cy - 6.0, 12.0, 12.0), 75 * 16, 250 * 16)
    p.drawLine(QPointF(cx - 4.0, cy + 7.0), QPointF(cx + 7.0, cy - 7.0))
    p.restore()


def draw_opencode_card(
    p: QPainter,
    rect: QRectF,
    oc_data: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    show_text: bool = False,
) -> None:
    """Renders OpenCode quota card according to D4 concentric card spec (same as Claude/AG)."""
    draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    slot_rect = _card_slot_rect(rect, show_text, base_pad_x=10.0)

    available = bool(oc_data.get("available"))
    has_err = bool(oc_data.get("err")) or not available

    if "recent_tokens" in oc_data:
        tokens_io = _as_nonneg(oc_data.get("recent_input")) + _as_nonneg(oc_data.get("recent_output"))
        cost_val = _as_cost(oc_data.get("recent_cost"))
        sessions = _as_nonneg(oc_data.get("recent_sessions")) or _as_nonneg(oc_data.get("total_sessions"))
        by_model = oc_data.get("recent_by_model") or {}
    else:
        tokens_io = _as_nonneg(oc_data.get("today_input")) + _as_nonneg(oc_data.get("today_output"))
        cost_val = _as_cost(oc_data.get("today_cost"))
        sessions = _as_nonneg(oc_data.get("today_sessions")) or _as_nonneg(oc_data.get("total_sessions"))
        by_model = oc_data.get("today_by_model") or {}

    is_grok = str(oc_data.get("brand") or "").lower() == "grok"
    primary_model = "Grok" if is_grok else "OpenCode"
    if by_model and isinstance(by_model, dict):
        top_k = sorted(by_model.items(), key=lambda kv: kv[1], reverse=True)
        if top_k:
            raw_m = str(top_k[0][0]).lower()
            if "grok" in raw_m:
                primary_model = "Grok"
            elif "deepseek" in raw_m:
                primary_model = "DeepSeek"
            elif "claude" in raw_m:
                primary_model = "Claude"
            elif "gpt" in raw_m:
                primary_model = "GPT"
            elif "gemini" in raw_m:
                primary_model = "Gemini"

    # Canlı Go kotası: halkalar KULLANILAN yüzde alır (kalan değil; Claude/AG ile aynı).
    # API yoksa/hatalıysa sahte dolum YASAK: None → nötr gri track.
    qw = oc_data.get("quota_windows") if isinstance(oc_data.get("quota_windows"), dict) else {}
    five = qw.get("five_hour") if isinstance(qw.get("five_hour"), dict) else {}
    week = qw.get("weekly") if isinstance(qw.get("weekly"), dict) else {}
    quota_ok = bool(oc_data.get("quota_supported"))
    pct = _used_from_remaining(five.get("remaining_percent")) if quota_ok else None
    sess_pct = _used_from_remaining(week.get("remaining_percent")) if quota_ok else None
    grok_window = {}
    if is_grok:
        from grok_quota import window

        reported = window(oc_data)
        grok_window = reported[1] if reported else {}
        pct = _used_from_remaining(grok_window.get("remaining_percent"))
        sess_pct = None
        primary_model = "Grok"

    # Yerel veri okunamadıysa ama canlı kota varsa yüzdeli satırlar dürüstçe çizilir;
    # yerel oturum/maliyet/token bilinmez.
    local_unknown = has_err and (pct is not None or sess_pct is not None)
    if local_unknown:
        tokens_io = 0
        sessions = None
        cost_val = None

    # Grok: tek canlı kota halkası; veri yoksa Aurora'da nötr iz.
    aurora = theme.is_aurora()
    if is_grok:
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        c_oc = slot_rect.center()
        emblem_r = QRectF(c_oc.x() - 16.0, c_oc.y() - 16.0, 32.0, 32.0)
        if aurora or pct is not None:
            _draw_grok_quota_ring(p, slot_rect, pct)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 34 if not has_err else 20), 1.0))
            p.setBrush(QColor(255, 255, 255, 16 if hover else 10))
            p.drawEllipse(emblem_r)
        draw_grok_glyph(p, slot_rect)
        has_activity = available and (
            tokens_io > 0 or _as_nonneg(oc_data.get("total_tokens")) > 0
        )
        if has_activity:
            if aurora:
                dot_c = QColor("#30D158") if tokens_io > 0 else QColor(255, 255, 255, 190)
                p.setPen(QPen(theme.AURORA_STOPS[0], 1.6))
                p.setBrush(dot_c)
                p.drawEllipse(QPointF(emblem_r.right() - 2.0, emblem_r.top() + 2.5), 3.4, 3.4)
            else:
                dot_c = QColor(COLOR_ACCENT_BLUE) if tokens_io > 0 else QColor(255, 255, 255, 140)
                p.setPen(QPen(QColor(13, 15, 19), 1.4))
                p.setBrush(dot_c)
                p.drawEllipse(QPointF(emblem_r.right() - 2.5, emblem_r.top() + 3.5), 3.2, 3.2)
        p.restore()
    else:
        draw_concentric_rings_slot(
            p,
            slot_rect,
            outer_pct=pct,
            outer_color=COLOR_RING_OUTER,
            inner_pct=sess_pct,
            inner_color=COLOR_RING_INNER,
            logo_pixmap=None,
            fallback_icon_fn=draw_opencode_glyph,
            tile_style=None,
        )

    # Sağ taraf metin alanı: halka ile metin arası 7px, sağ boşluk 8px (dar kartta tam model adı sığsın)
    bx = rect.x() + 57.0
    bw = max(20.0, rect.right() - 8.0 - bx)

    p.save()
    if has_err and not local_unknown:
        if show_text:
            p.setOpacity(0.65)
            f_err = _get_font(11.0, QFont.Weight.Normal)
            p.setFont(f_err)
            p.setPen(COLOR_TXT_MUTED)
            brand_name = "Grok" if is_grok else "OpenCode"
            msg = f"{brand_name} veri yok" if not available else f"{brand_name} okunamadı"
            p.drawText(QRectF(bx, rect.y(), bw, rect.height()), Qt.AlignLeft | Qt.AlignVCenter, msg)
        p.restore()
        return

    if not show_text:
        p.restore()
        return

    # Claude ve Antigravity ile birebir aynı çift satır hizalama ve fontlar
    f_pct1 = _get_font(12.0, QFont.Weight.Bold, tabular=True, letter_spacing=-0.2)
    f_lbl1 = _get_font(FONT_SZ_LBL, QFont.Weight.Medium)
    f_lbl2 = _get_font(FONT_SZ_LBL, QFont.Weight.Normal)
    f_meta = _get_font(FONT_SZ_META, QFont.Weight.Normal)

    rx = bx
    rw = bw
    row_step = 19.0
    cap = _get_fm(f_pct1).capHeight()
    base1 = rect.center().y() - (row_step - cap) / 2.0
    base2 = base1 + row_step

    fm_lbl1 = _get_fm(f_lbl1)
    fm_lbl2 = _get_fm(f_lbl2)
    fm_meta = _get_fm(f_meta)

    # İlk satır: kullanılan kota; veri yoksa yüzde yerine çizgi.
    pct_num = int(round(pct)) if pct is not None else 0
    pct_str = f"%{pct_num}" if pct is not None else "—"
    pct_col = usage_color(pct_num, COLOR_RING_OUTER) if pct is not None else COLOR_TXT_MUTED

    # Claude/AG kartlarıyla aynı sabit yüzde sütunu (col_w = '%100' genişliği) kuralı KORUNMALI
    col_w = _get_fm(f_pct1).horizontalAdvance("%100")
    col_total = col_w + 6.0
    p.setFont(f_pct1)
    fm_pct = p.fontMetrics()
    wp1 = fm_pct.horizontalAdvance(pct_str)
    wl1_tmp = fm_lbl1.horizontalAdvance(primary_model) if primary_model else 0.0
    fits_col1 = (not wl1_tmp) or wl1_tmp <= (rw - col_total)
    fits_flush1 = (not wl1_tmp) or wl1_tmp <= (rw - wp1 - 6.0)
    use_flush1 = (not fits_col1) and fits_flush1
    if use_flush1:
        label_x = rx + wp1 + 6.0
        p.setPen(pct_col)
        p.drawText(QPointF(rx, base1), pct_str)
        space1 = rw - wp1 - 6.0
    else:
        label_x = rx + col_total
        p.setPen(pct_col)
        p.drawText(QPointF(rx + col_w - wp1, base1), pct_str)
        space1 = rw - col_total

    rst1 = (str(grok_window.get("reset_display") or "") if is_grok and pct is not None
            else format_token_count(tokens_io) if tokens_io > 0 else "")
    wr1 = fm_meta.horizontalAdvance(rst1) if rst1 else 0.0
    show_rst1 = bool(rst1) and (space1 - wl1_tmp) >= (wr1 + 6.0)
    label_w1 = wl1_tmp if (show_rst1 or (wl1_tmp and wl1_tmp <= space1)) else max(0.0, space1)

    if primary_model and label_w1 >= 14.0:
        elided_m = _elided_text(fm_lbl1, primary_model, label_w1)
        if elided_m:
            p.setFont(f_lbl1)
            p.setPen(COLOR_TXT_LABEL)
            p.drawText(QPointF(label_x, base1), elided_m)

    if show_rst1:
        p.setFont(f_meta)
        p.setPen(COLOR_TXT_FAINT)
        p.drawText(QPointF(rx + rw - wr1, base1), rst1)

    # 2. Satır: 3 Oturum [sağda: Ücretsiz ($0)] — etiket sütununa hizalı
    sess_text = "—" if sessions is None else f"{sessions} Oturum"
    cost_info = (format_token_count(tokens_io) if tokens_io > 0 else "") if is_grok else (
        "" if cost_val is None else "Ücretsiz" if cost_val == 0.0 else f"${cost_val:.2f}"
    )
    space2 = max(0.0, rw - (label_x - rx))
    wl2 = fm_lbl2.horizontalAdvance(sess_text) if sess_text else 0.0
    wr2 = fm_meta.horizontalAdvance(cost_info) if cost_info else 0.0
    show_rst2 = bool(cost_info) and (space2 - wl2) >= (wr2 + 3.0)
    label_w2 = wl2 if (show_rst2 or wl2 <= space2) else space2

    if sess_text and label_w2 >= 14.0:
        elided_sess = _elided_text(fm_lbl2, sess_text, label_w2)
        if elided_sess:
            p.setFont(f_lbl2)
            p.setPen(COLOR_TXT_MUTED)
            p.drawText(QPointF(label_x, base2), elided_sess)

    if show_rst2:
        p.setFont(f_meta)
        p.setPen(COLOR_TXT_FAINT)
        p.drawText(QPointF(rx + rw - wr2, base2), cost_info)

    p.restore()


def _as_nonneg(val: Any) -> int:
    try:
        v = int(val)
    except (TypeError, ValueError):
        return 0
    return v if v > 0 else 0


def _as_cost(val: Any) -> float:
    try:
        f = float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if f != f or f in (float("inf"), float("-inf")):
        return 0.0
    return f if f > 0.0 else 0.0


def _used_from_remaining(rem: Any) -> Optional[float]:
    """Kalan yüzdeyi KULLANILAN yüzdeye çevirir (halkalar kullanılan alır)."""
    try:
        r = float(rem)
    except (TypeError, ValueError):
        return None
    if r != r or r in (float("inf"), float("-inf")):
        return None
    return max(0.0, min(100.0, 100.0 - r))


# ==============================================================================
# 2E. HERMES ASSISTANT CARD
# ==============================================================================

def draw_hermes_glyph(p: QPainter, rect: QRectF, color: Optional[QColor] = None) -> None:
    """Hermes ikon/glif çizimi: kanatlı zarif vektörel form."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    center = rect.center()
    cx, cy = center.x(), center.y()
    pen_col = color or COLOR_TXT_PRIMARY
    pen = QPen(pen_col, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    # Kanatlı 'H' formu: Sol ve sağ kanat yayları + orta köprü
    path_left, path_right = _get_hermes_glyph_paths(cx, cy)
    p.drawPath(path_left)
    p.drawPath(path_right)

    p.drawLine(QPointF(cx - 5.0, cy + 0.5), QPointF(cx + 5.0, cy + 0.5))
    p.restore()


def draw_hermes_pulse_dot(
    p: QPainter,
    center: QPointF,
    status: str = "online",
    pulse_phase: Optional[float] = None,
) -> None:
    """Hermes aktiflik nabız noktası: çevrimiçi yeşil, meşgul mor puls, çevrimdışı gri."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    stat = (status or "").strip().lower()
    is_busy = stat in ("busy", "working", "thinking", "mesgul", "meşgul")
    is_online = is_busy or stat in ("online", "idle", "ready", "active", "cevrimici", "çevrimiçi")

    if is_busy:
        phase = pulse_phase if pulse_phase is not None else (time.time() * 2.5)
        wave = (math.sin(phase * math.pi * 2.0) + 1.0) * 0.5

        # Genişleyen dış nabız halkası (mor)
        r_outer = 4.0 + wave * 4.5
        alpha_outer = max(10, int((1.0 - wave) * 160))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(168, 85, 247, alpha_outer))
        p.drawEllipse(center, r_outer, r_outer)

        # İnce dış halo (mor)
        r_glow = 6.0 + wave * 5.5
        alpha_glow = max(5, int((1.0 - wave) * 60))
        p.setBrush(QColor(168, 85, 247, alpha_glow))
        p.drawEllipse(center, r_glow, r_glow)

        # Merkez mor çekirdek nokta
        p.setBrush(COLOR_HERMES_BUSY)
        p.drawEllipse(center, 3.5, 3.5)

    elif is_online:
        # Çevrimiçi yeşil: sabit yumuşak yeşil hale + yeşil çekirdek nokta
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(52, 199, 89, 70))
        p.drawEllipse(center, 5.5, 5.5)

        p.setBrush(COLOR_HERMES_ONLINE)
        p.drawEllipse(center, 3.5, 3.5)

    else:
        # Çevrimdışı / inaktif: soluk gri nokta
        p.setPen(Qt.NoPen)
        p.setBrush(COLOR_HERMES_OFFLINE)
        p.drawEllipse(center, 3.0, 3.0)

    p.restore()


def format_hermes_card_text(
    hermes_data: Dict[str, Any],
) -> Tuple[str, str, str, bool, bool]:
    """Hermes verisinden (val_str, lbl_str, status_key, is_busy, is_online) üretir."""
    if not isinstance(hermes_data, dict):
        hermes_data = {"status": str(hermes_data)} if hermes_data else {}

    raw_status = str(hermes_data.get("status", "")).strip().lower()
    is_active = bool(hermes_data.get("active", False))
    is_busy = raw_status in ("busy", "working", "thinking", "mesgul", "meşgul") or bool(hermes_data.get("busy", False))
    is_online = is_busy or is_active or raw_status in ("online", "idle", "ready", "active", "cevrimici", "çevrimiçi") or bool(hermes_data.get("online", False))

    if is_busy:
        status_key = "busy"
    elif is_online:
        status_key = "online"
    else:
        status_key = "offline"

    # 1. Bellek özeti
    mem_val = hermes_data.get("memory") or hermes_data.get("memory_mb") or hermes_data.get("ram_mb") or hermes_data.get("ram")
    if mem_val is not None and mem_val != "":
        if isinstance(mem_val, (int, float)):
            mem_str = f"{mem_val:.0f} MB" if mem_val < 1024 else f"{mem_val/1024:.1f} GB"
        else:
            m_s = str(mem_val).strip()
            mem_str = m_s if ("mb" in m_s.lower() or "gb" in m_s.lower()) else f"{m_s} MB"
    elif "memory_pct" in hermes_data:
        mem_str = f"%{hermes_data['memory_pct']:.0f} RAM"
    else:
        mem_str = ""

    # 2. Oturum özeti
    if "session_summary" in hermes_data and hermes_data["session_summary"]:
        sess_str = str(hermes_data["session_summary"])
    elif "sessions" in hermes_data:
        s = hermes_data["sessions"]
        if isinstance(s, int):
            sess_str = f"{s} oturum"
        elif isinstance(s, list):
            sess_str = f"{len(s)} oturum"
        else:
            sess_str = str(s)
    elif "session_count" in hermes_data:
        sess_str = f"{hermes_data['session_count']} oturum"
    elif "task_summary" in hermes_data and hermes_data["task_summary"]:
        sess_str = str(hermes_data["task_summary"])
    elif "task" in hermes_data and hermes_data["task"]:
        sess_str = str(hermes_data["task"])
    elif "activity" in hermes_data and hermes_data["activity"]:
        sess_str = str(hermes_data["activity"])
    else:
        sess_str = ""

    # 3. val_str ve lbl_str belirleme
    if "val_str" in hermes_data and "lbl_str" in hermes_data:
        val_str = str(hermes_data["val_str"])
        lbl_str = str(hermes_data["lbl_str"])
    else:
        val_str = str(hermes_data.get("title") or "Hermes")
        if mem_str and sess_str:
            lbl_str = f"{mem_str} · {sess_str}"
        elif mem_str:
            lbl_str = f"{mem_str} bellek"
        elif sess_str:
            lbl_str = sess_str
        else:
            lbl_str = "Çalışıyor" if is_busy else ("Çevrimiçi" if is_online else "Çevrimdışı")

    return val_str, lbl_str, status_key, is_busy, is_online


def measure_hermes_card_width(
    hermes_data: Optional[Dict[str, Any]] = None,
    show_text: bool = True,
) -> float:
    """Hermes asistan kartının genişliğini döndürür (metinsiz modda 52px, show_text=True'da 184px veya dinamik)."""
    if not show_text:
        return HERMES_CARD_TEXTLESS_WIDTH
    if not hermes_data:
        return HERMES_CARD_WIDTH
    val_str, lbl_str, _, _, _ = format_hermes_card_text(hermes_data)
    f_val = _get_font(12.0, QFont.Weight.DemiBold)
    f_lbl = _get_font(11.0, QFont.Weight.Normal)
    fm_v = _get_fm(f_val)
    fm_l = _get_fm(f_lbl)
    w_text = max(fm_v.horizontalAdvance(val_str), fm_l.horizontalAdvance(lbl_str))
    w_total = 70.0 + w_text
    return max(140.0, min(220.0, float(math.ceil(w_total))))


def draw_hermes_card(
    p: QPainter,
    rect: QRectF,
    hermes_data: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    show_text: bool = True,
    pulse_phase: Optional[float] = None,
) -> None:
    """Hermes asistan kartı: aktiflik nabız noktası (çevrimiçi yeşil, meşgul mor puls), bellek ve oturum özeti."""
    draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    val_str, lbl_str, status_key, is_busy, is_online = format_hermes_card_text(hermes_data)

    # Sol slot (40x40 / height-adaptive): metinsiz modda kart dar ise ortalanır
    slot_rect = _card_slot_rect(rect, show_text, base_pad_x=10.0)

    p.save()
    p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
    p.setBrush(QColor(255, 255, 255, 12))
    p.drawRoundedRect(slot_rect, 10.0, 10.0)

    # Hermes vektörel glif
    draw_hermes_glyph(p, slot_rect)

    # Hermes aktiflik nabız noktası (sağ üst köşede)
    dot_pos = QPointF(slot_rect.right() - 5.0, slot_rect.top() + 7.0)
    draw_hermes_pulse_dot(p, dot_pos, status=status_key, pulse_phase=pulse_phase)
    p.restore()

    if not show_text:
        return

    # Sağ taraf metin alanı (x = rect.x() + 58.0)
    bx = rect.x() + 58.0
    by = rect.y() + (rect.height() - 34.0) / 2.0
    bw = max(20.0, rect.right() - 10.0 - bx)

    p.save()
    f_val = _get_font(12.0, QFont.Weight.DemiBold)
    p.setFont(f_val)
    p.setPen(COLOR_TXT_PRIMARY)
    p.drawText(QRectF(bx, by, bw, 18.0), Qt.AlignLeft | Qt.AlignVCenter, val_str)

    f_lbl = _get_font(11.0, QFont.Weight.Normal)
    p.setFont(f_lbl)
    p.setPen(COLOR_TXT_MUTED)
    p.drawText(QRectF(bx, by + 18.0, bw, 16.0), Qt.AlignLeft | Qt.AlignVCenter, lbl_str)
    p.restore()


# ==============================================================================
# 2F. DIKTE VOICE ASSISTANT CARD
# ==============================================================================

def draw_dikte_mic_icon(
    p: QPainter,
    rect: QRectF,
    color: Optional[QColor] = None,
    recording: bool = False,
    pulse_phase: Optional[float] = None,
) -> None:
    """Dikte mikrofon ikonu: kayıtta kırmızı + yumuşak puls, hazırda mavi."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    center = rect.center()
    cx, cy = center.x(), center.y()
    mic_color = color or (COLOR_DIKTE_RECORDING if recording else COLOR_DIKTE_READY)

    if recording:
        # Kayıt anında kırmızı yumuşak nefes alan halka
        phase = pulse_phase if pulse_phase is not None else (time.time() * 2.5)
        wave = (math.sin(phase * math.pi * 2.0) + 1.0) * 0.5
        halo_r = 13.0 + wave * 4.0
        halo_alpha = max(10, int((1.0 - wave) * 80) + 20)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(mic_color.red(), mic_color.green(), mic_color.blue(), halo_alpha))
        p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

    # 1. Kapsül başlığı (yuvarlak köşeli dikdörtgen)
    capsule_rect = QRectF(cx - 3.5, cy - 8.0, 7.0, 11.5)
    p.setPen(QPen(mic_color, 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(QBrush(mic_color))
    p.drawRoundedRect(capsule_rect, 3.5, 3.5)

    # 2. Mikrofon beşiği (U-şekilli yay)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(mic_color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    path_cradle = _get_mic_cradle_path(cx, cy)
    p.drawPath(path_cradle)

    # 3. Dikey sap
    p.drawLine(QPointF(cx, cy + 5.5), QPointF(cx, cy + 9.5))

    # 4. Yatay taban ayağı
    p.drawLine(QPointF(cx - 4.5, cy + 9.5), QPointF(cx + 4.5, cy + 9.5))
    p.restore()


def format_dikte_card_text(
    dikte_data: Dict[str, Any],
) -> Tuple[str, str, bool, str]:
    """Dikte verisinden (val_str, lbl_str, is_recording, mic_status) üretir."""
    if not isinstance(dikte_data, dict):
        dikte_data = {"status": str(dikte_data)} if dikte_data else {}

    raw_status = str(dikte_data.get("status", "idle")).strip().lower()
    is_recording = raw_status in ("recording", "record", "rec", "kayit", "kayıt", "listening")
    is_transcribing = raw_status in ("transcribing", "isleniyor", "işleniyor")
    is_running = bool(dikte_data.get("running", True)) if "running" in dikte_data else True

    # Son transkripsiyon süresini çek ve biçimlendir
    dur = (
        dikte_data.get("last_duration")
        or dikte_data.get("last_duration_sec")
        or dikte_data.get("duration")
        or dikte_data.get("duration_sec")
        or dikte_data.get("last_transcription_duration")
        or dikte_data.get("transcription_duration")
    )
    dur_str = ""
    if dur is not None and dur != "":
        if isinstance(dur, (int, float)):
            dur_float = float(dur)
            dur_str = f"{dur_float:.2f} s" if dur_float < 10.0 else f"{dur_float:.1f} s"
        else:
            s_dur = str(dur).strip()
            dur_str = s_dur if ("s" in s_dur.lower()) else f"{s_dur} s"

    if "val_str" in dikte_data and "lbl_str" in dikte_data:
        val_str = str(dikte_data["val_str"])
        lbl_str = str(dikte_data["lbl_str"])
    elif is_recording:
        val_str = "Kayıtta"
        lbl_str = f"Son: {dur_str}" if dur_str else "Dikte dinliyor"
    elif is_transcribing:
        val_str = "İşleniyor..."
        lbl_str = f"Son: {dur_str}" if dur_str else "Yazıya dökülüyor"
    elif not is_running and raw_status in ("stopped", "offline"):
        val_str = "Kapalı"
        lbl_str = "Dikte çalışmıyor"
    elif dur_str:
        if "title" in dikte_data:
            val_str = str(dikte_data["title"])
            lbl_str = f"Son: {dur_str}"
        else:
            val_str = dur_str
            lbl_str = "Son transkripsiyon"
    else:
        val_str = "Hazır"
        lbl_str = "Dikte · Türkçe"

    mic_status = "recording" if is_recording else ("transcribing" if is_transcribing else "ready")
    return val_str, lbl_str, is_recording, mic_status


def measure_dikte_card_width(
    dikte_data: Optional[Dict[str, Any]] = None,
    show_text: bool = True,
) -> float:
    """Dikte ses kartının genişliğini döndürür (metinsiz modda 52px, show_text=True'da 170px veya dinamik)."""
    if not show_text:
        return DIKTE_CARD_TEXTLESS_WIDTH
    if not dikte_data:
        return DIKTE_CARD_WIDTH
    val_str, lbl_str, _, _ = format_dikte_card_text(dikte_data)
    f_val = _get_font(12.0, QFont.Weight.DemiBold)
    f_lbl = _get_font(11.0, QFont.Weight.Normal)
    fm_v = _get_fm(f_val)
    fm_l = _get_fm(f_lbl)
    w_text = max(fm_v.horizontalAdvance(val_str), fm_l.horizontalAdvance(lbl_str))
    w_total = 70.0 + w_text
    return max(130.0, min(210.0, float(math.ceil(w_total))))


def draw_dikte_card(
    p: QPainter,
    rect: QRectF,
    dikte_data: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    show_text: bool = True,
    pulse_phase: Optional[float] = None,
) -> None:
    """Dikte ses asistan kartı: mikrofon ikonu (kayıtta kırmızı, hazırda mavi), son transkripsiyon süresi."""
    draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    val_str, lbl_str, is_recording, mic_status = format_dikte_card_text(dikte_data)

    # Sol slot (40x40 / height-adaptive): metinsiz modda kart dar ise ortalanır
    slot_rect = _card_slot_rect(rect, show_text, base_pad_x=10.0)

    p.save()
    p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
    p.setBrush(QColor(255, 255, 255, 12))
    p.drawRoundedRect(slot_rect, 10.0, 10.0)

    # Dikte mikrofon ikonu
    draw_dikte_mic_icon(p, slot_rect, recording=is_recording, pulse_phase=pulse_phase)
    p.restore()

    if not show_text:
        return

    # Sağ taraf metin alanı (x = rect.x() + 58.0)
    bx = rect.x() + 58.0
    by = rect.y() + (rect.height() - 34.0) / 2.0
    bw = max(20.0, rect.right() - 10.0 - bx)

    p.save()
    f_val = _get_font(12.0, QFont.Weight.DemiBold, tabular=True)
    p.setFont(f_val)
    p.setPen(COLOR_DIKTE_RECORDING if is_recording else COLOR_TXT_PRIMARY)
    p.drawText(QRectF(bx, by, bw, 18.0), Qt.AlignLeft | Qt.AlignVCenter, val_str)

    f_lbl = _get_font(11.0, QFont.Weight.Normal)
    p.setFont(f_lbl)
    p.setPen(COLOR_TXT_MUTED)
    p.drawText(QRectF(bx, by + 18.0, bw, 16.0), Qt.AlignLeft | Qt.AlignVCenter, lbl_str)
    p.restore()


# ==============================================================================
# 2G. FILE RACK CARD
# ==============================================================================

def format_file_rack_card_text(
    rack_data: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str, int]:
    """Dosya Rafı kart metinlerini formatlar: ('Dosya Rafı', 'X dosya' | 'Boş', count)."""
    data = rack_data or {}
    count = max(0, int(data.get("count", 0) or 0))
    val_str = "Dosya Rafı"
    if count == 0:
        lbl_str = "Boş"
    elif count == 1:
        lbl_str = "1 dosya"
    else:
        lbl_str = f"{count} dosya"
    return val_str, lbl_str, count


def measure_file_rack_card_width(
    rack_data: Optional[Dict[str, Any]] = None,
    show_text: bool = True,
) -> float:
    """File Rack kartının genişliğini hesaplar (metinsiz modda 52px, show_text=True'da dinamik/160px)."""
    if not show_text:
        return FILE_RACK_CARD_TEXTLESS_WIDTH
    if not rack_data:
        return FILE_RACK_CARD_WIDTH
    val_str, lbl_str, _ = format_file_rack_card_text(rack_data)
    f_val = _get_font(12.0, QFont.Weight.DemiBold)
    f_lbl = _get_font(11.0, QFont.Weight.Normal)
    fm_v = _get_fm(f_val)
    fm_l = _get_fm(f_lbl)
    w_text = max(fm_v.horizontalAdvance(val_str), fm_l.horizontalAdvance(lbl_str))
    w_total = 70.0 + w_text
    return max(130.0, min(200.0, float(math.ceil(w_total))))


def draw_file_rack_glyph(p: QPainter, rect: QRectF, color: Optional[QColor] = None) -> None:
    """File Rack ikon çizimi: dosya rafı/kutusu ve belgeler."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    center = rect.center()
    cx, cy = center.x(), center.y()
    pen_col = color or COLOR_TXT_PRIMARY
    pen = QPen(pen_col, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    # Raf tepsisi alt kenarı ve dudakları
    p.drawLine(QPointF(cx - 9.0, cy + 7.0), QPointF(cx + 9.0, cy + 7.0))
    p.drawLine(QPointF(cx - 9.0, cy + 7.0), QPointF(cx - 9.0, cy + 4.0))
    p.drawLine(QPointF(cx + 9.0, cy + 7.0), QPointF(cx + 9.0, cy + 4.0))

    # Arka belge
    p.drawRoundedRect(QRectF(cx - 6.0, cy - 8.0, 12.0, 10.0), 1.5, 1.5)
    # Ön belge
    p.drawRoundedRect(QRectF(cx - 8.0, cy - 4.0, 16.0, 9.0), 1.5, 1.5)
    p.restore()


def draw_file_rack_card(
    p: QPainter,
    rect: QRectF,
    rack_data: Optional[Dict[str, Any]] = None,
    hover: bool = False,
    press_scale: float = 1.0,
    show_text: bool = True,
    pulse_phase: Optional[float] = None,
) -> None:
    """Dosya Rafı kartı: raf glifi, metinsiz modda sayı rozeti ve dosya sayısı özeti."""
    bt = theme.active_bar_theme()
    is_petrol = bt == "petrol"
    if is_petrol:
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        if abs(press_scale - 1.0) > 0.001:
            c = rect.center()
            p.translate(c)
            p.scale(press_scale, press_scale)
            p.translate(-c)
        card_bg = theme.color("MEDIA_CAPSULE_HOVER" if hover else "MEDIA_CAPSULE_BG", "petrol")
        card_brd = theme.color("ACCENT_PRIMARY" if hover else "MEDIA_CAPSULE_BORDER", "petrol")
        if hover:
            card_brd = QColor(card_brd.red(), card_brd.green(), card_brd.blue(), 120)
        p.setPen(QPen(card_brd, 1.0))
        p.setBrush(card_bg)
        p.drawPath(theme.rounded_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), CARD_RADIUS))
        p.restore()
    else:
        draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    val_str, lbl_str, count = format_file_rack_card_text(rack_data)

    slot_rect = _card_slot_rect(rect, show_text, base_pad_x=10.0)

    aurora = theme.is_aurora()
    p.save()
    if is_petrol:
        p.setPen(QPen(theme.color("BORDER_HAIRLINE", "petrol"), 1.0))
        p.setBrush(theme.color("BG_SURFACE_ELEVATED", "petrol"))
        p.drawRoundedRect(slot_rect, 10.0, 10.0)
        draw_file_rack_glyph(p, slot_rect, theme.color("ACCENT_PRIMARY", "petrol"))
    elif aurora:
        tile_sz = min(32.0, slot_rect.width() - 4.0)
        tile_r = QRectF(slot_rect.center().x() - tile_sz / 2.0, slot_rect.center().y() - tile_sz / 2.0, tile_sz, tile_sz)
        theme.draw_aurora_glass_tile(p, tile_r, radius=10.0, hover=hover)
        draw_file_rack_glyph(p, slot_rect, QColor(255, 255, 255, 245))
    else:
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.setBrush(QColor(255, 255, 255, 12))
        p.drawRoundedRect(slot_rect, 10.0, 10.0)

        draw_file_rack_glyph(p, slot_rect)

    # Metinsiz kompakt modda (44 px) sağ üst köşede okunaklı sayı rozeti
    if not show_text and count > 0:
        badge_txt = "99+" if count > 99 else str(count)
        f_b = _get_font(10.0, QFont.Weight.Bold)
        fm_b = _get_fm(f_b)
        bw = max(16.0, min(rect.width() - 4.0, fm_b.horizontalAdvance(badge_txt) + 8.0))
        bh = 15.0
        bx_r = min(rect.right() - bw - 1.5, slot_rect.right() - bw + 3.0)
        by_r = max(rect.top() + 1.5, slot_rect.top() - 2.0)
        br = QRectF(bx_r, by_r, bw, bh)
        if is_petrol:
            badge_bg = theme.color("ACCENT_PRIMARY", "petrol")
            badge_border = theme.color("BG_PANEL_OPAQUE", "petrol")
            badge_fg = QColor("#0B2227")
        else:
            badge_bg = theme.color("ACCENT_PRIMARY")
            badge_border = QColor(13, 15, 19, 235)
            badge_fg = QColor("#0E1420")
        p.setPen(QPen(badge_border, 1.2))
        p.setBrush(badge_bg)
        p.drawRoundedRect(br, bh / 2.0, bh / 2.0)
        p.setFont(f_b)
        p.setPen(badge_fg)
        p.drawText(br, Qt.AlignCenter, badge_txt)
    p.restore()

    if not show_text:
        return

    # Sağ taraf metin alanı
    bx = rect.x() + 58.0
    by = rect.y() + (rect.height() - 34.0) / 2.0
    bw = max(20.0, rect.right() - 10.0 - bx)

    p.save()
    f_val = _get_font(12.0, QFont.Weight.DemiBold)
    p.setFont(f_val)
    p.setPen(theme.color("TEXT_PRIMARY", "petrol") if is_petrol else COLOR_TXT_PRIMARY)
    p.drawText(QRectF(bx, by, bw, 18.0), Qt.AlignLeft | Qt.AlignVCenter, val_str)

    f_lbl = _get_font(11.0, QFont.Weight.Normal)
    p.setFont(f_lbl)
    p.setPen(theme.color("TEXT_MUTED", "petrol") if is_petrol else COLOR_TXT_MUTED)
    p.drawText(QRectF(bx, by + 18.0, bw, 16.0), Qt.AlignLeft | Qt.AlignVCenter, lbl_str)
    p.restore()


# ==============================================================================
# 3. SYSTEM CARD (RING GAUGES)
# ==============================================================================

def get_sys_ring_color(val: float, base_col: QColor, is_ram: Optional[bool] = None) -> QColor:
    """Select base, amber, or red for sys ring gauge.

    İşlemci: >=75 turuncu, >=90 kırmızı (v33 ortak kural). Bellek: Personala'nin bilgisayarında normalde %74-77
    olduğu için (27 Eki 2026 ölçümü) >=85 turuncu, >=93 kırmızı; yoksa mor halka hiç görünmezdi.
    """
    if is_ram is None:  # v24'ten beri iki renk aynı: nesne kimliğine bak (eski çağrılar için)
        is_ram = base_col is COLOR_RAM_BAR
    red_at, amber_at = (93.0, 85.0) if is_ram else (RING_CRIT_AT, RING_WARN_AT)
    return usage_color(val, base_col, warn_at=amber_at, crit_at=red_at)


def _parse_sys_metric(val: Any) -> Optional[float]:
    """Safely coerce sys metric to float in [0, 100], returns None on invalid/missing/NaN/Inf."""
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return max(0.0, min(100.0, f))
    except (TypeError, ValueError):
        return None


def draw_sys_monitor_glyph(p: QPainter, rect: QRectF, color: Optional[QColor] = None) -> None:
    """Draw desktop monitor glyph centered inside concentric ring hole."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    cx, cy = rect.center().x(), rect.center().y()
    scale = min(rect.width(), rect.height()) / 24.0
    fg = color or COLOR_ACCENT_BLUE
    pen = QPen(fg, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    sx = cx - 12.0 * scale
    sy = cy - 12.0 * scale
    screen_rect = QRectF(sx + 2.0 * scale, sy + 3.0 * scale, 20.0 * scale, 14.0 * scale)
    p.drawRoundedRect(screen_rect, 2.0 * scale, 2.0 * scale)
    # Stand vertical:
    p.drawLine(QPointF(cx, sy + 17.0 * scale), QPointF(cx, sy + 21.0 * scale))
    # Stand base:
    p.drawLine(QPointF(cx - 4.0 * scale, sy + 21.0 * scale), QPointF(cx + 4.0 * scale, sy + 21.0 * scale))
    p.restore()


class SysPeakTracker:
    """Tracks 60-second rolling peak usage for system metrics (CPU, RAM)."""

    def __init__(self, window_sec: float = 60.0) -> None:
        self.window_sec = float(window_sec)
        self._history: Dict[str, List[Tuple[float, float]]] = {
            "cpu": [],
            "ram": [],
        }

    def record(self, metric: str, val: Any, now: Optional[float] = None) -> None:
        parsed = _parse_sys_metric(val)
        if parsed is None:
            return
        t = time.monotonic() if now is None else float(now)
        samples = self._history.setdefault(metric, [])
        cutoff = t - self.window_sec
        # Rate-limit identical samples during high-FPS paints
        if samples and samples[-1][1] == parsed and (t - samples[-1][0]) < 0.25:
            samples[-1] = (t, parsed)
        else:
            samples.append((t, parsed))

        while samples and samples[0][0] < cutoff:
            samples.pop(0)

    def get_peak(self, metric: str, now: Optional[float] = None) -> Optional[float]:
        t = time.monotonic() if now is None else float(now)
        samples = self._history.get(metric, [])
        cutoff = t - self.window_sec
        while samples and samples[0][0] < cutoff:
            samples.pop(0)

        if not samples:
            return None
        return max(v for _, v in samples)

    def reset(self, metric: Optional[str] = None) -> None:
        if metric is not None:
            if metric in self._history:
                self._history[metric].clear()
        else:
            for s in self._history.values():
                s.clear()

    def clear(self) -> None:
        self.reset()


sys_peak_tracker: SysPeakTracker = SysPeakTracker(window_sec=60.0)
_SYS_PEAK_TRACKER: SysPeakTracker = sys_peak_tracker


def record_sys_peak_sample(metric: str, val: Any, now: Optional[float] = None) -> None:
    """Record a metric reading into the rolling 60-second peak tracker."""
    sys_peak_tracker.record(metric, val, now=now)


def get_sys_peak(metric: str, now: Optional[float] = None) -> Optional[float]:
    """Get the peak value for a metric over the sliding 60-second window."""
    return sys_peak_tracker.get_peak(metric, now=now)


def get_sys_peaks(now: Optional[float] = None) -> Tuple[Optional[float], Optional[float]]:
    """Get (cpu_peak, ram_peak) over the sliding 60-second window."""
    return (sys_peak_tracker.get_peak("cpu", now=now),
            sys_peak_tracker.get_peak("ram", now=now))


def reset_sys_peaks(metric: Optional[str] = None) -> None:
    """Reset the rolling peak history for metric or all metrics."""
    sys_peak_tracker.reset(metric=metric)


def draw_sys_card(
    p: QPainter,
    rect: QRectF,
    sys_data: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
    cpu_disp: Optional[float] = None,
    ram_disp: Optional[float] = None,
    opacity: float = 1.0,
    cpu_peak: Optional[float] = None,
    ram_peak: Optional[float] = None,
    now_monotonic: Optional[float] = None,
) -> None:
    """Renders 52x52 System card with concentric ring gauges (Outer: CPU, Inner: RAM, Center: Monitor glyph)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)

    eff_op = max(0.0, min(1.0, opacity))
    if eff_op < 1.0:
        p.setOpacity(eff_op)

    draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    has_err = bool(sys_data.get("err"))
    raw_cpu = None if has_err else sys_data.get("cpu")
    raw_ram = None if has_err else sys_data.get("ram")

    c_metric = cpu_disp if (cpu_disp is not None and not has_err and raw_cpu is not None) else raw_cpu
    r_metric = ram_disp if (ram_disp is not None and not has_err and raw_ram is not None) else raw_ram

    c_val = _parse_sys_metric(c_metric)
    r_val = _parse_sys_metric(r_metric)

    if not has_err:
        if raw_cpu is not None:
            record_sys_peak_sample("cpu", raw_cpu, now=now_monotonic)
        elif c_val is not None:
            record_sys_peak_sample("cpu", c_val, now=now_monotonic)

        if raw_ram is not None:
            record_sys_peak_sample("ram", raw_ram, now=now_monotonic)
        elif r_val is not None:
            record_sys_peak_sample("ram", r_val, now=now_monotonic)

    effective_cpu_peak = cpu_peak
    if effective_cpu_peak is None:
        effective_cpu_peak = sys_data.get("cpu_peak")
    if effective_cpu_peak is None and not has_err and c_val is not None:
        effective_cpu_peak = get_sys_peak("cpu", now=now_monotonic)
    effective_cpu_peak_val = _parse_sys_metric(effective_cpu_peak) if not has_err else None
    if not has_err and c_val is not None and effective_cpu_peak_val is not None:
        effective_cpu_peak_val = max(c_val, effective_cpu_peak_val)

    effective_ram_peak = ram_peak
    if effective_ram_peak is None:
        effective_ram_peak = sys_data.get("ram_peak")
    if effective_ram_peak is None and not has_err and r_val is not None:
        effective_ram_peak = get_sys_peak("ram", now=now_monotonic)
    effective_ram_peak_val = _parse_sys_metric(effective_ram_peak) if not has_err else None
    if not has_err and r_val is not None and effective_ram_peak_val is not None:
        effective_ram_peak_val = max(r_val, effective_ram_peak_val)

    # Concentric rings slot centered in card (height-adaptive for 40/44/52 px)
    slot_rect = _card_slot_rect(rect, show_text=False, base_pad_x=10.0)
    aurora = theme.is_aurora()

    def _fallback_glyph(painter: QPainter, s_rect: QRectF) -> None:
        if has_err:
            glyph_col = theme.color("STATUS_DANGER")
        else:
            glyph_col = QColor(255, 255, 255, 245) if aurora else theme.color("ACCENT_PRIMARY")
        draw_sys_monitor_glyph(painter, QRectF(s_rect.center().x() - 9.0, s_rect.center().y() - 9.0, 18.0, 18.0), glyph_col)

    draw_concentric_rings_slot(
        p,
        slot_rect,
        outer_pct=c_val if not has_err else None,
        outer_color=COLOR_CPU_BAR,
        inner_pct=r_val if not has_err else None,
        inner_color=COLOR_RAM_BAR,
        logo_pixmap=None,
        fallback_icon_fn=_fallback_glyph,
        outer_warn_at=75.0,
        outer_crit_at=90.0,
        inner_warn_at=85.0,
        inner_crit_at=93.0,
        outer_peak_pct=effective_cpu_peak_val,
        inner_peak_pct=effective_ram_peak_val,
        tile_style=None,
    )

    p.restore()


# ==============================================================================
# 4. MARKET CARD (OPTIONAL)
# ==============================================================================

def draw_market_card(
    p: QPainter,
    rect: QRectF,
    fx_data: Dict[str, Any],
    hover: bool = False,
    press_scale: float = 1.0,
) -> None:
    """Renders 160x52 Market card with Dolar and Gram altın rows."""
    draw_card_base(p, rect, CARD_RADIUS, hover=hover, press_scale=press_scale)

    raw_usd = fx_data.get("usd")
    if isinstance(raw_usd, dict):
        usd_rate = raw_usd.get("buying") or raw_usd.get("rate")
        usd_delta = raw_usd.get("change") or raw_usd.get("usd_chg")
    else:
        usd_rate = raw_usd
        usd_delta = fx_data.get("usd_chg")

    raw_gold = fx_data.get("gold")
    if isinstance(raw_gold, dict):
        gold_rate = raw_gold.get("buying") or raw_gold.get("rate")
        gold_delta = raw_gold.get("change") or raw_gold.get("gold_chg")
    else:
        gold_rate = raw_gold
        gold_delta = fx_data.get("gold_chg")

    usd_rate_f = sources._safe_float(usd_rate, None)
    usd_delta_f = sources._safe_float(usd_delta, None)
    gold_rate_f = sources._safe_float(gold_rate, None)
    gold_delta_f = sources._safe_float(gold_delta, None)

    usd_val_str = sources.fmt_tr(usd_rate_f, dec=2) if (usd_rate_f is not None and usd_rate_f > 0) else "—"
    gold_val_str = (
        sources.fmt_tr(gold_rate_f, dec=0 if gold_rate_f > 100 else 2)
        if (gold_rate_f is not None and gold_rate_f > 0)
        else "—"
    )

    if usd_delta_f is not None:
        usd_up = usd_delta_f >= 0.0
        usd_d_str = f"▲%{sources.fmt_tr(abs(usd_delta_f), dec=2)}" if usd_up else f"▼%{sources.fmt_tr(abs(usd_delta_f), dec=2)}"
    else:
        usd_up = True
        usd_d_str = "—"

    if gold_delta_f is not None:
        gold_up = gold_delta_f >= 0.0
        gold_d_str = f"▲%{sources.fmt_tr(abs(gold_delta_f), dec=2)}" if gold_up else f"▼%{sources.fmt_tr(abs(gold_delta_f), dec=2)}"
    else:
        gold_up = True
        gold_d_str = "—"

    f_sub = _get_font(11.0, QFont.Weight.Normal)
    f_lbl = _get_font(13.0, QFont.Weight.DemiBold, tabular=True)
    f_delta = _get_font(11.0, QFont.Weight.DemiBold, tabular=True)

    pad_x = 12.0
    bx = rect.x() + pad_x
    bw = rect.width() - pad_x * 2.0
    by = rect.y() + (rect.height() - 34.0) / 2.0

    p.save()
    # Row 1: Dolar
    p.setFont(f_sub)
    p.setPen(COLOR_TXT_MUTED)
    p.drawText(QRectF(bx, by, 50.0, 16.0), Qt.AlignLeft | Qt.AlignVCenter, "Dolar")

    # Right portion
    p.setFont(f_delta)
    if usd_delta_f is None:
        p.setPen(COLOR_TXT_MUTED)
    else:
        p.setPen(COLOR_BAR_GREEN if usd_up else COLOR_BAR_RED)
    fm_d = _get_fm(f_delta)
    dw1 = fm_d.horizontalAdvance(usd_d_str)
    p.drawText(QRectF(bx + bw - dw1, by, dw1, 16.0), Qt.AlignRight | Qt.AlignVCenter, usd_d_str)

    p.setFont(f_lbl)
    p.setPen(COLOR_TXT_PRIMARY)
    fm_l = _get_fm(f_lbl)
    vw1 = fm_l.horizontalAdvance(usd_val_str)
    p.drawText(QRectF(bx + bw - dw1 - vw1 - 5.0, by, vw1, 16.0), Qt.AlignRight | Qt.AlignVCenter, usd_val_str)

    # Row 2: Gram altın
    by2 = by + 18.0
    p.setFont(f_sub)
    p.setPen(COLOR_TXT_MUTED)
    p.drawText(QRectF(bx, by2, 70.0, 16.0), Qt.AlignLeft | Qt.AlignVCenter, "Gram altın")

    p.setFont(f_delta)
    if gold_delta_f is None:
        p.setPen(COLOR_TXT_MUTED)
    else:
        p.setPen(COLOR_BAR_GREEN if gold_up else COLOR_BAR_RED)
    dw2 = fm_d.horizontalAdvance(gold_d_str)
    p.drawText(QRectF(bx + bw - dw2, by2, dw2, 16.0), Qt.AlignRight | Qt.AlignVCenter, gold_d_str)

    p.setFont(f_lbl)
    p.setPen(COLOR_TXT_PRIMARY)
    vw2 = fm_l.horizontalAdvance(gold_val_str)
    p.drawText(QRectF(bx + bw - dw2 - vw2 - 5.0, by2, vw2, 16.0), Qt.AlignRight | Qt.AlignVCenter, gold_val_str)

    p.restore()


# ==============================================================================
# 5. CLOCK V1 'SADE'
# ==============================================================================

TR_MONTHS: Dict[int, str] = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}


def format_clock_v1_date(d: dt.date) -> str:
    """Format date for Clock V1, e.g. 'Sal, 27 Ekim'."""
    weekday = TR_DAYS_SHORT.get(d.weekday(), "")
    month_name = TR_MONTHS.get(d.month, "")
    return f"{weekday}, {d.day} {month_name}"


CLOCK_TIME_FONT_SIZE: float = theme.TYPE_CLOCK[0]  # 14.0 px unified (Spec 4.4)
CLOCK_DATE_FONT_SIZE: float = theme.TYPE_CAPTION[0]  # 11.0 px unified (Spec 4.4)
CLOCK_TIME_FONT_SIZE_AURORA: float = CLOCK_TIME_FONT_SIZE
CLOCK_DATE_FONT_SIZE_AURORA: float = CLOCK_DATE_FONT_SIZE


def measure_clock_time_width(now: Optional[dt.datetime] = None) -> float:
    """Yalnızca saat ve tarih metni için genişlik (Clock V1)."""
    if now is None:
        now = dt.datetime.now(sources.LOCAL_TZ)
    time_str = now.strftime("%H:%M")
    date_str = format_clock_v1_date(now.date())
    f_time = _get_font(
        CLOCK_TIME_FONT_SIZE,
        QFont.Weight.DemiBold,
        tabular=True,
        letter_spacing=-0.2,
    )
    f_date = _get_font(CLOCK_DATE_FONT_SIZE, QFont.Weight.Medium)
    fm_time = _get_fm(f_time)
    fm_date = _get_fm(f_date)
    w_time = _text_width(fm_time, time_str)
    w_date = _text_width(fm_date, date_str)
    w_clock_text = max(w_time, w_date)
    return float(math.ceil(10.0 + w_clock_text + 10.0))


def measure_weather_badge_width(temp_str: Optional[str] = None) -> float:
    """Yalnızca hava durumu rozeti genişliği (ikon 14px + boşluk 5px + sıcaklık 12.5px)."""
    if not temp_str:
        return 0.0
    f_temp = _get_font(12.5, QFont.Weight.DemiBold, tabular=True)
    fm_temp = _get_fm(f_temp)
    w_temp = _text_width(fm_temp, temp_str)
    return float(math.ceil(8.0 + 14.0 + 5.0 + w_temp + 8.0))


_WEATHER_ICON_CACHE: LRUCache = LRUCache(32)
_WEATHER_BADGE_CACHE: LRUCache = LRUCache(32)


def _get_weather_icon_pixmap(icon_name: str, size: float = 14.0, dpr: float = 1.0) -> QPixmap:
    icon_key = (str(icon_name), round(float(size), 1), round(float(dpr), 2))
    pm = _WEATHER_ICON_CACHE.get(icon_key)
    if pm is not None:
        return pm
    sz = float(size)
    dev_sz = max(1, int(round(sz * dpr)))
    pm = QPixmap(dev_sz, dev_sz)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)
    p2 = QPainter(pm)
    p2.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    theme.draw_weather_icon(p2, QRectF(0.0, 0.0, sz, sz), icon=icon_name)
    p2.end()
    _WEATHER_ICON_CACHE[icon_key] = pm
    return pm


def draw_weather_badge(
    p: QPainter,
    rect: QRectF,
    temp_str: str,
    hover: bool = False,
    press_scale: float = 1.0,
    wx_icon: str = "cloud",
) -> QRectF:
    """Hava durumu rozeti: 14px ikon + 5px + 12px/600 sıcaklık metni."""
    dpr = _device_ratio(p)
    bar_theme = theme.active_bar_theme()
    aurora = bar_theme == "aurora"
    badge_key = None
    if not hover and press_scale == 1.0:
        badge_key = (bar_theme, str(temp_str), str(wx_icon or "cloud"), int(round(rect.width())), int(round(rect.height())), round(dpr, 2))
        cached_badge = _WEATHER_BADGE_CACHE.get(badge_key)
        if cached_badge is not None:
            p.drawPixmap(rect.topLeft(), cached_badge)
            return rect

    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    if press_scale != 1.0:
        pc = rect.center()
        p.translate(pc)
        p.scale(press_scale, press_scale)
        p.translate(-pc)
    if hover:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.color("BG_SURFACE_HOVER"))
        p.drawRoundedRect(rect, CARD_RADIUS, CARD_RADIUS)

    f_temp = _get_font(12.5, QFont.Weight.DemiBold, tabular=True)
    fm_temp = _get_fm(f_temp)
    cy = rect.center().y()
    temp_base = cy + fm_temp.capHeight() / 2.0
    target_cloud_base = temp_base - 1.5
    if wx_icon == "cloud":
        cy_box = target_cloud_base - 3.82
    elif wx_icon == "partly":
        cy_box = target_cloud_base - 4.20
    elif wx_icon in ("rain", "drizzle", "snow", "storm"):
        cy_box = target_cloud_base - 1.20
    elif wx_icon == "fog":
        cy_box = target_cloud_base - 0.58
    elif wx_icon == "sun":
        cy_box = cy - 0.5
    else:
        cy_box = cy

    cur_x = rect.x() + 8.0
    icon_y = cy_box - 7.0
    r_icon = QRectF(cur_x, icon_y, 14.0, 14.0)

    icon_pm = _get_weather_icon_pixmap(wx_icon or "cloud", 14.0, dpr)
    p.save()
    p.setOpacity(1.0 if aurora else 0.85)
    p.drawPixmap(r_icon.topLeft(), icon_pm)
    p.restore()

    cur_x += 14.0 + 5.0
    p.setFont(f_temp)
    p.setPen(Qt.white)
    p.drawText(QPointF(cur_x, temp_base), temp_str)
    p.restore()

    if not hover and press_scale == 1.0:
        badge_w = int(round(rect.width()))
        badge_h = int(round(rect.height()))
        if badge_w > 0 and badge_h > 0:
            dev_w = max(1, int(round(badge_w * dpr)))
            dev_h = max(1, int(round(badge_h * dpr)))
            bpm = QPixmap(dev_w, dev_h)
            bpm.fill(Qt.GlobalColor.transparent)
            bpm.setDevicePixelRatio(dpr)
            bp = QPainter(bpm)
            bp.setRenderHint(QPainter.Antialiasing)
            bp.setRenderHint(QPainter.TextAntialiasing)
            local_r = QRectF(0.0, 0.0, float(badge_w), float(badge_h))
            local_cy = local_r.center().y()
            local_temp_base = local_cy + fm_temp.capHeight() / 2.0
            local_cloud_base = local_temp_base - 1.5
            if wx_icon == "cloud":
                l_cy_box = local_cloud_base - 3.82
            elif wx_icon == "partly":
                l_cy_box = local_cloud_base - 4.20
            elif wx_icon in ("rain", "drizzle", "snow", "storm"):
                l_cy_box = local_cloud_base - 1.20
            elif wx_icon == "fog":
                l_cy_box = local_cloud_base - 0.58
            elif wx_icon == "sun":
                l_cy_box = local_cy - 0.5
            else:
                l_cy_box = local_cy
            l_r_icon = QRectF(8.0, l_cy_box - 7.0, 14.0, 14.0)
            bp.save()
            bp.setOpacity(1.0 if aurora else 0.85)
            bp.drawPixmap(l_r_icon.topLeft(), icon_pm)
            bp.restore()
            bp.setFont(f_temp)
            bp.setPen(Qt.white)
            bp.drawText(QPointF(8.0 + 14.0 + 5.0, local_temp_base), temp_str)
            bp.end()
            _WEATHER_BADGE_CACHE[badge_key] = bpm

    return rect


def draw_clock_time(
    p: QPainter,
    rect: QRectF,
    hover: bool = False,
    press_scale: float = 1.0,
    now: Optional[dt.datetime] = None,
) -> QRectF:
    """Saat ve tarih metin bloğu (Spec 4.4: 14px DemiBold tnum + 2px + 11px Medium TEXT_SECONDARY)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    if press_scale != 1.0:
        pc = rect.center()
        p.translate(pc)
        p.scale(press_scale, press_scale)
        p.translate(-pc)
    if hover:
        p.setPen(Qt.NoPen)
        p.setBrush(theme.color("BG_SURFACE_HOVER"))
        p.drawRoundedRect(rect, CARD_RADIUS, CARD_RADIUS)
    if now is None:
        now = dt.datetime.now(sources.LOCAL_TZ)
    time_str = now.strftime("%H:%M")
    date_str = format_clock_v1_date(now.date())
    f_time = _get_font(CLOCK_TIME_FONT_SIZE, QFont.Weight.DemiBold, tabular=True, letter_spacing=-0.2)
    f_date = _get_font(CLOCK_DATE_FONT_SIZE, QFont.Weight.Medium)
    fm_time = _get_fm(f_time)
    fm_date = _get_fm(f_date)
    cy = rect.center().y()
    gap_td = 2.0
    cap_t = fm_time.capHeight()
    cap_d = fm_date.capHeight()
    total_h = cap_t + gap_td + cap_d
    time_base = cy - total_h / 2.0 + cap_t
    date_base = time_base + gap_td + cap_d
    text_x = rect.x() + 10.0
    avail_w = max(0.0, rect.right() - 10.0 - text_x)
    w_time = _text_width(fm_time, time_str)
    w_date = _text_width(fm_date, date_str)
    p.setFont(f_time)
    p.setPen(theme.color("TEXT_PRIMARY"))
    time_to_draw = _elided_text(fm_time, time_str, avail_w) if (w_time > avail_w and avail_w > 0.0) else time_str
    p.drawText(QPointF(text_x, time_base), time_to_draw)
    p.setFont(f_date)
    p.setPen(theme.color("TEXT_SECONDARY"))
    if avail_w >= 18.0:
        date_to_draw = _elided_text(fm_date, date_str, avail_w) if w_date > avail_w else date_str
        p.drawText(QPointF(text_x, date_base), date_to_draw)
    p.restore()
    return rect


def measure_clock_v1_width(
    now: Optional[dt.datetime] = None,
    temp_str: Optional[str] = None,
    has_weather: bool = True,
) -> float:
    """Measure exact width for Clock V1 Sade based on typography metrics."""
    if now is None:
        now = dt.datetime.now(sources.LOCAL_TZ)
    time_str = now.strftime("%H:%M")
    date_str = format_clock_v1_date(now.date())

    f_time = _get_font(
        CLOCK_TIME_FONT_SIZE,
        QFont.Weight.DemiBold,
        tabular=True,
        letter_spacing=-0.2,
    )
    f_date = _get_font(CLOCK_DATE_FONT_SIZE, QFont.Weight.Medium)

    fm_time = _get_fm(f_time)
    fm_date = _get_fm(f_date)
    w_time = _text_width(fm_time, time_str)
    w_date = _text_width(fm_date, date_str)
    w_clock_text = max(w_time, w_date)

    w = 10.0 + w_clock_text  # 10px left padding + clock/date text
    if has_weather and temp_str:
        f_temp = _get_font(12.5, QFont.Weight.DemiBold, tabular=True)
        fm_temp = _get_fm(f_temp)
        w_temp = _text_width(fm_temp, temp_str)
        # 14px icon + 5px gap + temp_w + 10px gap + 1px separator + 10px gap
        w += 14.0 + 5.0 + w_temp + 10.0 + 1.0 + 10.0
    w += 10.0  # 10px right padding
    return float(math.ceil(w))


def draw_clock_v1(
    p: QPainter,
    rect: QRectF,
    temp_str: Optional[str] = None,
    hover: bool = False,
    press_scale: float = 1.0,
    wx_icon: str = "cloud",
    has_weather: bool = True,
    now: Optional[dt.datetime] = None,
) -> Tuple[QRectF, Optional[QRectF]]:
    """Renders Clock V1 'Sade' without box or background (Spec 4.4)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)

    if press_scale != 1.0:
        pc = rect.center()
        p.translate(pc)
        p.scale(press_scale, press_scale)
        p.translate(-pc)

    if hover:
        p.setPen(Qt.NoPen)
        p.setBrush(theme.color("BG_SURFACE_HOVER"))
        p.drawRoundedRect(rect, CARD_RADIUS, CARD_RADIUS)

    if now is None:
        now = dt.datetime.now(sources.LOCAL_TZ)
    time_str = now.strftime("%H:%M")
    date_str = format_clock_v1_date(now.date())

    f_time = _get_font(
        CLOCK_TIME_FONT_SIZE,
        QFont.Weight.DemiBold,
        tabular=True,
        letter_spacing=-0.2,
    )
    f_date = _get_font(CLOCK_DATE_FONT_SIZE, QFont.Weight.Medium)

    fm_time = _get_fm(f_time)
    fm_date = _get_fm(f_date)

    cur_x = rect.x() + 10.0
    r_wx: Optional[QRectF] = None
    cy = rect.center().y()

    if has_weather and temp_str:
        wx_left = rect.x()
        f_temp = _get_font(12.5, QFont.Weight.DemiBold, tabular=True)
        fm_temp = _get_fm(f_temp)
        w_temp = _text_width(fm_temp, temp_str)
        temp_base = cy + fm_temp.capHeight() / 2.0

        # İkon ile sıcaklık yazısı optik baseline uyumu:
        # Bulut gövdesi tüm hava durumlarında aynı yatay hatta sabitlenir;
        # yağış/yıldırım/sis sarkmaları tipografik uzantı gibi doğal taşar,
        # güneş ise rakamların optik merkeziyle dengelenir.
        target_cloud_base = temp_base - 1.5
        if wx_icon == "cloud":
            cy_box = target_cloud_base - 3.82
        elif wx_icon == "partly":
            cy_box = target_cloud_base - 4.20
        elif wx_icon in ("rain", "drizzle", "snow", "storm"):
            cy_box = target_cloud_base - 1.20
        elif wx_icon == "fog":
            cy_box = target_cloud_base - 0.58
        elif wx_icon == "sun":
            cy_box = cy - 0.5
        else:
            cy_box = cy

        icon_y = cy_box - 7.0
        r_icon = QRectF(cur_x, icon_y, 14.0, 14.0)
        p.save()
        p.setOpacity(0.85)
        theme.draw_weather_icon(p, r_icon, icon=wx_icon or "cloud")
        p.restore()
        cur_x += 14.0 + 5.0
        p.setFont(f_temp)
        p.setPen(Qt.white)
        p.drawText(QPointF(cur_x, temp_base), temp_str)
        cur_x += w_temp + 10.0
        sep_x = cur_x
        draw_card_divider(p, sep_x, cy, 24.0)
        cur_x += 1.0 + 10.0
        # Hava durumu tıklama alanı: sol kenardan ayırıcıya kadar
        r_wx = QRectF(wx_left, rect.y(), max(0.0, sep_x + 1.0 - wx_left), rect.height())

    # Saat üst satır Semibold/13.5px, Tarih alt satır Medium 10.5px
    # aralarını 2.5px nefesli hizala; iki footer satırının sol kenarları BİREBİR AYNI x'te olacak.
    gap_td = 2.5
    cap_t = fm_time.capHeight()
    cap_d = fm_date.capHeight()
    total_h = cap_t + gap_td + cap_d
    time_base = cy - total_h / 2.0 + cap_t
    date_base = time_base + gap_td + cap_d
    text_x = cur_x

    # Dar alanda taşmayı önle: önce ikincil bilgi (tarih) elide edilir
    avail_w = max(0.0, rect.right() - 10.0 - text_x)
    w_time = _text_width(fm_time, time_str)
    w_date = _text_width(fm_date, date_str)

    p.setFont(f_time)
    p.setPen(Qt.white)
    time_to_draw = _elided_text(fm_time, time_str, avail_w) if (w_time > avail_w and avail_w > 0.0) else time_str
    p.drawText(QPointF(text_x, time_base), time_to_draw)

    p.setFont(f_date)
    p.setPen(COLOR_TXT_DATE)
    if avail_w >= 18.0:
        date_to_draw = _elided_text(fm_date, date_str, avail_w) if w_date > avail_w else date_str
        p.drawText(QPointF(text_x, date_base), date_to_draw)

    p.restore()
    return rect, r_wx


def draw_clock_block(
    p: QPainter,
    rect: QRectF,
    temp_str: Optional[str] = None,
    hover: bool = False,
    press_scale: float = 1.0,
    wx_icon: str = "cloud",
    has_weather: bool = True,
    now: Optional[dt.datetime] = None,
) -> Tuple[QRectF, Optional[QRectF]]:
    """Backward-compatible clock block routing to draw_clock_v1."""
    return draw_clock_v1(
        p=p,
        rect=rect,
        temp_str=temp_str,
        hover=hover,
        press_scale=press_scale,
        wx_icon=wx_icon,
        has_weather=has_weather,
        now=now,
    )


draw_clock_card = draw_clock_v1


# ==============================================================================
# 7. QUICK ACTION BUTTONS & TRAY CLUSTER
# ==============================================================================

QUICK_SETTINGS_W: float = 140.0  # Seçenek B stili alt alta 2 satır + tepsi oku
PILL_W_2 = 140.0  # güneş (üst) | hoparlör (alt) + tepsi oku (sağ)
PILL_W_3 = 188.0  # güneş | hoparlör | pil
BATTERY_PILL_W: float = 80.0   # yalnız pil kapsülü (dock'ta tek parça)

# Pil glifi ölçüleri (mantıksal px; çizim cihaz pikseline hizalanır)
BATTERY_BODY_W: float = 20.0
BATTERY_BODY_H: float = 10.0
BATTERY_TIP_W: float = 2.0
BATTERY_TIP_H: float = 4.0
BATTERY_FILL_INSET: float = 2.0
BATTERY_GLYPH_W: float = 23.0   # v22-C yuvarlak pil gövdesi (kapsül)
BATTERY_GLYPH_H: float = 11.5


def pill_width(has_battery: bool) -> float:
    """Kapsül genişliği: pil bölümü yalnızca pil verisi bilindiğinde eklenir."""
    return PILL_W_3 if has_battery else PILL_W_2


def battery_color(percent: Optional[float], charging: bool) -> QColor:
    """Şarjda yeşil (OK), boşta beyaz; <=20 ve şarjda değilse DANGER kırmızısı."""
    if charging:
        return QColor(panel_style.OK)
    if percent is not None and percent <= 20:
        return QColor(panel_style.DANGER)
    return QColor(255, 255, 255)


def _battery_metrics(dpr: float) -> Tuple[int, int, int, int, int]:
    """Glif ölçüleri cihaz pikselinde: gövde, uç, dolgu girintisi (tam sayı)."""
    bw = max(6, int(round(BATTERY_BODY_W * dpr)))
    bh = max(4, int(round(BATTERY_BODY_H * dpr)))
    tw = max(1, int(round(BATTERY_TIP_W * dpr)))
    th = max(2, int(round(BATTERY_TIP_H * dpr)))
    inset = max(1, int(round(BATTERY_FILL_INSET * dpr)))
    return bw, bh, tw, th, inset


def _bolt_path(bx: float, by: float, bw: float, bh: float) -> QPainterPath:
    key = (round(bx, 2), round(by, 2), round(bw, 2), round(bh, 2))
    path = _BATTERY_BOLT_CACHE.get(key)
    if path is None:
        pts = (
            (0.60, 0.0), (0.15, 0.55), (0.45, 0.55),
            (0.35, 1.0), (0.85, 0.42), (0.55, 0.42),
        )
        path = QPainterPath()
        for i, (px, py) in enumerate(pts):
            pt = QPointF(bx + px * bw, by + py * bh)
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        path.closeSubpath()
        if len(_BATTERY_BOLT_CACHE) > 64:
            _BATTERY_BOLT_CACHE.clear()
        _BATTERY_BOLT_CACHE[key] = path
    return path


def _paint_battery_bolt(p: QPainter, ix: int, iy: int, iw: int, ih: int, fw: int,
                        col: QColor, dpr: float) -> None:
    """Şimşek gövde içinde: dolgu üstünde PANEL_BG (kesip çıkar), boşlukta renkli."""
    if iw <= 0 or ih <= 0:
        return
    bw = max(3, int(round(4.5 * dpr)))
    bh = min(ih, max(4, int(round(7.0 * dpr))))
    bx = ix + (iw - bw) // 2
    by = iy + (ih - bh) // 2
    path = _bolt_path(bx / dpr, by / dpr, bw / dpr, bh / dpr)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    # dolgu üstünde koyu kesim
    if fw > 0:
        p.save()
        p.setClipRect(QRectF(ix / dpr, iy / dpr, fw / dpr, ih / dpr))
        p.setBrush(QColor(panel_style.PANEL_BG))
        p.drawPath(path)
        p.restore()
    # dolgusuz (koyu) alanda yeşil şimşek
    if fw < iw:
        p.save()
        p.setClipRect(QRectF((ix + fw) / dpr, iy / dpr, (iw - fw) / dpr, ih / dpr))
        p.setBrush(col)
        p.drawPath(path)
        p.restore()
    p.restore()


_BATTERY_GLYPH_CACHE: LRUCache = LRUCache(32)


def _get_battery_glyph_pixmap(
    bw: int, bh: int, tw: int, th: int, inset: int,
    lvl: int, col_rgba: int, dpr: float,
) -> QPixmap:
    key = (bw, bh, tw, th, inset, lvl, col_rgba, round(float(dpr), 2))
    pm = _BATTERY_GLYPH_CACHE.get(key)
    if pm is not None:
        return pm
    dev_w = bw + tw
    dev_h = bh
    pm = QPixmap(dev_w, dev_h)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)
    p2 = QPainter(pm)
    p2.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    col = QColor.fromRgba(col_rgba)
    pen_w = 1.0 / dpr
    p2.setPen(QPen(col, pen_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin))
    p2.setBrush(Qt.BrushStyle.NoBrush)
    p2.drawRect(QRectF(0.5 / dpr, 0.5 / dpr, (bw - 1) / dpr, (bh - 1) / dpr))
    tip_top = (bh - th) // 2
    p2.setPen(Qt.PenStyle.NoPen)
    p2.setBrush(col)
    p2.drawRect(QRectF(bw / dpr, tip_top / dpr, tw / dpr, th / dpr))
    iw = bw - 2 * inset
    ih = bh - 2 * inset
    if lvl > 0 and iw > 0 and ih > 0:
        fw = int(round(iw * lvl / 100.0))
        fw = max(1, min(iw, fw))
        p2.drawRect(QRectF(inset / dpr, inset / dpr, fw / dpr, ih / dpr))
    p2.end()
    _BATTERY_GLYPH_CACHE[key] = pm
    return pm


def _paint_battery_glyph(p: QPainter, left_dev: int, top_dev: int, percent: Optional[float],
                         charging: bool, col: QColor, dpr: float,
                         is_charging: Optional[bool] = None) -> int:
    """Pil glifini cihaz pikseline hizalı çizer; toplam cihaz pikseli genişliğini döndürür."""
    if is_charging is not None:
        charging = is_charging
    bw, bh, tw, th, inset = _battery_metrics(dpr)
    lvl = 0.0 if percent is None else max(0.0, min(100.0, float(percent)))

    if not charging:
        lvl_int = int(round(lvl))
        pm = _get_battery_glyph_pixmap(bw, bh, tw, th, inset, lvl_int, col.rgba(), dpr)
        p.save()
        p.drawPixmap(QPointF(left_dev / dpr, top_dev / dpr), pm)
        p.restore()
        return bw + tw

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    pen_w = 1.0 / dpr
    p.setPen(QPen(col, pen_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRect(QRectF((left_dev + 0.5) / dpr, (top_dev + 0.5) / dpr,
                      (bw - 1) / dpr, (bh - 1) / dpr))
    # uç (dolu, tam cihaz pikseli)
    tip_top = top_dev + (bh - th) // 2
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(col)
    p.drawRect(QRectF((left_dev + bw) / dpr, tip_top / dpr, tw / dpr, th / dpr))
    # dolgu (tam cihaz pikseli)
    iw = bw - 2 * inset
    ih = bh - 2 * inset
    fw = 0
    if lvl > 0.0 and iw > 0 and ih > 0:
        fw = int(round(iw * lvl / 100.0))
        fw = max(1, min(iw, fw))
        fill_rect = QRectF((left_dev + inset) / dpr, (top_dev + inset) / dpr,
                          fw / dpr, ih / dpr)
        p.drawRect(fill_rect)
        if charging:
            draw_charging_shimmer(p, fill_rect, radius=0.0, is_charging=True)
            _paint_battery_bolt(p, left_dev + inset, top_dev + inset, iw, ih, fw, col, dpr)
    elif charging:
        # seviye bilinmiyor: yine de şarj işareti ve dolum ışıltısı görünsün
        glyph_rect = QRectF((left_dev + inset) / dpr, (top_dev + inset) / dpr, iw / dpr, ih / dpr)
        draw_charging_shimmer(p, glyph_rect, radius=0.0, is_charging=True)
        _paint_battery_bolt(p, left_dev + inset, top_dev + inset, iw, ih, 0, col, dpr)
    p.restore()
    return bw + tw


def _draw_battery_segment(p: QPainter, r: QRectF, percent: float, charging: bool, bright: bool,
                          is_charging: Optional[bool] = None) -> None:
    if is_charging is not None:
        charging = is_charging
    col = battery_color(percent, charging)
    if col == QColor(255, 255, 255) and not bright:
        col = QColor(255, 255, 255, int(255 * 0.85))
    dpr = _device_ratio(p)
    bw, bh, tw, _th, _inset = _battery_metrics(dpr)
    glyph_w = bw + tw
    f = _get_font(13.0, QFont.Weight.DemiBold, tabular=True)
    fm = _get_fm(f)
    lvl = max(0.0, min(100.0, float(percent)))
    txt = f"%{int(round(lvl))}"
    gap = 5.0
    content_w = glyph_w / dpr + gap + _text_width(fm, txt)
    left_log = r.center().x() - content_w / 2.0
    left_dev = int(round(left_log * dpr))
    cy_dev = int(round(r.center().y() * dpr))
    top_dev = cy_dev - bh // 2
    p.save()
    _paint_battery_glyph(p, left_dev, top_dev, lvl, charging, col, dpr, is_charging=charging)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setFont(f)
    p.setPen(col)
    tx = (left_dev + glyph_w) / dpr + gap
    p.drawText(QRectF(tx, r.top(), max(0.0, r.right() - tx - 1.0), r.height()),
               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
    p.restore()


def _rounded_path(r: QRectF, radius: float) -> QPainterPath:
    return theme.rounded_path(r, radius)


_BOLT_PTS = ((0.62, 0.0), (0.12, 0.56), (0.46, 0.56), (0.36, 1.0), (0.88, 0.42), (0.54, 0.42))
_BOLT_PATH_CACHE: Dict[Tuple[float, float, float, float], QPainterPath] = {}


def _get_bolt_path(cx: float, cy: float, w_: float, h: float) -> QPainterPath:
    key = (round(cx, 2), round(cy, 2), round(w_, 2), round(h, 2))
    b = _BOLT_PATH_CACHE.get(key)
    if b is None:
        b = QPainterPath()
        for i, (px, py) in enumerate(_BOLT_PTS):
            pt = QPointF(cx - w_ / 2.0 + px * w_, cy - h / 2.0 + py * h)
            if i == 0:
                b.moveTo(pt)
            else:
                b.lineTo(pt)
        b.closeSubpath()
        if len(_BOLT_PATH_CACHE) > 64:
            _BOLT_PATH_CACHE.clear()
        _BOLT_PATH_CACHE[key] = b
    return b


def _paint_round_battery(p: QPainter, x: float, cy: float, percent: Optional[float], charging: bool,
                         fill_col: QColor, outline_col: QColor, dpr: float,
                         is_charging: Optional[bool] = None) -> float:
    """v22-C pil glifi: yuvarlak köşeli gövde + uç + yumuşak dolgu; şarjda gövdeye oyulmuş beyaz şimşek.

    Genişliği (mantıksal piksel) döndürür.
    """
    if is_charging is not None:
        charging = is_charging
    def snap(v: float) -> float:
        return round(v * dpr) / dpr

    bw, bh = BATTERY_GLYPH_W, BATTERY_GLYPH_H
    body = QRectF(snap(x), snap(cy - bh / 2.0), snap(bw), snap(bh))
    pen_w = 1.2
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(outline_col, pen_w))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(_rounded_path(body.adjusted(pen_w / 2, pen_w / 2, -pen_w / 2, -pen_w / 2), 3.2))
    tip = QRectF(body.right() + 1.2, body.center().y() - 2.4, 1.8, 4.8)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(outline_col)
    p.drawPath(_rounded_path(tip, 0.9))
    if percent is not None:
        lvl = max(0.0, min(100.0, float(percent)))
        inner = body.adjusted(2.6, 2.6, -2.6, -2.6)
        if lvl > 0.0 and inner.width() > 0 and inner.height() > 0:
            fw = max(inner.height() * 0.6, inner.width() * lvl / 100.0)  # %1 bile görünsün
            fill_rect = QRectF(inner.left(), inner.top(), fw, inner.height())
            p.setBrush(fill_col)
            p.drawPath(_rounded_path(fill_rect, 1.6))
            if charging:
                draw_charging_shimmer(p, fill_rect, radius=1.6, is_charging=True)
    if charging:
        h = bh + 3.0
        w_ = h * 0.62
        bolt = _get_bolt_path(body.center().x(), body.center().y(), w_, h)
        p.setPen(_PEN_BAT_BOLT)
        p.setBrush(QColor(255, 255, 255))
        p.drawPath(bolt)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(bolt)
        draw_charging_shimmer(p, body, radius=3.2, is_charging=True)
    p.restore()
    return body.width() + 3.0


PLUG_GLYPH_W: float = 20.0  # v24 fiş simgesi (kablo 6 + gövde 9 + uçlar 5), yükseklik 12


_BATTERY_PILL_CACHE: LRUCache = LRUCache(64)


def _get_battery_ring_pixmap(
    dia: float,
    stroke: float,
    lvl: float,
    is_ac: bool,
    col: QColor,
    dpr: float,
    is_none: bool = False,
    aurora: bool = False,
) -> QPixmap:
    dia_r = round(float(dia), 1)
    stroke_r = round(float(stroke), 1)
    lvl_int = int(round(lvl))
    key = (dia_r, stroke_r, bool(is_ac), lvl_int, col.rgba(), round(float(dpr), 2), bool(is_none), bool(aurora))
    pm = _BATTERY_PILL_CACHE.get(key)
    if pm is not None:
        return pm

    dev_sz = max(1, int(round(dia_r * dpr)))
    pm = QPixmap(dev_sz, dev_sz)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)

    p2 = QPainter(pm)
    p2.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p2.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    cx = dia_r / 2.0
    cy = dia_r / 2.0
    r = SPLIT_RING_RADIUS * (dia_r / 40.0) if dia_r >= 30.0 else (dia_r - stroke_r) / 2.0
    local_ring = QRectF(cx - r, cy - r, 2.0 * r, 2.0 * r)

    if aurora:
        # Buzlu cam dairesel gövde (Aurora temasında sol kanatla uyumlu)
        disc_r = max(4.0, r - stroke_r / 2.0 - 1.5)
        disc_rect = QRectF(cx - disc_r, cy - disc_r, 2.0 * disc_r, 2.0 * disc_r)
        disc_grad = QLinearGradient(disc_rect.topLeft(), disc_rect.bottomRight())
        disc_grad.setColorAt(0.0, QColor(255, 255, 255, 72))
        disc_grad.setColorAt(1.0, QColor(255, 255, 255, 34))
        p2.setPen(QPen(QColor(255, 255, 255, 45), 0.8))
        p2.setBrush(disc_grad)
        p2.drawEllipse(disc_rect)

    # Arka iz + aktif yay (12 yönünden saat yönünde)
    track_col = QColor(255, 255, 255, 72) if aurora else COLOR_RING_TRACK
    ring_stroke = (2.4 * (dia_r / 40.0)) if aurora else stroke_r
    arc_col = col
    if aurora:
        if not is_none and lvl <= 20.0 and not is_ac:
            arc_col = QColor("#FF3B30")
        elif is_ac:
            arc_col = QColor("#30D158")
        else:
            arc_col = QColor(255, 255, 255, 245)

    p2.setPen(QPen(track_col, ring_stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p2.setBrush(Qt.BrushStyle.NoBrush)
    p2.drawEllipse(local_ring)
    if lvl > 0.0:
        p2.setPen(QPen(arc_col, ring_stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if lvl >= 99.8:
            p2.drawEllipse(local_ring)
        else:
            span_angle = -int(round((lvl / 100.0) * 360 * 16))
            if span_angle != 0:
                p2.drawArc(local_ring, 90 * 16, span_angle)

    if is_ac:
        bolt_w = max(6.0, dia_r * (10.0 / 34.0))
        bolt_h = max(9.0, dia_r * (16.0 / 34.0))
        bolt = _get_bolt_path(cx, cy, bolt_w, bolt_h)
        p2.setPen(Qt.PenStyle.NoPen)
        p2.setBrush(QColor(255, 255, 255, 250) if aurora else QColor(panel_style.OK))
        p2.drawPath(bolt)
    else:
        txt = "—" if is_none else f"{lvl_int}"
        f_sz = 10.0 if len(txt) >= 3 else (11.0 if dia_r >= 30.0 else 10.0)
        f = _get_font(f_sz, QFont.Weight.DemiBold, tabular=True)
        p2.setFont(f)
        txt_col = (
            QColor(255, 255, 255, 250)
            if aurora
            else (col if (not is_none and lvl <= 20) else COLOR_TXT_PRIMARY)
        )
        p2.setPen(txt_col)
        text_y_off = -1.2 if is_none else -0.5
        text_rect = QRectF(cx - r, cy - r + text_y_off, 2.0 * r, 2.0 * r)
        p2.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, txt)

    p2.end()
    _BATTERY_PILL_CACHE[key] = pm
    return pm


def draw_battery_pill(
    p: QPainter,
    rect: QRectF,
    percent: Optional[float],
    charging: bool,
    hovered: bool = False,
    active: bool = False,
    on_ac_full: bool = False,
    is_charging: Optional[bool] = None,
) -> QRectF:
    """Sol kanat pil halkası: CPU/RAM ile aynı 34 px halka, merkezde şimşek veya yüzde.

    Renk: şarjda/prizde yeşil, <=%20 ve şarjda değilse kırmızı, aksi halde beyaz.
    Şarjda / prizde merkezde keskin yeşil şimşek; pildeyken tabular yüzde.
    Üzerine gelince / panel açıkken yumuşak kart zemini.
    Tüm kart tek isabet alanıdır; dikdörtgen döndürülür.
    """
    if is_charging is not None:
        charging = is_charging
    aurora = theme.is_aurora()
    is_ac = charging or on_ac_full
    col = battery_color(percent, is_ac)
    lvl = 100.0 if percent is None else max(0.0, min(100.0, float(percent)))
    cx = rect.center().x()
    # 52 px kart yüksekliğinde 34 px halka; 32 px gibi dar bir rect geçilirse sığacak çap kullanılır
    avail_h = rect.height()
    dia = min(SYS_RING_SIZE, avail_h - 2.0)
    scale = dia / 40.0
    stroke = SPLIT_RING_STROKE * scale
    cy = rect.center().y()

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    if hovered:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        c_path = theme.rounded_path(rect, CARD_RADIUS)
        hover_grad = _get_audio_ring_hover_grad(rect)
        p.fillPath(c_path, hover_grad)
        p.setPen(QPen(QColor(255, 255, 255, 58 if aurora else 34), 0.8))
        p.drawPath(c_path)
        p.restore()
    elif active:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 42 if aurora else 30))
        p.drawPath(_rounded_path(rect, CARD_RADIUS))

    dpr = _device_ratio(p)
    pm = _get_battery_ring_pixmap(dia, stroke, lvl, is_ac, col, dpr, is_none=(percent is None), aurora=aurora)
    p.drawPixmap(QPointF(cx - dia / 2.0, cy - dia / 2.0), pm)

    if is_ac and charging:
        bolt_w = max(6.0, dia * (10.0 / 34.0))
        bolt_h = max(9.0, dia * (16.0 / 34.0))
        bolt = _get_bolt_path(cx, cy, bolt_w, bolt_h)
        draw_charging_shimmer(p, QRectF(cx - bolt_w / 2.0, cy - bolt_h / 2.0, bolt_w, bolt_h),
                              path=bolt, is_charging=True)

    p.restore()
    return QRectF(rect)


_QS_ICON_CACHE: LRUCache = LRUCache(32)


def _get_qs_sun_pixmap(lit: bool, dpr: float, size: float = 16.0) -> QPixmap:
    sz = float(size)
    key = ("sun", bool(lit), round(float(dpr), 2), round(sz, 1))
    pm = _QS_ICON_CACHE.get(key)
    if pm is not None:
        return pm
    dev_sz = max(1, int(round(sz * dpr)))
    pm = QPixmap(dev_sz, dev_sz)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)
    p2 = QPainter(pm)
    p2.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    sun_col = QColor(255, 255, 255) if lit else QColor("#C5C8CE")
    p2.translate(sz / 2.0, sz / 2.0)
    p2.scale(sz / 20.0, sz / 20.0)
    p2.translate(-10.0, -10.0)
    pen_sun = QPen(sun_col, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p2.setPen(pen_sun)
    p2.setBrush(sun_col)
    p2.drawEllipse(QRectF(10.0 - 3.2, 10.0 - 3.2, 6.4, 6.4))
    p2.setBrush(Qt.NoBrush)
    p2.drawLine(QPointF(10.0, 2.2), QPointF(10.0, 5.0))
    p2.drawLine(QPointF(10.0, 15.0), QPointF(10.0, 17.8))
    p2.drawLine(QPointF(2.2, 10.0), QPointF(5.0, 10.0))
    p2.drawLine(QPointF(15.0, 10.0), QPointF(17.8, 10.0))
    p2.drawLine(QPointF(4.48, 4.48), QPointF(6.46, 6.46))
    p2.drawLine(QPointF(15.52, 15.52), QPointF(13.54, 13.54))
    p2.drawLine(QPointF(4.48, 15.52), QPointF(6.46, 13.54))
    p2.drawLine(QPointF(15.52, 4.48), QPointF(13.54, 6.46))
    p2.end()
    _QS_ICON_CACHE[key] = pm
    return pm


def _get_qs_speaker_pixmap(lit: bool, muted: bool, lvl: float, dpr: float, size: float = 16.0) -> QPixmap:
    lvl_bucket = 0 if muted or lvl <= 0.0 else (1 if lvl < 40.0 else (2 if lvl < 75.0 else 3))
    sz = float(size)
    key = ("spk", bool(lit), bool(muted), lvl_bucket, round(float(dpr), 2), round(sz, 1))
    pm = _QS_ICON_CACHE.get(key)
    if pm is not None:
        return pm
    dev_sz = max(1, int(round(sz * dpr)))
    pm = QPixmap(dev_sz, dev_sz)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)
    p2 = QPainter(pm)
    p2.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    spk_col = QColor(255, 255, 255) if lit else QColor("#C5C8CE")
    p2.translate(sz / 2.0, sz / 2.0)
    p2.scale(sz / 20.0, sz / 20.0)
    p2.translate(-10.2, -10.0)
    pen_spk = QPen(spk_col, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p2.setPen(pen_spk)
    p2.setBrush(spk_col)
    p2.drawPath(_PATH_CTRL_SPK_BODY)
    if muted:
        p2.setBrush(Qt.NoBrush)
        p2.drawLine(QPointF(3.2, 3.2), QPointF(16.8, 16.8))
    else:
        p2.setBrush(Qt.NoBrush)
        if lvl_bucket >= 1:
            p2.drawPath(_PATH_CTRL_SPK_W1)
        if lvl_bucket >= 2:
            p2.drawPath(_PATH_CTRL_SPK_W2)
        if lvl_bucket >= 3:
            p2.drawPath(_PATH_CTRL_SPK_W3)
    p2.end()
    _QS_ICON_CACHE[key] = pm
    return pm


QS_RING_COLOR: QColor = QColor("#A9C8FF")


def quick_settings_ring_rects(rect: QRectF, with_tray: bool = False,
                              show_bat: bool = False) -> Tuple[QRectF, QRectF, Optional[QRectF], Optional[QRectF]]:
    """r23: brightness | volume rings side by side, then tray chevron (and optional battery).

    Hit rects cover the full 40 px ring vertically, centred on the pill.
    """
    tray_w = 26.0 if with_tray else 0.0
    bat_w = 74.0 if show_bat else 0.0
    content_w = rect.width() - tray_w - bat_w
    slot_w = content_w / 2.0
    cy = rect.center().y()
    h = 2.0 * (theme.ARC_RADIUS + theme.ARC_STROKE)
    r_sun = QRectF(rect.x(), cy - h / 2.0, slot_w, h)
    r_spk = QRectF(rect.x() + slot_w, cy - h / 2.0, slot_w, h)
    r_tray = QRectF(rect.x() + content_w, rect.y(), tray_w, rect.height()) if with_tray else None
    r_bat = QRectF(rect.right() - bat_w, rect.y(), bat_w, rect.height()) if show_bat else None
    return r_sun, r_spk, r_tray, r_bat


def draw_quick_settings_pill(
    p: QPainter,
    rect: QRectF,
    hovered_part: Optional[str] = None,
    active_part: Optional[str] = None,
    vol_level: float = 100.0,
    vol_muted: bool = False,
    bat_percent: Optional[float] = None,
    bat_charging: bool = False,
    bat_present: bool = False,
    bright_level: Optional[float] = None,
    is_charging: Optional[bool] = None,
    with_tray: bool = False,
    tray_open: bool = False,
) -> Tuple[QRectF, ...]:
    """Hızlı ayarlar (r23, Seçenek 1 "Halka ritmi"): parlaklık ve ses soldaki göstergeler gibi
    bölünmüş iz üzerinde tek değerli halka; sağda tepsi oku. Tıklama paneli açar, tekerlek ayarlar
    (serit_v5 'bright'/'vol' anahtarları). Parlaklık bilinmiyorsa (None) değer yayı çizilmez.
    """
    if is_charging is not None:
        bat_charging = is_charging
    show_bat = bool(bat_present) and bat_percent is not None
    r_sun, r_spk, r_tray, r_bat = quick_settings_ring_rects(rect, with_tray, show_bat)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    dpr = _device_ratio(p)
    aurora = theme.is_aurora()
    _ICON_SZ = 20.0 if aurora else 16.0

    # Spec 4.5: Quick settings capsule container (36px height, #FFFFFF0F + 1px #FFFFFF17)
    pill_h = min(36.0, rect.height())
    pill_rect = QRectF(rect.x(), rect.center().y() - pill_h / 2.0, rect.width(), pill_h)
    pill_r = min(pill_h / 2.0, theme.R_DOCK_PILL)
    p.setBrush(QColor(255, 255, 255, 0x0F))
    p.setPen(QPen(QColor(255, 255, 255, 0x17), 1.0))
    p.drawPath(theme.rounded_path(pill_rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, pill_r - 0.5)))

    bright_lit = hovered_part == "bright" or active_part == "bright"
    vol_lit = hovered_part == "vol" or active_part == "vol"
    lit_track = QColor(169, 200, 255, 120)
    bright_frac = None if bright_level is None else max(0.0, min(100.0, float(bright_level))) / 100.0
    vol_frac = 0.0 if vol_muted else max(0.0, min(100.0, float(vol_level))) / 100.0
    acc_col = theme.color("ACCENT_PRIMARY")
    active_fill = QColor(acc_col.red(), acc_col.green(), acc_col.blue(), 0x33)
    hover_fill = theme.color("BG_SURFACE_HOVER")

    for r_slot, frac, lit, kind in ((r_sun, bright_frac, bright_lit, "bright"),
                                     (r_spk, vol_frac, vol_lit, "vol")):
        c = r_slot.center()
        is_act = active_part == kind
        is_hov = hovered_part == kind
        if is_act or is_hov:
            sub_h = min(28.0, pill_h - 6.0)
            sub_w = min(r_slot.width() - 4.0, 44.0)
            sub_r = QRectF(c.x() - sub_w / 2.0, c.y() - sub_h / 2.0, sub_w, sub_h)
            p.setPen(Qt.NoPen)
            p.setBrush(active_fill if is_act else hover_fill)
            p.drawRoundedRect(sub_r, theme.R_CONTROL, theme.R_CONTROL)
        if aurora:
            if kind == "bright":
                pm = _get_qs_sun_pixmap(True, dpr, size=_ICON_SZ)
            else:
                pm = _get_qs_speaker_pixmap(True, vol_muted, float(vol_level), dpr, size=_ICON_SZ)
            p.drawPixmap(QPointF(c.x() - _ICON_SZ / 2.0, c.y() - _ICON_SZ / 2.0 - 3.0), pm)
            x = c.x() - 12.0
            y = c.y() + 11.5
            p.setPen(QPen(QColor(255, 240, 233, 69), 2.1, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(x, y), QPointF(x + 24.0, y))
            if frac is not None and frac > 0.0:
                p.setPen(QPen(QColor(255, 245, 240, 240), 2.1, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(x, y), QPointF(x + 24.0 * frac, y))
        else:
            qs_rad = 15.0 if pill_h <= 36.0 else theme.ARC_RADIUS
            theme.draw_split_track(p, c, lit_track if lit else None, radius=qs_rad)
            col = QColor(QS_RING_COLOR)
            if lit:
                col = col.lighter(112)
            theme.draw_value_arc(p, c, frac, col, radius=qs_rad)
            if kind == "bright":
                pm = _get_qs_sun_pixmap(lit, dpr, size=_ICON_SZ)
            else:
                pm = _get_qs_speaker_pixmap(lit, vol_muted, float(vol_level), dpr, size=_ICON_SZ)
            p.drawPixmap(QPointF(c.x() - _ICON_SZ / 2.0, c.y() - _ICON_SZ / 2.0), pm)

    if with_tray and r_tray is not None:
        is_tray_act = tray_open or active_part == "tray"
        chv_lit = is_tray_act or hovered_part == "tray"
        if chv_lit:
            p.setPen(Qt.NoPen)
            p.setBrush(active_fill if is_tray_act else hover_fill)
            sub_h = min(28.0, pill_h - 6.0)
            p.drawRoundedRect(
                QRectF(r_tray.x() + 1.0, pill_rect.center().y() - sub_h / 2.0,
                       max(12.0, r_tray.width() - 4.0), sub_h),
                theme.R_CONTROL,
                theme.R_CONTROL,
            )
        chv_col = QColor(255, 255, 255, 245) if (aurora or chv_lit) else QColor("#C5C8CE")
        p.setPen(QPen(chv_col, 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(_get_mini_chevron_path(r_tray.center().x(), rect.center().y(), 1.25 if aurora else 1.0))

    if show_bat and r_bat is not None:
        if active_part == "bat" or hovered_part == "bat":
            p.fillRect(r_bat, QColor(255, 255, 255, int(255 * 0.10)))
        div_y = rect.center().y() - 7.0
        p.setPen(QPen(CARD_DIVIDER, 1.0))
        p.drawLine(QPointF(r_bat.x(), div_y), QPointF(r_bat.x(), div_y + 14.0))
        _draw_battery_segment(p, r_bat, float(bat_percent), bool(bat_charging),
                              hovered_part == "bat" or active_part == "bat",
                              is_charging=bool(bat_charging))

    p.restore()
    if show_bat:
        return (r_sun, r_spk, r_bat)
    if with_tray:
        return (r_sun, r_spk, r_tray)
    return (r_sun, r_spk)




def draw_action_button(
    p: QPainter,
    rect: QRectF,
    kind: str,
    hover: bool = False,
    active: bool = False,
    vol_level: float = 100.0,
    vol_muted: bool = False,
) -> None:
    """Draw 30x30 action button: chevron ('tray'), sun ('bright'), or speaker ('vol').

    Radius 8, hover rgba(255,255,255,.10), active rgba(255,255,255,.15).
    Glyph: 18px line icon stroke 1.8-2.2, white 78% (100% on hover/active).
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)

    if active:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, int(255 * 0.15)))
        p.drawRoundedRect(rect, 8.0, 8.0)
    elif hover:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, int(255 * 0.10)))
        p.drawRoundedRect(rect, 8.0, 8.0)

    # Estetik: gizli simgeler oku (tray) boştayken komşu sağ küme simgeleriyle aynı sönüklükte
    # (güncellemeler simgesi .65) ve aynı inceliktedir; üzerine gelince tam beyaz.
    rest_a = 0.65 if kind == "tray" else 0.78
    glyph_col = QColor(255, 255, 255) if (hover or active) else QColor(255, 255, 255, int(255 * rest_a))
    pen = QPen(glyph_col, 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    cx = rect.center().x()
    cy = rect.center().y()

    if kind == "tray":
        # Chevron-up (18px glyph box, optik dikey merkezleme: üst tepe cy - 3.25, taban cy + 2.25)
        p.drawPath(_get_mini_chevron_path(cx, cy))

    elif kind == "bright":
        # Sun: center circle r=3.6, 8 radial rays (18px glyph box)
        p.drawEllipse(QRectF(cx - 3.6, cy - 3.6, 7.2, 7.2))
        for i in range(8):
            ang = i * math.pi / 4.0
            r1 = 5.5
            r2 = 9.0
            p.drawLine(
                QPointF(cx + r1 * math.cos(ang), cy + r1 * math.sin(ang)),
                QPointF(cx + r2 * math.cos(ang), cy + r2 * math.sin(ang)),
            )

    elif kind == "vol":
        # Speaker cone
        p.drawPath(_get_mini_spk_path(cx, cy))

        if vol_muted:
            # Diagonal slash across speaker
            p.drawLine(QPointF(cx - 4.0, cy - 7.0), QPointF(cx + 7.0, cy + 7.0))
        else:
            lvl = max(0.0, min(100.0, float(vol_level)))
            if lvl > 0.0:
                # 1 sound wave
                p.drawPath(_get_mini_wave_path(cx, cy, 1))
            if lvl >= 50.0:
                # 2 sound waves
                p.drawPath(_get_mini_wave_path(cx, cy, 2))

    p.restore()


# ==============================================================================
# 7. TRAY COLUMN
# ==============================================================================

def draw_tray_column(
    p: QPainter,
    rect: QRectF,
    vol_muted: bool = False,
    hovered_btn: Optional[str] = None,
) -> Tuple[QRectF, QRectF]:
    """Renders 32px wide tray column with stacked Speaker (26x22) and Chevron-up (26x22) buttons.

    Returns (r_speaker, r_chevron).
    """
    btn_w = 26.0
    btn_h = 22.0
    gap = 4.0
    total_h = btn_h * 2 + gap

    bx = rect.x() + (rect.width() - btn_w) / 2.0
    by = rect.y() + (rect.height() - total_h) / 2.0

    r_spk = QRectF(bx, by, btn_w, btn_h)
    r_chv = QRectF(bx, by + btn_h + gap, btn_w, btn_h)

    p.save()
    p.setRenderHint(QPainter.Antialiasing)

    # Speaker button hover
    if hovered_btn == "spk":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, int(255 * 0.10)))
        p.drawRoundedRect(r_spk, 7.0, 7.0)

    # Chevron button hover
    if hovered_btn == "chv":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, int(255 * 0.10)))
        p.drawRoundedRect(r_chv, 7.0, 7.0)

    # Draw Speaker icon
    # SVG 24x24: <path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16.5 8.5a5 5 0 0 1 0 7"/>
    p.save()
    scx = r_spk.center().x()
    scy = r_spk.center().y()
    p.translate(scx, scy)
    p.scale(14.0 / 24.0, 14.0 / 24.0)
    p.translate(-12.0, -12.0)

    spk_col = QColor(255, 255, 255) if hovered_btn == "spk" else QColor(255, 255, 255, int(255 * 0.85))
    pen = QPen(spk_col, 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    p.drawPath(_PATH_TRAY_SPK)

    if vol_muted:
        # Slash across speaker
        p.drawLine(QPointF(16.0, 8.0), QPointF(21.0, 16.0))
    else:
        # Sound wave arc
        p.drawPath(_PATH_TRAY_WAVE)
    p.restore()

    # Draw Chevron-up icon
    # SVG 24x24: <path d="M6 15l6-6 6 6"/>
    p.save()
    ccx = r_chv.center().x()
    ccy = r_chv.center().y()
    p.translate(ccx, ccy)
    p.scale(14.0 / 24.0, 14.0 / 24.0)
    p.translate(-12.0, -12.0)

    chv_col = QColor(255, 255, 255) if hovered_btn == "chv" else QColor(255, 255, 255, int(255 * 0.85))
    pen = QPen(chv_col, 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    p.drawPath(_PATH_TRAY_CHV)
    p.restore()

    p.restore()
    return (r_spk, r_chv)


# ==============================================================================
# 8. V29 SMART ACTION CHIP & DOCKFLOW FOCUS PROFILE
# ==============================================================================

ACTION_CHIP_MAX_W: float = 210.0
ACTION_CHIP_H: float = 28.0


_ACTION_CHIP_FONT: Optional[QFont] = None


def _action_chip_font() -> QFont:
    """Return the shared 12px Segoe UI font used by inline action notices."""
    global _ACTION_CHIP_FONT
    if _ACTION_CHIP_FONT is None:
        _ACTION_CHIP_FONT = QFont("Segoe UI")
        _ACTION_CHIP_FONT.setPixelSize(12)
    return _ACTION_CHIP_FONT


def _action_chip_parts(text: str) -> Tuple[str, Optional[str]]:
    """Separate only the shelf notice's exact action suffix from its title."""
    suffix = " · Aç ›"
    if text.endswith(suffix):
        return text[:-len(suffix)], "Aç ›"
    return text, None


def measure_action_chip_width(text: str) -> float:
    """Measure the transparent inline notice, keeping its action visible when present."""
    if not text:
        return 0.0
    f = _action_chip_font()
    fm = _get_fm(f)
    title, action = _action_chip_parts(text)
    # Stable mark/title alignment; keep the full action and its inline gap reserved.
    w = 32.0 + _text_width(fm, title) + 4.0
    if action is not None:
        w += 14.0 + _text_width(fm, action)
    return max(76.0, min(ACTION_CHIP_MAX_W, w))


def draw_action_chip(
    p: QPainter,
    rect: QRectF,
    text: str,
    accent_hex: str = panel_style.ACCENT.name(),
    hover: bool = False,
) -> None:
    """Draw a one-line notice integrated into the dock, without a chip surface."""
    if not text or rect.width() <= 0.0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.setClipRect(rect)
    cy = rect.center().y()
    title, action = _action_chip_parts(text)
    accent = QColor(accent_hex)
    if not accent.isValid():
        accent = QColor(panel_style.ACCENT)

    # A restrained check marks the shelf action; other generic notices keep a
    # small accent mark so their original message remains the primary content.
    if action is not None:
        p.setPen(QPen(QColor("#9AC7B3"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawLine(QPointF(rect.x() + 10.0, cy), QPointF(rect.x() + 14.0, cy + 4.0))
        p.drawLine(QPointF(rect.x() + 14.0, cy + 4.0), QPointF(rect.x() + 21.0, cy - 4.0))
    else:
        mark = QColor(accent)
        mark.setAlpha(210 if hover else 175)
        p.setPen(Qt.NoPen)
        p.setBrush(mark)
        p.drawEllipse(QPointF(rect.x() + 15.5, cy), 1.4, 1.4)

    f = _action_chip_font()
    fm = _get_fm(f)
    p.setFont(f)
    primary_col = QColor("#E3EAF2")
    primary_col.setAlpha(255 if hover else 235)
    p.setPen(primary_col)
    label_x = rect.x() + 32.0
    right = rect.right() - 4.0
    if action is not None:
        action_w = _text_width(fm, action)
        action_x = max(label_x, right - action_w)
        title_right = max(label_x, action_x - 14.0)
        title_r = QRectF(label_x, rect.y(), max(0.0, title_right - label_x), rect.height())
        if title and title_r.width() > 0.0:
            p.drawText(title_r, Qt.AlignVCenter | Qt.AlignLeft, _elided_text(fm, title, title_r.width()))
        action_col = QColor(accent)
        action_col.setAlpha(255 if hover else 235)
        p.setPen(action_col)
        action_r = QRectF(action_x, rect.y(), max(0.0, right - action_x), rect.height())
        if action_r.width() > 0.0:
            p.drawText(action_r, Qt.AlignVCenter | Qt.AlignLeft, _elided_text(fm, action, action_r.width()))
    else:
        title_r = QRectF(label_x, rect.y(), max(0.0, right - label_x), rect.height())
        if title_r.width() > 0.0:
            p.drawText(title_r, Qt.AlignVCenter | Qt.AlignLeft, _elided_text(fm, title, title_r.width()))
    p.restore()


# ==============================================================================
# PILL ÇEKMECE (ICE DRAWER) PROTOTYPE
# ==============================================================================

DRAWER_COLLAPSED_W: float = 30.0
DRAWER_HEIGHT: float = 32.0
DRAWER_TOGGLE_W: float = 24.0
DRAWER_ITEM_GAP: float = 6.0
DRAWER_PAD: float = 4.0


def drawer_expanded_width(items: List[Tuple[str, float]]) -> float:
    """Calculate expanded width for Pill Çekmece including items and collapse toggle."""
    if not items:
        return DRAWER_COLLAPSED_W
    items_w = sum(w for _, w in items) + max(0, len(items) - 1) * DRAWER_ITEM_GAP
    return items_w + DRAWER_TOGGLE_W + (DRAWER_PAD * 2) + DRAWER_ITEM_GAP


def drawer_current_width(items: List[Tuple[str, float]], progress: float = 1.0) -> float:
    """Calculate smoothly interpolated width for Pill Çekmece between collapsed (30px) and expanded."""
    w_collapsed = DRAWER_COLLAPSED_W
    if not items:
        return w_collapsed
    w_expanded = drawer_expanded_width(items)
    p = max(0.0, min(1.0, float(progress)))
    return w_collapsed + (w_expanded - w_collapsed) * p


def draw_drawer_pill(
    p: QPainter,
    rect: QRectF,
    is_expanded: bool,
    hover: bool = False,
) -> None:
    """Draw 'Pill Çekmece' (Ice Drawer) capsule / toggle button.

    Collapsed: 28-32px sleek acrylic capsule with '‹' chevron pointing left.
    Expanded: Subtle toggle button with '›' chevron pointing right to collapse.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)

    bg_alpha = int(255 * (0.16 if hover else 0.08))
    border_alpha = int(255 * (0.30 if hover else 0.16))

    radius = min(rect.height() / 2.0, 10.0)
    p.setPen(QPen(QColor(255, 255, 255, border_alpha), 1.0))
    p.setBrush(QColor(255, 255, 255, bg_alpha))
    p.drawRoundedRect(rect, radius, radius)

    cx = rect.center().x()
    cy = rect.center().y()
    glyph_col = QColor(255, 255, 255) if hover else QColor(255, 255, 255, int(255 * 0.75))
    pen = QPen(glyph_col, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    path = _get_drawer_chevron_path(cx, cy, is_expanded)
    p.drawPath(path)
    p.restore()


def draw_ice_drawer_container(
    p: QPainter,
    rect: QRectF,
    progress: float = 1.0,
    hover_rect: Optional[QRectF] = None,
    hover: bool = False,
    hover_scale: float = 1.10,
    **kwargs: Any,
) -> None:
    """Draw frosted acrylic background container for expanded Pill Çekmece.

    When hovering over an icon (hover_rect provided or hover=True), draws a subtle
    circular specular glow with 10% magnification (scale) effect behind the hovered item.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    alpha_mul = max(0.0, min(1.0, float(progress)))
    pen_alpha = int(28 * alpha_mul)
    brush_alpha = int(14 * alpha_mul)
    p.setPen(QPen(QColor(255, 255, 255, pen_alpha), 1.0))
    p.setBrush(QColor(255, 255, 255, brush_alpha))
    radius = min(rect.height() / 2.0, 12.0)
    p.drawRoundedRect(rect, radius, radius)

    # Resolve hover parameters
    target_hover_rect = hover_rect
    if target_hover_rect is None:
        if "hover_item_rect" in kwargs and kwargs["hover_item_rect"] is not None:
            target_hover_rect = kwargs["hover_item_rect"]
        elif "item_rect" in kwargs and kwargs["item_rect"] is not None:
            target_hover_rect = kwargs["item_rect"]
        elif "hover_pos" in kwargs and kwargs["hover_pos"] is not None:
            pos = kwargs["hover_pos"]
            px = pos.x() if hasattr(pos, "x") else pos[0]
            py = pos.y() if hasattr(pos, "y") else pos[1]
            target_hover_rect = QRectF(px - 14.0, py - 14.0, 28.0, 28.0)
        elif hover or kwargs.get("is_hover", False):
            target_hover_rect = rect

    # Specular glow & %10 büyütme (scale) effect when hovering over an icon
    if target_hover_rect is not None and alpha_mul > 0.01:
        # Clip inside the container rounded pill
        c_path = theme.rounded_path(rect, radius)
        p.setClipPath(c_path)

        p.save()
        cx = target_hover_rect.center().x()
        cy = target_hover_rect.center().y()

        # %10 büyütme (hover scale) around icon center
        scale = float(hover_scale) if hover_scale > 0.0 else 1.10
        p.translate(cx, cy)
        p.scale(scale, scale)
        p.translate(-cx, -cy)

        # Yuvarlak zemin ışıltısı (circular specular glow)
        glow_rad = max(14.0, min(target_hover_rect.width(), target_hover_rect.height()) * 0.70)

        # 1. Soft radial specular glow
        glow_grad = QRadialGradient(cx, cy, glow_rad)
        glow_grad.setColorAt(0.00, QColor(255, 255, 255, int(65 * alpha_mul)))
        glow_grad.setColorAt(0.35, QColor(255, 255, 255, int(38 * alpha_mul)))
        glow_grad.setColorAt(0.70, QColor(255, 255, 255, int(15 * alpha_mul)))
        glow_grad.setColorAt(1.00, QColor(255, 255, 255, 0))

        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(glow_grad))
        p.drawEllipse(QPointF(cx, cy), glow_rad, glow_rad)

        # 2. Top-lit specular sheen for glass/ice depth
        core_rad = glow_rad * 0.55
        core_cy = cy - glow_rad * 0.15
        core_grad = QRadialGradient(cx, core_cy, core_rad)
        core_grad.setColorAt(0.00, QColor(255, 255, 255, int(45 * alpha_mul)))
        core_grad.setColorAt(0.60, QColor(255, 255, 255, int(18 * alpha_mul)))
        core_grad.setColorAt(1.00, QColor(255, 255, 255, 0))

        p.setBrush(QBrush(core_grad))
        p.drawEllipse(QPointF(cx, core_cy), core_rad, core_rad)

        p.restore()

    p.restore()


def draw_demo_drawer_item(p: QPainter, rect: QRectF, key: str, hover: bool = False) -> None:
    """Draw representative / fallback status indicator for drawer item."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if hover:
        # 10% scale up effect
        cx = rect.center().x()
        cy = rect.center().y()
        p.translate(cx, cy)
        p.scale(1.10, 1.10)
        p.translate(-cx, -cy)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 25))
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6.0, 6.0)

    f = _get_font(10.0, QFont.Weight.Medium)
    p.setFont(f)
    p.setPen(QColor(255, 255, 255, 230 if hover else 180))
    label = "⇅" if key == "net" else "●"
    p.drawText(rect, Qt.AlignCenter, label)
    p.restore()
