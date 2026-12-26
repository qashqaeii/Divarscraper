"""Native RTL two-step API sign-in and explicit session validation dialogs."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLineEdit, QVBoxLayout

from .divar_auth import AuthError, DivarAuthClient, MIN_RESEND, OTP_TTL, normalize_phone, normalize_otp
from .session_vault import VaultError
from .theme import button, card, icon_label, label, note


class AuthThrottle:
    """One local request cooldown shared across accounts, never rotate on rejection."""
    def __init__(self):
        self.until = 0.0

    def remaining(self):
        return max(0, math.ceil(self.until - time.monotonic()))

    def hold(self, seconds):
        self.until = max(self.until, time.monotonic() + seconds)


class AuthJob(QThread):
    def __init__(self, task, parent=None):
        super().__init__(parent)
        self.task = task
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.task()
        except AuthError as exc:
            self.error = exc
        except Exception:
            self.error = AuthError("انجام عملیات ممکن نشد. دوباره تلاش کنید.")
        finally:
            self.task = None


class LoginDialog(QDialog):
    def __init__(self, vault, throttle, parent=None, phone="", client_factory=DivarAuthClient):
        super().__init__(parent)
        self.vault, self.throttle = vault, throttle
        self.client_factory = client_factory
        self.client = None
        self.worker = None
        self.closing = False
        self.phase = "phone"
        self.deadline = 0.0
        self.saved_record = None
        self.setWindowTitle("ورود به حساب دیوار")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setModal(True)
        self.setFixedWidth(466)
        self.setObjectName("setup")
        box = QVBoxLayout(self)
        box.setContentsMargins(23, 23, 23, 20)
        box.setSpacing(11)
        top = QHBoxLayout()
        top.addWidget(icon_label("divar-source.png", 45))
        titles = QVBoxLayout()
        titles.addWidget(label("اتصال حساب دیوار", "sectionTitle"))
        titles.addWidget(note("ورود مستقیم با شماره موبایل"))
        top.addLayout(titles, 1)
        box.addLayout(top)
        bar = QHBoxLayout()
        self.step = label("۱  شماره موبایل     ←     ۲  تأیید کد", "eyebrow")
        bar.addWidget(self.step)
        bar.addStretch()
        box.addLayout(bar)
        self.description = note("شماره خودتان را وارد کنید تا کد تأیید توسط دیوار پیامک شود.")
        box.addWidget(self.description)
        self.phone_label = label("شماره موبایل", "fieldLabel")
        box.addWidget(self.phone_label)
        self.phone = QLineEdit(phone)
        self.phone.setPlaceholderText("0912 345 6789")
        self.phone.setMaxLength(20)
        self.phone.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.phone.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.phone.setReadOnly(bool(phone))
        box.addWidget(self.phone)
        self.otp_label = label("کد تأیید ۶ رقمی", "fieldLabel")
        box.addWidget(self.otp_label)
        self.otp = QLineEdit()
        self.otp.setPlaceholderText("••••••")
        self.otp.setMaxLength(6)
        self.otp.setEchoMode(QLineEdit.EchoMode.Password)
        self.otp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.otp.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.otp.setStyleSheet("font-size: 19px; letter-spacing: 3px;")
        box.addWidget(self.otp)
        self.otp_label.hide()
        self.otp.hide()
        self.consent = QCheckBox("شماره متعلق به من است و قوانین دیوار را می‌پذیرم.")
        box.addWidget(self.consent)
        policy = note('<a href="https://divar.ir/tos">شرایط استفاده</a>  ·  '
                      '<a href="https://divar.ir/policy">حریم خصوصی دیوار</a>')
        policy.setOpenExternalLinks(True)
        box.addWidget(policy)
        self.status = note("کد فقط برای تأیید همین درخواست استفاده می‌شود.")
        self.status.setMinimumHeight(36)
        box.addWidget(self.status)
        self.timer_label = label("", "eyebrow")
        box.addWidget(self.timer_label)
        controls = QHBoxLayout()
        self.primary = button("دریافت کد تأیید")
        self.primary.clicked.connect(self.submit)
        controls.addWidget(self.primary, 2)
        self.cancel = button("انصراف", "secondary")
        self.cancel.clicked.connect(self.reject)
        controls.addWidget(self.cancel, 1)
        box.addLayout(controls)
        self.resend = button("دریافت کد جدید / تغییر شماره", "secondary")
        self.resend.clicked.connect(self.restart)
        self.resend.hide()
        box.addWidget(self.resend)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_controls)
        self.timer.start(250)
        self.phone.textChanged.connect(self.update_controls)
        self.otp.textChanged.connect(self.update_controls)
        self.consent.toggled.connect(self.update_controls)
        self.phone.returnPressed.connect(self.submit)
        self.otp.returnPressed.connect(self.submit)
        self.update_controls()

    def update_controls(self, *_):
        busy = self.worker is not None
        if self.phase == "otp":
            remaining = max(0, math.ceil(self.deadline - time.monotonic()))
            self.timer_label.setText(f"مهلت ورود کد: {remaining} ثانیه" if remaining else "مهلت این کد پایان یافته است.")
            self.primary.setEnabled(not busy and remaining > 0 and len(self.otp.text().strip()) == 6)
            self.resend.setEnabled(not busy)
            if not remaining and not busy and self.client is not None:
                self.close_client()
                self.otp.clear()
        else:
            remaining = self.throttle.remaining()
            self.timer_label.setText(f"درخواست بعدی تا {remaining} ثانیه دیگر" if remaining else "")
            self.primary.setEnabled(not busy and not remaining and self.consent.isChecked() and bool(self.phone.text().strip()))
        self.cancel.setEnabled(not self.closing)

    def start_job(self, task, phase):
        self.job_phase = phase
        self.worker = AuthJob(task, self)
        self.worker.finished.connect(self.finished_job)
        self.otp.setEnabled(False)
        self.phone.setEnabled(False)
        self.consent.setEnabled(False)
        self.update_controls()
        self.worker.start()

    def submit(self):
        if self.worker or not self.primary.isEnabled():
            return
        try:
            if self.phase == "phone":
                phone = normalize_phone(self.phone.text())
                if not self.consent.isChecked() or self.throttle.remaining():
                    return
                self.phone.setText(phone)
                self.throttle.hold(MIN_RESEND)
                self.client = self.client_factory()
                self.status.setText("در حال درخواست کد از دیوار…")
                self.start_job(lambda: self.client.request_code(phone), "send")
            else:
                code = normalize_otp(self.otp.text())
                self.otp.clear()
                self.status.setText("در حال تأیید کد و ثبت نشست…")
                self.start_job(lambda: self.client.verify_code(code), "verify")
        except AuthError as exc:
            self.status.setText(str(exc))

    def close_client(self):
        client, self.client = self.client, None
        if client:
            client.close()

    def restart(self):
        if self.worker:
            return
        self.close_client()
        self.otp.clear()
        self.phase = "phone"
        self.step.setText("۱  شماره موبایل     ←     ۲  تأیید کد")
        self.description.setText("شماره خودتان را وارد کنید تا کد تأیید توسط دیوار پیامک شود.")
        self.primary.setText("دریافت کد تأیید")
        self.otp.hide()
        self.otp_label.hide()
        self.resend.hide()
        self.phone.setEnabled(True)
        self.consent.setEnabled(True)
        self.status.setText("برای درخواست جدید، زمان انتظار را رعایت کنید.")
        self.update_controls()

    def finished_job(self):
        job, self.worker = self.worker, None
        try:
            if self.closing:
                self.close_client()
                super().reject()
                return
            if job.error:
                self.throttle.hold(job.error.retry_after)
                self.restart()
                self.status.setText(str(job.error))
                return
            if self.job_phase == "send":
                self.phase = "otp"
                self.deadline = getattr(self.client, "deadline", time.monotonic() + OTP_TTL)
                self.step.setText("۱  شماره ثبت شد     ←     ۲  تأیید کد")
                self.description.setText("کد پیامک‌شده به شماره بالا را وارد کنید.")
                self.status.setText("در انتظار کد تأیید دیوار")
                self.otp_label.show()
                self.otp.show()
                self.otp.setEnabled(True)
                self.otp.setFocus()
                self.primary.setText("تأیید کد و ورود")
                self.resend.show()
            else:
                self.saved_record = self.vault.put(job.result, select=True)
                self.close_client()
                super().accept()
        except VaultError as exc:
            self.restart()
            self.status.setText(str(exc))
        finally:
            job.result = None
            job.deleteLater()
            self.update_controls()

    def reject(self):
        self.otp.clear()
        if self.worker is not None:
            self.closing = True
            self.status.setText("در حال پایان درخواست؛ نشست جدید ثبت نخواهد شد…")
            self.update_controls()
            return
        self.close_client()
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            self.close_client()
            super().closeEvent(event)


class CheckDialog(QDialog):
    def __init__(self, vault, record, throttle, parent=None, client_factory=DivarAuthClient):
        super().__init__(parent)
        self.vault, self.record, self.throttle, self.client_factory = vault, record, throttle, client_factory
        self.worker = None
        self.updated = False
        self.closing = False
        self.setModal(True)
        self.setObjectName("setup")
        self.setWindowTitle("بررسی نشست")
        self.setFixedWidth(416)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(label("بررسی نشست حساب دیوار", "sectionTitle"))
        layout.addWidget(note(record.phone))
        self.status = note("اعتبار نشست مستقیماً از سرویس دیوار بررسی خواهد شد.")
        layout.addWidget(self.status)
        self.action = button("بررسی اعتبار نشست")
        self.action.clicked.connect(self.begin)
        layout.addWidget(self.action)
        self.close_button = button("بستن", "secondary")
        self.close_button.clicked.connect(self.reject)
        layout.addWidget(self.close_button)

    def begin(self):
        if self.worker:
            return
        if self.throttle.remaining():
            self.status.setText(f"دیوار اخیراً درخواست‌ها را محدود کرده است؛ {self.throttle.remaining()} ثانیه صبر کنید.")
            return
        self.action.setEnabled(False)
        self.status.setText("در حال بررسی نشست…")
        def check():
            client = self.client_factory()
            try:
                return client.check_session(self.record.session)
            finally:
                client.close()
        self.worker = AuthJob(check, self)
        self.worker.finished.connect(self.finished_job)
        self.worker.start()

    def finished_job(self):
        job, self.worker = self.worker, None
        try:
            if job.error:
                self.throttle.hold(job.error.retry_after)
                if job.error.expired:
                    self.vault.expire(self.record.id)
                    self.updated = True
                self.status.setText(str(job.error))
            else:
                changed = job.result != self.record.session
                self.record = self.vault.confirm_session(self.record.id, job.result)
                self.updated = True
                self.status.setText("نشست توسط دیوار تأیید شد؛ اطلاعات جدید ذخیره شد."
                                    if changed else "نشست توسط دیوار تأیید شد؛ توکن تغییری نکرد.")
        except VaultError as exc:
            self.status.setText(str(exc))
        finally:
            job.result = None
            job.deleteLater()
            self.close_button.setEnabled(True)
            self.action.setEnabled(not self.closing and bool(job.error))
            if self.closing:
                QDialog.done(self, QDialog.DialogCode.Rejected)

    def reject(self):
        if self.worker is not None:
            self.closing = True
            self.close_button.setEnabled(False)
            self.status.setText("در حال پایان درخواست؛ پنجره خودکار بسته می‌شود…")
            return
        QDialog.done(self, QDialog.DialogCode.Rejected)

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)
