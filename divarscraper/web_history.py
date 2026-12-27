"""Async WebScraper history connection; no extraction or Divar session dependencies."""
import json
from datetime import datetime
from uuid import UUID

from PySide6.QtCore import Qt, QUrl, QByteArray
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply
from PySide6.QtWidgets import (QHBoxLayout, QVBoxLayout, QWidget, QTableWidget, QTableWidgetItem,
                               QHeaderView, QInputDialog, QLineEdit)

from .history_state import HistoryState, TOKEN_PATTERN, begin_snapshot, finish_snapshot
from .listings import canonical_listing_url
from .theme import button, card, note, label

BASE = "https://webscraper.ir"
WEB = BASE + "/dashboard/divarscraper/history/"
AUTHORIZE = BASE + "/desktop/divarscraper/history/authorize/"
API = BASE + "/api/desktop/divarscraper/v1/history/"


def local_date(value):
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y/%m/%d  %H:%M")
    except (ValueError, TypeError):
        return "—"


def table(headers):
    result = QTableWidget(0, len(headers))
    result.setHorizontalHeaderLabels(headers)
    result.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    result.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    result.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    result.setAlternatingRowColors(True)
    result.setShowGrid(False)
    result.verticalHeader().hide()
    result.verticalHeader().setDefaultSectionSize(45)
    result.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return result


def fill(widget, rows):
    widget.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            cell = QTableWidgetItem(str(value))
            cell.setToolTip(str(value))
            widget.setItem(i, j, cell)


class WebHistory(QWidget):
    def __init__(self, path, show_detail, parent=None):
        super().__init__(parent)
        self.state = HistoryState(path)
        self.show_detail = show_detail
        self.manager = QNetworkAccessManager(self)
        self.busy = False
        self.flush_requested = False
        self.saved_id = None
        self.page = 1
        self.has_next = False
        self.history = []
        self.current = None
        self.current_owner = ""
        self.active = None
        self.active_owner = ""
        self.status = note("")
        self.status.setWordWrap(True)
        self.result_status = note("")
        self.result_status.setWordWrap(True)
        self.save_current = button("ذخیره این اجرا در وب", "secondary")
        self.save_current.clicked.connect(self.save_latest)
        self.web_link = button("مشاهده در وب", "secondary")
        self.web_link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(WEB)))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = card()
        box = QVBoxLayout(frame)
        box.setContentsMargins(18, 18, 18, 18)
        box.setSpacing(12)
        top = QHBoxLayout()
        self.identity = label("", "sectionTitle")
        top.addWidget(self.identity, 1)
        self.authorize = button("اتصال حساب", "secondary")
        self.authorize.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(AUTHORIZE)))
        self.code = button("وارد کردن کد اتصال")
        self.code.clicked.connect(self.connect_account)
        self.disconnect = button("قطع اتصال", "secondary")
        self.disconnect.clicked.connect(self.disconnect_account)
        top.addWidget(self.web_link)
        box.addLayout(top)
        connection = QHBoxLayout()
        for action in (self.authorize, self.code, self.disconnect):
            connection.addWidget(action)
        connection.addStretch()
        box.addLayout(connection)
        box.addWidget(self.status)
        tools = QHBoxLayout()
        self.refresh = button("به‌روزرسانی", "secondary")
        self.refresh.clicked.connect(lambda: self.load_page(self.page))
        self.retry = button("ارسال موارد در انتظار", "secondary")
        self.retry.clicked.connect(self.flush)
        self.detail = button("مشاهده نتایج")
        self.detail.clicked.connect(self.open_selected)
        tools.addWidget(self.refresh)
        tools.addWidget(self.retry)
        tools.addStretch()
        tools.addWidget(self.detail)
        box.addLayout(tools)
        self.table = table(["تاریخ و ساعت", "شهر", "عبارت جست‌وجو", "تعداد آگهی"])
        self.table.itemSelectionChanged.connect(self.update_controls)
        self.table.cellDoubleClicked.connect(lambda *_: self.open_selected())
        box.addWidget(self.table, 1)
        pagination = QHBoxLayout()
        self.previous = button("قبلی", "secondary")
        self.previous.clicked.connect(lambda: self.load_page(self.page - 1))
        self.next = button("بعدی", "secondary")
        self.next.clicked.connect(lambda: self.load_page(self.page + 1))
        self.page_label = note("صفحه ۱")
        pagination.addWidget(self.previous)
        pagination.addWidget(self.page_label)
        pagination.addWidget(self.next)
        pagination.addStretch()
        box.addLayout(pagination)
        outer.addWidget(frame, 1)
        self.update_controls()
        self.message("حساب وب‌اسکرپر را متصل کنید تا تاریخچه ذخیره شود." if not self.state.token
                     else "برای مشاهده تاریخچه، به‌روزرسانی را انتخاب کنید.")
        if self.state.error:
            self.message("خواندن اتصال ذخیره‌شده ممکن نبود؛ حساب را دوباره متصل کنید.")

    def message(self, value):
        self.status.setText(value)
        self.result_status.setText(value)

    def update_controls(self):
        connected = bool(self.state.token and self.state.owner)
        self.identity.setText("وب‌اسکرپر: " + self.state.name if connected else "وب‌اسکرپر: متصل نیست")
        for action in (self.authorize, self.code):
            action.setEnabled(not self.busy)
        self.disconnect.setEnabled(connected and not self.busy)
        self.refresh.setEnabled(connected and not self.busy)
        self.retry.setEnabled(connected and not self.busy and self.state.first() is not None)
        self.detail.setEnabled(connected and not self.busy and bool(self.table.selectedItems()))
        self.previous.setEnabled(connected and not self.busy and self.page > 1)
        self.next.setEnabled(connected and not self.busy and self.has_next)
        self.save_current.setEnabled(connected and not self.busy and self.current is not None
                                     and self.current_owner in ("", self.state.owner)
                                     and self.current["id"] != self.saved_id)

    def request(self, method, path, done, *, token=None, data=None):
        if self.busy:
            return
        self.busy = True
        self.update_controls()
        req = QNetworkRequest(QUrl(API + path))
        req.setRawHeader(b"Authorization", ("Bearer " + (token or self.state.token)).encode("ascii"))
        req.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        req.setTransferTimeout(20000)
        if method == "POST":
            req.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
            reply = self.manager.post(req, QByteArray(json.dumps(data or {}, ensure_ascii=False).encode("utf-8")))
        else:
            reply = self.manager.get(req)

        def finished():
            raw_status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            status = int(raw_status or 0)
            try:
                payload = json.loads(bytes(reply.readAll()))
                if not isinstance(payload, dict):
                    payload = {}
            except (ValueError, UnicodeError):
                payload = {}
            ok = 200 <= status < 300 and reply.error() == QNetworkReply.NetworkError.NoError
            reply.deleteLater()
            self.busy = False
            self.update_controls()
            if not ok:
                self.message("اتصال منقضی شده است؛ کد جدید وارد کنید." if status == 401
                             else "ارتباط با وب‌اسکرپر برقرار نشد یا درخواست ناموفق بود. دوباره تلاش کنید.")
            done(payload if ok else None)
            if self.flush_requested and not self.busy:
                self.flush_requested = False
                if self.state.first() is not None:
                    self.flush()
        reply.finished.connect(finished)

    def connect_account(self):
        token, accepted = QInputDialog.getText(self, "اتصال به وب‌اسکرپر",
            "کد اتصال تاریخچه را از سایت کپی کنید:", QLineEdit.EchoMode.Password)
        token = token.strip()
        if not accepted:
            return
        if not TOKEN_PATTERN.fullmatch(token):
            self.message("کد اتصال معتبر نیست.")
            return

        def connected(data):
            if data is None or not data.get("id"):
                return
            saved = self.state.connect(token, str(data["id"]), str(data.get("name", "")))
            self.clear_history()
            self.message("حساب متصل شد." if saved else "حساب متصل شد، اما ذخیره اتصال در ویندوز ممکن نبود.")
            self.update_controls()
            self.flush()
        self.request("GET", "account/", connected, token=token)

    def disconnect_account(self):
        def disconnected(data):
            if data is not None:
                saved = self.state.disconnect()
                self.clear_history()
                self.message("اتصال قطع شد." if saved else "اتصال سرور قطع شد؛ ذخیره محلی ناموفق بود.")
                self.update_controls()
        self.request("POST", "revoke/", disconnected)

    def clear_history(self):
        self.history = []
        self.page = 1
        self.has_next = False
        self.table.setRowCount(0)
        self.page_label.setText("صفحه ۱")
        self.show_detail(None)

    def visit(self):
        if self.state.token and not self.busy:
            self.flush()

    def begin(self, city, query):
        self.active = begin_snapshot(city, query)
        self.current = None
        self.saved_id = None
        self.update_controls()
        self.active_owner = self.state.owner

    def finish(self, listings):
        if self.active is None:
            return
        snapshot = finish_snapshot(self.active, listings)
        owner = self.active_owner
        self.active = None
        self.current = snapshot
        self.current_owner = owner
        if owner:
            saved = self.state.enqueue(owner, snapshot)
            self.message("نتایج در انتظار همگام‌سازی هستند." if saved
                         else "ذخیره محلی تاریخچه ممکن نبود؛ برنامه را تا پایان ارسال باز نگه دارید.")
            if owner == self.state.owner:
                self.flush()
        else:
            self.message("این اجرا هنوز در وب ثبت نشده؛ حساب را متصل و «ذخیره این اجرا در وب» را انتخاب کنید.")
        self.update_controls()

    def save_latest(self):
        if self.current is None or not self.state.owner or self.current_owner not in ("", self.state.owner):
            return
        self.current_owner = self.state.owner
        self.state.enqueue(self.current_owner, self.current)
        self.flush()

    def flush(self):
        if not self.state.token:
            return
        if self.busy:
            self.flush_requested = True
            return
        self.flush_requested = False
        snapshot = self.state.first()
        if snapshot is None:
            self.load_page(1)
            return
        owner = self.state.owner
        self.message("در حال ذخیره تاریخچه در وب‌اسکرپر…")
        def uploaded(data):
            if data is not None and data.get("id") == snapshot["id"]:
                saved = self.state.acknowledge(owner, snapshot["id"])
                self.saved_id = snapshot["id"]
                self.message("تاریخچه ذخیره شد." if saved else "تاریخچه در سرور ذخیره شد؛ ذخیره محلی ناموفق بود.")
                self.flush()
            else:
                self.message("ارسال انجام نشد. نتایج در انتظار ارسال مجدد هستند.")
            self.update_controls()
        self.request("POST", "runs/", uploaded, data=snapshot)

    def load_page(self, page=1):
        if self.busy or not self.state.token:
            return
        def loaded(data):
            if data is None:
                return
            self.history = data.get("runs", [])
            self.page = int(data.get("page", 1))
            self.has_next = bool(data.get("has_next"))
            fill(self.table, [(local_date(row["finished_at"]), row["city"], row["query"] or "—", row["record_count"])
                              for row in self.history])
            self.page_label.setText(f"صفحه {self.page}")
            pending = len(self.state.pending.get(self.state.owner, {}))
            self.message(f"{pending} استخراج در انتظار همگام‌سازی" if pending else
                         ("تاریخچه به‌روز است." if self.history else "هنوز استخراج ذخیره‌شده‌ای ندارید."))
            self.update_controls()
        self.request("GET", f"runs/?page={max(1, page)}", loaded)

    def open_selected(self):
        selected = self.table.selectionModel().selectedRows()
        if not selected or self.busy:
            return
        try:
            event_id = str(UUID(self.history[selected[0].row()]["id"]))
        except (ValueError, IndexError, KeyError):
            return
        self.request("GET", f"runs/{event_id}/", lambda data: self.show_detail(data) if data is not None else None)


class ArchivedResults(QWidget):
    """Saved results never replace the live table or its local Excel export."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.event_id = None
        box = QVBoxLayout(self)
        top = QHBoxLayout()
        self.title = label("نتایج ذخیره‌شده", "sectionTitle")
        top.addWidget(self.title, 1)
        self.open = button("مشاهده آگهی", "secondary")
        self.open.clicked.connect(self.open_selected)
        self.web = button("مشاهده این استخراج در وب", "secondary")
        self.web.clicked.connect(self.open_web)
        top.addWidget(self.open)
        top.addWidget(self.web)
        box.addLayout(top)
        self.table = table(["عنوان آگهی", "شهر", "قیمت", "ویژگی‌ها"])
        self.table.itemSelectionChanged.connect(lambda: self.open.setEnabled(bool(self.table.selectedItems())))
        self.table.cellDoubleClicked.connect(lambda *_: self.open_selected())
        box.addWidget(self.table, 1)
        self.display(None)

    def display(self, data):
        data = data or {}
        self.event_id = data.get("id")
        self.rows = data.get("records", [])
        self.title.setText(f"{len(self.rows)} آگهی · {data.get('query') or 'جست‌وجو'} · {local_date(data.get('finished_at'))}")
        fill(self.table, [(row.get("title", ""), row.get("city", ""), row.get("price", ""), row.get("features", ""))
                          for row in self.rows])
        self.open.setEnabled(False)
        self.web.setEnabled(bool(self.event_id))

    def open_selected(self):
        selected = self.table.selectionModel().selectedRows()
        if selected:
            url = canonical_listing_url(self.rows[selected[0].row()].get("url", ""))
            if url:
                QDesktopServices.openUrl(QUrl(url))

    def open_web(self):
        try:
            event = str(UUID(self.event_id))
        except (ValueError, TypeError, AttributeError):
            return
        QDesktopServices.openUrl(QUrl(WEB + event + "/"))
