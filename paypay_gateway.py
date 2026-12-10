"""Beta-only PayPay P2P link gateway.

This uses the owner-provided, unofficial PayPay web protocol. It is deliberately
fail-closed: credentials are encrypted with a stable Fernet key, and an
uncertain accept result is never retried automatically.
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import aiohttp
from cryptography.fernet import Fernet

import github_runtime_store
import paypay_pool

TOKEN_ENDPOINT = "https://www.paypay.ne.jp/app/v1/oauth/token"
LINK_CHECK_ENDPOINT = "https://www.paypay.ne.jp/app/v2/p2p-api/getP2PLinkInfo"
LINK_ACCEPT_ENDPOINT = "https://www.paypay.ne.jp/app/v2/p2p-api/acceptP2PSendMoneyLink"
# モバイル（アプリ）API。Web の受け取り経路（上の www 側）が弾かれる（S9999/S0001）ので、
# モバイルのトークンを取り込んだときは、受け取りをこちら（app4 の BFF・Bearer 認証）で行う。
MOBILE_BASE = "https://app4.paypay.ne.jp"
MOBILE_LINK_INFO = MOBILE_BASE + "/bff/v2/getP2PLinkInfo"
MOBILE_LINK_ACCEPT = MOBILE_BASE + "/bff/v2/acceptP2PSendMoneyLink"
MOBILE_REFRESH = MOBILE_BASE + "/bff/v2/oauth2/refresh"
MOBILE_BALANCE = MOBILE_BASE + "/bff/v1/getBalanceInfo"
# 請求リンク方式：お店が請求リンクを作り、お客さんが払い、お店は自分の取引履歴で照合する（受け取りPOST S9999 を使わない）
MOBILE_CREATE_CODE = MOBILE_BASE + "/bff/v1/createP2PCode"
MOBILE_HISTORY = MOBILE_BASE + "/bff/v4/getPaymentHistory"   # GET（2026-11-30 に本物で確認。POST は 405）
HISTORY_RECEIVED = {"COMPLETED", "SUCCESS", "RECEIVED", "DONE", "FULFILLED", "ORDER_STATUS_COMPLETED"}
MOBILE_CLIENT_ID = "pay2-mobile-app-client"
# アプリが送っているヘッダ一式（取り込んだトークンと同じ端末として見せる）。Device-UUID は取り込みごとに差し替える。
# PayPay は 2026-11-11 から Android 版 5.72.2 未満を使用禁止にした。これより古い版を名乗ると
# サーバーが「ストアで更新しろ」= S1000 を返す。アプリ版は最低版以上にし、OS は妥当な公開版（13）にする。
# 端末名は tools/mint_paypay_token.py（トークンを作る側）と揃える。
MOBILE_APP_VERSION = "5.72.2"
MOBILE_HEADERS = {
    "Accept": "application/json, text/plain, */*", "Accept-Language": "ja-JP,ja;q=0.9",
    "Client-Id": MOBILE_CLIENT_ID, "Client-OS-Type": "ANDROID", "Client-OS-Version": "13.0.0",
    "Client-OS-Release-Version": "13", "Client-Type": "PAYPAYAPP", "Client-Version": MOBILE_APP_VERSION,
    "Client-Mode": "NORMAL", "Client-UUID": "15b77638-e9e9-4354-b43e-1c40fcf3bef0",
    "Device-Name": "Pixel 7", "Device-Hardware-Name": "panther", "Device-Manufacturer-Name": "Google",
    "Device-Brand-Name": "google", "Is-Emulator": "false", "Network-Status": "WIFI",
    "System-Locale": "ja", "Timezone": "Asia/Tokyo", "User-Agent": f"PaypayApp/{MOBILE_APP_VERSION} Android13",
    "Accept-Charset": "UTF-8", "Accept-Encoding": "gzip",
}
MOBILE_REFRESH_AFTER = 2400   # アクセストークンをこの秒数より前に取り直したときは、使う前に更新する（モバイルは短命）
# リフレッシュトークンの寿命（約90日）。切れると受け取りが全部止まるので、取り込みからの経過で残り日数を出し、
# 残り MOBILE_TOKEN_WARN_DAYS 日を切ったら管理画面で警告して、Mac での再発行（tools/mint_paypay_token.py）を促す。
MOBILE_TOKEN_LIFE_DAYS = 90
MOBILE_TOKEN_WARN_DAYS = 10
USER_AGENT = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
              "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
LINK_RE = re.compile(r"https://pay\.paypay\.ne\.jp/([A-Za-z0-9]{6,128})(?![A-Za-z0-9])", re.I)
CODE_RE = re.compile(r"[A-Za-z0-9]{6,128}\Z")
# 台帳（links）のキーにする送金リンクのコード。PayPay はそのまま、Kyash は "ky:" を付けて区別する（kyash_gateway.py）。
LEDGER_CODE_RE = re.compile(r"(?:[A-Za-z0-9]{6,128}|ky:[A-Za-z0-9_-]{6,80})\Z")
UUID_RE = re.compile(r"^[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}$")
OTP_RE = re.compile(r"^[0-9]{4}$")
SESSION_MAX_SECONDS = 7200
HOLD_CODES = {"42007013", "42007014", "42007015", "42007016"}
# getP2PLinkInfo の orderStatus。受け取り済みは "SUCCESS"（受け取りPOSTの応答は "COMPLETED"）。
RECEIVED_STATUSES = {"SUCCESS", "COMPLETED"}
CANCELLED_STATUSES = {"CANCELED", "CANCELLED", "REJECTED", "REFUNDED", "FAILED"}
_ROOT = Path(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay")).resolve()
_ACCOUNT_FILE = _ROOT / "account.enc"
_EGRESS_FILE = _ROOT / "egress.enc"   # PayPay との通信の出口（プロキシURL・暗号化して保存）
_LEDGER_FILE = Path(os.environ.get("PAYPAY_LEDGER_PATH", str(_ROOT / "payments.sqlite3")))
_LOCK = threading.Lock()
_pending_otp: dict = {}
_logger = logging.getLogger(__name__)

class PayPayError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

def _cipher():
    key = os.environ.get("PAYPAY_ENCRYPTION_KEY", "").strip()
    if not key:
        raise PayPayError("missing_key", "PAYPAY_ENCRYPTION_KEY が未設定です。")
    try:
        return Fernet(key.encode("ascii"))
    except Exception:
        raise PayPayError("invalid_key", "PAYPAY_ENCRYPTION_KEY の形式が正しくありません。") from None

def _save_account(account: dict):
    raw = _cipher().encrypt(json.dumps(account).encode())
    if github_runtime_store.enabled():
        try:
            github_runtime_store.write_blob("paypay/account.enc", raw)
        except github_runtime_store.RuntimeStoreError as exc:
            raise PayPayError("runtime_store", str(exc)) from exc
        return
    _ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".account-", dir=_ROOT)
    try:
        os.chmod(temp, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(temp, _ACCOUNT_FILE)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def _load_account():
    try:
        raw = github_runtime_store.read_blob("paypay/account.enc", _ACCOUNT_FILE)
    except github_runtime_store.RuntimeStoreError as exc:
        raise PayPayError("runtime_store", str(exc)) from exc
    if not raw:
        return None
    try:
        data = json.loads(_cipher().decrypt(raw))
        required = ("phone", "password", "uuid", "access_token", "session_cookie", "expires_at")
        if not isinstance(data, dict) or not all(data.get(k) for k in required):
            raise ValueError()
        if not UUID_RE.fullmatch(data["uuid"]):
            raise ValueError()
        return data
    except PayPayError:
        raise
    except Exception:
        raise PayPayError("account_unreadable", "保存済みPayPay認証情報を読み取れません。") from None

# ---- PayPay との通信の出口（IP）------------------------------------------------
# 管理画面で決めたプロキシ（無ければ環境変数 PAYPAY_PROXY）を、PayPay への通信すべて
# （ログイン・リンク確認・受け取り）に使う。設定したのに読めないときは直結に戻さず止める
# （サーバーのIPが黙って出てしまわないように）。
PROXY_SCHEMES = ("http", "https", "socks4", "socks5", "socks5h")
IP_CHECK_URL = "https://api.ipify.org"


def normalize_proxy(url: str) -> str:
    """プロキシURLを確かめて整える（例: socks5://user:pass@1.2.3.4:1080 ／ http://host:8080）。"""
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    try:
        u = urlsplit(raw)
        port = u.port
    except ValueError:
        raise PayPayError("bad_proxy", "プロキシのポート番号が正しくありません。") from None
    if u.scheme.lower() not in PROXY_SCHEMES:
        raise PayPayError("bad_proxy", "プロキシは http:// ・ https:// ・ socks4:// ・ socks5:// のどれかで入れてください。")
    if not u.hostname or not port or u.path not in ("", "/") or u.query or u.fragment or any(c.isspace() for c in raw):
        raise PayPayError("bad_proxy", "プロキシは「方式://ホスト:ポート」の形で入れてください（例: socks5://ユーザー:パスワード@1.2.3.4:1080）。")
    return raw.rstrip("/")


# 以前あった「サーバーの追加IPから出す」（ホストの中継 host.docker.internal:8119 を通す）の保存値。
# 中継は撤去したので、この値が残っていたら「直接つなぐ」として扱う。
_OLD_SOURCE_RELAY = "host.docker.internal:8119"


def _old_relay(url: str | None) -> bool:
    if not url:
        return False
    u = urlsplit(url)
    return f"{u.hostname}:{u.port}" == _OLD_SOURCE_RELAY


def mask_proxy(url: str | None) -> str:
    """画面・記録用。ユーザー名とパスワードは出さない。"""
    if not url:
        return ""
    u = urlsplit(url)
    host = f"[{u.hostname}]" if u.hostname and ":" in u.hostname else u.hostname
    return f"{u.scheme}://{'***@' if u.username or u.password else ''}{host}:{u.port}"


def _egress_cfg() -> dict | None:
    """保存した出口の設定 {"proxy": 1つ決めたプロキシ, "pool": 一覧, "fallback": 一覧が全部だめなら直接}。未保存なら None。"""
    try:
        raw = github_runtime_store.read_blob("paypay/egress.enc", _EGRESS_FILE)
    except github_runtime_store.RuntimeStoreError as exc:
        raise PayPayError("egress_unreadable", "PayPayの通信の出口の設定を読めません。") from exc
    if not raw:
        return None
    try:
        data = json.loads(_cipher().decrypt(raw))
        pool = [p for p in data.get("pool") or [] if isinstance(p, str)][:paypay_pool.MAX_ENTRIES]
        proxy = normalize_proxy(data.get("proxy") or "")
        if _old_relay(proxy):
            proxy = ""   # 撤去した「追加IPから出す」の設定 → 直接
        return {"proxy": proxy, "pool": pool, "fallback": data.get("fallback", True) is not False}
    except PayPayError as exc:
        if exc.code == "bad_proxy":
            raise PayPayError("egress_unreadable", "PayPayの通信の出口の設定を読めません。管理画面で入れ直してください。") from None
        raise
    except Exception:
        raise PayPayError("egress_unreadable", "PayPayの通信の出口の設定を読めません。管理画面で入れ直してください。") from None


def _write_egress_cfg(cfg: dict) -> None:
    raw = _cipher().encrypt(json.dumps(dict(cfg, at=int(time.time()))).encode())
    if github_runtime_store.enabled():
        try:
            github_runtime_store.write_blob("paypay/egress.enc", raw)
        except github_runtime_store.RuntimeStoreError as exc:
            raise PayPayError("runtime_store", str(exc)) from exc
        return
    _write_private(_EGRESS_FILE, raw)


def _write_private(path: Path, raw: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        os.chmod(temp, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def set_egress(url: str | None) -> str:
    """出口のプロキシを1つに決める（空なら決めない＝一覧があれば一覧、無ければ直接）。保存した値（隠した形）を返す。"""
    clean = normalize_proxy(url or "")
    cfg = _egress_cfg() or {"pool": [], "fallback": True}
    _write_egress_cfg(dict(cfg, proxy=clean))
    return mask_proxy(clean)


def clear_egress() -> None:
    """出口の設定をすべて消して、サーバーから直接つなぐ形に戻す（環境変数 PAYPAY_PROXY より優先）。"""
    _write_egress_cfg({"proxy": "", "pool": [], "fallback": True})
    with _POOL_LOCK:
        POOL.set_entries([])
        _save_pool_state()


def set_pool(text: str, fallback: bool = True) -> tuple[int, int]:
    """プロキシ一覧を保存する（1行に1つ）。戻り値は（入れた数, 読めなかった行の数）。確かめるのは pool_check()。"""
    entries, bad = paypay_pool.parse_list(text, normalize_proxy)
    if not entries and (text or "").strip():
        raise PayPayError("bad_pool", "使える形の行がありませんでした（1行に1つ、例: 1.2.3.4:1080 ／ socks5://1.2.3.4:1080）。")
    cfg = _egress_cfg() or {"proxy": ""}
    _write_egress_cfg(dict(cfg, pool=entries, fallback=bool(fallback)))
    with _POOL_LOCK:
        _load_pool_state()
        POOL.set_entries(entries)
        _save_pool_state()
    return len(entries), bad


# ---- プロキシ一覧の状態（使えるもの・いま使っているもの）。再起動しても同じ出口を使い続けるよう保存する
POOL = paypay_pool.Pool()
_POOL_LOCK = threading.Lock()
_POOL_STATE_FILE = _ROOT / "egress_pool_state.enc"
_pool_state = {"loaded": False, "saved": None}
POOL_PROBE_URL = "https://www.paypay.ne.jp/"


def _load_pool_state() -> None:
    if _pool_state["loaded"]:
        return
    _pool_state["loaded"] = True
    try:
        POOL.restore(json.loads(_cipher().decrypt(_POOL_STATE_FILE.read_bytes())))
    except Exception:  # noqa: BLE001  無い・読めない → 一から確かめ直す
        pass


def _save_pool_state() -> None:
    data = POOL.dump()
    if data == _pool_state["saved"]:
        return
    try:
        _write_private(_POOL_STATE_FILE, _cipher().encrypt(json.dumps(data).encode()))
        _pool_state["saved"] = data
    except Exception:  # noqa: BLE001  保存できなくても通信は止めない
        _logger.warning("could not save PayPay proxy pool state")


def _pool_sync(entries: list) -> None:
    with _POOL_LOCK:
        _load_pool_state()
        if POOL.entries != entries:
            POOL.set_entries(entries)


def egress() -> str | None:
    """いま使う出口（プロキシURL）。None ならサーバーのIPで直接つなぐ。
    優先順：管理画面で1つ決めたプロキシ → プロキシ一覧（使えるものを1つ使い続ける）→ 環境変数 PAYPAY_PROXY → 直接。"""
    cfg = _egress_cfg()
    if cfg is not None:
        if cfg["proxy"]:
            return cfg["proxy"]
        if cfg["pool"]:
            _pool_sync(cfg["pool"])
            url = POOL.pick()
            with _POOL_LOCK:
                _save_pool_state()
            if url:
                return url
            if cfg["fallback"]:
                return None
            raise PayPayError("egress_unavailable", "PayPayとの通信の出口（プロキシ）が、いま全部使えません。少し待ってからもう一度お試しください（送金し直さないでください）。")
        return None
    env = os.environ.get("PAYPAY_PROXY", "").strip()
    if env:
        try:
            return normalize_proxy(env)
        except PayPayError:
            raise PayPayError("egress_unreadable", "環境変数 PAYPAY_PROXY の形が正しくありません。") from None
    return None


def egress_saved() -> bool:
    """管理画面で出口を保存したことがあるか（直接に戻した場合も含む）。"""
    try:
        return bool(github_runtime_store.read_blob("paypay/egress.enc", _EGRESS_FILE))
    except github_runtime_store.RuntimeStoreError:
        return True


def egress_info() -> dict:
    """管理画面用。パスワードは出さない。"""
    cfg = _egress_cfg()
    env = os.environ.get("PAYPAY_PROXY", "").strip()
    info = {"mode": "direct", "proxy": "", "fallback": True, "pool": None}
    if cfg is None and env:
        info.update(mode="env", proxy=mask_proxy(egress()))
    elif cfg and cfg["proxy"]:
        info.update(mode="proxy", proxy=mask_proxy(cfg["proxy"]))
    if cfg and cfg["pool"]:
        _pool_sync(cfg["pool"])
        if not cfg["proxy"]:
            POOL.pick()   # いま通信するなら使う出口（使っているものがあれば、そのまま）
        info["pool"] = POOL.summary(mask_proxy)
        info["fallback"] = cfg["fallback"]
        if info["mode"] == "direct":
            info["mode"] = "pool"
    return info


async def _probe(url: str) -> float | None:
    """このプロキシで PayPay（https・証明書も確かめる）までつながるか。つながれば所要ミリ秒。PayPay には何も送らない。"""
    t = time.monotonic()
    try:
        async with _session(url, timeout=aiohttp.ClientTimeout(total=10, sock_connect=6)) as session:
            async with session.get(POOL_PROBE_URL, allow_redirects=False) as r:
                await r.content.read(2048)
                if r.status >= 500:
                    return None
    except Exception:  # noqa: BLE001
        return None
    return (time.monotonic() - t) * 1000


async def pool_check() -> dict:
    """プロキシ一覧を確かめ直す（使えるものだけ残す）。"""
    cfg = _egress_cfg()
    if not cfg or not cfg["pool"]:
        return {"entries": 0, "alive": 0}
    _pool_sync(cfg["pool"])
    result = await POOL.check(_probe)
    with _POOL_LOCK:
        _save_pool_state()
    return result


def pool_due() -> bool:
    try:
        cfg = _egress_cfg()
    except PayPayError:
        return False
    if not cfg or not cfg["pool"] or cfg["proxy"]:
        return False
    _pool_sync(cfg["pool"])
    return POOL.due()


def _session(via: str | None = None, **kwargs) -> aiohttp.ClientSession:
    """PayPay へつなぐセッション。出口のプロキシが決まっていれば、それを通す（via は確かめる用）。"""
    proxy = normalize_proxy(via) if via else egress()
    if proxy:
        rdns = proxy.lower().startswith("socks5h://")
        url = "socks5://" + proxy.split("://", 1)[1] if rdns else proxy
        conn = _proxy_connector_class().from_url(url, rdns=True if rdns else None)
        conn.egress_url = proxy
        kwargs["connector"] = conn
    return aiohttp.ClientSession(**kwargs)


_PROXY_CONNECTOR = None


def _proxy_connector_class():
    """プロキシにつながらないときも、ふつうの通信エラー（aiohttp.ClientConnectionError）として扱う
    （そのままだと aiohttp_socks 独自の例外になり、「通信エラー・あとで再確認」に入らない）。"""
    global _PROXY_CONNECTOR
    if _PROXY_CONNECTOR is None:
        import aiohttp_socks

        class _Connector(aiohttp_socks.ProxyConnector):
            async def connect(self, *args, **kwargs):
                try:
                    return await super().connect(*args, **kwargs)
                except (aiohttp_socks.ProxyError, aiohttp_socks.ProxyConnectionError, aiohttp_socks.ProxyTimeoutError) as exc:
                    # 一覧のプロキシなら、しばらく使わない（次の通信から別のものへ）
                    if POOL.report_bad(getattr(self, "egress_url", "")):
                        with _POOL_LOCK:
                            _save_pool_state()
                    raise aiohttp.ClientConnectionError(f"proxy: {type(exc).__name__}") from exc
        _PROXY_CONNECTOR = _Connector
    return _PROXY_CONNECTOR


async def egress_ip(via: str | None = None) -> str:
    """いまの出口（via を渡したらそのプロキシ）から外に見えるIP（確認用。PayPay には何も送らない）。"""
    try:
        async with _session(via, timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.get(IP_CHECK_URL) as r:
                text = (await r.text()).strip()
    except PayPayError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PayPayError("egress_failed", f"出口のプロキシにつながりません（{type(exc).__name__}）。URL・ポート・ユーザー名・パスワードを確かめてください。") from None
    if r.status != 200 or not re.fullmatch(r"[0-9a-fA-F:.]{3,45}", text):
        raise PayPayError("egress_failed", "出口のIPを確かめられませんでした。")
    return text


# ---- モバイル（アプリ）APIの受取アカウント：取り込んだトークンで受け取る ----------------------
_MOBILE_FILE = _ROOT / "mobile.enc"
UUID_LOOSE_RE = re.compile(r"^[A-Fa-f0-9]{8}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{12}$")
TOKEN_CHARS_RE = re.compile(r"^[A-Za-z0-9._~+/=:-]{20,4096}$")

# ---- 受取アカウントの切り替え（2026-12-10）。既定（空）は今までどおりオーナーの mobile.enc。
# VEGA Pro の提携サーバーの持ち主が自分の PayPay を接続する（買い切りメニューの売上を直接受ける）ために、
# アカウントIDごとに別のファイル（mobile.<id>.enc）へ保存する。処理の入口で use_account(id) を使うと、その処理の間だけ切り替わる。
_ACCOUNT_RE = re.compile(r"[A-Za-z0-9:_-]{1,40}")
_ACTIVE_ACCOUNT: contextvars.ContextVar[str] = contextvars.ContextVar("pp_account", default="")


def _norm_account(account_id) -> str:
    account_id = str(account_id or "").strip()
    return account_id if account_id and _ACCOUNT_RE.fullmatch(account_id) else ""


@contextmanager
def use_account(account_id: str | None = ""):
    """この中の PayPay 処理は、指定したアカウント（空＝オーナー）で動く。asyncio.run / to_thread はこの文脈を引き継ぐ。
    None は「外で選ばれている口座をそのまま使う」（何も切りかえない）。"""
    if account_id is None:
        yield
        return
    token = _ACTIVE_ACCOUNT.set(_norm_account(account_id))
    try:
        yield
    finally:
        _ACTIVE_ACCOUNT.reset(token)


def active_account() -> str:
    return _ACTIVE_ACCOUNT.get()


def _acct_suffix(account_id: str) -> str:
    return account_id.replace(":", "_")


def _mobile_file(account_id: str | None = None) -> Path:
    aid = _ACTIVE_ACCOUNT.get() if account_id is None else _norm_account(account_id)
    return _MOBILE_FILE if not aid else _ROOT / f"mobile.{_acct_suffix(aid)}.enc"


def _mobile_blob(account_id: str | None = None) -> str:
    aid = _ACTIVE_ACCOUNT.get() if account_id is None else _norm_account(account_id)
    return "paypay/mobile.enc" if not aid else f"paypay/mobile.{_acct_suffix(aid)}.enc"


def connected_accounts() -> list[str]:
    """オーナー以外で、トークンを取り込んであるアカウントIDの一覧（管理画面の選択用）。ローカルのファイルから拾う。"""
    out = []
    try:
        for f in sorted(_ROOT.glob("mobile.*.enc")):
            name = f.name[len("mobile."):-len(".enc")]
            aid = name.replace("_", ":", 1) if name.startswith("vp_") else name
            if name and f.stat().st_size > 2 and account_connected(aid):
                out.append(aid)
    except OSError:
        pass
    return out


def mobile_saved(account_id: str | None = None) -> bool:
    """モバイルのトークンを取り込んであるか。"""
    try:
        return bool(github_runtime_store.read_blob(_mobile_blob(account_id), _mobile_file(account_id)))
    except github_runtime_store.RuntimeStoreError:
        return True


def _write_mobile(data: dict) -> None:
    raw = _cipher().encrypt(json.dumps(data).encode())
    if github_runtime_store.enabled():
        try:
            github_runtime_store.write_blob(_mobile_blob(), raw)
        except github_runtime_store.RuntimeStoreError as exc:
            raise PayPayError("runtime_store", str(exc)) from exc
        return
    _write_private(_mobile_file(), raw)


def mobile_account() -> dict | None:
    """取り込んだモバイルの受取アカウント（無ければ None）。いまの文脈のアカウント（use_account）。"""
    try:
        raw = github_runtime_store.read_blob(_mobile_blob(), _mobile_file())
    except github_runtime_store.RuntimeStoreError as exc:
        raise PayPayError("runtime_store", str(exc)) from exc
    if not raw:
        return None
    try:
        data = json.loads(_cipher().decrypt(raw))
    except PayPayError:
        raise
    except Exception:
        raise PayPayError("mobile_unreadable", "取り込んだPayPay（モバイル）の情報を読み取れません。取り込み直してください。") from None
    if not isinstance(data, dict) or not data.get("access_token") or not data.get("refresh_token"):
        return None   # 解除後（空）や未設定は「取り込みなし」として扱う
    return data


def set_mobile_account(access_token: str, refresh_token: str, device_uuid: str, account: str | None = None) -> None:
    """モバイルの受取トークンを取り込む（取り込み方式）。別の管理ツールで作ったトークンを貼り付ける。
    account を渡すと、そのアカウント（提携サーバーの持ち主の PayPay など）に取り込む。"""
    at, rt, du = (access_token or "").strip(), (refresh_token or "").strip(), (device_uuid or "").strip()
    if not TOKEN_CHARS_RE.fullmatch(at) or not TOKEN_CHARS_RE.fullmatch(rt):
        raise PayPayError("bad_mobile_token", "アクセストークンまたはリフレッシュトークンの形が正しくありません。")
    if not UUID_LOOSE_RE.fullmatch(du):
        raise PayPayError("bad_mobile_token", "Device-UUID の形が正しくありません（例: b57f484e-893d-3cdb-bf3f-831525685afc）。")
    with use_account(account):
        _write_mobile({"access_token": at, "refresh_token": rt, "device_uuid": du,
                       "refreshed_at": time.time(), "imported_at": time.time()})


def clear_mobile_account(account: str | None = None) -> None:
    """取り込んだモバイルのトークンを消す（受け取りはWeb経路に戻る）。オーナー以外の口座はファイルごと消す（接続の一覧から外す）。"""
    with use_account(account):
        _write_mobile({})
        aid = _ACTIVE_ACCOUNT.get()
        if aid:
            try:
                _mobile_file().unlink()
            except OSError:
                pass


def account_connected(account: str) -> bool:
    """その口座にトークンが入っているか（解除した空のファイルは「つながっていない」）。"""
    try:
        with use_account(account):
            return mobile_account() is not None
    except Exception:  # noqa: BLE001  鍵が違う・読めないときは、つながっていない扱い
        return False


# ---- Web ログインのセッション（連携＝OPA の承認など、「本人ログイン」が要る操作のため。2026-12-04）
# モバイルのトークンは app4 の Bearer。こちらは www.paypay.ne.jp に **ログインした本人** の Cookie。
# これがあると OPA の decision（連携の承認）が USER_NOT_FOUND にならずに通る。
_WEB_FILE = _ROOT / "web.enc"


def web_saved() -> bool:
    try:
        return bool(github_runtime_store.read_blob("paypay/web.enc", _WEB_FILE))
    except github_runtime_store.RuntimeStoreError:
        return True


def _write_web(data: dict) -> None:
    raw = _cipher().encrypt(json.dumps(data).encode())
    if github_runtime_store.enabled():
        try:
            github_runtime_store.write_blob("paypay/web.enc", raw)
        except github_runtime_store.RuntimeStoreError as exc:
            raise PayPayError("runtime_store", str(exc)) from exc
        return
    _write_private(_WEB_FILE, raw)


def web_session() -> dict | None:
    """保存した Web ログインのセッション（{cookies:{...}, saved_at}）。無ければ None。"""
    try:
        raw = github_runtime_store.read_blob("paypay/web.enc", _WEB_FILE)
    except github_runtime_store.RuntimeStoreError as exc:
        raise PayPayError("runtime_store", str(exc)) from exc
    if not raw:
        return None
    try:
        data = json.loads(_cipher().decrypt(raw))
    except PayPayError:
        raise
    except Exception:
        raise PayPayError("web_unreadable", "取り込んだPayPay（ウェブ）の情報を読み取れません。ログインし直してください。") from None
    if not isinstance(data, dict) or not isinstance(data.get("cookies"), dict) or not data["cookies"]:
        return None
    return data


def set_web_session(cookies: dict, access_token: str = "") -> None:
    """Web ログインの Cookie（と access_token）を取り込む（連携の承認などに使う）。値はログ・画面に出さない。"""
    cookies = {str(k): str(v) for k, v in (cookies or {}).items() if k and v}
    if not cookies:
        raise PayPayError("bad_web_session", "ウェブのログイン情報が空です。ログインし直してください。")
    _write_web({"cookies": cookies, "access_token": str(access_token or ""), "saved_at": time.time()})


def clear_web_session() -> None:
    _write_web({})


def _web_cookie_jar(session: dict):
    """保存した Cookie から aiohttp の CookieJar を作る（www.paypay.ne.jp 用）。"""
    from yarl import URL
    jar = aiohttp.CookieJar(unsafe=True)
    jar.update_cookies(session["cookies"], response_url=URL(OPA_BASE))
    return jar


OPA_CHECK_TOKEN = "https://www.paypay.ne.jp/app/v1/oauth/check_token"   # OPA_BASE はこの下で定義されるため、ここは文字列で持つ


def _web_headers(access_token: str = "") -> dict:
    """Web セッション（Cookie）で叩くときのヘッダー。access_token があれば X-USER-TOKEN に使う（本人の token）。"""
    h = {"Accept": "application/json, text/plain, */*", "Accept-Language": "ja", "Content-Type": "application/json",
         "Origin": OPA_BASE, "Referer": OPA_BASE + "/app/opa/user_authorization",
         "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15"}
    if access_token:
        h["X-USER-TOKEN"] = access_token
        h["Authorization"] = "Bearer " + access_token
    return h


async def web_verify(cookies: dict | None = None, access_token: str = "") -> dict:
    """Web ログインのセッションが「本人としてログイン済み」か確かめる。戻り値 {ok, reason}。
    判定は check_token（ログインしていないと通らない）。OPA の一覧はトークンだけでも通ってしまい当てにならないため使わない。
    cookies を渡せば保存前のそのセッションを試す（ログインの最中の検証用）。空なら保存済みを試す。"""
    saved = web_session() or {}
    cj = cookies if cookies is not None else saved.get("cookies")
    tok = access_token or (saved.get("access_token") if cookies is None else "")
    if not cj:
        return {"ok": False, "reason": "ウェブにログインしていません。"}
    headers = _web_headers(tok)
    from yarl import URL
    jar = aiohttp.CookieJar(unsafe=True)
    jar.update_cookies(cj, response_url=URL(OPA_BASE))
    try:
        async with _session(timeout=aiohttp.ClientTimeout(total=20), headers=headers, cookie_jar=jar) as s:
            async with s.post(OPA_CHECK_TOKEN, params={"payPayLang": "ja"}) as r:
                status = r.status
                try:
                    body = await r.json(content_type=None)
                except Exception:
                    body = None
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return {"ok": False, "reason": "通信エラー。少し待ってからお試しください。"}
    ok = status == 200 and bool(body)
    return {"ok": ok, "reason": "" if ok else "ウェブのログインが確認できません（この取り込み方では本人として認識されない可能性があります）。"}


def _mobile_headers(device_uuid: str, access_token: str | None = None) -> dict:
    h = dict(MOBILE_HEADERS)
    if device_uuid:
        h["Device-UUID"] = device_uuid
    if access_token:
        h["Authorization"] = "Bearer " + access_token
    return h


async def _mobile_refresh(account: dict) -> dict:
    """リフレッシュトークンでアクセストークンを取り直す。成功したら保存して返す。"""
    data = {"clientId": MOBILE_CLIENT_ID, "grantType": "refresh_token",
            "refreshToken": account["refresh_token"], "code": account["refresh_token"],
            "redirectUri": "paypay://oauth2/callback"}
    headers = _mobile_headers(account["device_uuid"])
    headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        async with _session(timeout=aiohttp.ClientTimeout(total=25), headers=headers) as session:
            async with session.post(MOBILE_REFRESH, params={"payPayLang": "ja"}, data=data) as r:
                status_code = r.status
                try:
                    body = await r.json(content_type=None)
                except Exception:
                    body = None
    except (aiohttp.ClientError, asyncio.TimeoutError):
        raise PayPayError("mobile_network", "PayPay（モバイル）の更新で通信エラーが発生しました。") from None
    payload = body.get("payload") if isinstance(body, dict) else None
    at = payload.get("accessToken") if isinstance(payload, dict) else None
    if not isinstance(at, str) or len(at) < 20:
        header = body.get("header") if isinstance(body, dict) else None
        rc = header.get("resultCode") if isinstance(header, dict) else None
        # 診断のため、HTTP状態と resultCode だけ記録する（トークン・本文は出さない）。
        _logger.warning("PayPay mobile refresh failed (http_status=%s resultCode=%s)", status_code, rc or "unavailable")
        # 401/403、または PayPay がはっきり失敗を返した（resultCode が S0000 以外）＝リフレッシュトークンが無効。
        # PayPay 側でログアウトされた・期限切れ等。待っても直らないので、取り込み直し（Mac で作り直し）を案内する。
        # resultCode が取れない（5xx・本文なし等の一時不調）ときだけ「少し待って」にする。
        if status_code in (401, 403) or (isinstance(rc, str) and rc and rc != "S0000"):
            raise PayPayError("mobile_login_required",
                              "PayPay（モバイル）の接続が切れました（PayPay側でログアウトされた可能性があります）。"
                              "Mac でトークンを作り直して、管理画面で取り込み直してください（送金はしないでください）。")
        raise PayPayError("mobile_refresh_failed", "PayPay（モバイル）のトークンを更新できませんでした。少し待ってからお試しください。")
    rt = payload.get("refreshToken") if isinstance(payload.get("refreshToken"), str) and payload.get("refreshToken") else account["refresh_token"]
    account = dict(account, access_token=at, refresh_token=rt, refreshed_at=time.time(), login_at=time.time())
    _write_mobile({k: account[k] for k in ("access_token", "refresh_token", "device_uuid", "refreshed_at", "imported_at") if k in account})
    return account


async def _fresh_mobile(force: bool = False) -> dict:
    """使えるモバイルのアカウントを返す。期限が近い・強制のときは更新する。"""
    account = mobile_account()
    if not account:
        raise PayPayError("mobile_login_required", "現在、決済を受け付けられません（受取側のPayPay未接続）。管理者にお知らせください。")
    account.setdefault("mode", "mobile")
    account["mode"] = "mobile"
    stale = time.time() - float(account.get("refreshed_at") or 0) > MOBILE_REFRESH_AFTER
    if force or stale:
        account = await _mobile_refresh(account)
        account["mode"] = "mobile"
    else:
        account["login_at"] = float(account.get("refreshed_at") or 0) or None
    return account


async def mobile_verify(access_token: str = "", refresh_token: str = "", device_uuid: str = "", account: str | None = None) -> dict:
    """モバイルのトークンが使えるか確かめる（残高の情報を1回取るだけ。受け取りはしない）。
    引数を渡したら保存前の試し、空なら保存済みで確かめる。戻り値は {ok, balance, reason}。"""
    with use_account(account):
        return await _mobile_verify(access_token, refresh_token, device_uuid)


async def _mobile_verify(access_token: str = "", refresh_token: str = "", device_uuid: str = "") -> dict:
    if access_token or refresh_token or device_uuid:
        account = {"access_token": (access_token or "").strip(), "refresh_token": (refresh_token or "").strip(),
                   "device_uuid": (device_uuid or "").strip(), "refreshed_at": 0}
    else:
        account = mobile_account()
        if not account:
            return {"ok": False, "reason": "未接続（取り込んでいません）"}
    try:
        account = await _mobile_refresh(account)   # まず更新を通す（これが通れば接続は生きている）
    except PayPayError as exc:
        return {"ok": False, "reason": exc.message}
    headers = _mobile_headers(account["device_uuid"], account["access_token"])
    try:
        async with _session(timeout=aiohttp.ClientTimeout(total=20), headers=headers) as session:
            async with session.get(MOBILE_BALANCE, params={"payPayLang": "ja"}) as r:
                try:
                    body = await r.json(content_type=None)
                except Exception:
                    body = None
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return {"ok": False, "reason": "残高の確認で通信エラー"}
    header = body.get("header") if isinstance(body, dict) else None
    if not isinstance(header, dict) or header.get("resultCode") != "S0000":
        rc = header.get("resultCode") if isinstance(header, dict) else "?"
        return {"ok": False, "reason": f"残高を確認できません（{rc}）"}
    payload = body.get("payload") if isinstance(body, dict) else {}
    return {"ok": True, "reason": "", "balance": _balance_of(payload)}


# ---- 請求リンク方式（受け取りPOST を使わず、取引履歴で照合する）----------------------------------
async def _mobile_get(path_url: str, params: dict):
    """モバイルのトークンで GET（401ならトークンを更新して1回だけやり直す）。戻り値は (HTTPステータス, 本文)。"""
    account = await _fresh_mobile(force=False)
    for attempt in range(2):
        headers = _mobile_headers(account["device_uuid"], account["access_token"])
        try:
            async with _session(timeout=aiohttp.ClientTimeout(total=25), headers=headers) as session:
                async with session.get(path_url, params=params) as r:
                    status = r.status
                    try:
                        body = await r.json(content_type=None)
                    except Exception:
                        body = None
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise PayPayError("mobile_network", "PayPay（モバイル）で通信エラーが発生しました。") from None
        if status in (401, 403) and attempt == 0:
            account = await _fresh_mobile(force=True)
            continue
        return status, body
    return status, body


async def _mobile_post(path_url: str, params: dict, json_body: dict):
    account = await _fresh_mobile(force=False)
    for attempt in range(2):
        headers = _mobile_headers(account["device_uuid"], account["access_token"])
        headers["Content-Type"] = "application/json"
        try:
            async with _session(timeout=aiohttp.ClientTimeout(total=25), headers=headers) as session:
                async with session.post(path_url, params=params, json=json_body) as r:
                    status = r.status
                    try:
                        body = await r.json(content_type=None)
                    except Exception:
                        body = None
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise PayPayError("mobile_network", "PayPay（モバイル）で通信エラーが発生しました。") from None
        if status in (401, 403) and attempt == 0:
            account = await _fresh_mobile(force=True)
            continue
        return status, body
    return status, body


async def mobile_get_raw(full_url: str):
    """クエリに生の URL が入る GET（getBarcodeInfo の code= は https://qr.paypay.ne.jp/… という URL）。
    aiohttp は params で渡すと値を再エンコードし code が壊れるため、全部を URL に組み込み encoded=True で送る
    （params は空にして update_query を通さない）。戻り値は (HTTPステータス, 本文)。"""
    from yarl import URL
    return await _mobile_get(URL(full_url, encoded=True), {})


# ---------------------------------------------------------------- OPA（PayPay オープン決済）のアカウント連携（2026-12-04）
# 外部サービス（例：Uber Eats）の「連携リンク」を承認して、その相手が PayPay で決済できるようにする。
# 承認はアプリ用トークン（Bearer＋X-USER-TOKEN）で行う（Web ログイン＝SMS は要らない。2026-12-04 実地で確認）。
OPA_BASE = "https://www.paypay.ne.jp"
OPA_AUTHORIZATIONS = OPA_BASE + "/app/opa/customer/v1/authorizations"
OPA_SESSIONS = OPA_BASE + "/app/opa/auth/v1/sessions"
OPA_SCOPES_JA = {
    "direct_debit": "残高から引き落とす（相手がいつでも決済できる）",
    "get_balance": "残高を見る",
    "preauth_capture_native": "支払いを仮押さえして、あとで確定する",
    "continuous_payments": "継続して支払う（サブスクなど）",
    "pending_payments": "保留中の支払いを処理する",
    "merchant_payments": "加盟店としての支払い",
    "user_profile": "プロフィール（名前など）を見る",
    "user_authorization": "アカウント連携",
}


def opa_scope_ja(scope: str) -> str:
    return OPA_SCOPES_JA.get(scope, scope)


def opa_decode(url_or_token: str) -> dict:
    """連携リンク（…/opa/user_authorization?apiKey=…&requestToken=…）を読む。ネットには出ない
    （requestToken は JWT。中身＝連携先・権限 を読むだけで、署名は確認しない）。
    戻り値 {apiKey, requestToken, iss, redirect, scopes:[...], reference_id}。読めなければ PayPayError。"""
    import base64 as _b64
    from urllib.parse import parse_qs, urlparse
    s = (url_or_token or "").strip()
    api_key, token = "", ""
    if "apiKey=" in s or "requestToken=" in s or s.lower().startswith("http"):
        q = parse_qs(urlparse(s).query)
        api_key = (q.get("apiKey") or [""])[0].strip()
        token = (q.get("requestToken") or [""])[0].strip()
    if not token and s.count(".") == 2 and " " not in s:
        token = s
    if not token:
        raise PayPayError("opa_link", "連携リンクが読めません。`…/opa/user_authorization?apiKey=…&requestToken=…` の形のリンクを貼ってください。")
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        claims = json.loads(_b64.urlsafe_b64decode(part))
    except Exception:
        raise PayPayError("opa_link", "連携リンクの中身を読めませんでした。リンクが正しいか確認してください。") from None
    scopes = [x.strip() for x in str(claims.get("scope") or "").split(",") if x.strip()]
    return {"apiKey": api_key, "requestToken": token, "iss": str(claims.get("iss") or ""),
            "redirect": str(claims.get("redirectUrl") or ""), "scopes": scopes,
            "reference_id": str(claims.get("referenceId") or "")}


def _opa_headers(account: dict) -> dict:
    tok = account["access_token"]
    h = _mobile_headers(account["device_uuid"], tok)
    h.update({"X-USER-TOKEN": tok, "Content-Type": "application/json", "Accept": "application/json",
              "Origin": OPA_BASE, "Referer": OPA_BASE + "/app/opa/user_authorization",
              "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"})
    return h


async def _opa_call(method: str, url: str, json_body: dict | None = None):
    """OPA の API を叩く（アプリ用トークン。401 なら1回だけ更新してやり直す）。戻り値 (status, body)。"""
    account = await _fresh_mobile(force=False)
    for attempt in range(2):
        headers = _opa_headers(account)
        try:
            async with _session(timeout=aiohttp.ClientTimeout(total=25), headers=headers) as session:
                async with session.request(method, url, params={"payPayLang": "ja"}, json=json_body) as r:
                    status = r.status
                    try:
                        body = await r.json(content_type=None)
                    except Exception:
                        body = None
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise PayPayError("opa_network", "PayPay との通信でエラーが発生しました。少し待ってからお試しください。") from None
        if status == 401 and attempt == 0:
            account = await _fresh_mobile(force=True)
            continue
        return status, (body if isinstance(body, dict) else {})
    return status, (body if isinstance(body, dict) else {})


def _opa_reason(status: int, code: str | None) -> str:
    return {
        "OPA_CLIENT_NOT_FOUND": "連携先が見つかりません（リンクの apiKey が正しくないか、提供元で無効になっています）。",
        "UNAUTHORIZED": "PayPay の接続が切れています。Mac でトークンを取り込み直してください。",
        "INVALID_REQUEST_PARAMS": "連携に必要な項目（権限など）が足りません。別の連携リンクをお試しください。",
        "INTERNAL_SERVER_ERROR": "PayPay 側で一時的なエラーが起きました。少し待ってからお試しください。",
        "USER_NOT_FOUND": "この方法では連携を完了できません（PayPay が本人のログインを求めています）。",
    }.get(code or "", f"連携できませんでした（{code or ('HTTP ' + str(status))}）。")


async def opa_list() -> list:
    """いま連携しているサービスの一覧（読むだけ）。各要素は PayPay が返すそのまま（clientId・clientName・scope など）。"""
    status, body = await _opa_call("GET", OPA_AUTHORIZATIONS)
    ri = body.get("resultInfo") or {}
    if status != 200 or ri.get("code") != "SUCCESS":
        raise PayPayError("opa_list", _opa_reason(status, ri.get("code")))
    return (body.get("data") or {}).get("authorizations") or []


async def _opa_post(session, url: str, json_body: dict):
    async with session.post(url, params={"payPayLang": "ja"}, json=json_body) as r:
        status = r.status
        try:
            body = await r.json(content_type=None)
        except Exception:
            body = None
    return status, (body if isinstance(body, dict) else {})


# デバッグ用：直近の連携（OPA）の足あと。各段の HTTP 状態・結果コードだけ（秘密は残さない）。
_OPA_LAST_DIAG: list = []


def _opa_diag(step: str, status, body) -> None:
    ri = body.get("resultInfo") if isinstance(body, dict) else None
    code = (ri.get("code") if isinstance(ri, dict) else "") or ""
    msg = (ri.get("message") if isinstance(ri, dict) else "") or ""
    _OPA_LAST_DIAG.append({"step": step, "http": status, "code": str(code)[:40], "info": str(msg)[:100]})


def opa_diag_text() -> str:
    if not _OPA_LAST_DIAG:
        return "（連携の記録はまだありません。連携を試すと、ここに各段の状態が残ります。）"
    out = ["🧪 **連携の足あと**（秘密は含みません）"]
    for d in _OPA_LAST_DIAG[-8:]:
        bits = [f"HTTP {d['http']}" if d.get("http") not in ("", None) else "", d.get("code") or "", d.get("info") or ""]
        out.append(f"・**{d['step']}**：" + (" / ".join(b for b in bits if b) or "—"))
    return "\n".join(out)


async def opa_authorize(api_key: str, scopes, request_token: str = "") -> dict:
    """連携を承認する（相手がお店の PayPay で決済できるようになる・取り消すまで続く）。SMS/Web ログインは要らない。
    流れ（アプリと同じ・1つの Cookie セッションで通す）：
      ① 連携セッションを作る（openApiSessionId の Cookie が付く）
      ② 権限を記録する（POST …/customer/v1/authorizations・成功は 201）
      ③ 承認する（POST …/auth/v1/sessions/{sid}/decision {decision:"accepted"}）→ 相手（Uber 等）に戻すコードが返る
      ④ 戻り先（redirectUrl＋コード）があれば、たどって相手に「連携できた」を知らせる
    request_token が無いと ①③ ができない（②だけでは相手に通知されない）。戻り値 {ok, code, reason, data, redirect}。"""
    key = (api_key or "").strip().upper()
    raw_key = (api_key or "").strip()
    scopes = [str(x).strip() for x in (scopes or []) if str(x).strip()]
    if not key or not scopes:
        return {"ok": False, "code": "bad_request", "reason": "連携先（apiKey）と権限（scope）が必要です。"}
    account = await _fresh_mobile(force=False)
    headers = _opa_headers(account)
    web = web_session()                     # Web ログインの Cookie / token があれば、本人として decision を通せる
    jar = aiohttp.CookieJar(unsafe=True)
    if web:
        jar = _web_cookie_jar(web)
        if web.get("access_token"):         # X-USER-TOKEN / Authorization を本人（Web）の token に差し替える
            headers = dict(headers, **{"X-USER-TOKEN": web["access_token"], "Authorization": "Bearer " + web["access_token"]})
    _OPA_LAST_DIAG.clear()
    _OPA_LAST_DIAG.append({"step": "web", "info": "ウェブログインあり" if web else "ウェブログインなし（decision が本人判定で止まる可能性）"})
    try:
        async with _session(timeout=aiohttp.ClientTimeout(total=25), headers=headers, cookie_jar=jar) as session:
            sid = ""
            if request_token:   # ① セッション
                try:
                    s_status, s_body = await _opa_post(session, OPA_SESSIONS, {"action": "user_authorization",
                                                                              "request": {"apiKey": raw_key, "requestToken": request_token}})
                    _opa_diag("session", s_status, s_body)
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    _OPA_LAST_DIAG.append({"step": "session", "info": "通信エラー"})
                sid = next((c.value for c in jar if c.key == "openApiSessionId"), "")
                _OPA_LAST_DIAG.append({"step": "session-id", "info": "取得" if sid else "取得できず"})
            # ② 権限を記録（成功は 201・hasScope）
            g_status, g_body = await _opa_post(session, OPA_AUTHORIZATIONS, {"apiKey": key, "scope": scopes})
            _opa_diag("grant", g_status, g_body)
            grant_ok = 200 <= g_status < 300 and (g_body.get("resultInfo") or {}).get("code") == "SUCCESS"
            data = dict(g_body.get("data") or {})
            # ③ 承認（decision）→ 相手に戻すコード。これが「連携完了」を相手に伝える本体
            redirect = ""
            dec_code = None
            if sid:
                d_status, d_body = await _opa_post(session, OPA_SESSIONS + f"/{sid}/decision", {"decision": "accepted"})
                _opa_diag("decision", d_status, d_body)
                dec_code = (d_body.get("resultInfo") or {}).get("code")
                d_data = d_body.get("data") or {}
                if isinstance(d_data, dict):
                    data.update({k: v for k, v in d_data.items() if k not in data})
                    base = d_data.get("redirectUrl") or ""
                    params = d_data.get("redirectParams") or {}
                    if base:
                        from urllib.parse import urlencode
                        redirect = base + (("?" + urlencode(params)) if params else "")
    except (aiohttp.ClientError, asyncio.TimeoutError):
        raise PayPayError("opa_network", "PayPay との通信でエラーが発生しました。少し待ってからお試しください。") from None
    # ④ 戻り先をたどって、相手に知らせる（本文は読まない・失敗してもよい）。
    # **必ず別の、認証ヘッダーも Cookie も無いセッションで**行う。お店のセッションのまま行くと、Authorization・X-USER-TOKEN
    # （お店の PayPay を動かせるトークン）や PayPay の Cookie を、相手（連携先）のサーバーに渡してしまう（2026-12-06 レビューで発見・修正）。
    if redirect:
        try:
            async with _session(timeout=aiohttp.ClientTimeout(total=20),
                                headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"}) as plain:
                async with plain.get(redirect, allow_redirects=True) as rr:
                    await rr.read()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass
    if (dec_code == "SUCCESS") or (dec_code is None and grant_ok):
        return {"ok": True, "code": dec_code or "SUCCESS", "data": data, "redirect": redirect,
                "notified": bool(redirect), "decided": dec_code == "SUCCESS", "granted": grant_ok}
    final = dec_code or (g_body.get("resultInfo") or {}).get("code")
    return {"ok": False, "code": dec_code or str(g_status), "reason": _opa_reason(g_status, final),
            "needs_app": final in ("USER_NOT_FOUND", "UNAUTHORIZED"), "granted": grant_ok}


_QR_LINK_RE = re.compile(r"https://qr\.paypay\.ne\.jp/[A-Za-z0-9._~-]{6,64}", re.I)


async def resolve_payment_link(url: str, max_hops: int = 6) -> dict:
    """貼られたリンク（購入後にリダイレクトするもの等）が qr.paypay.ne.jp を直接含まないとき、
    https のリダイレクトを辿って、最終的な PayPay 支払いリンク（https://qr.paypay.ne.jp/…）を探す。
    ・辿るのは https だけ・最大 max_hops 回・本文は読まない（URL と Location だけ見る）。
    ・出口プロキシ（住宅IP）があればそれを通す。お金は動かない。
    戻り値 {"code": 見つけた支払いリンク or ""、"chain": 辿った先の URL（道のり）のリスト}。"""
    from yarl import URL
    cur = str(url or "").strip()
    chain: list[str] = []
    seen: set[str] = set()
    try:
        async with _session(timeout=aiohttp.ClientTimeout(total=12, sock_connect=6)) as session:
            for _ in range(max(1, max_hops)):
                m = _QR_LINK_RE.search(unquote(cur))     # いまの URL（符号化されていても）に支払いリンクが入っていれば、それ
                if m:
                    return {"code": m.group(0), "chain": chain}
                if not cur.lower().startswith("https://") or cur in seen:
                    return {"code": "", "chain": chain}  # これ以上は辿れない（http・独自スキーム・堂々巡り）
                seen.add(cur)
                try:
                    async with session.get(cur, allow_redirects=False, headers={"User-Agent": USER_AGENT}) as r:
                        loc = r.headers.get("Location")
                        final = str(r.url)
                        status = r.status
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    return {"code": "", "chain": chain}
                if not loc:                              # リダイレクトされなかった → 最終 URL の中を最後に一度見る
                    m = _QR_LINK_RE.search(unquote(final))
                    return {"code": m.group(0) if m else "", "chain": chain}
                cur = str(URL(final).join(URL(loc)))     # 相対 Location も絶対 URL に直す
                chain.append(f"{status} {cur}")
    except Exception:  # noqa: BLE001  ネットワーク系はすべて「見つからなかった」に倒す（お金は動かない読み取りのため）
        return {"code": "", "chain": chain}
    return {"code": "", "chain": chain}


async def create_billing_link(amount: int, account: str | None = None) -> dict:
    """お店の請求リンク（P2P Code）を作る。お客さんはこのリンクに払う。戻り値は {link, code}。
    account を渡すと、そのアカウント（提携サーバーの持ち主の PayPay）で作る＝その人が受け取る。"""
    if not isinstance(amount, int) or not 1 <= amount <= 1000000:
        raise PayPayError("bad_amount", "金額が正しくありません。")
    with use_account(account):
        return await _create_billing_link(amount)


async def _create_billing_link(amount: int) -> dict:
    status, body = await _mobile_post(MOBILE_CREATE_CODE, {"payPayLang": "ja"},
                                      {"amount": amount, "sessionId": str(uuid4())})
    header = body.get("header") if isinstance(body, dict) else None
    if status in (401, 403) or (isinstance(header, dict) and header.get("resultCode") in ("S0001", "S0002")):
        raise PayPayError("mobile_login_required", "PayPay（モバイル）の接続が切れました。管理画面で接続し直してください。")
    payload = body.get("payload") if isinstance(body, dict) else None
    if not isinstance(header, dict) or header.get("resultCode") != "S0000" or not isinstance(payload, dict):
        rc = header.get("resultCode") if isinstance(header, dict) else "?"
        raise PayPayError("billing_create_failed", f"請求リンクを作れませんでした（{rc}）。")
    link, code = _extract_billing_link(payload)
    if not link:
        keys = _shape_keys(payload)
        pc = payload.get("p2pCode")
        hint = f"p2pCode型=str 長さ={len(pc)} 値={pc[:160]}" if isinstance(pc, str) else f"p2pCode型={type(pc).__name__} 値={str(pc)[:160]}"
        raise PayPayError("billing_create_failed", f"請求リンクの形を確認できませんでした。（応答の項目: {keys}｜{hint}）")
    return {"link": link, "code": code}


def _shape_keys(payload: dict, limit: int = 20) -> str:
    """応答のキー名だけを拾う（値は出さない）。未知の項目名を1回で把握するため。ネストも1段だけ辿る。"""
    out: list = []
    if isinstance(payload, dict):
        for k, v in payload.items():
            if isinstance(v, dict):
                inner = ", ".join(list(v.keys())[:8])
                out.append(f"{k}{{{inner}}}")
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                out.append(f"{k}[{', '.join(list(v[0].keys())[:8])}]")
            else:
                out.append(k)
    return ", ".join(out[:limit]) or "（なし）"


_P2P_URL_KEYS = ("link", "url", "shareLink", "qrCodeUrl", "p2pCodeUrl", "p2pLink", "codeUrl", "webLink")
# コード専用キー。値はゆるく（URLセーフ文字）受けて、リンクはこちらで組み立てる。
# sessionId（UUID）や expiryDate を誤って拾わないよう、ここに挙げたキー以外はコード扱いしない。
_P2P_CODE_KEYS = ("p2pCode", "p2pcode", "verificationCode", "codeId", "code")
_P2P_CODE_LOOSE = re.compile(r"[A-Za-z0-9._~-]{6,256}\Z")
# 実機の p2pCode は完全なURLで、ドメインは qr.paypay.ne.jp のことがある（pay. ではない）。
# どのサブドメインの *.paypay.ne.jp でも、そのまま使えるリンクとして拾う。
_PAYPAY_LINK_RE = re.compile(r"https://[A-Za-z0-9.-]+\.paypay\.ne\.jp/[A-Za-z0-9._~/-]{4,160}", re.I)


def _link_and_code(link: str):
    return link, link.rstrip("/").rsplit("/", 1)[-1]


def _extract_billing_link(payload: dict):
    """請求リンク（完全なURL）とコードを取り出す。実機は payload.p2pCode に完全なURLが入る
    （例: https://qr.paypay.ne.jp/p2p01_xxxx）。戻り値は (link, code)。見つからなければ ("", "")。"""
    # 1) コード/URLキーの文字列から PayPay リンク（pay. でも qr. でも）をそのまま拾う。
    for key in (*_P2P_CODE_KEYS, *_P2P_URL_KEYS):
        v = payload.get(key)
        if isinstance(v, str):
            m = _PAYPAY_LINK_RE.search(v)
            if m:
                return _link_and_code(m.group(0))
            if key in _P2P_CODE_KEYS and _P2P_CODE_LOOSE.fullmatch(v):   # 裸のコードの版への保険
                return f"https://pay.paypay.ne.jp/{v}", v
        if isinstance(v, dict):
            for vv in v.values():
                if isinstance(vv, str):
                    m = _PAYPAY_LINK_RE.search(vv)
                    if m:
                        return _link_and_code(m.group(0))
    # 2) 応答全体を文字列にして PayPay リンクを探す（キー名・入れ子に依存しない最後の網）。
    try:
        blob = json.dumps(payload, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        blob = str(payload)
    m = _PAYPAY_LINK_RE.search(blob)
    return _link_and_code(m.group(0)) if m else ("", "")


def _id_match(a: str, b: str) -> bool:
    """取引番号の一致。完全一致か、短い方が十分長い（10文字以上）ときだけ含みも許す（短いIDの誤一致を防ぐ）。"""
    if a == b:
        return True
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 10 and short in long


# 取引履歴の項目名は PayPay の版で揺れるので、候補を多めに持っておく（実レスポンスで1つが当たる）。
_HIST_ID_KEYS = ("orderId", "subOrderId", "transactionId", "merchantOrderId", "orderNo", "id", "requestId")
_HIST_AMOUNT_KEYS = ("totalAmount", "amount", "receivedAmount", "orderAmount", "settledAmount", "transactionAmount")
_HIST_STATUS_KEYS = ("orderStatus", "status", "transactionStatus", "paymentStatus", "state")
_HIST_LIST_KEYS = ("paymentInfoList", "historyList", "paymentHistoryList", "walletHistoryList", "list", "payments", "items", "transactions", "history")
_HIST_ITEM_PATHS = ("transaction", "order", "payment", "detail")   # 項目がもう一段ネストしている場合の受け皿


def _history_item_amount(item: dict):
    for key in _HIST_AMOUNT_KEYS:
        v = item.get(key)
        if type(v) in (int, float):
            return int(v)
        if isinstance(v, dict):                       # {"amount": 300, "currency": "JPY"} 形
            for k2 in ("amount", "value"):
                if type(v.get(k2)) in (int, float):
                    return int(v[k2])
    return None


def _history_item_id(item: dict) -> str:
    for key in _HIST_ID_KEYS:
        v = item.get(key)
        if isinstance(v, (str, int)) and str(v):
            return str(v)
    return ""


def _history_item_status(item: dict) -> str:
    for key in _HIST_STATUS_KEYS:
        v = item.get(key)
        if isinstance(v, str) and v:
            return v
    return ""


def _history_items(payload) -> list:
    """レスポンスから取引の一覧を取り出す。版によってキーが違うので候補を順に探す。"""
    if not isinstance(payload, dict):
        return []
    for key in _HIST_LIST_KEYS:
        v = payload.get(key)
        if isinstance(v, list):
            return v
    for v in payload.values():                        # 候補名に無ければ、辞書を含むリストを拾う
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v
    return []


def _history_flatten(item: dict) -> dict:
    """項目がもう一段ネストしている版のために、内側の辞書をマージして平らに見る。"""
    if not isinstance(item, dict):
        return {}
    flat = dict(item)
    for key in _HIST_ITEM_PATHS:
        inner = item.get(key)
        if isinstance(inner, dict):
            for k, val in inner.items():
                flat.setdefault(k, val)
    return flat


# 本物の応答（2026-11-30 に確認）：payload.paymentInfoList[] の各項目は
#   orderInfo{orderId(取引番号・20桁), orderType("P2PRECEIVE"/"P2PSEND"…), statusInfo{orderStatus("SUCCESS")}}
#   participantDetails{amountDetail{amount{value}, dateTime(ISO), prefix("+")}}
HISTORY_INCOMING = ("P2PRECEIVE",)   # 入金として認める取引の種類（お店が受け取ったもの）


def _history_norm(raw) -> dict:
    """取引1件を {id, amount, status, kind, when} にそろえる。本物の形を先に読み、違えば昔の候補キーで読む。"""
    if not isinstance(raw, dict):
        return {}
    info = raw.get("orderInfo")
    if isinstance(info, dict):
        detail = (raw.get("participantDetails") or {}).get("amountDetail") or {}
        value = (detail.get("amount") or {}).get("value") if isinstance(detail.get("amount"), dict) else None
        return {"id": str(info.get("orderId") or ""), "amount": int(value) if type(value) in (int, float) else None,
                "status": str((info.get("statusInfo") or {}).get("orderStatus") or ""),
                "kind": str(info.get("orderType") or ""), "when": _history_item_date({"date": detail.get("dateTime")}),
                "keys": sorted(raw.keys())[:16]}
    item = _history_flatten(raw)
    if not item:
        return {}
    return {"id": _history_item_id(item), "amount": _history_item_amount(item), "status": _history_item_status(item),
            "kind": str(item.get("orderType") or ""), "when": _history_item_date(item), "keys": sorted(item.keys())[:16]}


async def _history_page(page_size: int = 20, next_key: str | None = None):
    params = {"pageSize": str(page_size), "orderTypes": "", "paymentMethodTypes": "", "isOverdraftOnly": "false", "payPayLang": "ja"}
    if next_key:
        params["nextPageKey"] = next_key
    return await _mobile_get(MOBILE_HISTORY, params)


def _yen(payload, group: str, key: str):
    v = (((payload.get(group) or {}) if isinstance(payload, dict) else {}).get(key) or {})
    v = v.get("balance") if isinstance(v, dict) else None
    return int(v) if type(v) in (int, float) else None


def _balance_of(payload) -> int | None:
    """残高（円）＝ PayPay マネー＋マネーライト（ポイントは残高に入れない）。
    内訳が無い形のときだけ walletSummary の合計（allTotalBalanceInfo など）を使う。"""
    money = [_yen(payload, "walletDetail", k) for k in ("emoneyBalanceInfo", "prepaidBalanceInfo")]
    if any(v is not None for v in money):
        return sum(v or 0 for v in money)
    summary = payload.get("walletSummary") if isinstance(payload, dict) else None
    if isinstance(summary, dict):
        for key in ("allTotalBalanceInfo", "totalBalanceInfo", "usableBalanceInfoWithoutCashback"):
            v = (summary.get(key) or {}).get("balance") if isinstance(summary.get(key), dict) else None
            if type(v) in (int, float):
                return int(v)
        for key in ("total", "totalBalance", "balance"):
            if type(summary.get(key)) in (int, float):
                return int(summary[key])
    return None


async def history_snapshot(account: str | None = None) -> list:
    """いまの取引履歴（新しい方から1ページ）の取引番号。請求リンクを出す直前に控えておき、照合のとき
    「これより前からあった取引」を入金として認めないために使う（昔の支払い・返金の番号の使い回しを防ぐ）。"""
    with use_account(account):
        return await _history_snapshot()


async def _history_snapshot() -> list:
    status, body = await _history_page(20)
    header = body.get("header") if isinstance(body, dict) else None
    if status in (401, 403) or (isinstance(header, dict) and header.get("resultCode") in ("S0001", "S0002")):
        raise PayPayError("mobile_login_required", "PayPay（モバイル）の接続が切れました。管理画面で接続し直してください。")
    if not isinstance(header, dict) or header.get("resultCode") != "S0000":
        raise PayPayError("billing_create_failed", "PayPay の取引履歴を確認できませんでした。少し待ってからお試しください。")
    ids = [_history_norm(raw).get("id") for raw in _history_items(body.get("payload") or {})]
    return [i for i in ids if i]


def billing_used_by(code: str, exclude_order_id: str = "") -> str | None:
    """この "bill:取引番号" を、台帳の上で別の注文がもう使っていれば、その注文番号（注文の記録が消えた後でも分かる）。"""
    digest = hashlib.sha256(code.encode()).hexdigest()
    with _ledger() as db:
        row = db.execute("SELECT order_id FROM links WHERE digest=?", (digest,)).fetchone()
    return row[0] if row and row[0] != exclude_order_id else None


async def verify_by_history(order_no: str, amount: int, pages: int = 5, known=None, account: str | None = None) -> dict:
    """取引番号（お客さんが入れる注文ID）が、お店の取引履歴にあり、金額が一致して受け取り済みか確かめる。
    account を渡すと、そのアカウント（提携サーバーの持ち主の PayPay）の履歴で確かめる。
    戻り値は {verified, reason, order_id, amount}。履歴を読むだけ（受け取りPOSTはしない）。
    PayPay の版で項目名が揺れるため候補を多めに許容し、見つからないときは実際の項目キーを reason に添える
    （次に本当のキー名が分かるように。値は出さない）。"""
    order_no = (order_no or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{6,80}", order_no):
        return {"verified": False, "reason": "取引番号の形が正しくありません。"}
    with use_account(account):
        return await _verify_by_history(order_no, amount, pages, known)


async def _verify_by_history(order_no: str, amount: int, pages: int = 5, known=None) -> dict:
    page_token = None
    seen = 0
    sample_keys: list = []
    for _ in range(max(1, pages)):
        status, body = await _history_page(20, page_token)
        header = body.get("header") if isinstance(body, dict) else None
        if status in (401, 403) or (isinstance(header, dict) and header.get("resultCode") in ("S0001", "S0002")):
            raise PayPayError("mobile_login_required", "PayPay（モバイル）の接続が切れました。管理画面で接続し直してください。")
        if not isinstance(header, dict) or header.get("resultCode") != "S0000":
            rc = header.get("resultCode") if isinstance(header, dict) else "?"
            return {"verified": False, "reason": f"取引履歴を確認できませんでした（{rc}）。少し待ってからお試しください。"}
        payload = body.get("payload") if isinstance(body, dict) else {}
        for raw_item in _history_items(payload):
            item = _history_norm(raw_item)
            if not item:
                continue
            seen += 1
            if not sample_keys:
                sample_keys = item["keys"]
            iid = item["id"]
            if known is not None and iid in known:   # 請求リンクを出す前からあった取引 → ここから先は全部それより古い
                return {"verified": False, "reason": "まだ入金が確認できません（取引番号が違うか、反映待ちです）。"
                        if not _id_match(order_no, iid) else "この取引は、このご注文より前のものです。今回のお支払いの取引番号を入れてください。"}
            if iid and _id_match(order_no, iid):
                amt, status_name, kind = item["amount"], item["status"], item["kind"]
                if kind and kind not in HISTORY_INCOMING:   # お店が送った側（返金など）の取引は、入金ではない
                    return {"verified": False, "order_id": iid, "reason": "この取引は、お店への入金ではありません。お支払いの取引番号を入れてください。"}
                if amt is not None and abs(amt) == amount and (not HISTORY_RECEIVED or status_name in HISTORY_RECEIVED or not status_name):
                    return {"verified": True, "reason": "", "order_id": iid, "amount": abs(amt)}
                return {"verified": False, "order_id": iid,
                        "reason": f"見つかりましたが、金額か状態が一致しません（金額 {amt}／状態 {status_name or '不明'}）。"}
        nxt = payload.get("nextPageKey") if isinstance(payload, dict) else None
        if (payload.get("hasNextPage") or nxt) and nxt:
            page_token = nxt
            continue
        break
    reason = "まだ入金が確認できません（取引番号が違うか、反映待ちです）。"
    if seen == 0:
        reason = "取引履歴が空、または項目の取り出しに失敗しました。"
    if sample_keys:   # 実際の項目キーを添える（値は出さない）。本当のキー名を1回で把握するため。
        reason += f"（履歴{seen}件を確認。項目キー: {', '.join(sample_keys)}）"
    return {"verified": False, "reason": reason}


# 取引の日時キー候補（版で揺れる）。文字列（ISO）か、epoch 秒/ミリ秒。
_HIST_DATE_KEYS = ("completedAt", "requestedAt", "createdAt", "transactionAt", "orderedAt",
                   "updatedAt", "paymentAt", "date", "timeStamp", "timestamp")


def _history_item_date(item: dict) -> str:
    for key in _HIST_DATE_KEYS:
        v = item.get(key)
        if isinstance(v, str) and v:
            dt = _parse_time(v)
            if dt:
                return dt.astimezone().strftime("%m/%d %H:%M")
            return v[:16]
        if isinstance(v, (int, float)) and v > 1_000_000_000:   # epoch 秒 or ミリ秒
            ts = v / 1000 if v > 1_000_000_000_000 else v
            try:
                return datetime.fromtimestamp(ts, timezone.utc).astimezone().strftime("%m/%d %H:%M")
            except (ValueError, OverflowError, OSError):
                return ""
    return ""


BALANCE_MONEY = (("walletDetail", "emoneyBalanceInfo", "PayPay マネー"),
                 ("walletDetail", "prepaidBalanceInfo", "PayPay マネーライト"))
BALANCE_USE = (("walletSummary", "transferableBalanceInfo", "送金できる"),
               ("walletSummary", "payoutableBalanceInfo", "出金できる"))
BALANCE_POINTS = (("walletDetail", "totalPayPayPointsInfo", "ポイント"),
                  ("walletDetail", "limitedPointBalanceInfo", "うち期間限定"),
                  ("walletDetail", "cashBackBalanceInfo", "付与待ち"))
BALANCE_LABELS = BALANCE_MONEY + BALANCE_USE + BALANCE_POINTS


async def mobile_balance_detail(account: str | None = None) -> dict:
    """残高の内訳。本物の形：payload.walletSummary／walletDetail の *Info.balance。
    戻り値 {ok, reason, balance（マネー＋マネーライト・ポイントは入れない）, money/use/points:[(名前, 値)]}。値が無い・0 の行は省く
    （マネー・マネーライトは0でも出す）。"""
    with use_account(account):
        return await _mobile_balance_detail()


async def _mobile_balance_detail() -> dict:
    try:
        _status, body = await _mobile_get(MOBILE_BALANCE, {"payPayLang": "ja"})
    except PayPayError as exc:
        return {"ok": False, "reason": exc.message, "rows": []}
    header = body.get("header") if isinstance(body, dict) else None
    if not isinstance(header, dict) or header.get("resultCode") != "S0000":
        return {"ok": False, "reason": f"残高を確認できません（{header.get('resultCode') if isinstance(header, dict) else '?'}）", "rows": []}
    p = body.get("payload") or {}

    def pick(table, keep_zero=False):
        out = []
        for group, key, label in table:
            v = _yen(p, group, key)
            if v is not None and (v or keep_zero):
                out.append((label, v))
        return out
    return {"ok": True, "reason": "", "balance": _balance_of(p), "money": pick(BALANCE_MONEY, True),
            "use": pick(BALANCE_USE, True), "points": pick(BALANCE_POINTS)}


async def mobile_balance(account: str | None = None) -> dict:
    """お店のPayPay残高を見る（受け取りはしない）。戻り値 {ok, balance, reason}。"""
    with use_account(account):
        return await _mobile_balance()


async def _mobile_balance() -> dict:
    try:
        _status, body = await _mobile_get(MOBILE_BALANCE, {"payPayLang": "ja"})
    except PayPayError as exc:
        return {"ok": False, "reason": exc.message}
    header = body.get("header") if isinstance(body, dict) else None
    if not isinstance(header, dict) or header.get("resultCode") != "S0000":
        rc = header.get("resultCode") if isinstance(header, dict) else "?"
        return {"ok": False, "reason": f"残高を確認できません（{rc}）"}
    payload = body.get("payload") if isinstance(body, dict) else {}
    return {"ok": True, "reason": "", "balance": _balance_of(payload)}


async def mobile_recent_payments(limit: int = 20, account: str | None = None) -> dict:
    """最近の取引履歴を見る（受け取りはしない）。戻り値 {ok, items:[{id,amount,status,when}], keys, reason}。
    項目名は版で揺れるので候補を多めに見る。解釈できないときは実際の項目キーを keys に添える。"""
    with use_account(account):
        return await _mobile_recent_payments(limit)


async def _mobile_recent_payments(limit: int = 20) -> dict:
    limit = max(1, min(int(limit) if isinstance(limit, int) else 20, 50))
    try:
        _status, body = await _history_page(limit)
    except PayPayError as exc:
        return {"ok": False, "reason": exc.message, "items": [], "keys": []}
    header = body.get("header") if isinstance(body, dict) else None
    if not isinstance(header, dict) or header.get("resultCode") != "S0000":
        rc = header.get("resultCode") if isinstance(header, dict) else "?"
        return {"ok": False, "reason": f"取引履歴を確認できません（{rc}）", "items": [], "keys": []}
    payload = body.get("payload") if isinstance(body, dict) else {}
    items, keys = [], []
    for raw in _history_items(payload):
        item = _history_norm(raw)
        if not item:
            continue
        if not keys:
            keys = item["keys"]
        items.append({"id": item["id"], "amount": item["amount"], "status": item["status"], "when": item["when"],
                      "kind": item["kind"], "incoming": item["kind"] in HISTORY_INCOMING if item["kind"] else None})
        if len(items) >= limit:
            break
    return {"ok": True, "reason": "", "items": items, "keys": keys}


def mobile_token_life(imported_at: float, refreshed_at: float = 0.0, now: float | None = None) -> dict:
    """リフレッシュトークンの残り寿命を見積もる。リフレッシュトークンは約90日で切れるが、PayPay は
    更新（refresh）のたびに新しいものに入れ替えるので、更新が通っている間は寿命が延びる。だから起点は
    最終更新時刻にする（更新が無いときだけ取り込み時刻）。更新が90日近く途絶えたときだけ警告する
    （取り込みが古くても、動いていれば警告しない）。戻り値 {expires_at, days_left, expiring, expired}。"""
    anchor = int(refreshed_at or 0) or int(imported_at or 0)
    if not anchor:
        return {}
    now = time.time() if now is None else now
    expires_at = anchor + MOBILE_TOKEN_LIFE_DAYS * 86400
    secs_left = expires_at - now
    days_left = max(0, -(-int(secs_left) // 86400)) if secs_left > 0 else 0   # 端数は切り上げ
    return {"expires_at": int(expires_at), "days_left": days_left,
            "expiring": days_left <= MOBILE_TOKEN_WARN_DAYS, "expired": secs_left <= 0}


def mobile_status() -> dict:
    """管理画面用。トークンそのものは出さない。"""
    try:
        account = mobile_account()
    except PayPayError as exc:
        return {"connected": False, "error": exc.message}
    if not account:
        return {"connected": False}
    du = account.get("device_uuid") or ""
    imported = int(account.get("imported_at") or 0)
    refreshed = int(account.get("refreshed_at") or 0)
    out = {"connected": True, "device_tail": du[-6:] if du else "",
           "imported_at": imported, "refreshed_at": refreshed}
    out.update(mobile_token_life(imported, refreshed))
    return out


def status():
    account = _load_account()
    valid = bool(account and float(account.get("expires_at", 0)) > time.time() + 60
                 and account.get("session_cookie"))
    out = {"connected": bool(account), "ready": valid,
           "expires_at": int(account.get("expires_at", 0)) if account else 0}
    try:
        if mobile_saved() and mobile_account():   # モバイルを取り込んでいれば、そちらが受け取りの本線
            out.update(connected=True, ready=True, mobile=True)
    except PayPayError:
        out["mobile"] = True
    return out

def _headers(referer: str, json_body=True):
    result = {"Accept": "application/json, text/plain, */*",
              "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
              "Origin": "https://www.paypay.ne.jp", "Referer": referer,
              "User-Agent": USER_AGENT}
    if json_body:
        result["Content-Type"] = "application/json"
    return result

async def _oauth(payload: dict, referer: str, cookies: dict | None = None):
    from yarl import URL
    timeout = aiohttp.ClientTimeout(total=25)
    try:
        async with _session(timeout=timeout) as session:
            if cookies:
                session.cookie_jar.update_cookies(cookies, response_url=URL("https://www.paypay.ne.jp/"))
            async with session.post(TOKEN_ENDPOINT, json=payload,
                                    headers=_headers(referer)) as response:
                try:
                    body = await response.json(content_type=None)
                except Exception:
                    _logger.warning("PayPay OAuth response was not JSON (http_status=%s content_type=%s)",
                                    response.status, (response.headers.get("Content-Type", "") or "")[:80])
                    raise PayPayError("oauth_response", "PayPayの認証応答を読み取れません。") from None
                if not isinstance(body, dict):
                    _logger.warning("PayPay OAuth response had unexpected JSON type (http_status=%s body_type=%s)",
                                    response.status, type(body).__name__)
                    raise PayPayError("oauth_response", "PayPayの認証応答が不正です。")
                jar = session.cookie_jar.filter_cookies(URL("https://www.paypay.ne.jp/"))
                cookie_values = {name: morsel.value for name, morsel in jar.items()}
                session_cookie = cookie_values.get("token", "")
                if response.status in range(200, 300) and isinstance(body.get("access_token"), str) and len(body["access_token"]) >= 10:
                    raw_expiry = body.get("expires_in")
                    expires_in = min(int(raw_expiry), SESSION_MAX_SECONDS) if type(raw_expiry) in (int, float) and raw_expiry > 0 else SESSION_MAX_SECONDS
                    return {"kind": "token", "access_token": body["access_token"],
                            "expires_in": expires_in, "session_cookie": session_cookie,
                            "cookies": cookie_values}
                otp_id, prefix = body.get("otp_reference_id"), body.get("otp_prefix")
                if isinstance(otp_id, str) and otp_id and isinstance(prefix, str) and re.fullmatch(r"[A-Za-z]{2,8}", prefix):
                    return {"kind": "otp", "otp_reference_id": otp_id, "otp_prefix": prefix,
                            "cookies": cookie_values}
                # Record only protocol metadata. Never log response values, credentials,
                # tokens, cookies, OTPs, phone numbers, or the raw provider body.
                provider_code = None
                response_shape = []
                code_fields = {"resultCode", "result_code", "errorCode", "error_code", "code"}
                # Inspect only a shallow, bounded structure. Log field paths and
                # numeric provider codes, never arbitrary values or raw bodies.
                stack = [(body, "", 0)]
                while stack and len(response_shape) < 40:
                    node, prefix, depth = stack.pop()
                    if isinstance(node, dict):
                        for key, value in list(node.items())[:20]:
                            if not isinstance(key, str):
                                continue
                            path = f"{prefix}.{key}" if prefix else key
                            if len(path) <= 120:
                                response_shape.append(f"{path}:{type(value).__name__}")
                            if provider_code is None and key in code_fields and isinstance(value, (str, int)):
                                if re.fullmatch(r"(?:[A-Z][0-9]{4}|[0-9]{4,12})", str(value)):
                                    provider_code = str(value)
                            if depth < 3 and isinstance(value, (dict, list)):
                                stack.append((value, path, depth + 1))
                    elif isinstance(node, list):
                        for index, value in enumerate(node[:10]):
                            if depth < 3 and isinstance(value, (dict, list)):
                                stack.append((value, f"{prefix}[{index}]", depth + 1))
                _logger.warning("PayPay OAuth rejected (http_status=%s provider_code=%s response_shape=%s)",
                                response.status, provider_code or "unavailable",
                                ",".join(response_shape[:40]))
                raise PayPayError("oauth_rejected", "PayPayログインに失敗しました。認証情報が正しい場合もあります。管理者ログのPayPay OAuth診断情報を確認してください。")
    except PayPayError:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError):
        raise PayPayError("oauth_network", "PayPay認証中に通信エラーが発生しました。") from None

async def begin_login(phone: str, password: str):
    _cipher()
    if not re.fullmatch(r"\+?[0-9]{10,15}", phone or "") or not isinstance(password, str) or not 1 <= len(password) <= 256:
        raise PayPayError("invalid_credentials", "電話番号またはパスワードの形式を確認してください。")
    existing = _load_account()
    uuid = existing["uuid"] if existing and existing.get("phone") == phone else str(uuid4())
    result = await _oauth({"scope":"SIGN_IN","client_uuid":uuid,"grant_type":"password",
                           "username":phone,"password":password,"add_otp_prefix":True,"language":"ja"},
                          "https://www.paypay.ne.jp/app/account/sign-in")
    if result["kind"] == "otp":
        _pending_otp.clear()
        _pending_otp.update(phone=phone, password=password, uuid=uuid,
                            otp_reference_id=result["otp_reference_id"], otp_prefix=result["otp_prefix"],
                            cookies=result.get("cookies", {}))
        return {"otp_required": True, "prefix": result["otp_prefix"]}
    if not result["session_cookie"]:
        raise PayPayError("cookie_missing", "PayPayログインは応答しましたが、受取セッションを確認できません。")
    _save_account({"phone":phone,"password":password,"uuid":uuid,
                   "access_token":result["access_token"],"session_cookie":result["session_cookie"],
                   "expires_at":time.time()+result["expires_in"],"login_at":time.time()})
    _pending_otp.clear()
    _relogin_block["until"] = 0.0
    return {"otp_required": False}

async def finish_login(otp: str):
    _cipher()
    p = dict(_pending_otp)
    if not p:
        raise PayPayError("otp_expired", "SMS認証の有効期限が切れました。最初からログインしてください。")
    if not OTP_RE.fullmatch(otp or ""):
        raise PayPayError("otp_format", "SMS認証コードは4桁で入力してください。")
    result = await _oauth({"scope":"SIGN_IN","grant_type":"otp","client_uuid":p["uuid"],
                           "otp":otp,"otp_prefix":p["otp_prefix"],
                           "otp_reference_id":p["otp_reference_id"],
                           "username_type":"MOBILE","language":"ja"},
                          "https://www.paypay.ne.jp/app/account/sign-in", cookies=p.get("cookies"))
    if result["kind"] != "token" or not result["session_cookie"]:
        raise PayPayError("otp_failed", "SMS認証に失敗しました。")
    _save_account({"phone":p["phone"],"password":p["password"],"uuid":p["uuid"],
                   "access_token":result["access_token"],"session_cookie":result["session_cookie"],
                   "expires_at":time.time()+result["expires_in"],"login_at":time.time()})
    _pending_otp.clear()
    _relogin_block["until"] = 0.0
    return {"connected": True}

def _normalize_link(raw: str):
    if not isinstance(raw, str) or len(raw) > 2048:
        return None
    raw = raw.strip()
    if CODE_RE.fullmatch(raw):
        return raw
    urls = LINK_RE.findall(raw)
    if not urls or len(set(urls)) != 1:
        return None
    for url in re.findall(r"https?://[^\s<>\[\]()\"']+", raw, re.I):
        try:
            u = urlsplit(url.rstrip(".,;。"))
            if u.scheme != "https" or u.hostname != "pay.paypay.ne.jp" or not re.fullmatch("/" + re.escape(urls[0]) + "/?", u.path):
                return None
            if u.username or u.password or u.port or u.fragment or u.query:
                return None
        except ValueError:
            return None
    return urls[0]

def _link_problem(raw):
    """リンクが読み取れない理由を細かく返す。"""
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        return PayPayError("empty_link", "送金リンクが入力されていません。")
    if len(text) > 2048:
        return PayPayError("link_too_long", "入力が長すぎます。送金リンクだけを貼り付けてください。")
    urls = LINK_RE.findall(text)
    if not urls:
        return PayPayError("not_paypay_link", "PayPayの送金リンク（https://pay.paypay.ne.jp/…）ではありません。")
    if len(set(urls)) > 1:
        return PayPayError("multiple_links", "リンクが複数含まれています。1件だけ貼り付けてください。")
    return PayPayError("bad_link", "送金リンクの形式が正しくありません。リンクの前後に余計な文字がないか確認してください。")

def _parse_time(value):
    if not isinstance(value, str): return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else None
    except ValueError: return None

MANUAL_MSG = ("送金リンクを受け付けました。お店でお支払いを確認してから実行します（確認でき次第、自動で始まります）。"
              "この画面は閉じても大丈夫です。同じリンクを送り直したり、再送金したりしないでください。")
# 手動受け取りの形で、リンクの確認（GET）が一時的にできなかったとき：確かめないまま管理者に回す（管理者がアプリで金額を見て受け取る）
MANUAL_TRANSIENT = {"session_rejected", "login_required", "otp_required", "cookie_missing", "oauth_rejected", "oauth_network",
                    "oauth_response", "link_network", "link_check", "paypay_unavailable", "rate_limited", "egress_unavailable",
                    "egress_unreadable", "runtime_store", "account_unreadable", "missing_key", "invalid_key", "relogin_blocked"}
ACCEPT_RETRY_MSG = ("PayPay側で受け取りが一時的に通りませんでした（保留ではありません。お客さまの操作は必要ありません）。"
                    "自動でもう一度受け取りを試みます。同じリンクを送り直したり、再送金したりしないでください。")
LINK_BLOCKED_MSG = ("このリンクはPayPay側で保留中です。送金した方のPayPayアプリで保留を解除してください。"
                    "解除されると自動で確認して実行します（もう一度押したり、再送金したりする必要はありません）。")


def _verify_link(body, amount):
    header = body.get("header") if isinstance(body, dict) else None
    if not isinstance(header, dict) or header.get("resultCode") != "S0000":
        raise PayPayError("invalid_link", "PayPayリンクを確認できませんでした。")
    p = body.get("payload")
    status = p.get("orderStatus") if isinstance(p, dict) else None
    if status in RECEIVED_STATUSES:
        raise PayPayError("already_received", "このリンクはすでに受け取り済みです。新しい送金リンクを作ってください。")
    if status in CANCELLED_STATUSES:
        raise PayPayError("link_cancelled", "このリンクは取り消し・辞退されています。新しい送金リンクを作ってください。")
    if status == "EXPIRED":
        raise PayPayError("expired", "このリンクは有効期限が切れています。新しい送金リンクを作ってください。")
    if not isinstance(p, dict) or status != "PENDING":
        raise PayPayError("not_pending", "このPayPayリンクは未受取状態ではありません。")
    info, msg = p.get("pendingP2PInfo"), p.get("message")
    if not isinstance(info, dict) or not isinstance(msg, dict) or type(info.get("amount")) is not int:
        raise PayPayError("link_incomplete", "送金リンクの金額を確認できません。")
    if info["amount"] != amount:
        raise PayPayError("amount_mismatch", f"金額が違います（リンク {info['amount']:,}円／必要 {amount:,}円）。{amount:,}円ちょうどの新しいリンクを作ってください。")
    if info.get("isSetPasscode") is not False:
        raise PayPayError("link_restricted", "パスコード付きのリンクは使えません。パスコードなしで作り直してください。")
    # PayPay側の保留中は、未受取のまま「ブロック中」になる。送金者がアプリで解除すると受け取れる。
    # ここでは断らずに印だけ付け、ほかの確認（期限・送金者など）を最後まで行う。呼び出し側が、台帳に記録してから「保留」にする
    blocked = info.get("isLinkBlocked") is not False
    expiry = _parse_time(info.get("expiredAt"))
    if not expiry or expiry <= datetime.now(timezone.utc):
        raise PayPayError("expired", "リンクの有効期限が切れているか、確認できません。新しいリンクを作ってください。")
    sender, receiver = p.get("sender"), p.get("receiver")
    if not isinstance(sender, dict) or not isinstance(receiver, dict) or not sender.get("externalId") or not receiver.get("externalId") or sender["externalId"] == receiver["externalId"]:
        raise PayPayError("identity", "送金元・受取先を確認できません。自分宛てのリンクは使えません。")
    data = msg.get("data")
    if (not isinstance(data, dict) or not isinstance(info.get("orderId"), str) or not info["orderId"]
            or data.get("orderId") != info.get("orderId") or data.get("amount") != amount or data.get("status") != "PENDING"):
        raise PayPayError("order_mismatch", "送金リンクの注文情報が一致しません。")
    if not all(isinstance(msg.get(k), str) and msg[k] for k in ("messageId", "chatRoomId")) or not _parse_time(data.get("transactionAt")):
        raise PayPayError("link_incomplete", "送金リンクの取引情報が不足しています。")
    # 受け取りPOSTの requestId は、リンク側（message.data.requestId）の値をそのまま返す。
    # 自分で作ったUUIDを送ると、PayPayは「受け取り」ではなく「断る」として処理する（送金者側に「断りました」と出る）。
    # 値が無いときは、POSTする前に止める（お金は動かない）。
    request_id = data.get("requestId")
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", request_id):
        raise PayPayError("link_incomplete", "送金リンクの取引情報（requestId）が不足しています。管理者に連絡してください（再送金はしないでください）。")
    return {"order_id":info["orderId"],"message_id":msg["messageId"],"chat_id":msg["chatRoomId"],"request_id":request_id,
            "request_at":data["transactionAt"],"receiver":str(receiver["externalId"]),
            "sender_id":str(sender["externalId"])[:80],"blocked":blocked,
            "sender_name":(sender.get("displayName") if isinstance(sender.get("displayName"), str) else "")[:40]}

def _provider_hold_code(body):
    if not isinstance(body, dict):
        return None
    candidates = []
    def collect(obj):
        if not isinstance(obj, dict):
            return
        for field in ("resultCode", "result_code", "errorCode", "error_code", "code"):
            value = obj.get(field)
            if type(value) in (str, int):
                candidates.append(str(value))
    collect(body)
    for key in ("header", "error", "result_info", "resultInfo", "payload"):
        collect(body.get(key))
    errors = body.get("errors")
    if isinstance(errors, list):
        for item in errors[:10]:
            collect(item)
    return next((code for code in candidates if code in HOLD_CODES), None)


@contextmanager
def _ledger():
    try:
        with github_runtime_store.sqlite_database("paypay-ledger.sqlite3", _LEDGER_FILE) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS links (
                digest TEXT PRIMARY KEY, order_id TEXT UNIQUE NOT NULL,
                state TEXT NOT NULL, created REAL NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS history (
                order_id TEXT PRIMARY KEY, created REAL NOT NULL, updated REAL NOT NULL, user_id TEXT,
                amount INTEGER, state TEXT, summary TEXT, diag TEXT
            )""")
            hist_cols = {r[1] for r in db.execute("PRAGMA table_info(history)").fetchall()}
            for column in ("shop TEXT", "base INTEGER", "lines TEXT", "coupon_kind TEXT",   # 売上の集計用（部門・割引前の金額・内訳）
                           "partner TEXT", "markup INTEGER", "direct INTEGER"):   # VEGA Pro：提携サーバー・上乗せ額・買い切り直結（direct=1 は持ち主の PayPay 直結でオーナーの売上ではない）
                if column.split()[0] not in hist_cols:
                    db.execute("ALTER TABLE history ADD COLUMN " + column)
            # 注文ごとの出来事（状態・メモが変わった時刻）。管理画面の「注文の詳細」の時系列に使う
            db.execute("""CREATE TABLE IF NOT EXISTS order_events (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL,
                          at REAL NOT NULL, state TEXT, text TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS order_events_order ON order_events(order_id)")
            for column in ("receiver TEXT", "last_status TEXT", "amount INTEGER", "used INTEGER", "sender_id TEXT", "sender_name TEXT", "accept_status TEXT",
                           "provider TEXT", "extra TEXT", "accept_message TEXT", "accept_at REAL", "manual INTEGER",
                           "held INTEGER", "link_enc TEXT",
                           # 受け取りPOSTの診断：何回POSTしたか・初回の結果（上書きしない）・最新の結果・最新の照会（GET）の状態
                           "accept_count INTEGER", "accept_first TEXT", "accept_last TEXT", "check_status TEXT", "check_at REAL"):
                try:
                    db.execute("ALTER TABLE links ADD COLUMN " + column)
                except sqlite3.OperationalError:
                    continue  # 追加済み
                if column.startswith("used"):
                    # この列ができる前に支払い済みになったリンクは「使用済み」とみなす（使い回し防止）
                    db.execute("UPDATE links SET used=1 WHERE state='paid'")
            # 一度でも保留・受け取り待ち（pending / review）になったリンクに印を付ける（管理画面の「保留リンク」用）
            db.execute("""CREATE TRIGGER IF NOT EXISTS links_held_upd AFTER UPDATE OF state ON links
                          WHEN NEW.state IN ('pending','review') AND COALESCE(NEW.held,0)=0
                          BEGIN UPDATE links SET held=1 WHERE digest=NEW.digest; END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS links_held_ins AFTER INSERT ON links
                          WHEN NEW.state IN ('pending','review')
                          BEGIN UPDATE links SET held=1 WHERE digest=NEW.digest; END""")
            if not github_runtime_store.enabled():
                os.chmod(_LEDGER_FILE, 0o600)
            yield db
    except github_runtime_store.RuntimeStoreError as exc:
        raise PayPayError("runtime_store", str(exc)) from exc

# 自動の再ログインを休む時間（秒）。保留の見張り（90秒ごと）やお客さんの支払いのたびにパスワードで
# ログインし直すと、SMS が何通も飛び、管理者が入力中の認証コードも無効になる。失敗したらしばらく試さない。
RELOGIN_WAIT = {"otp_required": 600, "oauth_rejected": 600, "cookie_missing": 300}
RELOGIN_WAIT_DEFAULT = 60        # 通信エラーなど
_relogin_block: dict = {"until": 0.0, "code": "", "message": ""}


def _block_relogin(exc: PayPayError) -> None:
    _relogin_block.update(until=time.time() + RELOGIN_WAIT.get(exc.code, RELOGIN_WAIT_DEFAULT),
                          code=exc.code, message=exc.message)


async def _fresh_account(force: bool = False, manual: bool = False):
    """使う受取アカウントを返す。モバイルを取り込んでいれば、そのトークンで受け取る（本線）。
    呼び出し側で _LOCK を保持すること。
    force=True: PayPayがセッションを拒否した（401/403）ときに、期限内でも取り直す。
    manual=True: 管理者が「接続を更新」を押したとき。休み時間（RELOGIN_WAIT）を無視して今すぐ試す。"""
    if mobile_saved() and mobile_account():
        return await _fresh_mobile(force=force)
    account = _load_account()
    if not account:
        raise PayPayError("login_required", "現在、決済を受け付けられません（受取側のPayPay未接続）。管理者にお知らせください。")
    if force or float(account.get("expires_at",0)) <= time.time()+60 or not account.get("session_cookie"):
        if not manual and time.time() < _relogin_block["until"]:
            raise PayPayError(_relogin_block["code"], _relogin_block["message"])
        try:
            renewed = await _oauth({"scope":"SIGN_IN","client_uuid":account["uuid"],"grant_type":"password",
                                    "username":account["phone"],"password":account["password"],
                                    "add_otp_prefix":True,"language":"ja"},
                                   "https://www.paypay.ne.jp/app/account/sign-in")
        except PayPayError as exc:
            _block_relogin(exc)
            raise
        if renewed["kind"] == "otp":
            _pending_otp.clear()
            _pending_otp.update(phone=account["phone"],password=account["password"],uuid=account["uuid"],
                                otp_reference_id=renewed["otp_reference_id"],otp_prefix=renewed["otp_prefix"],
                                cookies=renewed.get("cookies", {}))
            exc = PayPayError("otp_required", "現在、決済を受け付けられません（受取側のPayPayが再認証待ち）。管理者にお知らせください。")
            _block_relogin(exc)
            raise exc
        if not renewed.get("session_cookie"):
            exc = PayPayError("cookie_missing", "PayPayの再認証結果を確認できません。")
            _block_relogin(exc)
            raise exc
        _relogin_block["until"] = 0.0
        account.update(access_token=renewed["access_token"],session_cookie=renewed["session_cookie"],
                       expires_at=time.time()+renewed["expires_in"],login_at=time.time())
        _save_account(account)
    return account

ACCEPT_RETRY_GAP = 300   # PayPay に受け取りを断られたあと、次に受け取りを試すまで空ける秒数（続けて叩かない）


def _reply_message(reply) -> str:
    """PayPay の応答に添えられた説明文（header.resultMessage・error の文言）。管理画面の診断用に短く整える。"""
    if not isinstance(reply, dict):
        return ""
    found = []

    def take(v):
        if isinstance(v, str) and v.strip() and v.strip() not in found:
            found.append(v.strip())
    header = reply.get("header") if isinstance(reply.get("header"), dict) else {}
    take(header.get("resultMessage"))
    err = reply.get("error")
    if isinstance(err, dict):
        for k in ("message", "title", "description", "displayMessage", "errorMessage"):
            take(err.get(k))
        for sub in err.values():
            if isinstance(sub, dict):
                for k in ("title", "description", "message"):
                    take(sub.get(k))
    elif isinstance(err, str):
        take(err)
    text = " / ".join(found)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    return re.sub(r"\s+", " ", text)[:200]


# ---- 受け取りPOSTの診断（許可した項目だけ。応答本文・Cookie・トークン・リンク・パスコード・顧客情報は残さない）
_DIAG_URL_RE = re.compile(r"(?:https?://|www\.|pay\.paypay\.ne\.jp/)\S*", re.I)
_DIAG_MAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_DIAG_NUM_RE = re.compile(r"\d[\d\- ]{7,}\d")          # 電話番号・口座番号などの長い数字
_DIAG_ID_RE = re.compile(r"[A-Za-z0-9_\-]{16,}")          # トークン・リンクのコードなどの長い英数字
_DIAG_CODE_RE = re.compile(r"[A-Za-z0-9_.:\-]{1,60}")


def _diag_text(value, limit: int) -> str:
    """表示文言を診断用に整える：リンク・メール・長い数字や英数字は伏せ、制御文字を除き、長さを切る。"""
    if not isinstance(value, str) or not value.strip():
        return ""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", value)
    text = _DIAG_URL_RE.sub("[リンク]", text)
    text = _DIAG_MAIL_RE.sub("[メール]", text)
    text = _DIAG_NUM_RE.sub("[番号]", text)
    text = _DIAG_ID_RE.sub("[ID]", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _diag_code(value) -> str:
    """コード（resultCode・backendResultCode など）。決まった形の短い値だけ残す。"""
    if type(value) in (int, str) and str(value).strip():
        v = str(value).strip()
        return v if _DIAG_CODE_RE.fullmatch(v) else "?"
    return ""


def _login_age_min(account) -> int | None:
    """使ったWebセッションの、ログインからの経過分（ログイン時刻を控えていない古い接続では分からない）。"""
    at = account.get("login_at") if isinstance(account, dict) else None
    if type(at) in (int, float) and 0 < at <= time.time() + 60:
        return max(0, int((time.time() - at) // 60))
    return None


def _accept_diag(reply, status_code, attempt: int, login_age, error: str = "") -> dict:
    """受け取りPOST1回ぶんの診断（許可した項目だけ）。"""
    header = reply.get("header") if isinstance(reply, dict) and isinstance(reply.get("header"), dict) else {}
    err = reply.get("error") if isinstance(reply, dict) and isinstance(reply.get("error"), dict) else {}
    disp = err.get("displayErrorResponse") if isinstance(err.get("displayErrorResponse"), dict) else {}
    return {"at": int(time.time()), "n": int(attempt), "http": status_code if type(status_code) is int else None,
            "rc": _diag_code(header.get("resultCode")), "msg": _diag_text(header.get("resultMessage"), 160),
            "backend": _diag_code(err.get("backendResultCode")), "disp_backend": _diag_code(disp.get("backendResultCode")),
            "title": _diag_text(disp.get("title"), 80), "desc": _diag_text(disp.get("description"), 200),
            "login_age_min": login_age, "error": _diag_code(error)}


def _record_accept_failure(digest: str, diag: dict) -> None:
    """失敗した受け取りPOSTを記録する。初回の記録（accept_first）は上書きしない。最新（accept_last）は毎回入れ替える。"""
    try:
        text = json.dumps(diag, ensure_ascii=False, separators=(",", ":"))[:1200]
        with _ledger() as db:
            db.execute("UPDATE links SET accept_first=COALESCE(accept_first, ?), accept_last=? WHERE digest=?", (text, text, digest))
    except Exception:  # noqa: BLE001  診断が書けなくても、受け取りの流れは変えない
        _logger.warning("could not record accept diagnostics")


def _next_accept_attempt(digest: str) -> int:
    """この注文（リンク）で何回目の受け取りPOSTか。POSTの直前に数える。"""
    try:
        with _ledger() as db:
            db.execute("UPDATE links SET accept_count=COALESCE(accept_count,0)+1 WHERE digest=?", (digest,))
            row = db.execute("SELECT accept_count FROM links WHERE digest=?", (digest,)).fetchone()
        return int(row["accept_count"]) if row and row["accept_count"] else 1
    except Exception:  # noqa: BLE001
        return 0


def _record_check(digest: str, result_code, status) -> None:
    """最新の照会（GET）の状態。受け取りPOSTの記録とは別に持つ。"""
    try:
        with _ledger() as db:
            db.execute("UPDATE links SET check_status=?, check_at=? WHERE digest=?",
                       (f"{_diag_code(result_code) or '-'}/{_diag_code(status) or '-'}"[:80], time.time(), digest))
    except Exception:  # noqa: BLE001
        pass


def _pp_session(account, code):
    """受取アカウントに合わせた通信（モバイルは Bearer・Web は token Cookie）。"""
    timeout = aiohttp.ClientTimeout(total=25)
    if account.get("mode") == "mobile":
        return _session(timeout=timeout, headers=_mobile_headers(account["device_uuid"], account["access_token"]))
    referer = f"https://www.paypay.ne.jp/app/p2p/{code}?pid=SMS&link_key={code}&af_dp=paypay%3A%2F%2Fpending%2Fdetail%3Fsource%3Dsns_link"
    return _session(timeout=timeout, headers=_headers(referer), cookies={"token": account["session_cookie"]})


async def _pp_get_link(session, account, code):
    """リンク照会（getP2PLinkInfo）。戻り値は (HTTPステータス, 本文 or None)。"""
    if account.get("mode") == "mobile":
        url, params = MOBILE_LINK_INFO, {"payPayLang": "ja", "verificationCode": code}
    else:
        url, params = LINK_CHECK_ENDPOINT, {"verificationCode": code, "client_uuid": account["uuid"]}
    async with session.get(url, params=params) as r:
        status_code = r.status
        try:
            body = await r.json(content_type=None)
        except Exception:
            body = None
    return status_code, body


async def _pp_post_accept(session, account, code, verified):
    """受け取り（acceptP2PSendMoneyLink）。戻り値は (HTTPステータス, 本文 or None)。"""
    if account.get("mode") == "mobile":
        url, params = MOBILE_LINK_ACCEPT, {"payPayLang": "ja"}
        body = {"requestId": verified["request_id"], "orderId": verified["order_id"],
                "verificationCode": code, "senderMessageId": verified["message_id"],
                "senderChannelUrl": verified["chat_id"]}
    else:
        url, params = LINK_ACCEPT_ENDPOINT, None
        body = {"requestAt": verified["request_at"], "orderId": verified["order_id"], "requestId": verified["request_id"],
                "senderChannelUrl": verified["chat_id"], "senderMessageId": verified["message_id"],
                "verificationCode": code, "client_uuid": account["uuid"],
                "iosMinimumVersion": "3.45.0", "androidMinimumVersion": "3.45.0"}
    async with session.post(url, params=params, json=body) as r:
        status_code = r.status
        try:
            reply = await r.json(content_type=None)
        except Exception:
            reply = None
    return status_code, reply


def _verify_mobile(body, amount):
    """モバイルAPIの getP2PLinkInfo を検証して、受け取りに必要な値を返す。
    確実にある項目（金額・パスコード・注文ID・requestId）で判定し、送金元/受取先/ブロックは有れば見る。"""
    header = body.get("header") if isinstance(body, dict) else None
    if not isinstance(header, dict) or header.get("resultCode") != "S0000":
        raise PayPayError("invalid_link", "PayPayリンクを確認できませんでした。")
    p = body.get("payload")
    status = p.get("orderStatus") if isinstance(p, dict) else None
    if status in RECEIVED_STATUSES:
        raise PayPayError("already_received", "このリンクはすでに受け取り済みです。新しい送金リンクを作ってください。")
    if status in CANCELLED_STATUSES:
        raise PayPayError("link_cancelled", "このリンクは取り消し・辞退されています。新しい送金リンクを作ってください。")
    if status == "EXPIRED":
        raise PayPayError("expired", "このリンクは有効期限が切れています。新しい送金リンクを作ってください。")
    info = p.get("pendingP2PInfo") if isinstance(p, dict) else None
    msg = p.get("message") if isinstance(p, dict) else None
    if not isinstance(info, dict) or not isinstance(msg, dict) or status != "PENDING":
        raise PayPayError("not_pending", "このPayPayリンクは未受取状態ではありません。")
    if type(info.get("amount")) is not int:
        raise PayPayError("link_incomplete", "送金リンクの金額を確認できません。")
    if info["amount"] != amount:
        raise PayPayError("amount_mismatch", f"金額が違います（リンク {info['amount']:,}円／必要 {amount:,}円）。{amount:,}円ちょうどの新しいリンクを作ってください。")
    if info.get("isSetPasscode") is True:
        raise PayPayError("link_restricted", "パスコード付きのリンクは使えません。パスコードなしで作り直してください。")
    data = msg.get("data") if isinstance(msg.get("data"), dict) else {}
    order_id = data.get("orderId") or info.get("orderId")
    request_id = data.get("requestId")
    if not isinstance(order_id, str) or not order_id or not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", request_id):
        raise PayPayError("link_incomplete", "送金リンクの取引情報が不足しています。管理者に連絡してください（再送金はしないでください）。")
    if not all(isinstance(msg.get(k), str) and msg[k] for k in ("messageId", "chatRoomId")):
        raise PayPayError("link_incomplete", "送金リンクの取引情報が不足しています。")
    # ブロック：印があるときだけ見る（モバイル応答に無ければ「ブロックされていない」とみなす）
    blocked = info.get("isLinkBlocked") is True
    expiry = _parse_time(info.get("expiredAt"))
    if expiry is not None and expiry <= datetime.now(timezone.utc):
        raise PayPayError("expired", "リンクの有効期限が切れています。新しいリンクを作ってください。")
    sender = p.get("sender") if isinstance(p.get("sender"), dict) else {}
    receiver = p.get("receiver") if isinstance(p.get("receiver"), dict) else {}
    sender_ext = sender.get("externalId")
    receiver_ext = receiver.get("externalId")
    if sender_ext and receiver_ext and str(sender_ext) == str(receiver_ext):
        raise PayPayError("identity", "自分宛てのリンクは受け取れません。")
    sender_name = info.get("senderName") if isinstance(info.get("senderName"), str) else (sender.get("displayName") if isinstance(sender.get("displayName"), str) else "")
    return {"order_id": order_id, "message_id": msg["messageId"], "chat_id": msg["chatRoomId"], "request_id": request_id,
            "request_at": "", "receiver": str(receiver_ext) if receiver_ext else "",
            "sender_id": str(sender_ext)[:80] if sender_ext else "", "blocked": blocked, "sender_name": sender_name[:40]}


def _verify_any(account, body, amount):
    return _verify_mobile(body, amount) if account.get("mode") == "mobile" else _verify_link(body, amount)


async def _link_blocked_now(session, account, code) -> bool:
    """リンクがいま送金側で保留（ブロック中）か。確かめられなければ False（＝保留とは言わない）。"""
    try:
        status_code, body = await _pp_get_link(session, account, code)
        if status_code != 200:
            return False
        payload = body.get("payload") if isinstance(body, dict) else None
        info = payload.get("pendingP2PInfo") if isinstance(payload, dict) else None
        return bool(isinstance(info, dict) and payload.get("orderStatus") == "PENDING" and info.get("isLinkBlocked") is True)
    except Exception:  # noqa: BLE001  見直しは案内のためだけ。失敗しても受け取りの判断は変えない
        return False


async def _accept(session, account, code, verified, digest):
    """受け取りPOST。成功で digest を返す。保留/不明は台帳を更新して PayPayError。自動で再試行しない。"""
    attempt = _next_accept_attempt(digest)   # 診断：この注文で何回目のPOSTか
    login_age = _login_age_min(account)
    try:
        status_code, reply = await _pp_post_accept(session, account, code, verified)
    except (aiohttp.ClientError,asyncio.TimeoutError) as net_exc:
        _record_accept_failure(digest, _accept_diag(None, None, attempt, login_age, error="network:" + type(net_exc).__name__))
        with _ledger() as db: db.execute("UPDATE links SET state='review' WHERE digest=?",(digest,))
        raise PayPayError("accept_uncertain","受取結果が不明です。同じリンクを再送せず、管理者へお問い合わせください。") from None
    try:  # 診断用: PayPay が添えた説明文（resultMessage など）を記録する（理由を管理画面で見られるように）
        with _ledger() as db: db.execute("UPDATE links SET accept_message=?, accept_at=? WHERE digest=?",(_reply_message(reply),time.time(),digest))
    except Exception:
        pass
    try:  # 診断用: 受け取りPOSTの応答コードだけを記録
        rc = reply.get("header", {}).get("resultCode") if isinstance(reply, dict) and isinstance(reply.get("header"), dict) else None
        rc = rc if isinstance(rc, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", rc) else "-"
        with _ledger() as db: db.execute("UPDATE links SET last_status=?, accept_status=? WHERE digest=?",(f"accept:{status_code}/{rc}/{_provider_hold_code(reply) or '-'}"[:80],f"{status_code}/{rc}/{_provider_hold_code(reply) or '-'}"[:80],digest))
    except Exception:
        pass
    ok=(status_code==200 and isinstance(reply,dict) and isinstance(reply.get("header"),dict)
        and reply["header"].get("resultCode")=="S0000" and isinstance(reply.get("payload"),dict)
        and reply["payload"].get("orderStatus")=="COMPLETED" and reply.get("error") is None)
    if not ok:   # 診断：失敗したPOSTの許可した項目（初回は上書きしない）
        _record_accept_failure(digest, _accept_diag(reply, status_code, attempt, login_age))
    hold_code = _provider_hold_code(reply)
    state = "paid" if ok else ("pending" if hold_code else "review")
    try:
        with _ledger() as db: db.execute("UPDATE links SET state=? WHERE digest=?",(state,digest))
    except PayPayError:
        # 受け取りPOSTは送ったあと。台帳に書けなかっただけで「未払い」に戻すと、お金が動いたのに
        # 注文が進まなくなる。結果不明（保留）として残し、同じリンクの再確認で拾えるようにする。
        raise PayPayError("accept_uncertain","受取結果を記録できませんでした。同じリンクを再送せず、少し待ってから「今すぐ確認する」を押してください。") from None
    if ok:
        return digest
    rc_now = reply["header"].get("resultCode") if isinstance(reply, dict) and isinstance(reply.get("header"), dict) else None
    if state == "review" and status_code == 200 and isinstance(rc_now, str) and rc_now and rc_now != "S0000":
        # PayPay がはっきり「受け取れなかった」と返した（S9999 など）。このあと送金側が保留になることもあるので、
        # その場でリンクを1回だけ見直して、保留（お客さんが解除する）か、一時的に断られただけ（お客さんの操作は不要）かを分ける。
        # 次の確認では、まずリンクの状態を見る（受け取り済みなら入金扱い・まだなら受け取りをやり直す）ので、二重には受け取らない。
        if await _link_blocked_now(session, account, code):
            with _ledger() as db: db.execute("UPDATE links SET state='pending' WHERE digest=?",(digest,))
            raise PayPayError("temporary_hold", LINK_BLOCKED_MSG)
        raise PayPayError("accept_retry", ACCEPT_RETRY_MSG)
    raise PayPayError("temporary_hold" if state=="pending" else "accept_unconfirmed",
                      "PayPay側で一時保留です。状態を確認するまで再送金しないでください。" if state=="pending"
                      else "受取結果を確定できません。再購入せず管理者へお問い合わせください。")

async def _receive_once(code: str, amount: int, purchase_id: str, force_login: bool, manual: bool = False):
    with _LOCK:
        account = await _fresh_account(force=force_login)
        async with _pp_session(account, code) as session:
            try:
                status_code, body = await _pp_get_link(session, account, code)
            except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):
                raise PayPayError("link_network", "PayPayリンク確認で通信エラーが発生しました。") from None
            if status_code == 404:
                raise PayPayError("link_not_found", "このPayPayリンクは見つかりません。リンクが間違っているか、取り消されています。")
            if status_code in (401, 403):
                raise PayPayError("session_rejected", "受取側のPayPay接続が切れています。管理者に再接続を依頼してください（送金はしないでください）。")
            if status_code == 429:
                raise PayPayError("rate_limited", "PayPayが混み合っています。しばらくしてからもう一度お試しください。")
            if status_code >= 500:
                raise PayPayError("paypay_unavailable", "PayPay側で一時的なエラーが起きています。しばらくしてからお試しください。")
            if status_code != 200:
                raise PayPayError("link_check", f"PayPayリンクを確認できませんでした（応答 {status_code}）。")
            verified=_verify_any(account,body,amount)
            digest=hashlib.sha256(code.encode()).hexdigest()
            with _ledger() as db:
                try: db.execute("INSERT INTO links(digest,order_id,state,created,receiver,amount,sender_id,sender_name) VALUES(?,?,?,?,?,?,?,?)",(digest,purchase_id,"attempted",time.time(),verified["receiver"],amount,verified["sender_id"],verified["sender_name"]))
                except sqlite3.IntegrityError:
                    raise PayPayError("duplicate","このリンクまたは注文はすでに使用済みです。新しい送金リンクを作ってください。") from None
                _remember_link(db, digest, code)
            _record_check(digest, "S0000", "PENDING")   # 貼られたときの照会（_verify_link を通った＝S0000・PENDING）
            if manual:   # 手動受け取り：お店は受け取らない（管理者が PayPay アプリで受け取ってから実行する）
                with _ledger() as db: db.execute("UPDATE links SET manual=1 WHERE digest=?",(digest,))
            if verified["blocked"]:
                # 貼った時点ですでに保留中：この注文のリンクとして記録し（受け取りはまだしない）、保留として見張る。
                # 解除されると、再確認（confirm_received）が受け取りまで進める
                with _ledger() as db: db.execute("UPDATE links SET state='pending', last_status='blocked_at_paste' WHERE digest=?",(digest,))
                raise PayPayError("link_blocked", LINK_BLOCKED_MSG)
            if manual:
                with _ledger() as db: db.execute("UPDATE links SET state='pending', last_status='manual' WHERE digest=?",(digest,))
                raise PayPayError("manual_wait", MANUAL_MSG)
            return await _accept(session, account, code, verified, digest)


def _remember_link(db, digest: str, code: str) -> None:
    """リンクそのもの（暗号化）を台帳に残す。管理画面の「保留リンク」で、あとから開けるように。"""
    try:
        db.execute("UPDATE links SET link_enc=? WHERE digest=? AND link_enc IS NULL",
                   (_cipher().encrypt(code.encode()).decode("ascii"), digest))
    except Exception:  # noqa: BLE001  残せなくても受け取りは止めない
        pass


def remember_links(codes) -> None:
    """注文に残っているリンクを台帳にも残す（この機能より前に受け付けたリンクの分）。PayPay のリンクだけ。"""
    picked = [c for c in codes if isinstance(c, str) and CODE_RE.fullmatch(c)]
    if not picked:
        return
    with _ledger() as db:
        for c in picked:
            _remember_link(db, hashlib.sha256(c.encode()).hexdigest(), c)


def held_links(open_only: bool = True, limit: int = 200) -> list:
    """一度でも保留・受け取り待ち・受け取りに失敗したことのある PayPay のリンク（新しい順）。
    open_only なら、まだ支払い済みになっていないものだけ。"""
    where = ("COALESCE(l.provider,'paypay')='paypay' AND (COALESCE(l.held,0)=1 OR l.state IN ('pending','review','attempted')"
             " OR (l.accept_status IS NOT NULL AND l.accept_status NOT LIKE '200/S0000%'))")
    if open_only:
        where += " AND l.state<>'paid'"
    with _ledger() as db:
        rows = db.execute(f"""SELECT l.order_id, l.created, l.amount, l.state, l.last_status, l.accept_status, l.accept_message,
                                     l.sender_name, l.manual, l.link_enc, h.state AS order_state,
                                     l.accept_count, l.accept_first, l.accept_last, l.check_status, l.check_at
                              FROM links l LEFT JOIN history h ON h.order_id=l.order_id
                              WHERE {where} ORDER BY l.created DESC LIMIT ?""", (int(limit),)).fetchall()
    out = []
    for r in rows:
        url = ""
        if r["link_enc"]:
            try:
                code = _cipher().decrypt(r["link_enc"].encode("ascii")).decode()
                if CODE_RE.fullmatch(code):
                    url = f"https://pay.paypay.ne.jp/{code}"
            except Exception:  # noqa: BLE001
                url = ""
        out.append({"order_id": r["order_id"], "created": r["created"], "amount": r["amount"], "state": r["state"],
                    "last_status": r["last_status"] or "", "accept_status": r["accept_status"] or "",
                    "message": r["accept_message"] or "", "sender": r["sender_name"] or "", "manual": bool(r["manual"]),
                    "order_state": r["order_state"] or "", "url": url,
                    "accept_count": int(r["accept_count"] or 0), "first": _load_diag(r["accept_first"]),
                    "last": _load_diag(r["accept_last"]), "check_status": r["check_status"] or "", "check_at": r["check_at"] or 0})
    return out


def _load_diag(text) -> dict | None:
    try:
        d = json.loads(text) if text else None
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _register_manual_unverified(code: str, amount: int, purchase_id: str) -> None:
    """リンクの確認ができないまま、手動受け取りの待ちとして台帳に載せる（同じリンクを別の注文に使わせない）。"""
    digest = hashlib.sha256(code.encode()).hexdigest()
    with _ledger() as db:
        try:
            db.execute("INSERT INTO links(digest,order_id,state,created,amount,manual,last_status) VALUES(?,?,?,?,?,?,?)",
                       (digest, purchase_id, "pending", time.time(), amount, 1, "manual_unverified"))
        except sqlite3.IntegrityError:
            raise PayPayError("duplicate", "このリンクまたは注文はすでに使用済みです。新しい送金リンクを作ってください。") from None
        _remember_link(db, digest, code)


async def receive_payment(raw_link: str, amount: int, purchase_id: str, manual: bool = False):
    code = _normalize_link(raw_link)
    if not code: raise _link_problem(raw_link)
    # このリンクをすでに受け付けたことがあるか、先に台帳で確認する。
    # （保留が解除されて入金済みになったリンクを貼り直したとき、「受け取り済み」と弾く前に自分の入金だと分かるように）
    with _ledger() as db:
        known = db.execute("SELECT order_id FROM links WHERE digest=?", (hashlib.sha256(code.encode()).hexdigest(),)).fetchone()
    if known:
        if known["order_id"] == purchase_id:
            return await confirm_received(code, purchase_id, amount, manual)
        raise PayPayError("duplicate", "このリンクは以前の注文で使われています。")
    try:
        try:
            return await _receive_once(code, amount, purchase_id, False, manual)
        except PayPayError as exc:
            if exc.code != "session_rejected":
                raise
        # リンク確認（GET）でセッションを拒否された → ログインし直してもう一度だけ（受け取りPOSTの前なので安全）
        return await _receive_once(code, amount, purchase_id, True, manual)
    except PayPayError as exc:
        if manual and exc.code in MANUAL_TRANSIENT:
            _register_manual_unverified(code, amount, purchase_id)
            raise PayPayError("manual_wait", MANUAL_MSG) from None
        raise


async def confirm_received(code: str, purchase_id: str, amount: int | None = None, manual: bool = False):
    try:
        return await _confirm_once(code, purchase_id, amount, False, manual)
    except PayPayError as exc:
        if exc.code != "session_rejected":
            raise
    return await _confirm_once(code, purchase_id, amount, True, manual)


async def _confirm_once(code: str, purchase_id: str, amount: int | None, force_login: bool, manual: bool = False):
    """保留・結果不明になった注文の再確認。新しいリンクは受け付けず、その注文で最初に送られたリンクだけを扱う。
    - COMPLETED（受け取り済み）→ 支払い済み
    - PENDING（送金者が保留を解除した等で、まだ受け取っていない）→ 金額等を再検証してもう一度受け取る
    """
    if not isinstance(code, str) or not CODE_RE.fullmatch(code):
        raise PayPayError("not_found", "確認できる送金リンクがありません。")
    digest = hashlib.sha256(code.encode()).hexdigest()
    with _ledger() as db:
        row = db.execute("SELECT order_id, state, receiver, accept_status, accept_at, manual FROM links WHERE digest=?", (digest,)).fetchone()
    if not row or row["order_id"] != purchase_id:
        raise PayPayError("not_found", "この注文の送金記録が見つかりません。")
    if row["state"] == "paid":
        return digest
    if row["state"] not in ("pending", "review", "attempted"):
        raise PayPayError("not_found", "この送金は確認できない状態です。")
    with _LOCK:
        account = await _fresh_account(force=force_login)
        async with _pp_session(account, code) as session:
            try:
                status_code, body = await _pp_get_link(session, account, code)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                raise PayPayError("link_network", "PayPayリンク確認で通信エラーが発生しました。") from None
            if status_code in (401, 403):
                raise PayPayError("session_rejected", "受取側のPayPay接続が切れています。")
            if status_code == 429:
                raise PayPayError("rate_limited", "PayPayが混み合っています。しばらくしてからもう一度お試しください。")
            if status_code >= 500:
                raise PayPayError("paypay_unavailable", "PayPay側で一時的なエラーが起きています。しばらくしてからお試しください。")
            if status_code != 200:
                raise PayPayError("link_check", f"PayPayリンクを確認できませんでした（応答 {status_code}）。")
            header = body.get("header") if isinstance(body, dict) else None
            payload = body.get("payload") if isinstance(body, dict) else None
            status = payload.get("orderStatus") if isinstance(payload, dict) else None
            status = status if isinstance(status, str) and re.fullmatch(r"[A-Z_]{1,40}", status) else None
            result_code = header.get("resultCode") if isinstance(header, dict) else None
            with _ledger() as db:  # 診断用に、PayPayが返した状態名だけを記録（個人情報は含まない）
                db.execute("UPDATE links SET last_status=? WHERE digest=?", (f"{result_code}/{status}"[:80], digest))
            _record_check(digest, result_code, status)   # 最新の照会（受け取りPOSTの記録とは別）
            if result_code != "S0000":
                raise PayPayError("still_pending", "PayPayリンクの状態を確認できませんでした。少し待ってからもう一度お試しください。")
            if status in RECEIVED_STATUSES:
                # 受け取り済み。受け取ったのがこのアカウントか確認する（他人が受け取ったリンクを支払い済みにしない）。
                receiver = payload.get("receiver") if isinstance(payload.get("receiver"), dict) else {}
                got = receiver.get("externalId")
                expected = row["receiver"]
                if row["manual"] and not expected:
                    # 確かめないまま受け付けた手動のリンク：誰が受け取ったか照らし合わせられないので、管理者の「支払い済みにする」を待つ
                    raise PayPayError("manual_wait", MANUAL_MSG)
                if got and expected and str(got) != str(expected):
                    with _ledger() as db:
                        db.execute("UPDATE links SET state='review' WHERE digest=?", (digest,))
                    raise PayPayError("receiver_mismatch", "このリンクは別のアカウントで受け取られている可能性があります。管理者に連絡してください。")
                with _ledger() as db:
                    db.execute("UPDATE links SET state='paid' WHERE digest=?", (digest,))
                return digest
            if status == "PENDING":
                info = payload.get("pendingP2PInfo") if isinstance(payload.get("pendingP2PInfo"), dict) else {}
                if info.get("isLinkBlocked") is True:
                    # 保留中（未受取＋ブロック中）。解除されるまで待つ。解除後は自動で入金済み（SUCCESS）になるか、もう一度受け取れる。
                    raise PayPayError("temporary_hold", "PayPay側でまだ保留中です。PayPayアプリで保留を解除すると、自動で確認して実行します。")
            if status == "PENDING" and (row["manual"] or manual):
                raise PayPayError("manual_wait", MANUAL_MSG)   # 手動受け取り：お店からは受け取らない
            if status == "PENDING" and amount is not None:
                verified = _verify_any(account, body, amount)  # 金額・期限・送金者などを最初と同じ基準で再確認
                if verified["blocked"]:   # ブロックの印が「解除済み（False）」と確かめられないうちは受け取らない
                    raise PayPayError("temporary_hold", "PayPay側でまだ保留中です。PayPayアプリで保留を解除すると、自動で確認して実行します。")
                last = row["accept_status"] or ""
                if (row["state"] == "review" and last.startswith("200/") and not last.startswith("200/S0000")
                        and time.time() - float(row["accept_at"] or 0) < ACCEPT_RETRY_GAP):
                    raise PayPayError("accept_retry", ACCEPT_RETRY_MSG)   # 断られた直後は続けて受け取りを試さない
                return await _accept(session, account, code, verified, digest)
            if status in CANCELLED_STATUSES or status == "EXPIRED":
                raise PayPayError("hold_failed", "このリンクは受け取れない状態になっています（取り消し・期限切れなど）。管理者に連絡してください。")
    # PENDING（金額不明）や未知の状態は、注文を無効にせず保留のままにする
    raise PayPayError("still_pending", "まだ受け取りが完了していません。少し待ってからもう一度お試しください。")


def mark_used(code: str):
    """このリンクの支払いで実行を開始した（以後、別の注文では使えない）。"""
    if isinstance(code, str) and LEDGER_CODE_RE.fullmatch(code):
        with _ledger() as db:
            db.execute("UPDATE links SET used=1 WHERE digest=?", (hashlib.sha256(code.encode()).hexdigest(),))


def adopt_link(code: str, new_purchase_id: str, amount: int):
    """以前の注文（保留・停止のまま実行されなかったもの）で送られたリンクを、同じ金額の新しい注文に付け替える。
    実行に使われたリンク、金額の違うリンクは付け替えない。呼び出し側で古い注文を無効にしておくこと。"""
    if not isinstance(code, str) or not LEDGER_CODE_RE.fullmatch(code):
        raise PayPayError("not_found", "確認できる送金リンクがありません。")
    digest = hashlib.sha256(code.encode()).hexdigest()
    with _ledger() as db:
        row = db.execute("SELECT state, amount, used FROM links WHERE digest=?", (digest,)).fetchone()
        if not row:
            raise PayPayError("not_found", "この送金リンクの記録が見つかりません。")
        if row["used"]:
            raise PayPayError("duplicate", "このリンクはすでに実行に使われています。新しい送金リンクを作ってください。")
        if row["amount"] is None:
            raise PayPayError("needs_admin", "このリンクは以前の注文で使われています。お支払い済みの場合は、注文番号を管理者に伝えてください。")
        if int(row["amount"]) != int(amount):
            raise PayPayError("amount_mismatch", f"金額が違います（リンク {int(row['amount']):,}円／必要 {int(amount):,}円）。このリンクは {int(row['amount']):,}円 の注文で使えます。")
        try:
            db.execute("UPDATE links SET order_id=? WHERE digest=?", (new_purchase_id, digest))
        except sqlite3.IntegrityError:
            raise PayPayError("duplicate", "この注文には別の送金リンクが記録されています。") from None


def history_upsert(rows):
    """取引履歴（注文ごとに1行）。引継ぎコードなどの秘密は入れない。
    状態かメモ（diag）が変わったときは、その時刻を order_events にも1行残す（注文の時系列）。"""
    if not rows:
        return
    now = time.time()
    with _ledger() as db:
        ids = [r["order_id"] for r in rows]
        before = {}
        for i in range(0, len(ids), 400):
            part = ids[i:i + 400]
            for row in db.execute("SELECT order_id, state, diag FROM history WHERE order_id IN (%s)" % ",".join("?" * len(part)), part):
                before[row[0]] = (row[1], row[2])
        for r in rows:
            db.execute("""INSERT INTO history(order_id,created,updated,user_id,amount,state,summary,diag,shop,base,lines,coupon_kind,partner,markup,direct)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(order_id) DO UPDATE SET updated=excluded.updated, user_id=excluded.user_id, amount=excluded.amount,
                          state=excluded.state, summary=excluded.summary, diag=excluded.diag,
                          shop=COALESCE(excluded.shop, history.shop), base=COALESCE(excluded.base, history.base),
                          lines=COALESCE(excluded.lines, history.lines), coupon_kind=COALESCE(excluded.coupon_kind, history.coupon_kind),
                          partner=COALESCE(excluded.partner, history.partner), markup=COALESCE(excluded.markup, history.markup),
                          direct=COALESCE(excluded.direct, history.direct)
                          WHERE history.state IS NOT excluded.state OR history.diag IS NOT excluded.diag OR history.user_id IS NOT excluded.user_id
                             OR history.summary IS NOT excluded.summary OR history.amount IS NOT excluded.amount
                             OR history.lines IS NOT excluded.lines""",
                       (r["order_id"], r["created"], now, r["user_id"], r["amount"], r["state"], r["summary"], r["diag"],
                        r.get("shop"), r.get("base"), r.get("lines"), r.get("coupon_kind"), r.get("partner"), r.get("markup"), r.get("direct")))
            old = before.get(r["order_id"])
            if old is None or old[0] != r["state"] or (old[1] or "") != (r["diag"] or ""):
                db.execute("INSERT INTO order_events(order_id, at, state, text) VALUES(?,?,?,?)",
                           (r["order_id"], now if old is not None else r["created"], r["state"], (r["diag"] or "")[:200]))


def history_list(limit: int = 200, user_id: str = ""):
    with _ledger() as db:
        sql = """SELECT h.order_id, h.created, h.updated, h.user_id, h.amount, h.state, h.summary, h.diag,
                        l.sender_id, l.sender_name, l.state AS pay_state, l.last_status
                 FROM history h LEFT JOIN links l ON l.order_id = h.order_id"""
        args = []
        if user_id:
            sql += " WHERE h.user_id = ? OR l.sender_id = ?"
            args += [user_id, user_id]
        sql += " ORDER BY h.created DESC LIMIT ?"
        args.append(int(limit))
        return [dict(r) for r in db.execute(sql, args).fetchall()]


# ---------------------------------------------------------------- 実績（お客さんの評価と感想）
def _review_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT UNIQUE NOT NULL,
                  created REAL NOT NULL, shop TEXT NOT NULL, stars INTEGER NOT NULL, body TEXT NOT NULL,
                  hidden INTEGER NOT NULL DEFAULT 0)""")


# ---- 意見・質問箱（お客さんからの意見・質問・不具合の報告。読めるのは管理者だけ）
FEEDBACK_KINDS = ("opinion", "question", "bug")


def _feedback_table(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL,
                  kind TEXT NOT NULL, body TEXT NOT NULL, contact TEXT NOT NULL DEFAULT '', user_id TEXT NOT NULL DEFAULT '',
                  done INTEGER NOT NULL DEFAULT 0)""")


def feedback_add(kind: str, body: str, contact: str = "", user_id: str = "") -> int:
    with _ledger() as db:
        _feedback_table(db)
        cur = db.execute("INSERT INTO feedback(created, kind, body, contact, user_id) VALUES(?,?,?,?,?)",
                         (time.time(), kind, body, contact, user_id))
        return int(cur.lastrowid)


def feedback_list(limit: int = 200) -> list:
    """未対応を先に、その中では新しい順。"""
    with _ledger() as db:
        _feedback_table(db)
        return [dict(r) for r in db.execute("SELECT * FROM feedback ORDER BY done, id DESC LIMIT ?", (max(1, min(int(limit), 500)),)).fetchall()]


def feedback_open_count() -> int:
    with _ledger() as db:
        _feedback_table(db)
        return int(db.execute("SELECT COUNT(*) FROM feedback WHERE done=0").fetchone()[0])


def feedback_set_done(fid: int, done: bool) -> bool:
    with _ledger() as db:
        _feedback_table(db)
        return db.execute("UPDATE feedback SET done=? WHERE id=?", (1 if done else 0, int(fid))).rowcount > 0


def feedback_delete(fid: int) -> bool:
    with _ledger() as db:
        _feedback_table(db)
        return db.execute("DELETE FROM feedback WHERE id=?", (int(fid),)).rowcount > 0


def review_add(order_id: str, shop: str, stars: int, body: str) -> bool:
    """実績を1件保存する。1つの注文につき1件だけ（すでにあれば False）。"""
    with _ledger() as db:
        _review_table(db)
        try:
            db.execute("INSERT INTO reviews(order_id, created, shop, stars, body) VALUES(?,?,?,?,?)",
                       (order_id, time.time(), shop, int(stars), body))
            return True
        except sqlite3.IntegrityError:
            return False


def review_list(limit: int = 30, before: int | None = None, include_hidden: bool = False, shop: str | None = None):
    """新しい順。before は「この id より前」（続きを読むとき）。shop で部門を絞れる。注文番号は返さない。"""
    sql, args = "SELECT id, created, shop, stars, body, hidden FROM reviews WHERE 1=1", []
    if not include_hidden:
        sql += " AND hidden=0"
    if shop:
        sql += " AND shop=?"
        args.append(shop)
    if before:
        sql += " AND id < ?"
        args.append(int(before))
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(max(1, min(int(limit), 200)))
    with _ledger() as db:
        _review_table(db)
        return [dict(r) for r in db.execute(sql, args).fetchall()]


def review_stats(shop: str | None = None) -> dict:
    """公開中の実績の件数・平均・星ごとの件数（shop を渡すと、その部門だけ）。"""
    with _ledger() as db:
        _review_table(db)
        if shop:
            rows = db.execute("SELECT stars, COUNT(*) AS n FROM reviews WHERE hidden=0 AND shop=? GROUP BY stars", (shop,)).fetchall()
        else:
            rows = db.execute("SELECT stars, COUNT(*) AS n FROM reviews WHERE hidden=0 GROUP BY stars").fetchall()
    dist = {i: 0 for i in range(1, 6)}
    for r in rows:
        if r["stars"] in dist:
            dist[r["stars"]] = r["n"]
    count = sum(dist.values())
    return {"count": count, "average": round(sum(k * v for k, v in dist.items()) / count, 1) if count else 0.0, "dist": dist}


def review_set_hidden(review_id: int, hidden: bool) -> bool:
    with _ledger() as db:
        _review_table(db)
        return db.execute("UPDATE reviews SET hidden=? WHERE id=?", (1 if hidden else 0, int(review_id))).rowcount == 1


# ---------------------------------------------------------------- クーポン（200円以上で10%引き・1回きり）
_COUPON_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 見間違えやすい 0/O/1/I を除く


def _coupon_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS coupons (code TEXT PRIMARY KEY, created REAL, expires REAL, state TEXT,
                  issued_order TEXT, used_order TEXT, updated REAL)""")
    cols = {r[1] for r in db.execute("PRAGMA table_info(coupons)").fetchall()}
    if "kind" not in cols:   # 種類：pct10＝10%引き（自動発行）／free＝1回だけ無料（管理者が発行）
        db.execute("ALTER TABLE coupons ADD COLUMN kind TEXT NOT NULL DEFAULT 'pct10'")
    if "note" not in cols:
        db.execute("ALTER TABLE coupons ADD COLUMN note TEXT")


def _new_coupon_code(prefix: str) -> str:
    import secrets as _s
    return prefix + "-" + "".join(_s.choice(_COUPON_CHARS) for _ in range(4)) + "-" + "".join(_s.choice(_COUPON_CHARS) for _ in range(4))


def coupon_issue(order_id: str, days: int = 30) -> str:
    now = time.time()
    with _ledger() as db:
        _coupon_table(db)
        row = db.execute("SELECT code FROM coupons WHERE issued_order=?", (order_id,)).fetchone()
        if row:
            return row["code"]
        for _ in range(10):
            code = _new_coupon_code("NK")
            try:
                db.execute("INSERT INTO coupons(code, created, expires, state, issued_order, used_order, updated, kind) "
                           "VALUES(?,?,?,?,?,?,?,'pct10')", (code, now, now + days * 86400, "active", order_id, None, now))
                return code
            except sqlite3.IntegrityError:
                continue
    raise PayPayError("coupon_issue", "クーポンを発行できませんでした。")


FREE_COUPON_PREFIX = "FR"


def coupon_issue_free(days: int = 30, note: str = "") -> str:
    """管理者が発行する「1回だけ無料」のクーポン（FR-XXXX-XXXX）。金額に関係なく、1回の注文が0円になる。"""
    days = max(1, min(int(days), 365))
    note = str(note or "").strip()[:60] or None
    now = time.time()
    with _ledger() as db:
        _coupon_table(db)
        for _ in range(10):
            code = _new_coupon_code(FREE_COUPON_PREFIX)
            try:
                db.execute("INSERT INTO coupons(code, created, expires, state, issued_order, used_order, updated, kind, note) "
                           "VALUES(?,?,?,?,?,?,?,'free',?)", (code, now, now + days * 86400, "active", "admin", None, now, note))
                return code
            except sqlite3.IntegrityError:
                continue
    raise PayPayError("coupon_issue", "クーポンを発行できませんでした。")


COUPON_PREFIX = {"free": "FR", "period": "PS", "pct30": "SP",   # FR＝1回無料／PS＝期間無料（パス）／SP＝支援30%引き
                 "kuji10": "KT", "kuji5": "KF",                  # KT・KF＝TNくじの10%・5%引き
                 "inv10": "IV",                                  # IV＝招待キャンペーンの10%引き（discord_free/invite.py）
                 "x5": "XU"}                                     # XU＝X限定クーポン（共通コード XC- を入れた人に1人1枚・discord_free/xpromo.py）
KUJI_PCT = {"kuji10": 10, "kuji5": 5, "inv10": 10, "x5": 5}    # 最低金額なしの割引クーポン（種類 → %）
PCT_LABEL = {"kuji10": "くじのクーポン", "kuji5": "くじのクーポン", "inv10": "招待クーポン", "x5": "X限定クーポン"}
UNLIMITED_DAYS = 36500                                          # 「無制限」の期間チケット（100年）


_COUPON_ISSUE_LOCK = threading.Lock()   # 同じ発行元から同時に2回呼ばれても、確認と追加の間に割り込ませない（二重発行を防ぐ）


def coupon_issue_kind(kind: str, days: int, issued_order: str, note: str = "") -> tuple[str, float]:
    with _COUPON_ISSUE_LOCK:
        return _coupon_issue_kind(kind, days, issued_order, note)


def _coupon_issue_kind(kind: str, days: int, issued_order: str, note: str = "") -> tuple[str, float]:
    """購入（チケット・支援BOX）で発行するクーポン。同じ注文からは同じコードを返す（二重発行しない）。
    戻り値は (コード, 有効期限のUNIX時刻)。"""
    if kind not in COUPON_PREFIX:
        raise ValueError(kind)
    days = max(1, min(int(days), UNLIMITED_DAYS))
    note = str(note or "").strip()[:60] or None
    now = time.time()
    with _ledger() as db:
        _coupon_table(db)
        row = db.execute("SELECT code, expires FROM coupons WHERE issued_order=?", (issued_order,)).fetchone()
        if row:
            return row["code"], float(row["expires"])
        for _ in range(10):
            code = _new_coupon_code(COUPON_PREFIX[kind])
            try:
                db.execute("INSERT INTO coupons(code, created, expires, state, issued_order, used_order, updated, kind, note) "
                           "VALUES(?,?,?,?,?,?,?,?,?)", (code, now, now + days * 86400, "active", issued_order, None, now, kind, note))
                return code, now + days * 86400
            except sqlite3.IntegrityError:
                continue
    raise PayPayError("coupon_issue", "クーポンを発行できませんでした。")


def coupon_expires(code: str):
    """有効期限（UNIX時刻）。見つからなければ None。"""
    with _ledger() as db:
        _coupon_table(db)
        row = db.execute("SELECT expires FROM coupons WHERE code=?", (code,)).fetchone()
    return float(row["expires"]) if row else None


def coupon_kind(code: str):
    """クーポンの種類（'pct10' / 'free' / 'period' / 'pct30'）。見つからなければ None。"""
    with _ledger() as db:
        _coupon_table(db)
        row = db.execute("SELECT kind FROM coupons WHERE code=?", (code,)).fetchone()
    return (row["kind"] or "pct10") if row else None


def coupon_revoke(code: str) -> bool:
    """未使用の無料・期間・支援・くじ・招待のクーポンを取り消す（使用中・使用済みは取り消さない）。
    取り消せる種類は、クーポン一覧の「取り消せる」表示（app.py）と同じ。"""
    with _ledger() as db:
        _coupon_table(db)
        cur = db.execute("UPDATE coupons SET state='used', used_order='revoked', updated=? WHERE code=? AND state='active' AND kind IN ('free','period','pct30','kuji10','kuji5','inv10','x5')",
                         (time.time(), code))
        return cur.rowcount == 1


def coupon_check(code: str):
    """(使えるか, 理由)。使えるのは有効期限内で、未使用かつ、ほかの注文で使用中でないもの。"""
    with _ledger() as db:
        _coupon_table(db)
        row = db.execute("SELECT * FROM coupons WHERE code=?", (code,)).fetchone()
    if not row:
        return False, "クーポンコードが見つかりません。入力を確認してください。"
    if row["state"] == "used":
        return False, "このクーポンはすでに使われています。"
    if row["state"] == "reserved":
        return False, "このクーポンは、ほかのご注文で使用中です。"
    if time.time() > float(row["expires"]):
        return False, "このクーポンは有効期限が切れています。"
    return True, ""


def coupon_reserve(code: str, order_id: str) -> bool:
    with _ledger() as db:
        _coupon_table(db)
        cur = db.execute("UPDATE coupons SET state='reserved', used_order=?, updated=? WHERE code=? AND state='active' AND expires>?",
                         (order_id, time.time(), code, time.time()))
        return cur.rowcount == 1


def coupon_release(code: str, order_id: str) -> None:
    with _ledger() as db:
        _coupon_table(db)
        db.execute("UPDATE coupons SET state='active', used_order=NULL, updated=? WHERE code=? AND state='reserved' AND used_order=?",
                   (time.time(), code, order_id))


def coupon_consume(code: str, order_id: str) -> bool:
    """クーポンを使用済みにする。使えるのは、この注文が押さえているもの（または、まだだれも押さえていないもの）だけ。
    ほかの注文が押さえている・もう使われているときは False（同じクーポンで2つの注文が安くならないように）。"""
    with _ledger() as db:
        _coupon_table(db)
        cur = db.execute("UPDATE coupons SET state='used', used_order=?, updated=? WHERE code=? "
                         "AND (state='active' OR (state='reserved' AND used_order=?))",
                         (order_id, time.time(), code, order_id))
        return cur.rowcount == 1


def coupon_info(codes) -> list:
    """コードごとの {code, kind, expires, state}（見つかったものだけ）。お客さんの「持っているクーポン」の表示用。"""
    codes = [str(c) for c in dict.fromkeys(codes) if c][:500]
    if not codes:
        return []
    with _ledger() as db:
        _coupon_table(db)
        rows = db.execute(f"SELECT code, kind, expires, state, used_order FROM coupons WHERE code IN ({','.join('?' * len(codes))})",
                          codes).fetchall()
    return [{"code": r["code"], "kind": r["kind"] or "pct10", "expires": float(r["expires"] or 0), "state": r["state"],
             "used_order": r["used_order"]} for r in rows]


def coupons_of_history_user(user_id: str) -> list:
    """台帳の履歴（history）で、この利用者の注文から発行されたクーポンのコード。
    注文そのものは数日で消えるが、クーポンは長く使えるので、履歴からたどる（発行元は 注文番号／kuji:・ticket:・support: ＋注文番号）。"""
    with _ledger() as db:
        _coupon_table(db)
        oids = [r["order_id"] for r in db.execute("SELECT order_id FROM history WHERE user_id=? ORDER BY created DESC LIMIT 400",
                                                 (str(user_id),)).fetchall()]
        if not oids:
            return []
        keys = [pre + o for o in oids for pre in ("", "kuji:", "ticket:", "support:")]
        out = []
        for i in range(0, len(keys), 400):
            part = keys[i:i + 400]
            out += [r["code"] for r in db.execute(
                f"SELECT code FROM coupons WHERE issued_order IN ({','.join('?' * len(part))})", part).fetchall()]
    return out


def coupon_list(limit: int = 100):
    with _ledger() as db:
        _coupon_table(db)
        return [dict(r) for r in db.execute("SELECT * FROM coupons ORDER BY created DESC LIMIT ?", (int(limit),)).fetchall()]


async def refresh_session():
    """管理画面の「PayPayの接続を更新」: 保存済みの電話番号・パスワードでログインし直す（期限内でも）。
    SMS認証を求められたら otp_required（その後は管理画面のSMS認証欄で続きを入力できる）。"""
    with _LOCK:
        account = await _fresh_account(force=True, manual=True)
    return {"expires_at": int(account.get("expires_at", 0))}


def link_order_id(code: str):
    """台帳で、このリンクがどの注文のものとして記録されているか。"""
    if not isinstance(code, str) or not LEDGER_CODE_RE.fullmatch(code):
        return None
    with _ledger() as db:
        row = db.execute("SELECT order_id FROM links WHERE digest=?", (hashlib.sha256(code.encode()).hexdigest(),)).fetchone()
    return row["order_id"] if row else None


def link_diag(code: str) -> str:
    """管理画面用: 台帳の状態と、最後にPayPayが返した状態名。"""
    if not isinstance(code, str) or not LEDGER_CODE_RE.fullmatch(code):
        return ""
    try:
        with _ledger() as db:
            row = db.execute("SELECT state, last_status, accept_status, accept_message FROM links WHERE digest=?",
                             (hashlib.sha256(code.encode()).hexdigest(),)).fetchone()
    except Exception:
        return ""
    if not row:
        return ""
    out = f"{row['state']} / {row['last_status'] or '-'}"
    if row["accept_status"] and row["accept_status"] not in (row["last_status"] or ""):
        out += f" / 受取: {row['accept_status']}"
    if row["accept_message"]:
        out += f" / PayPayの説明: 「{row['accept_message']}」"
    return out


def mark_paid_by_admin(code: str, purchase_id: str):
    """管理者がPayPayアプリで着金を確認したうえで、手動で支払い済みにする。"""
    if isinstance(code, str) and LEDGER_CODE_RE.fullmatch(code):
        with _ledger() as db:
            db.execute("UPDATE links SET state='paid' WHERE digest=? AND order_id=?", (hashlib.sha256(code.encode()).hexdigest(), purchase_id))


def record_billing_paid(order_id: str, code: str, amount: int) -> None:
    """請求式で入金を確認できた注文を、台帳（links）に支払い済みとして記録する。
    売上集計は history と links を order_id で結び links.state='paid' を数えるので、この行が無いと
    請求式のお支払いが売上・入金確認済みに出てこない。code は注文に残す "bill:取引番号"。
    digest はそのハッシュ（同じ注文・取引番号の再実行では同じ行を上書きし、重複して数えない）。"""
    if not order_id or not isinstance(code, str) or not 6 <= len(code) <= 200:
        return
    digest = hashlib.sha256(code.encode()).hexdigest()
    with _ledger() as db:
        # 請求式の入金をこの注文の正とする（通常この注文に送金リンクの行は無い。UNIQUE(order_id) 衝突を避ける）。
        db.execute("DELETE FROM links WHERE order_id=? AND digest<>?", (order_id, digest))
        db.execute("INSERT OR REPLACE INTO links(digest, order_id, state, created, amount, provider, used, manual, last_status) "
                   "VALUES(?,?,?,?,?,?,?,?,?)", (digest, order_id, "paid", time.time(), int(amount), "paypay", 1, 0, "billing"))


# ---------------------------------------------------------------- 注文の永続化（再起動しても支払い済み・保留の注文を失わない）
_ORDERS_FILE = _ROOT / "orders.enc"

def save_orders(data: dict):
    try:
        text = json.dumps(data, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        # 文字として壊れた入力（単独のサロゲート）が1つでも混じると、全部の注文が保存できなくなる。
        # 入口でも取り除いているが、ここでも止まらないようにする（\uXXXX の形で書けば必ず保存できる）。
        text = json.dumps(data, ensure_ascii=True).encode()
    raw = _cipher().encrypt(text)
    if github_runtime_store.enabled():
        try:
            github_runtime_store.write_blob("paypay/orders.enc", raw)
        except github_runtime_store.RuntimeStoreError as exc:
            raise PayPayError("runtime_store", str(exc)) from exc
        return
    _ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".orders-", dir=_ROOT)
    try:
        os.chmod(temp, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(temp, _ORDERS_FILE)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def load_orders() -> dict:
    try:
        raw = github_runtime_store.read_blob("paypay/orders.enc", _ORDERS_FILE)
    except github_runtime_store.RuntimeStoreError as exc:
        raise PayPayError("runtime_store", str(exc)) from exc
    if not raw:
        return {}
    try:
        data = json.loads(_cipher().decrypt(raw))
        return data if isinstance(data, dict) else {}
    except PayPayError:
        raise
    except Exception:
        raise PayPayError("orders_unreadable", "保存済みの注文を読み取れません。") from None
