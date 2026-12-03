import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import postprocess
import related


class CleanHref(unittest.TestCase):
    def test_cases(self):
        c = postprocess.clean_href
        for a, b in [("a/b/index.html", "a/b/"), ("../index.html", "../"), ("../../index.html", "../../"),
                     ("index.html", "./"), ("index.html#x", "./#x"), ("a/index.html?q=1#x", "a/?q=1#x"),
                     ("/index.html", "/"), ("a/b/", "a/b/"), ("https://x.example/index.html", "https://x.example/index.html"),
                     ("https://s.jp/a/index.html", "https://s.jp/a/"), ("#top", "#top"), ("mailto:a@b", "mailto:a@b")]:
            self.assertEqual(c(a, "https://s.jp/"), b)

    def test_idempotent_and_scope(self):
        html = '<a class="x" href="../a/index.html">t</a><link href="style/index.html"><script>"<a href=\'index.html\'>"</script>'
        once, n = postprocess.fix_html(html)
        self.assertEqual(n, 1)
        self.assertIn('href="../a/"', once)
        self.assertIn('<link href="style/index.html">', once)
        self.assertIn("<a href='index.html'>", once)
        self.assertEqual(postprocess.fix_html(once), (once, 0))


class Related(unittest.TestCase):
    def setUp(self):
        self.arts = [dict(slug=f"s{i}", title=f"ラグビーの話{i} 練習メニュー", description="説明", category="技術" if i % 2 else "進路",
                          date=f"2026-11-{i + 1:02d}") for i in range(12)]
        self.arts.append(dict(slug="review-a-20260101", title="結果まとめ", description="x", category="結果まとめ", date="2026-01-01"))
        related.configure(news_re=r"^review-(?P<key>.+)-(?P<ymd>\d{8})$", today="2026-12-03")

    def test_deterministic_and_no_self(self):
        a = self.arts[0]
        p1 = [x["slug"] for x in related.pick(a, self.arts, 6)]
        p2 = [x["slug"] for x in related.pick(a, list(reversed(self.arts)), 6)]
        self.assertEqual(p1, p2)
        self.assertNotIn("s0", p1)
        self.assertEqual(len(p1), 6)
        self.assertNotIn("review-a-20260101", p1)  # 45日超の速報は一般記事のリンク先にしない

    def test_holdout(self):
        import json, tempfile
        f = Path(tempfile.mkdtemp()) / "h.json"
        f.write_text(json.dumps({"until": "2026-12-14", "paths": ["/articles/s1/"]}), encoding="utf-8")
        related.configure(holdout_file=f, today="2026-12-03")
        self.assertEqual(related.holdout(), {"/articles/s1/"})
        self.assertNotIn("s1", [x["slug"] for x in related.pick(self.arts[0], self.arts, 6)])
        related.configure(holdout_file=f, today="2026-12-14")
        self.assertEqual(related.holdout(), set())

    def test_data_page_pin_season(self):
        related.configure(pins={"league": [("s3", "12-01", "01-12"), "missing"]}, today="2026-12-03")
        got = [x["slug"] for x in related.for_data_page("league", "", self.arts, 4)]
        self.assertIn("s3", got)
        related.configure(pins={"league": [("s3", "06-01", "06-30")]}, today="2026-12-03")
        self.assertNotIn("s3", [x["slug"] for x in related.for_data_page("league", "", self.arts, 4)])


if __name__ == "__main__":
    unittest.main()
