"""top_strip.py — Şerit iki parçalı mimarisinin üst durum şeridi (TopStrip) ve ortak kota halka çizicisi.

%100 opak, olay güdümlü (boşta sıfır repaint) üst şerit:
  * Sol  : Boş (4 AI kota halkası alt bara, Başlat düğmesinin sağına taşındı)
  * Orta : Yatay olarak tam merkezli saat + tarih bloğu
  * Sağ  : Wi-Fi, Ses, Parlaklık, Pil, Bildirim Zili

Özellikler:
  * Tüm renk/ölçü sabitleri ``top_strip_tokens.TopStripTokens`` içinden okunur (sihirli sabit yok).
  * Ortak kota halkası düzen/çizim/tooltip yardımcıları (``bottom_bar_quota_tokens``,
    ``layout_quota_slots``, ``draw_quota_strip``, ``format_quota_slot_tooltip``) alt bar
    tarafından doğrudan yeniden kullanılır.
  * Tıklamalar odak çalmaz (``WA_ShowWithoutActivating`` + ``NoFocus``).
  * ``slot_clicked(key, global_rect)``, ``slot_context_menu(key, global_rect)`` ve
    ``wheel_action(key, delta_y)`` sinyalleri ile koordinatöre bağlanır; ayrıca
    ``bind_dock(dock)`` / ``route_slot_click(dock, key, global_rect)`` yardımcılarıyla
    mevcut Şerit panellerini üst şeridin **altına** doğru açar.
  * ``AppBarController(ABE_TOP)`` üzerinden üst kenar çalışma alanı rezervasyonunu yönetir.
"""

from __future__ import annotations

from dataclasses import dataclass
import datetime as dt
import math
from pathlib import Path
import re
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QByteArray, QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QToolTip, QWidget

import appbar
import dock_cards
import grok_quota
import top_strip_tokens as tst

# ==============================================================================
# 1. SABİT ANAHTAR SIRALARI VE TÜRKÇE TARİH FORMATI
# ==============================================================================

WINDOW_TITLE = "Şerit Üst"

APP_DIR = Path(__file__).resolve().parent
ASSETS_DIR = APP_DIR / "assets"

QUOTA_ITEMS: Tuple[Tuple[str, str, str], ...] = (
    ("claude", "Claude", "Cl"),
    ("gpt", "Codex", "Cx"),
    ("ag", "Antigravity", "AG"),
    ("oc", "Grok", "Gr"),
)

QUOTA_LABELS: Dict[str, str] = {k: lbl for k, lbl, _ in QUOTA_ITEMS}

QUOTA_LOGO_ASSETS: Dict[str, str] = {
    "claude": "claude-symbol.svg",
    "gpt": "openai-symbol.svg",
    "ag": "antigravity-glyph.png",
    "oc": "grok-symbol.svg",
}

RIGHT_SLOTS_ORDER: Tuple[str, ...] = ("wifi", "vol", "bright", "bat", "notifications")
# Kısa tarih artık sağda değil, saat kapsülünde saatin yanında çizilir (patron, 26 Kas 2026).
CLOCK_DATE_GAP: float = 9.0
CLOCK_DATE_DOT: float = 0.0
CLOCK_TIME_SCALE: float = 1.22  # saat büyük (patron seçimi C)
CLOCK_BLOCK_FONT: float = 9.5

TR_MONTHS_SHORT: Tuple[str, ...] = (
    "",
    "Oca",
    "Şub",
    "Mar",
    "Nis",
    "May",
    "Haz",
    "Tem",
    "Ağu",
    "Eyl",
    "Eki",
    "Kas",
    "Ara",
)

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

TR_WEEKDAYS_FULL: Tuple[str, ...] = (
    "Pazartesi",
    "Salı",
    "Çarşamba",
    "Perşembe",
    "Cuma",
    "Cumartesi",
    "Pazar",
)


def format_top_strip_time(now: Optional[dt.datetime] = None) -> str:
    """Üst şerit orta saat kapsülü: yalnızca ``HH:MM`` (ör. ``22:37``)."""
    cur = now if now is not None else dt.datetime.now()
    return cur.strftime("%H:%M")


def format_top_strip_date(now: Optional[dt.datetime] = None) -> str:
    """Üst şerit sağ kısa tarih: Türkçe kısa gün + gün + kısa ay (ör. ``Per 26 Kas``).

    İşletim sistemi locale'inden bağımsız sabit Türkçe tablolar kullanır.
    """
    cur = now if now is not None else dt.datetime.now()
    w = TR_WEEKDAYS_SHORT[cur.weekday()] if 0 <= cur.weekday() <= 6 else ""
    m = TR_MONTHS_SHORT[cur.month] if 1 <= cur.month <= 12 else str(cur.month)
    return f"{w} {cur.day} {m}"


def format_clock_block_lines(now: Optional[dt.datetime] = None) -> Tuple[str, str]:
    """Saat yanındaki iki satırlık tarih bloğu: (\"PER · 26 KAS\", \"Kasım 2026\")."""
    cur = now if now is not None else dt.datetime.now()
    w = TR_WEEKDAYS_SHORT[cur.weekday()] if 0 <= cur.weekday() <= 6 else ""
    ms = TR_MONTHS_SHORT[cur.month] if 1 <= cur.month <= 12 else str(cur.month)
    mf = TR_MONTHS_FULL[cur.month] if 1 <= cur.month <= 12 else str(cur.month)
    top = f"{w} · {cur.day} {ms}".replace("i", "İ").upper()
    wf = TR_WEEKDAYS_FULL[cur.weekday()] if "TR_WEEKDAYS_FULL" in globals() else w
    return wf, f"{cur.day:02d}.{cur.month:02d}.{cur.year}"


def _win11_font(px: float, weight: QFont.Weight) -> QFont:
    """Windows 11 saat yazı tipi (Segoe UI Variable Display/Text), yoksa Segoe UI."""
    from PySide6.QtGui import QFontDatabase
    fams = set(QFontDatabase.families())
    fam = next((f for f in ("Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI") if f in fams), "Segoe UI")
    f = QFont(fam)
    f.setPixelSize(max(8, int(round(px))))
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def format_top_strip_full_date(now: Optional[dt.datetime] = None) -> str:
    """Tooltip için tam Türkçe tarih + saat: ``26 Kasım 2026 Perşembe · 22:37``."""
    cur = now if now is not None else dt.datetime.now()
    m = TR_MONTHS_FULL[cur.month] if 1 <= cur.month <= 12 else str(cur.month)
    w = TR_WEEKDAYS_FULL[cur.weekday()] if 0 <= cur.weekday() <= 6 else ""
    return f"{cur.day} {m} {cur.year} {w} · {cur.strftime('%H:%M')}"


def format_top_strip_clock(now: Optional[dt.datetime] = None, *, full: bool = False) -> str:
    """Geriye dönük uyumluluk için Türkçe tek satır tarih + saat biçimleyici."""
    cur = now if now is not None else dt.datetime.now()
    m = TR_MONTHS_SHORT[cur.month] if 1 <= cur.month <= 12 else str(cur.month)
    w = TR_WEEKDAYS_SHORT[cur.weekday()] if 0 <= cur.weekday() <= 6 else ""
    if full:
        m = TR_MONTHS_FULL[cur.month] if 1 <= cur.month <= 12 else str(cur.month)
        w = TR_WEEKDAYS_FULL[cur.weekday()] if 0 <= cur.weekday() <= 6 else ""
    return f"{cur.day} {m} {w} · {cur.strftime('%H:%M')}"


# ==============================================================================
# 2. GERÇEK VERİ KAYNAKLARINDAN OKUYUCULAR (Uydurma sayı yok — '—' politikası)
# ==============================================================================

def _safe_pct(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return max(0.0, min(100.0, f))


def _remaining_from_used(used: Any) -> Optional[float]:
    p = _safe_pct(used)
    if p is None:
        return None
    return round(max(0.0, min(100.0, 100.0 - p)), 1)


def _used_from_remaining(rem: Any) -> Optional[float]:
    p = _safe_pct(rem)
    if p is None:
        return None
    return round(max(0.0, min(100.0, 100.0 - p)), 1)


_ACCOUNT_DISPLAY_NAMES: Dict[str, str] = {
    "personala": "Personala",
    "personalb": "Personalb",
    "team": "TEAM",
    "studio": "Studio",
}


def _display_account_name(raw_acc: Any, norm_acc: str = "") -> str:
    norm = _normalize_account_key(raw_acc) or norm_acc
    if norm in _ACCOUNT_DISPLAY_NAMES:
        return _ACCOUNT_DISPLAY_NAMES[norm]
    s = str(raw_acc or "").strip()
    return s


def _normalize_account_key(val: Any) -> str:
    """Türkçe karakter güvenli hesap kimliği normalleştirme (dock_cards ile tutarlı)."""
    if not val:
        return ""
    s = str(val).strip()
    s = s.replace("İ", "i").replace("I", "i").replace("ı", "i")
    s = s.replace("Ü", "u").replace("ü", "u")
    s = s.replace("Ş", "s").replace("ş", "s")
    s = s.replace("Ğ", "g").replace("ğ", "g")
    s = s.replace("Ö", "o").replace("ö", "o")
    s = s.replace("Ç", "c").replace("ç", "c")
    low = s.lower()
    if "personalb" in low:
        return "personalb"
    if "team" in low or "exampleteam" in low:
        return "team"
    if "studio" in low:
        return "studio"
    if "personala" in low or "kisisel" in low or "personal" in low:
        return "personala"
    return low


@dataclass(frozen=True)
class QuotaWindows:
    """Bir AI servisi için 5 saatlik (iç/üst yay) ve haftalık (dış/alt yay) KALAN kota penceresi (%0..100)."""

    five_hour: Optional[float] = None
    weekly: Optional[float] = None
    five_hour_reset: str = ""
    weekly_reset: str = ""
    weekly_label: str = "haftalık"
    account: str = ""
    group: str = ""

    @property
    def binding(self) -> Optional[float]:
        """En kısıtlayıcı (en düşük kalan) pencere yüzdesi; her ikisi yoksa None."""
        vals = [v for v in (self.five_hour, self.weekly) if v is not None]
        return min(vals) if vals else None


def _pick_reset_str(obj: Any, keys: Tuple[str, ...]) -> str:
    if not isinstance(obj, dict):
        return ""
    for k in keys:
        v = obj.get(k)
        if v is not None:
            s = str(v).strip()
            if s and s != "—":
                return s
    return ""


def _window_remaining_pct(win: Any) -> Optional[float]:
    if not isinstance(win, dict):
        return None
    rem = _safe_pct(win.get("remaining_percent"))
    if rem is not None:
        return round(rem, 1)
    for k in ("used_percent", "used", "pct", "percent"):
        p = _safe_pct(win.get(k))
        if p is not None:
            return round(max(0.0, min(100.0, 100.0 - p)), 1)
    return None


def _limit_window_remaining(win: Any, *, allow_disabled: bool = True) -> Optional[float]:
    if not isinstance(win, dict):
        return None
    if win.get("status", "known") not in ("known", "ok"):
        return None
    rem = _safe_pct(win.get("remaining_percent"))
    if rem is None:
        rem = _remaining_from_used(win.get("used_percent"))
    if rem is None:
        return None
    if not allow_disabled and win.get("disabled") and rem > 0.0:
        return None
    return round(rem, 1)


def extract_claude_windows(data: Optional[Dict[str, Any]]) -> QuotaWindows:
    """``store.get('claude')`` / ``store.get('gpt')`` sözlüğünden 5 saatlik + haftalık KALAN pencereleri okur."""
    if not isinstance(data, dict) or data.get("err"):
        return QuotaWindows()

    five_h: Optional[float] = None
    weekly: Optional[float] = None
    r5 = _pick_reset_str(data, ("session_reset_remaining", "session_reset", "five_hour_reset"))
    rw = _pick_reset_str(data, ("week_reset_remaining", "week_reset", "weekly_reset"))

    limits = data.get("limits")
    if isinstance(limits, dict):
        fh_lim = limits.get("five_hour")
        wk_lim = limits.get("weekly")
        five_h = _limit_window_remaining(fh_lim, allow_disabled=False)
        weekly = _limit_window_remaining(wk_lim, allow_disabled=True)
        if not r5:
            r5 = _pick_reset_str(fh_lim, ("reset_display", "reset_at", "reset_tr", "reset_in"))
        if not rw:
            rw = _pick_reset_str(wk_lim, ("reset_display", "reset_at", "reset_tr", "reset_in"))

    if five_h is None:
        five_h = _remaining_from_used(data.get("session"))
    if weekly is None:
        weekly = _remaining_from_used(data.get("week"))

    windows = data.get("windows")
    if isinstance(windows, list) and (five_h is None or weekly is None):
        unclassified: List[Tuple[float, str]] = []
        for w in windows:
            if not isinstance(w, dict):
                continue
            wv = _window_remaining_pct(w)
            if wv is None:
                continue
            wr = _pick_reset_str(w, ("reset_display", "reset_at", "reset_tr", "reset_in"))
            tag = (str(w.get("key") or "") + " " + str(w.get("id") or "") + " " + str(w.get("label") or "")).lower()
            if any(tok in tag for tok in ("week", "hafta", "7d", "7 g")):
                if weekly is None or wv < weekly:
                    weekly = wv
                    if wr:
                        rw = wr
            elif any(tok in tag for tok in ("five", "5h", "5 s", "session", "oturum")):
                if five_h is None or wv < five_h:
                    five_h = wv
                    if wr:
                        r5 = wr
            else:
                unclassified.append((wv, wr))
        if unclassified and five_h is None:
            best_v, best_r = min(unclassified, key=lambda x: x[0])
            five_h = best_v
            if best_r and not r5:
                r5 = best_r

    if five_h is None and weekly is None:
        accounts = data.get("accounts")
        if isinstance(accounts, list):
            for acc in accounts:
                if not isinstance(acc, dict):
                    continue
                aw = extract_claude_windows(acc)
                if aw.five_hour is not None and (five_h is None or aw.five_hour < five_h):
                    five_h = aw.five_hour
                    if aw.five_hour_reset:
                        r5 = aw.five_hour_reset
                if aw.weekly is not None and (weekly is None or aw.weekly < weekly):
                    weekly = aw.weekly
                    if aw.weekly_reset:
                        rw = aw.weekly_reset

    return QuotaWindows(five_hour=five_h, weekly=weekly, five_hour_reset=r5, weekly_reset=rw)


def extract_claude_percent(data: Optional[Dict[str, Any]]) -> Optional[float]:
    """``store.get('claude')`` / ``store.get('gpt')`` sözlüğünden bağlayıcı KALAN kota yüzdesi.

    Oturum (5 saatlik) %100 kalan iken haftalık kalan %64 ise en kısıtlayıcı (en düşük kalan)
    pencereyi (%64) döner; veri yoksa None ('—').
    """
    return extract_claude_windows(data).binding


def _ag_group_account_raw(g: Dict[str, Any]) -> str:
    acc = str(g.get("account") or "").strip()
    if acc:
        return acc
    lbl = str(g.get("label") or "").strip()
    if " · " in lbl:
        return lbl.split(" · ", 1)[0].strip()
    return ""


def _ag_group_name_raw(g: Dict[str, Any]) -> str:
    name = str(g.get("name") or "").strip()
    if name:
        return name
    lbl = str(g.get("label") or "").strip()
    if " · " in lbl:
        return lbl.split(" · ", 1)[1].strip()
    return lbl


def _extract_single_ag_group(g: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], str, str]:
    """Tek bir Antigravity grubundan (five_hour_rem, weekly_rem, r5, rw) kalan değerlerini okur."""
    grp_reset = _pick_reset_str(g, ("reset_display", "reset_at", "reset_tr", "reset_in", "reset_text"))
    five_h: Optional[float] = None
    weekly: Optional[float] = None
    r5 = ""
    rw = ""
    limits = g.get("limits")
    has_lim = False
    if isinstance(limits, dict):
        f_lim = limits.get("five_hour")
        w_lim = limits.get("weekly")
        f_val = _limit_window_remaining(f_lim, allow_disabled=False)
        w_val = _limit_window_remaining(w_lim, allow_disabled=True)
        if f_val is not None:
            has_lim = True
            five_h = f_val
            r5 = _pick_reset_str(f_lim, ("reset_display", "reset_at", "reset_tr", "reset_in")) or grp_reset
        if w_val is not None:
            has_lim = True
            weekly = w_val
            rw = _pick_reset_str(w_lim, ("reset_display", "reset_at", "reset_tr", "reset_in")) or grp_reset

    if not has_lim:
        direct_rem = _safe_pct(g.get("remaining_percent"))
        if direct_rem is not None:
            direct_rem = round(direct_rem, 1)
        else:
            for k in ("used", "pct", "percent", "used_percent"):
                p = _remaining_from_used(g.get(k))
                if p is not None:
                    direct_rem = p
                    break
        if direct_rem is not None:
            five_h = direct_rem
            r5 = grp_reset

    return five_h, weekly, r5, rw


def extract_ag_windows(
    data: Optional[Dict[str, Any]],
    active_account: Optional[str] = None,
) -> QuotaWindows:
    """``store.get('ag')`` sözlüğünden seçili profilin Gemini (yoksa en kısıtlayıcı) KALAN kota pencerelerini okur."""
    if not isinstance(data, dict) or data.get("err"):
        return QuotaWindows()
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        rem = _safe_pct(data.get("remaining_percent"))
        if rem is None:
            rem = _remaining_from_used(data.get("used"))
        return QuotaWindows(five_hour=round(rem, 1) if rem is not None else None)

    valid_groups = [g for g in groups if isinstance(g, dict)]
    if not valid_groups:
        return QuotaWindows()

    raw_acc = active_account if active_account is not None else data.get("active_account")
    req_acc = _normalize_account_key(raw_acc)
    if not req_acc:
        # Çoklu hesaplı veride açık profil verilmemişse dock varsayılanı olan 'personala' (yoksa ilk hesap) seçilir.
        distinct_accs: List[str] = []
        for g in valid_groups:
            ga = _normalize_account_key(_ag_group_account_raw(g))
            if ga and ga not in distinct_accs:
                distinct_accs.append(ga)
        if len(distinct_accs) > 1:
            req_acc = "personala" if "personala" in distinct_accs else distinct_accs[0]
        elif len(distinct_accs) == 1:
            req_acc = distinct_accs[0]

    def _matches(g: Dict[str, Any]) -> bool:
        if not req_acc:
            return True
        g_acc = _normalize_account_key(_ag_group_account_raw(g))
        if g_acc:
            return g_acc == req_acc
        lbl = str(g.get("label") or "").strip()
        lbl_norm = _normalize_account_key(lbl)
        if req_acc == "personala":
            return lbl_norm not in ("personalb", "team", "studio")
        return lbl_norm == req_acc

    matched = [g for g in valid_groups if _matches(g)]
    candidates = matched if matched else valid_groups

    def _is_primary_gemini(g: Dict[str, Any]) -> bool:
        combined = (str(g.get("name") or "") + " " + str(g.get("label") or "")).lower()
        return "gemini" in combined and "argon" not in combined

    def _is_gemini(g: Dict[str, Any]) -> bool:
        combined = (str(g.get("name") or "") + " " + str(g.get("label") or "")).lower()
        return "gemini" in combined or "argon" in combined

    primary_gemini = [g for g in candidates if _is_primary_gemini(g)]
    gemini_grps = primary_gemini if primary_gemini else [g for g in candidates if _is_gemini(g)]
    pool = gemini_grps if gemini_grps else candidates

    best_grp: Optional[Dict[str, Any]] = None
    best_vals: Tuple[Optional[float], Optional[float], str, str] = (None, None, "", "")
    best_bind: Optional[float] = None

    for g in pool:
        vals = _extract_single_ag_group(g)
        nums = [v for v in (vals[0], vals[1]) if v is not None]
        if not nums:
            continue
        bind = min(nums)
        if best_grp is None or best_bind is None or bind < best_bind:
            best_grp = g
            best_vals = vals
            best_bind = bind

    if best_grp is None:
        return QuotaWindows()

    five_h, weekly, r5, rw = best_vals
    grp_acc_raw = _ag_group_account_raw(best_grp)
    acc_name = _display_account_name(grp_acc_raw, req_acc if (grp_acc_raw or matched and req_acc and data.get("source") != "agy_cli") else "")
    grp_name = _ag_group_name_raw(best_grp)
    return QuotaWindows(
        five_hour=five_h,
        weekly=weekly,
        five_hour_reset=r5,
        weekly_reset=rw,
        account=acc_name,
        group=grp_name,
    )


def extract_ag_percent(
    data: Optional[Dict[str, Any]],
    active_account: Optional[str] = None,
) -> Optional[float]:
    """``store.get('ag')`` sözlüğünden Antigravity KALAN kota yüzdesi (aktif profilin Gemini grubu)."""
    return extract_ag_windows(data, active_account=active_account).binding


def extract_grok_windows(data: Optional[Dict[str, Any]]) -> QuotaWindows:
    """``store.get('oc')`` sözlüğünden Grok / OpenCode 5 saatlik + haftalık (veya aylık) KALAN pencereleri okur."""
    if not isinstance(data, dict) or not data.get("quota_supported"):
        return QuotaWindows()
    if str(data.get("brand") or "").lower() == "grok":
        reported = grok_quota.window(data)
        if reported is None:
            return QuotaWindows()
        period, window = reported
        return QuotaWindows(
            weekly=_window_remaining_pct(window),
            weekly_reset=_pick_reset_str(window, ("reset_display", "reset_at", "reset_tr", "reset_in")),
            weekly_label="aylık" if period == "monthly" else "haftalık",
        )
    qw = data.get("quota_windows")
    if not isinstance(qw, dict):
        return QuotaWindows()

    five_h: Optional[float] = None
    weekly: Optional[float] = None
    r5 = ""
    rw = ""
    w_label = "haftalık"

    win_5h = qw.get("five_hour")
    if isinstance(win_5h, dict):
        five_h = _window_remaining_pct(win_5h)
        r5 = _pick_reset_str(win_5h, ("reset_display", "reset_at", "reset_tr", "reset_in"))

    win_w = qw.get("weekly")
    if isinstance(win_w, dict):
        weekly = _window_remaining_pct(win_w)
        rw = _pick_reset_str(win_w, ("reset_display", "reset_at", "reset_tr", "reset_in"))
    if weekly is None:
        win_m = qw.get("monthly")
        if isinstance(win_m, dict):
            weekly = _window_remaining_pct(win_m)
            if weekly is not None:
                w_label = "aylık"
                rw = _pick_reset_str(win_m, ("reset_display", "reset_at", "reset_tr", "reset_in"))

    return QuotaWindows(
        five_hour=five_h,
        weekly=weekly,
        five_hour_reset=r5,
        weekly_reset=rw,
        weekly_label=w_label,
    )


def extract_grok_percent(data: Optional[Dict[str, Any]]) -> Optional[float]:
    """``store.get('oc')`` sözlüğünden Grok / OpenCode canlı KALAN kota yüzdesi."""
    return extract_grok_windows(data).binding


def extract_quota_windows(
    key: str,
    store: Any,
    *,
    active_ag_account: Optional[str] = None,
) -> QuotaWindows:
    """Verilen AI kota anahtarı için Store'dan 5 saatlik + haftalık KALAN pencere verisini döner."""
    data = store.get(key) if (store is not None and hasattr(store, "get")) else None
    if key in ("claude", "gpt"):
        return extract_claude_windows(data)
    if key == "ag":
        return extract_ag_windows(data, active_account=active_ag_account)
    if key == "oc":
        return extract_grok_windows(data)
    return QuotaWindows()


def extract_quota_percent(
    key: str,
    store: Any,
    *,
    active_ag_account: Optional[str] = None,
) -> Optional[float]:
    """Verilen AI kota anahtarı için Store'dan gerçek KALAN yüzde (0..100) veya None döner."""
    return extract_quota_windows(key, store, active_ag_account=active_ag_account).binding


def _format_reset_brief(raw_reset: str, now_utc: Optional[dt.datetime] = None) -> str:
    s = str(raw_reset or "").strip()
    if not s or s == "—":
        return ""
    if s.endswith(" kaldı"):
        return s[: -len(" kaldı")].strip()
    # ISO / tarih dizgelerini Türkçe kısa formata çevir
    if "T" in s or re.match(r"^\d{4}-\d{2}-\d{2}", s):
        fmt = dock_cards.format_reset_display(s, now_utc=now_utc)
        return "" if fmt == "—" else fmt
    return s


def format_quota_tooltip(
    key: str,
    qw: QuotaWindows,
    *,
    now_utc: Optional[dt.datetime] = None,
    concentric: bool = False,
) -> str:
    """AI kota slotu için hover balonu: '5 saatlik %X · haftalık %Y kalan · yenilenme ...'."""
    name = QUOTA_LABELS.get(str(key), str(key))
    header_parts = [p for p in (name, qw.account, qw.group) if p]
    header = " · ".join(header_parts)
    s_txt = f"%{int(round(qw.five_hour))}" if qw.five_hour is not None else "—"
    w_txt = f"%{int(round(qw.weekly))}" if qw.weekly is not None else "—"
    w_lbl = qw.weekly_label or "haftalık"
    summary = f"5 saatlik {s_txt} · {w_lbl} {w_txt} kalan"

    r5 = _format_reset_brief(qw.five_hour_reset, now_utc=now_utc)
    rw = _format_reset_brief(qw.weekly_reset, now_utc=now_utc)
    if r5 and rw and r5 != rw:
        summary += f" · yenilenme 5s {r5} / {w_lbl} {rw}"
    elif r5 or rw:
        summary += f" · yenilenme {r5 or rw}"

    legend = (
        f"Dış halka: {w_lbl} kalan · İç halka: 5 saatlik kalan"
        if concentric
        else f"Üst yay: 5 saatlik kalan · Alt yay: {w_lbl} kalan"
    )
    return f"{header}\n{summary}\n{legend}"


def quota_value_lines(qw: QuotaWindows) -> Tuple[str, str]:
    """Two independent remaining percentages; zero is data, a missing window is not."""
    def value(pct: Optional[float]) -> str:
        return f"%{int(round(pct))}" if pct is not None else "—"
    week_label = "ay" if qw.weekly_label == "aylık" else "hf"
    return f"5s {value(qw.five_hour)}", f"{week_label} {value(qw.weekly)}"


def extract_wifi_state(store: Any) -> Dict[str, Any]:
    """``store.get('wifi')`` veya ``store.get('batnet')['wifi']`` özetini okur."""
    raw: Optional[Dict[str, Any]] = None
    if store is not None and hasattr(store, "get"):
        w = store.get("wifi")
        if isinstance(w, dict):
            raw = w
        else:
            bn = store.get("batnet")
            if isinstance(bn, dict) and isinstance(bn.get("wifi"), dict):
                raw = bn.get("wifi")
    if not isinstance(raw, dict):
        return {
            "available": True,
            "on": True,
            "connected": False,
            "ssid": None,
            "signal": None,
            "airplane_mode": False,
            "unknown": True,
        }
    return {
        "available": bool(raw.get("available", True)),
        "on": raw.get("on"),
        "connected": bool(raw.get("connected", False)),
        "ssid": raw.get("ssid"),
        "signal": raw.get("signal"),
        "airplane_mode": bool(raw.get("airplane_mode", False)),
        "unknown": False,
    }


def extract_volume_state(
    store: Any,
    fallback_level: Optional[float] = None,
    fallback_muted: Optional[bool] = None,
) -> Tuple[float, bool]:
    """``store.get('media')['vol']`` veya doğrudan verilen ses değerini okur."""
    level = 100.0 if fallback_level is None else float(fallback_level)
    muted = False if fallback_muted is None else bool(fallback_muted)
    if store is not None and hasattr(store, "get"):
        media_d = store.get("media")
        if isinstance(media_d, dict) and isinstance(media_d.get("vol"), dict):
            vd = media_d["vol"]
            lv = _safe_pct(vd.get("level"))
            if lv is not None:
                level = lv
            if "muted" in vd:
                muted = bool(vd.get("muted"))
        else:
            vd = store.get("vol")
            if isinstance(vd, dict):
                lv = _safe_pct(vd.get("level"))
                if lv is not None:
                    level = lv
                if "muted" in vd:
                    muted = bool(vd.get("muted"))
    return level, muted


def extract_brightness_level(store: Any) -> Optional[float]:
    """``store.get('bright')`` listesinden/sözlüğünden ilk geçerli parlaklık yüzdesi."""
    if store is None or not hasattr(store, "get"):
        return None
    raw = store.get("bright")
    monitors: List[Any] = []
    if isinstance(raw, list):
        monitors = raw
    elif isinstance(raw, dict):
        if isinstance(raw.get("data"), list):
            monitors = raw["data"]
        elif isinstance(raw.get("monitors"), list):
            monitors = raw["monitors"]
        elif "level" in raw:
            return _safe_pct(raw.get("level"))
    for m in monitors:
        if isinstance(m, dict) and m.get("ok", True) and m.get("level") is not None:
            lv = _safe_pct(m.get("level"))
            if lv is not None:
                return lv
    return None


def extract_battery_state(store: Any) -> Dict[str, Any]:
    """``store.get('bat')`` sözlüğünden pil durumunu okur."""
    raw = store.get("bat") if (store is not None and hasattr(store, "get")) else None
    if not isinstance(raw, dict):
        return {"present": True, "percent": None, "charging": False, "plugged": False}
    pct = _safe_pct(raw.get("percent"))
    return {
        "present": bool(raw.get("present", True)),
        "percent": int(round(pct)) if pct is not None else None,
        "charging": bool(raw.get("charging", False)),
        "plugged": bool(raw.get("plugged", False)),
    }


# ==============================================================================
# 3. VEKTÖR ÇİZİM YARDIMCILARI (V1 Güneşli Seramik — Token Tabanlı)
# ==============================================================================

def _rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    r = min(float(radius), rect.width() / 2.0, rect.height() / 2.0)
    path = QPainterPath()
    path.addRoundedRect(rect, max(0.0, r), max(0.0, r))
    return path


_LOGO_PIXMAP_CACHE: Dict[Tuple[str, float, float, str], QPixmap] = {}
_CROPPED_PNG_CACHE: Dict[str, QImage] = {}


def _painter_dpr(p: QPainter) -> float:
    try:
        dev = p.device()
        if dev is not None:
            dpr = float(dev.devicePixelRatioF())
            if dpr > 0.0:
                return dpr
    except Exception:
        pass
    return 1.0


def _load_cropped_png(path: Path) -> Optional[QImage]:
    key = str(path)
    cached = _CROPPED_PNG_CACHE.get(key)
    if cached is not None:
        return cached
    if not path.is_file():
        return None
    img = QImage(str(path))
    if img.isNull():
        return None
    img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    w, h = img.width(), img.height()
    min_x, min_y, max_x, max_y = w, h, -1, -1
    for y in range(h):
        for x in range(w):
            if img.pixelColor(x, y).alpha() > 12:
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
    if max_x >= min_x and max_y >= min_y:
        cropped = img.copy(min_x, min_y, max_x - min_x + 1, max_y - min_y + 1)
    else:
        cropped = img
    _CROPPED_PNG_CACHE[key] = cropped
    return cropped


def load_quota_logo_pixmap(
    key: str,
    target_size: float,
    dpr: float = 1.0,
    color: Optional[QColor] = None,
) -> Optional[QPixmap]:
    """AI servisi logosunu HiDPI netliğinde QPixmap olarak üretir ve önbellekler.

    SVG varlıklar (Claude, OpenAI/Codex, Grok) ``QSvgRenderer`` ile istenen tema renginde,
    ``antigravity-glyph.png`` ise şeffaf kenarları kırpılarak optik boyuta ölçeklenir.
    """
    asset_name = QUOTA_LOGO_ASSETS.get(str(key).lower())
    if not asset_name:
        return None
    eff_size = max(6.0, round(float(target_size), 2))
    eff_dpr = max(1.0, round(float(dpr), 2))
    fill_hex = color.name().upper() if isinstance(color, QColor) else "#1F2933"
    cache_key = (str(key).lower(), eff_size, eff_dpr, fill_hex if asset_name.endswith(".svg") else "NATIVE")
    cached = _LOGO_PIXMAP_CACHE.get(cache_key)
    if cached is not None:
        return cached

    asset_path = ASSETS_DIR / asset_name
    if not asset_path.is_file():
        return None

    px = max(1, int(round(eff_size * eff_dpr)))
    if asset_name.endswith(".svg"):
        try:
            raw_svg = asset_path.read_text(encoding="utf-8")
            if asset_name == "grok-symbol.svg":
                svg_txt = raw_svg.replace("1em", "24").replace("currentColor", fill_hex)
            else:
                svg_txt = re.sub(r'fill="[^"]*"', f'fill="{fill_hex}"', raw_svg)
                if f'fill="{fill_hex}"' not in svg_txt:
                    svg_txt = svg_txt.replace("<path ", f'<path fill="{fill_hex}" ')
            renderer = QSvgRenderer(QByteArray(svg_txt.encode("utf-8")))
            if not renderer.isValid():
                return None
            pm = QPixmap(px, px)
            pm.fill(Qt.GlobalColor.transparent)
            pm.setDevicePixelRatio(eff_dpr)
            lp = QPainter(pm)
            try:
                lp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                lp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                renderer.render(lp, QRectF(0.0, 0.0, eff_size, eff_size))
            finally:
                lp.end()
        except Exception:
            return None
    else:
        src = _load_cropped_png(asset_path)
        if src is None or src.isNull():
            return None
        scaled = src.scaled(
            px,
            px,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pm = QPixmap.fromImage(scaled)
        pm.setDevicePixelRatio(eff_dpr)

    if len(_LOGO_PIXMAP_CACHE) > 128:
        _LOGO_PIXMAP_CACHE.clear()
    _LOGO_PIXMAP_CACHE[cache_key] = pm
    return pm


def _draw_quota_ring(
    p: QPainter,
    center: QPointF,
    five_hour_pct: Optional[float],
    weekly_pct: Optional[float],
    accent_5h: QColor,
    accent_weekly: QColor,
    tokens: tst.TopStripTokens,
    *,
    key: Optional[str] = None,
) -> None:
    """Bölünmüş çift kota halkası (üst yay = 5 saatlik, alt yay = haftalık) + merkezde net marka logosu.

    ``dock_cards.split_ring_arc_angles`` ile aynı 168° üst/alt yay geometrisini kullanır;
    veri olmayan pencere boş iz (``ring_track``) olarak kalır.
    """
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    stroke = float(tokens.ring_stroke)
    dia = max(stroke + 4.0, float(tokens.ring_size) - stroke)
    arc_rect = QRectF(center.x() - dia / 2.0, center.y() - dia / 2.0, dia, dia)
    track_col = tokens.color("ring_track")

    p.setBrush(Qt.BrushStyle.NoBrush)
    # Petrol: full outer weekly ring, full inner five-hour ring.
    if tokens.concentric_rings:
        for inset, pct, col in ((0.0, weekly_pct, accent_weekly), (stroke + 2.0, five_hour_pct, accent_5h)):
            rr = arc_rect.adjusted(inset, inset, -inset, -inset)
            p.setPen(QPen(track_col, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(rr)
            if pct is not None and pct > 0:
                p.setPen(QPen(col, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(rr, 90 * 16, -max(1, round(pct * 3.6 * 16)))
    # Existing ceramic tones retain their split-ring geometry.
    for upper, pct, arc_col in (
        (True, five_hour_pct, accent_5h),
        (False, weekly_pct, accent_weekly),
    ):
        if tokens.concentric_rings:
            break
        start_ang, full_span = dock_cards.split_ring_arc_angles(100.0, upper)
        p.setPen(QPen(track_col, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(arc_rect, start_ang, full_span)
        if pct is not None and pct > 0.0:
            _, val_span = dock_cards.split_ring_arc_angles(pct, upper)
            if val_span == 0:
                val_span = -16
            p.setPen(QPen(arc_col, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc_rect, start_ang, val_span)

    if key:
        inner_clear = max(6.0, dia - stroke - (2.0 * (stroke + 2.0) + 2.0 if tokens.concentric_rings else 3.5))
        logo_sz = min(float(tokens.ring_logo_size), inner_clear)
        dpr = _painter_dpr(p)
        pm = load_quota_logo_pixmap(key, logo_sz, dpr=dpr, color=tokens.quota_logo_color(key))
        if pm is not None and not pm.isNull():
            lw = pm.width() / pm.devicePixelRatioF()
            lh = pm.height() / pm.devicePixelRatioF()
            p.drawPixmap(QPointF(center.x() - lw / 2.0, center.y() - lh / 2.0), pm)
    p.restore()


def bottom_bar_quota_tokens(bar_theme: Any = None, bar_height: float = 56.0) -> tst.TopStripTokens:
    """Alt bar yüksekliğine orantılı AI kota halkası token'larını döndürür.

    Aktif temanın palet/renk/eşmerkezli-halka kurallarını korur; alt bar (~48..68 px)
    yüksekliğine göre halka çapını (≈34-36 px) ve yüzde metni boyutunu orantılı büyütür.
    """
    import theme as _theme

    norm = _theme.normalize_bar_theme(bar_theme) if bar_theme else "seramik"
    if norm in ("dark", "aurora"):
        base = tst.SERAMIK_GECE.with_overrides(
            bg_surface=_theme.color("BG_BAR_FALLBACK", norm).name().upper(),
            slot_hover_bg=_theme.color("BG_SURFACE_HOVER_SOLID", norm).name().upper(),
            slot_active_bg=_theme.color("BG_SURFACE_PRESS_SOLID", norm).name().upper(),
            ring_track="#2E323C",
            quota_logo_ink="#E8ECF2",
            concentric_rings=True,
        )
    else:
        base = tst.tokens_for_bar_theme(norm)

    bh = float(bar_height)
    if bh <= 50.0:
        return base.with_overrides(
            ring_size=32.0,
            ring_stroke=2.2,
            ring_logo_size=15.0,
            font_size_percent=10.5,
            quota_gap=12.0,
            ring_text_gap=6.0,
            slot_pad_x=5.0,
            slot_pad_y=3.0,
            slot_radius=10.0,
        )
    if bh <= 58.0:
        return base.with_overrides(
            ring_size=35.0,
            ring_stroke=2.2,
            ring_logo_size=16.0,
            font_size_percent=11.5,
            quota_gap=14.0,
            ring_text_gap=7.0,
            slot_pad_x=6.0,
            slot_pad_y=4.0,
            slot_radius=10.0,
        )
    return base.with_overrides(
        ring_size=36.0,
        ring_stroke=2.4,
        ring_logo_size=17.0,
        font_size_percent=12.0,
        quota_gap=14.0,
        ring_text_gap=7.0,
        slot_pad_x=6.0,
        slot_pad_y=4.0,
        slot_radius=10.0,
    )


def measure_quota_item_width(tokens: tst.TopStripTokens, mode: str) -> float:
    """Tek bir AI kota slotunun genişliği ('compact' = halka+2 satır metin, 'rings' = yalnız halka)."""
    ring_w = float(tokens.ring_size)
    if mode == "rings":
        return math.ceil(ring_w + 2.0 * float(tokens.slot_pad_x))
    f_pct = tst.make_strip_font(tokens, float(tokens.font_size_percent), QFont.Weight.Bold, tabular=True)
    fm = QFontMetricsF(f_pct)
    pct_w = max(fm.horizontalAdvance("5s %100"), fm.horizontalAdvance("hf %100"))
    return math.ceil(ring_w + float(tokens.ring_text_gap) + pct_w + 2.0 * float(tokens.slot_pad_x))


def layout_quota_slots(
    left_x: float,
    right_limit: float,
    top_y: float,
    height: float,
    tokens: tst.TopStripTokens,
) -> Tuple[Dict[str, QRectF], str]:
    """4 AI kota halkasını [left_x, right_limit] aralığına çakışmadan yerleştirir.

    Önce 'compact' (halka + iki satır yüzde metni) denenir; dar ekranda sığmazsa
    'rings' (yalnız halkalar) moduna geçilir. Aşırı dar alanda orantılı daraltma ile
    uygulama ikonlarıyla çakışma matematiksel olarak engellenir.
    """
    avail = max(0.0, float(right_limit) - float(left_x))
    if avail < 16.0:
        return {}, "rings"

    slot_pad_x = float(tokens.slot_pad_x)
    hit_gap_quota = max(2.0, float(tokens.quota_gap) - 2.0 * slot_pad_x)

    chosen_mode = "compact"
    quota_widths: List[float] = []
    for candidate in ("compact", "rings"):
        ws = [measure_quota_item_width(tokens, candidate) for _ in QUOTA_ITEMS]
        total = sum(ws) + hit_gap_quota * (len(ws) - 1)
        chosen_mode = candidate
        quota_widths = ws
        if total <= avail:
            break

    total_q = sum(quota_widths) + hit_gap_quota * (len(quota_widths) - 1)
    if total_q > avail and total_q > 0.0:
        eff_gap = min(hit_gap_quota, max(1.0, avail * 0.02))
        budget = max(0.0, avail - eff_gap * (len(quota_widths) - 1))
        scale = budget / max(1.0, sum(quota_widths))
        quota_widths = [max(4.0, qw * scale) for qw in quota_widths]
        hit_gap_quota = eff_gap

    rects: Dict[str, QRectF] = {}
    cur_x = float(left_x)
    for (q_key, _lbl, _short), qw in zip(QUOTA_ITEMS, quota_widths):
        if cur_x + qw <= float(right_limit) + 0.5:
            rects[q_key] = QRectF(cur_x, float(top_y), qw, float(height))
        cur_x += qw + hit_gap_quota
    return rects, chosen_mode


def draw_quota_strip(
    p: QPainter,
    slot_rects: Dict[str, QRectF],
    store: Any,
    tokens: tst.TopStripTokens,
    *,
    mode: str = "compact",
    active_ag_account: Optional[str] = None,
    hovered_key: Optional[str] = None,
    pressed_key: Optional[str] = None,
    active_keys: Tuple[str, ...] = (),
    press_scale: float = 1.0,
) -> None:
    """Ortak AI kota şeridi çizicisi — mevcut ``_draw_quota_ring`` ve ``QuotaWindows`` mantığını kullanır."""
    if not slot_rects:
        return

    f_pct = tst.make_strip_font(tokens, float(tokens.font_size_percent), QFont.Weight.Bold, tabular=True)
    fm_pct = QFontMetricsF(f_pct)

    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    for q_key, _q_label, _q_short in QUOTA_ITEMS:
        r = slot_rects.get(q_key)
        if r is None or r.isEmpty():
            continue

        is_active = (q_key in active_keys) or (pressed_key == q_key)
        is_hover = (hovered_key == q_key)
        if is_active or is_hover:
            py = min(float(tokens.slot_pad_y), max(0.0, (r.height() - float(tokens.ring_size)) / 2.0 - 2.0))
            pill = r.adjusted(0.0, max(0.0, py), 0.0, -max(0.0, py))
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(tokens.color("slot_active_bg") if is_active else tokens.color("slot_hover_bg"))
            p.drawPath(_rounded_path(pill, float(tokens.slot_radius)))
            p.restore()

        p.save()
        if pressed_key == q_key and press_scale != 1.0:
            c = r.center()
            p.translate(c)
            p.scale(press_scale, press_scale)
            p.translate(-c)

        qw = extract_quota_windows(q_key, store, active_ag_account=active_ag_account)
        accent_5h = tokens.quota_accent(q_key)
        accent_wk = tokens.quota_weekly_accent(q_key)
        cy = r.center().y()

        eff_tokens = tokens
        if mode == "rings":
            max_dia = max(12.0, min(r.width() - 2.0, r.height() - 2.0))
            if max_dia < float(tokens.ring_size):
                scale = max_dia / max(1.0, float(tokens.ring_size))
                eff_tokens = tokens.with_overrides(
                    ring_size=max_dia,
                    ring_logo_size=max(8.0, float(tokens.ring_logo_size) * scale),
                )
            ring_cx = r.center().x()
        else:
            ring_cx = r.left() + float(tokens.slot_pad_x) + float(tokens.ring_size) / 2.0

        _draw_quota_ring(
            p,
            QPointF(ring_cx, cy),
            qw.five_hour,
            qw.weekly,
            accent_5h,
            accent_wk,
            eff_tokens,
            key=q_key,
        )

        if mode != "rings":
            tx = r.left() + float(tokens.slot_pad_x) + float(tokens.ring_size) + float(tokens.ring_text_gap)
            tw = max(0.0, r.right() - float(tokens.slot_pad_x) - tx)
            p.setFont(f_pct)
            line_h = min(fm_pct.height(), max(12.0, (r.height() - 4.0) / 2.0))
            for idx, (txt, col) in enumerate(zip(quota_value_lines(qw), (accent_5h, accent_wk))):
                p.setPen(col)
                p.drawText(
                    QRectF(tx, cy - line_h + idx * line_h, tw, line_h),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    txt,
                )
        p.restore()

    p.restore()


def format_quota_slot_tooltip(
    key: str,
    store: Any,
    tokens: tst.TopStripTokens,
    *,
    active_ag_account: Optional[str] = None,
) -> str:
    """AI kota slotu için kaynak/zaman/bayatlık bilgisi eklenmiş tam hover tooltip metni."""
    qw = extract_quota_windows(key, store, active_ag_account=active_ag_account)
    tip = format_quota_tooltip(key, qw, concentric=tokens.concentric_rings)
    data = store.get(key) if (store is not None and hasattr(store, "get")) else None
    if isinstance(data, dict):
        if data.get("source"):
            tip += f"\n{data['source']}"
        if data.get("observed_at"):
            try:
                stamp = dt.datetime.fromtimestamp(float(data["observed_at"])).strftime("%d.%m %H:%M")
                tip += f" · kayıt {stamp}"
            except (ValueError, TypeError, OSError, OverflowError):
                pass
        if data.get("stale"):
            tip += "\nEski veri · son bilinen kullanım"
        if data.get("last_error") or data.get("err"):
            tip += f"\n{data.get('last_error') or data.get('err')}"
    return tip


def resolve_wifi_icon_colors(wifi: Dict[str, Any], tokens: tst.TopStripTokens) -> Dict[str, Any]:
    """Wi-Fi simgesi için aktif/pasif yay, nokta ve uyarı çizgisi renklerini çözer."""
    airplane = bool(wifi.get("airplane_mode", False))
    available = bool(wifi.get("available", True))
    on_state = wifi.get("on")
    connected = bool(wifi.get("connected", False))
    unknown = bool(wifi.get("unknown", False))
    sig = wifi.get("signal")

    off_or_airplane = airplane or (not available) or (on_state is False)
    disconnected = off_or_airplane or ((not connected) and (not unknown))

    if off_or_airplane:
        active_bars = 0
        slashed = True
    elif unknown:
        active_bars = 3
        slashed = False
    elif not connected:
        active_bars = 0
        slashed = bool(tokens.neutral_system_icons)
    elif sig is None:
        active_bars = 3
        slashed = False
    else:
        s_val = int(sig)
        active_bars = 3 if s_val >= 67 else (2 if s_val >= 34 else (1 if s_val > 0 else 0))
        slashed = False

    if tokens.neutral_system_icons:
        neutral = tokens.system_icon_color()
        dim_inactive = QColor(neutral)
        dim_inactive.setAlpha(68)
        dim_off = QColor(neutral)
        dim_off.setAlpha(96)
        if disconnected:
            return {
                "active_bars": 0,
                "active_color": dim_off,
                "inactive_color": dim_off,
                "dot_color": dim_off,
                "slashed": True,
                "slash_color": tokens.color("status_crit"),
                "alert": True,
            }
        return {
            "active_bars": active_bars,
            "active_color": neutral,
            "inactive_color": dim_inactive,
            "dot_color": neutral if (active_bars > 0 or connected or unknown) else dim_inactive,
            "slashed": False,
            "slash_color": None,
            "alert": False,
        }

    ink = tokens.system_icon_color()
    muted = tokens.color("icon_muted")
    return {
        "active_bars": active_bars,
        "active_color": ink,
        "inactive_color": muted,
        "dot_color": ink if (active_bars > 0 or (connected and not slashed)) else muted,
        "slashed": slashed,
        "slash_color": tokens.color("status_crit") if airplane else ink,
        "alert": disconnected,
    }


def resolve_volume_icon_colors(level: float, muted: bool, tokens: tst.TopStripTokens) -> Dict[str, Any]:
    """Ses simgesi için normal / sessiz (soluk+çizgi) renklerini çözer."""
    is_muted = bool(muted) or float(level) <= 0.0
    if tokens.neutral_system_icons:
        neutral = tokens.system_icon_color()
        if is_muted:
            dim_body = QColor(neutral)
            dim_body.setAlpha(105)
            slash = QColor(neutral)
            slash.setAlpha(185)
            return {
                "muted": True,
                "body_color": dim_body,
                "wave_color": None,
                "slash_color": slash,
                "slash_style": "diagonal",
                "alert": True,
            }
        return {
            "muted": False,
            "body_color": neutral,
            "wave_color": neutral,
            "slash_color": None,
            "slash_style": "none",
            "alert": False,
        }

    ink = tokens.system_icon_color()
    if is_muted:
        return {
            "muted": True,
            "body_color": ink,
            "wave_color": None,
            "slash_color": tokens.color("status_crit"),
            "slash_style": "cross",
            "alert": True,
        }
    return {
        "muted": False,
        "body_color": ink,
        "wave_color": ink,
        "slash_color": None,
        "slash_style": "none",
        "alert": False,
    }


def resolve_battery_icon_colors(
    percent: Optional[int],
    charging: bool,
    tokens: tst.TopStripTokens,
) -> Dict[str, Any]:
    """Pil simgesi ve yüzdesi için nötr / düşük pil (<=%20 mercan) renklerini çözer."""
    if tokens.neutral_system_icons:
        neutral = tokens.system_icon_color()
        is_low = percent is not None and int(percent) <= 20
        if is_low:
            crit = tokens.color("status_crit")
            return {
                "frame_color": crit,
                "nub_color": crit,
                "fill_color": crit,
                "text_color": crit,
                "alert": True,
            }
        return {
            "frame_color": neutral,
            "nub_color": neutral,
            "fill_color": neutral,
            "text_color": neutral if percent is not None else tokens.color("text_secondary"),
            "alert": False,
        }

    ink = tokens.system_icon_color()
    if percent is None:
        fill_col = tokens.color("status_ok")
    elif charging:
        fill_col = tokens.color("status_ok")
    elif percent <= 15:
        fill_col = tokens.color("status_crit")
    elif percent <= 30:
        fill_col = tokens.color("status_warn")
    else:
        fill_col = tokens.color("status_ok")
    return {
        "frame_color": ink,
        "nub_color": ink,
        "fill_color": fill_col,
        "text_color": tokens.color("text_primary") if percent is not None else tokens.color("text_secondary"),
        "alert": bool(percent is not None and not charging and percent <= 15),
    }


def resolve_bell_icon_colors(unread_count: int, tokens: tst.TopStripTokens) -> Dict[str, Any]:
    """Bildirim zili gövde rengi ve okunmamış nokta (petrolde küçük nane nokta) rengini çözer."""
    has_unread = int(unread_count) > 0
    return {
        "body_color": tokens.system_icon_color(),
        "has_dot": has_unread,
        "dot_color": tokens.color("notif_dot_color") if has_unread else None,
    }



# --- Windows 11 "Segoe Fluent Icons" glifleri (patron: ikonlar daha iyi olsun, 26 Kas 2026) ---
_FLUENT_FAMILY: Optional[str] = None
_FLUENT_CHECKED = False


def _fluent_family() -> Optional[str]:
    """Segoe Fluent Icons (Win11) ya da Segoe MDL2 Assets yüklüyse aile adını döndürür."""
    global _FLUENT_FAMILY, _FLUENT_CHECKED
    if not _FLUENT_CHECKED:
        _FLUENT_CHECKED = True
        try:
            from PySide6.QtGui import QFontDatabase
            fams = set(QFontDatabase.families())
            for cand in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
                if cand in fams:
                    _FLUENT_FAMILY = cand
                    break
        except Exception:
            _FLUENT_FAMILY = None
    return _FLUENT_FAMILY


def _draw_fluent_glyph(p: QPainter, c: QPointF, code: int, px: float, color: QColor) -> bool:
    fam = _fluent_family()
    if not fam:
        return False
    f = QFont(fam)
    f.setPixelSize(max(8, int(round(px))))
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.setFont(f)
    p.setPen(color)
    box = QRectF(c.x() - px, c.y() - px, px * 2.0, px * 2.0)
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, chr(code))
    p.restore()
    return True

def _draw_wifi_icon(p: QPainter, c: QPointF, wifi: Dict[str, Any], tokens: tst.TopStripTokens) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    sz = float(tokens.icon_size)
    stroke = float(tokens.icon_stroke)
    spec = resolve_wifi_icon_colors(wifi, tokens)
    if _fluent_family():
        p.restore()
        bars = int(spec["active_bars"])
        if spec["slashed"]:
            _draw_fluent_glyph(p, c, 0xE871, sz, spec["slash_color"] or spec["inactive_color"])
        else:
            _draw_fluent_glyph(p, c, 0xE701, sz, spec["inactive_color"])  # iz (tüm çubuklar soluk)
            code = {1: 0xE873, 2: 0xE874, 3: 0xE701}.get(max(1, min(3, bars)), 0xE701)
            _draw_fluent_glyph(p, c, code, sz, spec["active_color"])
        return
    r = sz * 0.48
    base_y = c.y() + r * 0.50

    active_bars = int(spec["active_bars"])
    # 3 yay (içten dışa: 1, 2, 3)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for idx, frac in enumerate((0.38, 0.69, 1.0), start=1):
        col = spec["active_color"] if idx <= active_bars else spec["inactive_color"]
        p.setPen(QPen(col, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        rad = r * frac
        p.drawArc(QRectF(c.x() - rad, base_y - rad, rad * 2.0, rad * 2.0), 45 * 16, 90 * 16)

    # Alt nokta
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(spec["dot_color"])
    dot_r = max(1.15, stroke * 0.68)
    p.drawEllipse(QPointF(c.x(), base_y + 0.2), dot_r, dot_r)

    if spec["slashed"] and spec["slash_color"] is not None:
        p.setPen(QPen(spec["slash_color"], stroke * 0.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(c.x() - r * 0.80, c.y() - r * 0.72), QPointF(c.x() + r * 0.80, c.y() + r * 0.72))
    p.restore()


def _draw_volume_icon(p: QPainter, c: QPointF, level: float, muted: bool, tokens: tst.TopStripTokens) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    sz = float(tokens.icon_size)
    stroke = float(tokens.icon_stroke)
    spec = resolve_volume_icon_colors(level, muted, tokens)
    if _fluent_family():
        p.restore()
        if spec["muted"]:
            _draw_fluent_glyph(p, c, 0xE74F, sz, spec["slash_color"] or spec["body_color"])
        else:
            lv = float(level)
            code = 0xE992 if lv <= 0.5 else (0xE993 if lv < 34 else (0xE994 if lv < 67 else 0xE995))
            _draw_fluent_glyph(p, c, code, sz, spec["body_color"])
        return
    r = sz * 0.48
    cx, cy = c.x() - r * 0.16, c.y()

    body = QPainterPath()
    body.moveTo(cx - r * 0.62, cy - r * 0.28)
    body.lineTo(cx - r * 0.22, cy - r * 0.28)
    body.lineTo(cx + r * 0.20, cy - r * 0.66)
    body.lineTo(cx + r * 0.20, cy + r * 0.66)
    body.lineTo(cx - r * 0.22, cy + r * 0.28)
    body.lineTo(cx - r * 0.62, cy + r * 0.28)
    body.closeSubpath()

    p.setPen(QPen(spec["body_color"], stroke * 0.88, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(body)

    if spec["muted"]:
        if spec["slash_style"] == "diagonal":
            p.setPen(QPen(spec["slash_color"], stroke * 0.95, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(c.x() - r * 0.76, cy - r * 0.70), QPointF(c.x() + r * 0.76, cy + r * 0.70))
        else:
            p.setPen(QPen(spec["slash_color"], stroke * 0.90, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(cx + r * 0.44, cy - r * 0.28), QPointF(cx + r * 0.92, cy + r * 0.28))
            p.drawLine(QPointF(cx + r * 0.92, cy - r * 0.28), QPointF(cx + r * 0.44, cy + r * 0.28))
    else:
        p.setPen(QPen(spec["wave_color"], stroke * 0.88, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        waves = 2 if level >= 45.0 else 1
        for i in range(waves):
            wr = r * (0.44 + i * 0.34)
            p.drawArc(QRectF(cx + r * 0.14 - wr * 0.45, cy - wr, wr * 1.45, wr * 2.0), -44 * 16, 88 * 16)
    p.restore()


def _draw_brightness_icon(p: QPainter, c: QPointF, level: Optional[float], tokens: tst.TopStripTokens) -> None:
    """V1 Güneşli Seramik parlaklık ikonu: yarım dolgulu güneş diski + 8 keskin ışın."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    sz = float(tokens.icon_size)
    stroke = float(tokens.icon_stroke)
    ink = tokens.system_icon_color()
    if _fluent_family():
        p.restore()
        _draw_fluent_glyph(p, c, 0xE706, sz, ink)
        return
    r = sz * 0.48
    core_r = r * 0.44
    ray_in = core_r + 1.8
    ray_out = r * 0.98

    # Dış çember
    p.setPen(QPen(ink, stroke * 0.86, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(c, core_r, core_r)

    # Sol yarım kontrast dolgu (V1 üst şerit görselindeki yarım-ay/güneş karakteri)
    half_path = QPainterPath()
    core_rect = QRectF(c.x() - core_r, c.y() - core_r, core_r * 2.0, core_r * 2.0)
    half_path.moveTo(c.x(), c.y() - core_r)
    half_path.arcTo(core_rect, 90.0, 180.0)
    half_path.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ink)
    p.drawPath(half_path)

    # 8 ışın
    p.setPen(QPen(ink, stroke * 0.84, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for i in range(8):
        ang = i * (math.pi / 4.0)
        p.drawLine(
            QPointF(c.x() + math.cos(ang) * ray_in, c.y() + math.sin(ang) * ray_in),
            QPointF(c.x() + math.cos(ang) * ray_out, c.y() + math.sin(ang) * ray_out),
        )
    p.restore()


BATTERY_CHARGING_GREEN = "#3DDC84"  # şarjdayken pil ikonu rengi


def _draw_battery_icon(
    p: QPainter,
    rect: QRectF,
    percent: Optional[int],
    charging: bool,
    tokens: tst.TopStripTokens,
) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    spec = resolve_battery_icon_colors(percent, charging, tokens)
    if _fluent_family():
        p.restore()
        lvl = 10 if percent is None else max(0, min(10, int(round(float(percent) / 10.0))))
        bw = float(tokens.battery_icon_w)
        cc = QPointF(rect.x() + bw / 2.0, rect.y() + float(tokens.battery_icon_h) / 2.0)
        gpx = bw * 1.05
        if charging:
            # Dolu yeşil pil + ortasında zemin renginde şimşek (şimşek pilin İÇİNDE)
            _draw_fluent_glyph(p, cc, 0xEBAA, gpx, QColor(BATTERY_CHARGING_GREEN))
            bolt_c = QPointF(cc.x() - gpx * 0.045, cc.y())
            _draw_fluent_glyph(p, bolt_c, 0xE945, gpx * 0.42, tokens.color("bg_surface"))
            return
        code = 0xEBA0 + lvl
        col = spec["fill_color"] if spec.get("alert") else spec["frame_color"]
        _draw_fluent_glyph(p, cc, code, gpx, col)
        return
    stroke = max(1.2, float(tokens.icon_stroke) * 0.82)
    body = QRectF(rect.x(), rect.y(), float(tokens.battery_icon_w), float(tokens.battery_icon_h))

    # Dış çerçeve
    p.setPen(QPen(spec["frame_color"], stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(body, 2.5, 2.5)

    # Sağ kutup başlığı
    nub_w = float(tokens.battery_nub_w)
    nub_h = float(tokens.battery_nub_h)
    nub = QRectF(body.right() + 0.8, body.center().y() - nub_h / 2.0, nub_w, nub_h)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(spec["nub_color"])
    p.drawRoundedRect(nub, 1.0, 1.0)

    # İç dolgu
    if percent is not None:
        frac = max(0.0, min(1.0, float(percent) / 100.0))
        pad = 2.0
        inner_max_w = max(0.0, body.width() - pad * 2.0)
        fill_w = max(2.0, inner_max_w * frac) if frac > 0.0 else 0.0
        if fill_w > 0.0:
            p.setBrush(spec["fill_color"])
            p.drawRoundedRect(
                QRectF(body.left() + pad, body.top() + pad, fill_w, max(1.0, body.height() - pad * 2.0)),
                1.2,
                1.2,
            )
    p.restore()


def _draw_bell_icon(
    p: QPainter,
    c: QPointF,
    unread_count: int,
    tokens: tst.TopStripTokens,
) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    sz = float(tokens.icon_size)
    stroke = float(tokens.icon_stroke)
    spec = resolve_bell_icon_colors(unread_count, tokens)
    ink = spec["body_color"]
    r = sz * 0.48
    cx, cy = c.x(), c.y()
    if _fluent_family():
        _draw_fluent_glyph(p, c, 0xEA8F, sz, ink)
        if spec["has_dot"] and spec["dot_color"] is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(spec["dot_color"])
            dr = max(2.0, float(getattr(tokens, "notif_dot_size", 4.0)) / 2.0 + 0.5)
            p.drawEllipse(QPointF(cx + r * 0.62, cy - r * 0.62), dr, dr)
        p.restore()
        return

    p.setPen(QPen(ink, stroke * 0.90, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)

    top_y = cy - r * 0.72
    bot_y = cy + r * 0.44
    body_w = r * 0.56
    flare_w = r * 0.78
    path = QPainterPath()
    path.moveTo(cx - flare_w, bot_y)
    path.cubicTo(
        cx - body_w * 1.05, bot_y - r * 0.20,
        cx - body_w, cy - r * 0.10,
        cx - body_w, cy - r * 0.24,
    )
    path.cubicTo(
        cx - body_w, top_y,
        cx + body_w, top_y,
        cx + body_w, cy - r * 0.24,
    )
    path.cubicTo(
        cx + body_w, cy - r * 0.10,
        cx + body_w * 1.05, bot_y - r * 0.20,
        cx + flare_w, bot_y,
    )
    path.closeSubpath()
    p.drawPath(path)

    # Tepe çıkıntısı ve alt tokmak
    p.drawLine(QPointF(cx, top_y - r * 0.16), QPointF(cx, top_y))
    clapper = QRectF(cx - r * 0.24, bot_y - r * 0.12, r * 0.48, r * 0.44)
    p.drawArc(clapper, 200 * 16, 140 * 16)

    # Bildirim noktası (okunmamış bildirim varsa küçük vurgu dairesi; petrolde nane #66F0BC)
    if spec["has_dot"] and spec["dot_color"] is not None:
        dot_d = float(tokens.notif_dot_size)
        dot_r = dot_d / 2.0
        dot_c = QPointF(cx + r * 0.62, top_y + r * 0.12)
        p.setPen(QPen(tokens.color("bg_surface"), 1.2))
        p.setBrush(spec["dot_color"])
        p.drawEllipse(dot_c, dot_r, dot_r)
    p.restore()


# ==============================================================================
# 4. MEVCUT PANELLERE BAĞLANTI KÖPRÜSÜ (Üst şeritten aşağı doğru açılış)
# ==============================================================================

def _is_panel_open(panel: Any) -> bool:
    if panel is None:
        return False
    fn = getattr(panel, "is_open", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            pass
    try:
        return bool(panel.isVisible())
    except Exception:
        return False


def _panel_recently_closed(panel: Any, *args: Any) -> bool:
    fn = getattr(panel, "recently_closed", None)
    if not callable(fn):
        return False
    try:
        return bool(fn(*args))
    except TypeError:
        try:
            return bool(fn())
        except Exception:
            return False
    except Exception:
        return False


def _hide_panel(panel: Any, *, instant: bool = False) -> None:
    if panel is None:
        return
    if instant:
        fn = getattr(panel, "hide_instant", None) or getattr(panel, "hide_animated", None) or panel.hide
    else:
        fn = getattr(panel, "hide_animated", None) or panel.hide
    try:
        fn()
    except Exception:
        try:
            panel.hide()
        except Exception:
            pass


def route_slot_click(dock: Any, key: str, anchor_global: QRectF) -> bool:
    """Üst şerit slot tıklamasını ``dock`` üzerindeki mevcut panele yönlendirir.

    ``anchor_global`` ekranın üst kenarında olduğu için Parça 1'in
    ``panel_style.compute_anchor_placement(..., direction='auto')`` sözleşmesi
    sayesinde tüm paneller kendiliğinden **aşağı doğru** açılır.
    """
    if dock is None or not key:
        return False
    anchor = QRectF(anchor_global)
    store = getattr(dock, "store", None)
    submit_fetch = getattr(dock, "submit_fetch", None)

    def _fetch(k: str) -> None:
        if callable(submit_fetch) and not getattr(dock, "preview_mode", False):
            try:
                submit_fetch(k)
            except Exception:
                pass

    # --- Sağ küme: Wi-Fi, Pil, Ses, Parlaklık (birbirini kapatarak geçiş) ---
    if key in ("wifi", "bat", "vol", "bright"):
        panel_map = {
            "wifi": getattr(dock, "battery_panel", None),
            "bat": getattr(dock, "battery_panel", None),
            "vol": getattr(dock, "vol_popover", None),
            "bright": getattr(dock, "brightness_popover", None),
        }
        panel = panel_map.get(key)
        if panel is None or not hasattr(panel, "show_for"):
            return False
        if _is_panel_open(panel):
            if key in ("wifi", "bat") and hasattr(dock, "_sync_batnet_timer"):
                dock._sync_batnet_timer(False)
            _hide_panel(panel, instant=False)
            return True
        if _panel_recently_closed(panel):
            return True

        switch_from: Optional[int] = None
        for other_k in ("bright", "vol", "bat"):
            op = panel_map.get(other_k)
            if op is not None and op is not panel and _is_panel_open(op):
                try:
                    switch_from = int(op.x())
                except Exception:
                    switch_from = None
                if other_k == "bat" and hasattr(dock, "_sync_batnet_timer"):
                    dock._sync_batnet_timer(False)
                _hide_panel(op, instant=True)

        if key == "bright":
            _fetch("bright")
            monitors = dock._get_store_monitors() if hasattr(dock, "_get_store_monitors") else []
            args: tuple = (monitors,)
        elif key == "vol":
            vol_lvl = getattr(dock, "_vol_level", 100.0)
            vol_muted = getattr(dock, "_vol_muted", False)
            vol_dev = getattr(dock, "_vol_device", "")
            args = (vol_lvl, vol_muted, vol_dev)
        else:
            args = ()
            _fetch("bat")
            _fetch("batnet")
            _fetch("bright")
            if hasattr(dock, "_push_bat_panel_controls"):
                try:
                    dock._push_bat_panel_controls()
                except Exception:
                    pass

        if switch_from is not None:
            try:
                panel.show_for(anchor, *args, switch_from_x=switch_from)
            except TypeError:
                panel.show_for(anchor, *args)
        else:
            panel.show_for(anchor, *args)
        if key in ("wifi", "bat") and hasattr(dock, "_sync_batnet_timer"):
            dock._sync_batnet_timer(True, refresh=False)
        return True

    # --- Bildirim Zili ---
    if key == "notifications":
        panel = getattr(dock, "notif_panel", None)
        if panel is None or not hasattr(panel, "show_for"):
            return False
        if _is_panel_open(panel):
            _hide_panel(panel, instant=False)
            return True
        if _panel_recently_closed(panel):
            return True
        panel.show_for(anchor)
        return True

    # --- Orta Saat / Sağ Tarih -> Ay Takvimi ---
    if key in ("clock", "date"):
        cal = getattr(dock, "mini_calendar_panel", None)
        if cal is not None and hasattr(cal, "show_for"):
            if _is_panel_open(cal):
                _hide_panel(cal, instant=False)
                return True
            if _panel_recently_closed(cal):
                return True
            settings = getattr(dock, "settings", None) or {}
            bt = settings.get("bar_theme") if isinstance(settings, dict) else None
            try:
                cal.show_for(anchor, bar_theme=bt)
            except TypeError:
                cal.show_for(anchor)
            return True
        tp = getattr(dock, "today_panel", None)
        if tp is None or not hasattr(tp, "show_for"):
            return False
        if _is_panel_open(tp):
            _hide_panel(tp, instant=False)
            return True
        if _panel_recently_closed(tp):
            return True
        wx_data = dict(store.get("wx") or {}) if (store is not None and hasattr(store, "get")) else {}
        settings = getattr(dock, "settings", None) or {}
        city = settings.get("city", "Aksaray")
        tp.show_for(anchor, wx_data, city=city)
        return True

    # --- Sol AI Kota Halkaları ---
    if key in ("claude", "gpt"):
        pop = getattr(dock, "popover", None)
        if pop is None or not hasattr(pop, "show_for"):
            return False
        if hasattr(pop, "is_open") and pop.is_open(key):
            _hide_panel(pop, instant=False)
            return True
        if _panel_recently_closed(pop, key):
            return True
        data = dict(store.get(key) or {}) if (store is not None and hasattr(store, "get")) else {}
        pop.show_for(key, anchor, data)
        if key == "gpt":
            _fetch("gpt")
        return True

    if key == "ag":
        qp = getattr(dock, "quota_panel", None)
        if qp is None or not hasattr(qp, "show_for"):
            return False
        if _is_panel_open(qp):
            _hide_panel(qp, instant=False)
            return True
        if _panel_recently_closed(qp):
            return True
        ag_data = dict(store.get("ag") or {}) if (store is not None and hasattr(store, "get")) else {}
        settings = getattr(dock, "settings", None) or {}
        if hasattr(qp, "set_active_account"):
            qp.set_active_account(str(settings.get("ag_active_account", "personala")))
        try:
            qp.show_for(anchor, ag_data)
        except TypeError:
            qp.show_for(anchor)
        _fetch("ag")
        return True

    if key == "oc":
        ocp = getattr(dock, "opencode_panel", None)
        if ocp is None or not hasattr(ocp, "show_for"):
            return False
        if _is_panel_open(ocp):
            _hide_panel(ocp, instant=False)
            return True
        if _panel_recently_closed(ocp):
            return True
        oc_data = dict(store.get("oc") or {}) if (store is not None and hasattr(store, "get")) else {}
        ocp.show_for(anchor, oc_data)
        _fetch("oc")
        return True

    return False


def route_wheel_action(dock: Any, key: str, delta_y: int) -> bool:
    """Üst şerit ses/parlaklık tekerlek olayını ``dock`` üzerinde işler."""
    if dock is None or not delta_y:
        return False
    diff = 5.0 if delta_y > 0 else -5.0
    if key == "vol":
        cur = float(getattr(dock, "_vol_level", 50.0))
        new_val = max(0.0, min(100.0, cur + diff))
        dock._vol_level = new_val
        if new_val > 0.0 and getattr(dock, "_vol_muted", False):
            dock._vol_muted = False
        vp = getattr(dock, "vol_popover", None)
        if vp is not None and vp.isVisible() and hasattr(vp, "update_volume"):
            vp.update_volume(new_val, getattr(dock, "_vol_muted", False), getattr(dock, "_vol_device", ""))
        if hasattr(dock, "_push_bat_panel_controls"):
            dock._push_bat_panel_controls()
        if not getattr(dock, "preview_mode", False):
            coal = getattr(dock, "_vol_coalescer", None)
            if coal is not None and hasattr(coal, "request"):
                coal.request(new_val, force=False)
        return True
    if key == "bright":
        monitors = dock._get_store_monitors() if hasattr(dock, "_get_store_monitors") else []
        updated = False
        for m in monitors:
            if isinstance(m, dict) and m.get("ok", True) and m.get("level") is not None:
                new_lvl = int(round(max(0.0, min(100.0, float(m["level"]) + diff))))
                m["level"] = new_lvl
                updated = True
                if not getattr(dock, "preview_mode", False) and hasattr(dock, "_on_brightness_requested"):
                    dock._on_brightness_requested(str(m.get("id")), new_lvl)
        if updated:
            store = getattr(dock, "store", None)
            if store is not None and hasattr(store, "update"):
                store.update("bright", monitors)
            bp = getattr(dock, "brightness_popover", None)
            if bp is not None and _is_panel_open(bp) and hasattr(bp, "update_levels"):
                bp.update_levels(monitors)
            return True
    return False


# ==============================================================================
# 5. TOPSTRIP WIDGET
# ==============================================================================

class TopStrip(QWidget):
    """Şerit üst durum şeridi — 32 px opak V1 Güneşli Seramik, çift halka + logo, olay güdümlü çizim."""

    slot_clicked = Signal(str, QRectF)
    slot_context_menu = Signal(str, QRectF)
    wheel_action = Signal(str, int)

    def __init__(
        self,
        store: Any = None,
        notification_store: Any = None,
        *,
        notif_store: Any = None,
        settings: Optional[Dict[str, Any]] = None,
        bar_theme: Optional[str] = None,
        tokens: Optional[tst.TopStripTokens] = None,
        preview_mode: bool = False,
        now_fn: Optional[Callable[[], dt.datetime]] = None,
        appbar_controller: Optional[appbar.AppBarController] = None,
        active_ag_account: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        super().__init__(parent, flags)
        self.setWindowTitle(WINDOW_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)

        if tokens is not None:
            self._tokens: tst.TopStripTokens = tokens
        else:
            resolved_bt = bar_theme
            if resolved_bt is None and isinstance(settings, dict):
                resolved_bt = settings.get("bar_theme")
            self._tokens = tst.tokens_for_bar_theme(resolved_bt) if resolved_bt is not None else tst.default_tokens()
        if self._tokens.backdrop_mode == "solid":
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self.store = store
        self.notification_store = notification_store if notification_store is not None else notif_store
        self.preview_mode: bool = bool(preview_mode)
        self._now_fn: Callable[[], dt.datetime] = now_fn or dt.datetime.now
        if active_ag_account is None and isinstance(settings, dict) and settings.get("ag_active_account"):
            active_ag_account = str(settings.get("ag_active_account"))
        self._active_ag_account: Optional[str] = _normalize_account_key(active_ag_account) or "personala"

        self.appbar: appbar.AppBarController = (
            appbar_controller
            if appbar_controller is not None
            else appbar.AppBarController(appbar.ABE_TOP, name="top", release_at_exit=not preview_mode)
        )

        # Durum & etkileşim
        self._hovered_slot: Optional[str] = None
        self._pressed_slot: Optional[str] = None
        self._active_slot: Optional[str] = None
        self._bound_dock: Any = None
        self._vol_level_fallback: Optional[float] = None
        self._vol_muted_fallback: Optional[bool] = None

        # Geometri önbelleği (slot_key -> QRectF)
        self._slot_rects: Dict[str, QRectF] = {}
        self._clock_pill_rect: QRectF = QRectF()
        self._quota_mode: str = "compact"  # "compact" | "rings"
        self._show_battery_text: bool = True
        self._last_clock_text: str = format_top_strip_time(self._now_fn())
        self._last_date_text: str = format_top_strip_date(self._now_fn())
        self._last_slot_sigs: Dict[str, Any] = {}
        self._layout_dirty: bool = True
        self._last_layout_width: int = -1
        self._last_layout_height: int = -1

        # Teşhis sayaçları (testler boşta repaint olmadığını & dirty-rect'i doğrulayabilir)
        self.paint_count: int = 0
        self.last_dirty_rects: List[QRect] = []

        self.setFixedHeight(int(self._tokens.height_px))
        if self.width() <= 0:
            self.resize(1920, int(self._tokens.height_px))

        # Dakika değişim zamanlayıcısı: yalnız metin değiştiğinde saat slotunu boyar
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(10_000)
        self._clock_timer.timeout.connect(self._on_clock_tick)
        if not self.preview_mode:
            self._clock_timer.start()

        # Bildirim deposu sinyali
        if self.notification_store is not None and hasattr(self.notification_store, "changed"):
            try:
                self.notification_store.changed.connect(self._on_notifications_changed)
            except Exception:
                pass

        self._apply_win32_noactivate()
        self._recompute_layout()
        self._snapshot_all_sigs()

    # ------------------------------------------------------------------ Win32 odak koruması
    def _apply_win32_noactivate(self) -> None:
        if self.preview_mode or sys.platform != "win32":
            return
        if QGuiApplication.platformName() == "offscreen":
            return
        try:
            from logpath import is_running_under_test
            if is_running_under_test():
                return
        except Exception:
            pass
        try:
            import ctypes
            hwnd = int(self.winId())
            if not hwnd:
                return
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            u32 = ctypes.windll.user32
            style = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if not (style & WS_EX_NOACTIVATE):
                u32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE)
        except Exception:
            pass

    # ------------------------------------------------------------------ Token & yapılandırma
    @property
    def tokens(self) -> tst.TopStripTokens:
        return self._tokens

    def set_tokens(self, tokens: tst.TopStripTokens) -> None:
        if tokens == self._tokens:
            return
        self._tokens = tokens
        if tokens.backdrop_mode == "solid":
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedHeight(int(tokens.height_px))
        self._layout_dirty = True
        self._recompute_layout()
        self.update()

    def set_bar_theme(self, bar_theme: Any) -> None:
        """``bar_theme`` ayarına uygun token setini uygular."""
        self.set_tokens(tst.tokens_for_bar_theme(bar_theme))

    def apply_settings(self, cfg: Optional[Dict[str, Any]]) -> None:
        """Koordinatör ayar değişikliklerini (bar_theme, ag_active_account) üst şeride yansıtır."""
        if not isinstance(cfg, dict):
            return
        if "bar_theme" in cfg:
            self.set_bar_theme(cfg.get("bar_theme"))
        if "ag_active_account" in cfg:
            self.set_active_ag_account(cfg.get("ag_active_account"))

    def set_active_slot(self, key: Optional[str]) -> None:
        if key == self._active_slot:
            return
        old = self._active_slot
        self._active_slot = key
        self._update_slots(old, key)

    def set_active_ag_account(self, account: Optional[str]) -> None:
        norm = _normalize_account_key(account) or None
        if norm != self._active_ag_account:
            self._active_ag_account = norm
            self.notify_data("ag")

    def set_volume_fallback(self, level: float, muted: bool) -> None:
        self._vol_level_fallback = float(level)
        self._vol_muted_fallback = bool(muted)
        self.notify_data("vol")

    # ------------------------------------------------------------------ Dock bağlantısı
    def bind_dock(self, dock: Any) -> None:
        """``SeritDock`` örneğine tıklama/tekerlek yönlendirmesi bağlar."""
        if self._bound_dock is dock:
            return
        self.unbind_dock()
        self._bound_dock = dock
        if dock is not None:
            if self.store is None and hasattr(dock, "store"):
                self.store = dock.store
            if self.notification_store is None and hasattr(dock, "notif_store"):
                self.notification_store = dock.notif_store
                if self.notification_store is not None and hasattr(self.notification_store, "changed"):
                    try:
                        self.notification_store.changed.connect(self._on_notifications_changed)
                    except Exception:
                        pass
            self.slot_clicked.connect(self._on_bound_slot_clicked)
            self.wheel_action.connect(self._on_bound_wheel_action)
            self._layout_dirty = True
            self._recompute_layout()
            self._snapshot_all_sigs()

    def unbind_dock(self) -> None:
        if self._bound_dock is not None:
            try:
                self.slot_clicked.disconnect(self._on_bound_slot_clicked)
            except Exception:
                pass
            try:
                self.wheel_action.disconnect(self._on_bound_wheel_action)
            except Exception:
                pass
            self._bound_dock = None

    def _on_bound_slot_clicked(self, key: str, global_rect: QRectF) -> None:
        if self._bound_dock is not None:
            route_slot_click(self._bound_dock, key, global_rect)

    def _on_bound_wheel_action(self, key: str, delta_y: int) -> None:
        if self._bound_dock is not None:
            if route_wheel_action(self._bound_dock, key, delta_y):
                self.notify_data(key)

    # ------------------------------------------------------------------ AppBar & Ekran yerleşimi
    def register_appbar(self, screen: Any = None, *, force: bool = False) -> bool:
        """``ABE_TOP`` çalışma alanı rezervasyonunu kaydeder (preview_mode'da no-op)."""
        if self.preview_mode:
            return False
        scr = screen or self.screen() or QGuiApplication.primaryScreen()
        dpr = float(scr.devicePixelRatio()) if scr is not None else 1.0
        hwnd = int(self.winId())
        return self.appbar.register(hwnd, thickness_logical=float(self._tokens.height_px), dpr=dpr, force=force)

    def reregister_appbar(self, screen: Any = None) -> bool:
        if self.preview_mode:
            return False
        scr = screen or self.screen() or QGuiApplication.primaryScreen()
        dpr = float(scr.devicePixelRatio()) if scr is not None else 1.0
        hwnd = int(self.winId())
        return self.appbar.reregister(hwnd, thickness_logical=float(self._tokens.height_px), dpr=dpr)

    def unregister_appbar(self) -> bool:
        return self.appbar.unregister()

    def place_on_screen(self, screen: Any = None, *, use_appbar_rect: bool = True) -> QRect:
        """Şeridi hedef ekranın üst kenarına (tam genişlik, ``height_px``) konumlandırır."""
        scr = screen or self.screen() or QGuiApplication.primaryScreen()
        h = int(self._tokens.height_px)
        if scr is None:
            r = QRect(0, 0, max(1, self.width()), h)
            self.setGeometry(r)
            return r
        sg = scr.geometry()
        dpr = float(scr.devicePixelRatio()) if hasattr(scr, "devicePixelRatio") else 1.0
        x, y, w = sg.x(), sg.y(), sg.width()
        if use_appbar_rect and self.appbar.registered:
            lr = self.appbar.logical_rect(sg.x(), sg.y(), dpr=dpr)
            if lr is not None:
                l, t, r_x, _b = lr
                x, y, w = int(l), int(t), max(1, int(r_x - l))
        rect = QRect(x, y, w, h)
        self.setFixedHeight(h)
        self.setGeometry(rect)
        self._layout_dirty = True
        self._recompute_layout()
        return rect

    def cleanup(self) -> None:
        try:
            self._clock_timer.stop()
        except Exception:
            pass
        if self.notification_store is not None and hasattr(self.notification_store, "changed"):
            try:
                self.notification_store.changed.disconnect(self._on_notifications_changed)
            except Exception:
                pass
        self.unbind_dock()
        try:
            self.unregister_appbar()
        except Exception:
            pass

    # ------------------------------------------------------------------ Veri bildirimleri & Dirty-Rect
    def _slot_signature(self, slot_key: str) -> Any:
        if slot_key in ("claude", "gpt", "ag", "oc"):
            qw = extract_quota_windows(slot_key, self.store, active_ag_account=self._active_ag_account)
            return (
                None if qw.five_hour is None else int(round(qw.five_hour)),
                None if qw.weekly is None else int(round(qw.weekly)),
            )
        if slot_key == "clock":
            return format_top_strip_time(self._now_fn())
        if slot_key == "date":
            return format_top_strip_date(self._now_fn())
        if slot_key == "wifi":
            w = extract_wifi_state(self.store)
            return (w["available"], w["on"], w["connected"], w["signal"], w["airplane_mode"], w["unknown"])
        if slot_key == "vol":
            lvl, muted = self._current_volume()
            return (int(round(lvl)), bool(muted))
        if slot_key == "bright":
            lv = extract_brightness_level(self.store)
            return None if lv is None else int(round(lv))
        if slot_key == "bat":
            b = extract_battery_state(self.store)
            return (b["present"], b["percent"], b["charging"], b["plugged"])
        if slot_key == "notifications":
            return self._unread_notifications()
        return None

    def _snapshot_all_sigs(self) -> None:
        for k in ("clock", "date", "wifi", "vol", "bright", "bat", "notifications"):
            self._last_slot_sigs[k] = self._slot_signature(k)

    def _current_volume(self) -> Tuple[float, bool]:
        fb_lvl = self._vol_level_fallback
        fb_muted = self._vol_muted_fallback
        if self._bound_dock is not None:
            if fb_lvl is None:
                fb_lvl = getattr(self._bound_dock, "_vol_level", None)
            if fb_muted is None:
                fb_muted = getattr(self._bound_dock, "_vol_muted", None)
        return extract_volume_state(self.store, fb_lvl, fb_muted)

    def _unread_notifications(self) -> int:
        ns = self.notification_store
        if ns is None:
            return 0
        fn = getattr(ns, "unread_count", None)
        if callable(fn):
            try:
                return max(0, int(fn()))
            except Exception:
                return 0
        return 0

    def _dirty_rect_for_slot(self, key: Optional[str]) -> Optional[QRect]:
        if not key:
            return None
        self._ensure_layout()
        r = self._slot_rects.get(key)
        if r is None or r.isEmpty():
            return None
        return r.toAlignedRect().adjusted(-2, -1, 2, 1)

    def _update_slots(self, *keys: Optional[str]) -> bool:
        rects = [dr for dr in (self._dirty_rect_for_slot(k) for k in keys) if dr is not None]
        if not rects:
            return False
        self.last_dirty_rects = list(rects)
        for dr in rects:
            self.update(dr)
        return True

    def notify_data(self, key: str) -> bool:
        """Store verisi güncellendiğinde yalnız etkilenen üst şerit slotunu (dirty-rect) yeniden boyar."""
        mapping = {
            "wifi": ("wifi",),
            "bat": ("bat",),
            "batnet": ("wifi", "bat"),
            "media": ("vol",),
            "vol": ("vol",),
            "bright": ("bright",),
            "clock": ("clock", "date"),
            "date": ("date",),
            "notifications": ("notifications",),
        }
        targets = mapping.get(str(key))
        if not targets:
            return False

        changed: List[str] = []
        needs_relayout = False
        for sk in targets:
            new_sig = self._slot_signature(sk)
            old_sig = self._last_slot_sigs.get(sk)
            if new_sig != old_sig:
                self._last_slot_sigs[sk] = new_sig
                changed.append(sk)
                if sk in ("bat", "clock", "date"):
                    needs_relayout = True

        if not changed:
            return False

        if needs_relayout:
            old_rects = dict(self._slot_rects)
            self._layout_dirty = True
            self._recompute_layout()
            # Geometri değiştiyse eski ve yeni dikdörtgenlerin birleşimini boya
            union_r = QRect()
            for sk in changed:
                for src in (old_rects.get(sk), self._slot_rects.get(sk)):
                    if src is not None and not src.isEmpty():
                        union_r = union_r.united(src.toAlignedRect().adjusted(-2, -1, 2, 1))
            # Sağ blok kaydıysa sağ bölgenin tamamını boya
            if "bat" in changed or "date" in changed:
                for rk in RIGHT_SLOTS_ORDER:
                    for src in (old_rects.get(rk), self._slot_rects.get(rk)):
                        if src is not None and not src.isEmpty():
                            union_r = union_r.united(src.toAlignedRect().adjusted(-2, -1, 2, 1))
            if not union_r.isEmpty():
                self.last_dirty_rects = [union_r]
                self.update(union_r)
            return True

        return self._update_slots(*changed)

    def _on_clock_tick(self) -> None:
        now = self._now_fn()
        cur_time = format_top_strip_time(now)
        cur_date = format_top_strip_date(now)
        time_changed = cur_time != self._last_clock_text
        date_changed = cur_date != self._last_date_text
        if not time_changed and not date_changed:
            return
        old_rects = dict(self._slot_rects)
        self._last_clock_text = cur_time
        self._last_date_text = cur_date
        self._last_slot_sigs["clock"] = cur_time
        self._last_slot_sigs["date"] = cur_date
        self._layout_dirty = True
        self._recompute_layout()

        dirty_rects: List[QRect] = []
        if time_changed:
            clk_dirty = QRect()
            for src in (old_rects.get("clock"), self._slot_rects.get("clock")):
                if src is not None and not src.isEmpty():
                    clk_dirty = clk_dirty.united(src.toAlignedRect().adjusted(-2, -1, 2, 1))
            if not clk_dirty.isEmpty():
                dirty_rects.append(clk_dirty)
        if date_changed:
            right_dirty = QRect()
            for rk in RIGHT_SLOTS_ORDER:
                for src in (old_rects.get(rk), self._slot_rects.get(rk)):
                    if src is not None and not src.isEmpty():
                        right_dirty = right_dirty.united(src.toAlignedRect().adjusted(-2, -1, 2, 1))
            if not right_dirty.isEmpty():
                dirty_rects.append(right_dirty)
        if dirty_rects:
            self.last_dirty_rects = list(dirty_rects)
            for dr in dirty_rects:
                self.update(dr)

    def _on_notifications_changed(self) -> None:
        self.notify_data("notifications")

    # ------------------------------------------------------------------ 3 Bölgeli Geometri Motoru
    def _measure_clock_width(self, text: str) -> float:
        t = self._tokens
        f = tst.make_strip_font(t, t.font_size_time, QFont.Weight.DemiBold, tabular=True)
        fm = QFontMetricsF(f)
        fb = _win11_font(float(t.font_size_time) * CLOCK_TIME_SCALE, QFont.Weight.DemiBold)
        w = QFontMetricsF(fb).horizontalAdvance(text)
        if getattr(self, "_last_date_text", ""):
            l1, l2 = format_clock_block_lines(self._now_fn() if hasattr(self, "_now_fn") else None)
            bw = max(QFontMetricsF(_win11_font(CLOCK_BLOCK_FONT + 1.0, QFont.Weight.DemiBold)).horizontalAdvance(l1),
                     QFontMetricsF(_win11_font(CLOCK_BLOCK_FONT + 0.5, QFont.Weight.Normal)).horizontalAdvance(l2))
            w += 2.0 * (CLOCK_DATE_GAP + bw)  # simetrik: saat tam ortada
        return math.ceil(w + 2.0 * float(t.clock_pill_pad_x))

    def _measure_date_slot_width(self, text: str) -> float:
        t = self._tokens
        f = tst.make_strip_font(t, t.font_size_date, QFont.Weight.Medium, tabular=True)
        fm = QFontMetricsF(f)
        return math.ceil(fm.horizontalAdvance(text) + 2.0 * float(t.slot_pad_x) + 4.0)

    def _measure_quota_item_width(self, key: str, label: str, short_label: str, mode: str) -> float:
        t = self._tokens
        ring_w = float(t.ring_size)
        if mode == "rings":
            return math.ceil(ring_w + 2.0 * float(t.slot_pad_x))
        f_pct = tst.make_strip_font(t, t.font_size_percent if t.concentric_rings else 10.0, QFont.Weight.Bold, tabular=True)
        pct_w = QFontMetricsF(f_pct).horizontalAdvance("5s %100")
        return math.ceil(ring_w + float(t.ring_text_gap) + pct_w + 2.0 * float(t.slot_pad_x))

    def _measure_battery_slot_width(self, show_text: bool) -> float:
        t = self._tokens
        icon_w = float(t.battery_icon_w) + 0.8 + float(t.battery_nub_w)
        if not show_text:
            return math.ceil(icon_w + 2.0 * float(t.slot_pad_x))
        bat = extract_battery_state(self.store)
        txt = f"{bat['percent']}%" if bat["percent"] is not None else "—"
        f = tst.make_strip_font(t, t.font_size_battery, QFont.Weight.DemiBold, tabular=True)
        tw = QFontMetricsF(f).horizontalAdvance(txt)
        return math.ceil(icon_w + float(t.battery_text_gap) + tw + 2.0 * float(t.slot_pad_x))

    def _recompute_layout(self, width_override: Optional[int] = None) -> None:
        t = self._tokens
        w = float(width_override if width_override is not None else max(1, self.width()))
        h = float(t.height_px)
        usable_h = max(1.0, h - float(t.border_width))
        pad_x = float(t.pad_x)
        sec_gap = float(t.section_gap)
        slot_pad_x = float(t.slot_pad_x)

        # 1. Orta Saat Kapsülü — yalnızca saat ("22:37"), tam yatay merkez (strip_w / 2)
        now = self._now_fn()
        clock_text = format_top_strip_time(now)
        date_text = format_top_strip_date(now)
        self._last_clock_text = clock_text
        self._last_date_text = date_text
        clock_w = min(self._measure_clock_width(clock_text), max(48.0, w - 2.0 * pad_x))
        pill_h = min(float(t.clock_pill_height), max(12.0, usable_h - 4.0))
        pill_y = (usable_h - pill_h) / 2.0
        clock_x = (w - clock_w) / 2.0
        self._clock_pill_rect = QRectF(clock_x, pill_y, clock_w, pill_h)
        clock_hit = QRectF(clock_x, 0.0, clock_w, usable_h)

        # 2. Sol Bölge — BOŞ (AI kota halkaları alt bara, Başlat düğmesinin sağına taşındı)
        self._quota_mode = "none"
        rects: Dict[str, QRectF] = {"clock": clock_hit}

        # 3. Sağ Bölge (Kısa Tarih, Wi-Fi, Ses, Parlaklık, Pil, Bildirim Zili) — sağ kenara yaslı
        right_start_limit = min(w - pad_x, clock_hit.right() + sec_gap)
        avail_right = max(0.0, (w - pad_x) - right_start_limit)

        bat_state = extract_battery_state(self.store)
        include_bat = bool(bat_state.get("present", True))
        right_keys = [k for k in RIGHT_SLOTS_ORDER if (k != "bat" or include_bat)]

        icon_slot_w = math.ceil(float(t.icon_size) + 2.0 * slot_pad_x)
        if t.preset == "petrol":
            icon_slot_w = max(28.0, icon_slot_w)
            hit_gap_right = max(2.0, float(t.slot_gap) - (icon_slot_w - float(t.icon_size)))
        else:
            hit_gap_right = max(2.0, float(t.slot_gap) - 2.0 * slot_pad_x)

        date_slot_w = self._measure_date_slot_width(date_text)

        def _slot_w(sk: str, with_bat_text: bool) -> float:
            if sk == "date":
                return date_slot_w
            if sk == "bat":
                return self._measure_battery_slot_width(with_bat_text)
            return icon_slot_w

        # Şarjdayken yalnız yeşil pil ikonu (yüzde yok) — patron, 26 Kas 2026
        bat_charging = bool(bat_state.get("charging", False) or bat_state.get("plugged", False))
        show_bat_text = not bat_charging
        right_widths = [_slot_w(k, show_bat_text) for k in right_keys]
        total_r = sum(right_widths) + hit_gap_right * max(0, len(right_widths) - 1)
        if total_r > avail_right and include_bat:
            show_bat_text = False
            right_widths = [_slot_w(k, False) for k in right_keys]
            total_r = sum(right_widths) + hit_gap_right * max(0, len(right_widths) - 1)

        if total_r > avail_right and total_r > 0.0 and len(right_widths) > 0:
            eff_gap = min(hit_gap_right, max(1.0, avail_right * 0.02))
            budget = max(0.0, avail_right - eff_gap * max(0, len(right_widths) - 1))
            scale = budget / max(1.0, sum(right_widths))
            right_widths = [max(4.0, rw * scale) for rw in right_widths]
            hit_gap_right = eff_gap
            total_r = sum(right_widths) + hit_gap_right * max(0, len(right_widths) - 1)

        self._show_battery_text = show_bat_text
        rx = max(right_start_limit, (w - pad_x) - total_r)
        for rk, rw in zip(right_keys, right_widths):
            rects[rk] = QRectF(rx, 0.0, rw, usable_h)
            rx += rw + hit_gap_right

        self._slot_rects = rects
        self._layout_dirty = False
        self._last_layout_width = int(round(w))
        self._last_layout_height = int(round(h))

    def _ensure_layout(self, width_override: Optional[int] = None) -> None:
        target_w = int(width_override) if width_override is not None else max(1, int(self.width()))
        target_h = int(self._tokens.height_px)
        if self._layout_dirty or self._last_layout_width != target_w or self._last_layout_height != target_h:
            self._recompute_layout(width_override=target_w)

    def slot_rects(self) -> Dict[str, QRectF]:
        """Tüm aktif slotların (yerel koordinatta) kopya dikdörtgen haritası."""
        self._ensure_layout()
        return {k: QRectF(v) for k, v in self._slot_rects.items()}

    def clock_pill_rect(self) -> QRectF:
        self._ensure_layout()
        return QRectF(self._clock_pill_rect)

    def slot_at(self, pos: QPointF) -> Optional[str]:
        """Verilen yerel noktadaki slot anahtarını döndürür (yoksa None)."""
        self._ensure_layout()
        for k, r in self._slot_rects.items():
            if r.contains(pos):
                return k
        return None

    def global_slot_rect(self, key: str) -> Optional[QRectF]:
        self._ensure_layout()
        r = self._slot_rects.get(key)
        if r is None:
            return None
        tl = self.mapToGlobal(QPoint(int(round(r.x())), int(round(r.y()))))
        return QRectF(float(tl.x()), float(tl.y()), r.width(), r.height())

    # ------------------------------------------------------------------ Boyama (Saf QPainter)
    def paint_strip(self, p: QPainter, width: int, height: int) -> None:
        """Şeridi verilen QPainter üzerine çizer (paintEvent ve render_to_image ortak yolu)."""
        self._ensure_layout(width_override=width)

        t = self._tokens
        w = float(width)
        h = float(height)
        usable_h = max(1.0, h - float(t.border_width))
        cy = usable_h / 2.0

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # 1. %100 opak sıcak krem zemin + 1 px alt kenar çizgisi
        p.fillRect(QRectF(0.0, 0.0, w, h), t.color("bg_surface"))
        if t.border_width > 0.0:
            p.setPen(QPen(t.color("bg_border_bottom"), float(t.border_width)))
            by = h - float(t.border_width) / 2.0
            p.drawLine(QPointF(0.0, by), QPointF(w, by))

        # 2. Sol Bölge — BOŞ (AI kota halkaları alt barda çizilir)
        ink_primary = t.color("text_primary")
        ink_secondary = t.color("text_secondary")

        # 3. Orta Bölge — Saat Kapsülü (yalnızca belirgin saat: "22:37")
        pill = self._clock_pill_rect
        if not pill.isEmpty():
            if self._active_slot == "clock" or self._pressed_slot == "clock":
                pill_bg = t.color("clock_pill_active_bg")
            elif self._hovered_slot == "clock":
                pill_bg = t.color("clock_pill_hover_bg")
            else:
                pill_bg = t.color("clock_pill_bg")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(pill_bg)
            p.drawPath(_rounded_path(pill, float(t.clock_pill_radius)))

            avail_c = max(0.0, pill.width() - 2.0 * float(t.clock_pill_pad_x) + 4.0)
            f_time = tst.make_strip_font(t, t.font_size_time, QFont.Weight.DemiBold, tabular=True)
            fm_time = QFontMetricsF(f_time)
            p.setFont(f_time)
            p.setPen(ink_primary)
            clock_draw = fm_time.elidedText(self._last_clock_text, Qt.TextElideMode.ElideRight, avail_c)
            date_txt = self._last_date_text or ""
            if date_txt:
                # Saat EKRANIN TAM ORTASINDA (Segoe UI Variable); sağında sola hizalı iki satır:
                # üstte "Perşembe", altta "26.11.2026"
                f_big = _win11_font(float(t.font_size_time) * CLOCK_TIME_SCALE, QFont.Weight.DemiBold)
                fm_big = QFontMetricsF(f_big)
                day_name, num_date = format_clock_block_lines(self._now_fn())
                f_l1 = _win11_font(CLOCK_BLOCK_FONT + 1.0, QFont.Weight.DemiBold)
                f_l1.setItalic(True)  # "Perşembe" italik (patron)
                f_l2 = _win11_font(CLOCK_BLOCK_FONT + 0.5, QFont.Weight.Normal)
                fm_l1, fm_l2 = QFontMetricsF(f_l1), QFontMetricsF(f_l2)
                tw = fm_big.horizontalAdvance(clock_draw)
                x0 = float(self.width()) / 2.0 - tw / 2.0
                p.setFont(f_big)
                p.setPen(ink_primary)
                p.drawText(QRectF(x0, pill.top(), tw + 2.0, pill.height()),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clock_draw)
                bx = x0 + tw + CLOCK_DATE_GAP
                h1, h2 = fm_l1.height(), fm_l2.height()
                by = pill.center().y() - (h1 + h2 - 1.0) / 2.0
                p.setFont(f_l1)
                p.setPen(ink_primary)
                p.drawText(QRectF(bx, by, fm_l1.horizontalAdvance(day_name) + 2.0, h1),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, day_name)
                p.setFont(f_l2)
                p.setPen(ink_secondary)
                p.drawText(QRectF(bx, by + h1 - 1.0, fm_l2.horizontalAdvance(num_date) + 2.0, h2),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, num_date)
            else:
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, clock_draw)

        # 4. Sağ Bölge — Kısa Tarih ("Per 26 Kas"), Wi-Fi, Ses, Parlaklık, Pil, Bildirim Zili
        if t.preset == "petrol":
            div_col = QColor(t.color("bg_border_bottom"))
            div_col.setAlpha(140)
            p.setPen(QPen(div_col, 1.0))
            div_half = min(6.5, usable_h * 0.16)
            present_right = [sk for sk in RIGHT_SLOTS_ORDER if sk in self._slot_rects]
            for prev_sk, sk in zip(present_right, present_right[1:]):
                pr = self._slot_rects[prev_sk]
                rr = self._slot_rects[sk]
                sx = (pr.right() + rr.left()) / 2.0
                p.drawLine(QPointF(sx, cy - div_half), QPointF(sx, cy + div_half))
        elif "date" in self._slot_rects and "wifi" in self._slot_rects:
            div_col = QColor(t.color("bg_border_bottom"))
            div_col.setAlpha(180)
            p.setPen(QPen(div_col, 1.0))
            div_half = min(6.0, usable_h * 0.20)
            sx = (self._slot_rects["date"].right() + self._slot_rects["wifi"].left()) / 2.0
            p.drawLine(QPointF(sx, cy - div_half), QPointF(sx, cy + div_half))

        r_date = self._slot_rects.get("date")
        if r_date is not None:
            self._paint_slot_bg(p, "date", r_date)
            f_date = tst.make_strip_font(t, t.font_size_date, QFont.Weight.Medium, tabular=True)
            fm_date = QFontMetricsF(f_date)
            p.setFont(f_date)
            p.setPen(ink_secondary)
            avail_d = max(0.0, r_date.width() - 4.0)
            date_draw = fm_date.elidedText(self._last_date_text, Qt.TextElideMode.ElideRight, avail_d)
            p.drawText(r_date, Qt.AlignmentFlag.AlignCenter, date_draw)

        r_wifi = self._slot_rects.get("wifi")
        if r_wifi is not None:
            self._paint_slot_bg(p, "wifi", r_wifi)
            _draw_wifi_icon(p, QPointF(r_wifi.center().x(), cy), extract_wifi_state(self.store), t)

        r_vol = self._slot_rects.get("vol")
        if r_vol is not None:
            self._paint_slot_bg(p, "vol", r_vol)
            lvl, muted = self._current_volume()
            _draw_volume_icon(p, QPointF(r_vol.center().x(), cy), lvl, muted, t)

        r_bright = self._slot_rects.get("bright")
        if r_bright is not None:
            self._paint_slot_bg(p, "bright", r_bright)
            _draw_brightness_icon(p, QPointF(r_bright.center().x(), cy), extract_brightness_level(self.store), t)

        r_bat = self._slot_rects.get("bat")
        if r_bat is not None:
            self._paint_slot_bg(p, "bat", r_bat)
            bat = extract_battery_state(self.store)
            bx = r_bat.left() + float(t.slot_pad_x)
            by = cy - float(t.battery_icon_h) / 2.0
            _draw_battery_icon(
                p,
                QRectF(bx, by, float(t.battery_icon_w), float(t.battery_icon_h)),
                bat["percent"],
                bool(bat["charging"] or bat.get("plugged", False)),
                t,
            )
            if self._show_battery_text:
                txt = f"{bat['percent']}%" if bat["percent"] is not None else "—"
                bat_spec = resolve_battery_icon_colors(bat["percent"], bool(bat["charging"]), t)
                f_bat = tst.make_strip_font(t, t.font_size_battery, QFont.Weight.DemiBold, tabular=True)
                fm_bat = QFontMetricsF(f_bat)
                tx_bat = bx + float(t.battery_icon_w) + 0.8 + float(t.battery_nub_w) + float(t.battery_text_gap)
                p.setFont(f_bat)
                p.setPen(bat_spec["text_color"])
                p.drawText(QPointF(tx_bat, cy + fm_bat.capHeight() / 2.0 - 0.5), txt)

        r_notif = self._slot_rects.get("notifications")
        if r_notif is not None:
            self._paint_slot_bg(p, "notifications", r_notif)
            _draw_bell_icon(p, QPointF(r_notif.center().x(), cy), self._unread_notifications(), t)

        p.restore()

    def _paint_slot_bg(self, p: QPainter, key: str, rect: QRectF) -> None:
        is_active = self._active_slot == key or self._pressed_slot == key
        is_hover = self._hovered_slot == key
        if not is_active and not is_hover:
            return
        t = self._tokens
        py = float(t.slot_pad_y)
        pill = rect.adjusted(0.0, py, 0.0, -py)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.color("slot_active_bg") if is_active else t.color("slot_hover_bg"))
        p.drawPath(_rounded_path(pill, float(t.slot_radius)))
        p.restore()

    def paintEvent(self, event) -> None:
        self.paint_count += 1
        p = QPainter(self)
        try:
            self.paint_strip(p, self.width(), self.height())
        finally:
            p.end()

    def render_to_image(self, dpr: float = 1.0, width: Optional[int] = None) -> QImage:
        """Üst şeridi offscreen QImage olarak üretir (testler ve görsel kanıt için)."""
        d = max(0.5, float(dpr))
        w = int(width) if width is not None else max(1, int(self.width()))
        h = int(self._tokens.height_px)
        img = QImage(
            max(1, int(round(w * d))),
            max(1, int(round(h * d))),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(d)
        img.fill(self._tokens.color("bg_surface"))
        p = QPainter(img)
        try:
            self.paint_strip(p, w, h)
        finally:
            p.end()
        return img

    def slot_tooltip(self, key: Optional[str]) -> str:
        """Verilen slot anahtarı için canlı hover balonu metnini üretir."""
        if not key:
            return ""
        if key in QUOTA_LABELS:
            return format_quota_slot_tooltip(
                key,
                self.store,
                self._tokens,
                active_ag_account=self._active_ag_account,
            )
        if key in ("clock", "date"):
            return format_top_strip_full_date(self._now_fn())
        if key == "wifi":
            w = extract_wifi_state(self.store)
            if w.get("airplane_mode"):
                return "Wi-Fi · Uçak modu"
            if w.get("connected"):
                ssid = w.get("ssid") or "Bağlı"
                sig = w.get("signal")
                return f"Wi-Fi · {ssid} (%{sig})" if sig is not None else f"Wi-Fi · {ssid}"
            return "Wi-Fi · Bağlı değil"
        if key == "vol":
            lvl, muted = self._current_volume()
            return "Ses · Sessiz" if muted else f"Ses · %{int(round(lvl))}"
        if key == "bright":
            lv = extract_brightness_level(self.store)
            return f"Parlaklık · %{int(round(lv))}" if lv is not None else "Parlaklık"
        if key == "bat":
            b = extract_battery_state(self.store)
            pct = b.get("percent")
            st_txt = " · Şarj oluyor" if b.get("charging") else ""
            return f"Pil · %{pct}{st_txt}" if pct is not None else "Pil · —"
        if key == "notifications":
            n = self._unread_notifications()
            return f"Bildirimler · {n} okunmamış" if n > 0 else "Bildirimler"
        return ""

    # ------------------------------------------------------------------ Qt Olayları
    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ToolTip:
            hit = self.slot_at(QPointF(ev.pos()))
            tip = self.slot_tooltip(hit)
            if tip:
                QToolTip.showText(ev.globalPos(), tip, self)
            else:
                QToolTip.hideText()
            ev.accept()
            return True
        return super().event(ev)

    def resizeEvent(self, event) -> None:
        self._layout_dirty = True
        self._recompute_layout()
        super().resizeEvent(event)

    def mouseMoveEvent(self, event) -> None:
        hit = self.slot_at(event.position())
        if hit != self._hovered_slot:
            old = self._hovered_slot
            self._hovered_slot = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)
            self.setToolTip(self.slot_tooltip(hit) if hit else "")
            self._update_slots(old, hit)
        event.accept()

    def leaveEvent(self, event) -> None:
        if self._hovered_slot is not None or self._pressed_slot is not None:
            old_h, old_p = self._hovered_slot, self._pressed_slot
            self._hovered_slot = None
            self._pressed_slot = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.setToolTip("")
            self._update_slots(old_h, old_p)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        hit = self.slot_at(pos)
        if hit is None:
            event.accept()
            return
        g_rect = self.global_slot_rect(hit)
        if g_rect is None:
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed_slot = hit
            self._update_slots(hit)
            self.slot_clicked.emit(hit, g_rect)
        elif event.button() == Qt.MouseButton.RightButton:
            self.slot_context_menu.emit(hit, g_rect)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed_slot is not None:
            old = self._pressed_slot
            self._pressed_slot = None
            self._update_slots(old)
        event.accept()

    def wheelEvent(self, event) -> None:
        hit = self.slot_at(event.position())
        delta_y = int(event.angleDelta().y())
        if hit in ("vol", "bright") and delta_y != 0:
            self.wheel_action.emit(hit, delta_y)
            event.accept()
            return
        super().wheelEvent(event)


__all__ = [
    "QUOTA_ITEMS",
    "QUOTA_LABELS",
    "QUOTA_LOGO_ASSETS",
    "QuotaWindows",
    "RIGHT_SLOTS_ORDER",
    "TR_MONTHS_FULL",
    "TR_MONTHS_SHORT",
    "TR_WEEKDAYS_FULL",
    "TR_WEEKDAYS_SHORT",
    "TopStrip",
    "WINDOW_TITLE",
    "bottom_bar_quota_tokens",
    "draw_quota_strip",
    "extract_ag_percent",
    "extract_ag_windows",
    "extract_battery_state",
    "extract_brightness_level",
    "extract_claude_percent",
    "extract_claude_windows",
    "extract_grok_percent",
    "extract_grok_windows",
    "extract_quota_percent",
    "extract_quota_windows",
    "extract_volume_state",
    "extract_wifi_state",
    "format_quota_slot_tooltip",
    "format_quota_tooltip",
    "format_top_strip_clock",
    "format_top_strip_date",
    "format_top_strip_full_date",
    "format_top_strip_time",
    "layout_quota_slots",
    "load_quota_logo_pixmap",
    "measure_quota_item_width",
    "resolve_battery_icon_colors",
    "resolve_bell_icon_colors",
    "resolve_volume_icon_colors",
    "resolve_wifi_icon_colors",
    "route_slot_click",
    "route_wheel_action",
]
