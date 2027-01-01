# -*- coding: utf-8 -*-
"""対象連盟を順番に取得する（東京六大学・東都大学・東京新大学・中国地区・阪神）。

連盟ごとに独立してtry/exceptで囲み、1連盟の取得が失敗しても他の連盟の
取得を止めない（失敗した分は前回取得済みのdata/leagues/配下をそのまま残す）。
失敗が1つでもあれば非0で終了し、ワークフローはサイトの公開まで進めてからジョブを失敗にする。"""
import sys
import traceback

import fetch_big6
import fetch_big6_players
import fetch_tohto
import fetch_shintokyo
import fetch_chugoku
import fetch_hanshin
from common import report_failure


def run(label: str, fn) -> list[str]:
    """失敗の理由の一覧を返す（成功は空）。"""
    print(f"=== {label} ===")
    try:
        return fn()
    except Exception as e:  # 1連盟の失敗が他連盟の取得を止めないようにする
        traceback.print_exc()
        return [f"{label}: {e}"]


def main() -> int:
    failures: list[str] = []
    failures += run("東京六大学野球連盟（big6.gr.jp）", fetch_big6.main)
    failures += run("東京六大学野球連盟 個人成績（big6.gr.jp）", fetch_big6_players.main)
    failures += run("東都大学野球連盟（tohto-bbl.com）", fetch_tohto.main)
    failures += run("東京新大学野球連盟（new-tokyo-bbl.com）", fetch_shintokyo.main)
    failures += run("中国地区大学野球連盟（cubf5589.com）", fetch_chugoku.main)
    failures += run("阪神大学野球連盟（hanshin-bbl.com）", fetch_hanshin.main)
    if failures:
        report_failure("野球の取り込み失敗", "前回の内容を残します: " + " / ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
