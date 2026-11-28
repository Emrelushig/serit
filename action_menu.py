"""action_menu.py - Modern obsidian acrylic action menu widget for Şerit dock.

How the dock will use it:
-------------------------
On right-click of a tray icon (band icon or a row of the Bildirim Alanı panel):
    menu = ActionMenu()
    menu.set_header(
        title=clean_tray_name(item),
        subtitle=res['label'] if res['ok'] else res['reason'],
        icon=extracted_pixmap,
    )
    menu.set_actions([
        {'id': 'open', 'text': 'Aç', 'icon': 'open'},
        {
            'id': 'end',
            'text': 'Görevi sonlandır',
            'icon': 'stop',
            'danger': True,
            'confirm': True,
            'enabled': res['ok'],
            'hint': res['reason'] or '',
        },
    ])
    menu.action_chosen.connect(lambda act_id: on_action(item, act_id))
    menu.show_at(anchor_rect)

Features:
- Frameless, translucent obsidian acrylic glass (COLOR_BG) with specular sheen.
- 160-180 ms OutCubic slide-fade animation.
- Arm-to-confirm mechanism with 3-second auto-timeout and mouse-leave reset.
- Crisp vector line glyphs (SUPPORTED_GLYPHS) with no emoji or low-res art.
- Full keyboard navigation (Up, Down, Enter/Space, Esc).
- High-DPI support with offscreen rendering at arbitrary DPR.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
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
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QWidget

# Safe imports for Serit environment
try:
    from sources import log_err
except ImportError:
    def log_err(source: str, exc: Exception) -> None:
        pass

try:
    import winapi
except ImportError:
    winapi = None

try:
    import theme
except ImportError:
    theme = None

import panel_style as ps


# ---------------------------------------------------------------------------
# Visual Tokens (tek kaynak: theme & panel_style)
# ---------------------------------------------------------------------------

WIDTH_COMPACT: int = 200
WIDTH_STANDARD: int = 240
WIDTH_WIDE: int = 280
WIDTH: int = WIDTH_STANDARD
CORNER_RADIUS: float = float(ps.R_PANEL)
HOVER_TWEEN_MS: int = 150
SUBMENU_OPEN_DELAY_MS: int = 150


def _theme_color(token_name: str, fallback: QColor) -> QColor:
    if theme is not None and hasattr(theme, "color"):
        try:
            return QColor(theme.color(token_name))
        except Exception:
            pass
    return QColor(fallback)


def _tr_lower(text: str) -> str:
    """Turkish-aware lowercase normalization for mnemonic matching."""
    return str(text or "").replace("İ", "i").replace("I", "ı").lower()


COLOR_BG: QColor = _theme_color("BG_PANEL", QColor(0x16, 0x18, 0x1E, 0xE8))
COLOR_BORDER: QColor = _theme_color("BORDER_HAIRLINE", QColor(255, 255, 255, 26))
COLOR_HAIRLINE: QColor = _theme_color("DIVIDER", QColor(255, 255, 255, 36))
COLOR_ACCENT: QColor = _theme_color("ACCENT_PRIMARY", QColor(ps.ACCENT))
COLOR_TEXT_PRIMARY: QColor = _theme_color("TEXT_PRIMARY", QColor("#F5F7FA"))
COLOR_TEXT_SECONDARY: QColor = _theme_color("TEXT_SECONDARY", QColor(0xE6, 0xEA, 0xF2, 0xBA))
COLOR_TEXT_MUTED: QColor = _theme_color("TEXT_MUTED", QColor(0x9C, 0xA3, 0xB4, 0x8C))
COLOR_TEXT_DISABLED: QColor = QColor(255, 255, 255, 75)

COLOR_ROW_HOVER: QColor = QColor(255, 255, 255, 20)
COLOR_ROW_HOVER_BORDER: QColor = QColor(255, 255, 255, 32)
COLOR_DANGER: QColor = _theme_color("STATUS_DANGER", QColor(ps.DANGER))
COLOR_DANGER_HOVER: QColor = QColor(COLOR_DANGER.red(), COLOR_DANGER.green(), COLOR_DANGER.blue(), 24)
COLOR_DANGER_ARMED_BG: QColor = QColor(COLOR_DANGER.red(), COLOR_DANGER.green(), COLOR_DANGER.blue(), 42)
COLOR_DANGER_ARMED_BORDER: QColor = QColor(COLOR_DANGER.red(), COLOR_DANGER.green(), COLOR_DANGER.blue(), 120)

SUPPORTED_GLYPHS: Tuple[str, ...] = (
    "open",
    "stop",
    "settings",
    "shelf",
    "refresh",
    "calendar",
    "pin",
    "unpin",
    "trash",
    "clock",
    "copy",
    "chart",
    "close",
    "check",
    "moon",
    "arrow_right",
    "play",
    "pause",
    "scissors",
    "snip",
    "folder",
    "image",
    "clipboard",
    "bolt",
    "bell",
    "layout",
    "wifi",
    "download",
    "sparkle",
)


def make_font(
    size_px: float,
    weight: QFont.Weight = QFont.Weight.Normal,
) -> QFont:
    """Create a high-DPI Segoe UI Variable font instance via panel_style.font."""
    return ps.font(float(size_px), weight)


def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    """Construct a rounded rectangle QPainterPath."""
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def draw_line_glyph(
    p: QPainter,
    glyph: str,
    rect: QRectF,
    color: QColor,
    pen_width: float = 1.35,
) -> None:
    """Draw a minimalist crisp vector glyph."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color, pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    cx = rect.center().x()
    cy = rect.center().y()

    if glyph == "open":
        # Box with top-right open + outgoing arrow
        bx = cx - 5.5
        by = cy - 2.5
        bw = 8.0
        bh = 8.0
        box_path = QPainterPath()
        box_path.moveTo(bx + 4.0, by)
        box_path.lineTo(bx, by)
        box_path.lineTo(bx, by + bh)
        box_path.lineTo(bx + bw, by + bh)
        box_path.lineTo(bx + bw, by + 4.0)
        p.drawPath(box_path)

        # Arrow shaft and head
        ax1 = cx - 1.0
        ay1 = cy + 1.0
        ax2 = cx + 5.5
        ay2 = cy - 5.5
        p.drawLine(QPointF(ax1, ay1), QPointF(ax2, ay2))
        p.drawLine(QPointF(ax2 - 3.5, ay2), QPointF(ax2, ay2))
        p.drawLine(QPointF(ax2, ay2 + 3.5), QPointF(ax2, ay2))

    elif glyph == "stop":
        # Octagonal or rounded square stop symbol
        size = 11.0
        sq_rect = QRectF(cx - size / 2.0, cy - size / 2.0, size, size)
        sq_path = QPainterPath()
        sq_path.addRoundedRect(sq_rect, 2.5, 2.5)
        p.drawPath(sq_path)
        # Inner 'x' or cross
        offset = 2.4
        p.drawLine(QPointF(cx - offset, cy - offset), QPointF(cx + offset, cy + offset))
        p.drawLine(QPointF(cx - offset, cy + offset), QPointF(cx + offset, cy - offset))

    elif glyph == "settings":
        # Two clean horizontal slider lines with adjustment pips
        y1 = cy - 3.0
        y2 = cy + 3.0
        p.drawLine(QPointF(cx - 6.0, y1), QPointF(cx + 6.0, y1))
        p.drawLine(QPointF(cx - 6.0, y2), QPointF(cx + 6.0, y2))
        # Pip 1
        p.drawLine(QPointF(cx - 2.0, y1 - 2.0), QPointF(cx - 2.0, y1 + 2.0))
        # Pip 2
        p.drawLine(QPointF(cx + 2.0, y2 - 2.0), QPointF(cx + 2.0, y2 + 2.0))

    elif glyph == "shelf":
        # Vector open file tray / shelf
        bx = cx - 5.5
        by = cy - 4.5
        bw = 11.0
        bh = 9.0
        tray_path = QPainterPath()
        tray_path.moveTo(bx, by + 2.0)
        tray_path.lineTo(bx, by + bh)
        tray_path.lineTo(bx + bw, by + bh)
        tray_path.lineTo(bx + bw, by + 2.0)
        p.drawPath(tray_path)
        p.drawLine(QPointF(bx + 2.5, by + 4.5), QPointF(bx + bw - 2.5, by + 4.5))

    elif glyph == "refresh":
        # Circular refresh arc with arrow
        arc_rect = QRectF(cx - 5.0, cy - 5.0, 10.0, 10.0)
        p.drawArc(arc_rect, int(45 * 16), int(270 * 16))
        p.drawLine(QPointF(cx + 2.0, cy - 5.5), QPointF(cx + 5.0, cy - 3.5))
        p.drawLine(QPointF(cx + 5.0, cy - 3.5), QPointF(cx + 2.0, cy - 1.5))

    elif glyph == "calendar":
        # Minimalist calendar box with two rings on top and horizontal divider
        bx = cx - 5.5
        by = cy - 3.5
        bw = 11.0
        bh = 9.5
        cal_path = QPainterPath()
        cal_path.addRoundedRect(QRectF(bx, by, bw, bh), 2.0, 2.0)
        p.drawPath(cal_path)
        # Rings
        p.drawLine(QPointF(cx - 2.8, cy - 5.2), QPointF(cx - 2.8, cy - 2.2))
        p.drawLine(QPointF(cx + 2.8, cy - 5.2), QPointF(cx + 2.8, cy - 2.2))
        # Divider line
        p.drawLine(QPointF(bx, cy - 0.5), QPointF(bx + bw, cy - 0.5))

    elif glyph == "pin":
        # 45-degree angled minimalist thumbtack / pin
        # Needle pointing down-left
        p.drawLine(QPointF(cx - 1.2, cy + 1.2), QPointF(cx - 5.5, cy + 5.5))
        # Collar / brim
        p.drawLine(QPointF(cx - 3.5, cy - 1.1), QPointF(cx + 1.1, cy + 3.5))
        # Head with pinched waist and flared cap
        head = QPainterPath()
        head.moveTo(cx - 2.4, cy)
        head.lineTo(cx - 0.2, cy - 2.2)
        head.lineTo(cx + 0.5, cy - 4.5)
        head.lineTo(cx + 4.5, cy - 0.5)
        head.lineTo(cx + 2.2, cy + 0.2)
        head.lineTo(cx, cy + 2.4)
        p.drawPath(head)

    elif glyph == "unpin":
        # Pin with diagonal strike-through slash
        p.drawLine(QPointF(cx - 1.2, cy + 1.2), QPointF(cx - 5.5, cy + 5.5))
        p.drawLine(QPointF(cx - 3.5, cy - 1.1), QPointF(cx + 1.1, cy + 3.5))
        head = QPainterPath()
        head.moveTo(cx - 2.4, cy)
        head.lineTo(cx - 0.2, cy - 2.2)
        head.lineTo(cx + 0.5, cy - 4.5)
        head.lineTo(cx + 4.5, cy - 0.5)
        head.lineTo(cx + 2.2, cy + 0.2)
        head.lineTo(cx, cy + 2.4)
        p.drawPath(head)
        p.drawLine(QPointF(cx - 5.0, cy - 5.0), QPointF(cx + 5.0, cy + 5.0))

    elif glyph == "trash":
        # Minimalist trash can with lid handle, lid line, body bucket and ribs
        # Handle on top of lid
        p.drawLine(QPointF(cx - 2.0, cy - 5.2), QPointF(cx + 2.0, cy - 5.2))
        # Lid horizontal line
        p.drawLine(QPointF(cx - 5.5, cy - 3.5), QPointF(cx + 5.5, cy - 3.5))
        # Body bucket
        body = QPainterPath()
        body.moveTo(cx - 4.2, cy - 3.5)
        body.lineTo(cx - 3.5, cy + 4.5)
        body.quadTo(cx - 3.4, cy + 5.5, cx - 2.2, cy + 5.5)
        body.lineTo(cx + 2.2, cy + 5.5)
        body.quadTo(cx + 3.4, cy + 5.5, cx + 3.5, cy + 4.5)
        body.lineTo(cx + 4.2, cy - 3.5)
        p.drawPath(body)
        # Vertical ribs
        p.drawLine(QPointF(cx - 1.4, cy - 1.2), QPointF(cx - 1.2, cy + 3.5))
        p.drawLine(QPointF(cx + 1.4, cy - 1.2), QPointF(cx + 1.2, cy + 3.5))

    elif glyph == "clock":
        # Circular clock dial with 90-degree hour and minute hands
        r = 5.2
        p.drawEllipse(QPointF(cx, cy), r, r)
        hands = QPainterPath()
        hands.moveTo(cx, cy - 3.2)
        hands.lineTo(cx, cy)
        hands.lineTo(cx + 2.4, cy)
        p.drawPath(hands)

    elif glyph == "copy":
        # Overlapping double pages
        # Front page
        front_rect = QRectF(cx - 5.5, cy - 2.5, 7.5, 8.5)
        front_path = QPainterPath()
        front_path.addRoundedRect(front_rect, 1.6, 1.6)
        p.drawPath(front_path)
        # Back page (visible top and right edges)
        back_path = QPainterPath()
        back_path.moveTo(cx - 2.5, cy - 2.5)
        back_path.lineTo(cx - 2.5, cy - 4.2)
        back_path.quadTo(cx - 2.5, cy - 5.5, cx - 1.2, cy - 5.5)
        back_path.lineTo(cx + 4.0, cy - 5.5)
        back_path.quadTo(cx + 5.5, cy - 5.5, cx + 5.5, cy - 4.2)
        back_path.lineTo(cx + 5.5, cy + 1.8)
        back_path.quadTo(cx + 5.5, cy + 3.0, cx + 4.2, cy + 3.0)
        back_path.lineTo(cx + 2.0, cy + 3.0)
        p.drawPath(back_path)

    elif glyph == "chart":
        # Mini rising bar chart on horizontal baseline
        p.drawLine(QPointF(cx - 5.5, cy + 5.2), QPointF(cx + 5.5, cy + 5.2))
        p.drawLine(QPointF(cx - 3.5, cy + 5.2), QPointF(cx - 3.5, cy + 1.8))
        p.drawLine(QPointF(cx, cy + 5.2), QPointF(cx, cy - 1.2))
        p.drawLine(QPointF(cx + 3.5, cy + 5.2), QPointF(cx + 3.5, cy - 4.5))

    elif glyph == "close":
        # Sharp X cross mark
        offset = 4.0
        p.drawLine(QPointF(cx - offset, cy - offset), QPointF(cx + offset, cy + offset))
        p.drawLine(QPointF(cx - offset, cy + offset), QPointF(cx + offset, cy - offset))

    elif glyph == "check":
        # Elegant checkmark (tick)
        check_path = QPainterPath()
        check_path.moveTo(cx - 4.5, cy + 0.2)
        check_path.lineTo(cx - 1.4, cy + 3.3)
        check_path.lineTo(cx + 4.8, cy - 3.3)
        p.drawPath(check_path)

    elif glyph == "moon":
        # Crescent moon
        moon_path = QPainterPath()
        moon_path.moveTo(cx + 1.8, cy - 5.2)
        moon_path.cubicTo(cx - 5.2, cy - 4.8, cx - 5.2, cy + 4.8, cx + 1.8, cy + 5.2)
        moon_path.cubicTo(cx - 1.8, cy + 3.2, cx - 1.8, cy - 3.2, cx + 1.8, cy - 5.2)
        p.drawPath(moon_path)

    elif glyph == "arrow_right":
        # Submenu right arrow chevron (6x8 px >)
        arrow_path = QPainterPath()
        arrow_path.moveTo(cx - 1.8, cy - 4.0)
        arrow_path.lineTo(cx + 2.2, cy)
        arrow_path.lineTo(cx - 1.8, cy + 4.0)
        p.drawPath(arrow_path)

    elif glyph == "play":
        # Balanced right-pointing play triangle
        play_path = QPainterPath()
        play_path.moveTo(cx - 3.6, cy - 4.6)
        play_path.lineTo(cx + 4.6, cy)
        play_path.lineTo(cx - 3.6, cy + 4.6)
        play_path.closeSubpath()
        p.drawPath(play_path)

    elif glyph == "pause":
        # Two vertical pause bars
        p.drawLine(QPointF(cx - 2.6, cy - 4.5), QPointF(cx - 2.6, cy + 4.5))
        p.drawLine(QPointF(cx + 2.6, cy - 4.5), QPointF(cx + 2.6, cy + 4.5))

    elif glyph == "scissors":
        # Minimalist crossed scissors blades with two rings
        p.drawEllipse(QPointF(cx - 3.4, cy - 3.2), 1.9, 1.9)
        p.drawEllipse(QPointF(cx - 3.4, cy + 3.2), 1.9, 1.9)
        p.drawLine(QPointF(cx - 1.8, cy - 2.2), QPointF(cx + 5.2, cy + 3.2))
        p.drawLine(QPointF(cx - 1.8, cy + 2.2), QPointF(cx + 5.2, cy - 3.2))

    elif glyph == "snip":
        # Screen crop viewfinder corners + center reticle
        c = 5.2
        leg = 2.6
        # Top-left
        p.drawLine(QPointF(cx - c, cy - c + leg), QPointF(cx - c, cy - c))
        p.drawLine(QPointF(cx - c, cy - c), QPointF(cx - c + leg, cy - c))
        # Top-right
        p.drawLine(QPointF(cx + c - leg, cy - c), QPointF(cx + c, cy - c))
        p.drawLine(QPointF(cx + c, cy - c), QPointF(cx + c, cy - c + leg))
        # Bottom-left
        p.drawLine(QPointF(cx - c, cy + c - leg), QPointF(cx - c, cy + c))
        p.drawLine(QPointF(cx - c, cy + c), QPointF(cx - c + leg, cy + c))
        # Bottom-right
        p.drawLine(QPointF(cx + c - leg, cy + c), QPointF(cx + c, cy + c))
        p.drawLine(QPointF(cx + c, cy + c - leg), QPointF(cx + c, cy + c))
        # Inner crosshair
        p.drawLine(QPointF(cx - 2.0, cy), QPointF(cx + 2.0, cy))
        p.drawLine(QPointF(cx, cy - 2.0), QPointF(cx, cy + 2.0))

    elif glyph == "folder":
        # Clean minimalist folder with top tab
        fld = QPainterPath()
        fld.moveTo(cx - 5.5, cy - 3.8)
        fld.lineTo(cx - 1.5, cy - 3.8)
        fld.lineTo(cx - 0.2, cy - 2.2)
        fld.lineTo(cx + 5.5, cy - 2.2)
        fld.lineTo(cx + 5.5, cy + 4.4)
        fld.lineTo(cx - 5.5, cy + 4.4)
        fld.closeSubpath()
        p.drawPath(fld)

    elif glyph == "image":
        # Rounded photo frame + sun dot + mountain ridge
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(cx - 5.5, cy - 4.5, 11.0, 9.0), 1.8, 1.8)
        p.drawPath(frame)
        p.drawEllipse(QPointF(cx - 2.2, cy - 1.6), 1.0, 1.0)
        ridge = QPainterPath()
        ridge.moveTo(cx - 4.2, cy + 3.2)
        ridge.lineTo(cx - 0.5, cy)
        ridge.lineTo(cx + 1.5, cy + 1.8)
        ridge.lineTo(cx + 3.2, cy + 0.4)
        ridge.lineTo(cx + 4.6, cy + 3.2)
        p.drawPath(ridge)

    elif glyph == "clipboard":
        # Clipboard frame + top clip + two text lines
        board = QPainterPath()
        board.addRoundedRect(QRectF(cx - 4.5, cy - 3.8, 9.0, 9.5), 1.6, 1.6)
        p.drawPath(board)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(cx - 2.2, cy - 5.4, 4.4, 2.2), 1.0, 1.0)
        p.drawPath(clip)
        p.drawLine(QPointF(cx - 2.2, cy + 0.2), QPointF(cx + 2.2, cy + 0.2))
        p.drawLine(QPointF(cx - 2.2, cy + 2.8), QPointF(cx + 1.2, cy + 2.8))

    elif glyph == "bolt":
        # Sharp high-contrast lightning bolt
        bolt = QPainterPath()
        bolt.moveTo(cx + 1.0, cy - 5.5)
        bolt.lineTo(cx - 4.0, cy + 0.6)
        bolt.lineTo(cx - 0.3, cy + 0.6)
        bolt.lineTo(cx - 1.2, cy + 5.5)
        bolt.lineTo(cx + 4.0, cy - 0.8)
        bolt.lineTo(cx + 0.3, cy - 0.8)
        bolt.closeSubpath()
        p.drawPath(bolt)

    elif glyph == "bell":
        # Minimalist notification bell + clapper
        bell = QPainterPath()
        bell.moveTo(cx - 3.8, cy + 2.4)
        bell.cubicTo(cx - 3.8, cy - 2.8, cx - 2.5, cy - 4.6, cx, cy - 4.6)
        bell.cubicTo(cx + 2.5, cy - 4.6, cx + 3.8, cy - 2.8, cx + 3.8, cy + 2.4)
        bell.lineTo(cx + 5.0, cy + 3.2)
        bell.lineTo(cx - 5.0, cy + 3.2)
        bell.closeSubpath()
        p.drawPath(bell)
        p.drawArc(QRectF(cx - 1.5, cy + 2.2, 3.0, 3.0), 180 * 16, 180 * 16)

    elif glyph == "layout":
        # Outer dock frame + bottom bar indicator
        box = QPainterPath()
        box.addRoundedRect(QRectF(cx - 5.5, cy - 4.5, 11.0, 9.0), 1.8, 1.8)
        p.drawPath(box)
        p.drawLine(QPointF(cx - 5.5, cy + 1.5), QPointF(cx + 5.5, cy + 1.5))

    elif glyph == "wifi":
        # Three concentric Wi-Fi waves + base point
        p.drawArc(QRectF(cx - 6.0, cy - 3.0, 12.0, 12.0), 45 * 16, 90 * 16)
        p.drawArc(QRectF(cx - 3.6, cy - 0.6, 7.2, 7.2), 45 * 16, 90 * 16)
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy + 4.0), 1.1, 1.1)

    elif glyph == "download":
        # Downward arrow + open receiver tray
        p.drawLine(QPointF(cx, cy - 5.0), QPointF(cx, cy + 1.8))
        p.drawLine(QPointF(cx - 2.8, cy - 0.8), QPointF(cx, cy + 2.0))
        p.drawLine(QPointF(cx + 2.8, cy - 0.8), QPointF(cx, cy + 2.0))
        tray = QPainterPath()
        tray.moveTo(cx - 5.0, cy + 2.0)
        tray.lineTo(cx - 5.0, cy + 4.8)
        tray.lineTo(cx + 5.0, cy + 4.8)
        tray.lineTo(cx + 5.0, cy + 2.0)
        p.drawPath(tray)

    elif glyph == "sparkle":
        # Crisp 4-point star
        star = QPainterPath()
        star.moveTo(cx, cy - 5.4)
        star.quadTo(cx + 0.6, cy - 0.6, cx + 5.4, cy)
        star.quadTo(cx + 0.6, cy + 0.6, cx, cy + 5.4)
        star.quadTo(cx - 0.6, cy + 0.6, cx - 5.4, cy)
        star.quadTo(cx - 0.6, cy - 0.6, cx, cy - 5.4)
        p.drawPath(star)

    p.restore()


# ---------------------------------------------------------------------------
# ActionMenuItem (QAction-compatible dict wrapper)
# ---------------------------------------------------------------------------

class ActionMenuItem(dict):
    """Dictionary-compatible item that also supports QAction-like .text() and .data() interface."""

    def text(self) -> str:
        return str(self.get("text", ""))

    def data(self) -> Any:
        return self.get("data", None)

    def setData(self, val: Any) -> None:
        self["data"] = val


# ---------------------------------------------------------------------------
# ActionMenu Widget
# ---------------------------------------------------------------------------

class ActionMenu(QWidget):
    """Modern obsidian flyout action menu for Şerit dock."""

    WIDTH: int = WIDTH
    RADIUS: float = CORNER_RADIUS

    ROW_HEIGHT: float = 32.0
    ROW_GAP: float = 2.0
    ROW_RADIUS: float = 8.0
    PADDING_HORIZ: float = 8.0
    PADDING_VERT: float = 8.0
    HEADER_HEIGHT: float = 40.0
    DIVIDER_HEIGHT: float = 9.0  # 4px gap + 1px hairline + 4px gap
    SEPARATOR_HEIGHT: float = 9.0
    TITLE_HEIGHT: float = 22.0

    action_chosen = Signal(str)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        parent_menu: Optional["ActionMenu"] = None,
    ) -> None:
        super().__init__(parent)

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        ps.ensure_panel_shadow(self, level="flyout", radius=self.RADIUS)

        # Header state
        self._title: str = ""
        self._subtitle: str = ""
        self._header_icon: Optional[QPixmap] = None
        self._header_glyph: str = ""

        # Width & Actions list
        self._width_profile: Optional[str] = None
        self._actions: List[Dict[str, Any]] = []

        # Interactive states, hover tween & scrolling
        self._hover_idx: int = -1
        self._hover_last_synced_idx: int = -1
        self._hover_alphas: Dict[int, float] = {}
        self._hover_last_tick: float = 0.0
        self._focus_via_kbd: bool = False
        self._scroll_y: float = 0.0
        self._armed_action_id: Optional[str] = None
        self._anchor_global: Optional[QRectF] = None

        self._hover_timer = QTimer(self)
        self._hover_timer.setInterval(16)
        self._hover_timer.timeout.connect(self._on_hover_tick)

        # Submenu cascading state
        self._parent_menu: Optional["ActionMenu"] = parent_menu
        self._submenu: Optional["ActionMenu"] = None
        self._submenu_owner_idx: int = -1
        self._pending_submenu_idx: int = -1
        self._submenu_timer = QTimer(self)
        self._submenu_timer.setSingleShot(True)
        self._submenu_timer.timeout.connect(self._on_submenu_timer)

        # Arm timer (3-second auto-timeout)
        self._arm_timer = QTimer(self)
        self._arm_timer.setSingleShot(True)
        self._arm_timer.timeout.connect(self._on_arm_timeout)

        # Lifecycle & Animation
        self._is_closing: bool = False
        self._anim_progress: float = 1.0
        self._anim_opacity: float = 1.0
        self._anim_offset_y: float = 0.0

        # Typography (UI_SPEC_v1 §3.4)
        self.f_title = make_font(13.0, QFont.Weight.DemiBold)
        self.f_sub = make_font(11.0, QFont.Weight.Normal)
        self.f_section = make_font(10.0, QFont.Weight.DemiBold)
        self.f_section.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.9)
        self.f_row = make_font(12.5, QFont.Weight.Medium)
        self.f_hint = make_font(11.0, QFont.Weight.Normal)

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    def set_width_profile(self, profile: Optional[str]) -> None:
        """Select width profile ('compact' 200, 'standard' 240, 'wide' 280, or None for auto 240..280)."""
        self._width_profile = str(profile).strip().lower() if profile else None
        self.updateGeometry()
        self.update()

    def compute_width(self) -> int:
        """Compute menu width based on profile or content clamped to [WIDTH_STANDARD, WIDTH_WIDE]."""
        if self._width_profile == "compact":
            return WIDTH_COMPACT
        if self._width_profile == "standard":
            return WIDTH_STANDARD
        if self._width_profile == "wide":
            return WIDTH_WIDE

        needed = float(WIDTH_STANDARD)
        pad_x = self.PADDING_HORIZ * 2.0
        if self._has_header():
            fm_t = QFontMetricsF(self.f_title)
            fm_s = QFontMetricsF(self.f_sub)
            hdr_text_w = max(
                fm_t.horizontalAdvance(self._title) if self._title else 0.0,
                fm_s.horizontalAdvance(self._subtitle) if self._subtitle else 0.0,
            )
            needed = max(needed, pad_x + 8.0 + 24.0 + 9.0 + hdr_text_w + 8.0)

        has_glyph = self._has_any_row_glyph()
        fm_r = QFontMetricsF(self.f_row)
        fm_h = QFontMetricsF(self.f_hint)
        fm_sec = QFontMetricsF(self.f_section)
        for act in self._actions:
            rt = act.get("type", "action")
            if rt == "separator":
                continue
            if rt == "title":
                t_up = ps.turkish_upper(str(act.get("text") or ""))
                gutter = 24.0 if has_glyph else 0.0
                needed = max(needed, pad_x + 18.0 + gutter + fm_sec.horizontalAdvance(t_up))
                continue
            row_text = str(act.get("text") or "")
            if act.get("confirm"):
                # Reserve enough width so inline arm text doesn't clip needlessly
                row_text_w = max(fm_r.horizontalAdvance(row_text), fm_r.horizontalAdvance("Onaylamak için tekrar tıkla"))
            else:
                row_text_w = fm_r.horizontalAdvance(row_text)
            gutter = 24.0 if (act.get("icon") or has_glyph) else 0.0
            hint_text = str(act.get("hint") or "").strip() or str(act.get("shortcut") or "").strip()
            if hint_text and hint_text == str(self._subtitle or "").strip():
                hint_text = ""
            hint_w = (fm_h.horizontalAdvance(hint_text) + 10.0) if hint_text else 0.0
            has_ind = bool(act.get("group") or act.get("checked") or act.get("submenu"))
            ind_w = 20.0 if has_ind else 0.0
            needed = max(needed, pad_x + 18.0 + gutter + row_text_w + hint_w + ind_w + 4.0)

        return max(WIDTH_STANDARD, min(WIDTH_WIDE, int(math.ceil(needed))))

    def set_header(
        self,
        title: str,
        subtitle: str = "",
        icon: Optional[QPixmap] = None,
        glyph: str = "",
    ) -> None:
        """Configure menu header."""
        self._title = str(title or "").strip()
        self._subtitle = str(subtitle or "").strip()
        self._header_icon = icon
        self._header_glyph = str(glyph or "").strip()
        self.updateGeometry()
        self.update()

    def _has_header(self) -> bool:
        return bool(self._title or self._subtitle or self._header_icon or self._header_glyph)

    def _has_any_row_glyph(self) -> bool:
        return any(
            act.get("type", "action") == "action" and bool(act.get("icon"))
            for act in self._actions
        )

    def _infer_header_glyph(self) -> str:
        if self._header_glyph and self._header_glyph in SUPPORTED_GLYPHS:
            return self._header_glyph
        text = f"{self._title} {self._subtitle}".lower()
        keyword_map = (
            (("odak", "süre"), "clock"),
            (("pano", "kopya", "clipboard"), "clipboard"),
            (("raf", "dosya", "indir"), "shelf"),
            (("güç", "pil", "enerji", "batarya"), "bolt"),
            (("sistem", "işlemci", "ram", "disk"), "chart"),
            (("hesap", "claude", "antigravity", "kota"), "sparkle"),
            (("ayar", "şerit", "dock"), "layout"),
        )
        for words, glyph_name in keyword_map:
            if any(w in text for w in words):
                return glyph_name
        _no_fallback = {"stop", "trash", "close", "arrow_right"}
        for act in self._actions:
            cand = str(act.get("icon") or "").strip()
            if cand in SUPPORTED_GLYPHS and cand not in _no_fallback:
                return cand
        return "sparkle"

    def set_actions(self, actions: List[Dict[str, Any]]) -> None:
        """Configure list of action items, separators, and section titles.

        Each item dict can be:
            1. An action row:
                id: str
                text: str
                icon: 'open' | 'stop' | 'settings' | None
                danger: bool (default False)
                enabled: bool (default True)
                hint: str (default '')
                shortcut: str (sağda soluk kısayol ipucu, örn. 'Orta tık')
                confirm: bool (default False)
                checked: bool (draws a check mark on the right, default False)
                group: str (radio style; draw outer ring + filled dot for selected one)
                submenu: list[dict] (cascading submenu rows)
                callback: callable (invoked on action trigger)
            2. A separator row:
                type: 'separator'
            3. A section title:
                type: 'title'
                text: str
        """
        clean_actions: List[Dict[str, Any]] = []
        if isinstance(actions, list):
            for a in actions:
                if not isinstance(a, dict):
                    continue
                row_type = a.get("type")
                if row_type == "separator":
                    clean_actions.append({"type": "separator"})
                elif row_type == "title":
                    clean_actions.append({
                        "type": "title",
                        "text": str(a.get("text") or "").strip(),
                    })
                else:
                    item_dict = ActionMenuItem({
                        "type": "action",
                        "id": str(a.get("id") or ""),
                        "text": str(a.get("text") or ""),
                        "icon": a.get("icon"),
                        "danger": bool(a.get("danger", False)),
                        "enabled": bool(a.get("enabled", True)),
                        "hint": str(a.get("hint") or ""),
                        "confirm": bool(a.get("confirm", False)),
                        "checked": bool(a.get("checked", False)),
                        "shortcut": str(a.get("shortcut") or ""),
                        "data": a.get("data", None),
                    })
                    if "group" in a and a["group"] is not None:
                        item_dict["group"] = str(a["group"])
                    if "action" in a:
                        item_dict["action"] = str(a["action"])
                    if "submenu" in a and isinstance(a["submenu"], list):
                        item_dict["submenu"] = list(a["submenu"])
                    if "callback" in a and callable(a["callback"]):
                        item_dict["callback"] = a["callback"]
                    clean_actions.append(item_dict)
        self._close_submenu()
        self._actions = clean_actions
        self._hover_idx = -1
        self._hover_last_synced_idx = -1
        self._hover_alphas.clear()
        self._focus_via_kbd = False
        self._scroll_y = 0.0
        self._disarm()
        self.updateGeometry()
        self.update()

    def actions(self) -> List[Any]:
        """Return list of action items (QMenu.actions compatibility)."""
        return [a for a in self._actions if a.get("type", "action") == "action"]

    def trigger_action(self, action_id_or_text: str) -> None:
        """Trigger an action item by ID or text string."""
        target = str(action_id_or_text or "").strip().lower()
        for idx, act in enumerate(self._actions):
            a_id = str(act.get("id", "")).strip().lower()
            a_text = str(act.get("text", "")).strip().lower()
            if target in (a_id, a_text) or target.replace(" ", "_") == a_id:
                self._trigger_row(idx)
                return

    def _row_height(self, action: Dict[str, Any]) -> float:
        t = action.get("type", "action")
        if t == "separator":
            return self.SEPARATOR_HEIGHT
        if t == "title":
            return self.TITLE_HEIGHT
        return self.ROW_HEIGHT

    def _row_y_offsets(self) -> List[Tuple[float, float]]:
        has_header = self._has_header()
        curr_y = self.PADDING_VERT
        if has_header:
            curr_y += self.HEADER_HEIGHT + self.DIVIDER_HEIGHT

        offsets: List[Tuple[float, float]] = []
        for act in self._actions:
            rh = self._row_height(act)
            offsets.append((curr_y, curr_y + rh))
            curr_y += rh + self.ROW_GAP
        return offsets

    def compute_height(self) -> int:
        """Compute total menu height based on content."""
        has_header = self._has_header()
        h = self.PADDING_VERT * 2
        if has_header:
            h += self.HEADER_HEIGHT + self.DIVIDER_HEIGHT
        n_rows = len(self._actions)
        if n_rows > 0:
            for act in self._actions:
                h += self._row_height(act)
            h += (n_rows - 1) * self.ROW_GAP
        return int(round(h))

    def show_at(self, anchor_global: QRectF) -> None:
        """Position menu via panel_style.compute_anchor_pos with flyout shadow and Fluent motion."""
        try:
            if anchor_global is not None:
                try:
                    self._anchor_global = QRectF(anchor_global)
                except Exception:
                    self._anchor_global = None
            else:
                self._anchor_global = None

            self._close_submenu()
            w = self.compute_width()
            content_h = self.compute_height()
            h = content_h
            dpr = 1.0

            screen = None
            if self._anchor_global is not None:
                center_pt = self._anchor_global.center().toPoint()
                screen = QGuiApplication.screenAt(center_pt)
            if screen is None:
                screen = QGuiApplication.primaryScreen()

            if screen is not None:
                geom = screen.availableGeometry()
                dpr = screen.devicePixelRatio()
                margin = 8
                max_allowed_h = geom.height() - margin * 2
                if h > max_allowed_h:
                    h = max_allowed_h

            self.resize(w, h)
            self._scroll_y = 0.0

            target_pos, open_dir = ps.compute_anchor_placement(
                self._anchor_global,
                self.width(),
                self.height(),
                gap=ps.ANCHOR_GAP,
                margin=8,
                align="center",
                fallback=self.pos(),
            )

            # Keep Win32 legacy/DWM backdrop disabled and clear GDI region clipping
            hwnd = int(self.winId())
            if winapi and hasattr(winapi, "enable_acrylic"):
                try:
                    winapi.enable_acrylic(hwnd, 0x50181612, enabled=False)
                    winapi.set_round_region(hwnd, self.width(), self.height(), int(self.RADIUS), dpr)
                except Exception as exc:
                    log_err("ActionMenu.winapi", exc)

            sh = getattr(self, "_ps_shadow", None)
            if sh is not None:
                sh._radius = float(self.RADIUS)

            self._is_closing = False
            self._anim_progress = 1.0
            self._anim_opacity = 1.0
            self._anim_offset_y = 0.0

            ps.animate_in(self, target_pos, direction=open_dir)
            self.raise_()
            self.activateWindow()
            self.setFocus()
        except Exception as exc:
            log_err("ActionMenu.show_at", exc)

    def hide_animated(self) -> None:
        """Trigger close transition via panel_style.animate_out (0 ms under reduced motion)."""
        try:
            if not self.isVisible() or self._is_closing:
                return

            self._close_submenu()
            self._disarm()
            self._is_closing = True
            if self._hover_timer.isActive():
                self._hover_timer.stop()

            def _done() -> None:
                self._is_closing = False

            ps.animate_out(self, on_done=_done)
        except Exception as exc:
            log_err("ActionMenu.hide_animated", exc)

    def is_open(self) -> bool:
        """Return True if menu is currently visible and not in closing animation."""
        return self.isVisible() and not self._is_closing

    def render_to_image(self, dpr: float = 2.0) -> QImage:
        """Render current action menu view offscreen to a high-DPI ARGB32 QImage."""
        try:
            if not self.isVisible():
                self.resize(self.compute_width(), self.compute_height())
            w_phys = max(1, int(round(self.width() * dpr)))
            h_phys = max(1, int(round(self.height() * dpr)))
            img = QImage(w_phys, h_phys, QImage.Format.Format_ARGB32_Premultiplied)
            img.setDevicePixelRatio(dpr)
            img.fill(Qt.GlobalColor.transparent)

            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

            saved_op = self._anim_opacity
            saved_off = self._anim_offset_y
            self._anim_opacity = 1.0
            self._anim_offset_y = 0.0

            try:
                self._paint_content(p)
            finally:
                self._anim_opacity = saved_op
                self._anim_offset_y = saved_off
                p.end()
            return img
        except Exception as exc:
            log_err("ActionMenu.render_to_image", exc)
            return QImage()

    # -----------------------------------------------------------------------
    # Animation, Hover Tween & Submenu Helpers
    # -----------------------------------------------------------------------

    def _set_hover_idx(self, idx: int, *, via_kbd: bool = False) -> None:
        if idx == self._hover_idx and via_kbd == self._focus_via_kbd:
            return
        self._hover_idx = idx
        self._hover_last_synced_idx = idx
        self._focus_via_kbd = via_kbd
        if via_kbd or ps.reduced_motion():
            self._hover_alphas = {idx: 1.0} if idx >= 0 else {}
            if self._hover_timer.isActive():
                self._hover_timer.stop()
        else:
            self._hover_last_tick = time.monotonic()
            if not self._hover_timer.isActive():
                self._hover_timer.start()
        self.update()

    def _on_hover_tick(self) -> None:
        now = time.monotonic()
        dt_ms = max(1.0, (now - self._hover_last_tick) * 1000.0)
        self._hover_last_tick = now
        step = dt_ms / float(HOVER_TWEEN_MS)

        keys = set(self._hover_alphas.keys())
        if self._hover_idx >= 0:
            keys.add(self._hover_idx)
        still_running = False
        next_alphas: Dict[int, float] = {}
        for idx in keys:
            target = 1.0 if idx == self._hover_idx else 0.0
            cur = float(self._hover_alphas.get(idx, 0.0))
            if cur < target:
                nxt = min(1.0, cur + step)
            elif cur > target:
                nxt = max(0.0, cur - step)
            else:
                nxt = target
            if nxt > 0.005 or target > 0.0:
                next_alphas[idx] = nxt
            if abs(nxt - target) > 0.005:
                still_running = True
        self._hover_alphas = next_alphas
        if not still_running:
            self._hover_timer.stop()
        self.update()

    def _on_arm_timeout(self) -> None:
        self._disarm()
        self.update()

    def _disarm(self) -> None:
        self._armed_action_id = None
        if self._arm_timer.isActive():
            self._arm_timer.stop()

    def _is_focus_within_menu_tree(self) -> bool:
        try:
            active = QGuiApplication.focusWindow()
        except Exception:
            active = None
        # Check QApplication.activeWindow via top-level tree walk
        node: Optional[ActionMenu] = self
        while node is not None:
            if node.isActiveWindow():
                return True
            node = node._parent_menu
        sub = self._submenu
        while sub is not None:
            if sub.isActiveWindow():
                return True
            sub = sub._submenu
        _ = active
        return False

    def _close_submenu(self) -> None:
        self._submenu_timer.stop()
        self._pending_submenu_idx = -1
        sub = self._submenu
        if sub is not None:
            self._submenu = None
            self._submenu_owner_idx = -1
            sub._parent_menu = None
            sub._close_submenu()
            sub.hide()

    def _close_menu_chain(self) -> None:
        root: ActionMenu = self
        while root._parent_menu is not None:
            root = root._parent_menu
        root.hide_animated()

    def _on_submenu_timer(self) -> None:
        idx = self._pending_submenu_idx
        if idx >= 0 and idx == self._hover_idx:
            self._open_submenu(idx)

    def _open_submenu(self, idx: int, *, select_first: bool = False) -> None:
        if not (0 <= idx < len(self._actions)):
            return
        act = self._actions[idx]
        sub_items = act.get("submenu")
        if not act.get("enabled", True) or not isinstance(sub_items, list) or not sub_items:
            return
        if self._submenu is not None and self._submenu_owner_idx == idx and self._submenu.is_open():
            if select_first:
                self._submenu._select_first_enabled()
                self._submenu.activateWindow()
                self._submenu.setFocus()
            return

        self._close_submenu()
        sub = ActionMenu(parent=None, parent_menu=self)
        sub.set_actions(sub_items)
        sub.action_chosen.connect(self._on_child_action_chosen)

        offsets = self._row_y_offsets()
        if idx >= len(offsets):
            return
        top, bottom = offsets[idx]
        local_top_left = QPoint(int(self.PADDING_HORIZ), int(round(top - self._scroll_y)))
        global_top_left = self.mapToGlobal(local_top_left)
        row_w = int(round(self.width() - self.PADDING_HORIZ * 2.0))
        row_h = int(round(bottom - top))
        row_global = QRectF(float(global_top_left.x()), float(global_top_left.y()), float(row_w), float(row_h))

        sub_w = sub.compute_width()
        sub_h = sub.compute_height()
        screen = QGuiApplication.screenAt(row_global.center().toPoint()) or QGuiApplication.primaryScreen()
        tx = int(round(row_global.right() + 4.0))
        ty = int(round(row_global.top() - sub.PADDING_VERT))
        if screen is not None:
            geom = screen.availableGeometry()
            margin = 8
            if sub_h > geom.height() - margin * 2:
                sub_h = geom.height() - margin * 2
            if tx + sub_w > geom.right() - margin:
                left_x = int(round(row_global.left() - sub_w - 4.0))
                if left_x >= geom.left() + margin:
                    tx = left_x
                else:
                    tx = max(geom.left() + margin, geom.right() - sub_w - margin)
            min_y = geom.top() + margin
            max_y = geom.bottom() - sub_h - margin
            ty = max(min_y, min(max_y, ty)) if max_y >= min_y else min_y

        sub.resize(sub_w, sub_h)
        hwnd = int(sub.winId())
        if winapi and hasattr(winapi, "enable_acrylic"):
            try:
                winapi.enable_acrylic(hwnd, 0x50181612, enabled=False)
                dpr = screen.devicePixelRatio() if screen is not None else 1.0
                winapi.set_round_region(hwnd, sub.width(), sub.height(), int(sub.RADIUS), dpr)
            except Exception:
                pass
        sh = getattr(sub, "_ps_shadow", None)
        if sh is not None:
            sh._radius = float(sub.RADIUS)

        self._submenu = sub
        self._submenu_owner_idx = idx
        # Alt menü, ana menünün açılış yönünü izler (üst şeritte yukarıdan aşağı kayar).
        ps.animate_in(sub, QPoint(tx, ty), direction=ps.open_direction(self))
        sub.raise_()
        if select_first:
            sub._select_first_enabled()
        sub.activateWindow()
        sub.setFocus()

    def _on_child_action_chosen(self, action_id: str) -> None:
        self.action_chosen.emit(action_id)
        self._close_menu_chain()

    def _select_first_enabled(self) -> None:
        for i, act in enumerate(self._actions):
            if act.get("type", "action") == "action" and act.get("enabled", True):
                self._set_hover_idx(i, via_kbd=True)
                self._ensure_row_visible(i)
                return

    # -----------------------------------------------------------------------
    # Event Handlers
    # -----------------------------------------------------------------------

    def changeEvent(self, event: QEvent) -> None:
        try:
            if event.type() == QEvent.Type.ActivationChange:
                if not self.isActiveWindow() and self.isVisible() and not self._is_closing:
                    if not self._is_focus_within_menu_tree():
                        if self._parent_menu is not None:
                            self._close_menu_chain()
                        else:
                            self.hide_animated()
        except Exception as exc:
            log_err("ActionMenu.changeEvent", exc)
        super().changeEvent(event)

    def hideEvent(self, event: QEvent) -> None:
        self._is_closing = False
        self._close_submenu()
        if self._hover_timer.isActive():
            self._hover_timer.stop()
        super().hideEvent(event)

    def wheelEvent(self, event) -> None:
        try:
            content_h = self.compute_height()
            max_scroll = max(0.0, float(content_h - self.height()))
            if max_scroll > 0.0:
                delta = event.angleDelta().y()
                step = (delta / 120.0) * 40.0
                self._scroll_y = max(0.0, min(max_scroll, self._scroll_y - step))
                self._set_hover_idx(self._row_at(event.position().y()), via_kbd=False)
                event.accept()
                return
        except Exception as exc:
            log_err("ActionMenu.wheelEvent", exc)
        super().wheelEvent(event)

    def _ensure_row_visible(self, idx: int) -> None:
        content_h = self.compute_height()
        max_scroll = max(0.0, float(content_h - self.height()))
        if max_scroll <= 0.0 or not (0 <= idx < len(self._actions)):
            return
        offsets = self._row_y_offsets()
        if idx >= len(offsets):
            return
        top, bottom = offsets[idx]
        has_header = self._has_header()
        rows_start_y = self.PADDING_VERT
        if has_header:
            rows_start_y += self.HEADER_HEIGHT + self.DIVIDER_HEIGHT
        vis_h = self.height() - rows_start_y - self.PADDING_VERT

        rel_top = top - rows_start_y
        rel_bottom = bottom - rows_start_y

        if rel_top < self._scroll_y:
            self._scroll_y = max(0.0, float(rel_top))
        elif rel_bottom > self._scroll_y + vis_h:
            self._scroll_y = min(max_scroll, float(rel_bottom - vis_h))

    def leaveEvent(self, event: QEvent) -> None:
        if self._submenu is not None and self._submenu.is_open():
            try:
                if self._submenu.geometry().contains(QCursor.pos()):
                    super().leaveEvent(event)
                    return
            except Exception:
                pass
        self._submenu_timer.stop()
        self._pending_submenu_idx = -1
        self._close_submenu()
        self._set_hover_idx(-1, via_kbd=False)
        self._disarm()
        self.unsetCursor()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            if self._armed_action_id is not None:
                self._disarm()
                self.update()
                event.accept()
                return
            if self._parent_menu is not None:
                parent = self._parent_menu
                parent._close_submenu()
                parent.activateWindow()
                parent.setFocus()
                event.accept()
                return
            self.hide_animated()
            event.accept()
            return

        if key == Qt.Key.Key_Left and self._parent_menu is not None:
            parent = self._parent_menu
            parent._close_submenu()
            parent.activateWindow()
            parent.setFocus()
            event.accept()
            return

        if key == Qt.Key.Key_Right:
            if 0 <= self._hover_idx < len(self._actions):
                act = self._actions[self._hover_idx]
                if act.get("enabled", True) and act.get("submenu"):
                    self._open_submenu(self._hover_idx, select_first=True)
                    event.accept()
                    return

        if key in (Qt.Key.Key_Home, Qt.Key.Key_End):
            n = len(self._actions)
            indices = range(n) if key == Qt.Key.Key_Home else range(n - 1, -1, -1)
            for cand in indices:
                act = self._actions[cand]
                if act.get("type", "action") == "action" and act.get("enabled", True):
                    self._set_hover_idx(cand, via_kbd=True)
                    self._ensure_row_visible(cand)
                    break
            event.accept()
            return

        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            n = len(self._actions)
            if n > 0:
                step = -1 if key == Qt.Key.Key_Up else 1
                curr = self._hover_idx if self._hover_idx >= 0 else (-1 if step > 0 else n)
                for i in range(1, n + 1):
                    cand = (curr + step * i) % n
                    act = self._actions[cand]
                    if act.get("type", "action") == "action" and act.get("enabled", True):
                        self._set_hover_idx(cand, via_kbd=True)
                        self._ensure_row_visible(cand)
                        break
            event.accept()
            return

        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if 0 <= self._hover_idx < len(self._actions):
                act = self._actions[self._hover_idx]
                if act.get("enabled", True) and act.get("submenu"):
                    self._open_submenu(self._hover_idx, select_first=True)
                else:
                    self._trigger_row(self._hover_idx)
            event.accept()
            return

        # Mnemonic / first-letter jump (MENU_SPEC §6)
        mods = event.modifiers()
        if not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier)):
            ch = _tr_lower(event.text().strip())
            if len(ch) == 1 and ch.isalnum():
                n = len(self._actions)
                if n > 0:
                    start = self._hover_idx if self._hover_idx >= 0 else -1
                    for i in range(1, n + 1):
                        cand = (start + i) % n
                        act = self._actions[cand]
                        if act.get("type", "action") == "action" and act.get("enabled", True):
                            txt = _tr_lower(str(act.get("text") or "").lstrip())
                            if txt.startswith(ch):
                                self._set_hover_idx(cand, via_kbd=True)
                                self._ensure_row_visible(cand)
                                event.accept()
                                return

        super().keyPressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        idx = self._row_at(pos.y())
        self._set_hover_idx(idx, via_kbd=False)
        if 0 <= idx < len(self._actions) and self._actions[idx].get("enabled", True):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            if self._actions[idx].get("submenu"):
                if not (self._submenu is not None and self._submenu_owner_idx == idx and self._submenu.is_open()):
                    if self._pending_submenu_idx != idx:
                        self._pending_submenu_idx = idx
                        delay = 0 if ps.reduced_motion() else SUBMENU_OPEN_DELAY_MS
                        if delay <= 0:
                            self._open_submenu(idx)
                        else:
                            self._submenu_timer.start(delay)
            else:
                self._submenu_timer.stop()
                self._pending_submenu_idx = -1
                if self._submenu is not None and self._submenu.is_open():
                    self._close_submenu()
        else:
            self.unsetCursor()
            self._submenu_timer.stop()
            self._pending_submenu_idx = -1
            if self._submenu is not None and self._submenu.is_open():
                self._close_submenu()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._row_at(event.position().y())
            if idx >= 0:
                act = self._actions[idx]
                if act.get("enabled", True) and act.get("submenu"):
                    self._open_submenu(idx, select_first=False)
                else:
                    self._trigger_row(idx)
        super().mousePressEvent(event)

    def _row_at(self, y: float) -> int:
        rows_start_y = self.PADDING_VERT + (
            self.HEADER_HEIGHT + self.DIVIDER_HEIGHT if self._has_header() else 0.0
        )
        if y < rows_start_y or y > self.height() - self.PADDING_VERT:
            return -1
        eff_y = y + self._scroll_y
        offsets = self._row_y_offsets()
        for i, (top, bottom) in enumerate(offsets):
            if top <= eff_y <= bottom:
                act = self._actions[i]
                if act.get("type", "action") == "action":
                    return i
                return -1
        return -1

    def _trigger_row(self, idx: int) -> None:
        if not (0 <= idx < len(self._actions)):
            return
        action = self._actions[idx]
        if action.get("type", "action") != "action":
            return
        if not action.get("enabled", True):
            return

        act_id = action.get("id", "")
        needs_confirm = action.get("confirm", False)
        cb = action.get("callback")

        if needs_confirm:
            if self._armed_action_id == act_id:
                # Confirmed! Emit and close
                self._disarm()
                self.action_chosen.emit(act_id)
                if callable(cb):
                    try:
                        cb()
                    except Exception as exc:
                        log_err("ActionMenu.callback", exc)
                if self._parent_menu is not None:
                    self._close_menu_chain()
                else:
                    self.hide_animated()
            else:
                # First click: Arm
                self._armed_action_id = act_id
                self._arm_timer.start(3000)
                self.update()
        else:
            self._disarm()
            self.action_chosen.emit(act_id)
            if callable(cb):
                try:
                    cb()
                except Exception as exc:
                    log_err("ActionMenu.callback", exc)
            if self._parent_menu is not None:
                self._close_menu_chain()
            else:
                self.hide_animated()

    # -----------------------------------------------------------------------
    # Painting
    # -----------------------------------------------------------------------

    def paintEvent(self, event: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._paint_content(p)

    def _paint_content(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        if w <= 0 or h <= 0:
            return

        if self._hover_idx != self._hover_last_synced_idx:
            self._hover_alphas = {self._hover_idx: 1.0} if self._hover_idx >= 0 else {}
            self._hover_last_synced_idx = self._hover_idx

        bg_col = _theme_color("BG_PANEL", COLOR_BG)
        border_col = _theme_color("BORDER_HAIRLINE", COLOR_BORDER)
        is_petrol = bool(theme is not None and hasattr(theme, "active_bar_theme") and theme.active_bar_theme() == "petrol")

        p.save()
        p.setOpacity(self._anim_opacity)

        # 1. Base translucent obsidian / graphite glass fill (or opaque petrol surface)
        full_rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        panel_path = rounded_path(full_rect, self.RADIUS)
        p.fillPath(panel_path, bg_col)

        # 2. Subtle top specular wash & crisp upper bevel highlight
        p.save()
        p.setClipPath(panel_path)
        hl = QLinearGradient(0.0, 0.0, 0.0, 26.0)
        if is_petrol:
            hl.setColorAt(0.0, QColor(0x66, 0xF0, 0xBC, 18))
            hl.setColorAt(1.0, QColor(0x66, 0xF0, 0xBC, 0))
        else:
            hl.setColorAt(0.0, QColor(255, 255, 255, 18))
            hl.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(0.0, 0.0, w, 26.0), hl)
        top_edge = QLinearGradient(8.0, 1.0, w - 8.0, 1.0)
        if is_petrol:
            top_edge.setColorAt(0.0, QColor(0x66, 0xF0, 0xBC, 0))
            top_edge.setColorAt(0.18, QColor(0x66, 0xF0, 0xBC, 78))
            top_edge.setColorAt(0.82, QColor(0x66, 0xF0, 0xBC, 78))
            top_edge.setColorAt(1.0, QColor(0x66, 0xF0, 0xBC, 0))
        else:
            top_edge.setColorAt(0.0, QColor(255, 255, 255, 0))
            top_edge.setColorAt(0.18, QColor(255, 255, 255, 42))
            top_edge.setColorAt(0.82, QColor(255, 255, 255, 42))
            top_edge.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(QPen(top_edge, 1.0))
        p.drawLine(QPointF(8.0, 1.0), QPointF(w - 8.0, 1.0))
        p.restore()

        # 3. Outer crisp stroke
        p.setPen(QPen(border_col, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(panel_path)

        curr_y = self.PADDING_VERT

        # 4. Header (if present)
        has_header = self._has_header()
        if has_header:
            header_rect = QRectF(self.PADDING_HORIZ + 4.0, curr_y, w - (self.PADDING_HORIZ + 4.0) * 2, self.HEADER_HEIGHT)
            self._draw_header(p, header_rect)
            curr_y += self.HEADER_HEIGHT

            # Gradient hairline divider
            curr_y += 4.0
            self._draw_gradient_hairline(p, self.PADDING_HORIZ + 4.0, w - (self.PADDING_HORIZ + 4.0), curr_y)
            curr_y += 5.0

        # Scrollable rows area
        content_h = self.compute_height()
        max_scroll = max(0.0, float(content_h - h))
        rows_start_y = curr_y
        rows_clip_h = max(0.0, h - rows_start_y - self.PADDING_VERT)

        has_glyph_col = self._has_any_row_glyph()

        p.save()
        if max_scroll > 0.0:
            p.setClipRect(QRectF(0.0, rows_start_y, w, rows_clip_h))
            p.translate(0.0, -self._scroll_y)

        # 5. Action rows, separators, titles
        offsets = self._row_y_offsets()
        for i, action in enumerate(self._actions):
            if i >= len(offsets):
                break
            top, bottom = offsets[i]
            row_rect = QRectF(self.PADDING_HORIZ, top, w - self.PADDING_HORIZ * 2, bottom - top)
            row_type = action.get("type", "action")
            if row_type == "separator":
                self._draw_separator(p, row_rect)
            elif row_type == "title":
                self._draw_title(p, row_rect, action.get("text", ""), reserve_glyph_col=has_glyph_col)
            else:
                hover_t = float(self._hover_alphas.get(i, 1.0 if i == self._hover_idx else 0.0))
                self._draw_row(
                    p,
                    row_rect,
                    action,
                    is_hover=(i == self._hover_idx),
                    reserve_glyph_col=has_glyph_col,
                    hover_t=hover_t,
                )

        p.restore()

        # 6. Scrollbar thumb if content is taller than menu height
        if max_scroll > 0.0 and rows_clip_h > 24.0:
            thumb_h = max(24.0, (h / content_h) * rows_clip_h)
            thumb_y = rows_start_y + (self._scroll_y / max_scroll) * (rows_clip_h - thumb_h)
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0x66, 0xF0, 0xBC, 72) if is_petrol else QColor(255, 255, 255, 45))
            p.drawRoundedRect(QRectF(w - 5.0, thumb_y, 3.0, thumb_h), 1.5, 1.5)
            p.restore()

        p.restore()

    def _draw_gradient_hairline(self, p: QPainter, x1: float, x2: float, y: float) -> None:
        if x2 <= x1:
            return
        hair_col = _theme_color("DIVIDER", COLOR_HAIRLINE)
        p.save()
        grad = QLinearGradient(x1, y, x2, y)
        grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        grad.setColorAt(0.15, hair_col)
        grad.setColorAt(0.85, hair_col)
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(QPen(grad, 1.0))
        p.drawLine(QPointF(x1, y), QPointF(x2, y))
        p.restore()

    def _draw_separator(self, p: QPainter, rect: QRectF) -> None:
        cy = rect.center().y()
        self._draw_gradient_hairline(
            p,
            self.PADDING_HORIZ + 4.0,
            self.width() - (self.PADDING_HORIZ + 4.0),
            cy,
        )

    def _draw_title(self, p: QPainter, rect: QRectF, title_text: str, *, reserve_glyph_col: bool = False) -> None:
        p.save()
        p.setFont(self.f_section)
        p.setPen(_theme_color("TEXT_MUTED", COLOR_TEXT_MUTED))
        fm = QFontMetricsF(self.f_section)
        left_pad = 9.0 + (24.0 if reserve_glyph_col else 0.0)
        avail_w = max(0.0, rect.width() - left_pad - 9.0)
        up_text = ps.turkish_upper(title_text)
        elided = fm.elidedText(up_text, Qt.TextElideMode.ElideRight, avail_w)
        t_rect = QRectF(rect.left() + left_pad, rect.top(), avail_w, rect.height())
        p.drawText(t_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)
        p.restore()

    def _draw_header(self, p: QPainter, rect: QRectF) -> None:
        p.save()
        left = rect.left()
        cy = rect.center().y()
        accent_col = _theme_color("ACCENT_PRIMARY", COLOR_ACCENT)
        text_primary = _theme_color("TEXT_PRIMARY", COLOR_TEXT_PRIMARY)
        text_muted = _theme_color("TEXT_MUTED", COLOR_TEXT_MUTED)

        # App Icon / Vector Badge (24x24 rounded container)
        is_petrol = bool(theme is not None and hasattr(theme, "active_bar_theme") and theme.active_bar_theme() == "petrol")
        badge_size = 24.0
        badge_r = QRectF(left, cy - badge_size / 2.0, badge_size, badge_size)
        if self._header_icon and not self._header_icon.isNull():
            p.setPen(QPen(QColor("#315057") if is_petrol else QColor(255, 255, 255, 22), 1.0))
            p.setBrush(QColor("#1B3F46") if is_petrol else QColor(255, 255, 255, 10))
            p.drawRoundedRect(badge_r, 7.0, 7.0)
            icon_r = QRectF(left + 2.0, cy - 10.0, 20.0, 20.0)
            p.drawPixmap(icon_r.toRect(), self._header_icon)
        else:
            if is_petrol:
                p.setPen(QPen(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 85), 1.0))
                p.setBrush(QColor("#1B3F46"))
            else:
                p.setPen(QPen(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 62), 1.0))
                p.setBrush(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 24))
            p.drawRoundedRect(badge_r, 7.0, 7.0)
            glyph_r = QRectF(left + 4.0, cy - 8.0, 16.0, 16.0)
            draw_line_glyph(p, self._infer_header_glyph(), glyph_r, accent_col, pen_width=1.45)
        left += badge_size + 9.0

        # Title & Subtitle text
        text_w = rect.right() - left
        if self._subtitle:
            p.setFont(self.f_title)
            p.setPen(text_primary)
            fm_t = QFontMetricsF(self.f_title)
            t_elided = fm_t.elidedText(self._title, Qt.TextElideMode.ElideRight, text_w)
            p.drawText(QRectF(left, rect.top() + 1.0, text_w, 18.0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), t_elided)

            p.setFont(self.f_sub)
            p.setPen(text_muted)
            fm_s = QFontMetricsF(self.f_sub)
            s_elided = fm_s.elidedText(self._subtitle, Qt.TextElideMode.ElideRight, text_w)
            p.drawText(QRectF(left, rect.top() + 19.0, text_w, 16.0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), s_elided)
        else:
            p.setFont(self.f_title)
            p.setPen(text_primary)
            fm_t = QFontMetricsF(self.f_title)
            t_elided = fm_t.elidedText(self._title, Qt.TextElideMode.ElideRight, text_w)
            p.drawText(QRectF(left, rect.top(), text_w, rect.height()), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), t_elided)

        p.restore()

    def _draw_row(
        self,
        p: QPainter,
        rect: QRectF,
        action: Dict[str, Any],
        is_hover: bool,
        reserve_glyph_col: Optional[bool] = None,
        hover_t: Optional[float] = None,
    ) -> None:
        p.save()

        act_id = action.get("id", "")
        enabled = action.get("enabled", True)
        danger = action.get("danger", False)
        is_armed = (self._armed_action_id == act_id)
        accent_col = _theme_color("ACCENT_PRIMARY", COLOR_ACCENT)
        danger_col = _theme_color("STATUS_DANGER", COLOR_DANGER)
        text_primary = _theme_color("TEXT_PRIMARY", COLOR_TEXT_PRIMARY)
        text_muted = _theme_color("TEXT_MUTED", COLOR_TEXT_MUTED)

        is_petrol = bool(theme is not None and hasattr(theme, "active_bar_theme") and theme.active_bar_theme() == "petrol")
        eff_hover_t = float(hover_t) if hover_t is not None else (1.0 if is_hover else 0.0)
        eff_hover_t = max(0.0, min(1.0, eff_hover_t))

        # Background tinting
        if is_armed:
            path = rounded_path(rect, self.ROW_RADIUS)
            armed_bg = QColor(danger_col.red(), danger_col.green(), danger_col.blue(), 46 if is_petrol else COLOR_DANGER_ARMED_BG.alpha())
            p.fillPath(path, armed_bg)
            p.setPen(QPen(danger_col, 1.0))
            p.drawPath(path)
        elif eff_hover_t > 0.01 and enabled:
            path = rounded_path(rect, self.ROW_RADIUS)
            if danger:
                bg = QColor(danger_col.red(), danger_col.green(), danger_col.blue(), int(round((34 if is_petrol else 24) * eff_hover_t)))
                brd = QColor(danger_col.red(), danger_col.green(), danger_col.blue(), int(round((84 if is_petrol else 68) * eff_hover_t)))
                p.fillPath(path, bg)
                p.setPen(QPen(brd, 1.0))
                p.drawPath(path)
            elif is_petrol:
                hov_base = _theme_color("BG_SURFACE_HOVER_SOLID", QColor("#20444A"))
                brd_base = _theme_color("BORDER_HAIRLINE", QColor("#315057"))
                bg = QColor(hov_base.red(), hov_base.green(), hov_base.blue(), int(round(255 * eff_hover_t)))
                brd = QColor(brd_base.red(), brd_base.green(), brd_base.blue(), int(round(255 * eff_hover_t)))
                p.fillPath(path, bg)
                p.setPen(QPen(brd, 1.0))
                p.drawPath(path)
            else:
                bg = QColor(COLOR_ROW_HOVER.red(), COLOR_ROW_HOVER.green(), COLOR_ROW_HOVER.blue(), int(round(COLOR_ROW_HOVER.alpha() * eff_hover_t)))
                brd = QColor(COLOR_ROW_HOVER_BORDER.red(), COLOR_ROW_HOVER_BORDER.green(), COLOR_ROW_HOVER_BORDER.blue(), int(round(COLOR_ROW_HOVER_BORDER.alpha() * eff_hover_t)))
                p.fillPath(path, bg)
                p.setPen(QPen(brd, 1.0))
                p.drawPath(path)
                p.setPen(QPen(QColor(255, 255, 255, int(round(22 * eff_hover_t))), 1.0))
                p.drawLine(
                    QPointF(rect.left() + self.ROW_RADIUS, rect.top() + 1.0),
                    QPointF(rect.right() - self.ROW_RADIUS, rect.top() + 1.0),
                )

            if is_hover and self._focus_via_kbd:
                # UI_SPEC_v1 keyboard focus ring: 2 px #6EA8FE (or danger) frame
                focus_col = danger_col if danger else accent_col
                p.setPen(QPen(focus_col, 2.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(rounded_path(rect.adjusted(1.0, 1.0, -1.0, -1.0), max(1.0, self.ROW_RADIUS - 1.0)))
            else:
                bar_base = danger_col if danger else accent_col
                bar_color = QColor(bar_base.red(), bar_base.green(), bar_base.blue(), int(round(255 * eff_hover_t)))
                bar_h = min(14.0, max(8.0, rect.height() - 14.0))
                bar_y = rect.center().y() - bar_h / 2.0
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(bar_color)
                p.drawRoundedRect(QRectF(rect.left() + 2.0, bar_y, 2.5, bar_h), 1.25, 1.25)

        # Content geometry
        inset_x = rect.left() + 9.0
        cy = rect.center().y()
        glyph = action.get("icon")
        if reserve_glyph_col is None:
            reserve_glyph_col = self._has_any_row_glyph()

        # Color resolution
        if not enabled:
            fg_color = COLOR_TEXT_DISABLED
        elif is_armed or danger:
            fg_color = danger_col
        else:
            fg_color = text_primary

        # Glyph drawing (uniform 24px icon gutter across rows when any row has an icon)
        if glyph:
            glyph_rect = QRectF(inset_x, cy - 8.0, 16.0, 16.0)
            glyph_color = accent_col if (is_hover and enabled and not is_armed and not danger) else fg_color
            draw_line_glyph(p, str(glyph), glyph_rect, glyph_color)
            inset_x += 24.0
        elif reserve_glyph_col:
            inset_x += 24.0

        # Text resolution
        p.setFont(self.f_row)
        p.setPen(fg_color)

        if is_armed:
            row_text = "Onaylamak için tekrar tıkla"
        else:
            row_text = action.get("text", "")

        fm = QFontMetricsF(self.f_row)
        hint_text = str(action.get("hint") or "").strip() or str(action.get("shortcut") or "").strip()
        # Sebep zaten başlığın alt satırında yazıyorsa tekrar etme (eylem metni kesilmesin)
        if hint_text and hint_text == str(self._subtitle or "").strip():
            hint_text = ""

        # Indicator resolution: submenu arrow, radio (10px outer + 5px inner), or checkmark
        has_submenu = bool(action.get("submenu"))
        is_radio = bool(action.get("group"))
        is_checked = bool(action.get("checked"))
        indicator_w = 20.0 if (has_submenu or is_radio or is_checked) else 0.0
        indicator_color = accent_col if (enabled and not is_armed and not danger) else fg_color

        if has_submenu:
            arrow_rect = QRectF(rect.right() - 18.0, cy - 8.0, 16.0, 16.0)
            draw_line_glyph(p, "arrow_right", arrow_rect, indicator_color if is_hover else text_muted, pen_width=1.4)
        elif is_radio:
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rcx = rect.right() - 14.0
            ring_col = indicator_color if is_checked else (text_muted if enabled else COLOR_TEXT_DISABLED)
            p.setPen(QPen(ring_col, 1.3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(rcx, cy), 5.0, 5.0)
            if is_checked:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(indicator_color)
                p.drawEllipse(QPointF(rcx, cy), 2.5, 2.5)
            p.restore()
        elif is_checked:
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = QPen(indicator_color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            cx = rect.right() - 14.0
            p.drawLine(QPointF(cx - 4.5, cy), QPointF(cx - 1.5, cy + 3.0))
            p.drawLine(QPointF(cx - 1.5, cy + 3.0), QPointF(cx + 4.5, cy - 3.5))
            p.restore()

        avail_w = rect.right() - 9.0 - indicator_w - inset_x

        if hint_text:
            p.setFont(self.f_hint)
            fm_h = QFontMetricsF(self.f_hint)
            hint_w = fm_h.horizontalAdvance(hint_text)
            hint_rect = QRectF(rect.right() - 8.0 - indicator_w - hint_w, rect.top(), hint_w, rect.height())
            p.setPen(text_muted)
            p.drawText(hint_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), hint_text)
            avail_w -= (hint_w + 8.0)
            p.setFont(self.f_row)
            p.setPen(fg_color)

        elided = fm.elidedText(row_text, Qt.TextElideMode.ElideRight, max(0.0, avail_w))
        text_rect = QRectF(inset_x, rect.top(), max(0.0, avail_w), rect.height())
        p.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)

        p.restore()
