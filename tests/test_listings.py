import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from divarscraper.listings import (Listing, canonical_listing_url, clean_text,
                                  export_xlsx, search_url, unique_listings)


class ListingTests(unittest.TestCase):
    def test_persian_query_preserved(self):
        url = search_url("tehran", "اجاره آپارتمان & پارکینگ")
        self.assertEqual(urlsplit(url).path, "/s/tehran")
        self.assertEqual(parse_qs(urlsplit(url).query)["q"], ["اجاره آپارتمان & پارکینگ"])

    def test_invalid_city_and_query(self):
        for city, query in [("../v", "test"), ("evil.com", "test"), ("tehran", " "), ("tehran", "x" * 201)]:
            with self.subTest(city=city, query=query), self.assertRaises(ValueError):
                search_url(city, query)

    def test_canonical_and_dedup(self):
        urls = ["/v/عنوان/gABC1234?foo=bar", "https://divar.ir/v/gABC1234", "/v/gHJK4321", "/s/tehran"]
        self.assertEqual(list(unique_listings(urls)), ["https://divar.ir/v/gABC1234", "https://divar.ir/v/gHJK4321"])
        self.assertEqual(list(unique_listings(urls, ["https://divar.ir/v/gABC1234"])), ["https://divar.ir/v/gHJK4321"])

    def test_reject_unsafe_links(self):
        for url in ["https://divar.ir.evil.test/v/gABC1234", "http://divar.ir/v/gABC1234", "https://x@divar.ir/v/gABC1234", "//evil.test/v/gABC1234", "https://divar.ir:444/v/gABC1234", "/v/a%2Fb", "javascript:alert(1)"]:
            with self.subTest(url=url):
                self.assertIsNone(canonical_listing_url(url))

    def test_allowlisted_visible_data(self):
        item = Listing.from_visible("/v/gABC1234", "آپارتمان نمونه ۰۹۱۲۳۴۵۶۷۸۹", "tehran", [("قیمت کل", "توافقی"), ("متراژ", "۸۵"), ("شماره تماس", "09000000000"), ("آدرس", "پلاک ۱")])
        self.assertNotIn("09123456789", item.title)
        self.assertEqual(item.price, "قیمت کل: توافقی")
        self.assertEqual(item.features, "متراژ: 85")
        self.assertNotIn("09000000000", str(item))
        self.assertNotIn("پلاک", str(item))

    def test_redact_common_contact_formats(self):
        for value in ("۰۹۱۲-۳۴۵-۶۷۸۹", "+98 912 345 6789", "example@example.com"):
            self.assertEqual(clean_text(value), "[حذف‌شده]")

    def test_excel_link_and_formula_guard(self):
        from openpyxl import load_workbook
        item = Listing.from_visible("/v/gABC1234", "=2+2", "tehran", [])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "results.xlsx"
            export_xlsx([item], path)
            wb = load_workbook(path)
            self.assertEqual(wb.active["B2"].data_type, "s")
            self.assertEqual(wb.active["F2"].hyperlink.target, item.url)
            self.assertTrue(wb.active.sheet_view.rightToLeft)
            wb.close()


if __name__ == "__main__":
    unittest.main()
