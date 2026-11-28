"""Şerit Bildirim Alanı (sistem tepsisi) paneli — v22 kompakt simge ızgarası.

Windows 11 gizli simge flyout'u hissi: başlıksız, kartsız, footersız opak
#141518 kabuk; 44 px hücreler halinde 5 sütunlu simge ızgarası, altta tek
26 px etiket satırı (hover/odaklı öğenin temiz adı; hiçbiri değilse 'N simge';
liste boşsa kompakt 'Gizli simge yok'). DPR uyumlu 24 px gerçek simge + genel
glif yedeği korunur. Türkçe ad temizleme, kaydırma ve klavye gezinmesi korunur;
veri yoksa uydurma yapılmaz. Ağır işler GUI iş parçacığı dışındadır.
"""

from __future__ import annotations

from pathlib import Path
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QWidget

_serit_dir = str(Path(__file__).resolve().parent)
if _serit_dir not in sys.path:
    sys.path.insert(0, _serit_dir)

import panel_style as ps  # noqa: E402

try:
    import sources  # noqa: E402
    import winapi  # noqa: E402
except Exception:
    sources = None
    winapi = None


def _log_err(source: str, exc: Exception) -> None:
    """Log an exception through sources.log_err if available."""
    if sources and hasattr(sources, "log_err"):
        try:
            sources.log_err(source, exc)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Ad temizleme ve Türkçe durum yardımcıları (diğer modüller bunları içe aktarır)
# ---------------------------------------------------------------------------

KNOWN_NAME_MAP: Dict[str, str] = {
    "nvidia settings": "NVIDIA Ayarları",
    "windows security": "Windows Güvenlik",
    "securityhealthsystray": "Windows Güvenlik",
    "whatsapp.root": "WhatsApp",
    "whatsapp": "WhatsApp",
    "dsatray": "Intel Destek Asistanı",
    "powertoys awake": "PowerToys Awake",
    "dikte · türkçe": "Dikte · Türkçe",
    "dikte": "Dikte · Türkçe",
}

STATUS_MAP: List[Tuple[str, str]] = [
    ("not signed in", "Oturum açılmadı"),
    ("no actions needed", "İşlem gerekmiyor"),
    ("up to date", "Güncel"),
]


def clean_tray_name(item: Any) -> str:
    """Return Turkish, short display name from item['name'] / item['tooltip'] / item['exe'].

    Rules:
    - Drop English status suffixes after ' - ', ' – ', ' — '.
    - Drop version numbers (e.g. 'PowerToys v0.98.1' -> 'PowerToys').
    - Map known system / app names to Turkish equivalents.
    - Strip trailing '.exe'.
    - Never return empty string (fallback to exe base name, then 'Uygulama').
    """
    if not isinstance(item, dict):
        return "Uygulama"

    raw_name = item.get("name")
    raw_tip = item.get("tooltip")
    raw_exe = item.get("exe")

    # Pick candidate string
    s = ""
    for candidate in [raw_name, raw_tip]:
        if candidate and isinstance(candidate, str) and candidate.strip():
            s = candidate.strip()
            break

    if not s and raw_exe and isinstance(raw_exe, str):
        try:
            s = Path(raw_exe).stem
        except Exception:
            s = ""

    if not s:
        return "Uygulama"

    # Strip trailing .exe if present
    if s.lower().endswith(".exe"):
        s = s[:-4].strip()

    # Drop duplicate repeated phrase (e.g. "PowerToys Awake PowerToys Awake" -> "PowerToys Awake")
    s = re.sub(r"^(.{3,})\s+\1$", r"\1", s).strip()

    # Drop English status suffixes after ' - ', ' – ', ' — '
    s = re.split(r"\s+[-–—]\s+", s, maxsplit=1)[0].strip()

    # Drop version numbers (e.g. 'PowerToys v0.98.1' -> 'PowerToys', 'App 1.2.3' -> 'App')
    s = re.sub(r"\s+v\d+(\.\d+)*.*$", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\s+\d+(\.\d+){2,}.*$", "", s).strip()

    # Strip trailing .exe again if leftover
    if s.lower().endswith(".exe"):
        s = s[:-4].strip()

    # Check known names mapping
    low = s.lower()
    if low in KNOWN_NAME_MAP:
        return KNOWN_NAME_MAP[low]

    # Check if exe stem matches known names
    if raw_exe and isinstance(raw_exe, str):
        try:
            exe_stem = Path(raw_exe).stem.lower()
            if exe_stem in KNOWN_NAME_MAP:
                return KNOWN_NAME_MAP[exe_stem]
        except Exception:
            pass

    if not s:
        if raw_exe and isinstance(raw_exe, str):
            try:
                base = Path(raw_exe).stem
                if base:
                    return base
            except Exception:
                pass
        return "Uygulama"

    return s


def tray_status_tr(item: Any) -> str:
    """Return Turkish second line from tooltip status, only for known phrases, else ''."""
    if not isinstance(item, dict):
        return ""

    texts: List[str] = []
    tip = item.get("tooltip")
    if tip and isinstance(tip, str):
        texts.append(tip)
    name = item.get("name")
    if name and isinstance(name, str):
        texts.append(name)

    combined = " ".join(texts).lower()
    for phrase, tr_status in STATUS_MAP:
        if phrase in combined:
            return tr_status
    return ""


def dedupe_tray_items(items: Any) -> List[Dict[str, Any]]:
    """Remove duplicates by cleaned name keeping the first."""
    if not isinstance(items, list):
        return []
    seen = set()
    result: List[Dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        cleaned = clean_tray_name(it).strip().lower()
        if cleaned not in seen:
            seen.add(cleaned)
            result.append(it)
    return result


# ---------------------------------------------------------------------------
# Vektör simge yardımcıları
# ---------------------------------------------------------------------------

def draw_generic_app_glyph(p: QPainter, rect: QRectF) -> None:
    """Draw a clean, platform-neutral vector app window glyph (NO letters)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    box = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    radius = 5.5
    outer_path = ps.rounded(box, radius)

    grad = QLinearGradient(box.left(), box.top(), box.left(), box.bottom())
    grad.setColorAt(0.0, QColor(38, 53, 73))
    grad.setColorAt(1.0, QColor(25, 36, 51))
    p.fillPath(outer_path, grad)

    p.save()
    p.setClipPath(outer_path, Qt.ClipOperation.IntersectClip)
    strip_h = min(6.5, box.height() * 0.28)
    p.fillRect(QRectF(box.left(), box.top(), box.width(), strip_h), QColor(110, 168, 254, 34))
    strip_y = box.top() + strip_h
    p.setPen(QPen(QColor(110, 168, 254, 64), 0.9))
    p.drawLine(QPointF(box.left(), strip_y), QPointF(box.right(), strip_y))
    p.restore()

    p.setPen(QPen(QColor(110, 168, 254, 82), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(outer_path)

    dot_y = box.top() + strip_h * 0.5
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(110, 168, 254, 190))
    p.drawEllipse(QPointF(box.left() + 4.5, dot_y), 1.1, 1.1)
    p.setBrush(QColor(255, 255, 255, 115))
    p.drawEllipse(QPointF(box.left() + 8.0, dot_y), 1.1, 1.1)

    bar_w = max(4.0, box.width() - 8.0)
    p.setBrush(QColor(255, 255, 255, 72))
    p.drawPath(ps.rounded(QRectF(box.left() + 4.0, strip_y + 3.5, bar_w, 3.0), 1.5))
    p.setBrush(QColor(110, 168, 254, 130))
    p.drawPath(ps.rounded(QRectF(box.left() + 4.0, strip_y + 8.5, max(4.0, bar_w * 0.65), 3.0), 1.5))

    p.restore()


# ---------------------------------------------------------------------------
# TrayPanel Widget — v22 kompakt simge ızgarası
# ---------------------------------------------------------------------------

class TrayPanel(ps.PopoverBase):
    """Windows sistem tepsisi simge ızgarası paneli (Windows 11 gizli simge flyout'u)."""

    WIDTH: int = 260            # tam ızgara genişliği (>= 5 öğe); daha az öğede daralır
    RADIUS: float = float(ps.R_PANEL)

    CELL_SZ: float = 44.0       # hücre 44x44
    CELL_GAP: float = 4.0       # hücreler arası boşluk
    CELLS_PER_ROW: int = 5      # 5 sütun
    GRID_PAD: float = 12.0      # ızgara çevre boşluğu
    ICON_SZ: float = 24.0       # hücre içi ortalı simge
    LABEL_H: float = 26.0       # ızgara altı etiket satırı
    LABEL_GAP: float = 4.0      # ızgara - etiket arası
    MAX_ROWS: int = 4           # 4 satırdan fazlası tekerlekle kaydırılır
    CELL_RADIUS: float = 8.0    # hover/odak hücre köşesi
    MIN_WIDTH: float = 164.0    # etiket satırına ~140 px kalan alt genişlik
    EMPTY_TEXT: str = "Gizli simge yok"
    EMPTY_H: float = GRID_PAD + LABEL_H + GRID_PAD

    # v20/v21 uyumluluk: dock getattr yolunda satır bantı olarak aynı hücre geometrisi
    ROW_HEIGHT: float = 44.0
    ROW_STRIDE: float = 48.0    # CELL_SZ + CELL_GAP

    item_activated = Signal(object, str)   # (item dict, "left" | "right")
    refresh_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            parent,
            activate_on_show=True,
            outside_click_close=False,
            recently_closed_ms=250.0,
        )
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        # Tepsi verisi
        self._items: List[Dict[str, Any]] = []
        self._icons: Dict[str, Any] = {}
        self._scaled_icons: Dict[Tuple[str, float], QPixmap] = {}

        # Etkileşim durumu
        self._hover_idx: int = -1
        self._highlight_idx: int = -1
        self._pressed_idx: int = -1
        self._scroll_y: float = 0.0
        self._right_menu_grace_until: float = 0.0
        self._menu_watch_timer = QTimer(self)
        self._menu_watch_timer.setSingleShot(True)
        self._menu_watch_timer.timeout.connect(self._recheck_after_context_menu)

        # Hit-test dikdörtgenleri
        self._grid_rect: QRectF = QRectF()
        self._label_rect: QRectF = QRectF()
        self._cell_rects: Dict[int, QRectF] = {}

        self._f_label = ps.f_small()
        self._f_empty = ps.f_body()

        self.resize(self.compute_width(), self.compute_height())
        self._layout()

    # ------------------------------------------------------------- yerleşim
    def _cols_needed(self) -> int:
        """Öğe sayısı için gereken sütun sayısı (en çok 5)."""
        if not self._items:
            return 0
        return min(len(self._items), self.CELLS_PER_ROW)

    def _total_rows(self) -> int:
        """Sanal ızgaradaki toplam satır sayısı."""
        if not self._items:
            return 0
        return (len(self._items) + self.CELLS_PER_ROW - 1) // self.CELLS_PER_ROW

    def _visible_rows(self) -> int:
        """Görünen satır sayısı: 4 satırdan fazlası kaydırılır."""
        return min(self._total_rows(), self.MAX_ROWS)

    def _grid_content_size(self) -> Tuple[float, float]:
        """(ızgara içeriği genişlik, dikey olarak kaydırılabilir SANAL ızgara yüksekliği)."""
        cols = self._cols_needed()
        if cols == 0:
            return 0.0, 0.0
        w = cols * self.CELL_SZ + (cols - 1) * self.CELL_GAP
        h = self._total_rows() * self.CELL_SZ + (self._total_rows() - 1) * self.CELL_GAP
        return w, h

    def _visible_grid_h(self) -> float:
        """Görünen ızgara yüksekliği (<= 4 satır)."""
        rows = self._visible_rows()
        if rows == 0:
            return 0.0
        return rows * self.CELL_SZ + (rows - 1) * self.CELL_GAP

    def compute_width(self) -> int:
        """Genişlik: 5x44 + 4x4 + 24 = 260; daha az öğe → daralır; etiket ~140 px alt sınır."""
        cols = self._cols_needed()
        if cols == 0:
            return int(round(self.MIN_WIDTH))
        w = cols * self.CELL_SZ + (cols - 1) * self.CELL_GAP + 2.0 * self.GRID_PAD
        return int(round(max(self.MIN_WIDTH, w)))

    def compute_height(self) -> int:
        """Yükseklik: 12 + ızgara (max 4 satır) + 4 + 26 etiket + 12; boş liste kompakt."""
        if not self._items:
            return int(round(self.EMPTY_H))
        h = self.GRID_PAD + self._visible_grid_h() + self.LABEL_GAP + self.LABEL_H + self.GRID_PAD
        return int(round(h))

    def _layout(self) -> None:
        """Izgara alanını ve hücre dikdörtgenlerini hesaplar (hit-test için)."""
        w = float(self.width())
        if not self._items:
            self._grid_rect = QRectF()
            self._label_rect = QRectF(self.GRID_PAD, self.GRID_PAD,
                                      max(0.0, w - 2.0 * self.GRID_PAD), self.LABEL_H)
            self._cell_rects = {}
            return

        content_w, _total_h = self._grid_content_size()
        gx = (w - content_w) / 2.0 if content_w < w else self.GRID_PAD
        self._grid_rect = QRectF(gx, self.GRID_PAD, content_w, self._visible_grid_h())
        self._label_rect = QRectF(
            self.GRID_PAD,
            self._grid_rect.bottom() + self.LABEL_GAP,
            max(0.0, w - 2.0 * self.GRID_PAD),
            self.LABEL_H,
        )

        self._cell_rects = {}
        for idx in range(len(self._items)):
            self._cell_rects[idx] = self._cell_rect(idx)

    def _target_pos(self) -> QPoint:
        """Tepsinin SAĞ kenarına hizalı hedef konum (alt dock: yukarı, üst şerit: aşağı açılır)."""
        if self._anchor_global is None:
            return QPoint(100, 100)
        below = ps.upper_anchor_pos(self._anchor_global, self.width(), self.height(), align="right")
        if below is not None:
            return below
        tx = int(self._anchor_global.right() - self.width())
        ty = int(self._anchor_global.top() - self.height() - ps.ANCHOR_GAP)

        screen = QGuiApplication.screenAt(self._anchor_global.center().toPoint())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geom = screen.availableGeometry()
            m = 8
            min_x = geom.left() + m
            max_x = geom.right() - self.width() - m
            tx = max(min_x, min(max_x, tx)) if max_x >= min_x else min_x
            min_y = geom.top() + m
            max_y = geom.bottom() - self.height() - m
            if ty < min_y:
                below_y = int(self._anchor_global.bottom() + ps.ANCHOR_GAP)
                ty = below_y if below_y + self.height() <= geom.bottom() - m else min_y
            elif ty > max_y:
                ty = max_y
        return QPoint(tx, ty)

    def chip_text(self) -> str:
        """Etiket rozeti: simge sayısı ('N simge')."""
        return f"{len(self._items)} simge"

    def set_items(self, items: Any, icons: Any = None) -> None:
        """Tepsi simge listesini ve ikon önbelleğini gösterilecek hale getirir."""
        try:
            raw_list = items if isinstance(items, list) else []
            sanitized: List[Dict[str, Any]] = []
            for it in raw_list:
                if isinstance(it, dict):
                    sanitized.append(it)
                else:
                    sanitized.append({"name": str(it) if it is not None else ""})
            self._items = sanitized

            self._icons = icons if isinstance(icons, dict) else {}
            self._scaled_icons.clear()

            if self._highlight_idx >= len(self._items):
                self._highlight_idx = len(self._items) - 1
            if self._hover_idx >= len(self._items):
                self._hover_idx = -1
            if self._pressed_idx >= len(self._items):
                self._pressed_idx = -1

            max_scroll = max(0.0, self._total_grid_height() - self._visible_grid_h())
            self._scroll_y = max(0.0, min(max_scroll, self._scroll_y))

            self._relayout()
        except Exception as exc:
            _log_err("TrayPanel.set_items", exc)

    def _relayout(self) -> None:
        w = self.compute_width()
        h = self.compute_height()
        if w != self.width() or h != self.height():
            self.resize(w, h)
        self._layout()
        self.update()

    def show_for(self, anchor_global: Optional[QRectF], switch_from_x: Optional[int] = None) -> None:
        """Ancorun sağ kenarına hizalar, yukarı açar; ortak animate_in kullanır."""
        try:
            if anchor_global is not None:
                try:
                    self._anchor_global = QRectF(anchor_global)
                except Exception:
                    self._anchor_global = None
            else:
                self._anchor_global = None

            self.resize(self.compute_width(), self.compute_height())
            self._layout()

            dpr = 1.0
            if self._anchor_global is not None:
                screen = QGuiApplication.screenAt(self._anchor_global.center().toPoint())
                if screen is None:
                    screen = QGuiApplication.primaryScreen()
                if screen is not None:
                    dpr = screen.devicePixelRatio()

            hwnd = int(self.winId())
            if winapi is not None and hasattr(winapi, "set_round_region"):
                try:
                    winapi.set_round_region(hwnd, self.width(), self.height(), int(ps.R_PANEL), dpr)
                except Exception as exc:
                    _log_err("TrayPanel.winapi", exc)

            self._animate_in(switch_from_x)
        except Exception as exc:
            _log_err("TrayPanel.show_for", exc)

    def render_to_image(self, dpr: float = 2.0) -> QImage:
        """Paneli çevrimdışı yüksek DPI görüntüye çizer (ARGB32)."""
        img = QImage(
            max(1, int(self.width() * dpr)),
            max(1, int(self.height() * dpr)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._paint_content(p)
        finally:
            p.end()
        return img

    # -------------------------------------------------- ızgara yardımcıları
    def _total_grid_height(self) -> float:
        """SANAL ızgara yüksekliği (tüm satırlar)."""
        return self._grid_content_size()[1]

    def _cell_rect(self, idx: int) -> QRectF:
        """Öğenin görünen hücre dikdörtgeni (yerel koordinat, kaydırma dahil)."""
        if self._grid_rect.isNull() or idx < 0 or idx >= len(self._items):
            return QRectF()
        col = idx % self.CELLS_PER_ROW
        row = idx // self.CELLS_PER_ROW
        x = self._grid_rect.left() + col * self.ROW_STRIDE
        y = self._grid_rect.top() + row * self.ROW_STRIDE - self._scroll_y
        return QRectF(x, y, self.CELL_SZ, self.CELL_SZ)

    def _cell_at_point(self, pos: QPointF) -> int:
        """Yerel koordinattan hücre indeksi; yoksa -1."""
        if self._grid_rect.isNull() or not self._grid_rect.contains(pos):
            return -1
        for idx in sorted(self._cell_rects.keys()):
            r = self._cell_rects[idx]
            if r.isValid() and r.contains(pos):
                return idx
        return -1

    def item_anchor_global(self, item: Any) -> Optional[QRectF]:
        """Öğenin hücresinin GLOBAL dikdörtgeni (sağ tık menüsü bunun üzerine çapa lanır)."""
        try:
            if not self._items or item not in self._items:
                return None
            idx = self._items.index(item)
            r = self._cell_rect(idx)
            if r.isNull():
                return None
            c = r.center()
            gc = self.mapToGlobal(QPoint(int(c.x()), int(c.y())))
            return QRectF(float(gc.x() - self.CELL_SZ / 2.0),
                          float(gc.y() - self.CELL_SZ / 2.0),
                          self.CELL_SZ, self.CELL_SZ)
        except Exception as exc:
            _log_err("TrayPanel.item_anchor_global", exc)
            return None

    def _ensure_cell_visible(self, idx: int) -> None:
        """Klavye gezinmesinde hücrenin satırını görünür aralığa kaydırır."""
        if idx < 0 or not self._items or idx >= len(self._items):
            return
        row = idx // self.CELLS_PER_ROW
        row_top = row * self.ROW_STRIDE
        row_bottom = row_top + self.CELL_SZ
        vis_h = self._visible_grid_h()
        max_scroll = max(0.0, self._total_grid_height() - vis_h)

        if row_top < self._scroll_y:
            self._scroll_y = float(row_top)
        elif row_bottom > self._scroll_y + vis_h:
            self._scroll_y = min(max_scroll, float(row_bottom - vis_h))

    # ------------------------------------------------------------------ olaylar
    def keyPressEvent(self, event) -> None:
        try:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.hide_animated()
                event.accept()
                return

            n = len(self._items)
            moved = False
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Left, Qt.Key.Key_Right) and n:
                if self._highlight_idx < 0:
                    self._highlight_idx = 0 if key in (
                        Qt.Key.Key_Down, Qt.Key.Key_Right) else n - 1
                    moved = True
                elif key == Qt.Key.Key_Down:
                    self._highlight_idx = min(n - 1, self._highlight_idx + self.CELLS_PER_ROW)
                    moved = True
                elif key == Qt.Key.Key_Up:
                    self._highlight_idx = max(0, self._highlight_idx - self.CELLS_PER_ROW)
                    moved = True
                elif key == Qt.Key.Key_Right:
                    self._highlight_idx = min(n - 1, self._highlight_idx + 1)
                    moved = True
                else:
                    self._highlight_idx = max(0, self._highlight_idx - 1)
                    moved = True
                if moved:
                    self._ensure_cell_visible(self._highlight_idx)
                    self._layout()
                    self.update()
                    event.accept()
                    return

            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if 0 <= self._highlight_idx < n:
                    item = self._items[self._highlight_idx]
                    self.item_activated.emit(item, "left")
                    self.hide_animated()
                    event.accept()
                    return

            is_menu_key = key == Qt.Key.Key_Menu or (
                key == Qt.Key.Key_F10 and bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            )
            if is_menu_key:
                if 0 <= self._highlight_idx < n:
                    item = self._items[self._highlight_idx]
                    self._right_menu_grace_until = time.monotonic() + 0.35
                    self._menu_watch_timer.start(150)
                    self.item_activated.emit(item, "right")
                    event.accept()
                    return
        except Exception as exc:
            _log_err("TrayPanel.keyPressEvent", exc)

        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        try:
            pos = event.position()
            button = event.button()

            hit_idx = self._cell_at_point(pos)
            if button == Qt.MouseButton.LeftButton:
                if 0 <= hit_idx < len(self._items):
                    self._pressed_idx = hit_idx
                    item = self._items[hit_idx]
                    self.update()
                    self.item_activated.emit(item, "left")
                    self.hide_animated()
                    event.accept()
                    return

            elif button == Qt.MouseButton.RightButton:
                if 0 <= hit_idx < len(self._items):
                    item = self._items[hit_idx]
                    self._right_menu_grace_until = time.monotonic() + 0.35
                    self._menu_watch_timer.start(150)
                    self.item_activated.emit(item, "right")
                    event.accept()
                    return
        except Exception as exc:
            _log_err("TrayPanel.mousePressEvent", exc)

        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        try:
            if self._pressed_idx >= 0:
                self._pressed_idx = -1
                self.update()
                event.accept()
                return
        except Exception as exc:
            _log_err("TrayPanel.mouseReleaseEvent", exc)

        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:
        try:
            pos = event.position()
            old_hover = self._hover_idx
            self._hover_idx = self._cell_at_point(pos)
            self._set_hand_cursor(self._hover_idx >= 0)
            if old_hover != self._hover_idx:
                self.update()
        except Exception as exc:
            _log_err("TrayPanel.mouseMoveEvent", exc)

        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_idx = -1
        self._pressed_idx = -1
        self.update()
        super().leaveEvent(event)

    def _has_open_action_menu(self) -> bool:
        """Return True while a child context ActionMenu is open or just triggered."""
        if time.monotonic() < self._right_menu_grace_until:
            return True
        try:
            for w in QApplication.topLevelWidgets():
                if type(w).__name__ in ("ActionMenu", "AgContextMenu"):
                    is_open_fn = getattr(w, "is_open", None)
                    if callable(is_open_fn) and is_open_fn():
                        return True
                    if w.isVisible() and not getattr(w, "_is_closing", False):
                        return True
        except Exception:
            pass
        return False

    def _handle_deactivation(self) -> None:
        """Alt ActionMenu açıkken aktivasyon kaybında TrayPanel'i kapatma."""
        if self._has_open_action_menu():
            if not self._menu_watch_timer.isActive():
                self._menu_watch_timer.start(120)
            return
        super()._handle_deactivation()

    def _recheck_after_context_menu(self) -> None:
        if not self.isVisible() or self._is_closing:
            return
        if self._has_open_action_menu():
            self._menu_watch_timer.start(120)
            return
        if not self.isActiveWindow():
            super()._handle_deactivation()

    def hideEvent(self, event) -> None:
        self._right_menu_grace_until = 0.0
        self._menu_watch_timer.stop()
        super().hideEvent(event)

    def wheelEvent(self, event) -> None:
        try:
            vis_h = self._visible_grid_h()
            max_scroll = max(0.0, self._total_grid_height() - vis_h)

            if max_scroll > 0.0:
                step = (event.angleDelta().y() / 120.0) * self.ROW_STRIDE
                self._scroll_y = max(0.0, min(max_scroll, self._scroll_y - step))
                self._layout()
                self._hover_idx = self._cell_at_point(event.position())
                self.update()
                event.accept()
                return
        except Exception as exc:
            _log_err("TrayPanel.wheelEvent", exc)

        super().wheelEvent(event)

    # ------------------------------------------------------------------ çizim
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._paint_content(p)
        except Exception as exc:
            _log_err("TrayPanel.paintEvent", exc)
        finally:
            p.end()

    def _get_scaled_icon(self, item: Dict[str, Any], dpr: float) -> Optional[QPixmap]:
        """Öğe için DPR uyumlu 24 px simge; yoksa None."""
        name = str(item.get("name") or "")
        cache_key = (name, dpr)
        if cache_key in self._scaled_icons:
            return self._scaled_icons[cache_key]

        pm = None
        if name in self._icons:
            pm = self._icons[name]
        elif item.get("tooltip") and str(item["tooltip"]) in self._icons:
            pm = self._icons[str(item["tooltip"])]
        elif item.get("exe") and str(item["exe"]) in self._icons:
            pm = self._icons[str(item["exe"])]

        if isinstance(pm, QPixmap) and not pm.isNull():
            target_px = int(round(self.ICON_SZ * dpr))
            scaled = pm.scaled(
                target_px,
                target_px,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            scaled.setDevicePixelRatio(dpr)
            self._scaled_icons[cache_key] = scaled
            return scaled

        return None

    def _paint_cell(self, p: QPainter, cell: QRectF, idx: int, item: Dict[str, Any], dpr: float) -> None:
        is_hover = idx == self._hover_idx
        is_pressed = idx == self._pressed_idx
        is_kbd = idx == self._highlight_idx

        # Hücre zemini: basılı / hover / klavye odağı (Control Center mavi cam dili)
        if is_pressed:
            p.setPen(QPen(QColor(110, 168, 254, 135), 1.0))
            p.setBrush(QColor(110, 168, 254, 48))
            p.drawPath(ps.rounded(cell.adjusted(0.5, 0.5, -0.5, -0.5), self.CELL_RADIUS))
        elif is_hover:
            p.setPen(QPen(QColor(110, 168, 254, 96), 1.0))
            p.setBrush(QColor(110, 168, 254, 28))
            p.drawPath(ps.rounded(cell.adjusted(0.5, 0.5, -0.5, -0.5), self.CELL_RADIUS))
            p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawLine(
                QPointF(cell.left() + self.CELL_RADIUS, cell.top() + 1.0),
                QPointF(cell.right() - self.CELL_RADIUS, cell.top() + 1.0),
            )
        elif is_kbd:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(110, 168, 254, 16))
            p.drawPath(ps.rounded(cell, self.CELL_RADIUS))

        # Klavye odağı: net 1.5 px ACCENT halkası
        if is_kbd:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(ps.ACCENT, 1.5))
            p.drawPath(ps.rounded(cell.adjusted(0.75, 0.75, -0.75, -0.75), self.CELL_RADIUS))

        # Simge: gerçek 24 px icon ortalı, yoksa genel uygulama glifi
        pm = self._get_scaled_icon(item, dpr)
        if pm is not None:
            pm_w = pm.width() / max(1.0, pm.devicePixelRatio())
            pm_h = pm.height() / max(1.0, pm.devicePixelRatio())
            ix = cell.center().x() - pm_w / 2.0
            iy = cell.center().y() - pm_h / 2.0
            p.drawPixmap(QPointF(ix, iy), pm)
        else:
            gr = QRectF(cell.center().x() - self.ICON_SZ / 2.0 + 0.5,
                        cell.center().y() - self.ICON_SZ / 2.0 + 0.5,
                        self.ICON_SZ - 1.0, self.ICON_SZ - 1.0)
            draw_generic_app_glyph(p, gr)

    def _paint_label(self, p: QPainter) -> None:
        """Izgara altı tek etiket satırı: temiz ad (hover/odak), 'N simge', 'Gizli simge yok'."""
        r = self._label_rect
        if r.isNull():
            return
        p.save()
        p.setPen(QPen(ps.FOOTER_LINE, 1.0))
        p.drawLine(QPointF(r.left() + 2.0, r.top()), QPointF(r.right() - 2.0, r.top()))

        n = len(self._items)
        idx = self._hover_idx if 0 <= self._hover_idx < n else (
            self._highlight_idx if 0 <= self._highlight_idx < n else -1)

        text_r = r.adjusted(0.0, 2.0, 0.0, 0.0)
        if idx >= 0:
            item = self._items[idx]
            name = clean_tray_name(item)
            f_name = ps.font(11.5, QFont.Weight.Medium)
            fm_name = QFontMetricsF(f_name)
            status = tray_status_tr(item) if text_r.width() >= 200.0 else ""
            if status:
                f_st = ps.font(10.0, QFont.Weight.Normal)
                fm_st = QFontMetricsF(f_st)
                st_w = min(fm_st.horizontalAdvance(status), max(20.0, text_r.width() * 0.48))
                st_rect = QRectF(text_r.right() - st_w, text_r.top(), st_w, text_r.height())
                p.setFont(f_st)
                p.setPen(ps.OK if status == "Güncel" else ps.TEXT_MUTED)
                p.drawText(
                    st_rect,
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                    fm_st.elidedText(status, Qt.TextElideMode.ElideRight, st_w),
                )
                name_w = max(8.0, st_rect.left() - text_r.left() - 8.0)
            else:
                name_w = max(8.0, text_r.width())
            p.setFont(f_name)
            p.setPen(ps.TEXT)
            p.drawText(
                QRectF(text_r.left(), text_r.top(), name_w, text_r.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_name.elidedText(name, Qt.TextElideMode.ElideRight, name_w),
            )
        elif not self._items:
            p.setFont(self._f_label)
            p.setPen(ps.TEXT_MUTED)
            p.drawText(text_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.EMPTY_TEXT)
        else:
            dot_x = text_r.left() + 3.0
            dot_y = text_r.center().y()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ps.ACCENT)
            p.drawEllipse(QPointF(dot_x, dot_y), 2.5, 2.5)

            left_x = dot_x + 7.5
            right_limit = text_r.right()
            if text_r.width() >= 200.0:
                hint = "Sağ tık: menü"
                f_hint = ps.font(9.5, QFont.Weight.Normal)
                fm_hint = QFontMetricsF(f_hint)
                hint_w = fm_hint.horizontalAdvance(hint)
                p.setFont(f_hint)
                p.setPen(QColor(255, 255, 255, 76))
                p.drawText(
                    QRectF(text_r.right() - hint_w, text_r.top(), hint_w, text_r.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                    hint,
                )
                right_limit = text_r.right() - hint_w - 8.0

            p.setFont(self._f_label)
            p.setPen(ps.TEXT_MUTED)
            avail_w = max(8.0, right_limit - left_x)
            fm_lbl = QFontMetricsF(self._f_label)
            p.drawText(
                QRectF(left_x, text_r.top(), avail_w, text_r.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm_lbl.elidedText(self.chip_text(), Qt.TextElideMode.ElideRight, avail_w),
            )
        p.restore()

    def _paint_scroll_indicator(self, p: QPainter) -> None:
        total = self._total_grid_height()
        vis_h = self._visible_grid_h()
        if total <= vis_h + 0.5 or self._grid_rect.isNull():
            return
        max_scroll = total - vis_h
        thumb_h = max(24.0, vis_h * (vis_h / total))
        thumb_y = self._grid_rect.top() + (self._scroll_y / max_scroll) * (vis_h - thumb_h)
        thumb = QRectF(self.width() - 7.0, thumb_y, 3.0, thumb_h)
        p.fillPath(ps.rounded(thumb, 1.5), QColor(255, 255, 255, 70))

    def _paint_content(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        dpr = p.device().devicePixelRatio() if p.device() is not None else 1.0

        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        self._cell_rects = {}
        self._layout()

        if not self._items:
            # Kompakt boş durum: ortada soluk 'Gizli simge yok'
            p.setFont(self._f_empty)
            p.setPen(ps.TEXT_MUTED)
            empty_rect = QRectF(self.GRID_PAD, self.GRID_PAD,
                                max(0.0, w - 2.0 * self.GRID_PAD), self.LABEL_H)
            p.drawText(empty_rect, Qt.AlignmentFlag.AlignCenter, self.EMPTY_TEXT)
            return

        # Izgara: görünür hücreler klibi
        p.save()
        p.setClipRect(self._grid_rect.adjusted(-1.0, -1.0, 1.0, 1.0))
        grid_top = self._grid_rect.top()
        grid_bottom = self._grid_rect.bottom()
        for idx in sorted(self._cell_rects.keys()):
            cell = self._cell_rects[idx]
            if cell.bottom() <= grid_top or cell.top() >= grid_bottom:
                continue
            item = self._items[idx]
            if isinstance(item, dict):
                self._paint_cell(p, cell, idx, item, dpr)
        p.restore()

        self._paint_label(p)

        # Kaydırma göstergesi (yalnız kaydırılırken)
        self._paint_scroll_indicator(p)
