import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from divarscraper.history_state import HistoryState, begin_snapshot, finish_snapshot
from divarscraper.listings import Listing


class TestProtector:
    def protect(self, data):
        return bytes(b ^ 0xA7 for b in data)

    unprotect = protect


class HistoryTests(unittest.TestCase):
    def test_snapshot_contains_only_public_metadata(self):
        row = Listing("test001", "https://divar.ir/v/test001", "خانه 09123456789", "tehran",
                      "قیمت", "ویژگی", phone="09123456789", contact_status="found", via_session="09120000000")
        run = finish_snapshot(begin_snapshot("tehran", "خانه"), [row, row])
        self.assertEqual(len(run["records"]), 1)
        self.assertEqual(set(run["records"][0]), {"url", "title", "city", "price", "features"})
        self.assertNotIn("09123456789", json.dumps(run))
        self.assertNotIn("09120000000", json.dumps(run))
        self.assertEqual(row.phone, "09123456789")  # local extraction unchanged

    def test_queue_is_persistent_and_account_scoped(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "history.vault"
            state = HistoryState(path, TestProtector())
            snapshot = finish_snapshot(begin_snapshot("tehran", "خانه"), [])
            self.assertTrue(state.connect("dvh_" + "a" * 43, "1", "first"))
            self.assertTrue(state.enqueue("1", snapshot))
            self.assertNotIn(b"dvh_", path.read_bytes())
            state = HistoryState(path, TestProtector())
            self.assertEqual(state.first(), snapshot)
            state.connect("dvh_" + "b" * 43, "2", "second")
            self.assertIsNone(state.first())
            state.disconnect()
            state.connect("dvh_" + "c" * 43, "1", "first")
            self.assertEqual(state.first(), snapshot)
            self.assertTrue(state.acknowledge("1", snapshot["id"]))
            self.assertIsNone(HistoryState(path, TestProtector()).first())
