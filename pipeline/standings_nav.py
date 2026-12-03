# -*- coding: utf-8 -*-
"""順位表ページ（/<リーグ>/standings/）の回遊ブロックを作る共通部品。5つの部活メディアで同じファイルを使う。

サイト固有のもの（試合データの形・URLの作り方・CVリンクのHTML）は持たない。
サイト側の generate_site.py が、自分のデータを下の「正規化した形」に直して渡し、HTML文字列を受け取る。
`pipeline/related.py` と同じ考え方で、このファイルはサイトごとに書き換えない。

# 正規化した形

チーム team（順位表の順に並べたリスト）::
    {"slug": str, "name": str, "url": str | None}
    url はチームページへのリンク先（そのページから見た相対パスでよい）。無ければ None（文字だけ）。

試合 match::
    {"date": "2026-12-06" | None,          # 日付未定は None
     "home": 〈ホームのslug〉, "away": 〈アウェーのslug〉,
     "home_score": int | None, "away_score": int | None,
     "winner": 〈勝者のslug〉 | None,        # 任意。同点でもタイブレークで決着したカードの印にだけ使う（無ければ同点は △）
     "status": "played" | "scheduled" | "void",
     "url": str | None,                    # 試合ページ。無ければ None（リンクにしない）
     "label": str | None}                  # void（中止・不戦勝など）のとき、マスに出す文字
    status の意味: played=実施済み（スコアあり）／scheduled=これから（日付が過ぎていても結果待ちなら scheduled）／
    void=結果もスコアも無く、予定としても数えない試合（中止・不戦勝・不戦敗など）。
    入替戦・順位決定戦など順位表の計算に入っていない試合は、呼ぶ側で取り除いてから渡す。

# 使い方（サイト側の組み込み）

    import standings_nav as sn
    # 1. 比較中ページ（holdout）なら新ブロックを出さない
    held = sn.in_holdout(f"/{code}/standings/", related.holdout())
    # 2. 順位表の直後に A→C→D→G の順で置く（B の大会案内は見出し・導入文のすぐ後で、サイト側の既存関数から）
    parts = sn.standings_blocks(blocks, today=today, schedule_url=f"{L}schedule/index.html",
                                leagues=other_leagues, entry_shukatsu=..., entry_sponsor=...)
    body += parts["hoshitori"] + parts["recent"] + parts["switch"] + parts["entry"]

引数の意味は各関数の docstring を参照。リンクにはすべて data-position を付ける。
CV（外部）リンクのHTMLだけはサイトの既存の cv_link() 等で作ったものを entry_* に渡す。
"""
import re
from datetime import date
from html import escape

POS_HOSHITORI = "standings_hoshitori"
POS_TOURNAMENT = "standings_tournament"
POS_RECENT = "standings_recent"
POS_SWITCH = "standings_league_switch"
POS_ENTRY_TEAM = "standings_entry_team"
POS_ENTRY_SHUKATSU = "standings_entry_shukatsu"
POS_ENTRY_SPONSOR = "standings_entry_sponsor"

LEGEND = "行の大学から見た結果：○ 勝ち / ● 負け / △ 引き分け。横にスクロールして全チームを確認できます。"
ENTRY_TEAMS_LEAD = "各チームのページでは、戦績とあわせて部ごとの案内を掲載しています。"


# ---------------------------------------------------------------- 共通

def norm_path(path):
    """'kansai-a/standings/index.html' や '/kansai-a/standings' を '/kansai-a/standings/' にそろえる。"""
    p = "/" + (path or "").strip().lstrip("/")
    p = re.sub(r"index\.html$", "", p)
    return p if p.endswith("/") else p + "/"


def in_holdout(path, holdout_paths):
    """比較中ページ（pipeline/holdout.json の paths）に path が入っているか。書き方（先頭・末尾の / や index.html）の違いは吸収する。"""
    return norm_path(path) in {norm_path(p) for p in (holdout_paths or ())}


def md(iso):
    """'2026-12-06' -> '12/6'。日付が無ければ '未定'。"""
    if not iso:
        return "未定"
    d = date.fromisoformat(iso)
    return f"{d.month}/{d.day}"


def _a(url, text, position, extra=""):
    """リンク。url が無ければ文字だけ（リンクにしない）。"""
    if not url:
        return text
    return f'<a href="{escape(url, quote=True)}" data-position="{position}"{extra}>{text}</a>'


def _score(a, b):
    return f"{a}–{b}"


def _mark(a, b):
    return "○" if a > b else "●" if a < b else "△"


def _date_key(m):
    return (m.get("date") is None, m.get("date") or "")


# ---------------------------------------------------------------- A 星取表

def _cell(row, col, matches):
    if row["slug"] == col["slug"]:
        return "―"
    ms = sorted((m for m in matches if {m["home"], m["away"]} == {row["slug"], col["slug"]}), key=_date_key)
    if not ms:
        return "未掲載"
    out = []
    for m in ms:
        if m["status"] == "played":
            mine, theirs = ((m["home_score"], m["away_score"]) if m["home"] == row["slug"]
                            else (m["away_score"], m["home_score"]))
            mark = _mark(mine, theirs)
            if mine == theirs and m.get("winner"):   # 任意: 同点でもタイブレークで決着したカード（アメフト）は勝者で印を付ける
                mark = "○" if m["winner"] == row["slug"] else "●"
            text = f"{mark} {_score(mine, theirs)}"
        elif m["status"] == "scheduled":
            text = md(m.get("date"))
        else:
            text = escape(m.get("label") or md(m.get("date")))
        out.append(_a(m.get("url"), text, POS_HOSHITORI))
    return "<br>".join(out)


def hoshitori_table(teams, matches):
    head = "".join(f'<th scope="col">{escape(t["name"])}</th>' for t in teams)
    rows = ""
    for r in teams:
        cells = "".join(f"<td>{_cell(r, c, matches)}</td>" for c in teams)
        rows += f'<tr><th scope="row">{_a(r.get("url"), escape(r["name"]), POS_HOSHITORI)}</th>{cells}</tr>'
    return ('<div class="tbl"><table class="hoshitori-table"><thead><tr><th scope="col">チーム / 対戦相手</th>'
            f'{head}</tr></thead><tbody>{rows}</tbody></table></div>')


def hoshitori_html(blocks, legend=LEGEND):
    """A 星取表。blocks = [{"name": ブロック名 or None, "teams": [team…順位表の順], "matches": [match…]}]。
    ブロックが2つ以上のときだけ h3 でブロック名を出す。チームが2つ未満のブロックは出さない。"""
    blocks = [b for b in blocks if len(b["teams"]) >= 2]
    if not blocks:
        return ""
    out = f'<section class="hoshitori"><h2>星取表</h2><p class="note">{escape(legend)}</p>'
    for b in blocks:
        if len(blocks) > 1 and b.get("name"):
            out += f'<h3>{escape(b["name"])}</h3>'
        out += hoshitori_table(b["teams"], b["matches"])
    return out + "</section>"


# ---------------------------------------------------------------- C 直近の結果と次の試合

def _line(m, names, played):
    h, a = names.get(m["home"], m["home"]), names.get(m["away"], m["away"])
    if played:
        text = f'{md(m.get("date"))} {escape(h)} {_score(m["home_score"], m["away_score"])} {escape(a)}'
    else:
        text = f'{md(m.get("date"))} {escape(h)} vs {escape(a)}'
    tag = f' <span class="cat">{escape(m["tag"])}</span>' if m.get("tag") else ""   # 任意: 部・ブロック名（複数ブロックのリーグで、サイト側が付ける）
    return f'<li>{_a(m.get("url"), text, POS_RECENT)}{tag}</li>'


def recent_html(teams, matches, today, schedule_url, limit=3):
    """C 直近の結果と次の試合。
    today: 'YYYY-MM-DD'。結果＝status played を日付の新しい順に limit 件。
    次の試合＝status scheduled で日付が today 以降（日付未定は最後）を近い順に limit 件。
    見出し: 両方あれば「直近の結果と次の試合」／結果があり scheduled が1件も無ければ「最終節の結果」／
    結果が無ければ「次の試合」／どちらも無ければ空。結果があり scheduled が日付超過・結果待ちだけのときは
    「直近の結果と次の試合」で結果だけ出す。"""
    names = {t["slug"]: t["name"] for t in teams}
    slugs = set(names)
    ms = [m for m in matches if m["home"] in slugs and m["away"] in slugs]
    played = sorted((m for m in ms if m["status"] == "played" and m.get("date")),
                    key=lambda m: m["date"], reverse=True)[:limit]
    scheduled_any = [m for m in ms if m["status"] == "scheduled"]
    nxt = sorted((m for m in scheduled_any if m.get("date") is None or m["date"] >= today), key=_date_key)[:limit]
    if not played and not nxt:
        return ""
    if played and not scheduled_any:
        title, sub = "最終節の結果", False
    elif played and nxt:
        title, sub = "直近の結果と次の試合", True
    elif played:
        title, sub = "直近の結果と次の試合", False
    else:
        title, sub = "次の試合", False
    out = f'<section class="standings-recent"><h2>{title}</h2>'
    if played:
        if sub:
            out += "<h3>結果</h3>"
        out += "<ul>" + "".join(_line(m, names, True) for m in played) + "</ul>"
    if nxt and title != "最終節の結果":
        if sub:
            out += "<h3>次の試合</h3>"
        out += "<ul>" + "".join(_line(m, names, False) for m in nxt) + "</ul>"
    out += f'<p class="more">{_a(schedule_url, "日程・結果をすべて見る →", POS_RECENT)}</p></section>'
    return out


# ---------------------------------------------------------------- D ほかのリーグの順位表

def league_switch_html(leagues):
    """D ほかのリーグの順位表。leagues = サイトのリーグ一覧の順の
    [{"label": リーグ名（野球は「東京六大学 2026年春季」の形）, "url": 順位表ページ, "family": 同系統を表す値, "self": 自分自身か}]。
    self を除き、自分と family が同じものを先頭に（一覧順は保つ）。残りが無ければ空。"""
    me = next((x for x in leagues if x.get("self")), None)
    rest = [x for x in leagues if not x.get("self")]
    if not rest:
        return ""
    if me is not None:
        rest = [x for x in rest if x.get("family") == me.get("family")] + \
               [x for x in rest if x.get("family") != me.get("family")]
    items = "".join(f'<li>{_a(x["url"], escape(x["label"]), POS_SWITCH)}</li>' for x in rest)
    return f'<section class="standings-switch"><h2>ほかのリーグの順位表</h2><ul class="team-list">{items}</ul></section>'


# ---------------------------------------------------------------- G 目的別の入口

def entry_html(teams, entry_shukatsu, entry_sponsor, top=3):
    """G 目的別の入口。
    entry_shukatsu / entry_sponsor: サイトの既存の就活相談の帯・協賛の行と同じ文言・リンク先で、サイト側が作ったHTML
    （外部リンクは既存の cv_link() 相当。utm_campaign は standings_entry、position は
    standings_entry_shukatsu / standings_entry_sponsor）。teams: 順位表の順。上位 top 件のチームページへのリンクを付ける。"""
    links = "、".join(_a(t.get("url"), escape(t["name"]), POS_ENTRY_TEAM) for t in teams[:top] if t.get("url"))
    line = f'<p class="standings-entry-teams">{escape(ENTRY_TEAMS_LEAD)}{links}</p>' if links else ""
    return ('<section class="sponsor standings-entry"><h2>このリーグの部活に関わる方へ</h2>'
            f'<div class="standings-entry-row"><p><strong>部員・マネージャーの方へ</strong></p>{entry_shukatsu}</div>'
            f'<div class="standings-entry-row"><p><strong>企業・OB・OGの方へ</strong></p>{entry_sponsor}</div>'
            f'{line}</section>')


# ---------------------------------------------------------------- まとめ

def standings_blocks(blocks, *, today, schedule_url, leagues, entry_shukatsu, entry_sponsor, legend=LEGEND):
    """A・C・D・G をまとめて作る。戻り値 {"hoshitori","recent","switch","entry"}（HTML文字列）。
    blocks は hoshitori_html と同じ。C は全ブロックの試合・チームをまとめて使う。"""
    teams = [t for b in blocks for t in b["teams"]]
    matches = [m for b in blocks for m in b["matches"]]
    return {
        "hoshitori": hoshitori_html(blocks, legend),
        "recent": recent_html(teams, matches, today, schedule_url),
        "switch": league_switch_html(leagues),
        "entry": entry_html(teams, entry_shukatsu, entry_sponsor),
    }


# サイト内リンクのクリック計測。data-position を持つ <a> のうち、onclick で個別に送信していないもの
# （＝サイト内リンク）のクリックを GA4 の nav_click イベントとして送る。全ページ共通のスクリプトの直後に置く。
NAV_CLICK_SCRIPT = """<script>
(function () {
  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest ? e.target.closest('a[data-position]') : null;
    if (!a || a.hasAttribute('onclick')) { return; }
    window.gtag && gtag('event', 'nav_click', {
      position: a.dataset.position,
      page_type: document.body.dataset.pageType,
      link_url: a.getAttribute('href')
    });
  }, true);
})();
</script>"""
