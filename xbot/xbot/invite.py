"""Discord の招待リンクが生きているかを、Discord の公開の窓口で確かめる（ログイン・トークンは使わない）。
招待の URL はコードに書かない（いまの招待は設定 invite_override に、お店のボットが入れる）。"""
import json
import time
import urllib.error
import urllib.request
from datetime import datetime

from . import logic

API = "https://discord.com/api/v10/invites/"
SOON_SEC = 24 * 3600     # あと1日で切れるものは、切れたのと同じに扱う


def alive(code: str, get=None, now=None):
    """True＝使える／False＝切れている・もうすぐ切れる／None＝分からない（通信の失敗など。このときは何も変えない）。"""
    if not code or not code.replace("-", "").isalnum():
        return None
    try:
        status, body = (get or _get)(API + code + "?with_expiration=true")
    except Exception:  # noqa: BLE001
        return None
    if status == 404:
        return False
    if status != 200:
        return None
    exp = (body or {}).get("expires_at")
    if not exp:
        return True
    try:
        return datetime.fromisoformat(str(exp).replace("Z", "+00:00")).timestamp() - (time.time() if now is None else now) > SOON_SEC
    except ValueError:
        return None


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read(200_000) or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def current(settings: dict, now) -> str:
    """いまの招待（invite_override が期限内なら、その URL。無ければ空）。"""
    o = settings.get("invite_override")
    if not isinstance(o, dict):
        return ""
    url = str(o.get("url") or "")
    return url if logic.INVITE_RE.fullmatch(url) and now < float(o.get("until") or 0) else ""
