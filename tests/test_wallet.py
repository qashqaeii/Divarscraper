import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from divarscraper.wallet_client import WalletClient, WalletTokenStore, valid_token, wallet_payload
from divarscraper.wallet_page import WalletPanel, display_time


TOKEN = "dvw_" + "x" * 43
PAYLOAD = {"name": "wallet-owner", "balance": 1000, "pending": 200,
           "transactions": [{"kind": "واریز", "amount": 1000, "balance_after": 1000,
                             "description": "آزمایشی", "created_at": "2026-12-26T08:30:00+00:00"}]}


class Protector:
    def protect(self, data):
        return b"encrypted:" + data[::-1]

    def unprotect(self, data):
        return data.removeprefix(b"encrypted:")[::-1]


class FakeStore:
    def __init__(self):
        self.saved = ""

    def load(self):
        return self.saved

    def save(self, token):
        self.saved = token

    def clear(self):
        self.saved = ""


class Client:
    token = ""

    def request(self, operation, done):
        self.operation = operation
        self.done = done


class WalletTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_scoped_tokens_and_encrypted_storage(self):
        self.assertTrue(valid_token(TOKEN))
        self.assertFalse(valid_token("ldx_" + "x" * 43))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "wallet.vault"
            store = WalletTokenStore(path, Protector())
            self.assertEqual(store.load(), "")
            store.save(TOKEN)
            self.assertNotIn(TOKEN.encode(), path.read_bytes())
            self.assertEqual(store.load(), TOKEN)
            store.clear()
            self.assertFalse(path.exists())

    def test_response_validation_and_jalali_time(self):
        self.assertEqual(wallet_payload(PAYLOAD)["balance"], 1000)
        with self.assertRaises(ValueError):
            wallet_payload({**PAYLOAD, "balance": "1000"})
        with self.assertRaises(ValueError):
            wallet_payload({**PAYLOAD, "transactions": [{}]})
        self.assertEqual(display_time("2026-12-26T08:30:00+00:00"), "1405/10/05 12:00")

    def test_connect_refresh_and_revoke(self):
        store, client = FakeStore(), Client()
        panel = WalletPanel(Path("unused"), client=client, store=store)
        try:
            self.assertTrue(panel.login_action.isVisible() or not panel.login_action.isHidden())
            client.token = TOKEN
            panel.refresh(save=True)
            self.assertTrue(panel.busy)
            self.assertEqual(client.operation, "wallet")
            client.done(PAYLOAD, None, 200)
            self.assertEqual(panel.balance.text(), "1,000")
            self.assertEqual(panel.table.rowCount(), 1)
            self.assertEqual(store.saved, TOKEN)
            panel.disconnect()
            self.assertEqual(client.operation, "revoke")
            client.done({"ok": True}, None, 200)
            self.assertEqual(panel.balance.text(), "—")
            self.assertEqual(panel.table.rowCount(), 0)
            self.assertEqual(store.saved, "")
            self.assertEqual(client.token, "")
        finally:
            panel.close()

    def test_transport_uses_scoped_path_and_rejects_redirect(self):
        requests = []
        response_mode = ["success"]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                mode = response_mode[0]
                if mode == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "/elsewhere")
                    self.end_headers()
                elif mode == "expired":
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error":"expired"}')
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(PAYLOAD).encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = WalletClient()
        client.token = TOKEN

        def invoke():
            values = []
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            client.request("wallet", lambda *args: (values.append(args), loop.quit()))
            timer.start(5000)
            loop.exec()
            timer.stop()
            self.assertEqual(len(values), 1)
            return values[0]

        try:
            prefix = f"http://127.0.0.1:{server.server_port}/api/desktop/divarscraper/v1/"
            with patch("divarscraper.wallet_client.API_PREFIX", prefix):
                self.assertEqual(invoke()[0]["balance"], 1000)
                response_mode[0] = "redirect"
                self.assertIsNone(invoke()[0])
                response_mode[0] = "expired"
                self.assertEqual(invoke()[2], 401)
            self.assertEqual(requests, [("/api/desktop/divarscraper/v1/wallet/", "Bearer " + TOKEN)] * 3)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_expired_and_unavailable_wallet(self):
        store, client = FakeStore(), Client()
        store.saved = TOKEN
        panel = WalletPanel(Path("unused"), client=client, store=store)
        try:
            panel.refresh()
            client.done(None, "Network error", 0)
            self.assertEqual(store.saved, TOKEN)
            self.assertEqual(panel.balance.text(), "—")
            panel.refresh()
            client.done(None, "Expired", 401)
            self.assertEqual(store.saved, "")
            self.assertFalse(panel.confirmed)
            self.assertFalse(panel.topup.isEnabled())
        finally:
            panel.close()


if __name__ == "__main__":
    unittest.main()
