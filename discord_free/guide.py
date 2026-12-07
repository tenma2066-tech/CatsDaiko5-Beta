"""📖 利用方法パネル（カテゴリ「📌 はじめに」のチャンネル「📖｜利用方法」・2026-12-06）。

はじめての人が、どこで何をすればよいかを1枚で分かるように：①はじめに ②代行の注文の流れ ③そのほかの商品 ④困ったとき ⑤交流 ⑥注意。
各チャンネルへのリンク（<#ID>）は、置いてあるパネルからその場で探す（チャンネルを動かしても、次の更新で正しくなる）。
置いていないパネルの行は出さない。ボタン：👤 マイページ・🔄 自分の状況・💬 AI に質問・🎫 人に相談。
"""
from __future__ import annotations

import discord

COLOR = 0x5865F2
CHANNEL_NAME = "📖｜利用方法"
CATEGORY_HINT = "はじめに"


def _ch(find, kind: str, label: str) -> str | None:
    ch = find(kind)
    return f"{label} <#{ch.id}>" if ch is not None else None


def _join(items, sep="\n") -> str:
    return sep.join(x for x in items if x)


def embed(find) -> discord.Embed:
    """find(kind) → そのパネルが置いてあるチャンネル（無ければ None）。"""
    e = discord.Embed(title="📖 TN SHOP の使い方", color=COLOR, description=(
        "はじめての方へ。代行のご注文から受け取りまで、**ぜんぶこのサーバーの中**でできます。\n"
        "ボタンを押して出てくる画面は**あなたにしか見えません**（引継ぎコードなどもそこでやり取りします）。"))
    start = _join([_ch(find, "verify", "📜 利用規約・✅ 認証（認証は任意）："), _ch(find, "news", "📢 お知らせ："),
                   _ch(find, "status", "📡 いまの対応状況：")])
    e.add_field(name="① はじめに", value=(start + "\n" if start else "") + "-# ご注文の時点で、利用規約に同意したものとみなします。",
                inline=False)
    games = _join([_ch(find, "nyanko", "🐱"), _ch(find, "tsum", "🟢"), _ch(find, "puni", "👻"), _ch(find, "psp", "⚾"),
                   _ch(find, "boku", "👹")], "　")
    e.add_field(name="② 代行の注文の流れ", value=_join([
        "**1.** 代行したいゲームのチャンネルへ" + (f"：{games}" if games else ""),
        "**2.** 「🎮 注文する」→ あなたにしか見えない画面で、メニュー・引継ぎ情報を入れる（送る前に、入れた内容を確かめる画面が出ます）",
        "**3.** お支払い（**Kyash の送金リンク**、または **PayPay**。画面の案内どおりに）。クーポンは「🎟 クーポンを使う」で選べます",
        "**4.** 入金を確認すると**自動で実行**。進み具合は「🔄 自分の状況」と DM でお知らせします",
        "**5.** 完了したら **⭐ 星と感想**を書くと、結果（引継ぎコードなど）を受け取れます"
        + (f"（感想は {find('record').mention} に載ります）" if find("record") is not None else ""),
    ]), inline=False)
    other = _join([_ch(find, "shop", "🛒 チケット・支援："), _ch(find, "ai", "💬 AI に相談（有料）："),
                   _ch(find, "kuji", "🎰 TNくじ："), _ch(find, "vend", "💻 ソースコード：")])
    if other:
        e.add_field(name="③ そのほかの商品", value=other, inline=False)
    help_ = _join([_ch(find, "qa", "💬 AI がすぐ答える："), _ch(find, "ticket", "🎫 人に相談（チケット）：")])
    e.add_field(name="④ 困ったとき", value=_join([
        help_, "注文・クーポン・購入履歴は「👤 マイページ」、実行中の注文は「🔄 自分の状況」（下のボタンからも開けます）",
        "失敗した注文は、直して注文し直すとお支払いが引き継がれます"]), inline=False)
    social = _join([_ch(find, "intro", "🙋 自己紹介："), _ch(find, "market", "🛍️ 売りたいもの："), _ch(find, "wanted", "🔎 買いたいもの："),
                    _ch(find, "invite", "🤝 招待キャンペーン：")])
    if social:
        e.add_field(name="⑤ 交流・おトク", value=social, inline=False)
    e.add_field(name="⚠️ 注意", value=(
        "・引継ぎコード・パスワードは、**ボタンから出る画面だけ**に入れてください（チャンネルや DM に書かない）\n"
        "・お店から DM で引継ぎコード・パスワードを聞くことはありません。管理者を名乗る人にも教えないでください\n"
        "・お支払いの送り直し・二重払いはしないでください\n"
        "・ツムツム・ぷにぷに・プロスピは、IP（つながり）やアカウントの状態によっては失敗することがあります\n"
        "・ツムツムは、ハート無制限または500個以上をおすすめします"), inline=False)
    e.set_footer(text="わからないことは「💬 AI に質問」で、すぐにお答えします。")
    return e


class GuidePanel(discord.ui.View):
    """利用方法パネルのボタン（どれも押した人にだけ表示）。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="👤 マイページ", style=discord.ButtonStyle.primary, custom_id="free:guide:mypage")
    async def mypage(self, interaction: discord.Interaction, _b):
        await interaction.client.show_mypage(interaction)

    @discord.ui.button(label="🔄 自分の状況", style=discord.ButtonStyle.secondary, custom_id="free:guide:status")
    async def status(self, interaction: discord.Interaction, _b):
        await interaction.client.show_my_status(interaction)

    @discord.ui.button(label="💬 AI に質問", style=discord.ButtonStyle.success, custom_id="free:guide:qa")
    async def ask(self, interaction: discord.Interaction, _b):
        from discord_free.bot import QuestionModal
        await interaction.response.send_modal(QuestionModal())

    @discord.ui.button(label="🎫 人に相談", style=discord.ButtonStyle.secondary, custom_id="free:guide:ticket")
    async def ticket(self, interaction: discord.Interaction, _b):
        await interaction.client.ticket_begin(interaction)
