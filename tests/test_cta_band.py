import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'pipeline'))
import generate_site as g


def positions(html):
    return re.findall(r'data-position="([^"]+)"', html)


def click_positions(html):
    return re.findall(r"position:'([^']+)'", html)


class CtaBand(unittest.TestCase):
    def test_sponsor_band_for_spectator_category(self):
        h = g.cta_band("sponsor", "観戦ガイド")
        self.assertEqual(positions(h), ["cta_band_sponsor", "cta_band_media"])
        self.assertEqual(click_positions(h), positions(h))

    def test_player_category_gets_gakuchika_band(self):
        cat = sorted(g.PLAYER_CATEGORIES)[0]
        h = g.cta_band("sponsor", cat)
        self.assertEqual(positions(h), ["cta_band_gakuchika_player", "cta_band_media"])
        self.assertEqual(click_positions(h), positions(h))
        self.assertIn("utm_campaign=gakuchika-template", h)
        self.assertNotIn("cv_sponsor_click", h)

    def test_other_cta_values_are_not_replaced(self):
        cat = sorted(g.PLAYER_CATEGORIES)[0]
        self.assertEqual(positions(g.cta_band("shukatsu", cat)), ["cta_band_gakuchika"])
        self.assertEqual(g.cta_band("none", cat), "")

    def test_sponsor_block_positions_are_distinct(self):
        h = g.sponsor_block()
        pos = positions(h)
        self.assertEqual(len(pos), len(set(pos)))
        self.assertEqual(click_positions(h), pos)

    def test_data_band_note(self):
        self.assertIn("入力は1分。送信後、その場でダウンロードできます。", g.gakuchika_data_band("home"))


class NewestFirst(unittest.TestCase):
    def test_sorted_by_date_desc_stable_for_same_day(self):
        ms = [{"id": 1, "date": "2026-10-04"}, {"id": 2, "date": "2026-11-01"},
              {"id": 3, "date": "2026-10-04"}, {"id": 4, "date": "2026-11-15"}]
        self.assertEqual([m["id"] for m in g.newest_first(ms)], [4, 2, 1, 3])


if __name__ == "__main__":
    unittest.main()
