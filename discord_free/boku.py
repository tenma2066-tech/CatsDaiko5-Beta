"""👹 ボク殺3（君の目的は僕を殺すこと3）代行（パネル「👹 ボク殺3代行」）：注文・引き継ぎ情報の預かり・表示の文。

プロスピ（psp.py）と同じ形の product 注文＋ボット側実行。実行エンジンは discord_free/boku_engine.py
（検証済みの試作を移植。ゲームのバックアップサーバーと通信するのはエンジンだけ）。

- 引き継ぎ情報（ユーザーID・パスワード）は、注文台帳（app.py）には入れない。ここで AES-GCM で暗号化して
  別ファイルに保存し、管理者だけが見られる。鍵はデータ用フォルダの boku.key（権限600・リポジトリ外）。
- 料金は pricing.PRICES の boku_* キー（管理パネルの「✏️ 料金を変える」= price_set で設定する）。
  コードには金額を書かない。未設定（0円）の間は /api/boku/order が注文を断る。
- エンジンの自動実行は既定オフ（BOKU_ENGINE_ON=1 で有効）。オフの間は「受付済み・手作業待ち」として
  管理者に届く（エンジンは実機未検証のため。検証が済んだらオンにする想定）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time

USER_ID_RE = re.compile(r"^[0-9]{9}$")   # ユーザーIDは9桁の数字（端末生成）
PASSWORD_RE = re.compile(r"^\S{8}$")     # パスワードは backup_key の先頭8文字

KINDS = ("existing", "new")
KIND_LABELS = {"existing": "既存アカウント", "new": "新規作成"}
# 2026-12-08：新規作成で「初期状態のアカウントが届いた・広告も消えていない」と苦情。エンジンが組み立てる最小のセーブを
# 実機が受け付けていない疑い（実機で未検証）。実機のセーブで確かめるまで、新規作成の受付を止める。
NEW_OPEN = False
NEW_CLOSED_MSG = "🆕 新規アカウントの作成は、いま調整中のため止めています。お持ちのアカウント（🔑 既存アカウント）でご注文ください。"

# メニュー：key → (プルダウンの表示, 短い名前（注文の要約用）, 説明)。key は boku_engine.MENU と同じ。
MENU_ORDER = ("all_servants", "all_artifacts", "coin", "ruby", "relic", "god_ball", "all_materials",
              "skills", "vip", "player_lv", "ad_packs", "monthly")
MENUS = {
    "all_servants": ("👹 全下僕 Lv90・覚醒10", "全下僕", "下僕326体を全員 Lv90・覚醒10にします"),
    "all_artifacts": ("🏺 全アーティファクト Lv40", "全アーティファクト", "アーティファクト297種を全て Lv40にします"),
    "coin": ("🪙 コイン", "コイン", "コインを大量に増やします（30桁）"),
    "ruby": ("💎 ルビー 10億", "ルビー", "ルビーを10億にします"),
    "relic": ("⏳ 時のかけら 10兆", "時のかけら", "時のかけらを10兆にします"),
    "god_ball": ("🔮 神玉", "神玉", "神玉を大量に増やします"),
    "all_materials": ("🧱 全素材 9999", "全素材", "素材23種を全て9999にします"),
    "skills": ("✨ 全スキルMAX", "全スキル", "所持しているスキルを全て最大Lvにします（試作実装・様子見）"),
    "vip": ("👑 VIP10", "VIP", "VIPランクを10にします"),
    "player_lv": ("⚔️ 基本攻撃力 Lv579", "基本攻撃力", "基本攻撃力（プレイヤーLv）を最大の579にします"),
    "ad_packs": ("🚫 広告破壊パック", "広告破壊", "広告破壊パック（動画・チラシ・バナー）とレベルアップ自動を購入済みにします"),
    "monthly": ("🎫 月額＋超・月額会員", "月額会員", "月額会員と超・月額会員を購入状態にします"),
}


def price_key(menu: str) -> str:
    return "boku_" + menu


def engine_on() -> bool:
    """自動実行エンジンを繋いでいるか（実機の検証が取れるまでオフ＝オーナー手作業）。"""
    return os.environ.get("BOKU_ENGINE_ON", "") == "1"


def menu_label(menu: str) -> str:
    return MENUS.get(menu, ("ボク殺3代行", "", ""))[0]


def menus_label(menus) -> str:
    return "・".join(MENUS[m][0] for m in MENU_ORDER if m in (menus or [])) or "ボク殺3代行"


def menus_short(menus) -> str:
    return "・".join(MENUS[m][1] for m in MENU_ORDER if m in (menus or [])) or "ボク殺3代行"


def menu_option(menu: str) -> tuple[str, str]:
    """プルダウン1行分：(値段つきラベル, 説明)。値段は pricing.PRICES（料金の変更も反映）から。"""
    import pricing
    label, _short, desc = MENUS[menu]
    price = int(pricing.PRICES.get(price_key(menu), 0) or 0)
    suffix = f"{price:,}円" if price > 0 else "料金未設定"
    return f"{label}（{suffix}）", desc


def check_order(menus, kind: str, user_id: str = "", password: str = "") -> str:
    """注文の中身を確かめる。問題があれば理由、なければ ""。"""
    picked = [m for m in (menus or []) if m in MENUS]
    if not picked:
        return "メニューを選んでください。"
    if kind not in KINDS:
        return "アカウントの種類を選んでください。"
    if kind == "new" and not NEW_OPEN:
        return NEW_CLOSED_MSG
    if kind == "existing":
        if not USER_ID_RE.match(str(user_id or "").strip()):
            return "ユーザーIDは9桁の数字です。ゲーム内の「データバックアップ」で確認してください。"
        if not PASSWORD_RE.match(str(password or "").strip()):
            return "パスワードは8文字です。バックアップのときに表示されるパスワードを入れてください。"
    return ""


# ---------------------------------------------------------------- 引き継ぎ情報の預かり（暗号化・リポジトリ外）
class CredStore:
    """注文の参照（ref）→ 引き継ぎ情報・結果。AES-GCM で暗号化して保存。鍵はデータ用フォルダ。
    path が None なら覚えるだけ（テスト用）。結果（outcome）には、新規作成のときだけ新しいID・パスワードが入る。"""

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
        keyfile = os.path.join(os.path.dirname(path) or ".", "boku.key")
        os.makedirs(os.path.dirname(keyfile) or ".", exist_ok=True)
        try:
            with open(keyfile, "rb") as f:
                key = f.read()
            if len(key) != 32:
                raise ValueError("boku.key の長さが正しくありません（壊れている可能性。上書きしません）")
        except FileNotFoundError:   # 無いときだけ作る。読めないときは上書きしない＝預かり情報を読めなくしない
            key = AESGCM.generate_key(bit_length=256)
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
        return AESGCM(key)

    def _enc(self, obj: dict) -> str:
        n = secrets.token_bytes(12)
        c = self._aes.encrypt(n, json.dumps(obj).encode("utf-8"), b"boku")
        return base64.b64encode(n + c).decode("ascii")

    def _dec(self, blob: str) -> dict:
        raw = base64.b64decode(blob)
        return json.loads(self._aes.decrypt(raw[:12], raw[12:], b"boku").decode("utf-8"))

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                self._d = json.load(f)
        except (OSError, ValueError):
            self._d = {}

    def _save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._d, f)
        os.replace(tmp, self.path)

    def put(self, ref: str, uid: int, kind: str, menus, user_id: str = "", password: str = "") -> None:
        with self._lock:
            obj = {"uid": int(uid), "kind": kind, "menus": list(menus or []),
                   "user_id": str(user_id or ""), "password": str(password or ""),
                   "at": time.time(), "paid": False, "order": "", "outcome": None}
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
        return sum(1 for r in refs if (self.get(r) or {}).get("paid", False))

    def mark_paid(self, ref: str, order: str = "") -> None:
        """入金を確認した（＝作業待ち）。注文番号も控える（結果の登録・お渡しに使う）。"""
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["paid"] = True
                if order:
                    c["order"] = str(order)
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def set_outcome(self, ref: str, outcome: dict) -> None:
        """実行の結果を控える（新規作成なら新しいID・パスワードも）。"""
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["outcome"] = dict(outcome)
                c["outcome_at"] = time.time()
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def resumable(self) -> list:
        """再開できる預かりを (ref, 預かり) で返す：支払い済み・結果（outcome）なし。
        再起動で実行タスクが消えた注文を、起動時に拾い直すため（psp2 の resumable_stone と同じ考え方）。"""
        out = []
        with self._lock:
            refs = list(self._d)
        for ref in refs:
            c = self.get(ref)
            if c is not None and c.get("paid") and not c.get("outcome"):
                out.append((ref, c))
        return out

    def purge_unpaid(self, now: float | None = None) -> int:
        """払われなかった注文の引き継ぎ情報を消す。入金を確認していないまま UNPAID_KEEP を過ぎたものだけ。"""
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


UNPAID_KEEP = 8 * 86400     # 払われなかった注文の引き継ぎ情報を残す長さ（支払いの確認待ちは最長7日）
DONE_KEEP = 30 * 86400      # 結果（新規アカウントのID・パスワード）を受け取り直せる長さ


# ---------------------------------------------------------------- 表示の文
def panel_text() -> str:
    return ("## 👹 ボク殺3 代行（君の目的は僕を殺すこと3）\n"
            "バックアップのID・パスワードをお預かりして、選んだメニューを代わりに適用します。\n"
            "\n"
            + ("**買い方**：メニューを選ぶ（複数OK）→ アカウントの種類（お持ちのもの／新規作成）→ お支払い。\n" if NEW_OPEN
               else "**買い方**：メニューを選ぶ（複数OK）→ お持ちのアカウントのID・パスワード → お支払い。\n")
            + "・**既存アカウント**：ゲーム内の「データバックアップ」のユーザーID（9桁）とパスワード（8文字）が必要です。"
            "引き継ぎ情報は暗号化して預かり、管理者だけが扱います。\n"
            + ("・**新規作成**：新しいアカウントを作って、メニューを適用した状態でお渡しします。\n" if NEW_OPEN
               else "・🆕 **新規作成**：いまは調整中のためお休みしています。\n")
            + "\n"
            "-# ⚠️ 代行が終わるまで、ゲームにログインしないでください（再バックアップで上書きされます）。\n"
            "-# ⚠️ 既存アカウントのID・パスワードは代行の前後で変わりません（同じ引き継ぎ情報のままです）。")


def queued_text(kind: str, menus) -> str:
    who = "新規アカウントを作成して" if kind == "new" else ""
    return (f"✅ お支払いを確認しました。**ボク殺3代行（{menus_label(menus)}）**を受け付けました。\n"
            f"順番に{who}代行します。終わったら、ここ（DM）でお知らせします。\n"
            "⚠️ 代行が終わるまで、ゲームにログインしないでください。")


def existing_done_text(menus) -> str:
    return (f"✅ **ボク殺3代行（{menus_label(menus)}）**が完了しました。ありがとうございました！\n"
            "ゲームを起動して、反映されているかご確認ください。ID・パスワードは今までと同じです。\n"
            "よければ下の「⭐ 感想を書く」から実績に感想をいただけると嬉しいです。")


def existing_failed_text(status: str) -> str:
    if status == "backup_failed_recovered":
        return ("⚠️ 再登録に失敗したため、元のセーブに戻しました（変更は反映されていません）。\n"
                "管理者に知らせました。対応しますので、少しお待ちください。")
    if status == "edit_failed":
        return ("⚠️ 編集でエラーが発生し、セーブは元のままです。\n"
                "管理者に知らせました。対応しますので、少しお待ちください。")
    return ("⚠️ セーブの取得に失敗しました。ID・パスワードが合っているか、ゲーム内でご確認ください。\n"
            "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")


def new_failed_text() -> str:
    return ("⚠️ 新規アカウントの作成に失敗しました。\n"
            "管理者に知らせました。対応しますので、少しお待ちください（「🎫 お問い合わせ」からもご連絡いただけます）。")


def new_secret_text(outcome: dict) -> str:
    """新規作成の結果（本人にだけ渡す。感想を書くまで見せない＝bot.result_view のゲート経由）。"""
    return ("🆕 **ボク殺3 新規アカウント**\n"
            f"ユーザーID：`{outcome.get('user_id', '')}`\n"
            f"パスワード：`{outcome.get('password', '')}`\n"
            "ゲーム内の「データバックアップ」→「復元」で、このIDとパスワードを入力してください。\n"
            "-# ⚠️ この情報は大切に保管してください。")


def result_line(res: dict) -> str:
    return ("👹 **ボク殺3代行**を受け付けました。\n"
            "進み具合・結果は「🔄 自分の状況」から確認できます。")
