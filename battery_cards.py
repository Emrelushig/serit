"""battery_cards.py - Battery cards rendering and charging shimmer effects.

Provides:
- draw_charging_shimmer: Fluid left-to-right filling shimmer effect when AC connected (is_charging == True).
- draw_battery_bar: 12px battery bar renderer with track, fill, and charging shimmer.
- Re-exports from battery_panel for full backward/forward compatibility.
"""
from __future__ import annotations

import time
from typing import Any, Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
)

import panel_style as ps


def draw_charging_shimmer(
    p: QPainter,
    rect: QRectF,
    radius: float = 0.0,
    is_charging: bool = True,
    phase: Optional[float] = None,
    path: Optional[QPainterPath] = None,
    color: Optional[QColor] = None,
) -> None:
    """Pil AC gücüne bağlıyken (is_charging == True) pil çubuğu veya ikonu üzerinde soldan sağa hafif bir dolum ışıltısı efekti çizer.

    Args:
        p: Hedef QPainter.
        rect: Efektin çizileceği sınır dikdörtgeni (bar veya ikon dolgusu).
        radius: Köşe yuvarlama yarıçapı.
        is_charging: Şarj durumu bayrağı (True ise ışıltı çizilir).
        phase: 0.0 - 1.0 arası döngü evresi (None ise zamana göre akar).
        path: İsteğe bağlı özel kırpma yolu (örn. şimşek ikonu).
        color: Işıltı vurgu rengi (varsayılan: yarı saydam beyaz).
    """
    if not is_charging:
        return
    if rect.width() <= 0.0 or rect.height() <= 0.0:
        return

    # Evre hesaplama (0.0 -> 1.0 soldan sağa akıcı dolum dalgası)
    if phase is None:
        import os
        if os.environ.get("SERIT_TEST") == "1":
            cur_phase = 0.5
        else:
            t = time.time()
            # ~1.6 saniyede bir tam tur atan akıcı dolum periyodu
            cur_phase = (t * 0.625) % 1.0
    else:
        cur_phase = max(0.0, min(1.0, float(phase)))

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Kırpma alanı (path veya yuvarlatılmış dikdörtgen)
    if path is not None and not path.isEmpty():
        p.setClipPath(path)
    elif radius > 0.0:
        cp = QPainterPath()
        cp.addRoundedRect(rect, radius, radius)
        p.setClipPath(cp)
    else:
        p.setClipRect(rect)

    # 1. Taban dolum ışıltısı: soldan sağa hafif aydınlanma gradyanı
    base_grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.top())
    base_col = color if color is not None else QColor(255, 255, 255)
    c_left = QColor(base_col.red(), base_col.green(), base_col.blue(), 12)
    c_mid = QColor(base_col.red(), base_col.green(), base_col.blue(), 35)
    c_right = QColor(base_col.red(), base_col.green(), base_col.blue(), 20)
    base_grad.setColorAt(0.0, c_left)
    base_grad.setColorAt(0.7, c_mid)
    base_grad.setColorAt(1.0, c_right)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(base_grad)
    p.drawRect(rect)

    # 2. Akıcı hareketli ışıltı bandı (soldan sağa dalga)
    # Band genişliği: alanın ~%40'ı, en az 10 px
    band_w = max(10.0, rect.width() * 0.40)
    # Soldan girip sağdan çıkacak şekilde merkez hesabı
    center_x = (rect.left() - band_w / 2.0) + (rect.width() + band_w) * cur_phase

    shimmer_grad = QLinearGradient(center_x - band_w / 2.0, rect.top(), center_x + band_w / 2.0, rect.top())
    c_transparent = QColor(base_col.red(), base_col.green(), base_col.blue(), 0)
    c_peak = QColor(base_col.red(), base_col.green(), base_col.blue(), 105)

    shimmer_grad.setColorAt(0.0, c_transparent)
    shimmer_grad.setColorAt(0.5, c_peak)
    shimmer_grad.setColorAt(1.0, c_transparent)

    p.setBrush(shimmer_grad)
    p.drawRect(rect)

    p.restore()


def draw_battery_bar(
    p: QPainter,
    rect: QRectF,
    percent: Optional[float],
    is_charging: bool = False,
    charging: Optional[bool] = None,
    phase: Optional[float] = None,
    radius: float = 6.0,
    col: Optional[QColor] = None,
) -> QRectF:
    """12 px pil çubuğu rayını, seviye dolgusunu ve şarjdayken soldan sağa ışıltı efektini çizer."""
    if charging is not None:
        is_charging = charging

    pct = max(0.0, min(100.0, float(percent))) if percent is not None else 0.0

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ps.TRACK)
    p.drawRoundedRect(rect, radius, radius)

    fill_rect = QRectF(rect.left(), rect.top(), 0.0, rect.height())
    if pct > 0.0:
        fw = max(radius * 2.0, rect.width() * pct / 100.0)
        fill_rect = QRectF(rect.left(), rect.top(), fw, rect.height())
        bar_col = col if col is not None else QColor(ps.OK if is_charging else ps.TEXT)
        p.setBrush(bar_col)
        p.drawRoundedRect(fill_rect, radius, radius)

        if is_charging:
            draw_charging_shimmer(p, fill_rect, radius=radius, is_charging=True, phase=phase)
    elif is_charging:
        # Seviye 0 veya bilinmiyor ama şarjda
        draw_charging_shimmer(p, rect, radius=radius, is_charging=True, phase=phase)

    p.restore()
    return fill_rect


def __getattr__(name: str) -> Any:
    """Lazy re-export from battery_panel to provide full module compatibility."""
    import battery_panel
    return getattr(battery_panel, name)
