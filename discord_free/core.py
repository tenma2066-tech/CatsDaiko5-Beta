"""無料代行の中身（Discord には依存しない）。

お金のモデル（オーナーの指示）:
  - 注文の合計が 100 円以内 なら、1人1日1回だけ 無料（既存の「1回無料クーポン」を発行して 0 円で実行）。
  - それを超える注文、または その日2回目以降 は 全額 Kyash で支払う（Kyash は第2段で接続。それまでは「準備中」）。

実行はお店のウェブと同じ /run・/status・/api/jobs/<id>/captcha を、同じプロセスの中から呼ぶ（作り直さない）。
金額・検査・実行枠・ゲーム処理は全部お店の本体に任せる。アカウント情報（パスワード・引継ぎコード）はここに保存しない。
"""
from __future__ import annotations

import datetime
import json
import os
import threading
from dataclasses import dataclass
from zoneinfo import ZoneInfo

import paypay_gateway
from discord_shop.shop import Shop
from pricing import compute_amount, compute_puni_amount, compute_tsum_amount
import pricing

JST = ZoneInfo("Asia/Tokyo")
FREE_MAX = 100          # これ以下の注文だけ、1日1回の無料の対象（管理パネルで変えられる。0 で無料はお休み）
FREE_COUPON_DAYS = 1    # 発行する無料クーポンの寿命（その場で使うので短くてよい）

# メニュー（Discord で選べるもの。数値・文字の入力が要らないものに絞る）
TSUM_MENUS = ("tsum_coin", "tsum_coin_max", "tsum_tsum_lv", "tsum_all_lv", "tsum_box", "tsum_premium", "tsum_pickup",
              "tsum_score_max", "tsum_medal", "tsum_medal_max", "tsum_level_max", "tsum_guest_create")
PUNI_MENUS = ("puni_account", "puni_aged", "puni_farm", "puni_unlimited", "puni_deck", "puni_coin_gacha",
              "puni_coin_gacha_normal", "puni_missions", "puni_presents", "puni_level_open")
PUNI_LAP_MENUS = ("puni_farm", "puni_unlimited")   # ステージIDと回数（周・時間）の入力が要る。1つの注文に1つまで
PUNI_SOLO_QTY = {"puni_account": 1, "puni_aged": 1}
GAMES = ("nyanko", "tsum", "puni")
GAME_LABELS = {"nyanko": "🐱 にゃんこ大戦争", "tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに"}


def free_rule() -> str:
    """無料のルールの一文（パネル・規約・AI の説明で使う）。"""
    if FREE_MAX <= 0:
        return "無料枠なし（すべて有料）"
    return f"合計{FREE_MAX:,}円以内の注文は、1人1日1回まで無料"


def today() -> str:
    return datetime.datetime.now(JST).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- 1日1回の記録
PAYPAY_ON = False   # 最後に見た「PayPay で受け付けられるか」（パネルの文に使う）
KYASH_ON = True     # 同じく Kyash
PAYPAY_MIN = 0      # PayPay で払える最低額（円。0 でなし）。管理パネル「🟥 PayPay」で変える。これ未満の注文は Kyash だけ


def paypay_allowed(amount: int) -> bool:
    """この金額の注文は、PayPay の最低額以上か（受付・接続は paypay_ready で別に見る）。"""
    return int(amount) >= PAYPAY_MIN


def pay_label() -> str:
    """いま使える支払い方法の名前（「PayPay・Kyash」「PayPay」「Kyash」）。パネル・規約・AI の説明で使う。"""
    names = [n for n, on in (("PayPay", PAYPAY_ON), ("Kyash", KYASH_ON)) if on]
    return "・".join(names) or "Kyash"

class DailyStore:
    """「その人が最後に無料を使った日」だけを持つ。ファイルは権限600。"""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, str] = {}
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self._data = {str(k): str(v) for k, v in raw.items()}
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._data, f)
        os.replace(tmp, self.path)

    def used_today(self, user_id: int) -> bool:
        with self._lock:
            return self._data.get(str(user_id)) == today()

    def take(self, user_id: int) -> bool:
        with self._lock:
            if self._data.get(str(user_id)) == today():
                return False
            self._data[str(user_id)] = today()
            self._save()
            return True

    def give_back(self, user_id: int) -> None:
        with self._lock:
            if self._data.get(str(user_id)) == today():
                del self._data[str(user_id)]
                self._save()

    def users_today(self) -> list[str]:
        with self._lock:
            return [u for u, d in self._data.items() if d == today()]


ADMIN_KINDS = ("admin_orders", "admin_users", "admin_server", "admin_info", "admin_prices", "admin_paypay", "admin_psp",
               "admin_vend", "admin_emergency", "admin_phanpara")   # 管理パネル（同じチャンネルにまとめて置く。足した種類は次の更新で自動で置かれる）
PANEL_KINDS = GAMES + ("ticket", "admin", "status", "shop", "record", "verify", "qa", "news", "console", "ai", "kuji", "psp", "psp2", "boku", "phanpara", "recruit", "invite",
                         "promo_mutual", "promo_paid", "promo_ticket", "intro", "market", "wanted", "vend", "xbot", "guide", "files", "muse") + ADMIN_KINDS   # "admin" は前の1枚（起動時に4枚へ置き換える）


class UserIndex:
    """お店の「利用者」（Discord ID から作った記号）→ Discord のユーザーID。管理者が注文を見たとき、だれの注文か分かるように。
    path が None なら覚えるだけ（保存しない）。ファイルは権限600。"""

    def __init__(self, path: str | None = None):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, int] = {}
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    self._data = {str(k): int(v) for k, v in raw.items() if str(v).isdigit()}
            except (OSError, ValueError):
                pass

    def put(self, owner: str, uid: int) -> None:
        with self._lock:
            if self._data.get(owner) == int(uid):
                return
            self._data[owner] = int(uid)
            if self.path:
                os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
                tmp = self.path + ".tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self._data, f)
                os.replace(tmp, self.path)

    def get(self, owner: str) -> int | None:
        with self._lock:
            return self._data.get(str(owner))


class PanelStore:
    """置いたパネル（キー → メッセージID・種類）。再起動のたびに最新の文章へ書き換えるために覚えておく。
    キーはチャンネルID（1チャンネル1枚）。管理パネルだけは「チャンネルID#種類」で、同じチャンネルに複数枚置ける。"""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, dict] = {}
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self._data = {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            pass

    @staticmethod
    def key_for(channel_id: int, kind: str) -> str:
        return f"{int(channel_id)}#{kind}" if kind in ADMIN_KINDS else str(int(channel_id))

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._data, f)
        os.replace(tmp, self.path)

    def get(self, key) -> dict | None:
        with self._lock:
            v = self._data.get(str(key))
            return dict(v) if v else None

    def put(self, key, message_id: int, game: str) -> None:
        with self._lock:
            self._data[str(key)] = {"message": int(message_id), "game": game}
            self._save()

    def drop(self, key) -> None:
        with self._lock:
            if self._data.pop(str(key), None) is not None:
                self._save()

    def entries(self) -> list[tuple[str, int, int, str]]:
        """(キー, チャンネルID, メッセージID, 種類)。"""
        with self._lock:
            out = []
            for k, v in self._data.items():
                cid = k.split("#", 1)[0]
                if str(v.get("game")) in PANEL_KINDS and cid.isdigit() and str(v.get("message", "")).isdigit():
                    out.append((k, int(cid), int(v["message"]), str(v["game"])))
            return out

    def all(self) -> list[tuple[int, int, str]]:
        return [(cid, mid, kind) for _k, cid, mid, kind in self.entries()]

    def stale(self) -> list[tuple[str, int, int, str]]:
        """もう使わない種類のパネル（例：管理チャンネルにあった遠隔操作）。消すために返す。"""
        with self._lock:
            out = []
            for k, v in self._data.items():
                cid = k.split("#", 1)[0]
                kind = str(v.get("game"))
                if kind not in PANEL_KINDS and kind != "admin" and cid.isdigit() and str(v.get("message", "")).isdigit():
                    out.append((k, int(cid), int(v["message"]), kind))
            return out


# ---------------------------------------------------------------- 注文内容の組み立て（ウェブの /run と同じ形）
def nyanko_body(items, subs, others, transfer="", confirm="", chars="", cat_settings=None, qty=None,
                events=None, events_pre_done=False) -> dict:
    """cat_settings：{表示番号: {base_level, plus_level, form, talents_all}}（ウェブの /run と同じ形）。
    qty：{アイテム: 個数}。個数を決めたアイテムは qty にだけ入れる（items は「MAXにする」アイテム）。"""
    qty = {k: int(v) for k, v in (qty or {}).items()}
    body = {"items": [x for x in items if x not in qty], "subs": list(subs), "others": list(others),
            "transfer": transfer.strip(), "confirm": confirm.strip(), "chars": chars.strip()}
    if qty:
        body["qty"] = {k: str(v) for k, v in qty.items()}
    if cat_settings:
        body["cat_settings"] = {str(k): dict(v) for k, v in cat_settings.items()}
    if events:   # イベステ（マップ番号。ウェブの /run と同じ形。前提の確認もお店の本体がする）
        body["events"] = [int(i) for i in events]
        body["events_pre_done"] = bool(events_pre_done)
    return body


def item_limit(name: str) -> int:
    import engine
    return int(engine.QUANTITY_ITEM_LIMITS.get(name, 999))


def nyanko_summary(items, qty: dict, subs, others, chars, events=()) -> str:
    """選んだ内容の一覧（お客さんに見せる）。"""
    rows = []
    for it in items:
        rows.append(f"・{it}：" + (f"**{qty[it]:,}**" if it in qty else f"MAX（{item_limit(it):,}）"))
    if subs:
        rows.append("・キャラ・ステージ：" + "、".join(subs))
    if others:
        rows.append("・そのほか：" + "、".join(others))
    if chars:
        rows.append(f"・キャラを個別に：{len(chars)}体")
    if events:
        names = [event_name(i) for i in list(events)[:8]]
        rows.append(f"・イベステ：{len(events)}マップ（" + "、".join(names) + ("…" if len(events) > 8 else "") + "）")
    return "\n".join(rows) or "（まだ何も選んでいません）"


def resolve_cats(text: str, catalog: list, parse_numbers) -> tuple[list[int], list[str]]:
    """「1-10, タンクネコ, 25」→ ([番号...], [見つからなかった名前...])。
    番号・範囲はお店と同じ parse_cat_numbers で読み、それ以外は名前（第1形態・ほかの形態のどれでも）で探す。
    名前は完全一致を優先し、無ければ部分一致がちょうど1体のときだけ採る（取り違えを防ぐ）。"""
    import re as _re
    import unicodedata as _ud
    nums: list[int] = []
    unknown: list[str] = []
    numeric: list[str] = []

    def norm(x):
        return _ud.normalize("NFKC", str(x or "")).strip().lower()
    for tok in [t for t in _re.split(r"[,、，\n;；・]+", str(text or "")) if t.strip()]:
        t = tok.strip()
        if _re.fullmatch(r"[0-9０-９\s~〜～ー−―‐–—-]+", t):
            numeric.append(t)
            continue
        key = norm(t)
        exact = [c["n"] for c in catalog if key == norm(c.get("name")) or key in [norm(a) for a in str(c.get("alt") or "").split("/")]]
        part = [c["n"] for c in catalog if key in norm(c.get("name")) or key in norm(c.get("alt"))]
        hit = exact[:1] or (part if len(part) == 1 else [])
        if hit:
            nums.append(int(hit[0]))
        else:
            unknown.append(t + ("（候補が多すぎます）" if len(part) > 1 else ""))
    if numeric:
        got, err = parse_numbers(", ".join(numeric))
        if err:
            unknown.append(err)
        nums += list(got or [])
    out = []
    for n in nums:
        if n not in out:
            out.append(n)
    return out, unknown


def tsum_body(mode: str, menus, login="", password="", qty=None) -> dict:
    menus = [m for m in menus if m in TSUM_MENUS]
    if "tsum_guest_create" in menus:
        menus, mode = ["tsum_guest_create"], "new"
    qty = {k: v for k, v in (qty or {}).items() if k in menus}
    return {"tsum": {"mode": mode, "login": login.strip(), "password": password, "menus": menus, "qty": qty}}


def tsum_value_menus(menus) -> list[str]:
    """数量の入力が要るメニュー（メダル指定など）。範囲はお店の tsum_service.value_limits と同じ。"""
    import tsum_service
    return [m for m in menus if m in TSUM_MENUS and tsum_service.value_limits(m)]


TSUM_CLASH = (("tsum_coin", "tsum_coin_max"), ("tsum_medal", "tsum_medal_max"))   # 同じ値を2通りに決めるので、どちらか1つ


def tsum_clash(menus) -> str:
    """一緒に選べない組み合わせ（指定とMAX）があればエラー文。両方だと後のMAXが勝ち、料金も2件分になるため。"""
    import tsum_service
    for a, b in TSUM_CLASH:
        if a in menus and b in menus:
            return f"「{tsum_service.menu_label(a)}」と「{tsum_service.menu_label(b)}」は、どちらか1つだけ選んでください。"
    return ""


def parse_value(raw: str, low: int, high: int) -> tuple[int | None, str]:
    """「１,０００万」は読まない（漢数字の単位は不可）。全角数字・カンマ・空白はよい。戻り値 (数, エラー文)。"""
    import unicodedata
    t = unicodedata.normalize("NFKC", str(raw or "")).replace(",", "").replace(" ", "").strip()
    if not t.isdigit() or len(t) > 12:
        return None, f"{low:,}〜{high:,} の数字で入れてください。"
    n = int(t)
    if not low <= n <= high:
        return None, f"{low:,}〜{high:,} の範囲で入れてください。"
    return n, ""


def kyash_link_ok(raw: str) -> bool:
    """お店が受け取れる Kyash の「送金リンク」（https://kyash.me/payments/…）か。請求リンク・プロフィールの URL などは不可。"""
    import kyash_gateway
    return kyash_gateway.normalize_link(str(raw or "")) is not None


def puni_body(menus, login="", password="", laps: dict | None = None) -> dict:
    """laps：周回のメニュー → (ステージID, 周数または時間)。"""
    menus = [m for m in menus if m in PUNI_MENUS]
    solo = [m for m in menus if m in PUNI_SOLO_QTY]
    if solo:
        return {"puni": {"mode": "new", "login": "", "password": "", "menus": [solo[0]],
                         "qty": {solo[0]: PUNI_SOLO_QTY[solo[0]]}, "stages": {}}}
    qty, stages = {}, {}
    for m, (stage, n) in (laps or {}).items():
        if m in menus:
            stages[m], qty[m] = int(stage), int(n)
    return {"puni": {"mode": "email", "login": login.strip(), "password": password, "menus": menus,
                     "qty": qty, "stages": stages}}


def puni_lap_menu(menus) -> tuple[str | None, str]:
    """周回のメニュー（自動周回・回し放題）を1つだけ取り出す。2つ選んでいたらエラー文。"""
    laps = [m for m in menus if m in PUNI_LAP_MENUS]
    if len(laps) > 1:
        return None, "「自動周回」と「回し放題」は、1つの注文でどちらか1つだけ選んでください。"
    return (laps[0] if laps else None), ""


def parse_stage(raw: str) -> tuple[int | None, str]:
    """ステージID（7〜8桁の数字。全角・空白はよい）。"""
    import puni_service
    v, err = parse_value(raw, puni_service.STAGE_ID_MIN, puni_service.STAGE_ID_MAX)
    if v is not None and len(set(str(v))) == 1:   # 11111111 など同じ数字だけ＝ためしに入れた値（2026-12-08 に失敗が続いた）
        return None, "同じ数字が並んでいます。ゲーム内や攻略サイトで、遊びたいステージのIDを調べて入れてください。"
    return v, err


def puni_needs_login(menus) -> bool:
    return not any(m in PUNI_SOLO_QTY for m in menus)


def tsum_needs_login(mode: str, menus) -> bool:
    return mode != "new" and "tsum_guest_create" not in menus


def with_coupon(body: dict, code: str) -> dict:
    b = dict(body)
    b["coupon"] = code     # /run はトップレベルの coupon を読む（にゃんこ・ツムツム・ぷにぷに共通）
    return b


# ---------------------------------------------------------------- お店の本体を呼ぶ
@dataclass
class Quote:
    ok: bool
    amount: int = 0          # 合計（円）
    order: str = ""          # 作られた未払い注文のID
    job: str = ""            # すでに実行に入った場合（ふつうは起きない）
    error: str = ""
    prepaid: bool = False    # 前に払って実行できなかった注文の支払いを、今回に充てた（order はその注文。払い直しは不要）
    credit: dict | None = None   # 充てるかどうかをお客さんに聞く必要がある（{"paid": 前に払った額, "amount": 今回の額}）


class Free:
    def __init__(self, app_module, store: DailyStore, owners=(), users: UserIndex | None = None):
        self.A = app_module
        self.shop = Shop(app_module)     # 利用者の同一性・セッションの作り方はお店の Discord と共通
        self.store = store
        self.owners = set(owners)
        self.users = users or UserIndex()
        self._job_order: dict[str, str] = {}   # ジョブ → 注文。失敗すると、お店は注文からジョブの番号を消すので、始めた時に控える

    def remember(self, user_id: int) -> None:
        self.users.put(self.shop.owner_of(user_id), user_id)

    # ---- 注文を見る・やり直す（同じプロセスなので、お店の注文の一覧を直接読む）
    def _public(self, oid: str, o: dict) -> dict:
        lc = str(o.get("link_code") or "")
        return {"order": oid, "state": o.get("state"), "amount": int(o.get("amount") or 0), "created": float(o.get("created") or 0),
                "summary": str(o.get("summary") or ""), "diag": str(o.get("diag") or ""), "retry": bool(o.get("retry")),
                "coupon_issued": o.get("coupon_issued"), "job_id": o.get("job_id"), "result": o.get("result"),
                "pay": "Kyash" if lc.startswith("ky:") else ("PayPay" if lc else ""), "product": (o.get("product") or {}).get("type"),
                "runnable": o.get("state") == "paid" and o.get("arguments") is not None,
                "user": self.users.get(o.get("owner", "")), "shop": (o.get("job") or {}).get("mode"),
                "vp": str(o.get("vp") or ""), "vp_markup": int(o.get("vp_markup") or 0),
                "pp_account": str(o.get("pp_account") or "")}   # ①買い切り直結（持ち主の PayPay に払う注文）   # VEGA Pro の提携サーバー（無ければ空）

    def order(self, oid: str) -> dict | None:
        with self.A._orders_lock:
            o = self.A._orders.get(oid)
            return self._public(oid, dict(o)) if o else None

    def order_of_job(self, job_id: str) -> dict | None:
        with self.A._orders_lock:
            hit = next(((k, dict(v)) for k, v in self.A._orders.items() if v.get("job_id") == job_id), None)
        if hit:
            self._job_order[job_id] = hit[0]
            return self._public(*hit)
        oid = self._job_order.get(job_id)   # 失敗して注文からジョブの番号が消えた後でも、控えから探す
        return self.order(oid) if oid else None

    def _track(self, job_id: str) -> None:
        if job_id:
            self.order_of_job(job_id)

    def recent_orders(self, user_id: int | None = None, limit: int = 10) -> list[dict]:
        """新しい順。user_id を渡すとその人の注文だけ（自分で消したもの・期限切れは除く）。"""
        owner = self.shop.owner_of(user_id) if user_id is not None else None
        with self.A._orders_lock:
            rows = [(k, dict(v)) for k, v in self.A._orders.items()
                    if (owner is None or v.get("owner") == owner) and not v.get("hidden_by_owner")]
        rows.sort(key=lambda kv: -float(kv[1].get("created") or 0))
        return [self._public(k, v) for k, v in rows[:limit]]

    def retry(self, user_id: int, oid: str) -> tuple[str, str, str, dict]:
        """支払い済み（または無料）でまだ実行していない・前回止まった注文を、払い直さずにもう一度実行する（ウェブと同じ）。"""
        return self.pay(user_id, oid, "")

    def unlimited(self, user_id: int) -> bool:
        return user_id in self.owners

    # 金額を、お店と同じ計算式で直接出す（注文は作らない）。/run を2回呼ぶと「実行中」で弾かれるため。
    def price(self, body: dict) -> int | None:
        try:
            if "tsum" in body:
                t = body["tsum"]
                return int(compute_tsum_amount(t.get("menus") or [], t.get("qty") or {})[0])
            if "puni" in body:
                p = body["puni"]
                return int(compute_puni_amount(p.get("menus") or [], p.get("qty") or {})[0])
            cat_nums, _err = self.A.parse_cat_numbers(str(body.get("chars") or ""))
            raw = body.get("cat_settings") or {}
            settings = {int(k) - self.A.DB_OFFSET: v for k, v in raw.items()} or None   # /run と同じ（内部番号に直す）
            qty = {k: int(v) for k, v in (body.get("qty") or {}).items()}
            others = list(body.get("others") or []) + [f"{pricing.EV_PREFIX}{int(i)}" for i in body.get("events") or []]   # /run と同じく数える
            return int(compute_amount(body.get("items") or [], body.get("subs") or [], others,
                                      qty, cat_nums or [], False, False, settings)[0])
        except Exception:  # noqa: BLE001
            return None

    # 未払い注文を作って金額をもらう（Kyash 支払い＝第2段で使う。検査もここで通る）。
    def quote(self, user_id: int, body: dict) -> Quote:
        self.remember(user_id)
        s, d, _ = self.shop._call(user_id, "post", "/run", body)
        if s == 409 and d.get("code") == "credit_confirm":   # 前の支払いを充てるか、聞いてから（use_credit を付けて呼び直す）
            return Quote(False, error=str(d.get("error") or ""),
                         credit={"paid": int(d.get("paid_amount") or 0), "amount": int(d.get("amount") or 0)})
        if s != 200:
            return Quote(False, error=str(d.get("error") or "注文を受け付けられませんでした。"))
        if d.get("job"):                 # 何らかの理由ですでに実行に入った
            return Quote(True, job=str(d["job"]))
        if d.get("order") is not None:
            return Quote(True, amount=int(d.get("amount") or 0), order=str(d["order"]), prepaid=bool(d.get("prepaid")))
        return Quote(False, error="金額を計算できませんでした。")

    def forget(self, user_id: int, order: str) -> None:
        if order:
            self.shop._call(user_id, "post", f"/api/orders/{order}/forget")

    def free_eligible(self, user_id: int, amount: int) -> bool:
        if self.unlimited(user_id):     # 管理者：金額・回数に関係なく、いつでも無料
            return True
        return FREE_MAX > 0 and amount <= FREE_MAX and not self.store.used_today(user_id)

    # 無料で実行する：1日の1回を使う → 無料クーポンを発行して実行（/run は1回だけ）。
    def run_free(self, user_id: int, body: dict) -> tuple[str | None, str]:
        limited = not self.unlimited(user_id)
        if limited and not self.store.take(user_id):
            return None, "今日の無料はもう使いました。日本時間の0時を過ぎたら、また使えます。"
        try:
            code = paypay_gateway.coupon_issue_free(FREE_COUPON_DAYS, note="discord-free")
        except Exception:  # noqa: BLE001
            if limited:
                self.store.give_back(user_id)
            return None, "無料クーポンを発行できませんでした。少し待ってからお試しください。"
        q = self.quote(user_id, with_coupon(body, code))
        if q.credit:      # 払って実行できなかった注文がある（金額がちがう）→ 無料の実行には充てない（その注文はそのまま残す）
            q = self.quote(user_id, {**with_coupon(body, code), "use_credit": False})
        if q.ok and q.prepaid and not q.job:   # 同じ金額の、払って実行できなかった注文に充てられた（中身は今回の内容に入れ替え済み）→ それを始める
            kind, job, _msg, _data = self.pay(user_id, q.order, "")
            if kind == "done" and job:
                if limited:
                    self.store.give_back(user_id)   # 無料の1回は使っていない
                try:
                    paypay_gateway.coupon_revoke(code)
                except Exception:  # noqa: BLE001
                    pass
                return job, ""
        if q.ok and q.job:
            self._track(q.job)
            return q.job, ""
        with self.A._orders_lock:   # 開始に失敗して「支払い済み・再実行可」で残った0円の注文は閉じる
            for o in self.A._orders.values():   # （無料の回数を返すので、残すと1日に2回無料で実行できてしまう）
                if o.get("coupon") == code and o.get("state") in ("unpaid", "paid"):
                    o.update(state="dead", arguments=None, retry=False, diag="無料の開始に失敗（もう一度パネルから注文してください）")
        if limited:
            self.store.give_back(user_id)      # 実行に入れなかった回は数えない
        try:
            paypay_gateway.coupon_revoke(code)
        except Exception:  # noqa: BLE001
            pass
        return None, q.error or "実行を開始できませんでした。"

    def status(self, user_id: int, job_id: str) -> dict | None:
        s, d, _ = self.shop._call(user_id, "get", f"/status/{job_id}")
        return d if s == 200 else None

    # ---- Kyash 支払い（100円超・2回目以降）
    def kyash_ready(self) -> bool:
        global KYASH_ON
        try:
            KYASH_ON = bool(self.A.payments.available().get("kyash"))
        except Exception:  # noqa: BLE001
            KYASH_ON = False
        return KYASH_ON

    def paypay_ready(self) -> bool:
        """PayPay（請求リンク方式）で受け付けられるか：管理パネルで受付オン・Mac で接続済み。"""
        global PAYPAY_ON
        try:
            P = self.A.payments
            PAYPAY_ON = bool(P.paypay_billing() and P.available().get("paypay"))
        except Exception:  # noqa: BLE001
            PAYPAY_ON = False
        return PAYPAY_ON

    def pay_ready(self) -> bool:
        pp, ky = self.paypay_ready(), self.kyash_ready()   # 両方見る（パネルの文に使う PAYPAY_ON・KYASH_ON を新しくする）
        return pp or ky

    def billing_link(self, user_id: int, order: str) -> tuple[str, str]:
        """この注文の金額ぶんの PayPay 請求リンクを作る。戻り値 (リンク, エラーの文)。"""
        self.remember(user_id)
        if PAYPAY_MIN > 0 and not (self.order(order) or {}).get("pp_account"):   # 最低額は、お店が受け取る注文だけ（直結は持ち主の口座）
            o = self.my_order(user_id, order)
            if o is not None and int(o.get("amount") or 0) < PAYPAY_MIN:
                return "", f"PayPay でのお支払いは {PAYPAY_MIN:,}円以上のご注文からです。"
        s, d, _ = self.shop._call(user_id, "post", f"/api/orders/{order}/billing")
        if s == 200 and d.get("link"):
            return str(d["link"]), ""
        return "", str(d.get("error") or "PayPay の請求リンクを作れませんでした。")

    def pay_billing(self, user_id: int, order: str, txn: str) -> tuple[str, str, str, dict]:
        """PayPay の取引番号で入金を照合する（お店の取引履歴を Mac から読む）。戻り値は pay と同じ。"""
        self.remember(user_id)
        s, d, _ = self.shop._call(user_id, "post", f"/api/orders/{order}/pay", {"order_no": str(txn or "").strip()[:80]})
        data = dict(d or {})
        if s == 200:
            self._track(str(data.get("job") or ""))
            return "done", str(data.get("job") or ""), "", data
        msg = str(data.get("error") or "入金を確認できませんでした。").split("（履歴", 1)[0]   # 中の項目名はお客さんに見せない
        return "error", "", msg, data

    def pay(self, user_id: int, order: str, link: str) -> tuple[str, str, str, dict]:
        """Kyash の送金リンクで支払う。戻り値 (kind, job, message, data)。kind: done/waiting/error。
        代行は data に job、チケット・支援・ソースは data に result（クーポンコード・ダウンロード可）が入る。"""
        self.remember(user_id)
        r = self.shop.submit_link(user_id, order, link)
        data = dict(r.data or {})
        if r.kind == "done":
            self._track(str(data.get("job") or ""))
            return "done", str(data.get("job") or ""), "", data
        if r.kind == "waiting":
            return "waiting", "", r.message or "入金を確認しています。", data
        return "error", "", r.message or "お支払いを確認できませんでした。", data

    def cat_catalog(self) -> list:
        """キャラ名の一覧（お店の /api/cats。まだなら裏で取りに行き、空を返す）。"""
        s, d, _ = self.shop._call(0, "get", "/api/cats")
        return list(d.get("items") or []) if s == 200 and d.get("state") == "ready" else []

    def my_order(self, user_id: int, order_id: str) -> dict | None:
        s, d, _ = self.shop._call(user_id, "get", "/api/orders/mine")
        if s != 200:
            return None
        return next((o for o in d.get("orders", []) if o.get("order") == order_id), None)

    def stop_job(self, user_id: int, job_id: str) -> str:
        """ぷにぷにの周回を途中で終わらせる（いまの1周が終わったところで正常に終了）。戻り値はエラーの文（成功は空）。"""
        s, d, _ = self.shop._call(user_id, "post", f"/api/jobs/{job_id}/stop")
        return "" if s == 200 else str(d.get("error") or "終了できませんでした。")

    def send_captcha(self, user_id: int, job_id: str, captcha_id: str, text: str) -> str:
        s, d, _ = self.shop._call(user_id, "post", f"/api/jobs/{job_id}/captcha", {"id": captcha_id, "text": text})
        return "" if s == 200 else str(d.get("error") or "送れませんでした。")


# ---------------------------------------------------------------- 結果の文章
COUPON_HOWTO = "使い方：注文の支払い画面で「🎟 クーポンを使う」を押すと、持っているクーポンから選べます（「👤 マイページ」でも見られます）。"
PRODUCT_LABELS = {"ticket_once": "1回チケット", "ticket_period": "期間チケット", "support": "支援BOXのお礼（30%引き）"}


def result_text(st: dict) -> str:
    parts: list[str] = []
    res = st.get("result") or {}
    if isinstance(res, dict) and res.get("product") == "kuji":   # TNくじ
        from . import kuji
        parts.append(kuji.result_line(res))
    elif isinstance(res, dict) and res.get("coupon"):          # チケット・支援BOX：クーポンコード
        if res.get("unlimited"):
            until = "無制限"
        else:
            until = datetime.datetime.fromtimestamp(int(res.get("expires") or 0), JST).strftime("%Y-%m-%d") + " まで"
        parts.append(f"**{PRODUCT_LABELS.get(res.get('product'), 'クーポン')}**\nコード：`{res['coupon']}`（{until}）\n"
                     + COUPON_HOWTO)
    if isinstance(res, dict) and res.get("product") == "ai":
        from . import aichat
        parts.append(aichat.result_line(res))
    if isinstance(res, dict) and res.get("product") == "psp":
        from . import psp as _psp
        parts.append(_psp.result_line(res))
    if isinstance(res, dict) and res.get("product") == "psp2":
        from . import psp2 as _psp2
        parts.append(_psp2.result_line(res))
    if isinstance(res, dict) and res.get("product") == "boku":
        from . import boku as _boku
        parts.append(_boku.result_line(res))
    if isinstance(res, dict) and res.get("product") == "source":
        parts.append("📦 **ソースコード**：下の「📦 ダウンロード」から受け取れます（あなたにしか見えません）。")
    if isinstance(res, dict):
        if res.get("transfer"):
            parts.append(f"**引継ぎコード**：`{res['transfer']}`\n**暗証番号**：`{res.get('confirm') or ''}`")
        acc = res.get("puni_account")
        if acc:
            rows = acc if isinstance(acc, list) else [acc]
            for i, a in enumerate(rows, 1):
                if isinstance(a, dict):
                    parts.append(f"**アカウント{i}**\n" + "\n".join(f"{k}：`{v}`" for k, v in a.items() if v not in (None, "")))
                else:
                    parts.append(f"**アカウント{i}**：`{a}`")
    for key in ("tsum", "puni"):
        info = st.get(key) or {}
        lines = info.get("lines") if isinstance(info, dict) else None
        if lines:
            parts.append("**結果**\n" + "\n".join(f"・{x}" for x in list(lines)[:20]))
    return "\n\n".join(parts) or "完了しました（お渡しする情報はありません）。"


def coupon_line(o: dict | None) -> str:
    """完了した注文で発行された「次回10%引き」のクーポン（200円以上の購入。お店の本体が完了時に発行する）。"""
    code = (o or {}).get("coupon_issued")
    if not code:
        return ""
    return (f"\n\n🎟 **次回使える10%引きクーポン**：`{code}`\n"
            "（200円以上の注文で1回・30日。支払い画面の「🎟 クーポンを使う」で選べます）")


def has_delivery(st: dict) -> bool:
    res = st.get("result")
    return bool(isinstance(res, dict) and any(v for v in res.values()))



# ---------------------------------------------------------------- メニューの値段（プルダウンの小さい字・2026-12-07）
def _yen(n: int) -> str:
    return f"{int(n):,}円"


def menu_price(game: str, key: str) -> str:
    """プルダウンの各メニューの下に小さく出す値段。値段は pricing.PRICES（管理パネルの料金の変更も反映）から、
    注文の金額と同じ決まりで出す。割引・クーポンの前の値段（支払いの画面で最終の金額が出る）。分からなければ空。"""
    P = pricing.PRICES
    try:
        if game == "tsum":
            import tsum_service
            return _yen(P[tsum_service.MENUS[key]["price"]])
        if game == "puni":
            import re

            import puni_service
            pk = puni_service.MENUS[key]["price"]
            unit = re.search(r"（(.+?)）", pricing.PRICE_LABELS.get(pk, ""))
            return _yen(P[pk]) + (f"（{unit.group(1)}）" if unit else "")
        if game == "nyanko":
            tiers = pricing.engine.LEGEND_TIERS
            if key in tiers:                                    # レジェンドは段階ごとに1件分ずつ高くなる
                return _yen(tiers[key][1] * P["other"])
            if key in pricing.CRASH_ITEMS:
                return _yen(P["crash"])
            if key == pricing.RESTART_KEY:
                return _yen(P["restart"]) + "〜"
            return _yen(P["other"])                            # アイテム（個数は何個でも同じ）・ふつうの項目は1件分
    except (KeyError, AttributeError, TypeError, ValueError):
        return ""
    return ""



# ---------------------------------------------------------------- にゃんこのイベステ（イベントステージ・2026-12-07）
# ウェブ版と同じ一覧（pricing.EVENT_MAPS・436マップ・コラボは除く）。1マップ = 「その他」1件分。前提（狂乱→大狂乱など）はお店の本体が確かめる。
EVENT_PAGE = 25
EVENT_MAX = 400          # /run と同じ（1回の注文で）
EVENT_PRESETS = {        # よく使う絞り込み（名前に入っている言葉）
    "狂乱": "狂乱の", "大狂乱": "大狂乱", "開眼": "開眼", "絶・〇〇": "絶・", "降臨": "降臨",
    "曜日・経験値": "曜日|曜ステージ|経験値|土日|にゃんチケ", "キャラ付き": "@drops", "前提あり": "@reqs",
}


def event_maps() -> list[dict]:
    return list(pricing.EVENT_MAPS)


def event_name(i) -> str:
    m = pricing.EVENT_BY_ID.get(int(i))
    return m["name"] if m else f"マップ{i}"


def event_filter(query: str = "") -> list[dict]:
    """名前で絞り込む（「|」でどれか・@drops＝キャラ付き・@reqs＝前提あり）。空なら全部（番号の順）。"""
    import unicodedata
    q = unicodedata.normalize("NFKC", str(query or "")).strip()
    maps = event_maps()
    if not q:
        return maps
    if q == "@drops":
        return [m for m in maps if m.get("drops")]
    if q == "@reqs":
        return [m for m in maps if m.get("reqs")]
    if q == "狂乱の":
        return [m for m in maps if "狂乱の" in m["name"] and "大狂乱" not in m["name"]]
    words = [w for w in q.split("|") if w]
    return [m for m in maps if any(w in unicodedata.normalize("NFKC", m["name"]) for w in words)]


def event_option_desc(m: dict) -> str:
    """プルダウンの小さい字：値段・冠・キャラ付き・前提。"""
    parts = [f"{pricing.PRICES['other']:,}円"]
    if int(m.get("stars") or 1) > 1:
        parts.append(f"冠{m['stars']}")
    if m.get("drops"):
        parts.append("キャラ付き")
    reqs = m.get("reqs") or []
    if reqs:
        parts.append("前提：" + ("狂乱9種すべて" if len(reqs) > 3 else "・".join(event_name(r) for r in reqs)))
    return "・".join(parts)[:100]


def event_missing(selected) -> list[tuple[int, list[int]]]:
    """前提が足りないもの：[(マップ, 足りない前提)]（いっしょに選んでいないもの）。"""
    sel = set(int(i) for i in selected)
    out = []
    for i in selected:
        miss = [r for r in (pricing.EVENT_BY_ID.get(int(i), {}).get("reqs") or []) if r not in sel]
        if miss:
            out.append((int(i), miss))
    return out
