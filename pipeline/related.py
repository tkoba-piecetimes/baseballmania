# -*- coding: utf-8 -*-
"""関連記事の選定。記事末尾の「あわせて読む」と、データページ末尾の「関連する読みもの」に使う。

7つの部活メディアで同一のファイルを使う。サイト固有の値は configure() で渡す（generate_site.py 側の定数）。
外部ライブラリ・乱数なし。同じ入力なら同じ結果になる。

- pick(a, articles, n=6)                : 記事 a の「あわせて読む」。類似上位4本＋被リンクの少ない記事
- for_data_page(kind, label, articles)  : データページ（リーグトップ・順位表・日程・試合・チーム）の関連記事
- holdout(today)                        : 比較中ページ（pipeline/holdout.json）のパス。until より前の間だけ値が入る
- report(articles, n)                   : 孤立記事数の前後を1行にまとめる
"""
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))

NEWS_KEEP_DAYS = 45      # 速報記事を一般の候補に残す日数（リンク元も速報なら期限なし）
LEAGUE_NEWS_DAYS = 21    # データページの1本目に使う速報記事の新しさ
SIMILAR_TOP = 4          # 類似度の上位をそのまま採る本数
LOW_INBOUND_POOL = 30    # 被リンクの少ない記事を拾う母集団（類似上位）
CATEGORY_BONUS = 0.10    # 同じ category への加点（コサイン類似に足す）

# データページ種別ごとの語（タイトルに含まれれば2点・説明文なら1点）
KIND_TERMS = {
    "league": ["リーグの仕組み", "大会の仕組み", "観戦", "対抗戦とリーグ戦"],
    "standings": ["順位", "勝ち点", "勝点", "入れ替え", "入替", "昇格", "降格", "リーグの仕組み"],
    "schedule": ["観戦", "日程", "チケット", "会場"],
    "match": ["観戦", "ルール", "見どころ"],
    "team": ["強豪", "入部", "初心者", "進路", "ガクチカ"],
}

_cfg = {
    "news_re": None,          # 速報記事のslugに合う正規表現。グループ key（リーグ等）と ymd を持つ
    "holdout_file": None,     # 比較中ページ一覧（JSON: {"until": "YYYY-MM-DD", "paths": ["/articles/x/", ...]}）
    "pins": {},               # {kind: [slug | (slug, "MM-DD", "MM-DD"), ...]}
    "kind_terms": KIND_TERMS,
    "skip_categories": (),    # データページの自動選定から外す category（シーズン記録など）
    "today": None,            # テスト用に日付を固定する
}


def configure(*, news_re=None, holdout_file=None, pins=None, kind_terms=None,
              skip_categories=None, today=None):
    """サイト固有の設定。generate_site.py から1回呼ぶ。"""
    if news_re is not None:
        _cfg["news_re"] = re.compile(news_re) if isinstance(news_re, str) else news_re
    if holdout_file is not None:
        _cfg["holdout_file"] = Path(holdout_file)
    if pins is not None:
        _cfg["pins"] = pins
    if kind_terms is not None:
        _cfg["kind_terms"] = {**KIND_TERMS, **kind_terms}
    if skip_categories is not None:
        _cfg["skip_categories"] = tuple(skip_categories)
    _cfg["today"] = _as_date(today) if today is not None else None
    _plan_cache.clear()


def _as_date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def today_jst(today=None):
    if today is not None:
        return _as_date(today)
    return _cfg["today"] or datetime.now(JST).date()


# ---------------------------------------------------------------- 記事の属性

def _norm(s):
    return unicodedata.normalize("NFKC", s or "")


def _date_of(a):
    try:
        return date.fromisoformat((a.get("date") or "")[:10])
    except ValueError:
        return date.min


def news_info(a):
    """速報記事（結果まとめ等の日付つき記事）なら (key, 日付) を返す。そうでなければ None。"""
    rx = _cfg["news_re"]
    if rx is None:
        return None
    m = rx.match(a["slug"])
    if not m:
        return None
    return m.group("key"), _date_of(a)


# ---------------------------------------------------------------- 比較中ページ

_holdout_cache = {}


def _holdout_raw():
    f = _cfg["holdout_file"]
    if f is None or not f.exists():
        return None
    key = (str(f), f.stat().st_mtime_ns)
    if key not in _holdout_cache:
        _holdout_cache[key] = json.loads(f.read_text(encoding="utf-8"))
    return _holdout_cache[key]


def holdout(today=None):
    """比較中のページのパス集合（'/articles/x/' 形式）。until より前の間だけ値が入り、until 以降は空。"""
    raw = _holdout_raw()
    if not raw:
        return set()
    if today_jst(today) >= _as_date(raw.get("until", "1970-01-01")):
        return set()
    return {p if p.startswith("/") else "/" + p for p in raw.get("paths", [])}


def holdout_slugs(today=None):
    out = set()
    for p in holdout(today):
        m = re.match(r"^/articles/([^/]+)/?$", p)
        if m:
            out.add(m.group(1))
    return out


# ---------------------------------------------------------------- 記事間の類似度

_RUN = re.compile(r"[0-9a-z]+|[぀-ヿ㐀-䶿一-鿿]+")


def _bigrams(text):
    out = []
    for run in _RUN.findall(_norm(text).lower()):
        out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return out


def _vectors(arts):
    docs = [Counter(_bigrams(f'{a.get("title", "")} {a.get("description", "")}')) for a in arts]
    df = Counter()
    for d in docs:
        df.update(d.keys())
    n = len(arts)
    vecs = []
    for d in docs:
        v = {t: (1 + math.log(c)) * (math.log((n + 1) / (df[t] + 1)) + 1) for t, c in d.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({t: x / norm for t, x in v.items()})
    return vecs


_plan_cache = {}


def _plan(articles, n, today):
    """全記事の「あわせて読む」を slug 順に決める。{slug: [slug, ...]}"""
    arts = sorted(articles, key=lambda a: a["slug"])
    hold = holdout_slugs(today)
    key = (tuple(a["slug"] for a in arts), n, today, tuple(sorted(hold)), _cfg["news_re"])
    if key in _plan_cache:
        return _plan_cache[key]
    vecs = _vectors(arts)
    postings = defaultdict(list)
    for j, v in enumerate(vecs):
        for t, w in v.items():
            postings[t].append((j, w))
    news = [news_info(a) for a in arts]
    inbound = Counter()
    plan = {}
    for i, a in enumerate(arts):
        sims = defaultdict(float)
        for t, w in vecs[i].items():
            for j, wj in postings[t]:
                sims[j] += w * wj
        cands = []
        for j, x in enumerate(arts):
            if j == i or x["slug"] in hold:
                continue
            if news[j] and not news[i] and (today - news[j][1]).days > NEWS_KEEP_DAYS:
                continue
            score = sims.get(j, 0.0)
            if a.get("category") and a.get("category") == x.get("category"):
                score += CATEGORY_BONUS
            cands.append((-round(score, 9), x["slug"]))
        cands.sort()
        ranked = [s for _, s in cands]
        top = ranked[:min(SIMILAR_TOP, n)]
        pool = [s for s in ranked[:LOW_INBOUND_POOL] if s not in top]
        rank_of = {s: r for r, s in enumerate(ranked)}
        extra = sorted(pool, key=lambda s: (inbound[s], rank_of[s]))[:max(0, n - len(top))]
        chosen = top + extra
        for s in chosen:
            inbound[s] += 1
        plan[a["slug"]] = chosen
    _plan_cache[key] = plan
    return plan


def pick(a, articles, n=6, *, today=None):
    """記事 a の「あわせて読む」。類似上位4本＋類似上位30本のうち被リンクの最も少ない記事。"""
    by_slug = {x["slug"]: x for x in articles}
    plan = _plan(articles, n, today_jst(today))
    return [by_slug[s] for s in plan.get(a["slug"], [])]


def report(articles, n=6, *, today=None):
    """記事間リンクで被リンクが0の記事数の前後（旧: 最新3本固定 → 新）を1行にする。"""
    by_slug = {x["slug"]: x for x in articles}
    before = set()
    for a in articles:
        before.update(x["slug"] for x in [y for y in articles if y["slug"] != a["slug"]][:3])
    after = set()
    for a in articles:
        after.update(x["slug"] for x in pick(a, articles, n, today=today))
    holds = len(holdout_slugs(today))
    return (f"related: 記事間リンクで被リンク0の記事 {len(by_slug) - len(before)} → {len(by_slug) - len(after)}"
            f" / {len(by_slug)}本（比較中ページ{holds}本はリンク先から除外中）")


# ---------------------------------------------------------------- データページ

def _in_season(today, start, end):
    md = today.strftime("%m-%d")
    return start <= md <= end if start <= end else (md >= start or md <= end)


_text_cache = {}


def _texts(x):
    k = x["slug"]
    if k not in _text_cache or _text_cache[k][0] is not x:
        _text_cache[k] = (x, _norm(x.get("title")), _norm(x.get("description")))
    return _text_cache[k][1], _text_cache[k][2]


def _out_of_scope(x, scope):
    """別リーグ・別地域の語があり、このページ側の語が無い記事は出さない（題名、または題名＋説明文で判定）。"""
    title, desc = _texts(x)
    text = title + " " + desc
    return any((any(f in title for f in foreign) and own not in title)
               or (any(f in text for f in foreign) and own not in text) for own, foreign in scope)


def _hit(term, text):
    """term が text に含まれるか。「関西大学ラグビーAリーグ」のようなリーグ名の一部（大学名＋ラグビー＋部以外）は数えない。"""
    return re.search(re.escape(term) + r"(?!ラグビー(?!部))", text) is not None


def linked_slugs(html):
    """ページHTMLがすでに張っている記事リンクのslug集合（重複させないために使う）。"""
    return set(re.findall(r"articles/([A-Za-z0-9_-]+)/", html))


def for_data_page(kind, label, articles, n=4, *, news_key=None, scope=(), terms=(), exclude=(), today=None):
    """データページ末尾「関連する読みもの」の記事（最大n本）。

    kind: league / standings / schedule / match / team など（KIND_TERMS のキー）。
    label: ページの対象名（リーグ名・チーム名。複数なら配列）。題名に含まれる記事を優先する。
    news_key: そのリーグの速報記事を表すキー（news_re の key）。公開21日以内の最新があれば1本目にする。
    scope: [(このページの語, [別リーグ・別地域の語, ...]), ...]。別リーグの語だけが題名にある記事は出さない。
    terms: 題名・説明に含まれていれば加点する語（学年・大学名など）。
    exclude: すでにページにあるリンクのslug。
    """
    day = today_jst(today)
    hold = holdout_slugs(day)
    banned = set(exclude) | hold
    by_slug = {x["slug"]: x for x in articles}
    chosen = []

    def add(x):
        if x and x["slug"] not in banned and x["slug"] not in {c["slug"] for c in chosen}:
            chosen.append(x)

    # 1本目: そのリーグの速報記事（新しいもの）
    if news_key is not None:
        fresh = [x for x in articles
                 if (ni := news_info(x)) and ni[0] == news_key and 0 <= (day - ni[1]).days <= LEAGUE_NEWS_DAYS]
        if fresh:
            add(max(fresh, key=lambda x: (_date_of(x), x["slug"])))
    # 季節ものの定番ガイド（期間内）→ 通常の定番ガイド
    seasonal, regular = [], []
    for p in _cfg["pins"].get(kind, []):
        if isinstance(p, str):
            regular.append(p)
        elif _in_season(day, p[1], p[2]):
            seasonal.append(p[0])
    pinned = [by_slug[s] for s in seasonal + regular
              if s in by_slug and s not in banned and not _out_of_scope(by_slug[s], scope)]
    # 自動選定。ページの対象名（チーム名・学年など）が題名にある記事は、定番より先に出す
    kterms = _cfg["kind_terms"].get(kind, [])
    labels = [label] if isinstance(label, str) else list(label or [])
    labels = [t for t in labels if t]
    scored, specific = [], []
    for x in articles:
        if x.get("category") in _cfg["skip_categories"] or news_info(x) or _out_of_scope(x, scope):
            continue
        title, desc = _texts(x)
        kind_title = any(t in title for t in kterms)
        s_kind = sum(2 if t in title else (1 if t in desc else 0) for t in kterms)
        in_title = [t for t in [*labels, *terms] if t and _hit(t, title)]
        s_terms = sum(10 if _hit(t, title) else (4 if _hit(t, desc) else 0) for t in labels)             + sum(6 if _hit(t, title) else (2 if _hit(t, desc) else 0) for t in terms if t)
        if not kind_title and s_terms == 0:
            continue
        s_scope = sum(3 if own in title else (1 if own in desc else 0) for own, _ in scope)
        n_label = sum(1 for t in labels if _hit(t, title))
        row = (-n_label, -(s_kind + s_terms + s_scope), -_date_of(x).toordinal(), x["slug"], x)
        (specific if in_title else scored).append(row)
    scored.sort(key=lambda t: t[:4])
    specific.sort(key=lambda t: t[:4])
    specific = [r for r in specific if r[3] not in banned]
    for *_, x in specific[:2]:
        add(x)
    # 定番は1枠を自動選定のために残す
    rest = [r for r in specific[2:] + scored]
    room = max(0, n - len(chosen) - (1 if rest else 0))
    for x in pinned[:room]:
        add(x)
    for *_, x in sorted(rest, key=lambda t: t[:4]):
        if len(chosen) >= n:
            break
        add(x)
    return chosen[:n]
