"""Auth contract tests use synthetic responses exclusively; no SMS/network."""
import unittest
import base64
import json
import time
from requests.cookies import RequestsCookieJar
from divarscraper.divar_auth import AuthError, AuthSession, DivarAuthClient, normalize_phone, normalize_otp, cookie_payload, import_cookie_payload

PHONE = "09120000000"

class FakeResponse:
    def __init__(self, value=None, status=200, headers=None):
        self.payload = value if value is not None else {}
        self.status_code = status
        self.content = b"{}"
        self.headers = headers or {}
    def json(self):
        return self.payload

class FakeHttp:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []
        self.headers = {}
        self.cookies = RequestsCookieJar()
    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        response = next(self.responses)
        if callable(response):
            return response(self)
        return response
    def close(self):
        pass

def issued(http):
    http.cookies.set("sAccessToken", "test-token", domain=".divar.ir", path="/", secure=True, rest={"HttpOnly": None})
    http.cookies.set("sRefreshToken", "test-refresh", domain=".divar.ir", path="/", secure=True, rest={"HttpOnly": None})
    http.cookies.set("sAccessToken", "untrusted", domain="unrelated.example", path="/")
    return FakeResponse({"status": "OK", "user": {"phoneNumber": PHONE}})

def flow(*tail):
    return [FakeResponse(), FakeResponse(), FakeResponse({"pre_auth_session_id": {"str": {"value": "pre"}}, "device_id": "device"}), *tail]

class AuthTests(unittest.TestCase):
    def test_number_and_code_validation(self):
        self.assertEqual(normalize_phone("+۹۸ ۹۱۲ ۰۰۰ ۰۰۰۰"), PHONE)
        self.assertEqual(normalize_otp("۱۲۳۴۵۶"), "123456")
        for bad in ("123", "abcdef", "+12345"):
            with self.assertRaises(AuthError):
                normalize_otp(bad)
        with self.assertRaises(AuthError):
            normalize_phone("12345")

    def test_normal_flow_and_refresh(self):
        http = FakeHttp(flow(FakeResponse({"action": {"type": "COMPLETE_OTP_AUTHENTICATION"}}), issued))
        client = DivarAuthClient(http)
        self.assertEqual(client.request_code(PHONE), PHONE)
        self.assertEqual(len(http.calls), 3)
        result = client.verify_code("123456")
        self.assertEqual(len(http.calls), 5)
        self.assertEqual(result.device_id, "device")
        self.assertEqual([x[2]["json"]["specification"]["page"] for x in http.calls[1:4]], [0,1,2])
        self.assertTrue(http.calls[-1][1].endswith("/code/consume"))
        self.assertEqual({c["name"] for c in result.cookies}, {"sAccessToken", "sRefreshToken"})
        self.assertTrue(all(c["domain"] == ".divar.ir" for c in result.cookies))
        self.assertNotIn("test-token", repr(result))
        self.assertTrue(all(not call[2]["allow_redirects"] for call in http.calls))
        refresh_http = FakeHttp([FakeResponse({"status": "OK"})])
        self.assertEqual(DivarAuthClient(refresh_http).check_session(result).phone, PHONE)
        self.assertEqual(len(refresh_http.calls), 1)

    def test_restriction_stops_before_consume(self):
        http = FakeHttp(flow(FakeResponse(status=429, headers={"Retry-After": "600"})))
        client = DivarAuthClient(http)
        client.request_code(PHONE)
        with self.assertRaises(AuthError) as err:
            client.verify_code("123456")
        self.assertEqual(err.exception.retry_after, 600)
        self.assertEqual(len(http.calls), 4)
        with self.assertRaises(AuthError):
            client.verify_code("123456")
        self.assertEqual(len(http.calls), 4)

    def test_no_completion_action_means_no_consume(self):
        http = FakeHttp(flow(FakeResponse({"action": {"type": "OTHER"}})))
        client = DivarAuthClient(http)
        client.request_code(PHONE)
        with self.assertRaises(AuthError):
            client.verify_code("123456")
        self.assertEqual(len(http.calls), 4)

    def test_expired_code_no_api_call(self):
        now = [0]
        http = FakeHttp(flow())
        client = DivarAuthClient(http, clock=lambda: now[0])
        client.request_code(PHONE)
        now[0] = 1000
        with self.assertRaises(AuthError) as ctx:
            client.verify_code("123456")
        self.assertTrue(ctx.exception.expired)
        self.assertEqual(len(http.calls), 3)

    def test_account_mismatch_rejected(self):
        def mismatch(http):
            issued(http)
            return FakeResponse({"status": "OK", "user": {"phoneNumber": "09121111111"}})
        http = FakeHttp(flow(FakeResponse({"action": {"type": "COMPLETE_OTP_AUTHENTICATION"}}), mismatch))
        client = DivarAuthClient(http)
        client.request_code(PHONE)
        with self.assertRaises(AuthError):
            client.verify_code("123456")

    def test_refresh_rejection_is_expired(self):
        http = FakeHttp(flow(FakeResponse({"action": {"type":"COMPLETE_OTP_AUTHENTICATION"}}), issued))
        client = DivarAuthClient(http)
        client.request_code(PHONE)
        record = client.verify_code("123456")
        http = FakeHttp([FakeResponse(status=401)])
        with self.assertRaises(AuthError) as ctx:
            DivarAuthClient(http).check_session(record)
        self.assertTrue(ctx.exception.expired)
        self.assertEqual(len(http.calls), 1)

    def test_frontend_token_from_successful_response_is_available_to_browser(self):
        from divarscraper.browser import _browser_cookies
        def issued_front(http):
            response = issued(http)
            response.headers["front-token"] = "synthetic-frontend-token"
            return response
        http = FakeHttp(flow(FakeResponse({"action": {"type": "COMPLETE_OTP_AUTHENTICATION"}}), issued_front))
        client = DivarAuthClient(http)
        client.request_code(PHONE)
        result = client.verify_code("123456")
        front = next(c for c in _browser_cookies(result) if c["name"] == "sFrontToken")
        self.assertEqual(front["value"], "synthetic-frontend-token")
        self.assertEqual(front["domain"], "divar.ir")
        self.assertFalse(front["httpOnly"])
        self.assertTrue(front["secure"])

    def test_plain_ok_refresh_and_unknown_body_preserve_fail_closed(self):
        def plain(http):
            resp = FakeResponse(headers={"front-token": "front-refreshed"})
            resp.content = b"OK\n"
            def not_json(): raise ValueError()
            resp.json = not_json
            return resp
        client = DivarAuthClient(FakeHttp(flow(FakeResponse({"action": {"type": "COMPLETE_OTP_AUTHENTICATION"}}), issued)))
        client.request_code(PHONE)
        session = client.verify_code("123456")
        refreshed = DivarAuthClient(FakeHttp([plain])).check_session(session)
        self.assertTrue(any(c["name"] == "sFrontToken" and c["value"] == "front-refreshed" for c in refreshed.cookies))
        resp = plain(None)
        resp.content = b"<html>not an auth response</html>"
        with self.assertRaises(AuthError) as ctx:
            DivarAuthClient(FakeHttp([resp])).check_session(session)
        self.assertFalse(ctx.exception.expired)

    def test_blank_refresh_body_without_renewal_is_inconclusive(self):
        session = fixture_session()
        response = FakeResponse()
        response.content = b" \n"
        with self.assertRaises(AuthError) as ctx:
            DivarAuthClient(FakeHttp([response])).check_session(session)
        self.assertFalse(ctx.exception.expired)

    def test_refresh_accepts_changed_cookie_independent_of_json_shape(self):
        for value, body, status in ((None, b"", 204), (None, b"", 200),
                                    ([1], b"[1]", 200), (None, b"null", 200),
                                    ("success", b'"success"', 200)):
            with self.subTest(body=body, status=status):
                old = fixture_session(expiry=time.time()-100)
                def renew(http):
                    http.cookies.set("sAccessToken", token(time.time()+600),
                                     domain=".divar.ir", path="/", secure=True, rest={"HttpOnly": None})
                    resp = FakeResponse(value, status, {"Content-Type": "application/json"})
                    resp.content = body
                    return resp
                client = DivarAuthClient(FakeHttp([renew]))
                fresh = client.ensure_fresh_session(old)
                self.assertTrue(fresh.has_usable_access())
                self.assertNotEqual(old.access_values(), fresh.access_values())
                self.assertEqual(fresh.device_id, old.device_id)

    def test_no_request_for_current_access(self):
        http = FakeHttp([])
        old = fixture_session()
        self.assertIs(DivarAuthClient(http).ensure_fresh_session(old), old)
        self.assertEqual(http.calls, [])

    def test_unknown_body_without_new_access_rejected(self):
        old = fixture_session()
        for value in ([], {}, 1, "unexpected"):
            http = FakeHttp([FakeResponse(value, headers={"Content-Type": "application/json"})])
            with self.assertRaises(AuthError) as ctx:
                DivarAuthClient(http).check_session(old)
            self.assertFalse(ctx.exception.expired)

    def test_explicit_error_and_account_change_rejected_even_with_new_cookie(self):
        for subject, payload in (("other", {"status": "OK"}),
                                 ("account", {"status": "ERROR"}),
                                 ("account", {"error": "fixture"}),
                                 ("account", {"action": "VERIFY"})):
            old = fixture_session()
            def renewed(http):
                http.cookies.set("sAccessToken", token(time.time()+900, subject),
                                 domain=".divar.ir", path="/")
                return FakeResponse(payload)
            with self.subTest(subject=subject, payload=payload):
                with self.assertRaises(AuthError):
                    DivarAuthClient(FakeHttp([renewed])).check_session(old)

    def test_refresh_removal_and_rate_limit(self):
        old = fixture_session()
        for response, expired in ((FakeResponse([], headers={"front-token": "remove"}), True),
                                  (FakeResponse(status=429, headers={"Retry-After": "600"}), False)):
            http = FakeHttp([response])
            with self.assertRaises(AuthError) as ctx:
                DivarAuthClient(http).check_session(old)
            self.assertEqual(ctx.exception.expired, expired)
            self.assertEqual(len(http.calls), 1)

    def test_same_account_phone_claim_without_subject(self):
        def phone_token(phone, expiry):
            data = base64.urlsafe_b64encode(json.dumps({"phoneNumber": phone, "exp": expiry}).encode()).decode().rstrip("=")
            return "fixture." + data + ".signature"
        old = fixture_session()
        def account_with(phone, expiry):
            jar = RequestsCookieJar()
            jar.set("sAccessToken", phone_token(phone, expiry), domain=".divar.ir", path="/")
            return old.with_cookies(cookie_payload(jar))
        a = account_with(PHONE, time.time()+60)
        self.assertTrue(a.same_identity(account_with(PHONE, time.time()+120)))
        self.assertFalse(a.same_identity(account_with("09121111111", time.time()+120)))

    def test_cookie_metadata_and_same_name_different_scope_preserved(self):
        jar = RequestsCookieJar()
        jar.set("did", "one", domain=".divar.ir", path="/", secure=True, rest={"HttpOnly": None, "SameSite": "Lax"})
        jar.set("did", "two", domain="api.divar.ir", path="/v8")
        jar.set("did", "ignored", domain="example.org", path="/")
        jar.set("city", "tehran", domain=".divar.ir", path="/")
        payload = cookie_payload(jar)
        self.assertEqual(len(payload), 3)
        restored = RequestsCookieJar()
        import_cookie_payload(restored, payload)
        self.assertEqual(cookie_payload(restored), payload)


def token(expiry, subject="account"):
    data = base64.urlsafe_b64encode(json.dumps({"sub": subject, "iss": "fixture", "exp": expiry}).encode()).decode().rstrip("=")
    return "fixture." + data + ".signature"


def fixture_session(expiry=None):
    jar = RequestsCookieJar()
    jar.set("sAccessToken", token(time.time()+600 if expiry is None else expiry),
            domain=".divar.ir", path="/", secure=True, rest={"HttpOnly": None})
    jar.set("sRefreshToken", "fixture-refresh", domain=".divar.ir", path="/", secure=True)
    return AuthSession(PHONE, cookie_payload(jar), "fixture-device")
