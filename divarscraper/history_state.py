"""Public-history snapshots and encrypted, account-scoped offline delivery queue."""
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import json
import os
import re
import tempfile

from .listings import canonical_listing_url, clean_text

TOKEN_PATTERN = re.compile(r"dvh_[A-Za-z0-9_-]{43}")


def now():
    return datetime.now(timezone.utc).isoformat()


def begin_snapshot(city, query):
    return {"id": str(uuid4()), "city": clean_text(city, 80),
            "query": clean_text(query, 300), "started_at": now()}


def finish_snapshot(start, listings):
    records, seen = [], set()
    for listing in listings:
        url = canonical_listing_url(listing.url)
        title = clean_text(listing.title, 200)
        if not url or not title or url in seen:
            continue
        seen.add(url)
        records.append({"url": url, "title": title, "city": clean_text(listing.city, 80),
                        "price": clean_text(listing.price, 400), "features": clean_text(listing.features, 1000)})
    return {**start, "finished_at": now(), "records": records}


class HistoryState:
    def __init__(self, path, protector=None):
        if protector is None:
            from .session_vault import WindowsProtector
            protector = WindowsProtector()
        self.path = Path(path)
        self.protector = protector
        self.token = self.owner = self.name = ""
        self.pending = {}
        self.error = False
        if not self.path.exists():
            return
        try:
            state = json.loads(protector.unprotect(self.path.read_bytes()))
            self.token = state["token"]
            self.owner = state["owner"]
            self.name = state["name"]
            self.pending = state["pending"]
            if self.token and not TOKEN_PATTERN.fullmatch(self.token):
                raise ValueError
        except Exception:
            self.token = self.owner = self.name = ""
            self.pending = {}
            self.error = True

    def save(self):
        temporary = None
        try:
            raw = json.dumps({"token": self.token, "owner": self.owner, "name": self.name,
                              "pending": self.pending}, ensure_ascii=False).encode("utf-8")
            ciphertext = self.protector.protect(raw)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(ciphertext)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            self.error = False
            return True
        except Exception:
            self.error = True
            return False
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def connect(self, token, owner, name):
        self.token, self.owner, self.name = token, owner, name
        return self.save()

    def disconnect(self):
        self.token = self.owner = self.name = ""
        return self.save()

    def enqueue(self, owner, snapshot):
        if not owner:
            return False
        self.pending.setdefault(owner, {})[snapshot["id"]] = snapshot
        return self.save()

    def first(self):
        return next(iter(self.pending.get(self.owner, {}).values()), None)

    def acknowledge(self, owner, event_id):
        rows = self.pending.get(owner, {})
        rows.pop(event_id, None)
        if not rows:
            self.pending.pop(owner, None)
        return self.save()
