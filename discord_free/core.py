"""無料代行の中身（Discord には依存しない）。

- 実行はお店のウェブと同じ /run・/status・/api/jobs/<id>/captcha を、同じプロセスの中から呼ぶ（作り直さない）。
  支払いなし（PAYMENTS_ENABLED=0）で動かすので、/run はそのまま実行に進む。
- 1人1日1回（日本時間の0時で戻る）。管理者は制限なし。実行がエラーで終わり、何も渡せなかった回は数えない。
- アカウント情報（パスワード・引継ぎコード）はここに保存しない。記録するのは「誰がいつ使ったか」だけ。
"""
from __future__ import annotations

import datetime
import json
import os
import threading
from zoneinfo import ZoneInfo

from discord_shop.shop import Shop

JST = ZoneInfo("Asia/Tokyo")

# ---------------------------------------------------------------- メニュー（Discord で選べるもの）
# ツムツム：数値や文字の入力が要らないものだけ
TSUM_MENUS = ("tsum_coin_max", "tsum_tsum_lv", "tsum_all_lv", "tsum_box", "tsum_premium", "tsum_pickup",
              "tsum_score_max", "tsum_medal_max", "tsum_level_max", "tsum_guest_create")
# ぷにぷに：同上。作成系（SOLO）は1件ずつ
PUNI_MENUS = ("puni_account", "puni_aged", "puni_deck", "puni_coin_gacha", "puni_coin_gacha_normal",
              "puni_missions", "puni_presents", "puni_level_open")
PUNI_SOLO_QTY = {"puni_account": 1, "puni_aged": 1}


def today() -> str:
    return datetime.datetime.now(JST).strftime("%Y-%m-%d")


class DailyStore:
    """「その人が最後に使った日」だけを持つ。ファイルは権限600。"""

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
        """今日の1回を使う。もう使っていたら False。"""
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


# ---------------------------------------------------------------- 注文内容の組み立て（ウェブの /run と同じ形）
def nyanko_body(items, subs, others, transfer: str = "", confirm: str = "", chars: str = "") -> dict:
    return {"items": list(items), "subs": list(subs), "others": list(others),
            "transfer": transfer.strip(), "confirm": confirm.strip(), "chars": chars.strip()}


def tsum_body(mode: str, menus, login: str = "", password: str = "") -> dict:
    menus = [m for m in menus if m in TSUM_MENUS]
    if "tsum_guest_create" in menus:   # 作成は単独・新しいアカウント
        menus, mode = ["tsum_guest_create"], "new"
    return {"tsum": {"mode": mode, "login": login.strip(), "password": password, "menus": menus, "qty": {}}}


def puni_body(menus, login: str = "", password: str = "") -> dict:
    menus = [m for m in menus if m in PUNI_MENUS]
    solo = [m for m in menus if m in PUNI_SOLO_QTY]
    if solo:   # 作成系は1つだけ・1件
        menus = [solo[0]]
        return {"puni": {"mode": "new", "login": "", "password": "", "menus": menus,
                         "qty": {solo[0]: PUNI_SOLO_QTY[solo[0]]}, "stages": {}}}
    return {"puni": {"mode": "email", "login": login.strip(), "password": password, "menus": menus, "qty": {}, "stages": {}}}


def puni_needs_login(menus) -> bool:
    return not any(m in PUNI_SOLO_QTY for m in menus)


def tsum_needs_login(mode: str, menus) -> bool:
    return mode != "new" and "tsum_guest_create" not in menus


# ---------------------------------------------------------------- お店の本体を呼ぶ
class Free:
    def __init__(self, app_module, store: DailyStore, owners=()):
        self.A = app_module
        self.shop = Shop(app_module)   # 利用者の同一性・セッションの作り方はお店の Discord と共通
        self.store = store
        self.owners = set(owners)

    def unlimited(self, user_id: int) -> bool:
        return user_id in self.owners

    def start(self, user_id: int, body: dict) -> tuple[str | None, str]:
        """実行を始める。戻り値は (ジョブID, エラー文)。"""
        s, d, _ = self.shop._call(user_id, "post", "/run", body)
        if s == 200 and d.get("job"):
            return str(d["job"]), ""
        return None, str(d.get("error") or "開始できませんでした。少し待ってからお試しください。")

    def status(self, user_id: int, job_id: str) -> dict | None:
        s, d, _ = self.shop._call(user_id, "get", f"/status/{job_id}")
        return d if s == 200 else None

    def send_captcha(self, user_id: int, job_id: str, captcha_id: str, text: str) -> str:
        s, d, _ = self.shop._call(user_id, "post", f"/api/jobs/{job_id}/captcha", {"id": captcha_id, "text": text})
        return "" if s == 200 else str(d.get("error") or "送れませんでした。")


# ---------------------------------------------------------------- 結果の文章
def result_text(st: dict) -> str:
    """完了したジョブから、本人にだけ見せる受け取り情報を作る（引継ぎコード・アカウント）。"""
    parts: list[str] = []
    res = st.get("result") or {}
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


def has_delivery(st: dict) -> bool:
    res = st.get("result")
    return bool(isinstance(res, dict) and any(v for v in res.values()))
