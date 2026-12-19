"""Shared visual system for the installed desktop and first-run browser setup."""
from pathlib import Path
import sys

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QWidget

ASSETS = Path(__file__).resolve().parent / "assets"
ACCENT = "#982a37"
APP_USER_MODEL_ID = "WebScraper.Divarscraper"

STYLE = """
QWidget { color: #292429; font-size: 13px; }
QMainWindow, QWidget#shell, QWidget#page, QDialog#setup { background: #f6f5f2; }
QWidget#sidebar { background: #251f24; border-radius: 0; }
QWidget#sidebar QLabel { color: #ffffff; }
QLabel#brandName { font-size: 19px; font-weight: 700; }
QLabel#sidebarCaption { color: #b7adb2; font-size: 11px; }
QLabel#sidebarSection { color: #b7adb2; font-size: 11px; padding: 8px 8px 1px; }
QListWidget#navigation { background: transparent; border: 0; outline: 0; color: #e8dee1; padding: 0; }
QListWidget#navigation::item { border: 1px solid transparent; border-radius: 9px; padding: 0 11px; }
QListWidget#navigation::item:hover { background: #3a3038; }
QListWidget#navigation::item:selected { background: #fff0ed; color: #982a37; border: 1px solid #fff0ed; font-weight: 700; }
QFrame#sidebarLine { background: #493b44; max-height: 1px; }
QFrame#topbar { background: #ffffff; border-bottom: 1px solid #e8e3df; }
QLabel#heading { font-size: 25px; font-weight: 700; color: #292429; }
QLabel#heroTitle { font-size: 28px; font-weight: 700; color: #292429; }
QLabel#sectionTitle { font-size: 17px; font-weight: 700; }
QLabel#muted { color: #71696d; font-size: 13px; }
QLabel#eyebrow { color: #982a37; font-weight: 700; font-size: 12px; }
QLabel#statusPill { background: #f6eee9; color: #82424a; border-radius: 14px; padding: 6px 12px; font-size: 11px; }
QLabel#value { color: #2e2529; font-size: 23px; font-weight: 700; }
QLabel#stepNumber { background: #f8ecea; color: #982a37; border-radius: 16px; font-weight: 700; font-size: 14px; }
QFrame#card { background: #ffffff; border: 1px solid #e8e3df; border-radius: 15px; }
QFrame#hero { background: #fffaf5; border: 1px solid #eadfd7; border-radius: 18px; }
QFrame#surface { background: #f7f4f2; border: 1px solid #eee8e4; border-radius: 11px; }
QFrame#rule { background: #eee8e3; max-height: 1px; }
QLabel#fieldLabel { color: #4a4044; font-weight: 700; font-size: 12px; }
QLineEdit, QComboBox, QSpinBox {
    background: #ffffff; color: #292429; border: 1px solid #dcd5d3;
    border-radius: 9px; padding: 7px 12px; min-height: 25px; selection-background-color: #fae3e3;
    selection-color: #6f1e2b;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid #982a37; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { background: #f0eeec; color: #aaa1a0; }
QComboBox::drop-down { subcontrol-origin: border; subcontrol-position: center right; width: 30px; border: 0; }
QComboBox::down-arrow { image: url("__DOWN__"); width: 15px; height: 15px; }
QSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 30px; border: 0; }
QSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 30px; border: 0; }
QSpinBox::up-arrow { image: url("__UP__"); width: 14px; height: 14px; }
QSpinBox::down-arrow { image: url("__DOWN__"); width: 14px; height: 14px; }
QComboBox QAbstractItemView { background: white; border: 1px solid #e8e3df; padding: 4px; selection-background-color: #fbecea; selection-color: #982a37; outline: 0; }
QPushButton { background: #982a37; color: white; border: 1px solid #982a37; border-radius: 9px; padding: 8px 15px; min-height: 25px; font-weight: 700; }
QPushButton:hover { background: #81212e; border-color: #81212e; }
QPushButton:pressed { background: #69202a; }
QPushButton:focus { border: 2px solid #ce8b90; }
QPushButton[variant="secondary"] { background: white; color: #6e2d38; border: 1px solid #dfcfcd; }
QPushButton[variant="secondary"]:hover { background: #fff2ef; }
QPushButton[variant="danger"] { background: white; border: 1px solid #e1c4c6; color: #a62632; }
QPushButton[variant="danger"]:hover { background: #fff1f0; }
QPushButton:disabled, QPushButton[variant="secondary"]:disabled, QPushButton[variant="danger"]:disabled { background: #eeebea; color: #aaa2a2; border-color: #eeebea; }
QCheckBox { spacing: 9px; color: #4c4347; }
QCheckBox::indicator { width: 17px; height: 17px; border: 1px solid #b9aeb0; border-radius: 4px; background: white; }
QCheckBox::indicator:checked { background: #982a37; border-color: #982a37; image: url("__CHECK__"); }
QCheckBox::indicator:disabled { background: #eee9e8; }
QProgressBar { border: 0; background: #eee8e4; color: #5b4449; border-radius: 6px; height: 11px; text-align: center; }
QProgressBar::chunk { border-radius: 6px; background: #a63b45; }
QTableWidget { background: #ffffff; alternate-background-color: #faf8f6; border: 0; outline: 0; gridline-color: #ede8e4; selection-background-color: #fae9e7; selection-color: #6d2831; }
QTableWidget::item { padding: 7px; border-bottom: 1px solid #f1ece9; }
QHeaderView::section { color: #5b5055; background: #f5f2ee; border: 0; border-bottom: 1px solid #e7e0da; padding: 11px 8px; font-size: 12px; font-weight: 700; }
QTableCornerButton::section { background: #f5f2ee; border: 0; }
QScrollArea { border: 0; background: transparent; }
QScrollBar:vertical { width: 8px; margin: 3px 1px; background: transparent; }
QScrollBar::handle:vertical { background: #d3c7c7; min-height: 24px; border-radius: 3px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical, QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; height: 0; }
QToolTip { background: #251f24; color: white; padding: 6px; border: none; }
"""


def asset(name: str) -> Path:
    return ASSETS / name


def prepare_process_identity():
    """Match the Windows shortcut identity before creating any top-level window."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        set_id = ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID
        set_id.argtypes = [ctypes.c_wchar_p]
        set_id.restype = ctypes.c_long
        return set_id(APP_USER_MODEL_ID) == 0
    except (AttributeError, OSError):
        # The program remains usable if the shell API is unavailable.
        return False


def application_icon():
    """Use the Windows multi-resolution ICO; the PNG is an offline fallback."""
    icon = QIcon(str(asset("app-icon.ico")))
    return icon if not icon.isNull() else QIcon(str(asset("app-icon.png")))


def install_theme(app: QApplication):
    app.setApplicationName("Divarscraper")
    app.setApplicationDisplayName("Divarscraper")
    app.setOrganizationName("WebScraper")
    app.setStyle("Fusion")
    for name in ("Vazirmatn-Regular.ttf", "Vazirmatn-Bold.ttf"):
        path = asset(name)
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    families = QFontDatabase.families()
    app.setFont(QFont("Vazirmatn" if "Vazirmatn" in families else "Segoe UI", 10))
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setWindowIcon(application_icon())
    style = STYLE
    for token, name in (("__CHECK__", "check-white.png"), ("__DOWN__", "arrow-down.png"), ("__UP__", "arrow-up.png")):
        style = style.replace(token, asset(name).as_posix())
    app.setStyleSheet(style)


def label(text="", name="", wrap=False):
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def note(text):
    return label(text, "muted", True)


def card(name="card"):
    frame = QFrame()
    frame.setObjectName(name)
    return frame


def button(text, variant="primary", glyph=None):
    control = QPushButton(text)
    control.setProperty("variant", variant)
    control.setCursor(Qt.CursorShape.PointingHandCursor)
    if glyph:
        control.setIcon(QIcon(str(asset(f"{glyph}-active.png"))))
        control.setIconSize(QSize(18, 18))
    return control


def icon_label(name, size=32):
    widget = QLabel()
    widget.setFixedSize(size, size)
    widget.setPixmap(QPixmap(str(asset(name))).scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return widget


class Cover(QWidget):
    """Cover-crop a packaged photograph at the current widget size."""
    def __init__(self, filename, radius=12, parent=None):
        super().__init__(parent)
        self.pixmap = QPixmap(str(asset(filename)))
        self.radius = radius

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        from PySide6.QtCore import QRectF
        path.addRoundedRect(QRectF(self.rect()), self.radius, self.radius)
        painter.setClipPath(path)
        painter.fillRect(self.rect(), Qt.GlobalColor.white)
        if not self.pixmap.isNull():
            scaled = self.pixmap.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap((self.width() - scaled.width()) // 2, (self.height() - scaled.height()) // 2, scaled)
