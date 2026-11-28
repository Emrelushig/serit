"""test_ai_quota_profiles.py - AI Kota Paneli Çoklu Profil Birim ve Entegrasyon Test Suite'i.

Test kapsamı:
1. PERSONALA, TEAM, STUDIO, PERSONALB profil bölümlerinin ve modellerinin ayrıştırılması.
2. 'Çubukta' durumu ve sekme noktası ve aktif profil durum geçişleri.
3. 'Çubuğa al' tıklama hit-testi ve account_selected sinyal doğrulaması.
4. Model bar kimlik renkleri (Claude, Gemini/Argon, GPT-OSS) ve %90+ tehlike eşikleri.
5. Profil ismi normalizasyonu ve sınır durumları.
6. dock_cards.draw_ag_card entegrasyonu (halka kotaları ve profil rozeti).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

os.environ.setdefault("SERIT_TEST", "1")

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication

import dock_cards
import info_panels as ip
import panel_style as ps


def get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


SAMPLE_MULTI_PROFILE_DATA: Dict[str, Any] = {
    "groups": [
        # PERSONALA profili
        {"label": "Personala · Claude 3.7 Sonnet", "used": 55.0, "reset_at": "2026-11-09T10:00:00Z"},
        {"label": "Personala · Gemini 2.5 Flash", "used": 30.0, "reset_at": "2026-11-09T11:00:00Z"},
        # TEAM profili
        {"label": "TEAM · Claude 3.7 Sonnet", "used": 85.0, "reset_at": "2026-11-09T12:00:00Z"},
        {"label": "TEAM · Gemini 2.5 Pro", "used": 45.0, "reset_at": "2026-11-09T13:00:00Z"},
        # STUDIO profili
        {"label": "Studio · Claude Opus 4", "used": 95.0, "reset_at": "2026-11-09T14:00:00Z"},
        {"label": "Studio · GPT-OSS", "used": 15.0, "reset_at": "2026-11-09T15:00:00Z"},
        # PERSONALB profili
        {"label": "Personalb · Claude 3.7 Sonnet", "used": 40.0, "reset_at": "2026-11-09T16:00:00Z"},
        {"label": "Personalb · Gemini 2.5 Flash", "used": 25.0, "reset_at": "2026-11-09T17:00:00Z"},
    ],
    "fetched_at": "2026-11-08T18:30:00Z",
}


def _send_left_click(widget: Any, pos: QPointF) -> None:
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mousePressEvent(event)


# ---------------------------------------------------------------------------
# Test 1: PERSONALA, TEAM, STUDIO, PERSONALB profil bölümlerinin oluşturulması
# ---------------------------------------------------------------------------
def test_multi_profile_sections_and_turkish_labels() -> None:
    get_qapp()
    qp = ip.QuotaPanel()
    qp.set_data(SAMPLE_MULTI_PROFILE_DATA)

    # 4 profil bölümü oluşmalı
    sections = qp._sections
    assert len(sections) == 4, f"Beklenen 4 bölüm, bulunan {len(sections)}"

    overlines = [s["overline"] for s in sections]
    assert overlines == ["Personala", "TEAM", "Studio", "Personalb"], f"Bölüm adları uyuşmuyor: {overlines}"

    # Türkçe büyük harf doğrulaması (i -> İ)
    tr_upper_titles = [ps.turkish_upper(s["overline"]) for s in sections]
    assert tr_upper_titles == ["PERSONALA", "TEAM", "STUDİO", "PERSONALB"], f"Türkçe başlıklar uyuşmuyor: {tr_upper_titles}"

    # Her bölümün kendine ait model satırları olmalı ve profil ön eki temizlenmiş olmalı
    sec_map = {s["overline"]: s["rows"] for s in sections}
    assert len(sec_map["Personala"]) == 2
    assert sec_map["Personala"][0]["display_label"] == "Claude 3.7 Sonnet"
    assert sec_map["Personala"][1]["display_label"] == "Gemini 2.5 Flash"

    assert len(sec_map["TEAM"]) == 2
    assert sec_map["TEAM"][0]["display_label"] == "Claude 3.7 Sonnet"
    assert sec_map["TEAM"][1]["display_label"] == "Gemini 2.5 Pro"

    assert len(sec_map["Studio"]) == 2
    assert sec_map["Studio"][0]["display_label"] == "Claude Opus 4"
    assert sec_map["Studio"][1]["display_label"] == "GPT-OSS"

    assert len(sec_map["Personalb"]) == 2
    assert sec_map["Personalb"][0]["display_label"] == "Claude 3.7 Sonnet"
    assert sec_map["Personalb"][1]["display_label"] == "Gemini 2.5 Flash"


# ---------------------------------------------------------------------------
# Test 2: 'Çubukta' durumu ve sekme noktası ve aktif profil geçişleri
# ---------------------------------------------------------------------------
def test_active_profile_cubukta_aktif_badge() -> None:
    get_qapp()
    qp = ip.QuotaPanel()
    qp.set_data(SAMPLE_MULTI_PROFILE_DATA)

    # Varsayılan profil personala olmalı
    assert qp.active_account() == "personala"

    # Paneli çiz ve aktif rozetin varlığını doğrula
    img = qp.render_to_image(2.0)
    assert not img.isNull()
    assert qp.width() == ip.QuotaPanel.WIDTH

    # Sırayla her profili aktif yap ve doğrula
    for target, norm_expected in [
        ("team", "team"),
        ("studio", "studio"),
        ("personalb", "personalb"),
        ("personala", "personala"),
    ]:
        qp.set_active_account(target)
        assert qp.active_account() == norm_expected
        # Çizim hatasız tamamlanmalı
        img_switched = qp.render_to_image(2.0)
        assert not img_switched.isNull()


# ---------------------------------------------------------------------------
# Test 3: 'Çubuğa al' tıklama hit-testi ve sinyal mekanizması
# ---------------------------------------------------------------------------
def test_cubuga_al_hit_testing_and_click_switching() -> None:
    get_qapp()
    qp = ip.QuotaPanel()
    qp.set_data(SAMPLE_MULTI_PROFILE_DATA)
    qp.set_active_account("personala")
    qp.render_to_image(2.0)

    emitted_accounts: List[str] = []
    qp.account_selected.connect(lambda acc: emitted_accounts.append(acc))

    # In-panel tabs make every account reachable without activating it.
    expected_activations = ["studio", "team", "personalb", "personala"]
    for index, target in enumerate(expected_activations):
        active_before = qp.active_account()
        emitted_before = list(emitted_accounts)
        qp.render_to_image(2.0)
        tab_rects = {account: rect for rect, account in qp._account_hit_rects}
        assert list(tab_rects) == list(qp.ACCOUNTS)
        _send_left_click(qp, tab_rects[target].center())
        assert qp.selected_account() == target
        assert qp.active_account() == active_before
        assert emitted_accounts == emitted_before

        img = qp.render_to_image(2.0)
        assert not img.isNull()
        assert [account for _, account in qp._account_hit_rects] == list(qp.ACCOUNTS)
        assert len(qp._ensure_card_rects()) == 1
        visible_rect, visible_account = qp._ensure_card_rects()[0][:2]
        assert visible_account == target
        assert visible_rect.width() > 200.0 and visible_rect.height() > 10.0

        # Explicit activation is the only view action that changes active state/emits.
        _send_left_click(qp, qp._activate_rect.center())
        assert emitted_before == expected_activations[:index]
        assert emitted_accounts == expected_activations[:index + 1]
        assert qp.active_account() == target


# ---------------------------------------------------------------------------
# Test 4: Model bar kimlik renkleri ve %90+ tehlike eşiği
# ---------------------------------------------------------------------------
def test_model_bar_colors_and_warning_thresholds() -> None:
    get_qapp()
    # Kimlik renkleri
    assert ip.quota_identity_color("Claude 3.7 Sonnet").name() == ps.CLAUDE.name()
    assert ip.quota_identity_color("Claude Opus 4").name() == ps.CLAUDE.name()
    assert ip.quota_identity_color("Gemini 2.5 Flash").name() == ps.ACCENT.name()
    assert ip.quota_identity_color("Gemini 2.5 Pro").name() == ps.ACCENT.name()
    assert ip.quota_identity_color("Argon").name() == ps.ACCENT.name()
    assert ip.quota_identity_color("GPT-OSS").name() == QColor(0xD5, 0xD9, 0xE0).name()

    qp = ip.QuotaPanel()
    qp.set_data(SAMPLE_MULTI_PROFILE_DATA)
    rows_by_lbl = {r["label"]: r for r in qp._rows}

    # %90 altındaki model: Claude %55 -> bar ve yüzde rengi ps.CLAUDE
    claude_personala = rows_by_lbl["Personala · Claude 3.7 Sonnet"]
    assert claude_personala["color"].name() == ps.CLAUDE.name()
    assert claude_personala["pct_color"].name() == ps.CLAUDE.name()
    assert claude_personala["pct_text"] == "%55"

    # %90 altındaki Gemini: %30 -> bar ve yüzde rengi ps.ACCENT
    gemini_personala = rows_by_lbl["Personala · Gemini 2.5 Flash"]
    assert gemini_personala["color"].name() == ps.ACCENT.name()
    assert gemini_personala["pct_color"].name() == ps.ACCENT.name()
    assert gemini_personala["pct_text"] == "%30"

    # %90 üstündeki model: Studio Opus %95 -> bar Claude rengi kalır, yalnız yüzde DANGER kırmızıdır
    opus_log = rows_by_lbl["Studio · Claude Opus 4"]
    assert opus_log["color"].name() == ps.CLAUDE.name()
    assert opus_log["pct_color"].name() == ps.DANGER.name()
    assert opus_log["pct_text"] == "%95"

    # GPT-OSS nötr gri-beyaz
    gpt_log = rows_by_lbl["Studio · GPT-OSS"]
    assert gpt_log["color"].name() == QColor(0xD5, 0xD9, 0xE0).name()
    assert gpt_log["pct_color"].name() == QColor(0xD5, 0xD9, 0xE0).name()
    assert gpt_log["pct_text"] == "%15"


# ---------------------------------------------------------------------------
# Test 5: Profil normalizasyonu ve sınır durumları
# ---------------------------------------------------------------------------
def test_account_normalization_helper() -> None:
    # Büyük-küçük harf ve Türkçe karakter toleransı
    assert ip.normalize_quota_account("personala") == "personala"
    assert ip.normalize_quota_account("PERSONALA") == "personala"
    assert ip.normalize_quota_account("team") == "team"
    assert ip.normalize_quota_account("TEAM") == "team"
    assert ip.normalize_quota_account("studio") == "studio"
    assert ip.normalize_quota_account("STUDİO") == "studio"
    assert ip.normalize_quota_account("personalb") == "personalb"
    assert ip.normalize_quota_account("personalb") == "personalb"
    assert ip.normalize_quota_account("PERSONALB") == "personalb"

    # None ve boş değer güvenliği
    assert ip.normalize_quota_account(None) == "personala"
    assert ip.normalize_quota_account("") == "personala"


# ---------------------------------------------------------------------------
# Test 6: dock_cards.draw_ag_card entegrasyonu (halka ve profil rozetleri)
# ---------------------------------------------------------------------------
def test_dock_card_integration_multi_profile() -> None:
    get_qapp()
    card_rect = QRectF(0.0, 0.0, 184.0, 52.0)

    # 4 profilin her biri dock kartında doğru çizilmeli
    for acc in ["personala", "team", "studio", "personalb"]:
        img = QImage(184, 52, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        dock_cards.draw_ag_card(p, card_rect, SAMPLE_MULTI_PROFILE_DATA, active_account=acc)
        p.end()

        assert not img.isNull()
        assert img.width() == 184 and img.height() == 52

        # Rozet ve halka bölgesinde çizim mürekkebi olmalı
        ink_count = 0
        for x in range(img.width()):
            for y in range(img.height()):
                if img.pixelColor(x, y).alpha() > 20:
                    ink_count += 1
        assert ink_count > 100, f"{acc} profili için kartta mürekkep bulunamadı: {ink_count}"


# ---------------------------------------------------------------------------
# Test 7: Gerçek veri formatı (account, name, pct, reset_in) ve Turkish case insensitivity
# ---------------------------------------------------------------------------
def test_real_world_quota_dict_format_and_turkish_keys() -> None:
    get_qapp()
    real_style_data: Dict[str, Any] = {
        "groups": [
            {"account": "Personala", "name": "Claude", "pct": 0.0, "reset_in": "4s 59d"},
            {"account": "Personala", "name": "Gemini Pro", "pct": 12.0, "reset_in": "1 sa 30 dk"},
            {"account": "TEAM", "name": "Gemini Pro", "pct": 4.0, "reset_in": "23 sa 10 dk"},
            {"account": "TEAM", "name": "Claude", "pct": 100.0, "reset_in": "Per 16:40"},
            {"account": "STUDİO", "name": "Claude", "pct": 99.5, "reset_in": "Sal 16:41"},
            {"account": "Studio", "name": "Gemini Pro", "pct": 99.0, "reset_in": "Sal 12:43"},
            {"account": "Personalb", "name": "Claude", "pct": 78.8, "reset_in": "Paz 13:22"},
            {"account": "PERSONALB", "name": "Gemini Flash", "pct": 0.0, "reset_in": "4 sa 59 dk"},
        ],
        "fetched_at": "2026-11-09T16:35:00+03:00",
    }

    qp = ip.QuotaPanel()
    qp.set_data(real_style_data)

    profiles = qp._extract_profiles()
    assert set(profiles.keys()) == {"Personala", "TEAM", "Studio", "Personalb"}

    sections = qp._sections
    assert len(sections) == 4
    overlines = [s["overline"] for s in sections]
    assert overlines == ["Personala", "TEAM", "Studio", "Personalb"]

    sec_map = {s["overline"]: s["rows"] for s in sections}
    assert len(sec_map["Personala"]) == 2
    assert sec_map["Personala"][0]["display_label"] == "Claude"
    assert sec_map["Personala"][0]["pct_text"] == "%0"
    assert sec_map["Personala"][0]["reset_text"] == "4 sa 59 dk"

    assert len(sec_map["TEAM"]) == 2
    assert sec_map["TEAM"][0]["display_label"] == "Gemini Pro"
    assert sec_map["TEAM"][0]["pct_text"] == "%4"

    assert len(sec_map["Studio"]) == 2
    assert sec_map["Studio"][0]["pct_text"] == "%100" or sec_map["Studio"][0]["pct_text"] == "%99"

    assert len(sec_map["Personalb"]) == 2
    assert sec_map["Personalb"][1]["display_label"] == "Gemini Flash"
    assert sec_map["Personalb"][1]["pct_text"] == "%0"

    # Offscreen render QuotaPanel with real-world format
    img_panel = qp.render_to_image(2.0)
    assert not img_panel.isNull()

    # Draw AG card with real-world format across all 4 profiles
    card_rect = QRectF(0.0, 0.0, 184.0, 52.0)
    for acc in ["personala", "team", "studio", "personalb"]:
        img_card = QImage(184, 52, QImage.Format.Format_ARGB32_Premultiplied)
        img_card.fill(0)
        p = QPainter(img_card)
        dock_cards.draw_ag_card(p, card_rect, real_style_data, active_account=acc, show_text=True)
        p.end()
        assert not img_card.isNull()


class _LocalMonkeyPatch:
    """Minimal monkeypatch fallback when running this file directly without pytest."""

    def __init__(self) -> None:
        self._undo: list[tuple[Any, str, Any, bool]] = []

    def setattr(self, target: Any, name: str, value: Any) -> None:
        had = hasattr(target, name)
        old = getattr(target, name, None)
        setattr(target, name, value)
        self._undo.append((target, name, old, had))

    def undo(self) -> None:
        while self._undo:
            target, name, old, had = self._undo.pop()
            if had:
                setattr(target, name, old)
            else:
                delattr(target, name)


def test_work_sources_ai_quota_functions(monkeypatch: Any = None, tmp_path: Any = None) -> None:
    import tempfile
    import work_sources as ws
    from types import SimpleNamespace

    local_mp = _LocalMonkeyPatch() if monkeypatch is None else None
    mp = local_mp if local_mp is not None else monkeypatch
    tmp_ctx = tempfile.TemporaryDirectory(prefix="serit_ai_quota_") if tmp_path is None else None
    work_tmp = Path(tmp_ctx.name) if tmp_ctx is not None else Path(tmp_path)

    try:
        # Keep this contract test entirely synthetic: no user credentials, subprocesses, or live APIs.
        synthetic_claude = {"provider": "claude-code", "available": True, "groups": []}
        mp.setattr(ws, "sources", SimpleNamespace(fetch_claude=lambda: dict(synthetic_claude)))

        # 1. fetch_claude_code
        claude = ws.fetch_claude_code()
        assert claude == synthetic_claude

        # 2. fetch_codex_quota, with a synthetic subprocess response
        codex_response = '{"provider":"openai-codex","available":true,"windows":[]}'
        mp.setattr(
            ws.subprocess,
            "run",
            lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=codex_response),
        )
        this_file = str(Path(__file__).resolve())
        codex = ws.fetch_codex_quota(hermes_py=this_file, tool_script=this_file)
        assert codex == {"provider": "openai-codex", "available": True, "windows": []}

        # 3. fetch_gemini_quota over a synthetic Antigravity payload
        synthetic_ag = {
            "groups": [{"account": "Personala", "name": "Gemini Pro", "label": "Personala · Gemini Pro"}],
            "fetched_at": "2026-11-09T16:35:00+03:00",
            "is_cached": False,
        }
        mp.setattr(ws, "fetch_antigravity", lambda **kwargs: synthetic_ag)
        gemini = ws.fetch_gemini_quota()
        assert isinstance(gemini, dict)
        assert gemini.get("provider") == "gemini"
        assert gemini["available"] is True
        assert gemini["groups"] == synthetic_ag["groups"]

        # 4. Cache lookup is confined to a fresh temporary directory.
        init_cache = ws.load_initial_ag_cache(custom_path=work_tmp / "synthetic-missing-cache.json")
        assert init_cache is None
    finally:
        if local_mp is not None:
            local_mp.undo()
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def run_all() -> None:
    tests = [
        test_multi_profile_sections_and_turkish_labels,
        test_active_profile_cubukta_aktif_badge,
        test_cubuga_al_hit_testing_and_click_switching,
        test_model_bar_colors_and_warning_thresholds,
        test_account_normalization_helper,
        test_dock_card_integration_multi_profile,
        test_real_world_quota_dict_format_and_turkish_keys,
        test_work_sources_ai_quota_functions,
    ]
    for fn in tests:
        fn()
        print(f"  [PASS] {fn.__name__}")
    print("ALL AI QUOTA PROFILES TESTS PASSED")


if __name__ == "__main__":
    run_all()
