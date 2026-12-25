"""AI（Haiku）の使用量の記録。1 回 1 行で残し、今日の分は設定 ai_usage にもまとめる（パネルと Sala が読む）。"""
import time

from . import logic, store

AI_FAIL_ALERT = 3   # その日の AI の失敗がこの回数になったら知らせる（1 回だけ）


def used(use, yen, ok=True, why=""):
    now = time.time()
    day = logic.jst_day_start(now)
    with store.db() as d:
        d.execute("INSERT INTO ai_calls(at, use, ok, yen, why) VALUES(?,?,?,?,?)", (now, use, 1 if ok else 0, float(yen or 0), str(why)[:200]))
        d.execute("DELETE FROM ai_calls WHERE at<?", (now - 90 * 86400,))
    u = store.get("ai_usage") or {}
    if u.get("day") != day:
        u = {"day": day, "n": 0, "yen": 0.0, "fail": 0}
    u["n"] += 1
    u["yen"] = round(float(u.get("yen") or 0) + float(yen or 0), 3)
    if not ok:
        u["fail"] = int(u.get("fail") or 0) + 1
        if u["fail"] == AI_FAIL_ALERT:
            store.log("error", "ai", f"AI の失敗が今日 {AI_FAIL_ALERT} 回になりました（投稿は元の文で続けます。DM は人に渡します）")
    store.put("ai_usage", u)


def ai_used(yen, ok=True):      # 前の呼び方。使い道の名前つきの used() に置きかえていく
    used("other", yen, ok)
