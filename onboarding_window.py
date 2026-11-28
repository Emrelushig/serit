"""İlk açılış kartı; SettingsWindow ile aynı önizleme ve bitiş sözleşmesi."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPen

import panel_style as ps
import theme
from settings_window import SettingsWindow, resolve_keyboard_shortcuts


class OnboardingWindow(SettingsWindow):
    def __init__(self, settings, on_apply, *, on_preview=None):
        super().__init__(settings, on_apply, on_preview=on_preview)
        self.setFixedSize(560, 440)
        self.setWindowTitle("Şerit'e hoş geldiniz")
        self.step = 0

    def next_step(self):
        if self.step == 2:
            self.apply_and_close()
        else:
            self.step += 1
            self._content_hit_boxes.clear()
            self.update()

    def previous_step(self):
        self.step = max(0, self.step - 1)
        self._content_hit_boxes.clear()
        self.update()

    def apply_and_close(self):
        self.working_settings["onboarding_done"] = True
        super().apply_and_close()

    def cancel_and_close(self):
        # Atla ve Esc: seçilmiş değerleri korur, tekrar karşılama göstermez.
        self.apply_and_close()

    def _get_cancel_button_rect(self):
        return QRectF(24, self.height() - 56, 80, 32)

    def _get_apply_button_rect(self):
        return QRectF(self.width() - 136, self.height() - 56, 112, 32)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._get_apply_button_rect().contains(pos):
                self.next_step()
                return
            if QRectF(316, self.height() - 56, 88, 32).contains(pos) and self.step:
                self.previous_step()
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.next_step()
            event.accept()
        elif event.key() == Qt.Key.Key_Left and self.step:
            self.previous_step()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _get_sidebar_items(self):
        return []

    def _paint_all(self, p):
        self._content_hit_boxes.clear()
        self._toggle_rects.clear()
        self._toggle_checked.clear()
        ps.draw_panel_shell(p, QRectF(0, 0, self.width(), self.height()))
        titles = ("Şerit'e hoş geldiniz", "Masaüstünüze uyum sağlasın", "Küçük hareketler, hızlı erişim")
        subtitles = ("Görev çubuğunu ve yerleşimi seçin.",
                     "Değişiklikleri dock üzerinde canlı görün.",
                     "Bu ipuçlarıyla Şerit'i hemen kullanmaya başlayın.")
        p.setFont(ps.f_small())
        p.setPen(ps.ACCENT)
        p.drawText(QRectF(24, 20, 420, 20), f"İLK KURULUM   ·   {self.step + 1} / 3")
        p.setFont(ps.f_title())
        p.setPen(ps.TEXT)
        p.drawText(QRectF(24, 52, 512, 28), titles[self.step])
        p.setFont(ps.f_body())
        p.setPen(ps.TEXT_BODY)
        p.drawText(QRectF(24, 88, 512, 24), subtitles[self.step])
        self._close_rect = QRectF(512, 20, 24, 24)
        p.drawText(self._close_rect, Qt.AlignmentFlag.AlignCenter, "×")
        for i in range(3):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ps.ACCENT if i <= self.step else ps.TRACK)
            p.drawPath(ps.rounded(QRectF(24 + i * 172, 124, 164, 4), 2))

        if self.step == 0:
            inner = ps.draw_card(p, QRectF(24, 152, 512, 196), "Yerleşim")
            self._draw_row(p, QRectF(inner.x(), inner.y(), inner.width(), 56),
                           "Windows görev çubuğunu gizle", "Kapalıyken Windows görev çubuğu görünür kalır",
                           checked=bool(self.working_settings.get("hide_taskbar", False)),
                           kind="toggle_setting", extra="hide_taskbar")
            self._choices(p, inner.x(), inner.y() + 80, inner.width(), "style", "toggle_style",
                          (("band", "Tam genişlik"), ("pill", "Ortada kapsül")))
        elif self.step == 1:
            inner = ps.draw_card(p, QRectF(24, 152, 512, 196), "Görünüm")
            self._choices(p, inner.x(), inner.y(), inner.width(), "bar_theme", "toggle_bar_theme",
                          (("dark", "Obsidian Dark"), ("aurora", "Graphite")))
            self._draw_row(p, QRectF(inner.x(), inner.y() + 56, inner.width(), 56),
                           "Bar saydamlığı", "Masaüstü arka planını şeritte hisset",
                           checked=bool(self.working_settings.get("bar_transparency_enabled", theme.BAR_BLUR_DEFAULT_ENABLED)),
                           kind="toggle_bar_transparency", extra="bar_transparency_enabled")
        else:
            tips = (("Win + 1…9", "Sabitlenen uygulamayı açın veya öne getirin."),
                    ("Fare tekerleği", "Ses / parlaklık simgesi üzerinde seviyeyi değiştirin."),
                    ("Dosya rafı", "Dosyaları sürükleyin; raftan yeniden kullanın."))
            for i, (title, text) in enumerate(tips):
                inner = ps.draw_card(p, QRectF(24, 148 + i * 64, 512, 56))
                p.setFont(ps.f_body())
                p.setPen(ps.ACCENT)
                p.drawText(QRectF(inner.x(), inner.y(), 130, 28), Qt.AlignmentFlag.AlignVCenter, title)
                p.setFont(ps.f_small())
                p.setPen(ps.TEXT_BODY)
                p.drawText(QRectF(inner.x() + 136, inner.y(), inner.width() - 136, 28),
                           Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, text)
            p.setFont(ps.f_small())
            p.setPen(ps.TEXT_MUTED)
            kb = "açık" if resolve_keyboard_shortcuts(self.working_settings) else "kapalı"
            p.drawText(QRectF(24, 344, 512, 24), f"Klavye kısayolları {kb} · Ayarlar › Kartlar'dan değiştirebilirsiniz.")

        self._paint_pin_button(p, self._get_cancel_button_rect(), "Atla", "skip", None)
        if self.step:
            self._paint_pin_button(p, QRectF(316, self.height() - 56, 88, 32), "Geri", "back", None)
        self._paint_pin_button(p, self._get_apply_button_rect(), "Başlayalım" if self.step == 2 else "Devam", "next", None)

    def _choices(self, p, x, y, width, key, kind, choices):
        for i, (value, title) in enumerate(choices):
            rect = QRectF(x + i * (width + 8) / 2, y, (width - 8) / 2, 40)
            self._paint_pin_button(p, rect, title, kind, value)
            if self.working_settings.get(key, choices[0][0]) == value:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(ps.ACCENT, 1.5))
                p.drawPath(ps.rounded(rect, ps.R_BUTTON))
