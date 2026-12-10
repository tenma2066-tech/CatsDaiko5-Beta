"""PayPay の操作（Mac から）：iPhone で PayPay にログインするとセッションが競合して Mac 側が切れるため、ふだんの操作を Mac でできるようにする。

- 送金リンクを作る（返金など。相手が受け取るまでお金は保留・取り消せる）・取り消す
- 直接送金（PayPay ID で相手を探す → 表示名を確かめる → 送る）
- 出金（PayPay銀行だけ。PayPaython-mobile と同じ形。ほかの銀行は未対応）
- もらった送金リンクの受け取り（中身を確かめてから受け取る）
- 明細（取引の一覧・詳しい中身・CSV）
- 支払いリンクで払う（お店の PayPay 支払いリンク＝ORDER_QR を、iPhone で読む代わりに Mac から払う。scan_*）

お金が出ていく操作（送金リンク・送金・出金）の守り：
- 遠隔操作と同じ二段構え（暗証番号＋iPhone の6桁）。管理者だけ。毎回「本当に？」の確認。
- 上限：1回 LIMIT_ONCE 円・1日 LIMIT_DAY 円（3つの合計）。設定 `pp_limits` で変えられる（変えるのにも二段構え）。
- やったことは全部、監査ログ・通知チャンネル・管理者の DM に残す。秘密（トークン）は出さない。
- PayPay が「詐欺の疑い（S4002）」などで止めたときは、自動で押し切らない（そのまま知らせる）。
- 支払いリンクだけは上限なし（オーナーの指示）。代わりにスイッチ2つ（機能オン/オフ・確認だけ/本番）と、払う前の中身の表示で守る。
"""
from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
import uuid
from urllib.parse import unquote

import paypay_gateway as G

BASE = G.MOBILE_BASE
P = {"payPayLang": "ja"}
LINK_CREATE = BASE + "/bff/v2/executeP2PSendMoneyLink"
LINK_CANCEL = BASE + "/p2p/v1/cancelP2PSendMoneyLink"
SEND = BASE + "/p2p/v3/executeP2PSendMoney"
SEARCH = BASE + "/p2p/v3/searchP2PUser"
PAYOUT_INFO = BASE + "/bff/v2/getPayoutDisplayInfo"
PAYOUT = BASE + "/bff/v2/executePayout"
SCAN_INFO = BASE + "/bff/v2/getBarcodeInfo"      # お店のQR（支払いリンク）の中身を見る（読むだけ）
SCAN_PAY = BASE + "/bff/v2/executePayment"       # その支払いを実行する（お金が出ていく）
LIMIT_ONCE, LIMIT_DAY = 5000, 10000


class OpError(Exception):
    """unsure＝お金を動かす通信が途中で切れた（PayPay 側では通っているかもしれない）。もう一度やる前に明細を確かめてもらう。"""

    def __init__(self, message: str, unsure: bool = False):
        super().__init__(message)
        self.message = message
        self.unsure = unsure


class HalfSheetError(OpError):
    """PayPay が追加の確認（ハーフシート・S9999）を求めて、支払いが成立しなかった。お金は動いていない。
    detail＝PayPay の表示文・応答の項目名。can_agree＝『同じような支払い』等で、同意して再試行すれば通りそうか。"""

    def __init__(self, message: str, detail: str = "", can_agree: bool = False, raw: dict | None = None):
        super().__init__(message)
        self.detail = detail
        self.can_agree = can_agree
        self.raw = raw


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


UNSURE_NOTE = "\n⚠️ **結果が分かりません（通っているかもしれません）。「🧾 明細」で確かめてから、やり直してください。**"


def _check(status: int, body, what: str, money: bool = False) -> dict:
    """money＝お金を動かす操作。PayPay がはっきり断った（結果コードつきの応答）とき以外は「結果不明」にする：
    手前のサーバーの 5xx・JSON でない応答・結果コードの無い応答は、PayPay 側では通っているかもしれない
    （ここを「失敗」にすると上限の予約が戻り、やり直しで二重に出る）。"""
    rc = _rc(body)
    if money and status not in (401, 403) and (status >= 500 or not isinstance(body, dict) or not rc):
        raise OpError(f"{what}の結果を受け取れませんでした（{status}）。" + UNSURE_NOTE, unsure=True)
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


def _day(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


def _acct() -> str:
    """いま操作している PayPay の口座（空＝お店）。上限は口座ごとに数える（2026-12-10）。"""
    try:
        return G.active_account() or ""
    except Exception:  # noqa: BLE001
        return ""


def spent_today(settings, now: float | None = None, account: str | None = None) -> int:
    """今日の合計（いま操作している口座の分だけ）。確定（done）だけでなく、予約中（reserved）・結果不明（unsure）も数える
    （上限を超えて二重に出ないように）。状態の無い古い記録は確定として数える。口座の印の無い古い記録はお店の分。"""
    now = time.time() if now is None else now
    day = _day(now)
    acct = _acct() if account is None else account
    return sum(int(x.get("yen", 0)) for x in settings.get("pp_spent") or [] if x.get("day") == day and (x.get("acct") or "") == acct)


def check_limit(settings, yen: int, now: float | None = None) -> str:
    """上限を超えるなら、その理由の文。超えなければ空。（画面の早めの案内用。実行の前は reserve() で確かめ直す）"""
    lim = limits(settings)
    if yen <= 0:
        return "金額は1円以上にしてください。"
    if yen > lim["once"]:
        return f"1回の上限（{lim['once']:,}円）を超えています。"
    used = spent_today(settings, now)
    if used + yen > lim["day"]:
        return f"今日の上限（{lim['day']:,}円）を超えます（今日すでに {used:,}円）。"
    return ""


# ---- 支出の予約（2026-12-03 セキュリティ修正1）
# PayPay に送る前に「上限の確認」と「金額の予約」をロックの中で一度に行う（並んで実行しても上限を超えない）。
#   成功 → commit（確定）／ はっきり失敗 → release（予約を消す）／ 結果不明 → unsure（照合できるまで今日の合計に残す）
# 記録は設定 pp_spent（ファイル。再起動しても残る）。再起動の前に終わらなかった予約（reserved のまま）は、結果不明と同じに数える。
_spend_lock = threading.Lock()
SPEND_STATES = ("reserved", "done", "unsure")


def _rows(settings, now: float) -> list:
    keep_from = _day(now - 7 * 86400)
    return [dict(x) for x in settings.get("pp_spent") or [] if x.get("day", "") >= keep_from]


def reserve(settings, kind: str, yen: int, now: float | None = None) -> tuple[str, str]:
    """上限を確かめて、その金額を予約する。戻り値は (予約ID, 断る理由)。断ったら予約IDは空。"""
    now = time.time() if now is None else now
    with _spend_lock:
        over = check_limit(settings, int(yen), now)
        if over:
            return "", over
        rid = uuid.uuid4().hex
        rows = _rows(settings, now)
        rows.append({"id": rid, "day": _day(now), "kind": kind, "yen": int(yen), "at": now, "order": "", "status": "reserved", "acct": _acct()})
        settings.set("pp_spent", rows)
        return rid, ""


def _set_state(settings, rid: str, status: str | None, order_id: str = "") -> bool:
    """予約の状態を変える（status=None は消す）。見つかったら True。"""
    with _spend_lock:
        rows = list(settings.get("pp_spent") or [])
        for i, r in enumerate(rows):
            if r.get("id") == rid:
                if status is None:
                    rows.pop(i)
                else:
                    rows[i] = {**r, "status": status, **({"order": str(order_id)} if order_id else {})}
                settings.set("pp_spent", rows)
                return True
        return False


def commit(settings, rid: str, order_id: str = "") -> bool:
    """成功：予約を確定にする（取引の番号があれば、取消のときの照合用に残す）。"""
    return _set_state(settings, rid, "done", order_id)


def release(settings, rid: str) -> bool:
    """はっきり失敗した（お金は動いていない）：予約を消す。"""
    return _set_state(settings, rid, None)


def mark_unsure(settings, rid: str) -> bool:
    """結果が分からない（通っているかもしれない）：明細で照合できるまで、今日の合計に残す。"""
    return _set_state(settings, rid, "unsure")


def record_spend(settings, kind: str, yen: int, now: float | None = None, order_id: str = "") -> None:
    """確定の記録を1件足す（予約を通さない古い形。テストと、すでに確定した分を残すとき用）。"""
    now = time.time() if now is None else now
    with _spend_lock:
        rows = _rows(settings, now)
        rows.append({"id": uuid.uuid4().hex, "day": _day(now), "kind": kind, "yen": int(yen), "at": now,
                     "order": str(order_id or ""), "status": "done", "acct": _acct()})
        settings.set("pp_spent", rows)


def undo_spend(settings, kind: str, yen: int, order_id: str = "", now: float | None = None) -> bool:
    """取り消した送金リンクの分を、今日の合計から戻す。戻すのは「今日ここで作った、そのリンク」と確かめられた記録だけ：
    取引の番号（order_id）が分かり、記録の番号と一致し、種類・金額も一致し、確定（done）のもの。
    番号が分からない・記録に番号が無い・結果不明の記録は戻さない（安全側）。戻したら True。"""
    if not order_id:
        return False
    now = time.time() if now is None else now
    day = _day(now)
    with _spend_lock:
        rows = list(settings.get("pp_spent") or [])
        for i in range(len(rows) - 1, -1, -1):
            r = rows[i]
            if (r.get("kind") == kind and r.get("day") == day and int(r.get("yen", 0)) == int(yen) and (r.get("acct") or "") == _acct()
                    and r.get("order") and r["order"] == str(order_id) and r.get("status", "done") == "done"):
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
    p = _check(status, res, "送金リンクの作成", money=True)
    link = p.get("link")
    if not isinstance(link, str) or "paypay" not in link:   # 成功の応答なのにリンクが無い＝お金は保留に入っているかもしれない
        raise OpError("送金リンクを作ったはずですが、リンクが返ってきませんでした。PayPay の取引一覧を確かめてください。" + UNSURE_NOTE,
                      unsure=True)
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


LINK_DONE = {"COMPLETED", "COMPLETE", "RECEIVED", "CANCELED", "CANCELLED", "EXPIRED", "REJECTED", "FAILED"}


_LINK_SECRET_KEYS = frozenset({"verificationcode", "passcode", "token", "accesstoken", "refreshtoken",
                               "chatid", "channelurl", "senderchannelurl", "messageid", "sendermessageid",
                               "phone", "phonenumber", "externalid", "externaluserid", "image", "profileimg"})


def _redact(obj, prefix="", out=None, depth=0):
    """応答を「鍵の道＝値」の行にする。秘密っぽい鍵は値を伏せる（有無だけ）。深すぎる・長い値は省く。"""
    out = [] if out is None else out
    if depth > 5 or len(out) > 120:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if str(k).lower() in _LINK_SECRET_KEYS:
                out.append(f"{key} = （伏せています：{'あり' if v else 'なし'}）")
            else:
                _redact(v, key, out, depth + 1)
    elif isinstance(obj, list):
        out.append(f"{prefix} = [{len(obj)}件]")
        if obj:
            _redact(obj[0], prefix + "[0]", out, depth + 1)
    else:
        s = str(obj)
        out.append(f"{prefix} = {s[:60]}")
    return out


async def link_status_detail(url: str) -> str:
    """送金リンクの詳しい状態（読むだけ・お金は動かない）。保留の種類・PayPay が求めている操作を見極めるための診断。
    秘密（確認コード・パスコード・トークン・相手ID など）は値を伏せる。"""
    info = await link_info(url)
    raw = info.get("raw") or {}
    payload = raw.get("payload") if isinstance(raw, dict) else {}
    head = [f"🔎 **送金リンクの状態**（読むだけ・お金は動きません）",
            f"状態：**{info.get('status') or '不明'}**／金額：{info.get('amount') if info.get('amount') is not None else '不明'}円"
            f"／注文番号：`{info.get('order_id') or '—'}`／相手：{info.get('sender') or '—'}"]
    lines = _redact(payload)
    return "\n".join(head) + "\n```\n" + "\n".join(lines[:60]) + "\n```"


async def link_cancel(url: str) -> dict:
    """送金リンクを取り消す＝保留（相手がまだ受け取っていない・審査保留など）を解除してお金を戻す。
    受け取り済み・取消済み・期限切れなど、終わった状態のときだけ断る（それ以外は PayPay に取り消しを頼み、不可なら PayPay が断る）。"""
    info = await link_info(url)
    if str(info["status"]).upper() in LINK_DONE:
        raise OpError(f"このリンクはもう取り消せません（{info['status']}）。受け取り済み・取消済み・期限切れなどです。")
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


async def send_money(external_id: str, yen: int, ack: bool = False) -> dict:
    """PayPay ID／請求リンクの相手に送金する。ack=True のとき、PayPay の「リスク確認（risk NG・S4002）」に同意して送る。
    同意していないのに risk NG が出たら HalfSheetError（can_agree=True）＝呼ぶ側が「同意して送る」を出せる。同意後も断られたら OpError。"""
    body = {"amount": int(yen), "theme": "default-sendmoney", "requestId": str(uuid.uuid4()), "externalReceiverId": external_id,
            "ackRiskError": bool(ack), "ackPhoneCallDetected": False, "source": "sendmoney_history_chat", "qrCodeId": "",
            "metricMetadata": {"timestamp": time.time()}}
    status, res = await _post(SEND, P, body, money=True)
    if _rc(res) == "S4002" and not ack:   # リスク確認（踏んで進める余地あり）。まだ送っていない
        raise HalfSheetError("PayPay が安全のため確認を求めています（リスク確認／risk NG）。この送金はまだ成立していません。",
                             detail="\nPayPay の表示：" + (_msg(res) or "リスクの確認"), can_agree=True, raw=res)
    p = _check(status, res, "送金", money=True)   # ack 済みでも S4002 なら、ここで『止めました』（PayPay がはっきり断った）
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
    _check(status, res, "出金", money=True)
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


NOTICE_LIST = BASE + "/bff/v1/getNotificationList"


async def notices() -> list[dict]:
    """PayPay のお知らせ（ホームのバナー通知）。本文付きの詳しいお知らせは、ウェブログイン後に別経路で足せる。"""
    status, res = await _get(NOTICE_LIST, P)
    p = _check(status, res, "お知らせの取得")
    out = []
    for n in (p.get("notificationList") or []):
        if isinstance(n, dict):
            out.append({"id": str(n.get("id") or ""), "link": str(n.get("link") or ""),
                        "title": str(n.get("title") or n.get("text") or "")[:80], "image": str(n.get("image") or "")})
    return out


def notices_text(rows: list[dict]) -> str:
    if not rows:
        return "📢 いまお知らせはありません。"
    out = [f"📢 **PayPay のお知らせ（{len(rows)}件）**"]
    for n in rows[:15]:
        title = n["title"] or (n["id"] or "お知らせ")
        out.append(f"・{title}" + (f"\n　{n['link']}" if n["link"] else ""))
    out.append("-# ※ アプリのホームに出るお知らせです。取引ごとの入出金は「🧾 明細」で見られます。")
    return "\n".join(out)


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


# ---------------------------------------------------------------- 支払いリンク（お店のQR）で支払う
# お店が出す PayPay の支払いリンク（例：https://www.paypay.ne.jp/app/webcashier?code=https://qr.paypay.ne.jp/XXXX…）を、
# iPhone でQRを読む代わりに Mac から払う。金額はリンク側に決まっている（DYNAMIC_QR）。金額の決まっていないリンクは断る。
# ふだんの送金・出金と同じ守り（管理者だけ・二段構え・上限・毎回「本当に？」の確認・監査ログ）に加えて、
# 二つのスイッチで段階的に開ける（scan_on＝機能そのもの／scan_dry＝「確認だけ（払わない）」）。
_QR_URL_RE = re.compile(r"https://qr\.paypay\.ne\.jp/[A-Za-z0-9._~-]{6,64}")
_QR_BARE_RE = re.compile(r"[A-Za-z0-9._~-]{6,64}\Z")


def scan_code_url(text: str) -> str:
    """貼られた文字列から、お店のQRのURL（https://qr.paypay.ne.jp/…）を取り出す（ネットは使わない）。
    webcashier の code=・link_key=・paypay:// の中・符号化（%3A%2F%2F）・本文中のリンク・コードだけ、のどれでも受ける。
    実際にリダイレクトして飛ぶ購入後リンクは scan_info が別途たどる。見つからなければ ""。"""
    raw = str(text or "").strip()
    # %3A%2F%2F → :// のような符号化を、変わらなくなるまで数回ほどく（二重符号化のリンクもある）。
    t = raw
    for _ in range(3):
        d = unquote(t)
        if d == t:
            break
        t = d
    for s in (t, raw):
        m = _QR_URL_RE.search(s)       # 本文・各パラメータ値のどこに入っていても拾う（code=・link_key=・paypay:// 内も含む）
        if m:
            return m.group(0)
    if _QR_BARE_RE.fullmatch(raw):
        return "https://qr.paypay.ne.jp/" + raw
    return ""


def scan(settings) -> dict:
    """支払いリンクのスイッチ。on＝機能を使う／dry＝確認だけ（金額と店を見るだけで、実際には払わない）。
    既定は on=False・dry=True（出した直後は、オンにしても最初は『確認だけ』で安全に試せる）。"""
    d = settings.get("pp_scan") or {}
    return {"on": bool(d.get("on", False)), "dry": bool(d.get("dry", True))}


def set_scan(settings, on: bool | None = None, dry: bool | None = None) -> dict:
    cur = scan(settings)
    nxt = {"on": cur["on"] if on is None else bool(on), "dry": cur["dry"] if dry is None else bool(dry)}
    settings.set("pp_scan", nxt)
    return nxt


def scan_guard(settings, yen: int, now: float | None = None) -> str:  # noqa: ARG001  now は呼び出し側の互換のため残す
    """支払う前の最終チェック。上限・天井は設けない（オーナーの指示）。金額はQR側に決まっていて、
    払う前に店名・金額を見て確認する作りが歯止め。問題があれば理由、なければ ""。"""
    if not scan(settings)["on"]:
        return "支払いリンクでの支払いは、いまオフです（「🔀 支払いリンクの設定」でオンにできます）。"
    if not isinstance(yen, int) or yen <= 0:
        return "金額を読み取れませんでした。"
    return ""


async def scan_resolve(text: str) -> str:
    """貼られた文字列から支払いリンク（https://qr.paypay.ne.jp/…）を求める。
    まず文字列の中を見て（scan_code_url）、無ければ購入後のリダイレクトを実際にたどる。見つからなければ ""。"""
    return (await scan_resolve_full(text))["code"]


async def scan_resolve_full(text: str) -> dict:
    """scan_resolve と同じだが、辿った道のりも返す。戻り値 {"code", "chain", "via"}。
    via は "直接"（文字列の中にあった）か "リダイレクト"（辿って見つけた）。"""
    code = scan_code_url(text)
    if code:
        return {"code": code, "chain": [], "via": "直接"}
    t = str(text or "").strip()
    if t.lower().startswith("https://"):   # リダイレクトで飛ぶ購入後リンクは、辿って探す（お金は動かない）
        r = await G.resolve_payment_link(t)
        return {"code": r.get("code") or "", "chain": r.get("chain") or [], "via": "リダイレクト"}
    return {"code": "", "chain": [], "via": "直接"}


def _pick(d: dict, *keys):
    """辞書から、最初に中身のあるキーの値を返す。"""
    for k in keys:
        v = d.get(k)
        if v not in (None, "", {}, []):
            return v
    return None


# 「購入後にショップに戻されるURL」＝戻り先。応答やリンクの、redirect/callback/return/complete 系のキーを探す。
_RETURN_HINT = ("redirect", "callback", "return", "complete", "finish", "success")


def _deep_return_url(obj, _budget: int = 300) -> str:
    """応答（入れ子の辞書・リスト）を浅くたどって、戻り先っぽいキーに入った http(s) URL を返す。無ければ ""。"""
    stack = [obj]
    while stack and _budget > 0:
        _budget -= 1
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if (isinstance(v, str) and v.lower().startswith(("http://", "https://"))
                        and any(h in str(k).lower() for h in _RETURN_HINT)):
                    return v
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return ""


def _return_url_in_text(text: str) -> str:
    """貼られた元リンクのパラメータに戻り先URLが入っていれば拾う（redirect_uri=… など）。"""
    t = str(text or "")
    for m in re.finditer(r"[?&]([A-Za-z_]*(?:redirect|callback|return|complete)[A-Za-z_]*)=([^&\s]+)", t, re.I):
        v = unquote(m.group(2))
        if v.lower().startswith(("http://", "https://")):
            return v
    return ""


async def scan_info(code_url: str) -> dict:
    """お店のQRの中身を読む（お金は動かない）。金額・店・支払いに要る値のほか、分かる限りの情報を返す。"""
    r = await scan_resolve_full(code_url)
    code, chain, via = r["code"], r["chain"], r["via"]
    if not code:
        raise OpError("PayPay の支払いリンクが見つかりませんでした"
                      "（…webcashier?code=https://qr.paypay.ne.jp/… か、その QR の URL、購入後に飛ぶリンクを貼ってください）。")
    full = f"{SCAN_INFO}?code={code}&payPayLang=ja&isScannedFromFile=false"
    try:
        status, res = await G.mobile_get_raw(full)
    except G.PayPayError as exc:
        raise OpError(exc.message) from None
    p = _check(status, res, "支払いリンクの確認")
    cinfo = p.get("codeInfo") or {}
    ci = cinfo.get("dynamicCodeInfo") or {}
    pm = p.get("paymentMethodInfo") or {}
    uci = cinfo.get("userCodeInfo") or p.get("userCodeInfo")
    if not ci and isinstance(uci, dict):   # 個人の請求リンク（p2p01_…）：その人に、その金額を送る
        return _p2p_info(uci, pm, code, chain, via, str(cinfo.get("codeType") or ""))
    if not ci:
        keys = "、".join(sorted(cinfo.keys())[:12]) or "なし"
        raise OpError(f"このリンクの種類は、まだ払えません（種類 {cinfo.get('codeType') or '不明'}・項目 {keys}）。"
                      "この文をそのまま管理者（Claude）に伝えてもらえれば対応します。")
    mi = ci.get("merchantInfo") or {}
    amount = ci.get("amount")
    if not isinstance(amount, int) or amount <= 0:
        raise OpError("この支払いリンクは金額が決まっていないか、読み取れませんでした（金額の決まったリンクだけ払えます）。")
    pmid = str(pm.get("paymentMethodIdString") or "")
    merchant_id = str(mi.get("merchantId") or "")
    code_val = str(ci.get("code") or "")
    if not (pmid and merchant_id and code_val):
        raise OpError("支払いに必要な情報を読み取れませんでした（PayPay の応答の形が変わった可能性）。PayPay アプリで行ってください。")
    store = str(_pick(mi, "name", "merchantName", "storeName", "displayName") or "")[:60]
    # 残高（ポイント込みで支払いに使える額）は同じ応答に入っている。別に問い合わせない。
    ws = ((pm.get("walletInfo") or {}).get("walletSummary") or {})
    bal = (ws.get("totalBalanceInfo") or {}).get("balance")
    # 購入後にショップへ戻されるURL（戻り先）。応答のどこか、または貼られた元リンクのパラメータから探す。
    return_url = _deep_return_url(p) or _return_url_in_text(code_url)
    # 分かる範囲の「色々」な情報。キー名は PayPay の応答しだいなので、ありそうな候補から拾う。
    return {"amount": amount, "merchant_id": merchant_id, "merchant_order_id": str(ci.get("merchantOrderId") or ""),
            "code": code_val, "payment_method_id": pmid, "store": store,
            "resolved_url": code, "chain": chain, "via": via, "return_url": return_url,
            "balance": bal if isinstance(bal, int) else None,
            "store_id": str(_pick(mi, "storeId", "storeCode") or ""), "sticker_id": str(mi.get("stickerId") or ""),
            "code_type": str((p.get("codeInfo") or {}).get("codeType") or ""),
            "currency": str(_pick(ci, "currency") or "JPY"),
            "note": str(_pick(ci, "orderDescription", "note", "message", "memo") or ""),
            "expiry": _pick(ci, "expiredAt", "expiryDate", "expiresAt", "expireDate", "validUntil"),
            "expires_in": ci.get("expirationCountDownInSeconds") if isinstance(ci.get("expirationCountDownInSeconds"), int) else None,
            "pay_method_label": "PayPay残高"}


def _p2p_info(uci: dict, pm: dict, code: str, chain: list, via: str, code_type: str) -> dict:
    """個人の請求リンク（PayPay の「請求」・qr.paypay.ne.jp/p2p01_…）。中身は 請求した人・金額。
    払い方は「PayPay ID に送金」と同じ（executeP2PSendMoney でその人に送る。移植元ライブラリと同じ形）。"""
    ui = uci.get("userInfo") or {}
    amount = uci.get("amount")
    if not isinstance(amount, int) or amount <= 0:
        raise OpError("この請求リンクは金額が決まっていません（金額の決まった請求リンクだけ払えます。金額を決めて送るなら「👤 PayPay ID に送金」）。")
    ext = str(ui.get("externalUserId") or ui.get("externalId") or "")
    if not ext:
        raise OpError("請求した人を特定できませんでした（PayPay の応答の形が変わった可能性）。PayPay アプリで行ってください。")
    ws = ((pm.get("walletInfo") or {}).get("walletSummary") or {})
    bal = (ws.get("totalBalanceInfo") or {}).get("balance")
    return {"kind": "p2p", "amount": amount, "receiver_id": ext, "store": str(ui.get("displayName") or "")[:40],
            "resolved_url": code, "chain": chain, "via": via, "return_url": "", "code_type": code_type,
            "balance": bal if isinstance(bal, int) else None, "currency": "JPY", "pay_method_label": "PayPay残高（送金）",
            "merchant_id": "", "merchant_order_id": "", "code": "", "payment_method_id": "", "store_id": "", "sticker_id": ""}


def scan_fingerprint(info: dict) -> str:
    """確認コード（2026-12-03 セキュリティ修正5）：確認した支払い先と金額を表す、変わらない短い値。
    お店：加盟店ID＋お店の注文番号＋金額／個人の請求リンク：受取人の ID＋金額。どれかが読めなければ ""（＝照合できない・払わない）。"""
    import hashlib
    amount = info.get("amount")
    if not isinstance(amount, int) or amount <= 0:
        return ""
    if info.get("kind") == "p2p":
        if not info.get("receiver_id"):
            return ""
        key = f"v1|p2p|{info['receiver_id']}|{amount}"
    else:
        if not (info.get("merchant_id") and info.get("merchant_order_id")):
            return ""
        key = f"v1|store|{info['merchant_id']}|{info['merchant_order_id']}|{amount}"
    return hashlib.sha256(key.encode()).hexdigest()[:10]


def scan_detail_text(info: dict, *, header: str = "") -> str:
    """支払いリンクの中身を、分かる限り詳しく1枚に。確認（払う前）と、払ったあとの両方で使う。"""
    def short(u: str, n: int = 90) -> str:
        u = str(u or "")
        return u if len(u) <= n else u[:n - 1] + "…"
    lines = []
    if header:
        lines.append(header)
    p2p = info.get("kind") == "p2p"
    if p2p:
        lines.append(f"👤 請求した人：**{info.get('store') or '（名前なし）'}**（PayPay の請求リンク・この人に送金します）")
    else:
        lines.append(f"🏪 お店：**{info.get('store') or '（店名不明）'}**")
    lines.append(f"💴 金額：**{int(info['amount']):,}円**（{info.get('currency', 'JPY')}）")
    # 購入後にショップに戻されるURL（＝あなたの言う「リダイレクト先」）。取れたときだけ出す。
    if p2p:
        pass   # 個人への請求には、戻り先はない
    elif info.get("return_url"):
        lines.append(f"🔙 購入後の戻り先（ショップに戻るURL）：{short(info['return_url'], 140)}")
    else:
        lines.append("🔙 購入後の戻り先：なし（このリンクには設定されていません）")
    lines.append(f"🧾 支払い方法：{info.get('pay_method_label') or 'PayPay残高'}")
    bal = info.get("balance")
    if isinstance(bal, int):
        short_by = int(info["amount"]) - bal
        lines.append(f"👛 いまの残高：**{bal:,}円**" + (f"　⚠️ **{short_by:,}円 足りません**（このままでは払えません）" if short_by > 0 else "（足ります）"))
    if info.get("note"):
        lines.append(f"📝 メモ：{info['note'][:100]}")
    if isinstance(info.get("expires_in"), int):
        lines.append(f"⏰ 期限：あと **{max(0, info['expires_in']) // 60}分{max(0, info['expires_in']) % 60}秒**（切れたら、お店でリンクを作り直してください）")
    elif info.get("expiry"):
        lines.append(f"⏰ 期限：{info['expiry']}")
    if not p2p:
        lines.append(f"🆔 加盟店ID：`{info.get('merchant_id') or '—'}`"
                     + (f"　店舗ID：`{info['store_id']}`" if info.get("store_id") else ""))
        lines.append(f"🧩 注文番号：`{info.get('merchant_order_id') or '—'}`")
        lines.append(f"🔑 コード：`{info.get('code') or '—'}`")
    fp = scan_fingerprint(info)
    lines.append(f"🔒 確認コード：`{fp}`（払うときに、この中身と同じか照合します）" if fp
                 else "🔒 確認コード：作れません（支払い先を特定できないので、払えません）")
    lines.append(f"🔗 支払いリンク：{short(info.get('resolved_url'))}")   # 払う対象のQRリンク（戻り先ではない）
    chain = info.get("chain") or []
    if chain:   # 貼ったリンクが別URLから辿り着いた場合の経路（戻り先ではなく、払う前の解決の道のり）
        lines.append("🧭 リンクを辿った経路：\n" + "\n".join(f"　{i + 1}. {short(h, 80)}" for i, h in enumerate(chain[:6])))
    return "\n".join(lines)


_SHEET_TEXT_KEYS = ("title", "subtitle", "body", "text", "message", "description", "label", "caption",
                    "buttonlabel", "buttontext", "primarytext", "secondarytext", "header", "heading", "content", "note")


def _sheet_texts(obj, _budget: int = 400) -> list[str]:
    """応答（入れ子）から、人が読める文（タイトル・本文・ボタン名など）だけを集める。重複は除く。"""
    out: list[str] = []
    stack = [obj]
    while stack and _budget > 0:
        _budget -= 1
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if isinstance(v, str) and v.strip() and str(k).lower() in _SHEET_TEXT_KEYS:
                    out.append(v.strip())
                elif isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    seen: set[str] = set()
    uniq = []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq[:12]


def scan_error_detail(res: dict) -> dict:
    """S9999（ハーフシート）の中身をできるだけ読む。PayPay の表示文・応答の項目名・『同意で通りそうか』を返す。"""
    # 表示文は payload のほか error.displayErrorResponse に入ることがある（2026-12-02 実機：title・description・buttonList）。
    body = {k: v for k, v in res.items() if k != "header"} if isinstance(res, dict) else {}
    texts = _sheet_texts(body)
    keys = sorted(k2 for v in body.values() if isinstance(v, dict) for k2 in v.keys())
    blob = (" ".join(texts) + " " + " ".join(keys)).lower()
    can_agree = any(w in blob for w in ("similar", "同じ", "続け", "agree"))
    err = body.get("error") if isinstance(body.get("error"), dict) else {}
    return {"texts": texts, "keys": keys, "can_agree": can_agree, "code": str(err.get("backendResultCode") or "")}


async def scan_pay(info: dict, agree: bool = False) -> dict:
    """支払いリンクで実際に払う（お金が出ていく）。info は scan_info の戻り値。
    agree=True のときは『同じような支払い』等の追加確認（ハーフシート）に同意して送る。
    個人の請求リンク（kind=p2p）は、その人に送金する（「PayPay ID に送金」と同じ executeP2PSendMoney）。"""
    if info.get("kind") == "p2p":
        r = await send_money(info["receiver_id"], int(info["amount"]), ack=agree)   # agree＝リスク確認に同意して送る
        return {"order_id": r.get("order_id", ""), "status": "", "amount": int(info["amount"]),
                "merchant_name": info.get("store") or "", "return_url": ""}
    body = {"requestId": str(uuid.uuid4()), "merchantId": info["merchant_id"],
            # storeId・stickerId は getBarcodeInfo の値をそのまま返す（空で送ると 01652076 で断られた。2026-12-02 実機）。
            "storeId": info.get("store_id", ""), "stickerId": info.get("sticker_id", ""),
            "amount": int(info["amount"]), "currency": "JPY", "paymentMethodId": info["payment_method_id"],
            "paymentMethodType": "WALLET", "agreeSimilarTransactionFlag": bool(agree), "code": info["code"],
            "merchantOrderId": info["merchant_order_id"], "mode": "DYNAMIC_QR"}
    status, res = await _post(SCAN_PAY, P, body, money=True)
    if _rc(res) == "S9999":   # ハーフシート：PayPay が追加確認を求めた（まだ成立していない・お金は動いていない）
        d = scan_error_detail(res)
        detail = ""
        if d["texts"]:
            detail += "\nPayPay の表示：\n" + "\n".join(f"・{t}" for t in d["texts"])
        if d["keys"]:
            detail += "\n（応答の項目：" + "、".join(d["keys"][:15]) + "）"
        head = ("PayPay が追加の確認を求めました（S9999）。この支払いはまだ成立していません。" if d["can_agree"] else
                f"PayPay が支払いを断りました（S9999{'・' + d['code'] if d['code'] else ''}）。支払いは成立していません。")
        raise HalfSheetError(head,
                             detail=detail, can_agree=d["can_agree"] and not agree, raw=res)
    p = _check(status, res, "支払い", money=True)
    pi = p.get("paymentInfo") or {}
    oi = pi.get("orderInfo") or {}
    pd = pi.get("participantDetails") or {}
    amt = ((pd.get("amountDetail") or {}).get("amount") or {}).get("value")
    status_s = str((oi.get("statusInfo") or {}).get("orderStatus") or "")
    if status_s and status_s.upper() in ("FAILED", "CANCELED", "CANCELLED", "ERROR"):
        raise OpError(f"支払いは成立しませんでした（状態：{status_s}）。明細を確かめてください。")
    # 払った後の応答にも、ショップへの戻り先URLが入っていることがある（無ければ払う前に拾ったものを使う）。
    return_url = _deep_return_url(p) or info.get("return_url") or ""
    return {"order_id": str(oi.get("orderId") or ""), "status": status_s,
            "amount": amt if isinstance(amt, int) else int(info["amount"]),
            "merchant_name": str(pd.get("title") or info.get("store") or "")[:60], "return_url": return_url}
