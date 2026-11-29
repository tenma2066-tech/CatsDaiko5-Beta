"""PayPay との通信の出口に使うプロキシ一覧（使えるものだけ残して、1つを使い続ける）。

- 一覧（1行に1つ。``host:port`` だけなら socks5 → http の順に試す）を定期的に確かめ、
  PayPay（https）まで実際につながったものだけを「使える」として残す。
- 使うのは1つだけ（いちばん速いもの）。止まるまで替えない
  （出口のIPが変わると PayPay の接続が切れて、ログインし直しが要ることがあるため）。
- 通信でつながらなかったプロキシは、しばらく使わない（BAD_COOLDOWN）。次に速いものへ移る。

この部品は PayPay にもネットにも触らない（確かめる処理 probe は呼び出し側が渡す）。状態は呼び出し側が保存する。
"""
from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Awaitable, Callable

CHECK_EVERY = 600         # 一覧を確かめ直す間隔（秒）
CHECK_SOON = 120          # 使えるものが無いときは早めに確かめ直す
BAD_COOLDOWN = 1800       # つながらなかったプロキシを使わない時間（秒）
MAX_ENTRIES = 500         # 一覧に入れられる数
CONCURRENCY = 30          # 同時に確かめる数
_HOSTPORT = re.compile(r"^[A-Za-z0-9.\-\[\]:]{1,253}:[0-9]{1,5}$")
_SCHEMES = ("http://", "https://", "socks4://", "socks5://", "socks5h://")


def parse_list(text: str, normalize: Callable[[str], str]) -> tuple[list[str], int]:
    """貼られた一覧を、重複なしの項目のリストにする。戻り値は（項目, 読めなかった行の数）。
    項目は「方式つきのURL」か「host:port」（方式は確かめるときに決める）。"""
    out, seen, bad = [], set(), 0
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        s = s.split()[0]
        try:
            if s.lower().startswith(_SCHEMES):
                item = normalize(s)
            elif _HOSTPORT.match(s):
                normalize("http://" + s)          # 形だけ確かめる
                item = s
            else:
                raise ValueError(s)
        except Exception:  # noqa: BLE001
            bad += 1
            continue
        if item not in seen:
            seen.add(item)
            out.append(item)
        if len(out) >= MAX_ENTRIES:
            break
    return out, bad


def candidates(entry: str) -> list[str]:
    """確かめるときに試すURL。方式が書いてあればそれだけ、無ければ socks5 → http。"""
    if "://" in entry:
        return [entry]
    return ["socks5://" + entry, "http://" + entry]


class Pool:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries: list[str] = []
        self.alive: list[dict] = []       # [{"url", "ms", "at"}]（速い順）
        self.bad: dict[str, float] = {}   # url -> この時刻までは使わない
        self.current: str | None = None
        self.checked_at = 0.0
        self.checking = False
        self.switches = 0                 # 出口を替えた回数（画面の目安）

    # ---- 保存・読み込み（呼び出し側が暗号化して保存する）
    def dump(self) -> dict:
        with self.lock:
            return {"alive": list(self.alive), "bad": dict(self.bad), "current": self.current,
                    "checked_at": self.checked_at, "switches": self.switches}

    def restore(self, data: dict | None) -> None:
        if not isinstance(data, dict):
            return
        with self.lock:
            self.alive = [a for a in data.get("alive") or [] if isinstance(a, dict) and isinstance(a.get("url"), str)]
            self.bad = {k: float(v) for k, v in (data.get("bad") or {}).items() if isinstance(k, str)}
            cur = data.get("current")
            self.current = cur if isinstance(cur, str) else None
            self.checked_at = float(data.get("checked_at") or 0)
            self.switches = int(data.get("switches") or 0)
            if self.entries:   # 一覧がまだ入っていなければ、入ったとき（set_entries）に整理する
                self._keep_known()

    def set_entries(self, entries: list[str]) -> None:
        with self.lock:
            self.entries = list(entries)
            self._keep_known()

    def _keep_known(self) -> None:
        if not self.entries:
            self.alive, self.current = [], None
            return
        known = set()
        for e in self.entries:
            known.update(candidates(e))
        self.alive = [a for a in self.alive if a["url"] in known]
        self.bad = {k: v for k, v in self.bad.items() if k in known}
        if self.current not in known:
            self.current = None

    # ---- 使う出口を選ぶ
    def pick(self, now: float | None = None) -> str | None:
        """いま使う出口。使っているものが使えるうちは替えない。"""
        now = time.time() if now is None else now
        with self.lock:
            ok = [a["url"] for a in self.alive if self.bad.get(a["url"], 0) <= now]
            if self.current in ok:
                return self.current
            nxt = ok[0] if ok else None
            if nxt != self.current and nxt is not None:
                self.switches += 1
            self.current = nxt
            return nxt

    def report_bad(self, url: str, now: float | None = None) -> bool:
        """通信でつながらなかった。しばらく使わず、次に使うときは別のものへ。一覧のものでなければ何もしない。"""
        now = time.time() if now is None else now
        with self.lock:
            if not any(a["url"] == url for a in self.alive):
                return False
            self.bad[url] = now + BAD_COOLDOWN
            if self.current == url:
                self.current = None
            return True

    def due(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self.lock:
            if not self.entries or self.checking:
                return False
            usable = any(self.bad.get(a["url"], 0) <= now for a in self.alive)
            return now - self.checked_at >= (CHECK_EVERY if usable else CHECK_SOON)

    # ---- 一覧を確かめる
    async def check(self, probe: Callable[[str], Awaitable[float | None]]) -> dict:
        """一覧をすべて確かめ直す。probe(url) は、つながれば所要ミリ秒、だめなら None を返す。"""
        with self.lock:
            if self.checking:
                return {"busy": True}
            self.checking = True
            entries = list(self.entries)
        try:
            sem = asyncio.Semaphore(CONCURRENCY)

            async def one(entry):
                async with sem:
                    for url in candidates(entry):
                        try:
                            ms = await probe(url)
                        except Exception:  # noqa: BLE001
                            ms = None
                        if ms is not None:
                            return {"url": url, "ms": int(ms), "at": int(time.time())}
                    return None
            found = [r for r in await asyncio.gather(*(one(e) for e in entries)) if r]
            found.sort(key=lambda r: r["ms"])
            now = time.time()
            with self.lock:
                self.alive = found
                ok = {r["url"] for r in found}
                # 確かめ直して使えたものは、使わない印を外す
                self.bad = {k: v for k, v in self.bad.items() if v > now and k not in ok}
                if self.current not in ok:
                    self.current = None
                self.checked_at = now
            return {"entries": len(entries), "alive": len(found)}
        finally:
            with self.lock:
                self.checking = False

    def summary(self, mask: Callable[[str], str], now: float | None = None) -> dict:
        now = time.time() if now is None else now
        with self.lock:
            usable = [a for a in self.alive if self.bad.get(a["url"], 0) <= now]
            cur = next((a for a in self.alive if a["url"] == self.current), None)
            return {"entries": len(self.entries), "alive": len(usable), "checked_at": int(self.checked_at),
                    "checking": self.checking, "switches": self.switches,
                    "current": mask(cur["url"]) if cur else "", "current_ms": cur["ms"] if cur else None,
                    "top": [{"url": mask(a["url"]), "ms": a["ms"]} for a in usable[:5]]}
