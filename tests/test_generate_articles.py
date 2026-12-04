import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import generate_articles as ga
import generate_site


def match(d, home, away, hs, as_, mid=None):
    return {"id": mid or f"{d}-{home}-vs-{away}", "date": d, "time": "10:00", "home": home, "away": away,
            "home_slug": home, "away_slug": away, "status": "played", "home_score": hs, "away_score": as_}


def league(matches, code="x-2026-aki"):
    return {"code": code, "matches": matches, "standings": {"総合": []},
            "meta": {"league": "テスト", "source": "s", "source_url": "http://s.example/"}}


class Pending(unittest.TestCase):
    def test_waits_until_two_days_after_last_game(self):
        lg = league([match("2026-09-05", "a", "b", 1, 0), match("2026-09-06", "a", "b", 2, 1)])
        self.assertEqual(ga.find_pending([lg], today=date(2026, 9, 7)), [])
        self.assertEqual(len(ga.find_pending([lg], today=date(2026, 9, 8))), 1)

    def test_scoreless_only_week_is_skipped(self):
        lg = league([match("2026-09-05", "a", "b", 0, 0)])
        self.assertEqual(ga.find_pending([lg], today=date(2026, 12, 1)), [])

    def test_no_draw_sentence_for_scoreless_game(self):
        ms = [match("2026-09-05", "a", "b", 0, 0), match("2026-09-05", "c", "d", 5, 1)]
        s = ga.notable_sentence(ms)
        self.assertNotIn("引き分け", s)
        self.assertIn("c", s)
        self.assertEqual(ga.notable_sentence([match("2026-09-05", "a", "b", 0, 0)]), "")
        self.assertIn("引き分け", ga.notable_sentence([match("2026-09-05", "a", "b", 3, 3)]))


class EnsureLinks(unittest.TestCase):
    def test_unlinks_rows_whose_id_is_gone(self):
        with tempfile.TemporaryDirectory() as d:
            old = ga.CONTENT
            ga.CONTENT = Path(d)
            try:
                f = Path(d) / "review-x-2026-aki-20260901.md"
                text = ("---\ntitle: t\n---\n本文の [リンク](../../x-2026-aki/matches/zzz/index.html)\n"
                        "| [a vs b](../../x-2026-aki/matches/2026-09-05-a-vs-b/index.html) | 1 - 0 |\n"
                        "| [c vs d](../../x-2026-aki/matches/gone/index.html) | 0 - 0 |\n"
                        "| [チーム](../../x-2026-aki/clubs/a/index.html) |\n")
                f.write_text(text, encoding="utf-8")
                fixed = ga.ensure_links([league([match("2026-09-05", "a", "b", 1, 0, "2026-09-05-a-vs-b")])])
                out = f.read_text(encoding="utf-8")
                self.assertEqual(fixed, [(f.stem, 2)])
                self.assertIn("| c vs d | 0 - 0 |", out)
                self.assertIn("[a vs b](../../x-2026-aki/matches/2026-09-05-a-vs-b/index.html)", out)
                self.assertIn("clubs/a/index.html", out)
                self.assertEqual(ga.ensure_links([league([match("2026-09-05", "a", "b", 1, 0, "2026-09-05-a-vs-b")])]), [])
            finally:
                ga.CONTENT = old


class LinkCheck(unittest.TestCase):
    def test_reports_every_broken_link(self):
        with tempfile.TemporaryDirectory() as d:
            site = Path(d)
            (site / "a" / "b").mkdir(parents=True)
            (site / "x").mkdir()
            (site / "index.html").write_text('<a href="a/b/">ok</a><a href="https://example.com/z">ext</a><a href="#t">t</a>', encoding="utf-8")
            (site / "a" / "b" / "index.html").write_text(
                '<a href="../../">top</a><a href="../missing/">m</a><a href="/x/">x</a>'
                '<a href="https://base.test/x/">abs</a><a href="https://base.test/nope/">abs2</a>'
                '<script>var s="<a href=\'../zz/\'>";</script>', encoding="utf-8")
            (site / "x" / "index.html").write_text("", encoding="utf-8")
            self.assertEqual(generate_site.check_internal_links(site, "https://base.test/"), 2)


if __name__ == "__main__":
    unittest.main()
