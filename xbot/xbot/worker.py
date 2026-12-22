"""常駐プロセス：予約投稿・DM返信・ログイン画面の表示。systemd（xbot-worker.service）で動かす。"""
import json
import os
import random
import shutil
import signal
import subprocess
import time
import traceback

from . import ai, invite, logic, store
from .browser import Blocked, Browser, ChatLocked, DMBrowser, LayoutChanged, NotLoggedIn
from . import xlogin

TICK = 20                 # 何秒ごとに見るか
VNC_BIND = os.environ.get("XBOT_VNC_BIND", "127.0.0.1")   # noVNC（websockify）を待ち受けるIP
VNC_WEB_PORT = int(os.environ.get("XBOT_VNC_PORT", "6080"))
NOVNC_DIR = os.environ.get("XBOT_NOVNC_DIR", "/usr/share/novnc")
DISPLAY = ":99"

_stop = False


def _sig(*_):
    global _stop
    _stop = True


# ---------------------------------------------------------------------- 予約投稿
LATE_SEC = 3600          # これより遅れた予約は「たまっていた分」：くり返しは次の回へ、1回だけの予約は間をあけて出す
LATE_GAP_SEC = 30 * 60


def due_post():
    """いま出す予約（無ければ None）。止まっていたあとに、たまった分を続けて出さない（2026-12-23）。"""
    now = time.time()
    with store.db() as d:
        rows = d.execute("SELECT * FROM posts WHERE state='scheduled' AND at<=? ORDER BY at, id", (now,)).fetchall()
        last = d.execute("SELECT MAX(done_at) AS t FROM posts WHERE state='posted'").fetchone()["t"] or 0
    for row in rows:
        if row["repeat"] or now - row["at"] <= LATE_SEC or now - last >= LATE_GAP_SEC:
            return row
    return None


def skip_late(row) -> bool:
    """くり返しの予約が大きく遅れていたら、その回は休んで次の時刻へ進める（たまった分を一度に投稿しない）。"""
    if not row["repeat"] or time.time() - row["at"] <= LATE_SEC:
        return False
    nxt = logic.next_time(json.loads(row["repeat"]), time.time())
    if not nxt:
        return False
    with store.db() as d:
        d.execute("UPDATE posts SET at=?, tries=0, error=NULL WHERE id=?", (nxt, row["id"]))
    store.log("info", "post", f"#{row['id']}（定期）{logic.fmt_jst(row['at'])} の回は時刻を大きく過ぎていたので休みました。次は {logic.fmt_jst(nxt)}")
    return True


# ---- 投稿できない状態（ログアウト・画面の作りが変わった・403）が続くとき：間をあけて確かめる
# 2026-12-20〜23：約70秒おきにブラウザを開き続け、X に断られ（403）、Mac も重くしていた
HOLD_SEC = 30 * 60
ALERT_SEC = 6 * 3600
_hold = {"until": 0.0, "alert": 0.0, "why": ""}


def hold_posts(e) -> None:
    """投稿をしばらく休む。知らせ（error）は、同じ理由なら6時間に1回だけ。"""
    now, why = time.time(), type(e).__name__
    loud = why != _hold["why"] or now - _hold["alert"] >= ALERT_SEC
    _hold.update(until=now + HOLD_SEC, why=why, alert=now if loud else _hold["alert"])
    store.log("error" if loud else "info", "login" if isinstance(e, NotLoggedIn) else "post", f"{e}。予約は消さずに、{HOLD_SEC // 60}分おきに確かめます")


def clear_hold() -> None:
    _hold.update(until=0.0, alert=0.0, why="")


def posts_held() -> bool:
    return time.time() < _hold["until"]


def posted_times():
    with store.db() as d:
        return [r["done_at"] for r in d.execute("SELECT done_at FROM posts WHERE state='posted' AND done_at>=?", (time.time() - 2 * 86400,))]


def _finish_repeat(row, state, shot, error, text):
    """定期投稿：今回の結果を記録として残し、元の予約は次の時刻へ進める。"""
    rep = json.loads(row["repeat"])
    nxt = logic.next_time(rep, max(time.time(), row["at"]))
    with store.db() as d:
        d.execute("INSERT INTO posts(text, images, at, state, created, done_at, error, shot, parent) VALUES(?,?,?,?,?,?,?,?,?)",
                  (text, row["images"], row["at"], state, time.time(), time.time(), error, shot, row["id"]))
        if nxt:
            d.execute("UPDATE posts SET state='scheduled', at=?, tries=0, error=NULL, done_at=?, shot=? WHERE id=?", (nxt, time.time(), shot, row["id"]))
        else:
            d.execute("UPDATE posts SET state='failed', error='次の時刻を計算できませんでした' WHERE id=?", (row["id"],))
    return nxt


def run_post(s, row):
    rep = row["repeat"] if "repeat" in row.keys() else None
    if not logic.can_post(posted_times(), time.time(), int(s["max_posts_day"])):
        if rep:   # 定期投稿は、上限の日は1回休んで次の時刻へ
            nxt = _finish_repeat(row, "failed", None, "1日の投稿数の上限のため、今回は休みました", row["text"])
            store.log("warn", "post", f"#{row['id']} 上限のため今回は休み（次は {logic.fmt_jst(nxt)}）")
        else:
            store.update_status(note=f"今日の投稿は上限（{s['max_posts_day']}件）に達したため、明日に回します")
        return
    images = [os.path.join(store.UPLOAD_DIR, f) for f in json.loads(row["images"] or "[]")]
    missing = [p for p in images if not os.path.exists(p)]
    text = logic.render_text(row["text"], time.time())
    if rep and s.get("ai_rewrite") and ai.enabled() and text.strip():   # 定期の宣伝は、毎回言い回しを変える（スパム判定よけ）
        text = rewrite_text(s, row, text)
    with store.db() as d:
        d.execute("UPDATE posts SET state='posting', tries=tries+1 WHERE id=?", (row["id"],))
    dry = bool(s["dry_run"])
    try:
        if missing:
            raise RuntimeError("画像ファイルが見つかりません")
        with Browser() as b:
            shot = b.post(text, images, dry)
        clear_hold()
        state = "dry" if dry else "posted"
        store.update_status(logged_in=True, login_checked=time.time())   # 投稿できた＝ログインできている（2026-12-09 表示が古いままだった）
        if rep:
            nxt = _finish_repeat(row, state, shot, None, text)
            store.log("info", "post", f"#{row['id']}（定期）を{'下書きモードで確認しました（投稿していません）' if dry else '投稿しました'}。次は {logic.fmt_jst(nxt)}")
            return
        with store.db() as d:
            d.execute("UPDATE posts SET state=?, done_at=?, shot=?, error=NULL WHERE id=?", (state, time.time(), shot, row["id"]))
        store.log("info", "post", f"#{row['id']} を{'下書きモードで確認しました（投稿していません）' if dry else '投稿しました'}")
    except (NotLoggedIn, Blocked) as e:   # 投稿の前に分かること：予約はそのまま残す（回数も数えない）
        with store.db() as d:
            d.execute("UPDATE posts SET state='scheduled', tries=? WHERE id=?", (row["tries"], row["id"]))
        if isinstance(e, NotLoggedIn):
            store.update_status(logged_in=isinstance(e, LayoutChanged))
        hold_posts(e)
    except Exception as e:  # noqa: BLE001
        retry = row["tries"] + 1 < 3
        if not retry and rep:
            nxt = _finish_repeat(row, "failed", None, str(e)[:500], text)
            store.log("error", "post", f"#{row['id']}（定期）3回失敗したので今回は休み（次は {logic.fmt_jst(nxt)}）: {e}")
            return
        with store.db() as d:
            d.execute("UPDATE posts SET state=?, error=?, at=? WHERE id=?",
                      ("scheduled" if retry else "failed", str(e)[:500], time.time() + 600 if retry else row["at"], row["id"]))
        store.log("error", "post", f"#{row['id']} 失敗{'（10分後にもう一度）' if retry else '（3回失敗したので止めました）'}: {e}")


def rewrite_text(s, row, text):
    """宣伝文を AI に言い換えさせる。だめなら元の文（投稿は止めない）。"""
    with store.db() as d:
        recent = [r["text"] for r in d.execute("SELECT text FROM posts WHERE parent=? AND state IN ('posted','dry') "
                                               "ORDER BY id DESC LIMIT 5", (row["id"],))]
    try:
        out, yen = ai.rewrite_promo(text, s.get("ai_insights") or "", recent)
    except ai.AIError as e:
        ai_used(0, ok=False)
        store.log("warn", "ai", f"#{row['id']} {e}")
        return text
    ai_used(yen)
    return out


# ---------------------------------------------------------------------- DM
def rules():
    with store.db() as d:
        return [dict(r) for r in d.execute("SELECT * FROM rules WHERE enabled=1")]


def reply_times():
    with store.db() as d:
        return [r["at"] for r in d.execute("SELECT at FROM replied WHERE at>=? AND dry=0", (time.time() - 3600,))]


def last_reply_at(conv):
    with store.db() as d:
        r = d.execute("SELECT MAX(at) AS t FROM replied WHERE conv=? AND dry=0", (conv,)).fetchone()
    return r["t"] if r else None


def already(conv, h):
    """このメッセージは処理済みか。
    ・本番で返信したもの → 処理済み
    ・下書きモードで下書きしただけ → 処理済みにしない（本番にしたら返信する）
    ・当てはまるルールがなかった → ルールを変えるまでは処理済み（変えたら、もう一度見る）"""
    changed = float(store.get("rules_changed") or 0)
    with store.db() as d:
        return d.execute("SELECT 1 FROM replied WHERE conv=? AND msg_hash=? AND (dry=0 OR (rule_id IS NULL AND at>?))",
                         (conv, h, changed)).fetchone() is not None


def _handle(b, s, rs, key, got, dry, counts, who=None):
    """1つの会話：最後が相手のメッセージで、ルールに合えば返信する。"""
    if not got:
        return
    message, mine, first = got[:3]
    hist = got[3] if len(got) > 3 else []
    started_by_me = bool(got[4]) if len(got) > 4 else False
    if mine:
        return
    h = logic.msg_hash(key, message)
    if already(key, h):
        return
    if not logic.can_reply(reply_times(), time.time(), int(s["max_replies_hour"])):
        counts["limited"] = True
        return
    if logic.in_cooldown(last_reply_at(key), time.time(), float(s["reply_cooldown_hours"])):
        return
    rule = logic.pick_rule(rs, message, first)
    if rule and rule["kind"] == "handoff":
        # 要対応：自動では答えない内容（返金・トラブルなど）。自分に知らせる。返信文があればそれだけ送る
        if who is None:
            who = b.dm_peer()
        with store.db() as d:
            new = d.execute("INSERT OR IGNORE INTO handoffs(conv, msg_hash, who, rule_id, snippet, at) VALUES(?,?,?,?,?,?)",
                            (key, h, who or None, rule["id"], (message or "")[:200], time.time())).rowcount
        if new:
            store.log("warn", "handoff", f"要対応：{who + ' から' if who else ''}ルール「{rule['name']}」に当てはまるDMが来ました（管理サイトの「DM返信」で確認）")
        counts["handoff"] = counts.get("handoff", 0) + (1 if new else 0)
        if not (rule["reply"] or "").strip():
            with store.db() as d:   # 返信はしないが、同じメッセージを何度も数えない
                d.execute("INSERT INTO replied(conv, msg_hash, rule_id, at, dry, who) VALUES(?,?,?,?,0,?) "
                          "ON CONFLICT(conv, msg_hash) DO NOTHING", (key, h, rule["id"], time.time(), who or None))
            return
    if started_by_me and not (rule and rule["kind"] == "handoff"):
        # お店（オーナー）から話しかけた会話：自動では返さない（同業者への声かけに宣伝の決まり文句を返していた・2026-12-07）
        with store.db() as d:
            d.execute("INSERT INTO replied(conv, msg_hash, rule_id, at, dry) VALUES(?,?,?,?,1) "
                      "ON CONFLICT(conv, msg_hash) DO UPDATE SET rule_id=NULL, at=excluded.at, dry=1", (key, h, None, time.time()))
        store.log("info", "dm", f"{(who or '相手')} はお店から話しかけた会話なので、自動では返しませんでした")
        return
    text = None
    if s.get("ai_reply") and ai.enabled():   # AI が返事を書く（ルールの文は必ず入れさせる）。だめならルールの文に戻す
        if who is None:
            who = b.dm_peer()
        res = ai_reply(s, message, who, logic.render_reply(rule["reply"], who) if rule else "", hist)
        if res and res["action"] == "handoff":
            with store.db() as d:
                new = d.execute("INSERT OR IGNORE INTO handoffs(conv, msg_hash, who, rule_id, snippet, at) VALUES(?,?,?,?,?,?)",
                                (key, h, who or None, None, (message or "")[:200], time.time())).rowcount
                d.execute("INSERT INTO replied(conv, msg_hash, rule_id, at, dry, who) VALUES(?,?,?,?,0,?) "
                          "ON CONFLICT(conv, msg_hash) DO NOTHING", (key, h, None, time.time(), who or None))
            if new:
                store.log("warn", "handoff", f"要対応（AI の判断）：{who + ' から' if who else ''}{res['reason'] or '人が答えたほうがよい DM'}")
            counts["handoff"] = counts.get("handoff", 0) + (1 if new else 0)
            return
        if res and res["action"] == "skip":   # スパム・返事のいらない文 → 返さない（ルールに当てはまっても）
            with store.db() as d:
                d.execute("INSERT INTO replied(conv, msg_hash, rule_id, at, dry) VALUES(?,?,?,?,1) "
                          "ON CONFLICT(conv, msg_hash) DO UPDATE SET rule_id=NULL, at=excluded.at, dry=1", (key, h, None, time.time()))
            store.log("info", "dm", f"🤖 AI が「返事はいらない」と判断しました（{res['reason'] or 'スパム・あいさつだけ など'}）")
            return
        if res and res["action"] == "reply":
            text = res["text"]
    if not rule and text is None:
        with store.db() as d:   # 当てはまるルールがない → 次からは見ない
            d.execute("INSERT INTO replied(conv, msg_hash, rule_id, at, dry) VALUES(?,?,?,?,1) "
                      "ON CONFLICT(conv, msg_hash) DO UPDATE SET rule_id=NULL, at=excluded.at, dry=1", (key, h, None, time.time()))
        return
    if who is None:
        who = b.dm_peer()
    b.dm_reply(text if text is not None else logic.render_reply(rule["reply"], who), dry)
    with store.db() as d:
        d.execute("INSERT INTO replied(conv, msg_hash, rule_id, at, dry, who) VALUES(?,?,?,?,?,?) "
                  "ON CONFLICT(conv, msg_hash) DO UPDATE SET rule_id=excluded.rule_id, at=excluded.at, dry=excluded.dry, who=excluded.who",
                  (key, h, rule["id"] if rule else None, time.time(), 1 if dry else 0, who or None))
    counts["replied"] += 1
    how = "🤖 AI が" + (f"（ルール「{rule['name']}」の内容で）" if rule else "") if text is not None else f"ルール「{rule['name']}」で"
    store.log("info", "dm", f"{who + ' に' if who else ''}{how}{'返信を下書きしました（送っていません）' if dry else '返信しました'}")
    time.sleep(random.uniform(20, 60))   # 続けて返さない


DM_RUN_MAX_SEC = 10 * 60     # 1回のDM確認の長さの上限（これを超えたら次の回へ）
OPEN_FAIL_STOP = 2           # 会話を開けないのが続いたら、その回は打ち切る（タイムアウトを積み重ねない）


class _Stop(Exception):
    """DM確認を途中で切り上げる（予約投稿の時刻が来た・時間切れ）。"""


def _checkpoint(counts, started, yield_to_post):
    if yield_to_post and yield_to_post():
        counts["yielded"] = True
        raise _Stop()
    if time.time() - started > DM_RUN_MAX_SEC:
        counts["timeout"] = True
        raise _Stop()


def run_dms(s, manual=False, yield_to_post=None):
    """DMを確認する。yield_to_post() が真を返したら、会話の区切りで切り上げて予約投稿を先にする。
    戻り値は counts（yielded=切り上げた、timeout=時間切れ、open_fail=開けずに打ち切った）。"""
    started = time.time()
    try:
        return _run_dms(s, manual, yield_to_post, started)
    finally:
        store.update_status(last_dm_secs=int(time.time() - started))


def _run_dms(s, manual, yield_to_post, started):
    rs = rules()
    dry = bool(s["dry_run"])
    counts = {"replied": 0, "accepted": 0, "requests": 0, "chats": 0, "limited": False, "handoff": 0}
    if not rs and not s.get("dm_accept_requests"):
        store.update_status(last_dm_check=time.time(), dm_checked=0, dm_replied=0)
        if manual:
            store.log("warn", "dm", "DMの確認：返信ルールが1つもありません（「DM返信」タブで追加してください）")
        return counts
    try:
        _dm_body(s, rs, dry, counts, started, yield_to_post, manual=manual)
    except _Stop:
        if counts.get("yielded"):
            store.log("info", "dm", "予約投稿の時刻になったので、DMの確認をいったん切り上げました（投稿のあとで続けます）")
        else:
            store.log("warn", "dm", f"DMの確認が{DM_RUN_MAX_SEC // 60}分を超えたので、今回はここまでにしました")
    if counts.get("opened"):   # 何も見ないうちに切り上げたときは「確認した・ログイン中」にしない（2026-12-20〜23 に、止まっているのに「ログイン中」と出ていた）
        store.update_status(last_dm_check=time.time(), dm_checked=counts["chats"], dm_replied=counts["replied"],
                            dm_requests=counts["requests"], dm_accepted=counts["accepted"], dm_handoff=counts["handoff"],
                            logged_in=True, login_checked=time.time())   # DM を見られた＝ログインできている
    if manual or counts["replied"] or counts["accepted"]:
        req = (f"リクエスト {counts['requests']}件" + (f"（許可 {counts['accepted']}件）" if not dry else "（下書きモードなので許可していません）")) if s.get("dm_accept_requests", True) else "リクエストは自動許可オフ"
        store.log("info", "dm", f"DMを確認しました：会話 {counts['chats']}件、{req}、{'下書き' if dry else '返信'} {counts['replied']}件"
                  + (f"、要対応 {counts['handoff']}件" if counts["handoff"] else ""))
    return counts


OTHER_EVERY_SEC = 60 * 60   # 「その他」のリクエストを見る間隔（自動のとき）。開くと Cloudflare に警戒されるので、たまにだけ


def _dm_body(s, rs, dry, counts, started, yield_to_post, manual=False):
    """ふつうの会話 → リクエスト（メイン）→ リクエスト（その他）の順に、それぞれ別のブラウザで確認する。

    実験（xbot/lab、2026-11-22。各2回くり返して同じ結果）で分かったこと：
      ・リクエストの「その他」を開いたブラウザは、起動し直すまで URL で開いた DM 画面が描かれない
        （会話の一覧・リクエスト画面とも。再読み込み・新しいタブでも直らない。画面の中のリンクで戻っても、次に URL を開くとまた壊れる）
      ・メインのリクエスト画面だけなら、そのあと会話の一覧も普通に出る
      ・原因は X の前にある Cloudflare：「その他」を押すと cf_clearance・__cf_bm が書き換わり、
        そのブラウザからは X のどのページ（/home も）も 403 になる（ボットと判定された）
    なので「その他」は、自動では1時間に1回だけ・ブラウザの最後の仕事にして、1回に1件だけ許可する。
    Cloudflare の判定をすり抜ける細工（Cookie を戻すなど）はしない。"""
    if rs:
        with DMBrowser() as b:
            _dm_chats(b, s, rs, dry, counts, started, yield_to_post)
    if not s.get("dm_accept_requests", True):
        return
    _checkpoint(counts, started, yield_to_post)
    with DMBrowser() as b:
        _dm_requests_main(b, s, rs, dry, counts, started, yield_to_post)
    last = float((s.get("status") or {}).get("dm_other_at") or 0)
    if manual or time.time() - last >= OTHER_EVERY_SEC:
        store.update_status(dm_other_at=time.time())
        _dm_requests_other(s, rs, dry, counts, started, yield_to_post)


def _accept_one(b, s, rs, key, dry, counts, scope):
    got = b.dm_open_request(key)
    b.dm_accept()
    who = b.dm_peer()
    counts["accepted"] += 1
    store.log("info", "dm", f"{scope}を許可しました{'：' + who if who else ''}")
    if rs:
        _handle(b, s, rs, key, got, dry, counts, who=who)


def _dm_requests_main(b, s, rs, dry, counts, started, yield_to_post):
    """メインのメッセージリクエスト：許可して、ルールに合えば返信。失敗しても止めない。"""
    scope = "リクエスト"
    try:
        b.dm_open_inbox(requests=True)
        counts["opened"] = True
        keys = b.dm_request_keys()
        counts["requests"] += len(keys)
        seen = set()
        for _ in range(0 if dry else min(5, len(keys))):   # 下書きモードでは許可しない（件数だけ知らせる）
            _checkpoint(counts, started, yield_to_post)
            b.dm_open_inbox(requests=True)
            cur = [k for k in b.dm_request_keys() if k not in seen]   # 許可すると一覧が変わるので、毎回読み直す
            if not cur:
                break
            seen.add(cur[0])
            _accept_one(b, s, rs, cur[0], dry, counts, scope)
            time.sleep(random.uniform(5, 15))
    except (ChatLocked, Blocked, _Stop):
        raise
    except Exception as e:  # noqa: BLE001
        b.shot("dm-request-fail")
        store.log("warn", "dm", f"{scope}の処理でつまずきました（{type(e).__name__}）。続きの確認は進めます")


def _dm_requests_other(s, rs, dry, counts, started, yield_to_post):
    """隠れている「その他」のリクエスト：新しいブラウザで開き、1件だけ許可する（開いたあとは、そのブラウザでは他のことをしない）。"""
    scope = "リクエスト（その他）"
    _checkpoint(counts, started, yield_to_post)
    try:
        with DMBrowser() as b:
            b.dm_open_inbox(requests=True, other=True)
            keys = b.dm_request_keys()
            counts["requests"] += len(keys)
            if dry or not keys:
                return
            _accept_one(b, s, rs, keys[0], dry, counts, scope)
    except (ChatLocked, _Stop):
        raise
    except Exception as e:  # noqa: BLE001
        store.log("warn", "dm", f"{scope}の処理でつまずきました（{type(e).__name__}）")


def _dm_chats(b, s, rs, dry, counts, started, yield_to_post):
    """ふつうの会話：一覧を読み、1件ずつ開いて、最後が相手のメッセージならルールで返信。"""
    b.dm_open_inbox()
    counts["opened"] = True
    keys = b.dm_chat_keys(int(s["dm_scan_limit"]))
    counts["chats"] = len(keys)
    fails = 0
    for key in keys:
        if counts["limited"]:
            store.update_status(note=f"1時間の返信数が上限（{s['max_replies_hour']}件）に達したため、少し待ちます")
            break
        _checkpoint(counts, started, yield_to_post)
        b.dm_open_inbox()
        try:
            got = b.dm_open_chat(key)
            fails = 0
        except Exception as e:  # noqa: BLE001
            fails += 1
            store.log("warn", "dm", f"会話を開けませんでした（{type(e).__name__}）")
            if fails >= OPEN_FAIL_STOP:
                counts["open_fail"] = True
                store.log("warn", "dm", f"会話を開けないのが{fails}回続いたので、今回の確認はここまでにしました")
                break
            continue
        _handle(b, s, rs, key, got, dry, counts)


def _post_due_now():
    if posts_held():       # 投稿を休んでいる間は、DM の確認を止めない
        return False
    s = store.get_all()
    return not s["paused"] and not s.get("post_hold") and due_post() is not None


def _auto_dm(s):
    """自動のDM確認を1回行い、次に確認する時刻を返す。
    ・予約投稿の時刻が来たら会話の区切りで切り上げ、投稿のあとすぐ続ける
    ・失敗が続いたら間隔を倍々にのばす（最大3時間）。DMがだめでも予約投稿は止めない"""
    st = s.get("status") or {}
    streak = int(st.get("dm_fail_streak") or 0)
    failed = False
    yielded = False
    try:
        counts = run_dms(s, yield_to_post=_post_due_now) or {}
        yielded = bool(counts.get("yielded"))
        failed = bool(counts.get("open_fail"))
    except NotLoggedIn as e:
        failed = True
        store.update_status(logged_in=isinstance(e, LayoutChanged))
        store.log("error" if streak % 8 == 0 else "info", "login", str(e))
    except Blocked as e:           # 断られている：間を倍々にあけて（最大3時間）確かめるだけ。知らせは最初と、8回に1回
        failed = True
        store.log("error" if streak % 8 == 0 else "info", "dm", f"DM の確認：{e}")
    except ChatLocked as e:
        failed = True
        store.update_status(chat_unlocked=False)
        store.log("error", "dm", str(e))
    except Exception as e:  # noqa: BLE001
        failed = True
        store.log("error", "dm", f"DMの確認に失敗しました: {e}")
    streak = streak + 1 if failed else 0
    store.update_status(dm_fail_streak=streak)
    if yielded:
        return time.time() + 5
    delay = logic.dm_next_delay(s["dm_interval_min"], streak)
    if failed and streak >= 2:
        store.log("warn", "dm", f"DMの確認がうまくいかない状態が{streak}回続いています。次は {int(delay // 60)}分後に確認します（予約投稿はそのまま動きます）")
    return time.time() + delay + random.uniform(0, 60)


# ---------------------------------------------------------------------- Claude（Haiku）：返信・ふつうの投稿（ai.py）
AI_FAIL_ALERT = 3   # その日の AI の失敗がこの回数になったら知らせる（1回だけ）


def ai_used(yen: float, ok: bool = True) -> None:
    day = logic.jst_day_start(time.time())
    u = store.get("ai_usage") or {}
    if u.get("day") != day:
        u = {"day": day, "n": 0, "yen": 0.0, "fail": 0}
    u["n"] += 1
    u["yen"] = round(float(u.get("yen") or 0) + float(yen or 0), 3)
    if not ok:
        u["fail"] = int(u.get("fail") or 0) + 1
        if u["fail"] == AI_FAIL_ALERT:
            store.log("error", "ai", f"AI（Haiku）の失敗が今日{AI_FAIL_ALERT}回になりました（ルールの文・予約だけで続けます）")
    store.put("ai_usage", u)


def ai_reply(s, message, who, must, history=None):
    """AI に返事を書かせる（会話の流れも見せる）。失敗したら None（呼んだ側がルールの文に戻す）。"""
    try:
        res, yen = ai.write_reply(s.get("ai_persona") or "", s.get("ai_facts") or "", message, who or "", must, history=history)
    except ai.AIError as e:
        ai_used(0, ok=False)
        store.log("warn", "ai", f"DM の返信：{e}。ルールの文で続けます")
        return None
    ai_used(yen)
    return res


def recent_texts(n=12):
    with store.db() as d:
        return [r["text"] for r in d.execute("SELECT text FROM posts WHERE state IN ('posted','dry','scheduled') AND text!='' "
                                             "ORDER BY COALESCE(done_at, at) DESC LIMIT ?", (n,))]


def ai_tick(s, now=None, rnd=random):
    """その日の AI 投稿の時刻を決め、時刻が来たら文を書かせて「今すぐの予約」として入れる（投稿は予約と同じ流れ・上限も同じ）。
    戻り値は入れた予約の id（無ければ None）。"""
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
    if not due:
        return None
    plan["done"] = plan.get("done", []) + due      # 先に「済み」にする（失敗しても同じ時刻で何度も書かせない）
    store.put("ai_plan", plan)
    try:
        text, yen = ai.write_post(s.get("ai_persona") or "", s.get("ai_topics") or "", s.get("ai_facts") or "",
                                  recent_texts(), ai.now_label(now))
    except ai.AIError as e:
        ai_used(0, ok=False)
        store.log("warn", "ai", f"ふつうの投稿：{e}（今回は休み）")
        return None
    ai_used(yen)
    with store.db() as d:
        pid = d.execute("INSERT INTO posts(text, images, at, created, source) VALUES(?,?,?,?,'ai')",
                        (text, "[]", now, now)).lastrowid
    store.log("info", "ai", f"#{pid} 🤖 AI がふつうの投稿を書きました（このあと投稿します）")
    return pid


# ---------------------------------------------------------------------- メンション・数字・学び・シャドウバン（2026-12-07）
def _ts(iso):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _due(st, key, every_sec):
    return time.time() - float((st or {}).get(key) or 0) >= every_sec


PROFILE_EVERY = 6 * 3600


def check_profile(s, manual=False):
    """プロフィールのリンクが切れた Discord 招待なら、いまの招待に直す（2026-12-23・オーナーの依頼「自動で更新」）。
    ほかのサイトのリンクや、まだ生きている招待には触らない。生きているか分からないとき（通信の失敗）も触らない。"""
    want = invite.current(s, time.time())
    if not want:
        return None
    with Browser() as b:
        b.require_login()
        me = b.my_handle()
        code = logic.invite_code(b.profile_link(me)) if me else ""
        if not code or code == logic.invite_code(want) or invite.alive(code) is not False:
            store.put("profile_invite", {"at": time.time(), "code": code, "ok": bool(code)})
            if manual:
                store.log("info", "profile", "プロフィールのリンクは、いまの招待のままで大丈夫です" if code else "プロフィールに Discord の招待は出ていません（触っていません）")
            return False
        if invite.alive(logic.invite_code(want)) is not True:      # 直す先が生きていると分かってから
            return None
        if bool(s["dry_run"]):
            store.log("info", "profile", "プロフィールの招待リンクが切れています（下書きモードなので直していません）")
            return False
        b.set_profile_link(want.split("://", 1)[1])
        now_code = logic.invite_code(b.profile_link(me))
    ok = now_code == logic.invite_code(want)
    store.put("profile_invite", {"at": time.time(), "code": now_code, "ok": ok})
    if not ok:
        raise RuntimeError("プロフィールを保存しましたが、リンクが変わったことを確かめられませんでした")
    store.log("warn", "login", "🔗 X のプロフィールの招待リンクが切れていたので、いまの招待に直しました")
    return True


def routines(s):
    """一定の間隔でやること（どれかが失敗しても、ほかと予約投稿は止めない）。"""
    st = store.get("status") or {}
    jobs = []
    if s.get("mention_reply") and _due(st, "mention_at", max(5, int(s.get("mention_interval_min") or 15)) * 60):
        jobs.append(("mention_at", run_mentions))
    if _due(st, "stats_at", max(1, int(s.get("stats_every_h") or 6)) * 3600):
        jobs.append(("stats_at", collect_stats))
    if _due(st, "learn_at", max(6, int(s.get("learn_every_h") or 24)) * 3600):
        jobs.append(("learn_at", learn))
    if _due(st, "shadow_at", max(1, int(s.get("shadow_every_h") or 6)) * 3600):
        jobs.append(("shadow_at", shadow_check))
    if _due(st, "profile_at", PROFILE_EVERY):
        jobs.insert(0, ("profile_at", check_profile))
    for key, fn in jobs:
        store.update_status(**{key: time.time()})   # 先に時刻を進める（失敗してもすぐ繰り返さない）
        try:
            fn(store.get_all())
        except (NotLoggedIn, ChatLocked, Blocked) as e:
            store.log("warn", "check", str(e)[:200])
        except Exception as e:  # noqa: BLE001
            store.log("warn", "check", f"{fn.__name__} でつまずきました（{type(e).__name__}: {str(e).splitlines()[0][:160] if str(e) else ''}）")
        if _post_due_now():   # 予約の時刻が来ていたら、そちらを先に
            return


MENTION_OLD_SEC = 48 * 3600   # これより古いメンションには返さない（はじめて見たときの分も返さない）。2026-12-07 に 24→48時間


def run_mentions(s, manual=False):
    """メンション・リプライを読み、まだ見ていないものに AI が返事をする（要対応は知らせるだけ・スパムは返さない）。"""
    dry = bool(s.get("dry_run"))
    with store.db() as d:
        first = d.execute("SELECT COUNT(*) AS n FROM mentions").fetchone()["n"] == 0
        seen = {r["id"] for r in d.execute("SELECT id FROM mentions WHERE action != 'dry'")}
        recent = d.execute("SELECT COUNT(*) AS n FROM mentions WHERE action='reply' AND at>?", (time.time() - 3600,)).fetchone()["n"]
    counts = {"new": 0, "reply": 0, "handoff": 0, "skip": 0}
    with Browser() as b:
        me = b.my_handle()
        rows = [r for r in b.mentions(20) if r["id"] and r["author"].lower() != (me or "").lower()]
        for r in sorted(rows, key=lambda r: r["time"]):
            if r["id"] in seen:
                continue
            counts["new"] += 1
            age = time.time() - _ts(r["time"])

            def note(action, reply="", reason=""):
                with store.db() as d:
                    d.execute("INSERT INTO mentions(id, author, text, at, action, reply, reason) VALUES(?,?,?,?,?,?,?) "
                              "ON CONFLICT(id) DO UPDATE SET action=excluded.action, reply=excluded.reply, reason=excluded.reason, at=excluded.at",
                              (r["id"], r["author"], (r["text"] or "")[:500], time.time(), action, reply[:500], reason[:200]))
            if first or age > MENTION_OLD_SEC:
                note("old")
                continue
            if not ai.enabled():
                note("noai")
                continue
            if recent + counts["reply"] >= int(s.get("mention_max_hour") or 6):
                break   # 1時間の上限：残りは次の回に（「見た」にしない）
            th = b.thread_check(r["author"], r["id"], me)   # 2026-12-07：もう返したか・自分あてか（オーナーが手で返した分に二重に返していた）
            if not th["found"]:
                note("gone")
                continue
            if th["replied"]:
                note("manual", reason="もう返事がある（手で返した分も）")
                counts["skip"] += 1
                continue
            if not (th["parent_mine"] or ("@" + (me or "").lower()) in (r["text"] or "").lower()):
                note("not_for_me", reason="自分の投稿への返信でも、自分あてでもない（ほかの人どうしの会話）")
                counts["skip"] += 1
                continue
            try:
                res, yen = ai.write_public_reply(s.get("ai_persona") or "", s.get("ai_facts") or "", r["text"], "@" + r["author"],
                                                 s.get("ai_insights") or "")
                ai_used(yen)
            except ai.AIError as e:
                ai_used(0, ok=False)
                store.log("warn", "ai", f"リプライの返事：{e}")
                continue
            if res["action"] == "handoff":
                with store.db() as d:
                    d.execute("INSERT OR IGNORE INTO handoffs(conv, msg_hash, who, rule_id, snippet, at) VALUES(?,?,?,?,?,?)",
                              ("tw:" + r["id"], r["id"], "@" + r["author"], None, (r["text"] or "")[:200], time.time()))
                note("handoff", reason=res["reason"])
                counts["handoff"] += 1
                store.log("warn", "handoff", f"要対応（リプライ）：@{r['author']} から — {res['reason'] or '人が答えたほうがよい内容'}"
                                             f"（https://x.com/{r['author']}/status/{r['id']}）")
                continue
            if res["action"] != "reply":
                note("skip", reason=res["reason"])
                counts["skip"] += 1
                continue
            b.reply_to(r["author"], r["id"], res["text"], dry)
            note("dry" if dry else "reply", res["text"], res["reason"])
            counts["reply"] += 1
            store.log("info", "mention", f"🤖 @{r['author']} のリプライに{'返事を下書きしました（送っていません）' if dry else '返事をしました'}")
            time.sleep(random.uniform(20, 50))
    store.update_status(mention_checked=time.time(), mention_new=counts["new"])
    if manual or counts["reply"] or counts["handoff"]:
        store.log("info", "mention", f"メンションを確認しました：新しい {counts['new']}件・返事 {counts['reply']}件・要対応 {counts['handoff']}件・返さない {counts['skip']}件")
    return counts


VIEWS_MAX = 12   # 1回に開いて読む投稿の数


def collect_stats(s):
    """自分の投稿の数字（表示・いいね・返信・リポスト・ブックマーク）を集めて残す。"""
    with Browser() as b:
        me = b.my_handle()
        if not me:
            raise RuntimeError("自分のユーザー名が分かりません")
        rows = b.my_posts(me, 40)
        opened = 0
        for r in rows:                       # 一覧に表示の数が出ない画面（2026-12-20〜）：新しいものから、開いて読む
            if r.get("has_views", True):
                continue
            if opened >= VIEWS_MAX or r["pinned"] or _post_due_now():
                break
            opened += 1
            got = b.post_views(me, r["id"])
            if got:
                r.update(got, has_views=True)
    rows = [r for r in rows if r.get("has_views", True)]   # 表示の数が分からないものは書かない（0 と書くと「急に減った」とまちがえる）
    now = time.time()
    with store.db() as d:
        for r in rows:
            d.execute("INSERT INTO post_stats(id, text, posted, views, likes, replies, reposts, bookmarks, checked) VALUES(?,?,?,?,?,?,?,?,?) "
                      "ON CONFLICT(id) DO UPDATE SET views=excluded.views, likes=excluded.likes, replies=excluded.replies, "
                      "reposts=excluded.reposts, bookmarks=excluded.bookmarks, checked=excluded.checked, text=excluded.text",
                      (r["id"], (r["text"] or "")[:1000], _ts(r["time"]), r["views"], r["likes"], r["replies"], r["reposts"],
                       r["bookmarks"], now))
    store.update_status(stats_checked=now, stats_n=len(rows))
    return len(rows)


LEARN_MIN = 8


def learn(s, manual=False):
    """集めた数字から、伸びる書き方・時間帯を AI にまとめさせて残す（言い換え・返事の参考にする）。"""
    from datetime import datetime
    since, settled = time.time() - 14 * 86400, time.time() - 6 * 3600
    with store.db() as d:
        rows = [dict(r) for r in d.execute("SELECT * FROM post_stats WHERE posted>? AND posted<? ORDER BY views DESC", (since, settled))]
    if len(rows) < LEARN_MIN or not ai.enabled():
        if manual:
            store.log("warn", "insight", f"学ぶには投稿の数字がまだ足りません（{len(rows)}件・{LEARN_MIN}件から）")
        return None
    for r in rows:
        r["hour"] = datetime.fromtimestamp(r["posted"], logic.JST).hour
    try:
        res, yen = ai.analyze_posts(rows)
        ai_used(yen)
    except ai.AIError as e:
        ai_used(0, ok=False)
        store.log("warn", "ai", f"学び：{e}")
        return None
    with store.db() as d:
        d.execute("INSERT INTO insights(at, summary, tips, best_hours, n) VALUES(?,?,?,?,?)",
                  (time.time(), res["summary"], json.dumps(res["tips"], ensure_ascii=False), json.dumps(res["best_hours"]), len(rows)))
        d.execute("DELETE FROM insights WHERE id < (SELECT MAX(id) - 100 FROM insights)")
    store.put("ai_insights", res["summary"] + "\n" + "\n".join("・" + t for t in res["tips"]))
    store.log("info", "insight", f"📈 投稿の学びをまとめました（{len(rows)}件から）：{res['summary'][:120]}")
    return res


SHADOW_MIN_AGE = 20 * 60   # 検索に出るまで時間がかかるので、これより新しい投稿では確かめない


def shadow_check(s, manual=False):
    """シャドウバン（見えにくくされる制限）の見張り。いくつかの面から確かめ、疑いが強ければ投稿を自動で止めて知らせる。
    ①アカウントの制限・ロックの表示 ②「from:自分」の検索に最近の投稿が出るか（サーチバン）
    ③ユーザー検索に自分が出るか（サジェストバン）④表示回数が急に減っていないか（いつもの2割以下）"""
    sig = []
    with Browser() as b:
        if not b.logged_in():
            raise NotLoggedIn("Xにログインしていません（Discord の「🔑 ログイン」から）")
        banner = b.account_banner()
        if banner:
            sig.append(("bad", f"アカウントに「{banner}」の表示"))
        me = b.my_handle()
        mine = [r for r in b.my_posts(me, 12) if not r["pinned"]]
        now = time.time()
        check = [r for r in mine if SHADOW_MIN_AGE < now - _ts(r["time"]) < 7 * 86400][:3]
        if check:
            found = set(b.search_from_ids(me))
            missing = [r for r in check if r["id"] not in found]
            if missing and not b.search_works():   # 検索そのものが止まっている → シャドウバンとは言えない（まちがって投稿を止めない）
                sig.append(("info", "X の検索が動いていないため、検索の確認はできませんでした"))
                missing = []
            if missing and len(missing) == len(check):
                sig.append(("bad", f"「from:自分」の検索に最近の投稿が出ません（{len(check)}件中0件・サーチバンの疑い）"))
            elif missing:
                sig.append(("warn", f"「from:自分」の検索に出ない投稿があります（{len(check)}件中{len(check) - len(missing)}件）"))
        if not b.user_search_hit(me) and b.search_works():
            sig.append(("warn", "ユーザー検索に自分が出ません（サジェストバンの疑い）"))
    with store.db() as d:
        rows = [dict(r) for r in d.execute("SELECT views, posted FROM post_stats WHERE posted<? ORDER BY posted DESC LIMIT 25",
                                           (time.time() - 3 * 3600,))]
    if len(rows) >= 12:
        import statistics
        recent, before = statistics.median(r["views"] for r in rows[:5]), statistics.median(r["views"] for r in rows[5:])
        if before >= 50 and recent < before * 0.2:
            sig.append(("warn", f"表示回数が急に減っています（最近の中央値 {int(recent)}・いつも {int(before)}）"))
    level = "bad" if any(lv == "bad" for lv, _ in sig) else "warn" if any(lv == "warn" for lv, _ in sig) else "ok"
    prev = (store.get("shadow") or {}).get("level")
    store.put("shadow", {"at": time.time(), "level": level, "signals": [t for _, t in sig]})
    text = "・".join(t for _, t in sig)
    if level == "bad":
        if s.get("shadow_autopause") and not s.get("post_hold"):
            store.put("post_hold", "シャドウバンの疑い：" + text[:200])
            store.log("error", "shadow", f"🚨 シャドウバンの疑いが強いので、投稿を自動で止めました（DM・メンションの返事は続けます）：{text}")
        elif prev != "bad":
            store.log("error", "shadow", f"🚨 シャドウバンの疑い：{text}")
    elif level == "warn" and (prev != "warn" or manual):
        store.log("warn", "shadow", f"⚠️ シャドウバンの気配：{text}")
    elif manual or prev in ("bad", "warn"):
        store.log("info", "shadow", "✅ シャドウバンの見張り：問題は見つかりませんでした" + ("（投稿は止めたままです。Discord の「▶️ 投稿を再開」で戻せます）"
                                                                                       if s.get("post_hold") else ""))
    return level, sig


# ---------------------------------------------------------------------- ログイン画面（Xvfb + x11vnc + noVNC）
class LoginScreen:
    def __init__(self):
        self.procs = []
        self.browser = None

    def running(self):
        return bool(self.procs)

    def start(self, password):
        for tool in ("Xvfb", "x11vnc", "websockify"):
            if not shutil.which(tool):
                raise RuntimeError(f"{tool} が入っていません")
        self.procs.append(subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0", "430x900x24", "-nolisten", "tcp"]))
        time.sleep(1.5)
        pwfile = os.path.join(store.DATA_DIR, ".vncpass")
        subprocess.run(["x11vnc", "-storepasswd", password, pwfile], check=True, capture_output=True)
        os.chmod(pwfile, 0o600)
        self.procs.append(subprocess.Popen(["x11vnc", "-display", DISPLAY, "-rfbport", "5901", "-localhost", "-rfbauth", pwfile,
                                            "-forever", "-shared", "-quiet", "-noxdamage"]))
        self.procs.append(subprocess.Popen(["websockify", "--web", NOVNC_DIR, f"{VNC_BIND}:{VNC_WEB_PORT}", "127.0.0.1:5901"]))
        time.sleep(1)
        self.browser = Browser(headless=False, display=DISPLAY).__enter__()
        self.browser.page.goto("https://x.com/login")
        store.log("info", "login", "ログイン画面を開きました（15分で自動的に閉じます）")

    def stop(self):
        if self.browser:
            try:
                self.browser.__exit__(None, None, None)
            except Exception:
                pass
            self.browser = None
        for p in reversed(self.procs):
            try:
                p.terminate()
                p.wait(5)
            except Exception:
                p.kill()
        self.procs = []
        try:
            os.remove(os.path.join(store.DATA_DIR, ".vncpass"))
        except OSError:
            pass
        store.put("vnc_password", "")
        store.log("info", "login", "ログイン画面を閉じました")


def check_login():
    try:
        with Browser() as b:
            ok = b.logged_in()
            shot = b.shot("login-check")
            names = sorted({c["name"] for c in b.ctx.cookies("https://x.com")})
            url = b.page.url.split("?")[0]
            exit_ = b.exit_info()
        store.log("info", "login", f"ログイン確認：auth_token={'あり' if 'auth_token' in names else 'なし'} 項目={len(names)}件 画面={url} {exit_}")
        store.update_status(logged_in=ok, login_checked=time.time(), login_shot=shot)
        if ok:
            clear_hold()
        store.log("info" if ok else "warn", "login", "Xにログインしています" if ok else "Xにログインしていません")
    except Exception as e:  # noqa: BLE001
        store.log("error", "login", f"ログイン状態を確認できませんでした: {e}")


def snapshot():
    try:
        with Browser() as b:
            shots = b.snapshot()
        store.update_status(snapshots=shots, snapshot_at=time.time())
        store.log("info", "check", "画面の記録を撮りました（何も送っていません）")
    except Exception as e:  # noqa: BLE001
        store.log("error", "check", f"画面の記録を撮れませんでした: {e}")


LOCK_NAME = "worker.lock"


def single_instance():
    """同じデータで2つ動かさない（Mac では Discord のボットが起動するので、再起動の重なりで二重投稿しないように）。
    持てたらファイルを返す（プロセスが終わるまで持ち続ける）。ほかが動いていれば None。"""
    import fcntl
    os.makedirs(store.DATA_DIR, mode=0o700, exist_ok=True)
    f = open(os.path.join(store.DATA_DIR, LOCK_NAME), "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    return f


def main():
    lock = single_instance()
    if lock is None:
        print("[warn] start: ほかの常駐プロセスが動いているので、起動しません", flush=True)
        return
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    store.log("info", "start", "常駐プロセスを起動しました")
    with store.db() as d:   # 投稿の途中で止まったもの：二重投稿を避けるため、自動ではやり直さない
        n = d.execute("UPDATE posts SET state='failed', error='投稿の途中で止まりました。X で投稿されたか確認してから「もう一度予約」してください' "
                      "WHERE state='posting'").rowcount
    if n:
        store.log("warn", "post", f"投稿の途中で止まっていた予約が {n}件 ありました（予約の一覧を確認してください）")
    xlogin.serve()   # 管理サイトから入力してログインするための窓口（127.0.0.1 のみ）
    screen = LoginScreen()
    next_dm = 0
    while not _stop:
        try:
            s = store.get_all()
            store.update_status(heartbeat=time.time())
            if xlogin.MANAGER.active():      # ログイン中はブラウザ（プロフィール）を使わない
                clear_hold()                 # ログインし直したら、すぐ投稿を試す
                time.sleep(2)
                continue
            req = s.get("request") or ""
            if req:
                store.put("request", "")
            # --- ログイン画面
            if screen.running():
                if time.time() > float(s["login_until"]) or req == "stop_login":
                    screen.stop()
                    store.put("login_until", 0)
                    check_login()
                time.sleep(2)
                continue
            if time.time() < float(s["login_until"]) and s.get("vnc_password"):
                try:
                    screen.start(s["vnc_password"])
                except Exception as e:  # noqa: BLE001
                    store.log("error", "login", f"ログイン画面を開けませんでした: {e}")
                    screen.stop()
                    store.put("login_until", 0)
                continue
            if req == "check_login":
                check_login()
            elif req == "snapshot":
                snapshot()
            elif req == "dm_probe":            # DM画面の診断（読むだけ・何も送らない・件数と部品名だけ記録）
                try:
                    from .browser import CHAT, DMBrowser
                    with DMBrowser() as b:
                        for label, url in (("chat-direct", CHAT), ("requests", CHAT + "/requests"), ("chat-after-requests", CHAT)):
                            b.goto(url)
                            for t in (3, 8, 15, 25):
                                time.sleep(t - (0 if t == 3 else {8: 3, 15: 8, 25: 15}[t]))
                                n_conv = b.page.locator('[data-testid^="dm-conversation-item-"]').count()
                                n_req = b.page.locator('[data-testid^="dm-message-request-item-"]').count()
                                other = b.page.locator('[data-testid="dm-message-requests-other-button"]').count()
                                row = b.page.locator('[data-testid="dm-message-requests-inbox-row"]').count()
                                pin = b.page.locator('[data-testid="pin-code-input-container"]').count()
                                print(f"[probe] {label} t={t}s url={b.page.url.split('?')[0].rsplit('/', 1)[-1][:12]} conv={n_conv} req={n_req} other_btn={other} req_row={row} pin={pin}", flush=True)
                        b.shot("probe-chat")
                    store.log("info", "check", "DM画面を調べました（何も送っていません）")
                except Exception as e:  # noqa: BLE001
                    store.log("error", "check", f"DM画面を調べられませんでした: {type(e).__name__}")
            elif req in ("check_mentions", "shadow_check", "collect_stats", "learn", "check_profile"):   # Discord の「今すぐ」（2026-12-07）
                try:
                    {"check_mentions": lambda: run_mentions(s, manual=True), "shadow_check": lambda: shadow_check(s, manual=True),
                     "collect_stats": lambda: collect_stats(s), "learn": lambda: learn(s, manual=True),
                     "check_profile": lambda: check_profile(s, manual=True)}[req]()
                except Exception as e:  # noqa: BLE001
                    store.log("error", "check", f"{req} に失敗しました: {type(e).__name__}: {str(e)[:150]}")
                store.update_status(**{{"check_mentions": "mention_checked", "shadow_check": "shadow_at", "collect_stats": "stats_checked",
                                        "learn": "learn_at", "check_profile": "profile_at"}[req]: time.time()})   # Discord の表示が「終わった」と分かるように
            elif req == "check_dm":            # 管理サイトの「今すぐDMを確認」
                try:
                    run_dms(s, manual=True)
                except NotLoggedIn as e:
                    store.update_status(logged_in=isinstance(e, LayoutChanged))
                    store.log("error", "login", str(e))
                except ChatLocked as e:
                    store.update_status(chat_unlocked=False)
                    store.log("error", "dm", str(e))
                except Exception as e:  # noqa: BLE001
                    store.log("error", "dm", f"DMの確認に失敗しました: {e}")
                next_dm = time.time() + max(2, int(s["dm_interval_min"])) * 60
            if s["paused"]:
                time.sleep(TICK)
                continue
            try:
                ai_tick(s)
            except Exception as e:  # noqa: BLE001  AI がだめでも予約投稿は止めない
                store.log("error", "ai", f"AI の投稿の準備でつまずきました: {type(e).__name__}")
            row = None if s.get("post_hold") or posts_held() else due_post()   # 投稿だけ止めている（シャドウバンの疑いなど）ときは、予約を待たせる
            if row and not skip_late(row):
                run_post(s, row)
            if s["dm_enabled"] and time.time() >= next_dm:
                next_dm = _auto_dm(s)
            routines(s)
        except Exception:  # noqa: BLE001
            store.log("error", "loop", traceback.format_exc()[-800:])
        for _ in range(TICK):
            if _stop:
                break
            time.sleep(1)
    screen.stop()
    store.log("info", "stop", "常駐プロセスを止めました")


if __name__ == "__main__":
    main()
