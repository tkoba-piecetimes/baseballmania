# -*- coding: utf-8 -*-
"""東京六大学野球連盟・東都大学野球連盟の取得スクリプトで共有するヘルパー。

大学野球は「勝ち点制」（同一カードで2先勝した方が勝ち点1）という独自ルールのため、
順位表は自前集計せず、各連盟公式サイトが計算済みの順位表をそのまま取得する
（ラグビー版のcompute_standingsに相当するロジックはここには存在しない）。
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (compatible; BaseballManiaBot/1.0)"

TAG_RE = re.compile(r"<[^>]+>")
TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)


def fetch(url: str, retries: int = 2, encoding: str = "utf-8") -> str:
    """礼儀正しく取得する: 失敗時は1回だけリトライし、成功・失敗に関わらず
    呼び出しごとに1秒あける（連盟サイトへの負荷軽減）。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    last_err = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                raw = res.read()
            return raw.decode(encoding, errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = e
            if attempt == retries - 1:
                break
            print(f"[warn] fetch failed ({e}), retrying in 5s... ({url})", file=sys.stderr)
            time.sleep(5)
        finally:
            time.sleep(1)
    raise last_err


def report_failure(title: str, message: str) -> None:
    """取り込みの失敗を標準エラー・Actions の注意・ジョブの要約に出す。"""
    msg = " ".join(message.split())
    print(f"[warn] {msg}", file=sys.stderr)
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::error title={title}::" + msg.replace("%", "%25"))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### {title}\n\n{msg}\n")


def shrink_reason(out_dir, result: dict) -> str | None:
    """試合・順位表・結果のどれかが前回の半分未満なら理由を返す。
    前回が無ければ比べない（リーグコードに年度が入るので、新年度は前回なし）。"""
    def read(name, default):
        path = out_dir / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default

    old = read("matches.json", [])
    rows = lambda s: sum(len(v) for v in s.values())
    scored = lambda ms: sum(1 for m in ms if m.get("home_score") is not None)
    for label, before, after in (("試合", len(old), len(result["matches"])),
                                 ("順位表", rows(read("standings.json", {})), rows(result["standings"])),
                                 ("結果", scored(old), scored(result["matches"]))):
        if after * 2 < before:
            return f"{label}が{before}件から{after}件に減りました"
    return None


def strip_tags(s: str) -> str:
    return TAG_RE.sub("", s).replace("&nbsp;", "").replace("　", "").strip()


def cells_of(row_html: str) -> list[str]:
    """<tr>...</tr> の中身から入れ子のないシンプルな<td>セルをテキストとして
    順番に取り出す（星取表のように<td>の中に<table>が無い行専用。
    日程表のように<td>の中に<table>が入れ子になっている行には使えない）。"""
    return [strip_tags(c) for c in TD_RE.findall(row_html)]


def normalize_pct(s: str) -> str:
    """勝率表記を「.714」形式に揃える（連盟によって"0.714"/".714"/"-"が混在）。"""
    s = s.strip()
    if not s or s == "-":
        return "-"
    if s.startswith("0."):
        return s[1:]
    return s


def to_int(s: str, default: int = 0) -> int:
    s = s.strip()
    return int(s) if re.fullmatch(r"-?\d+", s) else default
