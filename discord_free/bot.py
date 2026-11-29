"""無料代行の Discord ボット（お店の本体の中で動く。DISCORD_FREE_MODE=1 かつ DISCORD_SHOP_TOKEN があるとき）。

- /free-setup（管理者だけ）… いまのチャンネルに「無料代行パネル」を置く。
- パネルのボタン → その人専用の非公開スレッド → メニューを選ぶ → 実行 → 進み具合 → 結果。
- 引継ぎコード・パスワードなどの結果は、スレッドに書かず「結果を見る」ボタンで本人にだけ表示する。
- 1人1日1回（管理者は制限なし）。
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import threading
import time

import discord
from discord import app_commands

import puni_service
import tsum_service
from discord_free import core
from discord_shop.bot import load_config

log = logging.getLogger("discord_free")

POLL_EVERY = 4          # 進み具合を見る間隔（秒）
VIEW_TIMEOUT = 1800     # メニュー選択の画面が効く時間（秒）
DENIED = "この操作は管理者だけができます。"
LIMIT_MSG = "今日の無料代行はもう使いました。日本時間の0時を過ぎたら、また使えます。"
GAMES = {"nyanko": "🐱 にゃんこ大戦争", "tsum": "🟢 ツムツム", "puni": "👻 ぷにぷに"}


def _options(keys, label_of, limit=25):
    return [discord.SelectOption(label=str(label_of(k))[:100], value=str(k)[:100]) for k in list(keys)[:limit]]


# ================================================================ パネル（置きっぱなし）
class PanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _open(self, interaction: discord.Interaction, game: str):
        await interaction.client.open_request(interaction, game)

    @discord.ui.button(label="🐱 にゃんこ大戦争", style=discord.ButtonStyle.primary, custom_id="free:nyanko")
    async def nyanko(self, interaction: discord.Interaction, _b):
        await self._open(interaction, "nyanko")

    @discord.ui.button(label="🟢 ツムツム", style=discord.ButtonStyle.success, custom_id="free:tsum")
    async def tsum(self, interaction: discord.Interaction, _b):
        await self._open(interaction, "tsum")

    @discord.ui.button(label="👻 ぷにぷに", style=discord.ButtonStyle.secondary, custom_id="free:puni")
    async def puni(self, interaction: discord.Interaction, _b):
        await self._open(interaction, "puni")


# ================================================================ メニュー選択（スレッドの中）
class Picker(discord.ui.View):
    """選んだ内容はこの画面が持つ。本人以外は触れない。"""

    def __init__(self, bot: "FreeBot", user_id: int, game: str):
        super().__init__(timeout=VIEW_TIMEOUT)
        self.bot, self.user_id, self.game = bot, user_id, game
        self.sel: dict[str, list[str]] = {}
        self.done = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("これは別の人の画面です。パネルから自分用を開いてください。", ephemeral=True)
            return False
        if self.done:
            await interaction.response.send_message("この画面はもう使えません。", ephemeral=True)
            return False
        return True

    def add_select(self, key: str, placeholder: str, options, multi=True):
        sel = discord.ui.Select(placeholder=placeholder, options=options, min_values=0 if multi else 1,
                                max_values=len(options) if multi else 1)

        async def cb(interaction: discord.Interaction):
            self.sel[key] = list(sel.values)
            await interaction.response.defer()
        sel.callback = cb
        self.add_item(sel)

    def add_button(self, label: str, style, cb):
        b = discord.ui.Button(label=label, style=style)
        b.callback = cb
        self.add_item(b)

    def picked(self, *keys) -> list[str]:
        out: list[str] = []
        for k in keys:
            out += self.sel.get(k, [])
        return out


def nyanko_picker(bot, user_id) -> Picker:
    A = bot.free.A
    v = Picker(bot, user_id, "nyanko")
    subs = list(A.SUBS)
    v.add_select("items", "アイテム（選んだものをMAXに）", _options(A.ITEMS, str))
    split = next((i for i, s in enumerate(subs) if "レジェンド" in s), 15)   # キャラ・ストーリー｜レジェンド以降
    v.add_select("subs1", "キャラ・ストーリー", _options(subs[:split], str))
    v.add_select("subs2", "レジェンド・そのほかのステージ", _options(subs[split:], str))
    v.add_select("others", "そのほか", _options(A.OTHERS, str))

    async def with_code(interaction):
        if not v.picked("items", "subs1", "subs2", "others"):
            return await interaction.response.send_message("先にメニューを1つ以上選んでください。", ephemeral=True)
        await interaction.response.send_modal(NyankoModal(v))

    async def new_account(interaction):
        if not v.picked("items", "subs1", "subs2", "others"):
            return await interaction.response.send_message("先にメニューを1つ以上選んでください。", ephemeral=True)
        await bot.run_request(interaction, v, core.nyanko_body(v.picked("items"), v.picked("subs1", "subs2"), v.picked("others")))

    v.add_button("🔑 引継ぎコードで実行", discord.ButtonStyle.primary, with_code)
    v.add_button("🆕 新しいアカウントで実行", discord.ButtonStyle.secondary, new_account)
    return v


def tsum_picker(bot, user_id) -> Picker:
    v = Picker(bot, user_id, "tsum")
    v.sel["mode"] = ["line"]
    v.add_select("mode", "アカウント（既定：メールアドレスでログイン）",
                 [discord.SelectOption(label=tsum_service.MODE_LABELS[m], value=m, default=(m == "line")) for m in tsum_service.MODES],
                 multi=False)
    v.add_select("menus", "メニュー", _options(core.TSUM_MENUS, tsum_service.menu_label))

    async def go(interaction):
        menus, mode = v.picked("menus"), (v.picked("mode") or ["line"])[0]
        if not menus:
            return await interaction.response.send_message("先にメニューを1つ以上選んでください。", ephemeral=True)
        if core.tsum_needs_login(mode, menus):
            return await interaction.response.send_modal(LoginModal(v, mode))
        await bot.run_request(interaction, v, core.tsum_body(mode, menus))

    v.add_button("▶️ 実行", discord.ButtonStyle.primary, go)
    return v


def puni_picker(bot, user_id) -> Picker:
    v = Picker(bot, user_id, "puni")
    v.add_select("menus", "メニュー（アカウント作成・久垢作成は単独で1件）", _options(core.PUNI_MENUS, puni_service.menu_label))

    async def go(interaction):
        menus = v.picked("menus")
        if not menus:
            return await interaction.response.send_message("先にメニューを1つ以上選んでください。", ephemeral=True)
        if core.puni_needs_login(menus):
            return await interaction.response.send_modal(LoginModal(v, "email"))
        await bot.run_request(interaction, v, core.puni_body(menus))

    v.add_button("▶️ 実行", discord.ButtonStyle.primary, go)
    return v


# ================================================================ 入力フォーム
class NyankoModal(discord.ui.Modal, title="にゃんこ大戦争：引継ぎ"):
    transfer = discord.ui.TextInput(label="引継ぎコード", max_length=64)
    confirm = discord.ui.TextInput(label="暗証番号", max_length=16)
    chars = discord.ui.TextInput(label="解放したいキャラ番号（任意・例 1-10,25）", required=False, max_length=400)

    def __init__(self, picker: Picker):
        super().__init__()
        self.picker = picker

    async def on_submit(self, interaction: discord.Interaction):
        v = self.picker
        body = core.nyanko_body(v.picked("items"), v.picked("subs1", "subs2"), v.picked("others"),
                                str(self.transfer.value), str(self.confirm.value), str(self.chars.value or ""))
        await v.bot.run_request(interaction, v, body)


class LoginModal(discord.ui.Modal):
    login = discord.ui.TextInput(label="ログインID", max_length=160)
    password = discord.ui.TextInput(label="パスワード", max_length=160)

    def __init__(self, picker: Picker, mode: str):
        game = "ツムツム" if picker.game == "tsum" else "ぷにぷに"
        super().__init__(title=f"{game}：ログイン")
        self.picker, self.mode = picker, mode
        if picker.game == "tsum" and mode == "guest":
            self.login.label = "引き継ぎ番号"
        else:
            self.login.label = "メールアドレス"

    async def on_submit(self, interaction: discord.Interaction):
        v = self.picker
        if v.game == "tsum":
            body = core.tsum_body(self.mode, v.picked("menus"), str(self.login.value), str(self.password.value))
        else:
            body = core.puni_body(v.picked("menus"), str(self.login.value), str(self.password.value))
        await v.bot.run_request(interaction, v, body)


class CaptchaModal(discord.ui.Modal, title="画像認証"):
    text = discord.ui.TextInput(label="画像に出ている文字", max_length=32)

    def __init__(self, bot: "FreeBot", user_id: int, job_id: str, captcha_id: str):
        super().__init__()
        self.bot, self.user_id, self.job_id, self.captcha_id = bot, user_id, job_id, captcha_id

    async def on_submit(self, interaction: discord.Interaction):
        err = await asyncio.to_thread(self.bot.free.send_captcha, self.user_id, self.job_id, self.captcha_id, str(self.text.value))
        await interaction.response.send_message(err or "✅ 送りました。続きを進めます。", ephemeral=True)


class OneUserView(discord.ui.View):
    """本人だけが押せるボタン1つ（画像認証の入力・結果の表示）。"""

    def __init__(self, user_id: int, label: str, style, on_press, timeout=VIEW_TIMEOUT):
        super().__init__(timeout=timeout)
        self.user_id = user_id
        b = discord.ui.Button(label=label, style=style)

        async def cb(interaction: discord.Interaction):
            if interaction.user.id != self.user_id:
                return await interaction.response.send_message("本人だけが押せます。", ephemeral=True)
            await on_press(interaction)
        b.callback = cb
        self.add_item(b)


# ================================================================ ボット本体
class FreeBot(discord.Client):
    def __init__(self, free: core.Free, cfg):
        super().__init__(intents=discord.Intents.default())
        self.free, self.cfg = free, cfg
        self.tree = app_commands.CommandTree(self)
        self.active: dict[int, str] = {}   # 利用者 → 実行中のジョブ（1人1件まで）
        self.opening: set[int] = set()

    async def setup_hook(self):
        self.add_view(PanelView())

        @self.tree.command(name="free-setup", description="無料代行パネルを、いまのチャンネルに置く（管理者だけ）")
        async def free_setup(interaction: discord.Interaction):
            if interaction.user.id not in self.cfg.owners:
                return await interaction.response.send_message(DENIED, ephemeral=True)
            if not isinstance(interaction.channel, discord.TextChannel):
                return await interaction.response.send_message("テキストチャンネルで実行してください。", ephemeral=True)
            await interaction.channel.send(
                "## 🎁 TN SHOP 無料代行\n"
                "下のボタンからゲームを選ぶと、**あなた専用の非公開スレッド**ができます。\n"
                "・**完全無料**（お金は一切かかりません）\n"
                "・**1人1日1回**まで（日本時間の0時に戻ります）\n"
                "・引継ぎコードやパスワードは、あなたにしか見えない形でやり取りします",
                view=PanelView())
            await interaction.response.send_message("パネルを置きました。", ephemeral=True)

        if self.cfg.guild_id:
            guild = discord.Object(id=self.cfg.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

    async def on_ready(self):
        log.warning("discord free bot ready as %s（管理者 %d人）", self.user, len(self.cfg.owners))

    # ---- スレッドを開く
    async def open_request(self, interaction: discord.Interaction, game: str):
        uid = interaction.user.id
        if not self.free.unlimited(uid) and self.free.store.used_today(uid):
            return await interaction.response.send_message(LIMIT_MSG, ephemeral=True)
        if uid in self.active:
            return await interaction.response.send_message("実行中のものがあります。終わってからもう一度どうぞ。", ephemeral=True)
        if uid in self.opening:
            return await interaction.response.send_message("いま準備中です。少しお待ちください。", ephemeral=True)
        ch = interaction.channel
        if not isinstance(ch, discord.TextChannel):
            return await interaction.response.send_message("パネルのあるチャンネルで押してください。", ephemeral=True)
        self.opening.add(uid)
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            thread = await ch.create_thread(name=f"{GAMES[game]}｜{interaction.user.display_name}"[:90],
                                            type=discord.ChannelType.private_thread, invitable=False,
                                            auto_archive_duration=1440)
            await thread.add_user(interaction.user)
            picker = {"nyanko": nyanko_picker, "tsum": tsum_picker, "puni": puni_picker}[game](self, uid)
            await thread.send(f"{interaction.user.mention} **{GAMES[game]}** の無料代行です。\n"
                              "メニューを選んでから、下のボタンを押してください（30分で画面が切れます）。", view=picker)
            await interaction.followup.send(f"専用スレッドを作りました → {thread.mention}", ephemeral=True)
        except discord.HTTPException:
            log.exception("free: thread open failed")
            await interaction.followup.send("スレッドを作れませんでした。少し待ってからお試しください。", ephemeral=True)
        finally:
            self.opening.discard(uid)

    # ---- 実行する
    async def run_request(self, interaction: discord.Interaction, picker: Picker, body: dict):
        uid = interaction.user.id
        await interaction.response.defer(ephemeral=True, thinking=True)
        if uid in self.active:
            return await interaction.followup.send("実行中のものがあります。終わるまでお待ちください。", ephemeral=True)
        limited = not self.free.unlimited(uid)
        if limited and not self.free.store.take(uid):
            return await interaction.followup.send(LIMIT_MSG, ephemeral=True)
        job_id, err = await asyncio.to_thread(self.free.start, uid, body)
        if not job_id:
            if limited:
                self.free.store.give_back(uid)   # 始まらなかった回は数えない
            return await interaction.followup.send(f"⚠️ {err}\nメニューや入力を直して、もう一度ボタンを押してください。", ephemeral=True)
        picker.done = True
        picker.stop()
        self.active[uid] = job_id
        # 進み具合は普通のメッセージで出す（操作への返信は15分しか編集できず、長い実行に向かない）
        await interaction.followup.send("✅ 受け付けました。", ephemeral=True)
        try:
            msg = await interaction.channel.send("⏳ 準備しています…")
        except discord.HTTPException:
            self.active.pop(uid, None)
            raise
        asyncio.create_task(self._follow(interaction.channel, msg, uid, job_id, limited))

    async def _follow(self, channel, msg: discord.Message, uid: int, job_id: str, limited: bool):
        last_text, asked = "", set()
        try:
            while True:
                st = await asyncio.to_thread(self.free.status, uid, job_id)
                if st is None:
                    await msg.edit(content="⚠️ 処理が見つからなくなりました（サーバーの再起動など）。もう一度お試しください。")
                    if limited:
                        self.free.store.give_back(uid)
                    return
                cap = st.get("captcha") or {}
                if cap.get("id") and cap["id"] not in asked:
                    asked.add(cap["id"])
                    await self._ask_captcha(channel, uid, job_id, cap)
                status = st.get("status")
                if status in ("done", "error", "cancelled"):
                    await self._finish(channel, msg, uid, st, limited)
                    return
                text = self._progress(st)
                if text != last_text:
                    await msg.edit(content=text)
                    last_text = text
                await asyncio.sleep(POLL_EVERY)
        except Exception:  # noqa: BLE001
            log.exception("free: follow failed")
        finally:
            self.active.pop(uid, None)

    @staticmethod
    def _progress(st: dict) -> str:
        if st.get("status") == "queued":
            pos = st.get("queue_position")
            return f"⏳ 順番待ちです{f'（{pos}番目）' if pos else ''}。自動で始まります。"
        step, total = int(st.get("step") or 0), int(st.get("total") or 1)
        bar = "▰" * round(10 * step / max(total, 1)) + "▱" * (10 - round(10 * step / max(total, 1)))
        logs = [str(x) for x in (st.get("log") or [])][-3:]
        return f"⚙️ 実行中 {bar} {step}/{total}\n" + "\n".join(f"> {x[:150]}" for x in logs)

    async def _ask_captcha(self, channel, uid: int, job_id: str, cap: dict):
        img = str(cap.get("image") or "")
        data = base64.b64decode(img.split(",", 1)[-1]) if img else b""

        async def press(interaction):
            await interaction.response.send_modal(CaptchaModal(self, uid, job_id, cap["id"]))
        wait = int(cap.get("wait") or 180)
        extra = {"file": discord.File(io.BytesIO(data), "captcha.png")} if data else {}
        await channel.send(f"<@{uid}> 🔐 画像認証が出ました。画像の文字を入力してください（{wait}秒以内）。",
                           view=OneUserView(uid, "文字を入力", discord.ButtonStyle.primary, press, timeout=wait + 30), **extra)

    async def _finish(self, channel, msg: discord.Message, uid: int, st: dict, limited: bool):
        delivered = core.has_delivery(st)
        if st.get("status") == "done" or delivered:
            secret = core.result_text(st)

            async def show(interaction):
                await interaction.response.send_message(secret[:1900], ephemeral=True)
            head = "✅ 完了しました！" if st.get("status") == "done" else "⚠️ 途中で止まりましたが、受け取る情報があります。"
            await msg.edit(content=head + "\n下のボタンで結果を表示します（**あなたにしか見えません**）。",
                           view=OneUserView(uid, "🔑 結果を見る", discord.ButtonStyle.success, show, timeout=86400))
            if st.get("status") != "done" and st.get("error"):
                await channel.send(f"理由：{str(st['error'])[:500]}")
        else:
            if limited:
                self.free.store.give_back(uid)   # 何も渡せずに終わった回は数えない
            await msg.edit(content=f"❌ 実行できませんでした。\n理由：{str(st.get('error') or '不明')[:500]}\n"
                                   "今回は回数に数えていません。パネルからもう一度お試しください。")


# ================================================================ お店の本体から起動する
def start(app_module) -> threading.Thread | None:
    cfg = load_config()
    if not cfg:
        return None
    path = os.path.join(os.environ.get("PAYPAY_DATA_DIR", "instance/paypay"), "discord_free.json")
    free = core.Free(app_module, core.DailyStore(path), cfg.owners)

    def run():
        delay = 5
        while True:
            try:
                asyncio.run(_serve(free, cfg))
                return
            except discord.LoginFailure:
                log.error("Discord のトークンが正しくありません（DISCORD_SHOP_TOKEN）。ボットは起動しません")
                return
            except Exception:  # noqa: BLE001
                log.exception("discord free bot stopped; retry in %ss", delay)
            time.sleep(delay)
            delay = min(delay * 2, 300)

    t = threading.Thread(target=run, name="discord-free", daemon=True)
    t.start()
    return t


async def _serve(free: core.Free, cfg):
    bot = FreeBot(free, cfg)
    async with bot:
        await bot.start(cfg.token)
