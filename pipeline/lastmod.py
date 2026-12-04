# -*- coding: utf-8 -*-
"""sitemap.xml の lastmod を、ページの中身が変わった日にするための記録と判定。

7つの部活メディアで同一のファイルを使う。サイト固有の値（公開URL・記事の日付・追加の除外文言）は引数で渡す。

- fingerprint(html, extra_volatile=())   : ページの比べ方（中身が同じなら同じ文字列）
- article_date(frontmatter)              : 記事の更新日（updated > modified > lastmod > updated_at > date）
- read_sitemap_dates(path)               : 既存の sitemap.xml から {パス: 日付} を読む
- resolve(site_dir, paths, ...)          : {パス: 'YYYY-MM-DD'} を決めて記録を保存する
- resolve_with_stats(site_dir, paths, ...) : resolve と同じ。件数の集計も返す
- summary_line(stats)                    : 生成ログ用の1行

記録は {"version":1,"pages":{"<パス>":{"h":"<指紋16桁>","d":"YYYY-MM-DD"}}}。
"""
import hashlib
import json
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
VERSION = 1
FETCH_TIMEOUT = 10  # 公開中の記録を読むときの待ち秒数
ARTICLE_DATE_KEYS = ("updated", "modified", "lastmod", "updated_at", "date")
RELATED_HEADINGS = ("関連する読みもの", "あわせて読む", "読みもの")

# 実行のたびに変わる文言（日付・時刻）。数値や表は対象にしない。
VOLATILE_PATTERNS = (
    r"最終更新\s*\d{4}-\d{2}-\d{2}",
    r"\d{4}年\d{1,2}月\d{1,2}日 \d{1,2}:\d{2}\s*時点で掲載しています",
    r"確認日時\s*\d{4}年\d{1,2}月\d{1,2}日 \d{1,2}:\d{2}",
    r"\d{1,2}月\d{1,2}日時点、",
    r"（\d{1,2}月\d{1,2}日取得）",
    r"(?:情報更新|収録データ更新|更新)\s*[：:]?\s*\d{4}-\d{2}-\d{2}",
)

_TITLE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
_DESC = re.compile(r"""<meta\b[^>]*\bname\s*=\s*["']description["'][^>]*>""", re.I)
_CONTENT = re.compile(r"""\bcontent\s*=\s*("([^"]*)"|'([^']*)')""", re.I)
_MAIN = re.compile(r"<main\b[^>]*>(.*)</main>", re.I | re.S)
_DROP = re.compile(r"(<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->)", re.I | re.S)
_RELATED = re.compile(
    r"<section\b[^>]*>\s*(?:<div\b[^>]*>\s*)?<h2\b[^>]*>\s*(?:" + "|".join(map(re.escape, RELATED_HEADINGS))
    + r")\s*</h2>.*?</section>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def today_jst():
    return datetime.now(JST).date()


def _iso(d):
    return d.isoformat() if isinstance(d, (date, datetime)) else str(d)[:10]


def fingerprint(html, extra_volatile=()):
    """<title>・meta description・<main> の中の文字だけで比べる。属性・script・style・コメント・関連記事の枠は除く。"""
    parts = []
    m = _TITLE.search(html)
    if m:
        parts.append(m.group(1))
    m = _DESC.search(html)
    if m:
        c = _CONTENT.search(m.group(0))
        if c:
            parts.append(c.group(2) if c.group(2) is not None else c.group(3))
    m = _MAIN.search(html)
    if m:
        main = _DROP.sub("", m.group(1))
        main = _RELATED.sub("", main)
        parts.append(_TAG.sub(" ", main))
    text = "\n".join(parts)
    for pat in tuple(VOLATILE_PATTERNS) + tuple(extra_volatile):
        text = re.sub(pat, "", text)
    text = _SPACE.sub(" ", text).strip()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def article_date(fm, today=None):
    """記事の frontmatter（dict）から更新日を返す。無ければ None。今日より先の日付は今日にする。"""
    cap = _iso(today) if today else None
    for k in ARTICLE_DATE_KEYS:
        v = str(fm.get(k, "")).strip().strip("'\"")[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            return min(v, cap) if cap else v
    return None


def read_sitemap_dates(sitemap_path, site_base=""):
    """sitemap.xml の <loc>/<lastmod> から {パス: 日付} を返す。読めなければ空。"""
    try:
        xml = Path(sitemap_path).read_text(encoding="utf-8")
    except OSError:
        return {}
    out = {}
    for loc, lm in re.findall(r"<url><loc>([^<]+)</loc><lastmod>([^<]+)</lastmod></url>", xml):
        path = loc[len(site_base):] if site_base and loc.startswith(site_base) else re.sub(r"^https?://[^/]+/", "", loc)
        out[path] = lm.strip()
    return out


def _clean(pages):
    out = {}
    if isinstance(pages, dict):
        for k, v in pages.items():
            if (isinstance(v, dict) and isinstance(v.get("h"), str)
                    and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v.get("d", "")))):
                out[k] = {"h": v["h"], "d": v["d"]}
    return out


def load_state(path):
    try:
        return _clean(json.loads(Path(path).read_text(encoding="utf-8")).get("pages"))
    except (OSError, ValueError, AttributeError):
        return {}


def fetch_state(url, timeout=FETCH_TIMEOUT):
    """公開中の記録を読む。読めなければ空（例外にしない）。"""
    if not url:
        return {}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "lastmod-sync"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return _clean(json.loads(r.read().decode("utf-8")).get("pages"))
    except Exception as e:  # ネットワーク・JSON・文字コードのどれでも続行する
        print(f"[warn] lastmod: 公開中の記録を読めませんでした（{type(e).__name__}）。data/ の記録を使います")
        return {}


def merge_states(local, remote):
    """同じ指紋なら古いほうの日付、指紋が違えば日付が新しいほう（同じなら公開中のもの）を採る。"""
    out = dict(local)
    for p, r in remote.items():
        l = out.get(p)
        if l is None:
            out[p] = r
        elif l["h"] == r["h"]:
            out[p] = {"h": l["h"], "d": min(l["d"], r["d"])}
        elif r["d"] >= l["d"]:
            out[p] = r
    return out


def write_state(pages, *paths):
    lines = ",\n".join(
        f'{json.dumps(p, ensure_ascii=False)}:{json.dumps(pages[p], ensure_ascii=False, separators=(",", ":"), sort_keys=True)}'
        for p in sorted(pages))
    text = f'{{"version":{VERSION},"pages":{{\n{lines}\n}}}}\n'
    for path in paths:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def _page_file(site_dir, path):
    p = Path(site_dir) / path
    return p / "index.html" if (path == "" or path.endswith("/")) else p


def resolve_with_stats(site_dir, paths, *, state_path, today=None, fixed_dates=None, initial_dates=None,
                       baseline_url=None, extra_volatile=(), site_copy=True, fetch=None):
    """各ページの lastmod を決めて記録を保存する。(日付の辞書, 集計) を返す。

    fixed_dates   : {パス: 記事の更新日}。記事ページだけ渡す
    initial_dates : {パス: 日付}。記録がまったく無い最初の回のデータページの初期値（既存の sitemap の日付）
    baseline_url  : 公開中の lastmod.json の URL。先に読み、data の記録と合わせる
    """
    today = _iso(today) if today else today_jst().isoformat()
    fixed = fixed_dates or {}
    initial = initial_dates or {}
    state = load_state(state_path)
    remote = (fetch or fetch_state)(baseline_url) if baseline_url else {}
    prev = merge_states(state, remote)
    first_run = not prev

    paths = list(dict.fromkeys(paths))
    new_pages, dates = {}, {}
    kept = changed = fresh = 0
    for path in paths:
        f = _page_file(site_dir, path)
        try:
            h = fingerprint(f.read_text(encoding="utf-8"), extra_volatile)
        except OSError:
            h = ""
        fm = fixed.get(path)
        fm = min(fm, today) if fm else None
        old = prev.get(path)
        if old is None:
            d = fm or (initial.get(path) if first_run else None) or today
            d = min(d, today)
            fresh += 1
        elif old["h"] == h:
            d = old["d"]
            if fm and fm > d:
                d = fm
            kept += 1
        else:
            d = fm if (fm and fm > old["d"]) else today
            changed += 1
        if old is not None:
            d = max(d, old["d"])
        dates[path] = d
        new_pages[path] = {"h": h, "d": d}

    stats = {"kept": kept, "changed": changed, "new": fresh, "total": len(paths), "first_run": first_run}
    if not first_run and paths and changed > len(paths) / 2:
        print(f"::warning::lastmod: 更新が全体の半分を超えました（{changed}/{len(paths)}）。毎回変わる文言が増えた可能性があります")
    targets = [state_path]
    if site_copy:
        targets.append(Path(site_dir) / "lastmod.json")
    write_state(new_pages, *targets)
    return dates, stats


def resolve(site_dir, paths, **kw):
    return resolve_with_stats(site_dir, paths, **kw)[0]


def summary_line(stats):
    return f"lastmod: 据え置き {stats['kept']} / 更新 {stats['changed']} / 新規 {stats['new']}"
