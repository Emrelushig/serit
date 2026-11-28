"""tests/test_appbar_controller.py — AppBarController (ABE_TOP/ABE_BOTTOM) birim testleri.

Gerçek SHAppBarMessage HİÇ çağrılmaz: tüm Win32 çağrıları mock'lanır.
Doğrular:
  1. ABE_TOP ve ABE_BOTTOM fiziksel piksel hesabı (DPR 1.0 / 1.25 / 1.5 / 2.0) ve
     çoklu monitör ofsetli logical_rect dönüşümü.
  2. ABM_QUERYPOS'un önerdiği kenara uyma (başka AppBar / görev çubuğu varken kalınlığı koruma).
  3. İdempotent önbellek: aynı dikdörtgende 2. register() çağrısında SHAppBarMessage=0;
     SETPOS sonrası rcWork daralmasının yankısı (WM_SETTINGCHANGE) da tekrar SETPOS yapmaz;
     kalınlık / DPI / monitör / harici rcWork değişimi veya invalidate() / force=True yeniden yazar.
  4. HWND değişiminde eski HWND için ABM_REMOVE + yenisi için ABM_NEW.
  5. reregister() (Explorer TaskbarCreated) ve unregister() (ABM_REMOVE).
  6. Çalışma zamanı durum dosyası (serit_appbars.json): 2 AppBar kaydı, tek tek kaldırma,
     son kayıt kalkınca dosyanın silinmesi ve load_state() okuma.
  7. SeritDock._register_appbar / _unregister_appbar delegasyonu ve idempotent davranış.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import appbar  # noqa: E402


class _FakeShell32:
    """Mock shell32.SHAppBarMessage: çağrıları kaydeder, isteğe bağlı QUERYPOS/SETPOS simüle eder."""

    def __init__(
        self,
        *,
        new_result: int = 1,
        query_top_offset: int = 0,
        query_bottom_inset: int = 0,
        work_state: list | None = None,
    ) -> None:
        self.calls: list[tuple[int, int, int, tuple[int, int, int, int]]] = []
        self.new_result = new_result
        self.query_top_offset = query_top_offset
        self.query_bottom_inset = query_bottom_inset
        self.work_state = work_state

    def SHAppBarMessage(self, msg: int, abd_ptr) -> int:
        abd = abd_ptr._obj
        rect_before = (int(abd.rc.left), int(abd.rc.top), int(abd.rc.right), int(abd.rc.bottom))
        if msg == appbar.ABM_NEW:
            self.calls.append((int(msg), int(abd.hWnd), int(abd.uEdge), rect_before))
            return self.new_result
        if msg == appbar.ABM_QUERYPOS:
            if abd.uEdge == appbar.ABE_TOP and self.query_top_offset:
                abd.rc.top += self.query_top_offset
            elif abd.uEdge == appbar.ABE_BOTTOM and self.query_bottom_inset:
                abd.rc.bottom -= self.query_bottom_inset
            rect_after = (int(abd.rc.left), int(abd.rc.top), int(abd.rc.right), int(abd.rc.bottom))
            self.calls.append((int(msg), int(abd.hWnd), int(abd.uEdge), rect_after))
            return 1
        if msg == appbar.ABM_SETPOS:
            if self.work_state is not None:
                wl, wt, wr, wb = self.work_state[0]
                if abd.uEdge == appbar.ABE_TOP:
                    self.work_state[0] = (wl, max(wt, int(abd.rc.bottom)), wr, wb)
                elif abd.uEdge == appbar.ABE_BOTTOM:
                    self.work_state[0] = (wl, wt, wr, min(wb, int(abd.rc.top)))
            self.calls.append((int(msg), int(abd.hWnd), int(abd.uEdge), rect_before))
            return 1
        if msg == appbar.ABM_REMOVE:
            self.calls.append((int(msg), int(abd.hWnd), int(abd.uEdge), rect_before))
            return 1
        self.calls.append((int(msg), int(abd.hWnd), int(abd.uEdge), rect_before))
        return 1


def _static_mon(mon=(0, 0, 1920, 1080), work=(0, 0, 1920, 1080)):
    return lambda _hwnd: (mon, work)


@pytest.mark.parametrize(
    "dpr,thickness_logical,expected_phys",
    [
        (1.0, 28, 28),
        (1.25, 28, 35),
        (1.5, 26, 39),
        (2.0, 28, 56),
    ],
)
def test_abe_top_physical_pixels_and_logical_rect(tmp_path: Path, dpr: float, thickness_logical: int, expected_phys: int) -> None:
    shell = _FakeShell32()
    ctl = appbar.AppBarController(
        appbar.ABE_TOP,
        name="top",
        state_file=tmp_path / "serit_appbars.json",
        shell32=shell,
        monitor_info=_static_mon((0, 0, 1920, 1080), (0, 0, 1920, 1080)),
    )
    ok = ctl.register(1001, thickness_logical=thickness_logical, dpr=dpr)
    assert ok is True
    assert ctl.registered is True
    assert ctl.hwnd == 1001
    assert ctl.last_skipped is False
    assert ctl.rect_phys == (0, 0, 1920, expected_phys)
    assert [c[0] for c in shell.calls] == [appbar.ABM_NEW, appbar.ABM_QUERYPOS, appbar.ABM_SETPOS]
    assert shell.calls[-1][2] == appbar.ABE_TOP
    assert shell.calls[-1][3] == (0, 0, 1920, expected_phys)

    lr = ctl.logical_rect(0, 0, dpr=dpr)
    assert lr == (0, 0, int(round(1920 / dpr)), thickness_logical)


def test_abe_bottom_physical_pixels_and_multimonitor_logical_rect(tmp_path: Path) -> None:
    shell = _FakeShell32()
    # İkincil monitör: fiziksel (1920, 0, 3840, 1080), Qt mantıksal sol-üst (1536, 0), DPR 1.25
    ctl = appbar.AppBarController(
        appbar.ABE_BOTTOM,
        name="bottom",
        state_file=tmp_path / "serit_appbars.json",
        shell32=shell,
        monitor_info=_static_mon((1920, 0, 3840, 1080), (1920, 0, 3840, 1080)),
    )
    assert ctl.register(2002, thickness_logical=56, dpr=1.25) is True
    assert ctl.rect_phys == (1920, 1010, 3840, 1080)
    lr = ctl.logical_rect(1536, 0, dpr=1.25)
    assert lr == (1536, 808, 3072, 864)
    assert lr[3] - 1 == 863  # SeritDock._appbar_bottom_logical sözleşmesi


def test_querypos_edge_respected_for_top_and_bottom(tmp_path: Path) -> None:
    # Üstte zaten 30 px'lik başka bir AppBar var: ABE_TOP altına dizilmeli (30..58)
    shell_top = _FakeShell32(query_top_offset=30)
    ctl_top = appbar.AppBarController(
        appbar.ABE_TOP,
        state_file=tmp_path / "top.json",
        shell32=shell_top,
        monitor_info=_static_mon((0, 0, 1920, 1080)),
    )
    assert ctl_top.register(3001, 28, dpr=1.0) is True
    assert ctl_top.rect_phys == (0, 30, 1920, 58)
    assert shell_top.calls[-1][3] == (0, 30, 1920, 58)

    # Altta 48 px'lik Windows görev çubuğu var: ABE_BOTTOM üstüne dizilmeli (976..1032)
    shell_bot = _FakeShell32(query_bottom_inset=48)
    ctl_bot = appbar.AppBarController(
        appbar.ABE_BOTTOM,
        state_file=tmp_path / "bot.json",
        shell32=shell_bot,
        monitor_info=_static_mon((0, 0, 1920, 1080)),
    )
    assert ctl_bot.register(3002, 56, dpr=1.0) is True
    assert ctl_bot.rect_phys == (0, 976, 1920, 1032)
    assert shell_bot.calls[-1][3] == (0, 976, 1920, 1032)


def test_idempotent_cache_skips_repeat_and_workarea_echo(tmp_path: Path) -> None:
    # Gerçekçi Windows senaryosu: ABM_SETPOS sonrası rcWork daralır, hemen ardından
    # WM_SETTINGCHANGE(SPI_SETWORKAREA) yankısıyla register() tekrar çağrılır.
    mon = (0, 0, 1920, 1080)
    work_state = [(0, 0, 1920, 1080)]
    shell = _FakeShell32(work_state=work_state)
    ctl = appbar.AppBarController(
        appbar.ABE_BOTTOM,
        state_file=tmp_path / "serit_appbars.json",
        shell32=shell,
        monitor_info=lambda _h: (mon, work_state[0]),
    )

    assert ctl.register(4001, 56, dpr=1.0) is True
    assert ctl.last_skipped is False
    assert ctl.message_count == 3  # NEW, QUERYPOS, SETPOS
    assert work_state[0] == (0, 0, 1920, 1024)

    # Aynı girdilerle 2. ve 3. çağrı: HİÇ SHAppBarMessage çağırmamalı
    assert ctl.register(4001, 56, dpr=1.0) is True
    assert ctl.last_skipped is True
    assert ctl.message_count == 3

    assert ctl.register(4001, 56, dpr=1.0) is True
    assert ctl.last_skipped is True
    assert ctl.message_count == 3

    # Kalınlık değişirse: ABM_NEW yapmadan yalnız QUERYPOS + SETPOS (2 çağrı)
    assert ctl.register(4001, 64, dpr=1.0) is True
    assert ctl.last_skipped is False
    assert ctl.message_count == 5
    assert [c[0] for c in shell.calls[-2:]] == [appbar.ABM_QUERYPOS, appbar.ABM_SETPOS]

    # Harici rcWork değişimi (ör. görev çubuğu gizlendi/açıldı): yeniden hesaplar
    work_state[0] = (0, 0, 1920, 960)
    assert ctl.register(4001, 64, dpr=1.0) is True
    assert ctl.last_skipped is False
    assert ctl.message_count == 7

    # force=True önbelleği aşar
    assert ctl.register(4001, 64, dpr=1.0, force=True) is True
    assert ctl.last_skipped is False
    assert ctl.message_count == 9

    # invalidate() sonrası tekrar çağırır
    ctl.invalidate()
    assert ctl.register(4001, 64, dpr=1.0) is True
    assert ctl.last_skipped is False
    assert ctl.message_count == 11


def test_hwnd_change_unregisters_old_and_registers_new(tmp_path: Path) -> None:
    shell = _FakeShell32()
    state_path = tmp_path / "serit_appbars.json"
    ctl = appbar.AppBarController(
        appbar.ABE_TOP,
        state_file=state_path,
        shell32=shell,
        monitor_info=_static_mon(),
        pid=9999,
    )
    assert ctl.register(5001, 28, dpr=1.0) is True
    assert ctl.register(5002, 28, dpr=1.0) is True

    # Önce 5001 için ABM_REMOVE, sonra 5002 için ABM_NEW + QUERYPOS + SETPOS
    assert [(c[0], c[1]) for c in shell.calls[3:]] == [
        (appbar.ABM_REMOVE, 5001),
        (appbar.ABM_NEW, 5002),
        (appbar.ABM_QUERYPOS, 5002),
        (appbar.ABM_SETPOS, 5002),
    ]
    pid, hwnds = appbar.load_state(state_path)
    assert pid == 9999
    assert hwnds == [5002]


def test_reregister_and_state_file_lifecycle_with_two_appbars(tmp_path: Path) -> None:
    state_path = tmp_path / "serit_appbars.json"
    shell = _FakeShell32()
    top = appbar.AppBarController(
        appbar.ABE_TOP,
        name="top",
        state_file=state_path,
        shell32=shell,
        monitor_info=_static_mon(),
        pid=4242,
    )
    bot = appbar.AppBarController(
        appbar.ABE_BOTTOM,
        name="bottom",
        state_file=state_path,
        shell32=shell,
        monitor_info=_static_mon(),
        pid=4242,
    )

    assert appbar.load_state(state_path) == (None, [])

    assert top.register(6001, 28, dpr=1.0) is True
    assert bot.register(6002, 56, dpr=1.0) is True
    pid, hwnds = appbar.load_state(state_path)
    assert pid == 4242
    assert set(hwnds) == {6001, 6002}

    # Explorer yeniden başladı: reregister ABM_NEW + QUERYPOS + SETPOS ile geri kaydeder
    count_before = top.message_count
    assert top.reregister() is True
    assert top.message_count == count_before + 3
    assert [c[0] for c in shell.calls[-3:]] == [appbar.ABM_NEW, appbar.ABM_QUERYPOS, appbar.ABM_SETPOS]

    # Üst AppBar bırakılır: alt HWND hâlâ durum dosyasında kalmalı
    assert top.unregister() is True
    assert top.registered is False
    assert top.hwnd is None
    assert top.rect_phys is None
    assert shell.calls[-1][0] == appbar.ABM_REMOVE
    assert shell.calls[-1][1] == 6001
    assert appbar.load_state(state_path) == (4242, [6002])

    # Zaten kayıtsızken ikinci unregister çağrısı no-op
    before_noop = len(shell.calls)
    assert top.unregister() is False
    assert len(shell.calls) == before_noop

    # Son AppBar bırakılınca durum dosyası tamamen silinir
    assert bot.unregister() is True
    assert not state_path.exists()
    assert appbar.load_state(state_path) == (None, [])


def test_validation_and_error_guards(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        appbar.AppBarController(appbar.ABE_LEFT)

    shell = _FakeShell32()
    ctl = appbar.AppBarController(
        appbar.ABE_TOP,
        state_file=tmp_path / "err.json",
        shell32=shell,
        monitor_info=lambda _h: None,
    )
    assert ctl.register(0, 28) is False
    assert ctl.register(7001, 28) is False
    assert shell.calls == []
    assert not (tmp_path / "err.json").exists()

    # ABM_NEW 0 dönerse kayıt başarısız sayılır
    shell_fail = _FakeShell32(new_result=0)
    ctl_fail = appbar.AppBarController(
        appbar.ABE_TOP,
        state_file=tmp_path / "fail.json",
        shell32=shell_fail,
        monitor_info=_static_mon(),
    )
    assert ctl_fail.register(7002, 28) is False
    assert ctl_fail.registered is False
    assert len(shell_fail.calls) == 1


def test_serit_dock_delegates_to_appbar_controller_idempotently() -> None:
    QApplication.instance() or QApplication([])
    spec = importlib.util.spec_from_file_location("serit_v5_ab_test", str(APP_DIR / "serit_v5.pyw"))
    assert spec is not None and spec.loader is not None
    serit_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(serit_mod)

    tmp_dir = Path(tempfile.mkdtemp(prefix="serit_ab_ctl_"))
    serit_mod.SETTINGS_FILE = tmp_dir / "settings.json"
    serit_mod.save_settings = lambda cfg: None

    dock = serit_mod.SeritDock({"style": "band", "reserve_space": True}, preview_mode=False)
    shell = _FakeShell32()
    dock._appbar._shell32 = shell
    dock._appbar._monitor_info = _static_mon((0, 0, 1920, 1080), (0, 0, 1920, 1080))

    mock_scr = MagicMock()
    mock_scr.geometry.return_value = QRect(0, 0, 1536, 864)
    mock_scr.availableGeometry.return_value = QRect(0, 0, 1536, 864)
    mock_scr.devicePixelRatio.return_value = 1.25
    dock.screen = MagicMock(return_value=mock_scr)
    dock.winId = MagicMock(return_value=88888)

    # 1. İlk kayıt: ABM_NEW + ABM_QUERYPOS + ABM_SETPOS
    assert dock._register_appbar() is True
    assert dock._appbar_registered is True
    assert dock._appbar_hwnd == 88888
    assert dock._appbar_bottom_logical == 863
    assert len(shell.calls) == 3

    # 2. _rebind_screen_and_reposition önbelleği sıfırlasa bile aynı monitörde
    #    tekrar SHAppBarMessage çağırmadan _appbar_bottom_logical geri dolmalı!
    dock._appbar_bottom_logical = None
    assert dock._register_appbar() is True
    assert dock._appbar.last_skipped is True
    assert len(shell.calls) == 3
    assert dock._appbar_bottom_logical == 863

    # 3. _unregister_appbar ABM_REMOVE gönderir ve durumu temizler
    dock._unregister_appbar()
    assert dock._appbar_registered is False
    assert dock._appbar_hwnd is None
    assert dock._appbar_bottom_logical is None
    assert shell.calls[-1][0] == appbar.ABM_REMOVE
    assert shell.calls[-1][1] == 88888
