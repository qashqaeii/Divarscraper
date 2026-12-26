"""Native RTL desktop with a single worker and isolated browser profile."""
from pathlib import Path
from datetime import datetime
import time
import json
import sys
from threading import Event

from PySide6.QtCore import QCalendar, QDate, Qt, QThread, Signal, QLockFile, QUrl, QSize, QTimer, QItemSelectionModel, Slot
from PySide6.QtGui import QDesktopServices, QIcon, QBrush, QColor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QFrame, QGridLayout, QScrollArea, QBoxLayout,
    QProgressBar, QPushButton, QSpinBox, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from .browser import (ProviderRestriction, StopRequested, UnrecognizedPage,
                      extract, profile_dir, open_account_browser)
from .contacts import SessionRotation, fetch_listing_contact
from .listings import (MAX_LISTINGS, CONTACT_STATUS, Listing, export_xlsx, search_url,
                       canonical_listing_url, validate_results_url)
from .theme import asset, button, card, Cover, icon_label, install_theme, label, note, application_icon, prepare_process_identity
from .session_vault import SessionVault, VaultError
from .login_dialog import LoginDialog, CheckDialog, AuthThrottle
from .divar_auth import AuthError, DivarAuthClient
from . import __version__
from .wallet_page import WalletPanel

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
    session_updated = Signal(object)
    session_confirmed = Signal(object)
    session_error = Signal(object)

    def __init__(self, path: Path, search, session_record=None, parent=None, sessions=None):
        super().__init__(parent)
        self.path, self.search, self.session_record = path, search, session_record
        self.sessions = list(sessions or [])
        self.stop_event = Event()

    def _refresh_session(self, session):
        client = DivarAuthClient()
        try:
            fresh = client.ensure_fresh_session(session)
        finally:
            client.close()
        self.session_confirmed.emit(fresh)
        return fresh
    def run(self):
        session = None
        try:
            record = self.session_record
            session = record.session if record else None
            if session is not None and not session.has_usable_access():
                if self.stop_event.is_set():
                    raise StopRequested()
                self.notice.emit("در حال تمدید نشست انتخاب‌شده…")
                session = self._refresh_session(session)
            if self.stop_event.is_set():
                raise StopRequested()
            if self.search is None:
                if record is None:
                    raise ValueError("نشست انتخاب‌شده پیدا نشد.")
                result = open_account_browser(self.path, session, self.stop_event,
                                              self.notice.emit, self.session_updated.emit)
            else:
                city, query, limit = self.search[:3]
                url_options = {"results_url": self.search[3]} if len(self.search) == 4 else {}
                contact_lookup = None
                if self.sessions:
                    ring = SessionRotation(self.sessions, refresh=self._refresh_session,
                                           on_session=self.session_updated.emit,
                                           on_auth_error=self.session_error.emit)
                    def contact_lookup(token, ring=ring):
                        found, used = fetch_listing_contact(
                            ring, token, stop=self.stop_event, notify=self.notice.emit)
                        return found.phone, found.status, used.phone if used else ""
                result = extract(self.path, city, query, limit, self.stop_event,
                                 self.notice.emit, self.item.emit, self.progress.emit,
                                 session=session,
                                 on_session=self.session_updated.emit if record else None,
                                 contact_lookup=contact_lookup, **url_options)
        except StopRequested:
            result = ("مرورگر بسته شد؛ نشست محلی محفوظ است." if self.search is None
                      else "عملیات متوقف شد؛ نتایج دریافت‌شده حفظ شده‌اند.")
        except AuthError as exc:
            if session is not None and not getattr(exc, "phone", None):
                exc.phone = session.phone
            self.session_error.emit(exc)
            result = str(exc)
        except (ProviderRestriction, UnrecognizedPage, ValueError) as exc:
            result = str(exc)
        except FileNotFoundError as exc:
            result = str(exc)
        except Exception:
            result = ("باز کردن مرورگر ممکن نشد؛ نشست ذخیره‌شده محفوظ است."
                      if self.search is None else "اجرای مرورگر با خطا مواجه شد. نتایج قبلی محفوظ است.")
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
        self.vault = SessionVault(path.parent / "divar-sessions.vault")
        self.auth_throttle = AuthThrottle()
        self.worker = None
        self.closing = False
        self.rows: list[Listing] = []
        self.setWindowTitle("دیوار اسکرپر | Divarscraper")
        self.setWindowIcon(application_icon())
        self.resize(1280, 820)
        self.setMinimumSize(820, 570)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        shell = QWidget(objectName="shell")
        self.setCentralWidget(shell)
        layout = QHBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        sidebar = QWidget(objectName="sidebar")
        self.sidebar = sidebar
        sidebar.setFixedWidth(206)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 18, 12, 12)
        side.setSpacing(10)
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
            item.setSizeHint(QSize(150, 39))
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
        header.setFixedHeight(58)
        top = QHBoxLayout(header)
        top.setContentsMargins(20, 6, 18, 6)
        self.location_label = label(PAGES[0], "sectionTitle")
        top.addWidget(self.location_label)
        top.addStretch()
        self.webscraper_indicator = label("●", "fieldLabel")
        self.webscraper_indicator.setStyleSheet("color: #9CA3AF; font-size: 15px;")
        top.addWidget(self.webscraper_indicator)
        self.webscraper_account = note("وب‌اسکرپر • متصل نیست")
        top.addWidget(self.webscraper_account)
        self.webscraper_balance = label("— تومان", "fieldLabel")
        top.addWidget(self.webscraper_balance)
        self.webscraper_login = button("ورود به حساب", "secondary")
        self.webscraper_login.clicked.connect(self.open_webscraper_account)
        top.addWidget(self.webscraper_login)
        top.addSpacing(12)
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
        self.placeholder("بازاریابی", "این بخش هنوز متصل نیست. شماره‌های همین اجرا در نتایج و فایل Excel هستند.", "marketing")
        wallet_content = self.page("کیف پول", "موجودی و تراکنش‌های حساب وب‌اسکرپر.", scroll=False)
        self.wallet_panel = WalletPanel(path.parent / "webscraper-wallet.vault")
        wallet_content.addWidget(self.wallet_panel, 1)
        self.wallet_panel.account_changed.connect(self.update_webscraper_header)
        self.update_webscraper_header(False, "", "—")
        if self.wallet_panel.client.token:
            QTimer.singleShot(0, self.wallet_panel.refresh)
        self.build_settings()
        self.menu.currentRowChanged.connect(self.navigate)
        self.menu.setCurrentRow(0)
        self.refresh_profile_status()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "shortcut_layout"):
            compact = self.width() < 1000
            self.sidebar.setFixedWidth(192 if compact else 206)
            self.shortcut_layout.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
            for i in range(self.menu.count()):
                self.menu.item(i).setSizeHint(QSize(150, 36 if self.height() < 650 else 39))

    def update_province_field(self, *_):
        self.city.blockSignals(True)
        self.city.clear()
        for ident, title, parent, level in self.places:
            if level == 2 and parent == self.province.currentData():
                self.city.addItem(title, ident)
        self.city.blockSignals(False)
        self.update_city_field()

    def update_city_field(self, *_):
        self.region.clear()
        self.region.addItem("تمام مناطق", None)
        for ident, title, parent, level in self.places:
            if level == 3 and parent == self.city.currentData():
                self.region.addItem(title, ident)
        self.region.setEnabled(self.region.count() > 1 and self.worker is None)
        known_slug = dict(CITIES).get(self.city.currentText(), "")
        self.slug.setText(known_slug)
        # Only ask for a manual Divar city slug when the selected city is unknown.
        needs_manual_slug = not bool(known_slug)
        self.slug.setVisible(needs_manual_slug)
        self.slug_label.setVisible(needs_manual_slug)
        self.slug.setEnabled(needs_manual_slug and self.worker is None)
        return


    def update_webscraper_header(self, connected, account, balance):
        self.webscraper_indicator.setStyleSheet(
            "color: #24836A; font-size: 15px;" if connected
            else "color: #9CA3AF; font-size: 15px;")
        self.webscraper_account.setText(
            account.removeprefix("متصل به حساب: ").split(" • ")[0]
            if connected else "وب‌اسکرپر • متصل نیست")
        self.webscraper_balance.setText(f"{balance} تومان" if connected else "— تومان")
        self.webscraper_login.setText("کیف پول" if connected else "ورود به حساب")

    def open_webscraper_account(self):
        if self.wallet_panel.client.token:
            self.menu.setCurrentRow(5)
        else:
            self.wallet_panel.open_login()

    def navigate(self, index):
        if not 0 <= index < len(PAGES):
            return
        self.pages.setCurrentIndex(index)
        self.location_label.setText(PAGES[index])
        if index == 5:
            self.wallet_panel.refresh()
        for i, glyph in enumerate(NAV_ICONS):
            mode = "active" if i == index else "light"
            self.menu.item(i).setIcon(QIcon(str(asset(f"{glyph}-{mode}.png"))))

    def page(self, heading, subtitle="", scroll=True):
        widget = QWidget(objectName="page")
        content = QVBoxLayout(widget)
        content.setContentsMargins(20, 15, 20, 16)
        content.setSpacing(11)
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
        row.setContentsMargins(16, 14, 16, 14)
        row.setSpacing(14)
        copy = QVBoxLayout()
        copy.setSpacing(6)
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
        image.setMinimumSize(160, 160)
        image.setMaximumHeight(180)
        row.addWidget(image, 5)
        content.addWidget(hero)
        metrics = QHBoxLayout()
        metrics.setSpacing(9)
        for glyph, caption, field, initial in (
            ("results", "آگهی‌های این اجرا", "dashboard_count", "۰"),
            ("shield", "حساب دیوار", "dashboard_profile", "متصل نیست"),
            ("download", "خروجی", "dashboard_export", "Excel"),
        ):
            frame = card()
            box = card_layout(frame, 12, 5)
            box.addWidget(icon_label(f"{glyph}-active.png", 21))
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
        shortcuts.setSpacing(9)
        for glyph, title, description, target in (
            ("shield", "مدیریت نشست دیوار", "ورود با شماره و کد تأیید", 6),
            ("results", "نتایج جست‌وجو", "بازکردن آگهی‌ها و دریافت فایل اکسل", 2),
            ("wallet", "حساب و کیف پول وب‌اسکرپر", "ورود مستقیم، مشاهده موجودی و افزایش اعتبار", 5),
        ):
            frame = card()
            h = QHBoxLayout(frame)
            h.setContentsMargins(11, 10, 11, 10)
            h.addWidget(icon_label(f"{glyph}-active.png", 24))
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
        formbox = card_layout(frame, 14, 9)
        form_header = QHBoxLayout()
        form_header.addWidget(section("تنظیمات جست‌وجو"))
        form_header.addStretch(1)
        self.session_indicator = note("")
        self.session_indicator.setMaximumWidth(360)
        self.session_indicator.setWordWrap(True)
        form_header.addWidget(self.session_indicator)
        formbox.addLayout(form_header)
        self.search_mode = QComboBox()
        self.search_mode.addItem("جست‌وجو با عبارت", "query")
        self.search_mode.addItem("جست‌وجو با لینک", "url")
        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        mode_row.addWidget(label("نوع جست‌وجو", "fieldLabel"))
        self.search_mode.setFixedWidth(190)
        mode_row.addWidget(self.search_mode)
        mode_row.addStretch(1)
        formbox.addLayout(mode_row)
        self.url_label = label("لینک صفحه نتایج دیوار", "fieldLabel")
        self.results_url = QLineEdit()
        self.results_url.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.results_url.setPlaceholderText("https://divar.ir/s/tehran/...")
        formbox.addWidget(self.url_label)
        formbox.addWidget(self.results_url)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        self.places = json.loads(asset("places.json").read_text(encoding="utf-8"))["rows"]
        self.province = QComboBox()
        self.city = QComboBox()
        self.region = QComboBox()
        for ident, title, parent, level in self.places:
            if level == 1:
                self.province.addItem(title, ident)
        self.province.setCurrentIndex(self.province.findText("تهران"))
        self.province.currentIndexChanged.connect(self.update_province_field)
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
        query_label = label("عبارت جست‌وجو", "fieldLabel")
        self.query_widgets = [query_label, self.query, self.province, self.city, self.region]
        grid.addWidget(query_label, 0, 0, 1, 4)
        grid.addWidget(self.query, 1, 0, 1, 4)
        for column, title, control in ((0, "استان", self.province), (1, "شهر", self.city)):
            field_label = label(title, "fieldLabel")
            self.query_widgets.append(field_label)
            grid.addWidget(field_label, 2, column)
            grid.addWidget(control, 3, column)
            grid.setColumnStretch(column, 1)
        region_label = label("منطقه (عبارت تکمیلی جست‌وجو)", "fieldLabel")
        self.query_widgets.append(region_label)
        grid.addWidget(region_label, 2, 2)
        grid.addWidget(self.region, 3, 2)
        grid.addWidget(label("حداکثر آگهی", "fieldLabel"), 2, 3)
        grid.addWidget(self.limit, 3, 3)
        grid.setColumnStretch(2, 1)
        grid.setColumnStretch(3, 1)
        grid.setContentsMargins(0, 0, 0, 0)
        self.slug_label = label("شناسه شهر در دیوار (لاتین)", "fieldLabel")
        grid.addWidget(self.slug_label, 4, 0, 1, 2)
        grid.addWidget(self.slug, 5, 0, 1, 2)
        self.update_province_field()
        formbox.addLayout(grid)
        self.permission = QCheckBox("مجوز لازم را دارم و محدودیت‌های دیوار را رعایت می‌کنم.")
        options_row = QHBoxLayout()
        options_row.setSpacing(16)
        options_row.addWidget(self.permission)
        self.fetch_phones = QCheckBox("استخراج شماره تماس با گردش نشست‌ها")
        self.fetch_phones.setChecked(True)
        options_row.addWidget(self.fetch_phones)
        options_row.addStretch()
        formbox.addLayout(options_row)
        contact_help = "جزئیات عمومی از صفحه آگهی خوانده می‌شود. شماره فقط با نشست خودتان گرفته می‌شود. اگر چند نشست سالم باشد، هر آگهی با نشست بعدی درخواست می‌شود و نشستی که کپچا یا محدودیت بخورد تا پایان همین اجرا کنار گذاشته می‌شود."
        self.contact_note = note("راهنما: جزئیات عمومی آگهی و وضعیت نشست‌های متصل بررسی می‌شوند.")
        self.contact_note.setToolTip(contact_help)
        formbox.addWidget(self.contact_note)
        self.url_note = note("در این حالت فقط اطلاعات عمومی آگهی‌ها بررسی می‌شود.")
        formbox.addWidget(self.url_note)
        self.search_mode.currentIndexChanged.connect(self.update_search_mode)
        self.update_search_mode()
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.start = button("شروع بررسی آگهی‌ها")
        self.start.clicked.connect(self.start_search)
        self.stop = button("توقف", "secondary")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.stop_worker)
        actions.addStretch(1)
        actions.addWidget(self.stop)
        actions.addWidget(self.start)
        formbox.addLayout(actions)
        content.addWidget(frame)
        progress_card = card()
        progress = card_layout(progress_card, 14, 8)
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
        self.bar.setFixedHeight(7)
        progress.addWidget(self.bar)
        self.search_status = note("آماده‌اید عبارت دلخواه را جست‌وجو کنید.")
        results = button("مشاهده نتایج این اجرا", "secondary")
        results.clicked.connect(lambda: self.menu.setCurrentRow(2))
        progress_actions = QHBoxLayout()
        progress_actions.addWidget(self.search_status, 1)
        progress_actions.addWidget(results)
        progress.addLayout(progress_actions)
        content.addWidget(progress_card)
        content.addStretch()

    def update_search_mode(self, *_):
        url_mode = self.search_mode.currentData() == "url"
        for widget in self.query_widgets:
            widget.setVisible(not url_mode)
        manual_slug = not url_mode and not dict(CITIES).get(self.city.currentText(), "")
        self.slug.setVisible(manual_slug)
        self.slug_label.setVisible(manual_slug)
        self.slug.setEnabled(manual_slug and self.worker is None)
        self.url_label.setVisible(url_mode)
        self.results_url.setVisible(url_mode)
        self.fetch_phones.setVisible(True)
        self.contact_note.setVisible(True)

    def build_results(self):
        content = self.page("نتایج آگهی‌ها", "جزئیات عمومی، لینک آگهی و خروجی قابل استفاده در اکسل.", scroll=False)
        frame = card()
        box = card_layout(frame, 12, 8)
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
        self.export_json = button("خروجی JSON")
        self.export_json.setEnabled(False)
        self.export_json.clicked.connect(self.save_json_results)
        toolbar.addWidget(self.export_json)
        box.addLayout(toolbar)
        self.result_view = QStackedWidget()
        empty = QWidget()
        empty_box = QVBoxLayout(empty)
        empty_box.addStretch()
        empty_box.addWidget(icon_label("results-active.png", 38), 0, Qt.AlignmentFlag.AlignHCenter)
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
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["عنوان آگهی", "شهر", "شماره تماس", "شماره حساب استخراج‌کننده", "تاریخ استخراج", "ساعت استخراج"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4, 5):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(1, 110)
        self.table.setColumnWidth(2, 155)
        self.table.setColumnWidth(3, 195)
        self.table.setColumnWidth(4, 120)
        self.table.setColumnWidth(5, 105)
        self.table.horizontalHeader().setMinimumSectionSize(65)
        self.table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.table.cellDoubleClicked.connect(self.open_listing)
        self.table.itemSelectionChanged.connect(lambda: self.open.setEnabled(bool(self.table.selectedItems()) and bool(self.rows)))
        self.result_view.addWidget(self.table)
        self.result_view.setCurrentIndex(0)
        box.addWidget(self.result_view, 1)
        content.addWidget(frame, 1)

    def build_settings(self):
        content = self.page("تنظیمات و نشست دیوار", "مدیریت حساب‌های متصل، ورود با پیامک و بررسی اعتبار نشست.")
        frame = card()
        box = card_layout(frame, 14, 9)
        identity = QHBoxLayout()
        identity.addWidget(icon_label("divar-source.png", 34))
        intro = QVBoxLayout()
        intro.setSpacing(2)
        intro.addWidget(section("نشست‌های حساب دیوار"))
        self.profile_status = note("")
        intro.addWidget(self.profile_status)
        identity.addLayout(intro, 1)
        self.login = button("افزودن حساب +")
        self.login.clicked.connect(self.start_login)
        identity.addWidget(self.login)
        box.addLayout(identity)
        self.sessions_table = QTableWidget(0, 4)
        self.sessions_table.setHorizontalHeaderLabels(["شماره موبایل", "شناسه نشست", "آخرین تأیید", "وضعیت"])
        self.sessions_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sessions_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sessions_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.sessions_table.setAlternatingRowColors(True)
        self.sessions_table.setShowGrid(False)
        self.sessions_table.verticalHeader().hide()
        self.sessions_table.verticalHeader().setDefaultSectionSize(36)
        self.sessions_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.sessions_table.setMinimumHeight(155)
        self.sessions_table.setMaximumHeight(240)
        self.sessions_table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.sessions_table.itemSelectionChanged.connect(self.session_actions)
        box.addWidget(self.sessions_table)
        self.session_empty = note("هنوز حسابی ثبت نشده است؛ «افزودن حساب» را انتخاب کنید.")
        box.addWidget(self.session_empty)
        actions = QHBoxLayout()
        self.open_divar = button("باز کردن دیوار")
        self.open_divar.clicked.connect(self.toggle_account_browser)
        self.use_session = button("انتخاب حساب", "secondary")
        self.use_session.clicked.connect(self.activate_session)
        self.check_session = button("بررسی نشست", "secondary")
        self.check_session.clicked.connect(self.verify_session)
        self.relogin = button("ورود مجدد", "secondary")
        self.relogin.clicked.connect(self.reconnect_session)
        self.forget = button("حذف نشست", "danger")
        self.forget.clicked.connect(self.forget_profile)
        for widget in (self.open_divar, self.use_session, self.check_session, self.relogin, self.forget):
            actions.addWidget(widget)
        actions.addStretch(1)
        box.addLayout(actions)
        self.login_status = note("کد پیامک ذخیره نمی‌شود. اطلاعات نشست به‌صورت رمزنگاری‌شده در حساب ویندوز شما نگهداری می‌شود.")
        box.addWidget(self.login_status)
        content.addWidget(frame)
        content.addStretch()

    def selected_record(self):
        selected = self.sessions_table.selectionModel().selectedRows()
        if not selected:
            return None
        cell = self.sessions_table.item(selected[0].row(), 0)
        return self.vault.records.get(cell.data(Qt.ItemDataRole.UserRole)) if cell else None

    def session_actions(self):
        row = self.selected_record()
        enabled = row is not None and not self.worker and not self.vault.error
        for widget in (self.check_session, self.relogin, self.forget):
            widget.setEnabled(enabled)
        self.use_session.setEnabled(enabled and row.id != self.vault.active_id and row.status == "verified")
        preview = self.worker is not None and self.worker.search is None
        self.open_divar.setText("بستن مرورگر" if preview else "باز کردن دیوار")
        self.open_divar.setEnabled((preview and not self.worker.stop_event.is_set())
                                   or (enabled and self.session_usable(row)))

    @staticmethod
    def session_usable(record):
        if record is None or record.status != "verified":
            return False
        return record.session.has_usable_access() or record.session.has_refresh()

    def refresh_profile_status(self, select_id=None):
        from datetime import datetime
        active = self.vault.active
        if self.vault.error:
            message = self.vault.error
        elif active:
            expired = active.status == "expired"
            stale = expired or not active.session.has_usable_access()
            state = ("نیازمند ورود مجدد" if expired else "آماده تمدید نشست" if stale and active.session.has_refresh()
                     else "نیازمند بررسی نشست" if stale else "نشست ذخیره‌شده")
            message = f"حساب انتخاب‌شده: {active.phone} — {state}"
        elif self.vault.records:
            message = "یک حساب را از جدول انتخاب کنید."
        else:
            message = "حساب دیوار متصل نیست."
        self.profile_status.setText(message)
        self.session_indicator.setText(message)
        self.dashboard_profile.setText(active.phone if active else "متصل نیست")
        selected = self.selected_record()
        key = select_id or (selected.id if selected else self.vault.active_id)
        self.sessions_table.blockSignals(True)
        self.sessions_table.setRowCount(0)
        selected_row = None
        for row_index, record in enumerate(self.vault.records.values()):
            self.sessions_table.insertRow(row_index)
            stale = record.status == "expired" or not record.session.has_usable_access()
            status = ("نیازمند ورود مجدد" if record.status == "expired"
                      else "آماده تمدید" if stale and record.session.has_refresh()
                      else "نیازمند بررسی" if stale else "ذخیره شده")
            if record.id == self.vault.active_id:
                status += " • انتخاب‌شده"
            try:
                checked = datetime.fromisoformat(record.checked_at).astimezone().strftime("%Y/%m/%d  %H:%M")
            except (TypeError, ValueError):
                checked = "—"
            for col, value in enumerate((record.phone, record.short_id, checked, status)):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, record.id)
                if col == 3:
                    item.setForeground(QBrush(QColor("#a62632" if stale else "#276c51")))
                self.sessions_table.setItem(row_index, col, item)
            if record.id == key:
                selected_row = row_index
        if selected_row is not None:
            index = self.sessions_table.model().index(selected_row, 0)
            self.sessions_table.selectionModel().setCurrentIndex(
                index, QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
        self.sessions_table.blockSignals(False)
        self.session_empty.setVisible(not self.vault.records)
        self.login.setEnabled(not self.worker and not self.vault.error)
        usable = any(self.session_usable(record) for record in self.vault.records.values())
        if not usable:
            self.fetch_phones.setChecked(False)
        elif not self.fetch_phones.isEnabled():
            self.fetch_phones.setChecked(True)
        self.fetch_phones.setEnabled(usable and not self.worker)
        self.session_actions()

    def activate_session(self):
        record = self.selected_record()
        if not record or self.worker:
            return
        try:
            self.vault.select(record.id)
            self.login_status.setText("حساب انتخاب شد؛ عملیات بعدی تنها با همین نشست انجام می‌شود.")
        except VaultError as exc:
            self.login_status.setText(str(exc))
        self.refresh_profile_status()

    def start_login(self, _checked=False, *, phone=""):
        if self.worker or self.vault.error:
            return
        dialog = LoginDialog(self.vault, self.auth_throttle, self, phone=phone)
        dialog.exec()
        record = dialog.saved_record
        if record:
            self.login_status.setText("ورود تأیید شد؛ در حال باز کردن دیوار با همان نشست…")
        self.refresh_profile_status(select_id=record.id if record else None)
        dialog.deleteLater()
        if record:
            self.launch_account_browser(record)

    def reconnect_session(self):
        record = self.selected_record()
        if record:
            self.start_login(phone=record.phone)

    def verify_session(self):
        record = self.selected_record()
        if not record or self.worker:
            return
        dialog = CheckDialog(self.vault, record, self.auth_throttle, self)
        dialog.exec()
        if dialog.updated:
            self.login_status.setText("نتیجه بررسی نشست در جدول به‌روز شد.")
        self.refresh_profile_status()
        dialog.deleteLater()

    def toggle_account_browser(self):
        if self.worker:
            if self.worker.search is None:
                self.stop_worker()
            return
        record = self.selected_record()
        if self.session_usable(record):
            self.launch_account_browser(record)

    def launch_account_browser(self, record):
        if self.worker or not self.session_usable(record):
            return
        if not record.session.has_usable_access() and self.auth_throttle.remaining():
            self.login_status.setText("تمدید نشست فعلاً محدود است؛ کمی صبر کنید و دوباره تلاش کنید.")
            return
        try:
            if self.vault.active_id != record.id:
                self.vault.select(record.id)
        except VaultError as exc:
            self.login_status.setText(str(exc))
            return
        self.refresh_profile_status(select_id=record.id)
        self.worker = BrowserWorker(self.path.parent / "guest-profile", None, record, self)
        self.set_busy(True)
        self.worker.notice.connect(self.login_status.setText)
        self.worker.outcome.connect(self.login_status.setText)
        self.connect_session_signals()
        self.worker.finished.connect(self.worker_finished)
        self.search_status.setText("مرورگر حساب دیوار باز است؛ برای استخراج ابتدا آن را ببندید.")
        self.worker.start()

    def set_busy(self, busy):
        for widget in (self.start, self.login, self.province, self.city, self.region, self.query, self.limit, self.permission, self.fetch_phones, self.search_mode, self.results_url):
            widget.setEnabled(not busy)
        self.slug.setEnabled(not busy and not self.slug.isHidden())
        self.region.setEnabled(not busy and self.region.count() > 1)
        self.stop.setEnabled(busy and self.worker is not None and self.worker.search is not None)
        self.sessions_table.setEnabled(not busy)
        for widget in (self.use_session, self.check_session, self.relogin, self.forget):
            widget.setEnabled(False)
        self.session_actions()

    def launch(self, search, sessions=None):
        if self.worker is not None:
            return
        record = self.vault.active
        self.worker = BrowserWorker(self.path.parent / "guest-profile", search, record, self, sessions=sessions)
        self.set_busy(True)
        self.worker.notice.connect(self.search_status.setText)
        self.worker.outcome.connect(self.search_status.setText)
        self.worker.item.connect(self.append_result)
        self.worker.progress.connect(self.on_progress)
        if record:
            self.connect_session_signals()
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()

    def connect_session_signals(self):
        # Bound QObject slots run on the GUI thread; vault writes are serialized.
        self.worker.session_updated.connect(self.persist_worker_session_update)
        self.worker.session_confirmed.connect(self.persist_worker_session_confirmation)
        self.worker.session_error.connect(self.handle_worker_session_error)

    def _record_for_session(self, session):
        if session is None:
            return None
        try:
            return self.vault.find_phone(session.phone)
        except AuthError:
            return None

    @Slot(object)
    def persist_worker_session_update(self, session):
        record = self._record_for_session(session)
        if record:
            try:
                self.vault.update_cookies(record.id, session)
            except VaultError as exc:
                self.login_status.setText(str(exc))

    @Slot(object)
    def persist_worker_session_confirmation(self, session):
        record = self._record_for_session(session)
        if record:
            try:
                self.vault.confirm_session(record.id, session)
            except VaultError as exc:
                self.login_status.setText(str(exc))

    @Slot(object)
    def handle_worker_session_error(self, error):
        self.auth_throttle.hold(error.retry_after)
        phone = getattr(error, "phone", None)
        record = None
        if phone:
            try:
                record = self.vault.find_phone(phone)
            except AuthError:
                record = None
        elif self.worker and self.worker.session_record:
            record = self.worker.session_record
        if error.expired and record:
            try:
                self.vault.expire(record.id)
            except VaultError as exc:
                self.login_status.setText(str(exc))

    def start_search(self):
        if self.worker:
            return
        active = self.vault.active
        if self.vault.error or (self.vault.records and active is None):
            QMessageBox.warning(self, "نشست دیوار", "ابتدا یک حساب معتبر را در تنظیمات انتخاب کنید.")
            return
        if active:
            if not self.session_usable(active):
                QMessageBox.warning(self, "بررسی نشست", "اعتبار نشست نیازمند بررسی است. از تنظیمات، نشست را بررسی کنید.")
                return
            if not active.session.has_usable_access() and self.auth_throttle.remaining():
                QMessageBox.warning(self, "بررسی نشست", "تمدید نشست فعلاً محدود است؛ کمی صبر کنید.")
                return
        if not self.permission.isChecked():
            QMessageBox.warning(self, "تأیید مجوز", "ابتدا رعایت محدودیت‌های دیوار و داشتن مجوز لازم را تأیید کنید.")
            return
        url_mode = self.search_mode.currentData() == "url"
        try:
            if url_mode:
                url, city = validate_results_url(self.results_url.text())
                search = (city, "", self.limit.value(), url)
            else:
                city = self.slug.text().strip()
                query = self.query.text()
                if self.region.currentData() is not None:
                    query = f"{query} {self.region.currentText()}".strip()
                search_url(city, query)
                search = (city, query, self.limit.value())
        except ValueError as exc:
            QMessageBox.warning(self, "ورودی نامعتبر", str(exc))
            return
        contact_sessions = []
        if self.fetch_phones.isChecked():
            usable = [record.session for record in self.vault.records.values() if self.session_usable(record)]
            if active and self.session_usable(active):
                usable = [active.session] + [item for item in usable if item.phone != active.phone]
            if not usable:
                QMessageBox.warning(self, "نشست دیوار", "برای استخراج شماره، حداقل یک نشست سالم لازم است.")
                return
            contact_sessions = usable
        if self.rows and QMessageBox.question(self, "جست‌وجوی جدید", "نتایج فعلی در جدول جایگزین می‌شوند. ادامه می‌دهید؟") != QMessageBox.StandardButton.Yes:
            return
        self.rows.clear()
        self.table.setRowCount(0)
        self.export.setEnabled(False)
        self.export_json.setEnabled(False)
        self.result_status.setText("۰ آگهی")
        self.dashboard_count.setText("۰")
        self.result_view.setCurrentIndex(0)
        self.open.setEnabled(False)
        self.progress_value.setText("در حال شروع")
        self.bar.setFormat("%p%")
        self.bar.setRange(0, 0)
        self.search_status.setText("در حال باز کردن نتایج جست‌وجو…")
        self.launch(search, contact_sessions)

    def stop_worker(self):
        if self.worker:
            self.worker.stop_event.set()
            self.stop.setEnabled(False)
            if self.worker.search is None:
                self.open_divar.setEnabled(False)
                self.login_status.setText("در حال بستن مرورگر…")

    def worker_finished(self):
        worker, self.worker = self.worker, None
        if self.bar.maximum() == 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(0)
            self.progress_value.setText("۰٪")
        self.set_busy(False)
        self.refresh_profile_status()
        if worker:
            if worker.search is None:
                self.search_status.setText("آماده شروع استخراج با حساب انتخاب‌شده.")
            worker.deleteLater()
        if self.closing:
            QTimer.singleShot(0, self.close)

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
        phone = listing.phone or CONTACT_STATUS.get(listing.contact_status, "") or "—"
        city = {slug: name for name, slug in CITIES if slug}.get(listing.city, listing.city)
        now = datetime.now().astimezone()
        parts = QCalendar(QCalendar.System.Jalali).partsFromDate(QDate(now.year, now.month, now.day))
        extracted_date = f"{parts.year:04d}/{parts.month:02d}/{parts.day:02d}"
        extracted_time = now.strftime("%H:%M:%S")
        for column, value in enumerate((listing.title, city, phone, listing.via_session or "—", extracted_date, extracted_time)):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            if column in (1, 2, 3, 4, 5):
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, column, item)
        self.result_view.setCurrentIndex(1)
        self.result_status.setText(f"{len(self.rows)} آگهی")
        self.dashboard_count.setText(str(len(self.rows)))
        self.export.setEnabled(True)
        self.export_json.setEnabled(True)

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

    def save_json_results(self):
        path, _ = QFileDialog.getSaveFileName(self, "ذخیره فایل JSON", "divar-listings.json", "JSON (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        data = [dict(token=item.token, title=item.title, city=item.city,
                     url=item.url, price=item.price, features=item.features,
                     extracted_date=self.table.item(row, 4).text(),
                     extracted_time=self.table.item(row, 5).text())
                for row, item in enumerate(self.rows)]
        try:
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            QMessageBox.information(self, "خروجی", "فایل JSON ذخیره شد.")
        except OSError:
            QMessageBox.warning(self, "خطای ذخیره", "دسترسی نوشتن فایل را بررسی کنید.")

    def forget_profile(self):
        record = self.selected_record()
        if self.worker or not record:
            return
        if QMessageBox.question(self, "حذف نشست",
                                "نشست این شماره فقط از این برنامه حذف می‌شود. برای ورود دوباره باید کد پیامک دریافت کنید. ادامه می‌دهید؟") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.vault.remove(record.id)
            self.login_status.setText("نشست محلی حذف شد. برای ابطال نشست سمت سرویس از امکانات دیوار استفاده کنید.")
        except VaultError as exc:
            self.login_status.setText(str(exc))
        self.refresh_profile_status()

    def closeEvent(self, event):
        if self.worker is not None:
            self.closing = True
            self.stop_worker()
            self.search_status.setText("در حال توقف… برنامه خودکار بسته می‌شود.")
            self.login_status.setText("در حال توقف… برنامه خودکار بسته می‌شود.")
            event.ignore()
            return
        event.accept()


def main():
    prepare_process_identity()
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
        window.showMaximized()
        return app.exec()
    finally:
        lock.unlock()

if __name__ == "__main__":
    raise SystemExit(main())
