"""Palette and widget styles shared by the native FlowPilot interface."""

from string import Template

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

THEME_CHOICES = {"system": "System", "light": "Light", "dark": "Dark"}
_THEME_PROPERTY = "_flowpilotTheme"
_ROLE = QPalette.ColorRole

# Each Qt role supplies a Light and Dark color to both standard and custom widgets.
_COLORS = {
    _ROLE.Window: ("#f3f6f8", "#141d28"),
    _ROLE.WindowText: ("#182a3b", "#ecf3f7"),
    _ROLE.Base: ("#ffffff", "#1b2835"),
    _ROLE.AlternateBase: ("#f6f9fb", "#23313f"),
    _ROLE.Text: ("#182a3b", "#ecf3f7"),
    _ROLE.Button: ("#ffffff", "#243440"),
    _ROLE.ButtonText: ("#182a3b", "#ecf3f7"),
    _ROLE.Light: ("#edf4f5", "#293d48"),
    _ROLE.Midlight: ("#e2eaee", "#314454"),
    _ROLE.Mid: ("#d4e0e7", "#395062"),
    _ROLE.Dark: ("#9eafbd", "#7790a2"),
    _ROLE.Shadow: ("#667e90", "#0c131c"),
    _ROLE.Highlight: ("#d9eeec", "#244c52"),
    _ROLE.HighlightedText: ("#174449", "#e6f7f6"),
    _ROLE.Link: ("#0a615e", "#8bded2"),
    _ROLE.LinkVisited: ("#476589", "#b1c6e4"),
    _ROLE.PlaceholderText: ("#526779", "#a9bccc"),
    _ROLE.ToolTipBase: ("#ffffff", "#293e4e"),
    _ROLE.ToolTipText: ("#182a3b", "#ecf3f7"),
    _ROLE.Accent: ("#08746f", "#86d6c9"),
    _ROLE.BrightText: ("#ffffff", "#112e32"),
}

_STYLE = Template("""
QMainWindow, QWidget#workPage { background: palette(window); }
QFrame#topbar, QFrame#offlineTools { background: palette(base); }
QFrame#offlineTools { border-top: 1px solid palette(mid); }
QFrame#sidebar { background: #172d3e; border-right: 1px solid #243e50; }
QFrame#topbar { border-bottom: 1px solid palette(mid); }
QFrame#topbar QToolButton { padding: 5px; }
QFrame#topbar QToolButton:pressed { background: palette(highlight); border-color: $accent; }
QFrame#workspaceIdentity { background: #213a4b; border: 1px solid #345164; border-radius: 8px; }
QFrame#sidebar QLabel { color: #f0f6fb; }
QFrame#sidebar QLabel[role="caption"] { color: #a7bfcd; }
QToolButton#sidebarCreateWorkspace {
    background: #213a4b; color: #cbf4ea; border: 1px solid #406570;
    padding: 0; border-radius: 6px; font-size: 17px;
}
QToolButton#sidebarCreateWorkspace:hover { background: #2b4f59; }
QToolButton#sidebarCreateWorkspace:focus { border-color: #86d6c9; }
QListWidget#workspaceList {
    background: transparent; color: #dcebf3; border: 0;
    selection-background-color: #284c55; selection-color: #d6fff6;
}
QListWidget#workspaceList::item { border: 1px solid transparent; border-radius: 7px; padding: 0 6px; }
QListWidget#workspaceList::item:hover { background: #284557; }
QListWidget#workspaceList::item:selected { background: #284c55; color: #d6fff6; border-color: #406570; }
QListWidget#workspaceList::item:focus { border-color: #86d6c9; }
QListWidget#workspaceList QScrollBar:vertical { background: transparent; width: 8px; }
QListWidget#workspaceList QScrollBar::handle:vertical { background: #527287; border-radius: 3px; min-height: 22px; }
QListWidget#workspaceList QScrollBar::handle:vertical:hover { background: #88aabd; }
QListWidget#workspaceList QScrollBar::add-line:vertical,
QListWidget#workspaceList QScrollBar::sub-line:vertical { height: 0; }
QListWidget#workspaceList QScrollBar::add-page:vertical,
QListWidget#workspaceList QScrollBar::sub-page:vertical { background: transparent; }
QLabel#connectionBadge { color: palette(link); background: palette(highlight); padding: 4px 9px; border-radius: 6px; }
QLabel[role="brand"] { font-size: 21px; font-weight: 750; }
QLabel[role="title"] { font-size: 32px; font-weight: 750; }
QLabel[role="heading"] { font-size: 21px; font-weight: 700; }
QLabel[role="strong"] { font-weight: 650; }
QLabel[role="caption"] { color: $muted; font-size: 12px; font-weight: 600; }
QLabel[role="muted"], QLabel#mutedText { color: $muted; }
QLabel#errorText { color: $error; }
QLabel[role="statNumber"] { font-size: 24px; font-weight: 750; }
QLabel[role="statMarker"] { background: palette(highlight); color: palette(link); font-weight: 750; border-radius: 7px; }
QFrame#summaryCard, QFrame#firstProject { background: palette(base); border: 1px solid palette(mid); border-radius: 12px; }
QFrame#firstProject { border-color: palette(midlight); }
QFrame#boardLane { background: palette(window); border: 1px solid palette(mid); border-radius: 8px; }
QLabel#boardHeading { font-weight: 700; }
QScrollArea#boardScroll { border: 0; background: palette(base); }
QMenuBar { background: palette(base); color: palette(window-text); border-bottom: 1px solid palette(mid); }
QMenuBar::item { padding: 5px 10px; background: transparent; }
QMenuBar::item:selected, QMenuBar::item:pressed {
    background: palette(highlight); color: palette(highlighted-text);
}
QMenu { background: palette(base); color: palette(window-text); border: 1px solid palette(mid); padding: 4px; }
QMenu::item { padding: 5px 26px 5px 24px; border-radius: 4px; }
QMenu::item:checked { color: palette(link); }
QMenu::item:selected { background: palette(highlight); color: palette(highlighted-text); }
QMenu::item:disabled, QMenuBar::item:disabled { color: $disabled; }
QMenu::separator { height: 1px; margin: 3px 5px; background: palette(mid); }
QPushButton, QToolButton {
    background: palette(button); border: 1px solid palette(mid); border-radius: 7px;
    padding: 6px 11px; min-height: 23px; font-weight: 600;
}
QPushButton:hover, QToolButton:hover { background: palette(light); border-color: palette(dark); }
QPushButton:focus, QToolButton:focus { border-color: $accent; }
QPushButton[primary="true"] { background: $accent; color: palette(bright-text); border-color: $accent; padding: 7px 14px; }
QPushButton[primary="true"]:hover { background: $primary_hover; border-color: $primary_hover; }
QPushButton[primary="true"]:focus { border-color: palette(window-text); }
QPushButton:disabled, QToolButton:disabled, QPushButton[primary="true"]:disabled {
    color: $disabled; background: palette(alternate-base); border-color: palette(mid);
}
QPushButton[nav="true"] { text-align: left; padding-left: 11px; color: #dcebf3; background: transparent; border-color: transparent; }
QPushButton[nav="true"]:hover { background: #284557; }
QPushButton[nav="true"]:checked { background: #2b4f59; color: #cbf4ea; border-color: #406570; }
QPushButton[nav="true"]:disabled { color: #a0b2bf; }
QFrame#sidebar QPushButton#switchWorkspace {
    background: #213a4b; color: #cbf4ea; border-color: #406570;
}
QFrame#sidebar QPushButton#switchWorkspace:hover { background: #2b4f59; }
QFrame#sidebar QPushButton#switchWorkspace:focus { border-color: #86d6c9; }
QToolButton#profileSettings {
    background: #213a4b; border-color: #406570; padding: 0;
}
QToolButton#profileSettings:hover { background: #2b4f59; }
QToolButton#profileSettings:focus { border-color: #86d6c9; }
QFrame#topbar QToolButton#profileAvatar {
    background: transparent; border: 1px solid transparent; border-radius: 20px; padding: 0;
}
QFrame#topbar QToolButton#profileAvatar:hover, QFrame#topbar QToolButton#profileAvatar:focus {
    border-color: $accent;
}
QFrame#offlineTools QPushButton:checked { color: palette(link); background: palette(highlight); }
QPushButton#searchButton { text-align: left; color: $muted; background: palette(alternate-base); }
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDateEdit {
    background: palette(base); border: 1px solid palette(mid); border-radius: 7px;
    padding: 6px 8px; selection-background-color: palette(highlight); selection-color: palette(highlighted-text);
}
QComboBox, QDateEdit { padding-right: 16px; min-height: 20px; }
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QDateEdit:focus { border-color: $accent; }
QAbstractItemView { selection-background-color: palette(highlight); selection-color: palette(highlighted-text); }
QTreeView, QTableView, QListView {
    background: palette(base); alternate-background-color: palette(alternate-base);
    border: 1px solid palette(mid); border-radius: 8px;
}
QTreeView::item { min-height: 27px; }
QHeaderView::section { background: palette(window); color: $muted; padding: 7px 9px; border: 0; border-bottom: 1px solid palette(mid); font-weight: 600; }
QTabWidget::pane { border: 1px solid palette(mid); background: palette(base); border-radius: 8px; }
QTabBar::tab { background: palette(window); color: $muted; padding: 9px 17px; border-bottom: 2px solid transparent; font-weight: 600; }
QTabBar::tab:selected { color: palette(link); border-bottom-color: $accent; }
QTabBar::tab:hover { background: palette(light); }
QStatusBar { color: $muted; background: palette(window); }
QProgressBar { border: none; background: palette(mid); border-radius: 4px; }
QProgressBar::chunk { background-color: palette(link); border-radius: 4px; }
QDialog { background: palette(window); }
QGroupBox { font-weight: 650; }
""")


def apply_theme(application: QApplication, theme: str = "system") -> None:
    """Apply a named theme and follow Windows appearance while System is selected.

    @param application QApplication whose widgets receive the palette.
    @param theme Theme ID from THEME_CHOICES. Unknown IDs use System.
    """
    style_hints = application.styleHints()
    if application.property(_THEME_PROPERTY) is None:
        application.setStyle("Fusion")
        application.setFont(QFont("Segoe UI", 10))
        style_hints.colorSchemeChanged.connect(lambda scheme: _system_changed(application, scheme))
    theme = theme if theme in THEME_CHOICES else "system"
    application.setProperty(_THEME_PROPERTY, theme)
    dark = theme == "dark" or (theme == "system" and style_hints.colorScheme() == Qt.ColorScheme.Dark)
    _apply_colors(application, dark)


def _system_changed(application: QApplication, scheme: Qt.ColorScheme) -> None:
    if application.property(_THEME_PROPERTY) == "system":
        _apply_colors(application, scheme == Qt.ColorScheme.Dark)


def _apply_colors(application: QApplication, dark: bool) -> None:
    palette = application.style().standardPalette()
    for role, variants in _COLORS.items():
        palette.setColor(role, QColor(variants[dark]))
    disabled = "#8995af" if dark else "#707b91"
    for role in (_ROLE.Text, _ROLE.ButtonText, _ROLE.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(disabled))
    if application.palette() != palette:
        application.setPalette(palette)
    stylesheet = _STYLE.substitute(
        muted=_COLORS[_ROLE.PlaceholderText][dark],
        disabled=disabled,
        error="#ffaaa5" if dark else "#9e251d",
        accent=_COLORS[_ROLE.Accent][dark],
        primary_hover="#a5e4da" if dark else "#075f5b",
    )
    # Reapplying the same stylesheet repolishes every widget during a workspace switch.
    if application.styleSheet() != stylesheet:
        application.setStyleSheet(stylesheet)
