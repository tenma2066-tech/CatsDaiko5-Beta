"""データの保存（SQLite）。管理サイトと常駐プロセスはこのファイルだけでやり取りする。"""
import json
import os
import sqlite3
import time
from contextlib import contextmanager

DATA_DIR = os.environ.get("XBOT_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"))
DB_PATH = os.path.join(DATA_DIR, "xbot.sqlite3")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
SHOT_DIR = os.path.join(DATA_DIR, "shots")
PROFILE_DIR = os.path.join(DATA_DIR, "profile")

DEFAULTS = {
    "paused": False,            # 一時停止
    "dry_run": True,            # 下書きモード（最初はオン：投稿・送信ボタンは押さない）
    "dm_enabled": False,        # DM自動返信（最初はオフ）
    "max_posts_day": 5,         # 1日の投稿数の上限
    "max_replies_hour": 10,     # 1時間の返信数の上限
    "dm_interval_min": 5,       # DMを確認する間隔（分）
    "reply_cooldown_hours": 24, # 同じ相手に続けて返信しない時間
    "dm_scan_limit": 10,        # 1回に確認する会話の数
    "login_until": 0,           # ログイン画面を出しておく期限（UNIX時刻）
    "vnc_password": "",
    "status": {},               # 常駐プロセスの状態（ログイン中か・最後の確認など）
    "request": "",              # 管理サイトからの依頼（check_login / snapshot / stop_login）
    "rules_changed": 0,         # 返信ルールを最後に変えた時刻
    "dm_accept_requests": True, # メッセージリクエストを自動で許可する
    "engine": "iphone",         # iphone = iPhone の Safari と同じ種類（WebKit） / pc = パソコンの Chrome（Chromium）
    "network": "warp",          # warp = Cloudflare WARP 経由（xbot だけ） / direct = サーバーから直接
    "ua": "",                   # iPhone で貼り付けたときのブラウザ名（同じものに合わせる）
    # --- Claude（Haiku）：ai.py（2026-12-06〜）
    "ai_reply": False,          # DM の返信を AI が書く（ルールの文は「必ず伝える内容」として渡す）
    "ai_posts_per_day": 0,      # 予約のあいだに AI が書くふつうの投稿の数（1日・0＝しない）
    "ai_hours": "9-23",         # AI の投稿をする時間帯（日本時間）
    "ai_persona": "",           # 人柄・口調（空なら ai.DEFAULT_PERSONA）
    "ai_topics": "",            # 話題の候補（空なら ai.DEFAULT_TOPICS）
    "ai_facts": "",             # お店の事実（空なら ai.DEFAULT_FACTS。ここに無いことは書かせない）
    "ai_plan": {},              # その日の AI 投稿の時刻 {"day", "times", "done"}
    "ai_usage": {},             # その日の AI の回数と原価 {"day", "n", "yen", "fail"}
    # --- 2026-12-07 のアップデート
    "ai_rewrite": True,         # 予約の宣伝文（くり返し）を、投稿のたびに AI が言い換える（値段・リンク・タグ・数字はそのまま）
    "mention_reply": True,      # メンション・リプライに AI が返事をする
    "mention_interval_min": 15, # メンションを見る間隔（分）
    "mention_max_hour": 6,      # 1時間に返す数の上限（メンション）
    "stats_every_h": 6,         # 自分の投稿の数字を集める間隔（時間）
    "learn_every_h": 24,        # 数字から学びをまとめる間隔（時間）
    "shadow_every_h": 6,        # シャドウバンの見張りの間隔（時間）
    "shadow_autopause": True,   # シャドウバンの疑いが強いとき、投稿（予約・お店の自動投稿）を自動で止める
    "post_hold": "",            # 投稿だけを止めている理由（空＝止めていない。DM・メンションの返事は続ける）
    "my_handle": "",            # 自分のユーザー名（@ なし）
    "invite_override": {},      # いまの招待 {"url", "until"}：送る直前に、文の中の Discord 招待をこれに差しかえる（お店のボットが切れていないか10分ごとに見て直す）
    "invite_check": {},         # いまの招待が使えるかを最後に見た結果 {"at", "ok"}
    "profile_invite": {},       # プロフィールのリンクを最後に見た結果 {"at", "code", "ok"}
    "ai_insights": "",          # いちばん新しい「学び」（言い換え・返事の参考にする）
    "shadow": {},               # シャドウバンの見張りの結果
    "auto_shop": {"news": True, "stock": True, "review": True, "pause": True, "coupon": True},   # お店の出来事を X にも投稿する（discord_free/xpromo.py）
}


def _init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, images TEXT NOT NULL DEFAULT '[]',
        at REAL NOT NULL, state TEXT NOT NULL DEFAULT 'scheduled', created REAL NOT NULL,
        done_at REAL, error TEXT, shot TEXT, tries INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, kind TEXT NOT NULL,
        keywords TEXT NOT NULL DEFAULT '', match TEXT NOT NULL DEFAULT 'any', reply TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1, priority INTEGER NOT NULL DEFAULT 100, created REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS replied (
        conv TEXT NOT NULL, msg_hash TEXT NOT NULL, rule_id INTEGER, at REAL NOT NULL, dry INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (conv, msg_hash));
    CREATE TABLE IF NOT EXISTS handoffs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, conv TEXT NOT NULL, msg_hash TEXT NOT NULL, who TEXT, rule_id INTEGER,
        snippet TEXT, at REAL NOT NULL, done INTEGER NOT NULL DEFAULT 0, UNIQUE (conv, msg_hash));
    CREATE TABLE IF NOT EXISTS mentions (
        id TEXT PRIMARY KEY, author TEXT, text TEXT, at REAL NOT NULL, action TEXT, reply TEXT, reason TEXT);
    CREATE TABLE IF NOT EXISTS post_stats (
        id TEXT PRIMARY KEY, text TEXT, posted REAL, views INTEGER, likes INTEGER, replies INTEGER, reposts INTEGER,
        bookmarks INTEGER, checked REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS insights (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, summary TEXT, tips TEXT, best_hours TEXT, n INTEGER);
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, level TEXT NOT NULL, kind TEXT NOT NULL, msg TEXT NOT NULL);
    """)
    for tbl, col in (("posts", "repeat TEXT"), ("posts", "parent INTEGER"), ("replied", "who TEXT"), ("posts", "source TEXT")):
        try:                                           # 定期投稿（repeat）・その実行記録（parent）・返信した相手（who）
            db.execute(f"ALTER TABLE {tbl} ADD COLUMN " + col)
        except sqlite3.OperationalError:
            pass


@contextmanager
def db():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        _init(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


def get(key):
    with db() as d:
        r = d.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
    return json.loads(r["v"]) if r else DEFAULTS.get(key)


def get_all():
    out = dict(DEFAULTS)
    with db() as d:
        for r in d.execute("SELECT k, v FROM settings"):
            out[r["k"]] = json.loads(r["v"])
    return out


def put(key, value):
    with db() as d:
        d.execute("INSERT INTO settings(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, json.dumps(value, ensure_ascii=False)))


def update_status(**kw):
    st = get("status") or {}
    st.update(kw)
    put("status", st)


def log(level, kind, msg):
    with db() as d:
        d.execute("INSERT INTO events(at, level, kind, msg) VALUES(?,?,?,?)", (time.time(), level, kind, str(msg)[:1000]))
        d.execute("DELETE FROM events WHERE id < (SELECT MAX(id) - 2000 FROM events)")
    print(f"[{level}] {kind}: {msg}", flush=True)   # journalctl でも見られる
