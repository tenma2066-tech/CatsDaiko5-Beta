"""🎌 プロスピA 代行（新エンジン版・パネル「🎌 プロスピ代行（新）」）：注文・引き継ぎ情報の預かり・表示の文。

旧 psp.py（手作業＋旧エンジン）とは別の、新エンジン（prospi_client）専用の受付。
実行は discord_free/psp2_engine.py（エンジン本体はリポジトリ外 ~/catsdaiko-host/prospi-v2/）。

- メニューは4つ：Vロード周回（お預かりした垢）／アカウント作成／石垢作成（作成→目標エナジーまで育成）／
  試練アイテム周回（お預かりした垢・試練大開放が有効な間だけ）。
  石垢の目標エナジーは注文時に 1000〜5000 で指定できる（未指定は既定5000）。目標は預かりレコードに保存し、
  育成・進捗表示・再開のすべてでその値を使う。
  試練アイテム周回はエナジー予算指定型：使ってよいエナジー上限（10〜1000、未指定は既定100）を
  注文時に指定してもらい、無料スタミナを先に使って、不足アイテムから優先して集める。
  系統（全部／剛力／俊敏／技巧／心／印）も注文時に選べる（既定は全部）。
  対象アイテム各100個に届くか、予算を使い切るかで完了する（全部・各100個は回復エナジー約750が必要）。
  大開放はお客さんが有効化した状態でのみ受け（チケットは代行では使わない）、
  大開放が有効でなければ注文は実行時に理由を返して止まる。予算・系統と使用済みエナジーは
  預かり・経過に保存し、再開しても予算はリセットされない。
  試練の終了形式（FinishOrdeal）は2026-12-13に実機で確定済み。
- 料金は pricing.PRICES の psp2_* キー（管理パネルの料金変更＝price_set で設定する）。
  試練だけ予算ティア別（psp2_trial_50/100/200/375/750。予算は上のティアへ切り上げ、
  750を超えた分は追加ティア）。コードには金額を書かない。
  未設定（0円）の間は /api/psp2/order が注文を断る（price_unset）。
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
MENU_ORDER = ("vroad", "account", "stone", "trial")
MENUS = {
    "vroad": ("🎌 Vロード周回", "Vロード周回", "引き継ぎコードをお預かりして、Vロードを自動で周回します（通常モード・試合間隔あり）"),
    "account": ("🆕 アカウント作成", "アカウント作成", "新しいアカウントを作ります（チュートリアル完了済み）。引き継ぎコード・パスワードをお渡しします"),
    "stone": ("💎 石垢作成", "石垢作成", "新しいアカウントを作り、目標エナジー（1000〜5000で指定できます）まで育成してお渡しします（日数がかかる場合があります）"),
    "trial": ("🧪 試練アイテム周回", "試練アイテム周回", "試練大開放中のみ。エナジー予算と系統（全部／剛力／俊敏／技巧／心／印）を指定。料金は予算ティア（50/100/200/375/750）へ切り上げ。目安：エナジー100で約200アイテム分"),
}

# 試練アイテム周回の目標：全試練アイテムを各この数まで貯める（予算が先に尽きればそこで完了）
TRIAL_TARGET = 100

# 試練アイテム周回のエナジー予算：注文時にこの範囲で指定できる（未指定は既定100）。
# 下限10：回復1回がエナジー5のため、それ未満は無料スタミナの誤差に埋もれて商品にならない。
# 上限1000：全アイテム各100個の目安（約750）に余裕を持たせつつ、誤入力での大量消費と
# 大開放5時間枠を大きく超える周回を防ぐ。
TRIAL_ENERGY_BUDGET_MIN = 10
TRIAL_ENERGY_BUDGET_MAX = 1000
TRIAL_ENERGY_BUDGET_DEFAULT = 100

# 試練の料金ティア（エナジー予算）。予算は「その予算をまかなえる一番小さいティア」へ
# 切り上げる（例：予算101→200ティア）。750を超えた分は、超過分をもう1ティア分として足す
# （例：予算1000→750ティア＋375ティア）。金額は PRICES の psp2_trial_<ティア> で、
# コードには書かない（全ティア0円未設定の間は注文を受け付けない）。
TRIAL_PRICE_TIERS = (50, 100, 200, 375, 750)

# 試練の系統指定：key → (表示名, group_id)。group_id は実機確定の対応
# （1=剛力 2=俊敏 3=技巧 4=心 5=印。6=富はコインのため対象外）。
TRIAL_GROUPS = {
    "all": ("全部", None),
    "gouriki": ("剛力", 1),
    "legerity": ("俊敏", 2),
    "finesse": ("技巧", 3),
    "mind": ("心", 4),
    "shirushi": ("印", 5),
}
TRIAL_GROUP_DEFAULT = "all"
_TRIAL_GROUP_BY_NAME = {v[0]: k for k, v in TRIAL_GROUPS.items()}


def trial_tiers_for_budget(energy_budget: int) -> list[int]:
    """エナジー予算 → 料金ティアの並び（切り上げ。750超は超過分を追加ティアで）。"""
    budget = max(1, int(energy_budget))
    tiers = []
    rest = budget
    while rest > TRIAL_PRICE_TIERS[-1]:
        tiers.append(TRIAL_PRICE_TIERS[-1])
        rest -= TRIAL_PRICE_TIERS[-1]
    tiers.append(next(t for t in TRIAL_PRICE_TIERS if rest <= t))
    return tiers


def trial_price_key(tier: int) -> str:
    return f"psp2_trial_{int(tier)}"


def trial_price_for_budget(energy_budget: int) -> tuple[int, list[int]]:
    """予算に対する料金（合計, ティア並び）。どれか1ティアでも未設定（0円）なら合計は0
    （一部だけ設定された状態で、安い金額のまま注文を通さないため）。"""
    import pricing
    tiers = trial_tiers_for_budget(energy_budget)
    prices = [int(pricing.PRICES.get(trial_price_key(t), 0) or 0) for t in tiers]
    if any(p <= 0 for p in prices):
        return 0, tiers
    return sum(prices), tiers


def trial_tier_text(energy_budget: int) -> str:
    """確認画面・注文要約用のティア表示（例：「200ティア」「750＋375ティア」）。"""
    return "＋".join(str(t) for t in trial_tiers_for_budget(energy_budget)) + "ティア"


def parse_trial_group(text: str) -> tuple[str | None, str]:
    """モーダルの入力（文字列）→ 系統キー。空欄は全部。日本語名・キー・「全部」を受ける。"""
    s = str(text or "").strip()
    if not s:
        return TRIAL_GROUP_DEFAULT, ""
    if s in TRIAL_GROUPS:
        return s, ""
    if s in _TRIAL_GROUP_BY_NAME:
        return _TRIAL_GROUP_BY_NAME[s], ""
    return None, "系統は「全部」「剛力」「俊敏」「技巧」「心」「印」のどれかで入れてください（空欄なら全部）。"


def trial_group_of(cred: dict | None) -> str:
    """預かりレコードから試練の系統を出す（未指定・未知の値は全部。旧レコード互換）。"""
    g = str((cred or {}).get("trial_group") or "")
    return g if g in TRIAL_GROUPS else TRIAL_GROUP_DEFAULT


def trial_group_label(group: str) -> str:
    return TRIAL_GROUPS.get(group, TRIAL_GROUPS[TRIAL_GROUP_DEFAULT])[0]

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


def parse_trial_energy_budget(text: str) -> tuple[int | None, str]:
    """モーダルの入力（文字列）→ エナジー予算。空欄は既定（100）。問題があれば (None, 理由)。"""
    s = str(text or "").strip()
    if not s:
        return TRIAL_ENERGY_BUDGET_DEFAULT, ""
    if not re.fullmatch(r"[0-9]+", s):
        return None, (f"エナジー予算は数字で入れてください"
                      f"（{TRIAL_ENERGY_BUDGET_MIN}〜{TRIAL_ENERGY_BUDGET_MAX}）。")
    v = int(s)
    if not TRIAL_ENERGY_BUDGET_MIN <= v <= TRIAL_ENERGY_BUDGET_MAX:
        return None, (f"エナジー予算は{TRIAL_ENERGY_BUDGET_MIN}〜"
                      f"{TRIAL_ENERGY_BUDGET_MAX}の間で指定してください。")
    return v, ""


def energy_budget_of(cred: dict | None) -> int:
    """預かりレコードから試練のエナジー予算を出す（未指定・範囲外・旧レコードは既定100）。"""
    try:
        v = int((cred or {}).get("energy_budget") or 0)
    except (TypeError, ValueError):
        v = 0
    return v if TRIAL_ENERGY_BUDGET_MIN <= v <= TRIAL_ENERGY_BUDGET_MAX else TRIAL_ENERGY_BUDGET_DEFAULT


def price_key(menu: str, energy_budget: int | None = None) -> str:
    """料金キー。試練は予算ティア別（予算未指定は既定予算のティア）。"""
    if menu == "trial":
        budget = energy_budget if isinstance(energy_budget, int) else TRIAL_ENERGY_BUDGET_DEFAULT
        return trial_price_key(trial_tiers_for_budget(budget)[0])
    return "psp2_" + menu


def live_on() -> bool:
    """実通信ゲート（既定オフ。オフの間の注文はオーナー作業待ちになる）。"""
    return os.environ.get("PROSPI2_LIVE", "") == "1"


def price_of(menu: str) -> int:
    """メニューの代表料金。試練は設定済みティアのうち一番安いもの（全部未設定なら0）。"""
    import pricing
    if menu == "trial":
        prices = [int(pricing.PRICES.get(trial_price_key(t), 0) or 0) for t in TRIAL_PRICE_TIERS]
        return min((p for p in prices if p > 0), default=0)
    return int(pricing.PRICES.get(price_key(menu), 0) or 0)


def menu_label(menu: str) -> str:
    return MENUS.get(menu, ("プロスピ代行（新）", "", ""))[0]


def menu_option(menu: str) -> tuple[str, str]:
    """プルダウン1行分：(値段つきラベル, 説明)。値段は pricing.PRICES（料金の変更も反映）から。"""
    label, _short, desc = MENUS[menu]
    price = price_of(menu)
    if price <= 0:
        suffix = "料金未設定"
    elif menu == "trial":
        suffix = f"{price:,}円〜・予算別"
    else:
        suffix = f"{price:,}円"
    return f"{label}（{suffix}）", desc


def check_order(menu: str, trans_cd: str = "", password: str = "", target_energy: int | None = None,
                energy_budget: int | None = None, trial_group: str | None = None) -> str:
    """注文の中身を確かめる。問題があれば理由、なければ ""。料金の未設定は /api/psp2/order 側でも断る。
    target_energy は石垢の目標（None＝未指定で、既定5000として扱う）。
    energy_budget は試練のエナジー予算（None＝未指定で、既定100として扱う）。
    trial_group は試練の系統キー（None＝未指定で、全部として扱う）。"""
    if menu not in MENUS:
        return "メニューを選んでください。"
    if menu in ("vroad", "trial"):   # お預かり型は引き継ぎ情報が要る
        if not TRANS_CD_RE.match(str(trans_cd or "").strip()):
            return "引き継ぎコードは英数字8文字です。ゲーム内で発行したコードを確認してください。"
        if not PASSWORD_RE.match(str(password or "").strip()):
            return "引き継ぎパスワードを確認してください。引き継ぎ設定で決めたパスワードを入れてください。"
    if menu == "stone" and target_energy is not None:
        if not isinstance(target_energy, int) or not STONE_TARGET_MIN <= target_energy <= STONE_TARGET_MAX:
            return f"目標エナジーは{STONE_TARGET_MIN}〜{STONE_TARGET_MAX}の間で指定してください。"
    if menu == "trial" and energy_budget is not None:
        if (not isinstance(energy_budget, int)
                or not TRIAL_ENERGY_BUDGET_MIN <= energy_budget <= TRIAL_ENERGY_BUDGET_MAX):
            return (f"エナジー予算は{TRIAL_ENERGY_BUDGET_MIN}〜"
                    f"{TRIAL_ENERGY_BUDGET_MAX}の間で指定してください。")
    if menu == "trial" and trial_group is not None and trial_group not in TRIAL_GROUPS:
        return "系統は「全部」「剛力」「俊敏」「技巧」「心」「印」のどれかで指定してください。"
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
                data = json.load(f)
            self._d = data if isinstance(data, dict) else {}
            if not isinstance(data, dict):
                raise ValueError("預かりファイルの形が正しくありません")
        except FileNotFoundError:
            self._d = {}
        except (OSError, ValueError):
            # 読めなかった預かりを、空で上書きして消してしまわないように控えを残す
            # （支払い済みの資格情報・育成経過が入っている可能性があるため）。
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

    def put(self, ref: str, uid: int, menu: str, trans_cd: str = "", password: str = "",
            target_energy: int | None = None, energy_budget: int | None = None,
            trial_group: str | None = None) -> None:
        with self._lock:
            obj = {"uid": int(uid), "menu": menu, "trans_cd": str(trans_cd or ""), "password": str(password or ""),
                   "target_energy": int(target_energy) if target_energy else 0,
                   "energy_budget": int(energy_budget) if energy_budget else 0,
                   "trial_group": trial_group if trial_group in TRIAL_GROUPS else TRIAL_GROUP_DEFAULT,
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

    def pending_paid(self) -> list:
        """支払い済み・結果（outcome）なしの預かりを (ref, 預かり) で返す（全メニュー）。
        再起動で中断した注文の洗い出しに使う（石垢は自動再開、それ以外は管理者への知らせ）。"""
        out = []
        with self._lock:
            refs = list(self._d)
        for ref in refs:
            c = self.get(ref)
            if c is not None and c.get("paid") and not c.get("outcome"):
                out.append((ref, c))
        return out

    def resumable_stone(self) -> list:
        """再開できる石垢を (ref, 預かり) で返す：支払い済み・結果（outcome）なし。
        育成途中（progress あり）はもちろん、着手前に落ちた分（progress なし）も拾う。"""
        return [(ref, c) for ref, c in self.pending_paid() if c.get("menu") == "stone"]

    def active_vroad(self, trans_cd: str) -> bool:
        """その引き継ぎコードのVロード代行が進行中（支払い済み・結果なし）か。
        同じアカウントを2つのジョブが同時に引き継ぐとセッションが競合するため、
        新しい注文を作る前に確かめる（二重注文の防止）。"""
        return self._active_menu(trans_cd, "vroad")

    def active_trial(self, trans_cd: str) -> bool:
        """その引き継ぎコードの試練アイテム周回が進行中（支払い済み・結果なし）か。"""
        return self._active_menu(trans_cd, "trial")

    def active_any(self, trans_cd: str) -> bool:
        """その引き継ぎコードのお預かり型代行（Vロード／試練）が進行中か。
        メニューが違っても、同じアカウントを2つのジョブが同時に引き継ぐと
        セッションが競合するため、試練の注文では両方を見る。"""
        return self.active_vroad(trans_cd) or self.active_trial(trans_cd)

    def _active_menu(self, trans_cd: str, menu: str) -> bool:
        if not trans_cd:
            return False
        with self._lock:
            refs = list(self._d)
        for ref in refs:
            c = self.get(ref)
            if (c is not None and c.get("menu") == menu and c.get("paid")
                    and not c.get("outcome") and c.get("trans_cd") == trans_cd):
                return True
        return False

    def resumable_trial(self) -> list:
        """再開できる試練アイテム周回を (ref, 預かり) で返す：支払い済み・結果（outcome）なし。
        試練は1試合ごとに独立していて、再開時は所持数をサーバーから取り直して
        続きを回すため、再起動で止めっぱなしにしない（石垢と同じ扱い）。
        ただし大開放の有効期限が切れていれば、再開時にその理由で止まる。"""
        return [(ref, c) for ref, c in self.pending_paid() if c.get("menu") == "trial"]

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
            "・**🧪 試練アイテム周回**：試練大開放中のアカウントだけ。エナジー予算（10〜1000）と系統（全部／剛力／俊敏／技巧／心／印）を指定して周回します。"
            "料金は予算ティア（50/100/200/375/750）へ切り上げ（例：予算101は200ティア）。目安：エナジー100で約200アイテム分、全部・各100個は約750必要です\n"
            "\n"
            "**買い方**：メニューを選ぶ → （周回は引き継ぎコード＋パスワード、試練はそれに加えてエナジー予算と系統、石垢は目標エナジーを入れる）→ お支払い。"
            "引き継ぎ情報は暗号化して預かり、管理者だけが扱います。\n"
            "-# ⚠️ 代行中は、ご本人はログインしないでください（引き継ぎが外れます）。サブ垢推奨。\n"
            "-# ⚠️ KONAMI規約の都合でBANの可能性があり、その場合の責任は負えません。")


def queued_text(menu: str, cred: dict | None = None) -> str:
    text = (f"✅ お支払いを確認しました。**プロスピ代行（新）：{menu_label(menu)}** を受け付けました。\n"
            "順番に代行します。始まったら・終わったら、ここ（DM）でお知らせします。\n"
            "⚠️ 代行が終わるまで、ご本人はログインしないでください（引き継ぎが外れます）。")
    if menu == "trial":
        budget = energy_budget_of(cred)
        group = trial_group_label(trial_group_of(cred))
        text += (f"\n🧪 系統：{group}／エナジー予算：{budget}（{trial_tier_text(budget)}）。"
                 "試練大開放が切れていると開始できません。その場合はこのDMでお知らせします。")
    return text


def progress_text(menu: str, progress: dict | None = None) -> str:
    """周回中の進捗（DM用・短く）。progress は橋渡しからの payload（matches/wins/losses/draws/gift_energy）。
    石垢は energy/target が入ってくるので「エナジー 現在/目標」も出す。"""
    p = progress or {}
    text = (f"🔄 **プロスピ代行（新）：{menu_label(menu)}** を代行中です。"
            f"いま {p.get('matches', 0)}試合（勝ち {p.get('wins', 0)}・負け {p.get('losses', 0)}・引き分け {p.get('draws', 0)}）"
            f"・ギフトのエナジー +{p.get('gift_energy', 0)}。")
    if menu == "stone" and p.get("energy") is not None:
        text += f"エナジー {p.get('energy')}/{p.get('target') or STONE_TARGET_DEFAULT}。"
    if menu == "trial" and p.get("below") is not None:
        group = trial_group_label(str(p.get("trial_group") or TRIAL_GROUP_DEFAULT))
        text += (f"試練アイテム（{group}）は{p.get('target') or TRIAL_TARGET}個まであと{p.get('below')}種"
                 f"（いちばん少ないもので {p.get('min_count', 0)}個）。")
        if p.get("energy_budget") is not None:
            text += f"使用エナジー {p.get('energy_used', 0)}/{p.get('energy_budget')}。"
    return text + "終わったらまた連絡します。"


def trial_farming_text(res: dict | None = None) -> str:
    """試練アイテム周回がまだ終わっていないとき（経過は保存済みで、再開される）。"""
    r = res or {}
    cur = ""
    if r.get("below") is not None:
        cur = f"（{r.get('target') or TRIAL_TARGET}個に届いていないアイテムはあと{r.get('below')}種）"
    budget = ""
    if r.get("energy_budget") is not None:
        budget = f"使用エナジーは{r.get('energy_used', 0)}/{r.get('energy_budget')}です。"
    group = trial_group_label(str(r.get("trial_group") or TRIAL_GROUP_DEFAULT))
    return (f"🧪 **試練アイテム（{group}）を集めています**{cur}。{budget}"
            f"対象アイテムが{TRIAL_TARGET}個以上になるか、エナジー予算を使い切ったらお知らせします。\n"
            "試練大開放の有効時間内に終わらないときは、開放が切れた時点で止まります（経過は保存され、再開できます）。")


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
    if menu == "trial" and outcome:
        st = outcome.get("stats") or {}
        used = st.get("energy_used", outcome.get("energy_used"))
        budget = st.get("energy_budget", outcome.get("energy_budget"))
        energy = f"・使用エナジー {used}/{budget}" if budget is not None else ""
        group = trial_group_label(str(st.get("trial_group") or outcome.get("trial_group")
                                      or TRIAL_GROUP_DEFAULT))
        if st.get("stopped_reason") == "budget_exhausted":
            head += (f"消化 {st.get('matches', 0)}試合{energy}で、指定のエナジー予算を使い切りました。"
                     f"{TRIAL_TARGET}個に届いていないアイテムはあと{st.get('below', 0)}種"
                     f"（いちばん少ないもので {st.get('min_count', 0)}個）です。"
                     "続きは、予算を増やして再注文いただけます。\n")
        elif st.get("stopped_reason") == "energy_shortage":
            head += (f"消化 {st.get('matches', 0)}試合{energy}で、アカウントのエナジー残高が"
                     "足りなくなったため止まりました。"
                     "エナジーが貯まったら、再注文で続きから集められます。\n")
        else:
            head += (f"消化 {st.get('matches', 0)}試合{energy}・{group}の試練アイテム全{st.get('kinds', 0)}種が"
                     f"{TRIAL_TARGET}個以上になりました。\n")
    head += "よければ下の「⭐ 感想を書く」から実績に感想をいただけると嬉しいです。"
    return head


def failed_text(outcome: dict | None = None) -> str:
    err = str((outcome or {}).get("error") or "")
    if "大開放" in err:
        return ("⚠️ 試練大開放が有効ではありませんでした。ゲーム内で試練大開放を有効にしてから、"
                "もう一度ご注文ください（チケットは代行では使いません）。\n"
                "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")
    if "エナジー残高" in err or "エナジーが足り" in err:
        return ("⚠️ アカウントのエナジー残高が足りませんでした。"
                "エナジーが貯まってから、予算を残高以内にして再注文してください。\n"
                "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")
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
