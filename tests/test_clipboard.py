"""Unit tests for Şerit clipboard manager (clipboard.py)."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import clipboard as cb


def test_detect_kind() -> None:
    assert cb.detect_kind("https://exampleteam.example.com") == "url"
    assert cb.detect_kind("http://localhost:8000/dashboard") == "url"
    assert cb.detect_kind("#6EA8FE") == "hex"
    assert cb.detect_kind("#fff") == "hex"
    assert cb.detect_kind("#121417ff") == "hex"
    assert cb.detect_kind("SELECT campaign_id, viewability FROM team") == "code"
    assert cb.detect_kind("def calculate_ratio(a, b):\n    return a / b") == "code"
    assert cb.detect_kind("Merhaba dünya, nasılsın?") == "text"
    assert cb.detect_kind("") == "text"


def test_fmt_clip_age() -> None:
    now = 1000.0
    assert cb.fmt_clip_age(now - 10, now=now) == "az önce"
    assert cb.fmt_clip_age(now - 130, now=now) == "2 dk önce"
    assert cb.fmt_clip_age(now - 7200, now=now) == "2 sa önce"
    assert cb.fmt_clip_age(now - 86400, now=now) == "Dün"
    assert cb.fmt_clip_age(now - 172800, now=now) == "2 gün önce"


def test_clipboard_store_crud() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "test_clip.json"
        store = cb.ClipboardStore(p)
        assert len(store.items()) == 0

        # Discard invalid
        assert store.add_text("") is False
        assert store.add_text("   \n\t  ") is False
        assert store.add_text("A" * 60_000) is False
        assert len(store.items()) == 0

        # Add items
        assert store.add_text("İlk metin") is True
        assert len(store.items()) == 1
        assert store.items()[0]["text"] == "İlk metin"
        assert store.items()[0]["kind"] == "text"

        assert store.add_text("https://example.com") is True
        assert len(store.items()) == 2
        assert store.items()[0]["text"] == "https://example.com"
        assert store.items()[0]["kind"] == "url"

        # Deduplication: adding "İlk metin" again should bump it to index 0
        assert store.add_text("İlk metin") is True
        assert len(store.items()) == 2
        assert store.items()[0]["text"] == "İlk metin"

        # Toggle pin
        assert store.toggle_pin(0) is True
        assert store.items()[0]["pinned"] is True
        assert store.fast_count() == 2

        # Re-adding a pinned item must preserve its pinned status
        assert store.add_text("https://example.com") is True
        assert store.add_text("İlk metin") is True
        assert store.items()[0]["text"] == "İlk metin"
        assert store.items()[0]["pinned"] is True

        # Clear (pinned remains)
        assert store.clear() is True
        assert len(store.items()) == 1
        assert store.fast_count() == 1
        assert store.items()[0]["text"] == "İlk metin"

        # Remove at
        assert store.remove_at(0) is True
        assert len(store.items()) == 0
        assert store.remove_at(99) is False


def test_clipboard_store_max_limit() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "test_max.json"
        store = cb.ClipboardStore(p)
        total = cb.MAX_CLIPS + 10
        for i in range(total):
            store.add_text(f"Klip no {i}")
        items = store.items()
        assert len(items) == cb.MAX_CLIPS
        assert items[0]["text"] == f"Klip no {total - 1}"


def test_clipboard_store_max_limit_preserves_pinned_items() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "test_max_pinned.json"
        store = cb.ClipboardStore(p)
        for i in range(cb.MAX_CLIPS):
            assert store.add_text(f"Klip no {i}") is True

        # Pin two old entries, including the oldest item in the history.
        by_text = {item["text"]: idx for idx, item in enumerate(store.items())}
        assert store.toggle_pin(by_text["Klip no 0"]) is True
        assert store.toggle_pin(by_text["Klip no 5"]) is True

        extra_a = f"Klip no {cb.MAX_CLIPS}"
        extra_b = f"Klip no {cb.MAX_CLIPS + 1}"
        assert store.add_text(extra_a) is True
        assert store.add_text(extra_b) is True

        items = store.items()
        texts = [item["text"] for item in items]
        assert len(items) == cb.MAX_CLIPS
        assert texts[:2] == [extra_b, extra_a]
        assert "Klip no 0" in texts
        assert "Klip no 5" in texts
        assert "Klip no 1" not in texts
        assert "Klip no 2" not in texts
        assert all(
            item["pinned"]
            for item in items
            if item["text"] in {"Klip no 0", "Klip no 5"}
        )


def test_clipboard_monitor_guard() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "test_mon.json"
        store = cb.ClipboardStore(p)
        mon = cb.ClipboardMonitor(store)
        assert mon.copy_to_system("Deneme") is True
        # In test mode, real clipboard is not monitored/clobbered and _suppress_next stays False
        assert mon._suppress_next is False
        mon.start()
        mon.stop()


def test_clipboard_exclude_format_and_css_hex_rgba() -> None:
    import shelf

    # Verify canonical Win32 clipboard format registration is active
    assert cb._EXCLUDE_CLIPBOARD_CF > 0
    assert cb._CAN_INCLUDE_HISTORY_CF > 0

    # Verify CSS 8-digit #RRGGBBAA hex decoding does not swap channels via Qt #AARRGGBB
    c8 = shelf._parse_css_hex_color("#11223380")
    assert c8 is not None
    assert (c8.red(), c8.green(), c8.blue(), c8.alpha()) == (0x11, 0x22, 0x33, 0x80)

    c4 = shelf._parse_css_hex_color("#f0a8")
    assert c4 is not None
    assert (c4.red(), c4.green(), c4.blue(), c4.alpha()) == (0xFF, 0x00, 0xAA, 0x88)


def test_shelf_panel_clipboard_tab() -> None:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt, QEvent, QPointF
    from PySide6.QtGui import QKeyEvent
    import shelf

    app = QApplication.instance() or QApplication([])

    with tempfile.TemporaryDirectory() as td:
        sp = Path(td) / "test_shelf.json"
        cp = Path(td) / "test_clip.json"

        s = shelf.ShelfStore(sp)
        c = cb.ClipboardStore(cp)
        c.add_text("SELECT 1 FROM test")
        c.add_text("https://example.com/live")

        panel = shelf.ShelfPanel(s, clip_store=c)
        assert panel._tab == "files"
        assert not panel.render_to_image(1.0).isNull()

        # Switch to clips tab
        panel.switch_tab("clips")
        assert panel._tab == "clips"
        assert len(panel._clip_items) == 2
        assert not panel.render_to_image(1.0).isNull()

        # Keyboard tab switch
        ev_tab = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier)
        panel.keyPressEvent(ev_tab)
        assert panel._tab == "files"
        panel.keyPressEvent(ev_tab)
        assert panel._tab == "clips"

        # Keyboard Up/Down navigation
        ev_down = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
        panel.keyPressEvent(ev_down)
        assert panel._sel_idx == 1
        ev_up = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier)
        panel.keyPressEvent(ev_up)
        assert panel._sel_idx == 0

        # Copy selected clip
        panel.copy_clip_at(0)
        assert "copy_clip" in panel.guard_log
        assert panel._copy_note == "Kopyalandı ✓"

        # Remove clip
        panel.remove_clip_at(1)
        assert len(c.items()) == 1

        # Clear clips
        panel.activate_clear()
        assert len(c.items()) == 0


def test_clipboard_async_save_and_direct_save() -> None:
    import json
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "test_async_clip.json"
        store = cb.ClipboardStore(p)

        # 1. Direct _save() call compatibility
        store._items = [{"text": "Doğrudan kayıt", "kind": "text", "added": time.time(), "pinned": False}]
        store._save()
        assert p.exists()
        raw = json.loads(p.read_text(encoding="utf-8"))
        assert raw["items"][0]["text"] == "Doğrudan kayıt"

        # 2. Async save with flush()
        os.environ["SERIT_CLIPBOARD_SYNC"] = "0"
        try:
            p2 = Path(td) / "test_async_clip_2.json"
            store2 = cb.ClipboardStore(p2)
            store2.add_text("Asenkron arka plan metni")
            store2.flush(timeout=2.0)
            assert p2.exists()
            raw2 = json.loads(p2.read_text(encoding="utf-8"))
            assert raw2["items"][0]["text"] == "Asenkron arka plan metni"
        finally:
            os.environ.pop("SERIT_CLIPBOARD_SYNC", None)


def test_draw_clipboard_icon() -> None:
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtCore import QRectF
    import shelf

    img = QImage(60, 60, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    try:
        shelf.draw_clipboard_icon(p, QRectF(5, 5, 40, 40), "idle", 0)
        shelf.draw_clipboard_icon(p, QRectF(5, 5, 40, 40), "over", 5, hover=True)
        shelf.draw_clipboard_icon(p, QRectF(5, 5, 40, 40), "open", 120, pulse=0.8)
    finally:
        p.end()
    assert not img.isNull()


def test_standalone_clipboard_panel() -> None:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt, QEvent, QPointF
    from PySide6.QtGui import QKeyEvent
    import shelf

    app = QApplication.instance() or QApplication([])

    with tempfile.TemporaryDirectory() as td:
        cp = Path(td) / "test_standalone_clip.json"
        c = cb.ClipboardStore(cp)
        c.add_text("Satır 1")
        c.add_text("Satır 2")

        panel = shelf.ClipboardPanel(c)
        assert len(panel._items) == 2
        assert not panel.render_to_image(1.0).isNull()

        # Klavye seçimi
        ev_down = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
        panel.keyPressEvent(ev_down)
        assert panel._sel_idx == 1

        # Kopyalama
        panel.copy_clip_at(1)
        assert "copy_clip" in panel.guard_log
        assert panel._copy_note == "Kopyalandı ✓"

        # Silme
        panel.remove_clip_at(0)
        assert len(c.items()) == 1

        # Temizleme
        panel.activate_clear()
        assert len(c.items()) == 0


def main() -> int:
    tests = [
        test_detect_kind,
        test_fmt_clip_age,
        test_clipboard_store_crud,
        test_clipboard_store_max_limit,
        test_clipboard_store_max_limit_preserves_pinned_items,
        test_clipboard_async_save_and_direct_save,
        test_clipboard_monitor_guard,
        test_clipboard_exclude_format_and_css_hex_rgba,
        test_shelf_panel_clipboard_tab,
        test_draw_clipboard_icon,
        test_standalone_clipboard_panel,
    ]
    for fn in tests:
        fn()
        print(f"OK   {fn.__name__}")
    print(f"All {len(tests)} tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
