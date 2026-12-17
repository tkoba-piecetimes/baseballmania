# -*- coding: utf-8 -*-
"""data/leagues/ の正規化JSONから静的サイト「ベースボールマニア」（site/）を生成する。

URL構造:
  site/index.html                     ポータルトップ（連盟・シーズン一覧・最新結果）
  site/<league>/index.html            リーグトップ（最新結果・日程・順位）
  site/<league>/schedule/ 等          リーグ別の日程・順位表・チーム一覧
  site/<league>/clubs/<slug>/         チームページ
  site/<league>/matches/<id>/         試合ページ
  site/articles/ glossary/ videos/    全リーグ共通コンテンツ（現状は空でも動作する）

大学野球は「勝ち点制」（同一カード2先勝制）という独自ルールのため、順位表は
連盟公式サイトが計算済みの値をそのまま使う（自前集計はしない）。
"""
import json
import re
import shutil
from datetime import date
from html import escape
from pathlib import Path

import lastmod
import postprocess
import related
import standings_nav
from team_slugs import full_name_for

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SITE = ROOT / "site"
ASSETS = ROOT / "assets"
CONTENT = ROOT / "content" / "articles"
REDIRECTS_FILE = ROOT / "content" / "redirects.json"  # 消した記事 → 転送先（サイト内パス）の表
DIAGRAMS = ASSETS / "diagrams"          # 記事内SVG図（![キャプション](diagram:slug)）
GLOSSARY_FILE = DATA / "glossary.json"  # 用語辞典（自動説明）。無ければ機能オフ
GLOSSARY_MAX_PER_ARTICLE = 20

SITE_BASE = "https://baseballmania.jp/"
GA_MEASUREMENT_ID = "G-KZF979BFLV"  # GA4「ベースボールマニア」専用プロパティ（549901663）
GSC_VERIFICATION = "0X77J6-cDQak8VJkyt1PGegqMjZwEI2HWAYjkwl3OF0"  # Search Console所有権確認トークン（アカウント共通）

# ---- ツナカレ接続導線（部活メディア→ツナカレ接続設計 2026-08 D2改訂版）
_UTM = "utm_source=baseballmania&utm_medium=referral"
SPONSOR_CTA_URL = f"https://tunakare.jp/?{_UTM}&utm_campaign=sponsor"  # 「応援できる部活を探す」先（cv_sponsor_click後方互換）
LISTING_LP_URL = f"https://lp.tunakare.jp/s01/?{_UTM}&utm_campaign=listing"  # 学生団体向けLP（協賛募集の無料掲載）
MEDIA_CONTACT_URL = f"https://media.tunakare.jp/contact/student/?{_UTM}&utm_campaign=media-pr"  # 取材依頼（汎用問い合わせ）
SHUKATSU_URL = f"https://shukatsu.tunakare.jp/?{_UTM}&utm_campaign=shukatsu"  # 学生個人の就活相談
CAREER_URL = f"https://career.tunakare.jp/?{_UTM}&utm_campaign=career"  # OB/OG向け転職・キャリア相談
BIZ_GUIDE_URL = f"https://career.tunakare.jp/biz/guide?{_UTM}&utm_campaign=biz-guide"  # 企業向け採用ガイド資料DL
SPORT_NAME = "野球"  # 木場さん決定2026-09-09: 学生向け導線の競技名
GAKUCHIKA_URL = f"https://shukatsu.tunakare.jp/download/gakuchika-template?{_UTM}&utm_campaign=gakuchika-template"  # 競技別ガクチカテンプレ資料DL
SHUKATSU_BAND_URL = "https://shukatsu.tunakare.jp/register?utm_source=baseballmania&utm_medium=cta&utm_campaign=shukatsu_band"  # 就活相談の登録ページ（記事末尾・チームページ末尾の帯）
# 順位表ページの「目的別の入口」（2026-12-04）。リンク先は既存の就活相談の帯・協賛の行と同じで utm_campaign だけ変える
SHUKATSU_ENTRY_URL = SHUKATSU_BAND_URL.replace("utm_campaign=shukatsu_band", "utm_campaign=standings_entry")
SPONSOR_ENTRY_URL = SPONSOR_CTA_URL.replace("utm_campaign=sponsor", "utm_campaign=standings_entry")
GAKUCHIKA_DATA_URL = f"https://shukatsu.tunakare.jp/download/gakuchika-template?{_UTM}&utm_campaign=gakuchika-data"  # データページの学生向け帯

# ---- お問い合わせ（中立リレーAPI経由・運営元秘匿。メディアSNS統合要件定義_2026-08 §3-1）
CONTACT_MEDIA_KEY = "baseball"
CONTACT_RELAY_URL = "https://mania-contact.vercel.app/api/contact"

WEEKDAYS_JP = ["月", "火", "水", "木", "金", "土", "日"]
SEASON_YEAR = 2026
LEAGUE_ORDER = [
    "rikudai-2026-haru", "rikudai-2026-aki",
    "tohto1-2026-haru", "tohto1-2026-aki",
    "tohto2-2026-haru", "tohto2-2026-aki",
    "tohto3-2026-haru", "tohto3-2026-aki",
    "tohto4-2026-haru", "tohto4-2026-aki",
    "shintokyo1-2026-aki", "shintokyo2-2026-aki",
    "shintokyo3-2026-aki", "shintokyo4-2026-aki",
    "chugoku1-2026-aki", "chugoku2-2026-aki", "chugoku3-2026-aki",
    "hanshin1-2026-aki", "hanshin2e-2026-aki", "hanshin2w-2026-aki",
]
COMPETITION_ORDER = [
    "東京六大学野球連盟", "東都大学野球連盟",
    "東京新大学野球連盟", "中国地区大学野球連盟", "阪神大学野球連盟",
]
SEASON_ORDER = ["春季", "秋季"]

_sitemap_paths: list[str] = []
_standings_leagues: list[dict] = []   # 順位表ページを持つリーグ（main() で設定）。ほかのリーグの順位表の一覧に使う


# ---------------------------------------------------------------- data loading

def load_leagues():
    leagues = []
    for code in LEAGUE_ORDER:
        d = DATA / "leagues" / code
        if not (d / "matches.json").exists():
            continue
        players = None
        if (d / "players.json").exists():
            players = json.loads((d / "players.json").read_text(encoding="utf-8"))
            if not players.get("batting") and not players.get("pitching"):
                players = None
        lg = {
            "code": code,
            "matches": json.loads((d / "matches.json").read_text(encoding="utf-8")),
            "standings": json.loads((d / "standings.json").read_text(encoding="utf-8")),
            "teams": json.loads((d / "teams.json").read_text(encoding="utf-8")),
            "meta": json.loads((d / "meta.json").read_text(encoding="utf-8")),
            "players": players,
        }
        lg["label"] = lg["meta"]["league"]
        leagues.append(lg)
    # 同じ大会・部の「もう一方のシーズン」を探せるように索引を作る
    by_key: dict[tuple, dict] = {}
    for lg in leagues:
        key = (lg["meta"]["competition"], lg["meta"]["division"])
        by_key.setdefault(key, {})[lg["meta"]["season_code"]] = lg
    for lg in leagues:
        key = (lg["meta"]["competition"], lg["meta"]["division"])
        lg["siblings"] = by_key.get(key, {})
    return leagues


_EMPTY_TABLE_SECTION = re.compile(
    r"^## [^\n]*\n\n\|[^\n]*\|[ \t]*\n\|[ \t:|-]+\|[ \t]*\n(?=\n|\Z)", re.M)


def strip_empty_tables(body):
    """見出しの直下が、見出し行と区切り行だけでデータ行の無い表のとき、その見出しと表を外す。"""
    return re.sub(r"\n{3,}", "\n\n", _EMPTY_TABLE_SECTION.sub("", body))


def load_redirects(path=None):
    """消した記事の転送表 {"articles/<slug>/": "articles/<転送先slug>/"} を読む。無ければ空。"""
    path = Path(path or REDIRECTS_FILE)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def redirect_page(target_url):
    """転送だけを行う小さなページ（noindex・canonical は転送先・meta refresh）。"""
    u = escape(target_url, quote=True)
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>ページを移動しました | ベースボールマニア</title>
<meta name="robots" content="noindex, follow">
<link rel="canonical" href="{u}">
<meta http-equiv="refresh" content="0; url={u}">
</head>
<body>
<p><a href="{u}">移動先のページへ</a></p>
</body>
</html>
"""


def write_redirects(redirects, site=None, site_base=None):
    """転送表の各ページを書く。sitemap・記事一覧には載せない。書いたパスの一覧を返す。"""
    site = Path(site or SITE)
    site_base = site_base or SITE_BASE
    done = []
    for src, dst in redirects.items():
        out = site / src.strip("/") / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(redirect_page(site_base + dst.lstrip("/")), encoding="utf-8")
        done.append(src)
    return done


def load_articles():
    if not CONTENT.exists():
        return []
    arts = []
    for f in sorted(CONTENT.glob("*.md")):
        raw = f.read_text(encoding="utf-8")
        _, fm, body = raw.split("---", 2)
        a = {"slug": f.stem, "body": strip_empty_tables(body.strip())}
        for line in fm.strip().splitlines():
            k, _, v = line.partition(":")
            a[k.strip()] = v.strip()
        arts.append(a)
    arts.sort(key=lambda a: (a.get("date", ""), a["slug"]), reverse=True)
    return arts


# ---------------------------------------------------------------- text helpers

def date_jp(iso, with_year=False):
    d = date.fromisoformat(iso)
    wd = WEEKDAYS_JP[d.weekday()]
    return (f"{d.year}年" if with_year else "") + f"{d.month}月{d.day}日（{wd}）"


def score_str(m):
    return f'{m["home_score"]} - {m["away_score"]}' if m["status"] == "played" else "—"


def club_label(team):
    return f"{full_name_for(team)}硬式野球部"


def match_headline(m):
    if m["status"] != "played":
        d = f'（{date_jp(m["date"])}）' if m["date"] else ""
        return f'{m["home"]} vs {m["away"]}{d}'
    hs, as_ = m["home_score"], m["away_score"]
    if hs == as_:
        return f'{m["home"]} {hs}-{as_} {m["away"]} 引き分け'
    winner = m["home"] if hs > as_ else m["away"]
    return f'{winner}が勝利　{m["home"]} {hs}-{as_} {m["away"]}'


def match_report(m, standings, league_name):
    d = date_jp(m["date"], with_year=True) if m["date"] else "日程未定"
    if m["status"] != "played":
        if m["time"] not in ("未定", "第1試合終了後"):
            return (f'{d}、{m["venue"]}にて{league_name}の'
                    f'{m["home"]}対{m["away"]}が{m["time"]}に行われる予定です。')
        return (f'{d}、{m["venue"]}にて{league_name}の'
                f'{m["home"]}対{m["away"]}が行われる予定です。')
    hs, as_ = m["home_score"], m["away_score"]
    base = (f'{d}、{m["venue"]}にて{league_name}の'
            f'{m["home"]}対{m["away"]}が行われました。')
    if hs == as_:
        result = f'試合は{hs}-{as_}で引き分けとなりました。'
    else:
        winner = m["home"] if hs > as_ else m["away"]
        loser = m["away"] if hs > as_ else m["home"]
        result = f'試合は{winner}が{max(hs, as_)}-{min(hs, as_)}で{loser}を下しました。'
    ctx = ""
    for e in standings.get("総合", []):
        if hs != as_ and e["team"] == (m["home"] if hs > as_ else m["away"]):
            ctx = f'この結果、{e["team"]}は{league_name}で{e["rank"]}位（勝ち点{e["points"]}）につけています。'
    return base + result + ctx


def compute_run_totals(matches):
    """試合結果（スコア）からチームごとの総得点・総失点を自前集計する。
    順位・勝ち点・勝率は連盟公式の勝ち点制の値をそのまま使うが（common.py参照）、
    得点・失点は連盟の順位表に含まれないため、このサイト側でmatches.jsonから
    追加集計している列。"""
    totals: dict[str, dict] = {}
    for m in matches:
        if m["status"] != "played" or m["home_score"] is None or m["away_score"] is None:
            continue
        for team, gf, ga in ((m["home"], m["home_score"], m["away_score"]),
                              (m["away"], m["away_score"], m["home_score"])):
            t = totals.setdefault(team, {"runs_for": 0, "runs_against": 0})
            t["runs_for"] += gf
            t["runs_against"] += ga
    return totals


def h2h_list(a, b, matches):
    out = [m for m in matches
           if m["status"] == "played" and {m["home"], m["away"]} == {a, b}]
    out.sort(key=lambda m: m["date"] or "", reverse=True)
    return out


def newest_first(ms):
    """試合を日付の新しい順に並べる（同日は元の並びのまま。日付なしは末尾）。"""
    return sorted(ms, key=lambda m: m["date"] or "", reverse=True)


def recent_results(team, matches, n=3):
    ms = [m for m in matches
          if m["status"] == "played" and team in (m["home"], m["away"])]
    return newest_first(ms)[:n]


def result_mark(m, team):
    gf = m["home_score"] if m["home"] == team else m["away_score"]
    ga = m["away_score"] if m["home"] == team else m["home_score"]
    return "○" if gf > ga else ("△" if gf == ga else "●")


def badge(mark):
    cls = {"○": "w", "△": "d", "●": "l"}[mark]
    return f'<span class="mk mk-{cls}">{mark}</span>'


def jsonld_start_end(m):
    """開始日時（判明していれば）と、それを基準に約3時間後と推定した終了日時を返す。
    時刻が不明・未定の場合は日付のみ（startDate=endDate=試合日）とする。"""
    if m["date"] and m["time"] and m["time"] not in ("未定", "第1試合終了後"):
        try:
            from datetime import datetime, timedelta
            h, mi = m["time"].split(":")
            start_dt = datetime.fromisoformat(m["date"]).replace(hour=int(h), minute=int(mi))
            end_dt = start_dt + timedelta(hours=3)
            return start_dt.strftime("%Y-%m-%dT%H:%M:00+09:00"), end_dt.strftime("%Y-%m-%dT%H:%M:00+09:00")
        except (ValueError, TypeError):
            pass
    return m["date"], m["date"]


def jsonld_description(m, league_name):
    """JSON-LD用の簡潔な試合説明文。match_report()のロジックを簡略化したもの。"""
    d = date_jp(m["date"], with_year=True) if m["date"] else "日程未定"
    if m["status"] != "played":
        if m["time"] not in ("未定", "第1試合終了後"):
            return (f'{d}、{m["venue"]}にて{league_name}の'
                    f'{m["home"]}対{m["away"]}が{m["time"]}に行われる予定です。')
        return (f'{d}、{m["venue"]}にて{league_name}の'
                f'{m["home"]}対{m["away"]}が行われる予定です。')
    hs, as_ = m["home_score"], m["away_score"]
    base = (f'{d}、{m["venue"]}にて{league_name}の'
            f'{m["home"]}対{m["away"]}が行われました。')
    if hs == as_:
        result = f'試合は{hs}-{as_}で引き分けとなりました。'
    else:
        winner = m["home"] if hs > as_ else m["away"]
        loser = m["away"] if hs > as_ else m["home"]
        result = f'試合は{winner}が{max(hs, as_)}-{min(hs, as_)}で{loser}を下しました。'
    return base + result


def jsonld_sports_event(m, league_name):
    start_date, end_date = jsonld_start_end(m)
    home_team = {"@type": "SportsTeam", "name": club_label(m["home"])}
    away_team = {"@type": "SportsTeam", "name": club_label(m["away"])}
    data = {
        "@context": "https://schema.org",
        "@type": "SportsEvent",
        "name": f'{league_name} {m["home"]} vs {m["away"]}',
        "startDate": start_date,
        "endDate": end_date,
        "description": jsonld_description(m, league_name),
        "location": {
            "@type": "Place",
            "name": m["venue"],
            "address": {"@type": "PostalAddress", "addressCountry": "JP"},
        },
        "homeTeam": home_team,
        "awayTeam": away_team,
        "performer": [home_team, away_team],
        "sport": "Baseball",
    }
    return ('<script type="application/ld+json">'
            + json.dumps(data, ensure_ascii=False) + "</script>")


# ---------------------------------------------------------------- markdown

def md_inline(s):
    s = escape(s, quote=False)
    s = s.replace("&lt;!-- index-lane-link --&gt;", "<!-- index-lane-link -->")
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return s


DIAGRAM_RE = re.compile(r"^!\[([^\]]*)\]\(diagram:([a-z0-9][a-z0-9-]*)\)$")


def svg_size(slug, article=""):
    """assets/diagrams/<slug>.svg の viewBox から (幅, 高さ) を返す。無ければビルド失敗。"""
    f = DIAGRAMS / f"{slug}.svg"
    if not f.exists():
        raise ValueError(f"図 diagram:{slug} が見つかりません（{f}）記事: {article or '(不明)'}")
    head = f.read_text(encoding="utf-8")[:2000]
    m = re.search(r'viewBox\s*=\s*"\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)\s*"', head)
    if not m:
        return None
    fmt = lambda v: str(int(float(v))) if float(v) == int(float(v)) else v
    return fmt(m.group(1)), fmt(m.group(2))


def diagram_figure(caption, slug, rel, article=""):
    size = svg_size(slug, article)
    wh = f' width="{size[0]}" height="{size[1]}"' if size else ""
    cap = escape(caption)
    return (f'<figure class="diagram"><img src="{rel}assets/diagrams/{slug}.svg" alt="{cap}" '
            f'loading="lazy"{wh}><figcaption>{cap}</figcaption></figure>')


def load_glossary_terms():
    """data/glossary.json の terms。ファイルが無ければ None（機能オフ）。"""
    if not GLOSSARY_FILE.exists():
        return None
    return json.loads(GLOSSARY_FILE.read_text(encoding="utf-8")).get("terms", [])


_TAG_RE = re.compile(r"<[^>]*>")
_VOID = {"img", "br", "hr", "input", "meta", "link", "wbr"}
_SKIP_ANCESTORS = {"h1", "h2", "h3", "h4", "h5", "h6", "a", "th", "svg", "script", "style", "button"}
_TEXT_ANCESTORS = {"p", "li", "td", "figcaption"}
_KATA = re.compile(r"[ァ-ヺーヽヾ]")  # 中黒「・」や「゠」は区切りなので含めない
_ALNUM = re.compile(r"[A-Za-z0-9]")


def _edge_ok(text, start, end):
    """カタカナ/英数字の語は、前後が同種の文字なら別の語の一部とみなしてマッチさせない。"""
    first, last = text[start], text[end - 1]
    prev = text[start - 1] if start > 0 else ""
    nxt = text[end] if end < len(text) else ""
    for ch, nb in ((first, prev), (last, nxt)):
        if not nb:
            continue
        if _KATA.match(ch) and _KATA.match(nb):
            return False
        if _ALNUM.match(ch) and _ALNUM.match(nb):
            return False
    return True


def _term_span(t, article="", link=False):
    tip = escape(t["short"], quote=False)
    img = ""
    if t.get("diagram"):
        size = svg_size(t["diagram"], article or f'glossary:{t["id"]}')
        wh = f' width="{size[0]}" height="{size[1]}"' if size else ""
        img = (f'<img src="{{rel}}assets/diagrams/{t["diagram"]}.svg" alt="" loading="lazy"{wh}>')
    more = (f'<a class="term-more" href="{{rel}}glossary/#term-{escape(t["id"])}">用語辞典で見る</a>'
            if link else "")
    return (f'<span class="term" tabindex="0" role="button" aria-expanded="false" data-term="{escape(t["id"])}">'
            f'{{text}}<span class="term-tip" role="tooltip">{tip}{img}{more}</span></span>')


def apply_glossary(html, terms, rel="", max_terms=GLOSSARY_MAX_PER_ARTICLE, article="", glossary_link=False):
    """本文HTML中、各用語の最初の出現1か所だけを .term で包む。"""
    if not terms:
        return html
    by_form = {}
    for t in terms:
        for form in [t["term"], *t.get("aliases", [])]:
            by_form.setdefault(escape(form, quote=False), t)
    forms = sorted(by_form, key=len, reverse=True)
    pat = re.compile("|".join(re.escape(f) for f in forms))
    used, stack, out, pos = set(), [], [], 0

    def convert(text):
        res, last = [], 0
        for m in pat.finditer(text):
            t = by_form[m.group(0)]
            if t["id"] in used or len(used) >= max_terms or not _edge_ok(text, m.start(), m.end()):
                continue
            used.add(t["id"])
            span = _term_span(t, article, glossary_link).replace("{rel}", rel)
            res.append(text[last:m.start()])
            res.append(span.replace("{text}", m.group(0)))
            last = m.end()
        res.append(text[last:])
        return "".join(res)

    for m in _TAG_RE.finditer(html):
        text = html[pos:m.start()]
        if text:
            ok = any(x in _TEXT_ANCESTORS for x in stack) and not any(x in _SKIP_ANCESTORS for x in stack)
            out.append(convert(text) if ok else text)
        tag = m.group(0)
        out.append(tag)
        pos = m.end()
        tm = re.match(r"<(/?)([A-Za-z][A-Za-z0-9]*)", tag)
        if tm:
            name = tm.group(2).lower()
            if tm.group(1):
                if name in stack:
                    while stack and stack.pop() != name:
                        pass
            elif name not in _VOID and not tag.endswith("/>"):
                stack.append(name)
    out.append(html[pos:])
    return "".join(out)


def md_to_html(md, rel="", article=""):
    out, para = [], []
    in_ul = in_ol = in_table = False

    def close_blocks():
        nonlocal in_ul, in_ol, in_table
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False
        if in_table:
            out.append("</tbody></table></div>")
            in_table = False

    def flush_para():
        nonlocal para
        if para:
            out.append("<p>" + md_inline(" ".join(para)) + "</p>")
            para = []

    for line in md.splitlines():
        s = line.strip()
        dm = DIAGRAM_RE.match(s)
        if dm:
            flush_para(); close_blocks()
            out.append(diagram_figure(dm.group(1), dm.group(2), rel, article))
            continue
        if s.startswith("|") and s.endswith("|") and len(s) > 1:
            flush_para()
            if in_ul or in_ol:
                close_blocks()
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r"[-: ]+", c) for c in cells):
                continue
            if not in_table:
                out.append('<div class="tbl"><table><thead><tr>'
                           + "".join(f"<th>{md_inline(c)}</th>" for c in cells)
                           + "</tr></thead><tbody>")
                in_table = True
            else:
                out.append("<tr>" + "".join(f"<td>{md_inline(c)}</td>" for c in cells) + "</tr>")
            continue
        if in_table:
            out.append("</tbody></table></div>")
            in_table = False
        if not s:
            flush_para()
            close_blocks()
        elif s.startswith("### "):
            flush_para(); close_blocks()
            out.append(f"<h3>{md_inline(s[4:])}</h3>")
        elif s.startswith("## "):
            flush_para(); close_blocks()
            out.append(f"<h2>{md_inline(s[3:])}</h2>")
        elif s.startswith("- "):
            flush_para()
            if not in_ul:
                close_blocks()
                out.append("<ul>")
                in_ul = True
            out.append(f"<li>{md_inline(s[2:])}</li>")
        elif re.match(r"^\d+\.\s", s):
            flush_para()
            if not in_ol:
                close_blocks()
                out.append("<ol>")
                in_ol = True
            item = re.sub(r"^\d+\.\s", "", s)
            out.append(f"<li>{md_inline(item)}</li>")
        else:
            para.append(s)
    flush_para()
    close_blocks()
    return "\n".join(out)


# ---------------------------------------------------------------- page shell

NAV_ITEMS = [
    ("index.html", "トップ"),
    ("contact/index.html", "お問い合わせ"),
]


def league_subnav(lg, L):
    items = [("index.html", "リーグトップ"), ("schedule/index.html", "日程・結果"),
             ("standings/index.html", "順位表"), ("teams/index.html", "チーム")]
    if lg.get("players"):
        items.append(("players/index.html", "個人成績"))
    links = "".join(f'<a href="{L}{href}">{label}</a>' for href, label in items)
    season_html = ""
    sib = lg.get("siblings") or {}
    if len(sib) > 1:
        parts = []
        for code in ("haru", "aki"):
            other = sib.get(code)
            if not other:
                continue
            label = other["meta"]["season_name"]
            if other["code"] == lg["code"]:
                parts.append(f'<span class="season-current">{escape(label)}</span>')
            else:
                # L は現リーグ配下からリーグルート（code/）への相対パス。
                # そこからさらに1段上がるとサイトルートに出る。
                parts.append(f'<a href="{L}../{other["code"]}/index.html">{escape(label)}</a>')
        if len(parts) > 1:
            season_html = f'<span class="season-switch">シーズン: {" / ".join(parts)}</span>'
    return ('<div class="league-nav"><div class="league-nav-inner">'
            f'<span class="league-name">{escape(lg["label"])}</span>{links}{season_html}</div></div>')


def page(rel, title, body, meta, *, path="", desc="", extra_head="", og_type="website",
         subnav="", sitemap=True, sticky="", page_type="other"):
    if sitemap:
        _sitemap_paths.append(path)
    else:
        extra_head = '<meta name="robots" content="noindex, nofollow">\n' + extra_head
    desc = desc or "東京六大学野球・東都大学野球の試合結果・日程・順位表を毎日更新する大学野球情報メディア。"
    url = SITE_BASE + path
    og_image = ""
    if (ASSETS / "ogp.png").exists():
        og_image = (f'<meta property="og:image" content="{SITE_BASE}assets/ogp.png">\n'
                    '<meta name="twitter:card" content="summary_large_image">\n')
    ga = ""
    if GA_MEASUREMENT_ID:
        ga = (f'<script async src="https://www.googletagmanager.com/gtag/js?id={GA_MEASUREMENT_ID}"></script>'
              '<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}'
              f"gtag('js',new Date());gtag('config','{GA_MEASUREMENT_ID}');</script>")
    gsc = (f'<meta name="google-site-verification" content="{GSC_VERIFICATION}">\n'
           if GSC_VERIFICATION else "")
    nav = "".join(f'<a href="{rel}{href}">{label}</a>' for href, label in NAV_ITEMS)
    body_class = ' class="has-sticky-cta"' if sticky else ""
    body_class += f' data-page-type="{page_type}"'
    if "sources" in meta:
        src_html = " / ".join(
            f'<a href="{escape(s["url"])}">{escape(s["label"])}</a>' for s in meta["sources"])
    else:
        src_html = f'<a href="{escape(meta["source_url"])}">{escape(meta["source"])}</a>'
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{gsc}<title>{escape(title)}</title>
<meta name="description" content="{escape(desc)}">
<meta property="og:title" content="{escape(title)}">
<meta property="og:description" content="{escape(desc)}">
<meta property="og:type" content="{og_type}">
<meta property="og:url" content="{escape(url)}">
<meta property="og:site_name" content="ベースボールマニア">
{og_image}<link rel="icon" href="{rel}assets/favicon.svg" type="image/svg+xml">
<link rel="canonical" href="{escape(url)}">
{extra_head}{ga}
<link rel="stylesheet" href="{rel}style.css">
</head>
<body{body_class}>
<header class="site-header">
  <div class="header-inner">
    <a class="brand" href="{rel}index.html"><span class="brand-tick"></span>ベースボールマニア<span class="brand-sub">JAPAN COLLEGE BASEBALL</span></a>
    <nav class="global-nav">{nav}</nav>
  </div>
</header>
{subnav}
<main>
{body}
</main>
<footer class="site-footer">
  <div class="footer-inner">
    <p class="footer-brand">ベースボールマニア</p>
    <nav class="footer-nav">{nav}</nav>
    <p>試合データ出典: {src_html}
    （情報更新日: {escape(meta['fetched_at'][:10])}）</p>
    <p>ベースボールマニアは大学野球の情報メディアです。掲載の日程・結果・順位表は各連盟公式サイトの発表に基づいています。最新の確定情報は各連盟公式サイトをご確認ください。</p>
    <p>運営：株式会社PieceTimes</p>
  </div>
</footer>
{sticky}
{CTA_VIEW_SCRIPT}
{standings_nav.NAV_CLICK_SCRIPT}
</body>
</html>"""


def write_page(path, html):
    out = SITE / path / "index.html" if path else SITE / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")


# ---------------------------------------------------------------- components

def match_row(m, L, league_label=None, league_code=None):
    link = f'{L}matches/{m["id"]}/index.html' if league_code is None else f'{league_code}/matches/{m["id"]}/index.html'
    lg_cell = f'<td><span class="cat">{escape(league_label)}</span></td>' if league_label else ""
    d = date_jp(m["date"]) if m["date"] else "未定"
    return (f'<tr><td>{d}</td>{lg_cell}<td>{escape(m["time"])}</td>'
            f'<td><a href="{link}">{escape(m["home"])} vs {escape(m["away"])}</a></td>'
            f'<td class="score">{score_str(m)}</td>'
            f'<td class="venue">{escape(m["venue"])}</td></tr>')


def match_table(rows, with_league=False):
    lg_th = "<th>リーグ</th>" if with_league else ""
    return (f'<div class="tbl"><table><thead><tr><th>日付</th>{lg_th}<th>時間</th>'
            '<th>対戦</th><th>スコア</th><th>球場</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def standings_table(entries, L):
    has_runs = all("run_diff" in e for e in entries)
    runs_th = "<th>得点</th><th>失点</th><th>得失点差</th>" if has_runs else ""

    def runs_cells(e):
        if not has_runs:
            return ""
        diff = e["run_diff"]
        diff_str = f'+{diff}' if diff > 0 else str(diff)
        return f'<td>{e["runs_for"]}</td><td>{e["runs_against"]}</td><td>{diff_str}</td>'

    rows = "".join(
        f'<tr><td class="rank">{e["rank"]}</td>'
        f'<td><a href="{L}clubs/{e["slug"]}/index.html">{escape(e["team"])}</a></td>'
        f'<td>{e["games"]}</td><td>{e["wins"]}</td><td>{e["losses"]}</td><td>{e["draws"]}</td>'
        f'<td><strong>{e["points"]}</strong></td><td>{escape(e["win_pct"])}</td>{runs_cells(e)}</tr>'
        for e in entries)
    return ('<div class="tbl"><table><thead><tr><th>順位</th><th>チーム</th><th>試合</th>'
            f'<th>勝</th><th>敗</th><th>分</th><th>勝点</th><th>勝率</th>{runs_th}</tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def batting_table(entries, L):
    rows = "".join(
        f'<tr><td class="rank">{e["rank"]}</td>'
        f'<td><a href="{L}clubs/{e["slug"]}/index.html">{escape(e["team"])}</a></td>'
        f'<td>{escape(e["name"])}</td>'
        f'<td>{e["games"]}</td><td>{e["at_bats"]}</td><td>{e["hits"]}</td>'
        f'<td>{e["home_runs"]}</td><td>{e["rbi"]}</td>'
        f'<td><strong>{escape(e["avg"])}</strong></td></tr>'
        for e in entries)
    return ('<div class="tbl"><table><thead><tr><th>順位</th><th>チーム</th><th>選手</th>'
            '<th>試合</th><th>打数</th><th>安打</th><th>本塁打</th><th>打点</th>'
            '<th>打率</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def pitching_table(entries, L):
    rows = "".join(
        f'<tr><td class="rank">{e["rank"]}</td>'
        f'<td><a href="{L}clubs/{e["slug"]}/index.html">{escape(e["team"])}</a></td>'
        f'<td>{escape(e["name"])}</td>'
        f'<td>{e["games"]}</td><td>{e["wins"]}</td><td>{e["losses"]}</td>'
        f'<td>{escape(e["innings"])}</td><td>{e["strikeouts"]}</td>'
        f'<td><strong>{escape(e["era"])}</strong></td></tr>'
        for e in entries)
    return ('<div class="tbl"><table><thead><tr><th>順位</th><th>チーム</th><th>選手</th>'
            '<th>試合</th><th>勝</th><th>敗</th><th>投球回</th><th>奪三振</th>'
            '<th>防御率</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def article_card(a, rel):
    return (f'<div class="digest-card"><p class="cat-line"><span class="cat">{escape(a["category"])}</span>'
            f' <span class="note">{escape(a["date"])}</span></p>'
            f'<h3><a href="{rel}articles/{a["slug"]}/index.html">{escape(a["title"])}</a></h3>'
            f'<p class="note">{escape(a["description"])}</p></div>')


# ---------------------------------------------------------------- tunakare CTA components

def cta_lane(label, url, event, *, outline=False, position="sponsor_block"):
    """ツナカレ系リンク1本分（「PR」表記・rel=noopener sponsored・GA4イベント発火）。
    data-cta/data-position はD: CTA表示回数計測（IntersectionObserver）用。"""
    cls = "cta cta-outline" if outline else "cta"
    return (f'<p class="sponsor-lane" data-cta="{escape(event)}" data-position="{escape(position)}">'
            f'<span class="pr-tag">PR</span>'
            f'<a class="{cls}" href="{escape(url)}" target="_blank" rel="noopener sponsored" '
            + _gtag_onclick(event, position) + f'>{escape(label)} →</a></p>')


def _gtag_onclick(event, position, **extra):
    """クリック計測の onclick 属性。設置場所(position)とページ種別(body の data-page-type)を付ける。"""
    params = "".join(f"{k}:'{v}'," for k, v in extra.items())
    return (f'onclick="window.gtag&&gtag(\'event\',\'{event}\',{{{params}position:\'{position}\','
            'page_type:document.body.dataset.pageType})"')


def contact_feature_cta(rel):
    """チーム・大学ページ向け: 部の紹介記事（無料）の依頼導線。location=team-feature で計測。"""
    return ('<p class="contact-cta">この部の関係者の方へ：部の紹介記事を無料で作成します。'
            f'<a href="{rel}contact/index.html?type=feature" data-cta="contact_click" data-cta-location="team-feature" '
            + _gtag_onclick("contact_click", "contact_team-feature", location="team-feature") + '>依頼する →</a></p>')


def contact_cta(rel, location):
    """データページ末尾の問い合わせ案内（自サイト内リンクのためPR表記なし）。
    location: standings|schedule|match|team。クリックはGA4 contact_clickで計測。"""
    return ('<p class="contact-cta">掲載内容の誤りや、試合・チームに関する情報提供は編集部までお知らせください。'
            f'<a href="{rel}contact/index.html" data-cta="contact_click" data-cta-location="{location}" '
            + _gtag_onclick("contact_click", f"contact_{location}", location=location) + '>編集部に連絡する →</a></p>')


def sponsor_block():
    """D2改訂版: チームページの応援ブロック。全チーム共通の汎用3導線を表示する。

    個別部活への協賛ページ直リンク・団体名表示は行わない（募集中の部活はツナカレに
    遷移して初めてわかる設計。案件には締切・停止があり静的サイト側に募集状況を持つと
    管理不能になるため）。
    """
    body = '<section class="sponsor"><h2>この部活を応援する</h2>'
    body += cta_lane("この部活・競技を応援したい方へ: ツナカレで協賛募集中の部活を探す", SPONSOR_CTA_URL, "cv_sponsor_click", position="sponsor_block_sponsor")
    body += cta_lane(f"{SPORT_NAME}部のガクチカ、書き方テンプレ＆例文集（無料PDF）を受け取る", GAKUCHIKA_URL,
                      "cv_gakuchika_click", position="sponsor_block_gakuchika")
    body += cta_lane("この部の学生の方へ: 部活と両立できる就活相談（無料・メールで回答）", SHUKATSU_URL,
                      "cv_shukatsu_click", outline=True, position="sponsor_block_shukatsu")
    body += cta_lane("体育会学生の採用を検討中の企業の方へ: 体育会学生採用ガイド2026（無料資料）", BIZ_GUIDE_URL,
                      "cv_guide_click", outline=True, position="sponsor_block_guide")
    body += cta_lane("この部の関係者の方へ: 協賛募集を無料で掲載", LISTING_LP_URL,
                      "cv_listing_click", outline=True, position="sponsor_block_listing")
    body += cta_lane("取材してほしい部活を募集中", MEDIA_CONTACT_URL, "cv_media_pr_click", outline=True, position="sponsor_block_media")
    body += '</section>'
    return body


CTA_BANDS = {
    "shukatsu": (f"{SPORT_NAME}部のガクチカ、テンプレ＆例文集を受け取る", "書き方テンプレ＆例文集（無料PDF）をプレゼント。",
                 GAKUCHIKA_URL, "cv_gakuchika_click"),
    "career": ("体育会出身の転職・キャリア相談", "OB・OG向けのキャリア相談。", CAREER_URL, "cv_career_click"),
    "listing": ("遠征費・運営資金に。協賛募集を無料掲載", "部活の運営者の方へ。", LISTING_LP_URL, "cv_listing_click"),
    "sponsor": ("この部活・競技を応援したい方へ", "協賛・応援はこちらから。", SPONSOR_CTA_URL, "cv_sponsor_click"),
}

# 木場さん決定2026-09-09 B: sponsor記事の副帯は学生向け就活相談ではなく取材募集にする。
_MEDIA_PR_BAND = ("取材してほしい部活を募集中", "あなたの部活・チームを取材してほしい方はこちらから。",
                   MEDIA_CONTACT_URL, "cv_media_pr_click")


# 部員（選手・マネージャー・スタッフ）が読む記事の分類。cta: sponsor の記事でも、
# 応援者向けの帯ではなく学生向けのガクチカ資料の帯を出す（frontmatter は変えず分類で決める）。
PLAYER_CATEGORIES = frozenset({"部員向けガイド", "練習・トレーニング", "練習・コンディション", "練習・分析", "練習・道具", "怪我と予防", "栄養・食事"})
_GAKUCHIKA_PLAYER_BAND = (f"{SPORT_NAME}部のガクチカ、テンプレ＆例文集を受け取る",
                          "部員の方へ。書き方テンプレ＆例文集（無料PDF）。入力は1分、送信後その場でダウンロードできます。",
                          GAKUCHIKA_URL, "cv_gakuchika_click")


_CTA_BAND_POSITIONS = {"shukatsu": "cta_band_gakuchika", "career": "cta_band_career",
                       "listing": "cta_band_listing", "sponsor": "cta_band_sponsor"}


def _cta_band_section(info, position, *, outline=False, sub_cls=False):
    heading, sub, url, event = info
    cls = "cta cta-outline" if outline else "cta"
    sec = "cta-band cta-band-sub" if sub_cls else "cta-band"
    return (f'<section class="{sec}" data-cta="{escape(event)}" data-position="{position}">'
            '<span class="pr-tag">PR</span>'
            f'<p class="cta-band-text"><strong>{escape(heading)}</strong><br>{escape(sub)}</p>'
            f'<a class="{cls}" href="{escape(url)}" target="_blank" rel="noopener sponsored" '
            + _gtag_onclick(event, position) + '>詳しく見る →</a></section>')


def cta_band(cta_value, category=None):
    """記事frontmatterの cta: フィールドに応じた記事末尾CTA帯（none/未指定は非表示）。

    木場さん決定2026-09-09 B: 部活記事（自動生成・cta: sponsor）はプラットフォーム（協賛）
    または取材の導線のみにする（学生向け就活相談の副帯は削除し、取材募集の副帯に置き換え）。
    分類が PLAYER_CATEGORIES（部員が読む記事）の cta: sponsor は、協賛の帯の代わりにガクチカ資料の帯を出す。
    cta: shukatsu の記事は主帯が競技別ガクチカ資料DLになる（CTA_BANDS参照）。
    計測の position は「cta_band_<種類>」で帯ごとに分ける。
    """
    value = (cta_value or "").strip()
    info = CTA_BANDS.get(value)
    if not info:
        return ""
    if value == "sponsor" and category in PLAYER_CATEGORIES:
        band = _cta_band_section(_GAKUCHIKA_PLAYER_BAND, "cta_band_gakuchika_player")
    else:
        band = _cta_band_section(info, _CTA_BAND_POSITIONS[value])
    if value == "sponsor":
        band += _cta_band_section(_MEDIA_PR_BAND, "cta_band_media", outline=True, sub_cls=True)
    return band


SHUKATSU_BAND_SUB = "体育会の学生のための就活相談です。45分のオンラインで、無料で相談できます。"
SHUKATSU_BAND_LABEL = "無料で就活相談を始める"


def shukatsu_cta_band(position="shukatsu_cta_band"):
    """記事末尾・チームページ末尾に1つ表示する、就活相談の登録ページ（shukatsu.tunakare.jp）への導線CTA帯。
    記事ページでは記事frontmatterのcta:に応じた既存CTAとは独立・常時表示で、その直後に置く。
    左の縦線装飾（border-left）は使わず、紺地の帯で視覚的に区別する。
    2026-11-15決定: 記事末尾とチームページ末尾の帯は就活相談の登録
    """
    heading = "部活を続けながら、就活も進めたい方へ"
    sub = SHUKATSU_BAND_SUB
    return (f'<section class="shukatsu-cta-band" data-cta="cv_shukatsu_click" data-position="{position}">'
            '<span class="pr-tag pr-tag-light">PR</span>'
            f'<p class="shukatsu-cta-band-text"><strong>{escape(heading)}</strong><br>{escape(sub)}</p>'
            f'<a class="cta" href="{escape(SHUKATSU_BAND_URL)}" rel="noopener" '
            + _gtag_onclick("cv_shukatsu_click", position) + f'>{SHUKATSU_BAND_LABEL} →</a></section>')


SHUKATSU_BANNER_URL_TMPL = "https://shukatsu.tunakare.jp/register?utm_source=baseballmania&utm_medium=banner&utm_campaign=shukatsu_banner_{kind}"
SHUKATSU_BANNER_ALT = {
    "player": "PR ツナカレ就活　野球部の学生へ　部活も、就活も、あきらめない。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "career": "PR ツナカレ就活　就活が気になりはじめた大学生へ　ガクチカも自己PRも、無料で相談。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "manage": "PR ツナカレ就活　主務・幹部・マネージャーの学生へ　運営した経験を、ガクチカに。　45分・オンライン・日時を選んで予約　無料で就活相談する",
    "general": "PR ツナカレ就活　野球が好きな大学生へ　部活に入っていなくても大丈夫。　45分・オンライン・日時を選んで予約　無料で就活相談する",
}

BANNER_CAREER_WORDS = ("就活", "キャリア", "引退")
BANNER_MANAGE_WORDS = ("運営", "資金調達", "マネージャー", "マネジメント", "スタッフ", "新歓")
BANNER_PLAYER_WORDS = ("技術", "怪我", "ポジション", "トレーニング", "栄養", "道具", "用具", "練習", "戦術",
                       "コンディショ", "生活", "メンタル", "基礎スキル", "分析", "部員向け", "体調", "安全",
                       "入部準備", "学生生活", "部活ライフ", "遠征", "合宿")


def banner_kind(category):
    """記事のカテゴリから、記事の終わりに出す就活相談バナーの種類を決める（設計書7章）。
    上から順に見て、どれにも当たらなければ general（結果・記録・観戦・ルール・進路など）。"""
    c = category or ""
    if any(w in c for w in BANNER_CAREER_WORDS):
        return "career"
    if any(w in c for w in BANNER_MANAGE_WORDS):
        return "manage"
    if any(w in c for w in BANNER_PLAYER_WORDS):
        return "player"
    return "general"


def shukatsu_banner(rel, kind):
    """記事末尾の就活相談の画像バナー（PR）。rel はそのページから見たサイトの根元への相対パス。kind は banner_kind() の値。
    チームページの帯は shukatsu_cta_band("shukatsu_cta_band_team") のまま。"""
    pos = f"shukatsu_banner_{kind}"
    return (f'<aside class="shukatsu-banner" data-cta="cv_shukatsu_click" data-position="{pos}" aria-label="PR 就活相談のご案内">'
            f'<a href="{escape(SHUKATSU_BANNER_URL_TMPL.format(kind=kind))}" rel="noopener" '
            + _gtag_onclick("cv_shukatsu_click", pos) + '>'
            f'<picture><source media="(max-width: 600px)" srcset="{rel}assets/shukatsu-banner-{kind}-sp.webp" width="1080" height="720">'
            f'<img src="{rel}assets/shukatsu-banner-{kind}-pc.webp" width="1440" height="360" alt="{escape(SHUKATSU_BANNER_ALT[kind])}" loading="lazy" decoding="async">'
            '</picture></a></aside>')


def standings_nav_blocks(lg, L, today):
    """順位表ページの回遊ブロック（星取表・直近の結果と次の試合・ほかのリーグ・目的別の入口）。共通部品 standings_nav に
    このサイトのデータを正規化して渡す。順位表に載らない学校の試合（入替戦など）は渡さない。L はこのページから見たリーグ直下。

    連盟データには、日付が過ぎたのに結果が入らないまま残る「scheduled」の試合がある（雨天順延・不要試合など）。
    サイトの日程ページは「結果反映待ち」として分けているので、ここでも同じ扱いにする:
    同じカードに実施済みの試合があれば星取表・直近の結果から外し（順延先の試合が別に載っているため）、
    実施済みが1つも無いカードだけ「結果反映待ち」の文字つきで残す。"""
    blocks = []
    for name, entries in lg["standings"].items():
        if not entries:
            continue
        slugs = {e["slug"] for e in entries}
        teams = [{"slug": e["slug"], "name": e["team"], "url": f'{L}clubs/{e["slug"]}/index.html'} for e in entries]
        in_table = [m for m in lg["matches"] if m["home_slug"] in slugs and m["away_slug"] in slugs]
        played_pairs = {frozenset((m["home_slug"], m["away_slug"])) for m in in_table if m["status"] == "played"}
        ms = []
        for m in in_table:
            overdue = m["status"] == "scheduled" and bool(m["date"]) and m["date"] < today
            if overdue and frozenset((m["home_slug"], m["away_slug"])) in played_pairs:
                continue
            if overdue:
                status, label = "void", f'{standings_nav.md(m["date"])} 結果反映待ち'
            else:
                status, label = ("played" if m["status"] == "played" else "scheduled"), None
            ms.append({"date": m["date"] or None, "home": m["home_slug"], "away": m["away_slug"],
                       "home_score": m.get("home_score"), "away_score": m.get("away_score"), "status": status,
                       "url": f'{L}matches/{m["id"]}/index.html', "label": label})
        blocks.append({"name": name, "teams": teams, "matches": ms})
    # ほかのリーグ: 同じ連盟・同じ部の別シーズン → 同じ連盟の別の部 → サイトのリーグ一覧の順（部品は family が同じものを先頭に寄せる）
    mine = lg["meta"]
    def tier(o):
        om = o["meta"]
        return 0 if (om["competition"], om["division"]) == (mine["competition"], mine["division"]) else \
               1 if om["competition"] == mine["competition"] else 2
    ordered = sorted(_standings_leagues, key=tier)   # sorted は安定なので、各区分の中はリーグ一覧の順
    leagues = [{"label": o["label"], "url": f'{L}../{o["code"]}/standings/index.html',
                "family": o["meta"]["competition"], "self": o["code"] == lg["code"]} for o in ordered]
    shukatsu = (f'<p>{escape(SHUKATSU_BAND_SUB)}</p>'
                + cta_lane(SHUKATSU_BAND_LABEL, SHUKATSU_ENTRY_URL, "cv_shukatsu_click", position="standings_entry_shukatsu"))
    sponsor = cta_lane("ツナカレで協賛募集中の部活を探す", SPONSOR_ENTRY_URL, "cv_sponsor_click",
                       position="standings_entry_sponsor")
    return standings_nav.standings_blocks(blocks, today=today, schedule_url=f"{L}schedule/index.html",
                                          leagues=leagues, entry_shukatsu=shukatsu, entry_sponsor=sponsor)


def standings_link_missing(body, L):
    """本文（main の中）に、そのリーグの順位表ページ（L は本文のページから見たリーグ直下）へのリンクが1本も無いか。"""
    return not re.search(rf'href="{re.escape(L)}standings/(?:index\.html)?"', body)


def add_standings_back_link(body, kind, L, code, path):
    """試合ページ・チームページの本文から、そのリーグの順位表ページへ戻る道（F）。リンクが既にあれば足さない。
    比較中のページには足さない。kind は "match" または "team"。"""
    if standings_nav.in_holdout(path, related.holdout()) or not standings_link_missing(body, L):
        return body
    pos = "match_to_standings" if kind == "match" else "team_to_standings"
    link = f'<p><a href="{L}standings/index.html" data-position="{pos}">順位表を見る →</a></p>'
    marker = "所属。</p>" if kind == "team" else "</p>"
    i = body.find(marker)
    if i < 0:
        return link + body
    i += len(marker)
    return body[:i] + link + body[i:]


def gakuchika_data_band(kind):
    """データページ（トップ・リーグトップ・順位表・日程・試合）の学生向け帯。1ページに1つ、主データの直後に置く。
    kind: home / league / standings / schedule / match。クリックは cv_gakuchika_click（position=data_<kind>）。"""
    heading = f"{SPORT_NAME}部の学生の方へ"
    sub = "入力は1分。送信後、その場でダウンロードできます。"
    label = f"{SPORT_NAME}部のガクチカ、書き方テンプレ＆例文集（無料PDF）を受け取る"
    return (f'<section class="shukatsu-cta-band data-cta-band" data-cta="cv_gakuchika_click" data-position="data_{kind}">'
            '<span class="pr-tag pr-tag-light">PR</span>'
            f'<p class="shukatsu-cta-band-text"><strong>{escape(heading)}</strong><br>{escape(sub)}</p>'
            f'<a class="cta" href="{escape(GAKUCHIKA_DATA_URL)}" target="_blank" rel="noopener sponsored" '
            + _gtag_onclick("cv_gakuchika_click", f"data_{kind}") + f'>{escape(label)} →</a></section>')


# ---- 関連記事（pipeline/related.py）のサイト固有設定
# 結果まとめ（日付つき速報記事）: review-<リーグ code>-YYYYMMDD
RELATED_NEWS_RE = r"^review-(?P<key>.+)-(?P<ymd>\d{8})$"
# データページ種別ごとの定番ガイド。(slug, "MM-DD", "MM-DD") は期間内だけ先頭に出す季節もの。
# 存在しないslug・比較中ページ（pipeline/holdout.json）・別連盟のガイドは自動で無視される。
RELATED_PINS = {
    "league": ["daigaku-yakyu-league-shikumi-guide", "daigaku-yakyu-zenkoku-renmei-ichiran-guide",
               "daigaku-yakyu-kyogo-guide"],
    "standings": ["tohto-daigaku-yakyu-junni-mikata-guide", "rikudai-yakyu-junni-mikata-guide",
                  "daigaku-yakyu-senjutsu-yogo-guide", "daigaku-yakyu-irekaesen-guide"],
    "schedule": ["rikudai-yakyu-nittei-guide", "tohto-daigaku-yakyu-nittei-guide",
                 "jingu-kyujo-daigaku-yakyu-kansen-guide", "daigaku-yakyu-chukei-haishin-guide"],
    "match": ["daigaku-yakyu-senjutsu-yogo-guide", "daigaku-yakyu-tiebreak-rule-guide",
              "jingu-kyujo-daigaku-yakyu-kansen-guide"],
    "team": ["daigaku-yakyubu-shukatsu-es-kakikata-guide", "daigaku-yakyu-supotsu-suisen-guide",
             "daigaku-yakyubu-manager-nyubu-guide", "daigaku-yakyubu-tokutaisei-seido-guide"],
}
# どの連盟のページにも出してよい記事（連盟名が題名にあっても、全国の連盟を扱うもの）。枠が余るときだけ足す。
RELATED_ALL_LEAGUES = {"league": ["daigaku-yakyu-zenkoku-renmei-ichiran-guide"]}
related.configure(news_re=RELATED_NEWS_RE, holdout_file=ROOT / "pipeline" / "holdout.json", pins=RELATED_PINS)

# 連盟ごとの語（題名・説明にあれば、その連盟の記事とみなす）。別の連盟のページには出さない。
COMPETITION_KEYS = {
    "東京六大学野球連盟": "六大学", "東都大学野球連盟": "東都", "東京新大学野球連盟": "新大学",
    "中国地区大学野球連盟": "中国地区", "阪神大学野球連盟": "阪神",
}
# 神宮球場で開催する連盟（球場の観戦ガイドを出してよい連盟）
JINGU_COMPETITIONS = ("東京六大学野球連盟", "東都大学野球連盟")


def related_scope(lg):
    """リーグのページに出す関連記事の絞り込み条件（別の連盟・別の部の記事を出さない）と加点語。"""
    comp = lg["meta"]["competition"]
    own = COMPETITION_KEYS.get(comp)
    scope = [(own, [k for c, k in COMPETITION_KEYS.items() if c != comp])] if own else []
    division = re.match(r"\d部", lg["meta"].get("division", ""))
    return scope, ([division.group(0)] if division else [])


def related_exclude(lg, articles):
    """リーグのページに出さない記事。他の連盟の紹介記事（「○○連盟とは」）と、神宮球場の記事（神宮で開催しない連盟のページ）。"""
    comp = lg["meta"]["competition"]
    own = COMPETITION_KEYS.get(comp, "")
    out = set()
    for a in articles:
        subject = re.match(r"^(.+?)連盟とは", a["title"])
        if subject and own not in subject.group(1):
            out.add(a["slug"])
        elif "神宮" in a["title"] and comp not in JINGU_COMPETITIONS:
            out.add(a["slug"])
    return out


def related_block(kind, label, articles, R, lg, page_html):
    """データページ末尾の「関連する読みもの」。ページにすでにある記事リンクは重複させない。"""
    scope, terms = related_scope(lg)
    if kind in ("team", "match"):
        terms = []
    picks = related.for_data_page(kind, label, articles, 4, news_key=lg["code"], scope=scope, terms=terms,
                                  exclude=related.linked_slugs(page_html) | related_exclude(lg, articles))
    if kind in RELATED_ALL_LEAGUES and len(picks) < 4:
        by_slug = {a["slug"]: a for a in articles}
        skip = {p["slug"] for p in picks} | related.linked_slugs(page_html) | related.holdout_slugs()
        picks += [by_slug[s] for s in RELATED_ALL_LEAGUES[kind] if s in by_slug and s not in skip][:4 - len(picks)]
    if not picks:
        return ""
    cards = "".join(article_card(a, R) for a in picks)
    return ('<section class="related-reads"><h2>関連する読みもの</h2>'
            f'<div class="digest">{cards}</div>'
            f'<p class="more"><a href="{R}articles/index.html">読みもの一覧へ →</a></p></section>')


def sticky_bar():
    """C: スマホ幅（768px未満）専用の画面下固定バー。CSSで768px以上は非表示。
    閉じるとsessionStorageに記録しそのセッション中は再表示しない（共通スクリプト側で処理）。
    """
    return ('<div class="sticky-cta" id="sticky-cta" data-cta="cv_gakuchika_click" data-position="sticky">'
            '<span class="pr-tag">PR</span>'
            f'<span class="sticky-cta-text">{escape(SPORT_NAME)}部のガクチカ テンプレ＆例文集（無料PDF）</span>'
            f'<a class="cta" href="{escape(GAKUCHIKA_URL)}" target="_blank" rel="noopener sponsored" '
            + _gtag_onclick("cv_gakuchika_click", "sticky") + '>受け取る</a>'
            '<button type="button" class="sticky-cta-close" aria-label="閉じる" '
            'onclick="window.__dismissStickyCta&&window.__dismissStickyCta()">×</button>'
            '</div>')


CTA_VIEW_SCRIPT = """<script>
(function () {
  var KEY = 'gakuchika_sticky_dismissed';
  var bar = document.getElementById('sticky-cta');
  function dismissStickyCta() {
    if (!bar) return;
    bar.style.display = 'none';
    document.body.classList.remove('has-sticky-cta');
    try { sessionStorage.setItem(KEY, '1'); } catch (e) {}
  }
  window.__dismissStickyCta = dismissStickyCta;
  if (bar) {
    var dismissed = false;
    try { dismissed = sessionStorage.getItem(KEY) === '1'; } catch (e) {}
    if (dismissed) { dismissStickyCta(); }
  }
  if ('IntersectionObserver' in window) {
    var seen = new WeakSet();
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting && !seen.has(entry.target)) {
          seen.add(entry.target);
          var el = entry.target;
          window.gtag && gtag('event', 'cta_view', { cta: el.dataset.cta, position: el.dataset.position || el.dataset.ctaLocation, page_type: document.body.dataset.pageType });
        }
      });
    }, { threshold: 0.5 });
    document.querySelectorAll('[data-cta]').forEach(function (el) { observer.observe(el); });
  }
})();
</script>"""


def h2h_section(m, matches):
    pair = [x for x in h2h_list(m["home"], m["away"], matches) if x["id"] != m["id"]]
    if not pair:
        return ""
    a = m["home"]
    wins = sum(1 for x in pair if result_mark(x, a) == "○")
    draws = sum(1 for x in pair if result_mark(x, a) == "△")
    losses = len(pair) - wins - draws
    rows = "".join(
        f'<tr><td>{date_jp(x["date"]) if x["date"] else "—"}</td>'
        f'<td>{escape(x["home"])} {x["home_score"]} - {x["away_score"]} {escape(x["away"])}</td>'
        f'<td>{badge(result_mark(x, a))}</td></tr>'
        for x in pair[:6])
    return ('<section><h2>今季のこれまでの対戦</h2>'
            f'<p>今季のここまでの対戦成績は{escape(a)}から見て'
            f'<strong>{wins}勝{draws}分{losses}敗</strong>（{len(pair)}試合）。</p>'
            '<div class="tbl"><table><thead><tr><th>日付</th><th>結果</th>'
            f'<th>{escape(a)}</th></tr></thead><tbody>{rows}</tbody></table></div></section>')


def preview_sections(m, matches, standings):
    body = ""
    rows = ""
    for t in (m["home"], m["away"]):
        e = next((x for x in standings.get("総合", []) if x["team"] == t), None)
        if e:
            rows += (f'<tr><td>{escape(t)}</td><td>{e["rank"]}位</td>'
                     f'<td>{e["wins"]}-{e["losses"]}-{e["draws"]}</td>'
                     f'<td>{e["points"]}</td><td>{escape(e["win_pct"])}</td></tr>')
    if rows:
        body += ('<section><h2>両チームの今季成績</h2>'
                 '<div class="tbl"><table><thead><tr><th>チーム</th><th>順位</th>'
                 '<th>勝-敗-分</th><th>勝点</th><th>勝率</th></tr></thead>'
                 f'<tbody>{rows}</tbody></table></div></section>')
    for t in (m["home"], m["away"]):
        rec = recent_results(t, matches)
        if not rec:
            continue
        rows = "".join(
            f'<tr><td>{date_jp(x["date"])}</td><td>{badge(result_mark(x, t))}</td>'
            f'<td>{escape(x["home"])} {x["home_score"]} - {x["away_score"]} {escape(x["away"])}</td></tr>'
            for x in rec)
        body += (f'<section><h2>{escape(t)}の直近の試合</h2>'
                 '<div class="tbl"><table><thead><tr><th>日付</th><th>勝敗</th><th>結果</th></tr></thead>'
                 f'<tbody>{rows}</tbody></table></div></section>')
    return body


# ---------------------------------------------------------------- portal

def build_portal(leagues, articles, meta):
    rel = ""
    total_teams = sum(len(lg["teams"]) for lg in leagues)
    comps_present = [c for c in COMPETITION_ORDER if any(lg["meta"]["competition"] == c for lg in leagues)]
    kicker = "・".join(c.replace("野球連盟", "") for c in comps_present)
    body = ('<div class="hero">'
            '<img class="hero-img" src="assets/hero.jpg" alt="" width="1440" height="810">'
            '<div class="hero-text">'
            f'<p class="hero-kicker">{escape(kicker)}</p>'
            '<h1>大学野球の試合結果・日程・順位を毎日更新</h1>'
            f'<p class="hero-sub">全{len(leagues)}リーグ・{total_teams}チームの結果・順位を掲載　|　最終更新 {escape(meta["fetched_at"][:10])}</p>'
            '</div>'
            '</div>')
    for comp in COMPETITION_ORDER:
        comp_leagues = [lg for lg in leagues if lg["meta"]["competition"] == comp]
        if not comp_leagues:
            continue
        body += f'<section><h2>{escape(comp)}</h2>'
        for season in SEASON_ORDER:
            cards = ""
            for lg in comp_leagues:
                if lg["meta"]["season_name"] != season:
                    continue
                played = sum(1 for m in lg["matches"] if m["status"] == "played")
                cards += (f'<div class="digest-card"><h3><a href="{lg["code"]}/index.html">'
                          f'{escape(lg["label"])}</a></h3>'
                          f'<p class="cat-line"><span class="cat">チーム {len(lg["teams"])}</span> '
                          f'<span class="cat">消化 {played}/{len(lg["matches"])}試合</span></p></div>')
            if cards:
                body += f'<h3>{SEASON_YEAR}年{escape(season)}</h3>'
                body += f'<div class="digest">{cards}</div>'
        body += '</section>'
        if comp == comps_present[0]:
            body += gakuchika_data_band("home")
    recent = []
    for lg in leagues:
        for m in lg["matches"]:
            if m["status"] == "played" and m["date"]:
                recent.append((m["date"], lg, m))
    recent.sort(key=lambda x: x[0], reverse=True)
    rows = "".join(match_row(m, "", league_label=lg["label"], league_code=lg["code"])
                   for _, lg, m in recent[:10])
    if rows:
        body += ('<section><h2>最新結果</h2>' + match_table(rows, with_league=True)
                 + '</section>')
    if articles:
        body += ('<section><h2>読みもの</h2><div class="digest">'
                 + "".join(article_card(a, rel) for a in articles[:3])
                 + f'</div><p class="more"><a class="cta" href="articles/index.html">読みもの一覧へ →</a></p></section>')
    body += (
        '<section class="support"><h2>ツナカレとつながる</h2>'
        '<div class="digest">'
        '<div class="digest-card support-card"><span class="pr-tag">PR</span>'
        '<h3>部活を応援する</h3>'
        '<p class="note">気になる大学野球部への協賛・応援はこちらから。</p>'
        f'<a class="cta" href="{SPONSOR_CTA_URL}" target="_blank" rel="noopener sponsored" '
        + _gtag_onclick("cv_sponsor_click", "support_card_sponsor") + '>応援できる部活を探す →</a></div>'
        '<div class="digest-card support-card"><span class="pr-tag">PR</span>'
        '<h3>協賛募集を無料で掲載</h3>'
        '<p class="note">部活の運営者の方へ。協賛募集ページを無料で開設できます。</p>'
        f'<a class="cta cta-outline" href="{LISTING_LP_URL}" target="_blank" rel="noopener sponsored" '
        + _gtag_onclick("cv_listing_click", "support_card_listing") + '>掲載について問い合わせる →</a></div>'
        '<div class="digest-card support-card"><span class="pr-tag">PR</span>'
        '<h3>取材してほしい部活を募集</h3>'
        '<p class="note">あなたの部活・チームを取材してほしい方はこちらから。</p>'
        f'<a class="cta cta-outline" href="{MEDIA_CONTACT_URL}" target="_blank" rel="noopener sponsored" '
        + _gtag_onclick("cv_media_pr_click", "support_card_media") + '>取材を依頼する →</a></div>'
        '</div></section>'
    )
    write_page("", page(rel, "ベースボールマニア | 大学野球の試合結果・順位・データ", body, meta,
                        path="", page_type="home",
                        desc=f"{kicker}の試合結果・日程・順位表を毎日更新する大学野球情報メディア。"))


# ---------------------------------------------------------------- league pages

# インデックス未登録レーンの内部リンク補強（2026-10-05）。
# (リーグコード, ページ種別) -> (記事slug, アンカー文言, 導入文)。1ページ1リンク。
LANE_LINKS = {
    ("rikudai-2026-haru", "index"): ("review-rikudai-2026-haru-20260425", "東京六大学野球 2026年春季リーグ戦 4月25日週の結果まとめ", "春季の節ごとの流れは"),
    ("rikudai-2026-haru", "standings"): ("review-rikudai-2026-haru-20260502", "東京六大学野球 2026年春季リーグ戦 5月2日週の結果まとめ", "順位がどう動いたかは"),
    ("rikudai-2026-haru", "schedule"): ("review-rikudai-2026-haru-20260523", "東京六大学野球 2026年春季リーグ戦 5月23日週の結果まとめ", "終盤の節の結果は"),  # 2026-10-10 追加
    ("tohto4-2026-haru", "index"): ("review-tohto4-2026-haru-20260425", "東都大学野球4部 2026年春季リーグ戦 4月25日週の結果まとめ", "節ごとの結果は"),
    ("tohto4-2026-haru", "standings"): ("review-tohto4-2026-haru-20260502", "東都大学野球4部 2026年春季リーグ戦 5月2日週の結果まとめ", "順位の推移は"),
    ("tohto4-2026-haru", "schedule"): ("review-tohto4-2026-haru-20260418", "東都大学野球4部 2026年春季リーグ戦 4月18日週の結果まとめ", "開幕直後の節の結果は"),
    ("tohto3-2026-haru", "index"): ("review-tohto3-2026-haru-20260503", "東都大学野球3部 2026年春季リーグ戦 5月3日週の結果まとめ", "節ごとの結果は"),
    ("tohto3-2026-haru", "schedule"): ("review-tohto3-2026-haru-20260425", "東都大学野球3部 2026年春季リーグ戦 4月25日週の結果まとめ", "節ごとの結果は"),
    ("tohto3-2026-haru", "standings"): ("review-tohto3-2026-haru-20260418", "東都大学野球3部 2026年春季リーグ戦 4月18日週の結果まとめ", "序盤の順位の動きは"),
    ("tohto2-2026-haru", "index"): ("review-tohto2-2026-haru-20260428", "東都大学野球2部 2026年春季リーグ戦 4月28日週の結果まとめ", "節ごとの結果は"),
    ("tohto2-2026-haru", "standings"): ("review-tohto2-2026-haru-20260428", "東都大学野球2部 2026年春季リーグ戦 4月28日週の結果まとめ", "順位の動きは"),
    # 2026-10-27 追加（インデックス未登録レーン）
    ("rikudai-2026-aki", "index"): ("review-rikudai-2026-aki-20260912", "東京六大学野球 2026年秋季リーグ戦 9月12日週の結果まとめ", "開幕週の結果は"),
    ("rikudai-2026-aki", "standings"): ("daigaku-yakyu-senjutsu-yogo-guide", "野球の戦術用語一覧｜大学野球の勝ち点制・タイブレークも解説", "勝ち点制など順位表の用語は"),
    ("tohto3-2026-aki", "index"): ("review-tohto3-2026-aki-20260913", "東都大学野球3部 2026年秋季リーグ戦 9月13日週の結果まとめ", "開幕週の結果は"),
    ("tohto2-2026-aki", "index"): ("review-tohto4-2026-aki-20260912", "東都大学野球4部 2026年秋季リーグ戦 9月12日週の結果まとめ", "最下位の4部の開幕週の動きは"),
    # 2026-11-04 追加（インデックス未登録レーン）
    ("rikudai-2026-aki", "schedule"): ("review-rikudai-2026-aki-20260919", "東京六大学野球 2026年秋季リーグ戦 9月19日週の結果まとめ", "開幕2週目の結果は"),
    ("tohto1-2026-aki", "index"): ("review-tohto4-2026-aki-20260919", "東都大学野球4部 2026年秋季リーグ戦 9月19日週の結果まとめ", "東都の最下位リーグである4部の秋季の動きは"),
    ("tohto1-2026-haru", "index"): ("daigaku-yakyu-irekaesen-guide", "大学野球の入れ替え戦とは｜東都1部〜4部の仕組みと直近3シーズンの結果", "シーズン終了後の1部・2部の入れ替え戦の仕組みと結果は"),
    ("tohto1-2026-haru", "teams"): ("daigaku-yakyubu-manager-nyubu-guide", "大学野球部のマネージャーになるには？東京六大学・東都大学野球部の入部方法と募集の探し方", "選手以外でチームを支えるマネージャーとして入部する方法は"),
    ("tohto1-2026-aki", "teams"): ("daigaku-yakyubu-tokutaisei-seido-guide", "大学野球部の特待生制度とは？スポーツ推薦との違いと学費免除の実態を高校球児向けに解説", "各チームへ進学する際の特待生制度の扱いは"),
}
# 2026-11-05 追加（インデックス未登録レーン・同一ページに複数リンクを許容）
def _add_lane(code, kind, link):
    cur = LANE_LINKS.get((code, kind))
    LANE_LINKS[(code, kind)] = ([cur] if isinstance(cur, tuple) else list(cur or [])) + [link]

_add_lane("rikudai-2026-aki", "index", ("review-rikudai-2026-aki-20260922", "東京六大学野球 2026年秋季リーグ戦 9月22日週の結果まとめ", "開幕3週目あたりの勝ち点の動きは"))
_add_lane("rikudai-2026-aki", "schedule", ("review-rikudai-2026-aki-20260922", "東京六大学野球 2026年秋季リーグ戦 9月22日週の結果まとめ", "9月下旬の節のスコアは"))
_add_lane("tohto1-2026-aki", "index", ("review-tohto1-2026-aki-20260908", "東都大学野球1部 2026年秋季リーグ戦 9月8日週の結果まとめ", "1部の開幕週の結果は"))
_add_lane("tohto1-2026-haru", "index", ("review-tohto1-2026-aki-20260908", "東都大学野球1部 2026年秋季リーグ戦 9月8日週の結果まとめ", "春季に続く秋季の1部の開幕週は"))
_add_lane("tohto2-2026-aki", "index", ("review-tohto2-2026-aki-20260922", "東都大学野球2部 2026年秋季リーグ戦 9月22日週の結果まとめ", "2部の9月下旬の節の結果は"))
_add_lane("tohto2-2026-haru", "index", ("review-tohto2-2026-aki-20260922", "東都大学野球2部 2026年秋季リーグ戦 9月22日週の結果まとめ", "春季に続く秋季の2部の動きは"))
_add_lane("tohto3-2026-aki", "index", ("review-tohto4-2026-aki-20260922", "東都大学野球4部 2026年秋季リーグ戦 9月22日週の結果まとめ", "3部の下に位置する4部の9月下旬の節は"))
_add_lane("tohto3-2026-haru", "index", ("review-tohto4-2026-aki-20260922", "東都大学野球4部 2026年秋季リーグ戦 9月22日週の結果まとめ", "最下位の4部の秋季の動きは"))
# 2026-11-24 追加（インデックス未登録レーン）
_add_lane("tohto4-2026-aki", "index", ("review-tohto4-2026-aki-20261003", "東都大学野球4部 2026年秋季リーグ戦 10月3日週の結果まとめ", "秋季中盤の10月第1週の結果は"))
_add_lane("tohto4-2026-aki", "index", ("review-tohto4-2026-aki-20261010", "東都大学野球4部 2026年秋季リーグ戦 10月10日週の結果まとめ", "続く10月10日週の動きは"))
_add_lane("tohto3-2026-aki", "index", ("review-tohto3-2026-aki-20261003", "東都大学野球3部 2026年秋季リーグ戦 10月3日週の結果まとめ", "10月第1週の3部の結果は"))
_add_lane("tohto3-2026-haru", "index", ("review-tohto3-2026-aki-20260926", "東都大学野球3部 2026年秋季リーグ戦 9月26日週の結果まとめ", "春季に続く秋季の3部の動きは"))
_add_lane("rikudai-2026-aki", "index", ("review-rikudai-2026-aki-20261003", "東京六大学野球 2026年秋季リーグ戦 10月3日週の結果まとめ", "10月に入ってからの勝ち点の動きは"))
_add_lane("rikudai-2026-aki", "schedule", ("review-rikudai-2026-aki-20261010", "東京六大学野球 2026年秋季リーグ戦 10月10日週の結果まとめ", "10月中旬の節のスコアは"))
_add_lane("rikudai-2026-haru", "index", ("review-rikudai-2026-aki-20261010", "東京六大学野球 2026年秋季リーグ戦 10月10日週の結果まとめ", "春季に続く秋季の終盤戦の動きは"))
_add_lane("tohto4-2026-haru", "index", ("review-tohto4-2026-aki-20261010", "東都大学野球4部 2026年秋季リーグ戦 10月10日週の結果まとめ", "春季に続く秋季の4部の動きは"))
_add_lane("tohto1-2026-haru", "teams", ("puro-yakyu-daigaku-shusshin-guide", "プロ野球選手の大学出身は多い？2025年ドラフトの指名内訳と大学からプロへの3ルート", "各チームの選手がプロへ進むルートの実態は"))
_add_lane("tohto1-2026-aki", "teams", ("daigaku-yakyu-zenkoku-renmei-ichiran-guide", "東京六大学・東都以外にも大学野球リーグはある？全国の大学野球連盟一覧と選び方", "東都以外の全国の大学野球連盟は"))
_add_lane("tohto2-2026-aki", "index", ("daigaku-yakyu-zenkoku-renmei-ichiran-guide", "東京六大学・東都以外にも大学野球リーグはある？全国の大学野球連盟一覧と選び方", "東都以外の大学野球リーグについては"))



def lane_link(code, kind, R):
    v = LANE_LINKS.get((code, kind))
    if not v:
        return ""
    if isinstance(v, tuple):
        v = [v]
    out = ""
    for slug, anchor, lead in v:
        out += (f'<p class="more"><!-- index-lane-link -->{escape(lead)}'
                f'<a href="{R}articles/{slug}/index.html">{escape(anchor)}</a>で確認できます。</p>')
    return out


def build_league(lg, articles):
    code = lg["code"]
    meta, matches, standings = lg["meta"], lg["matches"], lg["standings"]
    league_name = meta["league"]
    today = related.today_jst().isoformat()

    # 順位表に得点・失点・得失点差を追加（連盟公式の順位・勝ち点・勝率はそのまま、
    # 集計列のみmatches.jsonから自前で付加する）
    run_totals = compute_run_totals(matches)
    for entries in standings.values():
        for e in entries:
            rt = run_totals.get(e["team"], {"runs_for": 0, "runs_against": 0})
            e["runs_for"] = rt["runs_for"]
            e["runs_against"] = rt["runs_against"]
            e["run_diff"] = rt["runs_for"] - rt["runs_against"]

    # ---- league top
    R, L = "../", ""
    sub = league_subnav(lg, L)
    played = [m for m in matches if m["status"] == "played"]
    scheduled = [m for m in matches if m["status"] == "scheduled"]
    upcoming = [m for m in scheduled if m["date"] and m["date"] >= today][:8]
    awaiting = [m for m in scheduled if m["date"] and m["date"] < today]
    recent = newest_first([m for m in played if m["date"]])[:8]

    body = f'<h1>{escape(league_name)}</h1>'
    body += f'<p class="lead">試合結果・日程・順位表を毎日更新。チーム{len(lg["teams"])}・全{len(matches)}試合。</p>'
    if recent:
        body += ('<section><h2>最新の試合結果</h2>'
                 + match_table("".join(match_row(m, L) for m in recent))
                 + f'<p class="more"><a class="cta" href="{L}schedule/index.html">全試合の日程・結果 →</a></p></section>')
    if upcoming:
        body += ('<section><h2>今後の試合</h2>'
                 + match_table("".join(match_row(m, L) for m in upcoming)) + '</section>')
    if awaiting:
        body += ('<section><h2>結果反映待ちの試合</h2>'
                 '<p class="note">連盟の公表データにまだスコアが入っていない日程（延期・中止の可能性あり）。</p>'
                 + match_table("".join(match_row(m, L) for m in awaiting)) + '</section>')
    for block, entries in standings.items():
        if entries:
            body += '<section><h2>順位表</h2>' + standings_table(entries, L) + '</section>'
    body += lane_link(code, "index", R)
    body += gakuchika_data_band("league")
    body += related_block("league", league_name, articles, R, lg, body)
    write_page(code, page(R, f'{league_name} 試合結果・日程・順位表 | ベースボールマニア', body, meta,
                          path=f"{code}/",
                          desc=f'{league_name}の試合結果・日程・順位表・チーム戦績を毎日更新。',
                          subnav=sub, page_type="league"))

    # ---- schedule / standings / teams
    R, L = "../../", "../"
    sub = league_subnav(lg, L)
    body = f'<h1>試合日程・結果</h1><p class="lead">{escape(league_name)}</p>'
    upcoming_all = [m for m in scheduled if m["date"] and m["date"] >= today]
    if upcoming_all:
        body += ('<section><h2>今後の試合</h2>'
                 + match_table("".join(match_row(m, L) for m in upcoming_all)) + "</section>")
    if played:
        body += ('<section><h2>試合結果</h2>'
                 + match_table("".join(match_row(m, L) for m in newest_first(played))) + "</section>")
    if awaiting:
        body += ('<section><h2>結果反映待ちの試合</h2>'
                 + match_table("".join(match_row(m, L) for m in awaiting)) + "</section>")
    body += lane_link(code, "schedule", R)
    body += gakuchika_data_band("schedule")
    body += related_block("schedule", league_name, articles, R, lg, body)
    body += contact_cta(R, "schedule")
    write_page(f"{code}/schedule",
               page(R, f'試合日程・結果 | {league_name} | ベースボールマニア', body, meta,
                    path=f"{code}/schedule/", desc=f'{league_name}の全試合日程と結果の一覧。',
                    subnav=sub, page_type="schedule"))

    body = f'<h1>順位表</h1><p class="lead">{escape(league_name)}</p>'
    # 新ブロック（回遊用）は、比較中のページ（holdout）では出さない。期限（holdout.json の until）後は自動で出る
    nav = None if standings_nav.in_holdout(f"/{code}/standings/", related.holdout()) else standings_nav_blocks(lg, L, today)
    for block, entries in standings.items():
        if entries:
            body += standings_table(entries, L)
    body += '<p class="note">※順位・勝ち点・勝率は連盟公式サイトの発表をそのまま掲載しています（大学野球は同一カード2先勝で勝ち点1がつく勝ち点制のため）。得点・失点・得失点差は試合結果から当サイトが独自に集計した参考値です。</p>'
    if nav is not None:
        body += nav["hoshitori"] + nav["recent"] + nav["switch"] + nav["entry"]
    body += lane_link(code, "standings", R)
    body += gakuchika_data_band("standings")
    body += related_block("standings", league_name, articles, R, lg, body)
    body += contact_cta(R, "standings")
    write_page(f"{code}/standings",
               page(R, f'順位表 | {league_name} | ベースボールマニア', body, meta,
                    path=f"{code}/standings/", desc=f'{league_name}の順位表。勝点・勝率を毎日更新。',
                    subnav=sub, page_type="standings"))

    body = f'<h1>チーム一覧</h1><p class="lead">{escape(league_name)}</p>'
    links = "".join(
        f'<li><a href="{L}clubs/{t["slug"]}/index.html">{escape(full_name_for(t["team"]))}</a></li>'
        for t in sorted(lg["teams"].values(), key=lambda x: x["team"]))
    body += f'<ul class="team-list">{links}</ul>'
    body += lane_link(code, "teams", R)
    write_page(f"{code}/teams",
               page(R, f'チーム一覧 | {league_name} | ベースボールマニア', body, meta,
                    path=f"{code}/teams/", desc=f'{league_name}参加全チームの一覧。',
                    subnav=sub, page_type="teams"))

    if lg.get("players"):
        batting = lg["players"].get("batting") or []
        pitching = lg["players"].get("pitching") or []
        body = f'<h1>個人成績</h1><p class="lead">{escape(league_name)}</p>'
        if batting:
            body += ('<section><h2>打撃成績ランキング</h2>' + batting_table(batting, L)
                     + '</section>')
        if pitching:
            body += ('<section><h2>投手成績ランキング</h2>' + pitching_table(pitching, L)
                     + '</section>')
        body += ('<p class="note">※規定打席・規定投球回に到達した選手を対象にした'
                 '連盟公式サイトのランキング（上位10位まで）をそのまま掲載しています。</p>')
        write_page(f"{code}/players",
                   page(R, f'個人成績 | {league_name} | ベースボールマニア', body, meta,
                        path=f"{code}/players/",
                        desc=f'{league_name}の打撃成績・投手成績ランキング（規定到達選手）。',
                        subnav=sub))

    # ---- club pages
    R, L = "../../../", "../../"
    sub = league_subnav(lg, L)
    for team, info in lg["teams"].items():
        slug = info["slug"]
        name = club_label(team)
        my_matches = [m for m in matches if team in (m["home"], m["away"])]
        my_played = [m for m in my_matches if m["status"] == "played"]
        my_upcoming = [m for m in my_matches if m["status"] == "scheduled"]
        entry = next((e for e in standings.get("総合", []) if e["team"] == team), None)

        body = (f'<p class="breadcrumb"><a href="{R}index.html">トップ</a> › '
                f'<a href="{L}index.html">{escape(lg["label"])}</a> › {escape(name)}</p>')
        body += f'<h1>{escape(name)}</h1>'
        body += f'<p class="lead">{escape(league_name)} 所属。</p>'
        if entry:
            body += ('<section><h2>現在の戦績</h2><div class="stat-row">'
                     f'<div class="stat"><span class="num">{entry["rank"]}</span>位</div>'
                     f'<div class="stat"><span class="num">{entry["wins"]}-{entry["losses"]}-{entry["draws"]}</span>勝-敗-分</div>'
                     f'<div class="stat"><span class="num">{entry["points"]}</span>勝ち点</div>'
                     f'<div class="stat"><span class="num">{escape(entry["win_pct"])}</span>勝率</div>'
                     '</div></section>')
        if my_played:
            body += ('<section><h2>試合結果</h2>'
                     + match_table("".join(match_row(m, L) for m in newest_first(my_played)))
                     + "</section>")
        if my_upcoming:
            body += ('<section><h2>今後の日程</h2>'
                     + match_table("".join(match_row(m, L) for m in my_upcoming))
                     + "</section>")
        body = add_standings_back_link(body, "team", L, code, f"{code}/clubs/{slug}/")
        body += related_block("team", team, articles, R, lg, body)
        body += contact_cta(R, "team")
        body += contact_feature_cta(R)
        body += sponsor_block()
        body += shukatsu_cta_band("shukatsu_cta_band_team")
        write_page(f"{code}/clubs/{slug}",
                   page(R, f'{name} 試合結果・日程・戦績 | ベースボールマニア', body, meta,
                        path=f"{code}/clubs/{slug}/",
                        desc=f'{name}の試合結果・今後の日程・戦績。{league_name}所属。',
                        subnav=sub, sticky=sticky_bar(), page_type="team"))

    # ---- match pages
    for m in matches:
        report = match_report(m, standings, league_name)
        body = (f'<p class="breadcrumb"><a href="{R}index.html">トップ</a> › '
                f'<a href="{L}index.html">{escape(lg["label"])}</a> › '
                f'<a href="{L}schedule/index.html">日程・結果</a></p>')
        body += f'<h1>{escape(match_headline(m))}</h1>'
        body += f'<p class="report">{escape(report)}</p>'
        if m["status"] == "scheduled":
            body += preview_sections(m, matches, standings)
        body += h2h_section(m, matches)
        d = date_jp(m["date"], with_year=True) if m["date"] else "未定"
        body += ('<div class="tbl"><table class="detail"><tbody>'
                 f'<tr><th>日付</th><td>{d}</td></tr>'
                 f'<tr><th>時間</th><td>{escape(m["time"])}</td></tr>'
                 f'<tr><th>球場</th><td>{escape(m["venue"])}</td></tr>'
                 f'<tr><th>スコア</th><td>{score_str(m)}</td></tr>'
                 '</tbody></table></div>')
        body += ('<p class="links">'
                 f'<a href="{L}clubs/{m["home_slug"]}/index.html">{escape(m["home"])}のページ</a> / '
                 f'<a href="{L}clubs/{m["away_slug"]}/index.html">{escape(m["away"])}のページ</a></p>')
        body = add_standings_back_link(body, "match", L, code, f"{code}/matches/{m['id']}/")
        body += gakuchika_data_band("match")
        body += related_block("match", [m["home"], m["away"]], articles, R, lg, body)
        body += contact_cta(R, "match")
        write_page(f"{code}/matches/{m['id']}",
                   page(R, match_headline(m) + f' | {lg["label"]} | ベースボールマニア', body, meta,
                        path=f"{code}/matches/{m['id']}/", desc=report[:120], og_type="article",
                        extra_head=jsonld_sports_event(m, league_name),
                        subnav=sub, page_type="match"))


# ---------------------------------------------------------------- global pages

def build_articles(articles, meta):
    if not articles:
        return
    rel = "../"
    cards = "".join(article_card(a, rel) for a in articles)
    body = ('<h1>読みもの</h1>'
            '<p class="lead">戦術・練習・チーム運営・分析 ― 大学野球の現場で使える知見をまとめています。</p>'
            f'<div class="digest">{cards}</div>')
    write_page("articles",
               page(rel, "読みもの（戦術・練習・チーム運営・分析） | ベースボールマニア", body, meta,
                    path="articles/",
                    desc="大学野球の戦術・練習メニュー・チーム運営・映像分析の実践的なノウハウ記事。",
                    page_type="article_index"))
    rel = "../../"
    glossary_terms = load_glossary_terms()
    for a in articles:
        others = related.pick(a, articles, n=6)
        related_html = "".join(
            f'<li><a href="../{x["slug"]}/index.html">{escape(x["title"])}</a></li>'
            for x in others)
        body = (f'<p class="breadcrumb"><a href="{rel}index.html">トップ</a> › '
                f'<a href="{rel}articles/index.html">読みもの</a> › {escape(a["category"])}</p>')
        body += (f'<p class="cat-line"><span class="cat">{escape(a["category"])}</span>'
                 f' <span class="note">{escape(a["date"])}</span></p>')
        body += f'<h1>{escape(a["title"])}</h1>'
        if a.get("level") == "入門":
            body += '<p class="level-badge">はじめての方向け</p>'
        art_html = md_to_html(a["body"], rel, a["slug"])
        if glossary_terms and a.get("glossary", "").lower() != "off":
            art_html = apply_glossary(art_html, glossary_terms, rel, article=a["slug"], glossary_link=True)
        body += f'<div class="article">{art_html}</div>'
        if 'class="term"' in art_html:
            body += TERM_TIP_SCRIPT
        body += cta_band(a.get("cta"), a.get("category"))
        body += shukatsu_banner(rel, banner_kind(a.get("category")))
        body += f'<section><h2>あわせて読む</h2><ul>{related_html}</ul></section>'
        jsonld = postprocess.article_jsonld(
            a, site_name="ベースボールマニア", site_url=SITE_BASE, canonical=f'{SITE_BASE}articles/{a["slug"]}/',
            image=f"{SITE_BASE}assets/ogp.png" if (ASSETS / "ogp.png").exists() else None)
        write_page(f"articles/{a['slug']}",
                   page(rel, f'{a["title"]} | ベースボールマニア', body, meta,
                        path=f'articles/{a["slug"]}/', desc=a["description"], og_type="article",
                        extra_head=jsonld + "\n", sticky=sticky_bar(), page_type="article"))


def _glossary_entries():
    """用語辞典ページ用の (分類, アンカーid, 用語, 説明, 図slug) 一覧。
    data/glossary.json（新形式）優先、無ければ content/glossary.json（旧形式）。"""
    terms = load_glossary_terms()
    if terms:
        return [(t.get("category") or "用語", "term-" + t["id"], t["term"], t["short"], t.get("diagram"))
                for t in terms]
    gfile = ROOT / "content" / "glossary.json"
    if not gfile.exists():
        return []
    return [(t["category"], t.get("id", ""), t["term"], t["def"], None)
            for t in json.loads(gfile.read_text(encoding="utf-8"))]


def build_glossary(meta):
    entries = _glossary_entries()
    if not entries:
        return
    rel = "../"
    cats: dict[str, list] = {}
    for e in entries:
        cats.setdefault(e[0], []).append(e)
    body = ('<h1>野球用語辞典</h1>'
            f'<p class="lead">試合観戦や部活動で使われる野球用語{len(entries)}語を分野別にまとめました。</p>')
    for cat, items in cats.items():
        rows = ""
        for _, anchor, term, desc, diagram in items:
            img = ""
            if diagram:
                size = svg_size(diagram, f"glossary:{anchor}")
                wh = f' width="{size[0]}" height="{size[1]}"' if size else ""
                img = (f'<img class="gloss-fig" src="{rel}assets/diagrams/{diagram}.svg" '
                       f'alt="{escape(term)}の図" loading="lazy"{wh}>')
            aid = f' id="{escape(anchor)}"' if anchor else ""
            rows += f'<tr{aid}><th>{escape(term)}</th><td>{escape(desc)}{img}</td></tr>'
        body += (f'<section><h2>{escape(cat)}</h2>'
                 f'<div class="tbl"><table class="detail"><tbody>{rows}</tbody></table></div></section>')
    write_page("glossary",
               page(rel, "野球用語辞典（ルール・ポジション・技術用語） | ベースボールマニア", body, meta,
                    path="glossary/",
                    desc="大学野球の用語を分野別に解説。観戦・新入生・保護者向けの用語集。"))


# ---------------------------------------------------------------- contact

CONTACT_FORM_HTML = """<noscript><p class="form-message">このフォームのご利用にはJavaScriptの有効化が必要です。</p></noscript>
<form id="contact-form" class="contact-form">
  <div class="form-row">
    <label for="cf-name">お名前<span class="req">必須</span></label>
    <input type="text" id="cf-name" name="name" required autocomplete="name">
  </div>
  <div class="form-row">
    <label for="cf-affiliation">ご所属</label>
    <input type="text" id="cf-affiliation" name="affiliation" autocomplete="organization">
  </div>
  <div class="form-row">
    <label for="cf-email">メールアドレス<span class="req">必須</span></label>
    <input type="email" id="cf-email" name="email" required autocomplete="email">
  </div>
  <div class="form-row">
    <label for="cf-type">種別<span class="req">必須</span></label>
    <select id="cf-type" name="type" required>
      <option value="">選択してください</option>
      <option value="取材・情報提供">取材・情報提供</option>
      <option value="掲載・広告のご相談">掲載・広告のご相談</option>
      <option value="その他">その他</option>
    </select>
  </div>
  <div class="form-row">
    <label for="cf-body">内容<span class="req">必須</span></label>
    <textarea id="cf-body" name="body" rows="7" required></textarea>
  </div>
  <div class="hp-field" aria-hidden="true">
    <label for="cf-website">ウェブサイト</label>
    <input type="text" id="cf-website" name="website" tabindex="-1" autocomplete="off">
  </div>
  <button type="submit" id="cf-submit" class="cta">送信する</button>
</form>
<p id="cf-message" class="form-message" role="status" aria-live="polite"></p>"""

CONTACT_OFFER_HTML = """<div class="contact-offer">
<h2>部・チームの紹介記事を無料で作成します</h2>
<p>部員・マネージャー・OBOGの方からのご依頼を受け付けています。いただいた情報をもとに編集部が紹介記事を作成し、当サイトに掲載します。費用はかかりません。ご依頼は順次対応します。</p>
<p class="note">下のフォームで種別『取材・情報提供』を選び、大学名・部名と『紹介記事希望』とお書きください。</p>
</div>"""

CONTACT_FORM_JS = """<script>
(function () {
  var form = document.getElementById('contact-form');
  if (!form) return;
  var msg = document.getElementById('cf-message');
  var offerFeature = false;
  try { offerFeature = new URLSearchParams(window.location.search).get('type') === 'feature'; } catch (e) {}
  if (offerFeature) {
    form.type.value = '取材・情報提供';
    if (!form.body.value) { form.body.value = '【紹介記事希望】\\n大学名・部名：\\n'; }
  }
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var payload = {
      mediaKey: '__MEDIA_KEY__',
      name: form.name.value,
      affiliation: form.affiliation.value,
      email: form.email.value,
      type: form.type.value,
      body: form.body.value,
      website: form.website.value
    };
    var elements = form.elements;
    var i;
    for (i = 0; i < elements.length; i++) { elements[i].disabled = true; }
    var submitBtn = document.getElementById('cf-submit');
    var submitLabel = submitBtn ? submitBtn.textContent : '';
    if (submitBtn) { submitBtn.textContent = '送信中…'; }
    msg.textContent = '';
    msg.className = 'form-message';
    fetch('__RELAY_URL__', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (res) {
      return res.json().catch(function () { return { ok: false }; });
    }).then(function (data) {
      if (data && data.ok) {
        if (typeof gtag === 'function') {
          var lead = { form: 'contact', inquiry_type: payload.type };
          if (offerFeature) { lead.offer = 'feature'; }
          gtag('event', 'generate_lead', lead);
        }
        form.style.display = 'none';
        msg.textContent = '送信しました。3営業日以内にご返信します。';
        msg.className = 'form-message form-message-ok';
      } else {
        throw new Error('failed');
      }
    }).catch(function () {
      if (typeof gtag === 'function') { gtag('event', 'contact_submit_error'); }
      msg.textContent = '送信に失敗しました。時間をおいてお試しください。';
      msg.className = 'form-message form-message-error';
      for (i = 0; i < elements.length; i++) { elements[i].disabled = false; }
      if (submitBtn) { submitBtn.textContent = submitLabel; }
    });
  });
})();
</script>"""


def build_contact(meta):
    rel = "../"
    body = ('<h1>お問い合わせ</h1>'
            '<p class="lead">取材・情報提供、掲載・広告のご相談を受け付けています。'
            '3営業日以内にメールでご返信します。</p>')
    body += CONTACT_OFFER_HTML
    body += CONTACT_FORM_HTML
    body += CONTACT_FORM_JS.replace("__MEDIA_KEY__", CONTACT_MEDIA_KEY).replace("__RELAY_URL__", CONTACT_RELAY_URL)
    write_page("contact",
               page(rel, "お問い合わせ | ベースボールマニア", body, meta,
                    path="contact/",
                    desc="ベースボールマニアへの取材・情報提供、掲載・広告のご相談はこちらから。"))


def build_videos(meta):
    vfile = DATA / "videos.json"
    if not vfile.exists():
        return
    rel = "../"
    vids = json.loads(vfile.read_text(encoding="utf-8"))
    if not vids:
        return
    cats: dict[str, list] = {}
    for v in vids:
        cats.setdefault(v["category"], []).append(v)
    body = ('<h1>動画インデックス</h1>'
            '<p class="lead">大学野球の試合映像・配信を公式ソースから探せるリンク集です。</p>')
    for cat, items in cats.items():
        cards = "".join(
            f'<div class="digest-card"><h3><a href="{escape(v["url"])}">{escape(v["title"])}</a></h3>'
            f'<p class="note">{escape(v["note"])}</p>'
            f'<p class="cat-line"><span class="cat">{escape(v["source"])}</span></p></div>'
            for v in items)
        body += f'<h2>{escape(cat)}</h2><div class="digest">{cards}</div>'
    write_page("videos",
               page(rel, "動画インデックス（試合映像・ライブ配信） | ベースボールマニア", body, meta,
                    path="videos/",
                    desc="大学野球の試合映像・ライブ配信を公式ソースから探せるリンク集。"))


DASHBOARD_PATH = "dash-bm-ops"  # 非公開運用ダッシュボード（noindex・sitemap非掲載）


def build_dashboard(leagues, articles, meta):
    from datetime import datetime, timedelta
    rel = "../"
    today = related.today_jst()
    week_ago = (today - timedelta(days=7)).isoformat()

    total_teams = sum(len(lg["teams"]) for lg in leagues)
    total_matches = sum(len(lg["matches"]) for lg in leagues)
    total_played = sum(1 for lg in leagues for m in lg["matches"] if m["status"] == "played")
    recent_results = sum(1 for lg in leagues for m in lg["matches"]
                         if m["status"] == "played" and m["date"] and m["date"] >= week_ago)

    body = ('<h1>運営ダッシュボード</h1>'
            f'<p class="lead">ベースボールマニアの定点観測。毎朝の自動更新で最新化されます。'
            f'ビルド: {today.isoformat()} / データ取得: {escape(meta["fetched_at"][:16].replace("T", " "))}</p>')

    body += ('<section><h2>サイト全体</h2><div class="stat-row">'
             f'<div class="stat"><span class="num">{len(_sitemap_paths)}</span>公開ページ</div>'
             f'<div class="stat"><span class="num">{len(leagues)}</span>リーグ</div>'
             f'<div class="stat"><span class="num">{total_teams}</span>チーム</div>'
             f'<div class="stat"><span class="num">{total_played}/{total_matches}</span>消化試合</div>'
             f'<div class="stat"><span class="num">{recent_results}</span>直近7日の結果</div>'
             '</div></section>')

    mfile = DATA / "metrics.json"
    if mfile.exists():
        mx = json.loads(mfile.read_text(encoding="utf-8"))
        ga = mx.get("ga", {})
        gsc = mx.get("gsc", {})
        body += (f'<section><h2>リリース後の実績（{escape(mx.get("release_date", ""))}〜）</h2>'
                 '<div class="stat-row">'
                 f'<div class="stat"><span class="num">{ga.get("total_users", "—")}</span>ユーザー</div>'
                 f'<div class="stat"><span class="num">{ga.get("total_pageviews", "—")}</span>ページビュー</div>'
                 f'<div class="stat"><span class="num">{gsc.get("total_clicks", "—")}</span>検索クリック</div>'
                 '</div>'
                 f'<p class="note">最終取得: {escape(mx.get("updated_at", ""))}</p></section>')
    else:
        body += ('<section><h2>リリース後の実績</h2>'
                 '<p class="note">GA4/Search Console 未連携。連携が完了すると数値が表示されます。</p></section>')

    rows = ""
    for lg in leagues:
        played = sum(1 for m in lg["matches"] if m["status"] == "played")
        total = len(lg["matches"])
        pct = round(played / total * 100) if total else 0
        upd = lg["meta"]["source_updated_at"] or "—"
        rows += (f'<tr><td><a href="{rel}{lg["code"]}/index.html">{escape(lg["label"])}</a></td>'
                 f'<td>{len(lg["teams"])}</td><td>{played}/{total}（{pct}%）</td>'
                 f'<td>{escape(upd)}</td></tr>')
    body += ('<section><h2>リーグ別の状況</h2>'
             '<div class="tbl"><table><thead><tr><th>リーグ</th><th>チーム</th>'
             '<th>消化試合</th><th>取得日</th></tr></thead>'
             f'<tbody>{rows}</tbody></table></div></section>')

    body += ('<section><h2>外部ツール（クリックで開く）</h2><ul>'
             '<li><a href="https://search.google.com/search-console">Search Console</a></li>'
             '<li><a href="https://analytics.google.com/">GA4</a></li>'
             '</ul></section>')

    write_page(DASHBOARD_PATH,
               page(rel, "運営ダッシュボード | ベースボールマニア", body, meta,
                    path=f"{DASHBOARD_PATH}/", desc="運営用の内部ダッシュボード。",
                    sitemap=False))


# ---------------------------------------------------------------- misc output

def write_sitemap_and_robots(articles=(), initial_dates=None):
    """sitemap.xml を書く。lastmod は、ページの中身が変わった日（pipeline/lastmod.py の記録で決める）。"""
    paths = list(dict.fromkeys(_sitemap_paths))
    today = related.today_jst()
    fixed = {}
    for a in articles:
        d = lastmod.article_date(a, today)
        if d:
            fixed[f'articles/{a["slug"]}/'] = d
    dates, stats = lastmod.resolve_with_stats(
        SITE, paths, state_path=DATA / "lastmod.json", today=today, fixed_dates=fixed,
        initial_dates=initial_dates, baseline_url=SITE_BASE + "lastmod.json")
    print(lastmod.summary_line(stats))
    urls = "".join(
        f"<url><loc>{SITE_BASE}{p}</loc><lastmod>{dates[p]}</lastmod></url>"
        for p in paths)
    (SITE / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + urls + "</urlset>", encoding="utf-8")
    (SITE / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {SITE_BASE}sitemap.xml\n", encoding="utf-8")


_A_HREF = re.compile(r"""<a\b(?:[^>"']|"[^"]*"|'[^']*')*?\shref\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_NO_LINK = re.compile(r"(<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->)", re.I | re.S)


def check_internal_links(site=SITE, site_base=SITE_BASE):
    """生成後の内部リンク（<a href>）の行き先がファイルとして在るかを調べ、切れているものを [warn] で全件出す。

    切れていた本数を返す（終了コードは変えない）。
    """
    from urllib.parse import unquote, urlsplit
    import posixpath
    site = Path(site)
    broken = []
    total = 0
    for f in sorted(site.rglob("*.html")):
        rel_dir = posixpath.dirname(f.relative_to(site).as_posix())
        html = _NO_LINK.sub("", f.read_text(encoding="utf-8", errors="replace"))
        for m in _A_HREF.finditer(html):
            href = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
            if href.startswith(site_base):
                href = "/" + href[len(site_base):]
            if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "//")) or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href):
                continue
            path = unquote(urlsplit(href).path)
            if not path:
                continue
            total += 1
            target = posixpath.normpath(path.lstrip("/") if path.startswith("/") else posixpath.join(rel_dir, path))
            if path.endswith("/"):
                target = (target + "/index.html").lstrip("./") if target != "." else "index.html"
            dest = site / target
            if dest.is_file() or (dest.is_dir() and (dest / "index.html").is_file()):
                continue
            broken.append((f.relative_to(site).as_posix(), href))
    for src, href in broken:
        print(f"[warn] 内部リンク切れ: {src} -> {href}")
    print(f"内部リンク検査: {total} 本中 切れ {len(broken)} 本")
    return len(broken)


FAVICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="14" fill="#14213d"/>
<rect x="10" y="40" width="44" height="8" rx="4" fill="#c8102e"/>
<text x="32" y="36" font-family="Arial, sans-serif" font-size="26" font-weight="bold"
 fill="#ffffff" text-anchor="middle">BM</text>
</svg>
"""

TERM_TIP_SCRIPT = """<script>
(function(){
 'use strict';
 var terms=[].slice.call(document.querySelectorAll('.term')); if(!terms.length)return;
 var mobile=matchMedia('(max-width:640px)');
 function place(t){
  var tip=t.querySelector('.term-tip'); if(!tip||mobile.matches)return;
  t.style.setProperty('--term-shift','0px');
  var r=tip.getBoundingClientRect(),w=document.documentElement.clientWidth,m=8,shift=0;
  if(r.right>w-m)shift=w-m-r.right; if(r.left+shift<m)shift=m-r.left;
  t.style.setProperty('--term-shift',shift+'px');
 }
 function close(t){t.classList.remove('is-open');t.setAttribute('aria-expanded','false');}
 function closeAll(except){terms.forEach(function(t){if(t!==except)close(t);});}
 function open(t){closeAll(t);t.classList.add('is-open');t.setAttribute('aria-expanded','true');place(t);}
 function toggle(t){t.classList.contains('is-open')?close(t):open(t);}
 terms.forEach(function(t){
  t.addEventListener('click',function(e){if(e.target.closest('.term-tip'))return;toggle(t);});
  t.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();toggle(t);}});
  t.addEventListener('mouseenter',function(){place(t);});
  t.addEventListener('focus',function(){place(t);});
 });
 document.addEventListener('click',function(e){if(!e.target.closest('.term'))closeAll();});
 document.addEventListener('keydown',function(e){if(e.key==='Escape')closeAll();});
})();
</script>"""


STYLE = """
:root {
  --navy:#071a33; --navy-2:#1d3a63; --accent:#d1a326; --accent-dark:#a37f1a;
  --accent-soft:#faf1dc; --ink:#0f1f33; --sub:#5b6b7b; --line:#dfe5ec;
  --bg:#f8f8f6; --surface:#fff;
  --win:#15803d; --draw:#b45309; --loss:#b91c1c;
}
* { box-sizing:border-box; }
body { margin:0; font-family:"Hiragino Kaku Gothic ProN","Yu Gothic",Meiryo,sans-serif;
  color:var(--ink); background:var(--bg); line-height:1.7; }
a { color:var(--navy-2); }
a:hover { color:var(--accent-dark); }

.site-header { background:var(--surface); border-bottom:1px solid var(--line); }
.header-inner { max-width:960px; margin:0 auto; padding:.7rem 1rem .5rem;
  display:flex; flex-wrap:wrap; align-items:center; gap:.3rem 1.5rem; }
.brand { display:flex; align-items:baseline; gap:.5rem; font-weight:800;
  color:var(--navy); text-decoration:none; font-size:1.25rem; letter-spacing:.02em; }
.brand-tick { width:.55em; height:.55em; background:var(--accent);
  border-radius:2px; align-self:center; }
.brand-sub { font-size:.6rem; color:var(--accent); font-weight:700; letter-spacing:.15em;
  text-transform:uppercase; }
.global-nav { display:flex; gap:.2rem; overflow-x:auto; margin-left:auto; }
.global-nav a { color:var(--navy); text-decoration:none; font-size:.85rem; font-weight:600;
  padding:.35em .7em; border-radius:6px; white-space:nowrap;
  border-bottom:2px solid transparent; }
.global-nav a:hover { border-bottom-color:var(--accent); }

.league-nav { background:var(--navy); }
.league-nav-inner { max-width:960px; margin:0 auto; padding:.3rem 1rem;
  display:flex; gap:.15rem; align-items:center; overflow-x:auto; flex-wrap:wrap; }
.league-nav .league-name { color:#fff; font-weight:700; font-size:.85rem;
  margin-right:.6rem; white-space:nowrap; }
.league-nav a { color:#d7e0ee; text-decoration:none; font-size:.8rem;
  padding:.3em .6em; border-radius:6px; white-space:nowrap; }
.league-nav a:hover { background:var(--accent); color:var(--navy); }
.season-switch { margin-left:auto; font-size:.78rem; color:#a9b8d4; white-space:nowrap; }
.season-switch a { color:#d7e0ee; }
.season-current { color:#fff; font-weight:700; }

.hero { max-width:960px; margin:0 auto; padding:1.6rem 1rem 0; }
.hero-img { width:100%; height:auto; display:block; border-radius:12px; margin-bottom:1.1rem; }
.hero-text { padding-bottom:1.8rem; }
.hero-kicker { color:var(--accent); font-weight:700; font-size:.85rem;
  letter-spacing:.2em; text-transform:uppercase; margin:0 0 .4rem; }
.hero h1 { font-size:1.5rem; line-height:1.45; margin:0 0 .6rem; color:var(--navy);
  font-weight:900; }
.hero-sub { color:var(--sub); font-size:.85rem; margin:0; }

main { max-width:960px; margin:0 auto; padding:0 1rem 3rem; }
h1 { font-size:1.35rem; line-height:1.45; }
h2 { font-size:1.08rem; border-left:4px solid var(--accent); padding-left:.55em;
  margin-top:2.4em; color:var(--navy); }
h3 { font-size:.95rem; margin-top:1.6em; }

.tbl { overflow-x:auto; background:var(--surface); border:1px solid var(--line);
  border-radius:12px; box-shadow:0 1px 3px rgba(7,26,51,.06); }
table { width:100%; border-collapse:collapse; font-size:.85rem; }
th, td { border-bottom:1px solid var(--line); padding:.5em .7em; text-align:left;
  white-space:nowrap; }
tbody tr:last-child td { border-bottom:none; }
thead th { background:var(--navy); color:#fff; font-weight:600; font-size:.78rem; }
tbody tr:nth-child(even) { background:var(--bg); }
tbody tr:hover { background:var(--accent-soft); }
td.score { font-weight:700; color:var(--navy); }
td.venue { color:var(--sub); font-size:.78rem; max-width:16em; overflow:hidden;
  text-overflow:ellipsis; }
td.rank { font-weight:700; text-align:center; }
.cat { background:var(--accent-soft); color:var(--navy-2); font-size:.72rem; font-weight:700;
  padding:.15em .5em; border-radius:999px; }
table.detail th { background:#eef2f6; color:var(--ink); width:9em; white-space:normal; }
table.detail td { white-space:normal; }

.mk { font-weight:700; }
.mk-w { color:var(--win); }
.mk-d { color:var(--draw); }
.mk-l { color:var(--loss); }

.breadcrumb { font-size:.8rem; color:var(--sub); margin-top:1rem; }
.breadcrumb a { color:var(--sub); }
.lead { color:var(--sub); }
.note { color:var(--sub); font-size:.8rem; }
.more { margin:.9rem 0 0; }
.cta { display:inline-block; background:var(--accent); color:var(--navy); font-weight:700;
  font-size:.85rem; text-decoration:none; padding:.5em 1.1em; border-radius:8px; }
.cta:hover { background:var(--accent-dark); color:#fff; }

.stat-row { display:flex; gap:.8rem; flex-wrap:wrap; }
.stat { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:.7rem 1.1rem; font-size:.75rem; color:var(--sub); min-width:100px;
  text-align:center; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.stat .num { display:block; font-size:1.35rem; font-weight:800; color:var(--navy); }

.report { background:var(--surface); border:1px solid var(--line);
  border-left:4px solid var(--accent); border-radius:12px; padding:1rem 1.2rem;
  box-shadow:0 1px 3px rgba(7,26,51,.06); }

.digest { display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr));
  gap:1rem; }
.digest-card { background:var(--surface); border:1px solid var(--line);
  border-radius:12px; padding:.9rem 1rem 1rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.digest-card h3 { margin:.1em 0 .6em; }
.digest-card h3 a { text-decoration:none; color:var(--navy); }
.digest-card h3 a:hover { color:var(--accent-dark); }
.digest-card .tbl { border:none; box-shadow:none; }
.team-list { list-style:none; margin:0; padding:0; columns:2; font-size:.9rem; }
.team-list li { margin:.25em 0; break-inside:avoid; }

.pr-tag { display:inline-block; background:var(--navy); color:#fff; font-size:.62rem;
  font-weight:800; letter-spacing:.05em; padding:.15em .5em; border-radius:4px;
  vertical-align:middle; margin-right:.55em; }
.sponsor-lane { margin:.7rem 0; }
.standings-entry-row { margin:.8rem 0; }
.standings-entry-row p { margin:.3rem 0; }
.hoshitori-table td { text-align:center; line-height:1.5; }
.hoshitori-table th[scope="row"] { position:sticky; left:0; background:var(--surface); z-index:1; }
.hoshitori-table thead th:first-child { position:sticky; left:0; z-index:2; }
.hoshitori-table tbody tr:nth-child(even) th[scope="row"] { background:var(--bg); }
.hoshitori-table tbody tr:hover th[scope="row"] { background:var(--accent-soft); }
.standings-recent ul { margin:.3rem 0 .8rem; padding-left:1.2rem; }
.contact-cta { margin:1.4rem 0 .6rem; padding:.55rem .8rem; border:1px solid var(--line, #d8dde6); border-radius:6px; font-size:.8rem; color:var(--sub); }
.contact-cta a { margin-left:.5em; white-space:nowrap; }
.contact-offer { margin:1.2rem 0; padding:.7rem .9rem; border:1px solid var(--line); border-radius:6px; font-size:.9rem; }
.contact-offer h2 { font-size:1rem; margin:0 0 .4rem; }
.contact-offer p { margin:.3rem 0; }
.cta-outline { background:transparent; color:var(--navy-2); border:1.5px solid var(--navy-2); }
.cta-outline:hover { background:var(--navy-2); color:#fff; }

.support-card { display:flex; flex-direction:column; align-items:flex-start; gap:.3rem; }
.support-card .pr-tag { margin:0 0 .2rem; }
.support-card h3 { margin:0; font-size:.95rem; }
.support-card .note { margin:0 0 .3rem; }
.support-card .cta { margin-top:auto; }

.cta-band { display:flex; flex-wrap:wrap; align-items:center; gap:.6rem 1.2rem;
  background:var(--surface); border:1px solid var(--line); border-left:4px solid var(--navy);
  border-radius:12px; padding:1rem 1.2rem; margin-top:1.6rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.cta-band-text { margin:0; font-size:.85rem; flex:1 1 220px; }

.shukatsu-cta-band { display:flex; flex-wrap:wrap; align-items:center; gap:.6rem 1.2rem;
  background:var(--navy); border-radius:12px; padding:1.1rem 1.3rem; margin-top:1.6rem; }
.shukatsu-cta-band-text { margin:0; font-size:.85rem; flex:1 1 220px; color:#fff; }
.shukatsu-banner{max-width:720px;margin:1.6rem auto 0}
.shukatsu-banner a{display:block;border-radius:8px}
.shukatsu-banner a:focus-visible{outline:3px solid #0a7f4f;outline-offset:3px}
.shukatsu-banner img{display:block;width:100%;height:auto;border-radius:8px}
.shukatsu-banner a:hover img{opacity:.92}
@media (max-width:600px){.shukatsu-banner{max-width:none}}
.pr-tag-light { background:var(--accent); color:var(--navy); }
.data-cta-band { padding:.8rem 1.1rem; margin:1.4rem 0 0; }
.data-cta-band .cta { max-width:100%; }
.related-reads .digest-card h3 { font-size:.9rem; }

.cat-line { font-size:.8rem; margin:.4rem 0; }
.article { background:var(--surface); border:1px solid var(--line); border-radius:12px;
  padding:1.4rem 1.6rem 1.6rem; box-shadow:0 1px 3px rgba(7,26,51,.06); }
.article h2 { margin-top:1.8em; }
.article h2:first-child { margin-top:.4em; }
.article li { margin:.3em 0; }

.site-footer { background:var(--navy); color:#a9b8d4; font-size:.75rem;
  margin-top:3rem; }
.footer-inner { max-width:960px; margin:0 auto; padding:1.4rem 1rem 2rem; }
.footer-brand { color:#fff; font-weight:800; font-size:.95rem; margin:0 0 .3rem; }
.footer-nav { display:flex; gap:1rem; margin:.2rem 0 .8rem; }
.footer-nav a { color:#c9d4e6; text-decoration:none; }
.site-footer a { color:#c9d4e6; }

.contact-form { max-width:32rem; margin-top:1.2rem; }
.form-row { margin-bottom:1.1rem; display:flex; flex-direction:column; gap:.35rem; }
.form-row label { font-weight:700; font-size:.85rem; color:var(--navy); }
.form-row .req { display:inline-block; margin-left:.4em; font-size:.68rem; font-weight:700;
  color:#fff; background:var(--accent-dark); border-radius:4px; padding:.05em .4em; vertical-align:middle; }
.form-row input, .form-row select, .form-row textarea {
  font:inherit; padding:.55em .7em; border:1px solid var(--line); border-radius:8px;
  background:var(--surface); color:var(--ink); width:100%; }
.form-row textarea { resize:vertical; }
.form-row input:focus, .form-row select:focus, .form-row textarea:focus {
  outline:2px solid var(--accent); outline-offset:1px; }
.hp-field { position:absolute; left:-9999px; top:-9999px; width:1px; height:1px; overflow:hidden; }
button.cta { border:none; font:inherit; cursor:pointer; }
button.cta:disabled { opacity:.55; cursor:default; }
.form-message { margin-top:1rem; font-weight:700; }
.form-message-ok { color:var(--win, #15803d); }
.form-message-error { color:var(--loss, #b91c1c); }

.sticky-cta { display:none; }
@media (max-width:767px) {
  body.has-sticky-cta { padding-bottom:3.8rem; }
  .sticky-cta { display:flex; align-items:center; gap:.5rem; position:fixed; left:0; right:0;
    bottom:0; z-index:60; background:var(--surface); border-top:1px solid var(--line);
    padding:.55em .7em; box-shadow:0 -2px 10px rgba(7,26,51,.12); }
  .sticky-cta .pr-tag { flex-shrink:0; margin-right:0; }
  .sticky-cta-text { flex:1 1 auto; font-size:.72rem; font-weight:700; color:var(--navy);
    line-height:1.3; }
  .sticky-cta .cta { flex-shrink:0; padding:.45em .9em; font-size:.78rem; white-space:nowrap; }
  .sticky-cta-close { flex-shrink:0; background:none; border:none; font-size:1.15rem;
    line-height:1; color:var(--sub); cursor:pointer; padding:.2em .35em; }
}

/* ---- 読者レベル配慮: 図・用語の自動説明・入門バッジ ---- */
.level-badge { display:inline-block; margin:0 0 10px; padding:3px 12px; border-radius:999px;
  background:var(--accent-soft); color:var(--accent-dark); border:1px solid var(--accent);
  font-size:.75rem; font-weight:800; letter-spacing:.04em; }
.article figure.diagram { margin:1.4em auto; text-align:center; }
.article figure.diagram img { max-width:100%; height:auto; display:block; margin:0 auto;
  border:1px solid var(--line); border-radius:6px; background:#fff; }
.article figure.diagram figcaption { margin-top:6px; font-size:.78rem; color:var(--sub); line-height:1.6; }
.term { position:relative; border-bottom:1px dotted var(--accent-dark); color:inherit; cursor:help; text-decoration:none; }
.term:hover, .term.is-open { background:var(--accent-soft); }
.term:focus-visible { outline:2px solid var(--accent-dark); outline-offset:2px; }
.term-tip { display:none; position:absolute; z-index:1000; left:var(--term-shift,0); top:calc(100% + 6px);
  width:min(300px,calc(100vw - 24px)); padding:10px 12px; background:var(--surface); color:var(--ink);
  border:1px solid var(--line); border-radius:8px; box-shadow:0 6px 20px rgba(7,26,51,.18);
  font-size:.82rem; font-weight:400; line-height:1.7; text-align:left; cursor:auto; }
.term-tip img { display:block; max-width:100%; height:auto; margin-top:8px; border:1px solid var(--line); border-radius:4px; }
.term-more { display:block; margin-top:8px; font-size:.75rem; font-weight:700; color:var(--accent-dark); text-decoration:underline; }
.term.is-open > .term-tip { display:block; }
@media (hover:hover) { .term:hover > .term-tip, .term:focus-visible > .term-tip { display:block; } }
@media (max-width:640px) {
  .term { position:static; }
  .term-tip { position:fixed; left:12px; right:12px; top:auto; bottom:62px; width:auto; max-height:50vh;
    overflow:auto; z-index:1000; font-size:.9rem; }
}
.gloss-fig { display:block; max-width:260px; width:100%; height:auto; margin-top:8px;
  border:1px solid var(--line); border-radius:4px; background:#fff; }
tr[id^="term-"] { scroll-margin-top:80px; }
tr[id^="term-"]:target { background:var(--accent-soft); }
"""


def main():
    initial_dates = lastmod.read_sitemap_dates(SITE / "sitemap.xml", SITE_BASE)
    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir(parents=True)
    _sitemap_paths.clear()

    leagues = load_leagues()
    articles = load_articles()
    if not leagues:
        raise SystemExit("リーグデータがありません（pipeline/fetch_all.pyを先に実行）")
    global_meta = dict(leagues[0]["meta"])
    global_meta["fetched_at"] = max(lg["meta"]["fetched_at"] for lg in leagues)
    global_meta["source_updated_at"] = max(lg["meta"]["source_updated_at"] for lg in leagues)
    seen_sources: dict[str, str] = {}
    for lg in leagues:
        seen_sources.setdefault(lg["meta"]["source"], lg["meta"]["source_url"])
    global_meta["sources"] = [{"label": k, "url": v} for k, v in seen_sources.items()]

    (SITE / "style.css").write_text(STYLE, encoding="utf-8")
    (SITE / "assets").mkdir()
    (SITE / "assets" / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    if ASSETS.exists():
        for f in ASSETS.iterdir():
            if f.is_dir():
                shutil.copytree(f, SITE / "assets" / f.name)
            else:
                shutil.copy(f, SITE / "assets" / f.name)

    _standings_leagues[:] = leagues
    build_portal(leagues, articles, global_meta)
    for lg in leagues:
        build_league(lg, articles)
    build_articles(articles, global_meta)
    build_videos(global_meta)
    build_glossary(global_meta)
    build_contact(global_meta)
    build_dashboard(leagues, articles, global_meta)
    postprocess.run(SITE, site_base=SITE_BASE)
    write_redirects(load_redirects())
    write_sitemap_and_robots(articles, initial_dates)
    check_internal_links()
    if articles:
        print(related.report(articles))

    print(f"OK: {len(_sitemap_paths)} pages ({len(leagues)} leagues) in {SITE}")


if __name__ == "__main__":
    main()
