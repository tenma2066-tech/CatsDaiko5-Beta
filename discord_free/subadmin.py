"""🛡 サブ管理者ロール：オーナーが `/subadmin` で付けたり外したりする。

- できること：チケット（お問い合わせ）を見て返事する・メッセージの整理（削除・ピン留め）・タイムアウト・ニックネームの変更。
- できないこと：お金・お客さんの引き継ぎ情報・管理パネル・Mac の遠隔操作。これらは今までどおりオーナー（DISCORD_OWNER_IDS）だけ。
  管理チャンネル（管理系）は見えない（ロールに「見る」権限を足さないため、非公開パネルの確認にも引っかからない）。
- ロールは無ければ作る。ID は設定 `subadmin_role` に覚える（名前を変えられても追える）。
"""
from __future__ import annotations

import logging

import discord

log = logging.getLogger("discord_free.subadmin")
ROLE_NAME = "🛡 サブ管理者"
ROLE_COLOR = discord.Colour(0x3BA55D)
REASON = "TN SHOP: サブ管理者"


def perms() -> discord.Permissions:
    """サブ管理者のサーバー全体の権限（管理者権限は付けない）。"""
    return discord.Permissions(manage_messages=True, moderate_members=True, manage_nicknames=True,
                               read_message_history=True)


def role_ids(settings) -> list[int]:
    """チケットを作るとき、見られるようにするロール（サブ管理者）。まだ作っていなければ空。"""
    rid = int(settings.get("subadmin_role") or 0)
    return [rid] if rid else []


def find_role(guild: discord.Guild, settings) -> discord.Role | None:
    rid = int(settings.get("subadmin_role") or 0)
    role = guild.get_role(rid) if rid else None
    if role is None:
        role = discord.utils.get(guild.roles, name=ROLE_NAME)
        if role is not None:
            settings.set("subadmin_role", role.id)
    return role


async def ensure_role(guild: discord.Guild, settings) -> discord.Role:
    """サブ管理者ロールを返す（無ければ作る）。ボットに権限が足りず作れなければ discord.Forbidden。"""
    role = find_role(guild, settings)
    if role is not None:
        return role
    try:
        role = await guild.create_role(name=ROLE_NAME, permissions=perms(), colour=ROLE_COLOR, hoist=True,
                                       mentionable=False, reason=REASON)
    except discord.Forbidden:   # ボットが持っていない権限は付けられない → 権限なしで作る（チケットの対応はできる）
        role = await guild.create_role(name=ROLE_NAME, colour=ROLE_COLOR, hoist=True, mentionable=False, reason=REASON)
    settings.set("subadmin_role", role.id)
    return role


def ticket_access() -> discord.PermissionOverwrite:
    return discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True,
                                       read_message_history=True, embed_links=True)


async def open_tickets(guild: discord.Guild, role: discord.Role, ticket_ids) -> int:
    """いま開いているチケットにも、サブ管理者が入れるようにする。戻り値は変えた数。"""
    n = 0
    for cid in ticket_ids:
        ch = guild.get_channel(int(cid))
        if not isinstance(ch, discord.TextChannel):
            continue
        try:
            await ch.set_permissions(role, overwrite=ticket_access(), reason=REASON)
            n += 1
        except discord.HTTPException:
            log.exception("subadmin: チケット %s に権限を付けられませんでした", cid)
    return n


def members_text(role: discord.Role | None) -> str:
    if role is None or not role.members:
        return "🛡 サブ管理者は、まだいません。`/subadmin` の「付ける」で追加できます。"
    names = "\n".join(f"・{m.mention}（{m.display_name}）" for m in role.members[:40])
    return f"🛡 **サブ管理者**（{len(role.members)}人）\n{names}"


def granted_dm(guild_name: str) -> str:
    return (f"🛡 **{guild_name}** で、サブ管理者になりました。\n"
            "・お問い合わせ（チケット）を見て、返事ができます\n"
            "・メッセージの整理（削除・ピン留め）・タイムアウトができます\n"
            "お金・お客さんの引き継ぎ情報・管理パネルは、オーナーだけが扱います。よろしくお願いします！")
