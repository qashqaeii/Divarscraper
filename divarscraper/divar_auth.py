"""User-initiated Divar sign-in through its existing web authentication service.

No browser is opened, no credential is logged, and no contact/listing API is used.
The consumer authentication contract is not a public third-party SDK: fail closed
if it changes, requires human verification, or rejects a request.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
import math
import re
import time
from http.cookiejar import Cookie

import requests

from . import __version__

API = "https://api.divar.ir"
WEB = "https://divar.ir"
OTP_TTL = 120
MIN_RESEND = 60
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
COOKIE_DOMAINS = {"divar.ir", ".divar.ir", "api.divar.ir", ".api.divar.ir"}
COOKIE_NAMES = {"sAccessToken", "sRefreshToken", "sFrontToken", "csid", "did", "cdid", "player_id", "city", "multi-city", "theme"}


class AuthError(Exception):
    def __init__(self, message, *, expired=False, retry_after=0):
        super().__init__(message)
        self.expired = expired
        self.retry_after = retry_after


def normalize_phone(value):
    phone = re.sub(r"[\s()-]", "", str(value).translate(DIGITS))
    if phone.startswith("+98"):
        phone = "0" + phone[3:]
    elif phone.startswith("0098"):
        phone = "0" + phone[4:]
    elif len(phone) == 10 and phone.startswith("9"):
        phone = "0" + phone
    if not re.fullmatch(r"09[0-9]{9}", phone):
        raise AuthError("شماره موبایل باید ۱۱ رقم و با ۰۹ شروع شود.")
    return phone


def normalize_otp(value):
    code = str(value).translate(DIGITS).strip()
    if not re.fullmatch(r"[0-9]{6}", code):
        raise AuthError("کد تأیید باید ۶ رقم باشد.")
    return code


def _find(data, keys):
    if isinstance(data, dict):
        for key in keys:
            if key in data:
                value = data[key]
                if isinstance(value, dict):
                    wrapped = value.get("str")
                    value = wrapped.get("value") if isinstance(wrapped, dict) else None
                if isinstance(value, str) and value:
                    return value
        for child in data.values():
            if found := _find(child, keys):
                return found
    if isinstance(data, list):
        for child in data:
            if found := _find(child, keys):
                return found
    return None


def _jwt_claims(value):
    """Unverified claims are used only as local consistency/expiry hints."""
    try:
        segment = value.split(".")[1]
        decoded = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
        return decoded if isinstance(decoded, dict) else {}
    except (ValueError, TypeError, IndexError, UnicodeError, AttributeError):
        return {}


def _jwt_expiry(value):
    try:
        exp = _jwt_claims(value)["exp"]
        return float(exp) if not isinstance(exp, bool) and math.isfinite(float(exp)) else None
    except (ValueError, TypeError, IndexError, KeyError, OverflowError):
        return None


def cookie_payload(jar):
    """Only store cookies issued for the exact Divar domains; do not broaden them."""
    result = []
    for c in jar:
        if c.domain not in COOKIE_DOMAINS or c.name not in COOKIE_NAMES or not c.value:
            continue
        if c.expires is not None and c.expires <= time.time():
            continue
        rest = {k.lower(): v for k, v in c._rest.items()}
        result.append(dict(name=c.name, value=c.value, domain=c.domain, path=c.path or "/",
                           expires=c.expires, secure=bool(c.secure), domain_specified=bool(c.domain_specified),
                           http_only="httponly" in rest, same_site=rest.get("samesite")))
    return sorted(result, key=lambda c: (c["name"], c["domain"], c["path"]))


def import_cookie_payload(jar, payload):
    for c in payload:
        if c.get("domain") not in COOKIE_DOMAINS or c.get("name") not in COOKIE_NAMES:
            continue
        if not isinstance(c.get("value"), str) or not c["value"] or not str(c.get("path", "/")).startswith("/"):
            continue
        if c.get("expires") is not None and c["expires"] <= time.time():
            continue
        rest = {"HttpOnly": None} if c.get("http_only") else {}
        if c.get("same_site") in ("Lax", "Strict", "None"):
            rest["SameSite"] = c["same_site"]
        jar.set_cookie(Cookie(0, c["name"], c["value"], None, False, c["domain"],
                              bool(c.get("domain_specified")), c["domain"].startswith("."),
                              c.get("path", "/"), True, bool(c.get("secure")), c.get("expires"),
                              c.get("expires") is None, None, None, rest))


@dataclass(frozen=True)
class AuthSession:
    phone: str
    cookies: list = field(repr=False)
    # Persist only the identifier issued by Divar during this account's login.
    device_id: str | None = field(default=None, repr=False)

    def with_cookies(self, cookies):
        return AuthSession(self.phone, cookies, self.device_id)

    def access_values(self):
        return {c["value"] for c in self.cookies if c.get("name") == "sAccessToken" and c.get("value")}

    def same_identity(self, other):
        if self.phone != other.phone:
            return False
        old, new = self.access_values(), other.access_values()
        if len(old) != 1 or len(new) != 1:
            return False
        a, b = _jwt_claims(next(iter(old))), _jwt_claims(next(iter(new)))
        # Only local consistency hints from tokens already issued by the service.
        # Claims alone never authorize a request or login.
        def claim_phone(claims):
            raw = claims.get("phoneNumber") or claims.get("phone")
            return normalize_phone(raw) if raw else None

        try:
            pa, pb = claim_phone(a), claim_phone(b)
        except AuthError:
            return False
        if any(p is not None and p != self.phone for p in (pa, pb)):
            return False
        if old == new:
            return True
        if a.get("iss") != b.get("iss"):
            return False
        if a.get("sub") or b.get("sub"):
            return bool(a.get("sub") and a.get("sub") == b.get("sub"))
        return bool(pa and pa == pb == self.phone)

    def access_expiry(self):
        expiries = []
        for cookie in self.cookies:
            if cookie.get("name") == "sAccessToken":
                for expiry in (_jwt_expiry(cookie["value"]), cookie.get("expires")):
                    if expiry is not None:
                        expiries.append(expiry)
        return min(expiries, default=None)

    def has_usable_access(self, *, leeway=0):
        """Local eligibility only; not proof of server-side authorization."""
        expiry = self.access_expiry()
        return len(self.access_values()) == 1 and (expiry is None or expiry > time.time() + leeway)

    def has_refresh(self):
        return any(c.get("name") == "sRefreshToken" and c.get("value")
                   and (c.get("expires") is None or c["expires"] > time.time())
                   for c in self.cookies)



class DivarAuthClient:
    """One explicit send and one explicit verification, no automatic retries."""

    def __init__(self, http=None, *, clock=time.monotonic):
        self.http = http or requests.Session()
        self.http.headers.update({"User-Agent": f"Divarscraper/{__version__}",
                                  "Accept-Language": "fa-IR,fa;q=0.9",
                                  "Origin": WEB, "Referer": WEB + "/"})
        self.clock = clock
        self.phone = None
        self.device_id = None
        self.pending = None
        self.deadline = 0

    def close(self):
        self.pending = None
        self.phone = None
        self.http.close()

    def _request(self, method, url, *, headers=None, body=None, warmup=False, refresh=False, consume=False):
        if not (url == WEB + "/s/tehran" or url.startswith(API + "/")):
            raise AuthError("نشانی سرویس احراز هویت معتبر نیست.")
        kwargs = dict(headers=headers or {}, timeout=(8, 20), allow_redirects=False)
        if body is not None:
            kwargs["json"] = body
        try:
            response = self.http.request(method, url, **kwargs)
        except requests.RequestException:
            raise AuthError("ارتباط با دیوار برقرار نشد. اینترنت را بررسی کنید.") from None
        status = response.status_code
        if status in (403, 429):
            delay = 300
            try:
                delay = max(delay, int(response.headers.get("Retry-After", "0")))
            except (TypeError, ValueError):
                pass
            raise AuthError("دیوار درخواست را محدود کرده است؛ کمی صبر کنید و دوباره تلاش کنید.", retry_after=delay)
        if status in (401, 410):
            raise AuthError("نشست یا درخواست تأیید منقضی شده است؛ دوباره وارد شوید.", expired=True)
        if status != 200 and not (refresh and status == 204):
            raise AuthError("دیوار درخواست را تأیید نکرد. بعداً دوباره تلاش کنید.")
        if warmup:
            return {}
        if refresh:
            # Refresh is a cookie protocol, not a JSON response contract.
            return response
        # Report only safe response metadata, never response bodies or credentials.
        content_type = response.headers.get("Content-Type", "").split(";")[0].lower()
        kind = {"text/html": "HTML", "application/json": "JSON", "text/plain": "TEXT"}.get(content_type, "OTHER")
        unknown = f"پاسخ سرویس احراز هویت قابل شناسایی نیست (HTTP {status}, {kind})؛ نشست قبلی حذف نشد."
        try:
            payload = response.json()
        except (ValueError, TypeError):
            raise AuthError(unknown) from None
        if not isinstance(payload, dict):
            raise AuthError(unknown)
        if consume and payload.get("status") == "OK":
            self._apply_front_token(response)
        return payload

    def _apply_front_token(self, response):
        front = response.headers.get("front-token") or response.headers.get("Front-Token")
        if not front:
            return
        if front.lower() == "remove":
            raise AuthError("دیوار نشست را پایان داده است؛ دوباره وارد شوید.", expired=True)
        existing = [c for c in self.http.cookies if c.name == "sFrontToken"
                    and c.domain in {"divar.ir", ".divar.ir"} and c.path == "/"]
        if any(c.value == front and (c.expires is None or c.expires > time.time()) for c in existing):
            return
        # The header is issued for the frontend; never alter access/refresh scope.
        for cookie in existing:
            self.http.cookies.clear(cookie.domain, cookie.path, cookie.name)
        import_cookie_payload(self.http.cookies, [{
            "name": "sFrontToken", "value": front, "domain": "divar.ir", "path": "/",
            "domain_specified": False, "secure": True, "http_only": False,
            "same_site": "Lax", "expires": None,
        }])

    def _page(self, number, fields=None):
        spec = {"page": number, "is_reload": False}
        if fields is not None:
            spec["data"] = {"data": fields, "online_request_response_data": {}}
        return self._request("POST", API + "/v8/auth/open-initiate-page",
                             headers={"Accept": "application/json-divar-filled",
                                      "x-standard-divar-error": "true"},
                             body={"specification": spec})

    @staticmethod
    def _str(value):
        return {"str": {"value": value}}

    def request_code(self, phone):
        phone = normalize_phone(phone)
        self.pending = None
        self.phone = None
        self.device_id = None
        self.http.cookies.clear()
        # HTTP request only, not a browser or browser window.
        self._request("GET", WEB + "/s/tehran", warmup=True)
        self._page(0)
        data = self._page(1, {"phone": self._str(phone)})
        preauth = _find(data, ("pre_auth_session_id", "preAuthSessionId"))
        device = _find(data, ("device_id", "deviceId"))
        if not preauth or not device:
            raise AuthError("دیوار مرحله ورود را تأیید نکرد یا نیازمند بررسی بیشتری است. کد مجدداً درخواست نشد.")
        self.pending = (preauth, device)
        self.device_id = device
        self.phone = phone
        self.deadline = self.clock() + OTP_TTL
        return phone

    def verify_code(self, code):
        code = normalize_otp(code)
        if not self.pending or self.clock() >= self.deadline:
            self.pending = None
            raise AuthError("مهلت کد پایان یافته است. کد تازه دریافت کنید.", expired=True)
        preauth, device = self.pending
        self.pending = None  # even on a failed request, do not replay a one-time code
        # Normal widget transition must explicitly authorize completion.
        page2 = self._page(2, {"phone": self._str(self.phone), "code": self._str(code),
                               "is_legacy": {"boolean": {"value": False}},
                               "pre_auth_session_id": self._str(preauth), "device_id": self._str(device)})
        action = page2.get("action")
        if not isinstance(action, dict) or action.get("type") != "COMPLETE_OTP_AUTHENTICATION":
            raise AuthError("کد تأیید نشد یا دیوار مرحله دیگری درخواست کرده است. کد تازه دریافت کنید.")
        result = self._request("POST", API + "/v8/authenticate/signinup/code/consume",
                               headers={"Accept": "application/json", "rid": "passwordless",
                                        "st-auth-mode": "cookie", "x-standard-divar-error": "true"},
                               body={"preAuthSessionId": preauth, "deviceId": device, "userInputCode": code}, consume=True)
        if result.get("status") != "OK":
            raise AuthError("ورود تأیید نشد. کد تازه دریافت کنید.")
        identity = result.get("user") or {}
        if not isinstance(identity, dict):
            raise AuthError("پاسخ ورود قابل شناسایی نیست.")
        if identity.get("phoneNumber") and normalize_phone(identity["phoneNumber"]) != self.phone:
            raise AuthError("شماره حساب تأییدشده با شماره واردشده مطابقت ندارد.")
        return self._session(self.phone)

    def _session(self, phone):
        cookies = cookie_payload(self.http.cookies)
        if not any(c["name"] == "sAccessToken" for c in cookies):
            raise AuthError("دیوار نشست قابل استفاده صادر نکرد. ورود ثبت نشد.")
        session = AuthSession(phone, cookies, self.device_id)
        if len(session.access_values()) != 1:
            raise AuthError("اطلاعات نشست با یکدیگر سازگار نیستند؛ نشست قبلی حفظ شد.")
        if not session.has_usable_access():
            raise AuthError("نشست صادرشده منقضی است؛ دوباره وارد شوید.", expired=True)
        return session

    def ensure_fresh_session(self, session: AuthSession):
        """Reuse the selected account's locally usable credential; refresh only if needed."""
        if session.has_usable_access():
            return session
        return self.check_session(session)

    def check_session(self, session: AuthSession):
        """One explicit refresh. Unknown response formats need actual fresh cookie evidence."""
        self.http.cookies.clear()
        import_cookie_payload(self.http.cookies, session.cookies)
        self.device_id = session.device_id
        if not session.has_refresh():
            raise AuthError("نشست قابل تمدید نیست. برای تمدید دوباره وارد شوید.", expired=not session.has_usable_access())
        response = self._request("POST", API + "/v8/authenticate/session/refresh",
                                 headers={"Accept": "application/json", "rid": "session", "st-auth-mode": "cookie"},
                                 refresh=True)
        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        body = response.content.strip()
        front = response.headers.get("front-token") or response.headers.get("Front-Token")
        if front and front.lower() == "remove":
            raise AuthError("دیوار نشست را پایان داده است؛ دوباره وارد شوید.", expired=True)
        if content_type == "text/html" or body.startswith(b"<"):
            raise AuthError("صفحه غیرمنتظره از دیوار دریافت شد؛ نشست قبلی حفظ شد.")
        try:
            payload = response.json() if body else None
        except (ValueError, TypeError):
            payload = None
        explicit_ok = body in (b"OK", b'"OK"') or payload == "OK"
        if isinstance(payload, dict):
            status = payload.get("status")
            if status is not None and status != "OK":
                raise AuthError("تمدید نشست از طرف دیوار تأیید نشد؛ نشست قبلی حفظ شد.")
            if (payload.get("error") or payload.get("errors") or payload.get("success") is False
                    or payload.get("action") or payload.get("challenge")):
                raise AuthError("دیوار خطای تمدید نشست برگرداند؛ نشست قبلی حفظ شد.")
            explicit_ok = explicit_ok or status == "OK"

        # requests handles Set-Cookie (including removals, paths and flags) on the
        # original session. Never replay a token from the body or invent a cookie.
        fresh = session.with_cookies(cookie_payload(self.http.cookies))
        if not fresh.has_usable_access():
            raise AuthError("توکن قابل استفاده‌ای از تمدید دریافت نشد؛ نشست قبلی حفظ شد.")
        if not session.same_identity(fresh):
            raise AuthError("هویت نشست پس از تمدید قابل تطبیق نیست؛ نشست قبلی حفظ شد.")
        old_exp, new_exp = session.access_expiry(), fresh.access_expiry()
        renewed = (session.access_values() != fresh.access_values()
                   or (old_exp is not None and new_exp is not None and new_exp > old_exp))
        if not explicit_ok and not renewed:
            # Expose safe metadata only; never log raw JSON, cookies or headers.
            kind = {"application/json": "JSON", "text/plain": "TEXT"}.get(content_type, "OTHER")
            raise AuthError(f"تمدید نشست تأیید نشد (HTTP {response.status_code}, {kind})؛ توکن تازه دریافت نشد و نشست قبلی حفظ شد.")
        self._apply_front_token(response)
        return session.with_cookies(cookie_payload(self.http.cookies))
