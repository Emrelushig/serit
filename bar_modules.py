"""Şerit 2.0 alt şerit bileşenleri ve Akıllı Ada ↔ Tam Genişlik Dönüşüm motoru.

`serit_v5.pyw`'yi şişirmeden bar üzerindeki yeni mimari bileşenleri sağlar:
- Sanal Masaüstü Şeridi (`1 · 2 · 3`)
- Canlı Mikrofon Mute Göstergesi (`ui_icons.draw_mic`)
- Tek Tık Kontrol Merkezi Düğmesi
- Akıllı Ada ↔ Tam Genişlik Dönüşümü (`SmartMorphController`)
- Tam genişlik 2x DPR şerit önizleme çizicisi (`render_bar_preview_2x`)
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen

_dir = str(Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import panel_style as ps  # noqa: E402
import ui_icons  # noqa: E402

# Mimari bar renkleri (Lumabar Disiplini)
BAR_BG = QColor(0x13, 0x15, 0x19)
BAR_ELEVATED = QColor(0x1B, 0x1F, 0x26)
BAR_HOVER = QColor(255, 255, 255, 16)
HAIRLINE = QColor(255, 255, 255, 22)
TXT_PRIMARY = QColor(0xF2, 0xF4, 0xF8)
TXT_SECONDARY = QColor(0x98, 0xA2, 0xB3)
TXT_MUTED = QColor(0x8A, 0x94, 0xA6)
ACCENT = QColor(ps.ACCENT)

WS_SLOT_W = 24.0
WS_GAP = 2.0
WS_H = 26.0
WS_PAD_X = 4.0
WS_MAX = 6

MIC_ITEM_W = 28.0
CC_ITEM_W = 28.0


def workspace_strip_width(count: int) -> float:
    """Sanal masaüstü sayısı < 2 ise bar üzerinde yer kaplamaz (0.0)."""
    n = int(count or 0)
    if n < 2:
        return 0.0
    shown = min(n, WS_MAX)
    return WS_PAD_X * 2.0 + shown * WS_SLOT_W + (shown - 1) * WS_GAP


def workspace_index_at(rect: QRectF, count: int, pos: QPointF) -> int:
    """Verilen koordinatın denk geldiği 0-tabanlı sanal masaüstü indeksini (-1 = yok) döner."""
    n = min(max(0, int(count or 0)), WS_MAX)
    if n < 2 or not rect.contains(pos):
        return -1
    y0 = rect.center().y() - WS_H / 2.0
    x = rect.left() + WS_PAD_X
    for idx in range(n):
        sr = QRectF(x, y0, WS_SLOT_W, WS_H)
        if sr.contains(pos):
            return idx
        x += WS_SLOT_W + WS_GAP
    return -1


def draw_workspace_strip(
    p: QPainter,
    rect: QRectF,
    count: int,
    current: int,
    hover_idx: int = -1,
) -> List[QRectF]:
    """Lumabar mimari sanal masaüstü göstergesi (`1  2  3`)."""
    n = min(max(0, int(count or 0)), WS_MAX)
    if n < 2:
        return []

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    slots: List[QRectF] = []
    y0 = rect.center().y() - WS_H / 2.0
    x = rect.left() + WS_PAD_X
    f_active = ps.font(11.5, QFont.Weight.DemiBold, tabular=True)
    f_idle = ps.font(11.5, QFont.Weight.Medium, tabular=True)

    for idx in range(n):
        sr = QRectF(x, y0, WS_SLOT_W, WS_H)
        slots.append(sr)
        is_cur = idx == int(current)
        is_hov = idx == int(hover_idx)

        if is_cur:
            p.setPen(QPen(HAIRLINE, 0.9))
            p.setBrush(BAR_ELEVATED)
            p.drawPath(ps.rounded(sr, 6.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ACCENT)
            p.drawRoundedRect(QRectF(sr.left() + 5.0, sr.bottom() - 2.0, sr.width() - 10.0, 2.0), 1.0, 1.0)
            p.setFont(f_active)
            p.setPen(TXT_PRIMARY)
        else:
            if is_hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(BAR_HOVER)
                p.drawPath(ps.rounded(sr, 6.0))
            p.setFont(f_idle)
            p.setPen(TXT_PRIMARY if is_hov else TXT_MUTED)

        p.drawText(sr, Qt.AlignmentFlag.AlignCenter, str(idx + 1))
        x += WS_SLOT_W + WS_GAP

    p.restore()
    return slots


def draw_mic_indicator(p: QPainter, rect: QRectF, muted: bool, hover: bool = False) -> None:
    """Bar üzerindeki canlı mikrofon susturma göstergesi."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    box = QRectF(rect.center().x() - 13.0, rect.center().y() - 13.0, 26.0, 26.0)
    if hover or muted:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 69, 58, 28 if muted else 16) if (muted and hover) else (QColor(255, 69, 58, 18) if muted else BAR_HOVER))
        p.drawPath(ps.rounded(box, 7.0))

    col = TXT_PRIMARY if hover else (TXT_SECONDARY if not muted else QColor(0xC8, 0xD0, 0xDC))
    ui_icons.draw_mic(p, rect.center(), 7.2, muted=bool(muted), color=col, danger_color=ps.DANGER)
    p.restore()


class SmartMorphController:
    """Akıllı Ada (pill) ↔ Tam Genişlik (band) otomatik geçiş durum makinesi."""

    def __init__(self, enabled: bool = False, base_style: str = "band") -> None:
        self.enabled: bool = bool(enabled)
        self.base_style: str = "pill" if base_style == "pill" else "band"
        self._morphed_to_band: bool = False

    def configure(self, enabled: bool, base_style: str) -> None:
        self.enabled = bool(enabled)
        self.base_style = "pill" if base_style == "pill" else "band"
        if not self.enabled or self.base_style == "band":
            self._morphed_to_band = False

    def evaluate(self, has_maximized_window: bool) -> str:
        """Etkin görsel stili ('band' | 'pill') döner; kalıcı kullanıcı ayarını değiştirmez."""
        if not self.enabled or self.base_style == "band":
            self._morphed_to_band = False
            return self.base_style
        self._morphed_to_band = bool(has_maximized_window)
        return "band" if self._morphed_to_band else "pill"

    @property
    def is_morphed(self) -> bool:
        return self._morphed_to_band


def any_maximized_window(windows: Optional[List[Dict[str, Any]]], own_hwnd: int = 0) -> bool:
    """Verilen pencere listesinde Şerit dışı büyütülmüş (maximized) pencere var mı?"""
    for w in (windows or []):
        if not isinstance(w, dict):
            continue
        hwnd = int(w.get("hwnd") or 0)
        if own_hwnd and hwnd == int(own_hwnd):
            continue
        if w.get("minimized"):
            continue
        if bool(w.get("zoomed") or w.get("maximized")):
            return True
    return False


def _draw_tool_glyph(p: QPainter, kind: str, c: QPointF, col: QColor) -> None:
    p.save()
    p.setPen(QPen(col, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "shelf":
        p.drawRoundedRect(QRectF(c.x() - 6.5, c.y() - 4.5, 13.0, 9.0), 1.8, 1.8)
        p.drawLine(QPointF(c.x() - 6.5, c.y() - 1.5), QPointF(c.x() + 6.5, c.y() - 1.5))
    elif kind == "clipboard":
        p.drawRoundedRect(QRectF(c.x() - 4.8, c.y() - 5.8, 9.6, 11.6), 1.8, 1.8)
        p.drawLine(QPointF(c.x() - 2.2, c.y() - 1.4), QPointF(c.x() + 2.2, c.y() - 1.4))
        p.drawLine(QPointF(c.x() - 2.2, c.y() + 1.8), QPointF(c.x() + 1.4, c.y() + 1.8))
    elif kind == "search":
        p.drawEllipse(QPointF(c.x() - 1.6, c.y() - 1.6), 4.6, 4.6)
        p.drawLine(QPointF(c.x() + 1.9, c.y() + 1.9), QPointF(c.x() + 5.6, c.y() + 5.6))
    p.restore()


def render_bar_preview_2x(width: int = 1280, height: int = 46) -> QImage:
    """Şerit 2.0 tam genişlik mimari alt şerit 2x DPR önizlemesi üretir."""
    dpr = 2.0
    img = QImage(int(width * dpr), int(height * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    # Düz mat koyu tam genişlik gövde + üst 1px saç teli
    p.fillRect(QRectF(0.0, 0.0, float(width), float(height)), BAR_BG)
    p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
    p.drawLine(QPointF(0.0, 0.5), QPointF(float(width), 0.5))

    def _vsep(x_pos: float) -> None:
        p.setPen(QPen(HAIRLINE, 1.0))
        p.drawLine(QPointF(x_pos, 12.0), QPointF(x_pos, float(height) - 12.0))

    # --- SOL BÖLGE: Sanal Masaüstleri + Raf / Pano / Ara ---
    ws_w = workspace_strip_width(3)
    draw_workspace_strip(p, QRectF(10.0, 0.0, ws_w, float(height)), count=3, current=0)
    tx = 10.0 + ws_w + 8.0
    _vsep(tx)
    tx += 12.0
    for kind in ("shelf", "clipboard", "search"):
        _draw_tool_glyph(p, kind, QPointF(tx + 12.0, height / 2.0), TXT_SECONDARY)
        tx += 30.0

    # --- ORTA BÖLGE: Minimal Uygulama İkonları ---
    apps = [
        (">_", True, False),
        ("F", True, False),
        ("S", True, False),
        ("C", True, False),
        ("VS", True, True),
        ("N", False, False),
    ]
    slot = 34.0
    gap = 8.0
    total_aw = len(apps) * slot + (len(apps) - 1) * gap
    ax = (width - total_aw) / 2.0
    for idx, (lbl, running, active) in enumerate(apps):
        ar = QRectF(ax + idx * (slot + gap), (height - 30.0) / 2.0, slot, 30.0)
        p.setPen(QPen(QColor(255, 255, 255, 34 if active else 18), 1.0))
        p.setBrush(BAR_ELEVATED if active else QColor(0x18, 0x1B, 0x22))
        p.drawPath(ps.rounded(ar, 7.0))
        p.setFont(ps.font(10.5, QFont.Weight.DemiBold, tabular=True))
        p.setPen(ACCENT if active else TXT_PRIMARY)
        p.drawText(ar, Qt.AlignmentFlag.AlignCenter, lbl)
        if active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ACCENT)
            p.drawRoundedRect(QRectF(ar.center().x() - 8.0, float(height) - 3.5, 16.0, 2.0), 1.0, 1.0)
        elif running:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(TXT_MUTED)
            p.drawRoundedRect(QRectF(ar.center().x() - 3.0, float(height) - 3.5, 6.0, 1.5), 0.7, 0.7)

    # --- SAĞ BÖLGE: Saat + Sistem Kümesi + Mic + CC + Medya ---
    rx = float(width) - 14.0
    # Saat / Tarih
    clock_r = QRectF(rx - 46.0, 4.0, 46.0, float(height) - 8.0)
    p.setFont(ps.font(12.0, QFont.Weight.DemiBold, tabular=True))
    p.setPen(TXT_PRIMARY)
    p.drawText(QRectF(clock_r.left(), 6.0, clock_r.width(), 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "16:40")
    p.setFont(ps.font(10.0, tabular=True))
    p.setPen(TXT_MUTED)
    p.drawText(QRectF(clock_r.left(), 22.0, clock_r.width(), 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "21 Kas")
    rx = clock_r.left() - 12.0
    _vsep(rx)

    # Pil + %84
    rx -= 62.0
    ui_icons.draw_battery(p, QRectF(rx, height / 2.0 - 5.0, 18.0, 10.0), 0.84, TXT_MUTED, ps.OK)
    p.setFont(ps.font(11.0, QFont.Weight.Medium, tabular=True))
    p.setPen(ps.OK)
    p.drawText(QRectF(rx + 24.0, 0.0, 32.0, float(height)), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "84%")

    # Ses + Wi-Fi + Mic (dengeli yatay aralıklarla)
    rx -= 22.0
    ui_icons.draw_speaker(p, QPointF(rx, height / 2.0), 7.0, 64, False, TXT_SECONDARY)
    rx -= 26.0
    ui_icons.draw_wifi(p, QPointF(rx, height / 2.0), 7.2, TXT_SECONDARY)
    rx -= 30.0
    mic_rect = QRectF(rx - MIC_ITEM_W / 2.0, 0.0, MIC_ITEM_W, float(height))
    draw_mic_indicator(p, mic_rect, muted=True, hover=False)

    rx = mic_rect.left() - 10.0
    _vsep(rx)

    # Kompakt Medya Ticker
    media_w = 132.0
    mx = rx - media_w - 10.0
    cover = QRectF(mx, (height - 26.0) / 2.0, 26.0, 26.0)
    p.setPen(QPen(HAIRLINE, 0.9))
    p.setBrush(BAR_ELEVATED)
    p.drawPath(ps.rounded(cover, 5.0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ACCENT)
    p.drawEllipse(cover.center(), 4.5, 4.5)

    p.setFont(ps.font(11.0, QFont.Weight.DemiBold))
    p.setPen(TXT_PRIMARY)
    p.drawText(QRectF(cover.right() + 8.0, 8.0, 86.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Midnight City")
    p.setFont(ps.font(9.5))
    p.setPen(TXT_MUTED)
    p.drawText(QRectF(cover.right() + 8.0, 22.0, 86.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "M83 · Spotify")

    # 5-bar ince monokrom ses dalgası
    for i, bh in enumerate((6.0, 11.0, 14.0, 9.0, 5.0)):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(TXT_SECONDARY)
        p.drawRoundedRect(QRectF(mx - 24.0 + i * 3.8, height / 2.0 + 7.0 - bh, 2.2, bh), 1.0, 1.0)

    p.end()
    return img
