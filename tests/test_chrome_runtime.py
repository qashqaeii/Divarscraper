"""Offline integrity tests for server-hosted Chrome downloads (no network)."""
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from divarscraper import chrome_runtime as runtime


class ChromeRuntimeTests(unittest.TestCase):
    def make_archive(self, path, names):
        with zipfile.ZipFile(path, "w") as archive:
            for name in names:
                archive.writestr(name, b"synthetic test binary")

    def test_chrome_lookup_in_user_data_root(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / "Divarscraper" / "chrome-win"
            base.mkdir(parents=True)
            (base / "chrome.exe").write_bytes(b"synthetic")
            (base / "chrome.dll").write_bytes(b"synthetic")
            with patch.dict(os.environ, {"LOCALAPPDATA": directory, "CHROME_EXECUTABLE_PATH": ""}):
                self.assertEqual(runtime.chrome_path(), base / "chrome.exe")

    def test_checksum_sidecar(self):
        content = b"a" * 64 + b"  chrome-win.zip\n"
        with patch.object(runtime, "_open", return_value=io.BytesIO(content)):
            self.assertEqual(runtime._checksum(), "a" * 64)

    def test_reject_invalid_checksum(self):
        with patch.object(runtime, "_open", return_value=io.BytesIO(b"no checksum")):
            with self.assertRaises(ValueError):
                runtime._checksum()

    def test_unpack_valid_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            archive = folder / "chrome.zip"
            self.make_archive(archive, ["chrome-win/chrome.exe", "chrome-win/chrome.dll", "chrome-win/resources/file.dat"])
            result = runtime._unpack(archive, folder / "staging", lambda: False)
            self.assertTrue((result / "chrome.exe").is_file())
            self.assertTrue((result / "chrome.dll").is_file())

    def test_reject_zip_slip(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            archive = folder / "chrome.zip"
            self.make_archive(archive, ["chrome-win/chrome.exe", "chrome-win/chrome.dll", "chrome-win/../../evil.txt"])
            with self.assertRaises(ValueError):
                runtime._unpack(archive, folder / "staging", lambda: False)
            self.assertFalse((folder / "evil.txt").exists())

    def test_reject_missing_library(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            archive = folder / "chrome.zip"
            self.make_archive(archive, ["chrome-win/chrome.exe"])
            with self.assertRaises(ValueError):
                runtime._unpack(archive, folder / "staging", lambda: False)

    def test_cancel_before_extract(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            archive = folder / "chrome.zip"
            self.make_archive(archive, ["chrome-win/chrome.exe", "chrome-win/chrome.dll"])
            with self.assertRaises(InterruptedError):
                runtime._unpack(archive, folder / "staging", lambda: True)


if __name__ == "__main__":
    unittest.main()
