"""Offline completeness and format checks for the packaged city-to-slug data."""
import json
from pathlib import Path
import unittest

from divarscraper.listings import SLUG, search_url

ASSETS = Path(__file__).resolve().parents[1] / "divarscraper" / "assets"


class CitySlugTests(unittest.TestCase):
    def setUp(self):
        self.places = json.loads((ASSETS / "places.json").read_text(encoding="utf-8"))
        self.catalog = json.loads((ASSETS / "city_slugs.json").read_text(encoding="utf-8"))
        self.slugs = self.catalog["slugs"]

    def test_complete_city_coverage_from_same_source(self):
        self.assertEqual(self.catalog["source"], self.places["source"])
        cities = {str(ident) for ident, _, _, level in self.places["rows"] if level == 2}
        self.assertEqual(set(self.slugs), cities)
        self.assertEqual(len(set(self.slugs.values())), len(cities))
        for slug in self.slugs.values():
            self.assertIsNotNone(SLUG.fullmatch(slug))
            self.assertTrue(search_url(slug, "test").startswith("https://divar.ir/s/" + slug + "?"))

    def test_major_and_other_cities(self):
        self.assertEqual(self.slugs["1"], "tehran")
        self.assertEqual(self.slugs["1760"], "pakdasht")
        self.assertEqual(self.slugs["1767"], "pardis")
        # Prefer the source's ASCII slug if its alternate contains a diacritic.
        self.assertEqual(self.slugs["794"], "esfarayen")
