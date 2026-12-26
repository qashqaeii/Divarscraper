"""Authenticated contact lookup and per-run session rotation.

Listing pages stay in the browser. A phone is requested only through the
signed-in contact API, one session at a time. A session that meets captcha,
a provider block, or an unrecoverable expiry leaves the rotation until the
next extraction. The same listing is then tried with the next healthy session.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

import requests

from .divar_auth import API, WEB, AuthError, cookie_payload, import_cookie_payload, normalize_phone
from .listings import TOKEN

PLACEHOLDER_CONTACT_UUID = "00000000-0000-0000-0000-000000000000"
CHAT_ACTIONS = frozenset({"OPEN_CHAT", "CHAT", "SEND_MESSAGE", "OPEN_CHAT_PAGE"})
RETRY_STATUSES = frozenset({"captcha", "provider_blocked", "auth_expired"})
FINAL_STATUSES = frozenset({"ok", "chat_only", "unavailable"})
PROVIDER_BLOCKED_CODE = "220018"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class ContactResult:
    phone: str = ""
    status: str = "unavailable"


def contact_uuid_from_detail(detail) -> str:
    if not isinstance(detail, dict):
        return ""
    contact = detail.get("contact") if isinstance(detail.get("contact"), dict) else {}
    action_log = contact.get("action_log") if isinstance(contact.get("action_log"), dict) else {}
    server = action_log.get("server_side_info") if isinstance(action_log.get("server_side_info"), dict) else {}
    info = server.get("info") if isinstance(server.get("info"), dict) else {}
    for raw in (contact.get("contact_uuid"), info.get("contact_uuid")):
        value = str(raw or "").strip()
        if value and value != PLACEHOLDER_CONTACT_UUID:
            return value
    return ""


def _provider_blocked(payload) -> bool:
    def matches(fragment):
        if not isinstance(fragment, dict):
            return False
        code = str(fragment.get("error_code") or fragment.get("errorCode") or "").strip()
        kind = str(fragment.get("type") or "").strip().upper()
        return code == PROVIDER_BLOCKED_CODE and kind == "BLOCKED"

    if not isinstance(payload, dict):
        return False
    return matches(payload) or matches(payload.get("error"))


def _phone_from_payload(payload) -> str:
    for widget in payload.get("widget_list") or []:
        if not isinstance(widget, dict) or widget.get("widget_type") != "UNEXPANDABLE_ROW":
            continue
        data = widget.get("data") if isinstance(widget.get("data"), dict) else {}
        action = data.get("action") if isinstance(data.get("action"), dict) else {}
        if action.get("type") != "CALL_PHONE":
            continue
        raw = (action.get("payload") or {}).get("phone_number") if isinstance(action.get("payload"), dict) else None
        if not raw:
            continue
        try:
            return normalize_phone(raw)
        except AuthError:
            return ""
    return ""


def classify_contact(payload) -> ContactResult:
    if not isinstance(payload, dict):
        return ContactResult()
    hip = payload.get("hip_action") if isinstance(payload.get("hip_action"), dict) else {}
    if str(hip.get("method") or "").upper() == "CAPTCHA":
        return ContactResult(status="captcha")
    phone = _phone_from_payload(payload)
    if phone:
        return ContactResult(phone=phone, status="ok")
    for widget in payload.get("widget_list") or []:
        data = widget.get("data") if isinstance(widget, dict) and isinstance(widget.get("data"), dict) else {}
        action = data.get("action") if isinstance(data.get("action"), dict) else {}
        if str(action.get("type") or "").upper() in CHAT_ACTIONS:
            return ContactResult(status="chat_only")
    return ContactResult()


class ContactClient:
    """One account's cookies. Does not open a browser or solve captcha."""

    def __init__(self, session, http=None):
        self.session = session
        self.http = http or requests.Session()
        self._own = http is None
        if self._own:
            self.http.headers.update({
                "User-Agent": USER_AGENT,
                "Accept-Language": "fa-IR,fa;q=0.9",
                "Origin": WEB,
            })
            import_cookie_payload(self.http.cookies, session.cookies)

    def close(self):
        if self._own:
            self.http.close()

    def exported_session(self):
        if not self._own:
            return None
        fresh = self.session.with_cookies(cookie_payload(self.http.cookies))
        if fresh != self.session and self.session.same_identity(fresh) and fresh.has_usable_access():
            return fresh
        return None

    def lookup(self, token: str) -> ContactResult:
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            return ContactResult()
        referer = f"{WEB}/v/{token}"
        detail = self._json("GET", f"{API}/v8/posts-v2/web/{token}", {
            "accept": "application/json-filled",
            "x-render-type": "CSR",
            "referer": referer,
        })
        if isinstance(detail, ContactResult):
            return detail
        contact_uuid = contact_uuid_from_detail(detail)
        if not contact_uuid:
            return ContactResult()
        payload = self._json("POST", f"{API}/v8/postcontact/web/contact_info_v2/{token}", {
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json",
            "x-render-type": "CSR",
            "referer": referer,
        }, {"contact_uuid": contact_uuid, "tracker_session_id": f"{uuid4()}_{token}_P"})
        if isinstance(payload, ContactResult):
            return payload
        return classify_contact(payload)

    def _json(self, method, url, headers, body=None):
        try:
            response = self.http.request(method, url, headers=headers, json=body,
                                         timeout=(8, 20), allow_redirects=False)
        except requests.RequestException:
            return ContactResult()
        status = response.status_code
        if status in (401, 410):
            return ContactResult(status="auth_expired")
        if status in (403, 429):
            return ContactResult(status="provider_blocked")
        try:
            payload = response.json()
        except (ValueError, TypeError):
            payload = None
        if status == 400 and _provider_blocked(payload):
            return ContactResult(status="provider_blocked")
        if status != 200 or not isinstance(payload, dict):
            return ContactResult()
        return payload


class SessionRotation:
    """Round-robin over locally usable accounts. Retired phones stay out for this run."""

    def __init__(self, sessions, *, rotate=True, refresh=None, on_session=None, on_auth_error=None):
        ordered = []
        seen = set()
        for session in sessions:
            if session.phone in seen:
                continue
            if session.has_usable_access() or session.has_refresh():
                ordered.append(session)
                seen.add(session.phone)
        self.sessions = ordered
        self.rotate = rotate
        self.refresh = refresh
        self.on_session = on_session
        self.on_auth_error = on_auth_error
        self.retired = {}
        self.cursor = 0
        self.last_used = None

    def healthy(self):
        return [session for session in self.sessions if session.phone not in self.retired]

    def pick(self):
        healthy = self.healthy()
        if not healthy:
            return None
        if not self.rotate or len(healthy) == 1:
            chosen = healthy[0]
        else:
            phones = [session.phone for session in healthy]
            if self.last_used in phones:
                index = (phones.index(self.last_used) + 1) % len(phones)
            else:
                index = self.cursor % len(phones)
            chosen = healthy[index]
            self.cursor = (index + 1) % len(phones)
        self.last_used = chosen.phone
        return chosen

    def replace(self, session):
        self.sessions = [session if item.phone == session.phone else item for item in self.sessions]

    def retire(self, phone, reason):
        self.retired[phone] = reason


def _halted(stop):
    if stop is not None and stop.is_set():
        from .browser import StopRequested
        raise StopRequested()


def _pause(stop, pause):
    if pause <= 0:
        return
    if stop is None:
        import time
        time.sleep(pause)
        return
    if stop.wait(pause):
        from .browser import StopRequested
        raise StopRequested()


def fetch_listing_contact(ring: SessionRotation, token: str, *, client_factory=None, stop=None, notify=None, pause=1.2):
    """Try healthy sessions until the listing itself has an answer, or none remain."""
    factory = client_factory or (lambda session: ContactClient(session))
    tried = set()
    refreshed = set()
    while True:
        _halted(stop)
        session = ring.pick()
        if session is None or session.phone in tried:
            return ContactResult(status="exhausted"), None
        _pause(stop, pause)
        if notify:
            notify(f"درخواست شماره با نشست {session.phone}")
        result, session = _lookup(ring, factory, session, token)
        if result.status in FINAL_STATUSES:
            return result, session
        if result.status == "auth_expired" and session.phone not in refreshed and ring.refresh is not None:
            refreshed.add(session.phone)
            try:
                fresh = ring.refresh(session)
            except AuthError as exc:
                exc.phone = session.phone
                if ring.on_auth_error is not None:
                    ring.on_auth_error(exc)
                ring.retire(session.phone, "auth_expired")
                tried.add(session.phone)
                _announce(notify, session.phone, "auth_expired")
                continue
            ring.replace(fresh)
            if ring.on_session is not None:
                ring.on_session(fresh)
            result, session = _lookup(ring, factory, fresh, token)
            if result.status in FINAL_STATUSES:
                return result, session
        reason = result.status if result.status in RETRY_STATUSES else "unavailable"
        ring.retire(session.phone, reason)
        tried.add(session.phone)
        _announce(notify, session.phone, reason)


def _lookup(ring, factory, session, token):
    client = factory(session)
    try:
        result = client.lookup(token)
        updated = client.exported_session()
    finally:
        client.close()
    if updated is not None:
        ring.replace(updated)
        if ring.on_session is not None:
            ring.on_session(updated)
        session = updated
    return result, session


def _announce(notify, phone, reason):
    if notify is None:
        return
    if reason == "captcha":
        notify(f"نشست {phone} به‌خاطر کپچا تا پایان این اجرا کنار گذاشته شد.")
    elif reason == "provider_blocked":
        notify(f"نشست {phone} به‌خاطر محدودیت دیوار تا پایان این اجرا کنار گذاشته شد.")
    elif reason == "auth_expired":
        notify(f"نشست {phone} منقضی است؛ نوبت به نشست بعدی رسید.")
