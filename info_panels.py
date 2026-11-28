"""info_panels.py - Mail ve Antigravity kotaları panelleri (panel_style v2 ortak dili).

MailPanel: 'Yanıt bekleyen mailler' — hesap başına bekleyen iş parçacıkları, sayılar,
boş hesap durumu ve satır tıklamaları. QuotaPanel: Antigravity model kotaları — model
başına ince çubuk, sıfırlanma metni ve yüzde. İki panel de aynı başlık/kart/alt bilgi
iskeletini, aynı açılış-kapanış hareketini ve 352 px genişliği kullanır.

Veri yoksa değer uydurulmaz: eksik değer '—' veya boş iz olarak çizilir.
"""

from __future__ import annotations

import datetime as dt
import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

from PySide6.QtCore import (
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

# Shared style tokens and helpers
serit_dir = str(Path(__file__).resolve().parent)
if serit_dir not in sys.path:
    sys.path.insert(0, serit_dir)

import panel_style as ps  # noqa: E402
import panel_language as pl  # noqa: E402

try:
    import action_menu
    import dock_cards
    import sources
    import winapi
    import work_sources
except ImportError:  # pragma: no cover - minimal test environments
    action_menu = None
    dock_cards = None
    sources = None
    winapi = None
    work_sources = None

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

# Hesap bölünmüş çubuğu renkleri (TEAM / Kişisel / Studio / Personalb)
ACCOUNT_SPLIT_COLORS: Dict[str, QColor] = {
    "team": QColor("#4285F4"),
    "personalmail": QColor("#A855F7"),
    "kisisel": QColor("#A855F7"),
    "personala": QColor("#4285F4"),
    "studio": QColor("#30D158"),
    "personalb": QColor("#D97757"),
}


def _log_err(source: str, exc: Exception) -> None:
    """Log an exception through sources.log_err if available, never raising."""
    if sources and hasattr(sources, "log_err"):
        try:
            sources.log_err(source, exc)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------
def make_font(
    size_px: float,
    weight: QFont.Weight = QFont.Weight.Normal,
    tabular: bool = False,
    letter_spacing: Optional[float] = None,
    italic: bool = False,
) -> QFont:
    """Create a high-DPI font instance with Segoe UI Variable fallback."""
    return ps.font(
        size_px,
        weight,
        tabular,
        italic=bool(italic),
        letter_spacing=float(letter_spacing or 0.0),
    )


def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    """Construct a rounded rectangle QPainterPath."""
    return ps.rounded(rect, radius)


def format_merged_labels(labels: List[str]) -> str:
    """Join labels into a unified string, eliding a common prefix when identical."""
    cleaned = [str(l).strip() for l in labels if str(l).strip()]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]

    words = [c.split() for c in cleaned if c.split()]
    if words and len(words) == len(cleaned):
        first_word = words[0][0]
        if all(w[0] == first_word for w in words):
            suffixes = [c[len(first_word):].strip() for c in cleaned]
            if all(suffixes):
                return f"{first_word} " + " · ".join(suffixes)

    return " · ".join(cleaned)


def merge_quota_groups(groups: Any) -> List[Dict[str, Any]]:
    """Merge groups with identical (used, reset_tr) into one row (legacy helper)."""
    if not isinstance(groups, list):
        return []

    batches: Dict[Tuple[float, str], List[Dict[str, Any]]] = {}
    order: List[Tuple[float, str]] = []

    for g in groups:
        if not isinstance(g, dict):
            continue
        raw_label = str(g.get("label") or "").strip()
        try:
            used_val = float(g.get("used", 0.0))
            if math.isnan(used_val) or math.isinf(used_val):
                used_val = 0.0
        except (ValueError, TypeError):
            used_val = 0.0
        used = max(0.0, min(100.0, round(used_val, 1)))

        reset_tr = str(g.get("reset_tr") or "").strip()
        key = (used, reset_tr)

        if key not in batches:
            batches[key] = []
            order.append(key)
        batches[key].append({
            "label": raw_label,
            "used": used,
            "reset_tr": reset_tr if reset_tr else None,
            "reset_at": g.get("reset_at"),
        })

    merged: List[Dict[str, Any]] = []
    for key in order:
        items = batches[key]
        labels = [it["label"] for it in items]
        merged.append({
            "label": format_merged_labels(labels),
            "used": key[0],
            "reset_tr": key[1] if key[1] else None,
            "reset_at": items[0].get("reset_at"),
            "raw_labels": labels,
        })

    return merged


def _stamp(raw: Any) -> str:
    """ISO timestamp or epoch seconds -> 'HH:MM'; unknown -> '—'."""
    if not raw:
        return "—"
    # 24 Kas 2026: Antigravity fetched_at epoch saniye geliyor; eskiden "17955" basılıyordu.
    try:
        epoch = float(raw)
    except (TypeError, ValueError):
        epoch = None
    if epoch is not None and epoch > 1e9:
        try:
            return dt.datetime.fromtimestamp(epoch).astimezone().strftime("%H:%M")
        except (OverflowError, OSError, ValueError):
            return "—"
    try:
        clean = str(raw).replace("Z", "+00:00")
        return dt.datetime.fromisoformat(clean).astimezone().strftime("%H:%M")
    except Exception:
        s = str(raw)
        return s[:5] if len(s) >= 5 else s or "—"


def _norm_used(value: Any) -> Optional[float]:
    """Quota percentage; None/invalid stays None (no invented data)."""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return max(0.0, min(100.0, round(f, 1)))


def quota_identity_color(label: Any) -> QColor:
    """Claude = CLAUDE, GPT-OSS = neutral grey-white, Gemini = ACCENT."""
    s = str(label or "").strip()
    s = s.replace("İ", "i").replace("I", "i").replace("ı", "i").lower()
    if "claude" in s:
        return ps.CLAUDE
    if "gpt" in s or "oss" in s:
        return QColor(0xD5, 0xD9, 0xE0)
    if "gemini" in s or "argon" in s:  # v24: Argon = Gemini 4 Argon
        return ps.ACCENT
    return ps.TEXT_BODY


# Model and quota warning colors (spec: Claude mercan #F08A5D, Gemini elektrik mavisi #38B4FF, Argon neon #10B981, Tehlike #FF5C5C)
COLOR_CLAUDE_CORAL = QColor("#F08A5D")
COLOR_GEMINI_ELEC = QColor("#38B4FF")
COLOR_ARGON_NEON = QColor("#10B981")
COLOR_GPT_OSS = QColor("#D5D9E0")
COLOR_DANGER_PCT = QColor("#FF5C5C")


def quota_model_color(label: Any) -> QColor:
    """Model display color: Claude #F08A5D, Gemini #38B4FF, Argon #10B981."""
    s = str(label or "").strip()
    s = s.replace("İ", "i").replace("I", "i").replace("ı", "i").lower()
    if "claude" in s:
        return COLOR_CLAUDE_CORAL
    if "argon" in s:
        return COLOR_ARGON_NEON
    if "gemini" in s:
        return COLOR_GEMINI_ELEC
    if "gpt" in s or "oss" in s:
        return COLOR_GPT_OSS
    return ps.TEXT_BODY


def normalize_quota_account(account: Any) -> str:
    """Normalize account identifier into canonical: 'personala', 'team', 'studio', 'personalb'.
    Safe against Turkish uppercase İ/I, Ş/ş, Ü/ü, etc.
    """
    if not account:
        return "personala"
    s = str(account).strip()
    s = s.replace("İ", "i").replace("I", "i").replace("ı", "i")
    s = s.replace("Ü", "u").replace("ü", "u")
    s = s.replace("Ş", "s").replace("ş", "s")
    s = s.replace("Ğ", "g").replace("ğ", "g")
    s = s.replace("Ö", "o").replace("ö", "o")
    s = s.replace("Ç", "c").replace("ç", "c")
    s = s.lower()
    if "personalb" in s:
        return "personalb"
    if "team" in s or "exampleteam" in s:
        return "team"
    if "studio" in s:
        return "studio"
    if "personala" in s or "kisisel" in s or "personal" in s:
        return "personala"
    return s or "personala"


TR_MONTH_NAMES: Dict[int, str] = {
    1: "Oca", 2: "Şub", 3: "Mar", 4: "Nis", 5: "May", 6: "Haz",
    7: "Tem", 8: "Ağu", 9: "Eyl", 10: "Eki", 11: "Kas", 12: "Ara",
}


def format_quota_reset_tr(raw: Any) -> str:
    """Tarih yerel TR net gün+ay+saat biçimlendirmesi: '15 Kas 13:00'.
    Eksik tarih '--'. Geçmiş veri yenileniyorsa yanlış gelecek süre uydurulmaz.
    """
    if not raw or str(raw).strip() in ("--", "—", "-", "None"):
        return "--"
    s = str(raw).strip()
    try:
        iso_str = s.replace("Z", "+00:00")
        d = dt.datetime.fromisoformat(iso_str)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        if ZoneInfo is not None:
            d_tr = d.astimezone(ZoneInfo("Europe/Istanbul"))
        else:
            d_tr = d.astimezone(dt.timezone(dt.timedelta(hours=3)))
        m_str = TR_MONTH_NAMES.get(d_tr.month, "")
        return f"{d_tr.day} {m_str} {d_tr.strftime('%H:%M')}".strip()
    except Exception:
        return s or "--"


def parse_quota_limits(raw_limits: Any) -> Tuple[Dict[str, Any], bool]:
    """Yeni opsiyonel açık sözleşme çözümleyicisi:
    grup['limits'] = {
        'weekly': {
            'remaining_percent': float | null,
            'reset_at': ISO | null,
            'disabled': bool,
            'status': 'known' | 'not_provided' | 'error'
        },
        'five_hour': {
            'remaining_percent': float | null,
            'reset_at': ISO | null,
            'disabled': bool,
            'status': 'known' | 'not_provided' | 'error'
        }
    }
    Eski pct/used/reset alanı tek başına ASLA weekly/five_hour'a dönüştürülmez.
    Bilinmeyen ayrı satır 'Veri alınamadı' (gerçek 0 değil).
    Missing supported varsayılmaz; kurumsal hesaplarda 5h yoksa status='not_provided'.
    Döner: (limits_dict, has_windows_bool)
    """
    has_windows = isinstance(raw_limits, dict)
    res: Dict[str, Any] = {
        "weekly": {
            "label": "Haftalık kalan",
            "remaining_percent": None,
            "reset_at": None,
            "reset_display": "--",
            "display_text": "Veri alınamadı",
            "disabled": False,
            "status": "not_provided",
        },
        "five_hour": {
            "label": "5 saatlik kalan",
            "remaining_percent": None,
            "reset_at": None,
            "reset_display": "--",
            "display_text": "Veri alınamadı",
            "disabled": False,
            "status": "not_provided",
        },
    }
    if not has_windows:
        return res, False

    for win_key, win_label in (("weekly", "Haftalık kalan"), ("five_hour", "5 saatlik kalan")):
        if win_key not in raw_limits:
            res[win_key]["status"] = "not_provided"
            continue

        win_data = raw_limits.get(win_key)
        if not isinstance(win_data, dict):
            res[win_key]["status"] = "not_provided" if win_data is None else "error"
            continue

        is_disabled = bool(win_data.get("disabled", False))
        status = str(win_data.get("status") or "")
        rem = win_data.get("remaining_percent")
        rem_float: Optional[float] = None
        if rem is not None:
            try:
                rem_float = float(rem)
                rem_float = max(0.0, min(100.0, round(rem_float, 1)))
            except (ValueError, TypeError):
                rem_float = None

        if not status:
            if rem_float is not None:
                status = "known"
            else:
                status = "not_provided"

        reset_at = win_data.get("reset_at")
        reset_disp = format_quota_reset_tr(reset_at) if reset_at else "--"

        if status == "error":
            pct_str = "Hata"
        elif rem_float is None or status == "not_provided":
            pct_str = "Veri alınamadı"
        elif is_disabled:
            pct_str = f"%{int(round(rem_float))} (Devre dışı)"
        else:
            pct_str = f"%{int(round(rem_float))}"

        res[win_key] = {
            "label": win_label,
            "remaining_percent": rem_float,
            "reset_at": reset_at,
            "reset_display": reset_disp,
            "display_text": pct_str,
            "disabled": is_disabled,
            "status": status,
        }
    return res, True


# ---------------------------------------------------------------------------
# Base popover (shared dock flyout architecture)
# ---------------------------------------------------------------------------
class _BasePopover(ps.PopoverBase):
    """Opaque panel shell with the shared 352 px chrome, hit rects and motion."""

    WIDTH: int = int(ps.WIDTH["mail"])
    RADIUS: float = ps.R_PANEL
    BODY_MAX_HEIGHT: float = 560.0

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
            | Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

        self._scroll_y: float = 0.0

        self._rects: Dict[str, QRectF] = {}
        self._close_rect: QRectF = QRectF()
        self._refresh_rect: QRectF = QRectF()
        self._close_hovered: bool = False
        self._refresh_hovered: bool = False
        self._refresh_pressed: bool = False

        self.resize(self.WIDTH, 200)

    def _target_pos(self) -> QPoint:
        """Anchor'ın üzerinde ortalanmış, ekran sınırlarına sıkışmış hedef konum."""
        return ps.compute_anchor_pos(self._anchor_global, self.width(), self.height())

    def set_data(self, d: Any) -> None:
        raise NotImplementedError

    def _body_total_height(self) -> float:
        raise NotImplementedError

    def _body_view_height(self) -> float:
        top = ps.PAD + ps.HEADER_H + ps.GAP
        bottom = self.height() - ps.PAD * 0.5 - ps.FOOTER_H - ps.GAP
        return max(0.0, bottom - top)

    def compute_height(self) -> int:
        body = min(self.BODY_MAX_HEIGHT, max(1.0, self._body_total_height()))
        total = (ps.PAD + ps.HEADER_H + ps.GAP + body
                 + ps.GAP + ps.FOOTER_H + ps.PAD * 0.5)
        return int(math.ceil(total))

    def show_for(
        self,
        anchor_global: Optional[QRectF] = None,
        data: Any = None,
        switch_from_x: Optional[int] = None,
    ) -> None:
        """Position above the anchor and animate in with the shared motion."""
        try:
            if data is not None:
                self.set_data(data)

            self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
            self.resize(self.WIDTH, self.compute_height())

            dpr = 1.0
            if self._anchor_global is not None:
                screen = QGuiApplication.screenAt(self._anchor_global.center().toPoint())
                if screen is None:
                    screen = QGuiApplication.primaryScreen()
                if screen is not None:
                    dpr = screen.devicePixelRatio()

            hwnd = int(self.winId())
            if winapi and hasattr(winapi, "set_round_region"):
                try:
                    winapi.set_round_region(hwnd, self.width(), self.height(),
                                            int(ps.R_PANEL), dpr)
                except Exception as exc:
                    _log_err("_BasePopover.winapi", exc)

            self._animate_in(switch_from_x)
        except Exception as exc:
            _log_err("_BasePopover.show_for", exc)

    def render_to_image(self, dpr: float = 2.0) -> QImage:
        img = QImage(max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)),
                     QImage.Format.Format_ARGB32_Premultiplied)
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

    # --------------------------------------------------------------- events
    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_animated()
            event.accept()
            return
        super().keyPressEvent(event)

    def leaveEvent(self, event: Any) -> None:
        self._close_hovered = False
        self._refresh_hovered = False
        self._refresh_pressed = False
        self.update()
        super().leaveEvent(event)

    def _hit(self, pos: QPointF) -> Optional[str]:
        for key in ("close", "refresh"):
            r = self._rects.get(key)
            if r is not None and not r.isNull() and r.contains(pos):
                return key
        return None

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            key = self._hit(event.position())
            if key == "close":
                self.hide_animated()
                event.accept()
                return
            if key == "refresh":
                self._refresh_pressed = True
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._refresh_pressed:
            self._refresh_pressed = False
            pos = event.position()
            if self._refresh_rect.contains(pos):
                self.refresh_requested.emit()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        pos = event.position()
        old = (self._close_hovered, self._refresh_hovered)
        self._close_hovered = self._close_rect.contains(pos)
        self._refresh_hovered = self._refresh_rect.contains(pos)
        self._set_hand_cursor(self._close_hovered or self._refresh_hovered)
        if old != (self._close_hovered, self._refresh_hovered):
            self.update()
        super().mouseMoveEvent(event)

    def wheelEvent(self, event: Any) -> None:
        total = self._body_total_height()
        view = self._body_view_height()
        max_scroll = max(0.0, total - view)
        if max_scroll > 0.0:
            step = (event.angleDelta().y() / 120.0) * 40.0
            self._scroll_y = max(0.0, min(max_scroll, self._scroll_y - step))
            self.update()
        super().wheelEvent(event)

    # --------------------------------------------------------------- paint
    def paintEvent(self, _event: Any) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            self._paint_content(p)
        finally:
            p.end()

    def _paint_content(self, p: QPainter) -> None:
        raise NotImplementedError

    def _paint_scroll_indicator(self, p: QPainter, body_top: float, body_h: float) -> None:
        total = self._body_total_height()
        if total <= body_h + 0.5:
            return
        max_scroll = total - body_h
        thumb_h = max(24.0, body_h * (body_h / total))
        thumb_y = body_top + (self._scroll_y / max_scroll) * (body_h - thumb_h)
        thumb = QRectF(self.width() - 7.0, thumb_y, 3.0, thumb_h)
        p.fillPath(rounded_path(thumb, 1.5), QColor(255, 255, 255, 70))

    def _chrome_rects(self) -> Tuple[float, float, float]:
        body_top = ps.PAD + ps.HEADER_H + ps.GAP
        footer_top = self.height() - ps.PAD * 0.5 - ps.FOOTER_H
        body_h = max(0.0, footer_top - ps.GAP - body_top)
        return body_top, body_h, footer_top


# ---------------------------------------------------------------------------
# 1) MailPanel: 'Yanıt bekleyen mailler'
# ---------------------------------------------------------------------------
class MailPanel(_BasePopover):
    """Mail panel: waiting threads per account, counts and empty state."""

    WIDTH: int = int(ps.WIDTH["mail"])
    ASSET_GMAIL: Path = ASSETS_DIR / "gmail.svg"

    HERO_H: float = 115.0
    ROW_H: float = 40.0
    ROW_GAP: float = 6.0
    CLOSED_ROW_H: float = 20.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._data: Dict[str, Any] = {}
        self._accounts: List[Dict[str, Any]] = []
        self._total_open: int = 0
        self._hidden_auto: int = 0
        self._scanned_at_str: str = ""
        self._stale: bool = False
        self._hover_item_url: Optional[str] = None
        self._row_rects: List[Tuple[QRectF, Dict[str, Any]]] = []

        self._svg_renderer: Optional[QSvgRenderer] = None
        if self.ASSET_GMAIL.is_file():
            try:
                self._svg_renderer = QSvgRenderer(str(self.ASSET_GMAIL))
            except Exception as exc:
                _log_err("MailPanel.svg_load", exc)

        self.resize(self.WIDTH, self.compute_height())

    def set_data(self, d: Any) -> None:
        """Update panel with result from fetch_mail_waiting()."""
        try:
            if not isinstance(d, dict):
                d = {}
            self._data = d
            self._total_open = max(0, int(d.get("total_open") or 0))
            self._hidden_auto = max(0, int(d.get("hidden_auto") or 0))
            self._stale = bool(d.get("stale", False))
            self._scanned_at_str = _stamp(d.get("scanned_at")) if d.get("scanned_at") else ""

            account_order = [("team", "TEAM"), ("personalmail", "Kişisel"), ("studio", "Studio")]
            raw_accounts = d.get("accounts") if isinstance(d.get("accounts"), list) else []
            acc_by_key: Dict[str, Dict[str, Any]] = {}
            for a in raw_accounts:
                if isinstance(a, dict):
                    acc_by_key[str(a.get("key") or "").lower()] = a

            self._accounts = []
            for k, default_label in account_order:
                a_data = acc_by_key.get(k)
                if a_data is not None:
                    self._accounts.append(a_data)
                else:
                    self._accounts.append({
                        "key": k,
                        "label": default_label,
                        "open": 0,
                        "hidden_auto": 0,
                        "items": [],
                    })

            self._scroll_y = 0.0
            self.resize(self.WIDTH, self.compute_height())
            self.update()
        except Exception as exc:
            _log_err("MailPanel.set_data", exc)

    def _items_for_account(self, acc: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
        raw_items = acc.get("items") if isinstance(acc.get("items"), list) else []
        active: List[Dict[str, Any]] = []
        closed: List[Dict[str, Any]] = []
        for it in raw_items:
            if not isinstance(it, dict) or it.get("auto"):
                continue
            if it.get("kapanis_tahmini"):
                closed.append(it)
            else:
                active.append(it)
        hidden = max(0, int(acc.get("hidden_auto") or 0))
        return active, closed, hidden

    def _account_card_height(self, acc: Dict[str, Any]) -> float:
        active, closed, hidden = self._items_for_account(acc)
        content = 18.0
        if active:
            content = max(content, len(active) * self.ROW_H + max(0, len(active) - 1) * self.ROW_GAP)
        if closed:
            content += (4.0 if active else 0.0) + len(closed) * self.CLOSED_ROW_H
        if hidden > 0:
            content += (4.0 if (active or closed) else 0.0) + 18.0
        return 2 * ps.CARD_PAD + 15.0 + ps.CARD_GAP + content

    def _body_total_height(self) -> float:
        h = self.HERO_H
        for acc in self._accounts:
            h += ps.GAP + self._account_card_height(acc)
        return h

    # ---------------------------------------------------------------- icons
    def _draw_gmail_icon(self, p: QPainter, rect: QRectF) -> None:
        if self._svg_renderer and self._svg_renderer.isValid():
            self._svg_renderer.render(p, rect)
            return

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        sx = rect.width() / 24.0
        sy = rect.height() / 24.0
        p.translate(rect.left(), rect.top())
        p.scale(sx, sy)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#4285F4"))
        path_blue = QPainterPath()
        path_blue.moveTo(2, 5)
        path_blue.lineTo(2, 19)
        path_blue.lineTo(6, 19)
        path_blue.lineTo(6, 10.5)
        path_blue.lineTo(12, 15)
        path_blue.lineTo(18, 10.5)
        path_blue.lineTo(18, 19)
        path_blue.lineTo(22, 19)
        path_blue.lineTo(22, 5)
        path_blue.lineTo(12, 12.5)
        path_blue.closeSubpath()
        p.drawPath(path_blue)

        p.setBrush(QColor("#EA4335"))
        p.drawRect(QRectF(20, 5, 2, 14))

        p.setBrush(QColor("#34A853"))
        path_green = QPainterPath()
        path_green.moveTo(2, 19)
        path_green.lineTo(6, 19)
        path_green.lineTo(6, 10.5)
        path_green.lineTo(2, 7.5)
        path_green.closeSubpath()
        p.drawPath(path_green)

        p.setBrush(QColor("#FBBC05"))
        path_amber = QPainterPath()
        path_amber.moveTo(12, 15)
        path_amber.lineTo(18, 10.5)
        path_amber.lineTo(18, 5)
        path_amber.lineTo(15.5, 5)
        path_amber.lineTo(12, 7.6)
        path_amber.lineTo(8.5, 5)
        path_amber.lineTo(6, 5)
        path_amber.lineTo(6, 10.5)
        path_amber.closeSubpath()
        p.drawPath(path_amber)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.restore()

    # ---------------------------------------------------------------- paint
    def _paint_content(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        self._rects = {}

        chip = f"{self._total_open} bekliyor" if self._total_open > 0 else "Temiz"
        dot = ps.WARN if self._stale else (ps.OK if self._total_open == 0 else ps.ACCENT)
        hdr = ps.draw_header(
            p, QRectF(ps.PAD, ps.PAD, w - 2 * ps.PAD, ps.HEADER_H),
            "Yanıt bekleyen mailler", icon=self._draw_gmail_icon,
            chip=chip, chip_dot=dot, close_hover=self._close_hovered,
        )
        self._close_rect = QRectF(hdr["close"])
        self._rects["close"] = self._close_rect

        body_top, body_h, footer_top = self._chrome_rects()
        body_rect = QRectF(ps.PAD, body_top, w - 2 * ps.PAD, body_h)
        self._body_clip_rect = body_rect
        p.save()
        p.setClipRect(body_rect)
        self._row_rects = []

        y = body_top - self._scroll_y
        self._paint_hero(p, QRectF(ps.PAD, y, w - 2 * ps.PAD, self.HERO_H))
        y += self.HERO_H + ps.GAP

        for acc in self._accounts:
            card_h = self._account_card_height(acc)
            self._paint_account(p, QRectF(ps.PAD, y, w - 2 * ps.PAD, card_h), acc)
            y += card_h + ps.GAP

        p.restore()
        self._paint_scroll_indicator(p, body_top, body_h)
        self._paint_footer(p, footer_top)

    def _paint_hero(self, p: QPainter, rect: QRectF) -> None:
        inner = ps.draw_card(p, rect, "Yanıt bekleyen")
        if inner.height() <= 0:
            return

        p.setFont(ps.f_hero(30.0))
        p.setPen(ps.TEXT)
        p.drawText(QRectF(inner.left(), inner.top(), 46.0, 46.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   str(self._total_open))

        rx = inner.left() + 52.0
        rw = max(0.0, inner.right() - rx)

        p.setFont(ps.font(13.0, QFont.Weight.DemiBold))
        p.setPen(ps.TEXT)
        p.drawText(QRectF(rx, inner.top(), rw, 18.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "İlgi bekleyen e-posta")

        active_accs = [a for a in self._accounts if int(a.get("open") or 0) > 0]
        if self._total_open > 0:
            sub_text = (f"{len(active_accs)} farklı hesapta yanıt bekleniyor"
                        if len(active_accs) > 1 else "1 hesapta yanıt bekleniyor")
        else:
            sub_text = "Gelen kutusu temiz"

        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_MUTED)
        p.drawText(QRectF(rx, inner.top() + 19.0, rw, 15.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, sub_text)

        bar_y = inner.top() + 39.0
        bar_rect = QRectF(rx, bar_y, rw, 6.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ps.TRACK)
        p.drawPath(rounded_path(bar_rect, 3.0))
        p.setBrush(Qt.BrushStyle.NoBrush)

        if self._total_open > 0 and rw > 0:
            p.save()
            p.setClipPath(rounded_path(bar_rect, 3.0))
            seg_x = rx
            for a in self._accounts:
                open_cnt = int(a.get("open") or 0)
                if open_cnt <= 0:
                    continue
                seg_w = rw * (open_cnt / float(self._total_open))
                k = str(a.get("key") or "").lower()
                seg_col = ACCOUNT_SPLIT_COLORS.get(k, ps.ACCENT)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(seg_col)
                p.drawRect(QRectF(seg_x, bar_y, seg_w, 6.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                seg_x += seg_w
            p.restore()

        legend_y = inner.top() + 48.0
        p.setFont(ps.font(10.5, QFont.Weight.Medium))
        fm = QFontMetricsF(p.font())
        leg_x = rx
        if self._total_open > 0:
            for a in self._accounts:
                open_cnt = int(a.get("open") or 0)
                if open_cnt <= 0:
                    continue
                lbl = str(a.get("label") or "")
                k = str(a.get("key") or "").lower()
                dot_col = ACCOUNT_SPLIT_COLORS.get(k, ps.ACCENT)
                leg_str = f"{lbl}: {open_cnt}"
                tw = fm.horizontalAdvance(leg_str)
                if leg_x + tw + 18.0 > inner.right():
                    break
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(dot_col)
                p.drawEllipse(QRectF(leg_x, legend_y + 4.5, 6.0, 6.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(ps.TEXT_BODY)
                p.drawText(QRectF(leg_x + 9.0, legend_y, tw, 15.0),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, leg_str)
                leg_x += tw + 18.0
        else:
            p.setPen(ps.TEXT_MUTED)
            p.drawText(QRectF(rx, legend_y, rw, 15.0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       "Tüm hesaplar güncel")

    def _paint_account(self, p: QPainter, rect: QRectF, acc: Dict[str, Any]) -> None:
        label = str(acc.get("label") or "").strip() or "—"
        active, closed, hidden = self._items_for_account(acc)
        open_count = len(active)

        inner = ps.draw_card(p, rect, f"{label} ({open_count})")
        if inner.height() <= 0:
            return

        if not active and not closed and hidden == 0:
            p.setFont(make_font(11.0, QFont.Weight.Normal, italic=True))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, "Bekleyen yanıt yok")
            return

        iy = inner.top()
        for idx, it in enumerate(active):
            row_rect = QRectF(inner.left(), iy, inner.width(), self.ROW_H)
            self._paint_active_row(p, row_rect, it)
            iy += self.ROW_H
            if idx < len(active) - 1:
                iy += self.ROW_GAP

        if closed:
            if active:
                iy += 4.0
                p.setPen(QPen(QColor(255, 255, 255, 12), 1.0))
                p.drawLine(QPointF(inner.left(), iy), QPointF(inner.right(), iy))
            for it in closed:
                closed_rect = QRectF(inner.left(), iy, inner.width(), self.CLOSED_ROW_H)
                clip_r = getattr(self, "_body_clip_rect", None)
                hit_rect = closed_rect.intersected(clip_r) if clip_r is not None else closed_rect
                if not hit_rect.isEmpty():
                    self._row_rects.append((hit_rect, it))
                sender = str(it.get("kimden") or "")
                p.setFont(ps.f_small())
                p.setPen(QColor(255, 255, 255, 160))
                fm = QFontMetricsF(p.font())
                p.drawText(QRectF(inner.left() + 8.0, iy, inner.width() - 138.0, self.CLOSED_ROW_H),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                           fm.elidedText(sender, Qt.TextElideMode.ElideRight,
                                         max(20.0, inner.width() - 138.0)))
                p.setFont(make_font(10.5, QFont.Weight.Normal, italic=True))
                p.setPen(ps.TEXT_MUTED)
                p.drawText(QRectF(inner.right() - 130.0, iy, 130.0, self.CLOSED_ROW_H),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                           "muhtemelen kapandı")
                iy += self.CLOSED_ROW_H

        if hidden > 0:
            iy += 4.0 if (active or closed) else 0.0
            p.setFont(make_font(10.5, QFont.Weight.Normal, italic=True))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(QRectF(inner.left() + 8.0, iy, inner.width() - 8.0, 18.0),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       f"{hidden} otomatik bildirim gizlendi")

    def _paint_active_row(self, p: QPainter, row_rect: QRectF, it: Dict[str, Any]) -> None:
        url = str(it.get("url") or "")
        clip_r = getattr(self, "_body_clip_rect", None)
        hit_rect = row_rect.intersected(clip_r) if clip_r is not None else row_rect
        if not hit_rect.isEmpty():
            self._row_rects.append((hit_rect, it))
        is_hovered = bool(url) and self._hover_item_url == url
        row_bg = ps.TILE_HOVER if is_hovered else QColor(255, 255, 255, 11)
        row_border = QColor(110, 168, 254, 84) if is_hovered else QColor(255, 255, 255, 18)
        p.setPen(QPen(row_border, 1.0))
        p.setBrush(row_bg)
        p.drawPath(rounded_path(row_rect, 8.0))
        p.setBrush(Qt.BrushStyle.NoBrush)

        wait_h = it.get("bekleme_saat")
        is_unread = bool(it.get("okunmamis", False))
        if is_unread:
            dot_col = ps.ACCENT
        elif wait_h is not None:
            try:
                dot_col = ps.WARN if float(wait_h) >= 72.0 else ps.OK
            except (TypeError, ValueError):
                dot_col = ps.OK
        else:
            dot_col = ps.OK

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot_col)
        p.drawEllipse(QRectF(row_rect.left() + 8.0, row_rect.top() + 11.0, 6.0, 6.0))
        p.setBrush(Qt.BrushStyle.NoBrush)

        chip_text = work_sources.tr_relative_hours(wait_h) if work_sources else ""
        if not chip_text and wait_h is not None:
            chip_text = f"{wait_h} sa"
        p.setFont(ps.font(10.5, QFont.Weight.Medium))
        fm_chip = QFontMetricsF(p.font())
        chip_w = fm_chip.horizontalAdvance(chip_text) + 10.0 if chip_text else 0.0
        chip_rect = QRectF(row_rect.right() - 8.0 - chip_w, row_rect.top() + 4.0, chip_w, 15.0)
        if chip_text:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 15))
            p.drawPath(rounded_path(chip_rect, 4.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(ps.TEXT_MUTED)
            p.drawText(chip_rect, Qt.AlignmentFlag.AlignCenter, chip_text)

        sender = str(it.get("kimden") or "")
        p.setFont(ps.font(12.5, QFont.Weight.DemiBold))
        p.setPen(ps.TEXT)
        fm_sender = QFontMetricsF(p.font())
        sender_left = row_rect.left() + 21.0
        sender_max = max(20.0, (chip_rect.left() if chip_text else row_rect.right()) - sender_left - 6.0)
        p.drawText(QRectF(sender_left, row_rect.top() + 2.0, sender_max, 17.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm_sender.elidedText(sender, Qt.TextElideMode.ElideRight, sender_max))

        subject = str(it.get("konu") or "")
        p.setFont(ps.f_small())
        p.setPen(ps.TEXT_MUTED)
        fm_sub = QFontMetricsF(p.font())
        sub_max = max(20.0, row_rect.width() - 29.0)
        p.drawText(QRectF(sender_left, row_rect.top() + 19.0, sub_max, 16.0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm_sub.elidedText(subject, Qt.TextElideMode.ElideRight, sub_max))

    def _paint_footer(self, p: QPainter, footer_top: float) -> None:
        stamp = self._scanned_at_str or "—"
        btn = ps.draw_footer(
            p, QRectF(ps.PAD, footer_top, self.width() - 2 * ps.PAD, ps.FOOTER_H),
            f"Hermes taraması · {stamp}", "Yenile", button_hover=self._refresh_hovered,
        )
        self._refresh_rect = QRectF(btn) if btn is not None else QRectF()
        if not self._refresh_rect.isNull():
            self._rects["refresh"] = self._refresh_rect

    # --------------------------------------------------------------- events
    def _row_at_point(self, pos: QPointF) -> Optional[Dict[str, Any]]:
        for r, item in self._row_rects:
            if r.contains(pos):
                return item
        return None

    def mousePressEvent(self, event: Any) -> None:
        try:
            pos = event.position()
            if event.button() == Qt.MouseButton.LeftButton:
                if self._close_rect.contains(pos):
                    self.hide_animated()
                    event.accept()
                    return
                if self._refresh_rect.contains(pos):
                    self._refresh_pressed = True
                    self.update()
                    event.accept()
                    return
                hit_item = self._row_at_point(pos)
                if hit_item is not None:
                    url = hit_item.get("url")
                    if url:
                        try:
                            QDesktopServices.openUrl(QUrl(str(url)))
                        except Exception as exc:
                            _log_err("MailPanel.openUrl", exc)
                    self.hide_animated()
                    event.accept()
                    return
        except Exception as exc:
            _log_err("MailPanel.mousePressEvent", exc)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        super().mouseMoveEvent(event)
        try:
            hit_item = self._row_at_point(event.position())
            old_url = self._hover_item_url
            self._hover_item_url = hit_item.get("url") if hit_item else None
            self._set_hand_cursor(
                self._close_hovered or self._refresh_hovered or bool(self._hover_item_url)
            )
            if old_url != self._hover_item_url:
                self.update()
        except Exception as exc:
            _log_err("MailPanel.mouseMoveEvent", exc)

    def leaveEvent(self, event: Any) -> None:
        if self._hover_item_url is not None:
            self._hover_item_url = None
            self.update()
        super().leaveEvent(event)


# ---------------------------------------------------------------------------
# Signal wrappers and descriptors for QuotaPanel
# ---------------------------------------------------------------------------
class _CallableSignalWrapper:
    """Wraps a PySide6 Signal so it can be called directly as a method or via .emit()."""

    def __init__(self, obj: Any, signal: Any, func: Any) -> None:
        self._obj = obj
        self._signal = signal
        self._func = func

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self._func is not None:
            return self._func(self._obj, *args, **kwargs)

    def emit(self, *args: Any, **kwargs: Any) -> Any:
        if self._func is not None and args:
            self._func(self._obj, args[0])
        elif len(args) == 0:
            if self._func is not None:
                self._func(self._obj, getattr(self._obj, "_active_account", "personala"))
            else:
                self._signal.emit("")
        else:
            return self._signal.emit(*args, **kwargs)

    def connect(self, *args: Any, **kwargs: Any) -> Any:
        return self._signal.connect(*args, **kwargs)

    def disconnect(self, *args: Any, **kwargs: Any) -> Any:
        return self._signal.disconnect(*args, **kwargs)


class _SafeSignalWrapper:
    """Wraps a PySide6 Signal to safely tolerate varying argument counts on emit()."""

    def __init__(self, obj: Any, signal: Any, func: Any = None) -> None:
        self._obj = obj
        self._signal = signal
        self._func = func

    def emit(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return self._signal.emit(*args, **kwargs)
        except TypeError:
            try:
                val = args[0] if args else ""
                return self._signal.emit(val)
            except TypeError:
                pass
            try:
                val0 = args[0] if args else ""
                val1 = args[1] if len(args) > 1 else ""
                return self._signal.emit(val0, val1)
            except TypeError:
                pass
            return self._signal.emit()

    def connect(self, *args: Any, **kwargs: Any) -> Any:
        return self._signal.connect(*args, **kwargs)

    def disconnect(self, *args: Any, **kwargs: Any) -> Any:
        return self._signal.disconnect(*args, **kwargs)


class SignalDescriptor:
    """Descriptor that surfaces Signal on class access and Wrapper on instance access."""

    def __init__(self, signal_name: str, wrapper_cls: Any = None, func: Any = None) -> None:
        self.signal_name = signal_name
        self.wrapper_cls = wrapper_cls
        self.func = func

    def __set_name__(self, owner: Any, name: str) -> None:
        self.name = name

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        if instance is None:
            return getattr(owner, self.signal_name)
        sig = getattr(instance, self.signal_name)
        if self.wrapper_cls is not None:
            return self.wrapper_cls(instance, sig, self.func)
        return sig

    def __set__(self, instance: Any, value: Any) -> None:
        pass


# ---------------------------------------------------------------------------
# 2) QuotaPanel: Antigravity model quotas
# ---------------------------------------------------------------------------
class QuotaPanel(_BasePopover):
    """Antigravity model kotaları paneli — her model satırı ince çubuk, sıfırlanma ve % ile."""

    account_selected = Signal(str)
    _signal_set_active_account = Signal(str)
    _signal_copy_quota = Signal(str)
    _signal_ag_context_action = Signal(str, str)

    def _do_set_active_account(self, account: str) -> None:
        norm = normalize_quota_account(account)
        self._selected_account = norm
        if self._active_account != norm:
            self._active_account = norm
        self._scroll_y = 0.0
        if hasattr(self, "_account_card_rects"):
            self._account_card_rects = []
        self.resize(self.WIDTH, self.compute_height())
        if self.isVisible() and self._anchor_global is not None:
            self.move(self._target_pos())
        self.update()
        self._signal_set_active_account.emit(norm)

    set_active_account = SignalDescriptor("_signal_set_active_account", _CallableSignalWrapper, _do_set_active_account)
    copy_quota = SignalDescriptor("_signal_copy_quota", _SafeSignalWrapper)
    ag_context_action = SignalDescriptor("_signal_ag_context_action", _SafeSignalWrapper)

    ACCOUNTS: Tuple[str, ...] = ("personala", "team", "studio", "personalb")

    LINE_H: float = 20.0
    BAR_GAP: float = 5.0
    BAR_H: float = 6.0
    ROW_GAP: float = 10.0
    WINDOW_ROW_H: float = 64.0
    ERROR_TEXT: str = "Antigravity okunamadı"

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._data: Dict[str, Any] = {}
        self._groups: List[Dict[str, Any]] = []
        self._rows: List[Dict[str, Any]] = []
        self._sections: List[Dict[str, Any]] = []
        self._active_account: str = "personala"
        self._selected_account: str = "personala"
        self._account_hit_rects: List[Tuple[QRectF, str]] = []
        self._account_card_rects: List[Tuple[QRectF, str, Dict[str, Any]]] = []
        self._selector_rect: QRectF = QRectF()
        self._activate_rect: QRectF = QRectF()
        self._selector_hovered: bool = False
        self._activate_hovered: bool = False
        self._context_menu: Optional[Any] = None
        self._hover_account: Optional[str] = None
        self._fetched_at_str: str = ""
        self._source: str = "Antigravity"
        self._is_cached: bool = False
        self._has_error: bool = False
        self._error_text: str = ""

        self.resize(self.WIDTH, self.compute_height())

    def active_account(self) -> str:
        return self._active_account

    def selected_account(self) -> str:
        return self._selected_account

    def _reset_display(self, g: Dict[str, Any]) -> str:
        raw = g.get("reset_in") or g.get("reset_at") or g.get("reset_tr") or g.get("reset_text")
        if not raw:
            return "—"
        if dock_cards is not None and hasattr(dock_cards, "format_reset_display"):
            return dock_cards.format_reset_display(raw)
        return str(raw)

    def _build_rows(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for g in self._groups:
            used = g.get("used")
            raw_label = str(g.get("label") or "—")
            identity = quota_identity_color(raw_label)
            model_col = quota_model_color(raw_label)
            # v24 (Personala: tek uyarı): çubuk model renginde kalır, yalnız yüzde %90+ kırmızı; DOLU rozeti yok
            # (bardaki kota kartıyla aynı dil; eskiden rozet + kırmızı yüzde + kırmızı çubuk üç kez söylüyordu).
            warn = used is not None and used >= 90.0

            display_label = raw_label
            account = g.get("account")
            name = g.get("name")

            if account and name:
                display_label = str(name)
            elif self._source != "agy_cli" and " · " in raw_label and not raw_label.lower().startswith("argon"):
                parts = raw_label.split(" · ", 1)
                p0, p1 = parts[0].strip(), parts[1].strip()
                p0_norm = normalize_quota_account(p0)
                p1_norm = normalize_quota_account(p1)
                known_accs = ("personala", "team", "studio", "personalb")
                if p0_norm in known_accs:
                    account = p0
                    display_label = p1
                elif p1_norm in known_accs:
                    account = p1
                    display_label = p0
                else:
                    account = p0
                    display_label = p1
            elif "argon" in raw_label.lower():
                account = g.get("account")
                display_label = "Argon"

            # Normalize account title
            if account:
                acc_norm = normalize_quota_account(account)
                canonical_names = {
                    "personala": "Personala",
                    "team": "TEAM",
                    "studio": "Studio",
                    "personalb": "Personalb",
                }
                account = canonical_names.get(acc_norm, account)

            limits_dict, has_windows = parse_quota_limits(g.get("limits"))

            rows.append({
                "label": raw_label,
                "display_label": display_label,
                "account": account,
                "used": used,
                "reset_text": self._reset_display(g),
                "identity": identity,
                "name_color": model_col,
                "color": identity,
                "bar_color": model_col,
                "pct_text": ps.pct(used),
                "pct_color": ps.DANGER if warn else identity,
                "pct_danger_color": COLOR_DANGER_PCT,
                "badge": None,
                "limits": limits_dict,
                "has_windows": has_windows,
                "rect": QRectF(),
                "bar_rect": QRectF(),
            })
        return rows

    def _extract_profiles(self) -> Dict[str, List[Dict[str, Any]]]:
        """Extract and group model quota rows into canonical profile sections:
        'Personala', 'TEAM', 'Studio', 'Personalb'.
        Guarantees that Turkish character differences ('TEAM'/'TEAM', 'Personalb'/'personalb')
        never drop any profile or model row.
        """
        if self._has_error or not self._rows:
            return {}

        profile_map: Dict[str, List[Dict[str, Any]]] = {}
        canonical_titles = {
            "personala": "Personala",
            "team": "TEAM",
            "studio": "Studio",
            "personalb": "Personalb",
        }

        for r in self._rows:
            acc = r.get("account")
            norm_key = normalize_quota_account(acc) if acc else None
            title = canonical_titles.get(norm_key or "", acc or "Model kotaları")
            profile_map.setdefault(title, []).append(r)

        return profile_map

    def _row_height(self, row: Dict[str, Any]) -> float:
        if row.get("has_windows"):
            return self.WINDOW_ROW_H
        return self.LINE_H + self.BAR_GAP + self.BAR_H

    def _row_step(self) -> float:
        return self.LINE_H + self.BAR_GAP + self.BAR_H + self.ROW_GAP

    def _section_card_height(self, sec: Dict[str, Any]) -> float:
        rows = sec.get("rows") or []
        n = len(rows)
        if n == 0:
            return 2 * ps.CARD_PAD + 15.0 + ps.CARD_GAP + 26.0
        content_h = sum(self._row_height(r) for r in rows) + max(0, n - 1) * self.ROW_GAP
        return 2 * ps.CARD_PAD + 15.0 + ps.CARD_GAP + content_h

    def _content_height(self) -> float:
        if self._has_error or not self._rows:
            return 26.0
        n = len(self._rows)
        return sum(self._row_height(r) for r in self._rows) + max(0, n - 1) * self.ROW_GAP

    def _card_height(self) -> float:
        return self._body_total_height()

    # ---------------------------------------------------------------- icons
    def _draw_ag_icon(self, p: QPainter, rect: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(110, 168, 254, 38))
        p.drawPath(rounded_path(rect, 6.0))
        p.setBrush(Qt.BrushStyle.NoBrush)

        p.setPen(QPen(ps.ACCENT, 2.0, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        cx = rect.center().x()
        cy = rect.center().y()
        p.drawLine(QPointF(cx - 5.0, cy + 5.0), QPointF(cx, cy - 5.0))
        p.drawLine(QPointF(cx, cy - 5.0), QPointF(cx + 5.0, cy + 5.0))
        p.drawLine(QPointF(cx - 3.0, cy + 1.0), QPointF(cx + 3.0, cy + 1.0))
        p.restore()

    def _paint_row(self, p: QPainter, row: Dict[str, Any], line_rect: QRectF) -> None:
        if row.get("has_windows"):
            self._paint_window_row(p, row, line_rect)
            return

        used = row.get("used")
        name_color = row.get("name_color") or quota_model_color(row.get("display_label") or row.get("label"))
        bar_color = row.get("bar_color") or name_color

        # % Metni (en sağda % metni)
        f_pct = ps.font(13.0, QFont.Weight.Bold, tabular=True)
        fm_pct = QFontMetricsF(f_pct)
        pct_text = str(row.get("pct_text") or "—")
        pct_w = max(38.0, fm_pct.horizontalAdvance(pct_text) + 2.0)
        pct_rect = QRectF(line_rect.right() - pct_w, line_rect.top(), pct_w, line_rect.height())

        # Sıfırlanma süresi ('4 sa 59 dk' veya 'Per 16:40')
        f_reset = ps.font(11.0, QFont.Weight.Normal)
        fm_reset = QFontMetricsF(f_reset)
        reset_text = str(row.get("reset_text") or "—")
        name_min = 80.0
        reset_max = max(0.0, (pct_rect.left() - 8.0) - (line_rect.left() + name_min))
        reset_disp = fm_reset.elidedText(reset_text, Qt.TextElideMode.ElideRight, reset_max)
        reset_w = fm_reset.horizontalAdvance(reset_disp) if reset_max > 0 else 0.0
        reset_rect = QRectF(pct_rect.left() - 8.0 - reset_w, line_rect.top(), reset_w, line_rect.height())

        # Model adı (Claude mercan #F08A5D, Gemini elektrik mavisi #38B4FF, Argon neon #10B981)
        badge = row.get("badge")
        badge_slot = 48.0 if badge else 0.0
        name_left = line_rect.left()
        name_max = max(20.0, (reset_rect.left() if reset_w > 0 else pct_rect.left()) - name_left - 8.0 - badge_slot)

        p.setFont(ps.font(13.0, QFont.Weight.DemiBold))
        p.setPen(name_color)
        fm_name = QFontMetricsF(p.font())
        lbl_to_draw = str(row.get("display_label") or row.get("label") or "—")
        name_disp = fm_name.elidedText(lbl_to_draw, Qt.TextElideMode.ElideRight, name_max)
        p.drawText(QRectF(name_left, line_rect.top(), name_max, line_rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name_disp)

        if badge:
            bx = name_left + min(fm_name.horizontalAdvance(name_disp), name_max) + 6.0
            ps.draw_badge(p, QRectF(bx, line_rect.top(), 0.0, line_rect.height()), str(badge), "danger")

        # Sıfırlanma süresi metni (muted gray)
        if reset_w > 0:
            p.setFont(f_reset)
            p.setPen(QColor("#6C7A89"))
            p.drawText(reset_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, reset_disp)

        # En sağda % metni (>=90% ise tehlike kırmızısı #FF5C5C)
        p.setFont(f_pct)
        warn = (used is not None and used >= 90.0)
        pct_color = COLOR_DANGER_PCT if warn else (name_color if used is not None else ps.TEXT_LABEL)
        p.setPen(pct_color)
        p.drawText(pct_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, pct_text)

        # Model altı durum çubuğu
        bar_rect = QRectF(line_rect.left(), line_rect.bottom() + self.BAR_GAP,
                          line_rect.width(), self.BAR_H)
        ps.draw_thin_bar(p, bar_rect, used, bar_color)
        row["rect"] = QRectF(line_rect)
        row["bar_rect"] = QRectF(bar_rect)

    def _paint_window_row(self, p: QPainter, row: Dict[str, Any], rect: QRectF) -> None:
        model_name = str(row.get("display_label") or row.get("label") or "—")
        name_color = row.get("name_color") or quota_model_color(model_name)
        bar_color = row.get("bar_color") or name_color
        limits = row.get("limits") or {}

        # 1. Model Header
        f_model = ps.font(12.0, QFont.Weight.DemiBold)
        p.setFont(f_model)
        p.setPen(name_color)
        fm_model = QFontMetricsF(f_model)
        title_h = 16.0
        p.drawText(
            QRectF(rect.left(), rect.top(), rect.width(), title_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            model_name,
        )

        badge = row.get("badge")
        if badge:
            bx = rect.left() + fm_model.horizontalAdvance(model_name) + 6.0
            ps.draw_badge(p, QRectF(bx, rect.top(), 0.0, title_h), str(badge), "danger")

        # 2. Window 1: Haftalık kalan
        w1_y = rect.top() + title_h + 3.0
        w1_h = 19.0
        self._paint_single_window(
            p, QRectF(rect.left(), w1_y, rect.width(), w1_h),
            limits.get("weekly", {}), bar_color,
        )

        # 3. Window 2: 5 saatlik kalan
        w2_y = w1_y + w1_h + 3.0
        w2_h = 19.0
        self._paint_single_window(
            p, QRectF(rect.left(), w2_y, rect.width(), w2_h),
            limits.get("five_hour", {}), bar_color,
        )

        row["rect"] = QRectF(rect)
        row["bar_rect"] = QRectF(rect.left(), w1_y, rect.width(), w2_y + w2_h - w1_y)

    def _paint_single_window(
        self, p: QPainter, rect: QRectF, win_info: Dict[str, Any], default_bar_color: QColor
    ) -> None:
        win_label = str(win_info.get("label") or "Kalan")
        rem_pct = win_info.get("remaining_percent")
        reset_disp = str(win_info.get("reset_display") or "--")
        is_disabled = bool(win_info.get("disabled", False))

        line_h = 13.0
        top_rect = QRectF(rect.left(), rect.top(), rect.width(), line_h)

        # Percentage / status text
        pct_text = str(win_info.get("display_text") or "Veri alınamadı")
        if rem_pct is not None and not is_disabled:
            if rem_pct == 0.0 or rem_pct <= 15.0:
                pct_col = ps.DANGER
            else:
                pct_col = default_bar_color
            f_pct = ps.font(11.0, QFont.Weight.Bold, tabular=True)
        elif is_disabled:
            # Devre dışı modunda yüzde korunur, kontrastlı ve net gösterilir
            pct_col = QColor("#CBD5E0")
            f_pct = ps.font(10.5, QFont.Weight.DemiBold)
        else:
            pct_col = ps.TEXT_MUTED
            f_pct = ps.font(10.0, QFont.Weight.Normal)

        p.setFont(f_pct)
        fm_pct = QFontMetricsF(f_pct)
        pct_w = fm_pct.horizontalAdvance(pct_text) + 2.0
        pct_rect = QRectF(top_rect.right() - pct_w, top_rect.top(), pct_w, line_h)

        # Reset text
        f_reset = ps.font(10.0, QFont.Weight.Normal)
        fm_reset = QFontMetricsF(f_reset)
        reset_max = max(0.0, (pct_rect.left() - 6.0) - (top_rect.left() + 85.0))
        show_reset = (reset_disp != "--" and reset_max > 0)
        reset_disp_elided = fm_reset.elidedText(reset_disp, Qt.TextElideMode.ElideRight, reset_max) if show_reset else "--"
        reset_w = fm_reset.horizontalAdvance(reset_disp_elided) if show_reset else 0.0
        reset_rect = QRectF(pct_rect.left() - 6.0 - reset_w, top_rect.top(), reset_w, line_h)

        # Window label
        lbl_max = max(20.0, (reset_rect.left() if reset_w > 0 else pct_rect.left()) - top_rect.left() - 6.0)
        p.setFont(ps.font(10.0, QFont.Weight.Normal))
        p.setPen(QColor("#A0AEC0"))
        fm_lbl = QFontMetricsF(p.font())
        lbl_disp = fm_lbl.elidedText(win_label, Qt.TextElideMode.ElideRight, lbl_max)
        p.drawText(
            QRectF(top_rect.left(), top_rect.top(), lbl_max, line_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            lbl_disp,
        )

        # Draw reset date if available
        if reset_w > 0:
            p.setFont(f_reset)
            p.setPen(QColor("#6C7A89"))
            p.drawText(reset_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, reset_disp_elided)

        # Draw percentage text
        p.setFont(f_pct)
        p.setPen(pct_col)
        p.drawText(pct_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, pct_text)

        # Progress bar underneath
        bar_h = 3.5
        bar_y = top_rect.bottom() + 1.5
        bar_r = QRectF(rect.left(), bar_y, rect.width(), bar_h)

        if rem_pct is not None:
            if is_disabled:
                bar_c = QColor(160, 174, 192, 110)
                ps.draw_thin_bar(p, bar_r, rem_pct, bar_c)
            else:
                col = ps.DANGER if (rem_pct == 0.0 or rem_pct <= 15.0) else default_bar_color
                ps.draw_thin_bar(p, bar_r, rem_pct, col)
                if rem_pct == 0.0:
                    p.save()
                    p.setPen(QPen(ps.DANGER, 1.0))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawPath(ps.rounded(bar_r, bar_h / 2.0))
                    p.restore()
        else:
            ps.draw_thin_bar(p, bar_r, 0.0, ps.TRACK)

    def _paint_footer(self, p: QPainter, footer_top: float) -> None:
        stamp = self._fetched_at_str
        if not stamp or stamp == "—":
            stamp = dt.datetime.now().strftime("%H:%M")
        btn = ps.draw_footer(
            p, QRectF(ps.PAD, footer_top, self.width() - 2 * ps.PAD, ps.FOOTER_H),
            f"Antigravity · {stamp}", "Yenile", button_hover=self._refresh_hovered,
        )
        self._refresh_rect = QRectF(btn) if btn is not None else QRectF()
        if not self._refresh_rect.isNull():
            self._rects["refresh"] = self._refresh_rect

    # --------------------------------------------------------------- events
    def build_profile_menu_actions(
        self, account: str, sec: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        norm = normalize_quota_account(account)
        is_active = (norm == self._active_account)
        return [
            {
                "id": "set_active",
                "text": "Etkin Profil Yap",
                "icon": None,
                "checked": is_active,
                "callback": lambda acc=norm: self._on_menu_set_active(acc),
            },
            {
                "id": "copy_quota",
                "text": "Kotayı Kopyala",
                "icon": "copy",
                "callback": lambda acc=norm, s=sec: self._on_menu_copy_quota(acc, s),
            },
            {
                "id": "add_to_shelf",
                "text": "Dosya Rafına Ekle",
                "icon": "shelf",
                "callback": lambda acc=norm: self._on_menu_add_to_shelf(acc),
            },
        ]

    def _on_menu_set_active(self, account: str) -> None:
        norm = normalize_quota_account(account)
        self.set_active_account(norm)
        self.account_selected.emit(norm)
        self.update()

    def _on_menu_copy_quota(self, account: str, sec: Optional[Dict[str, Any]] = None) -> None:
        norm = normalize_quota_account(account)
        if sec is None:
            for s in getattr(self, "_sections", []):
                if normalize_quota_account(str(s.get("overline") or "")) == norm:
                    sec = s
                    break
        rows = (sec.get("rows") if isinstance(sec, dict) else None) or self._rows
        lines = [f"{account.upper()} AI Kotaları:"]
        for r in rows:
            lbl = r.get("display_label") or r.get("label") or "—"
            pct = r.get("pct_text") or "—"
            rst = r.get("reset_text") or "—"
            lines.append(f"  • {lbl}: {pct} (Sıfırlanma: {rst})")
        text = "\n".join(lines)
        try:
            clipboard = QGuiApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)
        except Exception as exc:
            _log_err("QuotaPanel.copy_quota", exc)
        self.copy_quota.emit(norm)

    def _on_menu_add_to_shelf(self, account: str) -> None:
        norm = normalize_quota_account(account)
        self.ag_context_action.emit("add_to_shelf", norm)

    # Shared-language implementation. These methods intentionally keep the
    # existing signals and context actions while separating viewed and active
    # accounts.
    WIDTH: int = pl.WIDTH
    BODY_MAX_HEIGHT: float = 650.0
    SELECTOR_H: float = 40.0
    MODEL_TITLE_H: float = 20.0
    MODEL_GAP: float = 5.0
    MODEL_DIVIDER_GAP: float = 12.0

    def set_data(self, d: Any) -> None:
        """Load parsed quota data without assigning unlabelled rows to an account."""
        try:
            if not isinstance(d, dict):
                d = {}
            self._data = d
            self._source = str(d.get("source") or "Antigravity")
            self._is_cached = bool(d.get("is_cached", False))
            self._fetched_at_str = _stamp(d.get("fetched_at")) if d.get("fetched_at") else ""
            raw_groups = d.get("groups") if isinstance(d.get("groups"), list) else []
            groups: List[Dict[str, Any]] = []
            for group in raw_groups:
                if not isinstance(group, dict):
                    continue
                account = group.get("account")
                name = group.get("name") or group.get("model")
                raw_label = str(group.get("label") or "").strip()
                if raw_label:
                    label = raw_label
                elif account and name:
                    label = f"{account} · {name}"
                elif name:
                    label = str(name)
                elif account:
                    label = str(account)
                else:
                    label = "—"
                used = group.get("used")
                if used is None:
                    used = group.get("pct")
                if used is None:
                    used = group.get("percent")
                if used is None:
                    used = group.get("used_percent")
                groups.append({
                    "label": label,
                    "account": account,
                    "name": name,
                    "used": _norm_used(used),
                    "reset_at": group.get("reset_at"),
                    "reset_tr": group.get("reset_tr") or group.get("reset_in") or group.get("reset_text"),
                    "reset_in": group.get("reset_in") or group.get("reset_tr"),
                    "limits": group.get("limits") if isinstance(group.get("limits"), dict) else None,
                })
            self._groups = groups
            self._has_error = bool(d.get("err")) or not groups
            error = d.get("err")
            self._error_text = str(error) if error else (self.ERROR_TEXT if not groups else "")
            self._rows = self._build_rows()
            for row in self._rows:
                for window in (row.get("limits") or {}).values():
                    if isinstance(window, dict) and window.get("reset_at"):
                        window["reset_display"] = self._format_window_reset(window["reset_at"])
            self._sections = self._build_sections()
            self._scroll_y = 0.0
            self.resize(self.WIDTH, self.compute_height())
            self.update()
        except Exception as exc:
            _log_err("QuotaPanel.set_data", exc)

    @staticmethod
    def _format_window_reset(raw: Any) -> str:
        """Format an explicit reset instant in Türkiye time, with a no-tzdata fallback."""
        try:
            value = dt.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
            if value.tzinfo is None:
                value = value.replace(tzinfo=dt.timezone.utc)
            try:
                local = value.astimezone(ZoneInfo("Europe/Istanbul")) if ZoneInfo is not None else value.astimezone(
                    dt.timezone(dt.timedelta(hours=3))
                )
            except Exception:
                local = value.astimezone(dt.timezone(dt.timedelta(hours=3)))
            return f"{local.day} {TR_MONTH_NAMES.get(local.month, '')} {local:%H:%M}".strip()
        except Exception:
            return str(raw) if raw else "--"

    def _build_sections(self) -> List[Dict[str, Any]]:
        """Keep all account states available; paint only the selected section."""
        if not self._rows:
            return [{"overline": "Model kotaları", "rows": []}]
        canonical = {
            "personala": "Personala", "team": "TEAM", "studio": "Studio", "personalb": "Personalb",
        }
        profile_map: Dict[str, List[Dict[str, Any]]] = {}
        for row in self._rows:
            account = row.get("account")
            norm = normalize_quota_account(account) if account else ""
            title = canonical.get(norm, str(account or "Model kotaları"))
            profile_map.setdefault(title, []).append(row)

        has_known_profile = any(title in canonical.values() for title in profile_map)
        sections: List[Dict[str, Any]] = []
        if has_known_profile:
            for account in self.ACCOUNTS:
                title = canonical[account]
                rows = profile_map.get(title)
                if rows:
                    sections.append({"overline": title, "rows": rows})
                else:
                    sections.append({"overline": title, "rows": [self._missing_account_row(title)]})
        else:
            sections.extend({"overline": title, "rows": rows} for title, rows in profile_map.items())
        for title, rows in profile_map.items():
            if title not in canonical.values() and title != "Model kotaları":
                sections.append({"overline": title, "rows": rows})
        return sections or [{"overline": "Model kotaları", "rows": []}]

    @staticmethod
    def _missing_account_row(title: str) -> Dict[str, Any]:
        unknown_window = {
            "label": "",
            "remaining_percent": None,
            "reset_at": None,
            "reset_display": "--",
            "display_text": "Veri alınamadı",
            "disabled": False,
            "status": "not_provided",
        }
        return {
            "label": f"{title} · Bilinmiyor",
            "display_label": "Model verisi yok",
            "account": title,
            "used": None,
            "reset_text": "—",
            "identity": quota_identity_color("Unknown"),
            "name_color": pl.COLOR_MUTED,
            "color": pl.COLOR_MUTED,
            "bar_color": pl.COLOR_TRACE,
            "pct_text": "Bilinmiyor",
            "pct_color": pl.COLOR_MUTED,
            "pct_danger_color": pl.COLOR_MUTED,
            "badge": None,
            "limits": {"weekly": dict(unknown_window), "five_hour": dict(unknown_window)},
            "has_windows": True,
            "rect": QRectF(),
            "bar_rect": QRectF(),
        }

    def _selected_section(self) -> Optional[Dict[str, Any]]:
        if self._source == "agy_cli":
            return {"overline": "Antigravity CLI oturumu", "rows": self._rows}
        target = normalize_quota_account(self._selected_account)
        for section in self._sections:
            if normalize_quota_account(section.get("overline")) == target:
                return section
        return None

    def _body_total_height(self) -> float:
        section = self._selected_section()
        rows = (section or {}).get("rows") or []
        content_h = 36.0
        if rows:
            content_h = len(rows) * (self.MODEL_TITLE_H + self.MODEL_GAP + pl.METRIC_H)
            content_h += max(0, len(rows) - 1) * self.MODEL_DIVIDER_GAP
        if self._has_error or not rows:
            content_h += 38.0
        return self.SELECTOR_H + 8.0 + 24.0 + content_h

    def _body_view_height(self) -> float:
        body_top, body_h, _ = self._chrome_rects()
        return max(0.0, body_h)

    def _chrome_rects(self) -> Tuple[float, float, float]:
        body_top = pl.PAD + pl.HEADER_H + pl.GAP
        footer_top = self.height() - pl.PAD * 0.5 - pl.FOOTER_H
        body_h = max(0.0, footer_top - pl.GAP - body_top)
        return body_top, body_h, footer_top

    def compute_height(self) -> int:
        body = min(self.BODY_MAX_HEIGHT, max(1.0, self._body_total_height()))
        total = pl.PAD + pl.HEADER_H + pl.GAP + body + pl.GAP + pl.FOOTER_H + pl.PAD * 0.5
        return int(math.ceil(total))

    def _paint_content(self, p: QPainter) -> None:
        width = float(self.width())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, width, float(self.height())))
        self._rects = {}
        header = pl.draw_header(
            p, QRectF(pl.PAD, pl.PAD, width - 2.0 * pl.PAD, pl.HEADER_H),
            "Antigravity", icon=self._draw_ag_icon, close_hover=self._close_hovered,
        )
        self._close_rect = QRectF(header["close"])
        self._rects["close"] = self._close_rect

        body_top, body_h, footer_top = self._chrome_rects()
        body_rect = QRectF(pl.PAD, body_top, width - 2.0 * pl.PAD, body_h)
        p.save()
        p.setClipRect(body_rect)
        y = body_top - self._scroll_y
        self._account_hit_rects = []
        self._account_card_rects = []

        selector = QRectF(pl.PAD, y, width - 2.0 * pl.PAD, self.SELECTOR_H)
        cli_session = self._source == "agy_cli"
        self._selector_rect = QRectF() if cli_session else selector
        if cli_session:
            pl.draw_status(p, selector, "Antigravity CLI oturumu · Hesap etiketi yok")
        else:
            self._draw_account_selector(p, selector)
        y += self.SELECTOR_H + 8.0

        section = self._selected_section()
        surface_h = max(36.0, self._body_total_height() - self.SELECTOR_H - 8.0)
        surface_rect = QRectF(pl.PAD, y, width - 2.0 * pl.PAD, surface_h)
        inner = pl.draw_surface(p, surface_rect)
        rows = (section or {}).get("rows") or []
        cy = inner.top()
        self._activate_rect = QRectF()
        if not cli_session:
            self._account_card_rects = [(QRectF(surface_rect), self._selected_account, section or {
                "overline": self._selected_account, "rows": [],
            })]
            is_active = self._selected_account == self._active_account
            activation_text = "Çubukta" if is_active else "Çubuğa al"
            activation_font = pl._font(11, bold=not is_active)
            activation_w = math.ceil(QFontMetricsF(activation_font).horizontalAdvance(activation_text)) + 4.0
            self._activate_rect = QRectF(
                inner.right() - activation_w, cy, activation_w, self.MODEL_TITLE_H,
            )
            self._draw_account_activation(p, self._activate_rect, activation_text, is_active)
        header_w = inner.width() if cli_session else max(0.0, self._activate_rect.left() - inner.left() - 12.0)
        if self._has_error:
            message = self._error_text or self.ERROR_TEXT
            status_w = header_w
            pl.draw_status(p, QRectF(inner.left(), cy, status_w, 30.0), message, warning=True)
            cy += 38.0
        if not rows:
            status_w = inner.width()
            if cy <= inner.top() + 0.1:
                status_w = header_w
            no_rows = ("Bu CLI oturumu için kota verisi yok" if cli_session else
                       f"{self._account_title(self._selected_account)} hesabı için veri yok")
            pl.draw_status(p, QRectF(inner.left(), cy, status_w, 30.0), no_rows)
        else:
            for index, row in enumerate(rows):
                name = str(row.get("display_label") or row.get("label") or "Model")
                title_rect = QRectF(inner.left(), cy, inner.width(), self.MODEL_TITLE_H)
                title_text_rect = QRectF(title_rect)
                if index == 0:
                    title_text_rect.setWidth(header_w)
                p.save()
                name_font = ps.font(14.0, QFont.Weight.DemiBold)
                p.setFont(name_font)
                p.setPen(row.get("name_color") or quota_model_color(name))
                name_display = QFontMetricsF(name_font).elidedText(
                    name, Qt.TextElideMode.ElideRight, title_text_rect.width(),
                )
                p.drawText(title_text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name_display)
                p.restore()
                cy += self.MODEL_TITLE_H + self.MODEL_GAP
                metric_gap = 12.0
                metric_w = max(0.0, (inner.width() - metric_gap) / 2.0)
                weekly = self._window_for_paint(row, "weekly")
                five_hour = self._window_for_paint(row, "five_hour")
                accent = row.get("name_color") or quota_model_color(name)
                pl.draw_metric(
                    p, QRectF(inner.left(), cy, metric_w, pl.METRIC_H),
                    "Haftalık kalan", weekly["remaining"], weekly["reset"], accent,
                    disabled=weekly["disabled"], unknown_text=weekly["unknown"],
                )
                pl.draw_metric(
                    p, QRectF(inner.left() + metric_w + metric_gap, cy, metric_w, pl.METRIC_H),
                    "5 saatlik kalan", five_hour["remaining"], five_hour["reset"], accent,
                    disabled=five_hour["disabled"], unknown_text=five_hour["unknown"],
                )
                row["rect"] = QRectF(inner.left(), cy - self.MODEL_TITLE_H - self.MODEL_GAP,
                                     inner.width(), self.MODEL_TITLE_H + self.MODEL_GAP + pl.METRIC_H)
                cy += pl.METRIC_H
                if index < len(rows) - 1:
                    divider_y = cy + self.MODEL_DIVIDER_GAP / 2.0
                    p.save()
                    p.setPen(QPen(pl.COLOR_EDGE, 1.0))
                    p.drawLine(QPointF(inner.left(), divider_y), QPointF(inner.right(), divider_y))
                    p.restore()
                    cy += self.MODEL_DIVIDER_GAP
        p.restore()
        self._paint_scroll_indicator(p, body_top, body_h)

        source = "Antigravity CLI" if cli_session else self._source or "Antigravity"
        fetched = self._fetched_at_str or "—"
        note = f"Kaynak: {source}\nGüncelleme: {fetched}"
        if self._is_cached:
            note += " · Önbellek"
        refresh = pl.draw_footer(
            p, QRectF(pl.PAD, footer_top, width - 2.0 * pl.PAD, pl.FOOTER_H),
            note, button_hover=self._refresh_hovered,
        )
        self._refresh_rect = QRectF(refresh)
        self._rects["refresh"] = self._refresh_rect

    @staticmethod
    def _account_title(account: str) -> str:
        return {"personala": "Personala", "team": "TEAM", "studio": "Studio", "personalb": "Personalb"}.get(
            normalize_quota_account(account), str(account)
        )

    def _draw_account_selector(self, p: QPainter, selector: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(p, selector, pl.COLOR_SURFACE, 10.0, pl.COLOR_SURFACE_EDGE)
        segment_w = selector.width() / len(self.ACCOUNTS)
        for index, account in enumerate(self.ACCOUNTS):
            segment = QRectF(
                selector.left() + index * segment_w, selector.top(), segment_w, selector.height(),
            )
            self._account_hit_rects.append((QRectF(segment), account))
            pill = segment.adjusted(4.0, 4.0, -4.0, -4.0)
            selected = account == self._selected_account
            hovered = account == self._hover_account and not selected
            if selected:
                pl._rounded(p, pill, pl.COLOR_BUTTON_HOVER, 7.0)
            elif hovered:
                pl._rounded(p, pill, pl.COLOR_BUTTON, 7.0)

            is_active = account == self._active_account
            text_rect = pill.adjusted(6.0, -2.0, -6.0, -4.0) if is_active else pill.adjusted(6.0, 0.0, -6.0, 0.0)
            font = pl._font(12, bold=selected)
            title = self._account_title(account)
            title_display = QFontMetricsF(font).elidedText(
                title, Qt.TextElideMode.ElideRight, text_rect.width(),
            )
            p.setFont(font)
            p.setPen(pl.COLOR_TEXT if selected else pl.COLOR_MUTED)
            p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, title_display)
            if is_active:
                p.setBrush(QColor("#30D158"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(pill.center().x(), pill.bottom() - 3.0), 2.5, 2.5)
        p.restore()

    def _draw_account_activation(
        self, p: QPainter, rect: QRectF, text: str, is_active: bool,
    ) -> None:
        p.save()
        font = pl._font(11, bold=not is_active)
        if self._activate_hovered and not is_active:
            font.setUnderline(True)
        p.setFont(font)
        p.setPen(pl.COLOR_MUTED if is_active else pl.COLOR_TEXT)
        p.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        p.restore()

    @staticmethod
    def _window_summary(row: Dict[str, Any]) -> str:
        limits = row.get("limits") if row.get("has_windows") else None
        if not isinstance(limits, dict):
            return "Haftalık · 5 saat"
        dates = []
        for key in ("weekly", "five_hour"):
            win = limits.get(key)
            if isinstance(win, dict) and win.get("reset_display") not in (None, "", "--", "—"):
                dates.append(str(win["reset_display"]))
        return " · ".join(dates) if dates else "Haftalık · 5 saat"

    @staticmethod
    def _window_for_paint(row: Dict[str, Any], key: str) -> Dict[str, Any]:
        raw = (row.get("limits") or {}).get(key) if row.get("has_windows") else None
        if not isinstance(raw, dict):
            return {"remaining": None, "reset": "—", "disabled": False, "unknown": "Veri alınamadı"}
        status = str(raw.get("status") or "")
        if status == "error":
            return {"remaining": None, "reset": str(raw.get("reset_display") or "--"),
                    "disabled": False, "unknown": "Hata"}
        if status == "not_provided":
            return {"remaining": None, "reset": str(raw.get("reset_display") or "--"),
                    "disabled": False, "unknown": "Veri alınamadı"}
        return {
            "remaining": raw.get("remaining_percent"),
            "reset": str(raw.get("reset_display") or "--"),
            "disabled": bool(raw.get("disabled", False)),
            "unknown": "Veri alınamadı",
        }

    def build_account_menu_actions(self) -> List[Dict[str, Any]]:
        actions: List[Dict[str, Any]] = [{"type": "title", "text": "Görüntülenecek hesap"}]
        for account in self.ACCOUNTS:
            actions.append({
                "id": f"view_{account}",
                "text": self._account_title(account),
                "icon": None,
                "checked": account == self._selected_account,
                "group": "view_account",
                "hint": "Çubukta aktif" if account == self._active_account else "",
                "callback": lambda acc=account: self._select_account(acc),
            })
        return actions

    def _select_account(self, account: str) -> None:
        norm = normalize_quota_account(account)
        if norm not in self.ACCOUNTS:
            return
        if self._selected_account != norm:
            self._selected_account = norm
            self._scroll_y = 0.0
            self._hover_account = norm
            self._account_card_rects = []
            self.resize(self.WIDTH, self.compute_height())
            if self.isVisible() and self._anchor_global is not None:
                self.move(self._target_pos())
            self.update()

    def _activate_selected_account(self) -> None:
        account = normalize_quota_account(self._selected_account)
        self.set_active_account(account)
        self.account_selected.emit(account)
        self.update()

    def _ensure_card_rects(self) -> List[Tuple[QRectF, str, Dict[str, Any]]]:
        if not self._account_card_rects:
            self.render_to_image(1.0)
        return self._account_card_rects

    def _contextMenuEvent(self, event: Any) -> None:
        try:
            pos = event.position() if callable(getattr(event, "position", None)) else QPointF(event.pos())
            global_pos = event.globalPosition() if callable(getattr(event, "globalPosition", None)) else QPointF(
                self.mapToGlobal(QPoint(int(pos.x()), int(pos.y())))
            )
            if action_menu is not None and hasattr(action_menu, "ActionMenu"):
                menu = getattr(self, "_context_menu", None)
                if menu is None:
                    menu = action_menu.ActionMenu()
                    self._context_menu = menu
                if not self._selector_rect.isNull() and self._selector_rect.contains(pos):
                    menu.set_header("Hesap Seçimi", "Çubuk ve panel görünümü", glyph="sparkle")
                    menu.set_actions(self.build_account_menu_actions())
                else:
                    section = self._selected_section() or {
                        "overline": self._account_title(self._selected_account), "rows": [],
                    }
                    actions = self.build_profile_menu_actions(self._selected_account, section)
                    menu.set_header(self._account_title(self._selected_account), "AI Kota Seçenekleri", glyph="sparkle")
                    menu.set_actions(actions)
                menu.show_at(QRectF(float(global_pos.x()), float(global_pos.y()), 1.0, 1.0))
            if callable(getattr(event, "accept", None)):
                event.accept()
        except Exception as exc:
            _log_err("QuotaPanel._contextMenuEvent", exc)

    def contextMenuEvent(self, event: Any) -> None:
        if (time.monotonic() - getattr(self, "_right_press_ctx_ts", 0.0)) < 0.08:
            if callable(getattr(event, "accept", None)):
                event.accept()
            return
        self._contextMenuEvent(event)

    def _account_at(self, pos: QPointF) -> Optional[str]:
        body_top, body_h, _ = self._chrome_rects()
        body_rect = QRectF(pl.PAD, body_top, self.width() - 2.0 * pl.PAD, body_h)
        if not body_rect.contains(pos):
            return None
        for rect, account in self._account_hit_rects:
            if rect.contains(pos):
                return account
        return None

    def mousePressEvent(self, event: Any) -> None:
        pos = event.position() if callable(getattr(event, "position", None)) else QPointF(event.pos())
        if event.button() == Qt.MouseButton.RightButton:
            self._right_press_ctx_ts = time.monotonic()
            self._contextMenuEvent(event)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit(pos)
            if hit in ("close", "refresh"):
                super().mousePressEvent(event)
                return
            account = self._account_at(pos)
            if account is not None:
                self._select_account(account)
                event.accept()
                return
            body_top, body_h, _ = self._chrome_rects()
            body_rect = QRectF(pl.PAD, body_top, self.width() - 2.0 * pl.PAD, body_h)
            if body_rect.contains(pos) and self._activate_rect.contains(pos):
                if self._selected_account != self._active_account:
                    self._activate_selected_account()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: Any) -> None:
        pos = event.position() if callable(getattr(event, "position", None)) else QPointF(event.pos())
        if event.button() == Qt.MouseButton.LeftButton:
            account = self._account_at(pos)
            if account is not None:
                self._select_account(account)
                self._activate_selected_account()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        pos = event.position()
        hover_account = self._account_at(pos)
        selector_hovered = hover_account is not None
        body_top, body_h, _ = self._chrome_rects()
        body_rect = QRectF(pl.PAD, body_top, self.width() - 2.0 * pl.PAD, body_h)
        activate_hovered = (
            body_rect.contains(pos)
            and self._selected_account != self._active_account
            and self._activate_rect.contains(pos)
        )
        changed = (
            hover_account != self._hover_account
            or selector_hovered != self._selector_hovered
            or activate_hovered != self._activate_hovered
        )
        self._hover_account = hover_account
        self._selector_hovered = selector_hovered
        self._activate_hovered = activate_hovered
        if changed:
            self.update()
        super().mouseMoveEvent(event)
        self._set_hand_cursor(
            self._close_hovered
            or self._refresh_hovered
            or self._selector_hovered
            or self._activate_hovered
        )

    def leaveEvent(self, event: Any) -> None:
        self._hover_account = None
        self._selector_hovered = False
        self._activate_hovered = False
        super().leaveEvent(event)

    def keyPressEvent(self, event: Any) -> None:
        key = event.key() if callable(getattr(event, "key", None)) else None
        text = event.text() if callable(getattr(event, "text", None)) else ""
        if key == Qt.Key.Key_Escape:
            if self._anchor_global is not None and self.isVisible():
                self.hide_animated()
            else:
                self.close()
            event.accept()
            return
        direct_map = {
            Qt.Key.Key_1: "personala", Qt.Key.Key_2: "team",
            Qt.Key.Key_3: "studio", Qt.Key.Key_4: "personalb",
        }
        target = direct_map.get(key) or {"1": "personala", "2": "team", "3": "studio", "4": "personalb"}.get(text)
        if target:
            self._selected_account = target
            self._activate_selected_account()
            event.accept()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            try:
                current = self.ACCOUNTS.index(self._selected_account)
            except ValueError:
                current = 0
            step = -1 if key == Qt.Key.Key_Up else 1
            self._select_account(self.ACCOUNTS[(current + step) % len(self.ACCOUNTS)])
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._activate_selected_account()
            event.accept()
            return
        super().keyPressEvent(event)


def _safe_float(val: Any) -> Optional[float]:
    if sources and hasattr(sources, "_safe_float"):
        return sources._safe_float(val, None)
    try:
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return None


class WeatherPanel(_BasePopover):
    """WeatherPanel: Günlük hava durumu, min/max sıcaklık aralığı ve yağış ihtimali."""

    WIDTH: int = int(ps.WIDTH.get("wx", ps.PANEL_W))
    CARD_H: float = 88.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._data: Dict[str, Any] = {}
        self._has_error: bool = False
        self._temp_min: Optional[float] = None
        self._temp_max: Optional[float] = None
        self._precip_prob: Optional[float] = None
        self._range_text: str = "—"
        self._rain_text: str = ""

    def set_data(self, d: Any) -> None:
        if not isinstance(d, dict) or d.get("err"):
            self._has_error = True
            self._data = {}
            self._temp_min = None
            self._temp_max = None
            self._precip_prob = None
            self._range_text = "—"
            self._rain_text = ""
        else:
            self._has_error = False
            self._data = d
            t_min = d.get("temp_min") if d.get("temp_min") is not None else d.get("min")
            t_max = d.get("temp_max") if d.get("temp_max") is not None else d.get("max")
            p_prob = d.get("precip_prob") if d.get("precip_prob") is not None else d.get("rain")
            self._temp_min = _safe_float(t_min)
            self._temp_max = _safe_float(t_max)
            self._precip_prob = _safe_float(p_prob)

            if self._temp_min is not None and self._temp_max is not None:
                self._range_text = f"↓{round(self._temp_min)}° ↑{round(self._temp_max)}°"
            elif self._temp_min is not None:
                self._range_text = f"↓{round(self._temp_min)}°"
            elif self._temp_max is not None:
                self._range_text = f"↑{round(self._temp_max)}°"
            else:
                self._range_text = "—"

            if self._precip_prob is not None and self._precip_prob > 10.0:
                self._rain_text = f"%{round(self._precip_prob)}"
            else:
                self._rain_text = ""

        self.resize(self.WIDTH, self.compute_height())
        self.update()

    @property
    def range_text(self) -> str:
        return self._range_text

    @property
    def rain_text(self) -> str:
        return self._rain_text

    def _body_total_height(self) -> float:
        return self.CARD_H

    def _paint_content(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        self._rects = {}

        chip = "Hata" if self._has_error else str(self._data.get("city") or "Aksaray")
        dot = ps.DANGER if self._has_error else None
        hdr = ps.draw_header(
            p, QRectF(ps.PAD, ps.PAD, w - 2 * ps.PAD, ps.HEADER_H),
            "Hava Durumu",
            chip=chip, chip_dot=dot, close_hover=self._close_hovered,
        )
        self._close_rect = QRectF(hdr["close"])
        self._rects["close"] = self._close_rect

        body_top, body_h, footer_top = self._chrome_rects()
        y = body_top - self._scroll_y
        c_rect = QRectF(ps.PAD, y, w - 2 * ps.PAD, self.CARD_H)
        inner = ps.draw_card(p, c_rect, "Bugün")

        if self._has_error:
            p.setFont(make_font(12.0, QFont.Weight.Normal, italic=True))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, "Hava durumu alınamadı")
        else:
            temp = _safe_float(self._data.get("temp"))
            temp_str = f"{round(temp)}°" if temp is not None else "—"
            desc_str = str(self._data.get("desc") or "Açık")

            p.setFont(ps.f_hero(32.0))
            p.setPen(ps.TEXT)
            p.drawText(QRectF(inner.left(), inner.top(), 80.0, 36.0),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, temp_str)

            p.setFont(ps.font(12.0, QFont.Weight.Normal))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(QRectF(inner.left(), inner.top() + 38.0, 150.0, 18.0),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, desc_str)

            p.setFont(ps.font(13.0, QFont.Weight.DemiBold, tabular=True))
            p.setPen(ps.TEXT)
            p.drawText(QRectF(inner.right() - 150.0, inner.top(), 150.0, 24.0),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._range_text)

            if self._rain_text:
                p.setFont(ps.font(11.5, QFont.Weight.Medium, tabular=True))
                p.setPen(QColor("#38BDF8"))
                rain_display = f"Yağış: {self._rain_text}"
                p.drawText(QRectF(inner.right() - 150.0, inner.top() + 26.0, 150.0, 20.0),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, rain_display)

        btn = ps.draw_footer(
            p, QRectF(ps.PAD, footer_top, w - 2 * ps.PAD, ps.FOOTER_H),
            "open-meteo.com", "Yenile", button_hover=self._refresh_hovered,
        )
        self._refresh_rect = QRectF(btn) if btn is not None else QRectF()
        if not self._refresh_rect.isNull():
            self._rects["refresh"] = self._refresh_rect


# ---------------------------------------------------------------------------
# 4) HermesPanel: Hermes Agent Status, Model, Context & Quick Actions
# ---------------------------------------------------------------------------
class HermesPanel(_BasePopover):
    """Hermes Agent paneli: Model bilgisi, context doluluğu, aktif oturum süresi ve hızlı aksiyonlar."""

    action_triggered = Signal(str)
    action_clicked = Signal(str)

    WIDTH: int = int(ps.WIDTH.get("hermes", ps.PANEL_W))
    BODY_MAX_HEIGHT: float = 560.0

    CARD_MODEL_H: float = 96.0
    CARD_SESSION_H: float = 84.0
    CARD_ACTIONS_H: float = 76.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._data: Dict[str, Any] = {}
        self._model: str = "gemini-3.8-flash-high"
        self._provider: str = "Antigravity"
        self._context_pct: Optional[float] = None
        self._context_used_str: str = "—"
        self._session_time_str: str = "—"
        self._status: str = "idle"
        self._task_summary: str = "Boşta — komut bekliyor"
        self._actions: List[Dict[str, str]] = [
            {"id": "new_session", "label": "Yeni Oturum"},
            {"id": "terminal", "label": "Terminal"},
            {"id": "logs", "label": "Loglar"},
        ]
        self._action_rects: List[Tuple[QRectF, str]] = []
        self._hover_action: Optional[str] = None
        self._pressed_action: Optional[str] = None
        self._has_error: bool = False
        self._error_text: str = ""

        self.resize(self.WIDTH, self.compute_height())

    @property
    def model(self) -> str:
        return self._model

    @property
    def context_pct(self) -> Optional[float]:
        return self._context_pct

    @property
    def session_time(self) -> str:
        return self._session_time_str

    @property
    def status(self) -> str:
        return self._status

    @property
    def task_summary(self) -> str:
        return self._task_summary

    @property
    def actions(self) -> List[Dict[str, str]]:
        return self._actions

    @property
    def data(self) -> Dict[str, Any]:
        return self._data

    def set_data(self, d: Any) -> None:
        """Update panel with Hermes status data."""
        try:
            if not isinstance(d, dict):
                d = {}
            self._data = d
            self._has_error = bool(d.get("err") or d.get("error"))
            self._error_text = str(d.get("err") or d.get("error") or "")

            # Model & provider
            self._model = str(d.get("model") or "gemini-3.8-flash-high").strip()
            self._provider = str(d.get("provider") or "Antigravity").strip()

            # Context usage / fill rate
            raw_pct = d.get("context_pct") if d.get("context_pct") is not None else d.get("pct")
            if raw_pct is None and ("context_used_tokens" in d or "used_tokens" in d):
                used_t = _safe_float(d.get("context_used_tokens") or d.get("used_tokens"))
                max_t = _safe_float(d.get("context_max_tokens") or d.get("max_tokens") or d.get("context_window"))
                if used_t is not None and max_t is not None and max_t > 0:
                    raw_pct = (used_t / max_t) * 100.0

            f_pct = _safe_float(raw_pct)
            if f_pct is not None and 0.0 < f_pct <= 1.0:
                f_pct = f_pct * 100.0
            self._context_pct = max(0.0, min(100.0, f_pct)) if f_pct is not None else None

            # Formatted context text
            if d.get("context_str"):
                self._context_used_str = str(d.get("context_str"))
            elif d.get("context_tokens") or d.get("context_used_tokens"):
                ut = d.get("context_tokens") or d.get("context_used_tokens")
                mt = d.get("context_window") or d.get("context_max_tokens") or "200k"
                self._context_used_str = f"{ut} / {mt}"
            elif self._context_pct is not None:
                self._context_used_str = f"%{int(round(self._context_pct))}"
            else:
                self._context_used_str = "—"

            # Active session time
            raw_time = d.get("session_time") or d.get("uptime") or d.get("duration") or d.get("updated")
            if isinstance(raw_time, (int, float)):
                secs = int(raw_time)
                if secs < 60:
                    self._session_time_str = f"{secs} sn"
                elif secs < 3600:
                    self._session_time_str = f"{secs // 60} dk"
                else:
                    self._session_time_str = f"{secs // 3600}s {(secs % 3600) // 60}dk"
            elif raw_time:
                self._session_time_str = str(raw_time).strip()
            else:
                self._session_time_str = "—"

            # Status & task
            raw_status = str(d.get("status") or ("working" if d.get("active") else "idle")).lower()
            if raw_status in ("working", "calisiyor", "çalışıyor", "running"):
                self._status = "working"
            elif raw_status in ("thinking", "dusunuyor", "düşünüyor"):
                self._status = "thinking"
            elif self._has_error:
                self._status = "error"
            else:
                self._status = "idle"

            task = d.get("task_summary") or d.get("task") or d.get("activity") or ""
            if task:
                self._task_summary = str(task).strip()
            else:
                self._task_summary = "Boşta — komut bekliyor" if self._status == "idle" else "İşleniyor..."

            # Actions
            raw_actions = d.get("actions")
            if isinstance(raw_actions, list) and raw_actions:
                acts = []
                for a in raw_actions:
                    if isinstance(a, dict):
                        acts.append({"id": str(a.get("id") or a.get("label")), "label": str(a.get("label") or a.get("id"))})
                    elif isinstance(a, str):
                        acts.append({"id": a.lower().replace(" ", "_"), "label": a})
                self._actions = acts
            else:
                self._actions = [
                    {"id": "new_session", "label": "Yeni Oturum"},
                    {"id": "terminal", "label": "Terminal"},
                    {"id": "logs", "label": "Loglar"},
                ]

            self._scroll_y = 0.0
            self.resize(self.WIDTH, self.compute_height())
            self.update()
        except Exception as exc:
            _log_err("HermesPanel.set_data", exc)

    def _body_total_height(self) -> float:
        return self.CARD_MODEL_H + ps.GAP + self.CARD_SESSION_H + ps.GAP + self.CARD_ACTIONS_H

    @staticmethod
    def _draw_hermes_icon(p: QPainter, r: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(p, r, QColor(110, 168, 254, 34), 6.5, QColor(110, 168, 254, 72))
        c = r.center()
        outer = 6.2
        inner = 2.0
        spark = QPainterPath()
        spark.moveTo(c.x(), c.y() - outer)
        spark.quadTo(c.x() + inner * 0.4, c.y() - inner * 0.4, c.x() + outer, c.y())
        spark.quadTo(c.x() + inner * 0.4, c.y() + inner * 0.4, c.x(), c.y() + outer)
        spark.quadTo(c.x() - inner * 0.4, c.y() + inner * 0.4, c.x() - outer, c.y())
        spark.quadTo(c.x() - inner * 0.4, c.y() - inner * 0.4, c.x(), c.y() - outer)
        spark.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ps.ACCENT)
        p.drawPath(spark)
        p.restore()

    def _paint_content(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        self._rects = {}
        self._action_rects = []

        # Header chip & dot
        if self._has_error:
            chip = "Hata"
            dot = ps.DANGER
        elif self._status == "working":
            chip = "Çalışıyor"
            dot = ps.OK
        elif self._status == "thinking":
            chip = "Düşünüyor"
            dot = ps.WARN
        else:
            chip = "Boşta"
            dot = ps.TEXT_MUTED

        hdr = ps.draw_header(
            p, QRectF(ps.PAD, ps.PAD, w - 2 * ps.PAD, ps.HEADER_H),
            "Hermes Agent",
            icon=self._draw_hermes_icon,
            chip=chip, chip_dot=dot, close_hover=self._close_hovered,
        )
        self._close_rect = QRectF(hdr["close"])
        self._rects["close"] = self._close_rect

        body_top, body_h, footer_top = self._chrome_rects()
        y = body_top - self._scroll_y

        # Card 1: Model & Context
        c1_rect = QRectF(ps.PAD, y, w - 2 * ps.PAD, self.CARD_MODEL_H)
        ov_right = f"%{int(round(self._context_pct))}" if self._context_pct is not None else "—"
        inner1 = ps.draw_card(p, c1_rect, overline="Model & Bağlam", overline_right=ov_right)

        # Row 1: Model name + provider
        p.setFont(ps.font(13.0, QFont.Weight.DemiBold))
        p.setPen(ps.TEXT)
        fm_m = QFontMetricsF(p.font())
        model_str = fm_m.elidedText(self._model, Qt.TextElideMode.ElideRight, inner1.width() - 80.0)
        p.drawText(QRectF(inner1.left(), inner1.top(), inner1.width() - 80.0, 20.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, model_str)

        p.setFont(ps.font(11.0, QFont.Weight.Medium))
        p.setPen(ps.TEXT_MUTED)
        p.drawText(QRectF(inner1.right() - 80.0, inner1.top(), 80.0, 20.0),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._provider)

        # Row 2: Context usage text
        p.setFont(ps.font(11.5, QFont.Weight.Normal))
        p.setPen(ps.TEXT_MUTED)
        p.drawText(QRectF(inner1.left(), inner1.top() + 22.0, 120.0, 18.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Bağlam doluluğu")

        p.setFont(ps.font(11.5, QFont.Weight.Medium, tabular=True))
        p.setPen(ps.TEXT_BODY)
        p.drawText(QRectF(inner1.left() + 120.0, inner1.top() + 22.0, inner1.width() - 120.0, 18.0),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._context_used_str)

        # Row 3: Thin progress bar
        bar_y = inner1.top() + 44.0
        bar_rect = QRectF(inner1.left(), bar_y, inner1.width(), ps.THIN_BAR_H)
        bar_color = ps.ACCENT
        if self._context_pct is not None:
            if self._context_pct >= 90.0:
                bar_color = ps.DANGER
            elif self._context_pct >= 75.0:
                bar_color = ps.WARN
        ps.draw_thin_bar(p, bar_rect, self._context_pct, bar_color)

        # Card 2: Active Session
        y2 = c1_rect.bottom() + ps.GAP
        c2_rect = QRectF(ps.PAD, y2, w - 2 * ps.PAD, self.CARD_SESSION_H)
        inner2 = ps.draw_card(p, c2_rect, overline="Aktif Oturum", overline_right=chip)

        # Row 1: Session time
        p.setFont(ps.font(11.5, QFont.Weight.Normal))
        p.setPen(ps.TEXT_MUTED)
        p.drawText(QRectF(inner2.left(), inner2.top(), 110.0, 18.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Oturum süresi:")

        p.setFont(ps.font(13.0, QFont.Weight.DemiBold, tabular=True))
        p.setPen(ps.TEXT)
        p.drawText(QRectF(inner2.left() + 110.0, inner2.top(), inner2.width() - 110.0, 18.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._session_time_str)

        # Row 2: Current Task
        p.setFont(ps.font(11.0, QFont.Weight.Normal))
        p.setPen(ps.TEXT_BODY)
        fm_t = QFontMetricsF(p.font())
        task_str = fm_t.elidedText(f"Görev: {self._task_summary}", Qt.TextElideMode.ElideRight, inner2.width())
        p.drawText(QRectF(inner2.left(), inner2.top() + 22.0, inner2.width(), 18.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, task_str)

        # Card 3: Quick Action Buttons
        y3 = c2_rect.bottom() + ps.GAP
        c3_rect = QRectF(ps.PAD, y3, w - 2 * ps.PAD, self.CARD_ACTIONS_H)
        inner3 = ps.draw_card(p, c3_rect, overline="Hızlı Aksiyonlar")

        n_btns = len(self._actions)
        if n_btns > 0:
            btn_gap = 6.0
            btn_w = (inner3.width() - (n_btns - 1) * btn_gap) / float(n_btns)
            btn_h = 28.0
            btn_y = inner3.top() + (inner3.height() - btn_h) / 2.0
            for i, act in enumerate(self._actions):
                bx = inner3.left() + i * (btn_w + btn_gap)
                br = QRectF(bx, btn_y, btn_w, btn_h)
                act_id = act["id"]
                self._action_rects.append((br, act_id))

                is_hover = (self._hover_action == act_id)
                is_pressed = (self._pressed_action == act_id)

                p.save()
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(QPen(QColor(255, 255, 255, 30) if is_hover else ps.BUTTON_BORDER, 1.0))
                p.setBrush(QColor(255, 255, 255, 38) if is_pressed else (ps.BUTTON_HOVER if is_hover else ps.BUTTON_BG))
                p.drawPath(ps.rounded(br.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))

                p.setFont(ps.font(11.0, QFont.Weight.Medium))
                p.setPen(ps.TEXT if is_hover else ps.TEXT_BTN)
                p.drawText(br, Qt.AlignmentFlag.AlignCenter, act["label"])
                p.restore()

        # Scroll indicator
        self._paint_scroll_indicator(p, body_top, body_h)

        # Footer
        btn = ps.draw_footer(
            p, QRectF(ps.PAD, footer_top, w - 2 * ps.PAD, ps.FOOTER_H),
            "hermes-agent · state.db", "Yenile", button_hover=self._refresh_hovered,
        )
        self._refresh_rect = QRectF(btn) if btn is not None else QRectF()
        if not self._refresh_rect.isNull():
            self._rects["refresh"] = self._refresh_rect

    def _handle_action(self, act_id: str) -> None:
        pass

    def mousePressEvent(self, event: Any) -> None:
        try:
            pos = event.position()
            if event.button() == Qt.MouseButton.LeftButton:
                if self._close_rect.contains(pos):
                    self.hide_animated()
                    event.accept()
                    return
                if self._refresh_rect.contains(pos):
                    self._refresh_pressed = True
                    self.update()
                    event.accept()
                    return
                for r, act_id in self._action_rects:
                    if r.contains(pos):
                        self._pressed_action = act_id
                        self.update()
                        event.accept()
                        return
        except Exception as exc:
            _log_err("HermesPanel.mousePressEvent", exc)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        try:
            if event.button() == Qt.MouseButton.LeftButton:
                pos = event.position()
                if self._refresh_pressed:
                    self._refresh_pressed = False
                    if self._refresh_rect.contains(pos):
                        self.refresh_requested.emit()
                    self.update()
                    event.accept()
                    return
                if self._pressed_action is not None:
                    act_id = self._pressed_action
                    self._pressed_action = None
                    for r, a_id in self._action_rects:
                        if a_id == act_id and r.contains(pos):
                            self.action_triggered.emit(act_id)
                            self.action_clicked.emit(act_id)
                            self._handle_action(act_id)
                            break
                    self.update()
                    event.accept()
                    return
        except Exception as exc:
            _log_err("HermesPanel.mouseReleaseEvent", exc)
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        super().mouseMoveEvent(event)
        try:
            pos = event.position()
            old_close = self._close_hovered
            old_refresh = self._refresh_hovered
            old_action = self._hover_action

            self._close_hovered = self._close_rect.contains(pos)
            self._refresh_hovered = self._refresh_rect.contains(pos)

            hov_act = None
            for r, act_id in self._action_rects:
                if r.contains(pos):
                    hov_act = act_id
                    break
            self._hover_action = hov_act
            self._set_hand_cursor(
                self._close_hovered or self._refresh_hovered or self._hover_action is not None
            )

            if (old_close, old_refresh, old_action) != (self._close_hovered, self._refresh_hovered, self._hover_action):
                self.update()
        except Exception as exc:
            _log_err("HermesPanel.mouseMoveEvent", exc)

    def leaveEvent(self, event: Any) -> None:
        self._hover_action = None
        self._pressed_action = None
        super().leaveEvent(event)


# ---------------------------------------------------------------------------
# 5) DiktePanel: Dikte Dictation Status, Microphone, Hotkey & Transcript
# ---------------------------------------------------------------------------
class DiktePanel(_BasePopover):
    """Dikte paneli: Giriş mikrofon aygıtı, kısayol tuşu (F23 Copilot), model/hız modu ve son metin önizlemesi."""

    action_triggered = Signal(str)
    action_clicked = Signal(str)

    WIDTH: int = int(ps.WIDTH.get("dikte", ps.PANEL_W))
    BODY_MAX_HEIGHT: float = 560.0

    CARD_CONFIG_H: float = 88.0
    CARD_PREVIEW_H: float = 106.0
    CARD_ACTIONS_H: float = 76.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._data: Dict[str, Any] = {}
        self._device: str = "Varsayılan Mikrofon"
        self._hotkey: str = "F23 (Copilot tuşu)"
        self._model: str = "large-v3-turbo"
        self._speed_mode: str = "Hızlı (Turbo)"
        self._last_text: str = ""
        self._status: str = "idle"
        self._running: bool = False
        self._pid: Optional[int] = None
        self._actions: List[Dict[str, str]] = [
            {"id": "copy", "label": "Metni Kopyala"},
            {"id": "settings", "label": "Ayarlar"},
            {"id": "restart", "label": "Yeniden Başlat"},
        ]
        self._action_rects: List[Tuple[QRectF, str]] = []
        self._hover_action: Optional[str] = None
        self._pressed_action: Optional[str] = None
        self._has_error: bool = False
        self._error_text: str = ""

        self.resize(self.WIDTH, self.compute_height())

    @property
    def device(self) -> str:
        return self._device

    @property
    def microphone(self) -> str:
        return self._device

    @property
    def hotkey(self) -> str:
        return self._hotkey

    @property
    def model(self) -> str:
        return self._model

    @property
    def speed_mode(self) -> str:
        return self._speed_mode

    @property
    def mode(self) -> str:
        return self._speed_mode

    @property
    def last_text(self) -> str:
        return self._last_text

    @property
    def last_transcript(self) -> str:
        return self._last_text

    @property
    def status(self) -> str:
        return self._status

    @property
    def running(self) -> bool:
        return self._running

    @property
    def actions(self) -> List[Dict[str, str]]:
        return self._actions

    @property
    def data(self) -> Dict[str, Any]:
        return self._data

    def set_data(self, d: Any) -> None:
        """Update panel with Dikte status data."""
        try:
            if not isinstance(d, dict):
                d = {}
            self._data = d
            self._has_error = bool(d.get("err") or d.get("error"))
            self._error_text = str(d.get("err") or d.get("error") or "")

            # Microphone input device
            mic = d.get("device") or d.get("mic") or d.get("microphone") or d.get("input_device")
            self._device = str(mic).strip() if mic else "Varsayılan Mikrofon"

            # Hotkey (F23 Copilot tuşu)
            hk = d.get("hotkey") or d.get("shortcut") or d.get("key")
            self._hotkey = str(hk).strip() if hk else "F23 (Copilot tuşu)"

            # Model & speed mode
            mdl = d.get("model") or d.get("model_name")
            self._model = str(mdl).strip() if mdl else "large-v3-turbo"

            sm = d.get("speed_mode") or d.get("mode") or d.get("speed")
            self._speed_mode = str(sm).strip() if sm else "Hızlı (Turbo)"

            # Last transcribed text preview
            lt = d.get("last_text") or d.get("last_transcript") or d.get("text_preview") or d.get("transcript") or d.get("preview")
            self._last_text = str(lt).strip() if lt is not None else ""

            # Status & running
            self._running = bool(d.get("running", False))
            self._pid = d.get("pid")
            raw_status = str(d.get("status") or "").lower()
            if raw_status in ("recording", "kayit", "kayıtta", "record"):
                self._status = "recording"
            elif raw_status in ("transcribing", "yaziyor", "yazılıyor", "transcribe"):
                self._status = "transcribing"
            elif self._has_error:
                self._status = "error"
            else:
                self._status = "idle"

            # Actions
            raw_actions = d.get("actions")
            if isinstance(raw_actions, list) and raw_actions:
                acts = []
                for a in raw_actions:
                    if isinstance(a, dict):
                        acts.append({"id": str(a.get("id") or a.get("label")), "label": str(a.get("label") or a.get("id"))})
                    elif isinstance(a, str):
                        acts.append({"id": a.lower().replace(" ", "_"), "label": a})
                self._actions = acts
            else:
                self._actions = [
                    {"id": "copy", "label": "Metni Kopyala"},
                    {"id": "settings", "label": "Ayarlar"},
                    {"id": "restart", "label": "Yeniden Başlat"},
                ]

            self._scroll_y = 0.0
            self.resize(self.WIDTH, self.compute_height())
            self.update()
        except Exception as exc:
            _log_err("DiktePanel.set_data", exc)

    def _body_total_height(self) -> float:
        return self.CARD_CONFIG_H + ps.GAP + self.CARD_PREVIEW_H + ps.GAP + self.CARD_ACTIONS_H

    @staticmethod
    def _draw_dikte_icon(p: QPainter, r: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(p, r, QColor(110, 168, 254, 34), 6.5, QColor(110, 168, 254, 72))
        c = r.center()
        pen = QPen(ps.ACCENT, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(c.x() - 2.3, c.y() - 6.0, 4.6, 7.2), 2.3, 2.3)
        p.drawArc(QRectF(c.x() - 4.4, c.y() - 2.6, 8.8, 6.2), 180 * 16, 180 * 16)
        p.drawLine(QPointF(c.x(), c.y() + 3.6), QPointF(c.x(), c.y() + 6.0))
        p.drawLine(QPointF(c.x() - 2.6, c.y() + 6.0), QPointF(c.x() + 2.6, c.y() + 6.0))
        p.restore()

    def _paint_content(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        self._rects = {}
        self._action_rects = []

        # Header chip & dot
        if self._has_error:
            chip = "Hata"
            dot = ps.DANGER
        elif self._status == "recording":
            chip = "Kayıtta"
            dot = ps.DANGER
        elif self._status == "transcribing":
            chip = "Yazılıyor..."
            dot = ps.WARN
        elif self._running:
            chip = "Hazır"
            dot = ps.OK
        else:
            chip = "Boşta"
            dot = ps.TEXT_MUTED

        hdr = ps.draw_header(
            p, QRectF(ps.PAD, ps.PAD, w - 2 * ps.PAD, ps.HEADER_H),
            "Dikte",
            icon=self._draw_dikte_icon,
            chip=chip, chip_dot=dot, close_hover=self._close_hovered,
        )
        self._close_rect = QRectF(hdr["close"])
        self._rects["close"] = self._close_rect

        body_top, body_h, footer_top = self._chrome_rects()
        y = body_top - self._scroll_y

        # Card 1: Configuration (Device, Hotkey, Model/Speed)
        c1_rect = QRectF(ps.PAD, y, w - 2 * ps.PAD, self.CARD_CONFIG_H)
        inner1 = ps.draw_card(p, c1_rect, overline="Aygıt ve Yapılandırma", overline_right=self._model)

        # Row 1: Microphone device
        p.setFont(ps.font(11.0, QFont.Weight.Normal))
        p.setPen(ps.TEXT_MUTED)
        p.drawText(QRectF(inner1.left(), inner1.top(), 55.0, 18.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Mikrofon:")

        p.setFont(ps.font(12.5, QFont.Weight.DemiBold))
        p.setPen(ps.TEXT)
        fm_dev = QFontMetricsF(p.font())
        dev_str = fm_dev.elidedText(self._device, Qt.TextElideMode.ElideRight, inner1.width() - 60.0)
        p.drawText(QRectF(inner1.left() + 58.0, inner1.top(), inner1.width() - 58.0, 18.0),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, dev_str)

        # Row 2: Hotkey + Speed mode
        hk_y = inner1.top() + 24.0
        raw_hk = str(self._hotkey or "F23").strip()
        if "(" in raw_hk and ")" in raw_hk:
            kc_text = raw_hk.split("(", 1)[0].strip() or "F23"
            hk_note = raw_hk.split("(", 1)[1].rstrip(")").strip()
        else:
            kc_text = raw_hk or "F23"
            hk_note = ""
        f_kc = ps.font(10.0, QFont.Weight.Bold, tabular=True)
        fm_kc = QFontMetricsF(f_kc)
        keycap_w = max(34.0, min(92.0, fm_kc.horizontalAdvance(kc_text) + 14.0))
        keycap_h = 18.0
        keycap_r = QRectF(inner1.left(), hk_y, keycap_w, keycap_h)
        p.save()
        p.setPen(QPen(QColor(255, 255, 255, 40), 1.0))
        p.setBrush(QColor(255, 255, 255, 22))
        p.drawPath(ps.rounded(keycap_r, 4.0))
        p.setFont(f_kc)
        p.setPen(ps.TEXT)
        p.drawText(
            keycap_r,
            Qt.AlignmentFlag.AlignCenter,
            fm_kc.elidedText(kc_text, Qt.TextElideMode.ElideRight, keycap_w - 6.0),
        )
        p.restore()

        # Mode label & value on the right
        f_mode = ps.font(11.0, QFont.Weight.Medium)
        fm_mode = QFontMetricsF(f_mode)
        mode_raw = f"Mod: {self._speed_mode}"
        mode_max_w = min(132.0, max(60.0, inner1.width() - keycap_w - 16.0))
        mode_str = fm_mode.elidedText(mode_raw, Qt.TextElideMode.ElideRight, mode_max_w)
        mode_w = min(mode_max_w, fm_mode.horizontalAdvance(mode_str) + 4.0)
        p.setFont(f_mode)
        p.setPen(ps.TEXT_BODY)
        p.drawText(
            QRectF(inner1.right() - mode_w, hk_y, mode_w, keycap_h),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            mode_str,
        )

        if hk_note:
            note_left = keycap_r.right() + 6.0
            note_w = max(0.0, inner1.right() - mode_w - 8.0 - note_left)
            if note_w > 12.0:
                f_note = ps.font(11.0, QFont.Weight.Normal)
                fm_note = QFontMetricsF(f_note)
                p.setFont(f_note)
                p.setPen(ps.TEXT_MUTED)
                p.drawText(
                    QRectF(note_left, hk_y, note_w, keycap_h),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_note.elidedText(hk_note, Qt.TextElideMode.ElideRight, note_w),
                )

        # Card 2: Last Transcribed Text Preview
        y2 = c1_rect.bottom() + ps.GAP
        c2_rect = QRectF(ps.PAD, y2, w - 2 * ps.PAD, self.CARD_PREVIEW_H)
        inner2 = ps.draw_card(p, c2_rect, overline="Son Transkripsiyon")

        # Sub-tile box
        box_r = QRectF(inner2.left(), inner2.top(), inner2.width(), inner2.height())
        p.save()
        p.setPen(QPen(ps.TILE_BORDER, 1.0))
        p.setBrush(ps.PANEL_BG)
        p.drawPath(ps.rounded(box_r, 6.0))
        p.restore()

        text_pad_r = box_r.adjusted(8.0, 6.0, -8.0, -6.0)
        p.save()
        p.setClipRect(text_pad_r)
        if self._last_text:
            p.setFont(make_font(11.5, QFont.Weight.Normal, italic=False))
            p.setPen(ps.TEXT_BODY)
            p.drawText(text_pad_r, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, self._last_text)
        else:
            p.setFont(make_font(11.0, QFont.Weight.Normal, italic=True))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(text_pad_r, Qt.AlignmentFlag.AlignCenter, f"Henüz transkripsiyon yapılmadı ({kc_text} basılı tutun)")
        p.restore()

        # Card 3: Quick Action Buttons
        y3 = c2_rect.bottom() + ps.GAP
        c3_rect = QRectF(ps.PAD, y3, w - 2 * ps.PAD, self.CARD_ACTIONS_H)
        inner3 = ps.draw_card(p, c3_rect, overline="Hızlı Aksiyonlar")

        n_btns = len(self._actions)
        if n_btns > 0:
            btn_gap = 6.0
            btn_w = (inner3.width() - (n_btns - 1) * btn_gap) / float(n_btns)
            btn_h = 28.0
            btn_y = inner3.top() + (inner3.height() - btn_h) / 2.0
            for i, act in enumerate(self._actions):
                bx = inner3.left() + i * (btn_w + btn_gap)
                br = QRectF(bx, btn_y, btn_w, btn_h)
                act_id = act["id"]
                self._action_rects.append((br, act_id))

                is_hover = (self._hover_action == act_id)
                is_pressed = (self._pressed_action == act_id)

                p.save()
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(QPen(QColor(255, 255, 255, 30) if is_hover else ps.BUTTON_BORDER, 1.0))
                p.setBrush(QColor(255, 255, 255, 38) if is_pressed else (ps.BUTTON_HOVER if is_hover else ps.BUTTON_BG))
                p.drawPath(ps.rounded(br.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))

                p.setFont(ps.font(11.0, QFont.Weight.Medium))
                p.setPen(ps.TEXT if is_hover else ps.TEXT_BTN)
                p.drawText(br, Qt.AlignmentFlag.AlignCenter, act["label"])
                p.restore()

        # Scroll indicator
        self._paint_scroll_indicator(p, body_top, body_h)

        # Footer
        btn = ps.draw_footer(
            p, QRectF(ps.PAD, footer_top, w - 2 * ps.PAD, ps.FOOTER_H),
            "Dikte · D:/Apps/dikte", "Yenile", button_hover=self._refresh_hovered,
        )
        self._refresh_rect = QRectF(btn) if btn is not None else QRectF()
        if not self._refresh_rect.isNull():
            self._rects["refresh"] = self._refresh_rect

    def _handle_action(self, act_id: str) -> None:
        if act_id in ("copy", "copy_text"):
            if self._last_text:
                cb = QGuiApplication.clipboard()
                if cb is not None:
                    try:
                        cb.setText(self._last_text)
                    except Exception as exc:
                        _log_err("DiktePanel.clipboard", exc)
        elif act_id == "clear":
            self._last_text = ""
            self.update()

    def mousePressEvent(self, event: Any) -> None:
        try:
            pos = event.position()
            if event.button() == Qt.MouseButton.LeftButton:
                if self._close_rect.contains(pos):
                    self.hide_animated()
                    event.accept()
                    return
                if self._refresh_rect.contains(pos):
                    self._refresh_pressed = True
                    self.update()
                    event.accept()
                    return
                for r, act_id in self._action_rects:
                    if r.contains(pos):
                        self._pressed_action = act_id
                        self.update()
                        event.accept()
                        return
        except Exception as exc:
            _log_err("DiktePanel.mousePressEvent", exc)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        try:
            if event.button() == Qt.MouseButton.LeftButton:
                pos = event.position()
                if self._refresh_pressed:
                    self._refresh_pressed = False
                    if self._refresh_rect.contains(pos):
                        self.refresh_requested.emit()
                    self.update()
                    event.accept()
                    return
                if self._pressed_action is not None:
                    act_id = self._pressed_action
                    self._pressed_action = None
                    for r, a_id in self._action_rects:
                        if a_id == act_id and r.contains(pos):
                            self.action_triggered.emit(act_id)
                            self.action_clicked.emit(act_id)
                            self._handle_action(act_id)
                            break
                    self.update()
                    event.accept()
                    return
        except Exception as exc:
            _log_err("DiktePanel.mouseReleaseEvent", exc)
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        super().mouseMoveEvent(event)
        try:
            pos = event.position()
            old_close = self._close_hovered
            old_refresh = self._refresh_hovered
            old_action = self._hover_action

            self._close_hovered = self._close_rect.contains(pos)
            self._refresh_hovered = self._refresh_rect.contains(pos)

            hov_act = None
            for r, act_id in self._action_rects:
                if r.contains(pos):
                    hov_act = act_id
                    break
            self._hover_action = hov_act
            self._set_hand_cursor(
                self._close_hovered or self._refresh_hovered or self._hover_action is not None
            )

            if (old_close, old_refresh, old_action) != (self._close_hovered, self._refresh_hovered, self._hover_action):
                self.update()
        except Exception as exc:
            _log_err("DiktePanel.mouseMoveEvent", exc)

    def leaveEvent(self, event: Any) -> None:
        self._hover_action = None
        self._pressed_action = None
        super().leaveEvent(event)


# 6) SysPanel: 'Sistem Detay Paneli' (CPU, RAM, Disk and Process Management)
# ---------------------------------------------------------------------------
_PROTECTED_PROCESS_NAMES = frozenset({
    "system",
    "registry",
    "memory compression",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "svchost.exe",
    "dwm.exe",
    "explorer.exe",
    "fontdrvhost.exe",
    "sihost.exe",
    "taskhostw.exe",
    "ctfmon.exe",
    "serit_bekci.exe",
    "serit_bekci.pyw",
})


def safe_terminate_process(pid: int) -> bool:
    """Safely terminate a process by PID using winapi or psutil.

    Protects critical system processes (PID <= 4), current process, and Windows/Şerit guard processes.
    """
    try:
        p_pid = int(pid)
    except (ValueError, TypeError):
        return False
    if p_pid <= 4 or p_pid == os.getpid():
        return False

    try:
        import psutil
        proc = psutil.Process(p_pid)
        pname = proc.name()
        if isinstance(pname, str) and pname.strip().lower() in _PROTECTED_PROCESS_NAMES:
            return False
        try:
            cmdline = proc.cmdline()
            if isinstance(cmdline, (list, tuple)):
                joined = " ".join(str(part).lower() for part in cmdline if isinstance(part, str))
                if "serit_bekci" in joined or "serit_v5" in joined:
                    return False
        except Exception:
            pass
    except Exception:
        pass

    # 1. Try winapi if available
    try:
        if winapi and hasattr(winapi, "terminate_process"):
            if winapi.terminate_process(p_pid):
                return True
    except Exception as exc:
        _log_err("safe_terminate_process.winapi", exc)

    # 2. Try psutil fallback
    try:
        import psutil
        if psutil.pid_exists(p_pid):
            p = psutil.Process(p_pid)
            p.terminate()
            try:
                p.wait(timeout=0.5)
            except Exception:
                pass
            return True
        return False
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return True
    except Exception as exc:
        _log_err("safe_terminate_process.psutil", exc)
        return False


class SysPanel(_BasePopover):
    """Sistem Detay Paneli: Donanım kaynakları (CPU, RAM, Disk) ve en çok kaynak tüketen süreçler."""

    WIDTH: int = pl.WIDTH
    RINGS_CARD_H: float = (
        ps.CARD_PAD + 15.0 + ps.CARD_GAP + 28.0 + 26.0 + 8.0 + 16.0 + ps.CARD_PAD
    )
    BODY_MAX_HEIGHT: float = 620.0
    ROW_H: float = 28.0
    ROW_GAP: float = 4.0
    VAL_COL_W: float = 106.0
    COL_GAP: float = 8.0

    process_terminated = Signal(int)
    open_file_rack_requested = Signal()
    file_rack_requested = Signal()
    opened = Signal()

    def __init__(self, parent: Optional[QWidget] = None, dock: Optional[Any] = None) -> None:
        super().__init__(parent)
        self._dock: Optional[Any] = dock or (parent if hasattr(parent, "handle_open_file_rack") else None)
        self._data: Dict[str, Any] = {}
        self._top_cpu: List[Dict[str, Any]] = []
        self._top_ram: List[Dict[str, Any]] = []
        self._cpu_val: Optional[float] = None
        self._ram_val: Optional[float] = None
        self._disk_val: Optional[float] = None
        self._ram_used_gb: Optional[float] = None
        self._ram_total_gb: Optional[float] = None
        self._row_rects: List[Tuple[QRectF, Dict[str, Any]]] = []
        self._hovered_pid: Optional[int] = None
        self._has_error: bool = False
        self._footer_note: str = "Bu bilgisayar"
        self._fetched_at_str: str = ""

        self.resize(self.WIDTH, self.compute_height())

    def show_for(
        self,
        anchor_global: Optional[QRectF] = None,
        data: Any = None,
        switch_from_x: Optional[int] = None,
    ) -> None:
        """Show the panel and announce that fresh process lists are needed."""
        super().show_for(anchor_global, data, switch_from_x)
        self.opened.emit()

    def _body_view_height(self) -> float:
        top = pl.PAD + pl.HEADER_H + pl.GAP
        bottom = self.height() - pl.PAD * 0.5 - pl.FOOTER_H - pl.GAP
        return max(0.0, bottom - top)

    def compute_height(self) -> int:
        body = min(self.BODY_MAX_HEIGHT, max(1.0, self._body_total_height()))
        total = (pl.PAD + pl.HEADER_H + pl.GAP + body
                 + pl.GAP + pl.FOOTER_H + pl.PAD * 0.5)
        return int(math.ceil(total))

    def _chrome_rects(self) -> Tuple[float, float, float]:
        body_top = pl.PAD + pl.HEADER_H + pl.GAP
        footer_top = self.height() - pl.PAD * 0.5 - pl.FOOTER_H
        body_h = max(0.0, footer_top - pl.GAP - body_top)
        return body_top, body_h, footer_top

    def _normalize_procs(self, procs: Any, proc_type: str = "cpu") -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        if not isinstance(procs, list):
            return result
        for item in procs:
            if not isinstance(item, dict):
                continue
            pid = item.get("pid")
            try:
                pid_int = int(pid) if pid is not None else 0
            except (ValueError, TypeError):
                pid_int = 0
            name = str(item.get("name") or "—")

            pct = item.get("percent")
            if pct is None:
                if proc_type == "cpu":
                    pct = item.get("cpu") if item.get("cpu") is not None else item.get("cpu_percent")
                else:
                    pct = item.get("ram") if item.get("ram") is not None else (item.get("ram_percent") or item.get("memory_percent"))
            pct_val = _safe_float(pct)
            pct_val = 0.0 if pct_val is None else pct_val

            mb_val = _safe_float(item.get("mb") if item.get("mb") is not None else item.get("ram_mb"))

            result.append({
                "pid": pid_int,
                "name": name,
                "percent": round(pct_val, 1),
                "type": proc_type,
                "mb": mb_val,
                "raw": item,
            })
        return result

    def set_data(self, d: Any = None) -> None:
        """Update panel with result from sources.fetch_system() or dict containing top_cpu_procs and top_ram_procs."""
        if d is None and sources and hasattr(sources, "fetch_system"):
            try:
                d = sources.fetch_system()
            except Exception as exc:
                _log_err("SysPanel.set_data_fetch", exc)
                d = {}
        elif not isinstance(d, dict):
            d = {}

        if d.get("err"):
            self._has_error = True
            self._data = d
            self._top_cpu = []
            self._top_ram = []
            self._cpu_val = None
            self._ram_val = None
            self._disk_val = None
            self.resize(self.WIDTH, self.compute_height())
            self.update()
            return

        self._has_error = False
        self._data = d

        self._cpu_val = _safe_float(d.get("cpu"))
        self._ram_val = _safe_float(d.get("ram"))
        self._disk_val = _safe_float(d.get("disk_c"))
        self._ram_used_gb = _safe_float(d.get("ram_used_gb"))
        self._ram_total_gb = _safe_float(d.get("ram_total_gb"))

        raw_cpu = d.get("top_cpu_procs")
        if raw_cpu is None:
            raw_cpu = d.get("top_cpu")
        self._top_cpu = self._normalize_procs(raw_cpu, proc_type="cpu")

        raw_ram = d.get("top_ram_procs")
        if raw_ram is None:
            raw_ram = d.get("top_ram") if d.get("top_ram") is not None else d.get("top")
        self._top_ram = self._normalize_procs(raw_ram, proc_type="ram")

        self._footer_note = str(d.get("source") or d.get("footer_note") or "Bu bilgisayar")
        fetched_at = d.get("fetched_at")
        if isinstance(fetched_at, (int, float)):
            try:
                self._fetched_at_str = dt.datetime.fromtimestamp(
                    float(fetched_at)
                ).astimezone().strftime("%H:%M")
            except (OverflowError, OSError, TypeError, ValueError):
                self._fetched_at_str = ""
        else:
            self._fetched_at_str = _stamp(fetched_at) if fetched_at else ""
        self.resize(self.WIDTH, self.compute_height())
        self.update()

    def _proc_card_height(self, procs: List[Dict[str, Any]]) -> float:
        """Height needed by one process list, including its empty-state line."""
        return max(1, len(procs)) * self.ROW_H + max(0, len(procs) - 1) * self.ROW_GAP

    def _process_surface_height(self) -> float:
        # The two lists share one quiet surface, with section titles and a divider.
        return (24.0 + 24.0 + 19.0 + 24.0
                + self._proc_card_height(self._top_cpu)
                + self._proc_card_height(self._top_ram))

    def _body_total_height(self) -> float:
        if self._has_error:
            return 34.0
        return (
            self.RINGS_CARD_H
            + pl.GAP
            + self._process_surface_height()
        )

    def proc_at(self, pos: QPointF | QPoint) -> Optional[Dict[str, Any]]:
        """Return the process item at the given widget coordinate."""
        pt = QPointF(pos)
        for rect, proc in self._row_rects:
            if rect.contains(pt):
                return proc
        return None

    def mouseMoveEvent(self, event: Any) -> None:
        pos = event.position()
        proc = self.proc_at(pos)
        new_pid = proc["pid"] if proc else None
        if new_pid != self._hovered_pid:
            self._hovered_pid = new_pid
            self.update()
        super().mouseMoveEvent(event)
        self._set_hand_cursor(
            self._close_hovered or self._refresh_hovered or self._hovered_pid is not None
        )

    def leaveEvent(self, event: Any) -> None:
        if self._hovered_pid is not None:
            self._hovered_pid = None
            self.update()
        super().leaveEvent(event)

    def set_dock(self, dock: Any) -> None:
        """Attach SeritDock reference to SysPanel."""
        self._dock = dock

    def open_file_rack(self) -> None:
        """Trigger Open File Rack: emit signals and invoke SeritDock.handle_open_file_rack."""
        self.open_file_rack_requested.emit()
        self.file_rack_requested.emit()

        has_connected = False
        try:
            from PySide6.QtCore import QMetaMethod
            has_connected = bool(
                self.isSignalConnected(QMetaMethod.fromSignal(self.open_file_rack_requested))
                or self.isSignalConnected(QMetaMethod.fromSignal(self.file_rack_requested))
            )
        except Exception:
            pass

        if not has_connected:
            dock = getattr(self, "_dock", None)
            if dock is None:
                p = self.parent()
                if p is not None and hasattr(p, "handle_open_file_rack"):
                    dock = p
            if dock is None:
                try:
                    import serit_v5
                    if hasattr(serit_v5, "SeritDock"):
                        dock = getattr(serit_v5.SeritDock, "_instance", None)
                except Exception:
                    pass

            if dock is not None and hasattr(dock, "handle_open_file_rack"):
                try:
                    dock.handle_open_file_rack()
                except Exception as exc:
                    _log_err("SysPanel.open_file_rack", exc)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._right_press_ctx_ts = time.monotonic()
            pos_val = event.position() if hasattr(event, "position") else event.pos()
            g_pos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            self._on_context_menu(pos_val, g_pos)
            event.accept()
            return
        super().mousePressEvent(event)

    def contextMenuEvent(self, event: Any) -> None:
        if (time.monotonic() - getattr(self, "_right_press_ctx_ts", 0.0)) < 0.08:
            if hasattr(event, "accept") and callable(event.accept):
                event.accept()
            return
        pos_val = QPoint(0, 0)
        pos = getattr(event, "pos", None)
        if callable(pos):
            pos_val = pos()
        elif hasattr(event, "position") and callable(event.position):
            p: Any = event.position()
            pos_val = p.toPoint() if hasattr(p, "toPoint") else QPoint(int(getattr(p, "x", lambda: 0)()), int(getattr(p, "y", lambda: 0)()))

        global_pos = getattr(event, "globalPos", None)
        if callable(global_pos):
            g_val = global_pos()
        elif hasattr(event, "globalPosition") and callable(event.globalPosition):
            gp: Any = event.globalPosition()
            g_val = gp.toPoint() if hasattr(gp, "toPoint") else QPoint(int(getattr(gp, "x", lambda: 0)()), int(getattr(gp, "y", lambda: 0)()))
        else:
            g_val = self.mapToGlobal(pos_val)

        self._on_context_menu(pos_val, g_val)
        if hasattr(event, "accept") and callable(event.accept):
            event.accept()

    def _on_context_menu(self, pos: Any, global_pos: Any) -> None:
        """Handle right-click context menu via ActionMenu for SysPanel."""
        proc = self.proc_at(pos)
        if proc:
            self._show_proc_context_menu(proc, global_pos)
        else:
            self._show_panel_context_menu(global_pos)

    def build_proc_menu_actions(self, proc: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Build canonical ActionMenu items for a process row with 3s arm-to-confirm."""
        return [
            {
                "id": "kill_process",
                "text": "Görevi sonlandır",
                "icon": "stop",
                "danger": True,
                "confirm": True,
                "data": proc,
                "callback": lambda p=proc: self._kill_process(p),
            },
            {
                "id": "open_file_rack",
                "text": "Dosya rafını aç",
                "icon": "shelf",
                "callback": self.open_file_rack,
            },
        ]

    def build_panel_menu_actions(self) -> List[Dict[str, Any]]:
        """Build canonical ActionMenu items for SysPanel background."""
        return [
            {
                "id": "open_file_rack",
                "text": "Dosya rafını aç",
                "icon": "shelf",
                "callback": self.open_file_rack,
            },
        ]

    def _kill_process(self, proc: Dict[str, Any]) -> bool:
        """Terminate process task directly (arm-to-confirm handled in ActionMenu)."""
        pid = proc.get("pid", 0) if isinstance(proc, dict) else int(proc)
        return self.terminate_process(pid)

    def _create_proc_context_menu(self, proc: Dict[str, Any]) -> Tuple[Any, Any]:
        """Create and style ActionMenu for a process row with 'Görevi sonlandır' and 'Dosya rafını aç'."""
        menu = action_menu.ActionMenu() if action_menu is not None else None
        name = str(proc.get("name", "İşlem"))
        pid = proc.get("pid", 0)
        actions = self.build_proc_menu_actions(proc)
        if menu is not None:
            menu.set_header(name, f"PID: {pid}", glyph="chart")
            menu.set_actions(actions)
            action_kill = menu._actions[0] if menu._actions else actions[0]
        else:
            action_kill = actions[0]
        return menu, action_kill

    def _create_panel_context_menu(self) -> Tuple[Any, Any]:
        """Create and style ActionMenu for SysPanel with 'Dosya rafını aç'."""
        menu = action_menu.ActionMenu() if action_menu is not None else None
        actions = self.build_panel_menu_actions()
        if menu is not None:
            menu.set_header("Sistem Paneli", "Hızlı İşlemler", glyph="settings")
            menu.set_actions(actions)
            action_rack = menu._actions[0] if menu._actions else actions[0]
        else:
            action_rack = actions[0]
        return menu, action_rack

    def create_context_menu(self, proc: Optional[Dict[str, Any]] = None) -> Any:
        """Create and return ActionMenu with Dosya rafını aç option."""
        if proc:
            menu, _ = self._create_proc_context_menu(proc)
            return menu
        menu, _ = self._create_panel_context_menu()
        return menu

    def _exec_menu(self, menu: Any, global_pos: Any) -> Optional[Any]:
        """Execute or show context menu at global position."""
        if menu is not None and hasattr(menu, "show_at"):
            try:
                gx = float(global_pos.x())
                gy = float(global_pos.y())
            except Exception:
                gx, gy = 0.0, 0.0
            menu.show_at(QRectF(gx, gy, 1.0, 1.0))
            return None
        if menu is not None and hasattr(menu, "exec"):
            return menu.exec(global_pos)
        return None

    def _show_proc_context_menu(self, proc: Dict[str, Any], global_pos: Any) -> Any:
        """Show ActionMenu for a process row with 'Görevi sonlandır' and 'Dosya rafını aç' actions."""
        menu, action_kill = self._create_proc_context_menu(proc)
        self._context_menu = menu
        chosen = self._exec_menu(menu, global_pos)
        if chosen is not None:
            text = chosen.text() if hasattr(chosen, "text") else str(chosen)
            low = text.lower()
            if chosen == action_kill or "görevi sonlandır" in low:
                pid = proc.get("pid", 0)
                name = proc.get("name", "")
                self.prompt_terminate(pid, name)
            elif "dosya rafını aç" in low or "open file rack" in low:
                self.open_file_rack()
        return menu

    def _show_panel_context_menu(self, global_pos: Any) -> Any:
        """Show general ActionMenu for SysPanel with 'Dosya rafını aç' action."""
        menu, action_rack = self._create_panel_context_menu()
        self._context_menu = menu
        chosen = self._exec_menu(menu, global_pos)
        if chosen is not None:
            text = chosen.text() if hasattr(chosen, "text") else str(chosen)
            low = text.lower()
            if chosen == action_rack or "dosya rafını aç" in low or "open file rack" in low:
                self.open_file_rack()
        return menu

    def prompt_terminate(self, pid: int, name: str = "", ask_confirm: bool = False) -> bool:
        """Terminate a process task without blocking modal dialog."""
        if ask_confirm and not self._confirm_dialog(pid, name):
            return False
        return self.terminate_process(pid)

    def _confirm_dialog(self, pid: int, name: str = "") -> bool:
        """Inline confirmation is handled via arm-to-confirm in ActionMenu; no blocking modal."""
        return True

    def terminate_process(self, pid: int) -> bool:
        """Terminate process and update UI state."""
        ok = safe_terminate_process(pid)
        if ok:
            self.process_terminated.emit(pid)
            self._top_cpu = [p for p in self._top_cpu if p.get("pid") != pid]
            self._top_ram = [p for p in self._top_ram if p.get("pid") != pid]
            self.resize(self.WIDTH, self.compute_height())
            self.update()
        return ok

    def _paint_proc_list(
        self,
        p: QPainter,
        inner: QRectF,
        procs: List[Dict[str, Any]],
        dot_color: QColor,
        hit_clip: Optional[QRectF] = None,
    ) -> None:
        if not procs:
            p.setFont(make_font(11.5, QFont.Weight.Normal, italic=True))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, "Süreç bilgisi yok")
            return

        ry = inner.top()
        rw = inner.width()
        for proc in procs:
            row_rect = QRectF(inner.left(), ry, rw, self.ROW_H)
            hit_rect = row_rect.intersected(hit_clip) if hit_clip is not None else row_rect
            if not hit_rect.isEmpty():
                self._row_rects.append((hit_rect, proc))

            # Hover highlight
            if self._hovered_pid is not None and self._hovered_pid == proc.get("pid"):
                p.save()
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(QPen(QColor(dot_color.red(), dot_color.green(), dot_color.blue(), 86), 1.0))
                p.setBrush(QColor(dot_color.red(), dot_color.green(), dot_color.blue(), 26))
                p.drawRoundedRect(row_rect.adjusted(-6.0, 0.5, 6.0, -0.5), 7.0, 7.0)
                p.restore()

            # Value column (right-aligned): column width grows if the text
            # (e.g. "%94.1 · 13.5 GB") does not fit in the base VAL_COL_W.
            pct = proc.get("percent", 0.0)
            pct_str = f"%{pct:.1f}"
            mb = proc.get("mb")
            if proc.get("type") == "ram" and mb is not None and mb > 0:
                if mb >= 1024.0:
                    val_str = f"{pct_str} · {mb/1024.0:.1f} GB"
                else:
                    val_str = f"{pct_str} · {mb:.0f} MB"
            else:
                val_str = pct_str

            val_font = ps.font(12.0, QFont.Weight.DemiBold, tabular=True)
            val_fm = QFontMetricsF(val_font)
            val_w = max(
                self.VAL_COL_W,
                math.ceil(val_fm.horizontalAdvance(val_str)),
            )
            val_rect = QRectF(inner.right() - val_w, ry, val_w, self.ROW_H)

            # PID badge: right edge hugs the value column minus COL_GAP.
            pid_val = proc.get("pid", 0)
            pid_str = f"PID {pid_val}"
            pid_font = ps.font(10.5, QFont.Weight.Normal, tabular=True)
            pid_fm = QFontMetricsF(pid_font)
            pid_w = pid_fm.horizontalAdvance(pid_str)
            pid_right = val_rect.left() - self.COL_GAP
            pid_x = pid_right - pid_w
            pid_rect = QRectF(pid_x, ry, pid_w, self.ROW_H)

            # Process name: elided to guarantee a COL_GAP gap before the PID.
            name_x = inner.left() + 16.0
            name_font = ps.font(12.0, QFont.Weight.Medium)
            name_fm = QFontMetricsF(name_font)
            name_str = str(proc.get("name") or "—")
            name_floor = 20.0
            name_max_w = max(name_floor, (pid_x - self.COL_GAP) - name_x)
            elided_name = name_fm.elidedText(name_str, Qt.TextElideMode.ElideRight, name_max_w)
            name_w = name_fm.horizontalAdvance(elided_name)

            # Tight row: a huge PID does not fit between name and value column;
            # keep the reserved name band visible and clip the PID's overflow.
            pid_min_x = name_x + name_floor + self.COL_GAP
            pid_clipped = pid_x < pid_min_x - 0.5

            # Dot indicator
            dot_y = ry + (self.ROW_H - 6.0) / 2.0
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot_color)
            p.drawEllipse(QRectF(inner.left() + 4.0, dot_y, 6.0, 6.0))
            p.restore()

            # Process Name
            p.setFont(name_font)
            p.setPen(ps.TEXT)
            name_rect = QRectF(name_x, ry, name_w, self.ROW_H)
            p.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_name)

            # PID badge
            p.setFont(pid_font)
            p.setPen(ps.TEXT_MUTED)
            if pid_clipped:
                p.save()
                p.setClipRect(QRectF(pid_min_x, ry, val_rect.left() - self.COL_GAP - pid_min_x, self.ROW_H))
                p.drawText(pid_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, pid_str)
                p.restore()
            else:
                p.drawText(pid_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, pid_str)

            # Consumption percentage (and MB for RAM)
            p.setFont(val_font)
            p.setPen(ps.TEXT_BODY)
            p.drawText(val_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val_str)

            ry += self.ROW_H + self.ROW_GAP

    @staticmethod
    def _draw_header_icon(p: QPainter, r: QRectF) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pl._rounded(p, r, QColor(110, 168, 254, 34), 8.0, QColor(110, 168, 254, 72))
        c = r.center()
        pulse = QPainterPath()
        pulse.moveTo(c.x() - 7.0, c.y() + 1.0)
        pulse.lineTo(c.x() - 3.6, c.y() + 1.0)
        pulse.lineTo(c.x() - 1.6, c.y() - 5.2)
        pulse.lineTo(c.x() + 1.4, c.y() + 5.2)
        pulse.lineTo(c.x() + 3.6, c.y() - 0.8)
        pulse.lineTo(c.x() + 7.0, c.y() - 0.8)
        pen = QPen(ps.ACCENT, 1.75, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(pulse)
        p.restore()

    def _paint_content(self, p: QPainter) -> None:
        w = float(self.width())
        h = float(self.height())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        self._rects = {}
        self._row_rects = []

        hdr = pl.draw_header(
            p, QRectF(pl.PAD, pl.PAD, w - 2 * pl.PAD, pl.HEADER_H),
            "Sistem", icon=self._draw_header_icon, close_hover=self._close_hovered,
        )
        self._close_rect = QRectF(hdr["close"])
        self._rects["close"] = self._close_rect

        body_top, body_h, footer_top = self._chrome_rects()
        body_rect = QRectF(pl.PAD, body_top, w - 2 * pl.PAD, body_h)

        if self._has_error:
            pl.draw_status(p, QRectF(body_rect.left(), body_top, body_rect.width(), 34.0),
                           "Sistem bilgisi alınamadı", warning=True)
        else:
            p.save()
            p.setClipRect(body_rect)
            y = body_top - self._scroll_y
            card_w = w - 2 * pl.PAD

            # Hardware rings stay on their native CPU/RAM/disk percentage domain.
            c1h = self.RINGS_CARD_H
            c1_rect = QRectF(pl.PAD, y, card_w, c1h)
            inner1 = pl.draw_surface(p, c1_rect)
            pl.draw_section_title(
                p, QRectF(inner1.left(), inner1.top(), inner1.width(), 18.0),
                "Donanım kaynakları",
            )
            ring_cy = inner1.top() + 48.0
            centers = [inner1.left() + inner1.width() * (i * 2.0 + 1.0) / 6.0 for i in range(3)]

            cpu_col = ps.CPU if (self._cpu_val is None or self._cpu_val < 80.0) else ps.DANGER
            ps.draw_ring_with_text(p, centers[0], ring_cy, self._cpu_val, cpu_col, size=52.0, stroke=4.5, sub="İşlemci")

            ram_col = ps.RAM if (self._ram_val is None or self._ram_val < 85.0) else ps.DANGER
            ps.draw_ring_with_text(p, centers[1], ring_cy, self._ram_val, ram_col, size=52.0, stroke=4.5, sub="Bellek")

            disk_col = ps.DISK if (self._disk_val is None or self._disk_val < 90.0) else ps.DANGER
            ps.draw_ring_with_text(p, centers[2], ring_cy, self._disk_val, disk_col, size=52.0, stroke=4.5, sub="Disk C:")

            y += c1h + pl.GAP

            # CPU and RAM lists share a single surface; divider keeps sections distinct.
            proc_rect = QRectF(pl.PAD, y, card_w, self._process_surface_height())
            inner_proc = pl.draw_surface(p, proc_rect)
            title_h = 18.0
            title_gap = 6.0
            cpu_rows_h = self._proc_card_height(self._top_cpu)
            ram_rows_h = self._proc_card_height(self._top_ram)
            cpu_title = QRectF(inner_proc.left(), inner_proc.top(), inner_proc.width(), title_h)
            pl.draw_section_title(p, cpu_title, "İşlemci (CPU)")
            cpu_rows = QRectF(inner_proc.left(), cpu_title.bottom() + title_gap,
                              inner_proc.width(), cpu_rows_h)
            self._paint_proc_list(p, cpu_rows, self._top_cpu, dot_color=ps.CPU,
                                  hit_clip=body_rect)

            divider_y = cpu_rows.bottom() + 9.0
            p.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
            p.drawLine(QPointF(inner_proc.left(), divider_y),
                       QPointF(inner_proc.right(), divider_y))

            ram_title = QRectF(inner_proc.left(), divider_y + 10.0,
                               inner_proc.width(), title_h)
            pl.draw_section_title(p, ram_title, "Bellek (RAM)")
            ram_rows = QRectF(inner_proc.left(), ram_title.bottom() + title_gap,
                              inner_proc.width(), ram_rows_h)
            self._paint_proc_list(p, ram_rows, self._top_ram, dot_color=ps.RAM,
                                  hit_clip=body_rect)

            p.restore()
            self._paint_scroll_indicator(p, body_top, body_h)

        footer_note = f"Kaynak: {self._footer_note}"
        if self._fetched_at_str:
            footer_note += f"\nGüncelleme: {self._fetched_at_str}"
        btn = pl.draw_footer(
            p, QRectF(pl.PAD, footer_top, w - 2 * pl.PAD, pl.FOOTER_H),
            footer_note, button_hover=self._refresh_hovered,
        )
        self._refresh_rect = QRectF(btn) if btn is not None else QRectF()
        if not self._refresh_rect.isNull():
            self._rects["refresh"] = self._refresh_rect
