"""mini_calendar_panel.py — Üst şerit saat/tarih tıklanınca açılan kompakt ay takvimi paneli.

Özellikler:
  * Yalnızca ay takvimi ızgarası (etkinlik / yapılacaklar listesi YOK).
  * ``panel_style.PopoverBase`` altyapısı ve yön sözleşmesiyle üst şeritten aşağı doğru açılır.
  * Başlıkta Türkçe ``Ay Yıl`` (ör. ``Kasım 2026``), önceki/sonraki ay okları,
    ``Pzt–Paz`` sütun başlıkları, bugün için nane (``#66F0BC``) vurgulu daire.
  * Esc veya panel dışına tıklama ile kapanır.
  * İşletim sistemi locale'inden bağımsız sabit Türkçe ay/gün tabloları kullanır.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
import sys
from typing import Callable, Dict, List, Optional, Tuple, Union

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

_APP_DIR = str(Path(__file__).resolve().parent)
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

import panel_style as ps  # noqa: E402
import theme  # noqa: E402

try:
    import winapi  # noqa: E402
except Exception:
    winapi = None


TR_MONTHS_FULL: Tuple[str, ...] = (
    "",
    "Ocak",
    "Şubat",
    "Mart",
    "Nisan",
    "Mayıs",
    "Haziran",
    "Temmuz",
    "Ağustos",
    "Eylül",
    "Ekim",
    "Kasım",
    "Aralık",
)

TR_WEEKDAYS_SHORT: Tuple[str, ...] = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")


def format_month_year(year: int, month: int) -> str:
    """Locale'den bağımsız Türkçe ay ve yıl başlığı: ``Kasım 2026``."""
    m_name = TR_MONTHS_FULL[month] if 1 <= month <= 12 else str(month)
    return f"{m_name} {int(year)}"


def build_month_grid(year: int, month: int) -> List[dt.date]:
    """Pazartesi başlangıçlı 6x7 (42 hücre) ay takvimi ızgarası üretir."""
    first = dt.date(int(year), int(month), 1)
    start = first - dt.timedelta(days=first.weekday())
    return [start + dt.timedelta(days=i) for i in range(42)]


def _shift_month(year: int, month: int, delta: int) -> Tuple[int, int]:
    idx = (int(year) * 12 + (int(month) - 1)) + int(delta)
    new_y, new_m0 = divmod(idx, 12)
    return max(1, min(9999, new_y)), new_m0 + 1


def _calendar_palette(bar_theme: str) -> Dict[str, QColor]:
    """Aktif bar temasına (varsayılan 'petrol') uyumlu opak takvim paneli renkleri."""
    norm = theme.normalize_bar_theme(bar_theme) if bar_theme else "petrol"
    if norm == "petrol":
        return {
            "bg": theme.color("BG_PANEL_OPAQUE", "petrol"),           # #102C32
            "border": theme.color("BORDER_HAIRLINE", "petrol"),       # #315057
            "specular": QColor(102, 240, 188, 38),                    # ince nane üst parlama
            "divider": QColor(0x31, 0x50, 0x57, 165),
            "btn_bg": QColor(0x20, 0x44, 0x4A, 150),
            "btn_hover": theme.color("BG_SURFACE_HOVER_SOLID", "petrol"),  # #20444A
            "btn_press": theme.color("BG_SURFACE_PRESS_SOLID", "petrol"),  # #2C555A
            "btn_border": QColor(0x31, 0x50, 0x57, 220),
            "text_primary": theme.color("TEXT_PRIMARY", "petrol"),    # #E8F4F1
            "text_secondary": theme.color("TEXT_SECONDARY", "petrol"),  # #A7C1BB
            "text_other_month": QColor(0x72, 0x95, 0x8D, 145),        # soluk komşu ay
            "accent_today": theme.color("ACCENT_PRIMARY", "petrol"),  # #66F0BC nane
            "today_text": QColor("#0B2227"),                          # yüksek kontrastlı koyu petrol
            "day_hover": theme.color("BG_SURFACE_ELEVATED", "petrol"),  # #20444A
        }

    bg = theme.color("BG_PANEL_OPAQUE", norm)
    is_dark = bg.lightness() < 128
    accent = theme.color("ACCENT_PRIMARY", norm)
    text_pri = theme.color("TEXT_PRIMARY", norm)
    text_sec = theme.color("TEXT_SECONDARY", norm)
    muted = QColor(text_sec)
    muted.setAlpha(120)
    border = theme.color("BORDER_HAIRLINE", norm)
    divider = QColor(border)
    divider.setAlpha(160)
    hover_col = theme.color("BG_SURFACE_HOVER_SOLID", norm)
    press_col = theme.color("BG_SURFACE_PRESS_SOLID", norm)
    btn_bg = QColor(hover_col)
    btn_bg.setAlpha(120)
    today_txt = QColor("#0B2227") if accent.lightness() >= 140 else QColor("#FFFFFF")
    return {
        "bg": bg,
        "border": border,
        "specular": QColor(255, 255, 255, 40 if is_dark else 90),
        "divider": divider,
        "btn_bg": btn_bg,
        "btn_hover": hover_col,
        "btn_press": press_col,
        "btn_border": border,
        "text_primary": text_pri,
        "text_secondary": text_sec,
        "text_other_month": muted,
        "accent_today": accent,
        "today_text": today_txt,
        "day_hover": hover_col,
    }


def _draw_chevron(p: QPainter, rect: QRectF, direction: int, color: QColor) -> None:
    """Önceki (-1) / sonraki (+1) ay vektör ok ikonu."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    cx, cy = rect.center().x(), rect.center().y()
    dx = 2.6 * (1.0 if direction > 0 else -1.0)
    dy = 4.5
    path = QPainterPath()
    path.moveTo(cx - dx * 0.6, cy - dy)
    path.lineTo(cx + dx * 0.9, cy)
    path.lineTo(cx - dx * 0.6, cy + dy)
    p.drawPath(path)
    p.restore()


class MiniCalendarPanel(ps.PopoverBase):
    """Üst şerit saat/tarih için kompakt, sade ay takvimi paneli (yalnız ızgara)."""

    WIDTH: int = 280
    RADIUS: float = float(ps.R_PANEL)
    PAD: float = float(ps.PAD)
    HEADER_H: float = float(ps.HEADER_H)
    NAV_BTN_SZ: float = 28.0
    NAV_BTN_GAP: float = 6.0
    DIVIDER_GAP: float = 12.0
    WEEKDAY_H: float = 22.0
    WEEKDAY_GRID_GAP: float = 4.0
    CELL_H: float = 32.0
    TODAY_CIRCLE_D: float = 28.0
    GRID_ROWS: int = 6

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        bar_theme: str = "petrol",
        now_fn: Optional[Callable[[], dt.datetime]] = None,
    ) -> None:
        super().__init__(
            parent,
            activate_on_show=True,
            outside_click_close=True,
            recently_closed_ms=300.0,
        )
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._bar_theme: str = theme.normalize_bar_theme(bar_theme) if bar_theme else "petrol"
        self._now_fn: Callable[[], dt.datetime] = now_fn or dt.datetime.now
        self._today: dt.date = self._now_fn().date()
        self._view_year: int = self._today.year
        self._view_month: int = self._today.month

        # Hit dikdörtgenleri ve etkileşim durumu
        self._rect_prev: QRectF = QRectF()
        self._rect_next: QRectF = QRectF()
        self._rect_title: QRectF = QRectF()
        self._cell_rects: Dict[dt.date, QRectF] = {}
        self._hover_target: Optional[str] = None
        self._pressed_target: Optional[str] = None
        self._hover_date: Optional[dt.date] = None

        self.resize(self.WIDTH, self.compute_height())
        self._rebuild_geometry()

    # ------------------------------------------------------------------ özellikler & durum
    @property
    def bar_theme(self) -> str:
        return self._bar_theme

    @property
    def today(self) -> dt.date:
        return self._today

    @property
    def view_year(self) -> int:
        return self._view_year

    @property
    def view_month(self) -> int:
        return self._view_month

    def header_title(self) -> str:
        return format_month_year(self._view_year, self._view_month)

    def grid_dates(self) -> List[dt.date]:
        return build_month_grid(self._view_year, self._view_month)

    def set_bar_theme(self, bar_theme: Optional[str]) -> None:
        norm = theme.normalize_bar_theme(bar_theme) if bar_theme else "petrol"
        if norm != self._bar_theme:
            self._bar_theme = norm
            self.update()

    def set_month(self, year: int, month: int) -> None:
        y = max(1, min(9999, int(year)))
        m = max(1, min(12, int(month)))
        if (y, m) != (self._view_year, self._view_month):
            self._view_year = y
            self._view_month = m
            self._hover_date = None
            self._rebuild_geometry()
            self.update()

    def prev_month(self) -> None:
        y, m = _shift_month(self._view_year, self._view_month, -1)
        self.set_month(y, m)

    def next_month(self) -> None:
        y, m = _shift_month(self._view_year, self._view_month, +1)
        self.set_month(y, m)

    def go_to_today(self) -> None:
        self._today = self._now_fn().date()
        self.set_month(self._today.year, self._today.month)

    # ------------------------------------------------------------------ geometri & açılış
    def compute_height(self) -> int:
        total = (
            self.PAD
            + self.HEADER_H
            + self.DIVIDER_GAP
            + self.WEEKDAY_H
            + self.WEEKDAY_GRID_GAP
            + self.GRID_ROWS * self.CELL_H
            + self.PAD
        )
        return int(round(total))

    def _rebuild_geometry(self) -> None:
        pad = self.PAD
        cw = float(self.WIDTH) - 2.0 * pad
        hdr_cy = pad + self.HEADER_H / 2.0
        btn_sz = self.NAV_BTN_SZ
        btn_y = hdr_cy - btn_sz / 2.0

        next_x = pad + cw - btn_sz
        prev_x = next_x - self.NAV_BTN_GAP - btn_sz
        self._rect_next = QRectF(next_x, btn_y, btn_sz, btn_sz)
        self._rect_prev = QRectF(prev_x, btn_y, btn_sz, btn_sz)
        self._rect_title = QRectF(pad, pad, max(10.0, prev_x - 8.0 - pad), self.HEADER_H)

        grid_top = pad + self.HEADER_H + self.DIVIDER_GAP + self.WEEKDAY_H + self.WEEKDAY_GRID_GAP
        col_w = cw / 7.0
        cells: Dict[dt.date, QRectF] = {}
        for idx, d in enumerate(self.grid_dates()):
            row, col = divmod(idx, 7)
            cells[d] = QRectF(pad + col * col_w, grid_top + row * self.CELL_H, col_w, self.CELL_H)
        self._cell_rects = cells

    def _target_pos(self) -> QPoint:
        return ps.compute_anchor_pos(
            self._anchor_global,
            self.width(),
            self.height(),
            direction=ps.DIR_AUTO,
            gap=ps.ANCHOR_GAP,
            margin=8,
            align="center",
            fallback=QPoint(int(self.x()), int(self.y())),
        )

    def show_for(
        self,
        anchor_global: Optional[Union[QRectF, QPoint, QPointF]] = None,
        *,
        bar_theme: Optional[str] = None,
        switch_from_x: Optional[int] = None,
    ) -> None:
        if bar_theme:
            self._bar_theme = theme.normalize_bar_theme(bar_theme)
        self._anchor_global = ps._anchor_rect(anchor_global)
        self._today = self._now_fn().date()
        self._view_year = self._today.year
        self._view_month = self._today.month
        self._hover_target = None
        self._pressed_target = None
        self._hover_date = None

        h = self.compute_height()
        self.resize(self.WIDTH, h)
        self._rebuild_geometry()

        if winapi is not None and hasattr(winapi, "set_round_region"):
            try:
                dpr = 1.0
                if self._anchor_global is not None:
                    scr = QGuiApplication.screenAt(self._anchor_global.center().toPoint()) or QGuiApplication.primaryScreen()
                    if scr is not None:
                        dpr = float(scr.devicePixelRatio())
                winapi.set_round_region(int(self.winId()), self.width(), self.height(), int(self.RADIUS), dpr)
            except Exception:
                pass

        self._animate_in(switch_from_x)
        self.update()

    # ------------------------------------------------------------------ boyama (Saf QPainter)
    def paint_panel(self, p: QPainter, width: int, height: int) -> None:
        pal = _calendar_palette(self._bar_theme)
        rect = QRectF(0.0, 0.0, float(width), float(height))
        pad = self.PAD
        cw = float(width) - 2.0 * pad

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # 1. Opak panel gövdesi + ince kenar + 1px üst parlama
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(pal["bg"])
        p.drawPath(ps.rounded(rect, self.RADIUS))

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(pal["border"], 1.0))
        p.drawPath(ps.rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), self.RADIUS - 0.5))

        p.setPen(QPen(pal["specular"], 1.0))
        p.drawLine(
            QPointF(rect.left() + self.RADIUS, rect.top() + 1.0),
            QPointF(rect.right() - self.RADIUS, rect.top() + 1.0),
        )

        # 2. Başlık: "Kasım 2026" + önceki/sonraki ay okları
        f_title = ps.font(15.0, QFont.Weight.DemiBold)
        p.setFont(f_title)
        title_is_other = (self._view_year, self._view_month) != (self._today.year, self._today.month)
        p.setPen(pal["accent_today"] if (title_is_other and self._hover_target == "title") else pal["text_primary"])
        p.drawText(self._rect_title, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.header_title())

        for key, btn_rect, direction in (("prev", self._rect_prev, -1), ("next", self._rect_next, +1)):
            is_press = self._pressed_target == key
            is_hover = self._hover_target == key
            bg_col = pal["btn_press"] if is_press else (pal["btn_hover"] if is_hover else pal["btn_bg"])
            p.setPen(QPen(pal["btn_border"], 1.0))
            p.setBrush(bg_col)
            p.drawPath(ps.rounded(btn_rect.adjusted(0.5, 0.5, -0.5, -0.5), float(ps.R_BUTTON)))
            arrow_col = pal["text_primary"] if (is_hover or is_press) else pal["text_secondary"]
            _draw_chevron(p, btn_rect, direction, arrow_col)

        # 3. Başlık altı ince ayırıcı
        div_y = pad + self.HEADER_H + self.DIVIDER_GAP / 2.0
        p.setPen(QPen(pal["divider"], 1.0))
        p.drawLine(QPointF(pad, div_y), QPointF(pad + cw, div_y))

        # 4. Hafta günü başlıkları (Pzt–Paz)
        wk_y = pad + self.HEADER_H + self.DIVIDER_GAP
        col_w = cw / 7.0
        f_wk = ps.font(11.0, QFont.Weight.DemiBold)
        p.setFont(f_wk)
        p.setPen(pal["text_secondary"])
        for col, label in enumerate(TR_WEEKDAYS_SHORT):
            wk_rect = QRectF(pad + col * col_w, wk_y, col_w, self.WEEKDAY_H)
            p.drawText(wk_rect, Qt.AlignmentFlag.AlignCenter, label)

        # 5. 6x7 gün ızgarası
        f_day = ps.font(12.5, QFont.Weight.Medium, tabular=True)
        f_today = ps.font(12.5, QFont.Weight.Bold, tabular=True)
        circle_r = self.TODAY_CIRCLE_D / 2.0

        for d, cell_rect in self._cell_rects.items():
            in_month = (d.year == self._view_year and d.month == self._view_month)
            is_today = (d == self._today)
            is_hover = (d == self._hover_date) and not is_today

            if is_today:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pal["accent_today"])
                p.drawEllipse(cell_rect.center(), circle_r, circle_r)
                p.setFont(f_today)
                p.setPen(pal["today_text"])
            else:
                if is_hover:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(pal["day_hover"])
                    p.drawEllipse(cell_rect.center(), circle_r, circle_r)
                p.setFont(f_day)
                p.setPen(pal["text_primary"] if in_month else pal["text_other_month"])

            p.drawText(cell_rect, Qt.AlignmentFlag.AlignCenter, str(d.day))

        p.restore()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            self.paint_panel(p, self.width(), self.height())
        finally:
            p.end()

    def render_to_image(self, dpr: float = 1.0) -> QImage:
        d = max(0.5, float(dpr))
        w = max(1, int(self.width()))
        h = max(1, int(self.height()))
        img = QImage(
            max(1, int(round(w * d))),
            max(1, int(round(h * d))),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(d)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        try:
            self.paint_panel(p, w, h)
        finally:
            p.end()
        return img

    # ------------------------------------------------------------------ fare & klavye olayları
    def _hit_target(self, pos: QPointF) -> Tuple[Optional[str], Optional[dt.date]]:
        if self._rect_prev.contains(pos):
            return "prev", None
        if self._rect_next.contains(pos):
            return "next", None
        if self._rect_title.contains(pos):
            return "title", None
        for d, r in self._cell_rects.items():
            if r.contains(pos):
                return None, d
        return None, None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        tgt, h_date = self._hit_target(event.position())
        title_clickable = (self._view_year, self._view_month) != (self._today.year, self._today.month)
        hand = tgt in ("prev", "next") or (tgt == "title" and title_clickable)
        self._set_hand_cursor(hand)
        if tgt != self._hover_target or h_date != self._hover_date:
            self._hover_target = tgt
            self._hover_date = h_date
            self.update()
        event.accept()

    def leaveEvent(self, event) -> None:
        if self._hover_target is not None or self._hover_date is not None or self._pressed_target is not None:
            self._hover_target = None
            self._hover_date = None
            self._pressed_target = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            tgt, _d = self._hit_target(event.position())
            if tgt in ("prev", "next", "title"):
                self._pressed_target = tgt
                self.update()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pressed = self._pressed_target
            self._pressed_target = None
            tgt, _d = self._hit_target(event.position())
            if pressed == "prev" and tgt == "prev":
                self.prev_month()
            elif pressed == "next" and tgt == "next":
                self.next_month()
            elif pressed == "title" and tgt == "title":
                self.go_to_today()
            else:
                self.update()
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        k = event.key()
        if k in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self.prev_month()
            event.accept()
            return
        if k in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
            self.next_month()
            event.accept()
            return
        if k in (Qt.Key.Key_Home, Qt.Key.Key_T):
            self.go_to_today()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_closed(self) -> None:
        self._hover_target = None
        self._pressed_target = None
        self._hover_date = None


__all__ = [
    "MiniCalendarPanel",
    "TR_MONTHS_FULL",
    "TR_WEEKDAYS_SHORT",
    "build_month_grid",
    "format_month_year",
]
