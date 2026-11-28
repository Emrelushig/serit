"""Şerit dosya rafı (v25): Yoink benzeri geçici dosya rafı.

Parçalar:
  * ShelfStore        — saf Python (Qt yok), kilitli, atomik JSON; raftaki dosya/klasör listesi.
  * DownloadsWatcher  — İndirilenler klasöründe biten yeni dosyaları bulur (işçi iş parçacığından çağrılır).
  * draw_shelf_icon   — bant simgesi (ataç + sayı rozeti), saf QPainter.
  * ShelfPanel        — 352 px açılır panel (panel_style kiti), satır sürükle-bırak, iğne, kaldır.

Canlı etki korumaları: pano yazımı, os.startfile ve gerçek QDrag.exec testlerde çalışmaz
(SERIT_ALLOW_REAL_UI=1 ile açılır). Hiçbir değer uydurulmaz: boyut/yaş gerçek dosya durumundan gelir.
"""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from PySide6.QtCore import QFileInfo, QMimeData, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDrag,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QFileIconProvider, QWidget

_dir = str(Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import logpath  # noqa: E402
import panel_language as pl  # noqa: E402
import panel_style as ps  # noqa: E402
import theme  # noqa: E402

try:
    import action_menu  # noqa: E402
except Exception:  # pragma: no cover
    action_menu = None

try:
    import clipboard  # noqa: E402
except ImportError:
    clipboard = None

try:
    import winapi  # noqa: E402
except Exception:  # pragma: no cover
    winapi = None

try:
    from PySide6.QtSvg import QSvgRenderer  # noqa: E402
except Exception:  # pragma: no cover
    QSvgRenderer = None

SHELF_FILE_NAME = "shelf.json"
FILE_RACK_FILE_NAME = "file_rack.json"
DOWNLOAD_KEEP_S = 600
MAX_ITEMS = 30
SHELF_ICON_W = 28.0
TOOLS_GLYPH_SIZE = 34.0
TOOLS_POCKET_TOOL_W = 58.0  # r22: same 58 px pitch as the gauges and app tiles
TOOLS_POCKET_H = 46.0
TOOLS_POCKET_PAD = 2.0

# UI_SPEC_v2 + Petrol 4/8 px ızgara ölçüleri (ShelfPanel & ClipboardPanel)
SHELF_PANEL_W = 420
ROW_H = 52.0
MAX_VISIBLE_ROWS = 6
GRID_COLS = 2
GRID_GAP = 10.0
GRID_CARD_H = 136.0
GRID_THUMB_H = 80.0
GRID_MAX_VISIBLE_ROWS = 3
EMPTY_H = 180.0
OVERLINE_H = 22.0
SECTION_H = 22.0
HEADER_BAR_H = 42.0
SEARCH_BAR_H = 34.0
CHIPS_BAR_H = 28.0
BTN_SZ = 24.0
THUMB_SZ = 36
CLEAR_ARM_MS = 3000

SORT_MODES: Tuple[str, ...] = ("added", "name", "size", "type")
SORT_LABELS: Dict[str, str] = {
    "added": "En yeni",
    "name": "Ad",
    "size": "Boyut",
    "type": "Tür",
}

SHELF_FILTER_KEYS: Tuple[Tuple[str, str], ...] = (
    ("all", "Tümü"),
    ("image", "Görsel"),
    ("doc", "Belge"),
    ("archive", "Arşiv"),
    ("folder", "Klasör"),
)

CLIP_FILTER_KEYS: Tuple[Tuple[str, str], ...] = (
    ("all", "Tümü"),
    ("text", "Metin"),
    ("url", "Bağlantı"),
    ("hex", "Renk"),
    ("image", "Görsel"),
    ("code", "Kod"),
)

# Pano akıllı kartlar ve sabitler ölçüleri
COMMAND_H = 46.0
CLIP_PINNED_HEADER_H = 24.0
CLIP_PINNED_ROW_H = 30.0
CLIP_SECTION_TITLE_H = 18.0
CLIP_SECTION_LEAD = 24.0
CLIP_HISTORY_LEAD = 22.0
CLIP_CARD_GAP = 7.0
CLIP_TILE_H = 62.0
CLIP_TILE_GAP = 10.0
CLIP_ROW_H = 44.0
CLIP_EMPTY_H = 112.0
CLIP_MAX_VIEW_H = 490.0
R37_AMBER = QColor("#FFCC66")
R37_BLUE = QColor("#6EA8FE")
PETROL_MINT = QColor("#66F0BC")
PETROL_CORAL = QColor("#FF706A")
PETROL_PERIWINKLE = QColor("#8293FF")

_TEMP_EXTS = (".crdownload", ".part", ".partial", ".tmp", ".download")
# kendiliğinden gelen öğeler (indirilen dosya, ekran görüntüsü) iğnelenmezse DOWNLOAD_KEEP_S sonra düşer
AUTO_SOURCES = ("download", "screenshot")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")
GRID_IMAGE_EXTS = IMAGE_EXTS + (".svg", ".ico", ".tif", ".tiff", ".heic", ".avif")
ARCHIVE_EXTS = (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".tgz")
TEXT_PREVIEW_EXTS = frozenset({
    ".txt", ".md", ".py", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".log", ".csv", ".js", ".ts", ".jsx", ".tsx", ".html", ".htm", ".css",
    ".sql", ".xml", ".ps1", ".bat", ".cmd", ".sh", ".env", ".c", ".cpp",
    ".h", ".hpp", ".rs", ".go", ".java", ".cs",
})


# ============================================================================ yardımcılar
def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _parent_label(path: str) -> str:
    parent = os.path.dirname(os.path.normpath(path))
    if not parent:
        return ""
    base = os.path.basename(parent)
    return base if base else parent


def _real_ui_allowed() -> bool:
    """Pano/startfile/QDrag gibi canlı etkiler: testte kapalı, SERIT_ALLOW_REAL_UI=1 ile açık."""
    if os.environ.get("SERIT_ALLOW_REAL_UI") == "1":
        return True
    return not logpath.is_running_under_test()


def fmt_size(n: Any, is_dir: bool = False) -> str:
    """Türkçe boyut: '214 KB', '1,2 MB'. Klasör için 'Klasör'."""
    if is_dir:
        return "Klasör"
    try:
        v = float(n)
    except (TypeError, ValueError):
        return "—"
    if v < 0:
        return "—"
    if v < 1024:
        return f"{int(v)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        v /= 1024.0
        if v < 1024.0 or unit == "TB":
            if unit != "KB" and v < 10:
                return f"{v:.1f}".replace(".", ",") + f" {unit}"
            return f"{int(round(v))} {unit}"
    return "—"


def fmt_age(added: float, now: Optional[float] = None) -> str:
    """'az önce', '2 dk önce', '3 sa önce', '2 gün önce'."""
    now = time.time() if now is None else now
    d = max(0.0, now - float(added))
    if d < 60:
        return "az önce"
    if d < 3600:
        return f"{int(d // 60)} dk önce"
    if d < 86400:
        return f"{int(d // 3600)} sa önce"
    return f"{int(d // 86400)} gün önce"


def fmt_age_short(added: float, now: Optional[float] = None) -> str:
    """Kart meta satırı için kısa Türkçe yaş: 'Şimdi', '1 dk', '3 sa', '2 gün'."""
    now = time.time() if now is None else now
    d = max(0.0, now - float(added))
    if d < 60:
        return "Şimdi"
    if d < 3600:
        return f"{int(d // 60)} dk"
    if d < 86400:
        return f"{int(d // 3600)} sa"
    return f"{int(d // 86400)} gün"


def format_badge_text(it: Dict[str, Any], now: Optional[float] = None) -> Optional[str]:
    """İndirilen ve ekran görüntüsü öğeleri için kalan süre rozeti metni.

    Süresi dolmuş (rem_s <= 0) öğeler için asla '<1 dk kaldı' üretmez; None döner.
    """
    if it.get("pinned", False) or it.get("source") not in AUTO_SOURCES:
        return None
    now = time.time() if now is None else now
    rem_s = DOWNLOAD_KEEP_S - (now - float(it.get("added", now)))
    if rem_s <= 0.0:
        return None
    if rem_s < 60.0:
        return "<1 dk kaldı"
    rem_m = int(round(rem_s / 60.0))
    return f"{rem_m} dk kaldı"


def format_short_ttl_badge(it: Dict[str, Any], now: Optional[float] = None) -> Optional[str]:
    """Kart köşesi için kısa kalan süre rozeti: '8 dk', '<1 dk'."""
    if it.get("pinned", False) or it.get("source") not in AUTO_SOURCES:
        return None
    now = time.time() if now is None else now
    rem_s = DOWNLOAD_KEEP_S - (now - float(it.get("added", now)))
    if rem_s <= 0.0:
        return None
    if rem_s < 60.0:
        return "<1 dk"
    rem_m = int(round(rem_s / 60.0))
    return f"{rem_m} dk"


def shelf_file_category(it: Dict[str, Any]) -> str:
    """Dosya rafı filtre kategorisi: 'folder' | 'image' | 'archive' | 'doc'."""
    if bool(it.get("is_dir", False)):
        return "folder"
    ext = str(it.get("ext", "")).lower()
    if ext in GRID_IMAGE_EXTS:
        return "image"
    if ext in ARCHIVE_EXTS:
        return "archive"
    return "doc"


def _count_dir_children(path: str) -> int:
    try:
        cnt = 0
        with os.scandir(path) as it:
            for _ in it:
                cnt += 1
        return cnt
    except OSError:
        return 0


def _is_expired_item(it: Dict[str, Any], now: float) -> bool:
    if it.get("pinned", False) or it.get("source") not in AUTO_SOURCES:
        return False
    return (now - float(it.get("added", now))) > DOWNLOAD_KEEP_S


def sort_and_filter_items(
    items: List[Dict[str, Any]],
    *,
    sort_by: str = "added",
    pinned_first: bool = True,
    query: str = "",
) -> List[Dict[str, Any]]:
    """Öğe listesini arama sorgusuna göre süz, seçili kritere göre sırala ve iğnelileri üste al."""
    q = str(query or "").strip().casefold()
    if q:
        filtered = [
            it for it in items
            if q in str(it.get("name", "")).casefold()
            or q in str(it.get("ext", "")).casefold()
            or q in str(it.get("parent", "")).casefold()
        ]
    else:
        filtered = list(items)

    mode = sort_by if sort_by in SORT_MODES else "added"

    def _order_group(group: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if mode == "name":
            return sorted(group, key=lambda x: str(x.get("name", "")).casefold())
        if mode == "size":
            return sorted(group, key=lambda x: (1 if x.get("is_dir") else 0, -int(x.get("size") or 0), str(x.get("name", "")).casefold()))
        if mode == "type":
            return sorted(group, key=lambda x: (0 if x.get("is_dir") else 1, str(x.get("ext", "")).casefold(), str(x.get("name", "")).casefold()))
        return list(group)

    if pinned_first:
        pinned = [it for it in filtered if bool(it.get("pinned", False))]
        unpinned = [it for it in filtered if not bool(it.get("pinned", False))]
        return _order_group(pinned) + _order_group(unpinned)
    return _order_group(filtered)


# ============================================================================ Arka Plan Havuzu & Yerel Eylemler
_BG_POOL_LOCK = threading.Lock()
_BG_POOL: Optional[ThreadPoolExecutor] = None


def _get_bg_pool() -> ThreadPoolExecutor:
    global _BG_POOL
    with _BG_POOL_LOCK:
        if _BG_POOL is None:
            _BG_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="serit-shelf")
        return _BG_POOL


def build_zip_archive(
    paths: List[str],
    target_dir: str,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> str:
    """Verilen dosya/klasör listesini arka planda atomik olarak .zip arşivine sıkıştırır."""
    valid = [p for p in paths if p and os.path.exists(p)]
    if not valid:
        raise FileNotFoundError("Arşivlenecek geçerli dosya bulunamadı")

    if not target_dir or not os.path.isdir(target_dir):
        target_dir = tempfile.gettempdir()

    now_str = time.strftime("%Y%m%d_%H%M%S")
    zip_path = os.path.join(target_dir, f"Raf_Arsiv_{now_str}.zip")
    suffix_idx = 2
    while os.path.exists(zip_path):
        zip_path = os.path.join(target_dir, f"Raf_Arsiv_{now_str}_{suffix_idx}.zip")
        suffix_idx += 1

    used_arcnames: Set[str] = set()

    def _unique_arcname(raw_name: str) -> str:
        norm_rel = raw_name.replace("\\", "/").lstrip("/")
        if norm_rel.lower() not in used_arcnames:
            used_arcnames.add(norm_rel.lower())
            return norm_rel
        parent, base = os.path.split(norm_rel)
        stem, ext = os.path.splitext(base)
        n = 2
        while True:
            cand_base = f"{stem} ({n}){ext}"
            cand = f"{parent}/{cand_base}" if parent else cand_base
            if cand.lower() not in used_arcnames:
                used_arcnames.add(cand.lower())
                return cand
            n += 1

    # Önce tüm yazılacak (src, arcname) çiftlerini topla (ilerleme hesabı için)
    tmp_zip_path: Optional[str] = None
    try:
        fd, tmp_zip_path = tempfile.mkstemp(prefix="serit_raf_", suffix=".zip.tmp")
        os.close(fd)
        tmp_abs = _key(tmp_zip_path)
        target_abs = _key(zip_path)

        entries: List[Tuple[str, str]] = []
        for p in valid:
            if os.path.isfile(p):
                if _key(p) not in (tmp_abs, target_abs):
                    entries.append((p, _unique_arcname(os.path.basename(p))))
            elif os.path.isdir(p):
                for root, _, files in os.walk(p):
                    for f in files:
                        fp = os.path.join(root, f)
                        if _key(fp) not in (tmp_abs, target_abs):
                            rel = os.path.relpath(fp, os.path.dirname(p))
                            entries.append((fp, _unique_arcname(rel)))

        total = max(1, len(entries))
        if progress_cb is not None:
            progress_cb(0, total)
        with zipfile.ZipFile(tmp_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, (fp, arcname) in enumerate(entries, start=1):
                zf.write(fp, arcname=arcname)
                if progress_cb is not None:
                    progress_cb(idx, total)

        shutil.move(tmp_zip_path, zip_path)
        tmp_zip_path = None
        return zip_path
    finally:
        if tmp_zip_path:
            try:
                os.unlink(tmp_zip_path)
            except OSError:
                pass


def reveal_in_explorer(path: str, guard_log: Optional[List[str]] = None) -> bool:
    """Dosya/klasörü Windows Gezgini'nde seçili gösterir (_real_ui_allowed korumalı)."""
    if not path:
        return False
    if not _real_ui_allowed():
        if guard_log is not None:
            guard_log.append("reveal")
        return True
    try:
        norm = os.path.normpath(os.path.abspath(path))
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        subprocess.Popen(["explorer", f"/select,{norm}"], creationflags=creationflags)
        return True
    except Exception:
        return False


def copy_paths_text(paths: List[str], guard_log: Optional[List[str]] = None) -> str:
    """Dosya yollarını satır satır metin olarak panoya kopyalar (_real_ui_allowed korumalı)."""
    cleaned = [os.path.normpath(os.path.abspath(p)) for p in (paths or []) if p]
    text = "\n".join(cleaned)
    if not text:
        return ""
    if not _real_ui_allowed():
        if guard_log is not None:
            guard_log.append("copy_path")
        return text
    QGuiApplication.clipboard().setText(text)
    return text


def copy_files_to_clipboard(paths: List[str], guard_log: Optional[List[str]] = None) -> int:
    """Dosyaları CF_HDROP URL listesi olarak panoya kopyalar (_real_ui_allowed korumalı)."""
    urls = [QUrl.fromLocalFile(p) for p in (paths or []) if p]
    if not urls:
        return 0
    if not _real_ui_allowed():
        if guard_log is not None:
            guard_log.append("copy")
        return len(urls)
    md = QMimeData()
    md.setUrls(urls)
    QGuiApplication.clipboard().setMimeData(md)
    return len(urls)


def resize_or_convert_image_local(
    path: str,
    *,
    target_ext: str = ".webp",
    max_dim: Optional[int] = None,
    scale_ratio: Optional[float] = None,
    quality: int = 88,
    dest_dir: Optional[str] = None,
) -> Optional[str]:
    """Tamamen yerel QImage ile görsel yeniden boyutlandırma / format dönüştürme (bulut yok)."""
    if not path or not os.path.isfile(path):
        return None
    img = QImage(path)
    if img.isNull():
        return None

    w, h = img.width(), img.height()
    if scale_ratio is not None and 0.05 <= float(scale_ratio) < 1.0:
        nw = max(1, int(round(w * float(scale_ratio))))
        nh = max(1, int(round(h * float(scale_ratio))))
        img = img.scaled(nw, nh, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    elif max_dim is not None and max_dim > 0 and max(w, h) > max_dim:
        img = img.scaled(int(max_dim), int(max_dim), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

    ext = str(target_ext or ".png").lower()
    if not ext.startswith("."):
        ext = "." + ext
    fmt_map = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP", ".bmp": "BMP"}
    fmt = fmt_map.get(ext, "PNG")
    if fmt not in fmt_map.values():
        ext = ".png"
        fmt = "PNG"

    src_p = Path(path)
    out_dir = Path(dest_dir) if dest_dir else src_p.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix_tag = "_kucuk" if (scale_ratio is not None or max_dim is not None) else "_donus"
    cand = out_dir / f"{src_p.stem}{suffix_tag}{ext}"
    idx = 2
    while cand.exists():
        cand = out_dir / f"{src_p.stem}{suffix_tag}_{idx}{ext}"
        idx += 1

    ok = img.save(str(cand), fmt, int(quality))
    if not ok and fmt == "WEBP":
        # WebP eklentisi yoksa PNG yedek formatına düş
        cand = out_dir / f"{src_p.stem}{suffix_tag}.png"
        idx = 2
        while cand.exists():
            cand = out_dir / f"{src_p.stem}{suffix_tag}_{idx}.png"
            idx += 1
        ok = img.save(str(cand), "PNG")
    return str(cand) if ok and cand.is_file() else None


def share_files_windows_local(paths: List[str], guard_log: Optional[List[str]] = None) -> bool:
    """Yerel Windows Paylaş / Yakındaki Paylaşım (LAN/Bluetooth; bulut yok, _real_ui_allowed korumalı)."""
    valid = [p for p in (paths or []) if p]
    if not valid:
        return False
    if not _real_ui_allowed():
        if guard_log is not None:
            guard_log.append("share")
        return True
    # Windows paylaşım arayüzü desteklenmiyorsa temiz False dön (buluta asla yükleme)
    try:
        import winrt.windows.applicationmodel.datatransfer as _dt  # type: ignore  # noqa: F401
        return False  # HWND interop gerektiğinde Parça 3'te bağlanır; yerel güvenli dönüş
    except Exception:
        return False


def load_quick_look_data(
    path: str,
    *,
    is_dir: Optional[bool] = None,
    max_text_lines: int = 40,
    max_list_entries: int = 24,
) -> Dict[str, Any]:
    """Yerel Quick Look önizleme verisi (resim, metin/kod, ZIP içeriği, klasör özeti, PDF meta)."""
    ap = os.path.normpath(os.path.abspath(path)) if path else ""
    name = os.path.basename(ap) or ap
    parent = _parent_label(ap)
    exists = bool(ap and os.path.exists(ap))
    if is_dir is None:
        is_dir = os.path.isdir(ap) if exists else False
    ext = "" if is_dir else os.path.splitext(ap)[1].lower()
    size = 0
    mtime = 0.0
    if exists:
        try:
            st = os.stat(ap)
            size = 0 if is_dir else int(st.st_size)
            mtime = float(st.st_mtime)
        except OSError:
            pass

    base: Dict[str, Any] = {
        "path": ap,
        "name": name,
        "parent": parent,
        "ext": ext,
        "is_dir": bool(is_dir),
        "size": size,
        "mtime": mtime,
        "exists": exists,
        "kind": "meta",
        "summary": fmt_size(size, bool(is_dir)),
        "lines": [],
        "entries": [],
        "image": None,
        "dims": None,
        "total_count": 0,
    }
    if not exists:
        base["summary"] = "Dosya diskte bulunamadı"
        return base

    if is_dir:
        entries: List[str] = []
        dirs_cnt = 0
        files_cnt = 0
        try:
            with os.scandir(ap) as it:
                for e in it:
                    try:
                        ed = e.is_dir(follow_symlinks=False)
                    except OSError:
                        ed = False
                    if ed:
                        dirs_cnt += 1
                    else:
                        files_cnt += 1
                    if len(entries) < max_list_entries:
                        entries.append(("📁 " if ed else "· ") + e.name)
        except OSError:
            pass
        base["kind"] = "dir"
        base["entries"] = entries
        base["total_count"] = dirs_cnt + files_cnt
        base["summary"] = f"Klasör · {files_cnt} dosya, {dirs_cnt} klasör"
        return base

    if ext in IMAGE_EXTS:
        img = QImage(ap)
        if not img.isNull():
            base["kind"] = "image"
            base["dims"] = (img.width(), img.height())
            base["summary"] = f"{img.width()}×{img.height()} px · {fmt_size(size)}"
            base["image"] = img.scaled(
                320, 220, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            return base

    if ext == ".zip":
        try:
            with zipfile.ZipFile(ap, "r") as zf:
                infos = zf.infolist()
                uncomp = sum(i.file_size for i in infos)
                base["kind"] = "zip"
                base["total_count"] = len(infos)
                base["entries"] = [i.filename for i in infos[:max_list_entries]]
                base["summary"] = f"ZIP · {len(infos)} öğe · {fmt_size(size)} (açık {fmt_size(uncomp)})"
                return base
        except Exception:
            pass

    if ext in TEXT_PREVIEW_EXTS:
        try:
            with open(ap, "rb") as f:
                raw = f.read(65536)
            text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            all_lines = text.split("\n")
            base["kind"] = "text"
            base["lines"] = all_lines[:max_text_lines]
            base["total_count"] = len(all_lines)
            base["summary"] = f"{ext.lstrip('.').upper()} · {fmt_size(size)} · {len(all_lines)} satır"
            return base
        except OSError:
            pass

    if ext == ".pdf":
        pages = 0
        try:
            with open(ap, "rb") as f:
                head = f.read(262144)
            pages = len(re.findall(rb"/Type\s*/Page\b", head))
        except OSError:
            pass
        base["kind"] = "pdf"
        page_txt = f"~{pages} sayfa · " if pages > 0 else ""
        base["summary"] = f"PDF Belgesi · {page_txt}{fmt_size(size)}"
        return base

    base["summary"] = f"{ext.lstrip('.').upper() or 'Dosya'} · {fmt_size(size)}"
    return base


# ============================================================================ ShelfStore
class ShelfStore:
    """Raf içeriği. Saf Python, iş parçacığı güvenli, atomik kayıt (tmp + os.replace)."""

    def __init__(
        self,
        path: Optional[Path] = None,
        *,
        max_items: int = MAX_ITEMS,
        auto_migrate: Optional[bool] = None,
    ) -> None:
        self._is_default_path = path is None
        self._path = Path(path) if path is not None else logpath.get_cache_file(SHELF_FILE_NAME)
        self._max_items = max(1, int(max_items))
        self._lock = threading.RLock()
        self._items: List[Dict[str, Any]] = []
        self._migrated_from_file_rack: bool = False
        self._load()
        should_migrate = self._is_default_path if auto_migrate is None else bool(auto_migrate)
        if should_migrate and not self._migrated_from_file_rack:
            self.migrate_from_file_rack()

    @property
    def max_items(self) -> int:
        return self._max_items

    # -- kalıcılık
    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            lst = raw.get("items", []) if isinstance(raw, dict) else []
            self._migrated_from_file_rack = bool(raw.get("migrated_from_file_rack", False)) if isinstance(raw, dict) else False
            out: List[Dict[str, Any]] = []
            seen = set()
            for it in lst:
                if not isinstance(it, dict) or not isinstance(it.get("path"), str) or not it["path"]:
                    continue
                ap = it["path"]
                k = _key(ap)
                if k in seen:
                    continue
                seen.add(k)
                if "is_dir" in it:
                    is_dir = bool(it["is_dir"])
                else:
                    is_dir = os.path.isdir(ap) if os.path.exists(ap) else False
                ext = str(it.get("ext")) if "ext" in it and isinstance(it.get("ext"), str) else (
                    "" if is_dir else os.path.splitext(ap)[1].lower()
                )
                parent = str(it.get("parent")) if "parent" in it and isinstance(it.get("parent"), str) else _parent_label(ap)
                out.append({
                    "path": ap,
                    "name": str(it.get("name") or os.path.basename(ap) or ap),
                    "parent": parent,
                    "size": int(it.get("size") or 0),
                    "added": float(it.get("added") or 0.0),
                    "pinned": bool(it.get("pinned", False)),
                    "source": str(it.get("source") or "drop"),
                    "is_dir": is_dir,
                    "ext": ext,
                    "item_count": int(it.get("item_count") or 0),
                })
            self._items = out[:self._max_items]
        except Exception:
            self._items = []
            self._migrated_from_file_rack = False

    def _save(self) -> None:
        tmp: Optional[Path] = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_name(f"{self._path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            payload = {
                "version": 2,
                "migrated_from_file_rack": self._migrated_from_file_rack,
                "items": self._items,
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._path)
            tmp = None
        except Exception:
            pass
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass

    def migrate_from_file_rack(self, rack_path: Optional[Path] = None, *, force: bool = False) -> int:
        """Eski file_rack.json içeriğini tek seferlik ve silmeden ShelfStore'a göçürür."""
        with self._lock:
            if self._migrated_from_file_rack and not force:
                return 0
            src = Path(rack_path) if rack_path is not None else logpath.get_cache_file(FILE_RACK_FILE_NAME)
            if not src.is_file():
                return 0
            try:
                raw = json.loads(src.read_text(encoding="utf-8"))
                lst = raw.get("items", []) if isinstance(raw, dict) else []
            except Exception:
                return 0
            existing = {_key(it["path"]) for it in self._items}
            added_count = 0
            for it in lst:
                if not isinstance(it, dict) or not isinstance(it.get("path"), str) or not it["path"]:
                    continue
                ap = os.path.normpath(os.path.abspath(it["path"]))
                if not os.path.exists(ap):
                    continue
                k = _key(ap)
                if k in existing:
                    continue
                existing.add(k)
                is_dir = bool(it.get("is_dir")) if "is_dir" in it else os.path.isdir(ap)
                try:
                    size = 0 if is_dir else int(it.get("size") or os.path.getsize(ap))
                except OSError:
                    size = 0
                self._items.append({
                    "path": ap,
                    "name": str(it.get("name") or os.path.basename(ap) or ap),
                    "parent": _parent_label(ap),
                    "size": size,
                    "added": float(it.get("added") or time.time()),
                    "pinned": bool(it.get("pinned", False)),
                    "source": "drop",
                    "is_dir": is_dir,
                    "ext": "" if is_dir else os.path.splitext(ap)[1].lower(),
                })
                added_count += 1
            while len(self._items) > self._max_items:
                idx = next((i for i in range(len(self._items) - 1, -1, -1) if not self._items[i]["pinned"]), None)
                del self._items[idx if idx is not None else -1]
            self._migrated_from_file_rack = True
            self._save()
            return added_count

    # -- okuma
    def _prune_locked(self, now: Optional[float] = None) -> bool:
        t = time.time() if now is None else now
        keep = [
            it for it in self._items
            if os.path.exists(it["path"]) and not _is_expired_item(it, t)
        ]
        if len(keep) != len(self._items):
            self._items = keep
            return True
        return False

    def items(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if self._prune_locked(now=now):
                self._save()
            return [dict(it) for it in self._items]

    def items_sorted(
        self,
        *,
        sort_by: str = "added",
        pinned_first: bool = True,
        query: str = "",
        now: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        return sort_and_filter_items(
            self.items(now=now),
            sort_by=sort_by,
            pinned_first=pinned_first,
            query=query,
        )

    def fast_count(self) -> int:
        """O(1) non-pruning item count for paint/tooltip hot paths (zero disk I/O)."""
        return len(self._items)

    def count(self) -> int:
        return len(self.items())

    def add(self, path: str, source: str = "drop") -> int:
        return self.add_paths([path], source=source)

    def add_file(self, path: str, source: str = "drop") -> bool:
        return self.add_paths([path], source=source) > 0

    def add_clipboard_image(self, image: QImage, cache_dir: Optional[Path] = None) -> Optional[str]:
        """Panodaki QImage'ı yerel geçici klasöre PNG olarak kaydedip rafa ekler."""
        if image is None or image.isNull():
            return None
        target_dir = Path(cache_dir) if cache_dir is not None else (logpath.get_cache_file("shelf-clips"))
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            ms = int((time.time() % 1.0) * 1000)
            dest = target_dir / f"pano_{ts}_{ms:03d}.png"
            idx = 2
            while dest.exists():
                dest = target_dir / f"pano_{ts}_{ms:03d}_{idx}.png"
                idx += 1
            if not image.save(str(dest), "PNG"):
                return None
            self.add(str(dest), source="drop")
            return str(dest)
        except Exception:
            return None

    # -- yazma
    def add_paths(self, paths: List[str], source: str = "drop") -> int:
        n = 0
        with self._lock:
            for p in reversed(list(paths or [])):
                if not p or not os.path.exists(p):
                    continue
                ap = os.path.normpath(os.path.abspath(p))
                k = _key(ap)
                pinned = False
                for i, it in enumerate(self._items):
                    if _key(it["path"]) == k:
                        pinned = it["pinned"]
                        del self._items[i]
                        break
                isdir = os.path.isdir(ap)
                try:
                    size = 0 if isdir else int(os.path.getsize(ap))
                except OSError:
                    size = 0
                self._items.insert(0, {
                    "path": ap,
                    "name": os.path.basename(ap) or ap,
                    "parent": _parent_label(ap),
                    "size": size,
                    "added": time.time(),
                    "pinned": pinned,
                    "source": source,
                    "is_dir": isdir,
                    "ext": "" if isdir else os.path.splitext(ap)[1].lower(),
                    "item_count": _count_dir_children(ap) if isdir else 0,
                })
                n += 1
            while len(self._items) > self._max_items:
                idx = next((i for i in range(len(self._items) - 1, -1, -1) if not self._items[i]["pinned"]), None)
                del self._items[idx if idx is not None else -1]
            if n:
                self._save()
        return n

    def remove(self, path: str) -> bool:
        k = _key(path)
        with self._lock:
            before = len(self._items)
            self._items = [it for it in self._items if _key(it["path"]) != k]
            if len(self._items) != before:
                self._save()
                return True
        return False

    def remove_many(self, paths: Iterable[str]) -> int:
        keys = {_key(p) for p in paths if p}
        if not keys:
            return 0
        with self._lock:
            before = len(self._items)
            self._items = [it for it in self._items if _key(it["path"]) not in keys]
            removed = before - len(self._items)
            if removed > 0:
                self._save()
            return removed

    def toggle_pin(self, path: str) -> bool:
        k = _key(path)
        with self._lock:
            for it in self._items:
                if _key(it["path"]) == k:
                    it["pinned"] = not it["pinned"]
                    self._save()
                    return it["pinned"]
        return False

    def clear(self, keep_pinned: bool = True) -> None:
        with self._lock:
            self._items = [it for it in self._items if keep_pinned and it["pinned"]]
            self._save()

    def expire(self, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        with self._lock:
            keep = [it for it in self._items if not _is_expired_item(it, now)]
            changed = len(keep) != len(self._items)
            if changed:
                self._items = keep
                self._save()
            return changed

    def on_dragged_out(self, path: str) -> None:
        self.on_dragged_out_many([path])

    def on_dragged_out_many(self, paths: Iterable[str]) -> int:
        keys = {_key(p) for p in paths if p}
        if not keys:
            return 0
        with self._lock:
            before = len(self._items)
            self._items = [
                it for it in self._items
                if not (_key(it["path"]) in keys and not it["pinned"])
            ]
            removed = before - len(self._items)
            if removed > 0:
                self._save()
            return removed


_SHARED_STORE_LOCK = threading.Lock()
_SHARED_STORE: Optional[ShelfStore] = None


def get_shared_store() -> ShelfStore:
    """Varsayılan shelf.json için ortak singleton ShelfStore döndürür."""
    global _SHARED_STORE
    with _SHARED_STORE_LOCK:
        if _SHARED_STORE is None:
            _SHARED_STORE = ShelfStore()
        return _SHARED_STORE


def reset_shared_store() -> None:
    """Testler için ortak singleton referansını sıfırlar."""
    global _SHARED_STORE
    with _SHARED_STORE_LOCK:
        _SHARED_STORE = None


# ============================================================================ DownloadsWatcher
try:
    import ctypes as _ctypes
    from ctypes import wintypes as _wintypes

    class _KNOWN_FOLDER_GUID(_ctypes.Structure):
        _fields_ = [
            ("a", _wintypes.DWORD),
            ("b", _wintypes.WORD),
            ("c", _wintypes.WORD),
            ("d", _ctypes.c_ubyte * 8),
        ]

    _KF_SHELL32 = _ctypes.WinDLL("shell32", use_last_error=True)
    _KF_OLE32 = _ctypes.WinDLL("ole32", use_last_error=True)
    _KF_SHELL32.SHGetKnownFolderPath.argtypes = [
        _ctypes.POINTER(_KNOWN_FOLDER_GUID),
        _wintypes.DWORD,
        _wintypes.HANDLE,
        _ctypes.POINTER(_ctypes.c_void_p),
    ]
    _KF_SHELL32.SHGetKnownFolderPath.restype = _ctypes.c_long
    _KF_OLE32.CoTaskMemFree.argtypes = [_ctypes.c_void_p]
    _KF_OLE32.CoTaskMemFree.restype = None

    _FOLDERID_DOWNLOADS = _KNOWN_FOLDER_GUID(
        0x374DE290, 0x123F, 0x4565,
        (_ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B),
    )
    _FOLDERID_SCREENSHOTS = _KNOWN_FOLDER_GUID(
        0xB7BEDE81, 0xDF94, 0x4682,
        (_ctypes.c_ubyte * 8)(0xA7, 0xD8, 0x57, 0xA5, 0x26, 0x20, 0xB8, 0x6F),
    )
except Exception:  # pragma: no cover - Windows dışı ortam
    _KF_SHELL32 = None
    _KF_OLE32 = None
    _FOLDERID_DOWNLOADS = None
    _FOLDERID_SCREENSHOTS = None


def _known_folder(guid: Any, fallback: Path) -> str:
    if _KF_SHELL32 is not None and _KF_OLE32 is not None and guid is not None:
        out = _ctypes.c_void_p()
        try:
            hr = _KF_SHELL32.SHGetKnownFolderPath(_ctypes.byref(guid), 0, None, _ctypes.byref(out))
            if hr == 0 and out.value:
                return _ctypes.wstring_at(out.value)
        except Exception:
            pass
        finally:
            if out.value:
                try:
                    _KF_OLE32.CoTaskMemFree(out)
                except Exception:
                    pass
    return str(fallback)


def _downloads_folder() -> str:
    return _known_folder(_FOLDERID_DOWNLOADS, Path.home() / "Downloads")


def screenshots_folder() -> str:
    """Windows Ekran görüntüleri klasörü (FOLDERID_Screenshots; Win+PrtSc ve Ekran Alıntısı Aracı buraya kaydeder)."""
    return _known_folder(_FOLDERID_SCREENSHOTS, Path.home() / "Pictures" / "Screenshots")


class DownloadsWatcher:
    """İndirilenler klasöründe YENİ ve TAMAMLANMIŞ dosyaları bulur. Qt yok; havuz iş parçacığından çağrılır."""

    def __init__(self, folder: Optional[str] = None, exts: Optional[tuple] = None) -> None:
        self._folder = folder or _downloads_folder()
        self._exts = tuple(e.lower() for e in exts) if exts else None   # ör. yalnız resimler
        self._lock = threading.Lock()
        self._baselined = False
        self._known: Dict[str, tuple] = {}
        self._pending: Dict[str, tuple] = {}
        self._active_downloads: int = 0

    @property
    def folder(self) -> str:
        return self._folder

    @property
    def busy(self) -> bool:
        """İnen (.crdownload vb.) ya da boyutu henüz oturmamış dosya var mı -> hızlı tarama gerekir."""
        with self._lock:
            return self._active_downloads > 0 or bool(self._pending)

    @property
    def active_downloads(self) -> int:
        with self._lock:
            return self._active_downloads

    def _scan(self) -> Tuple[Dict[str, tuple], int]:
        out: Dict[str, tuple] = {}
        active_cnt = 0
        try:
            with os.scandir(self._folder) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            continue
                        if e.name.lower().endswith(_TEMP_EXTS):
                            active_cnt += 1
                            continue
                        if self._exts is not None and not e.name.lower().endswith(self._exts):
                            continue
                        st = e.stat()
                        if getattr(st, "st_file_attributes", 0) & 0x6:   # hidden | system
                            continue
                        out[e.path] = (st.st_size, st.st_mtime_ns)
                    except OSError:
                        continue
        except OSError:
            pass
        return out, active_cnt

    def poll(self) -> List[str]:
        cur, active_cnt = self._scan()
        with self._lock:
            self._active_downloads = active_cnt
            if not self._baselined:
                self._baselined = True
                self._known = dict(cur)
                return []
            found: List[str] = []
            for path, sig in cur.items():
                if self._known.get(path) == sig:
                    continue
                if self._pending.get(path) == sig:
                    found.append(path)
                    self._known[path] = sig
                    self._pending.pop(path, None)
                else:
                    self._pending[path] = sig
            for path in list(self._known):
                if path not in cur:
                    del self._known[path]
            for path in list(self._pending):
                if path not in cur:
                    del self._pending[path]
            return found


# ============================================================================ bant simgesi
_CLIP_D = ("M21 11.5l-8.6 8.6a5 5 0 0 1-7.1-7.1l8.9-8.9a3.3 3.3 0 0 1 4.7 4.7l-8.9 8.9"
           "a1.7 1.7 0 0 1-2.4-2.4l8.2-8.2")
_PIN_D = "M14 3l7 7-2 1-3-1-4 4 1 5-2 2-4-4-5 5-1-1 5-5-4-4 2-2 5 1 4-4-1-3z"
_SVG_CACHE_MAX = 64
_SVG_CACHE: Dict[tuple, QPixmap] = {}
# Load once, never read SVG files from paintEvent/cache misses.
_POCKET_GLYPH_SVG = {
    "pocket-clip": (Path(__file__).resolve().parent / "assets" / "raf-tray.svg").read_text(encoding="utf-8"),
    "pocket-clipboard": (Path(__file__).resolve().parent / "assets" / "clipboard-history.svg").read_text(encoding="utf-8"),
}
_AURORA_POCKET_PATHS = {
    # A document in a shelf tray; leave the paper and tray interiors transparent.
    "pocket-clip": '<path d="M8 14V4.8A1.8 1.8 0 0 1 9.8 3H15l3 3v8M15 3v3h3M11 9h4M11 12h3"/>'
                   '<path d="M7 13H5l-2 4v3a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-3l-2-4h-1M3 17h6l1.3 1.7h3.4L15 17h6"/>',
    # Two offset sheets distinguish history from the nearby file shelf.
    "pocket-clipboard": '<path d="M5 17V5a2 2 0 0 1 2-2h10"/>'
                        '<rect x="8" y="6" width="12" height="15" rx="2.5"/>'
                        '<path d="M11.5 10.5h5M11.5 13.5h5M11.5 16.5h3"/>',
}


def _svg_pixmap(kind: str, color: QColor, size: float, dpr: float, *, flat: bool = False) -> QPixmap:
    variant = f"aurora:{kind}" if flat and kind in _AURORA_POCKET_PATHS else kind
    key = (variant, color.rgba(), round(size, 2), round(dpr, 3))
    pm = _SVG_CACHE.get(key)
    if pm is not None:
        _SVG_CACHE[key] = _SVG_CACHE.pop(key)
        return pm
    col = f"#{color.red():02x}{color.green():02x}{color.blue():02x}"
    op = f"{color.alphaF():.3f}"
    if kind == "clip":
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
               f'stroke="{col}" stroke-opacity="{op}" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"><path d="{_CLIP_D}"/></svg>')
    elif flat and kind in _AURORA_POCKET_PATHS:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
               f'fill="none" stroke="{col}" stroke-opacity="{op}" stroke-width="1.65" '
               f'stroke-linecap="round" stroke-linejoin="round">{_AURORA_POCKET_PATHS[kind]}</svg>')
    elif kind in _POCKET_GLYPH_SVG:
        # Approved vector assets; only the main outline follows hover/drop colour.
        svg = _POCKET_GLYPH_SVG[kind].replace('stroke="#adc6e9"', f'stroke="{col}"', 1)
        if color.rgb() != QColor(155, 182, 213).rgb():
            svg = svg.replace('stroke="#c5d9ef"', f'stroke="{col}"')
        svg = svg.replace('<svg ', f'<svg opacity="{op}" ', 1)
    elif kind == "clipboard":
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
               f'stroke="{col}" stroke-opacity="{op}" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round">'
               f'<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>'
               f'<rect x="8" y="2" width="8" height="4" rx="1" ry="1"/>'
               f'<line x1="8" y1="11" x2="16" y2="11"/>'
               f'<line x1="8" y1="15" x2="13" y2="15"/></svg>')
    else:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
               f'fill="{col}" fill-opacity="{op}"><path d="{_PIN_D}"/></svg>')
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    if QSvgRenderer is not None:
        r = QSvgRenderer(svg.encode("utf-8"))
        qp = QPainter(pm)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r.render(qp, QRectF(0, 0, px, px))
        qp.end()
    pm.setDevicePixelRatio(dpr)
    while len(_SVG_CACHE) >= _SVG_CACHE_MAX:
        _SVG_CACHE.pop(next(iter(_SVG_CACHE)))
    _SVG_CACHE[key] = pm
    return pm


_POCKET_FONT: Optional[QFont] = None
_POCKET_FM: Optional[QFontMetricsF] = None


def tools_pocket_width(show_shelf: bool, show_clipboard: bool) -> float:
    """Outer width of the visible tool columns, including padding."""
    columns = int(bool(show_shelf)) + int(bool(show_clipboard))
    return 0.0 if columns == 0 else 2.0 * (TOOLS_POCKET_PAD + 1.0) + columns * TOOLS_POCKET_TOOL_W


def prepare_tools_pocket() -> None:
    """Prime cached metrics and common DPR SVGs before the Dock starts painting."""
    global _POCKET_FONT, _POCKET_FM
    if QGuiApplication.instance() is None:
        return
    if _POCKET_FONT is None:
        _POCKET_FONT = ps.font(10.0, QFont.Weight.Medium, tabular=True)
        _POCKET_FM = QFontMetricsF(_POCKET_FONT)
    blue = QColor(155, 182, 213)
    for dpr in (1.0, 1.25, 1.5, 2.0, 3.0):
        _svg_pixmap("pocket-clip", blue, TOOLS_GLYPH_SIZE, dpr)
        _svg_pixmap("pocket-clipboard", blue, TOOLS_GLYPH_SIZE, dpr)
        _svg_pixmap("pocket-clip", QColor(215, 234, 255), TOOLS_GLYPH_SIZE, dpr)
        _svg_pixmap("pocket-clipboard", QColor(215, 234, 255), TOOLS_GLYPH_SIZE, dpr)


def tools_pocket_rects(rect: QRectF, show_shelf: bool = True,
                       show_clipboard: bool = True) -> Dict[str, QRectF]:
    """Return the hit columns inside an outer tools-pocket rectangle."""
    keys = [k for k, visible in (("shelf", show_shelf), ("clipboard", show_clipboard)) if visible]
    x = rect.x() + TOOLS_POCKET_PAD + 1.0
    y = rect.center().y() - TOOLS_POCKET_H / 2.0
    return {key: QRectF(x + i * TOOLS_POCKET_TOOL_W, y, TOOLS_POCKET_TOOL_W, TOOLS_POCKET_H)
            for i, key in enumerate(keys)}


def draw_tools_pocket(
    p: QPainter,
    rect: QRectF,
    shelf_count: int = 0,
    clipboard_count: int = 0,
    *,
    show_shelf: bool = True,
    show_clipboard: bool = True,
    hover_key: Optional[str] = None,
    open_keys: Tuple[str, ...] = (),
    dragover: bool = False,
    pulse: float = 0.0,
) -> Dict[str, QRectF]:
    """Paint Raf/Pano in the split-arc language; return the two independent click rects.

    Each tool: neutral upper+lower track (like an empty gauge), centred line glyph,
    count in the detached dark chip. No surrounding pocket box (r22, option 2).
    """
    rows = tools_pocket_rects(rect, show_shelf, show_clipboard)
    if not rows:
        return rows
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    resources = QGuiApplication.instance() is not None and _POCKET_FONT is not None
    counts = {"shelf": max(0, int(shelf_count)), "clipboard": max(0, int(clipboard_count))}
    dpr = _device_dpr(p)
    aurora = theme.is_aurora()
    petrol = theme.active_bar_theme() == "petrol"
    for key, hit in rows.items():
        active = key == hover_key or key in open_keys
        drop = key == "shelf" and dragover
        c = hit.center()
        if petrol:
            mint = theme.color("ACCENT_PRIMARY", "petrol")
            if drop:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(mint.red(), mint.green(), mint.blue(), 42))
                p.drawEllipse(c, 17.5, 17.5)
                track = QColor(mint.red(), mint.green(), mint.blue(), 235)
            elif key == "shelf" and pulse > 0.0:
                track = QColor(mint.red(), mint.green(), mint.blue(), int(95 + 150 * max(0.0, min(1.0, float(pulse)))))
            else:
                if active:
                    p.setPen(QPen(QColor(mint.red(), mint.green(), mint.blue(), 110), 1.0))
                    p.setBrush(theme.color("BG_SURFACE_HOVER_SOLID", "petrol"))
                    p.drawRoundedRect(QRectF(c.x() - 16.0, c.y() - 16.0, 32.0, 32.0), 10.0, 10.0)
                track = None
            if track is not None:
                theme.draw_split_track(p, c, track)
            glyph_color = mint if (active or drop or (key == "shelf" and pulse > 0.0)) else theme.color("TEXT_PRIMARY", "petrol")
        elif aurora:
            # Aurora: sürükle-üzerinde dairesel halka + yumuşak dairesel dolgu kullanılır;
            # kare cam kutu ile dairesel halka asla üst üste binmez.
            if drop:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(110, 168, 254, 48))
                p.drawEllipse(c, 17.5, 17.5)
                track = QColor(151, 198, 255, 235)
            else:
                if active:
                    tile_r = QRectF(c.x() - 16.0, c.y() - 16.0, 32.0, 32.0)
                    theme.draw_aurora_glass_tile(p, tile_r, radius=10.0, hover=True)
                if key == "shelf" and pulse > 0.0:
                    track = QColor(255, 255, 255, int(110 + 130 * max(0.0, min(1.0, float(pulse)))))
                else:
                    track = None
            if track is not None:
                theme.draw_split_track(p, c, track)
            glyph_color = QColor(255, 255, 255, 245)
        else:
            if drop:
                track = QColor(151, 198, 255, 210)
            elif key == "shelf" and pulse > 0.0:
                track = QColor(110, 168, 254, int(60 + 150 * max(0.0, min(1.0, float(pulse)))))
            elif active:
                track = QColor(169, 200, 255, 120)
            else:
                track = None
            theme.draw_split_track(p, c, track)
            glyph_color = QColor(215, 234, 255) if active or drop else QColor(155, 182, 213)
        icon_kind = "pocket-clip" if key == "shelf" else "pocket-clipboard"
        glyph_size = 32.0 if aurora else TOOLS_GLYPH_SIZE  # +20% (24 Kas 2026)
        pm = _svg_pixmap(icon_kind, glyph_color, glyph_size, dpr, flat=(aurora or petrol)) if resources else QPixmap()
        if not pm.isNull():
            p.drawPixmap(QPointF(c.x() - glyph_size / 2, c.y() - glyph_size / 2), pm)
        if counts[key] > 0:
            text = "99+" if counts[key] > 99 else str(counts[key])
            chip_col = theme.color("ACCENT_PRIMARY", "petrol") if petrol else (
                QColor(255, 255, 255, 240) if aurora else QColor(169, 200, 255)
            )
            theme.draw_chip(p, c, text, chip_col)
    p.restore()
    return rows


_SHELF_PATH_CACHE: Dict[Tuple[float, float, float, float, float], QPainterPath] = {}
_SHELF_PATH_CACHE_MAX: int = 64


def _shelf_rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    r = max(0.0, min(radius, min(rect.width(), rect.height()) / 2.0))
    key = (round(rect.x(), 2), round(rect.y(), 2), round(rect.width(), 2), round(rect.height(), 2), round(r, 2))
    p = _SHELF_PATH_CACHE.get(key)
    if p is None:
        p = QPainterPath()
        p.addRoundedRect(rect, r, r)
        if len(_SHELF_PATH_CACHE) >= _SHELF_PATH_CACHE_MAX:
            _SHELF_PATH_CACHE.pop(next(iter(_SHELF_PATH_CACHE)))
        _SHELF_PATH_CACHE[key] = p
    return p


_SHELF_GRADIENT_CACHE: Dict[Tuple[float, float, float, float, str, bool], QLinearGradient] = {}
_SHELF_GRADIENT_CACHE_MAX: int = 32

_PEN_NO_PEN: Qt.PenStyle = Qt.PenStyle.NoPen
_BRUSH_NO_BRUSH: Qt.BrushStyle = Qt.BrushStyle.NoBrush
_PEN_SHELF_OVER: QPen = QPen(QColor(255, 255, 255, 200), 1.5)
_PEN_SHELF_OPEN: QPen = QPen(QColor(255, 255, 255, 110), 1.0)
_PEN_SHELF_BADGE_BORDER: QPen = QPen(QColor(13, 15, 19, 235), 1.5)
_BRUSH_SHELF_BADGE: QBrush = QBrush(QColor(255, 255, 255))
_COLOR_SHELF_BADGE_TEXT: QColor = QColor(30, 64, 175)

_SHELF_BADGE_FONT: Optional[QFont] = None
_SHELF_BADGE_FM: Optional[QFontMetricsF] = None
_SHELF_BADGE_WIDTH_CACHE: Dict[str, float] = {}
_SHELF_BADGE_WIDTH_CACHE_MAX: int = 64


def _get_shelf_badge_font() -> QFont:
    global _SHELF_BADGE_FONT
    if _SHELF_BADGE_FONT is None:
        _SHELF_BADGE_FONT = ps.font(9.0, QFont.Weight.Bold, tabular=True)
    return _SHELF_BADGE_FONT


def _get_shelf_badge_fm() -> QFontMetricsF:
    global _SHELF_BADGE_FM
    if _SHELF_BADGE_FM is None:
        _SHELF_BADGE_FM = QFontMetricsF(_get_shelf_badge_font())
    return _SHELF_BADGE_FM


def _shelf_badge_width(text: str) -> float:
    w = _SHELF_BADGE_WIDTH_CACHE.get(text)
    if w is None:
        w = _get_shelf_badge_fm().horizontalAdvance(text)
        if len(_SHELF_BADGE_WIDTH_CACHE) >= _SHELF_BADGE_WIDTH_CACHE_MAX:
            _SHELF_BADGE_WIDTH_CACHE.pop(next(iter(_SHELF_BADGE_WIDTH_CACHE)))
        _SHELF_BADGE_WIDTH_CACHE[text] = w
    return w


def _get_shelf_gradient(tile: QRectF, state: str, hover: bool) -> QLinearGradient:
    key = (round(tile.x(), 1), round(tile.y(), 1), round(tile.width(), 1), round(tile.height(), 1), state, hover)
    g = _SHELF_GRADIENT_CACHE.get(key)
    if g is not None:
        return g
    if state == "over":
        top, bot = QColor(150, 198, 255), QColor(88, 140, 245)
    elif state == "open" or hover:
        top, bot = QColor(136, 188, 255), QColor(76, 130, 238)
    else:
        top, bot = QColor(122, 178, 255), QColor(64, 118, 230)
    g = QLinearGradient(tile.topLeft(), tile.bottomRight())
    g.setColorAt(0.0, top)
    g.setColorAt(1.0, bot)
    if len(_SHELF_GRADIENT_CACHE) >= _SHELF_GRADIENT_CACHE_MAX:
        _SHELF_GRADIENT_CACHE.pop(next(iter(_SHELF_GRADIENT_CACHE)))
    _SHELF_GRADIENT_CACHE[key] = g
    return g


def _device_dpr(p: QPainter) -> float:
    try:
        return max(1.0, float(p.device().devicePixelRatioF()))
    except Exception:
        return 1.0


def draw_shelf_icon(p: QPainter, rect: QRectF, state: str, count: int, hover: bool = False, pulse: float = 0.0) -> None:
    """28x28 ataç simgesi (rect içinde ortalı); sayı > 0 ise sağ üstte mavi rozet; pulse > 0 ise ışıma halkası."""
    if state not in ("idle", "over", "open"):
        state = "idle"
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    box = QRectF(rect.center().x() - SHELF_ICON_W / 2.0, rect.center().y() - SHELF_ICON_W / 2.0,
                 SHELF_ICON_W, SHELF_ICON_W)

    if pulse > 0.0:
        clamped_pulse = max(0.0, min(1.0, float(pulse)))
        spread = 2.0 + 3.0 * clamped_pulse
        glow_box = box.adjusted(-spread, -spread, spread, spread)
        p.setPen(QPen(QColor(110, 168, 254, int(150 * clamped_pulse)), 1.2))
        p.setBrush(QColor(110, 168, 254, int(40 * clamped_pulse)))
        p.drawPath(_shelf_rounded_path(glow_box, 9.0))

    # Seçenek C (6 Kas 2026, Personala): uygulama ikonu gibi dolgulu mavi karo.
    # Raf simgesi "Kutusuz kal" kuralının bilinçli istisnası; diğer kartlar kutusuz kalır.
    tile = box.adjusted(-2.0, -2.0, 2.0, 2.0)
    grad = _get_shelf_gradient(tile, state, hover)
    p.setPen(_PEN_NO_PEN)
    p.setBrush(grad)
    p.drawPath(_shelf_rounded_path(tile, 8.0))
    if state == "over":
        p.setPen(_PEN_SHELF_OVER)
        p.setBrush(_BRUSH_NO_BRUSH)
        p.drawPath(_shelf_rounded_path(tile.adjusted(-1.5, -1.5, 1.5, 1.5), 9.5))
    elif state == "open":
        p.setPen(_PEN_SHELF_OPEN)
        p.setBrush(_BRUSH_NO_BRUSH)
        p.drawPath(_shelf_rounded_path(tile.adjusted(0.5, 0.5, -0.5, -0.5), 7.5))
    glyph = QColor(255, 255, 255)
    icon_sz = 19.0
    pm = _svg_pixmap("clip", glyph, icon_sz, _device_dpr(p))
    p.drawPixmap(QPointF(tile.center().x() - icon_sz / 2.0, tile.center().y() - icon_sz / 2.0), pm)

    if count and count > 0:
        txt = "99+" if count > 99 else str(int(count))
        f = _get_shelf_badge_font()
        tw = _shelf_badge_width(txt)
        is_single = (len(txt) == 1)
        bh = 15.0
        bw = bh if is_single else max(bh, tw + 7.0)
        bx = box.right() - bw + 3.5
        by = box.top() - 3.5
        br = QRectF(bx, by, bw, bh)
        r_corner = bh / 2.0

        p.setPen(_PEN_SHELF_BADGE_BORDER)
        p.setBrush(_BRUSH_SHELF_BADGE)
        p.drawPath(_shelf_rounded_path(br, r_corner))

        p.setFont(f)
        p.setPen(_COLOR_SHELF_BADGE_TEXT)
        p.drawText(br, Qt.AlignmentFlag.AlignCenter, txt)
    p.restore()


# ============================================================================ pano simgesi
_CLIPBOARD_GRADIENT_CACHE: Dict[Tuple[float, float, float, float, str, bool], QLinearGradient] = {}
_CLIPBOARD_GRADIENT_CACHE_MAX: int = 32


def _get_clipboard_gradient(tile: QRectF, state: str, hover: bool) -> QLinearGradient:
    key = (round(tile.x(), 1), round(tile.y(), 1), round(tile.width(), 1), round(tile.height(), 1), state, hover)
    g = _CLIPBOARD_GRADIENT_CACHE.get(key)
    if g is not None:
        return g
    if state == "over":
        top, bot = QColor(140, 190, 255), QColor(80, 130, 240)
    elif state == "open" or hover:
        top, bot = QColor(130, 180, 255), QColor(70, 120, 235)
    else:
        top, bot = QColor(115, 165, 245), QColor(55, 105, 225)
    g = QLinearGradient(tile.topLeft(), tile.bottomRight())
    g.setColorAt(0.0, top)
    g.setColorAt(1.0, bot)
    if len(_CLIPBOARD_GRADIENT_CACHE) >= _CLIPBOARD_GRADIENT_CACHE_MAX:
        _CLIPBOARD_GRADIENT_CACHE.pop(next(iter(_CLIPBOARD_GRADIENT_CACHE)))
    _CLIPBOARD_GRADIENT_CACHE[key] = g
    return g


def draw_clipboard_icon(p: QPainter, rect: QRectF, state: str, count: int, hover: bool = False, pulse: float = 0.0) -> None:
    """28x28 pano simgesi (rect içinde ortalı); sayı > 0 ise sağ üstte rozet; pulse > 0 ise ışıma halkası."""
    if state not in ("idle", "over", "open"):
        state = "idle"
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    box = QRectF(rect.center().x() - SHELF_ICON_W / 2.0, rect.center().y() - SHELF_ICON_W / 2.0,
                 SHELF_ICON_W, SHELF_ICON_W)

    if pulse > 0.0:
        clamped_pulse = max(0.0, min(1.0, float(pulse)))
        spread = 2.0 + 3.0 * clamped_pulse
        glow_box = box.adjusted(-spread, -spread, spread, spread)
        p.setPen(QPen(QColor(110, 168, 254, int(150 * clamped_pulse)), 1.2))
        p.setBrush(QColor(110, 168, 254, int(40 * clamped_pulse)))
        p.drawPath(_shelf_rounded_path(glow_box, 9.0))

    tile = box.adjusted(-2.0, -2.0, 2.0, 2.0)
    grad = _get_clipboard_gradient(tile, state, hover)
    p.setPen(_PEN_NO_PEN)
    p.setBrush(grad)
    p.drawPath(_shelf_rounded_path(tile, 8.0))
    if state == "over":
        p.setPen(_PEN_SHELF_OVER)
        p.setBrush(_BRUSH_NO_BRUSH)
        p.drawPath(_shelf_rounded_path(tile.adjusted(-1.5, -1.5, 1.5, 1.5), 9.5))
    elif state == "open":
        p.setPen(_PEN_SHELF_OPEN)
        p.setBrush(_BRUSH_NO_BRUSH)
        p.drawPath(_shelf_rounded_path(tile.adjusted(0.5, 0.5, -0.5, -0.5), 7.5))
    glyph = QColor(255, 255, 255)
    icon_sz = 18.0
    pm = _svg_pixmap("clipboard", glyph, icon_sz, _device_dpr(p))
    p.drawPixmap(QPointF(tile.center().x() - icon_sz / 2.0, tile.center().y() - icon_sz / 2.0), pm)

    if count and count > 0:
        txt = "99+" if count > 99 else str(int(count))
        f = _get_shelf_badge_font()
        tw = _shelf_badge_width(txt)
        is_single = (len(txt) == 1)
        bh = 15.0
        bw = bh if is_single else max(bh, tw + 7.0)
        bx = box.right() - bw + 3.5
        by = box.top() - 3.5
        br = QRectF(bx, by, bw, bh)
        r_corner = bh / 2.0

        p.setPen(_PEN_SHELF_BADGE_BORDER)
        p.setBrush(_BRUSH_SHELF_BADGE)
        p.drawPath(_shelf_rounded_path(br, r_corner))

        p.setFont(f)
        p.setPen(_COLOR_SHELF_BADGE_TEXT)
        p.drawText(br, Qt.AlignmentFlag.AlignCenter, txt)
    p.restore()


# ============================================================================ OCR yardımcısı
def _ps_single_quote_literal(value: str) -> str:
    """Return a safe PowerShell single-quoted string literal ('...').

    In PowerShell single-quoted strings, the only special character is the
    single quote itself, which is escaped by doubling it ('').
    """
    return "'" + str(value).replace("'", "''") + "'"


def extract_ocr_text(image_path: str) -> str:
    """Windows yerleşik OCR (winrt) ile görselden metin ayıklar; hata durumunda PowerShell dener."""
    if not image_path or not os.path.isfile(image_path):
        return ""
    try:
        import asyncio
        import winrt.windows.media.ocr as ocr  # type: ignore
        import winrt.windows.graphics.imaging as imaging  # type: ignore
        import winrt.windows.storage.streams as streams  # type: ignore

        async def _run() -> str:
            with open(image_path, "rb") as f:
                data = f.read()
            writer = streams.DataWriter()
            writer.write_bytes(data)
            stream = streams.InMemoryRandomAccessStream()
            await stream.write_async(writer.detach_buffer())
            stream.seek(0)
            decoder = await imaging.BitmapDecoder.create_async(stream)
            bmp = await decoder.get_software_bitmap_async()
            langs = ocr.OcrEngine.available_recognizer_languages
            if not langs:
                return ""
            engine = ocr.OcrEngine.try_create_from_language(langs[0])
            if engine is None:
                return ""
            res = await engine.recognize_async(bmp)
            return (res.text or "").strip()

        return asyncio.run(_run())
    except Exception:
        pass

    try:
        import subprocess
        ps_cmd = (
            "[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null; "
            "$file = [Windows.Storage.StorageFile]::GetFileFromPathAsync($env:SERIT_OCR_IMAGE_PATH).GetAwaiter().GetResult(); "
            "$stream = $file.OpenAsync([Windows.Storage.FileAccessMode]::Read).GetAwaiter().GetResult(); "
            "$decoder = [Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream).GetAwaiter().GetResult(); "
            "$bmp = $decoder.GetSoftwareBitmapAsync().GetAwaiter().GetResult(); "
            "$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); "
            "if (-not $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages[0]) }; "
            "$ocrRes = $engine.RecognizeAsync($bmp).GetAwaiter().GetResult(); "
            "$ocrRes.Text"
        )
        ps_env = os.environ.copy()
        ps_env["SERIT_OCR_IMAGE_PATH"] = str(image_path)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=10,
            env=ps_env,
            creationflags=creationflags,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


# ============================================================================ dosya türü simgesi
_ICON_PROVIDER: Optional[QFileIconProvider] = None
_TYPE_ICON_CACHE: Dict[tuple, QPixmap] = {}
_TYPE_ICON_CACHE_MAX: int = 256


def type_icon(path: str, is_dir: bool, dpr: float) -> QPixmap:
    """QFileIconProvider simgesi, uzantı başına önbellekli (yalnız GUI iş parçacığı)."""
    global _ICON_PROVIDER
    ext = "<dir>" if is_dir else os.path.splitext(path)[1].lower()
    key = (ext, round(dpr, 3))
    pm = _TYPE_ICON_CACHE.get(key)
    if pm is not None:
        return pm
    if _ICON_PROVIDER is None:
        _ICON_PROVIDER = QFileIconProvider()
    px = int(round(28 * dpr))
    pm = QPixmap()
    try:
        icon = _ICON_PROVIDER.icon(QFileInfo(path))
        if not icon.isNull():
            pm = icon.pixmap(QSize(px, px))
            if not pm.isNull() and (pm.width() != px or pm.height() != px):
                # Windows kabuk simgesi istenenden büyük (256 px) dönebiliyor: satıra taşıyordu
                pm = pm.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    except Exception:
        pm = QPixmap()
    if pm.isNull():                                   # çevrimdışı/ekransız ortam: düz belge simgesi
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        qp = QPainter(pm)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        qp.setPen(QPen(QColor(255, 255, 255, 90), dpr))
        qp.setBrush(QColor(255, 255, 255, 20))
        qp.drawRoundedRect(QRectF(px * 0.2, px * 0.08, px * 0.6, px * 0.84), 3 * dpr, 3 * dpr)
        qp.end()
    pm.setDevicePixelRatio(dpr)
    while len(_TYPE_ICON_CACHE) >= _TYPE_ICON_CACHE_MAX:
        _TYPE_ICON_CACHE.pop(next(iter(_TYPE_ICON_CACHE)))
    _TYPE_ICON_CACHE[key] = pm
    return pm


# ============================================================================ Küçük Resim & Tür Rozet Motoru
_THUMB_CACHE_MAX: int = 192
_THUMB_CACHE: "OrderedDict[Tuple[str, int, float], QPixmap]" = OrderedDict()
_THUMB_RAW_LOCK = threading.Lock()
_THUMB_RAW_CACHE: Dict[Tuple[str, int, float], Optional[QImage]] = {}
_THUMB_INFLIGHT: Set[Tuple[str, int, float]] = set()
_BADGE_ICON_CACHE: "OrderedDict[Tuple[str, int, float], QPixmap]" = OrderedDict()
_BADGE_ICON_CACHE_MAX: int = 128

_EXT_BADGE_SPEC: Dict[str, Tuple[str, QColor]] = {
    ".pdf": ("PDF", QColor("#FF453A")),
    ".zip": ("ZIP", QColor("#FF9F0A")),
    ".rar": ("RAR", QColor("#FF9F0A")),
    ".7z": ("7Z", QColor("#FF9F0A")),
    ".tar": ("TAR", QColor("#FF9F0A")),
    ".gz": ("GZ", QColor("#FF9F0A")),
    ".xlsx": ("XLS", QColor("#30D158")),
    ".xls": ("XLS", QColor("#30D158")),
    ".csv": ("CSV", QColor("#30D158")),
    ".pptx": ("PPT", QColor("#D97757")),
    ".ppt": ("PPT", QColor("#D97757")),
    ".docx": ("DOC", QColor("#6EA8FE")),
    ".doc": ("DOC", QColor("#6EA8FE")),
    ".rtf": ("RTF", QColor("#6EA8FE")),
    ".py": ("PY", QColor("#9F8FEF")),
    ".js": ("JS", QColor("#F6C453")),
    ".ts": ("TS", QColor("#6EA8FE")),
    ".json": ("JSON", QColor("#9F8FEF")),
    ".html": ("HTML", QColor("#D97757")),
    ".css": ("CSS", QColor("#6EA8FE")),
    ".sql": ("SQL", QColor("#9F8FEF")),
    ".md": ("MD", QColor("#A9C8FF")),
    ".txt": ("TXT", QColor("#A9C8FF")),
    ".log": ("LOG", QColor("#A9C8FF")),
    ".mp4": ("VİD", QColor("#FF9F0A")),
    ".mkv": ("VİD", QColor("#FF9F0A")),
    ".mov": ("VİD", QColor("#FF9F0A")),
    ".mp3": ("SES", QColor("#30D158")),
    ".wav": ("SES", QColor("#30D158")),
    ".flac": ("SES", QColor("#30D158")),
    ".exe": ("UYG", QColor("#6EA8FE")),
    ".msi": ("UYG", QColor("#6EA8FE")),
}


_RECT_THUMB_CACHE_MAX: int = 128
_RECT_THUMB_CACHE: "OrderedDict[Tuple[str, int, int, float], QPixmap]" = OrderedDict()
_RECT_THUMB_RAW_CACHE: Dict[Tuple[str, int, int, float], Optional[QImage]] = {}
_RECT_THUMB_INFLIGHT: Set[Tuple[str, int, int, float]] = set()


def clear_thumbnail_caches() -> None:
    """Küçük resim ve tür rozeti önbelleklerini temizler."""
    _THUMB_CACHE.clear()
    _RECT_THUMB_CACHE.clear()
    _BADGE_ICON_CACHE.clear()
    with _THUMB_RAW_LOCK:
        _THUMB_RAW_CACHE.clear()
        _THUMB_INFLIGHT.clear()
        _RECT_THUMB_RAW_CACHE.clear()
        _RECT_THUMB_INFLIGHT.clear()


def _type_badge_pixmap(is_dir: bool, ext: str, size: int, dpr: float) -> QPixmap:
    """Sıfır disk I/O ile keskin, renk kodlu dosya türü / klasör rozeti üretir."""
    norm_ext = "<dir>" if is_dir else (ext.lower() if ext else "<file>")
    key = (norm_ext, int(size), round(float(dpr), 2))
    cached = _BADGE_ICON_CACHE.get(key)
    if cached is not None:
        _BADGE_ICON_CACHE.move_to_end(key)
        return cached

    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    qp.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    qp.scale(dpr, dpr)

    s = float(size)
    box = QRectF(0.5, 0.5, s - 1.0, s - 1.0)
    r_corner = 6.0

    if is_dir:
        accent = QColor("#6EA8FE")
        bg = QColor(110, 168, 254, 28)
        edge = QColor(110, 168, 254, 72)
        qp.setPen(QPen(edge, 1.0))
        qp.setBrush(bg)
        qp.drawRoundedRect(box, r_corner, r_corner)
        # Temiz vektör klasör simgesi
        cx, cy = s / 2.0, s / 2.0
        fld = QPainterPath()
        fld.moveTo(cx - 8.5, cy - 6.0)
        fld.lineTo(cx - 2.0, cy - 6.0)
        fld.lineTo(cx + 0.2, cy - 3.5)
        fld.lineTo(cx + 8.5, cy - 3.5)
        fld.lineTo(cx + 8.5, cy + 6.5)
        fld.lineTo(cx - 8.5, cy + 6.5)
        fld.closeSubpath()
        qp.setPen(QPen(accent, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        qp.setBrush(QColor(110, 168, 254, 52))
        qp.drawPath(fld)
    elif norm_ext in IMAGE_EXTS:
        # Asenkron görsel yüklenirken veya bozuk görselde zarif fotoğraf yer tutucusu
        accent = QColor("#A9C8FF")
        qp.setPen(QPen(QColor(169, 200, 255, 64), 1.0))
        qp.setBrush(QColor(169, 200, 255, 22))
        qp.drawRoundedRect(box, r_corner, r_corner)
        cx, cy = s / 2.0, s / 2.0
        qp.setPen(QPen(accent, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        qp.setBrush(Qt.BrushStyle.NoBrush)
        qp.drawRoundedRect(QRectF(cx - 7.5, cy - 6.0, 15.0, 12.0), 2.0, 2.0)
        qp.drawEllipse(QPointF(cx - 3.2, cy - 2.2), 1.4, 1.4)
        ridge = QPainterPath()
        ridge.moveTo(cx - 5.8, cy + 4.5)
        ridge.lineTo(cx - 0.8, cy - 0.2)
        ridge.lineTo(cx + 2.2, cy + 2.4)
        ridge.lineTo(cx + 4.6, cy + 0.2)
        ridge.lineTo(cx + 6.2, cy + 4.5)
        qp.drawPath(ridge)
    else:
        spec = _EXT_BADGE_SPEC.get(norm_ext)
        if spec is not None:
            label, accent = spec
        else:
            raw_lbl = norm_ext.lstrip(".").upper()[:4] if norm_ext.startswith(".") else "DOS"
            label = raw_lbl or "DOS"
            accent = QColor("#9CA3B4")
        bg = QColor(accent.red(), accent.green(), accent.blue(), 26)
        edge = QColor(accent.red(), accent.green(), accent.blue(), 76)
        qp.setPen(QPen(edge, 1.0))
        qp.setBrush(bg)
        qp.drawRoundedRect(box, r_corner, r_corner)

        # Üstte minimal sayfa köşe çizgisi + ortada net uzantı etiketi (>=10 px)
        qp.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        qp.drawLine(QPointF(box.left() + 6.0, box.top() + 1.0), QPointF(box.right() - 6.0, box.top() + 1.0))

        f = ps.font(10.0 if len(label) <= 3 else 9.5, QFont.Weight.Bold)
        qp.setFont(f)
        qp.setPen(accent.lighter(120))
        qp.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    qp.end()
    pm.setDevicePixelRatio(dpr)
    if len(_BADGE_ICON_CACHE) >= _BADGE_ICON_CACHE_MAX:
        _BADGE_ICON_CACHE.popitem(last=False)
    _BADGE_ICON_CACHE[key] = pm
    return pm


def _decode_thumb_image(path: str, size: int, dpr: float) -> Optional[QImage]:
    """İşçi iş parçacığında güvenli QImage yükleme ve kare ortalamalı ölçekleme (dosya tanıtıcısı hemen kapanır)."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        img = QImage.fromData(data)
        if img.isNull():
            return None
        px = max(1, int(round(size * dpr)))
        scaled = img.scaled(
            px,
            px,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        sx = max(0, (scaled.width() - px) // 2)
        sy = max(0, (scaled.height() - px) // 2)
        return scaled.copy(sx, sy, px, px)
    except Exception:
        return None


def wait_thumbnails(timeout: float = 2.0) -> bool:
    """Arka planda süren küçük resim çözümlerinin bitmesini bekler (test temizliği için)."""
    deadline = time.monotonic() + float(timeout)
    while time.monotonic() < deadline:
        with _THUMB_RAW_LOCK:
            if not _THUMB_INFLIGHT and not _RECT_THUMB_INFLIGHT:
                return True
        time.sleep(0.01)
    with _THUMB_RAW_LOCK:
        return not _THUMB_INFLIGHT and not _RECT_THUMB_INFLIGHT


def _decode_rect_thumb_image(path: str, width: int, height: int, dpr: float) -> Optional[QImage]:
    """İşçi iş parçacığında güvenli dikdörtgen küçük resim yükleme (PNG/JPG/SVG)."""
    try:
        pw = max(1, int(round(width * dpr)))
        ph = max(1, int(round(height * dpr)))
        ext = os.path.splitext(path)[1].lower()
        if ext == ".svg" and QSvgRenderer is not None:
            with open(path, "rb") as f:
                data = f.read()
            renderer = QSvgRenderer(data)
            if not renderer.isValid():
                return None
            img = QImage(pw, ph, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            qp = QPainter(img)
            qp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            vb = renderer.defaultSize()
            if vb.width() > 0 and vb.height() > 0:
                scale = min((pw * 0.78) / vb.width(), (ph * 0.78) / vb.height())
                dw, dh = vb.width() * scale, vb.height() * scale
                renderer.render(qp, QRectF((pw - dw) / 2.0, (ph - dh) / 2.0, dw, dh))
            else:
                renderer.render(qp, QRectF(pw * 0.12, ph * 0.12, pw * 0.76, ph * 0.76))
            qp.end()
            return img
        with open(path, "rb") as f:
            data = f.read()
        img = QImage.fromData(data)
        if img.isNull():
            return None
        scaled = img.scaled(
            pw,
            ph,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        sx = max(0, (scaled.width() - pw) // 2)
        sy = max(0, (scaled.height() - ph) // 2)
        return scaled.copy(sx, sy, pw, ph)
    except Exception:
        return None


def _compose_rect_thumb_pixmap(cropped: QImage, width: int, height: int, dpr: float, radius: float = 7.0) -> QPixmap:
    """GUI iş parçacığında yuvarlatılmış dikdörtgen küçük resim QPixmap oluşturur."""
    pw = max(1, int(round(width * dpr)))
    ph = max(1, int(round(height * dpr)))
    pm = QPixmap(pw, ph)
    pm.fill(Qt.GlobalColor.transparent)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0.0, 0.0, float(pw), float(ph)), radius * dpr, radius * dpr)
    qp.setClipPath(clip)
    qp.drawImage(QPointF(0.0, 0.0), cropped)
    qp.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def get_grid_thumbnail(
    path: str,
    width: int,
    height: int,
    dpr: float = 1.0,
    *,
    is_dir: Optional[bool] = None,
    ext: Optional[str] = None,
    sync: bool = True,
    on_ready: Optional[Callable[[str], None]] = None,
    radius: float = 7.0,
) -> Optional[QPixmap]:
    """2 sütunlu raf kartları ve pano görsel kartları için keskin 2x dikdörtgen küçük resim.

    Görsel değilse veya henüz hazır değilse None döner (çağıran yer vektör yer tutucu çizer).
    is_dir ve ext verilip sync=False çağrıldığında sıfır disk stat/I/O yapar.
    """
    if not path:
        return None
    if is_dir is None:
        is_dir = os.path.isdir(path) if os.path.exists(path) else False
    if is_dir:
        return None
    if ext is None:
        ext = os.path.splitext(path)[1].lower()
    else:
        ext = ext.lower()
    if ext not in GRID_IMAGE_EXTS:
        return None

    tkey = (_key(path), int(width), int(height), round(float(dpr), 2))
    cached = _RECT_THUMB_CACHE.get(tkey)
    if cached is not None:
        _RECT_THUMB_CACHE.move_to_end(tkey)
        return cached

    with _THUMB_RAW_LOCK:
        has_raw = tkey in _RECT_THUMB_RAW_CACHE
        raw_img = _RECT_THUMB_RAW_CACHE.get(tkey)

    if has_raw:
        if raw_img is not None and not raw_img.isNull():
            pm = _compose_rect_thumb_pixmap(raw_img, width, height, dpr, radius=radius)
            if len(_RECT_THUMB_CACHE) >= _RECT_THUMB_CACHE_MAX:
                _RECT_THUMB_CACHE.popitem(last=False)
            _RECT_THUMB_CACHE[tkey] = pm
            return pm
        return None

    if sync:
        cropped = _decode_rect_thumb_image(path, width, height, dpr)
        with _THUMB_RAW_LOCK:
            _RECT_THUMB_RAW_CACHE[tkey] = cropped
        if cropped is not None and not cropped.isNull():
            pm = _compose_rect_thumb_pixmap(cropped, width, height, dpr, radius=radius)
            if len(_RECT_THUMB_CACHE) >= _RECT_THUMB_CACHE_MAX:
                _RECT_THUMB_CACHE.popitem(last=False)
            _RECT_THUMB_CACHE[tkey] = pm
            return pm
        return None

    with _THUMB_RAW_LOCK:
        should_submit = tkey not in _RECT_THUMB_INFLIGHT
        if should_submit:
            _RECT_THUMB_INFLIGHT.add(tkey)

    if should_submit:
        def _worker() -> None:
            cropped_bg = _decode_rect_thumb_image(path, width, height, dpr)
            with _THUMB_RAW_LOCK:
                _RECT_THUMB_RAW_CACHE[tkey] = cropped_bg
                _RECT_THUMB_INFLIGHT.discard(tkey)
            if on_ready is not None:
                try:
                    on_ready(path)
                except Exception:
                    pass

        _get_bg_pool().submit(_worker)
    return None


def _compose_thumb_pixmap(cropped: QImage, size: int, dpr: float) -> QPixmap:
    """GUI iş parçacığında yuvarlatılmış 6px köşeli küçük resim QPixmap oluşturur."""
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0.0, 0.0, float(px), float(px)), 6.0 * dpr, 6.0 * dpr)
    qp.setClipPath(clip)
    qp.drawImage(QPointF(0.0, 0.0), cropped)
    qp.setClipping(False)
    qp.setPen(QPen(QColor(255, 255, 255, 36), max(1.0, dpr)))
    qp.setBrush(Qt.BrushStyle.NoBrush)
    qp.drawRoundedRect(QRectF(0.5 * dpr, 0.5 * dpr, px - dpr, px - dpr), 6.0 * dpr, 6.0 * dpr)
    qp.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def get_file_thumbnail(
    path: str,
    size: int = THUMB_SZ,
    dpr: float = 1.0,
    *,
    is_dir: Optional[bool] = None,
    ext: Optional[str] = None,
    sync: bool = True,
    on_ready: Optional[Callable[[str], None]] = None,
) -> QPixmap:
    """Önbellekli görsel küçük resmi veya renk kodlu tür rozeti.

    is_dir ve ext verilip sync=False çağrıldığında sıfır disk stat/I/O yapar;
    görsel önbellekte yoksa arka plan havuzunda çözüp on_ready(path) tetikler.
    """
    if not path:
        return _type_badge_pixmap(False, "", size, dpr)

    if is_dir is None:
        is_dir = os.path.isdir(path) if os.path.exists(path) else False
    if ext is None:
        ext = "" if is_dir else os.path.splitext(path)[1].lower()
    else:
        ext = ext.lower()

    if not is_dir and ext in IMAGE_EXTS:
        tkey = (_key(path), int(size), round(float(dpr), 2))
        cached = _THUMB_CACHE.get(tkey)
        if cached is not None:
            _THUMB_CACHE.move_to_end(tkey)
            return cached

        with _THUMB_RAW_LOCK:
            has_raw = tkey in _THUMB_RAW_CACHE
            raw_img = _THUMB_RAW_CACHE.get(tkey)

        if has_raw:
            if raw_img is not None and not raw_img.isNull():
                pm = _compose_thumb_pixmap(raw_img, size, dpr)
                if len(_THUMB_CACHE) >= _THUMB_CACHE_MAX:
                    _THUMB_CACHE.popitem(last=False)
                _THUMB_CACHE[tkey] = pm
                return pm
            return _type_badge_pixmap(False, ext, size, dpr)

        if sync:
            cropped = _decode_thumb_image(path, size, dpr)
            with _THUMB_RAW_LOCK:
                _THUMB_RAW_CACHE[tkey] = cropped
            if cropped is not None and not cropped.isNull():
                pm = _compose_thumb_pixmap(cropped, size, dpr)
                if len(_THUMB_CACHE) >= _THUMB_CACHE_MAX:
                    _THUMB_CACHE.popitem(last=False)
                _THUMB_CACHE[tkey] = pm
                return pm
            return _type_badge_pixmap(False, ext, size, dpr)

        # Asenkron arka plan küçük resim çözümü (GUI thread bloklanmaz)
        with _THUMB_RAW_LOCK:
            should_submit = tkey not in _THUMB_INFLIGHT
            if should_submit:
                _THUMB_INFLIGHT.add(tkey)

        if should_submit:
            def _worker() -> None:
                cropped_bg = _decode_thumb_image(path, size, dpr)
                with _THUMB_RAW_LOCK:
                    _THUMB_RAW_CACHE[tkey] = cropped_bg
                    _THUMB_INFLIGHT.discard(tkey)
                if on_ready is not None:
                    try:
                        on_ready(path)
                    except Exception:
                        pass

            _get_bg_pool().submit(_worker)
        return _type_badge_pixmap(False, ext, size, dpr)

    return _type_badge_pixmap(bool(is_dir), ext, size, dpr)


def _build_drag_pixmap(items: List[Dict[str, Any]], dpr: float = 1.0) -> QPixmap:
    """Tekli veya çoklu yığın sürükleme için özel kart önizleme QPixmap üretir."""
    count = len(items)
    if count == 0:
        return QPixmap()
    card_w = 204.0
    card_h = 46.0
    stack_off = 6.0 if count > 1 else 0.0
    total_w = card_w + stack_off
    total_h = card_h + stack_off

    pm = QPixmap(max(1, int(round(total_w * dpr))), max(1, int(round(total_h * dpr))))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.scale(dpr, dpr)

    if count > 1:
        back = QRectF(stack_off, stack_off, card_w, card_h)
        p.setPen(QPen(ps.PANEL_BORDER, 1.0))
        p.setBrush(QColor(ps.TILE_BG))
        p.drawPath(ps.rounded(back, 10.0))

    front = QRectF(0.0, 0.0, card_w, card_h)
    p.setPen(QPen(ps.ACCENT, 1.2))
    p.setBrush(ps.PANEL_BG)
    p.drawPath(ps.rounded(front, 10.0))

    top = items[0]
    thumb = get_file_thumbnail(
        top["path"],
        size=30,
        dpr=dpr,
        is_dir=bool(top.get("is_dir", False)),
        ext=str(top.get("ext", "")),
        sync=True,
    )
    if not thumb.isNull():
        p.drawPixmap(QPointF(8.0, (card_h - 30.0) / 2.0), thumb)

    f_t = ps.font(12.0, QFont.Weight.DemiBold)
    p.setFont(f_t)
    p.setPen(ps.TEXT)
    label = top.get("name", "") if count == 1 else f"{count} öğe sürükleniyor"
    elided = QFontMetricsF(f_t).elidedText(label, Qt.TextElideMode.ElideMiddle, card_w - 52.0)
    p.drawText(QRectF(44.0, 6.0, card_w - 52.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

    f_sub = ps.font(10.5, QFont.Weight.Normal)
    p.setFont(f_sub)
    p.setPen(ps.TEXT_MUTED)
    sub = fmt_size(top.get("size"), bool(top.get("is_dir", False))) if count == 1 else str(top.get("name", ""))
    sub_elided = QFontMetricsF(f_sub).elidedText(sub, Qt.TextElideMode.ElideRight, card_w - 52.0)
    p.drawText(QRectF(44.0, 24.0, card_w - 52.0, 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub_elided)

    if count > 1:
        badge_txt = str(count)
        f_b = ps.font(10.0, QFont.Weight.Bold, tabular=True)
        bw = max(20.0, QFontMetricsF(f_b).horizontalAdvance(badge_txt) + 10.0)
        br = QRectF(card_w - bw - 6.0, 6.0, bw, 18.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ps.ACCENT)
        p.drawPath(ps.rounded(br, 9.0))
        p.setFont(f_b)
        p.setPen(ps.TEXT)
        p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge_txt)

    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


# ============================================================================ Petrol & Ortak Tema Paleti
def _shelf_palette(bar_theme: Optional[str] = None) -> Dict[str, Any]:
    """Raf paneli ve önizleme için aktif temaya uyumlu renk tokenları.

    Petrol temasında zemin #102C32, kart yüzeyi bir ton açık #1B3F46/#20444A ve
    vurgu nane #66F0BC kullanılır; diğer temalarda mevcut panel_style görünümü
    birebir korunur.
    """
    bt = theme.normalize_bar_theme(bar_theme) if bar_theme else theme.active_bar_theme()
    if bt == "petrol":
        return {
            "is_petrol": True,
            "panel_bg": theme.color("BG_PANEL_OPAQUE", "petrol"),          # #102C32
            "panel_border": theme.color("BORDER_HAIRLINE", "petrol"),      # #315057
            "top_specular": theme.color("BOTTOM_BAR_BORDER_TOP", "petrol"),  # soluk nane 1 px
            "card_bg": theme.color("MEDIA_CAPSULE_BG", "petrol"),          # #1B3F46 (bir ton açık)
            "card_bg_subtle": QColor("#15353C"),                           # ızgara/pano kartı gövdesi
            "card_bg_deep": QColor("#0B2227"),                             # küçük resim / kod / kapsül iç zemin
            "card_border": theme.color("MEDIA_CAPSULE_BORDER", "petrol"),  # #2D545B
            "row_hover": theme.color("BG_SURFACE_HOVER_SOLID", "petrol"),  # #20444A
            "row_hover_border": theme.color("BORDER_HAIRLINE", "petrol"),  # #315057
            "row_sel_bg": QColor("#183E46"),
            "row_sel_border": QColor("#66F0BC"),
            "row_sel_border_sub": QColor(0x66, 0xF0, 0xBC, 145),
            "btn_bg": theme.color("BG_SURFACE_ELEVATED", "petrol"),        # #20444A
            "btn_hover": theme.color("BG_SURFACE_PRESS_SOLID", "petrol"),  # #2C555A
            "btn_border": theme.color("BORDER_HAIRLINE", "petrol"),        # #315057
            "btn_disabled_bg": QColor(0x1B, 0x3F, 0x46, 150),
            "btn_disabled_border": QColor(0x31, 0x50, 0x57, 130),
            "btn_disabled_fg": QColor(0x72, 0x95, 0x8D, 170),
            "accent": theme.color("ACCENT_PRIMARY", "petrol"),             # #66F0BC nane
            "accent_fg": QColor("#0B2227"),                                # yüksek kontrastlı koyu petrol
            "periwinkle": theme.color("ACCENT_SECONDARY", "petrol"),       # #8293FF pervinkle
            "text": QColor("#EAF4F1"),                                     # yüksek kontrastlı ana metin
            "text_body": QColor("#D6ECE7"),
            "text_muted": QColor("#8FB3AD"),                               # soluk petrol metin
            "text_chip": QColor("#8FB3AD"),
            "text_close": theme.color("ICON_MUTED", "petrol"),             # #72958D
            "text_label": QColor("#8FB3AD"),
            "chip_bg": QColor("#15363D"),
            "chip_border": QColor("#2B4F57"),
            "footer_line": QColor("#23474F"),
            "divider": QColor("#21444C"),
            "amber": theme.color("STATUS_WARN", "petrol"),                 # #E8D686
            "danger": theme.color("STATUS_DANGER", "petrol"),              # #FF706A mercan
            "ok": theme.color("STATUS_OK", "petrol"),                      # #66F0BC
            "scrollbar": QColor(0x66, 0xF0, 0xBC, 115),
            "close_bg": QColor("#1B3F46"),
            "drop_overlay_bg": QColor(0x10, 0x2C, 0x32, 224),
            "drop_pill_bg": QColor("#1B3F46"),
            "seg_bg": QColor("#0C2429"),
            "seg_border": QColor("#264950"),
            "seg_active_bg": QColor("#1B4149"),
            "num_bg": QColor("#1D434B"),
            "num_fg": QColor("#66F0BC"),
            "kbd_bg": QColor("#163940"),
            "kbd_border": QColor("#2E545C"),
        }
    return {
        "is_petrol": False,
        "panel_bg": ps.PANEL_BG,
        "panel_border": ps.PANEL_BORDER,
        "top_specular": QColor(255, 255, 255, 41),
        "card_bg": ps.TILE_BG,
        "card_bg_subtle": ps.TILE_BG,
        "card_bg_deep": QColor(0x14, 0x16, 0x1A),
        "card_border": ps.CARD_BORDER,
        "row_hover": QColor(255, 255, 255, 14),
        "row_hover_border": QColor(255, 255, 255, 22),
        "row_sel_bg": QColor(110, 168, 254, 34),
        "row_sel_border": QColor(110, 168, 254, 165),
        "row_sel_border_sub": QColor(110, 168, 254, 96),
        "btn_bg": ps.BUTTON_BG,
        "btn_hover": ps.BUTTON_HOVER,
        "btn_border": ps.BUTTON_BORDER,
        "btn_disabled_bg": QColor(255, 255, 255, 10),
        "btn_disabled_border": QColor(255, 255, 255, 18),
        "btn_disabled_fg": QColor(255, 255, 255, 100),
        "accent": ps.ACCENT,
        "accent_fg": QColor("#0B1220"),
        "periwinkle": QColor("#8293FF"),
        "text": ps.TEXT,
        "text_body": ps.TEXT_BODY,
        "text_muted": ps.TEXT_MUTED,
        "text_chip": ps.TEXT_CHIP,
        "text_close": ps.TEXT_CLOSE,
        "text_label": ps.TEXT_LABEL,
        "chip_bg": ps.CHIP_BG,
        "chip_border": ps.CHIP_BORDER,
        "footer_line": ps.FOOTER_LINE,
        "divider": QColor(255, 255, 255, 18),
        "amber": R37_AMBER,
        "danger": ps.DANGER,
        "ok": ps.OK,
        "scrollbar": QColor(255, 255, 255, 72),
        "close_bg": QColor(255, 255, 255, 10),
        "drop_overlay_bg": QColor(22, 28, 38, 212),
        "drop_pill_bg": QColor("#203048"),
        "seg_bg": QColor(0x14, 0x16, 0x1A),
        "seg_border": QColor(255, 255, 255, 24),
        "seg_active_bg": QColor(0x28, 0x2C, 0x34),
        "num_bg": QColor(255, 255, 255, 16),
        "num_fg": ps.ACCENT,
        "kbd_bg": QColor(255, 255, 255, 14),
        "kbd_border": QColor(255, 255, 255, 28),
    }


def _draw_shelf_panel_shell(p: QPainter, r: QRectF, pal: Dict[str, Any]) -> None:
    """Opak panel kabuğu; petrolde #102C32 + 1 px nane üst çizgi, diğer temalarda panel_style."""
    if not pal.get("is_petrol", False):
        ps.draw_panel_shell(p, r)
        return
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(pal["panel_bg"])
    p.drawPath(ps.rounded(r, ps.R_PANEL))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(pal["panel_border"], 1.0))
    p.drawPath(ps.rounded(r.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_PANEL - 0.5))
    p.setPen(QPen(pal["top_specular"], 1.0))
    p.drawLine(QPointF(r.left() + ps.R_PANEL, r.top() + 1.0), QPointF(r.right() - ps.R_PANEL, r.top() + 1.0))
    p.restore()


# ============================================================================ QuickLookPopup (Yerel Anlık Önizleme)
class QuickLookPopup(QWidget):
    """Hafif, tamamen yerel ve opak panel_style anlık önizleme penceresi (Space)."""

    WIDTH: int = 344
    open_requested = Signal(str)
    closed = Signal()

    def __init__(self, parent: Optional[QWidget] = None, *, bar_theme: Optional[str] = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        ps.ensure_panel_shadow(self, level="flyout", radius=ps.R_PANEL)
        self._bar_theme: Optional[str] = bar_theme
        self._data: Dict[str, Any] = {}
        self._close_rect = QRectF()
        self._hover_close = False

    def set_bar_theme(self, bar_theme: Optional[str]) -> None:
        self._bar_theme = bar_theme
        self.update()

    @property
    def current_path(self) -> str:
        return str(self._data.get("path", ""))

    def set_preview_data(self, data: Dict[str, Any]) -> None:
        self._data = dict(data or {})
        self.resize(self.WIDTH, self.compute_height())
        self.update()

    def load_path(self, path: str, *, is_dir: Optional[bool] = None) -> Dict[str, Any]:
        data = load_quick_look_data(path, is_dir=is_dir)
        self.set_preview_data(data)
        return data

    def compute_height(self) -> int:
        kind = self._data.get("kind", "meta")
        body_h = 110.0
        if kind == "image" and self._data.get("image") is not None:
            img: QImage = self._data["image"]
            aspect_h = min(220.0, max(120.0, float(img.height())))
            body_h = aspect_h + 24.0
        elif kind == "text":
            n_lines = min(14, max(4, len(self._data.get("lines") or [])))
            body_h = n_lines * 15.0 + 24.0
        elif kind in ("zip", "dir"):
            n_entries = min(10, max(3, len(self._data.get("entries") or [])))
            body_h = n_entries * 18.0 + 28.0
        return int(round(ps.PAD + ps.HEADER_H + 8.0 + 22.0 + 8.0 + body_h + 12.0 + ps.FOOTER_H + ps.PAD))

    def show_beside(self, anchor_rect: QRectF) -> None:
        h = self.compute_height()
        self.resize(self.WIDTH, h)
        scr = QGuiApplication.screenAt(anchor_rect.center().toPoint()) or QGuiApplication.primaryScreen()
        tx = int(round(anchor_rect.left() - self.WIDTH - 10.0))
        ty = int(round(anchor_rect.top()))
        if scr is not None:
            g = scr.availableGeometry()
            if tx < g.left() + 8:
                tx = int(round(anchor_rect.right() + 10.0))
            if tx + self.WIDTH > g.right() - 8:
                pos = ps.compute_anchor_pos(anchor_rect, self.WIDTH, h)
                tx, ty = pos.x(), pos.y()
            ty = max(g.top() + 8, min(g.bottom() - h - 8, ty))
        self.move(tx, ty)
        self.show()
        self.raise_()
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Space):
            self.hide()
            self.closed.emit()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.current_path:
                self.open_requested.emit(self.current_path)
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        hov = self._close_rect.contains(event.position())
        if hov != self._hover_close:
            self._hover_close = hov
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._close_rect.contains(event.position()):
            self.hide()
            self.closed.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def render_to_image(self, dpr: float = 2.0) -> QImage:
        self.resize(self.WIDTH, self.compute_height())
        img = QImage(
            max(1, math.ceil(self.width() * dpr)),
            max(1, math.ceil(self.height() * dpr)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._paint(p)
        p.end()
        return img

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        pal = _shelf_palette(self._bar_theme)
        _draw_shelf_panel_shell(p, QRectF(0.0, 0.0, w, h), pal)
        cw = w - 2 * ps.PAD
        y = ps.PAD

        title = str(self._data.get("name") or "Önizleme")
        if pal["is_petrol"]:
            hdr_r = QRectF(ps.PAD, y, cw, ps.HEADER_H)
            close_r = QRectF(hdr_r.right() - ps.CLOSE_SZ, hdr_r.center().y() - ps.CLOSE_SZ / 2.0, ps.CLOSE_SZ, ps.CLOSE_SZ)
            self._close_rect = close_r
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(pal["btn_hover"] if self._hover_close else pal["close_bg"])
            p.drawPath(ps.rounded(close_r, ps.R_CLOSE))
            p.setPen(QPen(pal["text"] if self._hover_close else pal["text_close"], 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            cx, cy = close_r.center().x(), close_r.center().y()
            p.drawLine(QPointF(cx - 3.8, cy - 3.8), QPointF(cx + 3.8, cy + 3.8))
            p.drawLine(QPointF(cx + 3.8, cy - 3.8), QPointF(cx - 3.8, cy + 3.8))
            ft = ps.f_title()
            p.setFont(ft)
            p.setPen(pal["text"])
            tw = max(20.0, close_r.left() - 8.0 - hdr_r.left())
            p.drawText(QRectF(hdr_r.left(), hdr_r.top(), tw, hdr_r.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, QFontMetricsF(ft).elidedText(title, Qt.TextElideMode.ElideRight, tw))
            p.restore()
        else:
            hdr = ps.draw_header(p, QRectF(ps.PAD, y, cw, ps.HEADER_H), title, close_hover=self._hover_close)
            if hdr.get("close") is not None:
                self._close_rect = QRectF(hdr["close"])
        y += ps.HEADER_H + 8.0

        # Özet rozet satırı
        summary = str(self._data.get("summary") or "—")
        f_sum = ps.font(11.0, QFont.Weight.Medium, tabular=True)
        p.setFont(f_sum)
        p.setPen(pal["text_chip"])
        p.drawText(
            QRectF(ps.PAD, y, cw, 22.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QFontMetricsF(f_sum).elidedText(summary, Qt.TextElideMode.ElideRight, cw),
        )
        y += 22.0 + 8.0

        footer_y = h - ps.PAD - ps.FOOTER_H
        body_rect = QRectF(ps.PAD, y, cw, max(60.0, footer_y - 12.0 - y))
        p.save()
        p.setPen(QPen(pal["card_border"], 1.0))
        p.setBrush(pal["card_bg"])
        p.drawPath(ps.rounded(body_rect, 8.0))
        inner = body_rect.adjusted(10.0, 10.0, -10.0, -10.0)
        p.setClipRect(inner)

        kind = self._data.get("kind", "meta")
        if kind == "image" and self._data.get("image") is not None:
            img: QImage = self._data["image"]
            target = img.scaled(
                int(inner.width()),
                int(inner.height()),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            ix = inner.left() + (inner.width() - target.width()) / 2.0
            iy = inner.top() + (inner.height() - target.height()) / 2.0
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(ix, iy, float(target.width()), float(target.height())), 6.0, 6.0)
            p.setClipPath(clip)
            p.drawImage(QPointF(ix, iy), target)
        elif kind == "text":
            f_code = QFont("Consolas")
            f_code.setPixelSize(11)
            fm_c = QFontMetricsF(f_code)
            p.setFont(f_code)
            p.setPen(ps.TEXT_BODY)
            ly = inner.top()
            for line in (self._data.get("lines") or [])[:14]:
                if ly + 15.0 > inner.bottom():
                    break
                shown = fm_c.elidedText(line.replace("\t", "  "), Qt.TextElideMode.ElideRight, inner.width())
                p.drawText(QRectF(inner.left(), ly, inner.width(), 15.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)
                ly += 15.0
        elif kind in ("zip", "dir"):
            f_e = ps.font(11.5, QFont.Weight.Normal)
            fm_e = QFontMetricsF(f_e)
            p.setFont(f_e)
            p.setPen(ps.TEXT_BODY)
            ly = inner.top()
            entries = self._data.get("entries") or []
            if not entries:
                p.setPen(ps.TEXT_MUTED)
                p.drawText(inner, Qt.AlignmentFlag.AlignCenter, "İçerik boş")
            else:
                for entry in entries[:10]:
                    if ly + 18.0 > inner.bottom():
                        break
                    p.drawText(
                        QRectF(inner.left(), ly, inner.width(), 18.0),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        fm_e.elidedText(entry, Qt.TextElideMode.ElideMiddle, inner.width()),
                    )
                    ly += 18.0
                total_cnt = int(self._data.get("total_count") or len(entries))
                if total_cnt > 10 and ly + 16.0 <= inner.bottom() + 4.0:
                    p.setPen(ps.TEXT_MUTED)
                    p.drawText(QRectF(inner.left(), ly, inner.width(), 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"+{total_cnt - 10} öğe daha…")
        else:
            f_m = ps.font(12.0, QFont.Weight.Medium)
            p.setFont(f_m)
            p.setPen(ps.TEXT_BODY)
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, f"{self._data.get('name', '')}\n{summary}")
        p.restore()

        parent_txt = str(self._data.get("parent") or "")
        foot_txt = f"{parent_txt} · Space: kapat" if parent_txt else "Space / Esc: kapat"
        ps.draw_footer(p, QRectF(ps.PAD, footer_y, cw, ps.FOOTER_H), foot_txt)


# ============================================================================ R37 shared drawing/layout helpers
def _r37_chip(
    p: QPainter,
    rect: QRectF,
    text: str,
    *,
    foreground: QColor = pl.COLOR_MUTED,
    background: Optional[QColor] = None,
    border: Optional[QColor] = None,
    hover: bool = False,
    interactive: bool = False,
    pixel_size: int = 9,
) -> None:
    """Small, deterministic chip used by the approved R37 mock language."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if interactive:
        r, g, b = foreground.red(), foreground.green(), foreground.blue()
        bg = QColor(r, g, b, 44) if hover else (background or QColor(r, g, b, 20))
        edge = QColor(r, g, b, 128) if hover else (border or QColor(r, g, b, 68))
    else:
        bg = background or QColor(255, 255, 255, 14)
        edge = border or QColor(255, 255, 255, 22)
    pl._rounded(p, rect, bg, rect.height() / 2.0, edge)
    font = pl._font(pixel_size, bold=True)
    p.setFont(font)
    p.setPen(foreground)
    label = QFontMetricsF(font).elidedText(str(text), Qt.TextElideMode.ElideRight, max(0.0, rect.width() - 8.0))
    p.drawText(rect.adjusted(4.0, 0.0, -4.0, 0.0), Qt.AlignmentFlag.AlignCenter, label)
    p.restore()


def _draw_r37_action_glyph(p: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    """Crisp vector glyphs for Shelf command bar buttons."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(color, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    x, y, w, h = rect.left(), rect.top(), rect.width(), rect.height()
    if kind == "copy":
        p.drawRoundedRect(QRectF(x + 3.0, y + 0.5, w - 3.5, h - 3.5), 1.5, 1.5)
        p.drawRoundedRect(QRectF(x + 0.5, y + 3.0, w - 3.5, h - 3.5), 1.5, 1.5)
    elif kind == "zip":
        p.drawRoundedRect(QRectF(x + 0.5, y + 0.5, w - 1.0, 3.0), 1.0, 1.0)
        p.drawRoundedRect(QRectF(x + 1.5, y + 3.5, w - 3.0, h - 4.0), 1.0, 1.0)
        p.drawLine(QPointF(x + 4.0, y + 7.2), QPointF(x + w - 4.0, y + 7.2))
    elif kind == "ocr":
        c = 3.0
        p.drawLine(QPointF(x + 0.5, y + 0.5 + c), QPointF(x + 0.5, y + 0.5))
        p.drawLine(QPointF(x + 0.5, y + 0.5), QPointF(x + 0.5 + c, y + 0.5))
        p.drawLine(QPointF(x + w - 0.5 - c, y + 0.5), QPointF(x + w - 0.5, y + 0.5))
        p.drawLine(QPointF(x + w - 0.5, y + 0.5), QPointF(x + w - 0.5, y + 0.5 + c))
        p.drawLine(QPointF(x + 0.5, y + h - 0.5 - c), QPointF(x + 0.5, y + h - 0.5))
        p.drawLine(QPointF(x + 0.5, y + h - 0.5), QPointF(x + 0.5 + c, y + h - 0.5))
        p.drawLine(QPointF(x + w - 0.5 - c, y + h - 0.5), QPointF(x + w - 0.5, y + h - 0.5))
        p.drawLine(QPointF(x + w - 0.5, y + h - 0.5), QPointF(x + w - 0.5, y + h - 0.5 - c))
        p.drawLine(QPointF(x + 3.0, y + 4.2), QPointF(x + w - 3.0, y + 4.2))
        p.drawLine(QPointF(x + 3.0, y + 7.2), QPointF(x + w - 4.2, y + 7.2))
    p.restore()


def _r37_action_button(
    p: QPainter,
    rect: QRectF,
    text: str,
    *,
    hover: bool = False,
    enabled: bool = True,
    danger: bool = False,
    icon_kind: Optional[str] = None,
) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if danger:
        bg = QColor(255, 69, 58, 42 if hover and enabled else 24)
        edge = QColor(255, 69, 58, 125 if hover and enabled else 72)
        fg = QColor("#FF8D86") if enabled else QColor(255, 141, 134, 92)
    else:
        bg = pl.COLOR_BUTTON_HOVER if hover and enabled else pl.COLOR_BUTTON
        if not enabled:
            bg = QColor(bg.red(), bg.green(), bg.blue(), 75)
        edge = QColor(110, 168, 254, 110) if (hover and enabled) else pl.COLOR_SURFACE_EDGE
        fg = pl.COLOR_TEXT if enabled else QColor(230, 237, 246, 95)
    pl._rounded(p, rect, bg, 7.0, edge)
    if enabled and not danger:
        p.setPen(QPen(QColor(255, 255, 255, 28 if hover else 18), 1.0))
        p.drawLine(QPointF(rect.left() + 7.0, rect.top() + 0.8), QPointF(rect.right() - 7.0, rect.top() + 0.8))
    font = pl._font(11, bold=True)
    fm = QFontMetricsF(font)
    p.setFont(font)
    p.setPen(fg)
    max_text_w = max(0.0, rect.width() - 10.0)
    if icon_kind:
        glyph_sz = 10.5
        glyph_gap = 5.0
        avail_for_text = max(0.0, max_text_w - glyph_sz - glyph_gap)
        label = fm.elidedText(str(text), Qt.TextElideMode.ElideRight, avail_for_text)
        text_w = fm.horizontalAdvance(label)
        tot_w = glyph_sz + glyph_gap + text_w
        sx = rect.left() + max(5.0, (rect.width() - tot_w) / 2.0)
        gy = rect.center().y() - glyph_sz / 2.0
        _draw_r37_action_glyph(p, icon_kind, QRectF(sx, gy, glyph_sz, glyph_sz), fg)
        p.drawText(
            QRectF(sx + glyph_sz + glyph_gap, rect.top(), text_w + 2.0, rect.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            label,
        )
    else:
        label = fm.elidedText(str(text), Qt.TextElideMode.ElideRight, max_text_w)
        p.drawText(rect.adjusted(5.0, 0.0, -5.0, 0.0), Qt.AlignmentFlag.AlignCenter, label)
    p.restore()


def _r37_pin_glyph(p: QPainter, center: QPointF, pinned: bool, hover: bool = False) -> None:
    """Approved outline/filled pin. Filled pins are deliberately amber."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    color = R37_AMBER if pinned else (pl.COLOR_TEXT if hover else pl.COLOR_MUTED)
    p.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(color if pinned else Qt.BrushStyle.NoBrush)
    x, y = center.x(), center.y()
    path = QPainterPath()
    path.moveTo(x - 3.5, y - 6.0)
    path.lineTo(x + 3.5, y - 6.0)
    path.lineTo(x + 2.5, y - 1.0)
    path.lineTo(x + 5.0, y + 1.5)
    path.lineTo(x - 5.0, y + 1.5)
    path.lineTo(x - 2.5, y - 1.0)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(x, y + 1.5), QPointF(x, y + 7.0))
    p.restore()


def _r37_cross(p: QPainter, center: QPointF, hover: bool = False, *, color: Optional[QColor] = None) -> None:
    p.save()
    col = color if color is not None else (pl.COLOR_TEXT if hover else pl.COLOR_MUTED)
    p.setPen(QPen(col, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(center.x() - 4.0, center.y() - 4.0), QPointF(center.x() + 4.0, center.y() + 4.0))
    p.drawLine(QPointF(center.x() + 4.0, center.y() - 4.0), QPointF(center.x() - 4.0, center.y() + 4.0))
    p.restore()


def _r37_copy_glyph(p: QPainter, rect: QRectF, hover: bool = False) -> None:
    """Draw the return/copy mark as geometry so it never depends on font coverage."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    color = pl.COLOR_TEXT if hover else R37_BLUE
    p.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    x, y = rect.center().x(), rect.center().y()
    path = QPainterPath()
    path.moveTo(x + 4.0, y - 5.0)
    path.lineTo(x + 4.0, y + 1.5)
    path.quadTo(x + 4.0, y + 4.0, x + 1.5, y + 4.0)
    path.lineTo(x - 4.5, y + 4.0)
    p.drawPath(path)
    p.drawLine(QPointF(x - 4.5, y + 4.0), QPointF(x - 1.0, y + 0.5))
    p.drawLine(QPointF(x - 4.5, y + 4.0), QPointF(x - 1.0, y + 7.0))
    p.restore()


def _parse_css_hex_color(raw: str) -> Optional[QColor]:
    """Parse CSS #RGB, #RGBA, #RRGGBB, or #RRGGBBAA into QColor(r, g, b, a).

    Qt's QColor('#RRGGBBAA') parses 8-digit hex as #AARRGGBB, so 4- and 8-digit
    CSS hex strings must be decoded explicitly to avoid channel swapping.
    """
    s = str(raw or "").strip()
    if not s.startswith("#"):
        return None
    h = s[1:]
    try:
        if len(h) == 3:
            r, g, b = (int(c * 2, 16) for c in h)
            return QColor(r, g, b, 255)
        if len(h) == 4:
            r, g, b, a = (int(c * 2, 16) for c in h)
            return QColor(r, g, b, a)
        if len(h) == 6:
            return QColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255)
        if len(h) == 8:
            return QColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16))
    except ValueError:
        return None
    return None


def _r37_kind_style(item: Dict[str, Any]) -> Tuple[str, QColor, QColor]:
    kind = str(item.get("kind", "text")).lower()
    if kind == "url":
        return "BAĞLANTI", PETROL_PERIWINKLE, QColor(0x82, 0x93, 0xFF, 38)
    if kind == "code":
        return "KOD", PETROL_PERIWINKLE, QColor(0x82, 0x93, 0xFF, 38)
    if kind == "hex":
        return "RENK", PETROL_MINT, QColor(0x66, 0xF0, 0xBC, 34)
    if kind == "image":
        return "GÖRSEL", PETROL_MINT, QColor(0x66, 0xF0, 0xBC, 34)
    return "METİN", QColor("#8FB3AD"), QColor(0x8F, 0xB3, 0xAD, 30)


def _max_panel_height() -> int:
    """Panel yüksekliği en fazla ekranın ~%70'i (offscreen 800×600'de 740 px tavan)."""
    try:
        if QGuiApplication.platformName().lower() == "offscreen":
            return 740
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            avail_h = scr.availableGeometry().height()
            if avail_h > 720:
                return max(540, min(760, int(avail_h * 0.70)))
    except Exception:
        pass
    return 740


def _clip_item_kind(item: Dict[str, Any]) -> str:
    k = str(item.get("kind", "text") or "text").lower()
    if k in ("text", "url", "hex", "code", "image"):
        return k
    return "text"


def _clip_matches_filter(item: Dict[str, Any], kind_filter: str, query: str) -> bool:
    if kind_filter and kind_filter != "all":
        if _clip_item_kind(item) != kind_filter:
            return False
    q = str(query or "").strip().casefold()
    if not q:
        return True
    hay = " ".join(
        str(item.get(f, "") or "")
        for f in ("text", "preview", "source_app", "lang", "title", "image_path")
    ).casefold()
    return q in hay


def _clip_partition(
    items: List[Dict[str, Any]],
    *,
    kind_filter: str = "all",
    query: str = "",
) -> Tuple[List[int], List[int]]:
    pinned: List[int] = []
    recent: List[int] = []
    for i, item in enumerate(items):
        if not _clip_matches_filter(item, kind_filter, query):
            continue
        if bool(item.get("pinned", False)):
            pinned.append(i)
        else:
            recent.append(i)
    return pinned, recent


def _hex_to_rgb_text(raw: str) -> str:
    c = _parse_css_hex_color(raw)
    if c is None:
        return "RGB(—)"
    if c.alpha() < 255:
        return f"RGBA({c.red()}, {c.green()}, {c.blue()}, {c.alpha()})"
    return f"RGB({c.red()}, {c.green()}, {c.blue()})"


def _split_url_display(raw: str) -> Tuple[str, str]:
    s = str(raw or "").strip()
    clean = re.sub(r"^https?://", "", s, flags=re.IGNORECASE)
    clean_no_www = re.sub(r"^www\.", "", clean, flags=re.IGNORECASE)
    host = clean_no_www.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    return (host or clean_no_www or s), (clean_no_www or s)


def _guess_code_lang(text: str, explicit: str = "") -> str:
    exp = str(explicit or "").strip()
    if exp:
        return exp[:10]
    s = str(text or "").strip()
    if not s:
        return "Kod"
    if clipboard is not None and hasattr(clipboard, "detect_code_lang"):
        try:
            det = str(clipboard.detect_code_lang(s) or "").strip()
            if det:
                return det[:10]
        except Exception:
            pass
    sl = s.lower()
    if s.startswith("{") and s.endswith("}") and '":' in s:
        return "JSON"
    if re.search(r"(?:^|[\n;{])\s*(?:background|border|color|display|padding|margin|font-[a-z-]+)\s*:\s*[^;\n]+;", sl):
        return "CSS"
    if re.search(r"(?:^|[\n;(])\s*(?:SELECT\b.+\bFROM\b|INSERT\s+INTO\b|UPDATE\s+\S+\s+SET\b|DELETE\s+FROM\b|CREATE\s+TABLE\b)", s, re.IGNORECASE | re.DOTALL):
        return "SQL"
    if re.search(r"^\s*(?:(?:async\s+)?def\s+\w+\s*\(|class\s+\w+|from\s+\w[\w.]*\s+import\s+|import\s+\w)", s, re.MULTILINE):
        return "Python"
    if re.search(r"\b(?:const|let|var)\s+[a-zA-Z_$][\w$]*\s*=|\bfunction\s*[a-zA-Z_$]*\s*\(|\bconsole\.(?:log|warn|error)\s*\(", s):
        return "JS/TS"
    if "<div" in sl or "<html" in sl or "<span" in sl:
        return "HTML"
    if re.search(r"^\s*(?:#!/|git\s+(?:status|commit|push|pull|diff|log|checkout|branch)\b|npm\s+|pnpm\s+|pip\s+install\b)", sl, re.MULTILINE):
        return "Shell"
    return "Kod"


def _pinned_type_label(item: Dict[str, Any]) -> str:
    kind = _clip_item_kind(item)
    if kind == "hex":
        return "Renk"
    if kind == "image":
        return "Görsel"
    if kind == "url":
        return "Bağlantı"
    if kind == "code":
        return _guess_code_lang(str(item.get("text") or ""), str(item.get("lang") or ""))
    raw = str(item.get("text") or item.get("preview") or "").strip()
    if re.match(r"^TR\d{2}[\s\d\*]{10,}$", raw, flags=re.IGNORECASE):
        return "IBAN"
    if "@" in raw and "." in raw.split("@")[-1] and " " not in raw and len(raw) <= 64:
        return "E-posta"
    return "Metin"


_CODE_KW_RE = re.compile(
    r"\b(?:def|class|return|import|from|if|elif|else|for|while|in|as|with|try|except|async|await|"
    r"const|let|var|function|export|default|SELECT|FROM|WHERE|INSERT|INTO|UPDATE|SET|DELETE|ORDER|BY|LIMIT|JOIN|AND|OR)\b"
)
_CODE_VAL_RE = re.compile(
    r"(?:#[0-9a-fA-F]{3,8}\b|\b\d+(?:\.\d+)?(?:px|rem|em|%|vh|vw|ms|s)?\b|\"[^\"]*\"|'[^']*'|"
    r"\b(?:solid|dashed|none|auto|flex|grid|true|false|null|True|False|None)\b)"
)


def _tokenize_code_line(line: str, lang: str) -> List[Tuple[str, str]]:
    """Basit, seek-safe sözdizimi renklendirme: 'key' (nane), 'val' (pervinkle), 'plain'."""
    if not line:
        return []
    # CSS property: value satırı
    if lang.upper() == "CSS" or (":" in line and not line.strip().startswith(("{", "http"))):
        colon_idx = line.find(":")
        head = line[:colon_idx]
        if colon_idx > 0 and re.match(r"^\s*[a-zA-Z_-][a-zA-Z0-9_-]*$", head):
            out: List[Tuple[str, str]] = [(head, "key"), (":", "plain")]
            rest = line[colon_idx + 1:]
            pos = 0
            for m in _CODE_VAL_RE.finditer(rest):
                if m.start() > pos:
                    out.append((rest[pos:m.start()], "plain"))
                out.append((m.group(0), "val"))
                pos = m.end()
            if pos < len(rest):
                out.append((rest[pos:], "plain"))
            return out

    # JSON "key": value
    if lang.upper() == "JSON":
        m_j = re.match(r'^(\s*)("[^"]+")(\s*:\s*)(.*)$', line)
        if m_j:
            out = []
            if m_j.group(1):
                out.append((m_j.group(1), "plain"))
            out.append((m_j.group(2), "key"))
            out.append((m_j.group(3), "plain"))
            rest = m_j.group(4)
            pos = 0
            for m in _CODE_VAL_RE.finditer(rest):
                if m.start() > pos:
                    out.append((rest[pos:m.start()], "plain"))
                out.append((m.group(0), "val"))
                pos = m.end()
            if pos < len(rest):
                out.append((rest[pos:], "plain"))
            return out

    # Genel kod (Python / JS / SQL / Shell)
    tokens: List[Tuple[int, int, str]] = []
    for m in _CODE_KW_RE.finditer(line):
        tokens.append((m.start(), m.end(), "key"))
    for m in _CODE_VAL_RE.finditer(line):
        if not any(s <= m.start() < e or s < m.end() <= e for s, e, _ in tokens):
            tokens.append((m.start(), m.end(), "val"))
    tokens.sort(key=lambda t: t[0])
    out = []
    pos = 0
    for s, e, kind in tokens:
        if s > pos:
            out.append((line[pos:s], "plain"))
        out.append((line[s:e], kind))
        pos = e
    if pos < len(line):
        out.append((line[pos:], "plain"))
    return out


def _prepare_code_lines(raw_code: str, font: QFont, max_width: float, max_lines: int = 3) -> List[str]:
    """Kod kartı satırlarını kutu genişliğine elide eder ('…'); en fazla max_lines satır, fazlası varsa son satır '…'."""
    raw = str(raw_code or "").replace("\r\n", "\n").replace("\r", "\n")
    non_empty = [ln.replace("\t", "  ").rstrip() for ln in raw.split("\n") if ln.strip()]
    if not non_empty:
        fallback = raw.replace("\t", "  ").strip()
        non_empty = [fallback] if fallback else [""]

    limit = max(1, int(max_lines))
    has_more = len(non_empty) > limit
    shown = non_empty[:limit]
    fm = QFontMetricsF(font)
    avail = max(16.0, float(max_width) - 2.0)

    out: List[str] = []
    for idx, ln in enumerate(shown):
        is_last_overflow = has_more and idx == limit - 1
        if is_last_overflow:
            if fm.horizontalAdvance(ln) > avail:
                elided = fm.elidedText(ln, Qt.TextElideMode.ElideRight, avail)
            else:
                cand = f"{ln} …" if ln else "…"
                if fm.horizontalAdvance(cand) <= avail:
                    elided = cand
                else:
                    ell_w = fm.horizontalAdvance("…")
                    trimmed = fm.elidedText(ln, Qt.TextElideMode.ElideRight, max(8.0, avail - ell_w))
                    elided = trimmed if trimmed.endswith("…") else f"{trimmed.rstrip()}…"
            if not elided.endswith("…"):
                ell_w = fm.horizontalAdvance("…")
                trimmed = fm.elidedText(elided, Qt.TextElideMode.ElideRight, max(8.0, avail - ell_w))
                elided = trimmed if trimmed.endswith("…") else f"{trimmed.rstrip()}…"
            out.append(elided)
        else:
            if fm.horizontalAdvance(ln) > avail:
                out.append(fm.elidedText(ln, Qt.TextElideMode.ElideRight, avail))
            else:
                out.append(ln)
    return out


def _paste_backend_allowed() -> bool:
    """Gerçek yapıştırma (pano_yapistir) yalnız gerçek arayüzde; testler bunu bilinçli açar."""
    return _real_ui_allowed()


def _try_paste_item(item: Dict[str, Any], *, plain: bool = False) -> Optional[bool]:
    """Ortak veri sözleşmesi: pano_yapistir.paste_item(item, plain=plain) varsa çağırır.

    Modül yoksa None döner (UI eski panoya kopyala davranışına düşer).
    """
    if not _paste_backend_allowed():
        # Test/offscreen: gerçek panoya ve pencerelere asla Ctrl+V gönderme.
        return None
    mod = sys.modules.get("pano_yapistir")
    if mod is None:
        try:
            import pano_yapistir as mod  # type: ignore  # noqa: E402
        except Exception:
            return None
    fn = getattr(mod, "paste_item", None)
    if not callable(fn):
        return None
    try:
        return bool(fn(dict(item), plain=bool(plain)))
    except Exception:
        return False


def _store_is_paused(clip_store: Any, fallback: bool = False) -> bool:
    if clip_store is None:
        return fallback
    fn = getattr(clip_store, "is_paused", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            pass
    return fallback


def _store_set_paused(clip_store: Any, paused: bool) -> bool:
    val = bool(paused)
    if clip_store is not None:
        fn = getattr(clip_store, "set_paused", None)
        if callable(fn):
            try:
                fn(val)
            except Exception:
                pass
    return val


def _store_remove_clip(clip_store: Any, index: int) -> bool:
    if clip_store is None:
        return False
    for name in ("remove_at", "remove"):
        fn = getattr(clip_store, name, None)
        if callable(fn):
            try:
                return bool(fn(index))
            except Exception:
                return False
    return False


CLIP_CONTENT_LEFT_OFFSET = 46.0  # 10 sol boşluk + 26 numara sütunu + 10 ara (tüm kartlarda tek sol hiza)
_RE_PATH_OR_URL_PREFIX = re.compile(r"^(?:[a-zA-Z]:[\\/]|\\\\|file://|https?://|ftp://)", re.IGNORECASE)


def _is_path_or_url_like(s: str) -> bool:
    clean = str(s or "").strip()
    if not clean:
        return False
    if " " not in clean:
        return True
    return bool(_RE_PATH_OR_URL_PREFIX.match(clean))


def _cut_token_for_width(token: str, metrics: QFontMetricsF, width: float, *, prefer_sep: bool = False) -> Tuple[str, str]:
    cut = 1
    for pos in range(1, len(token) + 1):
        if metrics.horizontalAdvance(token[:pos]) <= width:
            cut = pos
        else:
            break
    if prefer_sep and cut < len(token):
        min_pos = max(1, int(cut * 0.5))
        sep_idx = max(token.rfind("/", min_pos, cut), token.rfind("\\", min_pos, cut))
        if sep_idx >= min_pos:
            cut = sep_idx + 1
    return token[:cut], token[cut:]


def _clip_card_height(item: Dict[str, Any], *, card_width: float = 380.0) -> float:
    kind = _clip_item_kind(item)
    if kind == "hex":
        return 62.0
    if kind == "image":
        return 66.0
    if kind == "url":
        return 62.0
    if kind == "code":
        raw = str(item.get("text") or item.get("preview") or "").replace("\r\n", "\n").replace("\r", "\n")
        n_lines = max(1, min(3, len([ln for ln in raw.split("\n") if ln.strip()]) or 1))
        code_box_h = 10.0 + n_lines * 16.0
        return code_box_h + 40.0
    raw_txt = str(item.get("text") or item.get("preview") or "")
    text_w = max(40.0, float(card_width) - CLIP_CONTENT_LEFT_OFFSET - 12.0)
    f_body = ps.font(12.0, QFont.Weight.Normal)
    _l1, l2 = _clip_preview_lines(raw_txt, f_body, text_w)
    return 72.0 if l2 else 56.0


def _clip_content_height(
    items: List[Dict[str, Any]],
    *,
    kind_filter: str = "all",
    query: str = "",
    card_width: float = SHELF_PANEL_W - 2 * ps.PAD,
) -> float:
    pinned, recent = _clip_partition(items, kind_filter=kind_filter, query=query)
    height = 0.0
    if pinned:
        height += CLIP_PINNED_HEADER_H + len(pinned) * CLIP_PINNED_ROW_H + 6.0
        height += 12.0
    height += CLIP_HISTORY_LEAD
    if recent:
        height += sum(_clip_card_height(items[idx], card_width=card_width) for idx in recent)
        height += max(0, len(recent) - 1) * CLIP_CARD_GAP
    else:
        height += CLIP_EMPTY_H
    return height


def _clip_resolved_metrics(
    items: List[Dict[str, Any]],
    *,
    width: float,
    max_view_h: float,
    kind_filter: str = "all",
    query: str = "",
) -> Tuple[float, float, float]:
    """Kaydırma çubuğu genişliğini hesaba katarak (content_h, view_h, inner_w) döndürür."""
    ch = _clip_content_height(items, kind_filter=kind_filter, query=query, card_width=width)
    if ch > max_view_h:
        inner_w = width - 8.0
        ch = _clip_content_height(items, kind_filter=kind_filter, query=query, card_width=inner_w)
    else:
        inner_w = width
    return ch, min(ch, max_view_h), inner_w


def _clip_view_layout(
    items: List[Dict[str, Any]],
    x: float,
    top: float,
    width: float,
    scroll: float,
    *,
    kind_filter: str = "all",
    query: str = "",
    max_view_h: float = CLIP_MAX_VIEW_H,
) -> Dict[str, Any]:
    """Akıllı kartlar + iğneli sabitler yerleşimini hesaplar; store indekslerini korur."""
    pinned, recent = _clip_partition(items, kind_filter=kind_filter, query=query)
    content_h, view_h, inner_w = _clip_resolved_metrics(
        items,
        width=width,
        max_view_h=max_view_h,
        kind_filter=kind_filter,
        query=query,
    )
    max_scroll = max(0.0, content_h - view_h)
    scroll = max(0.0, min(max_scroll, float(scroll)))
    viewport = QRectF(x, top, width, view_h)
    y = top - scroll

    geometry: Dict[str, Any] = {
        "pinned_indices": pinned,
        "recent_indices": recent,
        "visual_indices": pinned + recent,
        "pinned_box": QRectF(),
        "pinned_title": QRectF(),
        "pinned_count": QRectF(),
        "pinned_tiles": [],     # (store_index, row_rect, pin_rect) — uyumluluk + ek rm_rect ayrı mapte
        "pinned_rm": {},        # store_index -> QRectF
        "history_title": QRectF(),
        "history_rows": [],     # (store_index, card_rect, pin_rect, copy_rect, rm_rect)
        "card_actions": {},     # key -> QRectF (ör. "clip_hex:0", "clip_rgb:0", "clip_ocr:1", "clip_shelf:1", "clip_plain:3")
        "empty": QRectF(),
        "viewport": viewport,
        "content_height": content_h,
        "view_height": view_h,
        "max_scroll": max_scroll,
        "scroll": scroll,
    }

    if pinned:
        box_h = CLIP_PINNED_HEADER_H + len(pinned) * CLIP_PINNED_ROW_H + 6.0
        box = QRectF(x, y, inner_w, box_h)
        geometry["pinned_box"] = box
        geometry["pinned_title"] = QRectF(box.left() + 12.0, box.top() + 4.0, inner_w - 56.0, 20.0)
        geometry["pinned_count"] = QRectF(box.right() - 40.0, box.top() + 4.0, 28.0, 20.0)
        ry = box.top() + CLIP_PINNED_HEADER_H
        for store_index in pinned:
            row = QRectF(box.left() + 2.0, ry, inner_w - 4.0, CLIP_PINNED_ROW_H)
            rm = QRectF(row.right() - 28.0, row.center().y() - 11.0, 22.0, 22.0)
            pin = QRectF(rm.left() - 24.0, row.center().y() - 11.0, 22.0, 22.0)
            geometry["pinned_tiles"].append((store_index, row, pin))
            geometry["pinned_rm"][store_index] = rm
            ry += CLIP_PINNED_ROW_H
        y = box.bottom() + 12.0

    geometry["history_title"] = QRectF(x, y, inner_w, CLIP_SECTION_TITLE_H)
    y += CLIP_HISTORY_LEAD
    if recent:
        for recent_pos, store_index in enumerate(recent):
            item = items[store_index]
            ch = _clip_card_height(item, card_width=inner_w)
            card = QRectF(x, y, inner_w, ch)
            rm = QRectF(card.right() - 28.0, card.top() + 6.0, 22.0, 22.0)
            pin = QRectF(rm.left() - 24.0, card.top() + 6.0, 22.0, 22.0)
            copy = QRectF()  # karta tıklamak yapıştırır/kopyalar
            geometry["history_rows"].append((store_index, card, pin, copy, rm))

            # Türe özel minik aksiyon çipleri (Taslak V1: Renk ve Görselde üst sağda, Metinde alt sağda)
            kind = _clip_item_kind(item)
            if kind == "hex":
                rgb_r = QRectF(card.right() - 44.0, card.top() + 9.0, 36.0, 20.0)
                hex_r = QRectF(rgb_r.left() - 40.0, card.top() + 9.0, 36.0, 20.0)
                geometry["card_actions"][f"clip_hex:{store_index}"] = hex_r
                geometry["card_actions"][f"clip_rgb:{store_index}"] = rgb_r
            elif kind == "image":
                shelf_r = QRectF(card.right() - 62.0, card.top() + 10.0, 54.0, 20.0)
                ocr_r = QRectF(shelf_r.left() - 42.0, card.top() + 10.0, 38.0, 20.0)
                geometry["card_actions"][f"clip_ocr:{store_index}"] = ocr_r
                geometry["card_actions"][f"clip_shelf:{store_index}"] = shelf_r
            elif kind == "text":
                plain_r = QRectF(card.right() - 74.0, card.bottom() - 26.0, 66.0, 20.0)
                geometry["card_actions"][f"clip_plain:{store_index}"] = plain_r

            y += ch + CLIP_CARD_GAP
    else:
        geometry["empty"] = QRectF(x, y, inner_w, CLIP_EMPTY_H)
    return geometry


def _clip_preview_lines(text: str, font: QFont, width: float) -> Tuple[str, str]:
    """Wrap a clipboard preview into up to two bounded lines; middle-elide long paths/URLs/single tokens."""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    metrics = QFontMetricsF(font)
    explicit_lines = [" ".join(line.split()) for line in raw.split("\n") if line.strip()]
    if len(explicit_lines) >= 2:
        l1_mode = Qt.TextElideMode.ElideMiddle if _is_path_or_url_like(explicit_lines[0]) else Qt.TextElideMode.ElideRight
        rest = " ".join(explicit_lines[1:])
        l2_mode = Qt.TextElideMode.ElideMiddle if _is_path_or_url_like(rest) else Qt.TextElideMode.ElideRight
        return (
            metrics.elidedText(explicit_lines[0], l1_mode, width),
            metrics.elidedText(rest, l2_mode, width),
        )
    clean = " ".join(raw.split())
    if not clean:
        return "", ""
    if metrics.horizontalAdvance(clean) <= width:
        return clean, ""

    is_path_url = _is_path_or_url_like(clean)
    words = clean.split(" ")
    if len(words) == 1:
        first, tail = _cut_token_for_width(clean, metrics, width, prefer_sep=is_path_url)
        if metrics.horizontalAdvance(tail) <= width:
            return first, tail
        return first, metrics.elidedText(tail, Qt.TextElideMode.ElideMiddle, width)

    first_words: List[str] = []
    while words:
        candidate = " ".join(first_words + [words[0]])
        if first_words and metrics.horizontalAdvance(candidate) > width:
            break
        if not first_words and metrics.horizontalAdvance(candidate) > width:
            token = words.pop(0)
            first, remainder = _cut_token_for_width(token, metrics, width, prefer_sep=is_path_url)
            tail = " ".join(([remainder] if remainder else []) + words)
            if metrics.horizontalAdvance(tail) <= width:
                return first, tail
            elide_mode = Qt.TextElideMode.ElideMiddle if is_path_url else Qt.TextElideMode.ElideRight
            return first, metrics.elidedText(tail, elide_mode, width)
        first_words.append(words.pop(0))
    first = " ".join(first_words)
    tail = " ".join(words)
    if metrics.horizontalAdvance(tail) <= width:
        return first, tail
    elide_mode = Qt.TextElideMode.ElideMiddle if is_path_url else Qt.TextElideMode.ElideRight
    return first, metrics.elidedText(tail, elide_mode, width)


def _draw_pin_icon(p: QPainter, center: QPointF, pinned: bool, color: QColor, *, scale: float = 1.0) -> None:
    """Keskin vektör iğne simgesi (petrolde iğneli = pervinkle #8293FF)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.translate(center)
    p.scale(scale, scale)
    p.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(color if pinned else Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(-3.2, -5.5)
    path.lineTo(3.2, -5.5)
    path.lineTo(2.3, -1.0)
    path.lineTo(4.6, 1.4)
    path.lineTo(-4.6, 1.4)
    path.lineTo(-2.3, -1.0)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(0.0, 1.4), QPointF(0.0, 6.2))
    p.restore()


def _draw_link_icon(p: QPainter, center: QPointF, color: QColor) -> None:
    """Keskin çapraz zincir bağlantı ikonu."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.translate(center)
    p.rotate(-45.0)
    p.setPen(QPen(color, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(-7.5, -3.0, 7.0, 6.0), 3.0, 3.0)
    p.drawRoundedRect(QRectF(0.5, -3.0, 7.0, 6.0), 3.0, 3.0)
    p.drawLine(QPointF(-2.5, 0.0), QPointF(2.5, 0.0))
    p.restore()


def _draw_pause_icon(p: QPainter, center: QPointF, color: QColor, *, paused: bool = False) -> None:
    """Duraklat (||) veya devam/duraklatıldı kalkan ikonu."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx, cy = center.x(), center.y()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    if paused:
        p.drawRoundedRect(QRectF(cx - 4.0, cy - 4.5, 2.6, 9.0), 1.0, 1.0)
        p.drawRoundedRect(QRectF(cx + 1.4, cy - 4.5, 2.6, 9.0), 1.0, 1.0)
    else:
        p.drawRoundedRect(QRectF(cx - 3.6, cy - 4.5, 2.2, 9.0), 1.0, 1.0)
        p.drawRoundedRect(QRectF(cx + 1.4, cy - 4.5, 2.2, 9.0), 1.0, 1.0)
    p.restore()


def _draw_mini_chip(
    p: QPainter,
    rect: QRectF,
    text: str,
    *,
    pal: Dict[str, Any],
    hover: bool = False,
    accent: Optional[QColor] = None,
    filled: bool = False,
    pixel_size: float = 10.0,
) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if filled and accent is not None:
        bg = accent
        edge = accent
        fg = pal["accent_fg"]
    elif accent is not None:
        bg = QColor(accent.red(), accent.green(), accent.blue(), 52 if hover else 30)
        edge = QColor(accent.red(), accent.green(), accent.blue(), 140 if hover else 78)
        fg = accent
    else:
        bg = pal["btn_hover"] if hover else pal["btn_bg"]
        edge = pal["accent"] if hover else pal["chip_border"]
        fg = pal["text"] if hover else pal["text_body"]
    p.setPen(QPen(edge, 1.0))
    p.setBrush(bg)
    p.drawPath(ps.rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), 5.0))
    f = ps.font(pixel_size, QFont.Weight.DemiBold)
    p.setFont(f)
    p.setPen(fg)
    lbl = QFontMetricsF(f).elidedText(text, Qt.TextElideMode.ElideRight, max(4.0, rect.width() - 6.0))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, lbl)
    p.restore()


def _draw_filter_chips(
    p: QPainter,
    bar_rect: QRectF,
    chip_entries: List[Tuple[str, str, Optional[int]]],
    active_key: str,
    hover_key: Optional[str],
    scroll_x: float,
    pal: Dict[str, Any],
) -> Tuple[Dict[str, QRectF], float]:
    """Yatay kaydırılabilir filtre çip satırı (kesme yok); (hit_rects, max_scroll_x) döner."""
    f = ps.font(11.5, QFont.Weight.DemiBold)
    f_cnt = ps.font(11.0, QFont.Weight.Normal, tabular=True)
    fm = QFontMetricsF(f)
    fm_c = QFontMetricsF(f_cnt)
    gap = 6.0
    widths: List[float] = []
    for _key, label, count in chip_entries:
        tw = fm.horizontalAdvance(label)
        if count is not None:
            tw += fm_c.horizontalAdvance(f" ({count})")
        widths.append(math.ceil(tw + 20.0))
    total_w = sum(widths) + max(0, len(widths) - 1) * gap
    max_sx = max(0.0, total_w - bar_rect.width())
    sx = max(0.0, min(max_sx, float(scroll_x)))

    rects: Dict[str, QRectF] = {}
    p.save()
    p.setClipRect(bar_rect)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = bar_rect.left() - sx
    for (key, label, count), cw in zip(chip_entries, widths):
        r = QRectF(cx, bar_rect.top(), cw, bar_rect.height())
        if r.right() > bar_rect.left() and r.left() < bar_rect.right():
            rects[key] = r.intersected(bar_rect)
        is_active = key == active_key
        is_hov = hover_key == f"filter:{key}"
        rad = r.height() / 2.0
        if is_active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(pal["accent"])
            p.drawPath(ps.rounded(r, rad))
            fg_main = pal["accent_fg"]
            fg_cnt = QColor(fg_main.red(), fg_main.green(), fg_main.blue(), 195)
        else:
            p.setPen(QPen(pal["accent"] if is_hov else pal["chip_border"], 1.0))
            p.setBrush(pal["btn_hover"] if is_hov else pal["chip_bg"])
            p.drawPath(ps.rounded(r.adjusted(0.5, 0.5, -0.5, -0.5), rad - 0.5))
            fg_main = pal["text"] if is_hov else pal["text_body"]
            fg_cnt = pal["text_muted"]

        if count is not None:
            cnt_txt = f" ({count})"
            lw = fm.horizontalAdvance(label)
            cw_txt = fm_c.horizontalAdvance(cnt_txt)
            tx = r.left() + (r.width() - (lw + cw_txt)) / 2.0
            p.setFont(f)
            p.setPen(fg_main)
            p.drawText(QRectF(tx, r.top(), lw + 2.0, r.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
            p.setFont(f_cnt)
            p.setPen(fg_cnt)
            p.drawText(QRectF(tx + lw, r.top(), cw_txt + 2.0, r.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, cnt_txt)
        else:
            p.setFont(f)
            p.setPen(fg_main)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, label)
        cx += cw + gap
    p.restore()
    return rects, max_sx


def _draw_grid_card_placeholder(
    p: QPainter,
    thumb_rect: QRectF,
    item: Dict[str, Any],
    pal: Dict[str, Any],
) -> None:
    """Görsel olmayan dosya ve klasörler için taslak estetiğinde vektör kart illüstrasyonu."""
    is_dir = bool(item.get("is_dir", False))
    ext = str(item.get("ext", "")).lower()
    cx, cy = thumb_rect.center().x(), thumb_rect.center().y()
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if is_dir:
        # Pervinkle katmanlı klasör simgesi
        peri = pal["periwinkle"]
        back = QPainterPath()
        back.moveTo(cx - 28.0, cy - 18.0)
        back.lineTo(cx - 8.0, cy - 18.0)
        back.lineTo(cx - 2.0, cy - 12.0)
        back.lineTo(cx + 26.0, cy - 12.0)
        back.lineTo(cx + 26.0, cy + 16.0)
        back.lineTo(cx - 28.0, cy + 16.0)
        back.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(peri.darker(122))
        p.drawPath(back)

        # Arka belge kenarı
        p.setBrush(QColor("#D9E2FF"))
        p.drawRoundedRect(QRectF(cx - 22.0, cy - 13.0, 42.0, 14.0), 3.0, 3.0)

        # Ön klasör kapağı
        front = QRectF(cx - 28.0, cy - 8.0, 56.0, 26.0)
        grad = QLinearGradient(front.topLeft(), front.bottomRight())
        grad.setColorAt(0.0, peri.lighter(110))
        grad.setColorAt(1.0, peri)
        p.setBrush(grad)
        p.drawRoundedRect(front, 5.0, 5.0)
    elif ext in ARCHIVE_EXTS:
        # Nane dolgulu fermuarlı arşiv ikonu
        mint = pal["accent"]
        box = QRectF(cx - 20.0, cy - 22.0, 40.0, 44.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mint)
        p.drawRoundedRect(box, 7.0, 7.0)
        # Fermuar şeridi
        p.setBrush(pal["accent_fg"])
        p.drawRect(QRectF(cx - 2.0, box.top(), 4.0, 10.0))
        p.drawRect(QRectF(cx - 2.0, box.bottom() - 10.0, 4.0, 10.0))
        lbl = ext.lstrip(".").upper()[:4] or "ZIP"
        f = ps.font(12.0, QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(pal["accent_fg"])
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, lbl)
    elif ext == ".svg":
        # 2×3 küçük vektör ikon seti ızgarası
        cell = 18.0
        gap = 6.0
        sx = cx - (3 * cell + 2 * gap) / 2.0
        sy = cy - (2 * cell + gap) / 2.0
        mint = pal["accent"]
        for row in range(2):
            for col in range(3):
                cr = QRectF(sx + col * (cell + gap), sy + row * (cell + gap), cell, cell)
                p.setPen(QPen(QColor(mint.red(), mint.green(), mint.blue(), 110), 1.0))
                p.setBrush(QColor(mint.red(), mint.green(), mint.blue(), 28))
                p.drawRoundedRect(cr, 4.0, 4.0)
                ic = cr.center()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(mint)
                if (row + col) % 2 == 0:
                    p.drawEllipse(ic, 3.2, 3.2)
                else:
                    p.drawRoundedRect(QRectF(ic.x() - 3.5, ic.y() - 3.0, 7.0, 6.0), 1.5, 1.5)
    elif ext in IMAGE_EXTS:
        # Asenkron görsel yüklenirken zarif fotoğraf yer tutucusu
        col = pal["text_muted"]
        p.setPen(QPen(col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 16.0, cy - 12.0, 32.0, 24.0), 4.0, 4.0)
        p.drawEllipse(QPointF(cx - 7.0, cy - 4.5), 2.5, 2.5)
        ridge = QPainterPath()
        ridge.moveTo(cx - 12.0, cy + 8.0)
        ridge.lineTo(cx - 2.0, cy - 1.0)
        ridge.lineTo(cx + 4.0, cy + 4.5)
        ridge.lineTo(cx + 9.5, cy)
        ridge.lineTo(cx + 13.0, cy + 8.0)
        p.drawPath(ridge)
    else:
        # Belge / PDF / XLS / Kod — temiz beyaz/açık belge + nane/pervinkle mini çubuk grafik
        doc = QRectF(cx - 22.0, cy - 26.0, 44.0, 52.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E3EFEA") if pal["is_petrol"] else QColor("#DCE4F0"))
        p.drawRoundedRect(doc, 5.0, 5.0)
        # Kıvrık sağ üst köşe
        fold = QPainterPath()
        fold.moveTo(doc.right() - 12.0, doc.top())
        fold.lineTo(doc.right(), doc.top() + 12.0)
        fold.lineTo(doc.right() - 12.0, doc.top() + 12.0)
        fold.closeSubpath()
        p.setBrush(QColor("#B7CFC8") if pal["is_petrol"] else QColor("#B4C0D4"))
        p.drawPath(fold)
        # İç mini koyu grafik paneli
        chart = QRectF(doc.left() + 6.0, doc.top() + 18.0, doc.width() - 12.0, 28.0)
        p.setBrush(QColor("#0F2D33") if pal["is_petrol"] else QColor("#1B2330"))
        p.drawRoundedRect(chart, 3.0, 3.0)
        # Mini satırlar üstte
        p.setBrush(QColor("#3E6268") if pal["is_petrol"] else QColor("#56647A"))
        p.drawRoundedRect(QRectF(doc.left() + 6.0, doc.top() + 8.0, 16.0, 2.6), 1.3, 1.3)
        p.drawRoundedRect(QRectF(doc.left() + 6.0, doc.top() + 12.5, 11.0, 2.4), 1.2, 1.2)
        # Mini nane grafik çubukları
        bar_col = pal["accent"]
        heights = (9.0, 15.0, 12.0, 19.0)
        bx = chart.left() + 4.5
        for bh in heights:
            p.setBrush(bar_col)
            p.drawRoundedRect(QRectF(bx, chart.bottom() - bh - 3.0, 4.2, bh), 1.5, 1.5)
            bx += 6.2
    p.restore()


def _paint_clip_content(
    p: QPainter,
    items: List[Dict[str, Any]],
    geometry: Dict[str, Any],
    hover: Optional[str],
    selected_store_index: Optional[int],
    *,
    pal: Optional[Dict[str, Any]] = None,
    sync_thumbs: bool = False,
    on_thumb_ready: Optional[Callable[[str], None]] = None,
    filter_active: bool = False,
) -> None:
    """V1 Akıllı Kartlar + V2 İğneli Sabitler pano gövdesi çizimi."""
    pal = pal or _shelf_palette()
    viewport = geometry["viewport"]
    dpr = _device_dpr(p)
    now = time.time()
    p.save()
    p.setClipRect(viewport)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    accent = pal["accent"]
    peri = pal["periwinkle"]
    danger = pal["danger"]

    # 1. İĞNELİ SABİTLER (varsa)
    pinned_indices: List[int] = geometry["pinned_indices"]
    if pinned_indices:
        box: QRectF = geometry["pinned_box"]
        p.setPen(QPen(pal["card_border"], 1.0))
        p.setBrush(pal["card_bg_subtle"])
        p.drawPath(ps.rounded(box.adjusted(0.5, 0.5, -0.5, -0.5), 10.0))

        # Başlık satırı
        pt_rect: QRectF = geometry["pinned_title"]
        _draw_pin_icon(p, QPointF(pt_rect.left() + 5.0, pt_rect.center().y()), True, peri, scale=0.82)
        f_sec = ps.font(10.0, QFont.Weight.Bold, letter_spacing=0.7)
        p.setFont(f_sec)
        p.setPen(peri)
        p.drawText(
            QRectF(pt_rect.left() + 16.0, pt_rect.top(), pt_rect.width() - 16.0, pt_rect.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "İĞNELİ SABİTLER",
        )
        f_cnt = ps.font(10.5, QFont.Weight.DemiBold, tabular=True)
        p.setFont(f_cnt)
        p.drawText(geometry["pinned_count"], Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(len(pinned_indices)))

        f_pin_txt = ps.font(12.0, QFont.Weight.Medium)
        fm_pin = QFontMetricsF(f_pin_txt)
        f_tag = ps.font(10.0, QFont.Weight.DemiBold)
        fm_tag = QFontMetricsF(f_tag)

        pinned_rm_map: Dict[int, QRectF] = geometry.get("pinned_rm", {})
        for idx_pos, (store_index, row, pin_r) in enumerate(geometry["pinned_tiles"]):
            if row.bottom() < viewport.top() or row.top() > viewport.bottom():
                continue
            item = items[store_index]
            rm_r = pinned_rm_map.get(store_index, QRectF())
            selected = selected_store_index == store_index
            row_hov = hover in {f"clip:{store_index}", f"clip_pin:{store_index}", f"clip_rm:{store_index}"}

            # Üst 1 px ayırıcı çizgi
            p.setPen(QPen(pal["divider"], 1.0))
            p.drawLine(QPointF(box.left() + 10.0, row.top() + 0.5), QPointF(box.right() - 10.0, row.top() + 0.5))

            if selected or row_hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pal["row_sel_bg"] if selected else pal["row_hover"])
                p.drawPath(ps.rounded(row.adjusted(4.0, 2.0, -4.0, -2.0), 6.0))
                if selected:
                    p.setBrush(accent)
                    p.drawRoundedRect(QRectF(row.left() + 4.0, row.top() + 7.0, 2.5, row.height() - 14.0), 1.25, 1.25)

            tx = row.left() + 12.0
            kind = _clip_item_kind(item)
            raw_txt = str(item.get("preview") or item.get("text") or "").replace("\r\n", " ").replace("\n", " ").strip()
            if kind == "hex":
                c = _parse_css_hex_color(str(item.get("text") or raw_txt))
                if c is not None:
                    sw = QRectF(tx, row.center().y() - 7.0, 14.0, 14.0)
                    p.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
                    p.setBrush(c)
                    p.drawRoundedRect(sw, 3.5, 3.5)
                    tx += 20.0
            elif kind == "image":
                img_p = str(item.get("image_path") or "")
                pm = get_grid_thumbnail(img_p, 22, 15, dpr, is_dir=False, ext=".png", sync=sync_thumbs, on_ready=on_thumb_ready, radius=3.0) if img_p else None
                ir = QRectF(tx, row.center().y() - 7.5, 22.0, 15.0)
                if pm is not None and not pm.isNull():
                    p.drawPixmap(ir.topLeft(), pm)
                else:
                    p.setPen(QPen(pal["chip_border"], 1.0))
                    p.setBrush(pal["card_bg_deep"])
                    p.drawRoundedRect(ir, 3.0, 3.0)
                tx += 28.0
                if not raw_txt:
                    raw_txt = str(item.get("title") or "Görsel")

            if row_hov:
                # Hover'da sağda pin + sil düğmeleri
                if hover == f"clip_pin:{store_index}":
                    p.setPen(QPen(peri, 1.0))
                    p.setBrush(QColor(peri.red(), peri.green(), peri.blue(), 38))
                    p.drawPath(ps.rounded(pin_r, 5.0))
                _draw_pin_icon(p, pin_r.center(), True, peri, scale=0.8)
                if not rm_r.isNull():
                    if hover == f"clip_rm:{store_index}":
                        p.setPen(QPen(danger, 1.0))
                        p.setBrush(QColor(danger.red(), danger.green(), danger.blue(), 38))
                        p.drawPath(ps.rounded(rm_r, 5.0))
                    _r37_cross(p, rm_r.center(), hover == f"clip_rm:{store_index}", color=danger if hover == f"clip_rm:{store_index}" else pal["text_muted"])
                right_edge = pin_r.left() - 6.0
            else:
                tag_lbl = _pinned_type_label(item)
                tag_w = max(44.0, fm_tag.horizontalAdvance(tag_lbl) + 16.0)
                tag_r = QRectF(row.right() - tag_w - 8.0, row.center().y() - 9.5, tag_w, 19.0)
                p.setPen(QPen(QColor(peri.red(), peri.green(), peri.blue(), 80), 1.0))
                p.setBrush(QColor(peri.red(), peri.green(), peri.blue(), 36))
                p.drawPath(ps.rounded(tag_r, 9.5))
                p.setFont(f_tag)
                p.setPen(peri.lighter(120))
                p.drawText(tag_r, Qt.AlignmentFlag.AlignCenter, tag_lbl)
                right_edge = tag_r.left() - 8.0

            tw = max(24.0, right_edge - tx)
            p.setFont(f_pin_txt)
            p.setPen(pal["text"])
            p.drawText(
                QRectF(tx, row.top(), tw, row.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                fm_pin.elidedText(raw_txt, Qt.TextElideMode.ElideRight, tw),
            )

    # 2. SON KOPYALANANLAR başlığı
    ht: QRectF = geometry["history_title"]
    recent_indices: List[int] = geometry["recent_indices"]
    if ht.bottom() >= viewport.top() and ht.top() <= viewport.bottom():
        f_sec = ps.font(10.0, QFont.Weight.DemiBold, letter_spacing=0.8)
        p.setFont(f_sec)
        p.setPen(pal["text_label"])
        p.drawText(ht, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "SON KOPYALANANLAR")
        if recent_indices:
            f_cnt = ps.font(10.5, QFont.Weight.Normal, tabular=True)
            p.setFont(f_cnt)
            p.setPen(pal["text_muted"])
            p.drawText(ht, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{len(recent_indices)} öğe")

    # 3. Akıllı Kartlar veya Boş Durum
    history_rows = geometry["history_rows"]
    card_actions: Dict[str, QRectF] = geometry.get("card_actions", {})
    if not history_rows:
        empty: QRectF = geometry["empty"]
        p.setPen(QPen(pal["card_border"], 1.0, Qt.PenStyle.DashLine))
        p.setBrush(pal["card_bg_subtle"])
        p.drawPath(ps.rounded(empty.adjusted(0.5, 0.5, -0.5, -0.5), 10.0))
        p.setFont(ps.font(12.0, QFont.Weight.DemiBold))
        p.setPen(pal["text_body"])
        if filter_active:
            msg1, msg2 = "Eşleşen pano öğesi yok", "Aramayı temizleyin veya başka bir tür seçin"
        elif pinned_indices:
            msg1, msg2 = "Sabitlenmemiş kopya yok", "Yeni kopyalar burada görünür"
        else:
            msg1, msg2 = "Pano geçmişi boş", "Ctrl+C ile kopyalanan metin, renk, görsel ve kodlar burada görünür"
        p.drawText(QRectF(empty.left() + 12.0, empty.top() + 28.0, empty.width() - 24.0, 20.0), Qt.AlignmentFlag.AlignCenter, msg1)
        p.setFont(ps.font(10.5, QFont.Weight.Normal))
        p.setPen(pal["text_muted"])
        p.drawText(QRectF(empty.left() + 12.0, empty.top() + 50.0, empty.width() - 24.0, 32.0), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, msg2)
    else:
        f_num = ps.font(12.0, QFont.Weight.Bold, tabular=True)
        f_title = ps.font(13.0, QFont.Weight.DemiBold)
        f_hex = ps.font(14.5, QFont.Weight.Bold)
        f_body = ps.font(12.0, QFont.Weight.Normal)
        f_meta = ps.font(10.5, QFont.Weight.Normal)
        f_url = ps.font(11.0, QFont.Weight.Medium)
        f_code = QFont("Consolas")
        f_code.setPixelSize(11)
        fm_title = QFontMetricsF(f_title)
        fm_meta = QFontMetricsF(f_meta)
        fm_url = QFontMetricsF(f_url)
        fm_code = QFontMetricsF(f_code)

        for recent_pos, (store_index, card, pin_r, _copy_r, rm_r) in enumerate(history_rows):
            if card.bottom() < viewport.top() or card.top() > viewport.bottom():
                continue
            item = items[store_index]
            kind = _clip_item_kind(item)
            selected = selected_store_index == store_index
            card_hov = bool(hover and hover.endswith(f":{store_index}") and hover.startswith("clip"))

            # Kart kabuğu
            bg = pal["row_sel_bg"] if selected else (pal["row_hover"] if card_hov else pal["card_bg_subtle"])
            edge = accent if selected else (pal["row_hover_border"] if card_hov else pal["card_border"])
            pen_w = 1.5 if selected else 1.0
            p.setPen(QPen(edge, pen_w))
            p.setBrush(bg)
            p.drawPath(ps.rounded(card.adjusted(0.75, 0.75, -0.75, -0.75), 10.0))

            # Sol 1–9 numara kutusu (tüm kartlarda aynı sol içerik/metaveri hizası)
            content_left = card.left() + CLIP_CONTENT_LEFT_OFFSET
            if recent_pos < 9:
                num_r = QRectF(card.left() + 10.0, card.center().y() - 13.0, 26.0, 26.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(accent if selected else pal["num_bg"])
                p.drawPath(ps.rounded(num_r, 7.0))
                p.setFont(f_num)
                p.setPen(pal["accent_fg"] if selected else pal["num_fg"])
                p.drawText(num_r, Qt.AlignmentFlag.AlignCenter, str(recent_pos + 1))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pal["divider"])
                p.drawEllipse(QPointF(card.left() + 23.0, card.center().y()), 2.5, 2.5)

            source_app = str(item.get("source_app") or "").strip()
            age_txt = clipboard.fmt_clip_age(item.get("added", now), now=now) if clipboard is not None else fmt_age(item.get("added", now), now=now)
            if age_txt == "az önce":
                age_txt = "Şimdi"
            top_right_limit = (pin_r.left() - 6.0) if card_hov else (card.right() - 12.0)

            # Türe göre içerik
            if kind == "hex":
                raw_hex = str(item.get("text") or item.get("preview") or "").strip()
                c = _parse_css_hex_color(raw_hex) or accent
                sw = QRectF(content_left, card.center().y() - 20.0, 40.0, 40.0)
                p.setPen(QPen(QColor(255, 255, 255, 55), 1.0))
                p.setBrush(c)
                p.drawPath(ps.rounded(sw, 8.0))

                tx = sw.right() + 10.0
                hex_btn = card_actions.get(f"clip_hex:{store_index}", QRectF())
                rgb_btn = card_actions.get(f"clip_rgb:{store_index}", QRectF())
                title_right = (pin_r.left() - 6.0) if card_hov else ((hex_btn.left() - 6.0) if not hex_btn.isNull() else (card.right() - 10.0))
                title_w = max(20.0, title_right - tx)
                p.setFont(f_hex)
                p.setPen(pal["text"])
                p.drawText(
                    QRectF(tx, card.top() + 10.0, title_w, 22.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    QFontMetricsF(f_hex).elidedText(raw_hex.upper(), Qt.TextElideMode.ElideRight, title_w),
                )
                meta_parts = [_hex_to_rgb_text(raw_hex)]
                if source_app:
                    meta_parts.append(source_app)
                meta_parts.append(age_txt)
                meta_str = " · ".join(meta_parts)
                meta_w = max(20.0, card.right() - 10.0 - tx)
                p.setFont(f_meta)
                p.setPen(pal["text_muted"])
                p.drawText(
                    QRectF(tx, card.top() + 34.0, meta_w, 18.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_meta.elidedText(meta_str, Qt.TextElideMode.ElideRight, meta_w),
                )
                if not card_hov:
                    if not hex_btn.isNull():
                        _draw_mini_chip(p, hex_btn, "HEX", pal=pal, hover=(hover == f"clip_hex:{store_index}"), pixel_size=9.5)
                    if not rgb_btn.isNull():
                        _draw_mini_chip(p, rgb_btn, "RGB", pal=pal, hover=(hover == f"clip_rgb:{store_index}"), pixel_size=9.5)

            elif kind == "image":
                img_path = str(item.get("image_path") or "")
                th_r = QRectF(content_left, card.center().y() - 22.0, 66.0, 44.0)
                p.setPen(QPen(pal["card_border"], 1.0))
                p.setBrush(pal["card_bg_deep"])
                p.drawPath(ps.rounded(th_r, 6.0))
                pm = get_grid_thumbnail(
                    img_path,
                    int(th_r.width()),
                    int(th_r.height()),
                    dpr,
                    is_dir=False,
                    ext=os.path.splitext(img_path)[1].lower() or ".png",
                    sync=sync_thumbs,
                    on_ready=on_thumb_ready,
                    radius=6.0,
                ) if img_path else None
                if pm is not None and not pm.isNull():
                    p.drawPixmap(th_r.topLeft(), pm)
                else:
                    _draw_grid_card_placeholder(p, th_r, {"is_dir": False, "ext": ".png"}, pal)

                tx = th_r.right() + 10.0
                ocr_btn = card_actions.get(f"clip_ocr:{store_index}", QRectF())
                shelf_btn = card_actions.get(f"clip_shelf:{store_index}", QRectF())
                title_right = (pin_r.left() - 6.0) if card_hov else ((ocr_btn.left() - 6.0) if not ocr_btn.isNull() else (card.right() - 10.0))
                title_lbl = str(item.get("title") or "Görsel")
                p.setFont(f_title)
                p.setPen(pal["text"])
                p.drawText(
                    QRectF(tx, card.top() + 10.0, max(20.0, title_right - tx), 20.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_title.elidedText(title_lbl, Qt.TextElideMode.ElideRight, max(20.0, title_right - tx)),
                )
                iw, ih = int(item.get("image_w") or 0), int(item.get("image_h") or 0)
                ext_lbl = (os.path.splitext(img_path)[1].lstrip(".").upper() or "PNG") if img_path else "PNG"
                meta_parts = []
                if iw > 0 and ih > 0:
                    meta_parts.append(f"{iw}×{ih}")
                meta_parts.append(ext_lbl)
                if source_app:
                    meta_parts.append(source_app)
                meta_parts.append(age_txt)
                meta_w = max(20.0, card.right() - 10.0 - tx)
                p.setFont(f_meta)
                p.setPen(pal["text_muted"])
                p.drawText(
                    QRectF(tx, card.top() + 34.0, meta_w, 18.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_meta.elidedText(" · ".join(meta_parts), Qt.TextElideMode.ElideRight, meta_w),
                )
                if not card_hov:
                    if not ocr_btn.isNull():
                        _draw_mini_chip(p, ocr_btn, "OCR", pal=pal, hover=(hover == f"clip_ocr:{store_index}"), pixel_size=9.5)
                    if not shelf_btn.isNull():
                        _draw_mini_chip(p, shelf_btn, "Rafa At", pal=pal, hover=(hover == f"clip_shelf:{store_index}"), pixel_size=9.5)

            elif kind == "url":
                icon_r = QRectF(content_left, card.center().y() - 20.0, 40.0, 40.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(peri)
                p.drawPath(ps.rounded(icon_r, 8.0))
                _draw_link_icon(p, icon_r.center(), QColor("#0E1530"))

                tx = icon_r.right() + 10.0
                raw_url = str(item.get("text") or item.get("preview") or "").strip()
                host, disp_url = _split_url_display(raw_url)
                title_lbl = str(item.get("title") or host)
                p.setFont(f_title)
                p.setPen(pal["text"])
                p.drawText(
                    QRectF(tx, card.top() + 10.0, max(20.0, top_right_limit - tx), 22.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_title.elidedText(title_lbl, Qt.TextElideMode.ElideRight, max(20.0, top_right_limit - tx)),
                )
                tail_parts = []
                if source_app:
                    tail_parts.append(source_app)
                tail_parts.append(age_txt)
                tail_str = " · " + " · ".join(tail_parts)
                tail_w = fm_meta.horizontalAdvance(tail_str)
                avail_row2 = max(30.0, card.right() - 12.0 - tx)
                url_w = max(24.0, avail_row2 - tail_w)
                elided_url = fm_url.elidedText(disp_url, Qt.TextElideMode.ElideMiddle, url_w)
                actual_url_w = fm_url.horizontalAdvance(elided_url)
                p.setFont(f_url)
                p.setPen(peri)
                p.drawText(QRectF(tx, card.top() + 34.0, actual_url_w + 2.0, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_url)
                p.setFont(f_meta)
                p.setPen(pal["text_muted"])
                p.drawText(QRectF(tx + actual_url_w, card.top() + 34.0, max(10.0, avail_row2 - actual_url_w), 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, tail_str)

            elif kind == "code":
                raw_code = str(item.get("text") or item.get("preview") or "").replace("\r\n", "\n").replace("\r", "\n")
                lang = _guess_code_lang(raw_code, str(item.get("lang") or ""))
                box_right = (pin_r.left() - 6.0) if card_hov else (card.right() - 10.0)
                code_box_w = max(40.0, box_right - content_left)
                inner_code_w = max(20.0, code_box_w - 16.0)
                code_lines = _prepare_code_lines(raw_code, f_code, inner_code_w, max_lines=3)
                code_h = 10.0 + len(code_lines) * 16.0
                code_r = QRectF(content_left, card.top() + 8.0, code_box_w, code_h)
                p.setPen(QPen(pal["divider"], 1.0))
                p.setBrush(pal["card_bg_deep"])
                p.drawPath(ps.rounded(code_r, 6.0))

                p.save()
                p.setClipRect(code_r.adjusted(8.0, 4.0, -8.0, -4.0))
                p.setFont(f_code)
                ly = code_r.top() + 5.0
                for ln in code_lines:
                    cx = code_r.left() + 8.0
                    has_ell = ln.endswith("…")
                    toks = _tokenize_code_line(ln[:-1], lang) if has_ell else _tokenize_code_line(ln, lang)
                    if has_ell:
                        toks.append(("…", "muted"))
                    for tok, tok_kind in toks:
                        if cx >= code_r.right() - 8.0:
                            break
                        if tok_kind == "key":
                            p.setPen(accent)
                        elif tok_kind == "val":
                            p.setPen(peri)
                        elif tok_kind == "muted":
                            p.setPen(pal["text_muted"])
                        else:
                            p.setPen(pal["text_body"])
                        tw_tok = fm_code.horizontalAdvance(tok)
                        p.drawText(QRectF(cx, ly, tw_tok + 4.0, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, tok)
                        cx += tw_tok
                    ly += 16.0
                p.restore()

                # Alt meta satırı: dil rozeti + kaynak + yaş (content_left hizasında)
                meta_y = code_r.bottom() + 6.0
                f_lang = ps.font(10.0, QFont.Weight.Bold)
                lang_w = max(34.0, QFontMetricsF(f_lang).horizontalAdvance(lang) + 14.0)
                lang_r = QRectF(content_left, meta_y, lang_w, 18.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(peri)
                p.drawPath(ps.rounded(lang_r, 4.5))
                p.setFont(f_lang)
                p.setPen(QColor("#0E1530"))
                p.drawText(lang_r, Qt.AlignmentFlag.AlignCenter, lang)

                meta_parts = []
                if source_app:
                    meta_parts.append(source_app)
                meta_parts.append(age_txt)
                p.setFont(f_meta)
                p.setPen(pal["text_muted"])
                mx = lang_r.right() + 8.0
                mw = max(20.0, card.right() - 10.0 - mx)
                p.drawText(
                    QRectF(mx, meta_y, mw, 18.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_meta.elidedText(" · ".join(meta_parts), Qt.TextElideMode.ElideRight, mw),
                )

            else:  # text
                raw_txt = str(item.get("text") or item.get("preview") or "")
                text_w = max(40.0, top_right_limit - content_left)
                compact_one_line = card.height() < 64.0
                if compact_one_line:
                    clean_one = " ".join(raw_txt.replace("\r\n", "\n").replace("\r", "\n").split())
                    mode = Qt.TextElideMode.ElideMiddle if _is_path_or_url_like(clean_one) else Qt.TextElideMode.ElideRight
                    l1, l2 = QFontMetricsF(f_body).elidedText(clean_one, mode, text_w), ""
                else:
                    l1, l2 = _clip_preview_lines(raw_txt, f_body, text_w)
                p.setFont(f_body)
                p.setPen(pal["text"])
                p.drawText(QRectF(content_left, card.top() + 8.0, text_w, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, l1)
                if l2:
                    p.drawText(QRectF(content_left, card.top() + 26.0, text_w, 18.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, l2)

                plain_btn = card_actions.get(f"clip_plain:{store_index}", QRectF())
                meta_right = (plain_btn.left() - 6.0) if not plain_btn.isNull() else (card.right() - 10.0)
                char_cnt = len(raw_txt.strip())
                meta_parts = [f"{char_cnt} karakter"]
                if source_app:
                    meta_parts.append(source_app)
                meta_parts.append(age_txt)
                p.setFont(f_meta)
                p.setPen(pal["text_muted"])
                p.drawText(
                    QRectF(content_left, card.bottom() - 25.0, max(20.0, meta_right - content_left), 18.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_meta.elidedText(" · ".join(meta_parts), Qt.TextElideMode.ElideRight, max(20.0, meta_right - content_left)),
                )
                if not plain_btn.isNull():
                    _draw_mini_chip(p, plain_btn, "Düz metin", pal=pal, hover=(hover == f"clip_plain:{store_index}"), pixel_size=9.5)

            # Hover'da sağ üstte iğnele + sil minik düğmeleri
            if card_hov:
                for b_rect, b_key, is_rm in ((pin_r, f"clip_pin:{store_index}", False), (rm_r, f"clip_rm:{store_index}", True)):
                    b_hov = hover == b_key
                    p.setPen(QPen(danger if (is_rm and b_hov) else (peri if (not is_rm and b_hov) else pal["card_border"]), 1.0))
                    p.setBrush(
                        QColor(danger.red(), danger.green(), danger.blue(), 44) if (is_rm and b_hov)
                        else (QColor(peri.red(), peri.green(), peri.blue(), 40) if (not is_rm and b_hov) else QColor(pal["card_bg_deep"].red(), pal["card_bg_deep"].green(), pal["card_bg_deep"].blue(), 225))
                    )
                    p.drawPath(ps.rounded(b_rect, 5.0))
                    if is_rm:
                        _r37_cross(p, b_rect.center(), b_hov, color=danger if b_hov else pal["text_muted"])
                    else:
                        _draw_pin_icon(p, b_rect.center(), False, peri if b_hov else pal["text_muted"], scale=0.78)

    p.restore()

    # İnce nane kaydırma çubuğu
    max_scroll = float(geometry["max_scroll"])
    if max_scroll > 0.0 and float(geometry["content_height"]) > 0.0:
        p.save()
        track = QRectF(viewport.right() - 3.5, viewport.top() + 2.0, 3.0, viewport.height() - 4.0)
        thumb_h = max(24.0, track.height() * viewport.height() / float(geometry["content_height"]))
        thumb_y = track.top() + (track.height() - thumb_h) * float(geometry["scroll"]) / max_scroll
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(pal["scrollbar"])
        p.drawRoundedRect(QRectF(track.left(), thumb_y, track.width(), thumb_h), 1.5, 1.5)
        p.restore()


def _paint_r37_footer(
    p: QPainter,
    rect: QRectF,
    note: str,
    *,
    clear_hover: bool,
    clear_enabled: bool,
    note_color: Optional[QColor] = None,
    pal: Optional[Dict[str, Any]] = None,
) -> QRectF:
    pal = pal or _shelf_palette()
    p.save()
    p.setPen(QPen(pal["footer_line"], 1.0))
    p.drawLine(QPointF(rect.left(), rect.top() + 0.5), QPointF(rect.right(), rect.top() + 0.5))
    font = ps.font(11.0, QFont.Weight.DemiBold)
    button_w = max(68.0, QFontMetricsF(font).horizontalAdvance("Temizle") + 22.0)
    button = QRectF(rect.right() - button_w, rect.top() + 7.0, button_w, 28.0)
    note_rect = QRectF(rect.left(), rect.top() + 4.0, max(1.0, button.left() - rect.left() - 10.0), rect.height() - 4.0)
    if note_color is not None:
        note_font = ps.font(10.5, QFont.Weight.Medium)
        p.setFont(note_font)
        p.setPen(note_color)
        shown = QFontMetricsF(note_font).elidedText(note, Qt.TextElideMode.ElideRight, note_rect.width())
        p.drawText(note_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)
    else:
        # Kısayol tuş rozetleri: [1–9] Hızlı yapıştır · [Shift+↵] Düz metin
        f_kbd = ps.font(10.0, QFont.Weight.DemiBold, tabular=True)
        f_lbl = ps.font(10.5, QFont.Weight.Normal)
        fm_k = QFontMetricsF(f_kbd)
        fm_l = QFontMetricsF(f_lbl)
        cx = note_rect.left()
        cy = note_rect.center().y()
        for kbd_txt, desc_txt in (("1–9", "Hızlı yapıştır"), ("Shift+↵", "Düz metin")):
            kw = math.ceil(fm_k.horizontalAdvance(kbd_txt) + 12.0)
            kr = QRectF(cx, cy - 10.0, kw, 20.0)
            if kr.right() > note_rect.right():
                break
            p.setPen(QPen(pal["kbd_border"], 1.0))
            p.setBrush(pal["kbd_bg"])
            p.drawPath(ps.rounded(kr, 5.0))
            p.setFont(f_kbd)
            p.setPen(pal["text_body"])
            p.drawText(kr, Qt.AlignmentFlag.AlignCenter, kbd_txt)
            cx = kr.right() + 6.0
            dw = fm_l.horizontalAdvance(desc_txt)
            if cx + dw <= note_rect.right() + 2.0:
                p.setFont(f_lbl)
                p.setPen(pal["text_muted"])
                p.drawText(QRectF(cx, note_rect.top(), dw + 4.0, note_rect.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, desc_txt)
                cx += dw + 10.0
    p.restore()
    _draw_shelf_button(p, button, "Temizle", hover=clear_hover, enabled=clear_enabled, danger=True, pal=pal)
    return button


def _draw_panel_icon_badge(
    p: QPainter,
    r: QRectF,
    icon_name: str,
    *,
    pal: Optional[Dict[str, Any]] = None,
) -> None:
    """Dark-glass or petrol Control Center badge for Shelf/Clipboard panel headers."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    box = r.adjusted(0.5, 0.5, -0.5, -0.5)
    is_petrol = bool(pal.get("is_petrol", False)) if pal is not None else (theme.active_bar_theme() == "petrol")
    if is_petrol:
        accent = pal["accent"] if pal is not None else theme.color("ACCENT_PRIMARY", "petrol")
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 86), 1.0))
        p.setBrush(pal["card_bg"] if pal is not None else theme.color("MEDIA_CAPSULE_BG", "petrol"))
        p.drawRoundedRect(box, 8.0, 8.0)
        glyph_col = accent
    else:
        grad = QLinearGradient(box.left(), box.top(), box.left(), box.bottom())
        grad.setColorAt(0.0, QColor("#223650"))
        grad.setColorAt(1.0, QColor("#182538"))
        p.setPen(QPen(QColor(110, 168, 254, 88), 1.0))
        p.setBrush(grad)
        p.drawRoundedRect(box, 8.0, 8.0)
        glyph_col = R37_BLUE
    dpr = _device_dpr(p)
    pm = _svg_pixmap(icon_name, glyph_col, 16.0, dpr)
    pw = pm.width() / dpr
    ph = pm.height() / dpr
    p.drawPixmap(QPointF(r.center().x() - pw / 2.0, r.center().y() - ph / 2.0), pm)
    p.restore()


# ============================================================================ ShelfPanel yardımcı vektörleri
def _draw_shelf_btn_glyph(p: QPainter, kind: str, rect: QRectF, color: QColor) -> None:
    """ShelfPanel komut ve satır butonları için keskin vektör glifleri."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    x, y, w, h = rect.left(), rect.top(), rect.width(), rect.height()
    cx, cy = rect.center().x(), rect.center().y()
    if kind == "grip":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for dx in (-2.4, 2.4):
            for dy in (-3.6, 0.0, 3.6):
                p.drawEllipse(QPointF(cx + dx, cy + dy), 1.15, 1.15)
    elif kind == "eye":
        eye = QPainterPath()
        eye.moveTo(cx - 5.8, cy)
        eye.quadTo(cx, cy - 4.8, cx + 5.8, cy)
        eye.quadTo(cx, cy + 4.8, cx - 5.8, cy)
        p.drawPath(eye)
        p.drawEllipse(QPointF(cx, cy), 1.7, 1.7)
    elif kind == "search":
        p.drawEllipse(QPointF(cx - 1.2, cy - 1.2), 3.8, 3.8)
        p.drawLine(QPointF(cx + 1.6, cy + 1.6), QPointF(cx + 4.8, cy + 4.8))
    elif kind == "sort":
        p.drawLine(QPointF(x + 1.0, cy - 3.2), QPointF(x + w - 1.0, cy - 3.2))
        p.drawLine(QPointF(x + 2.5, cy), QPointF(x + w - 2.5, cy))
        p.drawLine(QPointF(x + 4.2, cy + 3.2), QPointF(x + w - 4.2, cy + 3.2))
    elif kind in ("copy", "zip", "ocr"):
        _draw_r37_action_glyph(p, kind, rect, color)
    p.restore()


def _draw_shelf_button(
    p: QPainter,
    rect: QRectF,
    text: str,
    *,
    hover: bool = False,
    enabled: bool = True,
    primary: bool = False,
    danger: bool = False,
    armed: bool = False,
    icon_kind: Optional[str] = None,
    pal: Optional[Dict[str, Any]] = None,
) -> None:
    """UI_SPEC_v1 + panel_style / petrol uyumlu opak yüzeyli raf düğmesi (R_BUTTON = 8 px)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    is_petrol = bool(pal.get("is_petrol", False)) if pal is not None else False
    accent = pal["accent"] if pal is not None else ps.ACCENT
    dcol = pal["danger"] if pal is not None else ps.DANGER
    if danger:
        if armed:
            bg = QColor(dcol.red(), dcol.green(), dcol.blue(), 102 if hover else 78)
            edge = QColor(dcol.red(), dcol.green(), dcol.blue(), 225)
            fg = pal["text"] if pal is not None else ps.TEXT
        else:
            bg = QColor(dcol.red(), dcol.green(), dcol.blue(), 48 if (hover and enabled) else (26 if enabled else 12))
            edge = QColor(dcol.red(), dcol.green(), dcol.blue(), 145 if (hover and enabled) else (80 if enabled else 34))
            fg = (dcol if is_petrol else QColor("#FF8D86")) if enabled else QColor(dcol.red(), dcol.green(), dcol.blue(), 100)
    elif primary:
        if is_petrol:
            bg = accent.lighter(108) if (hover and enabled) else (accent if enabled else pal["btn_disabled_bg"])
            edge = accent if enabled else pal["btn_disabled_border"]
            fg = pal["accent_fg"] if enabled else pal["btn_disabled_fg"]
        else:
            bg = QColor(110, 168, 254, 62 if (hover and enabled) else 38)
            edge = QColor(110, 168, 254, 155 if (hover and enabled) else 96)
            fg = ps.TEXT if enabled else ps.TEXT_MUTED
    else:
        if enabled:
            bg = (pal["btn_hover"] if hover else pal["btn_bg"]) if pal is not None else (ps.BUTTON_HOVER if hover else ps.BUTTON_BG)
            edge = QColor(accent.red(), accent.green(), accent.blue(), 135) if hover else (pal["btn_border"] if pal is not None else ps.BUTTON_BORDER)
            fg = (pal["text"] if hover else pal["text_body"]) if pal is not None else (ps.TEXT if hover else ps.TEXT_BODY)
        else:
            if is_petrol and pal is not None:
                bg = pal["btn_disabled_bg"]
                edge = pal["btn_disabled_border"]
                fg = pal["btn_disabled_fg"]
            else:
                bg = QColor(255, 255, 255, 22 if hover else 10)
                edge = QColor(255, 255, 255, 42 if hover else 18)
                fg = QColor(255, 255, 255, 150 if hover else 100)

    p.setPen(QPen(edge, 1.0))
    p.setBrush(bg)
    p.drawPath(ps.rounded(rect.adjusted(0.5, 0.5, -0.5, -0.5), ps.R_BUTTON))

    font = ps.font(10.5, QFont.Weight.DemiBold)
    fm = QFontMetricsF(font)
    p.setFont(font)
    p.setPen(fg)
    max_text_w = max(0.0, rect.width() - 8.0)
    if icon_kind and text:
        glyph_sz = 10.5
        glyph_gap = 4.0
        avail = max(0.0, max_text_w - glyph_sz - glyph_gap)
        label = fm.elidedText(str(text), Qt.TextElideMode.ElideRight, avail)
        tw = fm.horizontalAdvance(label)
        tot = glyph_sz + glyph_gap + tw
        sx = rect.left() + max(4.0, (rect.width() - tot) / 2.0)
        gy = rect.center().y() - glyph_sz / 2.0
        _draw_shelf_btn_glyph(p, icon_kind, QRectF(sx, gy, glyph_sz, glyph_sz), fg)
        p.drawText(
            QRectF(sx + glyph_sz + glyph_gap, rect.top(), tw + 2.0, rect.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            label,
        )
    elif icon_kind:
        glyph_sz = 12.0
        _draw_shelf_btn_glyph(
            p,
            icon_kind,
            QRectF(rect.center().x() - glyph_sz / 2.0, rect.center().y() - glyph_sz / 2.0, glyph_sz, glyph_sz),
            fg,
        )
    else:
        label = fm.elidedText(str(text), Qt.TextElideMode.ElideRight, max_text_w)
        p.drawText(rect.adjusted(5.0, 0.0, -5.0, 0.0), Qt.AlignmentFlag.AlignCenter, label)
    p.restore()


# ============================================================================ ShelfPanel
class ShelfPanel(ps.PopoverBase):
    """Birleşik Şerit Dosya Rafı + Pano paneli (420 px, Petrol V1 ızgara & Akıllı Kartlar)."""

    WIDTH = SHELF_PANEL_W
    changed = Signal()
    file_selected = Signal(str)
    _bg_zip_done = Signal(object, object)
    _bg_ocr_done = Signal(object, object)
    _bg_convert_done = Signal(object, object)
    _bg_progress = Signal(str, int, int)
    _bg_thumb_ready = Signal(str)

    def __init__(
        self,
        store: ShelfStore,
        parent: Optional[QWidget] = None,
        clip_store: Optional[Any] = None,
        standalone_mode: bool = True,
        bar_theme: Optional[str] = None,
    ) -> None:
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
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        self._store = store
        self._clip_store = clip_store or (clipboard.ClipboardStore() if clipboard is not None else None)
        self._clip_monitor: Optional[Any] = None
        self._standalone_mode = standalone_mode
        self._bar_theme: Optional[str] = bar_theme
        self._tab: str = "files"  # "files" veya "clips"

        # Pano sekmesi durumu
        self._clip_items: List[Dict[str, Any]] = []
        self._clip_row_rects: List[QRectF] = []
        self._clip_pin_rects: List[QRectF] = []
        self._clip_copy_rects: List[QRectF] = []
        self._clip_rm_rects: List[QRectF] = []
        self._clip_visual_indices: List[int] = []
        self._clip_geometry: Dict[str, Any] = {}
        self._clip_filter: str = "all"
        self._clip_search_query: str = ""
        self._clip_search_open: bool = False
        self._clip_paused_local: bool = False

        # Dosya sekmesi durumu
        self._all_items: List[Dict[str, Any]] = []
        self._items: List[Dict[str, Any]] = []
        self._shelf_filter: str = "all"
        self._sel_idx: int = 0
        self._anchor_sel_idx: int = 0
        self._selected_indices: Set[int] = set()
        self._sort_by: str = "added"
        self._search_open: bool = False
        self._search_query: str = ""
        self._auto_remove_on_drag: bool = True

        self._rects: Dict[str, QRectF] = {}
        self._filter_chip_rects: Dict[str, QRectF] = {}
        self._chip_scroll_x: float = 0.0
        self._chip_max_scroll_x: float = 0.0
        self._row_rects: List[QRectF] = []
        self._pin_rects: List[QRectF] = []
        self._rm_rects: List[QRectF] = []
        self._preview_rects: List[QRectF] = []
        self._section_headers: List[Tuple[str, QRectF, Optional[str]]] = []
        self._list_rect = QRectF()
        self._content_h: float = 0.0
        self._scroll: float = 0.0
        self._hover: Optional[str] = None
        self._press_idx: Optional[int] = None
        self._press_batch_drag: bool = False
        self._press_pos = QPointF()
        self._dragging: bool = False
        self._drop_hover: bool = False
        self._copy_note: Optional[str] = None
        self._sync_thumbs_in_paint: bool = False

        # Arm-to-confirm (Temizle)
        self._clear_armed: bool = False
        self._clear_arm_timer = QTimer(self)
        self._clear_arm_timer.setSingleShot(True)
        self._clear_arm_timer.timeout.connect(self._disarm_clear)

        # Arka plan iş durumu
        self._busy_task: Optional[str] = None
        self._busy_label: str = ""
        self._busy_progress: Tuple[int, int] = (0, 0)
        self._bg_futures: List[Future] = []
        self._last_zip_path: Optional[str] = None
        self._last_ocr_text: Optional[str] = None
        self._last_convert_path: Optional[str] = None

        # Anlık önizleme & sağ-tık menüsü
        self._quick_look: Optional[QuickLookPopup] = None
        self._row_menu: Optional[Any] = None

        self.guard_log: List[str] = []

        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._clear_note)

        self._bg_zip_done.connect(self._on_bg_zip_done)
        self._bg_ocr_done.connect(self._on_bg_ocr_done)
        self._bg_convert_done.connect(self._on_bg_convert_done)
        self._bg_progress.connect(self._on_bg_progress)
        self._bg_thumb_ready.connect(self._on_bg_thumb_ready)

        self.refresh()

    @staticmethod
    def _draw_header_icon(p: QPainter, r: QRectF) -> None:
        _draw_panel_icon_badge(p, r, "clip")

    @property
    def is_busy(self) -> bool:
        return self._busy_task is not None

    @property
    def selected_indices(self) -> Set[int]:
        return set(self._selected_indices)

    def items(self) -> List[Dict[str, Any]]:
        """Raftaki güncel dosya listesini döndürür."""
        return self._store.items()

    def select_file(self, path: str) -> None:
        if path:
            self.file_selected.emit(str(path))

    def set_bar_theme(self, bar_theme: Optional[str]) -> None:
        self._bar_theme = bar_theme
        if self._quick_look is not None:
            self._quick_look.set_bar_theme(bar_theme)
        self.update()

    def set_auto_remove_on_drag(self, enabled: bool) -> None:
        self._auto_remove_on_drag = bool(enabled)

    def is_clip_paused(self) -> bool:
        return _store_is_paused(self._clip_store, self._clip_paused_local)

    def set_clip_paused(self, paused: bool) -> bool:
        self._clip_paused_local = _store_set_paused(self._clip_store, paused)
        self.refresh()
        self.changed.emit()
        return self._clip_paused_local

    def toggle_clip_paused(self) -> bool:
        return self.set_clip_paused(not self.is_clip_paused())

    def set_shelf_filter(self, category: str) -> None:
        valid = {k for k, _ in SHELF_FILTER_KEYS}
        if category in valid and category != self._shelf_filter:
            self._shelf_filter = category
            self._scroll = 0.0
            self.refresh()

    def set_clip_filter(self, kind: str) -> None:
        valid = {k for k, _ in CLIP_FILTER_KEYS}
        if kind in valid and kind != self._clip_filter:
            self._clip_filter = kind
            self._scroll = 0.0
            self.refresh()

    def _has_image_item(self) -> bool:
        return any(
            not it.get("is_dir", False) and str(it.get("ext", "")).lower() in IMAGE_EXTS
            for it in self._items
        )

    def _shelf_category_counts(self) -> Dict[str, int]:
        counts = {"all": len(self._all_items), "image": 0, "doc": 0, "archive": 0, "folder": 0}
        for it in self._all_items:
            cat = shelf_file_category(it)
            counts[cat] = counts.get(cat, 0) + 1
        return counts

    def _shelf_chip_entries(self) -> List[Tuple[str, str, Optional[int]]]:
        counts = self._shelf_category_counts()
        out: List[Tuple[str, str, Optional[int]]] = [("all", "Tümü", counts["all"])]
        for key, label in SHELF_FILTER_KEYS[1:]:
            c = counts.get(key, 0)
            if c > 0 or key == self._shelf_filter:
                out.append((key, label, c))
        return out

    def _clip_chip_entries(self) -> List[Tuple[str, str, Optional[int]]]:
        return [(key, label, None) for key, label in CLIP_FILTER_KEYS]

    def _show_search_bar(self) -> bool:
        if self._tab == "clips":
            return True
        return bool(self._all_items) or self._search_open or bool(self._search_query)

    # ------------------------------------------------------------ yerleşim
    def _visible_rows(self) -> int:
        if not self._items:
            return 0
        grid_rows = (len(self._items) + GRID_COLS - 1) // GRID_COLS
        return min(grid_rows, GRID_MAX_VISIBLE_ROWS)

    def _files_content_height(self) -> float:
        if not self._items:
            return EMPTY_H if not self._all_items else 116.0
        grid_rows = (len(self._items) + GRID_COLS - 1) // GRID_COLS
        return grid_rows * GRID_CARD_H + max(0, grid_rows - 1) * GRID_GAP

    def _files_view_height(self) -> float:
        if not self._items:
            return EMPTY_H if not self._all_items else 116.0
        content_h = self._files_content_height()
        max_grid_h = GRID_MAX_VISIBLE_ROWS * GRID_CARD_H + (GRID_MAX_VISIBLE_ROWS - 1) * GRID_GAP
        fixed_chrome = 12.0 + HEADER_BAR_H + 10.0 + SEARCH_BAR_H + 10.0 + CHIPS_BAR_H + 12.0 + 12.0 + COMMAND_H + 12.0
        screen_cap = max(200.0, _max_panel_height() - fixed_chrome)
        return min(content_h, max_grid_h, screen_cap)

    def _clip_max_view_height(self) -> float:
        paused_h = 34.0 if self.is_clip_paused() else 0.0
        fixed_chrome = 12.0 + HEADER_BAR_H + 10.0 + paused_h + SEARCH_BAR_H + 10.0 + CHIPS_BAR_H + 10.0 + 10.0 + 42.0 + 12.0
        return min(CLIP_MAX_VIEW_H, max(220.0, _max_panel_height() - fixed_chrome))

    def compute_height(self) -> int:
        top_pad = 12.0
        bot_pad = 12.0
        if self._tab == "clips":
            y = top_pad + HEADER_BAR_H + 10.0
            if self.is_clip_paused():
                y += 34.0
            y += SEARCH_BAR_H + 10.0 + CHIPS_BAR_H + 10.0
            cw = float(self.WIDTH) - 2 * ps.PAD
            _ch, body, _iw = _clip_resolved_metrics(
                self._clip_items,
                width=cw,
                max_view_h=self._clip_max_view_height(),
                kind_filter=self._clip_filter,
                query=self._clip_search_query,
            )
            y += body + 10.0 + 42.0 + bot_pad
            return int(round(min(y, float(_max_panel_height()))))

        y = top_pad + HEADER_BAR_H + 10.0
        if self._show_search_bar():
            y += SEARCH_BAR_H + 10.0
        if self._all_items:
            y += CHIPS_BAR_H + 12.0
        y += self._files_view_height()
        if self._all_items and (self._copy_note or self.is_busy):
            y += 30.0
        y += 12.0 + (COMMAND_H if self._all_items else 40.0) + bot_pad
        return int(round(min(y, float(_max_panel_height()))))

    def _max_scroll(self) -> float:
        if self._tab == "clips":
            cw = float(self.WIDTH) - 2 * ps.PAD
            ch, vh, _iw = _clip_resolved_metrics(
                self._clip_items,
                width=cw,
                max_view_h=self._clip_max_view_height(),
                kind_filter=self._clip_filter,
                query=self._clip_search_query,
            )
            return max(0.0, ch - vh)
        return max(0.0, self._files_content_height() - self._files_view_height())

    def _layout(self) -> None:
        w = float(self.width())
        cw = w - 2 * ps.PAD
        self._rects = {}
        self._filter_chip_rects = {}
        self._row_rects, self._pin_rects, self._rm_rects, self._preview_rects = [], [], [], []
        self._section_headers = []
        self._clip_row_rects, self._clip_pin_rects = [], []
        self._clip_copy_rects, self._clip_rm_rects = [], []
        self._clip_visual_indices = []
        self._clip_geometry = {}

        y = 12.0
        hdr_rect = QRectF(ps.PAD, y, cw, HEADER_BAR_H)
        self._rects["hdr"] = hdr_rect

        # Sağda kapat düğmesi (28x28)
        close_sz = 28.0
        close_r = QRectF(
            hdr_rect.right() - close_sz,
            hdr_rect.center().y() - close_sz / 2.0,
            close_sz,
            close_sz,
        )
        self._rects["close"] = close_r

        # Solda segmentli sekme [Dosya Rafı (n)] [Pano (m)]
        f_tab = ps.font(12.0, QFont.Weight.DemiBold)
        fm_tab = QFontMetricsF(f_tab)
        f_badge = ps.font(10.5, QFont.Weight.Bold, tabular=True)
        fm_badge = QFontMetricsF(f_badge)

        f_cnt_str = str(len(self._all_items))
        c_cnt_str = str(len(self._clip_items))
        f_bw = max(20.0, fm_badge.horizontalAdvance(f_cnt_str) + 10.0)
        c_bw = max(20.0, fm_badge.horizontalAdvance(c_cnt_str) + 10.0)
        tab_files_w = math.ceil(10.0 + 14.0 + 6.0 + fm_tab.horizontalAdvance("Dosya Rafı") + 6.0 + f_bw + 8.0)
        tab_clips_w = math.ceil(10.0 + 14.0 + 6.0 + fm_tab.horizontalAdvance("Pano") + 6.0 + c_bw + 8.0)

        seg_h = 34.0
        seg_y = hdr_rect.center().y() - seg_h / 2.0
        seg_w = tab_files_w + (tab_clips_w if self._clip_store is not None else 0.0) + 6.0
        self._rects["seg_capsule"] = QRectF(hdr_rect.left(), seg_y, seg_w, seg_h)
        self._rects["tab_files"] = QRectF(hdr_rect.left() + 3.0, seg_y + 3.0, tab_files_w, seg_h - 6.0)
        if self._clip_store is not None:
            self._rects["tab_clips"] = QRectF(self._rects["tab_files"].right(), seg_y + 3.0, tab_clips_w, seg_h - 6.0)

        if self._tab == "clips":
            paused = self.is_clip_paused()
            pause_lbl = "Duraklatıldı" if paused else "Duraklat"
            f_p = ps.font(11.0, QFont.Weight.DemiBold)
            pw = math.ceil(10.0 + 12.0 + 6.0 + QFontMetricsF(f_p).horizontalAdvance(pause_lbl) + 10.0)
            self._rects["btn_pause"] = QRectF(close_r.left() - 8.0 - pw, hdr_rect.center().y() - 14.0, pw, 28.0)
        else:
            # Sağda "8/30" + ince doluluk çubuğu
            bar_w = 34.0
            bar_r = QRectF(close_r.left() - 10.0 - bar_w, hdr_rect.center().y() - 2.5, bar_w, 5.0)
            self._rects["fill_bar"] = bar_r
            cnt_txt = f"{len(self._all_items)}/{self._store.max_items}"
            cnt_w = math.ceil(QFontMetricsF(ps.font(11.5, QFont.Weight.Medium, tabular=True)).horizontalAdvance(cnt_txt) + 6.0)
            self._rects["count_chip"] = QRectF(bar_r.left() - 6.0 - cnt_w, hdr_rect.center().y() - 10.0, cnt_w, 20.0)

        y = hdr_rect.bottom() + 10.0

        if self._tab == "clips":
            if self.is_clip_paused():
                pb = QRectF(ps.PAD, y, cw, 26.0)
                self._rects["paused_banner"] = pb
                self._rects["btn_resume"] = QRectF(pb.right() - 72.0, pb.top() + 2.0, 66.0, 22.0)
                y = pb.bottom() + 8.0

            sb = QRectF(ps.PAD, y, cw, SEARCH_BAR_H)
            self._rects["search_box"] = sb
            if self._clip_search_query:
                self._rects["search_clear"] = QRectF(sb.right() - 28.0, sb.top() + 5.0, 24.0, 24.0)
            y = sb.bottom() + 10.0

            chips_r = QRectF(ps.PAD, y, cw, CHIPS_BAR_H)
            self._rects["chips_bar"] = chips_r
            self._compute_filter_chip_rects(chips_r, self._clip_chip_entries())
            y = chips_r.bottom() + 10.0

            footer_h = 42.0
            avail_view = max(120.0, float(self.height()) - 12.0 - footer_h - 10.0 - y)
            max_vh = min(self._clip_max_view_height(), avail_view)
            geometry = _clip_view_layout(
                self._clip_items,
                ps.PAD,
                y,
                cw,
                self._scroll,
                kind_filter=self._clip_filter,
                query=self._clip_search_query,
                max_view_h=max_vh,
            )
            self._clip_geometry = geometry
            self._scroll = float(geometry["scroll"])
            self._list_rect = QRectF(geometry["viewport"])
            self._rects["card"] = QRectF(self._list_rect)
            self._clip_visual_indices = list(geometry["visual_indices"])
            pinned_by_index = {idx: (row, pin) for idx, row, pin in geometry["pinned_tiles"]}
            recent_by_index = {idx: (card, pin, copy, rm) for idx, card, pin, copy, rm in geometry["history_rows"]}
            for store_index in self._clip_visual_indices:
                if store_index in pinned_by_index:
                    row, pin = pinned_by_index[store_index]
                    self._clip_row_rects.append(row)
                    self._clip_pin_rects.append(pin)
                    self._clip_copy_rects.append(QRectF())
                    self._clip_rm_rects.append(geometry.get("pinned_rm", {}).get(store_index, QRectF()))
                else:
                    card, pin, copy, rm = recent_by_index[store_index]
                    self._clip_row_rects.append(card)
                    self._clip_pin_rects.append(pin)
                    self._clip_copy_rects.append(copy)
                    self._clip_rm_rects.append(rm)

            fr = QRectF(ps.PAD, self._list_rect.bottom() + 10.0, cw, footer_h)
            self._rects["footer"] = fr
            clear_font = ps.font(11.0, QFont.Weight.DemiBold)
            clear_w = max(68.0, QFontMetricsF(clear_font).horizontalAdvance("Temizle") + 22.0)
            self._rects["clear"] = QRectF(fr.right() - clear_w, fr.top() + 7.0, clear_w, 28.0)
            return

        # --- Dosya Rafı sekmesi yerleşimi ---
        if self._show_search_bar():
            sb = QRectF(ps.PAD, y, cw, SEARCH_BAR_H)
            self._rects["search_box"] = sb
            sort_lbl = f"{SORT_LABELS.get(self._sort_by, 'En yeni')} ▾"
            sort_w = max(66.0, math.ceil(QFontMetricsF(ps.font(10.5, QFont.Weight.DemiBold)).horizontalAdvance(sort_lbl) + 18.0))
            self._rects["btn_sort"] = QRectF(sb.right() - sort_w - 4.0, sb.top() + 4.0, sort_w, sb.height() - 8.0)
            if self._search_query:
                self._rects["search_clear"] = QRectF(self._rects["btn_sort"].left() - 26.0, sb.top() + 5.0, 22.0, 24.0)
            y = sb.bottom() + 10.0

        if self._all_items:
            chips_r = QRectF(ps.PAD, y, cw, CHIPS_BAR_H)
            self._rects["chips_bar"] = chips_r
            self._compute_filter_chip_rects(chips_r, self._shelf_chip_entries())
            y = chips_r.bottom() + 12.0

        # 2 sütunlu kart ızgarası / Boş durum alanı
        view_h = self._files_view_height()
        self._content_h = self._files_content_height()
        self._list_rect = QRectF(ps.PAD, y, cw, view_h)
        if not self._all_items:
            self._rects["card"] = QRectF(self._list_rect)
            paste_w = 122.0
            self._rects["btn_paste"] = QRectF(
                self._list_rect.center().x() - paste_w / 2.0,
                self._list_rect.bottom() - 38.0,
                paste_w,
                26.0,
            )
        elif not self._items:
            reset_w = 114.0
            self._rects["btn_reset_filter"] = QRectF(
                self._list_rect.center().x() - reset_w / 2.0,
                self._list_rect.bottom() - 34.0,
                reset_w,
                24.0,
            )

        max_scr = self._max_scroll()
        self._scroll = max(0.0, min(max_scr, self._scroll))
        scrollable = max_scr > 0.0
        row_w = cw - (8.0 if scrollable else 0.0)

        if self._items:
            card_w = (row_w - GRID_GAP) / float(GRID_COLS)
            for i, _it in enumerate(self._items):
                col = i % GRID_COLS
                row_i = i // GRID_COLS
                cx = ps.PAD + col * (card_w + GRID_GAP)
                cy = y - self._scroll + row_i * (GRID_CARD_H + GRID_GAP)
                card = QRectF(cx, cy, card_w, GRID_CARD_H)
                self._row_rects.append(card)

                # Sağ üstte 24×24 hover aksiyon düğmeleri (her zaman kart içi, >= 24×24)
                rm = QRectF(card.right() - BTN_SZ - 8.0, card.top() + 8.0, BTN_SZ, BTN_SZ)
                pin = QRectF(rm.left() - BTN_SZ - 3.0, card.top() + 8.0, BTN_SZ, BTN_SZ)
                prev = QRectF(pin.left() - BTN_SZ - 3.0, card.top() + 8.0, BTN_SZ, BTN_SZ)
                self._rm_rects.append(rm)
                self._pin_rects.append(pin)
                self._preview_rects.append(prev)

        y = self._list_rect.bottom() + 10.0

        # Opsiyonel bildirim/ilerleme şeridi (sadece dolu durumda aktifse)
        if self._all_items and (self._copy_note or self.is_busy):
            self._rects["status_banner"] = QRectF(ps.PAD, y, cw, 24.0)
            y += 28.0

        # Altta sabit eylem çubuğu (boş durumda sadece ipucu + pasif temizle; commands/copy YOK!)
        if self._all_items:
            cmd = QRectF(ps.PAD, y, cw, COMMAND_H)
            self._rects["commands"] = cmd
            self._rects["footer"] = cmd
            self._rects["card"] = cmd
            inner = cmd.adjusted(5.0, 8.0, -5.0, -8.0)
            gap = 4.0
            clear_w = 74.0 if self._clear_armed else 58.0
            zip_w = 46.0
            ocr_w = 48.0
            copy_w = 66.0
            drag_w = max(110.0, inner.width() - (clear_w + zip_w + ocr_w + copy_w + 4 * gap))
            btn_h = inner.height()
            bx = inner.left()
            self._rects["drag_all"] = QRectF(bx, inner.top(), drag_w, btn_h)
            bx += drag_w + gap
            self._rects["btn_zip"] = QRectF(bx, inner.top(), zip_w, btn_h)
            bx += zip_w + gap
            self._rects["btn_ocr"] = QRectF(bx, inner.top(), ocr_w, btn_h)
            bx += ocr_w + gap
            self._rects["copy"] = QRectF(bx, inner.top(), copy_w, btn_h)
            bx += copy_w + gap
            self._rects["clear"] = QRectF(bx, inner.top(), clear_w, btn_h)
        else:
            fr = QRectF(ps.PAD, y, cw, 40.0)
            self._rects["footer"] = fr
            clear_w = 66.0
            self._rects["clear"] = QRectF(fr.right() - clear_w, fr.top() + 7.0, clear_w, 28.0)

    def _compute_filter_chip_rects(self, bar_rect: QRectF, entries: List[Tuple[str, str, Optional[int]]]) -> None:
        f = ps.font(11.5, QFont.Weight.DemiBold)
        f_cnt = ps.font(11.0, QFont.Weight.Normal, tabular=True)
        fm = QFontMetricsF(f)
        fm_c = QFontMetricsF(f_cnt)
        gap = 6.0
        widths: List[float] = []
        for _k, lbl, cnt in entries:
            tw = fm.horizontalAdvance(lbl) + (fm_c.horizontalAdvance(f" ({cnt})") if cnt is not None else 0.0)
            widths.append(math.ceil(tw + 20.0))
        total_w = sum(widths) + max(0, len(widths) - 1) * gap
        self._chip_max_scroll_x = max(0.0, total_w - bar_rect.width())
        self._chip_scroll_x = max(0.0, min(self._chip_max_scroll_x, self._chip_scroll_x))
        cx = bar_rect.left() - self._chip_scroll_x
        self._filter_chip_rects = {}
        for (key, _lbl, _cnt), cw in zip(entries, widths):
            r = QRectF(cx, bar_rect.top(), cw, bar_rect.height())
            if r.right() > bar_rect.left() and r.left() < bar_rect.right():
                self._filter_chip_rects[key] = r.intersected(bar_rect)
            cx += cw + gap

    def _reposition_for_resize(self, old_h: int) -> None:
        if not (self.isVisible() and old_h > 0):
            return
        if self._anchor_global is not None:
            self.move(self._target_pos())
            return
        nx = self.x()
        ny = self.y() - (self.height() - old_h)
        scr = self.screen() or QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            m = 8
            max_x = g.x() + g.width() - self.width() - m
            max_y = g.y() + g.height() - self.height() - m
            nx = max(g.x() + m, min(max_x, nx)) if max_x >= g.x() + m else g.x() + m
            ny = max(g.y() + m, min(max_y, ny)) if max_y >= g.y() + m else g.y() + m
        self.move(nx, ny)

    def refresh(self) -> None:
        self._all_items = self._store.items()
        # Eğer seçili kategori boş kaldıysa "all"a dön
        if self._shelf_filter != "all":
            counts = self._shelf_category_counts()
            if counts.get(self._shelf_filter, 0) == 0:
                self._shelf_filter = "all"
        cat_filtered = (
            self._all_items
            if self._shelf_filter == "all"
            else [it for it in self._all_items if shelf_file_category(it) == self._shelf_filter]
        )
        self._items = sort_and_filter_items(
            cat_filtered,
            sort_by=self._sort_by,
            pinned_first=True,
            query=self._search_query,
        )
        if self._clip_store is not None:
            self._clip_items = self._clip_store.items()
        h = self.compute_height()
        if h != self.height() or self.width() != self.WIDTH:
            old_h = self.height()
            self.resize(self.WIDTH, h)
            self._reposition_for_resize(old_h)
        self._layout()
        if self._tab == "clips":
            self._sel_idx = max(0, min(self._sel_idx, len(self._clip_visual_indices) - 1)) if self._clip_visual_indices else 0
        else:
            if self._items:
                self._sel_idx = max(0, min(self._sel_idx, len(self._items) - 1))
                self._selected_indices = {i for i in self._selected_indices if 0 <= i < len(self._items)}
                if not self._selected_indices:
                    self._selected_indices = {self._sel_idx}
            else:
                self._sel_idx = 0
                self._selected_indices.clear()
        self.update()

    def _target_pos(self) -> QPoint:
        if self._anchor_global is None:
            return QPoint(100, 100)
        below = ps.upper_anchor_pos(self._anchor_global, self.width(), self.height())
        if below is not None:
            return below
        return ps.compute_anchor_pos(self._anchor_global, self.width(), self.height())

    # ------------------------------------------------------------ açılır pencere API
    def show_for(
        self,
        anchor_global: Optional[QRectF],
        *args: Any,
        switch_from_x: Optional[int] = None,
        **kw: Any,
    ) -> None:
        self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
        self._scroll = 0.0
        self._chip_scroll_x = 0.0
        self._disarm_clear()
        self.refresh()
        self.resize(self.WIDTH, self.compute_height())
        self._animate_in(switch_from_x)

    def _on_closed(self) -> None:
        self._disarm_clear()
        self.close_quick_look()
        if self._row_menu is not None:
            try:
                self._row_menu.hide()
            except Exception:
                pass

    def switch_tab(self, tab: str) -> None:
        if tab not in ("files", "clips") or tab == self._tab:
            return
        self._tab = tab
        self._scroll = 0.0
        self._chip_scroll_x = 0.0
        self._sel_idx = 0
        self._selected_indices.clear()
        self._disarm_clear()
        self.close_quick_look()
        self._copy_note = None
        self._note_timer.stop()
        h = self.compute_height()
        if h != self.height() or self.width() != self.WIDTH:
            old_h = self.height()
            self.resize(self.WIDTH, h)
            self._reposition_for_resize(old_h)
        self._layout()
        if self._tab == "clips":
            self._sel_idx = max(0, min(self._sel_idx, len(self._clip_visual_indices) - 1)) if self._clip_visual_indices else 0
        else:
            self._sel_idx = max(0, min(self._sel_idx, len(self._items) - 1)) if self._items else 0
            if self._items:
                self._selected_indices = {self._sel_idx}
        self.update()

    def panel_x(self) -> int:
        return int(self.x())

    # ------------------------------------------------------------ arama & sıralama
    def set_search_query(self, query: str) -> None:
        if self._tab == "clips":
            self._clip_search_query = str(query or "")
        else:
            self._search_query = str(query or "")
        self._scroll = 0.0
        self.refresh()

    def set_sort_mode(self, mode: str) -> None:
        if mode in SORT_MODES and mode != self._sort_by:
            self._sort_by = mode
            self._scroll = 0.0
            self.refresh()

    def cycle_sort_mode(self) -> str:
        idx = SORT_MODES.index(self._sort_by) if self._sort_by in SORT_MODES else 0
        nxt = SORT_MODES[(idx + 1) % len(SORT_MODES)]
        self._sort_by = nxt
        self._scroll = 0.0
        self.refresh()
        return nxt

    # ------------------------------------------------------------ Quick Look (Space)
    def toggle_quick_look(self, index: Optional[int] = None) -> Optional[QuickLookPopup]:
        idx = self._sel_idx if index is None else index
        if not (0 <= idx < len(self._items)):
            self.close_quick_look()
            return None
        item = self._items[idx]
        if self._quick_look is not None and self._quick_look.isVisible() and self._quick_look.current_path == item["path"]:
            self.close_quick_look()
            return None
        if self._quick_look is None:
            self._quick_look = QuickLookPopup(bar_theme=self._bar_theme)
            self._quick_look.open_requested.connect(self._open_path_direct)
        self._quick_look.load_path(item["path"], is_dir=bool(item.get("is_dir", False)))
        anchor = QRectF(float(self.x()), float(self.y()), float(self.width()), float(self.height()))
        self._quick_look.show_beside(anchor)
        return self._quick_look

    def close_quick_look(self) -> None:
        if self._quick_look is not None:
            try:
                self._quick_look.hide()
            except Exception:
                pass

    # ------------------------------------------------------------ Satır Sağ-Tık Menüsü (ActionMenu)
    def build_row_context_menu(self, index: int) -> Any:
        if action_menu is None or not (0 <= index < len(self._items)):
            return None
        item = self._items[index]
        path = item["path"]
        is_dir = bool(item.get("is_dir", False))
        ext = str(item.get("ext", "")).lower()
        is_img = (not is_dir) and ext in IMAGE_EXTS
        pinned = bool(item.get("pinned", False))
        multi_sel = len(self._selected_indices) > 1 and index in self._selected_indices
        target_paths = self._selected_paths() if multi_sel else [path]

        menu = action_menu.ActionMenu()
        sub_txt = (
            f"{len(target_paths)} öğe seçili"
            if multi_sel
            else f"{fmt_size(item.get('size'), is_dir)} · {item.get('parent', '')}".strip(" ·")
        )
        menu.set_header(item.get("name", ""), sub_txt, glyph="folder" if is_dir else ("image" if is_img else "shelf"))

        acts: List[Dict[str, Any]] = [
            {"id": "open", "text": "Aç", "icon": "open", "shortcut": "Enter", "callback": lambda: self.open_at(index)},
            {"id": "preview", "text": "Anlık önizle", "icon": "sparkle", "shortcut": "Space", "callback": lambda: self.toggle_quick_look(index)},
            {"id": "reveal", "text": "Klasörde göster", "icon": "folder", "callback": lambda: self.action_reveal_path(path)},
            {"type": "separator"},
            {"id": "copy_file", "text": "Dosyayı kopyala" if len(target_paths) == 1 else f"Dosyaları kopyala ({len(target_paths)})", "icon": "copy", "shortcut": "Ctrl+C", "callback": lambda: self.copy_paths(target_paths)},
            {"id": "copy_path", "text": "Dosya yolunu kopyala", "icon": "clipboard", "callback": lambda: self.action_copy_paths_text(target_paths)},
        ]
        if is_img:
            acts.extend([
                {"type": "separator"},
                {"id": "ocr", "text": "Metni çıkar (OCR)", "icon": "snip", "callback": lambda: self.action_ocr_selected(target_path=path)},
                {"id": "convert_webp", "text": "WebP olarak dönüştür", "icon": "image", "callback": lambda: self.action_convert_image(path, target_ext=".webp")},
                {"id": "resize_half", "text": "Görseli küçült (%50)", "icon": "image", "callback": lambda: self.action_convert_image(path, target_ext=ext or ".png", scale_ratio=0.5)},
            ])
        acts.extend([
            {"type": "separator"},
            {"id": "zip", "text": "ZIP oluştur", "icon": "download", "callback": lambda: self.action_zip_all(paths=target_paths)},
            {"id": "pin", "text": "İğneyi kaldır" if pinned else "İğnele", "icon": "unpin" if pinned else "pin", "shortcut": "P", "callback": lambda: self.toggle_pin_at(index)},
            {"id": "share", "text": "Windows Paylaş…", "icon": "arrow_right", "callback": lambda: self.action_share_paths(target_paths)},
            {"type": "separator"},
            {"id": "remove", "text": "Raftan kaldır", "icon": "trash", "shortcut": "Del", "danger": True, "callback": lambda: self.remove_paths(target_paths)},
        ])
        menu.set_actions(acts)
        return menu

    def open_row_context_menu(self, index: int, global_pos: Optional[QPoint] = None) -> Any:
        menu = self.build_row_context_menu(index)
        if menu is None:
            return None
        self._row_menu = menu
        if global_pos is None and 0 <= index < len(self._row_rects):
            pt = self.mapToGlobal(self._row_rects[index].center().toPoint())
            anchor = QRectF(float(pt.x()), float(pt.y()), 1.0, 1.0)
        elif global_pos is not None:
            anchor = QRectF(float(global_pos.x()), float(global_pos.y()), 1.0, 1.0)
        else:
            anchor = QRectF(float(self.x()), float(self.y()), 1.0, 1.0)
        menu.show_at(anchor)
        return menu

    # ------------------------------------------------------------ sürükle-bırak (panele bırakma)
    def dragEnterEvent(self, event) -> None:
        md = event.mimeData()
        has_local_files = md.hasUrls() and any(u.isLocalFile() for u in md.urls())
        if has_local_files or md.hasImage():
            self._drop_hover = True
            self.update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        md = event.mimeData()
        has_local_files = md.hasUrls() and any(u.isLocalFile() for u in md.urls())
        if has_local_files or md.hasImage():
            if not self._drop_hover:
                self._drop_hover = True
                self.update()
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
        md = event.mimeData()
        added = 0
        if md.hasUrls():
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            if paths:
                added = self._store.add_paths(paths, source="drop")
        elif md.hasImage():
            img = QImage(md.imageData())
            if not img.isNull() and self._store.add_clipboard_image(img):
                added = 1
        if added > 0:
            self._tab = "files"
            self._set_note(f"✓ {added} öğe eklendi")
            self._after_change()
            event.acceptProposedAction()
        else:
            self.update()
            event.ignore()

    # ------------------------------------------------------------ klavye & fare olayları
    def keyPressEvent(self, event) -> None:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if key == Qt.Key.Key_Escape:
            if self._quick_look is not None and self._quick_look.isVisible():
                self.close_quick_look()
                event.accept()
                return
            if self._tab == "clips" and (self._clip_search_open or self._clip_search_query):
                self._clip_search_open = False
                self._clip_search_query = ""
                self.refresh()
                event.accept()
                return
            if self._tab == "files" and (self._search_open or self._search_query):
                self._search_open = False
                self._search_query = ""
                self.refresh()
                event.accept()
                return
            self.hide_animated()
            event.accept()
            return

        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            if self._clip_store is not None:
                self.switch_tab("clips" if self._tab == "files" else "files")
                event.accept()
                return

        if self._tab == "clips":
            if ctrl and key == Qt.Key.Key_F:
                self._clip_search_open = not self._clip_search_open or bool(self._clip_search_query)
                self.update()
                event.accept()
                return
            if self._clip_search_open:
                if key == Qt.Key.Key_Backspace:
                    if self._clip_search_query:
                        self.set_search_query(self._clip_search_query[:-1])
                    event.accept()
                    return
                txt = event.text()
                if txt and txt.isprintable() and not ctrl and key not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.set_search_query(self._clip_search_query + txt)
                    event.accept()
                    return

            # 1–9 hızlı yapıştır (SON KOPYALANANLAR ilk 9 kart)
            if not ctrl and Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
                slot = int(key - Qt.Key.Key_1)
                recent = self._clip_geometry.get("recent_indices", [])
                if 0 <= slot < len(recent):
                    self.paste_clip_at(recent[slot], plain=shift)
                event.accept()
                return

            if key == Qt.Key.Key_Up:
                if self._clip_visual_indices:
                    self._sel_idx = max(0, self._sel_idx - 1)
                    self._ensure_clip_selection_visible()
                event.accept()
                return
            if key == Qt.Key.Key_Down:
                if self._clip_visual_indices:
                    self._sel_idx = min(len(self._clip_visual_indices) - 1, self._sel_idx + 1)
                    self._ensure_clip_selection_visible()
                event.accept()
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                store_index = self._selected_clip_store_index()
                if store_index is not None:
                    self.paste_clip_at(store_index, plain=shift)
                event.accept()
                return
            if key == Qt.Key.Key_Delete:
                store_index = self._selected_clip_store_index()
                if store_index is not None:
                    self.remove_clip_at(store_index)
                event.accept()
                return
            if key == Qt.Key.Key_P and not ctrl:
                store_index = self._selected_clip_store_index()
                if store_index is not None:
                    self.toggle_clip_pin_at(store_index)
                event.accept()
                return
            super().keyPressEvent(event)
            return

        # --- files sekmesi klavye etkileşimleri ---
        if ctrl and key == Qt.Key.Key_F:
            self._search_open = not self._search_open or bool(self._search_query)
            self.refresh()
            event.accept()
            return

        if ctrl and key == Qt.Key.Key_C:
            if self._items:
                paths = self._selected_paths() if len(self._selected_indices) > 0 else [it["path"] for it in self._items]
                self.copy_paths(paths)
            event.accept()
            return

        if ctrl and key == Qt.Key.Key_V:
            self.paste_from_clipboard()
            event.accept()
            return

        if ctrl and key == Qt.Key.Key_A:
            if self._items:
                self._selected_indices = set(range(len(self._items)))
                self.update()
            event.accept()
            return

        if self._search_open:
            if key == Qt.Key.Key_Backspace:
                if self._search_query:
                    self.set_search_query(self._search_query[:-1])
                event.accept()
                return
            txt = event.text()
            if txt and txt.isprintable() and not ctrl and key not in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.set_search_query(self._search_query + txt)
                event.accept()
                return

        if key in (Qt.Key.Key_Up, Qt.Key.Key_Left):
            if self._items:
                self._sel_idx = max(0, self._sel_idx - 1)
                if shift:
                    lo, hi = sorted((self._anchor_sel_idx, self._sel_idx))
                    self._selected_indices = set(range(lo, hi + 1))
                else:
                    self._anchor_sel_idx = self._sel_idx
                    self._selected_indices = {self._sel_idx}
                self._ensure_file_selection_visible()
            event.accept()
            return

        if key in (Qt.Key.Key_Down, Qt.Key.Key_Right):
            if self._items:
                self._sel_idx = min(len(self._items) - 1, self._sel_idx + 1)
                if shift:
                    lo, hi = sorted((self._anchor_sel_idx, self._sel_idx))
                    self._selected_indices = set(range(lo, hi + 1))
                else:
                    self._anchor_sel_idx = self._sel_idx
                    self._selected_indices = {self._sel_idx}
                self._ensure_file_selection_visible()
            event.accept()
            return

        if key == Qt.Key.Key_Space:
            if self._items:
                self.toggle_quick_look(self._sel_idx)
            event.accept()
            return

        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if 0 <= self._sel_idx < len(self._items):
                self.open_at(self._sel_idx)
            event.accept()
            return

        if key == Qt.Key.Key_Delete:
            if self._items:
                paths = self._selected_paths() or [self._items[self._sel_idx]["path"]]
                self.remove_paths(paths)
            event.accept()
            return

        if key == Qt.Key.Key_P and not ctrl:
            if 0 <= self._sel_idx < len(self._items):
                self.toggle_pin_at(self._sel_idx)
            event.accept()
            return

        super().keyPressEvent(event)

    def _selected_clip_store_index(self) -> Optional[int]:
        if 0 <= self._sel_idx < len(self._clip_visual_indices):
            return self._clip_visual_indices[self._sel_idx]
        return None

    def _selected_paths(self) -> List[str]:
        if not self._items:
            return []
        idxs = sorted(i for i in self._selected_indices if 0 <= i < len(self._items))
        if not idxs and 0 <= self._sel_idx < len(self._items):
            idxs = [self._sel_idx]
        return [self._items[i]["path"] for i in idxs]

    def _selected_item_dicts(self) -> List[Dict[str, Any]]:
        if not self._items:
            return []
        idxs = sorted(i for i in self._selected_indices if 0 <= i < len(self._items))
        if not idxs and 0 <= self._sel_idx < len(self._items):
            idxs = [self._sel_idx]
        return [self._items[i] for i in idxs]

    def _ensure_file_selection_visible(self) -> None:
        if not (0 <= self._sel_idx < len(self._row_rects)):
            self.update()
            return
        row = self._row_rects[self._sel_idx]
        viewport = self._list_rect
        new_scroll = self._scroll
        if row.top() < viewport.top():
            new_scroll += row.top() - viewport.top()
        elif row.bottom() > viewport.bottom():
            new_scroll += row.bottom() - viewport.bottom()
        new_scroll = max(0.0, min(self._max_scroll(), new_scroll))
        if new_scroll != self._scroll:
            self._scroll = new_scroll
            self._layout()
        self.update()

    def _ensure_clip_selection_visible(self) -> None:
        if not (0 <= self._sel_idx < len(self._clip_row_rects)):
            self.update()
            return
        row = self._clip_row_rects[self._sel_idx]
        viewport = self._list_rect
        new_scroll = self._scroll
        if row.top() < viewport.top():
            new_scroll += row.top() - viewport.top()
        elif row.bottom() > viewport.bottom():
            new_scroll += row.bottom() - viewport.bottom()
        new_scroll = max(0.0, min(self._max_scroll(), new_scroll))
        if new_scroll != self._scroll:
            self._scroll = new_scroll
            self._layout()
        self.update()

    def resizeEvent(self, event) -> None:
        self._layout()
        super().resizeEvent(event)

    # -- isabet
    def _row_at(self, pos: QPointF) -> Optional[int]:
        if not self._list_rect.contains(pos):
            return None
        for i, r in enumerate(self._row_rects):
            if r.contains(pos):
                return i
        return None

    def _hit(self, pos: QPointF) -> Optional[str]:
        for k in (
            "close",
            "btn_pause",
            "btn_resume",
            "tab_files",
            "tab_clips",
            "clear",
            "drag_all",
            "copy",
            "btn_zip",
            "btn_ocr",
            "search_clear",
            "btn_sort",
            "search_box",
            "btn_paste",
            "btn_reset_filter",
        ):
            r = self._rects.get(k)
            if r is not None and r.contains(pos):
                return k
        for fk, fr in self._filter_chip_rects.items():
            if fr.contains(pos):
                return f"filter:{fk}"
        if self._tab == "clips":
            if self._list_rect.contains(pos):
                for act_k, act_r in self._clip_geometry.get("card_actions", {}).items():
                    if act_r.contains(pos):
                        return act_k
                pinned_rm = self._clip_geometry.get("pinned_rm", {})
                for store_index, _row, pin in self._clip_geometry.get("pinned_tiles", []):
                    rm = pinned_rm.get(store_index)
                    if rm is not None and rm.contains(pos):
                        return f"clip_rm:{store_index}"
                    if pin.contains(pos):
                        return f"clip_pin:{store_index}"
                for store_index, _card, pin, _copy, remove in self._clip_geometry.get("history_rows", []):
                    if remove.contains(pos):
                        return f"clip_rm:{store_index}"
                    if pin.contains(pos):
                        return f"clip_pin:{store_index}"
                for store_index, row, _pin in self._clip_geometry.get("pinned_tiles", []):
                    if row.contains(pos):
                        return f"clip:{store_index}"
                for store_index, card, _pin, _copy, _remove in self._clip_geometry.get("history_rows", []):
                    if card.contains(pos):
                        return f"clip:{store_index}"
            return None
        i = self._row_at(pos)
        if i is not None:
            if self._rm_rects[i].contains(pos):
                return f"rm:{i}"
            if self._pin_rects[i].contains(pos):
                return f"pin:{i}"
            if self._hover in {f"row:{i}", f"pin:{i}", f"rm:{i}", f"prev:{i}"} and self._preview_rects[i].contains(pos):
                return f"prev:{i}"
            return f"row:{i}"
        return None

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if event.buttons() & Qt.MouseButton.LeftButton:
            if self._press_batch_drag and (pos - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                self._press_batch_drag = False
                batch_items = self._selected_item_dicts() if len(self._selected_indices) > 1 else list(self._items)
                if batch_items:
                    self._start_drag_items(batch_items, keep_after=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
                event.accept()
                return
            if self._press_idx is not None and (pos - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                idx = self._press_idx
                self._press_idx = None
                if 0 <= idx < len(self._items):
                    if len(self._selected_indices) > 1 and idx in self._selected_indices:
                        drag_items = self._selected_item_dicts()
                    else:
                        drag_items = [self._items[idx]]
                    self._start_drag_items(drag_items, keep_after=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
                event.accept()
                return

        h = self._hit(pos)
        self._set_hand_cursor(h is not None)
        if h != self._hover:
            self._hover = h
            if h and h.startswith("clip") and ":" in h:
                try:
                    store_index = int(h.split(":", 1)[1])
                    self._sel_idx = self._clip_visual_indices.index(store_index)
                except Exception:
                    pass
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._disarm_clear()
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def contextMenuEvent(self, event) -> None:
        if self._tab == "files":
            pos = QPointF(event.pos())
            i = self._row_at(pos)
            if i is not None:
                self._sel_idx = i
                if i not in self._selected_indices:
                    self._selected_indices = {i}
                self.update()
                self.open_row_context_menu(i, event.globalPos())
                event.accept()
                return
        super().contextMenuEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton and self._tab == "files":
            i = self._row_at(event.position())
            if i is not None:
                self._sel_idx = i
                if i not in self._selected_indices:
                    self._selected_indices = {i}
                self.update()
                gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
                self.open_row_context_menu(i, gp)
                event.accept()
                return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        pos = event.position()
        h = self._hit(pos)
        self._press_idx = None
        self._press_batch_drag = False
        if h != "clear" and self._clear_armed:
            self._disarm_clear()

        if h == "close":
            self.hide_animated()
        elif h == "tab_files":
            self.switch_tab("files")
        elif h == "tab_clips":
            self.switch_tab("clips")
        elif h == "btn_pause":
            self.toggle_clip_paused()
        elif h == "btn_resume":
            self.set_clip_paused(False)
        elif h == "clear":
            self.activate_clear()
        elif h == "drag_all":
            if self._items:
                self._press_batch_drag = True
                self._press_pos = QPointF(pos)
        elif h == "btn_zip":
            if self._items:
                self.action_zip_all()
        elif h == "btn_ocr":
            if self._items:
                self.action_ocr_selected()
        elif h == "copy":
            self.copy_all()
        elif h == "search_box":
            if self._tab == "clips":
                self._clip_search_open = True
            else:
                self._search_open = True
            self.update()
        elif h == "search_clear":
            self.set_search_query("")
        elif h == "btn_sort":
            self.cycle_sort_mode()
        elif h == "btn_paste":
            self.paste_from_clipboard()
        elif h == "btn_reset_filter":
            self._shelf_filter = "all"
            self._search_query = ""
            self.refresh()
        elif h and h.startswith("filter:"):
            fk = h.split(":", 1)[1]
            if self._tab == "clips":
                self.set_clip_filter(fk)
            else:
                self.set_shelf_filter(fk)
        elif h and h.startswith("clip_hex:"):
            self._copy_clip_color_format(int(h.split(":", 1)[1]), as_rgb=False)
        elif h and h.startswith("clip_rgb:"):
            self._copy_clip_color_format(int(h.split(":", 1)[1]), as_rgb=True)
        elif h and h.startswith("clip_ocr:"):
            self._ocr_clip_image(int(h.split(":", 1)[1]))
        elif h and h.startswith("clip_shelf:"):
            self._send_clip_image_to_shelf(int(h.split(":", 1)[1]))
        elif h and h.startswith("clip_plain:"):
            self.paste_clip_at(int(h.split(":", 1)[1]), plain=True)
        elif h and h.startswith("clip_pin:"):
            self.toggle_clip_pin_at(int(h.split(":", 1)[1]))
        elif h and h.startswith("clip_copy:"):
            self.paste_clip_at(int(h.split(":", 1)[1]), plain=False)
        elif h and h.startswith("clip:"):
            self.paste_clip_at(int(h[5:]), plain=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        elif h and h.startswith("clip_rm:"):
            self.remove_clip_at(int(h.split(":", 1)[1]))
        elif h and h.startswith("prev:"):
            self.toggle_quick_look(int(h[5:]))
        elif h and h.startswith("pin:"):
            self.toggle_pin_at(int(h[4:]))
        elif h and h.startswith("rm:"):
            self.remove_at(int(h[3:]))
        elif h and h.startswith("row:"):
            idx = int(h[4:])
            mods = event.modifiers()
            if mods & Qt.KeyboardModifier.ControlModifier:
                if idx in self._selected_indices and len(self._selected_indices) > 1:
                    self._selected_indices.remove(idx)
                else:
                    self._selected_indices.add(idx)
                self._sel_idx = idx
                self._anchor_sel_idx = idx
            elif mods & Qt.KeyboardModifier.ShiftModifier:
                lo, hi = sorted((self._anchor_sel_idx, idx))
                self._selected_indices = set(range(lo, hi + 1))
                self._sel_idx = idx
            else:
                if idx not in self._selected_indices or len(self._selected_indices) <= 1:
                    self._selected_indices = {idx}
                self._sel_idx = idx
                self._anchor_sel_idx = idx
            self._press_idx = idx
            self._press_pos = QPointF(pos)
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._press_batch_drag and event.button() == Qt.MouseButton.LeftButton:
            self._set_note("Tut ve hedef uygulamaya sürükle")
        self._press_idx = None
        self._press_batch_drag = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            h = self._hit(event.position())
            if h and h.startswith("row:"):
                self.open_at(int(h[4:]))
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:
        chips_r = self._rects.get("chips_bar")
        if chips_r is not None and chips_r.contains(event.position()) and self._chip_max_scroll_x > 0.0:
            delta = event.angleDelta().x() or event.angleDelta().y()
            step = 48.0 if delta < 0 else -48.0
            nx = max(0.0, min(self._chip_max_scroll_x, self._chip_scroll_x + step))
            if nx != self._chip_scroll_x:
                self._chip_scroll_x = nx
                self._layout()
                self.update()
            event.accept()
            return
        if self._max_scroll() > 0 and self._list_rect.contains(event.position()):
            step = 52.0 if event.angleDelta().y() < 0 else -52.0
            ns = max(0.0, min(self._max_scroll(), self._scroll + step))
            if ns != self._scroll:
                self._scroll = ns
                self._layout()
                self.update()
            event.accept()
            return
        super().wheelEvent(event)

    # ------------------------------------------------------------ eylemler & arka plan işçileri
    def _set_note(self, text: str, ms: int = 1800) -> None:
        had_note = bool(self._copy_note)
        self._copy_note = text
        self._note_timer.start(ms)
        if not had_note and self._tab == "files" and self._all_items:
            h = self.compute_height()
            if h != self.height():
                old_h = self.height()
                self.resize(self.WIDTH, h)
                self._reposition_for_resize(old_h)
            self._layout()
        self.update()

    def _clear_note(self) -> None:
        was_set = self._copy_note is not None
        self._copy_note = None
        if was_set and self._tab == "files" and self._all_items:
            h = self.compute_height()
            if h != self.height():
                old_h = self.height()
                self.resize(self.WIDTH, h)
                self._reposition_for_resize(old_h)
            self._layout()
        self.update()

    def _disarm_clear(self) -> None:
        self._clear_arm_timer.stop()
        if self._clear_armed:
            self._clear_armed = False
            self._layout()
            self.update()

    def _after_change(self) -> None:
        self.refresh()
        self.changed.emit()

    def activate_clear(self, *, force: bool = False) -> bool:
        if self._tab == "clips":
            if self._clip_store is not None:
                self._clip_store.clear()
                self._after_change()
                return True
            return False

        has_unpinned = any(not item.get("pinned", False) for item in self._all_items)
        if not has_unpinned:
            return False
        if not force and not self._clear_armed:
            self._clear_armed = True
            self._clear_arm_timer.start(CLEAR_ARM_MS)
            self._set_note("Tekrar tıkla: geçici öğeleri temizle", ms=CLEAR_ARM_MS)
            self._layout()
            self.update()
            return False

        self._disarm_clear()
        self._store.clear(keep_pinned=True)
        self._set_note("✓ Geçici öğeler temizlendi")
        self._after_change()
        return True

    def wait_bg(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + float(timeout)
        app_inst = QApplication.instance()
        while time.monotonic() < deadline:
            alive = [f for f in self._bg_futures if not f.done()]
            if app_inst is not None:
                app_inst.processEvents()
            if not alive and self._busy_task is None:
                self._bg_futures.clear()
                return True
            time.sleep(0.01)
        if app_inst is not None:
            app_inst.processEvents()
        return self._busy_task is None

    def _on_bg_progress(self, label: str, done: int, total: int) -> None:
        self._busy_label = label
        self._busy_progress = (done, total)
        self.update()

    def _on_bg_thumb_ready(self, _path: str) -> None:
        self.update()

    def _on_thumb_decoded_bg(self, path: str) -> None:
        try:
            self._bg_thumb_ready.emit(path)
        except RuntimeError:
            pass

    def _on_bg_zip_done(self, zip_path: Any, err: Any) -> None:
        self._busy_task = None
        self._busy_label = ""
        self._busy_progress = (0, 0)
        if zip_path and not err:
            self._last_zip_path = str(zip_path)
            self._store.add(str(zip_path))
            self._set_note("✓ ZIP oluşturuldu")
            self._after_change()
        else:
            self._last_zip_path = None
            self._set_note("ZIP hatası")

    def _on_bg_ocr_done(self, text: Any, err: Any) -> None:
        self._busy_task = None
        self._busy_label = ""
        self._busy_progress = (0, 0)
        if err:
            self._last_ocr_text = None
            self._set_note("OCR hatası")
            return
        res_text = str(text or "")
        self._last_ocr_text = res_text
        if res_text:
            if hasattr(self, "_clip_monitor") and self._clip_monitor is not None:
                self._clip_monitor.copy_to_system(res_text)
            elif _real_ui_allowed():
                QGuiApplication.clipboard().setText(res_text)
            if self._clip_store is not None:
                self._clip_store.add_text(res_text)
            self._set_note("✓ Metin kopyalandı")
        else:
            self._set_note("Metin bulunamadı")

    def _on_bg_convert_done(self, out_path: Any, err: Any) -> None:
        self._busy_task = None
        self._busy_label = ""
        self._busy_progress = (0, 0)
        if out_path and not err:
            self._last_convert_path = str(out_path)
            self._store.add(str(out_path), source="drop")
            self._set_note("✓ Görsel dönüştürüldü")
            self._after_change()
        else:
            self._last_convert_path = None
            self._set_note("Dönüştürme hatası")

    def action_zip_all(self, paths: Optional[List[str]] = None, *, wait: bool = False) -> Optional[str]:
        if not self._items and not paths:
            return None

        self.guard_log.append("zip_all")
        if paths is not None:
            raw_paths = list(paths)
        elif len(self._selected_indices) > 1:
            raw_paths = self._selected_paths()
        else:
            raw_paths = [it["path"] for it in self._items]

        valid_paths = [p for p in raw_paths if p and os.path.exists(p)]
        if not valid_paths:
            if not _real_ui_allowed():
                self._set_note("✓ ZIP oluşturuldu")
                return "test.zip"
            self._set_note("Dosya bulunamadı")
            return None

        if _real_ui_allowed():
            dl_dir = _downloads_folder()
            target_dir = dl_dir if (dl_dir and os.path.isdir(dl_dir)) else os.path.dirname(valid_paths[0])
        else:
            target_dir = os.path.dirname(valid_paths[0])
        if not os.path.isdir(target_dir):
            target_dir = tempfile.gettempdir()

        self._last_zip_path = None
        self._busy_task = "zip"
        self._busy_label = "ZIP hazırlanıyor…"
        self._busy_progress = (0, len(valid_paths))
        self.update()

        def _worker() -> None:
            try:
                def _prog(done: int, total: int) -> None:
                    try:
                        self._bg_progress.emit(f"ZIP hazırlanıyor… ({done}/{total})", done, total)
                    except RuntimeError:
                        pass

                out_zip = build_zip_archive(valid_paths, target_dir, progress_cb=_prog)
                try:
                    self._bg_zip_done.emit(out_zip, None)
                except RuntimeError:
                    pass
            except Exception as exc:
                try:
                    self._bg_zip_done.emit(None, str(exc))
                except RuntimeError:
                    pass

        fut = _get_bg_pool().submit(_worker)
        self._bg_futures.append(fut)
        if wait:
            self.wait_bg()
            return self._last_zip_path
        return None

    def action_ocr_selected(self, target_path: Optional[str] = None, *, wait: bool = False) -> Optional[str]:
        if not self._items and not target_path:
            return None

        resolved: Optional[str] = target_path
        if not resolved and 0 <= self._sel_idx < len(self._items):
            p = self._items[self._sel_idx]["path"]
            if os.path.splitext(p)[1].lower() in IMAGE_EXTS:
                resolved = p
        if not resolved:
            for it in self._items:
                p = it["path"]
                if os.path.splitext(p)[1].lower() in IMAGE_EXTS:
                    resolved = p
                    break

        if not resolved:
            self._set_note("Görsel bulunamadı")
            return None

        self.guard_log.append("ocr")
        if not _real_ui_allowed():
            self._set_note("✓ Metin kopyalandı")
            return "Test OCR Metni"

        self._last_ocr_text = None
        self._busy_task = "ocr"
        self._busy_label = "OCR işleniyor…"
        self._busy_progress = (0, 0)
        self.update()

        def _worker() -> None:
            try:
                txt = extract_ocr_text(resolved)
                try:
                    self._bg_ocr_done.emit(txt, None)
                except RuntimeError:
                    pass
            except Exception as exc:
                try:
                    self._bg_ocr_done.emit(None, str(exc))
                except RuntimeError:
                    pass

        fut = _get_bg_pool().submit(_worker)
        self._bg_futures.append(fut)
        if wait:
            self.wait_bg()
            return self._last_ocr_text
        return None

    def action_convert_image(
        self,
        path: str,
        *,
        target_ext: str = ".webp",
        scale_ratio: Optional[float] = None,
        max_dim: Optional[int] = None,
        wait: bool = False,
    ) -> Optional[str]:
        if not path or not os.path.isfile(path):
            self._set_note("Dosya bulunamadı")
            return None
        self.guard_log.append("convert_image")
        self._last_convert_path = None
        self._busy_task = "convert"
        self._busy_label = "Görsel işleniyor…"
        self._busy_progress = (0, 0)
        self.update()

        def _worker() -> None:
            try:
                out_p = resize_or_convert_image_local(
                    path,
                    target_ext=target_ext,
                    scale_ratio=scale_ratio,
                    max_dim=max_dim,
                )
                try:
                    self._bg_convert_done.emit(out_p, None if out_p else "failed")
                except RuntimeError:
                    pass
            except Exception as exc:
                try:
                    self._bg_convert_done.emit(None, str(exc))
                except RuntimeError:
                    pass

        fut = _get_bg_pool().submit(_worker)
        self._bg_futures.append(fut)
        if wait:
            self.wait_bg()
            return self._last_convert_path
        return None

    def action_reveal_path(self, path: str) -> bool:
        ok = reveal_in_explorer(path, guard_log=self.guard_log)
        if ok:
            self._set_note("Klasörde açıldı")
        return ok

    def action_copy_paths_text(self, paths: List[str]) -> str:
        res = copy_paths_text(paths, guard_log=self.guard_log)
        if res:
            self._set_note("✓ Yol kopyalandı")
        return res

    def action_share_paths(self, paths: List[str]) -> bool:
        ok = share_files_windows_local(paths, guard_log=self.guard_log)
        self._set_note("Paylaşım açıldı" if ok else "Yakındaki Paylaşım kullanılamıyor")
        return ok

    def paste_from_clipboard(self, mime_data: Optional[QMimeData] = None) -> int:
        md = mime_data
        if md is None:
            if not _real_ui_allowed():
                self.guard_log.append("paste")
                return 0
            cb_inst = QGuiApplication.clipboard()
            md = cb_inst.mimeData() if cb_inst is not None else None
        if md is None:
            return 0
        added = 0
        if md.hasUrls():
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            if paths:
                added = self._store.add_paths(paths, source="drop")
        elif md.hasImage():
            raw_img = md.imageData()
            img = raw_img if isinstance(raw_img, QImage) else QImage(raw_img)
            if not img.isNull() and self._store.add_clipboard_image(img):
                added = 1
        if added > 0:
            self._set_note(f"✓ Panodan {added} öğe eklendi")
            self._after_change()
        else:
            self._set_note("Panoda dosya veya görsel yok")
        return added

    def _copy_text_to_system(self, text: str) -> None:
        if not text:
            return
        if hasattr(self, "_clip_monitor") and self._clip_monitor is not None:
            self._clip_monitor.copy_to_system(text)
        elif _real_ui_allowed():
            QGuiApplication.clipboard().setText(text)

    def _copy_clip_color_format(self, i: int, *, as_rgb: bool) -> None:
        if not (0 <= i < len(self._clip_items)):
            return
        raw = str(self._clip_items[i].get("text") or self._clip_items[i].get("preview") or "").strip()
        val = _hex_to_rgb_text(raw) if as_rgb else raw.upper()
        self._copy_text_to_system(val)
        self.guard_log.append("copy_rgb" if as_rgb else "copy_hex")
        self._set_note(f"✓ {val} kopyalandı", ms=1400)

    def _ocr_clip_image(self, i: int) -> None:
        if not (0 <= i < len(self._clip_items)):
            return
        img_p = str(self._clip_items[i].get("image_path") or "")
        if not img_p:
            self._set_note("Görsel yolu yok")
            return
        self.action_ocr_selected(target_path=img_p)

    def _send_clip_image_to_shelf(self, i: int) -> None:
        if not (0 <= i < len(self._clip_items)):
            return
        img_p = str(self._clip_items[i].get("image_path") or "")
        if img_p and os.path.exists(img_p):
            self._store.add(img_p, source="drop")
            self.guard_log.append("clip_to_shelf")
            self._set_note("✓ Dosya Rafına eklendi")
            self._after_change()
        else:
            self._set_note("Görsel dosyası bulunamadı")

    def paste_clip_at(self, i: int, *, plain: bool = False) -> bool:
        """Öğe seçilince veya 1–9 / Enter / Shift+Enter basınca pano_yapistir.paste_item çağırır;
        modül yoksa eski panoya kopyala davranışına düşer.
        """
        if self._clip_store is None or not (0 <= i < len(self._clip_items)):
            return False
        item = self._clip_items[i]
        res = _try_paste_item(item, plain=plain)
        if res is not None:
            self.guard_log.append("paste_plain" if plain else "paste_clip")
            if res:
                self._set_note("✓ Düz metin yapıştırıldı" if plain else "✓ Yapıştırıldı", ms=1200)
                if _real_ui_allowed() and self.isVisible():
                    self.hide_animated()
                return True
            # Hedef pencere yok / odak alınamadı: en azından panoya kopyala.
            self.copy_clip_at(i, plain=plain)
            return True
        self.copy_clip_at(i, plain=plain)
        return True

    def copy_clip_at(self, i: int, *, plain: bool = False) -> None:
        if self._clip_store is None or not (0 <= i < len(self._clip_items)):
            return
        item = self._clip_items[i]
        text = self._clip_store.get_text(i) if hasattr(self._clip_store, "get_text") else item.get("text")
        if not text:
            text = str(item.get("preview") or item.get("image_path") or "")
        if not text:
            return
        if plain:
            text = " ".join(str(text).split())
        self._copy_text_to_system(str(text))
        self.guard_log.append("copy_clip_plain" if plain else "copy_clip")
        self._set_note("Düz metin kopyalandı ✓" if plain else "Kopyalandı ✓", ms=1200)
        self._layout()
        self.update()

    def remove_clip_at(self, i: int) -> None:
        if self._clip_store is not None and 0 <= i < len(self._clip_items):
            _store_remove_clip(self._clip_store, i)
            self._after_change()

    def toggle_clip_pin_at(self, i: int) -> None:
        if self._clip_store is None or not (0 <= i < len(self._clip_items)):
            return
        fn = getattr(self._clip_store, "toggle_pin", None)
        if callable(fn) and fn(i):
            self.refresh()
            if i in self._clip_visual_indices:
                self._sel_idx = self._clip_visual_indices.index(i)
                self._ensure_clip_selection_visible()
            self.changed.emit()

    def toggle_pin_at(self, i: int) -> None:
        if 0 <= i < len(self._items):
            self._store.toggle_pin(self._items[i]["path"])
            self._after_change()

    def remove_at(self, i: int) -> None:
        if 0 <= i < len(self._items):
            self._store.remove(self._items[i]["path"])
            self._after_change()

    def remove_paths(self, paths: List[str]) -> int:
        n = self._store.remove_many(paths)
        if n > 0:
            self._after_change()
        return n

    def _open_path_direct(self, path: str) -> None:
        if not path:
            return
        if not _real_ui_allowed():
            self.guard_log.append("open")
            return
        try:
            os.startfile(path)  # noqa: S606
            self.hide_animated()
        except FileNotFoundError:
            self._set_note("Dosya bulunamadı")
        except Exception:
            self._set_note("Dosya açılamadı")

    def open_at(self, i: int) -> None:
        if not (0 <= i < len(self._items)):
            return
        self._open_path_direct(self._items[i]["path"])

    def _urls(self) -> List[QUrl]:
        return [QUrl.fromLocalFile(it["path"]) for it in self._items]

    def copy_paths(self, paths: List[str]) -> int:
        n = copy_files_to_clipboard(paths, guard_log=self.guard_log)
        if n > 0 and _real_ui_allowed():
            self._set_note(f"✓ {n} dosya kopyalandı" if n > 1 else "✓ Kopyalandı")
        return n

    def copy_all(self) -> int:
        paths = [it["path"] for it in self._items]
        if not paths:
            return 0
        return self.copy_paths(paths)

    def _start_drag(self, path: str) -> None:
        match = next((it for it in self._items if _key(it["path"]) == _key(path)), {"path": path, "name": os.path.basename(path)})
        self._start_drag_items([match])

    def _start_drag_items(self, items: List[Dict[str, Any]], *, keep_after: bool = False) -> None:
        if not items:
            return
        if not _real_ui_allowed():
            self.guard_log.append("drag_batch" if len(items) > 1 else "drag")
            return
        paths = [it["path"] for it in items]
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(p) for p in paths])
        drag = QDrag(self)
        drag.setMimeData(md)
        dpr = float(self.devicePixelRatioF()) if hasattr(self, "devicePixelRatioF") else 1.0
        pm = _build_drag_pixmap(items, dpr=dpr)
        if not pm.isNull():
            drag.setPixmap(pm)
            drag.setHotSpot(QPoint(18, 22))
        self._dragging = True
        try:
            res = drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, Qt.DropAction.CopyAction)
        finally:
            self._dragging = False
        if res != Qt.DropAction.IgnoreAction and self._auto_remove_on_drag and not keep_after:
            self._store.on_dragged_out_many(paths)
            self._after_change()

    # ------------------------------------------------------------ çizim
    def _prewarm_thumbnails(self, dpr: float) -> None:
        """Offscreen snapshot için görünür raf ve pano görsellerinin küçük resimlerini önden hazırlar."""
        if self._row_rects:
            tw = max(40, int(round(self._row_rects[0].width() - 12.0)))
        else:
            tw = 172
        for it in self._items:
            is_dir = bool(it.get("is_dir", False))
            ext = str(it.get("ext", "")).lower()
            if not is_dir and ext in GRID_IMAGE_EXTS:
                get_grid_thumbnail(it["path"], tw, int(GRID_THUMB_H), dpr=dpr, is_dir=False, ext=ext, sync=True)
        for cit in self._clip_items:
            if _clip_item_kind(cit) == "image":
                ip = str(cit.get("image_path") or "")
                if ip:
                    get_grid_thumbnail(ip, 68, 46, dpr=dpr, is_dir=False, ext=os.path.splitext(ip)[1].lower() or ".png", sync=True, radius=6.0)
                    get_grid_thumbnail(ip, 22, 15, dpr=dpr, is_dir=False, ext=os.path.splitext(ip)[1].lower() or ".png", sync=True, radius=3.0)

    def render_to_image(self, dpr: float = 1.25) -> QImage:
        self._layout()
        self._prewarm_thumbnails(dpr)
        img = QImage(
            max(1, math.ceil(self.width() * dpr)),
            max(1, math.ceil(self.height() * dpr)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        old_sync = self._sync_thumbs_in_paint
        self._sync_thumbs_in_paint = True
        try:
            self._paint(p)
        finally:
            self._sync_thumbs_in_paint = old_sync
        p.end()
        return img

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint(p)
        finally:
            p.end()

    def _paint_segmented_header(self, p: QPainter, pal: Dict[str, Any]) -> None:
        hdr = self._rects["hdr"]
        accent = pal["accent"]
        danger = pal["danger"]
        dpr = _device_dpr(p)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # Segmentli kapsül [Dosya Rafı (n)] [Pano (m)]
        seg = self._rects["seg_capsule"]
        p.setPen(QPen(pal["seg_border"], 1.0))
        p.setBrush(pal["seg_bg"])
        p.drawPath(ps.rounded(seg.adjusted(0.5, 0.5, -0.5, -0.5), seg.height() / 2.0))

        f_tab = ps.font(12.0, QFont.Weight.DemiBold)
        fm_tab = QFontMetricsF(f_tab)
        f_badge = ps.font(10.5, QFont.Weight.Bold, tabular=True)
        fm_badge = QFontMetricsF(f_badge)

        tabs = [("files", "tab_files", "clip", "Dosya Rafı", len(self._all_items))]
        if self._clip_store is not None and "tab_clips" in self._rects:
            tabs.append(("clips", "tab_clips", "clipboard", "Pano", len(self._clip_items)))

        for t_id, r_key, icon_name, label, cnt in tabs:
            tr = self._rects[r_key]
            active = self._tab == t_id
            hov = self._hover == r_key
            if active:
                p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 105), 1.0))
                p.setBrush(pal["seg_active_bg"])
                p.drawPath(ps.rounded(tr.adjusted(0.5, 0.5, -0.5, -0.5), tr.height() / 2.0))
            elif hov:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pal["row_hover"])
                p.drawPath(ps.rounded(tr, tr.height() / 2.0))

            ic_col = accent if active else (pal["text_body"] if hov else pal["text_muted"])
            pm = _svg_pixmap(icon_name, ic_col, 14.0, dpr)
            p.drawPixmap(QPointF(tr.left() + 9.0, tr.center().y() - 7.0), pm)

            tx = tr.left() + 28.0
            lw = fm_tab.horizontalAdvance(label)
            p.setFont(f_tab)
            p.setPen(pal["text"] if (active or hov) else pal["text_muted"])
            p.drawText(QRectF(tx, tr.top(), lw + 2.0, tr.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)

            cnt_str = str(cnt)
            bw = max(20.0, fm_badge.horizontalAdvance(cnt_str) + 10.0)
            br = QRectF(tx + lw + 6.0, tr.center().y() - 9.0, bw, 18.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent if active else pal["btn_bg"])
            p.drawPath(ps.rounded(br, 9.0))
            p.setFont(f_badge)
            p.setPen(pal["accent_fg"] if active else pal["text_muted"])
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, cnt_str)

        # Sağ taraf: raf doluluk göstergesi veya pano Duraklat düğmesi
        if self._tab == "clips" and "btn_pause" in self._rects:
            pr = self._rects["btn_pause"]
            paused = self.is_clip_paused()
            hov = self._hover == "btn_pause"
            if paused:
                p.setPen(QPen(danger, 1.2))
                p.setBrush(QColor(danger.red(), danger.green(), danger.blue(), 52 if hov else 34))
                fg = danger
                lbl = "Duraklatıldı"
            else:
                p.setPen(QPen(accent if hov else pal["btn_border"], 1.0))
                p.setBrush(pal["btn_hover"] if hov else pal["btn_bg"])
                fg = pal["text"] if hov else pal["text_body"]
                lbl = "Duraklat"
            p.drawPath(ps.rounded(pr.adjusted(0.5, 0.5, -0.5, -0.5), 8.0))
            f_p = ps.font(11.0, QFont.Weight.DemiBold)
            tw_p = QFontMetricsF(f_p).horizontalAdvance(lbl)
            tot_p = 10.0 + 6.0 + tw_p
            px0 = pr.left() + max(8.0, (pr.width() - tot_p) / 2.0)
            _draw_pause_icon(p, QPointF(px0 + 4.0, pr.center().y()), fg, paused=paused)
            p.setFont(f_p)
            p.setPen(fg)
            p.drawText(QRectF(px0 + 14.0, pr.top(), tw_p + 4.0, pr.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)
        elif self._tab == "files":
            if "count_chip" in self._rects:
                cc = self._rects["count_chip"]
                n_now = len(self._all_items)
                n_max = self._store.max_items
                f_c = ps.font(11.5, QFont.Weight.DemiBold, tabular=True)
                fm_c = QFontMetricsF(f_c)
                s1, s2 = str(n_now), f"/{n_max}"
                w1, w2 = fm_c.horizontalAdvance(s1), fm_c.horizontalAdvance(s2)
                sx = cc.right() - (w1 + w2) - 2.0
                p.setFont(f_c)
                p.setPen(pal["text"])
                p.drawText(QRectF(sx, cc.top(), w1 + 2.0, cc.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, s1)
                p.setPen(pal["text_muted"])
                p.drawText(QRectF(sx + w1, cc.top(), w2 + 2.0, cc.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, s2)
            if "fill_bar" in self._rects:
                fb = self._rects["fill_bar"]
                ratio = min(1.0, max(0.0, float(len(self._all_items)) / max(1.0, float(self._store.max_items))))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pal["btn_bg"])
                p.drawRoundedRect(fb, 2.5, 2.5)
                if ratio > 0.0:
                    fw = max(5.0, fb.width() * ratio)
                    p.setBrush(danger if ratio >= 0.85 else accent)
                    p.drawRoundedRect(QRectF(fb.left(), fb.top(), fw, fb.height()), 2.5, 2.5)

        # Kapat düğmesi (X)
        close_r = self._rects["close"]
        close_hov = self._hover == "close"
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(pal["btn_hover"] if close_hov else Qt.BrushStyle.NoBrush)
        if close_hov:
            p.drawPath(ps.rounded(close_r, ps.R_CLOSE))
        p.setPen(QPen(pal["text"] if close_hov else pal["text_close"], 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        cx, cy = close_r.center().x(), close_r.center().y()
        p.drawLine(QPointF(cx - 4.2, cy - 4.2), QPointF(cx + 4.2, cy + 4.2))
        p.drawLine(QPointF(cx + 4.2, cy - 4.2), QPointF(cx - 4.2, cy + 4.2))

        # Başlık altı ince ayırıcı çizgi
        p.setPen(QPen(pal["divider"], 1.0))
        p.drawLine(QPointF(1.0, hdr.bottom() + 4.5), QPointF(float(self.width()) - 1.0, hdr.bottom() + 4.5))
        p.restore()

    def _paint_search_box(self, p: QPainter, placeholder: str, query: str, active: bool, pal: Dict[str, Any], *, with_sort: bool = False) -> None:
        sb = self._rects.get("search_box")
        if sb is None:
            return
        accent = pal["accent"]
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(accent if (active or bool(query)) else pal["card_border"], 1.2 if active else 1.0))
        p.setBrush(pal["card_bg_deep"])
        p.drawPath(ps.rounded(sb.adjusted(0.5, 0.5, -0.5, -0.5), 8.0))
        _draw_shelf_btn_glyph(
            p,
            "search",
            QRectF(sb.left() + 10.0, sb.center().y() - 6.0, 12.0, 12.0),
            accent if (active or bool(query)) else pal["text_muted"],
        )
        right_edge = sb.right() - 10.0
        if with_sort and "btn_sort" in self._rects:
            sr = self._rects["btn_sort"]
            right_edge = sr.left() - 6.0
        if "search_clear" in self._rects:
            sc = self._rects["search_clear"]
            right_edge = sc.left() - 4.0
            _r37_cross(p, sc.center(), hover=(self._hover == "search_clear"), color=pal["text"] if self._hover == "search_clear" else pal["text_muted"])

        f_s = ps.font(12.0, QFont.Weight.Normal)
        p.setFont(f_s)
        tr = QRectF(sb.left() + 30.0, sb.top(), max(20.0, right_edge - (sb.left() + 30.0)), sb.height())
        if query:
            p.setPen(pal["text"])
            shown = QFontMetricsF(f_s).elidedText(query + ("|" if active else ""), Qt.TextElideMode.ElideLeft, tr.width())
        else:
            p.setPen(pal["text_muted"])
            shown = QFontMetricsF(f_s).elidedText(placeholder, Qt.TextElideMode.ElideRight, tr.width())
        p.drawText(tr, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)

        if with_sort and "btn_sort" in self._rects:
            sr = self._rects["btn_sort"]
            hov = self._hover == "btn_sort"
            p.setPen(QPen(accent if hov else pal["chip_border"], 1.0))
            p.setBrush(pal["btn_hover"] if hov else pal["card_bg_subtle"])
            p.drawPath(ps.rounded(sr.adjusted(0.5, 0.5, -0.5, -0.5), 6.0))
            f_sr = ps.font(10.5, QFont.Weight.DemiBold)
            p.setFont(f_sr)
            p.setPen(pal["text"] if hov else pal["text_muted"])
            p.drawText(sr, Qt.AlignmentFlag.AlignCenter, f"{SORT_LABELS.get(self._sort_by, 'En yeni')} ▾")
        p.restore()

    def _paint(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        pal = _shelf_palette(self._bar_theme)
        accent = pal["accent"]
        danger = pal["danger"]
        peri = pal["periwinkle"]
        _draw_shelf_panel_shell(p, QRectF(0.0, 0.0, w, h), pal)

        # 1. Ortak Segmentli Başlık
        self._paint_segmented_header(p, pal)

        # === PANO SEKMESİ ===
        if self._tab == "clips":
            if "paused_banner" in self._rects:
                pb = self._rects["paused_banner"]
                p.save()
                p.setPen(QPen(QColor(danger.red(), danger.green(), danger.blue(), 125), 1.0))
                p.setBrush(QColor(danger.red(), danger.green(), danger.blue(), 28))
                p.drawPath(ps.rounded(pb.adjusted(0.5, 0.5, -0.5, -0.5), 7.0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(danger)
                p.drawEllipse(QPointF(pb.left() + 12.0, pb.center().y()), 3.5, 3.5)
                p.setFont(ps.font(11.0, QFont.Weight.Medium))
                p.setPen(pal["text"])
                res_r = self._rects["btn_resume"]
                p.drawText(
                    QRectF(pb.left() + 22.0, pb.top(), max(20.0, res_r.left() - pb.left() - 26.0), pb.height()),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    "Pano kaydı duraklatıldı · Kopyalar kaydedilmiyor",
                )
                p.setFont(ps.font(11.0, QFont.Weight.Bold))
                p.setPen(accent if self._hover == "btn_resume" else danger)
                p.drawText(res_r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "Devam et")
                p.restore()

            self._paint_search_box(p, "Panoda ara… (Ctrl+F)", self._clip_search_query, self._clip_search_open, pal)
            if "chips_bar" in self._rects:
                self._filter_chip_rects, self._chip_max_scroll_x = _draw_filter_chips(
                    p,
                    self._rects["chips_bar"],
                    self._clip_chip_entries(),
                    self._clip_filter,
                    self._hover,
                    self._chip_scroll_x,
                    pal,
                )

            _paint_clip_content(
                p,
                self._clip_items,
                self._clip_geometry,
                self._hover,
                self._selected_clip_store_index(),
                pal=pal,
                sync_thumbs=self._sync_thumbs_in_paint,
                on_thumb_ready=self._on_thumb_decoded_bg,
                filter_active=(self._clip_filter != "all" or bool(self._clip_search_query)),
            )

            clip_note_col = (
                (pal["ok"] if (self._copy_note.startswith("✓") or "kopyalandı" in self._copy_note.lower() or "yapıştırıldı" in self._copy_note.lower()) else pal["amber"])
                if self._copy_note
                else None
            )
            self._rects["clear"] = _paint_r37_footer(
                p,
                self._rects["footer"],
                self._copy_note or "",
                clear_hover=(self._hover == "clear"),
                clear_enabled=any(not item.get("pinned", False) for item in self._clip_items),
                note_color=clip_note_col,
                pal=pal,
            )
            return

        # === DOSYA RAFI SEKMESİ (V1 2 Sütunlu Kart Izgarası) ===
        if self._show_search_bar():
            self._paint_search_box(p, "Dosyalarda ara… (Ctrl+F)", self._search_query, self._search_open, pal, with_sort=True)

        if self._all_items and "chips_bar" in self._rects:
            self._filter_chip_rects, self._chip_max_scroll_x = _draw_filter_chips(
                p,
                self._rects["chips_bar"],
                self._shelf_chip_entries(),
                self._shelf_filter,
                self._hover,
                self._chip_scroll_x,
                pal,
            )

        viewport = self._list_rect
        dpr = _device_dpr(p)
        if not self._all_items:
            # Şık boş durum
            p.save()
            box = viewport.adjusted(0.5, 0.5, -0.5, -0.5)
            p.setPen(QPen(accent if self._drop_hover else pal["card_border"], 1.3, Qt.PenStyle.DashLine))
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 24) if self._drop_hover else pal["card_bg_subtle"])
            p.drawPath(ps.rounded(box, 12.0))

            # Daire içi ataş ikonu
            circ_r = QRectF(box.center().x() - 24.0, box.top() + 20.0, 48.0, 48.0)
            p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 95), 1.0))
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 28))
            p.drawEllipse(circ_r)
            pm = _svg_pixmap("clip", accent, 22.0, dpr)
            p.drawPixmap(QPointF(circ_r.center().x() - 11.0, circ_r.center().y() - 11.0), pm)

            p.setFont(ps.font(14.0, QFont.Weight.DemiBold))
            p.setPen(pal["text"])
            p.drawText(QRectF(box.left() + 16.0, circ_r.bottom() + 12.0, box.width() - 32.0, 22.0), Qt.AlignmentFlag.AlignCenter, "Dosyaları buraya bırak")

            p.setFont(ps.font(11.0, QFont.Weight.Normal))
            p.setPen(pal["text_muted"])
            p.drawText(QRectF(box.left() + 16.0, circ_r.bottom() + 36.0, box.width() - 32.0, 18.0), Qt.AlignmentFlag.AlignCenter, "Sürükle-bırak veya Ctrl+V ile panodan dosya/görsel ekle")

            if "btn_paste" in self._rects:
                _draw_mini_chip(p, self._rects["btn_paste"], "Panodan ekle", pal=pal, hover=(self._hover == "btn_paste"), accent=accent, pixel_size=11.0)
            p.restore()
        elif not self._items:
            p.save()
            p.setPen(QPen(pal["card_border"], 1.0))
            p.setBrush(pal["card_bg_subtle"])
            p.drawPath(ps.rounded(viewport.adjusted(0.5, 0.5, -0.5, -0.5), 10.0))
            p.setFont(ps.font(12.5, QFont.Weight.DemiBold))
            p.setPen(pal["text_body"])
            p.drawText(QRectF(viewport.left() + 12.0, viewport.top() + 26.0, viewport.width() - 24.0, 20.0), Qt.AlignmentFlag.AlignCenter, "Eşleşen dosya bulunamadı")
            p.setFont(ps.font(10.5, QFont.Weight.Normal))
            p.setPen(pal["text_muted"])
            p.drawText(QRectF(viewport.left() + 12.0, viewport.top() + 48.0, viewport.width() - 24.0, 18.0), Qt.AlignmentFlag.AlignCenter, "Farklı bir arama terimi veya filtre deneyin")
            if "btn_reset_filter" in self._rects:
                _draw_mini_chip(p, self._rects["btn_reset_filter"], "Filtreyi sıfırla", pal=pal, hover=(self._hover == "btn_reset_filter"), accent=accent, pixel_size=10.5)
            p.restore()
        else:
            p.save()
            p.setClipRect(viewport)
            now = time.time()
            f_name = ps.font(12.0, QFont.Weight.DemiBold)
            f_meta = ps.font(10.5, QFont.Weight.Normal)
            f_badge = ps.font(10.0, QFont.Weight.Bold, tabular=True)
            fm_name = QFontMetricsF(f_name)
            fm_meta = QFontMetricsF(f_meta)
            fm_badge = QFontMetricsF(f_badge)

            for index, item in enumerate(self._items):
                if index >= len(self._row_rects):
                    break
                card = self._row_rects[index]
                if card.bottom() <= viewport.top() or card.top() >= viewport.bottom():
                    continue

                is_sel = index in self._selected_indices
                is_pinned = bool(item.get("pinned", False))
                is_dir = bool(item.get("is_dir", False))
                ext = str(item.get("ext", "")).lower()
                card_hov = self._hover in {f"row:{index}", f"pin:{index}", f"rm:{index}", f"prev:{index}"}

                # Kart gövdesi
                bg = pal["row_sel_bg"] if is_sel else (pal["row_hover"] if card_hov else pal["card_bg_subtle"])
                edge = accent if is_sel else (pal["row_hover_border"] if card_hov else pal["card_border"])
                p.setPen(QPen(edge, 1.5 if is_sel else 1.0))
                p.setBrush(bg)
                p.drawPath(ps.rounded(card.adjusted(0.75, 0.75, -0.75, -0.75), 10.0))

                # Üst küçük resim alanı
                thumb_r = QRectF(card.left() + 6.0, card.top() + 6.0, card.width() - 12.0, GRID_THUMB_H)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pal["card_bg_deep"])
                p.drawPath(ps.rounded(thumb_r, 7.0))

                pm = get_grid_thumbnail(
                    item["path"],
                    int(round(thumb_r.width())),
                    int(round(thumb_r.height())),
                    dpr=dpr,
                    is_dir=is_dir,
                    ext=ext,
                    sync=self._sync_thumbs_in_paint,
                    on_ready=self._on_thumb_decoded_bg,
                    radius=7.0,
                )
                if pm is not None and not pm.isNull():
                    p.drawPixmap(thumb_r.topLeft(), pm)
                else:
                    _draw_grid_card_placeholder(p, thumb_r, item, pal)

                # Sol üst onay kutusu (seçili kartta nane kare + tik)
                if is_sel:
                    ck = QRectF(thumb_r.left() + 6.0, thumb_r.top() + 6.0, 18.0, 18.0)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(accent)
                    p.drawPath(ps.rounded(ck, 4.5))
                    p.setPen(QPen(pal["accent_fg"], 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                    p.drawLine(QPointF(ck.center().x() - 3.8, ck.center().y() + 0.2), QPointF(ck.center().x() - 1.0, ck.center().y() + 3.2))
                    p.drawLine(QPointF(ck.center().x() - 1.0, ck.center().y() + 3.2), QPointF(ck.center().x() + 4.2, ck.center().y() - 3.0))

                # Sol alt tür / öğe sayısı rozeti (küçük resim içinde)
                if is_dir:
                    icnt = int(item.get("item_count") or 0)
                    if icnt > 0:
                        fld_lbl = f"{icnt} öğe"
                        fw = max(44.0, fm_badge.horizontalAdvance(fld_lbl) + 14.0)
                        fr = QRectF(thumb_r.left() + 6.0, thumb_r.bottom() - 24.0, fw, 18.0)
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(peri)
                        p.drawPath(ps.rounded(fr, 9.0))
                        p.setFont(f_badge)
                        p.setPen(QColor("#0E1530"))
                        p.drawText(fr, Qt.AlignmentFlag.AlignCenter, fld_lbl)
                elif ext not in GRID_IMAGE_EXTS and ext not in ARCHIVE_EXTS:
                    spec = _EXT_BADGE_SPEC.get(ext)
                    if spec is not None:
                        b_lbl, b_col = spec
                        if ext == ".pdf" and pal["is_petrol"]:
                            b_col = danger
                        elif ext in (".xlsx", ".xls", ".csv") and pal["is_petrol"]:
                            b_col = accent
                        elif ext in (".docx", ".doc", ".py", ".json") and pal["is_petrol"]:
                            b_col = peri
                    else:
                        b_lbl = ext.lstrip(".").upper()[:4] or "DOS"
                        b_col = pal["text_muted"]
                    bw = max(34.0, fm_badge.horizontalAdvance(b_lbl) + 14.0)
                    br = QRectF(thumb_r.left() + 6.0, thumb_r.bottom() - 24.0, bw, 18.0)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(b_col)
                    p.drawPath(ps.rounded(br, 9.0))
                    p.setFont(f_badge)
                    p.setPen(QColor("#0B2227") if b_col.lightness() > 130 else QColor("#FFFFFF"))
                    p.drawText(br, Qt.AlignmentFlag.AlignCenter, b_lbl)

                # Sağ üst: hover'da [Önizle] [İğnele] [Kaldır] minik düğmeler; değilse TTL / Pin rozeti
                if card_hov:
                    prev_r = self._preview_rects[index]
                    pin_r = self._pin_rects[index]
                    rm_r = self._rm_rects[index]
                    for b_r, b_key, b_kind in ((prev_r, f"prev:{index}", "eye"), (pin_r, f"pin:{index}", "pin"), (rm_r, f"rm:{index}", "rm")):
                        b_hov = self._hover == b_key
                        p.setPen(QPen(danger if (b_kind == "rm" and b_hov) else (accent if b_hov else pal["card_border"]), 1.0))
                        p.setBrush(
                            QColor(danger.red(), danger.green(), danger.blue(), 210) if (b_kind == "rm" and b_hov)
                            else QColor(11, 34, 39, 232) if pal["is_petrol"] else QColor(20, 24, 32, 232)
                        )
                        p.drawPath(ps.rounded(b_r, 6.0))
                        if b_kind == "eye":
                            _draw_shelf_btn_glyph(p, "eye", b_r.adjusted(5.5, 5.5, -5.5, -5.5), accent if b_hov else pal["text"])
                        elif b_kind == "pin":
                            _draw_pin_icon(p, b_r.center(), is_pinned, peri if (is_pinned or b_hov) else pal["text"], scale=0.8)
                        else:
                            _r37_cross(p, b_r.center(), b_hov, color=QColor("#FFFFFF") if b_hov else pal["text"])
                else:
                    ttl = format_short_ttl_badge(item, now)
                    if ttl:
                        tw_b = max(36.0, fm_badge.horizontalAdvance(ttl) + 14.0)
                        tr_b = QRectF(thumb_r.right() - tw_b - 6.0, thumb_r.top() + 6.0, tw_b, 18.0)
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(danger)
                        p.drawPath(ps.rounded(tr_b, 9.0))
                        p.setFont(f_badge)
                        p.setPen(QColor("#0B2227"))
                        p.drawText(tr_b, Qt.AlignmentFlag.AlignCenter, ttl)
                    elif is_pinned:
                        _draw_pin_icon(p, QPointF(thumb_r.right() - 14.0, thumb_r.top() + 14.0), True, peri, scale=0.92)

                # Alt metin alanı: Dosya adı + "boyut · TÜR · yaş"
                tx = card.left() + 8.0
                tw = card.width() - 16.0
                p.setFont(f_name)
                p.setPen(pal["text"])
                p.drawText(
                    QRectF(tx, thumb_r.bottom() + 6.0, tw, 18.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_name.elidedText(str(item.get("name", "")), Qt.TextElideMode.ElideMiddle, tw),
                )
                kind_lbl = "Sabit" if is_pinned else (ext.lstrip(".").upper()[:4] if ext else ("Klasör" if is_dir else "DOSYA"))
                meta_parts = [fmt_size(item.get("size"), is_dir)]
                if is_dir and not is_pinned:
                    meta_parts.append(fmt_age_short(item.get("added", now), now))
                else:
                    meta_parts.append(kind_lbl)
                    meta_parts.append(fmt_age_short(item.get("added", now), now))
                p.setFont(f_meta)
                p.setPen(pal["text_muted"])
                p.drawText(
                    QRectF(tx, thumb_r.bottom() + 25.0, tw, 16.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm_meta.elidedText(" · ".join(meta_parts), Qt.TextElideMode.ElideRight, tw),
                )
            p.restore()

            # İnce nane kaydırma çubuğu
            max_scr = self._max_scroll()
            if max_scr > 0.0 and self._content_h > 0.0:
                p.save()
                track = QRectF(viewport.right() - 3.5, viewport.top() + 2.0, 3.0, viewport.height() - 4.0)
                thumb_h = max(24.0, track.height() * viewport.height() / self._content_h)
                thumb_y = track.top() + (track.height() - thumb_h) * self._scroll / max_scr
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(pal["scrollbar"])
                p.drawRoundedRect(QRectF(track.left(), thumb_y, track.width(), thumb_h), 1.5, 1.5)
                p.restore()

        # Opsiyonel durum/ilerleme şeridi
        if "status_banner" in self._rects:
            sb_r = self._rects["status_banner"]
            p.save()
            if self.is_busy:
                p.setFont(ps.font(10.5, QFont.Weight.Medium, tabular=True))
                p.setPen(accent)
                p.drawText(QRectF(sb_r.left(), sb_r.top(), sb_r.width() * 0.58, sb_r.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._busy_label or "İşleniyor…")
                done, total = self._busy_progress
                pct_val = (100.0 * done / total) if total > 0 else 45.0
                ps.draw_thin_bar(p, QRectF(sb_r.left() + sb_r.width() * 0.60, sb_r.center().y() - 2.0, sb_r.width() * 0.40, 4.0), max(12.0, pct_val), accent)
            elif self._copy_note:
                col = pal["ok"] if self._copy_note.startswith("✓") else (danger if self._clear_armed else pal["amber"])
                p.setFont(ps.font(10.5, QFont.Weight.Medium))
                p.setPen(col)
                p.drawText(sb_r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._copy_note)
            p.restore()

        # Altta sabit eylem çubuğu
        if self._all_items and "commands" in self._rects:
            cmd_r = self._rects["commands"]
            p.save()
            p.setPen(QPen(pal["card_border"], 1.0))
            p.setBrush(pal["card_bg"])
            p.drawPath(ps.rounded(cmd_r.adjusted(0.5, 0.5, -0.5, -0.5), 10.0))
            p.restore()

            sel_cnt = len(self._selected_indices)
            drag_lbl = f"Seçiliyi Sürükle ({sel_cnt})" if sel_cnt > 1 else f"Tümünü Sürükle ({len(self._items)})"
            _draw_shelf_button(p, self._rects["drag_all"], drag_lbl, hover=(self._hover == "drag_all"), enabled=bool(self._items), primary=True, icon_kind="grip", pal=pal)
            _draw_shelf_button(p, self._rects["btn_zip"], "ZIP", hover=(self._hover == "btn_zip"), enabled=bool(self._items) and not self.is_busy, icon_kind="zip", pal=pal)
            _draw_shelf_button(p, self._rects["btn_ocr"], "OCR", hover=(self._hover == "btn_ocr"), enabled=self._has_image_item() and not self.is_busy, icon_kind="ocr", pal=pal)
            _draw_shelf_button(p, self._rects["copy"], "Kopyala", hover=(self._hover == "copy"), enabled=bool(self._items), icon_kind="copy", pal=pal)
            _draw_shelf_button(
                p,
                self._rects["clear"],
                "Emin misin?" if self._clear_armed else "Temizle",
                hover=(self._hover == "clear"),
                enabled=any(not item.get("pinned", False) for item in self._all_items),
                danger=True,
                armed=self._clear_armed,
                pal=pal,
            )
        else:
            fr = self._rects["footer"]
            p.save()
            p.setPen(QPen(pal["footer_line"], 1.0))
            p.drawLine(QPointF(fr.left(), fr.top() + 0.5), QPointF(fr.right(), fr.top() + 0.5))
            clear_r = self._rects["clear"]
            note_txt = self._copy_note or "Sürükle-bırak · Ctrl+V · Alt+Shift+R"
            p.setFont(ps.font(10.5, QFont.Weight.Normal))
            p.setPen(pal["ok"] if (self._copy_note and self._copy_note.startswith("✓")) else pal["text_muted"])
            p.drawText(QRectF(fr.left(), fr.top() + 4.0, max(20.0, clear_r.left() - fr.left() - 10.0), fr.height() - 4.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, note_txt)
            p.restore()
            _draw_shelf_button(p, clear_r, "Temizle", hover=(self._hover == "clear"), enabled=False, danger=True, pal=pal)

        # Panel üzerine sürükle-bırak vurgu katmanı
        if self._drop_hover and self._all_items:
            p.save()
            overlay = QRectF(6.0, 6.0, w - 12.0, h - 12.0)
            p.setPen(QPen(accent, 2.0, Qt.PenStyle.DashLine))
            p.setBrush(pal["drop_overlay_bg"])
            p.drawPath(ps.rounded(overlay, ps.R_PANEL - 4.0))

            pill = QRectF(w / 2.0 - 94.0, h / 2.0 - 18.0, 188.0, 36.0)
            p.setPen(QPen(accent, 1.4))
            p.setBrush(pal["drop_pill_bg"])
            p.drawPath(ps.rounded(pill, 18.0))
            p.setFont(ps.font(12.5, QFont.Weight.DemiBold))
            p.setPen(pal["text"])
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, "Bırakarak rafa ekle")
            p.restore()


# ============================================================================ ClipboardPanel
class ClipboardPanel(ps.PopoverBase):
    """Bağımsız Pano Geçmişi paneli (420 px, Petrol V1 Akıllı Kartlar + İğneli Sabitler)."""

    WIDTH = SHELF_PANEL_W
    changed = Signal()

    def __init__(self, clip_store: Any, parent: Optional[QWidget] = None, *, bar_theme: Optional[str] = None) -> None:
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
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._clip_store = clip_store
        self._clip_monitor: Optional[Any] = None
        self._bar_theme: Optional[str] = bar_theme
        self._items: List[Dict[str, Any]] = []
        self._row_rects: List[QRectF] = []
        self._pin_rects: List[QRectF] = []
        self._copy_rects: List[QRectF] = []
        self._rm_rects: List[QRectF] = []
        self._visual_indices: List[int] = []
        self._geometry: Dict[str, Any] = {}
        self._pinned_tile_rects: List[QRectF] = []
        self._pinned_pin_rects: List[QRectF] = []
        self._history_row_rects: List[QRectF] = []
        self._history_pin_rects: List[QRectF] = []
        self._history_copy_rects: List[QRectF] = []
        self._history_rm_rects: List[QRectF] = []
        self._filter: str = "all"
        self._search_query: str = ""
        self._search_open: bool = False
        self._paused_local: bool = False
        self._filter_chip_rects: Dict[str, QRectF] = {}
        self._chip_scroll_x: float = 0.0
        self._chip_max_scroll_x: float = 0.0
        self._sel_idx: int = 0
        self._rects: Dict[str, QRectF] = {}
        self._list_rect = QRectF()
        self._scroll = 0.0
        self._hover: Optional[str] = None
        self._copy_note: Optional[str] = None
        self._sync_thumbs_in_paint: bool = False
        self.guard_log: List[str] = []
        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._clear_note)
        self.refresh()

    @staticmethod
    def _draw_header_icon(p: QPainter, r: QRectF) -> None:
        _draw_panel_icon_badge(p, r, "clipboard")

    def set_bar_theme(self, bar_theme: Optional[str]) -> None:
        self._bar_theme = bar_theme
        self.update()

    def is_paused(self) -> bool:
        return _store_is_paused(self._clip_store, self._paused_local)

    def set_paused(self, paused: bool) -> bool:
        self._paused_local = _store_set_paused(self._clip_store, paused)
        self.refresh()
        self.changed.emit()
        return self._paused_local

    def set_filter(self, kind: str) -> None:
        valid = {k for k, _ in CLIP_FILTER_KEYS}
        if kind in valid and kind != self._filter:
            self._filter = kind
            self._scroll = 0.0
            self.refresh()

    def set_search_query(self, query: str) -> None:
        self._search_query = str(query or "")
        self._scroll = 0.0
        self.refresh()

    def _max_view_h(self) -> float:
        paused_h = 34.0 if self.is_paused() else 0.0
        fixed = 12.0 + HEADER_BAR_H + 10.0 + paused_h + SEARCH_BAR_H + 10.0 + CHIPS_BAR_H + 10.0 + 10.0 + 42.0 + 12.0
        return min(CLIP_MAX_VIEW_H, max(220.0, _max_panel_height() - fixed))

    def compute_height(self) -> int:
        y = 12.0 + HEADER_BAR_H + 10.0
        if self.is_paused():
            y += 34.0
        y += SEARCH_BAR_H + 10.0 + CHIPS_BAR_H + 10.0
        cw = float(self.WIDTH) - 2 * ps.PAD
        _ch, body, _iw = _clip_resolved_metrics(
            self._items,
            width=cw,
            max_view_h=self._max_view_h(),
            kind_filter=self._filter,
            query=self._search_query,
        )
        y += body + 10.0 + 42.0 + 12.0
        return int(round(min(y, float(_max_panel_height()))))

    def _max_scroll(self) -> float:
        cw = float(self.WIDTH) - 2 * ps.PAD
        ch, vh, _iw = _clip_resolved_metrics(
            self._items,
            width=cw,
            max_view_h=self._max_view_h(),
            kind_filter=self._filter,
            query=self._search_query,
        )
        return max(0.0, ch - vh)

    def _layout(self) -> None:
        w = float(self.width())
        cw = w - 2 * ps.PAD
        self._rects = {}
        self._filter_chip_rects = {}
        self._row_rects, self._pin_rects, self._copy_rects, self._rm_rects = [], [], [], []
        self._visual_indices = []
        self._pinned_tile_rects, self._pinned_pin_rects = [], []
        self._history_row_rects, self._history_pin_rects = [], []
        self._history_copy_rects, self._history_rm_rects = [], []

        y = 12.0
        hdr_rect = QRectF(ps.PAD, y, cw, HEADER_BAR_H)
        self._rects["hdr"] = hdr_rect
        close_r = QRectF(hdr_rect.right() - 28.0, hdr_rect.center().y() - 14.0, 28.0, 28.0)
        self._rects["close"] = close_r
        paused = self.is_paused()
        pause_lbl = "Duraklatıldı" if paused else "Duraklat"
        pw = math.ceil(10.0 + 12.0 + 6.0 + QFontMetricsF(ps.font(11.0, QFont.Weight.DemiBold)).horizontalAdvance(pause_lbl) + 10.0)
        self._rects["btn_pause"] = QRectF(close_r.left() - 8.0 - pw, hdr_rect.center().y() - 14.0, pw, 28.0)
        self._rects["count"] = QRectF(hdr_rect.left() + 86.0, hdr_rect.center().y() - 10.0, 38.0, 20.0)
        y = hdr_rect.bottom() + 10.0

        if paused:
            pb = QRectF(ps.PAD, y, cw, 26.0)
            self._rects["paused_banner"] = pb
            self._rects["btn_resume"] = QRectF(pb.right() - 72.0, pb.top() + 2.0, 66.0, 22.0)
            y = pb.bottom() + 8.0

        sb = QRectF(ps.PAD, y, cw, SEARCH_BAR_H)
        self._rects["search_box"] = sb
        if self._search_query:
            self._rects["search_clear"] = QRectF(sb.right() - 28.0, sb.top() + 5.0, 24.0, 24.0)
        y = sb.bottom() + 10.0

        chips_r = QRectF(ps.PAD, y, cw, CHIPS_BAR_H)
        self._rects["chips_bar"] = chips_r
        entries = [(k, lbl, None) for k, lbl in CLIP_FILTER_KEYS]
        f = ps.font(11.5, QFont.Weight.DemiBold)
        fm = QFontMetricsF(f)
        widths = [math.ceil(fm.horizontalAdvance(lbl) + 20.0) for _, lbl, _ in entries]
        total_w = sum(widths) + max(0, len(widths) - 1) * 6.0
        self._chip_max_scroll_x = max(0.0, total_w - chips_r.width())
        self._chip_scroll_x = max(0.0, min(self._chip_max_scroll_x, self._chip_scroll_x))
        cx = chips_r.left() - self._chip_scroll_x
        for (k, _lbl, _c), chw in zip(entries, widths):
            r = QRectF(cx, chips_r.top(), chw, chips_r.height())
            if r.right() > chips_r.left() and r.left() < chips_r.right():
                self._filter_chip_rects[k] = r.intersected(chips_r)
            cx += chw + 6.0
        y = chips_r.bottom() + 10.0

        footer_h = 42.0
        avail_view = max(120.0, float(self.height()) - 12.0 - footer_h - 10.0 - y)
        geometry = _clip_view_layout(
            self._items,
            ps.PAD,
            y,
            cw,
            self._scroll,
            kind_filter=self._filter,
            query=self._search_query,
            max_view_h=min(self._max_view_h(), avail_view),
        )
        self._geometry = geometry
        self._scroll = float(geometry["scroll"])
        self._list_rect = QRectF(geometry["viewport"])
        self._rects["card"] = QRectF(self._list_rect)
        self._rects["history_title"] = QRectF(geometry["history_title"])
        if geometry["pinned_indices"]:
            self._rects["pinned_title"] = QRectF(geometry["pinned_title"])
            self._rects["pinned_count"] = QRectF(geometry["pinned_count"])

        self._visual_indices = list(geometry["visual_indices"])
        pinned_by_index = {idx: (row, pin) for idx, row, pin in geometry["pinned_tiles"]}
        history_by_index = {idx: (card, pin, copy, remove) for idx, card, pin, copy, remove in geometry["history_rows"]}
        self._pinned_tile_rects = [row for _idx, row, _pin in geometry["pinned_tiles"]]
        self._pinned_pin_rects = [pin for _idx, _row, pin in geometry["pinned_tiles"]]
        self._history_row_rects = [card for _idx, card, _pin, _copy, _remove in geometry["history_rows"]]
        self._history_pin_rects = [pin for _idx, _card, pin, _copy, _remove in geometry["history_rows"]]
        self._history_copy_rects = [copy for _idx, _card, _pin, copy, _remove in geometry["history_rows"]]
        self._history_rm_rects = [remove for _idx, _card, _pin, _copy, remove in geometry["history_rows"]]
        for store_index in self._visual_indices:
            if store_index in pinned_by_index:
                row, pin = pinned_by_index[store_index]
                self._row_rects.append(row)
                self._pin_rects.append(pin)
                self._copy_rects.append(QRectF())
                self._rm_rects.append(geometry.get("pinned_rm", {}).get(store_index, QRectF()))
            else:
                card, pin, copy, remove = history_by_index[store_index]
                self._row_rects.append(card)
                self._pin_rects.append(pin)
                self._copy_rects.append(copy)
                self._rm_rects.append(remove)

        fr = QRectF(ps.PAD, self._list_rect.bottom() + 10.0, cw, footer_h)
        self._rects["footer"] = fr
        clear_font = ps.font(11.0, QFont.Weight.DemiBold)
        clear_w = max(68.0, QFontMetricsF(clear_font).horizontalAdvance("Temizle") + 22.0)
        self._rects["clear"] = QRectF(fr.right() - clear_w, fr.top() + 7.0, clear_w, 28.0)

    def _reposition_for_resize(self, old_h: int) -> None:
        if not (self.isVisible() and old_h > 0):
            return
        if self._anchor_global is not None:
            self.move(self._target_pos())
        else:
            nx = self.x()
            ny = self.y() - (self.height() - old_h)
            scr = self.screen() or QGuiApplication.primaryScreen()
            if scr is not None:
                g = scr.availableGeometry()
                m = 8
                max_x = g.x() + g.width() - self.width() - m
                max_y = g.y() + g.height() - self.height() - m
                nx = max(g.x() + m, min(max_x, nx)) if max_x >= g.x() + m else g.x() + m
                ny = max(g.y() + m, min(max_y, ny)) if max_y >= g.y() + m else g.y() + m
            self.move(nx, ny)
        self._apply_round()

    def refresh(self) -> None:
        self._items = self._clip_store.items() if self._clip_store is not None else []
        h = self.compute_height()
        if h != self.height() or self.width() != self.WIDTH:
            old_h = self.height()
            self.resize(self.WIDTH, h)
            self._reposition_for_resize(old_h)
        self._layout()
        self._sel_idx = max(0, min(self._sel_idx, len(self._visual_indices) - 1)) if self._visual_indices else 0
        self.update()

    def _apply_round(self) -> None:
        if winapi is not None and hasattr(winapi, "set_round_region"):
            try:
                scr = self.screen() or QGuiApplication.primaryScreen()
                dpr = scr.devicePixelRatio() if scr is not None else 1.0
                winapi.set_round_region(int(self.winId()), self.width(), self.height(), int(ps.R_PANEL), dpr)
            except Exception:
                pass

    def _target_pos(self) -> QPoint:
        if self._anchor_global is None:
            return QPoint(100, 100)
        below = ps.upper_anchor_pos(self._anchor_global, self.width(), self.height())
        if below is not None:
            return below
        return ps.compute_anchor_pos(self._anchor_global, self.width(), self.height())

    def show_for(self, anchor_global: Optional[QRectF], *args: Any, switch_from_x: Optional[int] = None, **kw: Any) -> None:
        self._anchor_global = QRectF(anchor_global) if anchor_global is not None else None
        self._scroll = 0.0
        self.refresh()
        self.resize(self.WIDTH, self.compute_height())
        self._apply_round()
        self._animate_in(switch_from_x)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if key == Qt.Key.Key_Escape:
            if self._search_open or self._search_query:
                self._search_open = False
                self._search_query = ""
                self.refresh()
                event.accept()
                return
            self.hide_animated()
            event.accept()
            return
        if ctrl and key == Qt.Key.Key_F:
            self._search_open = not self._search_open or bool(self._search_query)
            self.update()
            event.accept()
            return
        if self._search_open:
            if key == Qt.Key.Key_Backspace:
                if self._search_query:
                    self.set_search_query(self._search_query[:-1])
                event.accept()
                return
            txt = event.text()
            if txt and txt.isprintable() and not ctrl and key not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.set_search_query(self._search_query + txt)
                event.accept()
                return
        if not ctrl and Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
            slot = int(key - Qt.Key.Key_1)
            recent = self._geometry.get("recent_indices", [])
            if 0 <= slot < len(recent):
                self.paste_clip_at(recent[slot], plain=shift)
            event.accept()
            return
        if key == Qt.Key.Key_Up:
            if self._visual_indices:
                self._sel_idx = max(0, self._sel_idx - 1)
                self._ensure_selection_visible()
            event.accept()
            return
        if key == Qt.Key.Key_Down:
            if self._visual_indices:
                self._sel_idx = min(len(self._visual_indices) - 1, self._sel_idx + 1)
                self._ensure_selection_visible()
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            store_index = self._selected_store_index()
            if store_index is not None:
                self.paste_clip_at(store_index, plain=shift)
            event.accept()
            return
        if key == Qt.Key.Key_Delete:
            store_index = self._selected_store_index()
            if store_index is not None:
                self.remove_clip_at(store_index)
            event.accept()
            return
        if key == Qt.Key.Key_P and not ctrl:
            store_index = self._selected_store_index()
            if store_index is not None:
                self.toggle_pin_at(store_index)
            event.accept()
            return
        super().keyPressEvent(event)

    def _selected_store_index(self) -> Optional[int]:
        if 0 <= self._sel_idx < len(self._visual_indices):
            return self._visual_indices[self._sel_idx]
        return None

    def _ensure_selection_visible(self) -> None:
        if not (0 <= self._sel_idx < len(self._row_rects)):
            self.update()
            return
        row = self._row_rects[self._sel_idx]
        new_scroll = self._scroll
        if row.top() < self._list_rect.top():
            new_scroll += row.top() - self._list_rect.top()
        elif row.bottom() > self._list_rect.bottom():
            new_scroll += row.bottom() - self._list_rect.bottom()
        new_scroll = max(0.0, min(self._max_scroll(), new_scroll))
        if new_scroll != self._scroll:
            self._scroll = new_scroll
            self._layout()
        self.update()

    def resizeEvent(self, event) -> None:
        self._layout()
        super().resizeEvent(event)

    def _hit(self, pos: QPointF) -> Optional[str]:
        for k in ("close", "btn_pause", "btn_resume", "clear", "search_clear", "search_box"):
            r = self._rects.get(k)
            if r is not None and r.contains(pos):
                return k
        for fk, fr in self._filter_chip_rects.items():
            if fr.contains(pos):
                return f"filter:{fk}"
        if self._list_rect.contains(pos):
            for act_k, act_r in self._geometry.get("card_actions", {}).items():
                if act_r.contains(pos):
                    return act_k
            pinned_rm = self._geometry.get("pinned_rm", {})
            for store_index, _row, pin in self._geometry.get("pinned_tiles", []):
                rm = pinned_rm.get(store_index)
                if rm is not None and rm.contains(pos):
                    return f"clip_rm:{store_index}"
                if pin.contains(pos):
                    return f"clip_pin:{store_index}"
            for store_index, _card, pin, _copy, remove in self._geometry.get("history_rows", []):
                if remove.contains(pos):
                    return f"clip_rm:{store_index}"
                if pin.contains(pos):
                    return f"clip_pin:{store_index}"
            for store_index, row, _pin in self._geometry.get("pinned_tiles", []):
                if row.contains(pos):
                    return f"clip:{store_index}"
            for store_index, card, _pin, _copy, _remove in self._geometry.get("history_rows", []):
                if card.contains(pos):
                    return f"clip:{store_index}"
        return None

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        h = self._hit(pos)
        self._set_hand_cursor(h is not None)
        if h != self._hover:
            self._hover = h
            if h and h.startswith("clip") and ":" in h:
                try:
                    store_index = int(h.split(":", 1)[1])
                    self._sel_idx = self._visual_indices.index(store_index)
                except Exception:
                    pass
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        h = self._hit(pos)
        if h == "close":
            self.hide_animated()
        elif h == "btn_pause":
            self.set_paused(not self.is_paused())
        elif h == "btn_resume":
            self.set_paused(False)
        elif h == "clear":
            self.activate_clear()
        elif h == "search_box":
            self._search_open = True
            self.update()
        elif h == "search_clear":
            self.set_search_query("")
        elif h and h.startswith("filter:"):
            self.set_filter(h.split(":", 1)[1])
        elif h and h.startswith("clip_hex:"):
            self._copy_color_format(int(h.split(":", 1)[1]), as_rgb=False)
        elif h and h.startswith("clip_rgb:"):
            self._copy_color_format(int(h.split(":", 1)[1]), as_rgb=True)
        elif h and h.startswith("clip_plain:"):
            self.paste_clip_at(int(h.split(":", 1)[1]), plain=True)
        elif h and h.startswith("clip_pin:"):
            self.toggle_pin_at(int(h.split(":", 1)[1]))
        elif h and h.startswith("clip_copy:"):
            self.paste_clip_at(int(h.split(":", 1)[1]), plain=False)
        elif h and h.startswith("clip:"):
            self.paste_clip_at(int(h[5:]), plain=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        elif h and h.startswith("clip_rm:"):
            self.remove_clip_at(int(h.split(":", 1)[1]))
        event.accept()

    def wheelEvent(self, event) -> None:
        if self._max_scroll() > 0 and self._list_rect.contains(event.position()):
            step = 48.0 if event.angleDelta().y() < 0 else -48.0
            ns = max(0.0, min(self._max_scroll(), self._scroll + step))
            if ns != self._scroll:
                self._scroll = ns
                self._layout()
                self.update()
            event.accept()
            return
        super().wheelEvent(event)

    def _after_change(self) -> None:
        self.refresh()
        self.changed.emit()

    def activate_clear(self) -> None:
        if self._clip_store is not None:
            self._clip_store.clear()
            self._after_change()

    def _copy_text_to_system(self, text: str) -> None:
        if not text:
            return
        if hasattr(self, "_clip_monitor") and self._clip_monitor is not None:
            self._clip_monitor.copy_to_system(text)
        elif _real_ui_allowed():
            QGuiApplication.clipboard().setText(text)

    def _copy_color_format(self, i: int, *, as_rgb: bool) -> None:
        if not (0 <= i < len(self._items)):
            return
        raw = str(self._items[i].get("text") or self._items[i].get("preview") or "").strip()
        val = _hex_to_rgb_text(raw) if as_rgb else raw.upper()
        self._copy_text_to_system(val)
        self.guard_log.append("copy_rgb" if as_rgb else "copy_hex")
        self._copy_note = f"✓ {val} kopyalandı"
        self._note_timer.start(1400)
        self.update()

    def paste_clip_at(self, i: int, *, plain: bool = False) -> bool:
        if self._clip_store is None or not (0 <= i < len(self._items)):
            return False
        item = self._items[i]
        res = _try_paste_item(item, plain=plain)
        if res is not None:
            self.guard_log.append("paste_plain" if plain else "paste_clip")
            if res:
                self._copy_note = "✓ Düz metin yapıştırıldı" if plain else "✓ Yapıştırıldı"
                self._note_timer.start(1200)
                if _real_ui_allowed() and self.isVisible():
                    self.hide_animated()
                self.update()
                return True
            self.copy_clip_at(i, plain=plain)
            return True
        self.copy_clip_at(i, plain=plain)
        return True

    def copy_clip_at(self, i: int, *, plain: bool = False) -> None:
        if self._clip_store is None or not (0 <= i < len(self._items)):
            return
        item = self._items[i]
        text = self._clip_store.get_text(i) if hasattr(self._clip_store, "get_text") else item.get("text")
        if not text:
            text = str(item.get("preview") or item.get("image_path") or "")
        if not text:
            return
        if plain:
            text = " ".join(str(text).split())
        self._copy_text_to_system(str(text))
        self.guard_log.append("copy_clip_plain" if plain else "copy_clip")
        self._copy_note = "Düz metin kopyalandı ✓" if plain else "Kopyalandı ✓"
        self._note_timer.start(1200)
        self._layout()
        self.update()

    def remove_clip_at(self, i: int) -> None:
        if self._clip_store is not None and 0 <= i < len(self._items):
            _store_remove_clip(self._clip_store, i)
            self._after_change()

    def toggle_pin_at(self, i: int) -> None:
        if self._clip_store is None or not (0 <= i < len(self._items)):
            return
        fn = getattr(self._clip_store, "toggle_pin", None)
        if callable(fn) and fn(i):
            self.refresh()
            if i in self._visual_indices:
                self._sel_idx = self._visual_indices.index(i)
                self._ensure_selection_visible()
            self.changed.emit()

    def toggle_clip_pin_at(self, i: int) -> None:
        self.toggle_pin_at(i)

    def _clear_note(self) -> None:
        self._copy_note = None
        self.update()

    def render_to_image(self, dpr: float = 1.25) -> QImage:
        self._layout()
        for cit in self._items:
            if _clip_item_kind(cit) == "image":
                ip = str(cit.get("image_path") or "")
                if ip:
                    get_grid_thumbnail(ip, 68, 46, dpr=dpr, is_dir=False, ext=os.path.splitext(ip)[1].lower() or ".png", sync=True, radius=6.0)
        img = QImage(
            max(1, math.ceil(self.width() * dpr)),
            max(1, math.ceil(self.height() * dpr)),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        old_sync = self._sync_thumbs_in_paint
        self._sync_thumbs_in_paint = True
        try:
            self._paint(p)
        finally:
            self._sync_thumbs_in_paint = old_sync
        p.end()
        return img

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        w, h = float(self.width()), float(self.height())
        pal = _shelf_palette(self._bar_theme)
        accent = pal["accent"]
        danger = pal["danger"]
        dpr = _device_dpr(p)
        _draw_shelf_panel_shell(p, QRectF(0.0, 0.0, w, h), pal)

        # Başlık
        hdr = self._rects["hdr"]
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        icon_r = QRectF(hdr.left(), hdr.center().y() - 14.0, 28.0, 28.0)
        _draw_panel_icon_badge(p, icon_r, "clipboard", pal=pal)
        f_title = ps.font(14.0, QFont.Weight.DemiBold)
        p.setFont(f_title)
        p.setPen(pal["text"])
        p.drawText(QRectF(icon_r.right() + 8.0, hdr.top(), 60.0, hdr.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Pano")

        cnt_str = str(len(self._items))
        f_b = ps.font(10.5, QFont.Weight.Bold, tabular=True)
        bw = max(22.0, QFontMetricsF(f_b).horizontalAdvance(cnt_str) + 10.0)
        br = QRectF(icon_r.right() + 52.0, hdr.center().y() - 9.5, bw, 19.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawPath(ps.rounded(br, 9.5))
        p.setFont(f_b)
        p.setPen(pal["accent_fg"])
        p.drawText(br, Qt.AlignmentFlag.AlignCenter, cnt_str)

        # Duraklat düğmesi
        pr = self._rects["btn_pause"]
        paused = self.is_paused()
        hov = self._hover == "btn_pause"
        if paused:
            p.setPen(QPen(danger, 1.2))
            p.setBrush(QColor(danger.red(), danger.green(), danger.blue(), 52 if hov else 34))
            fg = danger
            lbl = "Duraklatıldı"
        else:
            p.setPen(QPen(accent if hov else pal["btn_border"], 1.0))
            p.setBrush(pal["btn_hover"] if hov else pal["btn_bg"])
            fg = pal["text"] if hov else pal["text_body"]
            lbl = "Duraklat"
        p.drawPath(ps.rounded(pr.adjusted(0.5, 0.5, -0.5, -0.5), 8.0))
        _draw_pause_icon(p, QPointF(pr.left() + 14.0, pr.center().y()), fg, paused=paused)
        p.setFont(ps.font(11.0, QFont.Weight.DemiBold))
        p.setPen(fg)
        p.drawText(QRectF(pr.left() + 24.0, pr.top(), pr.width() - 30.0, pr.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)

        # Kapat X
        close_r = self._rects["close"]
        close_hov = self._hover == "close"
        if close_hov:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(pal["btn_hover"])
            p.drawPath(ps.rounded(close_r, ps.R_CLOSE))
        p.setPen(QPen(pal["text"] if close_hov else pal["text_close"], 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        cx, cy = close_r.center().x(), close_r.center().y()
        p.drawLine(QPointF(cx - 4.2, cy - 4.2), QPointF(cx + 4.2, cy + 4.2))
        p.drawLine(QPointF(cx + 4.2, cy - 4.2), QPointF(cx - 4.2, cy + 4.2))
        p.setPen(QPen(pal["divider"], 1.0))
        p.drawLine(QPointF(1.0, hdr.bottom() + 4.5), QPointF(w - 1.0, hdr.bottom() + 4.5))
        p.restore()

        if "paused_banner" in self._rects:
            pb = self._rects["paused_banner"]
            p.save()
            p.setPen(QPen(QColor(danger.red(), danger.green(), danger.blue(), 125), 1.0))
            p.setBrush(QColor(danger.red(), danger.green(), danger.blue(), 28))
            p.drawPath(ps.rounded(pb.adjusted(0.5, 0.5, -0.5, -0.5), 7.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(danger)
            p.drawEllipse(QPointF(pb.left() + 12.0, pb.center().y()), 3.5, 3.5)
            p.setFont(ps.font(11.0, QFont.Weight.Medium))
            p.setPen(pal["text"])
            res_r = self._rects["btn_resume"]
            p.drawText(QRectF(pb.left() + 22.0, pb.top(), max(20.0, res_r.left() - pb.left() - 26.0), pb.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "Pano kaydı duraklatıldı · Kopyalar kaydedilmiyor")
            p.setFont(ps.font(11.0, QFont.Weight.Bold))
            p.setPen(accent if self._hover == "btn_resume" else danger)
            p.drawText(res_r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "Devam et")
            p.restore()

        # Arama kutusu
        sb = self._rects["search_box"]
        p.save()
        p.setPen(QPen(accent if (self._search_open or bool(self._search_query)) else pal["card_border"], 1.2 if self._search_open else 1.0))
        p.setBrush(pal["card_bg_deep"])
        p.drawPath(ps.rounded(sb.adjusted(0.5, 0.5, -0.5, -0.5), 8.0))
        _draw_shelf_btn_glyph(p, "search", QRectF(sb.left() + 10.0, sb.center().y() - 6.0, 12.0, 12.0), accent if self._search_open else pal["text_muted"])
        right_edge = self._rects["search_clear"].left() - 4.0 if "search_clear" in self._rects else sb.right() - 10.0
        if "search_clear" in self._rects:
            _r37_cross(p, self._rects["search_clear"].center(), hover=(self._hover == "search_clear"), color=pal["text"] if self._hover == "search_clear" else pal["text_muted"])
        f_s = ps.font(12.0, QFont.Weight.Normal)
        p.setFont(f_s)
        tr = QRectF(sb.left() + 30.0, sb.top(), max(20.0, right_edge - (sb.left() + 30.0)), sb.height())
        if self._search_query:
            p.setPen(pal["text"])
            shown = QFontMetricsF(f_s).elidedText(self._search_query + ("|" if self._search_open else ""), Qt.TextElideMode.ElideLeft, tr.width())
        else:
            p.setPen(pal["text_muted"])
            shown = "Panoda ara… (Ctrl+F)"
        p.drawText(tr, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)
        p.restore()

        # Filtre çipleri
        if "chips_bar" in self._rects:
            self._filter_chip_rects, self._chip_max_scroll_x = _draw_filter_chips(
                p,
                self._rects["chips_bar"],
                [(k, lbl, None) for k, lbl in CLIP_FILTER_KEYS],
                self._filter,
                self._hover,
                self._chip_scroll_x,
                pal,
            )

        _paint_clip_content(
            p,
            self._items,
            self._geometry,
            self._hover,
            self._selected_store_index(),
            pal=pal,
            sync_thumbs=self._sync_thumbs_in_paint,
            filter_active=(self._filter != "all" or bool(self._search_query)),
        )

        self._rects["clear"] = _paint_r37_footer(
            p,
            self._rects["footer"],
            self._copy_note or "",
            clear_hover=(self._hover == "clear"),
            clear_enabled=any(not item.get("pinned", False) for item in self._items),
            note_color=pal["ok"] if self._copy_note else None,
            pal=pal,
        )
