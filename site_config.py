"""お店ごとに変わる設定（店名・問い合わせ先など）を1か所にまとめたもの。

画面（templates/*.html）と Q&A（qa_bot.py）は、ここの値だけを使う。環境変数で上書きできるので、
別の人がこの仕組みを使うときは、コードを書き換えずに .env を変えるだけでよい（docs/SETUP.md）。
販売用のソース一式（source_pack.py）には、このファイルの「持ち主の既定値」を空にしたものを入れる。
"""
from __future__ import annotations

import os
import re


def _env(name: str, default: str) -> str:
    """環境変数の値。未設定・空のときは既定値（docker-compose が空のまま渡してきても既定値になる）。"""
    return (os.environ.get(name) or "").strip() or default


# 店名（画面のタイトル・フッター・Q&A の名乗り）
SHOP_NAME = _env("SHOP_NAME", "TN SHOP") or "SHOP"
# 問い合わせ先の X（旧Twitter）のID。@ は付けても付けなくてもよい。空なら問い合わせ先を出さない。
SHOP_X_ID = re.sub(r"[^A-Za-z0-9_]", "", _env("SHOP_X_ID", "paysms1212"))[:15]
# Google Search Console の所有確認（<meta name="google-site-verification">）。空なら出さない。
GOOGLE_SITE_VERIFICATION = re.sub(r"[^A-Za-z0-9_-]", "", _env(
    "GOOGLE_SITE_VERIFICATION", "HOaFZOzV5t4jyEXdAr2bMg6f2OVwvdpedlAosg1FXT0"))[:100]
# アプリ内の実績を始める前に、感想を集めていた X のポストのID。「今までの実績を見る」のリンク先になる。空なら出さない。
REVIEW_POST_ID = re.sub(r"\D", "", _env("REVIEW_POST_ID", "2119246650996932810"))[:25]


# お店の移転のお知らせ（全ページの上の帯＋開いたときのポップアップ）。MOVED_URL を「off」にすると出さない。
# URL は https のものだけ使う（それ以外は出さない）。文字はエスケープして出す。
MOVED_URL = "" if _env("MOVED_URL", "") == "off" else _env("MOVED_URL", "https://discord.gg/7tqPkBMMCc")
MOVED_TITLE = _env("MOVED_TITLE", "Discordに移行しました！！")
MOVED_BODY = _env("MOVED_BODY", "これからは Discord でご注文を受け付けます。\n1日1回、100円以内の注文は無料です！")
MOVED_BUTTON = _env("MOVED_BUTTON", "Discordに参加する")
# お店を閉じる（1）。新しい注文・支払いを受けず、お店のページは移転のお知らせだけになる。
# 支払い済みの注文の処理・管理画面・ミニゲームは動いたまま。既定は 0（営業）。VPS は docker-compose で 1 にしている。
SHOP_CLOSED = _env("SHOP_CLOSED", "0") == "1"

# 実績（完了後に星と感想を書いてもらう）を使うか。0 にすると、入力のお願いも /reviews も出さない。
REVIEWS_ENABLED = _env("REVIEWS_ENABLED", "1") != "0"
# ミニゲーム「ダイナマイト野球」（別コンテナの dya-proxy を Caddy が /dya/ に回す。deploy/vps/）。
# サーバーに dya-proxy と暗証番号がそろったときだけ remote-setup.sh が DYA_ENABLED=1 にする。0 ならトップにカードを出さない。
DYA_ENABLED = _env("DYA_ENABLED", "0") == "1"
DYA_PATH = "/dya/"
# ミニゲーム「UltraOSERO」（別コンテナの osero を Caddy が /osero/ に回す。deploy/vps/）。
# サーバーにソース（osero/server.js）があるとき remote-setup.sh が OSERO_ENABLED=1 にする。0 ならカードを出さない。
OSERO_ENABLED = _env("OSERO_ENABLED", "0") == "1"
OSERO_PATH = "/osero/"
# ミニゲーム「彩狩」（別コンテナの hunt を Caddy が /hunt/ に回す。deploy/vps/）。
# サーバーにソース（hunt/server.js）があるとき remote-setup.sh が HUNT_ENABLED=1 にする。0 ならカードを出さない。
HUNT_ENABLED = _env("HUNT_ENABLED", "0") == "1"
HUNT_PATH = "/hunt/"
# ミニゲーム「チンチロ」（chinchiro/index.html をお店のアプリがそのまま返す。通信なし）。0 ならカードも画面も出さない。
CHINCHIRO_ENABLED = _env("CHINCHIRO_ENABLED", "1") != "0"
CHINCHIRO_PATH = "/chinchiro/"

REVIEW_MIN_CHARS = 20            # 感想の最小文字数
REVIEW_MAX_CHARS = 400


def past_reviews_url() -> str:
    """アプリ内の実績を始める前の実績（X のポスト）へのリンク。REVIEW_POST_ID が空なら出さない。"""
    return f"https://x.com/{SHOP_X_ID or 'i'}/status/{REVIEW_POST_ID}" if REVIEW_POST_ID else ""


def contact_text() -> str:
    """文章の中で使う問い合わせ先（例：「X @paysms1212」）。未設定なら「お店」。"""
    return f"X @{SHOP_X_ID}" if SHOP_X_ID else "お店"


def contact_url() -> str:
    return f"https://x.com/{SHOP_X_ID}" if SHOP_X_ID else ""


_STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def flow_images() -> dict:
    """「ご利用の流れ」の図解があるか（static/flow.jpg・tsum-flow.jpg）。
    図には店名や問い合わせ先が描き込まれるので、お店ごとに作って置く。無ければその欄は出さない。"""
    return {"nyanko": os.path.isfile(os.path.join(_STATIC, "flow.jpg")),
            "tsum": os.path.isfile(os.path.join(_STATIC, "tsum-flow.jpg"))}


def og_images() -> dict:
    """リンクを貼ったときに出る画像（にゃんこ・ツムツム）。お店用の ogp-*.jpg（1200×630・店名入り）があればそれ、
    無ければ店名の入っていないゲームの絵（game-*.jpg）を使う。"""
    out = {}
    for name in ("nyanko", "tsum"):
        if os.path.isfile(os.path.join(_STATIC, f"ogp-{name}.jpg")):
            out[name] = {"src": f"/static/ogp-{name}.jpg?v=1", "w": 1200, "h": 630}
        else:
            out[name] = {"src": f"/static/game-{name}.jpg?v=1", "w": 1024, "h": 512}
    return out


def template_context() -> dict:
    """すべての画面に渡す値。"""
    return {"shop_name": SHOP_NAME, "shop_x": SHOP_X_ID, "contact": contact_text(), "contact_url": contact_url(),
            "google_verification": GOOGLE_SITE_VERIFICATION, "review_post_id": REVIEW_POST_ID,
            "flow_images": flow_images(), "og": og_images(),
            "reviews_on": REVIEWS_ENABLED, "dya_enabled": DYA_ENABLED, "dya_path": DYA_PATH,
            "osero_enabled": OSERO_ENABLED, "osero_path": OSERO_PATH,
            "hunt_enabled": HUNT_ENABLED, "hunt_path": HUNT_PATH, "chinchiro_enabled": CHINCHIRO_ENABLED, "chinchiro_path": CHINCHIRO_PATH, "past_reviews_url": past_reviews_url(),
            "review_min": REVIEW_MIN_CHARS, "review_max": REVIEW_MAX_CHARS}
