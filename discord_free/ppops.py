"""PayPay の操作（Mac から）：iPhone で PayPay にログインするとセッションが競合して Mac 側が切れるため、ふだんの操作を Mac でできるようにする。

- 送金リンクを作る（返金など。相手が受け取るまでお金は保留・取り消せる）・取り消す
- 直接送金（PayPay ID で相手を探す → 表示名を確かめる → 送る）
- 出金（PayPay銀行だけ。PayPaython-mobile と同じ形。ほかの銀行は未対応）
- もらった送金リンクの受け取り（中身を確かめてから受け取る）
- 明細（取引の一覧・詳しい中身・CSV）

お金が出ていく操作（送金リンク・送金・出金）の守り：
- 遠隔操作と同じ二段構え（暗証番号＋iPhone の6桁）。管理者だけ。毎回「本当に？」の確認。
- 上限：1回 LIMIT_ONCE 円・1日 LIMIT_DAY 円（3つの合計）。設定 `pp_limits` で変えられる（変えるのにも二段構え）。
- やったことは全部、監査ログ・通知チャンネル・管理者の DM に残す。秘密（トークン）は出さない。
- PayPay が「詐欺の疑い（S4002）」などで止めたときは、自動で押し切らない（そのまま知らせる）。
"""
from __future__ import annotations

import csv
import io
import json
import re
import time
import uuid

import paypay_gateway as G

BASE = G.MOBILE_BASE
P = {"payPayLang": "ja"}
LINK_CREATE = BASE + "/bff/v2/executeP2PSendMoneyLink"
LINK_CANCEL = BASE + "/p2p/v1/cancelP2PSendMoneyLink"
SEND = BASE + "/p2p/v3/executeP2PSendMoney"
SEARCH = BASE + "/p2p/v3/searchP2PUser"
PAYOUT_INFO = BASE + "/bff/v2/getPayoutDisplayInfo"
PAYOUT = BASE + "/bff/v2/executePayout"
LIMIT_ONCE, LIMIT_DAY = 5000, 10000


class OpError(Exception):
    """unsure＝お金を動かす通信が途中で切れた（PayPay 側では通っているかもしれない）。もう一度やる前に明細を確かめてもらう。"""

    def __init__(self, message: str, unsure: bool = False):
        super().__init__(message)
        self.message = message
        self.unsure = unsure


async def _post(path, params, body, money: bool = False):
    """PayPay への POST。通信の失敗・接続切れ（PayPayError）も OpError にそろえる（呼ぶ側は OpError だけ見ればよい）。"""
    try:
        return await G._mobile_post(path, params, body)
    except G.PayPayError as exc:
        unsure = money and exc.code == "mobile_network"
        raise OpError(exc.message + ("\n⚠️ **結果が分かりません（通っているかもしれません）。「🧾 明細」で確かめてから、やり直してください。**"
                                     if unsure else ""), unsure=unsure) from None


async def _get(path, params):
    try:
        return await G._mobile_get(path, params)
    except G.PayPayError as exc:
        raise OpError(exc.message) from None


def _rc(body) -> str:
    h = body.get("header") if isinstance(body, dict) else None
    return h.get("resultCode", "") if isinstance(h, dict) else ""


def _msg(body) -> str:
    h = body.get("header") if isinstance(body, dict) else None
    m = h.get("resultMessage", "") if isinstance(h, dict) else ""
    return re.sub(r"\s+", " ", str(m or ""))[:200]


def _check(status: int, body, what: str) -> dict:
    rc = _rc(body)
    if status in (401, 403) or rc in ("S0001", "S0002"):
        raise OpError("PayPay の接続が切れています。管理パネル「🟥 PayPay」→「🔑 PayPayに接続」でつなぎ直してください。")
    if rc == "S4002":
        raise OpError(f"PayPay が安全のため止めました（{_msg(body) or '詐欺の疑いの確認'}）。相手と金額を確かめて、必要なら PayPay アプリで行ってください。")
    if rc != "S0000":
        raise OpError(f"{what}に失敗しました（{rc or status}：{_msg(body) or '理由不明'}）。")
    payload = body.get("payload") if isinstance(body, dict) else None
    return payload if isinstance(payload, dict) else {}


# ---------------------------------------------------------------- 上限
def limits(settings) -> dict:
    d = settings.get("pp_limits") or {}
    return {"once": int(d.get("once", LIMIT_ONCE)), "day": int(d.get("day", LIMIT_DAY))}


def spent_today(settings, now: float | None = None) -> int:
    now = time.time() if now is None else now
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    return sum(int(x.get("yen", 0)) for x in settings.get("pp_spent") or [] if x.get("day") == day)


def check_limit(settings, yen: int, now: float | None = None) -> str:
    """上限を超えるなら、その理由の文。超えなければ空。"""
    lim = limits(settings)
    if yen <= 0:
        return "金額は1円以上にしてください。"
    if yen > lim["once"]:
        return f"1回の上限（{lim['once']:,}円）を超えています。"
    used = spent_today(settings, now)
    if used + yen > lim["day"]:
        return f"今日の上限（{lim['day']:,}円）を超えます（今日すでに {used:,}円）。"
    return ""


def record_spend(settings, kind: str, yen: int, now: float | None = None, order_id: str = "") -> None:
    now = time.time() if now is None else now
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    rows = [x for x in settings.get("pp_spent") or [] if x.get("day", "") >= time.strftime("%Y-%m-%d", time.localtime(now - 7 * 86400))]
    settings.set("pp_spent", rows + [{"day": day, "kind": kind, "yen": int(yen), "at": now, "order": str(order_id or "")}])


def undo_spend(settings, kind: str, yen: int, order_id: str = "", now: float | None = None) -> bool:
    """取り消した送金リンクの分を、今日の合計から戻す。戻すのは「今日ここで作った、そのリンク」だけ
    （きのうのリンク・iPhone で作ったリンクを取り消しても、今日の上限は増やさない）。戻したら True。"""
    now = time.time() if now is None else now
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    rows = list(settings.get("pp_spent") or [])
    for i in range(len(rows) - 1, -1, -1):
        r = rows[i]
        if r.get("kind") != kind or r.get("day") != day or int(r.get("yen", 0)) != int(yen):
            continue
        if order_id and r.get("order") and r["order"] != order_id:
            continue
        if order_id and not r.get("order"):   # どのリンクの記録か分からない → 戻さない（安全側）
            continue
        rows.pop(i)
        settings.set("pp_spent", rows)
        return True
    return False


# ---------------------------------------------------------------- 送金リンク
def link_code(url: str) -> str:
    t = str(url or "").strip()
    m = re.search(r"pay\.paypay\.ne\.jp/([A-Za-z0-9]{6,64})", t)
    return m.group(1) if m else (t if re.fullmatch(r"[A-Za-z0-9]{6,64}", t) else "")


async def link_create(yen: int, passcode: str = "") -> dict:
    body = {"requestId": str(uuid.uuid4()), "amount": int(yen), "socketConnection": "P2P", "theme": "default-sendmoney",
            "source": "sendmoney_home_sns", "ackPhoneCallDetected": False}
    if passcode:
        body["passcode"] = str(passcode)
    status, res = await _post(LINK_CREATE, P, body, money=True)
    p = _check(status, res, "送金リンクの作成")
    link = p.get("link")
    if not isinstance(link, str) or "paypay" not in link:
        raise OpError("送金リンクを作ったはずですが、リンクが返ってきませんでした。PayPay の取引一覧を確かめてください。")
    return {"link": link, "order_id": str(p.get("orderId") or "")}


async def link_info(url: str) -> dict:
    code = link_code(url)
    if not code:
        raise OpError("PayPay の送金リンク（https://pay.paypay.ne.jp/…）を貼ってください。")
    status, res = await _get(G.MOBILE_LINK_INFO, {**P, "verificationCode": code})
    p = _check(status, res, "リンクの確認")
    info = p.get("pendingP2PInfo") or {}
    msg = p.get("message") or {}
    data = msg.get("data") if isinstance(msg, dict) else {}
    sender = p.get("sender") or {}
    return {"code": code, "order_id": str(info.get("orderId") or ""), "amount": info.get("amount"),
            "status": str((data or {}).get("status") or p.get("orderStatus") or ""),
            "sender": str(sender.get("displayName") or "")[:40], "passcode": info.get("isSetPasscode") is True, "raw": res}


async def link_cancel(url: str) -> dict:
    info = await link_info(url)
    if info["status"] not in ("PENDING", ""):
        raise OpError(f"このリンクは取り消せる状態ではありません（{info['status']}）。")
    if not info["order_id"]:
        raise OpError("リンクの注文番号を確認できませんでした。")
    status, res = await _post(LINK_CANCEL, P, {"orderId": info["order_id"], "requestId": str(uuid.uuid4()),
                                                       "verificationCode": info["code"]})
    _check(status, res, "送金リンクの取り消し")
    return info


async def link_accept(url: str, passcode: str = "") -> dict:
    """もらった送金リンクを受け取る。お店の受け取りと同じ確かめ方（_verify_link）を通す（自分宛て・期限切れ・形の違いは止める）。"""
    info = await link_info(url)
    amount = info["amount"]
    if not isinstance(amount, int) or amount <= 0:
        raise OpError("リンクの金額を確認できませんでした。")
    if info["passcode"] and not passcode:
        raise OpError("このリンクにはパスコードが付いています。パスコードも入れてください。")
    try:
        if info["passcode"]:   # お店の受け取りはパスコード付きを断るので、ここは確かめの前に印を外して通す
            raw = json.loads(json.dumps(info["raw"]))
            raw["payload"]["pendingP2PInfo"]["isSetPasscode"] = False
        else:
            raw = info["raw"]
        v = G._verify_link(raw, amount)
    except G.PayPayError as exc:
        raise OpError(exc.message) from None
    body = {"requestId": v["request_id"], "orderId": v["order_id"], "verificationCode": info["code"],
            "senderMessageId": v["message_id"], "senderChannelUrl": v["chat_id"]}
    if passcode:
        body["passcode"] = str(passcode)
    status, res = await _post(G.MOBILE_LINK_ACCEPT, {**P, "appContext": "P2PMoneyTransferDetailScreen_linkReceiver"}, body)
    p = _check(status, res, "受け取り")
    return {"amount": amount, "sender": v.get("sender_name", ""), "status": str(p.get("orderStatus") or "")}


# ---------------------------------------------------------------- 直接送金
async def search_user(term: str) -> dict:
    term = str(term or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,40}", term):
        raise OpError("相手の PayPay ID（英数字）を入れてください。")
    status, res = await _post(SEARCH, P, {"searchTerm": term, "pageToken": "", "pageSize": 10,
                                                    "isIngressSendMoney": False, "searchTypes": "GLOBAL_SEARCH"})
    if _rc(res) == "S0000" and (res.get("payload") or {}).get("searchResultEnum") == "NO_USERS_FOUND":
        raise OpError("その PayPay ID の人は見つかりませんでした。")
    p = _check(status, res, "相手の検索")
    g = p.get("globalSearchResult") or {}
    ext = g.get("externalId") or g.get("externalUserId")
    if not ext:
        raise OpError("相手を特定できませんでした（検索結果に ID がありません）。")
    return {"external_id": str(ext), "name": str(g.get("displayName") or "")[:40], "term": term}


async def send_money(external_id: str, yen: int) -> dict:
    body = {"amount": int(yen), "theme": "default-sendmoney", "requestId": str(uuid.uuid4()), "externalReceiverId": external_id,
            "ackRiskError": False, "ackPhoneCallDetected": False, "source": "sendmoney_history_chat", "qrCodeId": "",
            "metricMetadata": {"timestamp": time.time()}}
    status, res = await _post(SEND, P, body, money=True)
    p = _check(status, res, "送金")
    return {"order_id": str(p.get("orderId") or "")}


# ---------------------------------------------------------------- 出金（PayPay銀行だけ）
async def payout_targets() -> list[dict]:
    """登録済みの出金先。本物の形（2026-12-01 に確認）：payload.selfPayoutMethodInfoList[]{id, type, payoutBankInfo{bankName,
    bankAccountNumber, bankAccountLastName, bankAccountFirstName, payoutCommissionFee{amount}}}。"""
    status, res = await _get(PAYOUT_INFO, P)
    p = _check(status, res, "出金先の確認")
    out = []
    for m in (p.get("selfPayoutMethodInfoList") or []) + (p.get("otherPayoutMethodInfoList") or []):
        if not isinstance(m, dict):
            continue
        bi = m.get("payoutBankInfo") or {}
        fee = (bi.get("payoutCommissionFee") or {}).get("amount")
        out.append({"id": str(m.get("id") or ""), "bank": str(bi.get("bankName") or "")[:40],
                    "tail": str(bi.get("bankAccountNumber") or "")[-3:],
                    "name": (str(bi.get("bankAccountLastName") or "") + " " + str(bi.get("bankAccountFirstName") or "")).strip()[:40],
                    "fee": fee if isinstance(fee, int) else None})
    return [m for m in out if m["id"]]


async def payout(method_id: str, yen: int, sender_name: str = "") -> dict:
    body = {"amount": int(yen), "payoutMethodId": method_id, "requestId": str(uuid.uuid4()),
            "agreeSimilarTransactionFlag": False, "senderName": sender_name}
    status, res = await _post(PAYOUT, P, body, money=True)
    _check(status, res, "出金")
    return {"ok": True}


# ---------------------------------------------------------------- 明細
async def history(pages: int = 3) -> list[dict]:
    """新しい順の取引（最大 pages×20件）。相手の表示名・題名も含める（管理者にだけ見せる）。"""
    rows, nxt = [], None
    for _ in range(max(1, pages)):
        status, res = await G._history_page(20, nxt)
        p = _check(status, res, "取引履歴の確認")
        for raw in G._history_items(p):
            item = G._history_norm(raw)
            if not item:
                continue
            p2p = ((raw.get("orderTypeSpecificInfo") or {}).get("p2pInfo") or {}) if isinstance(raw, dict) else {}
            title = ((raw.get("participantDetails") or {}).get("title") or "") if isinstance(raw, dict) else ""
            rows.append({**{k: item[k] for k in ("id", "amount", "status", "kind", "when")},
                         "who": str(p2p.get("displayName") or "")[:40], "title": str(title)[:60]})
        nxt = p.get("nextPageKey") if p.get("hasNextPage") else None
        if not nxt:
            break
    return rows


KIND_JA = {"P2PRECEIVE": "受け取り", "P2PSEND": "送金", "PAYMENT": "支払い", "TOPUP": "チャージ", "CASHBACK": "ポイント", "PAYOUT": "出金"}


def history_text(rows: list[dict], limit: int = 15) -> str:
    out = []
    for r in rows[:limit]:
        sign = "＋" if r["kind"] == "P2PRECEIVE" else "－"
        amt = f"{sign}{abs(r['amount']):,}円" if isinstance(r.get("amount"), int) else "金額不明"
        out.append(f"`{r['when'] or '—':>11}` {amt}　{KIND_JA.get(r['kind'], r['kind'] or '')}　{r['who'] or ''}\n　取引番号 `{r['id']}`")
    return "\n".join(out) or "取引はありません。"


def history_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["日時", "種類", "金額", "相手", "題名", "状態", "取引番号"])
    for r in rows:
        w.writerow([r["when"], KIND_JA.get(r["kind"], r["kind"]), r["amount"], r["who"], r["title"], r["status"], r["id"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")   # Excel・Numbers で文字化けしないように BOM を付ける


def detail_text(rows: list[dict], txn: str) -> str:
    for r in rows:
        if r["id"] == txn.strip():
            amt = f"{abs(r['amount']):,}円" if isinstance(r.get("amount"), int) else "不明"
            return (f"🧾 **取引の詳細**\n日時：{r['when']}\n種類：{KIND_JA.get(r['kind'], r['kind'])}\n金額：{amt}\n"
                    f"相手：{r['who'] or '—'}\n題名：{r['title'] or '—'}\n状態：{r['status'] or '—'}\n取引番号：`{r['id']}`")
    return "最近の取引（約60件）の中に、その取引番号はありませんでした。"
