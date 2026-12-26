"""RTL wallet panel with no dependency on the extraction worker or Divar sessions."""
from PySide6.QtCore import QCalendar, QDateTime, Qt, QTimeZone, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QHBoxLayout, QHeaderView, QLineEdit, QTableWidget,
                              QTableWidgetItem, QVBoxLayout, QWidget)

from .theme import button, card, label, note
from .wallet_client import AUTHORIZE_URL, TOPUP_URL, WalletClient, WalletTokenStore, valid_token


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
        layout.setSpacing(14)
        account = card()
        box = QVBoxLayout(account)
        box.setContentsMargins(18, 16, 18, 16)
        box.addWidget(label("حساب وب‌اسکرپر", "sectionTitle"))
        self.status = note(self.load_error or "برای مشاهده کیف پول، حساب وب‌اسکرپر را متصل کنید.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        box.addWidget(self.status)
        row = QHBoxLayout()
        self.authorize = button("دریافت کد اتصال", "secondary")
        self.authorize.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(AUTHORIZE_URL)))
        self.code = QLineEdit()
        self.code.setEchoMode(QLineEdit.EchoMode.Password)
        self.code.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.code.setPlaceholderText("کد اتصال کیف پول")
        self.code.setMaxLength(47)
        self.connect_action = button("اتصال")
        self.connect_action.clicked.connect(self.connect_wallet)
        self.code.returnPressed.connect(self.connect_wallet)
        self.code.textChanged.connect(self.sync_controls)
        row.addWidget(self.authorize)
        row.addWidget(self.code, 1)
        row.addWidget(self.connect_action)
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
        info.setContentsMargins(18, 15, 18, 15)
        self.balance = label("—", "value")
        self.pending = label("—", "value")
        for heading, value in (("موجودی (تومان)", self.balance), ("در انتظار تأیید (تومان)", self.pending)):
            col = QVBoxLayout()
            col.addWidget(note(heading))
            col.addWidget(value)
            info.addLayout(col, 1)
        self.topup = button("افزایش موجودی در وب‌اسکرپر")
        self.topup.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(TOPUP_URL)))
        info.addWidget(self.topup)
        layout.addWidget(summary)

        transactions = card()
        history = QVBoxLayout(transactions)
        history.setContentsMargins(15, 15, 15, 15)
        history.addWidget(label("تراکنش‌های کیف پول", "sectionTitle"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["نوع", "مبلغ (تومان)", "مانده (تومان)", "شرح", "تاریخ و ساعت"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        history.addWidget(self.table, 1)
        layout.addWidget(transactions, 1)
        self.sync_controls()

    def sync_controls(self, *_):
        has_token = bool(self.client.token)
        for widget in (self.authorize, self.code, self.connect_action):
            widget.setVisible(not has_token)
            widget.setEnabled(not self.busy)
        self.connect_action.setEnabled(not has_token and not self.busy and valid_token(self.code.text().strip()))
        for widget in (self.refresh_action, self.revoke_action):
            widget.setVisible(has_token)
            widget.setEnabled(has_token and not self.busy)
        self.topup.setEnabled(self.confirmed and not self.busy)

    def clear_values(self):
        self.confirmed = False
        self.balance.setText("—")
        self.pending.setText("—")
        self.table.setRowCount(0)

    def connect_wallet(self):
        if self.busy or self.client.token or not valid_token(self.code.text().strip()):
            return
        self.client.token = self.code.text().strip()
        self.code.clear()
        self.refresh(save=True)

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
