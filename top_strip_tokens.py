"""top_strip_tokens.py — Şerit üst durum şeridi için tüm görsel renk ve ölçü token'ları.

Varsayılan preset: V1 "Güneşli Seramik" (%100 opak sıcak krem yüzey + yumuşak kapsül
geometrisi + 4 belirgin AI kota halkası — akrilik/yarı saydamlık YOK).

Tüm piksel ölçüleri ve hex renk sabitleri burada toplanır; ``top_strip.py`` içinde
sihirli renk/piksel sabiti bulunmaz.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, Optional, Tuple

from PySide6.QtGui import QColor, QFont

import theme


@dataclass(frozen=True)
class TopStripTokens:
    """Üst durum şeridi tasarım token sözleşmesi (V1 Güneşli Seramik varsayılanları)."""

    # Preset kimliği & materyal (%100 opak mat yüzey — akrilik/blur yok)
    preset: str = "v1_gunesli_seramik"
    backdrop_mode: str = "solid"  # "solid" | "translucent" | "acrylic"

    # Şerit geometrisi ve boşluklar (1920x1080 V1 spesifikasyonu — çift halka + logo için 32 px)
    height_px: int = 32
    pad_x: float = 14.0
    section_gap: float = 16.0
    quota_gap: float = 14.0
    ring_text_gap: float = 6.0
    quota_line_gap: float = 2.0
    slot_gap: float = 12.0
    slot_pad_x: float = 5.0
    slot_pad_y: float = 2.0
    slot_radius: float = 8.0
    border_width: float = 1.0

    # Orta saat kapsülü ölçüleri
    clock_pill_radius: float = 999.0
    clock_pill_height: float = 22.0
    clock_pill_pad_x: float = 12.0

    # AI çift kota halkası & merkez logo ölçüleri (bölünmüş üst 5s / alt haftalık yay)
    ring_size: float = 24.0
    ring_stroke: float = 2.4
    ring_logo_size: float = 13.0
    concentric_rings: bool = False

    # Sağ sistem simgeleri & pil / bildirim rozeti ölçüleri
    icon_size: float = 16.0
    icon_stroke: float = 1.75
    notif_dot_size: float = 5.0
    battery_icon_w: float = 21.0
    battery_icon_h: float = 12.0
    battery_nub_w: float = 2.0
    battery_nub_h: float = 5.0
    battery_text_gap: float = 5.0

    # Yazı tipi & boyutları
    font_family: str = "Plus Jakarta Sans"
    font_fallbacks: Tuple[str, ...] = (
        "Plus Jakarta Sans",
        "Segoe UI Variable Display",
        "Segoe UI Variable Text",
        "Segoe UI",
        "sans-serif",
    )
    font_size_time: float = 13.0
    font_size_date: float = 11.5
    font_size_label: float = 11.0
    font_size_percent: float = 12.0
    font_size_battery: float = 12.0

    # Palet — Yüzeyler (%100 opak, sıcak krem)
    bg_surface: str = "#FFF8EE"
    bg_border_bottom: str = "#E8DCCB"
    clock_pill_bg: str = "#F4E9D8"
    clock_pill_hover_bg: str = "#ECE0CC"
    clock_pill_active_bg: str = "#E4D5BC"
    slot_hover_bg: str = "#F4E9D8"
    slot_active_bg: str = "#EADBC6"

    # Palet — Metin & Simge
    text_primary: str = "#1F2933"
    text_secondary: str = "#5C6773"
    icon_color: str = "#2B3642"
    icon_alpha: int = 255
    icon_muted: str = "#9AA5B1"
    quota_logo_ink: Optional[str] = None
    neutral_system_icons: bool = False

    # Palet — AI Kota Halkaları
    ring_track: str = "#EDE3D4"
    accent_claude: str = "#E86A33"
    accent_codex: str = "#1E9E6B"
    accent_ag: str = "#3B6EF5"
    accent_grok: str = "#8B4CE6"

    # Palet — Durum & Bildirim Vurgusu
    notif_dot_color: str = "#F26430"
    status_ok: str = "#1E9E6B"
    status_warn: str = "#E07A22"
    status_crit: str = "#D93829"

    def color(self, attr: str) -> QColor:
        """Token rengini opak QColor olarak döndürür."""
        val = getattr(self, attr)
        return QColor(val) if not isinstance(val, QColor) else QColor(val)

    def is_dark(self) -> bool:
        """Yüzey rengi koyu ton ise True döner (ör. seramik_gece)."""
        return self.color("bg_surface").lightness() < 128

    def quota_accent(self, key: str) -> QColor:
        """AI kota anahtarına ('claude'|'gpt'|'ag'|'oc') karşılık gelen 5 saatlik (üst) halka rengi."""
        mapping = {
            "claude": self.accent_claude,
            "gpt": self.accent_codex,
            "codex": self.accent_codex,
            "ag": self.accent_ag,
            "antigravity": self.accent_ag,
            "oc": self.accent_grok,
            "grok": self.accent_grok,
        }
        return QColor(mapping.get(str(key).lower(), self.accent_claude))

    def quota_weekly_accent(self, key: str) -> QColor:
        """Haftalık (alt) halka yayı için 5 saatlik renkten ayırt edilen uyumlu ikincil ton."""
        base = self.quota_accent(key)
        mix = self.color("text_primary") if self.is_dark() else self.color("icon_color")
        w = 0.56 if self.is_dark() else 0.62
        r = int(round(base.red() * w + mix.red() * (1.0 - w)))
        g = int(round(base.green() * w + mix.green() * (1.0 - w)))
        b = int(round(base.blue() * w + mix.blue() * (1.0 - w)))
        return QColor(max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)), 255)

    def system_icon_color(self) -> QColor:
        """Sağ sistem simgeleri için nötr mürekkep rengi (icon_alpha opaklığı dahil)."""
        c = self.color("icon_color")
        c.setAlpha(max(0, min(255, int(self.icon_alpha))))
        return c

    def quota_logo_color(self, key: str) -> QColor:
        """Halka içi marka logosu rengi (Claude marka mercanı, Codex/Grok tema mürekkebi)."""
        k = str(key).lower()
        if k == "claude":
            return self.quota_accent("claude")
        if k in ("ag", "antigravity"):
            return self.quota_accent("ag")
        if self.quota_logo_ink:
            return QColor(self.quota_logo_ink)
        return self.color("icon_color")

    def with_overrides(self, **kwargs: Any) -> "TopStripTokens":
        """Verilen alanları güncelleyerek yeni bir TopStripTokens kopyası döndürür."""
        return replace(self, **kwargs)


def _hex(token_name: str, bar_theme: str) -> str:
    return theme.color(token_name, bar_theme).name().upper()


def _tokens_from_palette(preset: str, bar_theme: str) -> TopStripTokens:
    """theme.PALETTES[bar_theme] üzerinden uyumlu TopStripTokens üretir."""
    return TopStripTokens(
        preset=preset,
        backdrop_mode="solid",
        bg_surface=_hex("BG_TOP_STRIP", bar_theme),
        bg_border_bottom=_hex("TOP_STRIP_BORDER_BOTTOM", bar_theme),
        clock_pill_bg=_hex("CLOCK_PILL_BG", bar_theme),
        clock_pill_hover_bg=_hex("CLOCK_PILL_HOVER_BG", bar_theme),
        clock_pill_active_bg=_hex("CLOCK_PILL_ACTIVE_BG", bar_theme),
        slot_hover_bg=_hex("SLOT_HOVER_BG", bar_theme),
        slot_active_bg=_hex("SLOT_ACTIVE_BG", bar_theme),
        text_primary=_hex("TEXT_PRIMARY", bar_theme),
        text_secondary=_hex("TEXT_SECONDARY", bar_theme),
        icon_color=_hex("SYSTEM_ICON", bar_theme),
        icon_muted=_hex("ICON_MUTED", bar_theme),
        ring_track=_hex("RING_TRACK", bar_theme),
        accent_claude=_hex("AI_CLAUDE", bar_theme),
        accent_codex=_hex("AI_CODEX", bar_theme),
        accent_ag=_hex("AI_ANTIGRAVITY", bar_theme),
        accent_grok=_hex("AI_GROK", bar_theme),
        notif_dot_color=_hex("NOTIF_DOT", bar_theme),
        status_ok=_hex("STATUS_OK", bar_theme),
        status_warn=_hex("STATUS_WARN", bar_theme),
        status_crit=_hex("STATUS_CRIT", bar_theme),
    )


V1_GUNESLI_SERAMIK = TopStripTokens()
SERAMIK_KUM = _tokens_from_palette("seramik_kum", "seramik_kum")
SERAMIK_KIL = _tokens_from_palette("seramik_kil", "seramik_kil")
SERAMIK_GECE = _tokens_from_palette("seramik_gece", "seramik_gece")
PETROL = _tokens_from_palette("petrol", "petrol").with_overrides(
    height_px=40, ring_size=30.0, ring_stroke=2.0, ring_logo_size=14.0,
    concentric_rings=True, font_size_time=17.0, font_size_date=12.0,
    font_size_percent=11.0, font_size_battery=11.5, clock_pill_height=28.0,
    icon_size=16.5, icon_stroke=1.55, icon_color="#E6ECEB", icon_alpha=217,
    quota_logo_ink="#66F0BC", neutral_system_icons=True,
    notif_dot_color="#66F0BC", notif_dot_size=4.5, slot_gap=14.0,
    battery_icon_w=20.0, battery_icon_h=11.0, battery_nub_w=1.8,
    battery_nub_h=4.5, battery_text_gap=4.5, pad_x=16.0,
)

PRESETS: Dict[str, TopStripTokens] = {
    "v1_gunesli_seramik": V1_GUNESLI_SERAMIK,
    "v1": V1_GUNESLI_SERAMIK,
    "gunesli_seramik": V1_GUNESLI_SERAMIK,
    "seramik": V1_GUNESLI_SERAMIK,
    "seramik_kum": SERAMIK_KUM,
    "seramik_kil": SERAMIK_KIL,
    "seramik_gece": SERAMIK_GECE,
    "petrol": PETROL,
    "default": V1_GUNESLI_SERAMIK,
}

_FONT_CACHE: Dict[Tuple[str, Tuple[str, ...], float, int, bool, Optional[float]], QFont] = {}


def default_tokens() -> TopStripTokens:
    """Varsayılan V1 Güneşli Seramik token setini döndürür."""
    return V1_GUNESLI_SERAMIK


def tokens_for_preset(name: str = "v1_gunesli_seramik", **overrides: Any) -> TopStripTokens:
    """Adına göre preset token'larını döndürür; isteğe bağlı alan override'ları uygular."""
    key = str(name or "default").strip().lower()
    base = PRESETS.get(key, V1_GUNESLI_SERAMIK)
    return base.with_overrides(**overrides) if overrides else base


def tokens_for_bar_theme(bar_theme: Any = None, **overrides: Any) -> TopStripTokens:
    """``bar_theme`` ayarına uygun üst şerit token setini döndürür."""
    norm = theme.normalize_bar_theme(bar_theme) if bar_theme else "seramik"
    base = PRESETS.get(norm, V1_GUNESLI_SERAMIK)
    return base.with_overrides(**overrides) if overrides else base


def make_strip_font(
    tokens: TopStripTokens,
    size_px: float,
    weight: QFont.Weight = QFont.Weight.Normal,
    *,
    tabular: bool = False,
    letter_spacing: Optional[float] = None,
) -> QFont:
    """Üst şerit için önbellekli QFont oluşturur (tabular-nums destekli)."""
    w_int = int(weight.value) if hasattr(weight, "value") else int(weight)
    cache_key = (
        tokens.font_family,
        tokens.font_fallbacks,
        round(float(size_px), 2),
        w_int,
        bool(tabular),
        round(float(letter_spacing), 2) if letter_spacing is not None else None,
    )
    cached = _FONT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    f = QFont(tokens.font_family)
    f.setFamilies(list(tokens.font_fallbacks))
    f.setPixelSize(max(1, int(round(float(size_px)))))
    f.setWeight(weight)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    if tabular:
        try:
            f.setFeature(QFont.Tag.fromString("tnum"), 1)
        except Exception:
            pass
    if letter_spacing is not None:
        try:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, float(letter_spacing))
        except Exception:
            pass
    _FONT_CACHE[cache_key] = f
    return f


__all__ = [
    "PRESETS",
    "SERAMIK_GECE",
    "SERAMIK_KIL",
    "SERAMIK_KUM",
    "TopStripTokens",
    "V1_GUNESLI_SERAMIK",
    "default_tokens",
    "make_strip_font",
    "tokens_for_bar_theme",
    "tokens_for_preset",
]
