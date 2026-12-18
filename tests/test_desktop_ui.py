"""Offline and synthetic UI regressions; no network or real Divar session."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QFontDatabase
from PySide6.QtWidgets import QApplication, QDialog
from divarscraper.__main__ import MainWindow
from divarscraper.launcher import BrowserSetupDialog
from divarscraper.listings import Listing
from divarscraper.theme import asset, install_theme


class DesktopUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        install_theme(cls.app)

    def settle(self, condition, timeout=4):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.app.processEvents()
        self.assertTrue(condition())

    def test_artwork_and_font(self):
        for name in ("app-icon.png", "dashboard-cover.jpg", "setup-cover.jpg",
                     "divar-source.png", "installer-small.bmp", "installer-wizard.bmp"):
            self.assertFalse(QPixmap(str(asset(name))).isNull(), name)
        self.assertIn("Vazirmatn", QFontDatabase.families())
        self.assertTrue(asset("Vazirmatn-OFL.txt").is_file())
        self.assertTrue(asset("app-icon.ico").is_file())

    def test_navigation_search_and_result_views(self):
        with TemporaryDirectory() as directory:
            w = MainWindow(Path(directory) / "profile")
            w.show()
            self.app.processEvents()
            try:
                self.assertEqual(w.pages.count(), 7)
                self.assertEqual(w.layoutDirection(), Qt.LayoutDirection.RightToLeft)
                self.assertEqual(w.menu.currentRow(), 0)
                w.menu.setCurrentRow(1)
                self.assertTrue(w.slug.isHidden())
                w.city.setCurrentIndex(w.city.count() - 1)
                self.assertFalse(w.slug.isHidden())
                self.assertTrue(w.slug.isEnabled())
                w.on_progress(2, 5, 1)
                self.assertEqual(w.progress_value.text(), "2 / 5")
                self.assertEqual(w.bar.value(), 2)
                w.menu.setCurrentRow(2)
                self.assertEqual(w.result_view.currentIndex(), 0)
                self.assertFalse(w.export.isEnabled())
                w.append_result(Listing("test001", "https://divar.ir/v/test001", "آگهی آزمایشی", "tehran"))
                self.assertEqual(w.result_view.currentIndex(), 1)
                self.assertEqual(w.table.rowCount(), 1)
                self.assertEqual(w.dashboard_count.text(), "1")
                self.assertTrue(w.export.isEnabled())
                w.table.setCurrentCell(0, 0)
                self.assertTrue(w.open.isEnabled())
                w.resize(820, 570)
                self.app.processEvents()
                self.assertEqual(w.sidebar.width(), 200)
                w.menu.setCurrentRow(6)
                self.assertEqual(w.pages.currentIndex(), 6)
            finally:
                w.close()

    def test_setup_progress_and_success(self):
        def fake_install(progress, cancelled):
            progress(-1, "connecting")
            progress(48, "downloading")
            progress(100, "ready")
            return Path("chrome.exe")
        dialog = BrowserSetupDialog()
        with patch("divarscraper.launcher.install_chrome", fake_install):
            dialog.show()
            dialog.start.click()
            self.settle(lambda: dialog.worker is None)
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.progress.value(), 100)

    def test_setup_failure_can_retry(self):
        dialog = BrowserSetupDialog()
        with patch("divarscraper.launcher.install_chrome", side_effect=ValueError("test")):
            dialog.show()
            dialog.start.click()
            self.settle(lambda: dialog.worker is None)
            self.assertTrue(dialog.start.isEnabled())
            self.assertEqual(dialog.start.text(), "تلاش مجدد")
            self.assertTrue(dialog.isVisible())
            dialog.reject()

    def test_setup_cancel_waits_for_worker(self):
        started = Event()
        def fake_install(progress, cancelled):
            started.set()
            while not cancelled():
                time.sleep(.01)
            raise InterruptedError()
        dialog = BrowserSetupDialog()
        with patch("divarscraper.launcher.install_chrome", fake_install):
            dialog.show()
            dialog.start.click()
            try:
                self.settle(started.is_set)
                dialog.reject()
                self.assertFalse(dialog.cancel.isEnabled())
                self.settle(lambda: dialog.worker is None)
                self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
                self.assertFalse(dialog.isVisible())
            finally:
                if dialog.worker:
                    dialog.worker.requestInterruption()
                    dialog.worker.wait(1000)

    def test_api_login_modal_and_saved_account_table(self):
        from divarscraper.login_dialog import LoginDialog, AuthThrottle, CheckDialog
        from divarscraper.session_vault import SessionVault
        from test_session_vault import TestProtector, sample
        calls = []
        class FakeClient:
            def request_code(self, phone):
                calls.append(("request", phone))
                return phone
            def verify_code(self, code):
                calls.append(("verify", code))
                return sample()
            def check_session(self, session):
                calls.append(("check", session.phone))
                return session
            def close(self):
                pass
        with TemporaryDirectory() as directory:
            w = MainWindow(Path(directory) / "profile")
            w.vault = SessionVault(Path(directory)/"s.vault", TestProtector())
            throttle = AuthThrottle()
            dialog = LoginDialog(w.vault, throttle, w, client_factory=FakeClient)
            dialog.show()
            try:
                self.assertFalse(dialog.primary.isEnabled())
                dialog.phone.setText("۰۹۱۲۰۰۰۰۰۰۰")
                dialog.consent.setChecked(True)
                self.assertTrue(dialog.primary.isEnabled())
                dialog.primary.click()
                self.settle(lambda: dialog.worker is None)
                self.assertEqual(dialog.phase, "otp")
                self.assertTrue(dialog.otp.isVisible())
                self.assertFalse(dialog.primary.isEnabled())
                dialog.otp.setText("۱۲۳۴۵۶")
                self.assertTrue(dialog.primary.isEnabled())
                dialog.primary.click()
                self.settle(lambda: dialog.worker is None)
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                self.assertIsNotNone(w.vault.active)
                w.refresh_profile_status()
                self.assertEqual(w.sessions_table.rowCount(), 1)
                self.assertEqual(w.sessions_table.item(0, 0).text(), "09120000000")
                self.assertEqual(w.sessions_table.item(0, 1).text(), w.vault.active.short_id)
                self.assertNotIn("fake-credential", w.sessions_table.item(0, 1).text())
                checker = CheckDialog(w.vault, w.vault.active, AuthThrottle(), w, client_factory=FakeClient)
                checker.show()
                checker.action.click()
                self.settle(lambda: checker.worker is None)
                self.assertTrue(checker.updated)
                checker.done.click()
                self.assertEqual(calls, [("request", "09120000000"), ("verify", "123456"), ("check", "09120000000")])
            finally:
                dialog.close()
                w.close()
