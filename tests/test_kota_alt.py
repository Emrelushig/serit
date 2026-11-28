"""tests/test_kota_alt.py — Alt bar 4 AI kota halkası yerleşimi, dar ekran compact/rings geçişi,
üst şerit sol boşluk, hover tooltip / tıklama (yukarı açılan paneller) / sağ tık testleri ve
.kota-alt-kanit/ 2x görsel kanıt üretimi.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import os
from pathlib import Path
import sys
import time
import types
from unittest.mock import patch

if sys.platform == "win32" and Path(r"C:\Windows\Fonts").is_dir():
    os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SERIT_TEST", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QGuiApplication, QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

import notification_center
import panel_style as ps
import sources
import theme
import top_strip
import top_strip_tokens as tst
import test_ton_kanit_render as fixtures

KANIT_DIR = PROJECT_ROOT / ".kota-alt-kanit"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _load_serit():
    spec = importlib.util.spec_from_file_location("serit_v5_kota_alt_test", str(PROJECT_ROOT / "serit_v5.pyw"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fixed_now() -> dt.datetime:
    return dt.datetime(2026, 11, 27, 20, 13, 0)


def _sample_apps(count: int = 6) -> list[dict]:
    base = [
        {"key": "herdr", "exe": "herdr.exe", "path": "herdr.exe", "name": "Herdr", "pinned": True, "running": True, "active": False, "count": 1, "hwnds": [101]},
        {"key": "explorer", "exe": "explorer.exe", "path": "explorer.exe", "name": "Dosya Gezgini", "pinned": True, "running": False, "active": False, "count": 0, "hwnds": []},
        {"key": "whatsapp", "exe": "whatsapp.exe", "path": "whatsapp.exe", "name": "WhatsApp", "pinned": True, "running": True, "active": False, "count": 1, "hwnds": [102]},
        {"key": "chrome", "exe": "chrome.exe", "path": "chrome.exe", "name": "Chrome", "pinned": True, "running": True, "active": False, "count": 2, "hwnds": [103, 104]},
        {"key": "code", "exe": "code.exe", "path": "code.exe", "name": "VS Code", "pinned": True, "running": True, "active": True, "count": 1, "hwnds": [105]},
        {"key": "wt", "exe": "wt.exe", "path": "wt.exe", "name": "Terminal", "pinned": True, "running": True, "active": False, "count": 1, "hwnds": [106]},
        {"key": "spotify", "exe": "spotify.exe", "path": "spotify.exe", "name": "Spotify", "pinned": True, "running": False, "active": False, "count": 0, "hwnds": []},
        {"key": "slack", "exe": "slack.exe", "path": "slack.exe", "name": "Slack", "pinned": True, "running": False, "active": False, "count": 0, "hwnds": []},
    ]
    return [dict(a) for a in base[:count]]


def _populate_quota_store(st: sources.Store) -> sources.Store:
    # canli_ust.png benzeri gerçekçi değerler (KALAN %: Claude 5s %70 / hf %78, Codex 5s %62 / hf %58, AG 5s %87 / hf %48, Grok 5s — / hf %32)
    st.update(
        "claude",
        {
            "session": 30.0,
            "week": 22.0,
            "session_reset": "23:00",
            "week_reset": "Paz 12:00",
            "source": "Anthropic · OAuth",
            "observed_at": time.time(),
        },
    )
    st.update(
        "gpt",
        {
            "brand": "chatgpt",
            "session": 38.0,
            "week": 42.0,
            "session_reset": "3 sa 41 dk",
            "week_reset": "4g 10sa",
            "source": "Codex · yerel kota kaydı",
        },
    )
    st.update(
        "ag",
        {
            "active_account": "personala",
            "groups": [
                {
                    "account": "Personala",
                    "name": "Gemini Models",
                    "label": "Personala · Gemini",
                    "used": 13.0,
                    "limits": {
                        "five_hour": {"remaining_percent": 87.0, "status": "known", "disabled": False, "reset_display": "2 sa"},
                        "weekly": {"remaining_percent": 48.0, "status": "known", "disabled": False, "reset_display": "5g"},
                    },
                }
            ],
        },
    )
    st.update(
        "oc",
        {
            "available": True,
            "brand": "grok",
            "quota_supported": True,
            "quota_windows": {
                "weekly": {
                    "label": "Haftalık kalan",
                    "used_percent": 68.0,
                    "remaining_percent": 32.0,
                    "reset_display": "6g 11sa",
                }
            },
        },
    )
    st.update("wifi", {"available": True, "on": True, "connected": True, "ssid": "EvAgi_5G", "signal": 90, "airplane_mode": False})
    st.update("media", {"vol": {"level": 72.0, "muted": False, "device": "Hoparlör"}, "np": None})
    st.update("bright", [{"id": "mon0", "name": "Ana Ekran", "level": 80, "ok": True}])
    st.update("bat", {"present": True, "percent": 100, "charging": False, "plugged": False})
    return st


def _build_dock(mod, *, bar_theme: str = "petrol", width: int = 1920, app_count: int = 6, shelf_on: bool = True, clip_on: bool = True):
    apps = _sample_apps(app_count)
    cfg = {
        "style": "band",
        "bar_theme": bar_theme,
        "bar_size": "normal",
        "top_strip_enabled": True,
        "top_strip_reserve_space": True,
        "shelf_enabled": shelf_on,
        "clipboard_enabled": clip_on,
        "presence_enabled": False,
        "net_speed_enabled": False,
        "pinned": apps,
        "ag_active_account": "personala",
        "cards": {"claude": True, "gpt": True, "ag": True, "oc": True, "sys": True, "mail": True},
    }
    dock = mod.SeritDock(cfg, preview_mode=True)
    if shelf_on:
        dock.shelf_store = types.SimpleNamespace(count=lambda: 0, fast_count=lambda: 0)
    if clip_on:
        dock.clipboard_store = types.SimpleNamespace(count=lambda: 30, fast_count=lambda: 30)
    dock.tiles = list(apps)
    fixtures._seed_icons(dock)
    for exe, name in (
        ("explorer.exe", "explorer-glyph.png"),
        ("chrome.exe", "chrome-glyph.png"),
        ("herdr.exe", "hermes-app-glyph.png"),
    ):
        asset_path = PROJECT_ROOT / "assets" / name
        if asset_path.is_file():
            dock._icon_cache[exe] = QPixmap(str(asset_path))
    dock._icon_cache["spotify.exe"] = fixtures._make_app_icon("#1DB954", "S", "#FFFFFF", False)
    dock._icon_cache["slack.exe"] = fixtures._make_app_icon("#4A154B", "#", "#FFFFFF", True)
    _populate_quota_store(dock.store)
    dock._now_playing_info = {
        "title": "The Mentalist · 6. Sezon 19. Bölüm",
        "artist": "",
        "app": "Chrome",
        "playing": True,
        "position_s": 118.0,
        "duration_s": 246.0,
        "art_bytes": fixtures._make_album_art(),
    }
    dock_h = int(dock._dock_height())
    dock.resize(width, dock_h)
    dock.compute_layout_and_resize(initial=True)
    return dock


def _render_dock(dock, dpr: float = 2.0) -> QImage:
    w = int(dock.width())
    h = int(dock._dock_height())
    img = QImage(int(round(w * dpr)), int(round(h * dpr)), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(0)
    p = QPainter(img)
    try:
        dock._paint_content(p)
    finally:
        p.end()
    return img


def _color_near(c1: QColor, c2: QColor, tol: int = 24) -> bool:
    return (
        abs(c1.red() - c2.red()) <= tol
        and abs(c1.green() - c2.green()) <= tol
        and abs(c1.blue() - c2.blue()) <= tol
    )


def _rect_has_color(img: QImage, rect: QRectF, target: QColor, *, dpr: float = 2.0, tol: int = 24) -> bool:
    x0 = max(0, int(rect.left() * dpr))
    x1 = min(img.width() - 1, int(rect.right() * dpr))
    y0 = max(0, int(rect.top() * dpr))
    y1 = min(img.height() - 1, int(rect.bottom() * dpr))
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            if _color_near(img.pixelColor(x, y), target, tol=tol):
                return True
    return False


# ==============================================================================
# 1. ALT BAR YERLEŞİMİ: BAŞLAT'IN SAĞINDA, SIRA, DİKEY ORTA, ÇAKIŞMAMA
# ==============================================================================

@pytest.mark.parametrize("bar_theme,expected_ring_min,expected_ring_max", [
    ("petrol", 34.0, 36.0),
    ("seramik", 34.0, 36.0),
])
def test_bottom_bar_quota_placement_order_and_no_overlap(qapp, bar_theme: str, expected_ring_min: float, expected_ring_max: float) -> None:
    mod = _load_serit()
    dock = _build_dock(mod, bar_theme=bar_theme, width=1920, app_count=6, shelf_on=True, clip_on=True)
    img = _render_dock(dock, dpr=2.0)

    q_toks = dock._bottom_quota_tokens()
    assert expected_ring_min <= q_toks.ring_size <= expected_ring_max
    assert dock._quota_mode == "compact"
    assert dock._start_btn_rect is not None

    order = ("claude", "gpt", "ag", "oc")
    for k in order:
        assert k in dock._card_rects, f"{k} alt barda eksik"
        assert k in dock._quota_slot_rects

    # 1. Başlat düğmesinin hemen sağında ve doğru soldan-sağa sırada
    prev_right = dock._start_btn_rect.right()
    dock_cy = dock._dock_height() / 2.0
    for k in order:
        r = dock._card_rects[k]
        assert r.left() > prev_right, f"{k} önceki öğeyle çakışıyor: {r.left()} <= {prev_right}"
        assert abs(r.center().y() - dock_cy) <= 1.0, f"{k} dikey ortalı değil"
        assert r.top() >= 0.0 and r.bottom() <= dock._dock_height()
        prev_right = r.right()

    # 2. Uygulama ikonları, araç cebi ve medya kartıyla çakışmama
    quota_right = max(dock._card_rects[k].right() for k in order)
    assert dock._tile_rects, "Uygulama karoları yok"
    first_app_left = min(tr.left() for tr in dock._tile_rects)
    assert quota_right < first_app_left - 8.0, f"Kota halkaları uygulamalarla çakıştı: {quota_right} vs {first_app_left}"

    for tool_k in ("shelf", "clipboard"):
        if tool_k in dock._card_rects:
            assert quota_right < dock._card_rects[tool_k].left(), f"Kota halkaları {tool_k} ile çakıştı"

    assert "media" in dock._card_rects
    last_app_right = max(tr.right() for tr in dock._tile_rects)
    assert last_app_right < dock._card_rects["media"].left()

    # 3. Piksel doğrulaması: halka vurguları (5s + haftalık) alt barda gerçekten çizilmiş
    for k in order:
        r = dock._card_rects[k]
        assert _rect_has_color(img, r, q_toks.quota_weekly_accent(k), dpr=2.0, tol=28), f"{k} haftalık halka rengi çizilmedi"
        if k != "oc":  # Grok'ta 5s yok
            assert _rect_has_color(img, r, q_toks.quota_accent(k), dpr=2.0, tol=28), f"{k} 5s halka rengi çizilmedi"

    dock.close()


# ==============================================================================
# 2. DAR EKRAN (≈1280 PX): COMPACT -> RINGS GEÇİŞİ VE ÇAKIŞMAMA
# ==============================================================================

@pytest.mark.parametrize("width,app_count", [(1280, 6), (1280, 8), (1024, 6)])
def test_bottom_bar_quota_narrow_width_switches_to_rings_mode_without_overlap(qapp, width: int, app_count: int) -> None:
    mod = _load_serit()
    dock = _build_dock(mod, bar_theme="petrol", width=width, app_count=app_count, shelf_on=True, clip_on=True)
    _render_dock(dock, dpr=2.0)

    # Dar ekranda yüzde metinleri gizlenir, yalnız 4 halka ('rings' modu) kalır
    assert dock._quota_mode == "rings", f"{width}px ({app_count} app) ekranında rings moduna geçmedi: {dock._quota_mode}"
    order = ("claude", "gpt", "ag", "oc")
    for k in order:
        assert k in dock._card_rects

    # Başlat düğmesinin sağında, hiçbir uygulama / araç cebi / medya ile çakışmıyor
    assert dock._start_btn_rect is not None
    prev_right = dock._start_btn_rect.right()
    for k in order:
        r = dock._card_rects[k]
        assert r.left() >= prev_right - 0.5
        prev_right = r.right()
        for app_r in dock._tile_rects:
            assert not r.intersects(app_r), f"{width}px'te {k} uygulama karosuyla çakıştı: {r} vs {app_r}"
        for other_k in ("shelf", "clipboard", "media", "serit_start"):
            if other_k in dock._card_rects:
                assert not r.intersects(dock._card_rects[other_k]), f"{width}px'te {k} ile {other_k} çakıştı"

    dock.close()


# ==============================================================================
# 3. ÜST ŞERİT: SOL TARAF TAMAMEN BOŞ, YÜKSEKLİK (40 PX) VE SAĞ SİMGELER SABİT
# ==============================================================================

def test_top_strip_left_side_empty_and_height_preserved(qapp) -> None:
    st = _populate_quota_store(sources.Store())
    ns = notification_center.NotificationStore()
    ns.ingest_alert({"id": "n1", "title": "Bilgi", "body": "Test"})

    strip = top_strip.TopStrip(st, ns, bar_theme="petrol", preview_mode=True, now_fn=_fixed_now)
    strip.resize(1920, strip.tokens.height_px)
    rects = strip.slot_rects()

    # Yükseklik değişmez (40 px)
    assert strip.tokens.height_px == 40
    assert strip.height() == 40

    # Kota slotları artık üst şeritte YOK
    for qk in ("claude", "gpt", "ag", "oc"):
        assert qk not in rects, f"{qk} üst şeritte hâlâ duruyor"
        assert strip.notify_data(qk) is False

    # Saat tam ortada, sağ sistem simgeleri yerinde
    assert "clock" in rects
    assert abs(strip.clock_pill_rect().center().x() - 960.0) <= 1.0
    for rk in ("wifi", "vol", "bright", "bat", "notifications"):
        assert rk in rects
        assert rects[rk].left() > rects["clock"].right()

    # Sol tarafta hiçbir hit-slot yok
    for x in (20.0, 100.0, 220.0, 350.0, 500.0):
        assert strip.slot_at(QPointF(x, 20.0)) is None

    # Piksel doğrulama: sol bölge [0 .. clock.left() - 4] tamamen zemin rengi (#102C32)
    img = strip.render_to_image(width=1920, dpr=2.0)
    bg_rgb = strip.tokens.color("bg_surface").rgb()
    left_end_px = int((rects["clock"].left() - 4.0) * 2)
    # Alt kenar çizgisi hariç (y=0..76)
    for y in range(2, 76, 4):
        for x in range(2, left_end_px, 6):
            assert img.pixelColor(x, y).rgb() == bg_rgb, f"Üst şerit solu boş değil: ({x},{y})={img.pixelColor(x, y).name()}"

    strip.cleanup()


# ==============================================================================
# 4. ETKİLEŞİM: HOVER TOOLTIP, TIKLAMA (YUKARI AÇILAN PANEL), SAĞ TIK, TEK KAYNAK
# ==============================================================================

def test_bottom_bar_quota_hover_tooltip_click_upward_and_right_click(qapp) -> None:
    mod = _load_serit()
    dock = _build_dock(mod, bar_theme="petrol", width=1920, app_count=6, shelf_on=False, clip_on=False)

    scr = QGuiApplication.primaryScreen()
    assert scr is not None
    sg = scr.geometry()
    avail = scr.availableGeometry()
    dock_h = int(dock._dock_height())
    # Dock'u ekranın alt kenarına yerleştir ki paneller yukarı açılış sözleşmesini kullansın
    dock.setGeometry(sg.x(), sg.y() + sg.height() - dock_h, sg.width(), dock_h)
    _render_dock(dock, dpr=1.0)

    # 1. Hover tooltip: üst şeritteki format_quota_tooltip ile birebir aynı biçim
    for qk, expected_snippet in (
        ("claude", "5 saatlik %70 · haftalık %78 kalan"),
        ("gpt", "5 saatlik %62 · haftalık %58 kalan"),
        ("ag", "5 saatlik %87 · haftalık %48 kalan"),
        ("oc", "5 saatlik — · haftalık %32 kalan"),
    ):
        center = dock._card_rects[qk].center()
        ev = QMouseEvent(
            QEvent.Type.MouseMove,
            center,
            center,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        dock.mouseMoveEvent(ev)
        tip = dock.toolTip()
        assert expected_snippet in tip, f"{qk} tooltip beklenen metni içermiyor: {tip!r}"
        assert "Dış halka" in tip, f"{qk} petrol eşmerkezli açıklama eksik: {tip!r}"

    # 2. Sol tık: her kota halkası kendi panelini YUKARI doğru ve ekran içinde açar, 2. tıkta kapatır
    with (
        patch.object(ps, "anim_ms", return_value=0),
        patch.object(ps, "reduced_motion", return_value=True),
        patch.object(dock, "submit_fetch"),
    ):
        panel_map = [
            ("claude", dock.popover),
            ("gpt", dock.popover),
            ("ag", dock.quota_panel),
            ("oc", dock.opencode_panel),
        ]
        for qk, panel in panel_map:
            assert panel is not None, f"{qk} paneli hazır değil"
            for attr in ("_closed_at", "_last_closed_at", "_last_close_ts", "_last_close_time", "_hide_ts"):
                if hasattr(panel, attr):
                    setattr(panel, attr, 0.0)
            r_local = dock._card_rects[qk]
            anchor_global = QRectF(
                dock.mapToGlobal(QPoint(int(r_local.x()), int(r_local.y()))),
                r_local.size(),
            )

            dock.handle_click(qk, None, r_local)
            qapp.processEvents()
            assert panel.isVisible(), f"{qk} paneli alt bardan tıklanınca açılmadı"
            # Yukarı doğru açılma + ekran dışına taşmama
            assert panel.y() + panel.height() <= int(anchor_global.top()) + 1, (
                f"{qk} paneli alt bardan YUKARI açılmadı: bottom={panel.y() + panel.height()}, anchor.top={anchor_global.top()}"
            )
            assert ps.open_direction(panel) == ps.DIR_ABOVE, f"{qk} yönü DIR_ABOVE değil"
            assert panel.x() >= avail.left() and panel.x() + panel.width() <= avail.right() + 2, (
                f"{qk} paneli yatay olarak ekran dışına taştı: x={panel.x()}, w={panel.width()}, avail={avail}"
            )
            assert panel.y() >= avail.top(), f"{qk} paneli üstten ekran dışına taştı: y={panel.y()}"

            # 2. tıklama kapatır
            dock.handle_click(qk, None, r_local)
            qapp.processEvents()
            assert not panel.isVisible(), f"{qk} paneli 2. tıklamada kapanmadı"

    # 3. Sağ tık: Antigravity -> AgContextMenu, Claude -> ana dock menüsü
    with patch.object(ps, "anim_ms", return_value=0), patch.object(ps, "reduced_motion", return_value=True):
        c_ag = dock._card_rects["ag"].center().toPoint()
        g_ag = dock.mapToGlobal(c_ag)
        dock.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, c_ag, g_ag))
        assert getattr(dock, "_ag_action_menu", None) is not None and dock._ag_action_menu.isVisible()
        dock._ag_action_menu.hide()

        c_cl = dock._card_rects["claude"].center().toPoint()
        g_cl = dock.mapToGlobal(c_cl)
        dock.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, c_cl, g_cl))
        assert getattr(dock, "_dock_action_menu", None) is not None and dock._dock_action_menu.isVisible()
        dock._dock_action_menu.hide()

    # 4. Tek veri kaynağı ve çift zamanlayıcı yok
    strip = dock._ensure_top_strip()
    assert strip is not None
    assert strip.store is dock.store
    # TopStrip'te kota zamanlayıcısı yok (yalnız _clock_timer var)
    for attr in ("claude_timer", "gpt_timer", "ag_timer", "oc_timer", "quota_timer"):
        assert not hasattr(strip, attr), f"TopStrip içinde çift zamanlayıcı bulundu: {attr}"
    strip.last_dirty_rects.clear()
    dock.on_data_ready("claude", {"session": 55.0, "week": 40.0})
    assert strip.last_dirty_rects == [], "Kota güncellemesi üst şeridi gereksiz yeniden boyamamalı"
    assert top_strip.extract_quota_windows("claude", dock.store).five_hour == pytest.approx(45.0)

    strip.cleanup()
    dock.close()


# ==============================================================================
# 5. GÖRSEL KANIT ÜRETİMİ (.kota-alt-kanit/ — 4 ADET 2X PNG)
# ==============================================================================

def test_render_kota_alt_visual_evidence_pngs(qapp) -> None:
    KANIT_DIR.mkdir(parents=True, exist_ok=True)
    mod = _load_serit()

    # (a) Alt bar tam genişlik 1920x56 @2x (Başlat + 4 halka + araç cebi + uygulamalar + medya)
    dock_full = _build_dock(mod, bar_theme="petrol", width=1920, app_count=6, shelf_on=True, clip_on=True)
    img_full = _render_dock(dock_full, dpr=2.0)
    p_full = KANIT_DIR / "alt_bar_tam_2x.png"
    assert img_full.save(str(p_full))
    assert p_full.stat().st_size > 2000

    # (b) Halkaların yakın çekimi (2x, Başlat + 4 kota halkası sol bloğu)
    q_right = max(dock_full._card_rects[k].right() for k in ("claude", "gpt", "ag", "oc"))
    crop_w_logical = int(min(dock_full.width(), round(q_right + 28.0)))
    crop_img = img_full.copy(0, 0, crop_w_logical * 2, int(dock_full._dock_height()) * 2)
    p_close = KANIT_DIR / "halkalar_yakin_2x.png"
    assert crop_img.save(str(p_close))
    assert p_close.stat().st_size > 1500

    # (c) Üst şerit 1920x40 @2x (solu tamamen boş, ortada saat+tarih, sağda sistem simgeleri)
    ns = notification_center.NotificationStore()
    ns.ingest_alert({"id": "n1", "title": "Şerit", "body": "Kota alt bara taşındı"})
    strip = top_strip.TopStrip(dock_full.store, ns, bar_theme="petrol", preview_mode=True, now_fn=_fixed_now)
    strip.resize(1920, strip.tokens.height_px)
    img_top = strip.render_to_image(width=1920, dpr=2.0)
    p_top = KANIT_DIR / "ust_serit_2x.png"
    assert img_top.save(str(p_top))
    assert p_top.stat().st_size > 1500

    # (d) Dar genişlikte (1280 px) alt bar @2x — rings modu, sıfır çakışma
    dock_narrow = _build_dock(mod, bar_theme="petrol", width=1280, app_count=6, shelf_on=True, clip_on=True)
    img_narrow = _render_dock(dock_narrow, dpr=2.0)
    assert dock_narrow._quota_mode == "rings"
    p_narrow = KANIT_DIR / "alt_bar_dar_1280_2x.png"
    assert img_narrow.save(str(p_narrow))
    assert p_narrow.stat().st_size > 1500

    strip.cleanup()
    dock_full.close()
    dock_narrow.close()
