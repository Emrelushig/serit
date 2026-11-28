"""widget_file_rack.py - Şerit Dosya Rafı uyumluluk köprüsü.

Eski ayrı `file_rack.json` deposu yerine ortak `shelf.ShelfStore` (`shelf.json`, tek seferlik
otomatik göç ile) ve `shelf.get_file_thumbnail` motoruna bağlanan ince uyumluluk sarmalayıcısı.
Opak `panel_style` yüzeyini kullanır (akrilik/yarı saydam zemin yok).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import (
    QEvent,
    QMimeData,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDrag,
    QFont,
    QFontMetricsF,
    QImage,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QWidget

import logpath
import panel_style as ps
import shelf

MAX_ITEMS: int = 10
MAX_VISIBLE_ROWS: int = 6
ROW_H: float = 52.0
EMPTY_H: float = 88.0
OVERLINE_H: float = 22.0
FILE_RACK_FILE_NAME: str = "file_rack.json"
IMAGE_EXTS = set(shelf.IMAGE_EXTS) | {".ico", ".svg"}


def _norm_path(path: str) -> str:
    return shelf._key(path)


def _real_ui_allowed() -> bool:
    return shelf._real_ui_allowed()


def fmt_size(n: Any, is_dir: bool = False) -> str:
    return shelf.fmt_size(n, is_dir=is_dir)


def fmt_age(added: float, now: Optional[float] = None) -> str:
    return shelf.fmt_age(added, now=now)


def get_file_thumbnail(path: str, size: int = 30, dpr: float = 1.0) -> QPixmap:
    """Ortak shelf.get_file_thumbnail motoruna yönlendirir."""
    return shelf.get_file_thumbnail(path, size=size, dpr=dpr, sync=True)


# ============================================================================ FileRackStore (ShelfStore Köprüsü)
class FileRackStore:
    """Geriye dönük uyumlu FileRackStore; varsayılan yolda ortak ShelfStore'a bağlanır."""

    def __init__(
        self,
        path: Optional[Path] = None,
        max_items: int = MAX_ITEMS,
        *,
        backing_store: Optional[shelf.ShelfStore] = None,
    ) -> None:
        if backing_store is not None:
            self._store = backing_store
            self._max_items = backing_store.max_items
        elif path is None:
            self._store = shelf.get_shared_store()
            self._max_items = self._store.max_items
        else:
            self._max_items = max(1, int(max_items))
            self._store = shelf.ShelfStore(Path(path), max_items=self._max_items, auto_migrate=False)
        self._path = self._store._path
        self._lock = self._store._lock

    @property
    def _items(self) -> List[Dict[str, Any]]:
        return self._store._items

    @_items.setter
    def _items(self, val: List[Dict[str, Any]]) -> None:
        self._store._items = val

    def _save(self) -> None:
        self._store._save()

    def items(self) -> List[Dict[str, Any]]:
        return self._store.items()[:self._max_items]

    def count(self) -> int:
        return len(self.items())

    def add_paths(self, paths: List[str]) -> int:
        """Yeni yolları ekler; son verilen yol başa gelir (eski FileRackStore sırası korunur)."""
        ordered = list(reversed([p for p in (paths or []) if p]))
        if not ordered:
            return 0
        return self._store.add_paths(ordered, source="drop")

    def add_file(self, path: str) -> bool:
        return self.add_paths([path]) > 0

    def remove(self, path: str) -> bool:
        return self._store.remove(path)

    def toggle_pin(self, path: str) -> bool:
        return self._store.toggle_pin(path)

    def clear(self, keep_pinned: bool = True) -> None:
        self._store.clear(keep_pinned=keep_pinned)


# ============================================================================ FileRackWidget (Opak Köprü Panel)
class FileRackWidget(ps.PopoverBase):
    """Ortak ShelfStore üzerine bağlı, opak panel_style Dosya Rafı uyumluluk paneli."""

    WIDTH: int = int(ps.PANEL_W)
    file_selected = Signal(str)
    file_opened = Signal(str)
    closed = Signal()
    changed = Signal()

    def __init__(
        self,
        store: Optional[Any] = None,
        parent: Optional[QWidget] = None,
        dock: Optional[Any] = None,
    ) -> None:
        super().__init__(
            parent,
            activate_on_show=True,
            outside_click_close=False,
            recently_closed_ms=250.0,
        )
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        self.dock = dock
        if store is not None:
            if isinstance(store, shelf.ShelfStore):
                self._store: Any = FileRackStore(backing_store=store)
            else:
                self._store = store
        elif dock is not None and isinstance(getattr(dock, "shelf_store", None), shelf.ShelfStore):
            self._store = FileRackStore(backing_store=dock.shelf_store)
        else:
            self._store = FileRackStore()

        self._items: List[Dict[str, Any]] = []
        self._rects: Dict[str, QRectF] = {}
        self._row_rects: List[QRectF] = []
        self._pin_rects: List[QRectF] = []
        self._rm_rects: List[QRectF] = []
        self._list_rect = QRectF()
        self._scroll: float = 0.0

        self._hover: Optional[str] = None
        self._drop_hover: bool = False
        self._press_idx: Optional[int] = None
        self._press_pos = QPointF()
        self._dragging: bool = False
        self.selected_path: Optional[str] = None
        self.guard_log: List[str] = []

        self.refresh()

    # ------------------------------------------------------------ veri & boyut
    def show_widget(self) -> None:
        self.refresh()
        self.show()
        self.raise_()
        self.activateWindow()

    def hide_widget(self) -> None:
        self.hide()
        self.closed.emit()

    def clear_files(self) -> None:
        self.clear()

    def closeEvent(self, event: Any) -> None:
        self.closed.emit()
        super().closeEvent(event)

    def _max_scroll(self) -> float:
        total = len(self._items) * ROW_H
        visible = min(len(self._items), MAX_VISIBLE_ROWS) * ROW_H
        return max(0.0, total - visible)

    def refresh(self) -> None:
        max_cap = getattr(self._store, "_max_items", MAX_ITEMS)
        self._items = self._store.items()[:max_cap]
        self._scroll = max(0.0, min(self._max_scroll(), self._scroll))
        self._layout()
        self.resize(self.WIDTH, self.compute_height())
        self.update()

    def items(self) -> List[Dict[str, Any]]:
        return list(self._items)

    def count(self) -> int:
        return len(self._items)

    def compute_height(self) -> int:
        n = min(len(self._items), MAX_VISIBLE_ROWS)
        body = EMPTY_H if n == 0 else (n * ROW_H)
        card_h = 2 * 12.0 + OVERLINE_H + body
        return int(round(ps.PAD + ps.HEADER_H + ps.GAP + card_h + ps.GAP + ps.FOOTER_H + ps.PAD))

    def _target_pos(self) -> QPoint:
        return ps.compute_anchor_pos(self._anchor_global, self.width(), self.height())

    def show_for(self, anchor_global: Optional[QRectF], *args: Any, switch_from_x: Optional[int] = None, **kw: Any) -> None:
        self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
        self._scroll = 0.0
        self.refresh()
        self.resize(self.WIDTH, self.compute_height())
        self._animate_in(switch_from_x)

    # ------------------------------------------------------------ yerleşim
    def _layout(self) -> None:
        w = float(self.WIDTH)
        y = ps.PAD

        self._rects["hdr"] = QRectF(ps.PAD, y, w - 2 * ps.PAD, ps.HEADER_H)
        self._rects["close"] = QRectF(
            w - ps.PAD - ps.CLOSE_SZ,
            y + (ps.HEADER_H - ps.CLOSE_SZ) / 2.0,
            ps.CLOSE_SZ,
            ps.CLOSE_SZ,
        )
        y += ps.HEADER_H + ps.GAP

        vis_n = min(len(self._items), MAX_VISIBLE_ROWS)
        body_h = EMPTY_H if vis_n == 0 else (vis_n * ROW_H)
        card_pad = 12.0
        card_h = 2 * card_pad + OVERLINE_H + body_h
        self._rects["card"] = QRectF(ps.PAD, y, w - 2 * ps.PAD, card_h)

        card_in_x = ps.PAD + card_pad
        card_in_w = w - 2 * (ps.PAD + card_pad)
        self._rects["clear"] = QRectF(card_in_x + card_in_w - 60.0, y + card_pad, 60.0, OVERLINE_H)

        list_y = y + card_pad + OVERLINE_H
        self._list_rect = QRectF(card_in_x, list_y, card_in_w, body_h)

        self._row_rects.clear()
        self._pin_rects.clear()
        self._rm_rects.clear()

        scrollable = self._max_scroll() > 0.0
        row_w = card_in_w - (8.0 if scrollable else 0.0)
        self._scroll = max(0.0, min(self._max_scroll(), self._scroll))
        row_y = list_y - self._scroll
        for _ in range(len(self._items)):
            rf = QRectF(card_in_x, row_y, row_w, ROW_H)
            self._row_rects.append(rf)
            btn_sz = 24.0
            btn_cy = row_y + (ROW_H - btn_sz) / 2.0
            rm_r = QRectF(rf.right() - btn_sz - 2.0, btn_cy, btn_sz, btn_sz)
            pin_r = QRectF(rm_r.left() - btn_sz - 2.0, btn_cy, btn_sz, btn_sz)
            self._rm_rects.append(rm_r)
            self._pin_rects.append(pin_r)
            row_y += ROW_H

        y += card_h + ps.GAP
        fr = QRectF(ps.PAD, y, w - 2 * ps.PAD, ps.FOOTER_H)
        self._rects["footer"] = fr
        f_btn = ps.font(11.0, QFont.Weight.Medium)
        tw = QFontMetricsF(f_btn).horizontalAdvance("Kapat")
        btn_w = min(tw + 16.0, max(32.0, fr.width() * 0.55))
        btn_h = min(22.0, max(0.0, fr.height() - 3.0))
        cy = fr.top() + 3.0 + max(0.0, fr.height() - 3.0) / 2.0
        self._rects["footer_close"] = QRectF(fr.right() - btn_w, cy - btn_h / 2.0, btn_w, btn_h)

    # ------------------------------------------------------------ isabet
    def _hit(self, pos: QPointF) -> Optional[str]:
        for k in ("close", "footer_close", "clear"):
            r = self._rects.get(k)
            if r is not None and r.contains(pos):
                return k
        if not self._list_rect.contains(pos):
            return None
        for i, r in enumerate(self._row_rects):
            if r.contains(pos):
                if self._rm_rects[i].contains(pos):
                    return f"rm:{i}"
                if self._pin_rects[i].contains(pos):
                    return f"pin:{i}"
                return f"row:{i}"
        return None

    # ------------------------------------------------------------ eylemler & sürükle-bırak
    def select_file(self, path: str) -> None:
        self.selected_path = path
        self.file_selected.emit(path)
        self.file_opened.emit(path)
        if self.dock is not None and hasattr(self.dock, "file_selected"):
            try:
                self.dock.file_selected.emit(path)
            except Exception:
                pass

    def add_file(self, path: str) -> bool:
        ok = self._store.add_file(path)
        if ok:
            self._after_change()
        return ok

    def add_paths(self, paths: List[str]) -> int:
        n = self._store.add_paths(paths)
        if n > 0:
            self._after_change()
        return n

    def remove_file(self, path: str) -> bool:
        ok = self._store.remove(path)
        if ok:
            self._after_change()
        return ok

    def toggle_pin(self, path: str) -> bool:
        res = self._store.toggle_pin(path)
        self._after_change()
        return res

    def clear(self, keep_pinned: bool = True) -> None:
        self._store.clear(keep_pinned=keep_pinned)
        self._after_change()

    def _after_change(self) -> None:
        self.refresh()
        self.changed.emit()

    def _start_drag(self, path: str) -> None:
        if not _real_ui_allowed():
            self.guard_log.append("drag")
            return
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(path)])
        drag = QDrag(self)
        drag.setMimeData(md)
        match = next((it for it in self._items if _norm_path(it["path"]) == _norm_path(path)), {"path": path, "name": os.path.basename(path)})
        pm = shelf._build_drag_pixmap([match], dpr=float(self.devicePixelRatioF()))
        if not pm.isNull():
            drag.setPixmap(pm)
            drag.setHotSpot(QPoint(18, 22))
        self._dragging = True
        try:
            drag.exec(Qt.DropAction.CopyAction)
        finally:
            self._dragging = False

    # ------------------------------------------------------------ Qt Olayları
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            self._drop_hover = True
            self.update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        if self._drop_hover:
            self._drop_hover = False
            self.update()
        event.accept()

    def dropEvent(self, event) -> None:
        self._drop_hover = False
        urls = event.mimeData().urls()
        paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()
        else:
            self.update()
            event.ignore()

    def wheelEvent(self, event) -> None:
        if self._max_scroll() > 0.0 and self._list_rect.contains(event.position()):
            step = 44.0 if event.angleDelta().y() < 0 else -44.0
            ns = max(0.0, min(self._max_scroll(), self._scroll + step))
            if ns != self._scroll:
                self._scroll = ns
                self._layout()
                self.update()
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        h = self._hit(pos)
        self._press_idx = None

        if h in ("close", "footer_close"):
            self.hide_animated()
        elif h == "clear":
            self.clear(keep_pinned=True)
        elif h and h.startswith("pin:"):
            idx = int(h[4:])
            if 0 <= idx < len(self._items):
                self.toggle_pin(self._items[idx]["path"])
        elif h and h.startswith("rm:"):
            idx = int(h[3:])
            if 0 <= idx < len(self._items):
                self.remove_file(self._items[idx]["path"])
        elif h and h.startswith("row:"):
            idx = int(h[4:])
            if 0 <= idx < len(self._items):
                self._press_idx = idx
                self._press_pos = QPointF(pos)
                self.select_file(self._items[idx]["path"])
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._press_idx is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if (pos - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                idx = self._press_idx
                self._press_idx = None
                if 0 <= idx < len(self._items):
                    self._start_drag(self._items[idx]["path"])
                event.accept()
                return
        h = self._hit(pos)
        self._set_hand_cursor(h is not None)
        if h != self._hover:
            self._hover = h
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._press_idx = None
        super().mouseReleaseEvent(event)

    # ------------------------------------------------------------ Çizim (Opak panel_style)
    def render_to_image(self, dpr: float = 1.0) -> QImage:
        self._layout()
        for it in self._items:
            if not it.get("is_dir", False) and str(it.get("ext", "")).lower() in shelf.IMAGE_EXTS:
                shelf.get_file_thumbnail(it["path"], size=36, dpr=dpr, is_dir=False, ext=it.get("ext", ""), sync=True)
        w = max(1, int(round(self.width() * dpr)))
        h = max(1, int(round(self.height() * dpr)))
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._paint(p)
        p.end()
        return img

    def paintEvent(self, _event: QEvent) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        dpr = p.device().devicePixelRatioF() if hasattr(p.device(), "devicePixelRatioF") else 1.0

        # Opak panel kabuğu
        ps.draw_panel_shell(p, QRectF(0, 0, w, h))

        hdr_r = self._rects["hdr"]
        max_cap = getattr(self._store, "_max_items", MAX_ITEMS)
        chip_txt = f"{len(self._items)}/{max_cap}"
        ps.draw_header(
            p,
            hdr_r,
            "Dosya rafı",
            icon=shelf.ShelfPanel._draw_header_icon,
            chip=chip_txt,
            chip_dot=ps.ACCENT if self._items else None,
            close_hover=(self._hover == "close"),
        )

        card_r = self._rects["card"]
        clear_label = "Temizle" if any(not it.get("pinned", False) for it in self._items) else ""
        ps.draw_card(p, card_r, overline="Son Dosyalar", overline_right=clear_label)

        lr = self._list_rect
        if not self._items:
            p.save()
            box = lr.adjusted(2.0, 2.0, -2.0, -2.0)
            p.setPen(QPen(ps.ACCENT if self._drop_hover else QColor(255, 255, 255, 34), 1.0, Qt.PenStyle.DashLine))
            p.setBrush(QColor(110, 168, 254, 20) if self._drop_hover else QColor(255, 255, 255, 6))
            p.drawRoundedRect(box, 8.0, 8.0)
            p.setFont(ps.font(12.0, QFont.Weight.Medium))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, "Dosyaları buraya sürükleyin")
            p.restore()
        else:
            p.save()
            p.setClipRect(lr)
            f_name = ps.font(12.5, QFont.Weight.DemiBold)
            f_meta = ps.font(10.5, QFont.Weight.Normal)
            fm_name = QFontMetricsF(f_name)
            fm_meta = QFontMetricsF(f_meta)

            for i, it in enumerate(self._items):
                if i >= len(self._row_rects):
                    break
                r = self._row_rects[i]
                if r.bottom() <= lr.top() or r.top() >= lr.bottom():
                    continue
                is_hov = self._hover in (f"row:{i}", f"pin:{i}", f"rm:{i}")

                if is_hov:
                    p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
                    p.setBrush(QColor(255, 255, 255, 14))
                    p.drawRoundedRect(r.adjusted(0.5, 1.5, -0.5, -1.5), 6.0, 6.0)

                icon_sz = 36
                ix = r.left() + 6.0
                iy = r.center().y() - icon_sz / 2.0
                is_dir = bool(it.get("is_dir", False))
                ext = str(it.get("ext", ""))
                pm = shelf.get_file_thumbnail(it["path"], size=icon_sz, dpr=dpr, is_dir=is_dir, ext=ext, sync=False)
                if not pm.isNull():
                    p.drawPixmap(QPointF(ix, iy), pm)

                tx = ix + icon_sz + 10.0
                pin_r = self._pin_rects[i]
                tw = max(20.0, pin_r.left() - 6.0 - tx)

                p.setFont(f_name)
                p.setPen(ps.TEXT if is_hov else ps.TEXT_BODY)
                p.drawText(
                    QRectF(tx, r.top() + 7.0, tw, 18.0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    fm_name.elidedText(str(it.get("name", "")), Qt.TextElideMode.ElideMiddle, tw),
                )

                p.setFont(f_meta)
                p.setPen(ps.TEXT_MUTED)
                parent_lbl = str(it.get("parent") or shelf._parent_label(it["path"]))
                parts = [fmt_size(it.get("size"), is_dir)]
                if parent_lbl:
                    parts.append(parent_lbl)
                meta_str = " · ".join(parts)
                p.drawText(
                    QRectF(tx, r.top() + 27.0, tw, 16.0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    fm_meta.elidedText(meta_str, Qt.TextElideMode.ElideRight, tw),
                )

                pr = self._pin_rects[i]
                hp = self._hover == f"pin:{i}"
                is_pin = bool(it.get("pinned", False))
                if hp:
                    p.setPen(QPen(QColor(255, 204, 102, 120) if is_pin else ps.BUTTON_BORDER, 1.0))
                    p.setBrush(QColor(255, 204, 102, 34) if is_pin else ps.BUTTON_HOVER)
                    p.drawRoundedRect(pr.adjusted(1.0, 1.0, -1.0, -1.0), 6.0, 6.0)
                if is_pin or is_hov:
                    shelf._r37_pin_glyph(p, pr.center(), is_pin, hp)

                rm = self._rm_rects[i]
                hr = self._hover == f"rm:{i}"
                if hr:
                    p.setPen(QPen(QColor(255, 69, 58, 128), 1.0))
                    p.setBrush(QColor(255, 69, 58, 38))
                    p.drawRoundedRect(rm.adjusted(1.0, 1.0, -1.0, -1.0), 6.0, 6.0)
                if is_hov:
                    shelf._r37_cross(p, rm.center(), hr, color=QColor("#FF8D86") if hr else None)

                if i < len(self._items) - 1 and r.bottom() > lr.top() + 2.0 and r.bottom() < lr.bottom() - 1.0:
                    p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
                    p.drawLine(QPointF(tx, r.bottom()), QPointF(r.right() - 4.0, r.bottom()))
            p.restore()

            if self._max_scroll() > 0.0:
                p.save()
                track = QRectF(lr.right() - 3.5, lr.top() + 2.0, 3.0, lr.height() - 4.0)
                thumb_h = max(20.0, track.height() * lr.height() / (len(self._items) * ROW_H))
                thumb_y = track.top() + (track.height() - thumb_h) * self._scroll / self._max_scroll()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 56))
                p.drawRoundedRect(QRectF(track.left(), thumb_y, track.width(), thumb_h), 1.5, 1.5)
                p.restore()

        fr = self._rects["footer"]
        btn_r = ps.draw_footer(
            p,
            fr,
            "Tıklayarak seçin · Sürükleyip bırakın",
            "Kapat",
            button_hover=(self._hover in ("close", "footer_close")),
        )
        if btn_r is not None:
            self._rects["footer_close"] = QRectF(btn_r)


FileRackPanel = FileRackWidget
FileRack = FileRackWidget

_rack_instance: Optional[FileRackWidget] = None


def get_file_rack_instance(parent: Optional[QWidget] = None) -> FileRackWidget:
    global _rack_instance
    if _rack_instance is None:
        _rack_instance = FileRackWidget(parent=parent)
    return _rack_instance


def show_file_rack(parent: Optional[QWidget] = None) -> FileRackWidget:
    widget = get_file_rack_instance(parent=parent)
    widget.show_widget()
    return widget


def open_file_rack(parent: Optional[QWidget] = None) -> FileRackWidget:
    return show_file_rack(parent=parent)
