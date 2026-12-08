"""🎌 プロスピA 代行（新エンジン版・パネル「🎌 プロスピ代行（新）」）：注文・引き継ぎ情報の預かり・表示の文。

旧 psp.py（手作業＋旧エンジン）とは別の、新エンジン（prospi_client）専用の受付。
実行は discord_free/psp2_engine.py（エンジン本体はリポジトリ外 ~/catsdaiko-host/prospi-v2/）。

- メニューは3つ：Vロード周回（お預かりした垢）／アカウント作成／石垢作成（作成→目標エナジーまで育成）。
  石垢の目標エナジーは注文時に 1000〜5000 で指定できる（未指定は既定5000）。目標は預かりレコードに保存し、
  育成・進捗表示・再開のすべてでその値を使う。
- 料金は pricing.PRICES の psp2_* キー（管理パネルの料金変更＝price_set で設定する）。
  コードには金額を書かない。未設定（0円）の間は /api/psp2/order が注文を断る（price_unset）。
- 自動実行は PROSPI2_LIVE=1 のときだけ（橋渡し側でも同じゲート）。オフの間は
  「受付済み・オーナー作業待ち」として管理者に届く。
- 引き継ぎ情報（引き継ぎコード・パスワード）と、作成結果（新しい引き継ぎ情報）は、
  注文台帳（app.py）には入れない。AES-GCM で暗号化して別ファイルに保存し、管理者だけが見られる。
  鍵はデータ用フォルダの psp2.key（権限600・リポジトリ外）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time

TRANS_CD_RE = re.compile(r"^[A-Za-z0-9]{8}$")   # 引き継ぎコードは英数字8文字（psp と同じ）
PASSWORD_RE = re.compile(r"^\S{4,32}$")          # 引き継ぎパスワード

# メニュー：key → (プルダウンの表示, 短い名前（注文の要約用）, 説明)。注文は1件につき1メニュー。
MENU_ORDER = ("vroad", "account", "stone")
MENUS = {
    "vroad": ("🎌 Vロード周回", "Vロード周回", "引き継ぎコードをお預かりして、Vロードを自動で周回します（通常モード・試合間隔あり）"),
    "account": ("🆕 アカウント作成", "アカウント作成", "新しいアカウントを作ります（チュートリアル完了済み）。引き継ぎコード・パスワードをお渡しします"),
    "stone": ("💎 石垢作成", "石垢作成", "新しいアカウントを作り、目標エナジー（1000〜5000で指定できます）まで育成してお渡しします（日数がかかる場合があります）"),
}

# 石垢の目標エナジー：注文時にこの範囲で指定できる（未指定は既定＝上限の5000）
STONE_TARGET_MIN = 1000
STONE_TARGET_MAX = 5000
STONE_TARGET_DEFAULT = 5000


def parse_stone_target(text: str) -> tuple[int | None, str]:
    """モーダルの入力（文字列）→ 目標エナジー。空欄は既定（5000）。問題があれば (None, 理由)。"""
    s = str(text or "").strip()
    if not s:
        return STONE_TARGET_DEFAULT, ""
    if not re.fullmatch(r"[0-9]+", s):
        return None, f"目標エナジーは数字で入れてください（{STONE_TARGET_MIN}〜{STONE_TARGET_MAX}）。"
    v = int(s)
    if not STONE_TARGET_MIN <= v <= STONE_TARGET_MAX:
        return None, f"目標エナジーは{STONE_TARGET_MIN}〜{STONE_TARGET_MAX}の間で指定してください。"
    return v, ""


def target_energy_of(cred: dict | None) -> int:
    """預かりレコードから石垢の目標エナジーを出す（未指定・範囲外・旧レコードは既定5000）。"""
    try:
        v = int((cred or {}).get("target_energy") or 0)
    except (TypeError, ValueError):
        v = 0
    return v if STONE_TARGET_MIN <= v <= STONE_TARGET_MAX else STONE_TARGET_DEFAULT


def price_key(menu: str) -> str:
    return "psp2_" + menu


def live_on() -> bool:
    """実通信ゲート（既定オフ。オフの間の注文はオーナー作業待ちになる）。"""
    return os.environ.get("PROSPI2_LIVE", "") == "1"


def price_of(menu: str) -> int:
    import pricing
    return int(pricing.PRICES.get(price_key(menu), 0) or 0)


def menu_label(menu: str) -> str:
    return MENUS.get(menu, ("プロスピ代行（新）", "", ""))[0]


def menu_option(menu: str) -> tuple[str, str]:
    """プルダウン1行分：(値段つきラベル, 説明)。値段は pricing.PRICES（料金の変更も反映）から。"""
    label, _short, desc = MENUS[menu]
    price = price_of(menu)
    suffix = f"{price:,}円" if price > 0 else "料金未設定"
    return f"{label}（{suffix}）", desc


def check_order(menu: str, trans_cd: str = "", password: str = "", target_energy: int | None = None) -> str:
    """注文の中身を確かめる。問題があれば理由、なければ ""。料金の未設定は /api/psp2/order 側でも断る。
    target_energy は石垢の目標（None＝未指定で、既定5000として扱う）。"""
    if menu not in MENUS:
        return "メニューを選んでください。"
    if menu == "vroad":
        if not TRANS_CD_RE.match(str(trans_cd or "").strip()):
            return "引き継ぎコードは英数字8文字です。ゲーム内で発行したコードを確認してください。"
        if not PASSWORD_RE.match(str(password or "").strip()):
            return "引き継ぎパスワードを確認してください。引き継ぎ設定で決めたパスワードを入れてください。"
    if menu == "stone" and target_energy is not None:
        if not isinstance(target_energy, int) or not STONE_TARGET_MIN <= target_energy <= STONE_TARGET_MAX:
            return f"目標エナジーは{STONE_TARGET_MIN}〜{STONE_TARGET_MAX}の間で指定してください。"
    return ""


# ---------------------------------------------------------------- 引き継ぎ情報・結果の預かり（暗号化・リポジトリ外）
class CredStore:
    """注文の参照（ref）→ 引き継ぎ情報・結果。AES-GCM で暗号化して保存。鍵はデータ用フォルダ。
    path が None なら覚えるだけ（テスト用）。結果（outcome）には、作成系メニューの新しい引き継ぎ情報が入る。"""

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
        keyfile = os.path.join(os.path.dirname(path) or ".", "psp2.key")
        os.makedirs(os.path.dirname(keyfile) or ".", exist_ok=True)
        try:
            with open(keyfile, "rb") as f:
                key = f.read()
            if len(key) != 32:
                raise ValueError("psp2.key の長さが正しくありません（壊れている可能性。上書きしません）")
        except FileNotFoundError:   # 無いときだけ作る。読めないときは上書きしない＝預かり情報を読めなくしない
            key = AESGCM.generate_key(bit_length=256)
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
        return AESGCM(key)

    def _enc(self, obj: dict) -> str:
        n = secrets.token_bytes(12)
        c = self._aes.encrypt(n, json.dumps(obj).encode("utf-8"), b"psp2")
        return base64.b64encode(n + c).decode("ascii")

    def _dec(self, blob: str) -> dict:
        raw = base64.b64decode(blob)
        return json.loads(self._aes.decrypt(raw[:12], raw[12:], b"psp2").decode("utf-8"))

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

    def put(self, ref: str, uid: int, menu: str, trans_cd: str = "", password: str = "",
            target_energy: int | None = None) -> None:
        with self._lock:
            obj = {"uid": int(uid), "menu": menu, "trans_cd": str(trans_cd or ""), "password": str(password or ""),
                   "target_energy": int(target_energy) if target_energy else 0,
                   "at": time.time(), "paid": False, "order": "", "outcome": None, "progress": None}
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
        """実行の結果を控える（作成系なら新しい引き継ぎ情報も）。"""
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["outcome"] = dict(outcome)
                c["outcome_at"] = time.time()
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def set_progress(self, ref: str, progress: dict) -> None:
        """育成途中の経過を控える（石垢の資格情報・現在エナジー・集計）。
        outcome とは別に持つ：ボットが再起動しても、ここから育成を再開できる。"""
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["progress"] = dict(progress)
                c["progress_at"] = time.time()
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def get_progress(self, ref: str) -> dict | None:
        """保存済みの育成経過（無ければ None）。"""
        c = self.get(ref)
        p = (c or {}).get("progress")
        return dict(p) if p else None

    def resumable_stone(self) -> list:
        """再開できる石垢を (ref, 預かり) で返す：支払い済み・結果（outcome）なし。
        育成途中（progress あり）はもちろん、着手前に落ちた分（progress なし）も拾う。"""
        out = []
        with self._lock:
            refs = list(self._d)
        for ref in refs:
            c = self.get(ref)
            if c is not None and c.get("paid") and c.get("menu") == "stone" and not c.get("outcome"):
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
DONE_KEEP = 30 * 86400      # 結果（新しいアカウントの情報）を受け取り直せる長さ


# ---------------------------------------------------------------- 表示の文
def panel_text() -> str:
    return ("## 🎌 プロスピA 代行（新エンジン版）\n"
            "新しい自動エンジンでの代行です。下のメニューから選んでください。\n"
            "\n"
            "**メニュー**\n"
            "・**🎌 Vロード周回**：引き継ぎコードをお預かりして、Vロードを自動で周回します\n"
            "・**🆕 アカウント作成**：チュートリアル完了済みの新しいアカウントを作ってお渡しします\n"
            "・**💎 石垢作成**：新しいアカウントを目標エナジー（1000〜5000の間で指定できます）まで育成してお渡しします（日数がかかる場合があります）\n"
            "\n"
            "**買い方**：メニューを選ぶ → （周回は引き継ぎコード＋パスワード、石垢は目標エナジーを入れる）→ お支払い。"
            "引き継ぎ情報は暗号化して預かり、管理者だけが扱います。\n"
            "-# ⚠️ 代行中は、ご本人はログインしないでください（引き継ぎが外れます）。サブ垢推奨。\n"
            "-# ⚠️ KONAMI規約の都合でBANの可能性があり、その場合の責任は負えません。")


def queued_text(menu: str) -> str:
    return (f"✅ お支払いを確認しました。**プロスピ代行（新）：{menu_label(menu)}** を受け付けました。\n"
            "順番に代行します。始まったら・終わったら、ここ（DM）でお知らせします。\n"
            "⚠️ 代行が終わるまで、ご本人はログインしないでください（引き継ぎが外れます）。")


def progress_text(menu: str, progress: dict | None = None) -> str:
    """周回中の進捗（DM用・短く）。progress は橋渡しからの payload（matches/wins/losses/draws/gift_energy）。
    石垢は energy/target が入ってくるので「エナジー 現在/目標」も出す。"""
    p = progress or {}
    text = (f"🔄 **プロスピ代行（新）：{menu_label(menu)}** を代行中です。"
            f"いま {p.get('matches', 0)}試合（勝ち {p.get('wins', 0)}・負け {p.get('losses', 0)}・引き分け {p.get('draws', 0)}）"
            f"・ギフトのエナジー +{p.get('gift_energy', 0)}。")
    if menu == "stone" and p.get("energy") is not None:
        text += f"エナジー {p.get('energy')}/{p.get('target') or STONE_TARGET_DEFAULT}。"
    return text + "終わったらまた連絡します。"


def growing_text(res: dict | None = None) -> str:
    """石垢がまだ目標に届いていないとき（育成は保存済みで、再開される）。"""
    r = res or {}
    target = r.get("target") or STONE_TARGET_DEFAULT
    cur = f"（現在エナジー {r.get('energy')}）" if r.get("energy") is not None else ""
    return (f"💎 **石垢を育成中です**{cur}。エナジー{target}以上になったらお渡しします。\n"
            "日数がかかる場合があります。進み具合はDMでお知らせします。")


def done_text(menu: str, outcome: dict | None = None) -> str:
    head = f"✅ **プロスピ代行（新）：{menu_label(menu)}** が完了しました。ありがとうございました！\n"
    if menu == "vroad" and outcome:
        st = outcome.get("stats") or {}
        head += (f"消化 {st.get('matches', 0)}試合・勝ち {st.get('wins', 0)}"
                 f"・ギフトのエナジー +{st.get('gift_energy', 0)} でした。\n")
    head += "よければ下の「⭐ 感想を書く」から実績に感想をいただけると嬉しいです。"
    return head


def failed_text(outcome: dict | None = None) -> str:
    err = str((outcome or {}).get("error") or "")
    if "引き継ぎ" in err:
        return ("⚠️ 引き継ぎに失敗しました。引き継ぎコード・パスワードが合っているかご確認ください。\n"
                "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")
    return ("⚠️ 代行でエラーが発生しました。セーブは元のままです。\n"
            "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")


def account_result_text(outcome: dict) -> str:
    """作成系メニューの結果（本人にだけ渡す。引き継ぎ情報を含む）。"""
    lines = ["🎁 **新しいプロスピAアカウント**をお渡しします。",
             f"引き継ぎコード：`{outcome.get('trans_cd', '')}`",
             f"パスワード：`{outcome.get('trans_password', '')}`"]
    if outcome.get("energy") is not None:
        lines.append(f"エナジー：{outcome.get('energy')}")
    lines.append("受け取ったら、ご自分のプロスピAで「引き継ぎ」からログインしてください。")
    lines.append("-# ⚠️ できるだけ早くパスワードを変更してください。KONAMI規約の都合でBANの可能性があり、その場合の責任は負えません。")
    return "\n".join(lines)


def result_line(res: dict) -> str:
    return ("🎌 **プロスピ代行（新）**を受け付けました。\n"
            "進み具合・結果は「🔄 自分の状況」から確認できます。")
