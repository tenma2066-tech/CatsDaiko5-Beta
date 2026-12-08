"""お問い合わせチケット（個別チャンネル）と、公開チャンネルの書き込み禁止。

- 🎫 チケット：お問い合わせパネルのボタン → 件名・内容を入れる → その人と管理者とボットだけが見えるチャンネルを作る。
  1人1件まで。「🔒 チケットを閉じる」で閉じる（チャンネルを消す）。管理者・本人のどちらでも閉じられる。
- 🔒 書き込み禁止：@everyone が見られるテキストチャンネルで、@everyone の「メッセージ送信」「スレッド作成」「スレッド内の送信」を止める。
  パネルのボタン・コマンドはそのまま使える。管理者・ボットは影響を受けない。一度オンにすると、あとから作られた公開チャンネルにも自動で効く。
必要な権限：チャンネルの管理・ロールの管理（招待URLで追加）。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

import discord

TICKET_TOPIC = "TN SHOP お問い合わせチケット"
LOCKED_FIELDS = {"send_messages": False, "create_public_threads": False, "create_private_threads": False,
                 "send_messages_in_threads": False}


# ---------------------------------------------------------------- 保存（どちらも権限600）
class JsonStore:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict = {}
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self._data = raw
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self._data, f)
        os.replace(tmp, self.path)


class TicketStore(JsonStore):
    """チケットのチャンネルID → {user, created}。"""

    def open_for(self, user_id: int) -> int | None:
        with self._lock:
            return next((int(c) for c, v in self._data.items() if int(v.get("user", 0)) == int(user_id)), None)

    def owner_of(self, channel_id: int) -> int | None:
        with self._lock:
            v = self._data.get(str(channel_id))
            return int(v["user"]) if v else None

    def add(self, channel_id: int, user_id: int) -> None:
        with self._lock:
            self._data[str(channel_id)] = {"user": int(user_id), "created": time.time()}
            self._save()

    def remove(self, channel_id: int) -> None:
        with self._lock:
            if self._data.pop(str(channel_id), None) is not None:
                self._save()

    def ids(self) -> set[int]:
        with self._lock:
            return {int(c) for c in self._data}


class Settings(JsonStore):
    def get(self, key: str, default=None):
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value) -> None:
        with self._lock:
            self._data[key] = value
            self._save()


# ---------------------------------------------------------------- 書き込み禁止
def _writable_kinds() -> tuple:
    """書き込みがあるチャンネルの種類：テキスト（ニュース含む）・フォーラム・ボイス/ステージのチャット欄（・メディア）。"""
    kinds = [discord.TextChannel, discord.ForumChannel, discord.VoiceChannel, discord.StageChannel]
    if hasattr(discord, "MediaChannel"):
        kinds.append(discord.MediaChannel)
    return tuple(kinds)


def is_public(channel, default_role, verified_role=None) -> bool:
    """@everyone（認証を入れているときは「認証済み」ロール）が見られる、書き込みのあるチャンネルか
    （テキスト・ニュースに加えて、フォーラムとボイス/ステージのチャット欄も。ここが抜けていると、公開の VC の
    チャット欄やフォーラムに宣伝・詐欺リンクを書けてしまう）。"""
    if not isinstance(channel, _writable_kinds()):
        return False
    return bool(channel.permissions_for(default_role).view_channel
                or (verified_role is not None and channel.permissions_for(verified_role).view_channel))


ALLOW_FIELDS = {"view_channel": True, "send_messages": True, "embed_links": True, "attach_files": True,
                "read_message_history": True}


def _locked_fields(threads_ok: bool) -> dict:
    """threads_ok：AI チャットのチャンネル（本人だけの非公開スレッドで話す）は「スレッドで送信」だけ許す。"""
    return {k: v for k, v in LOCKED_FIELDS.items() if not (threads_ok and k == "send_messages_in_threads")}


def already_locked(channel, default_role, threads_ok: bool = False) -> bool:
    ow = channel.overwrites_for(default_role)
    return all(getattr(ow, k) is False for k in _locked_fields(threads_ok)) and \
        (not threads_ok or ow.send_messages_in_threads is True)


async def lock_channel(channel, guild, keep_members=(), threads_ok: bool = False) -> bool:
    """@everyone の書き込みを止める（ほかの設定はそのまま残す）。変えたら True。
    ※ @everyone への禁止はボット自身にも効く（ロールの許可より優先）。なのでボットと管理者には
      チャンネル単位で「送信OK」を付ける。付けないと、パネルの置き直し・案内の送信ができなくなる。"""
    changed = False
    role = guild.default_role
    if not already_locked(channel, role, threads_ok):
        ow = channel.overwrites_for(role)
        ow.update(**_locked_fields(threads_ok))
        if threads_ok:
            ow.send_messages_in_threads = True
        await channel.set_permissions(role, overwrite=ow, reason="TN SHOP: 公開チャンネルの書き込み禁止")
        changed = True
    for member in [guild.me, *keep_members]:
        cur = channel.overwrites_for(member)
        if cur.send_messages is not True:
            cur.update(**ALLOW_FIELDS)
            await channel.set_permissions(member, overwrite=cur, reason="TN SHOP: ボット・管理者は書き込みOK")
            changed = True
    return changed


async def owner_members(guild, owner_ids) -> list:
    out = []
    for oid in owner_ids:
        m = guild.get_member(int(oid))
        if m is None:
            try:
                m = await guild.fetch_member(int(oid))
            except discord.HTTPException:
                m = None
        if m is not None and m.id != guild.owner_id:   # サーバーの持ち主は、もともと何でもできる
            out.append(m)
    return out


def private_problems(channel, guild, allowed_members=(), allowed_roles=()) -> list[str]:
    """管理パネル・遠隔操作のチャンネルを、許可した相手のほかに見られる人・ロールがいないか（2026-12-03 セキュリティ修正2）。
    Discord の実効権限と同じ順で数える：サーバー全体の権限（管理者権限なら何でも見える）→ @everyone の上書き → ロールの上書き → メンバーの上書き。
    戻り値は、見られてしまう相手の説明（空なら非公開）。メンバーを全員は数えられない（members の intent なし）ので、
    ロールは「見られるか」で判定し、許可していないロールが見られるなら、その時点で非公開とは言わない（安全側）。"""
    view = discord.Permissions(view_channel=True).value
    admin = discord.Permissions(administrator=True).value
    allowed_members = {int(x) for x in allowed_members}
    allowed_roles = {int(x) for x in allowed_roles}

    def apply(v: bool, ow) -> bool:
        a, d = ow.pair()
        if d.value & view:
            v = False
        if a.value & view:
            v = True
        return v
    out: list[str] = []
    base_all = guild.default_role.permissions.value
    ev = channel.overwrites_for(guild.default_role)
    if base_all & admin or apply(bool(base_all & view), ev):
        out.append("全員（@everyone）")
    for role in guild.roles:
        if role.id == guild.default_role.id or role.id in allowed_roles:
            continue
        base = base_all | role.permissions.value
        if base & admin:
            out.append(f"ロール「{role.name}」（管理者の権限）")
        elif apply(apply(bool(base & view), ev), channel.overwrites_for(role)):
            out.append(f"ロール「{role.name}」")
    role_ids = {int(r.id) for r in guild.roles}
    for target, ow in channel.overwrites.items():
        if isinstance(target, discord.Role) or int(target.id) in role_ids:   # ロール（解決できていないものも ID で見分ける）は上で数えた
            continue
        a, _d = ow.pair()
        if a.value & view and int(target.id) not in allowed_members:
            out.append(f"メンバー {getattr(target, 'display_name', None) or target.id}")
    return out


def bot_roles(guild) -> list:
    """サーバーに入っているボットのロール（ボットを入れると Discord が自動で作る）。
    ボットを入れられるのはサーバーを管理できる人だけなので、締めたチャンネルでもボットは通す
    （通さないと、あとから入れたボットがチャンネルを見られず・書けず、動かない。2026-12-02「全自動石垢販売BOT」）。"""
    return [r for r in getattr(guild, "roles", []) if getattr(r, "is_bot_managed", lambda: False)()]


async def keep_list(guild, owner_ids) -> list:
    """締めたチャンネルでも見える・書ける相手：管理者＋ボットのロール（こちらのボット自身は lock/gate が別に入れる）。"""
    return await owner_members(guild, owner_ids) + bot_roles(guild)


async def allow_bots(guild, verified_role=None, skip_ids=()) -> int:
    """すでに締めてあるチャンネルに、ボットのロールの例外だけを足す。**だれかから隠す・書き込みを止める変更は一切しない**。
    対象は、こちらが締めたと分かるチャンネルだけ：
      - 認証で隠した：@everyone が「見えない」かつ「認証済み」ロールが「見える」
      - 公開チャンネルの書き込み禁止：@everyone が「書けない」かつ だれでも（または認証済みなら）見える
    管理者だけのチャンネル（認証済みロールにも見せていない）には、ボットを入れない。戻り値は変えたチャンネルの数。
    （2026-12-03：起動時に gate_all をかけ直したため、認証チャンネルまで隠れた事故の作り直し）"""
    roles = bot_roles(guild)
    if not roles:
        return 0
    n = 0
    for ch in guild.channels:
        if not _gateable(ch) or ch.id in skip_ids:
            continue
        ev = ch.overwrites_for(guild.default_role)
        gated = (verified_role is not None and ev.view_channel is False
                 and ch.overwrites_for(verified_role).view_channel is True)
        locked = ev.send_messages is False and (ev.view_channel is not False or gated)
        if not (gated or locked):
            continue
        changed = False
        for r in roles:
            cur = ch.overwrites_for(r)
            if cur.view_channel is not True or cur.send_messages is not True:
                cur.update(**ALLOW_FIELDS)
                try:
                    await ch.set_permissions(r, overwrite=cur, reason="TN SHOP: 締めたチャンネルでもボットは通す")
                    changed = True
                except discord.HTTPException:
                    pass
        n += int(changed)
    return n


async def lock_all(guild, owner_ids=(), skip_ids=(), verified_role=None, thread_ids=()) -> tuple[int, int, list[str]]:
    """全公開チャンネルを書き込み禁止に。戻り値 (変えた数, もともと禁止の数, 失敗したチャンネル名)。"""
    changed = same = 0
    failed: list[str] = []
    keep = await keep_list(guild, owner_ids)
    for ch in guild.channels:
        if ch.id in skip_ids or not is_public(ch, guild.default_role, verified_role):
            continue
        try:
            if await lock_channel(ch, guild, keep, threads_ok=ch.id in thread_ids):
                changed += 1
            else:
                same += 1
        except discord.HTTPException:
            failed.append(ch.name)
    return changed, same, failed


# ---------------------------------------------------------------- チケット
def ticket_name(display_name: str) -> str:
    base = re.sub(r"[^0-9a-zぁ-んァ-ヶー一-龥_-]+", "-", str(display_name or "user").lower()).strip("-") or "user"
    return f"チケット-{base}"[:90]


def ticket_overwrites(guild, user_id: int, owners, staff_roles=()) -> dict:
    """本人・管理者・ボット（と、サブ管理者のロール）だけが見られる。"""
    member_ok = discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True,
                                            read_message_history=True, embed_links=True)
    ow = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
          guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                manage_channels=True, embed_links=True, attach_files=True),
          discord.Object(id=int(user_id)): member_ok}
    for o in owners:
        ow[discord.Object(id=int(o))] = member_ok
    for rid in staff_roles:   # サブ管理者：チケットの対応ができる
        role = guild.get_role(int(rid)) if hasattr(guild, "get_role") else None
        if role is not None:
            ow[role] = member_ok
    return ow


# ---------------------------------------------------------------- 対応状況（管理者が手で切り替える）
STATUS = {
    "open": ("🟢", "対応可能", "管理者が対応できます。チケットはすぐに確認します。"),
    "slow": ("🟡", "対応が遅れます", "いまは返事に時間がかかります。チケットは作成できます。"),
    "closed": ("🔴", "対応不可", "いまは対応できません。チケットは作成できます。対応できるようになり次第お返事します。"),
}
STATUS_KEYS = tuple(STATUS)


def _when(ts) -> str:
    if not ts:
        return ""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(float(ts), ZoneInfo("Asia/Tokyo")).strftime("%m/%d %H:%M")


def status_line(key: str, ts=None) -> str:
    icon, label, _ = STATUS.get(key, STATUS["open"])
    when = _when(ts)
    return f"{icon} **{label}**" + (f"（{when} 更新）" if when else "")


def status_text(key: str, ts=None) -> str:
    _icon, _label, desc = STATUS.get(key, STATUS["open"])
    return f"## 📡 いまの対応状況\n# {status_line(key, ts)}\n{desc}"


def ticket_panel_text(key: str = "open", ts=None) -> str:
    return ("## 🎫 チケット（個別に相談）\n"
            f"いまの対応状況：{status_line(key, ts)}\n\n"
            "下の「🎫 チケットを作成」を押すと、**あなたと管理者だけが見られる専用チャンネル**ができます。\n"
            "注文のトラブル・返金のご相談・ご質問などは、そこで個別に対応します。\n"
            "・1人1件まで（終わったら「🔒 チケットを閉じる」で閉じてください）")


TICKET_PANEL_TEXT = ticket_panel_text()


class TicketPanel(discord.ui.View):
    """お問い合わせパネル（置きっぱなし。押したときの処理を必ず持たせる）。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🎫 チケットを作成", style=discord.ButtonStyle.primary, custom_id="ticket:open")
    async def open(self, interaction: discord.Interaction, _b):
        await interaction.client.ticket_begin(interaction)


class TicketModal(discord.ui.Modal, title="お問い合わせ"):
    subject = discord.ui.TextInput(label="件名（例：支払ったのに始まらない）", max_length=80)
    body = discord.ui.TextInput(label="内容（注文した時間・ゲーム・状況など）", style=discord.TextStyle.paragraph,
                                max_length=1500, required=False)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.ticket_create(interaction, str(self.subject.value), str(self.body.value or ""))


class TicketControls(discord.ui.View):
    """チケットのチャンネルに置くボタン（チャンネルから、どのチケットかを引く）。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="👀 既読にする", style=discord.ButtonStyle.secondary, custom_id="ticket:seen")
    async def seen(self, interaction: discord.Interaction, _b):
        await interaction.client.ticket_seen_button(interaction)

    @discord.ui.button(label="🔒 チケットを閉じる", style=discord.ButtonStyle.danger, custom_id="ticket:close")
    async def close(self, interaction: discord.Interaction, _b):
        await interaction.client.ticket_close(interaction)

    @discord.ui.button(label="🔎 お客さんの情報（管理者）", style=discord.ButtonStyle.primary, custom_id="ticket:who")
    async def who(self, interaction: discord.Interaction, _b):
        await interaction.client.ticket_who(interaction)


# ---------------------------------------------------------------- 認証（「認証済み」ロール）
VERIFY_ROLE_NAME = "認証済み"
VERIFY_TEXT = ("## ✅ 認証\n"
               "このサーバーを使うには、認証をお願いします。\n"
               "「✅ 認証する」を押して、表示された**4桁の数字**を入れると、ほかのチャンネルが見えるようになります。\n"
               "・認証した時点で「📜 利用規約」に同意したものとみなします")


# ベッドロック（外部の認証ボット）を使うときの文。認証ボタンはベッドロックのもの（`/button_boost` で、このチャンネルに置く）。
# こちらのパネルは案内と利用規約だけにする（ボタンが2つ並ぶと迷うため）。チャンネルの「認証用」の扱い（未認証でも見える）はそのまま。
VERIFY_TEXT_EXTERNAL = ("## ✅ 認証\n"
                        "このサーバーを使うには、認証をお願いします。\n"
                        "**下にあるベッドロックの認証ボタン**を押して、Discord の画面で「認証（許可）」を押すと、"
                        "「認証済み」になり、ほかのチャンネルが見えるようになります。\n"
                        "・認証した時点で「📜 利用規約」に同意したものとみなします")


class TermsOnlyPanel(discord.ui.View):
    """外部の認証ボットを使うときの、こちらのパネル（利用規約だけ）。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="📜 利用規約", style=discord.ButtonStyle.secondary, custom_id="free:verify:terms")
    async def terms(self, interaction: discord.Interaction, _b):
        await interaction.client.show_terms(interaction)


class VerifyPanel(discord.ui.View):
    """認証パネル（置く用・常駐用で共通。押したときの処理を必ず持たせる）。"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="✅ 認証する", style=discord.ButtonStyle.success, custom_id="free:verify:go")
    async def go(self, interaction: discord.Interaction, _b):
        await interaction.client.verify_begin(interaction)

    @discord.ui.button(label="📜 利用規約", style=discord.ButtonStyle.secondary, custom_id="free:verify:terms")
    async def terms(self, interaction: discord.Interaction, _b):
        await interaction.client.show_terms(interaction)


class VerifyModal(discord.ui.Modal, title="認証"):
    answer = discord.ui.TextInput(label="数字", min_length=4, max_length=4)

    def __init__(self, code: str):
        super().__init__()
        self.code = code
        self.answer.label = "この数字を入れてください：" + " ".join(code)   # 全角でも読めるよう間をあける

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.client.verify_finish(interaction, str(self.answer.value), self.code)


def answer_ok(typed: str, code: str) -> bool:
    import unicodedata
    return unicodedata.normalize("NFKC", str(typed or "")).strip() == code


def verify_role_id(guild, settings) -> int:
    """そのサーバーの「認証済み」ロールのID（2026-12-08〜サーバーごと。本店は前からの verify_role も見る）。"""
    rid = (settings.get("verify_roles") or {}).get(str(getattr(guild, "id", 0)))
    if rid:
        return int(rid)
    legacy = int(settings.get("verify_role") or 0)
    return legacy if (legacy and guild is not None and guild.get_role(legacy) is not None) else 0


def set_verify_role(guild, settings, role_id: int) -> None:
    m = dict(settings.get("verify_roles") or {})
    m[str(guild.id)] = int(role_id)
    settings.set("verify_roles", m)
    legacy = int(settings.get("verify_role") or 0)
    if not legacy or guild.get_role(legacy) is not None:   # 本店（前からの記録）のときだけ、前の記録も合わせる
        settings.set("verify_role", int(role_id))


async def ensure_role(guild, settings):
    """「認証済み」ロール（無ければ作る。権限は何も付けない＝見えるかどうかだけをチャンネルで決める）。"""
    role = guild.get_role(verify_role_id(guild, settings))
    if role is None:
        role = discord.utils.get(guild.roles, name=VERIFY_ROLE_NAME)
    if role is None:
        role = await guild.create_role(name=VERIFY_ROLE_NAME, permissions=discord.Permissions.none(),
                                       reason="TN SHOP: 認証済みの人に付けるロール")
    set_verify_role(guild, settings, role.id)
    return role


async def gate_channel(channel, guild, role, keep_members=()) -> bool:
    """未認証の人（@everyone）には見せず、「認証済み」ロールには見せる。変えたら True。
    ※ 先にボット・管理者・ロールへ「見える」を付けてから @everyone を隠す（逆だとボット自身が見えなくなる）。"""
    changed = False
    for member in [guild.me, *keep_members]:
        cur = channel.overwrites_for(member)
        if cur.view_channel is not True:
            cur.update(**ALLOW_FIELDS)
            await channel.set_permissions(member, overwrite=cur, reason="TN SHOP: ボット・管理者は見える")
            changed = True
    cur = channel.overwrites_for(role)
    if cur.view_channel is not True:
        cur.update(view_channel=True, read_message_history=True)
        await channel.set_permissions(role, overwrite=cur, reason="TN SHOP: 認証済みの人には見せる")
        changed = True
    ow = channel.overwrites_for(guild.default_role)
    if ow.view_channel is not False:
        ow.update(view_channel=False)
        await channel.set_permissions(guild.default_role, overwrite=ow, reason="TN SHOP: 未認証の人には見せない")
        changed = True
    return changed


async def ungate_channel(channel, guild, role) -> bool:
    """隠すのをやめる：認証で隠したチャンネル（ロールに「見える」が付いているもの）の @everyone を元に戻す。"""
    ow = channel.overwrites_for(guild.default_role)
    if ow.view_channel is not False or channel.overwrites_for(role).view_channel is not True:
        return False
    ow.update(view_channel=None)
    await channel.set_permissions(guild.default_role, overwrite=None if ow.is_empty() else ow, reason="TN SHOP: 認証の隠しをやめる")
    return True


def _gateable(ch) -> bool:
    return not isinstance(ch, discord.CategoryChannel)


async def gate_all(guild, role, owner_ids=(), skip_ids=()) -> tuple[int, int, list[str]]:
    """@everyone が見られる全チャンネルを、認証済みの人だけに見せる。skip_ids（認証パネルのチャンネル）は残す。"""
    changed = same = 0
    failed: list[str] = []
    keep = await keep_list(guild, owner_ids)
    for ch in guild.channels:
        if not _gateable(ch) or ch.id in skip_ids or not ch.permissions_for(guild.default_role).view_channel:
            continue
        try:
            if await gate_channel(ch, guild, role, keep):
                changed += 1
            else:
                same += 1
        except discord.HTTPException:
            failed.append(ch.name)
    return changed, same, failed


async def ungate_all(guild, role) -> int:
    n = 0
    for ch in guild.channels:
        if _gateable(ch):
            try:
                n += int(await ungate_channel(ch, guild, role))
            except discord.HTTPException:
                pass
    return n


# ---------------------------------------------------------------- お知らせ（管理パネルから書く。新しい順に NEWS_KEEP 件）
NEWS_KEEP = 50   # 2026-12-07 から1件ずつの投稿なので、消すときのためにメッセージの番号を多めに覚えておく（前は一覧に5件）
NEWS_COLOR = 0x5865F2


def news_add(items, title: str, body: str, now: float | None = None) -> list:
    """お知らせを先頭に足す（古いものは NEWS_KEEP 件を超えたら落とす）。"""
    import time
    item = {"at": float(now if now is not None else time.time()), "title": str(title).strip()[:80], "body": str(body).strip()[:1000]}
    return [item, *[x for x in (items or []) if isinstance(x, dict)]][:NEWS_KEEP]


def news_dedupe(items) -> list:
    """まったく同じ（見出し・本文が同じで、10分以内に続けて）二重に入ったお知らせを1つにする（新しい順のまま）。"""
    out, prev = [], None
    for x in [x for x in (items or []) if isinstance(x, dict)]:
        dup = prev is not None and prev.get("title") == x.get("title") and prev.get("body") == x.get("body") \
            and abs(float(prev.get("at") or 0) - float(x.get("at") or 0)) < 600   # すぐ前の1件と比べる
        prev = x
        if not dup:
            out.append(x)
    return out


def news_item_embed(x: dict) -> discord.Embed:
    """お知らせ1件の投稿（2026-12-07〜：1件ずつ送る）。"""
    import datetime
    e = discord.Embed(title=f"📢 {x.get('title') or 'お知らせ'}"[:256], description=(x.get("body") or "—")[:4000], color=NEWS_COLOR,
                      timestamp=datetime.datetime.fromtimestamp(float(x.get("at") or 0), datetime.timezone.utc))
    e.set_footer(text="TN SHOP のお知らせ")
    return e


def news_header_embed() -> discord.Embed:
    """お知らせチャンネルのいちばん上に置くパネル（中身は下に1件ずつ投稿する）。"""
    return discord.Embed(title="📢 お知らせ", color=NEWS_COLOR,
                         description="お店からのお知らせは、**この下に1件ずつ**投稿されます（新しいものほど下）。\n"
                                     "大事なお知らせのときは、全員に通知が届きます。")


def news_embed(items) -> discord.Embed:
    import datetime
    from zoneinfo import ZoneInfo
    e = discord.Embed(title="📢 お知らせ", color=NEWS_COLOR)
    rows = [x for x in (items or []) if isinstance(x, dict)][:5]   # 前の一覧の形（1枚に5件まで）
    if not rows:
        e.description = "いまお知らせはありません。"
        return e
    for i, x in enumerate(rows):
        when = datetime.datetime.fromtimestamp(float(x.get("at") or 0), ZoneInfo("Asia/Tokyo")).strftime("%Y/%m/%d %H:%M")
        mark = "🆕 " if i == 0 else ""
        e.add_field(name=f"{mark}{x.get('title') or 'お知らせ'}（{when}）"[:256], value=(x.get("body") or "—")[:1024], inline=False)
    e.set_footer(text="新しい順に表示しています")
    return e


# ---------------------------------------------------------------- チケットの未読・既読
# Discord は「だれがメッセージを読んだか」をボットに教えない。なので、相手側がそのチケットで
# 「入力を始めた・返事を書いた・👀 既読にする を押した」ときに、既読とみなす。
# 印はメッセージへのリアクション：📩＝相手はまだ見ていない／✅＝相手が見た。
UNREAD, READ = "📩", "✅"
UNREAD_KEEP = 30   # 1つのチケットで覚える未読の数（片側）


def unread_add(data: dict, channel_id: int, side: str, message_id: int) -> dict:
    """side（"user"＝お客さん／"staff"＝管理者）が書いたメッセージを、未読として覚える。"""
    data = {k: {s: list(v) for s, v in d.items()} for k, d in (data or {}).items()}
    row = data.setdefault(str(channel_id), {"user": [], "staff": []})
    row[side] = (row.get(side, []) + [int(message_id)])[-UNREAD_KEEP:]
    return data


def unread_take(data: dict, channel_id: int, reader: str) -> tuple[dict, list[int]]:
    """reader が見た → 相手側が書いた未読を全部取り出す（＝既読にするメッセージ）。"""
    data = {k: {s: list(v) for s, v in d.items()} for k, d in (data or {}).items()}
    other = "user" if reader == "staff" else "staff"
    row = data.get(str(channel_id)) or {}
    ids = list(row.get(other, []))
    if ids:
        row[other] = []
    return data, ids


def unread_for_staff(data: dict) -> dict[int, int]:
    """管理者がまだ見ていないメッセージの数（チケットのチャンネル → 件数）。"""
    return {int(c): len(v.get("user", [])) for c, v in (data or {}).items() if v.get("user")}
