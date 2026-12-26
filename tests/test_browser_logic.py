"""Deterministic navigation tests without network or installed browser."""
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from divarscraper.browser import ProviderRestriction, StopRequested, extract, _extraction_browser


class Locator:
    def __init__(self, selector, page):
        self.selector, self.page = selector, page
        self.first = self
    def count(self): return 0
    def all_inner_texts(self): return []
    def wait_for(self, **kwargs): pass
    def inner_text(self, **kwargs): return "آگهی نمونه"
    def evaluate_all(self, _script):
        if self.selector.startswith("a["):
            return ["/v/gABC1234", "/v/عنوان/gABC1234", "/v/gDEF5678"]
        return [("قیمت", "توافقی"), ("شماره تماس", "09000000000")]


class Page:
    def __init__(self, seen, blocked): self.seen, self.blocked = seen, blocked
    def goto(self, url, **kwargs):
        self.url = url
        self.seen.append(url)
        status = 429 if self.blocked and url.endswith("gABC1234") else 200
        return type("Response", (), {"status": status})()
    def locator(self, selector): return Locator(selector, self)


class Context:
    def __init__(self, seen, blocked): self.seen, self.blocked, self.pages = seen, blocked, []
    def new_page(self):
        page = Page(self.seen, self.blocked)
        self.pages.append(page)
        return page


class BrowserLogicTests(TestCase):
    def fixture(self, blocked=False, cancel=False):
        seen, rows, progress = [], [], []
        stop = Event()
        class ImmediateEvent(Event):
            def wait(self, _timeout=None): return self.is_set()
        stop = ImmediateEvent()
        @contextmanager
        def browser(_): yield Context(seen, blocked)
        def add(item):
            rows.append(item)
            if cancel: stop.set()
        with patch("divarscraper.browser.open_browser", browser):
            args = (Path("unused"), "tehran", "آپارتمان", 2, stop, lambda _: None, add, lambda *x: progress.append(x))
            if blocked or cancel:
                with self.assertRaises(ProviderRestriction if blocked else StopRequested): extract(*args)
            else: extract(*args)
        return seen, rows, progress

    def test_visit_each_unique_listing_and_progress(self):
        seen, rows, progress = self.fixture()
        self.assertEqual(len(seen), 3)
        self.assertEqual([x.token for x in rows], ["gABC1234", "gDEF5678"])
        self.assertEqual(progress, [(1, 2, 1), (2, 2, 2)])
        self.assertNotIn("09000000000", str(rows))

    def test_restriction_stops(self):
        seen, rows, progress = self.fixture(blocked=True)
        self.assertEqual(len(seen), 2)
        self.assertEqual(rows, [])
        self.assertEqual(progress, [])

    def test_cancel_keeps_partial(self):
        seen, rows, progress = self.fixture(cancel=True)
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(rows), 1)

    def test_selected_session_isolated(self):
        from tempfile import TemporaryDirectory
        from divarscraper.divar_auth import AuthSession
        seen, paths, injected, updates = [], [], [], []
        session = AuthSession("09120000000", [
            dict(name="sAccessToken", value="fake", domain=".divar.ir", path="/",
                 secure=True, http_only=True, domain_specified=True, expires=None)])
        @contextmanager
        def browser(path):
            paths.append(path)
            context = Context(seen, False)
            context.add_cookies = injected.extend
            context.cookies = lambda: [dict(name="sAccessToken", value="fake",
                domain=".divar.ir", path="/", expires=-1, secure=True, httpOnly=True)]
            yield context
        with TemporaryDirectory() as directory:
            profile = Path(directory) / "guest-profile"
            with patch("divarscraper.browser.open_browser", browser):
                with _extraction_browser(profile, session, updates.append):
                    pass
            self.assertNotEqual(paths[0], profile)
            self.assertFalse(paths[0].exists())
        self.assertEqual(len(injected), 1)
        self.assertEqual(injected[0]["domain"], ".divar.ir")
        self.assertEqual(len(updates), 1)
        self.assertFalse(seen)

    def test_preview_injects_cookies_before_navigation_and_closes(self):
        from tempfile import TemporaryDirectory
        from divarscraper.browser import open_account_browser
        from divarscraper.divar_auth import AuthSession
        events, profiles, updates = [], [], []
        stop = Event()
        session = AuthSession("09120000000", [
            dict(name="sAccessToken", value="fake", domain=".divar.ir", path="/",
                 secure=True, http_only=True, domain_specified=True, expires=None)])
        class PreviewPage(Page):
            def goto(self, url, **kwargs):
                events.append("navigate")
                self.url = url
                return type("Response", (), {"status": 200})()
            def wait_for_timeout(self, ms):
                stop.set()
        @contextmanager
        def browser(path):
            profiles.append(path)
            ctx = Context([], False)
            ctx.pages.append(PreviewPage([], False))
            ctx.add_cookies = lambda cookies: events.append(("cookies", cookies))
            ctx.cookies = lambda: [dict(name="sAccessToken", value="fake",
                                        domain=".divar.ir", path="/", expires=-1,
                                        secure=True, httpOnly=True)]
            yield ctx
            events.append("closed")
        with TemporaryDirectory() as directory:
            with patch("divarscraper.browser.open_browser", browser):
                open_account_browser(Path(directory)/"guest-profile", session, stop, lambda _: None, updates.append)
            self.assertFalse(profiles[0].exists())
        self.assertEqual(events[0][0], "cookies")
        self.assertEqual(events[0][1][0]["value"], "fake")
        self.assertEqual(events[1:], ["navigate", "closed"])


    def test_browser_snapshot_preserves_device_and_cookie_scope(self):
        from divarscraper.browser import _snapshot
        from divarscraper.divar_auth import AuthSession
        session = AuthSession("09120000000", [
            dict(name="sAccessToken", value="fake", domain=".divar.ir", path="/",
                 secure=True, http_only=True, domain_specified=True, expires=None)], "server-id")
        ctx = Context([], False)
        ctx.cookies = lambda: [
            dict(name="sAccessToken", value="fake", domain=".divar.ir", path="/",
                 expires=-1, secure=True, httpOnly=True, sameSite="Lax"),
            dict(name="did", value="server-device", domain="divar.ir", path="/", expires=-1, secure=True),
            dict(name="sAccessToken", value="unrelated", domain="example.org", path="/", expires=-1)]
        fresh = _snapshot(ctx, session)
        self.assertEqual(fresh.device_id, "server-id")
        self.assertEqual(len(fresh.cookies), 2)
        self.assertEqual(fresh.cookies[0]["domain"], "divar.ir")
        self.assertTrue(fresh.has_usable_access())
