"""ぷにぷに代行（お店の3つ目の大メニュー）の実行部分。

にゃんこ代行が `engine.py`、ツムツム代行が `tsum_service.py` の位置にあるのと同じ。
ゲーム（妖怪ウォッチぷにぷに）との実際のやり取りは `puni_engine/` に置いた
素のスクリプト群（配布v2・未改変）が行う。

- `puni_engine/` は依頼主の Discord 版から持ってきたもので、中身は変えない。
- 実行時に書き込むファイル（udkey／ログ／マスタキャッシュ）は
  `PUNI_DATA_DIR`（既定：`/data/puni`、無ければ `instance/puni`）に置く。
  リポジトリの中には書き込まない。
- アカウント情報（メールアドレス・パスワード・捨てメール）はログに出さない。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENGINE_SOURCE = os.path.join(_HERE, "puni_engine")
_ENGINE_FILES = ("ywp_auto.py", "ywp_master.py", "proxy_pool.py", "settings.json")
_ENGINE_DATA = "data"

_core = None
_core_lock = threading.Lock()


def data_dir() -> str:
    """実行時に書き込む場所。Fly/VPS では /data（永続ボリューム）の下。"""
    configured = os.environ.get("PUNI_DATA_DIR", "").strip()
    if configured:
        return os.path.abspath(configured)
    if os.path.isdir("/data"):
        return "/data/puni"
    return os.path.join(_HERE, "instance", "puni")


def engine_dir() -> str:
    return os.path.join(data_dir(), "engine")


def _needs_copy(src: str, dst: str) -> bool:
    """コピーが要るか。存在しない／サイズ違い／ソースが新しい のいずれか。
    mtime だけに頼らない（/data 永続時の時刻ズレ対策・P-13）。"""
    if not os.path.exists(dst):
        return True
    try:
        ss, ds = os.stat(src), os.stat(dst)
    except OSError:
        return True
    return ss.st_size != ds.st_size or ss.st_mtime > ds.st_mtime


def _atomic_copy(src: str, dst: str) -> None:
    """同じディレクトリに一時ファイルで書いてから os.replace で差し替える。
    他プロセスが読み込み中でも半端なファイルを見せない（P-12）。"""
    import tempfile
    d = os.path.dirname(dst)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    os.close(fd)
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _prepare_engine() -> str:
    """素のスクリプトを書き込める場所へ写す（更新されていれば上書きする）。
    スクリプトは自分の隣に状態ファイル（udkeys.json 等）を作るため、
    リポジトリの中では動かさない。

    worker は別プロセスで同時に起動しうるので、fcntl のファイルロックで
    1プロセスずつ準備する（プロセス内の threading.Lock では守れない・P-12）。"""
    import fcntl
    dest = engine_dir()
    os.makedirs(dest, mode=0o700, exist_ok=True)
    lock_path = os.path.join(dest, ".prepare.lock")
    with open(lock_path, "a") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        for name in _ENGINE_FILES:
            src = os.path.join(_ENGINE_SOURCE, name)
            dst = os.path.join(dest, name)
            if not os.path.isfile(src):
                raise RuntimeError(f"ぷにぷにの実行ファイルがありません: {name}")
            if _needs_copy(src, dst):
                _atomic_copy(src, dst)
        src_data = os.path.join(_ENGINE_SOURCE, _ENGINE_DATA)
        dst_data = os.path.join(dest, _ENGINE_DATA)
        os.makedirs(dst_data, exist_ok=True)
        if os.path.isdir(src_data):
            for name in os.listdir(src_data):
                s = os.path.join(src_data, name)
                d = os.path.join(dst_data, name)
                if not os.path.isfile(s):
                    continue
                # map_names.json / current_event.json は実行中に更新されうるので上書きしない
                if name in ("map_names.json", "current_event.json", "master_cache.json") and os.path.exists(d):
                    continue
                if _needs_copy(s, d):
                    _atomic_copy(s, d)
    return dest


def core():
    """`puni_engine.ywp_auto` を読み込んで返す（最初の1回だけ準備する）。"""
    global _core
    if _core is not None:
        return _core
    with _core_lock:
        if _core is None:
            dest = _prepare_engine()
            if dest not in sys.path:
                sys.path.insert(0, dest)
            import ywp_auto  # type: ignore
            _core = ywp_auto
    return _core


# ---------------------------------------------------------------- メニュー表
# value が入っているメニューは数量入力が要る。min/max は安全上限。
MENUS = {
    "puni_account":     {"label": "アカウント作成（LEVEL5 ID）", "price": "puni_account",
                         "value": (1, 20), "unit": "件",
                         "desc": "LEVEL5 IDを自動作成。メールとパスワードをお渡し。",
                         "order": 10},
    "puni_aged":        {"label": "久垢作成", "price": "puni_aged",
                         "value": (1, 10), "unit": "件",
                         "desc": "アカウント作成＋初回ステージをクリア済みでお渡し。",
                         "order": 20},
    "puni_farm":        {"label": "自動周回", "price": "puni_farm_10",
                         "value": (1, 300), "unit": "周",
                         "desc": "指定ステージを指定回数まで自動周回（ひとだま自動補充）。",
                         "order": 30},
    "puni_unlimited":   {"label": "回し放題代行", "price": "puni_hour",
                         "value": (1, 6), "unit": "時間",
                         "desc": "指定時間ステージを回し続けます（1時間単位・最大6h）。",
                         "order": 40},
    "puni_hitodama":    {"label": "ひとだま補充", "price": "puni_hitodama",
                         "value": (50, 9999), "unit": "個",
                         "desc": "Yマネーで指定個数までひとだまを補充。",
                         "order": 50},
    "puni_coin_gacha":  {"label": "コインガチャ回し切り", "price": "puni_coin_gacha",
                         "desc": "開催中の「まわし放題ガチャ」を回し切り。",
                         "order": 60},
    "puni_deck":        {"label": "最強編成にする", "price": "puni_deck",
                         "desc": "手持ちの攻撃力が高い5体に編成し直し。",
                         "order": 25},   # 周回より前に実行（周回は現在の編成で戦うため）
    "puni_coin_gacha_normal": {"label": "通常コインガチャ回し切り", "price": "puni_coin_gacha_normal",
                               "desc": "手持ちコインで通常ガチャを引く（最大30回）。",
                               "order": 61},
    "puni_missions":    {"label": "ミッション報酬まとめ受取", "price": "puni_missions",
                         "desc": "受け取れるミッション報酬をまとめて受け取り。",
                         "order": 62},
    "puni_presents":    {"label": "プレゼント（郵便）まとめ受取", "price": "puni_presents",
                         "desc": "受け取れる郵便をまとめて受け取り。",
                         "order": 63},
    "puni_level_open":  {"label": "編成妖怪のレベル上限解放", "price": "puni_level_open",
                         "desc": "編成中の妖怪のレベル上限を Yマネーで解放。",
                         "order": 65},
    "puni_stage_clear": {"label": "ステージクリア（単発）", "price": "puni_stage_clear",
                         "desc": "指定ステージを1回クリア。",
                         "order": 70},
}

# 長時間メニュー：回し放題（時間制）と、この周数以上の自動周回。
# 長時間の実行は、専用の実行枠で動かす（数分で終わるほかの注文を待たせない）。app.py の「長時間レーン」。
LONG_FARM_LAPS = 50


def is_long(menus, qty: dict | None) -> bool:
    """この注文は長時間になるか（回し放題、または LONG_FARM_LAPS 周以上の自動周回）。"""
    menus = list(menus or [])
    if "puni_unlimited" in menus:
        return True
    try:
        return "puni_farm" in menus and int((qty or {}).get("puni_farm", 0) or 0) >= LONG_FARM_LAPS
    except (TypeError, ValueError):
        return False


# 1つの注文で選べないもの（新規垢を作るメニューは単独）
SOLO_MENUS = ("puni_account", "puni_aged")

# ステージIDの入力が要るメニュー（menus 配列と別に stage: {menu: id} で受ける）
STAGE_MENUS = ("puni_farm", "puni_unlimited", "puni_stage_clear")
STAGE_ID_MIN = 1_000_000
STAGE_ID_MAX = 99_999_999

MODES = ("email", "new")
MODE_LABELS = {"email": "メールアドレスでログイン",
               "new":   "新しいアカウントを作る"}


def menu_label(key: str) -> str:
    menu = MENUS.get(key)
    return menu["label"] if menu else str(key)


def needs_value(key: str) -> bool:
    return "value" in MENUS.get(key, {})


def value_limits(key: str):
    return MENUS.get(key, {}).get("value")


def needs_stage(key: str) -> bool:
    return key in STAGE_MENUS


def sort_menus(keys) -> list:
    """アカウント系→周回→ひとだま→ガチャ→単発 の順で並べる。"""
    known = [k for k in keys if k in MENUS]
    return sorted(dict.fromkeys(known), key=lambda k: MENUS[k]["order"])


MAX_DIGITS = 12   # 数量・ステージIDとして受け付ける桁数（これより長い数字は、変換せずに断る）


def _safe_message(exc: Exception) -> str:
    """お客さんの画面に出すエラー文。通信ライブラリの例外には接続先のURLやトークンが入ることがあるので、
    URL と長い英数字の並びは伏せる。"""
    text = re.sub(r"https?://\S+", "（URL）", str(exc))
    text = re.sub(r"[A-Za-z0-9+/=_-]{24,}", "（省略）", text)
    return text[:200]


def validate_order(menus, qty: dict, stages: dict | None = None):
    """画面から来た内容を検査する。戻り値は (並べ替えたメニュー, 数量, ステージID, エラー文)。
    stages … STAGE_MENUS 用の {メニューkey: ステージID} 辞書。"""
    picked = sort_menus(menus)
    if not picked:
        return [], {}, {}, "ぷにぷに代行のメニューを選んでください。"
    solo = [k for k in picked if k in SOLO_MENUS]
    if solo and len(picked) > 1:
        return [], {}, {}, f"「{menu_label(solo[0])}」はほかのメニューと同時に選べません。"
    clean_qty: dict = {}
    for key in picked:
        limits = value_limits(key)
        if not limits:
            continue
        raw = str((qty or {}).get(key, "")).strip()
        if raw == "":
            return [], {}, {}, f"「{menu_label(key)}」の数量を入力してください。"
        if not (raw.isascii() and raw.isdigit()) or len(raw) > MAX_DIGITS:
            return [], {}, {}, f"「{menu_label(key)}」の数量は0以上の整数（半角）で入力してください。"
        num = int(raw)
        low, high = limits
        if num < low or num > high:
            return [], {}, {}, f"「{menu_label(key)}」は {low:,}〜{high:,} の範囲で入力してください。"
        clean_qty[key] = num
    clean_stage: dict = {}
    for key in picked:
        if not needs_stage(key):
            continue
        raw = str((stages or {}).get(key, "")).strip()
        if raw == "":
            return [], {}, {}, f"「{menu_label(key)}」のステージIDを入力してください。"
        if not (raw.isascii() and raw.isdigit()) or len(raw) > MAX_DIGITS:
            return [], {}, {}, f"「{menu_label(key)}」のステージIDは半角の整数で入力してください。"
        sid = int(raw)
        if sid < STAGE_ID_MIN or sid > STAGE_ID_MAX:
            return [], {}, {}, (f"「{menu_label(key)}」のステージIDは "
                                f"{STAGE_ID_MIN:,}〜{STAGE_ID_MAX:,} の範囲で入力してください。")
        clean_stage[key] = sid
    return picked, clean_qty, clean_stage, ""


import re as _re

# メールアドレスの実用的な検査（RFC 完全準拠は狙わない。打ち間違いと不正入力を弾く）。
_EMAIL_RE = _re.compile(r"^[^@\s]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,}$")


def valid_email(email: str) -> bool:
    """メールアドレスとして妥当か。制御文字・空白・@ の欠落・ドメイン不備を弾く。"""
    s = str(email or "")
    if not (1 <= len(s) <= 254):
        return False
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in s):
        return False
    if ".." in s:
        return False
    return bool(_EMAIL_RE.match(s))


def check_account(mode: str, email: str, password: str):
    """アカウント入力の検査。戻り値はエラー文（問題なければ空文字）。"""
    if mode not in MODES:
        return "アカウントの入力方法を選んでください。"
    if mode == "new":
        return ""
    if not email or not password:
        return "メールアドレスとパスワードを入力してください。"
    if not valid_email(email):
        return ("メールアドレスの形式が正しくありません"
                "（例：name@example.com）。半角で入力してください。")
    if len(password) > 128:
        return "パスワードが長すぎます。"
    return ""


def pricing_units(menus, qty: dict) -> list[tuple[str, int]]:
    """料金計算に使う「メニューごとの件数」。戻り値は (PRICES のキー, 件数) の列。
    - puni_farm は 10周ごとに1件（切り上げ）
    - puni_unlimited は 60分ごとに1件（切り上げ）
    - ほかは量に関係なく1件
    料金そのものは pricing.compute_puni_amount が PRICES を掛けて出す。
    """
    out: list[tuple[str, int]] = []
    for key in sort_menus(menus):
        menu = MENUS[key]
        price_key = menu["price"]
        if key == "puni_farm":
            laps = int((qty or {}).get(key, 0) or 0)
            units = (laps + 9) // 10
        elif key == "puni_unlimited":
            # 入力は時間単位。1時間 = 1件（puni_hour の料金）。入力と課金の単位を一致させる（P-09）
            units = int((qty or {}).get(key, 0) or 0)
        elif key in ("puni_account", "puni_aged"):
            units = int((qty or {}).get(key, 1) or 1)
        else:
            units = 1
        out.append((price_key, max(1, units)))
    return out


# ---------------------------------------------------------------- 実行
class _Progress:
    """ゲーム側の進捗を、お店のジョブ表示に流すための入れ物。"""

    def __init__(self, sink=None):
        self._sink = sink
        self.last = ""

    def update(self, step, text, force=False):
        self.last = str(text)
        if self._sink is not None:
            try:
                self._sink(int(step or 0), str(text))
            except Exception:  # noqa: BLE001  表示で本処理を止めない
                pass


def _mask_email(value: str) -> str:
    s = str(value or "")
    if "@" not in s:
        return "*" * len(s)
    local, _, domain = s.partition("@")
    return (local[:1] + "*" * max(0, len(local) - 1)) + "@" + domain


# バトルのリザルトコード。bot.py の同名定数と同じ。
FATAL_CODES = (202, 30)   # これが出たら打ち切る（データ異常など）
VERSION_CODES = (20,)     # アプリのバージョンが古い（ゲーム更新後・APPVER更新待ち）
TOKEN_CODES = (32,)       # token ズレ。再ログインで復帰を試みる
# 何度やっても同じ結果になるステージの拒否。再試行せず、理由を添えてすぐ止める（2026-12-08）
STAGE_CODES = {100: "このステージIDはゲームにありません（番号の打ち間違い・古いイベントの番号など）",
               1303: "このステージのイベントは終了しています"}
BATTLE_RETRY = 3          # 連続エラー時の再試行回数
RETRY_WAIT = 4.0          # 再試行の間隔（秒）


class _ActionPartial(RuntimeError):
    """メニューの途中まで実際に提供できた状態での失敗（周回を数周こなした後の致命エラー等）。
    すでに提供済みなので、呼び出し側は「自動再実行」ではなく管理者対応に回す（P-02）。"""

    def __init__(self, message: str, delivered: int):
        super().__init__(message)
        self.delivered = int(delivered)

# 久垢作成でクリアさせるステージ（engine の settings.json → 既定 1001001）。
AGED_STAGE_ID = int(os.environ.get("PUNI_AGED_STAGE_ID", "0") or 0)

# LEVEL5 ID 登録フロー（bot.py 由来）。
_L5_REG_URL = "https://auth.level5-id.com/user_registration?locale=ja"
_L5_VERIFY_SUBJECT = "［LEVEL5 ID］アカウント新規登録用URL送付のお知らせ"
_GM_API_URL = "https://api.guerrillamail.com/ajax.php"
_PASSWORD_LEN = 10
_MAIL_WAIT_TIMEOUT = 120.0
_MAIL_POLL_INTERVAL = 5.0
_PLAYER_NAME_MAX = 16
_BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) "
                   "Gecko/20100101 Firefox/126.0"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "ja,en-US;q=0.7,en;q=0.3",
    "Content-Type": "application/x-www-form-urlencoded",
    "Upgrade-Insecure-Requests": "1",
}


def _login_proxy() -> str | None:
    """ログイン・アカウント作成（IPで弾かれやすい部分）を通すプロキシ（任意）。
    SOCKS/HTTP どちらも可。未設定ならサーバーの固定IPで直接つなぐ。
    ツムツムの TSUM_SOCKS_URL と同じ役割（PUNI_SOCKS_URL）。"""
    return (os.environ.get("PUNI_SOCKS_URL") or os.environ.get("PUNI_PROXY") or "").strip() or None


def _game_api_proxy() -> str | None:
    """周回などゲームAPIの多量通信を通すプロキシ。
    既定は直結（1件で数十〜数百回叩くため）。PUNI_TOR_GAME_API=1 のときだけ
    ログインと同じ出口を通す。ツムツムの tor_game_api と同じ考え方。"""
    if os.environ.get("PUNI_TOR_GAME_API", "") not in ("", "0"):
        return _login_proxy()
    return None


def _set_client_egress(c_mod, client, proxy: str | None) -> None:
    """ログイン済み Client の以後の通信の出口を切り替える。
    ゲームAPI段ではログイン用プロキシから直結（または専用設定）へ移す。"""
    try:
        client._px = c_mod.normalize_proxy(proxy)
    except Exception:  # noqa: BLE001  出口の切替失敗で本処理を止めない
        pass


def _aged_stage(c) -> int:
    """久垢作成でクリアさせるステージID。env 優先、無ければ engine の settings.json、
    それも無ければ 1001001。"""
    if AGED_STAGE_ID:
        return AGED_STAGE_ID
    try:
        import json
        with open(os.path.join(engine_dir(), "settings.json"), encoding="utf-8") as f:
            v = int(json.load(f).get("AGED_STAGE_ID") or 0)
            if v:
                return v
    except (OSError, ValueError, TypeError):
        pass
    return 1001001


def _gen_password(length: int = _PASSWORD_LEN) -> str:
    """暗号的に安全な乱数でパスワードを作る（P-14）。英大・英小・数字を必ず1つ以上含める。"""
    import secrets
    import string
    lowers, uppers, digits = string.ascii_lowercase, string.ascii_uppercase, string.digits
    pool = lowers + uppers + digits
    length = max(length, 8)
    while True:
        pw = "".join(secrets.choice(pool) for _ in range(length))
        if any(c in lowers for c in pw) and any(c in uppers for c in pw) and any(c in digits for c in pw):
            return pw


def _random_player_name() -> str:
    import secrets
    import string
    return "ぷに" + "".join(secrets.choice(string.digits) for _ in range(4))


def _find_auth_token(html: str) -> str | None:
    import re
    for pat in (r'name="authenticity_token"[^>]*value="([^"]+)"',
                r'value="([^"]+)"[^>]*name="authenticity_token"',
                r'name="csrf-token"\s+content="([^"]+)"',
                r'content="([^"]+)"[^>]*name="csrf-token"'):
        m = re.search(pat, html)
        if m:
            return m.group(1)
    return None


class _GuerrillaMail:
    """GuerrillaMail 公式API（api.guerrillamail.com/ajax.php）の最小ラッパー。
    bot.py の非同期版を requests で同期に書き直したもの。"""

    def __init__(self, session):
        self.session = session
        self.sid_token = None
        self.address = None

    def _call(self, func: str, **params) -> dict:
        params["f"] = func
        params.setdefault("ip", "127.0.0.1")
        params.setdefault("agent", "guerrillamail-api-client")
        if self.sid_token:
            params.setdefault("sid_token", self.sid_token)
        r = self.session.get(_GM_API_URL, params=params, timeout=30)
        try:
            data = r.json()
        except ValueError:
            raise RuntimeError(f"捨てメールAPIの応答が不正です（status={r.status_code}）")
        if not isinstance(data, dict):
            raise RuntimeError(f"捨てメールAPIの応答が不正です（status={r.status_code}）")
        if data.get("sid_token"):
            self.sid_token = data["sid_token"]
        return data

    def create_address(self) -> str:
        data = self._call("get_email_address")
        self.address = (data.get("email_addr") or "").strip()
        if not self.address:
            raise RuntimeError("捨てメールアドレスを取得できませんでした")
        return self.address

    def check_email(self) -> list:
        return self._call("check_email", seq=0).get("list") or []

    def fetch_body(self, mail_id) -> str:
        return self._call("fetch_email", email_id=str(mail_id)).get("mail_body") or ""


def _wait_verification_email(gm: _GuerrillaMail) -> str | None:
    import time
    time.sleep(10)
    deadline = time.time() + _MAIL_WAIT_TIMEOUT
    while True:
        try:
            items = gm.check_email()
        except Exception:  # noqa: BLE001
            items = []
        for it in items:
            if not isinstance(it, dict) or (it.get("mail_subject") or "") != _L5_VERIFY_SUBJECT:
                continue
            mail_id = it.get("mail_id") or it.get("guid")
            if not mail_id:
                continue
            try:
                body = gm.fetch_body(mail_id)
            except Exception:  # noqa: BLE001
                continue
            if body:
                return body
        if time.time() >= deadline:
            return None
        time.sleep(_MAIL_POLL_INTERVAL)


def _create_level5_id(c_mod, player_name: str, log) -> dict:
    """捨てメールで LEVEL5 ID を作り、紐づくゲームセーブまで作る。
    戻り値は {"email","password","player_name","client","userId"}。
    LEVEL5 ID 登録に失敗したら RuntimeError。セーブ作成だけ失敗した場合は
    client/userId が None（ID は作成済みなので捨てない）。"""
    import re
    requests = c_mod.requests
    proxy = _login_proxy()
    session = requests.Session()
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    with session:
        log("捨てメールアドレスを生成しています…")
        gm = _GuerrillaMail(session)
        email = gm.create_address()

        log("LEVEL5 ID の仮登録をしています…")
        r = session.get(_L5_REG_URL, headers=_BROWSER_HEADERS, timeout=30)
        token = _find_auth_token(r.text)
        if not token:
            raise RuntimeError("仮登録ページからトークンを取得できませんでした")
        r = session.post(_L5_REG_URL, headers=_BROWSER_HEADERS, timeout=30, data={
            "utf8": "✓", "authenticity_token": token, "form[game_id]": "",
            "form[client_id]": "", "form[country_id]": "287",
            "form[email]": email, "form[mail_received]": "true"})
        if r.status_code != 200:
            raise RuntimeError(f"仮登録に失敗しました（status={r.status_code}）")

        log("登録メールの到着を待っています…")
        body = _wait_verification_email(gm)
        if body is None:
            raise RuntimeError("登録メールが規定時間内に届きませんでした（捨てメール側の都合の可能性）")
        m = re.search(r"https://auth\.level5-id\.com/user_registration/verify/\w+", body)
        if not m:
            raise RuntimeError("メール本文から検証URLを見つけられませんでした")
        verify_url = m.group(0)

        r = session.get(verify_url, headers=_BROWSER_HEADERS, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"検証ページの取得に失敗しました（status={r.status_code}）")
        verify_html = r.text
        token = _find_auth_token(verify_html)
        if not token:
            raise RuntimeError("検証ページからトークンを取得できませんでした")
        fm = re.search(r'<form[^>]*action="([^"]+)"', verify_html)
        if fm and fm.group(1):
            action = fm.group(1)
            register_url = action if action.startswith("http") else "https://auth.level5-id.com" + action
        else:
            register_url = verify_url.replace("verify", "register") + "?locale=ja"

        log("パスワードを登録しています…")
        password = _gen_password()
        headers = dict(_BROWSER_HEADERS, Referer=verify_url)
        r = session.post(register_url, headers=headers, timeout=30, data={
            "utf8": "✓", "authenticity_token": token,
            "form[password]": password, "form[password_confirmation]": password})
        if r.status_code != 200:
            raise RuntimeError(f"本登録に失敗しました（status={r.status_code}）")
        if "form[password]" in r.text:
            raise RuntimeError("本登録が拒否されました（フォームが再表示されました）")

    log("ゲームのセーブデータを作成しています…")
    try:
        client, uid = c_mod.create_save(player_name, proxy=proxy)
        c_mod.link_email(client.udkey, email, password, proxy=proxy)
        c_mod.save_udkey_for(email, client.udkey)
    except Exception as exc:  # noqa: BLE001  ID は作成済み。セーブ失敗だけ分けて返す
        log(f"セーブ作成に失敗しました（LEVEL5 ID は作成済み）：{type(exc).__name__}")
        return {"email": email, "password": password, "player_name": player_name,
                "client": None, "userId": None}
    return {"email": email, "password": password, "player_name": player_name,
            "client": client, "userId": uid}


def login_error_text(exc: Exception) -> str:
    """ログイン失敗を、お客さんが直せる形の文にする（2026-12-08。それまでは「RuntimeError」としか出なかった）。"""
    t = str(exc)
    name = type(exc).__name__
    if "consent" in t or "メール/パス" in t:
        return ("ログインできませんでした：メールアドレスかパスワードが違うようです。"
                "レベルファイブIDのメールアドレス・パスワードを確かめて、注文し直してください。")
    if "ログイン画面が出ない" in t:
        return ("ログインできませんでした：メールアドレスの形が違うか、連携の画面を開けませんでした。"
                "レベルファイブIDのメールアドレスか確かめて、少し時間をおいて注文し直してください。")
    if isinstance(exc, (OSError, TimeoutError)) or any(k in name for k in ("Timeout", "Connection", "Proxy", "SSL")):
        return ("ログインできませんでした：ゲームのサーバーにつながりませんでした（こちら側の通信の問題）。"
                "少し時間をおいて注文し直してください。続くときは管理者にお問い合わせください。")
    return (f"ログインできませんでした（{name}）。"
            "メールアドレスとパスワードをご確認ください。")


def _login(c_mod, email: str, password: str, log):
    """メールアドレスでログインして、ログイン済みの Client を返す。失敗は RuntimeError。
    ログインはログイン用プロキシ（秘匿）、以後のゲームAPIは _game_api_proxy() の出口へ移す。"""
    client, accs = c_mod.login_email_prepared(email, password, proxy=_login_proxy())
    uid = next((a.get("userId") for a in accs if a.get("userId")), None)
    client.login(uid)
    # 周回などの多量通信はゲームAPI用の出口（既定：直結）へ切り替える
    _set_client_egress(c_mod, client, _game_api_proxy())
    log("ゲームサーバーに接続しました。")
    return client


def _stage_exists(c_mod, client, stage_id: int) -> bool:
    """入力ステージIDがゲームのマスタに実在するか（P-08）。
    マスタを取れないときは True（確認できないだけで止めない）。"""
    try:
        rows = client.master_table("ywp_mst_stage")
    except Exception:  # noqa: BLE001  マスタ取得失敗。存在確認はスキップ
        return True
    ids = {str(r[0]) for r in rows if r}
    return str(stage_id) in ids if ids else True


def _battle_once(c_mod, client, stage_id: int, log) -> None:
    """1ステージを1回クリアする。ひとだま不足は補充を1度試す。token ズレは再ログイン。
    打ち切るべき失敗は RuntimeError。"""
    import time
    last = ""
    for attempt in range(1, BATTLE_RETRY + 1):
        try:
            code, js = client.battle(stage_id)
        except Exception as exc:  # noqa: BLE001  通信エラー
            last = f"通信エラー（{type(exc).__name__}）"
            time.sleep(RETRY_WAIT)
            continue
        if code == 0:
            return
        if code in VERSION_CODES:
            # アプリのバージョンが古い（ゲーム更新後）。エンジンの APPVER 更新待ち（P-10）
            raise RuntimeError("ゲームのアプリバージョンが古いため実行できません"
                               "（APPVER の更新が必要です。管理者にお問い合わせください）。")
        if code in FATAL_CODES:
            raise RuntimeError(f"ステージ {stage_id} を開始できません（rc={code}）")
        text = ""
        if isinstance(js, dict):
            text = f"{js.get('dialogTitle') or ''} {js.get('dialogMsg') or ''}"
        if code in STAGE_CODES:
            msg = " ".join(text.split()) or STAGE_CODES[code]
            raise RuntimeError(f"ステージ {stage_id} は遊べません：{msg}（rc={code}）。"
                               "いま開催中のイベントか、通常マップのステージIDを入れて、注文し直してください。")
        if "ひとだま" in text:
            log("ひとだまが不足したので補充します…")
            try:
                client.buy_hitodama(500)
            except Exception:  # noqa: BLE001
                raise RuntimeError("ひとだま不足を補充できませんでした（Yマネー不足）")
            continue
        if code in TOKEN_CODES:
            log("セッションがずれたので再ログインします…")
            try:
                client.login(client.userId)
            except Exception:  # noqa: BLE001
                pass
            continue
        last = f"rc={code}"
        time.sleep(RETRY_WAIT)
    raise RuntimeError((last + f"：ステージ {stage_id} を開始できませんでした。ステージIDをご確認ください。")
                       if last else f"ステージ {stage_id} をクリアできませんでした。ステージIDをご確認ください。")


class _Skipped(Exception):
    """このメニューは今は実行できない（例：まわし放題ガシャが開催期間外）。注文は止めずに次のメニューへ進む。"""


def coin_gacha_open() -> bool | None:
    """まわし放題ガシャが開催中か（最後にゲームで見た記録から。ログインしない）。
    True＝開催中／False＝終わっている・無かった（最近確かめた）／None＝分からない（記録が古い・無い）。"""
    import datetime
    import json
    c = core()
    if c.vip_gacha_status():
        return True
    try:
        with open(c.VIP_FILE, encoding="utf-8") as f:
            data = json.load(f)
        checked = datetime.datetime.strptime(str(data.get("checked")), "%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError, TypeError):
        return None
    return False if (datetime.datetime.now() - checked).total_seconds() < 12 * 3600 else None


def _note_coin_gacha(client, log) -> None:
    """ログインのついでに、まわし放題ガシャの開催を確かめて記録する（6時間に1回まで。受付前の確認に使う）。
    ガチャの画面を開くだけで、引かない。失敗しても注文は止めない。"""
    import datetime
    import json
    try:
        c = core()
        try:
            with open(c.VIP_FILE, encoding="utf-8") as f:
                checked = datetime.datetime.strptime(str(json.load(f).get("checked")), "%Y-%m-%d %H:%M:%S")
            if (datetime.datetime.now() - checked).total_seconds() < 6 * 3600:
                return
        except (OSError, ValueError, TypeError):
            pass
        check = getattr(client, "vip_gacha_check", None)
        if callable(check):
            check()
    except Exception:  # noqa: BLE001  開催期間外（VipUnavailable）でも記録はされる。ほかの失敗でも注文は止めない
        pass


def _run_action(c_mod, client, menu: str, qty: dict, stages: dict,
                prog: _Progress, log, state: dict | None = None, tick=None, should_stop=None) -> str:
    """ログイン済みの client で1メニューを実行する。戻り値は結果の1行。失敗は RuntimeError。

    周回・回し放題は長くかかるので、途中経過を外へ知らせ、続きから始められるようにしてある:
      state … 前回の途中経過 {"done": 済んだ周数, "elapsed": 使った秒数}（最初からなら空）
      tick(done, elapsed) … 1周終わるたびに呼ぶ（呼び出し側が記録する）
      should_stop() … True を返したら、その周で切り上げて「途中で終了」として正常に終える
    """
    import time
    label = menu_label(menu)
    state = state or {}
    tick = tick or (lambda _done, _elapsed: None)
    should_stop = should_stop or (lambda: False)
    if menu in ("puni_farm", "puni_stage_clear", "puni_unlimited"):
        stage_id = int(stages[menu])
        # 入力IDをマスタで確認（P-08）。ただしマスタは最大24hのキャッシュで、新イベントの
        # 追加直後は載っていないことがある。見つからなくても止めず、注意を記録して進める
        # （存在しないIDは battle_start が即失敗するので長い待ちにはならない）。
        if not _stage_exists(c_mod, client, stage_id):
            log(f"ステージID {stage_id} はマスタに見つかりません（新イベント等の可能性）。そのまま試します。")
        if menu == "puni_stage_clear":
            prog.update(5, f"ステージ {stage_id} をクリア中…", force=True)
            _battle_once(c_mod, client, stage_id, log)
            return f"■ {label}：完了（ステージ {stage_id}）"
        if menu == "puni_farm":
            laps = int(qty[menu])
            done = first = min(max(0, int(state.get("done") or 0)), laps)   # 続きからのときは、済んだ周を飛ばす
            if first:
                log(f"前回の続きから再開します（{first}/{laps} 周まで完了済み）。")
            for i in range(first, laps):
                if should_stop():
                    return f"■ {label}：途中で終了（お客さまの操作・ステージ {stage_id} を {done}/{laps} 周）"
                # 進捗バーは実行段（2）から完了手前（9）まで比例して進める（P-16 UX）
                prog.update(2 + int(7 * i / max(1, laps)),
                            f"周回中… {i + 1}/{laps}（ステージ {stage_id}）", force=True)
                try:
                    _battle_once(c_mod, client, stage_id, log)
                except Exception as exc:  # noqa: BLE001  途中まで回せていれば提供済み扱い
                    if done > 0:
                        raise _ActionPartial(f"{done}/{laps} 周で中断：{exc}", done) from exc
                    raise
                done += 1
                tick(done, 0)
            return f"■ {label}：完了（ステージ {stage_id} を {done} 周）"
        # puni_unlimited（時間制・入力は時間単位）
        hours = int(qty[menu])
        total_sec = hours * 3600
        # 続きからのときは、前回までに使った時間を引く。止まっていたあいだの時間は数えない（買った時間ぶん回す）。
        used = min(max(0.0, float(state.get("elapsed") or 0)), float(total_sec))
        done = max(0, int(state.get("done") or 0))
        if used:
            log(f"前回の続きから再開します（{int(used // 60)} 分ぶん・{done} 周まで完了済み）。")
        start = time.time() - used
        deadline = start + total_sec
        while time.time() < deadline:
            if should_stop():
                return (f"■ {label}：途中で終了（お客さまの操作・ステージ {stage_id} を "
                        f"{int((time.time() - start) // 60)} 分・{done} 周）")
            elapsed = time.time() - start
            left_min = int((deadline - time.time()) / 60) + 1
            prog.update(2 + int(7 * elapsed / max(1, total_sec)),
                        f"回し放題 実行中…（残り約 {left_min} 分 / {done} 周）", force=True)
            try:
                _battle_once(c_mod, client, stage_id, log)
            except Exception as exc:  # noqa: BLE001  途中まで回せていれば提供済み扱い
                if done > 0:
                    raise _ActionPartial(f"{hours}時間のうち {done} 周で中断：{exc}", done) from exc
                raise
            done += 1
            tick(done, time.time() - start)
        return f"■ {label}：完了（ステージ {stage_id} を {hours} 時間・{done} 周）"
    if menu == "puni_hitodama":
        target = int(qty[menu])
        prog.update(5, f"ひとだまを {target:,} 個まで補充中…", force=True)
        added = client.buy_hitodama(target)
        return f"■ {label}：完了（{added:,} 個 補充）"
    if menu == "puni_coin_gacha":
        prog.update(5, "コインガチャを回し中…", force=True)
        try:
            _gid, name, cnt, ids = client.pull_vip_gacha()
        except c_mod.VipUnavailable as exc:
            # 開催期間外・この垢は引き済み → 注文全体は止めず、このメニューだけ飛ばす（2026-12-01：
            # ここで止まると、ほかのメニューまで実行されず「払ったのに進まない」になった）
            raise _Skipped(f"{exc}。この分は実行していません（返金の対象です）") from None
        return f"■ {label}：完了（{name} を {cnt} 連・妖怪 {len(ids)} 体）"
    if menu == "puni_coin_gacha_normal":
        prog.update(5, "通常コインガチャを回し中…", force=True)
        got = client.pull_coin_gachas()
        pulls = sum(len(ids) for _coin, _gid, ids in got)
        return f"■ {label}：完了（{len(got)} 回・妖怪 {pulls} 体）"
    if menu == "puni_missions":
        prog.update(5, "ミッション報酬を受け取り中…", force=True)
        got = client.receive_missions()
        return f"■ {label}：完了（{len(got)} 件 受け取り）"
    if menu == "puni_presents":
        prog.update(5, "プレゼント（郵便）を受け取り中…", force=True)
        got = client.receive_presents()
        return f"■ {label}：完了（{len(got)} 件 受け取り）"
    if menu == "puni_deck":
        prog.update(5, "最強編成に組み直し中…", force=True)
        result, _old, new = client.sort_deck()
        if result == "same":
            return f"■ {label}：完了（すでに最強編成）"
        if result != 0:
            raise RuntimeError(f"編成の変更に失敗しました（rc={result}）")
        return f"■ {label}：完了（{len(new)} 体を編成）"
    if menu == "puni_level_open":
        prog.update(5, "編成妖怪のレベル上限を解放中…", force=True)
        opened, spent = _open_deck_levels(client)
        if opened == 0:
            return f"■ {label}：完了（解放できる段はありませんでした）"
        return f"■ {label}：完了（{opened} 体解放・Yマネー {spent:,} 消費）"
    raise RuntimeError(f"未知のメニュー: {menu}")


def _open_deck_levels(client) -> tuple[int, int]:
    """編成中（デッキ1）の妖怪について、Yマネーで払えるレベル上限解放を試みる。
    戻り値は (解放できた体数, 使ったYマネー合計)。
    妖怪の現在レベルはセーブの ywp_user_youkai（行: 妖怪ID|レベル|…）から読む。"""
    deck, _hp = client.current_deck()
    levels = {}
    for y in client.youkai():
        raw = y.get("raw") or []
        if len(raw) > 1 and str(raw[1]).isdigit():
            levels[str(y.get("id"))] = int(raw[1])
    opened, spent = 0, 0
    for yid in deck:
        lvl = levels.get(str(yid))
        if lvl is None:
            continue
        result, paid = client.open_level(int(yid), lvl)
        if result == "ok":
            opened += 1
            spent += int(paid or 0)
    return opened, spent


def _create_accounts(c_mod, menu: str, count: int, prog: _Progress, log) -> tuple[list, str]:
    """アカウント作成（puni_account）／久垢作成（puni_aged）。
    戻り値は (作成できたアカウント情報のリスト, 最初に出たエラー文)。"""
    accounts: list = []
    aged = menu == "puni_aged"
    for i in range(count):
        prog.update(3, f"アカウントを作成中… {i + 1}/{count}", force=True)
        try:
            rec = _create_level5_id(c_mod, _random_player_name(), log)
        except Exception as exc:  # noqa: BLE001
            return accounts, f"{i + 1}件目のアカウント作成に失敗しました（{type(exc).__name__}）。"
        entry = {"email": rec["email"], "password": rec["password"],
                 "player_name": rec["player_name"],
                 "save": rec.get("client") is not None}   # False＝ID はできたが、ゲームのセーブを作れなかった
        if aged and rec.get("client") is not None:
            # 初回クリアはゲームAPI段。ログイン用の出口から周回用の出口へ切替（既定：直結）
            _set_client_egress(c_mod, rec["client"], _game_api_proxy())
            stage = _aged_stage(rec["client"])
            prog.update(5, f"初回ステージ {stage} をクリア中…（{i + 1}/{count}）", force=True)
            try:
                _battle_once(c_mod, rec["client"], stage, log)
                entry["cleared"] = True
            except Exception as exc:  # noqa: BLE001  ID は渡せるので止めない
                entry["cleared"] = False
                log(f"初回クリアに失敗しました（アカウントは作成済み）：{type(exc).__name__}")
        accounts.append(entry)
    return accounts, ""


def run_order(mode: str, login_id: str, password: str,
              menus, qty: dict, stages: dict | None = None,
              progress=None, log=None, resume: dict | None = None, checkpoint=None, should_stop=None) -> dict:
    """ぷにぷに代行1件を実行する。例外は投げず、必ず結果を dict で返す。

    mode … "email"（メールアドレス）／"new"（新規アカウント作成）
    resume … 前回の途中経過（下の checkpoint が渡した形）。済んだメニューは飛ばし、周回は続きから。
    checkpoint(状態) … 進むたびに呼ぶ。状態は {"finished": [済んだメニュー], "menu": 実行中, "done": 周数, "elapsed": 秒}
    should_stop() … True になったら、周回をその周で切り上げる（お客さんの「途中で終了」）
    戻り値 … {"ok", "error", "lines", "done", "account", "moved", "delivered", "resumable", "stopped"}
      account … mode == "new" で作成したアカウント情報のリスト
      moved   … ゲームアカウントがこちらに移っているか（今は常に False）
      delivered … 一部でも提供したか
      resumable … 失敗したが、続きから安全にやり直せる（済んだ分は checkpoint に記録済み＝二重に提供しない）
    """
    log = log or (lambda _t: None)
    checkpoint = checkpoint or (lambda _state: None)
    resume = resume if isinstance(resume, dict) else {}
    prog = _Progress(progress)
    qty = qty or {}
    stages = stages or {}
    out = {"ok": False, "error": "", "lines": [], "done": 0,
           "account": None, "moved": False, "delivered": False, "resumable": False, "stopped": False}
    menus = sort_menus(menus)
    if not menus:
        out["error"] = "実行するメニューがありません。"
        return out

    try:
        c_mod = core()
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"ぷにぷにの実行環境を準備できませんでした（{type(exc).__name__}）。"
        return out

    prog.update(0, "受付処理中です…", force=True)
    log(f"モード: {mode}（{MODE_LABELS.get(mode, mode)}）")

    # --- 新規アカウント作成系（puni_account / puni_aged） ---
    # 実行経路はメニューで決める（mode は email/new の区別だけ。経路の判断には使わない）。
    # 作成系メニューは単独でしか選べない（SOLO_MENUS・validate_order で保証）。
    if menus[0] in SOLO_MENUS:
        menu = menus[0]
        count = int(qty.get(menu, 1) or 1)
        accounts, error = _create_accounts(c_mod, menu, count, prog, log)
        out["account"] = accounts
        out["done"] = len(accounts)
        out["delivered"] = bool(accounts)   # 1件でも作成済みなら自動再実行しない（P-02）
        out["lines"] = [f"■ {menu_label(menu)}：{a['email']}"
                        + ("（ゲームのセーブ作成に失敗・IDのみ）" if a.get("save") is False else
                           "（初回クリア済み）" if a.get("cleared") else
                           "（初回クリア失敗）" if a.get("cleared") is False else "")
                        for a in accounts]
        unsaved = sum(1 for a in accounts if a.get("save") is False)
        if error:
            out["error"] = error
        elif unsaved:   # ID だけできてセーブが無いものを「成功」と言わない（管理者が確認できるようにする）
            out["error"] = (f"{unsaved}件のアカウントで、ゲームのセーブデータを作成できませんでした"
                            "（ID とパスワードは発行済みです）。注文番号を管理者にお伝えください。")
        out["ok"] = bool(accounts and not error)
        prog.update(10, "完了しました" if out["ok"] else "一部失敗しました", force=True)
        return out

    # --- ログインが要るメニュー（周回・ひとだま・ガチャなど） ---
    prog.update(1, "ログインしています…", force=True)
    log(f"ユーザー: {_mask_email(login_id)}")
    try:
        client = _login(c_mod, login_id, password, log)
    except Exception as exc:  # noqa: BLE001
        log(f"ログイン失敗：{type(exc).__name__}: {str(exc)[:160]}")
        out["error"] = login_error_text(exc)
        return out

    _note_coin_gacha(client, log)   # ログインの外で（ここで何が起きても、ログイン失敗にはしない）
    lines: list[str] = []
    finished = [m for m in (resume.get("finished") or []) if m in menus]   # 前回までに済んだメニュー
    current = {"menu": None, "done": 0, "elapsed": 0}

    def save(menu=None, done=0, elapsed=0) -> None:
        current.update(menu=menu, done=int(done), elapsed=int(elapsed))
        try:
            checkpoint({"finished": list(finished), **current})
        except Exception:  # noqa: BLE001  記録に失敗しても実行は止めない
            pass

    for menu in menus:
        if menu in finished:   # 前回の実行で済んでいる → もう一度はやらない（二重に提供しない）
            lines.append(f"■ {menu_label(menu)}：前回までに完了")
            out["done"] += 1
            out["delivered"] = True
            continue
        state = resume if resume.get("menu") == menu else {}
        try:
            line = _run_action(c_mod, client, menu, qty, stages, prog, log, state,
                               lambda done, elapsed, _m=menu: save(_m, done, elapsed), should_stop)
        except _Skipped as exc:
            lines.append(f"■ {menu_label(menu)}：実行できませんでした（{_safe_message(exc)}）")
            out.setdefault("skipped", []).append(menu)
            finished.append(menu)   # やり直しで同じ所に戻らないように
            save()
            continue
        except _ActionPartial as exc:
            # 周回の途中まで提供済み。済んだ周数は記録してあるので、続きからやり直せる
            # （最初からやり直すと提供しすぎになる・P-02。続きからなら、そうならない）。
            out["delivered"] = True
            out["resumable"] = True
            lines.append(f"■ {menu_label(menu)}：一部完了（{_safe_message(exc)}）")
            out["error"] = _safe_message(exc)
            out["lines"] = lines
            return out
        except Exception as exc:  # noqa: BLE001
            msg = _safe_message(exc) or f"「{menu_label(menu)}」の実行に失敗しました。"
            lines.append(f"■ {menu_label(menu)}：失敗（{msg}）")
            out["error"] = msg
            out["lines"] = lines
            # それまでに済んだメニューは記録してあるので、やり直しではそこを飛ばして続きから実行できる
            out["delivered"] = out["delivered"] or out["done"] > 0
            out["resumable"] = True
            return out
        lines.append(line)
        out["done"] += 1
        out["delivered"] = True
        finished.append(menu)
        save()
        if "途中で終了" in line:   # お客さんが切り上げた → 残りのメニューも実行しない
            out["stopped"] = True
            break

    out["lines"] = lines
    out["ok"] = True
    prog.update(10, "完了しました", force=True)
    return out
