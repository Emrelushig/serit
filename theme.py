"""theme.py - Design tokens, typography, and pure QPainter drawing primitives for Şerit dock.

Provides pixel-precise, hardware-accelerated drawing primitives adhering to the
approved glass dock specification (Variant A). Zero internal application state.
"""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
import math
import os
import random
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple

try:
    import winreg
except ImportError:
    winreg = None

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

# ==============================================================================
# 1. GEOMETRY, SPACING & RADIUS TOKENS (UI Spec v1 — 4/8 px Grid)
# ==============================================================================

# Base spacing scale (4 / 8 px grid)
SPACE_2: float = 2.0
SPACE_4: float = 4.0
SPACE_6: float = 6.0  # Micro intra-icon spacing only
SPACE_8: float = 8.0
SPACE_12: float = 12.0
SPACE_16: float = 16.0
SPACE_20: float = 20.0
SPACE_24: float = 24.0
SPACE_32: float = 32.0

# Bar size presets: key -> (dock_height, card_height, vertical_pad)
BAR_SIZE_PRESETS: Dict[str, Tuple[float, float, float]] = {
    "compact": (48.0, 40.0, 4.0),
    "normal": (56.0, 44.0, 6.0),
    "wide": (64.0, 52.0, 6.0),
}
# Seramik family bar size presets (Normal = 60 px, +/- 8 px symmetric steps)
SERAMIK_BAR_SIZE_PRESETS: Dict[str, Tuple[float, float, float]] = {
    "compact": (52.0, 44.0, 4.0),
    "normal": (60.0, 52.0, 4.0),
    "wide": (68.0, 58.0, 5.0),
}
BAR_SIZE_DEFAULT: str = "normal"

# Concentric corner radius scale (R_ic = R_dis - pad)
R_DOCK_PILL: float = 18.0   # R_CARD_BAR (12) + vertical pad (6)
R_PANEL: float = 16.0       # Popovers and Settings window
R_CARD_BAR: float = 12.0    # Bar cards, left island, media capsule
R_TILE_APP: float = 10.0    # 42x44 app tile hover container
R_ICON_CLIP: float = 7.0    # Full-bleed square app icon clip
R_CARD_PANEL: float = 8.0   # Elevated card inside popover
R_BUTTON: float = 8.0       # Standard button / toggle box
R_CONTROL: float = 6.0      # Small icon button, quick control hover
R_BADGE: float = 4.0        # Status badge / notification chip

# Dock bar geometry (Normal 56 px default)
DOCK_HEIGHT: float = 56.0
CARD_HEIGHT: float = 44.0
CARD_Y: float = 6.0
DOCK_RADIUS: float = R_DOCK_PILL
BAR_PAD_X: float = 12.0        # Band edge padding
BAR_PAD_X_PILL: float = 8.0    # Pill inner horizontal padding
BAR_BOTTOM_MARGIN: float = 8.0 # Pill floating gap from screen bottom
DOCK_PAD_X: float = BAR_PAD_X_PILL
GAP_MODULE: float = SPACE_6    # Gap between adjacent items / cards
GAP_GROUP: float = SPACE_16    # Gap between major wing groups
GAP_SEPARATOR: float = SPACE_6 # Gap flanking vertical separators
ITEM_GAP: float = SPACE_6      # Gap between app icons

# Panel & card layout tokens
PANEL_W: float = 360.0
PANEL_PAD: float = SPACE_16
CARD_PAD: float = SPACE_12
CARD_GAP: float = SPACE_8
SECTION_GAP: float = SPACE_12
HEADER_H: float = SPACE_32
FOOTER_H: float = SPACE_32
ANCHOR_GAP: float = SPACE_8

# App tiles & icons (42x44 cell, 28px icon, 6px gap -> 48px pitch)
TILE_WIDTH: float = 42.0
TILE_HEIGHT: float = 44.0
TILE_GAP: float = SPACE_6
ICON_SIZE: float = 28.0
ICON_PREFILTER_SIZE: float = 56.0

# Chips / modules
CHIP_HEIGHT: float = 40.0
CHIP_Y: float = 8.0  # (DOCK_HEIGHT - CHIP_HEIGHT) / 2
CHIP_PAD_X: float = SPACE_8
CHIP_PAD_Y: float = SPACE_6
CHIP_RADIUS: float = R_CARD_BAR

# Ring gauges
RING_SIZE: float = 34.0
RING_STROKE: float = 3.5
RING_RADIUS: float = 13.5  # (34 - 3.5) / 2 = Center of stroke
RING_TEXT_OFFSET_Y: float = -0.75  # Optical alignment offset for cap-height

# App indicators (bottom pill / dots)
INDICATOR_Y: float = 50.0
INDICATOR_ACTIVE_W: float = 14.0
INDICATOR_ACTIVE_H: float = 3.0
INDICATOR_ACTIVE_R: float = 1.5
INDICATOR_DOT_SIZE: float = 4.0

# Separator hairline
SEP_WIDTH: float = 1.0
SEP_HEIGHT: float = 22.0
SEP_Y: float = 17.0  # (56 - 22) / 2

# Hover, lift & press
HOVER_LIFT_Y: float = -2.5
HOVER_SCALE_MAX: float = 1.12
HOVER_SCALE_NEIGHBOR: float = 1.04
PRESS_SCALE: float = 0.95

# Popover flyout card
POP_WIDTH: float = PANEL_W
POP_RADIUS: float = R_PANEL
POP_GAP: float = ANCHOR_GAP
POP_BAR_HEIGHT: float = 5.0
POP_BAR_RADIUS: float = 2.5


def normalize_bar_size(value: Any) -> str:
    """Normalizes bar size preset key to 'compact' (48/52), 'normal' (56/60), or 'wide' (64/68)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        iv = int(round(float(value)))
        if iv <= 50:
            return "compact"
        if iv >= 62:
            return "wide"
        return "normal"
    if isinstance(value, str):
        key = value.strip().lower()
        if key in ("compact", "kompakt", "48", "48px", "small"):
            return "compact"
        if key in ("wide", "genis", "geniş", "64", "64px", "68", "68px", "large"):
            return "wide"
        if key in ("normal", "balanced", "dengeli", "56", "56px", "60", "60px", "medium"):
            return "normal"
    return BAR_SIZE_DEFAULT


def bar_size_metrics(
    bar_size: Any = BAR_SIZE_DEFAULT,
    bar_theme: Optional[str] = None,
) -> Tuple[float, float, float]:
    """Returns (dock_height, card_height, vertical_pad) for the given bar size preset."""
    key = normalize_bar_size(bar_size)
    if normalize_bar_theme(bar_theme) == "petrol":
        return {"compact": (48.0, 42.0, 3.0), "normal": (56.0, 48.0, 4.0),
                "wide": (64.0, 56.0, 4.0)}[key]
    if bar_theme is not None and is_seramik(bar_theme):
        if key == "normal":
            _, card_h, vpad = SERAMIK_BAR_SIZE_PRESETS["normal"]
            return (float(SERAMIK_METRICS["bottom_bar_height"]), card_h, vpad)
        return SERAMIK_BAR_SIZE_PRESETS[key]
    return BAR_SIZE_PRESETS[key]


def concentric_radius(outer_radius: float, padding: float, minimum: float = 0.0) -> float:
    """Computes concentric inner corner radius: R_ic = max(minimum, R_dis - pad)."""
    return max(float(minimum), float(outer_radius) - float(padding))


# ==============================================================================
# 2. COLOR & MATERIAL TOKENS (Single Source of Truth: Obsidian Dark & Graphite)
# ==============================================================================

PALETTES: Dict[str, Dict[str, QColor]] = {
    "dark": {
        "BG_BAR_TINT": QColor(0x12, 0x14, 0x1A, 0xE6),
        "BG_BAR_TINT_DWM": QColor(0x12, 0x14, 0x1A, 0xB8),
        "BG_BAR_FALLBACK": QColor("#12141A"),
        "BG_BAR_LIGHT_WALL": QColor(0x0C, 0x0E, 0x13, 0xEB),
        "BG_PANEL": QColor(0x16, 0x18, 0x1E, 0xE8),
        "BG_PANEL_OPAQUE": QColor("#16181E"),
        "BG_SURFACE_ELEVATED": QColor("#1F222A"),
        "BG_SURFACE_ELEVATED_GLASS": QColor(255, 255, 255, 0x10),
        "BG_SURFACE_HOVER": QColor(255, 255, 255, 0x14),
        "BG_SURFACE_HOVER_SOLID": QColor("#272B35"),
        "BG_SURFACE_PRESS": QColor(255, 255, 255, 0x1F),
        "BG_SURFACE_PRESS_SOLID": QColor("#2E3340"),
        "ISLAND_BG": QColor(255, 255, 255, 0x0A),
        "ISLAND_BORDER": QColor(255, 255, 255, 0x14),
        "BORDER_HAIRLINE": QColor(255, 255, 255, 0x1A),
        "BORDER_CARD": QColor(255, 255, 255, 0x14),
        "SPECULAR_TOP": QColor(255, 255, 255, 0x29),
        "DIVIDER": QColor(255, 255, 255, 0x24),
        "TEXT_PRIMARY": QColor("#F5F7FA"),
        "TEXT_SECONDARY": QColor(0xE6, 0xEA, 0xF2, 0xBA),
        "TEXT_MUTED": QColor(0x9C, 0xA3, 0xB4, 0x8C),
        "ACCENT_PRIMARY": QColor("#6EA8FE"),
        "ACCENT_SECONDARY": QColor("#A9C8FF"),
        "BRAND_CLAUDE": QColor("#D97757"),
        "STATUS_OK": QColor("#30D158"),
        "STATUS_WARN": QColor("#FF9F0A"),
        "STATUS_DANGER": QColor("#FF453A"),
    },
    "aurora": {
        "BG_BAR_TINT": QColor(0x24, 0x27, 0x2F, 0xE6),
        "BG_BAR_TINT_DWM": QColor(0x24, 0x27, 0x2F, 0xB8),
        "BG_BAR_FALLBACK": QColor("#22252C"),
        "BG_BAR_LIGHT_WALL": QColor(0x18, 0x1A, 0x20, 0xEB),
        "BG_PANEL": QColor(0x1E, 0x20, 0x26, 0xEB),
        "BG_PANEL_OPAQUE": QColor("#1E2026"),
        "BG_SURFACE_ELEVATED": QColor("#272A32"),
        "BG_SURFACE_ELEVATED_GLASS": QColor(255, 255, 255, 0x14),
        "BG_SURFACE_HOVER": QColor(255, 255, 255, 0x1C),
        "BG_SURFACE_HOVER_SOLID": QColor("#30343E"),
        "BG_SURFACE_PRESS": QColor(255, 255, 255, 0x26),
        "BG_SURFACE_PRESS_SOLID": QColor("#383D48"),
        "ISLAND_BG": QColor(255, 255, 255, 0x0D),
        "ISLAND_BORDER": QColor(255, 255, 255, 0x1C),
        "BORDER_HAIRLINE": QColor(255, 255, 255, 0x24),
        "BORDER_CARD": QColor(255, 255, 255, 0x1C),
        "SPECULAR_TOP": QColor(255, 255, 255, 0x38),
        "DIVIDER": QColor(255, 255, 255, 0x2E),
        "TEXT_PRIMARY": QColor("#FFFFFF"),
        "TEXT_SECONDARY": QColor(255, 255, 255, 0xCC),
        "TEXT_MUTED": QColor(0xB4, 0xBA, 0xC8, 0x99),
        "ACCENT_PRIMARY": QColor("#78B0FF"),
        "ACCENT_SECONDARY": QColor("#BDD6FF"),
        "BRAND_CLAUDE": QColor("#E88B6D"),
        "STATUS_OK": QColor("#34D75D"),
        "STATUS_WARN": QColor("#FFB340"),
        "STATUS_DANGER": QColor("#FF5A4F"),
    },
    # V1 "Güneşli Seramik" — %100 opak sıcak krem/fildişi yüzey + Akdeniz pastel vurgular.
    # Ortak kaynak: Parça 2'deki top_strip_tokens.py aynı hex değerlerini theme.color(..., "seramik")
    # veya theme.SERAMIK_METRICS üzerinden doğrudan okuyabilir.
    "seramik": {
        "BG_BAR_TINT": QColor("#FFF6E9"),
        "BG_BAR_TINT_DWM": QColor("#FFF6E9"),
        "BG_BAR_FALLBACK": QColor("#FFF6E9"),
        "BG_BAR_LIGHT_WALL": QColor("#FFF6E9"),
        "BG_TOP_STRIP": QColor("#FFF8EE"),
        "TOP_STRIP_BORDER_BOTTOM": QColor("#E8DCCB"),
        "BOTTOM_BAR_BORDER_TOP": QColor("#E6D8C3"),
        "CLOCK_PILL_BG": QColor("#F4E9D8"),
        "CLOCK_PILL_HOVER_BG": QColor("#ECE0CC"),
        "CLOCK_PILL_ACTIVE_BG": QColor("#E4D5BC"),
        "SLOT_HOVER_BG": QColor("#F4E9D8"),
        "SLOT_ACTIVE_BG": QColor("#EADBC6"),
        "BG_PANEL": QColor("#FFF8EE"),
        "BG_PANEL_OPAQUE": QColor("#FFF8EE"),
        "BG_SURFACE_ELEVATED": QColor("#F4E9D8"),
        "BG_SURFACE_ELEVATED_GLASS": QColor("#F4E9D8"),
        "BG_SURFACE_HOVER": QColor(0xE8, 0xDC, 0xCB, 0x8C),
        "BG_SURFACE_HOVER_SOLID": QColor("#F2E5D3"),
        "BG_SURFACE_PRESS": QColor(0xE0, 0x7A, 0x22, 0x33),
        "BG_SURFACE_PRESS_SOLID": QColor("#EADAC4"),
        "ISLAND_BG": QColor("#F4E9D8"),
        "ISLAND_BORDER": QColor("#E6D8C3"),
        "BORDER_HAIRLINE": QColor("#E6D8C3"),
        "BORDER_CARD": QColor("#E6D8C3"),
        "SPECULAR_TOP": QColor("#E6D8C3"),
        "DIVIDER": QColor("#E6D8C3"),
        "TEXT_PRIMARY": QColor("#1F2933"),
        "TEXT_SECONDARY": QColor("#5C6773"),
        "TEXT_MUTED": QColor("#5C6773"),
        "SYSTEM_ICON": QColor("#2B3642"),
        "ICON_MUTED": QColor("#9AA5B1"),
        "RING_TRACK": QColor("#EDE3D4"),
        "AI_CLAUDE": QColor("#E86A33"),
        "AI_CODEX": QColor("#1E9E6B"),
        "AI_ANTIGRAVITY": QColor("#3B6EF5"),
        "AI_GROK": QColor("#8B4CE6"),
        "ACCENT_PRIMARY": QColor("#E07A22"),
        "ACCENT_SECONDARY": QColor("#2A9D8F"),
        "BRAND_CLAUDE": QColor("#E86A33"),
        "SERIT_BTN_BG": QColor("#F26430"),
        "SERIT_BTN_HOVER": QColor("#E45624"),
        "SERIT_BTN_PRESS": QColor("#CF491A"),
        "SERIT_BTN_FG": QColor("#FFFFFF"),
        "APP_ACTIVE_BG": QColor("#FFE3B3"),
        "APP_ACTIVE_BAR": QColor("#E07A22"),
        "APP_OPEN_DOT": QColor("#2A9D8F"),
        "MEDIA_CAPSULE_BG": QColor("#DFF3EA"),
        "MEDIA_CAPSULE_HOVER": QColor("#D2ECDF"),
        "MEDIA_CAPSULE_BORDER": QColor("#C4E5D7"),
        "MEDIA_ART_FALLBACK": QColor("#BCE5D3"),
        "MEDIA_CONTROLS": QColor("#1D6F5C"),
        "NOTIF_DOT": QColor("#F26430"),
        "STATUS_OK": QColor("#1E9E6B"),
        "STATUS_WARN": QColor("#E07A22"),
        "STATUS_DANGER": QColor("#F26430"),
        "STATUS_CRIT": QColor("#D93829"),
    },
    # Seramik Kum — orta-açık sıcak kum/taş tonu (#E4D2BA), krem parlaklığı olmadan koyu yazı.
    "seramik_kum": {
        "BG_BAR_TINT": QColor("#E4D2BA"),
        "BG_BAR_TINT_DWM": QColor("#E4D2BA"),
        "BG_BAR_FALLBACK": QColor("#E4D2BA"),
        "BG_BAR_LIGHT_WALL": QColor("#E4D2BA"),
        "BG_TOP_STRIP": QColor("#E8D8C2"),
        "TOP_STRIP_BORDER_BOTTOM": QColor("#CBB79B"),
        "BOTTOM_BAR_BORDER_TOP": QColor("#C8B396"),
        "CLOCK_PILL_BG": QColor("#D7C3A8"),
        "CLOCK_PILL_HOVER_BG": QColor("#CEB89B"),
        "CLOCK_PILL_ACTIVE_BG": QColor("#C4AC8D"),
        "SLOT_HOVER_BG": QColor("#D9C6AC"),
        "SLOT_ACTIVE_BG": QColor("#CEB89B"),
        "BG_PANEL": QColor("#E8D8C2"),
        "BG_PANEL_OPAQUE": QColor("#E8D8C2"),
        "BG_SURFACE_ELEVATED": QColor("#D7C3A8"),
        "BG_SURFACE_ELEVATED_GLASS": QColor("#D7C3A8"),
        "BG_SURFACE_HOVER": QColor(0xB8, 0x9F, 0x7D, 0x8C),
        "BG_SURFACE_HOVER_SOLID": QColor("#D4BF9F"),
        "BG_SURFACE_PRESS": QColor(0xD9, 0x6B, 0x20, 0x38),
        "BG_SURFACE_PRESS_SOLID": QColor("#C7AE8D"),
        "ISLAND_BG": QColor("#D7C3A8"),
        "ISLAND_BORDER": QColor("#C8B396"),
        "BORDER_HAIRLINE": QColor("#C8B396"),
        "BORDER_CARD": QColor("#C8B396"),
        "SPECULAR_TOP": QColor("#C8B396"),
        "DIVIDER": QColor("#C8B396"),
        "TEXT_PRIMARY": QColor("#1C232B"),
        "TEXT_SECONDARY": QColor("#4D555E"),
        "TEXT_MUTED": QColor("#4D555E"),
        "SYSTEM_ICON": QColor("#232C36"),
        "ICON_MUTED": QColor("#7D7468"),
        "RING_TRACK": QColor("#CCB99F"),
        "AI_CLAUDE": QColor("#E05E28"),
        "AI_CODEX": QColor("#178D5E"),
        "AI_ANTIGRAVITY": QColor("#2F60E8"),
        "AI_GROK": QColor("#7E3FD9"),
        "ACCENT_PRIMARY": QColor("#D46B1C"),
        "ACCENT_SECONDARY": QColor("#1F8A7C"),
        "BRAND_CLAUDE": QColor("#E05E28"),
        "SERIT_BTN_BG": QColor("#EA5D2A"),
        "SERIT_BTN_HOVER": QColor("#DA4E1E"),
        "SERIT_BTN_PRESS": QColor("#C44316"),
        "SERIT_BTN_FG": QColor("#FFFFFF"),
        "APP_ACTIVE_BG": QColor("#F2CBA0"),
        "APP_ACTIVE_BAR": QColor("#D46B1C"),
        "APP_OPEN_DOT": QColor("#1F8A7C"),
        "MEDIA_CAPSULE_BG": QColor("#C4DFD3"),
        "MEDIA_CAPSULE_HOVER": QColor("#B7D6C8"),
        "MEDIA_CAPSULE_BORDER": QColor("#A5C9B9"),
        "MEDIA_ART_FALLBACK": QColor("#A4CEBC"),
        "MEDIA_CONTROLS": QColor("#155B4B"),
        "NOTIF_DOT": QColor("#EA5D2A"),
        "STATUS_OK": QColor("#178D5E"),
        "STATUS_WARN": QColor("#D46B1C"),
        "STATUS_DANGER": QColor("#EA5D2A"),
        "STATUS_CRIT": QColor("#D93829"),
    },
    # Seramik Kil — orta ton sıcak kil/karamel (#C7A07C), yüksek kontrastlı koyu yazı.
    "seramik_kil": {
        "BG_BAR_TINT": QColor("#C7A07C"),
        "BG_BAR_TINT_DWM": QColor("#C7A07C"),
        "BG_BAR_FALLBACK": QColor("#C7A07C"),
        "BG_BAR_LIGHT_WALL": QColor("#C7A07C"),
        "BG_TOP_STRIP": QColor("#CCA683"),
        "TOP_STRIP_BORDER_BOTTOM": QColor("#AE8764"),
        "BOTTOM_BAR_BORDER_TOP": QColor("#AA8360"),
        "CLOCK_PILL_BG": QColor("#BA926E"),
        "CLOCK_PILL_HOVER_BG": QColor("#B08762"),
        "CLOCK_PILL_ACTIVE_BG": QColor("#A47B56"),
        "SLOT_HOVER_BG": QColor("#BC9571"),
        "SLOT_ACTIVE_BG": QColor("#B08762"),
        "BG_PANEL": QColor("#CCA683"),
        "BG_PANEL_OPAQUE": QColor("#CCA683"),
        "BG_SURFACE_ELEVATED": QColor("#BA926E"),
        "BG_SURFACE_ELEVATED_GLASS": QColor("#BA926E"),
        "BG_SURFACE_HOVER": QColor(0x96, 0x6F, 0x4D, 0x8C),
        "BG_SURFACE_HOVER_SOLID": QColor("#B68E69"),
        "BG_SURFACE_PRESS": QColor(0xC9, 0x52, 0x1A, 0x40),
        "BG_SURFACE_PRESS_SOLID": QColor("#A87F5A"),
        "ISLAND_BG": QColor("#BA926E"),
        "ISLAND_BORDER": QColor("#AA8360"),
        "BORDER_HAIRLINE": QColor("#AA8360"),
        "BORDER_CARD": QColor("#AA8360"),
        "SPECULAR_TOP": QColor("#AA8360"),
        "DIVIDER": QColor("#AA8360"),
        "TEXT_PRIMARY": QColor("#171513"),
        "TEXT_SECONDARY": QColor("#3A3028"),
        "TEXT_MUTED": QColor("#3A3028"),
        "SYSTEM_ICON": QColor("#1E1A17"),
        "ICON_MUTED": QColor("#6E5B4B"),
        "RING_TRACK": QColor("#AE8866"),
        "AI_CLAUDE": QColor("#D94E18"),
        "AI_CODEX": QColor("#0E7A50"),
        "AI_ANTIGRAVITY": QColor("#2252D6"),
        "AI_GROK": QColor("#6D32C9"),
        "ACCENT_PRIMARY": QColor("#C85814"),
        "ACCENT_SECONDARY": QColor("#147466"),
        "BRAND_CLAUDE": QColor("#D94E18"),
        "SERIT_BTN_BG": QColor("#E45522"),
        "SERIT_BTN_HOVER": QColor("#D14718"),
        "SERIT_BTN_PRESS": QColor("#BC3D12"),
        "SERIT_BTN_FG": QColor("#FFFFFF"),
        "APP_ACTIVE_BG": QColor("#DFB88F"),
        "APP_ACTIVE_BAR": QColor("#C84B14"),
        "APP_OPEN_DOT": QColor("#126B5E"),
        "MEDIA_CAPSULE_BG": QColor("#9FC4B5"),
        "MEDIA_CAPSULE_HOVER": QColor("#92BAA9"),
        "MEDIA_CAPSULE_BORDER": QColor("#82AB9A"),
        "MEDIA_ART_FALLBACK": QColor("#85B2A0"),
        "MEDIA_CONTROLS": QColor("#104B3E"),
        "NOTIF_DOT": QColor("#E45522"),
        "STATUS_OK": QColor("#0E7A50"),
        "STATUS_WARN": QColor("#B84E0E"),
        "STATUS_DANGER": QColor("#E45522"),
        "STATUS_CRIT": QColor("#C4281C"),
    },
    # Seramik Gece — koyu sıcak kahve/terrakota zemin (#3B2E28), açık krem yazı + canlı vurgular.
    "seramik_gece": {
        "BG_BAR_TINT": QColor("#3B2E28"),
        "BG_BAR_TINT_DWM": QColor("#3B2E28"),
        "BG_BAR_FALLBACK": QColor("#3B2E28"),
        "BG_BAR_LIGHT_WALL": QColor("#3B2E28"),
        "BG_TOP_STRIP": QColor("#352923"),
        "TOP_STRIP_BORDER_BOTTOM": QColor("#524139"),
        "BOTTOM_BAR_BORDER_TOP": QColor("#54433B"),
        "CLOCK_PILL_BG": QColor("#4A3B33"),
        "CLOCK_PILL_HOVER_BG": QColor("#56453C"),
        "CLOCK_PILL_ACTIVE_BG": QColor("#624F45"),
        "SLOT_HOVER_BG": QColor("#4A3B33"),
        "SLOT_ACTIVE_BG": QColor("#5A483F"),
        "BG_PANEL": QColor("#352923"),
        "BG_PANEL_OPAQUE": QColor("#352923"),
        "BG_SURFACE_ELEVATED": QColor("#4A3B33"),
        "BG_SURFACE_ELEVATED_GLASS": QColor("#4A3B33"),
        "BG_SURFACE_HOVER": QColor(0xFF, 0xE8, 0xD6, 0x24),
        "BG_SURFACE_HOVER_SOLID": QColor("#4D3D35"),
        "BG_SURFACE_PRESS": QColor(0xF2, 0x64, 0x30, 0x42),
        "BG_SURFACE_PRESS_SOLID": QColor("#5A473E"),
        "ISLAND_BG": QColor("#4A3B33"),
        "ISLAND_BORDER": QColor("#54433B"),
        "BORDER_HAIRLINE": QColor("#54433B"),
        "BORDER_CARD": QColor("#54433B"),
        "SPECULAR_TOP": QColor("#54433B"),
        "DIVIDER": QColor("#54433B"),
        "TEXT_PRIMARY": QColor("#F7EDE2"),
        "TEXT_SECONDARY": QColor("#C9B7A6"),
        "TEXT_MUTED": QColor("#C9B7A6"),
        "SYSTEM_ICON": QColor("#EFE2D4"),
        "ICON_MUTED": QColor("#8D7A6E"),
        "RING_TRACK": QColor("#59473E"),
        "AI_CLAUDE": QColor("#FF7A45"),
        "AI_CODEX": QColor("#34D399"),
        "AI_ANTIGRAVITY": QColor("#6094FF"),
        "AI_GROK": QColor("#B37CFF"),
        "ACCENT_PRIMARY": QColor("#FF8A3D"),
        "ACCENT_SECONDARY": QColor("#45C7B3"),
        "BRAND_CLAUDE": QColor("#FF7A45"),
        "SERIT_BTN_BG": QColor("#F26430"),
        "SERIT_BTN_HOVER": QColor("#FF7442"),
        "SERIT_BTN_PRESS": QColor("#D95220"),
        "SERIT_BTN_FG": QColor("#FFFFFF"),
        "APP_ACTIVE_BG": QColor("#5B4334"),
        "APP_ACTIVE_BAR": QColor("#FF8A3D"),
        "APP_OPEN_DOT": QColor("#45C7B3"),
        "MEDIA_CAPSULE_BG": QColor("#264A40"),
        "MEDIA_CAPSULE_HOVER": QColor("#2E594D"),
        "MEDIA_CAPSULE_BORDER": QColor("#3A6F60"),
        "MEDIA_ART_FALLBACK": QColor("#356558"),
        "MEDIA_CONTROLS": QColor("#7CEAD0"),
        "NOTIF_DOT": QColor("#FF6B3D"),
        "STATUS_OK": QColor("#34D399"),
        "STATUS_WARN": QColor("#FFA43B"),
        "STATUS_DANGER": QColor("#FF6B3D"),
        "STATUS_CRIT": QColor("#FF5C4D"),
    },
}

# Petrol uses the same opaque, two-part layout with its own semantic palette.
PALETTES["petrol"] = {
    **PALETTES["seramik_gece"],
    **{key: QColor(value) for key, value in {
        "BG_BAR_TINT": "#102C32", "BG_BAR_TINT_DWM": "#102C32",
        "BG_BAR_FALLBACK": "#102C32", "BG_BAR_LIGHT_WALL": "#102C32",
        "BG_TOP_STRIP": "#102C32", "TOP_STRIP_BORDER_BOTTOM": "#315057",
        "CLOCK_PILL_BG": "#102C32",
        "CLOCK_PILL_HOVER_BG": "#20444A", "CLOCK_PILL_ACTIVE_BG": "#2C555A",
        "SLOT_HOVER_BG": "#20444A", "SLOT_ACTIVE_BG": "#2C555A",
        "BG_PANEL": "#102C32", "BG_PANEL_OPAQUE": "#102C32",
        "BG_SURFACE_ELEVATED": "#20444A", "BG_SURFACE_ELEVATED_GLASS": "#20444A",
        "BG_SURFACE_HOVER": "#20444A", "BG_SURFACE_HOVER_SOLID": "#20444A",
        "BG_SURFACE_PRESS": "#2C555A", "BG_SURFACE_PRESS_SOLID": "#2C555A",
        "ISLAND_BG": "#20444A", "ISLAND_BORDER": "#315057",
        "BORDER_HAIRLINE": "#315057", "BORDER_CARD": "#315057",
        "SPECULAR_TOP": "#66F0BC", "DIVIDER": "#43666C",
        "TEXT_PRIMARY": "#E8F4F1", "TEXT_SECONDARY": "#A7C1BB",
        "TEXT_MUTED": "#A7C1BB", "SYSTEM_ICON": "#66F0BC", "ICON_MUTED": "#72958D",
        "RING_TRACK": "#315057", "AI_CLAUDE": "#FF706A", "AI_CODEX": "#66F0BC",
        "AI_ANTIGRAVITY": "#8293FF", "AI_GROK": "#E8D686",
        "ACCENT_PRIMARY": "#66F0BC", "ACCENT_SECONDARY": "#8293FF",
        "BRAND_CLAUDE": "#FF706A", "SERIT_BTN_BG": "#102C32",
        "SERIT_BTN_HOVER": "#20444A", "SERIT_BTN_PRESS": "#2C555A",
        "SERIT_BTN_FG": "#E8F4F1", "APP_ACTIVE_BG": "#66F0BC",
        "APP_ACTIVE_BAR": "#66F0BC", "APP_OPEN_DOT": "#8293FF",
        "MEDIA_CAPSULE_BG": "#1B3F46", "MEDIA_CAPSULE_HOVER": "#244C53",
        "MEDIA_CAPSULE_BORDER": "#2D545B", "MEDIA_ART_FALLBACK": "#2A4F56",
        "MEDIA_CONTROLS": "#66F0BC", "NOTIF_DOT": "#FF706A",
        "STATUS_OK": "#66F0BC", "STATUS_WARN": "#E8D686",
        "STATUS_DANGER": "#FF706A", "STATUS_CRIT": "#FF706A",
    }.items()},
    # Alt bar üst kenarındaki 1 px soluk nane çizgi (≈%35 opaklık)
    "BOTTOM_BAR_BORDER_TOP": QColor(0x66, 0xF0, 0xBC, 89),
}

# V1 "Güneşli Seramik" ortak ölçü tokenları (SECILEN_TASLAK_V1.md — Parça 2 & Parça 3 paylaşır)
SERAMIK_METRICS: Dict[str, float] = {
    "top_strip_height": 32.0,
    "bottom_bar_height": 60.0,
    "pad_x": 14.0,
    "serit_btn_height": 42.0,
    "serit_btn_radius": 21.0,
    "serit_btn_pad_x": 16.0,
    "app_tile_size": 46.0,
    "app_icon_size": 32.0,
    "app_gap": 8.0,
    "app_active_radius": 14.0,
    "app_active_bar_w": 18.0,
    "app_active_bar_h": 3.5,
    "app_open_dot_size": 6.0,
    "media_capsule_height": 42.0,
    "media_capsule_radius": 21.0,
    "media_art_size": 32.0,
    "media_art_radius": 10.0,
    "media_ctrl_size": 17.0,
    "media_ctrl_gap": 8.0,
    "clock_pill_radius": 999.0,
    "ring_size": 24.0,
    "ring_stroke": 2.4,
    "ring_logo_size": 13.0,
    "ring_text_gap": 6.0,
    "ring_item_gap": 14.0,
    "top_icon_size": 16.0,
    "top_icon_stroke": 1.75,
    "top_item_gap": 12.0,
    "notif_dot_size": 5.0,
}

# Obsidian Dark default token exports
BG_BAR_TINT: QColor = QColor(PALETTES["dark"]["BG_BAR_TINT"])
BG_BAR_TINT_DWM: QColor = QColor(PALETTES["dark"]["BG_BAR_TINT_DWM"])
BG_BAR_FALLBACK: QColor = QColor(PALETTES["dark"]["BG_BAR_FALLBACK"])
BG_BAR_LIGHT_WALL: QColor = QColor(PALETTES["dark"]["BG_BAR_LIGHT_WALL"])
BG_PANEL: QColor = QColor(PALETTES["dark"]["BG_PANEL"])
BG_SURFACE_ELEVATED: QColor = QColor(PALETTES["dark"]["BG_SURFACE_ELEVATED"])
BG_SURFACE_HOVER: QColor = QColor(PALETTES["dark"]["BG_SURFACE_HOVER"])
BG_SURFACE_PRESS: QColor = QColor(PALETTES["dark"]["BG_SURFACE_PRESS"])
BORDER_HAIRLINE: QColor = QColor(PALETTES["dark"]["BORDER_HAIRLINE"])
BORDER_CARD: QColor = QColor(PALETTES["dark"]["BORDER_CARD"])
SPECULAR_TOP: QColor = QColor(PALETTES["dark"]["SPECULAR_TOP"])
DIVIDER: QColor = QColor(PALETTES["dark"]["DIVIDER"])
TEXT_PRIMARY: QColor = QColor(PALETTES["dark"]["TEXT_PRIMARY"])
TEXT_SECONDARY: QColor = QColor(PALETTES["dark"]["TEXT_SECONDARY"])
TEXT_MUTED: QColor = QColor(PALETTES["dark"]["TEXT_MUTED"])
ACCENT_PRIMARY: QColor = QColor(PALETTES["dark"]["ACCENT_PRIMARY"])
ACCENT_SECONDARY: QColor = QColor(PALETTES["dark"]["ACCENT_SECONDARY"])
BRAND_CLAUDE: QColor = QColor(PALETTES["dark"]["BRAND_CLAUDE"])
STATUS_OK: QColor = QColor(PALETTES["dark"]["STATUS_OK"])
STATUS_WARN: QColor = QColor(PALETTES["dark"]["STATUS_WARN"])
STATUS_DANGER: QColor = QColor(PALETTES["dark"]["STATUS_DANGER"])

# Legacy color aliases bound to the single palette
COLOR_CLAUDE_SESSION: QColor = QColor(BRAND_CLAUDE)
COLOR_CLAUDE_WEEK: QColor = QColor(ACCENT_SECONDARY)
COLOR_CPU: QColor = QColor(ACCENT_PRIMARY)
COLOR_RAM: QColor = QColor(ACCENT_SECONDARY)

COLOR_ALERT_WARN: QColor = QColor(STATUS_WARN)   # >= 75/80% (Amber)
COLOR_ALERT_CRIT: QColor = QColor(STATUS_DANGER) # >= 90/95% (Red)

COLOR_GLASS_TINT: QColor = QColor(BG_BAR_TINT)
COLOR_BAR_DARK_OPAQUE: QColor = QColor(BG_BAR_FALLBACK)
COLOR_BAR_DARK_TINT: QColor = QColor(BG_BAR_TINT_DWM)
COLOR_GLASS_OUTER_STROKE: QColor = QColor(BORDER_HAIRLINE)

BAR_BLUR_DEFAULT_ENABLED: bool = False
BAR_BLUR_DEFAULT_DENSITY: int = 70

# Specular rim gradient stops (top to bottom) - 16% top -> 2% bottom
COLOR_GLASS_INNER_RIM_0: QColor = QColor(SPECULAR_TOP)
COLOR_GLASS_INNER_RIM_25: QColor = QColor(255, 255, 255, int(255 * 0.08))
COLOR_GLASS_INNER_RIM_80: QColor = QColor(255, 255, 255, int(255 * 0.02))
COLOR_GLASS_INNER_RIM_100: QColor = QColor(255, 255, 255, int(255 * 0.05))

# Text colors
COLOR_TEXT_PRIMARY: QColor = QColor(TEXT_PRIMARY)
COLOR_TEXT_SECONDARY: QColor = QColor(TEXT_SECONDARY)
COLOR_TEXT_MUTED: QColor = QColor(TEXT_MUTED)

# Interactive fills
COLOR_CHIP_HOVER: QColor = QColor(BG_SURFACE_HOVER)
COLOR_CHIP_PRESS: QColor = QColor(BG_SURFACE_PRESS)

# Ring track & progress bar track
COLOR_RING_TRACK: QColor = QColor(255, 255, 255, int(255 * 0.18))
COLOR_PROGRESS_TRACK: QColor = QColor(255, 255, 255, int(255 * 0.18))

# Indicators
COLOR_INDICATOR_ACTIVE: QColor = QColor(ACCENT_PRIMARY)
COLOR_INDICATOR_INACTIVE: QColor = QColor(255, 255, 255, 0xCC)

# Popover badge
COLOR_BADGE_BG: QColor = QColor(BRAND_CLAUDE.red(), BRAND_CLAUDE.green(), BRAND_CLAUDE.blue(), int(255 * 0.22))
COLOR_BADGE_TEXT: QColor = QColor(BRAND_CLAUDE).lighter(125)

# Weather icon colors
COLOR_WX_SUN: QColor = QColor("#FBBF24")
COLOR_WX_CLOUD: QColor = QColor(230, 235, 245, 220)
COLOR_WX_RAIN: QColor = QColor("#60A5FA")
COLOR_WX_SNOW: QColor = QColor("#E0F2FE")
COLOR_WX_LIGHTNING: QColor = QColor("#FACC15")

# ==============================================================================
# 3. DURATION TOKENS (milliseconds)
# ==============================================================================

DUR_QUICK: float = 200.0
DUR_HOVER_ENTER: float = 150.0
DUR_HOVER_EXIT: float = 190.0
DUR_RING_SWEEP_FAST: float = 350.0
DUR_RING_SWEEP_SLOW: float = 550.0
DUR_POP_OPEN: float = 180.0
DUR_POP_CLOSE: float = 120.0
DUR_PILL_GLIDE: float = 260.0
DUR_APP_SLOT: float = 300.0
DUR_DOCK_RESIZE: float = 260.0
DUR_PRESS: float = 70.0
DUR_RELEASE: float = 180.0
DUR_STALE_FADE: float = 600.0

# ==============================================================================
# 4. TYPOGRAPHY TOKENS & FONT FACTORY (UI Spec v1 Sec 3.4, min 10 px)
# ==============================================================================

FONT_FAMILY: str = "Segoe UI Variable"
FONT_FALLBACKS: List[str] = ["Segoe UI Variable", "Segoe UI Variable Text", "Segoe UI Variable Display", "Segoe UI", "sans-serif"]

FONT_MIN_PX: float = 10.0

# Typography ramp: (size_px, line_height_px, weight)
TYPE_HERO: Tuple[float, float, QFont.Weight] = (32.0, 40.0, QFont.Weight.Bold)
TYPE_TITLE: Tuple[float, float, QFont.Weight] = (15.0, 20.0, QFont.Weight.DemiBold)
TYPE_CLOCK: Tuple[float, float, QFont.Weight] = (14.0, 16.0, QFont.Weight.DemiBold)
TYPE_BODY_STRONG: Tuple[float, float, QFont.Weight] = (13.0, 18.0, QFont.Weight.DemiBold)
TYPE_BODY: Tuple[float, float, QFont.Weight] = (12.5, 18.0, QFont.Weight.Medium)
TYPE_CAPTION: Tuple[float, float, QFont.Weight] = (11.0, 14.0, QFont.Weight.Medium)
TYPE_OVERLINE: Tuple[float, float, QFont.Weight] = (10.0, 12.0, QFont.Weight.DemiBold)
TYPE_BADGE: Tuple[float, float, QFont.Weight] = (10.0, 12.0, QFont.Weight.Bold)

FONT_SIZE_CLOCK: float = TYPE_CLOCK[0]
FONT_SIZE_VAL: float = TYPE_BODY_STRONG[0]
FONT_SIZE_LBL: float = TYPE_CAPTION[0]
FONT_SIZE_RING: float = 11.0
FONT_SIZE_RING_SMALL: float = FONT_MIN_PX
FONT_SIZE_POP_TITLE: float = TYPE_TITLE[0]
FONT_SIZE_POP_SUB: float = TYPE_CAPTION[0]
FONT_SIZE_BADGE: float = TYPE_BADGE[0]


_FONT_CACHE: Dict[Tuple[float, QFont.Weight, bool, Optional[float]], QFont] = {}


def make_font(
    size_px: float,
    weight: QFont.Weight = QFont.Weight.Normal,
    tabular: bool = False,
    letter_spacing: Optional[float] = None,
) -> QFont:
    """Creates a high-DPI Segoe UI Variable font instance with OpenType feature support.

    Selects the optimal optical size axis (Display for >=15px, Small for <=10.5px, Text for 11-14px)
    for razor-sharp rendering on modern Windows 11 high-DPI screens.
    Cached internally and returned as the SAME shared instance (v23 perf). Callers must not mutate it;
    copy with QFont(f) before calling setters.
    """
    key = (round(float(size_px), 2), weight, tabular, letter_spacing)
    cached = _FONT_CACHE.get(key)
    if cached is None:
        sz = float(size_px)
        if sz >= 15.0:
            primary = "Segoe UI Variable Display"
            fallbacks = ["Segoe UI Variable", "Segoe UI Variable Text", "Segoe UI", "sans-serif"]
        elif sz <= 10.5:
            primary = "Segoe UI Variable Small"
            fallbacks = ["Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", "sans-serif"]
        else:
            primary = "Segoe UI Variable Text"
            fallbacks = ["Segoe UI Variable", "Segoe UI", "sans-serif"]

        f = QFont(primary)
        f.setFamilies(fallbacks)
        f.setPixelSize(max(1, int(round(size_px))))
        f.setWeight(weight)
        f.setStyleStrategy(QFont.PreferAntialias)

        if tabular:
            try:
                f.setFeature(QFont.Tag.fromString("tnum"), 1)
            except Exception:
                pass

        if letter_spacing is not None:
            try:
                f.setLetterSpacing(QFont.AbsoluteSpacing, letter_spacing)
            except Exception:
                pass

        _FONT_CACHE[key] = f
        cached = f

    return cached


# ==============================================================================
# 5. NOISE GRAIN & ICON CACHE (Drawing Caches Only, No App State)
# ==============================================================================

class _BoundedLRU(OrderedDict):
    """OrderedDict with automatic LRU eviction on insert (keeps external dict aliases bounded)."""

    def __init__(self, maxsize: int) -> None:
        super().__init__()
        self._maxsize = max(1, int(maxsize))

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(key, value)
        self.move_to_end(key)
        while len(self) > self._maxsize:
            self.popitem(last=False)


_NOISE_BRUSH: Optional[QBrush] = None
_ICON_CACHE_MAX: int = 256
_ICON_CACHE: OrderedDict[Tuple[int, int, int], QPixmap] = _BoundedLRU(_ICON_CACHE_MAX)
_ROUNDED_PATH_CACHE: Dict[Tuple[float, float, float, float, float], QPainterPath] = {}
_ROUNDED_PATH_CACHE_MAX: int = 512


def get_noise_brush() -> QBrush:
    """Returns a cached 64x64 seamless monochrome noise tile with ~3% alpha."""
    global _NOISE_BRUSH
    if _NOISE_BRUSH is not None:
        return _NOISE_BRUSH

    rng = random.Random(42)  # Deterministic seed for identical grain tile
    buf = bytearray(64 * 64 * 4)
    for i in range(0, 64 * 64 * 4, 4):
        # Spec 4.1: ~2% average monochrome noise grain (2% of 255 ≈ 5 -> [0, 10])
        a = rng.randint(0, 10)
        buf[i] = a      # B
        buf[i + 1] = a  # G
        buf[i + 2] = a  # R
        buf[i + 3] = a  # A (Premultiplied ARGB32)

    img = QImage(bytes(buf), 64, 64, 64 * 4, QImage.Format.Format_ARGB32_Premultiplied)
    pm = QPixmap.fromImage(img)
    _NOISE_BRUSH = QBrush(pm)
    return _NOISE_BRUSH


def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    """Constructs a rounded rectangle QPainterPath."""
    r = max(0.0, min(radius, min(rect.width(), rect.height()) / 2.0))
    key = (round(rect.x(), 2), round(rect.y(), 2), round(rect.width(), 2), round(rect.height(), 2), round(r, 2))
    path = _ROUNDED_PATH_CACHE.get(key)
    if path is None:
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)
        if len(_ROUNDED_PATH_CACHE) >= _ROUNDED_PATH_CACHE_MAX:
            _ROUNDED_PATH_CACHE.clear()
        _ROUNDED_PATH_CACHE[key] = path
    return path


def get_ring_threshold_color(value: float, default_color: QColor) -> QColor:
    """Returns the warning/critical alert color if value reaches thresholds, else default."""
    if value >= 95.0:
        return COLOR_ALERT_CRIT
    if value >= 80.0:
        return COLOR_ALERT_WARN
    return default_color


# ------------------------------------------------------------------------------
# Wallpaper Adaptive Contrast Helper Functions
# ------------------------------------------------------------------------------

_LUMA_CACHE_MAX: int = 16
_WALLPAPER_LUMA_CACHE: OrderedDict[str, Tuple[float, float]] = _BoundedLRU(_LUMA_CACHE_MAX)  # path -> (mtime, luma)
_DESKTOP_LUMA_CACHE: OrderedDict[Tuple[Optional[str], float, float], Tuple[float, float]] = _BoundedLRU(_LUMA_CACHE_MAX)
_DESKTOP_LUMA_TTL_SEC: float = 30.0


def sample_image_bottom_luma(
    image: QImage,
    bottom_ratio: float = 0.15,
    samples_x: int = 16,
    samples_y: int = 8,
) -> float:
    """Calculates perceived luminance (0.0 to 1.0) of the bottom band of an image (ITU-R BT.709)."""
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        return 0.0
    w = image.width()
    h = image.height()
    sample_h = max(1, int(h * max(0.01, min(1.0, bottom_ratio))))
    start_y = h - sample_h

    total_luma = 0.0
    count = 0
    step_x = max(1, w // samples_x)
    step_y = max(1, sample_h // samples_y)
    for y in range(start_y + step_y // 2, h, step_y):
        for x in range(step_x // 2, w, step_x):
            c = image.pixelColor(x, y)
            total_luma += (0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()) / 255.0
            count += 1
    return total_luma / count if count > 0 else 0.0


def get_windows_wallpaper_path() -> Optional[str]:
    """Retrieves current Windows desktop wallpaper file path from registry or theme cache."""
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as key:
                val, _ = winreg.QueryValueEx(key, "Wallpaper")
                if val and os.path.exists(val):
                    return val
        except Exception:
            pass
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        transcoded = os.path.join(appdata, "Microsoft", "Windows", "Themes", "TranscodedWallpaper")
        if os.path.exists(transcoded):
            return transcoded
    return None


def get_desktop_bottom_luma(
    wallpaper_path: Optional[str] = None,
    bottom_ratio: float = 0.15,
    default_luma: float = 0.20,
) -> float:
    """Calculates or retrieves cached luminance (0.0 to 1.0) for the desktop wallpaper's bottom edge."""
    now = time.monotonic()
    cache_key = (wallpaper_path, round(float(bottom_ratio), 4), round(float(default_luma), 4))
    cached_entry = _DESKTOP_LUMA_CACHE.get(cache_key)
    if cached_entry is not None:
        cached_time, cached_luma = cached_entry
        if now - cached_time < _DESKTOP_LUMA_TTL_SEC:
            _DESKTOP_LUMA_CACHE.move_to_end(cache_key)
            return cached_luma

    path = wallpaper_path or get_windows_wallpaper_path()
    if not path or not os.path.exists(path):
        _DESKTOP_LUMA_CACHE[cache_key] = (now, default_luma)
        return default_luma
    try:
        mtime = os.path.getmtime(path)
        cached = _WALLPAPER_LUMA_CACHE.get(path)
        if cached is not None and cached[0] == mtime:
            _WALLPAPER_LUMA_CACHE.move_to_end(path)
            luma = cached[1]
            _DESKTOP_LUMA_CACHE[cache_key] = (now, luma)
            return luma
        img = QImage(path)
        if img.isNull():
            _DESKTOP_LUMA_CACHE[cache_key] = (now, default_luma)
            return default_luma
        luma = sample_image_bottom_luma(img, bottom_ratio=bottom_ratio)
        _WALLPAPER_LUMA_CACHE[path] = (mtime, luma)
        _DESKTOP_LUMA_CACHE[cache_key] = (now, luma)
        return luma
    except Exception:
        _DESKTOP_LUMA_CACHE[cache_key] = (now, default_luma)
        return default_luma


def adaptive_glass_color(luma: float, base_tint: Optional[QColor] = None) -> QColor:
    """Returns contrast-adapted glass background tint based on background luminance (0.0 - 1.0).

    When luma > 0.6 (light wallpaper), deepens RGB and increases opacity to preserve text legibility.
    """
    tint = base_tint if base_tint is not None else COLOR_GLASS_TINT
    if luma <= 0.6:
        return tint
    factor = min(1.0, (luma - 0.6) / 0.4)
    r = int(tint.red() * (1.0 - 0.45 * factor))
    g = int(tint.green() * (1.0 - 0.45 * factor))
    b = int(tint.blue() * (1.0 - 0.45 * factor))
    a = int(tint.alpha() + (242 - tint.alpha()) * factor)
    return QColor(r, g, b, min(255, a))


def adaptive_stroke_color(luma: float, base_stroke: Optional[QColor] = None) -> QColor:
    """Returns contrast-adapted outer stroke color based on background luminance.

    On light wallpapers (luma > 0.6), transitions to a strengthened dark boundary for crisp separation.
    """
    stroke = base_stroke if base_stroke is not None else COLOR_GLASS_OUTER_STROKE
    if luma <= 0.6:
        return stroke
    factor = min(1.0, (luma - 0.6) / 0.4)
    r = int(stroke.red() * (1.0 - factor))
    g = int(stroke.green() * (1.0 - factor))
    b = int(stroke.blue() * (1.0 - factor))
    a = int(stroke.alpha() * (1.0 - factor) + 75 * factor)
    return QColor(r, g, b, a)


def color_lerp(c1: QColor, c2: QColor, t: float) -> QColor:
    """Linearly interpolates between two QColor instances by factor t (clamped to 0.0 - 1.0).

    Computes smooth intermediate color channels (R, G, B, A) preventing abrupt visual transitions.
    """
    factor = max(0.0, min(1.0, float(t)))
    r = int(round(c1.red() + (c2.red() - c1.red()) * factor))
    g = int(round(c1.green() + (c2.green() - c1.green()) * factor))
    b = int(round(c1.blue() + (c2.blue() - c1.blue()) * factor))
    a = int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * factor))
    return QColor(
        max(0, min(255, r)),
        max(0, min(255, g)),
        max(0, min(255, b)),
        max(0, min(255, a)),
    )


lerp_color = color_lerp


def adaptive_stroke_lerp(
    luma_from: float,
    luma_to: float,
    t: float,
    base_stroke: Optional[QColor] = None,
) -> QColor:
    """Computes smooth intermediate border contour color between two wallpaper luma states.

    Prevents abrupt acrylic border color jumps when transitioning between light and dark wallpapers
    (light -> dark or dark -> light). Interpolates between the adaptive stroke colors computed for
    luma_from and luma_to using color_lerp.
    """
    stroke_from = adaptive_stroke_color(luma_from, base_stroke)
    stroke_to = adaptive_stroke_color(luma_to, base_stroke)
    return color_lerp(stroke_from, stroke_to, t)


adaptive_stroke_color_lerp = adaptive_stroke_lerp
lerp_stroke_color = adaptive_stroke_lerp


def adaptive_glass_lerp(
    luma_from: float,
    luma_to: float,
    t: float,
    base_tint: Optional[QColor] = None,
) -> QColor:
    """Computes smooth intermediate acrylic glass tint between two wallpaper luma states."""
    tint_from = adaptive_glass_color(luma_from, base_tint)
    tint_to = adaptive_glass_color(luma_to, base_tint)
    return color_lerp(tint_from, tint_to, t)


# ==============================================================================
# 6. PURE DRAWING PRIMITIVES
# ==============================================================================


_GLASS_CAPSULE_CACHE: OrderedDict[Tuple[Any, ...], QPixmap] = OrderedDict()
_GLASS_CAPSULE_CACHE_MAX: int = 8


def _render_glass_capsule_vector(
    p: QPainter,
    rect: QRectF,
    radius: float,
    eff_hover: float,
    bg_tint: Optional[QColor],
    show_grain: bool,
    show_specular: bool,
    show_outer_stroke: bool,
    outer_stroke_color: Optional[QColor] = None,
) -> None:
    path = rounded_path(rect, radius)

    # 1. Base tint fill + subtle top-to-bottom glass sheen
    tint = bg_tint if bg_tint is not None else COLOR_GLASS_TINT
    p.fillPath(path, tint)
    sheen = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
    sheen.setColorAt(0.0, QColor(255, 255, 255, 18))
    sheen.setColorAt(0.45, QColor(255, 255, 255, 3))
    sheen.setColorAt(1.0, QColor(0, 0, 0, 16))
    p.fillPath(path, QBrush(sheen))

    # 2. Subtle noise grain
    if show_grain:
        p.save()
        p.setClipPath(path)
        p.fillRect(rect, get_noise_brush())
        p.restore()

    # 3. Interactive hover overlay
    if eff_hover > 0.0:
        h_col = QColor(
            COLOR_CHIP_HOVER.red(),
            COLOR_CHIP_HOVER.green(),
            COLOR_CHIP_HOVER.blue(),
            int(COLOR_CHIP_HOVER.alpha() * eff_hover),
        )
        p.fillPath(path, h_col)

    # 4. Inner specular highlight rim
    if show_specular and rect.width() > 2 and rect.height() > 2:
        inner_r = rect.adjusted(0.75, 0.75, -0.75, -0.75)
        inner_radius = max(0.0, radius - 0.75)
        inner_path = rounded_path(inner_r, inner_radius)

        rim_grad = QLinearGradient(inner_r.left(), inner_r.top(), inner_r.left(), inner_r.bottom())
        rim_grad.setColorAt(0.00, COLOR_GLASS_INNER_RIM_0)
        rim_grad.setColorAt(0.25, COLOR_GLASS_INNER_RIM_25)
        rim_grad.setColorAt(0.80, COLOR_GLASS_INNER_RIM_80)
        rim_grad.setColorAt(1.00, COLOR_GLASS_INNER_RIM_100)

        p.setPen(QPen(QBrush(rim_grad), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(inner_path)

    # 5. Outer dark boundary stroke
    if show_outer_stroke and rect.width() > 1 and rect.height() > 1:
        outer_r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        outer_radius = max(0.0, radius - 0.5)
        outer_path = rounded_path(outer_r, outer_radius)

        stroke_col = outer_stroke_color if outer_stroke_color is not None else COLOR_GLASS_OUTER_STROKE
        p.setPen(QPen(stroke_col, 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(outer_path)


def draw_glass_capsule(
    p: QPainter,
    rect: QRectF,
    radius: float = DOCK_RADIUS,
    is_hovered: bool = False,
    hover_opacity: float = 0.0,
    bg_tint: Optional[QColor] = None,
    show_grain: bool = False,
    show_specular: bool = True,
    show_outer_stroke: bool = True,
    outer_stroke_color: Optional[QColor] = None,
    adaptive_luma: Optional[float] = None,
) -> None:
    """Draws a physical acrylic glass capsule with grain texture and specular rim highlights.

    Cached into a QPixmap keyed by dimensions, radius, dpr and visual parameters (bounded to 8 entries).
    """
    w = rect.width()
    h = rect.height()
    if w <= 0.0 or h <= 0.0:
        return

    if adaptive_luma is not None:
        bg_tint = adaptive_glass_color(adaptive_luma, bg_tint)
        if outer_stroke_color is None:
            outer_stroke_color = adaptive_stroke_color(adaptive_luma)

    dev = p.device()
    dpr = float(dev.devicePixelRatioF()) if dev is not None else 1.0

    eff_hover = max(0.0, min(1.0, hover_opacity if hover_opacity > 0.0 else (1.0 if is_hovered else 0.0)))

    # Skip offscreen QPixmap allocation & cache churn during intermediate hover animation frames
    if 0.0 < eff_hover < 1.0:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(rect.topLeft())
        _render_glass_capsule_vector(
            p,
            QRectF(0.0, 0.0, w, h),
            radius=radius,
            eff_hover=eff_hover,
            bg_tint=bg_tint,
            show_grain=show_grain,
            show_specular=show_specular,
            show_outer_stroke=show_outer_stroke,
            outer_stroke_color=outer_stroke_color,
        )
        p.restore()
        return

    tint_rgba = bg_tint.rgba() if bg_tint is not None else None
    stroke_rgba = outer_stroke_color.rgba() if outer_stroke_color is not None else None

    key = (
        round(w, 2),
        round(h, 2),
        round(radius, 2),
        round(dpr, 2),
        round(eff_hover, 2),
        tint_rgba,
        stroke_rgba,
        show_grain,
        show_specular,
        show_outer_stroke,
    )

    pm = _GLASS_CAPSULE_CACHE.get(key)
    if pm is not None:
        _GLASS_CAPSULE_CACHE.move_to_end(key)
        p.drawPixmap(rect.topLeft(), pm)
        return

    pw = max(1, int(round(w * dpr)))
    ph = max(1, int(round(h * dpr)))
    pm = QPixmap(pw, ph)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)

    p_off = QPainter(pm)
    p_off.setRenderHint(QPainter.Antialiasing)
    _render_glass_capsule_vector(
        p_off,
        QRectF(0, 0, w, h),
        radius=radius,
        eff_hover=eff_hover,
        bg_tint=bg_tint,
        show_grain=show_grain,
        show_specular=show_specular,
        show_outer_stroke=show_outer_stroke,
        outer_stroke_color=outer_stroke_color,
    )
    p_off.end()

    if len(_GLASS_CAPSULE_CACHE) >= _GLASS_CAPSULE_CACHE_MAX:
        _GLASS_CAPSULE_CACHE.popitem(last=False)
    _GLASS_CAPSULE_CACHE[key] = pm

    p.drawPixmap(rect.topLeft(), pm)


def draw_dual_stroke(
    p: QPainter,
    rect: QRectF,
    radius: float = CHIP_RADIUS,
) -> None:
    """Draws outer dark boundary and inner specular highlight strokes on a rounded rect."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)

    # Inner specular
    if rect.width() > 2 and rect.height() > 2:
        inner_r = rect.adjusted(0.75, 0.75, -0.75, -0.75)
        inner_path = rounded_path(inner_r, max(0.0, radius - 0.75))
        rim_grad = QLinearGradient(inner_r.left(), inner_r.top(), inner_r.left(), inner_r.bottom())
        rim_grad.setColorAt(0.00, COLOR_GLASS_INNER_RIM_0)
        rim_grad.setColorAt(0.25, COLOR_GLASS_INNER_RIM_25)
        rim_grad.setColorAt(0.80, COLOR_GLASS_INNER_RIM_80)
        rim_grad.setColorAt(1.00, COLOR_GLASS_INNER_RIM_100)
        p.setPen(QPen(QBrush(rim_grad), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(inner_path)

    # Outer border
    if rect.width() > 1 and rect.height() > 1:
        outer_r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        outer_path = rounded_path(outer_r, max(0.0, radius - 0.5))
        p.setPen(QPen(COLOR_GLASS_OUTER_STROKE, 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(outer_path)

    p.restore()


def draw_ring_gauge(
    p: QPainter,
    center: QPointF,
    size: float = RING_SIZE,
    stroke: float = RING_STROKE,
    value_0_100: float = 0.0,
    colour: Optional[QColor] = None,
    text: Optional[str] = None,
    opacity: float = 1.0,
    glow_tip: bool = True,
) -> None:
    """Draws a calibrated ring gauge with soft background track, round caps, and optical centering."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)

    eff_op = max(0.0, min(1.0, opacity))
    if eff_op < 1.0:
        p.setOpacity(eff_op)

    cx = center.x()
    cy = center.y()
    r = (size - stroke) / 2.0
    arc_rect = QRectF(cx - r, cy - r, 2.0 * r, 2.0 * r)

    # 1. Background full track circle
    p.setPen(QPen(COLOR_RING_TRACK, stroke, Qt.SolidLine, Qt.FlatCap))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(arc_rect)

    # 2. Foreground active arc
    val = max(0.0, min(100.0, value_0_100))
    base_col = colour if colour is not None else COLOR_CPU
    fg_col = get_ring_threshold_color(val, base_col)

    if val > 0.0:
        pen_fg = QPen(fg_col, stroke, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen_fg)
        # Clockwise arc starting at 12 o'clock (90 deg in standard Qt angles)
        span_angle = -int(round((val / 100.0) * 360.0 * 16.0))
        p.drawArc(arc_rect, 90 * 16, span_angle)

        # 3. Specular glow at arc tip
        if glow_tip and val > 1.5:
            # Angle clockwise from 12 o'clock
            angle_rad = math.radians(90.0 - (val / 100.0) * 360.0)
            tip_x = cx + r * math.cos(angle_rad)
            tip_y = cy - r * math.sin(angle_rad)

            glow_grad = QRadialGradient(tip_x, tip_y, stroke * 1.2)
            glow_grad.setColorAt(0.0, QColor(255, 255, 255, int(255 * 0.80)))
            glow_grad.setColorAt(0.5, QColor(fg_col.red(), fg_col.green(), fg_col.blue(), int(255 * 0.40)))
            glow_grad.setColorAt(1.0, QColor(fg_col.red(), fg_col.green(), fg_col.blue(), 0))

            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(glow_grad))
            p.drawEllipse(QRectF(tip_x - stroke * 1.2, tip_y - stroke * 1.2, stroke * 2.4, stroke * 2.4))

    # 4. Numerals centered with optical baseline adjustment
    num_str = text if text is not None else f"{int(round(val))}"
    if num_str:
        font_size = FONT_SIZE_RING_SMALL if len(num_str) >= 3 else FONT_SIZE_RING
        f_num = make_font(font_size, QFont.Weight.Bold, tabular=True)
        p.setFont(f_num)
        p.setPen(COLOR_TEXT_PRIMARY)

        # Apply optical vertical offset to align cap-height center to geometric arc center
        text_rect = QRectF(cx - r, cy - r + RING_TEXT_OFFSET_Y, 2.0 * r, 2.0 * r)
        p.drawText(text_rect, Qt.AlignCenter, num_str)

    p.restore()


def palette(bar_theme: Optional[str] = None) -> Dict[str, QColor]:
    """Returns the semantic color token dictionary for 'dark' (Obsidian Dark) or 'aurora' (Graphite)."""
    key = normalize_bar_theme(_ACTIVE_BAR_THEME if bar_theme is None else bar_theme)
    return PALETTES.get(key, PALETTES["dark"])


def color(token_name: str, bar_theme: Optional[str] = None) -> QColor:
    """Returns a copy of the named color token for the active or supplied bar theme."""
    pal = palette(bar_theme)
    c = pal.get(token_name) or PALETTES["dark"].get(token_name)
    return QColor(c) if c is not None else QColor(255, 255, 255)


def draw_separator(
    p: QPainter,
    x: float,
    y: float = SEP_Y,
    height: float = SEP_HEIGHT,
    opacity: float = 1.0,
) -> None:
    """Draws a vertical hairline separator with smooth top and bottom fade."""
    p.save()
    eff_op = max(0.0, min(1.0, opacity))
    rect = QRectF(x, y, SEP_WIDTH, height)
    div_col = color("DIVIDER")

    grad = QLinearGradient(x, y, x, y + height)
    grad.setColorAt(0.0, QColor(div_col.red(), div_col.green(), div_col.blue(), int(255 * 0.02 * eff_op)))
    grad.setColorAt(0.5, QColor(div_col.red(), div_col.green(), div_col.blue(), int(div_col.alpha() * eff_op)))
    grad.setColorAt(1.0, QColor(div_col.red(), div_col.green(), div_col.blue(), int(255 * 0.02 * eff_op)))

    p.fillRect(rect, grad)
    p.restore()


def draw_app_indicator(
    p: QPainter,
    center_x: float,
    center_y: float = INDICATOR_Y,
    width: float = INDICATOR_ACTIVE_W,
    height: float = INDICATOR_ACTIVE_H,
    radius: float = INDICATOR_ACTIVE_R,
    opacity: float = 1.0,
    is_active: bool = True,
    color: Optional[QColor] = None,
) -> None:
    """Draws an application state indicator (active pill or inactive running dot).

    x, width, and opacity parameters allow smooth continuous tweening between states.
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing)

    eff_op = max(0.0, min(1.0, opacity))
    if eff_op <= 0.0:
        p.restore()
        return

    if is_active:
        base_col = color if color is not None else COLOR_INDICATOR_ACTIVE
        pill_rect = QRectF(center_x - width / 2.0, center_y - height / 2.0, width, height)
        c = QColor(base_col.red(), base_col.green(), base_col.blue(), int(base_col.alpha() * eff_op))
        p.fillPath(rounded_path(pill_rect, radius), c)
    else:
        base_col = color if color is not None else COLOR_INDICATOR_INACTIVE
        dot_d = min(width, INDICATOR_DOT_SIZE)
        dot_rect = QRectF(center_x - dot_d / 2.0, center_y - dot_d / 2.0, dot_d, dot_d)
        c = QColor(base_col.red(), base_col.green(), base_col.blue(), int(base_col.alpha() * eff_op))
        p.fillPath(rounded_path(dot_rect, dot_d / 2.0), c)

    p.restore()


def draw_icon_crisp(
    p: QPainter,
    pixmap: QPixmap,
    target_rect: QRectF,
    opacity: float = 1.0,
) -> None:
    """Renders high-DPI application icons tack-sharp by pre-filtering to device pixel size."""
    if pixmap.isNull():
        return

    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)

    eff_op = max(0.0, min(1.0, opacity))
    if eff_op < 1.0:
        p.setOpacity(eff_op)

    # Determine device pixel ratio from painter or target rect
    device = p.device()
    dpr = device.devicePixelRatioF() if device is not None else 1.0
    pw = max(1, int(round(target_rect.width() * dpr)))
    ph = max(1, int(round(target_rect.height() * dpr)))

    cache_key = (pixmap.cacheKey(), pw, ph)
    cached_pm = _ICON_CACHE.get(cache_key)

    if cached_pm is not None:
        _ICON_CACHE.move_to_end(cache_key)
    else:
        if pixmap.width() > pw or pixmap.height() > ph:
            cached_pm = pixmap.scaled(
                QSize(pw, ph),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
            cached_pm.setDevicePixelRatio(dpr)
        else:
            cached_pm = pixmap
        _ICON_CACHE[cache_key] = cached_pm

    # Always draw into logical target bounds. A source that did not need
    # downsampling may still have DPR=1 on a DPR=2 paint device; point-only
    # drawing would then use its native size and overflow the application cell.
    fit = min(target_rect.width() / cached_pm.width(),
              target_rect.height() / cached_pm.height())
    draw_rect = QRectF(0.0, 0.0, cached_pm.width() * fit, cached_pm.height() * fit)
    draw_rect.moveCenter(target_rect.center())
    p.drawPixmap(draw_rect, cached_pm, QRectF(cached_pm.rect()))
    p.restore()


def draw_label(
    p: QPainter,
    rect: QRectF,
    text: str,
    opacity: float = 1.0,
    align: Qt.AlignmentFlag = Qt.AlignLeft | Qt.AlignVCenter,
) -> None:
    """Renders secondary chip text (label, e.g. 'Oturum', 'Hafta', weather desc)."""
    p.save()
    p.setRenderHint(QPainter.TextAntialiasing)
    eff_op = max(0.0, min(1.0, opacity))
    col = QColor(COLOR_TEXT_SECONDARY.red(), COLOR_TEXT_SECONDARY.green(), COLOR_TEXT_SECONDARY.blue(),
                 int(COLOR_TEXT_SECONDARY.alpha() * eff_op))
    p.setPen(col)
    p.setFont(make_font(FONT_SIZE_LBL, QFont.Weight.Normal, letter_spacing=0.2))
    p.drawText(rect, align, text)
    p.restore()


def draw_value(
    p: QPainter,
    rect: QRectF,
    text: str,
    opacity: float = 1.0,
    align: Qt.AlignmentFlag = Qt.AlignLeft | Qt.AlignVCenter,
) -> None:
    """Renders primary chip text (value, e.g. remaining countdown, temperature)."""
    p.save()
    p.setRenderHint(QPainter.TextAntialiasing)
    eff_op = max(0.0, min(1.0, opacity))
    col = QColor(COLOR_TEXT_PRIMARY.red(), COLOR_TEXT_PRIMARY.green(), COLOR_TEXT_PRIMARY.blue(),
                 int(COLOR_TEXT_PRIMARY.alpha() * eff_op))
    p.setPen(col)
    p.setFont(make_font(FONT_SIZE_VAL, QFont.Weight.DemiBold, tabular=True))
    p.drawText(rect, align, text)
    p.restore()


def draw_chip_text(
    p: QPainter,
    x: float,
    y: float = 0.0,
    label: str = "",
    value: str = "",
    label_w: float = 0.0,
    value_w: float = 0.0,
    opacity: float = 1.0,
) -> None:
    """Convenience helper to render the standard 2-line label/value chip stack.

    Adheres to the exact optical baselines from Section A:
      - Label: top at y + 11, height=12 (baseline at y + 23)
      - Value: top at y + 24, height=16 (baseline at y + 39)
    """
    f_lbl = make_font(FONT_SIZE_LBL, QFont.Weight.Normal, letter_spacing=0.2)
    f_val = make_font(FONT_SIZE_VAL, QFont.Weight.DemiBold, tabular=True)

    fm_l = QFontMetricsF(f_lbl)
    fm_v = QFontMetricsF(f_val)

    w_l = label_w if label_w > 0.0 else fm_l.horizontalAdvance(label)
    w_v = value_w if value_w > 0.0 else fm_v.horizontalAdvance(value)
    w_max = max(w_l, w_v) + 4.0

    draw_label(p, QRectF(x, y + 11.0, w_max, 12.0), label, opacity=opacity)
    draw_value(p, QRectF(x, y + 24.0, w_max, 16.0), value, opacity=opacity)


_CLOUD_PATH_CACHE: Dict[Tuple[float, float], QPainterPath] = {}


def _get_cloud_path(w: float, h: float) -> QPainterPath:
    key = (w, h)
    p = _CLOUD_PATH_CACHE.get(key)
    if p is not None:
        return p
    base_h = h * 0.62
    base = QPainterPath()
    base.addRoundedRect(QRectF(0.0, 0.0, w, base_h), base_h / 2.0, base_h / 2.0)
    small = QPainterPath()
    d1 = h * 0.78
    small.addEllipse(QRectF(w * 0.12, base_h * 0.55 - d1, d1, d1))
    big = QPainterPath()
    d2 = h * 1.05
    big.addEllipse(QRectF(w * 0.36, base_h * 0.62 - d2, d2, d2))
    cloud = base.united(small).united(big)
    _CLOUD_PATH_CACHE[key] = cloud
    return cloud


def draw_weather_icon(p: QPainter, rect: QRectF, icon: str = "cloud") -> None:
    """Renders crisp vector weather iconography (sun, cloud, partly, rain, snow, storm, fog)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)

    cx = rect.center().x()
    cy = rect.center().y()

    def _draw_cloud_path(base_x: float, base_y: float, w: float = 16.0, h: float = 10.0, col: QColor = COLOR_WX_CLOUD) -> None:
        cloud = _get_cloud_path(w, h)
        p.save()
        p.translate(base_x - w / 2.0, base_y)
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawPath(cloud)
        p.restore()

    if icon == "sun":
        p.setPen(Qt.NoPen)
        p.setBrush(COLOR_WX_SUN)
        p.drawEllipse(QRectF(cx - 5.0, cy - 5.0, 10.0, 10.0))
        pen = QPen(COLOR_WX_SUN, 1.6, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        for i in range(8):
            ang = i * math.pi / 4.0
            p.drawLine(
                QPointF(cx + 7.0 * math.cos(ang), cy + 7.0 * math.sin(ang)),
                QPointF(cx + 9.5 * math.cos(ang), cy + 9.5 * math.sin(ang)),
            )
    elif icon == "partly":
        p.setPen(Qt.NoPen)
        p.setBrush(COLOR_WX_SUN)
        p.drawEllipse(QRectF(cx, cy - 7.0, 8.0, 8.0))
        _draw_cloud_path(cx - 2.0, cy - 2.0, 16.0, 10.0)
    elif icon in ("rain", "drizzle"):
        _draw_cloud_path(cx, cy - 5.0, 16.0, 10.0)
        p.setPen(QPen(COLOR_WX_RAIN, 1.5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(cx - 4.0, cy + 5.0), QPointF(cx - 5.0, cy + 9.0))
        p.drawLine(QPointF(cx, cy + 5.0), QPointF(cx - 1.0, cy + 9.0))
        p.drawLine(QPointF(cx + 4.0, cy + 5.0), QPointF(cx + 3.0, cy + 9.0))
    elif icon == "snow":
        _draw_cloud_path(cx, cy - 5.0, 16.0, 10.0)
        p.setPen(QPen(COLOR_WX_SNOW, 2.0, Qt.SolidLine, Qt.RoundCap))
        p.drawPoint(QPointF(cx - 4.0, cy + 7.0))
        p.drawPoint(QPointF(cx, cy + 6.0))
        p.drawPoint(QPointF(cx + 4.0, cy + 7.0))
    elif icon == "storm":
        _draw_cloud_path(cx, cy - 5.0, 16.0, 10.0)
        p.setPen(Qt.NoPen)
        p.setBrush(COLOR_WX_LIGHTNING)
        poly = QPainterPath()
        poly.moveTo(cx - 1.0, cy + 3.0)
        poly.lineTo(cx + 3.0, cy + 3.0)
        poly.lineTo(cx, cy + 7.0)
        poly.lineTo(cx + 4.0, cy + 7.0)
        poly.lineTo(cx - 3.0, cy + 13.0)
        poly.lineTo(cx - 1.0, cy + 8.0)
        poly.lineTo(cx - 3.0, cy + 8.0)
        poly.closeSubpath()
        p.drawPath(poly)
    elif icon == "fog":
        _draw_cloud_path(cx, cy - 5.0, 15.0, 9.0)
        p.setPen(QPen(QColor(255, 255, 255, 170), 1.5, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(cx - 7.0, cy + 6.0), QPointF(cx + 7.0, cy + 6.0))
        p.drawLine(QPointF(cx - 5.0, cy + 9.0), QPointF(cx + 5.0, cy + 9.0))
    else:
        _draw_cloud_path(cx, cy - 3.0, 17.0, 11.0)

    p.restore()


# ==============================================================================
# SPLIT-ARC LANGUAGE (r22): shared by app tiles and the Raf/Pano tools so the
# right side follows the left AI/system gauges. Geometry mirrors
# dock_cards.SPLIT_RING_* (test_apps_arc_language pins the equality).
# ==============================================================================

ARC_RADIUS: float = 18.8
ARC_STROKE: float = 2.0
ARC_SWEEP: float = 168.0
ARC_STATE_RADIUS: float = 22.0  # 34 px apps clear the lower state arc; gauge rings stay 18.8
ARC_STATE_SEGMENT: float = 14.0
ARC_STATE_GAP: float = 8.0
ARC_ACTIVE_SWEEP: float = 56.0  # keeps >=0.7 px clear of a 30 px square icon corner
COLOR_ARC_TRACK: QColor = QColor(255, 255, 255, int(255 * 0.18))
COLOR_ARC_STATE: QColor = QColor(235, 238, 244, 200)
COLOR_ARC_ACTIVE: QColor = QColor(235, 238, 244, 245)
CHIP_H: float = 14.0
CHIP_MIN_W: float = 14.0
CHIP_MAX_W: float = 22.0  # "99+" at 10px Bold fits within 22px while keeping pitch collision-free
CHIP_DX: float = 11.0
CHIP_DY: float = -21.0
COLOR_CHIP_SURFACE: QColor = QColor(22, 24, 30, 245)  # BG_PANEL

_CHIP_FONT: Optional[QFont] = None
_CHIP_FM: Optional[QFontMetricsF] = None
_CHIP_WIDTHS: Dict[str, float] = {}


def arc_rect(center: QPointF, radius: float = ARC_RADIUS) -> QRectF:
    return QRectF(center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0)


def draw_split_track(p: QPainter, center: QPointF, color: Optional[QColor] = None,
                     width: float = ARC_STROKE, radius: float = ARC_RADIUS) -> None:
    """Neutral upper + lower tracks, identical to the gauges' empty state."""
    rect = arc_rect(center, radius)
    p.setPen(QPen(color if color is not None else COLOR_ARC_TRACK, width, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    for start in (174.0, -6.0):
        p.drawArc(rect, int(start * 16), -int(ARC_SWEEP * 16))


def state_arc_spans(windows: int, active: bool) -> List[Tuple[int, int]]:
    """Qt (start, span) pairs for the lower state arc, symmetric around 6 o'clock.

    active -> one 70 deg arc; otherwise one segment per window, at most two.
    """
    if active:
        return [(int((-90.0 + ARC_ACTIVE_SWEEP / 2.0) * 16), -int(ARC_ACTIVE_SWEEP * 16))]
    n = max(0, min(2, int(windows)))
    if n == 0:
        return []
    total = n * ARC_STATE_SEGMENT + (n - 1) * ARC_STATE_GAP
    a = -90.0 + total / 2.0
    out = []
    for _ in range(n):
        out.append((int(round(a * 16)), -int(ARC_STATE_SEGMENT * 16)))
        a -= ARC_STATE_SEGMENT + ARC_STATE_GAP
    return out


def draw_state_arc(p: QPainter, center: QPointF, windows: int, active: bool,
                   color: Optional[QColor] = None) -> None:
    spans = state_arc_spans(windows, active)
    if not spans:
        return
    col = color if color is not None else (COLOR_ARC_ACTIVE if active else COLOR_ARC_STATE)
    p.setPen(QPen(col, ARC_STROKE, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    rect = arc_rect(center, ARC_STATE_RADIUS)
    for start, span in spans:
        p.drawArc(rect, start, span)


def chip_font() -> QFont:
    global _CHIP_FONT, _CHIP_FM
    if _CHIP_FONT is None:
        f = make_font(FONT_MIN_PX, QFont.Weight.Bold, tabular=True)
        _CHIP_FONT = f
        _CHIP_FM = QFontMetricsF(f)
    return _CHIP_FONT


def chip_rect(center: QPointF, text: str) -> QRectF:
    """Detached chip at the same offset as the Antigravity account badge."""
    w = _CHIP_WIDTHS.get(text)
    if w is None:
        chip_font()
        adv = _CHIP_FM.horizontalAdvance(text) if _CHIP_FM is not None else 6.0 * len(text)
        w = min(CHIP_MAX_W, max(CHIP_MIN_W, adv + 6.0))
        if len(_CHIP_WIDTHS) >= 64:
            _CHIP_WIDTHS.pop(next(iter(_CHIP_WIDTHS)))
        _CHIP_WIDTHS[text] = w
    return QRectF(center.x() + CHIP_DX, center.y() + CHIP_DY, w, CHIP_H)


def draw_chip(p: QPainter, center: QPointF, text: str, color: QColor) -> QRectF:
    rect = chip_rect(center, text)
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    border = QColor(color)
    border.setAlpha(110)
    p.setPen(QPen(border, 0.7))
    p.setBrush(COLOR_CHIP_SURFACE)
    p.drawRoundedRect(rect, R_BADGE, R_BADGE)
    p.setPen(QColor(color).lighter(115))
    p.setFont(chip_font())
    p.drawText(rect, Qt.AlignCenter, text)
    p.restore()
    return rect


def value_arc_spans(frac: Optional[float]) -> List[Tuple[int, int]]:
    """Single value on the split track, clockwise: upper arc first, then lower.

    None -> no value arc (unknown is never drawn as full or empty-but-known).
    """
    if frac is None:
        return []
    total = 2.0 * ARC_SWEEP * max(0.0, min(1.0, float(frac)))
    out: List[Tuple[int, int]] = []
    upper = min(total, ARC_SWEEP)
    if upper > 0.0:
        out.append((int(174.0 * 16), -int(round(upper * 16))))
    lower = total - upper
    if lower > 0.0:
        out.append((int(-6.0 * 16), -int(round(lower * 16))))
    return [sp for sp in out if sp[1] != 0]


def draw_value_arc(p: QPainter, center: QPointF, frac: Optional[float], color: QColor,
                   width: float = ARC_STROKE, radius: float = ARC_RADIUS) -> None:
    spans = value_arc_spans(frac)
    if not spans:
        return
    p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    rect = arc_rect(center, radius)
    for start, span in spans:
        p.drawArc(rect, start, span)


# ==============================================================================
# ALBUM ART AMBIENT COLOR EXTRACTION (Bounded LRU Cache)
# ==============================================================================

_ART_COLOR_CACHE: _BoundedLRU = _BoundedLRU(32)
DEFAULT_AMBIENT_ACCENT = QColor(94, 168, 255)


def extract_dominant_color(
    source: object,
    fallback: Optional[QColor] = None,
) -> QColor:
    """Extracts a vivid dominant accent QColor from album art bytes, QImage, or QPixmap.

    Downscales to 16x16 and weights pixels by HSV saturation & luminance so
    dark borders and neutral grays don't wash out the ambient glow.
    """
    fb = QColor(fallback) if fallback is not None else QColor(DEFAULT_AMBIENT_ACCENT)
    if source is None:
        return fb

    cache_key = None
    img: Optional[QImage] = None
    if isinstance(source, (bytes, bytearray, memoryview)):
        raw = bytes(source)
        if not raw:
            return fb
        cache_key = ("bytes", len(raw), hash(raw[:512]), hash(raw[-256:]))
        cached = _ART_COLOR_CACHE.get(cache_key)
        if cached is not None:
            return QColor(cached)
        qimg = QImage()
        if qimg.loadFromData(raw):
            img = qimg
    elif isinstance(source, QPixmap):
        if source.isNull():
            return fb
        cache_key = ("pm", int(source.cacheKey()))
        cached = _ART_COLOR_CACHE.get(cache_key)
        if cached is not None:
            return QColor(cached)
        img = source.toImage()
    elif isinstance(source, QImage):
        if source.isNull():
            return fb
        cache_key = ("img", int(source.cacheKey()))
        cached = _ART_COLOR_CACHE.get(cache_key)
        if cached is not None:
            return QColor(cached)
        img = source

    if img is None or img.isNull():
        return fb

    small = img.scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    if small.format() != QImage.Format.Format_RGBA8888:
        small = small.convertToFormat(QImage.Format.Format_RGBA8888)

    # 12 hue buckets weighted by vividness (saturation^1.6 * mid-luminance)
    buckets = [[0.0, 0.0, 0.0, 0.0] for _ in range(12)]  # [weight, r, g, b]
    best_w = 0.0
    total_r = total_g = total_b = total_w = 0.0

    w_px, h_px = small.width(), small.height()
    for y in range(h_px):
        for x in range(w_px):
            c = small.pixelColor(x, y)
            if c.alpha() < 120:
                continue
            hue = c.hsvHue()
            sat = c.hsvSaturationF()
            val = c.valueF()
            if val < 0.14:
                continue
            lum_w = 1.0 - abs(val - 0.62) * 0.9
            lum_w = max(0.2, lum_w)
            total_w += lum_w
            total_r += c.red() * lum_w
            total_g += c.green() * lum_w
            total_b += c.blue() * lum_w
            if hue >= 0 and sat >= 0.22:
                wt = (sat ** 1.6) * lum_w
                bi = (hue // 30) % 12
                b = buckets[bi]
                b[0] += wt
                b[1] += c.red() * wt
                b[2] += c.green() * wt
                b[3] += c.blue() * wt
                if b[0] > best_w:
                    best_w = b[0]

    result = fb
    if best_w > 0.35:
        top = max(buckets, key=lambda b: b[0])
        r = int(round(top[1] / top[0]))
        g = int(round(top[2] / top[0]))
        b_ch = int(round(top[3] / top[0]))
        col = QColor(r, g, b_ch)
        # Ensure glow is luminous enough on dark glass
        h_v, s_v, l_v, _ = col.getHslF()
        if l_v < 0.52:
            col.setHslF(max(0.0, h_v), min(0.92, max(0.45, s_v)), 0.58)
        result = col
    elif total_w > 0.0:
        col = QColor(
            int(round(total_r / total_w)),
            int(round(total_g / total_w)),
            int(round(total_b / total_w)),
        )
        h_v, s_v, l_v, _ = col.getHslF()
        if s_v < 0.15:
            result = fb
        else:
            col.setHslF(max(0.0, h_v), min(0.85, s_v + 0.15), max(0.54, l_v))
            result = col

    if cache_key is not None:
        _ART_COLOR_CACHE[cache_key] = QColor(result)
    return QColor(result)


# ==============================================================================
# BAR THEME SCOPE & AURORA GRADYAN PRIMITIVES
# ==============================================================================

SERAMIK_THEMES: Tuple[str, ...] = ("seramik", "seramik_kum", "seramik_kil", "seramik_gece", "petrol")
BAR_THEMES: Tuple[str, ...] = ("dark", "aurora", *SERAMIK_THEMES)
AURORA_STOPS: Tuple[QColor, QColor, QColor] = (
    QColor("#1C1E24"),  # Graphite gradient stops (UI Spec v1 Sec 3.1)
    QColor("#24272F"),
    QColor("#2C303A"),
)
AURORA_GLASS_ALPHA: int = 184  # 0xB8
_ACTIVE_BAR_THEME: str = "dark"


def normalize_bar_blur_density(value: Any) -> int:
    """Clamps bar blur/tint density percentage to [0, 100], defaulting to 70."""
    if isinstance(value, bool) or value is None:
        return BAR_BLUR_DEFAULT_DENSITY
    try:
        iv = int(round(float(value)))
    except (TypeError, ValueError):
        return BAR_BLUR_DEFAULT_DENSITY
    return max(0, min(100, iv))


def bar_tint_alpha(density: Any = BAR_BLUR_DEFAULT_DENSITY, *, base_alpha: int = 184) -> int:
    """Maps 0-100 density to a readable translucent alpha channel [92..238]."""
    d = normalize_bar_blur_density(density)
    t = d / 100.0
    if t <= 0.7:
        a = 92.0 + (float(base_alpha) - 92.0) * (t / 0.7)
    else:
        a = float(base_alpha) + (238.0 - float(base_alpha)) * ((t - 0.7) / 0.3)
    return max(92, min(238, int(round(a))))


def bar_surface_tint(
    bar_theme: Optional[str] = None,
    *,
    luma: float = 0.20,
    transparency_enabled: bool = BAR_BLUR_DEFAULT_ENABLED,
    density: Any = BAR_BLUR_DEFAULT_DENSITY,
    backdrop_active: bool = True,
) -> QColor:
    """Returns the bar background tint for the active theme ('dark' or 'aurora'/Grafit).

    Falls back to 100% opaque surface colors when transparency is disabled or DWM
    backdrop is unavailable, and adapts RGB/alpha on bright wallpapers via adaptive_glass_color.
    """
    key = normalize_bar_theme(_ACTIVE_BAR_THEME if bar_theme is None else bar_theme)
    if is_seramik(key):
        c = color("BG_BAR_FALLBACK", key)
        return QColor(c.red(), c.green(), c.blue(), 255)
    if not transparency_enabled or not backdrop_active:
        c = color("BG_BAR_FALLBACK", key)
        return QColor(c.red(), c.green(), c.blue(), 255)

    base_col = AURORA_STOPS[1] if key == "aurora" else COLOR_BAR_DARK_TINT
    base_alpha = AURORA_GLASS_ALPHA if key == "aurora" else COLOR_BAR_DARK_TINT.alpha()
    alpha = bar_tint_alpha(density, base_alpha=base_alpha)
    tinted = QColor(base_col.red(), base_col.green(), base_col.blue(), alpha)
    return adaptive_glass_color(float(luma), tinted)


def aurora_glass_stops(
    *,
    luma: float = 0.20,
    transparency_enabled: bool = BAR_BLUR_DEFAULT_ENABLED,
    density: Any = BAR_BLUR_DEFAULT_DENSITY,
    backdrop_active: bool = True,
) -> Tuple[QColor, QColor, QColor]:
    """Returns the 3 Grafit (aurora) gradient stops, translucent when backdrop is active."""
    if not transparency_enabled or not backdrop_active:
        return AURORA_STOPS
    alpha = bar_tint_alpha(density, base_alpha=AURORA_GLASS_ALPHA)
    adapted: List[QColor] = []
    for stop in AURORA_STOPS:
        adapted.append(adaptive_glass_color(float(luma), QColor(stop.red(), stop.green(), stop.blue(), alpha)))
    return (adapted[0], adapted[1], adapted[2])


def bar_top_specular_color(
    *,
    luma: float = 0.20,
    transparency_enabled: bool = BAR_BLUR_DEFAULT_ENABLED,
    backdrop_active: bool = True,
) -> QColor:
    """Returns the 1px top specular highlight edge for band mode."""
    if transparency_enabled and backdrop_active:
        return QColor(0, 0, 0, 54) if float(luma) > 0.6 else QColor(255, 255, 255, 36)
    return QColor(255, 255, 255, 28)


def normalize_bar_theme(value: Any) -> str:
    """Normalizes bar theme option to a supported key."""
    if isinstance(value, str):
        key = value.strip().lower()
        if key == "petrol":
            return "petrol"
        if key == "aurora":
            return "aurora"
        if key in ("seramik_kum", "seramik-kum", "seramik kum", "kum"):
            return "seramik_kum"
        if key in ("seramik_kil", "seramik-kil", "seramik kil", "kil"):
            return "seramik_kil"
        if key in ("seramik_gece", "seramik-gece", "seramik gece", "gece"):
            return "seramik_gece"
        if key in ("seramik", "ceramic", "gunesli_seramik", "güneşli seramik"):
            return "seramik"
    return "dark"


def active_bar_theme() -> str:
    """Returns the currently active scoped bar theme key."""
    return _ACTIVE_BAR_THEME


def is_aurora(bar_theme: Optional[str] = None) -> bool:
    """Returns True when the supplied or currently scoped bar theme is 'aurora'."""
    target = _ACTIVE_BAR_THEME if bar_theme is None else normalize_bar_theme(bar_theme)
    return target == "aurora"


def is_seramik(bar_theme: Optional[str] = None) -> bool:
    """Returns True when the supplied or currently scoped bar theme is any Seramik family variant."""
    target = _ACTIVE_BAR_THEME if bar_theme is None else normalize_bar_theme(bar_theme)
    return target in SERAMIK_THEMES


def draw_seramik_bar_bg(
    p: QPainter,
    rect: QRectF,
    radius: float = 0.0,
    bar_theme: Optional[str] = None,
) -> None:
    """Paints the 100% opaque Seramik family bottom bar surface + 1px top hairline."""
    key = normalize_bar_theme(_ACTIVE_BAR_THEME if bar_theme is None else bar_theme)
    if key not in SERAMIK_THEMES:
        key = "seramik"
    bg = color("BG_BAR_FALLBACK", key)
    border = color("BOTTOM_BAR_BORDER_TOP", key)
    p.save()
    if radius <= 0.0:
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(rect, bg)
        p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 1.0), border)
    else:
        p.setRenderHint(QPainter.Antialiasing, True)
        path = rounded_path(rect, radius)
        p.fillPath(path, bg)
        rim = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(border, 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(rounded_path(rim, max(0.0, radius - 0.5)))
    p.restore()


@contextmanager
def bar_theme_scope(bar_theme: Any) -> Iterator[str]:
    """Temporarily binds the module-level active bar theme during paint passes."""
    global _ACTIVE_BAR_THEME
    prev = _ACTIVE_BAR_THEME
    normalized = normalize_bar_theme(bar_theme)
    _ACTIVE_BAR_THEME = normalized
    try:
        yield normalized
    finally:
        _ACTIVE_BAR_THEME = prev


def draw_aurora_bar_bg(
    p: QPainter,
    rect: QRectF,
    radius: float = 0.0,
    stops: Optional[Tuple[QColor, QColor, QColor]] = None,
) -> None:
    """Paints the muted Aurora/Grafit backdrop for unboxed white and color marks."""
    use_stops = stops if stops is not None else AURORA_STOPS
    p.save()
    grad = QLinearGradient(rect.left(), 0.0, rect.right(), 0.0)
    grad.setColorAt(0.0, use_stops[0])
    grad.setColorAt(0.5, use_stops[1])
    grad.setColorAt(1.0, use_stops[2])

    if radius <= 0.0:
        p.setRenderHint(QPainter.Antialiasing, False)
        p.fillRect(rect, grad)
        p.fillRect(
            QRectF(rect.left(), rect.top(), rect.width(), 1.0),
            QColor(255, 255, 255, 38),
        )
    else:
        p.setRenderHint(QPainter.Antialiasing, True)
        path = rounded_path(rect, radius)
        p.fillPath(path, grad)
        rim_r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        rim_path = rounded_path(rim_r, max(0.0, radius - 0.5))
        rim_grad = QLinearGradient(rim_r.left(), rim_r.top(), rim_r.left(), rim_r.bottom())
        rim_grad.setColorAt(0.0, QColor(255, 255, 255, 78))
        rim_grad.setColorAt(1.0, QColor(255, 255, 255, 28))
        p.setPen(QPen(QBrush(rim_grad), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(rim_path)
    p.restore()


def draw_aurora_glass_tile(
    p: QPainter,
    rect: QRectF,
    radius: float = 10.5,
    hover: bool = False,
    solid_white: bool = False,
) -> None:
    """Paints a translucent frosted-white or solid-white squircle tile for Aurora cards."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    path = rounded_path(rect, radius)
    if solid_white:
        p.setPen(QPen(QColor(255, 255, 255, 190), 1.0))
        p.setBrush(QColor("#FFFFFF"))
        p.drawPath(path)
    else:
        fill_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill_grad.setColorAt(0.0, QColor(255, 255, 255, 92 if hover else 72))
        fill_grad.setColorAt(1.0, QColor(255, 255, 255, 48 if hover else 34))
        p.setPen(Qt.NoPen)
        p.setBrush(fill_grad)
        p.drawPath(path)

        hl_grad = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.center().y()))
        hl_grad.setColorAt(0.0, QColor(255, 255, 255, 64))
        hl_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(hl_grad)
        p.drawPath(path)

        border_r = rect.adjusted(0.45, 0.45, -0.45, -0.45)
        border_path = rounded_path(border_r, max(0.0, radius - 0.45))
        p.setPen(QPen(QColor(255, 255, 255, 68 if hover else 42), 0.9))
        p.setBrush(Qt.NoBrush)
        p.drawPath(border_path)
    p.restore()
