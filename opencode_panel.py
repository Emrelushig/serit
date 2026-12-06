"""opencode_panel.py - OpenCode kullanım detay paneli (panel_style v2, 352 px).

Kart tıklanınca açılır; Kalan Hak (canlı Go API 3 pencere), son 24 saat yerel
kullanımı ve model başına kırılımı gösterir. Yalnızca ``opencode_usage``
sonuçlarını okur; ağ veya dosya erişimi yoktur (çizim asla ağ yapmaz). Odak
almaz (bilgi paneli), dışarıya tıklanınca kapanır.
"""
from __future__ import annotations

import datetime as dt
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

_dir = str(Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import panel_style as ps  # noqa: E402
import panel_language as pl  # noqa: E402
import dock_cards  # noqa: E402  (format_token_count and shared Grok mark)
import opencode_usage  # noqa: E402  (dürüst auth/kota durum sabitleri)
try:
    import grok_usage  # noqa: E402  (Grok kartı: veri brand='grok' ise)
except ImportError:  # pragma: no cover
    grok_usage = None

try:
    import sources
except ImportError:  # pragma: no cover
    sources = None

try:
    import winapi
except ImportError:  # pragma: no cover
    winapi = None


def _log_err(scope: str, exc: Exception) -> None:
    if sources and hasattr(sources, "log_err"):
        try:
            sources.log_err(scope, exc)
        except Exception:
            pass


ROW_H = 18.0          # model listesi bilgi satırı
CARD_OVER_H = 25.0    # eski satır boyutu; uyumluluk için korunur
MAX_MODELS = 5

# Kalan Hak kartı: etiket/yüzde satırı (13 px) + boşluk (1.5) + ince bar (3.5) + alt boşluk (4)
BAR_LINE_H = 13.0
BAR_ROW_H = 22.0
QUOTA_ORDER = (
    ("five_hour", "5 saatlik kalan"),
    ("weekly", "Haftalık kalan"),
    ("monthly", "Aylık kalan"),
)


def _models_sorted(by_model: Any) -> List[tuple]:
    if not isinstance(by_model, dict):
        return []
    items = []
    for k, v in by_model.items():
        try:
            items.append((str(k), int(v)))
        except (TypeError, ValueError):
            continue
    items.sort(key=lambda kv: kv[1], reverse=True)
    return items[:MAX_MODELS]


class OpencodePanel(ps.PopoverBase):
    """OpenCode kullanım paneli: son 24 saat + model kırılımı (salt okunur yerel DB)."""

    WIDTH: int = int(pl.WIDTH)

    refresh_requested = Signal()

    _HINT = (
        "Kalan Hak: 5 saatlik, haftalık ve aylık kota pencereleri.\n"
        "Yerel kullanım kota değildir; ayrıntıları açın, taşan içeriği tekerlekle kaydırın."
    )

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            activate_on_show=True,
            outside_click_close=True,
            recently_closed_ms=250.0,
        )
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setToolTip(self._HINT)

        self._data: Dict[str, Any] = {}
        self._hover_close: bool = False
        self._hover_refresh: bool = False
        self._hover_details: bool = False
        self._details_open: bool = False
        self._detail_scroll_offset: float = 0.0
        self._detail_scroll_max: float = 0.0

        # Hit kutuları (çizimden bağımsız)
        self._rect_close = QRectF()
        self._rect_refresh = QRectF()
        self._rect_details = QRectF()
        self._rect_details_title = QRectF()
        self._rect_details_subtitle = QRectF()
        self._rect_detail_viewport = QRectF()

        self.resize(self.WIDTH, self.compute_height())
        self._layout()

    # ------------------------------------------------------------------ veri
    def set_data(self, d: Any) -> None:
        was_grok = self._is_grok()
        self._data = d if isinstance(d, dict) else {}
        if self._is_grok() and not was_grok:
            self._details_open = True
        h = self.compute_height()
        if h != self.height():
            self.resize(self.WIDTH, h)
        self._layout()
        if self.isVisible() and self._anchor_global is not None:
            self.move(self._target_pos())
        self.update()

    # ------------------------------------------------------------------ yerleşim
    def _available_screen_geometry(self):
        from PySide6.QtGui import QGuiApplication

        screen = None
        if self._anchor_global is not None:
            screen = QGuiApplication.screenAt(self._anchor_global.center().toPoint())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else None

    def _screen_height_limit(self) -> Optional[int]:
        geom = self._available_screen_geometry()
        if geom is None:
            return None
        margin = 8
        limit = max(1, geom.height() - 2 * margin)
        if self._anchor_global is not None:
            top = geom.top() + margin
            bottom = geom.bottom() - margin
            above = self._anchor_global.top() - top - ps.ANCHOR_GAP
            below = bottom - self._anchor_global.bottom() - ps.ANCHOR_GAP
            fitting_sides = [int(v) for v in (above, below) if v > 0]
            if fitting_sides:
                limit = min(limit, max(fitting_sides))
        return limit

    def _target_pos(self) -> QPoint:
        """Anchor'ın üzerinde ortalanmış, ekran sınırlarına sıkışmış hedef konum."""
        if self._anchor_global is None:
            return QPoint(100, 100)
        below = ps.upper_anchor_pos(self._anchor_global, self.width(), self.height())
        if below is not None:  # üst şerit anchor'ı: panel anchor'ın altında açılır
            return below
        tx = int(self._anchor_global.center().x() - self.width() / 2.0)
        ty = int(self._anchor_global.top() - self.height() - ps.ANCHOR_GAP)
        geom = self._available_screen_geometry()
        if geom is not None:
            margin = 8
            min_x = geom.left() + margin
            max_x = geom.right() - self.width() - margin
            tx = max(min_x, min(max_x, tx)) if max_x >= min_x else min_x
            min_y = geom.top() + margin
            max_y = geom.bottom() - self.height() - margin
            if ty < min_y:
                below_y = int(self._anchor_global.bottom() + ps.ANCHOR_GAP)
                tx_or = below_y if below_y + self.height() <= geom.bottom() - margin else min_y
                ty = tx_or
            elif ty > max_y:
                ty = max_y
        return QPoint(tx, ty)

    def _is_grok(self) -> bool:
        return str((self._data or {}).get("brand") or "").lower() == "grok" and grok_usage is not None

    def _um(self):
        """Veri kaynağına göre durum sabitlerini veren modül (Grok veya OpenCode)."""
        return grok_usage if self._is_grok() else opencode_usage

    def _quota_windows_shown(self) -> bool:
        return bool(self._quota_metric_rows())

    def _quota_metric_rows(self) -> tuple:
        if not self._is_grok():
            return QUOTA_ORDER
        reported = grok_usage.grok_quota.window(self._data)
        return ((reported[0], reported[1]["label"]),) if reported else ()

    def _plan_status_str(self) -> str:
        """Dürüst plan/durum çıkarımı: canlı API doğrulaması > kimlik dosyası > model soneki.

        Kimlik dosyası olmayan bilgi "Ücretsiz" sayılmaz; maliyetin $0.00 olması da
        ücretsiz.planıı kanıtı değildir (önbellek isabeti veya fiyatlandırılmamış yerel
        kullanım olabilir). Sahte çıkarım üretme — bilinmiyorsa bilinmiyor de.
        """
        d = self._data
        auth_st = d.get("auth_status")
        # 0) Canlı Go API doğrulaması en güçlü kanıttır
        if d.get("quota_supported") and auth_st == self._um().AUTH_STATUS_GO_API_VERIFIED:
            return self._um().AUTH_STATUS_GO_API_VERIFIED
        if d.get("key_present") or auth_st == self._um().AUTH_STATUS_KEY_UNVERIFIED:
            return auth_st or self._um().AUTH_STATUS_KEY_UNVERIFIED
        by_model = d.get("recent_by_model") or {}
        if isinstance(by_model, dict):
            # Yalnızca model kimliği açıkça '-free' sonu ekli ise ÜCRETSİZ göster (ör. glm-4-flash-free)
            if any(self._um().FREE_MODEL_SUFFIX in str(m).lower() for m in by_model):
                return "Ücretsiz Model (Free)"
        return self._um().AUTH_STATUS_UNKNOWN

    def _model_rows(self) -> List[tuple]:
        return _models_sorted(self._data.get("recent_by_model"))

    # ------------------------------------------------------------- kota satırları
    def _quota_windows(self) -> Optional[Dict[str, Any]]:
        qw = self._data.get("quota_windows")
        return qw if isinstance(qw, dict) else None

    def _has_quota_display(self) -> bool:
        """Canlı kota verisi var mı: API doğrulandı VEYA en az bir pencerede veri."""
        qw = self._quota_windows()
        if not qw:
            return False
        if bool(self._data.get("quota_supported")):
            return True
        for key, _lbl in QUOTA_ORDER:
            win = qw.get(key)
            if isinstance(win, dict) and win.get("remaining_percent") is not None:
                return True
        return False

    def _quota_surface_height(self) -> float:
        if not self._quota_windows_shown():
            return 12.0 + 26.0 + 12.0
        if self._is_grok():
            return 12.0 + pl.METRIC_H + 4.0 + 26.0 + 12.0
        # Two windows share the first row; the monthly window gets a full-width row.
        return 12.0 + pl.METRIC_H + 4.0 + pl.METRIC_H + 4.0 + 26.0 + 12.0

    def _details_surface_height(self) -> float:
        model_count = max(1, len(self._model_rows()))
        error_height = 34.0 if self._data.get("err") else 0.0
        # Seven local values, a model heading and the accessible model list.
        return (12.0 + 22.0 + 4.0 + error_height + 7 * 18.0
                + 6.0 + 24.0 + model_count * ROW_H + 12.0)

    def _cards_height(self) -> float:
        quota = 24.0 + 8.0 + self._quota_surface_height()
        disclosure = 54.0
        details = 12.0 + self._details_surface_height() if self._details_open else 0.0
        return quota + ps.GAP + disclosure + details

    def compute_height(self) -> int:
        total = (
            pl.PAD + pl.HEADER_H + pl.GAP
            + self._cards_height()
            + ps.GAP
            + pl.FOOTER_H + pl.PAD * 0.5
        )
        natural = int(math.ceil(total))
        screen_limit = self._screen_height_limit()
        return min(natural, screen_limit) if screen_limit is not None else natural

    def _layout(self) -> None:
        w = float(self.width())
        cw = w - 2.0 * pl.PAD
        y = pl.PAD + pl.HEADER_H + pl.GAP
        self._rect_close = QRectF(pl.PAD + cw - 24.0, pl.PAD + 4.0, 24.0, 30.0)
        y += 24.0 + 8.0 + self._quota_surface_height() + ps.GAP
        self._rect_details = QRectF(pl.PAD, y, cw, 54.0)
        detail_inner = self._rect_details.adjusted(12.0, 12.0, -12.0, -12.0)
        self._rect_details_title = QRectF(
            detail_inner.left(), detail_inner.top(), detail_inner.width() - 26.0, 18.0
        )
        self._rect_details_subtitle = QRectF(
            detail_inner.left(), detail_inner.top() + 18.0, detail_inner.width(), 12.0
        )
        body_top = self._rect_details.bottom() + ps.GAP
        footer_y = float(self.height()) - pl.PAD * 0.5 - pl.FOOTER_H
        self._rect_detail_viewport = QRectF(
            pl.PAD, body_top, cw, max(0.0, footer_y - ps.GAP - body_top)
        ) if self._details_open else QRectF()
        if self._details_open:
            self._detail_scroll_max = max(
                0.0, self._details_surface_height() - self._rect_detail_viewport.height()
            )
            self._detail_scroll_offset = max(
                0.0, min(self._detail_scroll_max, self._detail_scroll_offset)
            )
        else:
            self._detail_scroll_max = 0.0
            self._detail_scroll_offset = 0.0
        self._rect_refresh = QRectF(pl.PAD + cw - 81.0, footer_y + 6.0, 81.0, 30.0)

    # ------------------------------------------------------------------ API
    def show_for(
        self,
        anchor_global: Optional[QRectF] = None,
        data: Any = None,
        switch_from_x: Optional[int] = None,
    ) -> None:
        try:
            if data is not None:
                self.set_data(data)
            self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
            h = self.compute_height()
            if h != self.height():
                self.resize(self.WIDTH, h)
            self._layout()

            dpr = 1.0
            if self._anchor_global is not None:
                from PySide6.QtGui import QGuiApplication
                screen = QGuiApplication.screenAt(self._anchor_global.center().toPoint())
                if screen is None:
                    screen = QGuiApplication.primaryScreen()
                if screen is not None:
                    dpr = screen.devicePixelRatio()

            if winapi is not None and hasattr(winapi, "set_round_region"):
                try:
                    winapi.set_round_region(
                        int(self.winId()), self.width(), self.height(), int(ps.R_PANEL), dpr
                    )
                except Exception:
                    pass

            self._animate_in(switch_from_x)
        except Exception as exc:
            _log_err("opencode_panel_show_for", exc)

    def render_to_image(self, dpr: float = 2.0) -> QImage:
        img = QImage(
            max(1, int(self.width() * dpr)),
            max(1, int(self.height() * dpr)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        try:
            self._paint_panel(p)
        finally:
            p.end()
        return img

    # ------------------------------------------------------------------ olaylar
    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._toggle_details()
            event.accept()
            return
        if self._details_open and event.key() in (
            Qt.Key.Key_PageDown, Qt.Key.Key_Down, Qt.Key.Key_End,
            Qt.Key.Key_PageUp, Qt.Key.Key_Up, Qt.Key.Key_Home,
        ):
            if event.key() == Qt.Key.Key_End:
                self._scroll_details(self._detail_scroll_max)
            elif event.key() in (Qt.Key.Key_PageDown, Qt.Key.Key_Down):
                self._scroll_details(72.0 if event.key() == Qt.Key.Key_PageDown else 36.0)
            elif event.key() == Qt.Key.Key_Home:
                self._scroll_details(-self._detail_scroll_max)
            else:
                self._scroll_details(-72.0 if event.key() == Qt.Key.Key_PageUp else -36.0)
            event.accept()
            return
        super().keyPressEvent(event)

    def _toggle_details(self) -> None:
        self._details_open = not self._details_open
        self.resize(self.WIDTH, self.compute_height())
        self._layout()
        if self._anchor_global is not None:
            self.move(self._target_pos())
        self.update()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        hover_close = self._rect_close.contains(pos)
        hover_refresh = self._rect_refresh.contains(pos)
        hover_details = self._rect_details.contains(pos)
        if (hover_close, hover_refresh, hover_details) != (
            self._hover_close, self._hover_refresh, self._hover_details
        ):
            self._hover_close = hover_close
            self._hover_refresh = hover_refresh
            self._hover_details = hover_details
            if hover_close or hover_refresh or hover_details:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_close or self._hover_refresh or self._hover_details:
            self._hover_close = False
            self._hover_refresh = False
            self._hover_details = False
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._rect_close.contains(pos):
                self.hide_animated()
                event.accept()
                return
            if self._rect_refresh.contains(pos):
                self.refresh_requested.emit()
                event.accept()
                return
            if self._rect_details.contains(pos):
                self._toggle_details()
                event.accept()
                return
        super().mousePressEvent(event)

    def wheelEvent(self, event) -> None:
        if self._details_open and self._rect_detail_viewport.contains(event.position()):
            delta = event.angleDelta().y()
            if delta:
                self._scroll_details(-float(delta) / 120.0 * 36.0)
                event.accept()
                return
        super().wheelEvent(event)

    def _scroll_details(self, delta: float) -> None:
        if self._detail_scroll_max <= 0.0:
            return
        new_offset = max(0.0, min(self._detail_scroll_max, self._detail_scroll_offset + delta))
        if new_offset != self._detail_scroll_offset:
            self._detail_scroll_offset = new_offset
            self.update()

    # ------------------------------------------------------------------ çizim
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint_panel(p)
        finally:
            p.end()

    def _paint_panel(self, p: QPainter) -> None:
        w = float(self.width())
        cw = w - 2.0 * pl.PAD
        d = self._data
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, float(self.height())))

        header = pl.draw_header(
            p, QRectF(pl.PAD, pl.PAD, cw, pl.HEADER_H), "Grok" if self._is_grok() else "OpenCode",
            icon=self._paint_grok_icon if self._is_grok() else self._paint_opencode_icon, close_hover=self._hover_close,
        )
        self._rect_close = QRectF(header["close"])
        y = pl.PAD + pl.HEADER_H + pl.GAP
        pl.draw_section_title(p, QRectF(pl.PAD, y, cw, 24.0), "Kalan hak" if self._quota_windows_shown() else "Kota")
        y += 32.0
        quota_rect = QRectF(pl.PAD, y, cw, self._quota_surface_height())
        quota_inner = pl.draw_surface(p, quota_rect)
        windows = self._quota_windows() or {}
        metric_gap = 12.0
        half_w = (quota_inner.width() - metric_gap) / 2.0
        metric_top = quota_inner.top()
        rows = self._quota_metric_rows()
        for index, (key, fallback_label) in enumerate(rows):
            raw = windows.get(key)
            win = raw if isinstance(raw, dict) else {}
            label = str(win.get("label") or fallback_label)
            metric_rect = (
                QRectF(quota_inner.left(), metric_top, quota_inner.width(), pl.METRIC_H)
                if len(rows) == 1 else
                QRectF(quota_inner.left(), metric_top, half_w, pl.METRIC_H)
                if index == 0 else
                QRectF(quota_inner.left() + half_w + metric_gap, metric_top, half_w, pl.METRIC_H)
                if index == 1 else
                QRectF(quota_inner.left(), metric_top + pl.METRIC_H + 4.0,
                       quota_inner.width(), pl.METRIC_H)
            )
            remaining = win.get("remaining_percent")
            reset_text = str(win.get("reset_display") or "")
            unknown = (
                "Bu kota penceresi bildirilmedi"
                if win.get("status") == "not_provided"
                else "Kota verisi alınamadı"
            )
            if win.get("status") == "percentage_not_reported":
                unknown = "Kullanım yüzdesi bildirilmedi"
            if reset_text:
                unknown = f"{unknown} · {reset_text}"
            try:
                rem_f = float(remaining) if remaining is not None else None
            except (TypeError, ValueError, OverflowError):
                rem_f = None
            if rem_f is not None and math.isfinite(rem_f):
                bar_col = ps.DANGER if rem_f <= 10.0 else (ps.WARN if rem_f <= 25.0 else ps.ACCENT)
            else:
                bar_col = ps.ACCENT
            pl.draw_metric(
                p, metric_rect, label, remaining, reset_text, bar_col,
                disabled=bool(win.get("disabled")), unknown_text=unknown,
            )
        metric_lines = 1 if len(rows) == 1 else (2 if rows else 0)
        status_y = quota_inner.top() + metric_lines * (pl.METRIC_H + 4.0)
        quota_status = str(d.get("quota_err") or d.get("quota_status") or self._um().QUOTA_STATUS_NONE)
        if d.get("quota_cached") or d.get("cached"):
            quota_status += " · Önbellekten"
        pl.draw_status(
            p, QRectF(quota_inner.left(), status_y, quota_inner.width(), 26.0),
            quota_status, warning=bool(d.get("quota_err")),
        )
        y = quota_rect.bottom() + ps.GAP

        self._rect_details = QRectF(pl.PAD, y, cw, 54.0)
        detail_inner = pl.draw_surface(
            p,
            self._rect_details,
            edge=QColor(110, 168, 254, 96) if self._hover_details else None,
        )
        self._rect_details_title = QRectF(
            detail_inner.left(), detail_inner.top(), detail_inner.width() - 26.0, 18.0
        )
        self._rect_details_subtitle = QRectF(
            detail_inner.left(), detail_inner.top() + 18.0, detail_inner.width(), 12.0
        )
        pl.draw_section_title(p, self._rect_details_title, "Yerel kullanım ve modeller")
        p.setFont(ps.font(10.0, QFont.Weight.Medium))
        p.setPen(pl.COLOR_TEXT if self._hover_details else pl.COLOR_MUTED)
        p.drawText(QRectF(detail_inner.right() - 22.0, detail_inner.top(), 22.0, 18.0),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   "⌃" if self._details_open else "⌄")
        p.setFont(ps.font(10.0, QFont.Weight.Medium))
        p.setPen(pl.COLOR_MUTED)
        p.drawText(self._rect_details_subtitle,
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   "Kotaya sayılmaz · Hermes kayıtları" if self._is_grok()
                   else "Yerel kullanım kayıtları ve model ayrıntıları")
        if self._details_open:
            self._paint_details_viewport(p, cw)

        footer_y = float(self.height()) - pl.PAD * 0.5 - pl.FOOTER_H
        btn = pl.draw_footer(
            p, QRectF(pl.PAD, footer_y, cw, pl.FOOTER_H),
            self._footer_source_str(), self._hover_refresh,
        )
        self._rect_refresh = QRectF(btn) if btn is not None else QRectF()

    @staticmethod
    def _paint_grok_icon(p: QPainter, rect: QRectF) -> None:
        """Use the same transparent Grok brand mark as the dock."""
        dock_cards.draw_grok_glyph(p, rect, ps.TEXT)

    @staticmethod
    def _paint_opencode_icon(p: QPainter, rect: QRectF) -> None:
        """Kompakt terminal imleci: '>_' vektör işareti."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(p, rect, QColor(110, 168, 254, 34), 8.0, QColor(110, 168, 254, 72))
        pen = QPen(ps.ACCENT, 1.8, Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        x = rect.left() + 6.0
        cy = rect.center().y()
        p.drawLine(QPointF(x, cy - 4.0), QPointF(x + 5.0, cy))
        p.drawLine(QPointF(x + 5.0, cy), QPointF(x, cy + 4.0))
        p.drawLine(QPointF(x + 8.0, cy + 4.0), QPointF(x + 14.0, cy + 4.0))
        p.restore()

    def _paint_details_viewport(self, p: QPainter, content_width: float) -> None:
        viewport = self._rect_detail_viewport
        if viewport.height() <= 0.0:
            return
        p.save()
        p.setClipRect(viewport)
        p.translate(0.0, -self._detail_scroll_offset)
        detail_rect = QRectF(pl.PAD, viewport.top(), content_width, self._details_surface_height())
        inner = pl.draw_surface(p, detail_rect)
        pl.draw_section_title(p, QRectF(inner.left(), inner.top(), inner.width(), 22.0),
                              "Son 24 saat")
        row_y = inner.top() + 26.0
        if self._data.get("err"):
            pl.draw_status(
                p, QRectF(inner.left(), row_y, inner.width(), 28.0),
                "Yerel veritabanı okunamadı: " + str(self._data.get("err")), warning=True,
            )
            row_y += 34.0
        local_rows = self._local_detail_rows()
        for row_index, (label, value) in enumerate(local_rows):
            row_rect = QRectF(inner.left(), row_y + row_index * 18.0, inner.width(), 18.0)
            self._paint_detail_row(p, row_rect, label, value)
        y_models = row_y + len(local_rows) * 18.0 + 6.0
        p.setPen(QPen(pl.COLOR_EDGE, 1.0))
        p.drawLine(QPointF(inner.left(), y_models), QPointF(inner.right(), y_models))
        pl.draw_section_title(p, QRectF(inner.left(), y_models + 2.0, inner.width(), 22.0),
                              "Modeller")
        model_inner = QRectF(inner.left(), y_models + 24.0, inner.width(),
                             max(ROW_H, len(self._model_rows()) * ROW_H))
        models = self._model_rows()
        if models:
            self._paint_model_rows(p, model_inner, models)
        else:
            p.setFont(ps.font(11.0))
            p.setPen(pl.COLOR_MUTED)
            p.drawText(model_inner, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       "Model kırılımı yok")
        p.restore()

        if self._detail_scroll_max > 0.0 and viewport.height() > 12.0:
            track = QRectF(viewport.right() - 5.0, viewport.top() + 5.0, 3.0,
                           viewport.height() - 10.0)
            thumb_h = min(track.height(), max(18.0, track.height() * viewport.height()
                                              / self._details_surface_height()))
            thumb_y = track.top() + (track.height() - thumb_h) * (
                self._detail_scroll_offset / self._detail_scroll_max
            )
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(pl.COLOR_TRACK)
            p.drawRoundedRect(track, 1.5, 1.5)
            p.setBrush(pl.COLOR_MUTED)
            p.drawRoundedRect(QRectF(track.left(), thumb_y, track.width(), thumb_h), 1.5, 1.5)
            p.restore()

    def _local_detail_rows(self) -> List[tuple]:
        d = self._data
        sessions = d.get("recent_sessions")
        if sessions is None:
            session_text = "—"
        else:
            try:
                session_text = f"{int(sessions)} oturum"
            except (TypeError, ValueError, OverflowError):
                session_text = "—"
        cost = self._cost_str(d.get("recent_cost"))
        cost_text = f"{cost} $ · {session_text}" if cost != "—" else f"— · {session_text}"
        return [
            ("Giriş", dock_cards.format_token_count(d.get("recent_input"))),
            ("Çıkış", dock_cards.format_token_count(d.get("recent_output"))),
            ("Önbellek okuma", dock_cards.format_token_count(d.get("recent_cache_read"))),
            ("Önbellek yazma", dock_cards.format_token_count(d.get("recent_cache_write"))),
            ("Token toplamı", dock_cards.format_token_count(d.get("recent_tokens"))),
            ("Maliyet / oturum", cost_text),
            ("Plan / Durum", self._plan_status_str()),
        ]

    @staticmethod
    def _paint_detail_row(p: QPainter, rect: QRectF, label: str, value: str) -> None:
        label_w = min(rect.width() * 0.46, QFontMetricsF(ps.font(10.0)).horizontalAdvance(label) + 8.0)
        p.setFont(ps.font(10.0, QFont.Weight.Medium))
        p.setPen(pl.COLOR_MUTED)
        p.drawText(QRectF(rect.left(), rect.top(), label_w, rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        value_rect = QRectF(rect.left() + label_w, rect.top(), rect.width() - label_w, rect.height())
        value_font = ps.font(10.5, QFont.Weight.DemiBold, tabular=True)
        p.setFont(value_font)
        p.setPen(pl.COLOR_TEXT)
        clipped = QFontMetricsF(value_font).elidedText(str(value), Qt.TextElideMode.ElideRight,
                                                       value_rect.width())
        p.drawText(value_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, clipped)

    def _footer_source_str(self) -> str:
        """'OpenCode Go API · 22:45' (doğrulandıysa) veya 'OpenCode yerel kayıtları · 22:45'."""
        d = self._data
        local_stamp = str(d.get("updated") or "—")
        local_note = f"Yerel: {self._um().SOURCE_LOCAL_DB} · {local_stamp}"
        if d.get("quota_supported"):
            src = str(d.get("quota_source") or d.get("source") or self._um().SOURCE_GO_API)
            fa = d.get("fetched_at")
            try:
                stamp = dt.datetime.fromtimestamp(float(fa)).astimezone().strftime("%H:%M") if fa else "—"
            except (TypeError, ValueError, OSError, OverflowError):
                stamp = "—"
            return f"{src} · {stamp}\n{local_note}"
        else:
            status = str(d.get("quota_err") or d.get("quota_status") or self._um().QUOTA_STATUS_NONE)
            return f"{self._um().SOURCE_LOCAL_DB} · {local_stamp}\nKota: {status}"

    def _paint_quota_row(
        self, p: QPainter, rect: QRectF, win: Dict[str, Any], fallback_label: str
    ) -> None:
        """Tek kalan-hak satırı: etiket solda, reset + % kalan sağda, altta ince bar.

        Bar KALAN yüzdesiyle dolar; renk: > %25 normal, <= %25 uyarı, <= %10 tehlike.
        """
        label = str(win.get("label") or fallback_label)
        rem = win.get("remaining_percent")
        disabled = bool(win.get("disabled"))
        reset_disp = str(win.get("reset_display") or "--")
        pct_text = str(win.get("display_text") or "—")

        line_h = BAR_LINE_H
        top_rect = QRectF(rect.left(), rect.top(), rect.width(), line_h)

        # Renk: kalan yüzdesine göre (identity/normal > 25, uyarı <= 25, tehlike <= 10)
        if rem is None or disabled:
            pct_col = ps.TEXT_MUTED if not disabled else QColor("#CBD5E0")
            bar_col = ps.TRACK if not disabled else QColor(160, 174, 192, 110)
        elif rem <= 10.0:
            pct_col = ps.DANGER
            bar_col = ps.DANGER
        elif rem <= 25.0:
            pct_col = ps.WARN
            bar_col = ps.WARN
        else:
            pct_col = ps.ACCENT
            bar_col = ps.ACCENT

        # Yüzde (sağ uç)
        f_pct = ps.font(11.0, QFont.Weight.DemiBold, tabular=True)
        p.setFont(f_pct)
        fm_pct = QFontMetricsF(f_pct)
        pct_w = fm_pct.horizontalAdvance(pct_text) + 2.0
        pct_rect = QRectF(top_rect.right() - pct_w, top_rect.top(), pct_w, line_h)
        p.setPen(pct_col)
        p.drawText(pct_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, pct_text)

        # Reset (sağda, yüzdenin solunda)
        f_reset = ps.font(10.0, QFont.Weight.Normal)
        fm_reset = QFontMetricsF(f_reset)
        show_reset = reset_disp != "--"
        reset_max = max(0.0, (pct_rect.left() - 6.0) - top_rect.left())
        reset_disp_elided = fm_reset.elidedText(reset_disp, Qt.TextElideMode.ElideRight, reset_max) if show_reset else ""
        reset_w = fm_reset.horizontalAdvance(reset_disp_elided) if show_reset else 0.0
        if show_reset and reset_w > 0:
            p.setFont(f_reset)
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                QRectF(pct_rect.left() - 6.0 - reset_w, top_rect.top(), reset_w, line_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                reset_disp_elided,
            )

        # Etiket (sol)
        lbl_max = max(20.0, (top_rect.width()) - (reset_w + 6.0 if show_reset else 0.0) - pct_w - 12.0)
        f_lbl = ps.font(10.0, QFont.Weight.Normal)
        p.setFont(f_lbl)
        p.setPen(ps.TEXT_BODY)
        fm_lbl = QFontMetricsF(f_lbl)
        p.drawText(
            QRectF(top_rect.left(), top_rect.top(), lbl_max, line_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_lbl.elidedText(label, Qt.TextElideMode.ElideRight, lbl_max),
        )

        # İnce bar (kalan yüzdesiyle dolar; veri yoksa yalnız iz)
        bar_h = 3.5
        bar_r = QRectF(rect.left(), top_rect.bottom() + 1.5, rect.width(), bar_h)
        ps.draw_thin_bar(p, bar_r, (max(0.0, min(100.0, float(rem))) if rem is not None else None), bar_col)

    def _paint_metric_rows(
        self,
        p: QPainter,
        inner: QRectF,
        rows: List[tuple],
        tail: Optional[str] = None,
    ) -> None:
        """'Etiket değer' satırları; varsa son satır tail metniyle değiştirilir.

        Değer alanı sabit %45 değil; etiket genişliği ölçülerek geriye kalan tüm
        alan değere bırakılır. Böylece 'Go anahtarı kayıtlı · Doğrulanmadı' gibi
        uzun durum metinleri soldan kırpılmaz; gerekirse üç nokta ile kısılır.
        """
        f_lbl = ps.font(11.0, QFont.Weight.Medium)
        f_val = ps.font(11.5, QFont.Weight.DemiBold, tabular=True)
        fm_lbl = QFontMetricsF(f_lbl)
        fm_v = QFontMetricsF(f_val)
        y = inner.top()
        for i, (label, value) in enumerate(rows):
            is_tail_row = (tail is not None and i == len(rows) - 1)
            lbl_adv = fm_lbl.horizontalAdvance(label) + 8.0
            lbl_w = min(inner.width() * 0.55, lbl_adv)
            lbl_rect = QRectF(inner.left(), y, lbl_w, ROW_H)
            val_rect = QRectF(inner.left() + lbl_w, y, inner.width() - lbl_w, ROW_H)
            p.setFont(f_lbl)
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                lbl_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_lbl.elidedText(label, Qt.TextElideMode.ElideRight, lbl_w),
            )
            p.setFont(f_val)
            p.setPen(ps.TEXT)
            if is_tail_row and tail is not None:
                text = fm_v.elidedText(tail, Qt.TextElideMode.ElideRight, val_rect.width())
            elif value is None:
                text = "—"
            elif isinstance(value, str):
                text = fm_v.elidedText(value, Qt.TextElideMode.ElideRight, val_rect.width())
            else:
                text = dock_cards.format_token_count(value)
            p.drawText(
                val_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                text,
            )
            y += ROW_H

    def _paint_model_rows(self, p: QPainter, inner: QRectF, models: List[tuple]) -> None:
        f_name = ps.font(11.0)
        f_val = ps.font(11.0, QFont.Weight.DemiBold, tabular=True)
        fm_n = QFontMetricsF(f_name)
        fm_v = QFontMetricsF(f_val)
        name_w = inner.width() * 0.62
        val_w = inner.width() * 0.38 - 6.0
        y = inner.top()
        for name, tokens in models:
            p.setFont(f_name)
            p.setPen(ps.TEXT_BODY)
            p.drawText(
                QRectF(inner.left(), y, name_w, ROW_H),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_n.elidedText(name, Qt.TextElideMode.ElideRight, max(20.0, name_w - 4.0)),
            )
            p.setFont(f_val)
            p.setPen(ps.TEXT)
            p.drawText(
                QRectF(inner.right() - val_w, y, val_w, ROW_H),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                fm_v.elidedText(dock_cards.format_token_count(tokens), Qt.TextElideMode.ElideRight, val_w),
            )
            y += ROW_H

    @staticmethod
    def _cost_str(val: Any) -> str:
        if val is None:
            return "—"
        try:
            return f"{float(val):.2f}".replace(".", ",")
        except (TypeError, ValueError, OverflowError):
            return "—"
