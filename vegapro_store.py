"""VEGA Pro（貸し出し用の自販機ボット）の「提携サーバー」の台帳と、上乗せの計算。

- 提携サーバー（パートナー）＝ VEGA Pro を入れた、ほかの人の Discord サーバー。キーはサーバーID（文字列）。
- お客さんの支払いは、すべてお店（オーナー）の Kyash / PayPay に入る（決済はお店と共通）。
- パートナーは、代行の料金に「上乗せ」を足せる（ゲームごとに % と 円）。上乗せ分はパートナーの取り分として台帳に残り、
  オーナーがあとでまとめて渡す（渡した額は paid_out に記録する。送金そのものは自動にしない）。
- 上乗せは、お店の本体（app.py の _place_order）が注文を作るときに、ここの設定から計算する（お客さん側から金額は渡させない）。

Discord に依存しない（app.py からも読むため）。docs/VEGA_PRO.md も参照。
"""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
import time

GAMES = ("nyanko", "tsum", "puni")          # /run 型の代行（app.py _place_order で上乗せ）
PRODUCTS = ("psp", "boku")                  # 商品注文の代行（app.py _create_product_order で上乗せ）
KEYS = GAMES + PRODUCTS                     # 上乗せ・売るものを決める単位
PRODUCT_KEY = {"psp": "psp", "psp2": "psp", "boku": "boku"}   # 注文の product.type → 上乗せの単位（プロスピは新旧まとめて）
PCT_MAX = 100          # 上乗せ率の上限（%）
YEN_MAX = 5000         # 1件あたりの上乗せ額の上限（円）
POSTED_KEEP = 2000     # 実績に流した注文を覚えておく数（同じ注文を2回流さない）
PAYOUT_MIN = 1000      # 出金を申請できる最低額（円・オーナーの指定）
FEE_EACH = 2000   # 2026-12-09 買い切りはメニューごと（オーナー「好きなメニューだけ買えるように・価格は均等に」）
FEE_DEFAULT = {k: FEE_EACH for k in ("nyanko", "tsum", "puni", "psp", "boku")}   # 全部で10,000円（オーナー「買い切りを10000にして」）
RENT_DEFAULT = 1500    # 月額の目安（円・1か月。買い切りのおよそ5か月分・2026-12-09）
# 料金プラン（2026-12-09 オーナーが決めた形）。cap＝1件の上乗せの上限（円・None は PCT_MAX/YEN_MAX まで自由・0 は上乗せなし）。
# payout＝出金を申請できる最低額（None は取り分なし）。rent は前の「月額」（そのまま使えるように残す）。
PLANS = {
    "free": {"label": "🆓 無料", "fee": 0, "monthly": False, "cap": 0, "payout": None,
             "desc": "導入は無料。上乗せ（取り分）はありません。"},
    "plus": {"label": "➕ Plus", "fee": 1500, "monthly": True, "cap": 200, "payout": 2000,
             "desc": "月額1,500円。上乗せは1件200円まで。取り分は2,000円から出金。"},
    "max": {"label": "🚀 Max", "fee": 3500, "monthly": True, "cap": None, "payout": 1000,
            "desc": "月額3,500円。上乗せは自由。取り分は1,000円から出金。"},
    "buy": {"label": "💎 買い切り", "fee": 10000, "monthly": False, "cap": None, "payout": 1000,
            "desc": "好きなメニューだけ1つ2,000円（全部で10,000円）。1回払えばずっと。買ったメニューは上乗せ自由。"},
    "rent": {"label": "📅 月額", "fee": 0, "monthly": True, "cap": None, "payout": 1000, "desc": "前の月額の契約。"},
}
PLAN_KINDS = tuple(PLANS)
LABEL_JA = {"nyanko": "🐱 にゃんこ", "tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに", "psp": "⚾ プロスピ", "boku": "👹 ボク殺3"}
SELF_PLANS = ("plus", "max", "buy")   # 持ち主が自分で選べるプラン（無料に戻す・旧月額は TN SHOP だけ）
RENT_DAYS = 30
REMIND_DAYS = 3        # 月額の期限の何日前に知らせるか
COUPON_MAX_OFF = 50    # サーバークーポンで下げられるのは、支払い額の何%まで
REFERRAL_PCT = 5       # 紹介の報酬：紹介したサーバーの注文の「基本料金」の何%を、紹介した側の取り分に足す（お店が出す）
REFERRAL_DAYS = 180    # 紹介の報酬が続く日数
STAFF_MAX = 10
GRACE_DAYS = 0         # 2026-12-09 先払いにしたので猶予なし（期限が来たら 🆓 無料に戻る・受付は止めない）
NEG_LIMIT = -3000      # 取り分のマイナスがこれより下なら、サーバークーポンを止める
AUDIT_KEEP = 300
LEND_TERMS = ("## 📜 VEGA Pro 貸し出しの規約\n"
              "1. 代行・支払いの受け取りは TN SHOP が行います。サーバーの持ち主は窓口として、上乗せ分を取り分として受け取ります。\n"
              "2. プランは 🆓無料（上乗せ・取り分なし）／➕Plus 月額1,500円（上乗せは1件200円まで・取り分は2,000円から出金）／"
              "🚀Max 月額3,500円（上乗せ自由・1,000円から出金）／💎買い切り。取り分は注文が完了したときに確定します。"
              "クーポンの値引き・返金はマイナスとして差し引きます。\n"
              "3. 有料プランは**先払い**です。お支払いを確認した時点で始まり、月額は30日ごと。期限が来ると 🆓 無料に戻ります（お店は止まりませんが、上乗せは付きません）。"
              "買い切りは、このサービスが続くかぎり使えます。\n"
              "4. 不正な注文・虚偽の宣伝・規約違反があったときは、TN SHOP が受付を止めることがあります（取り分の扱いは TN SHOP が判断します）。\n"
              "5. 解約は管理メニューからいつでもできます。残りの取り分は精算します（1,000円未満でも出金できます）。月額の返金はありません。\n"
              "6. お客さんの引継ぎコード・パスワードを聞き出したり、ボットの外で取引をしたりしないでください。")
ROLES = {"owner": "👑 TN SHOP の管理者", "partner": "🛡 このサーバーの持ち主", "staff": "🧑‍💼 スタッフ"}
DONE_STATES = ("done",)   # 取り分が「確定」する状態（完了した注文だけ。実行待ち・実行中は「確定待ち」）
PAID_STATES = ("paid", "starting", "started", "done")   # 売上として数える状態（discord_free/admin.py と同じ）


def _path() -> str:
    return os.path.join(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay"), "vegapro_partners.json")


# 2026-12-10 買い切り直結（売上の全額が持ち主の PayPay に入る）メニューは、値段を自由に（値下げもOK・上限なしに近い）
FREE_PCT = (-99, 1000)        # 割合の下限・上限（%）
FREE_YEN = (-100_000, 100_000)  # 円の下限・上限


def _clean_rule(rule, free: bool = False) -> dict:
    """{"pct": 0..PCT_MAX, "yen": 0..YEN_MAX} に整える（変な値は0）。free=True（買い切り直結）はマイナス（値下げ）と大きな値もよい。"""
    rule = rule if isinstance(rule, dict) else {}
    out = {}
    for key, lo, hi in (("pct", *(FREE_PCT if free else (0, PCT_MAX))), ("yen", *(FREE_YEN if free else (0, YEN_MAX)))):
        try:
            v = int(rule.get(key) or 0)
        except (TypeError, ValueError):
            v = 0
        out[key] = max(lo, min(hi, v))
    return out


def fee_quote(keys) -> int:
    """売るものから出す、買い切りの目安（円）。"""
    return sum(FEE_DEFAULT.get(k, 0) for k in keys)


def plan_of(p: dict | None) -> dict:
    pl = dict((p or {}).get("plan") or {})
    pl.setdefault("kind", "free")
    pl["fee"] = int(pl.get("fee") or 0)
    pl["until"] = float(pl.get("until") or 0)
    pl["grace"] = pl["until"] + GRACE_DAYS * 86400 if pl["until"] else 0
    pl["bought"] = bool(pl.get("bought"))
    if pl["kind"] not in PLANS:
        pl["kind"] = "free"
    pl["monthly"] = PLANS[pl["kind"]]["monthly"]
    pl["label"] = PLANS[pl["kind"]]["label"]
    return pl


def _stored_plan(pl: dict) -> dict:
    """保存するのは元の値だけ（monthly・label・grace は plan_of が毎回つくる）。"""
    return {k: v for k, v in pl.items() if k not in ("monthly", "label", "grace")}


def markup_cap(p: dict | None, now: float | None = None, game: str | None = None):
    """このサーバーの、1件の上乗せの上限（円）。None は自由（PCT_MAX・YEN_MAX まで）。0 は上乗せなし。
    いま効いているプランで決める（先払い：払っていない・期限切れは無料＝上乗せなし。買い切りは買ったメニューだけ自由）。"""
    return PLANS[effective_kind(p, now, game)]["cap"]


def payout_min(p: dict | None):
    """出金を申請できる最低額（円）。None は取り分なし（ずっと無料プラン）。
    有料プランの期限が切れても、たまった取り分は出せるように、契約したプランで決める。"""
    return PLANS[plan_of(p)["kind"]]["payout"]


def bought_games(p: dict | None) -> list:
    """買い切りで買ったメニュー。メニューごとにする前（12/9 より前）に買い切りを払った記録は、全部買ったものとする。"""
    pl = plan_of(p)
    g = pl.get("games")
    if isinstance(g, list):
        return [k for k in KEYS if k in g]
    return list(KEYS) if pl["bought"] else []


def buy_cart(p: dict | None) -> list:
    """買い切りで、これから買う（お支払い待ちの）メニュー。"""
    have = set(bought_games(p))
    return [k for k in KEYS if k in (plan_of(p).get("cart") or []) and k not in have]


def pp_account_id(guild_id) -> str:
    """このサーバーの PayPay 受取アカウントのID（paypay_gateway 側のファイル名に使う）。"""
    return "vp:" + str(guild_id)


def pp_direct_account(p: dict | None, game: str, guild_id) -> str:
    """①買い切りメニューの直結：そのメニューを買い切りで持っていて、持ち主の PayPay が接続済みなら、そのアカウントID。
    そうでなければ空（＝ふつうにお店＝オーナーが受け取る）。"""
    if not p or not p.get("pp_connected"):
        return ""
    return pp_account_id(guild_id) if game in bought_games(p) else ""


def effective_kind(p: dict | None, now: float | None = None, game: str | None = None) -> str:
    """いま効いているプラン（2026-12-09 先払い）：月額は払った期間の中だけ、買い切りは払ったメニューだけ。それ以外は 🆓 無料。
    game を渡すと、そのメニューについて（買い切りは買ったメニューだけ "buy"）。"""
    pl = plan_of(p)
    now = time.time() if now is None else now
    if pl["monthly"]:
        return pl["kind"] if pl["until"] > now else "free"
    if pl["kind"] == "buy":
        have = bought_games(p)
        return "buy" if (game in have if game else bool(have)) else "free"
    return "free"


def is_paid(p: dict | None, now: float | None = None) -> bool:
    """「サブスク以上」（お金を払っている）か：Plus/Max が期間内、または買い切りを1つ以上持っている。
    ②パネルの見た目の変更など、有料だけの機能の判定に使う。"""
    pl = plan_of(p)
    now = time.time() if now is None else now
    if pl["monthly"] and pl["kind"] in ("plus", "max") and pl["until"] > now:
        return True
    return bool(bought_games(p))


def contract_ok(p: dict | None, now: float | None = None) -> bool:
    """契約の上で、お客さんの注文を受け付けてよいか。2026-12-09 先払いにしたので、払っていない・期限切れは
    🆓 無料プランとして受け付ける（上乗せが付かないだけ）＝いつも受け付ける。"""
    return True


def contract_text(p: dict | None, now: float | None = None) -> str:
    pl = plan_of(p)
    now = time.time() if now is None else now
    name = pl["label"]
    if pl["monthly"]:
        if pl["until"] <= 0:
            return f"📅 {name} 月額 {pl['fee']:,}円（先払い：お支払いのあとに始まります・いまは 🆓 無料）"
        left = (pl["until"] - now) / 86400
        day = time.strftime("%m/%d", time.localtime(pl["until"]))
        if left > 0:
            return f"📅 {name} 月額 {pl['fee']:,}円（{day} まで・あと{max(0, int(left))}日）" + ("・自動更新オン" if (p or {}).get("autopay") else "")
        return f"📅 {name} 月額 {pl['fee']:,}円（{day} に期限切れ・いまは 🆓 無料。払うとすぐ戻ります）"
    if pl["kind"] == "buy":
        have, cart = bought_games(p), buy_cart(p)
        out = f"📅 {name}：" + ("・".join(LABEL_JA.get(k, k) for k in have) + " を購入済み" if have else "まだ購入なし（いまは 🆓 無料）")
        if cart:
            out += f"／お支払い待ち：{'・'.join(LABEL_JA.get(k, k) for k in cart)}（{fee_quote(cart):,}円・先払い）"
        rest = [k for k in KEYS if k not in have]
        if have and rest:
            out += "\n-# 買っていないメニュー（" + "・".join(LABEL_JA.get(k, k) for k in rest) + "）は 🆓 無料と同じ（上乗せなし）。あとから買い足せます。"
        return out
    return "📅 契約：🆓 無料（上乗せ・取り分なし）"


def plans_text() -> str:
    """プランの一覧（持ち主に見せる）。"""
    return "\n".join(f"・**{v['label']}**：{v['desc']}" for k, v in PLANS.items() if k != "rent")


def markup_of(rule, amount: int, free: bool = False) -> int:
    """割引などをすべて済ませた金額 amount に対する上乗せ額（円）。0円の注文（無料クーポン等）には足さない。
    free=True（買い切り直結）はマイナス（値下げ）もある。ただしお客さんの支払いは最低1円（0円の注文にしない）。"""
    amount = int(amount or 0)
    if amount <= 0:
        return 0
    r = _clean_rule(rule, free)
    yen = amount * r["pct"] // 100 + r["yen"]
    return max(yen, 1 - amount) if free else yen


class PartnerStore:
    """提携サーバーの台帳（JSON 1ファイル）。ボット（別スレッド）とお店の本体の両方から読むのでロックで守る。"""

    def __init__(self, path: str | None = None):
        self.path = path or _path()
        self._lock = threading.RLock()
        self._data: dict | None = None
        self._mtime = 0.0

    # ---- 読み書き
    def _load(self) -> dict:
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            mtime = 0.0
        if self._data is None or mtime != self._mtime:
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            data.setdefault("partners", {})
            data.setdefault("posted", [])
            data.setdefault("apps", {})   # 導入の申し込み（サーバーID → {name, applicant, at, note}）
            self._data, self._mtime = data, mtime
        return self._data

    def _save(self) -> None:
        d = os.path.dirname(self.path) or "."
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".vegapro.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=1)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        try:
            self._mtime = os.path.getmtime(self.path)
        except OSError:
            self._mtime = 0.0

    # ---- パートナー
    def get(self, guild_id) -> dict | None:
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            return json.loads(json.dumps(p)) if p else None

    def active(self, guild_id) -> dict | None:
        """お客さんの注文を受け付けられる提携（お休みでない・契約が切れていない）。"""
        p = self.get(guild_id)
        return p if p and p.get("active") and not p.get("suspended") and contract_ok(p) else None

    def _edit(self, guild_id, fn):
        """パートナーの記録を1つ書きかえる（無ければ None）。fn(p) の戻り値を返す。"""
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            if not p:
                return None
            out = fn(p)
            self._save()
            return out

    # ---- 契約（無料／月額／買い切り）
    def set_plan(self, guild_id, kind: str, fee: int = 0) -> dict | None:
        if kind not in PLAN_KINDS:
            raise ValueError("kind")
        fee = max(0, min(int(fee or 0), 1_000_000)) or PLANS[kind]["fee"]   # 金額を入れなければプランの値段
        if kind != "free" and fee <= 0:
            raise ValueError("fee")

        def fn(p):
            pl = plan_of(p)
            pl.update(kind=kind, fee=fee)
            p["plan"] = _stored_plan(pl)
            return plan_of(p)
        return self._edit(guild_id, fn)

    def extend(self, guild_id, days: int = RENT_DAYS, note: str = "", games=None) -> dict | None:
        """月額の期限を延ばす（切れていたら今から）。買い切りなら、払ったメニュー（games・無ければカート）を「購入済み」にする。"""
        def fn(p):
            pl = plan_of(p)
            if pl["kind"] == "buy":
                if games is not None:
                    add = [k for k in KEYS if k in games]      # お支払いの注文に控えたメニュー（払ったあとにカートを変えられても、払った分だけ）
                elif pl.get("cart"):
                    add = buy_cart(p)
                else:
                    add = list(KEYS)                            # メニューを決めずに払った・TN SHOP が手で付けた（前からのやり方）＝全部
                pl["games"] = [k for k in KEYS if k in set(bought_games(p)) | set(add)]
                pl["cart"] = [k for k in (pl.get("cart") or []) if k not in pl["games"]]
                pl["bought"] = True
            else:
                pl["until"] = max(pl["until"], time.time()) + int(days) * 86400
            pl["reminded"] = 0
            pl.pop("expired_told", None)   # 次に切れたときも知らせる
            p["plan"] = _stored_plan(pl)
            p.setdefault("fee_log", []).append({"at": time.time(), "days": int(days), "note": str(note)[:60]})
            p["fee_log"] = p["fee_log"][-100:]
            return dict(pl)
        return self._edit(guild_id, fn)

    def set_buy_cart(self, guild_id, games) -> dict | None:
        """買い切り：これから買うメニュー（もう買ったものは除く・1つ以上）。金額は FEE_EACH × 個数。"""
        def fn(p):
            pl = plan_of(p)
            if pl["kind"] != "buy":
                raise ValueError("kind")
            have = set(bought_games(p))
            cart = [k for k in KEYS if k in set(games or []) and k not in have]
            if not cart:
                raise ValueError("games")
            pl.update(cart=cart, fee=fee_quote(cart))
            p["plan"] = _stored_plan(pl)
            return plan_of(p)
        return self._edit(guild_id, fn)

    def mark(self, guild_id, key: str, value) -> bool:
        """知らせ済みの印など、小さな値を1つ覚える（reminded・last_report など）。"""
        def fn(p):
            if key in ("reminded", "last_report", "expired_told"):
                pl = p.setdefault("plan", {}) if key in ("reminded", "expired_told") else p
                pl[key] = value
            return True
        return bool(self._edit(guild_id, fn))

    # ---- 操作の記録（だれが・いつ・何を変えたか。持ち主と TN SHOP の管理者が見る）
    def audit(self, guild_id, uid: int, role: str | None, action: str, detail: str = "") -> None:
        def fn(p):
            p.setdefault("audit", []).append({"at": time.time(), "uid": int(uid or 0), "role": role or "", "action": str(action)[:40],
                                              "detail": str(detail)[:200]})
            p["audit"] = p["audit"][-AUDIT_KEEP:]
            return True
        self._edit(guild_id, fn)

    def set_flag(self, guild_id, key: str, value) -> bool:
        """持ち主の切りかえ（autopay・closing）と、点検の印（checked）。"""
        if key not in ("autopay", "closing", "checked", "agreed_at", "receipts", "ticket_ai", "join_log", "pp_connected", "pp_label", "pp_requested"):
            raise ValueError(key)
        def fn(p):
            if value is None:
                p.pop(key, None)
            else:
                p[key] = value
            return True
        return bool(self._edit(guild_id, fn))

    # ---- サーバー単位のブロック（そのサーバーでだけ注文できない）
    def set_blocked(self, guild_id, uid: int, on: bool) -> list | None:
        def fn(p):
            cur = [int(x) for x in p.get("blocked") or [] if int(x) != int(uid)]
            if on:
                cur.append(int(uid))
            p["blocked"] = cur[-500:]
            return list(p["blocked"])
        return self._edit(guild_id, fn)

    def blocked(self, guild_id, uid: int) -> bool:
        p = self.get(guild_id) or {}
        return int(uid) in [int(x) for x in p.get("blocked") or []]

    # ---- 全体の印（基本料金の変わり目を見る）
    def meta(self, key: str, value=...):
        with self._lock:
            d = self._load()
            if value is ...:
                return (d.get("meta") or {}).get(key)
            d.setdefault("meta", {})[key] = value
            self._save()
            return value

    # ---- だれが何をできるか（TN SHOP の管理者／持ち主／スタッフ）
    def role(self, guild_id, uid: int, owners=()) -> str | None:
        if int(uid) in {int(o) for o in owners}:
            return "owner"
        p = self.get(guild_id) if guild_id else None
        if not p:
            return None
        if int(p.get("owner") or 0) == int(uid):
            return "partner"
        if int(uid) in [int(x) for x in p.get("staff") or []]:
            return "staff"
        return None

    def set_staff(self, guild_id, uids) -> list | None:
        def fn(p):
            keep = [int(u) for u in dict.fromkeys(int(x) for x in uids or []) if int(u) != int(p.get("owner") or 0)][:STAFF_MAX]
            p["staff"] = keep
            return list(keep)
        return self._edit(guild_id, fn)

    def suspend(self, guild_id, why: str | None) -> bool:
        """TN SHOP の管理者による停止（持ち主は解けない）。why=None で解除。"""
        def fn(p):
            if why is None:
                p.pop("suspended", None)
            else:
                p["suspended"] = {"why": str(why or "")[:200], "at": time.time()}
            return True
        return bool(self._edit(guild_id, fn))

    # ---- 上乗せの下限（TN SHOP の管理者が決める・全サーバー共通。安売り合戦を防ぐ）
    def floor(self) -> dict:
        with self._lock:
            return {k: dict(v) for k, v in (self._load().get("floor") or {}).items()}

    def set_floor(self, key: str, pct: int, yen: int) -> dict:
        if key not in KEYS:
            raise ValueError("key")
        with self._lock:
            d = self._load()
            d.setdefault("floor", {})[key] = _clean_rule({"pct": pct, "yen": yen})
            self._save()
            return dict(d["floor"][key])

    # ---- 紹介（紹介コードで申し込んだサーバーの注文から、紹介した側に報酬）
    def ref_code(self, guild_id) -> str | None:
        def fn(p):
            if not p.get("ref_code"):
                p["ref_code"] = "REF-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
            return p["ref_code"]
        return self._edit(guild_id, fn)

    def by_ref_code(self, code: str) -> str | None:
        code = str(code or "").strip().upper()
        if not code:
            return None
        with self._lock:
            return next((gid for gid, p in self._load()["partners"].items() if p.get("ref_code") == code), None)

    def set_referrer(self, guild_id, referrer_gid) -> bool:
        if str(guild_id) == str(referrer_gid):
            return False

        def fn(p):
            if p.get("referrer"):
                return False
            p["referrer"], p["ref_at"] = str(referrer_gid), time.time()
            return True
        return bool(self._edit(guild_id, fn))

    # ---- サーバークーポン（持ち主が出す・その分は取り分から引く）
    def create_coupon(self, guild_id, yen: int = 0, pct: int = 0, uses: int = 10, days: int = 30) -> str | None:
        yen, pct = int(yen or 0), int(pct or 0)
        if yen < 0 or pct < 0 or yen > 5000 or pct > COUPON_MAX_OFF or (not yen and not pct):
            raise ValueError("off")
        uses, days = max(1, min(int(uses or 1), 1000)), max(1, min(int(days or 1), 365))
        code = "VP-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))

        def fn(p):
            p.setdefault("coupons", {})[code] = {"yen": yen, "pct": pct, "uses": uses, "until": time.time() + days * 86400,
                                                 "created": time.time()}
            return code
        return self._edit(guild_id, fn)

    def delete_coupon(self, guild_id, code: str) -> bool:
        return bool(self._edit(guild_id, lambda p: (p.get("coupons") or {}).pop(str(code).upper(), None) is not None))

    def coupon(self, guild_id, code: str) -> dict | None:
        p = self.get(guild_id) or {}
        c = (p.get("coupons") or {}).get(str(code or "").strip().upper())
        return dict(c) if c else None

    # ---- パネルの見た目（持ち主が決める）と、置いたパネルの場所
    def set_look(self, guild_id, key: str, title: str = "", desc: str = "", image: str = "", color: int | None = None,
                 thumb: str = "") -> dict | None:
        if key not in KEYS:
            raise ValueError("key")
        image, thumb = str(image or "").strip(), str(thumb or "").strip()
        for url in (image, thumb):
            if url and not url.startswith("https://"):
                raise ValueError("image")

        def fn(p):
            look = {"title": str(title or "")[:100], "desc": str(desc or "")[:1500], "image": image[:400], "thumb": thumb[:400]}
            if color is not None:
                look["color"] = int(color) & 0xFFFFFF
            p.setdefault("looks", {})[key] = look
            return dict(look)
        return self._edit(guild_id, fn)

    def set_panel_msg(self, guild_id, key: str, channel_id: int, message_id: int) -> bool:
        def fn(p):
            p.setdefault("setup", {}).setdefault("msgs", {})[key] = [int(channel_id), int(message_id)]
            return True
        return bool(self._edit(guild_id, fn))

    def all(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._load()["partners"]))

    def add(self, guild_id, owner_id: int, name: str = "") -> dict:
        """パートナーを登録する（すでにあれば、持ち主と名前を直して有効に戻す。上乗せ・記録はそのまま）。"""
        gid = str(int(guild_id))
        with self._lock:
            ps = self._load()["partners"]
            p = ps.get(gid)
            if p is None:
                tomb = (self._load().get("tomb") or {}).pop(gid, None) or {}   # 前に解除したサーバー：渡した額を引き継ぐ
                p = {"created": time.time(), "markup": {g: {"pct": 0, "yen": 0} for g in KEYS}, "games": list(KEYS),
                     "records_channel": 0, "paid_out": int(tomb.get("paid_out") or 0), "payouts": list(tomb.get("payouts") or [])}
            p.update(owner=int(owner_id), name=str(name or p.get("name") or "")[:60], active=True)
            p.pop("closing", None)
            ps[gid] = p
            self._save()
            return json.loads(json.dumps(p))

    def set_active(self, guild_id, on: bool) -> bool:
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            if not p:
                return False
            p["active"] = bool(on)
            if on:
                p.pop("closing", None)   # 再開したら「解約の途中」の印も外す（見回り・お知らせの対象に戻す）
            self._save()
            return True

    def set_markup(self, guild_id, game: str, pct: int, yen: int) -> dict | None:
        if game not in KEYS:
            raise ValueError("game")
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            if not p:
                return None
            free = bool(pp_direct_account(p, game, guild_id))   # 買い切り直結のメニューは自由（値下げもOK）
            p.setdefault("markup", {})[game] = _clean_rule({"pct": pct, "yen": yen}, free)
            self._save()
            return dict(p["markup"][game])

    def set_games(self, guild_id, games) -> list | None:
        """そのサーバーで売るもの（KEYS の部分集合・1つ以上）。"""
        keep = [g for g in KEYS if g in set(games or [])]
        if not keep:
            raise ValueError("games")
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            if not p:
                return None
            p["games"] = keep
            self._save()
            return list(keep)

    def set_records_channel(self, guild_id, channel_id: int) -> bool:
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            if not p:
                return False
            p["records_channel"] = int(channel_id or 0)
            self._save()
            return True

    def record_payout(self, guild_id, yen: int, note: str = "") -> int | None:
        """オーナーがパートナーに渡した額を記録する（送金は別に手でする）。戻り値は渡した合計。"""
        yen = int(yen)
        if yen <= 0:
            raise ValueError("yen")
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            if not p:
                return None
            p["paid_out"] = int(p.get("paid_out") or 0) + yen
            p.setdefault("payouts", []).append({"at": time.time(), "yen": yen, "note": str(note)[:80]})
            p["payouts"] = p["payouts"][-200:]
            self._save()
            return p["paid_out"]

    def remove(self, guild_id) -> bool:
        """提携を解除する（記録ごと消す。取り分の精算が済んでから）。"""
        with self._lock:
            d = self._load()
            p = d["partners"].pop(str(guild_id), None)
            if p is None:
                return False
            # 渡した額は残す（同じサーバーをもう一度登録したとき、前に渡した分をもう一度出金できないように）
            d.setdefault("tomb", {})[str(guild_id)] = {"paid_out": int(p.get("paid_out") or 0), "payouts": (p.get("payouts") or [])[-50:],
                                                        "removed": time.time()}
            self._save()
            return True

    def set_setup(self, guild_id, **ids) -> bool:
        """自動で作ったチャンネル（category・admin_channel・channels={game: id}）を覚える（置き直し・片づけ用）。"""
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            if not p:
                return False
            p.setdefault("setup", {}).update({k: v for k, v in ids.items() if v is not None})
            self._save()
            return True

    # ---- 出金（上乗せの取り分が PAYOUT_MIN 円以上になったら、持ち主が申請 → オーナーが送って「送金済み」にする）
    def request_payout(self, guild_id, yen: int, dest: str, by: int, final: bool = False) -> dict:
        """出金の申請を1件つくる（同時に1件まで）。yen は申請の時点の未受け取り全額。足りなければ ValueError。
        final=True は解約のときの精算（1,000円未満でも 1円以上なら出せる）。"""
        yen = int(yen)
        if final and yen < 1:
            raise ValueError("精算する取り分はありません。")
        low = payout_min(self.get(guild_id))
        if not final and low is None:
            raise ValueError("無料プランには取り分がありません（出金は Plus・Max・買い切りで）。")
        if not final and yen < low:
            raise ValueError(f"出金は {low:,}円 からです。")
        dest = str(dest or "").strip()[:100]
        if not dest:
            raise ValueError("受け取り先を入れてください。")
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            if not p:
                raise ValueError("提携の登録がありません。")
            if p.get("request"):
                raise ValueError("出金の申請はすでに出ています（お店の確認待ち）。")
            req = {"id": secrets.token_hex(4), "yen": yen, "dest": dest, "by": int(by), "at": time.time(), "final": bool(final)}
            p["request"] = req
            self._save()
            return dict(req)

    def settle_payout(self, guild_id, req_id: str, ok: bool, note: str = "") -> dict | None:
        """申請を閉じる。ok=True なら送金済み（受け取り済みに足す）、False なら取り消し。番号が違えば None（二重に押されても1回だけ）。"""
        with self._lock:
            p = self._load()["partners"].get(str(guild_id))
            req = (p or {}).get("request")
            if not req or req.get("id") != req_id:
                return None
            if ok:
                p["paid_out"] = int(p.get("paid_out") or 0) + int(req["yen"])
                p.setdefault("payouts", []).append({"at": time.time(), "yen": int(req["yen"]), "note": str(note or req["dest"])[:80]})
                p["payouts"] = p["payouts"][-200:]
            p["request"] = None
            self._save()
            return dict(req)

    # ---- 導入の申し込み（ボットを入れたサーバーの管理者が申し込み → オーナーが承認すると提携になる）
    def apply(self, guild_id, name: str, applicant: int, note: str = "", referrer: str = "", agreed: bool = False) -> dict:
        with self._lock:
            d = self._load()
            a = {"name": str(name or "")[:60], "applicant": int(applicant), "at": time.time(), "note": str(note or "")[:200],
                 "referrer": str(referrer or ""), "agreed": bool(agreed)}
            d["apps"][str(int(guild_id))] = a
            self._save()
            return dict(a)

    def application(self, guild_id) -> dict | None:
        with self._lock:
            a = self._load()["apps"].get(str(guild_id))
            return dict(a) if a else None

    def applications(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._load()["apps"]))

    def drop_application(self, guild_id) -> dict | None:
        with self._lock:
            a = self._load()["apps"].pop(str(guild_id), None)
            if a is not None:
                self._save()
            return a

    # ---- 注文を作るとき（app.py から）
    def markup_for(self, guild_id, game: str, amount: int) -> int:
        """そのサーバーのお客さんの注文に足す上乗せ額。提携していない・お休み中のサーバーは0。"""
        if not guild_id or game not in KEYS:
            return 0
        p = self.active(guild_id)
        if not p or game not in selling(p):
            return 0
        if pp_direct_account(p, game, guild_id):   # 買い切り直結：お金は全部持ち主へ → 値段は自由（TN SHOP の下限も上限も関係ない）
            return markup_of((p.get("markup") or {}).get(game), amount, free=True)
        cap = markup_cap(p, game=game)
        if cap == 0:
            return 0   # 🆓 無料プラン（買い切りで買っていないメニューも）：上乗せ（取り分）なし。下限も足さない
        yen = max(markup_of((p.get("markup") or {}).get(game), amount), markup_of(self.floor().get(game), amount))
        return yen if cap is None else min(yen, cap)   # ➕ Plus は1件200円まで

    # ---- 実績に流した注文（2回流さない）
    def posted(self, order_id: str) -> bool:
        with self._lock:
            return order_id in self._load()["posted"]

    def mark_posted(self, order_id: str) -> None:
        with self._lock:
            d = self._load()
            if order_id not in d["posted"]:
                d["posted"] = (d["posted"] + [order_id])[-POSTED_KEEP:]
                self._save()


def selling(p: dict | None) -> list:
    """そのサーバーで売るもの（未設定＝全部。古い記録にも対応）。"""
    g = (p or {}).get("games")
    return [k for k in KEYS if k in g] if isinstance(g, list) and g else list(KEYS)


_STORE: PartnerStore | None = None
_STORE_LOCK = threading.Lock()


def store() -> PartnerStore:
    """プロセスで1つの台帳（データ用フォルダが変わったら作り直す。テストで差し替えるため）。"""
    global _STORE
    with _STORE_LOCK:
        if _STORE is None or _STORE.path != _path():
            _STORE = PartnerStore()
        return _STORE


def earnings(ledger, guild_id) -> dict:
    """パートナーの取り分（上乗せの合計）。台帳の history の partner・markup 列から数える。
    - total：完了した注文の上乗せ（確定）／count：その件数。直結（direct=1）の注文は全額が持ち主の PayPay に入っているので数えない
    - waiting：支払い済みで、まだ完了していない注文の上乗せ（確定待ち。失敗・返金がありうるので出金には入れない）
    - paid_out：受け取り済み／requested：申請中／due：まだ受け取っていない確定分（申請中は除く・マイナスもある）
    - can_withdraw：due が PAYOUT_MIN 円以上で、申請が出ていない"""
    gid = str(guild_id)
    with ledger._ledger() as db:
        def total(states):
            row = db.execute(f"SELECT COALESCE(SUM(markup),0), COUNT(*) FROM history WHERE partner=? AND markup IS NOT NULL AND COALESCE(shop,'') != 'vp_fee' AND COALESCE(direct,0) = 0 "
                             f"AND state IN ({','.join('?' * len(states))})", (gid, *states)).fetchone()
            return int(row[0] or 0), int(row[1] or 0)
        done, count = total(DONE_STATES)
        waiting, _n = total(tuple(s for s in PAID_STATES if s not in DONE_STATES))
    p = store().get(gid) or {}
    referral = referral_reward(ledger, gid)
    paid = int(p.get("paid_out") or 0)
    req = p.get("request") or None
    requested = int(req["yen"]) if req else 0
    due = done + referral - paid - requested   # マイナスもある（サーバークーポンの値引き・渡したあとの返金）。次の取り分から差し引く
    return {"total": done, "count": count, "waiting": waiting, "paid_out": paid, "requested": requested, "due": due, "referral": referral,
            "request": req, "payout_min": payout_min(p),
            "can_withdraw": payout_min(p) is not None and due >= payout_min(p) and not req}


def referral_reward(ledger, guild_id) -> int:
    """紹介の報酬：このサーバーが紹介したサーバーの、完了した注文の基本料金（支払い額−上乗せ）の REFERRAL_PCT%（紹介から REFERRAL_DAYS 日）。"""
    kids = [(gid, float(p.get("ref_at") or 0)) for gid, p in store().all().items() if p.get("referrer") == str(guild_id)]
    total = 0
    with ledger._ledger() as db:
        for gid, at in kids:
            row = db.execute(f"SELECT COALESCE(SUM(amount - COALESCE(markup,0)),0) FROM history WHERE partner=? AND created>=? AND created<? "
                             f"AND COALESCE(shop,'') != 'vp_fee' AND COALESCE(direct,0) = 0 AND state IN ({','.join('?' * len(DONE_STATES))})",
                             (gid, at, at + REFERRAL_DAYS * 86400, *DONE_STATES)).fetchone()
            total += max(0, int(row[0] or 0)) * REFERRAL_PCT // 100
    return total


def sales(ledger, guild_id, since: float) -> dict:
    """そのサーバーの売上（since 以降・支払い済み以降の注文）：{"orders": 件数, "yen": お客さんの支払い合計, "markup": 上乗せ合計}。"""
    with ledger._ledger() as db:
        row = db.execute(f"SELECT COUNT(*), COALESCE(SUM(amount),0), COALESCE(SUM(markup),0) FROM history WHERE partner=? AND created>=? AND COALESCE(shop,'') != 'vp_fee' "
                         f"AND state IN ({','.join('?' * len(PAID_STATES))})", (str(guild_id), float(since), *PAID_STATES)).fetchone()
    return {"orders": int(row[0] or 0), "yen": int(row[1] or 0), "markup": int(row[2] or 0)}


def coupon_used(ledger, guild_id, code: str) -> int:
    """サーバークーポンが、支払い済み以降の注文で使われた回数（内訳の行にコードが入る）。払う前の注文は app.py が足す。"""
    code = str(code or "").strip().upper()
    if not code:
        return 0
    with ledger._ledger() as db:
        row = db.execute(f"SELECT COUNT(*) FROM history WHERE partner=? AND lines LIKE ? "
                         f"AND state IN ({','.join('?' * len(PAID_STATES))})", (str(guild_id), f"%{code}%", *PAID_STATES)).fetchone()
    return int(row[0] or 0)


def statement(ledger, guild_id, limit: int = 30) -> list[dict]:
    """注文ごとの明細（新しい順）：日時・内容・お値段・取り分・状態。お客さんの情報は入れない。"""
    with ledger._ledger() as db:
        rows = db.execute("SELECT order_id, created, summary, amount, markup, state, shop FROM history WHERE partner=? "
                          "AND COALESCE(shop,'') != 'vp_fee' ORDER BY created DESC LIMIT ?", (str(guild_id), int(limit))).fetchall()
    return [{"order": r[0], "created": float(r[1] or 0), "summary": str(r[2] or ""), "amount": int(r[3] or 0),
             "markup": int(r[4] or 0), "state": str(r[5] or ""), "shop": str(r[6] or "")} for r in rows]


STATE_JA = {"unpaid": "未払い", "paying": "確認中", "hold": "保留", "paid": "支払い済み", "starting": "開始中", "started": "実行中",
            "done": "完了", "dead": "期限切れ", "refunded": "返金"}


def statement_csv(rows: list[dict]) -> str:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["日時", "注文番号", "内容", "お値段", "取り分", "状態", "取り分に入るか"])
    for r in rows:
        w.writerow([time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created"])), r["order"][:8], r["summary"][:80], r["amount"],
                    r["markup"], STATE_JA.get(r["state"], r["state"]), "確定" if r["state"] in DONE_STATES else
                    ("確定待ち" if r["state"] in PAID_STATES else "入らない")])
    return "\ufeff" + buf.getvalue()   # Excel で文字化けしないように
