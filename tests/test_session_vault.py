"""Local vault regressions and actual Windows DPAPI test in Windows CI."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from divarscraper.divar_auth import AuthSession
from divarscraper.session_vault import SessionVault, VaultError, WindowsProtector

class TestProtector:
    """Fixture only, deliberately not a production encryption implementation."""
    def protect(self, data):
        return b"fixture:" + bytes(b ^ 0xA7 for b in data)
    def unprotect(self, data):
        if not data.startswith(b"fixture:"):
            raise ValueError("invalid test vault")
        return bytes(b ^ 0xA7 for b in data[8:])

def sample(phone="09120000000", token="fake-credential"):
    return AuthSession(phone, [dict(name="sAccessToken", value=token, domain=".divar.ir",
        path="/", secure=True, expires=None, domain_specified=True, http_only=True)])

class VaultTests(unittest.TestCase):
    def test_save_reload_select_and_duplicate(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "session.vault"
            vault = SessionVault(path, TestProtector())
            a = vault.put(sample())
            b = vault.put(sample("09121111111", "second"))
            self.assertEqual(vault.active_id, a.id)
            vault.select(b.id)
            updated = vault.put(sample(token="renewed"))
            self.assertEqual(updated.id, a.id)
            self.assertEqual(len(vault.records), 2)
            self.assertNotIn(b"09120000000", path.read_bytes())
            self.assertNotIn(b"renewed", path.read_bytes())
            second = SessionVault(path, TestProtector())
            self.assertEqual(second.active_id, b.id)
            second.expire(b.id)
            self.assertEqual(second.active.status, "expired")
            second.remove(b.id)
            self.assertIsNone(second.active)
            self.assertEqual(len(second.records), 1)

    def test_cannot_overwrite_unreadable_vault(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "session.vault"
            path.write_bytes(b"bad")
            vault = SessionVault(path, TestProtector())
            self.assertTrue(vault.error)
            with self.assertRaises(VaultError):
                vault.put(sample())
            self.assertEqual(path.read_bytes(), b"bad")

    def test_different_cookie_identity_not_saved_from_browser(self):
        with TemporaryDirectory() as directory:
            vault = SessionVault(Path(directory)/"s.vault", TestProtector())
            row = vault.put(sample())
            vault.update_cookies(row.id, sample(token="other"))
            self.assertEqual(vault.active.session.access_values(), {"fake-credential"})

    def test_confirmation_preserves_account_selection_and_device(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/"s.vault"
            vault = SessionVault(path, TestProtector())
            a = vault.put(AuthSession(sample().phone, sample().cookies, "server-device"))
            b = vault.put(sample("09121111111", "second"))
            vault.select(b.id)
            vault.expire(a.id)
            refreshed = vault.confirm_session(a.id, a.session)
            self.assertEqual(refreshed.status, "verified")
            self.assertEqual(vault.active_id, b.id)
            reloaded = SessionVault(path, TestProtector())
            self.assertEqual(reloaded.records[a.id].session.device_id, "server-device")
            self.assertEqual(reloaded.active_id, b.id)
            with self.assertRaises(VaultError):
                reloaded.confirm_session(a.id, b.session)

    def test_failed_write_preserves_old_vault_and_memory(self):
        from unittest.mock import patch
        with TemporaryDirectory() as directory:
            vault = SessionVault(Path(directory)/"s.vault", TestProtector())
            row = vault.put(sample())
            before = vault.path.read_bytes()
            with patch("divarscraper.session_vault.os.replace", side_effect=OSError):
                with self.assertRaises(VaultError):
                    vault.put(sample(token="changed"))
            self.assertEqual(vault.path.read_bytes(), before)
            self.assertEqual(vault.active, row)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_windows_dpapi_roundtrip(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "s.vault"
            vault = SessionVault(path)
            row = vault.put(sample())
            raw = path.read_bytes()
            self.assertNotIn(b"fake-credential", raw)
            self.assertNotIn(b"09120000000", raw)
            loaded = SessionVault(path)
            self.assertIsNone(loaded.error)
            self.assertEqual(loaded.active.id, row.id)
            self.assertEqual(loaded.active.session.access_values(), {"fake-credential"})
