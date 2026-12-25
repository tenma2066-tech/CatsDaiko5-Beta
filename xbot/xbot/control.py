"""常駐の合図：止まる・ログインに順番をゆずる・生きているしるし。長い仕事は、区切りごとに ここを見る。"""
import threading
import time

from . import store

stop = threading.Event()           # 止まってと言われた（SIGTERM）
login_wanted = threading.Event()   # ログインの情報・暗証番号の入力が待っている（ブラウザを空ける）


_doing = {"name": None, "at": 0.0}


def beat(doing="") -> None:
    """生きているしるし。長い仕事の区切りでも呼ぶ（20 分とだえたら、お店のボットが固まったとみて起こし直す）。doing_at＝その仕事を始めた時刻。"""
    now = time.time()
    if doing != _doing["name"]:
        _doing.update(name=doing, at=now)
    store.update_status(heartbeat=now, doing=doing, doing_at=_doing["at"])


def interrupted() -> bool:
    """いまの仕事を区切りで切り上げるか。"""
    return stop.is_set() or login_wanted.is_set()
