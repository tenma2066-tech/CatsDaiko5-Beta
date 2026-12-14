"""🌀 ファンパレ（呪術廻戦 ファントムパレード）代行：注文・連携情報の預かり・表示の文。

実行は discord_free/phanpara_engine.py（クライアント本体は
discord_free/phanpara_client/。ApiKey・EnvironmentData・マスタキャッシュ・
注文ごとのトークンはリポジトリ外 ~/catsdaiko-host/phanpara/ に置く）。

- メニューは5つ：廻珠回収フルセット／夢幻廻楼全踏破／ストーリー全クリア／
  強敵邂逅（いずれもデータ連携ID＋パスワードをお預かりする型）と、
  石垢在庫販売（廻珠約71,000級。毎日生産して在庫に積み、入金確認で即納品する型。
  2026-12-14 オーナー指示で受注生産から在庫販売へ変更。既存の支払い済み
  初期垢注文は従来どおり実行／再開できる）。
- 料金は pricing.PRICES の phanpara_* キー（管理パネルの料金変更＝price_set で
  設定する）。コードには金額を書かない。未設定（0円）の間は
  /api/phanpara/order が注文を断る（price_unset）。
- 自動実行は PHANPARA_LIVE=1 のときだけ（橋渡し側でも同じゲート）。オフの間は
  「受付済み・オーナー作業待ち」として管理者に届く。
- データ連携ID・パスワードと、返却／納品用の連携情報は注文台帳（app.py）には
  入れない。AES-GCM で暗号化して別ファイルに保存し、管理者だけが見られる。
  鍵はデータ用フォルダの phanpara.key（権限600・リポジトリ外）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

# データ連携ID（実測は英数字14文字。仕様が変わっても弾きすぎないよう緩めに見る）
TRANSFER_ID_RE = re.compile(r"^[A-Za-z0-9]{6,32}$")
PASSWORD_RE = re.compile(r"^\S{4,32}$")          # データ連携パスワード

# メニュー：key → (プルダウンの表示, 短い名前（注文の要約用）, 説明)。注文は1件につき1メニュー。
MENU_ORDER = ("full", "tower", "story", "bosses", "initial")
MENUS = {
    "full": ("💎 廻珠回収フルセット", "廻珠回収フルセット",
             "ストーリー＋外伝＋夢幻廻楼90階・異相20階・秘境＋スペシャル＋強敵邂逅（到達分）＋ミッション回収まで全部やります（実測で残高71,000級）"),
    "tower": ("🗼 夢幻廻楼全踏破", "夢幻廻楼全踏破",
              "夢幻廻楼の通常90階＋異相20階＋秘境を踏破します（夢幻廻楼が解放済みのアカウント向け）"),
    "story": ("📖 ストーリー全クリア", "ストーリー全クリア",
              "メインクエスト全353話＋外伝をクリアします"),
    "bosses": ("👹 強敵邂逅", "強敵邂逅",
               "強敵邂逅を進めます。挑戦ストック（週+4・上限20）の範囲内での実行になるため、残りは翌週以降の再注文になる場合があります"),
    "initial": ("🆕 石垢（廻珠約71,000級・在庫販売）", "石垢在庫販売",
                "廻珠回収済みの石垢を在庫からすぐお渡しします（残高は在庫一覧で選べます）。毎日補充しますが、売り切れ時は補充までお待ちください。強敵邂逅の初回分は挑戦ストック（週+4）律速、パネル／ログインボーナス分（約6,640）は約3週間の時間律速のため含まれません"),
}

# お預かり型（注文時にデータ連携ID＋パスワードが要る）メニュー
CUSTODY_MENUS = ("full", "tower", "story", "bosses")


def price_key(menu: str) -> str:
    return "phanpara_" + menu


def live_on() -> bool:
    """実通信ゲート（既定オフ。オフの間の注文はオーナー作業待ちになる）。"""
    return os.environ.get("PHANPARA_LIVE", "") == "1"


def price_of(menu: str) -> int:
    import pricing
    return int(pricing.PRICES.get(price_key(menu), 0) or 0)


def menu_label(menu: str) -> str:
    return MENUS.get(menu, ("ファンパレ代行", "", ""))[0]


def menu_short(menu: str) -> str:
    return MENUS.get(menu, ("", "ファンパレ代行", ""))[1]


def menu_option(menu: str) -> tuple[str, str]:
    """プルダウン1行分：(値段つきラベル, 説明)。値段は pricing.PRICES から。"""
    label, _short, desc = MENUS[menu]
    price = price_of(menu)
    suffix = f"{price:,}円" if price > 0 else "料金未設定"
    return f"{label}（{suffix}）", desc


def check_order(menu: str, transfer_id: str = "", password: str = "") -> str:
    """注文の中身を確かめる。問題があれば理由、なければ ""。
    料金の未設定は /api/phanpara/order 側でも断る。"""
    if menu not in MENUS:
        return "メニューを選んでください。"
    if menu in CUSTODY_MENUS:
        if not TRANSFER_ID_RE.match(str(transfer_id or "").strip()):
            return ("データ連携IDを確認してください。ゲーム内の「データ連携」で"
                    "発行したIDをそのまま入れてください。")
        if not PASSWORD_RE.match(str(password or "").strip()):
            return ("データ連携パスワードを確認してください。データ連携で決めた"
                    "パスワードを入れてください。")
    return ""


# ---------------------------------------------------------------- 連携情報・結果の預かり（暗号化・リポジトリ外）
class CredStore:
    """注文の参照（ref）→ 連携情報・結果。AES-GCM で暗号化して保存。鍵はデータ用フォルダ。
    path が None なら覚えるだけ（テスト用）。結果（outcome）には返却／納品用の
    連携ID・パスワードが入る。"""

    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.RLock()
        self._aes = None
        self._d: dict = {}
        if path:
            self._aes = self._load_key(path)
            self._load()

    def _load_key(self, path: str):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        keyfile = os.path.join(os.path.dirname(path) or ".", "phanpara.key")
        os.makedirs(os.path.dirname(keyfile) or ".", exist_ok=True)
        try:
            with open(keyfile, "rb") as f:
                key = f.read()
            if len(key) != 32:
                raise ValueError("phanpara.key の長さが正しくありません（壊れている可能性。上書きしません）")
        except FileNotFoundError:   # 無いときだけ作る。読めないときは上書きしない
            key = AESGCM.generate_key(bit_length=256)
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
        return AESGCM(key)

    def _enc(self, obj: dict) -> str:
        n = secrets.token_bytes(12)
        c = self._aes.encrypt(n, json.dumps(obj).encode("utf-8"), b"phanpara")
        return base64.b64encode(n + c).decode("ascii")

    def _dec(self, blob: str) -> dict:
        raw = base64.b64decode(blob)
        return json.loads(self._aes.decrypt(raw[:12], raw[12:], b"phanpara").decode("utf-8"))

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self._d = data if isinstance(data, dict) else {}
            if not isinstance(data, dict):
                raise ValueError("預かりファイルの形が正しくありません")
        except FileNotFoundError:
            self._d = {}
        except (OSError, ValueError):
            # 読めなかった預かりを、空で上書きして消してしまわないように控えを残す
            self._d = {}
            try:
                with open(self.path, "rb") as f:
                    raw = f.read()
                with open(self.path + ".corrupt", "wb") as f:
                    f.write(raw)
            except OSError:
                pass

    def _save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._d, f)
        os.replace(tmp, self.path)

    def put(self, ref: str, uid: int, menu: str, transfer_id: str = "",
            password: str = "", *, kind: str = "order", stock_date: str = "",
            stock_item: str = "") -> None:
        # kind: order（お客さんの注文）／stock（石垢の在庫生産ジョブ）／
        # stock_sale（石垢在庫の購入。エンジンは回さず在庫を渡す）
        with self._lock:
            obj = {"uid": int(uid), "menu": menu, "kind": kind,
                   "stock_date": stock_date, "stock_item": stock_item,
                   "transfer_id": str(transfer_id or ""),
                   "password": str(password or ""),
                   "at": time.time(), "paid": False, "order": "",
                   "outcome": None, "progress": None}
            self._d[ref] = self._enc(obj) if self._aes else obj
            self._save()

    def get(self, ref: str) -> dict | None:
        with self._lock:
            v = self._d.get(ref)
        if v is None:
            return None
        try:
            return self._dec(v) if self._aes and isinstance(v, str) else dict(v)
        except Exception:  # noqa: BLE001
            return None

    def count(self) -> int:
        """作業待ちの件数（入金を確認した分）。"""
        with self._lock:
            refs = list(self._d)
        return sum(1 for r in refs
                   if (c := self.get(r) or {}).get("paid", False)
                   and c.get("kind", "order") == "order" and not c.get("outcome"))

    def mark_paid(self, ref: str, order: str = "") -> None:
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["paid"] = True
                if order:
                    c["order"] = str(order)
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def set_outcome(self, ref: str, outcome: dict) -> None:
        """実行の結果を控える（返却／納品用の連携情報も）。"""
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["outcome"] = dict(outcome)
                c["outcome_at"] = time.time()
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def set_progress(self, ref: str, progress: dict) -> None:
        """作業途中の経過を控える（実行済みフラグ・残高・廻珠消費など）。
        outcome とは別に持つ：ボットが再起動しても、ここから再開できる。"""
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["progress"] = dict(progress)
                c["progress_at"] = time.time()
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def get_progress(self, ref: str) -> dict | None:
        c = self.get(ref)
        p = (c or {}).get("progress")
        return dict(p) if p else None

    def pending_paid(self, *, include_stock: bool = False,
                     include_stock_sale: bool = False) -> list:
        """支払い済み・結果（outcome）なしの預かりを (ref, 預かり) で返す。

        石垢の在庫生産（kind=stock）は include_stock のときだけ含める。
        在庫購入（kind=stock_sale）はエンジン実行の対象ではないので含めない。"""
        out = []
        with self._lock:
            refs = list(self._d)
        for ref in refs:
            c = self.get(ref)
            if c is None or not c.get("paid") or c.get("outcome"):
                continue
            kind = c.get("kind", "order")
            if (kind == "stock_sale" and not include_stock_sale) or \
                    (kind == "stock" and not include_stock):
                continue
            out.append((ref, c))
        return out

    def pending_stock(self) -> list:
        """結果なしの石垢生産ジョブ（再起動後の再開・生産中カウント用）。"""
        return [(r, c) for r, c in self.pending_paid(include_stock=True)
                if c.get("kind") == "stock"]

    def active_any(self, transfer_id: str) -> bool:
        """そのデータ連携IDのお預かり型代行が進行中（支払い済み・結果なし）か。
        同じアカウントを2つのジョブが同時に引き継ぐとセッションが競合するため、
        新しい注文を作る前に確かめる（二重注文の防止）。"""
        if not transfer_id:
            return False
        with self._lock:
            refs = list(self._d)
        for ref in refs:
            c = self.get(ref)
            if (c is not None and c.get("menu") in CUSTODY_MENUS
                    and c.get("paid") and not c.get("outcome")
                    and c.get("transfer_id") == transfer_id):
                return True
        return False

    def purge_unpaid(self, now: float | None = None) -> int:
        """払われなかった注文の連携情報を消す。入金を確認していないまま UNPAID_KEEP を過ぎたものだけ。"""
        now = time.time() if now is None else now
        n = 0
        with self._lock:
            for ref in list(self._d):
                c = self.get(ref)
                if c is not None and not c.get("paid") and now - float(c.get("at") or now) > UNPAID_KEEP:
                    del self._d[ref]
                    n += 1
            if n:
                self._save()
        return n

    def purge_done(self, now: float | None = None) -> int:
        """結果を渡し終わった預かりを消す（結果が出てから DONE_KEEP を過ぎたもの）。"""
        now = time.time() if now is None else now
        n = 0
        with self._lock:
            for ref in list(self._d):
                c = self.get(ref)
                if c is not None and c.get("outcome") and now - float(c.get("outcome_at") or now) > DONE_KEEP:
                    del self._d[ref]
                    n += 1
            if n:
                self._save()
        return n

    def forget(self, ref: str) -> None:
        with self._lock:
            if self._d.pop(ref, None) is not None:
                self._save()


UNPAID_KEEP = 8 * 86400     # 払われなかった注文の連携情報を残す長さ（支払いの確認待ちは最長7日）
DONE_KEEP = 30 * 86400      # 結果（返却／納品用の連携情報）を受け取り直せる長さ



# ---------------------------------------------------------------- 石垢の在庫（暗号化・リポジトリ外）
RESERVE_TTL = 30 * 60       # 選んでから支払わない在庫は、この時間で予約を解く
SOLD_KEEP = 30 * 86400      # 売れた石垢の連携情報を残す長さ（本人が受け取り直せる）
PREV_REFS = 5               # 予約が切れた注文の番号を覚えておく数（切れたあと入金確定したとき用）
JST = timezone(timedelta(hours=9))


def jst_date(now: float | None = None) -> str:
    """JST の日付（YYYY-MM-DD）。毎日生産の「今日の開始数」の区切り。"""
    return datetime.fromtimestamp(time.time() if now is None else now, JST).strftime("%Y-%m-%d")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def stock_config() -> dict:
    """石垢の毎日生産の設定（環境変数）。既定は安全オフ（daily_target=0）。

    本番想定: PHANPARA_STOCK_DAILY_TARGET=20 / PHANPARA_STOCK_TARGET=20 /
    PHANPARA_STOCK_CONCURRENCY=4（PHANPARA_LIVE=1・素材・料金設定も必要）。"""
    return {
        "daily_target": max(0, _env_int("PHANPARA_STOCK_DAILY_TARGET", 0)),
        "stock_target": max(0, _env_int("PHANPARA_STOCK_TARGET", 20)),
        "concurrency": max(1, _env_int("PHANPARA_STOCK_CONCURRENCY", 4)),
        "min_balance": max(0, _env_int("PHANPARA_STOCK_MIN_BALANCE", 65000)),
    }


def plan_production(*, available: int, reserved: int, producing: int,
                    running: int, daily_started: int, cfg: dict) -> int:
    """いま新しく始めてよい生産ジョブ数。

    在庫目標（available+reserved+生産中）・今日の開始上限（JST）・
    同時生産数の3つすべてに収まる分だけ。売れた分は同日上限まで補充され、
    翌日は在庫目標まで補充される。"""
    need = cfg["stock_target"] - (available + reserved + producing)
    daily_left = cfg["daily_target"] - daily_started
    slots = cfg["concurrency"] - running
    return max(0, min(need, daily_left, slots))


class StockStore:
    """石垢の在庫。1件＝{id, balance, transfer_id, password, state, ref, prev,
    uid, created_at, reserved_at, sold_at}。連携情報は AES-GCM で暗号化し、
    一覧・要約・ログには出さない（本人への納品と管理者の明示表示だけ）。

    state: available／reserved（選んで支払い待ち・30分で解放）／
    sold（売れた。SOLD_KEEP のあいだ残して本人が受け取り直せる）。
    あわせて生産の一時停止（paused）と日次開始数（daily）を永続化する。
    ファイルが壊れていたら控え（.corrupt）を残し、空で上書きしない
    （broken=True の間は書き込みを止める）。"""

    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.RLock()
        self._aes = None
        self.broken = False
        self._d: dict = {"items": {}, "paused": None, "daily": {}}
        if path:
            self._aes = CredStore._load_key(self, path)   # 同じ phanpara.key を使う
            self._load()

    def _enc(self, obj: dict) -> str:
        n = secrets.token_bytes(12)
        c = self._aes.encrypt(n, json.dumps(obj).encode("utf-8"), b"phanpara-stock")
        return base64.b64encode(n + c).decode("ascii")

    def _dec(self, blob: str) -> dict:
        raw = base64.b64decode(blob)
        return json.loads(self._aes.decrypt(raw[:12], raw[12:], b"phanpara-stock").decode("utf-8"))

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict) or not isinstance(raw.get("items"), dict):
                raise ValueError("在庫ファイルの形が正しくありません")
            self._d = {"items": raw["items"],
                       "paused": raw.get("paused") if isinstance(raw.get("paused"), dict) else None,
                       "daily": raw.get("daily") if isinstance(raw.get("daily"), dict) else {}}
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            # 読めなかった在庫を、空で上書きして消してしまわない（控えを残して止める）
            self.broken = True
            try:
                with open(self.path, "rb") as f:
                    rawb = f.read()
                with open(self.path + ".corrupt", "wb") as f:
                    f.write(rawb)
            except OSError:
                pass

    def _save(self) -> bool:
        if not self.path:
            return True
        if self.broken:
            return False   # 壊れた在庫を空で上書きしない
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._d, f)
        os.replace(tmp, self.path)
        return True

    def _read(self, v) -> dict | None:
        try:
            return self._dec(v) if self._aes and isinstance(v, str) else dict(v)
        except Exception:  # noqa: BLE001  読めない1件は触らず残す
            return None

    def _write(self, item: dict) -> None:
        self._d["items"][item["id"]] = self._enc(item) if self._aes else item

    def _all(self) -> list[dict]:
        out = []
        for v in self._d["items"].values():
            it = self._read(v)
            if it:
                out.append(it)
        return out

    def _release_stale(self, now: float) -> None:
        changed = False
        for k, v in list(self._d["items"].items()):
            it = self._read(v)
            if not it:
                continue   # 読めない在庫は消さない
            if it.get("state") == "reserved" and now - float(it.get("reserved_at") or 0) > RESERVE_TTL:
                it["prev"] = ([it.get("ref")] + list(it.get("prev") or []))[:PREV_REFS]
                it.update(state="available", ref="", uid=0, reserved_at=0)
                self._write(it)
                changed = True
            elif it.get("state") == "sold" and now - float(it.get("sold_at") or 0) > SOLD_KEEP:
                del self._d["items"][k]
                changed = True
        if changed:
            self._save()

    def add(self, balance: int, transfer_id: str, password: str,
            now: float | None = None) -> str | None:
        """生産完了した石垢を在庫へ。連携情報が欠けたら入れない。"""
        if not transfer_id or not password or self.broken:
            return None
        with self._lock:
            iid = secrets.token_hex(6)
            self._write({"id": iid, "balance": int(balance),
                         "transfer_id": str(transfer_id), "password": str(password),
                         "state": "available", "ref": "", "prev": [], "uid": 0,
                         "created_at": time.time() if now is None else now,
                         "reserved_at": 0, "sold_at": 0})
            return iid if self._save() else None

    def available(self, now: float | None = None) -> list[dict]:
        """買える在庫の一覧（残高だけ。連携情報は含めない）。残高の高い順。"""
        with self._lock:
            self._release_stale(time.time() if now is None else now)
            out = [{"id": it["id"], "balance": int(it.get("balance") or 0)}
                   for it in self._all() if it.get("state") == "available"]
            return sorted(out, key=lambda x: -x["balance"])

    def counts(self, now: float | None = None) -> dict:
        with self._lock:
            self._release_stale(time.time() if now is None else now)
            c = {"available": 0, "reserved": 0, "sold": 0}
            for it in self._all():
                if it.get("state") in c:
                    c[it["state"]] += 1
            return c

    def reserve(self, item_id: str, ref: str, uid: int = 0,
                now: float | None = None) -> dict | None:
        """選んだ1件を押さえる。取れたら表向きの情報（残高だけ）を返す。
        同じ人が前に押さえていた別の1件は在庫に戻す（全部を売り切れに見せない）。"""
        now = time.time() if now is None else now
        with self._lock:
            self._release_stale(now)
            v = self._d["items"].get(item_id)
            it = self._read(v) if v else None
            if not it or it.get("state") != "available" or self.broken:
                return None
            if uid:
                for o in self._all():
                    if (o.get("state") == "reserved" and int(o.get("uid") or 0) == int(uid)
                            and o["id"] != item_id):
                        o["prev"] = ([o.get("ref")] + list(o.get("prev") or []))[:PREV_REFS]
                        o.update(state="available", ref="", uid=0, reserved_at=0)
                        self._write(o)
            it.update(state="reserved", ref=ref, uid=int(uid or 0), reserved_at=now)
            self._write(it)
            if not self._save():
                return None
            return {"id": it["id"], "balance": int(it.get("balance") or 0)}

    def release(self, ref: str) -> None:
        """注文を作れなかったときなどに予約を解く。"""
        with self._lock:
            for it in self._all():
                if it.get("ref") == ref and it.get("state") == "reserved":
                    it["prev"] = ([ref] + list(it.get("prev") or []))[:PREV_REFS]
                    it.update(state="available", ref="", uid=0, reserved_at=0)
                    self._write(it)
                    self._save()
                    return

    def sell(self, ref: str, now: float | None = None) -> dict | None:
        """支払い済み：予約していた在庫を「売れた」にする（1回だけ成功・2回目は None）。
        予約が30分で切れたあと入金が確定した場合も、その垢がまだ在庫にあれば渡す
        （他の人に売れていたら None＝管理者対応）。戻り値は連携情報つき（本人用）。"""
        if not ref or self.broken:
            return None
        now = time.time() if now is None else now
        with self._lock:
            hit = next((it for it in self._all()
                        if it.get("ref") == ref and it.get("state") == "reserved"), None)
            if hit is None:
                hit = next((it for it in self._all()
                            if it.get("state") == "available" and ref in (it.get("prev") or [])), None)
            if hit is None:
                return None
            hit.update(state="sold", ref=ref, sold_at=now, prev=[])
            self._write(hit)
            if not self._save():
                return None
            return dict(hit)

    def sold_cred(self, ref: str, now: float | None = None) -> dict | None:
        """もう売れた石垢の連携情報（本人が受け取り直すとき用。注文 ref で引く）。"""
        if not ref:
            return None
        with self._lock:
            self._release_stale(time.time() if now is None else now)
            hit = next((it for it in self._all()
                        if it.get("ref") == ref and it.get("state") == "sold"), None)
            return dict(hit) if hit else None

    def has_ref(self, ref: str) -> bool:
        """その注文 ref の在庫（予約中・売れた・予約切れ）があるか。"""
        if not ref:
            return False
        with self._lock:
            return any(it.get("ref") == ref or ref in (it.get("prev") or [])
                       for it in self._all())

    # ---- 生産の一時停止（制限系・手動停止。自動では再開しない）
    def paused(self) -> dict | None:
        with self._lock:
            return dict(self._d["paused"]) if self._d.get("paused") else None

    def set_paused(self, reason: str, now: float | None = None) -> None:
        with self._lock:
            if not self._d.get("paused"):
                self._d["paused"] = {"reason": str(reason)[:200],
                                     "at": time.time() if now is None else now}
                self._save()

    def clear_paused(self) -> bool:
        with self._lock:
            if not self._d.get("paused"):
                return False
            self._d["paused"] = None
            self._save()
            return True

    # ---- 今日の生産開始数（JST）
    def daily_started(self, date: str | None = None) -> int:
        with self._lock:
            return int((self._d.get("daily") or {}).get(date or jst_date()) or 0)

    def note_started(self, date: str | None = None, n: int = 1) -> int:
        """生産開始を数える（開始した分だけ・再開は数えない）。今日の合計を返す。"""
        date = date or jst_date()
        with self._lock:
            daily = {k: v for k, v in (self._d.get("daily") or {}).items() if k >= date}
            daily[date] = int(daily.get(date) or 0) + int(n)
            self._d["daily"] = daily
            self._save()
            return daily[date]


def stock_summary_text(counts: dict, *, producing: int = 0, daily_started: int = 0,
                       cfg: dict | None = None, paused: dict | None = None,
                       broken: bool = False) -> str:
    """管理者向けの石垢在庫・生産の要約（連携情報は含めない）。"""
    cfg = cfg or stock_config()
    lines = [f"📦 **石垢在庫 {counts.get('available', 0)}件**"
             f"（予約中 {counts.get('reserved', 0)}件／生産中 {producing}件）",
             f"🏭 今日の生産開始 {daily_started}/{cfg['daily_target']}件"
             f"（在庫目標 {cfg['stock_target']}件・同時 {cfg['concurrency']}件まで）"]
    if broken:
        lines.append("🚨 **在庫ファイルが壊れています**（空で上書きしないよう止めています。控え .corrupt を確認してください）")
    if paused:
        lines.append(f"⏸ **生産は一時停止中**：{paused.get('reason') or ''}"
                     "（再開は管理パネル「▶️ 石垢生産を再開」から）")
    elif cfg["daily_target"] <= 0:
        lines.append("⏸ 毎日生産はオフです（PHANPARA_STOCK_DAILY_TARGET で有効化）")
    return "\n".join(lines)


# ---------------------------------------------------------------- 表示の文
def panel_text() -> str:
    return ("## 🌀 ファンパレ代行（呪術廻戦 ファントムパレード）\n"
            "下のメニューから選んでください。\n"
            "\n"
            "**メニュー**\n"
            "・**💎 廻珠回収フルセット**：ストーリー＋外伝＋夢幻廻楼90階・異相20階・秘境＋スペシャル＋強敵邂逅（到達分）＋ミッション回収まで全部（実測で残高71,000級）\n"
            "・**🗼 夢幻廻楼全踏破**：通常90階＋異相20階＋秘境（夢幻廻楼が解放済みのアカウント向け）\n"
            "・**📖 ストーリー全クリア**：メインクエスト全353話＋外伝\n"
            "・**👹 強敵邂逅**：挑戦ストック（週+4・上限20）の範囲内で実行します。残りは翌週以降の再注文になる場合があります\n"
            "・**🆕 石垢在庫販売（廻珠約71,000級）**：廻珠回収済みの石垢を在庫からすぐお渡しします（残高は在庫一覧で選べます）。毎日補充しますが、売り切れ時は補充までお待ちください。"
            "強敵邂逅の初回分は挑戦ストック（週+4）律速、パネル／ログインボーナス分（約6,640）は約3週間の時間律速のため含まれません\n"
            "\n"
            "**買い方**：メニューを選ぶ → （お預かり型はゲーム内の「データ連携」で発行したID＋パスワードを入れる／石垢は在庫一覧から残高を選ぶ）→ お支払い。石垢は入金確認ですぐお渡しします。"
            "連携情報は暗号化して預かり、管理者だけが扱います。終わったら新しいデータ連携ID＋パスワードでお返しします。\n"
            "-# ⚠️ 代行中は、ご本人はログインしないでください（連携が外れます）。サブ垢推奨。\n"
            "-# ⚠️ 規約の都合でBANの可能性があり、その場合の責任は負えません。")


def queued_text(menu: str) -> str:
    return (f"✅ お支払いを確認しました。**ファンパレ代行：{menu_label(menu)}** を受け付けました。\n"
            "順番に代行します。始まったら・終わったら、ここ（DM）でお知らせします。\n"
            "⚠️ 代行が終わるまで、ご本人はログインしないでください（連携が外れます）。")


def progress_text(menu: str, progress: dict | None = None) -> str:
    """作業中の進捗（DM用・短く）。progress は橋渡しからの payload。"""
    p = progress or {}
    phase = str(p.get("phase_label") or "作業")
    text = f"🔄 **ファンパレ代行：{menu_label(menu)}** を代行中です。いま「{phase}」"
    if p.get("balance") is not None:
        text += f"・廻珠残高 {int(p['balance']):,}"
    return text + "。終わったらまた連絡します。"


def done_text(menu: str, outcome: dict | None = None) -> str:
    o = outcome or {}
    head = f"✅ **ファンパレ代行：{menu_label(menu)}** が完了しました。ありがとうございました！\n"
    if o.get("balance") is not None:
        head += f"廻珠残高は **{int(o['balance']):,}** です"
        if o.get("start_balance") is not None:
            head += f"（開始時 {int(o['start_balance']):,}）"
        head += "。\n"
    spent = int(o.get("currency_spent") or 0)
    if spent:
        head += f"AP回復で廻珠を {spent:,} 消費しました（必要最小限に留めています）。\n"
    if o.get("return_transfer_id"):
        head += ("返却用のデータ連携ID＋パスワードは次のメッセージでお送りします。"
                 "タイトル画面の「データ連携」から取り戻してください。\n")
    head += "よければ下の「⭐ 感想を書く」から実績に感想をいただけると嬉しいです。"
    return head


def account_result_text(outcome: dict) -> str:
    """返却／納品用の連携情報（本人にだけ渡す）。"""
    lines = ["🎁 **データ連携ID＋パスワード**をお渡しします。",
             f"データ連携ID：`{outcome.get('return_transfer_id', '')}`",
             f"パスワード：`{outcome.get('return_password', '')}`"]
    if outcome.get("balance") is not None:
        lines.append(f"廻珠残高：{int(outcome['balance']):,}")
    lines.append("タイトル画面の「データ連携」からログインしてください。")
    lines.append("-# ⚠️ 受け取ったら、ご自分の端末でデータ連携を発行し直してください。規約の都合でBANの可能性があり、その場合の責任は負えません。")
    return "\n".join(lines)


def failed_text(outcome: dict | None = None) -> str:
    o = outcome or {}
    err = str(o.get("error") or "")
    if o.get("return_transfer_id"):
        return ("⚠️ 代行の途中で止まってしまいました。アカウントは次のメッセージの"
                "データ連携ID＋パスワードで取り戻せます。\n"
                "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")
    if "連携" in err or "Verify" in err or "verify" in err:
        return ("⚠️ データ連携の確認に失敗しました。ID・パスワードが合っているか、"
                "発行し直していないかご確認ください（アカウントは元のままです）。\n"
                "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")
    return ("⚠️ 代行でエラーが発生しました。\n"
            "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")


def result_line(res: dict) -> str:
    return ("🌀 **ファンパレ代行**を受け付けました。\n"
            "進み具合・結果は「🔄 自分の状況」から確認できます。")
