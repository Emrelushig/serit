"""Shared language and drawing primitives for compact provider panels."""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen

import panel_style as ps


WIDTH = 436
PAD = 18.0
GAP = 12.0
HEADER_H = 40.0
FOOTER_H = 42.0
METRIC_H = 76.0

COLOR_BG = QColor(ps.PANEL_BG)
COLOR_SURFACE = QColor(ps.TILE_BG)
COLOR_SURFACE_EDGE = QColor("#383A40")  # Grafit (24 Kas 2026)
COLOR_TEXT = QColor("#EDEEF0")
COLOR_MUTED = QColor("#ABADB1")
COLOR_EDGE = QColor("#34363C")
COLOR_TRACK = QColor("#3A3C42")
COLOR_TRACE = QColor("#6E7178")
COLOR_BUTTON = QColor("#2C2E33")
COLOR_BUTTON_HOVER = QColor("#3B3D42")
COLOR_WARNING_BG = QColor("#342C29")
COLOR_WARNING = QColor("#E8C5AD")


def _font(size: int, *, bold: bool = False, tabular: bool = False) -> QFont:
    weight = QFont.Weight.Bold if bold else QFont.Weight.Normal
    return ps.font(float(size), weight, tabular=tabular)


def _rounded(p: QPainter, rect: QRectF, color: QColor, radius: float,
             edge: Optional[QColor] = None) -> None:
    p.setBrush(color)
    p.setPen(QPen(edge, 0.8) if edge is not None else Qt.PenStyle.NoPen)
    p.drawRoundedRect(rect, radius, radius)


def draw_header(
    p: QPainter,
    rect: QRectF,
    title: str,
    icon=None,
    close_hover: bool = False,
) -> dict:
    """Draw the shared title row and return its close-button hit rectangle."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    cy = rect.center().y()
    icon_rect = QRectF(rect.left(), cy - 13.0, 26.0, 26.0)
    if callable(icon):
        icon(p, icon_rect)
    elif icon is not None and hasattr(icon, "isNull") and not icon.isNull():
        p.drawImage(icon_rect, icon)

    close_sz = min(ps.CLOSE_SZ, rect.height())
    close_rect = QRectF(rect.right() - close_sz, cy - close_sz / 2.0, close_sz, close_sz)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ps.BUTTON_HOVER if close_hover else QColor(255, 255, 255, 10))
    p.drawPath(ps.rounded(close_rect, ps.R_CLOSE))

    p.setFont(_font(14))
    p.setPen(QColor(0, 0, 0, 0))
    p.drawText(close_rect, Qt.AlignmentFlag.AlignCenter, "×")

    cross_col = COLOR_TEXT if close_hover else ps.TEXT_CLOSE
    pen_x = QPen(cross_col, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen_x)
    p.setBrush(Qt.BrushStyle.NoBrush)
    cx_close, cy_close = close_rect.center().x(), close_rect.center().y()
    d = 3.8
    p.drawLine(QPointF(cx_close - d, cy_close - d), QPointF(cx_close + d, cy_close + d))
    p.drawLine(QPointF(cx_close + d, cy_close - d), QPointF(cx_close - d, cy_close + d))

    title_rect = QRectF(icon_rect.right() + 11.0, rect.top(),
                        max(0.0, close_rect.left() - icon_rect.right() - 18.0), rect.height())
    f_title = _font(19, bold=True)
    p.setFont(f_title)
    p.setPen(COLOR_TEXT)
    clipped_title = QFontMetricsF(f_title).elidedText(
        str(title), Qt.TextElideMode.ElideRight, max(10.0, title_rect.width())
    )
    p.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clipped_title)

    p.setPen(QPen(COLOR_EDGE, 1.0))
    p.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom()))
    p.restore()
    return {"close": close_rect}


def draw_surface(p: QPainter, rect: QRectF, edge: Optional[QColor] = None) -> QRectF:
    """Draw one quiet shared content surface and return its 12px-inset area."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _rounded(p, rect, COLOR_SURFACE, 10.0, edge if edge is not None else COLOR_SURFACE_EDGE)
    p.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
    p.drawLine(
        QPointF(rect.left() + 10.0, rect.top() + 0.8),
        QPointF(rect.right() - 10.0, rect.top() + 0.8),
    )
    p.restore()
    return rect.adjusted(12.0, 12.0, -12.0, -12.0)


def draw_section_title(p: QPainter, rect: QRectF, text: str) -> None:
    p.save()
    p.setFont(_font(15, bold=True))
    p.setPen(COLOR_TEXT)
    p.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
    p.restore()


def draw_metric(
    p: QPainter,
    rect: QRectF,
    label: str,
    remaining: float | None,
    reset_text: str,
    accent: QColor,
    *,
    disabled: bool = False,
    unknown_text: str = "Veri alınamadı",
) -> None:
    """Draw one quota metric. Values and bars always represent percent remaining."""
    p.save()
    p.setClipRect(rect, Qt.ClipOperation.IntersectClip)
    if disabled:
        p.setOpacity(p.opacity() * 0.48)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    label_font = _font(12)
    p.setFont(label_font)
    p.setPen(COLOR_MUTED)
    label_text = QFontMetricsF(label_font).elidedText(
        str(label), Qt.TextElideMode.ElideRight, rect.width())
    p.drawText(QRectF(rect.left(), rect.top(), rect.width(), 17.0),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label_text)

    remaining_value: float | None
    try:
        candidate = float(remaining) if remaining is not None else math.nan
    except (TypeError, ValueError, OverflowError):
        candidate = math.nan
    remaining_value = candidate if math.isfinite(candidate) else None

    if remaining_value is None:
        value_text = "—"
        fill = None
    else:
        value = max(0.0, min(100.0, remaining_value))
        value_text = f"%{int(round(value))}"
        fill = value
    value_font = _font(23, bold=True, tabular=True)
    p.setFont(value_font)
    p.setPen(COLOR_TEXT)
    value_text = QFontMetricsF(value_font).elidedText(
        value_text, Qt.TextElideMode.ElideRight, rect.width())
    p.drawText(QRectF(rect.left(), rect.top() + 17.0, rect.width(), 30.0),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, value_text)

    bar_rect = QRectF(rect.left(), rect.top() + 50.0, rect.width(), 5.0)
    _rounded(p, bar_rect, COLOR_TRACK, 2.5)
    if fill is not None and fill > 0.0:
        fill_rect = QRectF(bar_rect.left(), bar_rect.top(), bar_rect.width() * fill / 100.0, 5.0)
        _rounded(p, fill_rect, COLOR_TRACE if disabled else accent, 2.5)

    footer_text = str(unknown_text if remaining_value is None else reset_text)
    footer_font = _font(11)
    p.setFont(footer_font)
    p.setPen(COLOR_MUTED)
    footer_text = QFontMetricsF(footer_font).elidedText(
        footer_text, Qt.TextElideMode.ElideRight, rect.width())
    p.drawText(QRectF(rect.left(), rect.top() + 57.0, rect.width(), 18.0),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, footer_text)
    p.restore()


def draw_status(p: QPainter, rect: QRectF, text: str, warning: bool = False) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    bg = COLOR_WARNING_BG if warning else QColor(255, 255, 255, 12)
    fg = COLOR_WARNING if warning else COLOR_MUTED
    _rounded(p, rect, bg, 6.0)
    marker = QColor("#e4b89a") if warning else COLOR_MUTED
    _rounded(p, QRectF(rect.left() + 11.0, rect.center().y() - 4.5, 3.0, 9.0), marker, 1.5)
    text_rect = rect.adjusted(22.0, 0.0, -10.0, 0.0)
    font = _font(11)
    p.setFont(font)
    p.setPen(fg)
    clipped = QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, text_rect.width())
    p.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clipped)
    p.restore()


def draw_footer(
    p: QPainter,
    rect: QRectF,
    note: str,
    button_hover: bool = False,
    *,
    button_spinning: bool = False,
    spin_angle: float = 0.0,
) -> QRectF:
    """Draw source/fetch note and a compact refresh button; return its hit rectangle."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(COLOR_EDGE, 1.0))
    p.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.top()))

    button_w = 82.0
    button_h = min(28.0, max(24.0, rect.height() - 6.0))
    button = QRectF(rect.right() - button_w, rect.center().y() - button_h / 2.0, button_w, button_h)
    btn_bg = ps.BUTTON_HOVER if button_hover else ps.BUTTON_BG
    btn_edge = QColor(255, 255, 255, 38) if button_hover else ps.BUTTON_BORDER
    _rounded(p, button.adjusted(0.5, 0.5, -0.5, -0.5), btn_bg, ps.R_BUTTON, btn_edge)

    # Control Center ↻ vector icon
    p.save()
    icon_cx = button.left() + 15.0
    icon_cy = button.center().y()
    p.translate(icon_cx, icon_cy)
    if button_spinning:
        p.rotate(spin_angle)
    pen_spin = QPen(
        COLOR_TEXT if button_hover else ps.TEXT_BTN,
        1.3,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
    )
    p.setPen(pen_spin)
    p.setBrush(Qt.BrushStyle.NoBrush)
    arc_r = 3.8
    p.drawArc(QRectF(-arc_r, -arc_r, arc_r * 2.0, arc_r * 2.0), 45 * 16, 270 * 16)
    p.drawLine(QPointF(arc_r - 1.4, -0.8), QPointF(arc_r + 0.3, 1.0))
    p.drawLine(QPointF(arc_r + 0.3, 1.0), QPointF(arc_r + 2.0, -0.8))
    p.restore()

    text_rect = QRectF(button.left() + 25.0, button.top(), max(0.0, button.width() - 31.0), button.height())
    p.setFont(_font(11, bold=True))
    p.setPen(COLOR_TEXT if button_hover else ps.TEXT_BTN)
    p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Yenile")

    note_rect = QRectF(rect.left(), rect.top() + 4.0,
                       max(0.0, button.left() - rect.left() - 12.0), rect.height() - 5.0)
    lines = [line for line in str(note or "").splitlines() if line]
    if not lines:
        lines = ["Kaynak: —"]
    p.setFont(_font(10))
    p.setPen(COLOR_MUTED)
    if len(lines) > 1:
        line_h = note_rect.height() / 2.0
        for index, line in enumerate(lines[:2]):
            line_rect = QRectF(note_rect.left(), note_rect.top() + index * line_h,
                               note_rect.width(), line_h)
            clipped = QFontMetricsF(p.font()).elidedText(line, Qt.TextElideMode.ElideRight, line_rect.width())
            p.drawText(line_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clipped)
    else:
        clipped = QFontMetricsF(p.font()).elidedText(lines[0], Qt.TextElideMode.ElideRight, note_rect.width())
        p.drawText(note_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clipped)
    p.restore()
    return button
