"""🥤 自販機（ソースコードなどのデジタル商品を、管理者が並べてお客さんが買う）。

- 管理パネル「🥤 自販機」（kind "admin_vend"）：➕ 商品を追加（商品名・値段・説明・**ファイル**か**リンク**）／📋 中身／✏️ 値段を変える／🗑 外す。
  ファイルは入力フォームのファイル欄から受け取り、Mac に保存する（PAYPAY_DATA_DIR/vend/・権限600。Discord の添付の URL は期限切れになるため）。
- お客さん向けパネル「🥤 自販機」（kind "vend"・💻 ソースコードのチャンネル）：並んでいる商品の一覧 → 「🥤 商品を選んで買う」→
  お店の注文（種類 "vend"）→ PayPay/Kyash → 入金を確認したら、ファイル（またはリンク）を**本人にだけ**渡し、DM にも送る。
  DM の「📦 もう一度受け取る」で、買った人はあとからでも受け取れる（注文の持ち主か確かめる）。
- 外した商品も、買った人にはファイルを渡せるように残す（一覧に出さないだけ）。
- 管理者（オーナー）はタダ（ほかのメニューと同じ）。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time

import discord

PRICE_MAX = 100000
FILE_MAX = 10 * 1024 * 1024        # Discord でボットが送れるファイルの大きさ（これより大きいものはリンクで）
ITEMS_MAX = 25                     # 選ぶメニューに出せる数
PURCHASES_MAX = 20000              # 買った人の控えを残す数
COLOR = 0x1ABC9C
_URL = re.compile(r"https://[^\s<>]{4,400}")
_SAFE = re.compile(r"[^0-9A-Za-z._\-ぁ-んァ-ヶー一-龥]+")


def safe_filename(name: str) -> str:
    base = _SAFE.sub("_", os.path.basename(str(name or "file"))).strip("._") or "file"
    return base[:80]


def check_item(name: str, price: str, link: str, has_file: bool) -> tuple[str, int]:
    """入力の確認。戻り値 (エラーの文, 値段)。"""
    if not str(name or "").strip():
        return "商品名を入れてください。", 0
    try:
        yen = int(str(price or "").replace(",", "").replace("円", "").strip())
    except ValueError:
        return "値段は数字で入れてください（例：500）。", 0
    if not 1 <= yen <= PRICE_MAX:
        return f"値段は 1〜{PRICE_MAX:,} 円で入れてください。", 0
    link = str(link or "").strip()
    if has_file and link:
        return "ファイルかリンクの、どちらか1つだけにしてください。", 0
    if not has_file and not link:
        return "ファイルを付けるか、リンクを入れてください。", 0
    if link and not _URL.fullmatch(link):
        return "リンクは https:// から始まる URL を入れてください。", 0
    return "", yen


class Store:
    """items：id → {id, name, price, desc, kind(file|link), file, filename, size, link, active, sold, ts}／
    purchases：注文番号 → {uid, iid, ts}（買った人の控え。お店の注文の記録は7日で消えるので、受け取り直しはこちらで確かめる）。"""

    def __init__(self, path: str | None):
        self.path = path
        self.dir = os.path.join(os.path.dirname(path), "vend") if path else None
        self._lock = threading.RLock()
        self._d: dict = {"items": {}, "delivered": [], "purchases": {}}
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    if isinstance(raw.get("items"), dict):
                        self._d["items"] = raw["items"]
                    if isinstance(raw.get("delivered"), list):
                        self._d["delivered"] = raw["delivered"]
                    if isinstance(raw.get("purchases"), dict):
                        self._d["purchases"] = raw["purchases"]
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

    def add(self, name: str, price: int, desc: str = "", link: str = "", data: bytes | None = None, filename: str = "") -> dict:
        iid = "vd" + secrets.token_urlsafe(8).replace("-", "x").replace("_", "y")
        item = {"id": iid, "name": str(name).strip()[:60], "price": int(price), "desc": str(desc or "").strip()[:500],
                "kind": "file" if data is not None else "link", "file": "", "filename": "", "size": 0,
                "link": str(link or "").strip()[:400], "active": True, "sold": 0, "ts": time.time()}
        if data is not None:
            fname = safe_filename(filename)
            if self.dir:
                d = os.path.join(self.dir, iid)
                os.makedirs(d, mode=0o700, exist_ok=True)
                os.chmod(self.dir, 0o700)
                path = os.path.join(d, fname)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                item["file"] = path
            item.update(filename=fname, size=len(data))
        with self._lock:
            self._d["items"][iid] = item
            self._save()
        return dict(item)

    def get(self, iid: str) -> dict | None:
        with self._lock:
            v = self._d["items"].get(str(iid))
            return dict(v) if v else None

    def active(self) -> list[dict]:
        with self._lock:
            return sorted((dict(v) for v in self._d["items"].values() if v.get("active")), key=lambda v: v["ts"])

    def all(self) -> list[dict]:
        with self._lock:
            return sorted((dict(v) for v in self._d["items"].values()), key=lambda v: v["ts"])

    def update(self, iid: str, **kw) -> dict | None:
        with self._lock:
            v = self._d["items"].get(str(iid))
            if v is None:
                return None
            v.update(kw)
            self._save()
            return dict(v)

    def mark_delivered(self, order_id: str, iid: str, uid: int | None = None) -> bool:
        """この注文を初めて渡すなら True（売れた数を1つ増やし、買った人を控える）。2回目以降（受け取り直しなど）は False。"""
        with self._lock:
            if order_id in self._d["purchases"] or order_id in self._d["delivered"]:
                p = self._d["purchases"].get(order_id)
                if p is not None and not p.get("uid") and uid:   # 相手があとから分かった
                    p["uid"] = int(uid)
                    self._save()
                return False
            self._d["purchases"][order_id] = {"uid": int(uid or 0), "iid": str(iid), "ts": time.time()}
            if len(self._d["purchases"]) > PURCHASES_MAX:
                for k, _v in sorted(self._d["purchases"].items(), key=lambda kv: float(kv[1].get("ts") or 0))[:len(self._d["purchases"]) - PURCHASES_MAX]:
                    self._d["purchases"].pop(k, None)
            v = self._d["items"].get(str(iid))
            if v is not None:
                v["sold"] = int(v.get("sold") or 0) + 1
            self._save()
            return True

    def purchase(self, order_id: str) -> dict | None:
        with self._lock:
            p = self._d["purchases"].get(str(order_id))
            return dict(p) if p else None

    def read(self, item: dict) -> bytes | None:
        """商品のファイル。覚えている場所に無ければ、データ用フォルダの決まった場所（vend/<商品ID>/<ファイル名>）も見る
        （データを別の場所に移しても読めるように）。"""
        paths = [item.get("file") or ""]
        if self.dir and item.get("id") and item.get("filename"):
            paths.append(os.path.join(self.dir, str(item["id"]), safe_filename(item["filename"])))
        for path in paths:
            try:
                with open(path, "rb") as f:
                    return f.read()
            except OSError:
                continue
        return None


# ---------------------------------------------------------------- 文
def size_text(n: int) -> str:
    return f"{n / 1024 / 1024:.1f}MB" if n >= 1024 * 1024 else f"{max(1, n // 1024)}KB"


def item_line(v: dict) -> str:
    what = f"📄 ファイル（{size_text(int(v.get('size') or 0))}）" if v.get("kind") == "file" else "🔗 リンク"
    return f"**{v['name']}** — **{int(v['price']):,}円**　{what}" + (f"\n> {v['desc'][:150]}" if v.get("desc") else "")


def panel_text(items: list[dict]) -> str:
    head = ("## 🥤 ソースコード自販機\n"
            "欲しいものを選んで、PayPay・Kyash で払うだけ！ 入金を確認したら**すぐにお渡し**します（DM にも届きます）。\n")
    if not items:
        return head + "\n🈳 いまは並んでいる商品がありません。入荷までお待ちください。"
    lines = "\n".join(f"{i}. " + item_line(v) for i, v in enumerate(items[:ITEMS_MAX], 1))
    return (head + "\n" + lines + "\n\n下の「🥤 商品を選んで買う」からどうぞ。"
            "\n-# 買ったものは、DM の「📦 もう一度受け取る」でいつでも受け取り直せます。再配布・転売は禁止です。")


_NUM = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
DESC_LINES = 3     # 説明は最初の3行まで（長いと見にくい）
DESC_WIDTH = 60    # 1行の最大の文字数


def desc_lines(desc: str) -> str:
    """説明を、引用の形（> ）で最大 DESC_LINES 行に整える。空行は詰める。"""
    rows = [r.strip() for r in str(desc or "").splitlines() if r.strip()]
    more = len(rows) > DESC_LINES
    rows = [(r[:DESC_WIDTH] + "…") if len(r) > DESC_WIDTH else r for r in rows[:DESC_LINES]]
    if more:
        rows[-1] = rows[-1].rstrip("…") + "…"
    return "\n".join("> " + r for r in rows)


def panel_embed(items: list[dict]) -> discord.Embed:
    """お客さん向けのパネル：商品ごとに1つの欄（番号・名前／値段と種類／説明3行まで）。"""
    e = discord.Embed(title="🥤 ソースコード自販機", color=COLOR,
                      description="欲しいものを選んで **PayPay・Kyash** で払うだけ！\n入金を確認したら **すぐにお渡し**します（DM にも届きます）。")
    if not items:
        e.add_field(name="🈳 いまは並んでいる商品がありません", value="入荷までお待ちください。", inline=False)
    for i, v in enumerate(items[:ITEMS_MAX], 1):
        num = _NUM[i - 1] if i <= len(_NUM) else f"{i}."
        what = f"📄 ファイル（{size_text(int(v.get('size') or 0))}）" if v.get("kind") == "file" else "🔗 リンク"
        body = f"💴 **{int(v['price']):,}円**　{what}"
        if v.get("desc"):
            body += "\n" + desc_lines(v["desc"])
        e.add_field(name=f"{num} {v['name']}"[:256], value=body[:1024], inline=False)
    e.set_footer(text="下の「🥤 商品を選んで買う」から ・ 買ったものは DM の「📦 もう一度受け取る」でいつでも受け取り直せます ・ 再配布・転売は禁止です")
    return e


def admin_text(items: list[dict]) -> str:
    if not items:
        return "🈳 自販機は空です。「➕ 商品を追加」から入れてください（ファイルかリンク）。"
    return "\n".join(f"{'🟢' if v.get('active') else '⚪ 外した'}　" + item_line(v) + f"　（売れた数 {int(v.get('sold') or 0)}）"
                     for v in items[:40])


def delivered_text(item: dict) -> str:
    if item.get("kind") == "link":
        return f"✅ **{item['name']}** をお渡しします。\n🔗 {item['link']}\n-# 再配布・転売は禁止です。"
    return f"✅ **{item['name']}** をお渡しします（下のファイル）。\n-# 再配布・転売は禁止です。DM の「📦 もう一度受け取る」でいつでも受け取り直せます。"


def file_of(store: Store, item: dict) -> discord.File | None:
    import io
    data = store.read(item) if item.get("kind") == "file" else None
    return discord.File(io.BytesIO(data), item.get("filename") or "file") if data is not None else None


# ---------------------------------------------------------------- お客さん向けパネル
class VendPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🥤 商品を選んで買う", style=discord.ButtonStyle.success, custom_id="vd:buy")
    async def buy(self, interaction: discord.Interaction, _b):
        await interaction.client.vend_buy(interaction)


class AgainButton(discord.ui.DynamicItem[discord.ui.Button], template=r"vd:get:(?P<oid>[A-Za-z0-9_-]{8,64})"):
    """DM の「📦 もう一度受け取る」。注文番号をボタンに持つので、再起動の後でも押せる（持ち主か確かめてから渡す）。"""

    def __init__(self, order_id: str):
        self.order_id = order_id
        super().__init__(discord.ui.Button(label="📦 もう一度受け取る", style=discord.ButtonStyle.secondary,
                                           custom_id=f"vd:get:{order_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["oid"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.vend_again(interaction, self.order_id)


def again_view(order_id: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(AgainButton(order_id))
    return v


# ---------------------------------------------------------------- 管理パネルの入力フォーム
class AddModal(discord.ui.Modal, title="➕ 自販機に商品を追加"):
    name = discord.ui.TextInput(label="商品名", max_length=60)
    price = discord.ui.TextInput(label="値段（円）", max_length=7, placeholder="例：500")
    desc = discord.ui.TextInput(label="説明（任意）", style=discord.TextStyle.paragraph, required=False, max_length=500)
    link = discord.ui.TextInput(label="リンク（ファイルの代わり・任意）", required=False, max_length=400, placeholder="https://…")
    upload = discord.ui.Label(text="ファイル（リンクの代わり・10MBまで）",
                              component=discord.ui.FileUpload(custom_id="vd:file", required=False, max_values=1))

    async def on_submit(self, interaction: discord.Interaction):
        files = list(getattr(self.upload.component, "values", None) or [])
        await interaction.client.vend_add(interaction, str(self.name.value), str(self.price.value), str(self.desc.value or ""),
                                          str(self.link.value or ""), files[0] if files else None)


class PriceModal(discord.ui.Modal, title="✏️ 値段を変える"):
    price = discord.ui.TextInput(label="新しい値段（円）", max_length=7)

    def __init__(self, iid: str):
        super().__init__()
        self.iid = iid

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.vend_set_price(interaction, self.iid, str(self.price.value))


def pick_view(items: list[dict], placeholder: str, on_pick) -> discord.ui.View:
    """商品を1つ選ぶメニュー（本人にだけ見える返事に付ける）。"""
    sel = discord.ui.Select(placeholder=placeholder, options=[
        discord.SelectOption(label=f"{v['name']}"[:100], description=f"{int(v['price']):,}円"[:100], value=v["id"])
        for v in items[:ITEMS_MAX]])

    async def cb(ia: discord.Interaction):
        await on_pick(ia, sel.values[0])
    sel.callback = cb
    view = discord.ui.View(timeout=900)
    view.add_item(sel)
    return view
