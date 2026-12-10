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
- 2回実行しない（2026-12-03 セキュリティ修正4）：受け取った操作の ID は、実行を始める前に記録ファイル（vpslink_ops.json・権限600）へ書く。
  重複の判定と記録は同じロックの中で一度に行う。終わった操作がまた届いたら、保存した結果を返す。
  記録が「実行中」のまま Mac が止まった操作は「結果不明」として返し、自動ではやり直さない。
  記録に残すのは ID・操作の名前・状態・成否・短い要約（URL・コマンドの出力は残さない）だけ。暗証番号・6桁・引数は残さない。
"""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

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
    sig = str(cmd.get("sig", ""))
    if len(token) < 32 or not sig.isascii() or not hmac.compare_digest(sig, sign(token, cmd)):
        return "署名がちがう"
    try:
        ts = float(cmd.get("ts"))
    except (TypeError, ValueError):
        return "時刻がない"
    if abs(now - ts) > CMD_MAX_AGE:
        return "古すぎる"
    return ""   # 2回目かどうかは claim()（記録ファイル）で見る


# ---------------------------------------------------------------- 受け取った操作の記録（再起動しても2回実行しない）
JOURNAL_KEEP = 2 * 86400
JOURNAL_MAX = 1000
_running: set = set()   # このプロセスで、いま実行している操作の ID


def _journal_path() -> Path:
    return Path(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay")) / "vpslink_ops.json"


def _jload() -> dict:
    try:
        d = json.loads(_journal_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _jsave(d: dict, now: float) -> None:
    keep = sorted(((k, v) for k, v in d.items() if now - float(v.get("at") or 0) < JOURNAL_KEEP),
                  key=lambda kv: float(kv[1].get("at") or 0))[-JOURNAL_MAX:]
    path = _journal_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dict(keep), f, ensure_ascii=False)
    os.replace(tmp, path)


def claim(cid: str, op: str, now: float | None = None) -> tuple[str, dict]:
    """受け取った操作を記録する。重複の判定と記録を、同じロックの中で一度に行う。
    戻り値：("new", …)＝初めて（「実行中」と書いた）／("running"|"done"|"unsure", 記録)＝前に受け取っている。"""
    now = time.time() if now is None else now
    with _lock:
        d = _jload()
        rec = d.get(cid)
        if rec:
            return str(rec.get("status") or "unsure"), rec
        d[cid] = {"op": str(op)[:60], "status": "running", "at": now}
        _jsave(d, now)
        return "new", d[cid]


def _summary(op: str, text: str) -> str:
    """記録に残す短い要約。URL と、コマンドの出力（遠隔操作）は残さない（セキュリティ修正3の方針）。"""
    if str(op).startswith("con_"):
        return "（遠隔操作の出力は保存していません）"
    t = re.sub(r"https?://\S+", "（URL は保存していません）", str(text or ""))
    t = re.sub(r"```.*?```", "（出力は保存していません）", t, flags=re.S)
    return t.strip().split("\n")[0][:200]


def _finish(cid: str, status: str, ok: bool, title: str, text: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with _lock:
        d = _jload()
        rec = {**(d.get(cid) or {}), "status": status, "ok": bool(ok), "title": str(title)[:80],
               "text": _summary((d.get(cid) or {}).get("op", ""), text), "at": now}
        d[cid] = rec
        _jsave(d, now)
        return rec


def _queue_result(cid: str, ok: bool, title: str, text: str) -> None:
    with _lock:
        if not any(str(r.get("id")) == str(cid) for r in _st["results"]):
            _st["results"].append({"id": cid, "ok": bool(ok), "title": title, "text": text, "at": time.time()})


UNSURE_TEXT = ("結果不明：Mac がこの操作の途中で止まったため、実行されたか分かりません。自動ではやり直しません。"
               "お金の操作なら「🧾 明細」で確かめてから、必要なら新しくやり直してください。")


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
             WHERE h.created >= ? AND COALESCE(h.direct, 0) = 0 ORDER BY h.created DESC LIMIT 2000"""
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
    """claim() で「実行中」と書いてから呼ぶ。終わったら記録を「済み」にして、結果を VPS に返す。"""
    from discord_free import maclink, opsreg
    cid = cmd["id"]
    with _lock:
        _running.add(cid)
    try:
        r = await opsreg.call(bot, str(cmd["op"]), dict(cmd.get("args") or {}), who="VPSの管理画面", via="vps",
                              pin=str(cmd.get("pin") or ""), code=str(cmd.get("code") or ""))
    except BaseException:
        _finish(cid, "unsure", False, str(cmd.get("op")), UNSURE_TEXT)
        _queue_result(cid, False, str(cmd.get("op")), UNSURE_TEXT)
        raise
    finally:
        with _lock:
            _running.discard(cid)
    text = _plain(r.get("text", ""))
    _finish(cid, "done", bool(r["ok"]), r.get("title", ""), text)
    _queue_result(cid, bool(r["ok"]), r.get("title", ""), text)   # 画面に出す全文は VPS に返すだけ（記録には要約だけ）
    with _lock:
        _st["active_at"] = time.time()
    if r.get("kind") != "view":
        refresh_sales_soon()
    maclink.kick()


def handle_response(bot, loop, res: dict) -> int:
    """heartbeat の応答から操作を受け取り、ボットのループで実行する。戻り値は受け取った件数。"""
    adm = (res if isinstance(res, dict) else {}).get("admin")
    adm = adm if isinstance(adm, dict) else {}
    done = {str(x) for x in adm.get("results_ok") or []}
    if done:
        with _lock:
            _st["results"] = [r for r in _st["results"] if str(r.get("id")) not in done]
    cmds = adm.get("commands")
    if not isinstance(cmds, list) or not cmds:
        return 0
    token = os.environ.get("MAC_LINK_TOKEN", "")
    n = 0
    for cmd in cmds[:20]:
        try:   # 1件の形が悪くても（dict でない・署名に非ASCII など）、残りの操作を止めない
            why = check(token, cmd)
        except Exception as exc:  # noqa: BLE001
            log.warning("vpslink: 操作の確認でエラー（%s）", type(exc).__name__)
            continue
        if why:
            log.warning("vpslink: 操作を捨てました（%s・%s）", why, str(cmd.get("op") if isinstance(cmd, dict) else cmd)[:40])
            continue
        cid = str(cmd["id"])
        state, rec = claim(cid, str(cmd.get("op")))
        with _lock:
            if cid not in _st["acks"]:
                _st["acks"].append(cid)   # 受け取った（2回目でも ack は返す。前の ack が届いていないかもしれない）
            _st["active_at"] = time.time()
        if state in ("done", "unsure"):   # もう終わっている → 保存した結果を返す（やり直さない）
            _queue_result(cid, bool(rec.get("ok")), str(rec.get("title") or rec.get("op") or ""), str(rec.get("text") or UNSURE_TEXT))
            continue
        if state == "running":
            with _lock:
                still = cid in _running
            if not still:   # 記録は「実行中」なのに、このプロセスでは動いていない → 途中で止まった。自動ではやり直さない
                _finish(cid, "unsure", False, str(rec.get("op") or ""), UNSURE_TEXT)
                _queue_result(cid, False, str(rec.get("op") or ""), UNSURE_TEXT)
            continue
        if not enabled(bot.settings):
            off = "Mac 側で VPS の管理画面がオフになっています（Discord の「🛡 サーバー」でオンにできます）。"
            _finish(cid, "done", False, str(cmd.get("op")), off)
            _queue_result(cid, False, str(cmd.get("op")), off)
            continue
        with _lock:
            _running.add(cid)   # ループで始まる前に、同じ ID がまた届いても「途中で止まった」と取り違えないように
        try:
            asyncio.run_coroutine_threadsafe(execute(bot, cmd), loop)
        except BaseException:
            with _lock:
                _running.discard(cid)
            _finish(cid, "unsure", False, str(cmd.get("op")), UNSURE_TEXT)
            _queue_result(cid, False, str(cmd.get("op")), UNSURE_TEXT)
            raise
        n += 1
    from discord_free import maclink
    maclink.kick()
    return n
