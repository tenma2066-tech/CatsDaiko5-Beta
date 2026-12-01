"""運営の道具（Discord に触らない計算だけ。送るのは bot.py・admin.py）。

- 安全な再起動：実行中・入金確認中の注文が無くなるまで待ってから再起動する（2026-12-01、再起動で実行中の注文を中断させたため）。
  頼み方は2つ：管理パネル「🛟 安全に再起動」／ファイル RESTART_FILE を作る（Claude が Mac の作業のあとに使う）。
- 日報：毎晩 REPORT_AT（日本時間）に、その日の売上・失敗・AI の原価・くじを管理者に知らせる。
- くじの履歴、お客さんの購入履歴の文。
"""
from __future__ import annotations

import datetime
import time
from pathlib import Path

from . import core

RESTART_FILE = Path.home() / "catsdaiko-host" / "restart.request"
BUSY_STATES = ("paying", "starting", "started")   # この状態の注文があるうちは再起動しない
RESTART_WARN_AFTER = 15 * 60                      # これだけ待っても終わらなければ管理者に知らせる
REPORT_AT = (23, 50)                              # 日報を送る時刻（日本時間）
AUTO_RESUME_WITHIN = 2 * 3600                     # 中断されてからこの時間内の注文だけ、自動で続きから実行する

STATE_JA = {"unpaid": "支払い待ち", "paying": "確認中", "hold": "保留", "paid": "支払い済み", "starting": "開始中",
            "started": "実行中", "done": "完了", "dead": "停止"}


def busy(rows: list[dict]) -> list[dict]:
    """いま実行中・入金確認中の注文（再起動すると中断される）。"""
    return [r for r in rows if r.get("state") in BUSY_STATES]


def day_start(now: float | None = None) -> float:
    now = time.time() if now is None else now
    d = datetime.datetime.fromtimestamp(now, core.JST)
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def report_due(last_day: str | None, now: float | None = None) -> bool:
    """日報を送る時刻を過ぎていて、今日まだ送っていないか。"""
    now = time.time() if now is None else now
    d = datetime.datetime.fromtimestamp(now, core.JST)
    return (d.hour, d.minute) >= REPORT_AT and last_day != d.strftime("%Y-%m-%d")


def failures(G, since: float) -> list[tuple[str, str]]:
    """実行に失敗した記録（メニュー, 理由）。"""
    try:
        with G._ledger() as db:
            rows = db.execute("SELECT menu, error FROM job_stats WHERE at >= ? AND ok = 0", (since,)).fetchall()
        return [(str(r["menu"] or ""), str(r["error"] or "")) for r in rows]
    except Exception:  # noqa: BLE001  表が無い（まだ一度も実行していない）など
        return []


def kuji_rows(rows: list[dict], since: float = 0) -> list[dict]:
    return [r for r in rows if r.get("product") == "kuji" and r.get("state") == "done" and isinstance(r.get("result"), dict)
            and float(r.get("created") or 0) >= since]


def report_text(sales: dict, fails: list, ai_cost: dict, kuji: list[dict], labels: dict) -> str:
    """日報。sales＝admin.sales() の結果、ai_cost＝aichat.Store.cost_day() の結果。"""
    per = "・".join(f"{labels.get(k, k)} {v:,}円" for k, v in sorted(sales["per"].items(), key=lambda kv: -kv[1]))
    lines = [f"💰 **売上 {sales['yen']:,}円**（支払い {sales['paid']}件）" + (f"\n> {per}" if per else "")]
    if fails:
        top: dict[str, int] = {}
        for _menu, why in fails:
            key = (why or "理由不明")[:40]
            top[key] = top.get(key, 0) + 1
        lines.append(f"⚠️ **失敗 {len(fails)}件**\n" + "\n".join(f"> {k}：{n}件" for k, n in sorted(top.items(), key=lambda kv: -kv[1])[:5]))
    else:
        lines.append("✅ 失敗 0件")
    if ai_cost.get("n"):
        profit = ai_cost["rev"] - ai_cost["cost"]
        lines.append(f"🤖 **AIチャット** {ai_cost['n']}回：売上 {ai_cost['rev']:,}円・原価 約{ai_cost['cost']:,.0f}円"
                     f"（{'利益' if profit >= 0 else '⚠️ 赤字'} 約{abs(profit):,.0f}円）")
    if kuji:
        dist: dict[int, int] = {}
        for r in kuji:
            rank = int(r["result"].get("rank") or 6)
            dist[rank] = dist.get(rank, 0) + 1
        lines.append(f"🎰 **くじ** {len(kuji)}回（" + "・".join(f"{k}等 {dist[k]}" for k in sorted(dist)) + "）")
    return "\n".join(lines)


def kuji_history_text(rows: list[dict], limit: int = 20) -> str:
    out = []
    for r in sorted(kuji_rows(rows), key=lambda r: -float(r.get("created") or 0))[:limit]:
        res = r["result"]
        when = time.strftime("%m/%d %H:%M", time.localtime(float(r.get("created") or 0)))
        who = f"<@{r['user']}>" if r.get("user") else "（不明）"
        out.append(f"`{when}` **{res.get('rank')}等** {who}　{str(res.get('prize') or '')[:30]}")
    return "\n".join(out) or "まだ誰も引いていません。"


def purchase_history_text(rows: list[dict], ai_left: tuple[dict, int], coupon_state, limit: int = 12) -> str:
    """お客さん本人の購入履歴（新しい順）。coupon_state(code) → 「未使用」「使用済み」など。"""
    out = []
    for r in rows[:limit]:
        when = time.strftime("%m/%d %H:%M", time.localtime(float(r.get("created") or 0)))
        amount = int(r.get("amount") or 0)
        pay = f"{amount:,}円" if amount else "0円"
        line = f"`{when}` {STATE_JA.get(r.get('state'), r.get('state') or '')}・{pay}　{str(r.get('summary') or '').replace(chr(10), ' ')[:40]}"
        res = r.get("result") if isinstance(r.get("result"), dict) else {}
        if res.get("coupon"):
            line += f"\n　🎟 `{res['coupon']}`（{coupon_state(res['coupon'])}）"
        out.append(line)
    turns, files = ai_left
    if turns or files:
        from . import aichat
        out.append("🤖 AIチャットの残り：" + "・".join(f"{aichat.plan_label(k)} {v}回" for k, v in turns.items())
                   + (f"・ファイル {files}個" if files else ""))
    return "\n".join(out) or "まだご購入はありません。"
