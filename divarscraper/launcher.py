"""Frozen Windows entry point: use Chrome bundled on the webscraper server."""
import sys

from PySide6.QtCore import QEventLoop, QThread, Qt, Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from divarscraper.chrome_runtime import chrome_path, install_chrome


class BrowserInstallWorker(QThread):
    progress = Signal(int, str)
    ready = Signal(str)
    failed = Signal(str)

    def run(self):
        try:
            path = install_chrome(self.progress.emit, self.isInterruptionRequested)
        except InterruptedError:
            self.failed.emit("دریافت مرورگر لغو شد.")
        except Exception as exc:
            self.failed.emit("نصب مرورگر انجام نشد. اینترنت، فضای خالی و نشانی سرور را بررسی کنید. "
                             + str(exc).splitlines()[0][:150])
        else:
            self.ready.emit(str(path))


def ensure_chrome(app: QApplication) -> bool:
    if chrome_path():
        return True
    answer = QMessageBox.question(
        None, "آماده‌سازی مرورگر دیوار",
        "برای اجرای Divarscraper مرورگر Chrome لازم است. "
        "فایل مرورگر از سرور webscraper.ir فقط یک بار دریافت می‌شود.\n\n"
        "دانلود و نصب انجام شود؟",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.Yes,
    )
    if answer != QMessageBox.StandardButton.Yes:
        return False

    dialog = QProgressDialog("در حال آماده‌سازی مرورگر…", "انصراف", 0, 100)
    dialog.setWindowTitle("دریافت مرورگر Divarscraper")
    dialog.setMinimumDuration(0)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)
    dialog.setMinimumWidth(420)
    completed = []
    failures = []
    worker = BrowserInstallWorker()
    worker.progress.connect(lambda percent, message: (
        dialog.setLabelText(message), dialog.setRange(0, 0) if percent < 0
        else dialog.setRange(0, 100), dialog.setValue(max(0, percent))
    ))
    worker.ready.connect(completed.append)
    worker.failed.connect(failures.append)
    dialog.canceled.connect(worker.requestInterruption)
    event_loop = QEventLoop()
    worker.finished.connect(event_loop.quit)
    app.setQuitOnLastWindowClosed(False)
    dialog.show()
    worker.start()
    event_loop.exec()
    worker.wait()
    dialog.close()
    app.setQuitOnLastWindowClosed(True)

    if not completed:
        QMessageBox.warning(None, "خطا در نصب مرورگر",
                            failures[-1] if failures else "مرورگر نصب نشد.")
        return False
    return True


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    if not ensure_chrome(app):
        return 1
    from divarscraper.__main__ import main as desktop_main
    return desktop_main()


if __name__ == "__main__":
    raise SystemExit(main())
