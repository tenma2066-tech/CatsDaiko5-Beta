"""予約投稿：予約（posts）→ 1 回ごとの実行（runs）→ 出たかの確認。

守ること：1 回の実行で、投稿ボタンを押すのは多くて 1 回。押す直前に「押した」と台帳に書き（_claim）、そのあと何が起きても自動では押し直さない。
- 実行の道：waiting → preparing → submitting（押した）→ posted ／ verifying（出たか見に行く）→ posted・failed・needs_check（人に聞く）
- submitting・verifying から waiting へ戻る道は無い。途中で落ちた実行は、次の tick（_orphans）が台帳を見て続きを決める
- 時間のかかること（AI・ブラウザ）は、台帳を押さえていない所でする"""
import hashlib
import json
import os
import random
import time

from . import ai, aiuse, control, health, logic, store
from .browser import Browser, Canceled, LayoutChanged, NotLoggedIn, Unsure

RETRY_SEC, RETRY_MAX = 600, 3      # 押す前の失敗は 10 分後にもう一度・3 回まで
LATE_GAP_SEC = 30 * 60             # 1 時間より遅れた 1 回だけの予約は、前の投稿から間をあける
LOOKS = (20, 180, 900)             # 押してから何秒後に、出たかを見に行くか
LOOK_LIMIT_SEC = 2 * 3600          # 休みや一時停止で見に行けないまま、これだけたったら人に聞く
PRESSED = ("submitting", "verifying", "posted", "needs_check")     # ボタンを押した（かもしれない）実行：1 日の数に入れる
NEEDS_TEXT = "出たか確かめられません。X を見て「出ていた／出ていない」を選んでください（自動では出し直しません）"
ABSENT_TEXT = "X に出ていませんでした（投稿ボタンは押しました）。出し直すときは「もう一度予約」"
LIMIT_TEXT = "1日の投稿数の上限のため、今回は休みました"
EXPIRED_TEXT = "時刻を大きく過ぎたので出していません"
CHILD = {"posted": "posted", "dry": "dry", "failed": "failed", "needs_check": "failed"}      # 実行の結果 → posts の state


# ---------------------------------------------------------------- 台帳
def _run(d, run_id):
    return d.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()


def _post(d, post_id):
    return d.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()


def _rep(raw):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _src(p) -> str:
    """予約の中身のしるし（準備のあとに直されたかを見る）。"""
    return hashlib.sha256(f"{p['text']}\n{p['images']}".encode()).hexdigest()[:24]


def _gone(r, p) -> bool:
    """この実行のもとの予約が、取り消された・消された・時刻の決まりを変えられた。"""
    if p is None:
        return True
    if r["rep"]:
        return p["state"] == "canceled" or not p["repeat"] or _rep(p["repeat"]) != _rep(r["rep"])
    return p["state"] != "posting"


def _pressed_times(d, now):
    """最近 2 日に投稿した時刻。実行の表から数える（予約を消しても、今日の数は減らない）。実行の表ができる前の分だけ posts から。"""
    marks = ",".join("?" * len(PRESSED))
    new = d.execute(f"SELECT submit_at FROM runs WHERE dry=0 AND submit_at>=? AND state IN ({marks})", (now - 2 * 86400, *PRESSED)).fetchall()
    old = d.execute("SELECT done_at FROM posts WHERE state='posted' AND done_at>=? AND id NOT IN (SELECT child FROM runs WHERE child IS NOT NULL) "
                    "AND id NOT IN (SELECT post_id FROM runs)", (now - 2 * 86400,)).fetchall()
    return [r[0] for r in (*new, *old)]


def posted_times():
    with store.db() as d:
        return _pressed_times(d, time.time())


def _advance(d, p, now):
    """定期の予約を次の時刻へ進める（いつも scheduled のまま）。戻り値は次の時刻。"""
    try:
        nxt = logic.next_time(_rep(p["repeat"]), max(now, p["at"]))
    except (ValueError, TypeError, KeyError):
        nxt = None
    if nxt:
        d.execute("UPDATE posts SET state='scheduled', at=?, tries=0, error=NULL WHERE id=?", (nxt, p["id"]))
    else:
        d.execute("UPDATE posts SET state='failed', error='次の時刻を計算できませんでした' WHERE id=?", (p["id"],))
    return nxt


def _open_run(post_id, now):
    """時刻が来た予約から、その回の実行を 1 つ作る。定期の親は同時に次の回へ進める。戻り値は実行の番号（作らなければ None）。"""
    with store.tx() as d:
        p = d.execute("SELECT * FROM posts WHERE id=? AND state='scheduled' AND at<=?", (post_id, now)).fetchone()
        if not p:
            return None
        slot = p["at"]
        old = d.execute("SELECT * FROM runs WHERE post_id=? AND slot=?", (post_id, slot)).fetchone()
        if old and p["repeat"]:                 # この回はもう作ってある（同時の編集で時刻が戻った など）
            _advance(d, p, now)
            return None
        if old and old["submit_at"]:            # この時刻の分は、もう押してある
            d.execute("UPDATE posts SET state=?, error=? WHERE id=?", (CHILD.get(old["state"], "posting"), old["error"], post_id))
            return None
        if old:                                 # 押さずに終わった回と同じ時刻：時刻を少しずらした、新しい回にする
            slot = max(now, d.execute("SELECT MAX(slot) FROM runs WHERE post_id=?", (post_id,)).fetchone()[0] + 0.001)
        run_id = d.execute("INSERT INTO runs(post_id, slot, state, next_at, created, rep) VALUES(?,?,'waiting',?,?,?)",
                           (post_id, slot, now, now, p["repeat"] or None)).lastrowid
        if p["repeat"]:
            _advance(d, p, now)
        else:
            d.execute("UPDATE posts SET state='posting', error=NULL WHERE id=?", (post_id,))
        return run_id


def _settle(run_id, frm, state, error=None, shot=None, tweet_id=None, move_to=None, who_says=False):
    """実行を終わりの状態にし、posts にも結果を書く（ひとまとめ）。frm の状態でなければ何もしない。戻り値は前の実行の行（しなければ None）。
    定期は子の行に、1 回だけは親に書く。move_to＝親をその時刻の予約に戻す（上限の日）。who_says＝オーナーの答え。"""
    now = time.time()
    with store.tx() as d:
        r = _run(d, run_id)
        if not r or r["state"] not in frm:
            return None
        d.execute("UPDATE runs SET state=?, error=?, shot=COALESCE(?, shot), tweet_id=COALESCE(?, tweet_id), done_at=?, next_at=NULL WHERE id=?",
                  (state, error, shot, tweet_id, now, run_id))
        shot = shot or r["shot"]
        p, res = _post(d, r["post_id"]), CHILD.get(state) or ("failed" if error == LIMIT_TEXT else None)
        if not p:
            return r
        if r["rep"]:
            if res and r["child"]:
                d.execute("UPDATE posts SET state=?, error=?, shot=? WHERE id=?", (res, error, shot, r["child"]))
            elif res:
                child = d.execute("INSERT INTO posts(text, images, at, state, created, done_at, error, shot, parent) VALUES(?,?,?,?,?,?,?,?,?)",
                                  (r["text"] or p["text"], r["images"] if r["src"] else p["images"], r["slot"], res, now, r["submit_at"] or now,
                                   error, shot, p["id"])).lastrowid
                d.execute("UPDATE runs SET child=? WHERE id=?", (child, run_id))
            if res in ("posted", "dry"):
                d.execute("UPDATE posts SET done_at=?, shot=? WHERE id=?", (r["submit_at"] or now, shot, p["id"]))
        elif p["state"] == "posting" or (who_says and p["state"] == "failed" and not d.execute(
                "SELECT 1 FROM runs WHERE post_id=? AND id>?", (p["id"], run_id)).fetchone()):
            if move_to:
                d.execute("UPDATE posts SET state='scheduled', at=?, error=? WHERE id=?", (move_to, error, p["id"]))
            else:
                d.execute("UPDATE posts SET state=?, done_at=?, shot=?, error=? WHERE id=?",
                          (res or "canceled", (r["submit_at"] or now) if res else None, shot, error, p["id"]))
        return r


def _back(run_id, count, next_at=None):
    """押す前にやめた・失敗した実行を、やり直し待ちに戻す（押したあとの実行には効かない）。count＝失敗の回数に数える。"""
    with store.tx() as d:
        return d.execute("UPDATE runs SET state='waiting', next_at=?, tries=MAX(0, tries-?) WHERE id=? AND state='preparing'",
                         (next_at or time.time(), 0 if count else 1, run_id)).rowcount == 1


def _to_look(run_id, why=None, shot=None, refused=False) -> None:
    """押したが、出たか分からない：見に行く順番に入れる。"""
    now = time.time()
    with store.tx() as d:
        r = _run(d, run_id)
        if r and r["state"] in ("preparing", "submitting"):
            sent = r["submit_at"] or now
            d.execute("UPDATE runs SET state='verifying', submit_at=?, next_at=?, until=?, error=?, shot=COALESCE(?, shot), refused=? WHERE id=?",
                      (sent, max(now, sent + LOOKS[0]), now + LOOK_LIMIT_SEC, str(why or "")[:300] or None, shot, int(refused), run_id))


def _name(r) -> str:
    return f"#{r['post_id']}" + ("（定期）" if r["rep"] else "")


# ---------------------------------------------------------------- 途中で落ちたとき
def _orphans() -> None:
    """動いていないのに途中のままの実行（落ちた・台帳に書けなかった）。押す前ならやり直し、押したあとなら見に行く。"""
    with store.db() as d:
        rows = d.execute("SELECT * FROM runs WHERE state IN ('preparing', 'submitting')").fetchall()
    for r in rows:
        if r["state"] == "submitting":
            _to_look(r["id"], "投稿の途中で止まりました")
            store.log("warn", "post", f"{_name(r)} 投稿ボタンを押したあとで止まりました。出たかを確かめます（自動では押し直しません）")
        elif r["tries"] >= RETRY_MAX:
            _settle(r["id"], ("preparing",), "failed", "投稿の準備の途中で、くり返し止まりました")
            store.log("error", "post", f"{_name(r)} 準備の途中でくり返し止まったので、やめました")
        else:
            _back(r["id"], count=True)


def recover() -> None:
    """起動時：途中だった実行の続きを決める。実行の表が無かったころの「投稿中」も片づける。"""
    _orphans()
    now, done = time.time(), []
    with store.tx() as d:
        for p in d.execute("SELECT * FROM posts WHERE state='posting' AND parent IS NULL AND id NOT IN "
                           "(SELECT post_id FROM runs WHERE state IN ('waiting', 'verifying'))").fetchall():
            # 押す前か後か・どんな文だったかが残っていないので、人に聞く（出し直さない）
            cur = d.execute("INSERT OR IGNORE INTO runs(post_id, slot, state, text, images, created, submit_at, done_at, error, rep, src) "
                            "VALUES(?,?,'needs_check',?,?,?,?,?,?,?,'')",
                            (p["id"], p["at"], p["text"], p["images"], now, min(now, p["at"]), now, NEEDS_TEXT, p["repeat"] or None))
            if p["repeat"]:
                child = d.execute("INSERT INTO posts(text, images, at, state, created, done_at, error, parent) VALUES(?,?,?,'failed',?,?,?,?)",
                                  (p["text"], p["images"], p["at"], now, now, NEEDS_TEXT, p["id"])).lastrowid
                if cur.rowcount == 1:
                    d.execute("UPDATE runs SET child=? WHERE id=?", (child, cur.lastrowid))
                _advance(d, p, now)
            else:
                d.execute("UPDATE posts SET state='failed', error=? WHERE id=?", (NEEDS_TEXT, p["id"]))
            done.append(p["id"])
    for i in done:
        store.log("error", "post", f"#{i} は投稿の途中で止まっていました。{NEEDS_TEXT}")
    if "上限（" in str((store.get("status") or {}).get("note") or ""):      # 前の版が残した、終わった注意書き
        store.update_status(note="")


# ---------------------------------------------------------------- いまする仕事
def _late(repeat, source, slot, now) -> bool:
    return now - slot > logic.late_sec(repeat, source)


def _next(s, now):
    """いま、ブラウザを開いてする仕事（種類, 番号）。無ければ None。tick も post_waiting も、これだけで決める（片方だけが「ある」と言うと、ほかの仕事が進まない）。"""
    if s["paused"] or not health.allowed("x", now):
        return None
    with store.db() as d:
        r = d.execute("SELECT id FROM runs WHERE state='verifying' AND next_at<=? ORDER BY next_at LIMIT 1", (now,)).fetchone()
        if r:
            return "look", r["id"]
        if s.get("post_hold") or not health.allowed("post", now):
            return None
        times = _pressed_times(d, now)
        if not logic.can_post(times, now, int(s["max_posts_day"])):
            return None
        todo = [(r["slot"], r["id"], "run", r["rep"], r["source"]) for r in d.execute(
            "SELECT runs.*, posts.source FROM runs LEFT JOIN posts ON posts.id=runs.post_id WHERE runs.state='waiting' AND next_at<=?", (now,))]
        todo += [(p["at"], p["id"], "post", p["repeat"], p["source"]) for p in d.execute(
            "SELECT * FROM posts WHERE state='scheduled' AND at<=?", (now,))]
    last = max(times, default=0)
    for slot, i, kind, rep, source in sorted(todo, key=lambda t: (t[0], t[1])):
        if not _late(rep, source, slot, now) and (rep or now - slot <= logic.LATE_REPEAT_SEC or now - last >= LATE_GAP_SEC):
            return kind, i
    return None


def _tidy(s, now) -> None:
    """ブラウザを使わない片づけ：遅れすぎた回・上限の日の回・見に行けないままの確認。後ろの予約を止めない。"""
    x_open = not s["paused"] and health.allowed("x", now)
    with store.db() as d:
        full = (x_open and not s.get("post_hold") and health.allowed("post", now)
                and not logic.can_post(_pressed_times(d, now), now, int(s["max_posts_day"])))
        runs = d.execute("SELECT runs.*, posts.source FROM runs LEFT JOIN posts ON posts.id=runs.post_id WHERE runs.state='waiting'").fetchall()
        due = d.execute("SELECT * FROM posts WHERE state='scheduled' AND at<=? ORDER BY at, id", (now,)).fetchall()
        looks = [] if x_open else d.execute("SELECT * FROM runs WHERE state='verifying' AND until<?", (now,)).fetchall()
    todo = [(r["id"], _late(r["rep"], r["source"], r["slot"], now)) for r in runs if full or _late(r["rep"], r["source"], r["slot"], now)]
    for p in due:
        late = _late(p["repeat"], p["source"], p["at"], now)
        if late or full:
            todo.append((_open_run(p["id"], now), late))
    for run_id, late in todo:
        if run_id is not None:
            _skip(s, run_id, late, now)
    for r in looks:
        _ask_owner(r)


def _skip(s, run_id, late, now) -> None:
    with store.db() as d:
        r = _run(d, run_id)
        p = _post(d, r["post_id"])
    if _gone(r, p):
        _settle(run_id, ("waiting",), "canceled")
    elif r["rep"]:
        if _settle(run_id, ("waiting",), "skipped", None if late else LIMIT_TEXT):
            why = "時刻を大きく過ぎていた" if late else f"今日の投稿が上限（{s['max_posts_day']}件）に達した"
            store.log("info" if late else "warn", "post", f"{_name(r)}{logic.fmt_jst(r['slot'])} の回は、{why}ので休みました。次は {logic.fmt_jst(p['at'])}")
    elif late:
        if _settle(run_id, ("waiting",), "expired", EXPIRED_TEXT):
            store.log("warn", "post", f"{_name(r)} は{EXPIRED_TEXT}（予定は {logic.fmt_jst(r['slot'])}）。出すときは「もう一度予約」")
    elif str(p["source"] or "").startswith("shop") and _late(None, p["source"], r["slot"], logic.next_morning(now)):      # 入荷・受付停止など：翌朝には古い
        if _settle(run_id, ("waiting",), "expired", f"今日の投稿が上限（{s['max_posts_day']}件）に達し、翌朝では古くなるので出していません"):
            store.log("warn", "post", f"{_name(r)} は、今日の投稿が上限（{s['max_posts_day']}件）に達し、翌朝では古くなるので出していません（予定は {logic.fmt_jst(r['slot'])}）。出すときは「もう一度予約」")
    else:
        at = _morning(now)
        if _settle(run_id, ("waiting",), "skipped", f"今日の投稿が上限（{s['max_posts_day']}件）に達したので、{logic.fmt_jst(at)} に動かしました", move_to=at):
            store.log("warn", "post", f"{_name(r)} 今日の投稿が上限（{s['max_posts_day']}件）に達したので、{logic.fmt_jst(at)} に動かしました")


def _morning(now) -> float:
    """上限の日の予約を動かす先：翌朝 9:00。もう動かした分があれば、そのいちばん遅い時刻から間をあける（朝にまとめて出さない）。"""
    at = logic.next_morning(now)
    with store.db() as d:
        last = d.execute("SELECT MAX(at) FROM posts WHERE state='scheduled' AND at>=? AND at<? AND error LIKE '今日の投稿が上限（%'", (at, at + 86400)).fetchone()[0]
    return last + LATE_GAP_SEC if last else at


def post_waiting() -> bool:
    """いま本当に出せる予約か、見に行く確認があるか（DM や見回りの途中で、順番をゆずるため）。上限・一時停止・休みも見る。"""
    return _next(store.get_all(), time.time()) is not None


def tick(s=None) -> bool:
    """1 回分。片づけのあと、投稿か確認を 1 件だけする。ブラウザを使う仕事をしたら True。設定は、いつも読み直す（渡された s は古いことがある）。"""
    s, now = store.get_all(), time.time()
    _orphans()
    _tidy(s, now)
    job = _next(s, now)
    if not job:
        return False
    kind, i = job
    control.beat("look" if kind == "look" else "post")
    if kind == "look":
        _look(i)
        return True
    run_id = _open_run(i, now) if kind == "post" else i
    r = _prepare(s, run_id, now) if run_id is not None else None
    if r:
        _submit(r)
    return True


# ---------------------------------------------------------------- 準備と投稿
def _cannot(text, images) -> str:
    """待っても直らない、出せないわけ（無ければ空）。"""
    if any(not os.path.exists(os.path.join(store.UPLOAD_DIR, f)) for f in images):
        return "画像ファイルが見つかりません"
    if not text.strip() and not images:
        return "本文も画像もありません"
    return "本文が長すぎます" if logic.post_length(text) > logic.MAX_POST_LEN else ""


def _prepare(s, run_id, now):
    """出す準備（文と画像を決めて台帳に残す）。やり直しでは、前に決めた文をそのまま使う。戻り値は実行の行（出せなければ None）。"""
    why = ""
    with store.tx() as d:
        r = _run(d, run_id)
        if not r or r["state"] != "waiting":
            return None
        p = _post(d, r["post_id"])
        gone = _gone(r, p)
        if not gone:
            src = _src(p)
            new = r["src"] != src          # はじめて・途中で文や画像が直された
            text = logic.swap_invite(logic.render_text(p["text"], now), s.get("invite_override"), now) if new else r["text"]
            images = p["images"] or "[]" if new else r["images"]
            why = _cannot(text, _rep(images) or [])
            before = d.execute("SELECT error FROM runs WHERE post_id=? AND id<? ORDER BY id DESC LIMIT 1", (p["id"], run_id)).fetchone()
            if not why:
                d.execute("UPDATE runs SET state='preparing', tries=tries+1, dry=?, text=?, images=?, src=? WHERE id=?",
                          (1 if s["dry_run"] else 0, text, images, src, run_id))
    if gone:
        _settle(run_id, ("waiting",), "canceled")
        return None
    if why:                                 # 同じわけが続くとき、知らせるのは 1 回だけ
        _settle(run_id, ("waiting",), "failed", why)
        store.log("info" if before and before["error"] == why else "error", "post", f"{_name(r)} 出せませんでした：{why}")
        return None
    if new and r["rep"] and s.get("ai_rewrite") and ai.enabled() and text.strip():   # 定期の宣伝は、毎回言い回しを変える。1 つの回で 1 度だけ
        out = rewrite_text(s, p, text)
        if out != text and not _cannot(out, []):
            with store.tx() as d:
                d.execute("UPDATE runs SET text=? WHERE id=? AND state='preparing'", (out, run_id))
    with store.db() as d:
        r = _run(d, run_id)
    return r if r["state"] == "preparing" else None      # 言い換えの間に取り消された


def _claim(run_id) -> str:
    """押す直前の最後の確かめ。よければ「押した」（submitting）と書いて空を返す。だめなら、そのわけ。1 つの書きこみの中でするので、取り消しと行きちがわない。"""
    with store.tx() as d:
        r = _run(d, run_id)
        if not r or r["state"] != "preparing" or r["dry"]:
            return "canceled"
        p = _post(d, r["post_id"])
        if _gone(r, p):
            return "canceled"
        if _src(p) != r["src"]:
            return "edited"
        now_set = {k: json.loads(v) for k, v in d.execute("SELECT k, v FROM settings WHERE k IN ('paused', 'dry_run', 'post_hold')")}
        for key in ("paused", "dry_run", "post_hold"):
            if now_set.get(key, store.DEFAULTS[key]):
                return key
        if control.stop.is_set():
            return "stop"
        d.execute("UPDATE runs SET state='submitting', submit_at=? WHERE id=?", (time.time(), run_id))
    return ""


def _submit(r) -> None:
    """ブラウザで 1 回だけ出す。押す前の失敗だけやり直しに回し、押したあとは何があっても「見に行く」へ。"""
    run_id, dry, claim, res = r["id"], bool(r["dry"]), {"why": None}, None

    def before_send():
        claim["why"] = _claim(run_id)
        return claim["why"] == ""

    images = [os.path.join(store.UPLOAD_DIR, f) for f in _rep(r["images"]) or []]
    try:
        with Browser() as b:
            res = b.post(r["text"], images, dry, before_send=before_send)
            _record(r, res, dry)            # ブラウザを閉じる前に書く（閉じるところで固まっても、結果は残る）
    except Exception as e:  # noqa: BLE001
        text = f"{type(e).__name__}: {e}"[:300]
        if res is not None:                 # 出したあとの後片づけ・記録の失敗。途中のままなら、次の回が見に行く
            store.log("warn", "post", f"{_name(r)} 投稿のあとの片づけでつまずきました（{text}）")
        elif claim["why"] == "" or isinstance(e, Unsure):
            _to_look(run_id, e, getattr(e, "shot", None), refused=getattr(e, "refused", False))
            store.log("info", "post", f"{_name(r)} 投稿ボタンは押しましたが、出たか分かりません。このあと確かめます（自動では押し直しません）")
        elif isinstance(e, Canceled) and claim["why"]:
            if claim["why"] == "canceled":
                _settle(run_id, ("preparing",), "canceled")
                store.log("info", "post", f"{_name(r)} は取り消されたので、出していません")
            else:                           # 一時停止・下書き・投稿だけ停止・直された：回数に数えず、待つ
                _back(run_id, count=False)
        elif health.close_for(e, "post"):   # 全体の故障：この予約のせいにしない。門が開いたら同じ文で続ける
            _back(run_id, count=False)
            if isinstance(e, NotLoggedIn):
                store.update_status(logged_in=isinstance(e, LayoutChanged))
        elif r["tries"] < RETRY_MAX:
            if _back(run_id, count=True, next_at=time.time() + RETRY_SEC):
                store.log("warn", "post", f"{_name(r)} 失敗（{RETRY_SEC // 60}分後にもう一度）: {e}")
        elif _settle(run_id, ("preparing",), "failed", str(e)[:500]):
            store.log("error", "post", f"{_name(r)} {RETRY_MAX}回失敗したのでやめました: {e}")


def _record(r, res, dry) -> None:
    shot, tid = (res or {}).get("shot"), (res or {}).get("tweet_id")
    if dry:
        _settle(r["id"], ("preparing",), "dry", shot=shot)
        store.log("info", "post", f"{_name(r)} を下書きモードで確認しました（投稿していません）")
    elif tid:
        _settle(r["id"], ("submitting",), "posted", shot=shot, tweet_id=str(tid))
        store.log("info", "post", f"{_name(r)} を投稿しました")
    else:                                   # 番号が取れるまでは「投稿できた」と言わない
        _to_look(r["id"], shot=shot)
    health.ok("x")
    if dry or tid:                          # 番号が無いうちは、投稿の休みの回数を消さない（_look が決める）
        health.ok("post")
    store.update_status(logged_in=True, login_checked=time.time())


# ---------------------------------------------------------------- 出たかの確認
def _look(run_id) -> None:
    """自分の投稿の一覧を見て、出たかを確かめる。見つかれば posted、2 回「無い」なら failed、分からないままなら人に聞く。"""
    with store.db() as d:
        r = _run(d, run_id)
    got, val, closed = "unread", "", ""
    try:
        with Browser() as b:
            me = b.my_handle()
            got, val = b.find_my_post(me, r["text"], r["submit_at"], r["submit_at"] + 600) if me else ("unread", "自分のユーザー名が分かりません")
    except Exception as e:  # noqa: BLE001
        if got == "unread":
            val = f"{type(e).__name__}: {e}"
            closed = "" if isinstance(e, LayoutChanged) else health.close_for(e, "post")
    if closed == "x":                       # 断られた・ログイン切れ：回数に数えず、門が開くまで待つ（待ちすぎたら _tidy が人に聞く）
        return
    if got == "found":
        with store.db() as d:               # ほかの回の投稿を、この回の分と取りちがえない
            if d.execute("SELECT 1 FROM runs WHERE tweet_id=? AND id!=?", (str(val), run_id)).fetchone():
                got, val = "unread", "見つかった投稿は、ほかの回の分でした"
    if got == "found":
        if _settle(run_id, ("verifying",), "posted", tweet_id=str(val)):
            store.log("info", "post", f"{_name(r)} を投稿しました（あとから確かめました）")
        health.ok("x")
        h = health.get("post")
        if h["state"] == "ok" or r["submit_at"] > float(h["since"] or 0):      # 休みに入る前に押した分では、休みを消さない
            health.ok("post")
        return
    if got == "absent":
        health.ok("x")
    looks, absent, now = r["looks"] + 1, r["absent"] + (got == "absent"), time.time()
    if absent >= 2:
        if _settle(run_id, ("verifying",), "failed", ABSENT_TEXT):
            store.log("error", "post", f"{_name(r)} {ABSENT_TEXT}")
            _not_out(r)
        return
    if looks >= len(LOOKS):
        _ask_owner(r)
        return
    nxt = max(r["submit_at"] + LOOKS[looks], now + LOOKS[looks] - LOOKS[looks - 1])      # 遅れて見たときも、次までの間はつめない
    with store.tx() as d:
        d.execute("UPDATE runs SET looks=?, absent=?, next_at=?, error=? WHERE id=? AND state='verifying'",
                  (looks, absent, nxt, (r["refused"] and r["error"]) or str(val or "")[:300] or r["error"], run_id))


def _not_out(r) -> None:
    """押したのに出ていなかった：X が受けつけなかったなら 1 回で、わけが分からないなら 2 回続いたら、投稿を休む（続くほど長く）。"""
    with store.db() as d:                   # 新しく押した順。あとから押した分が出ているなら、投稿はできている
        last = [x["state"] for x in d.execute("SELECT state FROM runs WHERE dry=0 AND submit_at IS NOT NULL AND state IN ('posted', 'failed') "
                                              "ORDER BY submit_at DESC, id DESC LIMIT 2")]
    if last[:1] == ["failed"] and (r["refused"] or last == ["failed"] * 2):
        why = (r["refused"] and r["error"]) or "投稿ボタンを押しても、X に出ないことが続きました"
        health.fail("post", why, rest_sec=min(6 * 3600, health.REST_SEC * 2 ** min(6, int(health.get("post")["fails"]))))


def _ask_owner(r) -> None:
    if _settle(r["id"], ("verifying",), "needs_check", NEEDS_TEXT):
        store.log("error", "post", f"{_name(r)}（{logic.fmt_jst(r['submit_at'])} に押した分）{NEEDS_TEXT}")


# ---------------------------------------------------------------- 画面からの操作（お店のボットからも呼ぶ）
def cancel(post_id) -> str:
    """予約を取り消す。"canceled"＝止めた ／ "pressed"＝いまの回はもうボタンを押した（定期なら、次の回からは出ない）／ "none"＝取り消すものが無い。"""
    now = time.time()
    with store.tx() as d:
        p = _post(d, post_id)
        if not p:
            return "none"
        n = d.execute("UPDATE runs SET state='canceled', done_at=?, next_at=NULL WHERE post_id=? AND state IN ('waiting', 'preparing')", (now, post_id)).rowcount
        pressed = d.execute("SELECT 1 FROM runs WHERE post_id=? AND state IN ('submitting', 'verifying')", (post_id,)).fetchone()
        if p["state"] == "scheduled" or n:
            d.execute("UPDATE posts SET state='canceled', error=NULL WHERE id=?", (post_id,))
        return "pressed" if pressed else "canceled" if p["state"] == "scheduled" or n else "none"


def resolve(run_id, posted: bool, who="") -> bool:
    """「出たか分からない」への、オーナーの答え。もう答えが出ていれば False。「出ていない」でも、自動では出し直さない。"""
    ok = _settle(run_id, ("needs_check", "verifying"), "posted" if posted else "failed", None if posted else ABSENT_TEXT, who_says=True)
    if ok:
        store.log("info", "post", f"{_name(ok)} は「{'出ていた' if posted else '出ていない'}」と答えがありました" + (f"（{who}）" if who else ""))
    return ok is not None


# ---------------------------------------------------------------- AI
def rewrite_text(s, row, text):
    """宣伝文を AI に言い換えさせる。だめなら元の文（投稿は止めない）。"""
    with store.db() as d:
        recent = [r["text"] for r in d.execute("SELECT text FROM posts WHERE parent=? AND state IN ('posted','dry') "
                                               "ORDER BY id DESC LIMIT 5", (row["id"],))]
    try:
        out, yen = ai.rewrite_promo(text, s.get("ai_insights") or "", recent)
    except Exception as e:  # noqa: BLE001  言い換えのつまずきで、投稿は止めない
        aiuse.used("rewrite", getattr(e, "yen", 0), ok=False, why=str(e))
        store.log("warn", "ai", f"#{row['id']} {e}")
        return text
    aiuse.used("rewrite", yen)
    return out


def recent_texts(n=12):
    with store.db() as d:
        return [r["text"] for r in d.execute("SELECT text FROM posts WHERE state IN ('posted','dry','scheduled') AND text!='' "
                                             "ORDER BY COALESCE(done_at, at) DESC LIMIT ?", (n,))]


def _can_send(s, now) -> bool:
    return (not s["paused"] and not s.get("post_hold") and health.allowed("post", now)
            and logic.can_post(posted_times(), now, int(s["max_posts_day"])))


def ai_tick(s, now=None, rnd=random):
    """その日の AI 投稿の時刻を決め、時刻が来たら文を書かせて「今すぐの予約」として入れる（投稿は予約と同じ流れ・上限も同じ）。
    いま出せないとき（休み・上限など）は、AI を呼ばずに待つ。戻り値は入れた予約の id（無ければ None）。"""
    n = int(s.get("ai_posts_per_day") or 0)
    if n <= 0 or not ai.enabled():
        return None
    now = time.time() if now is None else now
    day = logic.jst_day_start(now)
    plan = s.get("ai_plan") or {}
    if plan.get("day") != day or int(plan.get("n") or 0) != n or plan.get("hours") != s.get("ai_hours"):
        try:
            hours = ai.parse_hours(s.get("ai_hours") or "9-23")
        except ValueError:
            hours = (9, 23)
        done = plan.get("done", []) if plan.get("day") == day else []
        times = ai.plan_times(max(0, n - len(done)), hours, day, now, rnd)
        plan = {"day": day, "n": n, "hours": s.get("ai_hours"), "times": times, "done": done}
        store.put("ai_plan", plan)
    due = [t for t in plan.get("times", []) if t <= now and t not in plan.get("done", [])]
    if not due or not _can_send(s, now):
        return None
    plan["done"] = plan.get("done", []) + due      # 先に「済み」にする（失敗しても同じ時刻で何度も書かせない）
    store.put("ai_plan", plan)
    try:
        text, yen = ai.write_post(s.get("ai_persona") or "", s.get("ai_topics") or "", s.get("ai_facts") or "",
                                  recent_texts(), ai.now_label(now))
    except ai.AIError as e:
        aiuse.used("post", getattr(e, "yen", 0), ok=False, why=str(e))
        store.log("warn", "ai", f"ふつうの投稿：{e}（今回は休み）")
        return None
    aiuse.used("post", yen)
    with store.db() as d:
        pid = d.execute("INSERT INTO posts(text, images, at, created, source) VALUES(?,?,?,?,'ai')",
                        (text, "[]", now, now)).lastrowid
    store.log("info", "ai", f"#{pid} 🤖 AI がふつうの投稿を書きました（このあと投稿します）")
    return pid
