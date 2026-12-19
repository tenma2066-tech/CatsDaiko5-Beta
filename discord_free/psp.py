"""プロスピA 代行（パネル「🎌 プロスピ代行」）：注文・支払い・引き継ぎ情報の預かりまで。

いまは「受付の仕組み」だけ：お客さんが商品を選び、引き継ぎコード＋パスワードを入れて支払う → 管理者に「作業待ち」が届く。
実際にゲームを動かすエンジンは、別に用意した非公開のコード（~/catsdaiko-host/purosupi/・リポジトリ外）を、
動作確認が取れてから繋ぐ（PSP_ENGINE_ON）。それまではオーナーが自分のスマホで代行する（引き継ぎ情報は本人だけが見られる）。

- 引き継ぎコード・パスワードは、この場の注文台帳（app.py）には入れない。ここで AES-GCM で暗号化して別ファイルに保存し、
  管理者だけが見られる。鍵はデータ用フォルダの psp.key（権限600・リポジトリ外）。会話・ログ・コミットには出さない。
- 料金は作者の定価（オーナー了承）。コードでは PRICES を勝手に変えない方針に合わせ、ここに固定で持つ。
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time

TRANS_CD_RE = re.compile(r"^[A-Za-z0-9]{8}$")   # 引き継ぎコードは英数字8文字

# 商品：key → (表示, 料金, 周回数, エナジー使用, カスタムか)
PRODUCTS = {
    "rank": ("★1〜★8 各1回 日本一", 250, 1, False, False),
    "rank_energy": ("★1〜★8 各1回（エナジー有・高速）", 250, 1, True, False),
    "m10": ("★M 10周", 550, 10, False, False),
    "m20": ("★M 20周", 1100, 20, False, False),
    "m30": ("★M 30周", 1650, 30, False, False),
    "mcustom": ("★M カスタム周回（10周ごと550円）", 550, 10, False, True),
}
CUSTOM_PER = 10
CUSTOM_PRICE_PER = 550
CUSTOM_MAX_LAPS = 100
COMPLETION_ATTACHMENT_MAX = 10 * 1024 * 1024


def engine_on() -> bool:
    """自動実行エンジンを繋いでいるか（動作確認が取れるまでオフ＝オーナー手作業）。"""
    return os.environ.get("PSP_ENGINE_ON", "") == "1"


def price(product: str, laps: int = 0) -> int:
    if product not in PRODUCTS:
        return 0
    label, base, _laps, _energy, custom = PRODUCTS[product]
    if custom:
        n = max(CUSTOM_PER, min(int(laps or CUSTOM_PER), CUSTOM_MAX_LAPS))
        units = -(-n // CUSTOM_PER)   # 10周ごと・切り上げ
        return units * CUSTOM_PRICE_PER
    return base


def laps_of(product: str, laps: int = 0) -> int:
    if product not in PRODUCTS:
        return 0
    _l, _b, base_laps, _e, custom = PRODUCTS[product]
    if custom:
        return max(CUSTOM_PER, min(int(laps or CUSTOM_PER), CUSTOM_MAX_LAPS))
    return base_laps


def product_label(product: str, laps: int = 0) -> str:
    if product not in PRODUCTS:
        return "プロスピ代行"
    label = PRODUCTS[product][0]
    if PRODUCTS[product][4]:   # カスタム
        return f"★M {laps_of(product, laps)}周"
    return label


def completion_attachment_required(settings, product: str) -> bool:
    products = settings.get("psp_completion_attachment_products")
    return product in products if isinstance(products, list) else product == "m10"


def completion_attachment_error(attachment) -> str:
    if attachment is None:
        return "添付ファイルがありません。Discord の「✅ 完了にする」からファイルを付けてください。"
    if not 0 < attachment.size <= COMPLETION_ATTACHMENT_MAX:
        return "空でない、10MB 以下のファイルを付けてください。"
    return ""


def check_order(product: str, trans_cd: str, password: str, laps: int = 0) -> str:
    """注文の中身を確かめる。問題があれば理由、なければ ""。"""
    if product not in PRODUCTS:
        return "商品を選んでください。"
    if not TRANS_CD_RE.match(str(trans_cd or "").strip()):
        return "引き継ぎコードは英数字8文字です。ゲーム内で発行したコードを確認してください。"
    if not str(password or "").strip():
        return "引き継ぎパスワードを入れてください。"
    if PRODUCTS[product][4]:
        try:
            n = int(laps or 0)
        except (TypeError, ValueError):   # 数字でない申告値で例外にせず、理由を返す
            return f"カスタムの周回数は {CUSTOM_PER}〜{CUSTOM_MAX_LAPS} 周で入れてください。"
        if not (CUSTOM_PER <= n <= CUSTOM_MAX_LAPS):
            return f"カスタムの周回数は {CUSTOM_PER}〜{CUSTOM_MAX_LAPS} 周で入れてください。"
    return ""


# ---------------------------------------------------------------- 引き継ぎ情報の預かり（暗号化・リポジトリ外）
class CredStore:
    """注文の参照（ref）→ 引き継ぎコード・パスワードなど。AES-GCM で暗号化して保存。鍵はデータ用フォルダ。
    path が None なら覚えるだけ（テスト用）。"""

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
        keyfile = os.path.join(os.path.dirname(path) or ".", "psp.key")
        os.makedirs(os.path.dirname(keyfile) or ".", exist_ok=True)
        try:
            with open(keyfile, "rb") as f:
                key = f.read()
            if len(key) != 32:
                raise ValueError("psp.key の長さが正しくありません（壊れている可能性。上書きしません）")
        except FileNotFoundError:   # 無いときだけ作る。読めない（権限・一時的なエラー）ときは上書きしない＝預かり情報を読めなくしない
            key = AESGCM.generate_key(bit_length=256)
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
        return AESGCM(key)

    def _enc(self, obj: dict) -> str:
        n = secrets.token_bytes(12)
        c = self._aes.encrypt(n, json.dumps(obj).encode("utf-8"), b"psp")
        return base64.b64encode(n + c).decode("ascii")

    def _dec(self, blob: str) -> dict:
        raw = base64.b64decode(blob)
        return json.loads(self._aes.decrypt(raw[:12], raw[12:], b"psp").decode("utf-8"))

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
            # 読めなかった預かりを、空で上書きして消してしまわないように控えを残す。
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

    def put(self, ref: str, uid: int, product: str, laps: int, trans_cd: str, password: str) -> None:
        with self._lock:
            obj = {"uid": int(uid), "product": product, "laps": int(laps), "trans_cd": str(trans_cd),
                   "password": str(password), "at": time.time(), "paid": False}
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
        """作業待ちの件数（入金を確認した分。印の無い古い預かりも数える）。"""
        with self._lock:
            refs = list(self._d)
        return sum(1 for r in refs if (self.get(r) or {}).get("paid", True))

    def mark_paid(self, ref: str) -> None:
        """入金を確認した（＝作業待ち）。払われなかった預かりと区別して、片づけの対象から外す。"""
        with self._lock:
            c = self.get(ref)
            if c is not None and not c.get("paid"):
                c["paid"] = True
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def purge_unpaid(self, now: float | None = None) -> int:
        """払われなかった注文の引き継ぎ情報を消す（預かりっぱなしにしない）。入金を確認していないまま UNPAID_KEEP を
        過ぎたものだけ。印の無い古い預かりは、念のため OLD_KEEP まで待つ。読めない預かりは触らない。戻り値は消した数。"""
        now = time.time() if now is None else now
        n = 0
        with self._lock:
            for ref in list(self._d):
                c = self.get(ref)
                if c is None:
                    continue
                age = now - float(c.get("at") or now)
                if (c.get("paid") is False and age > UNPAID_KEEP) or ("paid" not in c and age > OLD_KEEP):
                    del self._d[ref]
                    n += 1
            if n:
                self._save()
        return n

    def forget(self, ref: str) -> None:
        """代行が終わったら、引き継ぎ情報を消す（預かりっぱなしにしない）。"""
        with self._lock:
            if self._d.pop(ref, None) is not None:
                self._save()


UNPAID_KEEP = 8 * 86400     # 払われなかった注文の引き継ぎ情報を残す長さ（支払いの確認待ちは最長7日）
OLD_KEEP = 30 * 86400       # 入金の印が無い古い預かりを残す長さ


ACCT_MAX_PRICE = 20000      # 在庫1件の値段の上限（打ち間違い・いたずら対策）
RESERVE_TTL = 30 * 60       # 選んでから支払わない在庫は、この時間で予約を解く
SOLD_KEEP = 30 * 86400      # 売れた垢の引き継ぎ情報を残す長さ（DM が届かなかった人が、あとから受け取り直せるように）
PREV_REFS = 5               # 予約が切れた注文の番号を覚えておく数（切れたあとで入金が確定したとき、まだ在庫にあれば渡す）


class StockStore:
    """リセマラ垢の在庫。1件＝{id, rank, note, price, trans_cd, password, state, ref, ts}。引き継ぎ情報は暗号化。
    state: available（在庫）／reserved（お客さんが選んで支払い待ち）／sold（売れた。SOLD_KEEP のあいだ残して、本人が受け取り直せる）。"""

    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.RLock()
        self._aes = None
        self._d: dict = {"items": {}}
        if path:
            self._aes = CredStore._load_key(self, path)   # 同じ psp.key を使う
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw.get("items"), dict):
                    self._d = raw
            except (OSError, ValueError):
                pass

    def _enc(self, obj: dict) -> str:
        n = secrets.token_bytes(12)
        return base64.b64encode(n + self._aes.encrypt(n, json.dumps(obj).encode("utf-8"), b"psp-stock")).decode("ascii")

    def _dec(self, blob: str) -> dict:
        raw = base64.b64decode(blob)
        return json.loads(self._aes.decrypt(raw[:12], raw[12:], b"psp-stock").decode("utf-8"))

    def _read(self, v) -> dict | None:
        try:
            return self._dec(v) if self._aes and isinstance(v, str) else dict(v)
        except Exception:  # noqa: BLE001
            return None

    def _write(self, item: dict) -> None:
        self._d["items"][item["id"]] = self._enc(item) if self._aes else item

    def _save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._d, f)
        os.replace(tmp, self.path)

    def _release_stale(self, now: float) -> None:
        changed = False
        for k, v in list(self._d["items"].items()):
            it = self._read(v)
            if it and it.get("state") == "reserved" and now - float(it.get("ts") or 0) > RESERVE_TTL:
                it["prev"] = ([it.get("ref")] + list(it.get("prev") or []))[:PREV_REFS]   # あとから入金が確定したとき用
                it["state"], it["ref"], it["uid"] = "available", "", 0
                self._write(it)
                changed = True
            elif it and it.get("state") == "sold" and now - float(it.get("sold_ts") or 0) > SOLD_KEEP:
                del self._d["items"][k]
                changed = True
        if changed:
            self._save()

    def add(self, rank: str, note: str, price: int, trans_cd: str, password: str) -> str:
        with self._lock:
            iid = secrets.token_hex(6)
            self._write({"id": iid, "rank": str(rank)[:40], "note": str(note)[:120], "price": int(price),
                         "trans_cd": str(trans_cd), "password": str(password), "state": "available", "ref": "",
                         "ts": time.time()})
            self._save()
            return iid

    def items(self, state: str | None = None) -> list[dict]:
        with self._lock:
            self._release_stale(time.time())
            out = []
            for v in self._d["items"].values():
                it = self._read(v)
                if it and it.get("state") != "sold" and (state is None or it.get("state") == state):   # 売れたものは在庫に数えない
                    out.append({k: it.get(k) for k in ("id", "rank", "note", "price", "state", "ref")})
            return sorted(out, key=lambda x: (x.get("price") or 0))

    def available(self) -> list[dict]:
        return self.items("available")

    def reserve(self, item_id: str, ref: str, uid: int = 0) -> dict | None:
        """お客さんが選んだ1件を押さえる。取れたら表向きの情報（引き継ぎ情報は含まない）を返す。
        uid を渡すと、その人が前に押さえていた別の1件は在庫に戻す（1人が選び続けて全部を「売り切れ」に見せられないように）。"""
        with self._lock:
            self._release_stale(time.time())
            v = self._d["items"].get(item_id)
            it = self._read(v) if v else None
            if not it or it.get("state") != "available":
                return None
            if uid:
                for v2 in list(self._d["items"].values()):
                    o = self._read(v2)
                    if o and o.get("state") == "reserved" and int(o.get("uid") or 0) == int(uid) and o["id"] != item_id:
                        o["prev"] = ([o.get("ref")] + list(o.get("prev") or []))[:PREV_REFS]
                        o.update(state="available", ref="", uid=0)
                        self._write(o)
            it.update(state="reserved", ref=ref, ts=time.time(), uid=int(uid or 0))
            self._write(it)
            self._save()
            return {k: it.get(k) for k in ("id", "rank", "note", "price")}

    def by_ref(self, ref: str) -> dict | None:
        with self._lock:
            for v in self._d["items"].values():
                it = self._read(v)
                if it and it.get("ref") == ref:
                    return it
            return None

    def release(self, ref: str) -> None:
        with self._lock:
            for v in list(self._d["items"].values()):
                it = self._read(v)
                if it and it.get("ref") == ref and it.get("state") == "reserved":
                    it.update(state="available", ref="")
                    self._write(it)
                    self._save()
                    return

    def sell(self, ref: str) -> dict | None:
        """支払い済み：予約していた在庫を「売れた」にする（1回だけ成功・2回目は None）。戻り値は引き継ぎ情報つき。
        予約が30分で切れたあとに入金が確定した場合も、その垢がまだ在庫にあれば渡す（他の人に売れていたら None）。
        引き継ぎ情報は消さずに残す（sold_cred で受け取り直せる）。"""
        if not ref:
            return None
        with self._lock:
            hit = None
            for v in list(self._d["items"].values()):
                it = self._read(v)
                if it and it.get("ref") == ref and it.get("state") == "reserved":
                    hit = it
                    break
            if hit is None:
                for v in list(self._d["items"].values()):
                    it = self._read(v)
                    if it and it.get("state") == "available" and ref in (it.get("prev") or []):
                        hit = it
                        break
            if hit is None:
                return None
            hit.update(state="sold", ref=ref, sold_ts=time.time(), prev=[])
            self._write(hit)
            self._save()
            return dict(hit)

    def sold_cred(self, ref: str) -> dict | None:
        """もう売れた（渡した）垢の引き継ぎ情報。本人が受け取り直すとき用（注文の番号 ref で引く）。"""
        if not ref:
            return None
        with self._lock:
            for v in self._d["items"].values():
                it = self._read(v)
                if it and it.get("ref") == ref and it.get("state") == "sold":
                    return dict(it)
            return None

    def remove(self, item_id: str) -> bool:
        with self._lock:
            if self._d["items"].pop(item_id, None) is not None:
                self._save()
                return True
            return False


def stock_summary(items: list[dict]) -> str:
    avail = [i for i in items if i.get("state") == "available"]
    if not items:
        return "在庫なし。「🎁 リセマラ垢を追加」から入れてください。"
    by_rank: dict[str, int] = {}
    for i in avail:
        by_rank[i.get("rank") or "（ランク未設定）"] = by_rank.get(i.get("rank") or "（ランク未設定）", 0) + 1
    lines = [f"📦 **在庫 {len(avail)}件**（予約中 {sum(1 for i in items if i.get('state') == 'reserved')}件）"]
    for rank, n in sorted(by_rank.items(), key=lambda kv: -kv[1]):
        lines.append(f"・{rank}：{n}件")
    return "\n".join(lines)


def acct_result_line(res: dict) -> str:
    c = res.get("cred") or {}
    return ("🎁 **初期アカウント（リセマラ）**\n"
            f"ランク/内容：{c.get('rank') or '-'}" + (f"（{c.get('note')}）" if c.get("note") else "") + "\n"
            f"引き継ぎコード：`{c.get('trans_cd','')}`\nパスワード：`{c.get('password','')}`\n"
            "受け取ったら、ご自分のプロスピAで「引き継ぎ」からログインしてください。\n"
            "-# ⚠️ できるだけ早くパスワードを変更してください。KONAMI規約の都合でBANの可能性があり、その場合の責任は負えません。")


# ---------------------------------------------------------------- 表示の文
# 周回メニューのプルダウン表示。key は PRODUCTS と同じ。(短い名前, ひとことの説明)。
# 「わかりにくい」という声を受け、用語（★1〜★8・★M・日本一・エナジー）に必ず説明を付ける。
MENU_ORDER = ("rank", "rank_energy", "m10", "m20", "m30", "mcustom")
MENU = {
    "rank":        ("⭐ ★1〜★8 ぜんぶ日本一", "Vロードの★1〜★8を各1回ずつ日本一までクリア。まずはこれ"),
    "rank_energy": ("⚡ ★1〜★8 日本一（エナジー有・速い）", "内容は上と同じ。スタミナ回復を使って早く終わらせる版"),
    "m10":         ("🔁 ★M 10周", "最上位★Mを10周。報酬・経験値を集める"),
    "m20":         ("🔁 ★M 20周", "最上位★Mを20周"),
    "m30":         ("🔁 ★M 30周", "最上位★Mを30周"),
    "mcustom":     ("🔢 ★M 周回数を選ぶ", "★Mを好きな回数で（10〜100周・10周ごと550円）"),
}


def menu_option(key: str) -> tuple[str, str]:
    """プルダウン1行分：(値段つきラベル, 説明)。"""
    label, desc = MENU[key]
    suffix = "〜" if PRODUCTS[key][4] else ""
    return f"{label}（{price(key):,}円{suffix}）", desc


def panel_text() -> str:
    return ("## 🎌 プロスピA 代行（Vロード）\n"
            "引き継ぎコードをお預かりして、**Vロード**を代わりに進めます。下のメニューから選んでください。\n"
            "\n"
            "**メニューの見かた**\n"
            "・**★1〜★8 日本一**：Vロードのステージ（★1〜★8）を1回ずつ日本一までクリア。基本の1回。250円\n"
            "・**エナジー有**：内容は同じで、スタミナ回復を使って**早く**終わらせる版。250円\n"
            f"・**★M 周回**：最上位★Mを回して報酬集め。10周 {PRODUCTS['m10'][1]:,}円／"
            f"20周 {PRODUCTS['m20'][1]:,}円／30周 {PRODUCTS['m30'][1]:,}円／周回数を選ぶ（10周ごと550円）\n"
            "・**🎁 初期アカウント（リセマラ）**：仕込み済みアカウントの販売（在庫から・ランクと値段は在庫しだい）\n"
            "\n"
            "**買い方**：メニューを選ぶ → 引き継ぎコード＋パスワードを入れる → お支払い。引き継ぎ情報は暗号化して預かり、管理者だけが扱います。\n"
            "-# 目安：★M1周あたり約2時間（エナジー無しは2〜7時間）。始まり・終わりはDMでお知らせします。\n"
            "-# ⚠️ IP（ネットのつながり）やアカウントの状態によっては、引き継ぎ・代行に失敗することがあります（注文の前に確認があります）。\n"
            "-# ⚠️ 代行中は、ご本人はログインできません（引き継ぎが外れます）。サブ垢推奨。"
            "KONAMI規約の都合でBANの可能性があり、その場合の責任は負えません。")


def queued_text(product: str, laps: int) -> str:
    return (f"✅ お支払いを確認しました。**{product_label(product, laps)}** を受け付けました。\n"
            "順番に代行します。始まったら・終わったら、ここ（DM）でお知らせします。\n"
            "⚠️ 代行が終わるまで、ご本人はログインしないでください（引き継ぎが外れます）。")


def started_text(product: str, laps: int) -> str:
    """代行を始めたときに、お客さんへ送る定型DM（手作業のときは管理パネルのボタンから送る）。"""
    return (f"🎌 **{product_label(product, laps)}** の代行を開始しました。\n"
            "終わり次第、ここ（DM）でお知らせします。\n"
            "⚠️ 代行が終わるまで、ご本人はログインしないでください（引き継ぎが外れます）。")


def done_text(product: str, laps: int) -> str:
    """代行が終わったときに、お客さんへ送る定型DM。"""
    return (f"✅ **{product_label(product, laps)}** の代行が完了しました。ありがとうございました！\n"
            "ご本人でログインしてご確認ください。よければ下の「⭐ 感想を書く」から実績に感想をいただけると嬉しいです。")


def result_line(res: dict) -> str:
    return queued_text(res.get("product", ""), int(res.get("laps") or 0))
