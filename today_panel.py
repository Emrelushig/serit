"""Today Panel (v31): Weather Dashboard for Şerit.

Displays the live weather atmosphere hero card and 6-hour hourly trend curve
inside a single Apple/macOS Dynamic Edge flyout.
"""

from __future__ import annotations

import datetime as dt
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Union

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

# Package imports
serit_dir = str(Path(__file__).resolve().parent)
if serit_dir not in sys.path:
    sys.path.insert(0, serit_dir)

try:
    import panel_style
    import sources
    import theme
    import winapi
except ImportError:
    import panel_style  # type: ignore
    sources = None
    theme = None
    winapi = None


TR_DAYS_FULL: Dict[int, str] = {
    0: "Pazartesi",
    1: "Salı",
    2: "Çarşamba",
    3: "Perşembe",
    4: "Cuma",
    5: "Cumartesi",
    6: "Pazar",
}

TR_MONTHS_FULL: Dict[int, str] = {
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


def _log_err(scope: str, exc: Exception) -> None:
    if sources and hasattr(sources, "log_err"):
        sources.log_err(scope, exc)
    else:
        print(f"[today_panel:{scope}] {exc}", file=sys.stderr)


def build_hourly_spline(pts: List[QPointF]) -> QPainterPath:
    """Builds a smooth, monotone cubic Hermite / Catmull-Rom spline path through pts."""
    if not pts:
        return QPainterPath()
    path = QPainterPath(pts[0])
    n = len(pts)
    if n == 1:
        return path
    if n == 2:
        dx = (pts[1].x() - pts[0].x()) / 3.0
        path.cubicTo(
            QPointF(pts[0].x() + dx, pts[0].y()),
            QPointF(pts[1].x() - dx, pts[1].y()),
            pts[1],
        )
        return path

    slopes = [0.0] * n
    # Endpoints slopes
    dx0 = pts[1].x() - pts[0].x()
    slopes[0] = (pts[1].y() - pts[0].y()) / dx0 if dx0 != 0 else 0.0
    dx_last = pts[-1].x() - pts[-2].x()
    slopes[-1] = (pts[-1].y() - pts[-2].y()) / dx_last if dx_last != 0 else 0.0

    # Interior slopes: centered difference with local-extrema flattening to prevent overshoot
    for i in range(1, n - 1):
        dx_span = pts[i + 1].x() - pts[i - 1].x()
        dy_span = pts[i + 1].y() - pts[i - 1].y()
        slopes[i] = dy_span / dx_span if dx_span != 0 else 0.0
        dy_left = pts[i].y() - pts[i - 1].y()
        dy_right = pts[i + 1].y() - pts[i].y()
        if dy_left * dy_right <= 0:
            slopes[i] = 0.0

    # Build cubic Bezier segments
    for i in range(1, n):
        p0 = pts[i - 1]
        p1 = pts[i]
        dx_seg = (p1.x() - p0.x()) / 3.0
        cp1 = QPointF(p0.x() + dx_seg, p0.y() + slopes[i - 1] * dx_seg)
        cp2 = QPointF(p1.x() - dx_seg, p1.y() - slopes[i] * dx_seg)
        path.cubicTo(cp1, cp2, p1)

    return path


class TodayPanel(panel_style.PopoverBase):
    """v31 Günün Özeti (Hava Durumu) Paneli."""

    refresh_requested = Signal()

    WIDTH: int = int(panel_style.WIDTH["today"])
    RADIUS: float = panel_style.R_PANEL

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            activate_on_show=True,
            outside_click_close=False,
            recently_closed_ms=350.0,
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

        self._anchor_rect_global: Optional[QRectF] = None
        self._weather_data: Dict[str, Any] = {}
        self._city_name: str = "Aksaray"

        local_tz = getattr(sources, "LOCAL_TZ", dt.timezone(dt.timedelta(hours=3)))
        self.today: dt.date = dt.datetime.now(local_tz).date()

        self._now_override: Optional[dt.datetime] = None
        self._last_close_time: float = 0.0
        self._is_closing: bool = False

        # Hit bölgeleri
        self._rect_close: QRectF = QRectF()
        self._rect_refresh: QRectF = QRectF()

        # Önbellekler
        self._cached_hourly: List[Dict[str, Any]] = []

        # Hover durumları
        self._hover_close: bool = False
        self._hover_refresh: bool = False

        self.resize(self.WIDTH, self.compute_height())

    def _now(self) -> dt.datetime:
        if self._now_override is not None:
            return self._now_override
        local_tz = getattr(sources, "LOCAL_TZ", dt.timezone(dt.timedelta(hours=3)))
        return dt.datetime.now(local_tz)

    def _target_pos(self) -> QPoint:
        return panel_style.compute_anchor_pos(
            self._anchor_global,
            self.width(),
            self.height(),
            fallback=QPoint(int(self.x()), int(self.y())),
        )

    def _relayout_in_place(self) -> None:
        """Panel yüksekliğini ve konumunu titreme/yeniden-animasyon olmadan yerinde günceller."""
        new_h = self.compute_height()
        if self.height() != new_h or self.width() != self.WIDTH:
            self.resize(self.WIDTH, new_h)
            if self._anchor_global is not None and self.isVisible():
                self.move(self._target_pos())
        self.update()

    def show_for(
        self,
        anchor_global: Optional[Union[QRectF, Any]] = None,
        weather_data: Optional[Dict[str, Any]] = None,
        city: str = "Aksaray",
        switch_from_x: Optional[int] = None,
    ) -> None:
        try:
            self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
            self._anchor_rect_global = self._anchor_global
            self._weather_data = weather_data if isinstance(weather_data, dict) else {}
            self._city_name = str(city or "Aksaray")

            self.today = self._now().date()
            self._rebuild_cache()
            new_h = self.compute_height()
            self.resize(self.WIDTH, new_h)

            dpr = 1.0
            if self._anchor_global is not None:
                center_pt = self._anchor_global.center().toPoint()
                screen = QGuiApplication.screenAt(center_pt) or QGuiApplication.primaryScreen()
                if screen is not None:
                    dpr = screen.devicePixelRatio()
            hwnd = int(self.winId())
            if winapi and hasattr(winapi, "set_round_region"):
                try:
                    winapi.set_round_region(hwnd, self.width(), self.height(), int(panel_style.R_PANEL), dpr)
                except Exception:
                    pass

            self._animate_in(switch_from_x)
        except Exception as exc:
            _log_err("today_show_for", exc)

    def _rebuild_cache(self) -> None:
        """Hava durumu ve saatlik akış önbelleğini hazırlar."""
        now_dt = self._now()
        self.today = now_dt.date()

        wx = self._weather_data
        temp = sources._safe_float(wx.get("temp"), None) if sources else None
        icon = str(wx.get("icon") or "sun")

        # Saatlik akış (veri yoksa uydurma saatlik tahmin üretilmez)
        raw_hourly = wx.get("hourly") or []
        parsed_hourly: List[Dict[str, Any]] = []
        if isinstance(raw_hourly, list) and raw_hourly:
            for item in raw_hourly[:5]:
                if not isinstance(item, dict) or item.get("temp") is None:
                    continue
                t_str = str(item.get("time") or "")
                time_lbl = t_str[-5:] if len(t_str) >= 5 else t_str
                parsed_hourly.append({
                    "label": time_lbl,
                    "temp": round(float(item.get("temp") or 0.0)),
                    "icon": str(item.get("icon") or "cloud"),
                })
        if parsed_hourly:
            now_temp = round(temp) if temp is not None else parsed_hourly[0]["temp"]
            now_item = {"label": "Şimdi", "temp": now_temp, "icon": icon}
            self._cached_hourly = [now_item] + parsed_hourly[:5]
        elif temp is not None:
            self._cached_hourly = [{"label": "Şimdi", "temp": round(temp), "icon": icon}]
        else:
            self._cached_hourly = []

    def compute_height(self) -> int:
        pad = panel_style.PAD
        gap = panel_style.GAP
        h = pad + panel_style.HEADER_H + gap
        # Hava durumu kartı
        h += 276.0 + gap
        # Footer
        h += panel_style.FOOTER_H + pad
        return int(math.ceil(h))

    # ------------------------------------------------------------- Çizim Metotları
    def render_to_image(self, dpr: float = 2.0) -> QImage:
        w_px = max(1, int(math.ceil(self.width() * dpr)))
        h_px = max(1, int(math.ceil(self.height() * dpr)))
        img = QImage(w_px, h_px, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        self._paint_panel(p)
        p.end()
        return img

    @staticmethod
    def _draw_header_icon(p: QPainter, r: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(110, 168, 254, 72), 1.0))
        p.setBrush(QColor(110, 168, 254, 34))
        p.drawPath(panel_style.rounded(r.adjusted(0.5, 0.5, -0.5, -0.5), 6.5))
        c = r.center()
        # Güneş / hava durumu simgesi
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(panel_style.ACCENT)
        p.drawEllipse(c, 3.2, 3.2)
        p.setPen(QPen(panel_style.ACCENT, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(c.x() + math.cos(rad) * 5.0, c.y() + math.sin(rad) * 5.0),
                QPointF(c.x() + math.cos(rad) * 6.8, c.y() + math.sin(rad) * 6.8),
            )
        p.restore()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        self._paint_panel(p)
        p.end()

    def _paint_panel(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        ps = panel_style

        # 1. Dış Cam Kabuk
        ps.draw_panel_shell(p, QRectF(0, 0, w, h))

        pad = ps.PAD
        cw = w - 2.0 * pad
        y = pad

        # 2. Üst Başlık: "Bugün" + Tarih Rozeti + "X"
        dow_str = TR_DAYS_FULL.get(self.today.weekday(), "")
        m_str = TR_MONTHS_FULL.get(self.today.month, "")
        chip_txt = f"{dow_str} · {self.today.day} {m_str}"
        hdr = ps.draw_header(
            p,
            QRectF(pad, y, cw, ps.HEADER_H),
            "Bugün",
            icon=self._draw_header_icon,
            chip=chip_txt,
            chip_dot=ps.ACCENT,
            close_hover=self._hover_close,
        )
        if hdr.get("close") is not None:
            self._rect_close = QRectF(hdr["close"])
        y += ps.HEADER_H + ps.GAP

        # 3. HAVA KARTI (276px - Apple/macOS Cam Gökyüzü)
        hero_h = 276.0
        r_hero = QRectF(pad, y, cw, hero_h)
        self._paint_weather_hero(p, r_hero)

        # 4. ALT BİLGİ (Footer)
        fy = h - pad - ps.FOOTER_H
        sync_time = self._now().strftime("%H:%M")
        foot_note = f"Open-Meteo · {sync_time}"
        btn = ps.draw_footer(
            p,
            QRectF(pad, fy, cw, ps.FOOTER_H),
            foot_note,
            "Yenile",
            button_hover=self._hover_refresh,
        )
        if btn is not None:
            self._rect_refresh = QRectF(btn)

    def _paint_weather_hero(self, p: QPainter, rect: QRectF) -> None:
        ps = panel_style
        wx = self._weather_data
        temp = sources._safe_float(wx.get("temp"), None) if sources else None
        feel = sources._safe_float(wx.get("feel"), None) if sources else None
        tmax = sources._safe_float(wx.get("max"), None) if sources else None
        tmin = sources._safe_float(wx.get("min"), None) if sources else None
        wind = sources._safe_float(wx.get("wind"), None) if sources else None
        hum = sources._safe_float(wx.get("humidity"), None) if sources else None
        rain = sources._safe_float(wx.get("rain"), None) if sources else None
        desc = str(wx.get("desc") or "Açık")
        icon = str(wx.get("icon") or "sun")

        # Organik Akşamüstü / Gün Işığı Gradyanı
        g = QLinearGradient(rect.topLeft(), rect.bottomRight())
        g.setColorAt(0.0, QColor(28, 54, 110))
        g.setColorAt(0.55, QColor(42, 48, 92))
        g.setColorAt(1.0, QColor(26, 28, 48))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawRoundedRect(rect, ps.R_PANEL, ps.R_PANEL)

        # Üst cam specular parlama
        gl = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + 80))
        gl.setColorAt(0.0, QColor(255, 255, 255, 40))
        gl.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(gl))
        p.drawRoundedRect(rect, ps.R_PANEL, ps.R_PANEL)

        # 1px dış specular kenarlık
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 35), 1))
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_PANEL, ps.R_PANEL)

        # Konum etiketi
        p.setFont(ps.font(10.5, QFont.Weight.DemiBold))
        p.setPen(QColor(255, 255, 255, 190))
        p.drawText(
            QRectF(rect.left() + 16, rect.top() + 14, 160, 16),
            Qt.AlignLeft | Qt.AlignVCenter,
            ps.turkish_upper(self._city_name),
        )

        # Sağ üst: Min / Maks hapı
        if tmax is not None and tmin is not None:
            pill_r = QRectF(rect.right() - 110, rect.top() + 12, 94, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawRoundedRect(pill_r, 10, 10)
            p.setFont(ps.font(10.0, QFont.Weight.Medium, tabular=True))
            p.setPen(QColor(255, 255, 255, 220))
            p.drawText(pill_r, Qt.AlignCenter, f"↑ {round(tmax)}°  ↓ {round(tmin)}°")

        # Büyük Sıcaklık & Hava İkonu
        p.setFont(ps.font(68.0, QFont.Weight.Light, tabular=True))
        p.setPen(QColor(255, 255, 255))
        temp_str = f"{round(temp)}°" if temp is not None else "—"
        p.drawText(QRectF(rect.left() + 14, rect.top() + 30, 140, 74), Qt.AlignLeft | Qt.AlignVCenter, temp_str)

        if theme and hasattr(theme, "draw_weather_icon"):
            theme.draw_weather_icon(p, QRectF(rect.right() - 86, rect.top() + 38, 64, 64), icon)

        # Durum Açıklaması ve Hissedilen
        p.setFont(ps.font(14.0, QFont.Weight.DemiBold))
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(rect.left() + 16, rect.top() + 106, rect.width() - 32, 20), Qt.AlignLeft | Qt.AlignVCenter, desc)

        p.setFont(ps.font(11.5))
        p.setPen(QColor(255, 255, 255, 180))
        feel_txt = f"Hissedilen {round(feel)}°" if feel is not None else "Hissedilen —"
        p.drawText(
            QRectF(rect.left() + 16, rect.top() + 126, rect.width() - 32, 16),
            Qt.AlignLeft | Qt.AlignVCenter,
            f"{feel_txt}  ·  {self._city_name}",
        )

        # İnce Ayraç 1
        ly = rect.top() + 148
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawLine(QPointF(rect.left() + 16, ly), QPointF(rect.right() - 16, ly))

        # Saatlik Tahmin Eğrisi
        hrs = self._cached_hourly
        if len(hrs) >= 2:
            n = len(hrs)
            colw = (rect.width() - 24.0) / n
            tvals = [h["temp"] for h in hrs]
            lo, hi = min(tvals), max(tvals)
            cy_top, cy_bot = ly + 46.0, ly + 58.0
            pts = []
            for i, h_item in enumerate(hrs):
                cx = rect.left() + 12.0 + colw * (i + 0.5)
                if hi > lo:
                    cyy = cy_bot - (h_item["temp"] - lo) / (hi - lo) * (cy_bot - cy_top)
                else:
                    cyy = (cy_top + cy_bot) / 2.0
                pts.append(QPointF(cx, cyy))

            # Yumuşak eğri (Spline)
            path = build_hourly_spline(pts)

            # Yağış ihtimali varsa eğri altında hafif mavi transparan gradyan dolgusu
            precip_val = sources._safe_float(wx.get("precip_prob"), None) if sources else None
            has_rain_chance = (
                (rain is not None and rain > 0)
                or (precip_val is not None and precip_val > 0)
                or any(
                    h.get("rain", 0) > 0
                    or h.get("icon") in ("rain", "drizzle", "snow", "storm")
                    for h in hrs
                )
            )

            if has_rain_chance:
                fill_path = QPainterPath(path)
                fill_base_y = ly + 78.0
                fill_path.lineTo(pts[-1].x(), fill_base_y)
                fill_path.lineTo(pts[0].x(), fill_base_y)
                fill_path.closeSubpath()

                rain_grad = QLinearGradient(QPointF(0, cy_top - 6.0), QPointF(0, fill_base_y))
                rain_grad.setColorAt(0.0, QColor(56, 189, 248, 60))
                rain_grad.setColorAt(0.55, QColor(56, 189, 248, 22))
                rain_grad.setColorAt(1.0, QColor(56, 189, 248, 0))

                p.save()
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(rain_grad))
                p.drawPath(fill_path)
                p.restore()

            # Pürüzsüz spline çizgisi (RoundCap & RoundJoin)
            p.save()
            p.setBrush(Qt.NoBrush)
            spline_pen = QPen(QColor(255, 255, 255, 120), 1.8)
            spline_pen.setCapStyle(Qt.RoundCap)
            spline_pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(spline_pen)
            p.drawPath(path)
            p.restore()

            for i, h_item in enumerate(hrs):
                cx = pts[i].x()
                pt_i = pts[i]
                if i == 0:
                    p.save()
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(255, 255, 255, 24))
                    p.drawRoundedRect(QRectF(cx - colw / 2.0 + 2, ly + 4, colw - 4, 76), 8, 8)
                    p.restore()

                p.setFont(ps.font(10.0, QFont.Weight.DemiBold if i == 0 else QFont.Weight.Normal))
                p.setPen(QColor(255, 255, 255) if i == 0 else QColor(255, 255, 255, 160))
                p.drawText(QRectF(cx - colw / 2.0, ly + 6, colw, 14), Qt.AlignCenter, h_item["label"])

                if theme and hasattr(theme, "draw_weather_icon"):
                    theme.draw_weather_icon(p, QRectF(cx - 9, ly + 20, 18, 18), h_item["icon"])

                # Pürüzsüz nokta vurguları (Şimdi için parıltılı çift halka, gelecek için yumuşak disk)
                p.save()
                if i == 0:
                    p.setPen(Qt.NoPen)
                    halo_col = QColor(125, 211, 252, 70) if has_rain_chance else QColor(255, 255, 255, 50)
                    p.setBrush(halo_col)
                    p.drawEllipse(pt_i, 5.5, 5.5)

                    p.setPen(QPen(QColor(20, 23, 30, 180), 0.8))
                    p.setBrush(QColor(255, 255, 255))
                    p.drawEllipse(pt_i, 2.8, 2.8)
                else:
                    p.setPen(QPen(QColor(20, 23, 30, 150), 0.8))
                    p.setBrush(QColor(255, 255, 255, 190))
                    p.drawEllipse(pt_i, 2.6, 2.6)
                p.restore()

                p.setFont(ps.font(11.0, QFont.Weight.DemiBold, tabular=True))
                p.setPen(QColor(255, 255, 255))
                p.drawText(QRectF(cx - colw / 2.0, pt_i.y() + 4, colw, 14), Qt.AlignCenter, f"{h_item['temp']}°")
        else:
            p.setFont(ps.font(11.0, QFont.Weight.Normal, italic=True))
            p.setPen(QColor(255, 255, 255, 150))
            p.drawText(
                QRectF(rect.left() + 16.0, ly + 4.0, rect.width() - 32.0, 76.0),
                Qt.AlignCenter,
                "Saatlik tahmin verisi yok",
            )

        # İnce Ayraç 2
        sep_y = rect.bottom() - 40.0
        p.setPen(QPen(QColor(255, 255, 255, 40), 1.2))
        p.drawLine(QPointF(rect.left() + 16, sep_y), QPointF(rect.right() - 16, sep_y))

        # Alt Parametreler (Yağış, Nem, Rüzgar)
        my = rect.bottom() - 32.0
        r_str = f"%{round(rain)}" if rain is not None else "—"
        h_str = f"%{round(hum)}" if hum is not None else "—"
        w_str = f"{round(wind)} km/s" if wind is not None else "—"
        stats = [("Yağış", r_str, "#7DD3FC"), ("Nem", h_str, "#38BDF8"), ("Rüzgâr", w_str, "#CBD5E1")]
        sw = (rect.width() - 32.0) / 3.0
        f_stat_lbl = ps.font(10.0)
        fm_stat_lbl = QFontMetricsF(f_stat_lbl)
        f_stat_val = ps.font(11.0, QFont.Weight.DemiBold, tabular=True)
        fm_stat_val = QFontMetricsF(f_stat_val)
        for i, (lb, vl, col) in enumerate(stats):
            sx = rect.left() + 16.0 + i * sw
            if i > 0:
                p.setPen(QPen(QColor(255, 255, 255, 28), 1))
                p.drawLine(QPointF(sx, my + 4), QPointF(sx, my + 18))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(sx + 6.5, my + 11), 2.8, 2.8)
            p.setFont(f_stat_lbl)
            p.setPen(QColor(255, 255, 255, 165))
            lbl_w = min(38.0, fm_stat_lbl.horizontalAdvance(lb) + 3.0)
            p.drawText(QRectF(sx + 12.5, my, lbl_w, 22), Qt.AlignVCenter | Qt.AlignLeft, lb)
            val_left = sx + 12.5 + lbl_w + 2.0
            val_w = max(24.0, (sx + sw - 4.0) - val_left)
            p.setFont(f_stat_val)
            p.setPen(QColor(255, 255, 255))
            p.drawText(
                QRectF(val_left, my, val_w, 22),
                Qt.AlignVCenter | Qt.AlignRight,
                fm_stat_val.elidedText(vl, Qt.TextElideMode.ElideRight, val_w),
            )

    # ------------------------------------------------------------- Etkileşimler
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        self._hover_close = self._rect_close.contains(pos)
        self._hover_refresh = self._rect_refresh.contains(pos)
        self._set_hand_cursor(self._hover_close or self._hover_refresh)
        self.update()

    def leaveEvent(self, _event) -> None:
        self._hover_close = False
        self._hover_refresh = False
        self.update()
        super().leaveEvent(_event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.LeftButton:
            return
        pos = event.position()

        if self._rect_close.contains(pos):
            self.hide_animated()
            return
        if self._rect_refresh.contains(pos):
            self.refresh_requested.emit()
            return

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            return
        super().keyPressEvent(event)
