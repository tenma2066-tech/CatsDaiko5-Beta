"""仕事ごとの状態と、休み（門）。お店のボット・Sala・お知らせは、全部この表を読む（止まっているかの判定を、ほかに書かない）。

- ok＝動いている ／ rest＝休んでいて、next_at にまた確かめる ／ stopped＝人が何かするまで動かない ／ off＝使っていない
- "x" は X 全体の門。閉じている間は、X を開く仕事を全部休む。"dm" は、チャットだけの門（投稿は続ける）
- 台帳にあるので、常駐を起動し直しても休みは続く
"""
import time

from . import store

NAMES = {"x": "X につなぐこと", "post": "投稿", "dm": "DM の自動返信", "mention": "リプライの返事", "stats": "数字集め", "learn": "学び",
         "shadow": "シャドウバンの見張り", "profile": "プロフィールの招待", "login": "ログインの窓口"}
REST_SEC = 30 * 60
SHORT_SEC = 20 * 60      # 画面の部品が 1 回出遅れただけかもしれないときの休み


def get(name) -> dict:
    with store.db() as d:
        r = d.execute("SELECT * FROM health WHERE name=?", (name,)).fetchone()
    return dict(r) if r else {"name": name, "state": "ok", "why": "", "since": None, "last_ok": None, "next_at": None, "fails": 0, "detail": ""}


def all() -> dict:      # noqa: A001
    with store.db() as d:
        return {r["name"]: dict(r) for r in d.execute("SELECT * FROM health")}


def _set(name, state, why="", next_at=None, detail=None, good=False, failed=False):
    """状態を書く。戻り値は (前の状態, 続けて失敗した回数)。since は、状態が変わったときだけ動かす。"""
    now = time.time()
    with store.tx() as d:
        r = d.execute("SELECT * FROM health WHERE name=?", (name,)).fetchone()
        old = r["state"] if r else "ok"
        fails = 0 if good else int(r["fails"] if r else 0) + (1 if failed else 0)
        since = r["since"] if r and old == state and r["since"] else now
        last = now if good else (r["last_ok"] if r else None)
        det = detail if detail is not None else (r["detail"] if r else "")
        d.execute("INSERT INTO health(name, state, why, since, last_ok, next_at, fails, detail) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                  "state=excluded.state, why=excluded.why, since=excluded.since, last_ok=excluded.last_ok, next_at=excluded.next_at, "
                  "fails=excluded.fails, detail=excluded.detail", (name, state, str(why)[:300], since, last, next_at, fails, str(det)[:300]))
    return old, fails


def ok(name, detail=None):
    """うまくいった。止まっていたのなら「直った」と 1 回だけ記録する。"""
    old, _ = _set(name, "ok", detail=detail, good=True)
    if old in ("rest", "stopped"):
        store.log("info", "health", f"✅ {NAMES.get(name, name)}：直りました")


def fail(name, why, state="rest", rest_sec=REST_SEC) -> int:
    """うまくいかなかった。止まった瞬間だけ error で記録する。戻り値は続けて失敗した回数。"""
    why = str(why).rstrip("。")
    nxt = time.time() + rest_sec if state == "rest" else None
    before = get(name)
    old, fails = _set(name, state, why, next_at=nxt, failed=True)
    if old != state or before.get("why") != str(why)[:300]:
        tail = f"。{when(nxt)}にまた確かめます" if nxt else "。オーナーの操作を待っています"
        store.log("error", "health", f"⛔ {NAMES.get(name, name)}が止まりました：{why}{tail}")
    return fails


def close_for(e, name) -> str:
    """全体の故障（断られた・ログイン切れ・画面の変わり目 など）を、どの門を閉じるかに直す。閉じた門の名前（全体の故障でなければ空）。
    くり返すほど間をあける（倍々・最大 6 時間）。DM が断られたときの決まりは dm.py にある。"""
    kinds = {c.__name__ for c in type(e).__mro__}
    if "AccountLocked" in kinds:
        stop("x", str(e))
        return "x"
    if "LayoutChanged" in kinds:      # その画面だけが変わったことが多いので、その仕事だけ休む。1 回目は出遅れのことがあるので短く
        gate, n = name, int(get(name)["fails"])
        fail(gate, str(e), rest_sec=min(6 * 3600, 2 * 3600 * 2 ** (min(6, n) - 1)) if n else SHORT_SEC)      # 続いたら 2・4・6 時間
        return gate
    if "Blocked" in kinds:
        gate, base = "x", REST_SEC
    elif "NotLoggedIn" in kinds or "BrowserMissing" in kinds:
        gate, base = "x", 3600
    else:
        return ""
    fail(gate, str(e), rest_sec=min(6 * 3600, base * 2 ** min(6, int(get(gate)["fails"]))))
    return gate


def stop(name, why) -> int:
    return fail(name, why, state="stopped")


def off(name):
    _set(name, "off", good=False)


def when(ts) -> str:
    from . import logic
    return logic.fmt_jst(ts)


def allowed(name, now=None) -> bool:
    """いま、その仕事で X を開いてよいか。"x" が閉じていれば、どれもだめ。休みの時刻が来たら、1 回確かめてよい。"""
    now = time.time() if now is None else now
    for n in ({"x", name}):
        h = get(n)
        if h["state"] == "stopped" or (h["state"] == "rest" and now < float(h["next_at"] or 0)):
            return False
    return True


def reopen(name):
    """オーナーが「もう一度確かめる」を押した・ログインし直した：次の回で確かめる（回数は残す。うまくいったら ok() で 0 に戻る）。"""
    h = get(name)
    if h["state"] in ("rest", "stopped"):
        _set(name, "rest", h["why"], next_at=time.time())
