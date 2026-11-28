"""Şerit üzerine gelince önizleme kartı (v23).

Çalışan bir uygulama kütüğünün üzerinde fare durunca, kütüğün üstünde o uygulamanın pencerelerini
küçük canlı görüntüleriyle gösterir (Windows görev çubuğu önizlemesi gibi). Panel odak almaz,
yalnızca çizer ve sinyal yayar; görüntüleri dock sağlar. Gerçek pencere API'si bu modülde çağrılmaz.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

_dir = str(Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import panel_style as ps  # noqa: E402
import ui_icons  # noqa: E402
from window_picker import EMPTY_TITLE, _sanitize_windows, split_title  # noqa: E402

PAD = 12.0
HEAD_H = 22.0
HEAD_GAP = 8.0
THUMB_W = 176.0
THUMB_H = 104.0
TITLE_GAP = 6.0
TITLE_H = 16.0
SUB_H = 14.0          # yalnız küçültülmüş pencere varsa ("küçültülmüş" satırı)
ACTIONS_H = 26.0      # DockDoor hızlı yerleşim mikro-eylem çubuğu (sola/sağa yasla, büyüt, kapat)
CARD_GAP = 8.0
MAX_CARDS = 4
MORE_W = 56.0
CLOSE_SZ = 20.0
PLACEHOLDER = ps.TILE_BG


def compute_size(n_windows: int, any_minimized: bool) -> Tuple[int, int]:
    """Panel boyutu (mantıksal px): içerik kadar geniş, kart sayısı en çok 4 (+N kutusu)."""
    n = max(1, int(n_windows))
    shown = min(n, MAX_CARDS)
    w = PAD * 2 + shown * THUMB_W + (shown - 1) * CARD_GAP
    if n > MAX_CARDS:
        w += CARD_GAP + MORE_W
    h = PAD + HEAD_H + HEAD_GAP + THUMB_H + TITLE_GAP + TITLE_H + PAD + ACTIONS_H + (SUB_H if any_minimized else 0.0)
    return int(round(w)), int(round(h))


class HoverPreview(QWidget):
    """Uygulama kütüğünün üstünde açılan, odak almayan önizleme kartı."""

    window_chosen = Signal(int)
    close_requested = Signal(int)
    snap_requested = Signal(int, str)  # (hwnd, "left" | "right" | "maximize")
    more_requested = Signal()
    hover_entered = Signal()
    hover_left = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)

        self._app_key: Optional[str] = None
        self._app_name: str = ""
        self._icon: Optional[QPixmap] = None
        self._windows: List[Dict[str, Any]] = []
        self._thumbs: Dict[int, QImage] = {}
        self._anchor: Optional[QRectF] = None
        self._closing: bool = False
        self._hover_hwnd: Optional[int] = None
        self._hover_close: Optional[int] = None
        self._hover_more: bool = False
        self._hover_action: Optional[Tuple[int, str]] = None
        self._cards: List[Tuple[int, QRectF, QRectF, QRectF]] = []  # hwnd, kart, görüntü, kapat
        self._actions: List[Tuple[int, str, QRectF]] = []  # hwnd, action_kind, hit_rect
        self._more_rect: Optional[QRectF] = None
        self._dwm_enabled: bool = True
        self._dwm_thumbs: Dict[int, int] = {}  # src_hwnd -> DWM HTHUMBNAIL handle
        self._relayout()

    # ------------------------------------------------------------------ DWM canlı önizleme
    def _clear_dwm_thumbnails(self) -> None:
        if not self._dwm_thumbs:
            return
        try:
            import winapi
            for tid in list(self._dwm_thumbs.values()):
                winapi.dwm_unregister_thumbnail(tid)
        except Exception:
            pass
        self._dwm_thumbs.clear()

    def _sync_dwm_thumbnails(self) -> None:
        """Görünür pencere kartları için gerçek zamanlı GPU DWM thumbnail'larını hizalar."""
        if not self._dwm_enabled or not self.isVisible() or self._closing:
            self._clear_dwm_thumbnails()
            return
        try:
            import winapi
        except Exception:
            return
        dest_hwnd = int(self.winId() or 0)
        if not dest_hwnd:
            return
        dpr = float(self.devicePixelRatioF() or 1.0)
        wanted: Dict[int, Tuple[int, int, int, int]] = {}
        y0 = PAD + HEAD_H + HEAD_GAP
        x = PAD
        for item in self._windows[:MAX_CARDS]:
            hwnd = int(item["hwnd"])
            if not item.get("minimized"):
                r = QRectF(x + 2.0, y0 + 2.0, THUMB_W - 4.0, THUMB_H - 4.0)
                wanted[hwnd] = (
                    int(round(r.left() * dpr)),
                    int(round(r.top() * dpr)),
                    int(round(r.right() * dpr)),
                    int(round(r.bottom() * dpr)),
                )
            x += THUMB_W + CARD_GAP

        # Artık gösterilmeyen handle'ları serbest bırak
        for old_h in [h for h in self._dwm_thumbs if h not in wanted]:
            winapi.dwm_unregister_thumbnail(self._dwm_thumbs.pop(old_h))

        # Yeni pencereleri kaydet ve konumlarını güncelle
        for src_h, phys_rect in wanted.items():
            tid = self._dwm_thumbs.get(src_h)
            if tid is None:
                tid = winapi.dwm_register_thumbnail(dest_hwnd, src_h)
                if tid is not None:
                    self._dwm_thumbs[src_h] = tid
            if tid is not None:
                ok = winapi.dwm_update_thumbnail(tid, phys_rect, opacity=255, visible=True)
                if not ok:
                    winapi.dwm_unregister_thumbnail(tid)
                    self._dwm_thumbs.pop(src_h, None)

    def has_live_dwm(self, hwnd: int) -> bool:
        return int(hwnd) in self._dwm_thumbs

    # ------------------------------------------------------------------ durum
    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def current_app(self) -> Optional[str]:
        return self._app_key if self.is_open() else None

    def _relayout(self) -> None:
        w, h = compute_size(len(self._windows), any(x["minimized"] for x in self._windows[:MAX_CARDS]))
        if self.width() != w or self.height() != h:
            self.setFixedSize(w, h)

    def _target_pos(self) -> QPoint:
        return ps.compute_anchor_pos(self._anchor, self.width(), self.height())

    # ------------------------------------------------------------- dış arayüz
    def show_for(
        self,
        anchor_global: QRectF,
        app_key: str,
        app_name: str,
        icon: Optional[QPixmap],
        windows: list,
        thumbs: Optional[dict] = None,
    ) -> None:
        wins = _sanitize_windows(windows)
        if not wins:
            if self.isVisible():
                self.hide_animated()
            return
        same_app = self.is_open() and self._app_key == str(app_key)
        switching = self.is_open() and not same_app
        old_x = int(self.x())
        self._anchor = QRectF(anchor_global) if anchor_global is not None else None
        self._app_key = str(app_key)
        self._app_name = str(app_name or "").strip()
        self._icon = icon if isinstance(icon, QPixmap) and not icon.isNull() else None
        if not same_app:
            self._thumbs = {}
            self._hover_hwnd = self._hover_close = None
            self._hover_more = False
            self._hover_action = None
        self._windows = wins
        alive = {x["hwnd"] for x in wins}
        self._thumbs = {h: im for h, im in self._thumbs.items() if h in alive}
        self.set_thumbnails(thumbs or {}, repaint=False)
        self._relayout()
        self._closing = False
        if same_app:
            pos, side = ps.compute_anchor_placement(self._anchor, self.width(), self.height())
            self._ps_open_dir = side
            self.move(pos)  # aynı uygulama: animasyonu yeniden oynatma
            self._sync_dwm_thumbnails()
            self.update()
            return
        ps.animate_in(self, self._target_pos(), switch_from_x=old_x if switching else None)
        self._sync_dwm_thumbnails()
        self.update()

    def set_windows(self, windows: Any) -> None:
        wins = _sanitize_windows(windows)
        if not wins:
            self.hide_animated()
            return
        self._windows = wins
        alive = {x["hwnd"] for x in wins}
        self._thumbs = {h: im for h, im in self._thumbs.items() if h in alive}
        if self._hover_hwnd not in alive:
            self._hover_hwnd = self._hover_close = None
        self._relayout()
        if self.isVisible():
            self.move(self._target_pos())
            self._sync_dwm_thumbnails()
        self.update()

    def set_thumbnails(self, thumbs: Any, repaint: bool = True) -> None:
        if not isinstance(thumbs, dict):
            return
        alive = {x["hwnd"] for x in self._windows}
        for h, img in thumbs.items():
            if isinstance(h, int) and not isinstance(h, bool) and h in alive and isinstance(img, QImage) \
                    and not img.isNull():
                self._thumbs[h] = img
        if repaint:
            self.update()

    def hide_animated(self) -> None:
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._clear_dwm_thumbnails()

        def _done() -> None:
            self._closing = False

        ps.animate_out(self, on_done=_done)

    def hide_instant(self) -> None:
        self._closing = False
        self._clear_dwm_thumbnails()
        ps.animate_out(self, instant=True)

    def hideEvent(self, event) -> None:
        self._clear_dwm_thumbnails()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._clear_dwm_thumbnails()
        super().closeEvent(event)

    # ---------------------------------------------------------------- olaylar
    def _hit(self, pos: QPointF) -> Tuple[str, Optional[int]]:
        for hwnd, akind, arect in self._actions:
            if arect.contains(pos):
                return f"act:{akind}", hwnd
        for hwnd, card, _thumb, close in self._cards:
            if close.contains(pos):
                return "close", hwnd
            if card.contains(pos):
                return "card", hwnd
        if self._more_rect is not None and self._more_rect.contains(pos):
            return "more", None
        return "", None

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        kind, hwnd = self._hit(pos)
        new_act: Optional[Tuple[int, str]] = None
        if kind.startswith("act:") and hwnd is not None:
            new_act = (hwnd, kind[4:])
            new = (hwnd, None, False)
        elif kind == "close":
            # kapat düğmesi yalnız üzerinde durulan kartta görünür; kart üzerindeyken hover korunur
            new = (hwnd, hwnd, False)
        elif kind == "card":
            new = (hwnd, None, False)
            for h, _card, _thumb, close in self._cards:
                if h == hwnd and close.contains(pos):
                    new = (hwnd, hwnd, False)
        elif kind == "more":
            new = (None, None, True)
        else:
            new = (None, None, False)
        if new != (self._hover_hwnd, self._hover_close, self._hover_more) or new_act != self._hover_action:
            self._hover_hwnd, self._hover_close, self._hover_more = new
            self._hover_action = new_act
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if (any(v for v in new) or new_act is not None)
                else Qt.CursorShape.ArrowCursor
            )
            self.update()

    def enterEvent(self, event) -> None:
        self.hover_entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hover_hwnd is not None or self._hover_more or self._hover_action is not None:
            self._hover_hwnd = self._hover_close = None
            self._hover_more = False
            self._hover_action = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        self.hover_left.emit()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        # hover durumu henüz güncellenmemiş olabilir (doğrudan tık): önce güncelle
        self.mouseMoveEvent(event)
        kind, hwnd = self._hit(pos)
        btn = event.button()
        if kind.startswith("act:") and btn == Qt.MouseButton.LeftButton and hwnd is not None:
            akind = kind[4:]
            if akind == "close":
                self.close_requested.emit(int(hwnd))
            else:
                self.snap_requested.emit(int(hwnd), akind)
                self.hide_animated()
        elif kind == "close" and btn == Qt.MouseButton.LeftButton and hwnd is not None:
            self.close_requested.emit(int(hwnd))
        elif kind == "card" and hwnd is not None:
            if btn == Qt.MouseButton.MiddleButton:
                self.close_requested.emit(int(hwnd))
            elif btn == Qt.MouseButton.LeftButton:
                self.window_chosen.emit(int(hwnd))
                self.hide_animated()
        elif kind == "more" and btn == Qt.MouseButton.LeftButton:
            self.more_requested.emit()
        event.accept()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------ çizim
    def render_to_image(self, dpr: float = 2.0) -> QImage:
        img = QImage(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)),
                     QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        try:
            self._paint(p)
        finally:
            p.end()
        return img

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        ps.draw_panel_shell(p, QRectF(0, 0, w, h))
        self._cards = []
        self._actions = []
        self._more_rect = None

        # başlık: simge + ad, sağda "N pencere"
        head = QRectF(PAD, PAD, w - 2 * PAD, HEAD_H)
        icon_r = QRectF(head.left(), head.center().y() - 8.0, 16.0, 16.0)
        self._draw_icon(p, icon_r, 1.0)
        n = len(self._windows)
        f_meta = ps.font(11.0)
        meta = f"{n} pencere" if n >= 2 else ""
        meta_w = QFontMetricsF(f_meta).horizontalAdvance(meta) if meta else 0.0
        f_name = ps.font(13.0, QFont.Weight.DemiBold)
        name_r = QRectF(icon_r.right() + 8.0, head.top(), head.width() - 24.0 - meta_w - 10.0, head.height())
        p.setFont(f_name)
        p.setPen(ps.TEXT)
        p.drawText(name_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QFontMetricsF(f_name).elidedText(self._app_name or "Uygulama", Qt.TextElideMode.ElideRight,
                                                    max(10.0, name_r.width())))
        if meta:
            p.setFont(f_meta)
            p.setPen(ps.TEXT_META)
            p.drawText(head, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, meta)

        # kartlar
        y0 = PAD + HEAD_H + HEAD_GAP
        card_h = THUMB_H + TITLE_GAP + TITLE_H + (SUB_H if any(x["minimized"] for x in self._windows[:MAX_CARDS]) else 0.0)
        f_title = ps.font(12.0)
        f_sub = ps.font(11.0)
        fm_t, fm_s = QFontMetricsF(f_title), QFontMetricsF(f_sub)
        x = PAD
        for item in self._windows[:MAX_CARDS]:
            hwnd = item["hwnd"]
            card = QRectF(x, y0, THUMB_W, card_h)
            thumb = QRectF(x, y0, THUMB_W, THUMB_H)
            close = QRectF(thumb.right() - CLOSE_SZ - 5.0, thumb.top() + 5.0, CLOSE_SZ, CLOSE_SZ)
            hovered = hwnd == self._hover_hwnd
            if hovered:
                p.setPen(QPen(ps.BUTTON_BORDER, 1.0))
                p.setBrush(ps.BUTTON_HOVER)
                p.drawPath(ps.rounded(card.adjusted(-4.0, -4.0, 4.0, 4.0), 10.0))
            self._draw_thumb(p, thumb, item)
            if item["active"]:
                p.setPen(QPen(ps.ACCENT, 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(ps.rounded(thumb.adjusted(0.8, 0.8, -0.8, -0.8), 7.5))

            # başlık satırı: temiz başlık + " · site"
            main, site = split_title(item["title"], self._app_name)
            tr = QRectF(x + 2.0, thumb.bottom() + TITLE_GAP, THUMB_W - 4.0, TITLE_H)
            p.setFont(f_title)
            p.setPen(ps.TEXT_MUTED if item["minimized"] else ps.TEXT)
            shown = fm_t.elidedText(main or EMPTY_TITLE, Qt.TextElideMode.ElideRight, tr.width())
            p.drawText(tr, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, shown)
            used = fm_t.horizontalAdvance(shown)
            if site and shown == main:
                rest = tr.width() - used
                tail = fm_s.elidedText(" · " + site, Qt.TextElideMode.ElideRight, rest)
                if rest > 30.0 and tail.strip(" ·…"):
                    p.setFont(f_sub)
                    p.setPen(ps.TEXT_META)
                    p.drawText(QRectF(tr.left() + used, tr.top(), rest, tr.height()),
                               Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, tail)
            if item["minimized"]:
                p.setFont(f_sub)
                p.setPen(ps.TEXT_META)
                p.drawText(QRectF(tr.left(), tr.bottom(), tr.width(), SUB_H),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "küçültülmüş")

            # × Kapat düğmesi: her pencerede görünür (boşta yarı saydam, kartta belirgin, üstünde kırmızı)
            hot = self._hover_close == hwnd
            close_bg = ps.DANGER if hot else (QColor(0, 0, 0, 165) if hovered else QColor(0, 0, 0, 110))
            close_fg = QColor(255, 255, 255, 255 if (hot or hovered) else 190)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(close_bg)
            p.drawEllipse(close)
            p.setPen(QPen(close_fg, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            c, d = close.center(), 3.4
            p.drawLine(QPointF(c.x() - d, c.y() - d), QPointF(c.x() + d, c.y() + d))
            p.drawLine(QPointF(c.x() + d, c.y() - d), QPointF(c.x() - d, c.y() + d))
            self._cards.append((hwnd, QRectF(card), QRectF(thumb), QRectF(close)))

            # DockDoor alt mikro-eylem şeridi: Sola Yasla · Sağa Yasla · Büyüt · Kapat
            act_y = y0 + card_h + 4.0
            act_bar = QRectF(x, act_y, THUMB_W, ACTIONS_H - 4.0)
            p.setPen(QPen(QColor(255, 255, 255, 20), 1.0))
            p.drawLine(QPointF(act_bar.left(), act_bar.top()), QPointF(act_bar.right(), act_bar.top()))
            slot_w = act_bar.width() / 4.0
            for ai, akind in enumerate(("left", "right", "maximize", "close")):
                ar = QRectF(act_bar.left() + ai * slot_w, act_bar.top() + 2.0, slot_w, act_bar.height() - 2.0)
                self._actions.append((hwnd, akind, QRectF(ar)))
                hot_act = self._hover_action == (hwnd, akind)
                if hot_act:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(255, 69, 58, 38) if akind == "close" else QColor(255, 255, 255, 18))
                    p.drawPath(ps.rounded(ar.adjusted(3.0, 1.0, -3.0, -1.0), 5.0))
                acol = (
                    ps.DANGER if (hot_act and akind == "close")
                    else (ps.TEXT if hot_act else QColor(152, 162, 179))
                )
                ac = ar.center()
                if akind == "left":
                    ui_icons.draw_snap_left(p, ac, 6.2, acol)
                elif akind == "right":
                    ui_icons.draw_snap_right(p, ac, 6.2, acol)
                elif akind == "maximize":
                    ui_icons.draw_maximize(p, ac, 5.8, acol)
                else:
                    ui_icons.draw_close(p, ac, 3.8, acol, width=1.35)

            x += THUMB_W + CARD_GAP

        if n > MAX_CARDS:
            more = QRectF(x, y0, MORE_W, THUMB_H)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ps.BUTTON_HOVER if self._hover_more else ps.BUTTON_BG)
            p.drawPath(ps.rounded(more, 8.0))
            p.setFont(ps.font(15.0, QFont.Weight.DemiBold))
            p.setPen(ps.TEXT if self._hover_more else ps.TEXT_MUTED)
            p.drawText(more, Qt.AlignmentFlag.AlignCenter, f"+{n - MAX_CARDS}")
            self._more_rect = QRectF(more)

    def _draw_icon(self, p: QPainter, r: QRectF, opacity: float) -> None:
        p.save()
        p.setOpacity(opacity)
        if self._icon is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawPixmap(r.toRect(), self._icon)
        else:  # genel pencere simgesi
            p.setPen(QPen(ps.TEXT_MUTED, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            box = r.adjusted(1.5, 2.5, -1.5, -2.5)
            p.drawRoundedRect(box, 2.5, 2.5)
            p.drawLine(QPointF(box.left(), box.top() + box.height() * 0.3),
                       QPointF(box.right(), box.top() + box.height() * 0.3))
        p.restore()

    def _draw_thumb(self, p: QPainter, r: QRectF, item: Dict[str, Any]) -> None:
        hwnd = int(item["hwnd"])
        live_dwm = (not item["minimized"]) and (hwnd in self._dwm_thumbs)
        img = None if item["minimized"] else self._thumbs.get(hwnd)
        p.save()
        p.setClipPath(ps.rounded(r, 8.0), Qt.ClipOperation.IntersectClip)
        if live_dwm:
            # DWM kompozitör bu alanın üzerine 60 FPS canlı pencere akışını bindirir
            p.fillRect(r, QColor(12, 14, 18, 190))
        elif img is not None and img.width() > 0 and img.height() > 0:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            ia, ra = img.width() / img.height(), r.width() / r.height()
            if ia > ra:  # geniş görüntü: ortadan kırp
                sw = img.height() * ra
                src = QRectF((img.width() - sw) / 2.0, 0.0, sw, float(img.height()))
            else:        # uzun görüntü: üstten kırp (sekmeler görünsün)
                src = QRectF(0.0, 0.0, float(img.width()), img.width() / ra)
            p.drawImage(r, img, src)
        else:
            p.fillRect(r, PLACEHOLDER)
            s = 26.0
            self._draw_icon(p, QRectF(r.center().x() - s / 2, r.center().y() - s / 2, s, s),
                            0.5 if item["minimized"] else 0.8)
        p.restore()
        p.save()
        p.setPen(QPen(QColor(255, 255, 255, 38 if live_dwm else 31), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(ps.rounded(r.adjusted(0.5, 0.5, -0.5, -0.5), 7.5))
        if live_dwm:
            dot = QRectF(r.left() + 7.0, r.top() + 7.0, 6.0, 6.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(52, 211, 153, 235))
            p.drawEllipse(dot)
        p.restore()
