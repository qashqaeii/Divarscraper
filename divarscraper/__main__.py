"""Native RTL desktop with a single worker and isolated browser profile."""
from pathlib import Path
import shutil
import sys
from threading import Event

from PySide6.QtCore import Qt, QThread, Signal, QLockFile, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from .browser import (ProviderRestriction, StopRequested, UnrecognizedPage,
                      extract, profile_dir, wait_for_login)
from .listings import MAX_LISTINGS, Listing, export_xlsx, search_url, canonical_listing_url

PAGES = ["میز کار", "استخراج از دیوار", "نتایج", "تاریخچه", "بازاریابی", "کیف پول", "تنظیمات"]
CITIES = [("تهران", "tehran"), ("شیراز", "shiraz"), ("مشهد", "mashhad"),
          ("اصفهان", "isfahan"), ("کرج", "karaj"), ("تبریز", "tabriz"),
          ("اهواز", "ahvaz"), ("رشت", "rasht"), ("قم", "qom"), ("شهر دیگر", "")]
STYLE = """
QWidget { background: #101827; color: #e8eef8; font-family: 'Vazirmatn', 'Segoe UI'; font-size: 14px; }
QListWidget { background: #172337; border: none; padding: 16px 8px; }
QListWidget::item { padding: 15px; border-radius: 10px; }
QListWidget::item:selected { background: #254569; }
QLabel#heading { font-size: 24px; font-weight: 700; margin-bottom: 12px; }
QLabel#muted { color: #a7b5ca; }
QLineEdit, QComboBox, QSpinBox { background: #1c2b40; padding: 10px; border: 1px solid #33455f; border-radius: 8px; }
QPushButton { padding: 11px 16px; border-radius: 8px; background: #285d85; font-weight: 600; }
QPushButton:hover { background: #3478a5; }
QPushButton:disabled { background: #303e51; color: #98a5b8; }
QTableWidget { background: #162235; alternate-background-color: #1b2b40; gridline-color: #25364b; border: 1px solid #33455f; }
QHeaderView::section { background: #243650; color: #eef4fa; padding: 10px; border: 0; }
QProgressBar { background: #243650; border: none; border-radius: 6px; height: 22px; text-align: center; }
QProgressBar::chunk { background: #31967f; border-radius: 6px; }
"""


class BrowserWorker(QThread):
    notice = Signal(str)
    item = Signal(object)
    progress = Signal(int, int, int)
    outcome = Signal(str)

    def __init__(self, path: Path, mode: str, search=None, parent=None):
        super().__init__(parent)
        self.path, self.mode, self.search = path, mode, search
        self.stop_event, self.login_done = Event(), Event()

    def run(self):
        try:
            if self.mode == "login":
                result = wait_for_login(self.path, self.login_done, self.stop_event, self.notice.emit)
            else:
                city, query, limit = self.search
                result = extract(self.path, city, query, limit, self.stop_event,
                                 self.notice.emit, self.item.emit, self.progress.emit)
        except StopRequested:
            result = "عملیات متوقف شد؛ نتایج دریافت‌شده حفظ شده‌اند."
        except (ProviderRestriction, UnrecognizedPage, ValueError) as exc:
            result = str(exc)
        except Exception:
            # Never include browser exception internals, profile paths or credentials in logs/UI.
            result = ("مرورگر بسته شد یا اجرای آن با خطا مواجه شد. اگر Chromium نصب نیست، "
                      "دستور python -m playwright install chromium را اجرا کنید. نتایج قبلی محفوظ است.")
        self.outcome.emit(result)


def note(text):
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


class MainWindow(QMainWindow):
    def __init__(self, path: Path):
        super().__init__()
        self.path = path
        self.worker = None
        self.rows: list[Listing] = []
        self.setWindowTitle("دیوار اسکرپر | Divarscraper")
        self.resize(1240, 780)
        self.setMinimumSize(820, 560)
        shell = QWidget()
        self.setCentralWidget(shell)
        layout = QHBoxLayout(shell)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(22)
        self.menu = QListWidget()
        self.menu.setFixedWidth(212)
        self.menu.addItems(PAGES)
        self.pages = QStackedWidget()
        self.menu.currentRowChanged.connect(self.pages.setCurrentIndex)
        layout.addWidget(self.menu)
        layout.addWidget(self.pages, 1)
        self.build_dashboard()
        self.build_search()
        self.build_results()
        self.placeholder("تاریخچه", "ذخیره تاریخچه بین اجراها هنوز پیاده‌سازی نشده است. پیش از خروج، نتایج را به Excel صادر کنید.")
        self.placeholder("بازاریابی", "این بخش هنوز متصل نیست. نتایج آگهی‌ها شامل اطلاعات تماس نیستند.")
        self.placeholder("کیف پول", "اتصال به وب‌اسکرپر و کسر هزینه هنوز فعال نشده است.")
        self.build_settings()
        self.setStyleSheet(STYLE)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.menu.setCurrentRow(0)
        self.refresh_profile_status()

    def page(self, heading):
        widget = QWidget()
        content = QVBoxLayout(widget)
        content.setContentsMargins(16, 20, 16, 16)
        content.setSpacing(14)
        title = QLabel(heading)
        title.setObjectName("heading")
        content.addWidget(title)
        self.pages.addWidget(widget)
        return content

    def placeholder(self, heading, body):
        content = self.page(heading)
        content.addWidget(note(body))
        content.addStretch()

    def build_dashboard(self):
        content = self.page("میز کار")
        content.addWidget(note("جست‌وجوی آگهی‌ها، بررسی جزئیات عمومی و دریافت فایل اکسل."))
        go = QPushButton("استخراج از دیوار")
        go.clicked.connect(lambda: self.menu.setCurrentRow(1))
        content.addWidget(go)
        settings = QPushButton("مدیریت نشست دیوار")
        settings.clicked.connect(lambda: self.menu.setCurrentRow(6))
        content.addWidget(settings)
        content.addStretch()

    def build_search(self):
        content = self.page("استخراج از دیوار")
        self.session_indicator = note("")
        content.addWidget(self.session_indicator)
        form = QFormLayout()
        form.setSpacing(14)
        self.city = QComboBox()
        for title, slug in CITIES:
            self.city.addItem(title, slug)
        self.slug = QLineEdit()
        self.slug.setPlaceholderText("شناسه شهر در دیوار، مانند tehran")
        self.slug.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.slug.setEnabled(False)
        self.city.currentIndexChanged.connect(lambda _: self.slug.setEnabled(not bool(self.city.currentData())))
        self.query = QLineEdit()
        self.query.setPlaceholderText("مثلاً فروش آپارتمان، میز کار یا خدمات تعمیرات")
        self.query.setMaxLength(200)
        self.limit = QSpinBox()
        self.limit.setRange(1, MAX_LISTINGS)
        self.limit.setValue(20)
        form.addRow("شهر", self.city)
        form.addRow("شناسه شهر دیگر", self.slug)
        form.addRow("عبارت جست‌وجو", self.query)
        form.addRow("حداکثر آگهی", self.limit)
        content.addLayout(form)
        self.permission = QCheckBox("برای بررسی خودکار این آگهی‌ها مجوز لازم را دارم و محدودیت‌های دیوار را رعایت می‌کنم.")
        content.addWidget(self.permission)
        content.addWidget(note("صفحات به ترتیب در مرورگر قابل مشاهده باز می‌شوند؛ شماره تماس، مشخصات حساب و اطلاعات خصوصی جمع‌آوری نمی‌شوند."))
        actions = QHBoxLayout()
        self.start = QPushButton("شروع بررسی")
        self.start.clicked.connect(self.start_search)
        self.stop = QPushButton("توقف")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.stop_worker)
        actions.addWidget(self.start)
        actions.addWidget(self.stop)
        content.addLayout(actions)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        content.addWidget(self.bar)
        self.search_status = note("آماده‌اید عبارت دلخواه را جست‌وجو کنید.")
        content.addWidget(self.search_status)
        content.addStretch()

    def build_results(self):
        content = self.page("نتایج آگهی‌ها")
        self.result_status = note("۰ آگهی")
        content.addWidget(self.result_status)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["عنوان آگهی", "شهر جست‌وجو", "قیمت", "ویژگی‌ها", "آگهی"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.cellDoubleClicked.connect(self.open_listing)
        content.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.export = QPushButton("خروجی Excel")
        self.export.setEnabled(False)
        self.export.clicked.connect(self.save_results)
        self.open = QPushButton("مشاهده آگهی انتخابی")
        self.open.clicked.connect(lambda: self.open_listing(self.table.currentRow(), 0))
        actions.addWidget(self.export)
        actions.addWidget(self.open)
        content.addLayout(actions)

    def build_settings(self):
        content = self.page("نشست دیوار")
        self.profile_status = note("")
        content.addWidget(self.profile_status)
        content.addWidget(note("شماره موبایل و کد پیامک را فقط در صفحه رسمی دیوار وارد کنید. برنامه کد OTP، کوکی یا توکن شما را دریافت یا به سرور منتقل نمی‌کند. مرورگر اختصاصی برنامه نشست را در پروفایل محلی همان کاربر ویندوز نگه می‌دارد."))
        self.login = QPushButton("ورود / بررسی نشست در مرورگر دیوار")
        self.login.clicked.connect(self.start_login)
        self.done = QPushButton("پایان ورود و بستن مرورگر")
        self.done.setEnabled(False)
        self.done.clicked.connect(self.finish_login)
        self.forget = QPushButton("حذف پروفایل و خروج از نشست محلی")
        self.forget.clicked.connect(self.forget_profile)
        self.login_status = note("برای استفاده مجدد از نشست، نیازی به ورود مجدد نیست مگر آنکه دیوار درخواست کند.")
        for widget in (self.login, self.done, self.forget, self.login_status):
            content.addWidget(widget)
        content.addStretch()

    def refresh_profile_status(self):
        exists = self.path.is_dir() and any(self.path.iterdir())
        message = "پروفایل محلی وجود دارد؛ اعتبار ورود در خود دیوار بررسی می‌شود." if exists else "هنوز پروفایل مرورگر ایجاد نشده است."
        self.profile_status.setText(message)
        self.session_indicator.setText(message)

    def set_busy(self, busy, mode=None):
        for widget in (self.start, self.login, self.forget, self.city, self.query, self.limit, self.permission):
            widget.setEnabled(not busy)
        self.slug.setEnabled(not busy and not bool(self.city.currentData()))
        self.stop.setEnabled(busy and mode == "search")
        self.done.setEnabled(busy and mode == "login")

    def launch(self, mode, search=None):
        if self.worker is not None:
            return
        self.set_busy(True, mode)
        self.worker = BrowserWorker(self.path, mode, search, self)
        status = self.login_status if mode == "login" else self.search_status
        self.worker.notice.connect(status.setText)
        self.worker.outcome.connect(status.setText)
        self.worker.item.connect(self.append_result)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()

    def start_login(self):
        self.login_status.setText("در حال باز کردن مرورگر اختصاصی…")
        self.launch("login")

    def finish_login(self):
        if self.worker and self.worker.mode == "login":
            self.worker.login_done.set()
            self.done.setEnabled(False)

    def start_search(self):
        if self.worker:
            return
        if not self.permission.isChecked():
            QMessageBox.warning(self, "تأیید مجوز", "ابتدا رعایت محدودیت‌های دیوار و داشتن مجوز لازم را تأیید کنید.")
            return
        city = self.city.currentData() or self.slug.text().strip()
        query = self.query.text()
        try:
            search_url(city, query)
        except ValueError as exc:
            QMessageBox.warning(self, "ورودی نامعتبر", str(exc))
            return
        if self.rows and QMessageBox.question(self, "جست‌وجوی جدید", "نتایج فعلی در جدول جایگزین می‌شوند. ادامه می‌دهید؟") != QMessageBox.StandardButton.Yes:
            return
        self.rows.clear()
        self.table.setRowCount(0)
        self.export.setEnabled(False)
        self.result_status.setText("۰ آگهی")
        self.bar.setFormat("%p%")
        self.bar.setRange(0, 0)
        self.search_status.setText("در حال باز کردن نتایج جست‌وجو…")
        self.launch("search", (city, query, self.limit.value()))

    def stop_worker(self):
        if self.worker:
            self.worker.stop_event.set()
            self.stop.setEnabled(False)
            self.done.setEnabled(False)

    def worker_finished(self):
        worker, self.worker = self.worker, None
        if self.bar.maximum() == 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(0)
        self.set_busy(False)
        self.refresh_profile_status()
        if worker:
            worker.deleteLater()

    def on_progress(self, current, total, saved):
        self.bar.setRange(0, total)
        self.bar.setValue(current)
        self.bar.setFormat(f"{current} / {total}")
        self.search_status.setText(f"{current} از {total} آگهی بررسی شد؛ {saved} نتیجه ذخیره شد.")

    def append_result(self, listing):
        self.rows.append(listing)
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate((listing.title, listing.city, listing.price or "—", listing.features or "—", "مشاهده")):
            self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.resizeRowToContents(row)
        self.result_status.setText(f"{len(self.rows)} آگهی")
        self.export.setEnabled(True)

    def open_listing(self, row, _column):
        if 0 <= row < len(self.rows):
            url = canonical_listing_url(self.rows[row].url)
            if url:
                QDesktopServices.openUrl(QUrl(url))

    def save_results(self):
        path, _ = QFileDialog.getSaveFileName(self, "ذخیره فایل اکسل", "divar-listings.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            export_xlsx(list(self.rows), path)
            QMessageBox.information(self, "خروجی", "فایل اکسل ذخیره شد.")
        except OSError:
            QMessageBox.warning(self, "خطای ذخیره", "دسترسی نوشتن فایل را بررسی کنید.")

    def forget_profile(self):
        if self.worker:
            return
        if QMessageBox.question(self, "حذف نشست", "پروفایل اختصاصی این برنامه حذف می‌شود و برای ورود باید دوباره در دیوار احراز هویت کنید. ادامه می‌دهید؟") != QMessageBox.StandardButton.Yes:
            return
        try:
            if self.path.is_dir():
                shutil.rmtree(self.path)
            self.refresh_profile_status()
            self.login_status.setText("پروفایل محلی حذف شد. برای ابطال همه نشست‌ها از خود دیوار استفاده کنید.")
        except OSError:
            QMessageBox.warning(self, "خطا", "بستن مرورگر و تلاش مجدد برای حذف پروفایل لازم است.")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.stop_worker()
            self.search_status.setText("در حال توقف… پس از بسته شدن مرورگر دوباره خارج شوید.")
            self.login_status.setText("در حال توقف… پس از بسته شدن مرورگر دوباره خارج شوید.")
            event.ignore()
            return
        event.accept()


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    path = profile_dir()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = QLockFile(str(path.parent / "desktop.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.warning(None, "برنامه در حال اجراست", "برای جلوگیری از تداخل نشست، فقط یک نسخه از برنامه را باز کنید.")
        return 1
    try:
        window = MainWindow(path)
        window.show()
        return app.exec()
    finally:
        lock.unlock()

if __name__ == "__main__":
    raise SystemExit(main())
