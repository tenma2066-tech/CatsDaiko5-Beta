"""📣 相互宣伝（カテゴリ「━━━ 📣 相互宣伝 ━━━」の3つのパネル）。

- 🤝 相互宣伝（kind "promo_mutual"）：ほかのサーバーの人が「申し込む」→ サーバー名・招待リンク・紹介文 → オーナーが承認すると、
  このチャンネルにその宣伝を載せ、申し込んだ人に「お返しに TN SHOP の宣伝を貼ってください」と DM（こちらの宣伝文と招待リンク付き）。
- 💰 有料宣伝（kind "promo_paid"）：同じ入力 → お店の注文（種類 "promo"）→ PayPay/Kyash で支払い → オーナーが内容を確認して載せる。
  載せないとき（詐欺・規約違反の宣伝など）は、本人に「見送り・返金はチケットから」と伝える（返金はオーナーが手で）。
- 📩 宣伝のお問い合わせ（kind "promo_ticket"）：件名・内容 → ふつうのチケット（件名の前に「📣 宣伝：」）。
- 宣伝の中身はオーナーが承認するまで載せない（怪しいリンク・規約違反の宣伝を勝手に載せないため）。
- データは PAYPAY_DATA_DIR の discord_free_promo.json（権限600）。招待リンクの URL はコード・ドキュメントに書かない
  （こちらの招待リンクは実行時にボットが作る・相手のものは入力から）。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time

import discord

from discord_free import community

PRICE_DEFAULT = 500          # 有料宣伝の値段（設定 promo_price で変えられる）
PRICE_MAX = 50000
UNPAID_KEEP = 86400          # 払わなかった申し込みを覚えておく長さ
KEEP = 300                   # 覚えておく申し込みの数（古いものから忘れる）
COLOR_MUTUAL = 0x5865F2
COLOR_PAID = 0xF1C40F
DENIED = "この操作は管理者だけができます。"
KINDS = ("promo_mutual", "promo_paid", "promo_ticket")
CATEGORY_NAME = "━━━ 📣 相互宣伝 ━━━"
CHANNELS = (("promo_mutual", "🤝｜相互宣伝"), ("promo_paid", "💰｜有料宣伝"), ("promo_ticket", "📩｜宣伝のお問い合わせ"))
_HOSTS = ("discord" + ".gg", "discord" + ".com/invite")   # 相手の招待リンクの形（URL そのものは書かない）


def invite_ok(url: str) -> bool:
    """Discord の招待リンクの形か（https のみ・ほかのサイトへのリンクは受け付けない）。"""
    m = re.fullmatch(r"https://([a-z.]+(?:/invite)?)/([A-Za-z0-9-]{2,32})/?", str(url or "").strip())
    return bool(m and m.group(1) in _HOSTS)


def check_fields(server: str, invite: str, text: str, members: str = "") -> str:
    if not str(server or "").strip():
        return "サーバー名を入れてください。"
    if not invite_ok(invite):
        return "招待リンクは Discord の招待リンク（https://discord.gg/… の形）を入れてください。"
    if len(str(text or "").strip()) < 10:
        return "紹介文をもう少し書いてください（10文字以上）。"
    if any(community.has_link(x) for x in (server, text, members)):   # 招待リンク欄のほかにリンクを書かせない（偽装リンクよけ）
        return "サーバー名・紹介文・人数にリンク（URL）は書けません。宣伝したいサーバーは、招待リンクの欄にだけ入れてください。"
    return ""


def price(settings) -> int:
    try:
        p = int(settings.get("promo_price") or PRICE_DEFAULT)
    except (TypeError, ValueError):
        p = PRICE_DEFAULT
    return max(1, min(PRICE_MAX, p))


class Store:
    """申し込み。id → {id, kind(mutual|paid), uid, server, invite, text, members, state, order, ts, posted}。
    state：mutual は pending → approved/rejected、paid は unpaid → pending（入金）→ approved/rejected。"""

    def __init__(self, path: str | None):
        self.path = path
        self._lock = threading.RLock()
        self._d: dict = {}
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    self._d = {k: v for k, v in raw.items() if isinstance(v, dict)}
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

    def _gc(self, now: float) -> None:
        for k in [k for k, a in self._d.items() if a.get("state") == "unpaid" and now - float(a.get("ts") or 0) > UNPAID_KEEP]:
            self._d.pop(k, None)
        if len(self._d) > KEEP:   # あふれたら、まず未払い（払われるか消える）から古い順に捨てる。入金済み・掲載済みは残す
            over = len(self._d) - KEEP
            unpaid = sorted((k for k, a in self._d.items() if a.get("state") == "unpaid"),
                            key=lambda k: float(self._d[k].get("ts") or 0))
            for k in unpaid[:over]:
                self._d.pop(k, None)
            over = len(self._d) - KEEP
            if over > 0:
                for k, _a in sorted(self._d.items(), key=lambda kv: float(kv[1].get("ts") or 0))[:over]:
                    self._d.pop(k, None)

    def unpaid_count(self, uid: int) -> int:
        with self._lock:
            return sum(1 for a in self._d.values() if a.get("uid") == int(uid) and a.get("state") == "unpaid")

    def add(self, kind: str, uid: int, server: str, invite: str, text: str, members: str = "", name: str = "",
            handle: str = "") -> str:
        now = time.time()
        with self._lock:
            self._gc(now)
            pid = "pr" + secrets.token_urlsafe(9).replace("-", "x").replace("_", "y")
            self._d[pid] = {"id": pid, "kind": kind, "uid": int(uid), "server": str(server).strip()[:60],
                            "invite": str(invite).strip()[:120], "text": str(text).strip()[:900],
                            "members": str(members or "").strip()[:20],
                            "state": "unpaid" if kind == "paid" else "pending", "order": "", "ts": now, "posted": "",
                            "name": str(name or "").strip()[:40], "handle": str(handle or "").strip()[:40]}
            self._save()
            return pid

    def get(self, pid: str) -> dict | None:
        with self._lock:
            a = self._d.get(str(pid))
            return dict(a) if a else None

    def update(self, pid: str, **kw) -> dict | None:
        with self._lock:
            a = self._d.get(str(pid))
            if a is None:
                return None
            a.update(kw)
            self._save()
            return dict(a)

    def take(self, pid: str, frm: str, to: str) -> dict | None:
        """state が frm のときだけ to に変える（同時に2回押しても1回だけ通す）。変えられなければ None。"""
        with self._lock:
            a = self._d.get(str(pid))
            if a is None or a.get("state") != frm:
                return None
            a["state"] = to
            self._save()
            return dict(a)

    def posted(self) -> list[dict]:
        """掲載済み（書き直しに使う）。"""
        with self._lock:
            return [dict(a) for a in self._d.values() if a.get("state") == "approved" and a.get("posted")]

    def pending(self) -> list[dict]:
        with self._lock:
            return sorted((dict(a) for a in self._d.values() if a.get("state") == "pending"), key=lambda a: a["ts"])


# ---------------------------------------------------------------- 文と埋め込み
def mutual_text() -> str:
    return ("## 🤝 相互宣伝 受付中！\n"
            "おたがいのサーバーで宣伝し合いませんか？\n"
            "> ① 下の「🤝 相互宣伝を申し込む」から、サーバー名・招待リンク・紹介文を送る\n"
            "> ② 管理者が確認して、このチャンネルにあなたのサーバーを掲載 📌\n"
            "> ③ お返しに、あなたのサーバーで TN SHOP を宣伝してください（宣伝文は DM でお送りします）\n"
            "-# 内容によっては掲載をお断りすることがあります（規約違反・詐欺の疑いなど）。")


def paid_text(yen: int) -> str:
    return ("## 💰 有料宣伝\n"
            f"TN SHOP であなたのサーバーを宣伝します！ **1回 {yen:,}円**\n"
            "> ① 下の「💰 有料で宣伝する」から内容を送る\n"
            "> ② PayPay・Kyash で支払う\n"
            "> ③ 管理者が内容を確認して、このチャンネルに掲載 📌\n"
            "-# 掲載できない内容（規約違反・詐欺の疑いなど）のときはお知らせします。返金は「📩 宣伝のお問い合わせ」からどうぞ。")


def ticket_text() -> str:
    return ("## 📩 宣伝のお問い合わせ\n"
            "相互宣伝・有料宣伝について、聞きたいこと・相談したいことはこちら！\n"
            "> 下の「📩 宣伝について問い合わせる」を押すと、あなたと管理者だけが見られるチャンネル（チケット）ができます。")


def ad_embed(a: dict) -> discord.Embed:
    paid = a.get("kind") == "paid"
    e = discord.Embed(title=("💰 " if paid else "🤝 ") + str(a.get("server") or "サーバー")[:200],
                      description=str(a.get("text") or "")[:3500], color=COLOR_PAID if paid else COLOR_MUTUAL)
    e.add_field(name="🔗 参加はこちら", value=str(a.get("invite") or ""), inline=False)
    if a.get("members"):
        e.add_field(name="👥 人数", value=str(a["members"])[:20])
    e.add_field(name=WHO, value=who(a))
    e.set_footer(text="有料宣伝" if paid else "相互宣伝")
    return e


WHO = "📣 申し込んだ人"


def who(a: dict) -> str:
    return community.user_label(a.get("name"), a.get("handle"), a.get("uid"))


def ad_content(a: dict) -> str:
    return f"<@{int(a['uid'])}> さんの" + ("有料宣伝" if a.get("kind") == "paid" else "相互宣伝")


def ad_view(a: dict) -> discord.ui.View:
    return community.profile_view(int(a["uid"]), "👤 申し込んだ人のプロフィール")


def posted_ids(url: str) -> tuple[int, int] | None:
    """掲載した場所（jump_url）から (チャンネル, メッセージ) の ID。"""
    m = re.search(r"/channels/\d+/(\d+)/(\d+)", str(url or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def review_text(a: dict, yen: int | None = None) -> str:
    kind = "💰 有料宣伝（入金済み）" if a.get("kind") == "paid" else "🤝 相互宣伝"
    paid = f"・金額：{yen:,}円\n" if yen else ""
    return (f"📣 **{kind}の申し込み**（{who(a)}・<@{a['uid']}>）\n"
            f"・サーバー：{a.get('server')}\n・招待リンク：<{a.get('invite')}>\n" + paid
            + f"・紹介文：\n> " + str(a.get("text") or "").replace("\n", "\n> ")[:900]
            + "\n載せてよければ「✅ 掲載する」、だめなら「❌ 見送る」。")


def our_ad(invite_url: str) -> str:
    """相互宣伝のお返しに貼ってもらう、TN SHOP の宣伝文（招待リンクは実行時に作ったもの）。"""
    return ("🐾 **TN SHOP** 🐾\n"
            "にゃんこ・ツムツム・ぷにぷに・プロスピA の **代行ショップ**\n\n"
            "⚡ 24時間・全自動で対応\n📲 進み具合を DM でお知らせ\n💳 PayPay・Kyash で払える\n"
            "🎰 TNくじ・💬 AI相談・🎫 チケットもあり\n🤝 友だち招待で **2人とも10%引き**\n\n"
            f"👇 参加はこちら\n{invite_url}")


# ---------------------------------------------------------------- パネルと入力フォーム
class PromoModal(discord.ui.Modal):
    server = discord.ui.TextInput(label="サーバー名", max_length=60)
    invite = discord.ui.TextInput(label="招待リンク（https://discord.gg/…）", max_length=120)
    text = discord.ui.TextInput(label="紹介文", style=discord.TextStyle.paragraph, max_length=900)
    members = discord.ui.TextInput(label="人数（任意）", required=False, max_length=20)

    def __init__(self, kind: str):
        super().__init__(title="💰 有料宣伝の申し込み" if kind == "paid" else "🤝 相互宣伝の申し込み")
        self.kind = kind

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.promo_apply(interaction, self.kind, str(self.server.value), str(self.invite.value),
                                             str(self.text.value), str(self.members.value or ""))


class PromoTicketModal(discord.ui.Modal, title="📩 宣伝のお問い合わせ"):
    subject = discord.ui.TextInput(label="件名", max_length=80, placeholder="例：相互宣伝について")
    body = discord.ui.TextInput(label="内容", style=discord.TextStyle.paragraph, max_length=1500)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.ticket_create(interaction, "📣 宣伝：" + str(self.subject.value), str(self.body.value))


class MutualPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🤝 相互宣伝を申し込む", style=discord.ButtonStyle.primary, custom_id="promo:mutual")
    async def apply(self, interaction: discord.Interaction, _b):
        if interaction.client.is_blocked(interaction.user.id):
            return await interaction.response.send_message("現在ご利用いただけません。", ephemeral=True)
        await interaction.response.send_modal(PromoModal("mutual"))


class PaidPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="💰 有料で宣伝する", style=discord.ButtonStyle.success, custom_id="promo:paid")
    async def apply(self, interaction: discord.Interaction, _b):
        if interaction.client.is_blocked(interaction.user.id):
            return await interaction.response.send_message("現在ご利用いただけません。", ephemeral=True)
        await interaction.response.send_modal(PromoModal("paid"))


class PromoTicketPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="📩 宣伝について問い合わせる", style=discord.ButtonStyle.secondary, custom_id="promo:ticket")
    async def ask(self, interaction: discord.Interaction, _b):
        if interaction.client.is_blocked(interaction.user.id):
            return await interaction.response.send_message("現在ご利用いただけません。", ephemeral=True)
        await interaction.response.send_modal(PromoTicketModal())


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button], template=r"promo:(?P<act>ok|ng):(?P<pid>pr[A-Za-z0-9]{6,20})"):
    """オーナーが申し込みを「掲載する／見送る」。申し込みの番号をボタンに持つので、再起動の後でも押せる（DM からも）。"""

    def __init__(self, act: str, pid: str):
        self.act, self.pid = act, pid
        ok = act == "ok"
        super().__init__(discord.ui.Button(label="✅ 掲載する" if ok else "❌ 見送る",
                                           style=discord.ButtonStyle.success if ok else discord.ButtonStyle.danger,
                                           custom_id=f"promo:{act}:{pid}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], match["pid"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.promo_review(interaction, self.act, self.pid)


def review_view(pid: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(ReviewButton("ok", pid))
    v.add_item(ReviewButton("ng", pid))
    return v
