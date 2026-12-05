"""VPS の緊急用ボット：自宅Mac（Discord のお店）が止まっているあいだだけ、同じボットとして Discord につなぐ。

- Mac が止まったと mac_watch が気づいたら start()、Mac から heartbeat が戻ったら stop()（同じトークンを2か所で同時に使わない）。
- やること（注文・代行の実行はできない。データは Mac にある）：
  1. お客さんへの案内：パネルのボタン・フォームを押されたら「メンテ中。復旧したら DM します」と返し、押した人を覚える（復旧時に DM）。
  2. パネルをメンテ表示に：ゲーム・購入・お問い合わせ・チケット・対応状況のパネルの文を「🔧 メンテナンス中」に書き換える
     （ボタンはそのまま）。Mac が戻ると、Mac のボットが起動時に全パネルを元の文に書き直す。
  3. 管理者のコマンド：/emergency（または 🛟 パネルの「🧰 操作メニュー」）→ 状態・お知らせ・対応不可・チケットに加えて、
     基本の操作：メンテ文に一言足す（復旧の見込みなど）・待っているお客さんに DM・このチャンネルのメッセージを消す・
     このチャンネルの書き込みを止める/戻す・タイムアウト・BAN。どれも管理者だけ。やったことは管理者に DM で残す。
  4. チケット：お客さんがチケットに書いたら管理者に DM（📩 印）。新しいチケットも作れる（Mac が戻ったら引き継ぐ）。閉じるもできる。
- Mac が送ってくる「お店の見取り図」（snap：パネル・チケット・管理者・通知チャンネル）だけを使う。
"""
from __future__ import annotations

import asyncio
import datetime
import logging
import os
import threading
import time

import discord

log = logging.getLogger("emergency_bot")
MAINT_KINDS = ("nyanko", "tsum", "puni", "shop", "qa", "ticket", "status")
TICKET_TOPIC = "TN SHOP お問い合わせチケット"
_lock = threading.Lock()
_state: dict = {"bot": None, "loop": None, "thread": None}


def _since(st: dict) -> str:
    t = float(st.get("down_at") or st.get("last") or 0)
    return time.strftime("%m/%d %H:%M", time.localtime(t)) if t else "少し前"


def maint_text(kind: str, since: str, extra: str = "") -> str:
    lines = ["## 🔧 ただいまメンテナンス中です",
             f"お店のサーバーが一時的に止まっています（{since} ごろから）。"]
    if extra:
        lines.append(f"📣 **{extra[:300]}**")
    lines += [
             "・ご注文・状況の確認は、復旧までお待ちください（お支払い済みのご注文は保存されています）。",
             "・ボタンを押していただくと、復旧したときに DM でお知らせします。"]
    if kind in ("ticket", "qa"):
        lines.append("・急ぎのご相談は「🎫」のボタンから管理者に連絡できます。")
    return "\n".join(lines)


def emergency_panel_text(since: str) -> str:
    """管理チャンネルの「🛟 緊急用」パネル（Mac のボットが置いたもの）の見出し。ボタンはそのまま、こちらで受ける。"""
    return ("## 🛟 緊急用（管理者だけ）\n"
            f"🔴 **Mac が止まっています（{since} ごろから）。いまは VPS の緊急用ボットが動いています。**\n"
            "お客さんへの案内・パネルのメンテ表示は自動です。下のボタンで、状態・お知らせ・対応不可・チケットが使えます。\n"
            "Mac が戻ると自動で交代し、このパネルも元に戻ります。")


class EmergencyBot(discord.Client):
    def __init__(self, mw):
        super().__init__(intents=discord.Intents.default())
        self.mw = mw                      # mac_watch モジュール（状態の読み書き）
        self._pinged: dict[int, float] = {}
        self.extra = ""                   # メンテ文に足す一言（管理者が書く。例：復旧は夜9時ごろの見込み）

    # ---- 見取り図
    def snap(self) -> dict:
        return self.mw.state().get("snap") or {}

    def owners(self) -> set[int]:
        return {int(x) for x in self.snap().get("owners") or []}

    def tickets(self) -> dict[int, int]:
        st = self.mw.state()
        out = {int(c): int(u) for c, u in (self.snap().get("tickets") or {}).items()}
        out.update({int(t["channel"]): int(t["user"]) for t in st.get("handoff_tickets") or []})
        return out

    async def on_ready(self):
        log.warning("emergency bot ready as %s", self.user)
        since = _since(self.mw.state())
        n = 0
        for cid, mid, kind in self.snap().get("panels") or []:
            if kind not in MAINT_KINDS and kind != "admin_emergency":
                continue
            try:
                ch = self.get_channel(int(cid)) or await self.fetch_channel(int(cid))
                text = emergency_panel_text(since) if kind == "admin_emergency" else maint_text(kind, since, self.extra)
                await ch.get_partial_message(int(mid)).edit(content=text)
                n += kind != "admin_emergency"
            except discord.HTTPException:
                log.exception("emergency: panel edit failed")
        await self.tell_owners(f"🛟 **緊急用ボット（VPS）が代わりに入りました**。パネル {n}枚をメンテ表示にしました。\n"
                               "管理者のコマンド：`/emergency`（状態・お知らせ・対応不可・チケット）。Mac が戻ると自動で交代します。")

    async def tell_owners(self, text: str) -> None:
        for uid in self.owners():
            try:
                user = self.get_user(uid) or await self.fetch_user(uid)
                await user.send(text[:1900])
            except discord.HTTPException:
                pass

    # ---- ボタン・フォーム・コマンド（Mac のボットの処理は無いので、ここで全部受ける）
    async def on_interaction(self, ia: discord.Interaction):
        try:
            await self._route(ia)
        except Exception:  # noqa: BLE001  つないだ直後でサーバーの情報がまだ無い、など
            log.exception("emergency: interaction failed")
            try:
                msg = "⚠️ うまくいきませんでした。少し待ってから、もう一度お試しください。"
                if ia.response.is_done():
                    await ia.followup.send(msg, ephemeral=True)
                else:
                    await ia.response.send_message(msg, ephemeral=True)
            except Exception:  # noqa: BLE001
                pass

    async def _route(self, ia: discord.Interaction):
        data = ia.data or {}
        uid = ia.user.id
        owner = uid in self.owners()
        if ia.type == discord.InteractionType.application_command:
            if data.get("name") == "emergency" and owner:
                return await ia.response.send_message(self.admin_text(), view=self.admin_view(), ephemeral=True)
            return await self.maint_reply(ia)
        cid = str(data.get("custom_id") or "")
        if ia.type == discord.InteractionType.modal_submit:
            vals = {c["components"][0]["custom_id"]: c["components"][0].get("value", "") for c in data.get("components") or []
                    if c.get("components")}
            if cid == "emg:notice:modal" and owner:
                return await self.post_notice(ia, vals.get("text", ""))
            if cid == "emg:ticket:modal":   # 管理者の操作より先に見る（管理者もチケットを作れるように）
                return await self.create_ticket(ia, vals.get("subject", ""), vals.get("body", ""))
            if cid.startswith("emg:") and owner:
                return await self.admin_modal(ia, cid, vals)
            return await self.maint_reply(ia)
        if cid.startswith("emg:") and owner:
            return await self.admin_action(ia, cid)
        if cid in ("ticket:open", "free:qa:ticket"):
            return await ia.response.send_modal(TicketModal())
        if cid == "ticket:close":
            return await self.close_ticket(ia)
        if cid == "ticket:seen":
            return await ia.response.send_message("👀 確認しました。", ephemeral=True)
        return await self.maint_reply(ia)

    async def maint_reply(self, ia: discord.Interaction):
        self.mw.add_waiter(ia.user.id)
        await ia.response.send_message(
            f"🔧 いまお店のサーバーがメンテナンス中です（{_since(self.mw.state())} ごろから）。\n"
            "ご注文・状況の確認は、復旧までお待ちください。お支払い済みのご注文はそのまま保存されています。\n"
            "**復旧したら DM でお知らせします。** 急ぎのご相談は「🎫 チケット」からどうぞ。", ephemeral=True)

    # ---- 管理者
    def admin_text(self) -> str:
        st = self.mw.state()
        bk = time.strftime("%m/%d %H:%M", time.localtime(float(st["backup_at"]))) if st.get("backup_at") else "なし"
        health = (st.get("info") or {}).get("health") or "不明"
        return (f"🛟 **緊急用ボット（VPS）**\nMac が止まった時刻：{_since(st)}\n最後のバックアップ：{bk}\n"
                f"止まる前の Mac の状態：{health}\n"
                f"復旧の連絡を待っているお客さん：{len(st.get('waiters') or [])}人\n開いているチケット：{len(self.tickets())}件")

    ADMIN_BUTTONS = (  # (表示, custom_id, 色, 段)
        ("📊 状態", "emg:status", discord.ButtonStyle.primary, 0),
        ("🖥 Macの最後の状態", "emg:health", discord.ButtonStyle.secondary, 0),
        ("🎫 チケット", "emg:tickets", discord.ButtonStyle.secondary, 0),
        ("📢 お知らせ（@everyone）", "emg:notice", discord.ButtonStyle.success, 1),
        ("✏️ メンテ文に一言", "emg:maint", discord.ButtonStyle.success, 1),
        ("📨 待っている人にDM", "emg:dmwait", discord.ButtonStyle.success, 1),
        ("🔴 対応不可にする", "emg:red", discord.ButtonStyle.danger, 1),
        ("🧹 このチャンネルのメッセージを消す", "emg:purge", discord.ButtonStyle.secondary, 2),
        ("🔒 このチャンネルの書き込みを止める", "emg:lock", discord.ButtonStyle.secondary, 2),
        ("🔓 書き込みを戻す", "emg:unlock", discord.ButtonStyle.secondary, 2),
        ("🔇 タイムアウト", "emg:timeout", discord.ButtonStyle.danger, 3),
        ("🚫 BAN", "emg:ban", discord.ButtonStyle.danger, 3),
        ("🤝 取引（相手の入力）", "emg:deals", discord.ButtonStyle.primary, 4),
    )

    def admin_view(self) -> discord.ui.View:
        v = discord.ui.View(timeout=None)
        for label, cid, style, row in self.ADMIN_BUTTONS:
            v.add_item(discord.ui.Button(label=label, custom_id=cid, style=style, row=row))
        return v

    async def audit(self, ia: discord.Interaction, what: str) -> None:
        """管理者の操作を、管理者全員に DM で残す（だれが・何を）。"""
        log.warning("emergency op by %s: %s", ia.user.id, what)
        await self.tell_owners(f"🧰 緊急用ボットで操作：{what}（<@{ia.user.id}>）")

    async def admin_action(self, ia: discord.Interaction, cid: str):
        if cid == "emg:deals" or cid.startswith("emg:deal:"):   # 🤝 取引（相手の入力。VPS ローカルで読める）
            return await self.deals_action(ia, cid)
        if cid == "emg:menu":   # 🛟 パネルの「🧰 操作メニュー」
            return await ia.response.send_message(self.admin_text(), view=self.admin_view(), ephemeral=True)
        if cid in MODALS:
            return await ia.response.send_modal(MODALS[cid]())
        if cid in ("emg:lock", "emg:unlock"):
            return await self.lock_here(ia, cid == "emg:lock")
        if cid == "emg:status":
            return await ia.response.send_message(self.admin_text(), ephemeral=True)
        if cid == "emg:health":
            st = self.mw.state()
            last = time.strftime("%m/%d %H:%M", time.localtime(float(st.get("last") or 0))) if st.get("last") else "不明"
            return await ia.response.send_message(
                f"🖥 **Mac から最後に届いた状態**（{last}）\n{(st.get('info') or {}).get('health') or '不明'}\n"
                "（いまは Mac に届かないため、止まる直前の値です。電池・電源が原因のことが多いので、電源ケーブルを確かめてください）",
                ephemeral=True)
        if cid == "emg:notice":
            return await ia.response.send_modal(NoticeModal())
        if cid == "emg:tickets":
            rows = [f"・<#{c}>（<@{u}>）" for c, u in self.tickets().items()]
            return await ia.response.send_message("🎫 開いているチケット\n" + ("\n".join(rows) or "なし"), ephemeral=True,
                                                  allowed_mentions=discord.AllowedMentions.none())
        if cid == "emg:red":
            await ia.response.defer(ephemeral=True, thinking=True)
            n = 0
            for pc, mid, kind in self.snap().get("panels") or []:
                if kind != "status":
                    continue
                try:
                    ch = self.get_channel(int(pc)) or await self.fetch_channel(int(pc))
                    await ch.get_partial_message(int(mid)).edit(content="## 🔴 ただいま対応できません\nお店のサーバーのメンテナンス中です。復旧までお待ちください。")
                    n += 1
                except discord.HTTPException:
                    pass
            return await ia.followup.send(f"🔴 対応状況の表示 {n}件を「対応できません」にしました（Mac が戻ると元に戻ります）。", ephemeral=True)

    async def deals_action(self, ia: discord.Interaction, cid: str):
        """🤝 取引（相手の入力）。一覧 → 「払った」でコード表示（VPS のローカルの deals を読む）。"""
        import deals
        if cid.startswith("emg:deal:paid:"):   # 押し間違い防止：支払い待ちなら、まず「払いましたか？」
            did = cid.split(":", 3)[3]
            v = deals.owner_view(did) or {}
            if v.get("state") == "ready":
                view = discord.ui.View(timeout=300)
                view.add_item(discord.ui.Button(label="✅ 払った（コードを受け取る）", style=discord.ButtonStyle.success,
                                                custom_id=f"emg:deal:ok:{did}"))
                return await ia.response.send_message(
                    f"⚠️ 相手に **{int(v.get('price') or 0):,}円** を払いましたか？\n払っていないのに進むと、払った扱いになってコードが出ます。",
                    view=view, ephemeral=True)
            cid = f"emg:deal:ok:{did}"
        if cid.startswith("emg:deal:ok:"):
            did = cid.split(":", 3)[3]
            try:
                d = deals.mark_paid(did)
            except ValueError as exc:
                return await ia.response.send_message(f"⚠️ {exc}", ephemeral=True)
            return await ia.response.send_message(
                f"✅ **コードを受け取りました**（{int(d.get('price') or 0):,}円）\n```\n{d.get('code') or ''}\n```\n-# 相手に払った扱いにしました。",
                ephemeral=True)
        rows = deals.listing(12)
        if not rows:
            return await ia.response.send_message("🤝 いま取引はありません。", ephemeral=True)
        lines, view = ["🤝 **取引（相手の入力）**（新しい順）"], discord.ui.View(timeout=900)
        for r in rows:
            when = time.strftime("%m/%d %H:%M", time.localtime(float(r.get("created") or 0)))
            lines.append(f"・{r.get('state_ja') or r.get('state')}｜{int(r.get('price') or 0):,}円｜`{when}`"
                         + (f"｜{str(r.get('note'))[:30]}" if r.get("note") else "")
                         + (f"\n　受け取り先：{str(r.get('pay_to'))[:80]}" if r.get("pay_to") else ""))
            if r.get("state") in ("ready", "done") and len(view.children) < 5:
                view.add_item(discord.ui.Button(label=f"🔑 {int(r.get('price') or 0):,}円のコード", custom_id=f"emg:deal:paid:{r['id']}"))
        await ia.response.send_message("\n".join(lines)[:1900], ephemeral=True,
                                       view=view if view.children else None,
                                       allowed_mentions=discord.AllowedMentions.none())

    # ---- 管理者の基本操作
    async def admin_modal(self, ia: discord.Interaction, cid: str, vals: dict):
        if cid == "emg:maint:modal":
            self.extra = vals.get("text", "").strip()[:300]
            await ia.response.defer(ephemeral=True, thinking=True)
            n = await self.repaint_maint()
            await ia.followup.send(f"✏️ メンテ表示 {n}枚を書き直しました。" + ("（一言を消しました）" if not self.extra else ""), ephemeral=True)
            return await self.audit(ia, f"メンテ文に一言「{self.extra[:80]}」")
        if cid == "emg:dmwait:modal":
            text = vals.get("text", "").strip()[:1500]
            await ia.response.defer(ephemeral=True, thinking=True)
            ok = 0
            for uid in list(self.mw.state().get("waiters") or [])[:200]:
                try:
                    user = self.get_user(int(uid)) or await self.fetch_user(int(uid))
                    await user.send(f"📨 **TN SHOP からのお知らせ**\n{text}")
                    ok += 1
                except discord.HTTPException:
                    pass
            await ia.followup.send(f"📨 待っているお客さん {ok}人に DM しました。", ephemeral=True)
            return await self.audit(ia, f"待っている人に DM（{ok}人）")
        if cid == "emg:purge:modal":
            return await self.purge_here(ia, vals.get("count", ""))
        if cid in ("emg:timeout:modal", "emg:ban:modal"):
            return await self.punish(ia, cid, vals)
        await ia.response.send_message("⚠️ わからない操作です。", ephemeral=True)

    async def repaint_maint(self) -> int:
        since, n = _since(self.mw.state()), 0
        for cid, mid, kind in self.snap().get("panels") or []:
            if kind not in MAINT_KINDS:
                continue
            try:
                ch = self.get_channel(int(cid)) or await self.fetch_channel(int(cid))
                await ch.get_partial_message(int(mid)).edit(content=maint_text(kind, since, self.extra))
                n += 1
            except discord.HTTPException:
                log.exception("emergency: repaint failed")
        return n

    async def purge_here(self, ia: discord.Interaction, raw: str):
        n = parse_count(raw)
        if not n:
            return await ia.response.send_message("⚠️ 1〜100 の数字で入れてください。", ephemeral=True)
        ch = ia.channel
        await ia.response.defer(ephemeral=True, thinking=True)
        if not isinstance(ch, discord.TextChannel) or ch.id in self.panel_channels():
            return await ia.followup.send("⚠️ パネルのあるチャンネル・テキストチャンネル以外では消せません（パネルを守るため）。", ephemeral=True)
        try:
            gone = await ch.purge(limit=n, check=lambda m: not m.pinned)
        except discord.HTTPException:
            return await ia.followup.send("⚠️ 消せませんでした（ボットに「メッセージの管理」の権限が要ります）。", ephemeral=True)
        await ia.followup.send(f"🧹 {len(gone)}件消しました（ピン留めは残しました）。", ephemeral=True)
        await self.audit(ia, f"#{ch.name} のメッセージを {len(gone)}件消した")

    def panel_channels(self) -> set[int]:
        return {int(c) for c, _m, _k in self.snap().get("panels") or []}

    async def lock_here(self, ia: discord.Interaction, lock: bool):
        ch = ia.channel
        if not isinstance(ch, discord.TextChannel):
            return await ia.response.send_message("⚠️ テキストチャンネルで押してください。", ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        ow = ch.overwrites_for(ch.guild.default_role)
        ow.send_messages = False if lock else None
        ow.send_messages_in_threads = False if lock else None
        try:
            await ch.set_permissions(ch.guild.default_role, overwrite=ow, reason="TN SHOP: 緊急用ボットの操作")
        except discord.HTTPException:
            return await ia.followup.send("⚠️ 変えられませんでした（ボットに「チャンネルの管理」の権限が要ります）。", ephemeral=True)
        await ia.followup.send(f"{'🔒 書き込みを止めました' if lock else '🔓 書き込みを戻しました'}（#{ch.name}）。", ephemeral=True)
        await self.audit(ia, f"#{ch.name} の書き込みを{'止めた' if lock else '戻した'}")

    async def punish(self, ia: discord.Interaction, cid: str, vals: dict):
        uid = parse_user(vals.get("user", ""))
        reason = vals.get("reason", "").strip()[:200] or "緊急用ボットの操作"
        if not uid or ia.guild is None:
            return await ia.response.send_message("⚠️ ユーザーID（数字）か @メンションを入れてください。", ephemeral=True)
        if uid in self.owners():
            return await ia.response.send_message("⚠️ 管理者には使えません。", ephemeral=True)
        await ia.response.defer(ephemeral=True, thinking=True)
        try:
            if cid == "emg:ban:modal":
                if vals.get("confirm", "").strip().upper() != "BAN":
                    return await ia.followup.send("⚠️ 確認の欄に BAN と入れてください（まちがい防止）。", ephemeral=True)
                await ia.guild.ban(discord.Object(id=uid), reason=reason, delete_message_seconds=0)
                done = f"<@{uid}> を BAN しました"
            else:
                mins = parse_minutes(vals.get("minutes", ""))
                if not mins:
                    return await ia.followup.send("⚠️ 分は 1〜40320（28日）の数字で入れてください。", ephemeral=True)
                member = ia.guild.get_member(uid) or await ia.guild.fetch_member(uid)
                await member.timeout(datetime.timedelta(minutes=mins), reason=reason)
                done = f"<@{uid}> を {mins}分 タイムアウトしました"
        except discord.NotFound:
            return await ia.followup.send("⚠️ そのユーザーが見つかりません。", ephemeral=True)
        except discord.HTTPException:
            return await ia.followup.send("⚠️ できませんでした（ボットの権限・役職の順番を確かめてください）。", ephemeral=True)
        await ia.followup.send(f"✅ {done}（理由：{reason}）", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        await self.audit(ia, f"{done}（理由：{reason}）")

    async def post_notice(self, ia: discord.Interaction, text: str):
        await ia.response.defer(ephemeral=True, thinking=True)
        chans = [int(c) for c, _m, kind in self.snap().get("panels") or [] if kind == "news"]
        n = 0
        for c in chans:
            try:
                ch = self.get_channel(c) or await self.fetch_channel(c)
                await ch.send(f"@everyone 📢 **お知らせ**\n{text[:1800]}", allowed_mentions=discord.AllowedMentions(everyone=True))
                n += 1
            except discord.HTTPException:
                log.exception("emergency: notice failed")
        await ia.followup.send(f"📢 お知らせを {n}か所に出しました。" if n else "⚠️ お知らせパネルのチャンネルが見つかりませんでした。", ephemeral=True)

    # ---- チケット
    async def create_ticket(self, ia: discord.Interaction, subject: str, body: str):
        await ia.response.defer(ephemeral=True, thinking=True)
        guild, user = ia.guild, ia.user
        if guild is None:
            return await ia.followup.send("サーバーの中で操作してください。", ephemeral=True)
        mine = [c for c, u in self.tickets().items() if u == user.id and guild.get_channel(c)]
        if mine:
            return await ia.followup.send(f"すでにチケットがあります → <#{mine[0]}>", ephemeral=True)
        ok = discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True,
                                         embed_links=True)
        ow = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
              guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                    manage_channels=True, embed_links=True),
              user: ok}
        for o in self.owners():
            ow[discord.Object(id=o)] = ok
        category = ia.channel.category if isinstance(ia.channel, discord.TextChannel) else None
        name = "チケット-" + "".join(ch for ch in user.display_name.lower() if ch.isalnum())[:40] or "チケット-user"
        ch = await guild.create_text_channel(name, category=category, overwrites=ow, topic=f"{TICKET_TOPIC}（{user.id}）",
                                             reason=f"TN SHOP: 緊急用ボットでチケット作成 {user.id}")
        self.mw.add_handoff_ticket(ch.id, user.id)
        e = discord.Embed(title=f"🎫 {subject[:200]}", description=(body or "（内容なし）")[:4000], color=0x5865F2)
        v = discord.ui.View(timeout=None)
        v.add_item(discord.ui.Button(label="🔒 チケットを閉じる", custom_id="ticket:close", style=discord.ButtonStyle.danger))
        owners = " ".join(f"<@{o}>" for o in sorted(self.owners()))
        await ch.send(f"{user.mention} お問い合わせありがとうございます。いまお店はメンテナンス中ですが、管理者がここでお返事します。\n{owners}",
                      embed=e, view=v)
        await ia.followup.send(f"チケットを作りました → {ch.mention}", ephemeral=True)

    async def close_ticket(self, ia: discord.Interaction):
        owner_of = self.tickets().get(ia.channel_id)
        if owner_of is None:
            return await ia.response.send_message("このチャンネルはチケットではありません。", ephemeral=True)
        if ia.user.id not in self.owners() and ia.user.id != owner_of:
            return await ia.response.send_message("本人か管理者だけが閉じられます。", ephemeral=True)
        await ia.response.send_message("🔒 チケットを閉じました。5秒後にこのチャンネルを削除します。")
        await asyncio.sleep(5)
        try:
            await ia.channel.delete(reason="TN SHOP: チケットを閉じた（緊急用ボット）")
        except discord.HTTPException:
            pass
        self.mw.drop_handoff_ticket(ia.channel_id)   # 消してから忘れる（消す前に Mac と交代しても、Mac が引き継げるように）

    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None or message.channel.id not in self.tickets():
            return
        try:
            await message.add_reaction("📩")
        except discord.HTTPException:
            pass
        if message.author.id in self.owners():
            return
        now = time.time()
        if now - self._pinged.get(message.channel.id, 0) > 300:   # 同じチケットは5分に1回だけ知らせる
            self._pinged[message.channel.id] = now
            await self.tell_owners(f"🎫 チケット <#{message.channel.id}> に、お客さんから新しいメッセージがあります（緊急用ボット中）。")


def parse_count(raw: str) -> int:
    raw = str(raw or "").strip().translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= 100 else 0


def parse_minutes(raw: str) -> int:
    raw = str(raw or "").strip().translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= 40320 else 0


def parse_user(raw: str) -> int:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return int(digits) if 15 <= len(digits) <= 21 else 0


class _Modal(discord.ui.Modal):
    CID = ""

    def __init__(self):
        super().__init__(custom_id=self.CID)


class MaintModal(_Modal, title="メンテ文に一言（空なら消す）"):
    CID = "emg:maint:modal"
    text = discord.ui.TextInput(label="一言（例：復旧は夜9時ごろの見込みです）", max_length=300, required=False, custom_id="text")


class DMWaitModal(_Modal, title="待っているお客さんに DM"):
    CID = "emg:dmwait:modal"
    text = discord.ui.TextInput(label="本文", style=discord.TextStyle.paragraph, max_length=1500, custom_id="text")


class PurgeModal(_Modal, title="このチャンネルのメッセージを消す"):
    CID = "emg:purge:modal"
    count = discord.ui.TextInput(label="新しい方から何件（1〜100・ピン留めは残す）", max_length=3, custom_id="count")


class TimeoutModal(_Modal, title="タイムアウト（しばらく話せなくする）"):
    CID = "emg:timeout:modal"
    user = discord.ui.TextInput(label="ユーザーID か @メンション", max_length=40, custom_id="user")
    minutes = discord.ui.TextInput(label="分（1〜40320）", max_length=5, custom_id="minutes", default="60")
    reason = discord.ui.TextInput(label="理由（任意）", max_length=200, required=False, custom_id="reason")


class BanModal(_Modal, title="BAN（サーバーから追い出して入れなくする）"):
    CID = "emg:ban:modal"
    user = discord.ui.TextInput(label="ユーザーID か @メンション", max_length=40, custom_id="user")
    reason = discord.ui.TextInput(label="理由（任意）", max_length=200, required=False, custom_id="reason")
    confirm = discord.ui.TextInput(label="確認：BAN と入れる", max_length=5, custom_id="confirm")


MODALS = {"emg:maint": MaintModal, "emg:dmwait": DMWaitModal, "emg:purge": PurgeModal,
          "emg:timeout": TimeoutModal, "emg:ban": BanModal}


class NoticeModal(discord.ui.Modal, title="お知らせ（@everyone）"):
    text = discord.ui.TextInput(label="本文", style=discord.TextStyle.paragraph, max_length=1800, custom_id="text")

    def __init__(self):
        super().__init__(custom_id="emg:notice:modal")


class TicketModal(discord.ui.Modal, title="お問い合わせ（メンテナンス中）"):
    subject = discord.ui.TextInput(label="件名", max_length=80, custom_id="subject")
    body = discord.ui.TextInput(label="内容", style=discord.TextStyle.paragraph, max_length=1500, required=False, custom_id="body")

    def __init__(self):
        super().__init__(custom_id="emg:ticket:modal")


# ---------------------------------------------------------------- 起動・停止（mac_watch から呼ぶ）
def start(mw) -> bool:
    token = os.environ.get("MAC_WATCH_BOT_TOKEN", "")
    with _lock:
        if not token or _state["thread"] is not None:
            return False
        bot = EmergencyBot(mw)
        loop = asyncio.new_event_loop()

        def run():
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(bot.start(token))
            except Exception:  # noqa: BLE001
                log.exception("emergency bot stopped with error")
            finally:
                with _lock:
                    _state.update(bot=None, loop=None, thread=None)
        th = threading.Thread(target=run, daemon=True, name="emergency-bot")
        _state.update(bot=bot, loop=loop, thread=th)
        th.start()
    return True


def stop(wait: float = 10.0) -> bool:
    """Mac が戻った：すぐ切る（同じトークンで2つ同時につながらないように）。"""
    with _lock:
        bot, loop, th = _state["bot"], _state["loop"], _state["thread"]
    if bot is None or loop is None:
        return False
    try:
        asyncio.run_coroutine_threadsafe(bot.close(), loop).result(timeout=wait)
    except Exception:  # noqa: BLE001
        log.exception("emergency bot close failed")
    if th is not None:
        th.join(timeout=wait)
    return True


def running() -> bool:
    return _state["thread"] is not None
