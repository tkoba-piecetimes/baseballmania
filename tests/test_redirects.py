import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import generate_articles as ga
import generate_site as gs


class RedirectPage(unittest.TestCase):
    def test_page_is_noindex_follow_with_canonical_and_refresh(self):
        html = gs.redirect_page("https://baseballmania.jp/articles/b/")
        self.assertIn('<meta name="robots" content="noindex, follow">', html)
        self.assertIn('<link rel="canonical" href="https://baseballmania.jp/articles/b/">', html)
        self.assertIn('http-equiv="refresh" content="0; url=https://baseballmania.jp/articles/b/"', html)

    def test_write_redirects_writes_only_the_listed_pages(self):
        with tempfile.TemporaryDirectory() as d:
            done = gs.write_redirects({"articles/a/": "articles/b/"}, site=d, site_base="https://x.example/")
            self.assertEqual(done, ["articles/a/"])
            out = (Path(d) / "articles" / "a" / "index.html").read_text(encoding="utf-8")
            self.assertIn("https://x.example/articles/b/", out)
            self.assertEqual(len(list(Path(d).rglob("*.html"))), 1)

    def test_load_redirects_missing_file_is_empty(self):
        self.assertEqual(gs.load_redirects(Path("no-such-file.json")), {})

    def test_repo_redirects_point_to_existing_articles(self):
        for src, dst in gs.load_redirects().items():
            self.assertFalse((gs.CONTENT / f'{src.strip("/").rsplit("/", 1)[-1]}.md').exists(), src)
            self.assertTrue((gs.CONTENT / f'{dst.strip("/").rsplit("/", 1)[-1]}.md').exists(), dst)

    def test_generator_does_not_recreate_redirected_slug(self):
        slugs = {src.strip("/").rsplit("/", 1)[-1] for src in ga.load_redirects()}
        self.assertIn("review-tohto1-2026-aki-20260907", slugs)


class EmptyStandings(unittest.TestCase):
    def test_empty_table_section_is_removed(self):
        body = ("導入\n\n## 今節の結果\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n"
                "## 現在の順位表\n\n| 順位 | チーム |\n| --- | --- |\n\n## 出典\n\n- x")
        out = gs.strip_empty_tables(body)
        self.assertNotIn("現在の順位表", out)
        self.assertIn("| 1 | 2 |", out)
        self.assertIn("## 出典", out)

    def test_filled_table_is_kept(self):
        body = "## 現在の順位表\n\n| 順位 |\n| --- |\n| 1 |\n\n## 出典\n"
        self.assertEqual(gs.strip_empty_tables(body), body)

    def test_generated_body_has_no_standings_when_empty(self):
        m = {"id": "i", "date": "2026-09-19", "time": "10:00", "home": "a", "away": "b",
             "home_slug": "a", "away_slug": "b", "status": "played", "home_score": 4, "away_score": 1}
        lg = {"code": "x", "matches": [m], "standings": {"総合": []},
              "meta": {"league": "L", "source": "s", "source_url": "http://s.example/"}}
        item = {"rep": date(2026, 9, 19), "slug": "s", "league": lg, "dates": [date(2026, 9, 19)], "matches": [m]}
        self.assertNotIn("現在の順位表", ga.build_body(item))
        lg["standings"] = {"総合": [{"rank": 1, "team": "a", "slug": "a", "wins": 1, "losses": 0, "draws": 0, "points": 1}]}
        self.assertIn("現在の順位表", ga.build_body(item))


if __name__ == "__main__":
    unittest.main()
