"""updates.py — Şerit dock winget güncelleme denetleyicisi (yalnız kontrol, asla kurmaz).

Parçalar:
  * WINGET_ARGS         — winget listeleme argümanları (kurulum/yükseltme parametresi içermez)
  * run_winget_list     — winget'i arka planda güvenle çalıştırır (test altında engellenir)
  * parse_winget_table  — dil bağımsız winget tablo ayrıştırıcı (Türkçe/İngilizce/ikinci tablo)
  * UpdateChecker       — atomik önbellekli denetleyici (24 sa periyot, hata durumunda 2 sa)
  * draw_updates_badge  — bant rozet çizici (açık tepsiye inen ok + sayaç rozeti)
  * band_width          — bant genişliği (güncelleme varsa 28 px, yoksa 0 px)
  * tooltip             — bant ipucu metni
  * UpdatesPanel        — panel_style bileşenleriyle açılır popup panel
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

_dir = str(Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import logpath
import panel_style as ps
import theme

try:
    import winapi
except Exception:  # pragma: no cover
    winapi = None

# winget listeleme argümanları — ASLA install, --all veya -r içermez
WINGET_ARGS = (
    "winget",
    "upgrade",
    "--include-unknown",
    "--accept-source-agreements",
    "--disable-interactivity",
)

CHECK_PERIOD_S = 24 * 3600.0  # 24 saat
ERROR_RETRY_S = 2 * 3600.0   # 2 saat
BAND_ICON_W = 38.0

_TR_MONTHS = ["", "Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]


def _fmt_checked_at(ts: Optional[float]) -> str:
    """Türkçe tarih/saat biçimi: '30 Eki 23:10'."""
    if ts is None:
        return "—"
    try:
        lt = time.localtime(float(ts))
        month = _TR_MONTHS[lt.tm_mon]
        return f"{lt.tm_mday} {month} {lt.tm_hour:02d}:{lt.tm_min:02d}"
    except Exception:
        return "—"


def _fmt_time_short(ts: Optional[float]) -> str:
    """Kısa saat biçimi: '23:10'."""
    if ts is None:
        return "—"
    try:
        lt = time.localtime(float(ts))
        return f"{lt.tm_hour:02d}:{lt.tm_min:02d}"
    except Exception:
        return "—"


def run_winget_list(timeout: int = 120) -> str:
    """winget'in yükseltme listeleme komutunu çalıştırır (salt okunur liste, asla kurmaz).

    Test altında (logpath.is_running_under_test()) RuntimeError fırlatarak canlı
    çağrı yapılmasını engeller.
    """
    if logpath.is_running_under_test():
        raise RuntimeError("Test ortamında gerçek winget çalıştırılamaz")

    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    try:
        proc = subprocess.run(
            list(WINGET_ARGS),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        return proc.stdout or ""
    except FileNotFoundError as exc:
        raise RuntimeError("winget yok") from exc
    except Exception as exc:
        raise RuntimeError(f"winget çalıştırma hatası: {exc}") from exc


def parse_winget_table(text: str) -> List[Dict[str, Any]]:
    """winget çıktı tablosunu dilden bağımsız olarak ayrıştırır.

    Özellikler:
      * Başlık öncesindeki spinner ve ANSI kaçış dizilerini temizler.
      * Çizgili ayırıcı satırın (---) hemen üzerindeki başlık kelimelerinin
        başlangıç konumlarına göre sütunları dil bağımsız dilimler.
      * Her öğe: {"name", "id", "version", "available", "source"}.
      * "available" sütunu boş olan satırları atlar.
      * Özeti görünce (sayı ile başlayan özet satırı) tabloyu sonlandırır.
      * İkinci tablo (bilinmeyen sürümler) varsa aynı mantıkla okuyup "unknown": True ekler.
    """
    if not text:
        return []

    # ANSI temizliği
    clean_text = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)
    raw_lines = clean_text.splitlines()

    items: List[Dict[str, Any]] = []
    table_count = 0
    i = 0
    n = len(raw_lines)

    while i < n:
        line = raw_lines[i]
        s = line.strip()

        # Çizgili ayırıcı satır tespiti
        if len(s) >= 5 and set(s) <= {"-", " "} and s.count("-") >= 5 and i > 0:
            header_line = raw_lines[i - 1]
            matches = list(re.finditer(r"\S+", header_line))

            # Başlık başında tek karakterlik spinner varsa ayıkla
            spinner_chars = {"\\", "/", "-", "|"}
            if matches and matches[0].group() in spinner_chars:
                matches = matches[1:]

            if len(matches) >= 4:
                if len(matches) >= 5:
                    col_starts = [
                        0,
                        matches[1].start(),
                        matches[2].start(),
                        matches[3].start(),
                        matches[4].start(),
                    ]
                else:
                    col_starts = [0, matches[1].start(), matches[2].start(), matches[3].start()]

                # Başlık öncesinde bilinmeyen sürüm açıklaması var mı?
                preceding = "\n".join(raw_lines[max(0, i - 6) : i]).lower()
                is_unknown = (
                    (table_count > 0)
                    or ("unknown" in preceding)
                    or ("belirlene" in preceding)
                    or ("geçerli sürüm" in preceding)
                )
                table_count += 1

                # Satırları tara
                j = i + 1
                while j < n:
                    row = raw_lines[j]
                    row_s = row.strip()
                    if not row_s:
                        j += 1
                        continue

                    # Yeni bir ayırıcı satır geldiyse mevcut tablodan çık
                    if len(row_s) >= 5 and set(row_s) <= {"-", " "} and row_s.count("-") >= 5:
                        break

                    # Özet satırı tespiti: bir sayı ile başlayıp kelimelerle devam eden satır
                    m_sum = re.match(r"^\s*(\d+)\s+([^\d\s].*)", row)
                    if m_sum:
                        is_summary = (
                            len(row) < col_starts[-1]
                            or not row[col_starts[1] : col_starts[2]].strip()
                            or any(
                                kw in row.lower()
                                for kw in (
                                    "upgrade",
                                    "upgrades",
                                    "yükseltme",
                                    "package",
                                    "paket",
                                    "available",
                                    "kullanılabilir",
                                )
                            )
                        )
                        if is_summary:
                            i = j
                            break

                    def _slice(s_text: str, start: int, end: Optional[int] = None) -> str:
                        if start >= len(s_text):
                            return ""
                        if end is None:
                            return s_text[start:].strip()
                        return s_text[start:end].strip()

                    name = _slice(row, col_starts[0], col_starts[1])
                    pkg_id = _slice(row, col_starts[1], col_starts[2])
                    version = _slice(row, col_starts[2], col_starts[3])
                    if len(col_starts) >= 5:
                        available = _slice(row, col_starts[3], col_starts[4])
                        source = _slice(row, col_starts[4], None)
                    else:
                        available = _slice(row, col_starts[3], None)
                        source = ""

                    j += 1

                    # available sütunu boş olanları veya isim/id olmayanları atla
                    if not available or (not name and not pkg_id):
                        continue

                    item: Dict[str, Any] = {
                        "name": name,
                        "id": pkg_id,
                        "version": version,
                        "available": available,
                        "source": source,
                    }
                    if is_unknown:
                        item["unknown"] = True

                    items.append(item)

        i += 1

    return items


class UpdateChecker:
    """winget güncelleme denetleyicisi. Atomik JSON önbellekli ve iş parçacığı güvenli."""

    def __init__(
        self,
        cache_path: Optional[Path | str] = None,
        runner: Optional[Any] = None,
        now: Optional[Any] = None,
    ) -> None:
        self._cache_path = (
            Path(cache_path) if cache_path is not None else logpath.get_cache_file("updates_cache.json")
        )
        self._runner = runner or run_winget_list
        self._now = now or time.time
        self._lock = threading.RLock()
        self._checking = False
        self._cached_state: Optional[Dict[str, Any]] = None
        self._cached_sig: Optional[tuple[int, int]] = None

    @staticmethod
    def _empty_state() -> Dict[str, Any]:
        return {"count": None, "items": [], "checked_at": None, "err": None}

    @staticmethod
    def _clone_state(st: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "count": st.get("count"),
            "items": list(st.get("items") or []),
            "checked_at": st.get("checked_at"),
            "err": st.get("err"),
        }

    def _save_cache(self, checked_at: float, items: List[Dict[str, Any]], err: Optional[str]) -> Dict[str, Any]:
        payload = {
            "checked_at": checked_at,
            "items": items,
            "err": err,
        }
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._cache_path.with_name(f"{self._cache_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._cache_path)
        state = {
            "count": None if err is not None else len(items),
            "items": list(items),
            "checked_at": float(checked_at),
            "err": str(err) if err is not None else None,
        }
        try:
            st = self._cache_path.stat()
            sig: Optional[tuple[int, int]] = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        with self._lock:
            self._cached_state = state
            self._cached_sig = sig
        return self._clone_state(state)

    def state(self) -> Dict[str, Any]:
        """Önbellekten son durumu okur (hiçbir harici komut çalıştırmaz)."""
        with self._lock:
            try:
                st = self._cache_path.stat()
            except OSError:
                self._cached_state = self._empty_state()
                self._cached_sig = None
                return self._clone_state(self._cached_state)

            sig = (st.st_mtime_ns, st.st_size)
            if self._cached_state is not None and self._cached_sig == sig:
                return self._clone_state(self._cached_state)

            try:
                data = json.loads(self._cache_path.read_text(encoding="utf-8"))
                items = data.get("items")
                if not isinstance(items, list):
                    items = []
                err = data.get("err")
                checked_at = data.get("checked_at")
                count = None if err is not None else len(items)
                parsed = {
                    "count": count,
                    "items": items,
                    "checked_at": float(checked_at) if checked_at is not None else None,
                    "err": str(err) if err is not None else None,
                }
                self._cached_state = parsed
                self._cached_sig = sig
                return self._clone_state(parsed)
            except Exception:
                self._cached_state = self._empty_state()
                self._cached_sig = sig
                return self._clone_state(self._cached_state)

    def due(self) -> bool:
        """Yeni bir kontrol zamanının gelip gelmediğini bildirir (24 saat, hata sonrası 2 saat)."""
        st = self.state()
        checked_at = st.get("checked_at")
        if checked_at is None:
            return True
        age = self._now() - float(checked_at)
        if age < 0:
            return False
        if st.get("err") is not None:
            return age >= ERROR_RETRY_S
        return age >= CHECK_PERIOD_S

    def check(self) -> Dict[str, Any]:
        """İşçi iş parçacığında çalışır: runner'ı çalıştırır, ayrıştırır, önbelleğe yazar.

        Önemli: engelleyici winget çağrısı (≤120 s) lock dışında çalıştırılır; aksi
        halde GUI iş parçacığından çağrılan due()/state() tüm kontrol süresince
        donardı. Yalnızca in-flight bayrağı ve cache yazma lock altında yapılır.
        """
        with self._lock:
            if self._checking:
                # Zaten bir kontrol sürüyor; GUI'yi bloklamadan mevcut durumu döndür.
                return self.state()
            self._checking = True
        try:
            t = float(self._now())
            try:
                out = self._runner()
                items = parse_winget_table(out)
                return self._save_cache(t, items, None)
            except Exception as exc:
                return self._save_cache(t, [], str(exc))
        finally:
            with self._lock:
                self._checking = False

def band_width(state: Optional[Dict[str, Any]]) -> float:
    """Güncelleme varsa 38 px genişlik, yoksa veya durum bilinmiyorsa 0 px (gizli)."""
    if not state or state.get("err"):
        return 0.0
    count = state.get("count")
    if count is not None and count >= 1:
        return BAND_ICON_W
    return 0.0


def _draw_tray_glyph(p: QPainter, cx: float, cy: float, col: QColor) -> None:
    pen = QPen(col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    # Tepsi
    path = QPainterPath()
    path.moveTo(cx - 7.0, cy + 2.0)
    path.lineTo(cx - 7.0, cy + 6.0)
    path.lineTo(cx + 7.0, cy + 6.0)
    path.lineTo(cx + 7.0, cy + 2.0)
    p.drawPath(path)

    # İnen ok
    p.drawLine(QPointF(cx, cy - 6.0), QPointF(cx, cy + 2.5))
    path_arrow = QPainterPath()
    path_arrow.moveTo(cx - 3.5, cy - 0.5)
    path_arrow.lineTo(cx, cy + 3.0)
    path_arrow.lineTo(cx + 3.5, cy - 0.5)
    p.drawPath(path_arrow)


def draw_updates_badge(
    p: QPainter,
    rect: QRectF,
    state: Optional[Dict[str, Any]],
    hover: bool = False,
) -> None:
    """Bant rozeti (look B2): Tepsi glifi + sağında mavi (#6EA8FE) sayaç sayısı, çip yok."""
    if not state or state.get("err"):
        return
    count = state.get("count")
    if count is None or count < 1:
        return

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    # Sade görünüm: mavi yok; simge ve sayı ikincil beyaz, üzerine gelince parlar.
    cy = rect.center().y()
    gx = rect.left() + 9.0
    col = ps.TEXT if hover else ps.TEXT_CHIP
    _draw_tray_glyph(p, gx, cy, col)

    tx = gx + 11.0
    f = theme.make_font(10.0, QFont.Weight.Medium, tabular=True)
    p.setFont(f)
    p.setPen(ps.TEXT_BODY if hover else ps.TEXT_MUTED)
    txt = str(count) if count <= 99 else "99+"
    p.drawText(QPointF(tx, cy + 3.5), txt)

    p.restore()


def tooltip(state: Optional[Dict[str, Any]]) -> str:
    """Bant simgesi ipucu metni."""
    if not state:
        return "Güncellemeler kontrol edilmedi\nKaynak: winget (yalnız kontrol)"
    err = state.get("err")
    checked_at = state.get("checked_at")
    ts_str = _fmt_checked_at(checked_at)
    count = state.get("count")

    if err:
        return f"Güncelleme kontrolü başarısız: {err}\nSon kontrol: {ts_str}\nKaynak: winget (yalnız kontrol)"
    if count is None:
        return "Güncellemeler kontrol edilmedi\nKaynak: winget (yalnız kontrol)"
    if count == 0:
        return f"Tüm uygulamalar güncel\nSon kontrol: {ts_str}\nKaynak: winget (yalnız kontrol)"
    return f"{count} uygulama güncellenebilir\nSon kontrol: {ts_str}\nKaynak: winget (yalnız kontrol)"


class UpdatesPanel(QWidget):
    """Güncellemeler açılır paneli (panel_style kiti ile oluşturulur)."""

    WIDTH = int(ps.PANEL_W)
    ROW_H = 44.0
    MAX_ROWS = 8
    OVERLINE_H = 15.0 + ps.CARD_GAP
    MORE_H = 24.0
    STATE_CARD_H = 82.0
    check_requested = Signal()

    @staticmethod
    def _draw_header_icon(p: QPainter, rect: QRectF) -> None:
        """Control Center mavi cam başlık simgesi (tepsiye inen ok)."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        box = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        grad = QLinearGradient(box.left(), box.top(), box.left(), box.bottom())
        grad.setColorAt(0.0, QColor("#223650"))
        grad.setColorAt(1.0, QColor("#182538"))
        p.setPen(QPen(QColor(110, 168, 254, 88), 1.0))
        p.setBrush(grad)
        p.drawPath(ps.rounded(box, 6.5))

        cx, cy = rect.center().x(), rect.center().y()
        s = min(rect.width(), rect.height()) / 22.0
        p.setPen(QPen(ps.ACCENT, max(1.2, 1.5 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        tray = QPainterPath()
        tray.moveTo(cx - 5.2 * s, cy + 1.4 * s)
        tray.lineTo(cx - 5.2 * s, cy + 4.8 * s)
        tray.lineTo(cx + 5.2 * s, cy + 4.8 * s)
        tray.lineTo(cx + 5.2 * s, cy + 1.4 * s)
        p.drawPath(tray)
        p.drawLine(QPointF(cx, cy - 5.0 * s), QPointF(cx, cy + 2.0 * s))
        arr = QPainterPath()
        arr.moveTo(cx - 2.8 * s, cy - 0.6 * s)
        arr.lineTo(cx, cy + 2.3 * s)
        arr.lineTo(cx + 2.8 * s, cy - 0.6 * s)
        p.drawPath(arr)
        p.restore()

    @staticmethod
    def _draw_pkg_monogram(p: QPainter, rect: QRectF, name: str) -> None:
        """Paket satırı için koyu cam monogram rozeti."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        box = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        grad = QLinearGradient(box.left(), box.top(), box.left(), box.bottom())
        grad.setColorAt(0.0, QColor(36, 50, 70))
        grad.setColorAt(1.0, QColor(24, 34, 48))
        p.setPen(QPen(QColor(110, 168, 254, 72), 1.0))
        p.setBrush(grad)
        p.drawPath(ps.rounded(box, 6.5))

        clean = (name or "").strip()
        letter = clean[:1].upper() if clean else "P"
        p.setPen(ps.ACCENT)
        p.setFont(ps.font(11.0, QFont.Weight.DemiBold))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, letter)
        p.restore()

    def __init__(
        self,
        checker: Optional[UpdateChecker] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        ps.ensure_panel_shadow(self, level="flyout", radius=ps.R_PANEL)

        self._checker = checker
        self._state: Dict[str, Any] = (
            checker.state() if checker else {"count": None, "items": [], "checked_at": None, "err": None}
        )

        self._rects: Dict[str, QRectF] = {}
        self._row_rects: List[QRectF] = []
        self._hover_idx: Optional[int] = None
        self._close_hover = False
        self._refresh_hover = False
        self._closing = False
        self._anchor_global: Optional[QRectF] = None
        self._last_close_time = 0.0

        self._anchor_timer = QTimer(self)
        self._anchor_timer.setSingleShot(True)
        self._anchor_timer.timeout.connect(self._on_anchor_timeout)

        self.refresh()

    def set_state(self, state: Dict[str, Any]) -> None:
        """Paneli verilen durum ile doğrudan günceller."""
        self._state = dict(state)
        self.refresh()

    def compute_height(self) -> int:
        """Mevcut içeriğe göre yükseklik hesabı."""
        top_h = ps.PAD + ps.HEADER_H + ps.GAP
        items = self._state.get("items") or []
        err = self._state.get("err")

        if err or not items:
            body_h = self.STATE_CARD_H
        else:
            n = min(len(items), self.MAX_ROWS)
            rows_h = n * self.ROW_H + max(0, n - 1) * 1.0
            if len(items) > self.MAX_ROWS:
                rows_h += 6.0 + self.MORE_H
            body_h = 2.0 * ps.CARD_PAD + self.OVERLINE_H + rows_h

        bottom_h = ps.GAP + ps.FOOTER_H + ps.PAD * 0.5
        return int(round(top_h + body_h + bottom_h))

    def _layout(self) -> None:
        w = float(self.width())
        pad = ps.PAD
        cw = max(20.0, w - 2.0 * pad)
        self._rects = {}
        self._row_rects = []

        y = pad
        self._rects["hdr"] = QRectF(pad, y, cw, ps.HEADER_H)
        close_sz = min(ps.CLOSE_SZ, self._rects["hdr"].height())
        cy_hdr = self._rects["hdr"].center().y()
        self._rects["close"] = QRectF(
            self._rects["hdr"].right() - close_sz,
            cy_hdr - close_sz / 2.0,
            close_sz,
            close_sz,
        )
        y += ps.HEADER_H + ps.GAP

        items = self._state.get("items") or []
        err = self._state.get("err")

        if err:
            self._rects["err_box"] = QRectF(pad, y, cw, self.STATE_CARD_H)
            y += self.STATE_CARD_H
        elif not items:
            self._rects["empty_box"] = QRectF(pad, y, cw, self.STATE_CARD_H)
            y += self.STATE_CARD_H
        else:
            n = min(len(items), self.MAX_ROWS)
            rows_h = n * self.ROW_H + max(0, n - 1) * 1.0
            if len(items) > self.MAX_ROWS:
                rows_h += 6.0 + self.MORE_H
            card_h = 2.0 * ps.CARD_PAD + self.OVERLINE_H + rows_h
            card_r = QRectF(pad, y, cw, card_h)
            self._rects["card"] = card_r

            inner_x = card_r.left() + ps.CARD_PAD
            inner_w = max(20.0, card_r.width() - 2.0 * ps.CARD_PAD)
            ry = card_r.top() + ps.CARD_PAD + self.OVERLINE_H
            for i in range(n):
                self._row_rects.append(QRectF(inner_x, ry + i * (self.ROW_H + 1.0), inner_w, self.ROW_H))
            if len(items) > self.MAX_ROWS:
                more_y = ry + n * self.ROW_H + max(0, n - 1) * 1.0 + 6.0
                self._rects["more_box"] = QRectF(inner_x, more_y, inner_w, self.MORE_H)
            y += card_h

        y += ps.GAP
        ftr_r = QRectF(pad, y, cw, ps.FOOTER_H)
        self._rects["footer"] = ftr_r

        # 'Şimdi kontrol et' düğmesi (draw_footer ile birebir aynı ölçü)
        cr = QRectF(ftr_r.left(), ftr_r.top() + 3.0, ftr_r.width(), max(0.0, ftr_r.height() - 3.0))
        f_btn = ps.font(11.0, QFont.Weight.Medium)
        fm_btn = QFontMetricsF(f_btn)
        tw = fm_btn.horizontalAdvance("Şimdi kontrol et")
        bw = min(tw + 16.0, max(32.0, cr.width() * 0.55))
        bh = min(22.0, cr.height())
        self._rects["refresh"] = QRectF(cr.right() - bw, cr.center().y() - bh / 2.0, bw, bh)

    def refresh(self) -> None:
        if self._checker is not None:
            self._state = self._checker.state()
        h = self.compute_height()
        if h != self.height() or self.width() != self.WIDTH:
            old_h = self.height()
            self.resize(self.WIDTH, h)
            if self.isVisible() and old_h > 0:
                if ps.open_direction(self) != ps.DIR_BELOW:
                    self.move(self.x(), self.y() - (h - old_h))
                self._apply_round()
        self._layout()
        self.update()

    def _apply_round(self) -> None:
        if winapi is not None and hasattr(winapi, "set_round_region"):
            try:
                scr = self.screen() or QGuiApplication.primaryScreen()
                dpr = scr.devicePixelRatio() if scr is not None else 1.0
                winapi.set_round_region(int(self.winId()), self.width(), self.height(), int(ps.R_PANEL), dpr)
            except Exception:
                pass

    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def recently_closed(self, threshold_ms: float = 250.0) -> bool:
        if self._last_close_time <= 0.0:
            return False
        return (time.monotonic() - self._last_close_time) * 1000.0 <= threshold_ms

    def show_for(
        self,
        anchor_global: Optional[QRectF],
        *args: Any,
        switch_from_x: Optional[int] = None,
        **kw: Any,
    ) -> None:
        self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
        self._closing = False
        self.refresh()
        tx, ty, dpr = 100, 100, 1.0
        if self._anchor_global is not None:
            tx = int(self._anchor_global.center().x() - self.width() / 2.0)
            ty = int(self._anchor_global.top() - self.height() - ps.ANCHOR_GAP)
            scr = QGuiApplication.screenAt(self._anchor_global.center().toPoint()) or QGuiApplication.primaryScreen()
            if scr is not None:
                g = scr.availableGeometry()
                dpr = scr.devicePixelRatio()
                m = 8
                tx = max(g.left() + m, min(g.right() - self.width() - m, tx))
                if ty < g.top() + m:
                    ty = int(self._anchor_global.bottom() + ps.ANCHOR_GAP)
                if ty + self.height() > g.bottom() - m:
                    ty = max(g.top() + m, g.bottom() - self.height() - m)
            below = ps.upper_anchor_pos(self._anchor_global, self.width(), self.height())
            if below is not None:  # üst şerit anchor'ı: panel anchor'ın altında açılır
                tx, ty = below.x(), below.y()

        winid = int(self.winId())
        if winapi is not None and hasattr(winapi, "set_round_region"):
            try:
                winapi.set_round_region(winid, self.width(), self.height(), int(ps.R_PANEL), dpr)
            except Exception:
                pass

        ps.animate_in(self, QPoint(tx, ty), switch_from_x=switch_from_x)
        self.activateWindow()
        self.setFocus()

    def hide_animated(self) -> None:
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._last_close_time = time.monotonic()

        def _done() -> None:
            self._closing = False

        ps.animate_out(self, on_done=_done)

    def hide_instant(self) -> None:
        if self.isVisible():
            self._last_close_time = time.monotonic()
        self._closing = False
        ps.animate_out(self, instant=True)

    def panel_x(self) -> int:
        return int(self.x())

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.ActivationChange:
            if not self.isActiveWindow() and self.isVisible() and not self._closing:
                if self._anchor_global is not None and self._anchor_global.contains(QPointF(QCursor.pos())):
                    self._last_close_time = time.monotonic()
                    self._anchor_timer.start(300)
                else:
                    self.hide_animated()
        super().changeEvent(event)

    def _on_anchor_timeout(self) -> None:
        if self.isVisible() and not self.isActiveWindow() and not self._closing:
            self.hide_animated()

    def hideEvent(self, event) -> None:
        self._closing = False
        self._last_close_time = time.monotonic()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:
        self._layout()
        super().resizeEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        old_close = self._close_hover
        old_refresh = self._refresh_hover
        old_hrow = self._hover_idx

        close_r = self._rects.get("close")
        self._close_hover = bool(close_r and close_r.contains(pos))

        refresh_r = self._rects.get("refresh")
        self._refresh_hover = bool(refresh_r and refresh_r.contains(pos))

        self._hover_idx = None
        for i, r in enumerate(self._row_rects):
            if r.contains(pos):
                self._hover_idx = i
                break

        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if (self._close_hover or self._refresh_hover)
            else Qt.CursorShape.ArrowCursor
        )

        if (
            self._close_hover != old_close
            or self._refresh_hover != old_refresh
            or self._hover_idx != old_hrow
        ):
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if self._close_hover or self._refresh_hover or self._hover_idx is not None:
            self._close_hover = False
            self._refresh_hover = False
            self._hover_idx = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            close_r = self._rects.get("close")
            if close_r and close_r.contains(pos):
                self.hide_animated()
                return

            refresh_r = self._rects.get("refresh")
            if refresh_r and refresh_r.contains(pos):
                self.check_requested.emit()
                return
        super().mousePressEvent(event)

    def render_to_image(self, dpr: float = 2.0) -> QImage:
        """Paneli çevrimdışı yüksek DPI görüntüye çizer (ARGB32)."""
        self._layout()
        w_px = max(1, math.ceil(self.width() * dpr))
        h_px = max(1, math.ceil(self.height() * dpr))
        img = QImage(w_px, h_px, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint(p)
        finally:
            p.end()
        return img

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))

        count = self._state.get("count")
        err = self._state.get("err")
        items = self._state.get("items") or []

        chip_str: Optional[str] = None
        chip_dot: Optional[QColor] = None
        if err:
            chip_str = "Hata"
            chip_dot = ps.WARN
        elif count is not None and int(count) > 0:
            chip_str = f"{int(count)} paket"
            chip_dot = ps.ACCENT
        elif count == 0:
            chip_str = "Güncel"
            chip_dot = ps.OK

        hdr_rect = self._rects.get("hdr", QRectF(ps.PAD, ps.PAD, w - 2.0 * ps.PAD, ps.HEADER_H))
        hdr_res = ps.draw_header(
            p,
            hdr_rect,
            title="Güncellemeler",
            icon=self._draw_header_icon,
            chip=chip_str,
            chip_dot=chip_dot,
            close_hover=self._close_hover,
        )
        if hdr_res.get("close"):
            self._rects["close"] = hdr_res["close"]

        # Gövde
        if err:
            box = self._rects.get("err_box", QRectF(ps.PAD, hdr_rect.bottom() + ps.GAP, w - 2.0 * ps.PAD, self.STATE_CARD_H))
            ps.draw_tile(p, box)
            p.save()
            p.setPen(QPen(QColor(255, 159, 10, 82), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(ps.rounded(box.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_TILE))

            badge = QRectF(box.left() + 14.0, box.center().y() - 14.0, 28.0, 28.0)
            p.setPen(QPen(QColor(255, 159, 10, 96), 1.0))
            p.setBrush(QColor(255, 159, 10, 28))
            p.drawEllipse(badge)
            cx_e, cy_e = badge.center().x(), badge.center().y()
            p.setPen(QPen(ps.WARN, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx_e, cy_e - 5.2), QPointF(cx_e, cy_e + 1.2))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ps.WARN)
            p.drawEllipse(QPointF(cx_e, cy_e + 4.8), 1.25, 1.25)

            tx = badge.right() + 12.0
            tw = max(20.0, box.right() - 14.0 - tx)
            p.setFont(ps.font(12.5, QFont.Weight.DemiBold))
            p.setPen(ps.WARN)
            p.drawText(
                QRectF(tx, box.center().y() - 18.0, tw, 18.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                "Güncelleme kontrolü yapılamadı",
            )
            f_err = ps.font(11.0, QFont.Weight.Normal)
            p.setFont(f_err)
            p.setPen(ps.TEXT_MUTED)
            elided_err = QFontMetricsF(f_err).elidedText(str(err), Qt.TextElideMode.ElideRight, tw)
            p.drawText(
                QRectF(tx, box.center().y() + 1.0, tw, 17.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                elided_err,
            )
            p.restore()
        elif not items:
            box = self._rects.get("empty_box", QRectF(ps.PAD, hdr_rect.bottom() + ps.GAP, w - 2.0 * ps.PAD, self.STATE_CARD_H))
            ps.draw_tile(p, box)
            p.save()
            badge = QRectF(box.left() + 14.0, box.center().y() - 14.0, 28.0, 28.0)
            cx_b, cy_b = badge.center().x(), badge.center().y()
            if count is None:
                # Henüz kontrol edilmedi: nötr durum kartı (yeşil onay yerine saat/bekleme simgesi)
                p.setPen(QPen(QColor(255, 255, 255, 56), 1.0))
                p.setBrush(QColor(255, 255, 255, 16))
                p.drawEllipse(badge)
                p.setPen(QPen(ps.TEXT_MUTED, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(cx_b, cy_b), 6.0, 6.0)
                p.drawLine(QPointF(cx_b, cy_b - 3.4), QPointF(cx_b, cy_b))
                p.drawLine(QPointF(cx_b, cy_b), QPointF(cx_b + 2.8, cy_b + 1.6))
                title_txt = "Henüz kontrol edilmedi"
                sub_txt = "Kontrol bekleniyor..."
            else:
                p.setPen(QPen(QColor(48, 209, 88, 92), 1.0))
                p.setBrush(QColor(48, 209, 88, 26))
                p.drawEllipse(badge)
                p.setPen(QPen(ps.OK, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush)
                chk = QPainterPath()
                chk.moveTo(cx_b - 5.0, cy_b + 0.5)
                chk.lineTo(cx_b - 1.5, cy_b + 4.0)
                chk.lineTo(cx_b + 5.5, cy_b - 3.5)
                p.drawPath(chk)
                title_txt = "Tüm uygulamalar güncel"
                sub_txt = "Bekleyen winget güncellemesi yok"

            tx = badge.right() + 12.0
            tw = max(20.0, box.right() - 14.0 - tx)
            p.setFont(ps.font(12.5, QFont.Weight.DemiBold))
            p.setPen(ps.TEXT)
            p.drawText(
                QRectF(tx, box.center().y() - 18.0, tw, 18.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                title_txt,
            )
            p.setFont(ps.font(11.0, QFont.Weight.Normal))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                QRectF(tx, box.center().y() + 1.0, tw, 17.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                sub_txt,
            )
            p.restore()
        else:
            card_r = self._rects.get("card")
            if card_r is not None:
                ps.draw_card(
                    p,
                    card_r,
                    overline="Bekleyenler",
                    overline_right=f"{len(items)} paket" if len(items) > self.MAX_ROWS else None,
                )

            f_name = ps.font(12.5, QFont.Weight.Medium)
            f_id = ps.font(10.0, QFont.Weight.Normal)
            f_cur = ps.font(10.5, QFont.Weight.Normal, tabular=True)
            f_avail = ps.font(10.5, QFont.Weight.DemiBold, tabular=True)
            fm_name = QFontMetricsF(f_name)
            fm_id = QFontMetricsF(f_id)
            fm_cur = QFontMetricsF(f_cur)
            fm_avail = QFontMetricsF(f_avail)

            n = min(len(items), self.MAX_ROWS)
            for i in range(n):
                if i >= len(self._row_rects):
                    break
                row_r = self._row_rects[i]
                it = items[i]
                is_hov = self._hover_idx == i

                if is_hov:
                    p.save()
                    p.setPen(QPen(QColor(110, 168, 254, 68), 1.0))
                    p.setBrush(QColor(110, 168, 254, 22))
                    p.drawPath(ps.rounded(row_r.adjusted(0.5, 0.5, -0.5, -0.5), 8.0))
                    p.restore()

                pkg_name = str(it.get("name") or "")
                pkg_id = str(it.get("id") or it.get("source") or "winget")
                mono_r = QRectF(row_r.left() + 4.0, row_r.center().y() - 13.0, 26.0, 26.0)
                self._draw_pkg_monogram(p, mono_r, pkg_name)

                p.save()
                max_ver_w = max(48.0, row_r.width() * 0.48)
                cur_v = str(it.get("version") or "—")
                avail_v = str(it.get("available") or "—")

                pill_w = min(max_ver_w, max(32.0, fm_avail.horizontalAdvance(avail_v) + 12.0))
                pill_h = 20.0
                pill_r = QRectF(row_r.right() - 4.0 - pill_w, row_r.center().y() - pill_h / 2.0, pill_w, pill_h)
                p.setPen(QPen(QColor(110, 168, 254, 70), 1.0))
                p.setBrush(QColor(110, 168, 254, 24))
                p.drawPath(ps.rounded(pill_r.adjusted(0.5, 0.5, -0.5, -0.5), 6.0))
                p.setFont(f_avail)
                p.setPen(ps.ACCENT)
                elided_avail = fm_avail.elidedText(avail_v, Qt.TextElideMode.ElideRight, max(8.0, pill_w - 8.0))
                p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, elided_avail)

                ver_left = pill_r.left()
                rem_ver_w = max_ver_w - pill_w - 6.0
                if rem_ver_w >= 20.0:
                    arrow_txt = " →"
                    arrow_w = fm_cur.horizontalAdvance(arrow_txt)
                    if rem_ver_w > arrow_w + 8.0:
                        elided_cur = fm_cur.elidedText(cur_v, Qt.TextElideMode.ElideRight, rem_ver_w - arrow_w)
                        cur_full = f"{elided_cur}{arrow_txt}"
                        cur_w = min(rem_ver_w, fm_cur.horizontalAdvance(cur_full))
                        cur_r = QRectF(pill_r.left() - 6.0 - cur_w, row_r.top(), cur_w, row_r.height())
                        p.setFont(f_cur)
                        p.setPen(ps.TEXT_MUTED)
                        p.drawText(cur_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, cur_full)
                        ver_left = cur_r.left()

                tx = mono_r.right() + 10.0
                tw = max(12.0, ver_left - 8.0 - tx)
                p.setFont(f_name)
                p.setPen(ps.TEXT)
                p.drawText(
                    QRectF(tx, row_r.top() + 5.0, tw, 18.0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    fm_name.elidedText(pkg_name, Qt.TextElideMode.ElideRight, tw),
                )
                p.setFont(f_id)
                p.setPen(ps.TEXT_MUTED)
                p.drawText(
                    QRectF(tx, row_r.top() + 23.0, tw, 15.0),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    fm_id.elidedText(pkg_id, Qt.TextElideMode.ElideRight, tw),
                )
                p.restore()

                if i < n - 1:
                    p.save()
                    p.setPen(QPen(ps.FOOTER_LINE, 1.0))
                    p.drawLine(QPointF(tx, row_r.bottom() + 0.5), QPointF(row_r.right() - 4.0, row_r.bottom() + 0.5))
                    p.restore()

            if len(items) > self.MAX_ROWS:
                more_box = self._rects.get("more_box")
                if more_box:
                    p.save()
                    more_txt = f"+{len(items) - self.MAX_ROWS} paket daha"
                    f_more = ps.font(11.0, QFont.Weight.Medium)
                    tw_more = QFontMetricsF(f_more).horizontalAdvance(more_txt)
                    pill_w = min(more_box.width(), tw_more + 24.0)
                    pill_r = QRectF(more_box.center().x() - pill_w / 2.0, more_box.top() + 1.0, pill_w, more_box.height() - 2.0)
                    p.setPen(QPen(QColor(255, 255, 255, 18), 1.0))
                    p.setBrush(QColor(255, 255, 255, 10))
                    p.drawPath(ps.rounded(pill_r, pill_r.height() / 2.0))
                    p.setFont(f_more)
                    p.setPen(ps.TEXT_MUTED)
                    p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, more_txt)
                    p.restore()

        # Alt bilgi
        ftr_rect = self._rects.get("footer", QRectF(ps.PAD, h - ps.FOOTER_H - ps.PAD * 0.5, w - 2.0 * ps.PAD, ps.FOOTER_H))
        checked_at = self._state.get("checked_at")
        t_str = _fmt_time_short(checked_at)
        src_text = f"winget · {t_str}"

        btn_rect = ps.draw_footer(
            p,
            ftr_rect,
            source_text=src_text,
            button_text="Şimdi kontrol et",
            button_hover=self._refresh_hover,
        )
        if btn_rect is not None:
            self._rects["refresh"] = btn_rect
