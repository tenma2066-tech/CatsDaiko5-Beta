"""🎵 プロセカ（プロジェクトセカイ カラフルステージ！ feat. 初音ミク）代行
（パネル「🎵 プロセカ代行」）：注文・引き継ぎ情報の預かり・表示の文。

ボク殺3（boku.py）と同じ形の product 注文＋ボット側実行。実行エンジンは
discord_free/proseka_engine.py（試作 proseka-bot のエンジンを移植）。

- 引き継ぎ情報（引き継ぎID・パスワード）は、注文台帳（app.py）には入れない。
  AES-GCM で暗号化して別ファイルに保存し、管理者だけが見られる。
  鍵はデータ用フォルダの proseka.key（権限600・リポジトリ外）。
- 引き継ぎIDは発行後 **24時間で失効** する（2026-10-30 の仕様変更）。
  注文の直前に発行してもらう運用とし、預かった時刻（発行の目安）も一緒に控える。
- 料金は pricing.PRICES の proseka_* キー（管理パネルの「✏️ 料金を変える」= price_set で設定する）。
  コードには金額を書かない。未設定（0円）の間は /api/proseka/order が注文を断る。
- エンジンの自動実行は既定オフ（PROSEKA_ENGINE_ON=1 で有効）。オフの間は
  「受付済み・手作業待ち」として管理者に届く。自動実行でも PROSEKA_LIVE=1 で
  なければモック実行（ドライラン）になり、結果には必ずその旨が付く。
- 全曲FCはサーバー側スコア突合が未検証のため、受付スイッチ（PROSEKA_FC_ON=1）が
  入るまで注文自体を受け付けない（安全側）。
- クリスタル回収は「報酬回収型」：ストーリー等の正規報酬を回収する代行で、
  クリスタルを直接追加するものではない（商品説明にも明記する）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time

INHERIT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,32}$")   # 引き継ぎID（形式の細部は未確定のため緩めに受ける）
PASSWORD_RE = re.compile(r"^\S{4,32}$")                # 引き継ぎパスワード（同上）

KINDS = ("existing", "new")
KIND_LABELS = {"existing": "既存アカウント", "new": "新規作成"}

INHERIT_TTL = 24 * 3600     # 引き継ぎIDの有効期限（発行後24時間・2026-10-30 仕様変更）

# メニュー：key → (プルダウンの表示, 短い名前（注文の要約用）, 説明)。key は proseka_engine.MENU と同じ。
MENU_ORDER = ("story_all", "crystal_collect", "live_clear_all", "live_fc_all",
              "music_purchase_all", "reward_collect", "pool_check", "new_account")
MENUS = {
    "story_all": ("🎵 ストーリー完読", "ストーリー完読", "未読のストーリー（メイン/イベント/スペシャル/カード）を全て既読にします"),
    "crystal_collect": ("💎 クリスタル回収（報酬回収型）", "クリスタル回収", "ストーリー・ミッション等の正規報酬を回収してクリスタルを貯めます（直接追加ではありません）"),
    "live_clear_all": ("🎼 全曲クリア", "全曲クリア", "未クリアの譜面を全てクリアします（スコア算出の検証が済んだ範囲で実行）"),
    "live_fc_all": ("🌈 全曲FC", "全曲FC", "未FCの譜面を全てフルコンボにします（検証中のため受付は停止中）"),
    "music_purchase_all": ("🛒 楽曲全購入", "楽曲全購入", "楽曲ショップで買える未所持の楽曲を全て購入します（ミュージックカードを消費）"),
    "reward_collect": ("🎁 報酬一括回収", "報酬回収", "プレゼント・達成済みミッション・ログインボーナスを確認して受け取ります"),
    "pool_check": ("🔍 残りプール確認", "プール確認", "あと何個クリスタルを回収できるか（残り報酬プール）を調べます"),
    "new_account": ("🆕 新規アカウント作成", "新規作成", "新しいアカウントを作ります（他のメニューと組み合わせると、適用した状態でお渡し）"),
}


def price_key(menu: str) -> str:
    return "proseka_" + menu


def engine_on() -> bool:
    """自動実行を繋いでいるか（既定オフ＝オーナー手作業）。"""
    return os.environ.get("PROSEKA_ENGINE_ON", "") == "1"


def live_on() -> bool:
    """実通信ゲート（既定オフ。オフの間の自動実行はモック＝ドライラン）。"""
    return os.environ.get("PROSEKA_LIVE", "") == "1"


def fc_enabled() -> bool:
    """全曲FCの受付スイッチ（既定オフ。検証が済むまで受け付けない）。"""
    return os.environ.get("PROSEKA_FC_ON", "") == "1"


def menu_label(menu: str) -> str:
    return MENUS.get(menu, ("プロセカ代行", "", ""))[0]


def menus_label(menus) -> str:
    return "・".join(MENUS[m][0] for m in MENU_ORDER if m in (menus or [])) or "プロセカ代行"


def menus_short(menus) -> str:
    return "・".join(MENUS[m][1] for m in MENU_ORDER if m in (menus or [])) or "プロセカ代行"


def menu_option(menu: str) -> tuple[str, str]:
    """プルダウン1行分：(値段つきラベル, 説明)。値段は pricing.PRICES（料金の変更も反映）から。"""
    import pricing
    label, _short, desc = MENUS[menu]
    price = int(pricing.PRICES.get(price_key(menu), 0) or 0)
    suffix = f"{price:,}円" if price > 0 else "料金未設定"
    if menu == "live_fc_all" and not fc_enabled():
        suffix += "・受付停止中"
    return f"{label}（{suffix}）", desc


def check_order(menus, kind: str, inherit_id: str = "", password: str = "") -> str:
    """注文の中身を確かめる。問題があれば理由、なければ ""。"""
    picked = [m for m in (menus or []) if m in MENUS]
    if not picked:
        return "メニューを選んでください。"
    if kind not in KINDS:
        return "アカウントの種類を選んでください。"
    if "live_fc_all" in picked and not fc_enabled():
        return "全曲FCは検証中のため、いまは受け付けていません。他のメニューを選んでください。"
    if kind == "existing":
        if "new_account" in picked:
            return "「新規アカウント作成」は、新規作成のときだけ選べます。"
        if not INHERIT_ID_RE.match(str(inherit_id or "").strip()):
            return "引き継ぎIDを確認してください。ゲーム内の「引き継ぎ」設定で発行したIDを入れてください。"
        if not PASSWORD_RE.match(str(password or "").strip()):
            return "引き継ぎパスワードを確認してください。引き継ぎ設定で決めたパスワードを入れてください。"
    if kind == "new" and "new_account" not in picked:
        return "新規作成のときは「🆕 新規アカウント作成」を選んでください（他のメニューと組み合わせOK）。"
    return ""


def inherit_remaining_text(cred: dict, now: float | None = None) -> str:
    """引き継ぎIDの残り時間の目安（預かった時刻＝発行直後という前提の目安表示）。"""
    now = time.time() if now is None else now
    issued = float(cred.get("issued_at") or cred.get("at") or now)
    remain = INHERIT_TTL - (now - issued)
    if remain <= 0:
        return "⚠️ 引き継ぎIDの有効期限（24時間）が過ぎている可能性があります。再発行をお願いしてください。"
    h, m = divmod(int(remain // 60), 60)
    return f"引き継ぎIDの残り時間の目安：約{h}時間{m}分（発行後24時間で失効）"


# ---------------------------------------------------------------- 引き継ぎ情報の預かり（暗号化・リポジトリ外）
class CredStore:
    """注文の参照（ref）→ 引き継ぎ情報・結果。AES-GCM で暗号化して保存。鍵はデータ用フォルダ。
    path が None なら覚えるだけ（テスト用）。結果（outcome）には、新規作成のときだけ新しいアカウント情報が入る。"""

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
        keyfile = os.path.join(os.path.dirname(path) or ".", "proseka.key")
        os.makedirs(os.path.dirname(keyfile) or ".", exist_ok=True)
        try:
            with open(keyfile, "rb") as f:
                key = f.read()
            if len(key) != 32:
                raise ValueError("proseka.key の長さが正しくありません（壊れている可能性。上書きしません）")
        except FileNotFoundError:   # 無いときだけ作る。読めないときは上書きしない＝預かり情報を読めなくしない
            key = AESGCM.generate_key(bit_length=256)
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
        return AESGCM(key)

    def _enc(self, obj: dict) -> str:
        n = secrets.token_bytes(12)
        c = self._aes.encrypt(n, json.dumps(obj).encode("utf-8"), b"proseka")
        return base64.b64encode(n + c).decode("ascii")

    def _dec(self, blob: str) -> dict:
        raw = base64.b64decode(blob)
        return json.loads(self._aes.decrypt(raw[:12], raw[12:], b"proseka").decode("utf-8"))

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

    def put(self, ref: str, uid: int, kind: str, menus, inherit_id: str = "", password: str = "") -> None:
        with self._lock:
            now = time.time()
            obj = {"uid": int(uid), "kind": kind, "menus": list(menus or []),
                   "inherit_id": str(inherit_id or ""), "password": str(password or ""),
                   "at": now, "issued_at": now, "paid": False, "order": "", "outcome": None}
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
        """実行の結果を控える（新規作成なら新しいアカウント情報も）。"""
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["outcome"] = dict(outcome)
                c["outcome_at"] = time.time()
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

    def clear_outcome(self, ref: str) -> None:
        """結果を取り消す（WAFトークン提出後の再開など）。"""
        with self._lock:
            c = self.get(ref)
            if c is not None:
                c["outcome"] = None
                self._d[ref] = self._enc(c) if self._aes else c
                self._save()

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
DONE_KEEP = 30 * 86400      # 結果（新規アカウントの情報）を受け取り直せる長さ


# ---------------------------------------------------------------- 表示の文
def panel_text() -> str:
    return ("## 🎵 プロセカ 代行（プロジェクトセカイ）\n"
            "引き継ぎID・パスワードをお預かりして、選んだメニューを代わりに適用します。\n"
            "\n"
            "**買い方**：メニューを選ぶ（複数OK）→ アカウントの種類（お持ちのもの／新規作成）→ お支払い。\n"
            "・**既存アカウント**：ゲーム内の「引き継ぎ」設定で発行した引き継ぎIDとパスワードが必要です。"
            "引き継ぎ情報は暗号化して預かり、管理者だけが扱います。\n"
            "・**新規作成**：新しいアカウントを作って、メニューを適用した状態でお渡しします。\n"
            "・**💎 クリスタル回収は「報酬回収型」**です。ストーリー等の正規報酬を回収して貯める代行で、"
            "クリスタルを直接追加するものではありません。\n"
            "\n"
            "-# ⚠️ **引き継ぎIDは発行後24時間で失効します**。必ず、注文の直前に発行してください"
            "（先に発行すると、作業のときに切れていることがあります）。\n"
            "-# ⚠️ 代行が終わるまで、ゲームにログインしないでください（引き継ぎが外れることがあります）。")


def queued_text(kind: str, menus) -> str:
    who = "新規アカウントを作成して" if kind == "new" else ""
    return (f"✅ お支払いを確認しました。**プロセカ代行（{menus_label(menus)}）**を受け付けました。\n"
            f"順番に{who}代行します。終わったら、ここ（DM）でお知らせします。\n"
            "⚠️ 代行が終わるまで、ゲームにログインしないでください。")


def outcome_summary(outcome: dict) -> str:
    """実行結果の内訳を、お客さんに見せられる範囲で1行ずつにする（秘密情報は含めない）。"""
    lines = []
    for menu, r in (outcome.get("menus") or {}).items():
        if not isinstance(r, dict):
            continue
        name = MENUS.get(menu, (menu, menu, ""))[1]
        if "jewel_gained" in r:
            lines.append(f"・{name}：{r.get('executed', 0)}話を既読化（クリスタル +{r.get('jewel_gained', 0)}）")
        elif "pool_confirmed" in r and "story_executed" in r:
            lines.append(f"・{name}：ストーリー{r.get('story_executed', 0)}話＋報酬回収（回収可能プール約{r.get('pool_confirmed', 0)}）")
        elif "done" in r and "planned" in r:
            lines.append(f"・{name}：{r.get('done', 0)}/{r.get('planned', 0)}譜面")
        elif "candidates" in r:
            lines.append(f"・{name}：対象{r.get('candidates', 0)}曲（購入 {r.get('bought', 0)}曲）")
        elif "current_jewel" in r:
            lines.append(f"・{name}：現在 {r.get('current_jewel')}／回収可能 約{r.get('pool_confirmed', 0)}（未確定込み 約{r.get('pool_with_unconfirmed', 0)}）")
        elif "presents" in r:
            lines.append(f"・{name}：プレゼント{r.get('presents', 0)}件・ミッション{r.get('missions', 0)}件")
    return "\n".join(lines)


def done_text(menus, outcome: dict | None = None) -> str:
    head = (f"✅ **プロセカ代行（{menus_label(menus)}）**が完了しました。ありがとうございました！\n"
            "ゲームを起動して、反映されているかご確認ください。\n")
    if outcome and outcome.get("dry_run"):
        head = ("🧪 **【ドライラン】プロセカ代行（" + menus_label(menus) + "）**のテスト実行が完了しました。\n"
                "これはモックでの実行で、実際のアカウントには反映されていません。\n")
    summary = outcome_summary(outcome or {})
    if summary:
        head += summary + "\n"
    head += "よければ下の「⭐ 感想を書く」から実績に感想をいただけると嬉しいです。"
    return head


def needs_human_text() -> str:
    """CAPTCHA（AWS WAF）で止まったときの案内。自動突破はしない。"""
    return ("⏸ **画像認証（CAPTCHA）で止まりました**。\n"
            "ゲーム側の安全確認のため、自動では進められません（自動突破はしません）。\n"
            "管理者に知らせました。管理者の案内に沿って、ブラウザで画像認証を解いて"
            "出てきたトークンをお渡しください。受け取り次第、続きから再開します。\n"
            "-# 引き継ぎIDには有効期限（発行後24時間）があります。再開が遅れる場合は、再発行をお願いすることがあります。")


def failed_text(status: str) -> str:
    if status == "needs_human":
        return needs_human_text()
    if status == "inherit_unconfirmed":
        return ("⚠️ 引き継ぎでのログイン方法がまだ確定していないため、自動では進められませんでした。\n"
                "セーブは元のままです。管理者に知らせました。対応しますので、少しお待ちください。")
    if status == "score_basis_unset":
        return ("⚠️ スコアの計算条件がまだ検証できていないため、安全のため実行を止めました。\n"
                "セーブは元のままです。管理者に知らせました。対応しますので、少しお待ちください。")
    if status == "fc_disabled":
        return ("⚠️ 全曲FCは検証中のため受け付けを止めています。\n"
                "管理者に知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")
    if status == "master_missing":
        return ("⚠️ 作業に必要なデータの準備ができていないため、実行できませんでした。\n"
                "管理者に知らせました。対応しますので、少しお待ちください。")
    return ("⚠️ 代行でエラーが発生し、セーブは元のままです。\n"
            "引き継ぎID・パスワードが合っているか（有効期限が切れていないか）ご確認ください。\n"
            "管理者にも知らせました（「🎫 お問い合わせ」からもご連絡いただけます）。")


def new_failed_text() -> str:
    return ("⚠️ 新規アカウントの作成に失敗しました。\n"
            "管理者に知らせました。対応しますので、少しお待ちください（「🎫 お問い合わせ」からもご連絡いただけます）。")


def new_secret_text(outcome: dict) -> str:
    """新規作成の結果（本人にだけ渡す。感想を書くまで見せない＝bot.result_view のゲート経由）。"""
    lines = ["🆕 **プロセカ 新規アカウント**",
             f"ユーザーID：`{outcome.get('user_id', '')}`"]
    if outcome.get("password"):
        lines.append(f"引き継ぎパスワード：`{outcome.get('password', '')}`")
    if outcome.get("inherit_setup_pending"):
        lines.append("引き継ぎパスワードの設定方法は、管理者から別途ご案内します。")
    if outcome.get("dry_run"):
        lines.append("-# 🧪 ドライランのモックアカウントです（実在しません）。")
    lines.append("-# ⚠️ この情報は大切に保管してください。")
    return "\n".join(lines)


def result_line(res: dict) -> str:
    return ("🎵 **プロセカ代行**を受け付けました。\n"
            "進み具合・結果は「🔄 自分の状況」から確認できます。")
