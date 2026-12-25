"""データの保存（SQLite）。常駐・お店のボット・Sala は、この台帳だけでやり取りする。表と列は足すだけ（ほかのプログラムも読むため、前からある列の意味は変えない）。"""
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
    "status": {},               # 常駐プロセスの状態（ログイン中か・最後の確認など）
    "login_until": 0, "vnc_password": "",      # VPS の管理画面（web.py）だけが読む
    "request": "",              # 古い形の頼みごと（1 つだけ）。いまは commands の表を使い、ここに入ったものは常駐が表へ移す
    "rules_changed": 0,         # 返信ルールを最後に変えた時刻
    "dm_full_auto": False,      # DM を全部自動で片づける（お金・トラブル・画像にも決まった案内を返し、人に回すのは片づかないものだけ）
    "dm_accept_requests": True, # メッセージリクエストを自動で許可する
    "engine": "iphone",         # いまは読まない（ブラウザは WebKit 1 つ）。前の版に戻したときのために残す
    "network": "direct",        # いまは読まない（直接つなぐだけ）。前の版に戻したときのために残す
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
    "mention_reply": False,     # メンション・リプライに AI が返事をする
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


SCHEMA = 2
COLUMNS = (("posts", "repeat TEXT"), ("posts", "parent INTEGER"), ("replied", "who TEXT"), ("posts", "source TEXT"),   # 定期（repeat）・その記録（parent）・返信した相手
           ("events", "n INTEGER NOT NULL DEFAULT 1"), ("events", "last REAL"),                                       # 同じ記録が続いた回数と、最後の時刻
           ("post_stats", "age_h REAL"), ("post_stats", "pinned INTEGER"),                                            # 出てから何時間で数えたか・固定の投稿か
           ("runs", "refused INTEGER NOT NULL DEFAULT 0"))                                                            # 押したあと、X が受けつけなかった
TABLES_V2 = """
    CREATE TABLE IF NOT EXISTS runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER NOT NULL, slot REAL NOT NULL, state TEXT NOT NULL,
        text TEXT NOT NULL DEFAULT '', images TEXT NOT NULL DEFAULT '[]', dry INTEGER NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0,
        next_at REAL, created REAL NOT NULL, submit_at REAL, tweet_id TEXT, done_at REAL, error TEXT, shot TEXT, child INTEGER,
        rep TEXT, src TEXT, looks INTEGER NOT NULL DEFAULT 0, absent INTEGER NOT NULL DEFAULT 0, until REAL,      -- 定期の決まり・もとの文のしるし・出たかを見た回数・無かった回数・人に聞く時刻
        refused INTEGER NOT NULL DEFAULT 0,
        UNIQUE (post_id, slot));
    CREATE INDEX IF NOT EXISTS runs_state ON runs(state, next_at);
    CREATE TABLE IF NOT EXISTS health (
        name TEXT PRIMARY KEY, state TEXT NOT NULL, why TEXT, since REAL, last_ok REAL, next_at REAL, fails INTEGER NOT NULL DEFAULT 0, detail TEXT);
    CREATE TABLE IF NOT EXISTS commands (
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, arg TEXT, who TEXT, at REAL NOT NULL, started REAL, done REAL,
        state TEXT NOT NULL DEFAULT 'waiting', result TEXT);
    CREATE TABLE IF NOT EXISTS dm_convs (
        conv TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT 'auto', who TEXT, last_key TEXT, last_at REAL, until REAL, updated REAL, sig TEXT);
    CREATE TABLE IF NOT EXISTS dm_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT, conv TEXT NOT NULL, msg_key TEXT NOT NULL, who TEXT, why TEXT, snippet TEXT, at REAL NOT NULL,
        done INTEGER NOT NULL DEFAULT 0, UNIQUE (conv, msg_key));
    CREATE TABLE IF NOT EXISTS dm_sent (conv TEXT NOT NULL, key TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (conv, key));
    CREATE TABLE IF NOT EXISTS ai_calls (at REAL NOT NULL, use TEXT NOT NULL, ok INTEGER NOT NULL, yen REAL NOT NULL DEFAULT 0, why TEXT);
"""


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
    for tbl, col in COLUMNS:
        try:
            db.execute(f"ALTER TABLE {tbl} ADD COLUMN " + col)
        except sqlite3.OperationalError:
            pass
    db.executescript(TABLES_V2)
    if db.execute("PRAGMA user_version").fetchone()[0] < SCHEMA:
        db.execute(f"PRAGMA user_version={SCHEMA}")


_ready = set()     # 表を確かめた台帳（開くたびに確かめない）


@contextmanager
def db(write_first=False):
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None if write_first else "")
    conn.row_factory = sqlite3.Row
    try:
        if DB_PATH not in _ready or not conn.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone():
            conn.execute("PRAGMA journal_mode=WAL")
            _init(conn)
            conn.commit()
            _ready.add(DB_PATH)
        if write_first:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        if conn.in_transaction:
            conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def tx():
    """読んでから書くまでを、ほかのプログラムに割りこませない（取り消しと投稿の取り合いなど）。"""
    return db(write_first=True)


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
    with tx() as d:      # 読んで足して書く：ほかと同時でも、片方の書いた分を消さない
        r = d.execute("SELECT v FROM settings WHERE k='status'").fetchone()
        st = (json.loads(r["v"]) if r else {}) or {}
        st.update(kw)
        d.execute("INSERT INTO settings(k, v) VALUES('status', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (json.dumps(st, ensure_ascii=False),))


KEEP_DAYS = {"info": 14, "warn": 90, "error": 90}
SAME_SEC = 6 * 3600      # 同じ記録が続いていても、行を作ってからこれだけたったら新しい行にする（また知らせるため）


def log(level, kind, msg):
    """記録を 1 つ残す。同じ種類で同じ記録が続いたら、行を増やさず回数を足す（2 つの失敗が交互に出ても、大事な記録を押し出さない）。
    要対応（handoff）はまとめない：文が同じでも別のお客さんのことがあり、まとめると知らせが届かない。"""
    now, msg = time.time(), str(msg)[:1000]
    with tx() as d:
        r = d.execute("SELECT id, level, msg, at FROM events WHERE kind=? ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
        if r and kind != "handoff" and (r["level"], r["msg"]) == (level, msg) and now - r["at"] < SAME_SEC:
            d.execute("UPDATE events SET n=n+1, last=? WHERE id=?", (now, r["id"]))
        else:
            d.execute("INSERT INTO events(at, level, kind, msg, last) VALUES(?,?,?,?,?)", (now, level, kind, msg, now))
        for lv, days in KEEP_DAYS.items():
            d.execute("DELETE FROM events WHERE level=? AND COALESCE(last, at)<?", (lv, now - days * 86400))
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))} [{level}] {kind}: {msg}", flush=True)
