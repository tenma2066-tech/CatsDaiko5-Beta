"""一定の間隔でやること：リプライの返事・数字集め・学び・シャドウバンの見張り・プロフィールの招待・ログインの確認。

どの仕事も f(s) → (状態, 件数, オーナーが読む文)。状態は ok（できた）・empty（何もなかった）・failed（できなかった）。
X を開く前に門（health）を見て、うまくいったら health.ok、全体の故障なら health.close_for で門を閉じる（run がまとめてやる）。"""
import json
import random
import statistics
import time
from datetime import datetime

from . import ai, aiuse, control, health, invite, logic, posting, store
from .browser import Browser, Canceled, LayoutChanged, NotLoggedIn, Unsure

TRIP = 3      # ふつうの失敗（時間切れなど）が、この回数続いたら「止まりました」と知らせる


def _ts(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _due(st, key, every_sec):
    return time.time() - float((st or {}).get(key) or 0) >= every_sec


def _busy() -> bool:
    """区切りで切り上げるか（止まる・ログインが待っている・予約の時刻が来た）。"""
    return control.interrupted() or posting.post_waiting()


def run(name, fn, s, manual=False, **kw):
    """1 つの仕事を、門を見てから動かす。戻り値は (状態, 件数, 文)。例外は外へ出さない。"""
    if not health.allowed(name):
        x, own = health.get("x"), health.get(name)
        h = x if x["state"] in ("rest", "stopped") else own
        tail = f"（{health.when(h['next_at'])}にまた確かめます）" if h["next_at"] else "（オーナーの操作を待っています）"
        return "failed", 0, f"いまは休んでいます：{h['why']}{tail}"
    try:
        out = fn(s, manual, **kw)
    except Exception as e:  # noqa: BLE001
        why = str(e).splitlines()[0][:200] if str(e) else type(e).__name__
        if isinstance(e, NotLoggedIn) and not isinstance(e, LayoutChanged):
            store.update_status(logged_in=False, login_checked=time.time())
        if not health.close_for(e, name):
            streak = int((store.get("status") or {}).get("fails_" + name) or 0) + 1
            store.update_status(**{"fails_" + name: streak})
            if streak >= TRIP:
                health.fail(name, f"{streak} 回続けて失敗しました：{why}", rest_sec=3600)
            else:
                store.log("warn", "check", f"{health.NAMES.get(name, name)}でつまずきました（{why}）")
        return "failed", 0, why
    if (store.get("status") or {}).get("fails_" + name):
        store.update_status(**{"fails_" + name: 0})
    if out[0] != "failed":
        health.ok(name)
    return out


def _opened(b):
    """X を開いて、ログインしていることを確かめた。"""
    b.require_login()
    health.ok("x")
    store.update_status(logged_in=True, login_checked=time.time())


# ---------------------------------------------------------------- ログインの確認・画面の記録
def _login(s, manual):
    with Browser() as b:
        try:
            _opened(b)
        finally:
            shot = b.shot("login-check")
            if shot:
                store.update_status(login_shot=shot)
    store.log("info", "login", "Xにログインしています")
    return "ok", 1, "X にログインしています"


def check_login(s):
    """手動の確認。休んでいる間でも、オーナーが押したら 1 回だけ確かめる。"""
    h = health.get("x")
    if h["state"] in ("rest", "stopped"):
        health.reopen("x")
    return run("x", _login, s, True)


def snapshot(s):
    try:
        with Browser() as b:
            shots = b.snapshot()
    except Exception as e:  # noqa: BLE001
        return "failed", 0, f"画面の記録を撮れませんでした：{str(e)[:150] or type(e).__name__}"
    store.update_status(snapshots=shots, snapshot_at=time.time())
    store.log("info", "check", "画面の記録を撮りました（何も送っていません）")
    return "ok", len(shots or []), "画面の記録を撮りました（何も送っていません）"


# ---------------------------------------------------------------- プロフィールの招待リンク
PROFILE_EVERY = 6 * 3600


def _profile(s, manual):
    """プロフィールのリンクが切れた Discord 招待なら、いまの招待に直す（2026-12-23・オーナーの依頼「自動で更新」）。
    ほかのサイトのリンクや、まだ生きている招待には触らない。生きているか分からないとき（通信の失敗）も触らない。"""
    want = invite.current(s, time.time())
    if not want:
        return "empty", 0, "お店の招待リンクがまだ決まっていません"
    good = logic.invite_code(want)

    def note(code, ok):
        store.put("profile_invite", {"at": time.time(), "code": code, "ok": ok})
    with Browser() as b:
        _opened(b)
        me = b.my_handle()
        if not me:
            raise RuntimeError("自分のユーザー名が分かりません")
        link = b.profile_link(me)
        if link is None:
            note("", None)
            return "failed", 0, "プロフィールのリンクを読めませんでした（触っていません）"
        code = logic.invite_code(link)
        if not code:
            note("", None)
            return "empty", 0, "プロフィールに Discord の招待は出ていません（触っていません）"
        alive = True if code == good else invite.alive(code)
        if alive is None:
            note(code, None)
            return "failed", 0, "プロフィールの招待が生きているか、確かめられませんでした（触っていません）"
        if alive:
            note(code, True)
            return "ok", 0, "プロフィールの招待は、そのままで大丈夫です"
        if invite.alive(good) is not True:      # 直す先が生きていると分かってから
            note(code, False)
            return "failed", 0, "プロフィールの招待が切れています。直す先の招待が生きているか分からないので、まだ直していません"
        if s["dry_run"]:
            note(code, False)
            return "empty", 0, "プロフィールの招待が切れています（下書きモードなので直していません）"
        b.set_profile_link(want.split("://", 1)[1])
        now_code = logic.invite_code(b.profile_link(me))
    note(now_code, now_code == good)
    if now_code != good:
        raise RuntimeError("プロフィールを保存しましたが、リンクが変わったことを確かめられませんでした")
    store.log("warn", "login", "🔗 X のプロフィールの招待リンクが切れていたので、いまの招待に直しました")
    return "ok", 1, "切れていた招待を、いまの招待に直しました"


def profile_now(s):
    return run("profile", _profile, s, True)


# ---------------------------------------------------------------- リプライ・メンションの返事
MENTION_OLD_SEC = 48 * 3600   # これより古いメンションには返さない（はじめて見たときの分も返さない）。2026-12-07 に 24→48時間


def _mentions(s, manual):
    """メンション・リプライを読み、まだ見ていないものに AI が返事をする（要対応は知らせるだけ・スパムは返さない）。
    送る直前に「送っている」と台帳に書く。そのあと何が起きても、同じリプライには二度と返さない。"""
    dry = bool(s.get("dry_run"))
    with store.db() as d:
        first = d.execute("SELECT COUNT(*) AS n FROM mentions").fetchone()["n"] == 0
        seen = {r["id"] for r in d.execute("SELECT id FROM mentions WHERE action != 'dry'")}
        recent = d.execute("SELECT COUNT(*) AS n FROM mentions WHERE action IN ('reply','unsure') AND at>?", (time.time() - 3600,)).fetchone()["n"]
    n = {"new": 0, "reply": 0, "handoff": 0, "skip": 0}
    with Browser() as b:
        _opened(b)
        me = (b.my_handle() or "").lower()
        if not me:
            raise RuntimeError("自分のユーザー名が分かりません")
        rows = [r for r in b.mentions(20) if r["id"] and r["author"].lower() != me]
        for r in sorted(rows, key=lambda r: r["time"]):
            if r["id"] in seen:
                continue
            if _busy():
                break
            control.beat("mention")
            n["new"] += 1

            def note(action, reply="", reason="", r=r):
                with store.db() as d:
                    d.execute("INSERT INTO mentions(id, author, text, at, action, reply, reason) VALUES(?,?,?,?,?,?,?) "
                              "ON CONFLICT(id) DO UPDATE SET action=excluded.action, reply=excluded.reply, reason=excluded.reason, at=excluded.at",
                              (r["id"], r["author"], (r["text"] or "")[:500], time.time(), action, reply[:500], reason[:200]))

            def handoff(reason, told="", r=r, note=note):      # told＝記録に書くわけ（AI が書いたわけは、表の側だけに入れる）
                with store.db() as d:
                    d.execute("INSERT OR IGNORE INTO handoffs(conv, msg_hash, who, rule_id, snippet, at) VALUES(?,?,?,?,?,?)",
                              ("tw:" + r["id"], r["id"], "@" + r["author"], None, (r["text"] or "")[:200], time.time()))
                note("handoff", reason=reason)
                n["handoff"] += 1
                store.log("warn", "handoff", f"要対応（リプライ）：{told or reason}（https://x.com/i/status/{r['id']}）")
            if first or time.time() - _ts(r["time"]) > MENTION_OLD_SEC:
                note("old")
                continue
            if not ai.enabled():
                note("noai")
                continue
            if recent + n["reply"] >= int(s.get("mention_max_hour") or 6):
                break   # 1時間の上限：残りは次の回に（「見た」にしない）
            th = b.thread_check(r["author"], r["id"], me)   # もう返したか・自分あてか（オーナーが手で返した分に二重に返さない）
            if not th["found"]:
                note("gone")
                continue
            if th["replied"]:
                note("manual", reason="もう返事がある（手で返した分も）")
                n["skip"] += 1
                continue
            if not (th["parent_mine"] or "@" + me in (r["text"] or "").lower()):
                note("not_for_me", reason="自分の投稿への返信でも、自分あてでもない（ほかの人どうしの会話）")
                n["skip"] += 1
                continue
            try:
                res, yen = ai.write_public_reply(s.get("ai_persona") or "", s.get("ai_facts") or "", r["text"], "@" + r["author"])
                aiuse.used("mention", yen)
            except ai.AIError as e:
                aiuse.used("mention", e.yen, ok=False, why=str(e))
                handoff("AI が返事を作れませんでした")
                continue
            if res["action"] == "handoff":
                handoff(res["reason"] or "人が答えたほうがよい内容", ai.HANDOFF_WHY)
                continue
            if res["action"] != "reply":
                note("skip", reason=res["reason"])
                n["skip"] += 1
                continue

            def before(note=note, res=res):
                now = store.get_all()
                if now["paused"] or not (manual or now.get("mention_reply")) or bool(now["dry_run"]):
                    return False
                note("unsure", res["text"], "送っている途中")
                return True
            try:
                b.reply_to(r["author"], r["id"], res["text"], dry, before_send=before)
            except Canceled:
                break
            except Unsure:
                n["reply"] += 1
                store.log("warn", "mention", f"リプライの返事を送りましたが、出たか確かめられませんでした（もう一度は送りません・https://x.com/i/status/{r['id']}）")
                continue
            note("dry" if dry else "reply", res["text"], res["reason"])
            n["reply"] += 1
            store.log("info", "mention", f"🤖 リプライに{'返事を下書きしました（送っていません）' if dry else '返事をしました'}")
            control.stop.wait(random.uniform(20, 50))
    store.update_status(mention_checked=time.time(), mention_new=n["new"])
    text = f"新しい {n['new']}件・返事 {n['reply']}件・要対応 {n['handoff']}件・返さない {n['skip']}件"
    if n["reply"] or n["handoff"]:
        store.log("info", "mention", "リプライを確認しました：" + text)
    return ("ok" if n["new"] else "empty"), n["new"], text if n["new"] else "新しいリプライはありません"


def mentions_now(s):
    return run("mention", _mentions, s, True)


# ---------------------------------------------------------------- 数字集め
# 投稿の数字は、出てから 24 時間と 72 時間の 2 回だけ、1 つずつ開いて数える（同じ経過時間でないと、新しい投稿ほど少なく見える）。
# 全部は数えない：1 回に数件ずつの見本。読めなかった数字は NULL のまま（0 と書かない・前の数字を消さない）。
AGES = (72, 24)          # 大事な順
AGE_WIDTH = 30           # その時間から、何時間のあいだなら数えてよいか
OPEN_MAX = 4             # 1 回に、それぞれの経過時間で開く数
STAT_COLS = ("views", "likes", "replies", "reposts", "bookmarks")


def _save_stat(d, r, now, measured):
    """一覧で見つけた投稿を覚える。measured なら、開いて数えた数字と、そのときの経過時間も書く。"""
    posted = _ts(r["time"]) if r.get("time") else r.get("posted")
    d.execute("INSERT INTO post_stats(id, text, posted, checked, pinned) VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
              "pinned=excluded.pinned, text=COALESCE(NULLIF(excluded.text, ''), text)", (r["id"], (r.get("text") or "")[:1000], posted, now, 1 if r.get("pinned") else 0))
    if measured:
        d.execute("UPDATE post_stats SET checked=?, age_h=?, " + ", ".join(f"{c}=COALESCE(?, {c})" for c in STAT_COLS) + " WHERE id=?",
                  (now, round((now - posted) / 3600, 1), *[measured.get(c) for c in STAT_COLS], r["id"]))


def _to_measure(d, now):
    """いま数える投稿：(経過時間, 行) を、大事な順に。72 時間の分は、24 時間に数えた投稿を先に。"""
    out = []
    for age in AGES:
        out += d.execute("SELECT id, text, posted, pinned FROM post_stats WHERE COALESCE(pinned, 0)=0 AND posted BETWEEN ? AND ? AND COALESCE(age_h, 0)<? "
                         "ORDER BY (age_h IS NULL), substr(id, -3), id LIMIT ?",
                         (now - (age + AGE_WIDTH) * 3600, now - age * 3600, age, OPEN_MAX)).fetchall()
    return [dict(r) for r in out]


def _stats(s, manual):
    now = time.time()
    with Browser() as b:
        _opened(b)
        me = b.my_handle()
        if not me:
            raise RuntimeError("自分のユーザー名が分かりません")
        rows = [r for r in b.my_posts(me, 40) if r["id"] and r.get("time")]
        with store.db() as d:
            for r in rows:
                _save_stat(d, r, now, None)
            for r in d.execute("SELECT tweet_id, text, done_at FROM runs WHERE state='posted' AND tweet_id IS NOT NULL AND done_at>?", (now - 5 * 86400,)).fetchall():
                d.execute("INSERT OR IGNORE INTO post_stats(id, text, posted, checked, pinned) VALUES(?,?,?,?,0)", (r["tweet_id"], (r["text"] or "")[:1000], r["done_at"], now))
            todo = _to_measure(d, now)
        got = miss = 0
        for r in todo:
            if _busy():
                break
            control.beat("stats")
            m = b.post_views(me, r["id"])
            if not m or m.get("views") is None:
                miss += 1
                continue
            got += 1
            with store.db() as d:
                _save_stat(d, r, time.time(), m)
    if not rows:
        raise RuntimeError("自分の投稿の一覧を読めませんでした（0 件）")
    if miss and not got and miss >= 3:
        raise RuntimeError(f"投稿を {miss} 件開きましたが、表示の数を 1 つも読めませんでした（X の画面が変わったのかもしれません）")
    store.update_status(stats_checked=time.time(), stats_n=got)
    if got:
        store.log("info", "stats", f"投稿の数字を集めました：{got}件" + (f"（読めなかった {miss}件）" if miss else ""))
    return ("ok" if got else "empty"), got, f"数字を {got} 件集めました" if got else "いま数える時期の投稿はありません（出てから 24 時間と 72 時間に数えます）"


def stats_now(s):
    return run("stats", _stats, s, True)


# ---------------------------------------------------------------- 学び
LEARN_MIN = 12           # これより少なければ、まとめを作らない
LEARN_DAYS = 30
BANDS = (("朝（6〜11時）", 6, 11), ("昼（11〜17時）", 11, 17), ("夜（17〜23時）", 17, 23), ("深夜（23〜6時）", 23, 30))


def learn_table(rows) -> tuple[str, list[int]]:
    """時間帯ごとの件数と、表示のまん中の値。戻り値は (表の文, はっきりよかった時刻)。rows は数えた経過時間がそろったもの。"""
    whole = statistics.median(r["views"] for r in rows)
    out, best = [f"全部：{len(rows)}件・まん中 {whole:g}"], []
    for name, lo, hi in BANDS:
        v = [r["views"] for r in rows if lo <= (r["hour"] if r["hour"] >= 6 else r["hour"] + 24) < hi]
        out.append(f"{name}：{len(v)}件" + (f"・まん中 {statistics.median(v):g}" if v else ""))
    for h in range(24):
        v = [r["views"] for r in rows if r["hour"] == h]
        if len(v) >= 4 and statistics.median(v) >= whole * 1.2 and len(rows) - len(v) >= 4:
            best.append((statistics.median(v), h))
    return "\n".join(out), [h for _, h in sorted(best, reverse=True)[:4]]


def _learn(s, manual):
    """同じ経過時間（72 時間）で数えた数字から、時間帯と文のちがいをまとめる。X は開かない。文の言い換えには使わず、オーナーに見せるだけ。"""
    with store.db() as d:
        rows = [dict(r) for r in d.execute("SELECT * FROM post_stats WHERE posted>? AND age_h>=72 AND views IS NOT NULL AND COALESCE(pinned, 0)=0 ORDER BY views DESC",
                                           (time.time() - LEARN_DAYS * 86400,))]
    if len(rows) < LEARN_MIN:
        return "empty", len(rows), f"まとめるには、まだ数字が足りません（{len(rows)}件・{LEARN_MIN}件から）"
    if not ai.enabled():
        return "failed", 0, "AI の鍵が無いので、まとめを作れません"
    for r in rows:
        r["hour"] = datetime.fromtimestamp(r["posted"], logic.JST).hour
    table, best = learn_table(rows)
    k = min(6, len(rows) // 3)
    try:
        res, yen = ai.analyze_posts(table, rows[:k], rows[-k:])
        aiuse.used("learn", yen)
    except ai.AIError as e:
        aiuse.used("learn", e.yen, ok=False, why=str(e))
        return "failed", 0, str(e)
    with store.db() as d:
        d.execute("INSERT INTO insights(at, summary, tips, best_hours, n) VALUES(?,?,?,?,?)",
                  (time.time(), res["summary"], json.dumps(res["tips"], ensure_ascii=False), json.dumps(best), len(rows)))
        d.execute("DELETE FROM insights WHERE id < (SELECT MAX(id) - 100 FROM insights)")
    store.put("ai_insights", res["summary"] + "\n" + "\n".join("・" + t for t in res["tips"]))
    store.log("info", "insight", f"📈 投稿の学びをまとめました（{len(rows)}件から）：{res['summary'][:120]}")
    return "ok", len(rows), f"{len(rows)}件からまとめました：{res['summary'][:200]}"


def learn_now(s):
    out = run("learn", _learn, s, True)
    store.update_status(learn_at=time.time())
    return out


# ---------------------------------------------------------------- シャドウバンの見張り
SHADOW_MIN_AGE = 20 * 60   # 検索に出るまで時間がかかるので、これより新しい投稿では確かめない


def views_drop(rows) -> str:
    """表示が急に減っていないか。rows は新しい順の {views}（出てから 24 時間前後で数えたものだけ）。減っていれば文。"""
    if len(rows) < 12:
        return ""
    recent, before = statistics.median(r["views"] for r in rows[:5]), statistics.median(r["views"] for r in rows[5:])
    return f"表示回数が急に減っています（最近のまん中 {int(recent)}・いつも {int(before)}）" if before >= 50 and recent < before * 0.2 else ""


def _shadow(s, manual):
    """シャドウバン（見えにくくされる制限）の見張り。結果は 4 つ：問題なし・気配・疑いが強い・確かめられなかった。
    ①アカウントの制限の表示 ②「from:自分」の検索に最近の投稿が出るか ③ユーザー検索に自分が出るか ④表示が急に減っていないか。
    疑いが強いのが 2 回続いたら、投稿を止める（1 回目は知らせるだけ）。"""
    sig, checked = [], False
    with Browser() as b:
        _opened(b)
        banner = b.account_banner()
        if banner:
            sig.append(("bad", f"アカウントに「{banner}」の表示"))
        me = b.my_handle()
        now = time.time()
        fresh = [r for r in b.my_posts(me, 12) if not r["pinned"] and SHADOW_MIN_AGE < now - _ts(r["time"]) < 7 * 86400][:3]
        works = None
        if fresh:
            found = set(b.search_from_ids(me))
            missing = [r for r in fresh if r["id"] not in found]
            works = True if len(missing) < len(fresh) else b.search_works()
            if not works:      # 検索そのものが止まっている → シャドウバンとは言えない（まちがって投稿を止めない）
                sig.append(("info", "X の検索が動いていないため、検索の確認はできませんでした"))
            else:
                checked = True
                if len(missing) == len(fresh):
                    sig.append(("bad", f"「from:自分」の検索に最近の投稿が出ません（{len(fresh)}件中0件・サーチバンの疑い）"))
                elif missing:
                    sig.append(("warn", f"「from:自分」の検索に出ない投稿があります（{len(fresh)}件中{len(fresh) - len(missing)}件）"))
        else:
            sig.append(("info", "最近の投稿を読めなかったので、検索の確認はできませんでした"))
        if works is not False and not b.user_search_hit(me) and (works or b.search_works()):
            sig.append(("warn", "ユーザー検索に自分が出ません（サジェストバンの疑い）"))
    with store.db() as d:
        rows = [dict(r) for r in d.execute("SELECT views FROM post_stats WHERE views IS NOT NULL AND COALESCE(pinned, 0)=0 AND age_h BETWEEN 24 AND 60 AND posted>? "
                                           "ORDER BY posted DESC LIMIT 25", (now - 14 * 86400,))]
    drop = views_drop(rows)
    if drop:
        sig.append(("warn", drop))
    levels = {lv for lv, _ in sig}
    level = "bad" if "bad" in levels else "warn" if "warn" in levels else "ok" if checked else "unknown"
    old = store.get("shadow") or {}
    store.put("shadow", {"at": now, "level": level, "signals": [t for _, t in sig]})
    store.update_status(shadow_at=now)
    text = "・".join(t for _, t in sig)
    if level == "bad":
        if old.get("level") == "bad" and s.get("shadow_autopause") and not s.get("post_hold"):
            store.put("post_hold", "シャドウバンの疑い：" + text[:200])
            store.log("error", "shadow", f"🚨 シャドウバンの疑いが 2 回続いたので、投稿を止めました（DM・リプライの返事は続けます）：{text}")
        elif old.get("level") != "bad":
            store.log("error", "shadow", f"🚨 シャドウバンの疑い：{text}" + ("。次の確認でも同じなら、投稿を止めます" if s.get("shadow_autopause") else ""))
        return "ok", 1, "🚨 " + text
    if level == "warn":
        if old.get("level") != "warn":
            store.log("warn", "shadow", f"⚠️ シャドウバンの気配：{text}")
        return "ok", 1, "⚠️ " + text
    if level == "unknown":
        return "failed", 0, "確かめられませんでした：" + (text or "最近の投稿がありません")
    if old.get("level") in ("bad", "warn"):
        store.log("info", "shadow", "✅ シャドウバンの見張り：問題は見つかりませんでした"
                  + ("（投稿は止めたままです。Discord の「▶️ 投稿を再開」で戻せます）" if s.get("post_hold") else ""))
    return "ok", 0, "✅ 問題は見つかりませんでした" + ("（投稿は止めたままです）" if s.get("post_hold") else "")


def shadow_now(s):
    return run("shadow", _shadow, s, True)


# ---------------------------------------------------------------- 一定の間隔
def routines(s):
    """時刻が来た仕事を 1 つだけやる（残りは次の回。予約投稿を待たせない）。"""
    st = store.get("status") or {}
    jobs = [("profile_at", "profile", _profile, PROFILE_EVERY)]
    if s.get("mention_reply"):
        jobs.append(("mention_at", "mention", _mentions, max(5, int(s.get("mention_interval_min") or 15)) * 60))
    elif health.get("mention")["state"] != "off":
        health.off("mention")
    jobs += [("stats_at", "stats", _stats, max(1, int(s.get("stats_every_h") or 6)) * 3600),
             ("learn_at", "learn", _learn, max(6, int(s.get("learn_every_h") or 24)) * 3600),
             ("shadow_run_at", "shadow", _shadow, max(1, int(s.get("shadow_every_h") or 6)) * 3600)]
    for key, name, fn, every in jobs:
        if not _due(st, key, every) or not health.allowed(name):
            continue
        store.update_status(**{key: time.time()})   # 先に時刻を進める（失敗してもすぐ繰り返さない）
        run(name, fn, s)
        return
