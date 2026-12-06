"""💬 コミュニティ（カテゴリ「━━━ 💬 コミュニティ ━━━」）。

- 🗣️ 雑談・📸 スクショ・自慢：**書き込めるチャンネル**（お店の「公開チャンネルは書き込み禁止」の例外。設定 `open_channels`）。
  ゆっくりモード（連投よけ）と、最初にルールの案内を1回だけ置いてピン留め。宣伝の招待リンクは消して「📣 相互宣伝へ」と案内する
  （本文を読める設定のときだけ）。
- 🙋 自己紹介（パネル kind "intro"）：ボタン → 呼び方・好きなゲーム・ひとこと → ボットが埋め込みで載せる（1人1つ。書き直すと前のを消す）。
- 🔎 買いたいもの（パネル kind "wanted"）：売りたいものと同じ作り（欲しいもの・予算・説明・連絡方法）。上限は種類ごとに別に数える。
- 🛍️ 売りたいもの（パネル kind "market"）：ボタン → 商品名・値段・説明・連絡方法 → ボットが埋め込みで載せる。
  1人 MARKET_MAX 件まで。🗑 取り下げ（出した本人・オーナー）／🚩 通報（だれでも → オーナーに DM）。
  リンクは書けない（詐欺サイトへの誘導よけ）。取引は本人どうし・お店は関わらない（パネルに明記）。
- データは PAYPAY_DATA_DIR の discord_free_community.json（権限600）。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time

import discord

CATEGORY_NAME = "━━━ 💬 コミュニティ ━━━"
# (種類, チャンネル名, 書き込めるか, ゆっくりモード秒, トピック)
CHANNELS = (
    ("chat", "🗣️｜雑談", True, 5, "なんでも気軽に話そう！ 宣伝は「📣 相互宣伝」へ。荒らし・晒し・個人情報はNG。"),
    ("intro", "🙋｜自己紹介", False, 0, "ボタンから自己紹介を書けます。"),
    ("market", "🛍️｜売りたいもの", False, 0, "ボタンから出品できます。取引は自己責任で！"),
    ("wanted", "🔎｜買いたいもの", False, 0, "ボタンから「これ欲しい！」を出せます。取引は自己責任で！"),
    ("media", "📸｜スクショ・自慢", True, 10, "ガチャ結果・編成・ランキングなど、自慢の画像をどうぞ！"),
)
PANEL_KINDS = ("intro", "market", "wanted")
LIST_KINDS = ("sell", "buy")   # 出品の種類：売りたい・買いたい
MARKET_MAX = 3            # 1人が同時に出せる出品の数
MARKET_DAY = 5            # 1人が1日に出せる出品の数
REPORT_KEEP = 7 * 86400
COLOR_INTRO = 0x57F287
COLOR_MARKET = 0xEB459E
COLOR_WANTED = 0x3498DB
_LINK = re.compile(r"https?://|www\.|discord(?:\.gg|app\.com/invite|\.com/invite)/", re.I)
_INVITE = re.compile(r"discord(?:\.gg|app\.com/invite|\.com/invite)/[A-Za-z0-9-]+", re.I)


def has_link(text: str) -> bool:
    return bool(_LINK.search(str(text or "")))


def has_invite(text: str) -> bool:
    return bool(_INVITE.search(str(text or "")))


def check_listing(title: str, price: str, desc: str, contact: str) -> str:
    if not str(title or "").strip():
        return "商品名を入れてください。"
    if not str(price or "").strip():
        return "値段を入れてください（例：500円・要相談）。"
    if any(has_link(x) for x in (title, price, desc, contact)):
        return "リンクは書けません（詐欺サイトへの誘導を防ぐため）。くわしくは DM でやり取りしてください。"
    return ""


class Store:
    """intros：uid → {msg, ch}／listings：lid → {id, uid, title, price, desc, contact, msg, ch, ts}／posted：uid → [ts...]（1日の数）。"""

    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.RLock()
        self._d: dict = {"intros": {}, "listings": {}, "posted": {}, "reports": {}}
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

    # ---- 自己紹介
    def intro(self, uid: int) -> dict | None:
        with self._lock:
            v = self._d["intros"].get(str(uid))
            return dict(v) if v else None

    def intros(self) -> dict[str, dict]:
        with self._lock:
            return {k: dict(v) for k, v in self._d["intros"].items()}

    def forget_intro(self, uid: int | str) -> None:
        with self._lock:
            if self._d["intros"].pop(str(uid), None) is not None:
                self._save()

    def set_intro(self, uid: int, ch: int, msg: int) -> None:
        with self._lock:
            self._d["intros"][str(uid)] = {"ch": int(ch), "msg": int(msg)}
            self._save()

    # ---- 出品
    def can_list(self, uid: int, now: float | None = None, kind: str = "sell") -> str:
        now = time.time() if now is None else now
        with self._lock:
            active = sum(1 for x in self._d["listings"].values() if x.get("uid") == int(uid) and x.get("kind", "sell") == kind)
            day = [t for t in self._d["posted"].get(self._pkey(uid, kind), []) if now - float(t) < 86400]
        if active >= MARKET_MAX:
            return f"出品は1人 {MARKET_MAX} 件までです。前の出品を「🗑 取り下げ」してからどうぞ。"
        if len(day) >= MARKET_DAY:
            return f"出品は1日 {MARKET_DAY} 件までです。明日またどうぞ。"
        return ""

    @staticmethod
    def _pkey(uid: int, kind: str) -> str:
        return str(uid) if kind == "sell" else f"{uid}:{kind}"   # 売りたい は前からの形のまま

    def add_listing(self, uid: int, title: str, price: str, desc: str, contact: str, now: float | None = None,
                    kind: str = "sell", name: str = "", handle: str = "") -> dict:
        now = time.time() if now is None else now
        kind = kind if kind in LIST_KINDS else "sell"
        with self._lock:
            lid = "mk" + secrets.token_urlsafe(8).replace("-", "x").replace("_", "y")
            item = {"id": lid, "uid": int(uid), "kind": kind, "title": str(title).strip()[:60], "price": str(price).strip()[:30],
                    "desc": str(desc or "").strip()[:800], "contact": str(contact or "").strip()[:80], "msg": 0, "ch": 0, "ts": now,
                    "name": str(name or "").strip()[:40], "handle": str(handle or "").strip()[:40]}
            self._d["listings"][lid] = item
            key = self._pkey(uid, kind)
            day = [t for t in self._d["posted"].get(key, []) if now - float(t) < 86400]
            self._d["posted"][key] = day + [now]
            self._save()
            return dict(item)

    def set_posted(self, lid: str, ch: int, msg: int) -> None:
        with self._lock:
            if lid in self._d["listings"]:
                self._d["listings"][lid].update(ch=int(ch), msg=int(msg))
                self._save()

    def listings(self) -> list[dict]:
        with self._lock:
            return [dict(v) for v in self._d["listings"].values()]

    def set_names(self, lid: str, name: str, handle: str) -> None:
        with self._lock:
            if lid in self._d["listings"]:
                self._d["listings"][lid].update(name=str(name or "")[:40], handle=str(handle or "")[:40])
                self._save()

    def listing(self, lid: str) -> dict | None:
        with self._lock:
            v = self._d["listings"].get(str(lid))
            return dict(v) if v else None

    def remove_listing(self, lid: str) -> dict | None:
        with self._lock:
            v = self._d["listings"].pop(str(lid), None)
            if v is not None:
                self._save()
            return v

    def report_once(self, lid: str, reporter: int, now: float | None = None) -> bool:
        """同じ人が同じ出品を通報するのは1回だけ（連打でオーナーに DM が飛び続けないように）。"""
        now = time.time() if now is None else now
        key = f"{lid}:{int(reporter)}"
        with self._lock:
            reps = {k: t for k, t in self._d["reports"].items() if now - float(t) < REPORT_KEEP}
            if key in reps:
                self._d["reports"] = reps
                return False
            reps[key] = now
            self._d["reports"] = reps
            self._save()
            return True


# ---------------------------------------------------------------- 文と埋め込み
def rules_text(kind: str) -> str:
    if kind == "media":
        return ("## 📸 スクショ・自慢\n"
                "ガチャ結果・編成・ランキング・代行のあとの画面など、自慢したい画像をどうぞ！ 🎉\n"
                "> ⚠️ **引き継ぎコード・パスワード・ID が写った画像は貼らないでください**（乗っ取りの原因になります）\n"
                "> 🚫 荒らし・晒し・ほかの人の個人情報はNG\n"
                "-# 宣伝のリンクは自動で消えます。宣伝は「📣 相互宣伝」へ。")
    return ("## 🗣️ 雑談へようこそ！\n"
            "ゲームの話・攻略の相談・なんでも気軽にどうぞ ☕\n"
            "> 🙂 みんなが気持ちよく話せるように、言葉づかいはやさしく\n"
            "> 🚫 荒らし・連投・晒し・個人情報はNG\n"
            "> 📣 宣伝は「📣 相互宣伝」から（ここに貼った招待リンクは自動で消えます）\n"
            "> 🎫 代行の質問・トラブルは「🎫 お問い合わせ」へ")


def intro_text() -> str:
    return ("## 🙋 自己紹介\n"
            "はじめまして！の人も、前からいる人も、自己紹介を書いてみよう 👋\n"
            "> 下の「🙋 自己紹介を書く」を押して、呼び方・好きなゲーム・ひとことを入れるだけ！\n"
            "-# 1人1つまで。書き直すと前のものと入れ替わります。")


def market_text() -> str:
    return ("## 🛍️ 売りたいもの\n"
            "いらなくなったもの・譲りたいものを出品できます！\n"
            "> ① 「🛍️ 出品する」を押して、商品名・値段・説明を入れる\n"
            "> ② 買いたい人は、出品した人に DM で連絡\n"
            f"> 🗑 売れたら「取り下げ」で消してね（1人 {MARKET_MAX} 件まで）\n"
            "⚠️ **取引は本人どうしの自己責任です。TN SHOP は関わりません。**\n"
            "-# 先払いの持ち逃げに注意・リンクは書けません・怪しい出品は「🚩 通報」へ。")


def wanted_text() -> str:
    return ("## 🔎 買いたいもの\n"
            "「これ欲しい！」を出しておくと、持っている人から連絡が来るかも 👀\n"
            "> ① 「🔎 欲しいものを出す」を押して、欲しいもの・予算・説明を入れる\n"
            "> ② 売れる人は、出した人に DM で連絡\n"
            f"> 🗑 見つかったら「取り下げ」で消してね（1人 {MARKET_MAX} 件まで）\n"
            "⚠️ **取引は本人どうしの自己責任です。TN SHOP は関わりません。**\n"
            "-# 先払いの持ち逃げに注意・リンクは書けません・怪しいものは「🚩 通報」へ。")


INTRO_WHO = "🙋 投稿者"


def intro_embed(member, name: str, games: str, word: str) -> discord.Embed:
    e = discord.Embed(title=f"🙋 {str(name).strip()[:60] or member.display_name}", color=COLOR_INTRO,
                      description=str(word or "").strip()[:900] or "よろしくお願いします！")
    if str(games or "").strip():
        e.add_field(name="🎮 好きなゲーム", value=str(games).strip()[:200], inline=False)
    e.add_field(name=INTRO_WHO, value=member_label(member), inline=False)
    e.set_footer(text="話しかけるときは「👤 プロフィールを開く」→ メッセージ から")
    av = getattr(getattr(member, "display_avatar", None), "url", None)
    if av:
        e.set_thumbnail(url=av)
    return e


def intro_content(uid: int) -> str:
    return f"<@{int(uid)}> さんの自己紹介"


def retag_intro(embed: discord.Embed, label: str) -> discord.Embed:
    """前の形の自己紹介（下に ID の数字）を、投稿者の名前の文字つきに書き直す（中身はそのまま）。"""
    keep = [f for f in embed.fields if f.name != INTRO_WHO]
    embed.clear_fields()
    for f in keep:
        embed.add_field(name=f.name, value=f.value, inline=f.inline)
    embed.add_field(name=INTRO_WHO, value=label, inline=False)
    embed.set_footer(text="話しかけるときは「👤 プロフィールを開く」→ メッセージ から")
    return embed


def user_label(name: str = "", handle: str = "", uid: int | str = "") -> str:
    """だれかを「表示名（@ユーザー名）」の文字で出す（自己紹介・出品・宣伝・オーナーへの DM で共通）。
    埋め込みの中や DM の <@ID> は、スマホでは名前にならず数字のまま出ることがあるため、文字でも書く。"""
    name, handle = str(name or "").strip(), str(handle or "").strip()
    if name and handle and name != handle:
        return f"{name}（@{handle}）"
    if handle or name:
        return f"@{handle}" if handle else name
    return f"ID {uid}"


def member_label(user) -> str:
    return user_label(getattr(user, "display_name", ""), getattr(user, "name", ""), getattr(user, "id", ""))


def who_text(item: dict) -> str:
    """出した人を「名前（@ユーザー名）」の文字で。"""
    return user_label(item.get("name"), item.get("handle"), item.get("uid"))


def profile_button(uid: int, label: str = "👤 プロフィールを開く（DM）") -> discord.ui.Button:
    """押すと相手のプロフィールが開く → そこから DM できる（リンクのボタンなので、ボットが止まっていても開ける）。"""
    return discord.ui.Button(label=label, style=discord.ButtonStyle.link, url=profile_url(uid))


def profile_view(uid: int, label: str = "👤 プロフィールを開く（DM）") -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(profile_button(uid, label))
    return v


def listing_content(item: dict) -> str:
    """埋め込みの上の本文。メンションは本文なら名前で出やすく、タップでプロフィールが開く（通知は飛ばさない）。"""
    verb = "さんの「買いたい」" if item.get("kind") == "buy" else "さんの出品"
    return f"<@{item['uid']}> {verb}"


def listing_embed(item: dict, seller_name: str = "") -> discord.Embed:
    buy = item.get("kind") == "buy"
    e = discord.Embed(title=("🔎 買いたい：" if buy else "🛍️ ") + item["title"], color=COLOR_WANTED if buy else COLOR_MARKET,
                      description=item.get("desc") or "（説明なし）")
    e.add_field(name="💴 予算" if buy else "💴 値段", value=item.get("price") or "要相談")
    e.add_field(name="🙋 出した人" if buy else "🙋 出品者", value=who_text(item))
    if item.get("contact"):
        e.add_field(name="📩 連絡方法", value=item["contact"], inline=False)
    e.set_footer(text="連絡は「👤 プロフィールを開く」→ メッセージ から。取引は本人どうしの自己責任です（TN SHOP は関わりません）")
    return e


# ---------------------------------------------------------------- パネルと入力フォーム
class IntroModal(discord.ui.Modal, title="🙋 自己紹介"):
    name = discord.ui.TextInput(label="呼び方", max_length=60)
    games = discord.ui.TextInput(label="好きなゲーム（任意）", required=False, max_length=200, placeholder="例：にゃんこ大戦争・ツムツム")
    word = discord.ui.TextInput(label="ひとこと", style=discord.TextStyle.paragraph, max_length=900)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.community_intro(interaction, str(self.name.value), str(self.games.value or ""), str(self.word.value))


class ListingModal(discord.ui.Modal, title="🛍️ 出品する"):
    item = discord.ui.TextInput(label="商品名", max_length=60)
    price = discord.ui.TextInput(label="値段", max_length=30, placeholder="例：500円・要相談")
    desc = discord.ui.TextInput(label="説明", style=discord.TextStyle.paragraph, max_length=800, required=False)
    contact = discord.ui.TextInput(label="連絡方法（任意）", required=False, max_length=80, placeholder="例：DM ください")

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.market_post(interaction, str(self.item.value), str(self.price.value), str(self.desc.value or ""),
                                             str(self.contact.value or ""))


class WantedModal(discord.ui.Modal, title="🔎 欲しいものを出す"):
    item = discord.ui.TextInput(label="欲しいもの", max_length=60)
    price = discord.ui.TextInput(label="予算", max_length=30, placeholder="例：1000円まで・要相談")
    desc = discord.ui.TextInput(label="説明", style=discord.TextStyle.paragraph, max_length=800, required=False)
    contact = discord.ui.TextInput(label="連絡方法（任意）", required=False, max_length=80, placeholder="例：DM ください")

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.market_post(interaction, str(self.item.value), str(self.price.value), str(self.desc.value or ""),
                                             str(self.contact.value or ""), kind="buy")


class WantedPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🔎 欲しいものを出す", style=discord.ButtonStyle.primary, custom_id="cm:want")
    async def want(self, interaction: discord.Interaction, _b):
        if interaction.client.is_blocked(interaction.user.id):
            return await interaction.response.send_message("現在ご利用いただけません。", ephemeral=True)
        await interaction.response.send_modal(WantedModal())


class IntroPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🙋 自己紹介を書く", style=discord.ButtonStyle.success, custom_id="cm:intro")
    async def write(self, interaction: discord.Interaction, _b):
        if interaction.client.is_blocked(interaction.user.id):
            return await interaction.response.send_message("現在ご利用いただけません。", ephemeral=True)
        await interaction.response.send_modal(IntroModal())


class MarketPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🛍️ 出品する", style=discord.ButtonStyle.primary, custom_id="cm:sell")
    async def sell(self, interaction: discord.Interaction, _b):
        if interaction.client.is_blocked(interaction.user.id):
            return await interaction.response.send_message("現在ご利用いただけません。", ephemeral=True)
        await interaction.response.send_modal(ListingModal())


class ListingButton(discord.ui.DynamicItem[discord.ui.Button], template=r"mk:(?P<act>del|rep):(?P<lid>mk[A-Za-z0-9]{6,20})"):
    """出品の「🗑 取り下げ」「🚩 通報」。出品の番号をボタンに持つので、再起動の後でも押せる。"""

    def __init__(self, act: str, lid: str):
        self.act, self.lid = act, lid
        super().__init__(discord.ui.Button(label="🗑 取り下げ" if act == "del" else "🚩 通報",
                                           style=discord.ButtonStyle.secondary if act == "del" else discord.ButtonStyle.danger,
                                           custom_id=f"mk:{act}:{lid}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], match["lid"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.market_action(interaction, self.act, self.lid)


def profile_url(uid: int) -> str:
    return f"https://discord.com/users/{int(uid)}"


def listing_view(lid: str, uid: int | None = None) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    if uid:
        v.add_item(profile_button(uid))
    v.add_item(ListingButton("del", lid))
    v.add_item(ListingButton("rep", lid))
    return v
