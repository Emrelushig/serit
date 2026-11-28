"""pinned.py - Pinned application management and tile drawing for Şerit dock.

Provides:
  - load_default_pins(): Resolves default pinned shortcuts from Windows TaskBar.
  - merge_tiles(pins, groups): Unifies pinned apps and running app groups into a consistent tile list.
  - reorder(pins, from_idx, to_idx): Pure list reordering helper.
  - pin(pins, tile): Pure helper adding a tile to pinned list without duplicates.
  - unpin(pins, key): Pure helper removing a pinned item by path key.
  - drag_target_index(tile_centers_x, mouse_x): Calculates target slot index for drag operations.
  - launch(path): Launches not-running pinned applications.
  - draw_tile(p, rect, tile, pixmap, hover_t, press_scale, dot_count): Renders a 46x46 dark glass tile.
  - draw_label_bubble(p, anchor_center_top, text): Renders dark glass tooltip bubble above tile.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import uwp
from PySide6.QtCore import QFileInfo, QPointF, QProcess, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

import theme
import winapi

# ==============================================================================
# 1. GEOMETRY & DIMENSION TOKENS (UI Spec v1 Sec 4.2: cell 42x44, icon 28, gap 6)
# ==============================================================================

TILE_WIDTH: float = theme.TILE_WIDTH
TILE_HEIGHT: float = theme.TILE_HEIGHT
TILE: float = theme.TILE_WIDTH
ICON: float = theme.ICON_SIZE
TILE_SIZE: float = theme.TILE_WIDTH
ICON_SIZE: float = theme.ICON_SIZE
APP_ICON_RENDER: float = theme.ICON_SIZE
TILE_RADIUS: float = theme.R_TILE_APP
GAP: float = theme.TILE_GAP  # 42 + 6 = 48 px pitch
BORDER_WIDTH: float = 1.0

# Bubble tooltip tokens
BUBBLE_RADIUS: float = theme.R_BUTTON
BUBBLE_PAD_V: float = theme.SPACE_6
BUBBLE_PAD_H: float = 10.0
BUBBLE_FONT_SIZE: float = theme.TYPE_CAPTION[0]
BUBBLE_GAP: float = theme.SPACE_6

# Indicator tokens (bottom pill 14x3, inactive dot 4x4, multi-window gap 3px)
INDICATOR_ACTIVE_W: float = theme.INDICATOR_ACTIVE_W
INDICATOR_ACTIVE_H: float = theme.INDICATOR_ACTIVE_H
INDICATOR_ACTIVE_R: float = theme.INDICATOR_ACTIVE_R
INDICATOR_DOT_SIZE: float = theme.INDICATOR_DOT_SIZE
INDICATOR_DOT_SPACING: float = 3.0
INDICATOR_GAP: float = 2.0

# ==============================================================================
# 2. COLOR & MATERIAL TOKENS (Bound to theme.py)
# ==============================================================================

COLOR_TILE_DARK_BASE: QColor = QColor(theme.BG_BAR_FALLBACK)
COLOR_TILE_FILL_BASE: QColor = QColor(255, 255, 255, 0x12)
COLOR_TILE_FILL_HOVER: QColor = QColor(theme.BG_SURFACE_HOVER)
COLOR_TILE_BORDER: QColor = QColor(theme.BORDER_CARD)
COLOR_TILE_BORDER_HOVER: QColor = QColor(theme.BORDER_HAIRLINE)

COLOR_BUBBLE_BG: QColor = QColor(theme.BG_PANEL.red(), theme.BG_PANEL.green(), theme.BG_PANEL.blue(), int(255 * 0.94))
COLOR_BUBBLE_BORDER: QColor = QColor(theme.BORDER_HAIRLINE)

# Cached static pens & brushes to eliminate allocation churn in paintEvent
_PEN_NO_PEN: Qt.PenStyle = Qt.PenStyle.NoPen
_BRUSH_NO_BRUSH: Qt.BrushStyle = Qt.BrushStyle.NoBrush

_PEN_ACTIVE_BORDER: QPen = QPen(theme.BORDER_CARD, 0.8)
_PEN_HOVER_BORDER: QPen = QPen(theme.BORDER_CARD, 0.8)
_PEN_INDICATOR_PILL_GLOW: QPen = QPen(QColor(255, 255, 255, 45), 0.6)
_PEN_BADGE_BORDER: QPen = QPen(theme.BG_BAR_FALLBACK, 1.0)
_PEN_BUBBLE_BORDER: QPen = QPen(COLOR_BUBBLE_BORDER, 1.0)

_COLOR_WHITE: QColor = QColor(theme.TEXT_PRIMARY)
_COLOR_ACTIVE_FILL: QColor = QColor(255, 255, 255, 0x12)
_COLOR_HOVER_FILL: QColor = QColor(theme.BG_SURFACE_HOVER)
_COLOR_FALLBACK_BG: QColor = QColor(theme.BG_SURFACE_ELEVATED)
_COLOR_BADGE_DL: QColor = QColor(theme.ACCENT_PRIMARY)
_COLOR_BADGE_MSG: QColor = QColor(theme.STATUS_DANGER)
_COLOR_PILL_FILL: QColor = QColor(theme.ACCENT_PRIMARY)
_COLOR_DOT_FILL: QColor = QColor(255, 255, 255, 0xCC)

_BRUSH_ACTIVE_FILL: QBrush = QBrush(_COLOR_ACTIVE_FILL)
_BRUSH_HOVER_FILL: QBrush = QBrush(_COLOR_HOVER_FILL)
_BRUSH_FALLBACK_ICON: QBrush = QBrush(_COLOR_FALLBACK_BG)
_BRUSH_PILL_FILL: QBrush = QBrush(_COLOR_PILL_FILL)
_BRUSH_DOT_FILL: QBrush = QBrush(_COLOR_DOT_FILL)

_FONT_FALLBACK: Optional[QFont] = None
_BADGE_FONT: Optional[QFont] = None
_BADGE_FM: Optional[QFontMetricsF] = None
_BADGE_WIDTH_CACHE: Dict[str, float] = {}
_BADGE_WIDTH_CACHE_MAX: int = 128

_BUBBLE_FONT: Optional[QFont] = None
_BUBBLE_FM: Optional[QFontMetricsF] = None
_BUBBLE_HEIGHT: Optional[float] = None
_BUBBLE_WIDTH_CACHE: Dict[str, float] = {}
_BUBBLE_WIDTH_CACHE_MAX: int = 128


def _get_badge_font() -> QFont:
    global _BADGE_FONT
    if _BADGE_FONT is None:
        _BADGE_FONT = theme.make_font(theme.FONT_MIN_PX, QFont.Weight.Bold, tabular=True)
    return _BADGE_FONT


def _get_badge_fm() -> QFontMetricsF:
    global _BADGE_FM
    if _BADGE_FM is None:
        _BADGE_FM = QFontMetricsF(_get_badge_font())
    return _BADGE_FM


def _badge_text_width(text: str) -> float:
    w = _BADGE_WIDTH_CACHE.get(text)
    if w is None:
        w = _get_badge_fm().horizontalAdvance(text)
        if len(_BADGE_WIDTH_CACHE) >= _BADGE_WIDTH_CACHE_MAX:
            _BADGE_WIDTH_CACHE.pop(next(iter(_BADGE_WIDTH_CACHE)))
        _BADGE_WIDTH_CACHE[text] = w
    return w


def _get_bubble_font() -> QFont:
    global _BUBBLE_FONT
    if _BUBBLE_FONT is None:
        _BUBBLE_FONT = theme.make_font(BUBBLE_FONT_SIZE, QFont.Weight.Medium)
    return _BUBBLE_FONT


def _get_bubble_fm() -> QFontMetricsF:
    global _BUBBLE_FM, _BUBBLE_HEIGHT
    if _BUBBLE_FM is None:
        _BUBBLE_FM = QFontMetricsF(_get_bubble_font())
        _BUBBLE_HEIGHT = _BUBBLE_FM.height()
    return _BUBBLE_FM


def _bubble_text_width(text: str) -> float:
    w = _BUBBLE_WIDTH_CACHE.get(text)
    if w is None:
        w = _get_bubble_fm().horizontalAdvance(text)
        if len(_BUBBLE_WIDTH_CACHE) >= _BUBBLE_WIDTH_CACHE_MAX:
            _BUBBLE_WIDTH_CACHE.pop(next(iter(_BUBBLE_WIDTH_CACHE)))
        _BUBBLE_WIDTH_CACHE[text] = w
    return w


def _get_fallback_font() -> QFont:
    global _FONT_FALLBACK
    if _FONT_FALLBACK is None:
        _FONT_FALLBACK = theme.make_font(12.0, QFont.Weight.Bold)
    return _FONT_FALLBACK


# ==============================================================================
# 3. INTERNAL HELPERS
# ==============================================================================


def _norm_key(path: str) -> str:
    """Normalize file path for robust case-insensitive matching."""
    if not path:
        return ""
    return os.path.normcase(os.path.normpath(path))


# ==============================================================================
# 4. PIN MODEL HELPERS
# ==============================================================================


def load_default_pins() -> List[Dict[str, str]]:
    """Resolve default pinned applications from Windows TaskBar shortcuts folder.

    Scans %APPDATA%/Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar/*.lnk
    and resolves target path with QFileInfo(lnk).symLinkTarget().
    File Explorer.lnk typically resolves empty in Windows, so it is mapped to
    C:/Windows/explorer.exe.

    Returns:
        list of dicts [{'path': str, 'name': str}]
    """
    taskbar_dir = os.path.expandvars(
        r"%APPDATA%\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"
    )
    pins: List[Dict[str, str]] = []
    if not os.path.isdir(taskbar_dir):
        return pins

    import glob

    pattern = os.path.join(taskbar_dir, "*.lnk")
    seen_keys: set[str] = set()

    for lnk in sorted(glob.glob(pattern)):
        fi = QFileInfo(lnk)
        target = fi.symLinkTarget()
        name = fi.baseName()

        if not target:
            # File Explorer resolves empty on Windows TaskBar shortcut
            base_low = name.lower()
            fn_low = fi.fileName().lower()
            if "explorer" in base_low or "explorer" in fn_low or "gezgin" in base_low:
                windir = os.environ.get("WINDIR", "C:\\Windows")
                target = os.path.join(windir, "explorer.exe")

        if target:
            norm_target = os.path.normpath(target)
            k = _norm_key(norm_target)
            if k not in seen_keys:
                seen_keys.add(k)
                pins.append({"path": norm_target, "name": name})

    return pins


def merge_tiles(
    pins: List[Dict[str, str]],
    groups: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Merge pinned apps and running app groups into unified tile list.

    Pinned apps appear first in their defined pin order, with running state
    filled in if the application is currently open. Running apps that
    are not pinned follow in their original group order.
    Path matching is case-insensitive.

    Returns:
        list of tile dicts:
            {
                'key': str (lowercased exe path),
                'exe': str,
                'name': str,
                'pinned': bool,
                'running': bool,
                'active': bool,
                'hwnds': list[int],
                'count': int,
            }
    """
    running_by_key: Dict[str, Dict[str, Any]] = {}
    for g in groups:
        exe = g.get("exe") or ""
        k = _norm_key(exe)
        if k and k not in running_by_key:
            running_by_key[k] = g

    tiles: List[Dict[str, Any]] = []
    claimed_keys: set[str] = set()
    seen_pin_keys: set[str] = set()

    # 1. Pinned apps in pin order
    for p in pins:
        p_path = p.get("path") or p.get("exe") or ""
        p_key = _norm_key(p_path)
        if not p_key or p_key in seen_pin_keys:
            continue
        seen_pin_keys.add(p_key)

        matched_grp = running_by_key.get(p_key)
        if matched_grp is not None:
            claimed_keys.add(p_key)
            name = p.get("name") or matched_grp.get("name") or ""
            if not name:
                name = winapi.get_app_name(matched_grp.get("exe") or p_path)
            tiles.append({
                "key": p_key,
                "exe": matched_grp.get("exe") or p_path,
                "name": name,
                "pinned": True,
                "running": True,
                "active": bool(matched_grp.get("active", False)),
                "hwnds": list(matched_grp.get("hwnds", [])),
                "count": int(matched_grp.get("count", len(matched_grp.get("hwnds", [])))),
            })
        else:
            name = p.get("name") or ""
            if not name:
                name = winapi.get_app_name(p_path)
            tiles.append({
                "key": p_key,
                "exe": p_path,
                "name": name,
                "pinned": True,
                "running": False,
                "active": False,
                "hwnds": [],
                "count": 0,
            })

    # 2. Running unpinned apps in their original group order
    for g in groups:
        exe = g.get("exe") or ""
        k = _norm_key(exe)
        if not k or k in claimed_keys:
            continue
        claimed_keys.add(k)
        name = g.get("name") or ""
        if not name:
            name = winapi.get_app_name(exe)
        tiles.append({
            "key": k,
            "exe": exe,
            "name": name,
            "pinned": False,
            "running": True,
            "active": bool(g.get("active", False)),
            "hwnds": list(g.get("hwnds", [])),
            "count": int(g.get("count", len(g.get("hwnds", [])))),
        })

    return tiles


def reorder(pins: List[Dict[str, str]], from_idx: int, to_idx: int) -> List[Dict[str, str]]:
    """Pure reordering helper: returns a new list with element moved from from_idx to to_idx."""
    if not pins:
        return []
    res = list(pins)
    n = len(res)
    if 0 <= from_idx < n and 0 <= to_idx < n:
        item = res.pop(from_idx)
        res.insert(to_idx, item)
    return res


def pin(pins: List[Dict[str, str]], tile: Dict[str, Any]) -> List[Dict[str, str]]:
    """Pure helper: returns new pins list with tile added if not already pinned."""
    path = tile.get("path") or tile.get("exe") or ""
    k = _norm_key(path)
    if not k:
        return list(pins)

    # Check if already present
    for p in pins:
        pk = _norm_key(p.get("path") or p.get("exe") or "")
        if pk == k:
            return list(pins)

    name = tile.get("name") or ""
    if not name:
        name = winapi.get_app_name(path)

    new_pin = {"path": path, "name": name}
    return list(pins) + [new_pin]


def unpin(pins: List[Dict[str, str]], key: str) -> List[Dict[str, str]]:
    """Pure helper: returns new pins list with item matching key removed."""
    target_k = _norm_key(key)
    if not target_k:
        return list(pins)
    return [
        p for p in pins
        if _norm_key(p.get("path") or p.get("exe") or "") != target_k
    ]


def drag_target_index(tile_centers_x: List[float], mouse_x: float) -> int:
    """Calculate the target tile slot index for drag operations given centers and mouse x."""
    if not tile_centers_x:
        return 0
    best_idx = 0
    best_dist = abs(tile_centers_x[0] - mouse_x)
    for i in range(1, len(tile_centers_x)):
        d = abs(tile_centers_x[i] - mouse_x)
        if d < best_dist:
            best_dist = d
            best_idx = i
    return best_idx


def launch(path: str, args: Optional[List[str]] = None) -> bool:
    """Launch application at path (Store apps via their AUMID, others via shell/QProcess)."""
    if not path:
        return False
    if uwp.is_uwp_path(path):
        # WindowsApps exe'leri doğrudan çalıştırılamaz; paket kimliğiyle açılır
        return uwp.launch(path)
    if args:
        try:
            return QProcess.startDetached(path, args)
        except Exception:
            pass
    url = QUrl.fromLocalFile(path)
    return QDesktopServices.openUrl(url)


# ==============================================================================
# 5. DRAWING PRIMITIVES
# ==============================================================================

_OPTICAL_SIZE_CACHE: Dict[int, Tuple[float, float]] = {}
_OPTICAL_SIZE_CACHE_MAX: int = 128

_FULL_BLEED_CACHE: Dict[int, bool] = {}
_FULL_BLEED_CACHE_MAX: int = 128

# Note: theme.draw_icon_crisp already caches scaled icons with (cacheKey, pw, ph) in theme._ICON_CACHE.
# We share theme._ICON_CACHE directly to avoid a duplicate secondary cache.
_SCALED_ICON_CACHE: Dict[Tuple[int, int, int], QPixmap] = theme._ICON_CACHE

_DOMINANT_COLOR_CACHE: Dict[int, Optional[QColor]] = {}
_DOMINANT_COLOR_CACHE_MAX: int = 128


def get_scaled_icon(
    pixmap: Optional[QPixmap],
    target_w: float,
    target_h: float,
    dpr: float = 1.0,
) -> Optional[QPixmap]:
    """Retrieve or compute a crisp DPR-aware scaled pixmap backed by theme._ICON_CACHE."""
    if pixmap is None or pixmap.isNull():
        return None
    pw = max(1, int(round(target_w * dpr)))
    ph = max(1, int(round(target_h * dpr)))
    key = (pixmap.cacheKey(), pw, ph)
    cached = theme._ICON_CACHE.get(key)
    if cached is not None:
        return cached

    if pixmap.width() > pw or pixmap.height() > ph:
        scaled = pixmap.scaled(
            QSize(pw, ph),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
    else:
        scaled = pixmap

    theme._ICON_CACHE[key] = scaled
    return scaled


def _dominant_color(pixmap: Optional[QPixmap]) -> Optional[QColor]:
    """Extract dominant vibrant color from application icon for active ambient / indicator accents."""
    if pixmap is None or pixmap.isNull():
        return None
    key = pixmap.cacheKey()
    cached = _DOMINANT_COLOR_CACHE.get(key)
    if cached is not None:
        return cached

    try:
        img = pixmap.toImage()
        if img.isNull() or img.width() <= 0 or img.height() <= 0:
            _DOMINANT_COLOR_CACHE[key] = None
            return None
        small = img.scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        r_sum = g_sum = b_sum = w_sum = 0.0
        for y in range(small.height()):
            for x in range(small.width()):
                c = small.pixelColor(x, y)
                if c.alpha() < 30:
                    continue
                h, s, v, _ = c.getHsvF()
                if v < 0.15 or v > 0.98:
                    continue
                w = (s + 0.2) * v * (c.alpha() / 255.0)
                r_sum += c.red() * w
                g_sum += c.green() * w
                b_sum += c.blue() * w
                w_sum += w
        if w_sum > 0.5:
            res = QColor(int(r_sum / w_sum), int(g_sum / w_sum), int(b_sum / w_sum))
        else:
            res = None
    except Exception:
        res = None

    if len(_DOMINANT_COLOR_CACHE) >= _DOMINANT_COLOR_CACHE_MAX:
        _DOMINANT_COLOR_CACHE.pop(next(iter(_DOMINANT_COLOR_CACHE)))
    _DOMINANT_COLOR_CACHE[key] = res
    return res


dominant_color = _dominant_color


def _is_full_bleed_square(pixmap: Optional[QPixmap]) -> bool:
    """Tam kare ve dolu (fill_ratio > 0.82) ikonları tespit eder.
    Böylece çizim sırasında pürüzsüz yuvarlatılmış kare maskesi (radius = 7.0px) uygulanabilir.
    """
    if pixmap is None or pixmap.isNull():
        return False
    key = pixmap.cacheKey()
    cached = _FULL_BLEED_CACHE.get(key)
    if cached is not None:
        return cached

    pw, ph = pixmap.width(), pixmap.height()
    if pw <= 0 or ph <= 0:
        return False

    try:
        img = pixmap.toImage()
        step = max(1, min(pw, ph) // 32)
        min_x, max_x = pw, -1
        min_y, max_y = ph, -1
        filled = 0

        for y in range(0, ph, step):
            for x in range(0, pw, step):
                if img.pixelColor(x, y).alpha() > 25:
                    filled += 1
                    if x < min_x: min_x = x
                    if x > max_x: max_x = x
                    if y < min_y: min_y = y
                    if y > max_y: max_y = y

        if max_x < min_x or max_y < min_y:
            res = False
        else:
            cw = max_x - min_x + 1
            ch = max_y - min_y + 1
            aspect = cw / max(1, ch)
            bbox_samples = ((cw // step) + 1) * ((ch // step) + 1)
            fill_ratio = filled / max(1, bbox_samples)
            res = bool(0.88 <= aspect <= 1.12 and fill_ratio > 0.82)
    except Exception:
        res = False

    if len(_FULL_BLEED_CACHE) >= _FULL_BLEED_CACHE_MAX:
        _FULL_BLEED_CACHE.pop(next(iter(_FULL_BLEED_CACHE)))
    _FULL_BLEED_CACHE[key] = res
    return res


def _optical_icon_size(pixmap: Optional[QPixmap], base_size: float = 32.0) -> Tuple[float, float]:
    """Hesaplanan optik boyut: Katı kare/squircle ikonlar (Hermes, Anime, fill_ratio > 0.82)
    dairesel ikonlara (Chrome) göre optik alanda daha baskındır.
    Bu nedenle katı kareler 28x28px, dairesel ikonlar 30x30px,
    ve yatay klasör ikonları milimetrik olarak dengelenir."""
    if pixmap is None or pixmap.isNull():
        return (base_size, base_size)
    key = pixmap.cacheKey()
    cached = _OPTICAL_SIZE_CACHE.get(key)
    if cached is not None:
        return cached

    pw, ph = pixmap.width(), pixmap.height()
    if pw <= 0 or ph <= 0:
        return (base_size, base_size)

    try:
        img = pixmap.toImage()
        step = max(1, min(pw, ph) // 32)
        min_x, max_x = pw, -1
        min_y, max_y = ph, -1
        filled = 0

        for y in range(0, ph, step):
            for x in range(0, pw, step):
                if img.pixelColor(x, y).alpha() > 25:
                    filled += 1
                    if x < min_x: min_x = x
                    if x > max_x: max_x = x
                    if y < min_y: min_y = y
                    if y > max_y: max_y = y

        if max_x < min_x or max_y < min_y:
            res = (base_size, base_size)
        else:
            cw = max_x - min_x + 1
            ch = max_y - min_y + 1
            aspect = cw / max(1, ch)
            bbox_samples = ((cw // step) + 1) * ((ch // step) + 1)
            fill_ratio = filled / max(1, bbox_samples)

            is_fb = bool(0.88 <= aspect <= 1.12 and fill_ratio > 0.82)
            _FULL_BLEED_CACHE[key] = is_fb

            if is_fb:
                # Tam kare ve dolu ikonlar (Hermes, Anime) -> 28x28px
                target = round(base_size * (28.0 / 32.0))
                res = (float(target), float(target))
            elif 0.88 <= aspect <= 1.12:
                # Dairesel veya yumuşak kareler (Chrome fill_ratio ~ 0.78) -> 30x30px
                target = round(base_size * (30.0 / 32.0))
                res = (float(target), float(target))
            elif aspect > 1.12:
                # Yatay / Klasör ikonları (Explorer aspect ~ 1.15)
                target_h = round(min(base_size, base_size / aspect), 1)
                res = (base_size, target_h)
            elif aspect < 0.88:
                # Dikey ikonlar
                target_w = round(min(base_size, base_size * aspect), 1)
                res = (target_w, base_size)
            else:
                res = (base_size, base_size)
    except Exception:
        res = (base_size, base_size)

    if len(_OPTICAL_SIZE_CACHE) >= _OPTICAL_SIZE_CACHE_MAX:
        _OPTICAL_SIZE_CACHE.pop(next(iter(_OPTICAL_SIZE_CACHE)))
    _OPTICAL_SIZE_CACHE[key] = res
    return res


def app_badge_rect(center: QPointF, text: str) -> QRectF:
    """Detached badge anchored at top-right of the 28px app icon."""
    return theme.chip_rect(center, text)


# Geçici görsel seçenek seçici (yalnızca petrol önizleme/kanıt amaçlı; varsayılan şimdiki görünüm).
# Değerler: "default" | "A" (Win11 tarzı) | "B" (sadece alt çizgi) | "C" (nane karo, büyük ikon + dar ara).
PETROL_ICON_STYLE: str = "C"  # patron seçimi (26 Kas 2026)


def draw_tile(
    p: QPainter,
    rect: QRectF,
    tile: Dict[str, Any],
    pixmap: QPixmap,
    hover_t: float = 0.0,
    press_scale: float = 1.0,
    dot_count: Optional[int] = None,
    indicator_y: Optional[float] = None,
    launch_phase: Optional[float] = None,
    flash_phase: Optional[float] = None,
    badge: Optional[Union[str, int]] = None,
    icon_scale: Optional[float] = None,
    icon_lift: Optional[float] = None,
    icon_style: Optional[str] = None,
) -> None:
    """Draw a 42x44 cell application tile with 28px icon and bottom pill/dot indicator."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)

    eff_hover = max(0.0, min(1.0, hover_t))

    cx = rect.center().x()
    cy = rect.center().y()

    is_running = bool(tile.get("running", False)) or (dot_count is not None and dot_count > 0)
    is_active = bool(tile.get("active", False))
    seramik = theme.is_seramik()

    if seramik:
        # Seramik ailesi uygulama karosu (60px Normal ölçeği: 43x43 aktif karo, 32px ikon, 18x3.5 aktif çizgi, 6px nokta;
        # Kompakt 52px ve Geniş 68px modlarına rect.height() / 52.0 ile orantılı uyarlanır).
        bt = theme.active_bar_theme() if theme.is_seramik() else "seramik"
        eff_style = (icon_style if icon_style is not None else PETROL_ICON_STYLE) if bt == "petrol" else "default"
        ser_scale = max(0.84, min(1.15, rect.height() / 52.0))
        if bt == "petrol":
            ser_scale = rect.height() / 52.0
        if eff_style == "A":
            tile_r_ser = 9.0 * ser_scale
        else:
            tile_r_ser = (12.0 if bt == "petrol" else float(theme.SERAMIK_METRICS["app_active_radius"])) * ser_scale
        base_box_sz = (45.0 if eff_style == "C" else float(theme.SERAMIK_METRICS["app_tile_size"]) - 2.0)
        box_pad_v = 6.0 if eff_style == "C" else (9.0 if rect.height() >= 50.0 else 7.0)
        box_sz = min(
            round(base_box_sz * ser_scale, 1),
            rect.width() - (1.0 if eff_style == "C" else 2.0),
            rect.height() - box_pad_v,
        )
        # Aktif karo + alt gösterge grubunu 60px barda Şerit düğmesi ve medya kartıyla dikey dengele
        box_top = rect.top() + max(0.5, (rect.height() - box_sz - 5.0) / 2.0)
        box_rect = QRectF(cx - box_sz / 2.0, box_top, box_sz, box_sz)
        icon_cy = box_rect.center().y()
        if flash_phase is not None and flash_phase > 0.0:
            flash_alpha = int(255 * 0.40 * max(0.0, min(1.0, flash_phase)))
            p.fillPath(theme.rounded_path(box_rect, tile_r_ser), QColor(242, 100, 48, flash_alpha))
            p.setPen(QPen(QColor(224, 122, 34, int(255 * 0.80 * flash_phase)), 1.2))
            p.drawPath(theme.rounded_path(box_rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, tile_r_ser - 0.5)))
        elif is_active and is_running:
            if eff_style == "A":
                # (A) Win11 tarzı: hafif şeffaf gri karo + ince çerçeve
                p.fillPath(theme.rounded_path(box_rect, tile_r_ser), QColor(232, 244, 241, 34))
                p.setPen(QPen(QColor(232, 244, 241, 50), 1.0))
                p.setBrush(_BRUSH_NO_BRUSH)
                p.drawPath(theme.rounded_path(box_rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, tile_r_ser - 0.5)))
            elif eff_style == "B":
                # (B) Sadece alt çizgi: karo yok
                pass
            else:
                active_bg = theme.color("APP_ACTIVE_BG", bt)
                active_bar_c = theme.color("APP_ACTIVE_BAR", bt)
                p.fillPath(theme.rounded_path(box_rect, tile_r_ser), active_bg)
                p.setPen(QPen(QColor(active_bar_c.red(), active_bar_c.green(), active_bar_c.blue(), 80), 1.0))
                p.setBrush(_BRUSH_NO_BRUSH)
                p.drawPath(theme.rounded_path(box_rect.adjusted(0.5, 0.5, -0.5, -0.5), max(0.0, tile_r_ser - 0.5)))
        elif eff_hover > 0.0:
            base_hov = theme.color("BG_SURFACE_HOVER", bt)
            hover_bg = QColor(base_hov.red(), base_hov.green(), base_hov.blue(), int(round(base_hov.alpha() * eff_hover)))
            p.fillPath(theme.rounded_path(box_rect, tile_r_ser), hover_bg)

        p.save()
        if launch_phase is not None:
            p.setOpacity(0.55)
        lift_y = theme.HOVER_LIFT_Y * eff_hover if icon_lift is None else icon_lift
        scale_hover = 1.0 + 0.08 * eff_hover if icon_scale is None else icon_scale
        tot_scale = press_scale * scale_hover
        p.translate(cx, icon_cy + lift_y)
        if tot_scale != 1.0:
            p.scale(tot_scale, tot_scale)
        p.translate(-cx, -(icon_cy + lift_y))

        if eff_style == "C":
            icon_target = round(36.5 * ser_scale, 1)
            icon_inset = 5.0
        elif eff_style == "B":
            icon_target = round(33.0 * ser_scale, 1)
            icon_inset = 8.0
        else:
            icon_target = round(float(theme.SERAMIK_METRICS["app_icon_size"]) * ser_scale, 1)
            icon_inset = 10.0
        base_icon_sz = min(icon_target, max(20.0, box_sz - icon_inset))
        is_full_bleed = _is_full_bleed_square(pixmap)
        target_render = max(20.0, base_icon_sz - 1.0) if is_full_bleed else base_icon_sz
        opt_w, opt_h = _optical_icon_size(pixmap, target_render)
        normalization = target_render / max(opt_w, opt_h, 1.0)
        opt_w, opt_h = opt_w * normalization, opt_h * normalization
        icon_rect = QRectF(cx - opt_w / 2.0, icon_cy + lift_y - opt_h / 2.0, opt_w, opt_h)
        if pixmap is not None and not pixmap.isNull():
            if is_full_bleed:
                p.save()
                p.setClipPath(theme.rounded_path(icon_rect, theme.R_ICON_CLIP), Qt.IntersectClip)
                theme.draw_icon_crisp(p, pixmap, icon_rect)
                p.restore()
            else:
                theme.draw_icon_crisp(p, pixmap, icon_rect)
        else:
            fb_rect = QRectF(cx - target_render / 2.0, icon_cy + lift_y - target_render / 2.0, target_render, target_render)
            p.fillPath(theme.rounded_path(fb_rect, 7.0), theme.color("BG_SURFACE_ELEVATED", bt))
            p.setFont(_get_fallback_font())
            p.setPen(theme.color("TEXT_PRIMARY", bt))
            name_str = tile.get("name") or tile.get("exe") or "A"
            p.drawText(fb_rect, Qt.AlignCenter, name_str[:1].upper())
        p.restore()

        if badge is not None and str(badge).strip():
            badge_str = str(badge).strip()
            is_dl = badge_str.startswith("↓")
            theme.draw_chip(p, QPointF(cx, icon_cy), badge_str, theme.color("ACCENT_SECONDARY", bt) if is_dl else theme.color("NOTIF_DOT", bt))

        ind_y = rect.bottom() - 2.0
        if is_running:
            p.save()
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            if eff_style in ("A", "B"):
                if is_active:
                    bar_w = round((16.0 if eff_style == "A" else 26.0) * ser_scale, 1)
                    bar_h = round(3.0 * ser_scale, 2)
                    p.setBrush(theme.color("APP_ACTIVE_BAR", bt))
                    p.drawPath(theme.rounded_path(
                        QRectF(cx - bar_w / 2.0, ind_y - bar_h / 2.0, bar_w, bar_h),
                        bar_h / 2.0,
                    ))
                else:
                    line_w = round((7.5 if eff_style == "A" else 9.0) * ser_scale, 1)
                    line_h = round(2.6 * ser_scale, 2)
                    p.setBrush(QColor(232, 244, 241, 130))
                    p.drawPath(theme.rounded_path(
                        QRectF(cx - line_w / 2.0, ind_y - line_h / 2.0, line_w, line_h),
                        line_h / 2.0,
                    ))
            elif is_active:
                bar_w = round(float(theme.SERAMIK_METRICS["app_active_bar_w"]) * ser_scale, 1)
                bar_h = round(float(theme.SERAMIK_METRICS["app_active_bar_h"]) * ser_scale, 2)
                p.setBrush(theme.color("APP_ACTIVE_BAR", bt))
                p.drawPath(theme.rounded_path(
                    QRectF(cx - bar_w / 2.0, ind_y - bar_h / 2.0, bar_w, bar_h),
                    bar_h / 2.0,
                ))
            else:
                windows = int(dot_count) if dot_count is not None and dot_count > 0 else 1
                dot_d = round(float(theme.SERAMIK_METRICS["app_open_dot_size"]) * ser_scale, 1)
                dot_r = dot_d / 2.0
                p.setBrush(theme.color("APP_OPEN_DOT", bt))
                if windows >= 2:
                    dx = (dot_d + 2.8) / 2.0
                    p.drawEllipse(QPointF(cx - dx, ind_y), dot_r, dot_r)
                    p.drawEllipse(QPointF(cx + dx, ind_y), dot_r, dot_r)
                else:
                    p.drawEllipse(QPointF(cx, ind_y), dot_r, dot_r)
            p.restore()
        elif launch_phase is not None:
            p.save()
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            dot_col = theme.color("APP_OPEN_DOT", bt)
            dot_col.setAlpha(int(220 * max(0.0, min(1.0, launch_phase))))
            p.setBrush(dot_col)
            dot_r_l = max(2.2, float(theme.SERAMIK_METRICS["app_open_dot_size"]) * ser_scale / 2.0)
            p.drawEllipse(QPointF(cx, ind_y), dot_r_l, dot_r_l)
            p.restore()

        p.restore()
        return

    # Resting inactive tiles are transparent; focused active gets subtle #FFFFFF12, hover/flash get backing.
    if flash_phase is not None and flash_phase > 0.0:
        flash_alpha = int(255 * 0.35 * max(0.0, min(1.0, flash_phase)))
        tile_path = theme.rounded_path(rect, TILE_RADIUS)
        p.fillPath(tile_path, QColor(255, 140, 0, flash_alpha))
        p.setPen(QPen(QColor(255, 160, 20, int(255 * 0.70 * flash_phase)), 1.2))
        p.drawPath(tile_path)
    elif eff_hover > 0.0:
        base_hov = theme.color("BG_SURFACE_HOVER")
        hover_bg = QColor(base_hov.red(), base_hov.green(), base_hov.blue(), int(round(base_hov.alpha() * eff_hover)))
        tile_path = theme.rounded_path(rect, TILE_RADIUS)
        p.fillPath(tile_path, hover_bg)
        b_col = theme.color("BORDER_CARD")
        p.setPen(QPen(QColor(b_col.red(), b_col.green(), b_col.blue(), int(round(b_col.alpha() * eff_hover))), 0.8))
        p.setBrush(_BRUSH_NO_BRUSH)
        p.drawPath(theme.rounded_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), TILE_RADIUS - 0.5))
    elif is_active and is_running:
        p.fillPath(theme.rounded_path(rect, TILE_RADIUS), _COLOR_ACTIVE_FILL)

    # Draw icon with lift and scale
    p.save()
    if launch_phase is not None:  # v24: açılıyor, ikon soluk
        p.setOpacity(0.55)
    lift_y = theme.HOVER_LIFT_Y * eff_hover if icon_lift is None else icon_lift
    scale_hover = 1.0 + 0.12 * eff_hover if icon_scale is None else icon_scale
    tot_scale = press_scale * scale_hover

    p.translate(cx, cy + lift_y)
    if tot_scale != 1.0:
        p.scale(tot_scale, tot_scale)
    p.translate(-cx, -(cy + lift_y))

    base_icon_sz = min(APP_ICON_RENDER, max(22.0, rect.height() - 14.0))
    is_full_bleed = _is_full_bleed_square(pixmap)
    target_render = max(20.0, base_icon_sz - 2.0) if is_full_bleed else base_icon_sz
    opt_w, opt_h = _optical_icon_size(pixmap, target_render)
    normalization = target_render / max(opt_w, opt_h, 1.0)
    opt_w, opt_h = opt_w * normalization, opt_h * normalization
    icon_rect = QRectF(
        cx - opt_w / 2.0,
        cy + lift_y - opt_h / 2.0,
        opt_w,
        opt_h,
    )
    if pixmap is not None and not pixmap.isNull():
        if is_full_bleed:
            p.save()
            clip_path = theme.rounded_path(icon_rect, theme.R_ICON_CLIP)
            p.setClipPath(clip_path, Qt.IntersectClip)
            theme.draw_icon_crisp(p, pixmap, icon_rect)
            p.restore()
        else:
            theme.draw_icon_crisp(p, pixmap, icon_rect)
    else:
        fb_rect = QRectF(cx - target_render / 2, cy + lift_y - target_render / 2, target_render, target_render)
        fb_path = theme.rounded_path(fb_rect, theme.R_CONTROL)
        p.fillPath(fb_path, _BRUSH_FALLBACK_ICON)
        p.setFont(_get_fallback_font())
        p.setPen(_COLOR_WHITE)
        name_str = tile.get("name") or tile.get("exe") or "A"
        p.drawText(fb_rect, Qt.AlignCenter, name_str[:1].upper())

    p.restore()

    # 4.5. Notification badge: detached dark chip, min 10px font
    if badge is not None and str(badge).strip():
        badge_str = str(badge).strip()
        is_dl = badge_str.startswith("↓")
        theme.draw_chip(p, QPointF(cx, cy), badge_str, theme.color("ACCENT_PRIMARY") if is_dl else theme.color("STATUS_DANGER"))

    # 5. Unified bottom state indicator (Spec 4.2) for both Dark and Graphite themes
    ind_y = rect.bottom() - 2.5
    if is_running:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if is_active:
            pill_col = theme.color("ACCENT_PRIMARY")
            p.setBrush(pill_col)
            p.drawPath(theme.rounded_path(
                QRectF(cx - INDICATOR_ACTIVE_W / 2.0, ind_y - INDICATOR_ACTIVE_H / 2.0,
                       INDICATOR_ACTIVE_W, INDICATOR_ACTIVE_H),
                INDICATOR_ACTIVE_R,
            ))
        else:
            windows = int(dot_count) if dot_count is not None and dot_count > 0 else 1
            dot_r = INDICATOR_DOT_SIZE / 2.0
            p.setBrush(_COLOR_DOT_FILL)
            if windows >= 2:
                dx = (INDICATOR_DOT_SIZE + INDICATOR_DOT_SPACING) / 2.0
                p.drawEllipse(QPointF(cx - dx, ind_y), dot_r, dot_r)
                p.drawEllipse(QPointF(cx + dx, ind_y), dot_r, dot_r)
            else:
                p.drawEllipse(QPointF(cx, ind_y), dot_r, dot_r)
        p.restore()
    elif launch_phase is not None:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        dot_r = INDICATOR_DOT_SIZE / 2.0
        p.setBrush(QColor(255, 255, 255, int(220 * max(0.0, min(1.0, launch_phase)))))
        p.drawEllipse(QPointF(cx, ind_y), dot_r, dot_r)
        p.restore()

    p.restore()


def draw_label_bubble(
    p: QPainter,
    anchor_center_top: Union[QPointF, Tuple[float, float]],
    text: str,
    gap: float = BUBBLE_GAP,
    opacity: float = 1.0,
) -> QRectF:
    """Draw a dark glass tooltip bubble with app name above the tile.

    Specifications:
      - 11px Segoe UI font
      - Padding: 6px vertical x 10px horizontal
      - Radius: 8px
      - Dark glass background with subtle 1px border
      - Positioned above anchor_center_top
    """
    if not text:
        return QRectF()

    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)

    eff_op = max(0.0, min(1.0, opacity))
    if eff_op <= 0.0:
        p.restore()
        return QRectF()

    if eff_op < 1.0:
        p.setOpacity(eff_op)

    font = _get_bubble_font()
    text_w = _bubble_text_width(text)
    text_h = _BUBBLE_HEIGHT if _BUBBLE_HEIGHT is not None else _get_bubble_fm().height()

    bubble_w = text_w + 2.0 * BUBBLE_PAD_H
    bubble_h = text_h + 2.0 * BUBBLE_PAD_V

    if isinstance(anchor_center_top, tuple):
        ax = float(anchor_center_top[0])
        ay = float(anchor_center_top[1])
    else:
        ax = float(anchor_center_top.x())
        ay = float(anchor_center_top.y())

    bubble_x = ax - bubble_w / 2.0
    bubble_y = ay - gap - bubble_h
    bubble_rect = QRectF(bubble_x, bubble_y, bubble_w, bubble_h)

    # 1. Dark glass background
    path = theme.rounded_path(bubble_rect, BUBBLE_RADIUS)
    p.fillPath(path, COLOR_BUBBLE_BG)

    # 2. 1px outer stroke
    border_r = bubble_rect.adjusted(0.5, 0.5, -0.5, -0.5)
    p.setPen(_PEN_BUBBLE_BORDER)
    p.setBrush(_BRUSH_NO_BRUSH)
    p.drawPath(theme.rounded_path(border_r, max(0.0, BUBBLE_RADIUS - 0.5)))

    # 3. Label text
    p.setFont(font)
    p.setPen(theme.COLOR_TEXT_PRIMARY)
    p.drawText(bubble_rect, Qt.AlignCenter, text)

    p.restore()
    return bubble_rect
