"""無料代行の Discord ボット（お店の本体の中で動く。DISCORD_FREE_MODE=1 かつ DISCORD_SHOP_TOKEN があるとき）。

- ゲームごとにチャンネルを分ける：各チャンネルで `/free-setup game:<nyanko|tsum|puni>`（管理者だけ）→ そのゲームのパネルを置く。
- 専用スレッドは作らない。注文のやり取り（メニュー選択・入力・結果）は、すべて本人にしか見えないメッセージ（エフェメラル）で行う。
- お金：合計100円以内なら1人1日1回だけ無料（0円で実行）。超える注文・2回目以降は Kyash 支払い（第2段で接続。それまでは「準備中」）。
- 進み具合・結果は、本人が「🔄 状況を見る」ボタンを押して確認する（スレッドが無いので、押して引き出す形）。
- 管理者パネル：`/free-admin`（管理者だけ）→ 実行中の一覧・今日の無料利用・無料のリセット・公開チャンネルの書き込み禁止。
- お問い合わせ：`/ticket-setup`（管理者だけ）→ 「🎫 チケットを作成」で、本人と管理者だけが見える専用チャンネルを作る（support.py）。
- 利用規約：各パネルの「📜 利用規約」で、押した人にだけ全文を出す（terms.py）。
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import io
import json
import logging
import os
import secrets
import threading
import time

import discord
from discord import app_commands

import puni_service
import tsum_service
import admin_ops
from discord_free import admin, adminai, aichat, community, core, guide, invite, xpromo, kuji, mypage, ops, psp as psp_mod, psp2 as psp2_mod, boku as boku_mod, phanpara as phanpara_mod, machealth, maclink, promo, qa, records, recruit, shell, subadmin, support, terms, vend, vpslink, watch
from discord_shop.bot import load_config

log = logging.getLogger("discord_free")

VIEW_TIMEOUT = 900
PROGRESS_POLL = 5          # ジョブの進み具合を何秒おきに見るか（裏で見張って変化を DM）
PROGRESS_WATCH_MAX = 3600  # 見張りを続ける最大の秒数（保険。実行自体は止めない）
DENIED = "この操作は管理者だけができます。"
BLOCKED_MSG = "現在ご利用いただけません。ご不明な点は「🎫 チケット」から管理者にお問い合わせください。"
PAID_SOON = "💳 この注文は **{amount:,}円** です。お支払いは**準備中**です（もうすぐ対応します）。"


def _options(keys, label_of, limit=25, price_of=None):
    """プルダウンの選択肢。price_of があれば、各メニューの下に値段を小さく出す（2026-12-07）。"""
    out = []
    for k in list(keys)[:limit]:
        desc = (price_of(k) or "")[:100] if price_of else ""
        out.append(discord.SelectOption(label=str(label_of(k))[:100], value=str(k)[:100], description=desc or None))
    return out


# ================================================================ パネル（置きっぱなし・ゲームごと）
def panel_text(game: str, kyash_ready: bool) -> str:
    """パネルの文章（ここを直せば、再起動のたびに置いてある全パネルがこの文章になる）。"""
    if admin_ops.paused_shop(game):
        return (f"## {core.GAME_LABELS[game]}｜代行\n"
                "# ⏸ ただいま受付を一時停止しています\n"
                + (admin_ops.paused_message() or "再開までお待ちください。再開したら、このパネルでお知らせします。"))
    head = "・それを超える注文・2回目以降は" if core.FREE_MAX > 0 else "・ご注文は"
    paid = (f"{head} **{core.pay_label()} でお支払い**"
            + (f"（PayPay は {core.PAYPAY_MIN:,}円以上）" if core.PAYPAY_ON and core.PAYPAY_MIN > 0 else "") if kyash_ready
            else f"{head}有料（お支払いは準備中）")
    free = (f"・**{core.free_rule()}**（日本時間0時に戻ります）\n" if core.FREE_MAX > 0 else "")   # 無料をやめたら、無料の行は出さない
    return (f"## {core.GAME_LABELS[game]}｜代行\n"
            "「🎮 注文する」→ **あなたにしか見えない画面**でメニューを選ぶ → お支払い → 自動で実行します。\n"
            + free +
            f"{paid}\n"
            "・進み具合は「🔄 自分の状況」、クーポン・購入履歴は「👤 マイページ」\n"
            + (risk_text(game) + "\n" if game in ("tsum", "puni") else "") +
            "-# 引継ぎコードやパスワードは、あなたにしか見えない形でやり取りします。持っているクーポンは、支払い画面の「🎟 クーポンを使う」で選べます。\n"
            "-# 注文した時点で「📜 利用規約」に同意したものとみなします。")


# ================================================================ お問い合わせ（AI がすぐ答える）
QA_PANEL_TEXT = ("## 💬 お問い合わせ\n"
                 "「💬 質問する」を押して質問を書くと、**AI がすぐにお答えします**（あなたにしか見えません）。\n"
                 "・使い方・料金・クーポン・支払い・進み具合など、なんでもどうぞ\n"
                 "・返金や不具合など、人の確認が必要なときは「🎫 人に相談（チケット）」から管理者に直接どうぞ\n"
                 "⚠️ 引継ぎコード・暗証番号・パスワードは書かないでください")


class QAPanel(discord.ui.View):
    """お問い合わせパネル（置く用・常駐用で共通。押したときの処理を必ず持たせる）。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="💬 質問する", style=discord.ButtonStyle.primary, custom_id="free:qa:ask")
    async def ask(self, interaction: discord.Interaction, _b):
        await interaction.response.send_modal(QuestionModal())

    @discord.ui.button(label="🎫 人に相談（チケット）", style=discord.ButtonStyle.secondary, custom_id="free:qa:ticket")
    async def ticket(self, interaction: discord.Interaction, _b):
        await interaction.client.ticket_begin(interaction)


class QuestionModal(discord.ui.Modal, title="お問い合わせ"):
    question = discord.ui.TextInput(label="質問（300文字まで）", style=discord.TextStyle.paragraph, max_length=300)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.qa_ask(interaction, str(self.question.value))


def qa_followup_view() -> discord.ui.View:
    v = discord.ui.View(timeout=1800)
    a = discord.ui.Button(label="💬 続けて質問", style=discord.ButtonStyle.primary)

    async def ask(ia: discord.Interaction):
        await ia.response.send_modal(QuestionModal())
    a.callback = ask
    t = discord.ui.Button(label="🎫 人に相談（チケット）", style=discord.ButtonStyle.secondary)

    async def ticket(ia: discord.Interaction):
        await ia.client.ticket_begin(ia)
    t.callback = ticket
    v.add_item(a)
    v.add_item(t)
    return v


# ================================================================ 代行実績・感想
class RecordPanel(discord.ui.View):
    """実績パネルのボタン：最新20件／部門ごとの感想（押した人にだけ表示）。"""

    def __init__(self):
        super().__init__(timeout=None)
        for shop, label in (("", "📜 もっと見る"), *records.LABELS.items()):
            b = discord.ui.Button(label=label, style=discord.ButtonStyle.primary if not shop else discord.ButtonStyle.secondary,
                                  custom_id="free:record:" + (shop or "more"))
            b.callback = self._mk(shop or None)
            self.add_item(b)

    @staticmethod
    def _mk(shop):
        async def cb(interaction: discord.Interaction):
            await interaction.client.show_records(interaction, shop)
        return cb


RECORD_COLOR = 0xF5B301


def _review_field(e: discord.Embed, r: dict, limit: int) -> None:
    text = r["text"] if len(r["text"]) <= limit else r["text"][:limit] + "…"
    e.add_field(name=f"{records.stars(r['stars'])}　{records.LABELS.get(r['shop'], '')}",
                value=f"「{text}」\n🕒 {r['when']}", inline=False)


def record_embed() -> discord.Embed:
    """実績パネル（チャンネルに置くもの）。平均を大きく・★ごとの棒グラフ・部門別・最近の感想5件。"""
    st = records.summary()
    e = discord.Embed(title="⭐ 代行実績", color=RECORD_COLOR)
    if not st["count"]:
        e.description = "まだ評価はありません。ご利用いただいた方の感想がここに載ります。"
        return e
    e.description = (f"**{records.stars(round(st['average']))}　{st['average']} / 5.0**\n"
                     f"**評価 {st['count']:,}件**\n"
                     f"```\n{records.bars(st['dist'])}\n```")
    per = "\n".join(f"{label}　**{st['per'][k]['count']:,}件**" + (f"（★{st['per'][k]['average']}）" if st['per'][k]['count'] else "")
                     for k, label in records.LABELS.items())
    e.add_field(name="部門ごと", value=per, inline=False)
    # 感想は1件ずつ、このパネルの下に新しく投稿する（2026-12-06〜 record_post_embed）。パネルは合計だけ。
    e.add_field(name="\u200b", value="**🗨️ 新しい感想は、このチャンネルに1件ずつ投稿されます ⬇️**", inline=False)
    e.set_footer(text="「📜 もっと見る」で最新20件・部門のボタンで部門ごとの感想を表示します。感想はご利用いただいた方に書いていただいたものです。")
    return e


RECORD_POST_COLORS = {5: 0xF5B301, 4: 0xF7C948, 3: 0x9AA5B1, 2: 0x7B8794, 1: 0x616E7C}


HOME_WHERE = "🏬 TN SHOP（本店）"


def record_post_embed(r: dict, m: dict, st: dict | None = None, where: str = "") -> discord.Embed:
    """実績チャンネルに1件ずつ投稿する感想。いちばん上に大きく星・だれが・いつ・何を頼んだか・感想。
    where：どのサーバーで買われたか（2026-12-09・本店か、VEGA Pro の提携サーバーの名前）。"""
    e = discord.Embed(color=RECORD_POST_COLORS.get(r["stars"], RECORD_COLOR))
    e.set_author(name=f"🏆 新しい実績｜{records.LABELS.get(r['shop'], '')}")
    text = r["text"] if len(r["text"]) <= 900 else r["text"][:900] + "…"
    e.description = f"# {records.stars(r['stars'])}\n**{r['stars']} / 5**\n\n>>> {text}"
    e.add_field(name="👤 ご依頼者", value=(m.get("name") or records.ANON)[:100], inline=True)
    e.add_field(name="🕒 日時", value=r["when"], inline=True)
    e.add_field(name="🛒 ご依頼内容", value=(m.get("item") or records.LABELS.get(r["shop"], "—"))[:200], inline=False)
    if where:
        e.add_field(name="🏪 ご購入のサーバー", value=where[:100], inline=False)
    if st and st.get("count"):
        e.set_footer(text=f"TN SHOP 代行実績　累計 {st['count']:,}件・平均 ★{st['average']}")
    return e


def record_list_embed(shop: str | None = None, limit: int = 20) -> discord.Embed:
    """押した人にだけ出す一覧（最新20件。部門で絞れる）。"""
    label = records.LABELS.get(shop, "") if shop else "すべて"
    st = records.summary()
    head = st["per"][shop] if shop else st
    e = discord.Embed(title=f"⭐ 最近の感想（{label}）", color=RECORD_COLOR,
                      description=(f"{records.stars(round(head['average']))} **{head['average']}**（{head['count']:,}件）"
                                   if head["count"] else "まだ評価はありません。"))
    for r in records.recent(limit, shop):
        _review_field(e, r, 150)
    return e


class ReviewModal(discord.ui.Modal, title="感想を書く"):
    star = discord.ui.TextInput(label="星（1〜5。5がいちばん良い）", min_length=1, max_length=1)
    body = discord.ui.TextInput(label="感想（20文字以上・Discordの名前と注文の内容も実績に載ります）"[:45],
                                style=discord.TextStyle.paragraph, max_length=400)
    # 「匿名」の欄は 2026-12-07 にやめた（オーナーの依頼：実績は必ず名前つき）

    def __init__(self, key: str, shop: str, reveal: str | None = None, lookup: bool = False):
        super().__init__()
        self.key, self.shop, self.reveal = key, shop, reveal   # reveal：書き終わったら渡す結果（感想が必須のとき）
        self.lookup = lookup                                   # True：結果は送信のときに注文から探して渡す

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.review_submit(interaction, self.key, self.shop, str(self.star.value), str(self.body.value),
                                               self.reveal, lookup=self.lookup)


_SHOP_CODE = {"nyanko": "n", "tsum": "t", "puni": "p", "ai": "a", "psp": "b", "vend": "v", "boku": "k"}
_CODE_SHOP = {v: k for k, v in _SHOP_CODE.items()}


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button], template=r"rv:(?P<m>[mn]):(?P<s>[ntpabvk]):(?P<id>[^:]{1,80})"):
    """感想ボタン。注文の番号をボタン自体に持たせるので、Bot の再起動や時間がたった後でも押せる
    （以前は1時間・再起動で無効になり「感想の欄が出ない」と言われた）。結果の文は持たせず、送信のときに注文から探す。"""

    def __init__(self, key: str, shop: str, must: bool, label: str = "⭐ 感想を書く"):
        self.key, self.shop, self.must = key, shop, must
        super().__init__(discord.ui.Button(
            label=label, style=discord.ButtonStyle.success if must else discord.ButtonStyle.secondary,
            custom_id=f"rv:{'m' if must else 'n'}:{_SHOP_CODE.get(shop, 'n')}:{key.removeprefix('dc:')}"))

    @property
    def label(self) -> str | None:
        return self.item.label

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls("dc:" + match["id"], _CODE_SHOP[match["s"]], match["m"] == "m", label=item.label or "⭐ 感想を書く")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ReviewModal(self.key, self.shop, lookup=self.must))


def review_button(key: str, shop: str, reveal: str | None = None, label: str = "⭐ 感想を書く") -> discord.ui.Item:
    """reveal があれば「書いたら結果を渡す」ボタン。結果は送信のときに注文から探し直す（ボタンには持たせない）。"""
    return ReviewButton(key, shop, must=bool(reveal), label=label)


REVIEW_GATE_DAYS = 30   # これより前に完了した注文は、感想がなくても次の注文を止めない
REVIEW_FIRST = ("✅ 完了しました！\n"
                "結果（引継ぎコードなど）は、**星と感想（20文字以上）**を書くと表示されます。"
                "感想は代行実績に載ります（Discordの名前・注文の内容も載ります）。")


AI_REVIEW_FIRST = ("✅ お支払いを確認しました。\n"
                   "AIチャットの回数は、**星と感想（20文字以上）**を書くと追加されます。"
                   "感想は実績に載ります（Discordの名前・注文の内容も載ります）。")


def ai_review_view(order_ids: list[str]) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    for oid in order_ids[:5]:
        v.add_item(review_button("dc:" + oid, "ai", reveal="1", label="⭐ 感想を書いて回数を受け取る"))
    return v


# ================================================================ 購入パネル（チケット・支援BOX・ソースコード）
BUY_ITEMS = (("once", "🎫 1回チケット"), ("period", "📅 期間チケット"), ("support", "💝 支援BOX"), ("source", "📦 ソースコード"))


def buy_text(A) -> str:
    from pricing import SUPPORT_COUPON_PCT, SUPPORT_MAX, SUPPORT_MIN, TICKET_MAX_DAYS, TICKET_ONCE_DAYS, ticket_period_price
    P = A.PRICES
    return (f"## 🛒 チケット・支援の購入（{core.pay_label()} でお支払い）\n"
            f"・🎫 **1回チケット**：{P['ticket_once']:,}円（どのメニューでも1回0円・{TICKET_ONCE_DAYS}日有効）\n"
            f"・📅 **期間チケット**：1日 {ticket_period_price(1):,}円〜（{TICKET_MAX_DAYS}日まで）・無制限 {ticket_period_price(0):,}円"
            "（期間中は何度でも0円）\n"
            f"・💝 **支援BOX**：{SUPPORT_MIN:,}円〜{SUPPORT_MAX:,}円（お礼に{SUPPORT_COUPON_PCT}%引きクーポン）\n"
            f"・📦 **ソースコード**：{P['source_code']:,}円（この仕組み一式の zip）\n"
            "-# 買ったクーポンは、あなたにしか見えない形でお渡しします。各ゲームの支払い画面の「🎟 クーポンを使う」で選べます（「👤 マイページ」でも見られます）。")


class BuyPanel(discord.ui.View):
    """購入パネル（置く用・常駐用で共通。押したときの処理を必ず持たせる）。"""

    def __init__(self):
        super().__init__(timeout=None)
        for key, label in BUY_ITEMS:
            b = discord.ui.Button(label=label, style=discord.ButtonStyle.primary if key != "source" else discord.ButtonStyle.secondary,
                                  custom_id=f"free:buy:{key}")
            b.callback = self._mk(key)
            self.add_item(b)
        self.add_item(mypage_button())

    @staticmethod
    def _mk(key):
        async def cb(interaction: discord.Interaction):
            await interaction.client.buy(interaction, key)
        return cb


class DaysModal(discord.ui.Modal, title="期間チケット"):
    days = discord.ui.TextInput(label="日数（1〜30。0なら無制限）", max_length=2)

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.days.value).strip()
        if not raw.isdigit():
            return await interaction.response.send_message("⚠️ 日数は数字で入れてください。", ephemeral=True)
        await interaction.client.buy_create(interaction, "period", int(raw))


class AmountModal(discord.ui.Modal, title="支援BOX"):
    amount = discord.ui.TextInput(label="金額（円）", max_length=6)

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.amount.value).strip().replace(",", "")
        if not raw.isdigit():
            return await interaction.response.send_message("⚠️ 金額は数字で入れてください。", ephemeral=True)
        await interaction.client.buy_create(interaction, "support", int(raw))


# ================================================================ 🤖 AIに相談（くわしくは aichat.py）
class AIPanel(discord.ui.View):
    """AIチャットのパネル（置く用・常駐用で共通）。"""

    def __init__(self):
        super().__init__(timeout=None)
        for cid, label, style in (("ai:buy", "🛒 回数を買う", discord.ButtonStyle.primary),
                                  ("ai:talk", "💬 話す", discord.ButtonStyle.success),
                                  ("ai:left", "📊 残り回数", discord.ButtonStyle.secondary)):
            b = discord.ui.Button(label=label, style=style, custom_id=cid)
            b.callback = self._mk(cid)
            self.add_item(b)
        self.add_item(mypage_button())

    @staticmethod
    def _mk(cid):
        async def cb(interaction: discord.Interaction):
            bot = interaction.client
            await {"ai:buy": bot.ai_buy, "ai:talk": bot.ai_talk, "ai:left": bot.ai_left}[cid](interaction)
        return cb


def psp_cred_button(ref: str) -> discord.ui.Button:
    """管理者だけ：預かった引き継ぎ情報を、本人にしか見えない形で出す。"""
    b = discord.ui.Button(label="🔑 引き継ぎ情報を見る", style=discord.ButtonStyle.danger, custom_id=f"psp:cred:{ref}")

    async def cb(ia: discord.Interaction):
        if ia.user.id not in ia.client.cfg.owners:
            return await ia.response.send_message(DENIED, ephemeral=True)
        c = await asyncio.to_thread(ia.client.psp_creds.get, ref)
        if not c:
            return await ia.response.send_message("情報が見つかりません（代行が終わって消したか、期限切れ）。", ephemeral=True)
        await ia.response.send_message(
            f"🔑 **引き継ぎ情報**（あなたにしか見えません）\n"
            f"商品：{psp_mod.product_label(c.get('product',''), int(c.get('laps') or 0))}\n"
            f"引き継ぎコード：`{c.get('trans_cd','')}`\nパスワード：`{c.get('password','')}`\n"
            "-# 代行が終わったら、管理パネルから「✅ 完了にする」で情報を消してください。", ephemeral=True)
    b.callback = cb
    return b


def mypage_button(row: int | None = None) -> discord.ui.Button:
    """「👤 マイページ」（どのパネルでも共通の custom_id。注文・クーポン・AI の残り・招待・チケットを1画面で）。"""
    b = discord.ui.Button(label="👤 マイページ", style=discord.ButtonStyle.secondary, custom_id="free:mypage", row=row)

    async def cb(ia: discord.Interaction):
        await ia.client.show_mypage(ia)
    b.callback = cb
    return b


def history_button() -> discord.ui.Button:
    """「🧾 購入履歴」（購入・AI・くじのパネルで共通の custom_id）。"""
    b = discord.ui.Button(label="🧾 購入履歴", style=discord.ButtonStyle.secondary, custom_id="free:history")

    async def cb(ia: discord.Interaction):
        await ia.client.show_history(ia)
    b.callback = cb
    return b


class PspMenuSelect(discord.ui.Select):
    """周回メニューのプルダウン。用語に説明を付けて選びやすく（元は6個のボタンだった）。"""

    def __init__(self):
        options = [discord.SelectOption(label=psp_mod.menu_option(key)[0][:100],
                                        description=psp_mod.menu_option(key)[1][:100], value=key)
                   for key in psp_mod.MENU_ORDER]
        super().__init__(placeholder="▶️ 周回メニューを選ぶ…", min_values=1, max_values=1,
                         options=options, custom_id="psp:menu")

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.psp_buy(interaction, self.values[0])


class PspPanel(discord.ui.View):
    """🎌 プロスピ代行のパネル（置く用・常駐用で共通）。周回メニュー（プルダウン）→ 引き継ぎ情報のモーダル。"""

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(PspMenuSelect())
        acct = discord.ui.Button(label="🎁 初期アカウント（リセマラ）", style=discord.ButtonStyle.success,
                                 custom_id="psp:acct", row=1)
        acct.callback = self._acct
        self.add_item(acct)
        self.add_item(mypage_button(row=1))

    @staticmethod
    async def _acct(interaction: discord.Interaction):
        await interaction.client.psp_acct_buy(interaction)


class PspModal(discord.ui.Modal):
    """引き継ぎコード・パスワード（＋カスタムは周回数）。中身は暗号化して預かる。"""

    def __init__(self, bot: "FreeBot", product: str, prefill: dict | None = None):
        super().__init__(title=f"プロスピ代行：{psp_mod.PRODUCTS[product][0][:30]}")
        self.bot, self.product = bot, product
        pre = prefill or {}   # 「✏️ 入れ直す」では前の入力を入れておく
        self.trans_cd = discord.ui.TextInput(label="引き継ぎコード（英数字8文字）", min_length=8, max_length=8,
                                             default=pre.get("trans_cd") or None)
        self.password = discord.ui.TextInput(label="引き継ぎパスワード", max_length=64, default=pre.get("password") or None)
        self.add_item(self.trans_cd)
        self.add_item(self.password)
        self.laps = None
        if psp_mod.PRODUCTS[product][4]:   # カスタム
            self.laps = discord.ui.TextInput(label="周回数（10〜100・10周ごと）", max_length=3, default=pre.get("laps") or "10")
            self.add_item(self.laps)

    async def on_submit(self, interaction: discord.Interaction):
        laps = 0
        if self.laps is not None:
            raw = str(self.laps.value).strip()
            if not raw.isdigit():
                return await interaction.response.send_message("⚠️ 周回数は数字で入れてください。", ephemeral=True)
            laps = int(raw)
        code, pw, bot, product = str(self.trans_cd.value).strip(), str(self.password.value), self.bot, self.product
        rows = [("引き継ぎコード", code, False), ("引き継ぎパスワード", pw, True)] + ([("周回数", str(laps), False)] if self.laps is not None else [])

        async def go(ia):
            await bot.psp_create(ia, product, code, pw, laps)
        await check_inputs(interaction, "psp", rows, go,
                           lambda: PspModal(bot, product, {"trans_cd": code, "password": pw, "laps": str(laps) if laps else ""}))


def psp2_cred_button(ref: str) -> discord.ui.Button:
    """管理者だけ：預かった引き継ぎ情報（プロスピ新エンジン版）を、本人にしか見えない形で出す。"""
    b = discord.ui.Button(label="🔑 引き継ぎ情報を見る", style=discord.ButtonStyle.danger, custom_id=f"psp2:cred:{ref}")

    async def cb(ia: discord.Interaction):
        if ia.user.id not in ia.client.cfg.owners:
            return await ia.response.send_message(DENIED, ephemeral=True)
        c = await asyncio.to_thread(ia.client.psp2_creds.get, ref)
        if not c:
            return await ia.response.send_message("情報が見つかりません（代行が終わって消したか、期限切れ）。", ephemeral=True)
        lines = [f"🔑 **引き継ぎ情報**（あなたにしか見えません）",
                 f"メニュー：{psp2_mod.menu_label(c.get('menu', ''))}"]
        if c.get("menu") == "stone":
            lines.append(f"目標エナジー：{psp2_mod.target_energy_of(c)}")
        if c.get("menu") == "trial":
            budget = psp2_mod.energy_budget_of(c)
            used = int(((c.get("progress") or {}).get("energy_used")) or 0)
            lines.append(f"系統：{psp2_mod.trial_group_label(psp2_mod.trial_group_of(c))}"
                         f"／エナジー予算：{budget}（{psp2_mod.trial_tier_text(budget)}）"
                         f"／使用済み：{used}")
        if c.get("trans_cd"):
            lines.append(f"引き継ぎコード：`{c.get('trans_cd', '')}`\nパスワード：`{c.get('password', '')}`")
        oc = c.get("outcome") or {}
        if oc.get("trans_cd"):
            lines.append(f"作成した垢の引き継ぎコード：`{oc.get('trans_cd', '')}`\nパスワード：`{oc.get('trans_password', '')}`")
        await ia.response.send_message("\n".join(lines), ephemeral=True)
    b.callback = cb
    return b


class Psp2MenuSelect(discord.ui.Select):
    """プロスピ（新）のメニューのプルダウン（1件につき1メニュー）。"""

    def __init__(self):
        options = [discord.SelectOption(label=psp2_mod.menu_option(key)[0][:100],
                                        description=psp2_mod.menu_option(key)[1][:100], value=key)
                   for key in psp2_mod.MENU_ORDER]
        super().__init__(placeholder="▶️ メニューを選ぶ…", min_values=1, max_values=1,
                         options=options, custom_id="psp2:menu")

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.psp2_buy(interaction, self.values[0])


class Psp2Panel(discord.ui.View):
    """🎌 プロスピ代行（新エンジン版）のパネル。メニュー（プルダウン）→ 周回は引き継ぎ情報のモーダル、
    石垢は目標エナジーのモーダル、アカウント作成はそのまま注文へ。"""

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(Psp2MenuSelect())
        self.add_item(mypage_button(row=1))


class Psp2Modal(discord.ui.Modal):
    """お預かり型メニュー（Vロード周回・試練アイテム周回）の引き継ぎコード・パスワード。
    中身は暗号化して預かる。"""

    def __init__(self, bot: "FreeBot", prefill: dict | None = None, menu: str = "vroad"):
        super().__init__(title=f"プロスピ代行（新）：{psp2_mod.MENUS.get(menu, psp2_mod.MENUS['vroad'])[1]}")
        self.bot = bot
        self.menu = menu
        pre = prefill or {}
        self.trans_cd = discord.ui.TextInput(label="引き継ぎコード（英数字8文字）", min_length=8, max_length=8,
                                             default=pre.get("trans_cd") or None)
        self.password = discord.ui.TextInput(label="引き継ぎパスワード", max_length=64, default=pre.get("password") or None)
        self.add_item(self.trans_cd)
        self.add_item(self.password)
        self.energy_budget = None
        self.trial_group = None
        if menu == "trial":
            # エナジー予算指定型：使ってよいエナジー上限（目安：100で約200アイテム分）。
            # 料金は予算ティア（50/100/200/375/750）へ切り上げ。系統も選べる（モーダルは5項目まで）。
            self.energy_budget = discord.ui.TextInput(
                label="エナジー予算（10〜1000・空欄100・料金はティア切り上げ）", required=False, max_length=4,
                placeholder="100", default=pre.get("energy_budget") or None)
            self.add_item(self.energy_budget)
            self.trial_group = discord.ui.TextInput(
                label="系統（空欄=全部／剛力・俊敏・技巧・心・印）", required=False, max_length=4,
                placeholder="全部", default=pre.get("trial_group") or None)
            self.add_item(self.trial_group)

    async def on_submit(self, interaction: discord.Interaction):
        code, pw, bot, menu = str(self.trans_cd.value).strip(), str(self.password.value), self.bot, self.menu
        rows = [("引き継ぎコード", code, False), ("引き継ぎパスワード", pw, True)]
        budget = None
        group = None
        raw_budget = ""
        raw_group = ""
        if menu == "trial":
            raw_budget = str(self.energy_budget.value or "") if self.energy_budget else ""
            budget, err = psp2_mod.parse_trial_energy_budget(raw_budget)
            if err:   # 範囲外・数字でないものは、注文を作らずに理由を返す
                return await interaction.response.send_message(f"⚠️ {err}", ephemeral=True)
            raw_group = str(self.trial_group.value or "") if self.trial_group else ""
            group, err = psp2_mod.parse_trial_group(raw_group)
            if err:
                return await interaction.response.send_message(f"⚠️ {err}", ephemeral=True)
            price, _tiers = psp2_mod.trial_price_for_budget(budget)
            price_text = f"・料金 {price:,}円" if price > 0 else "・料金は未設定のため注文できません"
            rows.append(("エナジー予算", f"{budget:,}（{psp2_mod.trial_tier_text(budget)}{price_text}。"
                                         "この範囲だけスタミナ回復に使います）", False))
            rows.append(("系統", f"{psp2_mod.trial_group_label(group)}"
                                 + ("（全15種）" if group == "all" else "（3種だけ集めます）"), False))
            rows.append(("前提", "試練大開放が有効なアカウントだけ開始できます（チケットは代行では使いません）", False))

        async def go(ia):
            await bot.psp2_create(ia, menu, code, pw, energy_budget=budget, trial_group=group)
        await check_inputs(interaction, "psp", rows, go,
                           lambda: Psp2Modal(bot, {"trans_cd": code, "password": pw,
                                                   "energy_budget": raw_budget,
                                                   "trial_group": raw_group}, menu))


class Psp2StoneModal(discord.ui.Modal):
    """石垢作成の目標エナジー（1000〜5000・空欄なら既定5000）。目標は預かりレコードに保存する。"""

    def __init__(self, bot: "FreeBot", prefill: dict | None = None):
        super().__init__(title="プロスピ代行（新）：石垢作成")
        self.bot = bot
        pre = prefill or {}
        self.target = discord.ui.TextInput(label="目標エナジー（1000〜5000・空欄なら5000）", required=False,
                                           max_length=5, placeholder="5000",
                                           default=pre.get("target") or None)
        self.add_item(self.target)

    async def on_submit(self, interaction: discord.Interaction):
        raw, bot = str(self.target.value or ""), self.bot
        value, err = psp2_mod.parse_stone_target(raw)
        if err:   # 範囲外・数字でないものは、注文を作らずに理由を返す
            return await interaction.response.send_message(f"⚠️ {err}", ephemeral=True)
        rows = [("目標エナジー", f"{value:,}", False)]

        async def go(ia):
            await bot.psp2_create(ia, "stone", "", "", value)
        await check_inputs(interaction, "psp", rows, go,
                           lambda: Psp2StoneModal(bot, {"target": raw}))



# ================================================================ 🌀 ファンパレ代行（くわしくは phanpara.py）
def phanpara_cred_button(ref: str) -> discord.ui.Button:
    """管理者だけ：預かった連携情報（ファンパレ）を、本人にしか見えない形で出す。"""
    b = discord.ui.Button(label="🔑 連携情報を見る", style=discord.ButtonStyle.danger, custom_id=f"phanpara:cred:{ref}")

    async def cb(ia: discord.Interaction):
        if ia.user.id not in ia.client.cfg.owners:
            return await ia.response.send_message(DENIED, ephemeral=True)
        c = await asyncio.to_thread(ia.client.phanpara_creds.get, ref)
        if not c:
            return await ia.response.send_message("情報が見つかりません（代行が終わって消したか、期限切れ）。", ephemeral=True)
        lines = ["🔑 **連携情報**（あなたにしか見えません）",
                 f"メニュー：{phanpara_mod.menu_label(c.get('menu', ''))}"]
        prog = c.get("progress") or {}
        if prog:
            lines.append(f"経過：実行済み={bool(prog.get('executed') or prog.get('registered'))}"
                         f"／廻珠消費={int(prog.get('currency_spent') or 0):,}"
                         + (f"／残高={int(prog['balance']):,}" if prog.get("balance") is not None else ""))
        if c.get("transfer_id"):
            lines.append(f"データ連携ID：`{c.get('transfer_id', '')}`\nパスワード：`{c.get('password', '')}`")
        oc = c.get("outcome") or {}
        if oc.get("return_transfer_id"):
            lines.append(f"返却用データ連携ID：`{oc.get('return_transfer_id', '')}`\nパスワード：`{oc.get('return_password', '')}`")
        await ia.response.send_message("\n".join(lines), ephemeral=True)
    b.callback = cb
    return b


class PhanparaMenuSelect(discord.ui.Select):
    """ファンパレのメニューのプルダウン（1件につき1メニュー）。"""

    def __init__(self):
        options = [discord.SelectOption(label=phanpara_mod.menu_option(key)[0][:100],
                                        description=phanpara_mod.menu_option(key)[1][:100], value=key)
                   for key in phanpara_mod.MENU_ORDER]
        super().__init__(placeholder="▶️ メニューを選ぶ…", min_values=1, max_values=1,
                         options=options, custom_id="phanpara:menu")

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.phanpara_buy(interaction, self.values[0])


class PhanparaPanel(discord.ui.View):
    """🌀 ファンパレ代行のパネル。メニュー（プルダウン）→ お預かり型は連携情報のモーダル、
    石垢は在庫一覧から選ぶ。"""

    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(PhanparaMenuSelect())
        self.add_item(mypage_button(row=1))


class PhanparaModal(discord.ui.Modal):
    """お預かり型メニューのデータ連携ID・パスワード。中身は暗号化して預かる。"""

    def __init__(self, bot: "FreeBot", prefill: dict | None = None, menu: str = "full"):
        super().__init__(title=f"ファンパレ代行：{phanpara_mod.MENUS.get(menu, phanpara_mod.MENUS['full'])[1]}")
        self.bot = bot
        self.menu = menu
        pre = prefill or {}
        self.transfer_id = discord.ui.TextInput(
            label="データ連携ID（ゲーム内の「データ連携」で発行）", max_length=32,
            default=pre.get("transfer_id") or None)
        self.password = discord.ui.TextInput(
            label="データ連携パスワード", max_length=64, default=pre.get("password") or None)
        self.add_item(self.transfer_id)
        self.add_item(self.password)

    async def on_submit(self, interaction: discord.Interaction):
        tid = str(self.transfer_id.value).strip()
        pw, bot, menu = str(self.password.value), self.bot, self.menu
        rows = [("データ連携ID", tid, False), ("データ連携パスワード", pw, True)]
        if menu == "bosses":
            rows.append(("注意", "強敵邂逅は挑戦ストック（週+4・上限20）の範囲内での実行です。残りは翌週以降の再注文になる場合があります", False))
        if menu == "tower":
            rows.append(("前提", "夢幻廻楼が解放済みのアカウント向けです（未解放の場合はストーリー全クリア／フルセットをご利用ください）", False))

        async def go(ia):
            await bot.phanpara_create(ia, menu, tid, pw)
        await check_inputs(interaction, "phanpara", rows, go,
                           lambda: PhanparaModal(bot, {"transfer_id": tid, "password": pw}, menu))


# ================================================================ 👹 ボク殺3代行（くわしくは boku.py）
class BokuMenuSelect(discord.ui.Select):
    """代行メニューのプルダウン（複数選択）。値段は料金の設定から出す。"""

    def __init__(self):
        options = [discord.SelectOption(label=boku_mod.menu_option(key)[0][:100],
                                        description=boku_mod.menu_option(key)[1][:100], value=key)
                   for key in boku_mod.MENU_ORDER]
        super().__init__(placeholder="▶️ メニューを選ぶ（複数OK）…", min_values=1, max_values=len(boku_mod.MENU_ORDER),
                         options=options, custom_id="boku:menu")

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.boku_kind(interaction, list(self.values))


class BokuPanel(discord.ui.View):
    """👹 ボク殺3代行のパネル（置く用・常駐用で共通）。「🎮 注文する」→ メニュー選択へ。"""

    def __init__(self):
        super().__init__(timeout=None)
        start = discord.ui.Button(label="🎮 注文する", style=discord.ButtonStyle.success, custom_id="boku:start", row=0)
        start.callback = self._start
        self.add_item(start)
        self.add_item(mypage_button(row=1))

    @staticmethod
    async def _start(interaction: discord.Interaction):
        await interaction.client.boku_begin(interaction)


class BokuMenuView(discord.ui.View):
    """メニュー選択（本人だけ・押して引き出す形）。"""

    def __init__(self):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.add_item(BokuMenuSelect())


class BokuKindView(discord.ui.View):
    """アカウントの種類（既存＝ID・パスワードを入れる／新規作成）。"""

    def __init__(self, bot: "FreeBot", menus: list):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.menus = bot, menus
        b1 = discord.ui.Button(label="🔑 既存アカウントで", style=discord.ButtonStyle.primary)
        b1.callback = self._existing
        self.add_item(b1)
        if boku_mod.NEW_OPEN:   # 2026-12-08 新規作成は調整中（boku.NEW_OPEN）
            b2 = discord.ui.Button(label="🆕 新規アカウントで", style=discord.ButtonStyle.success)
            b2.callback = self._new
            self.add_item(b2)

    async def _existing(self, interaction: discord.Interaction):
        await interaction.response.send_modal(BokuModal(self.bot, self.menus))

    async def _new(self, interaction: discord.Interaction):
        await self.bot.boku_create(interaction, self.menus, "new", "", "")


class BokuModal(discord.ui.Modal):
    """既存アカウントのユーザーID・パスワード。中身は暗号化して預かる。"""

    def __init__(self, bot: "FreeBot", menus: list, prefill: dict | None = None):
        super().__init__(title="ボク殺3：引き継ぎ情報")
        self.bot, self.menus = bot, menus
        pre = prefill or {}
        self.user_id = discord.ui.TextInput(label="ユーザーID（9桁の数字）", min_length=9, max_length=9,
                                            default=pre.get("user_id") or None)
        self.password = discord.ui.TextInput(label="パスワード（8文字）", min_length=8, max_length=8,
                                             default=pre.get("password") or None)
        self.add_item(self.user_id)
        self.add_item(self.password)

    async def on_submit(self, interaction: discord.Interaction):
        uid_s, pw, bot, menus = str(self.user_id.value).strip(), str(self.password.value), self.bot, self.menus
        rows = [("ユーザーID", uid_s, False), ("パスワード", pw, True)]

        async def go(ia):
            await bot.boku_create(ia, menus, "existing", uid_s, pw)
        await check_inputs(interaction, "boku", rows, go,
                           lambda: BokuModal(bot, menus, {"user_id": uid_s, "password": pw}))


def boku_cred_text(c: dict) -> str:
    """管理者だけ：預かった引き継ぎ情報・結果の文。"""
    lines = [f"種類：{boku_mod.KIND_LABELS.get(c.get('kind'), '')}／メニュー：{boku_mod.menus_label(c.get('menus') or [])}"]
    if c.get("kind") == "existing":
        lines.append(f"ユーザーID：`{c.get('user_id', '')}`\nパスワード：`{c.get('password', '')}`")
    o = c.get("outcome")
    if o:
        lines.append("結果：" + ("完了" if o.get("ok") else f"失敗（{o.get('status', '')}）")
                     + (f"\n新しいID：`{o.get('user_id', '')}`\n新しいパスワード：`{o.get('password', '')}`"
                        if o.get("ok") and c.get("kind") == "new" else ""))
    return "🔑 **ボク殺3の引き継ぎ情報**（あなたにしか見えません）\n" + "\n".join(lines)


def boku_cred_button(ref: str) -> discord.ui.Button:
    """管理者だけ：預かった引き継ぎ情報を、本人にしか見えない形で出す。"""
    b = discord.ui.Button(label="🔑 引き継ぎ情報を見る", style=discord.ButtonStyle.danger, custom_id=f"boku:cred:{ref}")

    async def cb(ia: discord.Interaction):
        if ia.user.id not in ia.client.cfg.owners:
            return await ia.response.send_message(DENIED, ephemeral=True)
        c = await asyncio.to_thread(ia.client.boku_creds.get, ref)
        if not c:
            return await ia.response.send_message("情報が見つかりません（終わって消したか、期限切れ）。", ephemeral=True)
        await ia.response.send_message(boku_cred_text(c), ephemeral=True)
    b.callback = cb
    return b


def boku_owner_view(bot: "FreeBot", ref: str, cred: dict) -> discord.ui.View:
    """管理者への作業待ちの見せ方：引き継ぎ情報ボタン＋（手作業のとき）完了・結果登録のボタン。"""
    v = discord.ui.View(timeout=None)
    v.add_item(boku_cred_button(ref))
    if not cred.get("outcome"):
        if cred.get("kind") == "new":
            reg = discord.ui.Button(label="📝 結果を登録（新規のID・パスワード）", style=discord.ButtonStyle.success)

            async def reg_cb(ia: discord.Interaction):
                if ia.user.id not in ia.client.cfg.owners:
                    return await ia.response.send_message(DENIED, ephemeral=True)
                await ia.response.send_modal(BokuResultModal(bot, ref))
            reg.callback = reg_cb
            v.add_item(reg)
        else:
            done = discord.ui.Button(label="✅ 完了にする（お客さんへDM）", style=discord.ButtonStyle.success)

            async def done_cb(ia: discord.Interaction):
                if ia.user.id not in ia.client.cfg.owners:
                    return await ia.response.send_message(DENIED, ephemeral=True)
                await bot.boku_manual_done(ia, ref)
            done.callback = done_cb
            v.add_item(done)
    return v


class BokuResultModal(discord.ui.Modal, title="ボク殺3：新規アカウントの結果を登録"):
    """手作業で作った新規アカウントのID・パスワードを登録する（管理者だけ）。登録するとお客さんへ、感想ゲート経由で渡る。"""
    new_id = discord.ui.TextInput(label="新しいユーザーID（9桁の数字）", min_length=9, max_length=9)
    new_pw = discord.ui.TextInput(label="新しいパスワード（8文字）", min_length=8, max_length=8)

    def __init__(self, bot: "FreeBot", ref: str):
        super().__init__()
        self.bot, self.ref = bot, ref

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id not in self.bot.cfg.owners:
            return await interaction.response.send_message(DENIED, ephemeral=True)
        uid_s, pw = str(self.new_id.value).strip(), str(self.new_pw.value).strip()
        if not boku_mod.USER_ID_RE.match(uid_s) or not boku_mod.PASSWORD_RE.match(pw):
            return await interaction.response.send_message("⚠️ ユーザーIDは9桁の数字、パスワードは8文字で入れてください。", ephemeral=True)
        await self.bot.boku_register_result(interaction, self.ref, uid_s, pw)


class KujiPanel(discord.ui.View):
    """🎰 TNくじのパネル（置く用・常駐用で共通）。"""

    def __init__(self):
        super().__init__(timeout=None)
        b = discord.ui.Button(label=f"🎰 くじを引く（{kuji.PRICE}円）", style=discord.ButtonStyle.success, custom_id="kuji:draw")
        b.callback = self._draw
        self.add_item(b)
        self.add_item(mypage_button())

    @staticmethod
    async def _draw(interaction: discord.Interaction):
        await interaction.client.kuji_buy(interaction)


class AIBuyView(discord.ui.View):
    """① AIの種類 → ② 会話の回数（1〜10）→ ③ ファイルの数（0〜5）→ 支払いへ。選ぶたびに金額を書き直す。"""

    def __init__(self, bot: "FreeBot", left_turns: int, left_files: int):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.plan, self.turns, self.files = bot, None, None, 0
        self.left_turns, self.left_files = left_turns, left_files
        p = discord.ui.Select(placeholder="① AIのレベルを選ぶ", options=[
            discord.SelectOption(label=f"{lv}レベル（{name}）", value=k, description=f"1回 {unit}円")
            for k, (_m, name, lv, unit) in aichat.PLANS.items()])
        p.callback = self._pick("plan", p)
        self.add_item(p)
        t = discord.ui.Select(placeholder=f"② 会話の回数（きょうはあと{left_turns}回まで）", options=[
            discord.SelectOption(label=f"{n}回", value=str(n)) for n in range(1, left_turns + 1)])
        t.callback = self._pick("turns", t)
        self.add_item(t)
        if left_files > 0:
            f = discord.ui.Select(placeholder=f"③ 添付するファイルの数（1個{aichat.FILE_PRICE}円・なしでもOK）", options=[
                discord.SelectOption(label="ファイルなし" if n == 0 else f"{n}個", value=str(n)) for n in range(0, left_files + 1)])
            f.callback = self._pick("files", f)
            self.add_item(f)
        go = discord.ui.Button(label="💳 支払いへ", style=discord.ButtonStyle.success, row=4)
        go.callback = self._go
        self.add_item(go)

    def text(self) -> str:
        rows = ["🛒 **AIチャットの回数を買う**（あなたにしか見えません）",
                f"① レベル：{aichat.plan_label(self.plan) if self.plan else '（未選択）'}",
                f"② 会話：{f'{self.turns}回' if self.turns else '（未選択）'}",
                f"③ ファイル：{self.files}個"]
        if self.plan and self.turns:
            rows.append(f"**合計：{aichat.price(self.plan, self.turns, self.files):,}円**")
        rows.append(f"-# 1人1日 会話{aichat.DAY_TURNS}回・ファイル{aichat.DAY_FILES}個まで。ファイルは、あとで会話の中で添付すると1個ずつ使います。")
        return "\n".join(rows)

    def _pick(self, key, sel):
        async def cb(interaction: discord.Interaction):
            v = sel.values[0] if sel.values else None
            if key == "plan":
                self.plan = v
            elif key == "turns":
                self.turns = int(v) if v else None
            else:
                self.files = int(v or 0)
            await interaction.response.edit_message(content=self.text(), view=self)
        return cb

    async def _go(self, interaction: discord.Interaction):
        if not self.plan or not self.turns:
            return await interaction.response.send_message("① レベルと ② 回数を選んでください。", ephemeral=True)
        await self.bot.ai_buy_create(interaction, self.plan, self.turns, self.files)


class AIWriteModal(discord.ui.Modal, title="AIに送る"):
    body = discord.ui.TextInput(label="AIへのメッセージ", style=discord.TextStyle.paragraph, max_length=aichat.TEXT_IN_MAX)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.send_message(f"📝 {interaction.user.mention}：\n{str(self.body.value)[:1800]}",
                                                allowed_mentions=discord.AllowedMentions.none())
        await interaction.client.ai_answer(interaction.channel, interaction.user.id, str(self.body.value), [])


class AIThreadView(discord.ui.View):
    """スレッドの最初に出す操作（再起動後も押せる）。"""

    def __init__(self):
        super().__init__(timeout=None)
        sel = discord.ui.Select(custom_id="ai:t:plan", placeholder="🔀 AIのレベルを切り替える", options=[
            discord.SelectOption(label=f"{lv}レベル（{name}）", value=k) for k, (_m, name, lv, _u) in aichat.PLANS.items()])
        sel.callback = self._plan(sel)
        self.add_item(sel)
        for cid, label, style in (("ai:t:write", "✏️ 文章で送る", discord.ButtonStyle.primary),
                                  ("ai:t:left", "📊 残り回数", discord.ButtonStyle.secondary),
                                  ("ai:t:reset", "🧹 話をリセット", discord.ButtonStyle.secondary),
                                  ("ai:t:end", "🗑 スレッドを閉じる", discord.ButtonStyle.danger)):
            b = discord.ui.Button(label=label, style=style, custom_id=cid)
            b.callback = self._mk(cid)
            self.add_item(b)

    @staticmethod
    def _mine(interaction: discord.Interaction) -> dict | None:
        t = interaction.client.ai_store.thread(interaction.channel_id)
        if t and (t["uid"] == interaction.user.id or interaction.user.id in interaction.client.cfg.owners):
            return t
        return None

    def _plan(self, sel):
        async def cb(interaction: discord.Interaction):
            t = self._mine(interaction)
            if not t:
                return await interaction.response.send_message("このスレッドの持ち主だけが使えます。", ephemeral=True)
            plan = sel.values[0]
            interaction.client.ai_store.set_plan(interaction.channel_id, plan)
            turns, _f = interaction.client.ai_store.left(t["uid"])
            await interaction.response.send_message(
                f"🔀 これからは **{aichat.plan_label(plan)}** で答えます（残り {turns.get(plan, 0)}回）。", ephemeral=True)
        return cb

    def _mk(self, cid):
        async def cb(interaction: discord.Interaction):
            bot = interaction.client
            t = self._mine(interaction)
            if not t:
                return await interaction.response.send_message("このスレッドの持ち主だけが使えます。", ephemeral=True)
            if cid == "ai:t:write":
                return await interaction.response.send_modal(AIWriteModal())
            if cid == "ai:t:left":
                return await bot.ai_left(interaction, t["uid"])
            if cid == "ai:t:reset":
                bot.ai_store.reset(interaction.channel_id)
                return await interaction.response.send_message("🧹 これまでの話を忘れました。新しい話題からどうぞ（回数は使いません）。")
            bot.ai_store.close_thread(interaction.channel_id)
            await interaction.response.send_message("🗑 スレッドを閉じます（残り回数はそのまま）。5秒後に削除します。")
            await asyncio.sleep(5)
            try:
                await interaction.channel.delete()
            except discord.HTTPException:
                log.exception("free: ai thread delete failed")
        return cb


class _PanelBase(discord.ui.View):
    """パネルのボタン。押したときの処理を必ず持たせる。
    ※ 送信・編集に使ったビューは、そのメッセージ専用として常駐ビューより優先される。処理の無いボタンを付けると
      押しても何も起きず「応答しませんでした」になる（2026-11-29 の不具合）。"""

    def __init__(self, games):
        super().__init__(timeout=None)
        for game in games:
            b = discord.ui.Button(label="🎮 注文する", style=discord.ButtonStyle.primary, custom_id=f"free:start:{game}")
            b.callback = self._mk_start(game)
            self.add_item(b)
        s = discord.ui.Button(label="🔄 自分の状況", style=discord.ButtonStyle.secondary, custom_id="free:mystatus")
        s.callback = self._mystatus
        self.add_item(s)
        self.add_item(mypage_button())
        t = discord.ui.Button(label="📜 利用規約", style=discord.ButtonStyle.secondary, custom_id="free:terms")
        t.callback = self._terms
        self.add_item(t)

    @staticmethod
    def _mk_start(game):
        async def cb(interaction: discord.Interaction):
            await interaction.client.begin(interaction, game)
        return cb

    @staticmethod
    async def _mystatus(interaction: discord.Interaction):
        await interaction.client.show_my_status(interaction)

    @staticmethod
    async def _terms(interaction: discord.Interaction):
        await interaction.client.show_terms(interaction)


def panel_view(game: str) -> discord.ui.View:
    """1つのゲームのパネル（チャンネルに置く・書き換えるときに使う）。"""
    return _PanelBase([game])


class PersistentPanel(_PanelBase):
    """再起動直後（どのメッセージのビューもまだ無いとき）に全ゲームのボタンを受ける常駐ビュー。"""

    def __init__(self):
        super().__init__(core.GAMES)


# ================================================================ 段階フロー（本人にしか見えない）
class Wizard(discord.ui.View):
    """メニュー選択のエフェメラル画面。選んだ内容はこのビューが持つ。"""

    def __init__(self, bot: "FreeBot", game: str):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.game = bot, game
        self.sel: dict[str, list[str]] = {}

    def add_select(self, key, placeholder, options, multi=True):
        sel = discord.ui.Select(placeholder=placeholder, options=options,
                                min_values=0 if multi else 1, max_values=len(options) if multi else 1)

        async def cb(interaction: discord.Interaction):
            self.sel[key] = list(sel.values)
            await interaction.response.defer()
        sel.callback = cb
        self.add_item(sel)

    def add_button(self, label, style, cb):
        b = discord.ui.Button(label=label, style=style)
        b.callback = cb
        self.add_item(b)

    def picked(self, *keys):
        out = []
        for k in keys:
            out += self.sel.get(k, [])
        return out


def build_wizard(bot: "FreeBot", game: str) -> Wizard:
    v = Wizard(bot, game)
    if game == "nyanko":
        # ①選ぶ（アイテム・キャラ/ストーリー・そのほか）→ ②アイテムの個数（決めなければMAX）・キャラ個別（任意）→ ③アカウント
        A = bot.free.A
        subs = list(A.SUBS)
        split = next((i for i, s in enumerate(subs) if "レジェンド" in s), 15)
        nyp = lambda k: core.menu_price("nyanko", k)   # noqa: E731
        v.add_select("items", "① アイテム（個数は ② で決める・決めなければMAX）", _options(A.ITEMS, str, price_of=nyp))
        v.add_select("subs1", "① キャラ・ストーリー", _options(subs[:split], str, price_of=nyp))
        v.add_select("subs2", "① レジェンド・そのほかのステージ", _options(subs[split:], str, price_of=nyp))
        v.add_select("others", "① そのほか", _options(A.OTHERS, str, price_of=nyp))
        v.chars, v.cat_settings, v.qty, v.events, v.events_pre = [], {}, {}, [], False

        async def need_pick(interaction):
            if v.picked("items", "subs1", "subs2", "others") or v.chars or v.events:
                return False
            await interaction.response.send_message("先に ① でメニューを1つ以上選んでください。", ephemeral=True)
            return True

        async def amounts(interaction):
            items = v.picked("items")
            if not items:
                return await interaction.response.send_message("① でアイテムを選ぶと、ここで個数を決められます。", ephemeral=True)
            await interaction.response.send_modal(QtyModal(v, items[:5], items[5:]))

        async def pick_cats(interaction):
            await interaction.response.send_modal(CatModal(v))

        async def pick_events(interaction):
            p = EventPicker(v)
            await interaction.response.send_message(p.text()[:1990], view=p, ephemeral=True)

        async def next_step(interaction):
            if await need_pick(interaction):
                return
            v.qty = {k: n for k, n in v.qty.items() if k in v.picked("items")}   # 選ぶのをやめたアイテムの個数は捨てる
            text = core.nyanko_summary(v.picked("items"), v.qty, v.picked("subs1", "subs2"), v.picked("others"), v.chars, v.events)
            await interaction.response.send_message(f"**③ アカウントを選んでください**\n{text}", ephemeral=True,
                                                    view=NyankoAccountView(v))

        v.add_button("② 個数を決める", discord.ButtonStyle.primary, amounts)
        v.add_button("② キャラを個別に", discord.ButtonStyle.secondary, pick_cats)
        v.add_button("② イベステを選ぶ", discord.ButtonStyle.secondary, pick_events)
        v.add_button("▶️ 次へ（アカウント）", discord.ButtonStyle.success, next_step)

    elif game == "tsum":
        v.sel["mode"] = ["line"]
        v.add_select("mode", "アカウント（既定：メールでログイン）",
                     [discord.SelectOption(label=tsum_service.MODE_LABELS[m], value=m, default=(m == "line")) for m in tsum_service.MODES], multi=False)
        v.add_select("menus", "メニュー", _options(core.TSUM_MENUS, tsum_service.menu_label, price_of=lambda k: core.menu_price("tsum", k)))

        async def go(interaction):
            menus, mode = v.picked("menus"), (v.picked("mode") or ["line"])[0]
            if not menus:
                return await interaction.response.send_message("先にメニューを1つ以上選んでください。", ephemeral=True)
            clash = core.tsum_clash(menus)
            if clash:
                return await interaction.response.send_message(f"⚠️ {clash}", ephemeral=True)
            values = core.tsum_value_menus(menus)
            if core.tsum_needs_login(mode, menus):
                return await interaction.response.send_modal(LoginModal(v, mode, values))
            if values:
                return await interaction.response.send_modal(ValueModal(v, mode, values))

            async def ok(ia):
                await bot.quote_and_confirm(ia, v, core.tsum_body(mode, menus))
            await check_inputs(interaction, "tsum", [], ok)

        v.add_button("▶️ 次へ", discord.ButtonStyle.primary, go)

    else:  # puni
        v.add_select("menus", "メニュー（アカウント作成・久垢作成は単独で1件）",
                     _options(core.PUNI_MENUS, puni_service.menu_label, price_of=lambda k: core.menu_price("puni", k)))

        async def go(interaction):
            menus = v.picked("menus")
            if not menus:
                return await interaction.response.send_message("先にメニューを1つ以上選んでください。", ephemeral=True)
            lap, err = core.puni_lap_menu(menus)
            if err:
                return await interaction.response.send_message(f"⚠️ {err}", ephemeral=True)
            if "puni_coin_gacha" in menus and puni_service.coin_gacha_open() is False:
                return await interaction.response.send_message(
                    "⚠️ いまは**開催中のまわし放題ガチャがありません**。「コインガチャ回し切り」を外して、もう一度お選びください。",
                    ephemeral=True)
            if core.puni_needs_login(menus):
                return await interaction.response.send_modal(LoginModal(v, "email", lap=lap))

            async def ok(ia):
                await bot.quote_and_confirm(ia, v, core.puni_body(menus))
            await check_inputs(interaction, "puni", [], ok)

        v.add_button("▶️ 次へ", discord.ButtonStyle.primary, go)
    return v


# ================================================================ 入力の確認・「失敗することがある」の了承（2026-12-07）
# 引き継ぎコード・パスワードの打ちまちがいで失敗する注文が多いので、送る前に本人に見せて確かめてもらう（全ゲーム）。
# ツムツム・ぷにぷに・プロスピは、IP（つながり）やアカウントの状態で失敗することがあるのを、先に了承してもらう。
TSUM_HEART_NOTE = ("❤️ ツムツムは **ハート無制限、または500個以上** をおすすめします"
                   "（ハートが足りないと、途中で止まる・失敗することがあります）。")
RISK_GAMES = {"tsum": "ツムツム", "puni": "ぷにぷに", "psp": "プロスピ", "phanpara": "ファンパレ"}
RISK_NOTE = ("⚠️ **{game}は、IP（ネットのつながり）やアカウントの状態によっては、ログイン・代行に失敗することがあります。**"
             "失敗したときは「🔄 自分の状況」か「🎫 お問い合わせ」からご相談ください。")


def risk_text(game: str) -> str:
    out = [TSUM_HEART_NOTE] if game == "tsum" else []
    if game in RISK_GAMES:
        out.append(RISK_NOTE.format(game=RISK_GAMES[game]))
    return "\n".join(out)


def input_problem(value: str) -> str:
    """打ちまちがいの多い形（全角・空白・日本語）。問題が無ければ空。"""
    v = str(value or "")
    if not v.strip():
        return "空です"
    if v != v.strip():
        return "前後に空白があります"
    if any(ch.isspace() for ch in v):
        return "途中に空白があります"
    if any(0xFF01 <= ord(ch) <= 0xFF5E or ch == "\u3000" for ch in v):
        return "全角の英数字・記号が入っています（半角で）"
    if any(ord(ch) > 0x2E80 for ch in v):
        return "日本語の文字が入っています"
    return ""


def _shown(value: str, secret: bool) -> str:
    v = str(value or "").replace("`", "ˋ")
    if not v:
        return "（空）"
    return f"||`{v}`||" if secret else f"`{v}`"


def check_text(game: str, rows) -> str:
    """rows：[(見出し, 値, 秘密か)]。秘密（パスワード）は黒く隠して、押すと見えるように。"""
    parts = []
    if rows:
        lines = [f"・{label}：{_shown(val, secret)}" for label, val, secret in rows]
        warns = [f"⚠️ {label}：{w}" for label, val, _s in rows for w in [input_problem(val)] if w]
        parts.append("🔎 **入力の確認**（あなたにしか見えません）\n" + "\n".join(lines + warns)
                     + "\n-# 打ちまちがいがあると、ログイン・引き継ぎに失敗します。パスワードは黒い部分を押すと見えます。")
    risk = risk_text(game)
    if risk:
        parts.append(risk)
    return "\n\n".join(parts)[:1990]


class CheckView(discord.ui.View):
    """「✅ 次へ」（1回だけ）と「✏️ 入れ直す」（前の入力を入れたフォームを開き直す）。"""

    def __init__(self, game: str, has_rows: bool, proceed, reopen=None):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.proceed, self.reopen, self.used = proceed, reopen, False
        risky = game in RISK_GAMES
        label = ("✅ 合っている・了承して次へ" if has_rows else "✅ 了承して次へ") if risky else "✅ 合っている（次へ）"
        ok = discord.ui.Button(label=label, style=discord.ButtonStyle.success)
        ok.callback = self._ok
        self.add_item(ok)
        if reopen is not None:
            again = discord.ui.Button(label="✏️ 入れ直す", style=discord.ButtonStyle.secondary)
            again.callback = self._again
            self.add_item(again)

    async def _ok(self, interaction: discord.Interaction):
        if self.used:   # 2回押して注文が2つできないように
            return await interaction.response.send_message("もう次へ進めています。上の画面をご確認ください。", ephemeral=True)
        self.used = True
        await self.proceed(interaction)

    async def _again(self, interaction: discord.Interaction):
        await interaction.response.send_modal(self.reopen())


async def check_inputs(interaction: discord.Interaction, game: str, rows, proceed, reopen=None) -> None:
    """入力を本人に見せて確かめる（ツムツム・ぷにぷに・プロスピは「失敗することがある」の了承も）。確かめたら proceed(押した人)。"""
    await interaction.response.send_message(check_text(game, rows), ephemeral=True,
                                            view=CheckView(game, bool(rows), proceed, reopen))


# ================================================================ にゃんこのイベステを選ぶ（2026-12-07・ウェブ版と同じ一覧）
class EventSearchModal(discord.ui.Modal, title="イベステを名前で探す"):
    q = discord.ui.TextInput(label="マップ名の一部（例：狂乱、降臨、絶、クリスマス）", max_length=30, required=False)

    def __init__(self, picker: "EventPicker"):
        super().__init__()
        self.picker = picker

    async def on_submit(self, interaction: discord.Interaction):
        self.picker.query, self.picker.page = str(self.q.value or "").strip(), 0
        await self.picker.show(interaction)


ALL_MAPS = "*all"   # 絞り込みの「すべて」（選択肢の値は1文字以上でないと Discord が画面ごと断る・2026-12-07 の不具合）


class EventPicker(discord.ui.View):
    """イベステの一覧から選ぶ（25件ずつのページ・よく使う絞り込み・名前で探す・前提はクリア済み）。選んだものは Wizard の events に入る。"""

    def __init__(self, v: "Wizard"):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.v, self.query, self.page = v, "", 0
        if not hasattr(v, "events"):
            v.events, v.events_pre = [], False
        self._build()

    def _maps(self):
        return core.event_filter(self.query)

    def _build(self):
        self.clear_items()
        maps = self._maps()
        pages = max(1, -(-len(maps) // core.EVENT_PAGE))
        self.page = max(0, min(self.page, pages - 1))
        cur = maps[self.page * core.EVENT_PAGE:(self.page + 1) * core.EVENT_PAGE]
        chosen = set(self.v.events)
        if cur:
            sel = discord.ui.Select(placeholder=f"🗺 マップを選ぶ（{self.page + 1}/{pages}ページ・このページで何件でも）",
                                    min_values=0, max_values=len(cur), row=0, options=[
                discord.SelectOption(label=(m["name"] + (f"（冠{m['stars']}）" if int(m.get("stars") or 1) > 1 else ""))[:100],
                                     value=str(m["id"]), description=core.event_option_desc(m), default=m["id"] in chosen)
                for m in cur])
            ids = [m["id"] for m in cur]

            async def picked(ia, sel=sel, ids=ids):
                keep = [i for i in self.v.events if i not in ids]          # ほかのページで選んだものは残す
                new = keep + [int(x) for x in sel.values]
                if len(new) > core.EVENT_MAX:
                    return await ia.response.send_message(f"⚠️ イベステは1回の注文で{core.EVENT_MAX}マップまでです。", ephemeral=True)
                self.v.events = new
                await self.show(ia)
            sel.callback = picked
            self.add_item(sel)
        preset = discord.ui.Select(placeholder="🔎 よく使う絞り込み", row=1, options=[
            discord.SelectOption(label="すべて（番号の順）", value=ALL_MAPS)] + [
            discord.SelectOption(label=k, value=q, default=(q == self.query and bool(q))) for k, q in core.EVENT_PRESETS.items()])

        async def filt(ia):
            self.query, self.page = ("" if preset.values[0] == ALL_MAPS else preset.values[0]), 0
            await self.show(ia)
        preset.callback = filt
        self.add_item(preset)
        for label, step, row, ok in (("◀ 前", -1, 2, self.page > 0), ("次 ▶", 1, 2, self.page < pages - 1)):
            b = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary, row=row, disabled=not ok)

            async def move(ia, step=step):
                self.page += step
                await self.show(ia)
            b.callback = move
            self.add_item(b)
        search = discord.ui.Button(label="🔍 名前で探す", style=discord.ButtonStyle.primary, row=2)

        async def ask(ia):
            await ia.response.send_modal(EventSearchModal(self))
        search.callback = ask
        self.add_item(search)
        clear = discord.ui.Button(label="🧹 選んだのを全部外す", style=discord.ButtonStyle.danger, row=2, disabled=not self.v.events)

        async def wipe(ia):
            self.v.events = []
            await self.show(ia)
        clear.callback = wipe
        self.add_item(clear)
        pre = discord.ui.Button(label=("☑" if self.v.events_pre else "☐") + " 前提のステージはクリア済み",
                                style=discord.ButtonStyle.success if self.v.events_pre else discord.ButtonStyle.secondary, row=3)

        async def toggle(ia):
            self.v.events_pre = not self.v.events_pre
            await self.show(ia)
        pre.callback = toggle
        self.add_item(pre)

    def text(self) -> str:
        n = len(self.v.events)
        maps = self._maps()
        head = (f"## 🗺 イベステ（イベントステージ）\nマップごとにクリア済みにします（1マップ {core.pricing.PRICES['other']:,}円）。"
                "「キャラ付き」はドロップするキャラも獲得済みに。\n"
                f"**選んでいるもの：{n}マップ（{n * core.pricing.PRICES['other']:,}円）**")
        if n:
            head += "\n" + "、".join(core.event_name(i) for i in self.v.events[:12]) + ("…" if n > 12 else "")
        miss = core.event_missing(self.v.events)
        if miss and not self.v.events_pre:
            names = "、".join(core.event_name(i) for i, _m in miss[:3]) + ("ほか" if len(miss) > 3 else "")
            head += (f"\n⚠️ {names} は、前のステージのクリアが必要です。いっしょに選ぶか、もうクリアしていれば「☐ 前提のステージはクリア済み」を押してください"
                     "（引継ぎコードで頼むときだけ使えます）。")
        shown = f"「{next((k for k, q in core.EVENT_PRESETS.items() if q == self.query), self.query)}」で絞り込み・" if self.query else ""
        return head + f"\n-# {shown}{len(maps)}マップ。選び終わったら、メニューの画面で「▶️ 次へ（アカウント）」を押してください。"

    async def show(self, interaction: discord.Interaction):
        self._build()
        await interaction.response.edit_message(content=self.text()[:1990], view=self)


# ================================================================ 入力フォーム
def nyanko_order(v: "Wizard", transfer: str = "", confirm: str = "") -> dict:
    return core.nyanko_body(v.picked("items"), v.picked("subs1", "subs2"), v.picked("others"), transfer, confirm,
                            ",".join(map(str, getattr(v, "chars", []))), cat_settings=getattr(v, "cat_settings", {}),
                            qty=getattr(v, "qty", {}), events=getattr(v, "events", []),
                            events_pre_done=getattr(v, "events_pre", False))


class NyankoModal(discord.ui.Modal, title="にゃんこ：引継ぎ"):
    transfer = discord.ui.TextInput(label="引継ぎコード", max_length=64)
    confirm = discord.ui.TextInput(label="暗証番号", max_length=16)

    def __init__(self, v: Wizard, transfer: str = "", confirm: str = ""):
        super().__init__()
        self.v = v
        self.transfer.default = transfer or None   # 「✏️ 入れ直す」では前の入力を入れておく
        self.confirm.default = confirm or None

    async def on_submit(self, interaction: discord.Interaction):
        v, t, c = self.v, str(self.transfer.value), str(self.confirm.value)
        body = nyanko_order(v, t, c)

        async def go(ia):
            await v.bot.quote_and_confirm(ia, v, body)
        await check_inputs(interaction, "nyanko", [("引継ぎコード", t, False), ("暗証番号", c, True)], go,
                           lambda: NyankoModal(v, t, c))


class NyankoAccountView(discord.ui.View):
    """③ アカウント：引継ぎコード（いまのデータに）か、新しいアカウント（引継ぎコードを新しく作ってお渡し）。"""

    def __init__(self, v: "Wizard"):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.v = v

    @discord.ui.button(label="🔑 引継ぎコードで（いまのデータに）", style=discord.ButtonStyle.primary)
    async def code(self, interaction: discord.Interaction, _b):
        await interaction.response.send_modal(NyankoModal(self.v))

    @discord.ui.button(label="🆕 新しいアカウントで", style=discord.ButtonStyle.secondary)
    async def new(self, interaction: discord.Interaction, _b):
        await self.v.bot.quote_and_confirm(interaction, self.v, nyanko_order(self.v))


class QtyModal(discord.ui.Modal, title="にゃんこ：アイテムの個数"):
    """選んだアイテムの個数（5つずつ）。空欄＝MAX。"""

    def __init__(self, v: "Wizard", items: list, rest: list):
        super().__init__()
        self.v, self.rest, self.boxes = v, rest, {}
        for it in items:
            lim = core.item_limit(it)
            cur = getattr(v, "qty", {}).get(it)
            box = discord.ui.TextInput(label=f"{it}（1〜{lim:,}・空欄でMAX）"[:45], required=False, max_length=10,
                                       default=str(cur) if cur is not None else None)
            self.add_item(box)
            self.boxes[it] = box

    async def on_submit(self, interaction: discord.Interaction):
        for it, box in self.boxes.items():
            raw = str(box.value or "").strip()
            if not raw:
                self.v.qty.pop(it, None)
                continue
            n, err = core.parse_value(raw, 1, core.item_limit(it))
            if err:
                return await interaction.response.send_message(f"⚠️ 「{it}」は {err}\nもう一度「② 個数を決める」から入れてください。",
                                                               ephemeral=True)
            self.v.qty[it] = n
        if self.rest:   # 6つ目から：次の5つ
            nxt = discord.ui.View(timeout=VIEW_TIMEOUT)
            b = discord.ui.Button(label=f"続き（{len(self.rest)}つ）の個数を決める", style=discord.ButtonStyle.primary)
            rest = self.rest

            async def more(ia):
                await ia.response.send_modal(QtyModal(self.v, rest[:5], rest[5:]))
            b.callback = more
            nxt.add_item(b)
            return await interaction.response.send_message("✅ ここまでの個数を覚えました。", ephemeral=True, view=nxt)
        text = core.nyanko_summary(self.v.picked("items"), self.v.qty, [], [], [])
        await interaction.response.send_message(f"✅ 個数を覚えました。\n{text}\n終わったら、メニューの画面で「▶️ 次へ（アカウント）」を押してください。",
                                                ephemeral=True)


YES = ("はい", "yes", "y", "1", "○", "true", "する", "on")


class CatModal(discord.ui.Modal, title="にゃんこ：キャラを個別に解放"):
    cats = discord.ui.TextInput(label="キャラ（名前か番号。例：タンクネコ, 1-10）", style=discord.TextStyle.paragraph, max_length=400)
    level = discord.ui.TextInput(label="レベル（任意・1〜100）", required=False, max_length=3)
    plus = discord.ui.TextInput(label="＋値（任意・0〜999）", required=False, max_length=3)
    form = discord.ui.TextInput(label="形態（任意・1〜4。4＝第4形態）", required=False, max_length=1)
    talents = discord.ui.TextInput(label="本能を全部開放する（任意・「はい」）", required=False, max_length=4)

    def __init__(self, v: Wizard):
        super().__init__()
        self.v = v

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        bot = self.v.bot
        catalog = await asyncio.to_thread(bot.free.cat_catalog)
        nums, unknown = core.resolve_cats(str(self.cats.value), catalog, bot.free.A.parse_cat_numbers)
        if unknown:
            wait = "" if catalog else "\n（キャラ名の一覧を準備中です。数秒おいてからもう一度お試しください）"
            return await interaction.followup.send("⚠️ 見つからなかったキャラ：" + "、".join(unknown[:10]) + wait, ephemeral=True)
        if not nums:
            return await interaction.followup.send("⚠️ キャラを1体以上入れてください。", ephemeral=True)
        setting: dict = {}
        for field, box, low, high in (("base_level", self.level, 1, 100), ("plus_level", self.plus, 0, 999), ("form", self.form, 1, 4)):
            raw = str(box.value or "").strip()
            if not raw:
                continue
            if not raw.isdigit() or not low <= int(raw) <= high:
                return await interaction.followup.send(f"⚠️ 「{box.label}」は {low}〜{high} の数字で入れてください。", ephemeral=True)
            setting[field] = int(raw)
        if str(self.talents.value or "").strip().lower() in YES:
            setting["talents_all"] = True
        self.v.chars = nums
        self.v.cat_settings = {n: dict(setting) for n in nums} if setting else {}
        names = {c["n"]: c.get("name") for c in catalog}
        shown = "、".join(f"{n} {names.get(n) or ''}".strip() for n in nums[:15]) + ("…" if len(nums) > 15 else "")
        how = []
        if "base_level" in setting or "plus_level" in setting:
            how.append(f"レベル{setting.get('base_level', '')}" + (f"+{setting['plus_level']}" if "plus_level" in setting else ""))
        if "form" in setting:
            how.append(f"第{setting['form']}形態")
        if setting.get("talents_all"):
            how.append("本能すべて開放")
        await interaction.followup.send(
            f"🐾 **{len(nums)}体**を選びました：{shown}\n" + (f"設定：{'・'.join(how)}\n" if how else "") +
            "次に、メニューの画面で「▶️ 次へ（アカウント）」を押してください（ほかのメニューと一緒に頼めます）。",
            ephemeral=True)


def _value_inputs(modal: discord.ui.Modal, values) -> dict:
    """数量の入力欄（メダルの枚数など）をフォームに足す。範囲はお店と同じ。最大3つ（フォームは5項目まで）。"""
    boxes = {}
    for key in list(values)[:3]:
        low, high = tsum_service.value_limits(key)
        unit = tsum_service.MENUS[key].get("unit", "")
        box = discord.ui.TextInput(label=f"{tsum_service.menu_label(key)}（{unit}数・{low:,}〜{high:,}）"[:45], max_length=15)
        modal.add_item(box)
        boxes[key] = box
    return boxes


def _read_values(boxes: dict) -> tuple[dict, str]:
    qty = {}
    for key, box in boxes.items():
        low, high = tsum_service.value_limits(key)
        n, err = core.parse_value(str(box.value), low, high)
        if err:
            return {}, f"「{tsum_service.menu_label(key)}」は {err}"
        qty[key] = n
    return qty, ""


class LoginModal(discord.ui.Modal):
    login = discord.ui.TextInput(label="ログインID", max_length=160)
    password = discord.ui.TextInput(label="パスワード", max_length=160)

    def __init__(self, v: Wizard, mode: str, values=(), lap: str | None = None, prefill: dict | None = None):
        super().__init__(title=("ツムツム" if v.game == "tsum" else "ぷにぷに") + "：ログイン")
        self.v, self.mode, self.lap, self.values = v, mode, lap, tuple(values)
        self.login.label = "引き継ぎ番号" if (v.game == "tsum" and mode == "guest") else "メールアドレス"
        self.boxes = _value_inputs(self, values) if v.game == "tsum" else {}
        pre = prefill or {}   # 「✏️ 入れ直す」では前の入力を入れておく
        self.login.default = pre.get("login") or None
        self.password.default = pre.get("password") or None
        for key, box in self.boxes.items():
            box.default = pre.get("v:" + key) or None
        if lap:   # ぷにぷにの周回：ステージIDと回数
            low, high = puni_service.value_limits(lap)
            unit = puni_service.MENUS[lap]["unit"]
            self.stage = discord.ui.TextInput(label="ステージID（7〜8桁の数字。ゲーム内・攻略サイトで調べた番号）", max_length=12)
            self.count = discord.ui.TextInput(
                label=f"{'周回する回数' if lap == 'puni_farm' else '回す時間'}（{low}〜{high}{unit}）"
                      + ("・10周ごとの料金" if lap == "puni_farm" else "・1時間ごとの料金"), max_length=4)
            self.stage.default = pre.get("stage") or None
            self.count.default = pre.get("count") or None
            self.add_item(self.stage)
            self.add_item(self.count)

    def _prefill(self) -> dict:
        pre = {"login": str(self.login.value or ""), "password": str(self.password.value or "")}
        pre.update({"v:" + k: str(b.value or "") for k, b in self.boxes.items()})
        if self.lap:
            pre.update(stage=str(self.stage.value or ""), count=str(self.count.value or ""))
        return pre

    async def on_submit(self, interaction: discord.Interaction):
        v = self.v
        if v.game == "tsum":
            qty, err = _read_values(self.boxes)
            if err:
                return await interaction.response.send_message(f"⚠️ {err}\nもう一度「▶️ 次へ」から入れてください。", ephemeral=True)
            body = core.tsum_body(self.mode, v.picked("menus"), str(self.login.value), str(self.password.value), qty)
        else:
            laps = {}
            if self.lap:
                stage, err = core.parse_stage(str(self.stage.value))
                if err:
                    return await interaction.response.send_message(f"⚠️ ステージIDは {err}\nもう一度「▶️ 次へ」から入れてください。",
                                                                   ephemeral=True)
                low, high = puni_service.value_limits(self.lap)
                n, err = core.parse_value(str(self.count.value), low, high)
                if err:
                    return await interaction.response.send_message(f"⚠️ {puni_service.menu_label(self.lap)}は {err}\n"
                                                                   "もう一度「▶️ 次へ」から入れてください。", ephemeral=True)
                laps = {self.lap: (stage, n)}
            body = core.puni_body(v.picked("menus"), str(self.login.value), str(self.password.value), laps)

        async def go(ia):
            await v.bot.quote_and_confirm(ia, v, body)
        pre = self._prefill()
        await check_inputs(interaction, v.game, [(self.login.label, pre["login"], False), ("パスワード", pre["password"], True)], go,
                           lambda: LoginModal(v, self.mode, self.values, self.lap, pre))


class ValueModal(discord.ui.Modal):
    """ログインが要らない（新しいゲストアカウント）ときの、数量だけのフォーム。"""

    def __init__(self, v: Wizard, mode: str, values):
        super().__init__(title="ツムツム：数量")
        self.v, self.mode = v, mode
        self.boxes = _value_inputs(self, values)

    async def on_submit(self, interaction: discord.Interaction):
        qty, err = _read_values(self.boxes)
        if err:
            return await interaction.response.send_message(f"⚠️ {err}\nもう一度「▶️ 次へ」から入れてください。", ephemeral=True)
        body = core.tsum_body(self.mode, self.v.picked("menus"), qty=qty)

        async def go(ia):
            await self.v.bot.quote_and_confirm(ia, self.v, body)
        await check_inputs(interaction, "tsum", [], go)   # ログインは無いが、ハートと「失敗することがある」は了承してもらう


class CaptchaModal(discord.ui.Modal, title="画像認証"):
    text = discord.ui.TextInput(label="画像に出ている文字", max_length=32)

    def __init__(self, bot: "FreeBot", job_id: str, captcha_id: str):
        super().__init__()
        self.bot, self.job_id, self.captcha_id = bot, job_id, captcha_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        err = await asyncio.to_thread(self.bot.free.send_captcha, interaction.user.id, self.job_id, self.captcha_id, str(self.text.value))
        await interaction.followup.send(err or "✅ 送りました。「🔄 状況を見る」で続きを確認してください。", ephemeral=True)


# ---- 確認（金額と、無料/支払いの判定）
class ConfirmView(discord.ui.View):
    def __init__(self, bot: "FreeBot", body: dict):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.body = bot, body

    @discord.ui.button(label="✅ 無料で実行する", style=discord.ButtonStyle.success)
    async def run(self, interaction: discord.Interaction, _b):
        await interaction.response.edit_message(content="⏳ 実行を開始しています…", view=None)
        job_id, err = await asyncio.to_thread(self.bot.free.run_free, interaction.user.id, self.body)
        if not job_id:
            return await interaction.edit_original_response(content=f"⚠️ {err}\nメニューや入力を直して、もう一度お試しください。")
        self.bot.active[interaction.user.id] = ("job", job_id)
        self.bot.free_jobs[job_id] = interaction.user.id   # 何も渡せずに終わったら、その日の1回を戻すため
        self.bot.watch_job(interaction.user.id, job_id)    # 裏で進み具合を見張って、変わるたびに DM
        await interaction.edit_original_response(content="✅ 受け付けました。進み具合は DM でお知らせします（下の「🔄 状況を見る」でも見られます）。",
                                                 view=StatusView(self.bot))

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _b):
        await interaction.response.edit_message(content="注文をやめました。", view=None)


# ---- Kyash 支払い（100円超・2回目以降）
class PayView(discord.ui.View):
    """支払い画面。body（代行の注文内容）があるときは「🎟 クーポンを使う」も出す（チケット・支援・ソースの購入には出さない）。"""

    def __init__(self, bot: "FreeBot", order: str, amount: int, body: dict | None = None):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.order, self.amount, self.body = bot, order, amount, body
        direct = is_direct(bot.free, order)
        if direct:   # ①買い切り直結：持ち主の PayPay に払う注文。Kyash（お店の口座）は出さない
            self.remove_item(self.pay)
        if direct or (bot.free.paypay_ready() and core.paypay_allowed(amount)):
            pp = discord.ui.Button(label="🟥 PayPayで支払う", style=discord.ButtonStyle.danger)
            pp.callback = self._paypay
            self.add_item(pp)
        if body is not None:
            b = discord.ui.Button(label="🎟 クーポンを使う", style=discord.ButtonStyle.primary)
            b.callback = self._coupon
            self.add_item(b)

    async def _paypay(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        link, err = await asyncio.to_thread(self.bot.free.billing_link, interaction.user.id, self.order)
        if not link:
            return await interaction.followup.send(f"⚠️ {err}\n" + ("少し待ってから、もう一度お試しください。" if is_direct(self.bot.free, self.order)
                                                                   else "Kyash でのお支払いをお試しください。"), ephemeral=True,
                                                   view=PayView(self.bot, self.order, self.amount, self.body))
        self.bot.active[interaction.user.id] = ("order", self.order)
        await interaction.followup.send(
            f"🟥 **PayPay でのお支払い（{self.amount:,}円）**\n"
            f"1. 下のリンクを開いて、PayPay で **{self.amount:,}円** を支払います。\n{link}\n"
            "2. 払い終わったら、PayPay アプリの「取引履歴」→ この支払い → **取引番号（英数字）** をコピー。\n"
            "3. 下の「✅ 払った（取引番号を入れる）」を押して貼ってください。入金を確認でき次第、始めます。\n"
            "⚠️ 同じリンクに2回払わないでください。30分以内にお願いします。",
            ephemeral=True, view=PayPayTxnView(self.bot, self.order, self.amount, self.body))

    async def _coupon(self, interaction: discord.Interaction):
        """持っているクーポンがあれば、選ぶ画面を出す（無ければ、コードを入れるフォーム）。"""
        try:
            mine = await asyncio.wait_for(asyncio.to_thread(mypage.coupons, self.bot, interaction.user.id), timeout=2.0)
        except Exception:  # noqa: BLE001  一覧を出せない・遅い（3秒以内に返事が要る）ときも、手で入れられるように
            log.exception("free: coupon list failed")
            mine = []
        if not mine:
            return await interaction.response.send_modal(CouponModal(self.bot, self.order, self.amount, self.body))
        await interaction.response.send_message(
            (f"🎟 **使うクーポンを選んでください**（いまの金額 {self.amount:,}円・1回の注文に1枚）\n" + mypage.coupons_text(mine, 24))[:1900],
            ephemeral=True, view=CouponPickView(self.bot, self.order, self.amount, self.body, mine))

    @discord.ui.button(label="💳 Kyashで支払う", style=discord.ButtonStyle.success)
    async def pay(self, interaction: discord.Interaction, _b):
        await interaction.response.send_modal(KyashLinkModal(self.bot, self.order, self.amount, self.body))

    @discord.ui.button(label="やめる", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _b):
        await interaction.response.edit_message(content="注文をやめました。", view=None)
        await asyncio.to_thread(self.bot.free.forget, interaction.user.id, self.order)


class CouponModal(discord.ui.Modal, title="クーポンを使う"):
    code = discord.ui.TextInput(label="クーポンコード（例：NK-XXXX-XXXX）", max_length=20)

    def __init__(self, bot: "FreeBot", order: str, amount: int, body: dict):
        super().__init__()
        self.bot, self.order, self.amount, self.body = bot, order, amount, body

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await coupon_apply(self.bot, interaction, self.order, self.amount, self.body, str(self.code.value))


class CouponPickView(discord.ui.View):
    """持っているクーポンから選ぶ（コードを打たない）。ほかのコードを使いたいときは「✏️ コードを入力」。"""

    def __init__(self, bot: "FreeBot", order: str, amount: int, body: dict, coupons: list[dict]):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.order, self.amount, self.body = bot, order, amount, body
        sel = discord.ui.Select(placeholder="使うクーポンを選ぶ", row=0, options=[
            discord.SelectOption(label=mypage.coupon_label(c)[:100], description=c["code"][:100], value=c["code"][:100])
            for c in coupons[:25]])

        self.used = False

        async def picked(ia: discord.Interaction):
            if await self._once(ia):
                return
            await ia.response.defer(ephemeral=True, thinking=True)
            await coupon_apply(self.bot, ia, self.order, self.amount, self.body, sel.values[0])
        sel.callback = picked
        self.add_item(sel)

    async def _once(self, interaction: discord.Interaction) -> bool:
        """この画面で選べるのは1回だけ（2回選ぶと、前に選んだクーポンが使われない注文に押さえられたままになる）。もう使っていたら True。"""
        if self.used:
            await interaction.response.send_message("この画面は、もう使いました。新しく出た支払い画面のボタンから続けてください。", ephemeral=True)
            return True
        self.used = True
        return False

    @discord.ui.button(label="✏️ コードを入力", style=discord.ButtonStyle.secondary, row=1)
    async def typed(self, interaction: discord.Interaction, _b):
        if self.used:
            return await self._once(interaction)
        await interaction.response.send_modal(CouponModal(self.bot, self.order, self.amount, self.body))   # 入れずに閉じても、また押せる

    @discord.ui.button(label="クーポンを使わない", style=discord.ButtonStyle.secondary, row=1)
    async def back(self, interaction: discord.Interaction, _b):
        if await self._once(interaction):
            return
        await interaction.response.edit_message(
            content=f"クーポンは使いません（{self.amount:,}円）。\n" + pay_steps(self.bot.free, self.amount, "入金を確認でき次第、自動で実行します。", order=self.order),
            view=PayView(self.bot, self.order, self.amount, self.body))


async def coupon_apply(bot: "FreeBot", interaction: discord.Interaction, order: str, amount: int, body: dict, code: str):
    """クーポンを使って、注文を作り直す（選んだ・手で入れた、のどちらも）。先に defer しておくこと。
    使えなかったら、前の注文のまま（クーポンなしで払うこともできる）。"""
    uid = interaction.user.id
    code = str(code).strip().upper().replace(" ", "")
    if getattr(bot, "settings", None) is not None and xpromo.is_shared(bot.settings, code):   # X限定の共通コード → その人専用の5%引きクーポンに引き換える（1人1回・2026-12-07）
        mine, err = await asyncio.to_thread(xpromo.claim, bot.settings, uid)
        if err:
            return await interaction.followup.send(f"⚠️ {err}", ephemeral=True, view=PayView(bot, order, amount, body))
        bot.wallet.add(uid, [mine])
        code = mine
    q = await asyncio.to_thread(bot.free.quote, uid, core.with_coupon(body, code))
    if not q.ok and not q.credit:
        return await interaction.followup.send(f"⚠️ {q.error}", ephemeral=True, view=PayView(bot, order, amount, body))
    await show_quote(bot, interaction, core.with_coupon(body, code), q, before=amount, replaces=order)


async def show_quote(bot: "FreeBot", interaction: discord.Interaction, body: dict, q: "core.Quote",
                     before: int | None = None, replaces: str = "") -> bool:
    """見積もりの結果を見せる（ふつうの注文・クーポンを使ったとき・前の支払いを充てるとき、で共通）。先に defer しておくこと。
    before：クーポンを使う前の金額（クーポンを使ったときだけ）／replaces：クーポンなしで作ってあった注文（新しい注文ができたら片づける）。
    戻り値：True＝ふつうの未払いの注文ができた（呼んだ側が、金額と手順を見せる）／False＝ここで表示を済ませた。"""
    uid = interaction.user.id
    if q.credit:   # 前に払って実行できなかった注文がある（金額がちがう）→ 充てるかどうかを聞く
        paid, now_amount = int(q.credit["paid"]), int(q.credit["amount"])
        await interaction.followup.send(
            f"💡 **お支払い済みで、まだ実行できていないご注文（{paid:,}円）があります。**そのお支払いを、今回のご注文（{now_amount:,}円）に充てますか？\n"
            f"・**充てる**：追加のお支払いなしで実行します。差額の {paid - now_amount:,}円 は戻らず、前のご注文は実行できなくなります。\n"
            "・**充てない**：今回のご注文を新しくお支払いいただきます。前のご注文はそのまま残ります（あとからやり直せます）。",
            ephemeral=True, view=CreditView(bot, body, before, replaces))
        return False
    if not q.ok:
        await interaction.followup.send(f"⚠️ {q.error}\n選び直してお試しください。", ephemeral=True)
        return False
    if replaces and replaces != q.order:
        await asyncio.to_thread(bot.free.forget, uid, replaces)   # 前に作ってあった未払いの注文は使わない
    if q.job:      # 期間チケット・1回無料：0円でそのまま実行
        bot.active[uid] = ("job", q.job)
        bot.watch_job(uid, q.job)   # 裏で進み具合を見張って、変わるたびに DM
        head = "🎟 クーポンで **0円** になりました。実行を始めます。" if before is not None else "✅ 実行を始めます。"
        await interaction.followup.send(head + "進み具合は DM でお知らせします（「🔄 状況を見る」でも見られます）。", ephemeral=True, view=StatusView(bot))
        return False
    if q.prepaid:  # 前の支払いを、今回の内容に充てた（お店の本体が、前の注文の中身を今回の内容に入れ替えてある）
        bot.active[uid] = ("order", q.order)
        head = (f"✅ **お支払い済みのご注文（{q.amount:,}円）があるので、追加のお支払いは要りません。**\n"
                "前回うまくいかなかったご注文のお支払いを、今回の内容に充てました。下のボタンで実行を始めます。"
                + ("\n-# 今回入れたクーポンは使っていません（そのまま残ります）。" if before is not None else "")) if q.amount > 0 else \
               ("✅ **前回実行できなかった分のクーポン・チケットを、今回の内容に充てました。追加の料金はかかりません。**\n"
                "下のボタンで実行を始めます。")
        await interaction.followup.send(head, ephemeral=True, view=PrepaidView(bot, q.order))
        return False
    if before is not None:
        head = (f"🎟 クーポンを使って **{q.amount:,}円**（{before:,}円から）になりました。" if q.amount < before else
                f"⚠️ このクーポンは、今回のご注文には使えませんでした（**{q.amount:,}円**のままです）。お支払いは、下のボタンからできます。")
        await interaction.followup.send(
            head + "\n**お支払いの手順**\n"
            + pay_steps(bot.free, q.amount, "入金を確認でき次第、自動で実行します。", order=q.order),
            ephemeral=True, view=PayView(bot, q.order, q.amount))
        return False
    return True


class PrepaidView(discord.ui.View):
    """前の支払いを充てた注文を、払い直さずに実行する。"""

    def __init__(self, bot: "FreeBot", order: str):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.order = bot, order

    @discord.ui.button(label="▶️ この内容で実行する（お支払いは不要）", style=discord.ButtonStyle.success)
    async def go(self, interaction: discord.Interaction, _b):
        await self.bot.retry_order(interaction, self.order)

    @discord.ui.button(label="あとにする", style=discord.ButtonStyle.secondary)
    async def later(self, interaction: discord.Interaction, _b):
        await interaction.response.edit_message(
            content="実行しませんでした。お支払いはそのまま有効です。「👤 マイページ」か「🔄 自分の状況」から、いつでも実行できます。", view=None)


class CreditView(discord.ui.View):
    """前に払って実行できなかった注文の支払いを、今回の注文に充てるかどうか。"""

    def __init__(self, bot: "FreeBot", body: dict, before: int | None, replaces: str):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.body, self.before, self.replaces = bot, body, before, replaces

    async def _again(self, interaction: discord.Interaction, use: bool):
        await interaction.response.defer(ephemeral=True, thinking=True)
        body = {**self.body, "use_credit": use}
        q = await asyncio.to_thread(self.bot.free.quote, interaction.user.id, body)
        if await show_quote(self.bot, interaction, body, q, before=self.before, replaces=self.replaces):   # 充てずに新しく支払う（クーポンなし）
            await interaction.followup.send(
                f"💳 この注文は **{q.amount:,}円** です。\n**お支払いの手順**\n"
                + pay_steps(self.bot.free, q.amount, "入金を確認でき次第、自動で実行します。", order=q.order),
                ephemeral=True, view=PayView(self.bot, q.order, q.amount, body))

    @discord.ui.button(label="✅ 充てる（追加のお支払いなし）", style=discord.ButtonStyle.success)
    async def use(self, interaction: discord.Interaction, _b):
        await self._again(interaction, True)

    @discord.ui.button(label="💳 充てずに、新しく支払う", style=discord.ButtonStyle.secondary)
    async def new(self, interaction: discord.Interaction, _b):
        await self._again(interaction, False)


class KyashLinkModal(discord.ui.Modal, title="Kyash の送金リンク"):
    link = discord.ui.TextInput(label="送金リンク（https://kyash.me/payments/…）", max_length=300)

    def __init__(self, bot: "FreeBot", order: str, amount: int, body: dict | None = None):
        super().__init__()
        self.bot, self.order, self.amount, self.body = bot, order, amount, body

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not core.kyash_link_ok(str(self.link.value)):   # 送金リンク以外（請求リンク・プロフィールの URL など）はお店に送らない
            return await interaction.followup.send(
                "⚠️ これは Kyash の「**送金リンク**」ではないようです。\n"
                "Kyash アプリで、お支払い金額ちょうどの**送金リンク**を作って、`https://kyash.me/payments/…` の形のリンクを貼ってください。\n"
                "（「請求リンク」・プロフィールの URL・PayPay のリンクは使えません）",
                ephemeral=True, view=PayView(self.bot, self.order, self.amount, self.body))
        kind, job, msg, data = await asyncio.to_thread(self.bot.free.pay, interaction.user.id, self.order, str(self.link.value))
        await after_pay(self.bot, interaction, self.order, self.amount, self.body, kind, job, msg, data,
                        f"金額ちょうど（{self.amount:,}円）の送金リンクか確認して、もう一度どうぞ。")


async def after_pay(bot: "FreeBot", interaction: discord.Interaction, order: str, amount: int, body: dict | None,
                    kind: str, job: str, msg: str, data: dict, hint: str):
    """支払いの結果を見せる（Kyash・PayPay 共通）。"""
    uid = interaction.user.id
    if kind == "done" and data.get("result"):   # チケット・支援・ソース：その場でお渡し
        bot.active.pop(uid, None)
        return await bot.send_product(interaction, order, data["result"])
    if kind == "done":
        bot.active[uid] = ("job", job) if job else ("order", order)
        if job:
            bot.watch_job(uid, job)   # 裏で進み具合を見張って、変わるたびに DM
        return await interaction.followup.send("✅ お支払いを確認しました。実行を始めます。進み具合は DM でお知らせします（「🔄 状況を見る」でも見られます）。",
                                               ephemeral=True, view=StatusView(bot))
    if kind == "waiting":
        bot.active[uid] = ("order", order)
        return await interaction.followup.send(f"⏳ 入金を確認しています（{msg}）。自動でも確認します。少し待って「🔄 状況を見る」を押してください。",
                                               ephemeral=True, view=StatusView(bot))
    await interaction.followup.send(f"⚠️ {msg}\n{hint}", ephemeral=True, view=PayView(bot, order, amount, body))


class PayPayTxnModal(discord.ui.Modal, title="PayPay の取引番号"):
    txn = discord.ui.TextInput(label="取引番号（取引履歴のこの支払いに出る英数字）", min_length=6, max_length=80)

    def __init__(self, bot: "FreeBot", order: str, amount: int, body: dict | None = None):
        super().__init__()
        self.bot, self.order, self.amount, self.body = bot, order, amount, body

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        kind, job, msg, data = await asyncio.to_thread(self.bot.free.pay_billing, interaction.user.id, self.order,
                                                       str(self.txn.value))
        if kind == "error":   # まだ反映されていない・番号違い → 同じ画面で入れ直せるように
            return await interaction.followup.send(
                f"⚠️ {msg}\n払ってすぐは反映が遅れることがあります。1分ほど待って、もう一度取引番号を入れてください。",
                ephemeral=True, view=PayPayTxnView(self.bot, self.order, self.amount, self.body))
        await after_pay(self.bot, interaction, self.order, self.amount, self.body, kind, job, msg, data, "")


class PayPayTxnView(discord.ui.View):
    def __init__(self, bot: "FreeBot", order: str, amount: int, body: dict | None = None):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.order, self.amount, self.body = bot, order, amount, body

    @discord.ui.button(label="✅ 払った（取引番号を入れる）", style=discord.ButtonStyle.success)
    async def done(self, interaction: discord.Interaction, _b):
        await interaction.response.send_modal(PayPayTxnModal(self.bot, self.order, self.amount, self.body))


def is_direct(free, order: str) -> bool:
    """①買い切り直結の注文か（持ち主の PayPay に払う）。読めないときは違う扱い。"""
    if not order:
        return False
    try:
        return bool((free.order(order) or {}).get("pp_account"))
    except Exception:  # noqa: BLE001
        return False


def pay_steps(free, amount: int, tail: str, order: str = "") -> str:
    """お支払いの手順（Kyash／PayPay のうち、いま使えるもの）。直結の注文は PayPay だけ。"""
    if is_direct(free, order):
        return "\n".join(["**🟥 PayPay**：このメニューは PayPay でのお支払いです。下の「🟥 PayPayで支払う」を押すと、お支払い用のリンクが出ます。"
                          "払ったあと取引番号を入れてください。", tail, "⚠️ 送り直し・二重払いはしないでください。30分以内にお願いします。"])
    out = []
    if free.kyash_ready():
        out += [f"**💳 Kyash**：Kyash で **{amount:,}円ちょうど** の**送金リンク**を作り（請求リンクではありません）、"
                "下の「💳 Kyashで支払う」を押して、リンク（`https://kyash.me/payments/…` の形）を貼ってください。"]
    if free.paypay_ready():
        if core.paypay_allowed(amount):
            out += ["**🟥 PayPay**：下の「🟥 PayPayで支払う」を押すと、お支払い用のリンクが出ます。払ったあと取引番号を入れてください。"]
        else:
            out += [f"（PayPay は {core.PAYPAY_MIN:,}円以上のご注文で使えます）"]
    return "\n".join(out + [tail, "⚠️ 送り直し・二重払いはしないでください。30分以内にお願いします。"])


ORDER_STATE_JA = {"unpaid": "💳 お支払い待ち", "paying": "⏳ 確認中", "hold": "⏳ 保留中", "paid": "🔁 実行待ち・やり直し可",
                  "starting": "⚙️ 開始中", "started": "⚙️ 実行中", "done": "✅ 完了", "dead": "⚠️ 要確認"}


class MuseButton(discord.ui.DynamicItem[discord.ui.Button], template=r"muse:(?P<a>ok|no):(?P<rid>[A-Za-z0-9][A-Za-z0-9_-]{0,59})"):
    """🤝 Muse のお願いの承認カードのボタン（お願いの番号を持つので、再起動のあとでも押せる・2026-12-07）。"""

    def __init__(self, action: str, rid: str):
        self.action, self.rid = action, rid
        super().__init__(discord.ui.Button(label="✅ 実行" if action == "ok" else "❌ 見送る",
                                           style=discord.ButtonStyle.success if action == "ok" else discord.ButtonStyle.secondary,
                                           custom_id=f"muse:{action}:{rid}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["a"], match["rid"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.muse_decide(interaction, self.rid, self.action == "ok")


def muse_view(rid: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(MuseButton("ok", rid))
    v.add_item(MuseButton("no", rid))
    return v


class RetryButton(discord.ui.DynamicItem[discord.ui.Button], template=r"free:rt:(?P<oid>[A-Za-z0-9_-]{1,80})"):
    """「🔁 もう一度実行する」。注文番号をボタンに持つので、Bot の再起動・Mac の停止の後でも押せる（DM からも）。"""

    def __init__(self, order_id: str):
        self.order_id = order_id
        super().__init__(discord.ui.Button(label="🔁 もう一度実行する（お支払いは不要）", style=discord.ButtonStyle.success,
                                           custom_id=f"free:rt:{order_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["oid"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.retry_order(interaction, self.order_id)


class FixButton(discord.ui.DynamicItem[discord.ui.Button], template=r"free:fix:(?P<game>nyanko|tsum|puni)"):
    """「✏️ 情報を直して注文し直す」。同じゲームの注文画面を開く。支払い済みで実行できなかった注文があれば、
    お店の本体がその支払いを新しい内容に充てる（払い直し不要。show_quote の prepaid・credit）。"""

    def __init__(self, game: str):
        self.game = game
        super().__init__(discord.ui.Button(label="✏️ 情報を直して注文し直す", style=discord.ButtonStyle.primary,
                                           custom_id=f"free:fix:{game}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["game"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.begin(interaction, self.game)


class OrderTicketButton(discord.ui.DynamicItem[discord.ui.Button], template=r"free:tk:(?P<oid>[A-Za-z0-9_-]{1,80})"):
    """「🎫 この注文について相談」。注文番号と内容を入れた状態で、チケットのフォームを開く（DM からも押せる）。"""

    def __init__(self, order_id: str):
        self.order_id = order_id
        super().__init__(discord.ui.Button(label="🎫 この注文について相談", style=discord.ButtonStyle.secondary,
                                           custom_id=f"free:tk:{order_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["oid"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.ticket_begin(interaction, self.order_id)


class OrderTicketModal(discord.ui.Modal, title="この注文について相談"):
    """注文番号・内容・止まった理由を入れておく（お客さんは、ひとこと足すだけでよい）。"""

    def __init__(self, order_id: str, o: dict | None):
        super().__init__()
        o = o or {}
        diag = str(o.get("diag") or "").replace("失敗→再実行可:", "").strip()
        pre = (f"注文番号：{order_id}\n内容：{str(o.get('summary') or '')[:150]}\n金額：{int(o.get('amount') or 0):,}円\n"
               + (f"止まった理由：{diag[:200]}\n" if diag else "") + "―― ここから下に、ご相談の内容を書いてください ――\n")
        self.subject = discord.ui.TextInput(label="件名", max_length=80, default="注文がうまくいきません"[:80])
        self.body = discord.ui.TextInput(label="内容（注文番号は入れてあります）", style=discord.TextStyle.paragraph,
                                         max_length=1500, required=False, default=pre[:1500])
        self.add_item(self.subject)
        self.add_item(self.body)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.ticket_create(interaction, str(self.subject.value), str(self.body.value or ""))


def status_button() -> discord.ui.Button:
    """「🔄 自分の状況」。パネルと同じ custom_id なので、再起動の後も押せる（パネルの常駐ビューが受ける）。"""
    b = discord.ui.Button(label="🔄 自分の状況", style=discord.ButtonStyle.secondary, custom_id="free:mystatus")

    async def cb(ia: discord.Interaction):   # 処理の無いボタンは、送ったメッセージの上では押しても何も起きない（常駐ビューより優先されるため）
        await ia.client.show_my_status(ia)
    b.callback = cb
    return b


def retry_view(bot: "FreeBot", order_id: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(RetryButton(order_id))
    return v


def order_game(r: dict | None) -> str | None:
    """注文（free.order・_rows の形）が、どのゲームの代行か。チケット・くじなどの商品は None（注文し直す画面が無い）。"""
    if not r or r.get("product"):
        return None
    return r.get("shop") if r.get("shop") in ("tsum", "puni") else "nyanko"


def failed_view(bot: "FreeBot", order_id: str, shop: str | None = None, status: bool = True) -> discord.ui.View:
    """実行できなかった注文の、次の一手をまとめたボタン：🔁 そのままもう一度／✏️ 情報を直して注文し直す／🎫 この注文について相談。
    どれも注文番号・ゲームをボタンに持つので、再起動のあとでも・DM からでも押せる。"""
    v = retry_view(bot, order_id)
    if shop in core.GAMES:
        v.add_item(FixButton(shop))
    v.add_item(OrderTicketButton(order_id))
    if status:
        v.add_item(status_button())
    return v


def failed_help(amount: int, game: str | None = "nyanko") -> str:
    """実行できなかった注文の「次にできること」。お金を払った注文と、クーポン・チケットで0円だった注文で、直し方がちがう。
    game が None（くじ・チケットなどの商品）のときは、注文し直す画面が無いので、その行は出さない。"""
    fix = "" if game is None else ("・✏️ ログイン情報・引継ぎコード・メニューを直して、注文し直す（**お支払いは引き継がれます。払い直しは不要**）\n" if int(amount or 0) > 0 else
           "・✏️ ログイン情報・引継ぎコード・メニューを直して、注文し直す（支払い画面の「🎟 クーポンを使う」で、"
           "**同じクーポン・チケットをもう一度選んでください**。追加の料金はかかりません）\n")
    return ("\n**次にできること**\n"
            "・🔁 そのまま、もう一度実行する（時間をおいて試すとき）\n" + fix +
            "・🎫 うまくいかない・返金のご相談は、この注文についてチケットで")


class MyOrdersView(discord.ui.View):
    """自分の最近の注文（新しい順）。選ぶと、その注文の状況・結果を見せる。"""

    def __init__(self, bot: "FreeBot", rows: list[dict]):
        super().__init__(timeout=900)
        opts = []
        for r in rows[:25]:
            when = time.strftime("%m/%d %H:%M", time.localtime(r["created"]))
            pay = "無料" if not r["amount"] else f"{r['amount']:,}円"
            opts.append(discord.SelectOption(label=f"{when}｜{ORDER_STATE_JA.get(r['state'], r['state'])}｜{pay}"[:100],
                                             description=(r["summary"] or "（内容なし）")[:100], value=r["order"]))
        sel = discord.ui.Select(placeholder="見たい注文を選ぶ", options=opts)

        async def cb(ia: discord.Interaction):
            bot.active[ia.user.id] = ("order", sel.values[0])
            await bot.render_order(ia, sel.values[0])
        sel.callback = cb
        self.add_item(sel)


class MyPageView(MyOrdersView):
    """👤 マイページの下のボタン：注文を選ぶ（あれば）／🧾 購入履歴／🔗 招待リンク（実施中だけ）／🎫 相談。"""

    def __init__(self, bot: "FreeBot", rows: list[dict]):
        if rows:
            super().__init__(bot, rows)
        else:   # 注文が無い人：プルダウンは出さない（選択肢0個のプルダウンは Discord に断られる）
            discord.ui.View.__init__(self, timeout=900)
        self.add_item(history_button_row(1))
        if bot.invites.on:
            link = discord.ui.Button(label="🔗 自分の招待リンク", style=discord.ButtonStyle.secondary, row=1)
            link.callback = bot.invite_mine
            self.add_item(link)
        t = discord.ui.Button(label="🎫 人に相談（チケット）", style=discord.ButtonStyle.secondary, row=1)
        t.callback = bot.ticket_begin
        self.add_item(t)


def history_button_row(row: int) -> discord.ui.Button:
    b = history_button()
    b.row = row
    return b


# ---- 状況（押して引き出す。job でも order でも見られる）
class StatusView(discord.ui.View):
    """「🔄 状況を見る」。custom_id はパネルの「🔄 自分の状況」と同じなので、Bot が再起動した後に押しても動く。"""

    def __init__(self, bot: "FreeBot"):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(label="🔄 状況を見る", style=discord.ButtonStyle.primary, custom_id="free:mystatus")
    async def refresh(self, interaction: discord.Interaction, _b):
        await self.bot.show_my_status(interaction)


class AdminAIView(discord.ui.View):
    """管理AI のスレッドの最初に出すボタン（オーナーだけ）。"""

    def __init__(self, bot: "FreeBot"):
        super().__init__(timeout=None)
        self.bot = bot

    async def _ok(self, ia) -> "adminai.Conversation | None":
        if ia.user.id not in self.bot.cfg.owners:
            await ia.response.send_message(DENIED, ephemeral=True)
            return None
        conv = self.bot.admin_ai_conv(ia.channel)
        if conv is None:
            await ia.response.send_message("この会話は、もう終わっています。管理パネルから開き直してください。", ephemeral=True)
        return conv

    @discord.ui.button(label="🔁 Sonnet ⇄ Opus", style=discord.ButtonStyle.primary)
    async def switch(self, ia: discord.Interaction, _b):
        conv = await self._ok(ia)
        if conv is None:
            return
        conv.model_key = "opus" if conv.model_key == "sonnet" else "sonnet"
        await ia.response.send_message(f"🔁 {conv.label} に切り替えました（会話は続きます）。", allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="🧹 会話をリセット", style=discord.ButtonStyle.secondary)
    async def reset(self, ia: discord.Interaction, _b):
        conv = await self._ok(ia)
        if conv is None:
            return
        if conv.busy:
            return await ia.response.send_message("⏳ いま考えています。終わってからどうぞ。", ephemeral=True)
        conv.messages, conv.pending, conv.done, conv.decided = [], [], [], {}
        await ia.response.send_message("🧹 会話をリセットしました（ここから新しく話します）。")

    @discord.ui.button(label="⏹ 終わる", style=discord.ButtonStyle.danger)
    async def end(self, ia: discord.Interaction, _b):
        conv = await self._ok(ia)
        if conv is None:
            return
        self.bot.admin_ai.pop(ia.channel.id, None)
        threads = dict(self.bot.settings.get("admin_ai_threads") or {})
        threads.pop(str(ia.channel.id), None)
        self.bot.settings.set("admin_ai_threads", threads)
        await ia.response.send_message(f"⏹ 管理AI を終わりました（この会話 約{conv.cost:,.1f}円）。スレッドはしばらくすると自動で閉じます。")
        try:
            await ia.channel.edit(archived=True)
        except discord.HTTPException:
            pass


class AdminAIApproval(discord.ui.View):
    """AI が頼んだ操作の ✅ 実行／❌ やめる（オーナーだけ）。"""

    def __init__(self, bot: "FreeBot", tid: int, tool_use_id: str, op_name: str, args: dict):
        super().__init__(timeout=3600)
        self.bot, self.tid, self.tool_use_id, self.op_name, self.args = bot, tid, tool_use_id, op_name, args

    @discord.ui.button(label="✅ 実行", style=discord.ButtonStyle.success)
    async def yes(self, ia: discord.Interaction, _b):
        await self.bot.admin_ai_decide(ia, self.tid, self.tool_use_id, self.op_name, self.args, True)

    @discord.ui.button(label="❌ やめる", style=discord.ButtonStyle.danger)
    async def no(self, ia: discord.Interaction, _b):
        await self.bot.admin_ai_decide(ia, self.tid, self.tool_use_id, self.op_name, self.args, False)


# ================================================================ ボット本体
SETUP_LABELS = {"admin": "🛠 管理パネル（全部まとめて）", "ticket": "🎫 お問い合わせ（チケット）", "qa": "🤖 お問い合わせ（AIがすぐ答える）",
                "ai": "💬 AIに相談（有料）", "shop": "🛒 購入（チケット・支援）", "kuji": "🎰 TNくじ", "psp": "🎌 プロスピ代行",
                "record": "🏆 代行実績", "news": "📢 お知らせ", "status": "📡 対応状況の表示", "verify": "✅ 認証",
                "recruit": "📣 管理者募集", "invite": "🤝 招待キャンペーン",
                "promo_mutual": "🤝 相互宣伝", "promo_paid": "💰 有料宣伝", "promo_ticket": "📩 宣伝のお問い合わせ",
                "intro": "🙋 自己紹介", "market": "🛍️ 売りたいもの", "wanted": "🔎 買いたいもの", "vend": "🥤 ソースコード自販機", "guide": "📖 利用方法", "console": "🖥 Mac の遠隔操作（管理者だけのチャンネルに）"}


# 一括パネル設置（/setup-all）：お客さん向けパネルの並び（カテゴリ → チャンネル名 → パネルの種類）。
# サーバーにその種類のパネルがもうあれば何もしない。無ければ同じ名前のチャンネル → 無ければカテゴリ・チャンネルを作って置く。
SETUP_LAYOUT = (
    ("📌 はじめに", (("📖｜利用方法", "guide"), ("📢｜お知らせ", "news"), ("📡｜対応状況", "status"), ("✅｜認証", "verify"),
                    ("🏆｜代行実績", "record"))),
    ("🛒 代行", (("🐱｜にゃんこ代行", "nyanko"), ("🟢｜ツムツム代行", "tsum"), ("👻｜ぷにぷに代行", "puni"),
                ("⚾｜プロスピ代行", "psp2"), ("👹｜ボク殺3代行", "boku"), ("🌀｜ファンパレ代行", "phanpara"))),
    ("🛍 ショップ", (("🛒｜購入", "shop"), ("🎰｜tnくじ", "kuji"), ("🥤｜ソースコード", "vend"), ("💬｜aiに相談", "ai"))),
    ("🎫 サポート", (("🤖｜お問い合わせ", "qa"), ("🎫｜チケット", "ticket"))),
    ("📣 相互宣伝", (("🤝｜相互宣伝", "promo_mutual"), ("💰｜有料宣伝", "promo_paid"), ("📩｜宣伝の相談", "promo_ticket"))),
    ("💬 コミュニティ", (("🙋｜自己紹介", "intro"), ("🛍️｜売りたいもの", "market"), ("🔎｜買いたいもの", "wanted"))),
    ("🎉 キャンペーン", (("🤝｜招待キャンペーン", "invite"), ("📣｜管理者募集", "recruit"))),
)


class PanelNotPrivate(Exception):
    """管理パネル・遠隔操作を、非公開でないチャンネルに置こうとした（2026-12-03 セキュリティ修正2）。"""

    def __init__(self, channel_name: str, problems: list[str]):
        super().__init__(channel_name)
        self.channel_name = channel_name
        self.problems = problems

    def text(self) -> str:
        return (f"⛔ #{self.channel_name} は非公開ではないので、パネルを置きません（更新もしません）。\n"
                "見られてしまう相手：" + "・".join(self.problems[:12]) + "\n"
                "直し方：そのロール・メンバー・ボットから、このチャンネルを見る権限（管理者の権限なら、それも）を外すか、"
                "管理者だけが持つロール・必要なボットなら `/panel-access` で許可してください。")


PRIVATE_KINDS = frozenset(core.ADMIN_KINDS) | {"console", "xbot", "files", "muse"}   # 管理者とボットだけが見えるチャンネルにしか置かない


def _pro_running() -> bool:
    try:
        from discord_free import vegapro
        pro = vegapro.CURRENT.get("pro")
        return bool(pro and pro.is_ready() and not pro.is_closed())
    except Exception:  # noqa: BLE001
        return False


def _extra(bot, interaction) -> dict:
    """bot.order_extra があればそれ（VEGA Pro はサーバーID）、無ければ空。"""
    fn = getattr(bot, "order_extra", None)
    return fn(interaction) if callable(fn) else {}


def _owns(bot, r: dict) -> bool:
    """bot.owns_order があればそれで、無ければ（テストの代わりの入れ物など）「提携サーバーの注文でない」で決める。"""
    fn = getattr(bot, "owns_order", None)
    return fn(r) if callable(fn) else not r.get("vp")


class FreeBot(discord.Client):
    def __init__(self, free: core.Free, cfg, panels: core.PanelStore,
                 tickets: support.TicketStore, settings: support.Settings):
        intents = discord.Intents.default()
        intents.message_content = CONTENT_INTENT["on"]   # コンソールのチャンネルにそのまま打つため（Developer Portal でオンのときだけ）
        intents.members = MEMBERS_INTENT["on"]   # 2026-12-09 VEGA Pro の入退室ログ（Developer Portal の SERVER MEMBERS INTENT がオンのときだけ）
        super().__init__(intents=intents)
        self.content_intent = CONTENT_INTENT["on"]
        self.console: shell.Session | None = None        # 遠隔操作のシェル（1つだけ）
        self.screen = shell.Screen()
        self._console_task = None
        self.free, self.cfg, self.panels = free, cfg, panels
        self.tickets, self.settings = tickets, settings
        admin.apply_settings(settings)   # 管理パネルで変えた無料のルール・Kyash 払いの割引
        self.tree = app_commands.CommandTree(self)
        self.active: dict[int, tuple[str, str]] = {}   # 利用者 → ("job"|"order", ID)（同一セッション中のみ）
        self.free_jobs: dict[str, int] = {}            # 無料で始めたジョブ → 利用者
        self.qa_hist: dict[int, tuple[float, list]] = {}   # お問い合わせの会話（利用者 → (最後の時刻, [{role, text}])）
        self._refreshed = False
        self._started = time.time()
        self._qa_hits: dict[int, list[float]] = {}
        self._review_fails: dict[str, int] = {}
        self._review_rejects: dict[str, int] = {}
        self.login_guard = watch.LoginGuard()
        self._psp_missing: set[str] = set()   # 「入金済みなのに在庫が無い」を知らせた注文（同じ注文で何度も知らせない）
        self._intro_cooldown: dict[int, float] = {}   # 自己紹介の連投よけ
        self._ai_refusals: dict[int, list[float]] = {}   # AI に回数を返した時刻（使いすぎの知らせ用）
        self.admin_ai: dict[int, adminai.Conversation] = {}   # 🤖 管理AI：スレッド → 会話（メモリだけ）
        self._psp_announced: set[str] = set(self.settings.get("psp_announced") or [])   # プロスピの受付を二重に知らせない
        self._seen: dict[str, str] | None = None     # 見張り：注文 → 前に見た状態（None＝まだ一度も見ていない）
        self._alerted: dict[str, float] = {}          # 同じ異常を何度も知らせない（種類 → 最後に知らせた時刻）
        self._captcha_told: set[str] = set()          # DM で知らせた画像認証（同じものは1回だけ）
        self._watch_task = None
        self.health: dict = {}                        # 最後の健康診断（machealth.collect の結果）
        base = os.environ.get("PAYPAY_DATA_DIR")
        self.ai_store = aichat.Store(os.path.join(base, "discord_free_ai.json") if base else None)   # AIチャットの残り回数・スレッド
        self.psp_creds = psp_mod.CredStore(os.path.join(base, "discord_free_psp.json") if base else None)   # プロスピの引き継ぎ情報（暗号化）
        self.psp_stock = psp_mod.StockStore(os.path.join(base, "discord_free_psp_stock.json") if base else None)   # リセマラ垢の在庫（暗号化）
        self.boku_creds = boku_mod.CredStore(os.path.join(base, "discord_free_boku.json") if base else None)   # ボク殺3の引き継ぎ情報・結果（暗号化）
        self.psp2_creds = psp2_mod.CredStore(os.path.join(base, "discord_free_psp2.json") if base else None)   # プロスピ（新）の引き継ぎ情報・結果（暗号化）
        self._psp2_announced: set[str] = set(self.settings.get("psp2_announced") or [])   # プロスピ（新）の受付を二重に知らせない
        self._psp2_tasks: dict[str, object] = {}   # プロスピ（新）の実行中ジョブ（ref → Task。二重起動しない）
        self._psp2_resume_state: dict[str, dict] = {}   # pending定期再開の試行回数・前回時刻（ref → {attempts,last,notified}）
        self.phanpara_creds = phanpara_mod.CredStore(os.path.join(base, "discord_free_phanpara.json") if base else None)   # ファンパレの連携情報・結果（暗号化）
        self.phanpara_stock = phanpara_mod.StockStore(os.path.join(base, "discord_free_phanpara_stock.json") if base else None)   # ファンパレ石垢の在庫（暗号化）
        self._phanpara_stock_missing: set[str] = set(self.settings.get("phanpara_stock_missing") or [])   # 在庫確保失敗を知らせた注文
        self._phanpara_announced: set[str] = set(self.settings.get("phanpara_announced") or [])   # ファンパレの受付を二重に知らせない
        self._phanpara_tasks: dict[str, object] = {}   # ファンパレの実行中ジョブ（ref → Task。二重起動しない）
        self._phanpara_resume_state: dict[str, dict] = {}   # pending定期再開の試行回数・前回時刻（ref → {attempts,last,notified}）
        self._boku_announced: set[str] = set(self.settings.get("boku_announced") or [])   # ボク殺3の受付を二重に知らせない
        self._boku_tasks: dict[str, object] = {}   # ボク殺3の実行中ジョブ（ref → Task。二重起動しない）
        self._ai_busy: set[int] = set()               # 返事を作っているスレッド
        self.wallet = mypage.Wallet(os.path.join(base, "discord_free_wallet.json") if base else None)   # 見つけたクーポン（👤 マイページ）
        self.invites = invite.Store(os.path.join(base, "discord_free_invite.json") if base else None)   # 🤝 招待キャンペーン
        self.promos = promo.Store(os.path.join(base, "discord_free_promo.json") if base else None)   # 📣 相互宣伝・有料宣伝
        self.community = community.Store(os.path.join(base, "discord_free_community.json") if base else None)   # 💬 自己紹介・売りたいもの
        self.vend = vend.Store(os.path.join(base, "discord_free_vend.json") if base else None)   # 🥤 自販機（ファイルは data/vend/）
        self._open_names: set[str] = set()   # いま作っている「書き込めるチャンネル」の名前（自動の書き込み禁止をかけない）
        self._invite_polled = 0.0

    def import_private_seed(self) -> int:
        """起動時に1回：データ用フォルダの private_panel_seed.json（{"roles": [...], "bots": [...]}）があれば、
        管理パネルを見てよいロール・ボットとして設定に足して、ファイルを消す（動いている間は設定ファイルを外から書き換えられないため）。
        戻り値は足した数。"""
        path = os.path.join(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay"), "private_panel_seed.json")
        try:
            with open(path, encoding="utf-8") as f:
                seed = json.load(f)
        except (OSError, ValueError):
            return 0
        n = 0
        for key, src in (("private_panel_roles", "roles"), ("private_panel_bots", "bots")):
            cur = [int(x) for x in self.settings.get(key) or []]
            for x in seed.get(src) or []:
                if str(x).isdigit() and int(x) not in cur:
                    cur.append(int(x))
                    n += 1
            self.settings.set(key, cur)
        try:
            os.remove(path)
        except OSError:
            pass
        log.warning("free: 管理パネルを見てよいロール・ボットを取り込みました（%d件）", n)
        return n

    async def setup_hook(self):
        self.import_private_seed()   # パネルを更新する前に（非公開の判定で使う）
        self.add_view(PersistentPanel())
        self.add_view(support.TicketPanel())
        self.add_view(support.TicketControls())
        for view_cls in admin.VIEWS.values():   # 管理パネル4枚
            self.add_view(view_cls())
        self.add_view(BuyPanel())
        self.add_view(RecordPanel())
        self.add_view(guide.GuidePanel())
        self.add_view(support.VerifyPanel())
        self.add_view(QAPanel())
        self.add_view(AIPanel())
        self.add_view(KujiPanel())
        self.add_view(PspPanel())   # 周回メニュー（プルダウン）を再起動後も押せるように
        self.add_view(BokuPanel())   # ボク殺3の「🎮 注文する」を再起動後も押せるように
        self.add_view(PhanparaPanel())   # ファンパレのメニュー（プルダウン）を再起動後も押せるように
        self.add_view(recruit.RecruitPanel())
        self.add_view(invite.InvitePanel())
        for v in (promo.MutualPanel(), promo.PaidPanel(), promo.PromoTicketPanel(),   # 📣 相互宣伝の3つのパネル
                  community.IntroPanel(), community.MarketPanel(), community.WantedPanel(), vend.VendPanel()):                   # 💬 自己紹介・売りたいもの
            self.add_view(v)
        self.add_view(AIThreadView())
        self.add_view(admin.ConsoleView(False))   # 遠隔操作（開く／閉じる の両方の形）と、コンソールの画面の下のボタン
        self.add_view(admin.ConsoleView(True))
        self.add_view(admin.ScreenView())
        self.add_dynamic_items(ReviewButton, RetryButton, FixButton, OrderTicketButton, promo.ReviewButton, community.ListingButton, vend.AgainButton,
                               MuseButton)   # 感想・やり直しのボタン（再起動後・時間がたっても押せる）
        if getattr(self, "IS_PRO", False) is False:
            try:   # 🤝 VEGA Pro：申し込み・出金のボタンと /vegapro（トークンがあるときだけ）
                from discord_free import vegapro as _vp
                if _vp.token():
                    _vp.install_main(self)
            except Exception:  # noqa: BLE001  VEGA Pro の不具合で TN SHOP を止めない
                log.exception("free: vegapro install failed")
        self._extra_setup = getattr(self, "extra_setup", None)   # 🤝 一本化モード（vegasolo）：VEGA Pro のボタン・コマンドを足す

        @self.tree.command(name="free-setup", description="無料代行パネルを、いまのチャンネルに置く（管理者だけ）")
        @app_commands.describe(game="このチャンネルで受け付けるゲーム")
        @app_commands.choices(game=[app_commands.Choice(name=core.GAME_LABELS[g], value=g) for g in core.GAMES]
                              + [app_commands.Choice(name="👹 ボク殺3", value="boku")])
        async def free_setup(interaction: discord.Interaction, game: app_commands.Choice[str]):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            if not isinstance(interaction.channel, discord.TextChannel):
                return await interaction.response.send_message("テキストチャンネルで実行してください。", ephemeral=True)
            if game.value == "boku":   # ボク殺3は /run 型ではない（product 注文）ので、専用パネルを置く
                return await self.place_panel(interaction, "boku", "ボク殺3代行 のパネル")
            await self.place_panel(interaction, game.value, core.GAME_LABELS[game.value] + " のパネル")

        @self.tree.command(name="ticket-setup", description="お問い合わせ（チケット作成）パネルを、いまのチャンネルに置く（管理者だけ）")
        async def ticket_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "ticket", "お問い合わせパネル")

        @self.tree.command(name="admin-setup", description="管理パネルを、いまのチャンネルに置きっぱなしにする（管理者だけ）")
        async def admin_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            if not isinstance(interaction.channel, discord.TextChannel):
                return await interaction.response.send_message("テキストチャンネルで実行してください。", ephemeral=True)
            await interaction.response.defer(ephemeral=True, thinking=True)
            ch = interaction.channel
            try:
                self.ensure_private(ch, "admin_orders")   # 1枚でも置く前に確かめる（だめなら何も置かない・消さない）
            except PanelNotPrivate as exc:
                return await interaction.followup.send(exc.text(), ephemeral=True)
            await self._drop_old_admin(ch)
            results = [await self._place(ch, kind) for kind in core.ADMIN_KINDS]
            await interaction.followup.send(
                f"管理パネル{len(results)}枚を{'最新にしました' if all(r == 'updated' for r in results) else '置きました'}"
                f"（{'／'.join(admin.TITLES[k] for k in core.ADMIN_KINDS)}）。これからは再起動のたびに自動で最新になります。\n"
                "⚠️ 管理者用の非公開チャンネルに置いてください（ボタンは管理者しか押せませんが、中身は見えます）。", ephemeral=True)

        @self.tree.command(name="qa-setup", description="お問い合わせ（AIがすぐ答える）パネルを、いまのチャンネルに置く（管理者だけ）")
        async def qa_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "qa", "お問い合わせパネル")

        @self.tree.command(name="record-setup", description="代行実績パネルを、いまのチャンネルに置く（管理者だけ）")
        async def record_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "record", "代行実績パネル", note="\n新しい感想が書かれると自動で更新されます。")

        @self.tree.command(name="verify-setup", description="認証パネルを、いまのチャンネルに置く（管理者だけ）")
        async def verify_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "verify", "認証パネル",
                                   note="\n未認証の人に他のチャンネルを隠すには、管理パネルの「🔐 未認証の人に隠す」を押してください。")

        @self.tree.command(name="buy-setup", description="チケット・支援の購入パネルを、いまのチャンネルに置く（管理者だけ）")
        async def buy_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "shop", "購入パネル")

        @self.tree.command(name="subadmin", description="🛡 サブ管理者ロールを付ける・外す・一覧（管理者だけ）")
        @app_commands.describe(action="することを選ぶ", member="付ける・外す相手（一覧のときは不要）")
        @app_commands.choices(action=[app_commands.Choice(name="付ける", value="add"),
                                      app_commands.Choice(name="外す", value="remove"),
                                      app_commands.Choice(name="一覧", value="list")])
        async def subadmin_cmd(interaction: discord.Interaction, action: app_commands.Choice[str],
                               member: discord.Member | None = None):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await interaction.response.defer(ephemeral=True, thinking=True)
            await interaction.followup.send(await self.subadmin_action(interaction.guild, action.value, member), ephemeral=True)

        @self.tree.command(name="console-setup", description="Mac の遠隔操作パネルを、いまのチャンネルに置く（管理者だけ・チャンネルは管理者だけに見えるようにする）")
        async def console_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            ch = interaction.channel
            if isinstance(ch, discord.TextChannel):
                await interaction.response.defer(ephemeral=True, thinking=True)   # 権限の設定に時間がかかる → 先に返事
                try:   # このチャンネルは管理者とボットだけ（コマンドの出力が見えるため）
                    await ch.set_permissions(ch.guild.default_role, view_channel=False, reason="TN SHOP: 遠隔操作は管理者だけ")
                    await ch.set_permissions(ch.guild.me, view_channel=True, send_messages=True, read_message_history=True,
                                             manage_messages=True, embed_links=True, reason="TN SHOP: 遠隔操作")
                    for m in await support.owner_members(ch.guild, self.cfg.owners):
                        await ch.set_permissions(m, view_channel=True, send_messages=True, read_message_history=True)
                except discord.HTTPException as exc:
                    log.warning("free: console channel permissions failed (%s)", type(exc).__name__)
                    return await interaction.followup.send(   # 権限を変えられなかった → 置かない
                        "⛔ チャンネルの権限を変えられなかったので、遠隔操作パネルは置きません。"
                        "ボットに「権限の管理」が要ります。", ephemeral=True)
            self.settings.set("console_channel", interaction.channel_id)
            await self.place_panel(interaction, "console", "遠隔操作パネル",
                                   note="\nこのチャンネルは管理者とボットだけに見えるようにしました。")

        @self.tree.command(name="kuji-setup", description="TNくじ（1回200円）のパネルを、いまのチャンネルに置く（管理者だけ）")
        async def kuji_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "kuji", "TNくじパネル")

        @self.tree.command(name="ai-setup", description="AIに相談（Claude・回数を買って話す）パネルを、いまのチャンネルに置く（管理者だけ）")
        async def ai_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            if isinstance(interaction.channel, discord.TextChannel):
                await interaction.response.defer(ephemeral=True, thinking=True)
            await self.ai_channel_open(interaction.channel)
            await self.place_panel(interaction, "ai", "AIに相談パネル",
                                   note="\n会話は、このチャンネルに作る本人だけのスレッド（非公開）で行います。"
                                        "ボットに「非公開スレッドの作成」「スレッドでメッセージを送信」の権限が要ります。")

        @self.tree.command(name="psp-setup", description="プロスピ代行パネルを、いまのチャンネルに置く（管理者だけ）")
        async def psp_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "psp", "プロスピ代行パネル")

        @self.tree.command(name="boku-setup", description="ボク殺3代行パネルを、いまのチャンネルに置く（管理者だけ）")
        async def boku_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "boku", "ボク殺3代行パネル")

        @self.tree.command(name="prospi2-setup", description="プロスピ代行（新エンジン版）パネルを、いまのチャンネルに置く（管理者だけ）")
        async def prospi2_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "psp2", "プロスピ代行（新）パネル")

        @self.tree.command(name="phanpara-setup", description="ファンパレ代行パネルを、いまのチャンネルに置く（管理者だけ）")
        async def phanpara_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "phanpara", "ファンパレ代行パネル")

        @self.tree.command(name="recruit-setup", description="管理者募集のパネルを、いまのチャンネルに置く（管理者だけ）")
        async def recruit_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "recruit", "管理者募集パネル",
                                   note="\nパネルの「✏️ 内容を編集」で必要要項・前金・仕事・特典・条件を書き、「📣 全員に通知」で知らせます。")

        @self.tree.command(name="invite-setup", description="招待キャンペーンのパネルを、いまのチャンネルに置く（管理者だけ）")
        async def invite_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "invite", "招待キャンペーンパネル",
                                   note=("\nパネルの「🔛 開始／お休み」で始めます（始めた時刻より後に入った人が対象）。"
                                         if not self.invites.on else ""))

        @self.tree.command(name="news-setup", description="お知らせパネルを、いまのチャンネルに置く（管理者だけ）")
        async def news_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "news", "お知らせパネル",
                                   note="\n書く・消すは、管理パネル「📡 対応状況・システム」の「📢 お知らせ」からできます。")

        @self.tree.command(name="emergency", description="緊急用（Mac が止まったときに VPS のボットが使う）。いまの状態を見る（管理者だけ）")
        async def emergency(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await interaction.response.send_message(
                "✅ いまは **Mac のボット** が動いています（緊急用ボットは休み）。\n"
                "Mac が止まると、VPS の緊急用ボットが自動で入り、このコマンドで「状態・お知らせ・対応不可・チケット」が使えます。\n"
                + maclink.status_text(), ephemeral=True)

        @self.tree.command(name="status-setup", description="対応状況の表示を、いまのチャンネルに置く（管理者だけ）")
        async def status_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            await self.place_panel(interaction, "status", "対応状況の表示",
                                   note="\n切り替えは管理パネルの「🟢 / 🟡 / 🔴」ボタンでできます。")

        @self.tree.command(name="free-admin", description="無料代行の管理パネル（管理者だけ）")
        async def free_admin(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            kinds = list(core.ADMIN_KINDS)
            await interaction.response.send_message(admin.section_text(kinds[0], self), view=admin.VIEWS[kinds[0]](), ephemeral=True)
            for kind in kinds[1:]:
                await interaction.followup.send(admin.section_text(kind, self), view=admin.VIEWS[kind](), ephemeral=True)

        @self.tree.command(name="ticket-ai", description="チケットを作られたとき、AI（Haiku）がまず答える機能のオン／オフ（管理者だけ）")
        @app_commands.describe(on="オンにするなら True")
        async def ticket_ai_cmd(interaction: discord.Interaction, on: bool):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            self.settings.set("ticket_ai", bool(on))
            await interaction.response.send_message("🤖 チケットの AI 自動返信を **オン** にしました。" if on else "🤖 チケットの AI 自動返信を **オフ** にしました。",
                                                    ephemeral=True)

        @self.tree.command(name="setup-all", description="お客さん向けのパネルをまとめて置く（無いカテゴリ・チャンネルは作る・管理者だけ）")
        async def setup_all_cmd(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            if interaction.guild is None:
                return await interaction.response.send_message("サーバーの中で実行してください。", ephemeral=True)
            await interaction.response.defer(ephemeral=True, thinking=True)
            text = await self.setup_all(interaction.guild)
            await interaction.followup.send(text[:1900], ephemeral=True)

        @self.tree.command(name="panel-access", description="管理パネル・遠隔操作を見てよいロール・ボット（管理者だけ）")
        @app_commands.describe(role="許可する（または外す）ロール。管理者だけが持つロールにしてください",
                               bot="許可する（または外す）ボット", remove="外すとき True")
        async def panel_access(interaction: discord.Interaction, role: discord.Role | None = None,
                               bot: discord.User | None = None, remove: bool = False):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            from discord_free import opsreg
            await interaction.response.defer(ephemeral=True, thinking=True)
            if role is not None or bot is not None:
                r = await opsreg.call(self, "private_viewers_set", {"role": str(role.id) if role else "", "bot": str(bot.id) if bot else "",
                                                                    "state": "remove" if remove else "allow"}, who=interaction.user.id)
                await interaction.followup.send(r["text"] if r["ok"] else "⚠️ " + r["text"], ephemeral=True)
            r = await opsreg.call(self, "private_check", {}, who=interaction.user.id)
            await interaction.followup.send(r["text"][:1900], ephemeral=True)

        # ---- /setup：パネルの設置を1つのコマンドにまとめたもの（種類を選ぶ）。中身は上の各コマンドをそのまま呼ぶ。
        # 古い /xxx-setup は、しばらく残す（docs/PLAN_PANELS_VPS.md 計画1-4）。
        setup_table = {"ticket": ticket_setup, "admin": admin_setup, "qa": qa_setup, "record": record_setup,
                       "verify": verify_setup, "shop": buy_setup, "console": console_setup, "kuji": kuji_setup,
                       "ai": ai_setup, "psp": psp_setup, "recruit": recruit_setup, "invite": invite_setup, "news": news_setup, "status": status_setup}
        setup_names = [(g, f"{core.GAME_LABELS[g]}（代行の受付）") for g in core.GAMES] + list(SETUP_LABELS.items())

        @self.tree.command(name="setup", description="パネルを、いまのチャンネルに置く（種類を選ぶ・管理者だけ）")
        @app_commands.describe(kind="置くパネルの種類")
        @app_commands.choices(kind=[app_commands.Choice(name=n[:100], value=v) for v, n in setup_names])
        async def setup(interaction: discord.Interaction, kind: app_commands.Choice[str]):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            v = kind.value
            if v in promo.KINDS or v in community.PANEL_KINDS or v in ("vend", "guide"):
                return await self.place_panel(interaction, v, SETUP_LABELS[v] + "パネル")
            if v in core.GAMES:
                return await free_setup.callback(interaction, app_commands.Choice(name=core.GAME_LABELS[v], value=v))
            await setup_table[v].callback(interaction)

        if callable(getattr(self, "_extra_setup", None)):
            self._extra_setup()
        if getattr(self, "SOLO", False):   # 一本化モード：vp- は全サーバー、TN SHOP の管理用は本店・サブ店舗だけ
            return await self.solo_sync()
        if self.cfg.guild_id:
            guild = discord.Object(id=self.cfg.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            for gid in self.sub_guild_ids():   # 🏬 サブ店舗（2026-12-08）にも同じコマンド
                try:
                    sub = discord.Object(id=gid)
                    self.tree.copy_global_to(guild=sub)
                    await self.tree.sync(guild=sub)
                except discord.HTTPException:
                    log.exception("free: sub guild command sync failed (%s)", gid)
        else:
            await self.tree.sync()

    async def on_ready(self):
        log.warning("discord free bot ready as %s（管理者 %d人）", self.user, len(self.cfg.owners))
        if not self._refreshed:
            self._refreshed = True
            for step in (self.refresh_panels, self.news_split, self.after_restart, self.resume_watches, self.psp_tidy, self.psp2_tidy, self.boku_tidy, self.phanpara_tidy, self.console_resume,
                         self.run_boot_ops,
                         self.open_bots_on_boot):   # ここで失敗しても、見張り・VPS との連絡は必ず始める
                try:
                    await step()
                except Exception:  # noqa: BLE001
                    log.exception("free: startup step failed (%s)", step.__name__)
            self._watch_task = asyncio.create_task(self.watch_loop())
            loop = asyncio.get_running_loop()
            maclink.start(self.heartbeat_info, self.take_handoff,
                          lambda: asyncio.run_coroutine_threadsafe(self.refresh_panels(), loop),
                          response_fn=lambda res: vpslink.handle_response(self, loop, res),   # VPS の管理画面からの操作
                          sleep_fn=vpslink.sleep_seconds)   # 通信だけ切れていた → メンテ表示を戻す   # VPS の見張り・バックアップ・緊急用ボットとの引き継ぎ

    # ---- 遠隔操作のコンソール（shell.py）
    def console_live(self) -> bool:
        return bool(self.console and self.console.alive())

    def console_tail(self) -> str:
        """パスワードを聞かれているかを見る文（tmux 版は tmux の画面・再起動の前の分も）。"""
        sess = self.console
        if sess is not None and hasattr(sess, "screen_text"):
            return sess.screen_text(5)
        return self.screen.transcript

    async def console_open(self, ia: discord.Interaction) -> None:
        if self.console_live() or getattr(self, "_console_opening", False):
            return await admin._send(ia, "🟢 もう開いています。")
        self._console_opening = True   # 2回続けて押しても、シェルは1つだけ
        try:
            await ia.response.defer(ephemeral=True, thinking=True)
            if shell.tmux_ok():   # tmux があれば、ボットを再起動しても続くシェルにする
                self.console = await asyncio.to_thread(shell.TmuxSession, ia.user.id, ia.channel_id)
            else:
                self.console = await asyncio.to_thread(shell.Session, ia.user.id, ia.channel_id)
            self.settings.set("console_live", {"owner": ia.user.id, "channel": ia.channel_id,
                                               "persistent": bool(self.console.persistent)})
        finally:
            self._console_opening = False
        self.screen = shell.Screen()
        admin.console.audit(ia.user.id, "コンソールを開いた")
        await self.notify(f"🖥 **遠隔操作のコンソールが開かれました**（<@{ia.user.id}>）")
        self.screen.shown = shell.result_message(None)
        self.screen.message = await ia.channel.send(self.screen.shown, view=admin.ScreenView())
        self._console_task = asyncio.create_task(self.console_pump())
        how = "このチャンネルにそのまま打ってください（何行でも貼れます）" if self.content_intent else "「⌨️ 入力」ボタンから入れてください"
        await ia.followup.send(f"🟢 コンソールを開きました。{how}。画面には直前のコマンドの結果だけ出ます"
                               f"（`^C` で中断・{shell.IDLE_CLOSE // 60}分さわらないと閉じます。動いている途中は閉じません）。", ephemeral=True)
        await self.refresh_panels({"console"})

    async def console_input(self, ia: discord.Interaction, text: str) -> None:
        if not self.console_live() or ia.user.id != self.console.owner:
            return await admin._send(ia, "⚪ コンソールが開いていないか、開いた本人ではありません。")
        self.console_send(ia.user.id, text)
        await ia.response.defer()   # 返事のメッセージは出さない（画面がそのまま動く）

    def console_send(self, uid: int, text: str) -> str:
        """コンソールへの入力（チャンネルに打った・⌨️ 入力・🔁 さっきの、で共通）。戻り値 "password"／"script"／"line"。
        パスワードを聞かれている → その1行はパスワード（記録しない）。何行も → 1つの台本にしてまとめて実行。"""
        self.console.take_into(self.screen)
        if shell.asks_password(self.console_tail()):   # sudo などのパスワードを聞かれている → 記録に残さない
            self.console.write(text.strip("\n") + "\n")
            admin.console.audit(uid, "パスワードを入力（中身は記録しない）")
            return "password"
        t = text.strip("\n")
        if "\n" in t and t.strip() not in shell.SPECIAL:
            self.console.send_script(t)
            kind = "script"
        else:
            self.console.send(t)
            kind = "line"
        admin.console.audit(uid, f"入力（{len(text)}文字・中身は記録しない）" if text.strip() else "入力（Enter）")
        return kind

    async def console_pump(self) -> None:
        """出力を画面に書き足す。終わった・15分さわらない → 閉じる。"""
        while self.console:
            await asyncio.sleep(1.5)
            sess = self.console
            if sess is None:
                break
            out = sess.take()
            if out:
                self.screen.feed(out)
            self.screen.dirty = False
            res = sess.last_result()
            text = shell.result_message(res, waiting_pw=shell.asks_password(self.console_tail()))
            if text != self.screen.shown or self.screen.message is None or self.screen.pushed_down:   # 変わったときだけ書き換える
                try:
                    ch = self.get_channel(sess.channel_id) or await self.fetch_channel(sess.channel_id)
                    if self.screen.message is None or self.screen.pushed_down:
                        old, self.screen.message = self.screen.message, await ch.send(text, view=admin.ScreenView())
                        self.screen.pushed_down = False
                        if old is not None:   # 古い画面は消す（いつも一番下に1つだけ。iPhone でスクロールしなくて済む）
                            try:
                                await old.delete()
                            except discord.HTTPException:
                                pass
                    else:
                        await self.screen.message.edit(content=text)
                    self.screen.shown = text
                except discord.NotFound:   # 画面のメッセージが消された → 次の回で一番下に出し直す
                    self.screen.message = None
                except discord.HTTPException:
                    log.exception("free: console screen failed")
            if not sess.alive():
                await self.console_close("シェルが終わりました")
            elif sess.idle():
                await self.console_close("しばらく何も起きなかったので自動で閉じました")

    async def console_resume(self) -> None:
        """起動時：再起動の前から tmux で動いているコンソールにつなぎ直す（画面を一番下に出し直す）。
        持ち主の記録が無いのに残っている tmux は止める（だれのものか分からないシェルを残さない）。"""
        rec = self.settings.get("console_live") or {}
        alive = await asyncio.to_thread(shell.tmux_exists)
        if not rec.get("persistent") or not alive:
            if alive:
                await asyncio.to_thread(shell.tmux_kill)
                log.warning("free: 持ち主の分からない tmux のコンソールを止めました")
            if rec:
                self.settings.set("console_live", {})
            return
        try:
            self.console = await asyncio.to_thread(shell.TmuxSession, int(rec["owner"]), int(rec["channel"]), True)
        except Exception:  # noqa: BLE001
            log.exception("free: console resume failed")
            self.settings.set("console_live", {})
            return
        self.screen = shell.Screen()
        admin.console.audit(int(rec["owner"]), "コンソールにつなぎ直した（ボットの再起動のあと・シェルは続いている）")
        try:
            ch = self.get_channel(int(rec["channel"])) or await self.fetch_channel(int(rec["channel"]))
            await ch.send("🔄 ボットが再起動しましたが、**コンソールはそのまま続いています**（動いていたコマンドも止まっていません）。")
            self.screen.shown = shell.result_message(None)
            self.screen.message = await ch.send(self.screen.shown, view=admin.ScreenView())
        except discord.HTTPException:
            log.exception("free: console resume message failed")
        self._console_task = asyncio.create_task(self.console_pump())
        await self.refresh_panels({"console"})

    async def console_close(self, why: str) -> None:
        sess, self.console = self.console, None
        if sess is None:
            return
        self.settings.set("console_live", {})
        await asyncio.to_thread(sess.close)
        admin.console.audit(sess.owner, "コンソールを閉じた：" + why)
        try:
            if self.screen.message is not None:   # 画面は残すが、ボタンは外す
                await self.screen.message.edit(content=shell.result_message(sess.last_result(), live=False), view=None)
            ch = self.get_channel(sess.channel_id) or await self.fetch_channel(sess.channel_id)
            await ch.send(f"⏹ コンソールを閉じました（{why}）。")
        except discord.HTTPException:
            pass
        await self.refresh_panels({"console"})

    # ---- 再起動・Mac の停止への備え
    EXPIRED = ("⚠️ この画面は、お店のサーバーが再起動したため使えなくなりました。\n"
               "お手数ですが、パネルからもう一度操作してください。お支払い済みの注文は、下の「🔄 自分の状況」から続けられます。")

    def _handled(self, interaction: discord.Interaction) -> bool:
        """このボタン・フォームを受ける処理が、いまの Bot にあるか（再起動の前に出した画面は、もう無い）。"""
        store = self._connection._view_store
        data = interaction.data or {}
        cid = str(data.get("custom_id") or "")
        if interaction.type == discord.InteractionType.modal_submit:
            return cid in store._modals
        if interaction.type != discord.InteractionType.component:
            return True
        if any(p.fullmatch(cid) for p in store._dynamic_items):
            return True
        key = (int(data.get("component_type") or 0), cid)
        mid = interaction.message.id if interaction.message else None
        return key in store._views.get(mid, {}) or key in store._views.get(None, {})

    async def on_interaction(self, interaction: discord.Interaction):
        """古い画面（再起動の前に出したもの）を押されたら、「応答しませんでした」で終わらせずに案内する。"""
        if self.invites.on:   # 🤝 招待キャンペーン：入った人がボットを初めて使ったとき、だれの招待か記録する（返事はしない）
            try:
                await self.invite_touch(interaction)
            except Exception:  # noqa: BLE001  ここで失敗しても、押したボタンは動かす
                log.exception("free: invite touch failed")
        if interaction.type not in (discord.InteractionType.component, discord.InteractionType.modal_submit):
            return
        if self._handled(interaction) or interaction.response.is_done():   # 本来の処理がもう返事をしていれば何もしない（2026-12-09）
            return
        try:
            v = discord.ui.View(timeout=None)
            v.add_item(status_button())
            await interaction.response.send_message(self.EXPIRED, ephemeral=True, view=v)
        except (discord.HTTPException, discord.InteractionResponded):   # 本来の処理が同時に返事をしたときは何もしない
            pass

    async def dm(self, uid: int, text: str, view: discord.ui.View | None = None, fallback: bool = True) -> bool:
        """お客さんに DM を送る（DM を閉じている人には送れない。そのときは何もしない）。"""
        try:
            user = self.get_user(uid) or await self.fetch_user(uid)
            await user.send(text, view=view) if view else await user.send(text)
            return True
        except discord.HTTPException:
            if fallback and not getattr(self, "IS_PRO", False) and _pro_running():   # 🤝 TN SHOP にいない人（提携サーバーのお客さん）には VEGA Pro から
                from discord_free import vegapro
                return await vegapro.CURRENT["pro"].dm(uid, text, view)
            return False

    async def after_restart(self) -> None:
        """起動したとき：再起動・Mac の停止で中断された注文のお客さんに知らせる（1注文1回だけ）。管理者にも起動を知らせる。"""
        rows = await asyncio.to_thread(self._rows)
        told = set(self.settings.get("restart_notified") or [])
        resumed = set(self.settings.get("auto_resumed") or [])
        now, sent, auto = time.time(), 0, 0
        p = self.settings.get("restart_pending") or {}
        if p:   # 予約した再起動が終わった
            self.settings.set("restart_pending", {})
        for r in rows:
            if not r.get("user") or r["order"] in told or now - float(r.get("created") or 0) > 2 * 86400:
                continue
            if watch.is_restart_interrupt(r):
                told.add(r["order"])
                uid = int(r["user"])
                if now - float(r.get("created") or 0) <= ops.AUTO_RESUME_WITHIN and r["order"] not in resumed:
                    resumed.add(r["order"])   # 自動でやり直すのは1注文1回だけ（やり直しでまた落ちる、をくり返さない）
                    self.settings.set("auto_resumed", sorted(resumed)[-500:])
                    kind, job, _msg, _data = await asyncio.to_thread(self.free.retry, uid, r["order"])
                    if kind == "done" and job:
                        self.active[uid] = ("job", job)
                        self.watch_job(uid, job)   # 裏で進み具合を見張って、変わるたびに DM
                        auto += 1
                        v = discord.ui.View(timeout=None)
                        v.add_item(status_button())
                        await self.dm(uid, watch.resumed_text(r), v)
                        continue
                v = retry_view(self, r["order"])
                v.add_item(status_button())
                if await self.dm(uid, watch.restart_text(r), v):
                    sent += 1
        self.settings.set("restart_notified", sorted(told)[-500:])
        await self.alert("restart", f"🔁 ボットが起動しました。中断された注文：自動で続きから再開 {auto}件・"
                                    f"やり直しのボタンを DM {sent}人。", every=0)

    def _rows(self) -> list[dict]:
        try:
            self.free.A._reconcile_orders()   # 実行の結末を注文に反映してから読む（お店の画面と同じ）
        except Exception:  # noqa: BLE001
            log.exception("free: reconcile failed")
        return self.free.recent_orders(None, 300)

    WATCH_EVERY = 20         # 注文の変化を見る間隔（秒）
    HEALTH_EVERY = 1800      # 接続の健康診断の間隔（秒）

    MAC_EVERY = 600          # Mac の健康診断の間隔（秒）

    async def watch_loop(self) -> None:
        last_health = last_mac = 0.0
        while not self.is_closed():
            try:
                await self.watch_once()
                if time.time() - last_health > self.HEALTH_EVERY:
                    last_health = time.time()
                    await self.health_check()
                if time.time() - last_mac > self.MAC_EVERY:
                    last_mac = time.time()
                    await self.mac_check()
                await self.report_tick()
                await self.psp2_resume_tick()
                await self.phanpara_resume_tick()
                await self.phanpara_stock_tick()
                await self.restart_tick()
                await self.invite_tick()
                await self.xbot_tick()
                await self.muse_tick()
                await self.freellm_tick()
                await self.codexrc_tick()
            except Exception:  # noqa: BLE001  見張りが落ちてもお店は止めない
                log.exception("free: watch failed")
            await asyncio.sleep(self.WATCH_EVERY)

    # ---- 🐦 X 自動化（xbot を Mac で動かす。くわしくは xbotmac.py）
    XBOT_EVERY = 30          # 見る間隔（秒）
    XBOT_START_GAP = 120     # 起動し直すのは、前に起動してからこの秒数あと（すぐ落ちるときに連打しない）
    XBOT_NOTIFY_MAX = 10     # 1回の通知に載せる記録の数

    async def xbot_tick(self) -> None:
        """常駐が止まっていたら起動し直す・知らせるべき記録（失敗・要対応・投稿の結果）を通知・状態が変わったらパネルを更新。"""
        from discord_free import xbotmac
        now = time.time()
        if now - getattr(self, "_xbot_at", 0.0) < self.XBOT_EVERY:
            return
        self._xbot_at = now
        if not await asyncio.to_thread(xbotmac.installed):
            return
        on = bool(self.settings.get("xbot_on"))
        pid = await asyncio.to_thread(xbotmac.worker_pid)
        if on and not pid:
            started = getattr(self, "_xbot_started", 0.0)
            if now - started >= self.XBOT_START_GAP:
                if started and now - started < 15 * 60:   # 起動してもすぐ止まる
                    await self.alert("xbot_crash", "⚠️ **X自動化の常駐が、起動してもすぐ止まります**。"
                                                   "ログは Mac の ~/catsdaiko-host/logs/xbot.log（Claude に「xbot のログを見て」と頼めます）。")
                self._xbot_started = now
                pid = await asyncio.to_thread(xbotmac.start_worker)
                log.warning("free: xbot worker started (%s)", pid)
        seen = self.settings.get("xbot_event_seen")
        if seen is None:   # はじめて：いまある記録は知らせない
            self.settings.set("xbot_event_seen", await asyncio.to_thread(xbotmac.last_event_id))
            seen = None
        events = await asyncio.to_thread(xbotmac.events_after, int(seen or 0)) if seen is not None else []
        if events:
            self.settings.set("xbot_event_seen", int(events[-1]["id"]))
            lines = [xbotmac.event_line(e) for e in events if xbotmac.worth_notifying(e)]
            if lines:
                more = len(lines) - self.XBOT_NOTIFY_MAX
                await self.notify("🐦 **X自動化**\n" + "\n".join(lines[:self.XBOT_NOTIFY_MAX])
                                  + (f"\n…ほか {more}件（管理パネル「🐦 X自動化」→「🧾 記録」）" if more > 0 else ""))
        try:
            await self.x_invite_keep()
        except Exception:  # noqa: BLE001  招待の見張りが落ちても、X の見張りは続ける
            log.exception("free: x_invite_keep failed")
        sm = await asyncio.to_thread(xbotmac.summary)
        st, s = sm["status"], sm["settings"]
        sig = ((s.get("invite_check") or {}).get("ok"), (s.get("profile_invite") or {}).get("ok"), bool(sm["pid"]), on, s.get("paused"), s.get("dry_run"), s.get("dm_enabled"), st.get("logged_in"),
               sm["scheduled"], sm["handoffs"], sm["rules_on"], tuple(p["id"] for p in sm["upcoming"]),
               tuple(p["at"] for p in sm["upcoming"]))
        if sig != getattr(self, "_xbot_sig", None):
            self._xbot_sig = sig
            await self.refresh_panels({"xbot"})

    async def boku_install(self, guild) -> str:
        """👹 ボク殺3代行の注文チャンネルを、プロスピ（無ければにゃんこ）のチャンネルの隣に作り、パネルを置く（2026-12-08）。
        見え方はカテゴリと同じ（だれでも見える）・書き込みはほかの公開チャンネルと同じく締める。もうあればパネルを最新にするだけ。"""
        if guild is None:
            raise ValueError("サーバーが見つかりません。")
        cid = self.settings.get("boku_channel")
        ch = guild.get_channel(int(cid)) if cid else None
        if ch is None:
            near = next((c for c in (self._panel_channel(k) for k in ("psp", "nyanko", "tsum", "puni")) if c is not None), None)
            if near is None:
                raise ValueError("ゲームの注文チャンネル（プロスピ・にゃんこ など）が見つかりません。")
            ch = await guild.create_text_channel("👹｜ボク殺3代行", category=near.category, reason="ボク殺3代行のパネル",
                                                 topic="君の目的は僕を殺すこと3 の代行（ご注文はパネルから）")
            self.settings.set("boku_channel", int(ch.id))
            try:
                await ch.move(after=near, sync_permissions=True, reason="ほかのゲームの注文チャンネルの隣へ")
            except discord.HTTPException:
                log.warning("free: ボク殺3のチャンネルを動かせませんでした")
            if self.settings.get("lock_public"):
                await support.lock_channel(ch, guild, await support.keep_list(guild, self.cfg.owners))
        state = await self._place(ch, "boku")
        await self.refresh_panels({"guide"})   # 📖 利用方法のゲームの一覧にも出す
        return f"👹 <#{ch.id}> にボク殺3代行のパネルを{'置きました' if state == 'placed' else '最新にしました'}。"

    async def phanpara_install(self, guild) -> str:
        """🌀 ファンパレ代行の注文チャンネルを、ボク殺3（無ければプロスピ等）の隣に作り、パネルを置く。
        すでにパネル／同名チャンネルがあれば、重複して作らずそのパネルを最新にする。"""
        if guild is None:
            raise ValueError("サーバーが見つかりません。")
        setting_key = f"phanpara_channel_{int(guild.id)}" if getattr(guild, "id", None) else "phanpara_channel"
        cid = self.settings.get(setting_key) or self.settings.get("phanpara_channel")
        ch = guild.get_channel(int(cid)) if cid else None
        if ch is None:
            for _key, panel_cid, _mid, kind in self.panels.entries():
                if kind == "phanpara":
                    candidate = guild.get_channel(panel_cid)
                    if candidate is not None:
                        ch = candidate
                        break
        if ch is None:
            ch = next((c for c in guild.text_channels
                       if self._norm_name(c.name) == self._norm_name("🌀｜ファンパレ代行")), None)
        if ch is None:
            near = next((c for c in (self._panel_channel(k)
                                     for k in ("boku", "psp2", "psp", "nyanko", "tsum", "puni"))
                         if c is not None and getattr(c, "guild", None) is guild), None)
            if near is None:
                # サブ店舗ではパネル台帳の先頭が本店のチャンネルになるため、同じサーバーの同名チャンネルを探す。
                for name in ("👹｜ボク殺3代行", "⚾｜プロスピ代行", "🐱｜にゃんこ代行",
                             "🟢｜ツムツム代行", "👻｜ぷにぷに代行"):
                    near = next((c for c in guild.text_channels
                                 if self._norm_name(c.name) == self._norm_name(name)), None)
                    if near is not None:
                        break
            if near is None:
                raise ValueError("ゲームの注文チャンネル（ボク殺3・プロスピ・にゃんこ など）が見つかりません。")
            ch = await guild.create_text_channel(
                "🌀｜ファンパレ代行", category=near.category, reason="ファンパレ代行のパネル",
                topic="呪術廻戦 ファントムパレードの代行・石垢在庫販売（ご注文はパネルから）")
            try:
                await ch.move(after=near, sync_permissions=True, reason="ほかのゲームの注文チャンネルの隣へ")
            except discord.HTTPException:
                log.warning("free: ファンパレのチャンネルを動かせませんでした")
            if self.settings.get("lock_public"):
                await support.lock_channel(ch, guild, await support.keep_list(guild, self.cfg.owners))
        self.settings.set(setting_key, int(ch.id))
        state = await self._place(ch, "phanpara")
        await self.refresh_panels({"guide"})   # 📖 利用方法のゲームの一覧にも出す
        return f"🌀 <#{ch.id}> にファンパレ代行のパネルを{'置きました' if state == 'placed' else '最新にしました'}。"

    async def guide_install(self, guild) -> str:
        """📖 利用方法のチャンネルを「📌 はじめに」のいちばん上に作り（見え方はカテゴリと同じ・書き込みは締める）、パネルを置く。
        もうあればパネルを最新にするだけ。"""
        if guild is None:
            raise ValueError("サーバーが見つかりません。")
        cid = self.settings.get("guide_channel")
        ch = guild.get_channel(int(cid)) if cid else None
        if ch is None:
            cat = next((c for c in guild.categories if guide.CATEGORY_HINT in c.name), None)
            if cat is None:
                raise ValueError("カテゴリ「はじめに」が見つかりません。")
            ch = await guild.create_text_channel(guide.CHANNEL_NAME, category=cat, reason="利用方法のパネル",
                                                 topic="はじめての方へ：注文の流れ・各チャンネルの案内")
            self.settings.set("guide_channel", int(ch.id))
            try:
                await ch.move(beginning=True, category=cat, sync_permissions=True, reason="はじめに のいちばん上へ")
            except discord.HTTPException:
                log.warning("free: 利用方法のチャンネルを上に動かせませんでした")
            if self.settings.get("lock_public"):   # ほかの公開チャンネルと同じく、書き込みは締める（ボット・管理者は書ける）
                await support.lock_channel(ch, guild, await support.keep_list(guild, self.cfg.owners))
        state = await self._place(ch, "guide")
        return f"📖 <#{ch.id}> に利用方法のパネルを{'置きました' if state == 'placed' else '最新にしました'}。"

    # ---- 🤝 Muse Bridge（くわしくは musebridge.py・2026-12-07）
    MUSE_EVERY = 60

    async def codexrc_tick(self) -> None:
        """📱 Codex のリモート操作（discord_free/codexrc.py）：止まっていれば起こす（1分ごと・設定 codex_rc_on が False なら何もしない）。"""
        if self.settings.get("codex_rc_on") is False:
            return
        if time.time() - getattr(self, "_codexrc_at", 0.0) < 60:
            return
        self._codexrc_at = time.time()
        from discord_free import codexrc
        try:
            if await asyncio.to_thread(codexrc.launchd_managed):
                return   # root の見張り役（LaunchDaemon）がいる → ボットは見張らない（二重にしない）
            if await asyncio.to_thread(codexrc.installed) and not await asyncio.to_thread(codexrc.running):
                line = await asyncio.to_thread(codexrc.start)
                log.warning("free: Codex のリモート操作を起動しました（%s）", line[:80])
        except Exception:  # noqa: BLE001  Codex の不調でお店は止めない
            log.exception("free: codexrc tick failed")

    async def freellm_tick(self) -> None:
        """🆓 FreeLLM（discord_free/freellm.py）：入れてあって止まっていれば起こす（1分ごと・設定 freellm_on が False なら何もしない）。"""
        if self.settings.get("freellm_on") is False:
            return
        if time.time() - getattr(self, "_freellm_at", 0.0) < 60:
            return
        self._freellm_at = time.time()
        from discord_free import freellm
        try:
            if await asyncio.to_thread(freellm.installed) and not await asyncio.to_thread(freellm.pid):
                n = await asyncio.to_thread(freellm.start)
                log.warning("free: FreeLLM を起動しました（%s）", n)
        except Exception:  # noqa: BLE001  FreeLLM の不調でお店は止めない
            log.exception("free: freellm tick failed")

    async def muse_tick(self) -> None:
        """1分ごと：muse-bridge を取り込み、お願いを振り分ける（重い道具もあるので裏で・重ならないように）。"""
        await self.muse_ssh_tick()
        if not self.settings.get("muse_on"):
            return
        t = getattr(self, "_muse_task", None)
        if (t is not None and not t.done()) or time.time() - getattr(self, "_muse_at", 0.0) < self.MUSE_EVERY:
            return
        self._muse_at = time.time()
        self._muse_task = asyncio.create_task(self.muse_cycle())

    async def muse_ssh_tick(self) -> None:
        """🔑 SSH の入口（musessh.py）：開いているのに止まっていれば起こす・閉じているのに動いていれば止める・ログインを知らせる。"""
        from discord_free import musessh
        try:
            on = bool(self.settings.get("muse_ssh_on"))
            r = await asyncio.to_thread(musessh.running)
            if on and not all(r.values()):
                await asyncio.to_thread(musessh.start)
            elif not on and any(r.values()):
                await asyncio.to_thread(musessh.stop)
            lines, pos = await asyncio.to_thread(musessh.new_logins, int(self.settings.get("muse_ssh_log_at") or 0))
            if pos != int(self.settings.get("muse_ssh_log_at") or 0):
                self.settings.set("muse_ssh_log_at", pos)
            ch = self._panel_channel("muse") if lines else None
            if ch is not None:
                await ch.send("🔑 **Muse が SSH でこの Mac に入りました**\n```\n" + "\n".join(x[-160:] for x in lines) + "\n```"
                              "-# 心当たりがなければ、パネルの「🔑 SSH の入口」で閉じて、鍵を消してください。",
                              allowed_mentions=discord.AllowedMentions.none())
        except Exception:  # noqa: BLE001  入口の不調でボットは止めない
            log.exception("free: muse ssh tick failed")
            await self.alert("muse_ssh_fail", "⚠️ **Muse の SSH の入口がうまく動きません**。ログを見てください。")

    def _muse_owner(self) -> int:
        return int(sorted(self.cfg.owners)[0]) if self.cfg.owners else 0

    async def muse_tool(self, name: str, inp: dict) -> tuple[str, bool]:
        """見るだけの道具（管理AI と同じ）。台帳の見るだけの操作は、オーナーとして呼ぶ（読むだけ）。"""
        from types import SimpleNamespace
        return await self.admin_ai_tool(SimpleNamespace(owner=self._muse_owner()), name, inp)

    async def muse_status_text(self) -> str:
        from discord_free import xbotmac
        parts = [await self.admin_ai_status()]
        try:
            parts.append("## 売上\n" + await asyncio.to_thread(admin.sales_text, self.free.A.paypay_gateway))
        except Exception:  # noqa: BLE001
            pass
        try:
            if await asyncio.to_thread(xbotmac.installed):
                parts.append("## X自動化\n" + await asyncio.to_thread(xbotmac.panel_text, bool(self.settings.get("xbot_on"))))
        except Exception:  # noqa: BLE001
            pass
        return "\n\n".join(parts)

    async def muse_cycle(self) -> int:
        """取り込み → お願いを1つずつ（見るだけはすぐ・変えるものは承認カード・だめなものは理由）→ 書き戻し。戻り値は扱った数。"""
        from discord_free import musebridge as M
        from discord_free import opsreg
        done = 0
        try:
            if not await asyncio.to_thread(M.ready):
                await asyncio.to_thread(M.clone)
            await asyncio.to_thread(M.pull)
            if not getattr(self, "_muse_ops_written", False):
                await asyncio.to_thread(M.write_operations, opsreg.REG)
                self._muse_ops_written = True
            if time.time() - float(self.settings.get("muse_status_at") or 0) > M.STATUS_EVERY:
                await asyncio.to_thread(M.write_status, await self.muse_status_text())
                self.settings.set("muse_status_at", time.time())
            view, change = adminai.operations(opsreg.REG)
            now = time.time()
            self._muse_hour = [x for x in getattr(self, "_muse_hour", []) if now - x < 3600]
            for path in (await asyncio.to_thread(M.inbox))[:M.PER_TICK]:
                if len(self._muse_hour) >= M.PER_HOUR:
                    break
                self._muse_hour.append(now)
                done += 1
                try:
                    req = await asyncio.to_thread(M.parse, path)
                except M.BridgeError as e:
                    rid = path.stem if M.ID_RE.match(path.stem) else time.strftime("bad-%Y%m%d-%H%M%S")
                    await asyncio.to_thread(M.write_result, rid, "?", "refused", str(e))
                    await asyncio.to_thread(M.move, path, "refused")
                    continue
                kind, why = M.classify(req, view, change)
                if kind == "refuse":
                    await asyncio.to_thread(M.write_result, req["id"], req["tool"], "refused", why, req["reason"])
                    await asyncio.to_thread(M.move, path, "refused")
                elif kind == "auto":
                    text, err = await self.muse_tool(req["tool"], req["input"])
                    await asyncio.to_thread(M.write_result, req["id"], req["tool"], "error" if err else "done", text, req["reason"])
                    await asyncio.to_thread(M.move, path, "done")
                elif self.settings.get("muse_free") and req["tool"] not in M.ALWAYS_ASK:
                    # 🔓 承認なしモード（2026-12-08 オーナーの指示）：承認カードを出さずにすぐ実行し、チャンネルには「やったこと」だけ知らせる
                    text, state = await self.muse_run(req, self._muse_owner())
                    await asyncio.to_thread(M.write_result, req["id"], req["tool"], state, text, req["reason"])
                    await asyncio.to_thread(M.move, path, "done")
                    admin.console.audit(self._muse_owner(), f"Muse のお願い {req['id']}（{req['tool']}）を承認なしで実行")
                    await self.muse_notice(req, state, text)
                elif await asyncio.to_thread(M.waiting_count) >= M.WAIT_MAX:
                    await asyncio.to_thread(M.write_result, req["id"], req["tool"], "refused",
                                            f"承認待ちが{M.WAIT_MAX}件たまっているので受け付けません。オーナーが片づけてから、もう一度。", req["reason"])
                    await asyncio.to_thread(M.move, path, "refused")
                else:
                    card = await self.muse_card(req, change)
                    await asyncio.to_thread(M.move, path, "waiting")
                    await asyncio.to_thread(M.write_result, req["id"], req["tool"], "waiting",
                                            "オーナーの Discord に承認カードを出しました。✅ が押されたら実行して、ここを書き直します。\n\n" + card, req["reason"])
            await asyncio.to_thread(M.commit_push, f"Mac：お願い {done}件を処理" if done else "Mac：状態を更新")
            self.settings.set("muse_synced", time.time())
        except Exception as exc:  # noqa: BLE001  連絡口の不調でボットは止めない
            log.exception("free: muse bridge failed")
            await self.alert("muse_fail", f"⚠️ **Muse の連絡口（muse-bridge）がうまく動きません**（{type(exc).__name__}）。ログを見てください。")
        return done

    async def muse_card(self, req: dict, change: dict) -> str:
        """承認カードを「🤝｜muse」に出す（無ければ管理者に DM）。戻り値はカードの文。"""
        from discord_free import musebridge as M
        tool, inp = req["tool"], req["input"]
        head = f"🤝 **Muse からのお願い** `{req['id']}`\n"
        if tool == M.APPROVE_OP:
            op = change[str(inp.get("name"))]
            body = adminai.change_card(op, adminai.args_dict(inp.get("args")), req["reason"])
        elif tool == "register_ssh_key":
            from discord_free import musessh
            fp = await asyncio.to_thread(musessh.fingerprint, " ".join(str(inp.get("public_key") or "").split()))
            body = ("🔑 **Muse が SSH の鍵を登録したいと言っています**（登録すると、入口が開いているあいだ Muse がこの Mac に直接入れます）\n"
                    f"```\n{fp}\n```理由：{req['reason'] or '（なし）'}\n-# 押すまで登録しません（暗証番号＋6桁を30分以内に通していないと、先に求めます）。")
        elif tool == "run_shell":
            body, _err = adminai.exec_card("run_shell", {"command": inp.get("command"), "reason": inp.get("reason") or req["reason"]})
        else:   # deploy
            log_ = await asyncio.to_thread(M.pending_commits)
            body = ("🚀 **反映（deploy）**：マージ済みの discord-free を取り込み → テスト全部 → 通ったら安全再起動\n"
                    f"```\n{(log_ or '（新しいコミットは無いかもしれません）')[:1200]}\n```理由：{req['reason'] or '（なし）'}\n"
                    "-# 押すまで実行しません（暗証番号＋6桁を30分以内に通していないと、先に求めます）。")
        text = (head + body)[:1990]
        ch = self._panel_channel("muse")
        if ch is not None:
            await ch.send(text, view=muse_view(req["id"]), allowed_mentions=discord.AllowedMentions.none())
        else:
            for o in self.cfg.owners:
                await self.dm(int(o), text, muse_view(req["id"]))
        return text

    async def muse_run(self, req: dict, who: int) -> tuple[str, str]:
        """変える操作・コマンド・反映を実際に動かす（承認後・または承認なしモード）。戻り値は (結果の文, done|error)。"""
        from discord_free import musebridge as M
        from discord_free import opsreg
        if req["tool"] == M.APPROVE_OP:
            r = await opsreg.call(self, str(req["input"].get("name")), adminai.args_dict(req["input"].get("args")), who=who, via="discord")
            return f"{r['title']}：{r['text']}", ("done" if r["ok"] else "error")
        if req["tool"] == "run_shell":
            text = await asyncio.to_thread(adminai.do_exec, "run_shell", {"command": req["input"].get("command")})
            return text, ("done" if text.startswith("終了コード 0") or text.startswith("✅") else "error")
        if req["tool"] == "register_ssh_key":
            from discord_free import musessh
            text = await asyncio.to_thread(musessh.add_key, req["input"].get("public_key"))
            if not text.startswith("✅"):
                return text, "error"
            if not self.settings.get("muse_ssh_on"):
                text += "\n（SSH の入口はいま閉じています。オーナーが「🔑 SSH の入口」を開くと入れます）"
            return text + "\n\n" + await asyncio.to_thread(musessh.how_to), "done"
        text = await asyncio.to_thread(M.deploy)
        return text, ("done" if text.startswith("✅") or text.startswith("新しいコミット") else "error")

    async def muse_notice(self, req: dict, state: str, text: str) -> None:
        """承認なしモードで実行したことを「🤝｜muse」に知らせる（ボタンなし・後から見返せるように）。"""
        tool, inp = req["tool"], req["input"]
        what = (f"```bash\n{str(inp.get('command') or '')[:800].replace('```', 'ˋˋˋ')}\n```" if tool == "run_shell"
                else f"`{inp.get('name')}`" if tool != "deploy" else "反映（deploy）")
        first = adminai.redact(text).splitlines()[0][:200] if text else ""
        msg = (f"🔓 **Muse が承認なしで実行** `{req['id']}`（{tool}）\n{what}\n理由：{req['reason'] or '（なし）'}\n"
               f"→ {'✅' if state == 'done' else '⚠️'} {first}")[:1990]
        try:
            ch = self._panel_channel("muse")
            if ch is not None:
                await ch.send(msg, allowed_mentions=discord.AllowedMentions.none())
        except Exception:  # noqa: BLE001  知らせが送れなくても実行は済んでいる
            log.exception("free: muse notice failed")

    async def muse_decide(self, ia: discord.Interaction, rid: str, ok: bool) -> None:
        """✅／❌：オーナーが押したときだけ実行し、結果を muse-bridge に書いて push。"""
        from discord_free import musebridge as M
        if ia.user.id not in self.cfg.owners:
            return await ia.response.send_message(DENIED, ephemeral=True)
        req = await asyncio.to_thread(M.waiting, rid)
        if req is None:
            return await ia.response.edit_message(content=(ia.message.content if ia.message else "")[:1900] + "\n**→ もう終わったお願いです**",
                                                  view=None)
        needs_unlock = req["tool"] in M.APPROVE_EXEC
        if ok and needs_unlock and (not admin.console.unlocked(self.settings, ia.user.id) or admin.console.locked_minutes(self.settings)):
            return await ia.response.send_message("🔒 Mac で動かすお願いには、先に暗証番号（＋iPhone の6桁）が要ります。通したら、もう一度 ✅ を。",
                                                  ephemeral=True, view=admin.unlock_view())
        await ia.response.defer()
        path = M.REPO_DIR / "requests" / "waiting" / f"{rid}.json"
        if not ok:
            text, state, where = "オーナーが見送りました。", "rejected", "rejected"
        else:
            if req["tool"] == "deploy":
                await ia.message.edit(content=ia.message.content[:1800] + "\n**→ ⏳ 反映しています（テストに数分）…**", view=None)
            text, state = await self.muse_run(req, ia.user.id)
            where = "done"
        admin.console.audit(ia.user.id, f"Muse のお願い {rid}（{req['tool']}）を{'実行' if ok else '見送り'}")
        try:
            await asyncio.to_thread(M.pull)
            await asyncio.to_thread(M.write_result, rid, req["tool"], state, text, req["reason"])
            if path.exists():
                await asyncio.to_thread(M.move, path, where)
            await asyncio.to_thread(M.commit_push, f"Mac：お願い {rid} を{'実行' if ok else '見送り'}")
        except Exception:  # noqa: BLE001
            log.exception("free: muse result push failed")
        mark = {"done": "✅", "error": "⚠️", "rejected": "❌"}.get(state, "")
        await ia.message.edit(content=ia.message.content[:1700] + f"\n**→ {mark} {adminai.redact(text).splitlines()[0][:200] if text else ''}**", view=None)

    async def muse_install(self, guild) -> str:
        from discord_free import musebridge as M
        await asyncio.to_thread(M.clone)
        return await self.private_install(guild, "muse_channel", "🤝｜muse", "muse",
                                          "リモートの AI「Muse」からのお願いの承認と結果（管理者だけ）", "🤝 Muse")

    # ---- 🐦 X とお店をつなぐ（xpromo.py・2026-12-07）
    def x_invite_url(self) -> str:
        return str((self.settings.get("x_invite") or {}).get("url") or "")

    async def x_shop_post(self, kind: str, text: str) -> None:
        """お店の出来事を X にも投稿する（予約に「今すぐ」で入れるだけ。失敗してもお店の処理は止めない）。"""
        from discord_free import xbotmac
        try:
            r = await asyncio.to_thread(xbotmac.queue_shop_post, kind, text)
            if r:
                log.warning("free: X に投稿を予約しました（%s・#%s）", kind, r["id"])
        except Exception:  # noqa: BLE001
            log.exception("free: X への投稿の予約に失敗（%s）", kind)

    async def x_invite_make(self, guild) -> dict:
        """X限定の招待リンク（期限なし・回数なし）。はじめての人が入る「📖 利用方法」（無ければ認証・お知らせ）へ。もうあればそのまま。"""
        cur = dict(self.settings.get("x_invite") or {})
        if cur.get("code") and guild is not None:
            try:
                if any(i.code == cur["code"] for i in await guild.invites()):
                    return cur
            except discord.HTTPException:
                return cur
        ch = None
        for cid in [self.settings.get("guide_channel")] + [c.id for c in (self._panel_channel(k) for k in ("verify", "news")) if c]:
            ch = guild.get_channel(int(cid)) if (guild is not None and cid) else None
            if ch is not None:
                break
        if ch is None:
            raise ValueError("招待リンクを作るチャンネル（📖 利用方法・認証・お知らせ）が見つかりません。")
        inv = await ch.create_invite(max_age=0, max_uses=0, unique=True, reason="X限定の招待リンク（X から来た人を数える）")
        cur = {"code": inv.code, "url": inv.url, "channel": ch.id, "at": time.time()}
        self.settings.set("x_invite", cur)
        return cur

    X_INVITE_EVERY = 10 * 60
    X_INVITE_FAR = 1893423600.0   # 2030-01-01（「期限なし」のかわり）

    async def x_invite_keep(self) -> bool | None:
        """X に出す招待リンクを、いつも使えるものにしておく（10分ごと・2026-12-23 オーナーの依頼「リンク切れを自動で更新」）。
        切れていたら（あと1日で切れるものも）本店の期限なしの招待に替えて、xbot の「いまの招待」（設定 invite_override）を書きかえる。
        これから出る投稿・返信は送る直前に、プロフィールのリンクは常駐（check_profile）が、この招待に直す。
        Discord に聞けなかったときは何も変えない。戻り値：True＝替えた・False＝そのままでよい・None＝分からない／できなかった。"""
        from discord_free import xbotmac
        now = time.time()
        if now - getattr(self, "_x_invite_at", 0.0) < self.X_INVITE_EVERY:
            return False
        self._x_invite_at = now
        store, inv, logic = xbotmac.load("store"), xbotmac.load("invite"), xbotmac.load("logic")
        url = inv.current(await asyncio.to_thread(store.get_all), now)
        code = logic.invite_code(url)
        ok = await asyncio.to_thread(inv.alive, code) if code else False
        if ok is None:
            return None
        if ok:
            await asyncio.to_thread(store.put, "invite_check", {"at": now, "ok": True})
            return False
        new = {}
        try:
            new = await self.x_invite_make(self._guild())
        except (ValueError, discord.HTTPException) as e:
            log.warning("free: X の招待リンクを作り直せませんでした（%s）", type(e).__name__)
        good = bool(new.get("code")) and new["code"] != code and await asyncio.to_thread(inv.alive, new["code"]) is True
        await asyncio.to_thread(store.put, "invite_check", {"at": now, "ok": good})
        if not good:
            await self.alert("x_invite", "⚠️ **X に出している Discord の招待リンクが切れています**。新しい招待を自動で作れませんでした"
                                         "（本店のボットに「招待を作成」「サーバー管理」の権限があるか見てください）。")
            return None
        await asyncio.to_thread(store.put, "invite_override", {"url": new["url"], "until": self.X_INVITE_FAR, "why": "自動で更新（前の招待が切れたため）", "at": now})
        if not await asyncio.to_thread(store.get, "request"):
            await asyncio.to_thread(xbotmac.request, "check_profile")
        log.warning("free: X に出す招待リンクを新しくしました")
        await self.notify("🔗 **X に出す Discord の招待リンクが切れていたので、新しいものに替えました**。これからの投稿・返信はこのリンクになります。プロフィールのリンクも自動で直します。")
        return True

    async def x_invite_uses(self, guild) -> int | None:
        code = (self.settings.get("x_invite") or {}).get("code")
        if not code or guild is None:
            return None
        try:
            return next((int(i.uses or 0) for i in await guild.invites() if i.code == code), None)
        except discord.HTTPException:
            return None

    XBOT_CHANNEL_NAME = "🐦｜x自動化"

    async def files_install(self, guild) -> str:
        """📁 Mac のファイルの専用チャンネル（管理チャンネルと同じ見え方＝管理者だけ）を作り、パネルを置く。"""
        return await self.private_install(guild, "files_channel", "📁｜mac-files", "files",
                                          "Mac のファイルを見る・受け渡す・書き換える（管理者だけ）", "📁 Mac のファイル")

    async def xbot_install(self, guild) -> str:
        """🐦 X自動化の専用チャンネル（管理チャンネルと同じカテゴリ・同じ見え方＝管理者だけ）を作り、パネルを置く。
        もうあればパネルを最新にするだけ。管理チャンネルにあった前のパネル（admin_x）は、使わない種類として自動で消える。"""
        return await self.private_install(guild, "xbot_channel", self.XBOT_CHANNEL_NAME, "xbot",
                                          "X（旧Twitter）の予約投稿・DM自動返信・AI（管理者だけ）", "X自動化")

    async def private_install(self, guild, key: str, name: str, kind: str, topic: str, label: str) -> str:
        """管理者だけの専用チャンネルを作って（管理チャンネルと同じカテゴリ・同じ見え方）、パネルを置く。もうあればパネルを最新に。"""
        if guild is None:
            raise ValueError("サーバーが見つかりません。")
        cid = self.settings.get(key)
        ch = guild.get_channel(int(cid)) if cid else None
        if ch is None:
            base = self._panel_channel("admin_orders")
            if base is None:
                raise ValueError("管理チャンネル（🧾 注文・売上のパネル）が見つかりません。")
            kw = {"overwrites": base.overwrites} if base.overwrites else {}   # 無ければカテゴリの見え方をそのまま使う
            ch = await guild.create_text_channel(name, category=base.category, reason=label + "のパネル", topic=topic, **kw)
            self.settings.set(key, int(ch.id))
        try:
            state = await self._place(ch, kind)
        except PanelNotPrivate as e:
            raise ValueError("チャンネルが非公開ではないので、パネルを置きませんでした。\n" + e.text()) from None
        return f"<#{ch.id}> に {label}のパネルを{'置きました' if state == 'placed' else '最新にしました'}。"

    # ---- 🤝 招待キャンペーン（くわしくは invite.py）
    INVITE_EVERY = 60

    def _guild(self):
        gid = int(os.environ.get("DISCORD_SHOP_GUILD_ID") or 0)
        return self.get_guild(gid) if gid else (self.guilds[0] if self.guilds else None)

    async def invite_poll(self) -> int:
        """招待リンクの使われた回数を見て、増えた分を「1人入った」の枠にする。"""
        guild = self._guild()
        if guild is None or not self.invites.tracked():
            return 0
        try:
            got = await guild.invites()
        except discord.HTTPException:
            log.warning("free: 招待リンクの一覧を読めません（ボットに「サーバー管理」の権限が要ります）")
            return 0
        self._invite_polled = time.time()
        return await asyncio.to_thread(self.invites.poll_update, {i.code: int(i.uses or 0) for i in got})

    async def invite_tick(self) -> None:
        if not self.invites.on or time.time() - self._invite_polled < self.INVITE_EVERY:
            return
        await self.invite_poll()
        await self.invite_reward_tick()

    async def invite_touch(self, interaction: discord.Interaction) -> None:
        """ボットを使った人を覚え、キャンペーン開始後に入った人なら、招待した人に紐づける。"""
        user = interaction.user
        if getattr(user, "bot", False):
            return
        await asyncio.to_thread(self.invites.seen, user.id)
        joined = getattr(user, "joined_at", None)
        if joined is None or self.invites.link_of(user.id):
            return
        joined_ts = joined.timestamp()
        if joined_ts < self.invites.started:
            return
        if not self.invites.candidates(user.id, joined_ts) and time.time() - joined_ts < 300:
            await self.invite_poll()   # 入ったばかり：1分ごとの確認を待たずに見る
        orders = await asyncio.to_thread(self.free.recent_orders, user.id, 200)
        prior = any(float(o.get("created") or 0) < joined_ts - invite.SLACK for o in orders)
        rec = await asyncio.to_thread(self.invites.match, user.id, joined_ts, prior)
        if rec:
            log.warning("free: 招待を記録しました（%s）", rec["state"])
            if rec["state"] == "waiting":
                await self.invite_reward_tick()

    async def invite_reward_tick(self) -> int:
        """購入待ちの人のうち、合計が条件に届いた人に、2人分のクーポンを渡す。戻り値は渡した人数。
        1分ごとの見張り・新しく入った人のクリック・手動の紐づけから同時に呼ばれうるので、鍵を掛けて1本ずつ（DM・通知の二重を防ぐ）。"""
        lock = getattr(self, "_invite_lock", None)
        if lock is None:
            lock = self._invite_lock = asyncio.Lock()
        async with lock:
            return await self._invite_reward_tick()

    async def _invite_reward_tick(self) -> int:
        G = self.free.A.paypay_gateway
        n = 0
        for uid, rec in self.invites.waiting():
            orders = await asyncio.to_thread(self.free.recent_orders, uid, 200)
            if invite.paid_total(orders, rec["joined"]) < invite.MIN_YEN:
                continue
            try:
                new_code, exp = await asyncio.to_thread(G.coupon_issue_kind, invite.COUPON_KIND, invite.COUPON_DAYS,
                                                        f"invite:{uid}:new", "招待キャンペーン（入った人）")
                by_code = None
                if self.invites.inviter_given(rec["inviter"]) < invite.INVITER_MONTH_MAX:
                    by_code, _e = await asyncio.to_thread(G.coupon_issue_kind, invite.COUPON_KIND, invite.COUPON_DAYS,
                                                          f"invite:{uid}:by", "招待キャンペーン（招待した人）")
            except Exception:  # noqa: BLE001  次の見張りでやり直す（同じ注文番号なので二重に出ない）
                log.exception("free: invite coupon issue failed")
                continue
            await asyncio.to_thread(self.invites.mark_done, uid, {"new": new_code, "by": by_code})
            until = datetime.datetime.fromtimestamp(exp, core.JST).strftime("%Y-%m-%d まで")
            t_new, t_by = invite.reward_texts(uid, rec["inviter"], new_code, by_code, until)
            got_new = await self.dm(uid, t_new)
            got_by = await self.dm(rec["inviter"], t_by) if t_by else True
            await self.notify(f"🤝 招待キャンペーン：<@{uid}>（招待 <@{rec['inviter']}>）が{invite.MIN_YEN}円以上買ったので、クーポンを"
                              + ("2人" if by_code else "入った人だけ（招待した人は今月の上限）") + "に渡しました。"
                              + ("" if got_new and got_by else "（DM を閉じている人がいます。「📊 招待の状況」で見られます）"))
            n += 1
        return n

    async def invite_mine(self, interaction: discord.Interaction) -> None:
        """自分専用の招待リンクを返す（無ければ作る）。"""
        if not self.invites.on:
            return await interaction.response.send_message("いまは招待キャンペーンをお休みしています。", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild or self._guild()
        code = self.invites.code_of(interaction.user.id)
        url = None
        if code and guild is not None:
            try:
                url = next((i.url for i in await guild.invites() if i.code == code), None)
            except discord.HTTPException:
                url = None
        if url is None:
            ch = None
            for cid in sorted(self.verify_channels()):   # 入った人が最初に見る「認証」のチャンネルへ
                ch = self.get_channel(cid)
                if ch is not None:
                    break
            ch = ch or interaction.channel
            try:
                inv = await ch.create_invite(max_age=0, max_uses=0, unique=True,
                                             reason=f"招待キャンペーン（{interaction.user.id}）")
            except (discord.HTTPException, AttributeError):
                return await interaction.followup.send("⚠️ 招待リンクを作れませんでした。少し待ってからもう一度押してください。", ephemeral=True)
            await asyncio.to_thread(self.invites.put_code, interaction.user.id, inv.code, int(inv.uses or 0))
            url = inv.url
        await interaction.followup.send(
            f"🔗 **あなた専用の招待リンク**です（期限なし）。お友だちに送ってください。\n{url}\n"
            f"-# このリンクから入った人が合計{invite.MIN_YEN}円以上買うと、2人に{invite.PCT}%引きクーポンが届きます。"
            "入った人は、お店のボタンを1回押すと招待が記録されます。", ephemeral=True)

    # ---- 🛟 安全な再起動（実行中・入金確認中の注文が終わるのを待ってから。くわしくは ops.py）
    def busy_now(self) -> list[dict]:
        rows = ops.busy(self._rows())
        A = self.free.A
        with A._jobs_lock:
            jobs = [j for j in A._jobs.values() if j.get("status") in ("running", "queued")]
        return rows + [{"state": "job"} for _ in jobs[len(rows):]]   # 注文に出ていない実行（念のため）も数える

    def restart_pending(self) -> dict | None:
        p = self.settings.get("restart_pending") or None
        if p and not p.get("at"):   # 「再起動しました」の記録（done_at）は、新しい予約ではない
            p = None
        if not p and ops.RESTART_FILE.exists():   # Claude が Mac の作業のあとに頼むとき（ファイルを置く）
            p = {"at": ops.RESTART_FILE.stat().st_mtime, "by": "Mac の作業（Claude）"}
            self.settings.set("restart_pending", p)
        return p

    async def request_restart(self, by: str, kind: str = "bot") -> str:
        """再起動を予約する。新しい実行の開始は止め（お客さんには「アップデート中・数分で続きます」）、いまのが終わったら再起動。
        kind："bot"＝お店のボットだけ／"mac"＝Mac ごと（遠隔操作の「🔁 Mac を再起動」）。"""
        self.settings.set("restart_pending", {"at": time.time(), "by": by, "kind": kind})
        self.free.A._drain_until = time.time() + 1800
        n = len(await asyncio.to_thread(self.busy_now))
        await self.restart_tick()
        return f"実行中・確認中の注文 {n}件" + ("が終わったら再起動します。" if n else "はありません。まもなく再起動します。")

    def cancel_restart(self) -> None:
        self.settings.set("restart_pending", {})
        self.free.A._drain_until = 0.0
        try:
            ops.RESTART_FILE.unlink()
        except OSError:
            pass

    async def force_restart(self, by: str, who: int = 0) -> None:
        """⚡ 強制再起動：実行中の注文を待たずに、すぐボットを終了する（launchd が15秒で起動し直す）。
        中断した注文は、起動時に2時間以内なら自動で続きから実行される（ops.AUTO_RESUME_WITHIN）。"""
        self.cancel_restart()   # 予約が残っていると、起動後にもう一度再起動してしまうため消す
        n = len(await asyncio.to_thread(self.busy_now))
        admin.console.audit(who, f"強制再起動（実行中 {n}件を中断）")
        await self.notify(f"⚡ **強制再起動します**（頼んだ人：{by}・実行中の注文 {n}件は中断し、起動後に自動で再開を試みます）。15秒ほどで戻ります。")
        threading.Timer(2.0, lambda: os._exit(0)).start()   # 通知を送り切ってから終了（restart_tick と同じ理由で自己終了）

    async def restart_tick(self) -> None:
        p = await asyncio.to_thread(self.restart_pending)
        if not p:
            return
        self.free.A._drain_until = max(self.free.A._drain_until, time.time() + 300)   # 待っているあいだ、新しい実行は始めない
        busy = await asyncio.to_thread(self.busy_now)
        con = (self.console_live() and not getattr(self.console, "persistent", False)
               and self.console.running())   # pty 版のコンソールでコマンドが動いている → 終わるまで待つ（tmux 版は再起動しても続く）
        if busy or con:
            if time.time() - float(p.get("at") or 0) > ops.RESTART_WARN_AFTER and not p.get("warned"):
                self.settings.set("restart_pending", {**p, "warned": True})
                what = "・".join(x for x in ((f"実行中の注文 {len(busy)}件" if busy else ""),
                                             ("コンソールで動いているコマンド" if con else "")) if x)
                await self.notify(f"⏳ 再起動を予約していますが、{what}が終わりません。終わるまで待ちます"
                                  "（やめるときは管理パネル「✖ 再起動の予約をやめる」）。")
            return
        self.settings.set("restart_pending", {"done_at": time.time(), "by": p.get("by")})
        try:
            ops.RESTART_FILE.unlink()
        except OSError:
            pass
        if p.get("kind") == "mac":
            await self.notify(f"🔁 実行中の注文がなくなったので、**Mac を再起動します**（頼んだ人：{p.get('by')}）。"
                              "数分で戻ります（戻らなければ5分後に VPS の緊急用ボットが入ります）。")
            admin.console.audit(0, "Mac を再起動（予約していたもの）")
            code, out = await admin.console.run_shell(admin.console.FIXED["reboot"][1], 30)
            if code != 0:   # 画面にだれもログインしていない（無人起動のあと）などで、再起動を頼めなかった
                self.cancel_restart()
                await self.notify("⚠️ **Mac を再起動できませんでした**（ログインしていない状態では、この方法では再起動できません）。"
                                  f"注文の受付は元に戻しました。\n```\n{admin.console.clip(out, 300)}\n```")
            return
        await self.notify(f"🔄 実行中の注文がなくなったので、ボットを再起動します（頼んだ人：{p.get('by')}）。15秒ほどで戻ります。")
        admin.console.audit(0, "安全再起動：プロセスを終了（launchd が起動し直す）")
        # 再起動の対象は自分自身。子プロセス（pkill）経由だと、自分を殺す側のプロセスごと取りこぼして効かないことがあるため、
        # 少し待って（通知を送り切ってから）自分で終了する。launchd（KeepAlive）が15秒で起動し直す。
        threading.Timer(2.0, lambda: os._exit(0)).start()

    # ---- 📈 日報（毎晩。くわしくは ops.py）
    def report_now(self) -> str:
        A, G = self.free.A, self.free.A.paypay_gateway
        since = ops.day_start()
        rows = self.free.recent_orders(None, 500)
        return ops.report_text(admin.sales(G, since), ops.failures(G, since), self.ai_store.cost_day(core.today()),
                               ops.kuji_rows(rows, since), admin.SHOP_JA)

    async def report_tick(self) -> None:
        if not ops.report_due(self.settings.get("report_day")):
            return
        self.settings.set("report_day", core.today())
        text = await asyncio.to_thread(self.report_now)
        await self.notify(f"📈 **きょうの日報**（{core.today()}）\n{text}")

    async def mac_check(self) -> list:
        """10分ごと：Mac の健康診断。危険なら新しい注文を自動で一時停止し、直ったら自動で再開する。注意は管理者に知らせる。"""
        h = await asyncio.to_thread(machealth.collect, maclink.vps_ok())
        self.health = h
        found = machealth.judge(h)
        for level, key, text in found:
            await self.alert("mac_" + key, ("🚨 " if level == "crit" else "⚠️ ") + "**Mac の状態**：" + text,
                             every=3600 if level == "crit" else 6 * 3600)
        await self.health_pause(h)
        return found

    async def health_pause(self, h: dict) -> None:
        """危険なら3ゲームの受付を止める（自分で止めたものだけ覚えて、直ったらそれだけ戻す。管理者が止めたものは触らない）。"""
        mine = self.settings.get("health_paused") or {}
        paused_now = [g for g in machealth.GAMES if admin_ops.paused_shop(g)]
        if machealth.should_pause(h) and not mine:
            add = [g for g in machealth.GAMES if g not in paused_now]
            old_msg = admin_ops.paused_message()
            admin_ops.set_paused(paused_now + add, admin_ops.paused_menus(), old_msg or machealth.PAUSE_MSG,
                                 known_menus=admin_ops.paused_menus())
            self.settings.set("health_paused", {"shops": add, "msg_was": old_msg, "at": time.time()})
            await self.alert("mac_paused", f"⏸ **Mac の状態が危ないので、新しい注文を自動で止めました**（{'・'.join(core.GAME_LABELS[g] for g in add) or 'すでに停止中'}）。"
                                           "直ったら自動で再開します。", every=0)
            await self.refresh_panels(set(core.GAMES) | {"admin_orders"})
        elif mine and machealth.can_resume(h):
            keep = [g for g in paused_now if g not in (mine.get("shops") or [])]
            msg = admin_ops.paused_message()
            admin_ops.set_paused(keep, admin_ops.paused_menus(),
                                 mine.get("msg_was", "") if msg == machealth.PAUSE_MSG else msg, known_menus=admin_ops.paused_menus())
            self.settings.set("health_paused", {})
            await self.alert("mac_resumed", "▶️ **Mac の状態が戻ったので、自動で止めた注文の受付を再開しました。**", every=0)
            await self.refresh_panels(set(core.GAMES) | {"admin_orders"})

    def pending_captchas(self) -> list[tuple[str, str, str, int]]:
        """入力待ちの画像認証 [(ジョブ, 画像認証のID, 画像 data URL, 利用者)]。"""
        A = self.free.A
        out = []
        with A._jobs_lock:
            jobs = [(jid, dict(j.get("captcha") or {}), j.get("status")) for jid, j in A._jobs.items()]
        for jid, cap, status in jobs:
            if status not in ("running", "queued") or not cap.get("id") or f"{jid}:{cap['id']}" in self._captcha_told:
                continue
            o = self.free.order_of_job(jid)
            if o and o.get("user") and _owns(self, o):   # 提携サーバーの注文は VEGA Pro のボットが知らせる
                out.append((jid, str(cap["id"]), str(cap.get("image") or ""), int(o["user"])))
        return out

    async def tell_captchas(self) -> None:
        """画像認証が出たら、お客さんに DM で知らせる（「🔄 状況を見る」を押さないと気づかず、時間切れで失敗していたため）。"""
        for jid, cid, img, uid in await asyncio.to_thread(self.pending_captchas):
            self._captcha_told.add(f"{jid}:{cid}")
            v = discord.ui.View(timeout=self.free.A.TSUM_CAPTCHA_WAIT)
            b = discord.ui.Button(label="🔐 文字を入れる", style=discord.ButtonStyle.success)

            async def press(ia, _j=jid, _c=cid):
                await ia.response.send_modal(CaptchaModal(self, _j, _c))
            b.callback = press
            v.add_item(b)
            data = base64.b64decode(img.split(",", 1)[-1]) if img else b""
            try:
                user = self.get_user(uid) or await self.fetch_user(uid)
                kw = {"file": discord.File(io.BytesIO(data), "captcha.png")} if data else {}
                await user.send("🔐 **画像認証が出ました**（ログインの確認）。画像の文字を、下のボタンから4分以内に入れてください。\n"
                                "入れないと、ログインが止まって注文が失敗します（払い直しは不要で、あとからやり直せます）。", view=v, **kw)
            except discord.HTTPException:
                pass   # DM を閉じている人には送れない（「🔄 状況を見る」からは入れられる）
        if len(self._captcha_told) > 500:
            self._captcha_told = set(list(self._captcha_told)[-200:])

    async def watch_once(self) -> None:
        await self.tell_captchas()
        rows = await asyncio.to_thread(self._rows)
        if self._seen is None:           # 起動して最初の1回は、いまの状態を覚えるだけ
            self._seen = {r["order"]: r.get("state") for r in rows}
            return
        events = watch.changes(self._seen, rows)
        self._seen = {r["order"]: r.get("state") for r in rows}   # 先に覚える（途中で失敗しても、同じ知らせを何度も送らない）
        for kind, r in events:
            try:
                await self.on_order_change(kind, r)
            except Exception:  # noqa: BLE001
                log.exception("free: order change handling failed (%s)", kind)

    def order_extra(self, interaction) -> dict:
        """商品注文（プロスピ・ボク殺3）の body に足すもの。TN SHOP では無し（VEGA Pro はサーバーIDを足す）。"""
        return {}

    def owns_order(self, r: dict) -> bool:
        """お客さんへの DM・見張りを、このボットが受け持つ注文か。VEGA Pro（提携サーバー）の注文は VEGA Pro のボットが受け持つ
        （お客さんは TN SHOP のサーバーにいないことが多く、こちらからは DM できない・二重に送らない）。"""
        return not r.get("vp") or not _pro_running()   # VEGA Pro が止まっている間は、こちらで受け持つ（知らせを落とさない）

    async def on_order_change(self, kind: str, r: dict) -> None:
        uid = int(r["user"]) if r.get("user") and _owns(self, r) else None   # 提携サーバーの注文：DM はしない（管理者への通知はする）
        if kind == "done":
            if uid:
                v = discord.ui.View(timeout=None)
                v.add_item(status_button())
                await self.dm(uid, watch.done_text(r), v)
                await self.give_customer_role(uid)
        elif kind == "failed":
            if uid:
                await self.dm(uid, watch.failed_text(r) + failed_help(r.get("amount") or 0, order_game(r)), failed_view(self, r["order"], order_game(r)))
            if watch.is_login_failure(r.get("diag", "")):
                if uid and self.login_guard.record(uid):
                    log.warning("free: ログインの失敗が続いたので、しばらく止めます（%s）", uid)
                if self.login_guard.many_recent():
                    await self.alert("login", "🚨 **ツムツム・ぷにぷにのログイン失敗が続いています**（30分で3件以上）。"
                                              "LINE やゲーム側にアクセスを警戒されている可能性があります。ツム・ぷにの受付の一時停止をご検討ください。")
            await self.notify(f"⚠️ 失敗：{r.get('summary', '')[:80]}（{r.get('amount', 0):,}円）\n理由：{str(r.get('diag') or '')[:200]}")
        elif kind == "started":
            if uid:
                v = discord.ui.View(timeout=None)
                v.add_item(status_button())
                await self.dm(uid, watch.started_text(r), v)
        elif kind == "paid_new":
            if r.get("vp") and not getattr(self, "IS_PRO", False) and _pro_running():
                return   # 提携サーバーの注文の受付（DM・自動実行）は VEGA Pro が受け持つ（管理者への知らせも VEGA Pro から TN SHOP 側へ）
            res = r.get("result") or {}
            if r.get("product") == "psp" and isinstance(res, dict):
                await self.psp_announce(r["order"], res, int(r["user"]) if r.get("user") else None)
            if r.get("product") == "psp2" and isinstance(res, dict):
                await self.psp2_announce(r["order"], res, int(r["user"]) if r.get("user") else None)
            if r.get("product") == "boku" and isinstance(res, dict):
                await self.boku_deliver(r["order"], res, int(r["user"]) if r.get("user") else None)
            if r.get("product") == "phanpara" and isinstance(res, dict):
                await self.phanpara_announce(r["order"], res, int(r["user"]) if r.get("user") else None)
            if r.get("product") == "psp_acct" and isinstance(res, dict):
                await self.psp_acct_deliver(r["order"], res, int(r["user"]) if r.get("user") else None)
            if r.get("product") == "promo" and isinstance(res, dict):   # 有料宣伝：あとから入金が分かった
                await self.promo_paid(r["order"], res, int(r["user"]) if r.get("user") else None)
            if r.get("product") == "vend" and isinstance(res, dict):    # 自販機：あとから入金が分かった → DM で渡す
                await self.vend_deliver(r["order"], res, int(r["user"]) if r.get("user") else None)
            if uid and r.get("product") == "kuji" and isinstance(res, dict) and res.get("coupon"):   # 確認待ちのあとに入金が分かった
                await self.dm(uid, "✅ お支払いを確認しました。\n\n" + kuji.result_line(res))
            if r.get("product") == "kuji" and isinstance(res, dict) and int(res.get("rank") or 9) <= 2:
                await self.notify(f"🎰 **TNくじで {res['rank']}等** が出ました（{res.get('prize', '')}）" + (f"：<@{uid}>" if uid else ""))
            if uid and r.get("product") == "ai" and isinstance(res, dict):   # Kyash の確認待ちのあとに入金が分かったとき
                if self.ai_grant(r["order"], uid, res):
                    await self.dm(uid, "✅ お支払いを確認しました。\n" + aichat.result_line(res))
                elif not self.ai_store.granted(r["order"]):
                    await self.dm(uid, AI_REVIEW_FIRST, ai_review_view([r["order"]]))
            await self.purchase_alert(r)

    def heartbeat_info(self) -> dict:
        """VPS に送る「生きています」と、緊急用ボットが使うお店の見取り図（パネル・チケット・管理者）。秘密は入れない。"""
        return {"bot": "ok", "guilds": len(self.guilds), "started": int(self._started),
                "health": machealth.summary(self.health) if self.health else "",
                "admin": vpslink.outgoing(self),   # VPS の管理画面へ：売上のまとめ・操作の一覧・結果（オフなら空）
                "snap": {"guild": int(self.cfg.guild_id or 0), "owners": sorted(int(o) for o in self.cfg.owners),
                         "panels": [[c, m, k] for c, m, k in self.panels.all()],
                         "tickets": {str(c): self.tickets.owner_of(c) for c in self.tickets.ids()}}}

    def take_handoff(self, tickets: list) -> None:
        """Mac が止まっているあいだに緊急用ボットが作ったチケットを、こちらで覚える（閉じる・既読の印が使えるように）。
        VPS が乗っ取られて、関係ないチャンネルを「チケット」と言ってくる場合にそなえ、チャンネルの topic が
        本物のチケット（本人の ID 入り）と合うものだけ受け取る。"""
        guild = self.get_guild(int(self.cfg.guild_id or 0)) if self.cfg.guild_id else None
        n = 0
        for t in tickets:
            try:
                cid, uid = int(t["channel"]), int(t["user"])
            except (KeyError, TypeError, ValueError):
                continue
            ch = guild.get_channel(cid) if guild is not None else None
            topic = getattr(ch, "topic", "") or ""
            if ch is not None and (support.TICKET_TOPIC not in topic or str(uid) not in topic):
                log.warning("free: 引き継ぎのチケットを拒みました（topic が合いません・#%s）", cid)
                continue
            self.tickets.add(cid, uid)
            n += 1
        log.warning("free: 緊急用ボットのチケット %d件を引き継ぎました", n)

    async def purchase_alert(self, r: dict) -> None:
        """実際にお金が入った注文（PayPay・Kyash）は、管理者に必ず知らせる（通知チャンネル＋DM。スマホに通知が来るように）。"""
        uid = int(r["user"]) if r.get("user") else None
        who = f"<@{uid}>" if uid else "（Discord 以外）"
        text = (f"💰 **入金がありました：{int(r.get('amount') or 0):,}円**（{r.get('pay') or '支払い方法不明'}）\n"
                f"内容：{str(r.get('summary') or '')[:150]}\nお客さん：{who}\n注文番号：`{r['order']}`")
        await self.notify(text)
        for o in self.cfg.owners:
            await self.dm(int(o), text)

    async def notify(self, text: str) -> bool:
        """管理者の通知チャンネルに送る（決めていなければ何もしない）。"""
        cid = int(self.settings.get("notify_channel") or 0)
        if not cid:
            return False
        try:
            ch = self.get_channel(cid) or await self.fetch_channel(cid)
            await ch.send(text[:1900], allowed_mentions=discord.AllowedMentions.none())
            return True
        except discord.HTTPException:
            log.exception("free: notify failed")
            return False

    BOOT_OPS_FILE = os.path.expanduser("~/catsdaiko-host/boot_ops.json")
    BOOT_OPS_MAX = 10

    async def run_boot_ops(self) -> None:
        """起動時：Mac に置かれた「起動したら1回だけ実行する管理の操作」（boot_ops.json）を、台帳を通して実行する。
        オーナーは Mac を触れないので、Claude が CLI から管理の操作（例：認証を任意にする・パネルを用意する）を頼むための口。
        実行しないもの：お金・遠隔操作（二段構えの操作）と、VPS から呼ぶと二段構えが要る操作（入金済みにする・無料クーポン・
        料金・全員への通知・管理パネルの閲覧許可など）。ファイルは、この Mac のユーザー本人のもので、ほかの人が書けない
        （権限600）ときだけ読む。実行の前に消す（失敗をくり返さない）。結果はオーナーに DM。"""
        from discord_free import opsreg
        path = self.BOOT_OPS_FILE
        lines: list[str] = []
        items: list = []
        try:
            st = os.stat(path)
        except FileNotFoundError:
            return
        except OSError:
            log.exception("free: boot_ops.json を確かめられません")
            return
        try:
            if st.st_uid != os.getuid() or (st.st_mode & 0o077):
                lines.append("⏭ boot_ops.json は、持ち主か権限（600）が正しくないので読みませんでした。")
            else:
                with open(path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, list):
                    items = raw
                else:
                    lines.append("⏭ boot_ops.json の形が正しくありません（操作の一覧ではない）。")
        except (OSError, ValueError):
            log.exception("free: boot_ops.json を読めません")
            lines.append("⏭ boot_ops.json を読めませんでした（中身が壊れています）。")
        try:
            os.remove(path)
        except OSError:
            pass
        owner = min(self.cfg.owners) if self.cfg.owners else 0
        if len(items) > self.BOOT_OPS_MAX:
            lines.append(f"⏭ {self.BOOT_OPS_MAX} 件を超えた分は実行しません。")
        for it in items[:self.BOOT_OPS_MAX]:
            name = str(it.get("op") or "") if isinstance(it, dict) else ""
            args = it.get("args") if isinstance(it, dict) else None
            o = opsreg.REG.get(name)
            if o is None or o.kind not in ("view", "change") or o.auth_for("vps"):   # 二段構えの要る操作は、ここからは動かさない
                lines.append(f"⏭ {name or '?'}：起動時には実行しない操作です")
                continue
            try:
                r = await opsreg.call(self, name, args if isinstance(args, dict) else {}, who=owner, via="boot")
                lines.append(("✅ " if r["ok"] else "⚠️ ") + f"{r['title']}：{str(r['text'])[:400]}")
            except Exception as exc:  # noqa: BLE001  1件の失敗で、残りを止めない
                log.exception("free: boot_ops %s failed", name)
                lines.append(f"⚠️ {name}：うまくいきませんでした（{type(exc).__name__}）")
        if lines:
            text = "🛠 **起動時の操作を実行しました**\n" + "\n".join(lines)
            log.warning("free: boot_ops %d 件", len(lines))
            await self.notify(text[:1900])
            for o in self.cfg.owners:
                await self.dm(int(o), text[:1900])

    async def subadmin_action(self, guild, action: str, member) -> str:
        """🛡 サブ管理者：付ける（ロールが無ければ作る・開いているチケットにも入れる）・外す・一覧。戻り値は返事の文。"""
        if guild is None:
            return "サーバーの中で使ってください。"
        if action == "list":
            return subadmin.members_text(subadmin.find_role(guild, self.settings))
        if member is None:
            return "相手（member）を選んでください。"
        if getattr(member, "bot", False):
            return "ボットはサブ管理者にできません。"
        try:
            role = await subadmin.ensure_role(guild, self.settings)
            if action == "add":
                if role in member.roles:
                    return f"{member.mention} は、もうサブ管理者です。"
                await member.add_roles(role, reason=subadmin.REASON)
                n = await subadmin.open_tickets(guild, role, self.tickets.ids())
                await self.dm(member.id, subadmin.granted_dm(guild.name))
                await self.notify(f"🛡 **サブ管理者を追加**：{member.mention}")
                return (f"✅ {member.mention} をサブ管理者にしました。"
                        + (f"（開いているチケット {n} 件にも入れるようにしました）" if n else "")
                        + "\nできること：チケットの対応・メッセージの整理・タイムアウト。お金・管理パネルはオーナーだけです。")
            if action == "remove":
                if role not in member.roles:
                    return f"{member.mention} は、サブ管理者ではありません。"
                await member.remove_roles(role, reason=subadmin.REASON)
                await self.notify(f"🛡 **サブ管理者を外しました**：{member.mention}")
                return f"✅ {member.mention} をサブ管理者から外しました。"
        except discord.Forbidden:
            return ("⚠️ ボットの権限が足りません。サーバー設定の「ロール」で、ボットのロールを「🛡 サブ管理者」より上に置き、"
                    "「ロールの管理」の権限を付けてください。")
        except discord.HTTPException as exc:
            log.exception("free: subadmin failed")
            return f"⚠️ うまくいきませんでした（{exc.status}）。少し待ってからもう一度どうぞ。"
        return "することを選んでください。"

    async def psp_tidy(self) -> None:
        """起動時：払われなかった注文の引き継ぎ情報を消す（預かりっぱなしにしない）。"""
        n = await asyncio.to_thread(self.psp_creds.purge_unpaid)
        if n:
            log.warning("free: 払われなかったプロスピ注文の引き継ぎ情報を %d 件消しました", n)

    # pending（石垢・試練）の定期再開：再起動を待たず、この間隔で再開を試みる。
    # 試行回数に上限を持ち、上限に達したら管理者に知らせて自動再開を止める
    # （手動再実行は管理導線 psp2_run からできる）。
    PSP2_RESUME_EVERY = 1800        # 30分
    PSP2_RESUME_MAX_ATTEMPTS = 12   # 1回の起動あたりの自動再開の上限（約6時間分）

    def _psp2_start_task(self, order_id: str, ref: str) -> bool:
        """psp2ジョブを1本だけ始める（実行中なら始めない）。始めたら True。"""
        tasks = getattr(self, "_psp2_tasks", None)
        if tasks is None:
            tasks = self._psp2_tasks = {}
        if ref in tasks:
            return False
        state = getattr(self, "_psp2_resume_state", None)
        if state is None:
            state = self._psp2_resume_state = {}
        st = state.setdefault(ref, {"attempts": 0, "last": 0.0, "notified": False})
        st["last"] = time.time()
        tasks[ref] = asyncio.create_task(self.psp2_run_job(order_id, ref))
        return True

    async def psp2_resume_pending(self, *, force: bool = False) -> int:
        """支払い済み・結果なしの石垢／試練を再開する（起動時と定期再開で共通）。

        Vロード・垢作成は二重実行の恐れがあるため自動再開しない（管理者の手動再実行のみ）。
        force=False（定期）のときは、前回試行から PSP2_RESUME_EVERY 空いていて、
        試行回数が上限未満のものだけ再開する。戻り値は始めた件数。"""
        from discord_free import psp2_engine
        if not (psp2_engine.available() and psp2_mod.live_on()):
            return 0   # 自動実行が無効な間は、オーナー作業待ちとして置く（勝手に再開しない）
        try:
            resumable = await asyncio.to_thread(self.psp2_creds.resumable_stone)
            resumable += await asyncio.to_thread(self.psp2_creds.resumable_trial)
        except Exception:  # noqa: BLE001
            log.exception("free: psp2 resumable の取得に失敗")
            return 0
        state = getattr(self, "_psp2_resume_state", None)
        if state is None:
            state = self._psp2_resume_state = {}
        now = time.time()
        started = 0
        for ref, cred in resumable:
            if ref in getattr(self, "_psp2_tasks", {}):
                continue
            st = state.setdefault(ref, {"attempts": 0, "last": 0.0, "notified": False})
            if st.get("paused"):
                continue   # 管理者が止めたものは、手動再実行まで自動で再開しない
            if not force:
                if now - float(st.get("last") or 0) < self.PSP2_RESUME_EVERY:
                    continue
                if int(st.get("attempts") or 0) >= self.PSP2_RESUME_MAX_ATTEMPTS:
                    if not st.get("notified"):
                        st["notified"] = True
                        await self.notify(
                            f"🎌 **プロスピ代行（新）：自動再開を止めました**"
                            f"（{psp2_mod.menu_label(str(cred.get('menu') or ''))}・受付番号 `{ref}`）\n"
                            f"{self.PSP2_RESUME_MAX_ATTEMPTS}回再開を試みても終わらなかったためです。"
                            "管理パネル「🎌 プロスピ」→「🎌 新エンジン作業待ち」から手動で再実行できます。")
                    continue
                st["attempts"] = int(st.get("attempts") or 0) + 1
            if self._psp2_start_task(str(cred.get("order") or ""), ref):
                started += 1
                log.warning("free: プロスピ（新）の周回を再開しました（ref %s・%s）", ref, cred.get("menu"))
        return started

    async def psp2_resume_tick(self) -> None:
        """watch_loop から呼ぶ定期再開（間隔の判定は psp2_resume_pending 側）。"""
        await self.psp2_resume_pending()

    async def psp2_wait_rows(self) -> list[dict]:
        """管理者向け：支払い済み・結果なしの psp2 注文の一覧（引き継ぎ情報は含めない）。"""
        from discord_free import psp2_engine
        pending = await asyncio.to_thread(self.psp2_creds.pending_paid)
        rows = []
        for ref, cred in pending:
            menu = str(cred.get("menu") or "")
            prog = cred.get("progress") or {}
            detail = ""
            if menu == "stone":
                detail = f"エナジー {prog.get('energy')}/{psp2_mod.target_energy_of(cred)}"
            elif menu == "trial":
                budget = psp2_mod.energy_budget_of(cred)
                detail = (f"{psp2_mod.trial_group_label(psp2_mod.trial_group_of(cred))}"
                          f"・使用エナジー {int(prog.get('energy_used') or 0)}/{budget}")
            st = psp2_engine.status(ref) or {}
            rows.append({"ref": ref, "menu": menu, "uid": int(cred.get("uid") or 0),
                         "order": str(cred.get("order") or ""), "at": float(cred.get("at") or 0),
                         "detail": detail, "running": bool(st.get("running")),
                         "elapsed": int(st.get("elapsed") or 0)})
        rows.sort(key=lambda r: r["at"])
        return rows

    async def psp2_wait_text(self) -> str:
        rows = await self.psp2_wait_rows()
        if not rows:
            return "🎌 作業待ちのプロスピ代行（新）はありません。"
        lines = []
        for r in rows[:30]:
            when = time.strftime("%m/%d %H:%M", time.localtime(r["at"])) if r["at"] else "--/--"
            state = f"実行中（{r['elapsed'] // 60}分）" if r["running"] else "作業待ち"
            who = f"<@{r['uid']}>" if r["uid"] else "（不明）"
            lines.append(f"・{when} {psp2_mod.menu_label(r['menu'])} {who}／{state}"
                         + (f"／{r['detail']}" if r["detail"] else "")
                         + f"（受付番号 `{r['ref']}`）")
        if len(rows) > 30:
            lines.append(f"…ほか{len(rows) - 30}件")
        return "\n".join(lines)

    async def psp2_manual_run(self, ref: str) -> str:
        """管理者の手動再実行（全メニュー対象。二重起動はしない）。"""
        from discord_free import psp2_engine
        cred = await asyncio.to_thread(self.psp2_creds.get, ref)
        if not cred:
            return "この受付番号は見つかりません（完了済みかもしれません）。"
        if cred.get("outcome"):
            return "この注文は結果が出ています（再実行はしません）。"
        if not cred.get("paid"):
            return "まだ入金が確認できていない注文です（再実行はしません）。"
        if ref in getattr(self, "_psp2_tasks", {}) or psp2_engine.active(ref):
            return "この注文はもう実行中です。"
        if not (psp2_engine.available() and psp2_mod.live_on()):
            return "自動実行が無効です（PROSPI2_LIVE=1 とエンジン反映が必要です）。作業待ちのままにします。"
        # 手動再実行は自動再開の試行回数をリセットする（管理者が見て判断したため）
        state = getattr(self, "_psp2_resume_state", None)
        if state is None:
            state = self._psp2_resume_state = {}
        state[ref] = {"attempts": 0, "last": 0.0, "notified": False}
        self._psp2_start_task(str(cred.get("order") or ""), ref)
        return (f"▶️ 再実行を始めました：{psp2_mod.menu_label(str(cred.get('menu') or ''))}"
                f"（受付番号 `{ref}`）。進み具合はお客さんにDMします。")

    async def psp2_manual_stop(self, ref: str) -> str:
        """管理者の停止（協調停止。試合の区切りで止まる）。

        止めた注文は、手動再実行するまで定期再開でも勝手に再開しない。"""
        from discord_free import psp2_engine
        state = getattr(self, "_psp2_resume_state", None)
        if state is None:
            state = self._psp2_resume_state = {}
        st = state.setdefault(ref, {"attempts": 0, "last": 0.0, "notified": False})
        st["paused"] = True
        if psp2_engine.stop(ref, "manual"):
            return ("⏹ 止めます（いまの試合が区切りまで行ったら終わります）。"
                    "経過は保存され、自動では再開しません。再開は「▶️ 再実行」から。")
        return "いま動いているジョブはありません。自動再開も止めました（再開は「▶️ 再実行」から）。"

    async def psp2_tidy(self) -> None:
        """起動時：払われなかった注文の引き継ぎ情報と、渡し終わった結果を消す（預かりっぱなしにしない）。
        あわせて、支払い済み・結果なしの石垢（育成途中・未着手）と試練アイテム周回を拾って実行を再開する
        （どちらも長時間の周回で、再開時はサーバーの実数から続きを回すため、再起動で止めっぱなしにしない。
        石垢の目標は預かりレコードに保存してあり、再開時もその値を使う）。"""
        n = await asyncio.to_thread(self.psp2_creds.purge_unpaid)
        m = await asyncio.to_thread(self.psp2_creds.purge_done)
        if n or m:
            log.warning("free: プロスピ（新）の預かりを整理しました（未払い %d 件・結果 %d 件）", n, m)
        # 自動再開しないもの（周回・垢作成）は、再起動で中断したまま結果の無い注文を、
        # 管理者に見える形で知らせる（放置防止）。
        try:
            pending = await asyncio.to_thread(self.psp2_creds.pending_paid)
        except Exception:  # noqa: BLE001
            log.exception("free: psp2 pending_paid の取得に失敗")
            pending = []
        stuck = [(ref, c) for ref, c in pending if c.get("menu") not in ("stone", "trial")]
        if stuck:
            names = "、".join(sorted({psp2_mod.MENUS.get(str(c.get("menu") or ""), ("", str(c.get("menu") or "")))[1] for _r, c in stuck}))
            log.warning("free: プロスピ（新）で中断したままの注文が %d 件あります（%s）", len(stuck), names)
            await self.notify(f"🎌 **プロスピ代行（新）：中断したままの注文が {len(stuck)} 件あります**（{names}）\n"
                              "再起動で実行が止まった可能性があります。作業待ちとして確認してください（引き継ぎ情報は預かりに残っています）。")
        await self.psp2_resume_pending(force=True)   # 起動時は間隔を待たず再開する

    # pending（全メニュー）の定期再開：進捗はサーバー状態が正で、済んだ分は飛ばすため
    # 再実行しても二重実行にならない。試行回数に上限を持ち、上限に達したら管理者に
    # 知らせて自動再開を止める（手動再実行は管理導線 phanpara_run からできる）。
    # 制限系で止まった注文は outcome が付くため、ここには来ない（自動再開しない）。
    PHANPARA_RESUME_EVERY = 1800        # 30分
    PHANPARA_RESUME_MAX_ATTEMPTS = 12   # 1回の起動あたりの自動再開の上限（約6時間分）
    PHANPARA_PENDING_SAME_ERROR_MAX = 3  # 同一理由の pending がこの回数続いたら自動再開を止める

    def _phanpara_start_task(self, order_id: str, ref: str) -> bool:
        """phanparaジョブを1本だけ始める（実行中なら始めない）。始めたら True。"""
        tasks = getattr(self, "_phanpara_tasks", None)
        if tasks is None:
            tasks = self._phanpara_tasks = {}
        if ref in tasks:
            return False
        state = getattr(self, "_phanpara_resume_state", None)
        if state is None:
            state = self._phanpara_resume_state = {}
        st = state.setdefault(ref, {"attempts": 0, "last": 0.0, "notified": False})
        st["last"] = time.time()
        tasks[ref] = asyncio.create_task(self.phanpara_run_job(order_id, ref))
        return True

    async def phanpara_resume_pending(self, *, force: bool = False) -> int:
        """支払い済み・結果なしの注文を再開する（起動時と定期再開で共通）。

        チュートリアル初期化待ち（not_ready）の初期垢は自動再開しない
        （手順が確定するまで管理者判断に回す）。force=False（定期）のときは、
        前回試行から PHANPARA_RESUME_EVERY 空いていて、試行回数が上限未満の
        ものだけ再開する。戻り値は始めた件数。"""
        from discord_free import phanpara_engine
        if not (phanpara_engine.available() and phanpara_mod.live_on()):
            return 0   # 自動実行が無効な間は、オーナー作業待ちとして置く（勝手に再開しない）
        try:
            resumable = await asyncio.to_thread(
                lambda: self.phanpara_creds.pending_paid(include_stock=True))
        except Exception:  # noqa: BLE001
            log.exception("free: phanpara pending_paid の取得に失敗")
            return 0
        _stock = getattr(self, "phanpara_stock", None)
        stock_paused = bool(_stock and await asyncio.to_thread(_stock.paused))
        stock_slots = max(0, phanpara_mod.stock_config()["concurrency"]
                          - self._phanpara_stock_running())
        state = getattr(self, "_phanpara_resume_state", None)
        if state is None:
            state = self._phanpara_resume_state = {}
        now = time.time()
        started = 0
        for ref, cred in resumable:
            if ref in getattr(self, "_phanpara_tasks", {}):
                continue
            if cred.get("kind") == "stock":
                # 石垢生産の再開：一時停止中・料金未設定・同時数いっぱいなら始めない
                # （開始済みジョブの再開は今日の開始数に数えない）
                if stock_paused or stock_slots <= 0 or phanpara_mod.price_of("initial") <= 0:
                    continue
            if (cred.get("progress") or {}).get("not_ready"):
                continue   # 初期化手順の確定待ち（手動再実行のみ）
            st = state.setdefault(ref, {"attempts": 0, "last": 0.0, "notified": False})
            if st.get("paused"):
                continue   # 管理者が止めたものは、手動再実行まで自動で再開しない
            if not force:
                if now - float(st.get("last") or 0) < self.PHANPARA_RESUME_EVERY:
                    continue
                if int(st.get("attempts") or 0) >= self.PHANPARA_RESUME_MAX_ATTEMPTS:
                    if not st.get("notified"):
                        st["notified"] = True
                        await self.notify(
                            f"🌀 **ファンパレ代行：自動再開を止めました**"
                            f"（{phanpara_mod.menu_label(str(cred.get('menu') or ''))}・受付番号 `{ref}`）\n"
                            f"{self.PHANPARA_RESUME_MAX_ATTEMPTS}回再開を試みても終わらなかったためです。"
                            "管理パネル「🌀 ファンパレ」→「🌀 ファンパレ作業待ち」から手動で再実行できます。")
                    continue
                st["attempts"] = int(st.get("attempts") or 0) + 1
            if self._phanpara_start_task(str(cred.get("order") or ""), ref):
                started += 1
                if cred.get("kind") == "stock":
                    stock_slots -= 1
                log.warning("free: ファンパレの作業を再開しました（ref %s・%s）", ref, cred.get("menu"))
        return started

    async def phanpara_resume_tick(self) -> None:
        """watch_loop から呼ぶ定期再開（間隔の判定は phanpara_resume_pending 側）。"""
        await self.phanpara_resume_pending()

    async def phanpara_wait_rows(self) -> list[dict]:
        """管理者向け：支払い済み・結果なしの phanpara 注文の一覧（連携情報は含めない）。"""
        from discord_free import phanpara_engine
        pending = await asyncio.to_thread(
            lambda: self.phanpara_creds.pending_paid(include_stock=True,
                                                         include_stock_sale=True))
        rows = []
        for ref, cred in pending:
            menu = str(cred.get("menu") or "")
            prog = cred.get("progress") or {}
            detail = ""
            if prog.get("balance") is not None:
                detail = f"廻珠残高 {int(prog['balance']):,}"
            if prog.get("not_ready"):
                detail = (detail + "／" if detail else "") + "チュートリアル初期化の確定待ち"
            st = phanpara_engine.status(ref) or {}
            rows.append({"ref": ref, "menu": menu, "kind": str(cred.get("kind") or "order"),
                         "uid": int(cred.get("uid") or 0),
                         "order": str(cred.get("order") or ""), "at": float(cred.get("at") or 0),
                         "detail": detail, "running": bool(st.get("running")),
                         "elapsed": int(st.get("elapsed") or 0)})
        rows.sort(key=lambda r: r["at"])
        return rows

    async def phanpara_wait_text(self) -> str:
        rows = await self.phanpara_wait_rows()
        if not rows:
            return "🌀 作業待ちのファンパレ代行はありません。"
        lines = []
        for r in rows[:30]:
            when = time.strftime("%m/%d %H:%M", time.localtime(r["at"])) if r["at"] else "--/--"
            state = f"実行中（{r['elapsed'] // 60}分）" if r["running"] else "作業待ち"
            who = f"<@{r['uid']}>" if r["uid"] else ("🏭石垢生産" if r.get("kind") == "stock" else "（不明）")
            if r.get("kind") == "stock_sale":
                who += "・🆕在庫確保待ち"
            lines.append(f"・{when} {phanpara_mod.menu_label(r['menu'])} {who}／{state}"
                         + (f"／{r['detail']}" if r["detail"] else "")
                         + f"（受付番号 `{r['ref']}`）")
        if len(rows) > 30:
            lines.append(f"…ほか{len(rows) - 30}件")
        return "\n".join(lines)

    async def phanpara_manual_run(self, ref: str) -> str:
        """管理者の手動再実行（全メニュー対象。二重起動はしない）。"""
        from discord_free import phanpara_engine
        cred = await asyncio.to_thread(self.phanpara_creds.get, ref)
        if not cred:
            return "この受付番号は見つかりません（完了済みかもしれません）。"
        if cred.get("outcome"):
            return "この注文は結果が出ています（再実行はしません）。"
        if cred.get("kind") == "stock_sale":
            return "石垢在庫の購入はエンジン実行の対象ではありません（在庫の受け渡しで対応してください）。"
        if not cred.get("paid"):
            return "まだ入金が確認できていない注文です（再実行はしません）。"
        if ref in getattr(self, "_phanpara_tasks", {}) or phanpara_engine.active(ref):
            return "この注文はもう実行中です。"
        if not (phanpara_engine.available() and phanpara_mod.live_on()):
            return "自動実行が無効です（PHANPARA_LIVE=1 と素材の配置が必要です）。作業待ちのままにします。"
        # 手動再実行は自動再開の試行回数をリセットする（管理者が見て判断したため）。
        # not_ready（初期化確定待ち）も、手動なら試せるよう外す。
        prog = dict(cred.get("progress") or {})
        if prog.pop("not_ready", None):
            await asyncio.to_thread(self.phanpara_creds.set_progress, ref, prog)
        state = getattr(self, "_phanpara_resume_state", None)
        if state is None:
            state = self._phanpara_resume_state = {}
        state[ref] = {"attempts": 0, "last": 0.0, "notified": False}
        self._phanpara_start_task(str(cred.get("order") or ""), ref)
        return (f"▶️ 再実行を始めました：{phanpara_mod.menu_label(str(cred.get('menu') or ''))}"
                f"（受付番号 `{ref}`）。進み具合はお客さんにDMします。")

    async def phanpara_manual_stop(self, ref: str) -> str:
        """管理者の停止（協調停止。項目の区切りで止まる）。

        止めた注文は、手動再実行するまで定期再開でも勝手に再開しない。"""
        from discord_free import phanpara_engine
        state = getattr(self, "_phanpara_resume_state", None)
        if state is None:
            state = self._phanpara_resume_state = {}
        st = state.setdefault(ref, {"attempts": 0, "last": 0.0, "notified": False})
        st["paused"] = True
        cred = await asyncio.to_thread(self.phanpara_creds.get, ref)
        if (cred or {}).get("kind") == "stock":
            # 生産ジョブの手動停止＝生産全体を一時停止（自動再開しない）
            await self._phanpara_stock_pause("石垢生産を手動で止めたため")
        if phanpara_engine.stop(ref, "manual"):
            return ("⏹ 止めます（いまの項目が区切りまで行ったら終わります）。"
                    "経過は保存され、自動では再開しません。再開は「▶️ 再実行」から。")
        return "いま動いているジョブはありません。自動再開も止めました（再開は「▶️ 再実行」から）。"

    async def phanpara_tidy(self) -> None:
        """起動時：払われなかった注文の連携情報と、渡し終わった結果を消す（預かりっぱなしにしない）。
        あわせて、支払い済み・結果なしの注文を拾って実行を再開する（進捗はサーバー状態が正で、
        再開時は済んだ分を飛ばすため、再起動で止めっぱなしにしない）。"""
        n = await asyncio.to_thread(self.phanpara_creds.purge_unpaid)
        m = await asyncio.to_thread(self.phanpara_creds.purge_done)
        if n or m:
            log.warning("free: ファンパレの預かりを整理しました（未払い %d 件・結果 %d 件）", n, m)
        await self.phanpara_resume_pending(force=True)   # 起動時は間隔を待たず再開する
        await self.phanpara_stock_tick()   # 石垢在庫が目標未満なら補充を始める

    async def resume_watches(self) -> None:
        """起動時：すでに実行中のジョブ（再起動前から走っているもの・後から入金が分かったもの）にも
        進捗の見張りを付け直す。watch_job は同じジョブを二重に見張らないので、重ねて呼んでも安全。"""
        try:
            rows = await asyncio.to_thread(self.free.recent_orders, None, 300)
        except Exception:  # noqa: BLE001
            log.exception("free: resume_watches の一覧取得に失敗")
            return
        n = 0
        for r in rows:
            if r.get("state") in ("started", "starting") and r.get("job_id") and r.get("user") and _owns(self, r):
                self.watch_job(int(r["user"]), str(r["job_id"]))
                n += 1
        if n:
            log.warning("free: 実行中の代行 %d 件に進捗の見張りを付け直しました", n)

    def watch_job(self, uid: int | None, job_id: str) -> None:
        """ジョブが始まったら、裏で進み具合を見張って、変わるたびに本人へ DM する（詳しい進捗）。
        同じジョブは1回だけ。結果そのもの（引き継ぎコード等）は DM せず、完了したら受け取り導線（🔄 状況を見る）を出す。"""
        if not uid or not job_id:
            return
        self._watching = getattr(self, "_watching", set())
        if job_id in self._watching:
            return
        self._watching.add(job_id)
        self._progress_tasks = getattr(self, "_progress_tasks", {})
        self._progress_tasks[job_id] = asyncio.create_task(self._watch_job(int(uid), job_id))

    @staticmethod
    def _progress_key(st: dict) -> tuple:
        """「進捗が変わったか」を見るための目印（段・ステップ・直近ログ1行）。"""
        logs = [str(x) for x in (st.get("log") or [])]
        return (st.get("status"), int(st.get("step") or 0), int(st.get("total") or 0),
                int(st.get("queue_position") or 0), logs[-1] if logs else "")

    def _progress_text(self, st: dict, done: bool) -> str:
        """進捗の DM 文。実行中はバー＋直近ログ、完了・失敗はそれぞれの案内（結果の中身は出さない）。"""
        status = st.get("status")
        if done and (status == "done" or core.has_delivery(st)):
            return "✅ 代行が完了しました。「🔄 状況を見る」から結果を受け取ってください。"
        if done and status == "cancelled":
            return "🟡 代行を止めました。途中まで受け取れる場合は「🔄 状況を見る」からどうぞ。"
        if done:
            return f"❌ 代行できませんでした。\n理由：{str(st.get('error') or '不明')[:300]}\n「🔄 状況を見る」からやり直せます。"
        step, total = int(st.get("step") or 0), int(st.get("total") or 1)
        pos = st.get("queue_position")
        if status == "queued" and pos:
            return f"⏳ 順番待ち（{pos}番目）。始まったらまたお知らせします。"
        fill = round(10 * step / max(total, 1))
        bar = "▰" * fill + "▱" * (10 - fill)
        logs = [str(x) for x in (st.get("log") or [])][-2:]
        body = "\n".join(f"> {x[:150]}" for x in logs)
        return f"⚙️ 代行 進行中 {bar} {step}/{total}\n{body}".rstrip()

    async def _watch_job(self, uid: int, job_id: str) -> None:
        last = None
        deadline = time.time() + PROGRESS_WATCH_MAX   # 保険（これを過ぎたら見張りをやめる。実行自体は止めない）
        try:
            while time.time() < deadline:
                await asyncio.sleep(PROGRESS_POLL)
                st = await asyncio.to_thread(self.free.status, uid, job_id)
                if st is None:
                    continue   # まだ出来ていない・一時的に取れない → 次の周回で見る
                status = st.get("status")
                done = status in ("done", "cancelled", "error") or core.has_delivery(st)
                key = self._progress_key(st)
                if key != last:
                    last = key
                    view = StatusView(self) if done else None
                    await self.dm(uid, self._progress_text(st, done), view)
                if done:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001  見張りが落ちてもお店は落とさない
            log.exception("free: watch_job failed (%s)", job_id)
        finally:
            getattr(self, "_watching", set()).discard(job_id)
            getattr(self, "_progress_tasks", {}).pop(job_id, None)

    # ---- 🤖 管理AI（Claude で状態を見る・簡単な操作・デバッグ。くわしくは adminai.py）
    async def admin_ai_open(self, ia: discord.Interaction, model_key: str) -> None:
        """管理チャンネルの中にスレッドを作って、管理AI と話せるようにする（オーナーだけ・非公開のチャンネルだけ）。"""
        if ia.user.id not in self.cfg.owners:
            return await ia.response.send_message(DENIED, ephemeral=True)
        if not aichat.enabled():
            return await ia.response.send_message("⚠️ ANTHROPIC_API_KEY が設定されていないので、管理AI は使えません。", ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        ch = ia.channel
        try:
            self.ensure_private(ch, "admin_info")
        except PanelNotPrivate as exc:
            return await ia.followup.send(f"⚠️ 管理AI は、管理者だけのチャンネルでしか開けません（{exc}）", ephemeral=True)
        label = adminai.MODELS[model_key][1]
        try:
            th = await ch.create_thread(name=f"🤖 管理AI（{label}）{time.strftime('%m/%d %H:%M')}",
                                        type=discord.ChannelType.public_thread, auto_archive_duration=1440,
                                        reason="TN SHOP: 管理AI")
        except discord.HTTPException:
            log.exception("free: admin ai thread failed")
            return await ia.followup.send("⚠️ スレッドを作れませんでした（ボットに「スレッドの作成」の権限が要ります）。", ephemeral=True)
        self.admin_ai[th.id] = adminai.Conversation(model_key, ia.user.id)
        threads = dict(self.settings.get("admin_ai_threads") or {})
        threads[str(th.id)] = {"model": model_key, "owner": ia.user.id}
        self.settings.set("admin_ai_threads", dict(list(threads.items())[-30:]))
        admin.console.audit(ia.user.id, f"管理AI を開いた（{label}）")
        await th.send(f"🤖 **管理AI（{label}）**です。ボットの状態・ログ・コードを見て答えます。ここにそのまま話しかけてください。\n"
                      "例：「いまの状態は？」「さっきのエラーの原因を調べて」「ツムツムの受付を止めて」\n"
                      "-# 見るだけのこと（状態・ログ・コード・git・テスト）は AI が自分で調べます。状態を変える操作・Mac のコマンド・"
                      "ファイルの書きかえ・コミットは、AI がお願いして、あなたが「✅ 実行」を押したときだけ動きます"
                      "（Mac の作業は、30分以内に暗証番号を通していることも要ります）。お金・ログインは AI にはできません。会話はボットの再起動で消えます。",
                      view=AdminAIView(self), allowed_mentions=discord.AllowedMentions.none())
        await ia.followup.send(f"🤖 管理AI のスレッドを作りました → {th.mention}", ephemeral=True)

    def admin_ai_conv(self, channel) -> "adminai.Conversation | None":
        """このスレッドの会話（ボットの再起動のあとは、空の会話として作り直す）。"""
        conv = self.admin_ai.get(channel.id)
        if conv is None:
            rec = (self.settings.get("admin_ai_threads") or {}).get(str(channel.id))
            if rec:
                conv = self.admin_ai[channel.id] = adminai.Conversation(rec.get("model") or "sonnet", int(rec.get("owner") or 0))
                conv.restarted = True
        return conv

    async def admin_ai_status(self) -> str:
        """bot_status の道具：ボット全体の状態（秘密は入れない）。"""
        ready = await asyncio.to_thread(self.free.pay_ready)
        up = int(time.time() - self._started)
        sess = self.console
        con = ("開いている（" + ("tmux・再起動しても続く" if getattr(sess, "persistent", False) else "ボットの中") + "）") if self.console_live() else "閉じている"
        lines = [f"動いている時間：{up // 3600}時間{up % 3600 // 60}分", f"サーバー数：{len(self.guilds)}・応答の遅れ：{round(self.latency * 1000)}ms",
                 f"パネル：{len(list(self.panels.entries()))}枚", f"支払いの受付：{'できる' if ready else 'できない'}（PayPay {'○' if core.PAYPAY_ON else '×'}・Kyash {'○' if core.KYASH_ON else '×'}）",
                 f"コンソール：{con}", f"再起動の予約：{'あり' if self.restart_pending() else 'なし'}",
                 f"開いているチケット：{len(self.tickets.ids())}件", f"いまのコード：{await asyncio.to_thread(adminai.git_head)}"]
        try:
            lines.append("Mac・VPS：" + maclink.status_text().replace("\n", "／")[:300])
        except Exception:  # noqa: BLE001
            pass
        return "\n".join(lines)

    async def admin_ai_tool(self, conv, name: str, inp: dict) -> tuple[str, bool]:
        """AI が呼んだ「見る」道具を実行する（状態を変える操作は、ここでは実行しない）。"""
        from discord_free import opsreg
        if name == "bot_status":
            return await self.admin_ai_status(), False
        if name == "list_operations":
            return adminai.operations_text(opsreg.REG), False
        if name == "run_view_operation":
            view, _change = adminai.operations(opsreg.REG)
            op = str(inp.get("name") or "")
            if op not in view:
                return f"「{op}」は、見るだけの操作の一覧にありません（list_operations で確かめてください）。", True
            r = await opsreg.call(self, op, adminai.args_dict(inp.get("args")), who=conv.owner, via="discord")
            return adminai.redact(f"{r['title']}：{r['text']}"), not r["ok"]
        if name == "read_log":
            return await asyncio.to_thread(adminai.read_log, int(inp.get("lines") or 50), str(inp.get("contains") or "")), False
        if name == "read_source":
            return await asyncio.to_thread(adminai.read_source, str(inp.get("path") or ""), int(inp.get("start_line") or 1),
                                           int(inp.get("end_line") or 1)), False
        if name == "search_source":
            return await asyncio.to_thread(adminai.search_source, str(inp.get("text") or "")), False
        if name == "git_info":
            return await asyncio.to_thread(adminai.git_info, str(inp.get("what") or "")), False
        if name == "run_tests":
            out = await asyncio.to_thread(adminai.run_tests, str(inp.get("target") or ""))
            return out, not out.startswith("✅")
        return f"「{name}」という道具はありません。", True

    async def admin_ai_run(self, channel, conv) -> None:
        """会話を進めて、返事と承認のお願いをスレッドに出す。"""
        client = await asyncio.to_thread(aichat.make_client, adminai.API_TIMEOUT)
        try:
            async with channel.typing():
                res = await adminai.step(conv, client, lambda n, i: self.admin_ai_tool(conv, n, i))
        except Exception as exc:  # noqa: BLE001  API の失敗などは、スレッドに理由の種類だけ出す（ボットは落とさない）
            log.exception("free: admin ai failed")
            return await channel.send(f"⚠️ 管理AI がうまく動きませんでした（{type(exc).__name__}）。少し待ってから、もう一度どうぞ。")
        for text in res["texts"]:
            for part in adminai.split(text):
                await channel.send(part, allowed_mentions=discord.AllowedMentions.none())
        from discord_free import opsreg
        _view, change = adminai.operations(opsreg.REG)
        for b in res["approvals"]:
            if b.name in adminai.NEEDS_UNLOCK:   # Mac の作業：コマンド・差分を見せる（形が悪ければ、カードを出さずに AI へ返す）
                card, err = await asyncio.to_thread(adminai.exec_card, b.name, dict(b.input or {}))
                if err:
                    adminai.decide(conv, b.id, err, True)
                    continue
                await channel.send(card, view=AdminAIApproval(self, channel.id, b.id, b.name, dict(b.input or {})),
                                   allowed_mentions=discord.AllowedMentions.none())
                continue
            op = change.get(str((b.input or {}).get("name") or ""))
            if op is None:   # 頼めない操作 → 実行せずに AI へ返す
                adminai.decide(conv, b.id, "この操作は管理AI からは頼めません（お金・ログイン・見え方などは、管理パネルから本人が行います）。", True)
                continue
            args = adminai.args_dict((b.input or {}).get("args"))
            await channel.send(adminai.change_card(op, args, str((b.input or {}).get("reason") or "")),
                               view=AdminAIApproval(self, channel.id, b.id, op.name, args),
                               allowed_mentions=discord.AllowedMentions.none())
        if res["approvals"] and not conv.pending:   # 全部が「頼めない操作」だった → そのまま続ける
            return await self.admin_ai_run(channel, conv)
        await channel.send(f"-# {conv.label}・この会話 約{conv.cost:,.1f}円", allowed_mentions=discord.AllowedMentions.none())

    async def admin_ai_message(self, message) -> None:
        conv = self.admin_ai_conv(message.channel)
        if conv is None or message.author.id not in self.cfg.owners:
            return
        if conv.busy:
            return await message.reply("⏳ いま前のお願いを考えています。終わってからもう一度どうぞ。", mention_author=False)
        conv.busy = True
        try:
            if getattr(conv, "restarted", False):
                conv.restarted = False
                await message.channel.send("-# ボットが再起動したので、前の会話は覚えていません（ここから新しく話します）。")
            text = message.content or ""
            if message.attachments:
                text += "\n（添付：" + "、".join(a.filename for a in message.attachments) + "・中身は読んでいません）"
            adminai.add_user(conv, text)
            admin.console.audit(message.author.id, f"管理AI に話しかけた（{len(text)}文字・中身は記録しない）")
            await self.admin_ai_run(message.channel, conv)
        finally:
            conv.busy = False

    async def admin_ai_decide(self, ia: discord.Interaction, tid: int, tool_use_id: str, op_name: str, args: dict, ok: bool) -> None:
        """✅ 実行／❌ やめる：オーナーが押したときだけ、台帳で実行する。"""
        from discord_free import opsreg
        if ia.user.id not in self.cfg.owners:
            return await ia.response.send_message(DENIED, ephemeral=True)
        conv = self.admin_ai.get(tid)
        if conv is None or not any(b.id == tool_use_id for b in conv.pending) or tool_use_id in conv.decided:
            return await ia.response.edit_message(content=(ia.message.content if ia.message else "") + "\n**→ もう終わったお願いです**", view=None)
        if conv.busy:
            return await ia.response.send_message("⏳ いま考えています。少し待ってから押してください。", ephemeral=True)
        _view, change = adminai.operations(opsreg.REG)
        exec_ = op_name in adminai.NEEDS_UNLOCK
        if ok and exec_ and (not admin.console.unlocked(self.settings, ia.user.id) or admin.console.locked_minutes(self.settings)):
            return await ia.response.send_message(   # Mac の作業は、30分以内に暗証番号（＋6桁）を通していることも要る
                "🔒 Mac の作業には、先に暗証番号（＋iPhone の6桁）が要ります。通したら30分は、承認ボタンだけで動きます。",
                ephemeral=True, view=admin.unlock_view())
        conv.busy = True
        try:
            if ok and exec_:
                await ia.response.defer()
                text = await asyncio.to_thread(adminai.do_exec, op_name, args)
                err = not (text.startswith("✅") or text.startswith("終了コード 0"))
                admin.console.audit(ia.user.id, f"管理AI の Mac の作業 {op_name} を実行（中身は記録しない）")
                await self.notify(f"🖥 **管理AI の Mac の作業**（<@{ia.user.id}> が承認）：`{op_name}`")
                await ia.message.edit(content=ia.message.content[:1700] + f"\n**→ {'✅' if not err else '⚠️'} {text.splitlines()[0][:200]}**", view=None)
            elif ok and op_name in change:
                await ia.response.defer()
                r = await opsreg.call(self, op_name, args, who=ia.user.id, via="discord")
                text, err = adminai.redact(f"{r['title']}：{r['text']}"), not r["ok"]
                note = ("✅ 実行しました" if r["ok"] else "⚠️ うまくいきませんでした") + f"：{str(r['text'])[:300]}"
                await ia.message.edit(content=ia.message.content + f"\n**→ {note}**", view=None)
            else:
                text, err = "オーナーが実行を断りました。", True
                await ia.response.edit_message(content=(ia.message.content if ia.message else "") + "\n**→ ❌ やめました**", view=None)
            admin.console.audit(ia.user.id, f"管理AI のお願い {op_name} を{'実行' if ok else '断った'}")
            if adminai.decide(conv, tool_use_id, text, err):   # 全部そろった → 続きを考えさせる
                await self.admin_ai_run(ia.channel, conv)
        finally:
            conv.busy = False

    async def ai_watch(self, uid: int, ok: bool) -> None:
        """AI チャットの見張り（知らせるだけ。お客さんの利用は止めない）：
        ①今日の原価が設定の額を超えた ②同じ人が1時間に何度も「回数を返した（断られた・失敗）」→ オーナーに知らせる。"""
        now = time.time()
        rec = [t for t in self._ai_refusals.get(uid, []) if now - t < 3600]
        if ok:
            self._ai_refusals.pop(uid, None)
        else:
            rec.append(now)
            self._ai_refusals[uid] = rec
            if len(rec) >= aichat.REFUSE_ALERT:
                await self.alert(f"airefuse:{uid}", f"🤖 **AIチャット**：<@{uid}> の質問が、この1時間で {len(rec)} 回「答えられない・失敗」で"
                                                    "回数を返しています（原価はかかっています）。様子を見てください。")
        try:
            limit = int(self.settings.get("ai_cost_alert") or aichat.COST_ALERT_YEN)
        except (TypeError, ValueError):
            limit = aichat.COST_ALERT_YEN
        day = aichat.today()
        c = await asyncio.to_thread(self.ai_store.cost_day, day)
        if c["cost"] >= limit:
            await self.alert(f"aicost:{day}", f"🤖 **AIチャットの今日の原価が 約{c['cost']:,.0f}円** になりました（売上 {c['rev']:,}円・{c['n']}回）。"
                                              f"お客さんの利用は止めていません。気になるときは管理パネルの「🤖 AIの原価」で確かめてください。")

    async def alert(self, key: str, text: str, every: float = 6 * 3600) -> None:
        """異常を知らせる（通知チャンネル。無ければ管理者に DM）。同じ種類は every 秒に1回まで。"""
        now = time.time()
        if every and now - self._alerted.get(key, 0) < every:
            return
        self._alerted[key] = now
        if await self.notify(text):
            return
        for o in self.cfg.owners:
            await self.dm(int(o), text)

    async def health_check(self) -> None:
        """30分ごと：PayPay の接続・Kyash の期限・ほかの異常を見て、管理者に知らせる。"""
        import kyash_gateway
        import paypay_gateway
        try:
            ky = await asyncio.to_thread(kyash_gateway.status)
            days = watch.kyash_days_left(ky)
            if not ky.get("connected") or ky.get("needs_admin"):
                await self.alert("kyash", "🚨 **Kyash の接続が切れています**。Kyash でのお支払いが受けられません。")
            elif days is not None and days <= 14:
                await self.alert("kyash_exp", f"⏰ **Kyash の接続の期限まで、あと {days}日**です。期限が来る前に、つなぎ直してください。",
                                 every=24 * 3600)
        except Exception:  # noqa: BLE001
            log.exception("free: kyash health failed")
        try:
            import payments
            if payments.paypay_billing() and payments.switches().get("paypay"):   # 受付オンのときだけ見る
                res = await paypay_gateway.mobile_verify()
                if not res.get("ok"):
                    await self.alert("paypay", f"🚨 **PayPay の接続が切れています**（{str(res.get('reason'))[:120]}）。"
                                               "管理パネル「🟥 PayPay」→「🔑 PayPayに接続」でつなぎ直してください。")
        except Exception:  # noqa: BLE001
            log.exception("free: paypay health failed")

    CUSTOMER_ROLE = "お客さん"

    async def give_customer_role(self, uid: int) -> None:
        """代行を1回でも完了した人に「お客さん」ロールを付ける（無ければ作る。権限は何も付けない）。
        本店とサブ店舗（2026-12-08）の、その人がいるサーバーすべてで。"""
        if not self.cfg.guild_id or self.free.unlimited(uid):
            return
        for gid in [int(self.cfg.guild_id), *self.sub_guild_ids()]:
            try:
                guild = self.get_guild(gid) or await self.fetch_guild(gid)
                try:
                    member = guild.get_member(uid) or await guild.fetch_member(uid)
                except discord.NotFound:
                    continue   # このサーバーにはいない
                role = discord.utils.get(guild.roles, name=self.CUSTOMER_ROLE)
                if role is None:
                    role = await guild.create_role(name=self.CUSTOMER_ROLE, permissions=discord.Permissions.none(),
                                                   colour=discord.Colour.gold(), reason="TN SHOP: 代行を利用した人")
                if role not in member.roles:
                    await member.add_roles(role, reason="TN SHOP: 代行が完了した")
            except discord.HTTPException:
                log.exception("free: customer role failed (%s)", gid)

    # ---- 🏬 サブ店舗（2026-12-08）：同じボット・同じ注文台帳で、2つ目のサーバーにもお店の入口を置く
    def sub_guild_ids(self) -> list[int]:
        main = int(self.cfg.guild_id or 0)
        out = []
        for x in self.settings.get("sub_guilds") or []:
            if str(x).isdigit() and int(x) != main and int(x) not in out:
                out.append(int(x))
        return out

    @staticmethod
    def _norm_name(name: str) -> str:
        import unicodedata
        return unicodedata.normalize("NFKC", str(name or "")).strip().lower()

    SUB_INFO_CHANNEL = "🏬｜本店のご案内"

    async def sub_guild_info(self, dst_gid: int) -> str:
        """サブ店舗だと分かるように：本店への招待リンク（無期限）を作って覚え、サブの一番上に「本店のご案内」（読むだけ）を置く。"""
        main, dst = self.get_guild(int(self.cfg.guild_id or 0)), self.get_guild(int(dst_gid))
        if main is None or dst is None or dst.id not in self.sub_guild_ids():
            raise ValueError("サブ店舗が見つかりません（先に「サブ店舗に本店と同じパネルを置く」を）。")
        url = str(self.settings.get("main_invite_url") or "")
        if not url:
            src = next((c for c in main.text_channels if "認証" in c.name), None) or next(
                (c for c in main.text_channels if "利用方法" in c.name), None) or main.text_channels[0]
            inv = await src.create_invite(max_age=0, max_uses=0, unique=False, reason="TN SHOP: サブ店舗から本店への入口")
            url = inv.url
            self.settings.set("main_invite_url", url)
        ch = discord.utils.get(dst.text_channels, name=self.SUB_INFO_CHANNEL)
        if ch is None:
            ow = {dst.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=False,
                                                                create_public_threads=False, create_private_threads=False),
                  dst.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True)}
            ch = await dst.create_text_channel(self.SUB_INFO_CHANNEL, position=0, overwrites=ow,
                                               topic="ここは TN SHOP のサブ店舗です。本店はこちらから。", reason="TN SHOP: サブ店舗の案内")
            try:
                await ch.edit(category=None, position=0)
            except discord.HTTPException:
                pass
        embed = discord.Embed(title="🏬 ここは TN SHOP の「サブ店舗」です", color=0xF1C40F, description=(
            f"本店（**{main.name}**）と同じお店の、もう1つの入口です。\n\n"
            "✅ **本店と共通**：ご注文・お支払い・クーポン・マイページ・お問い合わせの対応・代行実績\n"
            "✅ どちらのサーバーで注文しても、同じように処理されます\n"
            "🔔 大事なお知らせ・最新情報は**本店**が先です\n\n"
            f"👉 **[本店に入る]({url})**"))
        embed.set_footer(text="TN SHOP サブ店舗")
        mid, done = int(self.settings.get("sub_info_msg") or 0), False
        if mid:
            try:
                await ch.get_partial_message(mid).edit(embed=embed)
                done = True
            except discord.HTTPException:
                pass
        if not done:
            msg = await ch.send(embed=embed)
            self.settings.set("sub_info_msg", msg.id)
        await self.refresh_panels()
        return f"🏬 <#{ch.id}> に本店のご案内を置き、サブのパネルに「サブ店舗です」と本店への入口を足しました。"

    async def setup_all(self, guild, kinds=None) -> str:
        """一括パネル設置：SETUP_LAYOUT のお客さん向けパネルを、このサーバーにまとめて置く。
        その種類のパネルがもうあるものはそのまま。無ければ同じ名前のチャンネル（無ければカテゴリ・チャンネルを作る）に置く。
        作るチャンネルはみんなが見られて書き込めない（ボットは書ける）。管理者だけのパネルは置かない。"""
        here = {kind for _k, cid, _m, kind in self.panels.entries() if guild.get_channel(cid) is not None}
        ready = await asyncio.to_thread(self.free.pay_ready)
        ro = {guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=False),
              guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, read_message_history=True,
                                                    create_private_threads=True, send_messages_in_threads=True)}
        placed, kept, failed = [], [], []
        try:
            for cat_name, rows in SETUP_LAYOUT:
                cat = None
                for ch_name, kind in rows:
                    if kinds is not None and kind not in kinds:
                        continue
                    if kind in here:
                        kept.append(kind)
                        continue
                    ch = next((c for c in guild.text_channels if self._norm_name(c.name) == self._norm_name(ch_name)), None)
                    if ch is None:
                        if cat is None:
                            cat = next((c for c in guild.categories if self._norm_name(c.name) == self._norm_name(cat_name)), None) \
                                or await guild.create_category(cat_name, reason="TN SHOP: 一括パネル設置")
                        ch = await guild.create_text_channel(ch_name, category=cat, overwrites=ro, reason="TN SHOP: 一括パネル設置")
                    try:
                        await self._place(ch, kind, ready)
                        placed.append(f"{ch.mention}（{SETUP_LABELS.get(kind) or core.GAME_LABELS.get(kind, kind)}）")
                        here.add(kind)
                    except (PanelNotPrivate, discord.HTTPException) as exc:
                        failed.append(f"{ch_name}（{type(exc).__name__}）")
        except discord.Forbidden:
            failed.append("チャンネルを作る権限がありません（ボットに「チャンネルの管理」「ロールの管理」が要ります）")
        return ((f"✅ 置いたもの（{len(placed)}）：" + "・".join(placed) + "\n" if placed else "✅ 足りないパネルはありませんでした。\n")
                + (f"そのまま（もう置いてある）：{len(kept)}種類\n" if kept else "")
                + (("⚠️ 置けなかったもの：" + "・".join(failed)) if failed else ""))

    async def clone_panels(self, dst_gid: int) -> str:
        """本店のお客さん向けパネルを、サブ店舗の同じ名前のチャンネルに置く（管理者だけのパネルは置かない）。
        同じ名前が複数あれば、カテゴリの名前も同じものを選ぶ。見つからないものは一覧で返す。"""
        main = int(self.cfg.guild_id or 0)
        src = self.get_guild(main)
        dst = self.get_guild(int(dst_gid))
        if src is None:
            raise ValueError("本店のサーバーが見つかりません。")
        if dst is None:
            raise ValueError("サブ店舗のサーバーにボットが入っていません（招待してから、もう一度）。")
        if dst.id == main:
            raise ValueError("本店そのものは指定できません。")
        subs = self.sub_guild_ids()
        if dst.id not in subs:
            self.settings.set("sub_guilds", [*subs, dst.id])
        ready = await asyncio.to_thread(self.free.pay_ready)
        placed, missing, skipped = [], [], []
        seen: set[tuple[int, str]] = set()
        for _key, cid, _mid, kind in list(self.panels.entries()):
            if kind in PRIVATE_KINDS or kind == "admin":
                continue
            ch = src.get_channel(cid)
            if ch is None:
                continue   # 本店以外（＝もうサブにある）のパネル
            name, cat = self._norm_name(ch.name), self._norm_name(getattr(ch.category, "name", ""))
            cands = [c for c in dst.text_channels if self._norm_name(c.name) == name]
            if len(cands) > 1:
                cands = [c for c in cands if self._norm_name(getattr(c.category, "name", "")) == cat] or cands[:1]
            if not cands:
                missing.append(f"#{ch.name}（{kind}）")
                continue
            target = cands[0]
            if (target.id, kind) in seen:
                skipped.append(f"#{ch.name}（{kind}）")
                continue
            seen.add((target.id, kind))
            try:
                await self._place(target, kind, ready)
                placed.append(f"<#{target.id}>（{kind}）")
            except PanelNotPrivate:
                skipped.append(f"#{ch.name}（{kind}・非公開でない）")
            except discord.HTTPException as exc:
                missing.append(f"#{ch.name}（{kind}・置けない {type(exc).__name__}）")
        try:
            self.tree.copy_global_to(guild=dst)
            await self.tree.sync(guild=dst)
        except discord.HTTPException:
            log.exception("free: sub guild command sync failed")
        out = f"🏬 サブ店舗「{dst.name}」にパネルを {len(placed)}枚 置きました。\n" + "\n".join(placed)
        if missing:
            out += "\n\n⚠️ 同じ名前のチャンネルが見つからなかった：" + "、".join(missing)
        if skipped:
            out += "\n⏭ 置かなかった：" + "、".join(skipped)
        return out

    # ---- パネル（ゲーム・お問い合わせ・管理・対応状況）。置く・書き換えるの中身はここ1か所
    def support_status(self) -> tuple[str, float | None]:
        key = self.settings.get("support_status", "open")
        return (key if key in support.STATUS else "open"), self.settings.get("support_status_at")

    async def panel_content(self, kind: str, ready: bool | None = None):
        if kind == "ticket":
            return support.ticket_panel_text(*self.support_status()), support.TicketPanel()
        if kind == "status":
            return support.status_text(*self.support_status()), None
        if kind == "shop":
            return buy_text(self.free.A), BuyPanel()
        if kind == "qa":
            return QA_PANEL_TEXT, QAPanel()
        if kind == "record":
            return "", RecordPanel()   # 中身は埋め込み（panel_embed）
        if kind == "news":
            return "", None            # 中身は埋め込み（panel_embed）
        if kind == "ai":
            return aichat.panel_text(), AIPanel()
        if kind == "kuji":
            return kuji.panel_text(), KujiPanel()
        if kind == "psp":
            return psp_mod.panel_text(), PspPanel()
        if kind == "psp2":
            return psp2_mod.panel_text(), Psp2Panel()
        if kind == "boku":
            return boku_mod.panel_text(), BokuPanel()
        if kind == "phanpara":
            return phanpara_mod.panel_text(), PhanparaPanel()
        if kind == "recruit":
            return "", recruit.RecruitPanel()   # 中身は埋め込み（panel_embed）
        if kind == "invite":
            return invite.panel_text(self.invites), invite.InvitePanel()
        if kind == "promo_mutual":
            return promo.mutual_text(), promo.MutualPanel()
        if kind == "promo_paid":
            return promo.paid_text(promo.price(self.settings)), promo.PaidPanel()
        if kind == "promo_ticket":
            return promo.ticket_text(), promo.PromoTicketPanel()
        if kind == "intro":
            return community.intro_text(), community.IntroPanel()
        if kind == "market":
            return community.market_text(), community.MarketPanel()
        if kind == "wanted":
            return community.wanted_text(), community.WantedPanel()
        if kind == "vend":
            return "", vend.VendPanel()   # 中身は埋め込み（panel_embed・商品ごとの欄）
        if kind == "guide":
            return "", guide.GuidePanel()   # 中身は埋め込み（panel_embed・各チャンネルへのリンク）
        if kind == "console":
            return admin.console_panel_text(self), admin.ConsoleView(self.console_live())
        if kind == "verify":
            if self.settings.get("verify_external", False):   # 認証はベッドロック → こちらは案内と利用規約だけ
                return support.VERIFY_TEXT_EXTERNAL, support.TermsOnlyPanel()
            return support.VERIFY_TEXT, support.VerifyPanel()
        if kind == "muse":   # 🤝 Muse Bridge（2026-12-07・管理者だけのチャンネル）
            return admin.muse_panel_text(self), admin.MusePanel()
        if kind == "files":   # 📁 Mac のファイル（2026-12-07・管理者だけのチャンネル）
            return admin.FILES_TEXT, admin.FilesPanel()
        if kind in core.ADMIN_KINDS or kind == "xbot":   # 🐦 X自動化は専用のチャンネル（2026-12-06〜。前は管理チャンネルの中）
            return admin.section_text(kind, self), admin.VIEWS[kind]()
        if ready is None:
            ready = await asyncio.to_thread(self.free.pay_ready)
        return panel_text(kind, ready), panel_view(kind)

    async def panel_embed(self, kind: str):
        """埋め込みで見せるパネル（いまは実績パネルだけ）。それ以外は None。"""
        if kind == "record":
            return await asyncio.to_thread(record_embed)
        if kind == "news":
            return support.news_header_embed()   # お知らせは1件ずつ投稿する（2026-12-07〜。前はこの1枚に一覧）
        if kind == "recruit":
            return recruit.embed(self.settings)
        if kind == "vend":
            return vend.panel_embed(self.vend.active())
        if kind == "guide":
            return guide.embed(self._panel_channel)
        return None

    def private_problems(self, ch) -> list[str]:
        """このチャンネルを、許可した相手のほかに見られる人・ロールがいれば、その説明（空なら非公開）。
        許可：お店の管理者（DISCORD_OWNER_IDS）・サーバーの持ち主・このボット（メンバーとボットのロール）・
        設定 private_panel_roles のロール・設定 private_panel_bots のボットのロール。確かめられなければ「非公開とは言えない」。"""
        guild = ch.guild
        try:
            me = guild.me
            bots = {int(x) for x in self.settings.get("private_panel_bots") or []}
            # 許可したボットは、ロールだけでなくメンバーとしての上書きも許す（2026-12-09 一本化で前のボットに付いていた上書きが引っかかった）
            members = {int(o) for o in self.cfg.owners} | {int(me.id), int(guild.owner_id or 0)} | bots
            roles = {int(x) for x in self.settings.get("private_panel_roles") or []}
            for r in guild.roles:
                tags = getattr(r, "tags", None)
                bot_id = getattr(tags, "bot_id", None) if tags else None
                if bot_id and (int(bot_id) == int(me.id) or int(bot_id) in bots):
                    roles.add(int(r.id))
            return support.private_problems(ch, guild, members, roles)
        except Exception as exc:  # noqa: BLE001  確かめられない → 置かない
            return [f"権限を確かめられませんでした（{type(exc).__name__}）"]

    def ensure_private(self, ch, kind: str) -> None:
        if kind in PRIVATE_KINDS or kind == "admin":
            problems = self.private_problems(ch)
            if problems:
                raise PanelNotPrivate(getattr(ch, "name", str(getattr(ch, "id", ""))), problems)

    async def private_alert(self, ch, err: "PanelNotPrivate") -> None:
        """置いてある管理パネル・遠隔操作が非公開でなくなっていた → 管理者にだけ DM（通知チャンネルには出さない）。6時間に1回まで。"""
        key = f"private:{getattr(ch, 'id', '')}"
        now = time.time()
        if now - self._alerted.get(key, 0) < 6 * 3600:
            return
        self._alerted[key] = now
        log.warning("free: 非公開でないチャンネルのパネルは更新しません（#%s）", err.channel_name)
        for o in self.cfg.owners:
            await self.dm(int(o), "🔐 **管理用のパネルを更新できません**\n" + err.text())

    SUB_NOTE = "-# 🏬 ここは **TN SHOP のサブ店舗** です。注文・クーポン・支払い・お問い合わせは本店と共通です。"

    def _with_sub_note(self, ch, text):
        """サブ店舗（2026-12-08）のパネルには、先頭に「サブ店舗です」の一言（と本店への入口）を足す。本店はそのまま。"""
        gid = getattr(getattr(ch, "guild", None), "id", None)
        if gid is None or gid not in self.sub_guild_ids():
            return text
        url = str(self.settings.get("main_invite_url") or "")
        note = self.SUB_NOTE + (f"　[本店はこちら]({url})" if url.startswith("https://") else "")
        body = str(text or "")
        if body.startswith(self.SUB_NOTE.split("**")[0]):
            return body
        return (note + ("\n" + body if body else ""))[:2000]

    async def _edit_panel(self, ch, mid: int, text, embed, view) -> int:
        """パネルを書き換える。Discord の「1時間より前のメッセージの編集回数の上限」(30046) で
        弾かれたら、そのメッセージを消して貼り直す（新規投稿はこの上限の対象外）。戻り値は（新しい）message id。
        消されていた等の他のエラーはそのまま投げ直す（呼び元が NotFound を扱う）。"""
        text = self._with_sub_note(ch, text)
        try:
            await ch.get_partial_message(mid).edit(content=text or None, embed=embed, view=view)
            return mid
        except discord.HTTPException as exc:
            if getattr(exc, "code", None) != 30046:
                raise
        try:
            await ch.get_partial_message(mid).delete()
        except discord.HTTPException:
            pass
        msg = await ch.send(text or None, embed=embed, view=view)
        return msg.id

    async def _place(self, ch, kind: str, ready: bool | None = None) -> str:
        """パネルを1枚置く。すでに置いてあれば、置き直さずにその場で書き換える。戻り値 "updated" / "placed"。
        管理パネル・遠隔操作は、非公開を確かめてから（だめなら PanelNotPrivate）。"""
        self.ensure_private(ch, kind)
        key = self.panels.key_for(ch.id, kind)
        text, view = await self.panel_content(kind, ready)
        embed = await self.panel_embed(kind)
        old = self.panels.get(key)
        if old:
            try:
                new_mid = await self._edit_panel(ch, old["message"], text, embed, view)
                self.panels.put(key, new_mid, kind)
                return "updated" if new_mid == old["message"] else "placed"
            except discord.NotFound:
                self.panels.drop(key)   # 消されていた → 新しく置く
        msg = await ch.send(self._with_sub_note(ch, text) or None, embed=embed, view=view)
        self.panels.put(key, msg.id, kind)
        return "placed"

    async def tidy_admin(self, ch) -> int:
        """管理パネルを、決まった順番で並べ直す（古いものを消して、上から順に置き直す）。戻り値は置いた枚数。
        非公開でなければ、何も消さずに PanelNotPrivate。"""
        self.ensure_private(ch, "admin_orders")
        await self._drop_old_admin(ch)
        for kind in core.ADMIN_KINDS:
            key = self.panels.key_for(ch.id, kind)
            old = self.panels.get(key)
            if old:
                try:
                    await ch.get_partial_message(old["message"]).delete()
                except discord.HTTPException:
                    pass
                self.panels.drop(key)
        for kind in core.ADMIN_KINDS:
            await self._place(ch, kind)
        return len(core.ADMIN_KINDS)

    async def _drop_old_admin(self, ch) -> bool:
        """前の1枚の管理パネル（種類 "admin"）があれば消して忘れる。"""
        old = self.panels.get(ch.id)
        if not old or old.get("game") != "admin":
            return False
        try:
            await ch.get_partial_message(old["message"]).delete()
        except discord.HTTPException:
            pass
        self.panels.drop(ch.id)
        return True

    async def place_panel(self, interaction: discord.Interaction, kind: str, label: str, note: str = ""):
        """いまのチャンネルにパネルを置く。すでに置いてあれば、置き直さずにその場で書き換える。"""
        if not isinstance(interaction.channel, discord.TextChannel):
            return await interaction.response.send_message("テキストチャンネルで実行してください。", ephemeral=True)
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)   # 3秒以内に返事（送信を待つと間に合わない）
        try:
            placed = await self._place(interaction.channel, kind)
        except PanelNotPrivate as exc:
            return await interaction.followup.send(exc.text(), ephemeral=True)
        if placed == "updated":
            return await interaction.followup.send(f"{label}を最新にしました。{note}", ephemeral=True)
        await interaction.followup.send(
            f"{label}を置きました。これからは再起動のたびに自動で最新になります。{note}\n"
            "※ 1つのチャンネルに置けるパネルは1つです（管理パネルを除く。別の種類を置くと、前のものは自動更新されなくなります）。",
            ephemeral=True)

    async def refresh_panels(self, kinds=None) -> int:
        """覚えているパネルを、いまの文章・ボタンに書き換える（再起動のたび／状況が変わったとき）。消されたものは忘れる。
        前の1枚の管理パネル（"admin"）は、その場で消して同じチャンネルに4枚を置き直す。"""
        ready = await asyncio.to_thread(self.free.pay_ready)
        done = 0
        for key, cid, mid, kind in self.panels.stale():   # もう使わない種類のパネル（例：管理チャンネルの遠隔操作）→ 消す
            try:
                ch = self.get_channel(cid) or await self.fetch_channel(cid)
                await ch.get_partial_message(mid).delete()
            except discord.HTTPException:
                pass
            self.panels.drop(key)
            log.warning("free: 使わなくなったパネルを消しました（%s）", kind)
        for key, cid, mid, kind in self.panels.entries():
            if kinds and kind not in kinds and not (kind == "admin" and set(kinds) & set(core.ADMIN_KINDS)):
                continue
            try:
                ch = self.get_channel(cid) or await self.fetch_channel(cid)
                try:
                    self.ensure_private(ch, kind)
                except PanelNotPrivate as exc:
                    await self.private_alert(ch, exc)
                    continue
                if kind == "admin":
                    await self._drop_old_admin(ch)
                    for k in core.ADMIN_KINDS:
                        await self._place(ch, k, ready)
                    log.warning("free: 管理パネルを4枚に置き換えました（#%s）", getattr(ch, "name", cid))
                    done += len(core.ADMIN_KINDS)
                    continue
                text, view = await self.panel_content(kind, ready)
                embed = await self.panel_embed(kind)
                new_mid = await self._edit_panel(ch, mid, text, embed, view)
                if new_mid != mid:
                    self.panels.put(key, new_mid, kind)
                done += 1
            except discord.NotFound:
                self.panels.drop(key)
            except discord.HTTPException:
                log.exception("free: panel refresh failed (%s)", key)
        # 管理パネルが増えたとき（例：5枚目の料金・割引）、すでに管理パネルがあるチャンネルに足りない分を置く
        if not kinds or set(kinds) & set(core.ADMIN_KINDS):
            have: dict[int, set] = {}
            for _k, cid, _m, kind in self.panels.entries():
                if kind in core.ADMIN_KINDS:
                    have.setdefault(cid, set()).add(kind)
            for cid, got in have.items():
                missing = [k for k in core.ADMIN_KINDS if k not in got]
                if not missing:
                    continue
                try:
                    ch = self.get_channel(cid) or await self.fetch_channel(cid)
                    for k in missing:
                        await self._place(ch, k, ready)
                        done += 1
                    log.warning("free: 管理パネルを追加しました（%s）", "・".join(missing))
                except PanelNotPrivate as exc:
                    await self.private_alert(ch, exc)
                except discord.HTTPException:
                    log.exception("free: admin panel add failed (%s)", cid)
        log.warning("free: パネル %d 件を最新にしました", done)
        return done

    async def set_support_status(self, key: str) -> int:
        self.settings.set("support_status", key)
        self.settings.set("support_status_at", time.time())
        return await self.refresh_panels({"status", "ticket", "admin_info"})

    # ---- 利用規約（押した人にだけ。埋め込みなら4096文字まで出せる）
    # ---- 購入（チケット・支援・ソース）
    async def buy(self, interaction: discord.Interaction, key: str):
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        if key == "period":
            return await interaction.response.send_modal(DaysModal())
        if key == "support":
            return await interaction.response.send_modal(AmountModal())
        await self.buy_create(interaction, key)

    async def buy_create(self, interaction: discord.Interaction, key: str, value: int = 0):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not await asyncio.to_thread(self.free.pay_ready):
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        uid, shop = interaction.user.id, self.free.shop
        self.free.remember(uid)
        make = {"once": lambda: shop.ticket_once(uid), "period": lambda: shop.ticket_period(uid, value),
                "support": lambda: shop.support(uid, value), "source": lambda: shop.source(uid)}[key]
        created = await asyncio.to_thread(make)
        if not created.ok:
            return await interaction.followup.send(f"⚠️ {created.error}", ephemeral=True)
        label = dict(BUY_ITEMS)[key]
        await interaction.followup.send(
            f"🛒 **{label}**：**{created.amount:,}円**\n" + pay_steps(self.free, created.amount, "入金を確認でき次第、ここでお渡しします（あなたにしか見えません）。"),
            ephemeral=True, view=PayView(self, created.order, created.amount))

    async def send_product(self, interaction: discord.Interaction, order_id: str, result: dict):
        """買ったもの（クーポンコード・ソースの zip）を本人にだけ渡す。"""
        if result.get("product") == "ai" and not self.ai_grant(order_id, interaction.user.id, result) \
                and not self.ai_store.granted(order_id):   # 感想を書いてから回数を足す
            return await self._reply(interaction, AI_REVIEW_FIRST, ephemeral=True, view=ai_review_view([order_id]))
        if result.get("product") == "psp":
            return await self.psp_announce(order_id, result, interaction.user.id, interaction)
        if result.get("product") == "psp2":
            return await self.psp2_announce(order_id, result, interaction.user.id, interaction)
        if result.get("product") == "boku":
            return await self.boku_deliver(order_id, result, interaction.user.id, interaction)
        if result.get("product") == "phanpara":
            return await self.phanpara_announce(order_id, result, interaction.user.id, interaction)
        if result.get("product") == "psp_acct":
            return await self.psp_acct_deliver(order_id, result, interaction.user.id, interaction)
        if result.get("product") == "promo":
            return await self.promo_paid(order_id, result, interaction.user.id, interaction)
        if result.get("product") == "vend":
            return await self.vend_deliver(order_id, result, interaction.user.id, interaction)
        text = "✅ お支払いを確認しました。\n\n" + core.result_text({"result": result})
        view = None
        if result.get("product") == "source":
            async def download(ia: discord.Interaction):
                await ia.response.defer(ephemeral=True, thinking=True)
                data = await asyncio.to_thread(self.free.shop.download_source, ia.user.id, order_id)
                if not data:
                    return await ia.followup.send("⚠️ ダウンロードできませんでした（期限切れの可能性）。お問い合わせください。", ephemeral=True)
                await ia.followup.send("📦 ソースコードです。", file=discord.File(io.BytesIO(data), "source.zip"), ephemeral=True)
            view = discord.ui.View(timeout=86400)
            b = discord.ui.Button(label="📦 ダウンロード", style=discord.ButtonStyle.success)
            b.callback = download
            view.add_item(b)
        if result.get("product") == "kuji":   # もう1回引けるように
            view = discord.ui.View(timeout=VIEW_TIMEOUT)
            again = discord.ui.Button(label=f"🎰 もう1回引く（{kuji.PRICE}円）", style=discord.ButtonStyle.success)
            again.callback = self.kuji_buy
            view.add_item(again)
        kw = {"view": view} if view else {}
        await self._reply(interaction, text[:1900], ephemeral=True, **kw)

    # ---- 🤖 AIに相談（回数を買う・自分だけのスレッドで話す。くわしくは aichat.py）
    def ai_grant(self, order_id: str, uid: int, res: dict) -> bool:
        """回数を足す（感想を書いた注文だけ。管理者はそのまま）。戻り値：いま足したか。"""
        if not self.free.unlimited(uid) and not records.has("dc:" + order_id):
            return False
        return self.ai_store.grant(order_id, uid, str(res.get("plan") or ""), int(res.get("turns") or 0), int(res.get("files") or 0))

    def ai_sync(self, uid: int) -> list[str]:
        """払い終わった AI の注文で、まだ足していないものを足す（画面を閉じてしまった・再起動した、など）。
        戻り値：払ったが、感想がまだで足せていない注文。"""
        waiting = []
        for o in self.free.recent_orders(uid, 30):
            res = o.get("result")
            if o.get("product") == "ai" and o.get("state") == "done" and isinstance(res, dict):
                if not self.ai_grant(o["order"], uid, res) and not self.ai_store.granted(o["order"]):
                    waiting.append(o["order"])
        return waiting

    async def ai_waiting(self, interaction: discord.Interaction, waiting: list[str]) -> bool:
        """感想待ちの購入があれば、書くボタンを出す（出したら True）。"""
        if not waiting:
            return False
        await self._reply(interaction, AI_REVIEW_FIRST, ephemeral=True, view=ai_review_view(waiting))
        return True

    # ---- 🧾 購入履歴（本人だけ）
    def history_text(self, uid: int) -> str:
        G = self.free.A.paypay_gateway
        rows = [r for r in self.free.recent_orders(uid, 30) if r.get("state") != "unpaid"]

        def state(code: str) -> str:
            try:
                ok, why = G.coupon_check(code)
            except Exception:  # noqa: BLE001
                return "確認できません"
            return "未使用" if ok else ("使用済み" if "使" in str(why) else "期限切れ・無効")
        self.ai_sync(uid)
        return ops.purchase_history_text(rows, self.ai_store.left(uid), state)

    async def show_history(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        text = await asyncio.to_thread(self.history_text, interaction.user.id)
        await interaction.followup.send("🧾 **あなたの購入履歴**（新しい順・あなたにしか見えません）\n" + text[:1850], ephemeral=True)

    # ---- 🎌 プロスピ代行（くわしくは psp.py。受付・支払い・引き継ぎ情報の預かり）
    async def psp_buy(self, interaction: discord.Interaction, product: str):
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        if product not in psp_mod.PRODUCTS:
            return await interaction.response.send_message("商品が見つかりません。", ephemeral=True)
        await interaction.response.send_modal(PspModal(self, product))

    async def psp_create(self, interaction: discord.Interaction, product: str, trans_cd: str, password: str, laps: int):
        await interaction.response.defer(ephemeral=True, thinking=True)
        err = psp_mod.check_order(product, trans_cd, password, laps)
        if err:
            return await interaction.followup.send(f"⚠️ {err}", ephemeral=True)
        uid = interaction.user.id
        if not self.free.unlimited(uid) and not await asyncio.to_thread(self.free.pay_ready):   # 管理者タダは受付オフでも通す
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        ref = "psp" + secrets.token_urlsafe(12)
        await asyncio.to_thread(self.psp_creds.put, ref, uid, product, psp_mod.laps_of(product, laps), trans_cd, password)
        free = self.free.unlimited(uid)   # 管理者（オーナー）はタダ
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/psp/order",
                                           {"product": product, "ref": ref, "laps": psp_mod.laps_of(product, laps),
                                            "energy": psp_mod.PRODUCTS[product][3], "admin_free": free, **_extra(self, interaction)})
        if s != 200 or not d.get("order"):
            await asyncio.to_thread(self.psp_creds.forget, ref)
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        order = str(d["order"])
        if d.get("admin_free"):   # 管理者タダ：支払いを飛ばして、入金時と同じ受け渡しをその場で走らせる
            await interaction.followup.send("👑 管理者なので **無料** で受け付けます。", ephemeral=True)
            kind, job, msg, data = await asyncio.to_thread(self.free.retry, uid, order)
            return await after_pay(self, interaction, order, 0, None, kind, job, msg, data, "")
        amount = int(d.get("amount") or 0)
        await interaction.followup.send(
            f"🎌 **プロスピ代行：{psp_mod.product_label(product, laps)}**：**{amount:,}円**\n"
            + pay_steps(self.free, amount, "引き継ぎ情報は暗号化して預かりました（管理者だけが扱います）。入金を確認でき次第、受け付けます。", order=order),
            ephemeral=True, view=PayView(self, order, amount))

    async def psp_acct_buy(self, interaction: discord.Interaction):
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        avail = await asyncio.to_thread(self.psp_stock.available)
        if not avail:
            return await interaction.followup.send("🎁 いまは初期アカウントの在庫がありません。入荷までお待ちください。", ephemeral=True)
        opts = [discord.SelectOption(label=f"{(i.get('rank') or '垢')} — {int(i.get('price') or 0):,}円",
                                     description=(i.get("note") or "")[:90] or None, value=i["id"]) for i in avail[:25]]
        sel = discord.ui.Select(placeholder="買う初期アカウントを選ぶ", options=opts)

        async def pick(ia: discord.Interaction):
            await self.psp_acct_pick(ia, sel.values[0])
        sel.callback = pick
        v = discord.ui.View(timeout=VIEW_TIMEOUT)
        v.add_item(sel)
        await interaction.followup.send(f"🎁 **初期アカウント**（在庫 {len(avail)}件）。買うものを選んでください。", ephemeral=True, view=v)

    async def psp_acct_pick(self, interaction: discord.Interaction, item_id: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        uid = interaction.user.id
        if not self.free.unlimited(uid) and not await asyncio.to_thread(self.free.pay_ready):   # 管理者タダは受付オフでも通す
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        ref = "pspacct" + secrets.token_urlsafe(10)
        item = await asyncio.to_thread(self.psp_stock.reserve, item_id, ref, uid)   # 同じ人の前の予約は在庫に戻す
        if not item:
            return await interaction.followup.send("⚠️ そのアカウントは、ちょうど他の方に売れたようです。もう一度選び直してください。", ephemeral=True)
        free = self.free.unlimited(uid)   # 管理者（オーナー）はタダ
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/psp/account/order",
                                           {"ref": ref, "rank": item.get("rank") or "", "price": int(item.get("price") or 0),
                                            "admin_free": free})
        if s != 200 or not d.get("order"):
            await asyncio.to_thread(self.psp_stock.release, ref)
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        order = str(d["order"])
        if d.get("admin_free"):   # 管理者タダ：支払いを飛ばして、その場で引き継ぎコードをお渡し
            await interaction.followup.send("👑 管理者なので **無料** でお渡しします。", ephemeral=True)
            kind, job, msg, data = await asyncio.to_thread(self.free.retry, uid, order)
            return await after_pay(self, interaction, order, 0, None, kind, job, msg, data, "")
        amount = int(d.get("amount") or 0)
        await interaction.followup.send(
            f"🎁 **初期アカウント：{item.get('rank') or '垢'}**：**{amount:,}円**\n"
            + pay_steps(self.free, amount, "入金を確認でき次第、引き継ぎコードを**あなたにだけ**お渡しします。30分以内にお支払いください（それを過ぎると在庫に戻ります）。"),
            ephemeral=True, view=PayView(self, order, amount))

    async def optional_review_view(self, uid: int | None, key: str, shop: str) -> discord.ui.View | None:
        """プロスピ・ソスコの受け渡しにつける「⭐ 感想を書く」（任意。受け取りは止めない）。もう書いていれば None。"""
        if not uid or await asyncio.to_thread(records.has, key):
            return None
        v = discord.ui.View(timeout=None)
        v.add_item(review_button(key, shop))
        return v

    async def psp_acct_deliver(self, order_id: str, res: dict, uid: int | None, interaction=None) -> None:
        """支払い済み：予約していた在庫を本人に渡す。sell は1回だけ成功するので二重に渡らない。"""
        ref = res.get("ref", "")
        cred = await asyncio.to_thread(self.psp_stock.sell, ref)
        first = cred is not None
        if cred is None:   # もう渡し済み → 引き継ぎ情報は残してあるので、本人には見せ直せる
            cred = await asyncio.to_thread(self.psp_stock.sold_cred, ref)
        if cred is None:   # 渡せる在庫が無い（予約が切れたあと、ほかの人に売れた等）。払ってもらっているので、必ず人が対応する
            msg = ("⚠️ お支払いは確認できましたが、選んだアカウントを確保できませんでした。\n"
                   "管理者に知らせました。返金または別のアカウントで対応しますので、少しお待ちください（「🎫 お問い合わせ」からもご連絡いただけます）。")
            if order_id not in self._psp_missing:
                self._psp_missing.add(order_id)
                warn = (f"🚨 **リセマラ垢：入金済みなのに渡せる在庫がありません**（注文 `{order_id}`" + (f"・<@{uid}>" if uid else "")
                        + "）。予約が切れたあとに入金が確定し、その垢はもう売れています。返金するか、別の垢を渡してください。")
                if not await self.notify(warn):
                    for o in self.cfg.owners:
                        await self.dm(int(o), warn)
                if interaction is None and uid:
                    await self.dm(uid, msg)
            if interaction is not None:
                await self._reply(interaction, msg, ephemeral=True)
            return
        text = "✅ お支払いを確認しました。\n\n" + psp_mod.acct_result_line({"cred": cred})
        rkey = "dc:" + order_id
        if first:
            await asyncio.to_thread(records.note_item, rkey, f"プロスピ初期アカウント（{cred.get('rank') or '在庫'}）")
        rv = await self.optional_review_view(uid, rkey, "psp")
        sent = await self.dm(uid, text, rv) if (uid and first) else False
        if interaction is not None:   # その場の本人には、いつでも見せる（DM が届かなかった人が受け取り直せる）
            await self._reply(interaction, "✅ お支払いを確認しました。引き継ぎコードを DM でお送りしました。" if sent else text, ephemeral=True,
                              **({"view": rv} if rv else {}))
        if not first:
            return
        if not sent and interaction is None:   # あとから入金が分かったが DM が届かない → 本人は「🔄 状況を見る」から受け取れる
            await self.notify("⚠️ リセマラ垢：DM を送れませんでした" + (f"（<@{uid}>）" if uid else "（相手が分かりません）")
                              + f"。本人が「🔄 自分の状況」から開けば受け取れます（{psp_mod.SOLD_KEEP // 86400}日のあいだ）。")
        await self.notify(f"🎁 **リセマラ垢が売れました**：{cred.get('rank') or '垢'}" + (f"・<@{uid}>" if uid else ""))
        if uid:
            await self.give_customer_role(uid)

    async def psp_run_vroad(self, ref: str) -> str:
        """🎌 プロスピ Vロード代行を実際に回す（エンジンは ~/catsdaiko-host/purosupi/・既定オフ）。管理者だけが呼ぶ。
        引き継ぎ情報は psp_creds から取り、進み具合はお客さんに DM。走っているあいだは1本だけ（二重起動しない）。"""
        from discord_free import psp as P, psp_engine
        if not psp_engine.available():
            return "⚠️ プロスピのエンジンが入っていません（~/catsdaiko-host/purosupi/）。手作業の『▶️ 開始をDM』をお使いください。"
        if not P.engine_on():
            return "⚠️ エンジンは既定オフです。有効にするには ~/.catsdaiko5.env に PSP_ENGINE_ON=1 を足して再起動してください（オーナー判断）。"
        if psp_engine.active(ref):
            return "すでに実行中です。"
        c = await asyncio.to_thread(self.psp_creds.get, ref)
        if not c:
            return "⚠️ その受付の引き継ぎ情報がありません（完了済み・期限切れの可能性）。"
        uid = int(c.get("uid") or 0)
        label = P.product_label(c.get("product", ""), int(c.get("laps") or 0))

        async def on_event(kind: str, payload: dict):
            if kind == "vroad_status" and uid:   # 引き継ぎ成功・周回開始
                await self.dm(uid, f"▶️ プロスピ代行を開始しました（{label}）。残り周回：{payload.get('rem_cnt', '—')}。"
                                   "終わったらまた連絡します。")
            elif kind == "session_end" and uid:
                await self.dm(uid, f"✅ プロスピ代行が一区切りつきました（{label}）。"
                                   f"消化 {payload.get('matches', 0)}試合・勝ち {payload.get('won', 0)}。")

        async def run():
            try:
                r = await psp_engine.run_vroad(ref, c["trans_cd"], c["password"], int(c.get("laps") or 0),
                                               bool(c.get("energy") or P.PRODUCTS.get(c.get("product", ""), (0, 0, 0, False))[3]),
                                               label, on_event)
            except Exception:  # noqa: BLE001  エンジンの例外でも、結果の知らせと後片づけは必ず行う
                log.exception("free: psp run failed (%s)", ref)
                await self.notify(f"⚠️ プロスピ代行でエラー（{label}・<@{uid}>）。引き継ぎ情報は残っています（作業待ちから確認できます）。")
                self._psp_tasks.pop(ref, None)
                return
            st = (r.get("stats") or {})
            msg = (f"🎌 プロスピ代行 結果（{label}・<@{uid}>）：" +
                   ("成功" if r.get("ok") else "⚠️ " + str(r.get("error") or "失敗")) +
                   (f"・消化 {st.get('done', 0)}試合・勝ち {st.get('won', 0)}（{st.get('reason', '')}）" if r.get("ok") else ""))
            await self.notify(msg)
            for o in self.cfg.owners:
                await self.dm(int(o), msg + "\n（完了にするときは「🎌 プロスピ」→「🎌 作業待ち」→「✅ 完了にする」で情報を消してください）")
            self._psp_tasks.pop(ref, None)

        self._psp_tasks = getattr(self, "_psp_tasks", {})
        self._psp_tasks[ref] = asyncio.create_task(run())
        return f"▶️ エンジンで Vロード代行を始めました（{label}）。進み具合はお客さんに DM します。「⏹ 止める」で止められます。"

    async def psp_bulk_create(self, count: int, price: int, *, rank: str = "新規（チュートリアル済）",
                              gap: float = 4.0) -> str:
        """🏭 プロスピ新規垢を量産して在庫（StockStore）に積む。管理者だけが呼ぶ。
        エンジンは ~/catsdaiko-host/purosupi/・既定オフ。払い出せた垢は、できた分からそのまま「🎁 初期アカウント」で売れる。
        引き継ぎ情報（trans_cd＋パスワード）は暗号化して在庫に入る。進み具合はオーナー DM に流す。"""
        from discord_free import psp as P, psp_engine
        if not psp_engine.bulk_available():
            return "⚠️ 量産エンジンが入っていません（~/catsdaiko-host/purosupi/ に account_creator.py / bulk.py）。"
        if not P.engine_on():
            return "⚠️ エンジンは既定オフです。有効にするには ~/.catsdaiko5.env に PSP_ENGINE_ON=1 を足して再起動してください（オーナー判断）。"
        count = max(1, min(200, int(count)))
        price = max(1, min(P.ACCT_MAX_PRICE, int(price)))
        gap = max(0.0, min(float(gap), 120.0))
        interval = (gap, gap * 2 if gap > 0 else 0.0)
        state = {"ok": 0}

        async def on_progress(i: int, n: int, r: dict):
            if r.get("ok"):
                note = f"量産 {r.get('user_name', '')}/{r.get('device_name', '')}".strip()
                await asyncio.to_thread(self.psp_stock.add, rank, note[:120], price,
                                        r.get("trans_cd") or "", r.get("trans_password") or "")
                state["ok"] += 1
                await self.refresh_panels(("psp", "admin_psp"))
            if i % 10 == 0 or i == n:
                for o in self.cfg.owners:
                    await self.dm(int(o), f"🏭 プロスピ量産中 {i}/{n}（在庫化 {state['ok']}）")

        async def run():
            try:
                results = await psp_engine.run_bulk_create(count, interval=interval, on_progress=on_progress)
            except Exception as exc:  # noqa: BLE001  通信・エンジンの失敗はここで止める（お店は落とさない）
                log.exception("psp bulk create failed")
                msg = f"🏭 プロスピ量産 中断：{type(exc).__name__}（在庫化 {state['ok']} 件は残っています）。"
                await self.notify(msg)
                for o in self.cfg.owners:
                    await self.dm(int(o), msg)
                return
            ok = sum(1 for r in results if r.get("ok"))
            fail = len(results) - ok
            msg = (f"🏭 プロスピ量産 完了：{ok}/{len(results)} 件を在庫に追加（{price:,}円・{rank}）。"
                   + (f" 失敗 {fail} 件。" if fail else "")
                   + " パネルの「🎁 初期アカウント」から売れます。")
            await self.notify(msg)
            for o in self.cfg.owners:
                await self.dm(int(o), msg)
            await self.refresh_panels(("psp", "admin_psp"))

        self._psp_bulk_tasks = getattr(self, "_psp_bulk_tasks", {})
        import secrets as _secrets
        jid = _secrets.token_hex(4)
        self._psp_bulk_tasks[jid] = asyncio.create_task(run())
        hi = int(gap * 2) if gap > 0 else 0
        return (f"🏭 量産を始めました：{count} 件（間隔 {int(gap)}〜{hi}秒・在庫価格 {price:,}円・{rank}）。"
                "できた分からお客さんが買えます。進み具合はオーナー DM に流します。")

    async def psp_announce(self, order_id: str, res: dict, uid: int | None, interaction=None) -> None:
        """プロスピの入金を確認したとき（同期の支払い・あとからの入金の両方から呼ぶ。同じ注文は1回だけ）。"""
        product, laps = res.get("product_key", ""), int(res.get("laps") or 0)
        if interaction is not None:   # 支払い直後：その場で受付を見せる
            await self._reply(interaction, psp_mod.queued_text(product, laps), ephemeral=True)
        if order_id in self._psp_announced:
            return
        self._psp_announced.add(order_id)
        log_ = [x for x in (self.settings.get("psp_announced") or []) if x != order_id] + [order_id]   # 古い順（新しいものを残す）
        self.settings.set("psp_announced", log_[-1000:])
        await asyncio.to_thread(self.psp_creds.mark_paid, res.get("ref", ""))   # 入金済み＝作業待ち（片づけの対象から外す）
        if uid and interaction is None:   # あとから入金が分かった → DM で受付を知らせる
            await self.dm(uid, psp_mod.queued_text(product, laps))
        extra = "🤖 エンジン接続済み：自動で代行します。" if psp_mod.engine_on() else "✋ オーナー作業待ち：手作業で代行してください。"
        who = f"・<@{uid}>" if uid else ""
        ref = res.get("ref", "")
        v = discord.ui.View(timeout=None)
        v.add_item(psp_cred_button(ref))
        if psp_mod.engine_on():
            v.add_item(admin.psp_run_button(ref))
            v.add_item(admin.psp_stop_button(ref))
        else:
            v.add_item(admin.psp_start_button(ref))
        v.add_item(admin.psp_done_button(ref))
        await self.notify(f"🎌 **プロスピ代行の入金**：{psp_mod.product_label(product, laps)}"
                          + ("・エナジー有" if res.get("energy") else "") + who + f"\n{extra}")
        label = psp_mod.product_label(product, laps)
        for o in self.cfg.owners:
            await self.dm(int(o), f"🎌 **プロスピ代行 作業待ち**：{label}" + who + f"\n{extra}\n"
                          "🔑 引き継ぎ情報・▶️ 開始をDM・✅ 完了（管理パネル「🎌 プロスピ」→「🎌 作業待ち」からも）。", v)
        from discord_free import psp_engine
        if psp_mod.engine_on() and psp_engine.available():   # エンジンが有効なら、入金確認で自動で回す（にゃんこ等が自動実行するのと同じ親和性）
            start = await self.psp_run_vroad(ref)
            await self.notify("🤖 プロスピ：自動で回します。" + start[:150])
            if uid:
                await self.dm(uid, "🤖 自動で代行を開始しました。進み具合はこの DM にお知らせします。")

    # ---- 🎌 プロスピ代行（新エンジン版。くわしくは psp2.py／psp2_engine.py）
    async def psp2_buy(self, interaction: discord.Interaction, menu: str):
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        if menu not in psp2_mod.MENUS:
            return await interaction.response.send_message("メニューが見つかりません。", ephemeral=True)
        if menu in ("vroad", "trial"):   # お預かり型は引き継ぎ情報が要る
            return await interaction.response.send_modal(Psp2Modal(self, menu=menu))
        if menu == "stone":   # 石垢は目標エナジーを入れる（1000〜5000・空欄は既定5000）
            return await interaction.response.send_modal(Psp2StoneModal(self))
        await self.psp2_create(interaction, menu, "", "")

    async def psp2_create(self, interaction: discord.Interaction, menu: str, trans_cd: str, password: str,
                          target_energy: int | None = None, energy_budget: int | None = None,
                          trial_group: str | None = None):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)
        err = psp2_mod.check_order(menu, trans_cd, password, target_energy, energy_budget, trial_group)
        if err:
            return await interaction.followup.send(f"⚠️ {err}", ephemeral=True)
        if menu in ("vroad", "trial") and await asyncio.to_thread(self.psp2_creds.active_any, str(trans_cd or "").strip()):
            # 同じアカウントの代行が進行中（メニューが違っても同じ垢）：2つのジョブが同じ垢を引き継ぐとセッションが競合する
            return await interaction.followup.send("⚠️ その引き継ぎコードは、いま代行中（または作業待ち）です。終わるまで新しい注文は作れません。", ephemeral=True)
        uid = interaction.user.id
        if not self.free.unlimited(uid) and not await asyncio.to_thread(self.free.pay_ready):   # 管理者タダは受付オフでも通す
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        ref = "psp2" + secrets.token_urlsafe(12)
        await asyncio.to_thread(self.psp2_creds.put, ref, uid, menu, trans_cd, password, target_energy,
                                energy_budget, trial_group)
        free = self.free.unlimited(uid)   # 管理者（オーナー）はタダ
        order_body = {"menu": menu, "ref": ref, "admin_free": free}
        if menu == "trial":   # 料金ティアの計算に予算が要る（系統は注文の控え用）
            order_body["energy_budget"] = int(energy_budget or psp2_mod.TRIAL_ENERGY_BUDGET_DEFAULT)
            order_body["trial_group"] = trial_group or psp2_mod.TRIAL_GROUP_DEFAULT
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/psp2/order", order_body)
        if s != 200 or not d.get("order"):
            await asyncio.to_thread(self.psp2_creds.forget, ref)
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        order = str(d["order"])
        if d.get("admin_free"):   # 管理者タダ：支払いを飛ばして、入金時と同じ受け渡しをその場で走らせる
            await interaction.followup.send("👑 管理者なので **無料** で受け付けます。", ephemeral=True)
            kind, job, msg, data = await asyncio.to_thread(self.free.retry, uid, order)
            return await after_pay(self, interaction, order, 0, None, kind, job, msg, data, "")
        amount = int(d.get("amount") or 0)
        detail = ""
        if menu == "trial":
            budget = int(energy_budget or psp2_mod.TRIAL_ENERGY_BUDGET_DEFAULT)
            detail = (f"系統：{psp2_mod.trial_group_label(trial_group or psp2_mod.TRIAL_GROUP_DEFAULT)}"
                      f"／エナジー予算：{budget}（{psp2_mod.trial_tier_text(budget)}）\n")
        await interaction.followup.send(
            f"🎌 **プロスピ代行（新）：{psp2_mod.menu_label(menu)}**：**{amount:,}円**\n" + detail
            + pay_steps(self.free, amount, "引き継ぎ情報は暗号化して預かりました（管理者だけが扱います）。入金を確認でき次第、受け付けます。"),
            ephemeral=True, view=PayView(self, order, amount))

    async def psp2_announce(self, order_id: str, res: dict, uid: int | None, interaction=None) -> None:
        """プロスピ（新）の入金を確認したとき（同期の支払い・あとからの入金の両方から呼ぶ。同じ注文は1回だけ）。
        本人がその場で開いた（interaction 付き）ときも、状態の返信だけで終わらせず、受付と自動実行まで進める
        （旧 psp_announce と同じ形。ここで止めると「受付のまま動かない・DMも来ない」になる）。"""
        from discord_free import psp2_engine
        ref = str(res.get("ref") or "")
        menu = str(res.get("menu") or "")
        cred = await asyncio.to_thread(self.psp2_creds.get, ref) if ref else None
        outcome = (cred or {}).get("outcome")
        if interaction is not None:   # 本人がその場で開いた：いまの状態を見せる（受付・実行はこのあと続ける）
            if outcome and outcome.get("ok") and menu in ("account", "stone"):
                await self._reply(interaction, psp2_mod.account_result_text(outcome), ephemeral=True)
            elif outcome:
                text = psp2_mod.done_text(menu, outcome) if outcome.get("ok") else psp2_mod.failed_text(outcome)
                await self._reply(interaction, text, ephemeral=True)
            else:
                await self._reply(interaction, psp2_mod.queued_text(menu, cred), ephemeral=True)
        if order_id in self._psp2_announced:
            return
        self._psp2_announced.add(order_id)
        log_ = [x for x in (self.settings.get("psp2_announced") or []) if x != order_id] + [order_id]
        self.settings.set("psp2_announced", log_[-1000:])
        if ref:
            await asyncio.to_thread(self.psp2_creds.mark_paid, ref, order_id)
        await asyncio.to_thread(records.note_item, "dc:" + order_id, f"プロスピ代行（新）（{psp2_mod.MENUS.get(menu, ('', menu))[1]}）")
        if uid and interaction is None:   # あとから入金が分かった → DM で受付を知らせる（その場の支払いは上の返信で足りる）
            await self.dm(uid, psp2_mod.queued_text(menu, cred))
        auto = psp2_engine.available() and psp2_mod.live_on()
        extra = "🤖 新エンジン有効（PROSPI2_LIVE）：自動で代行します。" if auto else "✋ オーナー作業待ち：手作業で代行してください（自動実行は PROSPI2_LIVE=1 で有効）。"
        if menu == "trial" and cred:
            budget = psp2_mod.energy_budget_of(cred)
            extra += (f"\n🧪 系統：{psp2_mod.trial_group_label(psp2_mod.trial_group_of(cred))}"
                      f"／エナジー予算：{budget}（{psp2_mod.trial_tier_text(budget)}）"
                      f"／受付番号 `{ref}`")
        who = f"・<@{uid}>" if uid else ""
        await self.notify(f"🎌 **プロスピ代行（新）の入金**：{psp2_mod.menu_label(menu)}{who}\n{extra}")
        if cred:
            v = discord.ui.View(timeout=None)
            v.add_item(psp2_cred_button(ref))
            for o in self.cfg.owners:
                await self.dm(int(o), f"🎌 **プロスピ代行（新） 作業待ち**：{psp2_mod.menu_label(menu)}{who}\n{extra}", v)
        if auto and ref and not outcome:
            self._psp2_start_task(order_id, ref)

    async def psp2_run_job(self, order_id: str, ref: str) -> None:
        """🎌 プロスピ（新）の実行（PROSPI2_LIVE のとき・入金確認で自動で回す）。進み具合はお客さんに DM。
        ゲームのサーバーと通信するのは psp2_engine の中だけ（テストでは差し替える）。"""
        from discord_free import psp2_engine
        try:
            cred = await asyncio.to_thread(self.psp2_creds.get, ref)
            if not cred or cred.get("outcome"):
                return
            uid = int(cred.get("uid") or 0)
            menu = str(cred.get("menu") or "")
            who = f"・<@{uid}>" if uid else ""

            last_progress = 0.0   # 進捗DMの間引き（前回から120秒以上空いた時だけ送る）

            async def on_event(kind: str, payload: dict):
                nonlocal last_progress
                if kind == "started" and uid:
                    await self.dm(uid, f"▶️ プロスピ代行（新）を開始しました（{psp2_mod.menu_label(menu)}）。終わったらまた連絡します。")
                elif kind == "timeout":
                    await self.notify(f"⏰ **プロスピ代行（新）：上限時間を超えました**"
                                      f"（{psp2_mod.menu_label(menu)}{who}・受付番号 `{ref}`）\n"
                                      "協調停止を頼みました。経過は保存済みで、結果は確定させていません。"
                                      "管理パネル「🎌 プロスピ」→「🎌 新エンジン作業待ち」から確認・再実行できます。")
                elif kind == "progress" and uid:   # 周回中の進捗（橋渡しが5試合ごとに知らせる）
                    now = time.monotonic()
                    if now - last_progress >= 120:
                        last_progress = now
                        await self.dm(uid, psp2_mod.progress_text(menu, payload))

            if menu == "vroad":
                r = await psp2_engine.run_vroad(ref, str(cred.get("trans_cd") or ""), str(cred.get("password") or ""), on_event)
            elif menu == "stone":
                saved = await asyncio.to_thread(self.psp2_creds.get_progress, ref)
                target = psp2_mod.target_energy_of(cred)   # 注文時に指定された目標（再開時も預かりから復元）

                def _save_progress(p: dict):   # エンジンのスレッドから呼ばれる（CredStore はスレッド安全）
                    self.psp2_creds.set_progress(ref, p)

                r = await psp2_engine.create_stone(ref, on_event, saved=saved, on_progress_save=_save_progress,
                                                   target_energy=target)
            elif menu == "trial":
                saved = await asyncio.to_thread(self.psp2_creds.get_progress, ref)
                budget = psp2_mod.energy_budget_of(cred)   # 注文時の予算（再開時も預かりから復元）
                used = int((saved or {}).get("energy_used") or 0)   # 使用済みを引き継ぐ（予算はリセットしない）

                def _save_trial_progress(p: dict):   # エンジンのスレッドから呼ばれる（CredStore はスレッド安全）
                    self.psp2_creds.set_progress(ref, p)

                r = await psp2_engine.run_trial(ref, str(cred.get("trans_cd") or ""), str(cred.get("password") or ""),
                                                on_event, on_progress_save=_save_trial_progress,
                                                energy_budget=budget, energy_used=used,
                                                trial_group=psp2_mod.trial_group_of(cred))
            elif menu == "account":
                r = await psp2_engine.create_account(ref, on_event)
            else:   # メニューが読めない預かりは、勝手に垢作成などへ振り替えない（管理者が確認する）
                log.warning("free: psp2 job skipped: unknown menu %r (%s)", menu, ref)
                await self.notify(f"🎌 **プロスピ代行（新）：メニューが分からない注文があります**（受付 `{ref}`）。預かりを確認してください。")
                return
            if r.get("code") == "not_live":   # ゲートで止まった（手作業に回す。結果は入れない）
                return
            if r.get("code") == "not_ready":   # エンジン未反映（手作業に回す。結果は入れない）
                await self.notify(f"🎌 **プロスピ代行（新）：試練アイテム周回はエンジン反映待ちです**{who}\n"
                                  "エナジー予算対応エンジンが入るまで自動実行は止めています。作業待ちとして確認してください。")
                return
            if r.get("code") == "already_running":   # 別の実行が走っている（この実行の失敗ではない。結果は入れない）
                return
            if r.get("stopped") and r.get("reason") == "manual":
                # 管理者が止めた（失敗で確定させない。自動再開も止めてある）
                if uid:
                    await self.dm(uid, "⏹ 代行をいったん止めました。経過は保存済みで、管理者が確認して続きを進めます。")
                await self.notify(f"⏹ **プロスピ代行（新）：手動で止めました**"
                                  f"（{psp2_mod.menu_label(menu)}{who}・受付番号 `{ref}`）\n"
                                  "結果は確定させていません。再開は作業待ちの「▶️ 再実行」から。")
                return
            if r.get("code") == "timeout" and menu not in ("stone", "trial"):
                # 上限時間で止めた（結果は確定させない。管理者が作業待ちから再実行できる）
                if uid:
                    await self.dm(uid, "⏰ 代行が上限時間を超えたため、いったん止めました。"
                                       "経過は保存済みで、管理者が確認して続きを進めます。")
                await self.notify(f"⏰ **プロスピ代行（新）：上限時間で止めました**"
                                  f"（{psp2_mod.menu_label(menu)}{who}・受付番号 `{ref}`）\n"
                                  "結果は確定させていません。作業待ちから再実行できます。")
                return
            if menu == "trial" and not r.get("ok") and (r.get("pending") or r.get("stopped")):
                # 全100到達でも予算使い切りでもない間は完了にしない。結果は入れず、経過から再開できる形で置く
                if uid:
                    await self.dm(uid, psp2_mod.trial_farming_text(r))
                await self.notify(f"🎌 **プロスピ代行（新） 試練アイテム周回は継続中**：{psp2_mod.menu_label(menu)}{who}\n"
                                  f"100個に届いていないアイテムはあと {r.get('below')} 種、"
                                  f"使用エナジー {r.get('energy_used', 0)}/{r.get('energy_budget')}。"
                                  "定期的に自動で再開します（予算は引き継がれます）。")
                return
            if menu == "stone" and not r.get("ok") and not (r.get("pending") or r.get("stopped")):
                # 橋渡しが「育成中」を付け損ねた失敗でも、経過（資格情報）が残っていれば
                # 失敗で確定させない（確定すると outcome が付いて二度と再開されなくなる）。
                prog = await asyncio.to_thread(self.psp2_creds.get_progress, ref)
                if prog:
                    r = {**r, "pending": True, "energy": r.get("energy", prog.get("energy"))}
            if menu == "stone" and not r.get("ok") and (r.get("pending") or r.get("stopped")):
                # 石垢は目標エナジー以上になるまでお渡ししない。結果は入れず、育成経過から再開できる形で置く
                if uid:
                    await self.dm(uid, psp2_mod.growing_text(r))
                await self.notify(f"🎌 **プロスピ代行（新） 石垢は育成中**：{psp2_mod.menu_label(menu)}{who}\n"
                                  f"現在エナジー {r.get('energy')}／{r.get('target') or psp2_mod.target_energy_of(cred)}。定期的に自動で再開します。")
                return
            if r.get("ok"):
                outcome = {"ok": True, "stats": r.get("stats") or {},
                           "trans_cd": r.get("trans_cd") or "", "trans_password": r.get("trans_password") or "",
                           "energy": r.get("energy"),
                           "energy_budget": r.get("energy_budget"), "energy_used": r.get("energy_used"),
                           "trial_group": r.get("trial_group") or psp2_mod.trial_group_of(cred)}
                await asyncio.to_thread(self.psp2_creds.set_outcome, ref, outcome)
                sent = True
                if uid:
                    if menu in ("account", "stone"):
                        sent = await self.dm(uid, psp2_mod.account_result_text(outcome))
                    else:
                        rv = await self.optional_review_view(uid, "dc:" + order_id, "psp2")
                        await self.dm(uid, psp2_mod.done_text(menu, outcome), rv)
                await self.notify(f"🎌 **プロスピ代行（新）が完了**：{psp2_mod.menu_label(menu)}{who}")
                if uid and not sent and menu in ("account", "stone"):
                    # 引き継ぎ情報の DM が届かなかった：結果は預かりに保存済みで、
                    # 本人が「🔄 自分の状況」から受け取り直せる。その旨を管理者にも知らせる。
                    await self.notify(f"⚠️ **プロスピ代行（新）：完了DMを送れませんでした**（{psp2_mod.menu_label(menu)}{who}）\n"
                                      f"引き継ぎ情報は預かりに保存済みです。本人が「🔄 自分の状況」から開けば受け取れます（{psp2_mod.DONE_KEEP // 86400}日のあいだ）。")
                if uid:
                    await self.give_customer_role(uid)
            else:
                outcome = {"ok": False, "error": str(r.get("error") or "")}
                await asyncio.to_thread(self.psp2_creds.set_outcome, ref, outcome)
                if uid:
                    await self.dm(uid, psp2_mod.failed_text(outcome))
                await self.notify(f"⚠️ **プロスピ代行（新）に失敗**：{psp2_mod.menu_label(menu)}{who}\n理由：{str(r.get('error') or '')[:200]}")
        except Exception:  # noqa: BLE001  エンジンの失敗でお店は落とさない
            log.exception("free: psp2 job failed (%s)", ref)
        finally:
            self._psp2_tasks.pop(ref, None)

    # ---- 🌀 ファンパレ代行（くわしくは phanpara.py／phanpara_engine.py）
    async def phanpara_buy(self, interaction: discord.Interaction, menu: str):
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        if menu not in phanpara_mod.MENUS:
            return await interaction.response.send_message("メニューが見つかりません。", ephemeral=True)
        if menu in phanpara_mod.CUSTODY_MENUS:   # お預かり型は連携情報が要る
            return await interaction.response.send_modal(PhanparaModal(self, menu=menu))
        await self.phanpara_stock_buy(interaction)   # 石垢は在庫販売（受注生産にはしない）

    async def phanpara_create(self, interaction: discord.Interaction, menu: str,
                              transfer_id: str, password: str):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)
        err = phanpara_mod.check_order(menu, transfer_id, password)
        if err:
            return await interaction.followup.send(f"⚠️ {err}", ephemeral=True)
        if menu in phanpara_mod.CUSTODY_MENUS and await asyncio.to_thread(
                self.phanpara_creds.active_any, str(transfer_id or "").strip()):
            # 同じアカウントの代行が進行中：2つのジョブが同じ垢を引き継ぐとセッションが競合する
            return await interaction.followup.send("⚠️ そのデータ連携IDは、いま代行中（または作業待ち）です。終わるまで新しい注文は作れません。", ephemeral=True)
        uid = interaction.user.id
        if not self.free.unlimited(uid) and not await asyncio.to_thread(self.free.pay_ready):   # 管理者タダは受付オフでも通す
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        ref = "phanpara" + secrets.token_urlsafe(12)
        await asyncio.to_thread(self.phanpara_creds.put, ref, uid, menu,
                                str(transfer_id or "").strip(), password)
        free = self.free.unlimited(uid)   # 管理者（オーナー）はタダ
        order_body = {"menu": menu, "ref": ref, "admin_free": free}
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/phanpara/order", order_body)
        if s != 200 or not d.get("order"):
            await asyncio.to_thread(self.phanpara_creds.forget, ref)
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        order = str(d["order"])
        if d.get("admin_free"):   # 管理者タダ：支払いを飛ばして、入金時と同じ受け渡しをその場で走らせる
            await interaction.followup.send("👑 管理者なので **無料** で受け付けます。", ephemeral=True)
            kind, job, msg, data = await asyncio.to_thread(self.free.retry, uid, order)
            return await after_pay(self, interaction, order, 0, None, kind, job, msg, data, "")
        amount = int(d.get("amount") or 0)
        await interaction.followup.send(
            f"🌀 **ファンパレ代行：{phanpara_mod.menu_label(menu)}**：**{amount:,}円**\n"
            + pay_steps(self.free, amount, "連携情報は暗号化して預かりました（管理者だけが扱います）。入金を確認でき次第、受け付けます。"),
            ephemeral=True, view=PayView(self, order, amount))

    # ---- 🆕 ファンパレ石垢：在庫販売＋毎日生産（くわしくは phanpara.py の StockStore）
    async def phanpara_stock_buy(self, interaction: discord.Interaction):
        """石垢メニュー：在庫一覧（残高＋現在の料金）から選ばせる。在庫0は売り切れ案内。"""
        price = phanpara_mod.price_of("initial")
        if price <= 0:
            return await interaction.response.send_message(
                "🆕 石垢はまだ販売開始前です（料金が設定されていません）。", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        avail = await asyncio.to_thread(self.phanpara_stock.available)
        if not avail:
            return await interaction.followup.send(
                "🆕 **石垢は売り切れです。**毎日補充していますので、補充まで少しお待ちください"
                "（受注生産はしていません）。", ephemeral=True)
        opts = [discord.SelectOption(
                    label=f"廻珠残高 {int(i.get('balance') or 0):,} — {price:,}円",
                    description="入金確認ですぐお渡しします", value=i["id"])
                for i in avail[:25]]
        sel = discord.ui.Select(placeholder="買う石垢を選ぶ（残高）", options=opts)

        async def pick(ia: discord.Interaction):
            await self.phanpara_stock_pick(ia, sel.values[0])
        sel.callback = pick
        v = discord.ui.View(timeout=VIEW_TIMEOUT)
        v.add_item(sel)
        await interaction.followup.send(
            f"🆕 **石垢（廻珠約71,000級・在庫販売）**：在庫 {len(avail)}件・**{price:,}円**\n"
            "買うものを選んでください。入金を確認でき次第、データ連携ID＋パスワードをすぐお渡しします。",
            ephemeral=True, view=v)

    async def phanpara_stock_pick(self, interaction: discord.Interaction, item_id: str):
        """在庫を予約してから既存 /api/phanpara/order で注文を作る（失敗したら予約解除）。"""
        await interaction.response.defer(ephemeral=True, thinking=True)
        uid = interaction.user.id
        if not self.free.unlimited(uid) and not await asyncio.to_thread(self.free.pay_ready):
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        ref = "phanpara" + secrets.token_urlsafe(12)
        item = await asyncio.to_thread(self.phanpara_stock.reserve, item_id, ref, uid)
        if not item:
            return await interaction.followup.send(
                "⚠️ その石垢は、ちょうど他の方に売れたようです。もう一度選び直してください。", ephemeral=True)
        await asyncio.to_thread(self.phanpara_creds.put, ref, uid, "initial",
                                kind="stock_sale", stock_item=item["id"])
        free = self.free.unlimited(uid)   # 管理者（オーナー）はタダ
        s, d, _r = await asyncio.to_thread(
            self.free.shop._call, uid, "post", "/api/phanpara/order",
            {"menu": "initial", "ref": ref, "admin_free": free})
        if s != 200 or not d.get("order"):
            await asyncio.to_thread(self.phanpara_stock.release, ref)   # 注文失敗＝予約解除
            await asyncio.to_thread(self.phanpara_creds.forget, ref)
            return await interaction.followup.send(
                f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        order = str(d["order"])
        if d.get("admin_free"):
            await interaction.followup.send("👑 管理者なので **無料** でお渡しします。", ephemeral=True)
            kind, job, msg, data = await asyncio.to_thread(self.free.retry, uid, order)
            return await after_pay(self, interaction, order, 0, None, kind, job, msg, data, "")
        amount = int(d.get("amount") or 0)
        await interaction.followup.send(
            f"🆕 **石垢（廻珠残高 {int(item.get('balance') or 0):,}）**：**{amount:,}円**\n"
            + pay_steps(self.free, amount,
                        "入金を確認でき次第、データ連携ID＋パスワードを**あなたにだけ**すぐお渡しします。"
                        "30分以内にお支払いください（それを過ぎると在庫に戻ります）。"),
            ephemeral=True, view=PayView(self, order, amount))

    async def phanpara_stock_deliver(self, order_id: str, res: dict, uid: int | None,
                                     interaction=None) -> None:
        """石垢在庫の入金確認：エンジンは回さず、在庫を1回だけ売って本人へ渡す（psp在庫と同等）。"""
        ref = str(res.get("ref") or "")
        cred = await asyncio.to_thread(self.phanpara_creds.get, ref) if ref else None
        if uid is None and cred:
            uid = int(cred.get("uid") or 0) or None
        item = await asyncio.to_thread(self.phanpara_stock.sell, ref)
        first = item is not None
        if item is None:   # もう渡し済み → 本人には見せ直せる（30日保持）
            item = await asyncio.to_thread(self.phanpara_stock.sold_cred, ref)
        if item is None:   # 渡せる在庫が無い（予約切れ後に入金確定し、他に売れた等）。必ず人が対応する
            msg = ("⚠️ お支払いは確認できましたが、選んだ石垢を確保できませんでした。\n"
                   "管理者に知らせました。返金または別の石垢で対応しますので、少しお待ちください"
                   "（「🎫 お問い合わせ」からもご連絡いただけます）。")
            missing = getattr(self, "_phanpara_stock_missing", None)
            if missing is None:
                missing = self._phanpara_stock_missing = set()
            if order_id not in missing:
                missing.add(order_id)
                log_ = [x for x in (self.settings.get("phanpara_stock_missing") or [])
                        if x != order_id] + [order_id]
                self.settings.set("phanpara_stock_missing", log_[-1000:])
                if ref:
                    await asyncio.to_thread(self.phanpara_creds.mark_paid, ref, order_id)
                warn = (f"🚨 **ファンパレ石垢：入金済みなのに渡せる在庫がありません**（注文 `{order_id}`"
                        + (f"・<@{uid}>" if uid else "")
                        + "）。予約が切れたあとに入金が確定し、その垢はもう売れています。"
                          "返金するか、別の石垢を渡してください。")
                if not await self.notify(warn):
                    for o in self.cfg.owners:
                        await self.dm(int(o), warn)
                if interaction is None and uid:
                    await self.dm(uid, msg)
            if interaction is not None:
                await self._reply(interaction, msg, ephemeral=True)
            return
        outcome = {"ok": True, "balance": int(item.get("balance") or 0),
                   "return_transfer_id": item.get("transfer_id") or "",
                   "return_password": item.get("password") or "", "stock_sale": True}
        if first and ref:
            await asyncio.to_thread(self.phanpara_creds.mark_paid, ref, order_id)
            await asyncio.to_thread(self.phanpara_creds.set_outcome, ref, outcome)
            await asyncio.to_thread(records.note_item, "dc:" + order_id,
                                    f"ファンパレ石垢（廻珠残高 {outcome['balance']:,}）")
        text = "✅ お支払いを確認しました。\n\n" + phanpara_mod.account_result_text(outcome)
        rv = await self.optional_review_view(uid, "dc:" + order_id, "phanpara")
        sent = await self.dm(uid, text, rv) if (uid and first) else False
        if interaction is not None:   # その場の本人にはいつでも見せる（受け取り直し）
            await self._reply(interaction,
                              "✅ お支払いを確認しました。データ連携ID＋パスワードを DM でお送りしました。"
                              if sent else text,
                              ephemeral=True, **({"view": rv} if rv else {}))
        if not first:
            return
        if not sent and interaction is None:
            await self.notify("⚠️ ファンパレ石垢：連携情報のDMを送れませんでした"
                              + (f"（<@{uid}>）" if uid else "（相手が分かりません）")
                              + f"。本人が「🔄 自分の状況」から開けば受け取れます"
                                f"（{phanpara_mod.SOLD_KEEP // 86400}日のあいだ）。")
        await self.notify(f"🆕 **ファンパレ石垢が売れました**：廻珠残高 {outcome['balance']:,}"
                          + (f"・<@{uid}>" if uid else ""))
        if uid:
            await self.give_customer_role(uid)
        await self.refresh_panels(("phanpara", "admin_phanpara"))
        await self.phanpara_stock_tick()   # 売れた分を同日上限まで補充する

    async def _phanpara_stock_pause(self, reason: str) -> None:
        stock = getattr(self, "phanpara_stock", None)
        if stock is not None:
            await asyncio.to_thread(stock.set_paused, reason)

    def _phanpara_stock_running(self) -> int:
        """いま走っている石垢生産ジョブ数（同時生産数の判定用）。"""
        n = 0
        for ref in list(getattr(self, "_phanpara_tasks", {}) or {}):
            c = self.phanpara_creds.get(ref)
            if c and c.get("kind") == "stock":
                n += 1
        return n

    async def phanpara_stock_summary_text(self) -> str:
        counts = await asyncio.to_thread(self.phanpara_stock.counts)
        producing = len(await asyncio.to_thread(self.phanpara_creds.pending_stock))
        return phanpara_mod.stock_summary_text(
            counts, producing=producing,
            daily_started=await asyncio.to_thread(self.phanpara_stock.daily_started),
            paused=await asyncio.to_thread(self.phanpara_stock.paused),
            broken=bool(getattr(self.phanpara_stock, "broken", False)))

    async def phanpara_stock_tick(self, now: float | None = None) -> int:
        """毎日生産スケジューラ（watch_loop から）。条件が揃ったときだけ補充を始める。

        PHANPARA_LIVE=1・素材あり・phanpara_initial 料金>0・一時停止でない・
        在庫ファイル正常、の全てが必要。開始数は JST の日付で数える。"""
        from discord_free import phanpara_engine
        cfg = phanpara_mod.stock_config()
        if cfg["daily_target"] <= 0:
            return 0   # 既定は安全オフ
        if not (phanpara_mod.live_on() and phanpara_engine.available()):
            return 0
        if phanpara_mod.price_of("initial") <= 0:
            return 0   # 料金未設定の間は生産しない
        if getattr(self.phanpara_stock, "broken", False):
            return 0
        if await asyncio.to_thread(self.phanpara_stock.paused):
            return 0   # 制限系・手動停止のあとは自動再開しない
        counts = await asyncio.to_thread(self.phanpara_stock.counts)
        producing = len(await asyncio.to_thread(self.phanpara_creds.pending_stock))
        date = phanpara_mod.jst_date(now)
        started_today = await asyncio.to_thread(self.phanpara_stock.daily_started, date)
        n = phanpara_mod.plan_production(
            available=counts["available"], reserved=counts["reserved"],
            producing=producing, running=self._phanpara_stock_running(),
            daily_started=started_today, cfg=cfg)
        started = 0
        for _ in range(n):
            ref = "phanparastock" + secrets.token_urlsafe(10)
            await asyncio.to_thread(self.phanpara_creds.put, ref, 0, "initial",
                                    kind="stock", stock_date=date)
            await asyncio.to_thread(self.phanpara_creds.mark_paid, ref, "")
            await asyncio.to_thread(self.phanpara_stock.note_started, date)
            if self._phanpara_start_task("", ref):
                started += 1
        if started:
            log.warning("free: ファンパレ石垢の生産を %d 件始めました（今日 %d/%d）",
                        started, started_today + started, cfg["daily_target"])
            await self.refresh_panels(("admin_phanpara",))
        return started

    async def phanpara_stock_resume(self) -> str:
        """管理者：生産の一時停止を解いて、補充確認をすぐ回す。"""
        cleared = await asyncio.to_thread(self.phanpara_stock.clear_paused)
        started = await self.phanpara_stock_tick()
        head = "▶️ 石垢生産の一時停止を解きました。" if cleared else "石垢生産は一時停止していません。"
        if started:
            head += f" 補充を {started} 件始めました。"
        return head + "\n" + await self.phanpara_stock_summary_text()

    async def phanpara_stock_check(self) -> str:
        """管理者：いま補充できるか確認して、できる分は始める。"""
        started = await self.phanpara_stock_tick()
        head = f"🔄 補充確認：生産を {started} 件始めました。" if started else "🔄 補充確認：いま始める生産はありません。"
        return head + "\n" + await self.phanpara_stock_summary_text()

    async def phanpara_announce(self, order_id: str, res: dict, uid: int | None, interaction=None) -> None:
        """ファンパレの入金を確認したとき（同期の支払い・あとからの入金の両方から呼ぶ。同じ注文は1回だけ）。"""
        from discord_free import phanpara_engine
        ref = str(res.get("ref") or "")
        menu = str(res.get("menu") or "")
        cred = await asyncio.to_thread(self.phanpara_creds.get, ref) if ref else None
        if (cred or {}).get("kind") == "stock_sale" or (
                menu == "initial" and cred is None and ref
                and getattr(self, "phanpara_stock", None) is not None
                and await asyncio.to_thread(self.phanpara_stock.has_ref, ref)):
            # 石垢在庫の購入：エンジンは回さず在庫を即納品する
            # （既存の支払い済み初期垢注文＝kind=order は従来どおり下の実行へ）
            return await self.phanpara_stock_deliver(order_id, res, uid, interaction)
        outcome = (cred or {}).get("outcome")
        if interaction is not None:   # 本人がその場で開いた：いまの状態を見せる（受付・実行はこのあと続ける）
            if outcome and outcome.get("return_transfer_id"):
                await self._reply(interaction, phanpara_mod.account_result_text(outcome), ephemeral=True)
            elif outcome:
                text = phanpara_mod.done_text(menu, outcome) if outcome.get("ok") else phanpara_mod.failed_text(outcome)
                await self._reply(interaction, text, ephemeral=True)
            else:
                await self._reply(interaction, phanpara_mod.queued_text(menu), ephemeral=True)
        if order_id in self._phanpara_announced:
            return
        self._phanpara_announced.add(order_id)
        log_ = [x for x in (self.settings.get("phanpara_announced") or []) if x != order_id] + [order_id]
        self.settings.set("phanpara_announced", log_[-1000:])
        if ref:
            await asyncio.to_thread(self.phanpara_creds.mark_paid, ref, order_id)
        await asyncio.to_thread(records.note_item, "dc:" + order_id, f"ファンパレ代行（{phanpara_mod.MENUS.get(menu, ('', menu))[1]}）")
        if uid and interaction is None:   # あとから入金が分かった → DM で受付を知らせる
            await self.dm(uid, phanpara_mod.queued_text(menu))
        auto = phanpara_engine.available() and phanpara_mod.live_on()
        extra = "🤖 エンジン有効（PHANPARA_LIVE）：自動で代行します。" if auto else "✋ オーナー作業待ち：手作業で代行してください（自動実行は PHANPARA_LIVE=1 で有効）。"
        extra += f"\n受付番号 `{ref}`"
        who = f"・<@{uid}>" if uid else ""
        await self.notify(f"🌀 **ファンパレ代行の入金**：{phanpara_mod.menu_label(menu)}{who}\n{extra}")
        if cred:
            v = discord.ui.View(timeout=None)
            v.add_item(phanpara_cred_button(ref))
            for o in self.cfg.owners:
                await self.dm(int(o), f"🌀 **ファンパレ代行 作業待ち**：{phanpara_mod.menu_label(menu)}{who}\n{extra}", v)
        if auto and ref and not outcome:
            self._phanpara_start_task(order_id, ref)

    async def phanpara_run_job(self, order_id: str, ref: str) -> None:
        """🌀 ファンパレの実行（PHANPARA_LIVE のとき・入金確認で自動で回す）。進み具合はお客さんに DM。
        ゲームのサーバーと通信するのは phanpara_engine の中だけ（テストでは差し替える）。"""
        from discord_free import phanpara_engine
        try:
            cred = await asyncio.to_thread(self.phanpara_creds.get, ref)
            if not cred or cred.get("outcome"):
                return
            uid = int(cred.get("uid") or 0)
            menu = str(cred.get("menu") or "")
            kind = str(cred.get("kind") or "order")   # order／stock（石垢生産）／stock_sale（在庫購入・実行しない）
            if kind == "stock_sale":
                return   # 在庫販売は phanpara_stock_deliver で渡す。エンジンは回さない
            who = f"・<@{uid}>" if uid else ("・🏭石垢生産" if kind == "stock" else "")
            if menu not in phanpara_mod.MENUS:   # メニューが読めない預かりは勝手に振り替えない
                log.warning("free: phanpara job skipped: unknown menu %r (%s)", menu, ref)
                await self.notify(f"🌀 **ファンパレ代行：メニューが分からない注文があります**（受付 `{ref}`）。預かりを確認してください。")
                return

            last_progress = 0.0   # 進捗DMの間引き（前回から120秒以上空いた時だけ送る）

            async def on_event(kind: str, payload: dict):
                nonlocal last_progress
                if kind == "started" and uid:
                    await self.dm(uid, f"▶️ ファンパレ代行を開始しました（{phanpara_mod.menu_label(menu)}）。終わったらまた連絡します。")
                elif kind == "timeout":
                    await self.notify(f"⏰ **ファンパレ代行：上限時間を超えました**"
                                      f"（{phanpara_mod.menu_label(menu)}{who}・受付番号 `{ref}`）\n"
                                      "協調停止を頼みました。経過は保存済みで、結果は確定させていません。"
                                      "管理パネル「🌀 ファンパレ」→「🌀 ファンパレ作業待ち」から確認・再実行できます。")
                elif kind == "progress" and uid:
                    now = time.monotonic()
                    if now - last_progress >= 120:
                        last_progress = now
                        await self.dm(uid, phanpara_mod.progress_text(menu, payload))

            saved = await asyncio.to_thread(self.phanpara_creds.get_progress, ref)

            def _save_progress(p: dict):   # エンジンのスレッドから呼ばれる（CredStore はスレッド安全）
                self.phanpara_creds.set_progress(ref, p)

            r = await phanpara_engine.run_order(
                ref, menu, str(cred.get("transfer_id") or ""),
                str(cred.get("password") or ""), on_event,
                saved=saved, on_progress_save=_save_progress)
            if r.get("code") == "not_live":   # ゲートで止まった（手作業に回す。結果は入れない）
                return
            if r.get("code") == "already_running":   # 別の実行が走っている（結果は入れない）
                return
            if r.get("code") == "not_ready":   # 素材未配置／チュートリアル初期化の確定待ち（結果は入れない）
                await self.notify(f"🌀 **ファンパレ代行：自動実行は準備待ちです**{who}\n"
                                  f"理由：{str(r.get('error') or '')[:200]}\n"
                                  "作業待ちとして確認してください（手動再実行は管理パネルから）。")
                return
            if r.get("stopped") and r.get("reason") == "manual":
                # 管理者が止めた（失敗で確定させない。自動再開も止めてある）
                if kind == "stock":
                    await self._phanpara_stock_pause("石垢生産を手動で止めたため")
                if uid:
                    await self.dm(uid, "⏹ 代行をいったん止めました。経過は保存済みで、管理者が確認して続きを進めます。")
                await self.notify(f"⏹ **ファンパレ代行：手動で止めました**"
                                  f"（{phanpara_mod.menu_label(menu)}{who}・受付番号 `{ref}`）\n"
                                  "結果は確定させていません。再開は作業待ちの「▶️ 再実行」から。")
                return
            if r.get("ok") and kind == "stock":
                # 石垢生産の完了：サーバー実数残高と返却連携情報を検証してから在庫化する
                balance = r.get("balance")
                min_balance = phanpara_mod.stock_config()["min_balance"]
                outcome = {"ok": True, "balance": balance,
                           "currency_spent": int(r.get("currency_spent") or 0),
                           "return_transfer_id": r.get("return_transfer_id") or "",
                           "return_password": r.get("return_password") or ""}
                if balance is None or int(balance) < min_balance or not outcome["return_transfer_id"] or not outcome["return_password"]:
                    outcome.update(ok=False, code="stock_reject")
                    await asyncio.to_thread(self.phanpara_creds.set_outcome, ref, outcome)
                    await self.notify(
                        f"⚠️ **ファンパレ石垢生産：在庫化しませんでした**（受付 `{ref}`）\n"
                        f"理由：残高 {balance if balance is not None else '不明'}"
                        f"（最低 {min_balance:,}）／連携情報"
                        f"{'あり' if outcome['return_transfer_id'] else 'なし'}。"
                        "連携情報は預かりに残っています（管理者だけが見られます）。")
                    return
                item_id = await asyncio.to_thread(
                    self.phanpara_stock.add, int(balance),
                    outcome["return_transfer_id"], outcome["return_password"])
                if not item_id:
                    outcome.update(ok=False, code="stock_store_failed")
                    await asyncio.to_thread(self.phanpara_creds.set_outcome, ref, outcome)
                    await self._phanpara_stock_pause("在庫ファイルへ保存できなかったため")
                    await self.notify(
                        f"🚨 **ファンパレ石垢生産：在庫へ保存できませんでした**（受付 `{ref}`・残高 {int(balance):,}）\n"
                        "生産を一時停止しました。連携情報は預かりに残っています。")
                    return
                outcome["stock_item"] = item_id
                await asyncio.to_thread(self.phanpara_creds.set_outcome, ref, outcome)
                counts = await asyncio.to_thread(self.phanpara_stock.counts)
                await self.notify(f"📦 **ファンパレ石垢を在庫に追加**：廻珠残高 {int(balance):,}"
                                  f"（在庫 {counts['available']}件）")
                await self.refresh_panels(("phanpara", "admin_phanpara"))
                await self.phanpara_stock_tick()   # 枠が空いていれば次の補充へ
            elif r.get("ok"):
                outcome = {"ok": True, "balance": r.get("balance"),
                           "start_balance": r.get("start_balance"),
                           "level": r.get("level"),
                           "currency_spent": int(r.get("currency_spent") or 0),
                           "return_transfer_id": r.get("return_transfer_id") or "",
                           "return_password": r.get("return_password") or ""}
                await asyncio.to_thread(self.phanpara_creds.set_outcome, ref, outcome)
                sent = True
                if uid:
                    rv = await self.optional_review_view(uid, "dc:" + order_id, "phanpara")
                    await self.dm(uid, phanpara_mod.done_text(menu, outcome), rv)
                    if outcome["return_transfer_id"]:
                        sent = await self.dm(uid, phanpara_mod.account_result_text(outcome))
                await self.notify(f"🌀 **ファンパレ代行が完了**：{phanpara_mod.menu_label(menu)}{who}"
                                  + (f"／廻珠残高 {int(r['balance']):,}" if r.get("balance") is not None else "")
                                  + (f"／AP回復の廻珠消費 {int(r.get('currency_spent') or 0):,}" if r.get("currency_spent") else ""))
                if uid and not sent:
                    await self.notify(f"⚠️ **ファンパレ代行：返却用連携情報のDMを送れませんでした**（{phanpara_mod.menu_label(menu)}{who}）\n"
                                      f"連携情報は預かりに保存済みです。本人が「🔄 自分の状況」から開けば受け取れます（{phanpara_mod.DONE_KEEP // 86400}日のあいだ）。")
                if uid:
                    await self.give_customer_role(uid)
            elif r.get("pending"):
                # 経過保存済み・再開可能（上限時間・途中失敗）。結果は入れず、定期再開に任せる。
                # 理由は Discord 通知だけでなく app.log にも必ず残す
                # （通知が流れたあとでも、止まっている理由をログから追えるように）。
                log.warning("free: phanpara pending (%s・%s・%s) code=%s error=%s",
                            ref, menu, kind, r.get("code") or "",
                            str(r.get("error") or "")[:300])
                if r.get("code") == "version_outdated":
                    # バージョン拒否（HTTP 426）は再試行しても直らない。石垢生産を
                    # 一時停止し、この注文の自動再開も止めて管理者に更新を促す。
                    # 更新＋再起動後は通常の再開経路で続きから回る（確定失敗にしない）。
                    await self._phanpara_stock_pause("バージョン拒否（HTTP 426）のため")
                    state = getattr(self, "_phanpara_resume_state", None)
                    if state is None:
                        state = self._phanpara_resume_state = {}
                    state.setdefault(ref, {"attempts": 0, "last": 0.0,
                                           "notified": False})["paused"] = True
                    await self.notify(
                        "⏸ **ファンパレ：バージョン拒否で生産を一時停止しました**\n"
                        f"理由：{str(r.get('error') or '')[:300]}\n"
                        "アプリ更新への追従（environment_data と鍵の差し替え）が必要です。"
                        "手順は docs/PHANPARA_VERSION_UPDATE.md。更新後に再起動すれば、"
                        "止まっている分は経過保存から再開します。")
                    return
                # 回路遮断：同一理由の pending が続くものは、再開しても同じ壁で
                # 止まるだけ（夢幻廻楼の状態未作成で生産20件が繰り返した実例）。
                # 上限回数（PHANPARA_RESUME_MAX_ATTEMPTS）まで回さず早めに止めて
                # 管理者判断に回す。止めた分は paused=True で定期再開から外れ、
                # 手動再実行（phanpara_manual_run が状態をリセット）で再開できる。
                # 時間上限・手動停止（stopped）は進んでいる分なので数えない。
                if not r.get("stopped"):
                    state = getattr(self, "_phanpara_resume_state", None)
                    if state is None:
                        state = self._phanpara_resume_state = {}
                    st = state.setdefault(ref, {"attempts": 0, "last": 0.0,
                                                "notified": False})
                    error = str(r.get("error") or "")
                    if st.get("last_error") == error:
                        st["same_error"] = int(st.get("same_error") or 0) + 1
                    else:
                        st["last_error"] = error
                        st["same_error"] = 1
                    limit = int(getattr(self, "PHANPARA_PENDING_SAME_ERROR_MAX", 3))
                    if st["same_error"] >= limit:
                        st["paused"] = True
                        log.warning(
                            "free: phanpara 同一理由の pending が %d 回続いたため"
                            "自動再開を止めました (%s): %s",
                            st["same_error"], ref, error[:300])
                        await self.notify(
                            f"⏸ **ファンパレ代行：同じ理由で{st['same_error']}回止まったため"
                            f"自動再開を止めました**（{phanpara_mod.menu_label(menu)}{who}"
                            f"・受付番号 `{ref}`）\n"
                            f"理由：{error[:200]}\n"
                            "経過は保存済みで、結果は確定させていません。"
                            "直したあとは管理パネル「🌀 ファンパレ」→"
                            "「🌀 ファンパレ作業待ち」から手動で再実行できます。")
                        return
                if uid:
                    await self.dm(uid, "🔄 代行を続けています。経過は保存済みで、終わったらまた連絡します。")
                await self.notify(f"🌀 **ファンパレ代行は継続中**：{phanpara_mod.menu_label(menu)}{who}\n"
                                  f"理由：{str(r.get('error') or '')[:200]}\n定期的に自動で再開します。")
                return
            else:
                # 制限系・連携確認失敗など、自動再開しない失敗。返却用連携情報があれば一緒に渡す
                if r.get("code") == "restriction":
                    # 制限系が出たら石垢生産も一時停止し、自動再開しない（管理者再開のみ）
                    await self._phanpara_stock_pause("制限系の応答が出たため")
                    await self.notify("⏸ **ファンパレ石垢生産を一時停止しました**"
                                      "（制限系の応答）。再開は管理パネル"
                                      "「🌀 ファンパレ」→「▶️ 石垢生産を再開」から。")
                outcome = {"ok": False, "error": str(r.get("error") or ""),
                           "code": r.get("code") or "",
                           "balance": r.get("balance"),
                           "currency_spent": int(r.get("currency_spent") or 0),
                           "return_transfer_id": r.get("return_transfer_id") or "",
                           "return_password": r.get("return_password") or ""}
                await asyncio.to_thread(self.phanpara_creds.set_outcome, ref, outcome)
                if uid:
                    await self.dm(uid, phanpara_mod.failed_text(outcome))
                    if outcome["return_transfer_id"]:
                        await self.dm(uid, phanpara_mod.account_result_text(outcome))
                await self.notify(f"⚠️ **ファンパレ代行に失敗**：{phanpara_mod.menu_label(menu)}{who}\n"
                                  f"理由：{str(r.get('error') or '')[:200]}")
        except Exception:  # noqa: BLE001  エンジンの失敗でお店は落とさない
            log.exception("free: phanpara job failed (%s)", ref)
        finally:
            self._phanpara_tasks.pop(ref, None)

    # ---- 👹 ボク殺3代行（くわしくは boku.py。受付・支払い・引き継ぎ情報の預かり・ボット側実行）
    def boku_pending_review(self, uid: int) -> tuple[str, str] | None:
        """ボク殺3の「2回目以降ゲート」：いちばん新しい完了済みボク殺注文の感想がまだなら (key, 要約)。
        ボク殺3は代行しても引き継ぎコードが変わらない（パスワード＝backup_key 先頭8文字・同じ鍵で再登録）ため、
        既存垢に結果ゲートは付けず、前回の感想が無いと次の注文を受け付けない形にする（オーナーの設計指示）。
        管理者・REVIEW_GATE_DAYS より前の注文は対象外。全体ゲート（pending_review）は /run 型専用なので混ぜない。"""
        if self.free.unlimited(uid):
            return None
        since = time.time() - REVIEW_GATE_DAYS * 86400
        for r in self.free.recent_orders(uid, 20):
            if r.get("product") != "boku":
                continue
            if r.get("state") != "done":
                continue   # いちばん新しい完了済みの1件だけを見る
            if float(r.get("created") or 0) < since:
                return None
            key = "dc:" + r["order"]
            return None if self.reviewed(key) else (key, str(r.get("summary") or ""))
        return None

    async def boku_begin(self, interaction: discord.Interaction):
        """パネルの「🎮 注文する」：ブロック確認→2回目ゲート→メニュー選択。"""
        uid = interaction.user.id
        if self.is_blocked(uid):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        pend = await asyncio.to_thread(self.boku_pending_review, uid)
        if pend:
            key, summary = pend
            v = discord.ui.View(timeout=None)
            v.add_item(review_button(key, "boku", label="⭐ 前回の感想を書く"))
            return await interaction.response.send_message(
                f"⭐ **前回のボク殺3のご注文の感想がまだです**（{summary[:50]}）\n"
                "ボク殺3は、代行してもID・パスワードが変わらないため、結果ではなく次のご利用のときに確認しています。\n"
                "感想を書いていただくと、次のご注文に進めます（星1〜5・20文字以上）。\n"
                "書き終わったら、もう一度「🎮 注文する」を押してください。", view=v, ephemeral=True)
        await interaction.response.send_message("👹 **ボク殺3代行** のメニューを選んでください（複数選べます）。\n"
                                                "-# メニューの値段は1件分です。合計は確認の画面で出ます。",
                                                view=BokuMenuView(), ephemeral=True)

    async def boku_kind(self, interaction: discord.Interaction, menus: list):
        """メニューを選んだあと：アカウントの種類を選ぶ。"""
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        picked = [m for m in boku_mod.MENU_ORDER if m in menus]
        if not picked:
            return await interaction.response.send_message("メニューを選んでください。", ephemeral=True)
        await interaction.response.send_message(
            f"👹 **{boku_mod.menus_label(picked)}**\nアカウントの種類を選んでください。\n"
            "・🔑 既存アカウント：ゲーム内の「データバックアップ」のID・パスワードを預けて代行します\n"
            + ("・🆕 新規アカウント：新しいアカウントを作って、メニューを適用した状態でお渡しします" if boku_mod.NEW_OPEN
               else "・🆕 新規アカウント：いまは調整中のためお休みしています"),
            view=BokuKindView(self, picked), ephemeral=True)

    async def boku_create(self, interaction: discord.Interaction, menus: list, kind: str, user_id: str, password: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        err = boku_mod.check_order(menus, kind, user_id, password)
        if err:
            return await interaction.followup.send(f"⚠️ {err}", ephemeral=True)
        uid = interaction.user.id
        if not self.free.unlimited(uid) and not await asyncio.to_thread(self.free.pay_ready):   # 管理者タダは受付オフでも通す
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        ref = "boku" + secrets.token_urlsafe(12)
        await asyncio.to_thread(self.boku_creds.put, ref, uid, kind, menus, user_id, password)
        free = self.free.unlimited(uid)   # 管理者（オーナー）はタダ
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/boku/order",
                                           {"menus": list(menus), "kind": kind, "ref": ref, "admin_free": free, **_extra(self, interaction)})
        if s != 200 or not d.get("order"):
            await asyncio.to_thread(self.boku_creds.forget, ref)
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        order = str(d["order"])
        if d.get("admin_free"):   # 管理者タダ：支払いを飛ばして、入金時と同じ受け渡しをその場で走らせる
            await interaction.followup.send("👑 管理者なので **無料** で受け付けます。", ephemeral=True)
            kind2, job, msg, data = await asyncio.to_thread(self.free.retry, uid, order)
            return await after_pay(self, interaction, order, 0, None, kind2, job, msg, data, "")
        amount = int(d.get("amount") or 0)
        await interaction.followup.send(
            f"👹 **ボク殺3代行：{boku_mod.menus_label(menus)}（{boku_mod.KIND_LABELS[kind]}）**：**{amount:,}円**\n"
            + pay_steps(self.free, amount, "引き継ぎ情報は暗号化して預かりました（管理者だけが扱います）。入金を確認でき次第、受け付けます。", order=order),
            ephemeral=True, view=PayView(self, order, amount))

    async def boku_deliver(self, order_id: str, res: dict, uid: int | None, interaction=None) -> None:
        """ボク殺3の入金を確認したとき（同期の支払い・あとからの入金・状況の見直しの各経路から呼ぶ）。"""
        ref = str(res.get("ref") or "")
        kind = str(res.get("kind") or "existing")
        menus = list(res.get("menus") or [])
        cred = await asyncio.to_thread(self.boku_creds.get, ref) if ref else None
        outcome = (cred or {}).get("outcome")
        if interaction is not None:   # 本人がその場で開いた：いまの状態を見せる（知らせはしない）
            if kind == "new" and outcome and outcome.get("ok"):
                head, v = await self.result_view(interaction.user.id, "dc:" + order_id, "boku",
                                                  boku_mod.new_secret_text(outcome))
                return await self._reply(interaction, head, ephemeral=True, view=v)
            if outcome:
                text = (boku_mod.existing_done_text(menus) if outcome.get("ok")
                        else boku_mod.existing_failed_text(str(outcome.get("status") or "")) if kind == "existing"
                        else boku_mod.new_failed_text())
                return await self._reply(interaction, text, ephemeral=True)
            rv = await self.optional_review_view(interaction.user.id, "dc:" + order_id, "boku") if kind == "existing" else None
            return await self._reply(interaction, boku_mod.queued_text(kind, menus), ephemeral=True,
                                     **({"view": rv} if rv else {}))
        auto = boku_mod.engine_on()
        if order_id not in self._boku_announced:   # 受付の知らせは1回だけ（announced は知らせの二重防止専用）
            self._boku_announced.add(order_id)
            log_ = [x for x in (self.settings.get("boku_announced") or []) if x != order_id] + [order_id]
            self.settings.set("boku_announced", log_[-1000:])
            if ref:
                await asyncio.to_thread(self.boku_creds.mark_paid, ref, order_id)
            await asyncio.to_thread(records.note_item, "dc:" + order_id,
                                    f"ボク殺3代行（{boku_mod.menus_short(menus)}・{boku_mod.KIND_LABELS.get(kind, '')}）")
            if uid:   # あとから入金が分かった → DM で受付を知らせる
                await self.dm(uid, boku_mod.queued_text(kind, menus))
            extra = "🤖 エンジン有効：自動で代行します。" if auto else "✋ オーナー作業待ち：手作業で代行してください。"
            who = f"・<@{uid}>" if uid else ""
            await self.notify(f"👹 **ボク殺3代行の入金**：{boku_mod.menus_label(menus)}（{boku_mod.KIND_LABELS.get(kind, '')}）{who}\n{extra}")
            if cred:
                v = boku_owner_view(self, ref, cred)
                for o in self.cfg.owners:
                    await self.dm(int(o), f"👹 **ボク殺3代行 作業待ち**：{boku_mod.menus_label(menus)}（{boku_mod.KIND_LABELS.get(kind, '')}）{who}\n{extra}",
                                  v)
        # 自動実行の開始は announced と切り離す：受付済みでも、結果（outcome）が無く実行タスクが
        # 残っていない注文は（再）開始する。再起動でタスクが消えた注文が、見直し経路
        # （on_order_change の paid_new 等）で再び呼ばれても二度と始まらない事故の対策。
        # outcome がある注文と、実行中の注文は絶対に二重に回さない。
        if auto and ref and not outcome and ref not in self._boku_tasks:
            self._boku_tasks[ref] = asyncio.create_task(self.boku_run_job(order_id, ref))

    async def boku_run_job(self, order_id: str, ref: str) -> None:
        """👹 ボク殺3の実行（エンジン有効のとき・入金確認で自動で回す）。進み具合はお客さんに DM。
        ゲームのサーバーと通信するのは boku_engine の中だけ（テストでは差し替える）。"""
        from discord_free import boku_engine
        try:
            cred = await asyncio.to_thread(self.boku_creds.get, ref)
            if not cred or cred.get("outcome"):
                return
            uid = int(cred.get("uid") or 0)
            kind = str(cred.get("kind") or "existing")
            menus = list(cred.get("menus") or [])
            who = f"・<@{uid}>" if uid else ""
            if kind == "new":
                r = await asyncio.to_thread(boku_engine.run_new_job, menus)
                if r.get("ok"):
                    outcome = {"ok": True, "user_id": int(r["user_id"]), "password": str(r["password"])}
                    await asyncio.to_thread(self.boku_creds.set_outcome, ref, outcome)
                    if uid:
                        head, v = await self.result_view(uid, "dc:" + order_id, "boku", boku_mod.new_secret_text(outcome))
                        await self.dm(uid, head, v)
                    await self.notify(f"👹 **ボク殺3 新規作成が完了**：{boku_mod.menus_label(menus)}{who}")
                else:
                    await asyncio.to_thread(self.boku_creds.set_outcome, ref,
                                              {"ok": False, "status": str(r.get("status") or ""), "detail": str(r.get("detail") or "")})
                    if uid:
                        await self.dm(uid, boku_mod.new_failed_text())
                    await self.notify(f"⚠️ **ボク殺3 新規作成に失敗**：{boku_mod.menus_label(menus)}{who}\n理由：{str(r.get('detail') or '')[:200]}")
                return
            r = await asyncio.to_thread(boku_engine.run_existing_job,
                                        int(cred.get("user_id") or 0), str(cred.get("password") or ""), menus)
            status = str(r.get("status") or "")
            if status == boku_engine.STATUS_DONE:
                await asyncio.to_thread(self.boku_creds.set_outcome, ref, {"ok": True, "status": status})
                if uid:
                    rv = await self.optional_review_view(uid, "dc:" + order_id, "boku")
                    await self.dm(uid, boku_mod.existing_done_text(menus), rv)
                await self.notify(f"👹 **ボク殺3代行が完了**：{boku_mod.menus_label(menus)}{who}")
            else:
                await asyncio.to_thread(self.boku_creds.set_outcome, ref,
                                        {"ok": False, "status": status, "detail": str(r.get("detail") or "")})
                if uid:
                    await self.dm(uid, boku_mod.existing_failed_text(status))
                await self.notify(f"⚠️ **ボク殺3代行に失敗**：{boku_mod.menus_label(menus)}{who}"
                                  f"\n状態：{status}／{str(r.get('detail') or '')[:200]}")
        except Exception:  # noqa: BLE001  エンジンの失敗でお店は落とさない
            log.exception("free: boku job failed (%s)", ref)
        finally:
            self._boku_tasks.pop(ref, None)

    async def boku_manual_done(self, interaction: discord.Interaction, ref: str) -> None:
        """手作業で代行した既存アカウントを「完了」にする（管理者だけ・お客さんへ完了DM＋感想ボタン）。"""
        cred = await asyncio.to_thread(self.boku_creds.get, ref)
        if not cred or cred.get("outcome"):
            return await interaction.response.send_message("すでに結果が入っています。", ephemeral=True)
        await asyncio.to_thread(self.boku_creds.set_outcome, ref, {"ok": True, "status": "done", "manual": True})
        uid = int(cred.get("uid") or 0)
        order = str(cred.get("order") or "")
        if uid and order:
            rv = await self.optional_review_view(uid, "dc:" + order, "boku")
            await self.dm(uid, boku_mod.existing_done_text(list(cred.get("menus") or [])), rv)
        await interaction.response.send_message("✅ 完了にしました（お客さんへDMしました）。", ephemeral=True)
        await self.notify(f"👹 **ボク殺3代行が完了（手作業）**：{boku_mod.menus_label(cred.get('menus') or [])}"
                          + (f"・<@{uid}>" if uid else ""))

    async def boku_register_result(self, interaction: discord.Interaction, ref: str, user_id: str, password: str) -> None:
        """手作業で作った新規アカウントのID・パスワードを登録する（管理者だけ）。お客さんへは感想ゲート経由で渡る。"""
        cred = await asyncio.to_thread(self.boku_creds.get, ref)
        if not cred or cred.get("outcome"):
            return await interaction.response.send_message("その受付は見つからないか、すでに結果が入っています。", ephemeral=True)
        outcome = {"ok": True, "user_id": int(user_id), "password": password, "manual": True}
        await asyncio.to_thread(self.boku_creds.set_outcome, ref, outcome)
        uid = int(cred.get("uid") or 0)
        order = str(cred.get("order") or "")
        if uid and order:
            head, v = await self.result_view(uid, "dc:" + order, "boku", boku_mod.new_secret_text(outcome))
            await self.dm(uid, head, v)
        await interaction.response.send_message("✅ 結果を登録しました（お客さんへ、感想を書くと見られる形でDMしました）。", ephemeral=True)
        await self.notify(f"👹 **ボク殺3 新規作成が完了（手作業）**：{boku_mod.menus_label(cred.get('menus') or [])}"
                          + (f"・<@{uid}>" if uid else ""))

    async def boku_tidy(self) -> None:
        """起動時：払われなかった注文の引き継ぎ情報と、渡し終わって古い結果を消す（預かりっぱなしにしない）。
        あわせて、支払い済み・結果なしの注文は実行を再開する（psp2_tidy と同じ考え方）。
        入金の見張り（watch）は起動直後の1回目では出来事を出さないため、再起動前に
        入金済みだった注文は boku_deliver が二度と呼ばれず、実行タスクが消えたまま
        止まってしまう。再起動で中断された分をここで拾い直す。"""
        n = await asyncio.to_thread(self.boku_creds.purge_unpaid)
        n += await asyncio.to_thread(self.boku_creds.purge_done)
        if n:
            log.warning("free: ボク殺3の預かりを %d 件片づけました", n)
        if not boku_mod.engine_on():
            return   # 自動実行が無効な間は、オーナー作業待ちとして置く（勝手に再開しない）
        try:
            resumable = await asyncio.to_thread(self.boku_creds.resumable)
        except Exception:  # noqa: BLE001
            log.exception("free: boku resumable の取得に失敗")
            return
        for ref, cred in resumable:
            if ref in self._boku_tasks:
                continue
            why = await asyncio.to_thread(self._boku_resume_block, cred)
            if why:   # 再開しない（オーナーが手で片づける）。理由はログにだけ
                log.warning("free: ボク殺3の再開を見送りました（ref %s・%s）", ref, why)
                continue
            self._boku_tasks[ref] = asyncio.create_task(self.boku_run_job(str(cred.get("order") or ""), ref))
            log.warning("free: ボク殺3の代行を再開しました（ref %s）", ref)

    def _boku_resume_block(self, cred: dict) -> str:
        """起動時の再開をしてはいけない理由（空なら再開してよい）。2026-12-09 Claude のレビューで追加：
        ・新規作成は受付を止めている間（boku.NEW_OPEN=False）は回さない（初期状態の垢を渡した原因がまだ確かめられていない）
        ・注文が見つからない・支払い済みでない（取り消し等）・返金のメモがある注文は回さない"""
        if str(cred.get("kind") or "") == "new" and not boku_mod.NEW_OPEN:
            return "新規作成は受付停止中"
        oid = str(cred.get("order") or "")
        o = self.free.order(oid) if oid else None
        if not o:
            return "注文が見つからない"
        if o.get("state") not in ("paid", "starting", "started"):
            return f"注文の状態が {o.get('state')}"
        try:
            import admin_ops
            note = admin_ops.note_of(oid) or {}
            if int(note.get("refund") or 0) > 0:
                return "返金済み"
        except Exception:  # noqa: BLE001  メモが読めなくても、ほかの条件で判断する
            pass
        return ""

    # ---- 📣 相互宣伝・有料宣伝（くわしくは promo.py）
    PROMO_PENDING_MAX = 2   # 1人が同時に出せる「確認待ち」の申し込みの数（いたずらの連投よけ）

    def _panel_channel(self, kind: str):
        for ch_id, _m, k in self.panels.all():
            if k == kind:
                ch = self.get_channel(int(ch_id))
                if ch is not None:
                    return ch
        return None

    async def _promo_to_owners(self, a: dict, yen: int | None = None) -> None:
        """申し込みをオーナーに DM（✅ 掲載する／❌ 見送る のボタン付き）。通知チャンネルには来たことだけ。"""
        for o in self.cfg.owners:
            await self.dm(int(o), promo.review_text(a, yen), promo.review_view(a["id"]))
        kind = "💰 有料宣伝（入金済み）" if a.get("kind") == "paid" else "🤝 相互宣伝"
        await self.notify(f"📣 **{kind}の申し込み**：{str(a.get('server'))[:60]}（{promo.who(a)}）— 確認は DM のボタンから")

    async def promo_apply(self, interaction: discord.Interaction, kind: str, server: str, invite_url: str, text: str,
                          members: str = "") -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        uid = interaction.user.id
        if self.is_blocked(uid):
            return await interaction.followup.send(BLOCKED_MSG, ephemeral=True)
        err = promo.check_fields(server, invite_url, text, members)
        if err:
            return await interaction.followup.send(f"⚠️ {err}", ephemeral=True)
        if sum(1 for a in self.promos.pending() if a["uid"] == uid) >= self.PROMO_PENDING_MAX:
            return await interaction.followup.send("⚠️ 確認待ちの申し込みがあります。結果をお知らせするまでお待ちください。", ephemeral=True)
        if kind == "paid" and await asyncio.to_thread(self.promos.unpaid_count, uid) >= self.PROMO_PENDING_MAX:
            return await interaction.followup.send("⚠️ お支払い前の有料宣伝の申し込みがたまっています。先にお支払いを済ませてください。", ephemeral=True)
        if kind == "mutual":
            pid = await asyncio.to_thread(self.promos.add, "mutual", uid, server, invite_url, text, members,
                                          interaction.user.display_name, getattr(interaction.user, "name", ""))
            await self._promo_to_owners(self.promos.get(pid))
            return await interaction.followup.send(
                "✅ **相互宣伝のお申し込みを受け付けました！**\n管理者が確認して、結果を DM でお知らせします（掲載されたら、お返しの宣伝文もお送りします）。",
                ephemeral=True)
        if not await asyncio.to_thread(self.free.pay_ready):
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        pid = await asyncio.to_thread(self.promos.add, "paid", uid, server, invite_url, text, members,
                                      interaction.user.display_name, getattr(interaction.user, "name", ""))
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/promo/order",
                                           {"ref": pid, "price": promo.price(self.settings)})
        if s != 200 or not d.get("order"):
            await asyncio.to_thread(self.promos.update, pid, state="rejected")   # 注文が作れなかった申し込みは残さない
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        order, amount = str(d["order"]), int(d.get("amount") or 0)
        await asyncio.to_thread(self.promos.update, pid, order=order)
        await interaction.followup.send(
            f"💰 **有料宣伝：{server[:60]}**：**{amount:,}円**\n"
            + pay_steps(self.free, amount, "入金を確認したら、管理者が内容を確認して掲載します（結果は DM でお知らせします）。"),
            ephemeral=True, view=PayView(self, order, amount))

    async def promo_paid(self, order_id: str, res: dict, uid: int | None, interaction=None) -> None:
        """有料宣伝の入金を確認したとき（その場の支払い・あとからの入金の両方から。同じ申し込みは1回だけ）。"""
        pid = str(res.get("ref") or "")
        a = await asyncio.to_thread(self.promos.take, pid, "unpaid", "pending")
        msg = "✅ お支払いを確認しました。管理者が内容を確認して掲載します（結果は DM でお知らせします）。"
        if a is None:   # もう知らせた（二重）・見つからない
            if interaction is not None:
                await self._reply(interaction, msg, ephemeral=True)
            return
        o = await asyncio.to_thread(self.free.order, order_id)
        yen = int((o or {}).get("amount") or 0)
        await asyncio.to_thread(self.promos.update, pid, order=order_id, paid=yen)
        await self._promo_to_owners(a, yen or None)
        if interaction is not None:
            await self._reply(interaction, msg, ephemeral=True)
        elif uid:
            await self.dm(uid, msg)

    async def _our_invite(self) -> str:
        """お返しの宣伝に入れる、このサーバーの招待リンク（期限なし）。1回作ったら覚えて使い回す。"""
        url = str(self.settings.get("promo_invite") or "")
        if url:
            return url
        ch = self._panel_channel("promo_mutual") or self._panel_channel("verify")
        if ch is not None:
            try:
                inv = await ch.create_invite(max_age=0, max_uses=0, unique=False, reason="TN SHOP: 相互宣伝のお返し用")
                self.settings.set("promo_invite", inv.url)
                return inv.url
            except discord.HTTPException:
                log.exception("free: promo invite failed")
        return "（招待リンクは管理者にお問い合わせください）"

    async def promo_review(self, interaction: discord.Interaction, act: str, pid: str) -> None:
        if interaction.user.id not in self.cfg.owners:
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        a = await asyncio.to_thread(self.promos.get, pid)
        if a is None:
            return await interaction.followup.send("この申し込みは見つかりません（古いものは消えます）。", ephemeral=True)
        if a.get("state") != "pending":
            return await interaction.followup.send(f"この申し込みは処理済みです（{a.get('state')}）。", ephemeral=True)
        paid, server = a.get("kind") == "paid", str(a.get("server") or "")[:60]
        if act == "ng":
            if await asyncio.to_thread(self.promos.take, pid, "pending", "rejected") is None:
                return await interaction.followup.send("この申し込みは処理済みです。", ephemeral=True)
            await self.dm(a["uid"], f"🙇 有料宣伝（{server}）は、内容を確認した結果、掲載を見送りました。\n"
                                    "返金については「📩 宣伝のお問い合わせ」からご連絡ください。" if paid else
                          f"🙇 相互宣伝のお申し込み（{server}）は、今回は見送りとなりました。")
            await self._promo_close_review(interaction, f"❌ 見送り：{server}")
            return await interaction.followup.send(f"❌ 見送りました：{server}（本人に DM しました）"
                                                   + ("\n返金はチケットで対応してください。" if paid else ""), ephemeral=True)
        ch = self._panel_channel("promo_paid" if paid else "promo_mutual")
        if ch is None:
            return await interaction.followup.send("⚠️ 掲載先のチャンネルがありません。先に「📣 相互宣伝のカテゴリとパネルを用意」をしてください。",
                                                   ephemeral=True)
        if await asyncio.to_thread(self.promos.take, pid, "pending", "approved") is None:
            return await interaction.followup.send("この申し込みは処理済みです。", ephemeral=True)
        try:
            m = await ch.send(promo.ad_content(a), embed=promo.ad_embed(a), view=promo.ad_view(a),
                              allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.exception("free: promo post failed")
            await asyncio.to_thread(self.promos.update, pid, state="pending")   # 載せられなかった → もう一度押せるように戻す
            return await interaction.followup.send("⚠️ 掲載できませんでした（ボットの権限を確認してください）。", ephemeral=True)
        await asyncio.to_thread(self.promos.update, pid, posted=m.jump_url)
        if paid:
            await self.dm(a["uid"], f"🎉 有料宣伝（{server}）を掲載しました！\n{m.jump_url}\nご利用ありがとうございました。")
        else:
            await self.dm(a["uid"], f"🎉 相互宣伝（{server}）を掲載しました！\n{m.jump_url}\n"
                                    "お返しに、あなたのサーバーで下の宣伝文を貼ってください 🙏\n\n" + promo.our_ad(await self._our_invite()))
        await self._promo_close_review(interaction, f"✅ 掲載済み：{server}")
        await interaction.followup.send(f"✅ 掲載しました → {m.jump_url}（本人に DM しました）", ephemeral=True)

    @staticmethod
    async def _promo_close_review(interaction: discord.Interaction, label: str) -> None:
        """確認の DM のボタンを消して、結果を書き足す（2回押せないように）。"""
        try:
            if interaction.message is not None:
                await interaction.message.edit(content=(interaction.message.content or "")[:1800] + f"\n**→ {label}**", view=None)
        except discord.HTTPException:
            pass

    async def promo_install(self, guild) -> str:
        """📣 相互宣伝のカテゴリと3つのチャンネルを用意して、パネルを置く（もうあれば、それを使う＝何度押しても同じ）。"""
        ids = dict(self.settings.get("promo_channels") or {})
        cat = guild.get_channel(int(ids.get("category") or 0)) or discord.utils.get(guild.categories, name=promo.CATEGORY_NAME)
        made = []
        if cat is None:
            cat = await guild.create_category(promo.CATEGORY_NAME, reason="TN SHOP: 相互宣伝")
            made.append(promo.CATEGORY_NAME)
            after = next((c for c in guild.categories if "そのほかの商品" in c.name), None)
            if after is not None:
                try:
                    await cat.edit(position=after.position + 1, reason="TN SHOP: 相互宣伝の並び")
                except discord.HTTPException:
                    log.exception("free: promo category position failed")
        ids["category"] = cat.id
        for kind, name in promo.CHANNELS:
            ch = guild.get_channel(int(ids.get(kind) or 0))
            if ch is None:
                ch = await guild.create_text_channel(name, category=cat, reason="TN SHOP: 相互宣伝")
                made.append(name)
            ids[kind] = ch.id
            self.settings.set("promo_channels", ids)
            await self._place(ch, kind)
        return ("📣 相互宣伝のカテゴリを用意しました" + (f"（新しく作ったもの：{'・'.join(made)}）" if made else "（もうあったので、パネルを最新にしました）")
                + "\n" + "\n".join(f"・<#{ids[k]}>" for k, _n in promo.CHANNELS))

    # ---- 💬 コミュニティ（雑談・自己紹介・売りたいもの・スクショ。くわしくは community.py）
    def open_channel_ids(self) -> set[int]:
        """書き込めるチャンネル（お店の「公開チャンネルは書き込み禁止」の例外）。"""
        return {int(x) for x in (self.settings.get("open_channels") or [])}

    @staticmethod
    async def _open_channel(ch) -> None:
        """@everyone に、書き込み・画像・リアクションを許す（ほかの設定はそのまま）。"""
        role = ch.guild.default_role
        ow = ch.overwrites_for(role)
        ow.update(send_messages=True, attach_files=True, embed_links=True, add_reactions=True, read_message_history=True,
                  send_messages_in_threads=True)
        await ch.set_permissions(role, overwrite=ow, reason="TN SHOP: 雑談などは書き込みOK")

    async def community_install(self, guild) -> str:
        """💬 コミュニティのカテゴリと4つのチャンネルを用意する（もうあれば、それを使う＝何度やっても同じ）。"""
        ids = dict(self.settings.get("community_channels") or {})
        cat = (guild.get_channel(int(ids.get("category") or 0))
               or discord.utils.get(guild.categories, name=community.CATEGORY_NAME))
        made = []
        if cat is None:
            cat = await guild.create_category(community.CATEGORY_NAME, reason="TN SHOP: コミュニティ")
            made.append(community.CATEGORY_NAME)
            after = (next((c for c in guild.categories if "相互宣伝" in c.name), None)
                     or next((c for c in guild.categories if "そのほかの商品" in c.name), None))
            if after is not None:
                try:
                    await cat.edit(position=after.position + 1, reason="TN SHOP: コミュニティの並び")
                except discord.HTTPException:
                    log.exception("free: community category position failed")
        ids["category"] = cat.id
        self.settings.set("community_channels", ids)
        for kind, name, writable, slow, topic in community.CHANNELS:
            ch = guild.get_channel(int(ids.get(kind) or 0))
            if ch is None:
                if writable:
                    self._open_names.add(name)   # 作った瞬間の「自動で書き込み禁止」をかけない
                ch = await guild.create_text_channel(name, category=cat, topic=topic, slowmode_delay=slow,
                                                     reason="TN SHOP: コミュニティ")
                made.append(name)
            ids[kind] = ch.id
            self.settings.set("community_channels", ids)
            if writable:
                self.settings.set("open_channels", sorted(self.open_channel_ids() | {ch.id}))
                self._open_names.discard(name)
                await self._open_channel(ch)
                if not ids.get(kind + "_rules"):   # ルールの案内は最初の1回だけ置いてピン留め
                    m = await ch.send(community.rules_text(kind), allowed_mentions=discord.AllowedMentions.none())
                    try:
                        await m.pin(reason="TN SHOP: ルールの案内")
                    except discord.HTTPException:
                        pass
                    ids[kind + "_rules"] = m.id
                    self.settings.set("community_channels", ids)
            else:
                await self._place(ch, kind)
        return ("💬 コミュニティを用意しました" + (f"（新しく作ったもの：{'・'.join(made)}）" if made else "（もうあったので、パネルを最新にしました）")
                + "\n" + "\n".join(f"・<#{ids[k]}>" for k, *_r in community.CHANNELS))

    INTRO_COOLDOWN = 60   # 自己紹介を書き直せる間隔（秒。連投で未読を出し続けない）

    async def community_intro(self, interaction: discord.Interaction, name: str, games: str, word: str) -> None:
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        last = self._intro_cooldown.get(interaction.user.id, 0.0)
        if time.time() - last < self.INTRO_COOLDOWN:
            return await interaction.followup.send("⚠️ 少し時間をおいてから書き直してください。", ephemeral=True)
        ch = self._panel_channel("intro")
        if ch is None:
            return await interaction.followup.send("自己紹介のチャンネルが見つかりません。管理者にお知らせください。", ephemeral=True)
        if any(community.has_link(x) for x in (name, games, word)):
            return await interaction.followup.send("⚠️ 自己紹介にリンクは書けません。宣伝は「📣 相互宣伝」からどうぞ。", ephemeral=True)
        uid = interaction.user.id
        old = await asyncio.to_thread(self.community.intro, uid)
        if old:   # 1人1つ：前の自己紹介を消して入れ替える
            try:
                await ch.get_partial_message(int(old["msg"])).delete()
            except discord.HTTPException:
                pass
        m = await ch.send(community.intro_content(uid), embed=community.intro_embed(interaction.user, name, games, word),
                          view=community.profile_view(uid), allowed_mentions=discord.AllowedMentions.none())
        await asyncio.to_thread(self.community.set_intro, uid, ch.id, m.id)
        self._intro_cooldown[uid] = time.time()
        await interaction.followup.send(f"✅ 自己紹介を載せました！ → {m.jump_url}", ephemeral=True)

    async def market_post(self, interaction: discord.Interaction, title: str, price: str, desc: str, contact: str,
                          kind: str = "sell") -> None:
        """kind：sell＝🛍️ 売りたいもの／buy＝🔎 買いたいもの（作りは同じ。載せるチャンネルと上限の数え方が別）。"""
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        buy = kind == "buy"
        ch = self._panel_channel("wanted" if buy else "market")
        if ch is None:
            return await interaction.followup.send("載せるチャンネルが見つかりません。管理者にお知らせください。", ephemeral=True)
        uid = interaction.user.id
        err = (community.check_listing(title, price, desc, contact)
               or await asyncio.to_thread(self.community.can_list, uid, None, "buy" if buy else "sell"))
        if err:
            return await interaction.followup.send(f"⚠️ {err.replace('出品', '募集') if buy else err}", ephemeral=True)
        item = await asyncio.to_thread(self.community.add_listing, uid, title, price, desc, contact, None, "buy" if buy else "sell",
                                       interaction.user.display_name, getattr(interaction.user, "name", ""))
        try:
            m = await ch.send(community.listing_content(item), embed=community.listing_embed(item),
                              view=community.listing_view(item["id"], uid), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            await asyncio.to_thread(self.community.remove_listing, item["id"])
            log.exception("free: market post failed")
            return await interaction.followup.send("⚠️ 出品できませんでした。少し待ってからもう一度どうぞ。", ephemeral=True)
        await asyncio.to_thread(self.community.set_posted, item["id"], ch.id, m.id)
        await interaction.followup.send((f"✅ 載せました！ → {m.jump_url}\n見つかったら「🗑 取り下げ」で消してください。" if buy else
                                         f"✅ 出品しました！ → {m.jump_url}\n売れたら、出品の「🗑 取り下げ」で消してください。"), ephemeral=True)

    async def market_refresh(self, guild) -> str:
        """載っている出品（売りたい・買いたい）を、いまの見た目に書き直す（名前を文字で・プロフィールのボタン）。
        名前を覚えていない古い出品は、Discord から名前を取り直す。"""
        done = gone = 0
        for item in await asyncio.to_thread(self.community.listings):
            if not item.get("msg"):
                continue
            if not item.get("handle"):
                member = guild.get_member(int(item["uid"])) if guild is not None else None
                try:
                    user = member or await self.fetch_user(int(item["uid"]))
                except discord.HTTPException:
                    user = None
                if user is not None:
                    await asyncio.to_thread(self.community.set_names, item["id"], getattr(user, "display_name", ""), getattr(user, "name", ""))
                    item = await asyncio.to_thread(self.community.listing, item["id"]) or item
            ch = self.get_channel(int(item.get("ch") or 0))
            if ch is None:
                continue
            try:
                await ch.get_partial_message(int(item["msg"])).edit(
                    content=community.listing_content(item), embed=community.listing_embed(item),
                    view=community.listing_view(item["id"], int(item["uid"])), allowed_mentions=discord.AllowedMentions.none())
                done += 1
            except discord.NotFound:   # 手で消された出品は忘れる
                await asyncio.to_thread(self.community.remove_listing, item["id"])
                gone += 1
            except discord.HTTPException:
                log.exception("free: market refresh failed (%s)", item["id"])
        return f"🛍️ 出品を {done} 件、新しい見た目（名前・プロフィールのボタン）に書き直しました。" + (f"（消されていた {gone} 件は忘れました）" if gone else "")

    async def _user_names(self, guild, uid: int) -> tuple[str, str] | None:
        """Discord から、いまの表示名・ユーザー名を取る（取れなければ None）。"""
        user = guild.get_member(int(uid)) if guild is not None else None
        if user is None:
            try:
                user = await self.fetch_user(int(uid))
            except discord.HTTPException:
                return None
        return getattr(user, "display_name", ""), getattr(user, "name", "")

    async def names_refresh(self, guild) -> str:
        """投稿者の名前を文字で出す形に、載っているものを書き直す（出品・買いたい・自己紹介・相互宣伝/有料宣伝）。"""
        lines = [await self.market_refresh(guild)]
        done = gone = 0
        for uid, info in (await asyncio.to_thread(self.community.intros)).items():
            ch = self.get_channel(int(info.get("ch") or 0))
            names = await self._user_names(guild, int(uid))
            if ch is None or names is None:
                continue
            try:
                msg = await ch.fetch_message(int(info["msg"]))
                if not msg.embeds:
                    continue
                embed = community.retag_intro(msg.embeds[0], community.user_label(*names, uid))
                await msg.edit(content=community.intro_content(int(uid)), embed=embed, view=community.profile_view(int(uid)),
                               allowed_mentions=discord.AllowedMentions.none())
                done += 1
            except discord.NotFound:
                await asyncio.to_thread(self.community.forget_intro, uid)
                gone += 1
            except discord.HTTPException:
                log.exception("free: intro refresh failed (%s)", uid)
        lines.append(f"🙋 自己紹介を {done} 件書き直しました。" + (f"（消されていた {gone} 件は忘れました）" if gone else ""))
        done = 0
        for a in await asyncio.to_thread(self.promos.posted):
            where = promo.posted_ids(a.get("posted"))
            ch = self.get_channel(where[0]) if where else None
            if ch is None:
                continue
            if not a.get("handle"):
                names = await self._user_names(guild, int(a["uid"]))
                if names:
                    a = await asyncio.to_thread(self.promos.update, a["id"], name=names[0], handle=names[1]) or a
            try:
                await ch.get_partial_message(where[1]).edit(content=promo.ad_content(a), embed=promo.ad_embed(a), view=promo.ad_view(a),
                                                            allowed_mentions=discord.AllowedMentions.none())
                done += 1
            except discord.HTTPException:
                log.exception("free: promo refresh failed (%s)", a["id"])
        lines.append(f"📣 宣伝を {done} 件書き直しました。")
        return "\n".join(lines)

    async def market_action(self, interaction: discord.Interaction, act: str, lid: str) -> None:
        item = await asyncio.to_thread(self.community.listing, lid)
        if item is None:
            return await interaction.response.send_message("この出品は、もうありません。", ephemeral=True)
        uid = interaction.user.id
        if act == "del":
            if uid != item["uid"] and uid not in self.cfg.owners:
                return await interaction.response.send_message("取り下げられるのは、出品した本人と管理者だけです。", ephemeral=True)
            await interaction.response.defer(ephemeral=True, thinking=True)
            await asyncio.to_thread(self.community.remove_listing, lid)
            try:
                if interaction.message is not None:
                    await interaction.message.delete()
            except discord.HTTPException:
                pass
            return await interaction.followup.send(f"🗑 取り下げました：{item['title']}", ephemeral=True)
        if uid == item["uid"]:
            return await interaction.response.send_message("自分の出品は通報できません。", ephemeral=True)
        if not await asyncio.to_thread(self.community.report_once, lid, uid):
            return await interaction.response.send_message("この出品は、もう通報済みです。ありがとうございます。", ephemeral=True)
        await interaction.response.send_message("🚩 通報しました。管理者が確認します。ありがとうございます！", ephemeral=True)
        link = interaction.message.jump_url if interaction.message is not None else ""
        for o in self.cfg.owners:
            await self.dm(int(o), f"🚩 **出品の通報**：{item['title']}（{item['price']}）\n"
                                  f"出品者：{community.who_text(item)}（<@{item['uid']}>）・通報した人：{community.member_label(interaction.user)}（<@{uid}>）\n{link}\n"
                                  "問題があれば、出品の「🗑 取り下げ」で消せます（管理者も押せます）。")

    # ---- 🥤 自販機（くわしくは vend.py）
    async def vend_add(self, interaction: discord.Interaction, name: str, price: str, desc: str, link: str, att) -> None:
        if interaction.user.id not in self.cfg.owners:
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        err, yen = vend.check_item(name, price, link, att is not None)
        if err:
            return await interaction.followup.send(f"⚠️ {err}", ephemeral=True)
        if len(self.vend.active()) >= vend.ITEMS_MAX:
            return await interaction.followup.send(f"⚠️ 並べられるのは {vend.ITEMS_MAX} 件までです。先にどれかを「🗑 外す」してください。", ephemeral=True)
        data = None
        if att is not None:
            if int(getattr(att, "size", 0) or 0) > vend.FILE_MAX:
                return await interaction.followup.send("⚠️ ファイルが大きすぎます（10MB まで）。大きいものは、置き場所のリンクで入れてください。",
                                                       ephemeral=True)
            try:
                data = await att.read()
            except discord.HTTPException:
                return await interaction.followup.send("⚠️ ファイルを受け取れませんでした。もう一度どうぞ。", ephemeral=True)
        item = await asyncio.to_thread(self.vend.add, name, yen, desc, link, data, getattr(att, "filename", "") if att else "")
        await self.refresh_panels({"vend", "admin_vend"})
        await self.x_shop_post("stock", xpromo.stock_text(f"💻 ソースコード「{item['name']}」", int(item["price"]), self.x_invite_url()))
        await interaction.followup.send(f"✅ 自販機に並べました：{vend.item_line(item)}\nソースコードのパネルに出て、すぐ買えます。", ephemeral=True)

    async def vend_set_price(self, interaction: discord.Interaction, iid: str, price: str) -> None:
        if interaction.user.id not in self.cfg.owners:
            return await interaction.response.send_message(DENIED, ephemeral=True)
        try:
            yen = int(str(price).replace(",", "").replace("円", "").strip())
        except ValueError:
            yen = 0
        if not 1 <= yen <= vend.PRICE_MAX:
            return await interaction.response.send_message(f"⚠️ 値段は 1〜{vend.PRICE_MAX:,} 円の数字で入れてください。", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        item = await asyncio.to_thread(self.vend.update, iid, price=yen)
        if item is None:
            return await interaction.followup.send("その商品は見つかりません。", ephemeral=True)
        await self.refresh_panels({"vend", "admin_vend"})
        await interaction.followup.send(f"✏️ 値段を変えました：{vend.item_line(item)}", ephemeral=True)

    async def vend_remove(self, interaction: discord.Interaction, iid: str) -> None:
        if interaction.user.id not in self.cfg.owners:
            return await interaction.response.send_message(DENIED, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        item = await asyncio.to_thread(self.vend.update, iid, active=False)   # ファイルは消さない（買った人が受け取り直せるように）
        if item is None:
            return await interaction.followup.send("その商品は見つかりません。", ephemeral=True)
        await self.refresh_panels({"vend", "admin_vend"})
        await interaction.followup.send(f"🗑 自販機から外しました：{item['name']}（買った人は、これからも受け取れます）", ephemeral=True)

    async def vend_buy(self, interaction: discord.Interaction) -> None:
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        items = self.vend.active()
        if not items:
            return await interaction.response.send_message("🈳 いまは並んでいる商品がありません。入荷までお待ちください。", ephemeral=True)
        await interaction.response.send_message("🥤 買う商品を選んでください。", ephemeral=True,
                                                view=vend.pick_view(items, "買う商品を選ぶ", self.vend_pick))

    async def vend_pick(self, interaction: discord.Interaction, iid: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        uid = interaction.user.id
        item = self.vend.get(iid)
        if item is None or not item.get("active"):
            return await interaction.followup.send("⚠️ その商品は、もう並んでいません。選び直してください。", ephemeral=True)
        free = self.free.unlimited(uid)   # 管理者（オーナー）はタダ
        if not free and not await asyncio.to_thread(self.free.pay_ready):
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/vend/order",
                                           {"ref": iid, "name": item["name"], "price": int(item["price"]), "admin_free": free})
        if s != 200 or not d.get("order"):
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。'}", ephemeral=True)
        order = str(d["order"])
        if d.get("admin_free"):   # 管理者タダ：支払いを飛ばして、その場でお渡し
            kind, job, msg, data = await asyncio.to_thread(self.free.retry, uid, order)
            return await after_pay(self, interaction, order, 0, None, kind, job, msg, data, "")
        amount = int(d.get("amount") or 0)
        await interaction.followup.send(
            f"🥤 **{item['name']}**：**{amount:,}円**\n"
            + pay_steps(self.free, amount, "入金を確認したら、すぐにお渡しします（DM にも届きます）。"),
            ephemeral=True, view=PayView(self, order, amount))

    async def vend_deliver(self, order_id: str, res: dict, uid: int | None, interaction=None) -> None:
        """入金を確認した自販機の注文：ファイル（またはリンク）を本人にだけ渡し、初めてのときは DM にも送る。"""
        item = self.vend.get(str(res.get("ref") or ""))
        if item is None:
            msg = "⚠️ 商品が見つかりませんでした。お手数ですが「🎫 お問い合わせ」から注文番号を添えてご連絡ください。"
            await self.notify(f"⚠️ 自販機：お渡しする商品が見つかりません（注文 {order_id}）")
            if interaction is not None:
                return await self._reply(interaction, msg, ephemeral=True)
            if uid:
                await self.dm(uid, msg)
            return
        first = await asyncio.to_thread(self.vend.mark_delivered, order_id, item["id"], uid)
        text = vend.delivered_text(item)
        if item.get("kind") == "file" and vend.file_of(self.vend, item) is None:   # ファイルが読めない → 「下のファイル」と言って何も付けない、をしない
            await self.notify(f"🚨 **自販機：商品のファイルを読めません**（{item['name']}・注文 `{order_id}`" + (f"・<@{uid}>" if uid else "")
                              + "）。入金は済んでいます。管理パネル「🥤 自販機」で入れ直すか、手で渡してください。")
            msg = "⚠️ お支払いは確認できましたが、商品のファイルを用意できませんでした。管理者に知らせました。少しお待ちください。"
            if interaction is not None:
                return await self._reply(interaction, msg, ephemeral=True)
            if first and uid:
                await self.dm(uid, msg)
            return
        rkey = "dc:" + order_id
        if first:
            await asyncio.to_thread(records.note_item, rkey, f"ソースコード「{item['name']}」")
        rv = await self.optional_review_view(uid, rkey, "vend")
        if interaction is not None:
            f = vend.file_of(self.vend, item)
            await self._reply(interaction, text, ephemeral=True, **({"file": f} if f else {}), **({"view": rv} if rv else {}))
        if first:
            dv = vend.again_view(order_id)
            if rv:
                dv.add_item(review_button(rkey, "vend"))
            sent = bool(uid) and await self.dm_file(uid, text, vend.file_of(self.vend, item), dv)
            if not sent and interaction is None:   # あとから入金が分かったのに DM が届かない → だれにも渡っていない
                await self.notify("⚠️ 自販機：DM を送れませんでした" + (f"（<@{uid}>）" if uid else "（相手が分かりません）")
                                  + f"：{item['name']}・注文 `{order_id}`。本人が「🔄 自分の状況」から開けば受け取れます（7日以内）。")
            await self.notify(f"🥤 **自販機で売れました**：{item['name']}（{int(item['price']):,}円）")
            await self.refresh_panels({"admin_vend"})

    async def dm_file(self, uid: int, text: str, file, view=None) -> bool:
        """ファイルつきの DM（DM を閉じている人には送れない → False）。"""
        try:
            user = self.get_user(int(uid)) or await self.fetch_user(int(uid))
            kw = {"view": view} if view else {}
            if file is not None:
                kw["file"] = file
            await user.send(text[:1900], **kw)
            return True
        except discord.HTTPException:
            return False

    async def vend_again(self, interaction: discord.Interaction, order_id: str) -> None:
        """「📦 もう一度受け取る」：その注文を払った本人だけに、もう一度渡す。"""
        await interaction.response.defer(ephemeral=True, thinking=True)
        p = await asyncio.to_thread(self.vend.purchase, order_id)   # 買った人の控え（お店の注文の記録は7日で消えるため、こちらで確かめる）
        if p is not None:
            ok, iid = int(p.get("uid") or 0) == interaction.user.id, str(p.get("iid") or "")
        else:   # 控えを持つ前の注文は、お店の注文の記録で確かめる
            o = await asyncio.to_thread(self.free.order, order_id)
            ok = bool(o and o.get("product") == "vend" and o.get("state") == "done" and int(o.get("user") or 0) == interaction.user.id)
            iid = str(((o or {}).get("result") or {}).get("ref") or "")
        if not ok:
            return await interaction.followup.send("⚠️ この注文の商品は受け取れません（買った本人だけが受け取れます）。", ephemeral=True)
        item = self.vend.get(iid)
        if item is None:
            return await interaction.followup.send("⚠️ 商品が見つかりません。「🎫 お問い合わせ」からご連絡ください。", ephemeral=True)
        f = vend.file_of(self.vend, item)
        await interaction.followup.send(vend.delivered_text(item), ephemeral=True, **({"file": f} if f else {}))

    async def vend_install(self, guild, channel_id: int) -> str:
        """🥤 自販機のパネルを、指定のチャンネル（💻 ソースコード）に置く（もうあれば最新に）。"""
        ch = guild.get_channel(int(channel_id)) if guild is not None else None
        if ch is None:
            raise ValueError("そのチャンネルが見つかりません。")
        state = await self._place(ch, "vend")
        return f"🥤 自販機のパネルを <#{ch.id}> に{'置きました' if state == 'placed' else '最新にしました'}。管理パネル「🥤 自販機」から商品を並べてください。"

    # ---- 🎰 TNくじ（くわしくは kuji.py。引くのはお店が入金を確認したとき）
    async def kuji_buy(self, interaction: discord.Interaction):
        uid = interaction.user.id
        if self.is_blocked(uid):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not await asyncio.to_thread(self.free.pay_ready):
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        self.free.remember(uid)
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/kuji/order", {})
        if s != 200 or not d.get("order"):
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。少し待ってからお試しください。'}",
                                                   ephemeral=True)
        amount = int(d.get("amount") or 0)
        await interaction.followup.send(
            f"🎰 **TNくじ 1回**：**{amount:,}円**\n"
            + pay_steps(self.free, amount, "入金を確認したら、その場でくじを引いて結果をお見せします（あなたにしか見えません）。"),
            ephemeral=True, view=PayView(self, str(d["order"]), amount))

    async def ai_buy(self, interaction: discord.Interaction):
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        if not aichat.enabled():
            return await interaction.response.send_message("いまは AI を準備中です。少し待ってからお試しください。", ephemeral=True)
        if await self.ai_waiting(interaction, await asyncio.to_thread(self.ai_sync, interaction.user.id)):
            return
        t, f = self.ai_store.bought_today(interaction.user.id)
        left_t, left_f = max(0, aichat.DAY_TURNS - t), max(0, aichat.DAY_FILES - f)
        if left_t <= 0:
            return await interaction.response.send_message(
                f"きょうの分（会話{aichat.DAY_TURNS}回）は買い終わっています。明日（日本時間0時から）また買えます。", ephemeral=True)
        v = AIBuyView(self, left_t, left_f)
        await interaction.response.send_message(v.text(), view=v, ephemeral=True)

    async def ai_buy_create(self, interaction: discord.Interaction, plan: str, turns: int, files: int):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not await asyncio.to_thread(self.free.pay_ready):
            return await interaction.followup.send("いまはお支払いを受け付けていません。少し時間をおいてお試しください。", ephemeral=True)
        uid = interaction.user.id
        t, f = self.ai_store.bought_today(uid)
        err = aichat.check_order(plan, turns, files, t, f)
        if err:
            return await interaction.followup.send(f"⚠️ {err}", ephemeral=True)
        self.free.remember(uid)
        s, d, _r = await asyncio.to_thread(self.free.shop._call, uid, "post", "/api/ai/order",
                                           {"plan": plan, "turns": turns, "files": files})
        if s != 200 or not d.get("order"):
            return await interaction.followup.send(f"⚠️ {d.get('error') or '注文を作れませんでした。少し待ってからお試しください。'}",
                                                   ephemeral=True)
        amount = int(d.get("amount") or 0)
        what = f"{aichat.plan_label(plan)} 会話{turns}回" + (f"・ファイル{files}個" if files else "")
        await interaction.followup.send(
            f"🛒 **AIチャット**（{what}）：**{amount:,}円**\n"
            + pay_steps(self.free, amount, "入金を確認でき次第、回数を足します（あなたにしか見えません）。"),
            ephemeral=True, view=PayView(self, str(d["order"]), amount))

    async def ai_left(self, interaction: discord.Interaction, uid: int | None = None):
        uid = uid or interaction.user.id
        if uid == interaction.user.id and await self.ai_waiting(interaction, await asyncio.to_thread(self.ai_sync, uid)):
            return
        turns, files = self.ai_store.left(uid)
        tid = self.ai_store.thread_of(uid)
        extra = f"\nあなたのスレッド：<#{tid}>" if tid else ""
        await interaction.response.send_message(aichat.left_text(turns, files, self.ai_store.bought_today(uid)) + extra,
                                                ephemeral=True)

    async def ai_talk(self, interaction: discord.Interaction):
        uid = interaction.user.id
        if self.is_blocked(uid):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        waiting = await asyncio.to_thread(self.ai_sync, uid)
        turns, _files = self.ai_store.left(uid)
        if not turns and await self.ai_waiting(interaction, waiting):
            return
        if not turns:
            return await interaction.followup.send("会話の残りがありません。「🛒 回数を買う」からどうぞ。", ephemeral=True)
        old = self.ai_store.thread_of(uid)
        if old and interaction.guild:
            ch = interaction.guild.get_thread(old)
            if ch is None:
                try:
                    ch = await self.fetch_channel(old)
                except discord.HTTPException:
                    ch = None
            if ch is not None:
                try:
                    if getattr(ch, "archived", False):
                        await ch.edit(archived=False)
                    await ch.add_user(interaction.user)
                except discord.HTTPException:
                    pass
                return await interaction.followup.send(f"💬 あなたのスレッドはこちら → {ch.mention}", ephemeral=True)
        if not isinstance(interaction.channel, discord.TextChannel):
            return await interaction.followup.send("パネルのあるチャンネルで押してください。", ephemeral=True)
        plan = next(k for k in reversed(list(aichat.PLANS)) if turns.get(k))   # 残りがある中で、いちばん上のレベル
        await self.ai_channel_open(interaction.channel)
        try:
            th = await interaction.channel.create_thread(
                name=f"🤖 AI-{interaction.user.display_name}"[:90], type=discord.ChannelType.private_thread,
                invitable=False, auto_archive_duration=1440, reason=f"TN SHOP: AIチャット {uid}")
            await th.add_user(interaction.user)
        except discord.HTTPException:
            log.exception("free: ai thread create failed")
            return await interaction.followup.send(
                "スレッドを作れませんでした（ボットの権限が足りません）。管理者にお伝えください。", ephemeral=True)
        self.ai_store.open_thread(th.id, uid, plan)
        await th.send(f"{interaction.user.mention} 🤖 **AIチャット**（あなたと管理者だけが見られます）\n"
                      f"いまのレベル：**{aichat.plan_label(plan)}**（下のメニューで切り替え）\n"
                      "ここにメッセージを書くと、AI が答えます（1メッセージ＝1回）。画像・PDF・テキストのファイルも添付できます（1個につきファイル1つ分）。\n"
                      "-# 書いても反応しないときは「✏️ 文章で送る」から送ってください。",
                      view=AIThreadView())
        await interaction.followup.send(f"💬 スレッドを作りました → {th.mention}", ephemeral=True)

    async def ai_channel_open(self, ch) -> None:
        """AI のチャンネルは、新しいチャンネルの自動の書き込み禁止で「スレッドで送信」も止まる → それだけ許す
        （スレッドは本人だけの非公開なので、ほかの人には見えない。チャンネル本体・スレッドを作るのは禁止のまま）。"""
        if not isinstance(ch, discord.TextChannel):
            return
        ow = ch.overwrites_for(ch.guild.default_role)
        if ow.send_messages_in_threads is False:
            ow.send_messages_in_threads = True
            try:
                await ch.set_permissions(ch.guild.default_role, overwrite=ow, reason="TN SHOP: AIチャットのスレッドで話せるように")
            except discord.HTTPException:
                log.exception("free: ai channel permission failed")

    async def ai_answer(self, channel, uid: int, text: str, attachments: list, message: discord.Message | None = None):
        """スレッドに書かれた1メッセージに答える（回数・ファイルを使う。失敗したら戻す）。"""
        none = discord.AllowedMentions.none()
        t = self.ai_store.thread(channel.id)
        if t is None:
            return
        text = (text or "").strip()[:aichat.TEXT_IN_MAX]
        if not text and not attachments:
            if message is not None and not self.content_intent:
                await channel.send("⚠️ いまはメッセージを直接読めません。「✏️ 文章で送る」から送ってください。")
            return
        if channel.id in self._ai_busy:
            return await channel.send("⏳ 前の返事を作っています。終わってから送ってください（いまのメッセージは使っていません）。")
        if len(attachments) > aichat.DAY_FILES:
            return await channel.send(f"⚠️ ファイルは1回に{aichat.DAY_FILES}個までです（回数は使っていません）。")
        plan = t["plan"]
        if not aichat.enabled():
            return await channel.send("いまは AI を準備中です。少し待ってからどうぞ（回数は使っていません）。")
        self._ai_busy.add(channel.id)
        try:
            blocks, errs = [], []
            for a in attachments:
                if a.size > aichat.PDF_MAX:
                    errs.append(f"{a.filename}：大きすぎます（8MBまで）。")
                    continue
                blk, err = aichat.file_block(a.filename, a.content_type, await a.read())
                errs.append(err) if err else blocks.append(blk)
            if errs:
                return await channel.send("⚠️ " + "\n".join(errs) + "\n（回数は使っていません。ファイルを直して送り直してください）")
            err = self.ai_store.use(uid, plan, len(blocks))
            if err:
                turns, files = self.ai_store.left(uid)
                other = [aichat.plan_label(k) for k in aichat.PLANS if turns.get(k)]
                hint = (f"上のメニューで {'・'.join(other)} に切り替えられます。" if other and not turns.get(plan)
                        else "パネルの「🛒 回数を買う」からどうぞ。")
                return await channel.send(f"⚠️ {err}{hint}")
            try:
                async with channel.typing():
                    got = await asyncio.to_thread(aichat.ask, plan, t.get("hist") or [], text, blocks)
                ok, out = got[0], got[1]
                if len(got) > 2 and got[2]:
                    self.ai_store.add_cost(plan, got[2], paid=ok)   # 原価の記録（回数を返した分は売上に数えない）
            except Exception:  # noqa: BLE001  「入力中…」の表示や通信の失敗でも、使った回数は戻す
                log.exception("free: ai answer failed")
                ok, out = False, "返事を作れませんでした。回数は戻しました。もう一度どうぞ。"
            await self.ai_watch(uid, ok)   # 使いすぎ・断られる質問の繰り返しをオーナーに知らせる（お客さんは止めない）
            if not ok:
                self.ai_store.give_back(uid, plan, len(blocks))
                return await channel.send(f"⚠️ {out}")
            note = (f"\n［添付：{', '.join(a.filename for a in attachments)}］" if attachments else "")
            self.ai_store.add_hist(channel.id, (text or "（ファイルを送った）") + note, out)
            turns, files = self.ai_store.left(uid)
            foot = f"\n-# {aichat.plan_label(plan)}・残り {turns.get(plan, 0)}回" + (f"・ファイル {files}個" if files else "")
            parts = aichat.split(out)
            if len(parts[-1]) + len(foot) <= 1990:
                parts[-1] += foot
            else:
                parts.append(foot.strip())
            sent = 0
            try:
                for i, part in enumerate(parts):
                    if i == 0 and message is not None:
                        try:
                            await message.reply(part, allowed_mentions=none, mention_author=False)
                        except discord.HTTPException:   # 元のメッセージが消された → ふつうに送る
                            await channel.send(part, allowed_mentions=none)
                    else:
                        await channel.send(part, allowed_mentions=none)
                    sent += 1
            except discord.HTTPException:
                log.exception("free: ai reply send failed")
                if not sent:   # 何も届けられなかった → 回数を戻す
                    self.ai_store.give_back(uid, plan, len(blocks))
        finally:
            self._ai_busy.discard(channel.id)

    async def show_terms(self, interaction: discord.Interaction):
        parts = terms.chunks()
        embeds = [discord.Embed(title=terms.TITLE if i == 0 else None, description=t, color=0x5865F2)
                  for i, t in enumerate(parts)]
        embeds[-1].set_footer(text=terms.UPDATED)
        await interaction.response.send_message(embeds=embeds[:10], ephemeral=True)

    # ---- お問い合わせチケット
    async def ticket_begin(self, interaction: discord.Interaction, order_id: str = ""):
        """チケットのフォームを開く。order_id があれば、その注文の番号・内容を入れておく（本人の注文だけ）。"""
        guild = interaction.guild or self._guild()
        cid = self.tickets.open_for(interaction.user.id)
        if cid and guild and guild.get_channel(cid):
            return await interaction.response.send_message(
                f"すでにチケットがあります → <#{cid}>" + (f"\nそちらに、注文番号 `{order_id}` をお伝えください。" if order_id else ""), ephemeral=True)
        if cid and guild:
            self.tickets.remove(cid)     # チャンネルが消されていた
        if not order_id:
            return await interaction.response.send_modal(support.TicketModal())
        o = self.free.order(order_id)    # 注文の一覧を読むだけ（すぐ終わる。フォームは3秒以内に出す必要がある）
        if not o or not o.get("user") or int(o["user"]) != interaction.user.id:
            o = None                     # 本人の注文と確かめられたときだけ、中身を入れる（ほかの人の注文の中身は見せない）
        await interaction.response.send_modal(OrderTicketModal(order_id, o))

    async def ticket_create(self, interaction: discord.Interaction, subject: str, body: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild, user = interaction.guild or self._guild(), interaction.user   # DM のボタンから来たときは、お店のサーバーに作る
        if guild is None:
            return await interaction.followup.send("サーバーの中で操作してください。", ephemeral=True)
        cid = self.tickets.open_for(user.id)
        if cid and guild.get_channel(cid):
            return await interaction.followup.send(f"すでにチケットがあります → <#{cid}>", ephemeral=True)
        category = None
        for ch_id, _m, kind in self.panels.all():   # チケットのパネルがあるカテゴリに作る（どこから押しても同じ場所に）
            panel_ch = guild.get_channel(int(ch_id)) if kind == "ticket" else None
            if panel_ch is not None and getattr(panel_ch, "category", None) is not None:
                category = panel_ch.category
                break
        if category is None and isinstance(interaction.channel, discord.TextChannel) and interaction.channel.guild.id == guild.id:
            category = interaction.channel.category
        try:
            ch = await guild.create_text_channel(
                support.ticket_name(user.display_name), category=category,
                overwrites=support.ticket_overwrites(guild, user.id, self.cfg.owners, subadmin.role_ids(self.settings)),
                topic=f"{support.TICKET_TOPIC}（{user.id}）", reason=f"TN SHOP: チケット作成 {user.id}")
        except discord.Forbidden:
            return await interaction.followup.send(
                "チケットを作れませんでした（ボットに「チャンネルの管理」の権限がありません）。管理者にお伝えください。", ephemeral=True)
        except discord.HTTPException:   # カテゴリのチャンネル数の上限（50）など
            log.exception("free: ticket create failed")
            await self.notify("⚠️ チケットのチャンネルを作れませんでした（カテゴリが満杯かもしれません。古いチケットを閉じてください）。")
            return await interaction.followup.send("チケットを作れませんでした。少し時間をおいて、もう一度お試しください。", ephemeral=True)
        self.tickets.add(ch.id, user.id)
        embed = discord.Embed(title=f"🎫 {subject[:200]}", description=(body or "（内容なし）")[:4000], color=0x5865F2)
        embed.set_footer(text=f"作成：{user.display_name}（{user.id}）")
        owners = " ".join(f"<@{o}>" for o in sorted(self.cfg.owners))
        key, _ts = self.support_status()
        late = "" if key == "open" else f"\n{support.status_line(key)}：{support.STATUS[key][2]}"
        await ch.send(f"<@{user.id}> お問い合わせありがとうございます。管理者が確認して、ここでお返事します。{late}\n{owners}\n"
                      f"-# メッセージの印：{support.UNREAD}＝相手はまだ見ていません／{support.READ}＝相手が見ました",
                      embed=embed, view=support.TicketControls())
        await interaction.followup.send(f"チケットを作りました → {ch.mention}", ephemeral=True)
        await self.notify(f"🎫 **チケットが作られました**：{ch.mention}（{subject[:80]}）")
        if getattr(self, "ticket_ai_on", lambda: False)():   # 🤖 AI（Haiku）がまず答える。待たせないよう裏で（失敗したら何も書かない）
            self._ticket_ai_tasks = getattr(self, "_ticket_ai_tasks", set())   # 参照を持っておく（途中で片づけられないように）
            t = asyncio.create_task(self.ticket_ai_reply(ch, user.id, subject, body))
            self._ticket_ai_tasks.add(t)
            t.add_done_callback(self._ticket_ai_tasks.discard)

    def ticket_ai_on(self) -> bool:
        return self.settings.get("ticket_ai") is not False   # 既定はオン（/ticket-ai で切りかえ）

    async def ticket_ai_reply(self, ch, uid: int, subject: str, body: str, where: str = "shop", name: str = "") -> str | None:
        """チケット（またはお問い合わせ）への AI の最初の返事を、そのチャンネルに書く。書いた文を返す（書かなければ None）。"""
        try:
            async with ch.typing():
                text = await asyncio.to_thread(qa.ticket_reply, self.free.A, self.free, uid, subject, body,
                                               self.active.get(uid), where, name)
            if not text:
                return None
            await ch.send(f"{qa.TICKET_HEAD}\n{text}\n{qa.TICKET_TAIL}", allowed_mentions=discord.AllowedMentions.none())
            return text
        except Exception:  # noqa: BLE001  AI の返事で失敗しても、チケットはそのまま
            log.exception("free: ticket ai reply failed")
            return None

    async def ticket_close(self, interaction: discord.Interaction):
        owner = self.tickets.owner_of(interaction.channel_id)
        if owner is None:
            return await interaction.response.send_message("このチャンネルはチケットではありません。", ephemeral=True)
        if interaction.user.id not in self.cfg.owners and interaction.user.id != owner:
            return await interaction.response.send_message("本人か管理者だけが閉じられます。", ephemeral=True)
        await interaction.response.send_message(f"🔒 {interaction.user.mention} がチケットを閉じました。5秒後にこのチャンネルを削除します。")
        self.tickets.remove(interaction.channel_id)
        self._unread_forget(interaction.channel_id)
        await asyncio.sleep(5)
        try:
            await interaction.channel.delete(reason=f"TN SHOP: チケットを閉じた {interaction.user.id}")
        except discord.HTTPException:
            log.exception("free: ticket delete failed")

    async def on_guild_channel_delete(self, channel):
        self.tickets.remove(channel.id)    # 手で消されたチケットは忘れる
        self._unread_forget(channel.id)

    # ---- チケットの未読・既読（📩＝相手は未読／✅＝相手が見た。くわしくは support の説明）
    def _unread_forget(self, channel_id: int) -> None:
        data = dict(self.settings.get("ticket_unread") or {})
        if data.pop(str(channel_id), None) is not None:
            self.settings.set("ticket_unread", data)

    def _ticket_side(self, channel_id: int, user_id: int) -> str | None:
        """このチケットでの立場（"staff"／"user"）。チケットでない・関係ない人は None。"""
        owner = self.tickets.owner_of(channel_id)
        if owner is None:
            return None
        if user_id in self.cfg.owners:
            return "staff"
        return "user" if user_id == owner else None

    async def ticket_mark_seen(self, channel, reader: str) -> int:
        """reader が見た → 相手側の未読メッセージの印を 📩 から ✅ に変える。戻り値は変えた数。"""
        data, ids = support.unread_take(self.settings.get("ticket_unread") or {}, channel.id, reader)
        if not ids:
            return 0
        self.settings.set("ticket_unread", data)
        for mid in ids:
            msg = channel.get_partial_message(mid)
            try:
                await msg.remove_reaction(support.UNREAD, self.user)
                await msg.add_reaction(support.READ)
            except discord.HTTPException:
                pass   # 消されたメッセージなど
        return len(ids)

    async def _drop_chat_invite(self, message) -> bool:
        """雑談などに貼られた・あとから書き換えられた宣伝の招待リンクを消して、相互宣伝へ案内する。消したら True。"""
        if (message.guild is None or getattr(message.author, "bot", False) or message.author.id in self.cfg.owners
                or message.channel.id not in self.open_channel_ids() or not community.has_invite(message.content)):
            return False
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        await self.dm(message.author.id, "📣 ほかのサーバーの招待リンクは、雑談などには貼れません。"
                                         "宣伝は「📣 相互宣伝」のチャンネルから申し込んでください！")
        return True

    async def on_message_edit(self, _before, after):
        """あとから招待リンクに書き換える、をふせぐ（投稿のときだけでなく、編集も見る）。"""
        if after.guild is not None:
            await self._drop_chat_invite(after)

    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        if await self._drop_chat_invite(message):
            return
        if (message.channel.id in self.admin_ai or str(message.channel.id) in (self.settings.get("admin_ai_threads") or {})):
            return await self.admin_ai_message(message)   # 🤖 管理AI のスレッド
        if (self.console_live() and message.channel.id == self.console.channel_id and message.author.id == self.console.owner
                and message.content):
            self.console_send(message.author.id, message.content)   # パスワード・何行もの貼り付けの判断もここ
            try:   # 打ったメッセージは消す（打った内容は画面の「$ …」に出る。チャンネルが散らからない・画面がいつも一番下）
                await message.delete()
            except discord.HTTPException:
                self.screen.pushed_down = True   # 消せなかった → 画面を一番下に出し直す
            return
        ai = getattr(self, "ai_store", None)
        t = ai.thread(message.channel.id) if ai else None
        if t is not None:
            if message.author.id == t["uid"]:
                await self.ai_answer(message.channel, t["uid"], message.content, list(message.attachments), message)
            return
        side = self._ticket_side(message.channel.id, message.author.id)
        if side is None:
            return
        await self.ticket_mark_seen(message.channel, side)          # 返事を書いた＝相手のメッセージは読んだ
        self.settings.set("ticket_unread", support.unread_add(self.settings.get("ticket_unread") or {},
                                                              message.channel.id, side, message.id))
        try:
            await message.add_reaction(support.UNREAD)
        except discord.HTTPException:
            pass

    async def on_typing(self, channel, user, when):
        if getattr(user, "bot", False):
            return
        side = self._ticket_side(channel.id, user.id)
        if side is not None:
            await self.ticket_mark_seen(channel, side)                # 入力を始めた＝チケットを開いて見ている

    async def ticket_seen_button(self, interaction: discord.Interaction):
        side = self._ticket_side(interaction.channel_id, interaction.user.id)
        if side is None:
            return await interaction.response.send_message("このチケットの本人か管理者だけが使えます。", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        n = await self.ticket_mark_seen(interaction.channel, side)
        await interaction.followup.send(f"👀 {n}件を既読にしました（相手のメッセージの印が {support.READ} に変わります）。" if n
                                        else "未読のメッセージはありません。", ephemeral=True)

    async def ticket_who(self, interaction: discord.Interaction):
        """チケットの中から、そのお客さんの状況・注文へ（管理者だけ）。"""
        if interaction.user.id not in self.cfg.owners:
            return await interaction.response.send_message("このボタンは管理者だけが使えます。", ephemeral=True)
        uid = self.tickets.owner_of(interaction.channel_id)
        if not uid:
            return await interaction.response.send_message("このチケットのお客さんが分かりません。", ephemeral=True)
        await admin.customer_card(interaction, int(uid))

    def news_channel_ids(self) -> list[int]:
        return [cid for cid, _mid, kind in self.panels.all() if kind == "news"]

    async def news_post(self, item: dict, ping: bool) -> int:
        """お知らせ1件を、お知らせパネルのあるチャンネルに1つの投稿として送る（2026-12-07〜）。
        ping：新しく書いたときは、その投稿で全員に通知（@everyone）。前からあった分を移すときは通知しない。
        送った投稿の番号は item["msgs"] に覚える（消すときに使う）。戻り値は送ったチャンネルの数。"""
        msgs = dict(item.get("msgs") or {})
        done = 0
        for cid in self.news_channel_ids():
            if str(cid) in msgs:
                continue
            try:
                ch = self.get_channel(cid) or await self.fetch_channel(cid)
                msg = await ch.send("@everyone" if ping else None, embed=support.news_item_embed(item),
                                    allowed_mentions=discord.AllowedMentions(everyone=True) if ping else discord.AllowedMentions.none())
                msgs[str(cid)] = msg.id
                done += 1
            except discord.HTTPException:
                log.exception("free: news post failed (#%s)", cid)
        item["msgs"] = msgs
        return done

    async def news_unpost(self, item: dict) -> int:
        n = 0
        for cid, mid in (item.get("msgs") or {}).items():
            try:
                ch = self.get_channel(int(cid)) or await self.fetch_channel(int(cid))
                await ch.get_partial_message(int(mid)).delete()
                n += 1
            except discord.HTTPException:
                pass
        return n

    async def news_split(self) -> int:
        """前の「1枚に一覧」のお知らせを、1件ずつの投稿に移す（起動時・1回だけ・通知はしない）。古い順に送る（新しいものが下）。
        二重に入っていた同じお知らせは1つにする。前の通知だけのメッセージ（news_ping）は消す。戻り値は送った件数。"""
        if not self.news_channel_ids():
            return 0
        items = support.news_dedupe(self.settings.get("news") or [])
        todo = [x for x in items if not x.get("msgs")]
        if not todo and not self.settings.get("news_ping"):
            return 0
        sent = 0
        for x in reversed(todo):          # 古い順
            if await self.news_post(x, ping=False):
                sent += 1
        self.settings.set("news", items)
        for cid, mid in (self.settings.get("news_ping") or {}).items():   # 前の「新しいお知らせ」だけの通知メッセージ
            try:
                ch = self.get_channel(int(cid)) or await self.fetch_channel(int(cid))
                await ch.get_partial_message(int(mid)).delete()
            except discord.HTTPException:
                pass
        self.settings.set("news_ping", {})
        if sent:
            log.warning("free: お知らせ %d件を1件ずつの投稿に移しました", sent)
        return sent

    # ---- 書き込み禁止（一度オンにしたら、あとから作られた公開チャンネルにも効かせる）
    def verified_role(self, guild):
        rid = support.verify_role_id(guild, self.settings)
        return guild.get_role(rid) if (rid and self.settings.get("verify_gate")) else None

    def verify_channels(self) -> set[int]:
        return {cid for cid, _m, kind in self.panels.all() if kind == "verify"}

    async def lock_public(self, guild) -> tuple[int, int, list[str]]:
        res = await support.lock_all(guild, self.cfg.owners, set(self.tickets.ids()) | self.open_channel_ids(), self.verified_role(guild),
                                     thread_ids={c for c, _m, k in self.panels.all() if k == "ai"})
        self.settings.set("lock_public", True)
        return res

    async def on_guild_channel_create(self, channel):
        """あとから作られたチャンネルにも、書き込み禁止・認証の隠しを自動で効かせる（チケットは対象外）。"""
        if channel.id in self.tickets.ids() or channel.name in self._open_names or channel.id in self.open_channel_ids():
            return   # チケット・書き込めるチャンネル（雑談など）は締めない
        guild = channel.guild
        try:
            keep = await support.keep_list(guild, self.cfg.owners)   # 管理者＋ボットのロール
            if self.settings.get("lock_public") and support.is_public(channel, guild.default_role):
                await support.lock_channel(channel, guild, keep)
                log.warning("free: 新しい公開チャンネル #%s を書き込み禁止にしました", channel.name)
            role = self.verified_role(guild)
            if role is not None and support._gateable(channel) and channel.permissions_for(guild.default_role).view_channel:
                await support.gate_channel(channel, guild, role, keep)
                log.warning("free: 新しいチャンネル #%s を認証済みの人だけに見せます", channel.name)
        except discord.HTTPException:
            log.exception("free: auto lock/gate failed (#%s)", channel.name)

    async def on_guild_role_create(self, role):
        """ボットが新しく入った（ボットのロールができた）→ 締めているチャンネルでも、そのボットが見られて・書けるようにする。"""
        if not role.is_bot_managed():
            return
        await self.open_for_bots(role.guild, f"新しいボットのロール @{role.name}")

    async def open_bots_on_boot(self) -> None:
        """起動のたびに1回：締めたチャンネルにボットのロールの例外が足りていなければ足す（足りていれば何も変えない）。"""
        gid = int(self.cfg.guild_id or 0)
        if gid and (self.settings.get("lock_public") or self.settings.get("verify_gate")):
            guild = self.get_guild(gid)
            if guild is not None:
                await self.open_for_bots(guild, "起動時の確認")

    async def open_for_bots(self, guild, why: str = "") -> None:
        """書き込み禁止・認証の隠しをかけたチャンネルに、ボットのロールの例外だけを足す（もう足してあれば何もしない）。
        ※ ここでは lock_all・gate_all を呼ばない（だれかから隠す・止める変更は、管理パネルのボタンを押したときだけ）。"""
        try:
            role = guild.get_role(support.verify_role_id(guild, self.settings))
            n = await support.allow_bots(guild, role, self.tickets.ids())
            log.warning("free: 締めたチャンネルでボットを通す例外を確かめました（%s・%d件を変更）", why or "起動時", n)
        except discord.HTTPException:
            log.exception("free: open for bots failed")

    # ---- 認証
    async def verify_begin(self, interaction: discord.Interaction):
        import random
        role = interaction.guild.get_role(support.verify_role_id(interaction.guild, self.settings)) if interaction.guild else None
        if role is not None and role in getattr(interaction.user, "roles", []):
            return await interaction.response.send_message("✅ もう認証済みです。", ephemeral=True)
        code = "".join(random.choice("123456789") for _ in range(4))
        await interaction.response.send_modal(support.VerifyModal(code))

    async def verify_finish(self, interaction: discord.Interaction, typed: str, code: str):
        if not support.answer_ok(typed, code):
            return await interaction.response.send_message("⚠️ 数字が違います。もう一度「✅ 認証する」を押してください。", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            role = await support.ensure_role(interaction.guild, self.settings)
            await interaction.user.add_roles(role, reason="TN SHOP: 認証")
        except discord.Forbidden:
            return await interaction.followup.send(
                "⚠️ ロールを付けられませんでした（ボットのロールが「認証済み」より下にあります）。管理者にお伝えください。", ephemeral=True)
        await interaction.followup.send("✅ 認証しました！ほかのチャンネルが見えるようになります。", ephemeral=True)

    async def gate(self, guild) -> str:
        skip = self.verify_channels()
        if not skip:
            return "⚠️ 先に、認証用のチャンネルで `/setup`（✅ 認証）を実行して認証パネルを置いてください（置かないと、だれも何も見えなくなります）。"
        role = await support.ensure_role(guild, self.settings)
        changed, same, failed = await support.gate_all(guild, role, self.cfg.owners, skip | self.tickets.ids())
        self.settings.set("verify_gate", True)
        msg = (f"🔐 未認証の人には隠しました：**{changed}件**（もともと {same}件）\n"
               f"認証パネルのチャンネル（{len(skip)}件）だけは、だれでも見えます。新しく作るチャンネルにも自動で効きます。")
        if failed:
            msg += "\n⚠️ 変えられなかったチャンネル：" + "、".join(f"#{n}" for n in failed[:20])
        return msg

    async def ungate(self, guild) -> str:
        role = guild.get_role(support.verify_role_id(guild, self.settings))
        self.settings.set("verify_gate", False)
        if role is None:
            return "隠していたチャンネルはありません。"
        n = await support.ungate_all(guild, role)
        return f"🔓 隠すのをやめました：{n}件（だれでも見えるように戻しました）。認証パネルとロールはそのまま残っています。"

    # ---- お問い合わせ（AI）
    QA_LIMIT, QA_WINDOW, QA_KEEP = 12, 600, 1800   # 10分で12問まで（前のお店と同じ）・会話は30分で忘れる

    async def qa_ask(self, interaction: discord.Interaction, question: str):
        if self.is_blocked(interaction.user.id):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        uid, now = interaction.user.id, time.time()
        hits = [t for t in self._qa_hits.get(uid, []) if now - t < self.QA_WINDOW]
        if len(hits) >= self.QA_LIMIT:
            return await interaction.followup.send("質問が続いています。少し時間をおいてからお試しください。", ephemeral=True)
        self._qa_hits[uid] = hits + [now]
        last, hist = self.qa_hist.get(uid, (0.0, []))
        if now - last > self.QA_KEEP:
            hist = []
        text = await asyncio.to_thread(qa.answer, self.free.A, self.free, uid, question, hist, self.active.get(uid))
        hist = (hist + [{"role": "user", "text": question}, {"role": "assistant", "text": text}])[-12:]
        self.qa_hist[uid] = (now, hist)
        await interaction.followup.send(f"💬 **質問**：{question[:150]}\n\n{text}"[:2000], ephemeral=True, view=qa_followup_view())

    # ---- 実績・感想
    async def show_records(self, interaction: discord.Interaction, shop: str | None = None):
        e = await asyncio.to_thread(record_list_embed, shop)
        await interaction.response.send_message(embed=e, ephemeral=True)

    REVIEW_SAVE_TRIES = 2   # 保存がこの回数続けて失敗したら、書けなかった人にも結果を渡す（お店の不調で止めない。Web と同じ）
    REVIEW_REJECT_TRIES = 3   # 同じ注文の感想がこの回数弾かれたら、書き方のコツとチケットの案内を出す（結果は感想が通るまで渡さない）

    async def result_view(self, uid: int, key: str, shop: str, secret: str, must_review: bool = True):
        """完了した結果の渡し方。感想がまだなら、書いてから結果を出す（管理者・もう書いた人は、そのまま見られる）。"""
        need = must_review and not self.free.unlimited(uid) and not await asyncio.to_thread(self.reviewed, key)
        v = discord.ui.View(timeout=None)
        if need:
            v.add_item(review_button(key, shop, reveal=secret, label="⭐ 感想を書いて結果を受け取る"))
            return REVIEW_FIRST, v

        async def show(ia):
            await ia.response.send_message(secret[:1900], ephemeral=True)
        b = discord.ui.Button(label="🔑 結果を見る", style=discord.ButtonStyle.success)
        b.callback = show
        v.add_item(b)
        if must_review and not await asyncio.to_thread(self.reviewed, key):   # 管理者は任意で書ける
            v.add_item(review_button(key, shop))
        return "✅ 完了しました！", v

    def pending_review(self, uid: int) -> tuple[str, str, str] | None:
        """まだ感想を書いていない、完了したゲームの代行（いちばん新しい1件）。(key, 部門, 内容の要約)。無ければ None。
        「感想を書くまで次の注文に進めない」に使う（2026-12-01。ツムツムは受け取るものが無く、感想を書かずに終わる人が多かった）。
        管理者・チケット等の商品・REVIEW_GATE_DAYS より前の注文は対象外。"""
        if self.free.unlimited(uid):
            return None
        since = time.time() - REVIEW_GATE_DAYS * 86400
        for r in self.free.recent_orders(uid, 20):
            if r.get("state") != "done" or r.get("product") or float(r.get("created") or 0) < since:
                continue
            if self.reviewed("dc:" + r["order"]):
                continue
            shop = r.get("shop") if r.get("shop") in ("tsum", "puni") else "nyanko"
            return "dc:" + r["order"], shop, str(r.get("summary") or "")
        return None

    def reviewed(self, key: str) -> bool:
        """その注文の感想がもうあるか。感想は「実行の番号」でも「注文の番号」でも書かれる（どの画面から開いたかで変わる）ので、
        両方を見る（片方で書いたのに、もう片方の画面でまた書かされて実績が二重になるのを防ぐ）。"""
        if records.has(key):
            return True
        ident = key.removeprefix("dc:")
        o = self.free.order_of_job(ident)          # ident が実行の番号 → その注文
        if o:
            return records.has("dc:" + o["order"])
        o = self.free.order(ident)                 # ident が注文の番号 → その実行
        return bool(o and o.get("job_id") and records.has("dc:" + str(o["job_id"])))

    def secret_for(self, uid: int, key: str) -> str | None:
        """感想ボタンから：その人の注文の結果の文（他人の注文・まだ終わっていない注文なら None）。key は "dc:<ジョブID/注文ID>"。"""
        ident = key.removeprefix("dc:")
        o = self.free.order_of_job(ident)
        mo = self.free.my_order(uid, o["order"] if o else ident)
        if mo is None:
            return None
        if o:   # ジョブの番号のとき：実行の記録が残っていればそれを使う
            st = self.free.status(uid, ident)
            if st and (st.get("status") == "done" or core.has_delivery(st)):
                return core.result_text(st) + core.coupon_line(o)
        res = mo.get("result") or {}
        if mo.get("state") != "done" or not res:
            return None
        if res.get("product") == "boku":   # ボク殺3の新規作成：結果（新しいID・パスワード）は暗号化ストアから出す（台帳には無い）
            cred = self.boku_creds.get(str(res.get("ref") or ""))
            outcome = (cred or {}).get("outcome") or {}
            if outcome.get("ok") and outcome.get("user_id"):
                return boku_mod.new_secret_text(outcome) + core.coupon_line(mo)
            return None
        return core.result_text({"result": res}) + core.coupon_line(mo)

    async def review_submit(self, interaction: discord.Interaction, key: str, shop: str, star: str, body: str,
                            reveal: str | None = None, lookup: bool = False):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if lookup and not reveal:
            reveal = await asyncio.to_thread(self.secret_for, interaction.user.id, key)
            if reveal is None:   # 見つからない（他人の注文など）→ 感想だけ受け付け、結果は「自分の状況」から
                lookup = False
        n = int(star) if star.strip().isdigit() else 0
        ok, why, clean = await asyncio.to_thread(records.check, self.free.A, n, body)
        if not ok:
            tries = self._review_rejects.get(key, 0) + 1
            self._review_rejects[key] = tries
            v = discord.ui.View(timeout=None)   # 感想は必須：通るまで結果は渡さない（何度でも書き直せる）
            v.add_item(review_button(key, shop, reveal, label="⭐ もう一度書く"))
            hint = ("\n💡 どこが良かったか・速さ・また使いたいか などを、具体的に20文字以上で書くと通りやすいです。"
                    "どうしても通らないときは「🎫 チケット」で管理者にご相談ください。") if tries >= self.REVIEW_REJECT_TRIES else ""
            return await interaction.followup.send(f"⚠️ {why}{hint}", ephemeral=True, view=v)
        try:
            saved = await asyncio.to_thread(records.add, key, shop, n, clean)
        except Exception:  # noqa: BLE001  保存の不調（台帳が書けない等）
            log.exception("free: review save failed")
            fails = self._review_fails.get(key, 0) + 1
            self._review_fails[key] = fails
            if reveal and fails >= self.REVIEW_SAVE_TRIES:
                if shop == "ai":   # 感想は保存できなかったが、払った回数は渡す（感想なしで足す）
                    for o in await asyncio.to_thread(self.free.recent_orders, interaction.user.id, 30):
                        res = o.get("result")
                        if o["order"] == key.removeprefix("dc:") and o.get("product") == "ai" and o.get("state") == "done" \
                                and isinstance(res, dict):
                            self.ai_store.grant(o["order"], interaction.user.id, str(res.get("plan") or ""),
                                                int(res.get("turns") or 0), int(res.get("files") or 0))
                return await interaction.followup.send("感想を保存できませんでしたが、結果をお渡しします。\n\n" + reveal[:1800], ephemeral=True)
            v = discord.ui.View(timeout=None)
            v.add_item(review_button(key, shop, reveal, label="⭐ もう一度書く"))
            return await interaction.followup.send("⚠️ 感想を保存できませんでした。少し待ってもう一度お試しください。", ephemeral=True, view=v)
        if shop == "ai":   # AI の回数は、感想を書いたこのときに足す（結果の文より先に）
            await asyncio.to_thread(self.ai_sync, interaction.user.id)
        head = "⭐ ありがとうございます！感想は実績に載ります。" if saved else "この注文の感想は、もういただいています。ありがとうございました！"
        await interaction.followup.send(head + ("\n\n" + reveal[:1800] if reveal else ""), ephemeral=True)
        if saved:
            try:
                name = community.member_label(interaction.user)   # 匿名にはできない（2026-12-07〜）
                item = await asyncio.to_thread(self.review_item, key, shop)
                await asyncio.to_thread(records.set_author, key, interaction.user.id, name, item)
                await self.post_review(key)
            except Exception:  # noqa: BLE001  投稿できなくても感想は保存済み（パネルの合計には入る）
                log.exception("free: review post failed")
            await self.refresh_panels({"record"})

    def review_item(self, key: str, shop: str) -> str:
        """その感想の注文で「何を頼んだか」。受け渡しのときの控え → 注文の要約 → 部門の名前 の順。"""
        m = records.meta(key)
        if m["item"]:
            return m["item"]
        ident = key.removeprefix("dc:")
        o = self.free.order_of_job(ident) or self.free.order(ident)
        if o and o.get("summary"):
            return records.clean_item(o["summary"])
        return records.LABELS.get(shop, "").split(" ", 1)[-1] + "代行"

    async def post_review(self, key: str) -> bool:
        """実績チャンネル（実績パネルのあるチャンネル）に、その感想を1件の投稿として出す（同じ感想は1回だけ）。"""
        r = await asyncio.to_thread(records.get, key)
        m = await asyncio.to_thread(records.meta, key)
        ch = self._panel_channel("record")
        if r is None or m["posted"] or ch is None:
            return False
        st = await asyncio.to_thread(records.summary)
        msg = await ch.send(embed=record_post_embed(r, m, st, HOME_WHERE), allowed_mentions=discord.AllowedMentions.none())
        await asyncio.to_thread(records.mark_posted, key, msg.id)
        await self.x_shop_post("review", xpromo.review_text(records.stars(r["stars"]), r["stars"], r["text"], m.get("name") or records.ANON,
                                                           m.get("item") or records.LABELS.get(r["shop"], ""), r["when"], self.x_invite_url()))
        return True

    # ---- 注文を始める（パネルのボタン）
    def is_blocked(self, uid: int) -> bool:
        return uid in admin.blocked_ids(self)

    def login_wait_text(self, uid: int) -> str:
        mins = self.login_guard.wait_minutes(uid)
        return (f"⏳ ログインの失敗が続いたため、ツムツム・ぷにぷにのご注文は **あと約{mins}分** お待ちください。\n"
                "短い時間に何度もログインすると、LINE やゲーム側にアクセスを止められ、さらにログインしにくくなるためです。"
                "メールアドレス・パスワードをもう一度ご確認のうえ、時間をおいてお試しください。") if mins else ""

    async def begin(self, interaction: discord.Interaction, game: str):
        uid = interaction.user.id
        if self.is_blocked(uid):
            return await interaction.response.send_message(BLOCKED_MSG, ephemeral=True)
        pend = await asyncio.to_thread(self.pending_review, uid)
        if pend:   # 前の代行の感想を書くまで、次の注文に進めない
            key, shop, summary = pend
            v = discord.ui.View(timeout=None)
            v.add_item(review_button(key, shop, label="⭐ 前回の感想を書く"))
            return await interaction.response.send_message(
                f"⭐ **前回のご注文の感想がまだです**（{core.GAME_LABELS.get(shop, '')}・{summary[:50]}）\n"
                "感想を書いていただくと、次のご注文に進めます（星1〜5・20文字以上）。\n"
                "書き終わったら、もう一度「🎮 注文する」を押してください。", view=v, ephemeral=True)
        if game in ("tsum", "puni") and not self.free.unlimited(uid) and self.login_wait_text(uid):
            return await interaction.response.send_message(self.login_wait_text(uid), ephemeral=True)
        if admin_ops.paused_shop(game) and not self.free.unlimited(uid):
            return await interaction.response.send_message(
                "⏸ " + (admin_ops.paused_message() or f"{core.GAME_LABELS[game]}は、ただいま受付を一時停止しています。再開までお待ちください。"),
                ephemeral=True)
        used = core.FREE_MAX > 0 and not self.free.unlimited(uid) and self.free.store.used_today(uid)
        if not used:   # ふつうはここ（確認なしですぐ返事できる）
            return await interaction.response.send_message(f"{core.GAME_LABELS[game]} のメニューを選んでください。"
                                                           + ("\n" + TSUM_HEART_NOTE if game == "tsum" else "")
                                                           + "\n-# メニューの下の小さい値段は1件分（割引・クーポンの前）。合計は確認の画面で出ます。",
                                                           view=build_wizard(self, game), ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)   # Kyash の確認を待つので先に返事
        if not await asyncio.to_thread(self.free.pay_ready):            # 無料は使い切り・支払いもまだ → 進めない
            return await interaction.followup.send(
                "今日の無料はもう使いました（日本時間0時に戻ります）。有料のお支払いは準備中です。", ephemeral=True)
        await interaction.followup.send(f"{core.GAME_LABELS[game]} のメニューを選んでください。\n"
                                        "（今日の無料は使用済みのため、有料（Kyash・PayPay）になります）",
                                        view=build_wizard(self, game), ephemeral=True)

    # ---- 金額を出して確認へ（金額は直接計算。注文はまだ作らない）
    async def quote_and_confirm(self, interaction: discord.Interaction, wizard: Wizard, body: dict):
        await interaction.response.defer(ephemeral=True, thinking=True)
        amount = await asyncio.to_thread(self.free.price, body)
        if amount is None:
            return await interaction.followup.send("⚠️ 金額を計算できませんでした。選び直してお試しください。", ephemeral=True)
        if self.free.free_eligible(interaction.user.id, amount):
            why = ("👑 **管理者なので無料**（何度でも）" if self.free.unlimited(interaction.user.id)
                   else "🎁 **今日の1回分で無料**")
            return await interaction.followup.send(
                f"内容を確認してください。\n金額：**{amount:,}円** → {why}になります。\n"
                "よければ下のボタンを押してください。", ephemeral=True, view=ConfirmView(self, body))
        # 100円超・2回目以降 → Kyash で支払う
        if not self.free.pay_ready():
            return await interaction.followup.send(PAID_SOON.format(amount=amount), ephemeral=True)
        q = await asyncio.to_thread(self.free.quote, interaction.user.id, body)
        if not await show_quote(self, interaction, body, q):   # エラー・前の支払いを充てる・すでに実行に入った、は表示済み
            return
        note = "（今日の無料は対象外）" if core.FREE_MAX > 0 else ""
        await interaction.followup.send(
            (f"💳 この注文は 通常 {amount:,}円 → **{q.amount:,}円**（割引後）です{note}。\n" if q.amount < amount else
             f"💳 この注文は **{q.amount:,}円** です{note}。\n") +
            "**お支払いの手順**\n" + pay_steps(self.free, q.amount, "入金を確認でき次第、自動で実行します。", order=q.order),
            ephemeral=True, view=PayView(self, q.order, q.amount, body))

    # ---- 状況の表示（本人だけ・押して引き出す）
    async def show_my_status(self, interaction: discord.Interaction):
        uid = interaction.user.id
        active = self.active.get(uid)
        if active:
            kind, ident = active
            if kind == "order":
                return await self.render_order(interaction, ident)
            return await self.render_job(interaction, ident)
        await interaction.response.defer(ephemeral=True, thinking=True)
        rows = [r for r in await asyncio.to_thread(self.free.recent_orders, uid, 10) if r["state"] in ORDER_STATE_JA]
        if not rows:
            return await interaction.followup.send("いま進行中・最近の注文はありません（完了から日数がたった注文は表示されません）。",
                                                   ephemeral=True)
        await interaction.followup.send("📜 **あなたの最近の注文**です。選ぶと、状況や結果をもう一度表示します。", ephemeral=True,
                                        view=MyOrdersView(self, rows))

    async def show_mypage(self, interaction: discord.Interaction):
        """👤 マイページ：注文・クーポン・AI の残り・招待・チケットを1画面で（本人だけ）。"""
        await interaction.response.defer(ephemeral=True, thinking=True)
        text, orders = await asyncio.to_thread(mypage.page_text, self, interaction.user.id, ORDER_STATE_JA,
                                               interaction.guild or self._guild())
        await interaction.followup.send(text, ephemeral=True, view=MyPageView(self, orders),
                                        allowed_mentions=discord.AllowedMentions.none())

    async def retry_order(self, interaction: discord.Interaction, order_id: str):
        """支払い済み（または無料）で、前回止まった注文を、払い直さずにもう一度実行する。"""
        await interaction.response.defer(ephemeral=True, thinking=True)
        uid = interaction.user.id
        o = await asyncio.to_thread(self.free.order, order_id)
        if o and o.get("shop") in ("tsum", "puni") and not self.free.unlimited(uid) and self.login_wait_text(uid):
            return await interaction.followup.send(self.login_wait_text(uid), ephemeral=True)
        kind, job, msg, _data = await asyncio.to_thread(self.free.retry, uid, order_id)
        if kind == "done" and job:
            self.active[uid] = ("job", job)
            self.watch_job(uid, job)   # 裏で進み具合を見張って、変わるたびに DM
            return await interaction.followup.send("🔁 もう一度実行を始めました（お支払いはそのままです）。進み具合は DM でお知らせします（「🔄 状況を見る」でも見られます）。",
                                                   ephemeral=True, view=StatusView(self))
        if kind == "done":
            self.active[uid] = ("order", order_id)
            return await interaction.followup.send("🔁 受け付けました。「🔄 状況を見る」で確認してください。", ephemeral=True, view=StatusView(self))
        v = discord.ui.View(timeout=None)
        v.add_item(OrderTicketButton(order_id))
        await interaction.followup.send(f"⚠️ {msg}\n少し待ってからもう一度押すか、下のボタンで管理者にご相談ください。", ephemeral=True, view=v)

    async def _reply(self, interaction: discord.Interaction, content: str, **kw):
        """先に defer していれば followup、まだなら普通の返事（どちらも本人だけに見える）。"""
        kw.setdefault("ephemeral", True)
        if interaction.response.is_done():
            return await interaction.followup.send(content, **kw)
        return await interaction.response.send_message(content, **kw)

    async def render_order(self, interaction: discord.Interaction, order_id: str):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)   # 3秒以内に返事
        o = await asyncio.to_thread(self.free.my_order, interaction.user.id, order_id)
        if o is None:
            self.active.pop(interaction.user.id, None)
            return await self._reply(interaction, "注文が見つかりません（期限切れの可能性）。パネルからやり直してください。", ephemeral=True)
        state = o.get("state")
        if o.get("job") and state == "started":           # 実行に入った → ジョブの状況へ
            self.active[interaction.user.id] = ("job", o["job"])
            self.watch_job(interaction.user.id, o["job"])   # 見張っていなければ、ここから DM を再開（再起動後など）
            return await self.render_job(interaction, o["job"])
        if state == "done" and isinstance(o.get("result"), dict) and (o["result"].get("coupon") or o["result"].get("product")):
            self.active.pop(interaction.user.id, None)
            return await self.send_product(interaction, order_id, o["result"])
        if state == "paid":
            shop = order_game(await asyncio.to_thread(self.free.order, order_id))
            return await self._reply(interaction,
                "💡 この注文は、お支払い済み（または無料）で、まだ実行していないか、前回うまくいかなかった注文です。払い直しは不要です。"
                + failed_help(o.get("amount") or 0, shop), ephemeral=True, view=failed_view(self, order_id, shop, status=False))
        if state == "done":
            self.active.pop(interaction.user.id, None)
            res = o.get("result") or {}
            secret = (core.result_text({"result": res}) if res else "完了しました。") + core.coupon_line(o)
            shop = "tsum" if o.get("tsum") else "puni" if o.get("puni") else "nyanko"
            # 受け取るものが無い注文（ツムツムのコインなど）も、完了したら感想を書いてもらう（以前は感想の欄が出なかった）
            head, v = await self.result_view(interaction.user.id, "dc:" + order_id, shop, secret, must_review=True)
            return await self._reply(interaction, head, ephemeral=True, view=v)
        if state == "unpaid":
            amount = int(o.get("amount") or 0)
            return await self._reply(interaction, 
                f"まだお支払いが確認できていません（{amount:,}円）。下のボタンからお支払いください。",
                ephemeral=True, view=PayView(self, order_id, amount))
        if state == "dead":
            self.active.pop(interaction.user.id, None)
            return await self._reply(interaction, 
                "自動では入金を確認できませんでした。お支払い済みなら、注文番号を管理者にお伝えください。", ephemeral=True)
        return await self._reply(interaction, 
            "⏳ 入金を確認中です（自動で確認します）。少し待って、もう一度「🔄 状況を見る」を押してください。",
            ephemeral=True, view=StatusView(self))

    async def render_job(self, interaction: discord.Interaction, job_id: str):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)   # 3秒以内に返事
        st = await asyncio.to_thread(self.free.status, interaction.user.id, job_id)
        if st is None:
            o = await asyncio.to_thread(self.free.order_of_job, job_id)
            if o:   # 実行の記録は消えたが、注文は残っている（再起動など）→ 注文から見せる
                self.active[interaction.user.id] = ("order", o["order"])
                return await self.render_order(interaction, o["order"])
            self.active.pop(interaction.user.id, None)
            return await self._reply(interaction,
                "見つかりませんでした（終了したか、サーバーが再起動した可能性）。「🔄 自分の状況」から最近の注文を選んでください。", ephemeral=True)
        status = st.get("status")
        cap = st.get("captcha") or {}
        if status in ("running", "queued") and cap.get("id"):
            async def press(ia):
                await ia.response.send_modal(CaptchaModal(self, job_id, cap["id"]))
            img = str(cap.get("image") or "")
            data = base64.b64decode(img.split(",", 1)[-1]) if img else b""
            v = discord.ui.View(timeout=int(cap.get("wait") or 180) + 30)
            b = discord.ui.Button(label="文字を入力", style=discord.ButtonStyle.primary)
            b.callback = press
            v.add_item(b)
            extra = {"file": discord.File(io.BytesIO(data), "captcha.png")} if data else {}
            return await self._reply(interaction, "🔐 画像認証が出ました。画像の文字を入力してください。", ephemeral=True, view=v, **extra)
        if status in ("done", "cancelled", "error") or core.has_delivery(st):
            self.active.pop(interaction.user.id, None)
            owner = self.free_jobs.pop(job_id, None)
            o = await asyncio.to_thread(self.free.order_of_job, job_id)
            if status == "done" or core.has_delivery(st):
                shop = st.get("mode") if st.get("mode") in ("tsum", "puni") else "nyanko"
                head, v = await self.result_view(interaction.user.id, "dc:" + job_id, shop,
                                                 core.result_text(st) + core.coupon_line(o), must_review=True)
                if status != "done":
                    head = "⚠️ 途中で止まりましたが、受け取れる情報があります。"
                return await self._reply(interaction, head, ephemeral=True, view=v)
            note = ""
            if owner is not None and not self.free.unlimited(owner):   # 無料で始めて何も渡せなかった → 今日の1回を戻す
                self.free.store.give_back(owner)
                note = "\n今回は回数に数えていません。もう一度お試しいただけます。"
            kw = {}
            if o and o["state"] in ("paid", "started", "starting") and int(o["amount"]) > 0:   # 払ってもらった注文はやり直せる
                kw["view"] = failed_view(self, o["order"], order_game(o), status=False)
                note += "\nお支払いはそのまま有効です（払い直しは不要）。" + failed_help(o["amount"], order_game(o))
            return await self._reply(interaction, f"❌ 実行できませんでした。\n理由：{str(st.get('error') or '不明')[:400]}{note}",
                                     ephemeral=True, **kw)
        # まだ実行中
        step, total = int(st.get("step") or 0), int(st.get("total") or 1)
        fill = round(10 * step / max(total, 1))
        bar = "▰" * fill + "▱" * (10 - fill)
        logs = [str(x) for x in (st.get("log") or [])][-3:]
        pos = st.get("queue_position")
        head = f"⏳ 順番待ち（{pos}番目）" if status == "queued" and pos else f"⚙️ 実行中 {bar} {step}/{total}"
        body = "\n".join(f"> {x[:150]}" for x in logs)
        view = StatusView(self)
        if status == "running" and st.get("mode") == "puni":   # 周回は、お客さんが途中で終わらせられる（済んだ分はそのまま）
            stop = discord.ui.Button(label="⏹ 周回をここで終わらせる", style=discord.ButtonStyle.danger)

            async def press(ia):
                await ia.response.defer(ephemeral=True, thinking=True)
                err = await asyncio.to_thread(self.free.stop_job, ia.user.id, job_id)
                await ia.followup.send(err and f"⚠️ {err}" or "⏹ いまの1周が終わったところで終了します。少し待って「🔄 状況を見る」を押してください。",
                                       ephemeral=True, view=StatusView(self))
            stop.callback = press
            view.add_item(stop)
        await self._reply(interaction, f"{head}\n{body}\nもう一度「🔄 状況を見る」で更新できます。", ephemeral=True, view=view)


# ================================================================ お店の本体から起動する
def start(app_module) -> threading.Thread | None:
    cfg = load_config()
    if not cfg:
        return None
    try:   # ログを本人だけ読める形にし、大きいものは退避（2026-12-06 セキュリティ）
        from discord_free import console as _console
        did = _console.secure_logs()
        if did:
            log.warning("free: ログを整理しました（%s）", "・".join(did))
    except Exception:  # noqa: BLE001
        log.exception("free: secure logs failed")
    base = os.environ.get("PAYPAY_DATA_DIR", "instance/paypay")
    free = core.Free(app_module, core.DailyStore(os.path.join(base, "discord_free.json")), cfg.owners,
                     core.UserIndex(os.path.join(base, "discord_free_users.json")))
    panels = core.PanelStore(os.path.join(base, "discord_free_panels.json"))
    tickets = support.TicketStore(os.path.join(base, "discord_free_tickets.json"))
    settings = support.Settings(os.path.join(base, "discord_free_settings.json"))

    def run():
        delay = 5
        while True:
            try:
                asyncio.run(_serve(free, cfg, panels, tickets, settings))
                return
            except discord.LoginFailure:
                log.error("Discord のトークンが正しくありません（DISCORD_SHOP_TOKEN）。ボットは起動しません")
                return
            except discord.PrivilegedIntentsRequired:
                if MEMBERS_INTENT["on"]:
                    MEMBERS_INTENT["on"] = False   # 入退室ログは動かない（ほかはそのまま）
                    log.warning("free: SERVER MEMBERS INTENT がオフなので、外してつなぎ直します（入退室ログは止まります）")
                    continue
                if CONTENT_INTENT["on"]:
                    CONTENT_INTENT["on"] = False   # コンソールはボタン入力だけで動かす
                    log.warning("free: MESSAGE CONTENT INTENT がオフなので、外してつなぎ直します（コンソールは「⌨️ 入力」ボタンで使えます）")
                    continue
                raise
            except Exception:  # noqa: BLE001
                log.exception("discord free bot stopped; retry in %ss", delay)
            time.sleep(delay)
            delay = min(delay * 2, 300)

    t = threading.Thread(target=run, name="discord-free", daemon=True)
    t.start()
    return t


MEMBERS_INTENT = {"on": True}   # SERVER MEMBERS INTENT（オフなら起動時に断られる → 外してつなぎ直す）
CONTENT_INTENT = {"on": True}   # Developer Portal で MESSAGE CONTENT INTENT がオフなら、起動時に断られる → 外してつなぎ直す


def discord_log_to_stderr() -> None:
    """discord.py は自分のロガーに NullHandler を付けるので、ボタン・プルダウンの処理で起きたエラー（「Ignoring exception in view」）が
    どこにも出ず、押しても応答しない原因が分からなかった（2026-12-07 のイベステのボタン）。警告以上を app.log（標準エラー）に出す。"""
    lg = logging.getLogger("discord")
    if any(getattr(h, "_tnshop", False) for h in lg.handlers):
        return
    h = logging.StreamHandler()
    h._tnshop = True
    h.setLevel(logging.WARNING)
    h.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(levelname)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    lg.addHandler(h)


async def _serve(free: core.Free, cfg, panels: core.PanelStore, tickets: support.TicketStore, settings: support.Settings):
    discord_log_to_stderr()
    from discord_free import vegapro, vegasolo   # 🤝 VEGA Pro／一本化モード
    solo = vegasolo.enabled()
    if solo:   # VEGA のボット1つで、本店（TN SHOP のやり方）と提携サーバーの両方を動かす（TN SHOP のボットは起動しない）
        import dataclasses
        cfg = dataclasses.replace(cfg, token=vegasolo.solo_token(cfg.token))
        bot = vegasolo.VegaSoloBot(free, cfg, panels, tickets, settings)
        log.warning("free: 一本化モード（VEGA_SOLO）で起動します")
    else:
        bot = FreeBot(free, cfg, panels, tickets, settings)
    await asyncio.to_thread(maclink.first_beat, {"bot": "starting"})   # VPS の緊急用ボットが動いていれば、先に切ってもらう
    pro = None
    if vegapro.token() and not solo:   # 🤝 VEGA Pro（VEGA_PRO_TOKEN があるときだけ。同じループで動かし、入れ物を共有する）
        pro = asyncio.create_task(vegapro.run(bot))
    try:
        async with bot:
            await bot.start(cfg.token)
    finally:
        if pro:
            pro.cancel()
