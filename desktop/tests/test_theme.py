"""Checks for theme changes on already-open native widgets."""

import os
import unittest

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QLineEdit, QMenu

from flowpilot_desktop.theme import apply_theme


class ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.application = QApplication.instance() or QApplication([])

    def tearDown(self):
        apply_theme(self.application)

    def test_reapplying_same_theme_preserves_existing_widget_styles(self):
        changes = []

        class Editor(QLineEdit):
            def changeEvent(self, event):
                if event.type() == QEvent.Type.StyleChange:
                    changes.append(event.type())
                super().changeEvent(event)

        apply_theme(self.application, "dark")
        editor = Editor()
        editor.ensurePolished()
        changes.clear()
        apply_theme(self.application, "dark")
        self.assertEqual(changes, [])

    def test_switching_restyles_existing_editors_and_menus(self):
        editor = QLineEdit("Keep this text")
        menu = QMenu()
        editor.ensurePolished()
        menu.ensurePolished()

        for name, dark in (("dark", True), ("light", False)):
            with self.subTest(theme=name):
                apply_theme(self.application, name)
                self.application.processEvents()
                for widget, role in (
                    (editor, QPalette.ColorRole.Base),
                    (menu, QPalette.ColorRole.Window),
                ):
                    palette = widget.palette()
                    background = palette.color(role).lightnessF()
                    foreground = palette.windowText().color().lightnessF()
                    self.assertEqual(background < 0.5, dark)
                    self.assertGreater(abs(foreground - background), 0.6)
                self.assertEqual(editor.text(), "Keep this text")

    def test_system_uses_current_system_appearance_after_explicit_theme(self):
        dark = self.application.styleHints().colorScheme() == Qt.ColorScheme.Dark
        apply_theme(self.application, "light" if dark else "dark")
        apply_theme(self.application, "system")
        background = self.application.palette().window().color()
        self.assertEqual(background.lightnessF() < 0.5, dark)
