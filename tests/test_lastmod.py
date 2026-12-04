import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import lastmod

PAGE = """<!doctype html><html><head><title>題名</title>
<meta name="description" content="説明文">
<script>var x=1;</script></head><body><header>ヘッダー</header>
<main>{main}</main>
<footer>（情報更新日: {foot}）</footer></body></html>"""


def page(main="<h1>見出し</h1><p>本文</p>", foot="2026-12-04"):
    return PAGE.format(main=main, foot=foot)


class Fingerprint(unittest.TestCase):
    def test_volatile_texts_are_ignored(self):
        cases = [
            ("最終更新 2026-12-04", "最終更新 2026-12-05"),
            ("2026年12月4日 19:41時点で掲載しています", "2026年12月5日 3:05時点で掲載しています"),
            ("確認日時 2026年12月4日 19:41", "確認日時 2026年12月5日 3:05"),
            ("12月4日時点、首位は", "12月5日時点、首位は"),
            ("（12月4日取得）", "（12月5日取得）"),
            ("情報更新 2026-12-01", "情報更新 2026-12-04"),
            ("収録データ更新：2026-12-01", "収録データ更新：2026-12-04"),
            ("更新：2026-12-01", "更新：2026-12-04"),
        ]
        for a, b in cases:
            fa = lastmod.fingerprint(page(f"<p>{a}</p><p>本文</p>"))
            fb = lastmod.fingerprint(page(f"<p>{b}</p><p>本文</p>"))
            self.assertEqual(fa, fb, a)

    def test_footer_head_script_and_attributes_are_ignored(self):
        base = lastmod.fingerprint(page(foot="2026-12-04"))
        self.assertEqual(base, lastmod.fingerprint(page(foot="2026-12-05")))
        self.assertEqual(
            lastmod.fingerprint(page('<p><a href="a/index.html" data-cta="x">本文</a></p>')),
            lastmod.fingerprint(page('<p><a href="a/" data-cta="y" data-position="z">本文</a></p>')))
        self.assertEqual(
            lastmod.fingerprint(page("<p>本文</p><script>track(1)</script><!-- c -->")),
            lastmod.fingerprint(page("<p>本文</p><script>track(2)</script><!-- d -->")))

    def test_related_blocks_are_ignored(self):
        body = "<h1>見出し</h1><p>本文</p>"
        for h in ("関連する読みもの", "あわせて読む", "読みもの"):
            a = page(body + f'<section class="r"><h2>{h}</h2><ul><li>記事A</li></ul></section>')
            b = page(body + f'<section class="r"><h2>{h}</h2><ul><li>記事B</li><li>記事C</li></ul></section>')
            self.assertEqual(lastmod.fingerprint(a), lastmod.fingerprint(b), h)
        # ほかの見出しの枠は対象外
        a = page(body + "<section><h2>最新結果</h2><p>1-0</p></section>")
        b = page(body + "<section><h2>最新結果</h2><p>2-0</p></section>")
        self.assertNotEqual(lastmod.fingerprint(a), lastmod.fingerprint(b))

    def test_content_changes_are_detected(self):
        a = lastmod.fingerprint(page("<p>本文です</p>"))
        self.assertNotEqual(a, lastmod.fingerprint(page("<p>本文です。</p>")))
        self.assertNotEqual(a, lastmod.fingerprint(page("<p>本文です</p>").replace("題名", "題名2")))
        self.assertNotEqual(a, lastmod.fingerprint(page("<p>本文です</p>").replace("説明文", "説明文2")))
        t = "<table><tr><td>3</td></tr></table>"
        self.assertNotEqual(lastmod.fingerprint(page(t)), lastmod.fingerprint(page(t.replace("3", "4"))))

    def test_extra_volatile(self):
        a, b = page("<p>NEW 12/4 本文</p>"), page("<p>NEW 12/5 本文</p>")
        self.assertNotEqual(lastmod.fingerprint(a), lastmod.fingerprint(b))
        self.assertEqual(lastmod.fingerprint(a, [r"NEW \d+/\d+"]), lastmod.fingerprint(b, [r"NEW \d+/\d+"]))


class ArticleDate(unittest.TestCase):
    def test_order_and_cap(self):
        f = lastmod.article_date
        self.assertEqual(f({"date": "2026-09-07"}), "2026-09-07")
        self.assertEqual(f({"date": "2026-09-07", "updated": "2026-10-01"}), "2026-10-01")
        self.assertEqual(f({"date": "2026-09-07", "modified": "2026-10-02", "updated_at": "2026-10-03"}), "2026-10-02")
        self.assertEqual(f({"date": "2027-01-01"}, "2026-12-04"), "2026-12-04")
        self.assertIsNone(f({"title": "x"}))


class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.site = self.root / "site"
        self.state = self.root / "data" / "lastmod.json"
        self.pages = {"": "<p>トップ</p>", "a/": "<p>A</p>", "articles/x/": "<p>記事X</p>"}
        self.write_site()

    def tearDown(self):
        self.tmp.cleanup()

    def write_site(self, **over):
        for p, main in {**self.pages, **over}.items():
            f = self.site / p / "index.html"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(page(main), encoding="utf-8")

    def run_resolve(self, today, **kw):
        kw.setdefault("fixed_dates", {"articles/x/": "2026-11-01"})
        return lastmod.resolve_with_stats(self.site, list(self.pages), state_path=self.state, today=today, **kw)

    def test_first_run_uses_initial_dates(self):
        d, st = self.run_resolve("2026-12-04", initial_dates={"": "2026-12-01", "a/": "2026-11-20"})
        self.assertEqual(d, {"": "2026-12-01", "a/": "2026-11-20", "articles/x/": "2026-11-01"})
        self.assertEqual((st["kept"], st["changed"], st["new"]), (0, 0, 3))
        self.assertTrue(self.state.exists() and (self.site / "lastmod.json").exists())
        self.assertEqual(self.state.read_text(encoding="utf-8"), (self.site / "lastmod.json").read_text(encoding="utf-8"))

    def test_first_run_without_initial_uses_today(self):
        d, _ = self.run_resolve("2026-12-04")
        self.assertEqual(d["a/"], "2026-12-04")

    def test_unchanged_pages_keep_date_and_output_is_repeatable(self):
        self.run_resolve("2026-12-04", initial_dates={"": "2026-12-01", "a/": "2026-11-20"})
        first = self.state.read_text(encoding="utf-8")
        self.write_site()  # 同じ内容で書き直す
        d, st = self.run_resolve("2026-12-09")
        self.assertEqual(d, {"": "2026-12-01", "a/": "2026-11-20", "articles/x/": "2026-11-01"})
        self.assertEqual((st["kept"], st["changed"], st["new"]), (3, 0, 0))
        self.assertEqual(first, self.state.read_text(encoding="utf-8"))

    def test_only_changed_page_moves(self):
        self.run_resolve("2026-12-04", initial_dates={"": "2026-12-01", "a/": "2026-11-20"})
        self.write_site(**{"a/": "<p>A 更新</p>"})
        d, st = self.run_resolve("2026-12-05")
        self.assertEqual(d["a/"], "2026-12-05")
        self.assertEqual(d[""], "2026-12-01")
        self.assertEqual((st["kept"], st["changed"]), (2, 1))

    def test_new_data_page_is_today_after_first_run(self):
        self.run_resolve("2026-12-04", initial_dates={"": "2026-12-01"})
        self.pages["b/"] = "<p>B</p>"
        self.write_site()
        d, st = self.run_resolve("2026-12-05", initial_dates={"b/": "2026-01-01"})
        self.assertEqual(d["b/"], "2026-12-05")
        self.assertEqual(st["new"], 1)

    def test_article_rules(self):
        self.run_resolve("2026-12-04")
        # 本文が変わり、frontmatter の日付が前回以前 → 今日
        self.write_site(**{"articles/x/": "<p>記事X 直し</p>"})
        d, _ = self.run_resolve("2026-12-05")
        self.assertEqual(d["articles/x/"], "2026-12-05")
        # もう一度本文が変わる → 今日
        self.run_resolve("2026-12-06", fixed_dates={"articles/x/": "2026-11-01"})
        self.write_site(**{"articles/x/": "<p>記事X 再び直し</p>"})
        d, _ = self.run_resolve("2026-12-07")
        self.assertEqual(d["articles/x/"], "2026-12-07")
        # frontmatter の日付が前回より新しい → その日付
        d, _ = self.run_resolve("2026-12-08", fixed_dates={"articles/x/": "2026-12-07"})
        self.assertEqual(d["articles/x/"], "2026-12-07")
        self.write_site(**{"articles/x/": "<p>記事X 三度</p>"})
        d, _ = self.run_resolve("2026-12-09", fixed_dates={"articles/x/": "2026-12-08"})
        self.assertEqual(d["articles/x/"], "2026-12-08")

    def test_article_first_run_is_frontmatter_date_and_future_is_capped(self):
        d, _ = self.run_resolve("2026-10-01", fixed_dates={"articles/x/": "2026-11-01"})
        self.assertEqual(d["articles/x/"], "2026-10-01")

    def test_removed_pages_are_dropped_and_dates_never_go_back(self):
        self.run_resolve("2026-12-04")
        self.pages.pop("a/")
        d, _ = lastmod.resolve_with_stats(self.site, list(self.pages), state_path=self.state, today="2026-12-05",
                                          fixed_dates={"articles/x/": "2026-11-01"})
        self.assertNotIn("a/", d)
        self.assertNotIn("a/", json.loads(self.state.read_text(encoding="utf-8"))["pages"])
        self.assertGreaterEqual(d[""], "2026-12-04")

    def test_duplicate_paths_are_counted_once(self):
        d, st = lastmod.resolve_with_stats(self.site, ["a/", "a/", ""], state_path=self.state, today="2026-12-04")
        self.assertEqual(st["total"], 2)

    def test_remote_state_is_merged(self):
        self.run_resolve("2026-12-04", initial_dates={"": "2026-12-01", "a/": "2026-11-20"})
        old = json.loads(self.state.read_text(encoding="utf-8"))["pages"]
        # 公開中の記録: a/ はローカルより後に変わった（指紋が違い、日付が新しい）
        remote = {k: dict(v) for k, v in old.items()}
        self.write_site(**{"a/": "<p>A 公開済みの更新</p>"})
        new_h = lastmod.fingerprint(page("<p>A 公開済みの更新</p>"))
        remote["a/"] = {"h": new_h, "d": "2026-12-05"}
        d, st = self.run_resolve("2026-12-06", fetch=lambda url: remote, baseline_url="https://example.invalid/lastmod.json")
        self.assertEqual(d["a/"], "2026-12-05")
        self.assertEqual(st["changed"], 0)

    def test_unreadable_remote_falls_back(self):
        self.run_resolve("2026-12-04", initial_dates={"a/": "2026-11-20"})
        d, st = self.run_resolve("2026-12-05", baseline_url="http://127.0.0.1:9/lastmod.json")
        self.assertEqual(d["a/"], "2026-11-20")

    def test_summary_and_sitemap_reader(self):
        self.assertEqual(lastmod.summary_line({"kept": 5, "changed": 2, "new": 1}), "lastmod: 据え置き 5 / 更新 2 / 新規 1")
        sm = self.root / "sitemap.xml"
        sm.write_text('<urlset><url><loc>https://s.jp/</loc><lastmod>2026-12-01</lastmod></url>'
                      '<url><loc>https://s.jp/a/b/</loc><lastmod>2026-11-02</lastmod></url></urlset>', encoding="utf-8")
        self.assertEqual(lastmod.read_sitemap_dates(sm, "https://s.jp/"), {"": "2026-12-01", "a/b/": "2026-11-02"})
        self.assertEqual(lastmod.read_sitemap_dates(self.root / "none.xml"), {})


if __name__ == "__main__":
    unittest.main()
