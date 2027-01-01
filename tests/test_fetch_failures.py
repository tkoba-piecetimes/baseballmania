# -*- coding: utf-8 -*-
"""取り込みの失敗が成功扱いにならないことの確認（通信しない）。"""
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import fetch_all
import fetch_big6_players
import fetch_tohto
from common import shrink_reason

MODULES = (fetch_all.fetch_big6, fetch_all.fetch_big6_players, fetch_all.fetch_tohto,
           fetch_all.fetch_shintokyo, fetch_all.fetch_chugoku, fetch_all.fetch_hanshin)


def result(n, score=1):
    return {"matches": [{"home_score": score}] * n, "standings": {"総合": [{}] * n}}


@mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "", "GITHUB_STEP_SUMMARY": ""})
class Failures(unittest.TestCase):
    def test_shrink_is_reported(self):
        with TemporaryDirectory() as d:
            out = Path(d)
            self.assertIsNone(shrink_reason(out, result(0)))
            (out / "matches.json").write_text(json.dumps(result(10)["matches"]), encoding="utf-8")
            (out / "standings.json").write_text(json.dumps(result(10)["standings"]), encoding="utf-8")
            self.assertIsNone(shrink_reason(out, result(9)))
            self.assertIn("試合", shrink_reason(out, result(4)))
            self.assertIn("順位表", shrink_reason(out, {**result(10), "standings": {"総合": []}}))
            self.assertIn("結果", shrink_reason(out, result(10, None)))

    def test_failed_division_keeps_previous_file_and_is_returned(self):
        with TemporaryDirectory() as d:
            code = f"tohto1-{fetch_tohto.SEASON_YEAR}-{fetch_tohto.SEASONS[0][0]}"
            (Path(d) / code).mkdir()
            (Path(d) / code / "matches.json").write_text("[]", encoding="utf-8")
            with mock.patch.object(fetch_tohto, "DATA_DIR", Path(d)), \
                    mock.patch.object(fetch_tohto, "fetch_division", lambda *a: None):
                self.assertEqual(len(fetch_tohto.main()), 1)
            self.assertEqual((Path(d) / code / "matches.json").read_text(encoding="utf-8"), "[]")

    def test_lost_ranking_keeps_previous_players(self):
        with TemporaryDirectory() as d:
            out = Path(d) / f"rikudai-{fetch_big6_players.SEASON_YEAR}-haru"
            out.mkdir()
            before = json.dumps({"batting": [{}] * 10, "pitching": [{}] * 5})
            (out / "players.json").write_text(before, encoding="utf-8")
            with mock.patch.object(fetch_big6_players, "DATA_DIR", Path(d)), \
                    mock.patch.object(fetch_big6_players, "fetch_ranking", lambda *a: []):
                self.assertEqual(len(fetch_big6_players.main()), 1)
            self.assertEqual((out / "players.json").read_text(encoding="utf-8"), before)

    def test_one_failure_exits_nonzero_after_all_steps(self):
        mocks = [mock.patch.object(m, "main", return_value=[]) for m in MODULES]
        started = [m.start() for m in mocks]
        try:
            started[0].side_effect = OSError("down")
            self.assertEqual(fetch_all.main(), 1)
            for m in started:
                m.assert_called_once()
        finally:
            mock.patch.stopall()


if __name__ == "__main__":
    unittest.main()
