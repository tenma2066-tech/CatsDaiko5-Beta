"""🤝 取引（直接のやり取り用）。相手がコードと価格を専用リンクで入れ、自分が相手の PayPay に払ったら、コードが自分に出る。

- 入金先は**相手の PayPay に直接**（お店は受け取らない）。お店からは自動照合できないので、支払いの確認は**手動**（自分が「払った」を押す）。
- 相手の入れ方は**取引ごとの専用リンク**（推測できない鍵つき・不特定多数には開かない）。
- 流れ：① 自分が取引を作る → 相手に渡すリンク（鍵つき）が出る
        ② 相手がそのリンクで「価格・受け取り先 PayPay・納品コード」を入れる（1回だけ）
        ③ 自分が相手の PayPay に払う → 「払った」を押すと、コードが自分に出る
- 守り：納品コードは暗号化して保存（Fernet）。相手のリンクは鍵つき。自分の操作（作成・コード表示）は管理者ログインが要る（呼ぶ側で確認）。
- お金は**動かさない**（相手の PayPay への支払いは自分が PayPay アプリ等で行う。ここは入れ物と手順だけ）。
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time

import paypay_gateway as G

_FILE = os.path.join(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay"), "deals.json")
_LOCK = threading.Lock()
KEEP = 60 * 86400          # 取引を覚えておく長さ（60日）
PRICE_MAX = 2_000_000
CODE_MAX = 4000
STATE_JA = {"open": "⏳ 相手の入力待ち", "ready": "💴 支払い待ち", "done": "✅ 受け取り済み", "void": "🚫 取り消し"}


def _load() -> dict:
    try:
        with open(_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    os.makedirs(os.path.dirname(_FILE) or ".", exist_ok=True)
    tmp = _FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, _FILE)


def _gc(d: dict, now: float) -> None:
    for k in [k for k, v in d.items() if now - float(v.get("created") or 0) > KEEP]:
        del d[k]


def _enc(text: str) -> str:
    return G._cipher().encrypt(text.encode()).decode()


def _dec(blob: str) -> str:
    try:
        return G._cipher().decrypt(blob.encode()).decode()
    except Exception:  # noqa: BLE001
        return ""


def _public(did: str, v: dict, *, code: bool = False) -> dict:
    out = {"id": did, "state": v.get("state"), "state_ja": STATE_JA.get(v.get("state"), v.get("state") or ""),
           "price": int(v.get("price") or 0), "pay_to": v.get("pay_to") or "", "note": v.get("note") or "",
           "created": float(v.get("created") or 0), "updated": float(v.get("updated") or 0),
           "has_code": bool(v.get("code"))}
    if code and v.get("code"):
        out["code"] = _dec(v["code"])
    return out


def create(note: str = "", now: float | None = None) -> dict:
    """取引を作る（自分＝管理者）。戻り値 {id, key}。key は相手に渡すリンクの鍵。"""
    now = time.time() if now is None else now
    did = secrets.token_urlsafe(8)
    key = secrets.token_urlsafe(16)
    with _LOCK:
        d = _load()
        _gc(d, now)
        d[did] = {"state": "open", "key": key, "price": 0, "pay_to": "", "code": "",
                  "note": str(note or "")[:200], "created": now, "updated": now}
        _save(d)
    return {"id": did, "key": key}


def seller_ok(did: str, key: str) -> bool:
    """相手のリンクの鍵が合っているか（入力ページを出してよいか）。"""
    with _LOCK:
        v = _load().get(did)
    return bool(v and key and secrets.compare_digest(str(v.get("key") or ""), str(key)))


def seller_view(did: str, key: str) -> dict | None:
    with _LOCK:
        v = _load().get(did)
    if not v or not key or not secrets.compare_digest(str(v.get("key") or ""), str(key)):
        return None
    return _public(did, v)


def seller_submit(did: str, key: str, price: int, pay_to: str, code: str, now: float | None = None) -> dict:
    """相手が、価格・受け取り先 PayPay・納品コードを入れる。open のときだけ（1回）。"""
    now = time.time() if now is None else now
    price = int(price or 0)
    code = str(code or "").strip()
    if not (1 <= price <= PRICE_MAX):
        raise ValueError(f"価格は 1〜{PRICE_MAX:,} 円で入れてください。")
    if not code:
        raise ValueError("納品するコード（渡すもの）を入れてください。")
    if len(code) > CODE_MAX:
        raise ValueError(f"コードが長すぎます（{CODE_MAX:,}文字まで）。")
    with _LOCK:
        d = _load()
        v = d.get(did)
        if not v or not secrets.compare_digest(str(v.get("key") or ""), str(key)):
            raise ValueError("この取引リンクは使えません（取り消されたか、期限切れの可能性）。")
        if v.get("state") != "open":
            raise ValueError("この取引は、もう入力が済んでいます。")
        v.update(state="ready", price=price, pay_to=str(pay_to or "").strip()[:300],
                 code=_enc(code), updated=now)
        _save(d)
        return _public(did, v)


def owner_view(did: str) -> dict | None:
    """自分（管理者）の確認用。コードはまだ出さない。"""
    with _LOCK:
        v = _load().get(did)
    return _public(did, v) if v else None


def mark_paid(did: str, now: float | None = None) -> dict:
    """自分が「相手に払った」を押したとき。ready → done にして、コードを返す（自分に出す）。"""
    now = time.time() if now is None else now
    with _LOCK:
        d = _load()
        v = d.get(did)
        if not v:
            raise ValueError("取引が見つかりません。")
        if v.get("state") == "open":
            raise ValueError("まだ相手がコードを入れていません。")
        if v.get("state") == "void":
            raise ValueError("この取引は取り消されています。")
        if v.get("state") == "ready":
            v.update(state="done", updated=now)
            _save(d)
        return _public(did, v, code=True)


def key_of(did: str) -> str:
    """相手のリンクの鍵（管理者の画面でリンクを作り直すため）。無ければ ""。"""
    with _LOCK:
        v = _load().get(did)
    return str(v.get("key") or "") if v and v.get("state") in ("open", "ready") else ""


def revealed(did: str) -> dict | None:
    """受け取り済み（done）の取引のコード。それ以外は None（払った扱いにしていないものは出さない）。"""
    with _LOCK:
        v = _load().get(did)
    if not v or v.get("state") != "done":
        return None
    return _public(did, v, code=True)


def void(did: str, now: float | None = None) -> bool:
    with _LOCK:
        d = _load()
        v = d.get(did)
        if not v or v.get("state") == "done":
            return False
        v.update(state="void", code="", updated=time.time() if now is None else now)
        _save(d)
        return True


def listing(limit: int = 30) -> list[dict]:
    with _LOCK:
        d = _load()
    rows = sorted(d.items(), key=lambda kv: -float(kv[1].get("created") or 0))
    return [_public(k, v) for k, v in rows[:limit]]
