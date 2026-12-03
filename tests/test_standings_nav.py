import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pipeline'))
import standings_nav as sn

TEAMS = [{"slug": "a", "name": "A大", "url": "../clubs/a/"},
         {"slug": "b", "name": "B大", "url": "../clubs/b/"},
         {"slug": "c", "name": "C大", "url": None}]


def m(mid, date, home, away, hs=None, as_=None, status="played", url="auto", label=None):
    return {"date": date, "home": home, "away": away, "home_score": hs, "away_score": as_, "status": status,
            "url": f"../matches/{mid}/" if url == "auto" else url, "label": label}


def table(matches, teams=TEAMS):
    return sn.hoshitori_html([{"name": None, "teams": teams, "matches": matches}])


class Hoshitori(unittest.TestCase):
    def test_played_cell_is_mark_and_score_from_row_view(self):
        html = table([m("x", "2026-11-01", "a", "b", 24, 17)])
        self.assertIn('<a href="../matches/x/" data-position="standings_hoshitori">○ 24–17</a>', html)
        self.assertIn('<a href="../matches/x/" data-position="standings_hoshitori">● 17–24</a>', html)

    def test_draw_mark(self):
        self.assertIn('△ 10–10', table([m("x", "2026-11-01", "a", "b", 10, 10)]))

    def test_unplayed_shows_date_and_undated_shows_mitei(self):
        html = table([m("x", "2026-12-06", "a", "b", status="scheduled"), m("y", None, "a", "c", status="scheduled")])
        self.assertIn('>12/6</a>', html)
        self.assertIn('>未定</a>', html)

    def test_self_cell_and_header(self):
        html = table([])
        self.assertEqual(html.count("<td>―</td>"), 3)
        self.assertIn("<h2>星取表</h2>", html)
        self.assertIn('<a href="../clubs/a/" data-position="standings_hoshitori">A大</a>', html)
        self.assertIn("未掲載", html)  # 試合データが無い組み合わせ

    def test_no_url_is_plain_text(self):
        html = table([m("x", "2026-11-01", "a", "b", 24, 17, url=None)])
        self.assertIn("<td>○ 24–17</td>", html)
        self.assertNotIn("../matches/x/", html)
        self.assertIn("<th scope=\"row\">C大</th>", html)  # チームページが無いチームも文字だけ

    def test_two_meetings_stack_by_date(self):
        html = table([m("late", "2026-12-06", "b", "a", status="scheduled"),
                      m("early", "2026-10-04", "a", "b", 7, 14)])
        self.assertIn('>● 7–14</a><br><a href="../matches/late/" data-position="standings_hoshitori">12/6</a>', html)

    def test_void_match_uses_label(self):
        html = table([m("x", "2026-10-24", "a", "b", status="void", label="中止")])
        self.assertIn('>中止</a>', html)

    def test_blocks_get_h3_only_when_split(self):
        one = sn.hoshitori_html([{"name": "総合", "teams": TEAMS, "matches": []}])
        self.assertNotIn("<h3>", one)
        two = sn.hoshitori_html([{"name": "Aブロック", "teams": TEAMS[:2], "matches": []},
                                 {"name": "Bブロック", "teams": TEAMS[1:], "matches": []}])
        self.assertIn("<h3>Aブロック</h3>", two)
        self.assertIn("<h3>Bブロック</h3>", two)
        self.assertEqual(two.count("<table"), 2)


class Recent(unittest.TestCase):
    def rec(self, matches, today="2026-12-04"):
        return sn.recent_html(TEAMS, matches, today, "../schedule/")

    def test_results_newest_first_max_three_and_next_soonest_first(self):
        ms = [m(f"p{i}", f"2026-11-0{i}", "a", "b", i, 0) for i in range(1, 5)]
        ms += [m("n2", "2026-12-20", "a", "c", status="scheduled"), m("n1", "2026-12-06", "b", "c", status="scheduled")]
        html = self.rec(ms)
        self.assertIn("<h2>直近の結果と次の試合</h2>", html)
        self.assertLess(html.index("p4"), html.index("p3"))
        self.assertNotIn("../matches/p1/", html)
        self.assertLess(html.index("n1"), html.index("n2"))
        self.assertIn("11/4 A大 4–0 B大", html)
        self.assertIn("12/6 B大 vs C大", html)
        self.assertIn("日程・結果をすべて見る →", html)
        self.assertIn('href="../schedule/"', html)

    def test_finished_league_shows_last_round_results_only(self):
        html = self.rec([m("p1", "2026-11-01", "a", "b", 1, 0)])
        self.assertIn("<h2>最終節の結果</h2>", html)
        self.assertNotIn("次の試合", html)

    def test_no_results_shows_next_only(self):
        html = self.rec([m("n", "2026-12-06", "a", "b", status="scheduled")])
        self.assertIn("<h2>次の試合</h2>", html)
        self.assertNotIn("<h3>", html)

    def test_nothing_to_show(self):
        self.assertEqual(self.rec([]), "")
        self.assertEqual(self.rec([m("x", "2026-10-01", "a", "b", status="void", label="中止")]), "")

    def test_past_dated_scheduled_is_not_next(self):
        html = self.rec([m("p", "2026-11-01", "a", "b", 1, 0), m("w", "2026-11-20", "a", "c", status="scheduled")])
        self.assertNotIn("../matches/w/", html)
        self.assertNotIn("最終節", html)  # 結果待ちが残っているので「最終節」とは言わない

    def test_link_less_next_game_is_text(self):
        html = self.rec([m("p", "2026-11-01", "a", "b", 1, 0), m("n", "2026-12-06", "a", "c", status="scheduled", url=None)])
        self.assertIn("<li>12/6 A大 vs C大</li>", html)

    def test_other_leagues_teams_are_ignored(self):
        self.assertEqual(self.rec([m("z", "2026-11-01", "a", "zzz", 1, 0)]), "")


class SwitchEntryHoldout(unittest.TestCase):
    def test_switch_excludes_self_and_puts_family_first(self):
        ls = [{"label": "L1", "url": "../l1/", "family": "x", "self": False},
              {"label": "L2", "url": "../l2/", "family": "y", "self": True},
              {"label": "L3", "url": "../l3/", "family": "y", "self": False}]
        html = sn.league_switch_html(ls)
        self.assertNotIn("L2", html)
        self.assertLess(html.index("L3"), html.index("L1"))
        self.assertEqual(sn.league_switch_html([ls[1]]), "")

    def test_entry_has_two_labeled_rows_and_top3_teams(self):
        html = sn.entry_html(TEAMS + [{"slug": "d", "name": "D大", "url": "../clubs/d/"}], "<p>S</p>", "<p>P</p>")
        self.assertIn("部員・マネージャーの方へ", html)
        self.assertIn("企業・OB・OGの方へ", html)
        self.assertIn("各チームのページでは、戦績とあわせて部ごとの案内を掲載しています。", html)
        self.assertIn('data-position="standings_entry_team">A大</a>', html)
        self.assertNotIn("D大", html)

    def test_holdout_path_forms(self):
        paths = ["/kansai-a/standings/", "kanto-league-1/standings/index.html", "/kansai-b/standings"]
        self.assertTrue(sn.in_holdout("/kansai-a/standings/", paths))
        self.assertTrue(sn.in_holdout("kansai-a/standings/index.html", paths))
        self.assertTrue(sn.in_holdout("/kanto-league-1/standings/", paths))
        self.assertTrue(sn.in_holdout("/kansai-b/standings/", paths))
        self.assertFalse(sn.in_holdout("/kanto-league-2/standings/", paths))
        self.assertFalse(sn.in_holdout("/kansai-a/", paths))
        self.assertFalse(sn.in_holdout("/kansai-a/standings/", []))


class SiteIntegration(unittest.TestCase):
    """generate_site 側の組み込み（戻り道・野球のデータ→正規化）。"""

    def setUp(self):
        import generate_site as gs
        self.gs = gs

    def test_back_link_added_once_and_not_when_present(self):
        gs = self.gs
        body = '<p class="breadcrumb">x</p><h1>t</h1>'
        out = gs.add_standings_back_link(body, "match", "../", "lg", "lg/matches/m1/")
        self.assertIn('href="../standings/index.html" data-position="match_to_standings">順位表を見る →</a>', out)
        self.assertEqual(gs.add_standings_back_link(out, "match", "../", "lg", "lg/matches/m1/"), out)
        team = gs.add_standings_back_link('<p class="lead">X 所属。</p>', "team", "../../", "lg", "lg/clubs/a/")
        self.assertIn('data-position="team_to_standings"', team)

    def _lg(self, matches):
        st = [{"rank": 1, "team": "A大", "slug": "a"}, {"rank": 2, "team": "B大", "slug": "b"}]
        return {"code": "lg", "standings": {"総合": st}, "matches": matches,
                "meta": {"competition": "X連盟", "division": "1部"}, "label": "X 2026年秋季リーグ戦"}

    @staticmethod
    def _m(mid, date, home, away, status, hs=None, as_=None):
        return {"id": mid, "date": date, "home": home, "away": away, "home_slug": home, "away_slug": away,
                "status": status, "home_score": hs, "away_score": as_, "note": ""}

    def test_baseball_card_stacks_games_and_drops_overdue_unplayed_of_played_card(self):
        gs = self.gs
        saved = list(gs._standings_leagues)
        gs._standings_leagues[:] = [self._lg([])]
        try:
            lg = self._lg([self._m("g1", "2026-09-19", "a", "b", "played", 5, 12),
                           self._m("g2", "2026-09-20", "b", "a", "scheduled"),     # 日付超過・同カードに実施済みあり→外す
                           self._m("g3", "2026-09-22", "b", "a", "played", 3, 3),
                           self._m("g4", "2026-12-10", "a", "b", "scheduled")])
            html = gs.standings_nav_blocks(lg, "../", "2026-12-04")
            cell = html["hoshitori"]
            self.assertIn("● 5–12</a><br>", cell)
            self.assertIn("△ 3–3</a>", cell)
            self.assertNotIn("g2", cell)
            self.assertIn("12/10</a>", cell)
            self.assertNotIn("g2", html["recent"])
        finally:
            gs._standings_leagues[:] = saved

    def test_baseball_overdue_card_without_results_is_labeled(self):
        gs = self.gs
        saved = list(gs._standings_leagues)
        gs._standings_leagues[:] = [self._lg([])]
        try:
            lg = self._lg([self._m("g1", "2026-09-20", "a", "b", "scheduled")])
            html = gs.standings_nav_blocks(lg, "../", "2026-12-04")
            self.assertIn("9/20 結果反映待ち", html["hoshitori"])
        finally:
            gs._standings_leagues[:] = saved


if __name__ == '__main__':
    unittest.main()
