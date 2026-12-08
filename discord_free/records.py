"""代行実績（星と感想）：VPS の公開実績の取り込み・Discord での感想の受け付け・実績パネルの文章。

- 保存先はお店と同じ台帳の reviews テーブル（paypay_gateway）。Discord で書かれた感想の order_id は "dc:<ジョブID/注文ID>"、
  VPS から写したものは "vps:<VPSのid>"（どちらも1件につき1回だけ）。
- 感想の検査はウェブ（/api/reviews）と同じ：文字数・同じ文字のくり返し・汚い言葉／宣伝／連絡先（review_filter）・AI の確認
  （review_ai。鍵が無ければ省略）。
"""
from __future__ import annotations

import datetime
import json
import urllib.request
from zoneinfo import ZoneInfo

import paypay_gateway as G

JST = ZoneInfo("Asia/Tokyo")
SHOP_KEYS = {"にゃんこ代行": "nyanko", "ツムツム代行": "tsum", "ぷにぷに代行": "puni"}
LABELS = {"nyanko": "🐱 にゃんこ", "tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに", "ai": "🤖 AI相談",
          "psp": "⚾ プロスピ", "vend": "💻 ソスコ",   # psp・vend は 2026-12-06 から（プロスピ代行・リセマラ垢／ソースコード自販機）
          "boku": "👹 ボク殺3", "proseka": "🎵 プロセカ"}                        # boku は 2026-12-08 から（ボク殺3代行）


def stars(n: int) -> str:
    n = max(0, min(5, int(n or 0)))
    return "★" * n + "☆" * (5 - n)


def _fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "tnshop-discord/1"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def import_from(base_url: str, fetch=_fetch_json) -> tuple[int, int]:
    """VPS の公開実績（/api/reviews）を全部読み、古い順に入れる。戻り値 (追加した数, 読んだ数)。2回目以降は増えた分だけ入る。"""
    rows, before = [], None
    for _ in range(100):   # 1ページ20件・最大2000件
        d = fetch(base_url.rstrip("/") + "/api/reviews" + (f"?before={before}" if before else ""))
        page = d.get("reviews") or []
        rows += page
        if not d.get("more") or not page:
            break
        before = min(int(r["id"]) for r in page)
    added = 0
    with G._ledger() as db:
        G._review_table(db)
        for r in sorted(rows, key=lambda r: int(r["id"])):   # 古い順に入れる（台帳の id も時刻順になる）
            try:
                created = datetime.datetime.strptime(str(r["date"]), "%Y/%m/%d %H:%M").replace(tzinfo=JST).timestamp()
            except (KeyError, ValueError):
                continue
            shop = SHOP_KEYS.get(str(r.get("shop")), "nyanko")
            cur = db.execute("INSERT OR IGNORE INTO reviews(order_id, created, shop, stars, body) VALUES(?,?,?,?,?)",
                             (f"vps:{int(r['id'])}", created, shop, int(r["stars"]), str(r.get("text") or "")[:1000]))
            added += cur.rowcount
    return added, len(rows)


def check(A, star: int, text: str) -> tuple[bool, str, str]:
    """ウェブと同じ検査。戻り値 (よいか, 理由の文, 整えた本文)。A はお店の本体（app）。"""
    import review_ai
    import review_filter
    import site_config
    if type(star) is not int or not 1 <= star <= 5:
        return False, "星は 1〜5 の数字で入れてください。", ""
    body = A._clean_review_text(text)
    low, high = site_config.REVIEW_MIN_CHARS, site_config.REVIEW_MAX_CHARS
    if len(body) < low:
        return False, f"感想は{low}文字以上でお願いします（いま {len(body)} 文字）。", body
    if len(body) > high:
        return False, f"感想は{high}文字までにしてください。", body
    if len(set(body)) < 5:
        return False, "同じ文字のくり返しではなく、感想を書いてください。", body
    fine, _why, message = review_filter.check(body, A.review_extra_words())
    if not fine:
        return False, message, body
    verdict, message = review_ai.judge(body, star)
    if verdict not in (None, "ok"):   # "ok"＝載せてよい・None＝判断できなかった（どちらも通す。Web の /api/reviews と同じ）
        return False, message or "この内容では載せられません。言葉を変えて、もう一度お書きください。", body
    return True, "", body


def add(key: str, shop: str, star: int, body: str) -> bool:
    return G.review_add(key, shop if shop in LABELS else "nyanko", int(star), body)


def has(key: str) -> bool:
    """その注文の感想がもうあるか（非表示にしたものも含む）。"""
    with G._ledger() as db:
        G._review_table(db)
        return db.execute("SELECT 1 FROM reviews WHERE order_id=?", (key,)).fetchone() is not None


def _when(ts) -> str:
    return datetime.datetime.fromtimestamp(float(ts), JST).strftime("%Y/%m/%d %H:%M")


def panel_text(latest: int = 5) -> str:
    """実績パネルの文章（2000文字に収める）。"""
    all_ = G.review_stats()
    if not all_["count"]:
        return "## ⭐ 代行実績\nまだ評価はありません。ご利用いただいた方の感想がここに載ります。"
    per = "・".join(f"{LABELS[k]} {G.review_stats(k)['count']}件" for k in LABELS)
    lines = [f"## ⭐ 代行実績\n**{stars(round(all_['average']))} {all_['average']}**（評価 {all_['count']:,}件）\n{per}\n",
             "**最近の感想**"]
    for r in G.review_list(latest):
        text = str(r["body"]).replace("\n", " ")
        lines.append(f"{stars(r['stars'])}　{LABELS.get(r['shop'], '')}｜{_when(r['created'])}\n> {text[:90]}{'…' if len(text) > 90 else ''}")
    lines.append("\n「📜 もっと見る」で最新20件を表示します。感想は、ご利用いただいた方に書いていただいたものです。")
    return "\n".join(lines)[:1990]


def more_text(limit: int = 20) -> str:
    out = []
    for r in G.review_list(limit):
        text = str(r["body"]).replace("\n", " ")
        out.append(f"{stars(r['stars'])}　{LABELS.get(r['shop'], '')}｜{_when(r['created'])}\n{text[:150]}{'…' if len(text) > 150 else ''}")
    return ("\n\n".join(out) or "まだ評価はありません。")[:4000]


# ---------------------------------------------------------------- 見やすい表示（埋め込み）用のデータ
def summary() -> dict:
    """全体と部門ごとの件数・平均・星ごとの件数。"""
    all_ = G.review_stats()
    all_["per"] = {k: G.review_stats(k) for k in LABELS}
    return all_


def recent(limit: int = 5, shop: str | None = None) -> list[dict]:
    """新しい順の感想（表示用に整えたもの。注文番号は含まない）。"""
    out = []
    for r in G.review_list(limit, shop=shop):
        out.append({"stars": int(r["stars"]), "shop": r["shop"], "when": _when(r["created"]),
                    "text": " ".join(str(r["body"]).split())})
    return out


# パネルの「最近の感想」は部門ごとに数件ずつ出す。全部門まとめて新しい順だと、件数の多いにゃんこだけで埋まり、
# ツムツム・ぷにぷにが出てこなかったため（2026-12-01）。感想が無い部門は飛ばす。
RECENT_PER = {"nyanko": 2, "tsum": 2, "puni": 1, "ai": 1, "psp": 1, "vend": 1, "boku": 1, "proseka": 1}


def recent_mixed(per: dict | None = None) -> list[dict]:
    """部門ごとの最新を数件ずつ集めて、新しい順に並べる。"""
    out = []
    for shop, n in (per or RECENT_PER).items():
        out += recent(n, shop)
    return sorted(out, key=lambda r: r["when"], reverse=True)


def bars(dist: dict, width: int = 14) -> str:
    """★ごとの件数の棒グラフ（等幅で揃える）。"""
    top = max(dist.values()) or 1
    lines = []
    for star in range(5, 0, -1):
        n = int(dist.get(star, 0))
        fill = max(1, round(width * n / top)) if n else 0   # 少なくても1件あれば1マスは出す（0件と見分けがつくように）
        lines.append(f"★{star} {'█' * fill}{'░' * (width - fill)} {n:>4,}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 実績チャンネルへの1件ずつの投稿（2026-12-06）
# だれが・何を頼んだかは reviews テーブルに入れず、別の review_meta に持つ（reviews は VPS の公開 API と同じ形のまま）。
# item（何を頼んだか）は、ボタンを出すとき（受け渡しのとき）に控える：プロスピは完了で引き継ぎ情報を消すため、あとから分からない。
ANON = "匿名"
NAME_MAX = 40


def _meta_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS review_meta (order_id TEXT PRIMARY KEY, uid INTEGER NOT NULL DEFAULT 0,
                  name TEXT NOT NULL DEFAULT '', item TEXT NOT NULL DEFAULT '', posted INTEGER NOT NULL DEFAULT 0)""")


def note_item(key: str, item: str) -> None:
    """その注文で「何を頼んだか」を控える（感想より前。あとで書かれたら使う）。"""
    item = " ".join(str(item or "").split())[:120]
    if not item:
        return
    with G._ledger() as db:
        _meta_table(db)
        db.execute("INSERT INTO review_meta(order_id, item) VALUES(?,?) ON CONFLICT(order_id) DO UPDATE SET item=excluded.item",
                   (key, item))


def set_author(key: str, uid: int, name: str, item: str = "") -> None:
    """感想を書いた人（表示する名前）。item は控えが無いときだけ入れる。"""
    name = " ".join(str(name or "").split())[:NAME_MAX]
    item = " ".join(str(item or "").split())[:120]
    with G._ledger() as db:
        _meta_table(db)
        db.execute("""INSERT INTO review_meta(order_id, uid, name, item) VALUES(?,?,?,?) ON CONFLICT(order_id) DO UPDATE SET
                      uid=excluded.uid, name=excluded.name, item=CASE WHEN review_meta.item='' THEN excluded.item ELSE review_meta.item END""",
                   (key, int(uid or 0), name, item))


def meta(key: str) -> dict:
    with G._ledger() as db:
        _meta_table(db)
        r = db.execute("SELECT uid, name, item, posted FROM review_meta WHERE order_id=?", (key,)).fetchone()
    return {"uid": int(r["uid"]), "name": r["name"], "item": r["item"], "posted": int(r["posted"])} if r else \
        {"uid": 0, "name": "", "item": "", "posted": 0}


def mark_posted(key: str, message_id: int) -> None:
    with G._ledger() as db:
        _meta_table(db)
        db.execute("UPDATE review_meta SET posted=? WHERE order_id=?", (int(message_id), key))


def get(key: str) -> dict | None:
    """その注文の感想（表示用）。無い・非表示なら None。"""
    with G._ledger() as db:
        G._review_table(db)
        r = db.execute("SELECT id, created, shop, stars, body FROM reviews WHERE order_id=? AND hidden=0", (key,)).fetchone()
    if r is None:
        return None
    return {"id": int(r["id"]), "stars": int(r["stars"]), "shop": r["shop"], "when": _when(r["created"]),
            "text": " ".join(str(r["body"]).split())}


def clean_item(summary: str) -> str:
    """注文の要約から、お客さんに見せない印（管理者・無料など）を外す。"""
    s = " ".join(str(summary or "").split())
    for tag in ("【管理者・無料】",):
        s = s.replace(tag, "")
    return s.strip()[:120]
