"""VPS の管理画面 ↔ 自宅Mac のボット（VPS 側）。Mac 側は discord-free ブランチの discord_free/vpslink.py。

通り道は、Mac から1分ごとに来る「生きています」（/api/mac/heartbeat → mac_watch.heartbeat）。新しい入口は作らない。
- Mac → VPS（heartbeat の "admin"）：sales（売上のまとめ）・catalog（操作の一覧）・results（操作の結果）・ack（受け取った操作の ID）。
- VPS → Mac（応答の "admin"）：commands（頼む操作。署名つき）・results_ok（受け取った結果の ID）。
- 操作は、Mac が ack を返すまで毎回送り直す（Mac は同じ ID を2回は実行しない）。10分たっても ack が無ければ「届かなかった」にする。
- 暗証番号・6桁は、Mac が受け取った（ack）か期限切れになった時点で、ここから消す（持ち続けない）。
- 署名は MAC_LINK_TOKEN の HMAC-SHA256。決まりは Mac 側の vpslink.sign と必ずそろえる。
- 売上のまとめ・操作の一覧は cache.json、操作は cmds.json（どちらも権限600）。gunicorn は1プロセスなので、ロック＋ファイルで足りる。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

CMD_TTL = 600          # これだけ ack が無ければ「届かなかった」（Mac 側も10分より古い操作は捨てる）
KEEP = 100             # 覚えておく操作の数（古いものから消す）
MAC_ALIVE = 180        # これより heartbeat が来なければ「Mac とつながっていない」
TEXT_MAX = 6000
RESULT_TTL = 1800      # 結果の本文を画面に出しておく長さ（30分）。過ぎたら本文を消す（秘密を長く残さない・2026-12-06）
_lock = threading.RLock()


def _dir() -> Path:
    d = Path(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay")) / "admin_link"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(name: str, default):
    try:
        with open(_dir() / name, encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(name: str, value) -> None:
    path = _dir() / name
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(tmp, path)


def token() -> str:
    return os.environ.get("MAC_LINK_TOKEN", "")


def sign(tok: str, cmd: dict) -> str:
    """Mac 側（vpslink.sign）と同じ決まり。"""
    msg = "\n".join([str(cmd.get("id", "")), str(cmd.get("op", "")),
                     json.dumps(cmd.get("args") or {}, sort_keys=True, ensure_ascii=False),
                     str(cmd.get("ts", "")), str(cmd.get("pin", "")), str(cmd.get("code", ""))])
    return hmac.new(tok.encode(), msg.encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- Mac から届いたもの
def cache() -> dict:
    return _read("cache.json", {})


def _clean_text(v, limit=TEXT_MAX) -> str:
    return str(v or "")[:limit]


def receive(payload: dict, now: float | None = None) -> dict:
    """heartbeat の "admin" を受け取り、応答の "admin" を返す。"""
    now = time.time() if now is None else now
    payload = payload if isinstance(payload, dict) else {}
    with _lock:
        c = cache()
        c["seen"] = now
        c["on"] = bool(payload.get("on"))
        if isinstance(payload.get("sales"), dict):
            c["sales"] = payload["sales"]
        if isinstance(payload.get("catalog"), list):
            c["catalog"] = payload["catalog"][:200]
            c["catalog_hash"] = str(payload.get("catalog_hash") or "")[:40]
        _write("cache.json", c)
        cmds = _read("cmds.json", [])
        by_id = {x.get("id"): x for x in cmds}
        for cid in payload.get("ack") or []:
            x = by_id.get(str(cid))
            if x and x.get("status") == "queued":
                x.update(status="running", acked=now, pin="", code="", args={})   # 秘密（暗証番号・6桁・引数）はここで消す
        got = []
        for r in payload.get("results") or []:
            if not isinstance(r, dict):
                continue
            x = by_id.get(str(r.get("id")))
            if x is not None and x.get("status") != "done":
                x.update(status="done", ok=bool(r.get("ok")), result=_clean_text(r.get("text")),
                         title=_clean_text(r.get("title"), 80), done_at=now, pin="", code="")
            got.append(str(r.get("id")))
        _tidy_list(cmds, now)
        out = [{k: x[k] for k in ("id", "op", "args", "ts", "pin", "code", "sig")} for x in cmds if x.get("status") == "queued"]
        _write("cmds.json", cmds[-KEEP:])
    return {"commands": out[:20], "results_ok": got}


def _tidy_list(cmds: list, now: float) -> None:
    """10分届かない操作は取り消して秘密を消す・届けたあとの引数を消す・30分過ぎた結果の本文を消す。"""
    for x in cmds:
        if x.get("status") == "queued" and now - float(x.get("ts") or 0) > CMD_TTL:
            x.update(status="lost", pin="", code="", args={},
                     result="Mac に届きませんでした（10分たっても受け取りがありません）。")
    _expire_results(cmds, now)


def _tidy(now: float | None = None) -> list:
    """Mac がつながっていなくても期限を効かせる（画面を開いた・操作を頼んだときにも掃除する。2026-12-06 レビュー）。"""
    now = time.time() if now is None else now
    with _lock:
        cmds = _read("cmds.json", [])
        before = json.dumps(cmds, sort_keys=True, ensure_ascii=False)
        _tidy_list(cmds, now)
        if json.dumps(cmds, sort_keys=True, ensure_ascii=False) != before:
            _write("cmds.json", cmds[-KEEP:])
        return cmds


def _expire_results(cmds: list, now: float) -> None:
    """届けたあとの操作は引数（秘密を含みうる）を必ず消す。終わってから RESULT_TTL を過ぎたら結果の本文も消す（題名・成否は残す）。
    以前の版で残っていた古い記録も、次の heartbeat でここを通って消える。"""
    for x in cmds:
        if x.get("status") != "queued" and (x.get("args") or x.get("pin") or x.get("code")):
            x.update(args={}, pin="", code="")
        if x.get("status") in ("done", "lost") and now - float(x.get("done_at") or x.get("ts") or 0) > RESULT_TTL \
                and x.get("result") not in ("", None, "（表示期限切れ）"):
            x["result"] = "（表示期限切れ）"


# ---------------------------------------------------------------- 画面から
def mac_state(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    c = cache()
    seen = float(c.get("seen") or 0)
    return {"alive": bool(seen) and now - seen < MAC_ALIVE, "on": bool(c.get("on")), "seen": seen,
            "sales_at": float((c.get("sales") or {}).get("at") or 0)}


def catalog() -> list:
    return list(cache().get("catalog") or [])


def find_op(name: str) -> dict | None:
    return next((o for o in catalog() if o.get("name") == name), None)


def enqueue(op: str, args: dict, pin: str = "", code: str = "", now: float | None = None) -> tuple[str, str]:
    """操作を頼む。戻り値は (ID, まちがいの文)。中身の確かめ（引数・二段構え）は Mac の台帳がする。ここでは形と大きさだけ。"""
    now = time.time() if now is None else now
    tok = token()
    if len(tok) < 32:
        return "", "Mac とつなぐ合言葉（MAC_LINK_TOKEN）が設定されていません。"
    o = find_op(op)
    if o is None:
        return "", "その操作はありません（Mac から操作の一覧がまだ届いていないかもしれません）。"
    clean = {}
    for a in o.get("args") or []:
        name = str(a.get("name"))
        v = args.get(name)
        if v is None or str(v).strip() == "":
            continue
        clean[name] = str(v).strip()[:1000]
    cmd = {"id": secrets.token_hex(8), "op": op, "args": clean, "ts": now,
           "pin": str(pin or "")[:64] if o.get("auth") else "", "code": str(code or "")[:8] if o.get("auth") else ""}
    cmd["sig"] = sign(tok, cmd)
    with _lock:
        cmds = _read("cmds.json", [])
        _tidy_list(cmds, now)
        cmds.append({**cmd, "label": str(o.get("label") or op)[:80], "status": "queued", "shown": _shown(o, clean)})
        _write("cmds.json", cmds[-KEEP:])
    return cmd["id"], ""


SECRET_ARGS = {"password", "trans_cd", "passcode", "phone", "link",
               "request_token", "email", "url", "code", "otp", "token", "api_key"}   # 画面の履歴で伏せる（2026-12-06 追加）


def _shown(o: dict, args: dict) -> str:
    """画面の履歴に出す引数（秘密は伏せる）。"""
    labels = {a.get("name"): a.get("label") for a in o.get("args") or []}
    return "・".join(f"{labels.get(k, k)}：{'＊＊＊' if k in SECRET_ARGS else v[:60]}" for k, v in args.items())


def command(cid: str) -> dict | None:
    x = next((c for c in _tidy() if c.get("id") == cid), None)
    return _public(x) if x else None


def recent(limit: int = 30) -> list:
    return [_public(x) for x in reversed(_tidy()[-limit:])]


def _public(x: dict) -> dict:
    """画面に出してよい形（暗証番号・6桁・署名は出さない）。"""
    return {k: x.get(k) for k in ("id", "op", "label", "shown", "status", "ok", "title", "result", "ts", "done_at")}


# ---------------------------------------------------------------- 売上表
def sales_view(now: float | None = None) -> dict:
    """画面用：今日・7日・30日の合計と、日ごとの表（新しい順）。"""
    import datetime
    now = time.time() if now is None else now
    s = cache().get("sales") or {}
    days = s.get("days") or {}
    jst = datetime.timezone(datetime.timedelta(hours=9))
    today = datetime.datetime.fromtimestamp(now, jst).date()

    def total(n):
        keys = {(today - datetime.timedelta(days=i)).isoformat() for i in range(n)}
        rows = [v for k, v in days.items() if k in keys]
        return {"yen": sum(int(r.get("yen") or 0) for r in rows), "paid": sum(int(r.get("paid") or 0) for r in rows),
                "free": sum(int(r.get("free") or 0) for r in rows)}
    table = []
    for i in range(31):
        d = (today - datetime.timedelta(days=i)).isoformat()
        r = days.get(d) or {}
        table.append({"day": d, "yen": int(r.get("yen") or 0), "paid": int(r.get("paid") or 0), "free": int(r.get("free") or 0),
                      "shop": r.get("shop") or {}, "method": r.get("method") or {}})
    return {"at": float(s.get("at") or 0), "today": total(1), "week": total(7), "month": total(30),
            "days": table, "orders": list(s.get("orders") or [])}
