"""Branded first-run setup for the locally hosted Windows browser bundle."""
import sys

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QProgressBar, QVBoxLayout

from divarscraper.chrome_runtime import chrome_path, install_chrome
from divarscraper.theme import (Cover, button, icon_label, install_theme, label, note,
                                 asset, application_icon, prepare_process_identity)


class BrowserInstallWorker(QThread):
    progress = Signal(int, str)
    ready = Signal(str)
    failed = Signal(str)

    def run(self):
        try:
            path = install_chrome(self.progress.emit, self.isInterruptionRequested)
        except InterruptedError:
            self.failed.emit("دریافت مرورگر لغو شد.")
        except Exception:
            self.failed.emit("آماده‌سازی انجام نشد. اینترنت، فضای خالی و دسترسی به webscraper.ir را بررسی کنید و دوباره تلاش کنید.")
        else:
            self.ready.emit(str(path))


class BrowserSetupDialog(QDialog):
    """Keep the worker alive until it has cooperatively finished or cancelled."""
    def __init__(self):
        super().__init__()
        self.setObjectName("setup")
        self.setWindowTitle("آماده‌سازی Divarscraper")
        self.setWindowIcon(application_icon())
        self.setMinimumSize(720, 435)
        self.resize(790, 465)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.worker = None
        self.success = False
        self.cancelling = False
        root = QHBoxLayout(self)
        root.setContentsMargins(22, 22, 22, 22)
        root.setSpacing(24)
        copy = QVBoxLayout()
        copy.setSpacing(13)
        brand = QHBoxLayout()
        brand.addWidget(icon_label("app-icon.png", 42))
        brand.addWidget(label("Divarscraper", "sectionTitle"))
        brand.addStretch()
        copy.addLayout(brand)
        copy.addWidget(label("راه‌اندازی اولیه", "eyebrow"))
        copy.addWidget(label("مرورگر اختصاصی را آماده کنیم", "heroTitle", True))
        copy.addWidget(note("مرورگر Chrome فقط یک‌بار از سرور وب‌اسکرپر دریافت و برای اجرای برنامه نصب می‌شود. در اجراهای بعدی نیازی به دریافت دوباره نیست."))
        copy.addWidget(note("منبع دریافت: webscraper.ir · بررسی سلامت فایل با SHA-256"))
        copy.addStretch()
        status_row = QHBoxLayout()
        self.status = label("آماده دریافت مرورگر", "sectionTitle", True)
        status_row.addWidget(self.status, 1)
        self.percent = label("۰٪", "eyebrow")
        status_row.addWidget(self.percent)
        copy.addLayout(status_row)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(12)
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        copy.addWidget(self.progress)
        self.detail = note("برای شروع، دکمه دریافت و نصب را انتخاب کنید.")
        copy.addWidget(self.detail)
        controls = QHBoxLayout()
        self.start = button("دریافت و نصب مرورگر")
        self.start.clicked.connect(self.begin)
        self.cancel = button("انصراف", "secondary")
        self.cancel.clicked.connect(self.reject)
        controls.addWidget(self.start, 2)
        controls.addWidget(self.cancel, 1)
        copy.addLayout(controls)
        root.addLayout(copy, 5)
        image = Cover("setup-cover.jpg", 16)
        image.setMinimumWidth(245)
        root.addWidget(image, 3)

    def begin(self):
        if self.worker is not None:
            return
        self.success = False
        self.cancelling = False
        self.start.setEnabled(False)
        self.cancel.setEnabled(True)
        self.status.setText("در حال اتصال به سرور")
        self.detail.setText("در حال دریافت اطلاعات سلامت بسته مرورگر…")
        self.progress.setRange(0, 0)
        self.percent.setText("…")
        self.worker = BrowserInstallWorker(self)
        self.worker.progress.connect(self.update_progress)
        self.worker.ready.connect(self.mark_ready)
        self.worker.failed.connect(self.mark_failed)
        self.worker.finished.connect(self.finish_worker)
        self.worker.start()

    def update_progress(self, percent, message):
        if self.cancelling:
            return
        self.detail.setText(message)
        self.status.setText("در حال دریافت مرورگر" if percent < 96 else "بررسی و نصب مرورگر")
        self.progress.setRange(0, 0 if percent < 0 else 100)
        if percent >= 0:
            self.progress.setValue(percent)
        self.percent.setText("…" if percent < 0 else f"{percent}٪")

    def mark_ready(self, _path):
        self.success = True
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.percent.setText("100٪")
        self.status.setText("مرورگر آماده است")
        self.detail.setText("در حال باز کردن برنامه…")

    def mark_failed(self, message):
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.percent.setText("۰٪")
        self.status.setText("آماده‌سازی متوقف شد")
        self.detail.setText(message)

    def finish_worker(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.deleteLater()
        if self.cancelling:
            super().reject()
        elif self.success:
            self.accept()
        else:
            self.start.setText("تلاش مجدد")
            self.start.setEnabled(True)
            self.cancel.setEnabled(True)

    def reject(self):
        if self.worker is not None:
            self.cancelling = True
            self.worker.requestInterruption()
            self.cancel.setEnabled(False)
            self.status.setText("در حال توقف")
            self.detail.setText("لطفاً تا پایان عملیات جاری منتظر بمانید…")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


def ensure_chrome(app: QApplication) -> bool:
    if chrome_path():
        return True
    previous = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    try:
        dialog = BrowserSetupDialog()
        return dialog.exec() == QDialog.DialogCode.Accepted and bool(chrome_path())
    finally:
        app.setQuitOnLastWindowClosed(previous)


def package_smoke_test(app: QApplication):
    """Offline check of the actual packaged runtime; never downloads or logs in."""
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from PySide6.QtGui import QFontDatabase, QPixmap
    from playwright.sync_api import sync_playwright
    from divarscraper.__main__ import MainWindow

    for name in ("app-icon.ico", "app-icon.png", "dashboard-cover.jpg",
                 "setup-cover.jpg", "divar-source.png"):
        if not asset(name).is_file() or QPixmap(str(asset(name))).isNull():
            raise RuntimeError(f"Package asset unavailable: {name}")
    if app.windowIcon().isNull() or "Vazirmatn" not in QFontDatabase.families():
        raise RuntimeError("Package branding could not be loaded")
    # Starting the bundled Node/Playwright driver does not start Chromium or
    # access the network; missing driver files still fail the test.
    with sync_playwright() as pw:
        if pw.chromium.name != "chromium":
            raise RuntimeError("Playwright driver unavailable")
        # A round-trip to the driver, without any outgoing HTTP request.
        request_context = pw.request.new_context()
        request_context.dispose()
    with TemporaryDirectory() as directory:
        setup = BrowserSetupDialog()
        window = MainWindow(Path(directory) / "profile")
        if setup.windowIcon().isNull() or window.windowIcon().isNull() or window.pages.count() != 7:
            raise RuntimeError("Packaged GUI smoke test failed")
        window.close()
        setup.close()
    return 0


def main():
    identity_ready = prepare_process_identity()
    app = QApplication.instance() or QApplication(sys.argv)
    install_theme(app)
    if "--package-smoke-test" in sys.argv[1:]:
        if not identity_ready:
            return 2
        return package_smoke_test(app)
    if not ensure_chrome(app):
        return 1
    from divarscraper.__main__ import main as desktop_main
    return desktop_main()


if __name__ == "__main__":
    raise SystemExit(main())
