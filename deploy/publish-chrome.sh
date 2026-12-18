#!/usr/bin/env bash
# Run on the webscraper server: publish only Chrome binaries, never user profiles.
set -euo pipefail

SOURCE="${1:-/root/webscraper/chrome-win}"
DEST="${2:-/var/www/webscraper-downloads}"
if [[ ! -f "$SOURCE/chrome.exe" || ! -f "$SOURCE/chrome.dll" ]]; then
  echo "ERROR: expected Windows Chrome binaries at $SOURCE/chrome.exe and chrome.dll" >&2
  exit 1
fi

install -d -m 755 "$DEST"
python3 - "$SOURCE" "$DEST" <<'PY'
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import zipfile

src = Path(sys.argv[1]).resolve(strict=True)
dest = Path(sys.argv[2]).resolve(strict=True)
for path in src.rglob("*"):
    if path.is_symlink():
        raise SystemExit(f"ERROR: symbolic link not allowed: {path.name}")
    if path.is_dir() and path.name.lower() in {"user data", "default", "profile 1", "profile 2"}:
        raise SystemExit("ERROR: browser profile discovered. Refusing to publish private data.")
files = [p for p in src.rglob("*") if p.is_file()]
if not files:
    raise SystemExit("ERROR: no Chrome files")
if sum(p.stat().st_size for p in files) > 2 * 1024**3:
    raise SystemExit("ERROR: Chrome directory too large")
handle, temp_name = tempfile.mkstemp(prefix=".chrome-win-", suffix=".zip", dir=dest)
os.close(handle)
temp = Path(temp_name)
try:
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
        for path in sorted(files):
            archive.write(path, arcname=str(Path("chrome-win") / path.relative_to(src)))
    if temp.stat().st_size > 800 * 1024**2:
        raise SystemExit("ERROR: zipped runtime exceeds downloader's size limit")
    digest = hashlib.file_digest(temp.open("rb"), "sha256").hexdigest()
    temp.chmod(0o644)
    os.replace(temp, dest / "chrome-win.zip")
    checksum = dest / ".chrome-win.sha256.tmp"
    checksum.write_text(digest + "  chrome-win.zip\n", encoding="ascii")
    checksum.chmod(0o644)
    os.replace(checksum, dest / "chrome-win.sha256")
    print("Published:", dest / "chrome-win.zip")
    print("SHA256:", digest)
finally:
    temp.unlink(missing_ok=True)
PY

echo "Next: ensure the Nginx HTTPS server for webscraper.ir includes deploy/nginx-chrome-download.conf"
echo "Test: curl -fI https://webscraper.ir/downloads/divarscraper/chrome-win.zip"
