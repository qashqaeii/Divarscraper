"""Offline browser integration: all requests go to synthetic, in-memory HTML."""
import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch
from playwright.sync_api import sync_playwright
from divarscraper.browser import ProviderRestriction, StopRequested, extract

SEARCH = '<a href="/v/آگهی/gABC1234">نمونه اول</a><a href="/v/gABC1234">تکراری</a><a href="/v/gDEF5678">نمونه دوم</a>'
DETAIL = '<h1>محصول نمونه</h1><div class="kt-unexpandable-row"><span class="kt-unexpandable-row__title">قیمت</span><span class="kt-unexpandable-row__value">۱۰۰ تومان</span></div>'


@unittest.skipUnless(os.environ.get("DIVARSCRAPER_RUN_BROWSER_TESTS") == "1", "Enable optional offline Chromium tests")
class BrowserFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        executable = os.environ.get("TEST_CHROMIUM_EXECUTABLE")
        if not executable and not Path(cls.pw.chromium.executable_path).exists():
            cls.pw.stop()
            raise RuntimeError("Install Playwright Chromium for offline browser tests")
        try:
            cls.browser = cls.pw.chromium.launch(headless=True, executable_path=executable)
        except Exception:
            cls.pw.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def run_fixture(self, blocked=False, cancel=False):
        seen, rows, progress = [], [], []
        stop = Event()

        @contextmanager
        def test_browser(_):
            ctx = self.browser.new_context()
            def handle(route):
                url = route.request.url
                seen.append(url)
                if url.startswith("https://divar.ir/s/tehran?"):
                    route.fulfill(status=200, content_type="text/html; charset=utf-8", body=SEARCH)
                elif url == "https://divar.ir/v/gABC1234":
                    route.fulfill(status=429 if blocked else 200, content_type="text/html; charset=utf-8", body=DETAIL)
                elif url == "https://divar.ir/v/gDEF5678":
                    route.fulfill(status=200, content_type="text/html; charset=utf-8", body=DETAIL)
                else:
                    route.abort()
            ctx.route("**/*", handle)
            try:
                yield ctx
            finally:
                ctx.close()

        def receive(item):
            rows.append(item)
            if cancel:
                stop.set()

        with patch("divarscraper.browser.open_browser", test_browser):
            if blocked or cancel:
                with self.assertRaises(ProviderRestriction if blocked else StopRequested):
                    extract(Path("unused"), "tehran", "آگهی", 2, stop, lambda _: None, receive, lambda *x: progress.append(x))
            else:
                extract(Path("unused"), "tehran", "آگهی", 2, stop, lambda _: None, receive, lambda *x: progress.append(x))
        return seen, rows, progress

    def test_each_unique_ad_and_progress(self):
        seen, rows, progress = self.run_fixture()
        self.assertEqual([x.token for x in rows], ["gABC1234", "gDEF5678"])
        self.assertEqual(rows[0].price, "قیمت: 100 تومان")
        self.assertEqual(progress, [(1, 2, 1), (2, 2, 2)])
        self.assertEqual(seen.count("https://divar.ir/v/gABC1234"), 1)

    def test_provider_restriction_stops_without_next_request(self):
        seen, rows, _ = self.run_fixture(blocked=True)
        self.assertFalse(rows)
        self.assertNotIn("https://divar.ir/v/gDEF5678", seen)

    def test_cancellation_keeps_partial_results(self):
        seen, rows, _ = self.run_fixture(cancel=True)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("https://divar.ir/v/gDEF5678", seen)


    def test_preview_browser_accepts_provider_cookie_before_request(self):
        from tempfile import TemporaryDirectory
        from divarscraper.browser import open_account_browser
        from divarscraper.divar_auth import AuthSession
        stop = Event()
        seen = []
        session = AuthSession("09120000000", [
            dict(name="sAccessToken", value="fixture-access", domain=".divar.ir", path="/",
                 secure=True, http_only=True, domain_specified=True, expires=None),
            dict(name="sFrontToken", value="fixture-front", domain="divar.ir", path="/",
                 secure=True, http_only=False, domain_specified=False, expires=None),
        ])
        @contextmanager
        def test_browser(_):
            ctx = self.browser.new_context()
            def handle(route):
                if route.request.url == "https://divar.ir/s/tehran":
                    seen.append(route.request.all_headers().get("cookie", ""))
                    route.fulfill(status=200, content_type="text/html; charset=utf-8", body=SEARCH)
                    stop.set()
                else:
                    route.abort()
            ctx.route("**/*", handle)
            try:
                yield ctx
            finally:
                ctx.close()
        with TemporaryDirectory() as directory:
            with patch("divarscraper.browser.open_browser", test_browser):
                open_account_browser(Path(directory)/"guest-profile", session, stop, lambda _: None)
        self.assertEqual(len(seen), 1)
        self.assertIn("sAccessToken=fixture-access", seen[0])
        self.assertIn("sFrontToken=fixture-front", seen[0])


if __name__ == "__main__":
    unittest.main()
