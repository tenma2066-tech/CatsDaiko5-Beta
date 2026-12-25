"""🐦 X 自動化（xbot）を Mac で動かす（2026-12-06〜。それまでは VPS）。

- プログラムはこのリポジトリの xbot/（予約投稿・DM 自動返信。X の API は使わずブラウザを自動操作）。
- データは ~/catsdaiko-host/xbot/data（予約・ルール・記録の SQLite・画像・ブラウザのログイン情報。700）。
- 常駐（xbot.worker）は Discord のボットが子プロセスとして起動・見張る（設定 `xbot_on`・下の Watch）。同じデータで2つ動かないよう、
  常駐側がロックを持つ（worker.single_instance）。ボットが再起動しても、常駐が生きていればそのまま使う。
- 本番のプログラムは、作業フォルダではなく ~/catsdaiko-host/xbot/current（tools/xbot_release.sh が切り替える）から動かす。
  データの場所が本番でないとき（試験）は、このリポジトリの xbot/ を使う。環境変数 XBOT_CODE_DIR でも変えられる。
- 操作は管理パネル「🐦 X自動化」（admin.py の XAdminView）から。ここは画面を持たない中身だけ（テストしやすいように）。
- VPS からの移行：VPS で予約・ルール・記録・画像・Cookie をまとめて Mac の公開鍵で暗号化（xbot/deploy/export.sh）→
  Actions の成果物を Mac で受け取り `python -m discord_free.xbotmac import <フォルダ>` で取り込む。
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

log = logging.getLogger("discord_free.xbotmac")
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
    "dm_full_auto": ("🤖 DM 全自動（人に回さず返す）", "🙋 DM は、むずかしい話を人に回す"),
    "dm_accept_requests": ("📨 リクエストを自動で許可", "📨 リクエストは許可しない"),
    "ai_reply": ("🤖 AI返信 オン（Haiku が返事を書く）", "🤖 AI返信 オフ（ルールの文をそのまま）"),
    "ai_rewrite": ("✍️ 宣伝文の言い換え オン", "✍️ 宣伝文の言い換え オフ（同じ文のまま）"),
    "mention_reply": ("💬 リプライ・メンションに返事 オン", "💬 リプライ・メンションに返事 オフ"),
    "shadow_autopause": ("🕵️ シャドウバンの疑いで投稿を自動停止 オン", "🕵️ シャドウバンの疑いでも止めない（知らせるだけ）"),
}
REQUESTS = {   # 頼みごと（commands の表・worker.COMMANDS と同じ名前）→ 画面に出す名前
    "check_dm": "DM の確認", "check_login": "ログインの確認", "snapshot": "画面の記録", "check_mentions": "リプライの確認",
    "shadow_check": "シャドウバンの確認", "collect_stats": "数字集め", "learn": "学びのまとめ", "check_profile": "プロフィールの確認",
    "dm_retry": "DM を 1 回だけ確かめる", "x_retry": "X を 1 回だけ確かめる"}
IMG_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp")
MAX_IMAGES = 4
IMG_MAX = 5 * 1024 * 1024
EDITABLE = ("scheduled", "canceled", "failed", "dry")
STATE_JA = {"scheduled": "⏳ 予約中", "posting": "📤 投稿中", "posted": "✅ 投稿済み", "dry": "📝 下書きで確認",
            "failed": "⚠️ 失敗", "canceled": "⛔ 取り消し"}


# ---------------------------------------------------------------- xbot の部品を読み込む
def _data_path() -> Path:
    return Path(os.environ.get("XBOT_DATA_DIR") or DATA)


def is_live() -> bool:
    """本番のデータを使っているか（試験は XBOT_DATA_DIR を別の場所にする）。"""
    return not os.environ.get("XBOT_CODE_DIR") and _data_path().resolve() == (HOST / "xbot" / "data").resolve()


def code_dir() -> Path | None:
    """動かすプログラムの場所（中に xbot/worker.py がある）。本番で current が無ければ None。
    実体のフォルダを返す（動いている途中で current が切り替わっても、新旧の部品が混ざらないように）。"""
    if os.environ.get("XBOT_CODE_DIR"):
        d = Path(os.environ["XBOT_CODE_DIR"])
    else:
        d = HOST / "xbot" / "current" / "xbot" if is_live() else XBOT_DIR
    d = d.resolve()
    return d if (d / "xbot" / "worker.py").is_file() else None


def code_version() -> str:
    """いまの版の名前（releases のフォルダ名）。常駐が status.version に書くものと同じ決まり。"""
    d = code_dir()
    return d.parent.name if d else ""


_load_lock = threading.RLock()


def load(name: str):
    """xbot の部品（store・logic・posting など）。常駐と同じ版（current）を読む。版が切り替わったら、読み直す。
    current が無いときだけ、このリポジトリの物で台帳を読む（常駐は起動しない）。"""
    src = (code_dir() or XBOT_DIR) / "xbot"
    with _load_lock:
        mod = sys.modules.get(PKG)
        if mod is None or Path(mod.__path__[0]) != src:
            os.environ.setdefault("XBOT_DATA_DIR", str(DATA))
            for k in [k for k in sys.modules if k == PKG or k.startswith(PKG + ".")]:
                del sys.modules[k]
            spec = importlib.util.spec_from_file_location(PKG, src / "__init__.py", submodule_search_locations=[str(src)])
            mod = importlib.util.module_from_spec(spec)
            sys.modules[PKG] = mod
            spec.loader.exec_module(mod)
        use_dir(importlib.import_module(f"{PKG}.store"), _data_path())
        return importlib.import_module(f"{PKG}.{name}")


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


# ---------------------------------------------------------------- 常駐の起動・停止
class NotReady(ValueError):
    """常駐を起動する用意ができていない（文は、そのままオーナーに見せる）。"""


_child: subprocess.Popen | None = None   # 自分が起こした常駐（終わったら片づける）


def _proc(pid: int) -> tuple[float, str] | None:
    """プロセスの (始まった時刻, コマンド)。無ければ None。"""
    try:
        out = subprocess.run(["ps", "-ww", "-o", "lstart=,command=", "-p", str(pid)], env={**os.environ, "LC_ALL": "C"},
                             capture_output=True, text=True, timeout=10).stdout.strip()
        return time.mktime(time.strptime(out[:24], "%a %b %d %H:%M:%S %Y")), out[24:].strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def worker_info() -> tuple[int, float] | None:
    """動いている常駐の (番号, 始まった時刻)。調べる側はロックを取らない（起動の瞬間とぶつからないように）。
    番号のファイルは、常駐が始まったあとに書かれる。ファイルより後に始まったプロセスは、番号が使い回された別の物。"""
    if _child is not None:
        _child.poll()
    path = data_dir() / "worker.lock"
    try:
        txt, wrote = path.read_text().strip(), path.stat().st_mtime
    except OSError:
        return None
    p = _proc(int(txt)) if txt.isdigit() else None
    return (int(txt), p[0]) if p and "xbot.worker" in p[1] and p[0] <= wrote + 2 else None


def worker_pid() -> int | None:
    info = worker_info()
    return info[0] if info else None


def _runtime() -> tuple[Path, str, dict]:
    """(プログラムの場所, python, 足す環境変数)。用意が足りなければ NotReady。"""
    code = code_dir()
    if not is_live():
        if code is None:
            raise NotReady("X の常駐のプログラムが見つかりません。")
        return code, sys.executable, {k: os.environ[k] for k in ("PLAYWRIGHT_BROWSERS_PATH",) if k in os.environ}
    home, ask = HOST / "xbot", "Claude に「X の常駐の置き場を用意して」と頼んでください。"
    if code is None:
        raise NotReady("X の常駐を起動していません。動かす版（xbot/current）がまだ置かれていません。" + ask)
    py, browsers = home / "venv" / "bin" / "python", home / "browsers"
    if not os.access(py, os.X_OK):
        raise NotReady("X の常駐を起動していません。部品（xbot/venv）がありません。" + ask)
    if not any(browsers.glob("webkit-*")):
        raise NotReady("X の常駐を起動していません。ブラウザの本体（xbot/browsers）がありません。" + ask)
    return code, str(py), {"PLAYWRIGHT_BROWSERS_PATH": str(browsers)}


def start_worker() -> int:
    """常駐を起動する（もう動いていれば、その番号を返すだけ）。ボットとは別のプロセスグループ（ボットの再起動で巻き込まない）。"""
    global _child
    pid = worker_pid()
    if pid:
        return pid
    code, py, extra = _runtime()
    d = data_dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    load("store").update_status(stop_why="")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "XBOT_LOGIN_PORT",
                                                  "ANTHROPIC_API_KEY", "ANTHROPIC_WORKSPACE_ID", "AI_USD_JPY", "XBOT_AI_MODEL")}   # AI（Haiku）の鍵も渡す
    env.update({"XBOT_DATA_DIR": str(d), "PYTHONPATH": str(code), "PYTHONUNBUFFERED": "1", "LANG": env.get("LANG") or "ja_JP.UTF-8", **extra})
    with open(LOG_FILE, "ab") as out:
        _child = subprocess.Popen([py, "-m", "xbot.worker"], cwd=str(code), env=env, stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    return _child.pid


def _family(pid: int) -> list[int]:
    """pid の子孫（ブラウザなど）の番号。"""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        a, b = line.split()
        kids.setdefault(int(b), []).append(int(a))
    found, todo = [], [pid]
    while todo:
        found += (nxt := kids.get(todo.pop(), []))
        todo += nxt
    return found


def stop_worker(wait: float = 90, kill: bool = False) -> bool:
    """常駐を止める（投稿の途中なら、区切りまで待つ）。止まったら True。
    kill：待っても止まらなければ、子のブラウザごと強く止める（固まったときだけ使う）。"""
    info = worker_info()
    if not info:
        return True
    pid = info[0]
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    end = time.time() + wait
    while time.time() < end:
        if worker_info() != info:
            return True
        time.sleep(min(1, wait))
    if not kill or worker_info() != info:
        return worker_info() != info
    family = {p: _proc(p) for p in _family(pid)}
    for p, was in [(pid, _proc(pid)), *family.items()]:
        if was and _proc(p) == was:      # 番号が別の物に変わっていないときだけ
            try:
                os.kill(p, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    time.sleep(0.5)
    return worker_info() != info


# ---------------------------------------------------------------- 状態
def settings() -> dict:
    return load("store").get_all()


def set_flag(key: str, on: bool) -> None:
    if key not in TOGGLES:
        raise ValueError("切り替えられない設定です。")
    load("store").put(key, bool(on))


def request(op: str, who: str = "discord") -> int:
    """常駐への頼みごとを 1 行足す（番号を返す）。同じものが順番を待っていれば、足さずにその番号を返す。"""
    if op not in REQUESTS:
        raise ValueError("その依頼はできません。")
    with load("store").tx() as d:
        r = d.execute("SELECT id FROM commands WHERE kind=? AND state='waiting' ORDER BY id LIMIT 1", (op,)).fetchone()
        return r["id"] if r else d.execute("INSERT INTO commands(kind, who, at) VALUES(?,?,?)", (op, who, time.time())).lastrowid


def command(cid: int) -> dict:
    rows = _q("SELECT * FROM commands WHERE id=?", (int(cid),))
    return rows[0] if rows else {"state": "failed", "result": "頼みごとの記録が見つかりません。", "kind": ""}


COMMAND_MARK = {"ok": "✅", "empty": "➖", "failed": "⚠️", "canceled": "⛔"}
COMMAND_HEAD = {"ok": "終わりました", "empty": "今回は何もしていません", "failed": "うまくいきませんでした", "canceled": "取り消されました"}


def command_line(c: dict, alive: bool = True) -> tuple[str, bool]:
    """頼みごとの (いまの文, 終わったか)。結果は常駐が書いたものを、そのまま出す。"""
    name = REQUESTS.get(c["kind"], c["kind"] or "頼みごと")
    if c["state"] in COMMAND_MARK:
        return f"{COMMAND_MARK[c['state']]} {name}：{COMMAND_HEAD[c['state']]}" + (f"\n{str(c['result'])[:900]}" if c.get("result") else ""), True
    if not alive:
        return f"⚠️ {name}：常駐が止まっているので、まだ始まっていません。動きだしたら続けます。", True
    return (f"⏳ {name}をしています…" if c["state"] == "running" else f"⏳ {name}：順番を待っています（投稿の最中なら、そのあと）…"), False


def _q(sql: str, args=()) -> list[dict]:
    with load("store").db() as d:
        return [dict(r) for r in d.execute(sql, args)]


def summary() -> dict:
    s, now = settings(), time.time()
    day = load("logic").jst_day_start(now)
    upcoming = _q("SELECT id, text, images, at, repeat, source FROM posts WHERE state='scheduled' ORDER BY at, id LIMIT 5")
    n = _q("SELECT (SELECT COUNT(*) FROM posts WHERE state='scheduled') AS scheduled, (SELECT COUNT(*) FROM handoffs WHERE done=0) AS handoffs, "
           "(SELECT COUNT(*) FROM dm_items WHERE done=0) AS dm_items, (SELECT COUNT(*) FROM runs WHERE state='needs_check') AS unsure, "
           "(SELECT MAX(done_at) FROM posts WHERE state='posted') AS last_post, "
           "(SELECT COUNT(*) FROM replied WHERE dry=0 AND at>=?) AS dm_day, (SELECT COUNT(*) FROM rules) AS rules, "
           "(SELECT COUNT(*) FROM rules WHERE enabled=1) AS rules_on", (now - 86400,))[0]
    today = sum(1 for t in load("posting").posted_times() if t >= day)      # 上限と同じ数え方
    return {**n, "today": today, "settings": s, "status": s.get("status") or {}, "upcoming": upcoming, "pid": worker_pid(), "health": load("health").all(),
            "commands": _q("SELECT kind, state FROM commands WHERE state IN ('waiting','running') ORDER BY id")}


def _ago(ts) -> str:
    if not ts:
        return "—"
    sec = max(0, int(time.time() - float(ts)))
    return f"{sec}秒前" if sec < 90 else f"{sec // 60}分前" if sec < 5400 else f"{sec // 3600}時間前" if sec < 172800 else f"{sec // 86400}日前"


def one_line(text: str, n: int = 40) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[:n] + "…"


def _hm(ts) -> str:
    """時刻：今日なら「14:05」・ほかの日は「12/23 07:23」（日本時間）。"""
    t = load("logic").fmt_jst(ts)
    return t[6:] if t[:5] == load("logic").fmt_jst(time.time())[:5] else t


# ---- いまの本当の状態（health の表だけで決める）。1 行目に、止まっているもの・人の手が要るもの
STALE_SEC = 20 * 60      # 常駐の「生きているしるし」が、これより長くとだえたら固まったとみる
JOBS = {"post": "投稿", "dm": "DM", "mention": "リプライ", "stats": "数字", "shadow": "シャドウバン"}


def what_to_do(name: str, why: str) -> str:
    """止まっているときに、オーナーがすること（いまあるボタンの名前で）。わけの文にもう書いてあれば空。"""
    if "チャットの暗証番号」" in why or "1 回だけ確かめる」" in why:
        return ""
    if "暗証番号" in why:
        return "「🔢 チャットの暗証番号」で 4 桁を入れてください"
    if "ログイン" in why:
        return "「🔑 ログイン（Cookie）」でログインし直してください"
    if name == "dm":
        return "それまでの DM は X アプリで見てください。もう一度ためすときは「🔁 1 回だけ確かめる」"
    return "もう一度ためすときは「🔁 1 回だけ確かめる」" if name == "x" else "「🧾 記録」を見てください"


def gate_text(name: str, h: dict) -> str:
    """休み・止まっているときの文（動いていれば空）。"""
    r = h.get(name) or {}
    why = one_line(r.get("why") or "わけは「🧾 記録」にあります", 110).rstrip("。")
    todo = what_to_do(name, why)
    if r.get("state") == "stopped":
        return f"⛔ **止まっています**（{_hm(r['since'])}から）：{why}" + (f"。{todo}" if todo else "")
    if r.get("state") == "rest":
        again = f"{_hm(r['next_at'])}にまた確かめます" if float(r.get("next_at") or 0) > time.time() else "このあとすぐ、また確かめます"
        return f"🟡 **休んでいます**（{_hm(r['since'])}から）：{why}。{again}" + (f"。{todo}" if todo and (name == "dm" or "ログイン" in why) else "")
    return ""


def job_text(name: str, sm: dict) -> str:
    """仕事 1 つの、いまの状態を 1 行で。"""
    s, st, h = sm["settings"], sm["status"], sm["health"]
    r = h.get(name) or {}
    if {"dm": not s.get("dm_enabled"), "mention": not s.get("mention_reply")}.get(name, r.get("state") == "off"):
        return "⚪ オフ"
    if name == "post" and s.get("post_hold"):
        return f"⛔ **投稿を止めています**：{one_line(s['post_hold'], 90)}（「⚙️ 設定」→「▶️ 投稿を再開」）"
    if gate := gate_text(name, h):
        return gate
    if gate_text("x", h):
        return "🟡 X につながるまで休みです"
    if name == "post":
        top, limit = sm["upcoming"][0]["at"] if sm["upcoming"] else 0, int(s.get("max_posts_day") or 0)
        if sm["today"] >= limit:
            return f"🟡 今日の上限（{limit}件）まで出しました。続きは明日です"
        late = bool(top) and time.time() - top > 30 * 60
        return (f"⚠️ **{_hm(top)}の予約がまだ出ていません**" if late else "🟢 動いています") + f"・今日 {sm['today']}件・最後 {_hm(sm['last_post'])}"
    if name == "shadow":
        sh = s.get("shadow") or {}
        return f"{SHADOW_JA.get(sh.get('level'), 'まだ確かめていません')}" + (f"・最後 {_hm(sh['at'])}" if sh.get("at") else "")
    last = r.get("last_ok") or {"dm": st.get("last_dm_check"), "mention": st.get("mention_checked")}.get(name)
    return ("🟢 動いています" + (f"・24時間の返信 {sm['dm_day']}件" if name == "dm" else "") + f"・最後 {_hm(last)}") if last else "➖ まだ確かめていません"


def state_lines(sm: dict, on: bool) -> list[str]:
    """パネルの上の部分：常駐・人の手が要るもの・仕事ごとの状態。"""
    s, st = sm["settings"], sm["status"]
    beat = float(st.get("heartbeat") or 0)
    if not sm["pid"]:
        why = st.get("stop_why") or ""
        out = ["🔴 **止まっています**" + (f"：{why}" if why else "（自動で起動し直します）" if on else "（「🔌」で動かす）"),
               "投稿・DM・リプライ・数字は、常駐が動くまで全部休みです。"]
    elif beat and time.time() - beat > STALE_SEC:
        out = [f"🟠 **返事がありません**（最後 {_hm(beat)}）。続くときは、自動で{'起こし直します' if on else '強く止めます（起こし直しません）'}"]
    elif not on:
        out = ["🟠 **止めている途中です**（いまの仕事の区切りで止まります）"]
    else:
        out = ["⏸ **一時停止中です**（「⏯」で再開。投稿も DM も休みです）" if s.get("paused") else "🟢 **Mac で動いています**"]
    out[0] += "　📝 下書きモード（投稿・送信しない）" if s.get("dry_run") else ""
    if x := gate_text("x", sm["health"]):
        out.append(f"X につなぐこと：{x}")
    elif st.get("logged_in") is False:
        out.append("⚠️ **X にログインしていません**（「🔑 ログイン（Cookie）」から）")
    if sm["unsure"]:
        out.append(f"❓ **出たか分からない投稿 {sm['unsure']}件**（「❓ 出たか答える」）")
    if sm["handoffs"] or sm["dm_items"]:
        out.append("📮 " + "・".join(t for t in (f"**要対応 {sm['handoffs']}件**" if sm["handoffs"] else "",
                                               f"返していない DM {sm['dm_items']}件" if sm["dm_items"] else "") if t) + "（「📮 要対応・未対応」）")
    if sm["pid"] and not s.get("paused"):
        out += [f"{ja}：{job_text(k, sm)}" for k, ja in JOBS.items()]
        names = load("health").NAMES      # ふだんは出さない仕事も、止まっているときだけ出す
        out += [f"{names.get(k, k)}：{g}" for k in sm["health"] if k != "x" and k not in JOBS and (g := gate_text(k, sm["health"]))]
    for c in sm["commands"][:3]:
        out.append(f"⏳ 頼みごと：{REQUESTS.get(c['kind'], c['kind'])}（{'しています' if c['state'] == 'running' else '順番待ち'}）")
    return out


def panel_text(on: bool) -> str:
    """管理パネル「🐦 X自動化」の中身（Discord のメッセージ1つに収める）。時刻は決まった形で出すので、書きかえなくても古くならない。"""
    if not installed():
        return ("X の予約投稿・DM自動返信（xbot）。**まだ Mac に移していません**（VPS で動いています）。\n"
                "移行は Claude が行います（予約・ルール・記録・画像・ログイン情報をそのまま移します）。")
    logic, sm = load("logic"), summary()
    s = sm["settings"]
    lines = [*state_lines(sm, on), "", ai_line(s), watch_line(s), f"\n**⏳ 予約 {sm['scheduled']}件**" + ("（近い順）" if sm["upcoming"] else "")]
    for p in sm["upcoming"]:
        rep = json.loads(p["repeat"]) if p.get("repeat") else None
        img = len(json.loads(p.get("images") or "[]"))
        row = (f"`#{p['id']}` {'🤖 ' if p.get('source') == 'ai' else ''}{logic.fmt_jst(p['at'])}" + (f"（🔁 {logic.describe_repeat(rep)}）" if rep else "")
               + (f" 🖼{img}" if img else "") + f"\n　{one_line(p['text'], 50) or '（画像だけ）'}")
        if len("\n".join([*lines, row])) > PANEL_MAX:      # 上の状態が長いときは、予約の行を減らす
            break
        lines.append(row)
    return "\n".join(lines)[:PANEL_MAX]


PANEL_MAX = 1850


def panel_sig(text: str) -> str:
    """パネルを書きかえるかを決める印（「最後 14:05」だけの変化は、すぐには書きかえない）。"""
    return re.sub(r"最後 [\d/: ]+", "", text)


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


def add_post(text: str, when: str, repeat: str = "", images: list[tuple[str, bytes]] = (), source: str | None = None) -> dict:
    """予約を1件足す。images は (ファイル名, 中身)。source はだれが入れたか（shop:… ai）。戻り値は {id, at, repeat}。"""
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
        pid = d.execute("INSERT INTO posts(text, images, at, created, repeat, source) VALUES(?,?,?,?,?,?)",
                        (text, json.dumps(names), at, time.time(), json.dumps(rep, ensure_ascii=False) if rep else None, source)).lastrowid
    return {"id": pid, "at": at, "repeat": rep}


def posts(limit: int = 15) -> list[dict]:
    """これから出る予約が先、そのあと新しい順の結果（定期の 1 回ごとの結果も出す）。"""
    plan = _q("SELECT * FROM posts WHERE state IN ('scheduled','posting') ORDER BY at, id LIMIT ?", (int(limit),))
    return plan + (results(limit - len(plan)) if len(plan) < limit else [])


def results(limit: int = 15, failed: bool = False) -> list[dict]:
    """出した結果（新しい順）。failed：失敗だけ。"""
    states = "('failed')" if failed else "('posted','dry','failed','canceled')"
    return _q(f"SELECT * FROM posts WHERE state IN {states} ORDER BY COALESCE(done_at, at) DESC, id DESC LIMIT ?", (int(limit),))


def post(pid: int) -> dict | None:
    rows = _q("SELECT * FROM posts WHERE id=?", (int(pid),))
    return rows[0] if rows else None


def post_text(p: dict, n: int = 120) -> str:
    logic = load("logic")
    rep = json.loads(p["repeat"]) if p.get("repeat") else None
    img = len(json.loads(p.get("images") or "[]"))
    out = (f"`#{p['id']}` {'🤖 ' if p.get('source') == 'ai' else ''}{STATE_JA.get(p['state'], p['state'])}　{logic.fmt_jst(p['at'] if p['state'] in ('scheduled', 'posting') else p.get('done_at') or p['at'])}"
           + ("（🔁 定期の回）" if p.get("parent") else "") + (f"（🔁 {logic.describe_repeat(rep)}）" if rep else "") + (f"　🖼 {img}枚" if img else ""))
    if p.get("error") and p["state"] in ("failed", "scheduled"):
        out += f"\n　⚠️ {one_line(p['error'], 80)}"
    return out + f"\n　{one_line(p['text'], n) or '（画像だけ）'}"


RUN_BUSY = {"waiting": "一度つまずいて、やり直しを待っています。先に「⛔ 取り消す」を押してください。",
            "preparing": "いま出すところです。終わってから、もう一度お試しください。",
            "submitting": "もう投稿ボタンを押したところです。終わってから、もう一度お試しください。",
            "verifying": "X に出たかを確かめているところです。少し待ってから、もう一度お試しください。",
            "needs_check": "出たか分からない回が残っています。先に「❓ 出たか答える」で答えてください。"}


def _busy(d, pid: int, states=tuple(RUN_BUSY)) -> str:
    """この予約（か、その回の結果）に、終わっていない実行があれば、そのわけ。"""
    r = d.execute(f"SELECT state FROM runs WHERE (post_id=? OR child=?) AND state IN ({','.join('?' * len(states))}) ORDER BY id DESC LIMIT 1",
                  (pid, pid, *states)).fetchone()
    return RUN_BUSY[r["state"]] if r else ""


def post_op(pid: int, op: str) -> str:
    """予約の 取り消し（cancel）・もう一度予約（retry）・削除（delete）。戻り値は結果の文。"""
    store, logic, pid = load("store"), load("logic"), int(pid)
    row = post(pid)
    if not row:
        raise ValueError("その予約は見つかりません。")
    if op == "cancel":
        if row["state"] not in ("scheduled", "posting"):
            raise ValueError("予約中のものだけ取り消せます。")
        got = load("posting").cancel(pid)
        if got == "none" or (got == "pressed" and not row["repeat"]):
            raise ValueError("もう出るところでした。投稿ボタンを押したあとなので、取り消せません。" if got == "pressed" else "もう終わっているので、取り消すものがありません。")
        return (f"#{pid} は、もう出るところでした。いまの回は X に出ます。次の回からは出ません。" if got == "pressed" else f"#{pid} の予約を取り消しました。") \
            + ("（定期投稿は「もう一度予約」で再開できます）" if row["repeat"] else "")
    with store.tx() as d:
        row = d.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        if not row:
            raise ValueError("その予約は見つかりません。")
        if why := _busy(d, pid):
            raise ValueError(why)
        if op == "retry":
            if row["state"] not in ("failed", "canceled", "dry"):
                raise ValueError("失敗・取り消し・下書きで確認したものだけ、もう一度予約できます。")
            if row["parent"]:      # 定期の 1 回分：記録は残し、同じ文を 1 回だけの予約として足す
                new = d.execute("INSERT INTO posts(text, images, at, created, source) VALUES(?,?,?,?,?)",
                                (row["text"], row["images"], time.time(), time.time(), row["source"])).lastrowid
                return f"#{new} として、同じ文をもう一度予約しました（今すぐ・1 回だけ）。"
            at = max(time.time(), row["at"])
            if row["repeat"]:
                at = logic.next_time(json.loads(row["repeat"]), time.time()) or at
            d.execute("UPDATE posts SET state='scheduled', tries=0, error=NULL, at=? WHERE id=?", (at, pid))
            return f"#{pid} をもう一度予約しました（{logic.fmt_jst(at)}）。"
        if op != "delete":
            raise ValueError("その操作はできません。")
        if row["state"] == "posting":
            raise ValueError("投稿の途中です。少し待ってから、もう一度お試しください。")
        if (row["state"] == "posted" and time.time() - float(row["done_at"] or 0) < KEEP_POSTED
                and not d.execute("SELECT 1 FROM runs WHERE post_id=? OR child=?", (pid, pid)).fetchone()):      # 実行の表がある投稿は、そちらで数える
            raise ValueError("投稿ずみの記録は、1日の上限を数えるのに使うので、2日たってから消せます。")
        used = {n for r in d.execute("SELECT images FROM posts WHERE id!=? AND state!='posted'", (pid,)) for n in json.loads(r["images"] or "[]")}
        d.execute("DELETE FROM posts WHERE id=?", (pid,))      # 定期の、これまでの結果（子の行）は残す：今日の投稿の数・間隔の計算に使う
    for n in json.loads(row["images"] or "[]"):
        if n not in used:
            try:
                os.remove(os.path.join(store.UPLOAD_DIR, os.path.basename(n)))
            except OSError:
                pass
    return f"#{pid} を削除しました（X に投稿済みのものは、X 上では消えません）。"


KEEP_POSTED = 2 * 86400


def edit_post(pid: int, text: str | None = None, when: str = "", repeat: str | None = None) -> str:
    """予約の本文・日時・くり返しを変える（空欄の項目は変えない。くり返しは「なし」で1回だけに）。"""
    store, logic, pid = load("store"), load("logic"), int(pid)
    with store.tx() as d:      # 読んでから書くまでを 1 つにする（そのあいだに常駐が次の回へ進めた時刻を、前に戻さない）
        row = d.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        if not row:
            raise ValueError("その予約は見つかりません。")
        going = _busy(d, pid, ("submitting", "verifying"))
        if row["state"] == "posting" and (str(when or "").strip() or str(repeat or "").strip() or not _busy(d, pid, ("waiting", "preparing"))):      # 押す前なら、文だけは直せる
            raise ValueError(going or _busy(d, pid) or "もう出るところでした。いまは変えられません。")
        if row["state"] not in (*EDITABLE, "posting") or row["parent"]:
            raise ValueError("もう出た回の記録は変えられません。")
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
        d.execute("UPDATE posts SET text=?, at=?, repeat=?, error=NULL WHERE id=?",
                  (new_text, at, json.dumps(rep, ensure_ascii=False) if rep else None, pid))
    return (f"#{pid} を保存しました（{'🔁 ' + logic.describe_repeat(rep) + '・次回 ' if rep else ''}{logic.fmt_jst(at)}）。"
            + ("いまの回はもう押したので前の文のままです。次の回から変わります。" if going else ""))


# ---- 出たか分からない投稿（押したあと、X に出たかを確かめられなかったもの）
def unsure(limit: int = 15) -> list[dict]:
    return _q("SELECT id, post_id, text, submit_at, error FROM runs WHERE state='needs_check' ORDER BY id DESC LIMIT ?", (int(limit),))


def unsure_text(r: dict) -> str:
    return f"`#{r['post_id']}` {load('logic').fmt_jst(r['submit_at'])}に押した投稿\n　{one_line(r['text'], 120) or '（画像だけ）'}"


def resolve(run_id: int, posted: bool) -> str:
    """オーナーの答え（出ていた／出ていない）を残す。"""
    if not load("posting").resolve(int(run_id), bool(posted), "Discord"):
        raise ValueError("その投稿は、もう答えがついています。")
    return ("「出ていた」にしました。投稿ずみとして数えます。" if posted
            else "「出ていない」にしました。もう一度出すときは「📋 予約の一覧・操作」→「⚠️ 失敗だけ」から「🔁 もう一度予約」。")


# ---------------------------------------------------------------- お店の出来事を X に・見張り（2026-12-07）
SHADOW_JA = {"ok": "✅ 問題なし", "warn": "⚠️ 気配あり", "bad": "🚨 疑いが強い"}


def watch_line(s: dict) -> str:
    ck, pf = s.get("invite_check") or {}, s.get("profile_invite") or {}
    out = []
    if ck:
        out.append(f"🔗 X に出している招待リンク：{'✅ 使えます' if ck.get('ok') else '⚠️ **切れています**（自動で更新します）'}"
                   + (f"　プロフィール：{'✅' if pf.get('ok') else '⚠️ 未確認'}" if pf else ""))
    on = [k for k, v in (s.get("auto_shop") or {}).items() if v]
    out.append("🏪 お店の自動投稿：" + ("・".join(SHOP_JA.get(k, k) for k in on) if on else "オフ")
               + f"　✍️ 言い換え：{'オン' if s.get('ai_rewrite') else 'オフ'}")
    return "\n".join(out)


def invite_note(shop_url: str) -> str:
    """「X限定」の招待の人数が、いま X に出しているリンクの数かどうか（招待は 2 つあるので、必ず書く）。"""
    logic, inv = load("logic"), load("invite")
    now_url = inv.current(settings(), time.time())
    if not now_url:
        return ""
    if logic.invite_code(now_url) == logic.invite_code(shop_url):
        return "-# 上の人数は、いま X の投稿・プロフィールに出しているリンクの数です。"
    return ("⚠️ 上の人数は、お店が作った「X限定」のリンクだけの数です。いま X の投稿・プロフィールに出しているのは**別のリンク**なので、"
            "そこから入った人は入っていません。")


SHOP_JA = {"news": "お知らせ", "stock": "入荷", "review": "実績", "pause": "受付停止", "coupon": "クーポン"}


def shop_on(kind: str) -> bool:
    return installed() and bool((settings().get("auto_shop") or {}).get(kind, True))


def queue_shop_post(kind: str, text: str) -> dict | None:
    """お店の出来事を、X の「今すぐ」の予約として入れる（常駐が1分以内に投稿・下書きモードや上限は予約と同じ）。"""
    if not shop_on(kind):
        return None
    return add_post(text, "今すぐ", source="shop:" + kind)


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


def _num(v) -> str:
    return "—" if v is None else f"{v:,}"      # 読めなかった数字は 0 と書かない


def insights_text() -> str:
    rows = _q("SELECT at, summary, tips, best_hours, n FROM insights ORDER BY id DESC LIMIT 1")
    stats = _q("SELECT text, views, likes, replies, reposts FROM post_stats WHERE posted>? AND views IS NOT NULL AND COALESCE(pinned,0)=0 ORDER BY views DESC LIMIT 5",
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
            f"・👁 {r['views']:,}・❤️ {_num(r['likes'])}・💬 {_num(r['replies'])}・🔁 {_num(r['reposts'])}｜{one_line(r['text'], 50)}" for r in stats))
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
            "AI がだめなときも「📮 要対応」にして、決まった文は送らない。投稿：予約のあいだに、時刻を散らしてふつうのつぶやきを入れる（上限・下書きモードは予約と同じ）。")[:3900]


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
    return add_post(text, "今すぐ", source="ai")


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


def open_items(limit: int = 25) -> list[dict]:
    """要対応（handoffs）と、自動では返していない DM（dm_items）を 1 つの一覧に。要対応が先・新しい順。key は「h:番号」「i:番号」。"""
    return _q("SELECT 'h:' || id AS key, 0 AS k, who, snippet, '' AS why, at FROM handoffs WHERE done=0 "
              "UNION ALL SELECT 'i:' || id, 1, who, snippet, why, at FROM dm_items WHERE done=0 ORDER BY k, at DESC LIMIT ?", (int(limit),))


def item_text(r: dict) -> str:
    return (f"{'📮 要対応' if r['key'][0] == 'h' else '✉️ 返していない'}　{load('logic').fmt_jst(r['at'])}　{one_line(r['who'] or '（名前は分かりません）', 24)}"
            + (f"（{one_line(r['why'], 40)}）" if r.get("why") else "") + f"\n　{one_line(r['snippet'], 90) or '（文字がありません）'}")


def _picked(keys):
    """「h:12」「i:34」→ (表の名前, 番号)。"""
    for k in keys:
        kind, _, num = str(k).partition(":")
        if kind in ("h", "i") and num.isdigit():
            yield "handoffs" if kind == "h" else "dm_items", int(num)


def back_to_auto(keys) -> str:
    """選んだものの会話を、自動返信へ戻す。次に来た DM から自動で返す（「停止」と言われた会話は戻さない）。"""
    now = time.time()
    with load("store").tx() as d:
        n = 0
        for table, num in _picked(keys):
            n += d.execute(f"UPDATE dm_convs SET owner='auto', until=?, updated=? WHERE owner IN ('human','handoff') "
                           f"AND conv=(SELECT conv FROM {table} WHERE id=?)", (now, now, num)).rowcount
    if not n:
        raise ValueError("戻す会話はありません（もう自動か、相手に「停止」と言われた会話です）。")
    return f"{n}つの会話を、自動返信に戻しました。次に来た DM から自動で返します。"


def items_done(keys) -> str:
    """選んだものを「対応ずみ」にする。会話は、人が対応中のまま（自動に戻すのは back_to_auto）。"""
    n = 0
    with load("store").tx() as d:
        for table, num in _picked(keys):
            n += d.execute(f"UPDATE {table} SET done=1 WHERE id=? AND done=0", (num,)).rowcount
    if not n:
        raise ValueError("もう対応ずみになっています。")
    return f"{n}件を「対応ずみ」にしました。"


def handoff_done(hid: int) -> str:
    with load("store").db() as d:
        n = d.execute("UPDATE handoffs SET done=1 WHERE id=?", (int(hid),)).rowcount
    if not n:
        raise ValueError("見つかりません。")
    return f"要対応 #{hid} を「対応済み」にしました。"


# ---------------------------------------------------------------- 記録・お知らせ
def events_after(last_id: int, limit: int = 50) -> list[dict]:
    return _q("SELECT id, at, level, kind, msg FROM events WHERE id>? ORDER BY id LIMIT ?", (int(last_id), int(limit)))


def last_event_id() -> int:
    r = _q("SELECT MAX(id) AS m FROM events")
    return int(r[0]["m"] or 0)


def worth_notifying(e: dict) -> bool:
    """オーナーに知らせる記録：止まった・直った（health）・失敗（error）・要対応・人の手が要ること（warn）。
    うまくいった投稿・1 件ずつの返事・学びは知らせない（投稿は 1 日 1 回のまとめに入れる）。"""
    if e["level"] == "error" or e["kind"] in ("handoff", "health"):
        return True
    return e["level"] == "warn" and e["kind"] in ("post", "login", "shadow", "watch")


def event_line(e: dict) -> str:
    icon = "📮" if e["kind"] == "handoff" else {"error": "❌", "warn": "⚠️"}.get(e["level"], "🐦")
    msg = one_line(e["msg"], 160)
    return f"{'' if e['kind'] == 'health' else icon + ' '}{load('logic').fmt_jst(e['at'])}　{msg}"      # health の文は、自分で印を持っている


def recent_events(limit: int = 20) -> list[dict]:
    return list(reversed(_q("SELECT id, at, level, kind, msg FROM events ORDER BY id DESC LIMIT ?", (int(limit),))))


def history_text() -> str:
    """「🧾 記録」：頼みごとの結果と、最近の記録。"""
    cmds = _q("SELECT * FROM commands WHERE done IS NOT NULL ORDER BY done DESC LIMIT 5")
    out = [f"{load('logic').fmt_jst(c['done'])}　{one_line(command_line(c)[0], 160)}" for c in cmds]
    return (("**頼みごとの結果（新しい順）**\n" + "\n".join(out) + "\n\n") if out else "") + "**記録（下が新しい）**\n" \
        + ("\n".join(event_line(e) for e in recent_events(18)) or "記録はありません。")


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


# ---------------------------------------------------------------- お知らせを届ける・見張り（ボットが 30 秒ごとに呼ぶ）
NOTICE_MAX = 10          # 1 通に載せる記録の数。これより多い・古いものが混ざるときは、まとめて 1 通にする
NOTICE_OLD = 3600
RETRY_SEC = 300          # 届かなかったお知らせを、もう一度送るまで
DIGEST_HOUR = 21         # 1 日のまとめを送る時刻（日本時間）


async def deliver(bot, text: str, view=None) -> bool:
    """X のお知らせを届ける：専用チャンネル（管理者だけ）→ だめなら管理者へ DM。届いたときだけ True。"""
    import discord
    kw = {"view": view} if view is not None else {}
    cid = int(bot.settings.get("xbot_channel") or 0)
    if cid:
        try:
            ch = bot.get_channel(cid) or await bot.fetch_channel(cid)
            bot.ensure_private(ch, "xbot")
            await ch.send(text[:1900], allowed_mentions=discord.AllowedMentions.none(), **kw)
            return True
        except Exception as e:  # noqa: BLE001  消えた・送れない・ほかの人に見える → DM へ
            log.warning("xbot: 専用チャンネルに送れません（%s）。DM で送ります", type(e).__name__)
    sent = False
    for o in bot.cfg.owners:
        sent = bool(await bot.dm(int(o), text[:1900], **kw)) or sent
    return sent


def notice_text(events: list[dict], now: float) -> str:
    """お知らせの文（1 通）。長く止まっていたあとは、古い記録を 1 件ずつ並べず、件数といまの状態だけにする。
    一度に多いときは、一覧のボタンで全部見られる「要対応」より、ほかの記録を先に載せる。載らない分は件数を書く。"""
    h = load("health").all()
    stopped = [f"・{load('health').NAMES.get(k, k)}：{gate_text(k, h)}" for k, r in h.items() if r["state"] == "stopped"]
    old = now - events[0]["at"] > NOTICE_OLD
    if len(events) > NOTICE_MAX or old:
        rows = sorted(reversed(events), key=lambda e: e["kind"] == "handoff")      # ほかの記録 → 要対応（それぞれ新しい順）
        n = 3 if old else NOTICE_MAX
        out = [f"🐦 **X自動化**：お知らせ {len(events)}件をまとめました。", *(event_line(e) for e in rows[:n])]
        if rest := rows[n:]:
            hand = sum(e["kind"] == "handoff" for e in rest)
            out.append(f"ほかに {len(rest)}件（" + "・".join(t for t in (f"要対応 {hand}件は「📮 要対応・未対応」" if hand else "",
                                                                    f"{len(rest) - hand}件は「🧾 記録」" if len(rest) > hand else "") if t) + "）")
    else:
        out = ["🐦 **X自動化**", *(event_line(e) for e in events)]
        stopped = stopped if any(e["kind"] == "health" and e["level"] == "error" for e in events) else []
    return "\n".join(out + (["**いま止まっているもの**", *stopped] if stopped else []))[:1900]


def digest_text(now: float) -> str:
    """1 日のまとめ（この 24 時間）。"""
    t = now - 86400
    n = _q("SELECT (SELECT COUNT(*) FROM posts WHERE state='posted' AND done_at>=?) AS posted, (SELECT COUNT(*) FROM runs WHERE state='failed' AND done_at>=?) AS failed, "
           "(SELECT COUNT(*) FROM runs WHERE state IN ('skipped','expired') AND COALESCE(done_at, created)>=?) AS skipped, "
           "(SELECT COUNT(*) FROM mentions WHERE action='reply' AND at>=?) AS mention", (t, t, t, t))[0]
    sm = summary()
    out = [f"🐦 **X のまとめ（この 24 時間）**\n投稿 {n['posted']}件・失敗 {n['failed']}件・休んだ回 {n['skipped']}件",
           f"DM の返信 {sm['dm_day']}件・リプライの返事 {n['mention']}件"]
    h = sm["health"]
    out += [f"{load('health').NAMES.get(k, k)}：{g}" for k in h if (g := gate_text(k, h))]
    todo = [f"要対応 {sm['handoffs']}件" if sm["handoffs"] else "", f"返していない DM {sm['dm_items']}件" if sm["dm_items"] else "",
            f"出たか分からない投稿 {sm['unsure']}件" if sm["unsure"] else ""]
    if any(todo):
        out.append("📮 あなたの対応を待っているもの：" + "・".join(x for x in todo if x))
    return "\n".join(out)[:1900]


class Watch:
    """常駐の見張りとお知らせ（ボット 1 つに 1 つ）。
    - 止まっていたら起こす ／ 固まっていたら（生きているしるしが 20 分とだえた）止めて起こし直す（1 時間に 2 回まで）
    - 「止める」のあとも固まったまま残っていたら、強く止めて片づける（起こし直さない）
    - 動いている版が current と違えば、投稿中でないときに入れ替える
    - お知らせは、届いたと分かってから「知らせた」と覚える"""
    START_GAP = 120      # 起動し直すのは、前に起動してからこの秒数あと（すぐ落ちるときに連打しない）
    STALE_HOLD = 90      # とだえたと気づいてから、もう少し待つ（Mac がスリープから戻った直後を、固まったと間違えない）
    REVIVE_MAX = 2

    def __init__(self, bot):
        self.bot, self.job, self.started, self.stale, self.swapped, self.retry_at = bot, None, 0.0, None, "", 0.0
        self.sig, self.text, self.drawn = None, "", 0.0

    async def run(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        try:
            await self.keep_alive(now)
        except Exception:  # noqa: BLE001  起動の失敗で、お知らせまで止めない
            log.exception("xbot: watch failed")
        await self.tell(now)

    # ---- 常駐
    async def _say(self, level: str, msg: str, key: str = "", every: float = 6 * 3600) -> None:
        """記録に残す（お知らせは tell が届ける）。key つきは、every 秒に 1 回まで（ボットの再起動をまたいで覚える）。"""
        told = dict(self.bot.settings.get("xbot_told") or {})
        if key:
            if time.time() - float(told.get(key) or 0) < every:
                return
            self.bot.settings.set("xbot_told", {**told, key: time.time()})
        await asyncio.to_thread(load("store").log, level, "watch", msg)

    async def start(self, now: float) -> bool:
        self.started = now
        try:
            pid = await asyncio.to_thread(start_worker)
        except NotReady as e:      # 用意ができるまで、知らせるのは 1 回だけ
            await self._say("error", str(e), "not_ready:" + str(e)[:60], every=10 * 365 * 86400)
            return False
        except OSError as e:
            await self._say("error", f"常駐を起動できませんでした（{type(e).__name__}）", "start")
            return False
        self.bot.settings.set("xbot_told", {k: v for k, v in (self.bot.settings.get("xbot_told") or {}).items() if not k.startswith("not_ready")})
        log.warning("free: xbot worker started (%s)", pid)
        return True

    async def keep_alive(self, now: float) -> None:
        if self.job and not self.job.done():
            return
        info = await asyncio.to_thread(worker_info)
        if not info:
            self.stale = None
            if self.bot.settings.get("xbot_on") and now - self.started >= self.START_GAP:
                if self.started and now - self.started < 15 * 60:
                    await self._say("error", "常駐が、起動してもすぐ止まります。Claude に「xbot のログを見て」と頼んでください", "crash")
                await self.start(now)
            return
        st = (await asyncio.to_thread(settings)).get("status") or {}
        if now - max(float(st.get("heartbeat") or 0), info[1]) > STALE_SEC:
            self.stale = self.stale or time.monotonic()
            if time.monotonic() - self.stale >= self.STALE_HOLD:
                self.stale = None
                self.job = asyncio.create_task(self.revive(now, str(st.get("doing") or "")) if self.bot.settings.get("xbot_on") else self.clear())
            return
        self.stale = None
        if not self.bot.settings.get("xbot_on"):      # 止めている途中：返事があるうちは、強く止めない
            return
        want = await asyncio.to_thread(code_version)
        if want and want != st.get("version") and want != self.swapped and now - info[1] > 60 and not await asyncio.to_thread(posting_now):
            self.job = asyncio.create_task(self.swap(want))

    async def revive(self, now: float, doing: str) -> None:
        """固まった常駐を止めて、起こし直す。続くときは、止めたままにして知らせる。"""
        done = [t for t in self.bot.settings.get("xbot_revives") or [] if now - t < 3600]
        what = f"（最後の仕事：{one_line(doing, 30)}）" if doing else ""
        give_up = len(done) >= self.REVIVE_MAX
        self.bot.settings.set("xbot_revives", done + ([] if give_up else [now]))
        if give_up:
            why = f"1時間に{self.REVIVE_MAX}回起こし直しても、また返事がなくなりました{what}"
            self.bot.settings.set("xbot_on", False)
            await asyncio.to_thread(load("store").update_status, stop_why=why + "。「🔌」でもう一度動かせます")
            await self._say("error", f"常駐を止めました。{why}。「🔌 Mac で動かす／止める」でもう一度動かせます")
        else:
            await self._say("warn", f"常駐が{STALE_SEC // 60}分返事をしなかったので、起こし直します{what}")
        stopped = await asyncio.to_thread(stop_worker, 90, True)
        if not stopped:
            await self._say("error", "固まった常駐を止められませんでした。Mac の再起動がいるかもしれません", "stuck")
        elif self.bot.settings.get("xbot_on"):      # 待っているあいだに、オーナーが止めていないか
            await self.start(time.time())

    async def clear(self) -> None:
        """「止める」と言われたのに固まって残っている常駐を、強く止めて片づける。"""
        if await asyncio.to_thread(stop_worker, 90, True):
            await self._say("warn", f"止めるように伝えた常駐が{STALE_SEC // 60}分返事をしなかったので、強く止めました（起こし直していません）")
        else:
            await self._say("error", "固まった常駐を止められませんでした。Mac の再起動がいるかもしれません", "stuck")

    async def swap(self, want: str) -> None:
        """新しい版に入れ替える（止まるのは、いまの仕事の区切り。強くは止めない）。"""
        await self._say("info", f"新しい版（{want}）に入れ替えます")
        if await asyncio.to_thread(stop_worker, 600) and self.bot.settings.get("xbot_on") and await self.start(time.time()):
            self.swapped = want

    # ---- お知らせ
    async def tell(self, now: float) -> None:
        b = self.bot.settings
        await self._backup_note()
        seen, last = b.get("xbot_event_seen"), await asyncio.to_thread(last_event_id)
        if seen is None or int(seen) > last:      # はじめて（いまある記録は知らせない）・台帳を戻したとき
            b.set("xbot_event_seen", last)
            seen = last
        if now < self.retry_at:
            return
        rows = await asyncio.to_thread(events_after, int(seen), 2000) if last > int(seen) else []
        news = [e for e in rows if worth_notifying(e)]
        if news and not await self._send(await asyncio.to_thread(notice_text, news, now), now, news):
            return
        if rows:
            b.set("xbot_event_seen", int(rows[-1]["id"]))
        day = load("logic").fmt_jst(now)
        if b.get("xbot_on") and int(day[6:8]) >= DIGEST_HOUR and b.get("xbot_digest") != day[:5]:
            if await self._send(await asyncio.to_thread(digest_text, now), now):
                b.set("xbot_digest", day[:5])

    async def _send(self, text: str, now: float, events=()) -> bool:
        from discord_free import admin
        ok = await deliver(self.bot, text, admin.x_notice_view(events))
        self.retry_at = 0.0 if ok else now + RETRY_SEC
        if not ok:
            log.warning("xbot: お知らせを届けられませんでした（%s秒後にもう一度）", RETRY_SEC)
        return ok

    async def _backup_note(self) -> None:
        """バックアップに入らなかった X のデータがあれば、中身が変わったときに 1 回知らせる。全部入ったら忘れる（また起きたら知らせる）。"""
        from discord_free import maclink
        key, text = maclink.xbot_note()
        if key is None or key == (self.bot.settings.get("xbot_backup_told") or ""):
            return
        self.bot.settings.set("xbot_backup_told", key)
        if key:
            await self._say("warn", text)

    # ---- パネル
    async def redraw(self, now: float | None = None) -> None:
        """パネルの文が変わったら書きかえる（「最後 …」の時刻だけの変化は 10 分に 1 回まで）。"""
        now = time.time() if now is None else now
        text = await asyncio.to_thread(panel_text, bool(self.bot.settings.get("xbot_on")))
        sig = panel_sig(text)
        if sig != self.sig or (text != self.text and now - self.drawn >= 600):
            self.sig, self.text, self.drawn = sig, text, now
            await self.bot.refresh_panels({"xbot"})


LOGIN_MAX_SEC = 16 * 60      # ログインの作業が、始まってからこれより長いときは、固まったとみて待たない


def login_busy() -> bool:
    """いまログインの取り込み・暗証番号の作業の途中か（常駐が status に、始めた時刻を書く。前の版は書かない）。"""
    at = float((settings().get("status") or {}).get("login_busy") or 0)
    return at > 0 and time.time() - at <= LOGIN_MAX_SEC


def posting_now() -> bool:
    """いま投稿・頼みごと・ログインの作業の途中か（入れ替えを待つため）。"""
    return login_busy() or bool(_q("SELECT 1 AS x FROM runs WHERE state IN ('preparing','submitting') UNION ALL SELECT 1 FROM commands WHERE state='running' LIMIT 1"))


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
