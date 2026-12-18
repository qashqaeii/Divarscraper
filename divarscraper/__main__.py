"""Native RTL desktop with a single worker and isolated browser profile."""
from pathlib import Path
import shutil
import sys
from threading import Event

from PySide6.QtCore import Qt, QThread, Signal, QLockFile, QUrl, QSize
from PySide6.QtGui import QDesktopServices, QIcon, QBrush, QColor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QFrame, QGridLayout, QScrollArea, QBoxLayout,
    QProgressBar, QPushButton, QSpinBox, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from .browser import (ProviderRestriction, StopRequested, UnrecognizedPage,
                      extract, profile_dir, wait_for_login)
from .listings import MAX_LISTINGS, Listing, export_xlsx, search_url, canonical_listing_url
from .theme import asset, button, card, Cover, icon_label, install_theme, label, note
from . import __version__

PAGES = ["میز کار", "استخراج از دیوار", "نتایج", "تاریخچه", "بازاریابی", "کیف پول", "تنظیمات"]
CITIES = [("تهران", "tehran"), ("شیراز", "shiraz"), ("مشهد", "mashhad"),
          ("اصفهان", "isfahan"), ("کرج", "karaj"), ("تبریز", "tabriz"),
          ("اهواز", "ahvaz"), ("رشت", "rasht"), ("قم", "qom"), ("شهر دیگر", "")]
NAV_ICONS = ["home", "search", "results", "history", "marketing", "wallet", "settings"]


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
            result = ("مرورگر بسته شد یا اجرای آن با خطا مواجه شد. از نسخه نصب‌شده برنامه و آماده بودن مرورگر اطمینان حاصل کنید. نتایج قبلی محفوظ است.")
        self.outcome.emit(result)


def section(text):
    return label(text, "sectionTitle")


def card_layout(frame, padding=18, spacing=12):
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(padding, padding, padding, padding)
    layout.setSpacing(spacing)
    return layout


class MainWindow(QMainWindow):
    def __init__(self, path: Path):
        super().__init__()
        self.path = path
        self.worker = None
        self.rows: list[Listing] = []
        self.setWindowTitle("دیوار اسکرپر | Divarscraper")
        self.setWindowIcon(QIcon(str(asset("app-icon.png"))))
        self.resize(1240, 800)
        self.setMinimumSize(820, 570)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        shell = QWidget(objectName="shell")
        self.setCentralWidget(shell)
        layout = QHBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        sidebar = QWidget(objectName="sidebar")
        self.sidebar = sidebar
        sidebar.setFixedWidth(224)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 24, 16, 16)
        side.setSpacing(15)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        brand.addWidget(icon_label("app-icon.png", 45))
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("دیوار اسکرپر", "brandName"))
        english = label("Divarscraper", "sidebarCaption")
        english.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute)
        names.addWidget(english)
        brand.addLayout(names, 1)
        side.addLayout(brand)
        line = QFrame(objectName="sidebarLine")
        line.setFixedHeight(1)
        side.addWidget(line)
        side.addWidget(label("فضای کاری", "sidebarSection"))
        self.menu = QListWidget(objectName="navigation")
        self.menu.setIconSize(QSize(21, 21))
        self.menu.setSpacing(3)
        self.menu.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for text, glyph in zip(PAGES, NAV_ICONS):
            item = QListWidgetItem(QIcon(str(asset(f"{glyph}-light.png"))), text)
            item.setSizeHint(QSize(150, 43))
            self.menu.addItem(item)
        side.addWidget(self.menu, 1)
        side.addWidget(label("ابزار مستقل • Windows", "sidebarCaption", True))
        side.addWidget(label(f"نسخه {__version__}", "sidebarCaption"))
        layout.addWidget(sidebar)
        work = QWidget()
        work_layout = QVBoxLayout(work)
        work_layout.setContentsMargins(0, 0, 0, 0)
        work_layout.setSpacing(0)
        header = QFrame(objectName="topbar")
        header.setFixedHeight(66)
        top = QHBoxLayout(header)
        top.setContentsMargins(27, 8, 24, 8)
        self.location_label = label(PAGES[0], "sectionTitle")
        top.addWidget(self.location_label)
        top.addStretch()
        top.addWidget(icon_label("divar-source.png", 30))
        top.addWidget(note("منبع آگهی‌ها: دیوار"))
        work_layout.addWidget(header)
        self.pages = QStackedWidget()
        work_layout.addWidget(self.pages, 1)
        layout.addWidget(work, 1)
        self.build_dashboard()
        self.build_search()
        self.build_results()
        self.placeholder("تاریخچه", "تاریخچه دائمی هنوز فعال نیست. پیش از خروج، نتایج این اجرا را به Excel صادر کنید.", "history", "مشاهده نتایج", 2)
        self.placeholder("بازاریابی", "این بخش هنوز متصل نیست. نتایج آگهی‌ها شامل اطلاعات تماس نیستند.", "marketing")
        self.placeholder("کیف پول", "اتصال به وب‌اسکرپر و کسر هزینه هنوز فعال نشده است.", "wallet")
        self.build_settings()
        self.menu.currentRowChanged.connect(self.navigate)
        self.menu.setCurrentRow(0)
        self.refresh_profile_status()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "shortcut_layout"):
            compact = self.width() < 1000
            self.sidebar.setFixedWidth(200 if compact else 224)
            self.shortcut_layout.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
            for i in range(self.menu.count()):
                self.menu.item(i).setSizeHint(QSize(150, 39 if self.height() < 650 else 43))

    def update_city_field(self, *_):
        other = not bool(self.city.currentData())
        self.slug.setVisible(other)
        self.slug_label.setVisible(other)
        self.slug.setEnabled(other and self.worker is None)

    def navigate(self, index):
        if not 0 <= index < len(PAGES):
            return
        self.pages.setCurrentIndex(index)
        self.location_label.setText(PAGES[index])
        for i, glyph in enumerate(NAV_ICONS):
            mode = "active" if i == index else "light"
            self.menu.item(i).setIcon(QIcon(str(asset(f"{glyph}-{mode}.png"))))

    def page(self, heading, subtitle="", scroll=True):
        widget = QWidget(objectName="page")
        content = QVBoxLayout(widget)
        content.setContentsMargins(27, 22, 27, 22)
        content.setSpacing(16)
        heading_box = QVBoxLayout()
        heading_box.setSpacing(3)
        heading_box.addWidget(label(heading, "heading"))
        if subtitle:
            heading_box.addWidget(note(subtitle))
        content.addLayout(heading_box)
        if scroll:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(widget)
            self.pages.addWidget(area)
        else:
            self.pages.addWidget(widget)
        return content

    def placeholder(self, heading, body, glyph, action=None, target=None):
        content = self.page(heading)
        frame = card()
        zero = card_layout(frame, 32, 13)
        zero.addWidget(icon_label(f"{glyph}-active.png", 54), 0, Qt.AlignmentFlag.AlignHCenter)
        title = section("در دسترس نیست")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zero.addWidget(title)
        message = note(body)
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zero.addWidget(message)
        if action is not None:
            action_button = button(action, "secondary")
            action_button.clicked.connect(lambda: self.menu.setCurrentRow(target))
            zero.addWidget(action_button, 0, Qt.AlignmentFlag.AlignHCenter)
        content.addWidget(frame)
        content.addStretch()

    def build_dashboard(self):
        content = self.page("میز کار", "از جست‌وجو تا فایل اکسل، همه در یک فضای کاری.")
        hero = card("hero")
        row = QHBoxLayout(hero)
        row.setContentsMargins(18, 18, 18, 18)
        row.setSpacing(20)
        copy = QVBoxLayout()
        copy.setSpacing(10)
        identity = QHBoxLayout()
        identity.addWidget(icon_label("divar-source.png", 32))
        identity.addWidget(label("جست‌وجوی آگهی‌های دیوار", "eyebrow"))
        identity.addStretch()
        copy.addLayout(identity)
        headline = label("آگهی‌ها را هدفمند\nپیدا و بررسی کنید", "heroTitle", True)
        copy.addWidget(headline)
        copy.addWidget(note("عبارت و شهر موردنظرتان را مشخص کنید، جزئیات عمومی را ببینید و نتایج را در یک فایل منظم ذخیره کنید."))
        go = button("شروع جست‌وجوی جدید")
        go.clicked.connect(lambda: self.menu.setCurrentRow(1))
        copy.addWidget(go, 0, Qt.AlignmentFlag.AlignLeft)
        copy.addStretch()
        row.addLayout(copy, 5)
        image = Cover("dashboard-cover.jpg", 12)
        image.setMinimumSize(190, 218)
        row.addWidget(image, 5)
        content.addWidget(hero)
        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        for glyph, caption, field, initial in (
            ("results", "آگهی‌های این اجرا", "dashboard_count", "۰"),
            ("shield", "پروفایل مرورگر", "dashboard_profile", "ایجاد نشده"),
            ("download", "خروجی", "dashboard_export", "Excel"),
        ):
            frame = card()
            box = card_layout(frame, 15, 7)
            box.addWidget(icon_label(f"{glyph}-active.png", 26))
            box.addWidget(note(caption))
            value = label(initial, "value", True)
            if field == "dashboard_profile":
                value.setStyleSheet("font-size: 15px; font-weight: 700;")
            elif field == "dashboard_export":
                value.setStyleSheet("font-size: 20px; font-weight: 700;")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)
            setattr(self, field, value)
            box.addWidget(value)
            box.addStretch()
            metrics.addWidget(frame, 1)
        content.addLayout(metrics)
        content.addWidget(section("میانبرهای میز کار"))
        shortcuts = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.shortcut_layout = shortcuts
        shortcuts.setSpacing(12)
        for glyph, title, description, target in (
            ("shield", "مدیریت نشست دیوار", "ورود امن در مرورگر اصلی دیوار", 6),
            ("results", "نتایج جست‌وجو", "بازکردن آگهی‌ها و دریافت فایل اکسل", 2),
        ):
            frame = card()
            h = QHBoxLayout(frame)
            h.setContentsMargins(15, 14, 15, 14)
            h.addWidget(icon_label(f"{glyph}-active.png", 34))
            copy = QVBoxLayout()
            copy.setSpacing(2)
            copy.addWidget(section(title))
            copy.addWidget(note(description))
            h.addLayout(copy, 1)
            action = button("باز کردن", "secondary")
            action.clicked.connect(lambda _, page=target: self.menu.setCurrentRow(page))
            h.addWidget(action)
            shortcuts.addWidget(frame, 1)
        content.addLayout(shortcuts)
        content.addStretch()

    def build_search(self):
        content = self.page("استخراج از دیوار", "شهر و عبارت جست‌وجو را انتخاب و روند بررسی آگهی‌ها را دنبال کنید.")
        frame = card()
        formbox = card_layout(frame, 19, 13)
        formbox.addWidget(section("تنظیمات جست‌وجو"))
        self.session_indicator = note("")
        formbox.addWidget(self.session_indicator)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(7)
        self.city = QComboBox()
        for title, slug in CITIES:
            self.city.addItem(title, slug)
        self.slug = QLineEdit()
        self.slug.setPlaceholderText("مانند tehran")
        self.slug.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.slug.setEnabled(False)
        self.city.currentIndexChanged.connect(self.update_city_field)
        self.query = QLineEdit()
        self.query.setPlaceholderText("مثلاً فروش آپارتمان، میز کار یا خدمات تعمیرات")
        self.query.setMaxLength(200)
        self.limit = QSpinBox()
        self.limit.setRange(1, MAX_LISTINGS)
        self.limit.setValue(20)
        grid.addWidget(label("عبارت جست‌وجو", "fieldLabel"), 0, 0, 1, 2)
        grid.addWidget(self.query, 1, 0, 1, 2)
        for column, title, control in ((0, "شهر", self.city), (1, "حداکثر آگهی", self.limit)):
            grid.addWidget(label(title, "fieldLabel"), 2, column)
            grid.addWidget(control, 3, column)
            grid.setColumnStretch(column, 1)
        self.slug_label = label("شناسه شهر دیگر", "fieldLabel")
        grid.addWidget(self.slug_label, 4, 0, 1, 2)
        grid.addWidget(self.slug, 5, 0, 1, 2)
        self.update_city_field()
        formbox.addLayout(grid)
        self.permission = QCheckBox("مجوز لازم را دارم و محدودیت‌های دیوار را رعایت می‌کنم.")
        formbox.addWidget(self.permission)
        formbox.addWidget(note("شماره تماس و اطلاعات خصوصی جمع‌آوری نمی‌شوند."))
        actions = QHBoxLayout()
        self.start = button("شروع بررسی آگهی‌ها")
        self.start.clicked.connect(self.start_search)
        self.stop = button("توقف", "secondary")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.stop_worker)
        actions.addWidget(self.start, 2)
        actions.addWidget(self.stop, 1)
        formbox.addLayout(actions)
        content.addWidget(frame)
        progress_card = card()
        progress = card_layout(progress_card, 19)
        head = QHBoxLayout()
        head.addWidget(section("پیشرفت عملیات"))
        head.addStretch()
        self.progress_value = label("۰٪", "eyebrow")
        head.addWidget(self.progress_value)
        progress.addLayout(head)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(12)
        progress.addWidget(self.bar)
        self.search_status = note("آماده‌اید عبارت دلخواه را جست‌وجو کنید.")
        progress.addWidget(self.search_status)
        results = button("مشاهده نتایج این اجرا", "secondary")
        results.clicked.connect(lambda: self.menu.setCurrentRow(2))
        progress.addWidget(results, 0, Qt.AlignmentFlag.AlignLeft)
        content.addWidget(progress_card)
        content.addStretch()

    def build_results(self):
        content = self.page("نتایج آگهی‌ها", "جزئیات عمومی، لینک آگهی و خروجی قابل استفاده در اکسل.", scroll=False)
        frame = card()
        box = card_layout(frame, 15, 12)
        toolbar = QHBoxLayout()
        self.result_status = label("۰ آگهی", "sectionTitle")
        toolbar.addWidget(self.result_status)
        toolbar.addStretch()
        self.open = button("مشاهده آگهی", "secondary")
        self.open.setEnabled(False)
        self.open.clicked.connect(self.open_selected_listing)
        self.export = button("خروجی Excel")
        self.export.setEnabled(False)
        self.export.clicked.connect(self.save_results)
        toolbar.addWidget(self.open)
        toolbar.addWidget(self.export)
        box.addLayout(toolbar)
        self.result_view = QStackedWidget()
        empty = QWidget()
        empty_box = QVBoxLayout(empty)
        empty_box.addStretch()
        empty_box.addWidget(icon_label("results-active.png", 55), 0, Qt.AlignmentFlag.AlignHCenter)
        title = section("هنوز آگهی‌ای دریافت نشده است")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_box.addWidget(title)
        message = note("با شروع جست‌وجو، نتایج بررسی‌شده در این جدول نمایش داده می‌شوند.")
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_box.addWidget(message)
        action = button("رفتن به جست‌وجو", "secondary")
        action.clicked.connect(lambda: self.menu.setCurrentRow(1))
        empty_box.addWidget(action, 0, Qt.AlignmentFlag.AlignHCenter)
        empty_box.addStretch()
        self.result_view.addWidget(empty)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["عنوان آگهی", "شهر", "قیمت", "ویژگی‌ها", "آگهی"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(47)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for col in (1, 4):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(1, 85)
        self.table.setColumnWidth(4, 78)
        self.table.cellDoubleClicked.connect(self.open_listing)
        self.table.itemSelectionChanged.connect(lambda: self.open.setEnabled(bool(self.table.selectedItems()) and bool(self.rows)))
        self.result_view.addWidget(self.table)
        self.result_view.setCurrentIndex(0)
        box.addWidget(self.result_view, 1)
        content.addWidget(frame, 1)

    def build_settings(self):
        content = self.page("تنظیمات و نشست دیوار", "ورود و نگهداری نشست در مرورگر اختصاصی برنامه.")
        profile = card()
        box = card_layout(profile, 20, 13)
        identity = QHBoxLayout()
        identity.addWidget(icon_label("divar-source.png", 50))
        intro = QVBoxLayout()
        intro.setSpacing(2)
        intro.addWidget(section("حساب دیوار"))
        self.profile_status = note("")
        intro.addWidget(self.profile_status)
        identity.addLayout(intro, 1)
        box.addLayout(identity)
        box.addWidget(note("شماره موبایل و کد پیامک را فقط در صفحه رسمی دیوار وارد کنید. برنامه کد OTP، کوکی یا توکن شما را دریافت یا به سرور منتقل نمی‌کند."))
        self.login = button("ورود / بررسی نشست در مرورگر دیوار")
        self.login.clicked.connect(self.start_login)
        self.done = button("پایان ورود و بستن مرورگر", "secondary")
        self.done.setEnabled(False)
        self.done.clicked.connect(self.finish_login)
        row = QHBoxLayout()
        row.addWidget(self.login, 1)
        row.addWidget(self.done, 1)
        box.addLayout(row)
        self.login_status = note("پروفایل محلی همان کاربر ویندوز حفظ می‌شود، مگر اینکه آن را حذف کنید.")
        box.addWidget(self.login_status)
        content.addWidget(profile)
        safety = card()
        safe_box = card_layout(safety, 20, 10)
        safe_box.addWidget(section("حریم خصوصی و مدیریت پروفایل"))
        safe_box.addWidget(note("حذف پروفایل، اطلاعات محلی این نشست را پاک می‌کند. برای ورود دوباره باید در دیوار احراز هویت کنید."))
        self.forget = button("حذف پروفایل و خروج از نشست محلی", "danger")
        self.forget.clicked.connect(self.forget_profile)
        safe_box.addWidget(self.forget, 0, Qt.AlignmentFlag.AlignLeft)
        content.addWidget(safety)
        content.addStretch()

    def refresh_profile_status(self):
        exists = self.path.is_dir() and any(self.path.iterdir())
        message = "پروفایل محلی وجود دارد؛ اعتبار ورود در خود دیوار بررسی می‌شود." if exists else "هنوز پروفایل مرورگر ایجاد نشده است."
        self.profile_status.setText(message)
        self.session_indicator.setText(message)
        self.dashboard_profile.setText("پروفایل موجود" if exists else "ایجاد نشده")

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
        self.dashboard_count.setText("۰")
        self.result_view.setCurrentIndex(0)
        self.open.setEnabled(False)
        self.progress_value.setText("در حال شروع")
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
            self.progress_value.setText("۰٪")
        self.set_busy(False)
        self.refresh_profile_status()
        if worker:
            worker.deleteLater()

    def on_progress(self, current, total, saved):
        self.bar.setRange(0, total)
        self.bar.setValue(current)
        self.bar.setFormat(f"{current} / {total}")
        self.progress_value.setText(f"{current} / {total}")
        self.search_status.setText(f"{current} از {total} آگهی بررسی شد؛ {saved} نتیجه ذخیره شد.")

    def append_result(self, listing):
        self.rows.append(listing)
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate((listing.title, listing.city, listing.price or "—", listing.features or "—", "مشاهده")):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            if column == 4:
                item.setForeground(QBrush(QColor("#982a37")))
            self.table.setItem(row, column, item)
        self.result_view.setCurrentIndex(1)
        self.result_status.setText(f"{len(self.rows)} آگهی")
        self.dashboard_count.setText(str(len(self.rows)))
        self.export.setEnabled(True)

    def open_selected_listing(self):
        selected = self.table.selectionModel().selectedRows()
        if selected:
            self.open_listing(selected[0].row(), 0)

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
    install_theme(app)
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
