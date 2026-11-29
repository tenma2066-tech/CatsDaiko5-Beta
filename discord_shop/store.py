"""注文とスレッドの対応表（どの注文が、どの Discord スレッド・ユーザーのものか）。再起動しても残る。
注文の中身（金額・クーポンなど）はここに置かない（お店の本体が持っている）。"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time


class Store:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._data = {"orders": {}}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("orders"), dict):
                self._data = data
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".dcshop-", dir=os.path.dirname(self.path) or ".")
        try:
            os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def add(self, order: str, thread_id: int, user_id: int, kind: str) -> None:
        with self._lock:
            self._data["orders"][order] = {"thread": int(thread_id), "user": int(user_id), "kind": kind,
                                           "created": time.time(), "closed": False}
            self._save()

    def get(self, order: str) -> dict | None:
        with self._lock:
            rec = self._data["orders"].get(order)
            return dict(rec) if rec else None

    def update(self, order: str, **fields) -> None:
        with self._lock:
            if order in self._data["orders"]:
                self._data["orders"][order].update(fields)
                self._save()

    def by_thread(self, thread_id: int):
        with self._lock:
            for order, rec in self._data["orders"].items():
                if rec["thread"] == int(thread_id):
                    return order, dict(rec)
        return None

    def by_staff_message(self, message_id: int):
        with self._lock:
            for order, rec in self._data["orders"].items():
                if rec.get("staff_msg") == int(message_id):
                    return order, dict(rec)
        return None

    def open_orders(self) -> list:
        with self._lock:
            return [(o, dict(r)) for o, r in self._data["orders"].items() if not r.get("closed")]

    def forget_old(self, days: int = 60) -> None:
        """閉じてから日がたった対応を消す（表が育ち続けないように）。"""
        cutoff = time.time() - days * 86400
        with self._lock:
            old = [o for o, r in self._data["orders"].items() if r.get("closed") and r.get("closed_at", r["created"]) < cutoff]
            for o in old:
                del self._data["orders"][o]
            if old:
                self._save()
