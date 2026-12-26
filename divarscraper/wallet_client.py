"""Wallet-only WebScraper API and encrypted, independent local credential."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlencode

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

from .session_vault import WindowsProtector, VaultError

BASE = "https://webscraper.ir"
AUTHORIZE_URL = BASE + "/desktop/divarscraper/authorize/"
TOPUP_URL = BASE + "/account/wallet/topup/"
API_PREFIX = BASE + "/api/desktop/divarscraper/v1/"
TOKEN_PATTERN = re.compile(r"dvw_[A-Za-z0-9_-]{43}")
TIMEOUT_MS = 25000


def valid_token(token):
    return isinstance(token, str) and TOKEN_PATTERN.fullmatch(token) is not None


class WalletTokenStore:
    """Never use the Divar session vault or a plaintext credential fallback."""
    def __init__(self, path, protector=None):
        self.path = Path(path)
        self.protector = protector or WindowsProtector()

    def load(self):
        if not self.path.exists():
            return ""
        if self.path.stat().st_size > 8192:
            raise VaultError("فایل اتصال کیف پول نامعتبر است.")
        token = self.protector.unprotect(self.path.read_bytes()).decode("ascii")
        if not valid_token(token):
            raise VaultError("کد اتصال ذخیره‌شده نامعتبر است.")
        return token

    def save(self, token):
        if not valid_token(token):
            raise ValueError("Invalid wallet token")
        data = self.protector.protect(token.encode("ascii"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".wallet-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def clear(self):
        self.path.unlink(missing_ok=True)


def wallet_payload(value):
    """Reject malformed or unrelated API responses before showing a balance."""
    if not isinstance(value, dict):
        raise ValueError("Invalid wallet response")
    if any(type(value.get(k)) is not int or value[k] < 0 for k in ("balance", "pending")):
        raise ValueError("Invalid wallet amounts")
    if not isinstance(value.get("name"), str) or not isinstance(value.get("transactions"), list):
        raise ValueError("Invalid wallet account or transactions")
    if len(value["transactions"]) > 100:
        raise ValueError("Invalid transaction count")
    for item in value["transactions"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid transaction")
        if any(type(item.get(k)) is not int for k in ("amount", "balance_after")):
            raise ValueError("Invalid transaction amount")
        if any(not isinstance(item.get(k), str) for k in ("kind", "description", "created_at")):
            raise ValueError("Invalid transaction description")
    return value


class WalletClient(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.manager = QNetworkAccessManager(self)
        self.token = ""

    def request(self, operation, done, data=None, public=False):
        operations = {"wallet": ("wallet/", "GET"), "revoke": ("revoke/", "POST"),
                      "auth/password": ("auth/password/", "POST"),
                      "auth/otp/request": ("auth/otp/request/", "POST"),
                      "auth/otp/verify": ("auth/otp/verify/", "POST"),
                      "topup/settings": ("wallet/topup/settings/", "GET"),
                      "topup": ("wallet/topup/", "POST"),
                      "topup/report": ("wallet/topup/report/", "POST")}
        if operation not in operations or (not public and not valid_token(self.token)):
            raise ValueError("Invalid wallet request")
        if public != operation.startswith("auth/"):
            raise ValueError("Invalid request scope")
        token = self.token
        path, method = operations[operation]
        req = QNetworkRequest(QUrl(API_PREFIX + path))
        req.setRawHeader(b"Accept", b"application/json")
        if not public:
            req.setRawHeader(b"Authorization", ("Bearer " + token).encode("ascii"))
        req.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        req.setTransferTimeout(TIMEOUT_MS)
        if method == "POST":
            req.setRawHeader(b"Content-Type", b"application/x-www-form-urlencoded")
            reply = self.manager.post(req, urlencode(data or {}).encode("utf-8"))
        else:
            reply = self.manager.get(req)
        deadline = QTimer(reply)
        deadline.setSingleShot(True)
        completed = False

        def deliver(payload, error, status):
            nonlocal completed
            if completed:
                return
            completed = True
            deadline.stop()
            if public or token == self.token:
                done(payload, error, status)

        def expire():
            if completed:
                return
            deliver(None, "مهلت پاسخ سرور پایان یافت. دوباره تلاش کنید.", 0)
            if reply.isRunning():
                reply.abort()

        def finish():
            if completed:
                reply.deleteLater()
                return
            payload, error, status = None, None, 0
            try:
                status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
                content_type = bytes(reply.rawHeader("Content-Type")).decode("ascii", errors="replace")
                raw = bytes(reply.readAll())
                if status == 401:
                    error = "اعتبار اتصال پایان یافته است. دوباره متصل شوید."
                elif not status:
                    error = "اتصال به وب‌اسکرپر برقرار نشد."
                elif not 200 <= status < 300:
                    try:
                        message = json.loads(raw).get("error", "") if len(raw) < 8192 else ""
                        error = str(message)[:240] or "درخواست ناموفق بود."
                    except Exception:
                        error = "درخواست ناموفق بود."
                elif not content_type.lower().startswith("application/json"):
                    error = "پاسخ سرور نامعتبر است. نسخه سرور و اتصال را بررسی کنید."
                elif len(raw) > 1024 * 1024:
                    error = "پاسخ سرور بیش از حد بزرگ است."
                else:
                    value = json.loads(raw)
                    if operation == "wallet":
                        payload = wallet_payload(value)
                    elif isinstance(value, dict):
                        if operation == "revoke" and value.get("ok") is not True:
                            raise ValueError("Invalid revoke response")
                        payload = value
                    else:
                        raise ValueError("Invalid response")
            except Exception:
                error = "خواندن پاسخ سرور ناموفق بود."
            finally:
                reply.deleteLater()
            deliver(payload, error, status)

        reply.finished.connect(finish)
        deadline.timeout.connect(expire)
        deadline.start(TIMEOUT_MS)
        if reply.isFinished():
            QTimer.singleShot(0, finish)
        return reply
