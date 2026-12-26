"""RTL wallet panel with no dependency on the extraction worker or Divar sessions."""
from PySide6.QtCore import QCalendar, QDateTime, Qt, QTimeZone, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QComboBox, QLabel, QHBoxLayout, QHeaderView, QLineEdit, QTableWidget,
                              QTableWidgetItem, QVBoxLayout, QWidget)

from .theme import button, card, label, note
from .wallet_client import WalletClient, WalletTokenStore, valid_token


def display_time(value):
    parsed = QDateTime.fromString(value, Qt.DateFormat.ISODateWithMs)
    if not parsed.isValid():
        parsed = QDateTime.fromString(value, Qt.DateFormat.ISODate)
    if not parsed.isValid():
        return "—"
    parsed = parsed.toTimeZone(QTimeZone(b"Asia/Tehran"))
    parts = QCalendar(QCalendar.System.Jalali).partsFromDate(parsed.date())
    return f"{parts.year:04d}/{parts.month:02d}/{parts.day:02d} {parsed.time().toString('HH:mm')}"


class WalletPanel(QWidget):
    account_changed = Signal(bool, str, str)

    def __init__(self, path, parent=None, *, client=None, store=None):
        super().__init__(parent)
        self.store = store if store is not None else WalletTokenStore(path)
        self.client = client if client is not None else WalletClient(self)
        self.busy = False
        self.confirmed = False
        self.load_error = ""
        try:
            self.client.token = self.store.load()
        except Exception:
            self.load_error = "کد ذخیره‌شده خوانده نشد؛ اتصال جدید ایجاد کنید."
            self.client.token = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        account = card()
        box = QVBoxLayout(account)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(5)
        row = QHBoxLayout()
        row.setSpacing(7)
        identity = QVBoxLayout()
        identity.setSpacing(2)
        identity.addWidget(label("حساب وب‌اسکرپر", "sectionTitle"))
        self.status = note(self.load_error or "برای مشاهده کیف پول، وارد حساب وب‌اسکرپر شوید.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        identity.addWidget(self.status)
        row.addLayout(identity, 1)
        self.login_action = button("ورود به حساب وب‌اسکرپر")
        self.login_action.clicked.connect(self.open_login)
        self.login_action.setMinimumWidth(140)
        row.addWidget(self.login_action)
        self.refresh_action = button("بروزرسانی", "secondary")
        self.refresh_action.clicked.connect(self.refresh)
        self.revoke_action = button("قطع اتصال", "danger")
        self.revoke_action.clicked.connect(self.disconnect)
        row.addWidget(self.refresh_action)
        row.addWidget(self.revoke_action)
        box.addLayout(row)
        layout.addWidget(account)

        summary = card()
        info = QHBoxLayout(summary)
        info.setContentsMargins(14, 10, 14, 10)
        info.setSpacing(12)
        self.balance = label("—", "value")
        self.pending = label("—", "value")
        for heading, value in (("موجودی (تومان)", self.balance), ("در انتظار تأیید (تومان)", self.pending)):
            col = QVBoxLayout()
            col.setSpacing(3)
            col.addWidget(note(heading))
            col.addWidget(value)
            info.addLayout(col, 1)
        self.topup = button("افزایش موجودی")
        self.topup.clicked.connect(self.open_topup)
        self.topup.setMinimumWidth(125)
        info.addWidget(self.topup, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(summary)

        transactions = card()
        history = QVBoxLayout(transactions)
        history.setContentsMargins(12, 10, 12, 10)
        history.setSpacing(7)
        history.addWidget(label("تراکنش‌های کیف پول", "sectionTitle"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["نوع", "مبلغ (تومان)", "مانده (تومان)", "شرح", "تاریخ و ساعت"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.horizontalHeader().setFixedHeight(34)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 85), (1, 125), (2, 125), (4, 170)):
            self.table.setColumnWidth(column, width)
        self.table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        history.addWidget(self.table, 1)
        layout.addWidget(transactions, 1)
        self.sync_controls()

    def sync_controls(self, *_):
        has_token = bool(self.client.token)
        self.login_action.setVisible(not has_token)
        self.login_action.setEnabled(not self.busy)
        for widget in (self.refresh_action, self.revoke_action):
            widget.setVisible(has_token)
            widget.setEnabled(has_token and not self.busy)
        self.topup.setEnabled(self.confirmed and not self.busy)
        self.account_changed.emit(has_token and self.confirmed,
                                  self.status.text() if has_token else "",
                                  self.balance.text() if self.confirmed else "—")

    def clear_values(self):
        self.confirmed = False
        self.balance.setText("—")
        self.pending.setText("—")
        self.table.setRowCount(0)

    def open_login(self):
        if self.busy or self.client.token:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("ورود به وب‌اسکرپر")
        dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        dialog.setMinimumWidth(420)
        layout = QVBoxLayout(dialog)
        mode = QComboBox()
        mode.addItems(["ورود با پیامک", "ورود با رمز عبور"])
        layout.addWidget(mode)
        phone = QLineEdit()
        phone.setPlaceholderText("شماره موبایل")
        layout.addWidget(phone)
        secret = QLineEdit()
        secret.setPlaceholderText("رمز عبور")
        secret.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(secret)
        code = QLineEdit()
        code.setPlaceholderText("کد تأیید")
        layout.addWidget(code)
        status = note("")
        layout.addWidget(status)
        submit = button("دریافت کد")
        layout.addWidget(submit)
        register = button("ثبت‌نام در وب‌اسکرپر", "secondary")
        register.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://webscraper.ir/register/")))
        layout.addWidget(register)
        flow = {"challenge": "", "busy": False}
        def normalize(value):
            return value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
        def update():
            otp = mode.currentIndex() == 0
            secret.setVisible(not otp)
            code.setVisible(otp and bool(flow["challenge"]))
            submit.setText("ورود" if not otp else ("تأیید و ورود" if flow["challenge"] else "دریافت کد"))
            submit.setEnabled(not flow["busy"])
        def reset():
            flow["challenge"] = ""
            update()
        mode.currentIndexChanged.connect(reset)
        def done(payload, error, http_status):
            if not dialog.isVisible():
                return
            flow["busy"] = False
            if error:
                status.setText(error)
            elif mode.currentIndex() == 0 and not flow["challenge"]:
                challenge = payload.get("challenge")
                if isinstance(challenge, str) and challenge:
                    flow["challenge"] = challenge
                    code.setMaxLength(int(payload.get("length", 5)))
                    status.setText("کد پیامک‌شده را وارد کنید.")
                else:
                    status.setText("پاسخ ارسال کد معتبر نیست.")
            else:
                token = payload.get("token")
                if valid_token(token):
                    self.client.token = token
                    dialog.accept()
                    self.refresh(save=True)
                else:
                    status.setText("پاسخ ورود معتبر نیست.")
            update()
        def send():
            if flow["busy"]:
                return
            if mode.currentIndex() == 1:
                operation = "auth/password"
                data = {"phone": normalize(phone.text()), "password": secret.text()}
            elif not flow["challenge"]:
                operation = "auth/otp/request"
                data = {"phone": normalize(phone.text())}
            else:
                operation = "auth/otp/verify"
                data = {"challenge": flow["challenge"], "code": normalize(code.text())}
            flow["busy"] = True
            status.setText("در حال ارتباط با سرور…")
            update()
            try:
                self.client.request(operation, done, data=data, public=True)
            except Exception:
                flow["busy"] = False
                status.setText("ارتباط با سرور آغاز نشد.")
                update()
        submit.clicked.connect(send)
        secret.returnPressed.connect(send)
        code.returnPressed.connect(send)
        update()
        dialog.exec()

    def open_topup(self):
        if self.busy or not self.confirmed:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("افزایش موجودی")
        dialog.setMinimumWidth(420)
        dialog.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        layout = QVBoxLayout(dialog)
        layout.addWidget(note("شارژ کیف پول مشترک؛ تأیید و افزایش موجودی توسط سرور انجام می‌شود."))
        amount = QLineEdit()
        amount.setPlaceholderText("مبلغ (تومان)")
        layout.addWidget(amount)
        details = QLabel("")
        details.setWordWrap(True)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(details)
        last4 = QLineEdit()
        last4.setPlaceholderText("چهار رقم آخر کارت مبدأ")
        layout.addWidget(last4)
        now = QDateTime.currentDateTimeUtc().toTimeZone(QTimeZone(b"Asia/Tehran"))
        parts = QCalendar(QCalendar.System.Jalali).partsFromDate(now.date())
        date = QLineEdit("%04d/%02d/%02d" % (parts.year, parts.month, parts.day))
        time = QLineEdit(now.time().toString("HH:mm"))
        layout.addWidget(date)
        layout.addWidget(time)
        status = note("در حال دریافت تنظیمات…")
        layout.addWidget(status)
        action = button("ثبت درخواست شارژ")
        action.setEnabled(False)
        layout.addWidget(action)
        flow = {"stage": "settings", "busy": False}
        def normalize(value):
            return value.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
        def done(payload, error, http_status):
            if not dialog.isVisible():
                return
            flow["busy"] = False
            if error:
                status.setText(error)
                action.setEnabled(flow["stage"] != "settings")
                return
            if flow["stage"] == "settings":
                if payload.get("method") != "card":
                    status.setText("روش کارت‌به‌کارت فعال نیست.")
                    return
                flow["min"], flow["max"] = int(payload["min"]), int(payload["max"])
                flow["stage"] = "create"
                status.setText("مبلغ مجاز: {:,} تا {:,} تومان".format(flow["min"], flow["max"]))
                action.setEnabled(True)
            elif flow["stage"] == "create":
                flow["deposit"] = payload
                details.setText("کارت مقصد: {}\nبانک: {}\nبه نام: {}".format(
                    payload["card"], payload["bank"], payload["holder"]))
                status.setText("پس از انتقال مبلغ، مشخصات آن را ثبت کنید.")
                action.setText("ثبت مشخصات انتقال")
                flow["stage"] = "report"
                action.setEnabled(True)
            else:
                status.setText("ثبت شد؛ شارژ پس از تأیید مدیر اعمال می‌شود.")
                action.setEnabled(False)
                self.refresh()
        def send():
            if flow["busy"]:
                return
            if flow["stage"] == "create":
                try:
                    value = int(normalize(amount.text()).replace(",", "").replace("٬", ""))
                except ValueError:
                    status.setText("مبلغ معتبر وارد کنید.")
                    return
                if not flow["min"] <= value <= flow["max"]:
                    status.setText("مبلغ خارج از محدوده مجاز است.")
                    return
                operation, data = "topup", {"amount": str(value)}
            elif flow["stage"] == "report":
                operation, data = "topup/report", {
                    "deposit_id": flow["deposit"]["id"], "source_last4": normalize(last4.text()),
                    "transfer_date": normalize(date.text()), "transfer_time": normalize(time.text())}
            else:
                return
            flow["busy"] = True
            action.setEnabled(False)
            status.setText("در حال ثبت…")
            self.client.request(operation, done, data=data)
        action.clicked.connect(send)
        self.client.request("topup/settings", done)
        dialog.exec()

    def refresh(self, checked=False, *, save=False):
        if self.busy or not self.client.token:
            return
        self.busy = True
        self.clear_values()
        self.status.setText("در حال دریافت اطلاعات کیف پول…")
        self.sync_controls()

        def finished(payload, error, status):
            self.busy = False
            if error:
                if status == 401:
                    self.forget()
                elif save:
                    self.client.token = ""
                self.status.setText(error + (self.load_error if status == 401 else ""))
            else:
                self.confirmed = True
                self.balance.setText(f"{payload['balance']:,}")
                self.pending.setText(f"{payload['pending']:,}")
                self.table.setRowCount(len(payload["transactions"]))
                for row, item in enumerate(payload["transactions"]):
                    values = (item["kind"], f"{item['amount']:,}", f"{item['balance_after']:,}",
                              item["description"], display_time(item["created_at"]))
                    for col, value in enumerate(values):
                        self.table.setItem(row, col, QTableWidgetItem(value))
                warning = ""
                if save:
                    try:
                        self.store.save(self.client.token)
                    except Exception:
                        warning = " • ذخیره امن کد ممکن نبود؛ این اتصال فقط تا بسته شدن برنامه باقی می‌ماند."
                self.status.setText("متصل به حساب: " + payload["name"] + warning)
            self.sync_controls()

        self.client.request("wallet", finished)

    def forget(self):
        self.client.token = ""
        self.clear_values()
        self.load_error = ""
        try:
            self.store.clear()
        except OSError:
            self.load_error = " • حذف فایل محلی اتصال ممکن نبود."

    def disconnect(self):
        if self.busy or not self.client.token:
            return
        self.busy = True
        self.sync_controls()

        def finished(payload, error, status):
            self.busy = False
            if not error or status == 401:
                self.forget()
                self.status.setText("اتصال کیف پول قطع شد." + self.load_error)
            else:
                self.status.setText("قطع اتصال انجام نشد. " + error)
            self.sync_controls()

        self.client.request("revoke", finished)
