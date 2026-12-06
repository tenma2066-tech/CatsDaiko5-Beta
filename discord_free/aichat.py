"""AIチャット（パネル「🤖 AIに相談」）：回数を買って、Claude と自分だけのスレッドで話せる。

- 種類（利用者向けのAIのレベルの目安）：低＝Haiku 5.5（1回10円）・中＝Sonnet 5.5（1回20円）・高＝Opus 5.5（1回40円）。
  1回＝こちらの1メッセージと、AIの返事1つ。ファイルの添付は1個10円（画像・PDF・テキスト）。
- 1人1日（日本時間）に買えるのは、会話10回・ファイル5個まで（AIの料金はお店の負担なので上限を決める）。
- 支払いはほかの商品と同じ（PayPay・Kyash）。お店（app.py）の注文の種類は "ai"。入金が確認できたら、注文ごとに1回だけ回数を足す。
- 返事が作れなかったとき（通信の失敗・AI が断った）は、使った回数・ファイルを戻す。
- 会話の記録は文字だけ（直近 HISTORY 件）。添付ファイルは送った回にだけ AI に渡す（毎回送り直すと料金がかさむため）。
- 鍵は ANTHROPIC_API_KEY（お問い合わせの AI と同じ）。会話の中身・鍵はログに残さない。
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import time

import anthropic

from . import core

log = logging.getLogger(__name__)

# 種類 → (モデル, 表示名, レベル, 1回の値段)
PLANS = {
    "haiku": ("claude-haiku-5-5", "Haiku 5.5", "低", 10),
    "sonnet": ("claude-sonnet-5-5", "Sonnet 5.5", "中", 20),
    "opus": ("claude-opus-5-5", "Opus 5.5", "高", 40),
}
# 原価の計算（ドル / 100万トークン：入力, 出力）。円に直すレートは AI_USD_JPY（無ければ155円）
PRICE_USD = {"haiku": (0.10, 0.50), "sonnet": (2.0, 10.0), "opus": (4.0, 20.0)}
FILE_PRICE = 10
DAY_TURNS, DAY_FILES = 10, 5
MAX_TOKENS = 4000          # 返事の長さの上限（考える分も含む）。Discord には分けて送る
HISTORY = 8                # AI に渡す過去のやり取り（文字だけ）
TEXT_IN_MAX = 4000         # 1回に送れる文字
API_TIMEOUT = 120
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
TEXT_EXT = (".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".css", ".java", ".c", ".cpp", ".h", ".cs",
            ".go", ".rs", ".rb", ".php", ".sh", ".yml", ".yaml", ".toml", ".ini", ".xml", ".sql", ".log", ".lua", ".kt", ".swift")
IMAGE_MAX, PDF_MAX, TEXT_MAX = 5 * 1024 * 1024, 8 * 1024 * 1024, 300 * 1024
PDF_PAGES, TEXT_CHARS = 20, 40000

SYSTEM = ("あなたは Discord のサーバー「TN SHOP」で、利用者の質問や相談に答える AI アシスタントです。日本語で、分かりやすく答えてください。"
          "返事は Discord に表示されるので、表は使わず、見出し・箇条書き・コードブロック程度の Markdown にしてください。"
          "長くなりすぎないように、要点から答えてください。")


COST_ALERT_YEN = 1000     # 1日の原価がこれを超えたらオーナーに知らせる（止めはしない。設定 ai_cost_alert で変えられる）
REFUSE_ALERT = 5           # 1時間に、回数を返した（断られた・失敗）がこれだけ続いた人をオーナーに知らせる


def today() -> str:
    import datetime
    return datetime.datetime.now(core.JST).strftime("%Y-%m-%d")


def plan_label(key: str) -> str:
    _m, name, lv, unit = PLANS[key]
    return f"{lv}レベル（{name}）"


def price(plan: str, turns: int, files: int) -> int:
    return PLANS[plan][3] * int(turns) + FILE_PRICE * int(files)


def check_order(plan: str, turns: int, files: int, used_turns: int = 0, used_files: int = 0) -> str:
    """注文の中身を確かめる。問題があれば理由の文、なければ ""。"""
    if plan not in PLANS:
        return "AIの種類を選んでください。"
    if not 1 <= int(turns) <= DAY_TURNS:
        return f"会話は1〜{DAY_TURNS}回で選んでください。"
    if not 0 <= int(files) <= DAY_FILES:
        return f"ファイルは0〜{DAY_FILES}個で選んでください。"
    if used_turns + int(turns) > DAY_TURNS:
        left = max(0, DAY_TURNS - used_turns)
        return f"会話は1日{DAY_TURNS}回までです（きょうはあと{left}回）。" if left else f"きょうの会話（{DAY_TURNS}回）はもう買えません。明日またどうぞ。"
    if used_files + int(files) > DAY_FILES:
        return f"ファイルは1日{DAY_FILES}個までです（きょうはあと{max(0, DAY_FILES - used_files)}個）。"
    return ""


# ---------------------------------------------------------------- 残り回数・スレッドの記録（権限600）
class Store:
    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.RLock()
        self._d: dict = {"users": {}, "granted": {}, "threads": {}, "costs": {}}
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    for k in self._d:
                        if isinstance(raw.get(k), dict):
                            self._d[k] = raw[k]
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._d, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def _user(self, uid: int) -> dict:
        u = self._d["users"].setdefault(str(uid), {})
        u.setdefault("turns", {})
        u.setdefault("files", 0)
        u.setdefault("bought", {})
        return u

    def grant(self, order_id: str, uid: int, plan: str, turns: int, files: int) -> bool:
        """入金が確認できた注文の回数を足す。同じ注文は1回だけ（戻り値：いま足したか）。"""
        if plan not in PLANS:
            return False
        with self._lock:
            if order_id in self._d["granted"]:
                return False
            u = self._user(uid)
            u["turns"][plan] = int(u["turns"].get(plan, 0)) + int(turns)
            u["files"] = int(u["files"]) + int(files)
            day = core.today()
            b = u["bought"].get(day) or {"turns": 0, "files": 0}
            u["bought"] = {day: {"turns": b["turns"] + int(turns), "files": b["files"] + int(files)}}   # きょうの分だけ残す
            self._d["granted"][order_id] = {"uid": uid, "at": int(time.time())}
            self._save()
            return True

    def granted(self, order_id: str) -> bool:
        with self._lock:
            return order_id in self._d["granted"]

    def bought_today(self, uid: int) -> tuple[int, int]:
        with self._lock:
            b = (self._d["users"].get(str(uid)) or {}).get("bought", {}).get(core.today()) or {}
            return int(b.get("turns", 0)), int(b.get("files", 0))

    def left(self, uid: int) -> tuple[dict, int]:
        with self._lock:
            u = self._d["users"].get(str(uid)) or {}
            return {k: int(v) for k, v in (u.get("turns") or {}).items() if int(v) > 0}, int(u.get("files", 0))

    def use(self, uid: int, plan: str, files: int = 0) -> str:
        """1回（とファイル）を使う。足りなければ理由の文、使えたら ""。"""
        with self._lock:
            u = self._user(uid)
            if int(u["turns"].get(plan, 0)) < 1:
                return f"{plan_label(plan)}の残りがありません。"
            if int(u["files"]) < files:
                return f"ファイルの残りが足りません（残り{u['files']}個・送ろうとした数{files}個）。"
            u["turns"][plan] = int(u["turns"][plan]) - 1
            u["files"] = int(u["files"]) - files
            self._save()
            return ""

    def give_back(self, uid: int, plan: str, files: int = 0) -> None:
        with self._lock:
            u = self._user(uid)
            u["turns"][plan] = int(u["turns"].get(plan, 0)) + 1
            u["files"] = int(u["files"]) + files
            self._save()

    # ---- 原価の記録（日ごと・レベルごと。60日分）
    def add_cost(self, plan: str, cost_yen: float, now: float | None = None, paid: bool = True) -> None:
        """原価を足す。paid=False（AI が断った・失敗して回数を返した）なら、原価だけ足して売上には数えない。"""
        import datetime
        now = time.time() if now is None else now
        day = datetime.datetime.fromtimestamp(now, core.JST).strftime("%Y-%m-%d")
        with self._lock:
            costs = self._d.setdefault("costs", {})
            row = costs.setdefault(day, {}).setdefault(plan, {"n": 0, "cost": 0.0, "rev": 0})
            row["n"] += 1
            row["cost"] = round(row["cost"] + float(cost_yen), 3)
            if paid:
                row["rev"] += PLANS[plan][3] if plan in PLANS else 0
            for old in sorted(costs)[:-60]:
                del costs[old]
            self._save()

    def cost_day(self, day: str) -> dict:
        """その日の合計 {n, cost, rev}。"""
        with self._lock:
            rows = (self._d.get("costs") or {}).get(day) or {}
        return {"n": sum(r["n"] for r in rows.values()), "cost": sum(r["cost"] for r in rows.values()),
                "rev": sum(r["rev"] for r in rows.values())}

    def cost_text(self, days: int = 7) -> str:
        with self._lock:
            costs = dict(self._d.get("costs") or {})
        out = []
        for day in sorted(costs)[-days:][::-1]:
            for plan, r in costs[day].items():
                avg = r["cost"] / r["n"] if r["n"] else 0
                out.append(f"`{day[5:]}` {plan_label(plan) if plan in PLANS else plan}：{r['n']}回・売上 {r['rev']:,}円・"
                           f"原価 約{r['cost']:,.1f}円（1回 約{avg:.1f}円）")
        return "\n".join(out) or "まだ記録がありません。"

    # ---- スレッド（その人専用の会話の場所）
    def thread_of(self, uid: int) -> int | None:
        with self._lock:
            return next((int(t) for t, v in self._d["threads"].items() if int(v.get("uid", 0)) == int(uid)), None)

    def thread(self, tid: int) -> dict | None:
        with self._lock:
            t = self._d["threads"].get(str(tid))
            return dict(t) if t else None

    def open_thread(self, tid: int, uid: int, plan: str) -> None:
        with self._lock:
            for k in [k for k, v in self._d["threads"].items() if int(v.get("uid", 0)) == int(uid)]:
                del self._d["threads"][k]
            self._d["threads"][str(tid)] = {"uid": int(uid), "plan": plan, "hist": [], "at": int(time.time())}
            self._save()

    def set_plan(self, tid: int, plan: str) -> None:
        with self._lock:
            t = self._d["threads"].get(str(tid))
            if t and plan in PLANS:
                t["plan"] = plan
                self._save()

    def add_hist(self, tid: int, user_text: str, reply: str) -> None:
        with self._lock:
            t = self._d["threads"].get(str(tid))
            if not t:
                return
            t["hist"] = (t.get("hist") or [])[-(HISTORY - 2):] + [{"role": "user", "text": user_text[:3000]},
                                                                   {"role": "assistant", "text": reply[:3000]}]
            t["at"] = int(time.time())
            self._save()

    def reset(self, tid: int) -> None:
        with self._lock:
            t = self._d["threads"].get(str(tid))
            if t:
                t["hist"] = []
                self._save()

    def close_thread(self, tid: int) -> None:
        with self._lock:
            if self._d["threads"].pop(str(tid), None) is not None:
                self._save()


# ---------------------------------------------------------------- 添付ファイル → AI に渡す形
def pdf_pages(data: bytes) -> int:
    """PDF のページ数。読めなければ 0（呼ぶ側は断る）。圧縮された PDF は中の文字を数えても分からないので、pypdf で数える。"""
    try:
        import io

        from pypdf import PdfReader
        return len(PdfReader(io.BytesIO(data)).pages)
    except ImportError:
        return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))
    except Exception:  # noqa: BLE001  壊れた PDF・暗号つきなど
        return 0


def file_block(name: str, content_type: str | None, data: bytes) -> tuple[dict | None, str]:
    """(AI に渡すブロック, 使えないときの理由)。"""
    ct = (content_type or "").split(";")[0].strip().lower()
    low = name.lower()
    if ct in IMAGE_TYPES:
        if len(data) > IMAGE_MAX:
            return None, f"{name}：画像は5MBまでです。"
        return {"type": "image", "source": {"type": "base64", "media_type": ct, "data": base64.b64encode(data).decode()}}, ""
    if ct == "application/pdf" or low.endswith(".pdf"):
        if len(data) > PDF_MAX:
            return None, f"{name}：PDFは8MBまでです。"
        pages = pdf_pages(data)
        if pages <= 0:
            return None, f"{name}：この PDF は読めませんでした（壊れている・パスワードつき など）。"
        if pages > PDF_PAGES:
            return None, f"{name}：PDFは{PDF_PAGES}ページまでです（この PDF は{pages}ページ）。"
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                               "data": base64.b64encode(data).decode()}, "title": name[:100]}, ""
    if ct.startswith("text/") or low.endswith(TEXT_EXT):
        if len(data) > TEXT_MAX:
            return None, f"{name}：テキストは300KBまでです。"
        text = data.decode("utf-8", "replace")
        if len(text) > TEXT_CHARS:
            text = text[:TEXT_CHARS] + "\n…（長いので、ここまで）"
        return {"type": "text", "text": f"【添付ファイル：{name}】\n{text}"}, ""
    return None, f"{name}：この形式は読めません（画像・PDF・テキストのファイルにしてください）。"


# ---------------------------------------------------------------- AI に聞く
def make_client(timeout: float = API_TIMEOUT):
    ws = os.environ.get("ANTHROPIC_WORKSPACE_ID", "").strip()
    extra = {"default_headers": {"anthropic-workspace-id": ws}} if ws else {}
    return anthropic.Anthropic(timeout=timeout, max_retries=1, **extra)


def enabled() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def cost_yen(plan: str, usage) -> float:
    """1回の原価（円）。usage は返事の usage（input_tokens・output_tokens。考えた分は output に入る）。"""
    if usage is None or plan not in PRICE_USD:
        return 0.0
    pin, pout = PRICE_USD[plan]
    tin = int(getattr(usage, "input_tokens", 0) or 0) + int(getattr(usage, "cache_creation_input_tokens", 0) or 0) \
        + int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    tout = int(getattr(usage, "output_tokens", 0) or 0)
    try:
        rate = float(os.environ.get("AI_USD_JPY") or 155)
    except ValueError:
        rate = 155.0
    return (tin * pin + tout * pout) / 1_000_000 * rate


def ask(plan: str, hist: list, text: str, blocks: list, client=None) -> tuple[bool, str, float]:
    """(返事が作れたか, 返事または理由, 原価の円)。例外は投げない。失敗したら呼んだ側が回数を戻す。
    断られた（refusal）・長すぎて切れたときも、かかった原価は返す。"""
    model = PLANS[plan][0]
    msgs = [{"role": h["role"], "content": h["text"]} for h in hist[-HISTORY:] if h.get("text")]
    content = list(blocks) + [{"type": "text", "text": text or "（添付ファイルを見てください）"}]
    msgs.append({"role": "user", "content": content})
    try:
        client = client or make_client()
        resp = client.messages.create(model=model, max_tokens=MAX_TOKENS, system=SYSTEM, messages=msgs,
                                      output_config={"effort": "low"})
    except anthropic.APIStatusError as exc:
        log.warning("AIチャット：API エラー %s", exc.status_code)
        return False, "AIにつながりませんでした（混雑など）。回数は戻しました。少し待ってからもう一度どうぞ。", 0.0
    except anthropic.APIConnectionError:
        log.warning("AIチャット：通信エラー")
        return False, "AIにつながりませんでした（通信の失敗）。回数は戻しました。もう一度どうぞ。", 0.0
    except Exception as exc:  # noqa: BLE001
        log.warning("AIチャット：失敗（%s）", type(exc).__name__)
        return False, "返事を作れませんでした。回数は戻しました。もう一度どうぞ。", 0.0
    cost = cost_yen(plan, getattr(resp, "usage", None))
    if resp.stop_reason == "refusal":
        return False, "この内容には、AIが答えられませんでした。回数は戻しました。聞き方を変えてどうぞ。", cost
    out = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    if not out:
        return False, "返事が空でした。回数は戻しました。もう一度どうぞ。", cost
    if resp.stop_reason == "max_tokens":
        out += "\n…（長すぎるため、ここで切れました。「続けて」と送ると続きを書きます）"
    return True, out, cost


def split(text: str, size: int = 1900) -> list[str]:
    """Discord の1メッセージ（2000文字）に収まるように分ける。なるべく改行で切る。"""
    out = []
    while len(text) > size:
        cut = text.rfind("\n", 0, size)
        cut = cut if cut > size // 2 else size
        out.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        out.append(text)
    return out


# ---------------------------------------------------------------- 表示の文
def panel_text() -> str:
    rows = "\n".join(f"・**{lv}レベル**（{name}）：1回 **{unit}円**（10回 {unit * 10}円）" for _m, name, lv, unit in PLANS.values())
    return ("## 🤖 AIに相談（Claude）\n"
            "AI（Anthropic の Claude）と、あなた専用のスレッドで話せます。勉強・プログラミング・文章作り・調べものなどに。\n"
            f"{rows}\n"
            f"・📎 **ファイルの添付**：1個 **{FILE_PRICE}円**（画像・PDF・テキスト）\n"
            "-# レベルは AI の賢さの目安です（高いほど難しい質問に強く、返事は少し遅くなります）。\n"
            f"-# 1回＝あなたの1メッセージと、AIの返事1つ。買えるのは1人1日 会話{DAY_TURNS}回・ファイル{DAY_FILES}個まで。\n"
            "-# 返事が作れなかったときは、回数を戻します。会話の中身は、返事を作るためだけに使います。\n"
            "**使い方**：「🛒 回数を買う」→ お支払い → ⭐ 星と感想を書く（回数が追加されます）→「💬 話す」でスレッドが開きます。")


def left_text(turns: dict, files: int, bought: tuple[int, int]) -> str:
    rows = [f"・{plan_label(k)}：あと **{turns.get(k, 0)}回**" for k in PLANS if turns.get(k)]
    return ("📊 **あなたの残り**\n" + ("\n".join(rows) if rows else "・会話：なし（「🛒 回数を買う」からどうぞ）")
            + f"\n・📎 ファイル：あと **{files}個**\n"
            f"-# きょう買った分：会話{bought[0]}/{DAY_TURNS}回・ファイル{bought[1]}/{DAY_FILES}個")


def result_line(res: dict) -> str:
    plan = res.get("plan")
    label = plan_label(plan) if plan in PLANS else "AIチャット"
    files = int(res.get("files") or 0)
    return (f"🤖 **AIチャット**：{label} 会話 **{int(res.get('turns') or 0)}回**"
            + (f"・ファイル **{files}個**" if files else "") + " を追加しました。\n"
            "「🤖 AIに相談」パネルの「💬 話す」から使えます。")
