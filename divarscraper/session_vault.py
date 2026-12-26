"""Atomic, user-local Windows DPAPI vault. No plaintext session file or export."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import uuid

from .divar_auth import AuthSession, normalize_phone, COOKIE_DOMAINS, COOKIE_NAMES


class VaultError(Exception):
    pass


class WindowsProtector:
    """Current-user DPAPI; deliberately no insecure non-Windows fallback."""
    def _transform(self, data: bytes, decrypt=False):
        if os.name != "nt":
            raise VaultError("ذخیره رمزنگاری‌شده نشست فقط در ویندوز پشتیبانی می‌شود.")
        try:
            class Blob(ctypes.Structure):
                _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
            source_buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
            source = Blob(len(data), source_buffer)
            result = Blob()
            crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            fn = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
            fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
            fn.restype = wintypes.BOOL
            if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
                raise VaultError("رمزنگاری حساب ویندوز در دسترس نیست.")
            try:
                return ctypes.string_at(result.pbData, result.cbData)
            finally:
                kernel32.LocalFree(result.pbData)
        except VaultError:
            raise
        except Exception:
            raise VaultError("رمزنگاری حساب ویندوز در دسترس نیست.") from None

    def protect(self, data):
        return self._transform(data)

    def unprotect(self, data):
        return self._transform(data, decrypt=True)


@dataclass(frozen=True)
class SessionRecord:
    id: str
    phone: str
    checked_at: str
    status: str
    session: AuthSession = field(repr=False)

    @property
    def short_id(self):
        return self.id[:8].upper()


class SessionVault:
    def __init__(self, path: Path, protector=None):
        self.path = Path(path)
        self.protector = protector or WindowsProtector()
        self.records = {}
        self.active_id = None
        self.error = None
        if self.path.is_file():
            try:
                self._load()
            except Exception:
                self.error = "نشست‌های ذخیره‌شده خوانده نشدند. فایل قبلی حفظ شده است؛ حساب ویندوز را بررسی کنید."

    def _load(self):
        if self.path.stat().st_size > 8 * 1024 * 1024:
            raise VaultError("فایل نشست نامعتبر است.")
        raw = json.loads(self.protector.unprotect(self.path.read_bytes()))
        if raw.get("version") != 1 or not isinstance(raw.get("records"), list):
            raise VaultError("فایل نشست نامعتبر است.")
        records = {}
        phones = set()
        for row in raw["records"]:
            key = row["id"]
            if uuid.UUID(hex=key).hex != key or key in records:
                raise VaultError("شناسه نشست نامعتبر است.")
            phone = normalize_phone(row["phone"])
            if phone in phones or row["status"] not in ("verified", "expired"):
                raise VaultError("اطلاعات نشست نامعتبر است.")
            cookies = row["cookies"]
            if not isinstance(cookies, list) or not all(
                c.get("domain") in COOKIE_DOMAINS and c.get("name") in COOKIE_NAMES
                and isinstance(c.get("value"), str) for c in cookies
            ):
                raise VaultError("اطلاعات نشست نامعتبر است.")
            device_id = row.get("device_id")
            if device_id is not None and not isinstance(device_id, str):
                raise VaultError("شناسه دستگاه نامعتبر است.")
            records[key] = SessionRecord(key, phone, row["checked_at"], row["status"],
                                         AuthSession(phone, cookies, device_id))
            phones.add(phone)
        active = raw.get("active_id")
        if active is not None and active not in records:
            raise VaultError("نشست انتخاب‌شده نامعتبر است.")
        self.records, self.active_id = records, active

    def _save(self, records, active):
        if self.error:
            raise VaultError(self.error)
        payload = {"version": 1, "active_id": active,
                   "records": [{"id": r.id, "phone": r.phone, "checked_at": r.checked_at,
                                "status": r.status, "cookies": r.session.cookies,
                                "device_id": r.session.device_id} for r in records.values()]}
        try:
            encrypted = self.protector.protect(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=".vault-", delete=False) as file:
                    tmp = Path(file.name)
                    file.write(encrypted)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(tmp, self.path)
            finally:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)
        except VaultError:
            raise
        except Exception:
            raise VaultError("نشست ذخیره نشد. دسترسی نوشتن و فضای دیسک را بررسی کنید.") from None
        self.records, self.active_id = records, active

    def find_phone(self, phone):
        normalized = normalize_phone(phone)
        return next((r for r in self.records.values() if r.phone == normalized), None)

    @property
    def active(self):
        return self.records.get(self.active_id)

    def put(self, session: AuthSession, *, select=False):
        old = self.find_phone(session.phone)
        key = old.id if old else uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        row = SessionRecord(key, session.phone, now, "verified", session)
        records = {**self.records, key: row}
        self._save(records, key if select else (self.active_id or key))
        return row

    def confirm_session(self, key, session):
        """Refresh an existing record, never replace a different account by phone."""
        old = self.records.get(key)
        if not old or not old.session.same_identity(session) or not session.has_usable_access():
            raise VaultError("هویت نشست تأیید نشد؛ اطلاعات قبلی محفوظ است.")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        row = SessionRecord(key, old.phone, now, "verified", session)
        self._save({**self.records, key: row}, self.active_id)
        return row

    def select(self, key):
        if key not in self.records:
            raise VaultError("نشست مورد نظر پیدا نشد.")
        self._save(dict(self.records), key)

    def expire(self, key):
        r = self.records.get(key)
        if r:
            records = {**self.records, key: SessionRecord(r.id, r.phone, r.checked_at, "expired", r.session)}
            self._save(records, self.active_id)

    def remove(self, key):
        records = dict(self.records)
        records.pop(key, None)
        self._save(records, None if self.active_id == key else self.active_id)

    def update_cookies(self, key, session):
        """Refresh only that exact stored account; preserve last verified timestamp."""
        r = self.records.get(key)
        if (r and r.status == "verified" and r.session.same_identity(session)
                and session.has_usable_access() and r.session != session):
            records = {**self.records, key: SessionRecord(r.id, r.phone, r.checked_at, r.status, session)}
            self._save(records, self.active_id)
