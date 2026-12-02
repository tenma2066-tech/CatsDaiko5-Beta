"""VPS の管理画面とのつながり（Mac 側）。計画は docs/PLAN_PANELS_VPS.md の計画2。

通り道は、もとからある1分ごとの「生きています」（maclink.py → VPS の mac_watch.py）。新しい入口は作らない。
- Mac → VPS（heartbeat に "admin" として添える）：
  - sales：売上のまとめ（30日分の日ごと・ゲームごと・支払い方法ごと、最近の注文＝注文番号・送金者・金額・状態・内容）。5分ごと。
  - catalog：VPS の画面を組み立てるための操作の一覧（opsreg.catalog()）。変わったとき・30分ごと。
  - results：VPS から頼まれた操作の結果。VPS が応答の results_ok で受け取ったと言うまで送り直す（通信が切れても結果をなくさない）。
  - ack：受け取った操作の ID（VPS はこれが来るまで操作を送り直す。Mac は同じ ID を2回は実行しない）。
- VPS → Mac（heartbeat の応答の "admin"）：commands＝頼まれた操作。
  1件ずつ MAC_LINK_TOKEN の HMAC で署名を確かめ、10分より古いもの・同じ ID の2回目は捨てる。
  実行は操作の台帳（opsreg.call・via="vps"）だけ。お金・遠隔操作・PayPay のログインは、台帳が毎回 暗証番号＋6桁 を確かめる。
- 設定 `vps_admin`（既定オフ）でまるごと止められる。オフのあいだは何も送らず、来た操作も実行しない。
- 操作が動いているあいだは heartbeat を10秒ごとにする（sleep_seconds）。結果ができたら、すぐ送る（maclink.kick）。
"""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import hmac
import json
import logging
import os
import threading
import time

log = logging.getLogger("discord_free.vpslink")

SALES_EVERY = 300
CATALOG_EVERY = 1800
CMD_MAX_AGE = 600
FAST_FOR = 300          # 操作を受け取ってから、この秒数は heartbeat を速くする
FAST_EVERY = 10
TEXT_MAX = 6000
ORDERS_MAX = 300
JST = datetime.timezone(datetime.timedelta(hours=9))
PAID_STATES = ("paid", "starting", "started", "done")

_lock = threading.Lock()
_st = {"sales_at": 0.0, "catalog_at": 0.0, "catalog_hash": "", "results": [], "acks": [], "seen": [], "active_at": 0.0}


def enabled(settings) -> bool:
    return bool(settings.get("vps_admin", False))


def sign(token: str, cmd: dict) -> str:
    """VPS と同じ決まりで署名する（VPS の admin_link.py と必ずそろえる）。"""
    msg = "\n".join([str(cmd.get("id", "")), str(cmd.get("op", "")),
                     json.dumps(cmd.get("args") or {}, sort_keys=True, ensure_ascii=False),
                     str(cmd.get("ts", "")), str(cmd.get("pin", "")), str(cmd.get("code", ""))])
    return hmac.new(token.encode(), msg.encode(), hashlib.sha256).hexdigest()


def check(token: str, cmd: dict, now: float | None = None) -> str:
    """届いた操作を確かめる。問題があれば理由、なければ ""。"""
    now = time.time() if now is None else now
    if not isinstance(cmd, dict) or not cmd.get("id") or not cmd.get("op"):
        return "形がちがう"
    if len(token) < 32 or not hmac.compare_digest(str(cmd.get("sig", "")), sign(token, cmd)):
        return "署名がちがう"
    try:
        ts = float(cmd.get("ts"))
    except (TypeError, ValueError):
        return "時刻がない"
    if abs(now - ts) > CMD_MAX_AGE:
        return "古すぎる"
    with _lock:
        if cmd["id"] in _st["seen"]:
            return "2回目"
    return ""


# ---------------------------------------------------------------- 売上のまとめ
def _day(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, JST).strftime("%Y-%m-%d")


def _method(amount: int, provider: str, sender: str, pay_state: str) -> str:
    if not amount:
        return "無料"
    if (provider or "").lower() == "kyash":
        return "Kyash"
    if provider or sender or pay_state:
        return "PayPay"
    return "—"


def sales_snapshot(bot, now: float | None = None) -> dict:
    """台帳（history ＋ links）から、30日分の売上と最近の注文を作る。Discord の「💰 売上」と同じ数え方（支払い済み・実行中・完了）。"""
    from discord_free import admin
    now = time.time() if now is None else now
    A = bot.free.A
    G = A.paypay_gateway
    try:
        G.history_upsert(A._history_rows())   # いまの注文を台帳に写してから
    except Exception:  # noqa: BLE001
        log.exception("vpslink: history upsert")
    start = (datetime.datetime.fromtimestamp(now, JST).replace(hour=0, minute=0, second=0, microsecond=0)
             - datetime.timedelta(days=30)).timestamp()
    sql = """SELECT h.order_id, h.created, h.amount, h.state, h.summary, h.shop, l.sender_name, l.provider, l.pay_state
             FROM history h LEFT JOIN (
                 SELECT order_id,
                        COALESCE(MAX(CASE WHEN state = 'paid' THEN sender_name END), MAX(sender_name)) AS sender_name,
                        COALESCE(MAX(CASE WHEN state = 'paid' THEN provider END), MAX(provider)) AS provider,
                        MAX(CASE WHEN state = 'paid' THEN 'paid' END) AS pay_state
                 FROM links GROUP BY order_id) l ON l.order_id = h.order_id
             WHERE h.created >= ? ORDER BY h.created DESC LIMIT 2000"""
    with G._ledger() as db:
        rows = [dict(r) for r in db.execute(sql, (start,)).fetchall()]
    days: dict[str, dict] = {}
    orders = []
    for r in rows:
        amount = int(r.get("amount") or 0)
        method = _method(amount, r.get("provider") or "", r.get("sender_name") or "", r.get("pay_state") or "")
        shop = admin.SHOP_JA.get(r.get("shop") or "", r.get("shop") or "—")
        if len(orders) < ORDERS_MAX:
            orders.append({"order": r["order_id"], "at": float(r["created"] or 0), "amount": amount,
                           "state": r.get("state") or "", "state_ja": admin.ORDER_STATES.get(r.get("state"), r.get("state") or ""),
                           "shop": shop, "method": method, "sender": str(r.get("sender_name") or "")[:40],
                           "summary": str(r.get("summary") or "")[:80]})
        if r.get("state") not in PAID_STATES:
            continue
        d = days.setdefault(_day(float(r["created"] or 0)), {"yen": 0, "paid": 0, "free": 0, "shop": {}, "method": {}})
        if amount:
            d["yen"] += amount
            d["paid"] += 1
            d["shop"][shop] = d["shop"].get(shop, 0) + amount
            d["method"][method] = d["method"].get(method, 0) + amount
        else:
            d["free"] += 1
    return {"at": now, "days": days, "orders": orders, "counted": list(PAID_STATES)}


def _catalog() -> tuple[list, str]:
    from discord_free import opsreg
    cat = opsreg.catalog()
    return cat, hashlib.sha256(json.dumps(cat, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def outgoing(bot, now: float | None = None) -> dict:
    """heartbeat に添える "admin"。オフなら空（何も送らない）。ここで失敗しても heartbeat 自体は必ず送れるよう、例外は出さない。"""
    try:
        return _outgoing(bot, now)
    except Exception:  # noqa: BLE001  見張り・緊急用ボットの見取り図を巻き込まない
        log.exception("vpslink: outgoing")
        return {}


def _outgoing(bot, now: float | None = None) -> dict:
    settings = getattr(bot, "settings", None)
    if settings is None or not enabled(settings):
        return {}
    now = time.time() if now is None else now
    out: dict = {"v": 1, "on": True}
    with _lock:
        out["results"] = list(_st["results"][:20])          # VPS が results_ok と言うまで消さない
        out["ack"], _st["acks"] = _st["acks"][:50], _st["acks"][50:]
        sales_due = now - _st["sales_at"] >= SALES_EVERY
        cat_due = now - _st["catalog_at"] >= CATALOG_EVERY
    if sales_due:
        try:
            out["sales"] = sales_snapshot(bot, now)
            _st["sales_at"] = now
        except Exception:  # noqa: BLE001
            log.exception("vpslink: sales snapshot")
    cat, h = _catalog()
    if cat_due or h != _st["catalog_hash"]:
        out["catalog"], out["catalog_hash"] = cat, h
        _st["catalog_at"], _st["catalog_hash"] = now, h
    return out


def refresh_sales_soon() -> None:
    """操作で売上・注文が変わったかもしれない → 次の heartbeat で売上も送り直す。"""
    with _lock:
        _st["sales_at"] = 0.0


def sleep_seconds(now: float | None = None) -> float:
    from discord_free import maclink
    now = time.time() if now is None else now
    with _lock:
        busy = bool(_st["results"] or _st["acks"]) or now - _st["active_at"] < FAST_FOR
    return FAST_EVERY if busy else maclink.HEARTBEAT_EVERY


# ---------------------------------------------------------------- VPS から来た操作
def _plain(text: str) -> str:
    """Discord の書き方を、ブラウザで読みやすい文に（<@ID>・<#ID> はそのまま意味が分かる形に）。"""
    import re
    t = re.sub(r"<@!?(\d+)>", r"ユーザー\1", str(text or ""))
    t = re.sub(r"<#(\d+)>", r"チャンネル\1", t)
    t = t.replace("**", "").replace("-# ", "")
    return t[:TEXT_MAX]


async def execute(bot, cmd: dict) -> None:
    from discord_free import maclink, opsreg
    r = await opsreg.call(bot, str(cmd["op"]), dict(cmd.get("args") or {}), who="VPSの管理画面", via="vps",
                          pin=str(cmd.get("pin") or ""), code=str(cmd.get("code") or ""))
    res = {"id": cmd["id"], "ok": bool(r["ok"]), "title": r.get("title", ""), "text": _plain(r.get("text", "")), "at": time.time()}
    with _lock:
        _st["results"].append(res)
        _st["active_at"] = time.time()
    if r.get("kind") != "view":
        refresh_sales_soon()
    maclink.kick()


def handle_response(bot, loop, res: dict) -> int:
    """heartbeat の応答から操作を受け取り、ボットのループで実行する。戻り値は受け取った件数。"""
    adm = (res or {}).get("admin") or {}
    done = {str(x) for x in adm.get("results_ok") or []}
    if done:
        with _lock:
            _st["results"] = [r for r in _st["results"] if str(r.get("id")) not in done]
    cmds = adm.get("commands") or []
    if not cmds:
        return 0
    token = os.environ.get("MAC_LINK_TOKEN", "")
    n = 0
    for cmd in cmds[:20]:
        why = check(token, cmd)
        if why == "2回目":
            with _lock:   # 前の ack が届いていない → もう一度 ack だけ返す
                if cmd.get("id") not in _st["acks"]:
                    _st["acks"].append(cmd.get("id"))
            continue
        if why:
            log.warning("vpslink: 操作を捨てました（%s・%s）", why, str(cmd.get("op"))[:40])
            continue
        with _lock:
            _st["seen"] = (_st["seen"] + [cmd["id"]])[-500:]
            _st["acks"].append(cmd["id"])
            _st["active_at"] = time.time()
        if not enabled(bot.settings):
            with _lock:
                _st["results"].append({"id": cmd["id"], "ok": False, "title": str(cmd.get("op")),
                                       "text": "Mac 側で VPS の管理画面がオフになっています（Discord の「🛡 サーバー」でオンにできます）。",
                                       "at": time.time()})
            continue
        asyncio.run_coroutine_threadsafe(execute(bot, cmd), loop)
        n += 1
    from discord_free import maclink
    maclink.kick()
    return n
