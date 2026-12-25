"""常駐プロセス：予約投稿・DM の返信・見回り・頼みごとを、1 つずつ順番に片づける。

お店のボット（discord_free/xbotmac.py）が起動して見張る。中身は posting（投稿）・dm（DM）・checks（見回り）・xlogin（ログイン）にあり、
ここは順番を決めるだけ。どれか 1 つがつまずいても、ほかは続ける。"""
import os
import signal
import time
import traceback

from . import checks, control, dm, health, posting, store, xlogin

TICK = 20                 # 何秒ごとに見るか
LOCK_NAME = "worker.lock"
TRIP = 3                  # 投稿の仕事が同じわけで続けてつまずいたら、休む回数
STUCK = {"told": 0.0}     # 固まったと知らせた、ログインの作業（始めた時刻）
_stumble = {"why": "", "n": 0}


def _sig(*_):
    control.stop.set()


def _short(e) -> str:
    return f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}"


# ---------------------------------------------------------------- 頼みごと（パネル・Sala・「今すぐ」のボタン）
def _dm_once(s):
    """「1 回だけ確かめる」：止まっている DM の門を、この 1 回だけ通す。"""
    health.reopen("dm")
    return dm.command(s)


def _x_once(s):
    health.reopen("x")
    return checks.check_login(s)


COMMANDS = {
    "check_login": checks.check_login, "snapshot": checks.snapshot, "check_mentions": checks.mentions_now, "shadow_check": checks.shadow_now,
    "collect_stats": checks.stats_now, "learn": checks.learn_now, "check_profile": checks.profile_now,
    "check_dm": dm.command, "dm_retry": _dm_once, "x_retry": _x_once,
}


def take_old_request() -> None:
    """古い形の頼みごと（設定 request）が入っていたら、表へ移す。"""
    with store.tx() as d:
        r = d.execute("SELECT v FROM settings WHERE k='request'").fetchone()
        kind = (r["v"] if r else "").strip('"')
        if kind:
            d.execute("UPDATE settings SET v='\"\"' WHERE k='request'")
            d.execute("INSERT INTO commands(kind, who, at) VALUES(?,?,?)", (kind, "old", time.time()))


def run_command(s) -> bool:
    """待っている頼みごとを 1 つだけ片づける。何かしたら True。結果（終わった・何もなかった・だめだった）は必ず書く。"""
    take_old_request()
    now = time.time()
    with store.tx() as d:
        r = d.execute("SELECT * FROM commands WHERE state='waiting' ORDER BY id LIMIT 1").fetchone()
        if not r:
            return False
        d.execute("UPDATE commands SET state='running', started=? WHERE id=?", (now, r["id"]))
    fn = COMMANDS.get(r["kind"])
    if fn is None:
        state, text = "failed", "知らない頼みごとです"
    else:
        control.beat(r["kind"])
        try:
            state, _n, text = fn(s)
        except Exception as e:  # noqa: BLE001
            state, text = "failed", _short(e)
            store.log("error", "check", f"頼みごと（{r['kind']}）に失敗しました：{text}")
    with store.tx() as d:
        d.execute("UPDATE commands SET state=?, done=?, result=? WHERE id=?", (state, time.time(), str(text)[:500], r["id"]))
        d.execute("DELETE FROM commands WHERE done<?", (now - 30 * 86400,))
    return True


# ---------------------------------------------------------------- 常駐
def single_instance():
    """同じデータで2つ動かさない（Mac では Discord のボットが起動するので、再起動の重なりで二重投稿しないように）。
    持てたらファイルを返す（プロセスが終わるまで持ち続ける）。ほかが動いていれば None。"""
    import fcntl
    os.makedirs(store.DATA_DIR, mode=0o700, exist_ok=True)
    f = open(os.path.join(store.DATA_DIR, LOCK_NAME), "a+")
    for _ in range(5):     # 見張る側が確かめている一瞬と重なることがあるので、少し待つ
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(0.4)
    else:
        f.close()
        return None
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    return f


def step() -> None:
    """1 回分。順番は、投稿 → 頼みごと → 投稿の準備 → DM → 見回り（投稿の時刻が来たら、ほかは区切りでゆずる）。"""
    stuck = xlogin.MANAGER.stuck()
    if stuck:                        # しるしを打たない → お店のボットが、固まったとみて起こし直す
        if STUCK["told"] != stuck:
            STUCK["told"] = stuck
            store.log("error", "login", f"ログイン・暗証番号の作業（{health.when(stuck)} に始めた分）が終わりません。投稿と DM が止まっているので、20 分ほどで自動で起こし直します")
        return
    control.beat()
    if xlogin.MANAGER.active():      # ログイン中はブラウザ（プロフィール）を使わない
        return
    s = store.get_all()
    try:
        did = posting.tick(s)        # 一時停止の間は、遅れた回の片づけだけをする
        _stumble.update(why="", n=0)
        if did:
            return
    except Exception as e:  # noqa: BLE001  投稿がつまずいても、頼みごとと DM は進める（途中だった回は、次の回で続きを決める）
        why = _short(e)
        store.log("error", "post", f"投稿の仕事でつまずきました（{why}）")
        _stumble.update(why=why, n=_stumble["n"] + 1 if _stumble["why"] == why else 1)
        if _stumble["n"] >= TRIP and health.allowed("post"):      # 休みのあいだも続くときは、のばさない
            health.fail("post", f"同じつまずきが続いています（{why}）")
    if run_command(s) or s["paused"]:
        return
    for name, fn in (("ai", posting.ai_tick), ("dm", dm.tick), ("check", checks.routines)):
        if control.interrupted() or posting.post_waiting():
            return
        try:
            control.beat(name)
            fn(store.get_all())
        except Exception as e:  # noqa: BLE001  どれかがだめでも、ほかと予約投稿は止めない
            store.log("error", name, f"つまずきました（{_short(e)}）")


WINDOW_RETRY_SEC = 600
WINDOW_TRIES = 10          # 1 秒おきに、何回まで開き直すか


def open_window() -> bool:
    """ログインの情報・暗証番号を受け取る窓口（127.0.0.1 のみ）を開く。開けなくても、投稿は続ける（あとでまた試す）。"""
    try:
        for left in range(WINDOW_TRIES - 1, -1, -1):      # 入れ替えの直後は、前の常駐がまだ閉じきっていないことがある
            try:
                xlogin.serve()
                break
            except OSError:
                if not left or control.stop.is_set():
                    raise
                control.stop.wait(1)
    except OSError as e:
        health.fail("login", f"ログインの窓口を開けません（{e.strerror or type(e).__name__}）。投稿は続けます", rest_sec=WINDOW_RETRY_SEC)
        return False
    health.ok("login")
    return True


def main():
    lock = single_instance()
    if lock is None:
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [warn] start: ほかの常駐プロセスが動いているので、起動しません", flush=True)
        return
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    version = os.path.basename(os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")))
    store.update_status(version=version, started=time.time(), pid=os.getpid(), login_busy=0)
    store.log("info", "start", f"常駐プロセスを起動しました（{version}）")
    with store.tx() as d:
        d.execute("UPDATE commands SET state='failed', done=?, result='途中で止まりました。もう一度押してください' WHERE state='running'", (time.time(),))
    try:
        posting.recover()
    except Exception as e:  # noqa: BLE001
        store.log("error", "post", f"途中だった投稿の片づけでつまずきました（{_short(e)}）")
    window, tried = open_window(), time.time()
    while not control.stop.is_set():
        try:
            if not window and time.time() - tried >= WINDOW_RETRY_SEC:
                window, tried = open_window(), time.time()
            step()
        except Exception:  # noqa: BLE001
            try:
                store.log("error", "loop", traceback.format_exc()[-800:])
            except Exception as e:  # noqa: BLE001  台帳に書けないときも、常駐は落とさない
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [error] loop: {_short(e)}", flush=True)
        control.stop.wait(2 if xlogin.MANAGER.active() else TICK)
    xlogin.MANAGER.finish()
    store.update_status(pid=None, doing="", login_busy=0)
    store.log("info", "stop", "常駐プロセスを止めました")
    lock.truncate(0)          # 終わったあとに、古い番号を「動いている」と読まれないように


if __name__ == "__main__":
    main()
