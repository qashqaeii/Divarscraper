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

    def test_multi_resolution_application_icon(self):
        import struct
        from divarscraper.theme import application_icon
        data = asset("app-icon.ico").read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", data)
        self.assertEqual((reserved, kind), (0, 1))
        frames = set()
        for i in range(count):
            width, height, _, _, _, _, length, offset = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
            frames.add((width or 256, height or 256))
            self.assertLessEqual(offset + length, len(data))
        self.assertEqual(frames, {(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)})
        icon = application_icon()
        self.assertFalse(icon.isNull())
        for size in (16, 32, 48, 256):
            self.assertFalse(icon.pixmap(size, size).isNull())
        self.assertFalse(self.app.windowIcon().isNull())

    def test_navigation_search_and_result_views(self):
        with TemporaryDirectory() as directory:
            w = MainWindow(Path(directory) / "profile")
            w.show()
            self.app.processEvents()
            try:
                self.assertEqual(w.pages.count(), 6)
                self.assertEqual(w.layoutDirection(), Qt.LayoutDirection.RightToLeft)
                self.assertEqual(w.menu.currentRow(), 0)
                w.menu.setCurrentRow(1)
                self.assertFalse(hasattr(w, "slug"))
                self.assertEqual(w.city_slugs[str(w.city.currentData())], "tehran")
                w.city.setCurrentIndex(w.city.findText("پردیس"))
                self.assertEqual(w.city_slugs[str(w.city.currentData())], "pardis")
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
                w.menu.setCurrentRow(5)
                self.assertEqual(w.pages.currentIndex(), 5)
            finally:
                w.close()

    def test_live_extraction_table_shares_current_results_and_resets(self):
        with TemporaryDirectory() as directory:
            w = MainWindow(Path(directory) / "profile")
            w.show()
            w.menu.setCurrentRow(1)
            try:
                self.assertIs(w.live_table.model(), w.table.model())
                self.assertEqual(w.live_table.model().rowCount(), 0)
                for token in ("test001", "test002"):
                    w.append_result(Listing(token, f"https://divar.ir/v/{token}", token, "tehran"))
                self.assertEqual(w.live_table.model().rowCount(), 2)
                self.assertEqual(w.live_table.model().index(1, 0).data(), "test002")
                self.assertEqual(w.live_count.text(), "2 آگهی")
                self.assertTrue(w.live_empty.isHidden())
                w.query.setText("آگهی آزمایشی")
                w.permission.setChecked(True)
                w.fetch_phones.setChecked(False)
                from PySide6.QtWidgets import QMessageBox
                with patch.object(w, "launch"), patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    w.start_search()
                self.assertTrue(w.search_form_card.isHidden())
                self.assertEqual(w.live_table.model().rowCount(), 0)
                self.assertEqual(w.live_count.text(), "۰ آگهی")
                self.assertFalse(w.live_empty.isHidden())
                w.append_result(Listing("test003", "https://divar.ir/v/test003", "آگهی جدید", "tehran"))
                self.assertEqual(w.live_table.model().rowCount(), 1)
                self.assertEqual(w.table.rowCount(), 1)
                w.search_form_toggle.click()
                self.assertFalse(w.search_form_card.isHidden())
            finally:
                w.close()

    def test_selected_city_supplies_slug_without_manual_field(self):
        with TemporaryDirectory() as directory:
            w = MainWindow(Path(directory) / "profile")
            try:
                w.query.setText("آگهی آزمایشی")
                w.permission.setChecked(True)
                w.fetch_phones.setChecked(False)
                w.province.setCurrentIndex(w.province.findText("تهران"))
                w.city.setCurrentIndex(w.city.findText("پاکدشت"))
                self.assertEqual(w.city_slugs[str(w.city.currentData())], "pakdasht")
                self.assertFalse(hasattr(w, "slug"))
                with patch.object(w, "launch") as launch:
                    w.start_search()
                    launch.assert_called_once_with(("pakdasht", "آگهی آزمایشی", w.limit.value()), [])
                w.province.setCurrentIndex(w.province.findText("خراسان شمالی"))
                w.city.setCurrentIndex(w.city.findText("اسفراین"))
                self.assertEqual(w.city_slugs[str(w.city.currentData())], "esfarayen")
            finally:
                w.close()

    def test_webscraper_password_login_dialog_keeps_password_out_of_state(self):
        from PySide6.QtWidgets import QLineEdit
        with TemporaryDirectory() as directory:
            w = MainWindow(Path(directory) / "profile")
            try:
                history = w.history
                with patch.object(history, "request") as request, \
                        patch.object(history.state, "save", return_value=True), \
                        patch.object(history, "flush"):
                    history.connect_account()
                    dialog = history.login_dialog
                    self.assertEqual(dialog.password.echoMode(), QLineEdit.EchoMode.Password)
                    dialog.phone.setText("09123456789")
                    dialog.password.setText("demo-password")
                    dialog.send()
                    self.assertEqual(dialog.password.text(), "")
                    self.assertTrue(dialog.busy)
                    args, kwargs = request.call_args
                    self.assertEqual(args[:2], ("POST", "auth/password/"))
                    self.assertTrue(kwargs["public"])
                    self.assertEqual(kwargs["form"], {"phone": "09123456789", "password": "demo-password"})
                    kwargs["on_error"](401, {"error": "رمز نامعتبر"})
                    self.assertFalse(dialog.busy)
                    self.assertIn("رمز نامعتبر", dialog.feedback.text())
                    self.assertEqual(history.state.token, "")
                    dialog.password.setText("demo-password")
                    dialog.send()
                    args, _ = request.call_args
                    args[2]({"token": "dvh_" + "a" * 43, "id": "123", "name": "user"})
                    self.assertIsNone(history.login_dialog)
                    self.assertEqual(history.state.token, "dvh_" + "a" * 43)
                    self.assertEqual(history.state.owner, "123")
                    self.assertEqual(history.state.name, "user")
                    self.assertNotIn("demo-password", repr(vars(history.state)))
            finally:
                w.close()

    def test_saved_history_keeps_live_results_unchanged(self):
        with TemporaryDirectory() as directory:
            w = MainWindow(Path(directory) / "profile")
            try:
                w.append_result(Listing("test001", "https://divar.ir/v/test001", "نتیجه زنده", "tehran"))
                w.show_history_result({"id": "ef895988-93d6-4efb-950b-37b05cda192e",
                    "query": "آزمایش", "finished_at": "2026-01-01T10:00:00+00:00",
                    "records": [{"title": "قدیمی", "url": "https://divar.ir/v/test002", "city": "shiraz"}]})
                self.assertEqual(w.menu.currentRow(), 2)
                self.assertEqual(w.results_mode.currentIndex(), 1)
                self.assertEqual(w.archived_results.table.rowCount(), 1)
                self.assertEqual(w.rows[0].title, "نتیجه زنده")
                self.assertEqual(w.table.rowCount(), 1)
                w.show_history_result(None)
                self.assertEqual(w.results_mode.currentIndex(), 0)
                self.assertTrue(w.export.isEnabled())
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
                checker.close_button.click()
                self.assertFalse(checker.isVisible())
                self.assertEqual(checker.result(), QDialog.DialogCode.Rejected)
                self.assertEqual(calls, [("request", "09120000000"), ("verify", "123456"), ("check", "09120000000")])
            finally:
                dialog.close()
                w.close()

    def test_check_dialog_closes_after_error_and_after_inflight_request(self):
        from divarscraper.divar_auth import AuthError
        from divarscraper.login_dialog import CheckDialog, AuthThrottle
        from divarscraper.session_vault import SessionVault
        from test_session_vault import TestProtector, sample
        started, release = Event(), Event()
        class FailingClient:
            def check_session(self, session):
                started.set()
                if not release.wait(2):
                    raise AssertionError("test timed out")
                raise AuthError("پاسخ سرویس احراز هویت قابل شناسایی نیست.")
            def close(self):
                pass
        with TemporaryDirectory() as directory:
            vault = SessionVault(Path(directory)/"s.vault", TestProtector())
            record = vault.put(sample())
            checker = CheckDialog(vault, record, AuthThrottle(), client_factory=FailingClient)
            checker.show()
            checker.action.click()
            self.settle(started.is_set)
            release.set()
            self.settle(lambda: checker.worker is None)
            self.assertTrue(checker.close_button.isEnabled())
            self.assertTrue(checker.action.isEnabled())
            self.assertTrue(checker.isVisible())
            checker.close_button.click()
            self.assertFalse(checker.isVisible())
            self.assertEqual(vault.active.id, record.id)
            self.assertEqual(vault.active.status, "verified")

            started.clear()
            release.clear()
            checker = CheckDialog(vault, record, AuthThrottle(), client_factory=FailingClient)
            checker.show()
            checker.action.click()
            self.settle(started.is_set)
            checker.close_button.click()
            self.assertTrue(checker.closing)
            release.set()
            self.settle(lambda: not checker.isVisible())
            self.assertIsNone(checker.worker)

    def test_login_opens_exact_new_account_and_window_closes_once(self):
        from divarscraper.session_vault import SessionVault
        from test_session_vault import TestProtector, sample
        from unittest.mock import Mock
        started, finished = Event(), Event()
        handed_off = []
        def fake_preview(path, session, stop, notify, updated):
            handed_off.append(session)
            started.set()
            stop.wait(3)
            finished.set()
            return "مرورگر بسته شد."
        with TemporaryDirectory() as directory:
            w = MainWindow(Path(directory)/"profile")
            w.vault = SessionVault(Path(directory)/"s.vault", TestProtector())
            old = w.vault.put(sample())
            new = sample("09121111111", "other-fake-credential")
            dialog = Mock()
            def login():
                dialog.saved_record = w.vault.put(new, select=True)
                return QDialog.DialogCode.Accepted
            dialog.exec.side_effect = login
            w.show()
            try:
                with patch("divarscraper.__main__.LoginDialog", return_value=dialog), patch("divarscraper.__main__.open_account_browser", side_effect=fake_preview):
                    w.start_login()
                    self.settle(started.is_set)
                    self.assertNotEqual(w.vault.active.id, old.id)
                    self.assertEqual(w.vault.active.phone, new.phone)
                    self.assertEqual(handed_off, [new])
                    self.assertEqual(w.open_divar.text(), "بستن مرورگر")
                    self.assertFalse(w.start.isEnabled())
                    w.open_divar.click()
                    self.settle(lambda: w.worker is None)
                    self.assertTrue(finished.is_set())
                    self.assertTrue(w.start.isEnabled())
                    self.assertEqual(w.selected_record().phone, new.phone)
                    self.assertEqual(w.open_divar.text(), "باز کردن دیوار")
                    started.clear()
                    finished.clear()
                    w.open_divar.click()
                    self.settle(started.is_set)
                    w.close()
                    self.settle(lambda: not w.isVisible() and w.worker is None)
                    self.assertTrue(finished.is_set())
            finally:
                if w.worker:
                    w.worker.stop_event.set()
                    self.settle(lambda: w.worker is None)
                w.close()


    def test_worker_refreshes_only_selected_account_before_preview(self):
        from divarscraper.__main__ import BrowserWorker
        from divarscraper.session_vault import SessionVault
        from test_session_vault import TestProtector
        from test_auth_api import fixture_session
        with TemporaryDirectory() as directory:
            vault = SessionVault(Path(directory)/"s.vault", TestProtector())
            old = fixture_session(expiry=time.time()-60)
            record = vault.put(old)
            refreshed = fixture_session(expiry=time.time()+600)
            worker = BrowserWorker(Path(directory)/"profile", None, record)
            confirmed = []
            worker.session_confirmed.connect(confirmed.append)
            with patch("divarscraper.__main__.DivarAuthClient") as factory, patch("divarscraper.__main__.open_account_browser", return_value="done") as preview:
                factory.return_value.ensure_fresh_session.return_value = refreshed
                worker.run()
                factory.return_value.ensure_fresh_session.assert_called_once_with(old)
                self.assertEqual(preview.call_args.args[1], refreshed)
                self.assertEqual(confirmed, [refreshed])
