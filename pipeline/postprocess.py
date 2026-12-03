# -*- coding: utf-8 -*-
"""生成済みサイト（site/**/*.html）の後処理と、記事の構造化データ（JSON-LD）の組み立て。

7つの部活メディアで同一のファイルを使う。サイト固有の値（サイトURL・サイト名など）は引数で渡す。
何度実行しても結果が変わらない（冪等）。

- run(site_dir, site_base=...)   : 内部リンク（<a href>）の末尾 index.html を「/」終わりに統一する
- article_jsonld(...)            : 記事ページ用の JSON-LD（Article + BreadcrumbList）の <script> を返す
- check_jsonld(site_dir)         : 各ページの JSON-LD が JSON として読めるか数える
"""
import json
import re
from pathlib import Path

# <a ...> / <option ...> の開始タグ（属性値の中の ">" を飛ばして閉じ括弧まで）
_TAG = re.compile(r"""<(a|option)\b(?:[^>"']|"[^"]*"|'[^']*')*>""", re.I)
_ATTR = re.compile(r"""(\s)(href|value|data-href|data-url|data-link)(\s*=\s*)("([^"]*)"|'([^']*)')""", re.I)
_META_REFRESH = re.compile(
    r"""(<meta\b[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["'][^"']*?url\s*=\s*)([^"'>]+)""", re.I)
# 変換しない範囲（スクリプト・スタイル・コメントの中身）
_SKIP = re.compile(r"(<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->)", re.I | re.S)


def clean_href(href, site_base=""):
    """内部リンクの末尾 index.html を「/」終わりに直す。外部URL・その他のscheme・ページ内リンクはそのまま返す。

    a/b/index.html -> a/b/ / ../index.html -> ../ / index.html -> ./ / index.html#x -> ./#x
    a/index.html?q=1#x -> a/?q=1#x / https://自サイト/a/index.html -> https://自サイト/a/
    """
    if not href:
        return href
    prefix = ""
    rest = href
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href) or href.startswith("//"):
        if site_base and href.startswith(site_base):
            prefix, rest = site_base, href[len(site_base):]
            if not prefix.endswith("/"):
                return href
            prefix = prefix[:-1]
            rest = "/" + rest
        else:
            return href
    m = re.match(r"^([^?#]*)(.*)$", rest, re.S)
    path, tail = m.group(1), m.group(2)
    if path == "index.html":
        path = "./"
    elif path.endswith("/index.html"):
        path = path[: -len("index.html")]
    else:
        return href
    return prefix + path + tail


def _fix_tags(segment, site_base, counter):
    def tag_sub(tm):
        tag = tm.group(0)
        is_option = tm.group(1).lower() == "option"

        def attr_sub(am):
            name = am.group(2).lower()
            if is_option and name != "value":
                return am.group(0)
            if not is_option and name == "value":
                return am.group(0)
            raw = am.group(5) if am.group(5) is not None else am.group(6)
            new = clean_href(raw, site_base)
            if new == raw:
                return am.group(0)
            counter[0] += 1
            q = '"' if am.group(5) is not None else "'"
            return f"{am.group(1)}{am.group(2)}{am.group(3)}{q}{new}{q}"

        return _ATTR.sub(attr_sub, tag)

    return _TAG.sub(tag_sub, segment)


def fix_html(html, site_base=""):
    """1ページ分のHTML文字列を処理して (新しいHTML, 書き換えた数) を返す。"""
    counter = [0]
    parts = _SKIP.split(html)
    for i in range(0, len(parts), 2):
        parts[i] = _fix_tags(parts[i], site_base, counter)
    out = "".join(parts)

    def refresh_sub(mm):
        new = clean_href(mm.group(2).strip(), site_base)
        if new != mm.group(2).strip():
            counter[0] += 1
        return mm.group(1) + new

    out = _META_REFRESH.sub(refresh_sub, out)
    return out, counter[0]


def run(site_dir, site_base=""):
    """site_dir 配下の全HTMLを後処理する。改行コードは変えない。書き換えた数を標準出力に1行出す。"""
    site_dir = Path(site_dir)
    files = changed = links = 0
    for f in sorted(site_dir.rglob("*.html")):
        with open(f, encoding="utf-8", newline="") as fh:
            html = fh.read()
        new, n = fix_html(html, site_base)
        files += 1
        if n:
            with open(f, "w", encoding="utf-8", newline="") as fh:
                fh.write(new)
            changed += 1
            links += n
    print(f"postprocess: {files} pages, {links} internal links rewritten in {changed} pages")
    return {"pages": files, "changed": changed, "links": links}


# ---------------------------------------------------------------- 構造化データ

def _safe_json(data):
    s = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026") \
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def article_jsonld(article, *, site_name, site_url, canonical, image=None,
                   index_name="読みもの", index_url=None, home_name="トップ"):
    """記事ページ用の JSON-LD <script>（Article + BreadcrumbList の @graph）を返す。

    article: title / description / date（任意で updated / modified / lastmod）を持つ辞書。
    image: og:image のURL。画像があるときだけ入れる。
    """
    title = article.get("title", "")
    published = article.get("date", "")
    modified = next((article[k] for k in ("updated", "modified", "lastmod", "updated_at") if article.get(k)), published)
    org = {"@type": "Organization", "name": site_name, "url": site_url}
    art = {
        "@type": "Article",
        "headline": title,
        "description": article.get("description", ""),
        "datePublished": published,
        "dateModified": modified,
        "author": org,
        "publisher": org,
        "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
    }
    if image:
        art["image"] = image
    crumbs = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": home_name, "item": site_url},
            {"@type": "ListItem", "position": 2, "name": index_name, "item": index_url or site_url + "articles/"},
            {"@type": "ListItem", "position": 3, "name": title, "item": canonical},
        ],
    }
    graph = {"@context": "https://schema.org", "@graph": [art, crumbs]}
    return f'<script type="application/ld+json">{_safe_json(graph)}</script>'


_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)


def check_jsonld(site_dir):
    """全ページのJSON-LDを数える。戻り値: (JSON-LDの数, 読めなかった数, 読めなかったファイル)。"""
    total = bad = 0
    bad_files = []
    for f in sorted(Path(site_dir).rglob("*.html")):
        for m in _LD.finditer(f.read_text(encoding="utf-8")):
            total += 1
            try:
                json.loads(m.group(1))
            except ValueError:
                bad += 1
                bad_files.append(str(f))
    return total, bad, bad_files
