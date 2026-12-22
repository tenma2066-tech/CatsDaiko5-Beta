"""🐦 X 自動化（xbot）を Mac で動かす（2026-12-06〜。それまでは VPS）。

- プログラムはこのリポジトリの xbot/（予約投稿・DM 自動返信。X の API は使わずブラウザを自動操作）。
- データは ~/catsdaiko-host/xbot/data（予約・ルール・記録の SQLite・画像・ブラウザのログイン情報。700）。
- 常駐（xbot.worker）は Discord のボットが子プロセスとして起動・見張る（設定 `xbot_on`）。同じデータで2つ動かないよう、
  常駐側がロックを持つ（worker.single_instance）。ボットが再起動しても、常駐が生きていればそのまま使う。
- 操作は管理パネル「🐦 X自動化」（admin.py の XAdminView）から。ここは画面を持たない中身だけ（テストしやすいように）。
- VPS からの移行：VPS で予約・ルール・記録・画像・Cookie をまとめて Mac の公開鍵で暗号化（xbot/deploy/export.sh）→
  Actions の成果物を Mac で受け取り `python -m discord_free.xbotmac import <フォルダ>` で取り込む。
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
XBOT_DIR = ROOT / "xbot"
HOST = Path(os.environ.get("TNSHOP_HOST_DIR") or (Path.home() / "catsdaiko-host"))
DATA = Path(os.environ.get("XBOT_MAC_DATA") or (HOST / "xbot" / "data"))
LOG_FILE = HOST / "logs" / "xbot.log"
KEY_FILE = HOST / "xbot-migrate" / "priv.pem"
PKG = "xbotpkg"   # リポジトリ直下の xbot/ フォルダと名前がぶつからないように、別の名前で読み込む

TOGGLES = {   # 管理パネルで切り替えられるもの（store の設定名 → (オンの言葉, オフの言葉)）
    "paused": ("⏸ 一時停止中", "▶️ 動いている"),
    "dry_run": ("📝 下書きモード（投稿・送信しない）", "🚀 本番モード"),
    "dm_enabled": ("💬 DM自動返信 オン", "💬 DM自動返信 オフ"),
    "dm_accept_requests": ("📨 リクエストを自動で許可", "📨 リクエストは許可しない"),
    "ai_reply": ("🤖 AI返信 オン（Haiku が返事を書く）", "🤖 AI返信 オフ（ルールの文をそのまま）"),
    "ai_rewrite": ("✍️ 宣伝文の言い換え オン", "✍️ 宣伝文の言い換え オフ（同じ文のまま）"),
    "mention_reply": ("💬 リプライ・メンションに返事 オン", "💬 リプライ・メンションに返事 オフ"),
    "shadow_autopause": ("🕵️ シャドウバンの疑いで投稿を自動停止 オン", "🕵️ シャドウバンの疑いでも止めない（知らせるだけ）"),
}
REQUESTS = ("check_dm", "check_login", "snapshot", "check_mentions", "shadow_check", "collect_stats", "learn", "check_profile")
IMG_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp")
MAX_IMAGES = 4
IMG_MAX = 5 * 1024 * 1024
EDITABLE = ("scheduled", "canceled", "failed", "dry")
STATE_JA = {"scheduled": "⏳ 予約中", "posting": "📤 投稿中", "posted": "✅ 投稿済み", "dry": "📝 下書きで確認",
            "failed": "⚠️ 失敗", "canceled": "⛔ 取り消し"}


# ---------------------------------------------------------------- xbot の部品を読み込む
def load(name: str):
    """xbot/xbot の部品（store・logic・cookies・worker・browser）。データの場所は DATA にそろえる。"""
    if PKG not in sys.modules:
        os.environ.setdefault("XBOT_DATA_DIR", str(DATA))
        spec = importlib.util.spec_from_file_location(PKG, XBOT_DIR / "xbot" / "__init__.py",
                                                      submodule_search_locations=[str(XBOT_DIR / "xbot")])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[PKG] = mod
        spec.loader.exec_module(mod)
    m = importlib.import_module(f"{PKG}.{name}")
    if name == "store":
        use_dir(m, Path(os.environ.get("XBOT_DATA_DIR") or DATA))
    return m


def use_dir(store, path: Path) -> None:
    store.DATA_DIR = str(path)
    store.DB_PATH = os.path.join(store.DATA_DIR, "xbot.sqlite3")
    store.UPLOAD_DIR = os.path.join(store.DATA_DIR, "uploads")
    store.SHOT_DIR = os.path.join(store.DATA_DIR, "shots")
    store.PROFILE_DIR = os.path.join(store.DATA_DIR, "profile")


def data_dir() -> Path:
    return Path(load("store").DATA_DIR)


def installed() -> bool:
    """データ（予約などの台帳）があるか。移行前・初めては False。"""
    return (data_dir() / "xbot.sqlite3").exists()


# ---------------------------------------------------------------- 常駐の起動・見張り
def worker_pid() -> int | None:
    """動いている常駐の番号（ロックを持っている＝動いている）。動いていなければ None。"""
    import fcntl
    path = data_dir() / "worker.lock"
    if not path.exists():
        return None
    with open(path, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.seek(0)
            txt = f.read().strip()
            return int(txt) if txt.isdigit() else -1
        fcntl.flock(f, fcntl.LOCK_UN)
    return None


def start_worker() -> int:
    """常駐を起動する（もう動いていれば、その番号を返すだけ）。ボットとは別のプロセスグループ（ボットの再起動で巻き込まない）。"""
    pid = worker_pid()
    if pid:
        return pid
    d = data_dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "PLAYWRIGHT_BROWSERS_PATH", "XBOT_LOGIN_PORT",
                                                  "ANTHROPIC_API_KEY", "ANTHROPIC_WORKSPACE_ID", "AI_USD_JPY", "XBOT_AI_MODEL")}   # AI（Haiku）の鍵も渡す
    env.update({"XBOT_DATA_DIR": str(d), "PYTHONPATH": str(XBOT_DIR), "PYTHONUNBUFFERED": "1", "LANG": env.get("LANG") or "ja_JP.UTF-8"})
    log = open(LOG_FILE, "ab")   # 子プロセスに渡す（渡したら閉じる）
    p = subprocess.Popen([sys.executable, "-m", "xbot.worker"], cwd=str(XBOT_DIR), env=env, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    log.close()
    return p.pid


def stop_worker(wait: float = 90) -> bool:
    """常駐を止める（投稿の途中なら、区切りまで待つ）。止まったら True。"""
    pid = worker_pid()
    if not pid or pid < 0:
        return pid is None
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    end = time.time() + wait
    while time.time() < end:
        if not worker_pid():
            return True
        time.sleep(1)
    return False


# ---------------------------------------------------------------- 状態
def settings() -> dict:
    return load("store").get_all()


def set_flag(key: str, on: bool) -> None:
    if key not in TOGGLES:
        raise ValueError("切り替えられない設定です。")
    load("store").put(key, bool(on))


def request(op: str) -> None:
    """常駐への依頼（DM を今すぐ確認・ログイン確認・画面の記録）。常駐が20秒以内に拾う。"""
    if op not in REQUESTS:
        raise ValueError("その依頼はできません。")
    load("store").put("request", op)


def _q(sql: str, args=()) -> list[dict]:
    with load("store").db() as d:
        return [dict(r) for r in d.execute(sql, args)]


def summary() -> dict:
    s = settings()
    st = s.get("status") or {}
    upcoming = _q("SELECT id, text, images, at, repeat, source FROM posts WHERE state='scheduled' ORDER BY at, id LIMIT 5")
    n = _q("SELECT COUNT(*) AS n FROM posts WHERE state='scheduled'")[0]["n"]
    open_h = _q("SELECT COUNT(*) AS n FROM handoffs WHERE done=0")[0]["n"]
    rules = _q("SELECT COUNT(*) AS n, SUM(enabled) AS on_ FROM rules")[0]
    return {"settings": s, "status": st, "upcoming": upcoming, "scheduled": n, "handoffs": open_h,
            "rules": int(rules["n"] or 0), "rules_on": int(rules["on_"] or 0), "pid": worker_pid()}


def _ago(ts) -> str:
    if not ts:
        return "—"
    sec = max(0, int(time.time() - float(ts)))
    return f"{sec}秒前" if sec < 90 else f"{sec // 60}分前" if sec < 5400 else f"{sec // 3600}時間前" if sec < 172800 else f"{sec // 86400}日前"


def one_line(text: str, n: int = 40) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[:n] + "…"


def panel_text(on: bool) -> str:
    """管理パネル「🐦 X自動化」の中身（Discord のメッセージ1つに収める）。"""
    if not installed():
        return ("X の予約投稿・DM自動返信（xbot）。**まだ Mac に移していません**（VPS で動いています）。\n"
                "移行は Claude が行います（予約・ルール・記録・画像・ログイン情報をそのまま移します）。")
    logic = load("logic")
    sm = summary()
    s, st = sm["settings"], sm["status"]
    alive = bool(sm["pid"])
    run = ("🟢 **Mac で動いています**" if alive else "🔴 **止まっています**" + ("（自動で起動し直します）" if on else "（「🔌」で起動）"))
    login = {True: "✅ ログイン中", False: "⚠️ **ログインしていません**（「🔑 ログイン」から）"}.get(st.get("logged_in"), "❔ 未確認")
    lines = [f"{run}　{TOGGLES['paused'][0 if s.get('paused') else 1]}",
             f"{TOGGLES['dry_run'][0 if s.get('dry_run') else 1]}　／　{login}",
             f"{TOGGLES['dm_enabled'][0 if s.get('dm_enabled') else 1]}（ルール {sm['rules_on']}/{sm['rules']}・"
             f"最後の確認 {_ago(st.get('last_dm_check'))}）" + (f"　📮 **要対応 {sm['handoffs']}件**" if sm["handoffs"] else ""),
             ai_line(s),
             watch_line(s, st),
             f"\n**⏳ 予約 {sm['scheduled']}件**" + ("（近い順）" if sm["upcoming"] else "")]
    for p in sm["upcoming"]:
        rep = json.loads(p["repeat"]) if p.get("repeat") else None
        img = len(json.loads(p.get("images") or "[]"))
        lines.append(f"`#{p['id']}` {'🤖 ' if p.get('source') == 'ai' else ''}{logic.fmt_jst(p['at'])}" + (f"（🔁 {logic.describe_repeat(rep)}）" if rep else "")
                     + (f" 🖼{img}" if img else "") + f"\n　{one_line(p['text'], 50) or '（画像だけ）'}")
    if st.get("note"):
        lines.append(f"\n-# {one_line(st['note'], 120)}")
    return "\n".join(lines)[:1900]


# ---------------------------------------------------------------- 予約投稿
def parse_when(text: str) -> float:
    """「2026-12-07 09:00」「12/7 9:00」「9:00」「今すぐ」などを日本時間の時刻に。過去は不可（今すぐ は可）。"""
    import datetime as dt
    logic = load("logic")
    t = " ".join(str(text or "").replace("／", "/").replace("：", ":").replace("　", " ").split())
    now = time.time()
    if t in ("", "今すぐ", "いま", "now"):
        return now
    today = dt.datetime.fromtimestamp(now, logic.JST)
    for fmt in ("%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M", "%m/%d %H:%M", "%m-%d %H:%M", "%H:%M"):
        try:
            d = dt.datetime.strptime(t, fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            d = today.replace(hour=d.hour, minute=d.minute, second=0, microsecond=0)
            if d.timestamp() < now - 60:
                d += dt.timedelta(days=1)            # もう過ぎた時刻なら明日
            return d.timestamp()
        if "%Y" not in fmt:
            d = d.replace(year=today.year)
            if d.replace(tzinfo=logic.JST).timestamp() < now - 86400:
                d = d.replace(year=today.year + 1)   # 年をまたぐ予約（12月に 1/3 と入れたら来年）
        ts = d.replace(tzinfo=logic.JST).timestamp()
        if ts < now - 60:
            raise ValueError("過ぎた日時は予約できません。")
        return ts
    raise ValueError("日時は「12/7 9:00」「2026-12-07 09:00」「9:00」「今すぐ」のどれかの形で入れてください。")


WEEK = "月火水木金土日"


def parse_repeat(text: str, at: float):
    """くり返し：空欄＝1回だけ／「毎日」／「毎週 月水金」／「3時間ごと」。戻り値 (くり返し or None, 最初の時刻)。"""
    import datetime as dt
    import re
    logic = load("logic")
    t = " ".join(str(text or "").replace("　", " ").split())
    if not t or t in ("なし", "1回", "一回"):
        return None, at
    rep = {"time": dt.datetime.fromtimestamp(at, logic.JST).strftime("%H:%M")}
    if t == "毎日":
        rep["type"] = "daily"
    elif t.startswith("毎週"):
        days = sorted({WEEK.index(c) for c in t[2:] if c in WEEK})
        if not days:
            raise ValueError("毎週のときは「毎週 月水金」のように曜日を入れてください。")
        rep.update(type="weekly", days=days)
    else:
        m = re.fullmatch(r"(\d{1,3})\s*時間(ごと|おき|毎)", t)
        if not m or not 1 <= int(m.group(1)) <= 168:
            raise ValueError("くり返しは「毎日」「毎週 月水金」「3時間ごと」（1〜168時間）のどれかで入れてください。")
        rep.update(type="hours", hours=int(m.group(1)), anchor=at)
    if at < time.time() - 60:
        at = logic.next_time(rep, time.time())
    elif rep["type"] == "weekly" and dt.datetime.fromtimestamp(at, logic.JST).weekday() not in rep["days"]:
        at = logic.next_time(rep, at)
    return rep, at


def check_image(name: str, size: int) -> str:
    ext = os.path.splitext(str(name or "").lower())[1]
    if ext == ".heic":
        raise ValueError("HEIC 形式の画像は使えません（スクショにするか、iPhone の設定 → カメラ → フォーマット →「互換性優先」に）。")
    if ext not in IMG_EXT:
        raise ValueError("画像は JPG / PNG / GIF / WEBP にしてください。")
    if size > IMG_MAX:
        raise ValueError("画像は1枚 5MB までです。")
    return ext


def add_post(text: str, when: str, repeat: str = "", images: list[tuple[str, bytes]] = ()) -> dict:
    """予約を1件足す。images は (ファイル名, 中身)。戻り値は {id, at, repeat}。"""
    import uuid
    store, logic = load("store"), load("logic")
    text = str(text or "").strip()
    if not text and not images:
        raise ValueError("本文か画像を入れてください。")
    if logic.post_length(text) > logic.MAX_POST_LEN:
        raise ValueError(f"本文が長すぎます（全角は2文字として {logic.MAX_POST_LEN:,} まで）。")
    if len(images) > MAX_IMAGES:
        raise ValueError(f"画像は{MAX_IMAGES}枚までです。")
    exts = [check_image(n, len(b)) for n, b in images]
    at = parse_when(when)
    rep, at = parse_repeat(repeat, at)
    if at is None:
        raise ValueError("最初に投稿する時刻を計算できませんでした。")
    os.makedirs(store.UPLOAD_DIR, mode=0o700, exist_ok=True)
    names = []
    for (_n, b), ext in zip(images, exts):
        name = uuid.uuid4().hex + ext
        with open(os.path.join(store.UPLOAD_DIR, name), "wb") as f:
            f.write(b)
        names.append(name)
    with store.db() as d:
        pid = d.execute("INSERT INTO posts(text, images, at, created, repeat) VALUES(?,?,?,?,?)",
                        (text, json.dumps(names), at, time.time(), json.dumps(rep, ensure_ascii=False) if rep else None)).lastrowid
    return {"id": pid, "at": at, "repeat": rep}


def posts(limit: int = 15) -> list[dict]:
    """予約中・失敗・取り消しを先に、そのあと最近の投稿（定期の記録は除く）。"""
    return _q("SELECT id, text, images, at, state, repeat, error, done_at, source FROM posts WHERE parent IS NULL "
              "ORDER BY CASE state WHEN 'scheduled' THEN 0 WHEN 'posting' THEN 0 WHEN 'failed' THEN 1 WHEN 'canceled' THEN 2 ELSE 3 END, "
              "CASE WHEN state IN ('scheduled','posting') THEN at ELSE -COALESCE(done_at, at) END LIMIT ?", (int(limit),))


def post(pid: int) -> dict | None:
    rows = _q("SELECT * FROM posts WHERE id=?", (int(pid),))
    return rows[0] if rows else None


def post_text(p: dict) -> str:
    logic = load("logic")
    rep = json.loads(p["repeat"]) if p.get("repeat") else None
    img = len(json.loads(p.get("images") or "[]"))
    out = (f"`#{p['id']}` {'🤖 ' if p.get('source') == 'ai' else ''}{STATE_JA.get(p['state'], p['state'])}　{logic.fmt_jst(p['at'])}"
           + (f"（🔁 {logic.describe_repeat(rep)}）" if rep else "") + (f"　🖼 {img}枚" if img else ""))
    if p.get("error") and p["state"] in ("failed", "scheduled"):
        out += f"\n　⚠️ {one_line(p['error'], 80)}"
    return out + f"\n　{one_line(p['text'], 120) or '（画像だけ）'}"


def post_op(pid: int, op: str) -> str:
    """予約の 取り消し（cancel）・もう一度予約（retry）・削除（delete）。戻り値は結果の文。"""
    store, logic = load("store"), load("logic")
    with store.db() as d:
        row = d.execute("SELECT * FROM posts WHERE id=?", (int(pid),)).fetchone()
        if not row:
            raise ValueError("その予約は見つかりません。")
        if op == "cancel":
            if row["state"] != "scheduled":
                raise ValueError("予約中のものだけ取り消せます。")
            d.execute("UPDATE posts SET state='canceled' WHERE id=?", (pid,))
            return f"#{pid} の予約を取り消しました。" + ("（定期投稿は「もう一度予約」で再開できます）" if row["repeat"] else "")
        if op == "retry":
            if row["state"] not in ("failed", "canceled", "dry"):
                raise ValueError("失敗・取り消し・下書きで確認したものだけ、もう一度予約できます。")
            at = max(time.time(), row["at"])
            if row["repeat"]:
                at = logic.next_time(json.loads(row["repeat"]), time.time()) or at
            d.execute("UPDATE posts SET state='scheduled', tries=0, error=NULL, at=? WHERE id=?", (at, pid))
            return f"#{pid} をもう一度予約しました（{logic.fmt_jst(at)}）。"
        if op == "delete":
            if row["state"] == "posting":
                raise ValueError("投稿の最中は消せません。")
            others = " ".join(r["images"] for r in d.execute("SELECT images FROM posts WHERE id!=?", (pid,)))
            for n in json.loads(row["images"] or "[]"):
                if n not in others:
                    try:
                        os.remove(os.path.join(store.UPLOAD_DIR, os.path.basename(n)))
                    except OSError:
                        pass
            d.execute("DELETE FROM posts WHERE id=? OR parent=?", (pid, pid))
            return f"#{pid} を削除しました（X に投稿済みのものは、X 上では消えません）。"
    raise ValueError("その操作はできません。")


def edit_post(pid: int, text: str | None = None, when: str = "", repeat: str | None = None) -> str:
    """予約の本文・日時・くり返しを変える（空欄の項目は変えない。くり返しは「なし」で1回だけに）。"""
    store, logic = load("store"), load("logic")
    row = post(pid)
    if not row:
        raise ValueError("その予約は見つかりません。")
    if row["state"] not in EDITABLE:
        raise ValueError("投稿の最中・投稿済みのものは変えられません。")
    new_text = row["text"] if text is None or not str(text).strip() else str(text).strip()
    if logic.post_length(new_text) > logic.MAX_POST_LEN:
        raise ValueError("本文が長すぎます。")
    at = parse_when(when) if str(when or "").strip() else row["at"]
    rep = json.loads(row["repeat"]) if row["repeat"] else None
    if repeat is not None and str(repeat).strip():
        rep, at = parse_repeat(repeat, at)
    elif rep and str(when or "").strip():
        import datetime as dt
        rep["time"] = dt.datetime.fromtimestamp(at, logic.JST).strftime("%H:%M")
    with store.db() as d:
        n = d.execute(f"UPDATE posts SET text=?, at=?, repeat=?, error=NULL WHERE id=? AND state IN ({','.join('?' * len(EDITABLE))})",
                      (new_text, at, json.dumps(rep, ensure_ascii=False) if rep else None, int(pid), *EDITABLE)).rowcount
    if not n:
        raise ValueError("保存できませんでした（ちょうど投稿が始まったところです）。")
    return f"#{pid} を保存しました（{'🔁 ' + logic.describe_repeat(rep) + '・次回 ' if rep else ''}{logic.fmt_jst(at)}）。"


# ---------------------------------------------------------------- お店の出来事を X に・見張り（2026-12-07）
SHADOW_JA = {"ok": "✅ 問題なし", "warn": "⚠️ 気配あり", "bad": "🚨 疑いが強い"}


def watch_line(s: dict, st: dict) -> str:
    sh = s.get("shadow") or {}
    out = [f"🕵️ シャドウバン：{SHADOW_JA.get(sh.get('level'), '未確認')}" + (f"（{_ago(sh.get('at'))}）" if sh.get("at") else "")]
    if s.get("post_hold"):
        out.append(f"⛔ **投稿を止めています**：{one_line(s['post_hold'], 80)}（「⚙️ 設定」→「▶️ 投稿を再開」）")
    ck, pf = s.get("invite_check") or {}, s.get("profile_invite") or {}
    if ck:
        out.append(f"🔗 招待リンク：{'✅ 使えます' if ck.get('ok') else '⚠️ **切れています**'}（{_ago(ck.get('at'))}に確認・切れたら自動で更新）"
                   + (f"　プロフィール：{'✅' if pf.get('ok') else '⚠️ 未確認'}" if pf else ""))
    on = [k for k, v in (s.get("auto_shop") or {}).items() if v]
    out.append("🏪 お店の自動投稿：" + ("・".join(SHOP_JA.get(k, k) for k in on) if on else "オフ")
               + f"　💬 リプライ返事：{'オン' if s.get('mention_reply') else 'オフ'}　✍️ 言い換え：{'オン' if s.get('ai_rewrite') else 'オフ'}")
    return "\n".join(out)


SHOP_JA = {"news": "お知らせ", "stock": "入荷", "review": "実績", "pause": "受付停止", "coupon": "クーポン"}


def shop_on(kind: str) -> bool:
    return installed() and bool((settings().get("auto_shop") or {}).get(kind, True))


def queue_shop_post(kind: str, text: str) -> dict | None:
    """お店の出来事を、X の「今すぐ」の予約として入れる（常駐が1分以内に投稿・下書きモードや上限は予約と同じ）。"""
    if not shop_on(kind):
        return None
    r = add_post(text, "今すぐ")
    with load("store").db() as d:
        d.execute("UPDATE posts SET source=? WHERE id=?", ("shop:" + kind, r["id"]))
    return r


def set_shop(kind: str, on: bool) -> None:
    store = load("store")
    cur = dict(store.get("auto_shop") or {})
    if kind not in SHOP_JA:
        raise ValueError("その種類はありません。")
    cur[kind] = bool(on)
    store.put("auto_shop", cur)


def hold_clear() -> str:
    store = load("store")
    was = store.get("post_hold") or ""
    store.put("post_hold", "")
    return "▶️ 投稿を再開しました。" if was else "投稿は止まっていません。"


def insights_text() -> str:
    rows = _q("SELECT at, summary, tips, best_hours, n FROM insights ORDER BY id DESC LIMIT 1")
    stats = _q("SELECT text, views, likes, replies, reposts FROM post_stats WHERE posted>? ORDER BY views DESC LIMIT 5",
               (time.time() - 14 * 86400,))
    n = _q("SELECT COUNT(*) AS n FROM post_stats")[0]["n"]
    out = []
    if rows:
        r = rows[0]
        tips = json.loads(r["tips"] or "[]")
        hours = json.loads(r["best_hours"] or "[]")
        out.append(f"**📈 いちばん新しい学び**（{_ago(r['at'])}・{r['n']}件から）\n{r['summary']}")
        if tips:
            out.append("**コツ**\n" + "\n".join("・" + t for t in tips))
        if hours:
            out.append("**伸びやすい時間**：" + "・".join(f"{h}時" for h in hours))
    else:
        out.append("まだ学びはありません（投稿の数字が8件ほどたまると、1日1回まとめます）。")
    if stats:
        out.append("**🔥 14日間でよく見られた投稿**\n" + "\n".join(
            f"・👁 {r['views']:,}・❤️ {r['likes']}・💬 {r['replies']}・🔁 {r['reposts']}｜{one_line(r['text'], 50)}" for r in stats))
    out.append(f"-# 集めた投稿の数字：{n}件（6時間ごと）。学びは言い換え・返事の参考にも使っています。")
    return "\n\n".join(out)[:3900]


# ---------------------------------------------------------------- Claude（Haiku）：返信・ふつうの投稿（xbot/xbot/ai.py）
AI_PER_DAY_MAX = 12


def ai_line(s: dict) -> str:
    import datetime as dt
    ai = load("ai")
    if not ai.enabled():
        return "🤖 AI：⚠️ 鍵（ANTHROPIC_API_KEY）が無いので使っていません"
    u = s.get("ai_usage") or {}
    today = load("logic").jst_day_start(time.time())
    used = f"・今日 {int(u.get('n') or 0)}回 約{float(u.get('yen') or 0):.1f}円" if u.get("day") == today and u.get("n") else ""
    plan = s.get("ai_plan") or {}
    nxt = [t for t in plan.get("times", []) if t > time.time() and t not in plan.get("done", [])] if plan.get("day") == today else []
    nxt_s = f"・次 {dt.datetime.fromtimestamp(min(nxt), load('logic').JST).strftime('%H:%M')}ごろ" if nxt else ""
    n = int(s.get("ai_posts_per_day") or 0)
    return (f"🤖 AI（Haiku）：返信 {'オン' if s.get('ai_reply') else 'オフ'}・ふつうの投稿 "
            + (f"1日{n}件（{s.get('ai_hours') or '9-23'}時{nxt_s}）" if n else "オフ") + used)


def ai_settings_text() -> str:
    ai, s = load("ai"), settings()
    return (ai_line(s) + "\n\n"
            f"**人柄・口調**\n{one_line(s.get('ai_persona') or ai.DEFAULT_PERSONA, 300)}\n"
            f"**話題の候補**\n{one_line(s.get('ai_topics') or ai.DEFAULT_TOPICS, 300)}\n"
            f"**お店の事実**（ここに無いことは書かせない）\n{one_line(s.get('ai_facts') or ai.DEFAULT_FACTS, 600)}\n\n"
            "-# 返信：ルールに当てはまったら、その文の内容とリンクを必ず入れて AI が言いかえる。返金・トラブルは「📮 要対応」にして返信しない。"
            "AI がだめなときはルールの文をそのまま送る。投稿：予約のあいだに、時刻を散らしてふつうのつぶやきを入れる（上限・下書きモードは予約と同じ）。")[:3900]


def set_ai(per_day: str, hours: str, persona: str, topics: str, facts: str) -> str:
    """AI の設定を変える（空欄の文は既定に戻す）。"""
    ai, store = load("ai"), load("store")
    p = str(per_day or "0").strip()
    if not p.isdigit() or not 0 <= int(p) <= AI_PER_DAY_MAX:
        raise ValueError(f"1日の投稿数は 0〜{AI_PER_DAY_MAX} の数字で入れてください（0＝しない）。")
    ai.parse_hours(hours or "9-23")
    store.put("ai_posts_per_day", int(p))
    store.put("ai_hours", str(hours or "9-23").strip())
    store.put("ai_persona", str(persona or "").strip()[:1000])
    store.put("ai_topics", str(topics or "").strip()[:1000])
    store.put("ai_facts", str(facts or "").strip()[:3000])
    return "AI の設定を保存しました。" + (f"ふつうの投稿は1日{p}件です（今日の残りの時刻は、すぐ決め直します）。" if int(p) else "ふつうの投稿はしません。")


def ai_preview() -> tuple[str, float]:
    """試しに1件書かせる（投稿しない）。"""
    ai, s = load("ai"), settings()
    if not ai.enabled():
        raise ValueError("AI の鍵（ANTHROPIC_API_KEY）がありません。")
    recent = [r["text"] for r in _q("SELECT text FROM posts WHERE state IN ('posted','dry','scheduled') AND text!='' "
                                     "ORDER BY COALESCE(done_at, at) DESC LIMIT 12")]
    try:
        return ai.write_post(s.get("ai_persona") or "", s.get("ai_topics") or "", s.get("ai_facts") or "", recent,
                             ai.now_label(time.time()))
    except ai.AIError as e:
        raise ValueError(str(e)) from None


def add_ai_post(text: str) -> dict:
    """試しに書かせた文を、今すぐの予約として入れる（AI の投稿の印つき）。"""
    r = add_post(text, "今すぐ")
    with load("store").db() as d:
        d.execute("UPDATE posts SET source='ai' WHERE id=?", (r["id"],))
    return r


# ---------------------------------------------------------------- DM の返信ルール・要対応
def rules() -> list[dict]:
    return _q("SELECT * FROM rules ORDER BY priority, id")


def rule_text(r: dict) -> str:
    logic = load("logic")
    kw = f"「{one_line(r['keywords'], 40)}」" if r["kind"] in logic.KEYWORD_KINDS else ""
    return (f"`#{r['id']}` {'🟢' if r['enabled'] else '⚪'} **{one_line(r['name'], 30)}**　{logic.KINDS.get(r['kind'], r['kind'])}{kw}"
            f"\n　↪ {one_line(r['reply'], 80) or '（返信しない・要対応にするだけ）'}")


RULE_KINDS = {"キーワード": "keyword", "すべて": "always", "はじめて": "first_time", "要対応": "handoff"}


def add_rule(kind: str, name: str, keywords: str, reply: str) -> str:
    store, logic = load("store"), load("logic")
    kind = RULE_KINDS.get(str(kind).strip(), str(kind).strip())
    if kind not in logic.KINDS:
        raise ValueError("種類は「キーワード」「すべて」「はじめて」「要対応」のどれかで入れてください。")
    reply = str(reply or "").strip()
    if not reply and kind != "handoff":
        raise ValueError("返信する文を入れてください。")
    if len(reply) > 2000:
        raise ValueError("返信する文は2000文字までです。")
    kw = str(keywords or "").strip()[:500]
    if kind in logic.KEYWORD_KINDS and not logic.keywords_of({"keywords": kw}):
        raise ValueError("キーワードを1つ以上入れてください（「,」や改行で区切って複数）。")
    name = str(name or "").strip()[:60] or logic.KINDS[kind]
    with store.db() as d:
        rid = d.execute("INSERT INTO rules(name, kind, keywords, match, reply, priority, created) VALUES(?,?,?,?,?,?,?)",
                        (name, kind, kw, "any", reply, 100, time.time())).lastrowid
    store.put("rules_changed", time.time())
    return f"ルール #{rid}「{name}」を追加しました。"


def rule_op(rid: int, op: str) -> str:
    store = load("store")
    with store.db() as d:
        if not d.execute("SELECT 1 FROM rules WHERE id=?", (int(rid),)).fetchone():
            raise ValueError("そのルールは見つかりません。")
        if op == "toggle":
            d.execute("UPDATE rules SET enabled=1-enabled WHERE id=?", (int(rid),))
            msg = f"ルール #{rid} のオン・オフを切り替えました。"
        elif op == "delete":
            d.execute("DELETE FROM rules WHERE id=?", (int(rid),))
            msg = f"ルール #{rid} を削除しました。"
        else:
            raise ValueError("その操作はできません。")
    store.put("rules_changed", time.time())   # 当てはまらなかったメッセージを、もう一度見る
    return msg


def handoffs(limit: int = 15) -> list[dict]:
    return _q("SELECT id, who, snippet, at FROM handoffs WHERE done=0 ORDER BY at DESC LIMIT ?", (int(limit),))


def handoff_done(hid: int) -> str:
    with load("store").db() as d:
        n = d.execute("UPDATE handoffs SET done=1 WHERE id=?", (int(hid),)).rowcount
    if not n:
        raise ValueError("見つかりません。")
    return f"要対応 #{hid} を「対応済み」にしました。"


# ---------------------------------------------------------------- 記録・通知
NOTIFY_KINDS = {"handoff", "login", "post", "ai"}


def events_after(last_id: int, limit: int = 50) -> list[dict]:
    return _q("SELECT id, at, level, kind, msg FROM events WHERE id>? ORDER BY id LIMIT ?", (int(last_id), int(limit)))


def last_event_id() -> int:
    r = _q("SELECT MAX(id) AS m FROM events")
    return int(r[0]["m"] or 0)


def worth_notifying(e: dict) -> bool:
    """オーナーに知らせる記録：失敗（error）・要対応・ログインの警告・投稿の結果・シャドウバンの見張り・学び。
    DM・リプライの1件ずつの返事は知らせない。"""
    if e["kind"] == "shadow" and e["level"] in ("warn", "error"):
        return True
    if e["kind"] == "insight" and e["level"] == "info":
        return True
    if e["kind"] == "mention":
        return False
    if e["kind"] == "handoff":
        return True
    if e["level"] == "error":
        return True
    if e["kind"] == "login" and e["level"] == "warn":
        return True
    if e["kind"] == "ai":
        return e["level"] == "info"        # AI が投稿を書いた（失敗の warn は細かいので、error＝続いたときだけ）
    return e["kind"] == "post" and e["level"] in ("info", "warn")


def event_line(e: dict) -> str:
    logic = load("logic")
    icon = {"error": "❌", "warn": "⚠️"}.get(e["level"], "🐦")
    if e["kind"] == "handoff":
        icon = "📮"
    return f"{icon} {logic.fmt_jst(e['at'])[5:]}　{one_line(e['msg'], 160)}"


def recent_events(limit: int = 20) -> list[dict]:
    return list(reversed(_q("SELECT id, at, level, kind, msg FROM events ORDER BY id DESC LIMIT ?", (int(limit),))))


def latest_shots(after: float = 0) -> list[Path]:
    st = settings().get("status") or {}
    if float(st.get("snapshot_at") or 0) <= after:
        return []
    d = data_dir() / "shots"
    out = []
    for name in st.get("snapshots") or []:
        p = d / os.path.basename(str(name))
        if p.exists():
            out.append(p)
    return out[:4]


# ---------------------------------------------------------------- ログイン（Cookie の貼り付け）・チャットの暗証番号
def login_cookies(raw_json: str, auth_token: str = "", ct0: str = "") -> list[dict]:
    """Cookie-Editor の書き出し（JSON）か auth_token/ct0 の値を、ブラウザ用の形に（形のチェックは xbot と同じ）。"""
    return load("cookies").parse(raw_json, auth_token, ct0)


def worker_call(op: str, value=None) -> dict:
    """常駐の中の小さな窓口（127.0.0.1・合言葉つき）に頼む。Cookie・暗証番号はここを通すだけで保存しない。"""
    if not worker_pid():
        raise RuntimeError("常駐が止まっています。")
    return load("xlogin").call(op, value)


# ---------------------------------------------------------------- VPS からの移行
def decrypt_bundle(src: Path, key: Path = KEY_FILE) -> Path:
    """VPS の書き出し（data.enc・key.enc）を、Mac の秘密鍵で開いて一時フォルダに展開する。"""
    work = Path(tempfile.mkdtemp(prefix="xbot-import-"))
    os.chmod(work, 0o700)
    k = work / "k"
    subprocess.run(["openssl", "pkeyutl", "-decrypt", "-inkey", str(key), "-pkeyopt", "rsa_padding_mode:oaep",
                    "-pkeyopt", "rsa_oaep_md:sha256", "-in", str(src / "key.enc"), "-out", str(k)], check=True, capture_output=True)
    tgz = work / "b.tgz"
    subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-pass", f"file:{k}",
                    "-in", str(src / "data.enc"), "-out", str(tgz)], check=True, capture_output=True)
    k.unlink()
    out = work / "b"
    out.mkdir(mode=0o700)
    with tarfile.open(tgz) as t:
        t.extractall(out, filter="data")
    tgz.unlink()
    return out


def import_bundle(bundle: Path, force: bool = False) -> dict:
    """展開した書き出しを Mac のデータにする。予約・ルール・記録・画像をそのまま。Cookie は cookies.json として返す（常駐に渡すため）。
    Mac で動かす前提に合わせて、ネットワークは直接（WARP は VPS だけ）。一時停止にしておき、ログインを確かめてから元に戻す。"""
    import sqlite3
    d = data_dir()
    if (d / "xbot.sqlite3").exists() and not force:
        raise RuntimeError("Mac にもう xbot のデータがあります（上書きするなら force）。")
    if worker_pid():
        raise RuntimeError("Mac の常駐が動いています。先に止めてください。")
    db = bundle / "xbot.sqlite3"
    con = sqlite3.connect(db)
    try:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("書き出した台帳が壊れています。")
        n = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("posts", "rules", "replied", "events")}
        n["scheduled"] = con.execute("SELECT COUNT(*) FROM posts WHERE state='scheduled'").fetchone()[0]
        prev = {r[0]: json.loads(r[1]) for r in con.execute("SELECT k, v FROM settings")}
    finally:
        con.close()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    for name in ("xbot.sqlite3", "xbot.sqlite3-wal", "xbot.sqlite3-shm"):
        (d / name).unlink(missing_ok=True)
    shutil.copy2(db, d / "xbot.sqlite3")
    os.chmod(d / "xbot.sqlite3", 0o600)
    if (bundle / "uploads").is_dir():
        shutil.copytree(bundle / "uploads", d / "uploads", dirs_exist_ok=True)
    store = load("store")
    store.put("migrated", {"at": time.time(), "paused_before": bool(prev.get("paused", False))})
    store.put("paused", True)            # ログインを確かめるまでは投稿しない
    store.put("network", "direct")       # 家の回線（住宅の IP）でつなぐ
    store.put("request", "")
    store.put("login_until", 0)
    store.update_status(logged_in=None, note="Mac に移しました。ログインを確かめています。")
    store.log("info", "start", "VPS から Mac に移しました（予約・ルール・記録・画像）")
    cookies = {}
    if (bundle / "cookies.json").exists():
        cookies = json.loads((bundle / "cookies.json").read_text())
    n["cookies"] = {k: len(v) for k, v in cookies.items()}
    n["engine"] = prev.get("engine") or "iphone"
    n["paused_before"] = bool(prev.get("paused", False))
    n["dry_run"] = bool(prev.get("dry_run", True))
    n["dm_enabled"] = bool(prev.get("dm_enabled", False))
    return {"counts": n, "cookies": cookies}


def pick_cookies(cookies: dict, engine: str) -> list[dict]:
    """取り込むログイン情報：ふだん使うブラウザの分（iPhone＝WebKit）。無ければもう片方。auth_token の無いものは使わない。"""
    order = ("iphone", "pc") if engine == "iphone" else ("pc", "iphone")
    for k in order:
        ck = cookies.get(k) or []
        if any(c.get("name") == "auth_token" for c in ck):
            return [{f: c[f] for f in ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite") if f in c}
                    for c in ck]
    return []


def _cli(argv: list[str]) -> int:
    """Claude が移行のときに使う：import <書き出しのフォルダ> [--force]。中身（本文・Cookie）は画面に出さない。"""
    if len(argv) >= 2 and argv[0] == "import":
        bundle = decrypt_bundle(Path(argv[1]))
        try:
            res = import_bundle(bundle, force="--force" in argv)
            ck = pick_cookies(res["cookies"], res["counts"]["engine"])
            tmp = data_dir() / ".import_cookies.json"   # 常駐に渡したら消す（700 のフォルダの中・600）
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(ck, f)
            print(json.dumps(res["counts"], ensure_ascii=False))
            print("cookies:", len(ck), "auth_token:", any(c["name"] == "auth_token" for c in ck))
        finally:
            shutil.rmtree(bundle.parent, ignore_errors=True)
        return 0
    if argv[:1] == ["login-import"]:
        tmp = data_dir() / ".import_cookies.json"
        ck = json.loads(tmp.read_text())
        print(json.dumps(worker_call("cookies", ck), ensure_ascii=False)[:300])
        tmp.unlink()
        return 0
    if argv[:1] == ["login-status"]:
        st = worker_call("cookie_status")
        print(json.dumps({k: st.get(k) for k in ("state", "step", "label", "elapsed")}, ensure_ascii=False))
        return 0
    print("使い方: python -m discord_free.xbotmac import <フォルダ> [--force] | login-import | login-status")
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
