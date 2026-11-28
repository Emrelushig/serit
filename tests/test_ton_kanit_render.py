"""tests/test_ton_kanit_render.py — 4 seramik tonu + seramik_gece 2x üst şerit & 60px alt bar görsel kanıt üreticisi.

Yalnızca izinli pytest komutuyla koşulur; gerçek settings.json'a dokunmaz, gerçek AppBar kaydetmez.
Üretilen kanıtlar (.ton-kanit/):
  - ton_seramik.png, ust_serit_seramik_2x.png
  - ton_seramik_kum.png, ust_serit_seramik_kum_2x.png
  - ton_seramik_kil.png, ust_serit_seramik_kil_2x.png
  - ton_seramik_gece.png, ust_serit_seramik_gece_2x.png
  - ust_serit_gece_2x.png, alt_bar_gece_2x.png (patronun seçtiği seramik_gece özel kanıtları)
"""

from __future__ import annotations

import tempfile
import datetime as dt
import importlib.util
import os
from pathlib import Path
import sys

if sys.platform == "win32" and Path(r"C:\Windows\Fonts").is_dir():
    os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SERIT_TEST", "1")

import pytest
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import notification_center  # noqa: E402
import sources  # noqa: E402
import theme  # noqa: E402
import top_strip  # noqa: E402
import top_strip_tokens as tst  # noqa: E402

TON_KANIT_DIR = Path(tempfile.gettempdir()) / "serit-test-evidence" / ".ton-kanit"
ALL_TONES = ("seramik", "seramik_kum", "seramik_kil", "seramik_gece")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _load_serit():
    spec = importlib.util.spec_from_file_location("serit_v5_ton_kanit", str(APP_DIR / "serit_v5.pyw"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fixed_now() -> dt.datetime:
    return dt.datetime(2026, 11, 26, 20, 45, 0)


def _sample_store() -> sources.Store:
    st = sources.Store()
    st.update(
        "claude",
        {"session": 82.0, "week": 44.0, "session_reset": "2 sa 15 dk", "week_reset": "Cmt 09:00"},
    )
    st.update(
        "gpt",
        {"brand": "chatgpt", "session": 18.0, "week": 64.0, "session_reset": "4 sa 10 dk", "week_reset": "Paz 12:00"},
    )
    st.update(
        "ag",
        {
            "active_account": "personala",
            "groups": [
                {
                    "account": "personala",
                    "name": "Claude",
                    "label": "personala · Claude",
                    "limits": {
                        "five_hour": {"status": "known", "remaining_percent": 28.0, "reset_display": "1 sa 40 dk"},
                        "weekly": {"status": "known", "remaining_percent": 52.0, "reset_display": "Cum 19:00"},
                    },
                },
                {
                    "account": "personala",
                    "name": "Gemini",
                    "label": "personala · Gemini",
                    "limits": {
                        "five_hour": {"status": "known", "remaining_percent": 65.0, "reset_display": "3 sa"},
                        "weekly": {"status": "known", "remaining_percent": 75.0, "reset_display": "Cum 19:00"},
                    },
                },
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
                    "used_percent": 49.0,
                    "remaining_percent": 51.0,
                    "reset_display": "3g",
                }
            },
        },
    )
    st.update("wifi", {"available": True, "on": True, "connected": True, "ssid": "EvAgi_5G", "signal": 88, "airplane_mode": False})
    st.update("media", {"vol": {"level": 72.0, "muted": False, "device": "Hoparlör"}, "np": None})
    st.update("bright", [{"id": "mon0", "name": "Ana Ekran", "level": 75, "ok": True}])
    st.update("bat", {"present": True, "percent": 100, "charging": True, "plugged": True})
    return st


def _sample_notifs() -> notification_center.NotificationStore:
    ns = notification_center.NotificationStore()
    ns.ingest_alert({"id": "n1", "title": "Derleme", "body": "Testler tamamlandı"})
    return ns


def _make_app_icon(bg_hex: str, label: str, fg_hex: str = "#FFFFFF", rounded: bool = True) -> QPixmap:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    rect = QRectF(4.0, 4.0, 56.0, 56.0)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(bg_hex))
    if rounded:
        p.drawRoundedRect(rect, 14.0, 14.0)
    else:
        p.drawEllipse(rect)
    p.setFont(theme.make_font(26.0, QFont.Weight.Bold))
    p.setPen(QColor(fg_hex))
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
    p.end()
    return pm


def _make_album_art() -> bytes:
    img = QImage(64, 64, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QLinearGradient(0.0, 0.0, 64.0, 64.0)
    grad.setColorAt(0.0, QColor("#365B56"))
    grad.setColorAt(0.5, QColor("#2B4865"))
    grad.setColorAt(1.0, QColor("#E07A22"))
    p.fillRect(QRectF(0.0, 0.0, 64.0, 64.0), grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 210))
    p.drawEllipse(QPointF(32.0, 32.0), 14.0, 14.0)
    p.setBrush(QColor("#264A40"))
    p.drawEllipse(QPointF(32.0, 32.0), 5.0, 5.0)
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def _sample_apps() -> list[dict]:
    return [
        {"key": "explorer", "exe": "explorer.exe", "path": "explorer.exe", "name": "Dosya Gezgini", "pinned": True, "running": False, "active": False, "count": 0, "hwnds": []},
        {"key": "whatsapp", "exe": "whatsapp.exe", "path": "whatsapp.exe", "name": "WhatsApp", "pinned": True, "running": True, "active": False, "count": 1, "hwnds": [101]},
        {"key": "chrome", "exe": "chrome.exe", "path": "chrome.exe", "name": "Chrome", "pinned": True, "running": True, "active": False, "count": 2, "hwnds": [102, 103]},
        {"key": "herdr", "exe": "herdr.exe", "path": "herdr.exe", "name": "Herdr", "pinned": True, "running": True, "active": True, "count": 1, "hwnds": [104]},
        {"key": "wt", "exe": "wt.exe", "path": "wt.exe", "name": "Terminal", "pinned": True, "running": True, "active": False, "count": 1, "hwnds": [105]},
        {"key": "code", "exe": "code.exe", "path": "code.exe", "name": "VS Code", "pinned": True, "running": False, "active": False, "count": 0, "hwnds": []},
    ]


def _seed_icons(dock) -> None:
    specs = {
        "explorer.exe": ("#F5B82E", "F", "#FFFFFF", True),
        "whatsapp.exe": ("#25D366", "W", "#FFFFFF", False),
        "chrome.exe": ("#4285F4", "C", "#FFFFFF", False),
        "herdr.exe": ("#A45A2A", "H", "#FFF8EE", True),
        "wt.exe": ("#2D333B", ">_", "#FFFFFF", True),
        "code.exe": ("#1F8AD6", "VS", "#FFFFFF", True),
    }
    for exe, (bg, lbl, fg, rnd) in specs.items():
        dock._icon_cache[exe] = _make_app_icon(bg, lbl, fg, rnd)


def _render_bottom_bar_image(serit_mod, tone: str, width: int, dpr: float = 1.0) -> tuple[QImage, object]:
    apps = _sample_apps()
    cfg = {
        "style": "band",
        "bar_theme": tone,
        "bar_size": "normal",
        "top_strip_enabled": True,
        "top_strip_reserve_space": True,
        "shelf_enabled": False,
        "net_speed_enabled": False,
        "presence_enabled": False,
        "pinned": apps,
        "cards": {"claude": True, "gpt": True, "ag": True, "oc": True, "sys": True, "mail": True},
    }
    dock = serit_mod.SeritDock(cfg, preview_mode=True)
    dock.tiles = list(apps)
    _seed_icons(dock)
    dock._now_playing_info = {
        "title": "Biri Bizi Gözetliyor (İsa...",
        "artist": "Tssiqalko",
        "app": "Spotify",
        "playing": True,
        "art_bytes": _make_album_art(),
        "position_s": 82,
        "duration_s": 214,
    }
    dock_h = int(dock._dock_height())
    assert dock_h == 60
    dock.resize(width, dock_h)
    dock.compute_layout_and_resize(initial=True)

    img = QImage(int(round(width * dpr)), int(round(dock_h * dpr)), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(0)
    p = QPainter(img)
    try:
        dock._paint_content(p)
    finally:
        p.end()
    return img, dock


def _render_desktop_scene(tone: str, top_img: QImage, bot_img: QImage) -> QImage:
    """1920x1080 gerçekçi masaüstü penceresi + üst şerit + 60px alt bar bileşimi."""
    w, h = 1920, 1080
    canvas = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(canvas)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        # Masaüstü duvar kağıdı
        bg = QLinearGradient(0.0, 0.0, float(w), float(h))
        bg.setColorAt(0.0, QColor("#222A38"))
        bg.setColorAt(0.55, QColor("#2C3546"))
        bg.setColorAt(1.0, QColor("#363D4D"))
        p.fillRect(QRectF(0, 0, w, h), bg)

        # Örnek koyu çalışma alanı penceresi
        win_r = QRectF(42, 52, w - 84, h - 134)
        p.setPen(QPen(QColor("#2F3640"), 1.0))
        p.setBrush(QColor("#14171C"))
        p.drawRoundedRect(win_r, 14.0, 14.0)

        toks = tst.tokens_for_bar_theme(tone)
        p.setFont(theme.make_font(15.0, QFont.Weight.DemiBold))
        p.setPen(QColor("#E6EAF2"))
        p.drawText(QRectF(win_r.left() + 28, win_r.top() + 22, 600, 28), Qt.AlignmentFlag.AlignLeft, f"Şerit Ton Önizlemesi — {tone}")

        p.setFont(theme.make_font(13.0, QFont.Weight.Normal))
        p.setPen(QColor("#A3AEBF"))
        info_lines = [
            f"üst şerit: {toks.bg_surface} ({toks.height_px} px) · alt bar: {theme.color('BG_BAR_FALLBACK', tone).name().upper()} (60 px)",
            "AI kota halkaları: isim yok, merkezde net HiDPI logo + bölünmüş çift halka (üst yay = 5 saatlik, alt yay = haftalık)",
            "Claude: 5s %82 · hf %44   |   Codex: 5s %18 · hf %64   |   Antigravity: 5s %72 · hf %48   |   Grok: 5s — · hf %49",
        ]
        for idx, line in enumerate(info_lines):
            p.drawText(QRectF(win_r.left() + 28, win_r.top() + 72 + idx * 28, 1200, 24), Qt.AlignmentFlag.AlignLeft, line)

        # Üst şerit + Alt bar
        p.drawImage(QPointF(0.0, 0.0), top_img)
        p.drawImage(QPointF(0.0, float(h - 60)), bot_img)
    finally:
        p.end()
    return canvas


def test_generate_ton_kanit_pngs_and_verify_60px_bottom_bar(qapp) -> None:
    """Tüm 4 ton için tam ekran + 2x üst şerit ve seramik_gece 2x alt bar kanıtlarını üretir."""
    TON_KANIT_DIR.mkdir(parents=True, exist_ok=True)
    serit_mod = _load_serit()
    st = _sample_store()
    ns = _sample_notifs()

    for tone in ALL_TONES:
        strip = top_strip.TopStrip(st, ns, bar_theme=tone, preview_mode=True, now_fn=_fixed_now)
        strip.resize(1920, strip.tokens.height_px)
        assert strip.tokens.height_px == 32

        top_1x = strip.render_to_image(dpr=1.0, width=1920)
        top_2x = strip.render_to_image(dpr=2.0, width=1920)
        bot_1x, dock = _render_bottom_bar_image(serit_mod, tone, width=1920, dpr=1.0)

        # 60px alt bar dikey ortalama ve boyut doğrulaması
        r_start = dock._card_rects["serit_start"]
        r_media = dock._card_rects["media"]
        assert r_start.height() == pytest.approx(42.0)
        assert r_start.center().y() == pytest.approx(30.0)
        assert r_media.center().y() == pytest.approx(30.0)
        for tr in dock._tile_rects:
            assert tr.center().y() == pytest.approx(30.0)

        full_img = _render_desktop_scene(tone, top_1x, bot_1x)
        p_full = TON_KANIT_DIR / f"ton_{tone}.png"
        p_top2x = TON_KANIT_DIR / f"ust_serit_{tone}_2x.png"
        assert full_img.save(str(p_full))
        assert top_2x.save(str(p_top2x))
        assert p_full.stat().st_size > 10_000
        assert p_top2x.stat().st_size > 2_000

        if tone == "seramik_gece":
            # Patronun seçtiği ton: ek özel kısayol adlarıyla 2x yakın çekimler
            p_gece_top = TON_KANIT_DIR / "ust_serit_gece_2x.png"
            assert top_2x.save(str(p_gece_top))

            bot_2x, dock_2x = _render_bottom_bar_image(serit_mod, tone, width=1920, dpr=2.0)
            p_gece_bot = TON_KANIT_DIR / "alt_bar_gece_2x.png"
            assert bot_2x.save(str(p_gece_bot))
            assert p_gece_bot.stat().st_size > 2_000
            dock_2x.close()

        dock.close()
        strip.cleanup()
