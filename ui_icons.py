"""Şerit 2.0 ortak monokrom vektör ikon çekirdeği.

Tüm paneller (Kontrol Merkezi, Komut Merkezi, Önizleme kartları, Alt Şerit)
tekrarlayan inline ikon çizimleri yerine buradaki tek tip 1.35–1.45px çizgisel
monokrom ikon yardımcılarını kullanır.
"""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen


def draw_wifi(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.save()
    p.setPen(QPen(color, 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    base_y = c.y() + r * 0.44
    for frac in (1.0, 0.65, 0.33):
        rad = r * frac
        p.drawArc(QRectF(c.x() - rad, base_y - rad, rad * 2.0, rad * 2.0), 45 * 16, 90 * 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(c.x(), base_y + 0.5), 1.3, 1.3)
    p.restore()


def draw_bluetooth(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.save()
    p.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    cx, cy = c.x(), c.y()
    h = r * 0.86
    w = r * 0.46
    path = QPainterPath()
    path.moveTo(cx - w * 0.72, cy - h * 0.38)
    path.lineTo(cx + w, cy + h * 0.44)
    path.lineTo(cx, cy + h)
    path.lineTo(cx, cy - h)
    path.lineTo(cx + w, cy - h * 0.44)
    path.lineTo(cx - w * 0.72, cy + h * 0.38)
    p.drawPath(path)
    p.restore()


def draw_moon(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.save()
    outer = QPainterPath()
    outer.addEllipse(c, r * 0.76, r * 0.76)
    cut = QPainterPath()
    cut.addEllipse(QPointF(c.x() + r * 0.35, c.y() - r * 0.25), r * 0.64, r * 0.64)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(outer.subtracted(cut))
    p.restore()


def draw_sun(p: QPainter, c: QPointF, r: float, level_frac: float, color: QColor) -> None:
    p.save()
    core_r = r * 0.36
    ray_in = core_r + 1.8
    ray_out = ray_in + r * (0.20 + 0.14 * max(0.0, min(1.0, float(level_frac))))
    p.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(c, core_r, core_r)
    for i in range(8):
        ang = i * (math.pi / 4.0)
        p.drawLine(
            QPointF(c.x() + math.cos(ang) * ray_in, c.y() + math.sin(ang) * ray_in),
            QPointF(c.x() + math.cos(ang) * ray_out, c.y() + math.sin(ang) * ray_out),
        )
    p.restore()


def draw_speaker(
    p: QPainter,
    c: QPointF,
    r: float,
    level: int,
    muted: bool,
    color: QColor,
    danger_color: Optional[QColor] = None,
) -> None:
    p.save()
    cx, cy = c.x() - 1.5, c.y()
    body = QPainterPath()
    body.moveTo(cx - r * 0.60, cy - r * 0.26)
    body.lineTo(cx - r * 0.22, cy - r * 0.26)
    body.lineTo(cx + r * 0.18, cy - r * 0.64)
    body.lineTo(cx + r * 0.18, cy + r * 0.64)
    body.lineTo(cx - r * 0.22, cy + r * 0.26)
    body.lineTo(cx - r * 0.60, cy + r * 0.26)
    body.closeSubpath()
    p.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(body)

    dcol = danger_color if danger_color is not None else QColor("#FF453A")
    if muted or level <= 0:
        p.setPen(QPen(dcol, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx + r * 0.38, cy - r * 0.28), QPointF(cx + r * 0.86, cy + r * 0.28))
        p.drawLine(QPointF(cx + r * 0.86, cy - r * 0.28), QPointF(cx + r * 0.38, cy + r * 0.28))
    else:
        p.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        waves = 2 if level >= 45 else 1
        for i in range(waves):
            wr = r * (0.42 + i * 0.32)
            p.drawArc(QRectF(cx + r * 0.14 - wr * 0.5, cy - wr, wr * 1.4, wr * 2.0), -42 * 16, 84 * 16)
    p.restore()


def draw_mic(
    p: QPainter,
    c: QPointF,
    r: float,
    muted: bool,
    color: QColor,
    danger_color: Optional[QColor] = None,
) -> None:
    p.save()
    cx, cy = c.x(), c.y()
    p.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    # Kapsül gövde
    cap = QRectF(cx - r * 0.26, cy - r * 0.72, r * 0.52, r * 0.84)
    p.drawRoundedRect(cap, r * 0.26, r * 0.26)
    # Çatal yay + ayak
    p.drawArc(QRectF(cx - r * 0.48, cy - r * 0.44, r * 0.96, r * 0.82), 180 * 16, 180 * 16)
    p.drawLine(QPointF(cx, cy + r * 0.38), QPointF(cx, cy + r * 0.74))
    p.drawLine(QPointF(cx - r * 0.30, cy + r * 0.74), QPointF(cx + r * 0.30, cy + r * 0.74))

    if muted:
        dcol = danger_color if danger_color is not None else QColor("#FF453A")
        p.setPen(QPen(dcol, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx - r * 0.62, cy - r * 0.62), QPointF(cx + r * 0.62, cy + r * 0.62))
    p.restore()


def draw_gear(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.save()
    p.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(c, r * 0.32, r * 0.32)
    p.drawEllipse(c, r * 0.66, r * 0.66)
    for i in range(6):
        ang = i * (math.pi / 3.0)
        p.drawLine(
            QPointF(c.x() + math.cos(ang) * r * 0.66, c.y() + math.sin(ang) * r * 0.66),
            QPointF(c.x() + math.cos(ang) * r * 0.92, c.y() + math.sin(ang) * r * 0.92),
        )
    p.restore()


def draw_lock(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.save()
    cx, cy = c.x(), c.y()
    p.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    body = QRectF(cx - r * 0.56, cy - r * 0.08, r * 1.12, r * 0.80)
    p.drawRoundedRect(body, 1.8, 1.8)
    p.drawArc(QRectF(cx - r * 0.34, cy - r * 0.72, r * 0.68, r * 0.84), 0 * 16, 180 * 16)
    p.drawLine(QPointF(cx - r * 0.34, cy - r * 0.30), QPointF(cx - r * 0.34, cy - r * 0.08))
    p.drawLine(QPointF(cx + r * 0.34, cy - r * 0.30), QPointF(cx + r * 0.34, cy - r * 0.08))
    p.restore()


def draw_close(p: QPainter, c: QPointF, half_len: float, color: QColor, width: float = 1.4) -> None:
    p.save()
    p.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(c.x() - half_len, c.y() - half_len), QPointF(c.x() + half_len, c.y() + half_len))
    p.drawLine(QPointF(c.x() + half_len, c.y() - half_len), QPointF(c.x() - half_len, c.y() + half_len))
    p.restore()


def draw_transport(p: QPainter, kind: str, c: QPointF, sz: float, color: QColor) -> None:
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    cx, cy = c.x(), c.y()
    if kind == "play":
        tri = QPainterPath()
        tri.moveTo(cx - sz * 0.30, cy - sz * 0.48)
        tri.lineTo(cx + sz * 0.50, cy)
        tri.lineTo(cx - sz * 0.30, cy + sz * 0.48)
        tri.closeSubpath()
        p.drawPath(tri)
    elif kind == "pause":
        bw = sz * 0.24
        bh = sz * 0.82
        p.drawRoundedRect(QRectF(cx - sz * 0.34, cy - bh / 2.0, bw, bh), 1.0, 1.0)
        p.drawRoundedRect(QRectF(cx + sz * 0.10, cy - bh / 2.0, bw, bh), 1.0, 1.0)
    elif kind == "prev":
        p.drawRect(QRectF(cx - sz * 0.50, cy - sz * 0.38, 1.6, sz * 0.76))
        tri = QPainterPath()
        tri.moveTo(cx + sz * 0.46, cy - sz * 0.40)
        tri.lineTo(cx - sz * 0.22, cy)
        tri.lineTo(cx + sz * 0.46, cy + sz * 0.40)
        tri.closeSubpath()
        p.drawPath(tri)
    elif kind == "next":
        p.drawRect(QRectF(cx + sz * 0.34, cy - sz * 0.38, 1.6, sz * 0.76))
        tri = QPainterPath()
        tri.moveTo(cx - sz * 0.46, cy - sz * 0.40)
        tri.lineTo(cx + sz * 0.22, cy)
        tri.lineTo(cx - sz * 0.46, cy + sz * 0.40)
        tri.closeSubpath()
        p.drawPath(tri)
    p.restore()


def draw_snap_left(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.save()
    box = QRectF(c.x() - r * 0.88, c.y() - r * 0.66, r * 1.76, r * 1.32)
    p.setPen(QPen(color, 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(box, 1.8, 1.8)
    p.drawLine(QPointF(box.center().x(), box.top()), QPointF(box.center().x(), box.bottom()))
    p.setPen(Qt.PenStyle.NoPen)
    fill = QColor(color)
    fill.setAlpha(min(255, int(color.alpha() * 0.38)))
    p.setBrush(fill)
    p.drawRoundedRect(QRectF(box.left() + 1.5, box.top() + 1.5, box.width() * 0.5 - 2.0, box.height() - 3.0), 1.0, 1.0)
    p.restore()


def draw_snap_right(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.save()
    box = QRectF(c.x() - r * 0.88, c.y() - r * 0.66, r * 1.76, r * 1.32)
    p.setPen(QPen(color, 1.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(box, 1.8, 1.8)
    p.drawLine(QPointF(box.center().x(), box.top()), QPointF(box.center().x(), box.bottom()))
    p.setPen(Qt.PenStyle.NoPen)
    fill = QColor(color)
    fill.setAlpha(min(255, int(color.alpha() * 0.38)))
    p.setBrush(fill)
    p.drawRoundedRect(QRectF(box.center().x() + 0.5, box.top() + 1.5, box.width() * 0.5 - 2.0, box.height() - 3.0), 1.0, 1.0)
    p.restore()


def draw_maximize(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.save()
    box = QRectF(c.x() - r * 0.68, c.y() - r * 0.62, r * 1.36, r * 1.24)
    p.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(box, 1.8, 1.8)
    p.restore()


def draw_battery(
    p: QPainter,
    rect: QRectF,
    fill_frac: float,
    frame_color: QColor,
    fill_color: QColor,
) -> None:
    p.save()
    p.setPen(QPen(frame_color, 1.1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect, 2.0, 2.0)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(frame_color)
    p.drawRect(QRectF(rect.right() + 0.8, rect.center().y() - 2.0, 1.8, 4.0))
    clamped = max(0.0, min(1.0, float(fill_frac)))
    p.setBrush(fill_color)
    p.drawRoundedRect(
        QRectF(rect.left() + 2.0, rect.top() + 2.0, max(2.0, (rect.width() - 4.0) * clamped), rect.height() - 4.0),
        1.0,
        1.0,
    )
    p.restore()


def draw_bell(
    p: QPainter,
    c: QPointF,
    r: float,
    color: QColor,
    *,
    slashed: bool = False,
) -> None:
    """Monokrom vektör bildirim zili ikonu (1.35px çizgi)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx, cy = c.x(), c.y()
    pen = QPen(color, 1.38, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    # Üst çan gövdesi (kubbe + hafif dışa açılan etek)
    top_y = cy - r * 0.72
    bot_y = cy + r * 0.44
    body_w = r * 0.56
    flare_w = r * 0.76
    path = QPainterPath()
    path.moveTo(cx - flare_w, bot_y)
    path.cubicTo(
        cx - body_w * 1.05, bot_y - r * 0.20,
        cx - body_w, cy - r * 0.10,
        cx - body_w, cy - r * 0.24,
    )
    path.cubicTo(
        cx - body_w, top_y,
        cx + body_w, top_y,
        cx + body_w, cy - r * 0.24,
    )
    path.cubicTo(
        cx + body_w, cy - r * 0.10,
        cx + body_w * 1.05, bot_y - r * 0.20,
        cx + flare_w, bot_y,
    )
    path.closeSubpath()
    p.drawPath(path)

    # Üst küçük halka/tepe noktası
    p.drawLine(QPointF(cx, top_y - r * 0.14), QPointF(cx, top_y + r * 0.02))

    # Alt tokmak yayı
    clapper = QRectF(cx - r * 0.22, bot_y - r * 0.12, r * 0.44, r * 0.42)
    p.drawArc(clapper, 200 * 16, 140 * 16)

    if slashed:
        p.setPen(QPen(QColor("#FF453A"), 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx - r * 0.66, cy - r * 0.66), QPointF(cx + r * 0.66, cy + r * 0.66))
    p.restore()
