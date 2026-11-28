"""Modern sectioned acrylic glass popover card with refresh action for Şerit dock.

Provides high-DPI acrylic flyout panels for Claude quotas, system telemetry,
weather conditions, and financial market rates with sectioned layouts, hairline
separators, dimmed error states, tabular figures, and an interactive refresh button.
"""

from __future__ import annotations

import datetime as dt
import math
from pathlib import Path
import sys
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
import psutil
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
)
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

# Safe imports from serit package
try:
    import dock_cards
    import panel_language as pl
    import panel_style
    import sources
    import theme
    import winapi
except ImportError:
    serit_dir = str(Path(__file__).resolve().parent)
    if serit_dir not in sys.path:
        sys.path.insert(0, serit_dir)
    import dock_cards
    import panel_language as pl
    import panel_style
    import sources
    import theme
    import winapi

from logpath import LOG_PATH


def _log(msg: str) -> None:
    """Append a timestamped message to D:/Apps/serit/serit.log without raising."""
    try:
        now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"{now_str} [popover_v2] {msg}\n")
    except Exception:
        pass

def make_font(
    size_px: int,
    weight: QFont.Weight = QFont.Weight.Normal,
    tabular: bool = False,
    letter_spacing: Optional[float] = None,
) -> QFont:
    """Create a high-DPI Segoe UI Variable font instance via panel_style.font."""
    return panel_style.font(
        float(size_px),
        weight,
        tabular=tabular,
        letter_spacing=float(letter_spacing or 0.0),
    )


def get_bar_color(pct: float, default_col: QColor) -> QColor:
    """Determine progress bar color based on warning/critical thresholds."""
    if pct >= 95.0:
        return panel_style.DANGER
    if pct >= 80.0:
        return panel_style.WARN
    return default_col


def ring_color(value: Optional[float], base: QColor) -> QColor:
    """v19 kuralı: kullanım/kota halkası %90'ın altında kimlik renginde, %90 ve üstünde DANGER.

    NOT: Bu kural KULLANILAN (%) metrikler içindir (sistem halkaları vb.).
    KALAN (%) metrikleri için remaining_ring_color / remaining_bar_color kullanılır.
    """
    if value is not None and value >= 90.0:
        return panel_style.DANGER
    return base


def remaining_ring_color(value: Optional[float], base: QColor) -> QColor:
    """KALAN (%) halkası kuralı: kalan ≤ %10 → DANGER, aksi kimlik rengi.

    (Kalan azaldıkça kritik; kalan yüksekken alarm AI.)
    """
    if value is not None and value <= 10.0:
        return panel_style.DANGER
    return base


def remaining_bar_color(value: Optional[float], base: QColor) -> QColor:
    """KALAN (%) çubuk rengi: ≤ %10 → CRIT, ≤ %25 → uyarı, aksi kimlik rengi (None → soluk)."""
    if value is None:
        return panel_style.TEXT_MUTED
    if value <= 10.0:
        return panel_style.DANGER
    if value <= 25.0:
        return panel_style.WARN
    return base


def _reset_meta(iso: Any, prefix: str = "Sıfırlanır", is_session: bool = False) -> str:
    """Halka altı sıfırlanma metni; saat dock_cards.format_reset_display ile biçimlenir."""
    if not iso:
        return f"{prefix}: —"
    try:
        if is_session and hasattr(sources, "format_remaining_time"):
            rem = sources.format_remaining_time(iso)
            if rem:
                return "Sıfırlandı" if rem in ("sıfırlandı", "yenilendi") else rem
        txt = dock_cards.format_reset_display(iso)
    except Exception:
        txt = "—"
    if txt in ("sıfırlandı", "yenilendi"):
        return "Sıfırlandı"
    return f"{prefix}: {txt}"


def format_source_time(fetched_at: Optional[float] = None) -> str:
    """Format timestamp into HH:MM in Europe/Istanbul timezone."""
    now_dt = dt.datetime.now(sources.LOCAL_TZ)
    if fetched_at:
        try:
            return dt.datetime.fromtimestamp(fetched_at, tz=sources.LOCAL_TZ).strftime("%H:%M")
        except Exception:
            pass
    return now_dt.strftime("%H:%M")


def top_processes(n: int = 3) -> List[Dict[str, Any]]:
    """Return top n processes by RSS memory in MB, aggregated by process name, skipping system/idle."""
    skip = {
        "system idle process",
        "system",
        "svchost.exe",
        "registry",
        "memory compression",
        "idle",
    }
    # Hızlı yol: tek NtQuerySystemInformation çağrısı (~5 ms). psutil yolu ~440 ms
    # sürüyor ve GIL çekişmesiyle GUI'yi ~0,4 sn donduruyordu (ui_stall ölçümü, 28 Eki).
    try:
        import proc_snapshot

        fast = proc_snapshot.memory_by_name()
    except Exception:
        fast = None
    if fast is not None:
        rows = [
            {"name": k, "mb": round(v, 1)}
            for k, v in fast.items()
            if k.lower() not in skip
        ]
        rows.sort(key=lambda x: x["mb"], reverse=True)
        return rows[:n]

    agg: Dict[str, float] = {}
    try:
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                name = p.info.get("name")
                if not name:
                    continue
                if name.lower() in skip:
                    continue
                mem = p.info.get("memory_info")
                if mem and hasattr(mem, "rss"):
                    agg[name] = agg.get(name, 0.0) + (mem.rss / (1024.0 * 1024.0))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except Exception:
        pass

    sorted_procs = sorted(
        [{"name": k, "mb": round(v, 1)} for k, v in agg.items()],
        key=lambda x: x["mb"],
        reverse=True,
    )
    return sorted_procs[:n]


top_ram_processes = top_processes


def format_process_mem(mb: Optional[float]) -> str:
    """Format memory usage in MB or GB with Turkish decimal comma (e.g. '1,5 GB' or '650,0 MB')."""
    if mb is None:
        return "—"
    try:
        f = float(mb)
        if math.isnan(f) or math.isinf(f) or f < 0.0:
            return "—"
        if f >= 1024.0:
            return f"{sources.fmt_tr(f / 1024.0, 1)} GB"
        return f"{sources.fmt_tr(f, 1)} MB"
    except (ValueError, TypeError):
        return "—"


# Vector Icon Drawing Primitives
def draw_chatgpt_icon(p: QPainter, rect: QRectF) -> None:
    """ChatGPT başlık simgesi: grafit kare + beyaz OpenAI işareti (24 Kas 2026)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#3A3C42"))
    p.drawRoundedRect(rect, 5.0, 5.0)
    try:
        import dock_cards as _dc
        dev = p.device()
        dpr = dev.devicePixelRatioF() if dev is not None else 1.0
        size = min(rect.width(), rect.height()) * 0.72
        pm = _dc.get_claude_symbol_pixmap(size, dpr, color="#FFFFFF", asset="openai-symbol.svg")
        if pm is not None:
            p.drawPixmap(QRectF(rect.center().x() - size / 2.0, rect.center().y() - size / 2.0, size, size),
                         pm, QRectF(0.0, 0.0, pm.width(), pm.height()))
    except Exception:
        pass
    p.restore()


def draw_claude_icon(p: QPainter, rect: QRectF) -> None:
    """Draw Lumabar Anthropic Claude terracotta squircle with asterisk mark."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(panel_style.CLAUDE)
    p.drawRoundedRect(rect, panel_style.R_ICON_BOX, panel_style.R_ICON_BOX)

    cx, cy = rect.center().x(), rect.center().y()
    r = min(rect.width(), rect.height()) * 0.35
    d = r * 0.7071
    pen = QPen(panel_style.TEXT, 1.8, Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))
    p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
    p.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
    p.drawLine(QPointF(cx - d, cy + d), QPointF(cx + d, cy - d))
    p.restore()


def draw_sys_icon(p: QPainter, rect: QRectF) -> None:
    """Draw Direction C desktop monitor icon in ACCENT blue."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    cx, cy = rect.center().x(), rect.center().y()
    scale = min(rect.width(), rect.height()) / 24.0

    pen = QPen(QColor(panel_style.ACCENT), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    sx = cx - 12.0 * scale
    sy = cy - 12.0 * scale
    screen_rect = QRectF(sx + 2.0 * scale, sy + 3.0 * scale, 20.0 * scale, 14.0 * scale)
    p.drawRoundedRect(screen_rect, 2.0 * scale, 2.0 * scale)

    # Stand vertical:
    p.drawLine(QPointF(cx, sy + 17.0 * scale), QPointF(cx, sy + 21.0 * scale))
    # Stand base:
    p.drawLine(QPointF(cx - 4.0 * scale, sy + 21.0 * scale), QPointF(cx + 4.0 * scale, sy + 21.0 * scale))
    p.restore()


def draw_close_button(p: QPainter, rect: QRectF, hovered: bool = False) -> None:
    """Draw Lumabar header close button with R_CLOSE radius and '✕' glyph."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    bg = panel_style.BUTTON_HOVER if hovered else QColor(255, 255, 255, 10)
    p.setPen(Qt.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(rect, panel_style.R_CLOSE, panel_style.R_CLOSE)

    cx, cy = rect.center().x(), rect.center().y()
    pen = QPen(panel_style.TEXT if hovered else panel_style.TEXT_CLOSE, 1.4, Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    sz = 3.5
    p.drawLine(QPointF(cx - sz, cy - sz), QPointF(cx + sz, cy + sz))
    p.drawLine(QPointF(cx + sz, cy - sz), QPointF(cx - sz, cy + sz))
    p.restore()


def draw_c_refresh_button(
    p: QPainter,
    rect: QRectF,
    hovered: bool = False,
    pressed: bool = False,
    spin_angle: float = 0.0,
) -> None:
    """Draw Direction C footer 'Yenile' button."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    bg = panel_style.BUTTON_HOVER if (hovered or pressed) else panel_style.BUTTON_BG
    p.setPen(QPen(QColor(255, 255, 255, 16), 1.0))
    p.setBrush(bg)
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), panel_style.R_BUTTON, panel_style.R_BUTTON)

    icon_sz = 12.0
    gap = 6.0
    f_btn = panel_style.font(11.5, QFont.Weight.Medium)
    fm = QFontMetricsF(f_btn)
    txt = "Yenile"
    txt_w = fm.horizontalAdvance(txt)
    total_w = icon_sz + gap + txt_w
    start_x = rect.center().x() - total_w / 2.0
    icon_rect = QRectF(start_x, rect.center().y() - icon_sz / 2.0, icon_sz, icon_sz)

    draw_refresh_icon(p, icon_rect, angle=spin_angle)

    p.setFont(f_btn)
    p.setPen(panel_style.TEXT)
    txt_rect = QRectF(start_x + icon_sz + gap, rect.top(), txt_w + 4.0, rect.height())
    p.drawText(txt_rect, Qt.AlignLeft | Qt.AlignVCenter, txt)
    p.restore()


def draw_fx_icon(p: QPainter, rect: QRectF) -> None:
    """Draw currency / market trending icon inside a rounded green badge."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    ok = panel_style.OK
    pl._rounded(
        p,
        rect,
        QColor(ok.red(), ok.green(), ok.blue(), 34),
        6.5,
        QColor(ok.red(), ok.green(), ok.blue(), 76),
    )
    inner = rect.adjusted(2.5, 2.5, -2.5, -2.5)
    cx, cy = inner.center().x(), inner.center().y()
    r = min(inner.width(), inner.height()) * 0.42

    p.setPen(QPen(panel_style.FX_UP, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    # Trending zigzag
    path = QPainterPath()
    path.moveTo(cx - r, cy + r * 0.4)
    path.lineTo(cx - r * 0.2, cy - r * 0.2)
    path.lineTo(cx + r * 0.2, cy + r * 0.2)
    path.lineTo(cx + r, cy - r * 0.6)
    p.drawPath(path)

    # Arrow head
    p.drawLine(QPointF(cx + r * 0.5, cy - r * 0.6), QPointF(cx + r, cy - r * 0.6))
    p.drawLine(QPointF(cx + r, cy - r * 0.1), QPointF(cx + r, cy - r * 0.6))
    p.restore()


def draw_refresh_icon(p: QPainter, rect: QRectF, angle: float = 0.0) -> None:
    """Draw circular reload arrow icon with rotation support."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    cx, cy = rect.center().x(), rect.center().y()
    p.translate(cx, cy)
    p.rotate(angle)

    r = min(rect.width(), rect.height()) * 0.40
    pen = QPen(panel_style.TEXT_BTN, 1.3, Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    arc_box = QRectF(-r, -r, 2 * r, 2 * r)
    p.drawArc(arc_box, int(35 * 16), int(285 * 16))

    tip_ang = math.radians(35)
    tx = r * math.cos(tip_ang)
    ty = -r * math.sin(tip_ang)
    p.drawLine(QPointF(tx, ty), QPointF(tx + 2.5, ty + 2.5))
    p.drawLine(QPointF(tx, ty), QPointF(tx - 2.5, ty + 2.5))
    p.restore()


def _format_reset_inline(iso: Any, short_day: bool = False) -> str:
    """Format reset time like Lumabar: '2sa 13dk sonra' or 'Cmt 09:00'."""
    if not iso or not isinstance(iso, str):
        return ""
    if not short_day:
        try:
            if hasattr(sources, "format_remaining_time"):
                rem = sources.format_remaining_time(iso)
                if rem:
                    return rem if rem in ("sıfırlandı", "yenilendi") else f"sıfırlanır: {rem}"
            left = sources.left_text(iso)
            if left in ("sıfırlandı", "yenilendi"):
                return "sıfırlandı"
            return f"sıfırlanır: {left}" if left else ""
        except Exception:
            return ""
    try:
        t = dt.datetime.fromisoformat(iso)
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        loc = t.astimezone(sources.LOCAL_TZ)
        days_tr = {0: "Pzt", 1: "Sal", 2: "Çar", 3: "Per", 4: "Cum", 5: "Cmt", 6: "Paz"}
        return f"sıfırlanır: {days_tr.get(loc.weekday(), '')} {loc:%H:%M}"
    except Exception:
        try:
            left = sources.left_text(iso)
            return f"sıfırlanır: {left}" if left else ""
        except Exception:
            return ""


def _format_claude_reset(iso: Any) -> str:
    """Claude paneli sıfırlanma metni: 'Sıfırlanma: 14 Kas 09:00'.

    Europe/Istanbul (sources.LOCAL_TZ) + Türkçe ay adı (sources.TR_MONTHS);
    HER ZAMAN {gün} {AY} {SS:DD} — 'Cmt 09:00' gibi belirsiz gün adı ASLA kullanılmaz.
    Eksik/bozuk iso -> '' (metin tümüyle atılır). _format_reset_inline'a dokunulmaz.
    """
    if not iso or not isinstance(iso, str):
        return ""
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        loc = t.astimezone(sources.LOCAL_TZ)
        m = sources.TR_MONTHS.get(loc.month, "")
        return f"Sıfırlanma: {loc.day} {m} {loc:%H:%M}"
    except Exception:
        return ""


def claude_remaining_color(rem: Optional[float]) -> QColor:
    """Claude KALAN (%) bar/yüzde rengi: ≤ %10 → DANGER, ≤ %25 → WARN, aksi CLAUDE; None → soluk."""
    if rem is None:
        return panel_style.TEXT_MUTED
    if rem <= 10.0:
        return panel_style.DANGER
    if rem <= 25.0:
        return panel_style.WARN
    return panel_style.CLAUDE


def _build_subscription_rows(sub_iso: Any, extra_enabled: Any) -> List[Dict[str, Any]]:
    """Gerçek abonelik üst verisi: Başlangıç + Ek kullanım. Uydurma ödeme tarihi YOKTUR.

    Ek kullanım: True -> 'Açık', False -> 'Kapalı', None -> '—'.
    İki alan da boşsa satır yoktur (panel temiz durum metni gösterir).
    """
    rows: List[Dict[str, Any]] = []
    if sub_iso and isinstance(sub_iso, str):
        try:
            sub_dt = dt.datetime.fromisoformat(sub_iso.replace("Z", "+00:00")).astimezone(sources.LOCAL_TZ)
            m_sub = sources.TR_MONTHS.get(sub_dt.month, "")
            rows.append({"type": "wx_detail", "label": "Başlangıç", "val": f"{sub_dt.day} {m_sub} {sub_dt.year}"})
        except Exception:
            pass
    if sub_iso or extra_enabled is not None:
        rows.append({"type": "wx_detail", "label": "Ek kullanım",
                     "val": ("—" if extra_enabled is None
                             else ("Açık" if extra_enabled else "Kapalı"))})
    return rows


def _safe_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    """Parse a float safely, returning default on None/NaN/Inf/unparseable values."""
    if val is None:
        return default
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (ValueError, TypeError):
        return default


def _claude_bar_fields(rem_clamped: Optional[float], disabled_reason: str) -> Dict[str, Any]:
    """Kalan bar satırının görsel alanları.

    Honest sözleşme: rem None -> yüzde metni 'Veri alınamadı' (soluk), bar değeri None
    (yalnız iz); uydurma %0/%100 üretilmez. Limit doluysa (disabled_reason) DANGER.
    """
    if rem_clamped is None:
        return {
            "val": "Veri alınamadı",
            "col": panel_style.TEXT_MUTED,
            "bar_col": panel_style.TEXT_MUTED,
            "pct": None,
        }
    col = claude_remaining_color(rem_clamped)
    if disabled_reason:
        col = panel_style.DANGER
    return {
        "val": f"%{int(round(rem_clamped))}",
        "col": col,
        "bar_col": col,
        "pct": rem_clamped,
    }


# Content Builders
def build_chatgpt_content(data: dict) -> dict:
    """ChatGPT (Codex) kotası: Claude düzeni, ChatGPT başlığı/kaynağı (24 Kas 2026).

    İçerik türü "claude" kalır ki aynı çizim/yükseklik yolu kullanılsın; marka `brand` alanında.
    """
    if not isinstance(data, dict):
        data = {}
    content = build_claude_content(data)
    t_str = format_source_time(data.get("fetched_at"))
    content["title"] = "ChatGPT"
    content["brand"] = "chatgpt"
    content["footer_note"] = f"Hermes Codex girişinden okunur · {t_str}"
    content["footer_api_note"] = f"OpenAI kullanım API · {t_str}"
    return content


def build_claude_content(data: dict) -> dict:
    """Build sectioned popover content dictionary for Claude usage (Lumabar layout)."""
    if not isinstance(data, dict):
        data = {}
    raw_source = str(data.get("source") or "Anthropic · Claude Code")
    source = raw_source.replace(" · Claude Code girişi", "")
    t_str = format_source_time(data.get("fetched_at"))
    stale = bool(data.get("stale", False))
    err = data.get("err")

    raw_plan = str(data.get("plan") or "").strip()
    plan = raw_plan if raw_plan.startswith("Max") else (raw_plan.capitalize() if raw_plan else "")

    # --- limits sözleşmesini öncelikli kullan, yoksa legacy alanlardan türet ---
    limits = data.get("limits")
    if isinstance(limits, dict):
        fh_lim = limits.get("five_hour") or {}
        wk_lim = limits.get("weekly") or {}
        # s_rem / w_rem = GERÇEK KALAN yüzde (limits sözleşmesinin birincil alanı)
        s_rem = _safe_float(fh_lim.get("remaining_percent"), None)
        w_rem = _safe_float(wk_lim.get("remaining_percent"), None)
        # Geriye dönük uyumluluk: session/week = KULLANILAN % = 100 - kalan.
        # Bunlar legacy sözleşme alanlarıdır; dock kartları ve alarmlara dokunulmaz.
        s_num = (round(max(0.0, min(100.0, 100.0 - s_rem)), 1) if s_rem is not None else None)
        w_num = (round(max(0.0, min(100.0, 100.0 - w_rem)), 1) if w_rem is not None else None)
        # disabled_reason
        s_disabled_reason = fh_lim.get("disabled_reason") or ""
        w_disabled_reason = wk_lim.get("disabled_reason") or ""
        s_disabled = bool(fh_lim.get("disabled", bool(s_disabled_reason)))
        w_disabled = bool(wk_lim.get("disabled", bool(w_disabled_reason)))
        s_reset = fh_lim.get("reset_at") or data.get("session_reset", "")
        w_reset = wk_lim.get("reset_at") or data.get("week_reset", "")
    else:
        s_num = _safe_float(data.get("session"))
        w_num = _safe_float(data.get("week"))
        # Legacy veri: kalan = 100 - kullanılan (kullanılan % known ise)
        s_rem = (round(max(0.0, min(100.0, 100.0 - s_num)), 1) if s_num is not None else None)
        w_rem = (round(max(0.0, min(100.0, 100.0 - w_num)), 1) if w_num is not None else None)
        s_disabled_reason = ""
        w_disabled_reason = ""
        s_disabled = False
        w_disabled = False
        s_reset = data.get("session_reset", "")
        w_reset = data.get("week_reset", "")

    s_rem_clamped = max(0.0, min(100.0, s_rem)) if s_rem is not None else None
    w_rem_clamped = max(0.0, min(100.0, w_rem)) if w_rem is not None else None

    # Explicit quota windows are remaining percentages. Keep legacy model
    # utilization separate and convert only for the remaining-oriented view.
    quota_windows: List[Dict[str, Any]] = [
        {
            "label": "5 saatlik",
            "remaining": s_rem_clamped,
            "reset": _format_claude_reset(s_reset) or "Sıfırlanma: —",
            "disabled": s_disabled,
            "disabled_reason": str(s_disabled_reason or ""),
        },
        {
            "label": "Haftalık",
            "remaining": w_rem_clamped,
            "reset": _format_claude_reset(w_reset) or "Sıfırlanma: —",
            "disabled": w_disabled,
            "disabled_reason": str(w_disabled_reason or ""),
        },
    ]

    model_windows: List[Dict[str, Any]] = []
    model_names = set()
    raw_models = limits.get("models") if isinstance(limits, dict) else None
    if isinstance(raw_models, list):
        for model in raw_models:
            if not isinstance(model, dict) or not model.get("name"):
                continue
            model_name = str(model["name"])
            remaining = _safe_float(model.get("remaining_percent"), None)
            legacy_used = _safe_float(data.get(model_name.casefold()))
            if remaining is not None:
                remaining = max(0.0, min(100.0, remaining))
            reset_at = model.get("reset_at")
            model_windows.append({
                "label": model_name,
                "remaining": remaining,
                "reset": _format_claude_reset(reset_at) or "Sıfırlanma: —",
                "disabled": bool(model.get("disabled", False)),
                "disabled_reason": str(model.get("disabled_reason") or ""),
                "used_percent": (legacy_used if legacy_used is not None
                                 else (100.0 - remaining) if remaining is not None else None),
            })
            model_names.add(model_name.casefold())

    # Older source payloads expose model utilization as `opus`/`sonnet`.
    # Preserve those real windows without presenting utilization as remaining.
    for model_name, raw_value, reset_at in (
        ("Opus", data.get("opus"), w_reset),
        ("Sonnet", data.get("sonnet"), w_reset),
    ):
        used = _safe_float(raw_value)
        if used is None or model_name.casefold() in model_names:
            continue
        used = max(0.0, min(100.0, used))
        model_windows.append({
            "label": model_name,
            "remaining": round(100.0 - used, 1),
            "reset": _format_claude_reset(reset_at) or "Sıfırlanma: —",
            "disabled": False,
            "disabled_reason": "",
            "used_percent": used,
        })
        model_names.add(model_name.casefold())

    # KALAN HAK yatay barı sıfırlanma metni: 'Sıfırlanma: 14 Kas 09:00' (eksikse '')
    s_meta = _format_claude_reset(s_reset)
    w_meta = _format_claude_reset(w_reset)
    s_ring_meta = _reset_meta(s_reset, is_session=True)
    w_ring_meta = _reset_meta(w_reset, is_session=False)

    extra_rows: List[Dict[str, Any]] = []

    s_bar = _claude_bar_fields(s_rem_clamped, s_disabled_reason)
    w_bar = _claude_bar_fields(w_rem_clamped, w_disabled_reason)
    usage_rows = [
        {
            "type": "bar",
            "label": "5 saatlik kalan",
            "meta": s_disabled_reason if s_disabled_reason else s_meta,
            "val": s_bar["val"],
            "pct": s_bar["pct"],
            "col": s_bar["col"],
            "bar_col": s_bar["bar_col"],
            "sub": "",
        },
        {
            "type": "bar",
            "label": "Haftalık kalan",
            "meta": w_disabled_reason if w_disabled_reason else w_meta,
            "val": w_bar["val"],
            "pct": w_bar["pct"],
            "col": w_bar["col"],
            "bar_col": w_bar["bar_col"],
            "sub": "",
        },
    ]

    opus = data.get("opus")
    o_val = _safe_float(opus)
    if o_val is not None and o_val > 0.0:
        usage_rows.append({
            "type": "bar",
            "label": "Opus",
            "meta": w_meta,
            "val": f"%{o_val:.0f}",
            "pct": max(0.0, min(100.0, o_val)),
            "col": get_bar_color(o_val, panel_style.ACCENT),
            "bar_col": get_bar_color(o_val, panel_style.ACCENT),
            "sub": "",
        })
        extra_rows.append({
            "label": "Opus",
            "val": panel_style.pct(o_val),
            "pct": max(0.0, min(100.0, o_val)),
            "col": ring_color(o_val, panel_style.CLAUDE),
        })

    sonnet = data.get("sonnet")
    sn_val = _safe_float(sonnet)
    if sn_val is not None and sn_val > 0.0:
        usage_rows.append({
            "type": "bar",
            "label": "Sonnet",
            "meta": w_meta,
            "val": f"%{sn_val:.0f}",
            "pct": max(0.0, min(100.0, sn_val)),
            "col": get_bar_color(sn_val, panel_style.CLAUDE),
            "bar_col": get_bar_color(sn_val, panel_style.CLAUDE),
            "sub": "",
        })
        extra_rows.append({
            "label": "Sonnet",
            "val": panel_style.pct(sn_val),
            "pct": max(0.0, min(100.0, sn_val)),
            "col": ring_color(sn_val, panel_style.CLAUDE),
        })

    sections = [{"title": "KULLANIM", "rows": usage_rows}]

    sub_rows = _build_subscription_rows(
        data.get("subscribed_at"),
        # None korunur: panelde '—' (uydurma 'Kapalı' gösterilmez)
        data.get("extra_usage"),
    )
    if sub_rows:
        sections.append({"title": "ABONELİK", "rows": sub_rows})

    if stale:
        footer_note = f"Claude Code girişinden okunur · önbellek {t_str}"
        footer_api_note = f"Anthropic API · önbellek {t_str}"
    else:
        footer_note = f"Claude Code girişinden okunur · {t_str}"
        footer_api_note = f"Anthropic API · {t_str}"

    return {
        "kind": "claude",
        "title": "Claude",
        "badge": "Hata" if err else (plan if plan else None),
        "badge_bg": panel_style.BADGE_ERR_BG if err else panel_style.BADGE_NEUTRAL_BG,
        "badge_color": panel_style.BADGE_ERR_TXT if err else panel_style.BADGE_NEUTRAL_TXT,
        "plan": plan,
        "session": s_num,
        "week": w_num,
        # UI kalan değerleri: halkalar ve kontrat tüketimi için açık alanlar
        "session_rem": s_rem,
        "week_rem": w_rem,
        "remaining_session": s_rem,
        "remaining_week": w_rem,
        "session_reset": s_reset,
        "week_reset": w_reset,
        "quota_windows": quota_windows,
        "model_windows": model_windows,
        "session_reset_remaining": (
            sources.format_remaining_time(s_reset)
            if hasattr(sources, "format_remaining_time")
            else ""
        ),
        "session_meta": s_disabled_reason if s_disabled_reason else s_ring_meta,
        "week_meta": w_disabled_reason if w_disabled_reason else w_ring_meta,
        "extra_rows": extra_rows,
        # KALAN HAK yatay bar satırları (5 saatlik / haftalık + varsa Opus/Sonnet)
        "quota_rows": usage_rows,
        "subscribed_at": data.get("subscribed_at"),
        # None = veri yok -> panelde '—' (uydurma "Kapalı" gösterme)
        "extra_usage": (None if data.get("extra_usage") is None
                        else bool(data.get("extra_usage"))),
        "sub_rows": sub_rows,
        "stale": stale,
        "error": str(err) if err else None,
        "sections": sections,
        "footer_note": footer_note,
        # Panel alt bilgisi: kısa kaynak ('Anthropic API · HH:mm'; bayat: 'önbellek HH:mm')
        "footer_api_note": footer_api_note,
        "source": source,
    }


def build_sys_content(data: dict) -> dict:
    """Build sectioned popover content dictionary for system telemetry."""
    if not isinstance(data, dict):
        data = {}
    source = str(data.get("source") or "Bu bilgisayar")
    t_str = format_source_time(data.get("fetched_at"))
    stale = bool(data.get("stale", False))
    err = data.get("err")

    cpu_num = _safe_float(data.get("cpu"))
    ram_num = _safe_float(data.get("ram"))
    ram_used = _safe_float(data.get("ram_used_gb"))
    ram_total = _safe_float(data.get("ram_total_gb"))
    disk_num = _safe_float(data.get("disk_c"))

    cpu_val = cpu_num if cpu_num is not None else 0.0
    ram_val = ram_num if ram_num is not None else 0.0
    disk_val = disk_num if disk_num is not None else 0.0

    cpu_str = f"%{cpu_num:.0f}" if cpu_num is not None else "—"
    ram_str = f"%{ram_num:.0f}" if ram_num is not None else "—"
    disk_str = f"%{disk_num:.0f}" if disk_num is not None else "—"

    if ram_total is not None and ram_total > 0 and ram_used is not None:
        ram_label = f"RAM ({sources.fmt_tr(ram_used, 1)} / {sources.fmt_tr(ram_total, 1)} GB)"
        ram_meta = f"{sources.fmt_tr(ram_used, 1)} / {sources.fmt_tr(ram_total, 1)} GB"
    else:
        ram_label = "RAM"
        ram_meta = "—"

    raw_cpu_name = data.get("cpu_name") or data.get("cpu_model")
    cpu_meta = str(raw_cpu_name).strip() if raw_cpu_name else ("Kullanım" if cpu_num is not None else "—")

    disk_free = _safe_float(data.get("disk_free_gb"))
    if disk_free is not None:
        disk_meta = f"{sources.fmt_tr(disk_free, 0)} GB boş"
    elif disk_num is not None:
        disk_meta = "Dolu"
    else:
        disk_meta = "—"

    sys_rows = [
        {
            "type": "bar",
            "label": "İşlemci",
            "val": cpu_str,
            "pct": max(0.0, min(100.0, cpu_val)),
            "col": get_bar_color(cpu_val, panel_style.CPU) if cpu_num is not None else panel_style.TEXT_MUTED,
            "sub": "",
        },
        {
            "type": "bar",
            "label": ram_label,
            "val": ram_str,
            "pct": max(0.0, min(100.0, ram_val)),
            "col": get_bar_color(ram_val, panel_style.RAM) if ram_num is not None else panel_style.TEXT_MUTED,
            "sub": "",
        },
        {
            "type": "bar",
            "label": "Disk C:",
            "val": disk_str,
            "pct": max(0.0, min(100.0, disk_val)),
            "col": get_bar_color(disk_val, panel_style.DISK) if disk_num is not None else panel_style.TEXT_MUTED,
            "sub": "",
        },
    ]

    sections = [{"title": "SİSTEM", "rows": sys_rows}]

    top_ram = data.get("top_ram") or data.get("top")
    proc_rows = []
    if top_ram and isinstance(top_ram, list):
        for p_item in top_ram[:3]:
            if isinstance(p_item, dict):
                p_name = str(p_item.get("name") or "—")
                p_mb = _safe_float(p_item.get("mb") or p_item.get("ram_mb"), default=0.0)
                p_cpu = _safe_float(p_item.get("cpu"))
                row_dict = {
                    "type": "proc",
                    "name": p_name,
                    "mb": p_mb if p_mb is not None else 0.0,
                    "val": format_process_mem(p_mb),
                }
                if p_cpu is not None:
                    row_dict["cpu"] = p_cpu
                proc_rows.append(row_dict)
        if proc_rows:
            sections.append({"title": "EN ÇOK BELLEK", "rows": proc_rows})

    top_cpu = data.get("top_cpu")
    cpu_proc_rows = []
    if top_cpu and isinstance(top_cpu, list):
        for p_item in top_cpu[:3]:
            if isinstance(p_item, dict):
                p_name = str(p_item.get("name") or "—")
                p_cpu = _safe_float(p_item.get("cpu"), default=0.0)
                cpu_proc_rows.append({
                    "type": "proc",
                    "name": p_name,
                    "cpu": p_cpu if p_cpu is not None else 0.0,
                    "val": f"%{p_cpu:.0f}" if p_cpu is not None else "—",
                })
        if cpu_proc_rows:
            sections.append({"title": "EN ÇOK İŞLEMCİ", "rows": cpu_proc_rows})

    footer_note = f"Bu bilgisayar · {t_str}"

    return {
        "kind": "sys",
        "title": "Sistem",
        "badge": "Hata" if err else ("Canlı" if not stale else None),
        "badge_bg": panel_style.BADGE_ERR_BG if err else panel_style.BADGE_LIVE_BG,
        "badge_color": panel_style.BADGE_ERR_TXT if err else panel_style.BADGE_LIVE_TXT,
        "cpu": cpu_num,
        "ram": ram_num,
        "ram_used_gb": ram_used,
        "ram_total_gb": ram_total,
        "disk_c": disk_num,
        "cpu_meta": cpu_meta,
        "ram_meta": ram_meta,
        "disk_meta": disk_meta,
        "disk_free_gb": disk_free,
        "top": data.get("top") or top_ram or [],
        "top_ram": top_ram or [],
        "top_cpu": top_cpu or [],
        "stale": stale,
        "error": str(err) if err else None,
        "sections": sections,
        "footer_note": footer_note,
        "source": source,
    }


build_system_content = build_sys_content


def build_wx_content(data: dict, city: str = "Aksaray") -> dict:
    """Build sectioned popover content dictionary for weather conditions."""
    if not isinstance(data, dict):
        data = {}
    source = str(data.get("source") or "open-meteo.com")
    t_str = format_source_time(data.get("fetched_at"))
    stale = bool(data.get("stale", False))
    err = data.get("err")

    resolved_city = str(data.get("city") or city)

    temp = _safe_float(data.get("temp"))
    temp_str = f"{sources.fmt_tr(temp, 1)}°" if temp is not None else "—"
    feel = _safe_float(data.get("feel"))
    feel_str = f"{sources.fmt_tr(feel, 1)}°" if feel is not None else "—"
    desc = str(data.get("desc") or "Bilinmiyor")
    icon = str(data.get("icon") or "cloud")
    min_t = _safe_float(data.get("min"))
    max_t = _safe_float(data.get("max"))
    wind = _safe_float(data.get("wind"))

    error_message = "Hava durumu alınamadı"
    if err:
        temp_str = "—"
        feel_str = "—"
        desc = error_message

    hero = {
        "icon": icon,
        "desc": desc,
        "temp": temp_str,
        "feel_str": feel_str,
    }

    min_max_str = (
        f"{sources.fmt_tr(min_t, 1)}° / {sources.fmt_tr(max_t, 1)}°"
        if (min_t is not None and max_t is not None)
        else "—"
    )
    wind_str = f"{sources.fmt_tr(wind, 1)} km/sa" if wind is not None else "—"

    if err:
        min_max_str = "—"
        wind_str = "—"

    detail_rows = [
        {"type": "wx_detail", "label": "Hissedilen", "val": feel_str},
        {"type": "wx_detail", "label": "En düşük / En yüksek", "val": min_max_str},
        {"type": "wx_detail", "label": "Rüzgâr", "val": wind_str},
    ]

    sections = [{"title": "DETAYLAR", "rows": detail_rows}]
    footer_note = f"{source} · {t_str}" + (" · önbellek" if stale else "")

    return {
        "kind": "wx",
        "title": "Hava Durumu",
        "badge": "Hata" if err else resolved_city,
        "badge_bg": panel_style.BADGE_ERR_BG if err else panel_style.BADGE_LIVE_BG,
        "badge_color": panel_style.BADGE_ERR_TXT if err else panel_style.BADGE_LIVE_TXT,
        "stale": stale,
        "error": str(err) if err else None,
        "hero": hero,
        "now": {
            "icon": icon,
            "desc": desc,
            "temp": temp_str,
            "error": error_message if err else None,
        },
        "sections": sections,
        "footer_note": footer_note,
        "source": source,
    }


def build_fx_content(data: dict) -> dict:
    """Build sectioned popover content dictionary for financial exchange rates."""
    if not isinstance(data, dict):
        data = {}
    source = str(data.get("source") or "finans.truncgil.com")
    raw_updated = data.get("updated")
    if raw_updated and isinstance(raw_updated, str) and " " in raw_updated:
        t_str = raw_updated.split(" ")[1][:5]
    else:
        t_str = format_source_time(data.get("fetched_at"))

    stale = bool(data.get("stale", False))
    err = data.get("err")

    usd = _safe_float(data.get("usd"))
    usd_chg = _safe_float(data.get("usd_chg"))
    eur = _safe_float(data.get("eur"))
    eur_chg = _safe_float(data.get("eur_chg"))
    gold = _safe_float(data.get("gold"))
    gold_chg = _safe_float(data.get("gold_chg"))

    def format_fx_change(chg: Optional[float]) -> Tuple[str, QColor]:
        if chg is None:
            return "—", panel_style.FX_FLAT
        if chg > 0:
            return f"%{sources.fmt_tr(chg, 2)}", panel_style.FX_UP
        if chg < 0:
            return f"-%{sources.fmt_tr(abs(chg), 2)}", panel_style.FX_DOWN
        return f"%{sources.fmt_tr(chg, 2)}", panel_style.FX_FLAT

    def format_fx_val(val: Optional[float]) -> str:
        if val is None:
            return "—"
        return f"{sources.fmt_tr(val, 2)} TL"

    u_chg_str, u_col = format_fx_change(usd_chg)
    e_chg_str, e_col = format_fx_change(eur_chg)
    g_chg_str, g_col = format_fx_change(gold_chg)

    fx_rows = [
        {
            "type": "fx",
            "label": "Dolar (USD)",
            "val": format_fx_val(usd),
            "chg": u_chg_str,
            "chg_col": u_col,
        },
        {
            "type": "fx",
            "label": "Euro (EUR)",
            "val": format_fx_val(eur),
            "chg": e_chg_str,
            "chg_col": e_col,
        },
        {
            "type": "fx",
            "label": "Gram altın",
            "val": format_fx_val(gold),
            "chg": g_chg_str,
            "chg_col": g_col,
        },
    ]

    if err:
        for row in fx_rows:
            row["val"] = "—"
            row["chg"] = "—"
            row["chg_col"] = panel_style.FX_FLAT

    sections = [{"title": "KURLAR", "rows": fx_rows}]
    footer_note = f"{source} · {t_str}"

    return {
        "kind": "fx",
        "title": "Döviz",
        "badge": "Hata" if err else "Canlı",
        "badge_bg": panel_style.BADGE_ERR_BG if err else panel_style.BADGE_LIVE_BG,
        "badge_color": panel_style.BADGE_ERR_TXT if err else panel_style.BADGE_LIVE_TXT,
        "stale": stale,
        "error": str(err) if err else None,
        "sections": sections,
        "footer_note": footer_note,
        "source": source,
    }


def build_content(kind: str, data: dict, **kwargs) -> dict:
    """Route data payload to appropriate builder or return pre-built schema."""
    if not isinstance(data, dict):
        data = {}
    if "sections" in data and "footer_note" in data:
        return data

    if kind == "claude":
        return build_claude_content(data)
    elif kind == "gpt":
        return build_chatgpt_content(data)
    elif kind in ("sys", "system"):
        return build_sys_content(data)
    elif kind == "wx":
        return build_wx_content(data, **kwargs)
    elif kind == "fx":
        return build_fx_content(data)
    return build_claude_content(data)


def compute_popover_rect(
    anchor: Union[QRectF, QRect],
    width: Union[int, float, Tuple[int, int], QSize, Any],
    height: Optional[Union[int, float]] = None,
    screen_rect: Optional[Union[QRectF, QRect]] = None,
    margin: int = 8,
    gap: Optional[float] = None,
    orientation: str = "auto",
) -> QRect:
    """Ekran sınırlarına duyarlı (edge-aware) popover hedef geometrisini hesapla.

    - Monitörün sağ veya sol kenarından taşıyorsa otomatik içeri kaydırır (clamp).
    - Üst veya alt kenara çarpıyorsa açılma yönünü tersine çevirir (flip orientation).
    """
    if height is None:
        if hasattr(width, "width") and hasattr(width, "height"):
            w = int(round(width.width()))
            h = int(round(width.height()))
        elif isinstance(width, (tuple, list)) and len(width) >= 2:
            w = int(round(width[0]))
            h = int(round(width[1]))
        else:
            raise ValueError("height must be provided if width is not a size or tuple")
    else:
        w = int(round(width))
        h = int(round(height))

    actual_gap = float(panel_style.ANCHOR_GAP if gap is None else gap)
    anchor_f = QRectF(anchor) if not isinstance(anchor, QRectF) else anchor

    if screen_rect is None:
        try:
            center_pt = (
                anchor_f.center().toPoint()
                if hasattr(anchor_f.center(), "toPoint")
                else QPoint(int(anchor_f.center().x()), int(anchor_f.center().y()))
            )
            screen = QGuiApplication.screenAt(center_pt)
            if screen is None:
                screen = QGuiApplication.primaryScreen()
            if screen is not None:
                screen_rect = screen.availableGeometry()
        except Exception:
            screen_rect = None

    if screen_rect is not None:
        screen_r = screen_rect.toRect() if isinstance(screen_rect, QRectF) else screen_rect
        s_left = int(screen_r.x())
        s_top = int(screen_r.y())
        s_right = s_left + int(screen_r.width())
        s_bottom = s_top + int(screen_r.height())
    else:
        s_left, s_top, s_right, s_bottom = 0, 0, 1920, 1080

    # 1. Yatay konum (X clamp):
    # Çapanın yatay merkezinde başla; ekranın sol veya sağ kenarından taşmayı engelle
    target_x = int(round(anchor_f.center().x() - w / 2.0))
    min_x = s_left + margin
    max_x = s_right - w - margin
    if max_x >= min_x:
        target_x = max(min_x, min(max_x, target_x))
    else:
        target_x = min_x

    # 2. Dikey aday konumlar: üstte (above) veya altta (below)
    above_y = int(round(anchor_f.top() - h - actual_gap))
    below_y = int(round(anchor_f.bottom() + actual_gap))

    min_y = s_top + margin
    max_y = s_bottom - h - margin

    # 3. Açılma yönü ve kenar çarpışması kontrolü (Edge-aware Flip orientation)
    ori = (orientation or "auto").lower()
    if ori in ("above", "top"):
        # Öncelik üstte; üst kenara çarpıyorsa (above_y < min_y) yönü tersine çevirip altta aç
        if above_y < min_y:
            target_y = below_y
            final_ori = "below"
        else:
            target_y = above_y
            final_ori = "above"
    elif ori in ("below", "bottom"):
        # Öncelik altta; alt kenara çarpıyorsa (below_y > max_y) yönü tersine çevirip üstte aç
        if below_y > max_y:
            target_y = above_y
            final_ori = "above"
        else:
            target_y = below_y
            final_ori = "below"
    else:  # "auto"
        # Çapa ekranın alt yarısındaysa doğal yön "above", üst yarısındaysa "below"
        screen_mid_y = (s_top + s_bottom) / 2.0
        if anchor_f.center().y() >= screen_mid_y:
            if above_y < min_y:
                target_y = below_y
                final_ori = "below"
            else:
                target_y = above_y
                final_ori = "above"
        else:
            if below_y > max_y:
                target_y = above_y
                final_ori = "above"
            else:
                target_y = below_y
                final_ori = "below"

    # Güvenlik clamp'i (özellikle küçük / aşırı dar ekranlarda)
    if max_y >= min_y:
        target_y = max(min_y, min(max_y, target_y))
    else:
        target_y = min_y

    res = QRect(target_x, target_y, w, h)
    res.orientation = final_ori  # type: ignore[attr-defined]
    return res


# PopoverV2 Widget Implementation
class PopoverV2(QWidget):
    """Modern sectioned acrylic glass popover card with refresh button."""

    WIDTH: int = int(panel_style.PANEL_W)
    RADIUS: float = float(panel_style.R_PANEL)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        on_refresh: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)

        # Frameless translucent acrylic window setup
        self.setWindowFlags(
            Qt.Window
            | Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        panel_style.ensure_panel_shadow(self, level="flyout", radius=panel_style.R_PANEL)

        # Internal state
        self._kind: str = ""
        self._anchor_rect_global: Optional[QRectF] = None
        self._orientation: str = "above"
        self._orientation_preference: str = "auto"
        self._target_pos: QPoint = QPoint(0, 0)
        self._content: dict = {}
        self.on_refresh: Optional[Callable[[str], None]] = on_refresh

        # K4 focus coordination tracking
        self._last_close_time: float = 0.0
        self._last_close_kind: str = ""
        self._is_closing: bool = False

        self._anchor_timer = QTimer(self)
        self._anchor_timer.setSingleShot(True)
        self._anchor_timer.timeout.connect(self._on_anchor_timeout)

        self._ever_activated: bool = False
        self._deact_timer = QTimer(self)
        self._deact_timer.setSingleShot(True)
        self._deact_timer.timeout.connect(self._handle_deactivation)

        # Open / Close animation state
        self._anim_progress: float = 1.0
        self._anim_opacity: float = 1.0
        self._anim_offset_y: float = 0.0
        self._anim_scale: float = 1.0

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim_value_changed)
        self._anim.finished.connect(self._on_anim_finished)

        # Refresh button interaction & spinner state
        self._refresh_rect: QRectF = QRectF(self.WIDTH - 16.0 - 66.0, 150.0, 66.0, 22.0)
        self._close_rect: QRectF = QRectF()
        self._subscription_rect: QRectF = QRectF()
        self._subscription_expanded: bool = False
        self._kit_motion: bool = False
        self._refresh_hovered: bool = False
        self._refresh_pressed: bool = False
        self._close_hovered: bool = False
        self._subscription_hovered: bool = False
        self._refresh_spinning: bool = False
        self._spin_angle: float = 0.0

        self._spin_anim = QVariantAnimation(self)
        self._spin_anim.setDuration(600)
        self._spin_anim.setStartValue(0.0)
        self._spin_anim.setEndValue(360.0)
        self._spin_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._spin_anim.valueChanged.connect(self._on_spin_value_changed)
        self._spin_anim.finished.connect(self._on_spin_finished)

        self.resize(self.WIDTH, 200)

    # Public API
    def is_open(self, kind: Optional[str] = None) -> bool:
        """Return True if popover is open (visible and not closing)."""
        if not self.isVisible() or self._is_closing:
            return False
        if kind is not None:
            return self._kind == kind
        return True

    def recently_closed(self, kind: Optional[str] = None, threshold_ms: float = 250.0) -> bool:
        """Check if this popover kind was closed within threshold_ms to prevent K4 reopen bounce."""
        if self._last_close_time <= 0.0:
            return False
        if kind is not None and self._last_close_kind != kind:
            return False
        elapsed_ms = (time.monotonic() - self._last_close_time) * 1000.0
        return elapsed_ms <= threshold_ms

    def refresh_button_rect(self) -> QRectF:
        """Return global/local coordinates of the footer refresh button."""
        return self._refresh_rect

    def is_refresh_hit(self, pos: Union[QPointF, QPoint]) -> bool:
        """Hit test cursor against the footer refresh button."""
        return self._refresh_rect.contains(QPointF(pos))

    def trigger_refresh(self) -> None:
        """Execute refresh action: initiate spinner micro-animation and invoke callback."""
        if not self._refresh_spinning:
            self._refresh_spinning = True
            self._spin_angle = 0.0
            self._spin_anim.stop()
            self._spin_anim.start()
        self.update()

        if callable(self.on_refresh):
            try:
                self.on_refresh(self._kind)
            except Exception as exc:
                try:
                    sources.log_err("on_refresh", exc)
                except Exception:
                    pass

    # v19 ortak panel kiti ölçüleri (halka bloğu + isteğe bağlı ek satırlar)
    RING_BLOCK_H: float = 98.0        # 64 halka + 5 boşluk + 15 alt etiket + 14 meta
    EXTRA_ROW_H: float = 34.0
    SUB_ROW_H: float = 24.0
    SUB_ROW_COUNT: int = 4
    ERROR_CARD_H: float = 69.0
    WX_NOW_H: float = 52.0
    WX_ROW_H: float = 24.0
    FX_ROW_H: float = 26.0

    # Claude KALAN HAK yatay bar ölçüleri: üst satır (14) + boşluk (3.0) + ince bar (3.5) + alt nefes payı (3.5)
    CLAUDE_BAR_LINE_H: float = 14.0
    CLAUDE_BAR_ROW_H: float = 24.0

    def _kit_header_block(self) -> float:
        return panel_style.PAD + panel_style.HEADER_H + panel_style.GAP

    def _kit_card_base(self) -> float:
        return 2.0 * panel_style.CARD_PAD + 15.0 + panel_style.CARD_GAP

    def _claude_bar_rows(self, content: dict) -> List[Dict[str, Any]]:
        """KALAN HAK yatay bar satırları (quota_rows; yoksa sections[0] bar satırları)."""
        rows = content.get("quota_rows")
        if isinstance(rows, list) and rows:
            return [r for r in rows if isinstance(r, dict)]
        sections = content.get("sections")
        if isinstance(sections, list) and sections and isinstance(sections[0], dict):
            srows = sections[0].get("rows")
            if isinstance(srows, list) and srows:
                return [r for r in srows if isinstance(r, dict)]
        return []

    def _claude_quota_windows(self, content: dict) -> List[Dict[str, Any]]:
        windows = content.get("quota_windows")
        if isinstance(windows, list):
            return [row for row in windows if isinstance(row, dict)]
        # Compatibility for callers passing a pre-built Claude content schema.
        rows = self._claude_bar_rows(content)
        return [
            {
                "label": str(row.get("label") or "—"),
                "remaining": _safe_float(row.get("pct"), None),
                "reset": str(row.get("meta") or "Sıfırlanma: —"),
                "disabled": bool(row.get("disabled_reason")),
                "disabled_reason": str(row.get("disabled_reason") or ""),
            }
            for row in rows[:2]
        ]

    def _claude_model_windows(self, content: dict) -> List[Dict[str, Any]]:
        rows = content.get("model_windows")
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
        # Older pre-built schemas stored model utilization in rows after the
        # first two quota windows; convert it explicitly for the new view.
        result = []
        for row in self._claude_bar_rows(content)[2:]:
            used = _safe_float(row.get("pct"), None)
            result.append({
                "label": str(row.get("label") or "—"),
                "remaining": (max(0.0, min(100.0, 100.0 - used)) if used is not None else None),
                "reset": str(row.get("meta") or "Sıfırlanma: —"),
                "disabled": False,
                "disabled_reason": "",
                "used_percent": used,
            })
        return result

    def _claude_status_messages(self, content: dict) -> List[Tuple[str, bool]]:
        messages: List[Tuple[str, bool]] = []
        if content.get("error"):
            messages.append((f"Hata · {content['error']}", True))

        seen = set()
        for row in self._claude_quota_windows(content) + self._claude_model_windows(content):
            reason = str(row.get("disabled_reason") or "").strip()
            if reason and reason.casefold() not in seen:
                messages.append((reason, True))
                seen.add(reason.casefold())

        # ChatGPT'de abonelik satırı yok; Claude'a özgü "oturum bilgisi bekleniyor" notu gösterilmez.
        if not content.get("sub_rows") and content.get("brand") != "chatgpt":
            msg = "Giriş bilgisi alınamadı" if content.get("error") else "Claude oturum açma bilgisi bekleniyor"
            messages.append((msg, False))
        return messages

    def _claude_card_height(self, content: dict) -> float:
        model_row_count = int(math.ceil(len(self._claude_model_windows(content)) / 2.0))
        return 24.0 + pl.METRIC_H + model_row_count * (pl.GAP + pl.METRIC_H)

    def _claude_subscription_height(self, content: dict) -> float:
        rows = [row for row in (content.get("sub_rows") or []) if isinstance(row, dict)]
        if not rows:
            return 0.0
        return 26.0 + (len(rows) * self.SUB_ROW_H if self._subscription_expanded else 0.0)

    def _claude_card1_height(self, content: dict) -> float:
        # Her zaman en az 2 bar (5 saatlik + haftalık); Opus/Sonnet varsa ek satırlar
        n = max(2, len(self._claude_bar_rows(content)))
        return self._kit_card_base() + n * self.CLAUDE_BAR_ROW_H

    def _subscription_card_height(self, content: dict) -> float:
        # Yalnız gerçek üst veri satırları (Başlangıç / Ek kullanım); yoksa tek durum satırı
        n = len(content.get("sub_rows") or [])
        return self._kit_card_base() + max(1, n) * self.SUB_ROW_H

    def _sys_top_rows(self, content: dict) -> List[Dict[str, Any]]:
        rows = content.get("top_ram") or content.get("top")
        if not isinstance(rows, list):
            return []
        return [r for r in rows if isinstance(r, dict)][:3]

    def _sys_card1_height(self) -> float:
        return self._kit_card_base() + self.RING_BLOCK_H

    def _sys_top_card_height(self, content: dict) -> float:
        n = len(self._sys_top_rows(content))
        return self._kit_card_base() + n * self.SUB_ROW_H

    def _wx_detail_rows(self, content: dict) -> List[Dict[str, Any]]:
        sections = content.get("sections")
        if not isinstance(sections, list) or not sections:
            return []
        rows = sections[0].get("rows") if isinstance(sections[0], dict) else None
        if not isinstance(rows, list):
            return []
        return [r for r in rows if isinstance(r, dict)]

    def _wx_now_card_height(self) -> float:
        return self._kit_card_base() + self.WX_NOW_H

    def _wx_details_card_height(self, content: dict) -> float:
        return self._kit_card_base() + len(self._wx_detail_rows(content)) * self.WX_ROW_H

    def _fx_rows(self, content: dict) -> List[Dict[str, Any]]:
        sections = content.get("sections")
        if not isinstance(sections, list) or not sections:
            return []
        rows = sections[0].get("rows") if isinstance(sections[0], dict) else None
        if not isinstance(rows, list):
            return []
        return [r for r in rows if isinstance(r, dict)]

    def _fx_card_height(self, content: dict) -> float:
        return self._kit_card_base() + len(self._fx_rows(content)) * self.FX_ROW_H

    def compute_height(self, content: dict) -> int:
        """Calculate dynamic popover height based on content sections and error banner."""
        kind = content.get("kind", self._kind)
        if kind == "claude":
            h = pl.PAD + pl.HEADER_H + pl.GAP
            h += 24.0 + 8.0 + self._claude_card_height(content)
            statuses = self._claude_status_messages(content)
            if statuses:
                h += pl.GAP + len(statuses) * 34.0 + max(0, len(statuses) - 1) * 6.0
            sub_h = self._claude_subscription_height(content)
            if sub_h:
                h += pl.GAP + sub_h
            h += pl.GAP + pl.FOOTER_H + pl.PAD
            return int(math.ceil(h))

        if kind == "sys":
            h = self._kit_header_block()
            if content.get("error"):
                h += self.ERROR_CARD_H + panel_style.GAP
            h += self._sys_card1_height()
            if self._sys_top_rows(content):
                h += panel_style.GAP + self._sys_top_card_height(content)
            h += panel_style.GAP + panel_style.FOOTER_H + panel_style.PAD
            return int(math.ceil(h))

        if kind == "wx":
            h = self._kit_header_block()
            h += self._wx_now_card_height()
            h += panel_style.GAP + self._wx_details_card_height(content)
            h += panel_style.GAP + panel_style.FOOTER_H + panel_style.PAD
            return int(math.ceil(h))

        if kind == "fx":
            h = self._kit_header_block()
            h += self._fx_card_height(content)
            h += panel_style.GAP + panel_style.FOOTER_H + panel_style.PAD
            return int(math.ceil(h))

        # Fallback / özel şemalar için panel_style v2 tek tip kart yüksekliği
        ps = panel_style
        h = ps.PAD + ps.HEADER_H + ps.GAP
        if content.get("error"):
            h += self.ERROR_CARD_H + ps.GAP
        if content.get("hero"):
            h += 2.0 * ps.CARD_PAD + 52.0 + ps.GAP
        for sec in content.get("sections", []):
            has_title = bool(sec.get("title"))
            card_h = 2.0 * ps.CARD_PAD + ((15.0 + ps.CARD_GAP) if has_title else 0.0)
            rows = sec.get("rows", [])
            for r in rows:
                rtype = r.get("type", "bar")
                if rtype == "bar":
                    card_h += 34.0 + (16.0 if r.get("sub") else 0.0)
                elif rtype == "proc":
                    card_h += 24.0
                elif rtype == "fx":
                    card_h += 28.0
                elif rtype == "wx_detail":
                    card_h += 24.0
            h += card_h + ps.GAP
        h += ps.FOOTER_H + ps.PAD
        return max(130, int(math.ceil(h)))

    def _kit_close_rect(self, w: float, kind: Optional[str] = None) -> QRectF:
        k = kind if kind is not None else self._kind
        if k in ("claude", "gpt"):
            return QRectF(
                w - pl.PAD - panel_style.CLOSE_SZ,
                pl.PAD + (pl.HEADER_H - panel_style.CLOSE_SZ) / 2.0,
                panel_style.CLOSE_SZ,
                panel_style.CLOSE_SZ,
            )
        return QRectF(w - panel_style.PAD - panel_style.CLOSE_SZ,
                      panel_style.PAD + (panel_style.HEADER_H - panel_style.CLOSE_SZ) / 2.0,
                      panel_style.CLOSE_SZ, panel_style.CLOSE_SZ)

    def _kit_footer_button_rect(self, w: float, h: float, kind: Optional[str] = None) -> QRectF:
        k = kind if kind is not None else self._kind
        if k in ("claude", "gpt"):
            ft = QRectF(pl.PAD, h - pl.PAD - pl.FOOTER_H, w - 2.0 * pl.PAD, pl.FOOTER_H)
            btn_w = 82.0
            btn_h = min(28.0, max(24.0, ft.height() - 6.0))
            return QRectF(ft.right() - btn_w, ft.center().y() - btn_h / 2.0, btn_w, btn_h)
        content = QRectF(panel_style.PAD, h - panel_style.PAD - panel_style.FOOTER_H + 3.0,
                         w - 2.0 * panel_style.PAD, panel_style.FOOTER_H - 3.0)
        f_btn = panel_style.font(11.0, QFont.Weight.Medium)
        tw = QFontMetricsF(f_btn).horizontalAdvance("Yenile")
        btn_w = min(tw + 29.0, max(32.0, content.width() * 0.55))
        btn_h = min(22.0, content.height())
        return QRectF(content.right() - btn_w, content.center().y() - btn_h / 2.0, btn_w, btn_h)

    def compute_popover_rect(
        self,
        anchor: Optional[Union[QRectF, QRect]] = None,
        width: Optional[Union[int, float]] = None,
        height: Optional[Union[int, float]] = None,
        screen_rect: Optional[Union[QRectF, QRect]] = None,
        margin: int = 8,
        gap: Optional[float] = None,
        orientation: Optional[str] = None,
    ) -> QRect:
        """Popover penceresi için ekran sınırlarına duyarlı (edge-aware) hedef geometriyi hesapla."""
        anchor_rect = anchor if anchor is not None else self._anchor_rect_global
        if anchor_rect is None:
            return QRect(self.x(), self.y(), self.width(), self.height())
        w = int(width if width is not None else self.width())
        h = int(height if height is not None else self.height())
        actual_gap = float(panel_style.ANCHOR_GAP if gap is None else gap)
        ori = orientation if orientation is not None else self._orientation_preference
        return compute_popover_rect(
            anchor=anchor_rect,
            width=w,
            height=h,
            screen_rect=screen_rect,
            margin=margin,
            gap=actual_gap,
            orientation=ori,
        )

    def _kit_target_pos(self, kind: str) -> Tuple[QPoint, float]:
        """Hedef konumu ve DPR'ı hesapla (ekran sınırlarına duyarlı, edge-aware)."""
        dpr = 1.0
        if self._anchor_rect_global is None:
            return QPoint(int(self.x()), int(self.y())), dpr

        screen = QGuiApplication.screenAt(self._anchor_rect_global.center().toPoint())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        screen_geom = screen.availableGeometry() if screen is not None else None
        if screen is not None:
            dpr = screen.devicePixelRatio()

        rect = compute_popover_rect(
            anchor=self._anchor_rect_global,
            width=self.width(),
            height=self.height(),
            screen_rect=screen_geom,
            gap=panel_style.ANCHOR_GAP,
            orientation=self._orientation_preference,
        )
        self._orientation = getattr(rect, "orientation", "above")
        target_pt = rect.topLeft()
        self._target_pos = target_pt
        return target_pt, dpr

    def _panel_width_for_kind(self, kind: str) -> int:
        if kind in ("claude", "gpt"):
            return int(pl.WIDTH)
        if kind == "cal":
            return int(panel_style.PANEL_W)
        return int(panel_style.WIDTH.get(kind, panel_style.PANEL_W))

    def show_for(
        self,
        kind: str,
        anchor_rect_global: Union[QRectF, QRect],
        content_dict: dict,
        switch_from_x: Optional[int] = None,
        orientation: str = "auto",
        **kwargs,
    ) -> None:
        """Position centered above/below anchor and animate in with shared panel_style motion."""
        if kind != self._kind:
            self._subscription_expanded = False
        self._subscription_rect = QRectF()
        self._kind = kind
        self._anchor_rect_global = (
            QRectF(anchor_rect_global) if anchor_rect_global is not None else None
        )
        self._orientation_preference = orientation
        self._content = build_content(kind, content_dict, **kwargs)
        self._kit_motion = True

        panel_w = self._panel_width_for_kind(kind)
        h = self.compute_height(self._content)
        self.resize(panel_w, h)
        self._close_rect = self._kit_close_rect(float(panel_w))
        self._refresh_rect = self._kit_footer_button_rect(float(panel_w), float(h))

        target, dpr = self._kit_target_pos(kind)
        try:
            hwnd = int(self.winId())
            winapi.enable_acrylic(hwnd, 0x50181612, enabled=False)
            winapi.set_round_region(hwnd, self.width(), self.height(),
                                    int(panel_style.R_PANEL), dpr)
        except Exception:
            pass

        self._is_closing = False
        self._ever_activated = False
        self._deact_timer.stop()
        self._anchor_timer.stop()
        panel_style.animate_in(self, target, switch_from_x=switch_from_x,
                               direction=getattr(self, "_orientation", None))
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._ever_activated = bool(self.isActiveWindow())

    def update_data(self, kind: str, content_dict: dict, **kwargs) -> bool:
        """Update content of currently open popover in-place if kind matches."""
        if not self.isVisible() or self._is_closing or self._kind != kind:
            return False
        self._content = build_content(kind, content_dict, **kwargs)
        panel_w = self._panel_width_for_kind(kind)
        h = self.compute_height(self._content)
        if h != self.height() or panel_w != self.width():
            self.resize(panel_w, h)
            self._close_rect = self._kit_close_rect(float(panel_w))
            self._refresh_rect = self._kit_footer_button_rect(float(panel_w), float(h))
            target, dpr = self._kit_target_pos(kind)
            try:
                hwnd = int(self.winId())
                winapi.set_round_region(hwnd, self.width(), self.height(),
                                        int(panel_style.R_PANEL), dpr)
            except Exception:
                pass
            self.move(target)
        else:
            self._refresh_rect = self._kit_footer_button_rect(float(panel_w), float(h))
        self.update()
        return True

    def _on_kit_closed(self) -> None:
        self._is_closing = False
        self.update()

    def _toggle_claude_subscription(self) -> None:
        self._subscription_expanded = not self._subscription_expanded
        height = self.compute_height(self._content)
        if height != self.height() or self.width() != pl.WIDTH:
            self.resize(pl.WIDTH, height)
            self._close_rect = self._kit_close_rect(float(pl.WIDTH))
            self._refresh_rect = self._kit_footer_button_rect(float(pl.WIDTH), float(height))
            target, dpr = self._kit_target_pos("claude")
            try:
                winapi.set_round_region(int(self.winId()), self.width(), self.height(),
                                        int(panel_style.R_PANEL), dpr)
            except Exception:
                pass
            self.move(target)
        self.update()

    def hide_animated(self) -> None:
        """Trigger close transition: fade 1->0, slide 6px in 150ms InQuad, then hide."""
        self._deact_timer.stop()
        self._anchor_timer.stop()
        if not self.isVisible() or self._is_closing:
            return

        self._is_closing = True
        self._ever_activated = False
        self._last_close_time = time.monotonic()
        self._last_close_kind = self._kind

        if self._kit_motion:
            panel_style.animate_out(self, on_done=self._on_kit_closed)
            return

        self._anim.stop()
        start_val = self._anim_progress
        duration = max(40, int(panel_style.ANIM_CLOSE_MS * start_val))

        self._anim.setDuration(duration)
        self._anim.setEasingCurve(QEasingCurve.Type.InQuad)
        self._anim.setStartValue(start_val)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def hide_instant(self) -> None:
        """Close without animation (capsule section switch)."""
        self._deact_timer.stop()
        self._anchor_timer.stop()
        self._ever_activated = False
        if not self.isVisible():
            self._is_closing = False
            return
        self._is_closing = True
        self._last_close_time = time.monotonic()
        self._last_close_kind = self._kind
        if self._kit_motion:
            panel_style.animate_out(self, on_done=self._on_kit_closed, instant=True)
        else:
            self._anim.stop()
            self.hide()
            self._is_closing = False
            self.update()

    def render_to_image(self, dpr: float = 2.0) -> QImage:
        """Render current popover view offscreen to a high-DPI ARGB32 QImage."""
        w_phys = int(self.width() * dpr)
        h_phys = int(self.height() * dpr)
        img = QImage(w_phys, h_phys, QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.transparent)

        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        saved_op = self._anim_opacity
        saved_off = self._anim_offset_y
        saved_scale = self._anim_scale
        self._anim_opacity = 1.0
        self._anim_offset_y = 0.0
        self._anim_scale = 1.0

        self._paint_card(p)

        self._anim_opacity = saved_op
        self._anim_offset_y = saved_off
        self._anim_scale = saved_scale

        p.end()
        return img

    # Animation Callbacks
    def _on_anim_value_changed(self, val: float) -> None:
        self._anim_progress = float(val)
        self._anim_opacity = max(0.0, min(1.0, float(val)))
        if self._is_closing:
            self._anim_offset_y = 6.0 * (1.0 - self._anim_opacity)
            self._anim_scale = 0.96 + 0.04 * self._anim_opacity
        else:
            self._anim_offset_y = 8.0 * (1.0 - self._anim_opacity)
            self._anim_scale = 0.96 + 0.04 * self._anim_opacity
        self.update()

    def _on_anim_finished(self) -> None:
        if self._is_closing:
            self.hide()
            self._is_closing = False
            self._anim_opacity = 0.0
            self.update()

    def _on_spin_value_changed(self, val: float) -> None:
        self._spin_angle = float(val)
        self.update()

    def _on_spin_finished(self) -> None:
        self._refresh_spinning = False
        self._spin_angle = 0.0
        self.update()

    def _on_anchor_timeout(self) -> None:
        """Close popover if dock toggle was not clicked after focus transfer."""
        if not self.isActiveWindow() and self.isVisible() and not self._is_closing:
            self.hide_animated()

    # Event Handlers
    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide_animated()
            event.accept()
            return
        super().keyPressEvent(event)

    def _handle_deactivation(self) -> None:
        if self.isActiveWindow() or not self.isVisible() or self._is_closing:
            return
        cursor_pos = QCursor.pos()
        if self._anchor_rect_global is not None and self._anchor_rect_global.contains(QPointF(cursor_pos)):
            # K4 Fix: Clicking on the same anchor chip caused deactivation.
            # Record close timestamp so recently_closed() works, but allow dock click.
            self._last_close_time = time.monotonic()
            self._last_close_kind = self._kind
            self._anchor_timer.start(300)
            return
        self.hide_animated()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.ActivationChange:
            if self.isActiveWindow():
                self._ever_activated = True
                self._deact_timer.stop()
                self._anchor_timer.stop()
            elif self.isVisible() and not self._is_closing:
                if event.spontaneous():
                    if self._ever_activated:
                        self._deact_timer.start(0)
                else:
                    self._handle_deactivation()
        super().changeEvent(event)

    def hideEvent(self, event) -> None:
        self._is_closing = False
        self._ever_activated = False
        self._deact_timer.stop()
        self._anchor_timer.stop()
        self._last_close_time = time.monotonic()
        self._last_close_kind = self._kind
        super().hideEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        close_rect = self._close_rect if self._kit_motion else QRectF(self.width() - 32.0, 12.0, 22.0, 22.0)

        is_refresh = self._refresh_rect.contains(pos)
        is_close = close_rect.contains(pos)
        is_subscription = self._kind == "claude" and self._subscription_rect.contains(pos)

        need_update = False
        if is_refresh != self._refresh_hovered:
            self._refresh_hovered = is_refresh
            need_update = True
        if is_close != self._close_hovered:
            self._close_hovered = is_close
            need_update = True
        if is_subscription != self._subscription_hovered:
            self._subscription_hovered = is_subscription
            need_update = True

        if is_refresh or is_close or is_subscription:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.unsetCursor()

        if need_update:
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            pos = event.position()
            close_rect = self._close_rect if self._kit_motion else QRectF(self.width() - 32.0, 12.0, 22.0, 22.0)

            if close_rect.contains(pos):
                self.hide_animated()
                event.accept()
                return
            if self._kind == "claude" and self._subscription_rect.contains(pos):
                self._toggle_claude_subscription()
                event.accept()
                return
            if self._refresh_rect.contains(pos):
                self._refresh_pressed = True
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._refresh_pressed:
            self._refresh_pressed = False
            pos = event.position()
            if self._refresh_rect.contains(pos):
                self.trigger_refresh()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        if (
            self._refresh_hovered
            or self._refresh_pressed
            or self._close_hovered
            or self._subscription_hovered
        ):
            self._refresh_hovered = False
            self._refresh_pressed = False
            self._close_hovered = False
            self._subscription_hovered = False
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        if not self._kit_motion and self._anim_opacity <= 0.001:
            return

        try:
            p = QPainter(self)
            try:
                p.setRenderHint(QPainter.Antialiasing)
                p.setRenderHint(QPainter.TextAntialiasing)
                if self._kit_motion:
                    self._paint_card(p)
                else:
                    p.setOpacity(self._anim_opacity)
                    cx = self.width() / 2.0
                    cy = self.height() / 2.0
                    p.translate(cx, cy + self._anim_offset_y)
                    p.scale(self._anim_scale, self._anim_scale)
                    p.translate(-cx, -cy)
                    self._paint_card(p)
            finally:
                p.end()
        except Exception as e:
            _log(f"paintEvent error: {e}")

    # Painting Internal Implementation
    def _paint_kit_error_card(self, p: QPainter, x0: float, y: float, cw: float) -> float:
        """Hata kartını çiz ve kart yüksekliğini döndür."""
        err_inner = panel_style.draw_card(
            p, QRectF(x0, y, cw, self.ERROR_CARD_H), "Durum")
        f_err = panel_style.font(11.5, QFont.Weight.Medium)
        p.setFont(f_err)
        p.setPen(panel_style.DANGER)
        fm = QFontMetricsF(f_err)
        txt = fm.elidedText(str(self._content.get("error") or "—"),
                            Qt.TextElideMode.ElideRight, err_inner.width())
        p.drawText(err_inner, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)
        return self.ERROR_CARD_H

    def _paint_claude_bar_row(self, p: QPainter, rect: QRectF, row: Dict[str, Any]) -> None:
        """Tek kalan-hak satırı: etiket solda, sıfırlanma/durum + % kalan sağda, altta ince yatay bar.

        Bar KALAN yüzdesiyle dolar; veri yoksa yalnız iz (uydurma yok), limit doluysa DANGER.
        """
        ps = panel_style
        line_h = self.CLAUDE_BAR_LINE_H
        top_rect = QRectF(rect.left(), rect.top(), rect.width(), line_h)

        pct_txt = str(row.get("val") or "—")
        row_col = row.get("col")
        pct_col = row_col if isinstance(row_col, QColor) else ps.TEXT_MUTED
        bar_col_raw = row.get("bar_col")
        bar_col = bar_col_raw if isinstance(bar_col_raw, QColor) else pct_col
        meta = str(row.get("meta") or "")
        label = str(row.get("label") or "—")

        # Yüzde (sağ uç)
        f_pct = ps.font(11.0, QFont.Weight.DemiBold, tabular=True)
        fm_pct = QFontMetricsF(f_pct)
        pct_w = fm_pct.horizontalAdvance(pct_txt) + 2.0
        pct_rect = QRectF(top_rect.right() - pct_w, top_rect.top(), pct_w, line_h)
        p.setFont(f_pct)
        p.setPen(pct_col)
        p.drawText(pct_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, pct_txt)

        # Sıfırlanma / durum metni (sağda, yüzdenin solunda; eksikse atlanır)
        f_meta = ps.font(10.0, QFont.Weight.Normal)
        fm_meta = QFontMetricsF(f_meta)
        meta_max = max(0.0, (pct_rect.left() - 6.0) - top_rect.left())
        meta_elided = fm_meta.elidedText(meta, Qt.TextElideMode.ElideRight, meta_max) if meta else ""
        meta_w = fm_meta.horizontalAdvance(meta_elided) if meta_elided else 0.0
        if meta_elided:
            p.setFont(f_meta)
            p.setPen(ps.TEXT_MUTED)
            p.drawText(
                QRectF(pct_rect.left() - 6.0 - meta_w, top_rect.top(), meta_w, line_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, meta_elided,
            )

        # Etiket (sol)
        f_lbl = ps.font(10.0, QFont.Weight.Normal)
        fm_lbl = QFontMetricsF(f_lbl)
        lbl_max = max(20.0, top_rect.width() - (meta_w + 6.0 if meta_elided else 0.0) - pct_w - 12.0)
        p.setFont(f_lbl)
        p.setPen(ps.TEXT_BODY)
        p.drawText(
            QRectF(top_rect.left(), top_rect.top(), lbl_max, line_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm_lbl.elidedText(label, Qt.TextElideMode.ElideRight, lbl_max),
        )

        # İnce yatay bar (kalan yüzdesiyle dolar; veri yoksa yalnız iz)
        bar_h = 3.5
        bar_r = QRectF(rect.left(), top_rect.bottom() + 3.0, rect.width(), bar_h)
        ps.draw_thin_bar(p, bar_r, row.get("pct"), bar_col)

    def _paint_claude_panel(self, p: QPainter, w: float, h: float) -> None:
        """Claude paneli: ortak chrome, eşlenmiş kalan pencereleri ve katlı abonelik ayrıntısı."""
        content = self._content
        x0 = pl.PAD
        cw = w - 2.0 * pl.PAD

        panel_style.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))

        header_rect = QRectF(x0, pl.PAD, cw, pl.HEADER_H)
        is_gpt = content.get("brand") == "chatgpt"
        hdr = pl.draw_header(
            p, header_rect, str(content.get("title") or "Claude"),
            icon=draw_chatgpt_icon if is_gpt else draw_claude_icon,
            close_hover=self._close_hovered,
        )
        if hdr.get("close") is not None:
            self._close_rect = QRectF(hdr["close"])

        y = pl.PAD + pl.HEADER_H + pl.GAP
        section_rect = QRectF(x0, y, cw, 24.0)
        pl.draw_section_title(p, section_rect, "Kalan hak")
        plan = str(content.get("plan") or "").strip()
        if plan:
            p.save()
            p.setFont(make_font(11, QFont.Weight.Medium))
            p.setPen(pl.COLOR_MUTED)
            p.drawText(QRectF(section_rect.left() + 180.0, section_rect.top(),
                              section_rect.width() - 180.0, section_rect.height()),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, plan)
            p.restore()
        y += section_rect.height() + 8.0

        card_h = self._claude_card_height(content)
        inner = pl.draw_surface(p, QRectF(x0, y, cw, card_h))
        quota_windows = self._claude_quota_windows(content)
        model_windows = self._claude_model_windows(content)
        all_windows = quota_windows[:2] + model_windows
        if not all_windows:
            all_windows = [
                {"label": "5 saatlik", "remaining": None, "reset": "", "disabled": False},
                {"label": "Haftalık", "remaining": None, "reset": "", "disabled": False},
            ]
        cell_gap = 12.0
        cell_w = (inner.width() - cell_gap) / 2.0
        row_y = inner.top()
        for idx in range(0, len(all_windows), 2):
            if idx > 0:
                divider_y = row_y - pl.GAP / 2.0
                p.setPen(QPen(pl.COLOR_EDGE, 1.0))
                p.drawLine(QPointF(inner.left(), divider_y), QPointF(inner.right(), divider_y))
            pair = all_windows[idx:idx + 2]
            for col, window in enumerate(pair):
                rect = QRectF(inner.left() + col * (cell_w + cell_gap), row_y, cell_w, pl.METRIC_H)
                remaining = _safe_float(window.get("remaining"), None)
                reset_text = str(window.get("reset") or "Sıfırlanma: —")
                unknown_text = "Veri alınamadı"
                if remaining is None and reset_text != "Sıfırlanma: —":
                    unknown_text += " · " + reset_text.removeprefix("Sıfırlanma: ")
                pl.draw_metric(
                    p, rect, str(window.get("label") or "—"),
                    remaining, reset_text,
                    panel_style.CHATGPT if is_gpt else panel_style.CLAUDE,
                    disabled=bool(window.get("disabled")),
                    unknown_text=unknown_text,
                )
            row_y += pl.METRIC_H + pl.GAP
        y += card_h

        statuses = self._claude_status_messages(content)
        if statuses:
            y += pl.GAP
            for index, (message, warning) in enumerate(statuses):
                pl.draw_status(p, QRectF(x0, y, cw, 34.0), message, warning=warning)
                y += 34.0 + (6.0 if index < len(statuses) - 1 else 0.0)

        raw_rows = [row for row in (content.get("sub_rows") or []) if isinstance(row, dict)]
        self._subscription_rect = QRectF()
        if raw_rows:
            y += pl.GAP
            self._subscription_rect = QRectF(x0, y, cw, 26.0)
            p.save()
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if self._subscription_hovered:
                pl._rounded(
                    p,
                    self._subscription_rect.adjusted(-6.0, 0.5, 6.0, -0.5),
                    QColor(255, 255, 255, 16),
                    7.0,
                    QColor(110, 168, 254, 84),
                )
            sub_fg = pl.COLOR_TEXT if self._subscription_hovered else pl.COLOR_MUTED
            p.setFont(make_font(12, QFont.Weight.DemiBold))
            p.setPen(sub_fg)
            p.drawText(self._subscription_rect.adjusted(0.0, 0.0, -24.0, 0.0),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       "Abonelik ayrıntıları")
            chevron_x = self._subscription_rect.right() - 9.0
            chevron_y = self._subscription_rect.center().y()
            dy = -2.5 if self._subscription_expanded else 2.5
            p.setPen(QPen(sub_fg, 1.5, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(QPointF(chevron_x - 4.0, chevron_y - dy), QPointF(chevron_x, chevron_y + dy))
            p.drawLine(QPointF(chevron_x, chevron_y + dy), QPointF(chevron_x + 4.0, chevron_y - dy))
            p.restore()
            y += self._subscription_rect.height()

            if self._subscription_expanded:
                for index, row in enumerate(raw_rows):
                    row_rect = QRectF(x0 + 6.0, y, cw - 12.0, self.SUB_ROW_H)
                    if index:
                        p.setPen(QPen(pl.COLOR_EDGE, 1.0))
                        p.drawLine(QPointF(row_rect.left(), row_rect.top()),
                                   QPointF(row_rect.right(), row_rect.top()))
                    p.setFont(make_font(11, QFont.Weight.Medium))
                    p.setPen(pl.COLOR_MUTED)
                    p.drawText(row_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                               str(row.get("label") or "—"))
                    p.setPen(pl.COLOR_TEXT)
                    p.drawText(row_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                               str(row.get("val") or "—"))
                    y += self.SUB_ROW_H

        fy = h - pl.PAD - pl.FOOTER_H
        note = str(content.get("footer_api_note") or content.get("footer_note") or "Anthropic API · —")
        button = pl.draw_footer(
            p, QRectF(x0, fy, cw, pl.FOOTER_H), f"Kaynak: {note}",
            button_hover=self._refresh_hovered,
            button_spinning=self._refresh_spinning,
            spin_angle=self._spin_angle,
        )
        self._refresh_rect = QRectF(button)

    def _paint_sys_panel(self, p: QPainter, w: float, h: float) -> None:
        """Sistem paneli: üç halka (İşlemci/Bellek/Disk C:), süreç kartı ve alt bilgi."""
        ps = panel_style
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        x0 = ps.PAD
        cw = w - 2.0 * ps.PAD
        y = ps.PAD
        content = self._content
        err = bool(content.get("error"))
        stale = bool(content.get("stale"))

        chip = content.get("badge")
        dot = ps.DANGER if err else (ps.WARN if stale else None)
        hdr = ps.draw_header(
            p, QRectF(x0, y, cw, ps.HEADER_H), "Sistem", icon=draw_sys_icon,
            chip=chip, chip_dot=dot if chip else None, close_hover=self._close_hovered,
        )
        if hdr.get("close") is not None:
            self._close_rect = QRectF(hdr["close"])
        y += ps.HEADER_H + ps.GAP

        if err:
            y += self._paint_kit_error_card(p, x0, y, cw) + ps.GAP

        # DONANIM KAYNAKLARI kartı
        c1h = self._sys_card1_height()
        inner = ps.draw_card(p, QRectF(x0, y, cw, c1h), "Donanım kaynakları")
        ring_cy = inner.top() + 32.0
        centers = [inner.left() + inner.width() * (i * 2.0 + 1.0) / 6.0 for i in range(3)]
        cpu_val = content.get("cpu")
        ram_val = content.get("ram")
        disk_val = content.get("disk_c")
        ps.draw_ring_with_text(
            p, centers[0], ring_cy, cpu_val, ring_color(cpu_val, ps.CPU),
            size=64.0, stroke=5.0, sub="İşlemci",
            meta=str(content.get("cpu_meta") or "—"),
        )
        ps.draw_ring_with_text(
            p, centers[1], ring_cy, ram_val, ring_color(ram_val, ps.RAM),
            size=64.0, stroke=5.0, sub="Bellek",
            meta=str(content.get("ram_meta") or "—"),
        )
        ps.draw_ring_with_text(
            p, centers[2], ring_cy, disk_val, ring_color(disk_val, ps.DISK),
            size=64.0, stroke=5.0, sub="Disk C:",
            meta=str(content.get("disk_meta") or "—"),
        )
        y += c1h + ps.GAP

        # EN ÇOK BELLEK KULLANANLAR kartı (yalnız gerçek satırlar varsa)
        top_rows = self._sys_top_rows(content)
        if top_rows:
            c2h = self._sys_top_card_height(content)
            inner = ps.draw_card(p, QRectF(x0, y, cw, c2h), "En çok bellek kullananlar")
            dot_colors = [ps.RAM, ps.CPU, QColor(255, 255, 255, 90)]
            ry = inner.top()
            for i, row in enumerate(top_rows):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(dot_colors[min(i, len(dot_colors) - 1)])
                p.drawEllipse(QRectF(inner.left(), ry + 9.0, 6.0, 6.0))

                f_name = ps.font(12.0, QFont.Weight.Medium)
                p.setFont(f_name)
                p.setPen(ps.TEXT)
                name_rect = QRectF(inner.left() + 14.0, ry, inner.width() - 130.0, self.SUB_ROW_H)
                name = QFontMetricsF(f_name).elidedText(
                    str(row.get("name") or "—"), Qt.TextElideMode.ElideRight, name_rect.width())
                p.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)

                mb = _safe_float(row.get("mb"), None)
                cpu = _safe_float(row.get("cpu"), None)
                if mb is not None:
                    mem_txt = format_process_mem(mb)
                elif "val" in row:
                    mem_txt = str(row["val"])
                else:
                    mem_txt = "—"

                if cpu is not None and cpu > 0.0:
                    val_txt = f"%{cpu:.0f} · {mem_txt}"
                else:
                    val_txt = mem_txt

                p.setFont(ps.font(12.0, QFont.Weight.DemiBold, tabular=True))
                p.setPen(ps.TEXT_BODY)
                p.drawText(QRectF(inner.right() - 116.0, ry, 116.0, self.SUB_ROW_H),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val_txt)
                ry += self.SUB_ROW_H
            y += c2h + ps.GAP

        fy = h - ps.PAD - ps.FOOTER_H
        btn = ps.draw_footer(
            p, QRectF(x0, fy, cw, ps.FOOTER_H),
            str(content.get("footer_note") or "Bu bilgisayar · —"), "Yenile",
            button_hover=self._refresh_hovered,
            button_spinning=self._refresh_spinning,
            spin_angle=self._spin_angle,
        )
        if btn is not None:
            self._refresh_rect = QRectF(btn)

    @staticmethod
    def _draw_wx_header_icon(p: QPainter, r: QRectF, icon_name: str) -> None:
        pl._rounded(p, r, QColor(110, 168, 254, 34), 6.5, QColor(110, 168, 254, 72))
        theme.draw_weather_icon(p, r.adjusted(2.0, 2.0, -2.0, -2.0), icon_name)

    def _paint_wx_panel(self, p: QPainter, w: float, h: float) -> None:
        """Hava durumu paneli: ŞU AN (ikon + açıklama + büyük sıcaklık) ve DETAYLAR."""
        ps = panel_style
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        x0 = ps.PAD
        cw = w - 2.0 * ps.PAD
        y = ps.PAD
        content = self._content
        err = bool(content.get("error"))
        now = content.get("now") if isinstance(content.get("now"), dict) else {}
        icon_name = str(now.get("icon") or (content.get("hero") or {}).get("icon") or "cloud")

        hdr = ps.draw_header(
            p, QRectF(x0, y, cw, ps.HEADER_H), str(content.get("title") or "Hava Durumu"),
            icon=lambda pp, r, ic=icon_name: self._draw_wx_header_icon(pp, r, ic),
            chip=content.get("badge"),
            chip_dot=ps.DANGER if err else None,
            close_hover=self._close_hovered,
        )
        if hdr.get("close") is not None:
            self._close_rect = QRectF(hdr["close"])
        y += ps.HEADER_H + ps.GAP

        # ŞU AN kartı
        inner = ps.draw_card(
            p, QRectF(x0, y, cw, self._wx_now_card_height()), "Şu an")
        row = QRectF(inner.left(), inner.top(), inner.width(), self.WX_NOW_H)
        if err:
            p.setFont(ps.font(13.0, QFont.Weight.DemiBold))
            p.setPen(ps.TEXT_BODY)
            p.drawText(row, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       str(now.get("error") or "Hava durumu alınamadı"))
            p.setFont(ps.f_hero(34.0))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(row, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "—")
        else:
            icon_box = QRectF(row.left(), row.center().y() - 19.0, 38.0, 38.0)
            try:
                theme.draw_weather_icon(p, icon_box, icon_name)
            except Exception:
                pass
            p.setFont(ps.font(13.0, QFont.Weight.DemiBold))
            p.setPen(ps.TEXT)
            desc_rect = QRectF(row.left() + 46.0, row.top(), row.width() - 46.0 - 112.0, row.height())
            desc = QFontMetricsF(ps.font(13.0, QFont.Weight.DemiBold)).elidedText(
                str(now.get("desc") or "—"), Qt.TextElideMode.ElideRight, desc_rect.width())
            p.drawText(desc_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, desc)
            p.setFont(ps.f_hero(34.0))
            p.setPen(ps.TEXT)
            p.drawText(QRectF(row.right() - 112.0, row.top(), 112.0, row.height()),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       str(now.get("temp") or "—"))
        y += self._wx_now_card_height() + ps.GAP

        # DETAYLAR kartı
        detail_rows = self._wx_detail_rows(content)
        inner = ps.draw_card(
            p, QRectF(x0, y, cw, self._wx_details_card_height(content)), "Detaylar")
        ry = inner.top()
        for item in detail_rows:
            p.setFont(ps.font(12.5, QFont.Weight.Medium))
            p.setPen(ps.TEXT_BODY)
            p.drawText(QRectF(inner.left(), ry, inner.width() * 0.62, self.WX_ROW_H),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       str(item.get("label") or "—"))
            p.setFont(ps.font(12.5, QFont.Weight.DemiBold, tabular=True))
            p.setPen(ps.TEXT)
            p.drawText(QRectF(inner.right() - inner.width() * 0.36, ry, inner.width() * 0.36, self.WX_ROW_H),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       str(item.get("val") or "—"))
            ry += self.WX_ROW_H
        y += self._wx_details_card_height(content) + ps.GAP

        fy = h - ps.PAD - ps.FOOTER_H
        btn = ps.draw_footer(
            p, QRectF(x0, fy, cw, ps.FOOTER_H),
            str(content.get("footer_note") or "open-meteo.com · —"), "Yenile",
            button_hover=self._refresh_hovered,
            button_spinning=self._refresh_spinning,
            spin_angle=self._spin_angle,
        )
        if btn is not None:
            self._refresh_rect = QRectF(btn)

    def _paint_fx_panel(self, p: QPainter, w: float, h: float) -> None:
        """Döviz paneli: KURLAR kartında değer ve günlük değişim."""
        ps = panel_style
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))
        x0 = ps.PAD
        cw = w - 2.0 * ps.PAD
        y = ps.PAD
        content = self._content
        err = bool(content.get("error"))

        hdr = ps.draw_header(
            p, QRectF(x0, y, cw, ps.HEADER_H), str(content.get("title") or "Döviz"),
            icon=draw_fx_icon,
            chip=content.get("badge"),
            chip_dot=ps.DANGER if err else None,
            close_hover=self._close_hovered,
        )
        if hdr.get("close") is not None:
            self._close_rect = QRectF(hdr["close"])
        y += ps.HEADER_H + ps.GAP

        rows = self._fx_rows(content)
        inner = ps.draw_card(p, QRectF(x0, y, cw, self._fx_card_height(content)), "Kurlar")
        ry = inner.top()
        f_val = ps.font(12.5, QFont.Weight.DemiBold, tabular=True)
        f_chg = ps.font(10.5, QFont.Weight.Medium, tabular=True)
        for item in rows:
            p.setFont(ps.font(12.5, QFont.Weight.Medium))
            p.setPen(ps.TEXT_BODY)
            p.drawText(QRectF(inner.left(), ry, inner.width() * 0.46, self.FX_ROW_H),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       str(item.get("label") or "—"))

            chg = str(item.get("chg") or "—")
            chg_col = item.get("chg_col") or ps.FX_FLAT
            p.setFont(f_chg)
            p.setPen(chg_col)
            chg_w = QFontMetricsF(f_chg).horizontalAdvance(chg)
            p.drawText(QRectF(inner.right() - chg_w, ry, chg_w, self.FX_ROW_H),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, chg)

            val = str(item.get("val") or "—")
            p.setFont(f_val)
            p.setPen(ps.TEXT)
            val_right = inner.right() - chg_w - 8.0
            val_w = QFontMetricsF(f_val).horizontalAdvance(val)
            p.drawText(QRectF(val_right - val_w, ry, val_w, self.FX_ROW_H),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val)
            ry += self.FX_ROW_H
        y += self._fx_card_height(content) + ps.GAP

        fy = h - ps.PAD - ps.FOOTER_H
        btn = ps.draw_footer(
            p, QRectF(x0, fy, cw, ps.FOOTER_H),
            str(content.get("footer_note") or "finans.truncgil.com · —"), "Yenile",
            button_hover=self._refresh_hovered,
            button_spinning=self._refresh_spinning,
            spin_angle=self._spin_angle,
        )
        if btn is not None:
            self._refresh_rect = QRectF(btn)

    def _paint_card(self, p: QPainter) -> None:
        cur_kind = self._content.get("kind", self._kind)
        if cur_kind == "claude":
            self._paint_claude_panel(p, float(self.width()), float(self.height()))
            return
        if cur_kind == "sys":
            self._paint_sys_panel(p, float(self.width()), float(self.height()))
            return
        if cur_kind == "wx":
            self._paint_wx_panel(p, float(self.width()), float(self.height()))
            return
        if cur_kind == "fx":
            self._paint_fx_panel(p, float(self.width()), float(self.height()))
            return

        ps = panel_style
        w = float(self.width())
        h = float(self.height())
        ps.draw_panel_shell(p, QRectF(0.0, 0.0, w, h))

        x0 = ps.PAD
        cw = w - 2.0 * ps.PAD
        y = ps.PAD

        # 1. Başlık (standart panel_style.draw_header: ikon + başlık + rozet + tıklanabilir ×)
        def _draw_kind_icon(pp: QPainter, ir: QRectF) -> None:
            if cur_kind == "wx":
                hero_icon = (self._content.get("hero") or {}).get("icon", "cloud")
                self._draw_wx_header_icon(pp, ir, str(hero_icon))
            elif cur_kind == "fx":
                draw_fx_icon(pp, ir)
            elif cur_kind == "sys":
                draw_sys_icon(pp, ir)
            elif cur_kind == "gpt":
                draw_chatgpt_icon(pp, ir)
            else:
                draw_claude_icon(pp, ir)

        err_msg = self._content.get("error")
        stale = bool(self._content.get("stale"))
        badge = self._content.get("badge")
        if stale and not badge:
            badge = "Önbellek"
        chip_dot = ps.DANGER if err_msg else (ps.WARN if stale else None)
        hdr = ps.draw_header(
            p,
            QRectF(x0, y, cw, ps.HEADER_H),
            str(self._content.get("title") or "Bilgi"),
            icon=_draw_kind_icon,
            chip=str(badge) if badge else None,
            chip_dot=chip_dot if badge else None,
            close_hover=self._close_hovered,
        )
        if hdr.get("close") is not None:
            self._close_rect = QRectF(hdr["close"])
        y += ps.HEADER_H + ps.GAP

        # 2. Hata kartı (varsa)
        if err_msg:
            y += self._paint_kit_error_card(p, x0, y, cw) + ps.GAP

        sections = self._content.get("sections", [])
        hero = self._content.get("hero")
        is_dimmed = bool(err_msg and (bool(sections) or bool(hero)))
        if is_dimmed:
            p.save()
            p.setOpacity(0.48)

        # 3. Hero kartı (varsa)
        if hero:
            hero_h = 2.0 * ps.CARD_PAD + 52.0
            inner_h = ps.draw_card(p, QRectF(x0, y, cw, hero_h), None)
            h_icon = hero.get("icon", "cloud")
            try:
                theme.draw_weather_icon(p, QRectF(inner_h.left(), inner_h.center().y() - 18.0, 36.0, 36.0), h_icon)
            except Exception:
                pass
            p.setFont(ps.font(13.0, QFont.Weight.DemiBold))
            p.setPen(ps.TEXT)
            p.drawText(QRectF(inner_h.left() + 44.0, inner_h.top() + 4.0, inner_h.width() - 134.0, 20.0),
                       Qt.AlignLeft | Qt.AlignVCenter, str(hero.get("desc") or ""))
            p.setFont(ps.font(11.0))
            p.setPen(ps.TEXT_MUTED)
            p.drawText(QRectF(inner_h.left() + 44.0, inner_h.top() + 26.0, inner_h.width() - 134.0, 16.0),
                       Qt.AlignLeft | Qt.AlignVCenter, f"Hissedilen {hero.get('feel_str', '—')}")
            p.setFont(ps.f_hero(28.0))
            p.setPen(ps.TEXT)
            p.drawText(QRectF(inner_h.right() - 88.0, inner_h.top(), 88.0, inner_h.height()),
                       Qt.AlignRight | Qt.AlignVCenter, str(hero.get("temp") or "—"))
            y += hero_h + ps.GAP

        # 4. Bölümler & Kartlar
        for sec in sections:
            sec_title = sec.get("title")
            rows = sec.get("rows", [])
            rows_h = 0.0
            for r in rows:
                rtype = r.get("type", "bar")
                if rtype == "bar":
                    rows_h += 34.0 + (16.0 if r.get("sub") else 0.0)
                elif rtype == "proc":
                    rows_h += 24.0
                elif rtype == "fx":
                    rows_h += 28.0
                elif rtype == "wx_detail":
                    rows_h += 24.0

            card_h = 2.0 * ps.CARD_PAD + ((15.0 + ps.CARD_GAP) if sec_title else 0.0) + rows_h
            inner = ps.draw_card(p, QRectF(x0, y, cw, card_h), str(sec_title) if sec_title else None)
            ry = inner.top()

            for r_idx, r in enumerate(rows):
                rtype = r.get("type", "bar")
                if rtype == "bar":
                    f_lbl = ps.font(12.0, QFont.Weight.DemiBold)
                    p.setFont(f_lbl)
                    p.setPen(ps.TEXT)
                    val_str = str(r.get("val") or "—")
                    f_val = ps.font(12.0, QFont.Weight.DemiBold, tabular=True)
                    val_w = QFontMetricsF(f_val).horizontalAdvance(val_str) + 4.0
                    p.setFont(f_val)
                    p.setPen(r.get("col") if isinstance(r.get("col"), QColor) else ps.TEXT)
                    p.drawText(QRectF(inner.right() - val_w, ry, val_w, 16.0),
                               Qt.AlignRight | Qt.AlignVCenter, val_str)

                    meta_str = str(r.get("meta") or "")
                    meta_w = 0.0
                    if meta_str:
                        f_meta = ps.font(10.5)
                        fm_meta = QFontMetricsF(f_meta)
                        meta_max = max(32.0, inner.width() - val_w - 110.0)
                        meta_el = fm_meta.elidedText(meta_str, Qt.TextElideMode.ElideRight, meta_max)
                        meta_w = fm_meta.horizontalAdvance(meta_el)
                        p.setFont(f_meta)
                        p.setPen(ps.TEXT_MUTED)
                        p.drawText(QRectF(inner.right() - val_w - 8.0 - meta_w, ry, meta_w, 16.0),
                                   Qt.AlignRight | Qt.AlignVCenter, meta_el)

                    lbl_w = max(40.0, inner.width() - val_w - (meta_w + 12.0 if meta_w else 8.0))
                    p.setFont(f_lbl)
                    p.setPen(ps.TEXT_BODY)
                    p.drawText(QRectF(inner.left(), ry, lbl_w, 16.0),
                               Qt.AlignLeft | Qt.AlignVCenter,
                               QFontMetricsF(f_lbl).elidedText(str(r.get("label") or ""), Qt.TextElideMode.ElideRight, lbl_w))

                    bar_col = r.get("bar_col") if isinstance(r.get("bar_col"), QColor) else (
                        r.get("col") if isinstance(r.get("col"), QColor) else ps.ACCENT
                    )
                    ps.draw_thin_bar(p, QRectF(inner.left(), ry + 21.0, inner.width(), 5.0), r.get("pct"), bar_col)
                    ry += 34.0
                    sub = r.get("sub")
                    if sub:
                        f_sub = ps.font(10.5)
                        p.setFont(f_sub)
                        p.setPen(ps.TEXT_MUTED)
                        p.drawText(QRectF(inner.left(), ry - 2.0, inner.width(), 14.0),
                                   Qt.AlignLeft | Qt.AlignVCenter,
                                   QFontMetricsF(f_sub).elidedText(str(sub), Qt.TextElideMode.ElideRight, inner.width()))
                        ry += 16.0

                elif rtype == "proc":
                    p.setFont(ps.font(12.0, QFont.Weight.Medium))
                    p.setPen(ps.TEXT_BODY)
                    p.drawText(QRectF(inner.left(), ry, inner.width() - 96.0, 20.0),
                               Qt.AlignLeft | Qt.AlignVCenter, str(r.get("name") or ""))
                    mb_raw = _safe_float(r.get("mb"), 0.0)
                    mb_val = mb_raw if mb_raw is not None else 0.0
                    p.setFont(ps.font(12.0, QFont.Weight.DemiBold, tabular=True))
                    p.setPen(ps.TEXT)
                    p.drawText(QRectF(inner.right() - 90.0, ry, 90.0, 20.0),
                               Qt.AlignRight | Qt.AlignVCenter, format_process_mem(mb_val))
                    ry += 24.0

                elif rtype == "fx":
                    p.setFont(ps.font(12.5, QFont.Weight.Medium))
                    p.setPen(ps.TEXT_BODY)
                    p.drawText(QRectF(inner.left(), ry, inner.width() * 0.46, 24.0),
                               Qt.AlignLeft | Qt.AlignVCenter, str(r.get("label") or ""))
                    val_str = str(r.get("val") or "—")
                    chg_str = str(r.get("chg") or "—")
                    chg_col = r.get("chg_col") or ps.FX_FLAT
                    f_chg = ps.font(10.5, QFont.Weight.Medium, tabular=True)
                    f_val = ps.font(12.5, QFont.Weight.DemiBold, tabular=True)
                    cw_chg = QFontMetricsF(f_chg).horizontalAdvance(chg_str)
                    vw_val = QFontMetricsF(f_val).horizontalAdvance(val_str)
                    p.setFont(f_chg)
                    p.setPen(chg_col)
                    p.drawText(QRectF(inner.right() - cw_chg, ry, cw_chg, 24.0), Qt.AlignRight | Qt.AlignVCenter, chg_str)
                    p.setFont(f_val)
                    p.setPen(ps.TEXT)
                    p.drawText(QRectF(inner.right() - cw_chg - 8.0 - vw_val, ry, vw_val, 24.0),
                               Qt.AlignRight | Qt.AlignVCenter, val_str)
                    ry += 28.0

                elif rtype == "wx_detail":
                    val_str = str(r.get("val") or "—")
                    f_val = ps.font(12.0, QFont.Weight.DemiBold, tabular=True)
                    val_w = min(145.0, QFontMetricsF(f_val).horizontalAdvance(val_str) + 4.0)
                    p.setFont(f_val)
                    p.setPen(ps.TEXT)
                    p.drawText(QRectF(inner.right() - val_w, ry, val_w, 20.0), Qt.AlignRight | Qt.AlignVCenter, val_str)
                    f_lbl = ps.font(12.0, QFont.Weight.Medium)
                    lbl_w = max(60.0, inner.width() - val_w - 10.0)
                    p.setFont(f_lbl)
                    p.setPen(ps.TEXT_BODY)
                    p.drawText(QRectF(inner.left(), ry, lbl_w, 20.0),
                               Qt.AlignLeft | Qt.AlignVCenter,
                               QFontMetricsF(f_lbl).elidedText(str(r.get("label") or ""), Qt.TextElideMode.ElideRight, lbl_w))
                    ry += 24.0

                if r_idx < len(rows) - 1:
                    p.setPen(QPen(ps.FOOTER_LINE, 1.0))
                    p.drawLine(QPointF(inner.left(), ry - 2.0), QPointF(inner.right(), ry - 2.0))

            y += card_h + ps.GAP

        if is_dimmed:
            p.restore()

        # 5. Alt çubuk (standart panel_style.draw_footer)
        fy = h - ps.PAD - ps.FOOTER_H
        btn = ps.draw_footer(
            p,
            QRectF(x0, fy, cw, ps.FOOTER_H),
            str(self._content.get("footer_note") or "—"),
            "Yenile",
            button_hover=self._refresh_hovered,
            button_spinning=self._refresh_spinning,
            spin_angle=self._spin_angle,
        )
        if btn is not None:
            self._refresh_rect = QRectF(btn)
