"""見張り：注文の変化をお客さん・管理者に知らせる／再起動・Mac 停止から立ち直る／異常を管理者に知らせる。

- お客さんへの DM：代行が終わった・途中で止まった・入金を確認して始まった・再起動で中断された。
  DM が閉じられていても、何も壊れない（「🔄 自分の状況」から見られる）。
- 管理者の通知チャンネル（管理パネルで決める。無ければオーナーへの DM）：有料の注文・失敗・異常。
- ログインの失敗が続く人は、しばらくツム・ぷにの注文を止める（LINE に IP を警戒されないように）。
- ここは「どう変わったか」を決めるだけの関数（テストしやすいように Discord に触らない）。送るのは bot.py。
"""
from __future__ import annotations

import time

LOGIN_WORDS = ("ログイン", "画像認証", "reCAPTCHA", "パスワード", "本人確認")
LOGIN_FAIL_LIMIT = 2            # この回数ログインに失敗したら
LOGIN_FAIL_WINDOW = 15 * 60     # この時間のうちに
LOGIN_COOLDOWN = 15 * 60        # この時間ツム・ぷにの注文を止める
LOGIN_ALERT = 3                 # 30分で、別々の人も含めてこれだけ失敗したら管理者に知らせる（IP の警戒を疑う）
RESTART_WORDS = ("中断（サーバー再起動など）", "中断")
RUNNING = ("starting", "started")
WAITING = ("unpaid", "hold", "paying")


def is_login_failure(diag: str) -> bool:
    return any(w in str(diag or "") for w in LOGIN_WORDS)


def is_restart_interrupt(row: dict) -> bool:
    """再起動・Mac の停止で中断された注文か（お店は「支払い済み・再実行可」に戻して diag に「中断」と書く）。"""
    return row.get("state") == "paid" and any(w in str(row.get("diag") or "") for w in RESTART_WORDS)


def changes(before: dict[str, str], rows: list[dict]) -> list[tuple[str, dict]]:
    """前に見た状態 before（注文 → state）と、いまの一覧 rows を比べて、知らせる出来事を返す。
    出来事：done（完了）・failed（実行が止まった）・started（入金を確認して始まった）・paid_new（有料の注文が支払われた）。
    初めて見る注文は、いまの状態を覚えるだけで何も知らせない（再起動の直後に、昔の注文をまとめて知らせないため）。"""
    out = []
    for r in rows:
        oid, now = r["order"], r.get("state")
        prev = before.get(oid)
        if prev is None or prev == now:
            continue
        if now == "done" and prev in RUNNING:
            out.append(("done", r))
        elif now == "paid" and prev in RUNNING:
            out.append(("failed", r))
        elif now in RUNNING and prev in WAITING:
            out.append(("started", r))
        if now in ("paid", *RUNNING, "done") and prev in WAITING and int(r.get("amount") or 0) > 0:
            out.append(("paid_new", r))   # チケット・支援・ソースの購入は、払うとすぐ done になる
    return out


class LoginGuard:
    """ログインの失敗を数えて、続いた人をしばらく止める。"""

    def __init__(self):
        self.fails: dict[int, list[float]] = {}
        self.until: dict[int, float] = {}
        self.all: list[float] = []

    def record(self, uid: int, now: float | None = None) -> bool:
        """失敗を1回数える。戻り値は、これで止めることになったか。"""
        now = time.time() if now is None else now
        recent = [t for t in self.fails.get(uid, []) if now - t < LOGIN_FAIL_WINDOW] + [now]
        self.fails[uid] = recent
        self.all = [t for t in self.all if now - t < 1800] + [now]
        if len(recent) >= LOGIN_FAIL_LIMIT:
            self.until[uid] = now + LOGIN_COOLDOWN
            self.fails[uid] = []
            return True
        return False

    def wait_minutes(self, uid: int, now: float | None = None) -> int:
        now = time.time() if now is None else now
        left = self.until.get(uid, 0) - now
        return max(1, -(-int(left) // 60)) if left > 0 else 0   # 切り上げ（15分ちょうどは15分）

    def many_recent(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return len([t for t in self.all if now - t < 1800]) >= LOGIN_ALERT


def done_text(r: dict) -> str:
    return (f"✅ **代行が完了しました**（{r.get('summary', '')[:80]}）\n"
            "結果は、下の「🔄 自分の状況」→ この注文 から受け取れます（感想を書くと表示されます）。")


def failed_text(r: dict) -> str:
    diag = str(r.get("diag") or "").replace("失敗→再実行可:", "").strip()
    return (f"⚠️ **代行が途中で止まりました**（{r.get('summary', '')[:80]}）\n"
            f"理由：{diag[:300] or '不明'}\n"
            "お支払いはそのままです（払い直しは不要）。下の「🔁 もう一度実行する」で、あとからやり直せます。")


def restart_text(r: dict) -> str:
    return (f"🔧 **お店のサーバーが再起動したため、ご注文の実行が中断されました**（{r.get('summary', '')[:80]}）\n"
            "ご迷惑をおかけしました。お支払いはそのままです（払い直しは不要）。\n"
            "下の「🔁 もう一度実行する」で、続きから実行できます。")


def resumed_text(r: dict) -> str:
    return (f"🔧 **お店のサーバーが再起動したため、ご注文が中断されましたが、自動で続きから再開しました**（{r.get('summary', '')[:80]}）\n"
            "ご迷惑をおかけしました。お支払いはそのままです。進み具合は「🔄 自分の状況」で見られます。")


def started_text(r: dict) -> str:
    return (f"💳 **お支払いを確認しました。実行を始めます**（{r.get('summary', '')[:80]}）\n"
            "進み具合は「🔄 自分の状況」で見られます。終わったら、またお知らせします。")


def kyash_days_left(status: dict, now: float | None = None) -> int | None:
    exp = status.get("expires_at")
    if not exp:
        return None
    now = time.time() if now is None else now
    return int((float(exp) - now) // 86400)
