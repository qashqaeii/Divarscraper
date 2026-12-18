"""Install a locally hosted Windows Chromium bundle without exposing browser credentials.

The bundle is downloaded from an HTTPS endpoint operated by webscraper.ir.
A SHA-256 sidecar is mandatory, and archives are extracted into a staging
directory with size and path checks before being moved into place.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
from urllib.request import Request, urlopen
import zipfile

BASE_URL = "https://webscraper.ir/downloads/divarscraper/"
ARCHIVE_URL = BASE_URL + "chrome-win.zip"
CHECKSUM_URL = BASE_URL + "chrome-win.sha256"
MAX_ZIP_BYTES = 800 * 1024 * 1024
MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024


def data_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Divarscraper"
    if os.name == "nt":
        return Path.home() / "AppData" / "Local" / "Divarscraper"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Divarscraper"


def chrome_path() -> Path | None:
    override = os.environ.get("CHROME_EXECUTABLE_PATH", "")
    candidates = []
    if override:
        candidates.append(Path(override))
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
    else:
        app_dir = Path(__file__).resolve().parents[1]
    for root in (data_root(), app_dir):
        candidates.extend((root / "chrome-win" / "chrome.exe", root / "chrome-win64" / "chrome.exe"))
    for candidate in candidates:
        if candidate.is_file() and (candidate.parent / "chrome.dll").is_file():
            return candidate
    return None


def _open(url: str):
    if url not in (ARCHIVE_URL, CHECKSUM_URL):
        raise ValueError("نشانی بسته مرورگر معتبر نیست.")
    response = urlopen(Request(url, headers={"User-Agent": "Divarscraper/0.3"}), timeout=40)
    # urllib follows redirects. Do not silently trust a different host.
    if response.geturl() != url:
        response.close()
        raise ValueError("نشانی دانلود به مسیر دیگری هدایت شد.")
    return response


def _checksum() -> str:
    with _open(CHECKSUM_URL) as response:
        raw = response.read(200)
    match = re.fullmatch(rb"([0-9a-fA-F]{64})(?:[ \t]+\*?chrome-win\.zip)?[\r\n]*", raw)
    if not match:
        raise ValueError("فایل تأیید سلامت مرورگر نامعتبر است.")
    return match.group(1).decode("ascii").lower()


def _unpack(archive: Path, staging: Path, cancelled) -> Path:
    total = 0
    roots = set()
    with zipfile.ZipFile(archive) as source:
        for entry in source.infolist():
            if cancelled():
                raise InterruptedError("دانلود مرورگر لغو شد.")
            name = entry.filename
            parts = PurePosixPath(name).parts
            if (not parts or parts[0] not in ("chrome-win", "chrome-win64")
                    or name.startswith("/") or "\\" in name
                    or any(part in (".", "..") or ":" in part for part in parts)):
                raise ValueError("ساختار بسته مرورگر نامعتبر است.")
            if stat.S_IFMT(entry.external_attr >> 16) == stat.S_IFLNK:
                raise ValueError("فایل لینک در بسته مرورگر مجاز نیست.")
            roots.add(parts[0])
            total += entry.file_size
            if total > MAX_UNPACKED_BYTES:
                raise ValueError("حجم بازشده بسته بیش از حد مجاز است.")
        if len(roots) != 1:
            raise ValueError("بسته باید فقط یک پوشه chrome-win داشته باشد.")
        for entry in source.infolist():
            if cancelled():
                raise InterruptedError("نصب مرورگر لغو شد.")
            destination = staging.joinpath(*PurePosixPath(entry.filename).parts)
            if entry.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with source.open(entry) as src, destination.open("wb") as target:
                    shutil.copyfileobj(src, target, 1024 * 1024)
    folder = staging / next(iter(roots))
    if not (folder / "chrome.exe").is_file() or not (folder / "chrome.dll").is_file():
        raise ValueError("بسته فاقد فایل‌های اصلی Chrome ویندوز است.")
    return folder


def install_chrome(progress=lambda *_: None, cancelled=lambda: False) -> Path:
    existing = chrome_path()
    if existing:
        return existing
    if os.name != "nt":
        raise RuntimeError("نصب این بسته فقط برای ویندوز است.")
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    expected = _checksum()
    with tempfile.TemporaryDirectory(prefix=".chrome-download-", dir=root) as directory:
        temporary = Path(directory)
        archive = temporary / "chrome-win.zip"
        digest = hashlib.sha256()
        downloaded = 0
        progress(-1, "در حال دانلود Chrome از سرور وب‌اسکرپر…")
        with _open(ARCHIVE_URL) as response, archive.open("wb") as output:
            total_header = response.headers.get("Content-Length")
            total = int(total_header) if total_header and total_header.isdecimal() else 0
            if total > MAX_ZIP_BYTES:
                raise ValueError("حجم بسته مرورگر نامعتبر است.")
            while True:
                if cancelled():
                    raise InterruptedError("دانلود مرورگر لغو شد.")
                block = response.read(1024 * 1024)
                if not block:
                    break
                downloaded += len(block)
                if downloaded > MAX_ZIP_BYTES:
                    raise ValueError("بسته مرورگر بیش از حد بزرگ است.")
                digest.update(block)
                output.write(block)
                progress(min(95, downloaded * 95 // total) if total else -1,
                         f"دریافت مرورگر: {downloaded // 1048576} مگابایت")
        if not downloaded or (total and downloaded != total) or digest.hexdigest() != expected:
            raise ValueError("فایل مرورگر ناقص است یا با امضای SHA-256 سرور مطابقت ندارد.")
        progress(96, "در حال بررسی و آماده‌سازی مرورگر…")
        folder = _unpack(archive, temporary / "staging", cancelled)
        destination = root / "chrome-win"
        if cancelled():
            raise InterruptedError("نصب مرورگر لغو شد.")
        if chrome_path():
            return chrome_path()
        if destination.exists():
            # Never erase user files or an unknown pre-existing install.
            raise FileExistsError("پوشه مرورگر موجود ولی ناقص است؛ آن را بررسی کنید.")
        folder.rename(destination)
        progress(100, "مرورگر آماده است.")
        return destination / "chrome.exe"
